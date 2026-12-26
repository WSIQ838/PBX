"""Encrypted logical recovery for the disposable native PostgreSQL core lab.

Requires stopped application writers, independently pinned source and fresh
target UUIDs, protected local files, synthetic data only. No engine snapshot,
physical/WAL backup, production restore, HA, or automatic failover.
"""
from __future__ import annotations
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import struct
import sys

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from postgres_stage import (Column,Table,Refused,EMPTY_REQUIRED,MAX_ROWS,MAX_BYTES,
                            canonical,qi,field,row_text)
from postgres_core_rehearsal import (RehearsalConnection,PG_TYPES,IDENTITIES,qualified,
                                     exercise,verify_import_rows)
from postgres_core_import import (directory_info,read_media,media_plan,stage,write_new,
                                  fsync_directory,RECEIPT)
from postgres_core_lab import PostgresCoreLabStore,CoreUnavailable,MARKER,IMPORT_PENDING,VERSION,TABLES
from config import Configuration
from prompts import canonical_prompt,MAX_PROMPTS,MAX_WAV_BYTES
from backup import derive_key

MAGIC=b"PBXCORELOGICAL\x01"
MAX_ARCHIVE=96*1024*1024
CORE_TABLES=TABLES-{"schema_version"}

def protected_file(path,limit):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as stream:
        before=os.fstat(stream.fileno())
        if (not stat.S_ISREG(before.st_mode) or before.st_uid!=os.geteuid() or before.st_mode&0o077
                or not 0<before.st_size<=limit):
            raise Refused("Protected bounded regular file required")
        data=stream.read(limit+1)
        after=os.fstat(stream.fileno())
        if len(data)!=before.st_size or (before.st_dev,before.st_ino,before.st_mtime_ns,before.st_ctime_ns)!=(after.st_dev,after.st_ino,after.st_mtime_ns,after.st_ctime_ns):
            raise Refused("Protected file changed")
    return data

def protected_path(path):
    path=Path(path).absolute()
    if path.parent.resolve(strict=True)!=path.parent:raise Refused("Canonical protected path required")
    directory_info(path.parent)
    return path

def state_identity(state,expected):
    state=Path(state).absolute()
    if state.resolve(strict=True)!=state:raise Refused("Canonical state directory required")
    directory_info(state)
    if os.path.lexists(state/IMPORT_PENDING):raise Refused("Incomplete target cannot be captured")
    if {p.name for p in state.iterdir()}-{"prompts",MARKER,RECEIPT}:raise Refused("Unexpected core state contents")
    if protected_file(state/MARKER,37)!=(expected+"\n").encode("ascii"):raise Refused("Source state identity differs")
    return state

def typed_columns(conn):
    rows=conn.execute("""SELECT table_name,column_name,data_type,is_nullable,is_identity
        FROM information_schema.columns WHERE table_schema='pbx_core' ORDER BY table_name,ordinal_position""").fetchall()
    tables={}
    for name,col,kind,nullable,identity in rows:
        if name not in CORE_TABLES:continue
        if identity=="YES":
            if IDENTITIES.get(name)!=col:raise Refused("Unexpected generated identity")
            continue
        if kind not in PG_TYPES:raise Refused("Unexpected native column type")
        qi(col)
        tables.setdefault(name,[]).append(Column(col,PG_TYPES[kind],nullable=="NO",0))
    if set(tables)!=CORE_TABLES:raise Refused("Unexpected native recovery table contract")
    return tables

def sanitize(name,cols,row):
    values=list(row)
    overrides={"accounts":{"mfa_pending":"","mfa_pending_until":0,"private_call_journal":"{}"},
               "device_inventory":{"claimed_at":None,"claimed_revision":None}}.get(name,{})
    for i,c in enumerate(cols):
        if c.name in overrides:values[i]=overrides[c.name]
    return tuple(values)

