"""Parking status parser, exact snapshot identity, membership and privacy."""
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/"backend"), str(ROOT/"asterisk")]
from fastapi.testclient import TestClient
from test_webphone import H, NET, PW, SIP, TOKEN
from config import Network
from main import create_app
from parking_worker import ParkingMonitor, parse, validate_policy
from stage_snapshot import stage
from store import Store


def native_report(base, slots=()):
    suffix = "" if base == "700" else "-" + base
    name = "default" if not suffix else "pbx-lot" + suffix
    calls = "\n".join(f"  Space : {n}\n  Channel : PJSIP/private-caller\n  Parker Dial String : PJSIP/private-parker\n" for n in slots) if slots else "  (none)\n"
    return f"""Parking Lot: {name}
--------------------------------------------------------------------------
Parking Extension   :  {base}
Parking Context     :  pbx-parked{suffix}
Parking Spaces      :  {int(base)+1}-{int(base)+10}
Parking Time        :  90 sec
Comeback to Origin  :  no
Comeback Context    :  pbx-parking-timeout{suffix}
Comeback Dial Time  :  30 sec
MusicOnHold Class   :  default
Enabled             :  yes
Dynamic             :  no

Parked Calls
------------
{calls}
"""


class ParkingStatusTests(unittest.TestCase):
    def test_parser_requires_exact_lot_and_complete_report(self):
        empty = native_report("700")
        occupied = native_report("720", ["725", "721"])
        self.assertEqual(parse(empty, "700"), [])
        self.assertEqual(parse(occupied, "720"), ["721", "725"])
        bad = [
            "", "Could not find parking lot", empty.replace("(none)", ""),
            empty.replace("Enabled             :  yes", "Enabled             :  no"),
            empty.replace("701-710", "701-711"), empty.replace("pbx-parked", "parkedcalls"),
            empty + "extra", occupied.replace("Parker Dial String : PJSIP/private-parker", ""),
            occupied.replace("725", "701"), occupied.replace("725", "721"),
            occupied + "(none)", occupied.replace("Parking Extension", "Extra Field"), "x"*16385,
        ]
        for text in bad:
            with self.subTest(text=text[:40]), self.assertRaises(ValueError):
                parse(text, "720" if text.startswith("Parking Lot: pbx") else "700")
        with self.assertRaises(ValueError):
            parse(occupied, "700")
        for bad in [{"revision": 1, "lots": ["700", "700"]}, {"revision": True, "lots": []},
                    {"revision": 1, "lots": [";help"]}, {"revision": 1, "lots": [700]}]:
            with self.assertRaises(ValueError):
                validate_policy(bad)

    def test_member_only_snapshot_and_recovery_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = Store(root/"state", root/"generated")
            telemetry = root/"telemetry"
            telemetry.mkdir()
            path = telemetry/"parking-status.json"
            with TestClient(create_app(store, TOKEN, Network(**NET), telemetry_path=telemetry/"status.txt"), base_url="https://testserver") as c:
                cfg = {"extensions": [{"number": str(n), "name": "Desk "+str(n), "password": SIP} for n in range(101,106)],
                       "parking": {"members": ["101","102"], "timeout": 90, "fallback": "101"},
                       "additional_parking": [{"base": 720, "members": ["103","104"], "timeout": 90, "fallback": "103"}]}
                self.assertEqual(c.put("/api/state", headers=H, json={"revision":0,"config":cfg}).status_code, 200)
                def user(n):
                    self.assertEqual(c.post("/api/accounts", headers=H, json={"create": True, "account": {
                        "username": "desk"+n, "display_name": "Desk "+n, "role": "user", "extension": n, "password": PW}}).status_code, 200)
                    tok = c.post("/api/session/login", json={"username":"desk"+n,"password":PW}).json()["token"]
                    return {"Authorization":"Bearer "+tok}
                first, other, outside = (user(n) for n in ("101","103","105"))
                url = "/api/portal/switchboard"
                def read(headers):
                    response = c.get(url, headers=headers)
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertEqual(response.headers["cache-control"], "no-store")
                    return response.json()["parking"]
                self.assertEqual(read(first)["status"], "unavailable")
                self.assertEqual(read(outside)["status"], "disabled")
                self.assertEqual(c.post("/api/generate", headers=H, json={"revision":1}).status_code, 200)
                runtime = root/"runtime"
                stage(store.generated, runtime, mode="wss-dtls")
                snapshot = (store.generated/"current").resolve()
                self.assertEqual(json.loads((runtime/"parking-status-policy.json").read_text()), {"revision":1,"lots":["700","720"]})
                commands = []
                def run(cmd):
                    commands.append(cmd)
                    return native_report("700", ["701"]) if cmd.endswith("default") else native_report("720", ["721","722"])
                monitor = ParkingMonitor(store.generated, telemetry, snapshot, runtime, run)
                monitor.tick()
                self.assertEqual(commands, ["parking show default", "parking show pbx-lot-720"])
                self.assertNotIn("private", path.read_text())
                self.assertEqual(read(first)["occupied"], ["701"])
                self.assertEqual(read(other)["occupied"], ["721","722"])
                self.assertEqual(read(outside)["occupied"], [])
                self.assertEqual(read(first)["status"], "ready")
                self.assertEqual(c.get(url, headers=H).status_code, 403)
                good = json.loads(path.read_text())
                for row in ({"timestamp": int(time.time())-16, "occupied": []},
                            {"timestamp": int(time.time())+100, "occupied": []},
                            {"timestamp": int(time.time()), "occupied": ["721"]},
                            {"timestamp": int(time.time()), "occupied": ["701","701"]},
                            {"timestamp": int(time.time()), "occupied": [], "channel": "private"},
                            {"timestamp": None, "occupied": []}):
                    path.write_text(json.dumps({**good,"lots":{**good["lots"],"700":row}}))
                    self.assertEqual(read(first)["status"], "unavailable")
                    self.assertEqual(read(first)["occupied"], [])
                # One lot's malformed CLI data must not disable another lot.
                monitor.run = lambda cmd: "" if cmd.endswith("default") else native_report("720")
                monitor.tick()
                self.assertEqual(read(first)["status"], "unavailable")
                self.assertEqual(read(other)["status"], "ready")
                self.assertEqual(read(other)["occupied"], [])
                path.write_text(json.dumps(good))
                self.assertEqual(c.post("/api/generate", headers=H, json={"revision":1}).status_code, 200)
                self.assertEqual(read(first)["status"], "unavailable")
                monitor.tick()
                self.assertIsNone(json.loads(path.read_text())["lots"]["700"]["timestamp"])


if __name__ == "__main__":
    unittest.main()
