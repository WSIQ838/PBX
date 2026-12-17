"""Publish bounded, aggregate-only queue event statistics from Asterisk's current log."""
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

def summarize(path,now=None):
    now=int(time.time()) if now is None else now
    result={"timestamp":now,"window_seconds":WINDOW,"status":"no_data","truncated":False,"queues":[]}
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
    rows={}
    for line in data.splitlines()[:-1] if data and not data.endswith(b"\n") else data.splitlines():
        fields=line.decode("utf-8",errors="replace").split("|")
        if len(fields)<5:continue
        stamp,_,queue,_,event,*params=fields
        try:stamp=int(stamp)
        except ValueError:continue
        if not now-WINDOW<=stamp<=now or not re.fullmatch(r"q-[1-9][0-9]{2,3}",queue) or event not in EVENTS:continue
        if queue not in rows and len(rows)>=100:
            result["truncated"]=True;continue
        row=rows.setdefault(queue,{"queue":queue[2:],**dict.fromkeys(COUNTS,0),"connected_wait_seconds":0,"connected_wait_samples":0,"completed_talk_seconds":0,"completed_talk_samples":0})
        row[EVENTS[event]]+=1
        if event in ("CONNECT","COMPLETEAGENT","COMPLETECALLER"):
            try:
                seconds=int(params[0 if event=="CONNECT" else 1])
                if not 0<=seconds<=WINDOW:continue
            except (IndexError,ValueError):continue
            prefix="connected_wait" if event=="CONNECT" else "completed_talk"
            row[prefix+"_seconds"]+=seconds;row[prefix+"_samples"]+=1
    result["queues"]=[rows[k] for k in sorted(rows)]
    return result

def publish(source,destination):
    data=json.dumps(summarize(source),separators=(",",":"))
    fd,path=tempfile.mkstemp(prefix=".queue-summary-",dir=destination.parent)
    try:
        with os.fdopen(fd,"w") as f:f.write(data)
        os.chmod(path,0o644);os.replace(path,destination)
    finally:Path(path).unlink(missing_ok=True)

if __name__=="__main__":
    publish(Path("/var/log/asterisk/queue_log"),Path("/telemetry/queues.json"))
