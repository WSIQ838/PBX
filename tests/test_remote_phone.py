"""Private VPN bind and generated engine identity contract; no network activity."""
import json
from pathlib import Path
import sys,tempfile,unittest
root=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(root/"backend"),str(root/"asterisk")]
from config import Configuration,Network,render
from store import Store
from stage_snapshot import stage

IP="10.77.89.1"
class RemotePhoneTests(unittest.TestCase):
    def test_exact_private_address_secure_only_no_carrier(self):
        args={"remote_phone_ip":IP,"external_host":IP,"sip_port":5061,"sip_security":"tls-srtp"}
        net=Network(**args)
        cfg=Configuration.model_validate({"extensions":[{"number":"101","name":"Remote","password":"x"*24}]})
        p=render(cfg,net)["pjsip.conf"]
        self.assertIn("external_media_address="+IP,p)
        self.assertIn("external_signaling_address="+IP,p)
        self.assertIn("external_signaling_port=5061",p)
        self.assertIn("media_encryption=sdes",p)
        self.assertIn("media_encryption_optimistic=no",p)
        self.assertIn("media_address="+IP,p.split("[101]",1)[1])
        self.assertIn("bind_rtp_to_media_address=no",p)
        ordinary=render(cfg,Network(external_host="127.0.0.1",sip_port=5061,sip_security="tls-srtp"))["pjsip.conf"]
        self.assertNotIn("\nmedia_address=",ordinary)
        self.assertNotIn("bind_rtp_to_media_address=",ordinary)
        self.assertNotIn("protocol=udp",p)
        for changes in ({"external_host":"10.77.89.2"},{"sip_port":5060},{"sip_security":"udp"},{"allow_secure_carriers":True},
                        {"remote_phone_ip":"127.0.0.1","external_host":"127.0.0.1"},{"remote_phone_ip":"0.0.0.0","external_host":"0.0.0.0"},
                        {"remote_phone_ip":"203.0.113.1","external_host":"203.0.113.1"},
                        {"remote_phone_ip":"172.29.88.50","external_host":"172.29.88.50"},
                        {"remote_phone_ip":"sip.example.invalid","external_host":"sip.example.invalid"}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):Network(**{**args,**changes})

    def test_engine_refuses_changed_or_missing_remote_bind(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder);store=Store(p/"state",p/"generated")
            cfg=Configuration.model_validate({"extensions":[{"number":"101","name":"Remote","password":"x"*24}]})
            store.save(0,cfg)
            net=Network(remote_phone_ip=IP,external_host=IP,sip_port=5061,sip_security="tls-srtp")
            store.generate(1,net)
            runtime=p/"runtime"
            stage(store.generated,runtime,mode="tls-srtp",remote_phone_ip=IP)
            self.assertEqual(json.loads((runtime/"revision.json").read_text())["network"]["remote_phone_ip"],IP)
            for remote in ("","10.77.89.2"):
                with self.assertRaises(ValueError):stage(store.generated,runtime,mode="tls-srtp",remote_phone_ip=remote)
            ordinary=Network(external_host="127.0.0.1",sip_port=5061,sip_security="tls-srtp")
            store.generate(1,ordinary)
            with self.assertRaises(ValueError):stage(store.generated,runtime,mode="tls-srtp",remote_phone_ip=IP)
            stage(store.generated,runtime,mode="tls-srtp")

if __name__=="__main__":unittest.main()
