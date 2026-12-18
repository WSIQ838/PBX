"""Offline Ed25519 audit checkpoints; does not claim database append-only integrity."""
import argparse
import base64
import hashlib
import json
import os
import re
import sqlite3
import sys
from datetime import datetime,timezone
from pathlib import Path
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey,Ed25519PublicKey

FORMAT="pbx-audit-checkpoint/v1"
MAX_RECORDS=1000
MAX_FILE=4*1024*1024
INSTANCE=re.compile(r"[a-z0-9][a-z0-9.-]{0,63}")
FIELDS=("id","at","action","revision","actor","subject")

def canonical(data):
    return json.dumps(data,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode("utf-8")

def read_limited(path,limit):
    with Path(path).open("rb") as f:raw=f.read(limit+1)
    if len(raw)>limit:raise ValueError("Input exceeds size limit")
    return raw

def read_document(path):
    def unique(pairs):
        result={}
        for k,v in pairs:
            if k in result:raise ValueError("Duplicate signed document field")
            result[k]=v
        return result
    return json.loads(read_limited(path,MAX_FILE).decode("utf-8-sig"),object_pairs_hook=unique)

def key_fingerprint(key):
    raw=key.public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw)
    return hashlib.sha256(raw).hexdigest()

def load_private(path):
    key=serialization.load_pem_private_key(read_limited(path,8192),password=None)
    if not isinstance(key,Ed25519PrivateKey):raise ValueError("Expected an Ed25519 private key")
    return key

def load_public(path):
    key=serialization.load_pem_public_key(read_limited(path,8192))
    if not isinstance(key,Ed25519PublicKey):raise ValueError("Expected a trusted Ed25519 public key")
    return key

def write_exclusive(path,data,mode):
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,mode)
    with os.fdopen(fd,"wb") as f:f.write(data)

def generate_keys(private,public):
    key=Ed25519PrivateKey.generate()
    encoded=key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption())
    write_exclusive(private,encoded,0o600)
    try:write_exclusive(public,key.public_key().public_bytes(serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo),0o644)
    except BaseException:
        Path(private).unlink(missing_ok=True);raise
    return key_fingerprint(key.public_key())

def validate_payload(data):
    if (not isinstance(data,dict) or set(data)!={"format","instance","created_at","key_fingerprint","revision","events"}
        or data["format"]!=FORMAT or not INSTANCE.fullmatch(data["instance"])
        or not re.fullmatch(r"[a-f0-9]{64}",data["key_fingerprint"])
        or type(data["revision"])!=int or data["revision"]<0
        or type(data["events"])!=list or len(data["events"])>MAX_RECORDS):
        raise ValueError("Invalid checkpoint metadata")
    when=datetime.fromisoformat(data["created_at"])
    if when.tzinfo is None or when.utcoffset()!=timezone.utc.utcoffset(when):raise ValueError("Checkpoint time must be UTC")
    previous=None
    for row in data["events"]:
        if (type(row)!=dict or set(row)!=set(FIELDS) or type(row["id"])!=int or row["id"]<1
            or type(row["revision"])!=int or not 0<=row["revision"]<=data["revision"]):
            raise ValueError("Invalid event identity")
        if previous is not None and row["id"]!=previous+1:raise ValueError("Unexpected gap in retained audit records")
        previous=row["id"]
        for attr,limit in (("at",128),("action",128),("actor",128),("subject",512)):
            if type(row[attr])!=str or len(row[attr])>limit:raise ValueError("Invalid audit text")
        if not row["at"] or not row["action"]:raise ValueError("Missing audit timestamp or action")
    return data

