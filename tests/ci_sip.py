"""Disposable SIP digest registration, synthetic RTP echo and two-endpoint direct call check.

Run only inside the dedicated GitHub Actions admin container with a unique
project name. Never accepts arbitrary hosts, numbers, trunks or credentials.
"""
import hashlib
from concurrent.futures import ThreadPoolExecutor
import ipaddress
import io
import wave
import json
import urllib.request
import os
import re
import secrets
import socket
import struct
import time

LAB_NET=ipaddress.ip_network("172.29.88.0/24")


def check_fixture():
    if (os.environ.get("GITHUB_ACTIONS")!="true" or os.environ.get("PBX_DISPOSABLE_SIP")!="1"
        or not re.fullmatch(r"pbx-ci-sip-[0-9]+-[0-9]+",os.environ.get("COMPOSE_PROJECT_NAME",""))):
        raise SystemExit("Refusing to run outside the dedicated SIP CI lab")
    password=os.environ.get("PBX_CI_SIP_PASSWORD","")
    if not re.fullmatch(r"[a-f0-9]{48}",password):
        raise SystemExit("Expected an ephemeral CI extension secret")
    second=os.environ.get("PBX_CI_SIP_SECOND_PASSWORD","")
    if not re.fullmatch(r"[a-f0-9]{48}",second) or second==password:
        raise SystemExit("Expected a separate ephemeral CI extension secret")
    third=os.environ.get("PBX_CI_SIP_SUPERVISOR_PASSWORD","")
    if not re.fullmatch(r"[a-f0-9]{48}",third) or third in (password,second):
        raise SystemExit("Expected a distinct ephemeral CI supervisor secret")
    host=socket.gethostbyname("asterisk")
    if ipaddress.ip_address(host) not in LAB_NET:
        raise SystemExit("Engine is not in the isolated test subnet")
    return host,password,second,third


def parse(message):
    head,_,body=message.decode("utf-8",errors="strict").partition("\r\n\r\n")
    lines=head.split("\r\n")
    status=re.fullmatch(r"SIP/2.0 ([0-9]{3}) .+",lines[0])
    if not status:return None
    headers={}
    for line in lines[1:]:
        key,sep,value=line.partition(":")
        if sep:headers.setdefault(key.lower(),value.strip())
    return int(status[1]),headers,body


def parse_request(message):
    head,_,body=message.decode("utf-8",errors="strict").partition("\r\n\r\n")
    lines=head.split("\r\n")
    request=re.fullmatch(r"([A-Z]+) (sip:[^ ]+) SIP/2.0",lines[0])
    if not request:return None
    headers={}
    for line in lines[1:]:
        key,sep,value=line.partition(":")
        if sep:headers.setdefault(key.lower(),value.strip())
    if not {"via","from","to","call-id","cseq"}<=headers.keys():
        raise ValueError("Incomplete SIP request")
    if int(headers.get("content-length","0"))!=len(body.encode("utf-8")):
        raise ValueError("SIP request body length mismatch")
    return request[1],request[2],headers,body

def negotiated_media(sdp,host):
    media=re.search(r"(?m)^m=audio ([0-9]+) RTP/AVP ([0-9 ]+)\r?$",sdp)
    addr=re.search(r"(?m)^c=IN IP4 ([0-9.]+)\r?$",sdp)
    if not media or not addr or addr[1]!=host or "0" not in media[2].split():
        raise ValueError("Unexpected negotiated RTP address or codec")
    port=int(media[1])
    if not 10000<=port<=10200:raise ValueError("RTP port outside the isolated engine range")
    return (host,port)

def auth(challenge,username,password,method,uri):
    if not challenge.lower().startswith("digest "):raise ValueError("Expected SIP digest authentication")
    items={}
    for key,quoted,plain in re.findall(r'(\w+)\s*=\s*(?:"([^"]*)"|([^,\s]+))',challenge[7:]):
        items[key.lower()]=quoted or plain
    realm,nonce=items["realm"],items["nonce"]
    algorithm=items.get("algorithm","MD5").upper()
    hashfn={"MD5":hashlib.md5,"SHA-256":hashlib.sha256}.get(algorithm)
    if not hashfn:raise ValueError("Unsupported SIP challenge algorithm")
    def h(value):return hashfn(value.encode("utf-8")).hexdigest()
    ha1=h(f"{username}:{realm}:{password}");ha2=h(f"{method}:{uri}")
    params=[f'username="{username}"',f'realm="{realm}"',f'nonce="{nonce}"',f'uri="{uri}"',f'algorithm={algorithm}']
    if "qop" in items:
        if "auth" not in items["qop"].split(","):raise ValueError("Expected digest auth qop")
        cnonce=secrets.token_hex(16);nc="00000001"
        response=h(f"{ha1}:{nonce}:{nc}:{cnonce}:auth:{ha2}")
        params.extend(["qop=auth",f"nc={nc}",f'cnonce="{cnonce}"'])
    else:response=h(f"{ha1}:{nonce}:{ha2}")
    if "opaque" in items:params.append(f'opaque="{items["opaque"]}"')
    params.append(f'response="{response}"')
    return "Digest "+", ".join(params)


