"""Queue-only event-hour analytics, bounded to one explicitly enabled queue."""
import csv
from datetime import datetime,timezone,timedelta
import io
import json
import os
import re
import time
from queue_report import COUNT_FIELDS,THRESHOLD_FIELDS,ABANDON_FIELDS,threshold_metrics,abandon_metrics

DAYS=7
MAX_ROWS=DAYS*24*50
MAX_BYTES=8*1024*1024
HOUR_FORMAT="%Y-%m-%dT%H:00Z"
NUMBER=re.compile(r"[1-9][0-9]{2,3}")

def report(path,policy,queue,day_from=None,day_to=None,now=None):
    now=time.time() if now is None else now
    today=datetime.fromtimestamp(now,timezone.utc).date()
    earliest=today-timedelta(days=DAYS-1)
    start=max(earliest,day_from) if day_from else earliest
    end=min(today,day_to) if day_to else today
    result={"status":"waiting" if queue in policy else "disabled","timestamp":None,
            "retention_days":DAYS,"gaps":0,"observed_since":None,"queue":queue,
            "period_start":start.isoformat() if start<=end else None,
            "period_end":end.isoformat() if start<=end else None,"rows":[]}
    if queue not in policy:return result
    try:
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        with os.fdopen(fd,"rb") as stream:raw=stream.read(MAX_BYTES+1)
        if len(raw)>MAX_BYTES:raise ValueError()
        data=json.loads(raw)
        stamp=data["timestamp"];since=data["observed_since"];gaps=data["gaps"]
        if (type(stamp)!=int or not 0<=stamp<=253402300799 or type(since)!=int or not 0<=since<=stamp
                or type(gaps)!=int or not 0<=gaps<=2**40 or data["retention_days"]!=DAYS
                or data["status"] not in ("ready","waiting","catching_up","disabled")
                or type(data["rows"])!=list or len(data["rows"])>MAX_ROWS):
            raise ValueError()
        rows=[];seen=set()
        for row in data["rows"]:
            q=row["queue"];hour=row["hour"]
            if not isinstance(q,str) or not NUMBER.fullmatch(q) or not isinstance(hour,str):raise ValueError()
            moment=datetime.strptime(hour,HOUR_FORMAT).replace(tzinfo=timezone.utc)
            if moment.strftime(HOUR_FORMAT)!=hour:raise ValueError()
            if q!=queue or not start<=moment.date()<=end:continue
            if moment.timestamp()>stamp or moment.timestamp()+3600<=since or hour in seen:raise ValueError()
            seen.add(hour)
            if any(type(row[k])!=int or not 0<=row[k]<=2**40 for k in COUNT_FIELDS):raise ValueError()
            entry={"hour":hour,"queue":q,**{k:row[k] for k in COUNT_FIELDS}}
            for prefix,count in (("connected_wait","connected"),("completed_talk","completed")):
                n=entry[prefix+"_samples"];seconds=entry[prefix+"_seconds"]
                if not 0<=n<=entry[count] or not 0<=seconds<=86400*n:raise ValueError()
                entry[prefix+"_average"]=round(seconds/n,1) if n else None
            threshold_metrics(row,entry);abandon_metrics(row,entry)
            rows.append(entry)
        return {**result,"status":data["status"] if 0<=now-stamp<=60 else "stale",
                "timestamp":stamp,"observed_since":since,"gaps":gaps,"rows":sorted(rows,key=lambda row:row["hour"])}
    except FileNotFoundError:return result
    except (OSError,ValueError,TypeError,KeyError,OverflowError,AttributeError):
        return {**result,"status":"unavailable"}

FIELDS=("hour","queue",*COUNT_FIELDS,*THRESHOLD_FIELDS,*ABANDON_FIELDS,
        "connected_wait_average","completed_talk_average","abandoned_wait_average",
        "connected_within_30_percent","connected_within_60_percent",
        "snapshot_utc","first_hourly_observation_utc","report_status","detected_discontinuities")

def csv_export(result):
    if result["status"] not in ("ready","catching_up","stale") or not result["rows"]:
        raise ValueError("No retained hourly events available to export")
    out=io.StringIO(newline="")
    writer=csv.DictWriter(out,fieldnames=FIELDS,extrasaction="ignore")
    writer.writeheader()
    stamp=datetime.fromtimestamp(result["timestamp"],timezone.utc).isoformat()
    since=datetime.fromtimestamp(result["observed_since"],timezone.utc).isoformat()
    for row in result["rows"]:
        writer.writerow({**row,"snapshot_utc":stamp,"first_hourly_observation_utc":since,
                         "report_status":result["status"],"detected_discontinuities":result["gaps"]})
    return out.getvalue()
