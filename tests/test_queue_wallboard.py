"""Native wallboard parser and exact applied-policy/API access guarantees."""
from pathlib import Path
import json,sys,tempfile,time,unittest
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/"backend"),str(ROOT/"asterisk")]
from config import Network
from store import Store
from main import create_app
from stage_snapshot import stage
from queue_wallboard_worker import Wallboard,parse,validate_policy
from queue_wallboard import report
from fastapi.testclient import TestClient

TOKEN="wallboard-recovery-"+"x"*40
H={"Authorization":"Bearer "+TOKEN}
POLICY={"201":{"members":["101","102","104","105","106"],"dynamic":True}}
TEXT="""q-201 has 2 calls (max 30) in 'rrmemory' strategy (0s holdtime, 0s talktime)
   Members:
      PJSIP/101 (ringinuse disabled) (dynamic) (Not in use) has taken no calls yet
      PJSIP/102 (dynamic) (paused:0) (In use) has taken 1 calls
      PJSIP/104 (dynamic) (in call) (Not in use) has taken 1 calls
      PJSIP/105 (dynamic) (Unavailable) has taken no calls yet
   Callers:
      1. PJSIP/private-caller-000001 (wait: 1:02, prio: 0)
      2. PJSIP/private-caller-000002 (wait: 0:11, prio: 0)
q-202 has 1 calls (max 30) in 'ringall' strategy
   Members:
      PJSIP/987 (Unknown) has taken no calls yet
   Callers:
      1. PJSIP/private-unselected-000003 (wait: 2:34, prio: 0)
"""

class WallboardTests(unittest.TestCase):
    def test_parser_counts_wait_and_private_scope(self):
        result=parse(TEXT,POLICY)
        self.assertEqual(result,{"201":{"waiting":2,"longest_wait_seconds":62,"agents":{"idle":1,"busy":1,"paused":1,"unavailable":1,"unknown":0,"logged_out":1}}})
        self.assertNotIn("private",json.dumps(result))
        self.assertEqual(parse("q-201 has 0 calls\n No Members\n No Callers\n",POLICY)["201"]["agents"]["logged_out"],5)
        self.assertEqual(parse("q-201 has 0 calls\n Members:\n PJSIP/101 (Unknown)\n No Callers\n",POLICY)["201"]["agents"]["unknown"],1)
        for text in (TEXT.replace("q-201 has 2","q-201 has 3"),TEXT.replace("2. PJSIP/private","1. PJSIP/private"),
                     TEXT.replace("PJSIP/105","PJSIP/999"),TEXT.replace("1:02","1:99"),
                     TEXT.replace("Callers:","Missing:"),TEXT.replace("Members:","Missing:"),
                     TEXT.replace("q-201","q-999"),TEXT+TEXT,"x"*131073,
                     "q-201 has 1 calls\n No Members\n No Callers\n"):
            with self.subTest(text=text[:50]),self.assertRaises(ValueError):parse(text,POLICY)
        with self.assertRaises(ValueError):parse(TEXT,{"201":{**POLICY["201"],"dynamic":False}})
        with self.assertRaises(ValueError):validate_policy({"revision":0,"queues":{"201":{"members":["101","101"],"dynamic":True}}})

    def test_snapshot_roles_and_fail_closed(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);store=Store(root/"state",root/"generated");telemetry=root/"telemetry";telemetry.mkdir()
            with TestClient(create_app(store,TOKEN,Network(),telemetry_path=telemetry/"status.txt")) as client:
                url="/api/queue-wallboard"
                self.assertEqual(client.get(url,headers=H).json()["status"],"disabled")
                cfg={"extensions":[{"number":n,"name":n,"password":"test-password-abcdefgh"+n,"do_not_disturb":n=="103"} for n in ("101","102","103","104","105","106")],
                     "queues":[{"number":"201","name":"Wallboard","members":["101","102","103","104","105","106"],"dynamic_membership":True,"live_wallboard":True},
                               {"number":"202","name":"Not selected","members":["104"]}]}
                self.assertEqual(client.put("/api/state",headers=H,json={"revision":0,"config":cfg}).status_code,200)
                self.assertEqual(client.get(url,headers=H).json()["status"],"unavailable")
                self.assertEqual(client.post("/api/generate",headers=H,json={"revision":1}).status_code,200)
                runtime=root/"runtime";stage(store.generated,runtime)
                snapshot=(store.generated/"current").resolve()
                self.assertEqual(json.loads((runtime/"queue-wallboard-policy.json").read_text()),{"revision":1,"queues":POLICY})
                calls=[]
                def native(cmd):
                    calls.append(cmd);return TEXT
                wallboard=Wallboard(store.generated,telemetry,snapshot,runtime,run=native)
                wallboard.tick();self.assertEqual(calls,["queue show"])
                response=client.get(url,headers=H)
                self.assertEqual(response.status_code,200);self.assertEqual(response.headers["Cache-Control"],"no-store")
                result=response.json()
                self.assertEqual(set(result),{"status","timestamp","revision","queues"})
                self.assertEqual(result["status"],"ready")
                self.assertEqual(result["revision"],1)
                self.assertIs(type(result["timestamp"]),int)
                # Exact schema and aggregate values prove that caller/agent IDs
                # are absent; searching raw JSON for digits of an extension is
                # incorrect because an epoch timestamp can contain them.
                self.assertEqual(result["queues"],[{"queue":"201","name":"Wallboard","waiting":2,
                    "longest_wait_seconds":62,"agents":{"idle":1,"busy":1,"paused":1,"unavailable":1,"unknown":0,"logged_out":1}}])
                self.assertNotIn("private",response.text)
                self.assertEqual(client.get(url).status_code,401)
                for role in ("operator","user"):
                    account={"username":"wallboard-"+role,"display_name":"Wallboard "+role,"role":role,"password":"wallboard-test-password"}
                    if role=="user":account["extension"]="101"
                    self.assertEqual(client.post("/api/accounts",headers=H,json={"create":True,"account":account}).status_code,200)
                    login=client.post("/api/session/login",json={"username":account["username"],"password":account["password"]}).json()
                    res=client.get(url,headers={"Authorization":"Bearer "+login["token"]})
                    self.assertEqual(res.status_code,200 if role=="operator" else 403)
                path=telemetry/"queue-wallboard.json"
                good=json.loads(path.read_text())
                for bad in ({**good,"timestamp":int(time.time())-16},{**good,"snapshot":"revision-wrong"},
                            {**good,"queues":{"201":{**good["queues"]["201"],"channel":"private"}}},
                            {**good,"queues":{"201":{**good["queues"]["201"],"agents":{**good["queues"]["201"]["agents"],"idle":30}}}},
                            {**good,"queues":{"201":good["queues"]["201"],"202":good["queues"]["201"]}}):
                    path.write_text(json.dumps(bad))
                    self.assertEqual(client.get(url,headers=H).json()["queues"],[])
                wallboard.tick()
                self.assertEqual(client.post("/api/generate",headers=H,json={"revision":1}).status_code,200)
                self.assertEqual(client.get(url,headers=H).json()["status"],"unavailable")
                wallboard.tick();self.assertEqual(json.loads(path.read_text())["status"],"unavailable")
                cfg["queues"][0]["live_wallboard"]=False
                self.assertEqual(client.put("/api/state",headers=H,json={"revision":1,"config":cfg}).status_code,200)
                self.assertEqual(client.get(url,headers=H).json()["status"],"disabled")

if __name__=="__main__":unittest.main()
