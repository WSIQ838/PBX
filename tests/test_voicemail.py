"""Voicemail mirror and access regression tests using synthetic audio, never real calls."""
import io
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
import wave

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"backend"))
sys.path.insert(0,str(ROOT/"asterisk"))
from voice_mirror import sync, MAX_MESSAGES
from voicemail import mailbox, audio
from config import Network
from main import create_app
from store import Store
from fastapi.testclient import TestClient

TOKEN="test-recovery-"+"x"*40
HEADERS={"Authorization":"Bearer "+TOKEN}
PASS="named-user-password-for-tests"


class VoicemailTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.source=self.root/"spool"
        self.target=self.root/"voice"
        self.policy=self.root/"policy.json"
        self.policy.write_text(json.dumps({"mailboxes":["100","101"]}))
        self.store=Store(self.root/"state",self.root/"generated")
        self.client=TestClient(create_app(self.store,TOKEN,Network(),voice_path=self.target))
        config={"extensions":[{"number":n,"name":n,"password":"sip-password-test-"+n} for n in ("100","101","102")],
                "mailboxes":[{"extension":n,"pin":"123456","web_access":n!="102"} for n in ("100","101","102")]}
        self.assertEqual(self.client.put("/api/state",headers=HEADERS,json={"revision":0,"config":config}).status_code,200)
        self.assertEqual(self.client.post("/api/generate",headers=HEADERS,json={"revision":1}).status_code,200)

    def tearDown(self):
        self.client.close();self.tmp.cleanup()

    def fixture(self,extension,folder="INBOX",index=0):
        path=self.source/extension/folder
        path.mkdir(parents=True,exist_ok=True)
        stem=path/f"msg{index:04d}"
        stem.with_suffix(".txt").write_text(f'[message]\norigtime={int(time.time())}\ncallerid=Caller {extension}\nduration=1\n')
        with wave.open(str(stem.with_suffix(".wav")),"wb") as wav:
            wav.setparams((1,2,8000,0,"NONE","not compressed"));wav.writeframes(bytes(16000))
        return stem

    def account(self,ext,role="user"):
        username="user-"+ext
        result=self.client.post("/api/accounts",headers=HEADERS,json={"create":True,"account":{
            "username":username,"display_name":username,"password":PASS,"role":role,"extension":ext if role=="user" else ""}})
        self.assertEqual(result.status_code,200,result.text)
        r=self.client.post("/api/session/login",json={"username":username,"password":PASS})
        return {"Authorization":"Bearer "+r.json()["token"]}

    def test_opt_in_mirror_scoped_playback_and_staleness(self):
        self.fixture("100");self.fixture("101");self.fixture("102")
        sync(self.source,self.target,self.policy)
        self.assertFalse((self.target/"102").exists())
        self.assertEqual(json.loads((self.store.generated/"current"/"voicemail-web.json").read_text()),{"mailboxes":["100","101"]})
        h=self.account("100");other=self.account("101");disabled=self.account("102")
        route="/api/portal/voicemail"
        self.assertEqual(self.client.get(route).status_code,401)
        self.assertEqual(self.client.get(route,headers=HEADERS).status_code,403)
        self.assertEqual(self.client.get(route,headers=disabled).status_code,403)
        mine=self.client.get(route,headers=h).json()
        self.assertEqual(mine["status"],"recent")
        message=mine["messages"][0]
        self.assertEqual(message["caller"],"Caller 100")
        self.assertNotIn("audio_sha256",message)
        clip=self.client.get(route+"/"+message["id"],headers=h)
        self.assertEqual(clip.status_code,200)
        self.assertEqual(clip.headers["content-type"],"audio/wav")
        self.assertEqual(self.client.get(route+"/"+message["id"],headers=other).status_code,404)
        self.assertEqual(self.client.get(route+"/not-an-id",headers=h).status_code,404)
        manifest=self.target/"100"/"manifest.json"
        m=json.loads(manifest.read_text());m["updated"]=int(time.time())-100;manifest.write_text(json.dumps(m))
        self.assertEqual(self.client.get(route,headers=h).json()["status"],"stale")
        self.assertEqual(self.client.get(route+"/"+message["id"],headers=h).status_code,404)

    def test_bounded_cleanup_and_integrity(self):
        for i in range(12):self.fixture("100",index=i)
        self.fixture("101","Old")
        sync(self.source,self.target,self.policy)
        data=mailbox(self.target,"100")
        self.assertEqual(len(data["messages"]),MAX_MESSAGES)
        record=data["messages"][0]
        wav=self.target/"100"/(record["id"]+".wav")
        wav.write_bytes(b"modified")
        with self.assertRaises(ValueError):audio(self.target,"100",record["id"])
        self.policy.write_text(json.dumps({"mailboxes":["101"]}))
        sync(self.source,self.target,self.policy)
        self.assertEqual(mailbox(self.target,"100")["messages"],[])
        self.assertFalse(list((self.target/"100").glob("*.wav")))
        self.assertEqual(mailbox(self.target,"101")["messages"][0]["folder"],"Old")


if __name__=="__main__":unittest.main()
