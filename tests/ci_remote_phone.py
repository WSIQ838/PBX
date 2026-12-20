"""Certificate-verified SIP digest registration through a private published bind.

Disposable host-alias fixture; no real VPN, public connection or carrier calls.
"""
import json,os,re,secrets,socket,ssl,subprocess,time
from pathlib import Path
from ci_sip import auth,parse,parse_request

HOST="10.77.89.1"
PORT=5061
FILES=["-f","compose.yaml","-f","compose.secure.yaml","-f","compose.remote-phone.yaml"]
if (os.getenv("GITHUB_ACTIONS")!="true" or os.getenv("PBX_DISPOSABLE_REMOTE_PHONE")!="1" or
    os.getenv("PBX_VPN_BIND_IP")!=HOST or
    not re.fullmatch(r"pbx-ci-remote-[0-9]+-[0-9]+",os.getenv("COMPOSE_PROJECT_NAME",""))):
    raise SystemExit("Disposable private remote-phone fixture required")
fixture=json.loads(Path("/tmp/pbx-ci-remote-phones.json").read_text())
assert set(fixture)=={"101","102"} and len(set(fixture.values()))==2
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
        while True:
            message=self.recv()
            result=parse(message)
            if result:
                code,headers,_=result
                if headers.get("call-id")==self.callid and headers.get("cseq","").upper()==f"{self.cseq} REGISTER" and code>=200:return code,headers
                continue
            request=parse_request(message)
            if request and request[0]=="OPTIONS":
                headers=request[2]
                to=headers["to"] if ";tag=" in headers["to"] else headers["to"]+";tag="+secrets.token_hex(8)
                response=["SIP/2.0 200 OK","Via: "+headers["via"],"From: "+headers["from"],"To: "+to,
                          "Call-ID: "+headers["call-id"],"CSeq: "+headers["cseq"],"Content-Length: 0","",""]
                self.signal.sendall("\r\n".join(response).encode("ascii"))
    def register(self,expiry=120,wrong=False):
        code,h=self.send_register(expiry)
        assert code==401, f"Expected REGISTER digest challenge, got {code}"
        uri=f"sip:{HOST}:{PORT}"
        digest=auth(h["www-authenticate"],self.user,"wrong-"+self.password if wrong else self.password,"REGISTER",uri)
        code,_=self.send_register(expiry,digest)
        if wrong:assert code in (401,403), f"Wrong credential accepted: {code}"
        else:assert code==200, f"Authenticated TLS REGISTER failed: {code}"

# Wrong certificate identity and non-selected published address must fail.
try:
    with socket.create_connection((HOST,PORT),timeout=4) as raw:
        with context.wrap_socket(raw,server_hostname="wrong.example.invalid"):raise AssertionError("Wrong certificate accepted")
except ssl.SSLCertVerificationError:pass
try:
    with socket.create_connection(("127.0.0.1",PORT),timeout=2):raise AssertionError("SIP exposed on unselected loopback address")
except OSError:pass
bad=TLSUA("101",fixture["101"])
try:bad.register(wrong=True)
finally:bad.close()
assert "No objects found" in native("pjsip show contacts")
clients=[TLSUA(n,fixture[n]) for n in ("101","102")]
try:
    for client in clients:client.register()
    contacts=native("pjsip show contacts")
    for n in ("101","102"):
        assert re.search(r"(?m)^\s*Contact:\s+"+n+r"/",contacts),f"Missing native TLS contact for {n}"
        endpoint=native("pjsip show endpoint "+n)
        assert "transport-tls" in endpoint and re.search(r"media_encryption\s*:\s*sdes",endpoint)
    for client in clients:client.register(expiry=0)
    assert "No objects found" in native("pjsip show contacts")
    print("Private published TLS/SRTP policy verified: wrong certificate/password refused, two digest registrations and deregistrations passed")
finally:
    for client in clients:client.close()
