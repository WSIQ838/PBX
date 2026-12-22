"""Run one scheduled, verified-startup branch health report from protected JSON.

No enrollment, credential rotation, package pull, selection, or activation is
performed. Intended for an explicitly installed local systemd timer.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from branch_health import PROJECT, expected_numbers
from branch_lifecycle import parse_json, protected_dir, read_file
from publish_branch_health import endpoint, main as publish

FIELDS={"format","origin","ca_file","credential_file","project","extensions","lifecycle_root","tls_dir"}
MAX_CONFIG=8192


def absolute_path(raw):
    if (type(raw) is not str or not 1<=len(raw)<=1024
            or any(ord(c)<32 or ord(c)==127 for c in raw)):
        raise ValueError("Invalid local path")
    path=Path(raw)
    if not path.is_absolute() or str(path)!=raw or ".." in path.parts:
        raise ValueError("Use a canonical absolute local path")
    return path


def load_config(path):
    path=absolute_path(str(path))
    protected_dir(path.parent)
    data=parse_json(read_file(path,MAX_CONFIG))
    if (type(data) is not dict or data.keys()!=FIELDS or type(data["format"]) is not int
            or data["format"]!=1 or type(data["origin"]) is not str
            or type(data["project"]) is not str or not PROJECT.fullmatch(data["project"])
            or type(data["extensions"]) is not list
            or any(type(n) is not str for n in data["extensions"])):
        raise ValueError("Invalid monitor configuration")
    endpoint(data["origin"])
    expected_numbers(data["extensions"])
    for key in ("ca_file","credential_file","lifecycle_root","tls_dir"):
        absolute_path(data[key])
    # Credential file stays protected and independent of this configuration.
    # The publisher itself validates and opens it immediately before sending.
    return data


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config",required=True,help="Owner-only local monitor JSON")
    args=parser.parse_args(argv)
    try:
        data=load_config(args.config)
    except (OSError,ValueError,TypeError,OverflowError,RecursionError):
        print(json.dumps({"published":False,"status":"monitor-configuration-refused"}))
        return 3
    return publish(["--origin",data["origin"],"--ca-file",data["ca_file"],
        "--credential-file",data["credential_file"],"--project",data["project"],
        "--lifecycle-root",data["lifecycle_root"],"--tls-dir",data["tls_dir"],
        "--extensions",*data["extensions"]])


if __name__=="__main__":raise SystemExit(main())
