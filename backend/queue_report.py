"""Validate an aggregate report; never expose raw queue log or caller IDs."""
from pathlib import Path
import time,json,re

COUNT_FIELDS=("entered","connected","completed","abandoned","timed_out","empty_exit","key_exit","ring_no_answer",
              "connected_wait_seconds","connected_wait_samples","completed_talk_seconds","completed_talk_samples")
def queue_report(path: Path,now=None):
    zero={"status":"waiting","timestamp":None,"window_seconds":86400,"truncated":False,"queues":[]}
    now=time.time() if now is None else now
    try:
        with path.open("rb") as f:data=f.read(65537)
        if len(data)>65536:raise ValueError()
        r=json.loads(data);stamp=r["timestamp"];rows=r["queues"]
        if type(stamp)!=int or r["window_seconds"]!=86400 or r["status"] not in ("ok","no_data","unavailable") or type(rows)!=list or len(rows)>100 or type(r["truncated"])!=bool:
            raise ValueError()
        clean=[];seen=set()
        for row in rows:
            q=row["queue"]
            if not isinstance(q,str) or not re.fullmatch(r"[1-9][0-9]{2,3}",q) or q in seen:raise ValueError()
            seen.add(q)
            if any(type(row[k])!=int or not 0<=row[k]<=2**40 for k in COUNT_FIELDS):raise ValueError()
            entry={"queue":q,**{k:row[k] for k in COUNT_FIELDS}}
            for prefix in ("connected_wait","completed_talk"):
                n=entry[prefix+"_samples"]
                entry[prefix+"_average"]=round(entry[prefix+"_seconds"]/n,1) if n else None
            clean.append(entry)
        return {"status":r["status"] if 0<=now-stamp<=60 else "stale","timestamp":stamp,"window_seconds":86400,
                "truncated":r["truncated"],"queues":clean}
    except FileNotFoundError:return zero
    except (OSError,ValueError,TypeError,KeyError):return {**zero,"status":"unavailable"}
