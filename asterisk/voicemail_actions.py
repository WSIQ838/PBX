"""Apply explicit own-mailbox operations through Asterisk's native message-ID CLI."""
import configparser
import hashlib
import json
import re
import secrets
import subprocess
import sys
import time
from pathlib import Path
from supervisor_worker import read_json,publish,cli,ID,SNAPSHOT,NUMBER
from voice_mirror import read_file,MAX_AUDIO

MESSAGE_ID=re.compile(r"[0-9]{1,20}-[0-9a-fA-F]{8}")
OPAQUE=re.compile(r"[a-f0-9]{64}")
SOURCE=re.compile(r"(INBOX|Old)/msg[0-9]{4}\.txt")
ACTIONS={"read","unread","delete"}

class VoiceActions:
    def __init__(self,generated,telemetry,source,mirror,run=cli,now=time.time,startup_snapshot=None):
        self.generated=Path(generated);self.telemetry=Path(telemetry);self.source=Path(source);self.mirror=Path(mirror)
        self.snapshot=Path(startup_snapshot) if startup_snapshot else (self.generated/"current").resolve()
        p=read_json(self.snapshot/"voicemail-management.json")
        if not SNAPSHOT.fullmatch(self.snapshot.name) or type(p["revision"])!=int or type(p["mailboxes"])!=list or len(p["mailboxes"])>100 or any(not NUMBER.fullmatch(n) for n in p["mailboxes"]):raise ValueError()
        self.revision=p["revision"];self.mailboxes=set(p["mailboxes"]);self.run,self.now=run,now
        self.boot=secrets.token_hex(16);self.receipts={};self.supported=False
    def fresh(self):return (self.generated/"current").resolve()==self.snapshot
    def get_message(self,extension,opaque):
        """Resolve a visible hash to an unchanged message and unique native ID; no path supplied by API."""
        mailbox=self.source/extension
        if mailbox.is_symlink():raise ValueError()
        manifest=read_json(self.mirror/extension/"manifest.json",65536)
        if not 0<=self.now()-manifest["updated"]<=90:raise ValueError()
        row=next((m for m in manifest["messages"] if m["id"]==opaque),None)
        if not row or not SOURCE.fullmatch(row["source"]):raise ValueError()
        folder,name=row["source"].split("/")
        root=mailbox/folder
        if root.is_symlink():raise ValueError()
        raw=read_file(root/name,16384);audio=read_file((root/name).with_suffix(".wav"),MAX_AUDIO)
        if hashlib.sha256(audio+b"\0"+raw+b"\0"+row["source"].encode()).hexdigest()!=opaque:raise ValueError("message changed")
        conf=configparser.ConfigParser(interpolation=None,strict=False)
        conf.read_string(raw.decode("utf-8",errors="replace"))
        native=conf["message"].get("msg_id","")
        if not MESSAGE_ID.fullmatch(native):raise ValueError("missing native message ID")
        # Refuse ambiguous IDs in either supported mailbox folder.
        found=0
        for box in ("INBOX","Old"):
            directory=mailbox/box
            if directory.is_symlink():raise ValueError()
            entries=list(directory.glob("msg[0-9][0-9][0-9][0-9].txt"))
            if len(entries)>100:raise ValueError("too many messages")
            for entry in entries:
                data=configparser.ConfigParser(interpolation=None,strict=False)
                data.read_string(read_file(entry,16384).decode("utf-8",errors="replace"))
                if data["message"].get("msg_id","")==native:found+=1
        if found!=1:raise ValueError("ambiguous native message ID")
        return folder,native
    def read_request(self,path,now):
        p=read_json(path,4096)
        if set(p)!={"id","boot","snapshot","revision","created","extension","actor","message","action"}:raise ValueError()
        if (p["id"]!=path.stem or not ID.fullmatch(p["id"]) or p["boot"]!=self.boot or p["snapshot"]!=self.snapshot.name or p["revision"]!=self.revision
            or type(p["created"])!=int or not 0<=now-p["created"]<=30 or p["extension"] not in self.mailboxes or not NUMBER.fullmatch(p["extension"])
            or p["action"] not in ACTIONS or not OPAQUE.fullmatch(p["message"])):raise ValueError()
        return p
    def execute(self,p):
        try:folder,native=self.get_message(p["extension"],p["message"])
        except (OSError,ValueError,TypeError,KeyError,configparser.Error):return "changed"
        action,ext=p["action"],p["extension"]
        if (action=="read" and folder!="INBOX") or (action=="unread" and folder!="Old"):return "changed"
        if not self.fresh():return "stale"
        if action=="delete":
            command=f"voicemail remove {ext} pbx {folder} {native}"
            success=f"Removed message {native} from mailbox {ext}@pbx {folder}"
        else:
            destination="Old" if action=="read" else "INBOX"
            command=f"voicemail move {ext} pbx {folder} {native} {destination}"
            success=f"Moved message {native} from mailbox {ext}@pbx {folder} to {destination}"
        try:
            result=self.run(command)
            if success not in result.splitlines():return "unverified"
        except (OSError,ValueError,subprocess.SubprocessError):return "unverified"
        # The native operation is confirmed. The existing single mirror worker refreshes the preview.
        return "verified"
    def tick(self):
        now=int(self.now());status="waiting" if self.fresh() else "stale"
        self.receipts={k:v for k,v in self.receipts.items() if now-v["at"]<=180}
        if status=="waiting":
            try:
                if not self.supported:
                    self.supported=all("Usage:" in response and f"voicemail {command}" in response for command in ("move","remove") for response in [self.run("core show help voicemail "+command)])
                if self.supported:status="ready"
            except (OSError,ValueError,subprocess.SubprocessError):pass
        if status=="ready":
            directory=self.generated/"voicemail-requests"
            paths=sorted(directory.glob("*.json"))[:128] if directory.is_dir() and not directory.is_symlink() else []
            for path in paths:
                if not ID.fullmatch(path.stem) or path.stem in self.receipts:continue
                try:p=self.read_request(path,now)
                except (OSError,ValueError,TypeError,KeyError):continue
                self.receipts[path.stem]={"at":now,"status":"processing"}
                self.receipts[path.stem]={"at":int(self.now()),"status":self.execute(p)}
                break
        publish(self.telemetry/"voicemail-actions.json",{"timestamp":int(self.now()),"boot":self.boot,"snapshot":self.snapshot.name,
            "revision":self.revision,"status":status,"mailboxes":sorted(self.mailboxes),"receipts":self.receipts})

def main():
    try:w=VoiceActions("/var/lib/pbx-config","/telemetry","/var/spool/asterisk/voicemail/pbx","/voice",startup_snapshot=sys.argv[1] if len(sys.argv)>1 else None)
    except (OSError,TypeError,ValueError,KeyError):return
    if not w.mailboxes:return
    while True:
        try:w.tick()
        except (OSError,TypeError,ValueError,KeyError):pass
        time.sleep(3)

if __name__=="__main__":main()