def capture_rows(conn):
    tables={};order=[];count=0;size=0
    for name,cols in sorted(typed_columns(conn).items()):
        values=[]
        # Never read revocable session, OAuth, site, chat or delivery grants
        # into the archive. Clear analogous account/device fields in memory.
        if name not in EMPTY_REQUIRED:
            sorting=" ORDER BY attempt_order" if name=="message_attempts" else ""
            sql="SELECT "+",".join(qi(c.name) for c in cols)+" FROM "+qualified(name)+sorting+" LIMIT ?"
            for row in conn.execute(sql,(MAX_ROWS-count+1,)):
                row=sanitize(name,cols,row)
                count+=1;size+=len(row_text(row,cols))+1
                if count>MAX_ROWS or size>MAX_BYTES:raise Refused("Core recovery capacity exceeded")
                values.append(row)
                if name=="message_attempts":order.append(row[[c.name for c in cols].index("request_id")])
        tables[name]=Table(name,cols,values)
    return tables,order

def mappings(tables,name):
    t=tables[name]
    return [dict(zip((col.name for col in t.columns),row,strict=True)) for row in t.rows]

def validate_rows(tables,order):
    if set(tables)!=CORE_TABLES or any(tables[name].rows for name in EMPTY_REQUIRED):
        raise Refused("Unexpected or revocable native recovery rows")
    settings=mappings(tables,"settings")
    if len(settings)!=1 or settings[0]["id"]!=1 or settings[0]["revision"]<1:
        raise Refused("Expected one nonempty core revision")
    revision=settings[0]["revision"];cfg=Configuration.model_validate_json(settings[0]["data"])
    prior=mappings(tables,"previous_settings")
    if len(prior)>1 or any(row["id"]!=1 or not 0<=row["revision"]<revision for row in prior):
        raise Refused("Unexpected previous settings")
    for row in prior:Configuration.model_validate_json(row["data"])
    ident=mappings(tables,"calendar_identity")
    if len(ident)!=1 or ident[0]["id"]!=1 or not re.fullmatch(r"[a-f0-9]{32}",ident[0]["namespace"]):
        raise Refused("Invalid source calendar identity")
    audit=sorted(mappings(tables,"audit"),key=lambda row:row["id"])
    if (len(audit)>1000 or any(row["id"]<1 or not 0<=row["revision"]<=revision for row in audit)
            or any(b["id"]!=a["id"]+1 for a,b in zip(audit,audit[1:]))):
        raise Refused("Invalid source audit continuity")
    attempts=mappings(tables,"message_attempts")
    ids={row["request_id"] for row in attempts}
    if (any(row["mode"]!="preview" for row in attempts) or len(ids)!=len(attempts)
            or set(order)!=ids or len(order)!=len(ids)
            or any(row["request_id"] not in ids for name in ("message_origins","message_text_history") for row in mappings(tables,name))):
        raise Refused("Unexpected preview-message history")
    if any(row["mfa_pending"] or row["mfa_pending_until"] for row in mappings(tables,"accounts")):
        raise Refused("Pending MFA may not be restored")
    if any(row.get("private_call_journal","{}")!="{}" for row in mappings(tables,"accounts")):
        raise Refused("Saved browser journal consent may not be restored")
    if any(row["claimed_at"] is not None or row["claimed_revision"] is not None for row in mappings(tables,"device_inventory")):
        raise Refused("Claimed devices may not be restored")
    prompts=mappings(tables,"prompts");ids={row["id"] for row in prompts}
    if (len(ids)!=len(prompts) or len(ids)>MAX_PROMPTS or cfg.custom_prompts()-ids
            or any(not re.fullmatch(r"custom-[a-f0-9]{64}",row["id"]) or not 0<=row["seconds"]<=60 for row in prompts)):
        raise Refused("Invalid prompt registry")
    return revision,cfg

