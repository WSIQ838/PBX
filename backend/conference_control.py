"""Bounded room moderation and opt-in non-host removal; no raw channel names/audio."""
import json
import os
import re
import secrets
import tempfile
import time
from pathlib import Path
from typing import Literal
from pydantic import field_validator
from config import StrictModel, extension_number
from store import Conflict

ID=re.compile(r"[a-f0-9]{32}")
SNAPSHOT=re.compile(r"revision-[A-Za-z0-9_-]{1,80}")
ROOM=re.compile(r"[1-9][0-9]{2,3}")
TERMINAL={"verified","changed","inactive","unverified","stale"}
MAX_PENDING=8

class ConferenceAction(StrictModel):
    revision:int
    room:str
    action:Literal["lock","unlock","kick","mute","unmute"]
    participant:str=""
    expected_participants:int
    expected_locked:bool

    @field_validator("participant")
    @classmethod
    def valid_participant(cls,v):
        if v and not ID.fullmatch(v):raise ValueError("Invalid opaque participant identity")
        return v

    @field_validator("room")
    @classmethod
    def valid_room(cls,v):return extension_number(v)

    @field_validator("expected_participants")
    @classmethod
    def valid_count(cls,v):
        if not 1<=v<=50:raise ValueError("Active room participant count required")
        return v

def read_json(path,limit):
    with path.open("rb") as f: raw=f.read(limit+1)
    if len(raw)>limit:raise ValueError("oversized JSON")
    return json.loads(raw)

def read_report(path,now=None):
    try:
        p=read_json(path,65536);now=time.time() if now is None else now
        if (p["status"]!="ready" or type(p["timestamp"])!=int or not 0<=now-p["timestamp"]<=15
            or type(p["revision"])!=int or p["revision"]<0 or not ID.fullmatch(p["boot"])
            or not SNAPSHOT.fullmatch(p["snapshot"]) or type(p["rooms"])!=dict or len(p["rooms"])>50
            or type(p["receipts"])!=dict or len(p["receipts"])>128):raise ValueError()
        for n,row in p["rooms"].items():
            if (not ROOM.fullmatch(n) or type(row)!=dict or set(row)!={"participants","locked"}
                or type(row["participants"])!=int or not 1<=row["participants"]<=50 or type(row["locked"])!=bool):
                raise ValueError()
        details=p.get("participant_details",{})
        if type(details)!=dict or len(details)>50 or not set(details)<=set(p["rooms"]):raise ValueError()
        tokens=set()
        for room,rows in details.items():
            if type(rows)!=dict or len(rows)>p["rooms"][room]["participants"]:raise ValueError()
            for token,number in rows.items():
                if not ID.fullmatch(token) or not ROOM.fullmatch(number) or token in tokens:raise ValueError()
                tokens.add(token)
        if len(tokens)>100:raise ValueError()
        muted=p.get("participant_mute_states",{})
        if type(muted)!=dict or not set(muted)<=tokens or any(type(v)!=bool for v in muted.values()):raise ValueError()
        for k,v in p["receipts"].items():
            if not ID.fullmatch(k) or type(v)!=dict or set(v)!={"at","status"} or type(v["at"])!=int or v["status"] not in TERMINAL:
                raise ValueError()
        return p
    except (OSError,ValueError,KeyError,TypeError):return None

def current_report(store,telemetry,revision,now=None):
    p=read_report(telemetry,now)
    if not p or p["revision"]!=revision or store.generated_revision()!=revision:
        return None
    if p["snapshot"]!=(store.generated/"current").resolve().name:return None
    return p

def available(store,telemetry,include_participants=False):
    rev,cfg=store.read()
    p=current_report(store,telemetry,rev)
    rooms=[]
    for room in cfg.conferences:
        if not room.moderator_controls:continue
        info=p["rooms"].get(room.number) if p else None
        rooms.append({"room":room.number,"name":room.name,
                      "status":"active" if info else "inactive" if p else "unknown",
                      "participants":info["participants"] if info else 0 if p else None,
                      "locked":info["locked"] if info else None})
        if include_participants and (room.moderator_participant_removal or room.moderator_participant_audio):
            allowed=set(room.members)-set(room.hosts)
            details=p.get("participant_details",{}).get(room.number,{}) if p and info else {}
            if room.moderator_participant_removal:
                rooms[-1]["removable_participants"]=[{"id":token,"extension":n} for token,n in sorted(details.items()) if n in allowed]
            if room.moderator_participant_audio:
                muted=p.get("participant_mute_states",{}) if p else {}
                rooms[-1]["audio_participants"]=[{"id":token,"extension":n,"muted":muted[token]} for token,n in sorted(details.items()) if n in allowed and token in muted]
    return {"revision":rev,"status":"ready" if p else "unavailable","rooms":rooms}

