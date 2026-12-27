"""Certificate-verified SIP digest, mandatory SDES and encrypted echo through a private bind.

Disposable host-alias fixture; no real VPN, public connection or carrier calls.
"""
import base64,json,os,re,secrets,select,socket,ssl,struct,subprocess,sys,time
from pylibsrtp import Policy,Session
from pathlib import Path
from ci_sip import auth,parse,parse_request

MIXED=os.getenv("PBX_DISPOSABLE_MIXED_DESK")=="1"
if MIXED:
    HOST="10.77.88.1"
    PORT=5063
    FILES=["-f","compose.yaml","-f","compose.webrtc.yaml","-f","compose.webrtc-carrier.yaml","-f","compose.webrtc-desk.yaml","-f","compose.mixed-ci.yaml"]
    USERS=("103","104")
    fixture_path="/tmp/pbx-ci-mixed-desks.json"
    valid=(os.getenv("PBX_DISPOSABLE_BROWSER")=="1" and os.getenv("PBX_WEBRTC_MEDIA_IP")==HOST and
           bool(re.fullmatch(r"pbx-ci-webphone-[0-9]+-[0-9]+",os.getenv("COMPOSE_PROJECT_NAME",""))))
else:
    HOST="10.77.89.1"
    PORT=5061
    FILES=["-f","compose.yaml","-f","compose.secure.yaml","-f","compose.remote-phone.yaml"]
    USERS=("101","102")
    fixture_path="/tmp/pbx-ci-remote-phones.json"
    valid=(os.getenv("PBX_DISPOSABLE_REMOTE_PHONE")=="1" and os.getenv("PBX_VPN_BIND_IP")==HOST and
           bool(re.fullmatch(r"pbx-ci-remote-[0-9]+-[0-9]+",os.getenv("COMPOSE_PROJECT_NAME",""))))
if os.getenv("GITHUB_ACTIONS")!="true" or not valid:
    raise SystemExit("Disposable private TLS phone fixture required")
fixture=json.loads(Path(fixture_path).read_text())
assert set(fixture)==set(USERS) and len(set(fixture.values()))==2
assert all(re.fullmatch(r"[a-f0-9]{48}",value) for value in fixture.values())
context=ssl.create_default_context(cafile="tls/sip.crt")
context.minimum_version=ssl.TLSVersion.TLSv1_2

def native(command):
    return subprocess.check_output(["docker","compose",*FILES,"exec","-T","asterisk","asterisk","-rx",command],
                                   text=True,timeout=10)

