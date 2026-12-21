"""Core services, access, migration defaults and CDR regression tests."""
import csv
import io
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from config import Configuration, Network, render
from history import recent_calls, csv_report
from engine_status import engine_status
from main import create_app
from store import Store
from fastapi.testclient import TestClient
from pydantic import ValidationError

PASSWORD = "test-secret-123456789"
PIN = "815042"
DATA = {
    "extensions": [{"number": "100", "name": "Reception", "password": PASSWORD},
                   {"number": "101", "name": "Office", "password": PASSWORD}],
    "ring_groups": [{"number": "200", "name": "Reception Group", "members": ["100", "101"], "fallback": "100"}],
    "queues": [{"number": "201", "name": "Support", "members": ["101"], "fallback": "100"}],
    "mailboxes": [{"extension": "100", "pin": PIN}],
    "conferences": [{"number": "202", "name": "Meeting", "pin": PIN}],
    "auto_attendants": [{"number": "203", "name": "Main Menu", "choices": [{"digit": "1", "destination": "200"}, {"digit": "2", "destination": "201"}], "fallback": "100"}],
    "business_hours": [{"number": "204", "name": "Hours", "open_destination": "203", "closed_destination": "100"}],
}

class ServiceTests(unittest.TestCase):
    def test_existing_data_loads(self):
        cfg = Configuration.model_validate({"extensions": DATA["extensions"]})
        self.assertEqual(cfg.ring_groups, [])
        self.assertEqual(cfg.business_hours, [])

    def test_native_refer_isolated_exact_context_and_default_denial(self):
        data={"extensions":[{"number":n,"name":n,"password":PASSWORD} for n in ("101","102","103")]}
        default=render(Configuration.model_validate(data),Network())
        self.assertEqual(default["pjsip.conf"].count("allow_transfer=no"),3)
        self.assertNotIn("pbx-native-refer",default["extensions.conf"])
        data["extensions"][0]["native_refer"]=True
        cfg=Configuration.model_validate(data)
        files=render(cfg,Network())
        self.assertEqual(files["pjsip.conf"].count("allow_transfer=yes"),1)
        self.assertEqual(files["pjsip.conf"].count("allow_transfer=no"),2)
        self.assertEqual(files["pjsip.conf"].count("set_var=TRANSFER_CONTEXT=pbx-native-refer"),3)
        scope=files["extensions.conf"].split("[pbx-native-refer]\n",1)[1]
        self.assertEqual([x.split(",")[0] for x in scope.splitlines() if x.startswith("exten => ")],
                         ["exten => 101","exten => 102","exten => 103","exten => s"])
        self.assertNotIn("include",scope)
        self.assertNotIn("external_replaces",scope)
        self.assertNotIn("*43",files["extensions.conf"])
        self.assertIn("Dial(PJSIP/103,25,i)",scope)
        self.assertTrue(cfg.redacted()["extensions"][0]["native_refer"])

    def test_native_refer_refuses_mixed_routing_and_features(self):
        base={"extensions":[{"number":n,"name":n,"password":PASSWORD,"native_refer":n=="101"} for n in ("101","102","103")]}
        for mutate in (
            lambda d:d["extensions"].pop(),
            lambda d:d["extensions"][1].update(internal_transfer=True),
            lambda d:d["extensions"][1].update(pickup_group=1),
            lambda d:d.update(ring_groups=[{"number":"200","name":"Group","members":["101"]}]),
            lambda d:d.update(mailboxes=[{"extension":"101","pin":PIN}]),
            lambda d:d.update(active_call_members=["101","102"]),
            lambda d:d.update(trunk={"host":"127.0.0.1","mode":"ip","source_ips":["127.0.0.1/32"],"caller_id":"+12025550101"}),
            lambda d:d.update(parking={"members":["101","102"],"fallback":"101"}),
        ):
            candidate=deepcopy(base);mutate(candidate)
            with self.assertRaises(ValidationError):Configuration.model_validate(candidate)

    def test_generated_services(self):
        files = render(Configuration.model_validate(DATA), Network())
        dial = files["extensions.conf"]
        for phrase in ("Dial(PJSIP/100&PJSIP/101,25)", "Queue(q-201,r,,,90)",
                       "VoiceMail(100@pbx,u)", "VoiceMailMain(100@pbx)",
                       "ConfBridge(202,bridge-202,user-202)", "Read(PBX_CHOICE,beep,1,,1,8)",
                       "GotoIfTime(09:00-17:00,mon-fri,*,*,America/Los_Angeles?pbx-destinations,203,1)",
                       "GotoIf($[\"${PBX_CHOICE}\"=\"1\"]?pbx-destinations,200,1)",
                       "exten => 204,1,Goto(pbx-destinations,204,1)"):
            self.assertIn(phrase, dial)
        self.assertIn("100 => "+PIN+",Reception", files["voicemail.conf"])
        self.assertIn("member => PJSIP/101", files["queues.conf"])
        self.assertIn("pin="+PIN, files["confbridge.conf"])
        self.assertIn("mailboxes=100@pbx", files["pjsip.conf"])
        self.assertNotIn("exten => _", dial)
        self.assertNotIn("exten => 911", dial)

    def test_us_observed_holiday_policy_and_year_boundary(self):
        from config import US_OBSERVED_WINDOWS,DAYS,MONTHS
        from datetime import date,timedelta
        def hits(year):
            result=[]
            day=date(year,1,1)
            while day.year==year:
                for weekday,monthdays,month in US_OBSERVED_WINDOWS:
                    lo,_,hi=monthdays.partition("-")
                    if (MONTHS[day.month-1]==month and int(lo)<=day.day<=int(hi or lo)
                        and ((weekday=="mon-fri" and day.weekday()<5) or DAYS[day.weekday()]==weekday)):
                        result.append(day.isoformat());break
                day+=timedelta(days=1)
            return result
        self.assertEqual(hits(2026),["2026-"+x for x in ("01-01","01-19","02-16","05-25","06-19","07-03","09-07","10-12","11-11","11-26","12-25")])
        self.assertEqual(hits(2027),["2027-"+x for x in ("01-01","01-18","02-15","05-31","06-18","07-05","09-06","10-11","11-11","11-25","12-24","12-31")])
        self.assertEqual(hits(2028),["2028-"+x for x in ("01-17","02-21","05-29","06-19","07-04","09-04","10-09","11-10","11-23","12-25")])
        self.assertIn("2029-01-01",hits(2029))
        data=deepcopy(DATA)
        self.assertNotIn("GotoIfTime(*,fri,31,dec",render(Configuration.model_validate(data),Network())["extensions.conf"])
        data["business_hours"][0]["holiday_calendar"]="us-federal-observed"
        dial=render(Configuration.model_validate(data),Network())["extensions.conf"]
        check="GotoIfTime(*,fri,31,dec,America/Los_Angeles?pbx-destinations,100,1)"
        self.assertIn(check,dial)
        self.assertLess(dial.index(check),dial.index("GotoIfTime(09:00-17:00,mon-fri"))
        data["business_hours"][0]["holiday_calendar"]="anything-else"
        with self.assertRaises(ValidationError):Configuration.model_validate(data)

    def test_conference_participant_controls_and_session_limit(self):
        data=deepcopy(DATA)
        room=data["conferences"][0]
        room.update(participant_controls=True,join_muted=True,session_limit_minutes=45)
        files=render(Configuration.model_validate(data),Network())
        self.assertIn("ConfBridge(202,bridge-202,user-202,menu-202)",files["extensions.conf"])
        conf=files["confbridge.conf"]
        for value in ("startmuted=yes","timeout=2700","admin=no","marked=no","dtmf_passthrough=no",
                      "text_messaging=no","[menu-202]","*1=toggle_mute","*2=participant_count","*0=leave_conference"):
            self.assertIn(value,conf)
        self.assertNotIn("admin_toggle",conf)
        self.assertNotIn("dialplan_exec",conf)
        room["participant_controls"]=False
        with self.assertRaises(ValidationError):
            Configuration.model_validate(data)
        room.update(join_muted=False,session_limit_minutes=241)
        with self.assertRaises(ValidationError):
            Configuration.model_validate(data)
        room["session_limit_minutes"]=0
        files=render(Configuration.model_validate(data),Network())
        self.assertIn("ConfBridge(202,bridge-202,user-202)",files["extensions.conf"])
        self.assertNotIn("[menu-202]",files["confbridge.conf"])
        self.assertIn("timeout=0",files["confbridge.conf"])

    def test_private_conference_scope(self):
        data=deepcopy(DATA)
        data["conferences"][0].update(access_mode="members-only",members=["100"],participant_controls=True)
        cfg=Configuration.model_validate(data)
        dial=render(cfg,Network())["extensions.conf"]
        def section(name):return dial.split("["+name+"]\n",1)[1].split("\n[",1)[0]
        self.assertIn("exten => 202,1,Answer()\n same => n,ConfBridge(202,bridge-202,user-202,menu-202)",section("phone-100"))
        self.assertIn("exten => 202,1,Hangup(21)",section("phone-101"))
        self.assertIn("exten => 202,1,Hangup(21)",section("pbx-destinations"))
        self.assertNotIn("ConfBridge(202",section("pbx-destinations"))
        self.assertIn("include => pbx-destinations",section("pbx-internal-transfer"))
        self.assertEqual(dial.count("ConfBridge(202"),1)
        for bad in ([],["999"],["100","100"]):
            altered=deepcopy(data);altered["conferences"][0]["members"]=bad
            with self.assertRaises(ValidationError):Configuration.model_validate(altered)
        altered=deepcopy(data);altered["conferences"][0]["access_mode"]="pin"
        with self.assertRaises(ValidationError):Configuration.model_validate(altered)

    def test_hosted_conference_admission_lifecycle_and_redaction(self):
        data=deepcopy(DATA)
        room=data["conferences"][0]
        room.update(access_mode="members-only", members=["100","101"], hosts=["100"],
                    host_pin="976431", participant_controls=True, join_muted=True,
                    join_window_enabled=True, join_start="22:00", join_end="06:00", session_limit_minutes=30)
        cfg=Configuration.model_validate(data).with_secrets(Configuration())
        files=render(cfg,Network())
        dial,conf=files["extensions.conf"],files["confbridge.conf"]
        def section(text,name):return text.split("["+name+"]\n",1)[1].split("\n[",1)[0]
        for extension,role in (("100","host"),("101","user")):
            phone=section(dial,"phone-"+extension)
            self.assertIn("exten => 202,1,GotoIfTime(22:00-23:59,mon-fri,*,*,America/Los_Angeles?admit)",phone)
            self.assertIn("GotoIfTime(00:00-06:00,tue-sat,*,*,America/Los_Angeles?admit)",phone)
            self.assertIn("same => n,Hangup(21)\n same => n(admit),Answer()",phone)
            self.assertIn(f"ConfBridge(202,bridge-202,{role}-202,menu-202)",phone)
        self.assertIn("exten => 202,1,Hangup(21)",section(dial,"pbx-destinations"))
        user=section(conf,"user-202");host=section(conf,"host-202")
        for line in ("pin="+PIN,"marked=no","wait_marked=yes","end_marked=yes","end_marked_any=no","startmuted=yes","timeout=1800"):
            self.assertIn(line,user)
        for line in ("pin=976431","marked=yes","wait_marked=no","end_marked=no","admin=no","startmuted=no","timeout=1800"):
            self.assertIn(line,host)
        self.assertNotIn("admin=yes",conf)
        redacted=cfg.redacted()
        self.assertNotIn("976431",str(redacted))
        self.assertEqual(Configuration.model_validate(redacted).with_secrets(cfg).conferences[0].host_pin,"976431")
        with self.assertRaises(ValueError):render(Configuration.model_validate(redacted),Network())
        redacted["conferences"][0]["hosts"]=[]
        self.assertEqual(Configuration.model_validate(redacted).with_secrets(cfg).conferences[0].host_pin,"")
        redacted["conferences"][0]["hosts"]=["100"]
        with self.assertRaises(ValueError):Configuration.model_validate(redacted).with_secrets(Configuration())
        for field,value in (("hosts",["999"]),("hosts",["100","100"]),("host_pin",PIN),("host_pin","123456\n[evil]"),
                            ("join_timezone","invalid/zone"),("join_start","24:00"),("join_end","22:00")):
            bad=deepcopy(data);bad["conferences"][0][field]=value
            with self.subTest(field=field,value=value),self.assertRaises(ValidationError):Configuration.model_validate(bad)
        bad=deepcopy(DATA);bad["conferences"][0]["join_window_enabled"]=True
        with self.assertRaises(ValidationError):Configuration.model_validate(bad)

    def test_one_off_conference_bookings_exact_utc_and_scope(self):
        from datetime import datetime,timezone
        data=deepcopy(DATA)
        room=data["conferences"][0]
        room.update(access_mode="members-only",members=["100","101"],hosts=["100"],host_pin="976431",
                    booking_only=True,join_timezone="America/Los_Angeles",bookings=[
                        {"start":"2027-02-15T09:00","end":"2027-02-15T11:00"},
                        {"start":"2027-07-15T09:00","end":"2027-07-15T11:00"}])
        cfg=Configuration.model_validate(data)
        files=render(cfg,Network())["extensions.conf"]
        epoch=lambda m,d,h:int(datetime(2027,m,d,h,tzinfo=timezone.utc).timestamp())
        for extension in ("100","101"):
            phone=files.split("[phone-"+extension+"]",1)[1].split("\n[",1)[0]
            self.assertIn("exten => 202,1,Set(PBX_BOOKING_NOW=${EPOCH})",phone)
            for start,end in ((epoch(2,15,17),epoch(2,15,19)),(epoch(7,15,16),epoch(7,15,18))):
                self.assertIn(f"GotoIf($[${{PBX_BOOKING_NOW}}>={start} & ${{PBX_BOOKING_NOW}}<{end}]?admit)",phone)
            self.assertIn("Hangup(21)\n same => n(admit),Answer()",phone)
        self.assertIn("exten => 202,1,Hangup(21)",files.split("[pbx-destinations]",1)[1])
        for edits in (
            {"join_window_enabled":True},{"booking_only":False},{"bookings":[]},
            {"bookings":[{"start":"2027-03-14T02:30","end":"2027-03-14T04:00"}]},
            {"bookings":[{"start":"2027-11-07T01:15","end":"2027-11-07T03:00"}]},
            {"bookings":[{"start":"2027-02-15T11:00","end":"2027-02-15T09:00"}]},
            {"bookings":[{"start":"2027-02-15T09:00","end":"2027-02-25T09:00"}]},
            {"bookings":[{"start":"2027-02-15T09:00","end":"2027-02-15T11:00"},{"start":"2027-02-15T10:00","end":"2027-02-15T12:00"}]},
            {"access_mode":"pin","members":[],"hosts":[],"host_pin":""}
        ):
            bad=deepcopy(data);bad["conferences"][0].update(edits)
            with self.subTest(edits=edits),self.assertRaises(ValidationError):Configuration.model_validate(bad)

    def test_private_conference_route_rejection(self):
        data=deepcopy(DATA);data["conferences"][0].update(access_mode="members-only",members=["100"])
        for target in ("choice","fallback","schedule","inbound"):
            altered=deepcopy(data)
            if target=="choice":altered["auto_attendants"][0]["choices"][0]["destination"]="202"
            elif target=="fallback":altered["auto_attendants"][0]["fallback"]="202"
            elif target=="schedule":altered["business_hours"][0]["open_destination"]="202"
            else:
                altered["trunk"]={"mode":"ip","host":"sip.example.invalid","source_ips":["8.8.8.8/32"],"caller_id":"+12025550101"}
                altered["inbound"]=[{"did":"+12025550101","extension":"202"}]
            with self.assertRaisesRegex(ValidationError,"Members-only conferences"):Configuration.model_validate(altered)

    def test_overnight_and_date_closure_precedence(self):
        data=deepcopy(DATA)
        hours=data["business_hours"][0]
        hours.update(start="22:00",end="06:00",weekdays="mon-fri",closed_dates=["2028-02-29","2027-12-25"])
        cfg=Configuration.model_validate(data)
        self.assertEqual(cfg.business_hours[0].closed_dates,["2027-12-25","2028-02-29"])
        self.assertEqual(cfg.business_hours[0].time_windows(),[("22:00","23:59","mon-fri"),("00:00","06:00","tue-sat")])
        dial=render(cfg,Network())["extensions.conf"]
        date_check='GotoIf($["${PBX_LOCAL_DATE}"="2027-12-25"]?pbx-destinations,100,1)'
        night='GotoIfTime(22:00-23:59,mon-fri,*,*,America/Los_Angeles?pbx-destinations,203,1)'
        morning='GotoIfTime(00:00-06:00,tue-sat,*,*,America/Los_Angeles?pbx-destinations,203,1)'
        self.assertIn('Set(PBX_LOCAL_DATE=${STRFTIME(${EPOCH},America/Los_Angeles,%Y-%m-%d)})',dial)
        self.assertLess(dial.index(date_check),dial.index(night))
        self.assertLess(dial.index(night),dial.index(morning))
        for days,shift in [("mon-sat","tue-sun"),("sat-sun","sun-mon"),("sun-sat","sun-sat")]:
            hours["weekdays"]=days
            self.assertEqual(Configuration.model_validate(data).business_hours[0].time_windows()[1][2],shift)

    def test_custom_daily_shifts_and_annual_closure(self):
        data=deepcopy(DATA)
        hours=data["business_hours"][0]
        shifts=[{"days":["mon","wed"],"start":"09:00","end":"12:00"},
                {"days":["mon"],"start":"13:00","end":"17:00"},
                {"days":["sun"],"start":"22:00","end":"06:00"}]
        hours.update(schedule_mode="custom",shifts=shifts,closed_dates=["2027-01-05"],annual_closures=["12-25","02-29"])
        cfg=Configuration.model_validate(data)
        self.assertEqual(cfg.business_hours[0].time_windows(),[("09:00","12:00","mon"),("09:00","12:00","wed"),
                         ("13:00","17:00","mon"),("22:00","23:59","sun"),("00:00","06:00","mon")])
        dial=render(cfg,Network())["extensions.conf"]
        date_check='GotoIf($["${PBX_LOCAL_DATE}"="2027-01-05"]?pbx-destinations,100,1)'
        annual_check='GotoIf($["${PBX_LOCAL_DATE:5}"="12-25"]?pbx-destinations,100,1)'
        first_window='GotoIfTime(09:00-12:00,mon,*,*,America/Los_Angeles?pbx-destinations,203,1)'
        self.assertLess(dial.index(date_check),dial.index(first_window))
        self.assertLess(dial.index(annual_check),dial.index(first_window))
        self.assertIn("GotoIfTime(00:00-06:00,mon,*,*,America/Los_Angeles?pbx-destinations,203,1)",dial)
        self.assertNotIn("GotoIfTime(09:00-17:00,mon-fri",dial)
        hours["shifts"]=[]
        dial=render(Configuration.model_validate(data),Network())["extensions.conf"]
        self.assertNotIn("GotoIfTime(",dial)
        hours.update(schedule_mode="standard",shifts=shifts)
        dial=render(Configuration.model_validate(data),Network())["extensions.conf"]
        self.assertIn("GotoIfTime(09:00-17:00,mon-fri",dial)

    def test_recurring_weekday_closures(self):
        data=deepcopy(DATA)
        rules=["11 thu 4","05 mon last","01 mon 3","02 sun last","02 mon last"]
        data["business_hours"][0]["recurring_closures"]=rules
        cfg=Configuration.model_validate(data)
        self.assertEqual(cfg.business_hours[0].recurring_closures,sorted(rules))
        dial=render(cfg,Network())["extensions.conf"]
        regular="GotoIfTime(09:00-17:00,mon-fri,*,*,America/Los_Angeles?pbx-destinations,203,1)"
        for phrase in ("GotoIfTime(*,thu,22-28,nov,America/Los_Angeles?pbx-destinations,100,1)",
                       "GotoIfTime(*,mon,25-31,may,America/Los_Angeles?pbx-destinations,100,1)",
                       "GotoIfTime(*,mon,15-21,jan,America/Los_Angeles?pbx-destinations,100,1)",
                       "GotoIfTime(*,sun,23-29,feb,America/Los_Angeles?pbx-destinations,100,1)",
                       'GotoIf($["${PBX_LOCAL_DATE:5}"="02-22" & "${PBX_LOCAL_WEEKDAY}"="0" & ${PBX_NON_LEAP}=1]?pbx-destinations,100,1)',
                       'GotoIf($["${PBX_LOCAL_DATE:5}"="02-22" & "${PBX_LOCAL_WEEKDAY}"="1" & ${PBX_NON_LEAP}=1]?pbx-destinations,100,1)'):
            self.assertLess(dial.index(phrase),dial.index(regular))
        self.assertIn("${PBX_LOCAL_DATE:0:4} % 400 != 0",dial)
        # Sanity check the special 22 February calendar logic across a Gregorian cycle.
        from calendar import monthrange,isleap
        from datetime import date
        for year in range(2000,2400):
            last=monthrange(year,2)[1]
            for weekday in range(7):
                expected=max(day for day in range(1,last+1) if date(year,2,day).weekday()==weekday)
                matches=[day for day in range(22,last+1) if date(year,2,day).weekday()==weekday and (day>=23 or not isleap(year))]
                self.assertEqual(matches,[expected])

    def test_invalid_recurring_closures(self):
        for rules in [["00 mon 1"],["13 sun last"],["02 mon 5"],["02 mon 1?Hangup()"],["02 MON 1"],["02 mon 1","02 mon 1"],["02 mon last "]]:
            data=deepcopy(DATA)
            data["business_hours"][0]["recurring_closures"]=rules
            with self.subTest(rules=rules),self.assertRaises(ValidationError):
                Configuration.model_validate(data)

    def test_invalid_custom_shifts_and_annual_dates(self):
        for field,value in [
            ("annual_closures",["02-30"]),("annual_closures",["12-25","12-25"]),
            ("shifts",[{"days":[],"start":"09:00","end":"17:00"}]),
            ("shifts",[{"days":["mon","mon"],"start":"09:00","end":"17:00"}]),
            ("shifts",[{"days":["*"],"start":"09:00","end":"17:00"}]),
            ("shifts",[{"days":["mon"],"start":"09:00","end":"09:00"}]),
            ("schedule_mode","anything"),
        ]:
            data=deepcopy(DATA);data["business_hours"][0][field]=value
            with self.subTest(field=field,value=value),self.assertRaises(ValidationError):
                Configuration.model_validate(data)

    def test_parking_and_pickup_are_scoped(self):
        data=deepcopy(DATA)
        data["extensions"].append({"number":"102","name":"Other","password":PASSWORD})
        data["extensions"][0]["pickup_group"]=3
        data["extensions"][1]["pickup_group"]=3
        data["parking"]={"members":["100","101"],"timeout":60,"fallback":"100"}
        files=render(Configuration.model_validate(data),Network())
        d=files["extensions.conf"]
        phone100=d.split("[phone-100]")[1].split("[phone-101]")[0]
        phone102=d.split("[phone-102]")[1].split("[from-carrier]")[0]
        trunk=d.split("[from-carrier]")[1].split("[pbx-destinations]")[0]
        shared=d.split("[pbx-destinations]")[1]
        self.assertIn("Dial(PJSIP/101,25,kK)",phone100)
        self.assertIn("Dial(PJSIP/102,25)",phone100)
        self.assertIn("exten => 701,1,Goto(pbx-parked,701,1)",phone100)
        self.assertIn("exten => *8,1,Pickup()",phone100)
        for segment in (phone102,trunk,shared):
            self.assertNotIn("Goto(pbx-parked,",segment)
            self.assertNotIn(",kK)",segment)
            self.assertNotIn("Pickup()",segment)
        self.assertIn("call_group=3",files["pjsip.conf"])
        self.assertIn("pickup_group=3",files["pjsip.conf"])
        self.assertIn("context=pbx-parked",files["res_parking.conf"])
        self.assertIn("parkpos=701-710",files["res_parking.conf"])
        self.assertIn("parkingtime=60",files["res_parking.conf"])
        self.assertIn("comebacktoorigin=no",files["res_parking.conf"])
        self.assertIn("[pbx-parking-timeout]\nexten => s,1,Dial(PJSIP/100,25)",d)
        data["extensions"][1]["internal_transfer"]=True
        self.assertNotIn("Dial(PJSIP/101,25,kK)",render(Configuration.model_validate(data),Network())["extensions.conf"])

    def test_parking_rejects_bad_members_collision_and_mixed_pickup(self):
        data=deepcopy(DATA)
        data["parking"]={"members":["100","101"],"timeout":60,"fallback":"100"}
        valid=Configuration.model_validate(data)
        self.assertEqual(valid.parking.timeout,60)
        for field,value in [("members",["100","100"]),("members",["100","999"]),("fallback","999"),("timeout",301)]:
            invalid=deepcopy(data)
            invalid["parking"][field]=value
            with self.assertRaises(ValidationError):
                Configuration.model_validate(invalid)
        for number in ("701","700"):
            invalid=deepcopy(data)
            invalid["extensions"].append({"number":number,"name":"Reserved","password":PASSWORD})
            with self.assertRaises(ValidationError):
                Configuration.model_validate(invalid)
        data["extensions"][0]["pickup_group"]=4
        data["extensions"].append({"number":"102","name":"Other","password":PASSWORD,"pickup_group":4})
        with self.assertRaises(ValidationError):
            Configuration.model_validate(data)
        data["parking"]=None
        self.assertNotIn("Goto(pbx-parked,",render(Configuration.model_validate(data),Network())["extensions.conf"])

    def test_service_agent_transfer_is_opt_in_phone_only(self):
        data=deepcopy(DATA)
        for e in data["extensions"]:e["internal_transfer"]=True
        data["ring_groups"][0]["agent_transfer"]=True
        data["queues"][0]["agent_transfer"]=True
        data["extensions"].append({"number":"102","name":"Forward","password":PASSWORD,"forward_mode":"always","forward_to":"100"})
        files=render(Configuration.model_validate(data),Network())
        d=files["extensions.conf"]
        shared=d.split("[pbx-destinations]\n",1)[1].split("\n[",1)[0]
        self.assertIn("exten => 200,1,Set(__TRANSFER_CONTEXT=pbx-service-transfer)",shared)
        self.assertIn("Dial(PJSIP/100&PJSIP/101,25,it)",shared)
        self.assertIn("Queue(q-201,rit,,,90)",shared)
        self.assertIn("Goto(pbx-service-transfer,100,1)",shared)
        limited=d.split("[pbx-service-transfer]\n",1)[1].split("\n[",1)[0]
        self.assertIn("exten => 102,1,Goto(pbx-service-transfer,100,1)",limited)
        self.assertIn("Dial(PJSIP/100,25,i)",limited)
        self.assertNotIn("include =>",limited)
        self.assertNotIn("exten => 200,",limited)
        self.assertNotIn("exten => *",limited)
        self.assertNotIn(",it)",limited)
        self.assertNotIn(",kK)",limited)
        self.assertNotIn("allow_transfer=yes",files["pjsip.conf"])
        data["ring_groups"][0]["strategy"]="sequential"
        shared=render(Configuration.model_validate(data),Network())["extensions.conf"]
        self.assertIn("Dial(PJSIP/101,25,it)",shared)
        for item in data["ring_groups"]+data["queues"]:item["agent_transfer"]=False
        self.assertNotIn("[pbx-service-transfer]",render(Configuration.model_validate(data),Network())["extensions.conf"])

    def test_service_agent_transfer_refuses_unapproved_and_pickup(self):
        for key in ("ring_groups","queues"):
            bad=deepcopy(DATA)
            bad[key][0]["agent_transfer"]=True
            with self.assertRaises(ValidationError):Configuration.model_validate(bad)
            for e in bad["extensions"]:e["internal_transfer"]=True
            Configuration.model_validate(bad)
            bad["extensions"][1]["pickup_group"]=4
            with self.assertRaises(ValidationError):Configuration.model_validate(bad)

    def test_multiple_parking_lots_are_scoped(self):
        data=deepcopy(DATA)
        data["extensions"] += [{"number":n,"name":"Phone "+n,"password":PASSWORD} for n in ("102","103","104")]
        data["parking"]={"members":["100","101"],"timeout":60,"fallback":"100"}
        data["additional_parking"]=[{"base":720,"members":["102","103"],"timeout":75,"fallback":"103"}]
        cfg=Configuration.model_validate(data)
        self.assertEqual(sorted(cfg.parking_map()),[700,720])
        f=render(cfg,Network())
        d=f["extensions.conf"]
        def section(n):
            return d.split(f"[{n}]",1)[1].split("\n[",1)[0]
        for phone,own,other,target in (("100",701,721,"101"),("101",701,721,"100"),("102",721,701,"103"),("103",721,701,"102")):
            scoped=section("phone-"+phone)
            self.assertIn(f"exten => {own},1,Goto(",scoped)
            self.assertNotIn(f"exten => {other},",scoped)
            self.assertIn(f"Dial(PJSIP/{target},25,kK)",scoped)
            lot="default" if own==701 else "pbx-lot-720"
            self.assertIn(f"Set(__PARKINGLOT={lot})",scoped)
        for n in ("phone-104","pbx-destinations","pbx-internal-transfer"):
            self.assertNotIn("PARKINGLOT",section(n))
            self.assertNotIn("exten => 721,",section(n))
            self.assertNotIn(",kK)",section(n))
        self.assertIn("Dial(PJSIP/102,25)",section("phone-100"))
        self.assertNotIn("Dial(PJSIP/102,25,kK)",section("phone-100"))
        self.assertIn("[pbx-lot-720]\ncontext=pbx-parked-720\nparkext=720",f["res_parking.conf"])
        self.assertIn("parkpos=721-730\nparkingtime=75",f["res_parking.conf"])
        self.assertIn("comebackcontext=pbx-parking-timeout-720",f["res_parking.conf"])
        self.assertIn("Dial(PJSIP/103,25)",section("pbx-parking-timeout-720"))
        data["parking"]=None
        self.assertNotIn("Goto(pbx-parked,701",render(Configuration.model_validate(data),Network())["extensions.conf"])

    def test_parking_lots_reject_cross_scope_and_collision(self):
        data=deepcopy(DATA)
        data["extensions"] += [{"number":n,"name":"Phone "+n,"password":PASSWORD} for n in ("102","103","104")]
        data["parking"]={"members":["100","101"],"timeout":60,"fallback":"100"}
        data["additional_parking"]=[{"base":720,"members":["102","103"],"fallback":"102"}]
        for change in ("duplicate","cross-member","outside-fallback","unsupported-base","slot-conflict","pickup-cross","pickup-unassigned"):
            bad=deepcopy(data)
            lot=bad["additional_parking"][0]
            if change=="duplicate":bad["additional_parking"].append(deepcopy(lot))
            elif change=="cross-member":lot["members"]=["100","102"]
            elif change=="outside-fallback":lot["fallback"]="100"
            elif change=="unsupported-base":lot["base"]=721
            elif change=="slot-conflict":bad["extensions"].append({"number":"730","name":"Collision","password":PASSWORD})
            elif change=="pickup-cross":bad["extensions"][0]["pickup_group"]=5;bad["extensions"][2]["pickup_group"]=5
            elif change=="pickup-unassigned":bad["extensions"][4]["pickup_group"]=5;bad["extensions"][2]["pickup_group"]=5
            with self.subTest(change=change),self.assertRaises(ValidationError):
                Configuration.model_validate(bad)

    def test_queue_controls_scoped_to_active_members(self):
        data=deepcopy(DATA)
        data["queues"][0].update(agent_controls=True,max_callers=12,wrapup_seconds=15,member_penalties={"101":3})
        f=render(Configuration.model_validate(data),Network())
        q=f["queues.conf"]
        d=f["extensions.conf"]
        self.assertIn("maxlen=12",q)
        self.assertIn("wrapuptime=15",q)
        self.assertIn("member => PJSIP/101,3",q)
        self.assertIn("leavewhenempty=penalty,paused,invalid,unavailable",q)
        self.assertIn("exten => *45201,1,Answer()",d)
        self.assertIn("PauseQueueMember(q-201,PJSIP/101)",d)
        self.assertIn("UnpauseQueueMember(q-201,PJSIP/101)",d)
        self.assertIn('GotoIf($["${PQMSTATUS}"="PAUSED"]?ok)',d)
        self.assertNotIn("PauseQueueMember(q-201,PJSIP/100)",d)
        self.assertNotIn("PauseQueueMember",d.split("[from-carrier]")[1])
        data["extensions"][1]["do_not_disturb"]=True
        f=render(Configuration.model_validate(data),Network())
        self.assertNotIn("PauseQueueMember",f["extensions.conf"])
        self.assertNotIn("member => PJSIP/101",f["queues.conf"])

    def test_dynamic_queue_membership_is_opt_in_and_scoped(self):
        data=deepcopy(DATA)
        data["queues"][0].update(dynamic_membership=True,member_penalties={"101":3})
        f=render(Configuration.model_validate(data),Network())
        self.assertIn("persistentmembers=no",f["queues.conf"])
        self.assertIn("[q-201]",f["queues.conf"])
        self.assertNotIn("member => PJSIP/",f["queues.conf"])
        dial=f["extensions.conf"]
        owner=dial.split("[phone-101]")[1].split("[from-carrier]")[0]
        self.assertIn("exten => *47201,1,Answer()",owner)
        self.assertIn("AddQueueMember(q-201,PJSIP/101,3)",owner)
        self.assertIn("exten => *48201,1,Answer()",owner)
        self.assertIn("RemoveQueueMember(q-201,PJSIP/101)",owner)
        self.assertIn('GotoIf($["${AQMSTATUS}"="MEMBERALREADY"]?ok)',owner)
        self.assertNotIn("AddQueueMember",dial.split("[phone-100]")[1].split("[phone-101]")[0])
        self.assertNotIn("AddQueueMember",dial.split("[from-carrier]")[1])
        self.assertIn("Queue(q-201,r,,,90)",dial)
        data["extensions"][1]["do_not_disturb"]=True
        dial=render(Configuration.model_validate(data),Network())["extensions.conf"]
        self.assertNotIn("AddQueueMember",dial)
        self.assertNotIn("Queue(q-201",dial)
        data["extensions"][1]["do_not_disturb"]=False
        data["queues"][0]["dynamic_membership"]=False
        f=render(Configuration.model_validate(data),Network())
        self.assertIn("member => PJSIP/101,3",f["queues.conf"])
        self.assertNotIn("AddQueueMember",f["extensions.conf"])

    def test_invalid_queue_settings(self):
        for field,value in [("member_penalties",{"100":1}),("member_penalties",{"101":-1}),
                            ("member_penalties",{"101":21}),("max_callers",0),("wrapup_seconds",121)]:
            data=deepcopy(DATA);data["queues"][0][field]=value
            with self.assertRaises(ValidationError):
                Configuration.model_validate(data)

    def test_inbound_service_destination(self):
        data = deepcopy(DATA)
        data["trunk"] = {"mode":"ip","host":"sip.example.invalid","source_ips":["8.8.8.8/32"],"caller_id":"+12025550101"}
        data["inbound"] = [{"did":"+12025550101","extension":"204"}]
        self.assertIn("exten => +12025550101,1,Goto(pbx-destinations,204,1)", render(Configuration.model_validate(data),Network())["extensions.conf"])
        data["outbound"]=[{"extension":"204","dial":"2025550102","destination":"+12025550102"}]
        with self.assertRaises(ValidationError):
            Configuration.model_validate(data)

    def test_dangling_reference_collisions_cycles_rejected(self):
        mutations = [
            ("ring_groups", "number", "100"),
            ("ring_groups", "members", ["999"]),
            ("ring_groups", "members", ["100","100"]),
            ("queues", "fallback", "201"),
            ("mailboxes", "extension", "200"),
            ("auto_attendants", "fallback", "203"),
            ("auto_attendants", "choices", [{"digit":"1","destination":"204"}]),
            ("auto_attendants", "choices", [{"digit":"1","destination":"100"},{"digit":"1","destination":"101"}]),
            ("business_hours", "open_destination", "204"),
            ("business_hours", "timezone", "America/Los_Angeles\n[evil]"),
            ("business_hours", "end", "09:00"),
            ("business_hours", "closed_dates", ["2027-02-29"]),
            ("business_hours", "closed_dates", ["2028-02-29","2028-02-29"]),
            ("business_hours", "closed_dates", ["2027-01-01\n[evil]"]),
            ("conferences", "number", "911"),
            ("conferences", "pin", "123456\n[evil]"),
        ]
        for key, field, value in mutations:
            with self.subTest(key=key, field=field):
                data=deepcopy(DATA);data[key][0][field]=value
                with self.assertRaises(ValidationError):
                    Configuration.model_validate(data)

    def test_secret_redaction_and_retention(self):
        original=Configuration.model_validate(DATA).with_secrets(Configuration())
        data=original.redacted()
        self.assertEqual(data["mailboxes"][0]["pin"],"")
        self.assertEqual(data["conferences"][0]["pin"],"")
        self.assertNotIn(PIN,str(data))
        updated=Configuration.model_validate(data).with_secrets(original)
        self.assertEqual(updated.mailboxes[0].pin,PIN)
        self.assertEqual(updated.conferences[0].pin,PIN)
        data["conferences"].append({"number":"205","name":"New room","pin":""})
        with self.assertRaises(ValueError):
            Configuration.model_validate(data).with_secrets(original)

    def test_multiple_trunks_isolated_and_explicit_failover(self):
        data = deepcopy(DATA)
        data["trunk"] = {"mode":"ip","host":"sip.example.invalid","source_ips":["8.8.8.8/32"],"caller_id":"+12025550101"}
        data["additional_trunks"] = [{"identifier":"backup","mode":"registration","host":"backup.example.invalid","username":"test-user","password":"backup-test-secret","source_ips":["1.1.1.1/32"],"caller_id":"+12025550103"}]
        data["inbound"] = [{"trunk":"carrier","did":"+12025550101","extension":"100"},{"trunk":"backup","did":"+12025550101","extension":"204"}]
        data["outbound"] = [{"trunk":"carrier","failover":"backup","extension":"100","dial":"2025550102","destination":"+12025550102"}]
        cfg = Configuration.model_validate(data).with_secrets(Configuration())
        f = render(cfg, Network())
        self.assertIn("context=from-trunk-backup", f["pjsip.conf"])
        self.assertIn("[trunk-backup-registration]", f["pjsip.conf"])
        self.assertIn("Dial(PJSIP/+12025550102@trunk-backup,45,iS(300))", f["extensions.conf"])
        self.assertIn('GotoIf($["${DIALSTATUS}"="CHANUNAVAIL"]?backup)', f["extensions.conf"])
        self.assertIn("[from-trunk-backup]\nexten => +12025550101,1,Goto(pbx-destinations,204,1)", f["extensions.conf"])
        self.assertNotIn("backup-test-secret", str(cfg.redacted()))
        updated=Configuration.model_validate(cfg.redacted()).with_secrets(cfg)
        self.assertEqual(updated.additional_trunks[0].password,"backup-test-secret")
        new=cfg.redacted();new["additional_trunks"][0]["host"]="changed.example.invalid"
        with self.assertRaises(ValueError): Configuration.model_validate(new).with_secrets(cfg)
        for mutation in ("overlap","missing","self","reserved"):
            bad=deepcopy(data)
            if mutation=="overlap":bad["additional_trunks"][0]["source_ips"]=["8.8.8.0/24"]
            if mutation=="missing":bad["outbound"][0]["failover"]="unknown"
            if mutation=="self":bad["outbound"][0]["failover"]="carrier"
            if mutation=="reserved":bad["additional_trunks"][0]["identifier"]="backup-auth"
            with self.subTest(mutation=mutation), self.assertRaises(ValidationError):
                Configuration.model_validate(bad)

    def test_per_trunk_capacity_primary_and_independent_failover(self):
        data=deepcopy(DATA)
        data["trunk"]={"provider":"voxtelesys","mode":"ip","host":"primary.example.invalid","source_ips":["8.8.8.8"],"caller_id":"+12025550101","max_concurrent":1}
        data["additional_trunks"]=[{"identifier":"backup","mode":"ip","host":"backup.example.invalid","source_ips":["1.1.1.1"],"caller_id":"+12025550103","max_concurrent":2}]
        data["outbound"]=[{"trunk":"carrier","failover":"backup","extension":"100","dial":"2025550102","destination":"+12025550102"}]
        cfg=Configuration.model_validate(data)
        self.assertEqual(cfg.redacted()["trunk"]["provider"],"voxtelesys")
        dial=render(cfg,Network())["extensions.conf"]
        phone=dial.split("[phone-100]",1)[1].split("[phone-101]",1)[0]
        self.assertIn("same => n(permitted),Gosub(pbx-trunk-admission,s,1(carrier,1))",phone)
        self.assertIn("same => n(backup),Gosub(pbx-trunk-admission,s,1(backup,2))",phone)
        self.assertIn('GotoIf($["${GOSUB_RETVAL}"="OK"]?primary_ready)\n same => n,Hangup(21)',phone)
        self.assertIn('GotoIf($["${DIALSTATUS}"="CHANUNAVAIL"]?backup)',phone)
        self.assertIn("GROUP_COUNT(${ARG1}@pbx-trunk)",dial)
        self.assertNotIn("pbx-trunk-admission",dial.split("[phone-101]",1)[1].split("[pbx-paid-admission]",1)[0])
        for value in (-1,11):
            bad=deepcopy(data);bad["trunk"]["max_concurrent"]=value
            with self.assertRaises(ValidationError):Configuration.model_validate(bad)

    def test_draft_rollback_and_audit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); store=Store(root/"state",root/"generated"); net=Network()
            token="x"*40
            with TestClient(create_app(store,token,net,root/"calls.csv")) as client:
                headers={"Authorization":"Bearer "+token}
                self.assertEqual(client.get("/api/audit").status_code,401)
                self.assertEqual(client.post("/api/rollback",json={"revision":0,"previous_revision":0}).status_code,401)
                response=client.put("/api/state",headers=headers,json={"revision":0,"config":DATA})
                self.assertEqual(response.status_code,200)
                store.generate(1,net)
                updated=response.json()["config"];updated["extensions"][0]["name"]="Changed"
                self.assertEqual(client.put("/api/state",headers=headers,json={"revision":1,"config":updated}).status_code,200)
                self.assertEqual(client.post("/api/rollback",headers=headers,json={"revision":1,"previous_revision":1}).status_code,409)
                restored=client.post("/api/rollback",headers=headers,json={"revision":2,"previous_revision":1})
                self.assertEqual(restored.status_code,200)
                state=restored.json()
                self.assertEqual(state["revision"],3)
                self.assertEqual(state["generated_revision"],1)
                self.assertEqual(state["config"]["extensions"][0]["name"],"Reception")
                self.assertEqual(store.read()[1].mailboxes[0].pin,PIN)
                events=client.get("/api/audit",headers=headers).json()["events"]
                self.assertEqual([e["action"] for e in events],["restore","save","generate","save"])
                self.assertNotIn(PIN,str(events))
                self.assertNotIn(PASSWORD,str(events))

    def test_internal_forwarding_and_dnd(self):
        data=deepcopy(DATA)
        data["extensions"][0].update({"forward_mode":"unanswered","forward_to":"101","ring_timeout":20})
        data["extensions"][1]["do_not_disturb"]=True
        cfg=Configuration.model_validate(data)
        files=render(cfg,Network());dial=files["extensions.conf"]
        self.assertIn("Dial(PJSIP/100,20)",dial)
        self.assertIn("Goto(pbx-destinations,101,1)",dial)
        self.assertIn("exten => 101,1,Hangup(17)",dial)
        self.assertNotIn("PJSIP/100&PJSIP/101",dial)
        self.assertNotIn("member => PJSIP/101",files["queues.conf"])
        data["extensions"][1].update({"forward_mode":"always","forward_to":"100"})
        with self.assertRaises(ValidationError):
            Configuration.model_validate(data)
        data["extensions"][1]["forward_to"]="2025550102"
        with self.assertRaises(ValidationError):
            Configuration.model_validate(data)

    def test_internal_transfer_context_and_echo(self):
        data=deepcopy(DATA)
        data["extensions"][0]["internal_transfer"]=True
        data["extensions"][1]["internal_transfer"]=True
        data["trunk"]={"mode":"ip","host":"sip.example.invalid","source_ips":["8.8.8.8/32"],"caller_id":"+12025550101"}
        data["outbound"]=[{"extension":"100","dial":"2025550102","destination":"+12025550102"}]
        cfg=Configuration.model_validate(data)
        files=render(cfg,Network());dial=files["extensions.conf"]
        self.assertIn("Set(__TRANSFER_CONTEXT=pbx-internal-transfer)",dial)
        self.assertIn("Dial(PJSIP/101,25,tT)",dial)
        self.assertIn("exten => *43,1,Answer()",dial)
        self.assertIn("[pbx-internal-transfer]\ninclude => pbx-destinations",dial)
        transfer=dial.split("[pbx-internal-transfer]",1)[1]
        self.assertNotIn("2025550102", transfer)
        self.assertIn("Dial(PJSIP/+12025550102@carrier,45,iS(300))",dial)
        self.assertNotIn("allow_transfer=yes",files["pjsip.conf"])

    def test_custom_prompt_validation_upload_and_snapshot(self):
        import base64, io, wave
        def wav(rate=8000):
            out=io.BytesIO()
            with wave.open(out,"wb") as f:
                f.setparams((1,2,rate,0,"NONE","not compressed"));f.writeframes(bytes(800))
            return base64.b64encode(out.getvalue()).decode()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);store=Store(root/"state",root/"generated")
            headers={"Authorization":"Bearer "+"x"*40}
            with TestClient(create_app(store,"x"*40,Network())) as client:
                payload={"label":"Reception greeting","data":wav()}
                self.assertEqual(client.post("/api/prompts",json=payload).status_code,401)
                self.assertEqual(client.post("/api/prompts",headers=headers,json={"label":"Wrong","data":wav(44100)}).status_code,422)
                self.assertEqual(client.post("/api/prompts",headers=headers,json={"label":"Wrong","data":"not a wav"}).status_code,422)
                uploaded=client.post("/api/prompts",headers=headers,json=payload)
                self.assertEqual(uploaded.status_code,200,uploaded.text)
                identifier=uploaded.json()["identifier"]
                self.assertTrue(identifier.startswith("custom-"))
                data=deepcopy(DATA);data["auto_attendants"][0]["prompt"]="custom-"+"a"*64
                self.assertEqual(client.put("/api/state",headers=headers,json={"revision":0,"config":data}).status_code,422)
                data["auto_attendants"][0]["prompt"]=identifier
                self.assertEqual(client.put("/api/state",headers=headers,json={"revision":0,"config":data}).status_code,200)
                self.assertEqual(client.post("/api/generate",headers=headers,json={"revision":1}).status_code,200)
                current=root/"generated"/"current"
                with wave.open(str(current/"prompts"/(identifier+".wav")),"rb") as f:
                    self.assertEqual(f.getframerate(),8000)
                self.assertIn("/var/lib/pbx-config/current/prompts/"+identifier,(current/"extensions.conf").read_text())
                again=client.post("/api/prompts",headers=headers,json=payload).json()
                self.assertEqual(again["identifier"],identifier)
                self.assertEqual(len(again["prompts"]),1)
                self.assertNotIn(payload["data"],client.get("/api/state",headers=headers).text)

    def test_greeting_preview_removal_and_recovery_protection(self):
        import base64,wave
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);store=Store(root/"state",root/"generated")
            headers={"Authorization":"Bearer "+"x"*40}
            wav=io.BytesIO()
            with wave.open(wav,"wb") as f:
                f.setparams((1,2,8000,0,"NONE","not compressed"));f.writeframes(bytes(800))
            with TestClient(create_app(store,"x"*40,Network())) as client:
                upload=client.post("/api/prompts",headers=headers,json={"label":"Greeting","data":base64.b64encode(wav.getvalue()).decode()})
                self.assertEqual(upload.status_code,200,upload.text)
                identifier=upload.json()["identifier"]
                route="/api/prompts/"+identifier
                self.assertEqual(client.get(route).status_code,401)
                preview=client.get(route,headers=headers)
                self.assertEqual(preview.status_code,200)
                self.assertEqual(preview.content,wav.getvalue())
                self.assertEqual(preview.headers["content-type"],"audio/wav")
                self.assertEqual(preview.headers["cache-control"],"no-store")
                def remove(rev,auth=headers):
                    return client.post("/api/prompts/remove",headers=auth,json={"identifier":identifier,"revision":rev})
                self.assertEqual(remove(0,{}).status_code,401)
                data=deepcopy(DATA);data["auto_attendants"][0]["prompt"]=identifier
                self.assertEqual(client.put("/api/state",headers=headers,json={"revision":0,"config":data}).status_code,200)
                self.assertEqual(remove(0).status_code,409)
                self.assertEqual(remove(1).status_code,409)
                self.assertEqual(client.post("/api/generate",headers=headers,json={"revision":1}).status_code,200)
                data["auto_attendants"][0]["prompt"]="beep"
                self.assertEqual(client.put("/api/state",headers=headers,json={"revision":1,"config":data}).status_code,200)
                self.assertEqual(remove(2).status_code,409)
                self.assertEqual(client.put("/api/state",headers=headers,json={"revision":2,"config":data}).status_code,200)
                removed=remove(3)
                self.assertEqual(removed.status_code,200,removed.text)
                self.assertTrue(removed.json()["file_removed"])
                self.assertEqual(removed.json()["prompts"],[])
                self.assertEqual(client.get(route,headers=headers).status_code,404)
                self.assertFalse((store.prompts/(identifier+".wav")).exists())
                self.assertTrue((store.generated/"current"/"prompts"/(identifier+".wav")).exists())
                self.assertEqual(store.audit_log()[0]["action"],"greeting-remove")
                self.assertEqual(remove(3).status_code,404)

    def test_engine_status_age_and_auth(self):
        import time
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); report=root/"status.txt"
            self.assertEqual(engine_status(report)["status"],"waiting")
            report.write_text("100\nEngine report")
            self.assertEqual(engine_status(report,now=130)["status"],"recent")
            self.assertEqual(engine_status(report,now=180)["status"],"stale")
            report.write_text("invalid")
            self.assertEqual(engine_status(report)["status"],"unavailable")
            report.write_text(str(int(time.time()))+"\nSystem uptime: 1 second")
            store=Store(root/"state",root/"generated")
            with TestClient(create_app(store,"x"*40,Network(),root/"calls.csv",report)) as client:
                self.assertEqual(client.get("/api/engine").status_code,401)
                status=client.get("/api/engine",headers={"Authorization":"Bearer "+"x"*40}).json()
                self.assertEqual(status["status"],"recent")
                self.assertIn("System uptime",status["report"])

    def test_filtered_cdr_summary_and_csv_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            cdr=root/"Master.csv"
            with cdr.open("w",newline="") as f:
                writer=csv.writer(f)
                for src,dst,day,talk,status in [("100","101","2026-12-15","9","ANSWERED"),
                                               ("+12025550100","101","2026-12-16","0","NO ANSWER"),
                                               ("=1+1","100","2026-12-16","1","ANSWERED")]:
                    writer.writerow(["",src,dst,"phone-100","","","","","",day+" 00:00:00","","","10",talk,status,"DOCUMENTATION","abc"])
            store=Store(root/"state",root/"generated")
            headers={"Authorization":"Bearer "+"x"*40}
            with TestClient(create_app(store,"x"*40,Network(),cdr)) as client:
                query="?date_from=2026-12-16&date_to=2026-12-16"
                body=client.get("/api/calls"+query,headers=headers).json()
                self.assertEqual(body["sample_size"],3)
                self.assertEqual(body["summary"],{"records":2,"answered":1,"other":1,"answered_seconds":1})
                self.assertEqual(client.get("/api/calls?destination=101&disposition=ANSWERED",headers=headers).json()["summary"]["records"],1)
                self.assertEqual(client.get("/api/calls?date_from=2026-12-17&date_to=2026-12-16",headers=headers).status_code,422)
                self.assertEqual(client.get("/api/calls/export"+query).status_code,401)
                report=client.get("/api/calls/export"+query,headers=headers)
                self.assertEqual(report.status_code,200)
                self.assertEqual(report.headers["cache-control"],"no-store")
                rows=list(csv.DictReader(io.StringIO(report.text)))
                self.assertEqual([r["source"] for r in rows],["'=1+1","'+12025550100"])
                self.assertEqual(store.audit_log()[0]["action"],"call-history-export")

    def test_cdr_access_and_shape(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)
            cdr=path/"Master.csv"
            self.assertEqual(recent_calls(cdr)["status"],"no_data")
            with cdr.open("w",newline="") as f:
                csv.writer(f).writerow(["","100","101","phone-100","Caller <100>","PJSIP/100-a","PJSIP/101-b","Dial","PJSIP/101","2026-12-16 00:00:00","2026-12-16 00:00:01","2026-12-16 00:00:10","10","9","ANSWERED","DOCUMENTATION","abc"])
                f.write("bad incomplete row")
            store=Store(path/"state",path/"generated")
            token="x"*40
            with TestClient(create_app(store,token,Network(),cdr)) as client:
                self.assertEqual(client.get("/api/calls").status_code,401)
                response=client.get("/api/calls",headers={"Authorization":"Bearer "+token})
                self.assertEqual(response.status_code,200)
                records=response.json()["records"]
                self.assertEqual(len(records),1)
                self.assertEqual(records[0]["source"],"100")
                self.assertEqual(records[0]["duration_seconds"],10)
                self.assertEqual(records[0]["answered_seconds"],9)
                self.assertEqual(records[0]["disposition"],"ANSWERED")
                self.assertNotIn("Caller <100>",response.text)

if __name__ == "__main__":
    unittest.main()
