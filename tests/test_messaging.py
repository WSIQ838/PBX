"""Voxtelesys contract tests using an injected transport; no network activity."""
from pathlib import Path
from datetime import datetime,timezone
import time
import json
import sys,tempfile,unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from messaging import Messaging,SendMessage,MessageLimited,MessageConflict
from inbox import InboxWriter,Origination
from main import create_app
from config import Network
from store import Store
from fastapi.testclient import TestClient
TOKEN="test-"+("a"*40)
SENDER="+12025550101"
RECIPIENT="+12025550102"
MEDIA="https://media.example.invalid/sample.jpg"

class MessagingTests(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory();self.root=Path(self.t.name)
        self.store=Store(self.root/"state",self.root/"generated")
        self.key=self.root/"key";self.key.write_text("disposable_fake_api_key_123456")
    def tearDown(self):self.t.cleanup()
    def request(self,n=1,**kwargs):
        return SendMessage(**{"request_id":f"{n:032x}","to":RECIPIENT,"body":"Approved test message","confirmed":True,**kwargs})
    def make(self,mode,transport):
        return Messaging(self.store,mode,SENDER,[RECIPIENT],[MEDIA],self.key,daily_limit=2,transport=transport)
    def test_preview_does_not_contact_provider_and_deduplicates(self):
        m=self.make("preview",lambda *_:self.fail("Provider request in preview"))
        self.assertEqual(m.send(self.request(),"admin")["status"],"preview")
        with self.assertRaises(MessageConflict):m.send(self.request(),"admin")
        with self.assertRaises(ValueError):m.send(self.request(2,to="+12025550103"),"admin")
        with self.assertRaises(ValueError):m.send(self.request(2,media="https://other.example.invalid/x"),"admin")
        self.assertNotIn("Approved test message",str(m.listing()))
    def test_live_contract_limits_status_and_ambiguous_no_retry(self):
        calls=[]
        def transport(key,method,path,payload=None):
            calls.append((method,path,payload))
            if method=="GET":return {"id":"provider-123","status":"delivered","from":SENDER[1:],"to":RECIPIENT[1:]}
            if len(calls)>2:raise TimeoutError()
            return {"id":"provider-123","status":"queued"}
        m=self.make("live",transport)
        with patch("messaging.time.time",return_value=1700000000):
            out=m.send(self.request(media=MEDIA),"admin")
            self.assertEqual(out["status"],"queued")
            self.assertEqual(calls[0],("POST","/api/v2/sms",{"to":RECIPIENT,"from":SENDER,"body":"Approved test message","tag":"0"*31+"1","media":[MEDIA]}))
            self.assertEqual(m.refresh(out["request_id"])["status"],"delivered")
            with self.assertRaises(MessageLimited):m.send(self.request(2),"admin")
        with patch("messaging.time.time",return_value=1700000061):
            self.assertEqual(m.send(self.request(2),"admin")["status"],"unknown")
            with self.assertRaises(MessageConflict):m.send(self.request(2),"admin")
        with patch("messaging.time.time",return_value=1700000122):
            with self.assertRaises(MessageLimited):m.send(self.request(3),"admin")
        self.assertEqual(len(calls),3)
    def test_api_role_and_default_disabled(self):
        h={"Authorization":"Bearer "+TOKEN}
        with TestClient(create_app(self.store,TOKEN,Network())) as c:
            self.assertFalse(c.get("/api/messaging",headers=h).json()["enabled"])
            self.assertEqual(c.post("/api/messaging/send",headers=h,json=self.request().model_dump()).status_code,403)
        m=self.make("preview",lambda *_:self.fail("network"))
        with TestClient(create_app(self.store,TOKEN,Network(),messaging=m)) as c:
            self.assertEqual(c.get("/api/messaging").status_code,401)
            self.assertEqual(c.post("/api/messaging/send",headers=h,json=self.request().model_dump()).json()["status"],"preview")
            self.assertEqual(c.post("/api/messaging/send",headers=h,json=self.request().model_dump()).status_code,409)
            self.assertEqual(c.post("/api/messaging/send",headers=h,json={**self.request(2).model_dump(),"confirmed":False}).status_code,422)

    def test_opt_in_conversation_history_exact_pair_and_retention(self):
        def no_network(*_):self.fail("Network use in preview")
        default=self.make("preview",no_network)
        default.send(self.request(1,body="old unretained body"),"admin")
        with self.store.connect() as c:
            self.assertIsNone(c.execute("SELECT name FROM sqlite_master WHERE name='message_text_history'").fetchone())
        m=Messaging(self.store,"preview",SENDER,[RECIPIENT,"+12025550103"],[MEDIA],self.key,
                    transport=no_network,history=True)
        m.send(self.request(2,body="<b>outbound synthetic</b>",media=MEDIA),"admin")
        m.send(self.request(3,to="+12025550103",body="another peer"),"admin")
        inbox_path=self.root/"inbox.sqlite3"
        writer=InboxWriter(inbox_path,[SENDER],[RECIPIENT,"+12025550103"])
        for sender,body in ((RECIPIENT,"inbound synthetic"),("+12025550103","other incoming")):
            writer.ingest(Origination.model_validate({"type":"mo","to":SENDER,"from":sender,"body":body,
                "received_at":datetime.now(timezone.utc).isoformat(),"media":[MEDIA]}))
        h={"Authorization":"Bearer "+TOKEN}
        route="/api/messaging/conversation"
        with TestClient(create_app(self.store,TOKEN,Network(),messaging=m,inbox_path=inbox_path)) as c:
            self.assertEqual(c.get(route,params={"peer":RECIPIENT}).status_code,401)
            self.assertEqual(c.get(route,params={"peer":"+12025550104"},headers=h).status_code,422)
            result=c.get(route,params={"peer":RECIPIENT},headers=h)
            self.assertEqual(result.status_code,200,result.text)
            self.assertEqual(result.headers["cache-control"],"no-store")
            conv=result.json()
            self.assertEqual((conv["sender"],conv["peer"]),(SENDER,RECIPIENT))
            self.assertEqual({x["body"] for x in conv["messages"]},{"<b>outbound synthetic</b>","inbound synthetic"})
            self.assertEqual({x["status"] for x in conv["messages"]},{"preview","received"})
            self.assertTrue(conv["inbound_ready"])
            self.assertEqual([x["at"] for x in conv["messages"]],sorted(x["at"] for x in conv["messages"]))
            self.assertNotIn(MEDIA,str(conv))
            self.assertNotIn("old unretained body",str(conv))
            password="Operator-secret-12345678"
            self.assertEqual(c.post("/api/accounts",headers=h,json={"create":True,"account":{
                "username":"ops","display_name":"Ops","role":"operator","password":password}}).status_code,200)
            login=c.post("/api/session/login",json={"username":"ops","password":password}).json()["token"]
            self.assertEqual(c.get(route,params={"peer":RECIPIENT},headers={"Authorization":"Bearer "+login}).status_code,403)
        with self.store.connect() as c:
            c.execute("UPDATE message_attempts SET timestamp=? WHERE request_id=?",(int(time.time())-31*86400,f"{2:032x}"))
        m.prune_history()
        self.assertEqual(m.conversation(RECIPIENT),([],False))
        with self.store.connect() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM message_text_history WHERE request_id=?",(f"{2:032x}",)).fetchone()[0],0)
        with TestClient(create_app(self.store,TOKEN,Network(),messaging=default)) as c:
            self.assertEqual(c.get(route,params={"peer":RECIPIENT},headers=h).status_code,403)


    def test_multiple_admin_lines_exact_pairs_and_inbound_isolation(self):
        secondary="+12025550104";other="+12025550105"
        m=Messaging(self.store,"preview",SENDER,[RECIPIENT],history=True,
                    additional_lines=json.dumps({secondary:[other]}),transport=lambda *_:self.fail("network in preview"))
        inbox_path=self.root/"inbox.sqlite3"
        writer=InboxWriter(inbox_path,[SENDER,secondary],[RECIPIENT,other],
                           json.dumps({SENDER:[RECIPIENT],secondary:[other]}))
        def event(line,peer,body):
            return Origination.model_validate({"type":"mo","to":line,"from":peer,"body":body,
                 "received_at":datetime.now(timezone.utc).isoformat()})
        self.assertTrue(writer.ingest(event(SENDER,RECIPIENT,"primary incoming")))
        self.assertTrue(writer.ingest(event(secondary,other,"secondary incoming")))
        self.assertFalse(writer.ingest(event(SENDER,other,"denied cross pair")))
        h={"Authorization":"Bearer "+TOKEN}
        with TestClient(create_app(self.store,TOKEN,Network(),messaging=m,inbox_path=inbox_path)) as c:
            self.assertEqual(c.get("/api/messaging",headers=h).json()["lines"],[
                {"sender":SENDER,"recipients":[RECIPIENT],"admin_send":True},
                {"sender":secondary,"recipients":[other],"admin_send":True}])
            for i,line,peer,msg in ((1,SENDER,RECIPIENT,"primary outgoing"),(2,secondary,other,"secondary outgoing")):
                r=c.post("/api/messaging/send",headers=h,json=self.request(i,sender=line,to=peer,body=msg).model_dump())
                self.assertEqual(r.status_code,200,r.text)
            for line,peer in ((SENDER,other),(secondary,RECIPIENT),("+12025550106",other)):
                self.assertEqual(c.post("/api/messaging/send",headers=h,json=self.request(9,sender=line,to=peer).model_dump()).status_code,422)
                self.assertEqual(c.get("/api/messaging/conversation",headers=h,params={"sender":line,"peer":peer}).status_code,422)
            for line,peer,label in ((SENDER,RECIPIENT,"primary"),(secondary,other,"secondary")):
                r=c.get("/api/messaging/conversation",headers=h,params={"sender":line,"peer":peer})
                self.assertEqual(r.status_code,200,r.text)
                self.assertEqual({row["body"] for row in r.json()["messages"]},{label+" incoming",label+" outgoing"})
            self.assertEqual({row["sender"] for row in m.listing()},{SENDER,secondary})
        for bad in ('[]','{"bad":["+12025550102"]}',json.dumps({SENDER:[other]}),
                    json.dumps({secondary:[SENDER]}),json.dumps({secondary:[other,other]}),
                    '{"'+secondary+'":["'+other+'"],"'+secondary+'":["'+other+'"]}'):
            with self.assertRaises(ValueError):Messaging(self.store,"preview",SENDER,[RECIPIENT],additional_lines=bad)

    def test_global_live_limit_and_exact_stored_origin_refresh(self):
        secondary="+12025550104";other="+12025550105";calls=[];wrong=False
        def transport(key,method,path,payload=None):
            calls.append((method,path,payload))
            if method=="POST":return {"id":"provider-id-"+str(len(calls)),"status":"queued"}
            return {"id":"provider-id-2","status":"delivered","from":SENDER if wrong else secondary,"to":other}
        m=Messaging(self.store,"live",SENDER,[RECIPIENT],key_file=self.key,transport=transport,
                    additional_lines=json.dumps({secondary:[other]}),daily_limit=2)
        with patch("messaging.time.time",return_value=1700000000):
            m.send(self.request(),"admin")
            with self.assertRaises(MessageLimited):m.send(self.request(2,sender=secondary,to=other),"admin")
        with patch("messaging.time.time",return_value=1700000061):
            r=m.send(self.request(2,sender=secondary,to=other),"admin")
            self.assertEqual(calls[1][2]["from"],secondary)
            wrong=True
            with self.assertRaises(ValueError):m.refresh(r["request_id"])
            wrong=False
            self.assertEqual(m.refresh(r["request_id"])["status"],"delivered")
        with patch("messaging.time.time",return_value=1700000122):
            with self.assertRaises(MessageLimited):m.send(self.request(3),"admin")
        narrowed=Messaging(self.store,"live",SENDER,[RECIPIENT],key_file=self.key,transport=transport)
        with self.assertRaises(ValueError):narrowed.refresh(r["request_id"])

    def test_legacy_attempts_origin_only_from_existing_history(self):
        # Reconstruct the pre-multi-line database exactly, without guesswork.
        with self.store.connect() as c:
            c.execute("""CREATE TABLE message_attempts(request_id TEXT PRIMARY KEY,timestamp INTEGER NOT NULL,
              actor TEXT NOT NULL,recipient TEXT NOT NULL,mode TEXT NOT NULL,kind TEXT NOT NULL,
              provider_id TEXT NOT NULL DEFAULT '',status TEXT NOT NULL)""")
            c.execute("CREATE TABLE message_text_history(request_id TEXT PRIMARY KEY,sender TEXT NOT NULL,body TEXT NOT NULL)")
            for i in (1,2):
                c.execute("INSERT INTO message_attempts VALUES(?,?,?,?,?,?,?,?)",(f"{i:032x}",int(time.time()),"admin",RECIPIENT,"live","SMS","provider-123","queued"))
            c.execute("INSERT INTO message_text_history VALUES(?,?,?)",(f"{1:032x}",SENDER,"unambiguous recorded sender"))
        def get(*args):return {"id":"provider-123","status":"delivered","from":SENDER,"to":RECIPIENT}
        m=Messaging(self.store,"live",SENDER,[RECIPIENT],key_file=self.key,transport=get,history=True)
        origins={r["request_id"]:r["sender"] for r in m.listing()}
        self.assertEqual(origins,{f"{1:032x}":SENDER,f"{2:032x}":""})
        self.assertEqual(m.refresh(f"{1:032x}")["status"],"delivered")
        with self.assertRaises(ValueError):m.refresh(f"{2:032x}")
