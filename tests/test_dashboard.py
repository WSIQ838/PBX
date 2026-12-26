"""Fresh engine counters only; operations permission required."""
import tempfile
import time
import unittest
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from config import Network
from engine_status import dashboard_summary
from main import create_app
from store import Store
from fastapi.testclient import TestClient

REPORT="=== Active channels ===\n2 active channels\n1 active call\n18 calls processed\n=== Other ===\n999 active channels\n"
TOKEN="dashboard-recovery-test-"+"x"*40
HEADERS={"Authorization":"Bearer "+TOKEN}

class DashboardTests(unittest.TestCase):
    def test_fresh_and_unambiguous(self):
        summary=dashboard_summary({"status":"recent","timestamp":42,"report":REPORT})
        self.assertEqual(summary,{"status":"recent","timestamp":42,"active_channels":2,"active_calls":1,"calls_processed":18})
        for report in ("=== Other ===\n0 active calls\n",REPORT+REPORT):
            self.assertIsNone(dashboard_summary({"status":"recent","timestamp":42,"report":report})["active_calls"])
        report=REPORT.replace("1 active call\n","1 active call\n2 active calls\n")
        self.assertIsNone(dashboard_summary({"status":"recent","timestamp":42,"report":report})["active_calls"])
        for status in ("stale","waiting","unavailable"):
            self.assertIsNone(dashboard_summary({"status":status,"timestamp":42,"report":REPORT})["active_channels"])

    def test_dashboard_scope_and_stale_telemetry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);store=Store(root/"state",root/"generated")
            path=root/"telemetry";path.write_text(f"{int(time.time())}\n{REPORT}")
            with TestClient(create_app(store,TOKEN,Network(),telemetry_path=path)) as c:
                self.assertEqual(c.get("/api/dashboard").status_code,401)
                data=c.get("/api/dashboard",headers=HEADERS)
                self.assertEqual(data.status_code,200,data.text)
                self.assertEqual(data.json()["active_calls"],1)
                self.assertEqual(data.json()["deployment"]["status"],"not-generated")
                self.assertNotIn("report",data.json())
                pw="synthetic-dashboard-password-123456"
                self.assertEqual(c.put("/api/state",headers=HEADERS,json={"revision":0,"config":{"extensions":[{"number":"101","name":"Desk","password":"synthetic-sip-password-123456"}]}}).status_code,200)
                for role in ("operator","user"):
                    info={"username":role,"display_name":role,"role":role,"password":pw}
                    if role=="user":info["extension"]="101"
                    self.assertEqual(c.post("/api/accounts",headers=HEADERS,json={"create":True,"account":info}).status_code,200)
                    auth={"Authorization":"Bearer "+c.post("/api/session/login",json={"username":role,"password":pw}).json()["token"]}
                    stamp=int(time.time())-100
                    with store.connect() as db:
                        db.execute("UPDATE account_sessions SET last_seen=? WHERE username=?",(stamp,role))
                    self.assertEqual(c.get("/api/dashboard",headers=auth).status_code,200 if role=="operator" else 403)
                    with store.connect() as db:
                        self.assertEqual(db.execute("SELECT last_seen FROM account_sessions WHERE username=?",(role,)).fetchone()[0],stamp)
                path.write_text(f"{int(time.time())-1000}\n{REPORT}")
                self.assertIsNone(c.get("/api/dashboard",headers=HEADERS).json()["active_calls"])
