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


def deployment_status(path: Path, generated: Path, draft_revision: int, network: dict, now: float | None = None) -> dict:
    """Compare exact startup snapshot identity, not merely a same-numbered revision."""
    import json
    import re
    result = {"status":"not-generated","draft_revision":draft_revision,"generated_revision":None,
              "engine_revision":None,"timestamp":None,"snapshot":None}
    current=generated/"current"
    try:
        if not current.is_symlink():return result
        directory=current.resolve(strict=True)
        if directory.parent!=generated.resolve() or not re.fullmatch(r"revision-[A-Za-z0-9_-]{1,80}",directory.name):
            raise ValueError()
        with (directory/"revision.json").open("rb") as f:
            raw=f.read(8193)
        if len(raw)>8192:raise ValueError()
        metadata=json.loads(raw)
        if type(metadata.get("revision")) is not int:raise ValueError()
    except (OSError,ValueError,TypeError,AttributeError):
        return {**result,"status":"generated-unavailable"}
    result["generated_revision"]=metadata["revision"]
    result["snapshot"]=directory.name
    if metadata.get("network")!=network:
        return {**result,"status":"network-changed"}
    status=engine_status(path,now)
    result["timestamp"]=status["timestamp"]
    if status["status"]!="recent":
        return {**result,"status":"engine-"+status["status"]}
    identity=re.search(r"^Snapshot identity at startup: (revision-[A-Za-z0-9_-]{1,80})$",status["report"],re.M)
    startup=re.search(r"^Snapshot metadata at startup: (.{1,8192})$",status["report"],re.M)
    if not identity or not startup:
        return {**result,"status":"startup-unconfirmed"}
    try:
        engine_metadata=json.loads(startup[1])
        if type(engine_metadata.get("revision")) is not int:raise ValueError()
    except (ValueError,TypeError,AttributeError):
        return {**result,"status":"startup-unconfirmed"}
    result["engine_revision"]=engine_metadata["revision"]
    if identity[1]!=directory.name or engine_metadata!=metadata or current.resolve()!=directory:
        return {**result,"status":"restart-required"}
    return {**result,"status":"draft-pending" if metadata["revision"]!=draft_revision else "startup-matched"}

def dashboard_summary(snapshot: dict) -> dict:
    """Report only bounded, unambiguous counters from fresh engine telemetry."""
    import re
    result={"status":snapshot["status"],"timestamp":snapshot["timestamp"],
            "active_channels":None,"active_calls":None,"calls_processed":None}
    if snapshot["status"]!="recent":
        return result
    report=snapshot.get("report","")
    sections=re.findall(r"(?ms)^=== Active channels ===[ \t]*\n(.*?)(?=^=== [^\n]+ ===[ \t]*$|\Z)",report)
    if len(sections)!=1:
        return result
    for key,pattern in (("active_channels",r"(\d+) active channels?"),
                        ("active_calls",r"(\d+) active calls?"),
                        ("calls_processed",r"(\d+) calls processed")):
        matches=re.findall(r"(?m)^"+pattern+r"[ \t]*$",sections[0])
        if len(matches)==1 and len(matches[0])<=12:
            result[key]=int(matches[0])
    return result
