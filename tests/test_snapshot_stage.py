"""Runtime freeze isolation with real generated snapshots, without calling Asterisk."""
import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"asterisk"))
from stage_snapshot import stage

class SnapshotStageTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory();self.root=Path(self.tmp.name)
        self.generated=self.root/"generated";self.generated.mkdir()
        self.runtime=self.root/"active"

    def tearDown(self):
        self.tmp.cleanup()

    def snapshot(self,name,revision=1,mode="udp",prompt=None):
        path=self.generated/name;path.mkdir()
        (path/"revision.json").write_text(json.dumps({"revision":revision,"sip_security":mode}))
        (path/"pjsip.conf").write_text("endpoint-"+name)
        (path/"extensions.conf").write_text("test /var/lib/pbx-config/current/prompts/sample")
        if prompt is not None:
            (path/"prompts").mkdir()
            prompt_id=hashlib.sha256(prompt).hexdigest()
            (path/"prompts"/("custom-"+prompt_id+".wav")).write_bytes(prompt)
        link=self.generated/"next";link.symlink_to(name,target_is_directory=True)
        link.replace(self.generated/"current")
        return path

    def test_runtime_frozen_across_generate_and_prune(self):
        source=self.snapshot("revision-one",1,prompt=b"synthetic")
        (source/"conference-policy.json").write_text('{"revision":1,"rooms":["202"]}')
        self.assertEqual(stage(self.generated,self.runtime),str(source))
        (source/"conference-policy.json").write_text('{"revision":1,"rooms":["203"]}')
        self.assertEqual(json.loads((self.runtime/"conference-policy.json").read_text())["rooms"],["202"])
        self.assertIn(str(self.runtime/"prompts"),(self.runtime/"extensions.conf").read_text())
        self.assertEqual((self.runtime/"pjsip.conf").stat().st_mode&0o777,0o600)
        self.snapshot("revision-two",2)
        import shutil
        shutil.rmtree(source)
        self.assertEqual((self.runtime/"pjsip.conf").read_text(),"endpoint-revision-one")
        self.assertEqual(len(list((self.runtime/"prompts").iterdir())),1)
        stage(self.generated,self.runtime)
        self.assertEqual((self.runtime/"pjsip.conf").read_text(),"endpoint-revision-two")
        self.assertFalse((self.runtime/"prompts").exists())

    def test_missing_and_mismatched_snapshot_fail_closed(self):
        self.assertEqual(stage(self.generated,self.runtime),"")
        self.assertEqual(list(self.runtime.iterdir()),[])
        with self.assertRaises(ValueError):stage(self.generated,self.runtime,"tls-srtp")
        self.snapshot("revision-one",mode="tls-srtp")
        with self.assertRaises(ValueError):stage(self.generated,self.runtime,"udp")
        stage(self.generated,self.runtime,"tls-srtp")
        self.snapshot("revision-two",mode="wss-dtls")
        with self.assertRaises(FileNotFoundError):stage(self.generated,self.runtime,"wss-dtls")

    def test_secure_carrier_snapshot_requires_matching_host_opt_in(self):
        source=self.snapshot("revision-secure",mode="tls-srtp")
        with self.assertRaises(ValueError):stage(self.generated,self.runtime,"tls-srtp",True)
        (source/"revision.json").write_text(json.dumps({"revision":1,"sip_security":"tls-srtp","network":{"allow_secure_carriers":True}}))
        with self.assertRaises(ValueError):stage(self.generated,self.runtime,"tls-srtp")
        self.assertEqual(stage(self.generated,self.runtime,"tls-srtp",True),str(source))
        with self.assertRaises(ValueError):stage(self.generated,self.runtime,"udp",True)

    def test_mixed_requires_matching_snapshot_and_explicit_carrier_host(self):
        source=self.snapshot("revision-mixed",mode="wss-dtls")
        for filename in ("http-pbx.conf","rtp-ice.conf"):(source/filename).write_text("fixture")
        host="sip-pbx.example.test"
        metadata={"revision":1,"sip_security":"wss-dtls","network":{
            "allow_secure_carriers":True,"carrier_external_host":host,"sip_port":8089}}
        (source/"revision.json").write_text(json.dumps(metadata))
        for opts in ({},{"secure_carriers":True},{"secure_carriers":True,"carrier_external_host":"wrong.test"},
                     {"carrier_external_host":host}):
            with self.assertRaises(ValueError):stage(self.generated,self.runtime,"wss-dtls",**opts)
        self.assertEqual(stage(self.generated,self.runtime,"wss-dtls",True,carrier_external_host=host),str(source))
        metadata["network"]["sip_port"]=5061
        (source/"revision.json").write_text(json.dumps(metadata))
        with self.assertRaises(ValueError):stage(self.generated,self.runtime,"wss-dtls",True,carrier_external_host=host)

    def test_desk_tls_snapshot_needs_exact_opt_in(self):
        source=self.snapshot("revision-desk",mode="wss-dtls")
        for filename in ("http-pbx.conf","rtp-ice.conf"):(source/filename).write_text("fixture")
        metadata={"revision":1,"sip_security":"wss-dtls","network":{"allow_desk_tls":True,"sip_port":8089}}
        (source/"revision.json").write_text(json.dumps(metadata))
        with self.assertRaises(ValueError):stage(self.generated,self.runtime,"wss-dtls")
        with self.assertRaises(ValueError):stage(self.generated,self.runtime,"tls-srtp",desk_tls=True)
        self.assertEqual(stage(self.generated,self.runtime,"wss-dtls",desk_tls=True),str(source))
        metadata["network"]["sip_port"]=5063
        (source/"revision.json").write_text(json.dumps(metadata))
        with self.assertRaises(ValueError):stage(self.generated,self.runtime,"wss-dtls",desk_tls=True)

    def test_symlinks_and_invalid_prompt_rejected(self):
        source=self.snapshot("revision-one",prompt=b"hello")
        next((source/"prompts").iterdir()).write_bytes(b"tampered")
        with self.assertRaises(ValueError):stage(self.generated,self.runtime)
        source=self.snapshot("revision-two")
        (source/"extensions.conf").unlink();(source/"extensions.conf").symlink_to(source/"pjsip.conf")
        with self.assertRaises(OSError):stage(self.generated,self.runtime)