def enqueue(store,telemetry,body,actor):
    now=int(time.time());directory=store.generated/"conference-requests"
    with store.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        rev,cfg=store.current(c)
        room=next((r for r in cfg.conferences if r.number==body.room and r.moderator_controls),None)
        if room is None:
            raise ValueError("Conference moderation not enabled")
        p=current_report(store,telemetry,rev,now)
        if body.revision!=rev or not p:raise Conflict("Generate and apply the current draft; refresh live conference status.")
        row=p["rooms"].get(body.room)
        if row!={"participants":body.expected_participants,"locked":body.expected_locked}:
            raise Conflict("Conference state changed; refresh before moderating.")
        if body.action in ("kick","mute","unmute"):
            enabled=room.moderator_participant_removal if body.action=="kick" else room.moderator_participant_audio
            if not enabled or not body.participant:raise ValueError("Participant moderation is not enabled")
            number=p.get("participant_details",{}).get(body.room,{}).get(body.participant)
            if number not in set(room.members)-set(room.hosts):raise Conflict("Participant changed; refresh before moderation.")
            if body.action!="kick" and p.get("participant_mute_states",{}).get(body.participant) is not (body.action=="unmute"):
                raise Conflict("Participant mute state changed or is unavailable; refresh before moderating.")
        elif body.participant:raise ValueError("Room operations cannot include a participant")
        elif row["locked"]==(body.action=="lock"):raise Conflict("Requested state is already active.")
        if directory.is_symlink():raise ValueError("Invalid request directory")
        directory.mkdir(exist_ok=True,mode=0o755);directory.chmod(0o755)
        retained=[]
        pending=0
        for file in directory.glob("*.json"):
            if not ID.fullmatch(file.stem) or file.is_symlink() or not file.is_file():continue
            age=now-file.stat().st_mtime
            if age>180:
                file.unlink(missing_ok=True);continue
            if age<=20 and file.stem not in p["receipts"]:
                pending+=1
                try:old=read_json(file,4096)
                except (OSError,ValueError,TypeError):continue
                if isinstance(old,dict) and old.get("room")==body.room:raise Conflict("An operation for this room is pending.")
            retained.append(file)
        if pending>=MAX_PENDING or len(retained)>=128:raise Conflict("Conference moderation is busy.")
        key=secrets.token_hex(16)
        doc={"id":key,"boot":p["boot"],"snapshot":p["snapshot"],"created":now,**body.model_dump(exclude={"participant"} if body.action in ("lock","unlock") else set())}
        with tempfile.NamedTemporaryFile(dir=directory,delete=False) as f:
            tmp=Path(f.name);f.write(json.dumps(doc).encode())
        try:
            tmp.chmod(0o644);os.replace(tmp,directory/(key+".json"))
        finally:tmp.unlink(missing_ok=True)
        store.audit_event(c,"conference-"+body.action,rev,actor,body.room)
    return {"id":key,"status":"submitted"}

def receipt(store,telemetry,key):
    if not ID.fullmatch(key):raise FileNotFoundError()
    try:
        req=read_json(store.generated/"conference-requests"/(key+".json"),4096)
        p=read_report(telemetry)
        if not p:return {"status":"unverified"}
        if (req["boot"]!=p["boot"] or req["snapshot"]!=p["snapshot"]
            or req["revision"]!=p["revision"]):return {"status":"stale"}
        result=p["receipts"].get(key,{}).get("status")
        return {"status":result if result in TERMINAL else "submitted" if time.time()-req["created"]<=15 else "expired"}
    except (OSError,ValueError,KeyError,TypeError):raise FileNotFoundError()
