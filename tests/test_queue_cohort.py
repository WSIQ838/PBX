"""Matched queue sessions, bounded coverage, anonymous export, and current policy."""
from datetime import datetime,timezone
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
from queue_cohort import cohort,LIMIT
from queue_cohort_report import report,csv_export
from queue_history import update
from config import Configuration,Network
from main import create_app
from store import Store
from fastapi.testclient import TestClient

class CohortTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.log=self.root/"queue_log";self.log.touch()
        self.state=self.root/"history.json";self.daily=self.root/"queue-history.json"
        self.snapshot=self.root/"queue-cohort.json"
        self.now=int(time.time());self.policy={"211":["101"],"212":[]}
    def event(self,offset,ident,event,queue="211"):
        with self.log.open("a") as f:
            f.write(f"{self.now+offset}|{ident}|q-{queue}|PJSIP/101|{event}|private-caller-data|private-did\n")
    def step(self,offset=100,policy=None):
        p=self.policy if policy is None else policy
        update(self.log,self.state,self.daily,p,self.now+offset)
        return report(self.snapshot,set(p),"211",self.now+offset)

    def test_exact_final_outcomes_and_denominator(self):
        self.step(0)
        self.event(1,"private-first","ENTERQUEUE")
        self.event(2,"private-second","ENTERQUEUE")
        self.event(3,"private-third","ENTERQUEUE")
        self.event(4,"private-fourth","ENTERQUEUE")
        self.event(5,"private-orphan","CONNECT")
        self.event(6,"private-duplicate","ENTERQUEUE")
        self.event(7,"private-duplicate","ENTERQUEUE")
        self.event(8,"private-duplicate","CONNECT")
        self.event(9,"private-conflict","ENTERQUEUE")
        self.event(10,"private-conflict","CONNECT")
        self.event(11,"private-conflict","ABANDON")
        self.event(12,"private-missing","ENTERQUEUE")
        self.event(13,"private-missing","COMPLETECALLER")
        self.event(14,"NONE","ENTERQUEUE")
        self.event(15,"private-first","CONNECT","212")
        self.event(31,"private-first","CONNECT")
        self.event(32,"private-first","COMPLETECALLER")
        self.event(35,"private-third","ABANDON")
        self.event(40,"private-fourth","EXITWITHTIMEOUT")
        self.event(63,"private-second","CONNECT")
        self.event(64,"private-pending","ENTERQUEUE")
        r=self.step();row=r["rows"][0]
        self.assertEqual((row["matched"],row["answered"],row["abandoned"],row["timed_out"]),(4,2,1,1))
        self.assertEqual((row["within_30"],row["within_60"],row["service_30_percent"],row["service_60_percent"]),(1,1,25,25))
        self.assertEqual((row["unresolved"],row["ambiguous"],row["orphan"],row["invalid_events"]),(1,3,1,1))
        self.assertEqual(self.step()["rows"],r["rows"])
        self.assertNotIn("private-",self.snapshot.read_text()+self.state.read_text())
        self.assertNotIn("PJSIP/",self.snapshot.read_text()+self.state.read_text())
        self.assertEqual(list(csv.DictReader(io.StringIO(csv_export(r))))[0]["matched"],"4")

    def test_no_backfill_rotation_policy_and_stale(self):
        self.event(-2,"previous","ENTERQUEUE")
        self.step(0)
        self.event(0,"boundary","ENTERQUEUE")
        self.event(1,"previous","CONNECT")
        self.event(2,"boundary","CONNECT")
        self.event(3,"new","ENTERQUEUE")
        self.event(4,"new","CONNECT")
        row=self.step(4)["rows"][0]
        self.assertEqual((row["matched"],row["orphan"]),(1,2))
        self.assertEqual(report(self.snapshot,set(self.policy),"211",self.now+65)["status"],"stale")
        self.log.rename(self.root/"old-log");self.event(5,"new","CONNECT")
        r=self.step(5)
        self.assertEqual(r["rows"],[]);self.assertEqual(r["gaps"],1)
        self.event(6,"new","ENTERQUEUE");self.event(7,"new","EXITWITHKEY")
        self.assertEqual(self.step(7)["rows"][0]["key_exit"],1)
        self.assertEqual(self.step(8,{"212":[]})["status"],"disabled")
        self.assertEqual(self.step(9)["rows"],[])

    def test_truncated_and_invalid_snapshot(self):
        self.step(0)
        self.log.write_bytes(b"x"*(LIMIT+5)+b"\n")
        self.event(2,"caller","ENTERQUEUE")
        with self.log.open("ab") as f:f.write(b"incomplete")
        r=cohort(self.log,self.policy,self.now+3,self.now,0)
        self.assertTrue(r["truncated"]);self.assertEqual(r["rows"][0]["unresolved"],1)
        self.snapshot.write_text(json.dumps(r))
        self.assertIsNone(report(self.snapshot,set(self.policy),"211",self.now+3)["rows"][0]["service_30_percent"])
        r["rows"][0]["within_30"]=1
        self.snapshot.write_text(json.dumps(r))
        self.assertEqual(report(self.snapshot,set(self.policy),"211",self.now+3)["status"],"unavailable")

    def test_api_monitor_only_export_and_current_draft(self):
        self.now=int(time.time())-10;self.step(0)
        self.event(1,"caller","ENTERQUEUE");self.event(3,"caller","ABANDON");self.step(4)
        store=Store(self.root/"db",self.root/"generated")
        cfg=Configuration.model_validate({"extensions":[{"number":"101","name":"Agent","password":"x"*24}],
            "queues":[{"number":"211","name":"Support","members":["101"],"historical_statistics":True}]})
        store.save(0,cfg);token="synthetic-"+("a"*32);auth={"Authorization":"Bearer "+token}
        with TestClient(create_app(store,token,Network(),telemetry_path=self.root/"status.txt")) as c:
            self.assertEqual(c.get("/api/queue-cohort").status_code,401)
            self.assertEqual(c.get("/api/queue-cohort?queue=bad",headers=auth).status_code,422)
            r=c.get("/api/queue-cohort",headers=auth);self.assertEqual(r.status_code,200,r.text)
            self.assertEqual(r.headers["cache-control"],"no-store")
            self.assertEqual(r.json()["rows"][0]["service_30_percent"],0)
            self.assertNotIn("caller",r.text)
            self.assertEqual(c.get("/api/queue-cohort/export?queue=212",headers=auth).status_code,409)
            self.assertEqual(c.get("/api/queue-cohort/export?queue=211",headers=auth).status_code,200)
            with store.connect() as conn:
                self.assertIsNotNone(conn.execute("SELECT 1 FROM audit WHERE action='queue-cohort-export' AND subject='211'").fetchone())
            cfg.queues[0].historical_statistics=False;store.save(1,cfg)
            self.assertEqual(c.get("/api/queue-cohort",headers=auth).json()["status"],"disabled")
            self.assertEqual(c.get("/api/queue-cohort/export",headers=auth).status_code,409)

if __name__=="__main__":unittest.main()
