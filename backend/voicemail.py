"""Scoped reader for bounded, fresh copies only; never writes to the Asterisk spool."""
import hashlib
import json
from pathlib import Path
import re
import time

MAX_AUDIO=3_000_000
MAX_MANIFEST=65536
FRESH_SECONDS=90


def mailbox(root:Path,extension:str,now=None):
    if not re.fullmatch(r"[1-9][0-9]{2,3}",extension):return {"status":"unavailable","messages":[]}
    try:
        with (root/extension/"manifest.json").open("rb") as f:
            raw=f.read(MAX_MANIFEST+1)
        if len(raw)>MAX_MANIFEST:raise ValueError()
        data=json.loads(raw)
        now=time.time() if now is None else now
        age=now-data["updated"]
        if not 0<=age<=FRESH_SECONDS:return {"status":"stale","messages":[]}
        entries=data["messages"]
        if not isinstance(entries,list) or len(entries)>10:raise ValueError()
        result=[]
        for msg in entries:
            if not all(re.fullmatch(r"[a-f0-9]{64}",msg[k]) for k in ("id","audio_sha256")):raise ValueError()
            if not (0<msg["bytes"]<=MAX_AUDIO and 0<msg["duration"]<=180 and msg["folder"] in ("INBOX","Old")):raise ValueError()
            if not isinstance(msg["caller"],str) or len(msg["caller"])>100:raise ValueError()
            if not isinstance(msg["received"],int) or not 0<=msg["received"]<=now+86400:raise ValueError()
            result.append({**{k:msg[k] for k in ("id","received","caller","duration","folder","audio_sha256","bytes")},"manageable":msg.get("manageable") is True})
        return {"status":"recent","messages":result}
    except FileNotFoundError:
        return {"status":"waiting","messages":[]}
    except (OSError,ValueError,TypeError,KeyError):
        return {"status":"unavailable","messages":[]}


def audio(root,extension,identifier):
    if not re.fullmatch(r"[a-f0-9]{64}",identifier):raise FileNotFoundError()
    state=mailbox(root,extension)
    msg=next((m for m in state["messages"] if m["id"]==identifier),None)
    if msg is None:raise FileNotFoundError()
    with (root/extension/(identifier+".wav")).open("rb") as f:
        data=f.read(MAX_AUDIO+1)
    if len(data)!=msg["bytes"] or hashlib.sha256(data).hexdigest()!=msg["audio_sha256"]:
        raise ValueError("Voicemail copy failed integrity check")
    return data
