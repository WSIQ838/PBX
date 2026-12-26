"""Offline SQLite → PostgreSQL typed staging rehearsal; never a live PBX store.

Reads an explicitly reviewed, sanitized offline state copy. Creates a new,
isolated PostgreSQL schema transactionally over local psql, verifies data
counts and exact typed row digests, and supports read-only re-verification.
No runtime switch, remote connection, overwrite, or SQLite DDL execution.
"""
from __future__ import annotations

import argparse
from contextlib import closing
from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import stat
import struct
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"backend"))
from schema import APPLICATION_ID,CORE_SCHEMA_VERSION,CORE_COLUMNS,identity,integrity
from config import Configuration

SCHEMA="pbx_migration_stage"
MANIFEST="_pbx_manifest"
MAX_BYTES=64*1024*1024
MAX_ROWS=100_000
IDENT=re.compile(r"[a-z_][a-z0-9_]{0,62}")
DATABASE=re.compile(r"pbx_migration_[a-z0-9_]{1,40}")
# Recognized control-plane tables. Separate CDR and inbox replicas have
# their own exact unversioned schema contracts below.
TABLES=set(CORE_COLUMNS)|{
    "accounts","account_sessions","shared_contacts","oidc_bindings",
    "declared_availability","login_attempts","enrollments","device_inventory",
    "calendar_signal_grants","branch_fleet_sites","branch_delivery_sites",
    "chat_members","chat_messages","portal_sms_grant","portal_sms_attempts",
    "portal_sms_secondary_grants","message_attempts","message_text_history","message_origins",
}
# Full-volume recovery already revokes these. Do not copy active sessions,
# bindings, ephemeral grants or prior site/command state into staging.
EMPTY_REQUIRED={
    "account_sessions","login_attempts","enrollments","oidc_bindings","declared_availability",
    "calendar_signal_grants","branch_delivery_sites","branch_fleet_sites","chat_messages",
    "chat_members","portal_sms_attempts","portal_sms_grant","portal_sms_secondary_grants",
}
TYPES={"INTEGER":"bigint","TEXT":"text","REAL":"double precision","BLOB":"bytea"}
# Derived from the actual CallArchive and InboxWriter schemas. Auxiliary
# sources are unversioned; require exact column order, type, nullability and PK.
AUXILIARY={
    "cdr": {
        "cdr_archive":(("id","INTEGER",True,1),("digest","TEXT",True,0),
                       ("start_utc","TEXT",True,0),("source","TEXT",True,0),
                       ("destination","TEXT",True,0),("context","TEXT",True,0),
                       ("duration_seconds","INTEGER",True,0),("answered_seconds","INTEGER",True,0),
                       ("disposition","TEXT",True,0),("unique_id","TEXT",True,0)),
        "cursor":(("id","INTEGER",True,1),("device","INTEGER",False,0),("inode","INTEGER",False,0),
                  ("position","INTEGER",True,0),("prefix_length","INTEGER",True,0),
                  ("prefix_hash","TEXT",True,0),("skipping","INTEGER",True,0),
                  ("invalid","INTEGER",True,0),("initial_truncated","INTEGER",True,0),
                  ("rotations","INTEGER",True,0),("last_sync","INTEGER",True,0)),
    },
    "inbox": {
        "inbox":(("fingerprint","TEXT",True,1),("inserted","INTEGER",True,0),("received","TEXT",True,0),
                 ("sender","TEXT",True,0),("recipient","TEXT",True,0),("body","TEXT",True,0),
                 ("media_count","INTEGER",True,0)),
    },
}


class Refused(ValueError):pass


def qi(value):
    if not isinstance(value,str) or not IDENT.fullmatch(value):raise Refused("Invalid identifier")
    return '"'+value+'"'


def sql_text(value):
    # All external/inventory strings are inert hex, never SQLite SQL.
    return "pg_catalog.convert_from(pg_catalog.decode('"+value.encode("utf-8").hex()+"','hex'),'UTF8')"


def canonical(obj):return json.dumps(obj,ensure_ascii=True,separators=(",",":"),sort_keys=True)


