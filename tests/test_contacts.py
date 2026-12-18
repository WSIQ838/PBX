"""Account-private external address book, versioned mutations and no routing effects."""
from pathlib import Path
import sys,tempfile,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from config import Configuration,Network
from main import create_app
from store import Store
from backup import capture
from fastapi.testclient import TestClient

TOKEN="test-recovery-"+"x"*40
AUTH={"Authorization":"Bearer "+TOKEN}
PASS="strong-account-password-for-test"
PATH="/api/portal/contacts"

class ContactsTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        root=Path(tmp.name);self.store=Store(root/"state",root/"generated")
        self.store.save(0,Configuration.model_validate({"extensions":[{"number":n,"name":n,"password":"x"*24} for n in ("100","101")]}))
        self.client=TestClient(create_app(self.store,TOKEN,Network(),telemetry_path=root/"status.txt"))
        self.addCleanup(self.client.close)
        self.users={}
        for name,extension in (("one-user","100"),("two-user","101")):
            account={"username":name,"display_name":name,"role":"user","extension":extension,"password":PASS}
            self.assertEqual(self.client.post("/api/accounts",headers=AUTH,json={"create":True,"account":account}).status_code,200)
            login=self.client.post("/api/session/login",json={"username":name,"password":PASS})
            self.users[name]={"Authorization":"Bearer "+login.json()["token"]}

    def test_scope_versioning_and_no_route(self):
        a,b=self.users.values()
        self.assertEqual(self.client.get(PATH).status_code,401)
        self.assertEqual(self.client.get(PATH,headers=AUTH).status_code,403)
        res=self.client.put(PATH,headers=a,json={"name":"Private Lab Contact","number":"+12025550101"})
        self.assertEqual(res.status_code,200,res.text)
        row=res.json()["contacts"][0]
        self.assertEqual(row["version"],1)
        self.assertEqual(self.client.get(PATH,headers=b).json()["contacts"],[])
        self.assertEqual(self.client.post(PATH+"/remove",headers=b,json={"identifier":row["identifier"],"version":1}).status_code,409)
        self.assertEqual(self.client.put(PATH,headers=b,json={**row,"name":"Changed"}).status_code,409)
        self.assertEqual(self.client.put(PATH,headers=a,json={"name":"Duplicate","number":row["number"]}).status_code,422)
        updated=self.client.put(PATH,headers=a,json={**row,"name":"Changed Contact"})
        self.assertEqual(updated.status_code,200,updated.text)
        self.assertEqual(updated.json()["contacts"][0]["version"],2)
        self.assertEqual(self.client.post(PATH+"/remove",headers=a,json={"identifier":row["identifier"],"version":1}).status_code,409)
        self.assertEqual(self.store.read()[0],1)
        self.assertEqual(self.store.read()[1].outbound,[])
        self.assertNotIn(row["number"],str(self.store.audit_log()))
        self.assertNotIn(row["number"],capture(self.store).model_dump_json())
        self.assertEqual(self.client.post(PATH+"/remove",headers=a,json={"identifier":row["identifier"],"version":2}).status_code,200)
        self.assertEqual(self.client.get(PATH,headers=a).json()["contacts"],[])

    def test_shared_directory_admin_write_user_read_and_privacy(self):
        path="/api/shared-contacts"
        a,b=self.users.values()
        self.assertEqual(self.client.get(path).status_code,401)
        operator={"username":"ops-user","display_name":"Ops","role":"operator","password":PASS}
        self.assertEqual(self.client.post("/api/accounts",headers=AUTH,json={"create":True,"account":operator}).status_code,200)
        login=self.client.post("/api/session/login",json={"username":"ops-user","password":PASS})
        ops={"Authorization":"Bearer "+login.json()["token"]}
        self.assertEqual(self.client.get(path,headers=ops).status_code,403)
        self.assertEqual(self.client.put(path,headers=a,json={"name":"No","number":"+12025550103"}).status_code,403)
        self.assertEqual(self.client.put(PATH,headers=a,json={"name":"Private","number":"+12025550102"}).status_code,200)
        r=self.client.put(path,headers=AUTH,json={"name":"Shared Lab","number":"+12025550101"})
        self.assertEqual(r.status_code,200,r.text)
        row=r.json()["contacts"][0]
        self.assertEqual(self.client.get(path,headers=a).json()["contacts"],[row])
        self.assertEqual(self.client.get(path,headers=b).json()["contacts"],[row])
        self.assertEqual(self.client.get(PATH,headers=b).json()["contacts"],[])
        self.assertEqual(self.client.put(path,headers=AUTH,json={"name":"Duplicate","number":row["number"]}).status_code,422)
        self.assertEqual(self.client.post(path+"/remove",headers=b,json={"identifier":row["identifier"],"version":1}).status_code,403)
        r=self.client.put(path,headers=AUTH,json={**row,"name":"Renamed"})
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()["contacts"][0]["version"],2)
        self.assertEqual(self.client.put(path,headers=AUTH,json=row).status_code,409)
        self.assertEqual(self.client.post(path+"/remove",headers=AUTH,json={"identifier":row["identifier"],"version":1}).status_code,409)
        self.assertEqual(self.store.read()[0],1)
        self.assertEqual(self.store.read()[1].outbound,[])
        self.assertNotIn(row["number"],str(self.store.audit_log()))
        self.assertIn("shared-contact-update",str(self.store.audit_log()))
        self.assertIn(row["number"],capture(self.store).model_dump_json())
        self.assertNotIn("+12025550102",capture(self.store).model_dump_json())
        self.assertEqual(self.client.post(path+"/remove",headers=AUTH,json={"identifier":row["identifier"],"version":2}).status_code,200)
        self.assertEqual(self.client.get(path,headers=b).json()["contacts"],[])

    def test_input_and_account_reassignment_scrub(self):
        a=self.users["one-user"]
        for bad in ("911","12025550101","+00000000000","+12025550*01","+12025550101\n"):
            response=self.client.put(PATH,headers=a,json={"name":"Contact","number":bad})
            self.assertEqual(response.status_code,422)
        self.assertEqual(self.client.put(PATH,headers=a,json={"name":"Contact\nName","number":"+12025550101"}).status_code,422)
        self.assertEqual(self.client.put(PATH,headers=a,json={"name":"Private","number":"+12025550101"}).status_code,200)
        body={"username":"one-user","display_name":"One","role":"user","extension":"100","enabled":False}
        self.assertEqual(self.client.post("/api/accounts",headers=AUTH,json={"create":False,"account":body}).status_code,200)
        self.assertIn(self.client.get(PATH,headers=a).status_code,(401,403))
        body["enabled"]=True
        self.assertEqual(self.client.post("/api/accounts",headers=AUTH,json={"create":False,"account":body}).status_code,200)
        login=self.client.post("/api/session/login",json={"username":"one-user","password":PASS})
        self.assertEqual(self.client.get(PATH,headers={"Authorization":"Bearer "+login.json()["token"]}).json()["contacts"],[])

if __name__=="__main__":unittest.main()
