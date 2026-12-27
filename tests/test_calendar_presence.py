"""Scoped, expiring calendar busy/free capability and no metadata or routing changes."""
import base64,json,tempfile,time,unittest,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"backend"))
from config import Network
from store import Store
from main import create_app
from volume_backup import sanitize_restored_state
from fastapi.testclient import TestClient

TOKEN="calendar-presence-recovery-"+"x"*40
H={"Authorization":"Bearer "+TOKEN}
PASSWORD="calendar-presence-test-password"
NET=Network(external_host="127.0.0.1",sip_port=5061,sip_security="tls-srtp")
PORTAL="/api/portal/calendar-presence"
PUBLISH="/api/calendar-presence"

class CalendarPresenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();root=Path(self.tmp.name)
        self.root=root
        self.store=Store(root/"state",root/"generated")
        self.client=TestClient(create_app(self.store,TOKEN,NET,calendar_presence_enabled=True),base_url="https://testserver")
        self.cfg={"extensions":[{"number":n,"name":"Synthetic "+n,"password":"synthetic-phone-password","share_presence":n!="103"} for n in ("101","102","103")]}
        self.assertEqual(self.client.put("/api/state",headers=H,json={"revision":0,"config":self.cfg}).status_code,200)
        self.users={}
        for role,n in (("user","101"),("user","102"),("user","103"),("operator","")):
            username="calendar-"+(n or role)
            account={"username":username,"display_name":username,"role":role,"password":PASSWORD}
            if n:account["extension"]=n
            self.assertEqual(self.client.post("/api/accounts",headers=H,json={"create":True,"account":account}).status_code,200)
            self.users[n or role]={"Authorization":"Bearer "+self.client.post("/api/session/login",json={"username":username,"password":PASSWORD}).json()["token"]}
    def tearDown(self):self.client.close();self.tmp.cleanup()
    def issue(self,n="101",confirmed=True):
        return self.client.post(PORTAL+"/issue",headers=self.users[n],json={"confirmed":confirmed})
    def push(self,token,status="busy",ttl=300):
        return self.client.post(PUBLISH,headers={"Authorization":"Bearer "+token},json={"status":status,"ttl_seconds":ttl})
    def directory(self,n):
        return {row["number"]:row["calendar_availability"] for row in self.client.get("/api/portal",headers=self.users[n]).json()["directory"]}
    def test_consent_scope_rotation_and_signal_expiry(self):
        self.assertEqual(self.issue("103").status_code,403)
        self.assertEqual(self.issue("101",False).status_code,403)
        self.assertEqual(self.client.post(PORTAL+"/issue",headers=H,json={"confirmed":True}).status_code,403)
        self.assertEqual(self.client.post(PORTAL+"/issue",headers=self.users["operator"],json={"confirmed":True}).status_code,403)
        response=self.issue();self.assertEqual(response.status_code,200,response.text);one=response.json()["token"]
        self.assertRegex(one,r"^pbxcal_[A-Za-z0-9_-]{43}$")
        self.assertEqual(response.headers["Cache-Control"],"no-store")
        self.assertNotIn(one,self.client.get(PORTAL,headers=self.users["101"]).text)
        self.assertEqual(self.client.get("/api/state",headers={"Authorization":"Bearer "+one}).status_code,401)
        self.assertEqual(self.client.get(PORTAL,headers={"Authorization":"Bearer "+one}).status_code,401)
        self.assertEqual(self.client.post(PUBLISH,headers=self.users["101"],json={"status":"busy"}).status_code,401)
        self.assertEqual(self.client.post(PUBLISH,headers={"Authorization":"Bearer "+one},json={"status":"busy","title":"private event"}).status_code,422)
        self.assertEqual(self.push(one,ttl=901).status_code,422)
        self.assertEqual(self.push(one).json(),{"accepted":True})
        self.assertEqual(self.push(one,"free").status_code,429)
        self.assertEqual(self.directory("102"),{"101":"busy","102":None,"103":None})
        self.assertEqual(self.directory("103")["101"],"busy")
        self.assertEqual(self.store.read()[0],1)
        with self.store.connect() as c:c.execute("UPDATE calendar_signal_grants SET status_expires=?",(int(time.time())-1,))
        self.assertIsNone(self.directory("102")["101"])
        two=self.issue().json()["token"];self.assertNotEqual(one,two)
        self.assertEqual(self.push(one).status_code,401)
        self.assertEqual(self.push(two,"free").status_code,200)
        self.assertEqual(self.directory("102")["101"],"free")
        other=self.issue("102").json()["token"]
        self.assertEqual(self.push(other).status_code,200)
        self.assertEqual(self.client.post(PORTAL+"/revoke",headers=self.users["101"],json={}).status_code,200)
        self.assertEqual(self.push(two).status_code,401)
        self.assertEqual(self.directory("102"),{"101":None,"102":"busy","103":None})
        with self.store.connect() as c:
            data=json.dumps(c.execute("SELECT * FROM calendar_signal_grants").fetchall(),default=str)
            self.assertNotIn(other,data);self.assertNotIn(one,data)
            c.execute("UPDATE calendar_signal_grants SET last_seen=0")
        self.assertEqual(self.push(other,"clear").status_code,200)
        self.assertIsNone(self.directory("101")["102"])

    def test_portable_restore_and_disabled_deployment_revoke(self):
        raw=self.issue().json()["token"]
        self.assertEqual(self.push(raw).status_code,200)
        passphrase="synthetic-calendar-backup-passphrase"
        archive=self.client.post("/api/backup/export",headers=H,json={"passphrase":passphrase})
        self.assertEqual(archive.status_code,200)
        restored=self.client.post("/api/backup/restore",headers=H,json={"revision":1,"passphrase":passphrase,"archive":base64.b64encode(archive.content).decode()})
        self.assertEqual(restored.status_code,200,restored.text)
        self.assertEqual(self.push(raw).status_code,401)
        self.assertEqual(self.client.get(PORTAL,headers=self.users["101"]).status_code,401)
        login=self.client.post("/api/session/login",json={"username":"calendar-101","password":PASSWORD}).json()
        self.users["101"]={"Authorization":"Bearer "+login["token"]}
        raw=self.issue().json()["token"]
        with TestClient(create_app(self.store,TOKEN,NET),base_url="https://testserver") as disabled:
            self.assertEqual(disabled.post(PUBLISH,headers={"Authorization":"Bearer "+raw},json={"status":"busy"}).status_code,403)
        self.assertEqual(self.push(raw).status_code,401)

    def test_identity_revision_policy_restore_and_transport(self):
        raw=self.issue().json()["token"];self.assertEqual(self.push(raw).status_code,200)
        self.assertEqual(self.client.post("http://testserver"+PUBLISH,headers={"Authorization":"Bearer "+raw},json={"status":"free"}).status_code,403)
        self.assertEqual(self.client.get("http://testserver/api/portal",headers=self.users["102"]).json()["directory"][0]["calendar_availability"],None)
        self.assertEqual(self.client.put("/api/state",headers=H,json={"revision":1,"config":self.cfg}).status_code,200)
        self.assertEqual(self.push(raw).status_code,401)
        new=self.issue().json()["token"]
        with self.store.connect() as c:c.execute("INSERT INTO oidc_bindings(username,provider,subject) VALUES('calendar-101','synthetic','subject')")
        self.assertEqual(self.push(new).status_code,401)
        new=self.issue().json()["token"]
        with self.store.connect() as c:c.execute("UPDATE accounts SET salt=? WHERE username='calendar-101'",(b"changed",))
        self.assertEqual(self.push(new).status_code,401)
        # Full-volume restore clears the narrow capability and live wallboard.
        raw=self.issue("102").json()["token"]
        (self.root/"telemetry").mkdir();(self.root/"voice-preview").mkdir();(self.root/"telemetry"/"queue-wallboard.json").write_text("{}");(self.root/"telemetry"/"parking-status.json").write_text("{}")
        sanitize_restored_state(self.root)
        self.assertEqual(self.push(raw).status_code,401)
        self.assertFalse((self.root/"telemetry"/"queue-wallboard.json").exists())
        self.assertFalse((self.root/"telemetry"/"parking-status.json").exists())
        with self.store.connect() as c:self.assertEqual(c.execute("SELECT COUNT(*) FROM calendar_signal_grants").fetchone()[0],0)
        with self.assertRaises(RuntimeError):create_app(self.store,TOKEN,Network(),calendar_presence_enabled=True)

if __name__=="__main__":unittest.main()
