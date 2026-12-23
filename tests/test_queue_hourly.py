"""One shared event checkpoint, bounded queue-only hourly reporting and exports."""
import csv
from datetime import datetime,timezone,date
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/"backend"),str(ROOT/"asterisk")]
from queue_history import update
from queue_hourly_report import report,csv_export
from config import Configuration,Network
from main import create_app
from store import Store
from fastapi.testclient import TestClient

class HourlyTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.source=self.root/"queue_log"
        self.state=self.root/"state.json"
        self.daily=self.root/"queue-history.json"
        self.hourly=self.root/"queue-hourly.json"
        self.now=int(datetime(2026,12,22,12,59,50,tzinfo=timezone.utc).timestamp())
        self.policy={"201":["101"],"202":[]}

    def add(self,events):
        with self.source.open("a") as f:f.write(events)

    def step(self,now=None,policy=None):
        now=self.now if now is None else now
        policy=self.policy if policy is None else policy
        update(self.source,self.state,self.daily,policy,now)
        return report(self.hourly,policy,"201",now=now)

    def test_exact_event_hour_restart_and_privacy(self):
        self.add(f"{self.now}|OLD|q-201|NONE|ENTERQUEUE||OLD|1\n")
        self.assertEqual(self.step()["rows"],[])
        self.add(f"{self.now}|PRIVATE|q-201|NONE|ENTERQUEUE||PRIVATE|1\n"
                 f"{self.now+10}|PRIVATE|q-201|PJSIP/101|CONNECT|10|PRIVATE|500\n"
                 f"{self.now+11}|PRIVATE|q-202|NONE|ENTERQUEUE||PRIVATE|1\n")
        result=self.step(self.now+11)
        rows=result["rows"]
        self.assertEqual([r["hour"] for r in rows],["2026-12-22T12:00Z","2026-12-22T13:00Z"])
        self.assertEqual([(r["entered"],r["connected"]) for r in rows],[(1,0),(0,1)])
        self.assertEqual(rows[1]["connected_wait_average"],10)
        self.assertEqual(rows[1]["connected_threshold_samples"],1)
        self.assertEqual(self.step(self.now+11)["rows"],rows)
        self.assertNotIn("PRIVATE",self.state.read_text()+self.hourly.read_text())
        self.assertNotIn("agent",rows[1])
        self.assertEqual(self.step(self.now+11+7*86400)["rows"],[])

    def test_legacy_upgrade_does_not_replay_old_daily_log(self):
        self.source.touch()
        self.step()
        self.add(f"{self.now}|id|q-201|NONE|ENTERQUEUE||old|1\n")
        self.step()
        saved=json.loads(self.state.read_text())
        del saved["hourly"];del saved["hourly_since"]
        self.state.write_text(json.dumps(saved))
        self.assertEqual(self.step(self.now+1)["rows"],[])
        self.add(f"{self.now+2}|id|q-201|NONE|ABANDON|1|1|12\n")
        r=self.step(self.now+2)
        self.assertEqual(r["rows"][0]["entered"],0)
        self.assertEqual(r["rows"][0]["abandoned_wait_average"],12)
        self.assertEqual(r["observed_since"],self.now+1)
        self.source.rename(self.root/"old-log")
        self.add(f"{self.now+3}|id|q-201|NONE|ABANDON|1|1|12\n")
        self.assertEqual(self.step(self.now+3)["gaps"],1)
        self.assertEqual(self.step(self.now+3)["rows"][0]["abandoned"],1)
        self.assertEqual(self.step(self.now+3,{"202":[]})["status"],"disabled")
        self.assertEqual(json.loads(self.state.read_text())["hourly"],{})

    def test_validation_stale_and_export(self):
        self.source.touch();self.step()
        self.add(f"{self.now}|id|q-201|NONE|ABANDON|1|1|45\n")
        result=self.step()
        self.assertEqual(result["rows"][0]["abandoned_over_30"],1)
        rows=list(csv.DictReader(io.StringIO(csv_export(result))))
        self.assertEqual(rows[0]["report_status"],"ready")
        self.assertEqual(rows[0]["first_hourly_observation_utc"],"2026-12-22T12:59:50+00:00")
        self.assertEqual(report(self.hourly,self.policy,"201",now=self.now+61)["status"],"stale")
        self.assertEqual(report(self.hourly,self.policy,"201",day_from=date(2027,1,1),now=self.now)["rows"],[])
        self.assertEqual(report(self.hourly,{},"201",now=self.now)["status"],"disabled")
        bad=json.loads(self.hourly.read_text());bad["rows"].append(bad["rows"][0])
        self.hourly.write_text(json.dumps(bad))
        self.assertEqual(report(self.hourly,self.policy,"201",now=self.now)["status"],"unavailable")

    def test_authorized_api_and_audited_export(self):
        # Use today's real timestamp for HTTP-level freshness independent of fixture date.
        import time
        self.now=int(time.time())
        self.source.touch();self.step()
        self.add(f"{self.now}|private|q-201|NONE|ENTERQUEUE||private|1\n")
        self.step()
        store=Store(self.root/"state",self.root/"generated")
        cfg=Configuration.model_validate({"extensions":[{"number":"101","name":"Agent","password":"x"*24}],
            "queues":[{"number":"201","name":"Support","members":["101"],"historical_statistics":True}]})
        store.save(0,cfg)
        token="synthetic-"+("a"*32);auth={"Authorization":"Bearer "+token}
        with TestClient(create_app(store,token,Network(),telemetry_path=self.root/"status.txt")) as c:
            self.assertEqual(c.get("/api/queue-hourly?queue=201").status_code,401)
            self.assertEqual(c.get("/api/queue-hourly",headers=auth).status_code,422)
            self.assertEqual(c.get("/api/queue-hourly?queue=abc",headers=auth).status_code,422)
            r=c.get("/api/queue-hourly?queue=201",headers=auth)
            self.assertEqual(r.status_code,200,r.text)
            self.assertEqual(r.json()["rows"][0]["entered"],1)
            self.assertEqual(r.headers["cache-control"],"no-store")
            self.assertNotIn("private",r.text)
            self.assertEqual(c.get("/api/queue-hourly/export?queue=202",headers=auth).status_code,409)
            self.assertEqual(c.get("/api/queue-hourly/export?queue=201",headers=auth).status_code,200)
            with store.connect() as conn:
                self.assertIsNotNone(conn.execute("SELECT 1 FROM audit WHERE action='queue-hourly-export' AND subject='201'").fetchone())
            cfg.queues[0].historical_statistics=False;store.save(1,cfg)
            self.assertEqual(c.get("/api/queue-hourly?queue=201",headers=auth).json()["status"],"disabled")
            self.assertEqual(c.get("/api/queue-hourly/export?queue=201",headers=auth).status_code,409)

if __name__=="__main__":unittest.main()
