"""Protected Linux branch configuration staging and explicit local selection.

Selection is a filesystem operation only. It never starts/restarts Docker,
changes central credentials, sends files remotely, or claims engine application.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import tempfile
import time

try:
    import fcntl
except ImportError:
    fcntl=None

from build_branch_gateway import write,render

ID=re.compile(r"[a-f0-9]{32}")
HASH=re.compile(r"[a-f0-9]{64}")
FILES=("pjsip.conf","extensions.conf")
MAX_FILE=1024*1024
MAX_SNAPSHOTS=50


def unique(items):
    result={}
    for k,v in items:
        if k in result:raise ValueError("Duplicate JSON key")
        result[k]=v
    return result


def parse_json(raw):
    return json.loads(raw,object_pairs_hook=unique)


def protected_dir(path,create=False):
    if create:
        try:path.mkdir(mode=0o700)
        except FileExistsError:pass
    info=path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.geteuid() or info.st_mode&0o077:
        raise ValueError("Owner-only directory required")


def read_file(path,max_bytes,allow_group_read=False):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as stream:
        info=os.fstat(stream.fileno())
        # An approved group/ACL may grant the gateway read-only file access.
        # State/manifest/input files remain owner-only; no world access or
        # group-write permission is allowed even on gateway config files.
        mask=0o037 if allow_group_read else 0o077
        if (not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid()
                or info.st_mode&mask or not 0<info.st_size<=max_bytes):
            raise ValueError("Unprotected or invalid configuration file")
        raw=stream.read(max_bytes+1)
        if len(raw)>max_bytes:raise ValueError("File exceeds limit")
        return raw


def sync_dir(path):
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY)
    try:os.fsync(fd)
    finally:os.close(fd)


def atomic_json(path,obj):
    fd,tmp=tempfile.mkstemp(prefix="."+path.name+"-",dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as stream:
            stream.write((json.dumps(obj,sort_keys=True,separators=(",",":"))+"\n").encode("ascii"))
            stream.flush();os.fsync(stream.fileno())
        os.replace(tmp,path);sync_dir(path.parent)
    finally:
        Path(tmp).unlink(missing_ok=True)


class Lifecycle:
    def __init__(self,root):
        if fcntl is None:raise ValueError("Linux local filesystem required")
        self.root=Path(root).absolute()
        self.snapshots=self.root/"snapshots"
        self.selection=self.root/"selection.json"

    @contextmanager
    def locked(self,create=False):
        protected_dir(self.root,create)
        lock=os.open(self.root/".lifecycle.lock",os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW|os.O_NONBLOCK,0o600)
        try:
            info=os.fstat(lock)
            if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid() or info.st_mode&0o077:
                raise ValueError("Protected lifecycle lock required")
            fcntl.flock(lock,fcntl.LOCK_EX)
            protected_dir(self.snapshots,create)
            yield
        finally:os.close(lock)

    @staticmethod
    def ident(value):
        if type(value) is not str or not ID.fullmatch(value):raise ValueError("Invalid snapshot identifier")
        return value

    def state(self):
        try:self.selection.lstat()
        except FileNotFoundError:return {"format":1,"generation":0,"current":None,"previous":None}
        data=parse_json(read_file(self.selection,4096))
        if (type(data) is not dict or set(data)!={"format","generation","current","previous"}
                or type(data["format"]) is not int or data["format"]!=1 or type(data["generation"]) is not int
                or not 1<=data["generation"]<=2**31-1):
            raise ValueError("Invalid branch selection state")
        for k in ("current","previous"):
            if data[k] is not None:self.ident(data[k])
        if not data["current"] or data["current"]==data["previous"]:raise ValueError("Invalid branch selection")
        return data

    def manifest(self,identifier):
        folder=self.snapshots/self.ident(identifier)
        protected_dir(folder)
        if {p.name for p in folder.iterdir()}!={*FILES,"manifest.json"}:
            raise ValueError("Incomplete or extra snapshot files")
        meta=parse_json(read_file(folder/"manifest.json",4096))
        fields={"format","identifier","created_at","phones","hashes"}
        if type(meta) is not dict or type(meta.get("format")) is not int or meta["format"] not in (1,2):
            raise ValueError("Invalid snapshot format")
        if meta["format"]==2:
            fields.update(("source_generation","source_expires"))
            if type(meta.get("source_expires")) is not int or not 1<=meta["source_expires"]<=2**40:
                raise ValueError("Invalid snapshot expiration binding")
            if type(meta.get("source_generation")) is not int or not 0<=meta["source_generation"]<2**31-1:
                raise ValueError("Invalid snapshot generation binding")
        if (set(meta)!=fields or meta["identifier"]!=identifier
                or type(meta["created_at"]) is not int or not 1<=meta["created_at"]<=2**40
                or type(meta["phones"]) is not int or not 1<=meta["phones"]<=25
                or type(meta["hashes"]) is not dict or set(meta["hashes"])!=set(FILES)):
            raise ValueError("Invalid snapshot manifest")
        for file in FILES:
            digest=meta["hashes"][file]
            if type(digest) is not str or not HASH.fullmatch(digest):raise ValueError("Invalid snapshot checksum")
            actual=hashlib.sha256(read_file(folder/file,MAX_FILE,allow_group_read=True)).hexdigest()
            if not hmac.compare_digest(actual,digest):raise ValueError("Snapshot checksum mismatch")
        return meta

    def stage(self,source):
        return self.stage_document(None,source=source)

    def stage_document(self,config,identifier=None,expected_generation=None,expires_at=None,*,source=None):
        # Capsule imports use a signed package ID and generation binding. The
        # same valid package is idempotent while unselected; the local operator
        # still has to explicitly select it against that exact generation.
        if len({identifier is None,expected_generation is None,expires_at is None})!=1:
            raise ValueError("Incomplete capsule binding")
        with self.locked(create=True):
            state=self.state()
            if source is not None:
                if config is not None or identifier is not None:raise ValueError("Ambiguous stage source")
                config=parse_json(read_file(Path(source),65536))
            remote=identifier is not None
            if remote:
                self.compare_generation(state,expected_generation)
                self.ident(identifier)
                if type(expires_at) is not int or not int(time.time())<expires_at<=int(time.time())+86410:
                    raise ValueError("Capsule staging expired")
            else:identifier=secrets.token_hex(16)
            folder=self.snapshots/identifier
            if remote and (folder.exists() or folder.is_symlink()):
                meta=self.manifest(identifier)
                expected={name:hashlib.sha256(value.encode("ascii")).hexdigest() for name,value in render(config).items()}
                if meta["format"]!=2 or meta["source_generation"]!=expected_generation or meta["source_expires"]!=expires_at or meta["hashes"]!=expected:
                    raise ValueError("Existing snapshot does not match capsule")
                return {"snapshot":identifier,"phones":meta["phones"],"status":"already-staged"}
            if sum(1 for _ in self.snapshots.iterdir())>=MAX_SNAPSHOTS:raise ValueError("Snapshot capacity reached")
            # The generator validates all fields and writes exclusively. Never
            # persist the original source JSON or print the resulting secrets.
            phones=write(config,folder)
            try:
                hashes={file:hashlib.sha256(read_file(folder/file,MAX_FILE)).hexdigest() for file in FILES}
                meta={"format":2 if remote else 1,"identifier":identifier,
                      "created_at":int(time.time()),"phones":phones,"hashes":hashes}
                if remote:meta.update(source_generation=expected_generation,source_expires=expires_at)
                atomic_json(folder/"manifest.json",meta)
                self.manifest(identifier);sync_dir(self.snapshots)
            except BaseException:
                shutil.rmtree(folder)
                raise
            return {"snapshot":identifier,"phones":phones,"status":"staged"}

    def compare_generation(self,state,expected):
        if type(expected) is not int or expected!=state["generation"] or expected>=2**31-1:
            raise ValueError("Selection changed; refresh")

    def select(self,identifier,expected,confirmed):
        if not confirmed:raise ValueError("Explicit selection confirmation required")
        with self.locked():
            state=self.state();self.compare_generation(state,expected)
            meta=self.manifest(identifier)
            if meta["format"]==2 and (meta["source_generation"]!=expected or meta["source_expires"]<=int(time.time())):
                raise ValueError("Capsule selection generation changed or expired")
            if state["current"]==identifier:raise ValueError("Snapshot already selected")
            if state["current"]:self.manifest(state["current"])
            next_state={"format":1,"generation":expected+1,"current":identifier,"previous":state["current"]}
            atomic_json(self.selection,next_state)
            return {**next_state,"status":"selected-not-applied"}

    def rollback(self,expected,confirmed):
        if not confirmed:raise ValueError("Explicit rollback confirmation required")
        with self.locked():
            state=self.state();self.compare_generation(state,expected)
            if not state["previous"]:raise ValueError("No prior snapshot")
            self.manifest(state["previous"])
            prior=state["current"]
            try:self.manifest(prior)
            except (OSError,ValueError,TypeError):prior=None
            result={"format":1,"generation":expected+1,"current":state["previous"],"previous":prior}
            atomic_json(self.selection,result)
            return {**result,"status":"selected-not-applied"}

    def status(self):
        with self.locked():
            state=self.state();rows=[]
            files=list(self.snapshots.iterdir())
            if len(files)>MAX_SNAPSHOTS:raise ValueError("Snapshot capacity exceeded")
            for folder in sorted(files):
                if not ID.fullmatch(folder.name):raise ValueError("Unknown entry in snapshot directory")
                try:
                    meta=self.manifest(folder.name)
                    rows.append({"identifier":folder.name,"valid":True,"phones":meta["phones"],"created_at":meta["created_at"],"source_generation":meta.get("source_generation"),"source_expires":meta.get("source_expires")})
                except (OSError,ValueError,TypeError):
                    rows.append({"identifier":folder.name,"valid":False,"phones":None,"created_at":None})
            valid={r["identifier"] for r in rows if r["valid"]}
            ready=state["current"] is None or state["current"] in valid
            return {**state,"status":"selection-readable" if ready else "selected-snapshot-invalid",
                    "current_verified":state["current"] in valid,"previous_verified":state["previous"] in valid,
                    "running_engine_verified":False,"snapshots":rows}

    def current_path(self):
        with self.locked():
            state=self.state()
            if not state["current"]:raise ValueError("No selected snapshot")
            self.manifest(state["current"])
            return self.snapshots/state["current"]

    def remove(self,identifier,expected,confirmed):
        if not confirmed:raise ValueError("Explicit removal confirmation required")
        with self.locked():
            state=self.state();self.compare_generation(state,expected)
            identifier=self.ident(identifier)
            if identifier in (state["current"],state["previous"]):raise ValueError("Selected or rollback snapshot cannot be removed")
            self.manifest(identifier)
            shutil.rmtree(self.snapshots/identifier);sync_dir(self.snapshots)
            return {"snapshot":identifier,"status":"removed"}


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",required=True)
    commands=parser.add_subparsers(dest="command",required=True)
    stage=commands.add_parser("stage");stage.add_argument("--config",required=True)
    commands.add_parser("status");commands.add_parser("current-path")
    for command in ("select","rollback","remove"):
        sub=commands.add_parser(command)
        sub.add_argument("--generation",type=int,required=True)
        sub.add_argument("--confirm",action="store_true")
        if command!="rollback":sub.add_argument("--snapshot",required=True)
    args=parser.parse_args(argv)
    try:
        life=Lifecycle(args.root)
        if args.command=="stage":result=life.stage(args.config)
        elif args.command=="status":result=life.status()
        elif args.command=="current-path":
            print(life.current_path());return 0
        elif args.command=="select":result=life.select(args.snapshot,args.generation,args.confirm)
        elif args.command=="rollback":result=life.rollback(args.generation,args.confirm)
        else:result=life.remove(args.snapshot,args.generation,args.confirm)
    except (OSError,ValueError,TypeError,KeyError,RecursionError):
        print(json.dumps({"status":"branch-lifecycle-refused","exit_code":1}));return 1
    print(json.dumps(result,separators=(",",":")))
    return 1 if result["status"]=="selected-snapshot-invalid" else 0


if __name__=="__main__":raise SystemExit(main())
