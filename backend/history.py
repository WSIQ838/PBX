"""Read completed-call CSV records; no raw file or unauthenticated access."""
from __future__ import annotations
import csv
from pathlib import Path

MAX_BYTES = 512 * 1024
MAX_ROWS = 200


def recent_calls(path: Path) -> dict:
    try:
        with path.open("rb") as stream:
            size = stream.seek(0, 2)
            stream.seek(max(0, size - MAX_BYTES))
            if size > MAX_BYTES:
                stream.readline()  # Discard the leading partial record.
            text = stream.read(MAX_BYTES)
    except FileNotFoundError:
        return {"status": "no_data", "records": []}
    except OSError:
        return {"status": "unavailable", "records": []}
    # Ignore an incomplete trailing line while the engine is writing.
    lines = text.decode("utf-8", errors="replace").splitlines()
    if text and not text.endswith(b"\n"):
        lines = lines[:-1]
    rows = []
    for line in lines:
        try:
            fields = next(csv.reader([line], strict=True))
            if len(fields) < 16:
                continue
            duration, talk = int(fields[12]), int(fields[13])
            if duration < 0 or talk < 0 or talk > duration:
                continue
            rows.append({
                "source": fields[1][:100], "destination": fields[2][:100],
                "context": fields[3][:100], "start_utc": fields[9][:40],
                "duration_seconds": duration, "answered_seconds": talk,
                "disposition": fields[14][:50], "unique_id": fields[16][:100] if len(fields) > 16 else ""
            })
        except (ValueError, csv.Error, StopIteration):
            continue
    return {"status": "ok", "records": rows[-MAX_ROWS:][::-1]}
