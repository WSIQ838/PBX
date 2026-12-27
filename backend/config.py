"""Validated configuration and pure Asterisk renderers. Never accept dialplan text."""
from __future__ import annotations

from datetime import date, datetime, timezone
from calendar import monthrange
import ipaddress
import json
import re
from typing import Annotated, Literal
from pydantic import BaseModel, Field, ConfigDict, field_validator, model_validator

EXT = r"[1-9][0-9]{2,3}"
SECRET = r"[A-Za-z0-9_.!@%+\-]{16,128}"
TRUNK_SECRET = r"[A-Za-z0-9_.!@%+\-]{1,128}"
DID = r"\+?[0-9]{7,15}"
NANP = r"(?:\+1|1)?[2-9][0-9]{2}[2-9][0-9]{6}"
INTERNATIONAL_EXACT = r"\+[2-9][0-9]{6,14}"
HOST = r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?"
USER = r"[A-Za-z0-9_.+\-]{1,80}"
RESERVED = {"911", "933", "112", "999", "988"}
DAYS = ("mon","tue","wed","thu","fri","sat","sun")
MONTHS = ("jan","feb","mar","apr","may","jun","jul","aug","sep","oct","nov","dec")


# Optional standard US nationwide federal-office observed-date closure policy.
# Weekdays are local to the schedule. The Dec 31 Friday rule covers a following
# Saturday Jan 1, not a separate year-end holiday. No actual-weekend closure.
US_OBSERVED_WINDOWS = (
    ("mon-fri","1","jan"), ("fri","31","dec"), ("mon","2","jan"),
    ("mon","15-21","jan"), ("mon","15-21","feb"), ("mon","25-31","may"),
    ("mon-fri","19","jun"), ("fri","18","jun"), ("mon","20","jun"),
    ("mon-fri","4","jul"), ("fri","3","jul"), ("mon","5","jul"),
    ("mon","1-7","sep"), ("mon","8-14","oct"),
    ("mon-fri","11","nov"), ("fri","10","nov"), ("mon","12","nov"),
    ("thu","22-28","nov"),
    ("mon-fri","25","dec"), ("fri","24","dec"), ("mon","26","dec"),
)


def matches(value: str, pattern: str, label: str) -> str:
    if not re.fullmatch(pattern, value):
        raise ValueError(f"invalid {label}")
    return value


def extension_number(v: str) -> str:
    matches(v, EXT, "extension number")
    if v in RESERVED:
        raise ValueError("reserved service or emergency number")
    return v


def hostname(v: str) -> str:
    matches(v, HOST, "SIP host")
    if ".." in v or any(not part or len(part) > 63 or part.startswith("-") or part.endswith("-") for part in v.split(".")):
        raise ValueError("invalid SIP host")
    return v


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)


class Extension(StrictModel):
    number: str
    name: str = Field(min_length=1, max_length=60)
    password: str = ""
    device_transport: Literal["deployment","desk-tls"] = Field(default="deployment",exclude_if=lambda value:value=="deployment")
    internal_transfer: bool = False
    native_refer: bool = False
    pickup_group: int = Field(default=0, ge=0, le=63)
    do_not_disturb: bool = False
    share_presence: bool = False
    share_blf: bool = False
    blf_targets: list[str] = Field(default_factory=list, max_length=20)
    forward_mode: Literal["off", "always", "unanswered"] = "off"
    forward_to: str = ""
    ring_timeout: int = Field(default=25, ge=5, le=90)

    @model_validator(mode="after")
    def valid_forward(self):
        if self.forward_mode == "off" and self.forward_to:
            raise ValueError("disabled forwarding cannot have a destination")
        if self.forward_mode != "off" and not self.forward_to:
            raise ValueError("enabled forwarding needs an internal destination")
        return self

    @field_validator("blf_targets")
    @classmethod
    def valid_blf_targets(cls, v):
        if len(set(v))!=len(v):raise ValueError("BLF targets must be unique")
        return [extension_number(n) for n in v]

    @field_validator("number")
    @classmethod
    def valid_number(cls, v): return extension_number(v)

    @field_validator("name")
    @classmethod
    def valid_name(cls, v):
        # Only a conservative allowlist enters caller-ID configuration.
        return matches(v, r"[A-Za-z0-9 ._\-']{1,60}", "display name")

    @field_validator("password")
    @classmethod
    def valid_password(cls, v):
        return matches(v, SECRET, "extension password (16+ supported characters)") if v else v


class Trunk(StrictModel):
    provider: Literal["generic","voxtelesys","twilio","telnyx"] = "generic"
    mode: Literal["registration", "ip", "digest"] = "registration"
    security: Literal["udp","tls-srtp"] = "udp"
    host: str
    port: int = Field(default=5060, ge=1, le=65535)
    max_concurrent: int = Field(default=0,ge=0,le=10)
    username: str = ""
    password: str = ""
    source_ips: list[str] = Field(min_length=1, max_length=20)
    caller_id: str
    contact_user: str = ""

    @field_validator("host")
    @classmethod
    def valid_host(cls, v): return hostname(v)

    @field_validator("username", "contact_user")
    @classmethod
    def valid_user(cls, v):
        return matches(v, USER, "SIP user") if v else v

    @field_validator("password")
    @classmethod
    def valid_password(cls, v):
        return matches(v, TRUNK_SECRET, "trunk password") if v else v

    @field_validator("caller_id")
    @classmethod
    def valid_cid(cls, v): return matches(v, DID, "caller ID")

    @field_validator("source_ips")
    @classmethod
    def valid_sources(cls, values):
        # Never accept a catch-all or private Docker subnet as provider identity.
        result = []
        for v in values:
            net = ipaddress.ip_network(v, strict=False)
            if net.version != 4 or net.prefixlen < 24 or not net.is_global:
                raise ValueError("provider source must be a public IPv4 address or /24-or-narrower CIDR")
            result.append(str(net))
        if len(set(result)) != len(result):
            raise ValueError("duplicate provider network")
        return result

    @model_validator(mode="after")
    def require_trunk_credentials(self):
        if self.mode in ("registration","digest") and not self.username:
            raise ValueError("credential authentication requires a username")
        if self.mode == "ip" and (self.password or self.username or self.contact_user):
            raise ValueError("IP authentication must not contain SIP credentials")
        if self.mode != "registration" and self.contact_user:
            raise ValueError("contact user is only used for registration")
        if self.security == "tls-srtp":
            # Require a DNS certificate identity, not a literal or single-label host.
            if not re.fullmatch(r"(?:[A-Za-z0-9][A-Za-z0-9-]*\.)+[A-Za-z][A-Za-z0-9-]*",self.host):
                raise ValueError("secure carrier requires a fully qualified certificate DNS hostname")
        if self.provider == "twilio":
            if self.mode == "registration":
                raise ValueError("Twilio Elastic SIP Trunking uses IP or INVITE digest authentication")
            matches(self.caller_id,r"\+[1-9][0-9]{6,14}","Twilio leading-plus caller ID")
        return self


class NamedTrunk(Trunk):
    identifier: str

    @field_validator("identifier")
    @classmethod
    def valid_identifier(cls, v):
        matches(v, r"[a-z][a-z0-9-]{1,23}", "trunk identifier")
        if v == "carrier" or v.endswith(("-auth", "-identify", "-registration")):
            raise ValueError("reserved trunk identifier")
        return v


class Inbound(StrictModel):
    did: str
    extension: str
    trunk: str = "carrier"

    @field_validator("did")
    @classmethod
    def valid_did(cls, v): return matches(v, DID, "inbound DID")

    @field_validator("extension")
    @classmethod
    def valid_extension(cls, v): return extension_number(v)


def validated_weekly_time(value: str) -> str:
    return matches(value, r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", "24-hour time")


def validated_timezone(value: str) -> str:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    matches(value, r"[A-Za-z][A-Za-z0-9_+\-/]{0,63}", "time zone")
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError("unknown IANA time zone") from exc
    return value


def weekly_windows(start, end, weekdays):
    """Inclusive local minute ranges; an overnight shift belongs to its starting day."""
    if start < end:
        return [(start, end, weekdays)]
    next_day = {"mon-fri":"tue-sat", "mon-sat":"tue-sun",
                "sat-sun":"sun-mon", "sun-sat":"sun-sat",
                **{day:DAYS[(i+1)%7] for i,day in enumerate(DAYS)}}
    return [(start, "23:59", weekdays), ("00:00", end, next_day[weekdays])]


class Outbound(StrictModel):
    extension: str
    dial: str
    destination: str
    number_format: Literal["nanp","international-e164"] = "nanp"
    accept_nanp_forms: bool = False
    trunk: str = "carrier"
    failover: str = ""
    mode: Literal["always", "scheduled", "disabled"] = "always"
    start: str = "09:00"
    end: str = "17:00"
    weekdays: Literal["mon-fri", "mon-sat", "sat-sun", "sun-sat"] = "mon-fri"
    timezone: str = "America/Los_Angeles"
    max_connected_seconds: int = Field(default=300, ge=30, le=3600)

    @field_validator("start", "end")
    @classmethod
    def valid_time(cls,v): return validated_weekly_time(v)

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls,v): return validated_timezone(v)

    @model_validator(mode="after")
    def valid_window(self):
        if self.start == self.end:
            raise ValueError("opening and closing times must differ")
        if self.number_format=="nanp":
            matches(self.dial,NANP,"explicit North American test number")
            matches(self.destination,NANP,"explicit North American provider destination")
        else:
            matches(self.dial,INTERNATIONAL_EXACT,"exact non-NANP international number with leading plus")
            if self.dial!=self.destination or self.accept_nanp_forms:
                raise ValueError("international test routes require identical dialed/provider numbers and no aliases")
            if self.mode=="always" or self.max_connected_seconds>300:
                raise ValueError("international routes must be scheduled or disabled with a maximum connected duration of 300 seconds")
        return self

    @field_validator("extension")
    @classmethod
    def valid_extension(cls, v): return extension_number(v)

    def dial_forms(self):
        if not self.accept_nanp_forms:return (self.dial,)
        digits=self.dial[-10:]
        return (digits,"1"+digits,"+1"+digits)


class Service(StrictModel):
    number: str
    name: str

    @field_validator("number")
    @classmethod
    def valid_number(cls, v): return extension_number(v)

    @field_validator("name")
    @classmethod
    def valid_name(cls, v): return matches(v, r"[A-Za-z0-9 ._\-']{1,60}", "service name")


class RingGroup(Service):
    members: list[str] = Field(min_length=1, max_length=30)
    strategy: Literal["parallel", "sequential"] = "parallel"
    agent_transfer: bool = False
    timeout: int = Field(default=25, ge=5, le=60)
    fallback: str = ""


