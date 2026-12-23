"""Incremental opt-in daily queue/agent aggregates. No call identifiers are persisted."""
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time
from datetime import datetime, timezone, timedelta
from queue_cohort import cohort
from queue_staffing import staffing
from queue_summary import EVENTS, AGENT_EVENTS, COUNTS, AGENT_FIELDS, THRESHOLD_FIELDS, ABANDON_FIELDS, read_policy, record_threshold, record_abandon

BATCH = 512 * 1024
MAX_LINE = 8192
DAYS = 30
MAX_ROWS = 9000  # 30 days * (50 queues + 250 queue/agent pairs)
MAX_STATE = 16 * 1024 * 1024
HOUR_DAYS = 7
MAX_HOURS = HOUR_DAYS * 24 * 50
QUEUE_FIELDS = (*COUNTS, "connected_wait_seconds", "connected_wait_samples",
                "completed_talk_seconds", "completed_talk_samples", *THRESHOLD_FIELDS, *ABANDON_FIELDS)


def atomic_json(path, value, mode):
    fd, temp = tempfile.mkstemp(prefix=".queue-history-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(value, f, separators=(",", ":"))
        os.chmod(temp, mode)
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def utc_day(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc).date()


def load_state(path):
    try:
        with path.open("rb") as f:
            raw = f.read(MAX_STATE+1)
        if len(raw)>MAX_STATE:raise ValueError()
        s=json.loads(raw)
        if (s.get("version")!=1 or not isinstance(s.get("rows"),dict) or len(s["rows"])>MAX_ROWS
                or not isinstance(s["policy"],dict) or type(s["gaps"])!=int or s["gaps"]<0):
            raise ValueError()
        return s
    except FileNotFoundError:
        return {"version":1,"policy":{},"cursor":None,"gaps":0,"rows":{}}
    except (ValueError,TypeError,KeyError,AttributeError):
        # Never backfill after losing a checkpoint; expose discontinuity.
        return {"version":1,"policy":{},"cursor":None,"gaps":1,"rows":{}}


def record_event(row,event,params,duration):
    row[EVENTS[event]]+=1
    if event=="ABANDON":record_abandon(row,params)
    if duration is not None:
        metric="connected_wait" if event=="CONNECT" else "completed_talk"
        row[metric+"_seconds"]+=duration
        row[metric+"_samples"]+=1
        if event=="CONNECT":record_threshold(row,duration)


def update(source, state_path, output, policy, now=None):
    source,state_path,output=map(Path,(source,state_path,output))
    now=int(time.time()) if now is None else now
    today=utc_day(now)
    cutoff=(today-timedelta(days=DAYS-1)).isoformat()
    policy={q:sorted(set(members)) for q,members in sorted(policy.items())}
    if len(policy)>50 or sum(map(len,policy.values()))>250:
        raise ValueError("historical statistics policy exceeds capacity")
    state=load_state(state_path)
    before_gaps=state["gaps"]
    changed=state["policy"]!=policy
    if changed:
        state["gaps"]+=int(bool(state["policy"]))
        state["cursor"]=None
        state["policy"]=policy
    rows=state["rows"]
    for key in list(rows):
        parts=key.split("|")
        if len(parts)!=3:
            del rows[key];continue
        day,queue,agent=parts
        if not cutoff<=day<=today.isoformat() or queue not in policy or (agent and agent not in policy[queue]):
            del rows[key]
    # Hourly events share the SAME checkpoint as daily events. Older installs
    # retain their daily history without inventing historical hourly coverage.
    hourly=state.setdefault("hourly",{})
    hourly_since=state.setdefault("hourly_since",now)
    if (not isinstance(hourly,dict) or len(hourly)>MAX_HOURS
            or type(hourly_since)!=int or not 0<=hourly_since<=now):
        hourly=state["hourly"]={}
        hourly_since=state["hourly_since"]=now
        state["gaps"]+=1
    hour_cutoff=(today-timedelta(days=HOUR_DAYS-1)).isoformat()
    for key in list(hourly):
        parts=key.split("|")
        if len(parts)!=2 or not hour_cutoff<=parts[0][:10]<=today.isoformat() or parts[1] not in policy:
            del hourly[key]
    if not policy:
        state["hourly_since"]=hourly_since=now
    status="disabled" if not policy else "waiting"
    if policy:
        try:f=source.open("rb")
        except FileNotFoundError:
            if state["cursor"] is not None:
                state["gaps"]+=1
                state["cursor"]=None
            f=None
        if f is not None:
            with f:
                info=os.fstat(f.fileno());size=info.st_size
                prefix=f.read(min(size,256));old=state["cursor"]
                valid=False
                if old is not None:
                    n=old["prefix_length"]
                    valid=(info.st_dev==old["device"] and info.st_ino==old["inode"]
                           and size>=old["position"] and len(prefix)>=n
                           and hashlib.sha256(prefix[:n]).hexdigest()==old["prefix_sha"])
                if old is not None and not valid:
                    state["gaps"]+=1
                if changed or (old is not None and not valid):
                    # Policy transition or rotation: skip the existing log rather than
                    # counting unapproved or potentially duplicated historical events.
                    pos=size
                    f.seek(max(0,size-1))
                    skip=bool(size and f.read(1)!=b"\n")
                else:
                    pos=old["position"] if valid else 0
                    skip=bool(old["skip"]) if valid else False
                f.seek(pos);data=f.read(BATCH);consumed=0
                if skip and data:
                    end=data.find(b"\n")
                    if end<0:consumed=len(data);data=b""
                    else:consumed=end+1;data=data[consumed:];skip=False
                end=data.rfind(b"\n")
                if end>=0:
                    complete=data[:end+1];consumed+=len(complete)
                    for line in complete.splitlines():
                        if len(line)>MAX_LINE:continue
                        fields=line.decode("utf-8",errors="replace").split("|")
                        if len(fields)<5:continue
                        stamp,_,queue,agent,event,*params=fields
                        if not queue.startswith("q-") or queue[2:] not in policy or event not in EVENTS:continue
                        queue=queue[2:]
                        try:
                            stamp=int(stamp)
                            if stamp>now or stamp<now-DAYS*86400:continue
                            day=utc_day(stamp).isoformat()
                        except (ValueError,OverflowError,OSError):continue
                        if day<cutoff:continue
                        targets=[(queue,"",QUEUE_FIELDS)]
                        match=re.fullmatch(r"PJSIP/([1-9][0-9]{2,3})",agent)
                        if event in AGENT_EVENTS and match and match[1] in policy[queue]:
                            targets.append((queue,match[1],AGENT_FIELDS))
                        duration=None
                        if event in ("CONNECT","COMPLETEAGENT","COMPLETECALLER"):
                            try:
                                seconds=int(params[0 if event=="CONNECT" else 1])
                                if 0<=seconds<=86400:duration=seconds
                            except (IndexError,ValueError):pass
                        # The event timestamp is the hour of the event itself,
                        # not of a reconstructed unique caller/session.
                        if day>=hour_cutoff and stamp>=hourly_since:
                            hour=datetime.fromtimestamp(stamp,timezone.utc).strftime("%Y-%m-%dT%H:00Z")
                            hour_key=hour+"|"+queue
                            if hour_key in hourly or len(hourly)<MAX_HOURS:
                                row=hourly.setdefault(hour_key,dict.fromkeys(QUEUE_FIELDS,0))
                                record_event(row,event,params,duration)
                        for q,a,fields in targets:
                            key="|".join((day,q,a))
                            if key not in rows and len(rows)>=MAX_ROWS:continue
                            row=rows.setdefault(key,dict.fromkeys(fields,0))
                            record_event(row,event,params,duration)
                elif len(data)>MAX_LINE:
                    consumed+=len(data);skip=True
                position=pos+consumed
                state["cursor"]={"device":info.st_dev,"inode":info.st_ino,"position":position,
                                 "prefix_length":len(prefix),"prefix_sha":hashlib.sha256(prefix).hexdigest(),"skip":skip}
                status="catching_up" if size-position>MAX_LINE else "ready"
    else:
        state["cursor"]=None
    # No identifier history on disk: only a coverage boundary. Any known stream
    # or policy discontinuity starts a fresh cohort observation window.
    cohort_since=state.get("cohort_since")
    if changed or state["gaps"]!=before_gaps or not policy or type(cohort_since)!=int or not 0<=cohort_since<=now:
        cohort_since=now
    state["cohort_since"]=cohort_since
    atomic_json(state_path,state,0o600)
    atomic_json(output.with_name("queue-cohort.json"),
                cohort(source,policy,now,cohort_since,state["gaps"]),0o644)
    atomic_json(output.with_name("queue-staffing.json"),
                staffing(source,policy,now,cohort_since,state["gaps"]),0o644)
    published=[]
    for key,row in sorted(rows.items(),reverse=True):
        day,queue,agent=key.split("|")
        published.append({"day":day,"queue":queue,"agent":agent,**row})
    atomic_json(output,{"timestamp":now,"status":status,"retention_days":DAYS,"gaps":state["gaps"],"rows":published},0o644)
    published_hours=[]
    for key,row in sorted(hourly.items()):
        hour,queue=key.split("|")
        published_hours.append({"hour":hour,"queue":queue,**row})
    atomic_json(output.with_name("queue-hourly.json"),{"timestamp":now,"status":status,
                "retention_days":HOUR_DAYS,"gaps":state["gaps"],"observed_since":hourly_since,
                "rows":published_hours},0o644)


if __name__=="__main__":
    update(Path("/var/log/asterisk/queue_log"),Path("/var/lib/asterisk/pbx-queue-history.json"),
           Path("/telemetry/queue-history.json"),read_policy(Path("/run/asterisk/pbx-active/queue-history-policy.json")))
