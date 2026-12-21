"""Restricted desk-phone BLF policy: model, generation and assigned-user scope."""
import sys,tempfile,unittest
from pathlib import Path
from copy import deepcopy
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from config import Configuration,Network,render
from main import create_app
from store import Store
from fastapi.testclient import TestClient

SIP="unit-blf-sip-password-"+("x"*22)
RECOVERY="unit-blf-admin-"+("y"*40)
PW="unit-blf-assigned-password-123"
BASE={"extensions":[
    {"number":"101","name":"Watcher","password":SIP,"blf_targets":["102","103"]},
    {"number":"102","name":"Shared","password":SIP,"share_blf":True},
    {"number":"103","name":"Private","password":SIP,"share_presence":True},
    {"number":"104","name":"Unrelated","password":SIP}
]}

class BLFTests(unittest.TestCase):
    def test_exact_separate_opt_in_hint_context_and_revocation(self):
        for network in (Network(),Network(external_host="pbx.example.test",sip_security="tls-srtp"),
                        Network(external_host="pbx.example.test",sip_security="wss-dtls",ice_container_ip="172.29.88.10",ice_media_ip="192.168.1.20")):
            data=render(Configuration.model_validate(BASE),network)
            self.assertEqual(data["pjsip.conf"].count("subscribe_context="),1)
            self.assertIn("context=phone-101\nsubscribe_context=blf-101",data["pjsip.conf"])
            self.assertIn("[blf-101]\nexten => 102,hint,PJSIP/102\n\n[phone-101]",data["extensions.conf"])
            self.assertEqual(data["extensions.conf"].count(",hint,"),1)
            self.assertNotIn("include => blf-",data["extensions.conf"])
        changed=deepcopy(BASE);changed["extensions"][1]["share_blf"]=False
        rendered=render(Configuration.model_validate(changed),Network())
        self.assertNotIn("subscribe_context=",rendered["pjsip.conf"])
        self.assertNotIn(",hint,",rendered["extensions.conf"])
    def test_invalid_target_lists_are_refused(self):
        for targets in (["101"],["102","102"],["105"],["911"],["*43"],["sip:102@x"],["102"]*21):
            data=deepcopy(BASE);data["extensions"][0]["blf_targets"]=targets
            with self.assertRaises(ValueError):Configuration.model_validate(data)
    def test_personal_sharing_toggle_and_administrator_only_watcher_assignment(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);store=Store(root/"state",root/"generated")
            with TestClient(create_app(store,RECOVERY,Network(),root/"cdr",root/"status")) as client:
                admin={"Authorization":"Bearer "+RECOVERY}
                self.assertEqual(client.put("/api/state",headers=admin,json={"revision":0,"config":BASE}).status_code,200)
                def login(ext):
                    self.assertEqual(client.post("/api/accounts",headers=admin,json={"create":True,"account":{
                        "username":"blf-"+ext,"display_name":"BLF "+ext,"role":"user","extension":ext,"password":PW}}).status_code,200)
                    r=client.post("/api/session/login",json={"username":"blf-"+ext,"password":PW})
                    self.assertEqual(r.status_code,200)
                    return {"Authorization":"Bearer "+r.json()["token"]}
                watcher,shared,outside=map(login,("101","102","104"))
                profile=client.get("/api/portal",headers=watcher).json()
                self.assertEqual(profile["blf_targets"],[
                    {"number":"102","name":"Shared","share_blf":True},
                    {"number":"103","name":"Private","share_blf":False}])
                self.assertEqual(client.get("/api/portal",headers=outside).json()["blf_targets"],[])
                pref={"revision":profile["revision"],"do_not_disturb":False,"forward_mode":"off","forward_to":"","ring_timeout":25}
                self.assertEqual(client.put("/api/portal",headers=watcher,json={**pref,"blf_targets":["104"]}).status_code,422)
                self.assertEqual(client.put("/api/portal",headers=shared,json={**pref,"share_blf":False}).status_code,200)
                profile=client.get("/api/portal",headers=watcher).json()
                self.assertFalse(profile["blf_targets"][0]["share_blf"])
                self.assertEqual(profile["extension"]["blf_targets"],["102","103"])
