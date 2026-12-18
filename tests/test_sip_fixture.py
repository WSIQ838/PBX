"""Pure protocol checks for the disposable SIP lab fixture, no network traffic."""
from pathlib import Path
import sys,unittest,re,hashlib
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent))
from ci_sip import auth,parse,parse_request,negotiated_media,check_fixture,SPY_PATTERN,pcmu_sample,spy_signature

class SIPFixtureTests(unittest.TestCase):
    def test_digest_response_matches_credential_challenge(self):
        challenge='Digest realm="test",nonce="nonce-x",algorithm=MD5,qop="auth"'
        with patch("ci_sip.secrets.token_hex",return_value="abcd"):
            header=auth(challenge,"101","fake-test-password","REGISTER","sip:lab")
        def h(x):return hashlib.md5(x.encode()).hexdigest()
        expected=h(h("101:test:fake-test-password")+":nonce-x:00000001:abcd:auth:"+h("REGISTER:sip:lab"))
        self.assertIn('response="'+expected+'"',header)
        self.assertNotIn("fake-test-password",header)
        self.assertIn("qop=auth",header)
        with self.assertRaises(ValueError):auth('Digest realm="test",nonce="x",algorithm=unsupported',"101","fake","REGISTER","sip:lab")

    def test_request_and_media_scope(self):
        body="v=0\r\nc=IN IP4 172.29.88.3\r\nm=audio 10002 RTP/AVP 0 8\r\n"
        message=("INVITE sip:102@172.29.88.4:5090 SIP/2.0\r\nVia: SIP/2.0/UDP 172.29.88.3:5060;branch=z9hG4bK1\r\nFrom: <sip:101@lab>\r\nTo: <sip:102@lab>\r\nCall-ID: lab\r\nCSeq: 1 INVITE\r\nContent-Length: "+str(len(body))+"\r\n\r\n"+body).encode()
        method,uri,headers,sdp=parse_request(message)
        self.assertEqual(method,"INVITE");self.assertEqual(headers["call-id"],"lab")
        self.assertEqual(negotiated_media(sdp,"172.29.88.3"),("172.29.88.3",10002))
        with self.assertRaises(ValueError):negotiated_media(sdp,"172.29.88.99")
        with self.assertRaises(ValueError):negotiated_media(sdp.replace("10002","40000"),"172.29.88.3")
        with self.assertRaises(ValueError):parse_request(message[:-1])

    def test_supervisor_waveform_signature_rejects_silence_noise_and_wrong_direction(self):
        import random
        self.assertTrue(spy_signature(SPY_PATTERN))
        self.assertTrue(spy_signature(SPY_PATTERN[3:]+SPY_PATTERN[:3]))
        # A codec/mixer may rescale the waveform; re-encode by nearest PCMU sample.
        choices=[pcmu_sample(x) for x in range(256)]
        scaled=bytes(min(range(256),key=lambda i:abs(choices[i]-pcmu_sample(x)*.4)) for x in SPY_PATTERN)
        self.assertTrue(spy_signature(scaled))
        self.assertFalse(spy_signature(bytes([255])*160))
        self.assertFalse(spy_signature(bytes([0xff,0xee,0xdd,0xcc])*40))
        rng=random.Random(321)
        self.assertFalse(spy_signature(bytes(rng.randrange(256) for _ in range(160))))
        self.assertFalse(spy_signature(SPY_PATTERN[:-1]))

    def test_parser_and_fixture_refusal(self):
        packet=b"SIP/2.0 401 Unauthorized\r\nCSeq: 1 REGISTER\r\nWWW-Authenticate: Digest realm=\"test\"\r\nContent-Length: 0\r\n\r\n"
        code,headers,body=parse(packet)
        self.assertEqual(code,401)
        self.assertEqual(headers["cseq"],"1 REGISTER")
        self.assertEqual(body,"")
        with patch.dict("os.environ",{},clear=True):
            with self.assertRaises(SystemExit):check_fixture()

if __name__=="__main__":unittest.main()