class TestUA:
    def __init__(self,host,password,user="101"):
        if user not in ("101","102","103","104","105","106","107"):raise ValueError("Fixture extensions only")
        self.host,self.password=host,password
        self.peer=(host,5060)
        self.signal=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
        self.signal.connect(self.peer)
        self.local,self.port=self.signal.getsockname()
        if ipaddress.ip_address(self.local) not in LAB_NET:raise ValueError("UA is not on the CI bridge")
        self.rtp=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
        self.rtp.bind((self.local,0))
        self.user=user
        self.event_pt=None
        self.ssrc=secrets.randbits(32)
        self.rtp_seq=0
        self.rtp_timestamp=0
        self.address=f"sip:{self.user}@{self.host}"
        self.contact=f"<sip:{self.user}@{self.local}:{self.port}>"
        self.tag=secrets.token_hex(8)
        self.callid=secrets.token_hex(12)+"@pbx-ci"
        self.signal.settimeout(0.5)

    @staticmethod
    def branch():return "z9hG4bK"+secrets.token_hex(12)

    def send(self,method,uri,cseq,branch,to=None,authorization=None,body="",extra=()):
        headers=[f"{method} {uri} SIP/2.0",f"Via: SIP/2.0/UDP {self.local}:{self.port};branch={branch};rport",
                 "Max-Forwards: 70",f"From: <{self.address}>;tag={self.tag}",
                 f"To: {to or '<'+self.address+'>'}",f"Call-ID: {self.callid}",
                 f"CSeq: {cseq} {method}",f"Contact: {self.contact}","User-Agent: PBX-CI-Synthetic"]
        if authorization:headers.append("Authorization: "+authorization)
        if body:headers.append("Content-Type: application/sdp")
        headers.extend(extra)
        data=body.encode("ascii")
        headers.append(f"Content-Length: {len(data)}")
        packet=("\r\n".join(headers)+"\r\n\r\n").encode("ascii")+data
        self.signal.send(packet)
        return packet

    def final(self,cseq,method,packet=None):
        deadline=time.monotonic()+8
        retransmit=time.monotonic()+0.75
        while time.monotonic()<deadline:
            try:message=self.signal.recv(32768)
            except socket.timeout:
                if packet is not None and time.monotonic()>=retransmit:
                    self.signal.send(packet);retransmit=time.monotonic()+1.0
                continue
            response=parse(message)
            if not response:
                req=parse_request(message)
                if req:self.handle_auxiliary(req)
                continue
            code,headers,body=response
            if headers.get("call-id")!=self.callid or headers.get("cseq","").upper()!=f"{cseq} {method}":continue
            if code<200:
                packet=None
                continue
            return code,headers,body
        raise RuntimeError(f"Timed out waiting for final {method} response")

    def handle_auxiliary(self,request):
        if request[0]=="OPTIONS":self.response(200,"OK",request[2],secrets.token_hex(8))

    def register_result(self,expires=60):
        self.callid=secrets.token_hex(12)+"@pbx-ci"
        uri="sip:"+self.host
        p=self.send("REGISTER",uri,1,self.branch(),extra=(f"Expires: {expires}",))
        code,h,_=self.final(1,"REGISTER",p)
        if code!=401:raise RuntimeError(f"Expected REGISTER challenge, got {code}")
        digest=auth(h["www-authenticate"],self.user,self.password,"REGISTER",uri)
        p=self.send("REGISTER",uri,2,self.branch(),authorization=digest,extra=(f"Expires: {expires}",))
        code,_,_=self.final(2,"REGISTER",p)
        return code

    def register(self,expires=60):
        code=self.register_result(expires)
        if code!=200:raise RuntimeError(f"Authenticated REGISTER failed: {code}")

    def offer(self):
        return "\r\n".join(["v=0",f"o=pbxci 1 1 IN IP4 {self.local}","s=PBX synthetic",
                         f"c=IN IP4 {self.local}","t=0 0",f"m=audio {self.rtp.getsockname()[1]} RTP/AVP 0 101",
                         "a=rtpmap:0 PCMU/8000","a=rtpmap:101 telephone-event/8000","a=fmtp:101 0-16","a=ptime:20","a=sendrecv",""])

    def start_call(self,target,expect_rejected=False):
        if target not in ("*43","*8","102","103","105","107","701","721","201","202","204","210","211","*49102","*51211*102","*52211*102","*53211*102"):raise ValueError("Fixture route only")
        self.callid=secrets.token_hex(12)+"@pbx-ci";self.tag=secrets.token_hex(8);self.active_target=target
        uri=f"sip:{target}@{self.host}"
        destination=f"<{uri}>"
        sdp=self.offer()
        branch=self.branch()
        p=self.send("INVITE",uri,1,branch,to=destination,body=sdp)
        code,h,_=self.final(1,"INVITE",p)
        if code!=401:raise RuntimeError(f"Expected INVITE challenge, got {code}")
        self.send("ACK",uri,1,branch,to=h["to"])
        digest=auth(h["www-authenticate"],self.user,self.password,"INVITE",uri)
        branch=self.branch()
        p=self.send("INVITE",uri,2,branch,to=destination,authorization=digest,body=sdp)
        code,h,body=self.final(2,"INVITE",p)
        if expect_rejected:
            if target not in ("701","721","*8","201","202","204") or code!=(403 if target in ("*8","201","202","204") else 404):
                raise RuntimeError(f"Expected denied fixture feature route, got {code}")
            self.send("ACK",uri,2,branch,to=h["to"])
            return
        if code!=200:raise RuntimeError(f"Authenticated internal INVITE failed: {code}")
        contact=h["contact"]
        match=re.search(r"<([^>]+)>",contact)
        remote=match[1] if match else contact
        if not remote.startswith("sip:") or any(c in remote for c in "\r\n"):
            raise ValueError("Invalid remote SIP contact")
        self.send("ACK",remote,2,self.branch(),to=h["to"])
        self.rtp.connect(negotiated_media(body,self.host));self.rtp.setblocking(False)
        event=re.search(r"(?mi)^a=rtpmap:([0-9]+) telephone-event/8000\r?$",body)
        self.event_pt=int(event[1]) if event else None
        return remote,h["to"]

    def pcm(self,payload):
        self.rtp_seq=(self.rtp_seq+1)%65536
        self.rtp_timestamp=(self.rtp_timestamp+160)%2**32
        self.rtp.send(struct.pack("!BBHII",0x80,0,self.rtp_seq,self.rtp_timestamp,self.ssrc)+payload)

    def consent_digit(self,digit):
        if digit not in (1,2) or self.event_pt is None or not 96<=self.event_pt<=127:
            raise ValueError("A negotiated synthetic consent digit is required")
        # Establish RTP sequence/source and let the short synthetic notice finish.
        for _ in range(110):
            self.pcm(bytes([0xff])*160);time.sleep(.02)
        event_ts=self.rtp_timestamp+160
        for i,duration in enumerate((160,320,480,640,800,960,960,960)):
            self.rtp_seq=(self.rtp_seq+1)%65536
            payload=struct.pack("!BBH",digit,0x80|10 if i>=5 else 10,duration)
            header=struct.pack("!BBHII",0x80,(0x80 if i==0 else 0)|self.event_pt,self.rtp_seq,event_ts,self.ssrc)
            self.rtp.send(header+payload);time.sleep(.02)
        self.rtp_timestamp=event_ts+960
        for _ in range(10):
            self.pcm(bytes([0xff])*160);time.sleep(.02)

    def feature_digits(self,digits):
        if (digits not in ("#1","*2","103","#72") and not (digits in ("135790#","246810#") and getattr(self,"active_target",None)=="201" and self.user in ("101","102","104"))) or self.event_pt is None or not 96<=self.event_pt<=127:
            raise ValueError("Only negotiated synthetic feature sequences are allowed")
        for index,digit in enumerate(digits):
            event=11 if digit=="#" else 10 if digit=="*" else int(digit)
            for _ in range(5):
                self.pcm(bytes([0xff])*160);time.sleep(.02)
            event_ts=(self.rtp_timestamp+160)%2**32
            for i,duration in enumerate((160,320,480,640,800,960,960,960)):
                self.rtp_seq=(self.rtp_seq+1)%65536
                payload=struct.pack("!BBH",event,0x80|10 if i>=5 else 10,duration)
                header=struct.pack("!BBHII",0x80,(0x80 if i==0 else 0)|self.event_pt,self.rtp_seq,event_ts,self.ssrc)
                try:self.rtp.send(header+payload)
                except ConnectionRefusedError:
                    # A successful blind transfer can close the transferor's
                    # RTP socket immediately after the final end marker.
                    # Never mask an error before the final digit has ended.
                    if digits=="103" and index==len(digits)-1 and i>=6:return
                    raise
                time.sleep(.02)
            self.rtp_timestamp=(event_ts+960)%2**32
            for _ in range(5):
                try:self.pcm(bytes([0xff])*160)
                except ConnectionRefusedError:
                    if digits=="103" and index==len(digits)-1:return
                    raise
                time.sleep(.02)

    def pump_dialog(self,dialog,tag):
        """Answer native re-INVITEs/OPTIONS during feature bridge transitions."""
        self.signal.setblocking(False)
        try:
            while True:
                try:message=self.signal.recv(32768)
                except BlockingIOError:break
                request=parse_request(message)
                if not request:continue
                method,_,headers,body=request
                if method=="OPTIONS":
                    self.response(200,"OK",headers,secrets.token_hex(8))
                elif headers["call-id"]==dialog and method in ("INVITE","UPDATE"):
                    if body:
                        self.rtp.connect(negotiated_media(body,self.host))
                    self.response(200,"OK",headers,tag,self.offer() if body else "")
                elif headers["call-id"]==dialog and method=="BYE":
                    self.response(200,"OK",headers,tag)
                    raise RuntimeError("Fixture dialog disconnected before expected media")
        finally:self.signal.settimeout(.5)

    def end_call(self,remote,to):
        p=self.send("BYE",remote,3,self.branch(),to=to)
        code,headers,_=self.final(3,"BYE",p)
        if code==401:
            digest=auth(headers["www-authenticate"],self.user,self.password,"BYE",remote)
            p=self.send("BYE",remote,4,self.branch(),to=to,authorization=digest)
            code,_,_=self.final(4,"BYE",p)
        if code!=200:raise RuntimeError(f"Internal BYE failed: {code}")

    def echo(self):
        remote,to=self.start_call("*43")
        try:
            payload=bytes([0xff,0xef,0xdf,0xcf,0xbf,0xcf,0xdf,0xef])*20
            ssrc=secrets.randbits(32);received=0
            for seq in range(1,61):
                header=struct.pack("!BBHII",0x80,0,seq,seq*160,ssrc)
                self.rtp.send(header+payload)
                time.sleep(.02)
                while True:
                    try:frame=self.rtp.recv(4096)
                    except BlockingIOError:break
                    if len(frame)>=12 and frame[0]>>6==2 and frame[1]&0x7f==0 and frame[12:]==payload:received+=1
            if received<3:raise RuntimeError(f"Insufficient matching synthetic RTP echo frames: {received}")
            print(f"Internal echo returned {received} matching PCMU payloads")
        finally:self.end_call(remote,to)

    def response(self,code,reason,headers,tag,body=""):
        to=headers["to"]
        if ";tag=" not in to:to+=";tag="+tag
        lines=[f"SIP/2.0 {code} {reason}","Via: "+headers["via"],"From: "+headers["from"],
               "To: "+to,"Call-ID: "+headers["call-id"],"CSeq: "+headers["cseq"],"Contact: "+self.contact]
        if body:lines.append("Content-Type: application/sdp")
        lines.append(f"Content-Length: {len(body.encode('ascii'))}")
        packet=("\r\n".join(lines)+"\r\n\r\n"+body).encode("ascii")
        self.signal.send(packet)
        return packet

    def answer(self,timeout=12):
        if self.user not in ("102","103","104","105","106","107") or not (timeout==12 or (self.user=="106" and timeout==45)):raise ValueError("Only designated fixture extensions answer")
        deadline=time.monotonic()+timeout;dialog=None;tag=secrets.token_hex(8);reply=None
        while time.monotonic()<deadline:
            try:message=self.signal.recv(32768)
            except socket.timeout:
                if reply:self.signal.send(reply)
                continue
            request=parse_request(message)
            if not request:continue
            method,uri,h,body=request
            if method=="OPTIONS":self.response(200,"OK",h,secrets.token_hex(8));continue
            if method=="INVITE" and dialog is None:
                if not uri.startswith(f"sip:{self.user}@"):raise RuntimeError("Unexpected incoming fixture extension")
                dialog=h["call-id"]
                contact=re.search(r"<([^>]+)>",h.get("contact",""))
                self.incoming_remote=contact[1] if contact else h.get("contact","")
                self.incoming_to=h["from"]
                self.incoming_dialog=dialog
                self.incoming_tag=tag
                self.rtp.connect(negotiated_media(body,self.host));self.rtp.setblocking(False)
                event=re.search(r"(?mi)^a=rtpmap:([0-9]+) telephone-event/8000\r?$",body)
                self.event_pt=int(event[1]) if event else None
                self.response(180,"Ringing",h,tag)
                reply=self.response(200,"OK",h,tag,self.offer())
            elif h["call-id"]==dialog and method=="INVITE" and reply:
                self.signal.send(reply)
            elif h["call-id"]==dialog and method=="ACK":
                return dialog,tag
        raise RuntimeError("Synthetic callee did not receive dialog ACK")

    def ring_until_cancel(self,ready):
        """One fixed fixture phone rings but intentionally does not answer."""
        if self.user!="102":raise ValueError("Only fixture 102 may ring unanswered")
        deadline=time.monotonic()+15
        dialog=None;invite=None;tag=secrets.token_hex(8)
        while time.monotonic()<deadline:
            try:message=self.signal.recv(32768)
            except socket.timeout:continue
            request=parse_request(message)
            if not request:continue
            method,uri,h,body=request
            if method=="OPTIONS":self.response(200,"OK",h,secrets.token_hex(8));continue
            if method=="INVITE" and uri.startswith("sip:102@") and (dialog is None or dialog==h["call-id"]):
                dialog=h["call-id"];invite=h
                self.response(180,"Ringing",h,tag);ready.set()
            elif method=="CANCEL" and h["call-id"]==dialog:
                self.response(200,"OK",h,tag)
                self.response(487,"Request Terminated",invite,tag)
                return
        raise RuntimeError("Ringing fixture did not receive cancellation")

    def end_incoming(self):
        remote=self.incoming_remote
        if not re.fullmatch(r"sip:[A-Za-z0-9_.+~-]+@"+re.escape(self.host)+r"(?::5060)?(?:;[A-Za-z0-9_=.-]+)?",remote):
            raise ValueError("Unexpected inbound Contact in synthetic dialog")
        self.callid=self.incoming_dialog
        self.tag=self.incoming_tag
        self.end_call(remote,self.incoming_to)

    def answer_bye(self,dialog,tag):
        deadline=time.monotonic()+8
        while time.monotonic()<deadline:
            try:msg=self.signal.recv(32768)
            except socket.timeout:continue
            request=parse_request(msg)
            if not request:continue
            method,_,h,_=request
            if method=="OPTIONS":self.response(200,"OK",h,secrets.token_hex(8));continue
            if method in ("INVITE","UPDATE") and h["call-id"]==dialog:
                if request[3]:self.rtp.connect(negotiated_media(request[3],self.host))
                self.response(200,"OK",h,tag,self.offer() if request[3] else "");continue
            if method=="BYE" and h["call-id"]==dialog:
                self.response(200,"OK",h,tag)
                return
        raise RuntimeError("Synthetic callee did not receive BYE")

    def close(self):
        self.signal.close();self.rtp.close()


