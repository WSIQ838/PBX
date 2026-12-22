"""Loopback-only mTLS Prometheus exporter for one validated PBX textfile.

No admin API, Docker socket, credentials, arbitrary file paths or call control.
Forward the fixed loopback port through an independently approved private tunnel.
"""
from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, HTTPServer
import os
from pathlib import Path
import re
import ssl
import stat

from health_metrics import IDENTIFIER,STATUS,DEPLOYMENT

MAX_METRICS=32*1024
SCALARS={"pbx_probe_timestamp_seconds","pbx_probe_issue_count","pbx_deployment_known","pbx_call_counts_known","pbx_active_calls","pbx_active_channels"}
LABELS={"pbx_probe_status":("status",STATUS),"pbx_service_ready":("service",None),
        "pbx_deployment_revision":("kind",{"draft","generated","engine"}),
        "pbx_deployment_status":("status",DEPLOYMENT)}
LINE=re.compile(r'(pbx_[a-z_]+)\{project="([a-z0-9_-]+)"(?:,([a-z_]+)="([a-z0-9_-]+)")?\} (0|[1-9][0-9]{0,15})')
COMMENT=re.compile(r'# TYPE (pbx_[a-z_]+) gauge')
HELP="# HELP pbx_probe_timestamp_seconds UTC epoch of last published host probe."


def read_metrics(path):
    path=Path(path)
    before=path.lstat()
    def safe(info):
        return stat.S_ISREG(info.st_mode) and not (getattr(info,"st_file_attributes",0)&getattr(stat,"FILE_ATTRIBUTE_REPARSE_POINT",1024))
    if not safe(before) or not 0<before.st_size<=MAX_METRICS:
        raise ValueError("Expected bounded regular snapshot")
    fd=os.open(path,os.O_RDONLY|getattr(os,"O_NOFOLLOW",0)|getattr(os,"O_NONBLOCK",0)|getattr(os,"O_BINARY",0))
    with os.fdopen(fd,"rb") as stream:
        info=os.fstat(stream.fileno())
        if not safe(info) or (info.st_dev,info.st_ino)!=(before.st_dev,before.st_ino):
            raise ValueError("Snapshot changed")
        raw=stream.read(MAX_METRICS+1)
    if not 0<len(raw)<=MAX_METRICS:raise ValueError("Invalid snapshot length")
    return raw


def validate(raw,project):
    if not IDENTIFIER.fullmatch(project) or not 0<len(raw)<=MAX_METRICS:
        raise ValueError("Invalid exporter scope")
    lines=raw.decode("ascii").splitlines()
    if len(lines)>100:raise ValueError("Too many series")
    series={};types=set();help_seen=False
    for line in lines:
        if line==HELP:
            if help_seen:raise ValueError("Repeated help")
            help_seen=True;continue
        if match:=COMMENT.fullmatch(line):
            name=match[1]
            if name not in SCALARS|LABELS.keys() or name in types:raise ValueError("Unexpected metric type")
            types.add(name);continue
        match=LINE.fullmatch(line)
        if not match:raise ValueError("Unknown metric syntax")
        name,scope,key,label,n=match.groups();number=int(n)
        if scope!=project or number>2**53-1 or name not in types:raise ValueError("Unexpected metric or scope")
        if name in SCALARS:
            if key is not None:raise ValueError("Unexpected labels")
        elif name in LABELS:
            expected,allowed=LABELS[name]
            if key!=expected or (allowed is not None and label not in allowed) or (allowed is None and not IDENTIFIER.fullmatch(label)):
                raise ValueError("Unexpected label value")
        else:raise ValueError("Unknown series")
        slot=(name,label)
        if slot in series:raise ValueError("Repeated series")
        series[slot]=number
    def scalar(name):return series[(name,None)]
    def group(name):return {label:n for (metric,label),n in series.items() if metric==name}
    for name in ("pbx_probe_timestamp_seconds","pbx_probe_issue_count","pbx_deployment_known","pbx_call_counts_known"):
        if (name,None) not in series:raise ValueError("Missing required metrics")
    statuses=group("pbx_probe_status");services=group("pbx_service_ready")
    if set(statuses)!=STATUS or any(v not in (0,1) for v in statuses.values()) or sum(statuses.values())!=1:
        raise ValueError("Invalid probe state")
    if len(services)>64 or any(v not in (0,1) for v in services.values()) or scalar("pbx_probe_issue_count")>70:
        raise ValueError("Invalid service state")
    dk,ck=scalar("pbx_deployment_known"),scalar("pbx_call_counts_known")
    if dk not in (0,1) or ck not in (0,1):raise ValueError("Invalid availability state")
    deployment=group("pbx_deployment_status");revisions=group("pbx_deployment_revision")
    if (dk and (len(deployment)!=1 or list(deployment.values())!=[1])) or (not dk and (deployment or revisions)):
        raise ValueError("Invalid deployment state")
    calls=group("pbx_active_calls");channels=group("pbx_active_channels")
    if (ck and (not calls or not channels)) or (not ck and (calls or channels)):
        raise ValueError("Incomplete call metrics")
    if statuses["healthy"] and (scalar("pbx_probe_issue_count") or not services.get("admin") or not services.get("asterisk")
                or not all(services.values()) or not dk or not ck or not set(deployment)<={"startup-matched","draft-pending"}):
        raise ValueError("Inconsistent healthy metric")
    if not statuses["healthy"] and scalar("pbx_probe_issue_count")==0:raise ValueError("Inconsistent unhealthy metric")
    # Reconstruct instead of serving arbitrary bytes/comments. Preserve stale
    # timestamps intentionally: the independent monitoring rules detect age.
    output=[]
    for name in sorted({metric for metric,label in series}):
        output.append(f"# TYPE {name} gauge")
        for (metric,label),number in sorted(series.items(),key=lambda v:(v[0][0],v[0][1] or "")):
            if metric!=name:continue
            labels=f'project="{project}"'
            if label is not None:labels+=f',{LABELS[name][0]}="{label}"'
            output.append(f"{name}{{{labels}}} {number}")
    return ("\n".join(output)+"\n").encode("ascii")


