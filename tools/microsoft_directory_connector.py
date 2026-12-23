"""Read an exact approved Microsoft 365 contact selection into a private CSV.

Delegated Graph token only. No account discovery, contact enumeration, writes,
automatic token acquisition, provider IDs in the output or unattended import.
"""
from __future__ import annotations
import argparse
import csv
import io
import json
import os
from pathlib import Path
import re
import ssl
import stat
import time
import urllib.parse
import urllib.request

from calendar_presence_connector import send_json,decode_json

GRAPH="https://graph.microsoft.com/v1.0"
ME=GRAPH+"/me?%24select=id"
CONTACT_ID=re.compile(r"[A-Za-z0-9_+/-]{8,512}={0,2}")
ACCOUNT=re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")
TOKEN=re.compile(r"[A-Za-z0-9._~+/=-]{16,16384}")
NUMBER=re.compile(r"\+[1-9][0-9]{6,14}")
MAX_CONTACTS=25
MAX_CSV=65536
TIME_LIMIT=60

def private_bytes(path,limit):
    path=Path(path)
    if path.is_symlink() or not path.is_file():raise ValueError("Protected regular file required")
    fd=os.open(path,os.O_RDONLY|getattr(os,"O_NOFOLLOW",0)|getattr(os,"O_NONBLOCK",0))
    with os.fdopen(fd,"rb") as stream:
        info=os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or not 0<info.st_size<=limit
            or (os.name!="nt" and (info.st_uid!=os.getuid() or info.st_mode&0o077))):
            raise ValueError("Protected owner-only file required")
        value=stream.read(limit+1)
        if len(value)!=info.st_size:raise ValueError("Input size changed")
    return value

def validate_approval(document):
    if (type(document)!=dict or set(document)!={"account_id","contacts"}
        or not isinstance(document["account_id"],str) or not ACCOUNT.fullmatch(document["account_id"])
        or type(document["contacts"])!=list or not 1<=len(document["contacts"])<=MAX_CONTACTS):
        raise ValueError("Require exact approved account and 1–25 contacts")
    seen=set()
    for item in document["contacts"]:
        if (type(item)!=dict or set(item)!={"id","phone"} or not isinstance(item["id"],str)
            or not CONTACT_ID.fullmatch(item["id"]) or item["phone"] not in ("business","mobile")
            or item["id"] in seen):raise ValueError("Invalid, duplicate or ambiguous approved contact")
        seen.add(item["id"])
    return document

def contact_url(contact_id):
    if not isinstance(contact_id,str) or not CONTACT_ID.fullmatch(contact_id):raise ValueError("Invalid contact ID")
    return GRAPH+"/me/contacts/"+urllib.parse.quote(contact_id,safe="")+"?%24select=id,displayName,businessPhones,mobilePhone"

def graph_get(token,url,context):
    request=urllib.request.Request(url,method="GET",headers={"Authorization":"Bearer "+token,
        "Accept":"application/json","Prefer":'IdType="ImmutableId"'})
    return send_json(request,context)

def validate_response(value,identifier):
    if (type(value)!=dict or value.get("id")!=identifier or "error" in value
        or "@odata.nextLink" in value or "@odata.deltaLink" in value):
        raise ValueError("Missing or unexpected Graph record")
    return value

def contact_row(item,response):
    response=validate_response(response,item["id"])
    name=response.get("displayName")
    if (not isinstance(name,str) or not name.strip() or len(name)>60 or not all(ch.isprintable() for ch in name)
        or name.strip().startswith(("=","+","-","@"))):raise ValueError("Invalid contact display name")
    if item["phone"]=="business":
        phones=response.get("businessPhones")
        if type(phones)!=list or len(phones)!=1:raise ValueError("Exactly one business phone required")
        number=phones[0]
    else:number=response.get("mobilePhone")
    if not isinstance(number,str) or not NUMBER.fullmatch(number):raise ValueError("Explicit international phone required")
    return name.strip(),number

def capture(token,approval,transport=graph_get,clock=time.monotonic):
    if not isinstance(token,str) or not TOKEN.fullmatch(token):raise ValueError("Invalid Graph credential")
    approval=validate_approval(approval)
    context=ssl.create_default_context();started=clock()
    def get(url):
        if not 0<=clock()-started<=TIME_LIMIT:raise ValueError("Snapshot deadline exceeded")
        result=transport(token,url,context)
        if not 0<=clock()-started<=TIME_LIMIT:raise ValueError("Snapshot deadline exceeded")
        return result
    validate_response(get(ME),approval["account_id"])
    rows=[];numbers=set()
    for item in approval["contacts"]:
        row=contact_row(item,get(contact_url(item["id"])))
        if row[1] in numbers:raise ValueError("Duplicate approved phone number")
        numbers.add(row[1]);rows.append(row)
    # Confirm exact delegated account again before emitting anything.
    validate_response(get(ME),approval["account_id"])
    out=io.StringIO(newline="")
    writer=csv.writer(out,lineterminator="\r\n");writer.writerow(("name","number"));writer.writerows(rows)
    data=out.getvalue().encode("utf-8")
    if len(data)>MAX_CSV:raise ValueError("Snapshot exceeds CSV limit")
    return data

def output_path(path,suffix):
    path=Path(path);parent=path.parent
    if path.suffix.lower()!=suffix or os.path.lexists(path) or not parent.is_dir() or parent.is_symlink():
        raise ValueError("New file in protected directory required")
    info=parent.stat()
    if os.name!="nt" and (info.st_uid!=os.getuid() or info.st_mode&0o077):
        raise ValueError("Output directory must be owner-only")
    return path

def exclusive(path,data):
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,"O_NOFOLLOW",0),0o600)
    try:
        with os.fdopen(fd,"wb") as f:
            f.write(data);f.flush();os.fsync(f.fileno())
    except BaseException:
        Path(path).unlink(missing_ok=True);raise

def export(token,approval,output,transport=graph_get,clock=time.monotonic):
    output=output_path(output,".csv")
    data=capture(token,approval,transport,clock)
    exclusive(output,data)
    return len(approval["contacts"])

def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--graph-access-token-file",required=True)
    parser.add_argument("--approval-file",required=True)
    parser.add_argument("--output",required=True)
    args=parser.parse_args(argv)
    try:
        token=private_bytes(args.graph_access_token_file,16386).decode("ascii").rstrip("\r\n")
        approval=validate_approval(decode_json(private_bytes(args.approval_file,32768)))
        count=export(token,approval,args.output)
    except (OSError,ValueError,TypeError,KeyError,UnicodeError,RecursionError):
        print(json.dumps({"result":"snapshot-failed","exit_code":1}));return 1
    print(json.dumps({"result":"snapshot-ready-for-review","contacts":count,"exit_code":0}));return 0

if __name__=="__main__":raise SystemExit(main())