def paired_media(caller,callee,dialogs=None,expect_isolated=False,expect_muted_callee=False):
    # Two distinguishable non-speech PCMU payload streams; verify both directions.
    payload_a=bytes([0xff,0xee,0xdd,0xcc])*40
    # Avoid the PCMU negative-zero code 0x7f: a signed-linear media hook
    # may re-encode it as 0xff without changing the audio sample.
    payload_b=bytes([0x7e,0x6e,0x5d,0x4c])*40
    counts=[0,0]
    for seq in range(1,101):
        if dialogs:
            for ua,dialog,tag in dialogs:ua.pump_dialog(dialog,tag)
        for ua,payload in ((caller,payload_a),(callee,payload_b)):
            ua.pcm(payload)
        time.sleep(.02)
        for i,(ua,expected) in enumerate(((caller,payload_b),(callee,payload_a))):
            while True:
                try:frame=ua.rtp.recv(4096)
                except BlockingIOError:break
                if len(frame)>=12 and frame[0]>>6==2 and frame[1]&0x7f==0 and frame[12:]==expected:counts[i]+=1
    if expect_muted_callee:
        if counts[0]!=0 or counts[1]<10:raise RuntimeError(f"Muted callee audio isolation failed: {counts}")
        print(f"Muted conference attendee cannot inject matching audio; received {counts[1]} host frames")
        return
    if expect_isolated:
        if any(counts):raise RuntimeError(f"Waiting participants exchanged matching RTP: {counts}")
        print("Waiting conference participants exchanged no matching synthetic media")
        return
    if min(counts)<10:raise RuntimeError(f"Insufficient matching two-way synthetic RTP frames: {counts}")
    print(f"Direct internal call returned matching PCMU payloads: caller={counts[0]}, callee={counts[1]}")

