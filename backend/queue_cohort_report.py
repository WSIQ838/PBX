"""Validated aggregate-only queue-entry service-level sample and CSV export."""
import csv
from datetime import datetime,timezone
import io
import json
import os
import re
import stat
import time

BASE=("answered","abandoned","timed_out","empty_exit","key_exit")
COUNTS=(*BASE,"within_30","within_60","unresolved","ambiguous","orphan","invalid_events")
WINDOW=86400
MAX=65536
QUEUE=re.compile(r"[1-9][0-9]{2,3}")

def report(path,policy,queue="",now=None):
    now=time.time() if now is None else now
    allowed={queue} & policy if queue else policy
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
            or type(gaps)!=int or not 0<=gaps<=2**40 or type(r["rows"])!=list or len(r["rows"])>50):
            raise ValueError()
        rows=[];seen=set()
        for row in r["rows"]:
            q=row["queue"]
            if not isinstance(q,str) or not QUEUE.fullmatch(q) or q in seen:raise ValueError()
            seen.add(q)
            if set(row)!={"queue",*COUNTS} or any(type(row[k])!=int or not 0<=row[k]<=(524288 if k=="invalid_events" else 12000) for k in COUNTS):raise ValueError()
            if not 0<=row["within_30"]<=row["within_60"]<=row["answered"]:raise ValueError()
            denominator=sum(row[k] for k in BASE)
            if denominator+sum(row[k] for k in ("unresolved","ambiguous","orphan"))>12000:raise ValueError()
            if q not in allowed:continue
            rows.append({**row,"matched":denominator,
                         "service_30_percent":round(100*row["within_30"]/denominator,1) if denominator else None,
                         "service_60_percent":round(100*row["within_60"]/denominator,1) if denominator else None})
        status=r["status"] if 0<=now-stamp<=60 else "stale"
        if r["status"]!="ready":rows=[]
        return {**zero,"status":status,"timestamp":stamp,"observed_since":since,"window_start":start,
                "gaps":gaps,"truncated":r["truncated"],"rows":sorted(rows,key=lambda row:row["queue"])}
    except FileNotFoundError:return zero
    except (OSError,ValueError,TypeError,KeyError,AttributeError):return {**zero,"status":"unavailable"}

def csv_export(result):
    if result["status"] not in ("ready","stale") or not result["rows"]:raise ValueError("No matched queue sample available")
    out=io.StringIO(newline="")
    fields=("queue",*COUNTS,"matched","service_30_percent","service_60_percent","snapshot_utc","window_start_utc",
            "observed_since_utc","report_status","sample_truncated","detected_discontinuities")
    writer=csv.DictWriter(out,fieldnames=fields)
    writer.writeheader()
    iso=lambda key:datetime.fromtimestamp(result[key],timezone.utc).isoformat()
    for row in result["rows"]:
        writer.writerow({**row,"snapshot_utc":iso("timestamp"),"window_start_utc":iso("window_start"),
                         "observed_since_utc":iso("observed_since"),"report_status":result["status"],
                         "sample_truncated":result["truncated"],"detected_discontinuities":result["gaps"]})
    return out.getvalue()
