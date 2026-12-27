"""Private browser-call configuration and profile authorization; no calls."""
import base64
import hmac
from pathlib import Path
import sys
import tempfile
import time
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from config import Configuration, Network, render
from main import create_app
from store import Store
from turn_access import ice_profile,read_secret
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
        for value in ("protocol=wss","webrtc=yes","media_encryption=dtls","media_encryption_optimistic=no","dtls_auto_generate_cert=yes","from_domain=pbx.example.test"):
            self.assertIn(value,f["pjsip.conf"])
        self.assertNotIn("protocol=udp",f["pjsip.conf"])
        self.assertIn("tlsbindaddr=0.0.0.0:8089",f["http-pbx.conf"])
        self.assertIn("172.29.88.10 => 192.168.1.202",f["rtp-ice.conf"])
        self.assertIn("enabled=no",render(cfg,Network())["http-pbx.conf"])
        for field,value in (("ice_media_ip","8.8.8.8"),("ice_container_ip","192.168.1.3"),("ice_media_ip","172.29.88.2"),("external_host","")):
            with self.assertRaises(ValueError):Network(**{**NET,field:value})
    def test_mixed_carrier_configuration_and_assigned_numbers(self):
        # Default deployments and previously generated snapshot identities stay unchanged.
        self.assertNotIn("carrier_external_host",Network(**NET).model_dump())
        net=Network(**NET,allow_secure_carriers=True,carrier_external_host="sip-pbx.example.test")
        self.assertEqual(net.model_dump()["carrier_external_host"],"sip-pbx.example.test")
        for fields in ({"allow_secure_carriers":True},{"carrier_external_host":"sip-pbx.example.test"},
                       {"allow_secure_carriers":True,"carrier_external_host":"sip-pbx.example.test","sip_port":5061}):
            with self.assertRaises(ValueError):Network(**{**NET,**fields})
        cfg={"extensions":[{"number":n,"name":"Desk "+n,"password":SIP} for n in ("101","102")],
             "trunk":{"host":"carrier-fixture.test","security":"tls-srtp","port":5062,"mode":"ip",
                      "source_ips":["8.8.8.8/32"],"caller_id":"+12025550101"},
             "inbound":[{"did":"+12025550101","extension":"101"}],
             "outbound":[{"extension":"101","dial":"2025550102","destination":"+12025550102","accept_nanp_forms":True},
                         {"extension":"102","dial":"2025550103","destination":"+12025550103"},
                         {"extension":"101","dial":"2025550104","destination":"+12025550104","mode":"disabled"}]}
        conf=Configuration.model_validate(cfg)
        with self.assertRaises(ValueError):render(conf,Network(**NET))
        plain={**cfg,"trunk":{**cfg["trunk"],"security":"udp"}}
        with self.assertRaises(ValueError):render(Configuration.model_validate(plain),net)
        f=render(conf,net)
        p=f["pjsip.conf"];d=f["extensions.conf"]
        self.assertIn("[transport-wss]\ntype=transport\nprotocol=wss",p)
        self.assertIn("[101]\ntype=endpoint\ntransport=transport-wss\nwebrtc=yes",p)
        self.assertIn("[transport-tls]\ntype=transport\nprotocol=tls\nbind=0.0.0.0:5061",p)
        self.assertIn("[carrier]\ntype=endpoint\ntransport=transport-tls\nmedia_encryption=sdes\nmedia_encryption_optimistic=no",p)
        for value in ("external_media_address=sip-pbx.example.test","external_signaling_address=sip-pbx.example.test",
                      "external_signaling_port=5061","verify_server=yes","ca_list_file=/run/pbx-tls/carrier-ca.pem",
                      "contact=sips:carrier-fixture.test:5062"):
            self.assertIn(value,p)
        self.assertNotIn("protocol=udp",p)
        self.assertIn('exten => +12025550101,1,GotoIf($["${CHANNEL(pjsip,secure)}"="1"]?tls_signal)',d)
        self.assertIn('${CHANNEL(pjsip,local_addr)}',d)
        self.assertIn("same => n(tls_listener),NoOp(PBX secure carrier ingress)",d)
        self.assertIn("Dial(PJSIP/+12025550102@carrier,45,iS(300))",d)
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);store=Store(root/"state",root/"generated");report=root/"status.txt"
            def startup(identity=None,age=0):
                directory=(store.generated/"current").resolve()
                metadata=(directory/"revision.json").read_text().strip()
                report.write_text(f"{int(time.time())-age}\nSnapshot identity at startup: {identity or directory.name}\nSnapshot metadata at startup: {metadata}\nSystem uptime: 1 second\n")
            with TestClient(create_app(store,TOKEN,net,telemetry_path=report),base_url="https://testserver") as c:
                result=c.put("/api/state",headers=H,json={"revision":0,"config":cfg})
                self.assertEqual(result.status_code,200,result.text)
                self.assertEqual(c.post("/api/generate",headers=H,json={"revision":1}).status_code,200)
                for number,expected in (("101",["+12025550102","12025550102","2025550102"]),("102",["2025550103"])):
                    name="desk"+number
                    res=c.post("/api/accounts",headers=H,json={"create":True,"account":{"username":name,"display_name":name,"role":"user","extension":number,"password":PW}})
                    self.assertEqual(res.status_code,200,res.text)
                    headers={"Authorization":"Bearer "+c.post("/api/session/login",json={"username":name,"password":PW}).json()["token"]}
                    report.unlink(missing_ok=True)
                    self.assertEqual(c.get("/api/portal/webphone",headers=headers).status_code,409)
                    startup(identity="revision-other")
                    self.assertEqual(c.get("/api/portal/webphone/lease",headers=headers).status_code,409)
                    startup(age=65)
                    self.assertEqual(c.get("/api/portal/webphone",headers=headers).status_code,409)
                    startup()
                    profile=c.get("/api/portal/webphone",headers=headers)
                    self.assertEqual(profile.status_code,200,profile.text)
                    self.assertEqual(profile.json()["call_features"]["external_dial_numbers"],expected)
                    self.assertEqual(c.get("/api/portal/webphone/lease",headers=headers).json()["call_features"]["external_dial_numbers"],expected)
                    self.assertNotIn("carrier-fixture.test",profile.text)
                    self.assertNotIn(SIP,profile.text)
                # Same revision, newly generated directory: old startup cannot
                # authorize a new carrier profile until the engine applies it.
                prior=(store.generated/"current").resolve()
                self.assertEqual(c.post("/api/generate",headers=H,json={"revision":1}).status_code,200)
                self.assertNotEqual((store.generated/"current").resolve(),prior)
                self.assertEqual(c.get("/api/portal/webphone/lease",headers=headers).status_code,409)
                startup()
                self.assertEqual(c.get("/api/portal/webphone/lease",headers=headers).status_code,200)
                self.assertEqual(c.put("/api/state",headers=H,json={"revision":1,"config":cfg}).status_code,200)
                self.assertEqual(c.get("/api/portal/webphone/lease",headers=headers).status_code,409)

    def test_private_turn_credentials_and_deployment_constraints(self):
        url="turns:relay.example.test:5349?transport=tcp"
        secret=b"synthetic-turn-secret-"+b"x"*40
        net=Network(**NET,turn_url=url,turn_relay_only=True)
        profile=ice_profile(url,secret,"101",True,now=1760000033)
        server=profile["ice_servers"][0]
        timestamp=profile["turn_expires_at"]
        self.assertEqual(server["username"],f"{timestamp}:pbx-101")
        self.assertTrue(3540<timestamp-1760000033<=3600)
        self.assertEqual(server["credential"],base64.b64encode(hmac.digest(secret,server["username"].encode(),"sha1")).decode())
        self.assertNotIn(secret.decode(),str(profile))
        self.assertEqual(profile["ice_transport_policy"],"relay")
        self.assertNotEqual(ice_profile(url,secret,"102",True,now=1760000033),profile)
        for bad in ("turn:relay.example.test:3478","turns:127.0.0.1:5349?transport=tcp","turns:relay.example.test:5349?transport=udp","turns:user@relay.example.test:5349?transport=tcp","https://relay.example.test"):
            with self.assertRaises(ValueError):Network(**NET,turn_url=bad)
        with self.assertRaises(ValueError):Network(**NET,turn_relay_only=True)
        with self.assertRaises(ValueError):Network(turn_url=url)
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);file=root/"secret";file.write_bytes(secret+b"\n")
            self.assertEqual(read_secret(file),secret)
            file.write_bytes(b"weak")
            with self.assertRaises(ValueError):read_secret(file)
            store=Store(root/"state",root/"generated")
            with self.assertRaises(RuntimeError):create_app(store,TOKEN,net)
            app=create_app(store,TOKEN,net,turn_secret=secret)
            with TestClient(app,base_url="https://testserver") as client:
                cfg={"extensions":[{"number":"101","name":"Desk","password":SIP}]}
                self.assertEqual(client.put("/api/state",headers=H,json={"revision":0,"config":cfg}).status_code,200)
                self.assertEqual(client.post("/api/accounts",headers=H,json={"create":True,"account":{"username":"desk","display_name":"Desk","role":"user","extension":"101","password":PW}}).status_code,200)
                user={"Authorization":"Bearer "+client.post("/api/session/login",json={"username":"desk","password":PW}).json()["token"]}
                self.assertEqual(client.get("/api/portal/webphone",headers=user).status_code,409)
                self.assertEqual(client.post("/api/generate",headers=H,json={"revision":1}).status_code,200)
                self.assertEqual(client.get("/api/portal/webphone",headers=H).status_code,403)
                result=client.get("/api/portal/webphone",headers=user)
                self.assertEqual(result.status_code,200,result.text)
                self.assertEqual(result.headers["cache-control"],"no-store")
                server=result.json()["ice_servers"][0]
                self.assertEqual(server["urls"],[url])
                self.assertEqual(server["credential"],base64.b64encode(hmac.digest(secret,server["username"].encode(),"sha1")).decode())
                self.assertNotIn(secret.decode(),result.text)
                self.assertNotIn(secret.decode(),client.get("/api/state",headers=H).text)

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
                self.assertEqual(res.json()["ice_servers"],[])
                self.assertNotIn(SIP,res.text)
                self.assertIn("wss://pbx.example.test:8089",res.headers["Content-Security-Policy"])
                with TestClient(app,base_url="http://testserver") as plain:
                    self.assertEqual(plain.get("/api/portal/webphone",headers=user).status_code,403)
                self.assertEqual(client.put("/api/state",headers=H,json={"revision":1,"config":cfg}).status_code,200)
                self.assertEqual(client.get("/api/portal/webphone",headers=user).status_code,409)

    def test_workspace_lease_is_scoped_read_only_and_expires(self):
        from accounts import SESSION_IDLE
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            store=Store(root/"state",root/"generated")
            net=Network(**NET,turn_url="turns:relay.example.test:5349?transport=tcp")
            app=create_app(store,TOKEN,net,turn_secret=b"synthetic-test-secret-"+b"x"*40)
            path="/api/portal/webphone/lease"
            with TestClient(app,base_url="https://testserver") as c:
                cfg={"extensions":[{"number":"101","name":"Desk","password":SIP}]}
                self.assertEqual(c.put("/api/state",headers=H,json={"revision":0,"config":cfg}).status_code,200)
                self.assertEqual(c.post("/api/accounts",headers=H,json={"create":True,"account":{"username":"desk","display_name":"Desk","role":"user","extension":"101","password":PW}}).status_code,200)
                def login():
                    return {"Authorization":"Bearer "+c.post("/api/session/login",json={"username":"desk","password":PW}).json()["token"]}
                user=login()
                self.assertEqual(c.get(path).status_code,401)
                self.assertEqual(c.get(path,headers=H).status_code,403)
                self.assertEqual(c.get(path,headers=user).status_code,409)
                self.assertEqual(c.post("/api/generate",headers=H,json={"revision":1}).status_code,200)
                stamp=int(time.time())-120
                with store.connect() as db:
                    db.execute("UPDATE account_sessions SET last_seen=? WHERE username='desk'",(stamp,))
                res=c.get(path,headers=user)
                self.assertEqual(res.status_code,200,res.text)
                self.assertEqual(res.headers["cache-control"],"no-store")
                self.assertEqual(set(res.json()),{"extension","aor","sip_domain","wss_url","media_security","generated_revision","ice_transport_policy","call_features"})
                self.assertEqual(res.json()["extension"],"101")
                self.assertEqual(res.json()["generated_revision"],1)
                self.assertNotIn(SIP,res.text)
                with store.connect() as db:
                    self.assertEqual(db.execute("SELECT last_seen FROM account_sessions WHERE username='desk'").fetchone()[0],stamp)
                    db.execute("UPDATE account_sessions SET last_seen=? WHERE username='desk'",(int(time.time())-SESSION_IDLE-2,))
                self.assertEqual(c.get(path,headers=user).status_code,401)
                user=login()
                with TestClient(app,base_url="http://testserver") as plain:
                    self.assertEqual(plain.get(path,headers=user).status_code,403)
                self.assertEqual(c.post("/api/session/logout",headers=user,json={}).status_code,200)
                self.assertEqual(c.get(path,headers=user).status_code,401)
                user=login()
                self.assertEqual(c.put("/api/state",headers=H,json={"revision":1,"config":cfg}).status_code,200)
                self.assertEqual(c.get(path,headers=user).status_code,409)


    def test_feature_permissions_follow_assigned_extension_and_generated_revision(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);store=Store(root/"state",root/"generated")
            app=create_app(store,TOKEN,Network(**NET))
            def phone(number,**extra):
                return {"number":number,"name":"Desk "+number,"password":SIP,**extra}
            with TestClient(app,base_url="https://testserver") as c:
                cfg={"extensions":[phone("101",native_refer=True),phone("102"),phone("103")]}
                self.assertEqual(c.put("/api/state",headers=H,json={"revision":0,"config":cfg}).status_code,200)
                def user(number):
                    name="desk"+number
                    response=c.post("/api/accounts",headers=H,json={"create":True,"account":{"username":name,"display_name":name,"role":"user","extension":number,"password":PW}})
                    self.assertEqual(response.status_code,200,response.text)
                    return {"Authorization":"Bearer "+c.post("/api/session/login",json={"username":name,"password":PW}).json()["token"]}
                a,b=user("101"),user("102")
                self.assertEqual(c.post("/api/generate",headers=H,json={"revision":1}).status_code,200)
                def features(headers):
                    res=c.get("/api/portal/webphone",headers=headers)
                    self.assertEqual(res.status_code,200,res.text)
                    found=res.json()["call_features"]
                    self.assertEqual(c.get("/api/portal/webphone/lease",headers=headers).json()["call_features"],found)
                    return found
                self.assertEqual(features(a)["native_refer_targets"],["102","103"])
                self.assertEqual(features(b)["native_refer_targets"],[])
                self.assertEqual(features(a)["parking_slots"],[])
                cfg={"extensions":[phone("101",pickup_group=1),phone("102",pickup_group=1),phone("103",internal_transfer=True),phone("104",forward_mode="always",forward_to="102")],
                    "additional_parking":[{"base":720,"members":["101","102"],"timeout":60,"fallback":"101"}]}
                self.assertEqual(c.put("/api/state",headers=H,json={"revision":1,"config":cfg}).status_code,200)
                self.assertEqual(c.get("/api/portal/webphone/lease",headers=a).status_code,409)
                third=user("103")
                self.assertEqual(c.post("/api/generate",headers=H,json={"revision":2}).status_code,200)
                f=features(a)
                self.assertEqual(f["native_refer_targets"],[])
                self.assertEqual(f["parking_slots"],[str(n) for n in range(721,731)])
                self.assertEqual(f["parking_targets"],["102"])
                self.assertTrue(f["pickup"])
                f=features(third)
                self.assertEqual(f["parking_slots"],[])
                self.assertEqual(f["parking_targets"],[])
                self.assertEqual(f["dtmf_transfer_targets"],["101","102"])
                self.assertTrue(f["dtmf_transfer"])
                self.assertFalse(f["pickup"])
