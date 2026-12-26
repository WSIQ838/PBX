"""Native PostgreSQL core Store contract; manually invoked by disposable CI."""
import base64
from concurrent.futures import ThreadPoolExecutor
import io
from pathlib import Path
import os
import sys
import tempfile
import time
from unittest.mock import patch
import wave

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from config import Configuration,Network
from postgres_core_lab import PostgresCoreLabStore,CoreUnavailable
from store import Store,Conflict
from main import create_app
from fastapi.testclient import TestClient
from calendar_presence import CalendarPresence,CalendarSignal
from enrollment import Enrollments,EnrollmentRequest,DeviceEntry,DeviceRemove,EnrollmentBatch,EnrollmentBatchIssue
from branch_fleet import BranchFleet,SiteWrite,SiteAction,BranchReport
from branch_delivery import BranchDelivery,DeliveryIssue,DeliveryStage,DeliveryAction
from branch_capsule import seal,b64
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from messaging import Messaging,SendMessage,MessageConflict
from personal_messaging import PersonalMessaging,LineAssign,LineSend
from internal_chat import InternalChat,ChatSend,ChatRead,ChatConflict,ChatUnavailable
from accounts import (Accounts,Account,AccountWrite,Principal,Login,AuthError,
                      ContactWrite,MFAStart,MFAConfirm,totp)

def rejected(call,kind):
    try:
        call()
    except kind:
        return
    raise AssertionError("Expected refusal")


