"""Validate exact-image Trivy/CycloneDX artifacts and gate HIGH/CRITICAL vulnerabilities."""
import json
import re
import sys
from collections import Counter
from pathlib import Path

DIGEST=re.compile(r"sha256:[0-9a-f]{64}")
SEVERITIES={"UNKNOWN","LOW","MEDIUM","HIGH","CRITICAL"}
MAX_REPORT_BYTES=64*1024*1024

def read_json(path):
    with path.open("rb") as f:data=f.read(MAX_REPORT_BYTES+1)
    if len(data)>MAX_REPORT_BYTES:raise ValueError("Oversized report")
    p=json.loads(data)
    if type(p)!=dict:raise ValueError("Missing report object")
    return p

def review(report,sbom,image_id,expected_os):
    if not DIGEST.fullmatch(image_id) or expected_os not in ("alpine","debian"):
        raise ValueError("Invalid scanned-image identity or expected OS")
    if report.get("ArtifactType")!="container_image":raise ValueError("Not a container image report")
    meta=report["Metadata"]
    if meta.get("ImageID")!=image_id:raise ValueError("Report does not match built image")
    os=meta["OS"]
    if os.get("Family")!=expected_os or not os.get("Name") or os.get("EOSL") is True:
        raise ValueError("OS detection failed, mismatched or reached end of support")
    if sbom.get("bomFormat")!="CycloneDX" or not sbom.get("specVersion") or not isinstance(sbom.get("components"),list) or not sbom["components"]:
        raise ValueError("SBOM absent or empty")
    results=report.get("Results")
    if not isinstance(results,list) or not results:raise ValueError("No vulnerability scan results")
    os_inventory=False;counts=Counter({s:0 for s in SEVERITIES})
    for result in results:
        if not isinstance(result,dict):raise ValueError("Invalid scan result")
        if result.get("Class")=="os-pkgs" and result.get("Type")==expected_os:
            if not isinstance(result.get("Packages"),list) or not result["Packages"]:raise ValueError("Missing OS package inventory")
            os_inventory=True
        rows=result.get("Vulnerabilities")
        if rows is None:continue
        if not isinstance(rows,list):raise ValueError("Invalid vulnerability report")
        for row in rows:
            if not isinstance(row,dict) or row.get("Severity") not in SEVERITIES or not row.get("VulnerabilityID"):
                raise ValueError("Invalid or unclassified vulnerability")
            counts[row["Severity"]]+=1
    if not os_inventory:raise ValueError("OS package result absent")
    return counts

def main():
    if len(sys.argv)!=3:
        print("Usage: image_gate.py REPORT_DIR alpine|debian",file=sys.stderr);return 2
    root=Path(sys.argv[1])
    try:
        image_id=(root/"image-id.txt").read_text().strip()
        counts=review(read_json(root/"vulnerabilities.json"),read_json(root/"sbom.cdx.json"),image_id,sys.argv[2])
    except (OSError,ValueError,KeyError,TypeError,AttributeError) as exc:
        print("Image-security evidence incomplete: "+str(exc),file=sys.stderr);return 2
    print("Advisory rows (not deduplicated): "+", ".join(f"{k}={counts[k]}" for k in ("UNKNOWN","LOW","MEDIUM","HIGH","CRITICAL")))
    if counts["HIGH"] or counts["CRITICAL"]:
        print("High/critical findings require review and remediation; no exceptions are configured.",file=sys.stderr);return 1
    print("Image advisory gate passed; retain reports for release review.")
    return 0
if __name__=="__main__":raise SystemExit(main())
