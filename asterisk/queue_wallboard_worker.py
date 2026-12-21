"""Read-only, bounded native queue snapshots. Never publishes channel/member IDs."""
from pathlib import Path
import json, re, subprocess, sys, time
from supervisor_worker import read_json, publish, cli

NUMBER=re.compile(r"[1-9][0-9]{2,3}")
SNAPSHOT=re.compile(r"revision-[a-zA-Z0-9_-]{1,80}")
CATEGORIES=("idle","busy","paused","unavailable","unknown","logged_out")
HEADER=re.compile(r"^q-([1-9][0-9]{2,3})\s+has\s+([0-9]{1,3})\s+calls?\b")
MEMBER=re.compile(r"^\s*PJSIP/([1-9][0-9]{2,3})(?=\s|\()")
CALLER=re.compile(r"^\s*([0-9]{1,3})\.\s+\S+\s+\(wait:\s*([0-9]{1,4}):([0-5][0-9]),\s*prio:\s*-?\d+\)\s*$")


def validate_policy(p):
    if (type(p)!=dict or set(p)!={"revision","queues"} or type(p["revision"])!=int
        or p["revision"]<0 or type(p["queues"])!=dict or len(p["queues"])>100):
        raise ValueError("invalid wallboard policy")
    for q,row in p["queues"].items():
        if (not NUMBER.fullmatch(q) or type(row)!=dict or set(row)!={"members","dynamic"}
            or type(row["dynamic"])!=bool or type(row["members"])!=list or len(row["members"])>30
            or any(not isinstance(n,str) or not NUMBER.fullmatch(n) for n in row["members"])
            or len(set(row["members"]))!=len(row["members"])):
            raise ValueError("invalid wallboard queue")
    return p


def member_category(line):
    # Asterisk may show (in call) alongside a device state. Pause takes
    # precedence; "idle" is a device observation, not a routing guarantee.
    tokens=[t.lower() for t in re.findall(r"\(([^()]*)\)",line)]
    if any(re.match(r"paused\b",t) for t in tokens):return "paused"
    if any(t in {"in call","in use","busy","ringing","ring+inuse","on hold"} for t in tokens):return "busy"
    if any(t in {"unavailable","invalid"} for t in tokens):return "unavailable"
    if "not in use" in tokens:return "idle"
    return "unknown"


def parse(text,allowed):
    if not isinstance(text,str) or len(text)>131072:raise ValueError("oversized queue report")
    rows={};current=None
    def finish():
        if current is None:return
        q=current["q"];members=current["members"];expected=set(allowed[q]["members"])
        if (not current["member_section"] or not current["caller_section"]
            or len(current["waits"])!=current["waiting"]
            or set(current["waits"])!=set(range(1,current["waiting"]+1))
            or not set(members)<=expected or (not allowed[q]["dynamic"] and set(members)!=expected)
            or (current["empty_members"] and members) or (current["empty_callers"] and current["waits"])):
            raise ValueError("incomplete queue report")
        counts={k:0 for k in CATEGORIES}
        for category in members.values():counts[category]+=1
        counts["logged_out"]=len(expected)-len(members)
        rows[q]={"waiting":current["waiting"],"longest_wait_seconds":max(current["waits"].values(),default=0),"agents":counts}
    for line in text.splitlines():
        match=HEADER.match(line)
        if match:
            finish();current=None
            q=match[1]
            if q in allowed:
                if q in rows or int(match[2])>100:raise ValueError("invalid queue header")
                current={"q":q,"waiting":int(match[2]),"members":{},"waits":{},"member_section":False,
                         "caller_section":False,"empty_members":False,"empty_callers":False,"section":""}
            continue
        if current is None:continue
        stripped=line.strip()
        if not stripped:continue
        if stripped in ("Members:","No Members"):
            if current["member_section"] or current["caller_section"]:raise ValueError("duplicate member section")
            current.update(member_section=True,empty_members=stripped=="No Members",section="members")
        elif stripped in ("Callers:","No Callers"):
            if not current["member_section"] or current["caller_section"]:raise ValueError("invalid caller section")
            current.update(caller_section=True,empty_callers=stripped=="No Callers",section="callers")
        elif current["section"]=="members":
            m=MEMBER.match(line)
            if not m or m[1] in current["members"] or m[1] not in allowed[current["q"]]["members"]:raise ValueError("unexpected queue member")
            current["members"][m[1]]=member_category(line)
        elif current["section"]=="callers":
            m=CALLER.match(line)
            if not m or int(m[1]) in current["waits"]:raise ValueError("unexpected waiting row")
            current["waits"][int(m[1])]=int(m[2])*60+int(m[3])
        else:raise ValueError("unexpected queue status")
    finish()
    if set(rows)!=set(allowed):raise ValueError("missing queue")
    return rows


class Wallboard:
    def __init__(self,generated,telemetry,snapshot,runtime,run=cli,now=time.time):
        self.generated=Path(generated);self.telemetry=Path(telemetry);self.snapshot=Path(snapshot)
        self.run,self.now=run,now
        if not SNAPSHOT.fullmatch(self.snapshot.name):raise ValueError("invalid snapshot")
        self.policy=validate_policy(read_json(Path(runtime)/"queue-wallboard-policy.json"))
    def matches(self):
        return (self.generated/"current").resolve()==self.snapshot
    def tick(self):
        status="unavailable";rows={}
        if self.matches():
            try:
                rows=parse(self.run("queue show"),self.policy["queues"])
                if self.matches():status="ready"
                else:rows={}
            except (OSError,ValueError,TypeError,subprocess.SubprocessError):pass
        publish(self.telemetry/"queue-wallboard.json",{"timestamp":int(self.now()),"revision":self.policy["revision"],
                "snapshot":self.snapshot.name,"status":status,"queues":rows})


def main():
    try:worker=Wallboard("/var/lib/pbx-config","/telemetry",sys.argv[1],"/run/asterisk/pbx-active")
    except (OSError,ValueError,TypeError,KeyError,IndexError):return
    if not worker.policy["queues"]:return
    while True:
        try:worker.tick()
        except (OSError,ValueError,TypeError):pass
        time.sleep(3)

if __name__=="__main__":main()
