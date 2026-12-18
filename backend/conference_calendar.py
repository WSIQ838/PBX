"""Scoped upcoming one-off room bookings, and tentative iCalendar export."""
from datetime import datetime,timezone
import hashlib
import time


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
