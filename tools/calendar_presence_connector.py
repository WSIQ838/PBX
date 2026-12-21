"""One-shot Google Calendar FreeBusy -> local HTTPS PBX calendar status.

Requires operator-approved, separately refreshed Google OAuth access token and
one scoped PBX calendar capability. No OAuth consent automation, proxy,
redirect, calendar event download, credentials in arguments/logs, or daemon.
"""
from __future__ import annotations

import argparse
from datetime import datetime,timezone,timedelta
import json
from pathlib import Path
import re
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request

GOOGLE_URL="https://www.googleapis.com/calendar/v3/freeBusy"
PBX_PATH="/api/calendar-presence"
PBX_TOKEN=re.compile(r"pbxcal_[A-Za-z0-9_-]{43}")
ACCESS_TOKEN=re.compile(r"[A-Za-z0-9._~+/=-]{16,4096}")
MAX_RESPONSE=65536


def secret(path,pattern):
    path=Path(path)
    if path.is_symlink() or not path.is_file():raise ValueError("Secret must be a protected regular file")
    with path.open("rb") as f:raw=f.read(4099)
    if len(raw)>4098:raise ValueError("Secret file is too large")
    value=raw.decode("ascii").rstrip("\r\n")
    if not pattern.fullmatch(value):raise ValueError("Invalid secret format")
    return value


def pbx_endpoint(value):
    u=urllib.parse.urlsplit(value)
    # The default PBX HTTPS management listener is deliberately loopback-only.
    # Do not accept arbitrary destinations, paths, credentials, queries, or redirects.
    if u.scheme!="https" or u.hostname!="127.0.0.1" or u.username or u.password or u.path not in ("","/") or u.query or u.fragment:
        raise ValueError("PBX origin must be local HTTPS on 127.0.0.1")
    port=u.port or 443
    if not 1<=port<=65535 or u.netloc not in ("127.0.0.1",f"127.0.0.1:{port}"):
        raise ValueError("Invalid local HTTPS port")
    return f"https://127.0.0.1:{port}"+PBX_PATH


def timestamp(value):
    if not isinstance(value,str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|[+-]\d{2}:\d{2})",value):
        raise ValueError("Invalid provider timestamp")
    dt=datetime.fromisoformat(value.replace("Z","+00:00"))
    if dt.tzinfo is None:raise ValueError("Provider timestamp needs an offset")
    return dt.astimezone(timezone.utc)


def utc(dt):return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00","Z")


def provider_query(now):
    start=now.replace(microsecond=0)-timedelta(seconds=1)
    end=start+timedelta(seconds=61)
    return start,end,{"timeMin":utc(start),"timeMax":utc(end),"timeZone":"UTC","items":[{"id":"primary"}]}


def classify(response,start,end,now):
    if (type(response)!=dict or timestamp(response.get("timeMin"))!=start or timestamp(response.get("timeMax"))!=end
        or response.get("groups",{})!={} or type(response.get("calendars"))!=dict or len(response["calendars"])!=1):
        raise ValueError("Unexpected provider response scope")
    # The provider may identify the primary calendar by its underlying ID.
    # Read only its single free/busy entry; never publish or print its key.
    row=next(iter(response["calendars"].values()))
    if type(row)!=dict or row.get("errors",[])!=[] or type(row.get("busy"))!=list or len(row["busy"])>500:
        raise ValueError("Provider calendar unavailable")
    busy=False
    for period in row["busy"]:
        if type(period)!=dict or set(period)!={"start","end"}:raise ValueError("Unexpected busy period")
        a,b=timestamp(period["start"]),timestamp(period["end"])
        if b<=a or b<=start or a>=end:raise ValueError("Invalid busy interval")
        if a<=now<b:busy=True
    return "busy" if busy else "free"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        raise urllib.error.HTTPError(args[0].full_url,403,"Redirect refused",{},None)


def request_json(url,token,payload,context):
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect(),
                                       urllib.request.HTTPSHandler(context=context))
    request=urllib.request.Request(url,method="POST",data=json.dumps(payload,separators=(",",":")).encode("ascii"),
        headers={"Authorization":"Bearer "+token,"Content-Type":"application/json","Accept":"application/json"})
    with opener.open(request,timeout=8) as response:
        if response.status!=200 or response.geturl()!=url:raise ValueError("Unexpected HTTP response")
        raw=response.read(MAX_RESPONSE+1)
    if len(raw)>MAX_RESPONSE:raise ValueError("Oversized provider response")
    def pairs(items):
        result={}
        for k,v in items:
            if k in result:raise ValueError("Duplicate response key")
            result[k]=v
        return result
    return json.loads(raw,object_pairs_hook=pairs)


def sync(google_token,pbx_token,origin,pbx_context,transport=request_json,now=None):
    url=pbx_endpoint(origin)
    if not ACCESS_TOKEN.fullmatch(google_token) or not PBX_TOKEN.fullmatch(pbx_token):raise ValueError("Invalid credential format")
    now=datetime.now(timezone.utc) if now is None else now
    start,end,query=provider_query(now)
    status="clear";provider_ok=False
    try:
        response=transport(GOOGLE_URL,google_token,query,ssl.create_default_context())
        status=classify(response,start,end,now);provider_ok=True
    except (OSError,ValueError,KeyError,TypeError,OverflowError,RecursionError):
        # Never claim a free calendar on failed or incomplete provider data.
        pass
    try:
        result=transport(url,pbx_token,{"status":status,"ttl_seconds":120},pbx_context)
        if result!={"accepted":True}:raise ValueError("Unexpected PBX response")
    except (OSError,ValueError,KeyError,TypeError,OverflowError,RecursionError):
        return {"result":"pbx-publication-failed","exit_code":3}
    return {"result":"published" if provider_ok else "provider-unavailable-cleared","exit_code":0 if provider_ok else 2}


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--google-access-token-file",required=True)
    parser.add_argument("--pbx-token-file",required=True)
    parser.add_argument("--pbx-ca-file",required=True,help="Trusted PBX HTTPS certificate or CA bundle")
    parser.add_argument("--pbx-origin",default="https://127.0.0.1:8445")
    args=parser.parse_args(argv)
    try:
        google=secret(args.google_access_token_file,ACCESS_TOKEN)
        pbx=secret(args.pbx_token_file,PBX_TOKEN)
        context=ssl.create_default_context(cafile=args.pbx_ca_file)
        result=sync(google,pbx,args.pbx_origin,context)
    except (OSError,ValueError,TypeError,UnicodeError):
        result={"result":"invalid-local-configuration","exit_code":1}
    print(json.dumps(result,separators=(",",":")))
    return result["exit_code"]

if __name__=="__main__":raise SystemExit(main())
