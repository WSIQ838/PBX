"""Private, opt-in browser observations: authorization, retention and revocation."""
from test_webphone import H, NET, PW, SIP, TOKEN
import json
from pathlib import Path
import tempfile
import time
import unittest

from accounts import Principal
from browser_journal import BrowserJournal, JournalRecord, JournalConflict, RETENTION_DAYS
from config import Network
from main import create_app
from store import Store
from fastapi.testclient import TestClient

PATH="/api/portal/webphone/history"


class BrowserJournalTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root=Path(self.temp.name)
        self.store=Store(root/"state",root/"generated")
        self.app=create_app(self.store,TOKEN,Network(**NET))
        self.client=TestClient(self.app,base_url="https://testserver")
        self.client.__enter__()
        self.addCleanup(self.client.__exit__,None,None,None)
        self.cfg={"extensions":[{"number":str(n),"name":"Desk "+str(n),"password":SIP} for n in (101,102,103)]}
        self.assertEqual(self.client.put("/api/state",headers=H,json={"revision":0,"config":self.cfg}).status_code,200)
        for name,extension in (("desk","101"),("other","102")):
            self.account(name,extension,create=True,password=PW)
        self.user=self.login("desk")
        self.other=self.login("other")

    def account(self,name,extension,create=False,**options):
        r=self.client.post("/api/accounts",headers=H,json={"create":create,"account":{
            "username":name,"display_name":name,"role":"user","extension":extension,**options}})
        self.assertEqual(r.status_code,200,r.text)

    def login(self,name):
        r=self.client.post("/api/session/login",json={"username":name,"password":PW})
        self.assertEqual(r.status_code,200,r.text)
        return {"Authorization":"Bearer "+r.json()["token"]}

    def generate(self,revision=1):
        r=self.client.post("/api/generate",headers=H,json={"revision":revision})
        self.assertEqual(r.status_code,200,r.text)

    def change(self,action,generation="",headers=None):
        return self.client.put(PATH,headers=headers or self.user,json={"action":action,"generation":generation})

    def observation(self,generation,**kwargs):
        return dict(event_id="1"*32,generation=generation,revision=1,direction="outgoing",peer="102",
                    result="connected",connected_seconds=12) | kwargs

    def test_scope_consent_persistence_and_generation(self):
        c=self.client
        self.assertEqual(c.get(PATH).status_code,401)
        self.assertEqual(c.get(PATH,headers=H).status_code,403)
        with TestClient(self.app,base_url="http://testserver") as plain:
            self.assertEqual(plain.get(PATH,headers=self.user).status_code,403)
        off=c.get(PATH,headers=self.user)
        self.assertEqual(off.status_code,200,off.text)
        self.assertEqual(off.headers["cache-control"],"no-store")
        self.assertEqual(off.json(),{"supported":True,"enabled":False,"generation":"","entries":[],"retention_days":30,"max_entries":100})
        self.assertEqual(self.change("enable").status_code,409)
        self.generate()
        self.assertEqual(c.post(PATH,headers=self.user,json=self.observation("0"*32)).status_code,409)
        stamp=int(time.time())-120
        with self.store.connect() as db:
            db.execute("UPDATE account_sessions SET last_seen=? WHERE username='desk'",(stamp,))
        enabled=self.change("enable")
        self.assertEqual(enabled.status_code,200,enabled.text)
        gen=enabled.json()["generation"]
        obs=self.observation(gen)
        r=c.post(PATH,headers=self.user,json=obs)
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.headers["cache-control"],"no-store")
        self.assertEqual(r.json()["entries"][0]["peer"],"102")
        self.assertEqual(c.post(PATH,headers=self.user,json=obs).json(),r.json())
        self.assertEqual(c.post(PATH,headers=self.user,json=obs|{"peer":"103"}).status_code,409)
        self.assertEqual(c.get(PATH,headers=self.other).json()["entries"],[])
        self.assertEqual(c.post(PATH,headers=self.other,json=obs).status_code,409)
        for bad in ({"peer":"sip:102@pbx.test"},{"peer":"+15551234567"},{"peer":"*43"},
                    {"peer":"911"},{"connected_seconds":True},{"connected_seconds":None},
                    {"result":"not-answered","connected_seconds":None},{"display_name":"Private"}):
            self.assertEqual(c.post(PATH,headers=self.user,json=obs|bad).status_code,422,bad)
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT last_seen FROM account_sessions WHERE username='desk'").fetchone()[0],stamp)
        self.assertEqual(c.post("/api/session/logout",headers=self.user,json={}).status_code,200)
        self.assertEqual(c.get(PATH,headers=self.user).status_code,401)
        self.user=self.login("desk")
        self.assertEqual(c.get(PATH,headers=self.user).json(),r.json())
        cleared=self.change("clear",gen)
        self.assertEqual(cleared.status_code,200,cleared.text)
        gen2=cleared.json()["generation"]
        self.assertNotEqual(gen,gen2)
        self.assertEqual(cleared.json()["entries"],[])
        self.assertEqual(c.post(PATH,headers=self.user,json=obs).status_code,409)
        self.assertEqual(c.post(PATH,headers=self.user,json=self.observation(gen2,peer="",result="not-connected",connected_seconds=None)).status_code,200)
        self.assertEqual(self.change("disable",gen2).json(),off.json())
        self.assertEqual(c.post(PATH,headers=self.user,json=self.observation(gen2)).status_code,409)

    def test_assignment_and_revision_revoke_saved_data(self):
        self.generate()
        gen=self.change("enable").json()["generation"]
        self.assertEqual(self.client.post(PATH,headers=self.user,json=self.observation(gen)).status_code,200)
        self.assertEqual(self.client.put("/api/state",headers=H,json={"revision":1,"config":self.cfg}).status_code,200)
        self.assertEqual(self.client.post(PATH,headers=self.user,json=self.observation(gen)).status_code,409)
        self.assertEqual(len(self.client.get(PATH,headers=self.user).json()["entries"]),1)
        self.account("desk","103")
        self.assertEqual(self.client.get(PATH,headers=self.user).status_code,401)
        self.user=self.login("desk")
        self.assertFalse(self.client.get(PATH,headers=self.user).json()["enabled"])
        self.generate(2)
        gen=self.change("enable").json()["generation"]
        self.assertEqual(self.client.post(PATH,headers=self.user,json=self.observation(gen,revision=2)).status_code,200)
        self.account("desk","103",password=PW)
        self.assertEqual(self.client.get(PATH,headers=self.user).status_code,401)
        self.user=self.login("desk")
        self.assertEqual(self.client.get(PATH,headers=self.user).json()["entries"],[])
        self.assertFalse(self.client.get(PATH,headers=self.user).json()["enabled"])

    def test_retention_bound_stale_session_and_corrupt_payload(self):
        self.generate()
        gen=self.change("enable").json()["generation"]
        journal=BrowserJournal(self.store)
        actor=Principal("desk","user","101")
        token=self.user["Authorization"]
        now=int(time.time())
        for i in range(101):
            record=JournalRecord(**self.observation(gen,event_id=f"{i:032x}"))
            res=journal.record(actor,token,record,now=now)
        self.assertEqual(len(res["entries"]),100)
        self.assertEqual(res["entries"][0]["event_id"],f"{100:032x}")
        self.assertNotIn("0"*32,{x["event_id"] for x in res["entries"]})
        # Expired data is trimmed from response and pruned from storage.
        journal.cleanup(now+RETENTION_DAYS*86400)
        with self.store.connect() as db:
            row=db.execute("SELECT private_call_journal FROM accounts WHERE username='desk'").fetchone()[0]
            self.assertEqual(json.loads(row),{"generation":gen,"entries":[]})
        self.assertEqual(self.client.post("/api/session/logout",headers=self.user,json={}).status_code,200)
        with self.assertRaises(JournalConflict):
            journal.record(actor,token,record,now=now)
        self.user=self.login("desk")
        with self.store.connect() as db:
            db.execute("UPDATE accounts SET private_call_journal='bad-json' WHERE username='desk'")
        self.assertEqual(self.client.get(PATH,headers=self.user).status_code,503)