class DeploymentStatusTests(unittest.TestCase):
    def test_exact_snapshot_id_network_and_freshness(self):
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
        from engine_status import deployment_status
        with TemporaryDirectory() as tmp:
            root=Path(tmp);generated=root/"generated";generated.mkdir()
            report=root/"status.txt";network={"sip_security":"udp"}
            metadata={"revision":2,"sip_security":"udp","network":network}
            path=generated/"revision-one";path.mkdir();(path/"revision.json").write_text(json.dumps(metadata))
            current=generated/"current"
            self.assertEqual(deployment_status(report,generated,2,network,now=100)["status"],"not-generated")
            current.symlink_to(path.name)
            self.assertEqual(deployment_status(report,generated,2,network,now=100)["status"],"engine-waiting")
            report.write_text("100\nSnapshot identity at startup: revision-one\nSnapshot metadata at startup: "+json.dumps(metadata)+"\nSystem uptime: 2 seconds")
            self.assertEqual(deployment_status(report,generated,2,network,now=110)["status"],"startup-matched")
            self.assertEqual(deployment_status(report,generated,3,network,now=110)["status"],"draft-pending")
            self.assertEqual(deployment_status(report,generated,2,network,now=200)["status"],"engine-stale")
            self.assertEqual(deployment_status(report,generated,2,{"sip_security":"tls-srtp"},now=110)["status"],"network-changed")
            other=generated/"revision-two";other.mkdir();(other/"revision.json").write_text(json.dumps(metadata))
            current.unlink();current.symlink_to(other.name)
            self.assertEqual(deployment_status(report,generated,2,network,now=110)["status"],"restart-required")
