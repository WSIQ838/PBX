"""Branch registry lifecycle, telemetry scope, write-only grants and recovery."""
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from backup import capture, restore
from branch_fleet import BranchFleet, LIFETIME
from config import Network
from fastapi.testclient import TestClient
from main import create_app
from store import Store
from volume_backup import sanitize_restored_state

TOKEN="branch-fleet-recovery-"+"x"*40
AUTH={"Authorization":"Bearer "+TOKEN}
PASSWORD="branch-fleet-test-password"
NET=Network(external_host="127.0.0.1",sip_port=5061,sip_security="tls-srtp")
PATH="/api/branch-fleet"


class FleetTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.store=Store(self.root/"state",self.root/"generated")
        self.clock=int(time.time())
        # Exercise the real clock boundaries deterministically; a wall clock
        # tick between sample construction and HTTP dispatch must not turn a
        # +11-second adversarial fixture into a permitted +10-second sample.
        with patch("main.BranchFleet",side_effect=lambda store,enabled,mfa_policy:
                BranchFleet(store,enabled,mfa_policy,now=lambda:self.clock)):
            self.client=TestClient(create_app(self.store,TOKEN,NET,branch_fleet_enabled=True),base_url="https://testserver")
        self.addCleanup(self.client.close)
        self.assertEqual(self.client.put("/api/state",headers=AUTH,json={"revision":0,"config":{"extensions":[
            {"number":"101","name":"Synthetic","password":"synthetic-extension-password"}]}}).status_code,200)
        self.users={}
        for role in ("admin","operator","user"):
            username="fleet-"+role
            account={"username":username,"role":role,"display_name":username,"password":PASSWORD}
            if role=="user":account["extension"]="101"
            self.assertEqual(self.client.post("/api/accounts",headers=AUTH,json={"create":True,"account":account}).status_code,200)
            result=self.client.post("/api/session/login",json={"username":username,"password":PASSWORD}).json()
            self.users[role]={"Authorization":"Bearer "+result["token"]}

    def issue(self,name="Synthetic branch",expected=2,**kw):
        body={"name":name,"expected_phones":expected,"confirmed":True,**kw}
        result=self.client.post(PATH+"/sites",headers=self.users["admin"],json=body)
        self.assertEqual(result.status_code,200,result.text)
        return result.json()

    def listing(self,headers=None):
        result=self.client.get(PATH,headers=headers or self.users["operator"])
        self.assertEqual(result.status_code,200,result.text)
        return result.json()["sites"]

    def report(self,**kw):
        return {"sampled_at":self.clock,"expected_phones":2,"upstream_registered":2,
                "desk_contacts":2,"active_channels":0,"active_calls":0,**kw}

    def push(self,credential,**kw):
        return self.client.post(PATH+"/publish",headers={"Authorization":"Bearer "+credential},json=self.report(**kw))

    def test_roles_token_write_only_and_privacy(self):
        body={"name":"Synthetic branch","expected_phones":2,"confirmed":True}
        self.assertEqual(self.client.get(PATH).status_code,401)
        self.assertEqual(self.client.get(PATH,headers=self.users["user"]).status_code,403)
        self.assertEqual(self.client.get("http://testserver"+PATH,headers=AUTH).status_code,403)
        for headers in (self.users["user"],self.users["operator"]):
            self.assertEqual(self.client.post(PATH+"/sites",headers=headers,json=body).status_code,403)
        self.assertEqual(self.client.post(PATH+"/sites",headers=AUTH,json={**body,"confirmed":False}).status_code,403)
        issued=self.issue();raw=issued["credential"]
        self.assertRegex(raw,r"^pbxbranch_[A-Za-z0-9_-]{43}$")
        self.assertEqual(self.listing()[0]["status"],"waiting")
        for path in (PATH,"/api/state","/api/portal"):
            self.assertEqual(self.client.get(path,headers={"Authorization":"Bearer "+raw}).status_code,401)
        self.assertEqual(self.push(TOKEN).status_code,401)
        self.assertEqual(self.push(raw,extension="101").status_code,422)
        self.assertEqual(self.push(raw,expected_phones=3).status_code,422)
        self.assertEqual(self.push(raw,upstream_registered=True).status_code,422)
        self.assertEqual(self.push(raw,upstream_registered=3).status_code,422)
        self.assertEqual(self.push(raw,active_channels=0,active_calls=1).status_code,422)
        self.assertEqual(self.push(raw,active_channels=None,active_calls=1).status_code,422)
        report=self.push(raw);self.assertEqual(report.status_code,200,report.text)
        self.assertEqual(report.json(),{"accepted":True})
        self.assertEqual(report.headers["Cache-Control"],"no-store")
        row=self.listing()[0]
        self.assertEqual((row["status"],row["upstream_registered"],row["desk_contacts"]),("healthy",2,2))
        self.assertNotIn(raw,json.dumps(row))
        with self.store.connect() as c:
            data=c.execute("SELECT * FROM branch_fleet_sites").fetchall()
        self.assertNotIn(raw,str(data))
        self.assertNotIn(raw,str(self.store.audit_log()))
        self.assertNotIn("Synthetic branch",str(self.store.audit_log()))
        self.assertNotIn(raw,capture(self.store).model_dump_json())
        self.assertNotIn("Synthetic branch",capture(self.store).model_dump_json())
        self.assertEqual(self.store.read()[0],1)
        self.assertEqual(self.store.read()[1].outbound,[])

    def test_deployment_receipt_strict_and_fresh(self):
        raw=self.issue()["credential"];stamp=self.clock
        receipt={"snapshot":"a"*32,"generation":2}
        for bad in ({**receipt,"snapshot":"secret"}, {**receipt,"generation":True},
                    {**receipt,"generation":0}, {**receipt,"container":"hidden"}):
            self.assertEqual(self.push(raw,deployment=bad).status_code,422)
        self.assertEqual(self.push(raw,deployment=receipt,desk_contacts=None).status_code,422)
        self.assertEqual(self.push(raw,deployment=receipt,desk_contacts=0,sampled_at=stamp).status_code,200)
        self.assertEqual(self.listing()[0]["deployment"],receipt)
        self.assertEqual(self.listing()[0]["status"],"degraded")
        with self.store.connect() as c:c.execute("UPDATE branch_fleet_sites SET last_seen=?",(stamp-181,))
        self.assertIsNone(self.listing()[0]["deployment"])
        self.assertEqual(self.push(raw,sampled_at=stamp+1,upstream_registered=None).status_code,200)
        self.assertIsNone(self.listing()[0]["deployment"])
        self.assertEqual(self.listing()[0]["status"],"unavailable")

    def test_freshness_rate_and_scope(self):
        raw=self.issue()["credential"];stamp=self.clock
        self.assertEqual(self.push(raw,sampled_at=stamp-121).status_code,422)
        self.assertEqual(self.push(raw,sampled_at=stamp+11).status_code,422)
        self.assertEqual(self.push(raw,sampled_at=stamp,desk_contacts=1).status_code,200)
        self.assertEqual(self.listing()[0]["status"],"degraded")
        self.assertEqual(self.push(raw,sampled_at=stamp).status_code,409)
        self.assertEqual(self.push(raw,sampled_at=stamp+1).status_code,429)
        with self.store.connect() as c:c.execute("UPDATE branch_fleet_sites SET last_seen=?",(stamp-16,))
        self.assertEqual(self.push(raw,sampled_at=stamp+1,upstream_registered=None,active_channels=None,active_calls=None).status_code,200)
        self.assertEqual(self.listing()[0]["status"],"unavailable")
        with self.store.connect() as c:c.execute("UPDATE branch_fleet_sites SET last_seen=?,sampled_at=?",(stamp-181,stamp-181))
        stale=self.listing()[0];self.assertEqual(stale["status"],"stale")
        self.assertIsNone(stale["upstream_registered"]);self.assertIsNone(stale["desk_contacts"])
        with self.store.connect() as c:c.execute("UPDATE branch_fleet_sites SET expires=?",(stamp-1,))
        self.assertEqual(self.listing()[0]["status"],"expired")
        self.assertEqual(self.push(raw).status_code,401)

    def test_rotation_revoke_delete_site_isolation(self):
        a=self.issue();b=self.issue("Other branch",3)
        self.assertEqual(self.push(a["credential"]).status_code,200)
        self.assertEqual(self.push(b["credential"],expected_phones=3,upstream_registered=3,desk_contacts=3).status_code,200)
        self.assertEqual(self.client.post(PATH+"/sites",headers=AUTH,json={"name":"synthetic branch","expected_phones":1,"confirmed":True}).status_code,422)
        edited=self.issue("Renamed branch",1,identifier=a["identifier"],version=a["version"])
        self.assertEqual(self.push(a["credential"]).status_code,401)
        self.assertEqual(self.push(edited["credential"],expected_phones=1).status_code,422) # old observed counts
        self.assertEqual(self.push(edited["credential"],expected_phones=1,upstream_registered=1,desk_contacts=1).status_code,200)
        self.assertEqual(self.push(b["credential"],expected_phones=2).status_code,422)
        req={"identifier":a["identifier"],"version":a["version"],"confirmed":True}
        self.assertEqual(self.client.post(PATH+"/revoke",headers=AUTH,json=req).status_code,409)
        req["version"]=edited["version"]
        self.assertEqual(self.client.post(PATH+"/revoke",headers=self.users["operator"],json=req).status_code,403)
        self.assertEqual(self.client.post(PATH+"/revoke",headers=AUTH,json={**req,"confirmed":False}).status_code,403)
        self.assertEqual(self.client.post(PATH+"/revoke",headers=AUTH,json=req).status_code,200)
        self.assertEqual(self.push(edited["credential"],expected_phones=1,upstream_registered=1,desk_contacts=1).status_code,401)
        sites={x["identifier"]:x for x in self.listing()}
        self.assertEqual(sites[a["identifier"]]["status"],"revoked")
        self.assertEqual(sites[b["identifier"]]["status"],"healthy")
        self.assertEqual(self.client.post(PATH+"/remove",headers=AUTH,json={**req,"version":req["version"]+1}).status_code,200)
        self.assertEqual([x["identifier"] for x in self.listing()],[b["identifier"]])

    def test_disabled_restart_and_backup_revocation(self):
        first=self.issue()
        with self.assertRaises(RuntimeError):create_app(self.store,TOKEN,Network(),branch_fleet_enabled=True)
        disabled=TestClient(create_app(self.store,TOKEN,NET),base_url="https://testserver")
        self.addCleanup(disabled.close)
        self.assertEqual(disabled.get(PATH,headers=AUTH).json(),{"enabled":False,"sites":[]})
        self.assertEqual(disabled.post(PATH+"/publish",headers={"Authorization":"Bearer "+first["credential"]},json=self.report()).status_code,401)
        self.assertEqual(self.push(first["credential"]).status_code,401)
        self.assertEqual(self.listing()[0]["status"],"revoked")
        second=self.issue("Second")
        saved=capture(self.store)
        restore(self.store,saved,1,"local-recovery")
        self.assertEqual(self.push(second["credential"]).status_code,401)
        self.assertEqual(self.listing(AUTH),[])
        # A full-volume restore is also prohibited from reviving grants.
        self.users["admin"]=AUTH
        third=self.issue("Third")
        (self.root/"voice-preview").mkdir()
        sanitize_restored_state(self.root)
        self.assertEqual(self.push(third["credential"]).status_code,401)
        self.assertEqual(self.listing(AUTH),[])

    def test_capacity_and_bounded_body(self):
        with self.store.connect() as c:
            c.executemany("INSERT INTO branch_fleet_sites(identifier,name,expected_phones,version) VALUES(?,?,1,1)",
                          [(f"{n:032x}",f"Site {n}") for n in range(50)])
        self.assertEqual(self.client.post(PATH+"/sites",headers=AUTH,json={"name":"Overflow","expected_phones":1,"confirmed":True}).status_code,422)
        self.assertEqual(len(self.listing()),50)
        body="x"*9000
        self.assertEqual(self.client.post(PATH+"/publish",headers={"Content-Type":"application/json"},content=body).status_code,413)

if __name__=="__main__":unittest.main()
