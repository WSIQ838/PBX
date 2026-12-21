"""Sanitized local metrics adapter, fail-closed stale and malformed inputs."""
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from health_metrics import render,publish

NOW=1800000000
def probe():
    return {"timestamp_utc":datetime.fromtimestamp(NOW,timezone.utc).isoformat(),
            "project":"pbx-lab","status":"healthy",
            "services":[{"service":name,"state":"running","health":"healthy","ready":True} for name in ("admin","asterisk")],
            "deployment":{"status":"startup-matched","draft_revision":3,"generated_revision":3,"engine_revision":3},
            "counts":{"active_calls":1,"active_channels":2},"issues":[]}
def raw(obj):return json.dumps(obj).encode()

class HealthMetricsTests(unittest.TestCase):
    def test_exact_project_and_exit_status_guards(self):
        self.assertEqual(render(raw(probe()),NOW,expected_project="pbx-lab",expected_status="healthy"),render(raw(probe()),NOW))
        for kwargs in ({"expected_project":"pbx-other"},{"expected_status":"degraded"},{"expected_status":"unavailable"}):
            with self.assertRaises(ValueError):render(raw(probe()),NOW,**kwargs)

    def test_healthy_and_atomic_publication(self):
        text=render(raw(probe()),NOW)
        self.assertIn('pbx_probe_status{project="pbx-lab",status="healthy"} 1',text)
        self.assertIn('pbx_active_calls{project="pbx-lab"} 1',text)
        with tempfile.TemporaryDirectory() as t:
            path=Path(t)/"pbx.prom";publish(path,text)
            self.assertEqual(path.read_text(),text)
            publish(path,text+"# refreshed\n")
            self.assertTrue(path.read_text().endswith("# refreshed\n"))
            self.assertEqual(list(Path(t).iterdir()),[path])
            with self.assertRaises(ValueError):publish(Path(t)/"no.txt",text)
    def test_unavailable_and_no_sensitive_issue_text(self):
        obj=probe();obj.update(status="unavailable",services=[],deployment=None,counts=None,issues=["private debug: do not emit"])
        text=render(raw(obj),NOW)
        self.assertIn('pbx_probe_status{project="pbx-lab",status="unavailable"} 1',text)
        self.assertIn('pbx_call_counts_known{project="pbx-lab"} 0',text)
        self.assertNotIn("private debug",text)
        self.assertNotIn("pbx_active_calls",text)
    def test_invalid_probe_rejected(self):
        for mutation in ("project","future","stale","missing","count","service","extra","status"):
            obj=probe()
            if mutation=="project":obj["project"]='bad"label'
            elif mutation=="future":obj["timestamp_utc"]=datetime.fromtimestamp(NOW+60,timezone.utc).isoformat()
            elif mutation=="stale":obj["timestamp_utc"]=datetime.fromtimestamp(NOW-301,timezone.utc).isoformat()
            elif mutation=="missing":obj["services"].pop()
            elif mutation=="count":obj["counts"]["active_calls"]=True
            elif mutation=="service":obj["services"][0]["ready"]=False
            elif mutation=="extra":obj["token"]="not permitted"
            elif mutation=="status":obj["status"]="degraded"
            with self.subTest(mutation=mutation),self.assertRaises(ValueError):render(raw(obj),NOW)
if __name__=="__main__":unittest.main()
