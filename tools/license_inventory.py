"""Extract declared license evidence from build-specific SBOM / npm lock data.

This is not an SPDX legal-policy decision, license text collection or proof of
redistribution permission. Missing metadata remains explicitly unresolved.
"""
from __future__ import annotations
import json
import sys
from pathlib import Path

MAX_INPUT=20*1024*1024
MAX_ROWS=20000


def read(path):
    with Path(path).open("rb") as f:raw=f.read(MAX_INPUT+1)
    if len(raw)>MAX_INPUT:raise ValueError("Inventory input exceeds limit")
    def pairs(items):
        out={}
        for k,v in items:
            if k in out:raise ValueError("Duplicate JSON key")
            out[k]=v
        return out
    return json.loads(raw,object_pairs_hook=pairs)


def label(value,limit=1024):
    if not isinstance(value,str) or not value.strip() or len(value)>limit or not all(c.isprintable() for c in value):
        raise ValueError("Invalid inventory metadata")
    return value


def choices(value):
    if value is None:return []
    if not isinstance(value,list) or len(value)>64:raise ValueError("Invalid CycloneDX license choices")
    found=set()
    for entry in value:
        if not isinstance(entry,dict):raise ValueError("Invalid CycloneDX license entry")
        if "expression" in entry:found.add(label(entry["expression"]))
        elif "license" in entry and isinstance(entry["license"],dict):
            lic=entry["license"]
            value=lic.get("id") or lic.get("name")
            if value:found.add(label(value))
        else:raise ValueError("Invalid CycloneDX license entry")
    return sorted(found)


def sbom(data):
    if not isinstance(data,dict) or data.get("bomFormat")!="CycloneDX" or not isinstance(data.get("components"),list):
        raise ValueError("Expected CycloneDX inventory")
    rows=[]
    def visit(components,depth=0):
        if depth>16 or not isinstance(components,list):raise ValueError("Invalid nested SBOM components")
        for component in components:
            if len(rows)>=MAX_ROWS or not isinstance(component,dict):raise ValueError("Inventory row limit exceeded")
            name=label(component.get("name"));version=component.get("version")
            if version is not None:version=label(version)
            row={"name":name,"version":version,"purl":label(component["purl"],2048) if component.get("purl") else None,
                 "licenses":choices(component.get("licenses"))}
            rows.append(row)
            if "components" in component:visit(component["components"],depth+1)
    visit(data["components"])
    if not rows:raise ValueError("No SBOM components")
    return rows


def npm(data):
    if not isinstance(data,dict) or data.get("lockfileVersion")!=3 or not isinstance(data.get("packages"),dict):
        raise ValueError("Expected npm lockfile v3 packages")
    rows=[]
    for path,entry in data["packages"].items():
        if len(rows)>=MAX_ROWS or not isinstance(entry,dict):raise ValueError("Invalid npm lock entries")
        if path=="":
            name=label(entry.get("name") or data.get("name"))
        else:
            label(path,2048)
            name=label(entry.get("name") or path.rsplit("node_modules/",1)[-1])
        version=entry.get("version")
        if version is not None:version=label(version)
        license_value=entry.get("license")
        if isinstance(license_value,dict):license_value=license_value.get("type")
        licenses=[label(license_value)] if license_value else []
        rows.append({"name":name,"version":version,"path":path,"development":entry.get("dev") is True,
                     "project":path=="","licenses":licenses})
    if not rows:raise ValueError("No npm packages")
    return rows


def inventory(data,kind):
    rows=sbom(data) if kind=="sbom" else npm(data) if kind=="npm" else None
    if rows is None:raise ValueError("Unknown inventory input")
    rows.sort(key=lambda x:(x["name"].casefold(),x["version"] or "",x.get("path",""),x.get("purl") or ""))
    return {"source":kind,"components":len(rows),"missing_license_metadata":sum(not r["licenses"] for r in rows),
            "notice":"Unreviewed declared metadata only; incomplete metadata or a declared license is not redistribution approval.",
            "rows":rows}


def main():
    if len(sys.argv)!=4:
        raise SystemExit("Usage: license_inventory.py sbom|npm INPUT OUTPUT")
    try:
        report=inventory(read(sys.argv[2]),sys.argv[1])
        with Path(sys.argv[3]).open("x",encoding="utf-8") as f:json.dump(report,f,indent=2,ensure_ascii=True);f.write("\n")
    except (OSError,ValueError,TypeError,RecursionError):
        raise SystemExit("License evidence could not be created; check complete input and output path.")
    print(f"License evidence: {report['components']} rows; {report['missing_license_metadata']} without declared metadata.")


if __name__=="__main__":main()
