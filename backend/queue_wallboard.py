"""Validate current revision-bound, aggregate-only queue wallboard data."""
import json, os, re, time
from pathlib import Path

CATEGORIES={"idle","busy","paused","unavailable","unknown","logged_out"}
SNAPSHOT=re.compile(r"revision-[A-Za-z0-9_-]{1,80}")

def report(store,path,now=None):
    rev,cfg=store.read()
    active={e.number for e in cfg.extensions if not e.do_not_disturb}
    selected={q.number:(q.name,len(active.intersection(q.members))) for q in cfg.queues if q.live_wallboard}
    result={"status":"unavailable" if selected else "disabled","timestamp":None,"revision":rev,"queues":[]}
    if not selected:return result
    try:
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        with os.fdopen(fd,"rb") as f:raw=f.read(65537)
        if len(raw)>65536:raise ValueError()
        p=json.loads(raw);current=(store.generated/"current").resolve()
        if (set(p)!={"timestamp","revision","snapshot","status","queues"} or p["status"]!="ready"
            or type(p["timestamp"])!=int or not 0<=(time.time() if now is None else now)-p["timestamp"]<=15
            or type(p["revision"])!=int or p["revision"]!=rev or store.generated_revision()!=rev
            or not SNAPSHOT.fullmatch(p["snapshot"]) or p["snapshot"]!=current.name
            or type(p["queues"])!=dict or set(p["queues"])!=set(selected)):
            raise ValueError()
        rows=[]
        for q in sorted(selected):
            row=p["queues"][q];name,total=selected[q]
            if (type(row)!=dict or set(row)!={"waiting","longest_wait_seconds","agents"}
                or type(row["waiting"])!=int or not 0<=row["waiting"]<=100
                or type(row["longest_wait_seconds"])!=int or not 0<=row["longest_wait_seconds"]<=599999
                or (row["waiting"]==0 and row["longest_wait_seconds"]!=0)
                or type(row["agents"])!=dict or set(row["agents"])!=CATEGORIES
                or any(type(n)!=int or not 0<=n<=30 for n in row["agents"].values())
                or sum(row["agents"].values())!=total):
                raise ValueError()
            rows.append({"queue":q,"name":name,"waiting":row["waiting"],"longest_wait_seconds":row["longest_wait_seconds"],"agents":row["agents"]})
        if (store.generated/"current").resolve()!=current or store.read()[0]!=rev:raise ValueError()
        return {**result,"status":"ready","timestamp":p["timestamp"],"queues":rows}
    except (OSError,ValueError,KeyError,TypeError):return result
