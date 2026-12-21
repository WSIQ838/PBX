"""Named-account security regression tests (no SIP or external activity)."""
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from accounts import totp, accepted_step, session_digest, ATTEMPT_WINDOW
from config import Network
from main import create_app
from store import Store
from fastapi.testclient import TestClient

RECOVERY="test-recovery-"+"a"*40
PASSWORD="Local-test-passphrase-12345"
SIP="test-sip-secret-"+("x"*20)


class AccountTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        root=Path(self.tmp.name)
        self.store=Store(root/"state",root/"generated")
        self.client=TestClient(create_app(self.store,RECOVERY,Network(),root/"cdr.csv",root/"status.txt"))
        self.headers={"Authorization":"Bearer "+RECOVERY}
        r=self.client.put("/api/state",headers=self.headers,json={"revision":0,"config":{"extensions":[
            {"number":"100","name":"Reception","password":SIP},{"number":"101","name":"Office","password":SIP}]}})
        self.assertEqual(r.status_code,200)

    def tearDown(self):
        self.client.close()
        self.tmp.cleanup()

    def create(self,name,role="user",extension="100"):
        response=self.client.post("/api/accounts",headers=self.headers,json={"create":True,"account":{
            "username":name,"display_name":name,"department":"Support","role":role,
            "extension":extension if role=="user" else "","password":PASSWORD,"enabled":True}})
        self.assertEqual(response.status_code,200,response.text)
        self.assertNotIn(PASSWORD,response.text)

    def login(self,name,code="",password=PASSWORD):
        response=self.client.post("/api/session/login",json={"username":name,"password":password,"code":code})
        self.assertEqual(response.status_code,200,response.text)
        return {"Authorization":"Bearer "+response.json()["token"]}

    def test_roles_scoped_portal_and_reference_protection(self):
        self.create("desk")
        headers=self.login("desk")
        self.assertEqual(self.client.get("/api/session",headers=headers).json()["extension"],"100")
        for path in ("/api/state","/api/accounts","/api/audit","/api/calls","/api/calls/export","/api/queue-history","/api/queue-history/export","/api/engine","/api/prompts/custom-"+"a"*64):
            self.assertEqual(self.client.get(path,headers=headers).status_code,403)
        portal=self.client.get("/api/portal",headers=headers).json()
        self.assertEqual(portal["extension"]["number"],"100")
        self.assertNotIn("password",portal["extension"])
        self.assertNotIn(SIP,str(portal))
        opts={"revision":portal["revision"],"do_not_disturb":True,"forward_mode":"always","forward_to":"101","ring_timeout":30}
        self.assertEqual(self.client.put("/api/portal",headers=headers,json={**opts,"extension":"101"}).status_code,422)
        self.assertEqual(self.client.put("/api/portal",headers=headers,json=opts).status_code,200)
        self.assertEqual(self.client.put("/api/portal",headers=headers,json=opts).status_code,409)
        rev,cfg=self.store.read()
        self.assertTrue(cfg.extensions[0].do_not_disturb)
        self.assertFalse(cfg.extensions[1].do_not_disturb)
        self.assertEqual(cfg.extensions[0].password,SIP)
        self.assertEqual(self.client.post("/api/generate",headers=headers,json={"revision":rev}).status_code,403)
        data=cfg.model_dump();data["extensions"]=[data["extensions"][1]]
        self.assertEqual(self.client.put("/api/state",headers=self.headers,json={"revision":rev,"config":data}).status_code,422)
        self.assertEqual(self.store.audit_log()[0]["actor"],"desk")

    def test_private_directory_favorites_and_opt_in_presence(self):
        import json
        self.create("desk")
        self.create("office",extension="101")
        desk=self.login("desk")
        office=self.login("office")
        url="/api/portal/favorites"
        self.assertEqual(self.client.put(url,headers=self.headers,json={"number":"101","favorite":True}).status_code,403)
        self.assertEqual(self.client.put(url,headers=desk,json={"number":"100","favorite":True}).status_code,422)
        self.assertEqual(self.client.put(url,headers=desk,json={"number":"999","favorite":True}).status_code,422)
        self.assertEqual(self.client.put(url,headers=desk,json={"number":"101","favorite":True}).json()["favorites"],["101"])
        def directory(h):
            return {row["number"]:row for row in self.client.get("/api/portal",headers=h).json()["directory"]}
        self.assertTrue(directory(desk)["101"]["favorite"])
        self.assertFalse(directory(office)["101"]["favorite"])
        self.assertEqual(directory(desk)["101"]["presence"],"private")
        state=self.client.get("/api/portal",headers=office).json()
        body={"revision":state["revision"],"do_not_disturb":False,"forward_mode":"off","forward_to":"","ring_timeout":25,"share_presence":True}
        self.assertEqual(self.client.put("/api/portal",headers=office,json=body).status_code,200)
        self.assertEqual(directory(desk)["101"]["presence"],"unknown")
        revision,cfg=self.store.read()
        self.store.generate(revision,Network())
        path=(self.store.generated/"current").resolve()
        metadata=json.loads((path/"revision.json").read_text())
        report=Path(self.tmp.name)/"status.txt"
        report.write_text(f"{int(time.time())}\nSnapshot identity at startup: {path.name}\nSnapshot metadata at startup: "+json.dumps(metadata)+
            "\n=== SIP endpoints ===\n Endpoint: 100/100 Not in use 0 of inf\n Endpoint: 101/101 In use 1 of inf\n Endpoint: carrier/999 Busy 1 of inf\n=== SIP contacts ===\n Contact: private-secret-ip")
        rows=directory(desk)
        self.assertEqual(rows["101"]["presence"],"busy")
        self.assertEqual(rows["100"]["presence"],"private")
        self.assertNotIn("private-secret-ip",str(rows))
        self.assertEqual(self.client.put(url,headers=desk,json={"number":"101","favorite":False}).json()["favorites"],[])
        self.assertFalse(directory(desk)["101"]["favorite"])
        self.assertEqual(self.client.put("/api/portal",headers=office,json={**body,"revision":revision,"share_presence":False}).status_code,200)
        self.assertEqual(directory(desk)["101"]["presence"],"private")

    def test_declared_availability_is_opt_in_scoped_expiring_and_revision_bound(self):
        self.create("desk")
        self.create("office",extension="101")
        desk=self.login("desk");office=self.login("office")
        path="/api/portal/availability"
        body={"status":"meeting","minutes":30}
        self.assertEqual(self.client.put(path,headers=self.headers,json=body).status_code,403)
        self.assertEqual(self.client.put(path,headers=office,json=body).status_code,422)
        rev=self.store.read()[0]
        preferences={"revision":rev,"do_not_disturb":False,"forward_mode":"off","forward_to":"","ring_timeout":25,"share_presence":True}
        self.assertEqual(self.client.put("/api/portal",headers=office,json=preferences).status_code,200)
        rev=self.store.read()[0]
        self.assertEqual(self.client.put(path,headers=office,json={**body,"extension":"100"}).status_code,422)
        self.assertEqual(self.client.put(path,headers=office,json={**body,"minutes":481}).status_code,422)
        r=self.client.put(path,headers=office,json=body)
        self.assertEqual(r.status_code,200,r.text)
        declared=r.json()["availability"]
        self.assertEqual(declared["status"],"meeting")
        self.assertLessEqual(declared["expires"],int(time.time())+1800)
        d=self.client.get("/api/portal",headers=desk).json()
        lookup={row["number"]:row for row in d["directory"]}
        self.assertEqual(lookup["101"]["declared_availability"],declared)
        self.assertEqual(lookup["101"]["presence"],"unknown")
        self.assertIsNone(d["my_availability"])
        self.assertEqual(self.store.read()[0],rev)
        self.assertEqual(self.store.read()[1].extensions[1].do_not_disturb,False)
        with self.store.connect() as c:c.execute("UPDATE declared_availability SET expires=0 WHERE username='office'")
        self.assertIsNone(self.client.get("/api/portal",headers=office).json()["my_availability"])
        self.assertEqual(self.client.put(path,headers=office,json=body).status_code,200)
        self.assertEqual(self.client.put("/api/portal",headers=office,json={**preferences,"revision":rev,"share_presence":False}).status_code,200)
        self.assertIsNone(self.client.get("/api/portal",headers=office).json()["my_availability"])
        rev=self.store.read()[0]
        self.assertEqual(self.client.put("/api/portal",headers=office,json={**preferences,"revision":rev}).status_code,200)
        self.assertIsNone(self.client.get("/api/portal",headers=office).json()["my_availability"])
        self.assertEqual(self.client.put(path,headers=office,json=body).status_code,200)
        self.assertIsNone(self.client.put(path,headers=office,json={"status":"clear"}).json()["availability"])
        self.assertEqual(self.client.put(path,headers=office,json=body).status_code,200)
        disable={"username":"office","display_name":"Office","role":"user","extension":"101","enabled":False}
        self.assertEqual(self.client.post("/api/accounts",headers=self.headers,json={"create":False,"account":disable}).status_code,200)
        with self.store.connect() as c:self.assertEqual(c.execute("SELECT COUNT(*) FROM declared_availability").fetchone()[0],0)

    def test_bulk_rotation_preview_atomic_selection_and_one_time_secret(self):
        rev,cfg=self.store.read()
        data=cfg.model_dump()
        data["extensions"].append({"number":"102","name":"Unselected","password":SIP,"share_presence":True})
        self.assertEqual(self.client.put("/api/state",headers=self.headers,json={"revision":rev,"config":data}).status_code,200)
        rev,before=self.store.read()
        self.store.generate(rev,Network())
        snapshot=(self.store.generated/"current"/"pjsip.conf").read_text()
        self.create("desk");desk=self.login("desk")
        self.create("ops","operator");ops=self.login("ops")
        self.create("admin-user","admin");admin=self.login("admin-user")
        preview="/api/provisioning/bulk-rotation/preview";apply="/api/provisioning/bulk-rotation"
        body={"revision":rev,"extensions":["101","100"]}
        self.assertEqual(self.client.post(preview,json=body).status_code,401)
        for actor in (desk,ops):
            self.assertEqual(self.client.post(preview,headers=actor,json=body).status_code,403)
            self.assertEqual(self.client.post(apply,headers=actor,json={**body,"preview_digest":"a"*64,"confirmed":True}).status_code,403)
        for numbers in (["100"],["100","100"],["100","999"],["100","103"]):
            self.assertEqual(self.client.post(preview,headers=admin,json={**body,"extensions":numbers}).status_code,422)
        response=self.client.post(preview,headers=admin,json=body)
        self.assertEqual(response.status_code,200,response.text);self.assertNotIn(SIP,response.text)
        plan=response.json()
        self.assertEqual(plan["extensions"],[{"number":"100","name":"Reception"},{"number":"101","name":"Office"}])
        self.assertEqual(self.store.read()[0],rev)
        approved={**body,"preview_digest":plan["preview_digest"],"confirmed":True}
        for bad,status in (({**approved,"confirmed":False},422),({**approved,"confirmed":1},422),
                           ({**approved,"extensions":["100","102"]},409),({**approved,"preview_digest":"b"*64},409),
                           ({**approved,"revision":rev-1},409)):
            self.assertEqual(self.client.post(apply,headers=admin,json=bad).status_code,status)
            self.assertEqual(self.store.read()[0],rev)
        response=self.client.post(apply,headers=admin,json=approved)
        self.assertEqual(response.status_code,200,response.text);self.assertEqual(response.headers["cache-control"],"no-store")
        result=response.json()
        self.assertEqual(result["revision"],rev+1);self.assertEqual(result["status"],"draft-rotated")
        credentials={c["number"]:c["password"] for c in result["credentials"]}
        self.assertEqual(set(credentials),{"100","101"});self.assertEqual(len(set(credentials.values())),2)
        actual,new=self.store.read()
        self.assertEqual(actual,rev+1)
        expected=before.model_dump()
        for phone in expected["extensions"]:
            if phone["number"] in credentials:phone["password"]=credentials[phone["number"]]
        self.assertEqual(new.model_dump(),expected)
        self.assertEqual(self.store.generated_revision(),rev)
        self.assertEqual((self.store.generated/"current"/"pjsip.conf").read_text(),snapshot)
        self.assertEqual(self.client.post(apply,headers=admin,json=approved).status_code,409)
        self.assertEqual(self.store.previous_revision(),rev)
        audit=self.store.audit_log()[0]
        self.assertEqual((audit["action"],audit["actor"],audit["subject"]),("sip-credential-bulk-rotate","admin-user","2"))
        for pw in credentials.values():
            self.assertNotEqual(pw,SIP);self.assertRegex(pw,r"^[a-f0-9]{48}$")
            self.assertNotIn(pw,str(self.store.audit_log()))
            self.assertNotIn(pw,self.client.get("/api/state",headers=admin).text)
            self.assertNotIn(pw,self.client.get("/api/provisioning/100",headers=admin).text)
            self.assertNotIn(pw,self.client.get("/api/portal",headers=desk).text)

    def test_phone_setup_scope_and_revision_checked_rotation(self):
        self.create("desk")
        h=self.login("desk")
        rev=self.store.read()[0]
        self.assertEqual(self.client.get("/api/provisioning/100",headers=h).status_code,403)
        self.assertEqual(self.client.post("/api/provisioning/rotate",headers=h,json={"revision":rev,"extension":"100"}).status_code,403)
        self.assertEqual(self.client.get("/api/portal",headers=h).json()["phone_profile"]["extension"],"100")
        self.create("monitor","operator")
        self.assertEqual(self.client.get("/api/provisioning/100",headers=self.login("monitor")).status_code,403)
        self.create("admin-user","admin")
        admin=self.login("admin-user")
        setup=self.client.get("/api/provisioning/100",headers=admin)
        self.assertEqual(setup.status_code,200)
        self.assertNotIn(SIP,setup.text)
        self.assertEqual(setup.json()["profile"]["transport"],"UDP")
        self.assertEqual(self.client.get("/api/provisioning/999",headers=admin).status_code,404)
        self.assertEqual(self.client.post("/api/provisioning/rotate",headers=admin,json={"revision":rev-1,"extension":"100"}).status_code,409)
        result=self.client.post("/api/provisioning/rotate",headers=admin,json={"revision":rev,"extension":"100"})
        self.assertEqual(result.status_code,200,result.text)
        self.assertEqual(result.headers["cache-control"],"no-store")
        password=result.json()["password"]
        self.assertEqual(len(password),48)
        self.assertNotEqual(password,SIP)
        actual,cfg=self.store.read()
        self.assertEqual(actual,rev+1)
        self.assertEqual(cfg.extensions[0].password,password)
        self.assertEqual(cfg.extensions[1].password,SIP)
        self.assertNotIn(password,self.client.get("/api/state",headers=admin).text)
        self.assertNotIn(password,self.client.get("/api/provisioning/100",headers=admin).text)
        self.assertNotIn(password,self.client.get("/api/portal",headers=h).text)
        self.assertNotIn(password,str(self.store.audit_log()))
        audit=self.store.audit_log()[0]
        self.assertEqual((audit["action"],audit["actor"],audit["subject"]),("sip-credential-rotate","admin-user","100"))
        self.assertIsNone(self.store.generated_revision())
        self.assertEqual(self.client.post("/api/provisioning/rotate",headers=admin,json={"revision":rev,"extension":"100"}).status_code,409)

    def test_personal_queue_codes_only_for_own_membership(self):
        rev,cfg=self.store.read()
        data=cfg.model_dump()
        data["queues"]=[{"number":"200","name":"Support","members":["100"],"agent_controls":True},
                        {"number":"201","name":"Other","members":["101"],"agent_controls":True,"dynamic_membership":True},
                        {"number":"202","name":"Disabled","members":["100"]},
                        {"number":"203","name":"Dynamic","members":["100"],"dynamic_membership":True}]
        self.assertEqual(self.client.put("/api/state",headers=self.headers,json={"revision":rev,"config":data}).status_code,200)
        self.create("desk")
        h=self.login("desk")
        portal=self.client.get("/api/portal",headers=h).json()
        self.assertEqual(portal["queue_controls"],[{"number":"200","name":"Support","pause_code":"*45200","resume_code":"*46200"},
                          {"number":"203","name":"Dynamic","login_code":"*47203","logout_code":"*48203"}])
        opts={"revision":portal["revision"],"do_not_disturb":True,"forward_mode":"off","forward_to":"","ring_timeout":25}
        self.assertEqual(self.client.put("/api/portal",headers=h,json={**opts,"queue_controls":[]}).status_code,422)
        updated=self.client.put("/api/portal",headers=h,json=opts)
        self.assertEqual(updated.status_code,200,updated.text)
        self.assertEqual(updated.json()["queue_controls"],[])

    def test_operator_and_account_update_revoke_session(self):
        self.create("monitor","operator")
        h=self.login("monitor")
        self.assertEqual(self.client.get("/api/engine",headers=h).status_code,200)
        self.assertEqual(self.client.get("/api/calls",headers=h).status_code,200)
        self.assertEqual(self.client.get("/api/calls/export",headers=h).status_code,200)
        self.assertEqual(self.client.get("/api/queue-history",headers=h).status_code,200)
        self.assertEqual(self.client.get("/api/queue-history/export",headers=h).status_code,409) # no eligible rows
        self.assertEqual(self.client.get("/api/state",headers=h).status_code,403)
        self.assertEqual(self.client.get("/api/portal",headers=h).status_code,403)
        self.assertEqual(self.client.get("/api/prompts/custom-"+"a"*64,headers=h).status_code,403)
        self.assertEqual(self.client.post("/api/accounts",headers=h,json={"create":False,"account":{
            "username":"monitor","display_name":"Monitor","role":"admin"}}).status_code,403)
        self.assertEqual(self.client.post("/api/accounts",headers=self.headers,json={"account":{
            "username":"monitor","display_name":"Monitor","role":"operator","enabled":False}}).status_code,200)
        self.assertEqual(self.client.get("/api/engine",headers=h).status_code,401)

    def test_admin_audit_logout_and_session_storage(self):
        self.create("admin-user","admin")
        h=self.login("admin-user")
        self.assertEqual(self.client.get("/api/state",headers=h).status_code,200)
        rev=self.store.read()[0]
        self.assertEqual(self.client.post("/api/generate",headers=h,json={"revision":rev}).status_code,200)
        self.assertEqual(self.store.audit_log()[0]["actor"],"admin-user")
        self.assertEqual(self.client.post("/api/accounts/reset-mfa",headers=h,json={"username":"admin-user"}).status_code,403)
        token=h["Authorization"][7:]
        with self.store.connect() as c:
            digest=c.execute("SELECT digest FROM account_sessions WHERE username='admin-user'").fetchone()[0]
            salt,kh=c.execute("SELECT salt,password_hash FROM accounts WHERE username='admin-user'").fetchone()
            self.assertEqual(digest,session_digest(token))
            self.assertEqual(len(salt),16)
            self.assertNotEqual(kh,PASSWORD.encode())
        self.assertEqual(self.client.post("/api/session/logout",headers=h,json={}).status_code,200)
        self.assertEqual(self.client.get("/api/state",headers=h).status_code,401)

    def test_mfa_enrollment_replay_and_recovery(self):
        self.create("mfa-user","admin")
        h=self.login("mfa-user")
        start=self.client.post("/api/session/mfa/start",headers=h,json={"password":PASSWORD})
        self.assertEqual(start.status_code,200,start.text)
        secret=start.json()["secret"]
        current=int(time.time())
        with patch("accounts.time.time",return_value=current):
            step=current//30
            code=totp(secret,step)
            self.assertEqual(self.client.post("/api/session/mfa/confirm",headers=h,json={"code":code}).status_code,200)
            self.assertEqual(self.client.get("/api/session",headers=h).status_code,401)
            self.assertEqual(self.client.post("/api/session/login",json={"username":"mfa-user","password":PASSWORD,"code":code}).status_code,401)
        with patch("accounts.time.time",return_value=current+30):
            h2=self.login("mfa-user",totp(secret,step+1))
            self.assertTrue(self.client.get("/api/session",headers=h2).json()["mfa"])
            self.assertEqual(self.client.post("/api/session/login",json={"username":"mfa-user","password":PASSWORD,"code":totp(secret,step+1)}).status_code,401)
            self.assertEqual(self.client.post("/api/accounts/reset-mfa",headers=self.headers,json={"username":"mfa-user"}).status_code,200)
            self.assertEqual(self.client.get("/api/session",headers=h2).status_code,401)
            self.assertEqual(self.client.get("/api/session",headers=self.login("mfa-user")).json()["mfa"],False)

    def test_mandatory_mfa_policy_scopes_existing_sessions_and_enrollment(self):
        self.create("policy-admin","admin")
        self.create("policy-operator","operator")
        self.create("policy-user")
        admin=self.login("policy-admin");operator=self.login("policy-operator");user=self.login("policy-user")
        with TestClient(create_app(self.store,RECOVERY,Network(),mfa_policy="privileged")) as restricted:
            self.assertTrue(restricted.get("/api/session",headers=admin).json()["mfa_required"])
            self.assertTrue(restricted.get("/api/session",headers=operator).json()["mfa_required"])
            self.assertFalse(restricted.get("/api/session",headers=user).json()["mfa_required"])
            self.assertEqual(restricted.get("/api/portal",headers=user).status_code,200)
            for path in ("/api/state","/api/accounts","/api/recordings","/api/engine"):
                self.assertEqual(restricted.get(path,headers=admin).status_code,403,path)
            self.assertEqual(restricted.get("/api/engine",headers=operator).status_code,403)
            self.assertEqual(restricted.get("/api/state",headers=self.headers).status_code,200)
            self.assertFalse(restricted.get("/api/session",headers=self.headers).json()["mfa_required"])
            self.assertEqual(restricted.post("/api/session/password",headers=admin,json={"current_password":PASSWORD,"new_password":"New-strong-password-12345"}).status_code,403)
            self.assertEqual(restricted.post("/api/generate",headers=admin,json={"revision":1}).status_code,403)
            self.assertEqual(restricted.post("/api/session/mfa/start",headers=self.headers,json={"password":PASSWORD}).status_code,403)
            start=restricted.post("/api/session/mfa/start",headers=admin,json={"password":PASSWORD})
            self.assertEqual(start.status_code,200,start.text)
            secret=start.json()["secret"];now=int(time.time())
            with patch("accounts.time.time",return_value=now):
                self.assertEqual(restricted.post("/api/session/mfa/confirm",headers=admin,json={"code":totp(secret,now//30)}).status_code,200)
                self.assertEqual(restricted.get("/api/session",headers=admin).status_code,401)
            with patch("accounts.time.time",return_value=now+30):
                login=restricted.post("/api/session/login",json={"username":"policy-admin","password":PASSWORD,"code":totp(secret,now//30+1)})
                self.assertEqual(login.status_code,200,login.text)
                self.assertFalse(login.json()["account"]["mfa_required"])
                auth={"Authorization":"Bearer "+login.json()["token"]}
                self.assertEqual(restricted.get("/api/state",headers=auth).status_code,200)
                self.assertEqual(restricted.post("/api/accounts/reset-mfa",headers=self.headers,json={"username":"policy-admin"}).status_code,200)
                self.assertEqual(restricted.get("/api/state",headers=auth).status_code,401)
                login=restricted.post("/api/session/login",json={"username":"policy-admin","password":PASSWORD})
                self.assertTrue(login.json()["account"]["mfa_required"])
                auth={"Authorization":"Bearer "+login.json()["token"]}
                self.assertEqual(restricted.get("/api/state",headers=auth).status_code,403)
                self.assertEqual(restricted.post("/api/session/logout",headers=auth,json={}).status_code,200)
        with TestClient(create_app(self.store,RECOVERY,Network(),mfa_policy="all")) as restricted:
            self.assertTrue(restricted.get("/api/session",headers=user).json()["mfa_required"])
            self.assertEqual(restricted.get("/api/portal",headers=user).status_code,403)
        with self.assertRaises(RuntimeError):
            create_app(self.store,RECOVERY,Network(),mfa_policy="typo")

    def test_password_change_and_idle_expiry(self):
        self.create("desk")
        h=self.login("desk")
        new="Stronger-new-passphrase-for-test"
        response=self.client.post("/api/session/password",headers=h,json={"current_password":PASSWORD,"new_password":new})
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(self.client.get("/api/session",headers=h).status_code,401)
        h2=self.login("desk",password=new)
        with self.store.connect() as c:
            c.execute("UPDATE account_sessions SET last_seen=? WHERE username='desk'",(int(time.time())-1900,))
        self.assertEqual(self.client.get("/api/session",headers=h2).status_code,401)

    def test_throttling_and_duplicate_assignments(self):
        self.create("desk")
        duplicate=self.client.post("/api/accounts",headers=self.headers,json={"create":True,"account":{
            "username":"other","display_name":"Other","role":"user","extension":"100","password":PASSWORD}})
        self.assertEqual(duplicate.status_code,422)
        with self.store.connect() as c:
            c.executemany("INSERT INTO login_attempts VALUES(?,?)",[("desk",int(time.time()))]*8)
        self.assertEqual(self.client.post("/api/session/login",json={"username":"desk","password":PASSWORD}).status_code,429)

    def test_rfc_totp_vector(self):
        # RFC 6238 SHA-1 8-digit vector for time 59: 94287082; six-digit truncation.
        self.assertEqual(totp("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ",1),"287082")
        self.assertIsNone(accepted_step("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ","287082",1,59))

if __name__=="__main__":
    unittest.main()
