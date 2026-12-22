"""Publish one aggregate branch observation over an operator-managed TLS tunnel.

The branch initiates the connection; no remote command, SIP credential,
extension list, project name, address or raw Asterisk output is sent.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import ssl
import stat
import subprocess
import urllib.error
import urllib.parse
import urllib.request

from branch_health import PROJECT, expected_numbers, probe
from branch_apply import DockerGateway, verify_current
from branch_lifecycle import Lifecycle

TOKEN = re.compile(r"pbxbranch_[A-Za-z0-9_-]{43}")
MAX_RESPONSE=1024
FIELDS=("expected_phones","upstream_registered","desk_contacts","active_channels","active_calls")


def endpoint(origin):
    u=urllib.parse.urlsplit(origin)
    # The central remote-phone overlay intentionally binds admin to loopback.
    # The only permitted remote path is an independently configured private
    # TCP tunnel to that endpoint; no public or arbitrary origin is accepted.
    if (u.scheme!="https" or u.hostname!="127.0.0.1" or u.username is not None
            or u.password is not None or not u.port or not 1024<=u.port<=65535
            or u.path not in ("","/") or u.query or u.fragment
            or u.netloc!=f"127.0.0.1:{u.port}"):
        raise ValueError("Use exact local forwarded HTTPS origin")
    return f"https://127.0.0.1:{u.port}/api/branch-fleet/publish"


def read_secret(path):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as stream:
        info=os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid()
                or info.st_mode&0o077 or not 53<=info.st_size<=128):
            raise ValueError("Protected owner-only branch credential file required")
        raw=stream.read(129)
    secret=raw.decode("ascii").strip()
    if not TOKEN.fullmatch(secret):raise ValueError("Invalid branch credential")
    return secret


def payload(report):
    if type(report) is not dict or set(report)!={"timestamp_utc","project","status","issues",*FIELDS}:
        raise ValueError("Unexpected probe report")
    timestamp=datetime.fromisoformat(report["timestamp_utc"])
    if timestamp.tzinfo!=timezone.utc:raise ValueError("UTC observation required")
    values={key:report[key] for key in FIELDS}
    expected=values["expected_phones"]
    if type(expected) is not int or not 1<=expected<=25:raise ValueError("Invalid scope count")
    for field in ("upstream_registered","desk_contacts"):
        value=values[field]
        if value is not None and (type(value) is not int or not 0<=value<=expected):
            raise ValueError("Invalid registration count")
    for field in ("active_channels","active_calls"):
        value=values[field]
        if value is not None and (type(value) is not int or not 0<=value<=1000000):
            raise ValueError("Invalid call count")
    channels,calls=values["active_channels"],values["active_calls"]
    if (channels is None)!=(calls is None) or (calls is not None and calls>channels):raise ValueError("Incomplete channel count")
    counts=[values[k] for k in FIELDS[1:]]
    derived="unavailable" if None in counts else ("healthy" if counts[:2]==[expected,expected] else "degraded")
    if report["status"]!=derived:raise ValueError("Inconsistent probe status")
    return {"sampled_at":int(timestamp.timestamp()),**values}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


def send(origin,ca_file,secret,body):
    url=endpoint(origin)
    ca=Path(ca_file)
    if ca.is_symlink() or not ca.is_file() or not 1<=ca.stat().st_size<=256*1024:
        raise ValueError("Explicit local trust bundle required")
    context=ssl.create_default_context(cafile=str(ca))
    context.minimum_version=ssl.TLSVersion.TLSv1_2
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                      urllib.request.HTTPSHandler(context=context),NoRedirect())
    request=urllib.request.Request(url,data=json.dumps(body,separators=(",",":")).encode("ascii"),
                                   headers={"Authorization":"Bearer "+secret,"Content-Type":"application/json"},
                                   method="POST")
    with opener.open(request,timeout=10) as response:
        raw=response.read(MAX_RESPONSE+1)
        if response.status!=200 or len(raw)>MAX_RESPONSE or json.loads(raw)!={"accepted":True}:
            raise ValueError("Unexpected fleet response")


def deployment_probe(project,values,root,tls_dir):
    scope=expected_numbers(values)
    if not PROJECT.fullmatch(project):raise ValueError("Invalid project")
    # Explicit mode: a failed boot verification publishes unavailable, clearing
    # the previous receipt instead of implying the selected snapshot is running.
    report={"timestamp_utc":datetime.now(timezone.utc).isoformat(),"project":project,
            "status":"unavailable","issues":[],"expected_phones":len(scope),
            **{key:None for key in FIELDS[1:]}}
    try:
        result=verify_current(Lifecycle(root),DockerGateway(project,tls_dir),expected_scope=scope)
        if (result["status"]!="startup-verified" or result["running_engine_verified"] is not True
                or not re.fullmatch(r"[a-f0-9]{32}",result["snapshot"])
                or type(result["generation"]) is not int or not 1<=result["generation"]<2**31
                or result["expected_phones"]!=len(scope) or any(result[k] is None for k in FIELDS)):
            raise ValueError("Invalid deployment evidence")
        counts={k:result[k] for k in FIELDS}
        status="healthy" if counts["upstream_registered"]==counts["desk_contacts"]==len(scope) else "degraded"
        candidate={**report,**counts,"status":status}
        body=payload(candidate)
        body["deployment"]={"snapshot":result["snapshot"],"generation":result["generation"]}
        return candidate,0 if status=="healthy" else 1,body
    except (OSError,ValueError,TypeError,KeyError,OverflowError,subprocess.SubprocessError,RecursionError):
        report["timestamp_utc"]=datetime.now(timezone.utc).isoformat()
        return report,2,payload(report)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin",required=True,help="Explicit forwarded origin, e.g. https://127.0.0.1:18445")
    parser.add_argument("--ca-file",required=True)
    parser.add_argument("--credential-file",required=True)
    parser.add_argument("--project",default="pbx-branch")
    parser.add_argument("--extensions",nargs="+",required=True)
    parser.add_argument("--lifecycle-root",help="Opt in to local startup verification")
    parser.add_argument("--tls-dir",help="Gateway TLS mount directory; required with lifecycle root")
    args=parser.parse_args(argv)
    try:
        endpoint(args.origin)
        secret=read_secret(args.credential_file)
        if bool(args.lifecycle_root)!=bool(args.tls_dir):raise ValueError("Both deployment options are required")
        if args.lifecycle_root:
            report,code,body=deployment_probe(args.project,args.extensions,args.lifecycle_root,args.tls_dir)
        else:
            report,code=probe(args.project,args.extensions)
            body=payload(report)
    except (OSError,ValueError,TypeError,OverflowError):
        print(json.dumps({"published":False,"status":"local-configuration-refused"}))
        return 3
    try:
        send(args.origin,args.ca_file,secret,body)
    except (OSError,ValueError,TypeError,urllib.error.URLError):
        # No upstream response text, endpoint, credential or traceback.
        print(json.dumps({"published":False,"status":"publication-refused"}))
        return 3
    print(json.dumps({"published":True,"status":report["status"]}))
    return code


if __name__=="__main__":raise SystemExit(main())
