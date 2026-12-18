"""Strict CSV import of new phone extensions only; no secrets accepted from CSV."""
import csv
import io
from config import Configuration,Extension
from pydantic import ValidationError

MAX_CSV=16000

def parse_extensions(raw:str):
    if not isinstance(raw,str) or not 0<len(raw)<=MAX_CSV or "\x00" in raw:
        raise ValueError("CSV must be nonempty and at most 16,000 characters")
    try:
        reader=csv.reader(io.StringIO(raw.removeprefix("\ufeff"),newline=""),strict=True)
        if next(reader,None)!=["extension","name"]:
            raise ValueError("CSV header must be exactly extension,name")
        result=[];seen=set()
        for row in reader:
            if not row:continue
            if len(row)!=2:
                raise ValueError(f"CSV row {reader.line_num} must have exactly two fields")
            try:
                phone=Extension(number=row[0].strip(),name=row[1].strip())
            except ValidationError:
                raise ValueError(f"Invalid extension or name on CSV row {reader.line_num}") from None
            if phone.number in seen:
                raise ValueError(f"Duplicate extension on CSV row {reader.line_num}")
            seen.add(phone.number);result.append(phone)
            if len(result)>100:raise ValueError("CSV cannot contain more than 100 extensions")
        if not result:raise ValueError("CSV contains no extensions")
        return result
    except csv.Error:
        raise ValueError("Malformed CSV") from None


def plan(previous:Configuration,rows:list[Extension]):
    """Check the complete configuration, including service and reserved number collisions."""
    if len(previous.extensions)+len(rows)>100:
        raise ValueError("Import would exceed the 100 phone extension limit")
    if {e.number for e in previous.extensions}&{e.number for e in rows}:
        raise ValueError("Import contains an existing phone extension; no updates are allowed")
    data=previous.model_dump()
    data["extensions"] += [e.model_dump() for e in rows]
    try:return Configuration.model_validate(data)
    except ValidationError:
        raise ValueError("Import conflicts with service numbers, parking or other saved configuration") from None