def create_checkpoint(database,key,instance,now=None):
    if not INSTANCE.fullmatch(instance):raise ValueError("Invalid nonsecret deployment label")
    path=Path(database).resolve(strict=True)
    # Do not use immutable=1: it could read inconsistent state during a writer's transaction.
    with sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=10) as c:
        c.execute("PRAGMA query_only=ON")
        c.execute("BEGIN")
        revision=c.execute("SELECT revision FROM settings WHERE id=1").fetchone()[0]
        # Bound the retained records and reject oversized fields rather than truncating signed evidence.
        if c.execute("SELECT 1 FROM audit WHERE length(at)>128 OR length(action)>128 OR length(actor)>128 OR length(subject)>512 LIMIT 1").fetchone():
            raise ValueError("Audit field exceeds checkpoint limits")
        rows=c.execute("SELECT id,at,action,revision,actor,subject FROM audit ORDER BY id LIMIT 1001").fetchall()
    payload=validate_payload({"format":FORMAT,"instance":instance,
        "created_at":(now or datetime.now(timezone.utc)).isoformat(),"key_fingerprint":key_fingerprint(key.public_key()),
        "revision":revision,"events":[dict(zip(FIELDS,row)) for row in rows]})
    return {"payload":payload,"signature":base64.b64encode(key.sign(canonical(payload))).decode("ascii")}

def verify(document,key,instance):
    if type(document)!=dict or set(document)!={"payload","signature"}:raise ValueError("Invalid signed checkpoint")
    data=validate_payload(document["payload"])
    if data["instance"]!=instance or data["key_fingerprint"]!=key_fingerprint(key):raise ValueError("Wrong deployment label or trusted key")
    signature=base64.b64decode(document["signature"],validate=True)
    if len(signature)!=64:raise ValueError("Invalid signature length")
    key.verify(signature,canonical(data))
    return data

def compare(older,newer):
    """Both inputs must first have passed signature and deployment verification."""
    if older["instance"]!=newer["instance"] or older["key_fingerprint"]!=newer["key_fingerprint"]:raise ValueError("Different deployment or signer")
    if (datetime.fromisoformat(newer["created_at"])<datetime.fromisoformat(older["created_at"])
        or newer["revision"]<older["revision"]):raise ValueError("Checkpoint time or configuration revision regressed")
    before={r["id"]:r for r in older["events"]}
    after={r["id"]:r for r in newer["events"]}
    old_head=max(before,default=0);new_head=max(after,default=0)
    if new_head<old_head:raise ValueError("Audit sequence regressed")
    overlap=before.keys() & after.keys()
    if any(before[i]!=after[i] for i in overlap):raise ValueError("Previously signed retained audit event changed")
    # Retention only removes IDs <= head-1000. A known row must not disappear before that boundary.
    if any(i>new_head-MAX_RECORDS and i not in after for i in before):
        raise ValueError("Previously signed audit event disappeared before normal retention")
    return {"status":"overlap-verified" if overlap else "no-overlap",
            "overlap":len(overlap),"previous_head":old_head,"current_head":new_head}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="command",required=True)
    gen=sub.add_parser("keygen");gen.add_argument("--private",required=True);gen.add_argument("--public",required=True)
    create=sub.add_parser("create");create.add_argument("--database",required=True);create.add_argument("--key",required=True);create.add_argument("--instance",required=True)
    check=sub.add_parser("verify");check.add_argument("--checkpoint",required=True);check.add_argument("--public",required=True);check.add_argument("--instance",required=True)
    comp=sub.add_parser("compare");comp.add_argument("--previous",required=True);comp.add_argument("--current",required=True);comp.add_argument("--public",required=True);comp.add_argument("--instance",required=True)
    args=parser.parse_args()
    try:
        if args.command=="keygen":
            print("Created Ed25519 signing key; public fingerprint: "+generate_keys(args.private,args.public))
        elif args.command=="create":
            print(canonical(create_checkpoint(args.database,load_private(args.key),args.instance)).decode("utf-8"))
        elif args.command=="verify":
            data=verify(read_document(args.checkpoint),load_public(args.public),args.instance)
            print(json.dumps({"status":"signature-verified","revision":data["revision"],"records":len(data["events"])}))
        else:
            key=load_public(args.public)
            older=verify(read_document(args.previous),key,args.instance)
            newer=verify(read_document(args.current),key,args.instance)
            result=compare(older,newer)
            print(json.dumps(result))
            if result["status"]=="no-overlap":return 2
    except (OSError,ValueError,TypeError,KeyError,IndexError,sqlite3.Error,InvalidSignature):
        # Do not echo untrusted input, key contents or audit metadata on errors.
        print("Audit checkpoint could not be created or verified; inspect the protected inputs and deployment identity.",file=sys.stderr)
        return 1
    return 0
if __name__=="__main__":raise SystemExit(main())
