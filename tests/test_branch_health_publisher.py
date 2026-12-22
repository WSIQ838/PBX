"""Loopback verified TLS publisher tests; no actual gateway or public network."""
from contextlib import contextmanager
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.error

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"tools"))
import publish_branch_health as publisher

SECRET="pbxbranch_"+"X"*43
REPORT={"timestamp_utc":datetime.now(timezone.utc).isoformat(),"project":"private-branch",
        "status":"degraded","expected_phones":2,"upstream_registered":2,"desk_contacts":1,
        "active_channels":2,"active_calls":1,"issues":["desk-registration-incomplete"]}


class PublisherTests(unittest.TestCase):
    def test_payload_and_endpoint_strict_aggregate(self):
        body=publisher.payload(REPORT)
        self.assertEqual(set(body),{"sampled_at","expected_phones","upstream_registered","desk_contacts","active_channels","active_calls"})
        self.assertNotIn("private-branch",str(body))
        self.assertNotIn("desk-registration-incomplete",str(body))
        for bad in ({**REPORT,"secret":"private"},{**REPORT,"expected_phones":True},
                    {**REPORT,"desk_contacts":3},{**REPORT,"status":"healthy"},
                    {**REPORT,"timestamp_utc":"2020-01-01T00:00:00"},
                    {**REPORT,"active_calls":None}):
            with self.assertRaises(ValueError):publisher.payload(bad)
        self.assertEqual(publisher.endpoint("https://127.0.0.1:18445"),"https://127.0.0.1:18445/api/branch-fleet/publish")
        for bad in ("http://127.0.0.1:18445","https://10.0.0.1:18445","https://localhost:18445",
                    "https://127.0.0.1:18445/internal","https://127.0.0.1:18445?q=1",
                    "https://user@127.0.0.1:18445","https://127.0.0.1:443","https://127.0.0.1"):
            with self.assertRaises(ValueError):publisher.endpoint(bad)

    @unittest.skipUnless(hasattr(os,"O_NOFOLLOW"),"Linux publisher filesystem contract")
    def test_protected_credential_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"token";p.write_text(SECRET);p.chmod(0o600)
            self.assertEqual(publisher.read_secret(p),SECRET)
            p.write_text(SECRET+"\n");self.assertEqual(publisher.read_secret(p),SECRET)
            p.chmod(0o644)
            with self.assertRaises(ValueError):publisher.read_secret(p)
            p.chmod(0o600)
            link=Path(tmp)/"link";link.symlink_to(p)
            with self.assertRaises(OSError):publisher.read_secret(link)
            p.write_text("X"*1000)
            with self.assertRaises(ValueError):publisher.read_secret(p)
            fifo=Path(tmp)/"fifo";os.mkfifo(fifo,0o600)
            with self.assertRaises(ValueError):publisher.read_secret(fifo)

    def test_opt_in_deployment_publisher_and_unavailable_clearing(self):
        args=["--origin","https://127.0.0.1:18445","--ca-file","ca","--credential-file","token",
              "--extensions","101","102","--lifecycle-root","root","--tls-dir","tls"]
        result={"status":"startup-verified","running_engine_verified":True,"snapshot":"a"*32,"generation":2,
                **{k:REPORT[k] for k in publisher.FIELDS}}
        with patch.object(publisher,"read_secret",return_value=SECRET),patch.object(publisher,"Lifecycle"),patch.object(publisher,"DockerGateway"),patch.object(publisher,"verify_current",return_value=result) as verify,patch.object(publisher,"send") as send,patch("builtins.print"):
            self.assertEqual(publisher.main(args),1)
            self.assertEqual(verify.call_args.kwargs["expected_scope"],{"101","102"})
            body=send.call_args.args[3]
            self.assertEqual(body["deployment"],{"snapshot":"a"*32,"generation":2})
            self.assertEqual(set(body),{"sampled_at",*publisher.FIELDS,"deployment"})
            verify.side_effect=ValueError("private details")
            self.assertEqual(publisher.main(args),2)
            body=send.call_args.args[3]
            self.assertNotIn("deployment",body)
            self.assertTrue(all(body[k] is None for k in publisher.FIELDS[1:]))
            send.reset_mock()
            self.assertEqual(publisher.main(args[:-2]),3)
            send.assert_not_called()

    def test_one_shot_sanitized_status_and_exit(self):
        args=["--origin","https://127.0.0.1:18445","--ca-file","synthetic-ca","--credential-file","synthetic-token","--extensions","101","102"]
        with patch.object(publisher,"read_secret",return_value=SECRET),patch.object(publisher,"probe",return_value=(REPORT,1)),patch.object(publisher,"send") as send,patch("builtins.print") as output:
            self.assertEqual(publisher.main(args),1)
            self.assertEqual(send.call_args.args[2],SECRET)
            self.assertEqual(send.call_args.args[3],publisher.payload(REPORT))
            self.assertEqual(json.loads(output.call_args.args[0]),{"published":True,"status":"degraded"})
            send.side_effect=ValueError("private upstream response")
            self.assertEqual(publisher.main(args),3)
            self.assertEqual(json.loads(output.call_args.args[0]),{"published":False,"status":"publication-refused"})


class RealTLSTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("openssl"):raise unittest.SkipTest("OpenSSL CLI required")
        cls.tmp=tempfile.TemporaryDirectory();cls.addClassCleanup(cls.tmp.cleanup)
        cls.folder=Path(cls.tmp.name)
        def run(*args):
            subprocess.run(["openssl",*args],cwd=cls.folder,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=10)
        for name in ("ca","other"):
            run("req","-x509","-newkey","rsa:2048","-nodes","-days","1","-subj","/CN=Fleet Test "+name,
                "-addext","basicConstraints=critical,CA:TRUE","-addext","keyUsage=critical,keyCertSign,cRLSign",
                "-keyout",name+".key","-out",name+".crt")
        for name,ip in (("correct","127.0.0.1"),("incorrect","127.0.0.2")):
            run("req","-new","-newkey","rsa:2048","-nodes","-subj","/CN=Fleet Test server",
                "-keyout",name+".key","-out",name+".csr")
            (cls.folder/"ext").write_text("subjectAltName=IP:"+ip+"\nextendedKeyUsage=serverAuth\nbasicConstraints=CA:FALSE\n")
            run("x509","-req","-in",name+".csr","-CA","ca.crt","-CAkey","ca.key","-CAcreateserial",
                "-days","1","-extfile","ext","-out",name+".crt")

    @contextmanager
    def server(self,cert="correct",redirect=False):
        events=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                body=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                events.append((self.path,self.headers.get("Authorization"),body))
                if redirect:
                    self.send_response(302);self.send_header("Location","/unexpected");self.end_headers();return
                self.send_response(200);self.send_header("Content-Type","application/json");self.end_headers()
                self.wfile.write(b'{"accepted":true}')
            def do_GET(self):
                events.append(("unexpected-get",None,None));self.send_error(400)
        server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(self.folder/(cert+".crt"),self.folder/(cert+".key"))
        server.socket=ctx.wrap_socket(server.socket,server_side=True)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:yield f"https://127.0.0.1:{server.server_port}",events
        finally:server.shutdown();server.server_close();thread.join(5)

    def test_real_tls_and_no_redirect(self):
        body=publisher.payload(REPORT)
        with self.server() as (url,events):
            publisher.send(url,self.folder/"ca.crt",SECRET,body)
            self.assertEqual(events,[("/api/branch-fleet/publish","Bearer "+SECRET,body)])
        with self.server(redirect=True) as (url,events):
            with self.assertRaises(urllib.error.HTTPError):publisher.send(url,self.folder/"ca.crt",SECRET,body)
            self.assertEqual(len(events),1)

    def test_wrong_ca_and_host_before_bearer(self):
        for cert,ca in (("incorrect","ca.crt"),("correct","other.crt")):
            with self.server(cert=cert) as (url,events):
                with self.assertRaises(urllib.error.URLError):publisher.send(url,self.folder/ca,SECRET,publisher.payload(REPORT))
                self.assertEqual(events,[])


if __name__=="__main__":unittest.main()