def pack(tables,order,files,source_uuid):
    PostgresCoreLabStore.check_uuid(source_uuid)
    revision,cfg=validate_rows(tables,order)
    return {"format":1,"schema_version":VERSION,"source_uuid":source_uuid,"source_revision":revision,
            "order":order,"tables":[{"name":name,"columns":[{"name":c.name,"kind":c.kind,"required":c.required} for c in table.columns],
                "rows":[row_text(row,table.columns) for row in table.rows],"digest":table.digest}
                for name,table in sorted(tables.items())],
            "greetings":{name:base64.b64encode(data).decode("ascii") for name,(data,_) in files.items()}}

def decode_field(value,column):
    if value=="N":
        if column.required:raise Refused("Required native value missing")
        return None
    prefix,body=value[:1],value[1:]
    kind=column.kind
    if kind=="INTEGER" and prefix=="I" and re.fullmatch(r"-?(?:0|[1-9][0-9]{0,18})",body):result=int(body)
    elif kind in ("TEXT","BLOB") and prefix==("T" if kind=="TEXT" else "B"):
        raw=bytes.fromhex(body);result=raw.decode("utf-8") if kind=="TEXT" else raw
    elif kind=="REAL" and prefix=="R" and len(body)==16:result=struct.unpack(">d",bytes.fromhex(body))[0]
    else:raise Refused("Unexpected typed recovery value")
    if field(result,kind)!=value:raise Refused("Noncanonical typed recovery value")
    return result

