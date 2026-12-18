#!/usr/bin/python3
"""Internal opt-in recording finalizer and bounded, read-only admin mirror."""
from __future__ import annotations
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import sys
import time
import wave
from voice_mirror import atomic_write, read_file
from recording_delete_worker import RecordingControl

ROOT=Path("/var/spool/asterisk/pbx-recordings")
MIRROR=Path("/voice/recordings")
SNAPSHOT=Path("/run/asterisk/pbx-active")
RUNTIME=Path("/run/asterisk/recording-policy.json")
ID=re.compile(r"(queue|[1-9][0-9]{2,3})-([1-9][0-9]{2,3})-([0-9]{1,20})\.([0-9]{1,20})")
NOTICE=re.compile(r"custom-[a-f0-9]{64}")
MAX_AUDIO=29_000_000
MAX_RECORDINGS=100
MAX_TOTAL=256*1024*1024
MAX_MANIFEST=131072
MAX_NOTICE=1_000_000


def directory(path,mode):
    if path.is_symlink():raise ValueError("unsafe recording directory")
    path.mkdir(exist_ok=True,parents=True,mode=mode)
    path.chmod(mode)


def parse_policy(raw):
    obj=json.loads(raw)
    if not isinstance(obj,dict) or type(obj.get("retention_days")) is not int or not 1<=obj["retention_days"]<=30 or type(obj.get("enabled")) is not bool:
        raise ValueError("invalid recording policy")
    notice=obj.get("notice")
    if not isinstance(notice,str) or (obj["enabled"] and not NOTICE.fullmatch(notice)):
        raise ValueError("invalid recording notice")
    queue_notices=obj.get("queue_notices",[])
    if not isinstance(queue_notices,list) or len(queue_notices) not in (0,2) or any(not isinstance(n,str) or not NOTICE.fullmatch(n) for n in queue_notices) or len(set(queue_notices))!=len(queue_notices):
        raise ValueError("invalid queue recording notices")
    return obj


def prepare(root=ROOT,snapshot=SNAPSHOT,runtime=RUNTIME):
    for path in (root,root/"in-progress",root/"finished",root/"notice"):
        directory(path,0o700)
    try: policy=parse_policy(read_file(snapshot/"recording-policy.json",8192))
    except FileNotFoundError: policy={"retention_days":7,"enabled":False,"notice":""}
    for path in (root/"notice").glob("custom-*.wav"):
        if NOTICE.fullmatch(path.stem):path.unlink(missing_ok=True)
    names=set(policy.get("queue_notices",[]))
    if policy["enabled"]:names.add(policy["notice"])
    for name in sorted(names):
        wav=read_file(snapshot/"prompts"/(name+".wav"),MAX_NOTICE)
        if hashlib.sha256(wav).hexdigest()!=name[7:]:
            raise ValueError("recording notice integrity failed")
        wav_duration(wav,60)
        destination=root/"notice"/(name+".wav")
        atomic_write(destination,wav)
        destination.chmod(0o600)
    atomic_write(runtime,json.dumps(policy).encode())
    runtime.chmod(0o600)


def wav_duration(data,max_seconds=1800):
    with wave.open(io.BytesIO(data),"rb") as f:
        if (f.getnchannels(),f.getsampwidth(),f.getframerate(),f.getcomptype())!=(1,2,8000,"NONE"):
            raise ValueError("unsupported recording audio")
        frames=f.getnframes()
        if not 1<=frames<=8000*max_seconds or len(f.readframes(frames))!=frames*2:
            raise ValueError("invalid recording length")
    return frames/8000


def finalize(root,identifier,now=None):
    if not ID.fullmatch(identifier):raise ValueError("invalid recording identifier")
    source=root/"in-progress"/(identifier+".wav")
    dest=root/"finished"/source.name
    try:
        data=read_file(source,MAX_AUDIO)
        wav_duration(data)
    except (OSError,ValueError,EOFError,wave.Error):
        # No bridge/no media or malformed partial recording; never publish.
        source.unlink(missing_ok=True)
        return False
    source.chmod(0o600)
    instant=time.time() if now is None else now
    os.utime(source,(instant,instant),follow_symlinks=False)
    # An exclusive hard link followed immediately by unlink avoids overwriting an earlier recording.
    # A crash between the two leaves an extra private partial link; retention cleans it later.
    os.link(source,dest,follow_symlinks=False)
    source.unlink()
    return True


