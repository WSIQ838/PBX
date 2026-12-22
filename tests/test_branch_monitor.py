"""Owner-only configuration and non-activating scheduled branch observation."""
from pathlib import Path
import json
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"tools"))
import branch_monitor as monitor


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.root.chmod(0o700)
        self.path=self.root/"monitor.json"
        self.data={"format":1,"origin":"https://127.0.0.1:18445","ca_file":"/var/lib/pbx/ca.pem",
                   "credential_file":"/var/lib/pbx/health-token","project":"pbx-private",
                   "extensions":["101","102"],"lifecycle_root":"/var/lib/pbx/lifecycle",
                   "tls_dir":"/var/lib/pbx/tls"}
        self.write(self.data)
    def write(self,data):
        self.path.write_text(json.dumps(data));self.path.chmod(0o600)
    def test_exact_verified_observation_only(self):
        self.assertEqual(monitor.load_config(self.path),self.data)
        with patch.object(monitor,"publish",return_value=1) as publish:
            self.assertEqual(monitor.main(["--config",str(self.path)]),1)
            self.assertEqual(publish.call_args.args[0],["--origin",self.data["origin"],
                "--ca-file",self.data["ca_file"],"--credential-file",self.data["credential_file"],
                "--project",self.data["project"],"--lifecycle-root",self.data["lifecycle_root"],
                "--tls-dir",self.data["tls_dir"],"--extensions","101","102"])
            publish.return_value=3
            self.assertEqual(monitor.main(["--config",str(self.path)]),3)
    def test_strict_configuration_no_extra_commands_or_secrets(self):
        for change in ({"format":True},{"origin":"https://external.test:18445"},{"project":"bad;cmd"},
                       {"extensions":["101","101"]},{"extensions":["101",102]},
                       {"extensions":"101"},{"ca_file":"relative"},{"tls_dir":"/tmp/../tls"},
                       {"credential_file":"/tmp/token\nsecret"},{"command":"apply"},
                       {"credential":"secret"}):
            self.write({**self.data,**change})
            with self.assertRaises(ValueError):monitor.load_config(self.path)
        self.write(self.data);self.path.write_text('{"format":1,"format":1}')
        with self.assertRaises(ValueError):monitor.load_config(self.path)
    def test_owner_only_no_symlink(self):
        self.path.chmod(0o644)
        with self.assertRaises(ValueError):monitor.load_config(self.path)
        self.path.chmod(0o600);self.root.chmod(0o755)
        with self.assertRaises(ValueError):monitor.load_config(self.path)
        self.root.chmod(0o700);link=self.root/"link";link.symlink_to(self.path)
        with self.assertRaises(OSError):monitor.load_config(link)
    def test_refuses_invalid_configuration_without_publication(self):
        self.write({**self.data,"credential":"never-log-this"})
        with patch.object(monitor,"publish") as publish,patch("builtins.print") as output:
            self.assertEqual(monitor.main(["--config",str(self.path)]),3)
            publish.assert_not_called()
            self.assertEqual(json.loads(output.call_args.args[0]),{"published":False,"status":"monitor-configuration-refused"})
    def test_timer_no_activation_or_per_call_restart(self):
        service=(ROOT/"branch/systemd/pbx-branch-monitor.service").read_text()
        timer=(ROOT/"branch/systemd/pbx-branch-monitor.timer").read_text()
        self.assertIn("Type=oneshot",service);self.assertIn("SuccessExitStatus=1 2",service)
        self.assertIn("branch_monitor.py --config",service)
        self.assertNotIn("Restart=",service);self.assertNotIn("branch_apply.py",service)
        self.assertIn("OnUnitInactiveSec=60s",timer)


if __name__=="__main__":unittest.main()