def field(value,kind):
    if value is None:return "N"
    if kind=="INTEGER" and type(value) is int and -(2**63)<=value<2**63:return "I"+str(value)
    if kind=="TEXT" and type(value) is str and "\x00" not in value:return "T"+value.encode("utf-8").hex()
    if kind=="BLOB" and type(value) is bytes:return "B"+value.hex()
    if kind=="REAL" and type(value) is float and math.isfinite(value):return "R"+struct.pack(">d",value).hex()
    raise Refused("SQLite value cannot be represented by declared PostgreSQL type")


def row_text(row,cols):
    return "|".join(field(value,col.kind) for value,col in zip(row,cols,strict=True))


def digest_rows(rows,cols):
    values=sorted(row_text(row,cols) for row in rows)
    return hashlib.sha256("\n".join(values).encode("ascii")).hexdigest()


@dataclass(frozen=True)
class Column:
    name:str
    kind:str
    required:bool
    primary:int


@dataclass
class Table:
    name:str
    columns:list[Column]
    rows:list[tuple]

    @property
    def digest(self):return digest_rows(self.rows,self.columns)


@dataclass
class Snapshot:
    tables:list[Table]
    sources:list
    size:int

    def manifest(self):
        return canonical({"format":2,"application_id":APPLICATION_ID,"schema_version":CORE_SCHEMA_VERSION,
            "sources":self.sources,"tables":[{"name":t.name,"rows":len(t.rows),"digest":t.digest,
                "columns":[{"name":c.name,"kind":c.kind,"required":c.required,"primary":c.primary}
                           for c in t.columns]} for t in self.tables]})

    def summary(self):
        return {"sources":[source["kind"] for source in self.sources],"tables":len(self.tables),"rows":sum(len(t.rows) for t in self.tables),"schema_version":CORE_SCHEMA_VERSION}


def protected(path):
    path=Path(path)
    info=path.lstat();parent=path.parent.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid() or info.st_mode&0o077
            or not stat.S_ISDIR(parent.st_mode) or parent.st_uid!=os.geteuid() or parent.st_mode&0o077
            or not 0<info.st_size<=MAX_BYTES):
        raise Refused("Protected owner-only offline source required")
    return info


def offline_info(path):
    info=protected(path)
    for suffix in ("-wal","-shm","-journal"):
        if os.path.lexists(str(path)+suffix):raise Refused("Offline copy has SQLite sidecar files")
    return (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns)


