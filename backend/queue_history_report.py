"""Read only validated anonymous aggregate buckets, scoped to the current draft."""
import csv
import io
import json
import time
from datetime import date, datetime, timezone, timedelta
from queue_report import COUNT_FIELDS, AGENT_FIELDS, THRESHOLD_FIELDS, ABANDON_FIELDS, threshold_metrics, abandon_metrics

MAX=8*1024*1024
DAYS=30
MAX_ROWS=9000

def summarize_period(rows):
    """Group all validated matching buckets, never add agent totals to queue totals."""
    groups={}
    for row in rows:
        key=(row["queue"],row["agent"])
        fields=AGENT_FIELDS if key[1] else COUNT_FIELDS
        group=groups.setdefault(key,{"queue":key[0],"agent":key[1],"first_observed_day":row["day"],
                                     "last_observed_day":row["day"],"observed_days":0,
                                     **dict.fromkeys(fields,0),**dict.fromkeys(THRESHOLD_FIELDS,None)})
        group["first_observed_day"]=min(group["first_observed_day"],row["day"])
        group["last_observed_day"]=max(group["last_observed_day"],row["day"])
        group["observed_days"]+=1
        for k in fields:group[k]+=row[k]
        for k in (*THRESHOLD_FIELDS,*(() if key[1] else ABANDON_FIELDS)):
            value=row.get(k)
            if value is not None:group[k]=(group.get(k) or 0)+value
    result=[]
    for key,group in sorted(groups.items()):
        for prefix in ("connected_wait","completed_talk","abandoned_wait"):
            n=group.get(prefix+"_samples")
            group[prefix+"_average"]=round(group[prefix+"_seconds"]/n,1) if n else None
        n=group["connected_threshold_samples"]
        for boundary in (30,60):
            group[f"connected_within_{boundary}_percent"]=round(100*group[f"connected_within_{boundary}"]/n,1) if n else None
        if not key[1]:
            for k in ABANDON_FIELDS:group.setdefault(k,None)
        result.append(group)
    return result


def report(path, policy, queue="", day_from=None, day_to=None, now=None):
    now=time.time() if now is None else now
    today=datetime.fromtimestamp(now,timezone.utc).date()
    earliest=today-timedelta(days=DAYS-1)
    start=max(earliest,day_from) if day_from else earliest
    end=min(today,day_to) if day_to else today
    zero={"status":"waiting" if policy else "disabled","timestamp":None,"retention_days":DAYS,"gaps":0,
          "rows":[],"truncated":False,"period_rows":[],
          "period_start":start.isoformat() if start<=end else None,"period_end":end.isoformat() if start<=end else None,
          "period_days":max(0,(end-start).days+1)}
    if not policy:return zero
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
            if not a:abandon_metrics(row,entry)
            clean.append(entry)
        return {**zero,"status":r["status"] if 0<=now-stamp<=60 else "stale","timestamp":stamp,
                "gaps":gaps,"truncated":len(clean)>500,"period_rows":summarize_period(clean),
                "rows":sorted(clean,key=lambda x:(x["day"],x["queue"],x["agent"]),reverse=True)[:500]}
    except FileNotFoundError:return zero
    except (OSError,ValueError,KeyError,TypeError,OverflowError,AttributeError):return {**zero,"status":"unavailable"}


EXPORT_FIELDS=("day","queue","agent","scope",*COUNT_FIELDS,"connected_wait_average",
               "connected_threshold_samples","connected_within_30","connected_within_60",
               "connected_within_30_percent","connected_within_60_percent",
               "completed_talk_average",*ABANDON_FIELDS,"abandoned_wait_average","report_status","snapshot_utc","detected_discontinuities")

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


PERIOD_EXPORT_FIELDS=("period_start","period_end","period_days","first_observed_day","last_observed_day","observed_days",
                      *(k for k in EXPORT_FIELDS if k!="day"))

def period_csv_export(result):
    if result["status"] not in ("ready","catching_up","stale") or not result["period_rows"]:
        raise ValueError("No retained period totals available to export")
    out=io.StringIO(newline="")
    writer=csv.DictWriter(out,fieldnames=PERIOD_EXPORT_FIELDS,extrasaction="ignore")
    writer.writeheader()
    stamp=datetime.fromtimestamp(result["timestamp"],timezone.utc).isoformat()
    for row in result["period_rows"]:
        writer.writerow({**row,"scope":"agent" if row["agent"] else "queue",
                         "period_start":result["period_start"],"period_end":result["period_end"],
                         "period_days":result["period_days"],"report_status":result["status"],
                         "snapshot_utc":stamp,"detected_discontinuities":result["gaps"]})
    return out.getvalue()