def direct_call(host,password,second):
    caller=TestUA(host,password,"101");callee=TestUA(host,second,"102")
    try:
        caller.register();callee.register()
        with ThreadPoolExecutor(max_workers=1) as pool:
            answer=pool.submit(callee.answer)
            remote,to=caller.start_call("102")
            dialog,tag=answer.result(timeout=14)
            try:paired_media(caller,callee)
            finally:
                bye=pool.submit(callee.answer_bye,dialog,tag)
                caller.end_call(remote,to)
                bye.result(timeout=10)
        caller.register(expires=0);callee.register(expires=0)
        print("Two authenticated extensions deregistered after internal direct call")
    finally:caller.close();callee.close()

def management(path,body=None):
    token=os.environ["PBX_ADMIN_TOKEN"]
    data=json.dumps(body).encode() if body is not None else None
    request=urllib.request.Request("http://127.0.0.1:8080"+path,data=data,
        headers={"Authorization":"Bearer "+token,"Content-Type":"application/json"})
    with urllib.request.urlopen(request,timeout=5) as response:return json.load(response)


def managed_call(host,password,second):
    config=management("/api/state")["config"]
    if ({e["number"] for e in config["extensions"]}!={"101","102","103"} or
        set(config["active_call_members"])!={"101","102"} or config["trunk"] is not None
        or config["additional_trunks"] or config["inbound"] or config["outbound"]):
        raise RuntimeError("Refusing control outside the disposable direct-call fixture")
    # Wait for the previous call's observation to clear before establishing
    # a new dialog; a still-fresh report of the previous bridge is not new.
    deadline=time.monotonic()+15
    while time.monotonic()<deadline:
        report=management("/api/live-calls")
        if report["status"]=="ready" and report["calls"]==[]:break
        time.sleep(.5)
    else:raise RuntimeError("Prior call observation did not clear")
    caller=TestUA(host,password,"101");callee=TestUA(host,second,"102")
    try:
        caller.register();callee.register()
        with ThreadPoolExecutor(max_workers=2) as pool:
            answer=pool.submit(callee.answer)
            caller.start_call("102")
            dialog,tag=answer.result(timeout=14)
            deadline=time.monotonic()+15
            while time.monotonic()<deadline:
                report=management("/api/live-calls")
                if report["status"]=="ready" and len(report["calls"])==1:break
                time.sleep(.5)
            else:raise RuntimeError("Native direct-call observation did not become ready")
            row=report["calls"][0]
            if (row["from"],row["to"])!=("101","102"):
                raise RuntimeError("Unexpected call in the isolated lab")
            request=management("/api/live-calls/disconnect",{"revision":report["revision"],"call":row["id"]})
            a=pool.submit(caller.answer_bye,caller.callid,caller.tag)
            b=pool.submit(callee.answer_bye,dialog,tag)
            deadline=time.monotonic()+10
            while time.monotonic()<deadline:
                receipt=management("/api/live-calls/receipts/"+request["id"])
                if receipt["status"]=="verified":break
                if receipt["status"]!="submitted":raise RuntimeError("Native control receipt: "+receipt["status"])
                time.sleep(.5)
            else:raise RuntimeError("No verified native control receipt")
            a.result(timeout=10);b.result(timeout=10)
            assert management("/api/live-calls")["calls"]==[]
        caller.register(expires=0);callee.register(expires=0)
        print("Native administrator disconnect verified; both synthetic SIP endpoints received BYE")
    finally:caller.close();callee.close()


