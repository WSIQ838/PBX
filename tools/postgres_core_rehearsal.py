"""Rollback-only SQLite -> actual PostgreSQL core constraints rehearsal.

Synthetic, protected, offline source copy and fixed loopback lab only.
No production credentials, durable migration, filesystem publication,
engine apply or database identity replacement. PostgreSQL WAL may retain
rolled-back data: use disposable synthetic records exclusively.
"""
from __future__ import annotations
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import sys

from postgres_stage import (Refused,snapshot,offline_info,qi,digest_rows)
from postgres_core_lab import PostgresCoreLabStore,PostgresCoreRuntimeLabStore,CoreUnavailable,VERSION,TABLES
from config import Configuration

PG_TYPES={"integer":"INTEGER","bigint":"INTEGER","text":"TEXT","bytea":"BLOB","double precision":"REAL"}
IDENTITIES={"account_sessions":"session_order","chat_messages":"message_order","message_attempts":"attempt_order"}


class RolledBack(Exception):
    """Always leave the native write transaction by exception."""


class RehearsalConnection(PostgresCoreLabStore):
    """Connection-only adapter, no state directory or SQLite fallback."""
    def __init__(self,password_file,expected_uuid):
        self.check_uuid(expected_uuid)
        self.password_file=Path(password_file)
        self.instance=expected_uuid


def source_plan(source):
    source=Path(source).absolute()
    before=offline_info(source)
    snap=snapshot(source)
    tables={table.name:table for table in snap.tables}
    if not tables.keys()<=TABLES or "schema_version" in tables:
        raise Refused("Unsupported native source table")
    def mappings(name):
        table=tables.get(name)
        if table is None:return []
        return [dict(zip((c.name for c in table.columns),row,strict=True)) for row in table.rows]
    settings=mappings("settings")
    if len(settings)!=1:
        raise Refused("Expected one source settings row")
    revision=settings[0]["revision"]
    identities=mappings("calendar_identity")
    if len(identities)!=1 or not re.fullmatch(r"[a-f0-9]{32}",identities[0]["namespace"]):
        raise Refused("Invalid source calendar installation identity")
    cfg=Configuration.model_validate_json(settings[0]["data"])
    prior=mappings("previous_settings")
    if len(prior)>1 or any(row["revision"]>=revision or row["revision"]<0 for row in prior):
        raise Refused("Invalid source previous revision")
    audit=sorted(mappings("audit"),key=lambda row:row["id"])
    ids=[row["id"] for row in audit]
    if (len(ids)>1000 or any(i<1 for i in ids) or
            any(b!=a+1 for a,b in zip(ids,ids[1:])) or
            any(not 0<=row["revision"]<=revision for row in audit)):
        raise Refused("Noncontiguous or invalid source audit history")
    prompt_rows=mappings("prompts")
    prompt_ids={row["id"] for row in prompt_rows}
    if (cfg.custom_prompts()-prompt_ids or any(not re.fullmatch(r"custom-[a-f0-9]{64}",row["id"])
            or not 0<=row["seconds"]<=60 for row in prompt_rows)):
        raise Refused("Invalid source greeting metadata")
    if any(row["mode"]!="preview" for row in mappings("message_attempts")):
        raise Refused("Live provider history is outside this synthetic lab")
    attempts={row["request_id"] for row in mappings("message_attempts")}
    if any(row["request_id"] not in attempts for name in ("message_origins","message_text_history")
           for row in mappings(name)):
        raise Refused("Unlinked source message history")
    # SQLite rowid is the ordering tie-breaker for attempts. Preserve it
    # explicitly rather than relying on an unordered SELECT or advancing a
    # PostgreSQL identity sequence during a rolled-back rehearsal.
    if attempts:
        with closing(sqlite3.connect(source.as_uri()+"?mode=ro&immutable=1",uri=True)) as conn:
            conn.execute("PRAGMA query_only=ON")
            conn.execute("PRAGMA trusted_schema=OFF")
            order=[row[0] for row in conn.execute("SELECT request_id FROM message_attempts ORDER BY rowid")]
        if set(order)!=attempts or len(order)!=len(attempts):
            raise Refused("Invalid source attempt ordering")
    else:order=[]
    if offline_info(source)!=before:
        raise Refused("Offline source changed")
    digest=hashlib.sha256((snap.manifest()+"\n"+json.dumps(order,separators=(",",":"))).encode()).hexdigest()
    return snap,tables,order,revision,cfg,digest,before


def qualified(name):
    return "pbx_core."+qi(name)


def verify_import_rows(conn,store,tables,order,cfg):
    for name,table in tables.items():
        if name=="calendar_identity":continue
        post=conn.execute("SELECT "+",".join(qi(c.name) for c in table.columns)+" FROM "+qualified(name)).fetchall()
        if len(post)!=len(table.rows) or digest_rows(post,table.columns)!=table.digest:
            raise Refused("Typed native readback differs")
    if "accounts" in tables and "private_call_journal" not in {c.name for c in tables["accounts"].columns}:
        exists=conn.execute("""SELECT 1 FROM information_schema.columns WHERE table_schema='pbx_core'
            AND table_name='accounts' AND column_name='private_call_journal'""").fetchone()
        if exists and conn.execute("SELECT 1 FROM pbx_core.accounts WHERE private_call_journal<>'{}' LIMIT 1").fetchone():
            raise Refused("Unexpected browser journal data outside source contract")
    for name in TABLES-set(tables)-{"schema_version"}:
        if conn.execute("SELECT 1 FROM "+qualified(name)+" LIMIT 1").fetchone() is not None:
            raise Refused("Unexpected native data outside source contract")
    if order:
        actual=[r[0] for r in conn.execute("SELECT request_id FROM pbx_core.message_attempts ORDER BY attempt_order")]
        if actual!=order:raise Refused("Native attempt order differs")
    store.validate_account_extensions(conn,cfg)


