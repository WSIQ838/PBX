"""Uploaded waiting audio is scoped to a single queue and frozen at startup."""
import base64
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
import wave

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/"backend"),str(ROOT/"asterisk")]
from config import Configuration, Network, render
from store import Store, Conflict
from stage_snapshot import stage

SECRET="synthetic-secret-123456"
def fixture(identifier=""):
    return {"extensions":[{"number":"101","name":"Agent","password":SECRET},
                          {"number":"102","name":"Caller","password":SECRET}],
            "queues":[{"number":"201","name":"Sales","members":["101"],"hold_music":identifier},
                      {"number":"202","name":"Support","members":["101"]}]}

def audio(sample):
    buf=io.BytesIO()
    with wave.open(buf,"wb") as w:
        w.setparams((1,2,8000,0,"NONE","not compressed"))
        w.writeframes(sample.to_bytes(2,"little",signed=True)*8000)
    return base64.b64encode(buf.getvalue()).decode()

class QueueHoldMusicTests(unittest.TestCase):
    def test_legacy_render_and_invalid_reference(self):
        data=fixture()
        del data["queues"][0]["hold_music"]
        cfg=Configuration.model_validate(data)
        files=render(cfg,Network())
        self.assertEqual(cfg.queues[0].hold_music,"")
        self.assertEqual(json.loads(files["queue-hold-music.json"]),{})
        self.assertIn("Queue(q-201,r,,,90)",files["extensions.conf"])
        self.assertNotIn("musicclass=",files["queues.conf"])
        for bad in ("../notice","custom-"+"G"*64,"default","custom-"+"0"*64+"\nmode=custom"):
            with self.assertRaises(ValueError):
                Configuration.model_validate(fixture(bad))

    def test_render_and_snapshot_scope_and_integrity(self):
        with TemporaryDirectory() as d:
            root=Path(d); store=Store(root/"state",root/"generated")
            identifier=store.upload_prompt("Waiting track",audio(1000))
            notice=store.upload_prompt("Other greeting",audio(2000))
            data=fixture(identifier)
            data["auto_attendants"]=[{"number":"203","name":"Menu","prompt":notice,
                "choices":[{"digit":"1","destination":"101"}],"fallback":"101"}]
            with self.assertRaises(ValueError):
                store.save(0,Configuration.model_validate(fixture("custom-"+"0"*64)))
            cfg=Configuration.model_validate(data)
            rev,_=store.save(0,cfg)
            self.assertEqual(cfg.custom_prompts(),{identifier,notice})
            files=render(cfg,Network())
            self.assertIn("musicclass=pbx-q-201",files["queues.conf"])
            self.assertNotIn("musicclass=pbx-q-202",files["queues.conf"])
            self.assertIn("Queue(q-201,,,,90)",files["extensions.conf"])
            self.assertIn("Queue(q-202,r,,,90)",files["extensions.conf"])
            with self.assertRaises(Conflict):store.remove_prompt(identifier,rev,"local")
            store.generate(rev,Network())
            active=root/"active"
            stage(store.generated,active)
            hold=active/"hold-music"/"201"
            self.assertEqual([p.name for p in hold.iterdir()],["track.wav"])
            self.assertEqual((hold/"track.wav").read_bytes(),store.read_prompt(identifier))
            self.assertNotEqual((hold/"track.wav").read_bytes(),store.read_prompt(notice))
            self.assertFalse((active/"hold-music"/"202").exists())
            self.assertIn(f"directory={hold}",(active/"queue-musiconhold.conf").read_text())
            # New draft/recovery reference protection and snapshot removal on restart.
            data["queues"][0]["hold_music"]=""
            rev,_=store.save(rev,Configuration.model_validate(data))
            with self.assertRaises(Conflict):store.remove_prompt(identifier,rev,"local")
            store.generate(rev,Network())
            self.assertTrue(hold.exists())
            stage(store.generated,active)
            self.assertFalse(hold.exists())
            self.assertFalse((active/"queue-musiconhold.conf").exists())

    def test_recording_and_transfer_preserve_security_options(self):
        track="custom-"+"1"*64
        data=fixture(track)
        data["extensions"][0]["internal_transfer"]=True
        data["queues"][0]["agent_transfer"]=True
        self.assertIn("Queue(q-201,it,,,90)",render(Configuration.model_validate(data),Network())["extensions.conf"])
        data["queues"][0]["agent_transfer"]=False
        data["recording"]={"members":["101","102"],"queue_numbers":["201"],
                           "queue_consent_prompt":"custom-"+"2"*64,"queue_agent_prompt":"custom-"+"3"*64,
                           "queue_total_seconds":120}
        dial=render(Configuration.model_validate(data),Network())["extensions.conf"]
        self.assertIn("(ordinary),Queue(q-201,i,,,90)",dial)
        self.assertIn("Queue(q-201,i,,/var/spool/asterisk/pbx-recordings/notice/custom-",dial)
        self.assertNotIn("Queue(q-201,ri",dial)

    def test_tampered_policy_fails_closed(self):
        with TemporaryDirectory() as d:
            root=Path(d); store=Store(root/"state",root/"generated")
            identifier=store.upload_prompt("Waiting track",audio(1000))
            rev,_=store.save(0,Configuration.model_validate(fixture(identifier)))
            store.generate(rev,Network())
            policy=store.generated/"current"/"queue-hold-music.json"
            for tampered in ({},{"../../escape":identifier},{"201":"custom-"+"0"*64}):
                policy.write_text(json.dumps(tampered))
                with self.assertRaises(ValueError):stage(store.generated,root/"active")
