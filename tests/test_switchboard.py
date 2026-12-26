"""Narrow receptionist read model, no new calling or presence permission."""
from pathlib import Path
import tempfile,time,unittest
from unittest.mock import patch

from test_webphone import H,NET,PW,SIP,TOKEN
from accounts import SESSION_IDLE
from config import Network
from main import create_app
from store import Store
from fastapi.testclient import TestClient

PATH="/api/portal/switchboard"


class SwitchboardTests(unittest.TestCase):
    def test_assignment_privacy_consent_and_expiry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);store=Store(root/"state",root/"generated")
            app=create_app(store,TOKEN,Network(**NET))
            with TestClient(app,base_url="https://testserver") as c:
                def phone(number,**extra):
                    return {"number":number,"name":"Desk "+number,"password":SIP,**extra}
                cfg={"extensions":[phone("101",pickup_group=1),phone("102",pickup_group=1,share_presence=True),phone("103")],
                     "additional_parking":[{"base":720,"members":["101","102"],"timeout":60,"fallback":"101"}]}
                self.assertEqual(c.put("/api/state",headers=H,json={"revision":0,"config":cfg}).status_code,200)
                def user(name,extension="",role="user"):
                    r=c.post("/api/accounts",headers=H,json={"create":True,"account":{"username":name,"display_name":name,"role":role,"extension":extension,"password":PW}})
                    self.assertEqual(r.status_code,200,r.text)
                    response=c.post("/api/session/login",json={"username":name,"password":PW})
                    self.assertEqual(response.status_code,200,response.text)
                    return {"Authorization":"Bearer "+response.json()["token"]}
                first=user("desk101","101");other=user("desk102","102");outside=user("desk103","103");operator=user("operator",role="operator")
                self.assertEqual(c.get(PATH).status_code,401)
                for headers in (H,operator):self.assertEqual(c.get(PATH,headers=headers).status_code,403)
                with TestClient(app,base_url="http://testserver") as plain:
                    self.assertEqual(plain.get(PATH,headers=first).status_code,403)
                self.assertEqual(c.put("/api/portal/favorites",headers=first,json={"number":"102","favorite":True}).status_code,200)
                self.assertEqual(c.put("/api/portal/availability",headers=other,json={"status":"away","minutes":30}).status_code,200)
                r=c.get(PATH,headers=first)
                self.assertEqual(r.status_code,200,r.text);self.assertEqual(r.headers["cache-control"],"no-store")
                self.assertFalse(r.json()["phone_ready"]);self.assertIsNone(r.json()["call_features"])
                self.assertEqual(c.post("/api/generate",headers=H,json={"revision":1}).status_code,200)
                stamp=int(time.time())-120
                with store.connect() as db:db.execute("UPDATE account_sessions SET last_seen=? WHERE username='desk101'",(stamp,))
                # Only opted-in members can be reported even if a malformed
                # or overbroad telemetry helper were ever to return others.
                with patch("main.coarse_presence",return_value={"102":"idle","103":"busy"}) as presence:
                    r=c.get(PATH,headers=first)
                    self.assertEqual(r.status_code,200,r.text)
                    self.assertEqual(presence.call_args.args[-1],{"102"})
                board=r.json();self.assertEqual(set(board),{"revision","extension","directory","calendar_presence_enabled","phone_ready","call_features","parking"})
                self.assertTrue(board["phone_ready"]);self.assertEqual(board["extension"],"101")
                self.assertEqual(board["call_features"]["parking_slots"],[str(n) for n in range(721,731)])
                self.assertTrue(board["call_features"]["pickup"])
                self.assertEqual(board["parking"]["status"],"unavailable")
                rows={r["number"]:r for r in board["directory"]}
                self.assertTrue(rows["102"]["favorite"]);self.assertEqual(rows["102"]["presence"],"idle")
                self.assertEqual(rows["102"]["declared_availability"]["status"],"away")
                self.assertEqual(rows["103"]["presence"],"private")
                self.assertIsNone(rows["103"]["declared_availability"])
                self.assertEqual(set(rows["102"]),{"number","name","favorite","presence","declared_availability","calendar_availability"})
                self.assertNotIn(SIP,r.text);self.assertNotIn("credential",r.text);self.assertNotIn("wss_url",r.text)
                outside_board=c.get(PATH,headers=outside).json()
                self.assertEqual(outside_board["extension"],"103")
                self.assertEqual(outside_board["call_features"]["parking_slots"],[])
                self.assertFalse(outside_board["call_features"]["pickup"])
                self.assertEqual(outside_board["parking"]["status"],"disabled")
                self.assertFalse(any(x["favorite"] for x in outside_board["directory"]))
                self.assertEqual(c.get("/api/operations/queue-board",headers=first).status_code,403)
                with store.connect() as db:
                    self.assertEqual(db.execute("SELECT last_seen FROM account_sessions WHERE username='desk101'").fetchone()[0],stamp)
                    db.execute("UPDATE account_sessions SET last_seen=? WHERE username='desk101'",(int(time.time())-SESSION_IDLE-2,))
                self.assertEqual(c.get(PATH,headers=first).status_code,401)
                self.assertEqual(c.put("/api/state",headers=H,json={"revision":1,"config":cfg}).status_code,200)
                changed=c.get(PATH,headers=outside).json();self.assertEqual(changed["revision"],2);self.assertFalse(changed["phone_ready"])
                self.assertIsNone(changed["call_features"])

    def test_mfa_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);store=Store(root/"state",root/"generated")
            with TestClient(create_app(store,TOKEN,Network(**NET),mfa_policy="all"),base_url="https://testserver") as c:
                cfg={"extensions":[{"number":"101","name":"Desk","password":SIP}]}
                self.assertEqual(c.put("/api/state",headers=H,json={"revision":0,"config":cfg}).status_code,200)
                self.assertEqual(c.post("/api/accounts",headers=H,json={"create":True,"account":{"username":"desk","display_name":"Desk","role":"user","extension":"101","password":PW}}).status_code,200)
                r=c.post("/api/session/login",json={"username":"desk","password":PW})
                self.assertEqual(r.status_code,200,r.text)
                self.assertEqual(c.get(PATH,headers={"Authorization":"Bearer "+r.json()["token"]}).status_code,403)
