"""Mock provider and PBX only; no OAuth token or real provider calls."""
from datetime import datetime,timezone,timedelta
from pathlib import Path
import ssl,sys,tempfile,unittest
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"tools"))
from calendar_presence_connector import classify,provider_query,sync,pbx_endpoint,secret,ACCESS_TOKEN,GOOGLE_URL
NOW=datetime(2027,1,2,12,30,0,tzinfo=timezone.utc)
G="ya29."+"x"*32
P="pbxcal_"+"a"*43
ORIGIN="https://127.0.0.1:8445"

class ConnectorTests(unittest.TestCase):
    def provider(self,busy=None):
        _,_,q=provider_query(NOW)
        return {"timeMin":q["timeMin"],"timeMax":q["timeMax"],"calendars":{"private-id@example.invalid":{"busy":busy or []}}}
    def test_provider_contract_and_no_metadata_forwarded(self):
        calls=[]
        def transport(url,token,payload,context):
            calls.append((url,token,payload,context))
            if url==GOOGLE_URL:
                return self.provider([{"start":"2027-01-02T12:29:00Z","end":"2027-01-02T12:31:00Z"}])
            return {"accepted":True}
        result=sync(G,P,ORIGIN,ssl.create_default_context(),transport,now=NOW)
        self.assertEqual(result,{"result":"published","exit_code":0})
        self.assertEqual(calls[0][:2],(GOOGLE_URL,G))
        self.assertEqual(calls[0][2]["items"],[{"id":"primary"}])
        self.assertEqual(calls[1][:3],(ORIGIN+"/api/calendar-presence",P,{"status":"busy","ttl_seconds":120}))
        self.assertTrue(calls[0][3].check_hostname and calls[1][3].check_hostname)
    def test_free_boundary_errors_and_pbx_failure(self):
        start,end,_=provider_query(NOW)
        self.assertEqual(classify(self.provider(),start,end,NOW),"free")
        self.assertEqual(classify(self.provider([{"start":"2027-01-02T12:29:00Z","end":"2027-01-02T12:30:00Z"}]),start,end,NOW),"free")
        for bad in ({**self.provider(),"calendars":{}},{**self.provider(),"groups":{"x":{}}},
                    {"timeMin":"bad","timeMax":"bad","calendars":{}},
                    {**self.provider(),"calendars":{"private":{"busy":[],"errors":[{"reason":"notFound"}]}}},
                    self.provider([{"start":"2027-01-02T12:30:20Z","end":"2027-01-02T12:30:10Z"}])):
            with self.assertRaises(ValueError):classify(bad,start,end,NOW)
            sent=[]
            def transport(url,token,payload,context):
                if url==GOOGLE_URL:return bad
                sent.append(payload);return {"accepted":True}
            self.assertEqual(sync(G,P,ORIGIN,ssl.create_default_context(),transport,NOW)["exit_code"],2)
            self.assertEqual(sent,[{"status":"clear","ttl_seconds":120}])
        def fail(url,token,payload,context):
            if url==GOOGLE_URL:return self.provider()
            raise OSError()
        self.assertEqual(sync(G,P,ORIGIN,ssl.create_default_context(),fail,NOW)["exit_code"],3)
    def test_credentials_and_exact_loopback_destination(self):
        self.assertEqual(pbx_endpoint(ORIGIN),ORIGIN+"/api/calendar-presence")
        for bad in ("http://127.0.0.1:8445","https://example.invalid","https://user@127.0.0.1",
                    "https://127.0.0.1:8445/path","https://127.0.0.1?query=x","https://127.0.0.1:0","https://127.0.0.1#x"):
            with self.assertRaises(ValueError):pbx_endpoint(bad)
        with tempfile.TemporaryDirectory() as t:
            path=Path(t)/"secret";path.write_text(G+"\n")
            self.assertEqual(secret(path,ACCESS_TOKEN),G)
            path.write_text(G+"\n"+G)
            with self.assertRaises(ValueError):secret(path,ACCESS_TOKEN)

if __name__=="__main__":unittest.main()
