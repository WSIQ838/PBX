"""Private branch gateway rendering, exact scope and secret isolation."""
import copy
import sys
import tempfile
import unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"tools"))
from build_branch_gateway import render,write

def cfg():
    return {"core_ip":"10.77.89.1","vpn_ip":"10.77.90.1","lan_ip":"10.77.91.1","lan_cidr":"10.77.91.0/24",
            "phones":[{"number":"101","desk_password":"a"*48,"core_password":"b"*48,"allowed_targets":["102","103"]},
                      {"number":"102","desk_password":"c"*48,"core_password":"d"*48,"allowed_targets":["101"]}]}

class BranchTests(unittest.TestCase):
    def test_exact_branch_scope(self):
        files=render(cfg());sip,dial=files["pjsip.conf"],files["extensions.conf"]
        for line in ("bind=10.77.91.1:5061","bind=10.77.90.1:5061","permit=10.77.91.0/24","permit=10.77.89.1/32",
                     "media_encryption=sdes","media_encryption_optimistic=no","line=yes","endpoint=core-101",
                     "verify_server=yes","from_user=101","ca_list_file=/run/pbx-branch/core-ca.pem"):
            self.assertIn(line,sip)
        self.assertEqual(sip.count("allow_transfer=no"),4)
        self.assertNotIn("allow_transfer=yes",sip)
        self.assertNotIn("0.0.0.0:5061",sip)
        self.assertIn("exten => 102,1,Dial(PJSIP/102@core-101,30,i)",dial)
        self.assertIn("exten => 101,1,Dial(PJSIP/101@core-102,30,i)",dial)
        core=dial.split("[from-core-101]\n",1)[1].split("[desk-102]",1)[0]
        self.assertIn("Dial(PJSIP/101,25,i)",core)
        self.assertNotIn("Dial(PJSIP/102",core)
        self.assertNotIn("exten => _",dial)
        self.assertNotIn("include",dial)
        for secret in ("a"*48,"b"*48,"c"*48,"d"*48):self.assertNotIn(secret,dial)

    def test_reject_unsafe_or_ambiguous_mapping(self):
        for mutate in (
            lambda d:d.update(core_ip="8.8.8.8"),
            lambda d:d.update(vpn_ip=d["lan_ip"]),
            lambda d:d.update(lan_cidr="10.0.0.0/8"),
            lambda d:d.update(core_ip="10.77.91.100"),
            lambda d:d["phones"][0].update(allowed_targets=["911"]),
            lambda d:d["phones"][0].update(allowed_targets=["*43"]),
            lambda d:d["phones"][0].update(allowed_targets=["102","102"]),
            lambda d:d["phones"][0].update(allowed_targets=["+12025550101"]),
            lambda d:d["phones"][0].update(allowed_targets=["101"]),
            lambda d:d["phones"][0].update(desk_password=d["phones"][0]["core_password"]),
            lambda d:d["phones"][1].update(core_password=d["phones"][0]["desk_password"]),
            lambda d:d["phones"][0].update(desk_password="bad\nallow_transfer=yes"),
            lambda d:d["phones"].append(copy.deepcopy(d["phones"][0])),
        ):
            d=cfg();mutate(d)
            with self.assertRaises(ValueError):render(d)

    def test_secure_exclusive_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)/"new"
            self.assertEqual(write(cfg(),out),2)
            self.assertEqual(set(p.name for p in out.iterdir()),{"pjsip.conf","extensions.conf"})
            orig=(out/"pjsip.conf").read_bytes()
            with self.assertRaises(FileExistsError):write(cfg(),out)
            self.assertEqual((out/"pjsip.conf").read_bytes(),orig)
            if sys.platform!="win32":self.assertEqual((out/"pjsip.conf").stat().st_mode&0o777,0o600)

    def test_runtime_build_context_includes_every_copy_source(self):
        branch=ROOT/"branch"
        allowed={line[1:] for line in (branch/".dockerignore").read_text().splitlines() if line.startswith("!")}
        for line in (branch/"Dockerfile").read_text().splitlines():
            if line.startswith("COPY "):
                for name in line.split()[1:-1]:
                    self.assertIn(name,allowed)
                    self.assertTrue((branch/name).is_file())
        self.assertIn("entrypoint.sh",allowed)
        self.assertNotIn("systemd",allowed)

    def test_separate_runtime_no_central_state_or_public_management(self):
        compose=(ROOT/"compose.branch-gateway.yaml").read_text()
        self.assertIn("network_mode: host",compose)
        self.assertNotIn("ports:",compose)
        self.assertNotIn("state:/",compose)
        self.assertNotIn("docker.sock",compose)
        for file in ("http.conf","ari.conf","manager.conf"):
            self.assertIn("enabled=no",(ROOT/"branch"/file).read_text())

if __name__=="__main__":unittest.main()
