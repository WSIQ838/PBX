"""Private completed-recording deletion worker, called by the retention loop."""
import hashlib
import json
from pathlib import Path
import re
import secrets
import time
from voice_mirror import read_file
from supervisor_worker import publish

ID=re.compile(r"(?:queue|[1-9][0-9]{2,3})-[1-9][0-9]{2,3}-[0-9]{1,20}\.[0-9]{1,20}")
REQUEST=re.compile(r"[a-f0-9]{32}")
SNAPSHOT=re.compile(r"revision-[A-Za-z0-9_-]{1,80}")
DIGEST=re.compile(r"[a-f0-9]{64}")
MAX_AUDIO=29_000_000


class RecordingControl:
    def __init__(self,root,mirror,generated,telemetry,snapshot,policy,now=time.time):
        self.root,self.mirror,self.generated,self.telemetry,self.snapshot=map(Path,(root,mirror,generated,telemetry,snapshot))
        self.revision=policy.get("revision");self.now=now
        self.enabled=(policy.get("allow_deletion") is True and type(self.revision)==int
                      and self.revision>=0 and SNAPSHOT.fullmatch(self.snapshot.name) is not None)
        self.boot=secrets.token_hex(16);self.receipts={}

    def active(self):
        return self.enabled and (self.generated/"current").resolve()==self.snapshot

    def request(self,path):
        doc=json.loads(read_file(path,4096))
        if (set(doc)!={"id","revision","snapshot","boot","created","identifier","sha256","bytes"}
            or doc["id"]!=path.stem or not REQUEST.fullmatch(doc["id"])
            or doc["snapshot"]!=self.snapshot.name or doc["boot"]!=self.boot
            or type(doc["revision"])!=int or doc["revision"]!=self.revision
            or type(doc["created"])!=int or not 0<=int(self.now())-doc["created"]<=60
            or not ID.fullmatch(doc["identifier"]) or not DIGEST.fullmatch(doc["sha256"])
            or type(doc["bytes"])!=int or not 0<doc["bytes"]<=MAX_AUDIO):
            raise ValueError("invalid deletion request")
        return doc

    def execute(self,doc,sync,days):
        if not self.active():return "stale"
        source=self.root/"finished"/(doc["identifier"]+".wav")
        copy=self.mirror/source.name
        try:
            if any(d.is_symlink() for d in (self.root,self.root/"finished",self.mirror)):
                return "unverified"
            for p in (source,copy):
                data=read_file(p,MAX_AUDIO)
                if len(data)!=doc["bytes"] or hashlib.sha256(data).hexdigest()!=doc["sha256"]:
                    return "changed"
            if not self.active() or not 0<=int(self.now())-doc["created"]<=60:return "stale"
            source.unlink()
            # Refresh the existing manifest and mirror using the same retention
            # logic. A failed or partial removal is never marked verified.
            results=sync(self.root,self.mirror,days)
            if source.exists() or source.is_symlink() or copy.exists() or copy.is_symlink() or any(r["id"]==doc["identifier"] for r in results):
                return "unverified"
            return "verified"
        except FileNotFoundError:return "changed" if source.exists() and copy.exists() else "unverified"
        except (OSError,ValueError,TypeError,KeyError):return "unverified"

    def tick(self,sync,days):
        if not self.active():return
        now=int(self.now());self.receipts={k:v for k,v in self.receipts.items() if 0<=now-v[0]<=300}
        directory=self.generated/"recording-delete-requests"
        if directory.is_dir() and not directory.is_symlink() and len(self.receipts)<100:
            for path in sorted(directory.glob("*.json"))[:100]:
                if not REQUEST.fullmatch(path.stem) or path.stem in self.receipts:continue
                try:doc=self.request(path)
                except (OSError,ValueError,TypeError,KeyError):continue
                self.receipts[path.stem]=(now,self.execute(doc,sync,days))
                break
        publish(self.telemetry/"recording-control.json",{"revision":self.revision,"snapshot":self.snapshot.name,
                "boot":self.boot,"at":int(self.now()),"receipts":{k:v[1] for k,v in self.receipts.items()}})
