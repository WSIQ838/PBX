"""Synthetic OIDC provider, no external IdP calls or real credentials."""
import base64
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from urllib.parse import parse_qs,urlsplit

from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from fastapi.testclient import TestClient

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from accounts import totp
from config import Network
from main import create_app
from oidc import OIDCConfig, verify_id_token, b64url, COOKIE_FLOW, COOKIE_PROOF
from store import Store

RECOVERY="synthetic-recovery-"+"a"*40
ORIGIN="https://pbx.example.test:8445"
ISSUER="https://idp.example.test/tenant"
CONFIG=OIDCConfig(issuer=ISSUER,authorization_endpoint=ISSUER+"/authorize",token_endpoint=ISSUER+"/token",
                  jwks_uri=ISSUER+"/keys",client_id="pbx-lab",origin=ORIGIN).check()
SECRET="synthetic-oidc-secret-123456"
MFA="JBSWY3DPEHPK3PXP"
SUBJECT="fixed-immutable-provider-subject"


class IdP:
    def __init__(self):
        self.key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        public=self.key.public_key().public_numbers()
        self.jwk={"kty":"RSA","n":b64url(public.n.to_bytes((public.n.bit_length()+7)//8,"big")),
                  "e":b64url(public.e.to_bytes((public.e.bit_length()+7)//8,"big"))}
        self.jwk.update({"kid":"fixture-rsa","alg":"RS256","use":"sig"})
        self.overrides={}
        self.active=None
        self.requests=[]

    def sign(self,nonce,**overrides):
        now=int(time.time())
        claims={"iss":ISSUER,"sub":SUBJECT,"aud":CONFIG.client_id,"iat":now,"exp":now+600,"nonce":nonce}
        claims.update(overrides)
        return self.raw_sign(json.dumps(claims).encode())

    def raw_sign(self,claims,header=b'{"alg":"RS256","kid":"fixture-rsa","typ":"JWT"}'):
        content=b64url(header)+"."+b64url(claims)
        return content+"."+b64url(self.key.sign(content.encode(),padding.PKCS1v15(),hashes.SHA256()))

    def __call__(self,url,data=None,auth=None):
        self.requests.append(url)
        if url==CONFIG.token_endpoint:
            assert auth==(CONFIG.client_id,SECRET)
            assert data["redirect_uri"]==CONFIG.callback and data["grant_type"]=="authorization_code" and data["code"]=="fixture-code"
            assert b64url(hashlib.sha256(data["code_verifier"].encode()).digest())==self.active["code_challenge"][0]
            return {"id_token":self.sign(self.active["nonce"][0],**self.overrides),"access_token":"discarded-fixture-token"}
        if url==CONFIG.jwks_uri:return {"keys":[self.jwk]}
        raise AssertionError("Unexpected provider URL")


class OIDCTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();root=Path(self.temp.name)
        self.store=Store(root/"state",root/"generated")
        self.idp=IdP()
        self.app=create_app(self.store,RECOVERY,Network(sip_security="tls-srtp",external_host="pbx.example.test",sip_port=5061),
                            oidc_config=CONFIG,oidc_secret=SECRET,oidc_transport=self.idp)
        self.client=TestClient(self.app,base_url=ORIGIN)
        self.headers={"Authorization":"Bearer "+RECOVERY,"Origin":ORIGIN}
        self.origin={"Origin":ORIGIN}
        cfg={"extensions":[{"number":"100","name":"Desk","password":"test-sip-password-123456789"}]}
        self.assertEqual(self.client.put("/api/state",headers=self.headers,json={"revision":0,"config":cfg}).status_code,200)
        rsp=self.client.post("/api/accounts",headers=self.headers,json={"create":True,"account":{
            "username":"desk","display_name":"Desk","role":"user","extension":"100","password":"local-password-123456","enabled":True}})
        self.assertEqual(rsp.status_code,200,rsp.text)
        self.binding={"username":"desk","subject":SUBJECT}

    def tearDown(self):
        self.client.close();self.temp.cleanup()

    def bind(self):
        # Fixture enrolls a known local TOTP secret directly. Separate account
        # suite verifies the real enrollment protocol and protection.
        with self.store.connect() as c:c.execute("UPDATE accounts SET mfa_secret=? WHERE username='desk'",(MFA,))
        r=self.client.post("/api/oidc/bindings",headers=self.headers,json=self.binding)
        self.assertEqual(r.status_code,200,r.text)

    def start(self,client=None):
        client=client or self.client
        r=client.post("/api/oidc/start",headers=self.origin,json={})
        self.assertEqual(r.status_code,200,r.text)
        url=r.json()["authorization_url"]
        self.assertEqual(urlsplit(url).netloc,"idp.example.test")
        q=parse_qs(urlsplit(url).query)
        self.assertEqual(q["scope"],["openid"])
        self.assertEqual(q["code_challenge_method"],["S256"])
        self.assertEqual(q["redirect_uri"],[CONFIG.callback])
        self.assertIn("HttpOnly",r.headers["set-cookie"]);self.assertIn("Secure",r.headers["set-cookie"])
        self.idp.active=q
        return q

    def callback(self,q,client=None,**override):
        return (client or self.client).get("/oidc/callback",params={"code":"fixture-code","state":q["state"][0],**override},follow_redirects=False)

    def finish(self,client=None,code=None):
        return (client or self.client).post("/api/oidc/complete",headers=self.origin,json={"code":code or totp(MFA,int(time.time())//30)})

    def test_full_oidc_flow_requires_local_totp_then_scoped_session(self):
        self.assertEqual(self.client.get("/api/oidc/status").json(),{"enabled":True})
        self.assertEqual(self.client.post("/api/oidc/bindings",headers=self.headers,json=self.binding).status_code,422)
        self.bind()
        flow=self.start();r=self.callback(flow)
        self.assertEqual(r.status_code,303)
        self.assertEqual(r.headers["location"],"/?oidc=pending")
        self.assertNotIn("pbxs_",r.headers["location"])
        self.assertIn(COOKIE_PROOF,r.headers["set-cookie"])
        self.assertEqual(self.client.get("/api/portal").status_code,401)
        result=self.finish();self.assertEqual(result.status_code,200,result.text)
        raw=result.json()["token"];headers={"Authorization":"Bearer "+raw}
        self.assertEqual(result.json()["account"]["extension"],"100")
        self.assertEqual(self.client.get("/api/portal",headers=headers).status_code,200)
        self.assertEqual(self.client.get("/api/state",headers=headers).status_code,403)
        self.assertEqual(self.client.get("/api/oidc/bindings",headers=headers).status_code,403)
        self.assertEqual(self.finish().status_code,401)
        self.assertEqual(self.client.post("/api/oidc/bindings/revoke",headers=self.headers,json={"username":"desk"}).status_code,200)
        self.assertEqual(self.client.get("/api/session",headers=headers).status_code,401)
        self.assertNotIn(SECRET,str(self.store.audit_log()))
        self.assertNotIn(SUBJECT,str(self.store.audit_log()))

    def test_csrf_wrong_state_browser_origin_and_replay(self):
        self.bind()
        self.assertEqual(self.client.post("/api/oidc/start",headers={"Origin":"https://evil.test"},json={}).status_code,403)
        q=self.start()
        thief=TestClient(self.app,base_url=ORIGIN)
        self.assertEqual(self.callback(q,thief).headers["location"],"/?oidc=failed")
        self.assertEqual(self.idp.requests,[])
        self.assertEqual(self.callback(q,state="x"*43).headers["location"],"/?oidc=failed")
        # The previous failed callback cleared the cookie; start a fresh flow.
        q=self.start()
        self.assertEqual(self.callback(q).headers["location"],"/?oidc=pending")
        self.assertEqual(self.finish(thief).status_code,401)
        self.assertEqual(self.client.post("/api/oidc/complete",headers={"Origin":"https://evil.test"},json={"code":"000000"}).status_code,403)
        self.assertEqual(self.callback(q).headers["location"],"/?oidc=failed")
        self.assertEqual(self.finish().status_code,401)
        thief.close()

    def test_wrong_token_and_no_local_totp_bypass(self):
        self.bind()
        for claims in ({"aud":"another-client"},{"iss":"https://evil.test/tenant"},{"sub":"someone-else"},
                       {"azp":"other"},{"exp":int(time.time())-100},{"iat":int(time.time())-600}):
            self.idp.overrides=claims
            self.assertEqual(self.callback(self.start()).headers["location"],"/?oidc=failed",claims)
        self.idp.overrides={}
        self.assertEqual(self.callback(self.start()).headers["location"],"/?oidc=pending")
        good=totp(MFA,int(time.time())//30);wrong="000000" if good!="000000" else "999999"
        self.assertEqual(self.finish(code=wrong).status_code,401)
        self.assertEqual(self.finish(code=good).status_code,401)
        self.assertEqual(self.callback(self.start()).headers["location"],"/?oidc=pending")
        self.client.post("/api/accounts/reset-mfa",headers=self.headers,json={"username":"desk"})
        self.assertEqual(self.finish().status_code,401)
        self.assertEqual(self.client.get("/api/oidc/bindings",headers=self.headers).json()["bindings"],[])

    def test_default_disabled_and_transport_config_validation(self):
        plain=TestClient(create_app(self.store,RECOVERY,Network()))
        self.assertEqual(plain.get("/api/oidc/status").json(),{"enabled":False})
        self.assertEqual(plain.post("/api/oidc/start",json={}).status_code,404)
        with self.assertRaises(RuntimeError):create_app(self.store,RECOVERY,Network(),oidc_config=CONFIG,oidc_secret=SECRET)
        for changes in ({"jwks_uri":"https://other.example.test/key"},{"origin":"http://pbx.example.test"},
                        {"token_endpoint":ISSUER+"/token?redirect=x"},{"origin":ORIGIN+"/evil"}):
            with self.assertRaises(ValueError):OIDCConfig.model_validate({**CONFIG.model_dump(),**changes}).check()
        plain.close()

    def test_signature_nonce_and_duplicate_key_rejection(self):
        nonce="synthetic-nonce"
        token=self.idp.sign(nonce)
        self.assertEqual(verify_id_token(token,{"keys":[self.idp.jwk]},CONFIG,nonce),SUBJECT)
        with self.assertRaises(ValueError):verify_id_token(token,{"keys":[self.idp.jwk]},CONFIG,"wrong-nonce")
        with self.assertRaises(ValueError):verify_id_token(token,{"keys":[self.idp.jwk,self.idp.jwk]},CONFIG,nonce)
        forged=b64url(b'{"alg":"HS256","kid":"fixture-rsa"}')+"."+b64url(b'{"sub":"forged"}')+"."+b64url(b"x"*32)
        with self.assertRaises(ValueError):verify_id_token(forged,{"keys":[self.idp.jwk]},CONFIG,nonce)


    def test_strict_jws_parsing_and_claims(self):
        import base64
        nonce="synthetic-nonce"
        token=self.idp.sign(nonce);header,payload,sig=token.split(".")
        raw=base64.urlsafe_b64decode(payload+"="*((-len(payload))%4))
        for invalid in (token+"=", header+"."+payload+"."+("A" if sig[0]!="A" else "B")+sig[1:],
                        self.idp.raw_sign(raw,b'{"alg":"RS256","alg":"RS256","kid":"fixture-rsa"}'),
                        self.idp.raw_sign(raw,b'{"alg":"RS256","kid":"fixture-rsa","b64":false}'),
                        self.idp.raw_sign(raw[:-1]+b',"sub":"duplicate"}'),
                        self.idp.sign(nonce,nbf=int(time.time())+500),
                        self.idp.sign(nonce,iat=True),self.idp.sign(nonce,aud=["pbx-lab","other"])):
            with self.assertRaises(ValueError):verify_id_token(invalid,{"keys":[self.idp.jwk]},CONFIG,nonce)
        for invalid in ({**self.idp.jwk,"e":"Aw"},{**self.idp.jwk,"key_ops":"verify"},{**self.idp.jwk,"n":"AA"+self.idp.jwk["n"]}):
            with self.assertRaises(ValueError):verify_id_token(token,{"keys":[invalid]},CONFIG,nonce)

if __name__=="__main__":unittest.main()
