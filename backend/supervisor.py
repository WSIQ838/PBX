"""Revision/boot-bound queue supervision through a narrow local file protocol."""
from pathlib import Path
import json, os, re, secrets, tempfile, time
from typing import Literal
from pydantic import field_validator
from config import StrictModel, extension_number
from store import Conflict

IDENT=re.compile(r"[a-f0-9]{32}")
SNAPSHOT=re.compile(r"revision-[A-Za-z0-9_\-]+")
MAX_PENDING=16
RECEIPT_STATUSES={"verified","not-member","unverified","stale","processing"}

class QueueAction(StrictModel):
    revision:int
    queue:str
    extension:str
    action:Literal["pause","resume","login","logout"]
    @field_validator("queue","extension")
    @classmethod
    def numbers(cls,v):return extension_number(v)

def read_report(path,now=None):
    try:
        with path.open("rb") as f:raw=f.read(131073)
        if len(raw)>131072:raise ValueError()
        p=json.loads(raw);now=time.time() if now is None else now
        if (p["status"]!="ready" or type(p["timestamp"])!=int or not 0<=now-p["timestamp"]<=20
            or type(p["revision"])!=int or not IDENT.fullmatch(p["boot"]) or not SNAPSHOT.fullmatch(p["snapshot"])
            or type(p["queues"])!=dict or len(p["queues"])>100 or type(p["receipts"])!=dict or len(p["receipts"])>512):raise ValueError()
        for q,m in p["queues"].items():
            if not re.fullmatch(r"[1-9][0-9]{2,3}",q) or type(m)!=dict or len(m)>30:raise ValueError()
            for n,state in m.items():
                if not re.fullmatch(r"[1-9][0-9]{2,3}",n) or type(state)!=dict or type(state.get("paused"))!=bool:raise ValueError()
        for k,v in p["receipts"].items():
            if not IDENT.fullmatch(k) or type(v)!=dict or v.get("status") not in RECEIPT_STATUSES or type(v.get("at"))!=int:raise ValueError()
        return p
    except (OSError,ValueError,KeyError,TypeError):return None

def available(store,telemetry):
    rev,cfg=store.read()
    report=read_report(telemetry)
    current=(store.generated/"current").resolve().name
    selected=[q for q in cfg.queues if q.supervisor_controls]
    # A missing queue header is an unknown report, not logged-out agents.
    # The worker normally publishes exactly the selected queue set.
    fresh=bool(selected) and report is not None and report["revision"]==rev==store.generated_revision() and report["snapshot"]==current and set(report["queues"])=={q.number for q in selected}
    phones={p.number:p for p in cfg.extensions}
    if fresh and any(set(report["queues"][q.number])-{n for n in q.members if not phones[n].do_not_disturb} for q in selected):
        fresh=False
    if fresh and ((store.generated/"current").resolve().name!=current or store.read()[0]!=rev):
        fresh=False
    rows=[]
    for q in selected:
        members=report["queues"][q.number] if fresh else {}
        for n in q.members:
            if phones[n].do_not_disturb:continue
            state=members.get(n)
            paused=state.get("paused") if isinstance(state,dict) else None
            rows.append({"queue":q.number,"queue_name":q.name,"extension":n,"name":phones[n].name,
                         "dynamic":q.dynamic_membership,"membership":("logged-out" if state is None else "paused" if paused is True else "logged-in" if paused is False else "unknown") if fresh else "unknown"})
    return {"revision":rev,"status":"disabled" if not selected else "ready" if fresh else "unavailable",
            "timestamp":report["timestamp"] if fresh else None,"agents":rows}

def enqueue(store,telemetry,body,actor):
    now=int(time.time());directory=store.generated/"supervisor-requests"
    # The transaction serializes submissions and revision changes. No user input becomes a file path.
    with store.connect() as c:
        store.begin_write(c)
        rev,cfg=store.current(c)
        report=read_report(telemetry,now)
        snapshot=(store.generated/"current").resolve().name
        if body.revision!=rev or not report or report["revision"]!=rev or store.generated_revision()!=rev or report["snapshot"]!=snapshot:
            raise Conflict("Generate and apply the current configuration; wait for fresh supervisor status.")
        queue=next((q for q in cfg.queues if q.number==body.queue and q.supervisor_controls),None)
        phone=next((e for e in cfg.extensions if e.number==body.extension and not e.do_not_disturb),None)
        if not queue or not phone or phone.number not in queue.members or (body.action in ("login","logout") and not queue.dynamic_membership):
            raise ValueError("Queue operation not allowed")
        if body.queue not in report["queues"]:raise Conflict("Queue state unavailable")
        if directory.is_symlink():raise ValueError("Invalid request directory")
        directory.mkdir(exist_ok=True,mode=0o755);directory.chmod(0o755)
        pending=0
        for path in directory.glob("*.json"):
            if not IDENT.fullmatch(path.stem) or path.is_symlink():continue
            if now-path.stat().st_mtime>180: path.unlink(missing_ok=True);continue
            # Count only requests that can still be executed; completed requests remain for receipt polling.
            if path.stem in report["receipts"] and report["receipts"][path.stem].get("status")!="processing":continue
            if now-path.stat().st_mtime<=35:
                pending+=1
                try:
                    with path.open("rb") as f:old=json.loads(f.read(4097))
                    if old["queue"]==body.queue and old["extension"]==body.extension:raise Conflict("An operation for this agent is still pending.")
                except (OSError,KeyError,TypeError,ValueError):pass
        if pending>=MAX_PENDING:raise Conflict("Supervisor queue is busy")
        # Retained completed files count is also capped; retain receipts independently in the engine heartbeat.
        paths=sorted((p for p in directory.glob("*.json") if IDENT.fullmatch(p.stem)),key=lambda p:p.stat().st_mtime)
        if len(paths)>=128:
            for p in paths[:len(paths)-127]:
                if now-p.stat().st_mtime>35 or p.stem in report["receipts"]:p.unlink(missing_ok=True)
            if len(list(directory.glob("*.json")))>=128:raise Conflict("Supervisor queue is busy")
        identifier=secrets.token_hex(16)
        data={"id":identifier,"boot":report["boot"],"snapshot":snapshot,"revision":rev,"created":now,**body.model_dump(exclude={"revision"})}
        with tempfile.NamedTemporaryFile(dir=directory,delete=False) as f:tmp=Path(f.name);f.write(json.dumps(data).encode())
        try:
            tmp.chmod(0o644);os.replace(tmp,directory/(identifier+".json"))
        finally:tmp.unlink(missing_ok=True)
        store.audit_event(c,"queue-supervisor-"+body.action,rev,actor,body.queue+"/"+body.extension)
    return {"id":identifier,"status":"submitted"}

def receipt(store,telemetry,identifier):
    if not IDENT.fullmatch(identifier):raise FileNotFoundError()
    try:
        p=store.generated/"supervisor-requests"/(identifier+".json")
        with p.open("rb") as f:req=json.loads(f.read(4097))
        report=read_report(telemetry)
        if report is None:return {"status":"unverified"}
        if req["boot"]!=report["boot"] or req["snapshot"]!=report["snapshot"]:return {"status":"stale"}
        value=report["receipts"].get(identifier,{}).get("status")
        return {"status":value if value in RECEIPT_STATUSES else "submitted" if time.time()-req["created"]<=30 else "expired"}
    except (OSError,ValueError,KeyError,TypeError):raise FileNotFoundError()
