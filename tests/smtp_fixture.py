"""Synthetic SMTP receiver for loopback unit tests and isolated Docker CI."""
import base64
from email.parser import BytesParser
from email import policy
import socket
import ssl
from threading import Thread

USER="synthetic-user"
PASSWORD="synthetic-password"
SENDER="pbx@example.invalid"
RECIPIENT="mailbox@example.invalid"


class SMTPFixture:
    def __init__(self,cert,key,mode,listen_host="127.0.0.1",port=0,password=PASSWORD,accept_timeout=8,on_event=None):
        self.mode=mode;self.password=password;self.on_event=on_event or (lambda event:None)
        self.ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.ctx.load_cert_chain(cert,key)
        self.sock=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
        self.sock.bind((listen_host,port));self.sock.listen(1);self.sock.settimeout(accept_timeout)
        self.port=self.sock.getsockname()[1]
        self.commands=[];self.messages=[];self.error=None;self.authenticated=False
        self.thread=Thread(target=self.serve,daemon=True)
    def __enter__(self):self.thread.start();return self
    def __exit__(self,*_):self.thread.join(10);self.sock.close()
    def serve(self):
        conn=None;stream=None
        try:
            conn,_=self.sock.accept();conn.settimeout(8);self.on_event("accepted")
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
                safe_verb=verb.decode("ascii")
                self.commands.append(safe_verb)
                self.on_event(safe_verb if safe_verb in ("EHLO","HELO","STARTTLS","AUTH","MAIL","RCPT","DATA","QUIT") else "unknown-command")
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
                    if supplied!=b"\0"+USER.encode()+b"\0"+self.password.encode():raise ValueError("wrong synthetic credentials")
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
                        if total>5_000_000:raise ValueError("oversize fixture DATA")
                        rows.append(part[1:] if part.startswith(b"..") else part)
                    self.messages.append(BytesParser(policy=policy.default).parsebytes(b"".join(rows)))
                    send(b"250 message received")
                elif verb==b"QUIT":send(b"221 bye");break
                else:raise ValueError("unexpected SMTP command")
        except (OSError,ValueError) as exc:self.error=exc;self.on_event("failed-"+type(exc).__name__)
        finally:
            if stream:stream.close()
            if conn:conn.close()

