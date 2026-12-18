"""Read-only, offline holiday import preview. Never downloads or changes an applied schedule."""
import csv
from datetime import date
import io
import json
import re
from typing import Literal
from pydantic import Field, model_validator
from config import StrictModel

MAX_SOURCE = 200_000
REGIONS = ("england-and-wales", "scotland", "northern-ireland")


class HolidayPreview(StrictModel):
    format: Literal["date-csv", "england-and-wales", "scotland", "northern-ireland"]
    first_year: int = Field(ge=2000, le=2099)
    last_year: int = Field(ge=2000, le=2099)
    source: str = Field(min_length=1, max_length=MAX_SOURCE)

    @model_validator(mode="after")
    def valid_range(self):
        if not self.first_year <= self.last_year <= self.first_year + 4:
            raise ValueError("Choose an inclusive date range of one to five years")
        return self


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON field")
        result[key] = value
    return result


def _day(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("Every date must use YYYY-MM-DD")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValueError("Invalid calendar date") from None


def _json_dates(source, region):
    # Use the official public response format, not a live fetch. Never retain
    # or expose the source event titles, notes, markup or unknown fields.
    try:
        data = json.loads(source, object_pairs_hook=_unique_object)
    except (json.JSONDecodeError, RecursionError, UnicodeError, ValueError):
        raise ValueError("Invalid holiday JSON") from None
    if not isinstance(data, dict) or set(data) != set(REGIONS):
        raise ValueError("Expected the full three-division GOV.UK holiday JSON")
    division = data.get(region)
    if not isinstance(division, dict) or division.get("division") != region:
        raise ValueError("Holiday division does not match the selected region")
    events = division.get("events")
    if not isinstance(events, list) or not 1 <= len(events) <= 1000:
        raise ValueError("Expected one to 1000 holiday events")
    result = []
    for event in events:
        if not isinstance(event, dict):
            raise ValueError("Invalid holiday event")
        result.append(_day(event.get("date")))
    return result


def _csv_dates(source):
    try:
        rows = csv.reader(io.StringIO(source, newline=""), strict=True)
        if next(rows, None) != ["date"]:
            raise ValueError("CSV must have one column named date")
        result = []
        for row in rows:
            if len(result) >= 1000 or len(row) != 1:
                raise ValueError("CSV must contain at most 1000 single-column dates")
            result.append(_day(row[0]))
        if not result:
            raise ValueError("CSV contains no dates")
        return result
    except csv.Error:
        raise ValueError("Malformed date CSV") from None


def preview_calendar(body: HolidayPreview):
    source = body.source.removeprefix("\ufeff")
    if len(source.encode("utf-8", errors="replace")) > MAX_SOURCE or "\x00" in source:
        raise ValueError("Holiday file is oversized or contains invalid data")
    dates = _csv_dates(source) if body.format == "date-csv" else _json_dates(source, body.format)
    # Holidays on the same day may have multiple official names; merge dates.
    chosen = sorted({d for d in dates if body.first_year <= d.year <= body.last_year})
    if not chosen or len(chosen) > 100:
        raise ValueError("Choose a range containing one to 100 unique closure dates")
    missing_years = sorted(set(range(body.first_year, body.last_year + 1)) - {d.year for d in chosen})
    # A generic CSV can intentionally contain no closures in some years, but
    # empty regional years indicate an incomplete downloaded range.
    if body.format != "date-csv" and missing_years:
        raise ValueError("The supplied regional file has no event for a selected year")
    return {"format": body.format, "dates": [d.isoformat() for d in chosen],
            "missing_years": missing_years, "count": len(chosen)}
