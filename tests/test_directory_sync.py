"""Reviewed directory connector against actual synthetic PBX API, no networks."""
from contextlib import redirect_stdout
from http.client import IncompleteRead
from pathlib import Path
from unittest import mock
import io
import json
import ssl
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/"tools"),str(ROOT/"backend")]
from directory_sync import preview,apply,origin,ENDPOINT,verify_plan,main
from config import Network,Configuration
from main import create_app
from store import Store
from fastapi.testclient import TestClient

BASE="https://127.0.0.1:8445"
TOKEN="a"*64
CSV=b"name,number\r\nSales,+12025550101\r\n"
CTX=ssl.create_default_context()

class DirectorySyncTests(unittest.TestCase):
    def setUp(self):
        root=tempfile.TemporaryDirectory();self.addCleanup(root.cleanup)
        path=Path(root.name)
        self.store=Store(path/"state",path/"generated")
        self.store.save(0,Configuration.model_validate({"extensions":[{"number":"101","name":"User","password":"x"*24}]}))
        self.c=TestClient(create_app(self.store,TOKEN,Network()),base_url=BASE);self.addCleanup(self.c.close)
        self.calls=[]
    def transport(self,url,token,payload,context):
        self.assertTrue(context.check_hostname)
        self.assertIn(url,(BASE+ENDPOINT+"preview",BASE+ENDPOINT+"apply"))
        self.calls.append(url)
        r=self.c.post(url,headers={"Authorization":"Bearer "+token},json=payload)
        if r.status_code!=200:raise ValueError("PBX refused")
        return r.json()
    def directory(self):
        return self.c.get("/api/shared-contacts",headers={"Authorization":"Bearer "+TOKEN}).json()["contacts"]

    def test_preview_exact_apply_then_stale_refusal(self):
        plan=preview(BASE,TOKEN,CSV,"add-only",CTX,self.transport)
        self.assertEqual(self.directory(),[])
        digest=plan["plan"]["digest"]
        self.assertEqual(apply(BASE,TOKEN,CSV,plan,digest,CTX,self.transport),
            {"add":1,"update":0,"unchanged":0,"conflict":0})
        self.assertEqual(self.directory()[0]["name"],"Sales")
        self.assertEqual(self.calls,[BASE+ENDPOINT+"preview",BASE+ENDPOINT+"preview",BASE+ENDPOINT+"apply"])
        with self.assertRaises(ValueError):apply(BASE,TOKEN,CSV,plan,digest,CTX,self.transport)
        self.assertEqual(self.calls.count(BASE+ENDPOINT+"apply"),1)

    def test_stale_and_tampered_inputs_never_apply(self):
        plan=preview(BASE,TOKEN,CSV,"add-only",CTX,self.transport)
        digest=plan["plan"]["digest"]
        for raw,d in ((CSV+b"Other,+12025550102\n",digest),(CSV,"b"*64)):
            with self.assertRaises(ValueError):apply(BASE,TOKEN,raw,plan,d,CTX,self.transport)
        self.c.put("/api/shared-contacts",headers={"Authorization":"Bearer "+TOKEN},
                   json={"name":"Another","number":"+12025550102"})
        with self.assertRaises(ValueError):apply(BASE,TOKEN,CSV,plan,digest,CTX,self.transport)
        self.assertNotIn(BASE+ENDPOINT+"apply",self.calls)

    def test_origin_and_untrusted_tls_and_plan_shape(self):
        for bad in ("http://127.0.0.1:8445","https://example.invalid","https://127.0.0.1:8445/path"):
            with self.assertRaises(ValueError):origin(bad)
        context=ssl._create_unverified_context()
        with self.assertRaises(ValueError):preview(BASE,TOKEN,CSV,"add-only",context,self.transport)
        plan=preview(BASE,TOKEN,CSV,"add-only",CTX,self.transport)["plan"]
        plan["counts"]["update"]=1
        with self.assertRaises(ValueError):verify_plan(plan)
        with self.assertRaises(ValueError):preview(BASE,TOKEN,CSV,"add-only",CTX,lambda *_:plan)

    def test_conflict_and_explicit_name_update(self):
        self.c.put("/api/shared-contacts",headers={"Authorization":"Bearer "+TOKEN},
            json={"name":"Old","number":"+12025550101"})
        plan=preview(BASE,TOKEN,CSV,"add-only",CTX,self.transport)
        self.assertFalse(plan["plan"]["can_apply"])
        with self.assertRaises(ValueError):apply(BASE,TOKEN,CSV,plan,plan["plan"]["digest"],CTX,self.transport)
        update=preview(BASE,TOKEN,CSV,"update-names",CTX,self.transport)
        self.assertEqual(apply(BASE,TOKEN,CSV,update,update["plan"]["digest"],CTX,self.transport)["update"],1)
        self.assertEqual(self.directory()[0]["name"],"Sales")
        self.assertEqual(self.directory()[0]["version"],2)

    def test_cut_off_apply_response_is_reported_unconfirmed(self):
        output=io.StringIO()
        with mock.patch("directory_sync.private_bytes",side_effect=[TOKEN.encode(),CSV,b"{}"]), \
             mock.patch("directory_sync.ssl.create_default_context",return_value=CTX), \
             mock.patch("directory_sync.apply",side_effect=IncompleteRead(b"")), \
             redirect_stdout(output):
            code=main(["--pbx-ca-file","ca","--pbx-token-file","token","--csv","csv",
                       "--apply-plan","plan","--confirm-digest","b"*64])
        self.assertEqual(code,1)
        self.assertEqual(json.loads(output.getvalue()),
            {"result":"apply-not-confirmed-review-current-directory","exit_code":1})

if __name__=="__main__":unittest.main()
