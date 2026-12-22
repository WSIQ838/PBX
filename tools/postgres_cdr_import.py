"""Operator-confirmed offline import of existing SQLite CDR history.

Run only in the isolated one-shot Compose helper with the stopped source state
volume mounted read-only. The original database is never modified. The target
must be the dedicated, pristine PostgreSQL CDR runtime.
"""
from __future__ import annotations
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import time
from dataclasses import dataclass

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"backend"))
from call_archive import ArchiveUnavailable, FIELDS
from postgres_cdr import DB_HOST,DB_NAME,SCHEMA_VERSION,read_password,offline_archive_digest,postgres_selected,marker_bytes,MAX_OFFLINE_ARCHIVE_BYTES
from postgres_stage import Refused,offline_info,source_snapshot,digest_rows

STATE=Path("/state")
BOOTSTRAP="pbx_cdr_bootstrap"
BOOTSTRAP_FILE=Path("/run/pbx-cdr/bootstrap-password")
MAX_ID=2**63-2
COLUMNS=("id","digest",*FIELDS)
CURSOR_INITIAL={"id":1,"device":-1,"inode":-1,"position":0,"prefix_length":0,"prefix_hash":"","skipping":0,
                "invalid":0,"initial_truncated":0,"rotations":0,"last_sync":0}


@dataclass
class ImportSource:
    sha256:str
    records:list
    columns:list
    cursor:dict
    highwater:int

    @property
    def rows_digest(self):return digest_rows(self.records,self.columns)


