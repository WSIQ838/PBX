"""Assigned-user calendar isolation and safe tentative UTC export."""
from datetime import datetime,timezone
from pathlib import Path
import sys
import tempfile
import unittest
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"backend"))
from config import Configuration,Network
from main import create_app
from store import Store
from conference_calendar import upcoming,calendar,RepeatBookings,repeat_preview,CalendarBookingImport,calendar_import_preview
from fastapi.testclient import TestClient
TOKEN="calendar-test-"+"x"*40
H={"Authorization":"Bearer "+TOKEN}
PASSWORD="calendar-test-account-password"


class CalendarTests(unittest.TestCase):
    def test_cross_room_conflict_flags_and_optional_exclusive_booking(self):
        from copy import deepcopy
        from pydantic import ValidationError
        data={"extensions":[{"number":n,"name":n,"password":"synthetic-phone-password"} for n in ("101","102","103")],
              "conferences":[
                 {"number":"201","name":"First","pin":"987654","access_mode":"members-only","members":["101","102"],"booking_only":True,
                  "join_timezone":"UTC","bookings":[{"start":"2090-02-15T09:00","end":"2090-02-15T11:00"}]},
                 {"number":"202","name":"Second","pin":"987655","access_mode":"members-only","members":["101","103"],"booking_only":True,
                  "join_timezone":"America/Los_Angeles","bookings":[{"start":"2090-02-15T02:00","end":"2090-02-15T04:00"}]},
              ]}
        cfg=Configuration.model_validate(data)
        rows=upcoming(cfg,"101",now=0)
        self.assertEqual([x["conflict"] for x in rows],[True,True])
        self.assertEqual([x["conflict"] for x in upcoming(cfg,"102",now=0)],[False])
        self.assertEqual([x["conflict"] for x in upcoming(cfg,"103",now=0)],[False])
        exported=calendar(rows,"fixture-namespace",now=0)
        self.assertIn(b"overlaps another",exported.replace(b"\r\n ",b""))
        self.assertNotIn(b"987654",exported)
        for i in (0,1):
            bad=deepcopy(data);bad["conferences"][i]["exclusive_bookings"]=True
            with self.assertRaises(ValidationError):Configuration.model_validate(bad)
        boundary=deepcopy(data);boundary["conferences"][0]["exclusive_bookings"]=True
        boundary["conferences"][1]["bookings"]=[{"start":"2090-02-15T03:00","end":"2090-02-15T04:00"}]
        valid=Configuration.model_validate(boundary)
        self.assertEqual([x["conflict"] for x in upcoming(valid,"101",now=0)],[False,False])
        independent=deepcopy(data);independent["conferences"][0]["exclusive_bookings"]=True
        independent["conferences"][1]["members"]=["103"]
        Configuration.model_validate(independent)
        bad=deepcopy(data);bad["conferences"][0].update(booking_only=False,bookings=[],exclusive_bookings=True)
        with self.assertRaises(ValidationError):Configuration.model_validate(bad)

    def test_repeated_booking_preview_dst_overlap_and_bounds(self):
        base={"first":{"start":"2027-03-07T09:00","end":"2027-03-07T10:00"},
              "timezone":"America/Los_Angeles","count":3,"every_weeks":1}
        result=repeat_preview(RepeatBookings.model_validate(base))
        self.assertEqual(result["added"],3)
        self.assertEqual([x["start"] for x in result["bookings"]],["2027-03-07T09:00","2027-03-14T09:00","2027-03-21T09:00"])
        first,second,third=result["bookings"]
        self.assertEqual(second["utc_start"]-first["utc_start"],7*86400-3600)
        self.assertEqual(third["utc_start"]-second["utc_start"],7*86400)
        existing=[{"start":first["start"],"end":first["end"]}]
        self.assertEqual(repeat_preview(RepeatBookings.model_validate({**base,"existing":existing}))["added"],2)
        for data in (
            {**base,"first":{"start":"2027-03-07T02:30","end":"2027-03-07T03:30"}},
            {**base,"first":{"start":"2027-10-31T01:30","end":"2027-10-31T03:00"}},
            {**base,"existing":[{"start":"2027-03-14T09:30","end":"2027-03-14T10:30"}]},
            {**base,"count":24,"existing":[{"start":"2027-03-01T09:00","end":"2027-03-01T10:00"}]},
            {**base,"timezone":"Not/AZone"},
            {**base,"first":{"start":"2099-12-28T09:00","end":"2099-12-28T10:00"}},
        ):
            with self.assertRaises(ValueError):repeat_preview(RepeatBookings.model_validate(data))
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);store=Store(root/"state",root/"generated")
            with TestClient(create_app(store,TOKEN,Network())) as client:
                path="/api/conference-bookings/preview-repeat"
                self.assertEqual(client.post(path,json=base).status_code,401)
                response=client.post(path,headers=H,json=base)
                self.assertEqual(response.status_code,200,response.text)
                self.assertEqual(response.json(),result)
                self.assertEqual(store.read()[0],0)
                self.assertEqual(client.post(path,headers=H,json={**base,"count":25}).status_code,422)

    def test_calendar_import_exact_conversion_and_guards(self):
        def epoch(s):return int(datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp())
        def window(start,end):return {"start":epoch(start),"end":epoch(end)}
        first=window("2027-01-15T17:00","2027-01-15T18:00")
        second=window("2027-01-15T18:00","2027-01-15T19:00")
        base={"timezone":"America/Los_Angeles","windows":[second,first,first]}
        result=calendar_import_preview(CalendarBookingImport.model_validate(base))
        self.assertEqual(result["added"],2)
        self.assertEqual([r["start"] for r in result["bookings"]],["2027-01-15T09:00","2027-01-15T10:00"])
        self.assertEqual([r["utc_start"] for r in result["bookings"]],[first["start"],second["start"]])
        existing=[{"start":"2027-01-15T09:00","end":"2027-01-15T10:00"}]
        self.assertEqual(calendar_import_preview(CalendarBookingImport.model_validate({**base,"existing":existing}))["added"],1)
        for data in (
            {**base,"timezone":"Not/AZone"},
            {**base,"windows":[window("2027-11-07T08:30","2027-11-07T10:30")]},
            {**base,"windows":[{**first,"start":first["start"]+1}]},
            {**base,"windows":[{**first,"end":first["start"]}]},
            {**base,"windows":[{**first,"end":first["start"]+7*86400+60}]},
            {**base,"windows":[first,window("2027-01-15T17:30","2027-01-15T18:30")]},
            {**base,"existing":existing*2},
            {**base,"windows":[{**first,"summary":"Private metadata"}]},
            {**base,"windows":[{**first,"start":str(first["start"])}]},
            {**base,"windows":[first]*25},
            {**base,"existing":[{"start":f"2027-02-{d:02}T09:00","end":f"2027-02-{d:02}T10:00"} for d in range(1,24)]},
        ):
            with self.assertRaises(ValueError):calendar_import_preview(CalendarBookingImport.model_validate(data))

    def test_materialized_utc_calendar_across_dst(self):
        anchor=int(datetime(2027,3,7,17,tzinfo=timezone.utc).timestamp())
        windows=[{"start":anchor+i*604800,"end":anchor+i*604800+3600} for i in range(3)]
        body={"timezone":"America/Los_Angeles","windows":windows}
        result=calendar_import_preview(CalendarBookingImport.model_validate(body))
        self.assertEqual([b["start"] for b in result["bookings"]],
                         ["2027-03-07T09:00","2027-03-14T10:00","2027-03-21T10:00"])
        self.assertEqual([b["utc_start"] for b in result["bookings"]],[w["start"] for w in windows])
        self.assertEqual(result["added"],3)
        already=[{"start":b["start"],"end":b["end"]} for b in result["bookings"]]
        self.assertEqual(calendar_import_preview(CalendarBookingImport.model_validate({**body,"existing":already}))["added"],0)

    def test_calendar_import_preview_admin_only_and_no_writes(self):
        base={"timezone":"America/Los_Angeles","windows":[{"start":1798794000,"end":1798797600}]}
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);store=Store(root/"state",root/"generated")
            with TestClient(create_app(store,TOKEN,Network())) as client:
                path="/api/conference-bookings/preview-calendar"
                self.assertEqual(client.post(path,json=base).status_code,401)
                response=client.post(path,headers=H,json=base)
                self.assertEqual(response.status_code,200,response.text)
                self.assertEqual(response.json(),calendar_import_preview(CalendarBookingImport.model_validate(base)))
                self.assertEqual(store.read()[0],0)
                self.assertEqual(client.post(path,headers=H,json={**base,"summary":"private"}).status_code,422)
                self.assertEqual(client.post(path,headers=H,json={**base,"summary":"x"*8192}).status_code,413)
                cfg={"extensions":[{"number":"101","name":"Lab","password":"synthetic-phone-password"}]}
                self.assertEqual(client.put("/api/state",headers=H,json={"revision":0,"config":cfg}).status_code,200)
                for role in ("user","operator"):
                    account={"username":"calendar-"+role,"display_name":"Calendar fixture","role":role,"password":PASSWORD}
                    if role=="user":account["extension"]="101"
                    self.assertEqual(client.post("/api/accounts",headers=H,json={"create":True,"account":account}).status_code,200)
                    login=client.post("/api/session/login",json={"username":account["username"],"password":PASSWORD}).json()
                    self.assertEqual(client.post(path,headers={"Authorization":"Bearer "+login["token"]},json=base).status_code,403)
                self.assertEqual(store.read()[0],1)
                self.assertEqual(store.read()[1].conferences,[])

    def test_scoped_utc_and_export(self):
        cfg={"extensions":[{"number":n,"name":n,"password":"synthetic-phone-password"} for n in ("101","102","103")],
             "conferences":[{"number":"201","name":"Private booked meeting","pin":"987654","access_mode":"members-only",
                "members":["101","102"],"hosts":["101"],"host_pin":"123456","booking_only":True,"join_timezone":"UTC",
                "bookings":[{"start":"2090-02-15T09:00","end":"2090-02-15T11:00"}]},
                {"number":"202","name":"Other room","pin":"998877","access_mode":"members-only","members":["103"],
                 "booking_only":True,"join_timezone":"UTC","bookings":[{"start":"2090-02-15T10:00","end":"2090-02-15T12:00"}]}]}
        c=Configuration.model_validate(cfg)
        rows=upcoming(c,"101",now=0)
        self.assertEqual([r["number"] for r in rows],["201"])
        self.assertEqual(rows[0]["role"],"host")
        self.assertEqual(upcoming(c,"101",now=rows[0]["end"]),[])
        body=calendar(rows,"fixture-namespace",now=0)
        self.assertNotEqual(body,calendar(rows,"another-namespace",now=0))
        self.assertIn(b"DTSTART:20900215T090000Z",body)
        self.assertIn(b"STATUS:TENTATIVE",body)
        self.assertNotIn(b"987654",body)
        self.assertTrue(all(len(line)<=75 for line in body.split(b"\r\n")))
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);store=Store(root/"state",root/"generated")
            with TestClient(create_app(store,TOKEN,Network())) as client:
                self.assertEqual(client.put("/api/state",headers=H,json={"revision":0,"config":cfg}).status_code,200)
                self.assertEqual(client.get("/api/portal/conference-bookings.ics",headers=H).status_code,403)
                for ext,role in (("101","host"),("102","participant"),("103","participant")):
                    account={"username":"member-"+ext,"display_name":"Member","role":"user","extension":ext,"password":PASSWORD}
                    self.assertEqual(client.post("/api/accounts",headers=H,json={"create":True,"account":account}).status_code,200)
                    login=client.post("/api/session/login",json={"username":account["username"],"password":PASSWORD}).json()
                    h={"Authorization":"Bearer "+login["token"]}
                    portal=client.get("/api/portal",headers=h).json()
                    expected="201" if ext!="103" else "202"
                    self.assertEqual([x["number"] for x in portal["conference_bookings"]],[expected])
                    self.assertEqual(portal["conference_bookings"][0]["role"],role)
                    response=client.get("/api/portal/conference-bookings.ics",headers=h)
                    self.assertEqual(response.status_code,200)
                    self.assertIn(("extension "+expected).encode(),response.content)
                    self.assertNotIn(b"123456",response.content)
                    self.assertNotIn(b"987654",response.content)
                    self.assertEqual(response.headers["Cache-Control"],"no-store")
                self.assertIn("conference-calendar-export",str(store.audit_log()))
