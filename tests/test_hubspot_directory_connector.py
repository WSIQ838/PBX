"""Synthetic provider, no credentials or live traffic."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "backend"))
from hubspot_directory_connector import approved_ids, directory_csv, export, request_batch, URL
from accounts import DirectoryImport


def fixture():
    return {"status": "COMPLETE", "results": [
        {"id": "22", "archived": False, "properties": {
            "firstname": "Support,", "lastname": "West", "phone": "+12025550102",
            "email": "private@example.invalid"}},
        {"id": "11", "archived": False, "properties": {
            "firstname": "Réception", "lastname": None, "phone": "+12025550101"}}]}


class HubspotTests(unittest.TestCase):
    def test_exact_approved_ids_and_pbx_import_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "approved.csv"
            calls = []
            def mock(token, ids):
                calls.append((token, ids))
                return fixture()
            token = "pat-" + "x" * 32
            self.assertEqual(export(token, ["11", "22"], target, mock), 2)
            self.assertEqual(calls, [(token, ["11", "22"])])
            data = target.read_text(encoding="utf-8")
            self.assertNotIn("private", data)
            self.assertNotIn(token, data)
            rows = DirectoryImport(csv_text=data).entries()
            self.assertEqual([(r.name, r.number) for r in rows],
                             [("Réception", "+12025550101"), ("Support, West", "+12025550102")])
            with self.assertRaises(ValueError):
                export(token, ["11", "22"], target, mock)
            self.assertEqual(len(calls), 1)
            self.assertEqual(target.read_text(encoding="utf-8"), data)

    def test_partial_unapproved_duplicate_archived_and_invalid_rejected(self):
        bad = []
        for change in [
            lambda r: r.update(status="PENDING"),
            lambda r: r.update(numErrors=1),
            lambda r: r["results"].pop(),
            lambda r: r["results"][0].update(id="33"),
            lambda r: r["results"][0].update(id="11"),
            lambda r: r["results"][0].update(archived=True),
            lambda r: r["results"][0]["properties"].update(phone="+12025550101"),
            lambda r: r["results"][0]["properties"].update(phone="(202) 555-0102"),
            lambda r: r["results"][0]["properties"].update(firstname="=bad"),
            lambda r: r["results"][0]["properties"].update(firstname="line\nname"),
            lambda r: r["results"][0]["properties"].update(firstname=None, lastname=None),
        ]:
            row = fixture()
            change(row)
            bad.append(row)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "out.csv"
            for response in bad:
                with self.assertRaises(ValueError):
                    export("x" * 32, ["11", "22"], path, lambda *_: response)
                self.assertFalse(path.exists())
            with self.assertRaises(OSError):
                export("x" * 32, ["11", "22"], path,
                       lambda *_: (_ for _ in ()).throw(OSError()))
            self.assertFalse(path.exists())

    def test_approved_file_rejects_discovery_and_bad_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ids.txt"
            for data in ["", "11\n11\n", "all\n", "11,22\n", "001\n",
                         "11\n22\n\n", "\n".join(str(i+1) for i in range(101))]:
                path.write_text(data)
                with self.assertRaises(ValueError):
                    approved_ids(path)
            path.write_text("11\n22\n")
            self.assertEqual(approved_ids(path), ["11", "22"])
            with self.assertRaises(ValueError):
                directory_csv(["11", "11"], fixture())

    def test_fixed_http_destination_verified_tls_and_minimum_fields(self):
        from unittest.mock import MagicMock
        import json
        res = MagicMock()
        res.status = 200
        res.geturl.return_value = URL
        res.read.return_value = json.dumps(fixture()).encode()
        with patch("hubspot_directory_connector.urllib.request.build_opener") as build:
            build.return_value.open.return_value.__enter__.return_value = res
            self.assertEqual(request_batch("x" * 32, ["11", "22"]), fixture())
            req = build.return_value.open.call_args.args[0]
            self.assertEqual(req.full_url, URL)
            self.assertEqual(req.get_method(), "POST")
            self.assertEqual(json.loads(req.data), {"inputs": [{"id": "11"}, {"id": "22"}],
                             "properties": ["firstname", "lastname", "phone"]})
            handlers = build.call_args.args
            self.assertEqual(handlers[0].proxies, {})
            self.assertTrue(handlers[2]._context.check_hostname)
            res.status = 207
            with self.assertRaises(ValueError):
                request_batch("x" * 32, ["11", "22"])
            res.status = 200
            res.read.return_value = b'{"status":"COMPLETE","status":"COMPLETE"}'
            with self.assertRaises(ValueError):
                request_batch("x" * 32, ["11", "22"])


if __name__ == "__main__":
    unittest.main()