class CallQueue(Service):
    members: list[str] = Field(min_length=1, max_length=30)
    strategy: Literal["ringall", "rrmemory", "leastrecent", "fewestcalls"] = "rrmemory"
    ring_timeout: int = Field(default=15, ge=5, le=45)
    max_wait: int = Field(default=90, ge=10, le=600)
    max_callers: int = Field(default=30, ge=1, le=100)
    wrapup_seconds: int = Field(default=0, ge=0, le=120)
    member_penalties: dict[str, Annotated[int, Field(ge=0, le=20)]] = Field(default_factory=dict, max_length=30)
    agent_controls: bool = False
    agent_transfer: bool = False
    dynamic_membership: bool = False
    supervisor_controls: bool = False
    agent_statistics: bool = False
    historical_statistics: bool = False
    live_wallboard: bool = False
    supervision_mode: Literal["disabled","listen","whisper","barge"] = "disabled"
    supervisors: list[str] = Field(default_factory=list,max_length=10)
    supervision_notice: str = ""
    hold_music: str = ""
    fallback: str = ""

    @field_validator("hold_music")
    @classmethod
    def valid_hold_music(cls,v):
        return matches(v,r"custom-[a-f0-9]{64}","uploaded queue hold audio") if v else ""

    @field_validator("supervision_notice")
    @classmethod
    def valid_supervision_notice(cls,v):
        return matches(v,r"custom-[a-f0-9]{64}","uploaded supervision disclosure") if v else ""

    @model_validator(mode="after")
    def valid_member_penalties(self):
        if not set(self.member_penalties) <= set(self.members):
            raise ValueError("queue penalties must refer to assigned agent extensions")
        if len(set(self.supervisors))!=len(self.supervisors) or set(self.supervisors)&set(self.members):
            raise ValueError("queue supervisors must be unique and separate from agents")
        if self.supervision_mode!="disabled" and (not self.supervisors or not self.supervision_notice):
            raise ValueError("queue listening requires approved supervisors and a supervision disclosure")
        if self.supervision_mode=="disabled" and (self.supervisors or self.supervision_notice):
            raise ValueError("clear supervisor assignments and notice when disabling supervision")
        return self


class Mailbox(StrictModel):
    extension: str
    pin: str = ""
    web_access: bool = False
    web_manage: bool = False
    email: str = ""
    email_attachment: bool = False

    @field_validator("email")
    @classmethod
    def valid_mail_address(cls,v):
        return matches(v,r"[A-Za-z0-9][A-Za-z0-9._+\-]{0,63}@[A-Za-z0-9][A-Za-z0-9.\-]{0,190}\.[A-Za-z]{2,24}","mailbox email") if v else ""

    @model_validator(mode="after")
    def valid_email_attachment(self):
        if self.web_manage and not self.web_access:
            raise ValueError("Web management requires web voicemail access")
        if self.email_attachment and not self.email:
            raise ValueError("Email attachment requires an approved mailbox email address")
        return self

    @field_validator("extension")
    @classmethod
    def valid_extension(cls, v): return extension_number(v)

    @field_validator("pin")
    @classmethod
    def valid_pin(cls, v): return matches(v, r"[0-9]{6,12}", "numeric voicemail PIN (6-12 digits)") if v else v


class ConferenceBooking(StrictModel):
    start: str
    end: str

    @field_validator("start","end")
    @classmethod
    def local_minute(cls,v):
        matches(v,r"20[0-9]{2}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}","local booking date and time")
        datetime.strptime(v,"%Y-%m-%dT%H:%M")
        return v

    def utc_interval(self,zone):
        from zoneinfo import ZoneInfo
        tz=ZoneInfo(zone)
        def seconds(local):
            naive=datetime.strptime(local,"%Y-%m-%dT%H:%M")
            candidates=set()
            for fold in (0,1):
                value=naive.replace(tzinfo=tz,fold=fold).astimezone(timezone.utc)
                if value.astimezone(tz).replace(tzinfo=None)==naive:
                    candidates.add(int(value.timestamp()))
            if len(candidates)!=1:
                raise ValueError("booking endpoint is ambiguous or nonexistent in selected timezone")
            return candidates.pop()
        start,end=seconds(self.start),seconds(self.end)
        if not 60<=end-start<=7*86400:
            raise ValueError("conference booking duration must be 1 minute to 7 days")
        return start,end


class Conference(Service):
    pin: str = ""
    max_members: int = Field(default=10, ge=2, le=50)
    participant_controls: bool = False
    moderator_controls: bool = False
    moderator_participant_removal: bool = False
    moderator_participant_audio: bool = False
    access_mode: Literal["pin", "members-only"] = "pin"
    members: list[str] = Field(default_factory=list, max_length=100)
    hosts: list[str] = Field(default_factory=list, max_length=100)
    host_pin: str = ""
    join_window_enabled: bool = False
    booking_only: bool = False
    exclusive_bookings: bool = False
    bookings: list[ConferenceBooking] = Field(default_factory=list,max_length=24)
    join_start: str = "09:00"
    join_end: str = "17:00"
    join_weekdays: Literal["mon-fri", "mon-sat", "sat-sun", "sun-sat"] = "mon-fri"
    join_timezone: str = "America/Los_Angeles"
    join_muted: bool = False
    session_limit_minutes: int = Field(default=0, ge=0, le=240)

    @model_validator(mode="after")
    def valid_participant_controls(self):
        if (self.access_mode=="members-only") != bool(self.members):
            raise ValueError("Members-only conferences require at least one member; PIN-only conferences must not specify members")
        if len(set(self.members))!=len(self.members):
            raise ValueError("Conference members must be unique")
        if (self.moderator_participant_removal or self.moderator_participant_audio) and (not self.moderator_controls or self.access_mode!="members-only" or not set(self.members)-set(self.hosts)):
            raise ValueError("Participant moderation requires moderated members-only rooms with non-host members")
        if self.moderator_participant_audio and not self.participant_controls:
            raise ValueError("Participant audio moderation requires member keypad mute controls")
        if len(set(self.hosts)) != len(self.hosts) or not set(self.hosts) <= set(self.members):
            raise ValueError("Conference hosts must be unique approved members")
        if self.host_pin and not self.hosts:
            raise ValueError("Host PIN requires assigned conference hosts")
        if self.pin and self.host_pin and self.pin == self.host_pin:
            raise ValueError("Conference host and participant PINs must differ")
        if (self.join_window_enabled or self.booking_only) and self.access_mode != "members-only":
            raise ValueError("Scheduled admission requires a members-only conference")
        if self.booking_only != bool(self.bookings):
            raise ValueError("Booking-only admission requires at least one booking; clear bookings when disabled")
        if self.booking_only and self.join_window_enabled:
            raise ValueError("Weekly and booking-only admission cannot be combined")
        if self.exclusive_bookings and not self.booking_only:
            raise ValueError("Exclusive booking membership requires one-off booking-only admission")
        windows=sorted(w.utc_interval(self.join_timezone) for w in self.bookings)
        if any(left[1]>right[0] for left,right in zip(windows,windows[1:])):
            raise ValueError("Conference bookings must not overlap")
        if self.join_start == self.join_end:
            raise ValueError("Conference admission opening and closing times must differ")
        if self.join_muted and not self.participant_controls:
            raise ValueError("Joining muted requires participant controls to allow self-unmute")
        return self

    @field_validator("pin", "host_pin")
    @classmethod
    def valid_pin(cls, v): return matches(v, r"[0-9]{6,12}", "numeric conference PIN (6-12 digits)") if v else v

    @field_validator("join_start", "join_end")
    @classmethod
    def valid_join_time(cls, v): return validated_weekly_time(v)

    @field_validator("join_timezone")
    @classmethod
    def valid_join_timezone(cls, v): return validated_timezone(v)


class MenuChoice(StrictModel):
    digit: str
    destination: str

    @field_validator("digit")
    @classmethod
    def valid_digit(cls, v): return matches(v, r"[0-9]", "IVR digit")

    @field_validator("destination")
    @classmethod
    def valid_destination(cls, v): return extension_number(v)


class AutoAttendant(Service):
    prompt: str = "beep"

    @field_validator("prompt")
    @classmethod
    def valid_prompt(cls, v):
        if v in {"beep", "vm-enter-num-to-call", "vm-extension"}:
            return v
        return matches(v, r"custom-[a-f0-9]{64}", "greeting identifier")

    timeout: int = Field(default=8, ge=3, le=30)
    choices: list[MenuChoice] = Field(min_length=1, max_length=10)
    fallback: str


class WeeklyShift(StrictModel):
    days: list[Literal["mon","tue","wed","thu","fri","sat","sun"]] = Field(min_length=1,max_length=7)
    start: str
    end: str

    @field_validator("start","end")
    @classmethod
    def valid_time(cls,v): return validated_weekly_time(v)

    @field_validator("days")
    @classmethod
    def valid_days(cls,v):
        if len(set(v))!=len(v):
            raise ValueError("duplicate weekday")
        return sorted(v,key=DAYS.index)

    @model_validator(mode="after")
    def valid_shift(self):
        if self.start==self.end:
            raise ValueError("shift opening and closing times must differ")
        return self


class BusinessHours(Service):
    start: str = "09:00"
    end: str = "17:00"
    weekdays: Literal["mon-fri", "mon-sat", "sat-sun", "sun-sat"] = "mon-fri"
    timezone: str = "America/Los_Angeles"
    closed_dates: list[str] = Field(default_factory=list, max_length=100)
    annual_closures: list[str] = Field(default_factory=list,max_length=100)
    recurring_closures: list[str] = Field(default_factory=list,max_length=50)
    holiday_calendar: Literal["none","us-federal-observed"] = "none"
    schedule_mode: Literal["standard","custom"] = "standard"
    shifts: list[WeeklyShift] = Field(default_factory=list,max_length=28)
    open_destination: str
    closed_destination: str

    @field_validator("start", "end")
    @classmethod
    def valid_time(cls, v): return validated_weekly_time(v)

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, v): return validated_timezone(v)

    @field_validator("closed_dates")
    @classmethod
    def valid_closed_dates(cls, values):
        for value in values:
            matches(value, r"[0-9]{4}-[0-9]{2}-[0-9]{2}", "closure date")
            date.fromisoformat(value)
        if len(set(values)) != len(values):
            raise ValueError("duplicate closure date")
        return sorted(values)

    @field_validator("annual_closures")
    @classmethod
    def valid_annual_closures(cls,values):
        for value in values:
            matches(value,r"[0-9]{2}-[0-9]{2}","annual closure month-day")
            date.fromisoformat("2000-"+value)  # Leap day is allowed; it only matches in leap years.
        if len(set(values))!=len(values):
            raise ValueError("duplicate annual closure date")
        return sorted(values)

    @field_validator("recurring_closures")
    @classmethod
    def valid_recurring_closures(cls, values):
        for value in values:
            matches(value,r"(?:0[1-9]|1[0-2]) (?:mon|tue|wed|thu|fri|sat|sun) (?:[1-4]|last)",
                    "recurring closure (MM weekday 1-4 or last)")
        if len(set(values)) != len(values):
            raise ValueError("duplicate recurring closure")
        return sorted(values)

    @model_validator(mode="after")
    def valid_interval(self):
        if self.start == self.end:
            raise ValueError("opening and closing times must differ")
        if len({(tuple(s.days),s.start,s.end) for s in self.shifts})!=len(self.shifts):
            raise ValueError("duplicate custom shift")
        return self

    def time_windows(self):
        if self.schedule_mode=="standard":
            return weekly_windows(self.start,self.end,self.weekdays)
        return list(dict.fromkeys(window for shift in self.shifts for day in shift.days
                                  for window in weekly_windows(shift.start,shift.end,day)))


