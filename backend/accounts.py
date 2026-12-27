"""Named local PBX accounts, opaque sessions, role scoping and TOTP."""
from __future__ import annotations

import base64
import csv
import io
import hashlib
import hmac
import json
import re
import secrets
import struct
import time
from dataclasses import dataclass
from typing import Literal
from urllib.parse import quote

from pydantic import Field, field_validator, model_validator
from config import StrictModel, extension_number, matches

SESSION_MAX = 8 * 3600
SESSION_IDLE = 30 * 60
ATTEMPT_WINDOW = 300
ATTEMPTS_ACCOUNT = 8
ATTEMPTS_GLOBAL = 60
MFA_SETUP_TTL = 600
MAX_ACCOUNTS = 250


class AuthError(Exception):
    pass


class RateLimited(AuthError):
    pass


@dataclass(frozen=True)
class Principal:
    username: str
    role: str
    extension: str = ""
    recovery: bool = False
    mfa: bool = False

    def public(self):
        return {"username": self.username, "role": self.role,
                "extension": self.extension, "recovery": self.recovery, "mfa": self.mfa}


def normalize_username(value: str):
    value = matches(value.lower(), r"[a-z0-9][a-z0-9_.-]{2,39}", "username")
    if value in {"local-recovery", "legacy-token"}:
        raise ValueError("reserved username")
    return value


def strong_password(value: str):
    if len(value) < 14 or len(value) > 128 or len(value.encode("utf-8")) > 512:
        raise ValueError("password must contain 14–128 characters")
    if not value.strip() or "\x00" in value:
        raise ValueError("invalid password")
    return value


class Login(StrictModel):
    username: str = Field(min_length=1, max_length=40)
    password: str = Field(min_length=1, max_length=128)
    code: str = Field(default="", max_length=6)

    _username = field_validator("username")(normalize_username)


class Account(StrictModel):
    username: str
    display_name: str
    department: str = ""
    role: Literal["admin", "operator", "user"] = "user"
    extension: str = ""
    password: str = ""
    enabled: bool = True

    _username = field_validator("username")(normalize_username)

    @field_validator("display_name", "department")
    @classmethod
    def valid_name(cls, value):
        return matches(value, r"[A-Za-z0-9 ._'-]{0,60}", "account display name or department")

    @field_validator("password")
    @classmethod
    def valid_password(cls, value):
        return strong_password(value) if value else value

    @model_validator(mode="after")
    def valid_account(self):
        if not self.display_name.strip():
            raise ValueError("display name is required")
        if self.role == "user":
            extension_number(self.extension)
        elif self.extension:
            raise ValueError("extension assignment is only for user accounts")
        return self


class AccountWrite(StrictModel):
    account: Account
    create: bool = False


class AccountTarget(StrictModel):
    username: str
    _username = field_validator("username")(normalize_username)


class PasswordChange(StrictModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str
    code: str = Field(default="", max_length=6)

    _password = field_validator("new_password")(strong_password)


class MFAStart(StrictModel):
    password: str = Field(min_length=1, max_length=128)


class MFAConfirm(StrictModel):
    code: str = Field(min_length=6, max_length=6)


class PortalChange(StrictModel):
    revision: int
    do_not_disturb: bool
    forward_mode: Literal["off", "always", "unanswered"]
    forward_to: str = ""
    ring_timeout: int = Field(ge=5, le=90)
    share_presence: bool | None = None
    share_blf: bool | None = None


class AvailabilityChange(StrictModel):
    status:Literal["clear","available","away","busy","meeting"]
    minutes:int=Field(default=60,ge=15,le=480)


class FavoriteChange(StrictModel):
    number: str
    favorite: bool

    _number = field_validator("number")(extension_number)


class ContactWrite(StrictModel):
    identifier: str = ""
    version: int = Field(default=0,ge=0,le=2**31-1)
    name: str = Field(min_length=1,max_length=60)
    number: str

    @field_validator("identifier")
    @classmethod
    def valid_identifier(cls,v):return matches(v,r"[a-f0-9]{32}","contact identifier") if v else v

    @field_validator("name")
    @classmethod
    def valid_name(cls,v):
        v=v.strip()
        if not v or not all(ch.isprintable() for ch in v):raise ValueError("invalid contact name")
        return v

    @field_validator("number")
    @classmethod
    def valid_number(cls,v):return matches(v,r"\+[1-9][0-9]{6,14}","international contact number")

    @model_validator(mode="after")
    def valid_version(self):
        if bool(self.identifier)!=(self.version>0):raise ValueError("Contact identifier and version must correspond")
        return self


class ContactRemove(StrictModel):
    identifier: str
    version: int=Field(ge=1,le=2**31-1)
    _identifier=field_validator("identifier")(lambda v:matches(v,r"[a-f0-9]{32}","contact identifier"))


class DirectoryImport(StrictModel):
    csv_text: str = Field(min_length=1,max_length=65536)
    mode: Literal["add-only","update-names"] = "add-only"

    def entries(self):
        if len(self.csv_text.encode("utf-8"))>65536:
            raise ValueError("CSV exceeds the byte limit")
        reader=csv.reader(io.StringIO(self.csv_text.removeprefix("\ufeff"),newline=""),strict=True)
        rows=[];numbers=set()
        try:
            if next(reader,None)!=["name","number"]:
                raise ValueError("CSV header must be name,number")
            for row in reader:
                if len(row)!=2 or len(rows)>=500:
                    raise ValueError("Malformed row or import exceeds 500 contacts")
                contact=ContactWrite(name=row[0],number=row[1])
                if contact.number in numbers:raise ValueError("Duplicate import number")
                numbers.add(contact.number)
                rows.append(contact)
        except csv.Error as e:
            raise ValueError("Malformed CSV") from e
        if not rows:raise ValueError("Import has no contacts")
        return rows


class DirectoryImportApply(DirectoryImport):
    digest: str
    _digest=field_validator("digest")(lambda v:matches(v,r"[a-f0-9]{64}","import preview digest"))


class PrivateContactImportApply(DirectoryImportApply):
    confirmed: bool


class ContactConflict(Exception):
    pass


def password_hash(password, salt):
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**17, r=8, p=1,
                          maxmem=192 * 1024 * 1024, dklen=32)


