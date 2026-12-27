"""Mixed WebRTC desk-extension source and HTTPS provisioning tests; no calls."""
import tempfile
from pathlib import Path
import sys
import time
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from config import Configuration,Network,render
from main import create_app
from store import Store
from fastapi.testclient import TestClient

TOKEN="test-recovery-"+"x"*40
H={"Authorization":"Bearer "+TOKEN}
SIP="valid-sip-test-password-123456"
PW="valid-account-test-password-123456"
NET={"external_host":"pbx.example.test","sip_port":8089,"sip_security":"wss-dtls",
     "ice_container_ip":"172.29.88.10","ice_media_ip":"192.168.1.202"}
CFG={"extensions":[{"number":"101","name":"Browser","password":SIP},
                   {"number":"103","name":"Desk","password":SIP,"device_transport":"desk-tls"}]}

class MixedDeskTests(unittest.TestCase):
    def test_opt_in_and_exact_listener_policy(self):
        cfg=Configuration.model_validate(CFG)
        self.assertNotIn("allow_desk_tls",Network(**NET).model_dump())
        self.assertNotIn("device_transport",cfg.extensions[0].model_dump())
        for net in (Network(),Network(**NET),Network(external_host="pbx.example.test",sip_security="tls-srtp",sip_port=5061)):
            with self.assertRaises(ValueError):render(cfg,net)
        with self.assertRaises(ValueError):Network(allow_desk_tls=True)
        with self.assertRaises(ValueError):Network(**{**NET,"sip_port":5063},allow_desk_tls=True)
        net=Network(**NET,allow_desk_tls=True,allow_secure_carriers=True,carrier_external_host="carrier-pbx.example.test")
        f=render(cfg,net);p=f["pjsip.conf"];d=f["extensions.conf"]
        self.assertIn("[transport-wss]\ntype=transport\nprotocol=wss",p)
        self.assertIn("[transport-tls]\ntype=transport\nprotocol=tls\nbind=0.0.0.0:5061",p)
        self.assertIn("[transport-desk-tls]\ntype=transport\nprotocol=tls\nbind=0.0.0.0:5063",p)
        self.assertIn("[103]\ntype=endpoint\ntransport=transport-desk-tls\nmedia_encryption=sdes\nmedia_encryption_optimistic=no\nmedia_address=192.168.1.202",p)
        self.assertIn("[101]\ntype=endpoint\ntransport=transport-wss\nwebrtc=yes",p)
        self.assertNotIn("protocol=udp",p)
        self.assertEqual(net.phone_connection(cfg.extensions[0]),("wss-dtls","pbx.example.test",8089))
        self.assertEqual(net.phone_connection(cfg.extensions[1]),("tls-srtp","pbx.example.test",5063))
        desk=d.split("[phone-103]\n")[1].split("\n[",1)[0]
        browser=d.split("[phone-101]\n")[1].split("\n[",1)[0]
        self.assertIn("exten => 101,1,GotoIf",desk)
        self.assertIn("exten => *43,1,GotoIf",desk)
        self.assertIn("^[0-9.]+:5063$",desk)
        self.assertIn("NoOp(PBX secure desk ingress)",desk)
        self.assertIn("Dial(PJSIP/101,25)",desk)
        self.assertNotIn("secure desk ingress",browser)
        self.assertIn("Dial(PJSIP/103,25)",browser)

    def test_per_extension_setup_enrollment_and_browser_denial(self):
        net=Network(**NET,allow_desk_tls=True)
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);store=Store(root/"state",root/"generated");report=root/"status.txt"
            with TestClient(create_app(store,TOKEN,net,telemetry_path=report),base_url="https://testserver") as c:
                response=c.put("/api/state",headers=H,json={"revision":0,"config":CFG})
                self.assertEqual(response.status_code,200,response.text)
                self.assertEqual(c.post("/api/generate",headers=H,json={"revision":1}).status_code,200)
                for number,security,port in (("101","WSS",8089),("103","TLS",5063)):
                    r=c.get("/api/provisioning/"+number,headers=H)
                    self.assertEqual(r.status_code,200,r.text)
                    profile=r.json()["profile"]
                    self.assertEqual((profile["transport"],profile["port"]),(security,port))
                    self.assertNotIn(SIP,r.text)
                    name="desk"+number
                    self.assertEqual(c.post("/api/accounts",headers=H,json={"create":True,"account":{"username":name,"display_name":name,"role":"user","extension":number,"password":PW}}).status_code,200)
                    actor={"Authorization":"Bearer "+c.post("/api/session/login",json={"username":name,"password":PW}).json()["token"]}
                    self.assertEqual(c.get("/api/portal/webphone",headers=actor).status_code,403 if number=="103" else 409)
                    if number=="101":
                        browser=actor
                directory=(store.generated/"current").resolve()
                metadata=(directory/"revision.json").read_text().strip()
                report.write_text(f"{int(time.time())}\nSnapshot identity at startup: {directory.name}\nSnapshot metadata at startup: {metadata}\nSystem uptime: 1 second\n")
                self.assertEqual(c.get("/api/portal/webphone",headers=browser).status_code,200)
                generic={"revision":1,"extension":"103","format":"generic"}
                denied=c.post("/api/enrollments",headers=H,json={**generic,"extension":"101"})
                self.assertEqual(denied.status_code,422)
                denied=c.post("/api/enrollments",headers=H,json={**generic,"format":"poly-vvx-ucs64","mac":"001122334455"})
                self.assertEqual(denied.status_code,422)
                issued=c.post("/api/enrollments",headers=H,json=generic)
                self.assertEqual(issued.status_code,200,issued.text)
                path=issued.json()["path"]
                claim=c.get(path)
                self.assertEqual(claim.status_code,200,claim.text)
                self.assertEqual((claim.json()["host"],claim.json()["port"],claim.json()["transport"]),("pbx.example.test",5063,"TLS"))
                self.assertEqual(claim.json()["password"],SIP)
                self.assertEqual(c.get(path).status_code,404)
                issued=c.post("/api/enrollments",headers=H,json={**generic,"format":"yealink-v73","mac":"001122334455"})
                self.assertEqual(issued.status_code,200,issued.text)
                self.assertIn("account.1.sip_server.1.port = 5063",c.get(issued.json()["path"]).text)

if __name__=="__main__":unittest.main()