# Distinct non-speech reference, with positive and negative values and an
# aperiodic 16-sample pattern. ChanSpy mixes in signed-linear formats and
# may re-encode/attenuate PCMU; exact payload equality is not appropriate.
SPY_PATTERN=bytes([0xda,0x49,0xc5,0xaf,0x7b,0xce,0x38,0x9f,0xee,0x61,0xd2,0xa1,0x53,0xc0,0x2c,0xbc])*10


def pcmu_sample(value):
    v=255-value
    magnitude=(((v&15)<<3)+132)<<((v>>4)&7)
    return 132-magnitude if v&128 else magnitude-132


def spy_signature(body,reference=SPY_PATTERN):
    # Compare the decoded waveform, not the companded bytes, after DC removal.
    # Require >90% positive correlation across an entire 20 ms frame and a
    # nontrivial signal floor. All 16 possible phases are checked so packet
    # alignment does not cause a false negative. Silence/tones cannot match.
    if len(body)!=160:return False
    samples=[pcmu_sample(x) for x in body]
    mean=sum(samples)/160
    samples=[x-mean for x in samples]
    power=sum(x*x for x in samples)
    if power<160*50**2:return False
    ref=[pcmu_sample(x) for x in reference[:16]]
    mean=sum(ref)/16
    ref=[x-mean for x in ref]
    refpower=10*sum(x*x for x in ref)
    sums=[sum(samples[i::16]) for i in range(16)]
    for shift in range(16):
        dot=sum(sums[i]*ref[(i+shift)%16] for i in range(16))
        if dot>0 and dot*dot>.90**2*power*refpower:return True
    return False


