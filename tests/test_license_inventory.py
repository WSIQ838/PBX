"""Declared license evidence, not legal-policy approval."""
from pathlib import Path
import sys
import tempfile
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from license_inventory import inventory,read


class LicenseInventoryTests(unittest.TestCase):
    def test_cyclonedx_metadata_and_missing(self):
        data={"bomFormat":"CycloneDX","components":[
            {"name":"engine","version":"1","licenses":[{"license":{"id":"GPL-2.0-only"}},{"expression":"MIT OR Apache-2.0"}]},
            {"name":"unknown","version":"2","components":[{"name":"nested","licenses":[{"license":{"name":"Custom license"}}]}]}
        ]}
        result=inventory(data,"sbom")
        self.assertEqual(result["components"],3)
        self.assertEqual(result["missing_license_metadata"],1)
        self.assertEqual(result["rows"][0]["licenses"],["GPL-2.0-only","MIT OR Apache-2.0"])
        self.assertIn("not redistribution approval",result["notice"])

    def test_npm_tree_metadata_and_invalid_inputs(self):
        data={"name":"project","lockfileVersion":3,"packages":{"":{"name":"project","version":"1","license":"UNLICENSED"},
            "node_modules/@pkg/thing":{"version":"2","license":"MIT","dev":True},
            "node_modules/other":{"version":"3"}}}
        result=inventory(data,"npm")
        self.assertEqual(result["missing_license_metadata"],1)
        self.assertTrue(result["rows"][0]["development"])
        self.assertEqual(result["rows"][-1]["licenses"],["UNLICENSED"])
        for bad,kind in (({},"npm"),({"bomFormat":"CycloneDX","components":[]},"sbom"),
                         ({"bomFormat":"CycloneDX","components":[{"name":"invalid\n"}]},"sbom")):
            with self.assertRaises(ValueError):inventory(bad,kind)
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"bad.json";p.write_text('{"duplicate":1,"duplicate":2}')
            with self.assertRaises(ValueError):read(p)
