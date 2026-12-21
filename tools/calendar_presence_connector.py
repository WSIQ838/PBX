"""One-shot Google Calendar FreeBusy -> local HTTPS PBX calendar status.

Requires an operator-approved delegated Google OAuth grant and one scoped PBX
calendar capability. Supports existing access-token files or in-memory token
refresh during a bounded polling run. No OAuth consent automation, proxy,
redirect, calendar event download, or credentials in arguments/logs.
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
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

GOOGLE_URL="https://www.googleapis.com/calendar/v3/freeBusy"
TOKEN_URL="https://oauth2.googleapis.com/token"
FREEBUSY_SCOPE="https://www.googleapis.com/auth/calendar.freebusy"
CLIENT_ID=re.compile(r"[A-Za-z0-9_-]{8,250}\.apps\.googleusercontent\.com")
PBX_PATH="/api/calendar-presence"
PBX_TOKEN=re.compile(r"pbxcal_[A-Za-z0-9_-]{43}")
ACCESS_TOKEN=re.compile(r"[A-Za-z0-9._~+/=-]{16,4096}")
MAX_RESPONSE=65536
FAILURES=(OSError,ValueError,KeyError,TypeError,OverflowError,RecursionError)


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


def decode_json(raw):
    def pairs(items):
        result={}
        for k,v in items:
            if k in result:raise ValueError("Duplicate JSON key")
            result[k]=v
        return result
    return json.loads(raw,object_pairs_hook=pairs)


def send_json(request,context):
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect(),
                                       urllib.request.HTTPSHandler(context=context))
    with opener.open(request,timeout=8) as response:
        if response.status!=200 or response.geturl()!=request.full_url:raise ValueError("Unexpected HTTP response")
        raw=response.read(MAX_RESPONSE+1)
    if len(raw)>MAX_RESPONSE:raise ValueError("Oversized provider response")
    return decode_json(raw)


def request_json(url,token,payload,context):
    request=urllib.request.Request(url,method="POST",data=json.dumps(payload,separators=(",",":")).encode("ascii"),
        headers={"Authorization":"Bearer "+token,"Content-Type":"application/json","Accept":"application/json"})
    return send_json(request,context)


def refresh_config(path):
    path=Path(path)
    if path.is_symlink() or not path.is_file():raise ValueError("Refresh config must be a protected regular file")
    with path.open("rb") as f:
        st=os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or (os.name!="nt" and (st.st_uid!=os.getuid() or st.st_mode&0o077)):
            raise ValueError("Refresh config must be owner-only")
        raw=f.read(16385)
    if len(raw)>16384:raise ValueError("Oversized refresh config")
    return validate_refresh_config(decode_json(raw))


def validate_refresh_config(config):
    if type(config)!=dict or set(config)!={"client_id","client_secret","refresh_token","scope"}:
        raise ValueError("Unexpected refresh config")
    if (not all(type(value)==str for value in config.values())
        or not CLIENT_ID.fullmatch(config["client_id"])
        or not ACCESS_TOKEN.fullmatch(config["client_secret"])
        or not ACCESS_TOKEN.fullmatch(config["refresh_token"])
        or config["scope"]!=FREEBUSY_SCOPE):
        raise ValueError("Invalid refresh credentials or consent scope")
    return config


def refresh_request(config,context):
    config=validate_refresh_config(config)
    payload={k:config[k] for k in ("client_id","client_secret","refresh_token")}
    payload["grant_type"]="refresh_token"
    request=urllib.request.Request(TOKEN_URL,method="POST",
        data=urllib.parse.urlencode(payload).encode("ascii"),
        headers={"Content-Type":"application/x-www-form-urlencoded","Accept":"application/json"})
    return send_json(request,context)


def access_grant(response):
    if (type(response)!=dict or set(response)-{"access_token","expires_in","scope","token_type"}
        or response.get("token_type")!="Bearer" or response.get("scope")!=FREEBUSY_SCOPE
        or type(response.get("access_token"))!=str or not ACCESS_TOKEN.fullmatch(response["access_token"])
        or type(response.get("expires_in"))!=int or not 120<=response["expires_in"]<=7200):
        raise ValueError("Unexpected refresh grant")
    return response["access_token"],response["expires_in"]


def publish(url,pbx_token,status,provider_ok,pbx_context,transport):
    try:
        result=transport(url,pbx_token,{"status":status,"ttl_seconds":120},pbx_context)
        if result!={"accepted":True}:raise ValueError("Unexpected PBX response")
    except FAILURES:
        return {"result":"pbx-publication-failed","exit_code":3}
    return {"result":"published" if provider_ok else "provider-unavailable-cleared","exit_code":0 if provider_ok else 2}


def sync(google_token,pbx_token,origin,pbx_context,transport=request_json,now=None):
    url=pbx_endpoint(origin)
    if not ACCESS_TOKEN.fullmatch(google_token) or not PBX_TOKEN.fullmatch(pbx_token):raise ValueError("Invalid credential format")
    now=datetime.now(timezone.utc) if now is None else now
    start,end,query=provider_query(now)
    status="clear";provider_ok=False
    try:
        response=transport(GOOGLE_URL,google_token,query,ssl.create_default_context())
        status=classify(response,start,end,now);provider_ok=True
    except FAILURES:
        # Never claim a free calendar on failed or incomplete provider data.
        pass
    return publish(url,pbx_token,status,provider_ok,pbx_context,transport)


def poll_refresh(config,pbx_token,origin,pbx_context,count=1,transport=request_json,
                 refresh=refresh_request,clock=time.monotonic,sleep=time.sleep,now=None):
    # A fixed bounded session keeps access tokens only in RAM. The monotonic
    # clock bounds token reuse independently of wall-clock jumps.
    config=validate_refresh_config(config)
    url=pbx_endpoint(origin)
    if not PBX_TOKEN.fullmatch(pbx_token) or type(count)!=int or not 1<=count<=120:
        raise ValueError("Invalid polling scope")
    google_token=None;expiry=0
    for i in range(count):
        if i:sleep(60)
        if google_token is None or clock()>=expiry-90:
            try:
                started=clock()
                google_token,seconds=access_grant(refresh(config,ssl.create_default_context()))
                expiry=started+seconds
                if clock()>=expiry-30:raise ValueError("Refresh grant already stale")
            except FAILURES:
                return publish(url,pbx_token,"clear",False,pbx_context,transport)
        result=sync(google_token,pbx_token,origin,pbx_context,transport,now=now)
        if result["exit_code"]!=0:
            # Stop on revocation, permission errors, network errors or PBX
            # refusal rather than retrying an uncertain credential in a loop.
            return result
    return result


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    google=parser.add_mutually_exclusive_group(required=True)
    google.add_argument("--google-access-token-file")
    google.add_argument("--google-refresh-config-file")
    parser.add_argument("--poll-count",type=int,default=1,help="1–120 refresh-mode polls, 60 seconds apart")
    parser.add_argument("--pbx-token-file",required=True)
    parser.add_argument("--pbx-ca-file",required=True,help="Trusted PBX HTTPS certificate or CA bundle")
    parser.add_argument("--pbx-origin",default="https://127.0.0.1:8445")
    args=parser.parse_args(argv)
    try:
        pbx=secret(args.pbx_token_file,PBX_TOKEN)
        context=ssl.create_default_context(cafile=args.pbx_ca_file)
        if args.google_refresh_config_file:
            result=poll_refresh(refresh_config(args.google_refresh_config_file),pbx,args.pbx_origin,context,args.poll_count)
        else:
            if args.poll_count!=1:raise ValueError("Polling requires refresh mode")
            result=sync(secret(args.google_access_token_file,ACCESS_TOKEN),pbx,args.pbx_origin,context)
    except (OSError,ValueError,TypeError,UnicodeError,RecursionError):
        result={"result":"invalid-local-configuration","exit_code":1}
    print(json.dumps(result,separators=(",",":")))
    return result["exit_code"]

if __name__=="__main__":raise SystemExit(main())
