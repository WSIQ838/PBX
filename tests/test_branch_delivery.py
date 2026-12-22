"""Capsule cryptography, isolated grants, recovery, and staged-not-applied handoff."""
import copy
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"tools"))
sys.path.insert(0,str(ROOT/"backend"))
from branch_capsule import b64,canonical,seal,open_capsule,parse
from branch_config_delivery import keygen,key_file,exclusive_file,main as cli,fetch_and_stage
import branch_config_delivery as delivery_cli
from branch_lifecycle import Lifecycle
from branch_delivery import BranchDelivery
from branch_fleet import BranchFleet
from config import Network
from main import create_app
from store import Store
from backup import capture,restore
from volume_backup import sanitize_restored_state
from fastapi.testclient import TestClient
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

TOKEN="delivery-recovery-"+("x"*40)
AUTH={"Authorization":"Bearer "+TOKEN}
NET=Network(external_host="127.0.0.1",sip_port=5061,sip_security="tls-srtp")
PATH="/api/branch-delivery"
FLEET="/api/branch-fleet"
PASSWORD="branch-delivery-test-password"
SITE="a"*32
SECRET="d"*48

def doc(target="102"):
    return {"core_ip":"10.77.89.1","vpn_ip":"10.77.90.1","lan_ip":"10.77.91.1","lan_cidr":"10.77.91.0/24",
            "phones":[{"number":"101","desk_password":SECRET,"core_password":"c"*48,"allowed_targets":[target]}]}

def keys():
    a=X25519PrivateKey.generate();b=Ed25519PrivateKey.generate()
    return (a.private_bytes_raw(),a.public_key().public_bytes_raw(),b.private_bytes_raw(),b.public_key().public_bytes_raw())

def bearer(raw):return {"Authorization":"Bearer "+raw}

class CryptoTests(unittest.TestCase):
    def test_signed_encrypted_roundtrip_and_wrong_scope(self):
        prv,pub,sign,verify=keys()
        now=int(time.time())
        capsule=seal(canonical(doc()),SITE,0,1,pub,sign,ttl=60,now=now)
        self.assertNotIn(SECRET,json.dumps(capsule))
        self.assertEqual(parse(open_capsule(capsule,SITE,1,prv,verify,now)),doc())
        for site,count,private,signer,stamp in [(SITE,2,prv,verify,now),("b"*32,1,prv,verify,now),
              (SITE,1,keys()[0],verify,now),(SITE,1,prv,keys()[3],now),(SITE,1,prv,verify,now+60)]:
            with self.assertRaises(ValueError):open_capsule(capsule,site,count,private,signer,stamp)
        for field,value in [("generation",1),("package","f"*32),("phones",2),("expires",now+61),
                            ("ciphertext",b64(b"0"*32)),("signature",b64(b"0"*64)),("nonce",b64(b"0"*12))]:
            modified={**capsule,field:value}
            with self.assertRaises(ValueError):open_capsule(modified,SITE,1,prv,verify,now)
        with self.assertRaises(ValueError):open_capsule({**capsule,"command":"restart"},SITE,1,prv,verify,now)
        with self.assertRaises(ValueError):parse(b'{"a":1,"a":2}')
        with self.assertRaises(ValueError):seal(b"x",SITE,0,1,pub,sign,ttl=86401,now=now)

class ApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.store=Store(self.root/"state",self.root/"generated")
        self.client=TestClient(create_app(self.store,TOKEN,NET,branch_fleet_enabled=True,branch_delivery_enabled=True),base_url="https://testserver")
        self.addCleanup(self.client.close)
        self.prv,self.pub,self.sign,self.verify=keys()
        self.a=self.fleet("First branch");self.b=self.fleet("Second branch")
        self.users={}
        self.assertEqual(self.client.put("/api/state",headers=AUTH,json={"revision":0,"config":{"extensions":[{"number":"101","name":"Synthetic","password":"synthetic-extension-password"}]}}).status_code,200)
        for role in ("admin","operator","user"):
            account={"username":"delivery-"+role,"display_name":role,"role":role,"password":PASSWORD}
            if role=="user":account["extension"]="101"
            self.assertEqual(self.client.post("/api/accounts",headers=AUTH,json={"create":True,"account":account}).status_code,200)
            login=self.client.post("/api/session/login",json={"username":account["username"],"password":PASSWORD}).json()
            self.users[role]=bearer(login["token"])

    def fleet(self,name,**kwargs):
        r=self.client.post(FLEET+"/sites",headers=AUTH,json={"name":name,"expected_phones":1,"confirmed":True,**kwargs})
        self.assertEqual(r.status_code,200,r.text);return r.json()

    def body(self,site=None,revision=0,**kwargs):
        site=site or self.a
        return {"identifier":site["identifier"],"site_version":site["version"],"revision":revision,"confirmed":True,**kwargs}

    def issue(self,site=None,revision=0,headers=None,**kwargs):
        body=self.body(site,revision,**{"recipient":b64(self.pub),"signer":b64(self.verify),**kwargs})
        r=self.client.post(PATH+"/enroll",headers=headers or self.users["admin"],json=body)
        self.assertEqual(r.status_code,200,r.text);return r.json()

    def capsule(self,site=None,**kwargs):
        site=site or self.a
        return seal(canonical(doc()),site["identifier"],0,1,self.pub,self.sign,**kwargs)

    def push(self,capsule,revision=1,site=None,headers=None,**kwargs):
        return self.client.post(PATH+"/stage",headers=headers or AUTH,json=self.body(site,revision,capsule=capsule,**kwargs))
    def pull(self,credential):
        return self.client.get(PATH+"/pull",headers=bearer(credential))

    def test_deployment_receipt_is_scoped_to_site_and_fresh(self):
        grant=self.issue();capsule=self.capsule()
        self.assertEqual(self.push(capsule).status_code,200)
        receipt={"snapshot":capsule["package"],"generation":1}
        report={"sampled_at":int(time.time()),"expected_phones":1,"upstream_registered":1,
                "desk_contacts":0,"active_channels":0,"active_calls":0,"deployment":receipt}
        self.assertEqual(self.client.post(FLEET+"/publish",headers=bearer(grant["credential"]),json=report).status_code,401)
        self.assertEqual(self.client.post(FLEET+"/publish",headers=bearer(self.a["credential"]),json=report).status_code,200)
        def rows():
            response=self.client.get(PATH,headers=AUTH)
            self.assertEqual(response.status_code,200)
            return {s["identifier"]:s for s in response.json()["sites"]}
        first=rows()
        self.assertEqual(first[self.a["identifier"]]["deployment"],receipt)
        self.assertEqual(first[self.a["identifier"]]["package"],receipt["snapshot"])
        self.assertIsNone(first[self.b["identifier"]]["deployment"])
        with self.store.connect() as c:c.execute("UPDATE branch_fleet_sites SET last_seen=? WHERE identifier=?",(int(time.time())-181,self.a["identifier"]))
        self.assertIsNone(rows()[self.a["identifier"]]["deployment"])

    def test_permissions_token_separation_and_stage_scope(self):
        self.assertEqual(self.client.get(PATH).status_code,401)
        for role in ("operator","user"):
            self.assertEqual(self.client.get(PATH,headers=self.users[role]).status_code,403)
            self.assertEqual(self.client.post(PATH+"/enroll",headers=self.users[role],json=self.body(recipient=b64(self.pub),signer=b64(self.verify))).status_code,403)
        self.assertEqual(self.client.get("http://testserver"+PATH,headers=AUTH).status_code,403)
        a=self.issue()
        self.assertEqual(self.client.post(PATH+"/enroll",headers=AUTH,json=self.body(self.b,recipient=b64(self.pub),signer=b64(self.verify))).status_code,422)
        other=keys();b=self.issue(self.b,recipient=b64(other[1]),signer=b64(other[3]))
        self.assertRegex(a["credential"],r"^pbxdelivery_[A-Za-z0-9_-]{43}$")
        for token in (TOKEN,self.a["credential"],self.users["admin"]["Authorization"][7:]):
            self.assertEqual(self.pull(token).status_code,401)
        self.assertEqual(self.client.get(PATH,headers=bearer(a["credential"])).status_code,401)
        report={"sampled_at":int(time.time()),"expected_phones":1,"upstream_registered":1,"desk_contacts":1,"active_channels":0,"active_calls":0}
        self.assertEqual(self.client.post(FLEET+"/publish",headers=bearer(a["credential"]),json=report).status_code,401)
        self.assertEqual(self.pull(a["credential"]).json(),{"capsule":None})
        cap=self.capsule()
        self.assertEqual(self.push(cap,revision=0).status_code,409)
        self.assertEqual(self.push(cap,confirmed=False).status_code,403)
        self.assertEqual(self.push(cap,site=self.b).status_code,422)
        self.assertEqual(self.push({**cap,"signature":b64(b"0"*64)}).status_code,422)
        self.assertEqual(self.push({**cap,"plaintext":SECRET}).status_code,422)
        result=self.push(cap);self.assertEqual(result.status_code,200,result.text)
        self.assertEqual(result.json()["status"],"available-not-applied")
        self.assertEqual(self.push(cap,revision=2).status_code,409)
        self.assertEqual(self.pull(b["credential"]).json(),{"capsule":None})
        received=self.pull(a["credential"]);self.assertEqual(received.status_code,200)
        self.assertEqual(received.json(),{"capsule":cap});self.assertEqual(received.headers["cache-control"],"no-store")
        listing=self.client.get(PATH,headers=AUTH).json()
        self.assertNotIn(cap["ciphertext"],json.dumps(listing));self.assertNotIn(a["credential"],json.dumps(listing))
        with self.store.connect() as c:
            rows=c.execute("SELECT * FROM branch_delivery_sites").fetchall()
        self.assertNotIn(a["credential"],str(rows));self.assertNotIn(SECRET,str(rows))
        self.assertNotIn(cap["ciphertext"],str(self.store.audit_log()))
        self.assertNotIn(cap["ciphertext"],capture(self.store).model_dump_json())
        self.assertEqual(self.store.read()[0],1)

    def test_withdraw_revoke_rotation_disable_and_restore(self):
        a=self.issue();self.assertEqual(self.push(self.capsule()).status_code,200)
        r=self.client.post(PATH+"/withdraw",headers=AUTH,json=self.body(revision=2))
        self.assertEqual(r.status_code,200,r.text);self.assertEqual(self.pull(a["credential"]).json(),{"capsule":None})
        self.assertEqual(self.push(self.capsule(),revision=3).status_code,200)
        r=self.client.post(PATH+"/revoke",headers=AUTH,json=self.body(revision=4))
        self.assertEqual(r.status_code,200,r.text);self.assertEqual(self.pull(a["credential"]).status_code,401)
        rotated=self.issue(revision=5)
        self.assertEqual(self.push(self.capsule(),revision=6).status_code,200)
        new=self.fleet("First branch",identifier=self.a["identifier"],version=self.a["version"])
        self.assertEqual(self.pull(rotated["credential"]).status_code,401)
        with self.store.connect() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM branch_delivery_sites").fetchone()[0],0)
        fresh=self.issue(new)
        self.assertEqual(self.push(self.capsule(new),site=new).status_code,200)
        disabled=TestClient(create_app(self.store,TOKEN,NET,branch_fleet_enabled=True),base_url="https://testserver")
        self.addCleanup(disabled.close)
        self.assertEqual(disabled.get(PATH+"/pull",headers=bearer(fresh["credential"])).status_code,401)
        self.assertEqual(self.pull(fresh["credential"]).status_code,401)
        again=self.issue(new)
        self.assertEqual(self.push(self.capsule(new),site=new).status_code,200)
        payload=capture(self.store)
        restore(self.store,payload,self.store.read()[0],"local-recovery")
        self.assertEqual(self.pull(again["credential"]).status_code,401)
        with self.store.connect() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM branch_delivery_sites").fetchone()[0],0)

    def test_size_expiry_and_full_volume_sanitizing(self):
        a=self.issue();cap=self.capsule()
        r=self.client.post(PATH+"/stage",headers={**AUTH,"Content-Type":"application/json"},content=b"x"*100001)
        self.assertEqual(r.status_code,413)
        self.assertEqual(self.push(cap).status_code,200)
        with self.store.connect() as c:c.execute("UPDATE branch_delivery_sites SET package_expires=1")
        self.assertEqual(self.pull(a["credential"]).json(),{"capsule":None})
        with self.store.connect() as c:c.execute("UPDATE branch_delivery_sites SET package_expires=?",(cap["expires"],))
        (self.root/"voice-preview").mkdir()
        sanitize_restored_state(self.root)
        self.assertEqual(self.pull(a["credential"]).status_code,401)

    def test_requires_fleet_and_https(self):
        with self.assertRaises(RuntimeError):create_app(self.store,TOKEN,NET,branch_delivery_enabled=True)
        with self.assertRaises(RuntimeError):create_app(self.store,TOKEN,Network(external_host="127.0.0.1",sip_port=5060),branch_fleet_enabled=True,branch_delivery_enabled=True)

class LocalTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.life=Lifecycle(self.root/"life")
        self.config=self.root/"config";exclusive_file(self.config,canonical(doc()))
        self.rec=self.root/"recipient";self.rec_pub=self.root/"recipient.pub"
        self.sig=self.root/"signer";self.sig_pub=self.root/"signer.pub"
        keygen("recipient",self.rec,self.rec_pub);keygen("signer",self.sig,self.sig_pub)
        self.cred=self.root/"credential";exclusive_file(self.cred,("pbxdelivery_"+"A"*43).encode())
    def test_staged_not_selected_idempotent_stale_guard_and_rollback(self):
        original=self.life.stage(self.config)["snapshot"];self.life.select(original,0,True)
        cap=seal(canonical(doc("103")),SITE,1,1,key_file(self.rec_pub),key_file(self.sig))
        args=["pull","--origin","https://127.0.0.1:8445","--ca-file","unused","--credential-file",str(self.cred),
              "--site",SITE,"--root",str(self.life.root),"--recipient",str(self.rec),"--signer",str(self.sig_pub),"--phones","1","--confirm"]
        with patch.object(delivery_cli,"transport",return_value={"capsule":cap}),redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli(args),0);self.assertEqual(json.loads(output.getvalue())["snapshot"],cap["package"])
        self.assertEqual(self.life.current_path().name,original)
        with patch.object(delivery_cli,"transport",return_value={"capsule":cap}),redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli(args),0);self.assertEqual(json.loads(output.getvalue())["status"],"already-staged")
        second=self.life.stage(self.config)["snapshot"];self.life.select(second,1,True)
        with self.assertRaises(ValueError):self.life.select(cap["package"],2,True)
        with patch.object(delivery_cli,"transport",return_value={"capsule":cap}),redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli(args),1);self.assertNotIn(SECRET,output.getvalue())
        newer=seal(canonical(doc("103")),SITE,2,1,key_file(self.rec_pub),key_file(self.sig))
        with patch.object(delivery_cli,"transport",return_value={"capsule":newer}),redirect_stdout(io.StringIO()):
            self.assertEqual(cli(args),0)
        self.life.select(newer["package"],2,True)
        self.assertIn("PJSIP/103@core-101",(self.life.current_path()/"extensions.conf").read_text())
        self.life.rollback(3,True)
        self.assertEqual(self.life.current_path().name,second)
        self.assertNotIn("PJSIP/103@core-101",(self.life.current_path()/"extensions.conf").read_text())
    def test_expired_staged_snapshot_cannot_be_selected_but_rollback_is_allowed(self):
        now=int(time.time())
        original=self.life.stage(self.config)["snapshot"];self.life.select(original,0,True)
        first=self.life.stage_document(doc("103"),"a"*32,1,now+60)["snapshot"]
        with patch("branch_lifecycle.time.time",return_value=now+60):
            with self.assertRaises(ValueError):self.life.select(first,1,True)
        fresh=self.life.stage_document(doc("104"),"b"*32,1,now+60)["snapshot"]
        self.life.select(fresh,1,True)
        with patch("branch_lifecycle.time.time",return_value=now+60):
            self.life.rollback(2,True)
            self.life.rollback(3,True)
            self.assertEqual(self.life.current_path().name,fresh)

    def test_protected_files_and_no_overwrite(self):
        self.assertEqual(self.rec.stat().st_mode&0o777,0o600)
        with self.assertRaises(FileExistsError):keygen("recipient",self.rec,self.root/"new.pub")
        self.rec.chmod(0o644)
        with self.assertRaises(ValueError):key_file(self.rec)
        link=self.root/"link";link.symlink_to(self.sig)
        with self.assertRaises(OSError):key_file(link)
