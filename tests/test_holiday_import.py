"""Holiday import preview: bounded offline regional dates, authentication and exact closures."""
import json
from datetime import date, timedelta
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from config import Configuration, Network, render
from holiday_import import HolidayPreview, preview_calendar, REGIONS
from main import create_app
from store import Store
from fastapi.testclient import TestClient
from pydantic import ValidationError

TOKEN = "holiday-test-" + "x" * 40
AUTH = {"Authorization": "Bearer " + TOKEN}


def regional():
    # Synthetic format fixture, not a claim about actual public holidays.
    return {region: {"division": region, "events": [
        {"date": f"2027-01-0{i+1}", "title": "<not rendered>", "notes": "", "bunting": False},
        {"date": f"2028-12-2{i+1}", "title": "Synthetic closure"},
        {"date": f"2027-01-0{i+1}", "title": "Duplicate date"},
    ]} for i,region in enumerate(REGIONS)}


class CalendarTests(unittest.TestCase):
    def test_region_selection_and_no_event_text(self):
        for i,region in enumerate(REGIONS):
            result=preview_calendar(HolidayPreview(format=region,first_year=2027,last_year=2028,source=json.dumps(regional())))
            self.assertEqual(result["dates"],[f"2027-01-0{i+1}",f"2028-12-2{i+1}"])
            self.assertEqual(result["count"],2)
            self.assertNotIn("title",json.dumps(result))
            self.assertNotIn("Synthetic closure",json.dumps(result))

    def test_generic_csv_and_bounds(self):
        result=preview_calendar(HolidayPreview(format="date-csv",first_year=2027,last_year=2028,source="\ufeffdate\r\n2027-02-03\r\n2027-02-03\r\n2026-12-01\r\n"))
        self.assertEqual(result["dates"],["2027-02-03"])
        self.assertEqual(result["missing_years"],[2028])
        for raw in ("date,name\n2027-01-01,test\n","date\n2027-02-29\n","date\n2027-01-01,other\n","date\n2027-01-01\n\n","date\n","date\n2026-01-01\n","date\n2027-01-01\x00\n","date\n"+("2027-01-01\n"*1001)):
            with self.subTest(source=raw[:40]),self.assertRaises(ValueError):
                preview_calendar(HolidayPreview(format="date-csv",first_year=2027,last_year=2027,source=raw))
        days=[date(2027,1,1)+timedelta(days=i) for i in range(101)]
        with self.assertRaises(ValueError):
            preview_calendar(HolidayPreview(format="date-csv",first_year=2027,last_year=2027,source="date\n"+"\n".join(d.isoformat() for d in days)))
        for data in ({"first_year":2027,"last_year":2032},{"first_year":2028,"last_year":2027},{"first_year":1999,"last_year":2000}):
            with self.assertRaises(ValidationError):HolidayPreview(format="date-csv",source="date\n2027-01-01\n",**data)

    def test_regional_format_missing_year_and_malformed(self):
        for bad in ("{}",'{"scotland":{},"scotland":{}}',"["*1100+"0"+"]"*1100):
            with self.assertRaises(ValueError):preview_calendar(HolidayPreview(format="scotland",first_year=2027,last_year=2027,source=bad))
        for value in ("wrong-region","bad-date","missing-year","oversized-events"):
            data=regional()
            if value=="wrong-region":data["scotland"]["division"]="northern-ireland"
            elif value=="bad-date":data["scotland"]["events"][0]["date"]="2027-01-01)Hangup()"
            elif value=="missing-year":data["scotland"]["events"]=data["scotland"]["events"][:1]
            else:data["scotland"]["events"]*=1000
            with self.subTest(value=value),self.assertRaises(ValueError):
                preview_calendar(HolidayPreview(format="scotland",first_year=2027,last_year=2028,source=json.dumps(data)))

    def test_admin_preview_does_not_mutate_and_dates_render(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);store=Store(root/"state",root/"generated")
            with TestClient(create_app(store,TOKEN,Network())) as client:
                body={"format":"date-csv","first_year":2027,"last_year":2027,"source":"date\n2027-02-03\n"}
                route="/api/holidays/preview"
                self.assertEqual(client.post(route,json=body).status_code,401)
                account={"username":"operator-test","display_name":"Operator","role":"operator","extension":"","password":"operator-fixture-password"}
                self.assertEqual(client.post("/api/accounts",headers=AUTH,json={"create":True,"account":account}).status_code,200)
                login=client.post("/api/session/login",json={"username":account["username"],"password":account["password"]}).json()
                self.assertEqual(client.post(route,headers={"Authorization":"Bearer "+login["token"]},json=body).status_code,403)
                before=store.read()[0];audit=store.audit_log()
                res=client.post(route,headers=AUTH,json=body)
                self.assertEqual(res.status_code,200,res.text)
                self.assertEqual(store.read()[0],before)
                self.assertEqual(store.audit_log(),audit)
                self.assertEqual(res.headers["Cache-Control"],"no-store")
                self.assertEqual(client.post(route,headers={**AUTH,"Content-Length":"512001"},json=body).status_code,413)
                config=Configuration.model_validate({"extensions":[{"number":"100","name":"Phone","password":"x"*24}],
                    "business_hours":[{"number":"200","name":"Schedule","closed_dates":res.json()["dates"],"open_destination":"100","closed_destination":"100"}]})
                dial=render(config,Network())["extensions.conf"]
                self.assertIn('"${PBX_LOCAL_DATE}"="2027-02-03"',dial)


if __name__=="__main__":unittest.main()
