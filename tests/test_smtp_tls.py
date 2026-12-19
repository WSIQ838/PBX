"""Real loopback TLS SMTP contract tests; no external delivery or real credentials."""
from email.message import EmailMessage
from pathlib import Path
import shutil
import ssl
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"asterisk"))
from voicemail_mail import relay,smtp_tls_context

from smtp_fixture import SMTPFixture, USER, PASSWORD, SENDER, RECIPIENT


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
