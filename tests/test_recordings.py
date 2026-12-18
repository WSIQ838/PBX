"""Internal recording policy, finalization, retention and access using synthetic WAVs."""
import base64
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
import wave

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"backend"));sys.path.insert(0,str(ROOT/"asterisk"))
from config import Configuration,Network,render
from main import create_app
from store import Store
from fastapi.testclient import TestClient
from pydantic import ValidationError
from recording_worker import prepare,finalize,sync
from recording_delete_worker import RecordingControl
from recordings import recordings,audio

TOKEN="test-recovery-token-"+"x"*40
AUTH={"Authorization":"Bearer "+TOKEN}
SIP="test-secret-123456789"
PASSWORD="test-named-account-secret-12345"
ID="100-101-1700000000.1"


def sample_wav():
    data=io.BytesIO()
    with wave.open(data,"wb") as wav:
        wav.setparams((1,2,8000,0,"NONE","not compressed"))
        wav.writeframes(bytes(16000))
    return data.getvalue()


class RecordingTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.source=self.root/"spool";self.mirror=self.root/"voice"/"recordings"
        self.snapshot=self.root/"snapshot";self.snapshot.mkdir()
        self.runtime=self.root/"policy.json"
        self.wav=sample_wav()
        self.notice="custom-"+hashlib.sha256(self.wav).hexdigest()
        self.config={"extensions":[{"number":n,"name":n,"password":SIP} for n in ("100","101","102")]}
        prepare(self.source,self.snapshot,self.runtime)

    def enable(self):
        self.config["recording"]={"enabled":True,"members":["100","101"],"prompt":self.notice,"retention_days":5,"max_connected_seconds":300}

    def fixture(self,identifier=ID,when=None):
        (self.source/"in-progress"/(identifier+".wav")).write_bytes(self.wav)
        self.assertTrue(finalize(self.source,identifier,when))

    def test_exact_recording_routes_default_off_and_scoped(self):
        dial=render(Configuration.model_validate(self.config),Network())["extensions.conf"]
        self.assertNotIn("MixMonitor",dial)
        self.enable()
        dial=render(Configuration.model_validate(self.config),Network())["extensions.conf"]
        owner=dial.split("[phone-100]")[1].split("[phone-101]")[0]
        self.assertIn("exten => *49101,1,GotoIf",owner)
        self.assertIn("Set(PBX_REC_ID=100-101-${FILTER(0-9.,${UNIQUEID})})",owner)
        self.assertIn("MixMonitor(/var/spool/asterisk/pbx-recordings/in-progress/${PBX_REC_ID}.wav,bB(15),/usr/local/bin/pbx-recordings finalize ${PBX_REC_ID})",owner)
        path="/var/spool/asterisk/pbx-recordings/notice/"+self.notice
        self.assertIn(f"Dial(PJSIP/101,25,iA({path}:{path})S(300))",owner)
        self.assertIn("StopMixMonitor()",owner)
        self.assertNotIn("*49102",owner)
        self.assertNotIn("MixMonitor",dial.split("[phone-102]")[1])
        self.config["extensions"][1]["do_not_disturb"]=True
        self.assertNotIn("MixMonitor",render(Configuration.model_validate(self.config),Network())["extensions.conf"])

    def test_invalid_policy(self):
        self.enable()
        for key,value in (("members",["100"]),("members",["100","999"]),("members",["100","100"]),("prompt","beep"),("retention_days",0),("max_connected_seconds",1801)):
            clone=json.loads(json.dumps(self.config));clone["recording"][key]=value
            with self.subTest(key=key,value=value),self.assertRaises(ValidationError):Configuration.model_validate(clone)
        self.config["extensions"][1]["pickup_group"]=2
        with self.assertRaises(ValidationError):Configuration.model_validate(self.config)

    def test_queue_recording_requires_explicit_consent_approved_agents_and_bound(self):
        from copy import deepcopy
        base=deepcopy(self.config)
        base["queues"]=[{"number":"201","name":"Help","members":["100","101"],"max_wait":90,"fallback":"102"},
                        {"number":"202","name":"Ordinary","members":["102"]}]
        base["recording"]={"members":["100","101"],"queue_numbers":["201"],
            "queue_consent_prompt":self.notice,"queue_agent_prompt":"custom-"+"a"*64,"queue_total_seconds":600}
        cfg=Configuration.model_validate(base)
        self.assertEqual(cfg.custom_prompts(),{self.notice,"custom-"+"a"*64})
        dial=render(cfg,Network())["extensions.conf"].split("[pbx-destinations]",1)[1]
        queue=dial.split("exten => 201,1,",1)[1].split("exten => 202,1,",1)[0]
        self.assertIn("Playback(/var/spool/asterisk/pbx-recordings/notice/"+self.notice+")",queue)
        self.assertIn('GotoIf($["${PLAYBACKSTATUS}"="SUCCESS"]?read:ordinary)',queue)
        self.assertIn('GotoIf($["${READSTATUS}"="OK" & "${PBX_QUEUE_CONSENT}"="1"]?record:ordinary)',queue)
        self.assertIn("Set(PBX_REC_ID=queue-201-${FILTER(0-9.,${UNIQUEID})})",queue)
        self.assertIn("Set(TIMEOUT(absolute)=600)",queue)
        self.assertIn("Queue(q-201,ri,,/var/spool/asterisk/pbx-recordings/notice/custom-"+"a"*64+",90)",queue)
        self.assertIn("StopMixMonitor()",queue)
        self.assertIn("n(ordinary),Queue(q-201,ri,,,90)",queue)
        self.assertIn("n(fallback),Goto(pbx-destinations,102,1)",queue)
        self.assertNotIn("MixMonitor",dial.split("exten => 202,1,",1)[1])
        self.assertNotIn("*49101",render(cfg,Network())["extensions.conf"])
        for key,value in (("queue_numbers",["203"]),("queue_numbers",["201","201"]),("queue_consent_prompt",""),("queue_agent_prompt",self.notice),("members",["100"]),("queue_total_seconds",90)):
            sample=deepcopy(base);sample["recording"][key]=value
            with self.subTest(key=key,value=value),self.assertRaises(ValidationError):Configuration.model_validate(sample)
        sample=deepcopy(base);sample["extensions"][0]["pickup_group"]=1
        with self.assertRaises(ValidationError):Configuration.model_validate(sample)
        sample=deepcopy(base);sample["queues"][0]["agent_transfer"]=True
        for e in sample["extensions"]:e["internal_transfer"]=True
        with self.assertRaises(ValidationError):Configuration.model_validate(sample)

    def test_supervision_only_on_consented_queue_agent_leg(self):
        from copy import deepcopy
        base=deepcopy(self.config)
        notice="custom-"+"b"*64
        base["queues"]=[{"number":"201","name":"Help","members":["100","101"],"supervisors":["102"],
                        "supervision_mode":"barge","supervision_notice":notice}]
        base["recording"]={"members":["100","101"],"queue_numbers":["201"],"queue_consent_prompt":self.notice,
                            "queue_agent_prompt":"custom-"+"a"*64}
        cfg=Configuration.model_validate(base)
        self.assertIn(notice,cfg.custom_prompts())
        dial=render(cfg,Network())["extensions.conf"]
        supervisor=dial.split("[phone-102]")[1].split("\n[",1)[0]
        for code,flag in (("*51",""),("*52","w"),("*53","B")):
            self.assertIn("exten => "+code+"201*100,1,Answer()",supervisor)
            self.assertIn(f"ChanSpy(PJSIP/100-,bESqg(pbxq201)x(0){flag})",supervisor)
        self.assertNotIn("ChanSpy",dial.split("[phone-102]")[0])
        self.assertNotIn("ChanSpy",dial.split("[phone-102]")[1].split("\n[",1)[1])
        self.assertIn("Set(TIMEOUT(absolute)=120)",supervisor)
        self.assertIn("Queue(q-201,rib(pbx-spy-201^s^1),,",dial)
        self.assertIn("n(ordinary),Queue(q-201,ri,,,90)",dial)
        self.assertIn("[pbx-spy-201]\nexten => s,1,Set(SPYGROUP=pbxq201)",dial)
        self.assertEqual(dial.count("Set(SPYGROUP="),1)
        self.assertIn("Playback(/var/lib/pbx-config/current/prompts/"+notice+"&/var/spool/asterisk/pbx-recordings/notice/"+self.notice+")",dial)
        for mode,codes in (("listen",("*51",)),("whisper",("*51","*52"))):
            sample=deepcopy(base);sample["queues"][0]["supervision_mode"]=mode
            d=render(Configuration.model_validate(sample),Network())["extensions.conf"]
            for code in ("*51","*52","*53"):
                self.assertEqual(code+"201*100" in d,code in codes)
        for key,value in (("supervisors",["101"]),("supervisors",["103"]),("supervision_notice",""),("supervision_notice",self.notice),("supervision_mode","disabled")):
            sample=deepcopy(base);sample["queues"][0][key]=value
            with self.subTest(key=key,value=value),self.assertRaises(ValidationError):Configuration.model_validate(sample)
        sample=deepcopy(base);sample["recording"]["queue_numbers"]=[]
        with self.assertRaises(ValidationError):Configuration.model_validate(sample)

    def test_personal_supervision_code_disclosure_only_to_approved_supervisor(self):
        store=Store(self.root/"state",self.root/"generated")
        def prompt(label,delta):
            wav=bytearray(self.wav);wav[-2:]=bytes([delta,0])
            return store.upload_prompt(label,base64.b64encode(wav).decode())
        caller=prompt("Caller notice",1);agent=prompt("Agent notice",2);supervision=prompt("Supervision notice",3)
        cfg={**self.config,"queues":[{"number":"201","name":"Help","members":["100"],"supervisors":["102"],
             "supervision_mode":"whisper","supervision_notice":supervision}],
             "recording":{"members":["100"],"queue_numbers":["201"],"queue_consent_prompt":caller,"queue_agent_prompt":agent}}
        with TestClient(create_app(store,TOKEN,Network())) as client:
            response=client.put("/api/state",headers=AUTH,json={"revision":0,"config":cfg})
            self.assertEqual(response.status_code,200,response.text)
            for username,extension in (("approved","102"),("ordinary","101")):
                result=client.post("/api/accounts",headers=AUTH,json={"create":True,"account":{
                    "username":username,"display_name":username,"extension":extension,"role":"user","password":PASSWORD}})
                self.assertEqual(result.status_code,200,result.text)
                session=client.post("/api/session/login",json={"username":username,"password":PASSWORD}).json()["token"]
                data=client.get("/api/portal",headers={"Authorization":"Bearer "+session}).json()["supervision_codes"]
                if extension=="102":
                    self.assertEqual(data,[{"queue":"201","queue_name":"Help","agent":"100","agent_name":"100","listen_code":"*51201*100","whisper_code":"*52201*100","barge_code":""}])
                else:self.assertEqual(data,[])

    def test_queue_notice_integrity_and_recording_mirror(self):
        # Distinct valid PCM asset; no caller ID in queue recording names.
        agent_wav=bytearray(self.wav);agent_wav[-2:]=b"\x01\x00";agent_wav=bytes(agent_wav)
        agent="custom-"+hashlib.sha256(agent_wav).hexdigest()
        (self.snapshot/"prompts").mkdir()
        for name,wav in ((self.notice,self.wav),(agent,agent_wav)):
            (self.snapshot/"prompts"/(name+".wav")).write_bytes(wav)
        policy={"enabled":False,"retention_days":7,"notice":"","queue_notices":[self.notice,agent]}
        (self.snapshot/"recording-policy.json").write_text(json.dumps(policy))
        prepare(self.source,self.snapshot,self.runtime)
        self.assertEqual((self.source/"notice"/(agent+".wav")).read_bytes(),agent_wav)
        identifier="queue-201-1700000000.1"
        self.fixture(identifier)
        sync(self.source,self.mirror,7)
        row=recordings(self.mirror)["recordings"][0]
        self.assertEqual((row["source"],row["destination"]),("queue","201"))
        self.assertEqual(audio(self.mirror,identifier),self.wav)
        store=Store(self.root/"state",self.root/"generated")
        with TestClient(create_app(store,TOKEN,Network(),voice_path=self.root/"voice")) as client:
            reply=client.get("/api/recordings/"+identifier+"?download=true",headers=AUTH)
            self.assertEqual(reply.status_code,200,reply.text[:80] if reply.status_code!=200 else "")
            self.assertEqual(reply.content,self.wav)
        (self.snapshot/"prompts"/(agent+".wav")).write_bytes(b"corrupt")
        with self.assertRaises(ValueError):prepare(self.source,self.snapshot,self.runtime)

    def test_notice_preparation_and_integrity(self):
        policy={"enabled":True,"retention_days":5,"notice":self.notice}
        (self.snapshot/"recording-policy.json").write_text(json.dumps(policy))
        (self.snapshot/"prompts").mkdir()
        notice=self.snapshot/"prompts"/(self.notice+".wav")
        notice.write_bytes(self.wav)
        prepare(self.source,self.snapshot,self.runtime)
        self.assertEqual((self.source/"notice"/notice.name).read_bytes(),self.wav)
        self.assertEqual(json.loads(self.runtime.read_text()),policy)
        notice.write_bytes(b"modified")
        with self.assertRaises(ValueError):prepare(self.source,self.snapshot,self.runtime)
        self.assertFalse((self.source/"notice"/notice.name).exists())

    def test_retention_finalization_and_integrity(self):
        now=int(time.time())
        self.fixture(ID,now-5)
        expired="100-101-1700000000.2";self.fixture(expired,now-8*86400)
        oldest="100-101-1700000000.3";self.fixture(oldest,now-10)
        partial=self.source/"in-progress"/"100-101-1700000000.4.wav";partial.write_bytes(self.wav)
        invalid=self.source/"in-progress"/"100-101-1700000000.5.wav";invalid.write_bytes(b"invalid")
        self.assertFalse(finalize(self.source,invalid.stem))
        with self.assertRaises(ValueError):finalize(self.source,"../../escape")
        sync(self.source,self.mirror,7,now,count_limit=1)
        result=recordings(self.mirror,now)
        self.assertEqual([r["id"] for r in result["recordings"]],[ID])
        self.assertFalse((self.source/"finished"/(expired+".wav")).exists())
        self.assertFalse((self.source/"finished"/(oldest+".wav")).exists())
        self.assertTrue(partial.exists())
        self.assertEqual(audio(self.mirror,ID),self.wav)
        (self.mirror/(ID+".wav")).write_bytes(b"tampered")
        with self.assertRaises(ValueError):audio(self.mirror,ID)
        self.assertEqual(recordings(self.mirror,now+100)["status"],"stale")

    def test_export_and_verified_scoped_delete(self):
        store=Store(self.root/"state",self.root/"generated")
        telemetry=self.root/"telemetry";telemetry.mkdir()
        with TestClient(create_app(store,TOKEN,Network(),voice_path=self.root/"voice",telemetry_path=telemetry/"status.txt")) as client:
            self.fixture()
            other="100-101-1700000000.2";self.fixture(other)
            partial=self.source/"in-progress"/"100-101-1700000000.3.wav";partial.write_bytes(self.wav)
            sync(self.source,self.mirror,7)
            self.assertEqual(client.post("/api/recording-control/delete",headers=AUTH,json={"revision":0,"identifier":ID}).status_code,409)
            export=client.get("/api/recordings/"+ID+"?download=true",headers=AUTH)
            self.assertEqual(export.content,self.wav)
            self.assertEqual(export.headers["Content-Disposition"],'attachment; filename="pbx-recording-'+ID+'.wav"')
            self.assertEqual(export.headers["Cache-Control"],"no-store")
            config={**self.config,"recording":{"allow_deletion":True}}
            self.assertEqual(client.put("/api/state",headers=AUTH,json={"revision":0,"config":config}).status_code,200)
            self.assertEqual(client.post("/api/generate",headers=AUTH,json={"revision":1}).status_code,200)
            snapshot=(store.generated/"current").resolve()
            policy=json.loads((snapshot/"recording-policy.json").read_text())
            w=RecordingControl(self.source,self.mirror,store.generated,telemetry,snapshot,policy)
            w.tick(sync,7)
            self.assertTrue(client.get("/api/recordings",headers=AUTH).json()["can_delete"])
            body={"revision":1,"identifier":ID}
            self.assertEqual(client.post("/api/recording-control/delete",json=body).status_code,401)
            account={"username":"operator-test","display_name":"Operator","role":"operator","extension":"","password":PASSWORD}
            self.assertEqual(client.post("/api/accounts",headers=AUTH,json={"create":True,"account":account}).status_code,200)
            h={"Authorization":"Bearer "+client.post("/api/session/login",json={"username":"operator-test","password":PASSWORD}).json()["token"]}
            self.assertEqual(client.post("/api/recording-control/delete",headers=h,json=body).status_code,403)
            self.assertEqual(client.get("/api/recordings/"+ID+"?download=true",headers=h).status_code,403)
            self.assertEqual(client.post("/api/recording-control/delete",headers=AUTH,json={**body,"identifier":"../../bad"}).status_code,422)
            r=client.post("/api/recording-control/delete",headers=AUTH,json=body)
            self.assertEqual(r.status_code,200,r.text)
            receipt="/api/recording-control/receipts/"+r.json()["id"]
            self.assertEqual(client.get(receipt,headers=h).status_code,403)
            self.assertEqual(client.post("/api/recording-control/delete",headers=AUTH,json=body).status_code,409)
            w.tick(sync,7)
            self.assertEqual(client.get(receipt,headers=AUTH).json()["status"],"verified")
            self.assertFalse((self.source/"finished"/(ID+".wav")).exists())
            self.assertFalse((self.mirror/(ID+".wav")).exists())
            self.assertTrue((self.source/"finished"/(other+".wav")).exists())
            self.assertTrue(partial.exists())
            self.assertEqual(client.get("/api/recordings/"+ID,headers=AUTH).status_code,404)
            self.assertIn("recording-export",str(store.audit_log()))
            self.assertIn("recording-delete-request",str(store.audit_log()))
            # A submitted request must not remove changed source contents.
            r=client.post("/api/recording-control/delete",headers=AUTH,json={"revision":1,"identifier":other})
            self.assertEqual(r.status_code,200,r.text)
            (self.source/"finished"/(other+".wav")).write_bytes(b"changed")
            w.tick(sync,7)
            self.assertEqual(client.get("/api/recording-control/receipts/"+r.json()["id"],headers=AUTH).json()["status"],"changed")
            self.assertTrue((self.source/"finished"/(other+".wav")).exists())

    def test_admin_only_audit_prompt_reference_and_personal_codes(self):
        store=Store(self.root/"state",self.root/"generated")
        with TestClient(create_app(store,TOKEN,Network(),voice_path=self.root/"voice")) as client:
            self.enable()
            self.assertEqual(client.put("/api/state",headers=AUTH,json={"revision":0,"config":self.config}).status_code,422)
            upload=client.post("/api/prompts",headers=AUTH,json={"label":"Recording notice fixture","data":base64.b64encode(self.wav).decode()})
            self.assertEqual(upload.status_code,200,upload.text)
            self.assertEqual(upload.json()["identifier"],self.notice)
            saved=client.put("/api/state",headers=AUTH,json={"revision":0,"config":self.config})
            self.assertEqual(saved.status_code,200,saved.text)
            self.assertEqual(client.post("/api/generate",headers=AUTH,json={"revision":1}).status_code,200)
            self.assertTrue((store.generated/"current"/"prompts"/(self.notice+".wav")).is_file())
            self.assertEqual(client.post("/api/prompts/remove",headers=AUTH,json={"revision":1,"identifier":self.notice}).status_code,409)
            self.fixture()
            sync(self.source,self.mirror,5)
            for role in ("operator","user","admin"):
                username="test-"+role
                account={"username":username,"display_name":username,"role":role,"extension":"100" if role=="user" else "","password":PASSWORD}
                self.assertEqual(client.post("/api/accounts",headers=AUTH,json={"create":True,"account":account}).status_code,200)
                login=client.post("/api/session/login",json={"username":username,"password":PASSWORD})
                self.assertEqual(login.status_code,200,login.text)
                h={"Authorization":"Bearer "+login.json()["token"]}
                self.assertEqual(client.get("/api/recordings",headers=h).status_code,200 if role=="admin" else 403)
                self.assertEqual(client.get("/api/recordings/"+ID,headers=h).status_code,200 if role=="admin" else 403)
                if role=="user":
                    self.assertEqual(client.get("/api/portal",headers=h).json()["recording_targets"],[{"number":"101","name":"101","code":"*49101"}])
            self.assertEqual(client.get("/api/recordings").status_code,401)
            self.assertEqual(client.get("/api/recordings/not-valid",headers=AUTH).status_code,404)
            result=client.get("/api/recordings",headers=AUTH).json()
            self.assertNotIn("sha256",result["recordings"][0])
            entries=[x for x in store.audit_log() if x["action"]=="recording-access"]
            self.assertEqual(entries[0]["actor"],"test-admin")
            self.assertEqual(entries[0]["subject"],ID)


if __name__=="__main__":unittest.main()
