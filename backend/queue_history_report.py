"""Read only validated anonymous aggregate buckets, scoped to the current draft."""
import csv
import io
import json
import time
from datetime import date, datetime, timezone, timedelta
from queue_report import COUNT_FIELDS, AGENT_FIELDS, threshold_metrics

MAX=8*1024*1024
DAYS=30
MAX_ROWS=9000

def report(path, policy, queue="", day_from=None, day_to=None, now=None):
    now=time.time() if now is None else now
    zero={"status":"waiting" if policy else "disabled","timestamp":None,"retention_days":DAYS,"gaps":0,"rows":[],"truncated":False}
    if not policy:return zero
    today=datetime.fromtimestamp(now,timezone.utc).date()
    earliest=today-timedelta(days=DAYS-1)
    try:
        with path.open("rb") as f:raw=f.read(MAX+1)
        if len(raw)>MAX:raise ValueError()
        r=json.loads(raw)
        stamp=r["timestamp"];gaps=r["gaps"];rows=r["rows"]
        if (type(stamp)!=int or not 0<=stamp<=253402300799 or type(gaps)!=int or not 0<=gaps<=2**40 or r["retention_days"]!=DAYS
            or r["status"] not in ("waiting","ready","catching_up","disabled")
            or not isinstance(rows,list) or len(rows)>MAX_ROWS):
            raise ValueError()
        clean=[];seen=set()
        for row in rows:
            d,q,a=row["day"],row["queue"],row["agent"]
            day=date.fromisoformat(d)
            if day.isoformat()!=d or not isinstance(q,str) or not isinstance(a,str):raise ValueError()
            if q not in policy or (a and a not in policy[q]) or not earliest<=day<=today:continue
            if queue and q!=queue or day_from and day<day_from or day_to and day>day_to:continue
            key=(d,q,a)
            if key in seen:raise ValueError()
            seen.add(key)
            fields=AGENT_FIELDS if a else COUNT_FIELDS
            if any(type(row[k])!=int or not 0<=row[k]<=2**40 for k in fields):raise ValueError()
            entry={"day":d,"queue":q,"agent":a,**{k:row[k] for k in fields}}
            for p in ("connected_wait","completed_talk"):
                n=entry[p+"_samples"]
                entry[p+"_average"]=round(entry[p+"_seconds"]/n,1) if n else None
            threshold_metrics(row,entry)
            clean.append(entry)
        return {**zero,"status":r["status"] if 0<=now-stamp<=60 else "stale","timestamp":stamp,
                "gaps":gaps,"truncated":len(clean)>500,
                "rows":sorted(clean,key=lambda x:(x["day"],x["queue"],x["agent"]),reverse=True)[:500]}
    except FileNotFoundError:return zero
    except (OSError,ValueError,KeyError,TypeError,OverflowError,AttributeError):return {**zero,"status":"unavailable"}


EXPORT_FIELDS=("day","queue","agent","scope",*COUNT_FIELDS,"connected_wait_average",
               "connected_threshold_samples","connected_within_30","connected_within_60",
               "connected_within_30_percent","connected_within_60_percent",
               "completed_talk_average","report_status","snapshot_utc","detected_discontinuities")

def csv_export(result):
    """Export only validated rows; preserve unknown cells and evidence of gaps."""
    if result["status"] not in ("ready","catching_up","stale") or not result["rows"]:
        raise ValueError("No retained daily rows available to export")
    if result["truncated"]:
        raise ValueError("Narrow the filters to at most 500 daily rows")
    out=io.StringIO(newline="")
    writer=csv.DictWriter(out,fieldnames=EXPORT_FIELDS,extrasaction="ignore")
    writer.writeheader()
    stamp=datetime.fromtimestamp(result["timestamp"],timezone.utc).isoformat()
    for row in result["rows"]:
        writer.writerow({**row,"scope":"agent" if row["agent"] else "queue",
                         "report_status":result["status"],"snapshot_utc":stamp,
                         "detected_discontinuities":result["gaps"]})
    return out.getvalue()
