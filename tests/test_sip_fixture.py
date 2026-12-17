"""Pure protocol checks for the disposable SIP lab fixture, no network traffic."""
from pathlib import Path
import sys,unittest,re,hashlib
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent))
from ci_sip import auth,parse,check_fixture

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

    def test_parser_and_fixture_refusal(self):
        packet=b"SIP/2.0 401 Unauthorized\r\nCSeq: 1 REGISTER\r\nWWW-Authenticate: Digest realm=\"test\"\r\nContent-Length: 0\r\n\r\n"
        code,headers,body=parse(packet)
        self.assertEqual(code,401)
        self.assertEqual(headers["cseq"],"1 REGISTER")
        self.assertEqual(body,"")
        with patch.dict("os.environ",{},clear=True):
            with self.assertRaises(SystemExit):check_fixture()

if __name__=="__main__":unittest.main()