def supervised_media(caller,callee,host,supervisor_password,consented):
    supervisor=TestUA(host,supervisor_password,"103")
    supervisor.register()
    try:
        if not consented:
            supervisor.start_call("*51211*102")
            supervisor.answer_bye(supervisor.callid,supervisor.tag)
            print("Supervisor could not attach to declined-consent queue call")
            return
        silence=bytes([0xff])*160
        test_audio=SPY_PATTERN
        diagnostics={}
        def drain(ua,expected):
            matched=0
            while True:
                try:f=ua.rtp.recv(4096)
                except BlockingIOError:return matched
                if len(f)>=12 and f[0]>>6==2:
                    key=(ua.user,f[1]&0x7f,len(f)-12)
                    diagnostics[key]=diagnostics.get(key,0)+1
                    if f[1]&0x7f==0 and spy_signature(f[12:],expected):matched+=1
        def transmit(talker,receivers):
            counts=[0]*len(receivers)
            for i in range(110):
                for ua in (caller,callee,supervisor):
                    ua.pcm(test_audio if ua is talker else silence)
                time.sleep(.02)
                for i,ua in enumerate(receivers):counts[i]+=drain(ua,test_audio)
            return counts
        for code,mode in (("*51211*102","listen"),("*52211*102","whisper"),("*53211*102","barge")):
            remote,to=supervisor.start_call(code)
            try:
                # Establish RTP sourcing and allow the native spy hook to attach.
                for _ in range(280):
                    for ua in (caller,callee,supervisor):ua.pcm(silence)
                    time.sleep(.02)
                    for ua in (caller,callee,supervisor):
                        try:drain(ua,test_audio)
                        except ConnectionRefusedError as exc:raise RuntimeError(f"RTP ended while attaching {mode}: extension {ua.user}") from exc
                if mode=="listen":
                    heard=transmit(caller,(callee,supervisor))
                    if min(heard)<3:raise RuntimeError(f"Supervisor listen did not receive queue RTP: {heard}; packet counts: {diagnostics}")
                    a,b=transmit(supervisor,(caller,callee))
                    if a or b:raise RuntimeError("Listen-only injected test audio")
                else:
                    a,b=transmit(supervisor,(caller,callee))
                    if b<3 or (mode=="whisper" and a) or (mode=="barge" and a<3):
                        raise RuntimeError(f"Unexpected {mode} audio distribution: caller={a}, agent={b}")
                print("Native consented queue "+mode+" audio isolation verified")
            finally:supervisor.end_call(remote,to)
    finally:
        supervisor.register(expires=0);supervisor.close()


