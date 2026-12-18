"""Bounded authenticated recording mirror reader (no engine/spool writes)."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import time

ID=re.compile(r"(queue|[1-9][0-9]{2,3})-([1-9][0-9]{2,3})-[0-9]{1,20}\.[0-9]{1,20}")
MAX_AUDIO=29_000_000
MAX_MANIFEST=131072
MAX_TOTAL=256*1024*1024

def bounded(path,limit):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):raise ValueError("not a regular file")
        data=f.read(limit+1)
        if len(data)>limit:raise ValueError("file too large")
        return data

def recordings(root:Path,now=None):
    now=time.time() if now is None else now
    try:
        if root.is_symlink():raise ValueError("invalid recording mirror")
        data=json.loads(bounded(root/"manifest.json",MAX_MANIFEST))
        updated=data["updated"]
        if type(updated) is not int or not 0<=now-updated<=90:return {"status":"stale","recordings":[]}
        days=data["retention_days"]
        if type(days) is not int or not 1<=days<=30:raise ValueError()
        entries=data["recordings"]
        if not isinstance(entries,list) or len(entries)>100:raise ValueError()
        result=[];seen=set();total=0
        for row in entries:
            match=ID.fullmatch(row["id"])
            if not match or row["id"] in seen or (row["source"],row["destination"])!=(match[1],match[2]):raise ValueError()
            if type(row["bytes"]) is not int or not 0<row["bytes"]<=MAX_AUDIO:raise ValueError()
            if not re.fullmatch(r"[a-f0-9]{64}",row["sha256"]):raise ValueError()
            if type(row["completed"]) is not int or not 0<=row["completed"]<=now:raise ValueError()
            if type(row["duration"]) not in (int,float) or not 0<row["duration"]<=1800:raise ValueError()
            seen.add(row["id"]);total+=row["bytes"]
            if now-row["completed"]<=days*86400:
                result.append({k:row[k] for k in ("id","source","destination","completed","duration","sha256","bytes")})
        if total>MAX_TOTAL:raise ValueError()
        return {"status":"recent","retention_days":days,"recordings":result}
    except FileNotFoundError:return {"status":"waiting","recordings":[]}
    except (OSError,ValueError,TypeError,KeyError):return {"status":"unavailable","recordings":[]}

def audio(root,identifier):
    if not ID.fullmatch(identifier):raise FileNotFoundError()
    result=recordings(root)
    row=next((r for r in result["recordings"] if r["id"]==identifier),None)
    if not row:raise FileNotFoundError()
    data=bounded(root/(identifier+".wav"),MAX_AUDIO)
    if len(data)!=row["bytes"] or hashlib.sha256(data).hexdigest()!=row["sha256"]:raise ValueError("recording integrity check failed")
    return data
