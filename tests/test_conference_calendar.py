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
from conference_calendar import upcoming,calendar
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
