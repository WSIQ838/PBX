"""Opt-in, single-issuer OIDC code flow with local TOTP and explicit account bindings.

No discovery or arbitrary provider URL is accepted from the browser. Provider
access/refresh tokens never become PBX credentials or persist in PBX state.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import http.client
import json
import re
import secrets
import ssl
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote_plus, urlencode, urlsplit

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from pydantic import Field, field_validator
from config import StrictModel
from accounts import AuthError, RateLimited, normalize_username

FLOW_TTL=300
PROOF_TTL=120
MAX_PENDING=60
COOKIE_FLOW="__Host-pbx-oidc-flow"
COOKIE_PROOF="__Host-pbx-oidc-proof"
IDENTIFIER=re.compile(r"[A-Za-z0-9_-]{43}")
SUBJECT=re.compile(r"[\x21-\x7e]{1,255}")


def b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def unique_json(data):
    def pairs(entries):
        result={}
        for k,v in entries:
            if k in result:raise ValueError("Duplicate JSON field")
            result[k]=v
        return result
    def bad_constant(_):raise ValueError("Invalid JSON constant")
    try:return json.loads(data,object_pairs_hook=pairs,parse_constant=bad_constant)
    except RecursionError as e:raise ValueError("JSON nesting limit exceeded") from e


def decode_b64url(value,limit):
    if not isinstance(value,str) or not 1<=len(value)<=limit or not re.fullmatch(r"[A-Za-z0-9_-]+",value):
        raise ValueError("Invalid base64url")
    raw=base64.b64decode(value+"="*((-len(value))%4),altchars=b"-_",validate=True)
    if b64url(raw)!=value:raise ValueError("Noncanonical base64url")
    return raw


def rsa_integer(value,limit):
    raw=decode_b64url(value,limit)
    if raw[0]==0:raise ValueError("Noncanonical RSA integer")
    return int.from_bytes(raw,"big")


def url_parts(value,origin_only=False,issuer=False):
    if not isinstance(value,str) or len(value)>1024 or any(c.isspace() or ord(c)<33 for c in value):
        raise ValueError("An explicit trusted HTTPS URL is required")
    p=urlsplit(value)
    if p.scheme!="https" or not p.hostname or p.username or p.password or p.query or p.fragment or p.netloc!=p.netloc.lower() or not re.fullmatch(r"[a-z0-9.-]+(?::[0-9]{1,5})?",p.netloc):
        raise ValueError("HTTPS URL must use a canonical DNS name or IPv4 address and no credentials/query")
    if p.port is not None and not 1<=p.port<=65535:raise ValueError("Invalid port")
    if origin_only and p.path:raise ValueError("PBX origin must not contain a path")
    if not origin_only and (not (p.path.startswith("/") or (issuer and not p.path)) or "//" in p.path or ".." in p.path.split("/") or "%" in p.path or "\\" in p.path):
        raise ValueError("Provider URL must have an explicit canonical path")
    return p


def safe_subject(value):
    if not isinstance(value,str) or not SUBJECT.fullmatch(value):raise ValueError("Invalid provider subject")
    return value


class OIDCConfig(StrictModel):
    issuer:str
    authorization_endpoint:str
    token_endpoint:str
    jwks_uri:str
    client_id:str=Field(min_length=1,max_length=256)
    origin:str
    @field_validator("client_id")
    @classmethod
    def validate_client(cls,v):
        if not SUBJECT.fullmatch(v):raise ValueError("Invalid client ID")
        return v

    def check(self):
        issuer=url_parts(self.issuer,issuer=True)
        for value in (self.authorization_endpoint,self.token_endpoint,self.jwks_uri):
            p=url_parts(value)
            if p.netloc!=issuer.netloc:raise ValueError("Provider endpoint outside the configured issuer origin")
        url_parts(self.origin,origin_only=True)
        if len({self.authorization_endpoint,self.token_endpoint,self.jwks_uri})!=3:
            raise ValueError("Provider endpoints must be distinct")
        return self

    @property
    def callback(self):return self.origin+"/oidc/callback"

    @property
    def fingerprint(self):
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()


class Binding(StrictModel):
    username:str
    subject:str
    _username=field_validator("username")(normalize_username)
    _subject=field_validator("subject")(safe_subject)


class Complete(StrictModel):
    code:str=Field(pattern=r"^[0-9]{6}$")


def read_config(path:Path):
    with path.open("rb") as f:raw=f.read(16385)
    if len(raw)>16384:raise ValueError("OIDC configuration too large")
    return OIDCConfig.model_validate(unique_json(raw)).check()


def read_secret(path:Path):
    with path.open("rb") as f:raw=f.read(1025).strip()
    if not 16<=len(raw)<=1024 or not re.fullmatch(rb"[\x21-\x7e]+",raw):
        raise ValueError("Invalid OIDC client secret file")
    return raw.decode("ascii")


def provider_json(url, data=None, auth=None):
    """Single bounded, certificate-verified request to a configured endpoint."""
    p=url_parts(url)
    conn=http.client.HTTPSConnection(p.hostname,p.port or 443,timeout=8,context=ssl.create_default_context())
    try:
        headers={"Accept":"application/json"}
        if data is not None:headers["Content-Type"]="application/x-www-form-urlencoded"
        if auth is not None:
            encoded=base64.b64encode((quote_plus(auth[0])+":"+quote_plus(auth[1])).encode()).decode()
            headers["Authorization"]="Basic "+encoded
        conn.request("POST" if data is not None else "GET",p.path,
                     body=urlencode(data).encode() if data is not None else None,headers=headers)
        response=conn.getresponse();raw=response.read(65537)
        if response.status!=200 or len(raw)>65536:raise ValueError("Provider unavailable")
        result=unique_json(raw)
        if not isinstance(result,dict):raise ValueError("Invalid provider response")
        return result
    finally:conn.close()


def verify_id_token(token,keys,config,nonce,access_token=None,now=None):
    if not isinstance(token,str) or len(token)>32768 or token.count(".")!=2:raise ValueError("Invalid identity token")
    protected,payload,signature=token.split(".")
    header=unique_json(decode_b64url(protected,4096).decode("utf-8"))
    if not isinstance(header,dict):raise ValueError("Invalid protected header")
    kid=header.get("kid")
    if header.get("alg")!="RS256" or not isinstance(kid,str) or not SUBJECT.fullmatch(kid) or set(header)-{"alg","kid","typ"} or header.get("typ","JWT")!="JWT":
        raise ValueError("Unsupported identity signature")
    if not isinstance(keys,dict):raise ValueError("Invalid provider key set")
    candidates=keys.get("keys")
    if not isinstance(candidates,list) or not 1<=len(candidates)<=64:raise ValueError("Invalid provider key set")
    matched=[key for key in candidates if isinstance(key,dict) and key.get("kid")==kid]
    if len(matched)!=1:raise ValueError("Provider signing key not unique")
    jwk=matched[0]
    if jwk.get("kty")!="RSA" or jwk.get("alg","RS256")!="RS256" or jwk.get("use","sig")!="sig" or ("key_ops" in jwk and jwk["key_ops"]!=["verify"]):
        raise ValueError("Invalid provider signing key")
    if not isinstance(jwk.get("n"),str) or len(jwk["n"])>700 or not isinstance(jwk.get("e"),str) or len(jwk["e"])>8:
        raise ValueError("Invalid RSA signing key")
    # RFC 7515 compact JWS, RFC 7518 RS256. The existing audited
    # cryptography implementation performs all RSA signature operations.
    modulus=rsa_integer(jwk["n"],700); exponent=rsa_integer(jwk["e"],8)
    if not 2048<=modulus.bit_length()<=4096 or exponent!=65537:
        raise ValueError("Unsupported RSA key")
    public=rsa.RSAPublicNumbers(exponent,modulus).public_key()
    sig=decode_b64url(signature,700)
    if len(sig)!=(public.key_size+7)//8:raise ValueError("Invalid RSA signature length")
    try:public.verify(sig,(protected+"."+payload).encode("ascii"),padding.PKCS1v15(),hashes.SHA256())
    except InvalidSignature as e:raise ValueError("Invalid identity signature") from e
    claims=unique_json(decode_b64url(payload,26000).decode("utf-8"))
    if not isinstance(claims,dict) or not {"iss","sub","aud","exp","iat","nonce"}<=claims.keys() or claims["iss"]!=config.issuer:
        raise ValueError("Missing claims or unexpected issuer")
    now=int(time.time()) if now is None else now
    if claims["aud"] not in (config.client_id,[config.client_id]) or claims.get("azp",config.client_id)!=config.client_id:
        raise ValueError("Unexpected authorized party or additional audience")
    for name in ("exp","iat"):
        if type(claims[name]) is not int:raise ValueError("Invalid token time")
    if "nbf" in claims and (type(claims["nbf"]) is not int or claims["nbf"]>now+30 or claims["nbf"]>=claims["exp"]):
        raise ValueError("Invalid token not-before time")
    if not now-FLOW_TTL<=claims["iat"]<=now+30 or not now-30<claims["exp"]<=now+86400 or claims["exp"]<=claims["iat"]:
        raise ValueError("Identity token outside expected lifetime")
    if not isinstance(claims["nonce"],str) or not hmac.compare_digest(claims["nonce"],nonce):
        raise ValueError("Invalid identity nonce")
    if "at_hash" in claims:
        if not isinstance(access_token,str) or not isinstance(claims["at_hash"],str):
            raise ValueError("Invalid access token hash")
        expected=b64url(hashlib.sha256(access_token.encode("ascii")).digest()[:16])
        if not hmac.compare_digest(claims["at_hash"],expected):raise ValueError("Access token hash mismatch")
    return safe_subject(claims["sub"])


@dataclass(frozen=True)
class Flow:
    state:str
    nonce:str
    verifier:str
    expires:int


class OIDC:
    def __init__(self,config,secret,accounts,transport=provider_json):
        self.config=config.check()
        if not isinstance(secret,str) or not 16<=len(secret)<=1024 or not re.fullmatch(r"[\x21-\x7e]+",secret):
            raise ValueError("Invalid OIDC client secret")
        self.secret=secret
        self.accounts=accounts
        self.transport=transport
        self.lock=threading.Lock()
        self.flows={}
        self.proofs={}
        self.starts=[]

    def trim(self,now):
        self.flows={key:flow for key,flow in self.flows.items() if flow.expires>now}
        self.proofs={key:proof for key,proof in self.proofs.items() if proof[2]>now}
        self.starts=[at for at in self.starts if at>now-FLOW_TTL]

    def start(self):
        now=int(time.time())
        browser=secrets.token_urlsafe(32)
        flow=Flow(secrets.token_urlsafe(32),secrets.token_urlsafe(32),secrets.token_urlsafe(48),now+FLOW_TTL)
        with self.lock:
            self.trim(now)
            if len(self.starts)>=MAX_PENDING or len(self.flows)>=MAX_PENDING:raise RateLimited("Too many centralized sign-in attempts")
            self.starts.append(now)
            self.flows[browser]=flow
        query=urlencode({"response_type":"code","client_id":self.config.client_id,"redirect_uri":self.config.callback,
                         "scope":"openid","state":flow.state,"nonce":flow.nonce,"code_challenge":b64url(hashlib.sha256(flow.verifier.encode()).digest()),
                         "code_challenge_method":"S256"})
        return browser,self.config.authorization_endpoint+"?"+query

    def callback(self,browser,state,code,issuer=None):
        if not isinstance(browser,str) or not IDENTIFIER.fullmatch(browser) or not isinstance(state,str) or not IDENTIFIER.fullmatch(state):
            raise AuthError("Centralized sign-in failed; start again")
        now=int(time.time())
        with self.lock:
            self.trim(now)
            flow=self.flows.get(browser)
            if not flow or not hmac.compare_digest(flow.state,state):raise AuthError("Centralized sign-in failed; start again")
            del self.flows[browser]
        if issuer is not None and issuer!=self.config.issuer:raise AuthError("Centralized sign-in failed; start again")
        if not isinstance(code,str) or not 1<=len(code)<=4096 or any(ord(ch)<33 or ord(ch)>126 for ch in code):
            raise AuthError("Centralized sign-in failed; start again")
        try:
            response=self.transport(self.config.token_endpoint,{"grant_type":"authorization_code","code":code,
                "redirect_uri":self.config.callback,"code_verifier":flow.verifier},(self.config.client_id,self.secret))
            keys=self.transport(self.config.jwks_uri)
            subject=verify_id_token(response.get("id_token"),keys,self.config,flow.nonce,response.get("access_token"))
            username=self.accounts.oidc_account(self.config.fingerprint,subject)
        except (AuthError,ValueError,TypeError,KeyError,AttributeError,UnicodeError,OSError,http.client.HTTPException):
            raise AuthError("Centralized sign-in failed; start again") from None
        proof=secrets.token_urlsafe(32)
        with self.lock:
            now=int(time.time());self.trim(now)
            if len(self.proofs)>=MAX_PENDING:raise RateLimited("Too many centralized sign-in attempts")
            self.proofs[proof]=(username,subject,now+PROOF_TTL)
        return proof

    def finish(self,proof,code):
        now=int(time.time())
        with self.lock:
            self.trim(now)
            entry=self.proofs.pop(proof,None) if isinstance(proof,str) else None
        if not entry:raise AuthError("Centralized sign-in expired; start again")
        username,subject,_=entry
        return self.accounts.login_oidc(username,self.config.fingerprint,subject,code)
