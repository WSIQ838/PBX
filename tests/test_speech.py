"""Offline speech preview validation, PCM conversion and API privilege checks."""
from pathlib import Path
import base64
import io
import sys
import struct
import tempfile
import unittest
from unittest.mock import patch
import wave
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"backend"))
from config import Network
from main import create_app
from speech import SpeechPreview,SpeechBusy,SpeechUnavailable,convert,synthesize,downsample
from store import Store
from pydantic import ValidationError
from fastapi.testclient import TestClient
from prompts import canonical_prompt

TOKEN="test-tts-"+"x"*40
H={"Authorization":"Bearer "+TOKEN}


def wav(rate=22050,channels=1):
    raw=io.BytesIO()
    with wave.open(raw,"wb") as f:
        f.setparams((channels,2,rate,0,"NONE","not compressed"))
        f.writeframes(bytes(rate*2*channels))
    return raw.getvalue()


class SpeechTests(unittest.TestCase):
    def test_plain_text_and_pcm(self):
        self.assertEqual(SpeechPreview(text="  Buenos días.\n").text,"Buenos días.")
        for data in ({"text":"<voice>bad</voice>"},{"text":"[[bad]]"},{"text":"hello\x00"},{"text":"a"*401},
                     {"text":"a","voice":"../../bad"},{"text":"a","speed":999},{"text":" "},
                     {"text":"x "*76}):
            with self.subTest(data=data),self.assertRaises(ValidationError):SpeechPreview.model_validate(data)
        output=convert(wav())
        identifier,canonical,seconds=canonical_prompt(base64.b64encode(output).decode())
        self.assertEqual(seconds,1);self.assertEqual(canonical,output)
        self.assertEqual(downsample(struct.pack("<hhhh",2000,0,-2000,0),16000),struct.pack("<hh",1000,-1000))
        self.assertEqual(downsample(struct.pack("<h",1234)*22050,22050),struct.pack("<h",1234)*8000)
        self.assertTrue(identifier.startswith("custom-"))
        with self.assertRaises(ValueError):convert(wav(channels=2))
        with self.assertRaises(ValueError):convert(b"not a wav")

    def test_fixed_process_and_stdin_no_shell(self):
        def fake(args,**options):
            self.assertEqual(args[:7],["/usr/bin/espeak-ng","--stdin","-b","1","-v","es","-s"])
            self.assertEqual(options["input"],"Hola.".encode())
            self.assertNotIn("shell",options)
            self.assertEqual(options["timeout"],8)
            Path(args[-1]).write_bytes(wav())
        with patch("speech.subprocess.run",side_effect=fake):
            self.assertTrue(synthesize(SpeechPreview(text="Hola.",voice="es")).startswith(b"RIFF"))
        with patch("speech.subprocess.run",side_effect=FileNotFoundError):
            with self.assertRaises(SpeechUnavailable):synthesize(SpeechPreview(text="Hello."))

    def test_preview_admin_only_not_automatically_saved(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);store=Store(root/"state",root/"generated")
            with TestClient(create_app(store,TOKEN,Network())) as client:
                body={"text":"Confidential greeting text.","voice":"en-us"}
                self.assertEqual(client.post("/api/prompts/speech-preview",json=body).status_code,401)
                account={"username":"operator-test","display_name":"Operator","role":"operator","extension":"","password":"operator-fixture-password"}
                self.assertEqual(client.post("/api/accounts",headers=H,json={"create":True,"account":account}).status_code,200)
                login=client.post("/api/session/login",json={"username":account["username"],"password":account["password"]}).json()
                headers={"Authorization":"Bearer "+login["token"]}
                with patch("main.synthesize",return_value=convert(wav())) as fake:
                    self.assertEqual(client.post("/api/prompts/speech-preview",headers=headers,json=body).status_code,403)
                    response=client.post("/api/prompts/speech-preview",headers=H,json=body)
                    self.assertEqual(response.status_code,200)
                    self.assertTrue(response.content.startswith(b"RIFF"))
                    self.assertEqual(response.headers["Cache-Control"],"no-store")
                    self.assertEqual(fake.call_count,1)
                    self.assertEqual(store.prompt_list(),[])
                    audit=str(store.audit_log())
                    self.assertIn("greeting-speech-preview",audit)
                    self.assertNotIn(body["text"],audit)
                with patch("main.synthesize",side_effect=SpeechBusy):
                    self.assertEqual(client.post("/api/prompts/speech-preview",headers=H,json=body).status_code,429)
