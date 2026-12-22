"""Strict aggregate gateway observation; no raw URI or credential output."""
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import branch_health as health

REG = """
 <Registration/ServerURI..............................>  <Auth....................>  <Status.......>
==========================================================================================
 core-reg-101/sips:10.77.89.1:5061                       core-auth-101               Registered        (exp. 54s)
 core-reg-102/sips:10.77.89.1:5061                       core-auth-102               Registered        (exp. 59s)

Objects found: 2
"""
CONTACT = """
 Contact:  <Aor/ContactUri..............................> <Hash....> <Status> <RTT(ms)..>
==========================================================================================
 Contact:  core-101/sips:10.77.89.1:5061                 9876543210 NonQual nan
 Contact:  core-102/sips:10.77.89.1:5061                 876543210a NonQual nan
 Contact:  101/sips:101@10.77.91.2:55551;transport=TLS    76543210ab NonQual nan
 Contact:  102/sips:102@10.77.91.2:55552;transport=TLS    6543210abc NonQual nan

Objects found: 4
"""
COUNTS = "4 active channels\n2 active calls\n8 calls processed\n"

class HealthTests(unittest.TestCase):
    def run_probe(self, reg=REG, contact=CONTACT, counts=COUNTS):
        out = dict(zip(("pjsip show registrations", "pjsip show contacts", "core show channels count"),
                       (reg, contact, counts)))
        return health.probe("pbx-branch", ["101", "102"], lambda p, c: out[c])

    def test_healthy_only_aggregate(self):
        report, code = self.run_probe()
        self.assertEqual(code, 0)
        self.assertEqual(report["status"], "healthy")
        self.assertEqual((report["expected_phones"], report["upstream_registered"], report["desk_contacts"],
                          report["active_channels"], report["active_calls"]), (2, 2, 2, 4, 2))
        for forbidden in ("101", "102", "10.77.", "sips:", "core-auth"):
            self.assertNotIn(forbidden, json.dumps({k:v for k,v in report.items() if k!="timestamp_utc"}))

    def test_rejected_and_absent_desk(self):
        reg = REG.replace("Registered", "Rejected")
        contact = "\n".join(line for line in CONTACT.splitlines() if "Contact:  102/" not in line).replace("found: 4", "found: 3")
        report, code = self.run_probe(reg, contact)
        self.assertEqual(code, 1)
        self.assertEqual(report["status"], "degraded")
        self.assertEqual(report["upstream_registered"], 0)
        self.assertEqual(report["desk_contacts"], 1)
        self.assertEqual(len(report["issues"]), 2)

    def test_expired_registration_status_is_degraded_not_unparseable(self):
        # Observed natively during the post-recreation registration race.
        for status in ("Unregistered", "Registered", "Rejected", "Stopped"):
            with self.subTest(status=status):
                reg=REG.replace("Registered        (exp. 59s)",f"{status}        (exp. 2s ago)")
                report,code=self.run_probe(reg)
                self.assertEqual(code,1)
                self.assertEqual(report["upstream_registered"],1)
                self.assertEqual(report["status"],"degraded")
        report,code=self.run_probe(REG.replace("59s","59s ago extra"))
        self.assertEqual(code,2)
        self.assertIsNone(report["upstream_registered"])

    def test_incomplete_and_unexpected_fail_closed(self):
        for reg in (REG.replace("found: 2","found: 3"), REG.replace("core-auth-101","core-auth-102"),
                    REG.replace("core-reg-102","core-reg-103"), REG.replace("Registered","Unknown"),
                    "No objects found.", REG+"private raw data", REG.replace("core-reg-102","core-reg-101")):
            with self.subTest(reg=reg):
                report, code = self.run_probe(reg)
                self.assertEqual(code, 2)
                self.assertIsNone(report["upstream_registered"])
                self.assertNotIn("private raw data", json.dumps(report))
        for contact in (CONTACT.replace("core-102/", "core-103/"), CONTACT.replace("101/sips:101@", "102/sips:101@"),
                        CONTACT.replace("found: 4", "found: 3"), CONTACT.replace("Contact:  core-102/", "Contact:  103/")):
            report, code = self.run_probe(contact=contact)
            self.assertEqual(code, 2)
            self.assertIsNone(report["desk_contacts"])

    def test_command_failure_and_invalid_scope(self):
        def fail(*args):
            raise subprocess.TimeoutExpired("private raw command", 10)
        report, code = health.probe("pbx-branch", ["101"], fail)
        self.assertEqual(code, 2)
        self.assertEqual(len(report["issues"]), 3)
        self.assertNotIn("private raw", json.dumps(report))
        for values in (["101","101"], ["911"], [], ["*123"]):
            with self.assertRaises(ValueError):
                health.probe("pbx-branch", values, fail)
        with self.assertRaises(ValueError):
            health.probe("--unsafe", ["101"], fail)
        report, code = self.run_probe(counts="0 active channels\n1 active call\n8 calls processed")
        self.assertEqual(code, 2)
        self.assertIsNone(report["active_channels"])

    @patch.object(health.subprocess, "run")
    def test_fixed_read_only_cli(self, run):
        run.return_value.stdout = b"output"
        self.assertEqual(health.cli("pbx-branch", "pjsip show registrations"), "output")
        args = run.call_args.args[0]
        self.assertEqual(args[-6:], ["exec","-T","gateway","asterisk","-rx","pjsip show registrations"])
        self.assertTrue(args[args.index("-f")+1].endswith("/compose.branch-gateway.yaml"))
        self.assertEqual(run.call_args.kwargs["timeout"], 10)
        with self.assertRaises(ValueError):
            health.cli("pbx-branch", "core restart now")

if __name__ == "__main__":
    unittest.main()
