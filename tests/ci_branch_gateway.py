"""Disposable two-engine branch gateway acceptance, TLS/SDES on both legs."""
import base64
import concurrent.futures
import json
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import struct
import subprocess
import time
from pylibsrtp import Policy, Session
from ci_sip import auth, parse


def health(expected_code, expected_status, desks, upstream, idle=None):
    result=subprocess.run(["/usr/bin/python3","tools/branch_health.py","--project","pbx-ci-branch","--extensions","101","102"],capture_output=True,text=True,timeout=40)
    report=json.loads(result.stdout)
    assert result.returncode==expected_code and report["status"]==expected_status, report
    assert report["desk_contacts"]==desks and report["upstream_registered"]==upstream, report
    if idle is not None:assert (report["active_channels"]==0)==idle,report
    return report

CORE="10.77.89.1"
VPN="10.77.90.1"
LAN="10.77.91.1"
CLIENT="10.77.91.2"
PORT=5061
CORE_FILES=["-f","compose.yaml","-f","compose.secure.yaml","-f","compose.remote-phone.yaml"]
BRANCH_FILES=["-p","pbx-ci-branch","-f","compose.branch-gateway.yaml"]
if os.getenv("GITHUB_ACTIONS")!="true" or os.getenv("PBX_DISPOSABLE_BRANCH")!="1" or not os.getenv("COMPOSE_PROJECT_NAME","").startswith("pbx-ci-branch-core-"):
    raise SystemExit("Disposable CI only")
config=json.loads(Path("/tmp/pbx-ci-branch-input.json").read_text())
assert (config["core_ip"],config["vpn_ip"],config["lan_ip"])==(CORE,VPN,LAN)
phones={p["number"]:p for p in config["phones"]}
assert set(phones)=={"101","102"} and phones["101"]["allowed_targets"]==["102"] and phones["102"]["allowed_targets"]==["101"]
ctx=ssl.create_default_context(cafile="/tmp/pbx-ci-branch-tls/branch.crt")
ctx.minimum_version=ssl.TLSVersion.TLSv1_2

def cli(files,cmd,service):
    return subprocess.check_output(["docker","compose",*files,"exec","-T",service,"asterisk","-rx",cmd],text=True,timeout=10)

def core(cmd):return cli(CORE_FILES,cmd,"asterisk")
def branch(cmd):return cli(BRANCH_FILES,cmd,"gateway")

def wait(check,seconds=35):
    end=time.monotonic()+seconds
    while time.monotonic()<end:
        if check():return
        time.sleep(1)
    raise AssertionError("Timed out waiting for independent native state")

def request(packet):
    head,_,body=packet.decode("utf-8").partition("\r\n\r\n")
    lines=head.split("\r\n");match=re.fullmatch(r"([A-Z]+) (sips?:[^ ]+) SIP/2.0",lines[0])
    if not match:return None
    h={}
    for line in lines[1:]:
        k,sep,v=line.partition(":")
        if sep:h.setdefault(k.lower(),v.strip())
    return match[1],match[2],h,body