def snapshot(path,project):
    try:
        data=validate(read_metrics(path),project);good=1
    except (OSError,UnicodeError,ValueError,TypeError):
        data=b"";good=0
    return data+f'# TYPE pbx_exporter_snapshot_valid gauge\npbx_exporter_snapshot_valid{{project="{project}"}} {good}\n'.encode("ascii")


class Handler(BaseHTTPRequestHandler):
    server_version="PBXMetrics"
    sys_version=""
    def log_message(self,*args):pass
    def send_error(self,code,message=None,explain=None):
        self.reply(code,b"Request refused\n")
    def reply(self,code,body):
        self.send_response(code)
        self.send_header("Content-Type","text/plain; version=0.0.4; charset=utf-8")
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Length",str(len(body)))
        self.send_header("Connection","close")
        self.end_headers()
        if self.command!="HEAD":self.wfile.write(body)
        self.close_connection=True
    def do_GET(self):
        if self.path!="/metrics" or self.headers.get("Transfer-Encoding") or self.headers.get("Content-Length","0")!="0":
            self.reply(404,b"Request refused\n");return
        self.reply(200,snapshot(self.server.metrics,self.server.project))


class Exporter(HTTPServer):
    allow_reuse_address=True
    def __init__(self,port,path,project,context):
        self.metrics=Path(path);self.project=project;self.context=context
        if not IDENTIFIER.fullmatch(project) or type(port) is not int or not (port==0 or 1024<=port<=65535):
            raise ValueError("Invalid exporter scope")
        super().__init__(("127.0.0.1",port),Handler)
    def get_request(self):
        connection,address=super().get_request()
        connection.settimeout(3)
        try:return self.context.wrap_socket(connection,server_side=True),address
        except (OSError,ssl.SSLError):
            connection.close();raise
    def handle_error(self,request,client_address):pass


def tls_context(cert,key,client_ca):
    context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version=ssl.TLSVersion.TLSv1_2
    context.verify_mode=ssl.CERT_REQUIRED
    context.load_cert_chain(cert,key)
    context.load_verify_locations(cafile=client_ca)
    return context


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project",required=True)
    parser.add_argument("--snapshot",required=True,type=Path)
    parser.add_argument("--port",type=int,default=9183)
    parser.add_argument("--cert",required=True)
    parser.add_argument("--key",required=True)
    parser.add_argument("--client-ca",required=True)
    args=parser.parse_args(argv)
    try:
        if args.snapshot.suffix!=".prom" or not args.snapshot.is_absolute() or not 1024<=args.port<=65535:raise ValueError()
        with Exporter(args.port,args.snapshot,args.project,tls_context(args.cert,args.key,args.client_ca)) as server:
            print("PBX metrics exporter ready on verified local TLS listener",flush=True)
            server.serve_forever(poll_interval=.5)
    except KeyboardInterrupt:return 0
    except (OSError,ValueError,ssl.SSLError):
        print("PBX metrics exporter unavailable; review protected inputs and local port")
        return 1
    return 0


if __name__=="__main__":raise SystemExit(main())
