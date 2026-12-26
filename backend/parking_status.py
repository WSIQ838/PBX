"""Assigned-lot-only parking observations. Unknown is never inferred as empty."""
import json
import os
import re
import time

SNAPSHOT = re.compile(r"revision-[A-Za-z0-9_-]{1,80}")
MAX_AGE = 15


def report(store, path, revision, cfg, extension, now=None):
    selected = next((str(base) for base, lot in cfg.parking_map().items() if extension in lot.members), None)
    result = {"status": "unavailable" if selected else "disabled", "timestamp": None, "age_seconds": None, "occupied": []}
    if selected is None:
        return result
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as f:
            raw = f.read(8193)
        if len(raw) > 8192:
            raise ValueError()
        data = json.loads(raw)
        current = (store.generated/"current").resolve()
        expected = {str(base) for base in cfg.parking_map()}
        if (type(data) is not dict or set(data) != {"revision", "snapshot", "lots"}
                or type(data["revision"]) is not int or data["revision"] != revision
                or store.generated_revision() != revision
                or not SNAPSHOT.fullmatch(data["snapshot"]) or data["snapshot"] != current.name
                or type(data["lots"]) is not dict or set(data["lots"]) != expected):
            raise ValueError()
        row = data["lots"][selected]
        if type(row) is not dict or set(row) != {"timestamp", "occupied"} or type(row["timestamp"]) is not int:
            raise ValueError()
        age = (time.time() if now is None else now) - row["timestamp"]
        occupied = row["occupied"]
        slots = {str(n) for n in range(int(selected)+1, int(selected)+11)}
        if (not 0 <= age <= MAX_AGE or type(occupied) is not list or len(occupied) > 10
                or any(type(n) is not str or n not in slots for n in occupied)
                or len(set(occupied)) != len(occupied)
                or (store.generated/"current").resolve() != current or store.read()[0] != revision):
            raise ValueError()
        return {"status": "ready", "timestamp": row["timestamp"], "age_seconds": age, "occupied": sorted(occupied)}
    except (OSError, ValueError, KeyError, TypeError):
        return result
