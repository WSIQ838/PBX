"""Bounded read-only voicemail preview mirror (runs as Asterisk, not the admin API)."""
from __future__ import annotations
import configparser
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import time
import wave

MAX_MESSAGES=10
MAX_AUDIO=3_000_000
MAX_MANIFEST=65536
MAX_MAILBOXES=100
EXT=re.compile(r"[1-9][0-9]{2,3}")
ID=re.compile(r"[a-f0-9]{64}")
MESSAGE_ID=re.compile(r"[0-9]{1,20}-[a-fA-F0-9]{8}")


def read_file(path,limit):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("not a regular file")
        data=stream.read(limit+1)
        if len(data)>limit:raise ValueError("file too large")
        return data


def atomic_write(path,data):
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as stream:
        tmp=Path(stream.name);stream.write(data)
    try:
        tmp.chmod(0o644)
        os.replace(tmp,path)
    finally:
        tmp.unlink(missing_ok=True)


def policy(path):
    try:
        data=json.loads(read_file(path,8192))
        members=data["mailboxes"]
        if not isinstance(members,list) or len(members)>MAX_MAILBOXES:
            return set()
        if any(not isinstance(x,str) or not EXT.fullmatch(x) for x in members):
            return set()
        return set(members)
    except (OSError,ValueError,KeyError,TypeError):
        return set()


def old_entries(folder):
    try:
        return {x["source"]:x for x in json.loads(read_file(folder/"manifest.json",MAX_MANIFEST))["messages"]}
    except (OSError,ValueError,KeyError,TypeError):
        return {}


def message(source,folder,old):
    txt, wav, box = source
    key=box+"/"+txt.name
    meta_stat, wav_stat=txt.stat(),wav.stat()
    fingerprint=[meta_stat.st_mtime_ns, meta_stat.st_size, wav_stat.st_mtime_ns,wav_stat.st_size]
    cached=old.get(key,{})
    if (cached.get("fingerprint")==fingerprint and type(cached.get("manageable"))==bool and ID.fullmatch(str(cached.get("id","")))
        and (folder/(cached["id"]+".wav")).is_file()):
        return cached
    raw=read_file(txt,16384)
    parser=configparser.ConfigParser(interpolation=None,strict=False)
    parser.read_string(raw.decode("utf-8",errors="replace"))
    values=parser["message"]
    try: received=int(values.get("origtime",""))
    except ValueError: received=int(meta_stat.st_mtime)
    if not 0<=received<=int(time.time())+86400:received=int(meta_stat.st_mtime)
    audio=read_file(wav,MAX_AUDIO)
    with wave.open(io.BytesIO(audio),"rb") as f:
        if (f.getnchannels(),f.getsampwidth(),f.getframerate(),f.getcomptype())!=(1,2,8000,"NONE"):
            raise ValueError("unsupported voicemail WAV")
        frames=f.getnframes()
        if not 1<=frames<=1_440_000 or len(f.readframes(frames))!=frames*2:
            raise ValueError("invalid voicemail length")
    digest=hashlib.sha256(audio).hexdigest()
    identifier=hashlib.sha256(audio+b"\0"+raw+b"\0"+key.encode()).hexdigest()
    caller="".join(c for c in values.get("callerid","Unknown") if c.isprintable())[:100]
    atomic_write(folder/(identifier+".wav"),audio)
    return {"id":identifier,"audio_sha256":digest,"bytes":len(audio),"received":received,
            "duration":round(frames/8000,1),"caller":caller or "Unknown","folder":box,
            "source":key,"fingerprint":fingerprint,"manageable":bool(MESSAGE_ID.fullmatch(values.get("msg_id","")))}


def sync_mailbox(source,target,number,enabled):
    folder=target/number
    if folder.is_symlink():return
    folder.mkdir(exist_ok=True,mode=0o755)
    folder.chmod(0o755)
    candidates=[]
    previous=old_entries(folder)
    if enabled:
        for box in ("INBOX","Old"):
            directory=source/number/box
            if not directory.is_dir() or directory.is_symlink():continue
            for txt in directory.glob("msg[0-9][0-9][0-9][0-9].txt"):
                try:
                    wav=txt.with_suffix(".wav")
                    if txt.is_symlink() or wav.is_symlink() or not wav.is_file():continue
                    candidates.append((txt.stat().st_mtime_ns,txt,wav,box))
                except OSError:continue
    results=[]
    for _,txt,wav,box in sorted(candidates,reverse=True)[:50]:
        if len(results)>=MAX_MESSAGES:break
        try: results.append(message((txt,wav,box),folder,previous))
        except (OSError,ValueError,KeyError,TypeError,wave.Error,EOFError,configparser.Error):continue
    results.sort(key=lambda x:x["received"],reverse=True)
    atomic_write(folder/"manifest.json",json.dumps({"updated":int(time.time()),"messages":results}).encode())
    keep={x["id"] for x in results}
    for p in folder.glob("*.wav"):
        if ID.fullmatch(p.stem) and p.stem not in keep:
            try:p.unlink()
            except OSError:pass


def sync(source,target,policy_file):
    members=policy(policy_file)
    target.mkdir(parents=True,exist_ok=True)
    existing={p.name for p in target.iterdir() if EXT.fullmatch(p.name) and p.is_dir() and not p.is_symlink()}
    for number in sorted(members|existing):
        try:sync_mailbox(source,target,number,number in members)
        except (OSError,ValueError):continue


if __name__=="__main__":
    while True:
        try:sync(Path("/var/spool/asterisk/voicemail/pbx"),Path("/voice"),Path("/var/lib/pbx-config/current/voicemail-web.json"))
        except (OSError,ValueError):pass
        time.sleep(20)
