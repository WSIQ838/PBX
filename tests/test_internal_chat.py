"""Assigned-user chat is opt-in, transactional, bounded, and carrier-independent."""
from pathlib import Path
import sys
import tempfile
import time
import unittest
from uuid import uuid4

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from config import Configuration,Network
from main import create_app
from store import Store
from backup import capture
from internal_chat import InternalChat, AGE
from accounts import Accounts, AuthError
from fastapi.testclient import TestClient

TOKEN="recovery-test-"+"x"*40
ADMIN={"Authorization":"Bearer "+TOKEN}
PASS="strong-account-password-for-chat"
PATH="/api/portal/chat"


class ChatTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        root=Path(tmp.name);self.store=Store(root/"state",root/"generated")
        self.store.save(0,Configuration.model_validate({"extensions":[
            {"number":n,"name":n,"password":"x"*24} for n in ("100","101","102","103")]}))
        self.app=create_app(self.store,TOKEN,Network(sip_security="tls-srtp",sip_port=5061),internal_chat_enabled=True)
        self.client=TestClient(self.app,base_url="https://testserver")
        self.addCleanup(self.client.close)
        self.users={}
        for name,ext in (("sender","100"),("receiver","101"),("outsider","102")):
            self.account(name,ext,create=True)
            self.users[name]=self.login(name)

    def account(self,name,ext,create=False,enabled=True,password=None):
        account={"username":name,"display_name":name,"role":"user","extension":ext,
                 "enabled":enabled,"password":password or (PASS if create else "")}
        return self.client.post("/api/accounts",headers=ADMIN,json={"create":create,"account":account})

    def login(self,name,password=PASS):
        r=self.client.post("/api/session/login",json={"username":name,"password":password})
        self.assertEqual(r.status_code,200,r.text)
        return {"Authorization":"Bearer "+r.json()["token"]}

    def join(self,user,joined=True):
        r=self.client.put(PATH,headers=user,json={"joined":joined})
        self.assertEqual(r.status_code,200,r.text)
        return r.json()

    def peers(self,user):
        r=self.client.get(PATH,headers=user);self.assertEqual(r.status_code,200,r.text)
        return {x["extension"]:x for x in r.json()["peers"]}

    def send(self,user,peer,body="private test message",request_id=None):
        return self.client.post(PATH+"/send",headers=user,json={
            "peer":peer,"body":body,"request_id":request_id or uuid4().hex})

    def thread(self,user,peer):
        return self.client.get(PATH+"/thread",headers=user,params={"peer":peer})

    def test_opt_in_scoped_delivery_read_and_duplicate(self):
        a,b,z=(self.users[x] for x in ("sender","receiver","outsider"))
        self.assertEqual(self.client.get(PATH).status_code,401)
        self.assertEqual(self.client.get(PATH,headers=ADMIN).status_code,403)
        self.assertFalse(self.client.get(PATH,headers=a).json()["joined"])
        with TestClient(self.app) as http:
            self.assertFalse(http.get(PATH,headers=a).json()["enabled"])
            self.assertEqual(http.put(PATH,headers=a,json={"joined":True}).status_code,403)
        self.join(a);self.assertEqual(self.peers(a),{})
        self.join(b);self.join(z)
        aid=self.peers(b)["100"]["id"];bid=self.peers(a)["101"]["id"]
        zid=self.peers(a)["102"]["id"]
        self.assertEqual(self.send(a,aid).status_code,403)
        self.assertEqual(self.send(a,"f"*32).status_code,403)
        message_id=uuid4().hex
        message="<b>Scoped message</b>\nSecond line"
        r=self.send(a,bid,message,message_id);self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(self.send(a,bid,message,message_id).status_code,409)
        self.assertEqual(self.peers(b)["100"]["unread"],1)
        out=self.thread(a,bid).json()["messages"]
        incoming=self.thread(b,aid).json()["messages"]
        self.assertEqual(out[0]["body"],message)
        self.assertEqual(out[0]["direction"],"outgoing")
        self.assertEqual(incoming[0]["direction"],"incoming")
        self.assertFalse(out[0]["read"])
        self.assertEqual(self.thread(z,aid).json()["messages"],[])
        self.assertEqual(self.thread(z,bid).json()["messages"],[])
        self.assertEqual(self.thread(a,zid).json()["messages"],[])
        # Third-party and sender-side attempts cannot mark the recipient's message.
        for user,peer in ((a,bid),(z,aid)):
            self.assertEqual(self.client.post(PATH+"/read",headers=user,json={"peer":peer,"messages":[message_id]}).status_code,200)
        self.assertEqual(self.peers(b)["100"]["unread"],1)
        second=self.send(a,bid,"A later message").json()["id"]
        self.assertEqual(self.client.post(PATH+"/read",headers=b,json={"peer":aid,"messages":[message_id]}).status_code,200)
        self.assertEqual(self.peers(b)["100"]["unread"],1)
        rows=self.thread(a,bid).json()["messages"]
        self.assertTrue(rows[0]["read"]);self.assertFalse(rows[1]["read"]);self.assertEqual(rows[1]["id"],second)
        self.assertNotIn(message,str(self.store.audit_log()))
        self.assertNotIn(message,capture(self.store).model_dump_json())
        self.assertEqual(self.store.read()[1].outbound,[])
        self.assertEqual(self.store.read()[0],1)

    def test_leave_rejoin_and_account_assignment_revoke_old_membership(self):
        a,b=(self.users[x] for x in ("sender","receiver"))
        self.join(a);self.join(b)
        aid=self.peers(b)["100"]["id"];bid=self.peers(a)["101"]["id"]
        self.assertEqual(self.send(a,bid).status_code,200)
        self.join(b,False)
        self.assertEqual(self.thread(a,bid).status_code,403)
        self.assertEqual(self.send(a,bid).status_code,403)
        self.join(b);fresh=self.peers(a)["101"]["id"]
        self.assertNotEqual(bid,fresh)
        self.assertEqual(self.thread(a,fresh).json()["messages"],[])
        self.assertEqual(self.send(a,fresh,"old membership history").status_code,200)
        # Reassignment revokes sessions and both participants' retained views.
        self.assertEqual(self.account("receiver","103").status_code,200)
        self.assertEqual(self.client.get(PATH,headers=b).status_code,401)
        self.assertEqual(self.thread(a,fresh).status_code,403)
        b=self.login("receiver");self.assertFalse(self.client.get(PATH,headers=b).json()["joined"])
        self.join(b);new=self.peers(a)["103"]["id"]
        self.assertNotEqual(new,fresh)
        self.assertEqual(self.thread(b,aid).json()["messages"],[])
        self.assertEqual(self.send(a,new).status_code,200)
        self.assertEqual(self.account("receiver","103",enabled=False).status_code,200)
        self.assertEqual(self.send(a,new).status_code,403)
        with self.store.connect() as c:self.assertEqual(c.execute("SELECT COUNT(*) FROM chat_messages").fetchone()[0],0)

    def test_stale_session_rate_age_and_disable(self):
        a,b=(self.users[x] for x in ("sender","receiver"))
        self.join(a);self.join(b)
        aid=self.peers(b)["100"]["id"];bid=self.peers(a)["101"]["id"]
        for bad in (" ", "\x00", "x"*1001):
            self.assertEqual(self.send(a,bid,bad).status_code,422)
        self.assertEqual(self.send(a,bid,"x"*9000).status_code,413)
        for _ in range(10):self.assertEqual(self.send(a,bid).status_code,200)
        self.assertEqual(self.send(a,bid).status_code,429)
        with self.store.connect() as c:
            c.execute("UPDATE chat_messages SET at=?",(int(time.time())-AGE-1,))
        self.assertEqual(self.thread(b,aid).json()["messages"],[])
        self.assertEqual(self.send(a,bid).status_code,200)
        actor=Accounts(self.store).resolve(a["Authorization"][7:])
        self.assertEqual(self.client.post("/api/session/logout",headers=a,json={}).status_code,200)
        with self.assertRaises(AuthError):
            InternalChat(self.store,True).thread(actor,a["Authorization"],bid)
        disabled=InternalChat(self.store,False)
        with self.store.connect() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM chat_members").fetchone()[0],0)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM chat_messages").fetchone()[0],0)
        self.assertFalse(disabled.enabled)


if __name__=="__main__":
    unittest.main()
