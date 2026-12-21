"""Offline, explicitly mapped CDR normalization with exact preview approval.

Does not infer vendor schemas, call direction, time zone, currency, country
code, duration meaning, or billing units. No provider access or PBX writes.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone, timedelta
import hashlib
import io
import json
import os
from pathlib import Path
import re

from reconcile_carrier import BASE_FIELDS, CARRIER_FIELDS, MAX_BYTES, MAX_ROWS, UTC, records

MAX_MAP = 16384
OFFSET_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:Z|[+-]\d{2}:\d{2})")
NAIVE_UTC = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}")
DURATION = re.compile(r"[0-9]{1,12}")
HMS = re.compile(r"([0-9]{1,3}):([0-5][0-9]):([0-5][0-9])")


def text_field(value):
    return isinstance(value, str) and 1 <= len(value) <= 128 and all(c.isprintable() for c in value)


def timestamp(value, fmt):
    if fmt == "offset-rfc3339" and OFFSET_TIME.fullmatch(value) and not value.endswith("-00:00"):
        time = datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    elif fmt == "declared-utc-space" and NAIVE_UTC.fullmatch(value):
        time = datetime.fromisoformat(value).replace(tzinfo=timezone.utc)
    else:
        raise ValueError("Timestamp does not match approved format")
    return time


def absolute_utc(value):
    if not isinstance(value, str) or not UTC.fullmatch(value):
        raise ValueError("Bounds require exact UTC")
    return timestamp(value, "offset-rfc3339")


def seconds(value, fmt):
    if fmt in ("seconds", "milliseconds-exact") and DURATION.fullmatch(value):
        result = int(value)
        if fmt == "milliseconds-exact":
            if result % 1000:
                raise ValueError("Fractional connected seconds cannot be rounded")
            result //= 1000
    elif fmt == "hh:mm:ss":
        match = HMS.fullmatch(value)
        if not match:
            raise ValueError("Malformed exact connected duration")
        h, m, s = map(int, match.groups())
        result = h * 3600 + m * 60 + s
    else:
        raise ValueError("Invalid duration")
    if not 0 <= result <= 604800:
        raise ValueError("Duration out of bounds")
    return str(result)


def parse_mapping(raw):
    if not raw or len(raw) > MAX_MAP:
        raise ValueError("Mapping exceeds size limit")

    def unique(pairs):
        output = {}
        for k, v in pairs:
            if k in output:
                raise ValueError("Duplicate mapping property")
            output[k] = v
        return output

    m = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique)
    keys = {"kind", "header", "columns", "selectors", "time_format", "duration_format",
            "number_format", "start_utc", "end_utc", "currency"}
    if (type(m) is not dict or set(m) != keys or m["kind"] not in ("pbx", "carrier")
            or m["time_format"] not in ("offset-rfc3339", "declared-utc-space")
            or m["duration_format"] not in ("seconds", "milliseconds-exact", "hh:mm:ss")
            or m["number_format"] not in ("e164", "international-digits")
            or m["currency"] != ("USD" if m["kind"] == "carrier" else None)):
        raise ValueError("Unsupported mapping")
    header = m["header"]
    if (type(header) is not list or not 1 <= len(header) <= 128
            or any(not text_field(v) for v in header) or len(set(header)) != len(header)):
        raise ValueError("Specify the exact unique source header")
    fields = CARRIER_FIELDS if m["kind"] == "carrier" else BASE_FIELDS
    cols = m["columns"]
    if (type(cols) is not dict or set(cols) != set(fields)
            or any(not text_field(v) or v not in header for v in cols.values())
            or len(set(cols.values())) != len(cols)):
        raise ValueError("Each normalized field needs a distinct source column")
    selectors = m["selectors"]
    allowed = {"direction", "trunk", "disposition"} | ({"currency"} if m["kind"] == "carrier" else set())
    if (type(selectors) is not dict or not {"direction", "trunk", "disposition"} <= set(selectors)
            or not set(selectors) <= allowed):
        raise ValueError("Explicit direction, trunk and answered disposition selectors required")
    used = set(cols.values())
    for k, selector in selectors.items():
        if (type(selector) is not dict or set(selector) != {"column", "value"}
                or not text_field(selector["column"]) or selector["column"] not in header
                or not text_field(selector["value"]) or selector["column"] in used):
            raise ValueError("Selector requires a separate exact source column/value")
        if k == "currency" and selector["value"] != "USD":
            raise ValueError("Currency selection must be USD")
        used.add(selector["column"])
    start, end = absolute_utc(m["start_utc"]), absolute_utc(m["end_utc"])
    if not start < end or end-start > timedelta(days=31):
        raise ValueError("Review a bounded period of at most 31 days")
    return m, fields, start, end


def normalize(raw, mapping_raw):
    m, fields, start, end = parse_mapping(mapping_raw)
    if not raw or len(raw) > MAX_BYTES or b"\x00" in raw:
        raise ValueError("Source file exceeds input limits")
    reader = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
    if next(reader, None) != m["header"]:
        raise ValueError("Source header differs from approved mapping")
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\r\n")
    writer.writerow(fields)
    total = selected = 0
    for row in reader:
        total += 1
        if total > MAX_ROWS or len(row) != len(m["header"]):
            raise ValueError("Source row malformed or exceeds capacity")
        source = dict(zip(m["header"], row))
        if not all(source[s["column"]] == s["value"] for s in m["selectors"].values()):
            continue
        values = {key: source[m["columns"][key]] for key in fields}
        dt = timestamp(values["start_utc"], m["time_format"])
        if not start <= dt < end:
            raise ValueError("Selected row outside approved UTC interval")
        values["start_utc"] = dt.isoformat(timespec="seconds").replace("+00:00", "Z")
        values["answered_seconds"] = seconds(values["answered_seconds"], m["duration_format"])
        if m["number_format"] == "international-digits":
            if not re.fullmatch(r"[1-9][0-9]{6,14}", values["destination"]):
                raise ValueError("Expected complete international digits")
            values["destination"] = "+" + values["destination"]
        writer.writerow(values[k] for k in fields)
        selected += 1
    if not selected:
        raise ValueError("No rows match the reviewed selection")
    normalized = stream.getvalue().encode("utf-8")
    # Reuse exact validation of the existing reconciliation consumer.
    validated = records(normalized, m["kind"] == "carrier")
    if len(validated) != selected:
        raise ValueError("Unexpected normalization result")
    hashes = [hashlib.sha256(x).hexdigest() for x in (raw, mapping_raw, normalized)]
    digest = hashlib.sha256(("pbx-cdr-normalize/v1:" + ":".join(hashes)).encode("ascii")).hexdigest()
    return normalized, {"source_rows": total, "selected_rows": selected,
                        "excluded_rows": total-selected, "preview_digest": digest}


def read(path, limit):
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError("Protected regular input file required")
    with path.open("rb") as f:
        return f.read(limit+1)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True)
    parser.add_argument("--mapping", required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--expected-digest")
    args = parser.parse_args(argv)
    try:
        if bool(args.output) != bool(args.expected_digest):
            raise ValueError("Output requires the reviewed preview digest")
        result, summary = normalize(read(args.source, MAX_BYTES), read(args.mapping, MAX_MAP))
        if args.output:
            if (args.expected_digest != summary["preview_digest"] or args.output.suffix.lower() != ".csv"
                    or args.output.is_symlink()):
                raise ValueError("Output or approval does not match preview")
            fd = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(result)
                    f.flush()
                    os.fsync(f.fileno())
            except BaseException:
                args.output.unlink(missing_ok=True)
                raise
        summary["status"] = "written" if args.output else "preview"
        print(json.dumps(summary, separators=(",", ":")))
        return 0
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError, csv.Error):
        print(json.dumps({"status": "normalization-refused", "exit_code": 1}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
