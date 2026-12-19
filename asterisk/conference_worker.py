"""Scoped room and non-host participant controls using fixed local CLI calls."""
import hashlib
import hmac
import json
import re
import secrets
import subprocess
import sys
import time
from pathlib import Path
from supervisor_worker import read_json, publish
from live_call_worker import parse_channels, CHANNEL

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
        if (not {"revision","rooms"}<=set(p) or not set(p)<={"revision","rooms","participant_rooms","removal_rooms","audio_rooms"} or type(p["revision"])!=int or p["revision"]<0
            or type(p["rooms"])!=list or len(p["rooms"])>50 or any(not ROOM.fullmatch(n) for n in p["rooms"])
            or len(set(p["rooms"]))!=len(p["rooms"]) or not SNAPSHOT.fullmatch(self.snapshot.name)):raise ValueError("bad conference policy")
        self.revision=p["revision"];self.rooms=set(p["rooms"])
        participant_rooms=p.get("participant_rooms",{})
        if (type(participant_rooms)!=dict or not set(participant_rooms)<=self.rooms
            or any(type(members)!=list or not 1<=len(members)<=100 or len(set(members))!=len(members)
                   or any(not isinstance(n,str) or not ROOM.fullmatch(n) for n in members) for members in participant_rooms.values())):
            raise ValueError("bad participant removal policy")
        self.participant_rooms={room:set(members) for room,members in participant_rooms.items()}
        # Old private policies for the initial removal-only implementation
        # remain valid; newer ones explicitly separate both privileges.
        removal=p.get("removal_rooms",list(participant_rooms));audio=p.get("audio_rooms",[])
        if any(type(v)!=list or len(v)>50 or len(set(v))!=len(v) or not set(v)<=set(participant_rooms) for v in (removal,audio)):
            raise ValueError("bad participant action policy")
        self.removal_rooms=set(removal);self.audio_rooms=set(audio)
        if len(self.audio_rooms)>10 or sum(len(v) for v in self.participant_rooms.values())>500:raise ValueError("participant action policy exceeds limits")
        self.boot=secrets.token_hex(16);self.secret=secrets.token_bytes(32);self.receipts={}
    def valid_snapshot(self):
        return (self.generated/"current").resolve()==self.snapshot
    def status(self):
        return parse_status(self.run("confbridge list"),self.rooms)
    def participants(self,rooms):
        if not set(rooms)&self.participant_rooms.keys():return {}
        results={}
        channels=parse_channels(self.run("core show channels concise"))
        names=[row["channel"].lower() for row in channels]
        for row in channels:
            n=row["extension"];room=row["dialed"]
            if (room not in rooms or n not in self.participant_rooms.get(room,set()) or row["state"]!="Up"
                or row["context"]!="phone-"+n or row["application"]!="ConfBridge" or not row["bridge"]
                or row["data"] not in (f"{room},bridge-{room},user-{room}",f"{room},bridge-{room},user-{room},menu-{room}")):
                continue
            # Native CLI accepts channel prefixes; refuse any ambiguous full
            # name before publishing an actionable participant identity.
            if sum(name.startswith(row["channel"].lower()) for name in names)!=1:continue
            # Identity is bound to the actual Asterisk channel/unique ID and
            # bridge, not merely an extension or a caller-ID display name.
            token=hmac.new(self.secret,"\0".join((room,row["channel"],row["uid"],row["bridge"])).encode(),hashlib.sha256).hexdigest()[:32]
            results.setdefault(room,{})[token]=row
        if sum(len(r) for r in results.values())>100 or any(len(r)>rooms[n]["participants"] for n,r in results.items()):
            raise ValueError("invalid participant count")
        return results

    def mute_states(self,room,participants):
        """Parse modern native ConfBridge detail flags, never publish CallerID."""
        lines=self.run("confbridge list "+room).splitlines()
        if (len(lines)<2 or not re.fullmatch(r"Channel\s+Flags\s+User Profile\s+Bridge Profile\s+Menu\s+CallerID",lines[0].strip())
            or not re.fullmatch(r"=+(?:\s+=+){5}",lines[1].strip())):
            raise ValueError("unsupported conference participant detail")
        by_name={r["channel"]:token for token,r in participants.items()}
        result={}
        for line in lines[2:]:
            if not line.strip():continue
            name=line.split(maxsplit=1)[0]
            if name not in by_name:continue
            if len(line)<88 or not CHANNEL.fullmatch(name) or line[:30].strip()!=name:
                raise ValueError("unexpected conference participant detail")
            flags=line[31:37].strip()
            if not re.fullmatch(r"A?M?W?E?m?w?",flags) or line[30]!=" " or line[37]!=" " or line[54]!=" " or line[71]!=" ":
                raise ValueError("unexpected conference flags")
            if line[38:54].strip()!="user-"+room or line[55:71].strip()!="bridge-"+room or line[72:88].strip() not in ("","menu-"+room):
                raise ValueError("unexpected conference profile")
            token=by_name[name]
            if token in result:raise ValueError("duplicate conference participant detail")
            # Never mute a marked/admin/waiting leg. Only active non-hosts.
            if not any(flag in flags for flag in "AMw"):result[token]="m" in flags
        return result

    def request(self,path):
        p=read_json(path,4096);now=int(self.now())
        fields={"id","boot","snapshot","created","revision","room","action","expected_participants","expected_locked"}
        if p.get("action") in ("kick","mute","unmute"):fields.add("participant")
        if (set(p)!=fields
            or p["id"]!=path.stem or not ID.fullmatch(p["id"]) or p["boot"]!=self.boot
            or p["snapshot"]!=self.snapshot.name or type(p["revision"])!=int or p["revision"]!=self.revision
            or type(p["created"])!=int or not 0<=now-p["created"]<=15
            or not ROOM.fullmatch(p["room"]) or p["room"] not in self.rooms or p["action"] not in ("lock","unlock","kick","mute","unmute")
            or type(p["expected_participants"])!=int or not 1<=p["expected_participants"]<=50
            or type(p["expected_locked"])!=bool or (p["action"] in ("lock","unlock") and p["expected_locked"]==(p["action"]=="lock"))
            or (p["action"] in ("kick","mute","unmute") and (p["room"] not in (self.removal_rooms if p["action"]=="kick" else self.audio_rooms) or not ID.fullmatch(p["participant"])))):raise ValueError("invalid request")
        return p
    def execute(self,p):
        if not self.valid_snapshot():return "stale"
        try:
            room=p["room"];row=self.status().get(room)
            if row is None:return "inactive"
            if row!={"participants":p["expected_participants"],"locked":p["expected_locked"]}:return "changed"
            if not self.valid_snapshot() or not 0<=int(self.now())-p["created"]<=15:return "stale"
            if p["action"] in ("kick","mute","unmute"):
                participants=self.participants({room:row}).get(room,{})
                token=p["participant"];target=participants.get(token)
                if not target:return "changed"
                if p["action"] in ("mute","unmute"):
                    desired=p["action"]=="mute"
                    if self.mute_states(room,participants).get(token) is not (not desired):return "changed"
                    if not self.valid_snapshot() or not 0<=int(self.now())-p["created"]<=15:return "stale"
                    self.run("confbridge "+p["action"]+" "+room+" "+target["channel"])
                    live=self.status()
                    current=self.participants(live).get(room,{})
                    if token not in current:return "unverified"
                    return "verified" if self.mute_states(room,current).get(token) is desired else "unverified"
                if not self.valid_snapshot() or not 0<=int(self.now())-p["created"]<=15:return "stale"
                # The exact restricted PJSIP channel is never accepted from API input.
                self.run("confbridge kick "+room+" "+target["channel"])
                for _ in range(8):
                    active=parse_channels(self.run("core show channels concise"))
                    if target["uid"] not in {r["uid"] for r in active}:return "verified"
                    time.sleep(.25)
                return "unverified"
            desired=p["action"]=="lock"
            # Room number is validated against the immutable, private startup policy.
            self.run("confbridge "+p["action"]+" "+room)
            row=self.status().get(room)
            return "verified" if row and row["locked"]==desired else "unverified"
        except (OSError,ValueError,subprocess.SubprocessError):return "unverified"
    def tick(self):
        now=int(self.now())
        self.receipts={k:v for k,v in self.receipts.items() if 0<=now-v["at"]<=180}
        rooms={};details={};mute_states={};status="stale"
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
                try:
                    participants=self.participants(rooms)
                    details={room:{key:r["extension"] for key,r in rows.items()} for room,rows in participants.items()}
                    for room in self.audio_rooms & participants.keys():
                        try:mute_states.update(self.mute_states(room,participants[room]))
                        except (OSError,ValueError,subprocess.SubprocessError):continue
                except (OSError,ValueError,subprocess.SubprocessError):details={};mute_states={}
            except (OSError,ValueError,subprocess.SubprocessError):
                rooms={};status="waiting"
        publish(self.telemetry/"conferences.json",{"status":status,"timestamp":int(self.now()),
                "revision":self.revision,"snapshot":self.snapshot.name,"boot":self.boot,"rooms":rooms,"participant_details":details,"participant_mute_states":mute_states,"receipts":self.receipts})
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
