"""Read explicitly approved HubSpot contact IDs into a PBX directory CSV.

No CRM writes, discovery, PBX credentials, unattended import, or data in logs.
The resulting file must be reviewed through the existing PBX import preview.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
from pathlib import Path
import re
import ssl
import urllib.error
import urllib.request

URL = "https://api.hubapi.com/crm/v3/objects/contacts/batch/read"
ID = re.compile(r"[1-9][0-9]{0,24}")
TOKEN = re.compile(r"[A-Za-z0-9._~+/=-]{16,4096}")
NUMBER = re.compile(r"\+[1-9][0-9]{6,14}")
PROPERTIES = ["firstname", "lastname", "phone"]
MAX_IDS = 100
MAX_RESPONSE = 256 * 1024


def read_protected(path, limit):
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError("Protected regular file required")
    with path.open("rb") as f:
        data = f.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Input exceeds limit")
    return data.decode("ascii")


def approved_ids(path):
    values = read_protected(path, 4096).splitlines()
    return validate_ids(values)


def validate_ids(values):
    if (not isinstance(values, list) or not 1 <= len(values) <= MAX_IDS
            or any(not isinstance(v, str) or not ID.fullmatch(v) for v in values)
            or len(set(values)) != len(values)):
        raise ValueError("Supply 1–100 unique explicit numeric contact IDs")
    return values


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, *args, **kwargs):
        raise urllib.error.HTTPError(req.full_url, 403, "Redirect refused", {}, None)


def request_batch(token, ids):
    # Destination is fixed; no environment proxies, redirects, or custom CA.
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}), NoRedirect(),
        urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    payload = {"inputs": [{"id": i} for i in ids], "properties": PROPERTIES}
    req = urllib.request.Request(
        URL, method="POST", data=json.dumps(payload).encode("ascii"),
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json",
                 "Accept": "application/json"})
    with opener.open(req, timeout=10) as res:
        if res.status != 200 or res.geturl() != URL:
            raise ValueError("Incomplete provider response")
        raw = res.read(MAX_RESPONSE + 1)
    if len(raw) > MAX_RESPONSE:
        raise ValueError("Provider response exceeds limit")

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate response property")
            result[key] = value
        return result
    return json.loads(raw, object_pairs_hook=unique)


def directory_csv(ids, result):
    ids = validate_ids(ids)
    if (type(result) is not dict or result.get("status") != "COMPLETE"
            or result.get("errors", []) != [] or result.get("numErrors", 0) != 0
            or type(result.get("results")) is not list
            or len(result["results"]) != len(ids)):
        raise ValueError("Provider batch is incomplete")
    rows = {}
    numbers = set()
    for row in result["results"]:
        if (type(row) is not dict or type(row.get("id")) is not str
                or row["id"] not in ids or row["id"] in rows
                or row.get("archived") is not False or type(row.get("properties")) is not dict):
            raise ValueError("Unexpected or archived record")
        p = row["properties"]
        # Ignore provider metadata and even unsolicited extra properties.
        names = [p.get("firstname"), p.get("lastname")]
        if any(n is not None and (type(n) is not str or len(n) > 60
                    or not all(ch.isprintable() for ch in n)) for n in names):
            raise ValueError("Invalid contact name")
        name = " ".join(n.strip() for n in names if n and n.strip())
        # Refuse spreadsheet formula-like names rather than changing them.
        if not 1 <= len(name) <= 60 or name.startswith(("=", "+", "-", "@")):
            raise ValueError("Invalid contact name")
        number = p.get("phone")
        # Do not infer country, extension, dialing prefix, or normalize ambiguous numbers.
        if type(number) is not str or not NUMBER.fullmatch(number) or number in numbers:
            raise ValueError("Invalid or duplicate international number")
        rows[row["id"]] = (name, number)
        numbers.add(number)
    if set(rows) != set(ids):
        raise ValueError("Missing approved record")
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\r\n")
    writer.writerow(("name", "number"))
    writer.writerows(rows[i] for i in ids)
    data = stream.getvalue().encode("utf-8")
    if len(data) > 65536:
        raise ValueError("Snapshot exceeds PBX CSV limit")
    return data


def export(token, ids, output, transport=request_batch):
    if not isinstance(token, str) or not TOKEN.fullmatch(token):
        raise ValueError("Invalid credential format")
    ids = validate_ids(ids)
    output = Path(output)
    if output.suffix.lower() != ".csv" or output.exists() or output.is_symlink():
        raise ValueError("A new CSV file is required")
    data = directory_csv(ids, transport(token, ids))
    # Create exclusively, with owner-only mode on POSIX. On Windows the operator
    # must supply a directory with restricted ACL inheritance.
    fd = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
    except BaseException:
        output.unlink(missing_ok=True)
        raise
    return len(ids)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--access-token-file", required=True)
    parser.add_argument("--approved-ids-file", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args(argv)
    try:
        token = read_protected(args.access_token_file, 4098).rstrip("\r\n")
        ids = approved_ids(args.approved_ids_file)
        count = export(token, ids, args.output)
    except (OSError, ValueError, TypeError, KeyError, UnicodeError, RecursionError):
        print(json.dumps({"result": "snapshot-failed", "exit_code": 1}))
        return 1
    print(json.dumps({"result": "snapshot-ready-for-review", "contacts": count, "exit_code": 0}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
