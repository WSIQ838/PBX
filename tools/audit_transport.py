"""Private mTLS transfer of signed PBX audit checkpoints to protected staging.

The collector receives only signed documents, never a PBX token or signing key.
It cannot initialize/advance the independent archive, change PBX settings or
return audit contents. Both sides use an independently configured TCP tunnel.
"""
from __future__ import annotations
import argparse
from datetime import datetime,timezone
import hashlib
import http.client
from http.server import HTTPServer
import json
import os
from pathlib import Path
import re
import ssl
import stat
import tempfile
import urllib.parse

from audit_archive import check_fresh,MAX_FILE,canonical,load_public,verify
from audit_checkpoint import INSTANCE,read_document
from health_exporter import Exporter,Handler,tls_context

ROUTE="/v1/checkpoints"
MAX_STAGED=512
NAME=re.compile(r"audit-[a-f0-9]{64}\.json")


def unique(items):
    result={}
    for key,value in items:
        if key in result:raise ValueError("Duplicate signed field")
        result[key]=value
    return result


def verified(raw,key,instance,now=None):
    if not INSTANCE.fullmatch(instance) or not 0<len(raw)<=MAX_FILE:raise ValueError("Invalid checkpoint scope")
    document=json.loads(raw.decode("utf-8"),object_pairs_hook=unique)
    data=verify(document,key,instance)
    check_fresh(data,now or datetime.now(timezone.utc))
    if not data["events"]:raise ValueError("Checkpoint must have audit evidence")
    encoded=canonical(document)
    if len(encoded)>MAX_FILE:raise ValueError("Encoded checkpoint exceeds limit")
    return encoded,hashlib.sha256(encoded).hexdigest()


def protected_directory(directory):
    directory=Path(directory)
    info=directory.lstat()
    if not hasattr(os,"geteuid") or not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.geteuid() or info.st_mode&0o077:
        raise ValueError("Linux owner-only staging directory required")
    return directory


def existing(path,expected):
    info=path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid() or info.st_mode&0o077 or info.st_size!=len(expected):
        raise ValueError("Staged document is unsafe or changed")
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as f:
        current=os.fstat(f.fileno())
        if (current.st_dev,current.st_ino)!=(info.st_dev,info.st_ino) or f.read(MAX_FILE+1)!=expected:
            raise ValueError("Staged document changed")


def stage(directory,raw,key,instance,now=None):
    directory=protected_directory(directory)
    encoded,digest=verified(raw,key,instance,now)
    target=directory/f"audit-{digest}.json"
    if os.path.lexists(target):
        existing(target,encoded);return {"status":"already-staged","sha256":digest}
    # Refuse on a saturated or unexpected spool; never automatically delete
    # signed evidence. The collector operator archives and removes staged copies.
    count=0
    for item in directory.iterdir():
        if not NAME.fullmatch(item.name):raise ValueError("Unexpected staging content")
        count+=1
        if count>=MAX_STAGED:raise ValueError("Staging capacity reached")
        info=item.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid() or info.st_mode&0o077 or not 0<info.st_size<=MAX_FILE:
            raise ValueError("Unsafe staging content")
    tmp=None
    try:
        with tempfile.NamedTemporaryFile(dir=directory,prefix=".incoming-",delete=False) as stream:
            tmp=Path(stream.name);stream.write(encoded);stream.flush();os.fsync(stream.fileno())
        try:os.link(tmp,target,follow_symlinks=False)
        except FileExistsError:
            existing(target,encoded)
            return {"status":"already-staged","sha256":digest}
        fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY)
        try:os.fsync(fd)
        finally:os.close(fd)
        return {"status":"staged","sha256":digest}
    finally:
        if tmp is not None:tmp.unlink(missing_ok=True)


