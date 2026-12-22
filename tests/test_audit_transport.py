"""Private signed audit intake, exact receipt, protected staging and mTLS."""
import base64
from datetime import datetime,timezone,timedelta
import hashlib
from pathlib import Path
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from audit_transport import stage,send,Intake,endpoint
from audit_checkpoint import FORMAT,key_fingerprint,canonical
from health_exporter import tls_context

INSTANCE="audit-test"

@unittest.skipUnless(hasattr(os,"geteuid"),"Linux protected collector filesystem")
class AuditTransportTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.folder=Path(self.tmp.name);self.spool=self.folder/"spool";self.spool.mkdir(mode=0o700)
        self.key=Ed25519PrivateKey.generate();self.public=self.key.public_key();self.now=datetime.now(timezone.utc)
    def doc(self,stamp=None,key=None):
        key=key or self.key
        data={"format":FORMAT,"instance":INSTANCE,"created_at":(stamp or self.now).isoformat(),
              "key_fingerprint":key_fingerprint(key.public_key()),"revision":1,
              "events":[{"id":1,"at":self.now.isoformat(),"action":"save","actor":"lab","subject":"synthetic","revision":1}]}
        return canonical({"payload":data,"signature":base64.b64encode(key.sign(canonical(data))).decode("ascii")})
    def test_staging_fresh_dedup_and_exact_digest(self):
        doc=self.doc();first=stage(self.spool,doc,self.public,INSTANCE,self.now)
        self.assertEqual(first,{"status":"staged","sha256":hashlib.sha256(doc).hexdigest()})
        self.assertEqual(stage(self.spool,doc,self.public,INSTANCE,self.now)["status"],"already-staged")
        file=self.spool/f'audit-{first["sha256"]}.json'
        self.assertEqual(file.read_bytes(),doc)
        self.assertEqual(file.stat().st_mode&0o777,0o600)
        for candidate,key in ((self.doc(self.now-timedelta(hours=1)),self.public),(self.doc(key=Ed25519PrivateKey.generate()),self.public),(b'{"payload":1,"payload":2}',self.public)):
            with self.assertRaises(Exception):stage(self.spool,candidate,key,INSTANCE,self.now)
        self.assertEqual(list(self.spool.iterdir()),[file])
        file.write_bytes(b"changed")
        with self.assertRaises(ValueError):stage(self.spool,doc,self.public,INSTANCE,self.now)
    def test_scope_and_capacity(self):
        with patch("audit_transport.MAX_STAGED",1):
            stage(self.spool,self.doc(),self.public,INSTANCE,self.now)
            with self.assertRaises(ValueError):stage(self.spool,self.doc(self.now+timedelta(seconds=1)),self.public,INSTANCE,self.now)
        self.spool.chmod(0o755)
        with self.assertRaises(ValueError):stage(self.spool,self.doc(),self.public,INSTANCE,self.now)
        for bad in ("http://127.0.0.1:9184","https://127.0.0.2:9184","https://127.0.0.1:9184/path","https://127.0.0.1:9184?q=1","https://user@127.0.0.1:9184"):
            with self.assertRaises(ValueError):endpoint(bad)

    @unittest.skipUnless(shutil.which("openssl"),"OpenSSL fixture required")
    def test_actual_private_tls_transfer_and_wrong_ca(self):
        def run(*args):
            subprocess.run(["openssl",*args],cwd=self.folder,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=15)
        for name in ("trusted","other"):
            run("req","-x509","-newkey","rsa:2048","-nodes","-days","1","-subj","/CN=Audit Test "+name,
                "-addext","basicConstraints=critical,CA:TRUE","-addext","keyUsage=critical,keyCertSign,cRLSign","-keyout",name+".key","-out",name+".crt")
        for name,ca,ext in (("server","trusted","subjectAltName=IP:127.0.0.1\nextendedKeyUsage=serverAuth"),
                            ("client","trusted","extendedKeyUsage=clientAuth"),("wrong","other","extendedKeyUsage=clientAuth")):
            run("req","-new","-newkey","rsa:2048","-nodes","-subj","/CN=Audit Test "+name,"-keyout",name+".key","-out",name+".csr")
            (self.folder/"ext").write_text(ext+"\nbasicConstraints=CA:FALSE\n")
            run("x509","-req","-in",name+".csr","-CA",ca+".crt","-CAkey",ca+".key","-CAcreateserial","-days","1","-extfile","ext","-out",name+".crt")
        def f(name):return str(self.folder/name)
        context=tls_context(f("server.crt"),f("server.key"),f("trusted.crt"))
        server=Intake(0,self.spool,self.public,INSTANCE,context);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        uri=f"https://127.0.0.1:{server.server_address[1]}";self.assertEqual(server.server_address[0],"127.0.0.1")
        try:
            def post(client="client",ca="trusted",document=None):
                return send(uri,document or self.doc(),self.public,INSTANCE,f(ca+".crt"),f(client+".crt"),f(client+".key"))
            accepted=post();self.assertEqual(accepted["status"],"staged")
            self.assertEqual(post()["status"],"already-staged")
            for client,ca in (("wrong","trusted"),("client","other")):
                with self.assertRaises(Exception):post(client,ca)
            with self.assertRaises(Exception):post(document=self.doc(key=Ed25519PrivateKey.generate()))
            self.assertEqual(len(list(self.spool.iterdir())),1)
        finally:server.shutdown();server.server_close();thread.join(5)

if __name__=="__main__":unittest.main()
