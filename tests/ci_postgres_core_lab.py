"""Native PostgreSQL core Store contract; manually invoked by disposable CI."""
import base64
from concurrent.futures import ThreadPoolExecutor
import io
from pathlib import Path
import os
import sys
import tempfile
from unittest.mock import patch
import wave

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from config import Configuration,Network
from postgres_core_lab import PostgresCoreLabStore,CoreUnavailable
from store import Store,Conflict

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


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as folder:
        run(Path(folder),Path(os.environ["PBX_CORE_LAB_APP_PASSWORD_FILE"]))
