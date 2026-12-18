"""Scoped web-mailbox mutations; never writes the native voicemail spool."""
import json,os,re,secrets,tempfile,time
from pathlib import Path
from typing import Literal
from pydantic import field_validator
from config import StrictModel
from store import Conflict
from voicemail import mailbox
from supervisor import IDENT,SNAPSHOT

STATUSES={"verified","changed","unverified","stale","processing"}
class VoiceAction(StrictModel):
    identifier:str
    action:Literal["read","unread","delete"]
    @field_validator("identifier")
    @classmethod
    def opaque(cls,v):
        if not re.fullmatch(r"[a-f0-9]{64}",v):raise ValueError("invalid voicemail identifier")
        return v

def report(path):
    try:
        with path.open("rb") as f:raw=f.read(65537)
        if len(raw)>65536:raise ValueError()
        p=json.loads(raw)
        if (p["status"]!="ready" or type(p["timestamp"])!=int or not 0<=time.time()-p["timestamp"]<=20
            or not IDENT.fullmatch(p["boot"]) or not SNAPSHOT.fullmatch(p["snapshot"]) or type(p["revision"])!=int
            or type(p["mailboxes"])!=list or len(p["mailboxes"])>100 or type(p["receipts"])!=dict or len(p["receipts"])>512):raise ValueError()
        for k,v in p["receipts"].items():
            if not IDENT.fullmatch(k) or type(v)!=dict or v.get("status") not in STATUSES:raise ValueError()
        return p
    except (OSError,ValueError,TypeError,KeyError):return None

def ready(store,telemetry,extension,rev,cfg):
    p=report(telemetry)
    if not any(m.extension==extension and m.web_access and m.web_manage for m in cfg.mailboxes):return None
    if not p or p["revision"]!=rev or store.generated_revision()!=rev or p["snapshot"]!=(store.generated/"current").resolve().name or extension not in p["mailboxes"]:return None
    return p

def enqueue(store,telemetry,voice,actor,body):
    now=int(time.time())
    with store.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        rev,cfg=store.current(c)
        # Recheck assignment at the acceptance transaction boundary.
        user=c.execute("SELECT extension FROM accounts WHERE username=? AND role='user' AND enabled=1",(actor.username,)).fetchone()
        if not user or user[0]!=actor.extension:raise ValueError("Account assignment changed")
        p=ready(store,telemetry,actor.extension,rev,cfg)
        if not p:raise Conflict("Voicemail management is unavailable; current configuration must be applied.")
        entry=next((m for m in mailbox(voice,actor.extension)["messages"] if m["id"]==body.identifier and m["manageable"]),None)
        if entry is None:raise FileNotFoundError()
        if (body.action=="read" and entry["folder"]!="INBOX") or (body.action=="unread" and entry["folder"]!="Old"):raise Conflict("Message folder changed")
        directory=store.generated/"voicemail-requests"
        if directory.is_symlink():raise ValueError()
        directory.mkdir(exist_ok=True,mode=0o755);directory.chmod(0o755)
        pending=0;retained=[]
        for path in directory.glob("*.json"):
            if not IDENT.fullmatch(path.stem) or path.is_symlink():continue
            age=now-path.stat().st_mtime
            if age>180:path.unlink(missing_ok=True);continue
            retained.append(path)
            if age>35 or p["receipts"].get(path.stem,{}).get("status") in STATUSES-{"processing"}:continue
            pending+=1
            with path.open("rb") as f:old=json.loads(f.read(4097))
            if old.get("extension")==actor.extension:raise Conflict("A mailbox operation is already pending")
        if pending>=16 or len(retained)>=128:raise Conflict("Mailbox operation queue busy")
        rid=secrets.token_hex(16)
        request={"id":rid,"boot":p["boot"],"snapshot":p["snapshot"],"revision":rev,"created":now,"extension":actor.extension,
                 "actor":actor.username,"message":body.identifier,"action":body.action}
        with tempfile.NamedTemporaryFile(dir=directory,delete=False) as f:tmp=Path(f.name);f.write(json.dumps(request).encode())
        try:tmp.chmod(0o644);os.replace(tmp,directory/(rid+".json"))
        finally:tmp.unlink(missing_ok=True)
        store.audit_event(c,"voicemail-"+body.action,rev,actor.username,actor.extension)
    return {"id":rid,"status":"submitted"}

def receipt(store,telemetry,actor,identifier):
    if not IDENT.fullmatch(identifier):raise FileNotFoundError()
    try:
        with (store.generated/"voicemail-requests"/(identifier+".json")).open("rb") as f:req=json.loads(f.read(4097))
        if req["actor"]!=actor.username or req["extension"]!=actor.extension:raise FileNotFoundError()
        p=report(telemetry)
        if not p:return {"status":"unverified"}
        if req["boot"]!=p["boot"] or req["snapshot"]!=p["snapshot"]:return {"status":"stale"}
        status=p["receipts"].get(identifier,{}).get("status")
        return {"status":status if status in STATUSES else "submitted" if time.time()-req["created"]<=30 else "expired"}
    except (OSError,ValueError,KeyError,TypeError):raise FileNotFoundError()