class IntakeHandler(Handler):
    def reply(self,code,body):
        self.send_response(code)
        self.send_header("Content-Type","application/json")
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Length",str(len(body)))
        self.send_header("Connection","close")
        self.end_headers()
        if self.command!="HEAD":self.wfile.write(body)
        self.close_connection=True
    def send_error(self,code,message=None,explain=None):self.reply(code,b'{"status":"rejected"}')
    def do_GET(self):self.send_error(404)
    def do_POST(self):
        if self.path!=ROUTE:self.send_error(404);return
        if (self.headers.get("Content-Type")!="application/json" or self.headers.get("Transfer-Encoding")
            or len(self.headers.get_all("Content-Length",[]))!=1):
            self.send_error(400);return
        length=self.headers["Content-Length"]
        if not re.fullmatch(r"[1-9][0-9]{0,6}",length) or not 0<int(length)<=MAX_FILE:
            self.send_error(413);return
        try:
            raw=self.rfile.read(int(length))
            if len(raw)!=int(length):raise ValueError("Incomplete body")
            result=stage(self.server.directory,raw,self.server.public,self.server.instance)
        except Exception:
            # Never emit signature, event details, raw exceptions or paths.
            self.send_error(400);return
        self.reply(200,canonical(result))


class Intake(Exporter):
    def __init__(self,port,directory,key,instance,context):
        self.directory=protected_directory(directory);self.public=key;self.instance=instance;self.context=context
        if not INSTANCE.fullmatch(instance) or type(port) is not int or not (port==0 or 1024<=port<=65535):
            raise ValueError("Invalid intake scope")
        HTTPServer.__init__(self,("127.0.0.1",port),IntakeHandler)


def endpoint(origin):
    url=urllib.parse.urlsplit(origin)
    if (url.scheme!="https" or url.hostname!="127.0.0.1" or not url.port or not 1024<=url.port<=65535
            or url.netloc!=f"127.0.0.1:{url.port}" or url.path not in ("","/") or url.query or url.fragment):
        raise ValueError("Exact local private forwarded HTTPS origin required")
    return url.port


def send(origin,raw,key,instance,ca,cert,client_key,now=None):
    port=endpoint(origin);encoded,digest=verified(raw,key,instance,now)
    context=ssl.create_default_context(cafile=str(ca));context.minimum_version=ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(str(cert),str(client_key))
    # Direct fixed localhost connection, no redirects or proxy environment.
    conn=http.client.HTTPSConnection("127.0.0.1",port,context=context,timeout=8)
    try:
        conn.request("POST",ROUTE,body=encoded,headers={"Content-Type":"application/json"})
        response=conn.getresponse();content=response.read(1025)
        if response.status!=200 or len(content)>1024:raise ValueError("Intake refused")
        result=json.loads(content,object_pairs_hook=unique)
        if result not in ({"status":"staged","sha256":digest},{"status":"already-staged","sha256":digest}):
            raise ValueError("Invalid intake receipt")
        return result
    finally:conn.close()


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest="command",required=True)
    for name in ("receive","send"):
        p=commands.add_parser(name)
        for arg in ("public","instance","cert","key"):p.add_argument("--"+arg,required=True)
        if name=="receive":
            p.add_argument("--staging",type=Path,required=True);p.add_argument("--client-ca",required=True);p.add_argument("--port",type=int,default=9184)
        else:
            p.add_argument("--origin",required=True);p.add_argument("--checkpoint",type=Path,required=True);p.add_argument("--server-ca",required=True)
    args=parser.parse_args(argv)
    try:
        public=load_public(args.public)
        if args.command=="receive":
            if not 1024<=args.port<=65535:raise ValueError()
            with Intake(args.port,args.staging,public,args.instance,tls_context(args.cert,args.key,args.client_ca)) as server:
                print("PBX signed checkpoint intake ready on private loopback TLS",flush=True)
                server.serve_forever(poll_interval=.5)
        else:
            result=send(args.origin,canonical(read_document(args.checkpoint)),public,args.instance,args.server_ca,args.cert,args.key)
            print(canonical(result).decode("ascii"))
    except KeyboardInterrupt:return 0
    except Exception:
        print('{"status":"audit-transport-refused-or-unconfirmed"}')
        return 1
    return 0

if __name__=="__main__":raise SystemExit(main())
