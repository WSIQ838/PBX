"""Local, generation-bound private gateway apply and independent verification.

Requires explicit maintenance confirmation for recreation, exact existing
container and image, known previous startup snapshot, zero observed channels,
and an already selected protected snapshot. Never starts a missing gateway,
pulls/builds an image, reconfigures the VPN, or issues remote commands.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time

from branch_health import PROJECT, channel_counts, registrations, contacts
from branch_lifecycle import Lifecycle,FILES,MAX_FILE,read_file

ROOT=Path(__file__).resolve().parents[1]
SOCKET="unix:///var/run/docker.sock"
CID=re.compile(r"[0-9a-f]{64}")
IMAGE=re.compile(r"sha256:[0-9a-f]{64}")
MARKER="/run/asterisk/pbx-config-boot.sha256"
CONFIG={"/etc/asterisk/"+name:name for name in FILES}
TLS={"/run/pbx-branch/"+name:name for name in ("branch.crt","branch.key","core-ca.pem")}
MAX_OUTPUT=256*1024

class Refused(ValueError):pass

def run(args,env,timeout=15):
    p=subprocess.run(["docker","--host",SOCKET,*args],env=env,cwd=ROOT,
        stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=timeout,check=True)
    if len(p.stdout)>MAX_OUTPUT:raise Refused("Docker response too large")
    return p.stdout.decode("utf-8","strict").strip()

def marker(raw):
    if not isinstance(raw,str) or len(raw)>1024:raise Refused("Invalid startup proof")
    result={}
    for line in raw.splitlines():
        m=re.fullmatch(r"([0-9a-f]{64})  (/etc/asterisk/(?:pjsip|extensions)\.conf)",line)
        if not m or CONFIG[m[2]] in result:raise Refused("Invalid startup proof")
        result[CONFIG[m[2]]]=m[1]
    if result.keys()!=set(FILES):raise Refused("Incomplete startup proof")
    return result

def phone_scope(folder,manifest):
    raw=read_file(folder/"pjsip.conf",MAX_FILE,allow_group_read=True)
    if hashlib.sha256(raw).hexdigest()!=manifest["hashes"]["pjsip.conf"]:raise Refused("Snapshot changed")
    numbers=re.findall(r"^\[core-reg-([1-9][0-9]{2,3})\]$",raw.decode("ascii"),flags=re.M)
    if len(numbers)!=manifest["phones"] or len(set(numbers))!=len(numbers):raise Refused("Invalid snapshot scope")
    return set(numbers)

class DockerGateway:
    def __init__(self,project,tls_dir,runner=run):
        if not PROJECT.fullmatch(project):raise Refused("Invalid gateway project")
        self.project=project;self.tls_dir=Path(tls_dir).resolve(strict=True)
        if not self.tls_dir.is_dir():raise Refused("TLS directory required")
        for n in TLS.values():
            p=self.tls_dir/n
            if p.is_symlink() or not p.is_file():raise Refused("Expected TLS files missing")
        self.runner=runner
        self.env=dict(os.environ)
        # Never inherit an arbitrary remote Docker context or compose override.
        for key in ("DOCKER_HOST","DOCKER_CONTEXT","DOCKER_TLS_VERIFY","DOCKER_CERT_PATH","COMPOSE_FILE","COMPOSE_PROFILES","COMPOSE_PROJECT_NAME"):
            self.env.pop(key,None)
        self.env["PBX_BRANCH_TLS_DIR"]=str(self.tls_dir)

    def call(self,args,folder=None,timeout=15):
        env=dict(self.env)
        if folder is not None:env["PBX_BRANCH_CONFIG_DIR"]=str(folder)
        return self.runner(args,env,timeout)

    def compose(self,args,folder,timeout=15):
        return self.call(["compose","--project-directory",str(ROOT),"-p",self.project,
            "-f",str(ROOT/"compose.branch-gateway.yaml"),*args],folder,timeout)

    def inspect(self,folder):
        ids=self.compose(["ps","-q","gateway"],folder).splitlines()
        if len(ids)!=1 or not CID.fullmatch(ids[0]):raise Refused("Exactly one running gateway required")
        cid=ids[0]
        obj=json.loads(self.call(["inspect",cid]))
        if type(obj) is not list or len(obj)!=1:raise Refused("Unexpected inspection")
        row=obj[0];config=row["Config"];state=row["State"];labels=config["Labels"]
        if (row["Id"]!=cid or labels.get("com.docker.compose.project")!=self.project
                or labels.get("com.docker.compose.service")!="gateway"
                or row["HostConfig"]["NetworkMode"]!="host" or not state.get("Running")
                or state.get("Health",{}).get("Status")!="healthy"
                or not IMAGE.fullmatch(row["Image"])):
            raise Refused("Unhealthy or unexpected gateway")
        mounts={}
        for m in row["Mounts"]:
            if m["Type"]!="bind" or m["RW"] is not False or m["Destination"] in mounts:
                raise Refused("Unexpected gateway mounts")
            mounts[m["Destination"]]=Path(m["Source"])
        if mounts.keys()!=CONFIG.keys()|TLS.keys():raise Refused("Unexpected gateway mounts")
        if any(mounts[dst]!=self.tls_dir/name for dst,name in TLS.items()):
            raise Refused("Unexpected TLS mounts")
        return {"id":cid,"image":row["Image"],"image_ref":config["Image"],"mounts":mounts,
                "started":state["StartedAt"]}

    def exec(self,cid,args):
        if not CID.fullmatch(cid):raise Refused("Invalid gateway identity")
        return self.call(["exec",cid,*args])

    def check_image(self,info):
        # No image build or pull during activation. Refuse a retagged image.
        raw=json.loads(self.call(["image","inspect",info["image_ref"]]))
        if type(raw) is not list or len(raw)!=1 or raw[0].get("Id")!=info["image"]:
            raise Refused("Gateway image tag moved")

    def hashes(self,info,folder,meta):
        if any(info["mounts"][dst]!=folder/name for dst,name in CONFIG.items()):
            raise Refused("Snapshot mounts do not match")
        observed=marker(self.exec(info["id"],["cat",MARKER]))
        current=marker(self.exec(info["id"],["sha256sum",*CONFIG]))
        if observed!=meta["hashes"] or current!=observed:
            raise Refused("Startup or mounted configuration mismatch")

    def runtime(self,info,folder,meta):
        self.hashes(info,folder,meta)
        cid=info["id"];numbers=phone_scope(folder,meta)
        def ast(command):return self.exec(cid,["asterisk","-rx",command])
        uptime=ast("core show uptime")
        if not re.search(r"^System uptime: .+",uptime,re.M):raise Refused("Engine not responsive")
        channels,calls=channel_counts(ast("core show channels count"))
        upstream=registrations(ast("pjsip show registrations"),numbers)
        desks=contacts(ast("pjsip show contacts"),numbers)
        return {"upstream_registered":upstream,"desk_contacts":desks,
                "active_channels":channels,"active_calls":calls,"expected_phones":len(numbers)}

    def recreate(self,folder):
        self.compose(["up","-d","--no-build","--pull","never","--no-deps","--force-recreate",
                      "--wait","--wait-timeout","120","gateway"],folder,timeout=150)

def verify_current(life,engine,expected_generation=None,expected_scope=None):
    with life.locked():
        state=life.state()
        if expected_generation is not None and state["generation"]!=expected_generation:
            raise Refused("Selection changed; refresh")
        if not state["current"]:raise Refused("No selected snapshot")
        folder=life.snapshots/state["current"];meta=life.manifest(state["current"])
        if expected_scope is not None and phone_scope(folder,meta)!=expected_scope:
            raise Refused("Snapshot phone scope differs from publisher scope")
        before=engine.inspect(folder);runtime=engine.runtime(before,folder,meta)
        after=engine.inspect(folder)
        if before["id"]!=after["id"] or before["started"]!=after["started"]:
            raise Refused("Gateway changed during observation")
        return {"status":"startup-verified","generation":state["generation"],"snapshot":state["current"],
                "running_engine_verified":True,**runtime}

def apply_selected(life,engine,expected_generation,confirmed,wait_seconds=60,sleep=time.sleep,clock=time.monotonic):
    if not confirmed:raise Refused("Explicit idle maintenance confirmation required")
    if type(wait_seconds) is not int or not 5<=wait_seconds<=120:raise Refused("Invalid verification timeout")
    with life.locked():
        state=life.state();life.compare_generation(state,expected_generation)
        if not state["current"]:raise Refused("No selected snapshot")
        folder=life.snapshots/state["current"];meta=life.manifest(state["current"])
        info=engine.inspect(folder)
        # If already running the selected startup snapshot, don't recreate it.
        if all(info["mounts"][dst]==folder/name for dst,name in CONFIG.items()):
            values=engine.runtime(info,folder,meta)
            if values["upstream_registered"]!=meta["phones"]:raise Refused("Selected gateway upstream registration incomplete")
            final=engine.inspect(folder)
            if final["id"]!=info["id"] or final["started"]!=info["started"]:raise Refused("Gateway changed during verification")
            return {"status":"already-applied","generation":expected_generation,"snapshot":state["current"],
                    "running_engine_verified":True,**values}
        if (meta["format"]==2 and meta["source_generation"]==expected_generation-1
                and meta["source_expires"]<=int(time.time())):
            raise Refused("Newly selected capsule expired before activation")
        if not state["previous"]:raise Refused("No verified previous configuration")
        prior=life.snapshots/state["previous"];previous=life.manifest(state["previous"])
        old=engine.runtime(info,prior,previous)
        if old["active_channels"] or old["active_calls"]:raise Refused("Active calls; maintenance required")
        engine.check_image(info)
        # Verify the selected on-disk data and old running engine again as close
        # to recreation as possible. A local maintenance window remains needed:
        # observing zero calls does not make the next call impossible.
        fresh=engine.inspect(folder)
        if fresh["id"]!=info["id"] or fresh["started"]!=info["started"]:raise Refused("Gateway changed")
        life.manifest(state["current"])
        old=engine.runtime(fresh,prior,previous)
        if old["active_channels"] or old["active_calls"]:raise Refused("Active calls; maintenance required")
        # No implicit retry/restart or automatic rollback on failure. Selection
        # remains explicit; recovery is a separate operator action.
        engine.recreate(folder)
        deadline=clock()+wait_seconds
        recreated=None
        while True:
            new=engine.inspect(folder)
            if new["id"]==info["id"] or new["image"]!=info["image"]:raise Refused("Unexpected recreated engine")
            identity=(new["id"],new["started"])
            if recreated is not None and identity!=recreated:raise Refused("Recreated gateway changed during verification")
            recreated=identity
            values=engine.runtime(new,folder,meta)
            if values["upstream_registered"]==meta["phones"]:
                final=engine.inspect(folder)
                if final["id"]!=new["id"] or final["started"]!=new["started"]:raise Refused("Gateway changed during verification")
                return {"status":"applied-verified","generation":expected_generation,"snapshot":state["current"],
                        "running_engine_verified":True,**values}
            if clock()>=deadline:raise Refused("Upstream registration incomplete; inspect locally")
            sleep(2)

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root",required=True);p.add_argument("--project",required=True);p.add_argument("--tls-dir",required=True)
    cmds=p.add_subparsers(dest="command",required=True)
    v=cmds.add_parser("verify");v.add_argument("--generation",type=int)
    a=cmds.add_parser("apply");a.add_argument("--generation",type=int,required=True)
    a.add_argument("--confirm-idle-maintenance",action="store_true")
    a.add_argument("--wait-seconds",type=int,default=60)
    args=p.parse_args(argv)
    try:
        life=Lifecycle(args.root);engine=DockerGateway(args.project,args.tls_dir)
        result=verify_current(life,engine,args.generation) if args.command=="verify" else apply_selected(
            life,engine,args.generation,args.confirm_idle_maintenance,args.wait_seconds)
    except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError,RecursionError):
        print(json.dumps({"status":"gateway-verification-refused","running_engine_verified":False}));return 1
    print(json.dumps(result,separators=(",",":")));return 0

if __name__=="__main__":raise SystemExit(main())
