"""Aggregate matched queue pause intervals; no caller IDs or free-text reasons."""
import os
import re
import stat

WINDOW=86400
LIMIT=512*1024
MEMBER=re.compile(r"PJSIP/([1-9][0-9]{2,3})")
EVENTS={"PAUSE":"pause_events","UNPAUSE":"resume_events","ADDMEMBER":"login_events","REMOVEMEMBER":"logout_events"}
FIELDS=(*EVENTS.values(),"matched_pauses","matched_pause_seconds","unmatched_resumes","ambiguous",
        "closed_by_membership","open_observed_pause","invalid_events")

def staffing(source,policy,now,since,gaps):
    start=max(now-WINDOW,since)
    allowed={(q,a) for q,agents in policy.items() for a in agents}
    result={"timestamp":now,"window_seconds":WINDOW,"observed_since":since,"window_start":start,
            "gaps":gaps,"status":"waiting" if allowed else "disabled","truncated":False,"rows":[]}
    if not allowed:return result
    try:
        fd=os.open(source,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        with os.fdopen(fd,"rb") as stream:
            info=os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):raise OSError("not regular")
            offset=max(0,info.st_size-LIMIT);stream.seek(offset);data=stream.read(LIMIT)
            if offset:data=data[data.find(b"\n")+1:] if b"\n" in data else b""
    except FileNotFoundError:return result
    except OSError:return {**result,"status":"unavailable"}
    result["status"]="ready";result["truncated"]=bool(offset)
    if data and not data.endswith(b"\n"):
        data=data[:data.rfind(b"\n")+1];result["truncated"]=True
    rows={};states={}
    for raw in data.splitlines():
        parts=raw.split(b"|",5)
        if len(parts)<5:continue
        try:
            stamp=int(parts[0].decode("ascii"))
            q,interface,event=(parts[i].decode("ascii") for i in (2,3,4))
        except (UnicodeError,ValueError):continue
        member=MEMBER.fullmatch(interface)
        if not start<=stamp<=now or stamp<=since or not q.startswith("q-") or not member or event not in EVENTS:continue
        key=(q[2:],member[1])
        if key not in allowed:continue
        row=rows.setdefault(key,dict.fromkeys(FIELDS,0))
        # state = observed pause start, ambiguity flag, last event time.
        s=states.setdefault(key,[None,False,None])
        if len(raw)>8192:
            row["invalid_events"]+=1;s[0]=None;s[1]=True;continue
        row[EVENTS[event]]+=1
        if s[2] is not None and stamp<s[2]:
            row["ambiguous"]+=1;s[0]=None;s[1]=True
            continue
        s[2]=stamp
        if event=="PAUSE":
            if s[0] is not None or s[1]:
                row["ambiguous"]+=1;s[0]=None;s[1]=True
            else:s[0]=stamp
        elif event=="UNPAUSE":
            if s[1] or s[0] is None:row["unmatched_resumes"]+=1
            else:
                row["matched_pauses"]+=1;row["matched_pause_seconds"]+=stamp-s[0]
            s[0]=None;s[1]=False
        else:
            # A membership change breaks the pause pairing; never equate
            # removal with an observed unpause or infer actual login duration.
            if s[0] is not None or s[1]:row["closed_by_membership"]+=1
            s[0]=None;s[1]=False
    for key,(started,ambiguous,_) in states.items():
        rows[key]["open_observed_pause"]=int(started is not None and not ambiguous)
    result["rows"]=[{"queue":q,"agent":a,**row} for (q,a),row in sorted(rows.items())]
    return result
