"""Supervisor source/API/engine handoff tests; CLI replaced by an in-memory fixture."""
import json,sys,tempfile,time,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/"backend"),str(ROOT/"asterisk")]
from config import Network
from main import create_app
from store import Store
from supervisor_worker import Supervisor,parse_status
from fastapi.testclient import TestClient
TOKEN="test-recovery-"+"x"*40
H={"Authorization":"Bearer "+TOKEN}

class SupervisorTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();r=Path(self.tmp.name)
        self.store=Store(r/"state",r/"generated")
        self.telemetry=r/"telemetry";self.telemetry.mkdir()
        self.client=TestClient(create_app(self.store,TOKEN,Network(),telemetry_path=self.telemetry/"status.txt"))
        self.config={"extensions":[{"number":n,"name":n,"password":"test-password-abcdefgh"+n,"do_not_disturb":n=="103"} for n in ("101","102","103")],"queues":[
            {"number":"201","name":"Support","members":["101","102","103"],"supervisor_controls":True,"dynamic_membership":True,"member_penalties":{"102":3}},
            {"number":"202","name":"Disabled","members":["101"]}]}
        self.assertEqual(self.client.put("/api/state",headers=H,json={"revision":0,"config":self.config}).status_code,200)
        self.assertEqual(self.client.post("/api/generate",headers=H,json={"revision":1}).status_code,200)
        self.members={"101":False};self.commands=[]
        def run(cmd):
            self.commands.append(cmd)
            if cmd.startswith("queue show"):
                return "q-201 has 0 calls (max 30) in 'rrmemory' strategy\n   Members:\n"+"".join(f"      PJSIP/{n} (dynamic) "+("(paused:0) " if p else "")+"(Not in use) has taken no calls yet\n" for n,p in self.members.items())+"   No Callers\n"
            if cmd=="queue pause member PJSIP/101 queue q-201":self.members["101"]=True
            elif cmd=="queue unpause member PJSIP/101 queue q-201":self.members["101"]=False
            elif cmd=="queue add member PJSIP/102 to q-201 penalty 3":self.members["102"]=False
            elif cmd=="queue remove member PJSIP/102 from q-201":self.members.pop("102",None)
            else:self.fail("unexpected command: "+cmd)
            return ""
        self.worker=Supervisor(self.store.generated,self.telemetry,run)
        self.worker.tick()
    def tearDown(self):self.client.close();self.tmp.cleanup()
    def request(self,action="pause",extension="101",queue="201",revision=1,headers=H):
        return self.client.post("/api/supervisor/actions",headers=headers,json={"revision":revision,"queue":queue,"extension":extension,"action":action})
    def test_actions_policy_and_receipt(self):
        current=self.client.get("/api/supervisor",headers=H).json()
        self.assertEqual(current["status"],"ready")
        self.assertEqual([a["extension"] for a in current["agents"]],["101","102"])
        for action,n in [("pause","101"),("resume","101"),("login","102"),("logout","102")]:
            resp=self.request(action,n);self.assertEqual(resp.status_code,200,resp.text)
            rid=resp.json()["id"];self.assertEqual(self.client.get("/api/supervisor/actions/"+rid,headers=H).json()["status"],"submitted")
            self.worker.tick()
            self.assertEqual(self.client.get("/api/supervisor/actions/"+rid,headers=H).json()["status"],"verified")
        before=len([c for c in self.commands if not c.startswith("queue show")])
        self.worker.tick()
        self.assertEqual(len([c for c in self.commands if not c.startswith("queue show")]),before)
        for q,n in [("202","101"),("201","103"),("201","999")]:
            self.assertEqual(self.request(queue=q,extension=n).status_code,422)
        self.assertEqual(self.request(action="queue show").status_code,422)
        self.assertEqual(self.request(headers={}).status_code,401)
    def test_revision_boot_and_role(self):
        resp=self.request();self.assertEqual(resp.status_code,200)
        self.assertEqual(self.request().status_code,409)
        acc={"username":"support","display_name":"Support","password":"named-test-password-abc","role":"operator","extension":""}
        self.assertEqual(self.client.post("/api/accounts",headers=H,json={"create":True,"account":acc}).status_code,200)
        token=self.client.post("/api/session/login",json={"username":"support","password":acc["password"]}).json()["token"]
        headers={"Authorization":"Bearer "+token}
        self.assertFalse(self.client.get("/api/supervisor",headers=headers).json()["can_control"])
        self.assertEqual(self.request(headers=headers).status_code,403)
        # Generation of a replacement snapshot invalidates outstanding requests, even at the same revision.
        self.assertEqual(self.client.post("/api/generate",headers=H,json={"revision":1}).status_code,200)
        self.worker.tick()
        self.assertNotIn("queue pause member PJSIP/101 queue q-201",self.commands)
        self.assertEqual(self.request().status_code,409)
    def test_operations_board_exact_scope_and_no_idle_renewal(self):
        from accounts import SESSION_IDLE
        url="/api/operations/queue-board"
        self.assertEqual(self.client.get(url).status_code,401)
        data=self.client.get(url,headers=H)
        self.assertEqual(data.status_code,200,data.text)
        self.assertEqual(data.headers["cache-control"],"no-store")
        self.assertEqual(data.json()["wallboard"]["status"],"disabled")
        self.assertEqual(data.json()["membership"]["status"],"ready")
        self.assertTrue(data.json()["can_control"])
        self.assertIsInstance(data.json()["membership"]["timestamp"],int)
        self.assertEqual([a["extension"] for a in data.json()["membership"]["agents"]],["101","102"])
        password="Synthetic-account-password-123"
        for name,role,extension in (("operations","operator",""),("desk-user","user","101")):
            acc={"username":name,"display_name":name,"role":role,"extension":extension,"password":password}
            self.assertEqual(self.client.post("/api/accounts",headers=H,json={"create":True,"account":acc}).status_code,200)
            r=self.client.post("/api/session/login",json={"username":name,"password":password})
            headers={"Authorization":"Bearer "+r.json()["token"]}
            if role=="user":
                self.assertEqual(self.client.get(url,headers=headers).status_code,403)
                continue
            stamp=int(time.time())-120
            with self.store.connect() as c:c.execute("UPDATE account_sessions SET last_seen=? WHERE username=?",(stamp,name))
            self.assertFalse(self.client.get(url,headers=headers).json()["can_control"])
            with self.store.connect() as c:
                self.assertEqual(c.execute("SELECT last_seen FROM account_sessions WHERE username=?",(name,)).fetchone()[0],stamp)
                c.execute("UPDATE account_sessions SET last_seen=? WHERE username=?",(int(time.time())-SESSION_IDLE-2,name))
            self.assertEqual(self.client.get(url,headers=headers).status_code,401)
        admin={"username":"admin-user","display_name":"Admin","role":"admin","extension":"","password":password}
        self.assertEqual(self.client.post("/api/accounts",headers=H,json={"create":True,"account":admin}).status_code,200)
        r=self.client.post("/api/session/login",json={"username":admin["username"],"password":password})
        headers={"Authorization":"Bearer "+r.json()["token"]}
        request=self.request();self.assertEqual(request.status_code,200,request.text)
        stamp=int(time.time())-120
        with self.store.connect() as c:c.execute("UPDATE account_sessions SET last_seen=? WHERE username='admin-user'",(stamp,))
        self.assertEqual(self.client.get("/api/supervisor/actions/"+request.json()["id"],headers=headers).json()["status"],"submitted")
        with self.store.connect() as c:self.assertEqual(c.execute("SELECT last_seen FROM account_sessions WHERE username='admin-user'").fetchone()[0],stamp)
        # Even a recently published but incomplete queue report cannot
        # assert all missing agents are logged out or enable operations.
        path=self.telemetry/"supervisor.json"
        report=json.loads(path.read_text());report["queues"]={};path.write_text(json.dumps(report))
        membership=self.client.get(url,headers=H).json()["membership"]
        self.assertEqual(membership["status"],"unavailable")
        self.assertIsNone(membership["timestamp"])
        self.assertTrue(all(a["membership"]=="unknown" for a in membership["agents"]))

    def test_parser_ignores_callers_and_other_queues(self):
        out="q-201 has 1 calls\n Members:\n PJSIP/101 (paused was 2 secs ago) (Not in use)\n Callers:\n PJSIP/102\nq-202 has 0 calls\n Members:\n PJSIP/101\n"
        self.assertEqual(parse_status(out,{"201":{"members":{"101":0,"102":0}}}),{"201":{"101":{"paused":True}}})
