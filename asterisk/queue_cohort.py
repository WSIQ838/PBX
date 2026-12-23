"""Rolling matched queue-entry cohorts. Identifiers exist only in process memory."""
import os
import re
import stat
from pathlib import Path

WINDOW=86400
LIMIT=512*1024
MAX_SESSIONS=12000
ID=re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
OUTCOMES={"CONNECT":"answered","ABANDON":"abandoned","EXITWITHTIMEOUT":"timed_out",
          "EXITEMPTY":"empty_exit","EXITWITHKEY":"key_exit"}
FIELDS=(*OUTCOMES.values(),"within_30","within_60","unresolved","ambiguous","orphan","invalid_events")
RELEVANT={"ENTERQUEUE",*OUTCOMES,"COMPLETEAGENT","COMPLETECALLER"}

def cohort(source,policy,now,since,gaps):
    start=max(now-WINDOW,since)
    result={"timestamp":now,"window_seconds":WINDOW,"observed_since":since,"window_start":start,
            "gaps":gaps,"status":"disabled" if not policy else "waiting","truncated":False,"rows":[]}
    if not policy:return result
    try:
        fd=os.open(source,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        with os.fdopen(fd,"rb") as f:
            info=os.fstat(f.fileno())
            if not stat.S_ISREG(info.st_mode):raise OSError("not regular")
            offset=max(0,info.st_size-LIMIT)
            f.seek(offset);data=f.read(LIMIT)
            if offset:
                newline=data.find(b"\n")
                data=data[newline+1:] if newline>=0 else b""
    except FileNotFoundError:return result
    except OSError:return {**result,"status":"unavailable"}
    result["status"]="ready"
    result["truncated"]=bool(offset)
    if data and not data.endswith(b"\n"):
        data=data[:data.rfind(b"\n")+1]
        result["truncated"]=True
    rows={};sessions={}
    for raw in data.splitlines():
        # Split bounded prefix only, never decode caller/agent fields or parameters.
        fields=raw.split(b"|",5)
        if len(fields)<5:continue
        try:
            stamp_s,identifier,queue,event=(fields[i].decode("ascii") for i in (0,1,2,4))
            stamp=int(stamp_s)
        except (ValueError,UnicodeError):continue
        if not start<=stamp<=now or stamp<=since or not queue.startswith("q-") or queue[2:] not in policy or event not in RELEVANT:continue
        queue=queue[2:];row=rows.setdefault(queue,dict.fromkeys(FIELDS,0))
        if len(raw)>8192 or not ID.fullmatch(identifier) or identifier in ("NONE","REALTIME","UNKNOWN"):
            row["invalid_events"]+=1
            continue
        key=(queue,identifier)
        if key not in sessions:
            if len(sessions)>=MAX_SESSIONS:
                result["truncated"]=True
                continue
            sessions[key]=[None,None,False,False,None]
        s=sessions[key]
        # No guessed pairing: multiple entries/terminals and time reversals invalidate the session.
        if s[4] is not None and stamp<s[4]:s[2]=True
        s[4]=stamp
        if event=="ENTERQUEUE":
            if s[0] is not None or s[1] is not None or s[3]:s[2]=True
            s[0]=stamp
        elif event in OUTCOMES:
            if s[1] is not None or s[3]:s[2]=True
            s[1]=(event,stamp)
        else:
            if s[3] or (s[1] and s[1][0]!="CONNECT"):s[2]=True
            s[3]=True
    for (queue,_), (entry,terminal,bad,completed,_) in sessions.items():
        row=rows[queue]
        if entry is None:
            row["orphan"]+=1
        elif bad or (completed and (not terminal or terminal[0]!="CONNECT")) or (terminal and terminal[1]<entry):
            row["ambiguous"]+=1
        elif terminal is None:
            row["unresolved"]+=1
        else:
            event,end=terminal;row[OUTCOMES[event]]+=1
            if event=="CONNECT":
                row["within_30"]+=int(end-entry<=30)
                row["within_60"]+=int(end-entry<=60)
    result["rows"]=[{"queue":queue,**row} for queue,row in sorted(rows.items())]
    return result
