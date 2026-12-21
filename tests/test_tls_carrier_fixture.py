"""Regression for persistent SIP OPTIONS on the disposable TLS peer."""
from pathlib import Path
import sys
import time
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parent))
from tls_carrier_fixture import consume,options_response

def request(number=1):
    return ("OPTIONS sips:carrier-fixture.test:5062 SIP/2.0\r\n"
            "Via: SIP/2.0/TLS 127.0.0.1:5061;rport;branch=z9hG4bK-test\r\n"
            "From: <sips:engine@127.0.0.1>;tag=synthetic\r\n"
            "To: <sips:carrier-fixture.test>\r\n"
            f"Call-ID: fixture-{number}\r\nCSeq: {number} OPTIONS\r\nContent-Length: 0\r\n\r\n").encode("ascii")

class Peer:
    def __init__(self,chunks):self.chunks=iter(chunks);self.sent=[]
    def recv(self,n):return next(self.chunks,b"")
    def sendall(self,raw):self.sent.append(raw)

class TLSFixtureTests(unittest.TestCase):
    def test_persistent_tls_stream_handles_split_and_coalesced_options(self):
        first,second,third=request(1),request(2),request(3)
        peer=Peer([b"\r\n",first[:20],first[20:]+second+third[:12],third[12:]])
        ack=[]
        consume(peer,("127.0.0.1",25000),time.monotonic()+5,lambda:ack.append(True))
        self.assertEqual(len(ack),3)
        self.assertEqual(len(peer.sent),3)
        for i,raw in enumerate(peer.sent,1):
            self.assertIn(f"Call-ID: fixture-{i}".encode(),raw)
            self.assertIn(f"CSeq: {i} OPTIONS".encode(),raw)
            self.assertIn(b";rport=25000;",raw)
            self.assertIn(b"SIP/2.0 200 OK",raw)
    def test_reject_non_options_and_payload(self):
        for raw in (request().replace(b"OPTIONS ",b"INVITE ",1),request().replace(b"Content-Length: 0",b"Content-Length: 12")):
            with self.assertRaises(ValueError):options_response(raw[:-4],("127.0.0.1",25000))
