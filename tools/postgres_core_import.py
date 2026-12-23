"""Durable, journal-gated native core import into a pristine disposable lab.

Protected sanitized offline synthetic SQLite source and canonical greetings
only. Never run on a live installation, production data, or a used target.
Preview binds the exact source, media and independently pinned target UUID.
No engine apply, generated-state transfer, or automatic rollback of an
ambiguous database commit. A retained pending marker blocks BOTH stores.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import sqlite3
import re

from postgres_core_rehearsal import (source_plan,exercise,verify_import_rows,
                                     RehearsalConnection,Refused)
from postgres_stage import canonical,offline_info
from postgres_core_lab import PostgresCoreLabStore,CoreUnavailable,MARKER,IMPORT_PENDING,VERSION
from prompts import canonical_prompt,MAX_PROMPTS,MAX_WAV_BYTES

RECEIPT="core-postgres-import.receipt.json"


def directory_info(path):
    info=path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.geteuid() or info.st_mode&0o077:
        raise Refused("Protected owner-only directory required")
    return info.st_dev,info.st_ino,info.st_mtime_ns,info.st_ctime_ns


def file_info(info):
    return info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns


def read_media(path):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as stream:
        info=os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid()
                or info.st_mode&0o077 or not 0<info.st_size<=MAX_WAV_BYTES):
            raise Refused("Protected canonical greeting required")
        data=stream.read(MAX_WAV_BYTES+1)
        if file_info(os.fstat(stream.fileno()))!=file_info(info) or len(data)!=info.st_size:
            raise Refused("Greeting changed during read")
    if file_info(path.lstat())!=file_info(info):
        raise Refused("Greeting replaced during read")
    return data,file_info(info)


def media_plan(source,tables):
    folder=source.parent/"prompts"
    directory=directory_info(folder)
    table=tables["prompts"]
    columns=[c.name for c in table.columns]
    rows=[dict(zip(columns,row,strict=True)) for row in table.rows]
    if len(rows)>MAX_PROMPTS:raise Refused("Greeting capacity exceeded")
    expected={row["id"]+".wav" for row in rows}
    if {item.name for item in folder.iterdir()}!=expected:
        raise Refused("Greeting directory differs from source metadata")
    files={}
    for row in rows:
        name=row["id"]+".wav"
        data,info=read_media(folder/name)
        identifier,canonical_bytes,seconds=canonical_prompt(base64.b64encode(data).decode("ascii"))
        if identifier!=row["id"] or canonical_bytes!=data or seconds!=row["seconds"]:
            raise Refused("Greeting content, identity or duration mismatch")
        files[name]=(data,info)
    if directory_info(folder)!=directory:raise Refused("Greeting directory changed")
    return folder,directory,files


def check_source(source,before,folder,directory,files):
    if offline_info(source)!=before or directory_info(folder)!=directory:
        raise Refused("Offline source changed")
    if {item.name for item in folder.iterdir()}!=set(files):
        raise Refused("Greeting directory changed")
    for name,(_,info) in files.items():
        if file_info((folder/name).lstat())!=info:
            raise Refused("Greeting changed")


def plan(source,expected_uuid):
    PostgresCoreLabStore.check_uuid(expected_uuid)
    source=Path(source).absolute()
    if source.resolve(strict=True)!=source:
        raise Refused("Canonical protected source path required")
    snap,tables,order,revision,cfg,digest,before=source_plan(source)
    if revision<1:
        raise Refused("Durable import requires a nonempty source configuration revision")
    folder,directory,files=media_plan(source,tables)
    check_source(source,before,folder,directory,files)
    manifest={"format":1,"schema_version":VERSION,"target_uuid":expected_uuid,
              "source_revision":revision,"source_digest":digest,
              "rows":sum(len(t.rows) for t in snap.tables),
              "greetings":{name:hashlib.sha256(data).hexdigest() for name,(data,_) in files.items()}}
    plan_digest=hashlib.sha256(canonical(manifest).encode("ascii")).hexdigest()
    return source,before,folder,directory,files,tables,order,cfg,manifest,plan_digest


def preview(source,expected_uuid):
    *_,manifest,digest=plan(source,expected_uuid)
    return {"status":"preview","target_uuid":expected_uuid,"source_revision":manifest["source_revision"],
            "rows":manifest["rows"],"greetings":len(manifest["greetings"]),"plan_digest":digest}


def fsync_directory(path):
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:os.fsync(fd)
    finally:os.close(fd)


def write_new(path,data):
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def stage(target,files,digest):
    directory_info(target.parent)
    # Caller must choose a never-used directory under a protected parent.
    # Refuse even an empty existing target, symlink, or previous attempt.
    target.mkdir(mode=0o700)
    fsync_directory(target.parent)
    write_new(target/IMPORT_PENDING,(digest+"\n").encode("ascii"))
    fsync_directory(target)
    (target/"prompts").mkdir(mode=0o700)
    for name,(data,_) in files.items():
        write_new(target/"prompts"/name,data)
    fsync_directory(target/"prompts")
    fsync_directory(target)


def durable_import(source,password_file,expected_uuid,target,expected_digest):
    source,before,folder,directory,files,tables,order,cfg,manifest,digest=plan(source,expected_uuid)
    if digest!=expected_digest:
        raise Refused("Reviewed import preview digest differs")
    target=Path(target).absolute()
    if target.parent.resolve(strict=True)!=target.parent or target.name in ("", ".", ".."):
        raise Refused("Canonical protected target path required")
    if target==source.parent or source.parent in target.parents or target in source.parents:
        raise Refused("Source and target state must be disjoint")
    # Pending is created before any database write. On errors and ambiguous
    # commit outcomes leave it in place; never overwrite or auto-retry.
    stage(target,files,digest)
    store=RehearsalConnection(password_file,expected_uuid)
    with store.connect() as conn:
        namespace=conn.execute("SELECT namespace FROM calendar_identity WHERE id=1").fetchone()
        if not namespace or not re.fullmatch(r"[a-f0-9]{32}",namespace[0]):
            raise Refused("Target identity missing or invalid")
        exercise(conn,store,tables,order,cfg,durable=True)
        check_source(source,before,folder,directory,files)
    # A new, consistent transaction checks committed rows, generated order,
    # and immutable target identity. Import alone cannot apply Asterisk.
    with store.connect() as conn:
        store.begin_read(conn)
        store.verify_catalog(conn)
        verify_import_rows(conn,store,tables,order,cfg)
        if conn.execute("SELECT namespace FROM calendar_identity WHERE id=1").fetchone()!=namespace:
            raise Refused("Target calendar identity changed")
        if {item.name for item in (target/"prompts").iterdir()}!=set(files):
            raise Refused("Published greeting directory differs")
        for name,(expected,_) in files.items():
            data,_=read_media(target/"prompts"/name)
            if data!=expected:raise Refused("Published greeting integrity mismatch")
    check_source(source,before,folder,directory,files)
    receipt={**manifest,"plan_digest":digest,"status":"committed-and-verified"}
    write_new(target/RECEIPT,(canonical(receipt)+"\n").encode("ascii"))
    write_new(target/MARKER,(expected_uuid+"\n").encode("ascii"))
    fsync_directory(target)
    # Receipt and identity are durable before making the target usable.
    (target/IMPORT_PENDING).unlink()
    fsync_directory(target)
    return {"status":"committed-and-verified","target_uuid":expected_uuid,
            "source_revision":manifest["source_revision"],"rows":manifest["rows"],
            "greetings":len(files),"plan_digest":digest}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=("preview","import"))
    p.add_argument("--source",type=Path,required=True)
    p.add_argument("--database-uuid",required=True)
    p.add_argument("--password-file",type=Path)
    p.add_argument("--target-state",type=Path)
    p.add_argument("--plan-digest")
    p.add_argument("--confirm-synthetic-offline-copy",action="store_true",required=True)
    a=p.parse_args()
    try:
        if a.action=="preview":
            if a.password_file or a.target_state or a.plan_digest:raise Refused("Preview does not use target credentials")
            result=preview(a.source,a.database_uuid)
        else:
            if not a.password_file or not a.target_state or not a.plan_digest:raise Refused("Import requires exact preview and fresh target")
            result=durable_import(a.source,a.password_file,a.database_uuid,a.target_state,a.plan_digest)
        print(json.dumps(result,sort_keys=True))
    except (OSError,ValueError,KeyError,TypeError,CoreUnavailable,sqlite3.Error):
        print("Native import refused or unconfirmed; preserve source and isolate any pending target.",file=sys.stderr)
        return 1
    return 0


if __name__=="__main__":raise SystemExit(main())
