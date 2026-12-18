"""API, engine policy and fail-closed conference CLI parser tests."""
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/"backend"),str(ROOT/"asterisk")]
from config import Network
from main import create_app
from store import Store
from conference_worker import ConferenceWorker,parse_status
from fastapi.testclient import TestClient

TOKEN="test-recovery-"+"x"*40
H={"Authorization":"Bearer "+TOKEN}
HEADER="Conference Bridge Name           Users  Marked Locked?\n================================ ====== ====== ========\n"

class ConferenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();root=Path(self.tmp.name)
        self.store=Store(root/"state",root/"generated")
        self.telemetry=root/"telemetry";self.telemetry.mkdir()
        self.client=TestClient(create_app(self.store,TOKEN,Network(),telemetry_path=self.telemetry/"status.txt"))
        self.cfg={"extensions":[{"number":"101","name":"Lab","password":"test-password-abcdefgh"}],
                  "conferences":[{"number":"202","name":"Moderated","pin":"123456","moderator_controls":True},
                                 {"number":"203","name":"Not moderated","pin":"654321"}]}
        self.assertEqual(self.client.put("/api/state",headers=H,json={"revision":0,"config":self.cfg}).status_code,200)
        self.assertEqual(self.client.post("/api/generate",headers=H,json={"revision":1}).status_code,200)
        self.snapshot=(self.store.generated/"current").resolve()
        # Separate private startup copy, just as stage_snapshot creates.
        self.policy=root/"conference-policy.json";self.policy.write_bytes((self.snapshot/"conference-policy.json").read_bytes())
        self.commands=[];self.active=True;self.count=2;self.locked=False
        def run(cmd):
            self.commands.append(cmd)
            if cmd=="confbridge list":return HEADER+(f"202 {self.count} 0 "+("locked" if self.locked else "unlocked")+"\n" if self.active else "")+"203 1 0 unlocked\n"
            if cmd=="confbridge lock 202":self.locked=True
            elif cmd=="confbridge unlock 202":self.locked=False
            else:self.fail("unexpected local command "+cmd)
            return ""
        self.worker=ConferenceWorker(self.store.generated,self.telemetry,self.snapshot,self.policy,run)
        self.worker.tick()
    def tearDown(self):self.client.close();self.tmp.cleanup()
    def submit(self,action="lock",room="202",count=2,locked=False,rev=1,headers=H):
        return self.client.post("/api/conferences/actions",headers=headers,
            json={"revision":rev,"room":room,"action":action,"expected_participants":count,"expected_locked":locked})
    def read(self,headers=H):return self.client.get("/api/conferences/live",headers=headers)
    def receipt(self,r,headers=H):return self.client.get("/api/conferences/actions/"+r.json()["id"],headers=headers)
    def test_moderate_with_verification(self):
        row=self.read().json()["rooms"][0]
        self.assertEqual(row,{"room":"202","name":"Moderated","status":"active","participants":2,"locked":False})
        self.assertEqual(len(self.read().json()["rooms"]),1)
        r=self.submit();self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(self.submit().status_code,409)
        self.assertEqual(self.receipt(r).json()["status"],"submitted")
        self.worker.tick();self.assertEqual(self.receipt(r).json()["status"],"verified")
        self.assertTrue(self.read().json()["rooms"][0]["locked"])
        self.worker.tick();self.assertEqual(self.commands.count("confbridge lock 202"),1)
        r=self.submit("unlock",locked=True);self.assertEqual(r.status_code,200,r.text)
        self.worker.tick();self.assertEqual(self.receipt(r).json()["status"],"verified")
        self.assertFalse(self.read().json()["rooms"][0]["locked"])
        self.assertIn("conference-lock",str(self.store.audit_log()))
        self.assertEqual(self.submit(room="203").status_code,422)
        self.assertEqual(self.submit(action="kick").status_code,422)
        self.assertEqual(self.submit(room="202;help").status_code,422)
        self.assertEqual(self.submit(count=0).status_code,422)
    def test_changed_room_no_action(self):
        r=self.submit();self.count=1;self.worker.tick()
        self.assertEqual(self.receipt(r).json()["status"],"changed")
        self.assertNotIn("confbridge lock 202",self.commands)
        self.assertEqual(self.submit().status_code,409)
        r=self.submit(count=1);self.active=False;self.worker.tick()
        self.assertEqual(self.receipt(r).json()["status"],"inactive")
        self.assertEqual(self.read().json()["rooms"][0]["status"],"inactive")
    def test_roles_stale_snapshot_and_boot(self):
        for username,role,ext in [("monitor","operator",""),("caller","user","101")]:
            acc={"username":username,"display_name":username,"password":"named-test-password-abc","role":role,"extension":ext}
            self.assertEqual(self.client.post("/api/accounts",headers=H,json={"create":True,"account":acc}).status_code,200)
            token=self.client.post("/api/session/login",json={"username":username,"password":acc["password"]}).json()["token"]
            headers={"Authorization":"Bearer "+token}
            self.assertEqual(self.submit(headers=headers).status_code,403)
            response=self.read(headers)
            if role=="operator":self.assertFalse(response.json()["can_control"])
            else:self.assertEqual(response.status_code,403)
        self.assertEqual(self.read({}).status_code,401)
        r=self.submit()
        self.assertEqual(self.client.post("/api/generate",headers=H,json={"revision":1}).status_code,200)
        self.worker.tick();self.assertNotIn("confbridge lock 202",self.commands)
        self.assertEqual(self.submit().status_code,409)
        self.assertEqual(self.read().json()["rooms"][0]["status"],"unknown")
        self.assertEqual(self.receipt(r).json()["status"],"unverified")
    def test_parser_and_stale_telemetry(self):
        self.assertEqual(parse_status(HEADER,{"202"}),{})
        self.assertEqual(parse_status(HEADER+"202 2 0 unlocked\nother 3 1 locked\n",{"202"}),{"202":{"participants":2,"locked":False}})
        self.assertEqual(parse_status("Conference Bridge Name Users Marked Locked Muted\n================================ ====== ====== ====== =====\n202 2 0 Yes No\n",{"202"}),{"202":{"participants":2,"locked":True}})
        for text in ["No command",HEADER+"202 2 0 unknown",HEADER+"202 52 0 locked",HEADER+"202 2 0 locked\n202 1 0 unlocked"]:
            with self.assertRaises(ValueError):parse_status(text,{"202"})
        path=self.telemetry/"conferences.json";p=json.loads(path.read_text());p["timestamp"]=int(time.time())-30
        path.write_text(json.dumps(p));self.assertEqual(self.submit().status_code,409)
        self.assertEqual(self.read().json()["rooms"][0]["participants"],None)
