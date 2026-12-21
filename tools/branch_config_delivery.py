"""Prepare and transport a signed, site-bound encrypted gateway config.

Local activation is always separate. This program does not run Docker, change
the selected snapshot, call a SIP provider or transmit an unencrypted config.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import ssl
import sys
import urllib.error
import urllib.request

# Shared, versioned crypto envelope implementation also used by the admin API.
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from branch_capsule import (MAX_ENVELOPE,MAX_PLAINTEXT,b64,unb64,canonical,
                            parse,seal,open_capsule,validate as validate_capsule,scope)
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from branch_lifecycle import Lifecycle,read_file,sync_dir
from build_branch_gateway import validate as validate_config
from publish_branch_health import endpoint,NoRedirect

DELIVERY_TOKEN=re.compile(r"pbxdelivery_[A-Za-z0-9_-]{43}")
ADMIN_TOKEN=re.compile(r"[!-~]{32,512}")
MAX_RESPONSE=100000
ROUTES={"list":"","enroll":"/enroll","stage":"/stage","withdraw":"/withdraw","revoke":"/revoke","pull":"/pull"}

def key_file(path):
    return unb64(read_file(Path(path),128).decode("ascii").strip(),32)

def secret_file(path,delivery=False):
    value=read_file(Path(path),513).decode("ascii").strip()
    if not (DELIVERY_TOKEN if delivery else ADMIN_TOKEN).fullmatch(value):
        raise ValueError("Invalid protected credential")
    return value

def exclusive_file(path,raw):
    path=Path(path)
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    try:
        with os.fdopen(fd,"wb") as stream:
            stream.write(raw);stream.flush();os.fsync(stream.fileno())
        sync_dir(path.parent)
    except BaseException:
        path.unlink(missing_ok=True)
        raise

def keygen(kind,private_path,public_path):
    key=X25519PrivateKey.generate() if kind=="recipient" else Ed25519PrivateKey.generate()
    private_path=Path(private_path);public_path=Path(public_path)
    if private_path.absolute()==public_path.absolute():raise ValueError("Distinct private/public paths required")
    exclusive_file(private_path,(b64(key.private_bytes_raw())+"\n").encode("ascii"))
    try:exclusive_file(public_path,(b64(key.public_key().public_bytes_raw())+"\n").encode("ascii"))
    except BaseException:
        private_path.unlink(missing_ok=True)
        raise
    return {"status":"key-pair-created","type":kind}

def seal_file(args):
    doc=validate_config(parse(read_file(Path(args.config),MAX_PLAINTEXT),MAX_PLAINTEXT))
    envelope=seal(canonical(doc),args.site,args.generation,len(doc["phones"]),
                  key_file(args.recipient),key_file(args.signer),args.ttl)
    exclusive_file(args.output,canonical(envelope)+b"\n")
    return {"status":"sealed","package":envelope["package"],"phones":envelope["phones"],
            "generation":envelope["generation"],"expires":envelope["expires"]}

def transport(origin,ca_file,secret,command,body=None):
    # Reuse the exact private loopback tunnel policy (no proxy or redirects).
    root=endpoint(origin).removesuffix("/api/branch-fleet/publish")
    ca=Path(ca_file)
    if ca.is_symlink() or not ca.is_file() or not 1<=ca.stat().st_size<=256*1024:
        raise ValueError("Explicit local trust bundle required")
    context=ssl.create_default_context(cafile=str(ca))
    context.minimum_version=ssl.TLSVersion.TLSv1_2
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),
        urllib.request.HTTPSHandler(context=context),NoRedirect())
    req=urllib.request.Request(root+"/api/branch-delivery"+ROUTES[command],
        data=canonical(body) if body is not None else None,
        headers={"Authorization":"Bearer "+secret,"Content-Type":"application/json"},method="POST" if body is not None else "GET")
    with opener.open(req,timeout=15) as response:
        if response.status!=200:raise ValueError("Unexpected delivery response")
        raw=response.read(MAX_RESPONSE+1)
    return parse(raw,MAX_RESPONSE)

def action_body(args):
    if not args.confirm:raise ValueError("Explicit confirmation required")
    return {"identifier":args.site,"site_version":args.site_version,"revision":args.revision,"confirmed":True}

def admin_command(args):
    secret=secret_file(args.credential_file)
    if args.command=="list":return transport(args.origin,args.ca_file,secret,"list")
    body=action_body(args)
    if args.command=="enroll":
        body.update(recipient=b64(key_file(args.recipient)),signer=b64(key_file(args.signer)))
        # Reserve the protected output before issuing a server grant so an
        # existing credential file is never silently overwritten.
        path=Path(args.output)
        fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
        try:
            with os.fdopen(fd,"wb") as stream:
                result=transport(args.origin,args.ca_file,secret,"enroll",body)
                credential=result.get("credential","")
                if not DELIVERY_TOKEN.fullmatch(credential) or result.get("identifier")!=args.site:
                    raise ValueError("Unexpected delivery enrollment response")
                stream.write((credential+"\n").encode("ascii"));stream.flush();os.fsync(stream.fileno())
            sync_dir(path.parent)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return {k:v for k,v in result.items() if k!="credential"}
    if args.command=="stage":
        envelope=validate_capsule(parse(read_file(Path(args.capsule),MAX_ENVELOPE+1),MAX_ENVELOPE+1))
        if envelope["site"]!=args.site:raise ValueError("Capsule site mismatch")
        body["capsule"]=envelope
    return transport(args.origin,args.ca_file,secret,args.command,body)

def fetch_and_stage(args):
    if not args.confirm:raise ValueError("Explicit local staging confirmation required")
    scope(args.site,0,args.phones)
    recipient=key_file(args.recipient);signer=key_file(args.signer)
    result=transport(args.origin,args.ca_file,secret_file(args.credential_file,True),"pull")
    if type(result) is not dict or set(result)!={"capsule"}:raise ValueError("Unexpected delivery response")
    envelope=result["capsule"]
    if envelope is None:return {"status":"no-package"}
    plaintext=open_capsule(envelope,args.site,args.phones,recipient,signer)
    doc=validate_config(parse(plaintext,MAX_PLAINTEXT))
    if len(doc["phones"])!=args.phones:raise ValueError("Configuration phone count mismatch")
    # No plaintext temp file, no selection, no actual service reload.
    return Lifecycle(args.root).stage_document(doc,envelope["package"],envelope["generation"],envelope["expires"])

def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest="command",required=True)
    k=commands.add_parser("keygen");k.add_argument("--kind",choices=("signer","recipient"),required=True)
    k.add_argument("--private",required=True);k.add_argument("--public",required=True)
    s=commands.add_parser("seal")
    for option in ("config","site","recipient","signer","output"):s.add_argument("--"+option,required=True)
    s.add_argument("--generation",required=True,type=int);s.add_argument("--ttl",type=int,default=3600)
    for command in ROUTES:
        sub=commands.add_parser(command)
        for option in ("origin","ca-file","credential-file"):sub.add_argument("--"+option,required=True)
        if command=="list":continue
        sub.add_argument("--site",required=True);sub.add_argument("--confirm",action="store_true")
        if command=="pull":
            for option in ("root","recipient","signer"):sub.add_argument("--"+option,required=True)
            sub.add_argument("--phones",required=True,type=int)
            continue
        sub.add_argument("--site-version",required=True,type=int);sub.add_argument("--revision",required=True,type=int)
        if command=="enroll":
            for option in ("recipient","signer","output"):sub.add_argument("--"+option,required=True)
        if command=="stage":sub.add_argument("--capsule",required=True)
    args=parser.parse_args(argv)
    try:
        if args.command=="keygen":result=keygen(args.kind,args.private,args.public)
        elif args.command=="seal":result=seal_file(args)
        elif args.command=="pull":result=fetch_and_stage(args)
        else:result=admin_command(args)
    except (OSError,ValueError,TypeError,KeyError,RecursionError,urllib.error.URLError):
        print(json.dumps({"status":"delivery-refused","exit_code":1}));return 1
    print(json.dumps(result,separators=(",",":")));return 0

if __name__=="__main__":raise SystemExit(main())
