"""New-extension CSV onboarding: dry run, atomic draft and scoped one-time credentials."""
from pathlib import Path
import tempfile
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from main import create_app
from config import Configuration,Network
from onboarding import parse_extensions,plan
from store import Store
from fastapi.testclient import TestClient

TOKEN="test-recovery-"+"x"*40
AUTH={"Authorization":"Bearer "+TOKEN}
PASSWORD="test-sip-password-123456"


class OnboardingTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name)
        self.store=Store(root/"state",root/"generated")
        self.client=TestClient(create_app(self.store,TOKEN,Network(),voice_path=root/"voice"))
        self.addCleanup(self.client.close)
        cfg={"extensions":[{"number":n,"name":n,"password":PASSWORD} for n in ("100","101")],
             "ring_groups":[{"number":"200","name":"Group","members":["100","101"]}],
             "parking":{"members":["100","101"],"fallback":"100"}}
        self.assertEqual(self.client.put("/api/state",headers=AUTH,json={"revision":0,"config":cfg}).status_code,200)
        self.assertEqual(self.client.post("/api/generate",headers=AUTH,json={"revision":1}).status_code,200)

    def test_preview_import_atomic_new_secrets_and_rollback(self):
        payload={"revision":1,"csv":"\ufeffextension,name\r\n103,Reception\r\n104,Office\r\n"}
        path="/api/extensions/import"
        preview=self.client.post(path+"/preview",headers=AUTH,json=payload)
        self.assertEqual(preview.status_code,200,preview.text)
        self.assertEqual(preview.json(),{"revision":1,"extensions":[{"number":"103","name":"Reception"},{"number":"104","name":"Office"}]})
        self.assertEqual(self.store.read()[0],1)
        result=self.client.post(path,headers=AUTH,json=payload)
        self.assertEqual(result.status_code,200,result.text)
        data=result.json()
        self.assertEqual(data["revision"],2)
        secrets=[e["password"] for e in data["credentials"]]
        self.assertEqual(len(set(secrets)),2)
        self.assertTrue(all(len(s)==48 for s in secrets))
        rev,cfg=self.store.read()
        self.assertEqual([e.password for e in cfg.extensions], [PASSWORD,PASSWORD,*secrets])
        state=self.client.get("/api/state",headers=AUTH).json()
        self.assertEqual(state["generated_revision"],1)
        self.assertTrue(all(not e["password"] for e in state["config"]["extensions"]))
        audit=self.store.audit_log()
        self.assertEqual(audit[0]["action"],"extension-csv-import")
        self.assertEqual(audit[0]["subject"],"2")
        self.assertTrue(all(s not in str(audit) and s not in str(state) for s in secrets))
        self.assertEqual(self.client.post(path,headers=AUTH,json=payload).status_code,409)
        self.assertEqual(self.client.post("/api/rollback",headers=AUTH,json={"revision":2,"previous_revision":1}).status_code,200)
        self.assertEqual(len(self.store.read()[1].extensions),2)

    def test_reject_invalid_collision_and_credentials(self):
        path="/api/extensions/import"
        for text in ("extension,name\n100,Existing","extension,name\n200,Service",
                     "extension,name\n701,Parking","extension,name\n911,Emergency",
                     "extension,name\n103,Name\n103,Duplicate",
                     "extension,name,password\n103,Name,old-secret",
                     "extension,name\n103,Name,old-secret","extension,name\n103,=SUM(1)",
                     'extension,name\n103,"bad','extension,name\n','ext,name\n103,Name'):
            with self.subTest(text=text):
                for url in (path,path+"/preview"):
                    result=self.client.post(url,headers=AUTH,json={"revision":1,"csv":text})
                    self.assertEqual(result.status_code,422,result.text)
                    self.assertNotIn("old-secret",result.text)
                self.assertEqual(self.store.read()[0],1)
        with self.assertRaises(ValueError):
            parse_extensions("extension,name\n"+"\n".join(f"{n},Phone" for n in range(1000,1101)))
        full=Configuration.model_validate({"extensions":[{"number":str(n),"name":"Phone","password":PASSWORD} for n in range(1000,1100)]})
        with self.assertRaises(ValueError):plan(full,parse_extensions("extension,name\n103,New"))

    def test_named_admin_only_and_no_partial_updates(self):
        for role in ("operator","user"):
            account={"username":role+"-csv","display_name":role,"role":role,"extension":"100" if role=="user" else "","password":"new-account-password-for-test"}
            self.assertEqual(self.client.post("/api/accounts",headers=AUTH,json={"create":True,"account":account}).status_code,200)
            login=self.client.post("/api/session/login",json={"username":account["username"],"password":account["password"]})
            h={"Authorization":"Bearer "+login.json()["token"]}
            for suffix in ("","/preview"):
                self.assertEqual(self.client.post("/api/extensions/import"+suffix,headers=h,json={"revision":1,"csv":"extension,name\n103,New"}).status_code,403)
        self.assertEqual(self.client.post("/api/extensions/import",json={"revision":1,"csv":"extension,name\n103,New"}).status_code,401)
        self.assertEqual(self.store.read()[0],1)


if __name__=="__main__":unittest.main()
