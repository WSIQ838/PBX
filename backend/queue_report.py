"""Validate an aggregate report; never expose raw queue log or caller IDs."""
from pathlib import Path
import time,json,re

COUNT_FIELDS=("entered","connected","completed","abandoned","timed_out","empty_exit","key_exit","ring_no_answer",
              "connected_wait_seconds","connected_wait_samples","completed_talk_seconds","completed_talk_samples")
AGENT_FIELDS=("connected","completed","ring_no_answer","connected_wait_seconds","connected_wait_samples","completed_talk_seconds","completed_talk_samples")

THRESHOLD_FIELDS=("connected_threshold_samples","connected_within_30","connected_within_60")

def threshold_metrics(row,entry):
    present=[k in row for k in THRESHOLD_FIELDS]
    if not any(present):
        # Compatible with older published reports. Unknown is not zero.
        entry.update({k:None for k in THRESHOLD_FIELDS})
        entry.update(connected_within_30_percent=None,connected_within_60_percent=None)
        return
    if not all(present) or any(type(row[k])!=int or not 0<=row[k]<=2**40 for k in THRESHOLD_FIELDS):
        raise ValueError("invalid wait threshold counts")
    n,fast,medium=(row[k] for k in THRESHOLD_FIELDS)
    if not 0<=fast<=medium<=n<=min(entry["connected_wait_samples"],entry["connected"]):
        raise ValueError("inconsistent wait threshold counts")
    entry.update({k:row[k] for k in THRESHOLD_FIELDS})
    entry.update(connected_within_30_percent=round(100*fast/n,1) if n else None,
                 connected_within_60_percent=round(100*medium/n,1) if n else None)

ABANDON_FIELDS=("abandoned_wait_samples","abandoned_wait_seconds","abandoned_over_30","abandoned_over_60")

def abandon_metrics(row, entry):
    # Legacy and agent rows have no abandonment wait sample. Do not infer a zero.
    present=[k in row for k in ABANDON_FIELDS]
    if not any(present):
        entry.update({k:None for k in ABANDON_FIELDS})
        entry["abandoned_wait_average"]=None
        return
    if not all(present) or any(type(row[k])!=int or not 0<=row[k]<=2**40 for k in ABANDON_FIELDS):
        raise ValueError("invalid abandoned wait counts")
    n,seconds,over30,over60=(row[k] for k in ABANDON_FIELDS)
    if (not 0<=over60<=over30<=n<=entry["abandoned"] or
        not 31*over30+30*over60<=seconds<=30*(n-over30)+60*(over30-over60)+86400*over60):
        raise ValueError("inconsistent abandoned wait counts")
    entry.update({k:row[k] for k in ABANDON_FIELDS})
    entry["abandoned_wait_average"]=round(seconds/n,1) if n else None


def queue_report(path: Path,now=None):
    zero={"status":"waiting","timestamp":None,"window_seconds":86400,"truncated":False,"queues":[],"agents":[],"agents_truncated":False}
    now=time.time() if now is None else now
    try:
        with path.open("rb") as f:data=f.read(262145)
        if len(data)>262144:raise ValueError()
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
            threshold_metrics(row,entry)
            abandon_metrics(row,entry)
            clean.append(entry)
        agents=r.get("agents",[]);agents_truncated=r.get("agents_truncated",False)
        if not isinstance(agents,list) or len(agents)>250 or type(agents_truncated)!=bool:raise ValueError()
        clean_agents=[];agent_seen=set()
        for row in agents:
            pair=(row["queue"],row["agent"])
            if any(not isinstance(n,str) or not re.fullmatch(r"[1-9][0-9]{2,3}",n) for n in pair) or pair in agent_seen:raise ValueError()
            agent_seen.add(pair)
            if any(type(row[k])!=int or not 0<=row[k]<=2**40 for k in AGENT_FIELDS):raise ValueError()
            entry={"queue":pair[0],"agent":pair[1],**{k:row[k] for k in AGENT_FIELDS}}
            for prefix in ("connected_wait","completed_talk"):
                samples=entry[prefix+"_samples"]
                entry[prefix+"_average"]=round(entry[prefix+"_seconds"]/samples,1) if samples else None
            threshold_metrics(row,entry)
            clean_agents.append(entry)
        return {"status":r["status"] if 0<=now-stamp<=60 else "stale","timestamp":stamp,"window_seconds":86400,
                "truncated":r["truncated"],"queues":clean,"agents":clean_agents,"agents_truncated":agents_truncated}
    except FileNotFoundError:return zero
    except (OSError,ValueError,TypeError,KeyError):return {**zero,"status":"unavailable"}
