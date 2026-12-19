"""Participant removal stays scoped to direct, approved non-host calls."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/"backend"),str(ROOT/"asterisk")]
from config import Configuration,Network
from store import Store
from main import create_app
from fastapi.testclient import TestClient
from conference_worker import ConferenceWorker

TOKEN="test-recovery-"+"x"*40
H={"Authorization":"Bearer "+TOKEN}
HEADER="Conference Bridge Name Users Marked Locked Muted\n================================ ====== ====== ====== =====\n"
BRIDGE="12345678-1234-1234-1234-123456789abc"

def channel(number,uid,profile=None,context=None,bridge=BRIDGE):
    room="201"
    return "!".join([f"PJSIP/{number}-0000000{number[-1]}",context or "phone-"+number,room,"2","Up","ConfBridge",
        f"{room},bridge-{room},{profile or 'user-'+room}","Synthetic","","","", "5",bridge,uid])

class ConferenceParticipantTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory();root=Path(self.tmp.name)
        self.store=Store(root/"state",root/"generated");self.telemetry=root/"telemetry";self.telemetry.mkdir()
        self.client=TestClient(create_app(self.store,TOKEN,Network(),telemetry_path=self.telemetry/"status.txt"))
        self.data={"extensions":[{"number":str(n),"name":"Synthetic","password":"test-secret-abcdefgh"} for n in (101,102,103)],
            "conferences":[{"number":"201","name":"Private","pin":"135790","host_pin":"246810","access_mode":"members-only",
                            "members":["101","102"],"hosts":["101"],"moderator_controls":True,"moderator_participant_removal":True,"moderator_participant_audio":True,"participant_controls":True}]}
        self.assertEqual(self.client.put("/api/state",headers=H,json={"revision":0,"config":self.data}).status_code,200)
        self.assertEqual(self.client.post("/api/generate",headers=H,json={"revision":1}).status_code,200)
        self.snapshot=(self.store.generated/"current").resolve()
        self.channels=[channel("101","1.1","host-201"),channel("102","1.2"),channel("103","1.3")]
        self.commands=[];self.muted=False
        def run(cmd):
            self.commands.append(cmd)
            if cmd=="confbridge list":return HEADER+f"201 {len(self.channels)} 1 No No\n"
            if cmd=="core show channels concise":return "\n".join(self.channels)
            if cmd=="confbridge list 201":
                header="Channel                        Flags  User Profile     Bridge Profile   Menu             CallerID\n============================== ====== ================ ================ ================ ================\n"
                rows=[]
                for ch in self.channels:
                    name=ch.split("!")[0];number=name.split("/")[1].split("-")[0]
                    flags="M" if number=="101" else "WE"+("m" if self.muted else "")
                    profile="host-201" if number=="101" else "user-201"
                    rows.append(f"{name:30s} {flags:6s} {profile:16s} {'bridge-201':16s} {'menu-201':16s} Synthetic")
                return header+"\n".join(rows)
            if cmd=="confbridge mute 201 PJSIP/102-00000002":self.muted=True;return "Muted"
            if cmd=="confbridge unmute 201 PJSIP/102-00000002":self.muted=False;return "Unmuted"
            if cmd=="confbridge kick 201 PJSIP/102-00000002":
                self.channels=[x for x in self.channels if not x.startswith("PJSIP/102-")];return "Kicking"
            self.fail("Unexpected command "+cmd)
        self.worker=ConferenceWorker(self.store.generated,self.telemetry,self.snapshot,self.snapshot/"conference-policy.json",run)
        self.worker.tick()
    def tearDown(self):
        self.client.close();self.tmp.cleanup()
    def live(self,headers=H):
        return self.client.get("/api/conferences/live",headers=headers).json()["rooms"][0]
    def submit(self,token,headers=H,action="kick"):
        return self.client.post("/api/conferences/actions",headers=headers,json={"revision":1,"room":"201","action":action,
            "participant":token,"expected_participants":3,"expected_locked":False})
    def test_only_nonhost_can_be_removed_and_verified(self):
        row=self.live();detail=row["removable_participants"]
        self.assertEqual([r["extension"] for r in detail],["102"])
        token=detail[0]["id"]
        self.assertNotIn("PJSIP/",str(row))
        self.assertEqual(self.submit("0"*32).status_code,409)
        self.assertEqual(self.submit("all").status_code,422)
        r=self.submit(token);self.assertEqual(r.status_code,200,r.text)
        self.worker.tick()
        self.assertEqual(self.client.get("/api/conferences/actions/"+r.json()["id"],headers=H).json()["status"],"verified")
        self.assertEqual(self.live()["removable_participants"],[])
        self.assertEqual(len(self.channels),2)
        self.assertTrue(any("host-201" in ch for ch in self.channels))
        self.worker.tick()
        self.assertEqual(self.commands.count("confbridge kick 201 PJSIP/102-00000002"),1)
    def test_replaced_identity_and_operator_privacy(self):
        row=self.live();token=row["removable_participants"][0]["id"]
        account={"username":"operator","display_name":"Monitor","password":"named-password-abcdefgh","role":"operator","extension":""}
        self.assertEqual(self.client.post("/api/accounts",headers=H,json={"create":True,"account":account}).status_code,200)
        session=self.client.post("/api/session/login",json={"username":"operator","password":account["password"]}).json()["token"]
        headers={"Authorization":"Bearer "+session}
        self.assertNotIn("removable_participants",self.live(headers))
        self.assertNotIn("audio_participants",self.live(headers))
        self.assertEqual(self.submit(token,headers).status_code,403)
        r=self.submit(token);self.assertEqual(r.status_code,200)
        self.channels[1]=channel("102","1.99")
        self.worker.tick()
        self.assertEqual(self.client.get("/api/conferences/actions/"+r.json()["id"],headers=H).json()["status"],"changed")
        self.assertFalse(any(x.startswith("confbridge kick") for x in self.commands))
        self.assertNotEqual(self.live()["removable_participants"][0]["id"],token)
    def test_invalid_policy_and_nonmember_context(self):
        self.channels[1]=channel("102","1.2",context="pbx-destinations")
        self.worker.tick()
        self.assertEqual(self.live()["removable_participants"],[])
        cfg=json.loads(json.dumps(self.data));cfg["conferences"][0]["moderator_controls"]=False
        with self.assertRaises(ValueError):Configuration.model_validate(cfg)
        cfg=json.loads(json.dumps(self.data));room=cfg["conferences"][0]
        room.update(access_mode="pin",members=[],hosts=[],host_pin="")
        with self.assertRaises(ValueError):Configuration.model_validate(cfg)

    def test_individual_audio_controls(self):
        member=self.live()["audio_participants"][0];token=member["id"]
        self.assertEqual(member["extension"],"102")
        self.assertFalse(member["muted"])
        self.assertEqual(self.submit(token,action="unmute").status_code,409)
        for action,wanted in (("mute",True),("unmute",False)):
            response=self.submit(token,action=action)
            self.assertEqual(response.status_code,200,response.text)
            self.worker.tick()
            self.assertEqual(self.client.get("/api/conferences/actions/"+response.json()["id"],headers=H).json()["status"],"verified")
            self.assertEqual(self.live()["audio_participants"][0]["muted"],wanted)
            self.assertEqual(len(self.channels),3)
        self.assertEqual(self.commands.count("confbridge mute 201 PJSIP/102-00000002"),1)
        self.assertEqual(self.commands.count("confbridge unmute 201 PJSIP/102-00000002"),1)
    def test_mute_state_changes_before_engine_command(self):
        member=self.live()["audio_participants"][0]
        response=self.submit(member["id"],action="mute")
        self.assertEqual(response.status_code,200)
        self.muted=True
        self.worker.tick()
        self.assertEqual(self.client.get("/api/conferences/actions/"+response.json()["id"],headers=H).json()["status"],"changed")
        self.assertFalse(any(x.startswith("confbridge mute ") for x in self.commands))
