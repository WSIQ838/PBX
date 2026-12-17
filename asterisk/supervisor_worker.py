"""Constrained local queue operations. No network listener, arbitrary commands, or call interception."""
from pathlib import Path
import json
import os
import re
import secrets
import subprocess
import tempfile
import time
import sys

NUMBER=re.compile(r"[1-9][0-9]{2,3}")
ID=re.compile(r"[a-f0-9]{32}")
SNAPSHOT=re.compile(r"revision-[a-zA-Z0-9_\-]+")
ACTIONS={"pause","resume","login","logout"}
MAX_QUEUES=100
MAX_REQUESTS=128

def read_json(p,limit=65536):
    fd=os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as f:data=f.read(limit+1)
    if len(data)>limit:raise ValueError("oversized json")
    return json.loads(data)

def publish(path,data):
    fd,tmp=tempfile.mkstemp(prefix=".supervisor-",dir=path.parent)
    try:
        with os.fdopen(fd,"w") as f:json.dump(data,f,separators=(",",":"))
        os.chmod(tmp,0o644)
        os.replace(tmp,path)
    finally:Path(tmp).unlink(missing_ok=True)

def cli(command):
    result=subprocess.run(["asterisk","-rx",command],capture_output=True,text=True,timeout=5,check=True)
    if len(result.stdout)>131072:raise ValueError("oversized queue status")
    return result.stdout

def policy(path):
    p=read_json(path)
    if type(p["revision"])!=int or p["revision"]<0 or type(p["queues"])!=dict or len(p["queues"])>MAX_QUEUES:raise ValueError("bad policy")
    for q,entry in p["queues"].items():
        if not NUMBER.fullmatch(q) or type(entry["dynamic"])!=bool or type(entry["members"])!=dict or len(entry["members"])>30:raise ValueError("bad queue")
        if any(not NUMBER.fullmatch(n) or type(v)!=int or not 0<=v<=20 for n,v in entry["members"].items()):raise ValueError("bad agent")
    return p

def parse_status(text,allowed):
    """Parse only explicit queue headers and PJSIP member lines before Callers."""
    states={};current=None;members=False
    for line in text.splitlines():
        match=re.match(r"^q-([1-9][0-9]{2,3})\s+has\s+\d+\s+calls?\b",line)
        if match:
            current=match.group(1) if match.group(1) in allowed else None
            if current:states[current]={}
            members=False;continue
        if current is None:continue
        if line.strip() in ("Members:","No Members"):
            members=line.strip()=="Members:";continue
        if line.strip().startswith(("Callers:","No Callers")):members=False;continue
        member=re.match(r"^\s*PJSIP/([1-9][0-9]{2,3})(?=\s|\()",line) if members else None
        if member and member.group(1) in allowed[current]["members"]:
            states[current][member.group(1)]={"paused":bool(re.search(r"\(paused\b[^)]*\)",line,re.I))}
    return states

class Supervisor:
    def __init__(self,generated,telemetry,run=cli,now=time.time,startup_snapshot=None):
        self.generated=Path(generated);self.telemetry=Path(telemetry)
        self.run,self.now=run,now
        self.snapshot=Path(startup_snapshot) if startup_snapshot else (self.generated/"current").resolve()
        self.policy=policy(self.snapshot/"supervisor-policy.json")
        if not SNAPSHOT.fullmatch(self.snapshot.name):raise ValueError("invalid snapshot")
        self.boot=secrets.token_hex(16);self.receipts={}
    def valid_snapshot(self):
        return (self.generated/"current").resolve()==self.snapshot
    def read_request(self,path,now):
        p=read_json(path,4096)
        if set(p)!={"id","boot","snapshot","revision","action","queue","extension","created"}:raise ValueError()
        if (p["id"]!=path.stem or not ID.fullmatch(p["id"]) or p["boot"]!=self.boot or p["snapshot"]!=self.snapshot.name
            or p["revision"]!=self.policy["revision"] or type(p["created"])!=int or not 0<=now-p["created"]<=30
            or p["action"] not in ACTIONS or not NUMBER.fullmatch(p["queue"]) or not NUMBER.fullmatch(p["extension"])):raise ValueError()
        q=self.policy["queues"].get(p["queue"],{})
        if p["extension"] not in q.get("members",{}) or (p["action"] in ("login","logout") and not q.get("dynamic")):raise ValueError()
        return p
    def desired(self,action,n,states):
        present=n in states
        return (present if action=="login" else not present if action=="logout" else
                present and (states[n]["paused"]==(action=="pause")))
    def execute(self,p,states):
        q,n,action=p["queue"],p["extension"],p["action"]
        if q not in states:return "unverified"
        members=states[q]
        if self.desired(action,n,members):return "verified"
        if action in ("pause","resume") and n not in members:return "not-member"
        name="q-"+q; interface="PJSIP/"+n
        # Only the four fixed commands can be constructed from validated numeric identifiers.
        cmd={"pause":f"queue pause member {interface} queue {name}",
             "resume":f"queue unpause member {interface} queue {name}",
             "login":f"queue add member {interface} to {name} penalty {self.policy['queues'][q]['members'][n]}",
             "logout":f"queue remove member {interface} from {name}"}[action]
        if not self.valid_snapshot():return "stale"
        try:
            self.run(cmd)
            verification=parse_status(self.run("queue show "+name),self.policy["queues"])
            return "verified" if q in verification and self.desired(action,n,verification[q]) else "unverified"
        except (OSError,ValueError,subprocess.SubprocessError):return "unverified"
    def tick(self):
        now=int(self.now());enabled=self.valid_snapshot()
        self.receipts={k:v for k,v in self.receipts.items() if now-v["at"]<=180}
        states={};status="stale" if not enabled else "waiting"
        if enabled:
            try:
                output=self.run("queue show")
                states=parse_status(output,self.policy["queues"])
                # CLI may return empty/error text even with code zero. Only verified queue headers authorize changes.
                status="ready" if set(states)==set(self.policy["queues"]) and states else "waiting"
            except (OSError,ValueError,subprocess.SubprocessError):pass
        if status=="ready":
            request_dir=self.generated/"supervisor-requests"
            paths=sorted(request_dir.glob("*.json"))[:MAX_REQUESTS] if request_dir.is_dir() and not request_dir.is_symlink() else []
            # One operation per tick, refresh current state for each operation.
            for path in paths:
                if not ID.fullmatch(path.stem) or path.stem in self.receipts:continue
                try:p=self.read_request(path,now)
                except (OSError,TypeError,ValueError,KeyError):continue
                self.receipts[path.stem]={"at":now,"status":"processing"}
                result=self.execute(p,states)
                self.receipts[path.stem]={"at":int(self.now()),"status":result}
                break
            try:states=parse_status(self.run("queue show"),self.policy["queues"])
            except (OSError,ValueError,subprocess.SubprocessError):states={};status="waiting"
        publish(self.telemetry/"supervisor.json",{"timestamp":int(self.now()),"boot":self.boot,"snapshot":self.snapshot.name,
              "revision":self.policy["revision"],"status":status,"queues":states,"receipts":self.receipts})

def main():
    try:worker=Supervisor("/var/lib/pbx-config","/telemetry",startup_snapshot=sys.argv[1] if len(sys.argv)>1 else None)
    except (OSError,TypeError,ValueError,KeyError):return
    if not worker.policy["queues"]:return
    while True:
        try:worker.tick()
        except (OSError,TypeError,ValueError,KeyError):pass
        time.sleep(3)
if __name__=="__main__":main()
