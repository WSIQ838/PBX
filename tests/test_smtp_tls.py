"""Real loopback TLS SMTP contract tests; no external delivery or real credentials."""
import base64
from email.message import EmailMessage
from email.parser import BytesParser
from email import policy
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"asterisk"))
from voicemail_mail import relay,smtp_tls_context

USER="synthetic-user"
PASSWORD="synthetic-password"
SENDER="pbx@example.invalid"
RECIPIENT="mailbox@example.invalid"


class SMTPFixture:
    def __init__(self,cert,key,mode):
        self.mode=mode
        self.ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.ctx.load_cert_chain(cert,key)
        self.sock=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
        self.sock.bind(("127.0.0.1",0));self.sock.listen(1);self.sock.settimeout(8)
        self.port=self.sock.getsockname()[1]
        self.commands=[];self.messages=[];self.error=None;self.authenticated=False
        self.thread=Thread(target=self.serve,daemon=True)
    def __enter__(self):self.thread.start();return self
    def __exit__(self,*_):self.thread.join(10);self.sock.close()
    def serve(self):
        conn=None;stream=None
        try:
            conn,_=self.sock.accept();conn.settimeout(8)
            encrypted=self.mode=="implicit"
            if encrypted:conn=self.ctx.wrap_socket(conn,server_side=True)
            stream=conn.makefile("rb")
            def send(line):conn.sendall(line+b"\r\n")
            send(b"220 fixture ESMTP")
            while True:
                raw=stream.readline(65537)
                if not raw:break
                if len(raw)>65536:raise ValueError("long SMTP command")
                line=raw.rstrip(b"\r\n")
                verb=line.split(b" ",1)[0].upper()
                self.commands.append(verb.decode("ascii"))
                if verb in (b"EHLO",b"HELO"):
                    send(b"250-fixture")
                    send(b"250 AUTH PLAIN" if encrypted else b"250 STARTTLS")
                elif verb==b"STARTTLS":
                    if encrypted or self.mode!="starttls":raise ValueError("unexpected TLS")
                    send(b"220 go ahead")
                    stream.close();conn=self.ctx.wrap_socket(conn,server_side=True)
                    stream=conn.makefile("rb");encrypted=True
                elif verb==b"AUTH":
                    if not encrypted:raise ValueError("authentication before TLS")
                    supplied=base64.b64decode(line.split(b" ",2)[2],validate=True)
                    if supplied!=b"\0"+USER.encode()+b"\0"+PASSWORD.encode():raise ValueError("wrong synthetic credentials")
                    self.authenticated=True;send(b"235 authenticated")
                elif verb==b"MAIL":
                    if not encrypted or not self.authenticated or line.lower()!=b"mail from:<"+SENDER.encode()+b">":raise ValueError("unexpected sender")
                    send(b"250 sender accepted")
                elif verb==b"RCPT":
                    if not self.authenticated or line.lower()!=b"rcpt to:<"+RECIPIENT.encode()+b">":raise ValueError("unexpected recipient")
                    send(b"250 recipient accepted")
                elif verb==b"DATA":
                    if not self.authenticated:raise ValueError("untrusted DATA")
                    send(b"354 continue")
                    rows=[];total=0
                    while True:
                        part=stream.readline(65537)
                        if part==b".\r\n":break
                        if not part:raise ValueError("incomplete DATA")
                        total+=len(part)
                        if total>100000:raise ValueError("oversize fixture DATA")
                        rows.append(part[1:] if part.startswith(b"..") else part)
                    self.messages.append(BytesParser(policy=policy.default).parsebytes(b"".join(rows)))
                    send(b"250 message received")
                elif verb==b"QUIT":send(b"221 bye");break
                else:raise ValueError("unexpected SMTP command")
        except (OSError,ValueError) as exc:self.error=exc
        finally:
            if stream:stream.close()
            if conn:conn.close()


class SMTPRealTLSTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("openssl"):raise unittest.SkipTest("OpenSSL CLI required for local synthetic certificates")
        cls.temp=TemporaryDirectory();cls.addClassCleanup(cls.temp.cleanup)
        cls.folder=Path(cls.temp.name)
        def openssl(*args):
            subprocess.run(["openssl",*args],cwd=cls.folder,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=10)
        openssl("req","-x509","-newkey","rsa:2048","-nodes","-days","1","-subj","/CN=PBX Synthetic SMTP CA",
                "-addext","basicConstraints=critical,CA:TRUE","-addext","keyUsage=critical,keyCertSign,cRLSign","-keyout","ca.key","-out","ca.crt")
        openssl("req","-new","-newkey","rsa:2048","-nodes","-subj","/CN=PBX Synthetic SMTP","-keyout","server.key","-out","server.csr")
        (cls.folder/"extensions").write_text("subjectAltName=IP:127.0.0.1\nextendedKeyUsage=serverAuth\nbasicConstraints=CA:FALSE\n")
        openssl("x509","-req","-in","server.csr","-CA","ca.crt","-CAkey","ca.key","-CAcreateserial","-days","1","-extfile","extensions","-out","server.crt")
    def message(self):
        msg=EmailMessage();msg["From"]=SENDER;msg["To"]=RECIPIENT;msg["Subject"]="Synthetic voicemail";msg.set_content("Fixture-only voicemail notice")
        return msg
    def fixture(self,mode):
        return SMTPFixture(self.folder/"server.crt",self.folder/"server.key",mode)
    def test_actual_private_ca_starttls_and_implicit_auth_delivery(self):
        for mode in ("starttls","implicit"):
            with self.subTest(mode=mode):
                with self.fixture(mode) as server:
                    relay(self.message(),"127.0.0.1",server.port,USER,PASSWORD,mode,self.folder/"ca.crt")
                self.assertIsNone(server.error)
                self.assertTrue(server.authenticated)
                self.assertEqual(len(server.messages),1)
                self.assertEqual(server.messages[0]["To"],RECIPIENT)
                if mode=="starttls":self.assertLess(server.commands.index("STARTTLS"),server.commands.index("AUTH"))
    def test_wrong_hostname_and_untrusted_chain_refused_before_auth(self):
        for host,ca in (("localhost",self.folder/"ca.crt"),("127.0.0.1",None)):
            with self.subTest(host=host,private_ca=bool(ca)):
                with self.fixture("starttls") as server:
                    with self.assertRaises(ssl.SSLCertVerificationError):
                        relay(self.message(),host,server.port,USER,PASSWORD,"starttls",ca)
                self.assertNotIn("AUTH",server.commands)
                self.assertEqual(server.messages,[])
    def test_ca_file_invalid_or_contains_private_key(self):
        for data in (b"invalid",b"X"*262145,(self.folder/"ca.crt").read_bytes()+(self.folder/"ca.key").read_bytes()):
            bad=self.folder/"bad.pem";bad.write_bytes(data)
            with self.assertRaises((ssl.SSLError,ValueError)):smtp_tls_context(bad)


if __name__=="__main__":unittest.main()
