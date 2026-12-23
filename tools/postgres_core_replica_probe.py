"""Read-only replay evidence for a fixed, disposable local PostgreSQL pair.

Not a fencing service, health-based election mechanism, or promotion command.
The operator must independently suspend all writers and fence the source.
"""
from __future__ import annotations
import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from postgres_core_lab import DB,USER,PORT,VERSION,PostgresCoreLabStore,CoreUnavailable
from postgres_cdr import read_password,ArchiveUnavailable

REPLICA_PORT=55434
LSN=re.compile(r"[0-9A-F]{1,8}/[0-9A-F]{1,8}")

def lsn_value(value):
    if not isinstance(value,str) or not LSN.fullmatch(value):
        raise CoreUnavailable("Missing or invalid replay position")
    hi,lo=value.split("/")
    return (int(hi,16)<<32)+int(lo,16)

@dataclass(frozen=True)
class Observation:
    instance: str
    revision: int
    state_digest: str
    audit_id: int
    recovery: bool
    position: str

def observe(password_file,instance,port,standby):
    if (port,standby) not in ((PORT,False),(REPLICA_PORT,True)):
        raise CoreUnavailable("Unexpected disposable replication endpoint")
    if any(k.startswith("PG") for k in os.environ):
        raise CoreUnavailable("Unexpected libpq environment")
    PostgresCoreLabStore.check_uuid(instance)
    try:
        import psycopg
        password=read_password(password_file)
    except (ArchiveUnavailable,ImportError):
        raise CoreUnavailable("Replica probe credential or driver unavailable") from None
    try:
        with psycopg.connect(host="127.0.0.1",port=port,dbname=DB,user=USER,password=password,
            connect_timeout=3,sslmode="disable",gssencmode="disable",
            options="-c search_path=pg_catalog,pbx_core -c statement_timeout=3000 -c lock_timeout=2000") as raw:
            raw.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            row=raw.execute("""SELECT pg_is_in_recovery(),current_database(),current_user,
                               rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls,
                               EXISTS(SELECT 1 FROM pg_auth_members m WHERE m.member=pg_roles.oid)
                               FROM pg_roles WHERE rolname=current_user""").fetchone()
            if row!=(standby,DB,USER,False,False):
                raise CoreUnavailable("Unexpected replica topology or role")
            meta=raw.execute("SELECT version,instance_id::text FROM pbx_core.schema_version WHERE id=1").fetchone()
            if meta!=(VERSION,instance):
                raise CoreUnavailable("Replica database identity does not match")
            revision,state=raw.execute("SELECT revision,data FROM pbx_core.settings WHERE id=1").fetchone()
            aid=raw.execute("SELECT COALESCE(MAX(id),0) FROM pbx_core.audit").fetchone()[0]
            if not isinstance(state,str) or not isinstance(revision,int) or revision<0 or not isinstance(aid,int) or aid<0:
                raise CoreUnavailable("Invalid native state evidence")
            sql="SELECT pg_last_wal_replay_lsn()::text" if standby else "SELECT pg_current_wal_flush_lsn()::text"
            position=raw.execute(sql).fetchone()[0]
            lsn_value(position)
            return Observation(instance,revision,hashlib.sha256(state.encode("utf-8")).hexdigest(),aid,standby,position)
    except psycopg.Error:
        raise CoreUnavailable("Replica probe database unavailable") from None

def caught_up(first,replica,last):
    """Bind two source samples and one read-only standby observation."""
    if first.recovery is not False or last.recovery is not False or replica.recovery is not True:
        raise CoreUnavailable("Unexpected replica topology")
    if first.instance!=replica.instance or last.instance!=first.instance:
        raise CoreUnavailable("Replica database identity does not match")
    if first!=last:
        return False
    return (replica.revision,replica.state_digest,replica.audit_id)==(first.revision,first.state_digest,first.audit_id) and lsn_value(replica.position)>=lsn_value(first.position)

def probe(password_file,instance,timeout=20):
    if type(timeout) is not int or not 1<=timeout<=30:
        raise CoreUnavailable("Invalid replica observation window")
    deadline=time.monotonic()+timeout
    while True:
        before=observe(password_file,instance,PORT,False)
        standby=observe(password_file,instance,REPLICA_PORT,True)
        after=observe(password_file,instance,PORT,False)
        if caught_up(before,standby,after):
            return {"status":"synthetic-replay-observed","revision":before.revision,
                    "audit_high_water":before.audit_id,"primary_flush_lsn":before.position,
                    "standby_replay_lsn":standby.position,"fencing_verified":False,
                    "promotion_authorized":False}
        if time.monotonic()>=deadline:
            raise CoreUnavailable("No stable caught-up standby observation")
        time.sleep(0.25)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--password-file",required=True,type=Path)
    parser.add_argument("--database-uuid",required=True)
    parser.add_argument("--timeout",type=int,default=20)
    parser.add_argument("--confirm-synthetic-quiesced-lab",action="store_true",required=True)
    args=parser.parse_args()
    try:
        print(json.dumps(probe(args.password_file,args.database_uuid,args.timeout),sort_keys=True))
    except (CoreUnavailable,OSError,ValueError):
        print("Synthetic replica observation refused; no promotion or state change performed",file=sys.stderr)
        return 1
    return 0

if __name__=="__main__":raise SystemExit(main())
