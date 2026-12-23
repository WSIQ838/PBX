"""GitHub-hosted, destructive disposable-pair fixture only.

The workflow provisions both containers. Never run against a real PBX:
this fixture stops/removes a fixed disposable primary and promotes its copy.
"""
from pathlib import Path
import os
import subprocess
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"backend"))
sys.path.insert(0,str(ROOT/"tools"))
from postgres_core_lab import PostgresCoreLabStore,CoreUnavailable
from postgres_core_replica_probe import probe,REPLICA_PORT
from config import Configuration
from accounts import Accounts,AccountWrite,Account,Principal,Login
from store import Conflict

PRIMARY="pbx-ci-core-ha-primary"
STANDBY="pbx-ci-core-ha-standby"
NETWORK="pbx-ci-core-ha-network"
REPLICA_DATA="/var/lib/postgresql/data/standby"
LABEL="com.pbx.ci.synthetic-ha"
def docker(*args):
    return subprocess.check_output(["docker",*args],text=True,timeout=50).strip()
def refuse(call,kind):
    try:call()
    except kind:return
    raise AssertionError("Expected fail-closed refusal")
class ReplicaStore(PostgresCoreLabStore):
    port=REPLICA_PORT
def run(root,password):
    assert os.environ.get("GITHUB_ACTIONS")=="true" and os.environ.get("PBX_SYNTHETIC_CORE_HA")=="1"
    # Exact fixture names and isolated network, no generic Docker targeting.
    for name in (PRIMARY,STANDBY):
        assert docker("inspect","--format",'{{index .Config.Labels "'+LABEL+'"}}',name)=="1"
        assert docker("inspect","--format","{{.HostConfig.RestartPolicy.Name}}",name)=="no"
        assert docker("inspect","--format","{{.HostConfig.NetworkMode}}",name)==NETWORK
    store=PostgresCoreLabStore(root/"state",root/"generated",password)
    cfg=Configuration.model_validate({"extensions":[{"number":"101","name":"Synthetic desk","password":"x"*32}]})
    assert store.read()[0]==0
    assert store.save(0,cfg)[0]==1
    accounts=Accounts(store)
    account=Account(username="fixture-desk",display_name="Synthetic desk",role="user",extension="101",
                    password="Synthetic-account-test-password-123")
    accounts.write(AccountWrite(account=account,create=True),Principal("local-recovery","admin",recovery=True))
    # A committed update made after basebackup has to traverse replication.
    cfg.extensions[0].name="Replicated desk"
    assert store.save(1,cfg)[0]==2
    evidence=probe(password,store.instance,30)
    assert evidence["revision"]==2 and not evidence["promotion_authorized"]
    refuse(lambda:ReplicaStore(root/"state",root/"generated",password),CoreUnavailable)
    old_audit=store.audit_log()
    original_instance=store.instance
    # Explicit CI-only fence. Remove the old primary, verify the container is
    # absent and the old endpoint refuses access. Never promote on a timeout.
    docker("stop","-t","10",PRIMARY)
    assert docker("inspect","--format","{{.State.Running}}",PRIMARY)=="false"
    docker("rm","-v",PRIMARY)
    assert not docker("ps","-a","-q","--filter","name=^/"+PRIMARY+"$")
    refuse(store.read,CoreUnavailable)
    docker("exec","--user","postgres",STANDBY,"pg_ctl","-D",REPLICA_DATA,"promote","-w","-t","30")
    promoted=ReplicaStore(root/"state",root/"generated",password)
    assert promoted.instance==original_instance
    rev,current=promoted.read()
    assert rev==2 and current==cfg and promoted.audit_log()==old_audit
    # All original data is replicated; this is continuity, not restore-time
    # session revocation. Only a fresh named login is exercised.
    login=Accounts(promoted).login(Login(username=account.username,password=account.password))
    session,principal=login
    assert principal.username==account.username and Accounts(promoted).resolve(session).username==account.username
    cfg.extensions[0].name="After promotion"
    assert promoted.save(2,cfg)[0]==3
    refuse(lambda:promoted.save(2,cfg),Conflict)
    refuse(store.read,CoreUnavailable)
    print("Native bounded replay, standby write refusal, explicit source removal, promoted UUID/commits/audit/account continuity and stale revision refusal passed")

if __name__=="__main__":
    with tempfile.TemporaryDirectory(prefix="pbx-synthetic-ha-") as folder:
        run(Path(folder),Path(os.environ["PBX_CORE_HA_PASSWORD_FILE"]))
