"""Own-mailbox controls; synthetic spool and mocked native Asterisk CLI."""
import json,sys,tempfile,time,unittest,wave
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/"backend"),str(ROOT/"asterisk")]
from config import Network
from main import create_app
from store import Store
from voice_mirror import sync
from voicemail_actions import VoiceActions
from fastapi.testclient import TestClient
TOKEN="test-recovery-"+"x"*40;H={"Authorization":"Bearer "+TOKEN};PW="test-account-password-123"

class VoiceControlTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();r=Path(self.tmp.name)
        self.store=Store(r/"state",r/"generated");self.source=r/"spool";self.mirror=r/"voice";self.telemetry=r/"telemetry";self.telemetry.mkdir()
        self.client=TestClient(create_app(self.store,TOKEN,Network(),telemetry_path=self.telemetry/"status.txt",voice_path=self.mirror))
        self.cfg={"extensions":[{"number":n,"name":n,"password":"test-password-abcdef"+n} for n in ("101","102")],
                  "mailboxes":[{"extension":n,"pin":"123456","web_access":True,"web_manage":True} for n in ("101","102")]}
        self.assertEqual(self.client.put("/api/state",headers=H,json={"revision":0,"config":self.cfg}).status_code,200)
        self.assertEqual(self.client.post("/api/generate",headers=H,json={"revision":1}).status_code,200)
        for n in ("101","102"):
            folder=self.source/n/"INBOX";folder.mkdir(parents=True)
            (folder/"msg0000.txt").write_text(f"[message]\norigtime={int(time.time())}\ncallerid=Caller {n}\nduration=1\nmsg_id=1700000000-{int(n):08x}\n")
            with wave.open(str(folder/"msg0000.wav"),"wb") as f:
                f.setparams((1,2,8000,0,"NONE","not compressed"));f.writeframes(bytes(16000))
        self.sync()
        self.commands=[]
        def run(cmd):
            self.commands.append(cmd)
            if cmd.startswith("core show help voicemail "):return "Usage: "+cmd.replace("core show help ","")+" <mailbox>"
            verb,action,extension,context,folder,native,*destination=cmd.split()
            self.assertEqual((verb,extension,context,native),("voicemail","101","pbx","1700000000-00000065"))
            base=self.source/extension/folder
            if action=="move":
                dest=self.source/extension/destination[0];dest.mkdir(exist_ok=True)
                for f in base.glob("msg0000.*"):f.rename(dest/f.name)
                return f"Moved message {native} from mailbox {extension}@pbx {folder} to {destination[0]}\n"
            elif action=="remove":
                for f in base.glob("msg0000.*"):f.unlink()
                return f"Removed message {native} from mailbox {extension}@pbx {folder}\n"
            self.fail("Unexpected CLI")
        self.worker=VoiceActions(self.store.generated,self.telemetry,self.source,self.mirror,run=run)
        self.worker.tick()
        self.user=self.account("101");self.other=self.account("102")
    def account(self,n):
        u={"username":"user"+n,"display_name":"User "+n,"password":PW,"role":"user","extension":n}
        self.assertEqual(self.client.post("/api/accounts",headers=H,json={"create":True,"account":u}).status_code,200)
        token=self.client.post("/api/session/login",json={"username":u["username"],"password":PW}).json()["token"]
        return {"Authorization":"Bearer "+token}
    def sync(self):sync(self.source,self.mirror,self.store.generated/"current"/"voicemail-web.json")
    def list(self,h):return self.client.get("/api/portal/voicemail",headers=h).json()
    def action(self,identifier,a,h):return self.client.post("/api/portal/voicemail/actions",headers=h,json={"identifier":identifier,"action":a})
    def test_move_unread_delete_and_scope(self):
        state=self.list(self.user);self.assertTrue(state["can_manage"])
        row=state["messages"][0];self.assertTrue(row["manageable"])
        self.assertNotIn("msg_id",row);self.assertNotIn("source",row)
        self.assertEqual(self.action(row["id"],"delete",self.other).status_code,404)
        self.assertEqual(self.action(row["id"],"delete",H).status_code,403)
        for action,folder in [("read","Old"),("unread","INBOX"),("delete",None)]:
            r=self.action(row["id"],action,self.user);self.assertEqual(r.status_code,200,r.text)
            path="/api/portal/voicemail/actions/"+r.json()["id"]
            self.assertEqual(self.client.get(path,headers=self.other).status_code,404)
            self.worker.tick()
            self.assertEqual(self.client.get(path,headers=self.user).json()["status"],"verified")
            self.sync();rows=self.list(self.user)["messages"]
            if folder is None:self.assertEqual(rows,[])
            else:row=rows[0];self.assertEqual(row["folder"],folder)
        self.assertTrue(self.list(self.other)["messages"])
    def test_changed_source_rejected_and_disabled_by_revision(self):
        row=self.list(self.user)["messages"][0]
        r=self.action(row["id"],"delete",self.user)
        self.assertEqual(r.status_code,200)
        (self.source/"101"/"INBOX"/"msg0000.txt").write_text("[message]\nmsg_id=1700000000-000000ab\n")
        self.worker.tick()
        self.assertEqual(self.client.get("/api/portal/voicemail/actions/"+r.json()["id"],headers=self.user).json()["status"],"changed")
        self.assertFalse(any(c.startswith("voicemail remove") for c in self.commands))
        self.cfg["mailboxes"][0]["web_manage"]=False
        self.assertEqual(self.client.put("/api/state",headers=H,json={"revision":1,"config":self.cfg}).status_code,200)
        self.assertFalse(self.list(self.user)["can_manage"])
        self.assertEqual(self.action(row["id"],"delete",self.user).status_code,409)
    def tearDown(self):self.client.close();self.tmp.cleanup()
