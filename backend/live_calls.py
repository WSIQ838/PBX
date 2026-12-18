"""Opaque short-lived controls for opt-in simple internal direct calls."""
from pathlib import Path
import json
import os
import re
import secrets
import tempfile
import time
from pydantic import field_validator
from config import StrictModel
from store import Conflict

ID=re.compile(r"[a-f0-9]{32}")
NUMBER=re.compile(r"[1-9][0-9]{2,3}")
SNAPSHOT=re.compile(r"revision-[A-Za-z0-9_-]{1,80}")
TERMINAL={"verified","changed","stale","unverified"}


class Disconnect(StrictModel):
    revision:int
    call:str

    @field_validator("call")
    @classmethod
    def valid_call(cls,v):
        if not ID.fullmatch(v):raise ValueError("Invalid live-call identifier")
        return v


def read_json(path,limit):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as f:raw=f.read(limit+1)
    if len(raw)>limit:raise ValueError("oversized JSON")
    return json.loads(raw)


def report(store,telemetry,rev,allowed,now=None):
    now=time.time() if now is None else now
    try:
        p=read_json(telemetry,65536)
        if (set(p)!={"status","timestamp","revision","snapshot","boot","calls","receipts"}
            or p["status"]!="ready" or type(p["timestamp"])!=int or not 0<=now-p["timestamp"]<=15
            or type(p["revision"])!=int or p["revision"]!=rev or store.generated_revision()!=rev
            or not ID.fullmatch(p["boot"]) or not SNAPSHOT.fullmatch(p["snapshot"])
            or p["snapshot"]!=(store.generated/"current").resolve().name
            or type(p["calls"])!=dict or len(p["calls"])>100 or type(p["receipts"])!=dict or len(p["receipts"])>128):
            return None
        for key,row in p["calls"].items():
            if (not ID.fullmatch(key) or type(row)!=dict or set(row)!={"from","to"}
                    or not all(isinstance(row[n],str) and NUMBER.fullmatch(row[n]) and row[n] in allowed for n in ("from","to"))
                    or row["from"]==row["to"]):
                return None
        for key,value in p["receipts"].items():
            if (not ID.fullmatch(key) or type(value)!=dict or set(value)!={"at","status"}
                    or type(value["at"])!=int or value["status"] not in TERMINAL):return None
        return p
    except (OSError,ValueError,KeyError,TypeError):return None


def available(store,telemetry):
    rev,cfg=store.read()
    allowed=set(cfg.active_call_members)
    p=report(store,telemetry,rev,allowed) if len(allowed)>=2 else None
    return {"revision":rev,"enabled":len(allowed)>=2,
            "status":"ready" if p else "unavailable" if allowed else "disabled",
            "calls":[{"id":key,**value} for key,value in p["calls"].items()] if p else []}


def enqueue(store,telemetry,body,actor):
    now=int(time.time());directory=store.generated/"live-call-requests"
    with store.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        rev,cfg=store.current(c)
        allowed=set(cfg.active_call_members)
        p=report(store,telemetry,rev,allowed,now) if len(allowed)>=2 else None
        if rev!=body.revision or not p:raise Conflict("Apply current draft and refresh live calls.")
        if body.call not in p["calls"]:raise Conflict("Call has changed or is no longer eligible.")
        if directory.is_symlink():raise ValueError("Invalid request directory")
        directory.mkdir(exist_ok=True,mode=0o755);directory.chmod(0o755)
        pending=retained=0
        for file in directory.glob("*.json"):
            if not ID.fullmatch(file.stem) or file.is_symlink() or not file.is_file():continue
            age=now-file.stat().st_mtime
            if age>180:file.unlink(missing_ok=True);continue
            retained+=1
            if age<=20 and file.stem not in p["receipts"]:
                pending+=1
                try:old=read_json(file,4096)
                except (OSError,ValueError,TypeError):continue
                if isinstance(old,dict) and old.get("call")==body.call:raise Conflict("Disconnect already pending.")
        if pending>=8 or retained>=128:raise Conflict("Live call control busy.")
        key=secrets.token_hex(16)
        doc={"id":key,"boot":p["boot"],"snapshot":p["snapshot"],"created":now,**body.model_dump()}
        with tempfile.NamedTemporaryFile(dir=directory,delete=False) as f:
            temp=Path(f.name);f.write(json.dumps(doc).encode())
        try:
            temp.chmod(0o644);os.replace(temp,directory/(key+".json"))
        finally:temp.unlink(missing_ok=True)
        store.audit_event(c,"live-call-disconnect-request",rev,actor,body.call)
    return {"id":key,"status":"submitted"}


def receipt(store,telemetry,key):
    if not ID.fullmatch(key):raise FileNotFoundError()
    try:
        doc=read_json(store.generated/"live-call-requests"/(key+".json"),4096)
        rev,cfg=store.read();p=report(store,telemetry,rev,set(cfg.active_call_members))
        if not p:return {"status":"unverified"}
        if doc["snapshot"]!=p["snapshot"] or doc["boot"]!=p["boot"] or doc["revision"]!=p["revision"]:
            return {"status":"stale"}
        status=p["receipts"].get(key,{}).get("status")
        return {"status":status if status in TERMINAL else "submitted" if time.time()-doc["created"]<=15 else "expired"}
    except (OSError,ValueError,TypeError,KeyError):raise FileNotFoundError()
