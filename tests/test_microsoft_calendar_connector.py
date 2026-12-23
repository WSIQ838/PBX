"""Mock Microsoft 365 provider contract; never call a real provider."""
from datetime import datetime,timezone,timedelta
from pathlib import Path
import ssl
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from microsoft_calendar_connector import query,classify,sync,poll,protected,GRAPH_URL

NOW=datetime(2026,12,22,12,30,23,tzinfo=timezone.utc)
TOKEN="synthetic."+("a"*32)
PBX="pbxcal_"+("b"*43)
ADDRESS="lab-user@example.invalid"
ORIGIN="https://127.0.0.1:8445"

def response(code="0",**overrides):
    return {"value":[{"scheduleId":ADDRESS,"availabilityView":code,
                      "scheduleItems":[{"subject":"PRIVATE MEETING","location":"PRIVATE ROOM"}],**overrides}]}

class MicrosoftConnectorTests(unittest.TestCase):
    def test_exact_one_mailbox_utc_five_minute_scope(self):
        q=query(ADDRESS,NOW)
        self.assertEqual(q,{"schedules":[ADDRESS],"startTime":{"dateTime":"2026-12-22T12:30:23","timeZone":"UTC"},
            "endTime":{"dateTime":"2026-12-22T12:35:23","timeZone":"UTC"},"availabilityViewInterval":5})
        self.assertEqual(classify(response(),ADDRESS),"free")
        for code in ("1","2","3"):self.assertEqual(classify(response(code),ADDRESS),"busy")
        self.assertEqual(classify(response(scheduleId=ADDRESS.upper()),ADDRESS),"free")
        self.assertEqual(GRAPH_URL,"https://graph.microsoft.com/v1.0/me/calendar/getSchedule")

    def test_response_scope_and_unknown_fail(self):
        for bad in (response("00"),response("4"),response(""),response(error={"message":"PRIVATE"}),
                     response(scheduleId="different@example.invalid"),{"value":[]},
                     {"value":response()["value"]*2},{"value":response()["value"],"@odata.nextLink":"not-allowed"}):
            with self.assertRaises(ValueError):classify(bad,ADDRESS)

    def test_only_coarse_signal_to_local_pbx(self):
        seen=[]
        def provider(token,payload,context):
            self.assertEqual(token,TOKEN)
            self.assertEqual(payload["schedules"],[ADDRESS])
            self.assertTrue(context.check_hostname)
            return response("2")
        def transport(url,token,payload,context):
            seen.append((url,token,payload))
            self.assertTrue(context.check_hostname)
            return {"accepted":True}
        result=sync(TOKEN,ADDRESS,PBX,ORIGIN,ssl.create_default_context(),provider,transport,lambda:NOW)
        self.assertEqual(result,{"result":"published","exit_code":0})
        self.assertEqual(seen,[(ORIGIN+"/api/calendar-presence",PBX,{"status":"busy","ttl_seconds":120})])
        self.assertNotIn("PRIVATE",str(result)+str(seen))
        with self.assertRaises(ValueError):sync(TOKEN,ADDRESS,PBX,"https://example.invalid",ssl.create_default_context(),provider,transport,lambda:NOW)

    def test_bad_provider_and_stale_response_clear(self):
        sent=[]
        def transport(url,token,payload,context):
            sent.append(payload["status"]);return {"accepted":True}
        context=ssl.create_default_context()
        result=sync(TOKEN,ADDRESS,PBX,ORIGIN,context,lambda *_:response("unknown"),transport,lambda:NOW)
        self.assertEqual(result["exit_code"],2)
        times=iter([NOW,NOW+timedelta(seconds=31)])
        result=sync(TOKEN,ADDRESS,PBX,ORIGIN,context,lambda *_:response("0"),transport,lambda:next(times))
        self.assertEqual(result["exit_code"],2)
        self.assertEqual(sent,["clear","clear"])
        self.assertEqual(sync(TOKEN,ADDRESS,PBX,ORIGIN,context,lambda *_:response(),lambda *_:{},lambda:NOW)["exit_code"],3)

    def test_fresh_file_each_poll_and_revocation_stop(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"token"
            path.write_text(TOKEN);path.chmod(0o600)
            seen=[];statuses=[]
            def provider(token,payload,context):
                seen.append(token);return response()
            def transport(url,token,payload,context):
                statuses.append(payload["status"]);return {"accepted":True}
            def rotate(_):
                if len(seen)==1:path.write_text(TOKEN+"-rotated")
                else:path.unlink()
            result=poll(path,ADDRESS,PBX,ORIGIN,ssl.create_default_context(),5,provider,transport,rotate,lambda:NOW)
            self.assertEqual(seen,[TOKEN,TOKEN+"-rotated"])
            self.assertEqual(statuses,["free","free","clear"])
            self.assertEqual(result["exit_code"],2)
            path.write_text(TOKEN);path.chmod(0o644)
            with self.assertRaises(ValueError):protected(path,16386)
            path.chmod(0o600)
            link=Path(folder)/"alias";link.symlink_to(path)
            with self.assertRaises(ValueError):protected(link,16386)

if __name__=="__main__":unittest.main()
