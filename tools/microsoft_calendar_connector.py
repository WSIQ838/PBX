"""One approved Microsoft 365 mailbox -> scoped PBX availability signal.

No authentication automation; externally refreshed delegated access token only.
One fixed Graph endpoint and one local certificate-verified PBX endpoint.
Never transfer meeting details, credentials or mailbox identifiers to PBX.
"""
from __future__ import annotations
import argparse
from datetime import datetime,timezone,timedelta
import json
import os
from pathlib import Path
import re
import ssl
import stat
import time
import urllib.request

from calendar_presence_connector import (PBX_TOKEN,pbx_endpoint,send_json,request_json,
                                          publish,FAILURES)

GRAPH_URL="https://graph.microsoft.com/v1.0/me/calendar/getSchedule"
TOKEN=re.compile(r"[A-Za-z0-9._~+/=-]{16,16384}")
MAILBOX=re.compile(r"[A-Za-z0-9_+.-]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?")

def mailbox(value):
    if not isinstance(value,str) or not MAILBOX.fullmatch(value) or ".." in value or "." not in value.split("@")[1]:
        raise ValueError("One approved SMTP mailbox required")
    return value.lower()

def protected(path,limit):
    path=Path(path)
    if path.is_symlink() or not path.is_file():raise ValueError("Protected regular file required")
    flags=os.O_RDONLY|getattr(os,"O_NOFOLLOW",0)|getattr(os,"O_NONBLOCK",0)
    fd=os.open(path,flags)
    with os.fdopen(fd,"rb") as stream:
        info=os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or not 0<info.st_size<=limit
                or (os.name!="nt" and (info.st_uid!=os.getuid() or info.st_mode&0o077))):
            raise ValueError("Protected owner-only file required")
        raw=stream.read(limit+1)
        if len(raw)>limit or len(raw)!=info.st_size:raise ValueError("File size changed")
    return raw.decode("ascii").rstrip("\r\n")

def credential(path,pattern,limit):
    value=protected(path,limit)
    if not pattern.fullmatch(value):raise ValueError("Invalid credential format")
    return value

def query(address,now):
    address=mailbox(address)
    if now.tzinfo is None:raise ValueError("UTC observation required")
    start=now.astimezone(timezone.utc).replace(microsecond=0)
    end=start+timedelta(minutes=5)
    def dt(value):return {"dateTime":value.strftime("%Y-%m-%dT%H:%M:%S"),"timeZone":"UTC"}
    return {"schedules":[address],"startTime":dt(start),"endTime":dt(end),"availabilityViewInterval":5}

def classify(response,address):
    # availabilityView is the only calendar content used. Graph may include
    # subjects and times in scheduleItems: never inspect, log or forward them.
    address=mailbox(address)
    if (type(response)!=dict or "@odata.nextLink" in response or "error" in response
            or type(response.get("value"))!=list or len(response["value"])!=1):
        raise ValueError("Unexpected provider response scope")
    row=response["value"][0]
    if (type(row)!=dict or row.get("error") is not None or mailbox(row.get("scheduleId"))!=address
            or type(row.get("availabilityView"))!=str or row["availabilityView"] not in ("0","1","2","3")):
        raise ValueError("Unexpected provider availability")
    # Graph defines 0 = free/working elsewhere; tentative, busy and OOF are
    # conservatively busy. This is a five-minute look-ahead, not exact event state.
    return "free" if row["availabilityView"]=="0" else "busy"

def graph_request(token,payload,context):
    request=urllib.request.Request(GRAPH_URL,method="POST",
        data=json.dumps(payload,separators=(",",":")).encode("ascii"),
        headers={"Authorization":"Bearer "+token,"Content-Type":"application/json","Accept":"application/json",
                 "Prefer":'outlook.timezone="UTC"'})
    return send_json(request,context)

def sync(token,address,pbx_token,origin,pbx_context,provider=graph_request,transport=request_json,
         clock=lambda:datetime.now(timezone.utc)):
    url=pbx_endpoint(origin)
    if not TOKEN.fullmatch(token) or not PBX_TOKEN.fullmatch(pbx_token):raise ValueError("Invalid credential format")
    address=mailbox(address)
    started=clock()
    status="clear";provider_ok=False
    try:
        result=provider(token,query(address,started),ssl.create_default_context())
        status=classify(result,address)
        elapsed=(clock()-started).total_seconds()
        if not 0<=elapsed<=30:raise ValueError("Stale provider response")
        provider_ok=True
    except FAILURES:
        status="clear"
    return publish(url,pbx_token,status,provider_ok,pbx_context,transport)

def poll(token_file,address,pbx_token,origin,pbx_context,count=1,provider=graph_request,
         transport=request_json,sleep=time.sleep,clock=lambda:datetime.now(timezone.utc)):
    url=pbx_endpoint(origin)
    address=mailbox(address)
    if not PBX_TOKEN.fullmatch(pbx_token) or type(count)!=int or not 1<=count<=120:
        raise ValueError("Invalid polling scope")
    for index in range(count):
        if index:sleep(60)
        try:token=credential(token_file,TOKEN,16386)
        except FAILURES:return publish(url,pbx_token,"clear",False,pbx_context,transport)
        result=sync(token,address,pbx_token,origin,pbx_context,provider,transport,clock)
        if result["exit_code"]!=0:return result
    return result

def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--graph-access-token-file",required=True)
    parser.add_argument("--mailbox-file",required=True,help="Protected approved SMTP address file")
    parser.add_argument("--pbx-token-file",required=True)
    parser.add_argument("--pbx-ca-file",required=True)
    parser.add_argument("--pbx-origin",default="https://127.0.0.1:8445")
    parser.add_argument("--poll-count",type=int,default=1)
    args=parser.parse_args(argv)
    try:
        address=mailbox(protected(args.mailbox_file,320))
        token=credential(args.pbx_token_file,PBX_TOKEN,64)
        context=ssl.create_default_context(cafile=args.pbx_ca_file)
        result=poll(args.graph_access_token_file,address,token,args.pbx_origin,context,args.poll_count)
    except FAILURES:
        result={"result":"invalid-local-configuration","exit_code":1}
    print(json.dumps(result,separators=(",",":")))
    return result["exit_code"]

if __name__=="__main__":raise SystemExit(main())
