import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from fastapi.testclient import TestClient
from pydantic import ValidationError
from config import Configuration, Network, render
from main import create_app
from store import Store, Conflict

TOKEN = "unit-test-token-only-" + "a" * 32
SECRET = "unit-test-secret-" + "b" * 16
TRUNK_SECRET = "unit-test-carrier-password"
TEST_SOURCE = "8.8.8.8/32"  # Validation fixture only, not a real provider.
SAMPLE = {
    "extensions": [{"number": "101", "name": "Reception", "password": SECRET},
                   {"number": "102", "name": "Office", "password": SECRET}],
    "trunk": {"mode": "registration", "host": "sip.example.invalid", "port": 5060,
              "username": "account123", "password": TRUNK_SECRET, "source_ips": [TEST_SOURCE],
              "caller_id": "+12025550101", "contact_user": "12025550101"},
    "inbound": [{"did": "+12025550101", "extension": "101"}],
    "outbound": [{"extension": "101", "dial": "2025550102", "destination": "+12025550102"}]
}


class ConfigTests(unittest.TestCase):
    def test_explicit_secure_carrier_rendering_and_downgrade_refusal(self):
        from copy import deepcopy
        secure=Network(external_host="pbx.example.test",sip_port=5061,sip_security="tls-srtp",allow_secure_carriers=True)
        base=deepcopy(SAMPLE)
        with self.assertRaises(ValueError):render(Configuration.model_validate(base),secure)
        base["trunk"].update(security="tls-srtp",port=5061)
        cfg=Configuration.model_validate(base)
        p=render(cfg,secure)["pjsip.conf"]
        self.assertIn("ca_list_file=/run/pbx-tls/carrier-ca.pem",p)
        self.assertIn("verify_server=yes",p)
        self.assertIn("contact=sips:sip.example.invalid:5061",p)
        self.assertIn("server_uri=sips:sip.example.invalid:5061",p)
        self.assertIn("client_uri=sips:account123@sip.example.invalid:5061",p)
        self.assertIn("[carrier]\ntype=endpoint\ntransport=transport-tls\nmedia_encryption=sdes\nmedia_encryption_optimistic=no",p)
        self.assertNotIn("transport-udp",p)
        self.assertNotIn("contact=sip:",p)
        for mode in (Network(),Network(external_host="pbx.example.test",sip_security="tls-srtp")):
            with self.assertRaises(ValueError):render(cfg,mode)
        with self.assertRaises(ValidationError):Network(allow_secure_carriers=True)
        with self.assertRaises(ValidationError):Network(sip_security="tls-srtp",allow_secure_carriers=True)
        for host in ("127.0.0.1","localhost","192.168.1.1"):
            candidate=deepcopy(base);candidate["trunk"]["host"]=host
            with self.assertRaises(ValidationError):Configuration.model_validate(candidate)
        prior=Configuration.model_validate(SAMPLE)
        changed=prior.redacted();changed["trunk"]["security"]="tls-srtp"
        with self.assertRaises(ValueError):Configuration.model_validate(changed).with_secrets(prior)
        base["additional_trunks"]=[{"identifier":"backup","host":"backup.example.invalid","mode":"ip","source_ips":["1.1.1.1/32"],"caller_id":"+12025550100"}]
        with self.assertRaises(ValueError):render(Configuration.model_validate(base),secure)

    def test_explicit_secure_carrier_api_and_snapshot(self):
        from copy import deepcopy
        import json
        secure=Network(external_host="pbx.example.test",sip_port=5061,sip_security="tls-srtp",allow_secure_carriers=True)
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);store=Store(p/"state",p/"generated")
            headers={"Authorization":"Bearer "+TOKEN}
            with TestClient(create_app(store,TOKEN,secure),base_url="https://testserver") as client:
                self.assertEqual(client.put("/api/state",headers=headers,json={"revision":0,"config":SAMPLE}).status_code,422)
                cfg=deepcopy(SAMPLE);cfg["trunk"].update(security="tls-srtp",port=5061)
                result=client.put("/api/state",headers=headers,json={"revision":0,"config":cfg})
                self.assertEqual(result.status_code,200,result.text)
                self.assertEqual(result.json()["config"]["trunk"]["password"],"")
                self.assertEqual(client.post("/api/generate",headers=headers,json={"revision":1}).status_code,200)
                md=json.loads((store.generated/"current"/"revision.json").read_text())
                self.assertTrue(md["network"]["allow_secure_carriers"])

    def test_tls_only_renderer_and_refusal_of_plaintext_carrier(self):
        secure=Network(external_host="pbx.example.test",sip_port=5061,sip_security="tls-srtp")
        cfg=Configuration.model_validate({"extensions":[{"number":"100","name":"Secure","password":"random-test-password-12345"}]})
        files=render(cfg,secure)
        p=files["pjsip.conf"]
        self.assertIn("[transport-tls]",p)
        self.assertIn("protocol=tls",p)
        self.assertIn("bind=0.0.0.0:5061",p)
        self.assertIn("method=tlsv1_2",p)
        self.assertIn("media_encryption=sdes",p)
        self.assertIn("media_encryption_optimistic=no",p)
        self.assertIn("transport=transport-tls",p)
        self.assertNotIn("transport-udp",p)
        self.assertNotIn("protocol=udp",p)
        with self.assertRaises(ValueError):
            render(Configuration.model_validate(SAMPLE),secure)

    def test_secure_api_requires_internal_config_and_marks_snapshot(self):
        import json
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);store=Store(p/"state",p/"generated")
            net=Network(sip_port=5061,sip_security="tls-srtp")
            headers={"Authorization":"Bearer "+TOKEN}
            with TestClient(create_app(store,TOKEN,net),base_url="https://testserver") as client:
                self.assertEqual(client.put("/api/state",headers=headers,json={"revision":0,"config":SAMPLE}).status_code,422)
                cfg={"extensions":SAMPLE["extensions"]}
                result=client.put("/api/state",headers=headers,json={"revision":0,"config":cfg})
                self.assertEqual(result.status_code,200,result.text)
                self.assertIn("Strict-Transport-Security",result.headers)
                profile=client.get("/api/provisioning/101",headers=headers).json()["profile"]
                self.assertEqual(profile["transport"],"TLS")
                self.assertIn("SRTP",profile["media_security"])
                self.assertEqual(client.post("/api/generate",headers=headers,json={"revision":1}).status_code,200)
                self.assertEqual(json.loads((store.generated/"current"/"revision.json").read_text())["sip_security"],"tls-srtp")

    def test_empty_is_valid(self):
        f = render(Configuration(), Network())
        self.assertIn("type=transport", f["pjsip.conf"])
        self.assertNotIn("Dial(", f["extensions.conf"])

    def test_internal_and_exact_external_dialplan(self):
        files = render(Configuration.model_validate(SAMPLE), Network(external_host="192.168.1.5"))
        p, d = files["pjsip.conf"], files["extensions.conf"]
        self.assertIn("external_media_address=192.168.1.5", p)
        self.assertIn("type=registration", p)
        self.assertIn("match=" + TEST_SOURCE, p)
        self.assertIn("endpoint=carrier", p)
        self.assertIn("exten => 102,1,Dial(PJSIP/102,25)", d)
        self.assertIn("exten => +12025550101,1,Dial(PJSIP/101,25)", d)
        self.assertIn("Dial(PJSIP/+12025550102@carrier,45,iS(300))", d)
        self.assertNotIn("2025550102", d.split("[phone-102]")[1].split("[from-carrier]")[0])
        self.assertNotIn("exten => _", d)
        self.assertNotIn("exten => 911", d)

    def test_ip_auth_does_not_register(self):
        sample = {**SAMPLE, "trunk": {**SAMPLE["trunk"], "mode": "ip", "username": "", "password": "", "contact_user": ""}}
        self.assertNotIn("type=registration", render(Configuration.model_validate(sample), Network())["pjsip.conf"])

    def test_injection_rejected(self):
        for bad in ["101\n[evil]", "911", "1", "10a", "933"]:
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                Configuration.model_validate({"extensions":[{"number":bad,"name":"Lab","password":SECRET}]})
        for bad in ["sip.example.invalid\ncontext=evil", "sip.example.invalid;abc", "http://foo"]:
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                Configuration.model_validate({**SAMPLE,"trunk":{**SAMPLE["trunk"],"host":bad}})
        with self.assertRaises(ValidationError):
            Configuration.model_validate({"extensions":[{"number":"101","name":"Name;bad","password":SECRET}]})
        with self.assertRaises(ValidationError):
            Configuration.model_validate({"extensions":[{"number":"101","name":"Test","password":"a"*16+"\nsecret"}]})

    def test_external_provider_scopes(self):
        for ip in ["0.0.0.0/0", "10.0.0.0/24", "172.29.88.1", "8.8.0.0/16"]:
            with self.subTest(ip=ip), self.assertRaises(ValidationError):
                Configuration.model_validate({**SAMPLE,"trunk":{**SAMPLE["trunk"],"source_ips":[ip]}})

    def test_outbound_guardrails(self):
        from copy import deepcopy
        sample=deepcopy(SAMPLE)
        route=sample["outbound"][0]
        route.update(mode="scheduled",start="22:00",end="06:00",weekdays="mon-fri",max_connected_seconds=90)
        dial=render(Configuration.model_validate(sample),Network())["extensions.conf"]
        phone=dial.split("[phone-101]")[1].split("[phone-102]")[0]
        self.assertIn("2025550102,1,GotoIfTime(22:00-23:59,mon-fri,*,*,America/Los_Angeles?allowed)",phone)
        self.assertIn("GotoIfTime(00:00-06:00,tue-sat,*,*,America/Los_Angeles?allowed)",phone)
        self.assertIn("same => n,Hangup(21)\n same => n(allowed),Gosub(pbx-paid-admission,s,1(101))",phone)
        self.assertIn("Dial(PJSIP/+12025550102@carrier,45,iS(90))",phone)
        self.assertNotIn("2025550102",dial.split("[phone-102]")[1])
        route["mode"]="disabled"
        dial=render(Configuration.model_validate(sample),Network())["extensions.conf"]
        self.assertIn("2025550102,1,Hangup(21)",dial)
        self.assertNotIn("Dial(PJSIP/+12025550102@",dial)

    def test_exact_nanp_aliases_share_permission_and_no_overlap(self):
        from copy import deepcopy
        sample=deepcopy(SAMPLE)
        r=sample["outbound"][0]
        r.update(accept_nanp_forms=True,mode="scheduled")
        cfg=Configuration.model_validate(sample)
        dial=render(cfg,Network())["extensions.conf"]
        phone=dial.split("[phone-101]")[1].split("[phone-102]")[0]
        self.assertIn("exten => 12025550102,1,Goto(phone-101,2025550102,1)",phone)
        self.assertIn("exten => +12025550102,1,Goto(phone-101,2025550102,1)",phone)
        self.assertEqual(phone.count("Dial(PJSIP/+12025550102@carrier"),1)
        self.assertEqual(phone.count("Gosub(pbx-paid-admission,s,1(101))"),1)
        self.assertNotIn("2025550102",dial.split("[phone-102]")[1])
        sample["outbound"].append({**r,"dial":"12025550102","accept_nanp_forms":False,"mode":"disabled"})
        with self.assertRaises(ValidationError):Configuration.model_validate(sample)
        sample["outbound"].pop()
        r["mode"]="disabled"
        dial=render(Configuration.model_validate(sample),Network())["extensions.conf"]
        self.assertIn("exten => 2025550102,1,Hangup(21)",dial)
        self.assertNotIn("Dial(PJSIP/+12025550102@carrier",dial)
        r["dial"]="+12025550102";r["mode"]="always"
        dial=render(Configuration.model_validate(sample),Network())["extensions.conf"]
        self.assertIn("exten => 2025550102,1,Goto(phone-101,+12025550102,1)",dial)
        r["accept_nanp_forms"]=False
        self.assertNotIn("exten => 2025550102,1,Goto",render(Configuration.model_validate(sample),Network())["extensions.conf"])

    def test_exact_international_routes_default_off_and_scheduled(self):
        from copy import deepcopy
        sample=deepcopy(SAMPLE)
        route={"extension":"101","dial":"+442079460000","destination":"+442079460000",
               "number_format":"international-e164","mode":"scheduled","start":"22:00","end":"06:00",
               "max_connected_seconds":120}
        sample["outbound"].append(route)
        d=render(Configuration.model_validate(sample),Network())["extensions.conf"]
        self.assertIn("exten => +442079460000,1,Hangup(21)",d)
        self.assertNotIn("Dial(PJSIP/+442079460000",d)
        sample["outbound_admission"]={"international_enabled":True,"global_daily_reserved_seconds":600}
        sample["trunk"]["max_concurrent"]=2
        d=render(Configuration.model_validate(sample),Network())["extensions.conf"]
        phone=d.split("[phone-101]",1)[1].split("[phone-102]",1)[0]
        self.assertIn("exten => +442079460000,1,GotoIfTime(22:00-23:59,mon-fri",phone)
        self.assertIn("Gosub(pbx-paid-admission,s,1(101,120))",phone)
        self.assertIn("Gosub(pbx-trunk-admission,s,1(carrier,2))",phone)
        self.assertIn("Dial(PJSIP/+442079460000@carrier,45,iS(120))",phone)
        self.assertNotIn("+442079460000",d.split("[phone-102]",1)[1])
        self.assertNotIn("exten => 442079460000,",d)
        self.assertNotIn("exten => 00442079460000,",d)
        sample["outbound_admission"]["international_enabled"]=False
        sample["outbound_admission"]["global_daily_reserved_seconds"]=0
        self.assertNotIn("Dial(PJSIP/+442079460000",render(Configuration.model_validate(sample),Network())["extensions.conf"])

    def test_international_admission_rejects_missing_bounds_rewriting_or_aliases(self):
        from copy import deepcopy
        base=deepcopy(SAMPLE)
        base["trunk"]["max_concurrent"]=2
        base["outbound_admission"]={"international_enabled":True,"global_daily_reserved_seconds":600}
        base["outbound"]=[{"extension":"101","dial":"+442079460000","destination":"+442079460000",
                            "number_format":"international-e164","mode":"scheduled","max_connected_seconds":120}]
        Configuration.model_validate(base)
        for key,value in (("dial","+112"),("dial","00442079460000"),("dial","+12025550101"),("destination","+442079460001"),("accept_nanp_forms",True),("mode","always"),("max_connected_seconds",301),("dial","+442079460000,1,Hangup()")):
            sample=deepcopy(base);sample["outbound"][0][key]=value
            with self.subTest(key=key,value=value),self.assertRaises(ValidationError):Configuration.model_validate(sample)
        for value in (0,60):
            sample=deepcopy(base);sample["outbound_admission"]["global_daily_reserved_seconds"]=value
            with self.assertRaises(ValidationError):Configuration.model_validate(sample)
        sample=deepcopy(base);sample["trunk"]["max_concurrent"]=0
        with self.assertRaises(ValidationError):Configuration.model_validate(sample)
        sample=deepcopy(base)
        sample["additional_trunks"]=[{"identifier":"backup","mode":"ip","host":"backup.example.invalid","caller_id":"+12025550103","source_ips":["1.1.1.1/32"]}]
        sample["outbound"][0]["failover"]="backup"
        with self.assertRaises(ValidationError):Configuration.model_validate(sample)
        sample["additional_trunks"][0]["max_concurrent"]=1
        d=render(Configuration.model_validate(sample),Network())["extensions.conf"]
        self.assertIn("Gosub(pbx-trunk-admission,s,1(backup,1))",d)
        self.assertIn("Dial(PJSIP/+442079460000@trunk-backup,45,iS(120))",d)

    def test_outbound_admission_defaults_and_limits(self):
        from copy import deepcopy
        cfg=Configuration.model_validate(SAMPLE)
        self.assertEqual(cfg.outbound_admission.global_concurrent,3)
        dial=render(cfg,Network())["extensions.conf"]
        for phrase in ('Gosub(pbx-paid-admission,s,1(101))','TRYLOCK(pbx-paid-admission)',
                       'GROUP_COUNT(all@pbx-paid-global)','GROUP_COUNT(${ARG1}@pbx-paid-ext)',
                       'DB_EXISTS(pbx-paid-admission/${ARG1})','Set(DB(pbx-paid-admission/${ARG1})=${PBX_ADMISSION_RECORD})',
                       'Set(GROUP(pbx-paid-global)=all)','Set(GROUP(pbx-paid-ext)=${ARG1})','Return(OK)','Return(DENIED)'):
            self.assertIn(phrase,dial)
        phone=dial.split("[phone-101]")[1].split("[phone-102]")[0]
        self.assertLess(phone.index("Gosub(pbx-paid-admission"),phone.index("Dial(PJSIP/+12025550102@carrier"))
        for policy in ({"global_concurrent":0},{"global_concurrent":1,"extension_concurrent":2},{"minimum_attempt_gap":0},{"extension_daily_attempts":101}):
            with self.assertRaises(ValidationError):
                Configuration.model_validate({**SAMPLE,"outbound_admission":policy})
        self.assertNotIn("pbx-paid-admission",dial.split("[pbx-internal-transfer]")[1])

    def test_opt_in_global_reserved_duration_budget(self):
        from copy import deepcopy
        sample=deepcopy(SAMPLE)
        sample["outbound_admission"]={"global_daily_reserved_seconds":600}
        sample["outbound"][0].update(max_connected_seconds=120,accept_nanp_forms=True)
        dial=render(Configuration.model_validate(sample),Network())["extensions.conf"]
        phone=dial.split("[phone-101]")[1].split("[phone-102]")[0]
        self.assertEqual(phone.count("Gosub(pbx-paid-admission,s,1(101,120))"),1)
        self.assertIn("GotoIf($[${PBX_BUDGET_NEXT}>600]?denied_locked)",dial)
        self.assertIn("Set(DB(pbx-paid-budget/global)=${PBX_BUDGET_RECORD})",dial)
        self.assertIn('GotoIf($["${DB(pbx-paid-budget/global)}"!="${PBX_BUDGET_RECORD}"]?denied_locked)',dial)
        self.assertLess(dial.index("Set(DB(pbx-paid-budget/global)"),dial.index("Set(GROUP(pbx-paid-global)"))
        self.assertNotIn("pbx-paid-budget",render(Configuration.model_validate(SAMPLE),Network())["extensions.conf"])
        for value in (-1,864001):
            sample["outbound_admission"]["global_daily_reserved_seconds"]=value
            with self.assertRaises(ValidationError):Configuration.model_validate(sample)

    def test_invalid_outbound_guardrails(self):
        from copy import deepcopy
        for key,value in (("max_connected_seconds",0),("max_connected_seconds",3601),("mode","open"),("start","09:00)"),("timezone","Nowhere/Fake"),("end","09:00"),("weekdays","*")):
            sample=deepcopy(SAMPLE);sample["outbound"][0][key]=value
            with self.subTest(key=key,value=value),self.assertRaises(ValidationError):
                Configuration.model_validate(sample)

    def test_no_outbound_wildcards_and_emergency(self):
        for dial in ["_X.", "*98", "911", "933", "011442012345678", "123;abc"]:
            with self.subTest(dial=dial), self.assertRaises(ValidationError):
                Configuration.model_validate({**SAMPLE,"outbound":[{"extension":"101","dial":dial,"destination":"+12025550102"}]})

    def test_invite_digest_trunk_without_registration(self):
        from copy import deepcopy
        sample=deepcopy(SAMPLE)
        sample["trunk"].update(provider="twilio",mode="digest",contact_user="")
        cfg=Configuration.model_validate(sample)
        p=render(cfg,Network())["pjsip.conf"]
        self.assertIn("outbound_auth=carrier-auth",p)
        self.assertIn("[carrier-auth]\ntype=auth",p)
        self.assertIn("password="+TRUNK_SECRET,p)
        self.assertNotIn("type=registration",p)
        self.assertNotIn("server_uri=",p)
        self.assertNotIn("client_uri=",p)
        self.assertEqual(cfg.redacted()["trunk"]["password"],"")
        self.assertEqual(Configuration.model_validate(cfg.redacted()).with_secrets(cfg).trunk.password,TRUNK_SECRET)
        for key,value in (("host","different.example.invalid"),("port",5070),("username","different"),("provider","generic"),("mode","registration")):
            draft=cfg.redacted()
            if key=="mode":draft["trunk"]["provider"]="generic"
            draft["trunk"][key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):
                Configuration.model_validate(draft).with_secrets(cfg)
        for key,value in (("contact_user","contact"),("username",""),("mode","registration"),("caller_id","12025550101")):
            candidate=deepcopy(sample);candidate["trunk"][key]=value
            with self.subTest(key=key),self.assertRaises(ValidationError):
                Configuration.model_validate(candidate)

    def test_carrier_guidance_preserves_exact_routes_and_ip_mode(self):
        from copy import deepcopy
        sample=deepcopy(SAMPLE)
        sample["additional_trunks"]=[{"identifier":"backup","provider":"twilio","mode":"ip",
            "host":"backup.example.invalid","caller_id":"+12025550103","source_ips":["1.1.1.1/32"]}]
        sample["outbound"][0]["failover"]="backup"
        cfg=Configuration.model_validate(sample)
        p=render(cfg,Network())["pjsip.conf"]
        self.assertIn("[carrier-registration]",p)
        self.assertNotIn("trunk-backup-auth",p)
        self.assertNotIn("trunk-backup-registration",p)
        self.assertIn("Dial(PJSIP/+12025550102@trunk-backup",render(cfg,Network())["extensions.conf"])
        sample["outbound"][0]["destination"]="12025550102"
        with self.assertRaises(ValidationError):Configuration.model_validate(sample)
        sample["outbound"][0]["failover"]=""
        sample["trunk"]["provider"]="telnyx"
        self.assertEqual(Configuration.model_validate(sample).trunk.provider,"telnyx")
        sample["trunk"].update(mode="digest",contact_user="")
        self.assertNotIn("type=registration",render(Configuration.model_validate(sample),Network())["pjsip.conf"])

    def test_routes_require_trunk_and_existing_extensions(self):
        for data in [{**SAMPLE,"trunk":None},{**SAMPLE,"extensions":[]},{**SAMPLE,"extensions":[SAMPLE["extensions"][0]]*2}]:
            with self.assertRaises(ValidationError):
                Configuration.model_validate(data)

    def test_new_extension_requires_secret(self):
        c=Configuration.model_validate({"extensions":[{"number":"101","name":"Reception"}]})
        with self.assertRaises(ValueError):
            c.with_secrets(Configuration())


class StoreApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.store = Store(root/"state",root/"generated")
        self.client = TestClient(create_app(self.store,TOKEN,Network()))
        self.headers={"Authorization":"Bearer "+TOKEN}

    def tearDown(self):
        self.client.close()
        self.tmp.cleanup()

    def save(self, value=SAMPLE, rev=0):
        return self.client.put("/api/state",json={"revision":rev,"config":value},headers=self.headers)

    def test_authentication_and_static(self):
        self.assertEqual(self.client.get("/").status_code,200)
        self.assertEqual(self.client.get("/healthz").status_code,200)
        self.assertEqual(self.client.get("/api/state").status_code,401)
        self.assertEqual(self.client.put("/api/state",json={"revision":0,"config":SAMPLE}).status_code,401)
        self.assertEqual(self.client.post("/api/generate",json={"revision":0}).status_code,401)

    def test_guard_cross_origin_and_json(self):
        headers={**self.headers,"Sec-Fetch-Site":"cross-site"}
        self.assertEqual(self.client.put("/api/state",json={"revision":0,"config":SAMPLE},headers=headers).status_code,403)
        self.assertEqual(self.client.put("/api/state",content="bad",headers=self.headers).status_code,415)

    def test_save_redacts_and_preserves_credentials(self):
        response=self.save()
        self.assertEqual(response.status_code,200,response.text)
        self.assertNotIn(SECRET,response.text)
        self.assertNotIn(TRUNK_SECRET,response.text)
        body=response.json()
        self.assertEqual(body["revision"],1)
        self.assertEqual(body["config"]["extensions"][0]["password"],"")
        body["config"]["extensions"][0]["name"]="Helpdesk"
        updated=self.save(body["config"],1)
        self.assertEqual(updated.status_code,200)
        self.assertEqual(self.store.read()[1].extensions[0].password,SECRET)
        self.assertEqual(self.store.read()[1].extensions[0].name,"Helpdesk")

    def test_revision_conflict(self):
        self.assertEqual(self.save().status_code,200)
        self.assertEqual(self.save().status_code,409)
        self.assertEqual(self.client.post("/api/generate",json={"revision":0},headers=self.headers).status_code,409)

    def test_generate_snapshot_persistent(self):
        self.assertEqual(self.save().status_code,200)
        response=self.client.post("/api/generate",json={"revision":1},headers=self.headers)
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()["generated_revision"],1)
        p=self.store.generated/"current"
        self.assertIn(SECRET,(p/"pjsip.conf").read_text())
        self.assertIn("from-carrier",(p/"extensions.conf").read_text())
        self.assertEqual(Store(self.store.directory,self.store.generated).read()[0],1)
        self.assertEqual(self.store.path.stat().st_mode & 0o777,0o600)

    def test_error_never_echoes_secret(self):
        malicious="secret\nnot-valid"
        invalid={"extensions":[{"number":"101","name":"Test","password":malicious}]}
        response=self.save(invalid)
        self.assertEqual(response.status_code,422)
        self.assertNotIn("not-valid",response.text)
        self.assertNotIn("input",response.json()["detail"][0])

    def test_trunk_credential_not_reused_on_host_change(self):
        body=self.save().json()
        body["config"]["trunk"]["host"]="different.example.invalid"
        self.assertEqual(self.save(body["config"],1).status_code,422)

    def test_atomic_snapshot_updates_and_old_secret_rotation(self):
        self.assertEqual(self.save().status_code,200)
        self.store.generate(1,Network())
        first=(self.store.generated/"current").resolve()
        self.save(SAMPLE,1);self.store.generate(2,Network())
        second=(self.store.generated/"current").resolve()
        self.assertNotEqual(first,second)
        self.save(SAMPLE,2);self.store.generate(3,Network())
        self.assertFalse(first.exists())
        self.assertTrue(second.exists())

if __name__ == "__main__":
    unittest.main()
