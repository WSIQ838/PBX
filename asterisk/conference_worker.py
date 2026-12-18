"""Room-level controls using only fixed Asterisk local CLI calls; no network management listener."""
import json
import re
import secrets
import subprocess
import sys
import time
from pathlib import Path
from supervisor_worker import read_json, publish

ROOM=re.compile(r"[1-9][0-9]{2,3}")
ID=re.compile(r"[a-f0-9]{32}")
SNAPSHOT=re.compile(r"revision-[A-Za-z0-9_-]{1,80}")
HEADER=re.compile(r"Conference Bridge Name\s+Users\s+Marked\s+Locked\?")
NEW_HEADER=re.compile(r"Conference Bridge Name\s+Users\s+Marked\s+Locked\s+Muted")
ROW=re.compile(r"(\S+)\s+(\d{1,6})\s+(\d{1,6})\s+(locked|unlocked)",re.I)
NEW_ROW=re.compile(r"(\S+)\s+(\d{1,6})\s+(\d{1,6})\s+(yes|no)\s+(?:yes|no)",re.I)

def cli(command):
    result=subprocess.run(["asterisk","-rx",command],capture_output=True,text=True,timeout=5,check=True)
    if len(result.stdout)>65536:raise ValueError("oversized conference status")
    return result.stdout

def parse_status(text,allowed):
    lines=[x.strip() for x in text.splitlines() if x.strip()]
    if len(lines)<2:raise ValueError("conference status unavailable")
    modern=NEW_HEADER.fullmatch(lines[0]) is not None
    if not (modern or HEADER.fullmatch(lines[0])) or not re.fullmatch(r"=+(?:\s+=+){4}" if modern else r"=+(?:\s+=+){3}",lines[1]):
        raise ValueError("conference status unavailable")
    rooms={}
    for line in lines[2:]:
        m=(NEW_ROW if modern else ROW).fullmatch(line)
        if not m:raise ValueError("unexpected conference status")
        n,count,marked,locked=m.groups()
        count,marked=int(count),int(marked)
        if n not in allowed:continue
        if n in rooms or not 1<=count<=50 or not 0<=marked<=count:raise ValueError("invalid room status")
        rooms[n]={"participants":count,"locked":locked.lower() in ("locked","yes")}
    return rooms

class ConferenceWorker:
    def __init__(self,generated,telemetry,snapshot,private_policy,run=cli,now=time.time):
        self.generated,self.telemetry,self.snapshot=map(Path,(generated,telemetry,snapshot))
        self.run,self.now=run,now
        p=read_json(Path(private_policy),8192)
        if (set(p)!={"revision","rooms"} or type(p["revision"])!=int or p["revision"]<0
            or type(p["rooms"])!=list or len(p["rooms"])>50 or any(not ROOM.fullmatch(n) for n in p["rooms"])
            or len(set(p["rooms"]))!=len(p["rooms"]) or not SNAPSHOT.fullmatch(self.snapshot.name)):raise ValueError("bad conference policy")
        self.revision=p["revision"];self.rooms=set(p["rooms"])
        self.boot=secrets.token_hex(16);self.receipts={}
    def valid_snapshot(self):
        return (self.generated/"current").resolve()==self.snapshot
    def status(self):
        return parse_status(self.run("confbridge list"),self.rooms)
    def request(self,path):
        p=read_json(path,4096);now=int(self.now())
        if (set(p)!={"id","boot","snapshot","created","revision","room","action","expected_participants","expected_locked"}
            or p["id"]!=path.stem or not ID.fullmatch(p["id"]) or p["boot"]!=self.boot
            or p["snapshot"]!=self.snapshot.name or type(p["revision"])!=int or p["revision"]!=self.revision
            or type(p["created"])!=int or not 0<=now-p["created"]<=15
            or not ROOM.fullmatch(p["room"]) or p["room"] not in self.rooms or p["action"] not in ("lock","unlock")
            or type(p["expected_participants"])!=int or not 1<=p["expected_participants"]<=50
            or type(p["expected_locked"])!=bool or p["expected_locked"]==(p["action"]=="lock")):raise ValueError("invalid request")
        return p
    def execute(self,p):
        if not self.valid_snapshot():return "stale"
        try:
            room=p["room"];row=self.status().get(room)
            if row is None:return "inactive"
            if row!={"participants":p["expected_participants"],"locked":p["expected_locked"]}:return "changed"
            if not self.valid_snapshot() or not 0<=int(self.now())-p["created"]<=15:return "stale"
            desired=p["action"]=="lock"
            # Room number is validated against the immutable, private startup policy.
            self.run("confbridge "+p["action"]+" "+room)
            row=self.status().get(room)
            return "verified" if row and row["locked"]==desired else "unverified"
        except (OSError,ValueError,subprocess.SubprocessError):return "unverified"
    def tick(self):
        now=int(self.now())
        self.receipts={k:v for k,v in self.receipts.items() if 0<=now-v["at"]<=180}
        rooms={};status="stale"
        if self.valid_snapshot():
            status="waiting"
            try:
                rooms=self.status();status="ready"
                directory=self.generated/"conference-requests"
                paths=sorted(directory.glob("*.json"))[:128] if directory.is_dir() and not directory.is_symlink() else []
                if len(self.receipts)<128:
                    for file in paths:
                        if not ID.fullmatch(file.stem) or file.stem in self.receipts:continue
                        try:p=self.request(file)
                        except (OSError,ValueError,KeyError,TypeError):continue
                        self.receipts[file.stem]={"at":int(self.now()),"status":self.execute(p)}
                        break
                rooms=self.status()
            except (OSError,ValueError,subprocess.SubprocessError):
                rooms={};status="waiting"
        publish(self.telemetry/"conferences.json",{"status":status,"timestamp":int(self.now()),
                "revision":self.revision,"snapshot":self.snapshot.name,"boot":self.boot,"rooms":rooms,"receipts":self.receipts})
def main():
    try:
        worker=ConferenceWorker("/var/lib/pbx-config","/telemetry",sys.argv[1],"/run/asterisk/pbx-active/conference-policy.json")
    except (OSError,ValueError,TypeError,KeyError,IndexError):return
    if not worker.rooms:return
    while True:
        try:worker.tick()
        except (OSError,ValueError,TypeError,KeyError):pass
        time.sleep(3)
if __name__=="__main__":main()
