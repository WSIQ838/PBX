"""Internal direct-call eligibility, API and scoped native worker tests."""
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/"backend"),str(ROOT/"asterisk")]
from config import Configuration,Network
from main import create_app
from store import Store
from live_call_worker import LiveCallWorker,parse_channels,eligible
from fastapi.testclient import TestClient

TOKEN="test-recovery-"+"x"*40
H={"Authorization":"Bearer "+TOKEN}
BRIDGE="ab123456-ab12-ab12-ab12-abcdef123456"

def line(name,context,dest,app,data,uid,bridge=BRIDGE,state="Up"):
    return "!".join((name,context,dest,"1",state,app,data,"untrusted-caller","account","","3","5",bridge,uid))
A=line("PJSIP/101-00000001","phone-101","102","Dial","PJSIP/102,25","1800000000.1")
B=line("PJSIP/102-00000002","phone-102","","AppDial","(Outgoing Line)","1800000000.2")
FIXTURE=A+"\n"+B+"\n"


class LiveCallTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();root=Path(self.tmp.name)
        self.store=Store(root/"state",root/"generated")
        self.telemetry=root/"telemetry";self.telemetry.mkdir()
        self.client=TestClient(create_app(self.store,TOKEN,Network(),telemetry_path=self.telemetry/"status.txt"))
        self.cfg={"extensions":[{"number":n,"name":n,"password":"test-password-abcdefgh"} for n in ("101","102","103")],"active_call_members":["101","102"]}
        self.assertEqual(self.client.put("/api/state",headers=H,json={"revision":0,"config":self.cfg}).status_code,200)
        self.assertEqual(self.client.post("/api/generate",headers=H,json={"revision":1}).status_code,200)
        self.snapshot=(self.store.generated/"current").resolve()
        self.policy=root/"live-call-policy.json"
        self.policy.write_bytes((self.snapshot/"live-call-policy.json").read_bytes())
        self.commands=[];self.channels=FIXTURE
        def run(command):
            self.commands.append(command)
            if command=="core show channels concise":return self.channels
            if command=="channel request hangup PJSIP/101-00000001":
                self.channels="";return ""
            self.fail("Unexpected command "+command)
        self.worker=LiveCallWorker(self.store.generated,self.telemetry,self.snapshot,self.policy,run,sleep=lambda _:None)
        self.worker.tick()
    def tearDown(self):self.client.close();self.tmp.cleanup()
    def list(self,headers=H):return self.client.get("/api/live-calls",headers=headers)
    def submit(self,key,headers=H,revision=1):
        return self.client.post("/api/live-calls/disconnect",headers=headers,json={"revision":revision,"call":key})
    def receipt(self,result,headers=H):
        return self.client.get("/api/live-calls/receipts/"+result.json()["id"],headers=headers)
    def test_verified_disconnect_and_no_raw_channel_disclosure(self):
        result=self.list().json();self.assertEqual(result["status"],"ready")
        row=result["calls"][0]
        self.assertEqual((row["from"],row["to"]),("101","102"))
        self.assertNotIn("PJSIP",str(result))
        self.assertNotIn("untrusted-caller",str(result))
        self.assertNotIn("1800000000",str(result))
        request=self.submit(row["id"]);self.assertEqual(request.status_code,200)
        self.assertEqual(self.submit(row["id"]).status_code,409)
        self.worker.tick()
        self.assertEqual(self.receipt(request).json()["status"],"verified")
        self.assertEqual(self.list().json()["calls"],[])
        self.worker.tick();self.assertEqual(self.commands.count("channel request hangup PJSIP/101-00000001"),1)
        self.assertIn("live-call-disconnect-request",str(self.store.audit_log()))
        self.assertNotIn("PJSIP",str(self.store.audit_log()))
        self.assertEqual(self.submit(row["id"]).status_code,409)
        self.assertEqual(self.submit("PJSIP/101-00000001").status_code,422)
    def test_changed_and_stale_scope(self):
        row=self.list().json()["calls"][0];r=self.submit(row["id"])
        self.channels=FIXTURE.replace("1800000000.1","1800000001.1")
        self.worker.tick();self.assertEqual(self.receipt(r).json()["status"],"changed")
        self.assertNotIn("channel request hangup PJSIP/101-00000001",self.commands)
        row=self.list().json()["calls"][0];r=self.submit(row["id"])
        self.assertEqual(self.client.post("/api/generate",headers=H,json={"revision":1}).status_code,200)
        self.worker.tick();self.assertEqual(self.list().json()["status"],"unavailable")
        self.assertEqual(self.receipt(r).json()["status"],"unverified")
        self.assertNotIn("channel request hangup PJSIP/101-00000001",self.commands)
    def test_roles_and_policy_validation(self):
        self.assertEqual(self.list({}).status_code,401)
        key=self.list().json()["calls"][0]["id"]
        for user,role,ext in (("monitor","operator",""),("caller","user","101")):
            account={"username":user,"display_name":user,"password":"named-test-password-abc","role":role,"extension":ext}
            self.assertEqual(self.client.post("/api/accounts",headers=H,json={"create":True,"account":account}).status_code,200)
            token=self.client.post("/api/session/login",json={"username":user,"password":account["password"]}).json()["token"]
            headers={"Authorization":"Bearer "+token}
            self.assertEqual(self.submit(key,headers).status_code,403)
            if role=="operator":self.assertFalse(self.list(headers).json()["can_control"])
            else:self.assertEqual(self.list(headers).status_code,403)
        for members in (["101"],["101","101"],["101","111"]):
            with self.assertRaises(ValueError):Configuration.model_validate({**self.cfg,"active_call_members":members})
    def test_parser_excludes_carrier_extra_legs_calls_with_flags(self):
        self.assertEqual(len(eligible(parse_channels(FIXTURE),{"101","102"},b"secret")),1)
        for text in (
            FIXTURE.replace("PJSIP/102,25","PJSIP/102,25,T"),
            FIXTURE.replace("phone-101","from-carrier"),
            FIXTURE.replace("PJSIP/102-00000002","PJSIP/carrier-00000002"),
            FIXTURE.replace("AppDial","Queue"),
            FIXTURE+"\n"+line("Local/123@pbx-00000001;1","default","123","Echo","","1800000000.3")+"\n",
            FIXTURE.replace("!Up!","!Ring!")
        ):
            self.assertEqual(eligible(parse_channels(text),{"101","102"},b"secret"),{})
        self.assertEqual(eligible(parse_channels(FIXTURE),{"101"},b"secret"),{})
        with self.assertRaises(ValueError):parse_channels("unrecognized CLI response")
        with self.assertRaises(ValueError):parse_channels(A+"\n"+A)
        self.assertEqual(parse_channels(""),[])


if __name__=="__main__":unittest.main()
