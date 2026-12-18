"""Opt-in direct internal bridged-call observation and disconnect, local CLI only."""
from __future__ import annotations
import hashlib
import hmac
import re
import secrets
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

from supervisor_worker import read_json, publish

NUMBER = re.compile(r"[1-9][0-9]{2,3}")
ID = re.compile(r"[a-f0-9]{32}")
SNAPSHOT = re.compile(r"revision-[A-Za-z0-9_-]{1,80}")
CHANNEL = re.compile(r"PJSIP/([1-9][0-9]{2,3})-[a-f0-9]{8,16}")
UNIQUE = re.compile(r"[A-Za-z0-9_.:-]{1,100}")
BRIDGE = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")
MAX_CHANNELS = 512
MAX_REQUESTS = 128


def cli(command):
    result = subprocess.run(["asterisk","-rx",command], capture_output=True,
                            text=True,timeout=5,check=True)
    if len(result.stdout)>262144:
        raise ValueError("oversized channel response")
    return result.stdout


def parse_channels(text):
    """The concise CLI has 14 fields; never publish raw channel or caller text."""
    lines = text.splitlines()
    if len(lines)>MAX_CHANNELS:
        raise ValueError("too many channels")
    result=[]
    names=set()
    identities=set()
    for line in lines:
        if not line.strip():
            continue
        fields=line.split("!")
        if len(fields)!=14 or len(line)>8192:
            raise ValueError("unexpected channel response")
        name,context,extension,priority,state,application,data,_,_,_,_,duration,bridge,uid=fields
        if (not name or len(name)>250 or name in names or not UNIQUE.fullmatch(uid)
                or uid in identities or not re.fullmatch(r"[0-9]{1,10}",priority)
                or not re.fullmatch(r"[0-9]{1,10}",duration)
                or (bridge and not BRIDGE.fullmatch(bridge))):
            raise ValueError("unexpected channel identity")
        names.add(name);identities.add(uid)
        match=CHANNEL.fullmatch(name)
        result.append({"channel":name,"extension":match[1] if match else None,
                       "context":context,"dialed":extension,"state":state,"application":application,
                       "data":data,"bridge":bridge,"uid":uid})
    return result


def eligible(channels,allowed,secret):
    by_bridge=defaultdict(list)
    for row in channels:
        if row["bridge"]:
            by_bridge[row["bridge"]].append(row)
    calls={}
    for bridge,legs in by_bridge.items():
        if len(legs)!=2 or any(l["extension"] not in allowed or l["state"]!="Up" for l in legs):
            continue
        for a,b in (legs,legs[::-1]):
            source,dest=a["extension"],b["extension"]
            # Exact direct dial in the originating endpoint context, no feature
            # flags (transfer, parking, recording), redirected, or carrier calls.
            if (source!=dest and a["context"]=="phone-"+source and a["dialed"]==dest
                and a["application"]=="Dial" and re.fullmatch(r"PJSIP/"+dest+r",[0-9]{1,2}",a["data"])
                and b["application"]=="AppDial"):
                token=hmac.new(secret,("\x00".join((bridge,a["channel"],a["uid"],b["channel"],b["uid"]))).encode(),hashlib.sha256).hexdigest()[:32]
                calls[token]={"from":source,"to":dest,"channel":a["channel"],"uids":{a["uid"],b["uid"]}}
                break
    if len(calls)>100:
        raise ValueError("too many eligible calls")
    return calls


class LiveCallWorker:
    def __init__(self,generated,telemetry,snapshot,private_policy,run=cli,now=time.time,sleep=time.sleep):
        self.generated,self.telemetry,self.snapshot=map(Path,(generated,telemetry,snapshot))
        self.run,self.now,self.sleep=run,now,sleep
        policy=read_json(Path(private_policy),8192)
        if (set(policy)!={"revision","members"} or type(policy["revision"])!=int or policy["revision"]<0
                or type(policy["members"])!=list or len(policy["members"])>100
                or any(not isinstance(n,str) or not NUMBER.fullmatch(n) for n in policy["members"])
                or len(set(policy["members"]))!=len(policy["members"])
                or not SNAPSHOT.fullmatch(self.snapshot.name)):
            raise ValueError("invalid active-call policy")
        self.revision=policy["revision"];self.members=set(policy["members"])
        self.boot=secrets.token_hex(16);self.secret=secrets.token_bytes(32);self.receipts={}
    def valid_snapshot(self):
        return (self.generated/"current").resolve()==self.snapshot
    def status(self):
        return eligible(parse_channels(self.run("core show channels concise")),self.members,self.secret)
    def request(self,path):
        doc=read_json(path,4096);now=int(self.now())
        if (set(doc)!={"id","call","boot","snapshot","created","revision"}
                or doc["id"]!=path.stem or not ID.fullmatch(doc["id"]) or not ID.fullmatch(doc["call"])
                or doc["boot"]!=self.boot or doc["snapshot"]!=self.snapshot.name
                or type(doc["created"])!=int or not 0<=now-doc["created"]<=15
                or type(doc["revision"])!=int or doc["revision"]!=self.revision):
            raise ValueError("invalid active-call request")
        return doc
    def execute(self,doc):
        if not self.valid_snapshot():return "stale"
        try:
            # Reconstruct the exact bridge/leg identities from a fresh native
            # observation. Never accept an arbitrary channel from the API.
            call=self.status().get(doc["call"])
            if not call:return "changed"
            if not self.valid_snapshot() or not 0<=int(self.now())-doc["created"]<=15:return "stale"
            if not CHANNEL.fullmatch(call["channel"]):return "unverified"
            self.run("channel request hangup "+call["channel"])
            for _ in range(6):
                remaining={r["uid"] for r in parse_channels(self.run("core show channels concise"))}
                if call["uids"].isdisjoint(remaining):return "verified"
                self.sleep(.25)
            return "unverified"
        except (OSError,ValueError,subprocess.SubprocessError):return "unverified"
    def tick(self):
        now=int(self.now())
        self.receipts={k:v for k,v in self.receipts.items() if 0<=now-v["at"]<=180}
        calls={};status="stale"
        if self.valid_snapshot():
            status="waiting"
            try:
                calls=self.status();status="ready"
                directory=self.generated/"live-call-requests"
                paths=sorted(directory.glob("*.json"))[:MAX_REQUESTS] if directory.is_dir() and not directory.is_symlink() else []
                if len(self.receipts)<MAX_REQUESTS:
                    for path in paths:
                        if not ID.fullmatch(path.stem) or path.stem in self.receipts:continue
                        try:doc=self.request(path)
                        except (OSError,ValueError,KeyError,TypeError):continue
                        self.receipts[path.stem]={"at":int(self.now()),"status":self.execute(doc)}
                        break
                calls=self.status()
            except (OSError,ValueError,subprocess.SubprocessError):
                calls={};status="waiting"
        publish(self.telemetry/"live-calls.json",{
            "status":status,"timestamp":int(self.now()),"revision":self.revision,
            "snapshot":self.snapshot.name,"boot":self.boot,
            "calls":{k:{"from":v["from"],"to":v["to"]} for k,v in calls.items()},
            "receipts":self.receipts})


def main():
    try:
        w=LiveCallWorker("/var/lib/pbx-config","/telemetry",sys.argv[1],"/run/asterisk/pbx-active/live-call-policy.json")
    except (OSError,ValueError,TypeError,KeyError,IndexError):return
    if len(w.members)<2:return
    while True:
        try:w.tick()
        except (OSError,ValueError,TypeError,KeyError):pass
        time.sleep(3)


if __name__=="__main__":main()
