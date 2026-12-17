"""Read only the status report written by the engine container."""
from pathlib import Path
import time

MAX_BYTES = 128 * 1024


def engine_status(path: Path, now: float | None = None) -> dict:
    try:
        with path.open("rb") as stream:
            data = stream.read(MAX_BYTES + 1)
    except FileNotFoundError:
        return {"status": "waiting", "timestamp": None, "report": ""}
    except OSError:
        return {"status": "unavailable", "timestamp": None, "report": ""}
    if len(data) > MAX_BYTES:
        return {"status": "unavailable", "timestamp": None, "report": ""}
    try:
        timestamp, report = data.decode("utf-8", errors="replace").split("\n", 1)
        timestamp = int(timestamp)
    except ValueError:
        return {"status": "unavailable", "timestamp": None, "report": ""}
    age = (time.time() if now is None else now) - timestamp
    return {"status": "recent" if 0 <= age <= 60 else "stale", "timestamp": timestamp, "report": report}
