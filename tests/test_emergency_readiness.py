"""No-call, no-write provider-specific inventory review tests."""
from datetime import date,datetime,timezone,timedelta
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"backend"))
from config import Configuration,Network,render
from emergency_readiness import EmergencyReview,review
from main import create_app
from store import Store
from fastapi.testclient import TestClient

TODAY=date(2026,12,22)

def configuration():
    return Configuration.model_validate({
        "extensions":[{"number":"101","name":"Lab phone","password":"a"*24},
                      {"number":"102","name":"Lab desk","password":"b"*24}],
        "trunk":{"provider":"voxtelesys","mode":"ip","host":"sip.example.invalid",
                 "source_ips":["8.8.8.8/32"],"caller_id":"+12025550101"},
        "inbound":[{"did":"2025550101","extension":"101"}]})

def row(extension="101",**kwargs):
    return {"extension":extension,"endpoint":"fixed","trunk":"carrier",
            "callback_did":"+12025550101","callback_extension":"101","location_ref":"synthetic-site",
            "carrier_case_ref":"synthetic-case","reviewed_on":TODAY.isoformat(),
            "address_reviewed":True,"callback_reviewed":True,"notification_reviewed":True,
            "alternate_service_reviewed":True,"provider_test_plan_reviewed":True,**kwargs}

def plan(*rows,revision=1,direct=True):
    return EmergencyReview.model_validate({"revision":revision,"locations":rows,"direct_dial_design_reviewed":direct})

class ReadinessTests(unittest.TestCase):
    def test_complete_never_claims_verified_or_call_enabled(self):
        result=review(configuration(),1,plan(row(),row("102")),TODAY)
        self.assertEqual(result["status"],"inventory-complete-unverified")
        for field in ("provider_verified","production_ready","emergency_dialing_enabled"):self.assertIs(result[field],False)
        self.assertNotIn("synthetic-case",str(result))
        self.assertNotIn("synthetic-site",str(result))
        self.assertNotIn("+12025550101",str(result))
        self.assertNotIn("exten => 911,",render(configuration(),Network())["extensions.conf"])

    def test_missing_stale_nomadic_wrong_callback_conflict(self):
        result=review(configuration(),1,plan(row("101",endpoint="nomadic",reviewed_on=(TODAY-timedelta(days=31)).isoformat(),
                                   callback_extension="102",notification_reviewed=False),row("102",location_ref="other-site")),TODAY)
        issues=result["extensions"][0]["issues"]
        for issue in ("nomadic-or-unknown-location-not-supported","exact-direct-callback-route-missing",
                      "callback-number-location-conflict","notification-review-missing","review-date-missing-stale-or-future"):
            self.assertIn(issue,issues)
        self.assertEqual(result["status"],"inventory-incomplete")
        cfg=configuration()
        cfg.extensions[0].do_not_disturb=True
        self.assertIn("callback-phone-dnd-or-forwarding-enabled",review(cfg,1,plan(row()),TODAY)["extensions"][0]["issues"])
        self.assertIn("extension-review-missing",review(cfg,1,plan(row()),TODAY)["extensions"][1]["issues"])

    def test_wrong_provider_unknown_extension_and_stale_draft(self):
        cfg=configuration();cfg.trunk.provider="generic"
        self.assertIn("voxtelesys-trunk-missing",review(cfg,1,plan(row()),TODAY)["extensions"][0]["issues"])
        with self.assertRaises(ValueError):review(cfg,2,plan(row()),TODAY)
        with self.assertRaises(ValueError):review(cfg,1,plan(row("103")),TODAY)
        with self.assertRaises(ValueError):plan(row(),row())
        with self.assertRaises(ValueError):plan(row(location_ref="123 Real Address"))
        cfg.extensions[1].number="922"
        self.assertIn("voxtelesys-test-code-used-as-internal-extension",review(cfg,1,plan(row()),TODAY)["global_issues"])

    def test_read_only_admin_preview_and_revision(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);store=Store(root/"state",root/"generated")
            store.save(0,configuration())
            token="synthetic-"+("a"*32);auth={"Authorization":"Bearer "+token}
            body=plan(row(reviewed_on=datetime.now(timezone.utc).date().isoformat()),row("102",reviewed_on=datetime.now(timezone.utc).date().isoformat())).model_dump(mode="json")
            with TestClient(create_app(store,token,Network())) as client:
                before=hashlib.sha256(store.path.read_bytes()).hexdigest()
                r=client.post("/api/emergency-readiness",json=body)
                self.assertEqual(r.status_code,401)
                r=client.post("/api/emergency-readiness",headers=auth,json=body)
                self.assertEqual(r.status_code,200,r.text)
                self.assertEqual(r.headers["cache-control"],"no-store")
                self.assertEqual(r.json()["status"],"inventory-complete-unverified")
                self.assertEqual(hashlib.sha256(store.path.read_bytes()).hexdigest(),before)
                self.assertEqual(list(store.generated.iterdir()),[])
                body["revision"]=0
                self.assertEqual(client.post("/api/emergency-readiness",headers=auth,json=body).status_code,409)

if __name__=="__main__":unittest.main()
