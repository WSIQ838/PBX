"""Actual local TLS handshakes; no SIP, HTTP, RTP, or provider traffic."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
import socket,ssl,sys,tempfile,threading,unittest
from cryptography import x509
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives import hashes,serialization
from cryptography.x509.oid import NameOID,ExtendedKeyUsageOID
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from tls_endpoint_health import client_context,endpoint,inspect,hostname

def name(value):return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,value)])
class HealthTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.now=datetime.now(timezone.utc)
        self.ca_key=ec.generate_private_key(ec.SECP256R1())
        self.ca=x509.CertificateBuilder().subject_name(name("Synthetic CA")).issuer_name(name("Synthetic CA")).public_key(self.ca_key.public_key()).serial_number(x509.random_serial_number()).not_valid_before(self.now-timedelta(days=1)).not_valid_after(self.now+timedelta(days=365)).add_extension(x509.BasicConstraints(ca=True,path_length=0),critical=True).add_extension(x509.KeyUsage(False,False,False,False,False,True,True,False,False),critical=True).add_extension(x509.SubjectKeyIdentifier.from_public_key(self.ca_key.public_key()),critical=False).sign(self.ca_key,hashes.SHA256())
        self.ca_path=self.root/"ca.pem";self.ca_path.write_bytes(self.ca.public_bytes(serialization.Encoding.PEM))
        self.servers=[];self.addCleanup(self.stop)
    def stop(self):
        for server,thread in self.servers:
            server.close();thread.join(5)
    def serve(self,identity="pbx.example.invalid",days=60,san=True):
        key=ec.generate_private_key(ec.SECP256R1())
        builder=x509.CertificateBuilder().subject_name(name(identity)).issuer_name(self.ca.subject).public_key(key.public_key()).serial_number(x509.random_serial_number()).not_valid_before(self.now-timedelta(days=5)).not_valid_after(self.now+timedelta(days=days)).add_extension(x509.BasicConstraints(ca=False,path_length=None),critical=True).add_extension(x509.KeyUsage(True,False,False,False,False,False,False,False,False),critical=True).add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),critical=False).add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(self.ca_key.public_key()),critical=False)
        if san:builder=builder.add_extension(x509.SubjectAlternativeName([x509.DNSName(identity)]),critical=False)
        cert=builder.sign(self.ca_key,hashes.SHA256())
        certpath=self.root/("cert"+str(len(self.servers))+".pem");keypath=certpath.with_suffix(".key")
        certpath.write_bytes(cert.public_bytes(serialization.Encoding.PEM));keypath.write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
        context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);context.load_cert_chain(certpath,keypath)
        listener=socket.socket(socket.AF_INET,socket.SOCK_STREAM);listener.bind(("127.0.0.1",0));listener.listen(1);listener.settimeout(2)
        observations=[]
        def run():
            try:
                with listener:
                    raw,_=listener.accept()
                    raw.settimeout(4)
                    with context.wrap_socket(raw,server_side=True) as s:observations.append(s.recv(16))
            except OSError:pass
        thread=threading.Thread(target=run,daemon=True);self.servers.append((listener,thread));port=listener.getsockname()[1];thread.start()
        return port,thread,observations
    def test_real_verified_two_endpoint_probe_no_application_messages(self):
        a,at,ad=self.serve();s,st,sd=self.serve("sip.example.invalid",days=5)
        r=inspect(a,"pbx.example.invalid",self.ca_path,s,"sip.example.invalid",self.ca_path,30)
        at.join(5);st.join(5)
        self.assertEqual(r["status"],"expiring")
        self.assertEqual(r["admin"]["status"],"healthy")
        self.assertEqual(r["sip"]["status"],"expiring")
        self.assertEqual(ad,[b""]);self.assertEqual(sd,[b""])
    def test_wrong_host_expired_and_cn_only_refused(self):
        for host,days,san in (("wrong.example.invalid",60,True),("pbx.example.invalid",-1,True),("pbx.example.invalid",60,False)):
            port,_,_=self.serve(days=days,san=san)
            self.assertEqual(endpoint(client_context(self.ca_path),port,host,30)["status"],"unavailable")
    def test_wrong_trust_and_invalid_scope(self):
        for value in ("https://pbx.invalid","*","bad/host","foo..bar","192.168.1.01","::1"):
            with self.assertRaises(ValueError):hostname(value)
        with self.assertRaises(ValueError):inspect(8445,"pbx.example.invalid",self.ca_path,8445,"sip.example.invalid",self.ca_path,30)
        with self.assertRaises((ValueError,OSError)):client_context(self.root/"missing.pem")
        port,_,_=self.serve()
        other=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT);other.load_default_certs();other.hostname_checks_common_name=False;other.minimum_version=ssl.TLSVersion.TLSv1_2
        self.assertEqual(endpoint(other,port,"pbx.example.invalid",30)["status"],"unavailable")

if __name__=="__main__":unittest.main()
