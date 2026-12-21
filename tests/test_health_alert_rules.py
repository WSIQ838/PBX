"""Source-level checks for the independently installed monitoring policy."""
import contextlib
import io
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from health_alert_rules import main, rules


class HealthAlertTests(unittest.TestCase):
    def test_exact_scope_and_suppression(self):
        doc = rules("pbx-prod", "windows", "collector.example.invalid:9182")
        rows = doc["groups"][0]["rules"]
        self.assertEqual(len(rows), 6)
        for row in rows:
            self.assertEqual(row["labels"]["project"], "pbx-prod")
            self.assertNotIn("=~", row["expr"])
            self.assertIn('job="windows",instance="collector.example.invalid:9182"', row["expr"])
            if row["alert"] != "PBXCollectorUnavailable":
                self.assertIn('project="pbx-prod"', row["expr"])
                self.assertIn("and on(job,instance)", row["expr"])
            if row["alert"] in {"PBXProbeDegraded", "PBXProbeUnavailable", "PBXProbeStatusInvalid"}:
                self.assertIn("time() - pbx_probe_timestamp_seconds", row["expr"])
                self.assertIn("<= 180", row["expr"])
        self.assertIn("or absent(up", rows[0]["expr"])
        self.assertIn("absent(pbx_probe_timestamp_seconds", rows[1]["expr"])
        self.assertIn("> 180", rows[2]["expr"])
        self.assertIn("> 30", rows[2]["expr"])

    def test_unsafe_input_denial(self):
        for args in (
            ("wrong project", "windows", "host:9182"), ("pbx", 'job"} or vector(1)', "host:9182"),
            ("pbx", "windows", ".*"), ("pbx", "windows", 'host\n:9182'),
            ("pbx", "windows", "x"*129), ("pbx", "windows", "host:9182", 59),
            ("pbx", "windows", "host:9182", True), ("pbx", "windows", "host:9182", 901),
        ):
            with self.assertRaises(ValueError):
                rules(*args)

    def test_cli_outputs_only_config_or_error(self):
        args = ["--project", "pbx", "--job", "windows", "--instance", "[2001:db8::1]:9182", "--stale-seconds", "240"]
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(main(args), 0)
        self.assertEqual(json.loads(output.getvalue()), rules("pbx", "windows", "[2001:db8::1]:9182", 240))
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(args + ["--stale-seconds", "1"]), 1)
        self.assertEqual(output.getvalue(), "")