def service_call(host,password,second,target,consent=None,supervisor_password=None):
    if target not in ("210","211","*49102") or (target=="211")!=(consent in (1,2)):raise ValueError("only isolated services")
    caller=TestUA(host,password,"101");callee=TestUA(host,second,"102")
    try:
        caller.register();callee.register()
        with ThreadPoolExecutor(max_workers=1) as pool:
            answer=pool.submit(callee.answer)
            remote,to=caller.start_call(target)
            if consent is not None:caller.consent_digit(consent)
            dialog,tag=answer.result(timeout=14)
            try:
                paired_media(caller,callee)
                if supervisor_password is not None:
                    supervised_media(caller,callee,host,supervisor_password,consent==1)
                # Worker samples every three seconds. Both service calls must
                # remain excluded from the opt-in direct-call monitor.
                time.sleep(3.5)
                observed=management("/api/live-calls")
                assert observed["status"]=="ready" and observed["calls"]==[], "Service call must not appear as direct"
            finally:
                bye=pool.submit(callee.answer_bye,dialog,tag)
                caller.end_call(remote,to)
                bye.result(timeout=10)
        caller.register(expires=0);callee.register(expires=0)
    finally:caller.close();callee.close()


def service_validation(host,password,second,third):
    cfg=management("/api/state")["config"]
    if (cfg["trunk"] is not None or cfg["additional_trunks"] or cfg["inbound"] or cfg["outbound"]
        or {e["number"] for e in cfg["extensions"]}!={"101","102","103"}
        or len(cfg["ring_groups"])!=1 or cfg["ring_groups"][0]["number"]!="210"
        or cfg["ring_groups"][0]["members"]!=["102"]
        or not cfg["recording"]["enabled"] or set(cfg["recording"]["members"])!={"101","102"}
        or cfg["recording"]["queue_numbers"]!=["211"]
        or len(cfg["queues"])!=1 or cfg["queues"][0]["number"]!="211" or cfg["queues"][0]["members"]!=["102"]
        or cfg["queues"][0]["supervisors"]!=["103"] or cfg["queues"][0]["supervision_mode"]!="barge"):
        raise RuntimeError("Synthetic service fixture not approved")
    assert management("/api/recordings")["recordings"]==[]
    service_call(host,password,second,"210")
    assert management("/api/recordings")["recordings"]==[]
    print("Synthetic ring group passed two-way RTP and remained outside direct-call controls")
    service_call(host,password,second,"*49102")
    deadline=time.monotonic()+45
    while time.monotonic()<deadline:
        listing=management("/api/recordings")
        if listing["status"]=="recent" and listing["recordings"]:break
        time.sleep(2)
    else:raise RuntimeError("Native MixMonitor recording did not finalize and mirror")
    assert len(listing["recordings"])==1
    row=listing["recordings"][0]
    assert (row["source"],row["destination"])==("101","102")
    req=urllib.request.Request("http://127.0.0.1:8080/api/recordings/"+row["id"],
        headers={"Authorization":"Bearer "+os.environ["PBX_ADMIN_TOKEN"]})
    with urllib.request.urlopen(req,timeout=5) as response:
        raw=response.read(29_000_001)
    assert len(raw)<=29_000_000
    with wave.open(io.BytesIO(raw),"rb") as audio:
        assert (audio.getnchannels(),audio.getsampwidth(),audio.getframerate())==(1,2,8000)
        assert audio.getnframes()>=8000 and any(audio.readframes(audio.getnframes()))
    print("Native recorded internal call produced a nonempty mirrored PCM WAV; ordinary and group calls remained unrecorded")
    service_call(host,password,second,"211",2,third)
    time.sleep(5)
    assert len(management("/api/recordings")["recordings"])==1,"Declined queue call must not record"
    service_call(host,password,second,"211",1,third)
    deadline=time.monotonic()+45
    while time.monotonic()<deadline:
        listing=management("/api/recordings")
        rows=[r for r in listing["recordings"] if (r["source"],r["destination"])==("queue","211")]
        if rows:break
        time.sleep(2)
    else:raise RuntimeError("Consented queue recording did not finalize")
    assert len(rows)==1 and len(listing["recordings"])==2
    req=urllib.request.Request("http://127.0.0.1:8080/api/recordings/"+rows[0]["id"],
        headers={"Authorization":"Bearer "+os.environ["PBX_ADMIN_TOKEN"]})
    with urllib.request.urlopen(req,timeout=5) as response:raw=response.read(29_000_001)
    with wave.open(io.BytesIO(raw),"rb") as recording:
        assert recording.getnframes()>=8000 and any(recording.readframes(recording.getnframes()))
    print("Native declined and consented queue calls passed RTP and recording isolation")


