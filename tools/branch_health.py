"""Read-only, aggregate health observation for the standalone Linux gateway."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess

from build_branch_gateway import number

ROOT = Path(__file__).resolve().parents[1]
PROJECT = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
MAX_OUTPUT = 64 * 1024
REG = re.compile(r"core-reg-([1-9][0-9]{2,3})/sips:[^\s]+\s+core-auth-([1-9][0-9]{2,3})\s+(Registered|Unregistered|Rejected|Stopped)(?:\s+\(exp\. [0-9]+s( ago)?\))?")
CONTACT = re.compile(r"Contact:\s+((?:core-)?[1-9][0-9]{2,3})/sips?:\S+\s+[0-9a-fA-F]+\s+(?:Avail|Unavail|NonQual|Unknown|Created|Removed)\s+(?:nan|[0-9]+(?:\.[0-9]+)?)")


def expected_numbers(values):
    if not 1 <= len(values) <= 25:
        raise ValueError("Invalid scope size")
    result = set(map(number, values))
    if len(result) != len(values):
        raise ValueError("Duplicate extension")
    return result


def table(raw, row_pattern, header):
    if not isinstance(raw, str) or len(raw) > MAX_OUTPUT or not raw.strip():
        raise ValueError("Invalid CLI output")
    rows = []
    count = None
    seen_header = False
    for line in raw.strip().splitlines():
        line = line.strip()
        if not line or re.fullmatch(r"=+", line):
            continue
        if re.match(header, line) and not seen_header and not rows and count is None:
            seen_header = True
            continue
        footer = re.fullmatch(r"Objects found:\s+([0-9]+)", line)
        if footer and count is None and seen_header:
            count = int(footer[1])
            continue
        match = row_pattern.fullmatch(line)
        if not match or not seen_header or count is not None:
            raise ValueError("Unexpected CLI output")
        rows.append(match.groups())
    if not seen_header or count != len(rows):
        raise ValueError("Incomplete CLI table")
    return rows


def registrations(raw, expected):
    statuses = {}
    for ext, auth, status, expired in table(raw, REG, r"^<Registration/ServerURI"):
        if ext != auth or ext not in expected or ext in statuses:
            raise ValueError("Unexpected registration scope")
        # Asterisk can display a stale expiration during the registration
        # state transition. Never count an expired registration as active.
        statuses[ext] = status == "Registered" and expired is None
    if statuses.keys() != expected:
        raise ValueError("Incomplete registration scope")
    return sum(statuses.values())


def contacts(raw, expected):
    seen = set()
    for (identity,) in table(raw, CONTACT, r"^Contact:\s+<Aor/ContactUri"):
        if identity in seen or identity not in expected | {"core-" + n for n in expected}:
            raise ValueError("Unexpected contact scope")
        seen.add(identity)
    if not {"core-" + n for n in expected} <= seen:
        raise ValueError("Missing static upstream contact")
    return len(seen & expected)


def channel_counts(raw):
    if not isinstance(raw, str) or len(raw) > MAX_OUTPUT:
        raise ValueError("Invalid channel response")
    match = re.fullmatch(r"\s*([0-9]+) active channels?\s*\n\s*([0-9]+) active calls?\s*\n\s*([0-9]+) calls? processed\s*", raw)
    if not match:
        raise ValueError("Unexpected channel response")
    channels, calls, _ = map(int, match.groups())
    if calls > channels or channels > 1000000:
        raise ValueError("Inconsistent channel count")
    return channels, calls


def cli(project, command):
    if not PROJECT.fullmatch(project) or command not in (
        "pjsip show registrations", "pjsip show contacts", "core show channels count"
    ):
        raise ValueError("Invalid local observation")
    result = subprocess.run(
        ["docker", "compose", "--project-directory", str(ROOT), "-p", project,
         "-f", str(ROOT / "compose.branch-gateway.yaml"), "exec", "-T", "gateway",
         "asterisk", "-rx", command],
        cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, timeout=10, check=True
    )
    if len(result.stdout) > MAX_OUTPUT:
        raise ValueError("CLI output too large")
    return result.stdout.decode("utf-8", errors="strict")


def probe(project, values, read=cli):
    expected = expected_numbers(values)
    if not PROJECT.fullmatch(project):
        raise ValueError("Invalid project")
    issues = []
    report = {"timestamp_utc": datetime.now(timezone.utc).isoformat(), "project": project,
              "status": "unavailable", "expected_phones": len(expected),
              "upstream_registered": None, "desk_contacts": None,
              "active_channels": None, "active_calls": None, "issues": issues}
    for command, parser, fields, issue in (
        ("pjsip show registrations", lambda raw: (registrations(raw, expected),), ("upstream_registered",), "registration-observation-unavailable"),
        ("pjsip show contacts", lambda raw: (contacts(raw, expected),), ("desk_contacts",), "contact-observation-unavailable"),
        ("core show channels count", channel_counts, ("active_channels", "active_calls"), "channel-observation-unavailable"),
    ):
        try:
            result = parser(read(project, command))
            report.update(zip(fields, result))
        except (OSError, subprocess.SubprocessError, ValueError, OverflowError):
            issues.append(issue)
    if issues:
        return report, 2
    if report["upstream_registered"] != len(expected):
        issues.append("upstream-registration-incomplete")
    if report["desk_contacts"] != len(expected):
        issues.append("desk-registration-incomplete")
    report["status"] = "degraded" if issues else "healthy"
    return report, 1 if issues else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", default="pbx-branch")
    parser.add_argument("--extensions", nargs="+", required=True,
                        help="Exact expected desk extension set (1–25); no credential input")
    args = parser.parse_args(argv)
    try:
        report, code = probe(args.project, args.extensions)
    except ValueError:
        print(json.dumps({"status": "invalid-scope"}))
        return 2
    print(json.dumps(report, separators=(",", ":")))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
