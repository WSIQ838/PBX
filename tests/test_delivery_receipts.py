"""Synthetic final receipt gateway and exact ledger matching; no provider network."""
from pathlib import Path
from tempfile import TemporaryDirectory
from datetime import datetime,timezone,timedelta
import json
import sqlite3
import sys
import time
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from delivery_receipts import ReceiptWriter,DeliveryReceipt,observations,create_gateway,callback_url,ROUTE,MAX_ROWS
from messaging import Messaging,SendMessage
from config import Network,Configuration
from inbox import InboxWriter
from main import create_app
from store import Store
from fastapi.testclient import TestClient

TOKEN="a"*64
ADMIN="b"*64
SENDER="+12025550101"
PEER="+12025550102"
OTHER="+12025550103"
TAG="c"*32
PROVIDER="synthetic-provider-123"
CALLBACK="https://receipt.example.invalid/webhooks/voxtelesys/dlr"

class ReceiptTests(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.path=self.root/"observations.sqlite3"
        self.writer=ReceiptWriter(self.path,[PEER,OTHER])
        self.client=TestClient(create_gateway(self.writer,TOKEN));self.addCleanup(self.client.close)
        self.auth={"Authorization":"Bearer "+TOKEN}
        self.event={"type":"per_recipient","batch_id":"synthetic-batch","message_id":PROVIDER,
                    "tag":TAG,"to":[PEER],"status":"delivered","time":datetime.now(timezone.utc).isoformat(),
                    "error":{"code":"","description":"synthetic-freeform-secret-not-stored"}}
        self.attempt={"request_id":TAG,"timestamp":int(time.time()),"mode":"live","sender":SENDER,
                      "recipient":PEER,"provider_id":PROVIDER,"status":"queued"}
        self.lines={SENDER:[PEER]}
    def post(self,**changes):return self.client.post(ROUTE,json={**self.event,**changes},headers=self.auth)
    def count(self):
        with sqlite3.connect(self.path) as c:return c.execute("SELECT COUNT(*) FROM delivered_observations").fetchone()[0]

    def test_auth_exact_schema_dedup_and_no_error_details(self):
        self.assertEqual(self.client.post(ROUTE,json=self.event).status_code,401)
        self.assertEqual(self.client.post(ROUTE,json=self.event,headers={"Authorization":"Bearer "+ADMIN}).status_code,401)
        self.assertEqual(self.post().status_code,204)
        self.assertEqual(self.post(to=[PEER[1:]]).status_code,204)
        self.assertEqual(self.count(),1)
        self.assertNotIn(b"synthetic-freeform",self.path.read_bytes())
        self.assertNotIn(b"synthetic-batch",self.path.read_bytes())
        self.assertEqual(self.client.get("/api/state",headers=self.auth).status_code,404)
        for bad in ({"to":[]},{"to":[PEER,OTHER]},{"status":"queued"},{"tag":"bad"},{"time":"2026-01-01T00:00:00"},
                    {"error":{"description":"x","code":"","unexpected":1}},{"type":"mo"},{"unknown":1}):
            self.assertEqual(self.post(**bad).status_code,422)
        duplicate=json.dumps(self.event)[:-1]+',"status":"failed"}'
        self.assertEqual(self.client.post(ROUTE,content=duplicate,headers={**self.auth,"Content-Type":"application/json"}).status_code,422)
        self.assertEqual(self.client.post(ROUTE,content=b"x"*9000,headers={**self.auth,"Content-Type":"application/json"}).status_code,413)
        self.assertEqual(self.client.post(ROUTE,content=b"x",headers=self.auth).status_code,415)
        self.assertEqual(self.count(),1)

    def test_matching_no_ledger_mutation_and_conflict(self):
        for bad in (dict(tag="d"*32),dict(message_id="another-provider"),dict(to=[OTHER])):
            self.assertEqual(self.post(**bad).status_code,204)
        self.assertEqual(observations(self.path,[self.attempt],self.lines)[1],{})
        self.assertEqual(self.post().status_code,204)
        source,result=observations(self.path,[self.attempt],self.lines)
        self.assertTrue(source["ready"]);self.assertEqual(result[TAG]["status"],"delivered")
        self.assertEqual(self.attempt["status"],"queued")
        for change in ({"mode":"preview"},{"provider_id":""},{"recipient":OTHER},{"sender":OTHER},{"timestamp":int(time.time())-8*86400}):
            self.assertEqual(observations(self.path,[{**self.attempt,**change}],self.lines)[1],{})
        self.assertEqual(observations(self.path,[self.attempt],{})[1],{})
        self.assertEqual(self.post(status="failed").status_code,204)
        self.assertEqual(observations(self.path,[self.attempt],self.lines)[1][TAG]["status"],"conflict")
        self.assertEqual(self.post(to=["+12025550104"]).status_code,204)
        self.assertEqual(self.post(time=(datetime.now(timezone.utc)-timedelta(days=8)).isoformat()).status_code,204)
        self.assertEqual(self.count(),5)

    def test_retention_cap_and_stale_observations(self):
        now=int(time.time())
        stamp=self.event["time"]
        with sqlite3.connect(self.path) as c:
            c.executemany("INSERT INTO delivered_observations VALUES(?,?,?,?,?,?)",[
                (f"{i:032x}",PROVIDER,PEER,"delivered",stamp,now) for i in range(MAX_ROWS+10)])
        self.writer.prune()
        self.assertEqual(self.count(),MAX_ROWS)
        with sqlite3.connect(self.path) as c:c.execute("UPDATE delivered_observations SET inserted=?",(now-8*86400,))
        self.writer.prune()
        self.assertEqual(self.count(),0)
        self.assertFalse(observations(self.root/"missing.sqlite3",[self.attempt],self.lines)[0]["ready"])

    def test_callback_opt_in_and_admin_view_without_provider_network(self):
        self.assertEqual(callback_url(CALLBACK),CALLBACK)
        for bad in ("http://receipt.example.invalid/webhooks/voxtelesys/dlr",
                    "https://127.0.0.1/webhooks/voxtelesys/dlr","https://user:pass@example.com/webhooks/voxtelesys/dlr",
                    CALLBACK+"?token=secret","https://example.local/webhooks/voxtelesys/dlr","https://example.com/other"):
            with self.assertRaises(ValueError):callback_url(bad)
        store=Store(self.root/"state",self.root/"generated")
        key=self.root/"provider-key";key.write_text("synthetic-provider-key-12345")
        calls=[]
        def transport(*args):
            calls.append(args);return {"id":PROVIDER,"status":"queued"}
        with self.assertRaises(ValueError):
            Messaging(store,"preview",SENDER,[PEER],delivery_callback=CALLBACK)
        m=Messaging(store,"live",SENDER,[PEER],key_file=key,transport=transport,delivery_callback=CALLBACK)
        m.send(SendMessage(request_id=TAG,to=PEER,body="synthetic outbound",confirmed=True),"fixture")
        self.assertEqual(calls[0][3]["status_callback"],{"url":CALLBACK,"method":"POST"})
        self.assertEqual(self.post().status_code,204)
        api=TestClient(create_app(store,ADMIN,Network(),messaging=m,delivery_receipts_path=self.path));self.addCleanup(api.close)
        admin={"Authorization":"Bearer "+ADMIN}
        self.assertEqual(api.get("/api/messaging",headers=self.auth).status_code,401)
        r=api.get("/api/messaging",headers=admin);self.assertEqual(r.status_code,200,r.text)
        row=r.json()["messages"][0]
        self.assertEqual(row["status"],"queued")
        self.assertEqual(row["delivery_observation"]["status"],"delivered")
        self.assertNotIn("synthetic-freeform",r.text)
        self.assertEqual(api.get("/api/messaging",headers=admin).headers["cache-control"],"no-store")
        password="Operator-secret-12345678"
        self.assertEqual(api.post("/api/accounts",headers=admin,json={"create":True,"account":{
            "username":"ops","display_name":"Ops","role":"operator","password":password}}).status_code,200)
        token=api.post("/api/session/login",json={"username":"ops","password":password}).json()["token"]
        self.assertEqual(api.get("/api/messaging",headers={"Authorization":"Bearer "+token}).status_code,403)
        self.assertEqual(len(calls),1)

    def test_personal_thread_exact_grant_and_no_provider_ids(self):
        store=Store(self.root/"state",self.root/"generated")
        store.save(0,Configuration.model_validate({"extensions":[
            {"number":n,"name":n,"password":"x"*24} for n in ("101","102")]}))
        inbox=self.root/"inbox.sqlite3"
        InboxWriter(inbox,[SENDER],[PEER])
        key=self.root/"provider-key";key.write_text("synthetic-provider-key-12345")
        calls=[]
        def transport(*args):
            calls.append(args);return {"id":PROVIDER,"status":"queued"}
        m=Messaging(store,"live",SENDER,[PEER],key_file=key,transport=transport,history=True)
        client=TestClient(create_app(store,ADMIN,Network(sip_security="tls-srtp",sip_port=5061),
            messaging=m,inbox_path=inbox,personal_messaging_enabled=True,delivery_receipts_path=self.path),
            base_url="https://testserver")
        self.addCleanup(client.close)
        admin={"Authorization":"Bearer "+ADMIN}
        auth={}
        for n,ext in (("owner","101"),("other","102")):
            pw="strong-dedicated-account-password"
            self.assertEqual(client.post("/api/accounts",headers=admin,json={"create":True,"account":{
                "username":n,"display_name":n,"role":"user","extension":ext,"password":pw}}).status_code,200)
            auth[n]={"Authorization":"Bearer "+client.post("/api/session/login",json={"username":n,"password":pw}).json()["token"]}
        # An administrator's older attempt with the same provider ID is NOT a grant-visible message.
        old="d"*32
        self.assertEqual(client.post("/api/messaging/send",headers=admin,json={
            "request_id":old,"to":PEER,"body":"old admin message","confirmed":True}).status_code,200)
        # Synthetic clock separation without bypassing the real live-attempt budget.
        with store.connect() as conn:
            conn.execute("UPDATE message_attempts SET timestamp=? WHERE request_id=?",(int(time.time())-120,old))
        self.assertEqual(self.post(tag=old).status_code,204)
        grant=client.post("/api/messaging/owner",headers=admin,json={"username":"owner","extension":"101",
            "revision":1,"confirmed":True}).json()["grant"]["id"]
        self.assertEqual(client.post("/api/portal/sms/send",headers=auth["owner"],json={"grant_id":grant,
            "request_id":TAG,"to":PEER,"body":"owned message","confirmed":True}).status_code,200)
        self.assertEqual(self.post().status_code,204)
        def thread(n,g):
            return client.get("/api/portal/sms/thread",headers=auth[n],params={"grant_id":g,"peer":PEER})
        r=thread("owner",grant);self.assertEqual(r.status_code,200,r.text)
        rows=r.json()["messages"];self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["body"],"owned message")
        self.assertEqual(rows[0]["status"],"queued")
        self.assertEqual(rows[0]["delivery_observation"]["status"],"delivered")
        self.assertNotIn(PROVIDER,r.text);self.assertNotIn(TAG,r.text)
        self.assertEqual(thread("other",grant).status_code,403)
        self.assertEqual(self.post(status="failed").status_code,204)
        self.assertEqual(thread("owner",grant).json()["messages"][0]["delivery_observation"]["status"],"conflict")
        self.assertEqual(client.post("/api/messaging/owner/revoke",headers=admin,json={"grant_id":grant}).status_code,200)
        self.assertEqual(thread("owner",grant).status_code,403)
        grant2=client.post("/api/messaging/owner",headers=admin,json={"username":"other","extension":"102",
            "revision":1,"confirmed":True}).json()["grant"]["id"]
        self.assertEqual(thread("other",grant2).json()["messages"],[])
        self.assertEqual(len(calls),2)

if __name__=="__main__":unittest.main()
