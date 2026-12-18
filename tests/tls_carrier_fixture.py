"""Disposable CI-only TLS SIP OPTIONS peer. Never sends SIP to other machines."""
import os
import socket
import ssl
import time
from pathlib import Path

if os.environ.get("PBX_TLS_FIXTURE")!="1":
    raise SystemExit("CI fixture explicitly disabled")
ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
ctx.minimum_version=ssl.TLSVersion.TLSv1_2
ctx.load_cert_chain("/run/pbx-test/peer.crt","/run/pbx-test/peer.key")
deadline=time.monotonic()+110
with socket.socket() as listener:
    listener.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
    listener.bind(("127.0.0.1",5062))
    listener.listen(4)
    listener.settimeout(2)
    while time.monotonic()<deadline:
        try:raw,_=listener.accept()
        except TimeoutError:continue
        with raw:
            raw.settimeout(5)
            try:
                with ctx.wrap_socket(raw,server_side=True) as peer:
                    data=b""
                    while b"\r\n\r\n" not in data and len(data)<16384:
                        part=peer.recv(4096)
                        if not part:break
                        data+=part
                    # PJSIP can prepend CRLF keepalive.
                    head=data.lstrip(b"\r\n").split(b"\r\n\r\n",1)[0].decode("ascii")
                    lines=head.split("\r\n")
                    if not lines[0].startswith("OPTIONS "):continue
                    fields={}
                    for line in lines[1:]:
                        key,sep,value=line.partition(":")
                        if sep:fields.setdefault(key.lower(),[]).append(value.strip())
                    if not all(k in fields for k in ("via","from","to","call-id","cseq")):continue
                    to=fields["to"][0]
                    if ";tag=" not in to:to+=";tag=pbx-fixture"
                    response=["SIP/2.0 200 OK",*("Via: "+v for v in fields["via"]),"From: "+fields["from"][0],"To: "+to,
                              "Call-ID: "+fields["call-id"][0],"CSeq: "+fields["cseq"][0],"Contact: <sips:carrier-fixture.test:5062>","Allow: OPTIONS","Content-Length: 0","",""]
                    peer.sendall("\r\n".join(response).encode("ascii"))
                    Path("/tmp/pbx-tls-options-ok").touch()
                    # Keep the verified TLS transport alive while CI checks the native
                    # contact state. Closing immediately can mark it unavailable.
                    time.sleep(25)
                    break
            except (OSError,UnicodeError):continue
if not Path("/tmp/pbx-tls-options-ok").exists():
    raise SystemExit("fixture did not receive TLS OPTIONS")
