"""Offline conservative comparison of operator-normalized PBX and carrier CDR exports."""
from __future__ import annotations

import argparse
from bisect import bisect_left, bisect_right
from collections import defaultdict
import csv
from datetime import datetime, timezone
from decimal import Decimal
import io
import json
import os
from pathlib import Path
import re
import sys

MAX_BYTES = 8 * 1024 * 1024
MAX_ROWS = 20_000
BASE_FIELDS = ("id", "start_utc", "destination", "answered_seconds")
CARRIER_FIELDS = BASE_FIELDS + ("charge_usd",)
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,99}")
PHONE = re.compile(r"\+[1-9][0-9]{6,14}")
UTC = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
SECONDS = re.compile(r"[0-9]{1,6}")
CHARGE = re.compile(r"[0-9]{1,7}(?:\.[0-9]{1,6})?")


def records(raw: bytes, carrier: bool):
    side = "Carrier" if carrier else "PBX"
    fields = CARRIER_FIELDS if carrier else BASE_FIELDS
    if not raw or len(raw) > MAX_BYTES or b"\x00" in raw:
        raise ValueError(f"{side} input must be UTF-8 CSV at most 8 MiB")
    try:
        reader = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        if tuple(next(reader, ())) != fields:
            raise ValueError(f"{side} CSV header must be exactly {','.join(fields)}")
        result = []
        seen = set()
        for row in reader:
            if len(row) != len(fields):
                raise ValueError(f"{side} row {reader.line_num}: wrong field count")
            rid, start, destination, seconds = row[:4]
            if not ID.fullmatch(rid) or rid in seen:
                raise ValueError(f"{side} row {reader.line_num}: invalid or duplicate ID")
            if not UTC.fullmatch(start) or not PHONE.fullmatch(destination) or not SECONDS.fullmatch(seconds):
                raise ValueError(f"{side} row {reader.line_num}: invalid UTC, destination or seconds")
            try:
                stamp = datetime.strptime(start, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            except ValueError:
                raise ValueError(f"{side} row {reader.line_num}: invalid UTC timestamp") from None
            duration = int(seconds)
            if not 0 <= duration <= 604800:
                raise ValueError(f"{side} row {reader.line_num}: duration outside supported range")
            amount = Decimal(0)
            if carrier:
                if not CHARGE.fullmatch(row[4]):
                    raise ValueError(f"{side} row {reader.line_num}: invalid nonnegative USD charge")
                amount = Decimal(row[4])
            seen.add(rid)
            result.append({"id": rid, "destination": destination, "epoch": int(stamp.timestamp()),
                           "seconds": duration, "charge": amount})
            if len(result) > MAX_ROWS:
                raise ValueError(f"{side} input exceeds {MAX_ROWS} rows")
        return result
    except (UnicodeDecodeError, csv.Error):
        raise ValueError(f"{side} input is not a valid UTF-8 CSV") from None


def index(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row["destination"]].append(row)
    result = {}
    for number, group in groups.items():
        ordered = sorted(group, key=lambda r: (r["epoch"], r["id"]))
        result[number] = ([r["epoch"] for r in ordered], ordered)
    return result


def candidates(row, groups, tolerance):
    times, rows = groups.get(row["destination"], ((), ()))
    left = bisect_left(times, row["epoch"] - tolerance)
    right = bisect_right(times, row["epoch"] + tolerance)
    return right - left, rows[left] if right-left == 1 else None


def compare(pbx_raw, carrier_raw, time_tolerance=5, duration_tolerance=2):
    if type(time_tolerance) is not int or not 0 <= time_tolerance <= 60:
        raise ValueError("Start tolerance must be 0–60 seconds")
    if type(duration_tolerance) is not int or not 0 <= duration_tolerance <= 60:
        raise ValueError("Duration tolerance must be 0–60 seconds")
    pbx, carrier = records(pbx_raw, False), records(carrier_raw, True)
    pi, ci = index(pbx), index(carrier)
    matches = []
    p_unmatched, p_ambiguous, c_unmatched, c_ambiguous = [], [], [], []
    matched_carrier = set()
    for p in pbx:
        count, c = candidates(p, ci, time_tolerance)
        if count == 0:
            p_unmatched.append(p["id"])
            continue
        if count != 1 or candidates(c, pi, time_tolerance)[0] != 1:
            p_ambiguous.append(p["id"])
            continue
        matched_carrier.add(c["id"])
        delta = c["seconds"] - p["seconds"]
        matches.append({"pbx_id": p["id"], "carrier_id": c["id"],
                        "start_delta_seconds": c["epoch"]-p["epoch"],
                        "answered_seconds_delta": delta, "carrier_charge_usd": format(c["charge"], "f"),
                        "duration_review": abs(delta) > duration_tolerance})
    for c in carrier:
        if c["id"] not in matched_carrier:
            (c_unmatched if candidates(c, pi, time_tolerance)[0] == 0 else c_ambiguous).append(c["id"])
    total = sum((c["charge"] for c in carrier), Decimal(0))
    matched_total = sum((c["charge"] for c in carrier if c["id"] in matched_carrier), Decimal(0))
    review_count = sum(m["duration_review"] for m in matches)
    return {
        "schema": "pbx-offline-carrier-comparison-v1",
        "start_tolerance_seconds": time_tolerance, "duration_tolerance_seconds": duration_tolerance,
        "requires_review": bool(not pbx or not carrier or p_unmatched or p_ambiguous or c_unmatched or c_ambiguous or review_count),
        "summary": {"pbx_rows": len(pbx), "carrier_rows": len(carrier), "unique_pairs": len(matches),
                    "duration_review_pairs": review_count, "pbx_unmatched": len(p_unmatched),
                    "pbx_ambiguous": len(p_ambiguous), "carrier_unmatched": len(c_unmatched),
                    "carrier_ambiguous": len(c_ambiguous),
                    "carrier_total_usd": format(total, "f"), "uniquely_paired_charge_usd": format(matched_total, "f"),
                    "unpaired_charge_usd": format(total-matched_total, "f")},
        "pairs": matches, "pbx_unmatched_ids": p_unmatched, "pbx_ambiguous_ids": p_ambiguous,
        "carrier_unmatched_ids": c_unmatched, "carrier_ambiguous_ids": c_ambiguous,
    }


def read(path):
    if not path.is_file():
        raise ValueError("Input must be an existing file")
    with path.open("rb") as f:
        return f.read(MAX_BYTES + 1)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pbx", type=Path)
    parser.add_argument("carrier", type=Path)
    parser.add_argument("output", type=Path, help="New JSON report; no overwrite")
    parser.add_argument("--start-tolerance", type=int, default=5)
    parser.add_argument("--duration-tolerance", type=int, default=2)
    args = parser.parse_args(argv)
    try:
        if args.pbx.resolve()==args.carrier.resolve() or os.path.samefile(args.pbx,args.carrier):
            raise ValueError("Provide two distinct input files")
        report = compare(read(args.pbx),read(args.carrier),args.start_tolerance,args.duration_tolerance)
        fd=os.open(args.output,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        try:
            with os.fdopen(fd,"w",encoding="utf-8") as f:
                json.dump(report,f,indent=2,ensure_ascii=True)
                f.write("\n")
        except BaseException:
            args.output.unlink(missing_ok=True)
            raise
    except ValueError as exc:
        print(f"Comparison refused: {exc}",file=sys.stderr)
        return 1
    except OSError:
        print("Comparison refused: could not read inputs or exclusively create report",file=sys.stderr)
        return 1
    print("Comparison written. Review ambiguous, missing and duration-difference entries locally.")
    return 2 if report["requires_review"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