def verify_rotation(host,password,second,third,stage):
    if stage not in ("before","after"):raise RuntimeError("Invalid rotation fixture stage")
    current=(os.environ.get("PBX_CI_SIP_NEW_PASSWORD",""),os.environ.get("PBX_CI_SIP_NEW_SECOND_PASSWORD",""))
    if any(not re.fullmatch(r"[a-f0-9]{48}",v) for v in current) or len(set((*current,password,second,third)))!=5:
        raise RuntimeError("Distinct synthetic rotation secrets required")
    for user,old,new in zip(("101","102"),(password,second),current):
        accepted,rejected=(old,new) if stage=="before" else (new,old)
        ua=TestUA(host,rejected,user)
        try:
            code=ua.register_result()
            if code not in (401,403):raise RuntimeError(f"Unexpected rejected credential REGISTER result: {code}")
        finally:ua.close()
        ua=TestUA(host,accepted,user)
        try:ua.register();ua.register(expires=0)
        finally:ua.close()
    ua=TestUA(host,third,"103")
    try:ua.register();ua.register(expires=0)
    finally:ua.close()
    if stage=="after":direct_call(host,*current)
    print("Native bulk SIP rotation",stage,"verified exact old/new credential acceptance and unchanged third extension")


def main():
    host,password,second,third=check_fixture()
    rotation_stage=os.environ.get("PBX_CI_SIP_ROTATION_STAGE","")
    if rotation_stage:
        verify_rotation(host,password,second,third,rotation_stage);return
    ua=TestUA(host,password)
    try:
        ua.register()
        print("Synthetic extension authenticated and registered")
        ua.echo()
        ua.register(expires=0)
        print("Internal synthetic session ended and registration removed")
    finally:ua.close()
    direct_call(host,password,second)
    managed_call(host,password,second)
    service_validation(host,password,second,third)


if __name__=="__main__":main()
