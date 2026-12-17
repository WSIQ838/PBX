"""Private browser-call configuration and profile authorization; no calls."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from config import Configuration, Network, render
from main import create_app
from store import Store
from fastapi.testclient import TestClient

TOKEN="test-recovery-"+"x"*40
H={"Authorization":"Bearer "+TOKEN}
SIP="valid-sip-test-password-123456"
PW="valid-account-test-password-123456"
NET={"external_host":"pbx.example.test","sip_port":8089,"sip_security":"wss-dtls",
     "ice_container_ip":"172.29.88.10","ice_media_ip":"192.168.1.202"}

class WebphoneTests(unittest.TestCase):
    def test_render_auth_and_encryption(self):
        cfg=Configuration.model_validate({"extensions":[{"number":"101","name":"Desk","password":SIP}]})
        f=render(cfg,Network(**NET))
        for value in ("protocol=wss","webrtc=yes","media_encryption=dtls","media_encryption_optimistic=no","dtls_auto_generate_cert=yes"):
            self.assertIn(value,f["pjsip.conf"])
        self.assertNotIn("protocol=udp",f["pjsip.conf"])
        self.assertIn("tlsbindaddr=0.0.0.0:8089",f["http-pbx.conf"])
        self.assertIn("172.29.88.10 => 192.168.1.202",f["rtp-ice.conf"])
        self.assertIn("enabled=no",render(cfg,Network())["http-pbx.conf"])
        for field,value in (("ice_media_ip","8.8.8.8"),("ice_container_ip","192.168.1.3"),("ice_media_ip","172.29.88.2"),("external_host","")):
            with self.assertRaises(ValueError):Network(**{**NET,field:value})
    def test_profile_scoped_https_and_current_revision(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            store=Store(root/"state",root/"generated")
            app=create_app(store,TOKEN,Network(**NET))
            with TestClient(app,base_url="https://testserver") as client:
                cfg={"extensions":[{"number":"101","name":"Desk","password":SIP}]}
                self.assertEqual(client.put("/api/state",headers=H,json={"revision":0,"config":cfg}).status_code,200)
                self.assertEqual(client.post("/api/accounts",headers=H,json={"create":True,"account":{"username":"desk","display_name":"Desk","role":"user","extension":"101","password":PW}}).status_code,200)
                login=client.post("/api/session/login",json={"username":"desk","password":PW})
                user={"Authorization":"Bearer "+login.json()["token"]}
                self.assertEqual(client.get("/api/portal/webphone",headers=H).status_code,403)
                self.assertEqual(client.get("/api/portal/webphone",headers=user).status_code,409)
                self.assertEqual(client.post("/api/generate",headers=H,json={"revision":1}).status_code,200)
                res=client.get("/api/portal/webphone",headers=user)
                self.assertEqual(res.status_code,200,res.text)
                self.assertEqual(res.json()["aor"],"sip:101@pbx.example.test")
                self.assertEqual(res.json()["wss_url"],"wss://pbx.example.test:8089/ws")
                self.assertNotIn(SIP,res.text)
                self.assertIn("wss://pbx.example.test:8089",res.headers["Content-Security-Policy"])
                with TestClient(app,base_url="http://testserver") as plain:
                    self.assertEqual(plain.get("/api/portal/webphone",headers=user).status_code,403)
                self.assertEqual(client.put("/api/state",headers=H,json={"revision":1,"config":cfg}).status_code,200)
                self.assertEqual(client.get("/api/portal/webphone",headers=user).status_code,409)
