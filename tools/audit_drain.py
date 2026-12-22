"""One-shot independent collector archive advancement from signed staging.

The archive must already exist and the latest externally retained receipt must
be seeded explicitly. The worker never initializes the archive, skips invalid
evidence, overwrites receipts, or automatically repairs an unconfirmed append.
Run as the independent Linux collector custodian, not on the PBX.
"""
from __future__ import annotations
import argparse
from datetime import datetime,timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile

from audit_archive import append,verify_archive,validate_anchor,connection,check_fresh
from audit_checkpoint import MAX_FILE,canonical,verify,load_public,INSTANCE
from audit_transport import NAME,MAX_STAGED,protected_directory,unique

RECEIPT=re.compile(r"receipt-([0-9]{20})\.json")
MAX_RECEIPTS=100000


def read_protected(path,limit):
    info=path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid() or info.st_mode&0o077 or not 0<info.st_size<=limit:
        raise ValueError("Expected protected regular file")
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as stream:
        current=os.fstat(stream.fileno())
        if (current.st_dev,current.st_ino)!=(info.st_dev,info.st_ino):raise ValueError("File identity changed")
        raw=stream.read(limit+1)
    if not 0<len(raw)<=limit:raise ValueError("Bound exceeded")
    return raw


def scope(archive,staging,receipts):
    archive=Path(archive)
    protected_directory(archive.parent)
    info=archive.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid() or info.st_mode&0o077:
        raise ValueError("Expected protected existing archive")
    staging=protected_directory(staging).resolve()
    receipts=protected_directory(receipts).resolve()
    parent=archive.parent.resolve()
    for a,b in ((staging,receipts),(parent,receipts),(staging,parent)):
        if a==b or a.is_relative_to(b) or b.is_relative_to(a):
            raise ValueError("Archive, staging and external receipt directories must be disjoint")
    return archive,staging,receipts


def receipt_value(instance,sequence,anchor):
    if not INSTANCE.fullmatch(instance):raise ValueError("Invalid deployment")
    validate_anchor(sequence,anchor)
    if sequence>=10**20:raise ValueError("Sequence exceeds capacity")
    return {"instance":instance,"sequence":sequence,"receipt_sha256":anchor}


def publish_receipt(directory,instance,sequence,anchor):
    data=canonical(receipt_value(instance,sequence,anchor))
    target=directory/f"receipt-{sequence:020d}.json"
    tmp=None
    try:
        with tempfile.NamedTemporaryFile(dir=directory,prefix=".receipt-",delete=False) as stream:
            tmp=Path(stream.name);stream.write(data);stream.flush();os.fsync(stream.fileno())
        os.link(tmp,target,follow_symlinks=False)
        fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY)
        try:os.fsync(fd)
        finally:os.close(fd)
    finally:
        if tmp is not None:tmp.unlink(missing_ok=True)


def current_receipt(directory,instance):
    entries=[]
    for path in directory.iterdir():
        match=RECEIPT.fullmatch(path.name)
        if not match or len(entries)>=MAX_RECEIPTS:raise ValueError("Unexpected or saturated receipt storage")
        sequence=int(match[1])
        raw=read_protected(path,1024);data=json.loads(raw,object_pairs_hook=unique)
        expected=receipt_value(instance,sequence,data["receipt_sha256"])
        if canonical(expected)!=raw:raise ValueError("Altered receipt record")
        entries.append((sequence,data["receipt_sha256"]))
    entries.sort()
    if not entries or any(b[0]!=a[0]+1 for a,b in zip(entries,entries[1:])):
        raise ValueError("Missing independently retained receipt")
    return entries[-1]


def seed(archive,staging,receipts,key,instance,sequence,anchor):
    archive,staging,receipts=scope(archive,staging,receipts)
    if any(receipts.iterdir()):raise ValueError("Receipt store already exists; no reseeding")
    verified=verify_archive(archive,key,instance,sequence,anchor)
    if (verified["sequence"],verified["receipt_sha256"])!=(sequence,anchor):
        raise ValueError("Seed must be the independently retained current archive tip")
    publish_receipt(receipts,instance,sequence,anchor)
    return {"status":"seeded","sequence":sequence,"receipt_sha256":anchor}


def staged_record(path,key,instance):
    raw=read_protected(path,MAX_FILE)
    digest=hashlib.sha256(raw).hexdigest()
    if path.name!=f"audit-{digest}.json":raise ValueError("Staged digest mismatch")
    doc=json.loads(raw,object_pairs_hook=unique)
    data=verify(doc,key,instance)
    if canonical(doc)!=raw or not data["events"]:raise ValueError("Invalid staged evidence")
    return digest,data["created_at"],doc


