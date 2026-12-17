"""Validate an aggregate report; never expose raw queue log or caller IDs."""
from pathlib import Path
import time,json,re

COUNT_FIELDS=("entered","connected","completed","abandoned","timed_out","empty_exit","key_exit","ring_no_answer",
              "connected_wait_seconds","connected_wait_samples","completed_talk_seconds","completed_talk_samples")
AGENT_FIELDS=("connected","completed","ring_no_answer","connected_wait_seconds","connected_wait_samples","completed_talk_seconds","completed_talk_samples")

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
            clean.append(entry)
        agents=r.get("agents",[]);agents_truncated=r.get("agents_truncated",False)
        if not isinstance(agents,list) or len(agents)>250 or type(agents_truncated)!=bool:raise ValueError()
        clean_agents=[];agent_seen=set()
        for row in agents:
            pair=(row["queue"],row["agent"])
            if any(not isinstance(n,str) or not re.fullmatch(r"[1-9][0-9]{2,3}",n) for n in pair) or pair in agent_seen:raise ValueError()
            agent_seen.add(pair)
            if any(type(row[k])!=int or not 0<=row[k]<=2**40 for k in AGENT_FIELDS):raise ValueError()
            row={"queue":pair[0],"agent":pair[1],**{k:row[k] for k in AGENT_FIELDS}}
            for prefix in ("connected_wait","completed_talk"):
                samples=row[prefix+"_samples"]
                row[prefix+"_average"]=round(row[prefix+"_seconds"]/samples,1) if samples else None
            clean_agents.append(row)
        return {"status":r["status"] if 0<=now-stamp<=60 else "stale","timestamp":stamp,"window_seconds":86400,
                "truncated":r["truncated"],"queues":clean,"agents":clean_agents,"agents_truncated":agents_truncated}
    except FileNotFoundError:return zero
    except (OSError,ValueError,TypeError,KeyError):return {**zero,"status":"unavailable"}