def exercise(conn,store,tables,order,cfg,*,durable=False):
    store.verify_catalog(conn)
    store.begin_write(conn)
    PostgresCoreRuntimeLabStore.validate_first_selection(store,conn)
    columns=conn.execute("""SELECT table_name,column_name,data_type,is_identity FROM information_schema.columns
        WHERE table_schema='pbx_core'""").fetchall()
    native={}
    for table,col,kind,identity in columns:
        native.setdefault(table,{})[col]=(PG_TYPES.get(kind),identity=="YES")
    for name,table in tables.items():
        expected={c.name:(c.kind,False) for c in table.columns}
        if name in IDENTITIES:expected[IDENTITIES[name]]=("INTEGER",True)
        actual=native.get(name)
        # The only accepted additive account column is the private journal
        # default. Older sanitized SQLite/recovery sources can import into a
        # freshly provisioned schema without reviving consent or observations.
        if name=="accounts" and "private_call_journal" not in expected and actual and actual.get("private_call_journal")==("TEXT",False):
            actual={k:v for k,v in actual.items() if k!="private_call_journal"}
        if actual!=expected:
            raise Refused("Source-to-native column contract differs")
    # The target's independently provisioned calendar installation identity
    # cannot be overwritten by the restricted application role.
    for name in sorted(tables):
        if name=="calendar_identity":continue
        table=tables[name]
        names=[c.name for c in table.columns]
        rows=table.rows
        if name=="settings":
            row=dict(zip(names,rows[0],strict=True))
            conn.execute("UPDATE pbx_core.settings SET revision=?,data=? WHERE id=1",(row["revision"],row["data"]))
        elif rows:
            override=""
            if name=="message_attempts":
                by_id={row[names.index("request_id")]:row for row in rows}
                if durable:
                    # Normal generated identities advance the sequence, avoiding
                    # collisions on the first later message. Rollback rehearsal
                    # still never consumes sequence values.
                    rows=[by_id[rid] for rid in order]
                else:
                    rows=[(*by_id[rid],i) for i,rid in enumerate(order,1)]
                    names=names+[IDENTITIES[name]]
                    override=" OVERRIDING SYSTEM VALUE"
            bind=",".join("?" for _ in names)
            conn.executemany(f"INSERT INTO {qualified(name)}("+",".join(qi(n) for n in names)+
                             f"){override} VALUES ({bind})",rows)
    verify_import_rows(conn,store,tables,order,cfg)


def rehearse(source,password_file,expected_uuid):
    snap,tables,order,revision,cfg,digest,before=source_plan(source)
    store=RehearsalConnection(password_file,expected_uuid)
    try:
        with store.connect() as conn:
            original_identity=conn.execute("SELECT namespace FROM pbx_core.calendar_identity WHERE id=1").fetchone()
            if not original_identity or not re.fullmatch(r"[a-f0-9]{32}",original_identity[0]):
                raise Refused("Invalid target calendar identity")
            exercise(conn,store,tables,order,cfg)
            if offline_info(Path(source).absolute())!=before:
                raise Refused("Offline source changed")
            raise RolledBack()
    except RolledBack:
        pass
    # A new transaction independently proves the lab stayed empty. Explicit
    # generated order values avoided nontransactional sequence increments.
    with store.connect() as conn:
        store.begin_write(conn)
        PostgresCoreRuntimeLabStore.validate_first_selection(store,conn)
        if conn.execute("SELECT namespace FROM pbx_core.calendar_identity WHERE id=1").fetchone()!=original_identity:
            raise Refused("Target calendar identity changed")
    if offline_info(Path(source).absolute())!=before:
        raise Refused("Offline source changed")
    return {"status":"native-constraints-rehearsal-rolled-back","schema_version":VERSION,
            "source_revision":revision,"tables":len(tables),"rows":sum(len(t.rows) for t in snap.tables),
            "source_digest":digest,"target_identity_preserved":True,"prompt_metadata_only":True}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source",type=Path,required=True)
    parser.add_argument("--password-file",type=Path,required=True)
    parser.add_argument("--database-uuid",required=True)
    parser.add_argument("--confirm-synthetic-offline-copy",action="store_true",required=True)
    args=parser.parse_args()
    try:
        result=rehearse(args.source,args.password_file,args.database_uuid)
        print(json.dumps(result,sort_keys=True))
    except (OSError,ValueError,KeyError,TypeError,CoreUnavailable,sqlite3.Error):
        print("Native core rehearsal refused; verify protected synthetic source and pristine target.",file=sys.stderr)
        return 1
    return 0


if __name__=="__main__":raise SystemExit(main())
