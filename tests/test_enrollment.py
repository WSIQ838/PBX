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

if __name__=="__main__":unittest.main()
