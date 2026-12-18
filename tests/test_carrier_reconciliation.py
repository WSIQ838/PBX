"""Synthetic normalized carrier comparison, strict inputs and privacy."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from reconcile_carrier import compare, main, records

PBX="id,start_utc,destination,answered_seconds\n"
CARRIER="id,start_utc,destination,answered_seconds,charge_usd\n"

def pair(p,c):
    return (PBX+p).encode(),(CARRIER+c).encode()

class CarrierReconciliationTests(unittest.TestCase):
    def test_unique_pair_duration_and_exact_money(self):
        p,c=pair("p1,2026-12-17T10:00:00Z,+12025550101,31\np2,2026-12-17T10:01:00Z,+12025550102,5\n",
                 "c1,2026-12-17T10:00:02Z,+12025550101,33,0.000001\nc2,2026-12-17T10:01:00Z,+12025550102,60,0.010029\n")
        result=compare(p,c)
        self.assertTrue(result["requires_review"])
        self.assertEqual(result["summary"]["unique_pairs"],2)
        self.assertEqual(result["summary"]["duration_review_pairs"],1)
        self.assertEqual(result["summary"]["carrier_total_usd"],"0.010030")
        self.assertNotIn("+12025550101",str(result))

    def test_ambiguous_and_unmatched_never_guess(self):
        p,c=pair("p1,2026-12-17T10:00:00Z,+12025550101,1\np2,2026-12-17T10:00:01Z,+12025550101,1\np3,2026-12-17T10:00:00Z,+12025550102,1\n",
                 "c1,2026-12-17T10:00:00Z,+12025550101,1,0.01\nc2,2026-12-17T10:00:00Z,+12025550103,1,0.02\n")
        r=compare(p,c)
        self.assertEqual(r["pairs"],[])
        self.assertEqual(r["pbx_ambiguous_ids"],["p1","p2"])
        self.assertEqual(r["carrier_ambiguous_ids"],["c1"])
        self.assertEqual(r["pbx_unmatched_ids"],["p3"])
        self.assertEqual(r["carrier_unmatched_ids"],["c2"])
        self.assertEqual(r["summary"]["unpaired_charge_usd"],"0.03")

    def test_reject_invalid_and_duplicate(self):
        bad=("x,2026-02-30T00:00:00Z,+12025550101,0\n",
             "x,2026-12-17 00:00:00,+12025550101,0\n",
             "x,2026-12-17T00:00:00Z,911,0\n",
             "=x,2026-12-17T00:00:00Z,+12025550101,0\n",
             "x,2026-12-17T00:00:00Z,+12025550101,-1\n")
        for row in bad:
            with self.assertRaises(ValueError):records((PBX+row).encode(),False)
        same="x,2026-12-17T00:00:00Z,+12025550101,0\n"
        with self.assertRaises(ValueError):records((PBX+same+same).encode(),False)
        with self.assertRaises(ValueError):records((CARRIER+same.rstrip()+",1e-3\n").encode(),True)
        with self.assertRaises(ValueError):compare(PBX.encode(),CARRIER.encode(),61)
        self.assertTrue(compare(PBX.encode(),CARRIER.encode())["requires_review"])

    def test_exclusive_output_and_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);p,c=pair("p,2026-12-17T10:00:00Z,+12025550101,1\n","")
            (root/"pbx.csv").write_bytes(p);(root/"carrier.csv").write_bytes(c)
            args=[str(root/"pbx.csv"),str(root/"carrier.csv"),str(root/"report.json")]
            self.assertEqual(main(args),2)
            original=(root/"report.json").read_bytes()
            self.assertEqual(main(args),1)
            self.assertEqual((root/"report.json").read_bytes(),original)

if __name__=="__main__":unittest.main()