class TLSUA:
    def __init__(self,user,password):
        self.user,self.password=user,password
        raw=socket.create_connection((HOST,PORT),timeout=4)
        self.signal=context.wrap_socket(raw,server_hostname=HOST)
        self.signal.settimeout(.5)
        self.address=f"sip:{user}@{HOST}"
        local,port=self.signal.getsockname()
        self.local=f"{local}:{port}"
        self.contact=f"<sip:{user}@{self.local};transport=tls>"
        self.buffer=b""
        self.callid=secrets.token_hex(16)+"@pbx-ci-remote"
        self.tag=secrets.token_hex(8);self.cseq=0
    def close(self):self.signal.close()
    def recv(self):
        deadline=time.monotonic()+8
        while time.monotonic()<deadline:
            self.buffer=self.buffer.lstrip(b"\r\n")
            head,sep,body=self.buffer.partition(b"\r\n\r\n")
            if sep:
                match=re.search(rb"(?im)^(?:Content-Length|l):\s*(\d+)\s*$",head)
                n=int(match[1]) if match else 0
                if n>32768:raise RuntimeError("SIP fixture response too large")
                if len(body)>=n:
                    packet=head+sep+body[:n];self.buffer=body[n:];return packet
            try:
                data=self.signal.recv(32768)
                if not data:raise RuntimeError("TLS SIP fixture closed")
                self.buffer+=data
                if len(self.buffer)>65536:raise RuntimeError("Oversized TLS SIP fixture frame")
            except socket.timeout:continue
        raise RuntimeError("Timed out waiting for TLS SIP response")
    def send_register(self,expiry,authorization=None):
        self.cseq+=1
        uri=f"sip:{HOST}:{PORT}"
        lines=[f"REGISTER {uri} SIP/2.0",f"Via: SIP/2.0/TLS {self.local};branch=z9hG4bK{secrets.token_hex(12)};rport",
               f"From: <{self.address}>;tag={self.tag}",f"To: <{self.address}>",f"Call-ID: {self.callid}",
               f"CSeq: {self.cseq} REGISTER",f"Contact: {self.contact}",f"Expires: {expiry}","Max-Forwards: 70",
               "User-Agent: PBX-Remote-Disposable"]
        if authorization:lines.append("Authorization: "+authorization)
        lines.extend(["Content-Length: 0","",""])
        self.signal.sendall("\r\n".join(lines).encode("ascii"))
        code,headers,_=self.final(self.callid,self.cseq,"REGISTER")
        return code,headers
    def auxiliary(self,message):
        request=parse_request(message)
        if request and request[0]=="OPTIONS":
            headers=request[2]
            to=headers["to"] if ";tag=" in headers["to"] else headers["to"]+";tag="+secrets.token_hex(8)
            response=["SIP/2.0 200 OK","Via: "+headers["via"],"From: "+headers["from"],"To: "+to,
                      "Call-ID: "+headers["call-id"],"CSeq: "+headers["cseq"],"Content-Length: 0","",""]
            self.signal.sendall("\r\n".join(response).encode("ascii"))
    def final(self,callid,cseq,method):
        deadline=time.monotonic()+10
        while time.monotonic()<deadline:
            message=self.recv()
            result=parse(message)
            if result:
                code,headers,body=result
                if headers.get("call-id")==callid and headers.get("cseq","").upper()==f"{cseq} {method}" and code>=200:
                    return code,headers,body
            else:self.auxiliary(message)
        raise RuntimeError(f"No final {method} response")
    @staticmethod
    def branch():return "z9hG4bK"+secrets.token_hex(12)
    def dialog_send(self,method,uri,callid,tag,cseq,branch,to,body="",authorization=None):
        lines=[f"{method} {uri} SIP/2.0",f"Via: SIP/2.0/TLS {self.local};branch={branch};rport",
               f"From: <{self.address}>;tag={tag}",f"To: {to}",f"Call-ID: {callid}",
               f"CSeq: {cseq} {method}",f"Contact: {self.contact}","Max-Forwards: 70",
               "User-Agent: PBX-Remote-Disposable"]
        if authorization:lines.append("Authorization: "+authorization)
        if body:lines.append("Content-Type: application/sdp")
        data=body.encode("ascii")
        lines.append(f"Content-Length: {len(data)}")
        self.signal.sendall(("\r\n".join(lines)+"\r\n\r\n").encode("ascii")+data)
    def bye(self,uri,callid,tag,to):
        self.dialog_send("BYE",uri,callid,tag,3,self.branch(),to)
        code,h,_=self.final(callid,3,"BYE")
        if code==401:
            digest=auth(h["www-authenticate"],self.user,self.password,"BYE",uri)
            self.dialog_send("BYE",uri,callid,tag,4,self.branch(),to,authorization=digest)
            code,_,_=self.final(callid,4,"BYE")
        assert code==200,f"Echo BYE failed: {code}"
    def echo(self,encrypted=True,*,browser=False):
        # Fixed internal echo or assigned synthetic browser; no external targets.
        if browser and (not MIXED or self.user!=USERS[0] or not encrypted):
            raise ValueError("Cross-device call must use the isolated mixed fixture")
        callid=secrets.token_hex(16)+"@pbx-ci-remote";tag=secrets.token_hex(8)
        target="101" if browser else "*43"
        uri=f"sip:{target}@{HOST}:{PORT}";to=f"<{uri}>"
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as media:
            media.bind((HOST,0))
            key=secrets.token_bytes(30)
            profile="RTP/SAVP" if encrypted else "RTP/AVP"
            lines=["v=0",f"o=pbxci 1 1 IN IP4 {HOST}","s=PBX synthetic",
                   f"c=IN IP4 {HOST}","t=0 0",f"m=audio {media.getsockname()[1]} {profile} 0",
                   "a=rtpmap:0 PCMU/8000","a=ptime:20","a=sendrecv"]
            if encrypted:lines.append("a=crypto:1 AES_CM_128_HMAC_SHA1_80 inline:"+base64.b64encode(key).decode("ascii"))
            offer="\r\n".join(lines+[""])
            branch=self.branch()
            self.dialog_send("INVITE",uri,callid,tag,1,branch,to,offer)
            code,h,_=self.final(callid,1,"INVITE")
            assert code==401,f"Expected INVITE digest challenge, got {code}"
            self.dialog_send("ACK",uri,callid,tag,1,branch,h["to"])
            digest=auth(h["www-authenticate"],self.user,self.password,"INVITE",uri)
            branch=self.branch()
            self.dialog_send("INVITE",uri,callid,tag,2,branch,to,offer,digest)
            code,h,answer=self.final(callid,2,"INVITE")
            if code>=300:
                self.dialog_send("ACK",uri,callid,tag,2,branch,h["to"])
                assert not encrypted and code==488,f"Unexpected echo offer response: {code}"
                return 0
            assert code==200,f"Expected echo answer, got {code}"
            match=re.search(r"<((?:sip|sips):[^>]+)>",h["contact"])
            assert match and not re.search(r"[\r\n ]",match[1]),"Invalid echo contact"
            # Route dialog requests on the already certificate-verified TLS stream.
            remote=match[1]
            self.dialog_send("ACK",remote,callid,tag,2,self.branch(),h["to"])
            try:
                assert encrypted,"Mandatory SRTP accepted an unsecured offer"
                addr=re.search(r"(?m)^c=IN IP4 ([0-9.]+)\r?$",answer)
                m=re.search(r"(?m)^m=audio ([0-9]+) RTP/SAVP ([0-9 ]+)\r?$",answer)
                crypto=re.search(r"(?m)^a=crypto:1 AES_CM_128_HMAC_SHA1_80 inline:([A-Za-z0-9+/=]+)\r?$",answer)
                assert addr and addr[1]==HOST and m and "0" in m[2].split(),"Wrong advertised secure audio address or codec"
                assert 10000<=int(m[1])<=10200 and crypto,"Wrong secure audio port or crypto suite"
                answer_key=base64.b64decode(crypto[1],validate=True)
                assert len(answer_key)==30,"Unexpected SRTP key size"
                tx=Session(policy=Policy(key=key,ssrc_type=Policy.SSRC_ANY_OUTBOUND))
                rx=Session(policy=Policy(key=answer_key,ssrc_type=Policy.SSRC_ANY_INBOUND))
                media.connect((HOST,int(m[1])));media.setblocking(False)
                ssrc=secrets.randbits(32);frames=set();received=set();authenticated=0;non_silent=0
                def drain():
                    nonlocal authenticated,non_silent
                    while True:
                        try:packet=media.recv(2048)
                        except BlockingIOError:return
                        if len(packet)<12 or packet[1]&127!=0:continue
                        # Authentication must succeed; plaintext or tampered packets fail.
                        decoded=rx.unprotect(packet)
                        assert len(packet)==len(decoded)+10,"Missing SRTP authentication tag"
                        payload=decoded[12:]
                        if browser:
                            authenticated+=1
                            # A real independent microphone signal, not all PCMU silence.
                            if len(payload)>=80 and any(b not in (0xff,0x7f) for b in payload):non_silent+=1
                        elif payload in frames:received.add(payload)
                for seq in range(1,251 if browser else 101):
                    # Distinct, deterministic synthetic mu-law frames; no recorded speech.
                    payload=bytes(32+((seq*7+i*13)%192) for i in range(160))
                    frames.add(payload)
                    plain=struct.pack("!BBHII",0x80,0,seq,seq*160,ssrc)+payload
                    cipher=tx.protect(plain)
                    assert len(cipher)==len(plain)+10 and cipher[12:172]!=payload
                    media.send(cipher);time.sleep(.02);drain()
                deadline=time.monotonic()+1
                while time.monotonic()<deadline:
                    drain();time.sleep(.02)
                if browser:
                    assert authenticated>=30 and non_silent>=20,"Insufficient authenticated browser microphone SRTP"
                    return authenticated
                assert len(received)>=30,f"Insufficient authenticated synthetic echo frames: {len(received)}"
                return len(received)
            finally:self.bye(remote,callid,tag,h["to"])
    def reply(self,code,reason,headers,tag,body=""):
        to=headers["to"] if ";tag=" in headers["to"] else headers["to"]+";tag="+tag
        lines=[f"SIP/2.0 {code} {reason}","Via: "+headers["via"],"From: "+headers["from"],
               "To: "+to,"Call-ID: "+headers["call-id"],"CSeq: "+headers["cseq"],"Contact: "+self.contact]
        if body:lines.append("Content-Type: application/sdp")
        lines.append(f"Content-Length: {len(body.encode('ascii'))}")
        packet=("\r\n".join(lines)+"\r\n\r\n"+body).encode("ascii")
        self.signal.sendall(packet)
        return packet
    def answer_browser(self):
        if not MIXED or self.user!=USERS[1]:raise ValueError("Only isolated synthetic desk 104 may answer")
        tag=secrets.token_hex(8);dialog=None;response=None
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as media:
            media.bind((HOST,0));media.setblocking(False)
            deadline=time.monotonic()+30
            while time.monotonic()<deadline:
                message=self.recv();request=parse_request(message)
                if not request:continue
                method,uri,h,offer=request
                if method=="OPTIONS":self.auxiliary(message);continue
                if method=="INVITE" and dialog is None:
                    assert uri.startswith(f"sip:{self.user}@") and re.search(r"<sips?:101@",h["from"]),"Unexpected direct-call identity"
                    dialog=h["call-id"]
                    addr=re.search(r"(?m)^c=IN IP4 ([0-9.]+)\r?$",offer)
                    m=re.search(r"(?m)^m=audio ([0-9]+) RTP/SAVP ([0-9 ]+)\r?$",offer)
                    crypto=re.search(r"(?m)^a=crypto:([0-9]+) AES_CM_128_HMAC_SHA1_80 inline:([A-Za-z0-9+/=]+)\r?$",offer)
                    assert addr and addr[1]==HOST and m and "0" in m[2].split() and 10000<=int(m[1])<=10200 and crypto,"Invalid mandatory SDES offer"
                    peer_key=base64.b64decode(crypto[2],validate=True)
                    assert len(peer_key)==30
                    key=secrets.token_bytes(30)
                    rx=Session(policy=Policy(key=peer_key,ssrc_type=Policy.SSRC_ANY_INBOUND))
                    tx=Session(policy=Policy(key=key,ssrc_type=Policy.SSRC_ANY_OUTBOUND))
                    media.connect((HOST,int(m[1])))
                    body="\r\n".join(["v=0",f"o=pbxci 1 1 IN IP4 {HOST}","s=PBX synthetic",f"c=IN IP4 {HOST}","t=0 0",
                          f"m=audio {media.getsockname()[1]} RTP/SAVP 0","a=rtpmap:0 PCMU/8000","a=ptime:20","a=sendrecv",
                          f"a=crypto:{crypto[1]} AES_CM_128_HMAC_SHA1_80 inline:"+base64.b64encode(key).decode("ascii"),""])
                    self.reply(180,"Ringing",h,tag)
                    response=self.reply(200,"OK",h,tag,body)
                elif method=="INVITE" and h["call-id"]==dialog and response:self.signal.sendall(response)
                elif method=="ACK" and dialog is not None and h["call-id"]==dialog:break
            else:raise RuntimeError("Synthetic desk did not receive direct-call ACK")
            print("Synthetic desk received direct-call ACK",flush=True)
            ssrc=secrets.randbits(32);sent=0;authenticated=0;non_silent=0;media_closed=False
            deadline=time.monotonic()+25;next_send=time.monotonic();next_report=next_send+2
            while time.monotonic()<deadline:
                now=time.monotonic()
                # Give dialog signaling priority. Asterisk may close its RTP
                # socket before the TLS BYE arrives; this is never evidence
                # of successful teardown without a matching BYE and counters.
                ready=select.select([self.signal]+([] if media_closed else [media]),[],[],.02)[0]
                if self.signal in ready or self.signal.pending() or b"\r\n\r\n" in self.buffer:
                    message=self.recv();request=parse_request(message)
                    if request:
                        method,_,h,_=request
                        if method=="OPTIONS":self.auxiliary(message)
                        elif method=="BYE" and h["call-id"]==dialog:
                            self.reply(200,"OK",h,tag)
                            print(f"Desk reverse BYE sent={sent} received={authenticated} non_silent={non_silent}",flush=True)
                            assert authenticated>=30 and non_silent>=20 and sent>=30,"Insufficient authenticated browser-to-desk audio"
                            return authenticated
                if media in ready:
                    try:packet=media.recv(2048)
                    except BlockingIOError:packet=b""
                    except ConnectionRefusedError:packet=b"";media_closed=True
                    if len(packet)>=12 and packet[1]&127==0:
                        decoded=rx.unprotect(packet)
                        assert len(packet)==len(decoded)+10,"Missing authenticated SRTP audio tag"
                        payload=decoded[12:];authenticated+=1
                        if len(payload)>=80 and any(b not in (0xff,0x7f) for b in payload):non_silent+=1
                if not media_closed and now>=next_send:
                    # An independently sending desk microphone establishes
                    # symmetric RTP even before the remote stream arrives.
                    number=sent+1
                    payload=bytes(32+((number*7+i*13)%192) for i in range(160))
                    plain=struct.pack("!BBHII",0x80,0,number,number*160,ssrc)+payload
                    try:media.send(tx.protect(plain));sent=number
                    except ConnectionRefusedError:media_closed=True
                    next_send=now+.02
                if now>=next_report:
                    print(f"Desk reverse media sent={sent} received={authenticated} non_silent={non_silent}",flush=True)
                    next_report=now+2
            raise RuntimeError("Browser did not clear the direct desk call")

    def register(self,expiry=120,wrong=False):
        code,h=self.send_register(expiry)
        assert code==401, f"Expected REGISTER digest challenge, got {code}"
        uri=f"sip:{HOST}:{PORT}"
        digest=auth(h["www-authenticate"],self.user,"wrong-"+self.password if wrong else self.password,"REGISTER",uri)
        code,_=self.send_register(expiry,digest)
        if wrong:assert code in (401,403), f"Wrong credential accepted: {code}"
        else:assert code==200, f"Authenticated TLS REGISTER failed: {code}"

