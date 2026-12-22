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
from config import Configuration,Network
from postgres_core_lab import PostgresCoreLabStore,CoreUnavailable
from store import Store,Conflict
from calendar_presence import CalendarPresence,CalendarSignal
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



if __name__=="__main__":
    with tempfile.TemporaryDirectory() as folder:
        run(Path(folder),Path(os.environ["PBX_CORE_LAB_APP_PASSWORD_FILE"]))
