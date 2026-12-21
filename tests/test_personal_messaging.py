"""Dedicated-line scope and lifecycle, with no carrier network activity."""
from datetime import datetime,timezone
from pathlib import Path
import sys,tempfile,time,unittest,json
from unittest.mock import patch
from uuid import uuid4
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from backup import capture
from config import Configuration,Network
from inbox import InboxWriter,Origination
from main import create_app
from messaging import Messaging,SendMessage
from personal_messaging import PersonalMessaging
from store import Store
from volume_backup import sanitize_restored_state,VOLUMES
from fastapi.testclient import TestClient

TOKEN="test-personal-messaging-"+"x"*40
ADMIN={"Authorization":"Bearer "+TOKEN}
PW="strong-dedicated-account-password"
SENDER="+12025550101"
PEER="+12025550102"
OTHER="+12025550103"
MEDIA="https://media.example.invalid/test.jpg"
PATH="/api/portal/sms"
OWNER="/api/messaging/owner"
NET=Network(sip_security="tls-srtp",sip_port=5061)

class PersonalMessagingTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name)
        self.store=Store(self.root/"state",self.root/"generated")
        self.store.save(0,Configuration.model_validate({"extensions":[
            {"number":n,"name":n,"password":"x"*24} for n in ("101","102","103")]}))
        self.inbox=self.root/"inbox.sqlite3"
        self.writer=InboxWriter(self.inbox,[SENDER,"+12025550104"],[PEER,OTHER,"+12025550105"],
                                json.dumps({SENDER:[PEER,OTHER],"+12025550104":["+12025550105"]}))
        self.key=self.root/"key";self.key.write_text("synthetic-disposable-key-12345678")
        self.m=Messaging(self.store,"preview",SENDER,[PEER,OTHER],[MEDIA],self.key,
                         transport=lambda *args:self.fail("Network in preview"),history=True,
                         additional_lines=json.dumps({"+12025550104":["+12025550105"]}))
        self.app=create_app(self.store,TOKEN,NET,messaging=self.m,inbox_path=self.inbox,personal_messaging_enabled=True)
        self.c=TestClient(self.app,base_url="https://testserver");self.addCleanup(self.c.close)
        self.auth={}
        for name,ext in (("owner","101"),("other","102")):
            self.account(name,ext,True);self.auth[name]=self.login(name)
        self.owner=self.auth["owner"];self.other=self.auth["other"]

    def account(self,name,ext,create=False,password=""):
        r=self.c.post("/api/accounts",headers=ADMIN,json={"create":create,"account":{
            "username":name,"display_name":name,"role":"user","extension":ext,"password":PW if create else password,"enabled":True}})
        self.assertEqual(r.status_code,200,r.text)
    def login(self,name,password=PW):
        r=self.c.post("/api/session/login",json={"username":name,"password":password})
        self.assertEqual(r.status_code,200,r.text)
        return {"Authorization":"Bearer "+r.json()["token"]}
    def assign(self,name="owner",extension="101",**kw):
        return self.c.post(OWNER,headers=ADMIN,json={"username":name,"extension":extension,
            "revision":1,"confirmed":True,**kw})
    def send(self,auth,grant,**kw):
        return self.c.post(PATH+"/send",headers=auth,json={"grant_id":grant,"to":PEER,"body":"<script>new test</script>",
            "media":MEDIA,"confirmed":True,"request_id":uuid4().hex,**kw})
    def thread(self,auth,grant,peer=PEER):
        return self.c.get(PATH+"/thread",headers=auth,params={"grant_id":grant,"peer":peer})
    def message(self,body,when,peer=PEER):
        return self.writer.ingest(Origination.model_validate({"type":"mo","from":peer,"to":SENDER,"body":body,
            "media":[MEDIA],"received_at":datetime.fromtimestamp(when,timezone.utc).isoformat()}))

    def test_exact_assignment_and_new_history_only(self):
        self.assertEqual(self.c.get(PATH).status_code,401)
        self.assertEqual(self.c.get(PATH,headers=ADMIN).status_code,403)
        self.assertFalse(self.c.get(PATH,headers=self.owner).json()["enabled"])
        self.assertEqual(self.c.get(OWNER,headers=self.owner).status_code,403)
        old=SendMessage(request_id=uuid4().hex,to=PEER,body="old administrator message",confirmed=True)
        self.assertEqual(self.c.post("/api/messaging/send",headers=ADMIN,json=old.model_dump()).status_code,200)
        now=int(time.time())
        self.message("old inbound",now-60)
        self.assertEqual(self.assign(revision=0).status_code,409)
        self.assertEqual(self.assign(extension="103").status_code,403)
        r=self.assign();self.assertEqual(r.status_code,200,r.text)
        grant=r.json()["grant"]["id"];since=r.json()["grant"]["since"]
        self.assertEqual(self.assign("other","102").status_code,409)
        self.assertEqual(self.c.post("/api/messaging/send",headers=ADMIN,json=old.model_copy(update={"request_id":uuid4().hex}).model_dump()).status_code,409)
        self.assertEqual(self.c.get(PATH,headers=self.owner).json()["grant_id"],grant)
        self.assertFalse(self.c.get(PATH,headers=self.other).json()["enabled"])
        self.assertEqual(self.thread(self.other,grant).status_code,403)
        self.assertEqual(self.send(self.other,grant).status_code,403)
        self.assertEqual(self.send(self.owner,"a"*32).status_code,403)
        self.assertEqual(self.send(self.owner,grant,to="+12025550104").status_code,422)
        self.assertEqual(self.send(self.owner,grant,media="https://unapproved.example.invalid/").status_code,422)
        self.assertEqual(self.send(self.owner,grant,confirmed=False).status_code,422)
        # Test synthetic late callback and new receipt at/after the grant boundary,
        # independently of elapsed wall-clock time.
        with patch("inbox.time.time",return_value=since+1):
            self.message("delayed old",since-1)
            self.message("new inbound",since)
            self.message("other peer",since,OTHER)
        with patch("inbox.time.time",return_value=since-1):
            self.message("received before grant",since)
        msgid=uuid4().hex
        r=self.send(self.owner,grant,request_id=msgid)
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json(),{"request_id":msgid,"status":"preview","mode":"preview"})
        self.assertEqual(self.send(self.owner,grant,request_id=msgid).status_code,409)
        r=self.thread(self.owner,grant)
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual({m["body"] for m in r.json()["messages"]},{"new inbound","<script>new test</script>"})
        self.assertNotIn("media.example",r.text)
        self.assertEqual(r.headers["cache-control"],"no-store")
        self.assertEqual([m["body"] for m in self.thread(self.owner,grant,OTHER).json()["messages"]],["other peer"])
        self.assertEqual(self.thread(self.owner,grant,"+12025550104").status_code,403)
        with self.store.connect() as c:
            self.assertNotIn("new test",str(c.execute("SELECT * FROM audit").fetchall()))
        for _ in range(9):self.assertEqual(self.send(self.owner,grant).status_code,200)
        self.assertEqual(self.send(self.owner,grant).status_code,429)

    def test_primary_assignment_does_not_block_secondary_admin_line(self):
        grant=self.assign().json()["grant"]["id"]
        secondary="+12025550104";other="+12025550105"
        self.assertEqual([row["admin_send"] for row in self.c.get("/api/messaging",headers=ADMIN).json()["lines"]],[False,True])
        self.assertEqual(self.send(self.owner,grant,sender=secondary,to=other).status_code,422)
        self.assertEqual(self.send(self.other,grant,sender=secondary,to=other).status_code,403)
        r=self.c.post("/api/messaging/send",headers=ADMIN,json={"sender":secondary,"to":other,"body":"secondary admin preview",
                      "confirmed":True,"request_id":uuid4().hex})
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(self.thread(self.owner,grant).json()["messages"],[])
        self.assertEqual(self.c.get(PATH,headers=self.owner).json()["recipients"],[PEER,OTHER])
        self.assertEqual(self.c.get(PATH,headers=self.owner).json()["sender"],SENDER)

    def test_multiple_dedicated_users_exact_grants_and_boundaries(self):
        secondary="+12025550104";second_peer="+12025550105"
        primary=self.assign().json()["grant"]
        self.assertEqual(self.assign(sender=secondary).status_code,409)
        self.assertEqual(self.assign("other","102",sender="+12025550106").status_code,403)
        # Old secondary admin history is not visible to the later assigned user.
        self.assertEqual(self.c.post("/api/messaging/send",headers=ADMIN,json={
            "sender":secondary,"to":second_peer,"body":"old secondary admin preview","confirmed":True,
            "request_id":uuid4().hex}).status_code,200)
        r=self.assign("other","102",sender=secondary)
        self.assertEqual(r.status_code,200,r.text)
        second=r.json()["grant"];self.assertEqual(r.json()["sender"],secondary)
        self.assertNotEqual(primary["id"],second["id"])
        self.assertEqual([line["admin_send"] for line in self.c.get("/api/messaging",headers=ADMIN).json()["lines"]],[False,False])
        self.assertEqual(self.c.get(PATH,headers=self.other).json()["sender"],secondary)
        self.assertEqual(self.c.get(PATH,headers=self.other).json()["recipients"],[second_peer])
        self.assertEqual(self.thread(self.other,second["id"],second_peer).json()["messages"],[])
        self.assertEqual(self.thread(self.owner,second["id"],second_peer).status_code,403)
        self.assertEqual(self.thread(self.other,second["id"],PEER).status_code,403)
        self.assertEqual(self.send(self.other,primary["id"],to=PEER).status_code,403)
        self.assertEqual(self.send(self.other,second["id"],sender=SENDER,to=PEER).status_code,422)
        self.assertEqual(self.send(self.owner,primary["id"],to=second_peer).status_code,422)
        self.assertEqual(self.send(self.other,second["id"],to=second_peer,body="secondary outgoing").status_code,200)
        self.assertEqual(self.send(self.owner,primary["id"],body="primary outgoing").status_code,200)
        for line,peer,body in ((SENDER,PEER,"primary new incoming"),(secondary,second_peer,"secondary new incoming")):
            since=max(primary["since"],second["since"])
            with patch("inbox.time.time",return_value=since+1):
                self.writer.ingest(Origination.model_validate({"type":"mo","to":line,"from":peer,
                    "body":body,"received_at":datetime.fromtimestamp(since,timezone.utc).isoformat()}))
                self.writer.ingest(Origination.model_validate({"type":"mo","to":line,"from":peer,
                    "body":"late old callback","received_at":datetime.fromtimestamp(since-10,timezone.utc).isoformat()}))
        self.assertEqual({r["body"] for r in self.thread(self.owner,primary["id"]).json()["messages"]},{"primary outgoing","primary new incoming"})
        self.assertEqual({r["body"] for r in self.thread(self.other,second["id"],second_peer).json()["messages"]},{"secondary outgoing","secondary new incoming"})
        # Revoke one line independently and deny the stale grant and old data.
        self.assertEqual(self.c.post(OWNER+"/revoke",headers=ADMIN,json={"grant_id":second["id"]}).status_code,200)
        self.assertEqual(self.thread(self.other,second["id"],second_peer).status_code,403)
        self.assertTrue(self.c.get(PATH,headers=self.owner).json()["enabled"])
        replacement=self.assign("other","102",sender=secondary).json()["grant"]
        self.assertNotEqual(second["id"],replacement["id"])
        # Outbound history cannot survive assignment changes even when timestamps tie.
        self.assertNotIn("secondary outgoing",str(self.thread(self.other,replacement["id"],second_peer).json()))
        self.account("other","103")
        self.assertIsNone(self.c.get(OWNER,headers=ADMIN).json()["lines"][1]["grant"])
        self.assertEqual(self.c.get(PATH,headers=self.other).status_code,401)
        self.assertTrue(self.c.get(PATH,headers=self.owner).json()["enabled"])

    def test_secondary_policy_change_and_full_restore_clear_only_intended_scope(self):
        secondary="+12025550104";second_peer="+12025550105"
        first=self.assign().json()["grant"]
        second=self.assign("other","102",sender=secondary).json()["grant"]
        self.send(self.other,second["id"],to=second_peer)
        narrowed=Messaging(self.store,"preview",SENDER,[PEER,OTHER],[MEDIA],history=True,
                          additional_lines=json.dumps({secondary:[PEER]}))
        line=PersonalMessaging(self.store,narrowed,self.inbox,True)
        self.assertEqual(line.admin_status()["grant"]["id"],first["id"])
        self.assertIsNone(line.admin_status()["lines"][1]["grant"])
        self.assertEqual(self.thread(self.other,second["id"],second_peer).status_code,403)
        second=self.assign("other","102",sender=secondary).json()["grant"] # original scope fixture
        self.assertEqual(self.send(self.other,second["id"],to=second_peer).status_code,200)
        self.assertNotIn("portal_sms_secondary_grants",str(capture(self.store)))
        for name in VOLUMES:(self.root/name).mkdir(exist_ok=True)
        sanitize_restored_state(self.root)
        with self.store.connect() as c:
            for table in ("portal_sms_grant","portal_sms_secondary_grants","portal_sms_attempts"):
                self.assertEqual(c.execute("SELECT COUNT(*) FROM "+table).fetchone()[0],0)

    def test_revocation_reassignment_credentials_and_restore(self):
        grant=self.assign().json()["grant"]["id"]
        self.send(self.owner,grant)
        self.assertEqual(self.c.post(OWNER+"/revoke",headers=ADMIN,json={"grant_id":"f"*32}).status_code,409)
        self.assertEqual(self.c.post(OWNER+"/revoke",headers=ADMIN,json={"grant_id":grant}).status_code,200)
        self.assertEqual(self.thread(self.owner,grant).status_code,403)
        self.assertEqual(self.send(self.owner,grant).status_code,403)
        new=self.assign("other","102").json()["grant"]["id"]
        self.assertNotEqual(grant,new)
        self.assertEqual(self.thread(self.other,new).json()["messages"],[])
        self.assertEqual(self.send(self.other,grant).status_code,403)
        self.account("other","103")
        self.assertEqual(self.c.get(PATH,headers=self.other).status_code,401)
        self.assertIsNone(self.c.get(OWNER,headers=ADMIN).json()["grant"])
        self.other=self.login("other")
        newer=self.assign("other","103").json()["grant"]["id"]
        self.assertEqual(self.send(self.other,newer).status_code,200)
        self.account("other","103",password="changed-dedicated-password-123")
        self.assertIsNone(self.c.get(OWNER,headers=ADMIN).json()["grant"])
        self.other=self.login("other","changed-dedicated-password-123")
        grant=self.assign("other","103").json()["grant"]["id"]
        self.send(self.other,grant)
        snapshot=capture(self.store)
        self.assertNotIn("portal_sms",str(snapshot))
        for name in VOLUMES:(self.root/name).mkdir(exist_ok=True)
        sanitize_restored_state(self.root)
        self.assertIsNone(self.c.get(OWNER,headers=ADMIN).json()["grant"])
        self.assertEqual(self.c.get(PATH,headers=self.other).status_code,401)
        with self.store.connect() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM portal_sms_attempts").fetchone()[0],0)

    def test_https_opt_in_and_policy_change(self):
        grant=self.assign().json()["grant"]["id"]
        with TestClient(self.app) as http:
            self.assertFalse(http.get(PATH,headers=self.owner).json()["enabled"])
            self.assertEqual(http.post(PATH+"/send",headers=self.owner,json={"grant_id":grant,"to":PEER,"request_id":uuid4().hex,"body":"no","confirmed":True}).status_code,403)
            self.assertEqual(http.post(OWNER,headers=ADMIN,json={"username":"owner","extension":"101","revision":1,"confirmed":True}).status_code,403)
        with self.assertRaises(RuntimeError):
            create_app(self.store,TOKEN,Network(),messaging=self.m,inbox_path=self.inbox,personal_messaging_enabled=True)
        with self.assertRaises(RuntimeError):
            create_app(self.store,TOKEN,NET,messaging=self.m,personal_messaging_enabled=True)
        # A changed approved recipient policy invalidates the grant at restart.
        alternative=Messaging(self.store,"preview",SENDER,[PEER],[MEDIA],history=True)
        line=PersonalMessaging(self.store,alternative,self.inbox,True)
        self.assertIsNone(line.admin_status()["grant"])
        self.assertEqual(self.thread(self.owner,grant).status_code,403)

    def test_live_mock_only_explicit_authority_shared_limit(self):
        calls=[]
        def transport(key,method,path,payload=None):
            calls.append((method,path,payload))
            return {"id":"synthetic-message-001","status":"queued"}
        live=Messaging(self.store,"live",SENDER,[PEER],[MEDIA],self.key,daily_limit=1,transport=transport,history=True)
        live_app=create_app(self.store,TOKEN,NET,messaging=live,inbox_path=self.inbox,personal_messaging_enabled=True)
        with TestClient(live_app,base_url="https://testserver") as client:
            original=self.c;self.c=client
            try:
                grant=self.assign().json()["grant"]["id"]
                self.assertEqual(self.send(self.other,grant).status_code,403)
                self.assertEqual(calls,[])
                result=self.send(self.owner,grant)
                self.assertEqual(result.status_code,200,result.text)
                self.assertEqual(result.json()["status"],"queued")
                self.assertNotIn("provider_id",result.json())
                self.assertEqual(len(calls),1)
                self.assertEqual(calls[0][2]["to"],PEER);self.assertEqual(calls[0][2]["from"],SENDER)
                self.assertEqual(calls[0][2]["media"],[MEDIA])
                self.assertEqual(self.send(self.owner,grant).status_code,429)
                self.assertEqual(len(calls),1)
                self.c.post(OWNER+"/revoke",headers=ADMIN,json={"grant_id":grant})
                grant=self.assign("other","102").json()["grant"]["id"]
                self.assertEqual(self.send(self.other,grant).status_code,429)
                self.assertEqual(len(calls),1)
            finally:self.c=original

    def test_live_mock_secondary_owner_uses_its_own_sender_and_global_limit(self):
        secondary="+12025550104";second_peer="+12025550105";calls=[]
        def transport(key,method,path,payload=None):
            calls.append((method,path,payload))
            return {"id":"synthetic-secondary-001","status":"queued"}
        live=Messaging(self.store,"live",SENDER,[PEER],[MEDIA],self.key,daily_limit=1,transport=transport,history=True,
                       additional_lines=json.dumps({secondary:[second_peer]}))
        live_app=create_app(self.store,TOKEN,NET,messaging=live,inbox_path=self.inbox,personal_messaging_enabled=True)
        with TestClient(live_app,base_url="https://testserver") as client:
            original=self.c;self.c=client
            try:
                first=self.assign().json()["grant"]["id"]
                second=self.assign("other","102",sender=secondary).json()["grant"]["id"]
                self.assertEqual(self.send(self.other,second,sender=SENDER,to=PEER).status_code,422)
                self.assertEqual(calls,[])
                r=self.send(self.other,second,to=second_peer)
                self.assertEqual(r.status_code,200,r.text)
                self.assertEqual(calls[0][2]["from"],secondary)
                self.assertEqual(calls[0][2]["to"],second_peer)
                self.assertNotIn("provider_id",r.json())
                self.assertEqual(self.send(self.owner,first).status_code,429)
                self.assertEqual(len(calls),1)
            finally:self.c=original

if __name__=="__main__":unittest.main()
