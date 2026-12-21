"""Publish bounded queue and explicitly enabled agent aggregate statistics; no call IDs."""
import json
import os
import re
import tempfile
import time
from pathlib import Path

LIMIT=512*1024
WINDOW=86400
EVENTS={"ENTERQUEUE":"entered","CONNECT":"connected","COMPLETEAGENT":"completed","COMPLETECALLER":"completed",
        "ABANDON":"abandoned","EXITWITHTIMEOUT":"timed_out","EXITEMPTY":"empty_exit","EXITWITHKEY":"key_exit",
        "RINGNOANSWER":"ring_no_answer"}
COUNTS=sorted(set(EVENTS.values()))
AGENT_EVENTS={"CONNECT","COMPLETEAGENT","COMPLETECALLER","RINGNOANSWER"}
AGENT_MAX=250
THRESHOLD_FIELDS=("connected_threshold_samples","connected_within_30","connected_within_60")
ABANDON_FIELDS=("abandoned_wait_samples","abandoned_wait_seconds","abandoned_over_30","abandoned_over_60")
AGENT_FIELDS=("connected","completed","ring_no_answer","connected_wait_seconds","connected_wait_samples","completed_talk_seconds","completed_talk_samples",*THRESHOLD_FIELDS)

def record_threshold(row, seconds):
    # Old daily rows may lack the new counters. Only count samples acquired
    # after this feature was installed; never treat earlier unknowns as misses.
    row["connected_threshold_samples"]=row.get("connected_threshold_samples",0)+1
    row["connected_within_30"]=row.get("connected_within_30",0)+int(seconds<=30)
    row["connected_within_60"]=row.get("connected_within_60",0)+int(seconds<=60)

def record_abandon(row, params):
    # ABANDON(position|origposition|waittime); count only bounded samples.
    # Existing daily buckets can contain abandoned events from before this metric.
    try:seconds=int(params[2])
    except (IndexError,ValueError):return
    if not 0<=seconds<=WINDOW:return
    for field,value in zip(ABANDON_FIELDS,(1,seconds,int(seconds>30),int(seconds>60))):
        row[field]=row.get(field,0)+value


def summarize(path,now=None,allowed_agents=None):
    now=int(time.time()) if now is None else now
    result={"timestamp":now,"window_seconds":WINDOW,"status":"no_data","truncated":False,"queues":[],"agents":[],"agents_truncated":False}
    try:
        with Path(path).open("rb") as f:
            size=f.seek(0,2);start=max(0,size-LIMIT)
            f.seek(start)
            if start:f.readline()
            data=f.read(LIMIT)
    except FileNotFoundError:return result
    except OSError:
        result["status"]="unavailable";return result
    result["status"]="ok";result["truncated"]=bool(start)
    rows={};agents={}
    allowed_agents=allowed_agents or {}
    for line in data.splitlines()[:-1] if data and not data.endswith(b"\n") else data.splitlines():
        fields=line.decode("utf-8",errors="replace").split("|")
        if len(fields)<5:continue
        stamp,_,queue,agent,event,*params=fields
        try:stamp=int(stamp)
        except ValueError:continue
        if not now-WINDOW<=stamp<=now or not re.fullmatch(r"q-[1-9][0-9]{2,3}",queue) or event not in EVENTS:continue
        if queue not in rows and len(rows)>=100:
            result["truncated"]=True;continue
        row=rows.setdefault(queue,{"queue":queue[2:],**dict.fromkeys(COUNTS,0),"connected_wait_seconds":0,"connected_wait_samples":0,"completed_talk_seconds":0,"completed_talk_samples":0,**dict.fromkeys((*THRESHOLD_FIELDS,*ABANDON_FIELDS),0)})
        row[EVENTS[event]]+=1
        if event=="ABANDON":record_abandon(row,params)
        agent_row=None
        match=re.fullmatch(r"PJSIP/([1-9][0-9]{2,3})",agent)
        if event in AGENT_EVENTS and match and match[1] in allowed_agents.get(queue[2:],[]):
            key=(queue[2:],match[1])
            if key not in agents and len(agents)>=AGENT_MAX:
                result["agents_truncated"]=True
            else:
                agent_row=agents.setdefault(key,{"queue":key[0],"agent":key[1],**dict.fromkeys(AGENT_FIELDS,0)})
                agent_row[EVENTS[event]]+=1
        if event in ("CONNECT","COMPLETEAGENT","COMPLETECALLER"):
            try:
                seconds=int(params[0 if event=="CONNECT" else 1])
                if not 0<=seconds<=WINDOW:continue
            except (IndexError,ValueError):continue
            prefix="connected_wait" if event=="CONNECT" else "completed_talk"
            row[prefix+"_seconds"]+=seconds;row[prefix+"_samples"]+=1
            if event=="CONNECT":record_threshold(row,seconds)
            if agent_row is not None:
                agent_row[prefix+"_seconds"]+=seconds;agent_row[prefix+"_samples"]+=1
                if event=="CONNECT":record_threshold(agent_row,seconds)
    result["queues"]=[rows[k] for k in sorted(rows)]
    result["agents"]=[agents[k] for k in sorted(agents)]
    return result

def read_policy(path):
    try:
        with path.open("rb") as f:raw=f.read(65537)
        if len(raw)>65536:raise ValueError()
        policy=json.loads(raw)
        if not isinstance(policy,dict) or len(policy)>50:raise ValueError()
        for number,members in policy.items():
            if not re.fullmatch(r"[1-9][0-9]{2,3}",number) or not isinstance(members,list) or len(members)>30 or any(not isinstance(n,str) or not re.fullmatch(r"[1-9][0-9]{2,3}",n) for n in members):raise ValueError()
        return policy
    except (OSError,ValueError,TypeError):return {}

def publish(source,destination,policy=None):
    data=json.dumps(summarize(source,allowed_agents=policy),separators=(",",":"))
    fd,path=tempfile.mkstemp(prefix=".queue-summary-",dir=destination.parent)
    try:
        with os.fdopen(fd,"w") as f:f.write(data)
        os.chmod(path,0o644);os.replace(path,destination)
    finally:Path(path).unlink(missing_ok=True)

if __name__=="__main__":
    publish(Path("/var/log/asterisk/queue_log"),Path("/telemetry/queues.json"),read_policy(Path("/run/asterisk/pbx-active/queue-agent-policy.json")))
