"""Explicit, opt-in completed recording deletion requests; no admin spool writes."""
import json
import os
from pathlib import Path
import re
import secrets
import tempfile
import time
from pydantic import field_validator
from config import StrictModel
from store import Conflict
from recordings import ID, recordings, audio, bounded

REQUEST=re.compile(r"[a-f0-9]{32}")
SNAPSHOT=re.compile(r"revision-[A-Za-z0-9_-]{1,80}")
TERMINAL={"verified","changed","stale","unverified"}


class DeleteRecording(StrictModel):
    revision:int
    identifier:str

    @field_validator("identifier")
    @classmethod
    def identifier_valid(cls,v):
        if not ID.fullmatch(v):raise ValueError("Invalid recording identifier")
        return v


def report(store,path,rev,enabled):
    if not enabled:return None
    try:
        p=json.loads(bounded(path,32768))
        if (set(p)!={"revision","snapshot","boot","at","receipts"} or type(p["revision"])!=int
            or p["revision"]!=rev or rev!=store.generated_revision()
            or not SNAPSHOT.fullmatch(p["snapshot"]) or p["snapshot"]!=(store.generated/"current").resolve().name
            or not REQUEST.fullmatch(p["boot"]) or type(p["at"])!=int or not 0<=time.time()-p["at"]<=45
            or type(p["receipts"])!=dict or len(p["receipts"])>100):
            return None
        if any(not REQUEST.fullmatch(k) or type(v)!=str or v not in TERMINAL for k,v in p["receipts"].items()):
            return None
        return p
    except (OSError,ValueError,KeyError,TypeError):return None


def status(store,path):
    rev,cfg=store.read()
    return {"revision":rev,"can_delete":report(store,path,rev,cfg.recording.allow_deletion) is not None}


def enqueue(store,path,mirror,body,actor):
    now=int(time.time());d=store.generated/"recording-delete-requests"
    with store.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        rev,cfg=store.current(c)
        p=report(store,path,rev,cfg.recording.allow_deletion)
        if rev!=body.revision or p is None:
            raise Conflict("Recording deletion is disabled or the applied policy is not ready.")
        row=next((r for r in recordings(mirror)["recordings"] if r["id"]==body.identifier),None)
        if not row:raise FileNotFoundError()
        audio(mirror,body.identifier)
        if d.is_symlink():raise ValueError("Invalid request directory")
        d.mkdir(exist_ok=True,mode=0o755);d.chmod(0o755)
        retained=pending=0
        for f in d.glob("*.json"):
            if not REQUEST.fullmatch(f.stem) or f.is_symlink() or not f.is_file():continue
            age=now-f.stat().st_mtime
            if age>300:f.unlink(missing_ok=True);continue
            retained+=1
            if age<=60 and f.stem not in p["receipts"]:
                pending+=1
                try:old=json.loads(bounded(f,4096))
                except (OSError,ValueError):continue
                if isinstance(old,dict) and old.get("identifier")==body.identifier:raise Conflict("Deletion already pending.")
        if retained>=100 or pending>=4:raise Conflict("Recording deletion is busy.")
        key=secrets.token_hex(16)
        doc={"id":key,"revision":rev,"snapshot":p["snapshot"],"boot":p["boot"],"created":now,
             "identifier":body.identifier,"sha256":row["sha256"],"bytes":row["bytes"]}
        with tempfile.NamedTemporaryFile(dir=d,delete=False) as f:
            temp=Path(f.name);f.write(json.dumps(doc).encode())
        try:
            temp.chmod(0o644);os.replace(temp,d/(key+".json"))
        finally:temp.unlink(missing_ok=True)
        store.audit_event(c,"recording-delete-request",rev,actor,body.identifier)
    return {"id":key,"status":"submitted"}


def receipt(store,path,key):
    if not REQUEST.fullmatch(key):raise FileNotFoundError()
    try:
        q=json.loads(bounded(store.generated/"recording-delete-requests"/(key+".json"),4096))
        rev,cfg=store.read();p=report(store,path,rev,cfg.recording.allow_deletion)
        if not p:return {"status":"unverified"}
        if (q["snapshot"],q["boot"],q["revision"])!=(p["snapshot"],p["boot"],p["revision"]):
            return {"status":"stale"}
        return {"status":p["receipts"].get(key,"submitted" if time.time()-q["created"]<=60 else "expired")}
    except (OSError,ValueError,TypeError,KeyError):raise FileNotFoundError()
