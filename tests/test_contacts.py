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

    def test_directory_import_preview_atomic_apply_and_stale_revision(self):
        path="/api/shared-contacts"
        preview=path+"/import/preview";apply=path+"/import/apply"
        a=self.users["one-user"]
        seed=self.client.put(path,headers=AUTH,json={"name":"Original","number":"+12025550101"}).json()["contacts"][0]
        untouched=self.client.put(path,headers=AUTH,json={"name":"Unchanged unrelated","number":"+12025550109"}).json()["contacts"]
        body={"csv_text":'name,number\r\n"New, Name",+12025550102\r\nRenamed,+12025550101\r\n'}
        self.assertEqual(self.client.post(preview,json=body).status_code,401)
        self.assertEqual(self.client.post(preview,headers=a,json=body).status_code,403)
        plan=self.client.post(preview,headers=AUTH,json=body).json()
        self.assertEqual(plan["counts"],{"add":1,"update":0,"unchanged":0,"conflict":1})
        self.assertFalse(plan["can_apply"])
        self.assertEqual(self.client.post(apply,headers=AUTH,json={**body,"digest":plan["digest"]}).status_code,422)
        self.assertEqual(self.client.get(path,headers=AUTH).json()["contacts"],untouched)
        body["mode"]="update-names"
        plan=self.client.post(preview,headers=AUTH,json=body).json()
        self.assertTrue(plan["can_apply"])
        self.assertEqual(plan["counts"],{"add":1,"update":1,"unchanged":0,"conflict":0})
        self.assertEqual(self.client.post(apply,headers=a,json={**body,"digest":plan["digest"]}).status_code,403)
        bad={**body,"csv_text":body["csv_text"].replace("Renamed","Tampered")}
        self.assertEqual(self.client.post(apply,headers=AUTH,json={**bad,"digest":plan["digest"]}).status_code,409)
        self.client.put(path,headers=AUTH,json={"name":"Concurrent","number":"+12025550103"})
        self.assertEqual(self.client.post(apply,headers=AUTH,json={**body,"digest":plan["digest"]}).status_code,409)
        plan=self.client.post(preview,headers=AUTH,json=body).json()
        r=self.client.post(apply,headers=AUTH,json={**body,"digest":plan["digest"]})
        self.assertEqual(r.status_code,200,r.text)
        rows={x["number"]:x for x in r.json()["contacts"]}
        self.assertEqual(len(rows),4)
        self.assertEqual(rows[seed["number"]]["identifier"],seed["identifier"])
        self.assertEqual(rows[seed["number"]]["version"],2)
        self.assertEqual(rows[seed["number"]]["name"],"Renamed")
        self.assertEqual(rows["+12025550102"]["name"],"New, Name")
        self.assertEqual(rows["+12025550109"]["name"],"Unchanged unrelated")
        self.assertEqual(self.client.post(apply,headers=AUTH,json={**body,"digest":plan["digest"]}).status_code,409)
        self.assertEqual(self.client.get(path,headers=a).json()["contacts"],r.json()["contacts"])
        self.assertEqual(self.client.get(PATH,headers=a).json()["contacts"],[])
        self.assertEqual(self.store.read()[0],1)
        self.assertEqual(self.store.read()[1].outbound,[])
        audit=str(self.store.audit_log())
        self.assertIn("shared-contact-import",audit)
        self.assertNotIn("+12025550101",audit)
        self.assertNotIn("Renamed",audit)

    def test_directory_import_limits_and_malformed_csv(self):
        preview="/api/shared-contacts/import/preview"
        apply="/api/shared-contacts/import/apply"
        for value in ("number,name\n+12025550101,Name","name,number\n","name,number\nA,911",
                      "name,number\nA,+12025550101\nB,+12025550101","name,number\nA,+12025550101,extra",
                      'name,number\n"unterminated,+12025550101','name,number\n"line\nbreak",+12025550101',
                      "name,number\n"+"漢"*22000):
            r=self.client.post(preview,headers=AUTH,json={"csv_text":value})
            self.assertEqual(r.status_code,422,r.text[:200])
        # Fill the directory directly to exercise the bulk capacity guard
        # without 500 individual API requests.
        with self.store.connect() as c:
            c.executemany("INSERT INTO shared_contacts(identifier,version,name,number) VALUES(?,?,?,?)",
                          [(f"{i:032x}",1,"Existing "+str(i),f"+1202555{i:04d}") for i in range(500)])
        body={"csv_text":"\ufeffname,number\nAnother,+12025550999"}
        plan=self.client.post(preview,headers=AUTH,json=body).json()
        self.assertTrue(plan["capacity_exceeded"])
        self.assertFalse(plan["can_apply"])
        self.assertEqual(self.client.post(apply,headers=AUTH,json={**body,"digest":plan["digest"]}).status_code,422)
        self.assertEqual(len(self.client.get("/api/shared-contacts",headers=AUTH).json()["contacts"]),500)

    def test_private_csv_exact_preview_session_and_atomic_apply(self):
        a,b=self.users.values()
        preview=PATH+"/import/preview";apply=PATH+"/import/apply"
        old=self.client.put(PATH,headers=a,json={"name":"Original private","number":"+12025550101"}).json()["contacts"][0]
        body={"csv_text":'name,number\r\n"New, Private",+12025550102\r\nRenamed private,+12025550101\r\n'}
        self.assertEqual(self.client.post(preview,json=body).status_code,401)
        self.assertEqual(self.client.post(preview,headers=AUTH,json=body).status_code,403)
        plan=self.client.post(preview,headers=a,json=body).json()
        self.assertEqual(plan["counts"],{"add":1,"update":0,"unchanged":0,"conflict":1})
        self.assertFalse(plan["can_apply"])
        self.assertEqual(self.client.post(apply,headers=a,json={**body,"digest":plan["digest"],"confirmed":True}).status_code,422)
        self.assertEqual(self.client.get(PATH,headers=a).json()["contacts"],[old])
        body["mode"]="update-names"
        response=self.client.post(preview,headers=a,json=body)
        self.assertEqual(response.status_code,200,response.text)
        plan=response.json()
        self.assertTrue(plan["can_apply"])
        commit={**body,"digest":plan["digest"],"confirmed":True}
        self.assertEqual(self.client.post(apply,headers=a,json={**commit,"confirmed":False}).status_code,422)
        self.assertEqual(self.client.post(apply,headers=b,json=commit).status_code,409)
        self.assertEqual(self.client.post(apply,headers=AUTH,json=commit).status_code,403)
        session=self.client.post("/api/session/login",json={"username":"one-user","password":PASS}).json()["token"]
        self.assertEqual(self.client.post(apply,headers={"Authorization":"Bearer "+session},json=commit).status_code,409)
        self.assertEqual(self.client.post(apply,headers=a,json={**commit,"csv_text":body["csv_text"].replace("Renamed","Tampered")}).status_code,409)
        self.client.put(PATH,headers=a,json={"name":"Concurrent private","number":"+12025550103"})
        self.assertEqual(self.client.post(apply,headers=a,json=commit).status_code,409)
        plan=self.client.post(preview,headers=a,json=body).json()
        commit["digest"]=plan["digest"]
        response=self.client.post(apply,headers=a,json=commit)
        self.assertEqual(response.status_code,200,response.text)
        by_number={x["number"]:x for x in response.json()["contacts"]}
        self.assertEqual(len(by_number),3)
        self.assertEqual(by_number[old["number"]]["identifier"],old["identifier"])
        self.assertEqual(by_number[old["number"]]["version"],2)
        self.assertEqual(by_number[old["number"]]["name"],"Renamed private")
        self.assertEqual(by_number["+12025550102"]["name"],"New, Private")
        self.assertEqual(self.client.post(apply,headers=a,json=commit).status_code,409)
        self.assertEqual(self.client.get(PATH,headers=b).json()["contacts"],[])
        self.assertEqual(self.client.get("/api/shared-contacts",headers=a).json()["contacts"],[])
        self.assertEqual(self.store.read()[0],1)
        self.assertEqual(self.store.read()[1].outbound,[])
        for text in (str(self.store.audit_log()),capture(self.store).model_dump_json()):
            self.assertNotIn("Renamed private",text)
            self.assertNotIn("+12025550102",text)

    def test_private_csv_limits_and_revision(self):
        a=self.users["one-user"];preview=PATH+"/import/preview";apply=PATH+"/import/apply"
        for value in ("number,name\n+12025550101,Name","name,number\n","name,number\nA,911",
                      "name,number\nA,+12025550101\nB,+12025550101","name,number\n"+"漢"*22000,
                      "name,number\n"+"\n".join(f"N{i},+1202555{i:04d}" for i in range(101))):
            self.assertEqual(self.client.post(preview,headers=a,json={"csv_text":value}).status_code,422)
        body={"csv_text":"name,number\nNew,+12025550999"}
        plan=self.client.post(preview,headers=a,json=body).json()
        self.store.save(1,self.store.read()[1])
        self.assertEqual(self.client.post(apply,headers=a,json={**body,"digest":plan["digest"],"confirmed":True}).status_code,409)
        import json
        with self.store.connect() as c:
            c.execute("UPDATE accounts SET private_contacts=? WHERE username='one-user'",(json.dumps([
                {"identifier":f"{i:032x}","version":1,"name":f"Contact {i}","number":f"+1202555{i:04d}"} for i in range(100)
            ]),))
        plan=self.client.post(preview,headers=a,json=body).json()
        self.assertTrue(plan["capacity_exceeded"])
        self.assertFalse(plan["can_apply"])
        self.assertEqual(self.client.post(apply,headers=a,json={**body,"digest":plan["digest"],"confirmed":True}).status_code,422)
        self.assertEqual(len(self.client.get(PATH,headers=a).json()["contacts"]),100)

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
