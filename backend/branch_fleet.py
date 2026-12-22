"""Opt-in aggregate branch fleet registry; no remote commands or SIP credentials."""
from __future__ import annotations

import re
import secrets
import time
from typing import Annotated

from pydantic import Field, field_validator, model_validator

from accounts import AuthError, SESSION_IDLE, SESSION_MAX, session_digest
from config import StrictModel
from store import Conflict

LIMIT=50
LIFETIME=30*86400
FRESH_SECONDS=180
MAX_SAMPLE_AGE=120
MIN_GAP=15
SESSION=re.compile(r"pbxs_[A-Za-z0-9_-]{43}")
TOKEN=re.compile(r"pbxbranch_[A-Za-z0-9_-]{43}")
IDENTIFIER=re.compile(r"[a-f0-9]{32}")
NAME=re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,59}")
Version=Annotated[int,Field(strict=True,ge=0,le=2**31-1)]
Count=Annotated[int,Field(strict=True,ge=0,le=1_000_000)]
PhoneCount=Annotated[int,Field(strict=True,ge=1,le=25)]
RegistrationCount=Annotated[int,Field(strict=True,ge=0,le=25)]


class SiteWrite(StrictModel):
    identifier:str=""
    version:Version=0
    name:str
    expected_phones:PhoneCount
    confirmed:bool=Field(strict=True)

    @field_validator("identifier")
    @classmethod
    def identifier_valid(cls,v):
        if v and not IDENTIFIER.fullmatch(v):raise ValueError("Invalid site identifier")
        return v

    @field_validator("name")
    @classmethod
    def name_valid(cls,v):
        if not NAME.fullmatch(v) or v.strip()!=v:raise ValueError("Use a 1–60 character site name without surrounding spaces")
        return v

    @model_validator(mode="after")
    def version_valid(self):
        if bool(self.identifier)!=(self.version>0):raise ValueError("Site identifier and version must correspond")
        return self


class SiteAction(StrictModel):
    identifier:str
    version:Annotated[int,Field(strict=True,ge=1,le=2**31-1)]
    confirmed:bool=Field(strict=True)

    @field_validator("identifier")
    @classmethod
    def identifier_valid(cls,v):
        if not IDENTIFIER.fullmatch(v):raise ValueError("Invalid site identifier")
        return v


class DeploymentObservation(StrictModel):
    """Branch-reported startup evidence; not central attestation or a command."""
    snapshot:str
    generation:Annotated[int,Field(strict=True,ge=1,le=2**31-1)]

    @field_validator("snapshot")
    @classmethod
    def snapshot_valid(cls,v):
        if not IDENTIFIER.fullmatch(v):raise ValueError("Invalid snapshot identifier")
        return v


class BranchReport(StrictModel):
    sampled_at:Annotated[int,Field(strict=True,ge=1,le=2**40)]
    expected_phones:PhoneCount
    upstream_registered:RegistrationCount|None
    desk_contacts:RegistrationCount|None
    active_channels:Count|None
    active_calls:Count|None
    deployment:DeploymentObservation|None=None

    @model_validator(mode="after")
    def consistent(self):
        if any(v is not None and v>self.expected_phones for v in (self.upstream_registered,self.desk_contacts)):
            raise ValueError("Registration count exceeds expected phones")
        if (self.active_channels is None)!=(self.active_calls is None):
            raise ValueError("Channel observation must be complete or unavailable")
        if self.active_calls is not None and self.active_calls>self.active_channels:
            raise ValueError("Inconsistent active call count")
        if self.deployment is not None and None in (self.upstream_registered,self.desk_contacts,self.active_channels,self.active_calls):
            raise ValueError("Deployment observation requires complete native counts")
        return self

    def derived_status(self):
        if None in (self.upstream_registered,self.desk_contacts,self.active_channels,self.active_calls):return "unavailable"
        if self.upstream_registered!=self.expected_phones or self.desk_contacts!=self.expected_phones:return "degraded"
        return "healthy"


class FleetDenied(Exception):pass
class FleetLimited(Exception):pass


