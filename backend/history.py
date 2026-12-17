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


def filter_calls(result, source="", destination="", disposition="", date_from=None, date_to=None):
    """Filter only the bounded, most recent CDR sample, not the full call ledger."""
    records=[]
    for row in result["records"]:
        if source and source not in row["source"]:
            continue
        if destination and destination not in row["destination"]:
            continue
        if disposition and disposition!=row["disposition"]:
            continue
        day=row["start_utc"][:10]
        if date_from and day < date_from.isoformat():
            continue
        if date_to and day > date_to.isoformat():
            continue
        records.append(row)
    answered=sum(x["disposition"]=="ANSWERED" for x in records)
    return {"status":result["status"],"sample_size":len(result["records"]), "records":records,
            "summary":{"records":len(records),"answered":answered,"other":len(records)-answered,
                       "answered_seconds":sum(x["answered_seconds"] for x in records)}}


def csv_report(records):
    """Prevent spreadsheet formula injection from untrusted SIP/CDR text."""
    import io
    fields=["start_utc","source","destination","context","duration_seconds","answered_seconds","disposition","unique_id"]
    out=io.StringIO(newline="")
    writer=csv.DictWriter(out,fieldnames=fields)
    writer.writeheader()
    def cell(value):
        if isinstance(value,str) and (value.lstrip().startswith(("=", "+", "-", "@")) or any(c in value for c in "\t\r\n")):
            return "'"+value
        return value
    for row in records:
        writer.writerow({k:cell(row[k]) for k in fields})
    return out.getvalue()
