"""Aggregate native event shape, coverage, privacy, and current agent policy."""
from pathlib import Path
import csv
import io
import json
import sys
import tempfile
import time
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/"backend"),str(ROOT/"asterisk")]
from queue_staffing import staffing
from queue_staffing_report import report,csv_export
from queue_history import update
from config import Configuration,Network
from store import Store
from main import create_app
from fastapi.testclient import TestClient

class StaffingTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.source=self.root/"queue_log";self.source.touch()
        self.state=self.root/"state.json";self.daily=self.root/"queue-history.json";self.snapshot=self.root/"queue-staffing.json"
        self.now=int(time.time())-120
        self.policy={"201":["101"],"202":[]}
    def event(self,offset,name,q="201",agent="101"):
        with self.source.open("a") as f:f.write(f"{self.now+offset}|NONE|q-{q}|PJSIP/{agent}|{name}|PRIVATE_REASON\n")
    def step(self,offset,policy=None):
        policy=self.policy if policy is None else policy
        update(self.source,self.state,self.daily,policy,self.now+offset)
        return report(self.snapshot,policy,"201",now=self.now+offset)

    def test_pairing_incomplete_duplicate_membership_and_scope(self):
        self.step(0)
        self.event(1,"ADDMEMBER")
        self.event(2,"PAUSE")
        self.event(10,"UNPAUSE")
        self.event(11,"PAUSE")
        self.event(12,"PAUSE")
        self.event(13,"UNPAUSE")
        self.event(14,"UNPAUSE")
        self.event(15,"PAUSE")
        self.event(16,"REMOVEMEMBER")
        self.event(17,"ADDMEMBER")
        self.event(18,"PAUSE")
        self.event(20,"PAUSE",agent="999")
        self.event(21,"PAUSE",q="202")
        r=self.step(25);row=r["rows"][0]
        self.assertEqual((row["pause_events"],row["resume_events"],row["login_events"],row["logout_events"]),(5,3,2,1))
        self.assertEqual((row["matched_pauses"],row["matched_pause_seconds"],row["mean_matched_pause_seconds"]),(1,8,8))
        self.assertEqual((row["ambiguous"],row["unmatched_resumes"],row["closed_by_membership"],row["open_observed_pause"]),(1,2,1,1))
        self.assertEqual(len(r["rows"]),1)
        self.assertNotIn("PRIVATE_REASON",self.snapshot.read_text()+self.state.read_text())
        self.assertNotIn("999",self.snapshot.read_text())
        self.assertEqual(self.step(25)["rows"],r["rows"])
        self.assertEqual(list(csv.DictReader(io.StringIO(csv_export(r))))[0]["matched_pause_seconds"],"8")

    def test_boundary_and_rotation_never_infer_prior_pause(self):
        self.event(-1,"PAUSE")
        self.step(0);self.event(0,"PAUSE");self.event(1,"UNPAUSE")
        r=self.step(2);self.assertEqual(r["rows"][0]["unmatched_resumes"],1)
        self.event(3,"PAUSE");self.step(3)
        self.source.rename(self.root/"old");self.event(4,"UNPAUSE")
        r=self.step(4);self.assertEqual(r["rows"],[]);self.assertEqual(r["gaps"],1)
        self.event(5,"UNPAUSE");r=self.step(5)
        self.assertEqual(r["rows"][0]["matched_pauses"],0)
        self.assertEqual(r["rows"][0]["unmatched_resumes"],1)
        self.assertEqual(self.step(6,{"201":[]})["status"],"disabled")

    def test_snapshot_invalid_stale_and_time_reversal(self):
        self.step(0);self.event(10,"PAUSE");self.event(9,"UNPAUSE")
        r=self.step(11);row=r["rows"][0]
        self.assertEqual(row["matched_pauses"],0);self.assertEqual(row["ambiguous"],1)
        self.assertIsNone(row["mean_matched_pause_seconds"])
        self.assertEqual(report(self.snapshot,self.policy,"201",now=self.now+72)["status"],"stale")
        data=json.loads(self.snapshot.read_text());data["rows"][0]["matched_pause_seconds"]=86401
        self.snapshot.write_text(json.dumps(data))
        self.assertEqual(report(self.snapshot,self.policy,"201",now=self.now+11)["status"],"unavailable")

    def test_api_permission_current_policy_and_export(self):
        self.step(0);self.event(1,"PAUSE");self.event(4,"UNPAUSE")
        self.now=int(time.time())-10
        # Separate deterministic fresh capture for API freshness.
        self.source.unlink();self.source.touch();self.state.unlink();self.step(0)
        self.event(1,"PAUSE");self.event(4,"UNPAUSE");self.step(5)
        store=Store(self.root/"db",self.root/"generated")
        cfg=Configuration.model_validate({"extensions":[{"number":"101","name":"Agent","password":"x"*24}],
            "queues":[{"number":"201","name":"Support","members":["101"],"agent_statistics":True,"historical_statistics":True}]})
        store.save(0,cfg);token="synthetic-"+("a"*32);auth={"Authorization":"Bearer "+token}
        with TestClient(create_app(store,token,Network(),telemetry_path=self.root/"status.txt")) as c:
            self.assertEqual(c.get("/api/queue-staffing").status_code,401)
            self.assertEqual(c.get("/api/queue-staffing?queue=bad",headers=auth).status_code,422)
            r=c.get("/api/queue-staffing?queue=201",headers=auth)
            self.assertEqual(r.status_code,200,r.text);self.assertEqual(r.headers["cache-control"],"no-store")
            self.assertEqual(r.json()["rows"][0]["matched_pause_seconds"],3)
            self.assertEqual(c.get("/api/queue-staffing/export?queue=202",headers=auth).status_code,409)
            self.assertEqual(c.get("/api/queue-staffing/export?queue=201",headers=auth).status_code,200)
            with store.connect() as conn:
                self.assertIsNotNone(conn.execute("SELECT 1 FROM audit WHERE action='queue-staffing-export' AND subject='201'").fetchone())
            cfg.queues[0].agent_statistics=False;store.save(1,cfg)
            self.assertEqual(c.get("/api/queue-staffing",headers=auth).json()["status"],"disabled")

if __name__=="__main__":unittest.main()
