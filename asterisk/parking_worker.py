"""Read-only, privacy-preserving snapshots of explicitly assigned parking lots."""
from pathlib import Path
import re
import subprocess
import sys
import time
from supervisor_worker import cli, publish, read_json

BASES = {str(n) for n in range(700, 861, 20)}
SNAPSHOT = re.compile(r"revision-[A-Za-z0-9_-]{1,80}")


def validate_policy(policy):
    if (type(policy) is not dict or set(policy) != {"revision", "lots"}
            or type(policy["revision"]) is not int or policy["revision"] < 0
            or type(policy["lots"]) is not list
            or any(type(x) is not str or x not in BASES for x in policy["lots"])
            or len(set(policy["lots"])) != len(policy["lots"])):
        raise ValueError("invalid parking policy")
    return policy


def lot_name(base):
    if base not in BASES:
        raise ValueError("invalid lot")
    return "default" if base == "700" else "pbx-lot-" + base


def parse(text, base):
    """Validate the complete fixed Asterisk parking show <name> response.

    Only occupied space numbers leave this function, never channel metadata.
    Missing, partial, disabled, unexpected or contradictory reports fail closed.
    """
    name = lot_name(base)
    if not isinstance(text, str) or len(text) > 16384:
        raise ValueError("invalid parking report")
    lines = [s.strip() for s in text.splitlines() if s.strip()]
    start = int(base) + 1
    context = "pbx-parked" if base == "700" else "pbx-parked-" + base
    timeout_context = "pbx-parking-timeout" if base == "700" else "pbx-parking-timeout-" + base
    expected = {
        "Parking Extension": base, "Parking Context": context,
        "Parking Spaces": f"{start}-{start+9}", "Comeback to Origin": "no",
        "Comeback Context": timeout_context, "Enabled": "yes", "Dynamic": "no",
    }
    keys = set(expected) | {"Parking Time", "Comeback Dial Time", "MusicOnHold Class"}
    if (len(lines) < 15 or lines[0] != "Parking Lot: " + name
            or not re.fullmatch(r"-{10,}", lines[1])
            or lines[12] != "Parked Calls" or not re.fullmatch(r"-{10,}", lines[13])):
        raise ValueError("incomplete parking report")
    fields = {}
    for line in lines[2:12]:
        key, sep, value = line.partition(":")
        key, value = key.strip(), value.strip()
        if not sep or key not in keys or key in fields:
            raise ValueError("unexpected lot field")
        fields[key] = value
    if set(fields) != keys or any(fields[key] != value for key, value in expected.items()):
        raise ValueError("parking lot configuration mismatch")
    for key in ("Parking Time", "Comeback Dial Time"):
        if not re.fullmatch(r"[0-9]{1,6} sec", fields[key]):
            raise ValueError("unexpected lot timing")
    rows = lines[14:]
    if rows == ["(none)"]:
        return []
    if not rows or len(rows) % 3 or len(rows) > 30:
        raise ValueError("incomplete parked call list")
    occupied = set()
    for i in range(0, len(rows), 3):
        m = re.fullmatch(r"Space\s*:\s*([0-9]{3})", rows[i])
        if (not m or not start <= int(m[1]) <= start+9 or m[1] in occupied
                or not re.fullmatch(r"Channel\s*:\s*\S+", rows[i+1])
                or not re.fullmatch(r"Parker Dial String\s*:.*", rows[i+2])):
            raise ValueError("unexpected parked call")
        occupied.add(m[1])
    return sorted(occupied)


class ParkingMonitor:
    def __init__(self, generated, telemetry, snapshot, runtime, run=cli, now=time.time):
        self.generated, self.telemetry, self.snapshot = map(Path, (generated, telemetry, snapshot))
        self.run, self.now = run, now
        if not SNAPSHOT.fullmatch(self.snapshot.name):
            raise ValueError("invalid snapshot")
        self.policy = validate_policy(read_json(Path(runtime)/"parking-status-policy.json"))

    def matches(self):
        return (self.generated/"current").resolve() == self.snapshot

    def tick(self):
        lots = {}
        for base in self.policy["lots"]:
            lots[base] = {"timestamp": None, "occupied": []}
            if not self.matches():
                continue
            stamp = int(self.now())
            try:
                occupied = parse(self.run("parking show " + lot_name(base)), base)
                if self.matches() and 0 <= self.now()-stamp <= 10:
                    lots[base] = {"timestamp": stamp, "occupied": occupied}
            except (OSError, ValueError, TypeError, subprocess.SubprocessError):
                pass
        if not self.matches():
            lots = {base: {"timestamp": None, "occupied": []} for base in lots}
        publish(self.telemetry/"parking-status.json", {
            "revision": self.policy["revision"], "snapshot": self.snapshot.name, "lots": lots})


def main():
    try:
        monitor = ParkingMonitor("/var/lib/pbx-config", "/telemetry", sys.argv[1], "/run/asterisk/pbx-active")
    except (OSError, ValueError, TypeError, KeyError, IndexError):
        return
    if not monitor.policy["lots"]:
        return
    while True:
        try:
            monitor.tick()
        except (OSError, ValueError, TypeError):
            pass
        time.sleep(3)


if __name__ == "__main__":
    main()