def drain(archive,staging,receipts,key,instance,now=None,remove=False):
    archive,staging,receipts=scope(archive,staging,receipts)
    now=now or datetime.now(timezone.utc)
    seq,anchor=current_receipt(receipts,instance)
    verified=verify_archive(archive,key,instance,seq,anchor)
    if (verified["sequence"],verified["receipt_sha256"])!=(seq,anchor):
        # A prior commit without a confirmed external receipt requires explicit
        # independent operator reconciliation. Never synthesize the missing anchor.
        raise ValueError("Archive tip differs from externally retained receipt")
    candidates={}
    for path in staging.iterdir():
        if not NAME.fullmatch(path.name) or len(candidates)>=MAX_STAGED:raise ValueError("Invalid staging scope")
        digest,created,doc=staged_record(path,key,instance)
        # Keep only bounded metadata for the spool; never accumulate hundreds
        # of potentially multi-MiB signed documents in collector memory.
        candidates[digest]=(path,created)
        del doc
    # Determine exact previously accepted documents without trusting staging
    # timestamps or filenames as evidence of archive acceptance.
    accepted=set()
    conn=connection(archive,read_only=True)
    try:
        for raw, in conn.execute("SELECT document FROM checkpoints"):
            digest=hashlib.sha256(raw).hexdigest()
            if digest in candidates:accepted.add(digest)
    finally:conn.close()
    pending=[]
    for digest,(path,created) in candidates.items():
        if digest in accepted:continue
        check_fresh({"created_at":created},now)
        pending.append((datetime.fromisoformat(created),digest))
    pending.sort(key=lambda item:(item[0],item[1]))
    if any(a[0]==b[0] for a,b in zip(pending,pending[1:])):raise ValueError("Conflicting staged creation times")
    advanced=False
    if pending:
        if sum(1 for _ in receipts.iterdir())>=MAX_RECEIPTS:raise ValueError("Receipt capacity reached")
        _,digest=pending[0]
        path,created=candidates[digest]
        actual,observed,doc=staged_record(path,key,instance)
        if (actual,observed)!=(digest,created):raise ValueError("Staged document changed before append")
        result=append(archive,doc,key,instance,seq,anchor,now)
        if result["status"]!="accepted" or result["sequence"]!=seq+1:raise ValueError("Unexpected archive receipt")
        # Separate durable publication; failure stops rather than advancing
        # on an unconfirmed receipt. No archive rollback/reinitialization.
        seq,anchor=result["sequence"],result["receipt_sha256"]
        publish_receipt(receipts,instance,seq,anchor)
        accepted.add(digest);advanced=True
    pruned=0
    if remove and accepted:
        verified=verify_archive(archive,key,instance,seq,anchor)
        if (verified["sequence"],verified["receipt_sha256"])!=(seq,anchor) or current_receipt(receipts,instance)!=(seq,anchor):
            raise ValueError("Archive or external receipt changed before cleanup")
        for digest in accepted:
            path,_=candidates[digest]
            if hashlib.sha256(read_protected(path,MAX_FILE)).hexdigest()!=digest:raise ValueError("Staged document changed before cleanup")
            path.unlink();pruned+=1
        fd=os.open(staging,os.O_RDONLY|os.O_DIRECTORY)
        try:os.fsync(fd)
        finally:os.close(fd)
    return {"status":"advanced" if advanced else "no-new-checkpoint","sequence":seq,"receipt_sha256":anchor,
            "pending":len(pending)-int(advanced),"staged_copies_removed":pruned}


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest="command",required=True)
    for name in ("seed","drain"):
        p=commands.add_parser(name)
        for arg in ("archive","staging","receipts","public","instance"):p.add_argument("--"+arg,required=True)
        p.add_argument("--confirm-independent-receipt-storage",action="store_true")
        if name=="seed":
            p.add_argument("--expected-sequence",required=True,type=int);p.add_argument("--expected-hash",required=True)
        else:p.add_argument("--remove-accepted-staging",action="store_true")
    args=parser.parse_args(argv)
    try:
        if not args.confirm_independent_receipt_storage:raise ValueError("Confirm external receipt storage")
        key=load_public(args.public)
        values=(args.archive,args.staging,args.receipts,key,args.instance)
        result=seed(*values,args.expected_sequence,args.expected_hash) if args.command=="seed" else drain(*values,remove=args.remove_accepted_staging)
        print(canonical(result).decode("ascii"))
    except Exception:
        print('{"status":"archive-drain-refused-or-unconfirmed"}')
        return 1
    return 0

if __name__=="__main__":raise SystemExit(main())