def source_snapshot(path,kind,before,budget,count):
    tables=[]
    # immutable=1 is valid only for the explicitly confirmed offline copy, not
    # a running SQLite state file. Refuse sidecars and changing file identity.
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro&immutable=1",uri=True)) as conn:
        conn.execute("PRAGMA query_only=ON")
        conn.execute("PRAGMA trusted_schema=OFF")
        app=conn.execute("PRAGMA application_id").fetchone()[0]
        version=conn.execute("PRAGMA user_version").fetchone()[0]
        if conn.execute("PRAGMA quick_check").fetchall()!=[("ok",)]:raise Refused("SQLite integrity check failed")
        if kind=="control":
            if identity(conn)!=CORE_SCHEMA_VERSION or app!=APPLICATION_ID:
                raise Refused("Recognized versioned PBX state required")
            integrity(conn)
            for (data,) in conn.execute("SELECT data FROM settings UNION ALL SELECT data FROM previous_settings"):
                Configuration.model_validate_json(data)
        elif (app,version)!=(0,0):raise Refused("Unrecognized auxiliary SQLite version")
        objects=conn.execute("SELECT type,name,tbl_name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name").fetchall()
        names={name for obj,name,_,_ in objects if obj=="table"}
        if kind=="control":
            if not set(CORE_COLUMNS)<=names or not names<=TABLES:raise Refused("Unsupported control-plane tables")
        elif names!=AUXILIARY[kind].keys():raise Refused("Unexpected auxiliary tables")
        for obj,name,table,ddl in objects:
            if obj not in ("table","index","trigger") or table not in names or not IDENT.fullmatch(name) or type(ddl) is not str:
                raise Refused("Unsupported source schema object")
            if obj=="table" and not re.match(r"CREATE TABLE\s",ddl,re.I):raise Refused("Unsupported source table")
            if kind!="control" and obj=="trigger":raise Refused("Unexpected auxiliary trigger")
        budget+=len(canonical(objects))
        for name in sorted(names):
            cols=[]
            for _,column,declared,required,_,primary,hidden in conn.execute("PRAGMA table_xinfo("+qi(name)+")"):
                if hidden or declared.upper() not in TYPES or not IDENT.fullmatch(column):raise Refused("Unsupported source column")
                cols.append(Column(column,declared.upper(),bool(required or primary),primary))
            if not cols or len(cols)>64:raise Refused("Unsupported column count")
            if kind!="control" and tuple((c.name,c.kind,c.required,c.primary) for c in cols)!=AUXILIARY[kind][name]:
                raise Refused("Unexpected auxiliary column contract")
            key=sorted(c.primary for c in cols if c.primary)
            if key!=list(range(1,len(key)+1)):raise Refused("Unsupported primary key")
            rows=[]
            for row in conn.execute("SELECT "+",".join(qi(c.name) for c in cols)+" FROM "+qi(name)):
                if kind=="control" and name in EMPTY_REQUIRED:raise Refused("Source must first undergo recovery grant revocation")
                if any(value is None and c.required for value,c in zip(row,cols)):raise Refused("Required source value missing")
                if name=="accounts":
                    by_name=dict(zip((c.name for c in cols),row))
                    if by_name.get("mfa_pending") or by_name.get("mfa_pending_until"):raise Refused("Pending MFA enrollment must be revoked")
                    if by_name.get("private_call_journal","{}")!="{}":raise Refused("Saved browser history consent must be revoked before staging")
                if name=="device_inventory":
                    by_name=dict(zip((c.name for c in cols),row))
                    if by_name.get("claimed_at") is not None or by_name.get("claimed_revision") is not None:raise Refused("Device claim must be reset")
                budget+=len(row_text(row,cols))+1
                count+=1
                if budget>MAX_BYTES or count>MAX_ROWS:raise Refused("Staging data exceeds bounded rehearsal capacity")
                rows.append(row)
            tables.append(Table(name,cols,rows))
        sequences=[]
        has_sequence=conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sqlite_sequence'").fetchone()
        if kind=="cdr":
            # Preserve the autoincrement high-water mark, but do not start a
            # runtime sequence or resume the old CSV ingestion cursor.
            if not has_sequence:raise Refused("CDR sequence table missing")
            sequences=conn.execute("SELECT name,seq FROM sqlite_sequence").fetchall()
            cdr=next(t for t in tables if t.name=="cdr_archive")
            cursor=next(t for t in tables if t.name=="cursor")
            if len(cursor.rows)!=1 or cursor.rows[0][0]!=1:raise Refused("Invalid CDR cursor")
            if (len(sequences)>1 or any(name!="cdr_archive" or type(seq) is not int or seq<0 for name,seq in sequences)
                    or (cdr.rows and (not sequences or sequences[0][1]<max(r[0] for r in cdr.rows)))):
                raise Refused("Invalid CDR sequence")
        elif has_sequence:raise Refused("Unexpected source sequence")
    if offline_info(path)!=before:raise Refused("Offline source changed")
    return tables,{"kind":kind,"application_id":app,"schema_version":version,"objects":objects,"sequences":sequences},budget,count


def snapshot(source,cdr_source=None,inbox_source=None):
    inputs=[("control",source)]
    if cdr_source is not None:inputs.append(("cdr",cdr_source))
    if inbox_source is not None:inputs.append(("inbox",inbox_source))
    files=[(kind,Path(path).absolute()) for kind,path in inputs]
    before=[offline_info(path) for _,path in files]
    if len({info[:2] for info in before})!=len(files):raise Refused("Source databases must be distinct")
    size=sum(i[2] for i in before)
    if size>MAX_BYTES:raise Refused("Combined source size exceeds capacity")
    tables=[];sources=[];budget=0;count=0
    for (kind,path),info in zip(files,before,strict=True):
        ts,meta,budget,count=source_snapshot(path,kind,info,budget,count)
        tables.extend(ts);sources.append(meta)
    if any(offline_info(path)!=info for (_,path),info in zip(files,before,strict=True)):
        raise Refused("Offline source changed")
    if len({t.name for t in tables})!=len(tables):raise Refused("Source table collision")
    return Snapshot(tables,sources,size)


def qualified(name):return qi(SCHEMA)+"."+qi(name)


