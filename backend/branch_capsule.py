"""Versioned branch configuration envelope: X25519 / HKDF / AES-GCM / Ed25519.

The transport server may verify signed metadata but never holds the private
recipient key or plaintext. Only the local gateway tool decrypts the payload.
"""
from __future__ import annotations
import base64
import hashlib
import json
import re
import secrets
import time

from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

MAX_PLAINTEXT=65536
MAX_ENVELOPE=96000
MAX_AGE=86400
ID=re.compile(r"[a-f0-9]{32}")
HEX=re.compile(r"[a-f0-9]{64}")
B64=re.compile(r"[A-Za-z0-9_-]+")
META={"format","site","package","generation","phones","issued","expires","recipient","signer","ephemeral","nonce"}
FIELDS=META|{"ciphertext","signature"}
DOMAIN=b"PBX branch configuration capsule v1\x00"

def canonical(obj):
    return json.dumps(obj,sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False).encode("ascii")

def unique(pairs):
    result={}
    for k,v in pairs:
        if k in result:raise ValueError("Duplicate capsule field")
        result[k]=v
    return result

def parse(raw,maximum=MAX_ENVELOPE):
    if type(raw) is not bytes or not 0<len(raw)<=maximum:raise ValueError("Invalid capsule size")
    return json.loads(raw,object_pairs_hook=unique)

def b64(raw):
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

def unb64(value,minimum,maximum=None):
    maximum=minimum if maximum is None else maximum
    if (type(value) is not str or not 1<=len(value)<=((maximum+2)//3)*4 or not B64.fullmatch(value)):
        raise ValueError("Invalid capsule encoding")
    raw=base64.urlsafe_b64decode(value+"="*((-len(value))%4))
    if not minimum<=len(raw)<=maximum or b64(raw)!=value:raise ValueError("Invalid capsule encoding")
    return raw

def fingerprint(raw):
    if type(raw) is not bytes or len(raw)!=32:raise ValueError("Invalid public key")
    return hashlib.sha256(raw).hexdigest()

def scope(site,generation,phones):
    if type(site) is not str or not ID.fullmatch(site):raise ValueError("Invalid capsule site")
    if type(generation) is not int or not 0<=generation<2**31-1:raise ValueError("Invalid capsule generation")
    if type(phones) is not int or not 1<=phones<=25:raise ValueError("Invalid capsule phone count")

def validate(envelope,now=None):
    now=int(time.time()) if now is None else now
    if type(envelope) is not dict or set(envelope)!=FIELDS or type(envelope["format"]) is not int or envelope["format"]!=1:
        raise ValueError("Invalid capsule fields")
    scope(envelope["site"],envelope["generation"],envelope["phones"])
    if type(envelope["package"]) is not str or not ID.fullmatch(envelope["package"]):raise ValueError("Invalid package identifier")
    for name in ("recipient","signer"):
        if type(envelope[name]) is not str or not HEX.fullmatch(envelope[name]):raise ValueError("Invalid key fingerprint")
    issued,expires=envelope["issued"],envelope["expires"]
    if (type(issued) is not int or type(expires) is not int or not 1<=issued<=now+10
            or not now<expires<=issued+MAX_AGE or expires<=issued):
        raise ValueError("Invalid or expired capsule")
    unb64(envelope["ephemeral"],32);unb64(envelope["nonce"],12)
    unb64(envelope["ciphertext"],17,MAX_PLAINTEXT+16);unb64(envelope["signature"],64)
    if len(canonical(envelope))>MAX_ENVELOPE:raise ValueError("Capsule exceeds limit")
    return envelope

def metadata(envelope):return {k:envelope[k] for k in META}

def derive(shared,meta):
    return HKDF(algorithm=hashes.SHA256(),length=32,salt=hashlib.sha256(DOMAIN+canonical(meta)).digest(),info=DOMAIN).derive(shared)

def verify(envelope,recipient,signer,site,phones,now=None):
    validate(envelope,now)
    if (envelope["site"]!=site or envelope["phones"]!=phones or envelope["recipient"]!=fingerprint(recipient)
            or envelope["signer"]!=fingerprint(signer)):
        raise ValueError("Capsule scope or key mismatch")
    unsigned={k:v for k,v in envelope.items() if k!="signature"}
    try:Ed25519PublicKey.from_public_bytes(signer).verify(unb64(envelope["signature"],64),DOMAIN+canonical(unsigned))
    except InvalidSignature as exc:raise ValueError("Capsule signature invalid") from exc
    return envelope

def seal(plaintext,site,generation,phones,recipient,signer,ttl=3600,now=None):
    now=int(time.time()) if now is None else now
    scope(site,generation,phones)
    if type(ttl) is not int or not 60<=ttl<=MAX_AGE or type(plaintext) is not bytes or not 0<len(plaintext)<=MAX_PLAINTEXT:
        raise ValueError("Invalid plaintext size or lifetime")
    private=Ed25519PrivateKey.from_private_bytes(signer)
    ephemeral=X25519PrivateKey.generate()
    meta={"format":1,"site":site,"package":secrets.token_hex(16),"generation":generation,"phones":phones,
          "issued":now,"expires":now+ttl,"recipient":fingerprint(recipient),
          "signer":fingerprint(private.public_key().public_bytes_raw()),
          "ephemeral":b64(ephemeral.public_key().public_bytes_raw()),"nonce":b64(secrets.token_bytes(12))}
    shared=ephemeral.exchange(X25519PublicKey.from_public_bytes(recipient))
    ciphertext=AESGCM(derive(shared,meta)).encrypt(unb64(meta["nonce"],12),plaintext,DOMAIN+canonical(meta))
    envelope={**meta,"ciphertext":b64(ciphertext)}
    envelope["signature"]=b64(private.sign(DOMAIN+canonical(envelope)))
    return validate(envelope,now)

def open_capsule(envelope,site,phones,recipient_private,signer,now=None):
    recipient=X25519PrivateKey.from_private_bytes(recipient_private)
    verify(envelope,recipient.public_key().public_bytes_raw(),signer,site,phones,now)
    meta=metadata(envelope)
    shared=recipient.exchange(X25519PublicKey.from_public_bytes(unb64(meta["ephemeral"],32)))
    try:
        return AESGCM(derive(shared,meta)).decrypt(unb64(meta["nonce"],12),
            unb64(envelope["ciphertext"],17,MAX_PLAINTEXT+16),DOMAIN+canonical(meta))
    except InvalidTag as exc:raise ValueError("Capsule authentication invalid") from exc