class Desk:
    def __init__(self,n):
        self.n=n;self.password=phones[n]["desk_password"]
        raw=socket.create_connection((LAN,PORT),timeout=5,source_address=(CLIENT,0))
        self.sock=ctx.wrap_socket(raw,server_hostname=LAN);self.sock.settimeout(.4)
        self.local=f"{CLIENT}:{self.sock.getsockname()[1]}";self.contact=f"<sip:{n}@{self.local};transport=tls>"
        self.address=f"sip:{n}@{LAN}";self.buf=b"";self.regid=secrets.token_hex(12);self.regtag=secrets.token_hex(8);self.rcseq=0
        self.media=socket.socket(socket.AF_INET,socket.SOCK_DGRAM);self.media.bind((CLIENT,0))
        self.media.setblocking(False);self.seq=0;self.ssrc=secrets.randbits(32)
    def close(self):self.sock.close();self.media.close()
    def recv(self,seconds=15):
        end=time.monotonic()+seconds
        while time.monotonic()<end:
            self.buf=self.buf.lstrip(b"\r\n")
            head,sep,body=self.buf.partition(b"\r\n\r\n")
            if sep:
                match=re.search(rb"(?im)^Content-Length:\s*(\d+)\s*$",head)
                size=int(match[1]) if match else 0
                if size>32768:raise ValueError("Large SIP frame")
                if len(body)>=size:
                    msg=head+sep+body[:size];self.buf=body[size:];return msg
            try:
                data=self.sock.recv(32768)
                if not data:raise RuntimeError("TLS signaling closed")
                self.buf+=data
                if len(self.buf)>65536:raise ValueError("Large SIP buffer")
            except socket.timeout:pass
        raise RuntimeError("SIP response timed out")
    def send(self,method,uri,cid,tag,seq,to,body="",digest=None,extra=(),via=None):
        via=via or "z9hG4bK"+secrets.token_hex(12)
        lines=[f"{method} {uri} SIP/2.0",f"Via: SIP/2.0/TLS {self.local};branch={via};rport",
               f"From: <{self.address}>;tag={tag}",f"To: {to}",f"Call-ID: {cid}",f"CSeq: {seq} {method}",
               f"Contact: {self.contact}","Max-Forwards: 70","User-Agent: PBX-CI-Branch"]
        if digest:lines.append("Authorization: "+digest)
        if body:lines.append("Content-Type: application/sdp")
        lines.extend(extra);lines.append(f"Content-Length: {len(body.encode('ascii'))}")
        self.sock.sendall(("\r\n".join(lines)+"\r\n\r\n"+body).encode("ascii"))
        return via
    def response(self,h,tag,body=""):
        to=h["to"] if ";tag=" in h["to"] else h["to"]+";tag="+tag
        lines=["SIP/2.0 200 OK","Via: "+h["via"],"From: "+h["from"],"To: "+to,
               "Call-ID: "+h["call-id"],"CSeq: "+h["cseq"],"Contact: "+self.contact]
        if body:lines.append("Content-Type: application/sdp")
        lines.append(f"Content-Length: {len(body.encode('ascii'))}")
        self.sock.sendall(("\r\n".join(lines)+"\r\n\r\n"+body).encode("ascii"))
    def final(self,cid,seq,method):
        end=time.monotonic()+20
        while time.monotonic()<end:
            msg=self.recv()
            result=parse(msg)
            if result and result[1].get("call-id")==cid and result[1].get("cseq","").upper()==f"{seq} {method}" and result[0]>=200:
                return result
            req=request(msg)
            if req and req[0]=="OPTIONS":self.response(req[2],secrets.token_hex(8))
        raise RuntimeError("Missing final SIP response")
    def register(self,expiry=120,wrong=False):
        uri=f"sip:{LAN}:{PORT}";to=f"<{self.address}>"
        self.rcseq+=1
        self.send("REGISTER",uri,self.regid,self.regtag,self.rcseq,to,extra=(f"Expires: {expiry}",))
        code,h,_=self.final(self.regid,self.rcseq,"REGISTER")
        assert code==401,f"Expected desk challenge: {code}"
        self.rcseq+=1
        digest=auth(h["www-authenticate"],self.n,("wrong-"+self.password) if wrong else self.password,"REGISTER",uri)
        self.send("REGISTER",uri,self.regid,self.regtag,self.rcseq,to,digest=digest,extra=(f"Expires: {expiry}",))
        code,_,_=self.final(self.regid,self.rcseq,"REGISTER")
        assert code in ((401,403) if wrong else (200,)),f"Unexpected desk registration result: {code}"
    def offer(self,encrypted=True):
        self.key=secrets.token_bytes(30)
        self.tx=Session(Policy(key=self.key,ssrc_type=Policy.SSRC_ANY_OUTBOUND))
        lines=["v=0",f"o=branchci 1 1 IN IP4 {CLIENT}","s=Synthetic branch",f"c=IN IP4 {CLIENT}","t=0 0",
               f"m=audio {self.media.getsockname()[1]} "+("RTP/SAVP 0" if encrypted else "RTP/AVP 0"),
               "a=rtpmap:0 PCMU/8000","a=ptime:20","a=sendrecv"]
        if encrypted:lines.append("a=crypto:1 AES_CM_128_HMAC_SHA1_80 inline:"+base64.b64encode(self.key).decode())
        return "\r\n".join(lines+[""])
    def negotiate(self,sdp):
        addr=re.search(r"(?m)^c=IN IP4 ([0-9.]+)\r?$",sdp)
        port=re.search(r"(?m)^m=audio ([0-9]+) RTP/SAVP 0(?: |\r?$)",sdp)
        key=re.search(r"(?m)^a=crypto:1 AES_CM_128_HMAC_SHA1_80 inline:([A-Za-z0-9+/=]+)\r?$",sdp)
        assert addr and addr[1]==LAN and port and 10400<=int(port[1])<=10600 and key,"Expected anchored private branch SRTP"
        self.media.connect((LAN,int(port[1])));self.rx=Session(Policy(key=base64.b64decode(key[1],validate=True),ssrc_type=Policy.SSRC_ANY_INBOUND))
    def call(self,target,encrypted=True,denied=None):
        assert target in ("102","103") and self.n=="101"
        cid=secrets.token_hex(12);tag=secrets.token_hex(8);uri=f"sip:{target}@{LAN}:{PORT}";to=f"<{uri}>";sdp=self.offer(encrypted)
        via=self.send("INVITE",uri,cid,tag,1,to,sdp)
        code,h,_=self.final(cid,1,"INVITE");assert code==401
        self.send("ACK",uri,cid,tag,1,h["to"],via=via)
        digest=auth(h["www-authenticate"],self.n,self.password,"INVITE",uri)
        via=self.send("INVITE",uri,cid,tag,2,to,sdp,digest)
        code,h,body=self.final(cid,2,"INVITE")
        if denied:
            assert code==denied,f"Incorrect denied INVITE: {code}"
            self.send("ACK",uri,cid,tag,2,h["to"],via=via);return
        assert code==200,f"Branch internal INVITE failed: {code}"
        remote=re.search(r"<(sips?:[^>]+)>",h["contact"])[1]
        self.send("ACK",remote,cid,tag,2,h["to"]);self.negotiate(body)
        self.dialog=(remote,cid,tag,h["to"])
    def answer(self):
        assert self.n=="102";tag=secrets.token_hex(8);dialog=None
        while True:
            req=request(self.recv())
            if not req:continue
            method,uri,h,sdp=req
            if method=="OPTIONS":self.response(h,secrets.token_hex(8));continue
            if method=="INVITE" and dialog is None:
                assert re.match(r"sips?:102@",uri), "Wrong desk reached"
                answer=self.offer();self.negotiate(sdp);dialog=h["call-id"];self.response(h,tag,answer)
            elif method=="ACK" and h["call-id"]==dialog:
                self.incoming=(dialog,tag);return
    def send_pcm(self,payload):
        self.seq+=1
        plain=struct.pack("!BBHII",0x80,0,self.seq,self.seq*160,self.ssrc)+payload
        cipher=self.tx.protect(plain);assert cipher[12:172]!=payload
        self.media.send(cipher)
    def receive(self,expected):
        count=0
        while True:
            try:p=self.media.recv(4096)
            except BlockingIOError:break
            try:plain=self.rx.unprotect(p)
            except Exception:continue
            if plain[12:]==expected:count+=1
        return count
    def bye(self):
        remote,cid,tag,to=self.dialog
        self.send("BYE",remote,cid,tag,3,to);code,h,_=self.final(cid,3,"BYE")
        if code==401:
            dg=auth(h["www-authenticate"],self.n,self.password,"BYE",remote)
            self.send("BYE",remote,cid,tag,4,to,digest=dg);code,_,_=self.final(cid,4,"BYE")
        assert code==200
    def wait_bye(self):
        cid,tag=self.incoming
        while True:
            req=request(self.recv())
            if req and req[0]=="OPTIONS":self.response(req[2],secrets.token_hex(8))
            elif req and req[0]=="BYE" and req[2]["call-id"]==cid:self.response(req[2],tag);return

