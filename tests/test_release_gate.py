"""Synthetic signed manifests never authorize a real release."""
import hashlib,json,os,sys,tempfile,unittest
from pathlib import Path
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.exceptions import InvalidSignature
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from release_gate import ARTIFACTS,GATES,CHECKS,Refused,verify,template

COMMIT="a"*40
class GateTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.key=Ed25519PrivateKey.generate()
        pub=self.key.public_key().public_bytes_raw()
        self.pin=self.file("reviewer.pub",pub)["sha256"]
        self.checks={"commit":COMMIT,"checks":[dict(name=n,head_sha=COMMIT,run_id=i+1,status="completed",conclusion="success")
                                                for i,n in enumerate(sorted(CHECKS))]}
        self.manifest=dict(schema=1,repository="WSIQ838/PBX",version="1.0.0",commit=COMMIT,
            artifacts={n:self.file(n,b"synthetic "+n.encode()) for n in ARTIFACTS},
            acceptance={n:dict(status="passed",**self.file(n+".evidence.json",b'{"synthetic":true}')) for n in GATES},
            workflows=self.file("workflows.json",json.dumps(self.checks).encode()))
        self.sign()
    def file(self,name,data):
        path=self.root/name;path.write_bytes(data);path.chmod(0o600)
        return dict(sha256=hashlib.sha256(data).hexdigest(),bytes=len(data))
    def sign(self):
        raw=json.dumps(self.manifest,sort_keys=True).encode()
        self.file("release.json",raw);self.file("release.sig",self.key.sign(raw))
    def test_required_workflows_match_checked_in_workflow_names(self):
        root=Path(__file__).resolve().parents[1]/".github"/"workflows"
        paths=sorted(root.glob("*.yml"))+sorted(root.glob("*.yaml"))
        names=[]
        for path in paths:
            named=[line.removeprefix("name: ") for line in path.read_text().splitlines() if line.startswith("name: ")]
            self.assertEqual(len(named),1,path.name)
            names.extend(named)
        self.assertEqual(len(names),len(set(names)))
        self.assertEqual(set(names),CHECKS)
    def test_missing_mixed_native_workflow_refused_even_if_signed(self):
        self.checks["checks"]=[item for item in self.checks["checks"] if item["name"]!="PBX mixed WebRTC and secure carrier lab"]
        self.manifest["workflows"]=self.file("workflows.json",json.dumps(self.checks).encode());self.sign()
        with self.assertRaises(Refused):verify(self.root,COMMIT,self.pin)
    def test_template_never_approves(self):
        self.assertTrue(all(x["status"]=="pending" for x in template(COMMIT)["acceptance"].values()))
        self.manifest=template(COMMIT);self.sign()
        with self.assertRaises(Refused):verify(self.root,COMMIT,self.pin)
    def test_complete_signed_evidence_only(self):
        result=verify(self.root,COMMIT,self.pin)
        self.assertFalse(result["published"]);self.assertFalse(result["live_verification_performed"])
        self.assertEqual(result["workflow_count"],len(CHECKS))
    def test_missing_live_validation_refuses_even_signed_manifest(self):
        del self.manifest["acceptance"]["voxtelesys-interoperability"];self.sign()
        with self.assertRaises(Refused):verify(self.root,COMMIT,self.pin)
    def test_pending_failed_duplicate_or_wrong_ci_head(self):
        initial=dict(self.checks["checks"][0])
        for change in (dict(status="queued",conclusion=None),dict(conclusion="failure"),dict(head_sha="b"*40),
                       dict(run_id=self.checks["checks"][1]["run_id"])):
            self.checks["checks"][0]={**initial,**change}
            self.manifest["workflows"]=self.file("workflows.json",json.dumps(self.checks).encode());self.sign()
            with self.assertRaises(Refused):verify(self.root,COMMIT,self.pin)
    def test_tampered_artifact_key_signature_commit_and_links(self):
        with self.assertRaises(Refused):verify(self.root,COMMIT,"0"*64)
        with self.assertRaises(Refused):verify(self.root,"b"*40,self.pin)
        self.file("release.sig",b"x"*64)
        with self.assertRaises(InvalidSignature):verify(self.root,COMMIT,self.pin)
        self.sign()
        name=next(iter(ARTIFACTS));self.file(name,b"changed")
        with self.assertRaises(Refused):verify(self.root,COMMIT,self.pin)
        (self.root/name).unlink();(self.root/name).symlink_to(self.root/"release.json")
        with self.assertRaises(OSError):verify(self.root,COMMIT,self.pin)
    def test_permissions_and_duplicate_manifest_key(self):
        (self.root/"reviewer.pub").chmod(0o644)
        with self.assertRaises(Refused):verify(self.root,COMMIT,self.pin)
        (self.root/"reviewer.pub").chmod(0o600)
        raw=b'{"schema":1,'+json.dumps(self.manifest).encode()[1:]
        self.file("release.json",raw);self.file("release.sig",self.key.sign(raw))
        with self.assertRaises(Refused):verify(self.root,COMMIT,self.pin)

if __name__=="__main__":unittest.main()
