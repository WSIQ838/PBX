"""Provisioning token checks using an isolated TLS test client."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from xml.etree import ElementTree as ET
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from config import Network
from enrollment import Enrollments, EnrollmentRequest, render_profile
from main import create_app
from store import Store
from fastapi.testclient import TestClient

TOKEN="test-recovery-"+"x"*40
HEADERS={"Authorization":"Bearer "+TOKEN}
PASSWORD="valid-sip-test-password-123456"


class EnrollmentTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();root=Path(self.tmp.name)
        self.store=Store(root/"state",root/"generated")
        self.net=Network(external_host="pbx.example.test",sip_port=5061,sip_security="tls-srtp")
        self.app=create_app(self.store,TOKEN,self.net)
        self.client=TestClient(self.app,base_url="https://testserver")
        self.cfg={"extensions":[{"number":"100","name":"Reception","password":PASSWORD}]}
        self.assertEqual(self.client.put("/api/state",headers=HEADERS,json={"revision":0,"config":self.cfg}).status_code,200)
        self.assertEqual(self.client.post("/api/generate",headers=HEADERS,json={"revision":1}).status_code,200)

    def tearDown(self):self.client.close();self.tmp.cleanup()

    def issue(self,kind="generic",mac="",revision=1):
        return self.client.post("/api/enrollments",headers=HEADERS,json={"revision":revision,"extension":"100","format":kind,"mac":mac})

    def test_tls_one_time_and_template_scope(self):
        out=self.issue("yealink-v73","00:11:22:33:44:55")
        self.assertEqual(out.status_code,200,out.text)
        path=out.json()["path"]
        raw=path.split("/")[2]
        with self.store.connect() as c:
            self.assertNotIn(raw,str(c.execute("SELECT * FROM enrollments").fetchall()))
        self.assertEqual(self.client.get(path.replace("001122334455.cfg","ffffffffffff.cfg")).status_code,404)
        with TestClient(self.app,base_url="http://testserver") as plain:
            self.assertEqual(plain.get(path).status_code,404)
            self.assertEqual(plain.post("/api/enrollments",headers=HEADERS,json={"revision":1,"extension":"100"}).status_code,403)
        response=self.client.get(path)
        self.assertEqual(response.status_code,200,response.text)
        self.assertIn("account.1.transport = 2",response.text)
        self.assertIn("account.1.srtp_encryption = 2",response.text)
        self.assertIn(PASSWORD,response.text)
        self.assertEqual(self.client.get(path).status_code,404)
        self.assertNotIn(PASSWORD,str(self.store.audit_log()))

    def test_grandstream_compulsory_encryption_and_exact_file(self):
        self.assertEqual(self.issue("grandstream-gxp21xx").status_code,422)
        self.assertEqual(self.issue("generic","001122334455").status_code,422)
        out=self.issue("grandstream-gxp21xx","00-11-22-33-44-55")
        self.assertEqual(out.status_code,200,out.text)
        path=out.json()["path"]
        self.assertTrue(path.endswith("/cfg001122334455.xml"))
        self.assertEqual(self.client.get(path.removesuffix(".xml")).status_code,404)
        self.assertEqual(self.client.get(path.replace("001122334455","aabbccddeeff")).status_code,404)
        res=self.client.get(path)
        self.assertEqual(res.status_code,200)
        self.assertIn("application/xml",res.headers["content-type"])
        self.assertEqual(res.headers["content-disposition"],'attachment; filename="cfg001122334455.xml"')
        root=ET.fromstring(res.content)
        self.assertEqual(root.tag,"gs_provision")
        self.assertEqual({c.tag:c.text for c in root.find("config")},
            {"P271":"1","P270":"Reception","P35":"100","P36":"100","P34":PASSWORD,
             "P3":"Reception","P47":"pbx.example.test:5061","P31":"1","P130":"2","P183":"2"})
        self.assertEqual(self.client.get(path).status_code,404)
        self.assertNotIn(PASSWORD,str(self.store.audit_log()))

    def test_cisco_mpp_exact_file_tls_and_required_srtp(self):
        self.assertEqual(self.issue("cisco-mpp").status_code,422)
        path=self.issue("cisco-mpp","00:11:22:33:44:55").json()["path"]
        self.assertTrue(path.endswith("/cisco-001122334455.xml"))
        self.assertEqual(self.client.get(path.replace("001122334455","ffffffffffff")).status_code,404)
        res=self.client.get(path)
        self.assertEqual(res.status_code,200)
        self.assertIn("application/xml",res.headers["content-type"])
        root=ET.fromstring(res.content)
        self.assertEqual(root.tag,"flat-profile")
        self.assertEqual({c.tag:c.text for c in root},
            {"Line_Enable_1_":"Yes","Display_Name_1_":"Reception","User_ID_1_":"100","Use_Auth_ID_1_":"Yes",
             "Auth_ID_1_":"100","Password_1_":PASSWORD,"Proxy_1_":"pbx.example.test:5061","Register_1_":"Yes",
             "SIP_Transport_1_":"TLS","Secure_Call_Option_1_":"Required","Secure_Call_Serv":"Yes"})
        self.assertEqual(self.client.get(path).status_code,404)
        self.assertNotIn(PASSWORD,str(self.store.audit_log()))

    def test_poly_vvx_uc64_manual_cfg_and_exact_tls_port(self):
        kind="poly-vvx-ucs64"
        for invalid in ("","000000000000","ffffffffffff"):
            self.assertEqual(self.issue(kind,invalid).status_code,422)
        res=self.client.put("/api/device-inventory",headers=HEADERS,json={
            "extension":"100","asset_tag":"POLY-1","model":"Poly VVX UCS 6.4 lab",
            "mac":"00:11:22:33:44:55","template":kind})
        self.assertEqual(res.status_code,200,res.text)
        self.assertEqual(self.issue(kind,"001122334456").status_code,422)
        self.assertEqual(self.issue("cisco-mpp","001122334455").status_code,422)
        different=Network(external_host="pbx.example.test",sip_port=5062,sip_security="tls-srtp")
        request=EnrollmentRequest(revision=1,extension="100",format=kind,mac="001122334455")
        with self.assertRaises(ValueError):Enrollments(self.store).issue(request,different,"admin")
        with self.assertRaises(ValueError):render_profile(self.store.read()[1].extensions[0],different,kind)
        out=self.issue(kind,"001122334455");self.assertEqual(out.status_code,200,out.text)
        path=out.json()["path"]
        self.assertTrue(path.endswith("/poly-001122334455.cfg"))
        self.assertEqual(self.client.get(path.replace(".cfg",".xml")).status_code,404)
        self.assertEqual(self.client.get(path.replace("001122334455","001122334456")).status_code,404)
        with TestClient(self.app,base_url="http://testserver") as plain:
            self.assertEqual(plain.get(path).status_code,404)
        response=self.client.get(path)
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.headers["content-disposition"],'attachment; filename="poly-001122334455.cfg"')
        self.assertEqual(response.headers["cache-control"],"no-store")
        config=ET.fromstring(response.content)
        self.assertEqual(config.tag,"PHONE_CONFIG")
        self.assertEqual(len(config),1)
        self.assertEqual(config[0].tag,"OVERRIDES")
        self.assertEqual(config[0].attrib,{
            "reg.1.address":"100","reg.1.auth.userId":"100","reg.1.auth.password":PASSWORD,
            "reg.1.auth.useLoginCredentials":"0","reg.1.label":"Reception","reg.1.displayName":"Reception",
            "reg.1.server.1.address":"pbx.example.test","reg.1.server.1.port":"5061",
            "reg.1.server.1.transport":"TLS","reg.1.server.1.register":"1",
            "reg.1.server.1.useOutboundProxy":"0","reg.1.srtp.enable":"1","reg.1.srtp.offer":"1",
            "reg.1.srtp.require":"1","reg.1.srtp.simplifiedBestEffort":"0"})
        self.assertEqual(self.client.get(path).status_code,404)
        self.assertTrue(self.client.get("/api/device-inventory",headers=HEADERS).json()["devices"][0]["current_claim"])
        self.assertNotIn(PASSWORD,str(self.store.audit_log()))

    def test_bulk_inventory_import_preview_atomicity_and_pending_link_lease(self):
        self.cfg["extensions"].append({"number":"101","name":"Other","password":PASSWORD})
        self.assertEqual(self.client.put("/api/state",headers=HEADERS,json={"revision":1,"config":self.cfg}).status_code,200)
        self.assertEqual(self.client.post("/api/generate",headers=HEADERS,json={"revision":2}).status_code,200)
        preview="/api/device-inventory/import/preview";apply="/api/device-inventory/import/apply"
        header="extension,asset_tag,model,mac,template\n"
        body={"revision":2,"csv_text":header+'100,Desk-1,"Poly, VVX",00:11:22:33:44:55,poly-vvx-ucs64\n101,Desk-2,Yealink,001122334456,yealink-v73\n'}
        first=self.issue(revision=2).json()["path"]
        self.assertEqual(self.client.post(preview,json=body).status_code,401)
        plan=self.client.post(preview,headers=HEADERS,json=body).json()
        self.assertEqual(plan["counts"],{"add":2,"unchanged":0,"conflict":0})
        self.assertTrue(plan["can_apply"])
        self.assertTrue(plan["rows"][0]["revokes_link"])
        self.assertNotIn(first,str(plan));self.assertNotIn(PASSWORD,str(plan))
        self.assertEqual(self.client.get("/api/device-inventory",headers=HEADERS).json()["devices"],[])
        replacement=self.issue(revision=2).json()["path"]
        self.assertEqual(self.client.post(apply,headers=HEADERS,json={**body,"digest":plan["digest"]}).status_code,409)
        self.assertEqual(self.client.get("/api/device-inventory",headers=HEADERS).json()["devices"],[])
        plan=self.client.post(preview,headers=HEADERS,json=body).json()
        bad={**body,"csv_text":body["csv_text"].replace("Desk-2","Desk-3")}
        self.assertEqual(self.client.post(apply,headers=HEADERS,json={**bad,"digest":plan["digest"]}).status_code,409)
        result=self.client.post(apply,headers=HEADERS,json={**body,"digest":plan["digest"]})
        self.assertEqual(result.status_code,200,result.text)
        self.assertEqual(result.json(),{"added":2,"revision":2})
        self.assertEqual(self.client.get(replacement).status_code,404)
        devices=self.client.get("/api/device-inventory",headers=HEADERS).json()["devices"]
        self.assertEqual([d["version"] for d in devices],[1,1])
        self.assertEqual([d["template"] for d in devices],["poly-vvx-ucs64","yealink-v73"])
        self.assertEqual(self.store.read()[0],2)
        self.assertEqual(self.store.read()[1].extensions[0].password,PASSWORD)
        same=self.client.post(preview,headers=HEADERS,json=body).json()
        self.assertEqual(same["counts"],{"add":0,"unchanged":2,"conflict":0})
        self.assertFalse(same["can_apply"])
        different={**body,"csv_text":body["csv_text"].replace("Desk-2","Desk-X")}
        plan=self.client.post(preview,headers=HEADERS,json=different).json()
        self.assertEqual(plan["counts"],{"add":0,"unchanged":1,"conflict":1})
        self.assertEqual(self.client.post(apply,headers=HEADERS,json={**different,"digest":plan["digest"]}).status_code,422)
        self.assertEqual(self.client.get("/api/device-inventory",headers=HEADERS).json()["devices"],devices)
        self.assertNotIn("001122334455",str(self.store.audit_log()))

    def test_bulk_device_csv_rejects_duplicates_unknown_extensions_and_capacity(self):
        preview="/api/device-inventory/import/preview"
        header="extension,asset_tag,model,mac,template\n"
        one="100,Asset,Model,001122334455,manual\n"
        for invalid in ("name,number\n",header,header+one+"100,Other,Model,001122334456,manual\n",
                       header+one+"101,asset,Other,001122334456,manual\n",
                       header+one+"101,Other,Model,00:11:22:33:44:55,manual\n",
                       header+"100,Asset,Model,ffffffffffff,manual\n",
                       header+"100,Asset,Model,001122334455,unknown\n"):
            self.assertEqual(self.client.post(preview,headers=HEADERS,json={"revision":1,"csv_text":invalid}).status_code,422)
        unknown=self.client.post(preview,headers=HEADERS,json={"revision":1,"csv_text":header+one+"199,Other,Model,001122334456,manual\n"}).json()
        self.assertEqual(unknown["counts"],{"add":1,"unchanged":0,"conflict":1})
        self.assertFalse(unknown["can_apply"])
        with self.store.connect() as c:
            c.executemany("INSERT INTO device_inventory VALUES(?,1,?,?,?,'manual',NULL,NULL)",
                          [(str(i+2000),f"Old-{i}","Old",f"00110000{i:04x}") for i in range(500)])
        plan=self.client.post(preview,headers=HEADERS,json={"revision":1,"csv_text":header+one}).json()
        self.assertTrue(plan["capacity_exceeded"]);self.assertFalse(plan["can_apply"])

    def test_revoke_expire_and_revision_invalidation(self):
        a=self.issue().json()["path"]
        b=self.issue().json()["path"]
        self.assertEqual(self.client.get(a).status_code,404)
        with patch("enrollment.time.time",return_value=10**10):
            self.assertEqual(self.client.get(b).status_code,404)
        new=self.issue().json()["path"]
        self.assertEqual(self.client.post("/api/enrollments/revoke",headers=HEADERS,json={"extension":"100"}).status_code,200)
        self.assertEqual(self.client.get(new).status_code,404)
        another=self.issue().json()["path"]
        self.assertEqual(self.client.put("/api/state",headers=HEADERS,json={"revision":1,"config":self.cfg}).status_code,200)
        self.assertEqual(self.client.get(another).status_code,404)
        self.assertEqual(self.issue(revision=2).status_code,409)
        self.assertEqual(self.client.post("/api/generate",headers=HEADERS,json={"revision":2}).status_code,200)
        self.assertEqual(self.client.get(self.issue(revision=2).json()["path"]).json()["password"],PASSWORD)


    def test_versioned_device_inventory_and_enrollment_binding(self):
        path="/api/device-inventory"
        body={"extension":"100","asset_tag":"DESK-10","model":"Synthetic Yealink","mac":"00:11:22:33:44:55","template":"yealink-v73"}
        self.assertEqual(self.client.get(path).status_code,401)
        self.assertEqual(self.client.put(path,headers=HEADERS,json={**body,"extension":"999"}).status_code,422)
        self.assertEqual(self.client.put(path,headers=HEADERS,json={**body,"mac":"ff:ff:ff:ff:ff:ff"}).status_code,422)
        issued=self.issue().json()["path"]
        res=self.client.put(path,headers=HEADERS,json=body)
        self.assertEqual(res.status_code,200,res.text)
        row=res.json()["devices"][0]
        self.assertEqual(row["version"],1)
        self.assertFalse(row["current_claim"])
        self.assertEqual(self.client.get(issued).status_code,404)
        self.assertEqual(self.client.put(path,headers=HEADERS,json=body).status_code,409)
        self.assertEqual(self.issue().status_code,422)
        self.assertEqual(self.issue("yealink-v73","001122334456").status_code,422)
        issued=self.issue("yealink-v73","001122334455").json()["path"]
        res=self.client.get(path,headers=HEADERS)
        self.assertTrue(res.json()["devices"][0]["pending"])
        self.assertNotIn(issued,res.text)
        self.assertNotIn(PASSWORD,res.text)
        self.assertEqual(self.client.get(issued).status_code,200)
        row=self.client.get(path,headers=HEADERS).json()["devices"][0]
        self.assertTrue(row["current_claim"])
        self.assertFalse(row["pending"])
        self.assertEqual(row["claimed_revision"],1)
        # A saved configuration change invalidates the claim as current.
        self.cfg["extensions"].append({"number":"101","name":"Other","password":PASSWORD})
        self.assertEqual(self.client.put("/api/state",headers=HEADERS,json={"revision":1,"config":self.cfg}).status_code,200)
        self.assertFalse(self.client.get(path,headers=HEADERS).json()["devices"][0]["current_claim"])
        self.assertEqual(self.client.put(path,headers=HEADERS,json={**body,"extension":"101","asset_tag":"different"}).status_code,422)
        self.assertEqual(self.client.put(path,headers=HEADERS,json={**body,"extension":"101","mac":"001122334457","asset_tag":"desk-10"}).status_code,422)
        self.assertEqual(self.client.post("/api/generate",headers=HEADERS,json={"revision":2}).status_code,200)
        issued=self.issue("yealink-v73","001122334455",revision=2).json()["path"]
        self.assertEqual(self.client.put(path,headers=HEADERS,json={**body,"version":1,"model":"Updated model"}).status_code,200)
        self.assertEqual(self.client.get(issued).status_code,404)
        row=self.client.get(path,headers=HEADERS).json()["devices"][0]
        self.assertEqual(row["version"],2)
        self.assertIsNone(row["claimed_at"])
        self.assertEqual(self.client.post(path+"/remove",headers=HEADERS,json={"extension":"100","version":1}).status_code,409)
        self.assertEqual(self.client.post(path+"/remove",headers=HEADERS,json={"extension":"100","version":2}).status_code,200)
        self.assertEqual(self.client.get(path,headers=HEADERS).json()["devices"],[])
        self.assertEqual(self.store.read()[0],2)
        self.assertNotIn("001122334455",str(self.store.audit_log()))

    def test_device_inventory_not_available_to_non_admin(self):
        account={"username":"desk","display_name":"Desk","role":"user","extension":"100","password":"synthetic-account-password"}
        self.assertEqual(self.client.post("/api/accounts",headers=HEADERS,json={"create":True,"account":account}).status_code,200)
        login=self.client.post("/api/session/login",json={"username":"desk","password":account["password"]})
        self.assertEqual(login.status_code,200,login.text)
        headers={"Authorization":"Bearer "+login.json()["token"]}
        path="/api/device-inventory"
        self.assertEqual(self.client.get(path,headers=headers).status_code,403)
        self.assertEqual(self.client.put(path,headers=headers,json={"extension":"100","asset_tag":"A","model":"Phone","mac":"001122334455"}).status_code,403)
        self.assertEqual(self.client.post(path+"/remove",headers=headers,json={"extension":"100","version":1}).status_code,403)

if __name__=="__main__":unittest.main()