def unpack(payload):
    if (type(payload)!=dict or set(payload)!={"format","schema_version","source_uuid","source_revision","order","tables","greetings"}
            or type(payload["format"])!=int or payload["format"]!=1 or type(payload["schema_version"])!=int or payload["schema_version"]!=VERSION
            or type(payload["source_revision"])!=int or not isinstance(payload["tables"],list)
            or len(payload["tables"])!=len(CORE_TABLES) or type(payload["order"])!=list or len(payload["order"])>MAX_ROWS):
        raise Refused("Unsupported native recovery archive")
    PostgresCoreLabStore.check_uuid(payload["source_uuid"])
    tables={};count=0;size=0
    for raw in payload["tables"]:
        if type(raw)!=dict or set(raw)!={"name","columns","rows","digest"}:raise Refused("Invalid archive table")
        name=raw["name"]
        if name not in CORE_TABLES or name in tables or not isinstance(raw["columns"],list) or not 1<=len(raw["columns"])<=64 or type(raw["rows"])!=list:
            raise Refused("Unexpected archive table")
        cols=[];names=set()
        for c in raw["columns"]:
            if type(c)!=dict or set(c)!={"name","kind","required"} or c["kind"] not in set(PG_TYPES.values()) or type(c["required"])!=bool:
                raise Refused("Invalid column contract")
            qi(c["name"])
            if c["name"] in names:raise Refused("Duplicate column")
            names.add(c["name"]);cols.append(Column(c["name"],c["kind"],c["required"],0))
        values=[]
        for encoded in raw["rows"]:
            if not isinstance(encoded,str):raise Refused("Invalid recovery row")
            count+=1;size+=len(encoded)+1
            if count>MAX_ROWS or size>MAX_BYTES:raise Refused("Native recovery capacity exceeded")
            parts=encoded.split("|")
            if len(parts)!=len(cols):raise Refused("Unexpected row width")
            values.append(tuple(decode_field(v,c) for v,c in zip(parts,cols,strict=True)))
        table=Table(name,cols,values)
        if table.digest!=raw["digest"]:raise Refused("Native row digest differs")
        tables[name]=table
    order=payload["order"]
    if any(not isinstance(value,str) for value in order):raise Refused("Invalid attempt ordering")
    revision,cfg=validate_rows(tables,order)
    if revision!=payload["source_revision"]:raise Refused("Source revision differs")
    expected={row["id"]+".wav":row for row in mappings(tables,"prompts")}
    if type(payload["greetings"])!=dict or set(payload["greetings"])!=set(expected):
        raise Refused("Greeting inventory differs")
    files={}
    for name,encoded in payload["greetings"].items():
        if not isinstance(encoded,str) or len(encoded)>((MAX_WAV_BYTES+2)//3)*4:raise Refused("Greeting capacity exceeded")
        identifier,data,seconds=canonical_prompt(encoded)
        if (identifier+".wav"!=name or seconds!=expected[name]["seconds"]
                or base64.b64encode(data).decode("ascii")!=encoded):raise Refused("Greeting identity differs")
        files[name]=(data,None)
    return tables,order,revision,cfg,files

def unique_json(data):
    def pairs(items):
        result={}
        for k,v in items:
            if k in result:raise Refused("Duplicate archive key")
            result[k]=v
        return result
    return json.loads(data,object_pairs_hook=pairs)

def seal(payload,passphrase):
    clear=canonical(payload).encode("ascii")
    if len(clear)>MAX_ARCHIVE-len(MAGIC)-44:raise Refused("Native archive capacity exceeded")
    salt,nonce=secrets.token_bytes(16),secrets.token_bytes(12)
    header=MAGIC+salt+nonce
    if not 18<=len(passphrase.strip())<=256 or len(passphrase)>256 or "\x00" in passphrase:raise Refused("Invalid archive passphrase")
    return header+AESGCM(derive_key(passphrase,salt)).encrypt(nonce,clear,header)

def unseal(blob,passphrase):
    length=len(MAGIC)+28
    if not blob.startswith(MAGIC) or not length+16<len(blob)<=MAX_ARCHIVE:raise Refused("Unexpected native archive format")
    if not 18<=len(passphrase.strip())<=256 or len(passphrase)>256 or "\x00" in passphrase:raise Refused("Invalid archive passphrase")
    header=blob[:length]
    try:clear=AESGCM(derive_key(passphrase,header[len(MAGIC):len(MAGIC)+16])).decrypt(header[-12:],blob[length:],header)
    except InvalidTag:raise Refused("Native archive authentication failed") from None
    payload=unique_json(clear)
    return payload,unpack(payload)

def backup(state,password_file,source_uuid,archive,passphrase):
    PostgresCoreLabStore.check_uuid(source_uuid)
    state=state_identity(state,source_uuid)
    archive=protected_path(archive)
    if state in archive.parents or os.path.lexists(archive):raise Refused("Archive must be a new file outside source state")
    store=RehearsalConnection(password_file,source_uuid)
    with store.connect() as conn:
        store.verify_catalog(conn);store.begin_write(conn)
        tables,order=capture_rows(conn)
        rev,cfg=validate_rows(tables,order)
        store.validate_account_extensions(conn,cfg)
        folder,directory,files=media_plan(state/"unused",tables)
        blob=seal(pack(tables,order,files,source_uuid),passphrase)
        if directory_info(folder)!=directory or set(p.name for p in folder.iterdir())!=set(files):
            raise Refused("Greeting inventory changed")
        for name,(data,info) in files.items():
            if read_media(folder/name)!=(data,info):raise Refused("Greeting changed during capture")
        state_identity(state,source_uuid)
    # Authenticate and validate before publishing an exclusive protected archive.
    unseal(blob,passphrase)
    write_new(archive,blob);fsync_directory(archive.parent)
    return {"status":"encrypted-native-core-recovery-created","source_uuid":source_uuid,
            "source_revision":rev,"archive_sha256":hashlib.sha256(blob).hexdigest(),"greetings":len(files)}

def plan(archive,passphrase,target_uuid):
    PostgresCoreLabStore.check_uuid(target_uuid)
    path=protected_path(archive)
    blob=protected_file(path,MAX_ARCHIVE)
    payload,decoded=unseal(blob,passphrase)
    if payload["source_uuid"]==target_uuid:raise Refused("Recovery requires independently provisioned target UUID")
    sha=hashlib.sha256(blob).hexdigest()
    manifest={"source_uuid":payload["source_uuid"],"target_uuid":target_uuid,"source_revision":payload["source_revision"],
              "archive_sha256":sha,"schema_version":VERSION,"format":1}
    digest=hashlib.sha256(canonical(manifest).encode("ascii")).hexdigest()
    return path,manifest,digest,decoded

def preview(archive,passphrase,target_uuid):
    _,manifest,digest,(tables,_,_,_,files)=plan(archive,passphrase,target_uuid)
    return {**manifest,"status":"preview","plan_digest":digest,"rows":sum(len(t.rows) for t in tables.values()),"greetings":len(files)}

def restore(archive,passphrase,password_file,target_uuid,target,expected_digest):
    path,manifest,digest,(tables,order,revision,cfg,files)=plan(archive,passphrase,target_uuid)
    if expected_digest!=digest:raise Refused("Reviewed recovery digest differs")
    target=protected_path(target)
    if target==path.parent or target in path.parents:raise Refused("Recovery target overlaps archive")
    stage(target,files,digest)
    store=RehearsalConnection(password_file,target_uuid)
    with store.connect() as conn:
        namespace=conn.execute("SELECT namespace FROM calendar_identity WHERE id=1").fetchone()
        if not namespace or not re.fullmatch(r"[a-f0-9]{32}",namespace[0]):raise Refused("Target calendar identity missing")
        exercise(conn,store,tables,order,cfg,durable=True)
    with store.connect() as conn:
        store.begin_read(conn);store.verify_catalog(conn)
        verify_import_rows(conn,store,tables,order,cfg)
        if conn.execute("SELECT namespace FROM calendar_identity WHERE id=1").fetchone()!=namespace:
            raise Refused("Target calendar identity changed")
        if set(p.name for p in (target/"prompts").iterdir())!=set(files):raise Refused("Restored prompt inventory differs")
        for name,(data,_) in files.items():
            if read_media(target/"prompts"/name)[0]!=data:raise Refused("Restored prompt differs")
    receipt={**manifest,"plan_digest":digest,"status":"committed-and-verified","kind":"native-logical-recovery"}
    write_new(target/RECEIPT,(canonical(receipt)+"\n").encode("ascii"))
    write_new(target/MARKER,(target_uuid+"\n").encode("ascii"));fsync_directory(target)
    (target/IMPORT_PENDING).unlink();fsync_directory(target)
    return {**receipt,"greetings":len(files)}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=("backup","preview","restore"))
    p.add_argument("--archive",required=True,type=Path)
    p.add_argument("--passphrase-file",required=True,type=Path)
    p.add_argument("--database-uuid",required=True)
    p.add_argument("--password-file",type=Path)
    p.add_argument("--state",type=Path)
    p.add_argument("--plan-digest")
    p.add_argument("--confirm-synthetic-offline-lab",action="store_true",required=True)
    a=p.parse_args()
    try:
        phrase=protected_file(protected_path(a.passphrase_file),1024).decode("utf-8").rstrip("\r\n")
        if a.action=="backup" and a.state and a.password_file and not a.plan_digest:
            result=backup(a.state,a.password_file,a.database_uuid,a.archive,phrase)
        elif a.action=="preview" and not a.password_file and not a.state and not a.plan_digest:
            result=preview(a.archive,phrase,a.database_uuid)
        elif a.action=="restore" and a.state and a.password_file and a.plan_digest:
            result=restore(a.archive,phrase,a.password_file,a.database_uuid,a.state,a.plan_digest)
        else:raise Refused("Unsupported recovery options")
        print(json.dumps(result,sort_keys=True))
    except (OSError,ValueError,TypeError,KeyError,CoreUnavailable,RecursionError):
        print("Native core recovery refused or unconfirmed; preserve source and isolate any pending target.",file=sys.stderr)
        return 1
    return 0

if __name__=="__main__":raise SystemExit(main())