class ParkingLot(StrictModel):
    members: list[str] = Field(min_length=2, max_length=100)
    timeout: int = Field(default=90, ge=30, le=300)
    fallback: str


class AdditionalParkingLot(ParkingLot):
    base: Literal[720, 740, 760, 780, 800, 820, 840, 860]


class RecordingPolicy(StrictModel):
    enabled: bool = False
    allow_deletion: bool = False
    members: list[str] = Field(default_factory=list,max_length=100)
    prompt: str = ""
    retention_days: int = Field(default=7,ge=1,le=30)
    max_connected_seconds: int = Field(default=900,ge=60,le=1800)
    queue_numbers: list[str] = Field(default_factory=list,max_length=20)
    queue_consent_prompt: str = ""
    queue_agent_prompt: str = ""
    queue_total_seconds: int = Field(default=900,ge=60,le=1800)

    @field_validator("prompt","queue_consent_prompt","queue_agent_prompt")
    @classmethod
    def valid_prompt(cls,v):
        return matches(v,r"custom-[a-f0-9]{64}","uploaded recording notice") if v else ""

    @model_validator(mode="after")
    def valid_recording(self):
        if len(self.members)!=len(set(self.members)):
            raise ValueError("duplicate recording member")
        if self.enabled and (len(self.members)<2 or not self.prompt):
            raise ValueError("recording requires two approved phone extensions and an uploaded notice")
        if len(set(self.queue_numbers))!=len(self.queue_numbers):
            raise ValueError("duplicate recorded queue")
        if self.queue_numbers and (not self.queue_consent_prompt or not self.queue_agent_prompt
                                    or self.queue_consent_prompt==self.queue_agent_prompt):
            raise ValueError("queue recording requires separate uploaded caller consent and agent notice prompts")
        return self


class OutboundAdmission(StrictModel):
    global_concurrent: int = Field(default=3,ge=1,le=10)
    extension_concurrent: int = Field(default=1,ge=1,le=3)
    extension_daily_attempts: int = Field(default=10,ge=1,le=100)
    minimum_attempt_gap: int = Field(default=30,ge=5,le=300)
    global_daily_reserved_seconds: int = Field(default=0,ge=0,le=864000)
    international_enabled: bool = False

    @model_validator(mode="after")
    def consistent_limits(self):
        if self.extension_concurrent>self.global_concurrent:
            raise ValueError("extension concurrency must not exceed global concurrency")
        if self.international_enabled and not self.global_daily_reserved_seconds:
            raise ValueError("international admission requires a nonzero global daily reserved-duration limit")
        return self


