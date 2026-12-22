"""Strict exporter metrics and actual mutually authenticated loopback TLS."""
from pathlib import Path
import http.client
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from health_exporter import Exporter,tls_context,validate,snapshot
from health_metrics import render
from test_health_metrics import probe,raw,NOW

PROJECT="pbx-lab"

class ExporterTests(unittest.TestCase):
    def fixture(self):return render(raw(probe()),NOW).encode("ascii")
    def test_exact_scope_and_stale_preserved(self):
        good=self.fixture()
        result=validate(good,PROJECT)
        self.assertIn(b'pbx_probe_timestamp_seconds{project="pbx-lab"} 1800000000',result)
        self.assertIn(b'pbx_active_calls{project="pbx-lab"} 1',result)
        for bad in (good+b'# sensitive comment\n',good+b'unknown 1\n',good.replace(b'pbx-lab',b'other'),
                    good.replace(b'status="healthy"} 1',b'status="healthy"} 0'),
                    good.replace(b'pbx_active_calls{project="pbx-lab"} 1\n',b''),
                    good+b'pbx_probe_timestamp_seconds{project="pbx-lab"} 1800000000\n'):
            with self.subTest(bad=bad[-80:]),self.assertRaises(ValueError):validate(bad,PROJECT)
    def test_missing_corrupt_and_symlink_no_data_leak(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"pbx.prom"
            self.assertEqual(snapshot(p,PROJECT),b'# TYPE pbx_exporter_snapshot_valid gauge\npbx_exporter_snapshot_valid{project="pbx-lab"} 0\n')
            p.write_bytes(self.fixture())
            self.assertIn(b'pbx_exporter_snapshot_valid{project="pbx-lab"} 1',snapshot(p,PROJECT))
            p.write_bytes(b"private credentials not a probe")
            self.assertNotIn(b"private",snapshot(p,PROJECT))
            p.unlink()
            if hasattr(os,"symlink"):
                target=Path(tmp)/"secret";target.write_bytes(self.fixture())
                try:p.symlink_to(target)
                except OSError:return
                self.assertIn(b'pbx_exporter_snapshot_valid{project="pbx-lab"} 0',snapshot(p,PROJECT))

    @unittest.skipUnless(shutil.which("openssl"),"OpenSSL disposable cert fixture required")
    def test_real_mtls(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            def run(*args):
                subprocess.run(["openssl",*args],cwd=folder,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=15)
            for ca in ("trusted","other"):
                run("req","-x509","-newkey","rsa:2048","-nodes","-days","1","-subj","/CN=Test "+ca,
                    "-addext","basicConstraints=critical,CA:TRUE","-addext","keyUsage=critical,keyCertSign,cRLSign","-keyout",ca+".key","-out",ca+".crt")
            for name,ca,ext in (("server","trusted","subjectAltName=IP:127.0.0.1\nextendedKeyUsage=serverAuth"),
                                ("client","trusted","extendedKeyUsage=clientAuth"),("wrong","other","extendedKeyUsage=clientAuth")):
                run("req","-new","-newkey","rsa:2048","-nodes","-subj","/CN=Test "+name,"-keyout",name+".key","-out",name+".csr")
                (folder/"ext").write_text(ext+"\nbasicConstraints=CA:FALSE\n")
                run("x509","-req","-in",name+".csr","-CA",ca+".crt","-CAkey",ca+".key","-CAcreateserial","-days","1","-extfile","ext","-out",name+".crt")
            path=folder/"pbx.prom";path.write_bytes(self.fixture())
            ctx=tls_context(str(folder/"server.crt"),str(folder/"server.key"),str(folder/"trusted.crt"))
            server=Exporter(0,path,PROJECT,ctx);self.assertEqual(server.server_address[0],"127.0.0.1")
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            def get(client=None,ca="trusted",uri="/metrics",method="GET"):
                context=ssl.create_default_context(cafile=str(folder/(ca+".crt")))
                if client:context.load_cert_chain(folder/(client+".crt"),folder/(client+".key"))
                con=http.client.HTTPSConnection("127.0.0.1",server.server_address[1],context=context,timeout=5)
                try:
                    con.request(method,uri);r=con.getresponse();return r.status,r.read()
                finally:con.close()
            try:
                self.assertEqual(get("client")[0],200)
                self.assertIn(b'pbx_active_calls{project="pbx-lab"} 1',get("client")[1])
                self.assertEqual(get("client",uri="/private")[0],404)
                self.assertEqual(get("client",method="POST")[0],501)
                for client,ca in ((None,"trusted"),("wrong","trusted"),("client","other")):
                    with self.assertRaises((OSError,ssl.SSLError,http.client.HTTPException)):get(client,ca)
                path.write_text("unsafe snapshot")
                self.assertEqual(get("client")[0],200)
                self.assertNotIn(b"unsafe",get("client")[1])
                self.assertIn(b'pbx_exporter_snapshot_valid{project="pbx-lab"} 0',get("client")[1])
            finally:
                server.shutdown();server.server_close();thread.join(5)

if __name__=="__main__":unittest.main()
