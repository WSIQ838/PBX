"""Portable backup regression tests; no engine or phone changes."""
import base64
import io
from pathlib import Path
import sys
import tempfile
import unittest
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from main import create_app
from config import Network
from store import Store
from fastapi.testclient import TestClient
from backup import MAGIC

ROOT = "test-recovery-" + "a"*40
SIP = "sip-secret-" + "s"*30
PASSWORD = "Account-test-passphrase-12345"
PASSPHRASE = "Portable-encrypted-backup-test-passphrase"
HEADERS = {"Authorization": "Bearer " + ROOT}


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.source, self.client = self.setup_store("source")
        self.target, self.other = self.setup_store("target")

    def setup_store(self, name):
        root = self.root / name
        store = Store(root/"state", root/"generated")
        client = TestClient(create_app(store, ROOT, Network(), root/"cdr.csv", root/"status.txt"))
        self.add_extension(client)
        return store, client

    def tearDown(self):
        self.client.close()
        self.other.close()
        self.tmp.cleanup()

    def add_extension(self, client):
        result = client.put("/api/state", headers=HEADERS, json={"revision":0,"config":{
            "extensions":[{"number":"100","name":"Reception","password":SIP}]}})
        self.assertEqual(result.status_code, 200, result.text)

    def create_account(self, client, name, role="user"):
        r = client.post("/api/accounts",headers=HEADERS,json={"create":True,"account":{
            "username":name,"display_name":name,"role":role,"extension":"100" if role=="user" else "",
            "password":PASSWORD}})
        self.assertEqual(r.status_code,200,r.text)
        r = client.post("/api/session/login",json={"username":name,"password":PASSWORD})
        self.assertEqual(r.status_code,200,r.text)
        return {"Authorization":"Bearer "+r.json()["token"]}

    def export(self):
        r = self.client.post("/api/backup/export", headers=HEADERS, json={"passphrase":PASSPHRASE})
        self.assertEqual(r.status_code,200,r.text[:100] if r.status_code!=200 else "")
        self.assertTrue(r.content.startswith(MAGIC))
        self.assertNotIn(SIP.encode(),r.content)
        self.assertNotIn(PASSWORD.encode(),r.content)
        return r.content

    def restore(self, blob, revision=1, passphrase=PASSPHRASE, headers=HEADERS):
        return self.other.post("/api/backup/restore",headers=headers,json={"revision":revision,
            "passphrase":passphrase,"archive":base64.b64encode(blob).decode()})

    def test_cross_install_restore_and_session_revocation(self):
        self.create_account(self.client,"reception")
        old = self.create_account(self.other,"old-user")
        self.assertEqual(self.client.put("/api/shared-contacts",headers=HEADERS,json={"name":"New company directory","number":"+12025550101"}).status_code,200)
        self.assertEqual(self.other.put("/api/shared-contacts",headers=HEADERS,json={"name":"Old directory","number":"+12025550102"}).status_code,200)
        greeting=io.BytesIO()
        with wave.open(greeting,"wb") as wav:
            wav.setparams((1,2,8000,0,"NONE","not compressed"))
            wav.writeframes(bytes(800))
        r=self.client.post("/api/prompts",headers=HEADERS,json={"label":"Greeting","data":base64.b64encode(greeting.getvalue()).decode()})
        self.assertEqual(r.status_code,200,r.text)
        pid=r.json()["identifier"]
        state=self.source.read()[1].model_dump()
        state["auto_attendants"]=[{"number":"200","name":"Menu","prompt":pid,"choices":[{"digit":"1","destination":"100"}],"fallback":"100"}]
        r=self.client.put("/api/state",headers=HEADERS,json={"revision":1,"config":state})
        self.assertEqual(r.status_code,200,r.text)
        with self.target.connect() as c:
            c.execute("INSERT INTO chat_members VALUES(?,?,?)",("old-user","100","a"*32))
            c.execute("INSERT INTO chat_messages(id,sender,recipient,at,body) VALUES(?,?,?,?,?)",("b"*32,"a"*32,"c"*32,1,"old private message"))
        data=self.export()
        r=self.restore(data)
        with self.target.connect() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM chat_members").fetchone()[0],0)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM chat_messages").fetchone()[0],0)
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json(),{"revision":2,"status":"draft-restored"})
        rev,config=self.target.read()
        self.assertEqual(config.extensions[0].password,SIP)
        self.assertEqual(config.auto_attendants[0].prompt,pid)
        self.assertTrue((self.target.prompts/(pid+".wav")).is_file())
        self.assertEqual(self.other.get("/api/session",headers=old).status_code,401)
        login=self.other.post("/api/session/login",json={"username":"reception","password":PASSWORD})
        self.assertEqual(login.status_code,200,login.text)
        shared=self.other.get("/api/shared-contacts",headers={"Authorization":"Bearer "+login.json()["token"]}).json()["contacts"]
        self.assertEqual([x["number"] for x in shared],["+12025550101"])
        state=self.other.get("/api/state",headers=HEADERS).json()
        self.assertNotEqual(state["generated_revision"],rev)
        self.assertEqual(self.other.post("/api/generate",headers=HEADERS,json={"revision":rev}).status_code,200)
        self.assertIn("encrypted-backup-restore", [row["action"] for row in self.target.audit_log()])

    def test_read_only_preview_exact_archive_and_revision_binding(self):
        self.create_account(self.client,"preview-user")
        blob=self.export()
        body={"revision":1,"passphrase":PASSPHRASE,"archive":base64.b64encode(blob).decode()}
        admin=self.create_account(self.other,"named-admin","admin")
        after_account=self.target.audit_log()
        self.assertEqual(self.other.post("/api/backup/preview",headers=admin,json=body).status_code,403)
        self.assertEqual(self.other.post("/api/backup/preview",headers=HEADERS,
            json={**body,"revision":0}).status_code,409)
        self.assertEqual(self.other.post("/api/backup/preview",headers=HEADERS,
            json={**body,"passphrase":"Incorrect-backup-passphrase"}).status_code,422)
        response=self.other.post("/api/backup/preview",headers=HEADERS,json=body)
        self.assertEqual(response.status_code,200,response.text)
        result=response.json()
        self.assertEqual(result["extensions"],1)
        self.assertEqual(result["accounts"],1)
        self.assertNotIn("preview-user",response.text)
        self.assertNotIn(SIP,response.text)
        self.assertEqual(self.target.read()[0],1)
        self.assertEqual(self.target.audit_log(),after_account)
        self.assertEqual(self.other.post("/api/backup/restore",headers=HEADERS,
            json={**body,"preview_digest":"0"*64}).status_code,409)
        # Even a separately encrypted export of the same source is a different archive.
        another=self.export()
        self.assertEqual(self.other.post("/api/backup/restore",headers=HEADERS,
            json={**body,"archive":base64.b64encode(another).decode(),"preview_digest":result["preview_digest"]}).status_code,409)
        restored=self.other.post("/api/backup/restore",headers=HEADERS,
            json={**body,"preview_digest":result["preview_digest"]})
        self.assertEqual(restored.status_code,200,restored.text)
        self.assertEqual(self.target.read()[0],2)
        self.assertEqual(self.other.post("/api/backup/restore",headers=HEADERS,
            json={**body,"preview_digest":result["preview_digest"]}).status_code,409)

    def test_invalid_tampered_stale_and_unauthorized_archives(self):
        admin=self.create_account(self.client,"named-admin","admin")
        r=self.client.post("/api/backup/export",headers=admin,json={"passphrase":PASSPHRASE})
        self.assertEqual(r.status_code,403)
        blob=self.export()
        self.assertEqual(self.restore(blob,headers=admin).status_code,403)
        self.assertEqual(self.restore(blob,passphrase="incorrect-test-passphrase").status_code,422)
        self.assertEqual(self.restore(blob[:-1]+bytes([blob[-1]^1])).status_code,422)
        self.assertEqual(self.restore(blob,revision=0).status_code,409)
        self.assertEqual(self.restore(b"not a backup").status_code,422)
        self.assertEqual(self.target.read()[0],1)
        self.assertEqual(self.other.post("/api/backup/export",headers=HEADERS,json={"passphrase":" "*18}).status_code,422)


if __name__ == "__main__":
    unittest.main()