def copy_field(value,kind):
    if value is None:return r"\N"
    if kind=="BLOB":value="\\x"+value.hex()
    elif kind=="REAL":value=repr(value)
    else:value=str(value)
    return value.replace("\\","\\\\").replace("\t","\\t").replace("\n","\\n").replace("\r","\\r")


def digest_sql(t):
    expressions=[]
    for c in t.columns:
        q=qi(c.name)
        if c.kind=="INTEGER":v="'I'||"+q+"::text"
        elif c.kind=="TEXT":v="'T'||encode(convert_to("+q+",'UTF8'),'hex')"
        elif c.kind=="BLOB":v="'B'||encode("+q+",'hex')"
        else:v="'R'||encode(float8send("+q+"),'hex')"
        expressions.append("CASE WHEN "+q+" IS NULL THEN 'N' ELSE "+v+" END")
    row="||'|'||".join(expressions)
    return ("SELECT count(*),encode(sha256(convert_to(coalesce(string_agg(r,E'\\n' ORDER BY r COLLATE \"C\"),''),'UTF8')),'hex') "
            "FROM (SELECT "+row+" AS r FROM "+qualified(t.name)+") AS encoded")


def verify_sql(snap):
    # Match every typed column, every row multiset (duplicates included), and
    # the full inert source schema inventory before committing any import.
    out=["DO $pbx$ DECLARE n bigint; h text; BEGIN",
         "IF (SELECT count(*) FROM pg_class c JOIN pg_namespace s ON s.oid=c.relnamespace WHERE s.nspname='"+SCHEMA+"' AND c.relkind IN ('r','v','m','f','p'))<>"+str(len(snap.tables)+1)+" THEN RAISE EXCEPTION 'Unexpected staging relation'; END IF;",
         "IF (SELECT count(*) FROM "+qualified(MANIFEST)+")<>1 OR NOT EXISTS(SELECT 1 FROM "+qualified(MANIFEST)+" WHERE id=1 AND inventory="+sql_text(snap.manifest())+") THEN RAISE EXCEPTION 'Inventory mismatch'; END IF;"]
    for t in snap.tables:
        relation=sql_text(SCHEMA+"."+t.name)
        out.append("IF (SELECT count(*) FROM pg_attribute WHERE attrelid=to_regclass("+relation+") AND attnum>0 AND NOT attisdropped)<>"+str(len(t.columns))+" THEN RAISE EXCEPTION 'Column count mismatch'; END IF;")
        for c in t.columns:
            out.append("IF NOT EXISTS(SELECT 1 FROM pg_attribute WHERE attrelid=to_regclass("+relation+") AND attname="+sql_text(c.name)+" AND NOT attisdropped AND format_type(atttypid,atttypmod)="+sql_text(TYPES[c.kind])+" AND attnotnull="+("true" if c.required else "false")+") THEN RAISE EXCEPTION 'Column mismatch'; END IF;")
        # Count and digest inside the same transaction; avoid emitting data.
        out.append("SELECT result.n,result.h INTO n,h FROM ("+digest_sql(t)+") AS result(n,h);")
        out.append("IF n<>"+str(len(t.rows))+" OR h<>'"+t.digest+"' THEN RAISE EXCEPTION 'Staging digest mismatch'; END IF;")
    out.append("END $pbx$;")
    return "\n".join(out)


