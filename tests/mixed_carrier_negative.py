"""Disposable mixed CI: send two syntactically valid INVITEs that must be denied.
Every destination is explicitly loopback; the allowed-source alias is confined
to this container's network namespace. Never run against a deployed PBX.
"""
import base64
import os
import re
import secrets
import socket
import ssl
import struct

ALIAS = "192.0.0.9"
HOST = "pbx-carrier-fixture.test"
if (os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("PBX_MIXED_FIXTURE") != "1"
    or socket.gethostbyname(HOST) != "127.0.0.1"):
    raise SystemExit("Refusing to run outside isolated mixed fixture")

def exact(sock, count):
    data = b""
    while len(data) < count:
        part = sock.recv(count-len(data))
        if not part:
            raise RuntimeError("unexpected transport close")
        data += part
    return data

def headers(sock):
    data = b""
    while not data.endswith(b"\r\n\r\n"):
        data += exact(sock, 1)
        if len(data) > 16384:
            raise RuntimeError("oversize headers")
    return data

def ws_send(sock, data, opcode=1):
    mask = secrets.token_bytes(4)
    n = len(data)
    assert n < 65536
    prefix = bytes([0x80 | opcode,0x80 | n]) if n < 126 else bytes([0x80 | opcode,0xfe])+struct.pack("!H", n)
    sock.sendall(prefix+mask+bytes(v^mask[i%4] for i,v in enumerate(data)))

def ws_recv(sock):
    while True:
        first,second = exact(sock,2)
        if second&128 or not first&128:
            raise RuntimeError("unexpected WebSocket framing")
        n=second&127
        if n==126:n=struct.unpack("!H",exact(sock,2))[0]
        elif n==127:n=struct.unpack("!Q",exact(sock,8))[0]
        if n>16384:raise RuntimeError("oversize response")
        data=exact(sock,n)
        opcode=first&15
        if opcode==9:
            ws_send(sock,data,10)
            continue
        if opcode not in (1,2):raise RuntimeError("unexpected WebSocket response")
        return data

def sip_recv(sock):
    data=headers(sock)
    match=re.search(rb"(?im)^Content-Length:\s*([0-9]+)\r?$",data)
    n=int(match[1]) if match else 0
    if n>16384:raise RuntimeError("oversize SIP body")
    return data+exact(sock,n)

def attempt(websocket):
    source=ALIAS if websocket else "127.0.0.1"
    port=8089 if websocket else 5061
    proto="WSS" if websocket else "TLS"
    uri=f"{'sip' if websocket else 'sips'}:+12025550101@{HOST}:{port}"
    ctx=ssl.create_default_context(cafile="/run/pbx-tls/sip.crt")
    with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as raw:
        raw.settimeout(6)
        raw.bind((source,0))
        raw.connect(("127.0.0.1",port))
        local_port=raw.getsockname()[1]
        with ctx.wrap_socket(raw,server_hostname=HOST) as tls:
            if websocket:
                key=base64.b64encode(secrets.token_bytes(16)).decode()
                tls.sendall((f"GET /ws HTTP/1.1\r\nHost: {HOST}:8089\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Protocol: sip\r\nSec-WebSocket-Key: {key}\r\n\r\n").encode())
                response=headers(tls)
                assert b" 101 " in response.split(b"\r\n",1)[0]
                assert b"sec-websocket-protocol: sip" in response.lower()
            branch="z9hG4bK"+secrets.token_hex(8)
            tag=secrets.token_hex(8)
            call_id=secrets.token_hex(12)+"@carrier-fixture.test"
            from_header=f"<sip:fixture@carrier-fixture.test>;tag={tag}"
            to_header=f"<{uri}>"
            via=f"SIP/2.0/{proto} {source}:{local_port};branch={branch};rport"
            contact=f"<{'sip' if websocket else 'sips'}:fixture@{source}:{local_port};transport={'ws' if websocket else 'tls'}>"
            key=base64.b64encode(secrets.token_bytes(30)).decode()
            body=(f"v=0\r\no=fixture 10 10 IN IP4 {source}\r\ns=fixture\r\nc=IN IP4 {source}\r\nt=0 0\r\n"
                  f"m=audio 11030 RTP/SAVP 0\r\na=rtpmap:0 PCMU/8000\r\n"
                  f"a=crypto:1 AES_CM_128_HMAC_SHA1_80 inline:{key}\r\na=sendrecv\r\n").encode()
            def message(method,to,payload=b""):
                head=[f"{method} {uri} SIP/2.0",f"Via: {via}",f"From: {from_header}",f"To: {to}",
                      f"Call-ID: {call_id}",f"CSeq: 1 {method}","Max-Forwards: 70",f"Contact: {contact}"]
                if payload:head.append("Content-Type: application/sdp")
                head.extend([f"Content-Length: {len(payload)}","",""])
                return "\r\n".join(head).encode()+payload
            def send(data):
                if websocket:ws_send(tls,data)
                else:tls.sendall(data)
            send(message("INVITE",to_header,body))
            for _ in range(8):
                response=ws_recv(tls) if websocket else sip_recv(tls)
                status=re.match(rb"SIP/2.0 ([1-6][0-9]{2})",response)
                if not status:continue
                code=int(status[1])
                if code<200:continue
                # Asterisk's Hangup(21) maps call rejection to Forbidden /
                # Decline. Do not count malformed INVITE or SDP as success.
                allowed=(403,603) if websocket else (401,403,407,603)
                if code not in allowed:
                    raise AssertionError(f"unexpected {proto} ingress response: {code}")
                to=re.search(rb"(?im)^To:\s*([^\r\n]+)",response)
                if to:send(message("ACK",to[1].decode()))
                return code
            raise RuntimeError("SIP rejection not observed")

if __name__=="__main__":
    for wrong_listener in (False,True):
        status=attempt(wrong_listener)
        print(("Allowlisted WSS wrong-listener" if wrong_listener else "Unapproved-source TLS")+" INVITE denied:",status)