def verify_password(password, salt, expected):
    return hmac.compare_digest(password_hash(password, salt), expected)


def totp(secret: str, step: int):
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    digest = hmac.digest(key, struct.pack(">Q", step), "sha1")
    offset = digest[-1] & 15
    number = struct.unpack(">I", digest[offset:offset+4])[0] & 0x7fffffff
    return f"{number % 1_000_000:06d}"


def accepted_step(secret: str, code: str, last_step: int, now: int):
    if not re.fullmatch(r"[0-9]{6}", code):
        return None
    step = now // 30
    for candidate in (step, step - 1, step + 1):
        if candidate > last_step and candidate >= 0 and hmac.compare_digest(totp(secret, candidate), code):
            return candidate
    return None


def session_digest(token):
    return hashlib.sha256(token.encode("ascii")).hexdigest()


class Accounts:
    def __init__(self, store):
        self.store = store
        store.initialize_accounts("""
                CREATE TABLE IF NOT EXISTS accounts (
                    username TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL,
                    department TEXT NOT NULL,
                    role TEXT NOT NULL,
                    extension TEXT NOT NULL,
                    enabled INTEGER NOT NULL,
                    salt BLOB NOT NULL,
                    password_hash BLOB NOT NULL,
                    mfa_secret TEXT NOT NULL DEFAULT '',
                    mfa_last_step INTEGER NOT NULL DEFAULT -1,
                    mfa_pending TEXT NOT NULL DEFAULT '',
                    mfa_pending_until INTEGER NOT NULL DEFAULT 0
                );
                CREATE UNIQUE INDEX IF NOT EXISTS enabled_extension_account
                    ON accounts(extension) WHERE enabled=1 AND role='user';
                CREATE TABLE IF NOT EXISTS account_sessions (
                    digest TEXT PRIMARY KEY, username TEXT NOT NULL,
                    issued INTEGER NOT NULL, last_seen INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS account_sessions_user ON account_sessions(username);
                CREATE TABLE IF NOT EXISTS shared_contacts (
                    identifier TEXT PRIMARY KEY, version INTEGER NOT NULL,
                    name TEXT NOT NULL, number TEXT NOT NULL UNIQUE
                );
                CREATE TABLE IF NOT EXISTS oidc_bindings (
                    username TEXT PRIMARY KEY, provider TEXT NOT NULL, subject TEXT NOT NULL,
                    UNIQUE(provider,subject)
                );
                CREATE TABLE IF NOT EXISTS declared_availability (
                    username TEXT PRIMARY KEY, extension TEXT NOT NULL, revision INTEGER NOT NULL,
                    status TEXT NOT NULL, expires INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS login_attempts (
                    username TEXT NOT NULL, at INTEGER NOT NULL
                );
            """)

    def conn(self):
        return self.store.account_connection()

    def reset_browser_journal(self,c,username):
        if getattr(self.store,"browser_history_supported",False):
            c.execute("UPDATE accounts SET private_call_journal='{}' WHERE username=?",(username,))

    def throttle(self, name, now):
        # Persist attempts (including failures) before expensive password work.
        with self.conn() as c:
            self.store.begin_write(c)
            c.execute("DELETE FROM login_attempts WHERE at<=?", (now-ATTEMPT_WINDOW,))
            total = c.execute("SELECT COUNT(*) FROM login_attempts").fetchone()[0]
            own = c.execute("SELECT COUNT(*) FROM login_attempts WHERE username=?", (name,)).fetchone()[0]
            if total >= ATTEMPTS_GLOBAL or own >= ATTEMPTS_ACCOUNT:
                raise RateLimited("Too many authentication attempts; retry in five minutes")
            c.execute("INSERT INTO login_attempts VALUES (?,?)", (name, now))

    @staticmethod
    def principal(row):
        return Principal(row["username"], row["role"], row["extension"], mfa=bool(row["mfa_secret"]))

    def list(self):
        with self.conn() as c:
            return [dict(r) for r in c.execute(
                """SELECT username,display_name,department,role,extension,
                          enabled, mfa_secret<>'' AS mfa
                   FROM accounts ORDER BY username""")]

    def write(self, body: AccountWrite, actor: Principal):
        a = body.account
        with self.conn() as c:
            self.store.begin_write(c)
            row = c.execute("SELECT * FROM accounts WHERE username=?", (a.username,)).fetchone()
            if body.create != (row is None):
                raise ValueError("Account already exists or was removed")
            if a.role == "user":
                _, config = self.store.current(c)
                if not any(e.number == a.extension for e in config.extensions):
                    raise ValueError("Assign an existing phone extension")
                if a.enabled and c.execute(
                    "SELECT 1 FROM accounts WHERE role='user' AND enabled=1 AND extension=? AND username<>?",
                    (a.extension,a.username)).fetchone():
                    raise ValueError("That extension already has an enabled account")
            if row is None and c.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] >= MAX_ACCOUNTS:
                raise ValueError("Account limit reached")
            if not row and not a.password:
                raise ValueError("New accounts require a password")
            salt, digest = (secrets.token_bytes(16), None) if a.password else (row["salt"],row["password_hash"])
            if a.password:
                digest = password_hash(a.password,salt)
            c.execute("""INSERT INTO accounts(username,display_name,department,role,extension,enabled,salt,password_hash)
                         VALUES(?,?,?,?,?,?,?,?)
                         ON CONFLICT(username) DO UPDATE SET display_name=excluded.display_name,
                         department=excluded.department,role=excluded.role,extension=excluded.extension,
                         enabled=excluded.enabled,salt=excluded.salt,password_hash=excluded.password_hash,
                         mfa_pending='',mfa_pending_until=0""",
                      (a.username,a.display_name,a.department,a.role,a.extension,int(a.enabled),salt,digest))
            if row and (row["role"]!=a.role or row["extension"]!=a.extension or not a.enabled):
                c.execute("UPDATE accounts SET directory_favorites='[]',private_contacts='[]' WHERE username=?",(a.username,))
                c.execute("DELETE FROM oidc_bindings WHERE username=?",(a.username,))
                c.execute("DELETE FROM declared_availability WHERE username=?",(a.username,))
            if row and (row["role"]!=a.role or row["extension"]!=a.extension or not a.enabled or a.password):
                self.reset_browser_journal(c,a.username)
            # Prevent old sessions from inheriting new permissions, assignment or credentials.
            c.execute("DELETE FROM account_sessions WHERE username=?", (a.username,))
            self.store.audit_event(c, "account-create" if not row else "account-update",
                                   self.store.current(c)[0], actor.username, a.username)

    def availability(self,actor,revision):
        now=int(time.time())
        with self.conn() as c:
            self.store.begin_read(c)
            if not c.execute("SELECT 1 FROM accounts WHERE username=? AND role='user' AND enabled=1 AND extension=?",
                             (actor.username,actor.extension)).fetchone():raise ContactConflict("Account assignment changed")
            rev,cfg=self.store.current(c)
            if rev!=revision:raise ContactConflict("Configuration changed")
            opted={e.number for e in cfg.extensions if e.share_presence}
            if actor.extension not in {e.number for e in cfg.extensions}:raise ContactConflict("Phone assignment unavailable")
            rows=c.execute("""SELECT p.extension,p.status,p.expires FROM declared_availability p JOIN accounts a
                              ON p.username=a.username AND p.extension=a.extension
                              WHERE a.enabled=1 AND a.role='user' AND p.revision=? AND p.expires>? AND p.expires<=?""",
                           (rev,now,now+480*60)).fetchall()
            return {r["extension"]:{"status":r["status"],"expires":r["expires"]} for r in rows
                    if r["extension"] in opted and r["status"] in ("available","away","busy","meeting")}

    def update_availability(self,actor,change):
        now=int(time.time())
        with self.conn() as c:
            self.store.begin_write(c)
            if not c.execute("SELECT 1 FROM accounts WHERE username=? AND role='user' AND enabled=1 AND extension=?",
                             (actor.username,actor.extension)).fetchone():raise ContactConflict("Account assignment changed")
            rev,cfg=self.store.current(c)
            phone=next((e for e in cfg.extensions if e.number==actor.extension),None)
            if not phone:raise ContactConflict("Phone assignment unavailable")
            if change.status!="clear" and not phone.share_presence:raise ValueError("Enable directory presence sharing first")
            c.execute("DELETE FROM declared_availability WHERE expires<=? OR revision!=? OR username=?",(now,rev,actor.username))
            if change.status!="clear":
                c.execute("INSERT INTO declared_availability VALUES(?,?,?,?,?)",
                          (actor.username,actor.extension,rev,change.status,now+change.minutes*60))
            # No call-routing mutation and no long-term record of personal availability.
        return self.availability(actor,rev).get(actor.extension)

    def own_favorites(self, actor):
        with self.conn() as c:
            row=c.execute("SELECT directory_favorites FROM accounts WHERE username=? AND role='user' AND enabled=1 AND extension=?",(actor.username,actor.extension)).fetchone()
            if not row:raise ValueError("Account assignment changed")
            value=json.loads(row[0])
            return set(value) if isinstance(value,list) else set()

    def update_favorite(self, actor, change):
        with self.conn() as c:
            self.store.begin_write(c)
            row=c.execute("SELECT directory_favorites FROM accounts WHERE username=? AND role='user' AND enabled=1 AND extension=?",(actor.username,actor.extension)).fetchone()
            if not row:raise ValueError("Account assignment changed")
            _,config=self.store.current(c)
            allowed={e.number for e in config.extensions}-{actor.extension}
            if change.number not in allowed:raise ValueError("Choose an existing other internal extension")
            favorites=set(json.loads(row[0])) & allowed
            if change.favorite:favorites.add(change.number)
            else:favorites.discard(change.number)
            c.execute("UPDATE accounts SET directory_favorites=? WHERE username=?",(json.dumps(sorted(favorites)),actor.username))
        return sorted(favorites)

    def _contacts(self,c,actor):
        row=c.execute("SELECT private_contacts FROM accounts WHERE username=? AND role='user' AND enabled=1 AND extension=?",(actor.username,actor.extension)).fetchone()
        if not row:raise ContactConflict("Account assignment changed")
        _,cfg=self.store.current(c)
        if not any(e.number==actor.extension for e in cfg.extensions):raise ContactConflict("Phone assignment unavailable")
        entries=json.loads(row[0])
        if not isinstance(entries,list) or len(entries)>100:raise ValueError("Contact storage unavailable")
        result=[ContactWrite.model_validate(x) for x in entries]
        if any(not x.identifier for x in result) or len({x.identifier for x in result})!=len(result) or len({x.number for x in result})!=len(result):
            raise ValueError("Contact storage unavailable")
        return result

    @staticmethod
    def _contact_list(entries):
        return [x.model_dump() for x in sorted(entries,key=lambda v:(v.name.casefold(),v.number))]

    def own_contacts(self,actor):
        with self.conn() as c:
            self.store.begin_read(c)
            return self._contact_list(self._contacts(c,actor))

    def write_contact(self,actor,change):
        with self.conn() as c:
            self.store.begin_write(c)
            entries=self._contacts(c,actor)
            old=next((x for x in entries if x.identifier==change.identifier),None)
            if change.identifier and (old is None or old.version!=change.version):
                raise ContactConflict("Contact was changed or removed")
            if not change.identifier and len(entries)>=100:raise ValueError("Private contact limit reached")
            if any(x.number==change.number and x.identifier!=change.identifier for x in entries):
                raise ValueError("A contact with this number already exists")
            new=ContactWrite(identifier=change.identifier or secrets.token_hex(16),version=change.version+1,name=change.name,number=change.number)
            entries=[x for x in entries if x.identifier!=new.identifier]+[new]
            result=self._contact_list(entries)
            c.execute("UPDATE accounts SET private_contacts=? WHERE username=?",(json.dumps(result),actor.username))
            return result

    def remove_contact(self,actor,change):
        with self.conn() as c:
            self.store.begin_write(c)
            entries=self._contacts(c,actor)
            old=next((x for x in entries if x.identifier==change.identifier),None)
            if old is None or old.version!=change.version:raise ContactConflict("Contact was changed or removed")
            result=self._contact_list([x for x in entries if x.identifier!=old.identifier])
            c.execute("UPDATE accounts SET private_contacts=? WHERE username=?",(json.dumps(result),actor.username))
            return result

    def _private_import_plan(self,c,actor,authorization,change):
        # The preview belongs to this exact live session, saved revision,
        # assignment and private address book. Never save the uploaded CSV.
        if not isinstance(authorization,str) or not re.fullmatch(r"Bearer pbxs_[A-Za-z0-9_-]{43}",authorization):
            raise ContactConflict("Session changed")
        digest=session_digest(authorization[7:]);now=int(time.time())
        if not c.execute("""SELECT 1 FROM account_sessions WHERE digest=? AND username=?
                        AND issued>? AND last_seen>?""",(digest,actor.username,now-SESSION_MAX,now-SESSION_IDLE)).fetchone():
            raise ContactConflict("Session changed")
        rows=self._contact_list(self._contacts(c,actor))
        revision,_=self.store.current(c)
        entries=change.entries()
        if len(entries)>100:raise ValueError("Private import exceeds 100 contacts")
        existing={row["number"]:row for row in rows}
        planned=[];counts={"add":0,"update":0,"unchanged":0,"conflict":0}
        for entry in entries:
            old=existing.get(entry.number)
            if old is None:action="add"
            elif old["name"]==entry.name:action="unchanged"
            elif change.mode=="update-names":action="update"
            else:action="conflict"
            counts[action]+=1
            planned.append({"number":entry.number,"name":entry.name,"current_name":old["name"] if old else None,"action":action})
        canonical=json.dumps({"v":"private-1","user":actor.username,"extension":actor.extension,
                              "session":digest,"revision":revision,"mode":change.mode,"directory":rows,
                              "entries":[x.model_dump() for x in entries]},ensure_ascii=True,sort_keys=True,separators=(",",":"))
        capacity=len(rows)+counts["add"]>100
        return {"digest":hashlib.sha256(canonical.encode()).hexdigest(),"counts":counts,"rows":planned,
                "capacity_exceeded":capacity,"can_apply":not capacity and not counts["conflict"] and bool(counts["add"]+counts["update"])},existing

    def preview_private_import(self,actor,authorization,change):
        with self.conn() as c:
            self.store.begin_read(c)
            return self._private_import_plan(c,actor,authorization,change)[0]

    def apply_private_import(self,actor,authorization,change):
        if not change.confirmed:raise ValueError("Explicit private import confirmation required")
        with self.conn() as c:
            self.store.begin_write(c)
            plan,existing=self._private_import_plan(c,actor,authorization,change)
            if not hmac.compare_digest(plan["digest"],change.digest):raise ContactConflict("Private import changed after preview")
            if not plan["can_apply"]:raise ValueError("Resolve conflicts or capacity")
            for row in plan["rows"]:
                if row["action"]=="add":
                    new=ContactWrite(identifier=secrets.token_hex(16),version=1,name=row["name"],number=row["number"])
                    existing[new.number]=new.model_dump()
                elif row["action"]=="update":
                    old=existing[row["number"]]
                    updated=ContactWrite(**{**old,"version":old["version"]+1,"name":row["name"]})
                    existing[updated.number]=updated.model_dump()
            result=self._contact_list([ContactWrite.model_validate(row) for row in existing.values()])
            c.execute("UPDATE accounts SET private_contacts=? WHERE username=?",(json.dumps(result),actor.username))
            # Same privacy boundary as handwritten private contacts: do not
            # write names, numbers, digests or even private-book data to audit.
            return {"contacts":result,"counts":plan["counts"]}

    def _shared_access(self,c,actor,write=False):
        # Recheck enabled role and assignment inside the same transaction.
        if actor.role not in ("admin","user") or (write and actor.role!="admin"):
            raise ContactConflict("Directory access changed")
        revision,cfg=self.store.current(c)
        if not actor.recovery:
            row=c.execute("SELECT role,extension,enabled FROM accounts WHERE username=?",(actor.username,)).fetchone()
            if not row or not row["enabled"] or row["role"]!=actor.role or row["extension"]!=actor.extension:
                raise ContactConflict("Directory access changed")
        if actor.role=="user" and not any(e.number==actor.extension for e in cfg.extensions):
            raise ContactConflict("Phone assignment unavailable")
        return revision

    def _shared_rows(self,c):
        rows=c.execute("SELECT identifier,version,name,number FROM shared_contacts LIMIT 501").fetchall()
        if len(rows)>500:raise ValueError("Shared contact storage unavailable")
        entries=[ContactWrite.model_validate(dict(row)) for row in rows]
        return self._contact_list(entries)

    def shared_contacts(self,actor):
        with self.conn() as c:
            self.store.begin_read(c)
            self._shared_access(c,actor)
            return self._shared_rows(c)

    def write_shared_contact(self,actor,change):
        with self.conn() as c:
            self.store.begin_write(c)
            revision=self._shared_access(c,actor,write=True)
            rows=self._shared_rows(c)
            old=next((x for x in rows if x["identifier"]==change.identifier),None)
            if change.identifier and (not old or old["version"]!=change.version):
                raise ContactConflict("Shared contact was changed or removed")
            if not change.identifier and len(rows)>=500:raise ValueError("Shared contact limit reached")
            if any(x["number"]==change.number and x["identifier"]!=change.identifier for x in rows):
                raise ValueError("Shared contact number already exists")
            new=ContactWrite(identifier=change.identifier or secrets.token_hex(16), version=change.version+1,
                             name=change.name,number=change.number)
            if old:
                c.execute("UPDATE shared_contacts SET version=?,name=?,number=? WHERE identifier=?",
                          (new.version,new.name,new.number,new.identifier))
            else:
                c.execute("INSERT INTO shared_contacts(identifier,version,name,number) VALUES(?,?,?,?)",
                          (new.identifier,new.version,new.name,new.number))
            self.store.audit_event(c,"shared-contact-update" if old else "shared-contact-create",revision,actor.username,new.identifier)
            return self._shared_rows(c)

    def _directory_plan(self,c,actor,change):
        rows=self._shared_rows(c)
        existing={row["number"]:row for row in rows}
        if len(existing)!=len(rows):raise ValueError("Duplicate shared directory storage")
        entries=change.entries()
        planned=[];counts={"add":0,"update":0,"unchanged":0,"conflict":0}
        for entry in entries:
            old=existing.get(entry.number)
            if old is None:action="add"
            elif old["name"]==entry.name:action="unchanged"
            elif change.mode=="update-names":action="update"
            else:action="conflict"
            counts[action]+=1
            planned.append({"number":entry.number,"name":entry.name,"current_name":old["name"] if old else None,"action":action})
        # Bind approval to the exact normalized import, current row versions,
        # actor and policy. No server-side preview state or uploaded file persists.
        canonical=json.dumps({"v":1,"actor":actor.username,"mode":change.mode,"directory":rows,
                              "entries":[x.model_dump() for x in entries]},ensure_ascii=True,sort_keys=True,separators=(",",":"))
        digest=hashlib.sha256(canonical.encode()).hexdigest()
        capacity=len(rows)+counts["add"]>500
        return {"digest":digest,"counts":counts,"rows":planned,"capacity_exceeded":capacity,
                "can_apply":not capacity and not counts["conflict"] and bool(counts["add"]+counts["update"])},existing

    def preview_directory_import(self,actor,change):
        with self.conn() as c:
            self.store.begin_read(c)
            self._shared_access(c,actor,write=True)
            return self._directory_plan(c,actor,change)[0]

    def apply_directory_import(self,actor,change):
        with self.conn() as c:
            self.store.begin_write(c)
            revision=self._shared_access(c,actor,write=True)
            plan,existing=self._directory_plan(c,actor,change)
            if not hmac.compare_digest(plan["digest"],change.digest):
                raise ContactConflict("Directory or import changed after preview")
            if not plan["can_apply"]:raise ValueError("Resolve all conflicts or directory capacity before applying")
            for row in plan["rows"]:
                if row["action"]=="add":
                    c.execute("INSERT INTO shared_contacts(identifier,version,name,number) VALUES(?,?,?,?)",
                              (secrets.token_hex(16),1,row["name"],row["number"]))
                elif row["action"]=="update":
                    old=existing[row["number"]]
                    version=old["version"]+1
                    if version>2**31-1:raise ValueError("Contact version limit reached")
                    c.execute("UPDATE shared_contacts SET version=?,name=? WHERE identifier=?",
                              (version,row["name"],old["identifier"]))
            counts=plan["counts"]
            self.store.audit_event(c,"shared-contact-import",revision,actor.username,
                                   f"added={counts['add']};updated={counts['update']};unchanged={counts['unchanged']}")
            return {"contacts":self._shared_rows(c),"counts":counts}

    def remove_shared_contact(self,actor,change):
        with self.conn() as c:
            self.store.begin_write(c)
            revision=self._shared_access(c,actor,write=True)
            result=c.execute("DELETE FROM shared_contacts WHERE identifier=? AND version=?",(change.identifier,change.version))
            if result.rowcount!=1:raise ContactConflict("Shared contact was changed or removed")
            self.store.audit_event(c,"shared-contact-remove",revision,actor.username,change.identifier)
            return self._shared_rows(c)

    def reset_mfa(self, name, actor):
        with self.conn() as c:
            self.store.begin_write(c)
            if not c.execute("SELECT 1 FROM accounts WHERE username=?", (name,)).fetchone():
                raise ValueError("Account not found")
            c.execute("UPDATE accounts SET mfa_secret='',mfa_last_step=-1,mfa_pending='',mfa_pending_until=0 WHERE username=?", (name,))
            c.execute("DELETE FROM account_sessions WHERE username=?", (name,))
            c.execute("DELETE FROM oidc_bindings WHERE username=?", (name,))
            self.reset_browser_journal(c,name)
            self.store.audit_event(c, "mfa-recovery-reset", self.store.current(c)[0], actor.username, name)

    def clean_sessions(self, c, now):
        c.execute("DELETE FROM account_sessions WHERE issued<=? OR last_seen<=?",
                  (now-SESSION_MAX,now-SESSION_IDLE))

    def oidc_bindings(self,provider):
        with self.conn() as c:
            return [dict(row) for row in c.execute(
                "SELECT b.username,b.subject,a.role FROM oidc_bindings b JOIN accounts a ON b.username=a.username WHERE b.provider=? ORDER BY b.username",(provider,))]

    def write_oidc_binding(self,provider,username,subject,actor):
        if not actor.recovery:raise AuthError("Local recovery administrator required")
        with self.conn() as c:
            self.store.begin_write(c)
            row=c.execute("SELECT enabled,mfa_secret FROM accounts WHERE username=?",(username,)).fetchone()
            if not row or not row["enabled"] or not row["mfa_secret"]:
                raise ValueError("An enabled named account with enrolled local TOTP is required")
            if c.execute("SELECT 1 FROM oidc_bindings WHERE provider=? AND subject=? AND username<>?",(provider,subject,username)).fetchone():
                raise ValueError("Provider subject is already bound to another account")
            c.execute("""INSERT INTO oidc_bindings VALUES(?,?,?) ON CONFLICT(username) DO UPDATE SET provider=excluded.provider,subject=excluded.subject""",
                      (username,provider,subject))
            c.execute("DELETE FROM account_sessions WHERE username=?",(username,))
            self.reset_browser_journal(c,username)
            self.store.audit_event(c,"oidc-binding-write",self.store.current(c)[0],actor.username,username)

    def revoke_oidc_binding(self,username,actor):
        if not actor.recovery:raise AuthError("Local recovery administrator required")
        with self.conn() as c:
            self.store.begin_write(c)
            c.execute("DELETE FROM oidc_bindings WHERE username=?",(username,))
            c.execute("DELETE FROM account_sessions WHERE username=?",(username,))
            self.reset_browser_journal(c,username)
            self.store.audit_event(c,"oidc-binding-revoke",self.store.current(c)[0],actor.username,username)

    def oidc_account(self,provider,subject):
        with self.conn() as c:
            row=c.execute("""SELECT a.username FROM accounts a JOIN oidc_bindings b ON a.username=b.username
                             WHERE b.provider=? AND b.subject=? AND a.enabled=1 AND a.mfa_secret<>''""",(provider,subject)).fetchone()
            if not row:raise AuthError("Centralized sign-in failed; start again")
            return row["username"]

    def _issue_session(self,c,row,now,action):
        self.clean_sessions(c,now)
        username=row["username"]
        c.execute(f"""DELETE FROM account_sessions WHERE username=? AND digest NOT IN
                     (SELECT digest FROM account_sessions WHERE username=? ORDER BY issued DESC,{self.store.session_order} DESC LIMIT 3)""",(username,username))
        raw="pbxs_"+secrets.token_urlsafe(32)
        c.execute("INSERT INTO account_sessions(digest,username,issued,last_seen) VALUES(?,?,?,?)",(session_digest(raw),username,now,now))
        self.store.audit_event(c,action,self.store.current(c)[0],username)
        return raw,self.principal(row)

    def login_oidc(self,username,provider,subject,code):
        # Single-use OIDC proof has already been validated; require existing
        # local TOTP independently from all provider claims.
        now=int(time.time());self.throttle(username,now)
        with self.conn() as c:
            self.store.begin_write(c)
            row=c.execute("""SELECT a.* FROM accounts a JOIN oidc_bindings b ON a.username=b.username
                             WHERE a.username=? AND b.provider=? AND b.subject=? AND a.enabled=1 AND a.mfa_secret<>''""",
                          (username,provider,subject)).fetchone()
            if not row:raise AuthError("Centralized sign-in failed; start again")
            step=accepted_step(row["mfa_secret"],code,row["mfa_last_step"],now)
            if step is None:raise AuthError("Centralized sign-in failed; start again")
            c.execute("UPDATE accounts SET mfa_last_step=? WHERE username=?",(step,username))
            return self._issue_session(c,row,now,"oidc-login")

    def login(self, body: Login):
        now = int(time.time())
        self.throttle(body.username, now)
        with self.conn() as c:
            self.store.begin_write(c)
            row = c.execute("SELECT * FROM accounts WHERE username=?", (body.username,)).fetchone()
            # A missing user still incurs the same expensive KDF.
            valid = verify_password(body.password,row["salt"] if row else bytes(16),
                                    row["password_hash"] if row else bytes(32))
            if not row or not row["enabled"] or not valid:
                raise AuthError("Invalid username, password or authenticator code")
            if row["mfa_secret"]:
                step = accepted_step(row["mfa_secret"],body.code,row["mfa_last_step"],now)
                if step is None:
                    raise AuthError("Invalid username, password or authenticator code")
                c.execute("UPDATE accounts SET mfa_last_step=? WHERE username=?", (step,body.username))
            return self._issue_session(c,row,now,"account-login")

    def resolve(self, raw, *, touch=True):
        if not re.fullmatch(r"pbxs_[A-Za-z0-9_-]{43}",raw):
            raise AuthError("Invalid or expired session")
        now = int(time.time())
        with self.conn() as c:
            if touch:
                self.store.begin_write(c)
                self.clean_sessions(c, now)
            # A background phone permission probe must not renew session idle
            # expiry. Both paths independently enforce the expiry boundaries.
            row = c.execute("""SELECT a.* FROM accounts a JOIN account_sessions s ON a.username=s.username
                               WHERE s.digest=? AND a.enabled=1 AND s.issued>? AND s.last_seen>?""",
                            (session_digest(raw),now-SESSION_MAX,now-SESSION_IDLE)).fetchone()
            if not row:
                raise AuthError("Invalid or expired session")
            if touch:
                c.execute("UPDATE account_sessions SET last_seen=? WHERE digest=?", (now,session_digest(raw)))
            return self.principal(row)

    def logout(self, raw):
        if re.fullmatch(r"pbxs_[A-Za-z0-9_-]{43}",raw):
            with self.conn() as c:
                self.store.begin_write(c)
                c.execute("DELETE FROM account_sessions WHERE digest=?", (session_digest(raw),))

    def verify_actor(self, c, actor, password):
        row = c.execute("SELECT * FROM accounts WHERE username=? AND enabled=1", (actor.username,)).fetchone()
        if not row or not verify_password(password,row["salt"],row["password_hash"]):
            raise AuthError("Invalid password or authenticator code")
        return row

    def change_password(self, actor, body):
        now=int(time.time())
        self.throttle(actor.username, now)
        with self.conn() as c:
            self.store.begin_write(c)
            row=self.verify_actor(c, actor, body.current_password)
            if row["mfa_secret"] and accepted_step(row["mfa_secret"],body.code,row["mfa_last_step"],now) is None:
                raise AuthError("Invalid password or authenticator code")
            salt=secrets.token_bytes(16)
            c.execute("UPDATE accounts SET salt=?,password_hash=?,mfa_last_step=?,mfa_pending='',mfa_pending_until=0 WHERE username=?",
                      (salt,password_hash(body.new_password,salt),
                       accepted_step(row["mfa_secret"],body.code,row["mfa_last_step"],now) if row["mfa_secret"] else -1,actor.username))
            c.execute("DELETE FROM account_sessions WHERE username=?", (actor.username,))
            self.reset_browser_journal(c,actor.username)
            self.store.audit_event(c,"password-change",self.store.current(c)[0],actor.username)

    def start_mfa(self, actor, body):
        now=int(time.time())
        self.throttle(actor.username, now)
        with self.conn() as c:
            self.store.begin_write(c)
            row=self.verify_actor(c,actor,body.password)
            if row["mfa_secret"]:
                raise AuthError("MFA already enabled; use recovery reset if necessary")
            secret=base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")
            c.execute("UPDATE accounts SET mfa_pending=?,mfa_pending_until=? WHERE username=?",
                      (secret,now+MFA_SETUP_TTL,actor.username))
            return {"secret":secret,"uri":"otpauth://totp/PBX:"+quote(actor.username,safe="")+
                    "?secret="+secret+"&issuer=PBX&algorithm=SHA1&digits=6&period=30","expires_in":MFA_SETUP_TTL}

    def confirm_mfa(self, actor, body):
        now=int(time.time())
        self.throttle(actor.username, now)
        with self.conn() as c:
            self.store.begin_write(c)
            row=c.execute("SELECT * FROM accounts WHERE username=? AND enabled=1", (actor.username,)).fetchone()
            if not row or row["mfa_secret"] or not row["mfa_pending"] or row["mfa_pending_until"]<=now:
                raise AuthError("MFA setup expired; restart enrollment")
            step=accepted_step(row["mfa_pending"],body.code,-1,now)
            if step is None:
                raise AuthError("Invalid authenticator code")
            c.execute("""UPDATE accounts SET mfa_secret=mfa_pending,mfa_last_step=?,
                         mfa_pending='',mfa_pending_until=0 WHERE username=?""", (step,actor.username))
            c.execute("DELETE FROM account_sessions WHERE username=?", (actor.username,))
            self.reset_browser_journal(c,actor.username)
            self.store.audit_event(c,"mfa-enable",self.store.current(c)[0],actor.username)