def registrations():
    out=branch("pjsip show registrations")
    return all(re.search(r"(?m)^\s*core-reg-"+n+r"/.*\bRegistered\b",out) for n in ("101","102"))

def contacts():
    out=core("pjsip show contacts")
    return all(re.search(r"(?m)^\s*Contact:\s+"+n+r"/",out) for n in ("101","102"))

wait(lambda:registrations() and contacts(),55)
print("Native branch registered two distinct upstream extensions through private TLS")
health(1,"degraded",0,2,idle=True)
bad=Desk("101")
try:bad.register(wrong=True)
finally:bad.close()
a,b=Desk("101"),Desk("102")
try:
    a.register();b.register()
    health(0,"healthy",2,2,idle=True)
    a.call("103",denied=404)
    a.call("102",encrypted=False,denied=488)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        answer=pool.submit(b.answer);a.call("102");answer.result(timeout=12)
        # Both branch legs are encrypted and anchored; core must be bridging
        # the exact two registered extension channels (not locally shortcut).
        channels=core("core show channels concise")
        assert re.search(r"(?m)^PJSIP/101-",channels) and re.search(r"(?m)^PJSIP/102-",channels)
        pa=bytes([0xff,0xee,0xdd,0xcc])*40;pb=bytes([0x7e,0x6e,0x5d,0x4c])*40
        counts=[0,0]
        for _ in range(120):
            a.send_pcm(pa);b.send_pcm(pb);time.sleep(.02)
            counts[0]+=a.receive(pb);counts[1]+=b.receive(pa)
        assert min(counts)>=40,f"Insufficient authenticated end-to-end audio: {counts}"
        health(0,"healthy",2,2,idle=False)
        done=pool.submit(b.wait_bye);a.bye();done.result(timeout=12)
    wait(lambda:"0 active channels" in core("core show channels count") and "0 active channels" in branch("core show channels count"))
    a.register(expiry=0);b.register(expiry=0)
    health(1,"degraded",0,2,idle=True)
    print("Aggregate gateway probe verified absent desks, registered desks, active channels and clean teardown")
    print("Native gateway verified exact central routing, wrong credential/unknown destination/plaintext denial, authenticated SRTP both directions: "+str(counts)+"; both engines clean")
finally:a.close();b.close()
