"""HTTPS-only inventory batch preview and one-shot atomic enrollment."""
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"backend"))
from config import Network
from enrollment import Enrollments,EnrollmentBatch,EnrollmentBatchIssue
from main import create_app
from store import Store
from fastapi.testclient import TestClient

TOKEN="synthetic-batch-"+("a"*32);AUTH={"Authorization":"Bearer "+TOKEN}
PASSWORD="synthetic-credential-for-tests"
PREVIEW="/api/enrollments/batch/preview"
ISSUE="/api/enrollments/batch/issue"

class BatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name);self.store=Store(root/"state",root/"generated")
        self.network=Network(external_host="pbx.example.invalid",sip_security="tls-srtp",sip_port=5061)
        self.app=create_app(self.store,TOKEN,self.network)
        self.c=TestClient(self.app,base_url="https://testserver");self.addCleanup(self.c.close)
        cfg={"extensions":[{"number":n,"name":"Fixture "+n,"password":PASSWORD} for n in ("101","102","103")]}
        self.assertEqual(self.c.put("/api/state",headers=AUTH,json={"revision":0,"config":cfg}).status_code,200)
        self.assertEqual(self.c.post("/api/generate",headers=AUTH,json={"revision":1}).status_code,200)
        for n,template,mac in (("101","yealink-v73","021122334455"),("102","grandstream-gxp21xx","021122334456"),("103","manual","021122334457")):
            r=self.c.put("/api/device-inventory",headers=AUTH,json={"extension":n,"asset_tag":"Lab-"+n,"model":"Fixture",
                "mac":mac,"template":template})
            self.assertEqual(r.status_code,200,r.text)
        self.body={"revision":1,"extensions":["102","101"]}

    def post(self,path,json):
        return self.c.post(path,headers=AUTH,json=json)

    def single(self):
        return self.post("/api/enrollments",{"revision":1,"extension":"101","format":"yealink-v73","mac":"021122334455"}).json()["path"]

    def test_preview_lease_atomic_issue_exact_one_time_files(self):
        old=self.single()
        plan=self.post(PREVIEW,self.body).json()
        self.assertEqual([r["extension"] for r in plan["rows"]],["101","102"])
        self.assertTrue(plan["rows"][0]["replaces_pending"])
        self.assertNotIn(old,str(plan));self.assertNotIn(PASSWORD,str(plan))
        newer=self.single()
        self.assertEqual(self.post(ISSUE,{**self.body,"digest":plan["digest"]}).status_code,409)
        plan=self.post(PREVIEW,self.body).json()
        result=self.post(ISSUE,{**self.body,"digest":plan["digest"]})
        self.assertEqual(result.status_code,200,result.text)
        self.assertEqual(result.headers["cache-control"],"no-store")
        links=result.json()["issued"]
        self.assertEqual(len(links),2);self.assertNotIn(PASSWORD,result.text)
        self.assertTrue(links[0]["path"].endswith("/021122334455.cfg"))
        self.assertTrue(links[1]["path"].endswith("/cfg021122334456.xml"))
        self.assertEqual(self.c.get(newer).status_code,404)
        self.assertEqual(self.post(ISSUE,{**self.body,"digest":plan["digest"]}).status_code,409)
        for link in links:
            path=link["path"];raw=path.split("/")[2]
            with self.store.connect() as c:self.assertNotIn(raw,str(c.execute("SELECT * FROM enrollments").fetchall()))
            r=self.c.get(path);self.assertEqual(r.status_code,200,r.text)
            self.assertIn(PASSWORD,r.text)
            self.assertEqual(self.c.get(path).status_code,404)
            self.assertNotIn(raw,str(self.store.audit_log()))

    def test_tls_role_validation_and_stale_selection(self):
        self.assertEqual(self.c.post(PREVIEW,json=self.body).status_code,401)
        account={"username":"desk","display_name":"Desk","role":"user","extension":"101","password":"synthetic-account-password"}
        self.assertEqual(self.c.post("/api/accounts",headers=AUTH,json={"create":True,"account":account}).status_code,200)
        login=self.c.post("/api/session/login",json={"username":"desk","password":account["password"]})
        self.assertEqual(login.status_code,200,login.text)
        desk={"Authorization":"Bearer "+login.json()["token"]}
        self.assertEqual(self.c.post(PREVIEW,headers=desk,json=self.body).status_code,403)
        self.assertEqual(self.c.post(ISSUE,headers=desk,json={**self.body,"digest":"0"*64}).status_code,403)
        self.assertEqual(self.post(PREVIEW,{**self.body,"padding":"a"*8192}).status_code,413)
        self.assertEqual(self.post("/api/emergency-readiness",{"padding":"a"*128000}).status_code,413)
        with TestClient(self.app,base_url="http://testserver") as plain:
            self.assertEqual(plain.post(PREVIEW,headers=AUTH,json=self.body).status_code,403)
        for values in (["103"],["101","101"],["999"],[],["101","104"]):
            self.assertEqual(self.post(PREVIEW,{"revision":1,"extensions":values}).status_code,422)
        plan=self.post(PREVIEW,self.body).json()
        r=self.c.put("/api/device-inventory",headers=AUTH,json={"extension":"101","version":1,
            "asset_tag":"Lab-edited","model":"Fixture","mac":"021122334455","template":"yealink-v73"})
        self.assertEqual(r.status_code,200)
        self.assertEqual(self.post(ISSUE,{**self.body,"digest":plan["digest"]}).status_code,409)
        with self.store.connect() as c:self.assertEqual(c.execute("SELECT COUNT(*) FROM enrollments").fetchone()[0],0)

    def test_all_or_nothing_on_insert_failure(self):
        original=self.single()
        service=Enrollments(self.store)
        request=EnrollmentBatch.model_validate(self.body)
        plan=service.preview_batch(request,self.network)
        issue=EnrollmentBatchIssue.model_validate({**self.body,"digest":plan["digest"]})
        with patch("enrollment.secrets.token_urlsafe",return_value="z"*43):
            with self.assertRaises(sqlite3.IntegrityError):
                service.issue_batch(issue,self.network,"synthetic")
        with self.store.connect() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM enrollments").fetchone()[0],1)
        self.assertEqual(self.c.get(original).status_code,200)

if __name__=="__main__":unittest.main()