def script(snap,database,stage):
    if not DATABASE.fullmatch(database):raise Refused("Dedicated staging database name required")
    lines=["BEGIN"+("" if stage else " READ ONLY")+";","SET LOCAL search_path=pg_catalog;",
           "SET LOCAL statement_timeout='120s';","SET LOCAL lock_timeout='5s';",
           "SET LOCAL extra_float_digits=3;",
           "DO $pbx$ BEGIN IF current_database()<>"+sql_text(database)+" THEN RAISE EXCEPTION 'Wrong database'; END IF; END $pbx$;"]
    if stage:
        lines.extend(["DO $pbx$ BEGIN IF EXISTS(SELECT 1 FROM pg_namespace WHERE nspname NOT IN ('pg_catalog','information_schema','public','pg_toast') AND nspname NOT LIKE 'pg_temp_%' AND nspname NOT LIKE 'pg_toast_temp_%') OR EXISTS(SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public') THEN RAISE EXCEPTION 'Target is not empty'; END IF; END $pbx$;",
                      "CREATE SCHEMA "+qi(SCHEMA)+";","REVOKE ALL ON SCHEMA "+qi(SCHEMA)+" FROM PUBLIC;",
                      "CREATE TABLE "+qualified(MANIFEST)+" (id bigint PRIMARY KEY CHECK(id=1), inventory text NOT NULL);",
                      "INSERT INTO "+qualified(MANIFEST)+" VALUES (1,"+sql_text(snap.manifest())+");"])
        for t in snap.tables:
            definitions=[qi(c.name)+" "+TYPES[c.kind]+(' COLLATE "C"' if c.kind=="TEXT" else "")+(" NOT NULL" if c.required else "") for c in t.columns]
            keys=sorted((c.primary,c.name) for c in t.columns if c.primary)
            if keys:definitions.append("PRIMARY KEY ("+",".join(qi(name) for _,name in keys)+")")
            lines.append("CREATE TABLE "+qualified(t.name)+" ("+",".join(definitions)+");")
            if t.rows:
                lines.append("COPY "+qualified(t.name)+" ("+",".join(qi(c.name) for c in t.columns)+") FROM STDIN;")
                lines.extend("\t".join(copy_field(v,c.kind) for v,c in zip(row,t.columns)) for row in t.rows)
                lines.append(r"\.")
        lines.append("REVOKE ALL ON ALL TABLES IN SCHEMA "+qi(SCHEMA)+" FROM PUBLIC;")
    lines.extend([verify_sql(snap),"COMMIT;"])
    return "\n".join(lines)+"\n"


def execute(snap,db,user,port,passfile,stage):
    if not IDENT.fullmatch(user) or not 1024<=port<=65535:raise Refused("Invalid local target")
    env={k:v for k,v in os.environ.items() if not k.startswith("PG")}
    env.update(PGCONNECT_TIMEOUT="5",PGCLIENTENCODING="UTF8",PGAPPNAME="pbx-offline-migration")
    if passfile:
        info=protected(passfile)
        if info.st_size>4096:raise Refused("Invalid protected passfile")
        env["PGPASSFILE"]=str(Path(passfile).absolute())
    else:
        # Prevent implicit use of an unrelated ~/.pgpass.
        env["PGPASSFILE"]="/dev/null"
    command=["psql","-X","-q","-w","-v","ON_ERROR_STOP=1","--host","127.0.0.1",
             "--port",str(port),"--username",user,"--dbname",db]
    result=subprocess.run(command,input=script(snap,db,stage).encode("utf-8"),env=env,
        stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=180,check=False)
    if result.returncode:raise Refused("Staging transaction not confirmed")


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source",required=True)
    parser.add_argument("--cdr-source",help="Optional protected offline CDR archive")
    parser.add_argument("--inbox-source",help="Optional protected offline inbox database")
    parser.add_argument("--confirm-offline-copy",action="store_true")
    sub=parser.add_subparsers(dest="command",required=True)
    sub.add_parser("preview")
    for mode in ("stage","verify"):
        p=sub.add_parser(mode)
        p.add_argument("--database",required=True);p.add_argument("--user",required=True)
        p.add_argument("--port",type=int,default=5432);p.add_argument("--passfile")
        p.add_argument("--confirm-isolated-target",action="store_true")
    args=parser.parse_args(argv)
    try:
        if not args.confirm_offline_copy:raise Refused("Explicit offline copy confirmation required")
        snap=snapshot(args.source,args.cdr_source,args.inbox_source)
        if args.command!="preview":
            if not args.confirm_isolated_target:raise Refused("Explicit isolated target confirmation required")
            execute(snap,args.database,args.user,args.port,args.passfile,args.command=="stage")
    except (OSError,ValueError,TypeError,sqlite3.Error,UnicodeError,subprocess.SubprocessError,OverflowError,RecursionError):
        print(json.dumps({"status":"migration-refused-or-unconfirmed"}));return 1
    print(json.dumps({"status":{"preview":"source-validated","stage":"staging-verified","verify":"staging-verified"}[args.command],**snap.summary(),"runtime_compatible":False}))
    return 0


if __name__=="__main__":raise SystemExit(main())