class Configuration(StrictModel):
    extensions: list[Extension] = Field(default_factory=list, max_length=100)
    trunk: Trunk | None = None
    additional_trunks: list[NamedTrunk] = Field(default_factory=list, max_length=15)
    inbound: list[Inbound] = Field(default_factory=list, max_length=100)
    outbound: list[Outbound] = Field(default_factory=list, max_length=100)
    outbound_admission: OutboundAdmission = Field(default_factory=OutboundAdmission)
    ring_groups: list[RingGroup] = Field(default_factory=list, max_length=50)
    queues: list[CallQueue] = Field(default_factory=list, max_length=50)
    mailboxes: list[Mailbox] = Field(default_factory=list, max_length=100)
    conferences: list[Conference] = Field(default_factory=list, max_length=50)
    auto_attendants: list[AutoAttendant] = Field(default_factory=list, max_length=50)
    business_hours: list[BusinessHours] = Field(default_factory=list, max_length=50)
    parking: ParkingLot | None = None
    additional_parking: list[AdditionalParkingLot] = Field(default_factory=list,max_length=8)
    recording: RecordingPolicy = Field(default_factory=RecordingPolicy)
    active_call_members: list[str] = Field(default_factory=list,max_length=100)

    @model_validator(mode="after")
    def references(self):
        numbers = {e.number for e in self.extensions}
        if len(numbers) != len(self.extensions):
            raise ValueError("duplicate extension number")
        if any(e.native_refer for e in self.extensions):
            # A native REFER may bridge dialogs without traversing ordinary
            # Dial admission. Keep the first supported policy strictly isolated.
            if (len(numbers)<3 or self.trunk or self.additional_trunks or self.inbound or self.outbound
                    or self.ring_groups or self.queues or self.mailboxes or self.conferences
                    or self.auto_attendants or self.business_hours or self.parking or self.additional_parking
                    or self.recording.enabled or self.recording.queue_numbers or self.active_call_members
                    or any(e.internal_transfer or e.pickup_group for e in self.extensions)):
                raise ValueError("Native SIP REFER requires an isolated direct-call-only PBX with at least three extensions, no trunks, services, recording, monitoring, pickup or feature transfers")

        if any(e.number in e.blf_targets or not set(e.blf_targets)<=numbers for e in self.extensions):
            raise ValueError("BLF targets must be other existing phone extensions")
        if (len(self.active_call_members)==1 or len(set(self.active_call_members))!=len(self.active_call_members)
                or not set(self.active_call_members)<=numbers):
            raise ValueError("Live call monitoring requires zero or at least two unique existing phone extensions")
        if not set(self.recording.members)<=numbers:
            raise ValueError("recording members must be existing phone extensions")
        if (self.recording.enabled or self.recording.queue_numbers) and any(e.pickup_group for e in self.extensions if e.number in self.recording.members):
            raise ValueError("recording members must not belong to a pickup group")
        forwarding = {e.number: e.forward_to for e in self.extensions if e.forward_mode != "off"}
        if not set(forwarding.values()) <= numbers:
            raise ValueError("forwarding requires an existing phone extension")
        for source in forwarding:
            visited = {source}
            target = forwarding[source]
            while target in forwarding:
                if target in visited:
                    raise ValueError("call forwarding cannot contain a cycle")
                visited.add(target)
                target = forwarding[target]
        trunks = self.trunk_map()
        if len({t.identifier for t in self.additional_trunks}) != len(self.additional_trunks):
            raise ValueError("duplicate trunk identifier")
        sources = []
        for identifier, trunk in trunks.items():
            for address in trunk.source_ips:
                network = ipaddress.ip_network(address)
                if any(other_id != identifier and network.overlaps(other) for other_id, other in sources):
                    raise ValueError("different trunks cannot share overlapping inbound provider networks")
                sources.append((identifier, network))
        if any(r.trunk not in trunks for r in self.inbound + self.outbound):
            raise ValueError("external routes require an existing trunk")
        if any(r.failover and (r.failover not in trunks or r.failover == r.trunk) for r in self.outbound):
            raise ValueError("failover requires a different existing trunk")
        for route in self.outbound:
            if any(trunks[t].provider=="twilio" for t in (route.trunk,route.failover) if t):
                matches(route.destination,r"\+[1-9][0-9]{6,14}","Twilio leading-plus destination")
        if self.outbound_admission.international_enabled:
            for route in self.outbound:
                if route.number_format!="international-e164" or route.mode=="disabled":
                    continue
                if any(trunks[t].max_concurrent<1 for t in (route.trunk,route.failover) if t):
                    raise ValueError("active international routes require local channel limits on primary and failover trunks")
                if route.max_connected_seconds>self.outbound_admission.global_daily_reserved_seconds:
                    raise ValueError("international route maximum duration exceeds the daily reservation limit")

        services = self.ring_groups + self.queues + self.conferences + self.auto_attendants + self.business_hours
        service_numbers = {item.number for item in services}
        if len(service_numbers) != len(services) or numbers & service_numbers:
            raise ValueError("extension and service numbers must be unique")
        lots = self.parking_map()
        if len(lots) != int(self.parking is not None) + len(self.additional_parking):
            raise ValueError("duplicate parking lot number")
        assigned = {}
        for base, lot in lots.items():
            members = set(lot.members)
            if len(members) != len(lot.members) or not members <= numbers:
                raise ValueError("parking members must be unique existing phone extensions")
            if lot.fallback not in members:
                raise ValueError("parking timeout destination must be a parking member")
            if members & assigned.keys():
                raise ValueError("a phone may belong to only one parking lot")
            if {str(n) for n in range(base,base+11)} & (numbers | service_numbers):
                raise ValueError(f"parking requires numbers {base}–{base+10} to be unused")
            assigned.update({member:base for member in members})
        # A pickup group can replace a ringing channel, so all its phones
        # must have the same parking assignment, including unassigned.
        groups = {}
        for e in self.extensions:
            if e.pickup_group:
                groups.setdefault(e.pickup_group,set()).add(assigned.get(e.number))
        if any(len(group)>1 for group in groups.values()):
            raise ValueError("pickup group cannot span different parking lots or unassigned phones")
        if (sum(r.max_members for r in self.conferences if r.moderator_participant_removal or r.moderator_participant_audio)>100
            or sum(len(r.members) for r in self.conferences if r.moderator_participant_removal or r.moderator_participant_audio)>500):
            raise ValueError("Participant moderation supports up to 100 configured participant positions and 500 member assignments")
        if sum(r.moderator_participant_audio for r in self.conferences)>10:
            raise ValueError("Participant audio moderation supports up to ten rooms")
        private_rooms={r.number for r in self.conferences if r.access_mode=="members-only"}
        if any(not set(r.members)<=numbers for r in self.conferences):
            raise ValueError("Conference members must be existing phone extensions")
        # Existing drafts are compatible by default. When either room opts in,
        # reject UTC-overlapping one-off bookings sharing a member. Weekly
        # windows and PIN-only rooms are not reservations.
        if any(room.exclusive_bookings for room in self.conferences):
            by_member = {}
            for room in self.conferences:
                if not room.booking_only:continue
                windows=[(*b.utc_interval(room.join_timezone),room.number,room.exclusive_bookings) for b in room.bookings]
                for member in room.members:
                    by_member.setdefault(member,[]).extend(windows)
            for windows in by_member.values():
                latest_any=(0,"")
                latest_exclusive=(0,"")
                for start,end,number,exclusive in sorted(windows):
                    prior=latest_any if exclusive else latest_exclusive
                    if prior[0]>start:
                        raise ValueError(f"Exclusive conference booking conflicts between rooms {prior[1]} and {number}")
                    if end>latest_any[0]:latest_any=(end,number)
                    if exclusive and end>latest_exclusive[0]:latest_exclusive=(end,number)

        if any(r.extension in private_rooms for r in self.inbound):
            raise ValueError("Members-only conferences cannot be inbound DID destinations")
        if any(m.fallback in private_rooms or any(c.destination in private_rooms for c in m.choices) for m in self.auto_attendants):
            raise ValueError("Members-only conferences cannot be IVR destinations")
        if any(h.open_destination in private_rooms or h.closed_destination in private_rooms for h in self.business_hours):
            raise ValueError("Members-only conferences cannot be schedule destinations")
        direct = numbers | {s.number for s in self.ring_groups + self.queues + self.conferences}
        menu_targets = direct | {s.number for s in self.auto_attendants}
        if any(r.extension not in numbers | service_numbers for r in self.inbound):
            raise ValueError("inbound route references an unknown destination")
        if any(r.extension not in numbers for r in self.outbound):
            raise ValueError("outbound route references an unknown extension")
        if sum(len(q.members) for q in self.queues if q.historical_statistics and q.agent_statistics)>250:
            raise ValueError("Historical agent reporting supports at most 250 queue/agent pairs")
        phones_by_number={e.number:e for e in self.extensions}
        for item in self.ring_groups + self.queues:
            if len(set(item.members)) != len(item.members) or not set(item.members) <= numbers:
                raise ValueError("group/queue members must be unique existing phone extensions")
            if item.fallback and item.fallback not in numbers:
                raise ValueError("group/queue fallback must be an existing phone extension")
            if item.agent_transfer and any(not phones_by_number[n].internal_transfer or phones_by_number[n].pickup_group for n in item.members):
                raise ValueError("service transfer requires every member to enable internal transfer and disable pickup")
        for q in self.queues:
            if q.supervision_mode=="disabled":continue
            if q.number not in self.recording.queue_numbers:
                raise ValueError("supervision requires the queue to use explicit caller consent")
            if not set(q.supervisors)<=numbers or any(phones_by_number[n].pickup_group for n in q.supervisors):
                raise ValueError("supervisors must be existing authenticated phones with no pickup group")
            if q.supervision_notice in (self.recording.queue_consent_prompt,self.recording.queue_agent_prompt):
                raise ValueError("supervision disclosure must be a separate uploaded notice")
        if self.recording.queue_numbers:
            selected=set(self.recording.queue_numbers)
            if not selected<={q.number for q in self.queues}:
                raise ValueError("recording policy references an unknown queue")
            for q in self.queues:
                if q.number not in selected:continue
                if not set(q.members)<=set(self.recording.members) or q.agent_transfer:
                    raise ValueError("recorded queues require approved agents and disabled service transfers")
                if self.recording.queue_total_seconds<=q.max_wait:
                    raise ValueError("recorded queue total duration must exceed maximum queue wait")
        if len({m.extension for m in self.mailboxes}) != len(self.mailboxes) or any(m.extension not in numbers for m in self.mailboxes):
            raise ValueError("mailboxes must belong to unique existing extensions")
        for menu in self.auto_attendants:
            if len({c.digit for c in menu.choices}) != len(menu.choices):
                raise ValueError("duplicate auto attendant digit")
            if menu.fallback not in direct or any(c.destination not in direct for c in menu.choices):
                raise ValueError("auto attendant destinations must be extensions, groups, queues or conferences")
        for hours in self.business_hours:
            if hours.open_destination not in menu_targets or hours.closed_destination not in menu_targets:
                raise ValueError("business hours destinations cannot be other schedules")
        if len({(r.trunk, r.did) for r in self.inbound}) != len(self.inbound):
            raise ValueError("duplicate inbound DID")
        route_forms=set()
        for route in self.outbound:
            for dial in route.dial_forms():
                key=(route.extension,dial)
                if key in route_forms:
                    raise ValueError("duplicate or overlapping outbound dial forms for extension")
                route_forms.add(key)
        return self

    def custom_prompts(self):
        custom={a.prompt for a in self.auto_attendants if a.prompt.startswith("custom-")}
        custom.update(p for p in (self.recording.prompt,self.recording.queue_consent_prompt,self.recording.queue_agent_prompt) if p)
        custom.update(q.supervision_notice for q in self.queues if q.supervision_notice)
        custom.update(q.hold_music for q in self.queues if q.hold_music)
        return custom

    def recording_members(self):
        if not self.recording.enabled:
            return set()
        return {e.number for e in self.extensions if e.number in self.recording.members
                and not e.do_not_disturb and not e.pickup_group}

    def parking_map(self):
        lots = {700:self.parking} if self.parking else {}
        lots.update({lot.base:lot for lot in self.additional_parking})
        return dict(sorted(lots.items()))

    def trunk_map(self) -> dict[str, Trunk]:
        return {**({"carrier": self.trunk} if self.trunk else {}),
                **{t.identifier: t for t in self.additional_trunks}}

    def with_secrets(self, previous: Configuration) -> Configuration:
        old = {e.number: e.password for e in previous.extensions}
        data = self.model_dump()
        for e in data["extensions"]:
            e["password"] = e["password"] or old.get(e["number"], "")
            if not e["password"]:
                raise ValueError("new extensions require a password")
        for key, identity in (("mailboxes", "extension"), ("conferences", "number")):
            old_pins = {getattr(item, identity): item.pin for item in getattr(previous, key)}
            for item in data[key]:
                item["pin"] = item["pin"] or old_pins.get(item[identity], "")
                if not item["pin"]:
                    raise ValueError("new mailboxes and conferences require a PIN")
        old_host_pins = {room.number: room.host_pin for room in previous.conferences if room.hosts}
        for room in data["conferences"]:
            if room["hosts"]:
                room["host_pin"] = room["host_pin"] or old_host_pins.get(room["number"], "")
                if not room["host_pin"]:
                    raise ValueError("New conference host assignments require a separate host PIN")
            else:
                room["host_pin"] = ""
        old_trunks = previous.trunk_map()
        trunks = [("carrier", data["trunk"])] if data["trunk"] else []
        trunks += [(t["identifier"], t) for t in data["additional_trunks"]]
        for identifier, t in trunks:
            if t["mode"] in ("registration","digest"):
                p = old_trunks.get(identifier)
                if not t["password"] and p and p.mode == t["mode"] and p.security == t["security"] and p.provider == t["provider"] and p.host == t["host"] and p.port == t["port"] and p.username == t["username"]:
                    t["password"] = p.password
                if not t["password"]:
                    raise ValueError("credential authentication requires a password")
        return Configuration.model_validate(data)

    def redacted(self) -> dict:
        data = self.model_dump()
        for e in data["extensions"]:
            e["password"] = ""
        if data["trunk"]:
            data["trunk"]["password"] = ""
        for t in data["additional_trunks"]:
            t["password"] = ""
        for key in ("mailboxes", "conferences"):
            for item in data[key]:
                item["pin"] = ""
        for room in data["conferences"]:
            room["host_pin"] = ""
        return data


