"""The daily archive persists only opt-in aggregate buckets and exact read checkpoints."""
import csv
import io
import json
import sys
import tempfile
import time
import unittest
from datetime import date,datetime,timezone,timedelta
from pathlib import Path

root=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(root/"backend"),str(root/"asterisk")]
from queue_history import update
from queue_history_report import report,csv_export,period_csv_export
from queue_report import COUNT_FIELDS,THRESHOLD_FIELDS
from config import Configuration, Network
from main import create_app
from store import Store
from fastapi.testclient import TestClient

class QueueHistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.source=self.root/"queue_log";self.state=self.root/"state.json";self.output=self.root/"queue-history.json"
        self.now=int(time.time())
        self.policy={"201":["101"],"202":[]}

    def add(self,text):
        with self.source.open("a") as f:f.write(text)

    def step(self,policy=None,now=None):
        policy=self.policy if policy is None else policy
        now=self.now if now is None else now
        update(self.source,self.state,self.output,policy,now)
        return report(self.output,policy,now=now)

    def test_opt_in_checkpoint_partial_lines_and_no_caller_data(self):
        self.add(f"{self.now}|PREVIOUS-SECRET|q-201|NONE|ENTERQUEUE||old-name|1\n")
        self.assertEqual(self.step()["rows"],[])
        self.add(f"{self.now}|SECRET-CALL-ID|q-201|NONE|ENTERQUEUE||caller-SECRET|1\n"
                 f"{self.now}|SECRET-CALL-ID|q-201|PJSIP/101|CONNECT|10|SECRET-BRIDGE|500\n"
                 f"{self.now}|SECRET-ID|q-201|PJSIP/102|RINGNOANSWER|2000\n"
                 f"{self.now}|SECRET-ID|q-202|PJSIP/101|CONNECT|4|SECRET-BRIDGE|500\n"
                 f"{self.now}|SECRET-ID|q-203|PJSIP/101|CONNECT|90|SECRET-BRIDGE|500\n"
                 f"{self.now}|SECRET-ID|q-201|PJSIP/101|COMPLETECALLER|10|30")
        r=self.step()
        self.assertEqual(len(r["rows"]),3)
        rows={(x["queue"],x["agent"]):x for x in r["rows"]}
        self.assertEqual(rows["201",""]["entered"],1)
        self.assertEqual(rows["201",""]["ring_no_answer"],1)
        self.assertEqual(rows["201","101"]["connected_wait_average"],10)
        self.assertEqual(rows["201","101"]["completed"],0)
        self.add("|1\n")
        r=self.step()
        self.assertEqual(next(x for x in r["rows"] if x["agent"]=="101")["completed_talk_average"],30)
        self.assertEqual(self.step()["rows"],r["rows"])
        self.assertNotIn("SECRET",self.state.read_text()+self.output.read_text())
        self.assertEqual(self.state.stat().st_mode&0o777,0o600)
        self.assertEqual(report(self.output,self.policy,queue="202",now=self.now)["rows"][0]["queue"],"202")
        self.assertEqual(report(self.output,self.policy,day_from=date(2099,1,1),now=self.now)["rows"],[])
        self.assertEqual(report(self.output,self.policy,now=self.now+61)["status"],"stale")

    def test_rotation_and_policy_change_are_discontinuities_and_age_prunes(self):
        self.step()
        self.add(f"{self.now}|id|q-201|PJSIP/101|CONNECT|10|bridge|500\n")
        self.assertEqual(len(self.step()["rows"]),2)
        self.source.rename(self.root/"old_log")
        self.add(f"{self.now}|id|q-201|PJSIP/101|CONNECT|20|bridge|500\n")
        # New file may duplicate previous content: skip existing rows conservatively.
        self.assertEqual(self.step()["gaps"],1)
        self.add(f"{self.now}|id|q-201|PJSIP/101|CONNECT|30|bridge|500\n")
        r=self.step()
        self.assertEqual(next(x for x in r["rows"] if x["agent"]=="101")["connected"],2)
        r=self.step({"201":[]})
        self.assertEqual(r["gaps"],2)
        self.assertEqual(len(r["rows"]),1)
        self.assertEqual(r["rows"][0]["agent"],"")
        self.assertEqual(self.step({"201":[]},self.now+31*86400)["rows"],[])
        self.assertEqual(self.step({})["status"],"disabled")
        self.assertEqual(json.loads(self.state.read_text())["rows"],{})

    def test_old_daily_bucket_counts_only_new_threshold_samples(self):
        self.step()
        self.add(f"{self.now}|id|q-201|PJSIP/101|CONNECT|5|bridge|500\n")
        self.step()
        state=json.loads(self.state.read_text())
        # Simulate previous-version persisted rows, preserving cursor and old
        # wait counters. No historical event replay should be attempted.
        for row in state["rows"].values():
            for key in ("connected_threshold_samples","connected_within_30","connected_within_60"):row.pop(key)
        self.state.write_text(json.dumps(state))
        legacy=self.step()
        self.assertIsNone(legacy["rows"][0]["connected_within_30_percent"])
        self.add(f"{self.now}|id|q-201|PJSIP/101|CONNECT|60|bridge|500\n")
        rows=self.step()["rows"]
        self.assertEqual(len(rows),2)
        for row in rows:
            self.assertEqual(row["connected"],2)
            self.assertEqual(row["connected_wait_samples"],2)
            self.assertEqual(row["connected_threshold_samples"],1)
            self.assertEqual(row["connected_within_30_percent"],0)
            self.assertEqual(row["connected_within_60_percent"],100)
        self.assertEqual(rows,self.step()["rows"])

    def test_period_weighted_rollup_and_legacy_abandonment(self):
        self.step()
        previous=self.now-86400
        self.add(f"{previous}|secret|q-201|PJSIP/101|CONNECT|10|bridge|500\n"
                 f"{previous}|secret|q-201|NONE|ABANDON|1|1|15\n")
        self.step()
        state=json.loads(self.state.read_text())
        # Simulate old buckets with abandoned counts but no acquired duration.
        for row in state["rows"].values():
            for key in ("abandoned_wait_samples","abandoned_wait_seconds","abandoned_over_30","abandoned_over_60"):
                row.pop(key,None)
        self.state.write_text(json.dumps(state))
        self.add("".join(f"{self.now}|secret|q-201|PJSIP/101|CONNECT|{n}|bridge|500\n" for n in (30,60,90)))
        self.add(f"{self.now}|secret|q-201|NONE|ABANDON|1|1|61\n"
                 f"{self.now}|secret|q-201|NONE|ABANDON|1|1|30\n"
                 f"{self.now}|secret|q-201|NONE|ABANDON|1|1|bad\n")
        r=self.step()
        q,a=r["period_rows"]
        self.assertEqual((q["observed_days"],q["connected"],q["connected_wait_average"]),(2,4,47.5))
        self.assertEqual(q["connected_within_30_percent"],50)
        self.assertEqual((q["abandoned"],q["abandoned_wait_samples"],q["abandoned_wait_average"]),(4,2,45.5))
        self.assertEqual((q["abandoned_over_30"],q["abandoned_over_60"]),(1,1))
        self.assertEqual(a["connected"],4) # Never added again to queue totals.
        self.assertNotIn("abandoned_wait_samples",a)
        self.assertNotIn("secret",str(r))
        day=datetime.fromtimestamp(self.now,timezone.utc).date()
        single=report(self.output,self.policy,day_from=day,day_to=day,now=self.now)
        self.assertEqual((single["period_days"],single["period_rows"][0]["connected"]),(1,3))
        result=report(self.output,self.policy,day_from=day+timedelta(days=1),now=self.now)
        self.assertEqual((result["period_days"],result["period_rows"]),(0,[]))

    def test_period_includes_all_daily_rows_beyond_display_cap(self):
        day=datetime.fromtimestamp(self.now,timezone.utc).date()
        rows=[];policy={str(200+i):[] for i in range(1,22)}
        for q in policy:
            for offset in range(30):
                rows.append({"day":(day-timedelta(days=offset)).isoformat(),"queue":q,"agent":"",
                             **dict.fromkeys(COUNT_FIELDS,0),**dict.fromkeys(THRESHOLD_FIELDS,0),"entered":1})
        self.output.write_text(json.dumps({"timestamp":self.now,"status":"ready","retention_days":30,"gaps":1,"rows":rows}))
        r=report(self.output,policy,now=self.now)
        self.assertTrue(r["truncated"]);self.assertEqual(len(r["rows"]),500)
        self.assertEqual(len(r["period_rows"]),21)
        self.assertEqual(sum(x["entered"] for x in r["period_rows"]),630)
        with self.assertRaises(ValueError):csv_export(r)
        csv_rows=list(csv.DictReader(io.StringIO(period_csv_export(r))))
        self.assertEqual(len(csv_rows),21)
        self.assertTrue(all(x["observed_days"]=="30" and x["entered"]=="30" and x["abandoned_wait_samples"]=="" for x in csv_rows))

    def test_snapshot_and_api_scope(self):
        store=Store(self.root/"config",self.root/"generated")
        cfg=Configuration.model_validate({"extensions":[{"number":"101","name":"One","password":"x"*24}],
             "queues":[{"number":"201","name":"Support","members":["101"],"historical_statistics":True,"agent_statistics":True}]})
        store.save(0,cfg);store.generate(1,Network())
        self.assertEqual(json.loads((store.generated/"current"/"queue-history-policy.json").read_text()),{"201":["101"]})
        self.step()
        self.add(f"{self.now}|secret|q-201|PJSIP/101|CONNECT|10|bridge|500\n")
        self.step()
        token="test-"+"a"*40;auth={"Authorization":"Bearer "+token}
        with TestClient(create_app(store,token,Network(),telemetry_path=self.root/"status.txt")) as client:
            self.assertEqual(client.get("/api/queue-history").status_code,401)
            self.assertEqual(client.get("/api/queue-history?queue=911",headers=auth).status_code,422)
            r=client.get("/api/queue-history",headers=auth).json()
            self.assertEqual(len(r["rows"]),2)
            self.assertEqual(client.get("/api/queue-history/period-export").status_code,401)
            csv_period=client.get("/api/queue-history/period-export?queue=201",headers=auth)
            self.assertEqual(csv_period.status_code,200,csv_period.text)
            self.assertEqual(csv_period.headers["cache-control"],"no-store")
            period=list(csv.DictReader(io.StringIO(csv_period.text)))
            self.assertEqual({row["scope"] for row in period},{"queue","agent"})
            self.assertTrue(all(row["observed_days"]=="1" for row in period))
            for name,role,extension in (("operator1","operator",""),("user1","user","101")):
                resp=client.post("/api/accounts",headers=auth,json={"create":True,"account":{"username":name,"display_name":name,
                    "role":role,"extension":extension,"enabled":True,"password":"strong-queue-history-test-password"}})
                self.assertEqual(resp.status_code,200,resp.text)
                login=client.post("/api/session/login",json={"username":name,"password":"strong-queue-history-test-password"})
                self.assertEqual(login.status_code,200,login.text)
                user_auth={"Authorization":"Bearer "+login.json()["token"]}
                allowed=200 if role=="operator" else 403
                for path in ("/api/queue-history","/api/queue-history/period-export"):
                    self.assertEqual(client.get(path,headers=user_auth).status_code,allowed)
            with store.connect() as conn:
                self.assertIsNotNone(conn.execute("SELECT 1 FROM audit WHERE action='queue-period-export'").fetchone())
            self.assertNotIn("secret",str(r))
            self.assertEqual(client.get("/api/queue-history/export").status_code,401)
            self.assertEqual(client.get("/api/queue-history/export?queue=911",headers=auth).status_code,422)
            result=client.get("/api/queue-history/export?queue=201",headers=auth)
            self.assertEqual(result.status_code,200,result.text)
            self.assertEqual(result.headers["cache-control"],"no-store")
            self.assertIn("attachment",result.headers["content-disposition"])
            rows=list(csv.DictReader(io.StringIO(result.text)))
            self.assertEqual({(row["scope"],row["agent"]) for row in rows},{("queue",""),("agent","101")})
            self.assertNotIn("secret",result.text)
            agent=next(row for row in rows if row["scope"]=="agent")
            self.assertEqual(agent["entered"],"")
            self.assertEqual(agent["connected_within_30_percent"],"100.0")
            self.assertEqual(agent["connected_threshold_samples"],"1")
            self.assertTrue(agent["snapshot_utc"].endswith("+00:00"))
            with store.connect() as conn:
                self.assertIsNotNone(conn.execute("SELECT 1 FROM audit WHERE action='queue-history-export'").fetchone())
            self.assertEqual(client.get("/api/queue-history/export?queue=202",headers=auth).status_code,409)

            self.assertEqual(client.get("/api/queue-history?date_from=2027-01-01&date_to=2026-01-01",headers=auth).status_code,422)
            cfg.queues[0].agent_statistics=False;store.save(1,cfg)
            self.assertEqual(len(client.get("/api/queue-history",headers=auth).json()["rows"]),1)
            scoped=list(csv.DictReader(io.StringIO(client.get("/api/queue-history/export",headers=auth).text)))
            self.assertEqual([row["scope"] for row in scoped],["queue"])
            cfg.queues[0].historical_statistics=False;store.save(2,cfg)
            self.assertEqual(client.get("/api/queue-history",headers=auth).json()["rows"],[])
            self.assertEqual(client.get("/api/queue-history/export",headers=auth).status_code,409)

    def test_daily_export_refuses_truncation_preserves_unknown_and_status(self):
        self.step()
        self.add(f"{self.now}|call|q-201|PJSIP/101|CONNECT|10|bridge|500\n")
        r=self.step()
        r["status"]="stale";r["gaps"]=2
        r["rows"][0]["connected_threshold_samples"]=None
        r["rows"][0]["connected_within_30_percent"]=None
        rows=list(csv.DictReader(io.StringIO(csv_export(r))))
        self.assertEqual(rows[0]["connected_threshold_samples"],"")
        self.assertEqual(rows[0]["connected_within_30_percent"],"")
        self.assertEqual(rows[0]["report_status"],"stale")
        self.assertEqual(rows[0]["detected_discontinuities"],"2")
        r["truncated"]=True
        with self.assertRaises(ValueError):csv_export(r)


if __name__=="__main__":unittest.main()