# The browser orchestrator launches this narrow mode only after native WSS
# registration. The desk uses its own distinct credential and TLS listener.
if sys.argv[1:]==["--call-browser"]:
    if not MIXED:raise SystemExit("Mixed disposable browser/desk fixture required")
    client=TLSUA(USERS[0],fixture[USERS[0]])
    try:
        client.register()
        print("Synthetic desk registered for cross-device call",flush=True)
        contacts=native("pjsip show contacts")
        assert all(re.search(r"(?m)^\s*Contact:\s+"+n+r"/",contacts) for n in (USERS[0],"101")),"Browser and desk must be registered concurrently"
        count=client.echo(browser=True)
        print(f"Desk authenticated {count} independent SRTP microphone frames from browser",flush=True)
        client.register(expiry=0)
    finally:client.close()
    raise SystemExit(0)
if sys.argv[1:]==["--answer-browser"]:
    if not MIXED:raise SystemExit("Mixed disposable browser/desk fixture required")
    client=TLSUA(USERS[1],fixture[USERS[1]])
    try:
        client.register()
        contacts=native("pjsip show contacts")
        assert all(re.search(r"(?m)^\s*Contact:\s+"+n+r"/",contacts) for n in (USERS[1],"101"))
        print("Synthetic desk ready to answer direct browser call",flush=True)
        count=client.answer_browser()
        print(f"Desk verified {count} authenticated SRTP browser microphone frames",flush=True)
        client.register(expiry=0)
        print("Synthetic desk deregistered after direct browser call",flush=True)
    except Exception as exc:
        print(f"Desk reverse fixture failure: {type(exc).__name__}",flush=True)
        raise
    finally:client.close()
    raise SystemExit(0)