def cached_entries(mirror):
    try:
        result=json.loads(read_file(mirror/"manifest.json",MAX_MANIFEST))["recordings"]
        return {r["id"]:r for r in result if ID.fullmatch(r["id"])}
    except (OSError,ValueError,KeyError,TypeError):return {}


def sync(root,mirror,days,now=None,total_limit=MAX_TOTAL,count_limit=MAX_RECORDINGS):
    now=time.time() if now is None else now
    directory(mirror,0o755)
    if not 1<=days<=30:raise ValueError("invalid retention")
    candidates=[]
    for p in (root/"finished").glob("*.wav"):
        match=ID.fullmatch(p.stem)
        if not match or p.is_symlink():continue
        try:
            st=p.stat()
            if not stat.S_ISREG(st.st_mode):continue
            if st.st_size>MAX_AUDIO or not 0<=now-st.st_mtime<=days*86400:
                p.unlink()
                continue
            candidates.append((st.st_mtime,p,st.st_size))
        except OSError:continue
    results=[]
    size=0
    old=cached_entries(mirror)
    for completed,p,length in sorted(candidates,reverse=True):
        if len(results)>=count_limit or size+length>total_limit:
            try:p.unlink()
            except OSError:pass
            continue
        try:
            match=ID.fullmatch(p.stem)
            copied=mirror/p.name
            cached=old.get(p.stem,{})
            if (cached.get("bytes")==length and cached.get("completed")==int(completed)
                    and copied.is_file() and not copied.is_symlink() and copied.stat().st_size==length
                    and re.fullmatch(r"[a-f0-9]{64}",str(cached.get("sha256","")))
                    and isinstance(cached.get("duration"),(int,float)) and 0<cached["duration"]<=1800):
                digest=cached["sha256"];duration=cached["duration"]
            else:
                data=read_file(p,MAX_AUDIO)
                duration=wav_duration(data)
                digest=hashlib.sha256(data).hexdigest()
                atomic_write(copied,data)
            results.append({"id":p.stem,"source":match[1],"destination":match[2],
                            "completed":int(completed),"duration":duration,"sha256":digest,"bytes":length})
            size+=length
        except (OSError,ValueError,EOFError,wave.Error):continue
    atomic_write(mirror/"manifest.json",json.dumps({"updated":int(now),"retention_days":days,"recordings":results}).encode())
    keep={r["id"] for r in results}
    for p in mirror.glob("*.wav"):
        if ID.fullmatch(p.stem) and p.stem not in keep:
            try:p.unlink()
            except OSError:pass
    # Partial files are never accessible from the admin; stale partials cannot be active
    # under the 30-minute recording dial limit. Remove only files after a 24-hour grace.
    for p in (root/"in-progress").glob("*.wav"):
        if ID.fullmatch(p.stem) and not p.is_symlink():
            try:
                if now-p.stat().st_mtime>86400:p.unlink()
            except OSError:pass
    return results


def main():
    try:
        if sys.argv[1:]==["prepare"]:
            prepare()
        elif len(sys.argv)==3 and sys.argv[1]=="finalize":
            finalize(ROOT,sys.argv[2])
        elif len(sys.argv) in (2,3) and sys.argv[1]=="worker":
            policy=parse_policy(read_file(RUNTIME,8192))
            control=RecordingControl(ROOT,MIRROR,"/var/lib/pbx-config","/telemetry",sys.argv[2] if len(sys.argv)==3 else "",policy)
            while True:
                try:
                    sync(ROOT,MIRROR,policy["retention_days"])
                    control.tick(sync,policy["retention_days"])
                except (OSError,ValueError,TypeError,KeyError):pass
                time.sleep(20)
        else:return 2
        return 0
    except Exception:
        print("PBX recording operation unavailable; verify recording policy and storage.",file=sys.stderr)
        return 1

if __name__=="__main__":raise SystemExit(main())
