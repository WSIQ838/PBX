"""Current-policy-scoped aggregate queue staffing transitions and pause sample."""
import csv
from datetime import datetime,timezone
import io
import json
import os
import re
import stat
import time

WINDOW=86400
MAX=256*1024
NUMBER=re.compile(r"[1-9][0-9]{2,3}")
COUNTS=("pause_events","resume_events","login_events","logout_events","matched_pauses","matched_pause_seconds",
        "unmatched_resumes","ambiguous","closed_by_membership","open_observed_pause","invalid_events")

def report(path,policy,queue="",now=None):
    now=time.time() if now is None else now
    allowed={(q,n) for q,agents in policy.items() for n in agents if not queue or queue==q}
    zero={"queue":queue,"status":"waiting" if allowed else "disabled","timestamp":None,"observed_since":None,
          "window_start":None,"window_seconds":WINDOW,"gaps":0,"truncated":False,"rows":[]}
    if not allowed:return zero
    try:
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        with os.fdopen(fd,"rb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):raise ValueError()
            raw=f.read(MAX+1)
        if len(raw)>MAX:raise ValueError()
        r=json.loads(raw)
        stamp=r["timestamp"];since=r["observed_since"];start=r["window_start"];gaps=r["gaps"]
        if (type(stamp)!=int or type(since)!=int or type(start)!=int or not 0<=since<=stamp<=253402300799
            or start!=max(stamp-WINDOW,since) or r["window_seconds"]!=WINDOW
            or r["status"] not in ("ready","waiting","disabled","unavailable") or type(r["truncated"])!=bool
            or type(gaps)!=int or not 0<=gaps<=2**40 or type(r["rows"])!=list or len(r["rows"])>250):raise ValueError()
        rows=[];seen=set()
        for row in r["rows"]:
            q,a=row["queue"],row["agent"]
            if not all(isinstance(v,str) and NUMBER.fullmatch(v) for v in (q,a)) or (q,a) in seen:raise ValueError()
            seen.add((q,a))
            if set(row)!={"queue","agent",*COUNTS} or any(type(row[k])!=int or not 0<=row[k]<=524288 for k in COUNTS):raise ValueError()
            if (row["matched_pauses"]>row["pause_events"] or row["matched_pauses"]+row["unmatched_resumes"]>row["resume_events"]
                or row["matched_pause_seconds"]>WINDOW or (not row["matched_pauses"] and row["matched_pause_seconds"])
                or row["open_observed_pause"] not in (0,1) or row["open_observed_pause"]>row["pause_events"]
                or row["closed_by_membership"]>row["login_events"]+row["logout_events"]):raise ValueError()
            if (q,a) in allowed:rows.append({**row,"mean_matched_pause_seconds":round(row["matched_pause_seconds"]/row["matched_pauses"],1) if row["matched_pauses"] else None})
        status=r["status"] if 0<=now-stamp<=60 else "stale"
        return {**zero,"status":status,"timestamp":stamp,"observed_since":since,"window_start":start,
                "gaps":gaps,"truncated":r["truncated"],"rows":sorted(rows,key=lambda x:(x["queue"],x["agent"])) if r["status"]=="ready" else []}
    except FileNotFoundError:return zero
    except (OSError,ValueError,TypeError,KeyError,AttributeError):return {**zero,"status":"unavailable"}

def csv_export(r):
    if r["status"] not in ("ready","stale") or not r["rows"]:raise ValueError("No staffing sample available")
    out=io.StringIO(newline="")
    cols=("queue","agent",*COUNTS,"mean_matched_pause_seconds","snapshot_utc","window_start_utc",
          "observed_since_utc","report_status","sample_truncated","detected_discontinuities")
    writer=csv.DictWriter(out,fieldnames=cols);writer.writeheader()
    iso=lambda k:datetime.fromtimestamp(r[k],timezone.utc).isoformat()
    for row in r["rows"]:
        writer.writerow({**row,"snapshot_utc":iso("timestamp"),"window_start_utc":iso("window_start"),
            "observed_since_utc":iso("observed_since"),"report_status":r["status"],
            "sample_truncated":r["truncated"],"detected_discontinuities":r["gaps"]})
    return out.getvalue()
