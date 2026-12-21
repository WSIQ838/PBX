"""Synthetic explicitly mapped CDRs; no provider calls or real billing data."""
from pathlib import Path
import json
import sys
import tempfile
import unittest
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from normalize_carrier_cdr import normalize, main
from reconcile_carrier import compare

HEADER = ["record", "started", "called", "connected_ms", "amount", "direction", "trunk", "result", "currency", "unrelated"]
CSV = ",".join(HEADER) + "\n"
ROW = "lab-a,2026-12-20T10:00:00-08:00,12025550101,31000,0.012345,OUT,test,CONNECTED,USD,private-metadata\n"
def mapping():
    return {
        "kind": "carrier", "header": HEADER,
        "columns": {"id": "record", "start_utc": "started", "destination": "called",
                    "answered_seconds": "connected_ms", "charge_usd": "amount"},
        "selectors": {"direction": {"column": "direction", "value": "OUT"},
                      "trunk": {"column": "trunk", "value": "test"},
                      "disposition": {"column": "result", "value": "CONNECTED"},
                      "currency": {"column": "currency", "value": "USD"}},
        "time_format": "offset-rfc3339", "duration_format": "milliseconds-exact",
        "number_format": "international-digits", "currency": "USD",
        "start_utc": "2026-12-20T00:00:00Z", "end_utc": "2026-12-21T00:00:00Z",
    }
def raw(m):
    return json.dumps(m).encode()

class NormalizeTests(unittest.TestCase):
    def test_exact_scope_and_existing_reconciler(self):
        data, report = normalize((CSV + ROW + ROW.replace(",OUT,", ",IN,") +
                                  ROW.replace(",test,", ",other,")).encode(), raw(mapping()))
        self.assertEqual((report["source_rows"], report["selected_rows"], report["excluded_rows"]), (3,1,2))
        self.assertNotIn(b"private-metadata", data)
        pbx = b"id,start_utc,destination,answered_seconds\npbx-a,2026-12-20T18:00:02Z,+12025550101,31\n"
        result = compare(pbx, data)
        self.assertFalse(result["requires_review"])
        self.assertEqual(result["summary"]["carrier_total_usd"], "0.012345")

    def test_refuses_unsafe_conversion_duplicates_and_mismatch(self):
        for row in (ROW.replace("31000", "31001"), ROW.replace("12025550101", "02025550101"),
                    ROW.replace("0.012345", "-0.01"), ROW.replace("-08:00", ""),
                    ROW.replace("2026-12-20T10", "2026-12-21T10"), ROW + ROW,
                    ROW.replace(",OUT,", ",IN,")):
            with self.assertRaises(ValueError):
                normalize((CSV + row).encode(), raw(mapping()))
        with self.assertRaises(ValueError):
            normalize((CSV.replace("record,", "new-header,") + ROW).encode(), raw(mapping()))
        m = mapping()
        del m["selectors"]["direction"]
        with self.assertRaises(ValueError):
            normalize((CSV + ROW).encode(), raw(m))

    def test_preview_digest_and_exclusive_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            src, mp, out = d/"source.csv", d/"mapping.json", d/"result.csv"
            src.write_bytes((CSV + ROW).encode())
            mp.write_bytes(raw(mapping()))
            _, report = normalize(src.read_bytes(), mp.read_bytes())
            args = ["--source", str(src), "--mapping", str(mp)]
            self.assertEqual(main(args), 0)
            self.assertFalse(out.exists())
            self.assertEqual(main(args + ["--output",str(out),"--expected-digest","x"*64]),1)
            self.assertFalse(out.exists())
            apply = args + ["--output",str(out),"--expected-digest",report["preview_digest"]]
            self.assertEqual(main(apply),0)
            original = out.read_bytes()
            self.assertEqual(main(apply),1)
            self.assertEqual(out.read_bytes(), original)
            out.unlink()
            src.write_bytes((CSV+ROW.replace("private-metadata","changed")).encode())
            self.assertEqual(main(apply),1)
            self.assertFalse(out.exists())

    def test_explicit_pbx_utc_and_hms(self):
        m = mapping()
        m["kind"],m["currency"] = "pbx",None
        del m["columns"]["charge_usd"]
        del m["selectors"]["currency"]
        m["time_format"],m["duration_format"],m["number_format"] = "declared-utc-space","hh:mm:ss","e164"
        row = ROW.replace("2026-12-20T10:00:00-08:00","2026-12-20 18:00:00").replace("31000","00:00:31").replace("12025550101","+12025550101")
        result,_ = normalize((CSV+row).encode(),raw(m))
        self.assertEqual(result,b"id,start_utc,destination,answered_seconds\r\nlab-a,2026-12-20T18:00:00Z,+12025550101,31\r\n")

if __name__ == "__main__":
    unittest.main()
