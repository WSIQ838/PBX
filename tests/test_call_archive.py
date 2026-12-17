import csv,io,sys,tempfile,time,unittest
from pathlib import Path
from datetime import datetime,timezone,timedelta,date
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/"backend"))
from call_archive import CallArchive
from config import Network
from main import create_app
from store import Store
from fastapi.testclient import TestClient
TOKEN="test-recovery-"+"x"*40;H={"Authorization":"Bearer "+TOKEN}

def line(id,stamp,source="101",dest="102",disposition="ANSWERED"):
    f=io.StringIO();csv.writer(f,lineterminator="\n").writerow(["",source,dest,"phone-101","", "", "", "", "",stamp,stamp,stamp,"20","15",disposition,"DOCUMENTATION",id])
    return f.getvalue().encode()

class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.p=Path(self.tmp.name);self.file=self.p/"Master.csv"
        self.a=CallArchive(self.p/"archive.db",self.file,retention_days=30,max_records=1000)
        self.now=int(time.time());self.stamp=datetime.fromtimestamp(self.now,timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    def tearDown(self):self.tmp.cleanup()
    def test_incremental_partial_dedup_rotation_and_retention(self):
        l1=line("first",self.stamp);l2=line("second",self.stamp,dest="103",disposition="BUSY")
        self.file.write_bytes(l1+l2[:-3])
        self.assertEqual(self.a.ingest_once(self.now),1)
        self.assertEqual(self.a.ingest_once(self.now),0)
        with self.file.open("ab") as f:f.write(l2[-3:]+l1+b"corrupted\n")
        self.assertEqual(self.a.ingest_once(self.now),1)
        r=self.a.query();self.assertEqual(r["summary"]["records"],2);self.assertEqual(r["summary"]["answered"],1)
        self.assertEqual(r["ingest"]["invalid"],1)
        day=date.fromisoformat(self.stamp[:10])
        self.assertEqual(self.a.query(destination="103",date_from=day,date_to=day)["summary"]["records"],1)
        # New inode, same record duplicated, new record accepted.
        self.file.rename(self.p/"old.csv");self.file.write_bytes(l1+line("third",self.stamp,source="=danger"))
        self.assertEqual(self.a.ingest_once(self.now),1)
        csv_text,truncated=self.a.export(source="",destination="",disposition="",date_from=None,date_to=None)
        self.assertFalse(truncated);self.assertIn("'=danger",csv_text)
        self.assertEqual(self.a.query()["ingest"]["rotations"],1)
        self.a.ingest_once(self.now+31*86400)
        self.assertEqual(self.a.query()["summary"]["records"],0)
    def test_api_roles_pagination_and_export(self):
        self.file.write_bytes(b"".join(line(str(i),self.stamp) for i in range(103)))
        self.assertEqual(self.a.ingest_once(self.now),103)
        store=Store(self.p/"state",self.p/"generated")
        with TestClient(create_app(store,TOKEN,Network(),call_archive=self.a)) as c:
            self.assertEqual(c.get("/api/call-archive").status_code,401)
            r=c.get("/api/call-archive",headers=H).json()
            self.assertEqual(len(r["records"]),100);self.assertEqual(r["summary"]["records"],103);self.assertEqual(len(r["daily"]),1)
            page=c.get("/api/call-archive?before="+str(r["next_before"]),headers=H).json()
            self.assertEqual(len(page["records"]),3);self.assertIsNone(page["next_before"])
            out=c.get("/api/call-archive/export",headers=H)
            self.assertEqual(out.status_code,200);self.assertEqual(out.headers["X-PBX-Truncated"],"0")
            self.assertEqual(c.get("/api/call-archive?date_from=2027-12-31&date_to=2027-01-01",headers=H).status_code,422)
        with TestClient(create_app(store,TOKEN,Network())) as c:
            self.assertEqual(c.get("/api/call-archive",headers=H).json(),{"enabled":False})
