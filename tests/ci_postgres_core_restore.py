"""Actual fresh native recovery target; all input comes from disposable CI."""
import json
import os
from pathlib import Path
import sys
import tempfile
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/"tools"),str(ROOT/"backend")]
from postgres_core_recovery import preview,restore,Refused,RECEIPT
from postgres_core_lab import PostgresCoreLabStore,CoreUnavailable,MARKER,IMPORT_PENDING
from postgres_stage import EMPTY_REQUIRED
from accounts import Accounts,Login

def reject(call,kind):
    try:call()
    except kind:return
    raise AssertionError("Expected refusal")

def run(root,password,archive):
    phrase="Synthetic-native-core-recovery-archive-only"
    probe=PostgresCoreLabStore(root/"probe",root/"probe-generated",password)
    assert probe.read()[0]==0
    with probe.connect() as c:
        original_calendar=c.execute("SELECT namespace FROM calendar_identity WHERE id=1").fetchone()
    planned=preview(archive,phrase,probe.instance)
    assert planned["source_uuid"]!=probe.instance and planned["source_revision"]==1
    state=root/"restored"
    reject(lambda:restore(archive,phrase,password,probe.instance,state,"wrong"),Refused)
    assert not state.exists()
    result=restore(archive,phrase,password,probe.instance,state,planned["plan_digest"])
    assert result["status"]=="committed-and-verified"
    assert (state/MARKER).read_text().strip()==probe.instance and not (state/IMPORT_PENDING).exists()
    assert json.loads((state/RECEIPT).read_text())["archive_sha256"]==planned["archive_sha256"]
    runtime=PostgresCoreLabStore(state,root/"generated",password)
    assert runtime.read()[0]==1
    assert runtime.previous_revision()==0
    prompts=runtime.prompt_list()
    assert len(prompts)==1 and runtime.read_prompt(prompts[0]["id"])
    with runtime.connect() as c:
        for table in EMPTY_REQUIRED:
            assert c.execute("SELECT COUNT(*) FROM "+table).fetchone()[0]==0
        assert c.execute("SELECT namespace FROM calendar_identity WHERE id=1").fetchone()==original_calendar
        assert [row[0] for row in c.execute("SELECT request_id FROM message_attempts ORDER BY attempt_order")]==["b"*32,"a"*32,"c"*32]
        assert c.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]==1
    assert Accounts(runtime).login(Login(username="migration-user",password="Synthetic-migration-password-123"))
    with runtime.connect() as c:
        c.execute("INSERT INTO message_attempts(request_id,timestamp,actor,recipient,mode,kind,provider_id,status) VALUES(?,?,?,?,?,?,?,?)",
                  ("d"*32,123,"synthetic","+12025550102","preview","sms","","preview"))
        assert [row[0] for row in c.execute("SELECT request_id FROM message_attempts ORDER BY attempt_order")]==["b"*32,"a"*32,"c"*32,"d"*32]
    reject(lambda:restore(archive,phrase,password,probe.instance,root/"used",planned["plan_digest"]),CoreUnavailable)
    assert (root/"used"/IMPORT_PENDING).exists()
    print("Native logical recovery: fresh UUID, exact rows and greetings, old session revocation, new login and sequence, used-target refusal passed")

if __name__=="__main__":
    with tempfile.TemporaryDirectory() as folder:
        run(Path(folder),Path(os.environ["PBX_CORE_LAB_APP_PASSWORD_FILE"]),Path(os.environ["PBX_CORE_RECOVERY_ARCHIVE"]))
