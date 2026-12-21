"""Disposable CI-only TLS SIP OPTIONS peer. Never sends SIP to other machines."""
from __future__ import annotations
import os
import re
import socket
import ssl
import time
from pathlib import Path

LIMIT=16384

def options_response(head,remote):
    lines=head.decode("ascii").split("\r\n")
    if not lines[0].startswith("OPTIONS "):raise ValueError("Not an OPTIONS request")
    fields={}
    for line in lines[1:]:
        key,sep,value=line.partition(":")
        if sep:fields.setdefault(key.lower(),[]).append(value.strip())
    if not all(k in fields for k in ("via","from","to","call-id","cseq")):
        raise ValueError("Incomplete OPTIONS request")
    if fields.get("content-length",["0"])!=["0"]:raise ValueError("Unexpected body")
    to=fields["to"][0]
    if ";tag=" not in to:to+=";tag=pbx-fixture"
    vias=fields["via"][:]
    vias[0]=re.sub(r";rport(?:=[0-9]+)?(?=;|$)",f";rport={remote[1]}",vias[0],flags=re.I)
    if ";received=" not in vias[0].lower():vias[0]+=f";received={remote[0]}"
    response=["SIP/2.0 200 OK",*("Via: "+v for v in vias),"From: "+fields["from"][0],"To: "+to,
              "Call-ID: "+fields["call-id"][0],"CSeq: "+fields["cseq"][0],
              "Contact: <sips:carrier-fixture.test:5062>","Allow: OPTIONS","Content-Length: 0","",""]
    return "\r\n".join(response).encode("ascii")

def consume(peer,remote,deadline,acknowledge):
    # Real PJSIP may reuse one TLS connection for multiple overlapping
    # qualification transactions. Reply to every complete OPTIONS frame,
    # preserve remaining bytes, and never sleep after the first response.
    data=b"";idle=time.monotonic()+12
    while time.monotonic()<min(deadline,idle):
        try:part=peer.recv(4096)
        except TimeoutError:continue
        if not part:return
        idle=time.monotonic()+12
        data+=part
        while True:
            data=data.lstrip(b"\r\n")
            if len(data)>LIMIT:raise ValueError("SIP fixture message too large")
            head,sep,remaining=data.partition(b"\r\n\r\n")
            if not sep:break
            peer.sendall(options_response(head,remote))
            acknowledge()
            data=remaining

def main():
    if os.environ.get("PBX_TLS_FIXTURE")!="1" or os.environ.get("GITHUB_ACTIONS")!="true":
        raise SystemExit("CI fixture explicitly disabled")
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version=ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain("/run/pbx-test/peer.crt","/run/pbx-test/peer.key")
    deadline=time.monotonic()+110
    marker=Path("/tmp/pbx-tls-options-ok")
    count=0
    def acknowledge():
        nonlocal count
        count+=1
        marker.write_text(str(count))
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
        listener.bind(("127.0.0.1",5062))
        listener.listen(4)
        listener.settimeout(2)
        while time.monotonic()<deadline:
            try:raw,remote=listener.accept()
            except TimeoutError:continue
            with raw:
                raw.settimeout(3)
                try:
                    with ctx.wrap_socket(raw,server_side=True) as peer:
                        consume(peer,remote,deadline,acknowledge)
                except (OSError,UnicodeError,ValueError):continue
    if not count:raise SystemExit("fixture did not receive TLS OPTIONS")

if __name__=="__main__":main()
