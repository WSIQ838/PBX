"""Offline, fail-closed v1.0 evidence verification. Never tags or publishes.

The trusted release reviewer must independently validate the actual workflow
runs, acceptance evidence, licensing, artifact signatures and release scope
before signing exact manifest bytes. This tool verifies binding/completeness,
not the truth of operator assertions or a live GitHub status.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

REPO="WSIQ838/PBX"
VERSION="1.0.0"
SHA=re.compile("[a-f0-9]{64}")
COMMIT=re.compile("[a-f0-9]{40}")
MAX_MANIFEST=256*1024
MAX_REPORT=64*1024**2
MAX_ARTIFACT=10*1024**3
ARTIFACTS=frozenset(("admin.oci.tar","asterisk.oci.tar","admin.sbom.cdx.json","asterisk.sbom.cdx.json",
    "pbx-windows-desktop.exe","pbx-android.apk","pbx-ios.ipa","pbx-documentation.zip"))
GATES=frozenset(("source-security","image-and-dependency-security","license-and-notices","artifact-signing",
    "postgres-production-migration-ha","disaster-recovery-and-failover","advanced-contact-center",
    "e911-provider-and-location","mobile-background-ringing","remote-sbc-and-phone-provisioning",
    "sms-mms-crm-calendar-sync","windows-docker-install-upgrade","physical-phones-two-way-media",
    "voxtelesys-interoperability","monitoring-and-operated-cutover","documentation-and-release-owner"))
CHECKS=frozenset((
    "PBX PostgreSQL CDR logical recovery lab","PBX PostgreSQL CDR offline import lab","PBX PostgreSQL CDR runtime lab",
    "PBX PostgreSQL staging migration lab","PBX Windows desktop package","PBX Windows preflight source checks",
    "PBX container image security","PBX dependency audit","PBX inbound messaging lab","PBX internal SIP and RTP lab",
    "PBX lab validation","PBX monitoring alert rule lab","PBX native PostgreSQL core Store lab",
    "PBX native PostgreSQL fenced failover lab","PBX native internal call features lab",
    "PBX offline PostgreSQL CDR recovery lab","PBX offline inbox recovery lab","PBX outbound admission lab",
    "PBX private PostgreSQL core runtime lab","PBX private audit transport lab","PBX private branch gateway lab",
    "PBX private remote phone lab","PBX mixed WebRTC and secure carrier lab"))

class Refused(ValueError):
    pass

def exact(obj,keys):
    if type(obj) is not dict or set(obj)!=set(keys):
        raise Refused("Unexpected evidence schema")
    return obj

def unique_object(pairs):
    result={}
    for key,value in pairs:
        if key in result:raise Refused("Duplicate JSON key")
        result[key]=value
    return result

def parse(raw):
    return json.loads(raw.decode("utf-8"),object_pairs_hook=unique_object,
                      parse_constant=lambda _:(_ for _ in ()).throw(Refused("Invalid JSON number")))

def read_file(directory,name,limit,collect=False):
    # Fixed manifest-controlled filenames only; no traversal or links.
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,100}",name):
        raise Refused("Unexpected evidence filename")
    fd=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=directory)
    with os.fdopen(fd,"rb") as file:
        start=os.fstat(file.fileno())
        if not stat.S_ISREG(start.st_mode) or start.st_uid!=os.getuid() or start.st_mode&0o077 or start.st_nlink!=1 or not 0<start.st_size<=limit:
            raise Refused("Evidence file not protected, regular or bounded")
        digest=hashlib.sha256();data=bytearray();count=0
        while block:=file.read(1024*1024):
            count+=len(block)
            if count>limit:raise Refused("Evidence exceeds size limit")
            digest.update(block)
            if collect:data.extend(block)
        end=os.fstat(file.fileno())
        if count!=start.st_size or (start.st_size,start.st_mtime_ns,start.st_ctime_ns)!=(end.st_size,end.st_mtime_ns,end.st_ctime_ns):
            raise Refused("Evidence changed during verification")
        return digest.hexdigest(),count,bytes(data)

def verified(directory,name,record,limit,collect=False):
    exact(record,("sha256","bytes"))
    if type(record["sha256"]) is not str or not SHA.fullmatch(record["sha256"]) or type(record["bytes"]) is not int or not 0<record["bytes"]<=limit:
        raise Refused("Invalid file evidence declaration")
    digest,count,data=read_file(directory,name,limit,collect)
    if digest!=record["sha256"] or count!=record["bytes"]:
        raise Refused("Evidence digest or size mismatch")
    return data

def verify_checks(raw,commit):
    obj=exact(parse(raw),("commit","checks"))
    if obj["commit"]!=commit or type(obj["checks"]) is not list or len(obj["checks"])!=len(CHECKS):
        raise Refused("Wrong or incomplete exact-commit CI inventory")
    names=set();ids=set()
    for item in obj["checks"]:
        exact(item,("name","head_sha","run_id","status","conclusion"))
        if (type(item["name"]) is not str or item["name"] not in CHECKS or item["name"] in names
                or item["head_sha"]!=commit or type(item["run_id"]) is not int or item["run_id"]<=0 or item["run_id"] in ids
                or item["status"]!="completed" or item["conclusion"]!="success"):
            raise Refused("Workflow evidence missing, duplicate, pending or unsuccessful")
        names.add(item["name"]);ids.add(item["run_id"])
    if names!=CHECKS:raise Refused("Required workflow evidence missing")

def verify(root,commit,key_sha256):
    if not isinstance(commit,str) or not COMMIT.fullmatch(commit) or not isinstance(key_sha256,str) or not SHA.fullmatch(key_sha256):
        raise Refused("Require reviewed commit and independent key digest")
    root=Path(root).absolute()
    if root!=root.resolve(strict=True):raise Refused("Evidence directory links refused")
    fd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        mode=os.fstat(fd)
        if mode.st_uid!=os.getuid() or mode.st_mode&0o077:raise Refused("Evidence directory must be owner-only")
        kh,_,pub=read_file(fd,"reviewer.pub",32,True)
        if kh!=key_sha256 or len(pub)!=32:raise Refused("Reviewer key pin mismatch")
        _,_,manifest=read_file(fd,"release.json",MAX_MANIFEST,True)
        _,_,signature=read_file(fd,"release.sig",64,True)
        if len(signature)!=64:raise Refused("Invalid detached signature length")
        Ed25519PublicKey.from_public_bytes(pub).verify(signature,manifest)
        obj=exact(parse(manifest),("schema","repository","version","commit","artifacts","acceptance","workflows"))
        if type(obj["schema"]) is not int or obj["schema"]!=1 or (obj["repository"],obj["version"],obj["commit"])!=(REPO,VERSION,commit):
            raise Refused("Wrong release scope")
        exact(obj["artifacts"],ARTIFACTS);exact(obj["acceptance"],GATES)
        for filename,record in obj["artifacts"].items():
            verified(fd,filename,record,MAX_REPORT if filename.endswith(".json") else MAX_ARTIFACT)
        for gate,record in obj["acceptance"].items():
            exact(record,("status","sha256","bytes"))
            if record["status"]!="passed":raise Refused("An acceptance gate is not approved")
            verified(fd,gate+".evidence.json",{k:record[k] for k in ("sha256","bytes")},MAX_REPORT)
        verify_checks(verified(fd,"workflows.json",obj["workflows"],MAX_MANIFEST,True),commit)
        return {"status":"signed-release-evidence-complete","repository":REPO,"version":VERSION,"commit":commit,
                "artifact_count":len(ARTIFACTS),"acceptance_count":len(GATES),"workflow_count":len(CHECKS),
                "published":False,"live_verification_performed":False}
    finally:os.close(fd)

def template(commit):
    if not isinstance(commit,str) or not COMMIT.fullmatch(commit):
        raise Refused("Require reviewed commit")
    def empty():return {"sha256":None,"bytes":0}
    return {"schema":1,"repository":REPO,"version":VERSION,"commit":commit,
            "artifacts":{n:empty() for n in sorted(ARTIFACTS)},
            "acceptance":{n:{"status":"pending",**empty()} for n in sorted(GATES)},
            "workflows":empty()}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--directory",type=Path)
    p.add_argument("--commit",required=True)
    p.add_argument("--reviewer-key-sha256")
    p.add_argument("--print-template",action="store_true")
    args=p.parse_args()
    if args.print_template:
        if args.directory is not None or args.reviewer_key_sha256 is not None:
            p.error("Template mode cannot verify or access evidence files")
        try:print(json.dumps(template(args.commit),sort_keys=True,indent=2));return 0
        except Refused:return 1
    if args.directory is None or args.reviewer_key_sha256 is None:
        p.error("Verification requires a directory and independent reviewer key pin")
    try:print(json.dumps(verify(args.directory,args.commit,args.reviewer_key_sha256),sort_keys=True))
    except (OSError,ValueError,TypeError,KeyError,InvalidSignature,RecursionError):
        print("Release evidence refused: missing, untrusted, changed or incomplete proof. Nothing published.",file=sys.stderr)
        return 1
    return 0

if __name__=="__main__":raise SystemExit(main())