def run(root,password):
    store=PostgresCoreLabStore(root/"state",root/"generated",password)
    assert store.read()[0]==0
    assert not (root/"state"/"pbx.sqlite3").exists()
    rejected(lambda:Store(root/"state",root/"generated"),RuntimeError)
    # Typed source data is tested against the actual native runtime schema
    # and transactionally rolled back before the ordinary native Store tests.
    from postgres_core_rehearsal import rehearse
    import hashlib
    migration=Store(root/"migration-source",root/"migration-generated")
    preview_messaging=Messaging(migration,"preview","+12025550101",["+12025550102"],history=True)
    create_app(migration,"synthetic-migration-recovery-"+"z"*32,Network(),messaging=preview_messaging)
    wav=io.BytesIO()
    with wave.open(wav,"wb") as stream:
        stream.setparams((1,2,8000,0,"NONE","not compressed"))
        stream.writeframes(bytes(800))
    prompt=migration.upload_prompt("Synthetic migration WAV",base64.b64encode(wav.getvalue()).decode())
    cfg=Configuration.model_validate({"extensions":[{"number":"101","name":"Migrating","password":"z"*24}],
            "auto_attendants":[{"number":"201","name":"Menu","prompt":prompt,
                                "choices":[{"digit":"1","destination":"101"}],"fallback":"101"}]})
    migration.save(0,cfg)
    Accounts(migration).write(AccountWrite(account=Account(username="migration-user",display_name="Migration fixture",
        extension="101",password="Synthetic-migration-password-123"),create=True),Principal("local-recovery","admin",recovery=True))
    with migration.connect() as c:
        for rid in ("b"*32,"a"*32):
            c.execute("INSERT INTO message_attempts VALUES(?,?,?,?,?,?,?,?)",
                      (rid,123,"synthetic","+12025550102","preview","sms","","preview"))
            c.execute("INSERT INTO message_origins VALUES(?,?)",(rid,"+12025550101"))
    original=hashlib.sha256(migration.path.read_bytes()).hexdigest()
    preview=rehearse(migration.path,password,store.instance)
    assert preview["status"]=="native-constraints-rehearsal-rolled-back" and preview["source_revision"]==1
    assert rehearse(migration.path,password,store.instance)["source_digest"]==preview["source_digest"]
    assert hashlib.sha256(migration.path.read_bytes()).hexdigest()==original
    assert store.read()[0]==0
    with migration.connect() as c:
        c.execute("UPDATE accounts SET salt=?",(b"bad",))
    rejected(lambda:rehearse(migration.path,password,store.instance),CoreUnavailable)
    with store.connect() as c:
        assert c.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]==0
        assert c.execute("SELECT COUNT(*) FROM message_attempts").fetchone()[0]==0
    assert store.read()[0]==0
    print("Actual native constraint rehearsal, exact typed readback, explicit order, rejected invalid native account and complete rollback passed")

    data=Configuration.model_validate({"extensions":[{"number":"101","name":"Reception","password":"x"*24},{"number":"102","name":"Desk","password":"y"*24}]})
    assert store.save(0,data)[0]==1
    assert store.read()[1].extensions[0].password=="x"*24
    assert store.previous_revision()==0
    # Two simultaneous revision-checked saves cannot both succeed.
    def save(name):
        candidate=data.model_dump()
        candidate["extensions"][0]["name"]=name
        try:
            return store.save(1,Configuration.model_validate(candidate))[0]
        except Conflict:
            return "conflict"
    with ThreadPoolExecutor(max_workers=2) as executor:
        results=list(executor.map(save,["First","Second"]))
    assert results.count(2)==1 and results.count("conflict")==1
    assert store.previous_revision()==1
    with patch.object(store,"audit_event",side_effect=RuntimeError("synthetic rollback")):
        rejected(lambda:store.save(2,data),RuntimeError)
    assert store.read()[0]==2 and store.previous_revision()==1
    assert store.restore_previous(2,1)[0]==3
    assert store.read()[1].extensions[0].name=="Reception"
    preview=store.preview_sip_rotation(3,["101","102"])
    result=store.rotate_sip_passwords(3,["101","102"],preview["preview_digest"],"lab")
    assert result["revision"]==4 and len({r["password"] for r in result["credentials"]})==2
    assert store.rotate_sip_password(4,"101","lab")[0]==5
    assert store.generate(5,Network())==5 and store.generated_revision()==5
    out=io.BytesIO()
    with wave.open(out,"wb") as stream:
        stream.setparams((1,2,8000,0,"NONE","not compressed"))
        stream.writeframes(bytes(800))
    identifier=store.upload_prompt("Lab greeting",base64.b64encode(out.getvalue()).decode())
    assert len(store.prompt_list())==1 and store.read_prompt(identifier)
    assert store.remove_prompt(identifier,5,"lab") and store.prompt_list()==[]
    with store.connect() as conn:
        original_namespace=conn.execute("SELECT namespace FROM calendar_identity").fetchone()[0]
    reopened=PostgresCoreLabStore(root/"state",root/"generated",password)
    assert reopened.instance==store.instance and reopened.read()[0]==5
    with reopened.connect() as conn:
        assert conn.execute("SELECT namespace FROM calendar_identity").fetchone()[0]==original_namespace
    actions=[r["action"] for r in reopened.audit_log()]
    assert actions.count("save")==2 and "restore" in actions and "greeting-remove" in actions
    # The runtime role cannot modify identity, create tables or delete state.
    for sql in ("UPDATE schema_version SET version=1","DELETE FROM settings","CREATE TABLE pbx_core.unexpected(id integer)","CREATE TEMP TABLE unexpected(id integer)"):
        def disallowed():
            with store.connect() as conn:
                conn.execute(sql)
        rejected(disallowed,CoreUnavailable)
    assert reopened.read()[0]==5
    print("Native core Store: CAS/concurrency, rollback, secrets, generated config, prompt metadata/files, audit, stable identity and constrained role passed")
    accounts=Accounts(reopened)
    admin=Principal("local-recovery","admin",recovery=True)
    password="Synthetic-account-secret-123"
    def create(username,extension):
        accounts.write(AccountWrite(create=True,account=Account(username=username,display_name=username,
            extension=extension,password=password)),admin)
    create("lab-user","101")
    create("second-user","102")
    rejected(lambda:create("duplicate-user","101"),ValueError)
    # Both tuple and named-row access and dict conversion are used by
    # the original account implementation, not a replacement API.
    assert {r["username"] for r in accounts.list()}=={"lab-user","second-user"}
    rejected(lambda:accounts.login(Login(username="lab-user",password="wrong")),AuthError)
    raw,actor=accounts.login(Login(username="lab-user",password=password))
    assert accounts.resolve(raw)==actor and actor.extension=="101"
    # Fresh native schema supports the same transactional private journal.
    from browser_journal import BrowserJournal, JournalChange, JournalRecord, JournalConflict
    journal=BrowserJournal(reopened)
    assert journal.supported and not journal.read(actor,"Bearer "+raw)["enabled"]
    consent=journal.change(actor,"Bearer "+raw,JournalChange(action="enable",generation=""))
    observation=JournalRecord(event_id="a"*32,generation=consent["generation"],revision=5,
        direction="outgoing",peer="102",result="connected",connected_seconds=2)
    saved=journal.record(actor,"Bearer "+raw,observation)
    assert len(saved["entries"])==1 and saved["entries"][0]["peer"]=="102"
    assert journal.record(actor,"Bearer "+raw,observation)==saved
    changed=journal.change(actor,"Bearer "+raw,JournalChange(action="clear",generation=consent["generation"]))
    assert changed["entries"]==[] and changed["generation"]!=consent["generation"]
    rejected(lambda:journal.record(actor,"Bearer "+raw,observation),JournalConflict)
    assert accounts.own_contacts(actor)==[]
    private=accounts.write_contact(actor,ContactWrite(name="Private",number="+12025550101"))
    assert len(private)==1 and accounts.own_contacts(actor)==private
    shared=accounts.write_shared_contact(admin,ContactWrite(name="Shared",number="+12025550102"))
    assert len(shared)==1 and accounts.shared_contacts(actor)==shared
    # Core draft and accounts share the same lock and the assignment constraint.
    rejected(lambda:reopened.save(5,Configuration()),ValueError)
    assert reopened.read()[0]==5
    with accounts.conn() as c:
        row=c.execute("SELECT salt,password_hash FROM accounts WHERE username=?",("lab-user",)).fetchone()
        assert len(row["salt"])==16 and len(row["password_hash"])==32 and row["password_hash"]!=password.encode()
    now=int(time.time())
    with patch("accounts.time.time",return_value=now):
        secret=accounts.start_mfa(actor,MFAStart(password=password))["secret"]
        code=totp(secret,now//30)
        accounts.confirm_mfa(actor,MFAConfirm(code=code))
        with accounts.conn() as c:
            assert c.execute("SELECT private_call_journal FROM accounts WHERE username='lab-user'").fetchone()[0]=="{}"
        rejected(lambda:accounts.resolve(raw),AuthError)
        rejected(lambda:accounts.login(Login(username="lab-user",password=password,code=code)),AuthError)
    with patch("accounts.time.time",return_value=now+30):
        raw,actor=accounts.login(Login(username="lab-user",password=password,code=totp(secret,now//30+1)))
        assert actor.mfa
        accounts.write_oidc_binding("lab-provider","lab-user","synthetic-subject",admin)
        rejected(lambda:accounts.resolve(raw),AuthError)
        assert accounts.oidc_account("lab-provider","synthetic-subject")=="lab-user"
    with patch("accounts.time.time",return_value=now+60):
        raw,actor=accounts.login_oidc("lab-user","lab-provider","synthetic-subject",totp(secret,now//30+2))
        assert accounts.resolve(raw).mfa
        accounts.reset_mfa("lab-user",admin)
        rejected(lambda:accounts.resolve(raw),AuthError)
        rejected(lambda:accounts.oidc_account("lab-provider","synthetic-subject"),AuthError)
    # Equal-second sessions retain exact insertion ordering without SQLite rowid.
    with patch("accounts.time.time",return_value=now+90):
        tokens=[accounts.login(Login(username="second-user",password=password))[0] for _ in range(5)]
        rejected(lambda:accounts.resolve(tokens[0]),AuthError)
        for token in tokens[1:]:
            assert accounts.resolve(token).username=="second-user"
        accounts.logout(tokens[-1])
        rejected(lambda:accounts.resolve(tokens[-1]),AuthError)
    print("Native account assignment, hashed credentials, session revocation/order, MFA replay denial, OIDC binding and private/shared directory passed")
    # Two independently consenting synthetic accounts, on saved opted-in phones.
    cfg=reopened.read()[1].model_dump()
    for n in ("103","104"):
        cfg["extensions"].append({"number":n,"name":"Synthetic "+n,"password":"p"*24,"share_presence":True})
    assert reopened.save(5,Configuration.model_validate(cfg))[0]==6
    create("calendar-one","103")
    create("calendar-two","104")
    raw_a,a=accounts.login(Login(username="calendar-one",password=password))
    raw_b,b=accounts.login(Login(username="calendar-two",password=password))
    auth_a,auth_b="Bearer "+raw_a,"Bearer "+raw_b
    calendar=CalendarPresence(reopened,True)
    chat=InternalChat(reopened,True)
    grant=calendar.issue(a,auth_a,True)["token"]
    assert calendar.publish("Bearer "+grant,CalendarSignal(status="busy"))=={"accepted":True}
    assert calendar.directory(b,auth_b,6)=={"103":"busy"}
    assert chat.membership(a,auth_a,True)["joined"]
    assert chat.membership(b,auth_b,True)["joined"]
    aid=chat.status(b,auth_b)["peers"][0]["id"]
    bid=chat.status(a,auth_a)["peers"][0]["id"]
    request=ChatSend(peer=bid,request_id="a"*32,body="Synthetic chat only")
    assert chat.send(a,auth_a,request)["stored"]
    rejected(lambda:chat.send(a,auth_a,request),ChatConflict)
    assert chat.thread(b,auth_b,aid)["messages"][0]["direction"]=="incoming"
    chat.read(b,auth_b,ChatRead(peer=aid,messages=["a"*32]))
    assert chat.thread(a,auth_a,bid)["messages"][0]["read"]
    # Native trigger applies on configuration revision without erasing chat.
    assert reopened.save(6,reopened.read()[1])[0]==7
    rejected(lambda:calendar.publish("Bearer "+grant,CalendarSignal(status="free")),AuthError)
    assert chat.thread(a,auth_a,bid)["messages"]
    grant=calendar.issue(a,auth_a,True)["token"]
    # Account credential changes revoke both grants and chat rows in the
    # same transaction; previous identity cannot read or rejoin.
    accounts.write(AccountWrite(account=Account(username="calendar-one",display_name="Changed",
                extension="103",password="Different-synthetic-password-456")),admin)
    rejected(lambda:calendar.publish("Bearer "+grant,CalendarSignal(status="free")),AuthError)
    rejected(lambda:chat.status(a,auth_a),AuthError)
    rejected(lambda:chat.thread(b,auth_b,aid),ChatUnavailable)
    assert chat.status(b,auth_b)["peers"]==[]
    with reopened.connect() as c:
        assert c.execute("SELECT COUNT(*) FROM chat_messages").fetchone()[0]==0
        assert c.execute("SELECT COUNT(*) FROM calendar_signal_grants").fetchone()[0]==0
    print("Native calendar and chat: consent, message ordering/read scope, revision and account revocation triggers passed")
    # Existing production enrollment and inventory methods, no real phone.
    inventory=Enrollments(reopened)
    network=Network(external_host="pbx.example.invalid",sip_security="tls-srtp",sip_port=5061)
    assert reopened.generate(7,network)==7
    inventory.save_device(DeviceEntry(extension="103",asset_tag="Asset-A",model="Synthetic Yealink",
                          mac="021122334455",template="yealink-v73"),"lab")
    rejected(lambda:inventory.save_device(DeviceEntry(extension="104",asset_tag="asset-a",
             model="Synthetic",mac="021122334456"),"lab"),ValueError)
    invite=inventory.issue(EnrollmentRequest(revision=7,extension="103",format="yealink-v73",mac="021122334455"),network,"lab")
    token,file=invite["path"].split("/")[-2:]
    body,mime=inventory.claim(token,file,network)
    assert mime=="text/plain" and "account.1.auth_name = 103" in body
    rejected(lambda:inventory.claim(token,file,network),FileNotFoundError)
    assert inventory.inventory(network)["devices"][0]["current_claim"]
    inventory.save_device(DeviceEntry(extension="104",asset_tag="Asset-B",model="Synthetic Grandstream",
                          mac="021122334456",template="grandstream-gxp21xx"),"lab")
    batch=EnrollmentBatch(revision=7,extensions=["103","104"])
    reviewed=inventory.preview_batch(batch,network)
    issued=inventory.issue_batch(EnrollmentBatchIssue(**batch.model_dump(),digest=reviewed["digest"]),network,"lab")
    assert len(issued["issued"])==2
    rejected(lambda:inventory.issue_batch(EnrollmentBatchIssue(**batch.model_dump(),digest=reviewed["digest"]),network,"lab"),Conflict)
    for link in issued["issued"]:
        token,file=link["path"].split("/")[-2:]
        body,mime=inventory.claim(token,file,network)
        assert body and mime in ("text/plain","application/xml")
        rejected(lambda:inventory.claim(token,file,network),FileNotFoundError)
    inventory.remove_device(DeviceRemove(extension="104",version=1),"lab")
    print("Native batch enrollment atomic lease and two exact one-use profile claims passed")
    inventory.remove_device(DeviceRemove(extension="103",version=1),"lab")
    assert inventory.inventory(network)["devices"]==[]
    # Fleet credentials and separately scoped encrypted delivery.
    fleet=BranchFleet(reopened,True)
    delivery=BranchDelivery(reopened,fleet,True)
    site=fleet.write(admin,"",SiteWrite(name="Branch-A",expected_phones=1,confirmed=True))
    rejected(lambda:fleet.write(admin,"",SiteWrite(name="branch-a",expected_phones=1,confirmed=True)),ValueError)
    stamp=int(time.time())
    fleet.publish("Bearer "+site["credential"],BranchReport(sampled_at=stamp,expected_phones=1,
                  upstream_registered=1,desk_contacts=1,active_channels=0,active_calls=0))
    assert fleet.listing(admin,"")["sites"][0]["status"]=="healthy"
    recipient=X25519PrivateKey.generate()
    signer=Ed25519PrivateKey.generate()
    scope=dict(identifier=site["identifier"],site_version=site["version"],confirmed=True)
    separate=delivery.issue(admin,"",DeliveryIssue(**scope,revision=0,
                recipient=b64(recipient.public_key().public_bytes_raw()),
                signer=b64(signer.public_key().public_bytes_raw())))
    assert delivery.pull("Bearer "+separate["credential"])=={"capsule":None}
    capsule=seal(b"synthetic encrypted capsule",site["identifier"],1,1,
                 recipient.public_key().public_bytes_raw(),signer.private_bytes_raw())
    stage=delivery.stage(admin,"",DeliveryStage(**scope,revision=separate["revision"],capsule=capsule))
    assert delivery.pull("Bearer "+separate["credential"])["capsule"]==capsule
    delivery.action(admin,"",DeliveryAction(**scope,revision=stage["revision"]))
    assert delivery.pull("Bearer "+separate["credential"])=={"capsule":None}
    rotated=fleet.write(admin,"",SiteWrite(identifier=site["identifier"],version=site["version"],name="Branch-A",
                                           expected_phones=1,confirmed=True))
    rejected(lambda:delivery.pull("Bearer "+separate["credential"]),AuthError)
    fleet.action(admin,"",SiteAction(identifier=rotated["identifier"],version=rotated["version"],confirmed=True))
    assert fleet.listing(admin,"")["sites"][0]["status"]=="revoked"
    print("Native inventory, exact single-use enrollment, case-insensitive identity, fleet reporting, encrypted delivery and rotation passed")
    sender="+12025550110";peer="+12025550111";other="+12025550112"
    def forbidden_transport(*args,**kwargs):
        raise AssertionError("No external provider traffic is permitted")
    rejected(lambda:Messaging(reopened,"live",sender,[peer],transport=forbidden_transport),ValueError)
    messaging=Messaging(reopened,"preview",sender,[peer],history=True,transport=forbidden_transport,
                        additional_lines='{"'+other+'":["'+peer+'"]}')
    personal=PersonalMessaging(reopened,messaging,root/"inbox.sqlite3",True)
    initial=SendMessage(request_id="b"*32,to=peer,body="Synthetic preview",confirmed=True)
    assert messaging.send(initial,"lab")["status"]=="preview"
    rejected(lambda:messaging.send(initial,"lab"),MessageConflict)
    assert messaging.conversation(peer)[0][0]["body"]=="Synthetic preview"
    assignment=personal.assign(admin,"",LineAssign(username=b.username,extension=b.extension,revision=7,confirmed=True))
    grant=assignment["grant"]["id"]
    assert personal.status(b,auth_b)["grant_id"]==grant
    rejected(lambda:messaging.send(SendMessage(request_id="c"*32,to=peer,body="Blocked",confirmed=True),"lab"),MessageConflict)
    result=personal.send(b,auth_b,LineSend(grant_id=grant,request_id="d"*32,to=peer,body="Owner preview",confirmed=True))
    assert result["status"]=="preview"
    assert [m["body"] for m in personal.thread(b,auth_b,grant,peer)["messages"]]==["Owner preview"]
    other_raw,other_actor=accounts.login(Login(username="calendar-one",password="Different-synthetic-password-456"))
    other_auth="Bearer "+other_raw
    second=personal.assign(admin,"",LineAssign(username=other_actor.username,extension=other_actor.extension,
                           sender=other,revision=7,confirmed=True))["grant"]["id"]
    assert personal.send(other_actor,other_auth,LineSend(grant_id=second,request_id="e"*32,to=peer,
                          body="Other preview",confirmed=True))["status"]=="preview"
    assert [m["body"] for m in personal.thread(other_actor,other_auth,second,peer)["messages"]]==["Other preview"]
    # Account revocation removes only that owner's visibility grant/attempt
    # links; the other line stays assigned and no provider call is made.
    accounts.write(AccountWrite(account=Account(username=other_actor.username,display_name="Updated",
                   extension=other_actor.extension,password="Another-synthetic-password-789")),admin)
    assert personal.admin_status(other)["grant"] is None
    assert personal.admin_status(sender)["grant"]["id"]==grant
    personal.revoke(admin,"",grant)
    assert personal.status(b,auth_b)=={"enabled":False}
    with reopened.connect() as c:
        assert c.execute("SELECT COUNT(*) FROM portal_sms_attempts").fetchone()[0]==0
    print("Native preview-only messaging, origin/order, assigned-line isolation, history and transactional grant revocation passed")
    # Exercise actual admin HTTP API, NOT a replacement API or live server.
    # This project contains only synthetic state and local fixture files.
    token="synthetic-local-admin-token-"+"x"*32
    header={"Authorization":"Bearer "+token}
    app=create_app(reopened,token,network,cdr_path=root/"cdr.csv",
                   telemetry_path=root/"telemetry",voice_path=root/"voice",
                   messaging=messaging,inbox_path=root/"inbox.sqlite3",internal_chat_enabled=True,
                   personal_messaging_enabled=True,calendar_presence_enabled=True,
                   branch_fleet_enabled=True,branch_delivery_enabled=True)
    with TestClient(app,base_url="https://testserver") as client:
        assert client.get("/healthz").status_code==200
        assert client.get("/api/state").status_code==401
        state=client.get("/api/state",headers=header)
        assert state.status_code==200 and state.json()["revision"]==7
        assert "Different-synthetic-password" not in state.text
        # Recovery token controls edits; ordinary named user does not.
        login=client.post("/api/session/login",json={"username":"calendar-two","password":password})
        assert login.status_code==200,login.status_code
        user={"Authorization":"Bearer "+login.json()["token"]}
        assert client.get("/api/portal",headers=user).status_code==200
        assert client.get("/api/state",headers=user).status_code==403
        stale=client.put("/api/state",headers=header,json={"revision":6,"config":state.json()["config"]})
        assert stale.status_code==409
        passphrase="synthetic encrypted configuration backup passphrase"
        archive=client.post("/api/backup/export",headers=header,json={"passphrase":passphrase})
        assert archive.status_code==200 and archive.content.startswith(b"PBXBACKUP")
        assert b"calendar-two" not in archive.content
        restored=client.post("/api/backup/restore",headers=header,json={"revision":7,"passphrase":passphrase,
                        "archive":base64.b64encode(archive.content).decode()})
        assert restored.status_code==200,restored.status_code
        assert restored.json()["revision"]==8
        assert client.get("/api/portal",headers=user).status_code==401
        assert client.get("/api/state",headers=header).json()["generated_revision"]==7
        assert client.post("/api/session/login",json={"username":"calendar-two","password":password}).status_code==200
        # Explicit database failure is sanitized, no SQLite fallback.
        with patch.object(reopened,"read",side_effect=CoreUnavailable("synthetic internal detail")):
            failed=client.get("/api/state",headers=header)
            assert failed.status_code==503 and failed.json()=={"detail":"PBX state unavailable"}
    assert not (root/"state"/"pbx.sqlite3").exists()
    print("Native admin HTTP API authorization, stale revision, encrypted config backup/restore, session revocation, frozen generated state and sanitized database refusal passed")
    # Independent reader uses a completely different password and cannot
    # retrieve configuration, account data or write audit evidence.
    from audit_checkpoint import verify,compare
    from postgres_core_audit import create_postgres_checkpoint
    from postgres_core_lab import DB,PORT
    from postgres_cdr import read_password
    import psycopg
    audit_secret=Path(os.environ["PBX_CORE_LAB_AUDIT_PASSWORD_FILE"])
    key=Ed25519PrivateKey.generate()
    def checkpoint():
        return verify(create_postgres_checkpoint(audit_secret,key,"synthetic-core",reopened.instance),
                      key.public_key(),"synthetic-core")
    older=checkpoint()
    def failed_write():
        with reopened.connect() as c:
            reopened.audit_event(c,"synthetic-rolled-back",8)
            raise RuntimeError("rollback after inserting audit event")
    rejected(failed_write,RuntimeError)
    with reopened.connect() as c:
        reopened.audit_event(c,"synthetic-audit-success",8)
    newer=checkpoint()
    assert newer["events"][-1]["id"]==older["events"][-1]["id"]+1
    assert newer["events"][-1]["action"]=="synthetic-audit-success"
    assert compare(older,newer)["overlap"]==len(older["events"])
    rejected(lambda:create_postgres_checkpoint(audit_secret,key,"synthetic-core",
             "00000000-0000-0000-0000-000000000000"),CoreUnavailable)
    for sql in ("SELECT data FROM pbx_core.settings","SELECT * FROM pbx_core.accounts",
                "SELECT * FROM pbx_core.calendar_identity","DELETE FROM pbx_core.audit",
                "UPDATE pbx_core.settings SET revision=0","CREATE TEMP TABLE prohibited(id integer)"):
        def prohibited():
            with psycopg.connect(host="127.0.0.1",port=PORT,dbname=DB,user="pbx_core_lab_audit",
                                 password=read_password(audit_secret),connect_timeout=5) as conn:
                conn.execute(sql)
        rejected(prohibited,psycopg.errors.InsufficientPrivilege)
    assert checkpoint()["events"][-1]["action"]=="synthetic-audit-success"
    print("Independent native audit reader, signed overlap, no rollback gap, UUID pinning and least privilege passed")
    # Transfer the actual portable backup format in both directions using
    # independent synthetic stores. No direct data file copy or user secrets.
    sqlite=Store(root/"sqlite-source",root/"sqlite-source-generated")
    reverse=Store(root/"sqlite-target",root/"sqlite-target-generated")
    portable_password="Synthetic-portable-account-password-567"
    portable_sip="synthetic-portable-sip-secret"
    with TestClient(create_app(sqlite,token,Network())) as source, TestClient(app,base_url="https://testserver") as target:
        wav=source.post("/api/prompts",headers=header,json={"label":"Migration fixture","data":base64.b64encode(out.getvalue()).decode()})
        assert wav.status_code==200,wav.status_code
        prompt_id=wav.json()["identifier"]
        config={"extensions":[{"number":"770","name":"Portable desk","password":portable_sip}],
                "auto_attendants":[{"number":"771","name":"Portable menu","prompt":prompt_id,
                         "choices":[{"digit":"1","destination":"770"}],"fallback":"770"}]}
        assert source.put("/api/state",headers=header,json={"revision":0,"config":config}).status_code==200
        assert source.post("/api/accounts",headers=header,json={"create":True,"account":{
            "username":"portable-user","display_name":"Portable account","role":"user","extension":"770",
            "password":portable_password}}).status_code==200
        assert source.put("/api/shared-contacts",headers=header,json={"name":"Portable contact","number":"+12025550101"}).status_code==200
        encrypted=source.post("/api/backup/export",headers=header,json={"passphrase":passphrase})
        assert encrypted.status_code==200
        body={"revision":8,"passphrase":passphrase,"archive":base64.b64encode(encrypted.content).decode()}
        preview=target.post("/api/backup/preview",headers=header,json=body)
        assert preview.status_code==200 and preview.json()["greetings"]==1 and preview.json()["accounts"]==1
        assert reopened.read()[0]==8
        assert target.post("/api/backup/restore",headers=header,json={**body,"preview_digest":preview.json()["preview_digest"]}).status_code==200
        assert reopened.read()[0]==9 and reopened.read()[1].extensions[0].password==portable_sip
        assert reopened.read_prompt(prompt_id)==sqlite.read_prompt(prompt_id)
        assert target.post("/api/session/login",json={"username":"portable-user","password":portable_password}).status_code==200
        assert target.get("/api/state",headers=header).json()["generated_revision"]==7
        exported=target.post("/api/backup/export",headers=header,json={"passphrase":passphrase})
        assert exported.status_code==200
        with TestClient(create_app(reverse,token,Network())) as dest:
            body={"revision":0,"passphrase":passphrase,"archive":base64.b64encode(exported.content).decode()}
            preview=dest.post("/api/backup/preview",headers=header,json=body)
            assert preview.status_code==200 and preview.json()["shared_contacts"]==1
            assert dest.post("/api/backup/restore",headers=header,json={**body,"preview_digest":preview.json()["preview_digest"]}).status_code==200
            assert reverse.read()[1]==sqlite.read()[1]
            assert reverse.read_prompt(prompt_id)==sqlite.read_prompt(prompt_id)
            assert dest.post("/api/session/login",json={"username":"portable-user","password":portable_password}).status_code==200
        assert sqlite.read()[0]==1
    print("Authenticated portable SQLite-to-PostgreSQL and PostgreSQL-to-SQLite migration with accounts, prompts, contacts and preview binding passed")








if __name__=="__main__":
    with tempfile.TemporaryDirectory() as folder:
        run(Path(folder),Path(os.environ["PBX_CORE_LAB_APP_PASSWORD_FILE"]))