if sys.argv[1:]:raise SystemExit("Unexpected fixture arguments")

# Wrong certificate identity and non-selected published address must fail.
try:
    with socket.create_connection((HOST,PORT),timeout=4) as raw:
        with context.wrap_socket(raw,server_hostname="wrong.example.invalid"):raise AssertionError("Wrong certificate accepted")
except ssl.SSLCertVerificationError:pass
try:
    with socket.create_connection(("127.0.0.1",PORT),timeout=2):raise AssertionError("SIP exposed on unselected loopback address")
except OSError:pass
bad=TLSUA(USERS[0],fixture[USERS[0]])
try:bad.register(wrong=True)
finally:bad.close()
assert not any(re.search(r"(?m)^\s*Contact:\s+"+n+r"/",native("pjsip show contacts")) for n in USERS)
clients=[TLSUA(n,fixture[n]) for n in USERS]
try:
    for client in clients:client.register()
    contacts=native("pjsip show contacts")
    for n in USERS:
        assert re.search(r"(?m)^\s*Contact:\s+"+n+r"/",contacts),f"Missing native TLS contact for {n}"
        endpoint=native("pjsip show endpoint "+n)
        assert ("transport-desk-tls" if MIXED else "transport-tls") in endpoint and re.search(r"media_encryption\s*:\s*sdes",endpoint)
    clients[0].echo(encrypted=False)
    echoed=clients[0].echo()
    for attempt in range(10):
        if re.search(r"(?m)^0 active channels",native("core show channels count")):break
        time.sleep(.5)
    else:raise AssertionError("Native echo channel remained after BYE")
    for client in clients:client.register(expiry=0)
    assert not any(re.search(r"(?m)^\s*Contact:\s+"+n+r"/",native("pjsip show contacts")) for n in USERS)
    print("Private published TLS/SRTP policy verified: wrong certificate/password refused, two digest registrations and deregistrations passed; plaintext offer rejected; "+str(echoed)+" authenticated SRTP echo frames; channel removed")
finally:
    for client in clients:client.close()
