import json,sys,tempfile,unittest
from pathlib import Path
root=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(root/"backend"),str(root/"asterisk")]
from queue_summary import summarize,publish
from queue_report import queue_report
from main import create_app
from store import Store
from config import Network
from fastapi.testclient import TestClient

class QueueReportTests(unittest.TestCase):
    def test_aggregate_counts_and_bounds(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"queue_log"; now=1700000000
            p.write_text("\n".join([
                f"{now-1}|private-id|q-201|NONE|ENTERQUEUE||private-caller|1",
                f"{now-1}|private-id|q-201|PJSIP/101|CONNECT|20|bridge-id|1000",
                f"{now-1}|private-id|q-201|PJSIP/101|COMPLETECALLER|20|45|1",
                f"{now-1}|other|q-201|NONE|ABANDON|1|1|10",
                f"{now-1}|other|q-201|NONE|EXITWITHTIMEOUT|1|1|8",
                f"{now-1}|other|q-201|PJSIP/102|RINGNOANSWER|1000",
                f"{now-90000}|old|q-201|NONE|ENTERQUEUE||old|1",
                f"{now-1}|bad|not-a-queue|NONE|ABANDON|1|1|1",
            ])+"\n"+f"{now}|partial|q-201|NONE|ENTERQUEUE")
            report=summarize(p,now)
            j=Path(tmp)/"queues.json";j.write_text(json.dumps(report))
            result=queue_report(j,now)
            self.assertEqual(result["status"],"ok")
            q=result["queues"][0]
            self.assertEqual((q["entered"],q["connected"],q["completed"],q["abandoned"],q["timed_out"],q["ring_no_answer"]),(1,1,1,1,1,1))
            self.assertEqual(q["connected_wait_average"],20);self.assertEqual(q["completed_talk_average"],45)
            self.assertNotIn("private",str(result))
            self.assertEqual(queue_report(j,now+61)["status"],"stale")
            j.write_text("{}");self.assertEqual(queue_report(j,now)["status"],"unavailable")
    def test_opt_in_agent_analytics_and_scope(self):
        import time
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);now=int(time.time());log=root/"queue_log"
            log.write_text(f"{now}|private-call|q-201|PJSIP/101|CONNECT|10|secret-bridge|500\n"
                           f"{now}|private-call|q-201|PJSIP/101|COMPLETEAGENT|10|30|1\n"
                           f"{now}|private-call|q-201|PJSIP/102|RINGNOANSWER|1000\n"
                           f"{now}|private-call|q-202|PJSIP/101|CONNECT|20|secret-bridge|500\n")
            self.assertEqual(summarize(log,now)["agents"],[])
            output=summarize(log,now,{"201":["101","102"]})
            report_file=root/"queues.json";report_file.write_text(json.dumps(output))
            result=queue_report(report_file,now)
            self.assertEqual(len(result["agents"]),2)
            a=result["agents"][0]
            self.assertEqual((a["agent"],a["connected"],a["completed"],a["completed_talk_average"]),("101",1,1,30))
            self.assertEqual(a["connected_wait_average"],10)
            self.assertEqual(result["agents"][1]["ring_no_answer"],1)
            self.assertNotIn("secret",str(result))
            self.assertNotIn("private-call",str(result))
            store=Store(root/"state",root/"generated")
            from config import Configuration
            cfg=Configuration.model_validate({"extensions":[{"number":"101","name":"One","password":"x"*24},{"number":"102","name":"Two","password":"x"*24}],
                  "queues":[{"number":"201","name":"Queue","members":["101"],"agent_statistics":True}]})
            store.save(0,cfg)
            token="test-"+"a"*40
            client=TestClient(create_app(store,token,Network(),telemetry_path=root/"status.txt"))
            rows=client.get("/api/queue-report",headers={"Authorization":"Bearer "+token}).json()["agents"]
            self.assertEqual([r["agent"] for r in rows],["101"])
            cfg.queues[0].agent_statistics=False;store.save(1,cfg)
            self.assertEqual(client.get("/api/queue-report",headers={"Authorization":"Bearer "+token}).json()["agents"],[])
            client.close()
    def test_wait_threshold_boundaries_coverage_and_legacy(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"queue_log";now=1700000000
            p.write_text("".join(f"{now}|private-id|q-201|PJSIP/101|CONNECT|{seconds}|bridge|500\n" for seconds in ("0","30","31","60","61","invalid")))
            raw=summarize(p,now,{"201":["101"]})
            j=Path(tmp)/"queues.json";j.write_text(json.dumps(raw))
            result=queue_report(j,now)
            for row in (result["queues"][0],result["agents"][0]):
                self.assertEqual(row["connected"],6)
                self.assertEqual(row["connected_wait_samples"],5)
                self.assertEqual(row["connected_threshold_samples"],5)
                self.assertEqual(row["connected_within_30_percent"],40)
                self.assertEqual(row["connected_within_60_percent"],80)
            raw["queues"][0]["connected_within_30"]=6
            j.write_text(json.dumps(raw))
            self.assertEqual(queue_report(j,now)["status"],"unavailable")
            for row in raw["queues"]+raw["agents"]:
                for key in ("connected_threshold_samples","connected_within_30","connected_within_60"):row.pop(key)
            j.write_text(json.dumps(raw))
            legacy=queue_report(j,now)
            self.assertEqual(legacy["status"],"ok")
            self.assertIsNone(legacy["queues"][0]["connected_within_30_percent"])
            raw["queues"][0]["connected_threshold_samples"]=5
            j.write_text(json.dumps(raw))
            self.assertEqual(queue_report(j,now)["status"],"unavailable")

    def test_abandoned_wait_only_valid_samples_and_legacy(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"queue_log";now=1700000000
            p.write_text("".join(f"{now}|private|q-201|PJSIP/101|ABANDON|1|1|{seconds}\n"
                                 for seconds in ("0","30","31","60","61","bad","-1","86401")))
            raw=summarize(p,now,{"201":["101"]})
            j=Path(tmp)/"queues.json";j.write_text(json.dumps(raw))
            result=queue_report(j,now)
            row=result["queues"][0]
            self.assertEqual(row["abandoned"],8)
            self.assertEqual(row["abandoned_wait_samples"],5)
            self.assertEqual(row["abandoned_wait_average"],36.4)
            self.assertEqual((row["abandoned_over_30"],row["abandoned_over_60"]),(3,1))
            self.assertEqual(result["agents"],[])
            self.assertNotIn("private",str(result))
            raw["queues"][0]["abandoned_over_60"]=4
            j.write_text(json.dumps(raw))
            self.assertEqual(queue_report(j,now)["status"],"unavailable")
            for key in ("abandoned_wait_samples","abandoned_wait_seconds","abandoned_over_30","abandoned_over_60"):
                raw["queues"][0].pop(key)
            j.write_text(json.dumps(raw))
            self.assertIsNone(queue_report(j,now)["queues"][0]["abandoned_wait_average"])
            raw["queues"][0]["abandoned_wait_samples"]=1
            j.write_text(json.dumps(raw))
            self.assertEqual(queue_report(j,now)["status"],"unavailable")

    def test_api_auth_and_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            r=Path(tmp);store=Store(r/"state",r/"generated");token="test-"+"a"*40
            with TestClient(create_app(store,token,Network(),telemetry_path=r/"status.txt")) as client:
                self.assertEqual(client.get("/api/queue-report").status_code,401)
                self.assertEqual(client.get("/api/queue-report",headers={"Authorization":"Bearer "+token}).json()["status"],"waiting")