class Network(StrictModel):
    external_host: str = ""
    sip_port: int = Field(default=5060, ge=1, le=65535)
    sip_security: Literal["udp", "tls-srtp", "wss-dtls"] = "udp"
    allow_secure_carriers: bool = False
    carrier_external_host: str = Field(default="", exclude_if=lambda value: not value)
    allow_desk_tls: bool = Field(default=False,exclude_if=lambda value:not value)
    ice_container_ip: str = ""
    ice_media_ip: str = ""
    turn_url: str = ""
    turn_relay_only: bool = False
    docker_subnet: str = "172.29.88.0/24"
    remote_phone_ip: str = ""

    @field_validator("external_host", "carrier_external_host")
    @classmethod
    def valid_external(cls, v): return hostname(v) if v else v

    @field_validator("docker_subnet")
    @classmethod
    def valid_subnet(cls, v):
        n = ipaddress.ip_network(v, strict=True)
        if n.version != 4 or not n.is_private:
            raise ValueError("private IPv4 Docker subnet required")
        return str(n)

    @model_validator(mode="after")
    def validate_webrtc_network(self):
        if self.remote_phone_ip:
            try:address=ipaddress.IPv4Address(self.remote_phone_ip)
            except ipaddress.AddressValueError as exc:raise ValueError("Remote phone bind requires an RFC1918 IPv4 address") from exc
            private=[ipaddress.ip_network(n) for n in ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16")]
            if (not any(address in n for n in private) or address in ipaddress.ip_network(self.docker_subnet)
                or str(address)!=self.external_host or self.sip_port!=5061 or self.sip_security!="tls-srtp" or self.allow_secure_carriers):
                raise ValueError("Remote phone lab requires internal-only TLS/SRTP on 5061 and a matching private host IP outside Docker")
        if self.allow_desk_tls and (self.sip_security!="wss-dtls" or self.sip_port==5063):
            raise ValueError("Private desk TLS requires WebRTC with a separate WSS port")
        mixed=self.sip_security=="wss-dtls" and self.allow_secure_carriers
        if self.allow_secure_carriers and (self.sip_security not in ("tls-srtp","wss-dtls") or not self.external_host):
            raise ValueError("Secure carrier mode requires explicit encrypted deployment and advertised host")
        if mixed and (not self.carrier_external_host or self.sip_port==5061):
            raise ValueError("Mixed WebRTC/carrier mode requires a separate advertised carrier host and WSS port")
        if self.carrier_external_host and not mixed:
            raise ValueError("Separate carrier host is only available in mixed WebRTC/carrier mode")
        if self.sip_security!="wss-dtls":
            if self.ice_container_ip or self.ice_media_ip or self.turn_url or self.turn_relay_only:
                raise ValueError("ICE/TURN is only available in the WebRTC lab")
            return self
        if not self.external_host:
            raise ValueError("WebRTC requires an advertised host matching the WSS certificate")
        if self.turn_url:
            match=re.fullmatch(r"turns:([A-Za-z0-9.-]{1,253}):5349\?transport=tcp",self.turn_url)
            if not match or not re.fullmatch(r"(?:[A-Za-z0-9][A-Za-z0-9-]*\.)+[A-Za-z][A-Za-z0-9-]*",hostname(match[1])):
                raise ValueError("TURN requires one approved TLS DNS hostname on TCP 5349")
        elif self.turn_relay_only:
            raise ValueError("Relay-only WebRTC requires an explicit TLS TURN endpoint")
        try:
            local=ipaddress.IPv4Address(self.ice_container_ip)
            media=ipaddress.IPv4Address(self.ice_media_ip)
        except ipaddress.AddressValueError as exc:
            raise ValueError("WebRTC needs explicit IPv4 container and host media addresses") from exc
        subnet=ipaddress.ip_network(self.docker_subnet)
        if local not in subnet or local in (subnet.network_address,subnet.broadcast_address):
            raise ValueError("WebRTC container IP must be usable in the configured Docker subnet")
        private=[ipaddress.ip_network(x) for x in ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16","127.0.0.0/8")]
        if not any(media in n for n in private) or media in subnet:
            raise ValueError("WebRTC media address must be private/loopback and outside the Docker subnet")
        return self

    def phone_connection(self,phone: Extension) -> tuple[str,str,int]:
        if phone.device_transport=="desk-tls":
            if not self.allow_desk_tls:
                raise ValueError("Desk TLS extension requires the explicit private desk overlay")
            return "tls-srtp",self.external_host,5063
        return self.sip_security,self.external_host,self.sip_port


def validate_carrier_security(config: Configuration, network: Network):
    for phone in config.extensions:network.phone_connection(phone)
    trunks=config.trunk_map().values()
    if network.sip_security=="udp":
        if any(t.security!="udp" for t in trunks):
            raise ValueError("TLS/SRTP trunks require the explicit secure carrier deployment")
    elif network.sip_security in ("tls-srtp","wss-dtls") and network.allow_secure_carriers:
        if any(t.security!="tls-srtp" for t in trunks):
            raise ValueError("All trunks must use TLS/SRTP in the secure carrier deployment")
    elif trunks:
        raise ValueError("This encrypted deployment is internal-only")


def render(config: Configuration, network: Network) -> dict[str, str]:
    tls = network.sip_security == "tls-srtp"
    web = network.sip_security == "wss-dtls"
    secure = tls or web
    mixed = web and network.allow_secure_carriers
    carrier_tls = tls or mixed
    validate_carrier_security(config,network)
    transport = "transport-wss" if web else "transport-tls" if tls else "transport-udp"
    native_refer = any(e.native_refer for e in config.extensions)
    config = config.with_secrets(Configuration())  # Require complete materialized secrets.
    p = [
        "; Generated by PBX. Do not edit.",
        "[global]", "type=global", "endpoint_identifier_order=ip,username",
        f"[{transport}]", "type=transport", "protocol=wss" if web else "protocol=tls" if tls else "protocol=udp",
        "bind=0.0.0.0" if web else "bind=0.0.0.0:5061" if tls else "bind=0.0.0.0:5060",
    ]
    if not web:
        p.append(f"local_net={network.docker_subnet}")
    if tls:
        p.extend(["method=tlsv1_2", "cert_file=/run/pbx-tls/sip.crt", "priv_key_file=/run/pbx-tls/sip.key",
                  "verify_client=no", "require_client_cert=no", "verify_server=yes"])
        if network.allow_secure_carriers:
            p.append("ca_list_file=/run/pbx-tls/carrier-ca.pem")
    if network.external_host and not web:
        p.extend([f"external_media_address={network.external_host}",
                  f"external_signaling_address={network.external_host}",
                  f"external_signaling_port={network.sip_port}"])
    if mixed:
        p.extend(["", "[transport-tls]", "type=transport", "protocol=tls", "bind=0.0.0.0:5061",
                  f"local_net={network.docker_subnet}", "method=tlsv1_2",
                  "cert_file=/run/pbx-tls/sip.crt", "priv_key_file=/run/pbx-tls/sip.key",
                  "verify_client=no", "require_client_cert=no", "verify_server=yes",
                  "ca_list_file=/run/pbx-tls/carrier-ca.pem",
                  f"external_media_address={network.carrier_external_host}",
                  f"external_signaling_address={network.carrier_external_host}",
                  "external_signaling_port=5061"])
    if network.allow_desk_tls:
        p.extend(["", "[transport-desk-tls]", "type=transport", "protocol=tls", "bind=0.0.0.0:5063",
                  f"local_net={network.docker_subnet}", "method=tlsv1_2",
                  "cert_file=/run/pbx-tls/sip.crt", "priv_key_file=/run/pbx-tls/sip.key",
                  "verify_client=no", "require_client_cert=no", "verify_server=yes",
                  f"external_media_address={network.ice_media_ip}",
                  f"external_signaling_address={network.external_host}", "external_signaling_port=5063"])
    carrier_transport = "transport-tls" if carrier_tls else transport
    def conference_route(room, host=False):
        menu=f",menu-{room.number}" if room.participant_controls else ""
        profile=("host-" if host else "user-")+room.number
        actions = ["Answer()",f"ConfBridge({room.number},bridge-{room.number},{profile}{menu})","Hangup()"]
        if room.booking_only:
            checks=["Set(PBX_BOOKING_NOW=${EPOCH})"]
            for start,end in sorted(w.utc_interval(room.join_timezone) for w in room.bookings):
                checks.append(f"GotoIf($[${{PBX_BOOKING_NOW}}>={start} & ${{PBX_BOOKING_NOW}}<{end}]?admit)")
            return checks+["Hangup(21)","(admit)"+actions[0],*actions[1:]]
        if room.join_window_enabled:
            checks=[f"GotoIfTime({start}-{end},{days},*,*,{room.join_timezone}?admit)"
                    for start,end,days in weekly_windows(room.join_start,room.join_end,room.join_weekdays)]
            return checks+["Hangup(21)","(admit)"+actions[0],*actions[1:]]
        return actions

    blf_sharing={e.number for e in config.extensions if e.share_blf}
    def allowed_blf(e):
        return sorted(set(e.blf_targets)&blf_sharing)

    for e in sorted(config.extensions, key=lambda e: e.number):
        n = e.number
        desk=e.device_transport=="desk-tls"
        p.extend(["", f"[{n}]", "type=endpoint", f"transport={'transport-desk-tls' if desk else transport}",
                  *(["webrtc=yes","dtls_auto_generate_cert=yes","media_encryption=dtls","media_encryption_optimistic=no",f"from_domain={network.external_host}"] if web and not desk else ["media_encryption=sdes", "media_encryption_optimistic=no"] if tls or desk else []),
                  *([f"media_address={network.ice_media_ip}", "bind_rtp_to_media_address=no","ice_support=no"] if desk else []),
                  *([f"media_address={network.remote_phone_ip}", "bind_rtp_to_media_address=no"] if network.remote_phone_ip else []),
                  f"context=phone-{n}",
                  *([f"subscribe_context=blf-{n}"] if allowed_blf(e) else []),
                  "disallow=all", "allow=ulaw,alaw", "dtmf_mode=rfc4733",
                  f"auth=auth-{n}", f"aors={n}", f'callerid="{e.name}" <{n}>',
                  "direct_media=no", "rtp_symmetric=yes", "force_rport=yes",
                  "rewrite_contact=yes", f"allow_transfer={'yes' if e.native_refer else 'no'}", "identify_by=username",
                  *([ "set_var=TRANSFER_CONTEXT=pbx-native-refer", "redirect_method=user"] if native_refer else []),
                  *([f"call_group={e.pickup_group}", f"pickup_group={e.pickup_group}"] if e.pickup_group else []),
                  *([f"mailboxes={n}@pbx"] if any(m.extension == n for m in config.mailboxes) else []),
                  "", f"[auth-{n}]", "type=auth", "auth_type=userpass",
                  f"username={n}", f"password={e.password}",
                  "", f"[{n}]", "type=aor", "max_contacts=1", "remove_existing=yes",
                  "qualify_frequency=60"])
    trunks = config.trunk_map()
    trunk_limits=any(t.max_concurrent for t in trunks.values())
    def endpoint(identifier):
        return "carrier" if identifier == "carrier" else "trunk-" + identifier
    def trunk_context(identifier):
        return "from-carrier" if identifier == "carrier" else "from-trunk-" + identifier
    for identifier, t in trunks.items():
        ep = endpoint(identifier)
        scheme="sips" if carrier_tls else "sip"
        p.extend(["", f"[{ep}]", "type=endpoint", f"transport={carrier_transport}",
                  *(["media_encryption=sdes","media_encryption_optimistic=no"] if carrier_tls else []),
                  f"context={trunk_context(identifier)}", "disallow=all", "allow=ulaw,alaw",
                  f"aors={ep}", "direct_media=no", "force_rport=yes", "rtp_symmetric=yes",
                  "rewrite_contact=yes", "allow_transfer=no", "identify_by=ip"])
        if t.mode in ("registration","digest"):
            p.append(f"outbound_auth={ep}-auth")
        p.extend(["", f"[{ep}]", "type=aor", f"contact={scheme}:{t.host}:{t.port}",
                  "qualify_frequency=60", "", f"[{ep}-identify]", "type=identify",
                  f"endpoint={ep}"])
        p.extend(f"match={ip}" for ip in t.source_ips)
        if t.mode in ("registration","digest"):
            p.extend(["", f"[{ep}-auth]", "type=auth", "auth_type=userpass",
                      f"username={t.username}", f"password={t.password}"])
        if t.mode == "registration":
            p.extend(["", f"[{ep}-registration]", "type=registration", f"transport={carrier_transport}",
                      f"outbound_auth={ep}-auth", f"server_uri={scheme}:{t.host}:{t.port}",
                      f"client_uri={scheme}:{t.username}@{t.host}:{t.port}",
                      f"contact_user={t.contact_user or t.username}", "retry_interval=60",
                      "expiration=300"])
    d = ["; Generated by PBX. Do not edit.", "[default]", "exten => s,1,Hangup(21)"]
    vm = ["; Generated by PBX.", "[general]", "format=wav", "maxmsg=50", "maxsecs=180",
          "minsecs=2", "maxlogins=3", "mailcmd=/usr/local/bin/pbx-voicemail-mail", "attach=no", "", "[pbx]"]
    q = ["; Generated by PBX.", "[general]", "persistentmembers=no"]
    conf = ["; Generated by PBX.", "[general]"]
    mailboxes = {m.extension: m for m in config.mailboxes}
    service_numbers = sorted(s.number for s in config.ring_groups + config.queues +
                             config.conferences + config.auto_attendants + config.business_hours)

    private_rooms={r.number:r for r in config.conferences if r.access_mode=="members-only"}
    phones = {e.number: e for e in config.extensions}
    lots = config.parking_map()
    park_members = {member:base for base,lot in lots.items() for member in lot.members}
    park = ["; Generated by PBX.", "[general]", "parkeddynamic=no"]

    def lot_name(base): return "default" if base==700 else f"pbx-lot-{base}"
    def lot_context(base): return "pbx-parked" if base==700 else f"pbx-parked-{base}"
    def lot_timeout(base): return "pbx-parking-timeout" if base==700 else f"pbx-parking-timeout-{base}"
    for base,lot in lots.items():
        park += ["", f"[{lot_name(base)}]", f"context={lot_context(base)}", f"parkext={base}", "parkext_exclusive=yes",
                 f"parkpos={base+1}-{base+10}", f"parkingtime={lot.timeout}", "comebacktoorigin=no",
                 f"comebackcontext={lot_timeout(base)}", "parkedcalltransfers=no", "parkedcallreparking=no",
                 "parkedcallrecording=no", "parkedcallhangup=no"]

    def direct_dial(n, caller=None, service_transfer=False):
        phone = phones[n]
        destination_context = "pbx-native-refer" if native_refer else "pbx-service-transfer" if service_transfer else "pbx-destinations"
        if phone.forward_mode == "always":
            return [f"Goto({destination_context},{phone.forward_to},1)"]
        if phone.do_not_disturb:
            if phone.forward_mode == "unanswered":
                return [f"Goto({destination_context},{phone.forward_to},1)"]
            return ([f"VoiceMail({n}@pbx,u)", "Hangup()"] if n in mailboxes else ["Hangup(17)"])
        # Native REFER is separately isolated; discard endpoint redirections.
        if native_refer:
            lines=["Set(__TRANSFER_CONTEXT=pbx-native-refer)",f"Dial(PJSIP/{n},{phone.ring_timeout},i)"]
            if phone.forward_mode == "unanswered":
                lines += ['GotoIf($["${DIALSTATUS}"="ANSWER"]?done)',f"Goto({destination_context},{phone.forward_to},1)","(done)Hangup()"]
            else:lines.append("Hangup()")
            return lines
        # DTMF transfer only: no external route contexts.
        flags = "" if service_transfer else (("t" if phone.internal_transfer else "") + ("T" if caller and phones[caller].internal_transfer else ""))
        # Only both members of the same lot receive parking bridge permissions.
        # __PARKINGLOT is inherited by the freshly dialed channel. Both parties
        # thus select the same fixed lot whichever presses the parking code.
        base = park_members.get(caller)
        parking_flags = "kK" if not flags and base is not None and park_members.get(n)==base else ""
        lines = ["Set(__TRANSFER_CONTEXT=pbx-internal-transfer)"] if flags else []
        if parking_flags:
            lines.append(f"Set(__PARKINGLOT={lot_name(base)})")
        dial_flags = "i" if service_transfer else flags or parking_flags
        lines += [f"Dial(PJSIP/{n},{phone.ring_timeout},{dial_flags})" if dial_flags else f"Dial(PJSIP/{n},{phone.ring_timeout})"]
        if phone.forward_mode == "unanswered":
            lines += ['GotoIf($["${DIALSTATUS}"="ANSWER"]?done)',
                      f"Goto({destination_context},{phone.forward_to},1)", "(done)Hangup()"]
        elif n in mailboxes:
            lines += ['GotoIf($["${DIALSTATUS}"="ANSWER"]?done)',
                      f"VoiceMail({n}@pbx,u)", "Hangup()", "(done)Hangup()"]
        else:
            lines += ["Hangup()"]
        return lines

    def secure_listener(actions,port,name):
        check='(tls_signal)GotoIf($["${REGEX("^[0-9.]+:PORT$" ${CHANNEL(pjsip,local_addr)})}"="1"]?tls_listener)'.replace("PORT",str(port))
        return ['GotoIf($["${CHANNEL(pjsip,secure)}"="1"]?tls_signal)',
                "Hangup(21)",check,"Hangup(21)",f"(tls_listener)NoOp(PBX secure {name} ingress)",*actions]

    desk_ingress=False
    def append_route(dest, actions):
        if desk_ingress:actions=secure_listener(actions,5063,"desk")
        for i, action in enumerate(actions):
            # Labels are generated exclusively by this renderer, never supplied by a caller.
            if action.startswith("("):
                d.append(" same => n" + action.replace(")", "),", 1))
            else:
                d.append(f"exten => {dest},1,{action}" if i == 0 else f" same => n,{action}")

    def fallback_action(target):
        return f"Goto(pbx-destinations,{target},1)" if target else "Hangup()"

    # Subscriber-specific hint-only contexts: no dial priorities, no
    # includes, no external/feature targets and no implicit shared hints.
    for e in sorted(config.extensions,key=lambda e:e.number):
        targets=allowed_blf(e)
        if targets:
            d.extend(["",f"[blf-{e.number}]",*(f"exten => {n},hint,PJSIP/{n}" for n in targets)])

    admission=config.outbound_admission
    for e in sorted(config.extensions, key=lambda e: e.number):
        if e.number in mailboxes:
            m=mailboxes[e.number]
            vm.append(f"{e.number} => {m.pin},{e.name}" + (f",{m.email},,attach={'yes' if m.email_attachment else 'no'}" if m.email else ""))
        d.extend(["", f"[phone-{e.number}]"])
        desk_ingress=e.device_transport=="desk-tls"
        for n in sorted(x.number for x in config.extensions):
            append_route(n, direct_dial(n, e.number))
        if not native_refer:append_route("*43", ["Answer()", "Echo()", "Hangup()"])
        if e.number in config.recording_members():
            recording=config.recording
            notice=f"/var/spool/asterisk/pbx-recordings/notice/{recording.prompt}"
            for target in sorted(config.recording_members()-{e.number}):
                # Never interpolate caller ID or a dialed string into the MixMonitor command.
                # The two extensions are validated constants; FILTER restricts the engine's ID.
                identifier=f"{e.number}-{target}-${{FILTER(0-9.,${{UNIQUEID}})}}"
                append_route("*49"+target,[f"GotoIf($[${{STAT(e,{notice}.wav)}}=1]?ready)", "Hangup(21)",
                    f"(ready)Set(PBX_REC_ID={identifier})",
                    "MixMonitor(/var/spool/asterisk/pbx-recordings/in-progress/${PBX_REC_ID}.wav,bB(15),/usr/local/bin/pbx-recordings finalize ${PBX_REC_ID})",
                    f"Dial(PJSIP/{target},{phones[target].ring_timeout},iA({notice}:{notice})S({recording.max_connected_seconds}))",
                    "StopMixMonitor()","Hangup()"])

        if e.pickup_group:
            append_route("*8", ["Pickup()", "Hangup()"])
        if e.number in park_members:
            base=park_members[e.number]
            for slot in range(base+1,base+11):
                append_route(str(slot), [f"Goto({lot_context(base)},{slot},1)"])
        for n in service_numbers:
            if n in private_rooms:
                # Scope admission to the authenticated endpoint's generated context,
                # not Caller ID or a caller-controlled variable. No common route.
                room=private_rooms[n]
                append_route(n, conference_route(room, host=e.number in room.hosts) if e.number in room.members else ["Hangup(21)"])
            else:
                append_route(n, [f"Goto(pbx-destinations,{n},1)"])
        # Supervision is possible only on the consent-marked agent leg, never
        # arbitrary extensions, ordinary calls or a service/transfer context.
        for queue in config.queues:
            if e.number not in queue.supervisors or queue.supervision_mode=="disabled":continue
            modes=[("*51","","listen")]
            if queue.supervision_mode in ("whisper","barge"):modes.append(("*52","w","whisper"))
            if queue.supervision_mode=="barge":modes.append(("*53","B","barge"))
            for target in sorted(queue.members):
                if phones[target].do_not_disturb:continue
                for code,flag,action in modes:
                    append_route(code+queue.number+"*"+target,["Answer()","Set(TIMEOUT(absolute)=120)",
                        f"Log(NOTICE,PBX consented queue supervision request {e.number} {queue.number} {target} {action})",
                        f"ChanSpy(PJSIP/{target}-,bESqg(pbxq{queue.number})x(0){flag})","Hangup()"])
        # Exact codes scoped to the authenticated SIP endpoint, not caller ID.
        for queue in config.queues:
            if e.number not in queue.members or e.do_not_disturb:
                continue
            commands = []
            if queue.agent_controls:
                commands += [
                    ("*45", f"PauseQueueMember(q-{queue.number},PJSIP/{e.number})", "PQMSTATUS", ("PAUSED",)),
                    ("*46", f"UnpauseQueueMember(q-{queue.number},PJSIP/{e.number})", "UPQMSTATUS", ("UNPAUSED",)),
                ]
            if queue.dynamic_membership:
                commands += [
                    ("*47", f"AddQueueMember(q-{queue.number},PJSIP/{e.number},{queue.member_penalties.get(e.number,0)})",
                     "AQMSTATUS", ("ADDED","MEMBERALREADY")),
                    ("*48", f"RemoveQueueMember(q-{queue.number},PJSIP/{e.number})",
                     "RQMSTATUS", ("REMOVED","NOTINQUEUE")),
                ]
            for code, app, status, successes in commands:
                checks = [f'GotoIf($["${{{status}}}"="{success}"]?ok)' for success in successes]
                append_route(code + queue.number, ["Answer()", app, *checks, "Playback(beeperr)", "Hangup()",
                    "(ok)Playback(beep)", "Hangup()"])
        if e.number in mailboxes:
            append_route("*97", [f"VoiceMailMain({e.number}@pbx)", "Hangup()"])
        for r in sorted((r for r in config.outbound if r.extension == e.number), key=lambda r: r.dial):
            # Optional exact NANP aliases share one route and all its admission
            # checks. No pattern matching or caller-controlled provider number.
            for alias in r.dial_forms():
                if alias!=r.dial:
                    append_route(alias,[f"Goto(phone-{e.number},{r.dial},1)"])
            if r.mode == "disabled" or (r.number_format=="international-e164" and not admission.international_enabled):
                append_route(r.dial, ["Hangup(21)"])
                continue
            t = trunks[r.trunk]
            actions = []
            allowed = ""
            if r.mode == "scheduled":
                for start, end, days in weekly_windows(r.start,r.end,r.weekdays):
                    actions.append(f"GotoIfTime({start}-{end},{days},*,*,{r.timezone}?allowed)")
                actions.append("Hangup(21)")
                allowed = "(allowed)"
            options = f"iS({r.max_connected_seconds})"
            budget_arg=f",{r.max_connected_seconds}" if admission.global_daily_reserved_seconds else ""
            actions += [f"{allowed}Gosub(pbx-paid-admission,s,1({e.number}{budget_arg}))",
                        'GotoIf($["${GOSUB_RETVAL}"="OK"]?permitted)',"Hangup(21)"]
            if trunk_limits:
                actions += [f"(permitted)Gosub(pbx-trunk-admission,s,1({r.trunk},{t.max_concurrent}))",
                            'GotoIf($["${GOSUB_RETVAL}"="OK"]?primary_ready)',"Hangup(21)",
                            f"(primary_ready)Set(CALLERID(num)={t.caller_id})"]
            else:actions += [f"(permitted)Set(CALLERID(num)={t.caller_id})"]
            actions += [f"Dial(PJSIP/{r.destination}@{endpoint(r.trunk)},45,{options})"]
            if r.failover:
                backup = trunks[r.failover]
                actions += ['GotoIf($["${DIALSTATUS}"="CHANUNAVAIL"]?backup)',"Hangup()"]
                if trunk_limits:
                    actions += [f"(backup)Gosub(pbx-trunk-admission,s,1({r.failover},{backup.max_concurrent}))",
                                'GotoIf($["${GOSUB_RETVAL}"="OK"]?backup_ready)',"Hangup(21)",
                                f"(backup_ready)Set(CALLERID(num)={backup.caller_id})"]
                else:actions += [f"(backup)Set(CALLERID(num)={backup.caller_id})"]
                actions += [f"Dial(PJSIP/{r.destination}@{endpoint(r.failover)},45,{options})"]
            append_route(r.dial, actions + ["Hangup()"])
        d.append("exten => s,1,Hangup(21)")
    desk_ingress=False
    budget=[]
    if admission.global_daily_reserved_seconds:
        budget=[
            'GotoIf($["${REGEX("^[0-9]{2,4}$" ${ARG2})}"!="1"]?denied_locked)',
            'GotoIf($[${ARG2}<30 | ${ARG2}>3600]?denied_locked)',
            'Set(PBX_BUDGET_EXISTS=${DB_EXISTS(pbx-paid-budget/global)})',
            'GotoIf($["${PBX_BUDGET_EXISTS}"="0"]?new_budget)',
            'GotoIf($["${PBX_BUDGET_EXISTS}"!="1"]?denied_locked)',
            'Set(PBX_BUDGET_PREVIOUS=${DB(pbx-paid-budget/global)})',
            'GotoIf($["${REGEX("^[0-9]{8}:[0-9]{1,6}$" ${PBX_BUDGET_PREVIOUS})}"!="1"]?denied_locked)',
            'Set(PBX_BUDGET_DAY=${CUT(PBX_BUDGET_PREVIOUS,:,1)})',
            'Set(PBX_BUDGET_USED=${CUT(PBX_BUDGET_PREVIOUS,:,2)})',
            'GotoIf($["${PBX_BUDGET_DAY}">"${PBX_DAY}"]?denied_locked)',
            'GotoIf($["${PBX_BUDGET_DAY}"="${PBX_DAY}"]?check_budget)',
            '(new_budget)Set(PBX_BUDGET_USED=0)',
            '(check_budget)Set(PBX_BUDGET_NEXT=$[${PBX_BUDGET_USED}+${ARG2}])',
            f'GotoIf($[${{PBX_BUDGET_NEXT}}>{admission.global_daily_reserved_seconds}]?denied_locked)',
            'Set(PBX_BUDGET_RECORD=${PBX_DAY}:${PBX_BUDGET_NEXT})',
            'Set(DB(pbx-paid-budget/global)=${PBX_BUDGET_RECORD})',
            'GotoIf($["${DB(pbx-paid-budget/global)}"!="${PBX_BUDGET_RECORD}"]?denied_locked)'
        ]
    d.extend(["", "[pbx-paid-admission]"])
    append_route("s",[
        # Only fixed authenticated extension arguments are generated; fail closed if
        # a required dialplan function returns an unexpected result.
        'GotoIf($["${REGEX("^[1-9][0-9]{2,3}$" ${ARG1})}"!="1"]?denied)',
        'Set(PBX_ADMIT_LOCK=${TRYLOCK(pbx-paid-admission)})',
        'GotoIf($["${PBX_ADMIT_LOCK}"!="1"]?denied)',
        'Set(PBX_GLOBAL_COUNT=${GROUP_COUNT(all@pbx-paid-global)})',
        'Set(PBX_EXT_COUNT=${GROUP_COUNT(${ARG1}@pbx-paid-ext)})',
        'GotoIf($["${REGEX("^[0-9]{1,5}$" ${PBX_GLOBAL_COUNT})}"!="1"]?denied_locked)',
        'GotoIf($["${REGEX("^[0-9]{1,5}$" ${PBX_EXT_COUNT})}"!="1"]?denied_locked)',
        f'GotoIf($[${{PBX_GLOBAL_COUNT}}>={admission.global_concurrent} | ${{PBX_EXT_COUNT}}>={admission.extension_concurrent}]?denied_locked)',
        'Set(PBX_NOW=${EPOCH})','Set(PBX_DAY=${STRFTIME(${PBX_NOW},UTC,%Y%m%d)})',
        'GotoIf($["${REGEX("^[0-9]{1,12}$" ${PBX_NOW})}"!="1"]?denied_locked)',
        'GotoIf($["${REGEX("^[0-9]{8}$" ${PBX_DAY})}"!="1"]?denied_locked)',
        'Set(PBX_EXISTS=${DB_EXISTS(pbx-paid-admission/${ARG1})})',
        'GotoIf($["${PBX_EXISTS}"="0"]?first_attempt)',
        'GotoIf($["${PBX_EXISTS}"!="1"]?denied_locked)',
        'Set(PBX_PREVIOUS=${DB(pbx-paid-admission/${ARG1})})',
        'GotoIf($["${REGEX("^[0-9]{8}:[0-9]{1,3}:[0-9]{1,12}$" ${PBX_PREVIOUS})}"!="1"]?denied_locked)',
        'Set(PBX_PREV_DAY=${CUT(PBX_PREVIOUS,:,1)})',
        'Set(PBX_COUNT=${CUT(PBX_PREVIOUS,:,2)})',
        'Set(PBX_LAST=${CUT(PBX_PREVIOUS,:,3)})',
        'GotoIf($["${PBX_PREV_DAY}">"${PBX_DAY}" | ${PBX_LAST}>${PBX_NOW}]?denied_locked)',
        f'GotoIf($[${{PBX_NOW}}-${{PBX_LAST}}<{admission.minimum_attempt_gap}]?denied_locked)',
        'GotoIf($["${PBX_PREV_DAY}"="${PBX_DAY}"]?check_daily)',
        '(first_attempt)Set(PBX_COUNT=0)',
        f'(check_daily)GotoIf($[${{PBX_COUNT}}>={admission.extension_daily_attempts}]?denied_locked)',
        *budget,
        'Set(PBX_COUNT=$[${PBX_COUNT}+1])',
        'Set(PBX_ADMISSION_RECORD=${PBX_DAY}:${PBX_COUNT}:${PBX_NOW})',
        'Set(DB(pbx-paid-admission/${ARG1})=${PBX_ADMISSION_RECORD})',
        'GotoIf($["${DB(pbx-paid-admission/${ARG1})}"!="${PBX_ADMISSION_RECORD}"]?denied_locked)',
        'Set(GROUP(pbx-paid-global)=all)',
        'Set(GROUP(pbx-paid-ext)=${ARG1})',
        'GotoIf($["${GROUP(pbx-paid-global)}"!="all" | "${GROUP(pbx-paid-ext)}"!="${ARG1}"]?denied_locked)',
        'Set(PBX_ADMIT_UNLOCK=${UNLOCK(pbx-paid-admission)})',
        'GotoIf($["${PBX_ADMIT_UNLOCK}"!="1"]?denied)',
        'Return(OK)',
        '(denied_locked)Set(PBX_ADMIT_UNLOCK=${UNLOCK(pbx-paid-admission)})',
        '(denied)Return(DENIED)'
    ])
    # Optional per-trunk outbound capacity, distinct from paid admission.
    # The same caller channel occupies one trunk group; unavailable-only
    # failover changes the group under the same mutex before its Dial.
    d.extend(["", "[pbx-trunk-admission]"])
    append_route("s",[
        'GotoIf($["${REGEX("^[a-z][a-z0-9-]{1,23}$" ${ARG1})}"!="1"]?denied)',
        'GotoIf($["${REGEX("^(0|[1-9]|10)$" ${ARG2})}"!="1"]?denied)',
        'Set(PBX_TRUNK_LOCK=${TRYLOCK(pbx-trunk-admission)})',
        'GotoIf($["${PBX_TRUNK_LOCK}"!="1"]?denied)',
        'Set(PBX_TRUNK_COUNT=${GROUP_COUNT(${ARG1}@pbx-trunk)})',
        'GotoIf($["${REGEX("^[0-9]{1,5}$" ${PBX_TRUNK_COUNT})}"!="1"]?denied_locked)',
        'GotoIf($[${ARG2}>0 & ${PBX_TRUNK_COUNT}>=${ARG2}]?denied_locked)',
        'Set(GROUP(pbx-trunk)=${ARG1})',
        'GotoIf($["${GROUP(pbx-trunk)}"!="${ARG1}"]?denied_locked)',
        'Set(PBX_TRUNK_UNLOCK=${UNLOCK(pbx-trunk-admission)})',
        'GotoIf($["${PBX_TRUNK_UNLOCK}"!="1"]?denied)',
        'Return(OK)',
        '(denied_locked)Set(PBX_TRUNK_UNLOCK=${UNLOCK(pbx-trunk-admission)})',
        '(denied)Return(DENIED)'
    ])
    for identifier in ["carrier"] + sorted(t.identifier for t in config.additional_trunks):
        d.extend(["", f"[{trunk_context(identifier)}]"])
        for r in sorted((r for r in config.inbound if r.trunk == identifier), key=lambda r: r.did):
            actions=direct_dial(r.extension) if r.extension in phones else [f"Goto(pbx-destinations,{r.extension},1)"]
            # IP identification does not restrict the incoming listener. In mixed
            # mode require secure SIP on the dedicated TLS listener before DID routing.
            if mixed:actions=secure_listener(actions,5061,"carrier")
            append_route(r.did,actions)
        d.append("exten => s,1,Hangup(21)")
    d.extend(["", "[pbx-destinations]"])
    for e in config.extensions:
        append_route(e.number, direct_dial(e.number))
    for group in config.ring_groups:
        fallback = (f"Goto(pbx-service-transfer,{group.fallback},1)" if group.agent_transfer and group.fallback else fallback_action(group.fallback))
        targets = [f"PJSIP/{n}" for n in group.members if not phones[n].do_not_disturb]
        if group.strategy == "parallel" and targets:
            targets = ["&".join(targets)]
        if not targets:
            append_route(group.number, [fallback])
            continue
        actions = ["Set(__TRANSFER_CONTEXT=pbx-service-transfer)"] if group.agent_transfer else []
        flags = ",it" if group.agent_transfer else ""
        for target in targets:
            actions += [f"Dial({target},{group.timeout}{flags})", 'GotoIf($["${DIALSTATUS}"="ANSWER"]?done)']
        append_route(group.number, actions + [fallback, "(done)Hangup()"])
    for queue in config.queues:
        ident = f"q-{queue.number}"
        q.extend(["", f"[{ident}]", f"strategy={queue.strategy}", f"timeout={queue.ring_timeout}",
                  "retry=5", "ringinuse=no", "joinempty=penalty,paused,invalid,unavailable",
                  "leavewhenempty=penalty,paused,invalid,unavailable", f"maxlen={queue.max_callers}",
                  f"wrapuptime={queue.wrapup_seconds}"])
        if queue.hold_music:
            q.append(f"musicclass=pbx-q-{queue.number}")
        ringback = "" if queue.hold_music else "r"
        active = [n for n in queue.members if not phones[n].do_not_disturb]
        if not queue.dynamic_membership:
            q.extend(f"member => PJSIP/{n},{queue.member_penalties.get(n,0)}" for n in active)
        transfer_setup = ["Set(__TRANSFER_CONTEXT=pbx-service-transfer)"] if queue.agent_transfer else []
        fallback = (f"Goto(pbx-service-transfer,{queue.fallback},1)" if queue.agent_transfer and queue.fallback else fallback_action(queue.fallback))
        queue_flags = ringback + ("it" if queue.agent_transfer else "")
        if active and queue.number in config.recording.queue_numbers:
            recording=config.recording
            consent=f"/var/spool/asterisk/pbx-recordings/notice/{recording.queue_consent_prompt}"
            agent=f"/var/spool/asterisk/pbx-recordings/notice/{recording.queue_agent_prompt}"
            recording_id=f"queue-{queue.number}-${{FILTER(0-9.,${{UNIQUEID}})}}"
            required=[consent,agent]
            queue_flags=ringback+"i"
            caller_notice,agent_notice=consent,agent
            if queue.supervision_mode!="disabled":
                supervision=f"/var/lib/pbx-config/current/prompts/{queue.supervision_notice}"
                required.append(supervision)
                caller_notice=supervision+"&"+consent
                agent_notice=agent+"&"+supervision
                queue_flags+=f"b(pbx-spy-{queue.number}^s^1)"
            notice_check=" & ".join(f"${{STAT(e,{p}.wav)}}=1" for p in required)
            append_route(queue.number,["Answer()",f"GotoIf($[{notice_check}]?consent:ordinary)",
                f"(consent)Playback({caller_notice})",'GotoIf($["${PLAYBACKSTATUS}"="SUCCESS"]?read:ordinary)',
                "(read)Set(PBX_QUEUE_CONSENT=)", "Read(PBX_QUEUE_CONSENT,,1,,1,8)",
                'GotoIf($["${READSTATUS}"="OK" & "${PBX_QUEUE_CONSENT}"="1"]?record:ordinary)',
                f"(record)Set(PBX_REC_ID={recording_id})",f"Set(TIMEOUT(absolute)={recording.queue_total_seconds})",
                "MixMonitor(/var/spool/asterisk/pbx-recordings/in-progress/${PBX_REC_ID}.wav,bB(15),/usr/local/bin/pbx-recordings finalize ${PBX_REC_ID})",
                f"Queue({ident},{queue_flags},,{agent_notice},{queue.max_wait})","StopMixMonitor()","Set(TIMEOUT(absolute)=0)","Goto(fallback)",
                f"(ordinary)Queue({ident},{ringback}i,,,{queue.max_wait})", "(fallback)"+fallback])
        else:
            append_route(queue.number, ["Answer()", *transfer_setup, f"Queue({ident},{queue_flags},,,{queue.max_wait})",
                                       fallback] if active else [fallback])
    for room in config.conferences:
        conf.extend(["", f"[bridge-{room.number}]", "type=bridge", f"max_members={room.max_members}",
                     "", f"[user-{room.number}]", "type=user", f"pin={room.pin}", "quiet=yes",
                     "admin=no", "marked=no", "dtmf_passthrough=no", "text_messaging=no",
                     f"startmuted={'yes' if room.join_muted else 'no'}",
                     f"timeout={room.session_limit_minutes * 60}"])
        if room.hosts:
            conf.extend(["wait_marked=yes", "end_marked=yes", "end_marked_any=no", "music_on_hold_when_empty=yes",
                         "", f"[host-{room.number}]", "type=user", f"pin={room.host_pin}", "quiet=yes",
                         "admin=no", "marked=yes", "wait_marked=no", "end_marked=no", "end_marked_any=no",
                         "dtmf_passthrough=no", "text_messaging=no", "startmuted=no",
                         f"timeout={room.session_limit_minutes * 60}"])
        if room.participant_controls:
            conf.extend(["", f"[menu-{room.number}]", "type=menu", "*1=toggle_mute",
                         "*2=participant_count", "*0=leave_conference"])
        append_route(room.number, ["Hangup(21)"] if room.number in private_rooms else conference_route(room))
    for menu in config.auto_attendants:
        prompt = f"/var/lib/pbx-config/current/prompts/{menu.prompt}" if menu.prompt.startswith("custom-") else menu.prompt
        actions = ["Answer()", f"Read(PBX_CHOICE,{prompt},1,,1,{menu.timeout})"]
        for choice in menu.choices:
            actions.append(f'GotoIf($["${{PBX_CHOICE}}"="{choice.digit}"]?pbx-destinations,{choice.destination},1)')
        append_route(menu.number, actions + [fallback_action(menu.fallback)])
    for hours in config.business_hours:
        actions = []
        if hours.closed_dates or hours.annual_closures or hours.recurring_closures:
            actions.append(f"Set(PBX_LOCAL_DATE=${{STRFTIME(${{EPOCH}},{hours.timezone},%Y-%m-%d)}})")
            for day in hours.closed_dates:
                actions.append(f'GotoIf($["${{PBX_LOCAL_DATE}}"="{day}"]?pbx-destinations,{hours.closed_destination},1)')
            for day in hours.annual_closures:
                actions.append(f'GotoIf($["${{PBX_LOCAL_DATE:5}}"="{day}"]?pbx-destinations,{hours.closed_destination},1)')
        # Month-day and weekday restrictions are applied together. February 22
        # is the last such weekday only in non-leap years; other months have fixed lengths.
        feb_last = any(rule.startswith("02 ") and rule.endswith(" last") for rule in hours.recurring_closures)
        if feb_last:
            actions.append(f"Set(PBX_LOCAL_WEEKDAY=${{STRFTIME(${{EPOCH}},{hours.timezone},%w)}})")
            actions.append('Set(PBX_NON_LEAP=$[(${PBX_LOCAL_DATE:0:4} % 4 != 0) | ((${PBX_LOCAL_DATE:0:4} % 100 = 0) & (${PBX_LOCAL_DATE:0:4} % 400 != 0))])')
        for rule in hours.recurring_closures:
            month_str, weekday, occurrence = rule.split()
            month = int(month_str)
            if occurrence == "last":
                last = monthrange(2000, month)[1]
                first = last - 6
            else:
                first = (int(occurrence) - 1) * 7 + 1
                last = first + 6
            actions.append(f"GotoIfTime(*,{weekday},{first}-{last},{MONTHS[month-1]},{hours.timezone}?pbx-destinations,{hours.closed_destination},1)")
            if month == 2 and occurrence == "last":
                # STRFTIME %w: Sunday=0, Monday=1, ..., Saturday=6.
                weekday_number = (DAYS.index(weekday) + 1) % 7
                actions.append(f'GotoIf($["${{PBX_LOCAL_DATE:5}}"="02-22" & "${{PBX_LOCAL_WEEKDAY}}"="{weekday_number}" & ${{PBX_NON_LEAP}}=1]?pbx-destinations,{hours.closed_destination},1)')
        if hours.holiday_calendar=="us-federal-observed":
            for weekday,monthday,month in US_OBSERVED_WINDOWS:
                actions.append(f"GotoIfTime(*,{weekday},{monthday},{month},{hours.timezone}?pbx-destinations,{hours.closed_destination},1)")
        for start, end, days in hours.time_windows():
            actions.append(f"GotoIfTime({start}-{end},{days},*,*,{hours.timezone}?pbx-destinations,{hours.open_destination},1)")
        append_route(hours.number, actions + [fallback_action(hours.closed_destination)])
    d.append("exten => s,1,Hangup(21)")
    for base,lot in lots.items():
        # A timed-out call may only ring its lot's chosen internal phone.
        d.extend(["", f"[{lot_timeout(base)}]", f"exten => s,1,Dial(PJSIP/{lot.fallback},25)", " same => n,Hangup()"])
    d.extend(["", "[pbx-internal-transfer]", "include => pbx-destinations", "exten => s,1,Hangup(21)"])
    if native_refer:
        # No external_replaces, service codes, pattern or includes. Native
        # REFER can target only exact saved phone extensions in this lab.
        d.extend(["", "[pbx-native-refer]"])
        for e in sorted(config.extensions,key=lambda e:e.number):
            append_route(e.number,direct_dial(e.number))
        d.append("exten => s,1,Hangup(21)")
    if any(item.agent_transfer for item in config.ring_groups+config.queues):
        # Agent-initiated service transfer targets only validated phone numbers.
        # No feature codes, service/trunk routes or transfer/parking permissions.
        d.extend(["", "[pbx-service-transfer]"])
        for e in config.extensions:
            append_route(e.number,direct_dial(e.number,service_transfer=True))
        d.append("exten => s,1,Hangup(21)")
    http=["[general]","enabled=no","tlsenable=no"]
    ice=["; No WebRTC ICE host override in this mode."]
    if web:
        http=["[general]","enabled=yes","bindaddr=127.0.0.1","bindport=8088",
              "tlsenable=yes","tlsbindaddr=0.0.0.0:8089","tlscertfile=/run/pbx-tls/sip.crt",
              "tlsprivatekey=/run/pbx-tls/sip.key","enablestatic=no","sessionlimit=100"]
        ice=["[ice_host_candidates]",f"{network.ice_container_ip} => {network.ice_media_ip}"]
    for queue in config.queues:
        if queue.supervision_mode!="disabled":
            d.extend(["",f"[pbx-spy-{queue.number}]",f"exten => s,1,Set(SPYGROUP=pbxq{queue.number})"," same => n,Return()"])
    files = {name: "\n".join(lines) + "\n" for name, lines in {
        "pjsip.conf": p, "extensions.conf": d, "voicemail.conf": vm,
        "queues.conf": q, "confbridge.conf": conf, "res_parking.conf": park,
        "http-pbx.conf":http,"rtp-ice.conf":ice}.items()}
    files["queue-hold-music.json"] = json.dumps({q.number:q.hold_music for q in config.queues if q.hold_music},sort_keys=True)
    return files