def read_source(state):
    state=Path(state)
    if postgres_selected(state) is not None:raise Refused("Already selected PostgreSQL runtime")
    original=offline_archive_digest(state)
    with tempfile.TemporaryDirectory(prefix="pbx-cdr-offline-") as folder:
        copy=Path(folder)/"cdr-archive.sqlite3"
        fd=os.open(state/"cdr-archive.sqlite3",os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        with os.fdopen(fd,"rb") as source,os.fdopen(os.open(copy,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),"wb") as dest:
            copied=0
            while chunk:=source.read(1024*1024):
                copied+=len(chunk)
                if copied>MAX_OFFLINE_ARCHIVE_BYTES:raise Refused("Offline CDR copy exceeds capacity")
                dest.write(chunk)
        if offline_archive_digest(Path(folder))!=original or offline_archive_digest(state)!=original:
            raise Refused("Offline source changed during copy")
        before=offline_info(copy)
        tables,meta,_,_=source_snapshot(copy,"cdr",before,0,0)
    cdr=next(t for t in tables if t.name=="cdr_archive")
    cursor_table=next(t for t in tables if t.name=="cursor")
    if tuple(c.name for c in cdr.columns)!=COLUMNS:raise Refused("Unexpected CDR column contract")
    cursor=dict(zip((c.name for c in cursor_table.columns),cursor_table.rows[0],strict=True))
    sequence=meta["sequences"]
    highwater=sequence[0][1] if sequence else 0
    if not 0<=highwater<=MAX_ID:raise Refused("Sequence cannot safely continue")
    ids=set();digests=set()
    for row in cdr.rows:
        identifier,digest,stamp,source,destination,context,duration,talk,disposition,unique_id=row
        if (not 1<=identifier<=highwater or identifier in ids or digest in digests or not re.fullmatch(r"[a-f0-9]{64}",digest)
            or datetime.strptime(stamp,"%Y-%m-%d %H:%M:%S").isoformat(sep=" ",timespec="seconds")!=stamp
            or not 0<=talk<=duration<=604800
            or any(len(v)>limit for v,limit in ((source,100),(destination,100),(context,100),(disposition,50),(unique_id,100)))):
            raise Refused("CDR row incompatible with runtime")
        ids.add(identifier);digests.add(digest)
    if not 0<=cursor["invalid"]<=MAX_ID or not 0<=cursor["rotations"]<MAX_ID or cursor["initial_truncated"] not in (0,1):
        raise Refused("Invalid archive counters")
    if offline_archive_digest(state)!=original:raise Refused("Original CDR changed")
    return ImportSource(original,sorted(cdr.rows,key=lambda row:row[0]),cdr.columns,cursor,highwater)


def import_archive(state,snapshot,password_file=BOOTSTRAP_FILE):
    if any(k.startswith("PG") for k in os.environ):raise Refused("Unexpected PostgreSQL client environment")
    if postgres_selected(state) is not None or offline_archive_digest(state)!=snapshot.sha256:raise Refused("Source or activation changed")
    try:
        import psycopg
        from psycopg.rows import dict_row
    except ImportError:raise Refused("PostgreSQL migration driver unavailable") from None
    try:
        with psycopg.connect(host=DB_HOST,port=5432,dbname=DB_NAME,user=BOOTSTRAP,
                password=read_password(password_file),connect_timeout=5,sslmode="disable",gssencmode="disable",
                row_factory=dict_row,options="-c search_path=pg_catalog -c statement_timeout=120000 -c lock_timeout=5000 -c idle_in_transaction_session_timeout=120000") as c:
            identity=c.execute("SELECT current_database() AS db,current_user AS login").fetchone()
            if identity!={"db":DB_NAME,"login":BOOTSTRAP}:raise Refused("Unexpected target identity")
            meta=c.execute("SELECT version,instance_id::text AS instance FROM pbx_cdr.schema_version WHERE id=1").fetchone()
            if not meta or meta["version"]!=SCHEMA_VERSION:raise Refused("Unexpected runtime schema")
            marker_bytes(meta["instance"])
            cursor=c.execute("SELECT * FROM pbx_cdr.cursor_state WHERE id=1 FOR UPDATE").fetchone()
            receipt=c.execute("SELECT to_regclass('pbx_cdr.import_receipt') AS receipt").fetchone()
            if cursor!=CURSOR_INITIAL or c.execute("SELECT COUNT(*) AS records FROM pbx_cdr.cdr_archive").fetchone()["records"] or receipt["receipt"] is not None:
                raise Refused("Target is not pristine; never overwrite an existing archive")
            # Also reject a sequence changed by a previously rolled-back insert.
            seq=c.execute("SELECT last_value,is_called FROM pbx_cdr.cdr_archive_id_seq").fetchone()
            if seq!={"last_value":1,"is_called":False}:raise Refused("Target sequence is not pristine")
            if postgres_selected(state) is not None:raise Refused("Already selected PostgreSQL runtime")
            with c.cursor() as writer:
                writer.executemany("INSERT INTO pbx_cdr.cdr_archive("+",".join(COLUMNS)+") OVERRIDING SYSTEM VALUE VALUES ("+",".join(["%s"]*len(COLUMNS))+")",snapshot.records)
            # RESTART, unlike setval(), is transactional. The integer is
            # strictly bounded by source validation, never raw user SQL.
            c.execute(f"ALTER SEQUENCE pbx_cdr.cdr_archive_id_seq RESTART WITH {snapshot.highwater+1}")
            c.execute("""UPDATE pbx_cdr.cursor_state SET invalid=%s,initial_truncated=%s,rotations=%s
                         WHERE id=1""",(snapshot.cursor["invalid"],snapshot.cursor["initial_truncated"],snapshot.cursor["rotations"]+1))
            actual=[tuple(row[k] for k in COLUMNS) for row in c.execute("SELECT "+",".join(COLUMNS)+" FROM pbx_cdr.cdr_archive ORDER BY id")]
            if len(actual)!=len(snapshot.records) or digest_rows(actual,snapshot.columns)!=snapshot.rows_digest:
                raise Refused("Runtime row digest mismatch")
            if c.execute("SELECT last_value,is_called FROM pbx_cdr.cdr_archive_id_seq").fetchone()!={"last_value":snapshot.highwater+1,"is_called":False}:
                raise Refused("Runtime sequence verification failed")
            c.execute("""CREATE TABLE pbx_cdr.import_receipt(
                id integer PRIMARY KEY CHECK(id=1),source_sha256 text NOT NULL CHECK(source_sha256 ~ '^[a-f0-9]{64}$'),
                rows_sha256 text NOT NULL CHECK(rows_sha256 ~ '^[a-f0-9]{64}$'),
                record_count bigint NOT NULL CHECK(record_count>=0),source_highwater bigint NOT NULL CHECK(source_highwater>=0),
                instance_id uuid NOT NULL,imported_at bigint NOT NULL)""")
            c.execute("INSERT INTO pbx_cdr.import_receipt VALUES (1,%s,%s,%s,%s,%s::uuid,%s)",
                      (snapshot.sha256,snapshot.rows_digest,len(snapshot.records),snapshot.highwater,meta["instance"],int(time.time())))
            c.execute("GRANT SELECT ON pbx_cdr.import_receipt TO pbx_cdr_app")
            if postgres_selected(state) is not None or offline_archive_digest(state)!=snapshot.sha256:
                raise Refused("Source or activation changed before commit")
    except psycopg.Error:
        raise Refused("PostgreSQL CDR import refused or unconfirmed") from None


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command",choices=["preview","import"])
    parser.add_argument("--confirm-offline-admin-stopped",action="store_true")
    parser.add_argument("--confirm-pristine-target",action="store_true")
    parser.add_argument("--expected-source-sha256")
    args=parser.parse_args(argv)
    try:
        if not args.confirm_offline_admin_stopped:raise Refused("Confirm stopped source")
        source=read_source(STATE)
        if args.command=="import":
            if not args.confirm_pristine_target or args.expected_source_sha256!=source.sha256:
                raise Refused("Exact preview and pristine target confirmation required")
            import_archive(STATE,source)
    except (Refused,ArchiveUnavailable,OSError,ValueError,TypeError,sqlite3.Error,OverflowError,UnicodeError):
        print(json.dumps({"status":"cdr-import-refused-or-unconfirmed"}))
        return 1
    print(json.dumps({"status":"cdr-source-validated" if args.command=="preview" else "cdr-runtime-imported",
        "source_sha256":source.sha256,"records":len(source.records),"source_highwater":source.highwater,"cursor_reset":True}))
    return 0


if __name__=="__main__":raise SystemExit(main())
