"""Synthetic MO notifications: no remote provider requests."""
from pathlib import Path
from tempfile import TemporaryDirectory
from datetime import datetime, timezone, timedelta
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from fastapi.testclient import TestClient
from inbox import InboxWriter, inbox_listing, Origination
from inbox_gateway import create_gateway
from main import create_app
from config import Network
from store import Store

TOKEN="a"*64
ADMIN="b"*64
SENDER="+12025550101"
RECIPIENT="+12025550102"

class InboxTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.path=self.root/"inbox.sqlite3"
        self.writer=InboxWriter(self.path,[RECIPIENT],[SENDER])
        self.client=TestClient(create_gateway(self.writer,TOKEN))
        self.event={"type":"mo","from":SENDER,"to":RECIPIENT,"body":"<script>synthetic only</script>",
                    "media":["https://example.invalid/private/signed?key=not-stored"],
                    "received_at":datetime.now(timezone.utc).isoformat()}
        self.auth={"Authorization":"Bearer "+TOKEN}
        self.route="/webhooks/voxtelesys/mo"

    def tearDown(self):
        self.client.close()
        self.tmp.cleanup()

    def test_bearer_scope_deduplication_and_media_never_retained(self):
        self.assertEqual(self.client.post(self.route,json=self.event).status_code,401)
        self.assertEqual(self.client.post(self.route,json=self.event,headers={"Authorization":"Bearer "+ADMIN}).status_code,401)
        self.assertEqual(self.client.post(self.route,json=self.event,headers=self.auth).status_code,204)
        self.assertEqual(self.client.post(self.route,json={**self.event,"from":SENDER[1:]},headers=self.auth).status_code,204)
        listing=inbox_listing(self.path)
        self.assertTrue(listing["ready"])
        self.assertEqual(len(listing["messages"]),1)
        self.assertEqual(listing["messages"][0]["body"],self.event["body"])
        self.assertEqual(listing["messages"][0]["media_count"],1)
        self.assertNotIn(b"not-stored",self.path.read_bytes())
        self.assertNotIn("media",listing["messages"][0])
        for change in ({"from":"+12025550103"},{"to":"+12025550104"},
                       {"received_at":(datetime.now(timezone.utc)-timedelta(days=31)).isoformat()}):
            self.assertEqual(self.client.post(self.route,json={**self.event,**change},headers=self.auth).status_code,204)
        self.assertEqual(len(inbox_listing(self.path)["messages"]),1)
        self.assertEqual(inbox_listing(self.path,sender="+12025550103")["messages"],[])

    def test_payload_validation_and_limits(self):
        for bad in ({"type":"dlr"},{"received_at":"2026-12-17T08:00:00"},{"from":"foo"},
                    {"media":["http://example.invalid/"]},{"media":["https://user:password@example.invalid/"]},{"body":"x"*2001},{"unexpected":1}):
            self.assertEqual(self.client.post(self.route,json={**self.event,**bad},headers=self.auth).status_code,422)
        self.assertEqual(self.client.post(self.route,content=b"x"*17000,headers={**self.auth,"Content-Type":"application/json"}).status_code,413)
        self.assertEqual(self.client.post(self.route,content=b"x",headers=self.auth).status_code,415)
        self.assertEqual(inbox_listing(self.path)["messages"],[])

    def test_admin_only_view_and_disabled_default(self):
        store=Store(self.root/"state",self.root/"generated")
        api=TestClient(create_app(store,ADMIN,Network(),inbox_path=self.path))
        auth={"Authorization":"Bearer "+ADMIN}
        self.assertEqual(api.get("/api/messaging/inbox").status_code,401)
        self.client.post(self.route,json=self.event,headers=self.auth)
        response=api.get("/api/messaging/inbox",headers=auth)
        self.assertEqual(response.status_code,200)
        self.assertEqual(len(response.json()["messages"]),1)
        password="Operator-secret-12345678"
        response=api.post("/api/accounts",headers=auth,json={"create":True,"account":{"username":"ops","display_name":"Ops","role":"operator","password":password}})
        self.assertEqual(response.status_code,200,response.text)
        session=api.post("/api/session/login",json={"username":"ops","password":password}).json()["token"]
        self.assertEqual(api.get("/api/messaging/inbox",headers={"Authorization":"Bearer "+session}).status_code,403)
        self.assertEqual(api.get("/api/messaging/inbox?sender=not-number",headers=auth).status_code,422)
        self.assertFalse(TestClient(create_app(store,ADMIN,Network())).get("/api/messaging/inbox",headers=auth).json()["enabled"])

    def test_pagination_and_retention(self):
        for i in range(101):
            self.writer.ingest(Origination.model_validate({**self.event,"body":str(i)}))
        listing=inbox_listing(self.path)
        self.assertEqual(len(listing["messages"]),100)
        self.assertEqual(len(inbox_listing(self.path,before=listing["next_before"])["messages"]),1)
        import sqlite3, time
        with sqlite3.connect(self.path) as c:
            c.execute("UPDATE inbox SET inserted=?",(int(time.time())-31*86400,))
        self.writer.prune()
        self.assertEqual(inbox_listing(self.path)["messages"],[])
