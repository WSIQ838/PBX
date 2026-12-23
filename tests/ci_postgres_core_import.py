"""Exercise durable native migration on a separately provisioned empty target."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from postgres_core_lab import PostgresCoreLabStore,CoreUnavailable,MARKER,IMPORT_PENDING
from postgres_core_import import durable_import,preview,RECEIPT,Refused
from accounts import Accounts,AccountWrite,Account,Principal,Login
from messaging import Messaging
from test_postgres_core_import import fixture
from store import Store

def rejected(action,kind):
    try:action()
    except kind:return
    raise AssertionError("Expected refusal")

def run(root,password):
    probe=PostgresCoreLabStore(root/"probe-state",root/"probe-generated",password)
    assert probe.read()[0]==0
    source,prompt=fixture(root)
    Accounts(source).write(AccountWrite(account=Account(username="migration-user",
        display_name="Migration fixture",extension="101",password="Synthetic-migration-password-123"),
        create=True),Principal("local-recovery","admin",recovery=True))
    Messaging(source,"preview","+12025550101",["+12025550102"],history=True)
    with source.connect() as c:
        for rid in ("b"*32,"a"*32):
            c.execute("INSERT INTO message_attempts VALUES(?,?,?,?,?,?,?,?)",
                      (rid,123,"synthetic","+12025550102","preview","sms","","preview"))
            c.execute("INSERT INTO message_origins VALUES(?,?)",(rid,"+12025550101"))
    original=hashlib.sha256(source.path.read_bytes()).hexdigest()
    original_wav=source.read_prompt(prompt)
    plan=preview(source.path,probe.instance)
    state=root/"imported"
    rejected(lambda:durable_import(source.path,password,probe.instance,state,"wrong"),Refused)
    assert not state.exists() and probe.read()[0]==0
    result=durable_import(source.path,password,probe.instance,state,plan["plan_digest"])
    assert result["status"]=="committed-and-verified"
    assert not (state/IMPORT_PENDING).exists()
    assert (state/MARKER).read_text().strip()==probe.instance
    assert json.loads((state/RECEIPT).read_text())["plan_digest"]==plan["plan_digest"]
    assert hashlib.sha256(source.path.read_bytes()).hexdigest()==original
    runtime=PostgresCoreLabStore(state,root/"generated",password)
    assert runtime.read()==source.read()
    assert runtime.previous_revision()==0
    assert runtime.read_prompt(prompt)==original_wav
    assert not list((root/"generated").iterdir())
    rejected(lambda:Store(state,root/"generated"),RuntimeError)
    with runtime.connect() as c:
        assert [r[0] for r in c.execute("SELECT request_id FROM message_attempts ORDER BY attempt_order")]==["b"*32,"a"*32]
        c.execute("INSERT INTO message_attempts(request_id,timestamp,actor,recipient,mode,kind,provider_id,status) VALUES(?,?,?,?,?,?,?,?)",
                  ("c"*32,123,"synthetic","+12025550102","preview","sms","","preview"))
        assert [r[0] for r in c.execute("SELECT request_id FROM message_attempts ORDER BY attempt_order")]==["b"*32,"a"*32,"c"*32]
    # Login compatibility is asserted after the exact readback has passed.
    assert Accounts(runtime).login(Login(username="migration-user",password="Synthetic-migration-password-123"))
    rejected(lambda:durable_import(source.path,password,probe.instance,root/"second",plan["plan_digest"]),CoreUnavailable)
    assert (root/"second"/IMPORT_PENDING).exists()
    assert not (root/"second"/MARKER).exists()
    assert runtime.read()[0]==1
    if os.environ.get("PBX_CORE_RECOVERY_ARCHIVE"):
        from postgres_core_recovery import backup
        path=Path(os.environ["PBX_CORE_RECOVERY_ARCHIVE"])
        phrase="Synthetic-native-core-recovery-archive-only"
        with runtime.connect() as c:
            original_sessions=c.execute("SELECT COUNT(*) FROM account_sessions").fetchone()[0]
            assert original_sessions>=1
        archive=backup(state,password,probe.instance,path,phrase)
        assert archive["status"]=="encrypted-native-core-recovery-created"
        with runtime.connect() as c:
            assert c.execute("SELECT COUNT(*) FROM account_sessions").fetchone()[0]==original_sessions
        print("Actual native recovery archive created, source sessions unchanged")
    print("Durable native typed import, media, identity, later sequence, login and used-target refusal passed")

if __name__=="__main__":
    with tempfile.TemporaryDirectory() as folder:
        run(Path(folder),Path(os.environ["PBX_CORE_LAB_APP_PASSWORD_FILE"]))