class BranchFleet:
    def __init__(self,store,enabled,mfa_policy="optional",now=time.time):
        self.store,self.enabled,self.mfa_policy,self.now=store,enabled,mfa_policy,now
        with store.connect() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS branch_fleet_sites(
                identifier TEXT PRIMARY KEY, name TEXT NOT NULL COLLATE NOCASE UNIQUE,
                expected_phones INTEGER NOT NULL, version INTEGER NOT NULL,
                digest TEXT UNIQUE, expires INTEGER NOT NULL DEFAULT 0,
                last_seen INTEGER NOT NULL DEFAULT 0, sampled_at INTEGER NOT NULL DEFAULT 0,
                report TEXT NOT NULL DEFAULT '')""")
            # A deliberately disabled service cannot later revive an old grant.
            if not enabled:
                c.execute("PRAGMA secure_delete=ON")
                c.execute("""UPDATE branch_fleet_sites SET digest=NULL,expires=0,last_seen=0,
                          sampled_at=0,report='',version=version+1
                          WHERE digest IS NOT NULL OR report<>''""")

    def _access(self,c,actor,authorization,write=False):
        if not self.enabled:raise FleetDenied("Branch fleet is disabled")
        if actor.role not in ("admin","operator") or (write and actor.role!="admin"):
            raise FleetDenied("Insufficient fleet permission")
        if actor.recovery:return
        raw=authorization[7:] if authorization.startswith("Bearer ") else ""
        if not SESSION.fullmatch(raw):raise AuthError("Invalid or expired session")
        now=int(self.now())
        row=c.execute("""SELECT a.role,a.mfa_secret FROM accounts a JOIN account_sessions s ON a.username=s.username
          WHERE s.digest=? AND a.username=? AND a.enabled=1 AND a.role=? AND s.issued>? AND s.last_seen>?""",
          (session_digest(raw),actor.username,actor.role,now-SESSION_MAX,now-SESSION_IDLE)).fetchone()
        if not row or (self.mfa_policy in ("all","privileged") and not row[1]):
            raise AuthError("Account or session changed")

    def _row(self,row,now):
        ident,name,expected,version,digest,expires,last,sampled,report=row
        result={"identifier":ident,"name":name,"expected_phones":expected,"version":version,
                "credential_expires":expires if digest else None,"last_seen":last or None,"sampled_at":None,
                "status":"revoked","upstream_registered":None,"desk_contacts":None,"active_channels":None,"active_calls":None,"deployment":None}
        if not digest:return result
        if expires<=now:
            result["status"]="expired";return result
        if not last or not report:
            result["status"]="waiting";return result
        if not (0<sampled<=now+10 and 0<last<=now and now-last<=FRESH_SECONDS and now-sampled<=FRESH_SECONDS):
            result["status"]="stale";return result
        try:
            parsed=BranchReport.model_validate_json(report)
            if parsed.expected_phones!=expected or parsed.sampled_at!=sampled:
                raise ValueError("Report scope mismatch")
        except ValueError:
            result["status"]="unavailable";return result
        result.update(parsed.model_dump(exclude={"expected_phones"}))
        result["status"]=parsed.derived_status()
        return result

    def listing(self,actor,authorization):
        if not self.enabled:return {"enabled":False,"sites":[]}
        with self.store.connect() as c:
            c.execute("BEGIN")
            self._access(c,actor,authorization)
            now=int(self.now())
            rows=c.execute("""SELECT identifier,name,expected_phones,version,digest,expires,last_seen,sampled_at,report
                           FROM branch_fleet_sites ORDER BY name COLLATE NOCASE""").fetchall()
            if len(rows)>LIMIT:raise FleetDenied("Fleet registry exceeds its limit")
            return {"enabled":True,"sites":[self._row(row,now) for row in rows],"fresh_seconds":FRESH_SECONDS}

    def write(self,actor,authorization,body):
        if not body.confirmed:raise FleetDenied("Explicit enrollment or rotation confirmation required")
        with self.store.connect() as c:
            c.execute("PRAGMA secure_delete=ON");c.execute("BEGIN IMMEDIATE")
            self._access(c,actor,authorization,True)
            now=int(self.now())
            existing=c.execute("SELECT version FROM branch_fleet_sites WHERE identifier=?",(body.identifier,)).fetchone() if body.identifier else None
            if body.identifier and (not existing or existing[0]!=body.version):raise Conflict("Site changed; refresh before rotating")
            if not body.identifier and c.execute("SELECT COUNT(*) FROM branch_fleet_sites").fetchone()[0]>=LIMIT:
                raise ValueError("Fleet capacity reached")
            if body.version>=2**31-1:raise ValueError("Site version limit reached")
            if c.execute("SELECT 1 FROM branch_fleet_sites WHERE name=? COLLATE NOCASE AND identifier<>?",(body.name,body.identifier)).fetchone():
                raise ValueError("Site name already exists")
            identifier=body.identifier or secrets.token_hex(16)
            raw="pbxbranch_"+secrets.token_urlsafe(32)
            version=body.version+1
            c.execute("""INSERT INTO branch_fleet_sites(identifier,name,expected_phones,version,digest,expires)
                       VALUES(?,?,?,?,?,?) ON CONFLICT(identifier) DO UPDATE SET name=excluded.name,
                       expected_phones=excluded.expected_phones,version=excluded.version,digest=excluded.digest,
                       expires=excluded.expires,last_seen=0,sampled_at=0,report=''""",
                      (identifier,body.name,body.expected_phones,version,session_digest(raw),now+LIFETIME))
            self._clear_delivery(c,identifier)
            revision,_=self.store.current(c)
            self.store.audit_event(c,"branch-enroll" if not existing else "branch-rotate",revision,actor.username,identifier)
            return {"identifier":identifier,"version":version,"credential":raw,"credential_expires":now+LIFETIME}

    def action(self,actor,authorization,body,remove=False):
        if not body.confirmed:raise FleetDenied("Explicit confirmation required")
        with self.store.connect() as c:
            c.execute("PRAGMA secure_delete=ON");c.execute("BEGIN IMMEDIATE")
            self._access(c,actor,authorization,True)
            row=c.execute("SELECT version FROM branch_fleet_sites WHERE identifier=?",(body.identifier,)).fetchone()
            if not row or row[0]!=body.version:raise Conflict("Site changed; refresh before continuing")
            if remove:c.execute("DELETE FROM branch_fleet_sites WHERE identifier=?",(body.identifier,))
            else:
                if body.version>=2**31-1:raise ValueError("Site version limit reached")
                c.execute("""UPDATE branch_fleet_sites SET version=version+1,digest=NULL,expires=0,
                          last_seen=0,sampled_at=0,report='' WHERE identifier=?""",(body.identifier,))
            self._clear_delivery(c,body.identifier)
            revision,_=self.store.current(c)
            self.store.audit_event(c,"branch-remove" if remove else "branch-revoke",revision,actor.username,body.identifier)
        return {"accepted":True}

    @staticmethod
    def _clear_delivery(c,identifier):
        if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='branch_delivery_sites'").fetchone():
            c.execute("DELETE FROM branch_delivery_sites WHERE identifier=?",(identifier,))

    def publish(self,authorization,body):
        raw=authorization[7:] if authorization.startswith("Bearer ") else ""
        if not self.enabled or not TOKEN.fullmatch(raw):raise AuthError("Invalid branch credential")
        now=int(self.now())
        if not now-MAX_SAMPLE_AGE<=body.sampled_at<=now+10:raise ValueError("Report timestamp outside acceptance window")
        with self.store.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row=c.execute("""SELECT identifier,expected_phones,last_seen,sampled_at FROM branch_fleet_sites
                           WHERE digest=? AND expires>? AND expires<=?""",
                          (session_digest(raw),now,now+LIFETIME)).fetchone()
            if not row:raise AuthError("Invalid branch credential")
            identifier,expected,last,sampled=row
            if body.expected_phones!=expected:raise ValueError("Report phone count does not match enrolled scope")
            if body.sampled_at<=sampled:raise Conflict("Report is not newer than the last accepted sample")
            if last and now-last<MIN_GAP:raise FleetLimited("Wait before publishing another branch observation")
            c.execute("UPDATE branch_fleet_sites SET last_seen=?,sampled_at=?,report=? WHERE identifier=?",
                      (now,body.sampled_at,body.model_dump_json(),identifier))
        return {"accepted":True}
