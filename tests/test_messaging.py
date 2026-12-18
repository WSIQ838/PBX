"""Voxtelesys contract tests using an injected transport; no network activity."""
from pathlib import Path
import sys,tempfile,unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from messaging import Messaging,SendMessage,MessageLimited,MessageConflict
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
