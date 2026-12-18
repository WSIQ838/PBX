"""Image scan report validation and severity gate fixtures; no registry needed."""
import copy
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from image_gate import review

IMAGE="sha256:"+"a"*64
SBOM={"bomFormat":"CycloneDX","specVersion":"1.6","components":[{"name":"example","type":"library"}]}

class ImageGateTests(unittest.TestCase):
    def setUp(self):
        self.report={"ArtifactType":"container_image","Metadata":{"ImageID":IMAGE,"OS":{"Family":"alpine","Name":"3.24.0"}},
                     "Results":[{"Class":"os-pkgs","Type":"alpine","Packages":[{"Name":"asterisk"}]}]}
    def test_valid_clean_and_all_severities(self):
        self.assertEqual(sum(review(self.report,SBOM,IMAGE,"alpine").values()),0)
        self.report["Results"][0]["Vulnerabilities"]=[{"VulnerabilityID":"TEST-"+str(i),"Severity":s}
            for i,s in enumerate(("LOW","MEDIUM","HIGH","CRITICAL","UNKNOWN"))]
        counts=review(self.report,SBOM,IMAGE,"alpine")
        self.assertEqual(counts["HIGH"]+counts["CRITICAL"],2)
        self.assertEqual(sum(counts.values()),5)
    def test_reject_incomplete_and_wrong_image(self):
        for alteration in ("wrong-image","no-os","empty-results","missing-packages","eol","bad-vulnerability"):
            p=copy.deepcopy(self.report)
            if alteration=="wrong-image":p["Metadata"]["ImageID"]="sha256:"+"b"*64
            elif alteration=="no-os":p["Metadata"]["OS"]["Family"]="debian"
            elif alteration=="empty-results":p["Results"]=[]
            elif alteration=="missing-packages":p["Results"][0].pop("Packages")
            elif alteration=="eol":p["Metadata"]["OS"]["EOSL"]=True
            else:p["Results"][0]["Vulnerabilities"]=[{"VulnerabilityID":"test","Severity":"BAD"}]
            with self.assertRaises(ValueError,msg=alteration):review(p,SBOM,IMAGE,"alpine")
        with self.assertRaises(ValueError):review(self.report,{},IMAGE,"alpine")
