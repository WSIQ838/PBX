"""Mock provider and PBX only; no OAuth token or real provider calls."""
from datetime import datetime,timezone,timedelta
from pathlib import Path
import json,os,ssl,sys,tempfile,unittest,urllib.parse
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"tools"))
from calendar_presence_connector import (classify,provider_query,sync,pbx_endpoint,secret,ACCESS_TOKEN,GOOGLE_URL,
    TOKEN_URL,FREEBUSY_SCOPE,refresh_config,refresh_request,access_grant,poll_refresh,main)
NOW=datetime(2027,1,2,12,30,0,tzinfo=timezone.utc)
G="ya29."+"x"*32
P="pbxcal_"+"a"*43
ORIGIN="https://127.0.0.1:8445"
CONFIG={"client_id":"synthetic123.apps.googleusercontent.com","client_secret":"x"*24,
        "refresh_token":"1//"+"y"*32,"scope":FREEBUSY_SCOPE}
GRANT={"access_token":G,"expires_in":3600,"scope":FREEBUSY_SCOPE,"token_type":"Bearer"}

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

    def test_refresh_config_scope_and_protected_file(self):
        with tempfile.TemporaryDirectory() as t:
            path=Path(t)/"refresh.json"
            path.write_text(json.dumps(CONFIG));path.chmod(0o600)
            self.assertEqual(refresh_config(path),CONFIG)
            for bad in ({**CONFIG,"scope":FREEBUSY_SCOPE+" extra"},{**CONFIG,"client_id":"https://evil.invalid"},
                        {**CONFIG,"refresh_token":"short"},{**CONFIG,"endpoint":"https://evil.invalid"}):
                path.write_text(json.dumps(bad))
                with self.assertRaises(ValueError):refresh_config(path)
            path.write_text(json.dumps(CONFIG)[:-1]+',"scope":"'+FREEBUSY_SCOPE+'"}')
            with self.assertRaises(ValueError):refresh_config(path)
            path.write_text(json.dumps(CONFIG))
            if os.name!="nt":
                path.chmod(0o644)
                with self.assertRaises(ValueError):refresh_config(path)
                path.chmod(0o600)
                link=Path(t)/"link";link.symlink_to(path)
                with self.assertRaises(ValueError):refresh_config(link)

    def test_refresh_request_exact_https_body_and_no_query(self):
        ctx=ssl.create_default_context()
        with patch("calendar_presence_connector.send_json",return_value=GRANT) as mocked:
            self.assertEqual(refresh_request(CONFIG,ctx),GRANT)
            request,context=mocked.call_args.args
            self.assertEqual(request.full_url,TOKEN_URL)
            self.assertEqual(request.method,"POST")
            self.assertIs(context,ctx)
            self.assertEqual(urllib.parse.parse_qs(request.data.decode("ascii")),
                {k:[v] for k,v in {**{k:CONFIG[k] for k in ("client_id","client_secret","refresh_token")},
                    "grant_type":"refresh_token"}.items()})
            self.assertNotIn("Authorization",request.headers)
            self.assertTrue(context.check_hostname)

    def test_refresh_rejects_unverified_scope_rotation_and_bad_expires(self):
        self.assertEqual(access_grant(GRANT),(G,3600))
        for bad in [{**GRANT,"scope":"https://www.googleapis.com/auth/calendar"},
                    {k:v for k,v in GRANT.items() if k!="scope"},
                    {**GRANT,"scope":FREEBUSY_SCOPE+" extra"},
                    {**GRANT,"expires_in":True},{**GRANT,"expires_in":119},
                    {**GRANT,"expires_in":7201},{**GRANT,"access_token":"a\nb"},
                    {**GRANT,"token_type":"MAC"},{**GRANT,"refresh_token":"new-secret"}]:
            with self.assertRaises(ValueError):access_grant(bad)

    def test_refresh_poll_reuses_token_and_refreshes_before_expiry(self):
        second="ya29."+"z"*32;elapsed=[0];refreshes=[];calls=[]
        def refresh(config,ctx):
            refreshes.append(elapsed[0]);self.assertEqual(config,CONFIG);self.assertTrue(ctx.check_hostname)
            return {**GRANT,"expires_in":180,"access_token":G if len(refreshes)==1 else second}
        def transport(url,token,payload,ctx):
            calls.append((url,token,payload));return self.provider() if url==GOOGLE_URL else {"accepted":True}
        def sleep(seconds):
            self.assertEqual(seconds,60);elapsed[0]+=seconds
        result=poll_refresh(CONFIG,P,ORIGIN,ssl.create_default_context(),count=3,transport=transport,
                            refresh=refresh,clock=lambda:elapsed[0],sleep=sleep,now=NOW)
        self.assertEqual(result,{"result":"published","exit_code":0})
        self.assertEqual(refreshes,[0,120])
        self.assertEqual([t for u,t,p in calls if u==GOOGLE_URL],[G,G,second])
        self.assertEqual([p for u,t,p in calls if u!=GOOGLE_URL],[{"status":"free","ttl_seconds":120}]*3)
        self.assertTrue(all(t==P for u,t,p in calls if u!=GOOGLE_URL))

    def test_refresh_failure_clears_and_stops_without_retry(self):
        for response in (None,{**GRANT,"scope":FREEBUSY_SCOPE+" extra"}):
            calls=[];sleeps=[]
            def refresh(config,ctx):
                if response is None:raise OSError("private error")
                return response
            def transport(url,token,payload,context):
                calls.append((url,token,payload));return {"accepted":True}
            result=poll_refresh(CONFIG,P,ORIGIN,ssl.create_default_context(),count=3,transport=transport,
                               refresh=refresh,sleep=sleeps.append,now=NOW)
            self.assertEqual(result,{"result":"provider-unavailable-cleared","exit_code":2})
            self.assertEqual(calls,[(ORIGIN+"/api/calendar-presence",P,{"status":"clear","ttl_seconds":120})])
            self.assertEqual(sleeps,[])
        def unavailable(*args):raise OSError()
        self.assertEqual(poll_refresh(CONFIG,P,ORIGIN,ssl.create_default_context(),
            refresh=unavailable,transport=unavailable,now=NOW)["exit_code"],3)
        with self.assertRaises(ValueError):poll_refresh(CONFIG,P,ORIGIN,ssl.create_default_context(),count=121)

    def test_poll_stops_on_access_denied(self):
        calls=[];sleeps=[]
        def transport(url,token,payload,ctx):
            calls.append((url,token,payload))
            if url==GOOGLE_URL:raise OSError()
            return {"accepted":True}
        result=poll_refresh(CONFIG,P,ORIGIN,ssl.create_default_context(),count=10,transport=transport,
                           refresh=lambda *args:GRANT,sleep=sleeps.append,now=NOW)
        self.assertEqual(result["exit_code"],2)
        self.assertEqual(calls[-1][2],{"status":"clear","ttl_seconds":120})
        self.assertEqual(sleeps,[])

if __name__=="__main__":unittest.main()
