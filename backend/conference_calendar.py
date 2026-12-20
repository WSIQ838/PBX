"""Scoped upcoming one-off room bookings, and tentative iCalendar export."""
from datetime import datetime,timedelta,timezone
import hashlib
import time
from pydantic import Field, field_validator
from config import ConferenceBooking, StrictModel, validated_timezone


def upcoming(config,extension,now=None):
    now=time.time() if now is None else now
    rows=[]
    for room in config.conferences:
        if not room.booking_only or room.access_mode!="members-only" or extension not in room.members:continue
        for booking in room.bookings:
            start,end=booking.utc_interval(room.join_timezone)
            if end<=now:continue
            rows.append({"number":room.number,"name":room.name,"start":start,"end":end,
                         "role":"host" if extension in room.hosts else "participant"})
    rows.sort(key=lambda r:(r["start"],r["end"],r["number"]))
    latest_end=0
    for i,row in enumerate(rows):
        # Per-room intervals are already nonoverlapping. Touching half-open
        # windows are not conflicts. Only the assigned user's own rows appear.
        row["conflict"]=latest_end>row["start"] or (i+1<len(rows) and rows[i+1]["start"]<row["end"])
        latest_end=max(latest_end,row["end"])
    return rows


def date(epoch):return datetime.fromtimestamp(epoch,timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def escape(text):
    return text.replace("\\","\\\\").replace("\r\n","\\n").replace("\r","\\n").replace("\n","\\n").replace(";","\\;").replace(",","\\,")


def fold(line):
    # Names are validated ASCII. Fold according to 75-octet iCalendar lines.
    return "\r\n ".join([line[:75],*[line[n:n+74] for n in range(75,len(line),74)]] if len(line)>75 else [line])


def calendar(rows,namespace,now=None):
    stamp=date(time.time() if now is None else now)
    lines=["BEGIN:VCALENDAR","VERSION:2.0","PRODID:-//PBX//Private room bookings//EN","CALSCALE:GREGORIAN"]
    for row in rows:
        # Stable per-room-window identity, independent of PIN or user.
        key=hashlib.sha256(f'{namespace}:{row["number"]}:{row["start"]}:{row["end"]}'.encode()).hexdigest()[:32]
        lines.extend(["BEGIN:VEVENT",f"UID:{key}@pbx.invalid","DTSTAMP:"+stamp,
            "DTSTART:"+date(row["start"]),"DTEND:"+date(row["end"]),
            "SUMMARY:"+escape("PBX "+row["name"]+" — extension "+row["number"]).replace("—","-"),
            "DESCRIPTION:"+escape("Saved PBX booking; engine application not verified. Dial from your approved extension. Ask administrator for PIN separately."+
                (" This window overlaps another of your saved bookings." if row.get("conflict") else "")),
            "STATUS:TENTATIVE","CLASS:PRIVATE","END:VEVENT"])
    lines.append("END:VCALENDAR")
    return ("\r\n".join(fold(line) for line in lines)+"\r\n").encode("utf-8")


class RepeatBookings(StrictModel):
    first:ConferenceBooking
    timezone:str
    count:int=Field(ge=2,le=24)
    every_weeks:int=Field(default=1,ge=1,le=4)
    existing:list[ConferenceBooking]=Field(default_factory=list,max_length=24)
    _timezone=field_validator("timezone")(validated_timezone)


def repeat_preview(body:RepeatBookings):
    # Materialize a finite reviewed set of ordinary bookings, rather than
    # changing engine recurrence semantics or granting indefinite admission.
    first=datetime.strptime(body.first.start,"%Y-%m-%dT%H:%M")
    last=datetime.strptime(body.first.end,"%Y-%m-%dT%H:%M")
    entries={(b.start,b.end):b for b in body.existing}
    before=len(entries)
    if len(entries)!=len(body.existing):raise ValueError("Existing bookings contain duplicates")
    for i in range(body.count):
        delta=timedelta(weeks=i*body.every_weeks)
        b=ConferenceBooking(start=(first+delta).strftime("%Y-%m-%dT%H:%M"),
                            end=(last+delta).strftime("%Y-%m-%dT%H:%M"))
        entries[(b.start,b.end)]=b
    if len(entries)>24:raise ValueError("At most 24 bookings per room")
    rows=[]
    for b in entries.values():
        start,end=b.utc_interval(body.timezone)
        rows.append({**b.model_dump(),"utc_start":start,"utc_end":end})
    rows.sort(key=lambda r:(r["utc_start"],r["utc_end"]))
    if any(a["utc_end"]>b["utc_start"] for a,b in zip(rows,rows[1:])):
        raise ValueError("Bookings overlap")
    return {"bookings":rows,"added":len(entries)-before,"timezone":body.timezone}


class UtcBookingWindow(StrictModel):
    start:int=Field(strict=True,ge=946684800,lt=4102444800)
    end:int=Field(strict=True,ge=946684800,lt=4102444800)

class CalendarBookingImport(StrictModel):
    timezone:str
    windows:list[UtcBookingWindow]=Field(min_length=1,max_length=24)
    existing:list[ConferenceBooking]=Field(default_factory=list,max_length=24)
    _timezone=field_validator("timezone")(validated_timezone)


def calendar_import_preview(body:CalendarBookingImport):
    """Only numeric UTC intervals arrive from the local calendar parser."""
    from zoneinfo import ZoneInfo
    zone=ZoneInfo(body.timezone)
    entries={(b.start,b.end):b for b in body.existing}
    before=len(entries)
    if before!=len(body.existing):raise ValueError("Duplicate existing windows")
    for window in body.windows:
        if window.start%60 or window.end%60 or not 60<=window.end-window.start<=7*86400:
            raise ValueError("Invalid UTC booking interval")
        def local(epoch):
            return datetime.fromtimestamp(epoch,timezone.utc).astimezone(zone).strftime("%Y-%m-%dT%H:%M")
        b=ConferenceBooking(start=local(window.start),end=local(window.end))
        if b.utc_interval(body.timezone)!=(window.start,window.end):
            raise ValueError("Calendar window cannot be represented exactly in the room timezone")
        entries[(b.start,b.end)]=b
    if len(entries)>24:raise ValueError("At most 24 bookings")
    rows=[]
    for b in entries.values():
        start,end=b.utc_interval(body.timezone)
        rows.append({**b.model_dump(),"utc_start":start,"utc_end":end})
    rows.sort(key=lambda r:(r["utc_start"],r["utc_end"]))
    if any(a["utc_end"]>b["utc_start"] for a,b in zip(rows,rows[1:])):
        raise ValueError("Bookings overlap")
    return {"bookings":rows,"added":len(entries)-before,"timezone":body.timezone}
