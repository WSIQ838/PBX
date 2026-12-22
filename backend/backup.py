"""Versioned encrypted configuration/account backup, never an engine reload."""
from __future__ import annotations

import base64
import binascii
from datetime import datetime, timezone
import hashlib
import hmac
from pathlib import Path
import secrets
import os
import tempfile
from threading import BoundedSemaphore

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import Field, field_validator, model_validator, ValidationError

from accounts import Account, ContactWrite, MAX_ACCOUNTS
from config import Configuration, StrictModel, matches
from prompts import canonical_prompt, MAX_PROMPTS
from store import Conflict

MAGIC = b"PBXBACKUP\x01"
MAX_ARCHIVE = 82 * 1024 * 1024
MAX_ENCODED = ((MAX_ARCHIVE + 2) // 3) * 4
# Memory-intensive KDF and whole-document backup; permit one local archive operation.
BACKUP_LOCK = BoundedSemaphore(1)


class BackupBusy(Exception):
    pass


class BackupRequest(StrictModel):
    passphrase: str = Field(min_length=18, max_length=256)

    @field_validator("passphrase")
    @classmethod
    def meaningful_passphrase(cls, value):
        if len(value.strip()) < 18 or "\x00" in value:
            raise ValueError("use a passphrase of at least 18 characters")
        return value


class RestoreRequest(BackupRequest):
    revision: int
    archive: str = Field(min_length=1, max_length=MAX_ENCODED)
    preview_digest: str | None = Field(default=None,pattern=r"^[a-f0-9]{64}$")


class PromptRecord(StrictModel):
    identifier: str
    label: str
    data: str = Field(min_length=4, max_length=1_500_000)

    @field_validator("identifier")
    @classmethod
    def valid_identifier(cls,v): return matches(v, r"custom-[a-f0-9]{64}", "greeting ID")

    @field_validator("label")
    @classmethod
    def valid_label(cls,v): return matches(v, r"[A-Za-z0-9 ._'-]{1,60}", "greeting label")


class AccountRecord(StrictModel):
    profile: Account
    salt: str
    password_hash: str
    mfa_secret: str = ""
    mfa_last_step: int = Field(default=-1,ge=-1,le=2**40)

    @field_validator("salt")
    @classmethod
    def valid_salt(cls,v): return matches(v,r"[a-f0-9]{32}","password salt")

    @field_validator("password_hash")
    @classmethod
    def valid_hash(cls,v): return matches(v,r"[a-f0-9]{64}","password hash")

    @field_validator("mfa_secret")
    @classmethod
    def valid_mfa(cls,v):
        return matches(v,r"[A-Z2-7]{32}","authenticator seed") if v else ""

    @model_validator(mode="after")
    def valid_profile(self):
        if self.profile.password:
            raise ValueError("raw account password not permitted")
        if not self.mfa_secret and self.mfa_last_step != -1:
            raise ValueError("invalid MFA replay state")
        return self


class Archive(StrictModel):
    created_utc: str = Field(max_length=40)
    source_revision: int = Field(ge=0)
    config: Configuration
    accounts: list[AccountRecord] = Field(max_length=MAX_ACCOUNTS)
    prompts: list[PromptRecord] = Field(max_length=MAX_PROMPTS)
    shared_contacts: list[ContactWrite] = Field(default_factory=list,max_length=500)

    @model_validator(mode="after")
    def valid_refs(self):
        usernames=[a.profile.username for a in self.accounts]
        enabled_extensions=[a.profile.extension for a in self.accounts if a.profile.enabled and a.profile.role=="user"]
        prompt_ids=[p.identifier for p in self.prompts]
        if len(set(usernames))!=len(usernames) or len(set(enabled_extensions))!=len(enabled_extensions) or len(set(prompt_ids))!=len(prompt_ids):
            raise ValueError("duplicate backup account, assignment or greeting")
        if any(not x.identifier for x in self.shared_contacts) or len({x.identifier for x in self.shared_contacts})!=len(self.shared_contacts) or len({x.number for x in self.shared_contacts})!=len(self.shared_contacts):
            raise ValueError("invalid or duplicate shared contact")
        if set(enabled_extensions)-{e.number for e in self.config.extensions}:
            raise ValueError("missing account extension")
        if self.config.custom_prompts()-set(prompt_ids):
            raise ValueError("missing backup greeting or recording notice")
        return self


def derive_key(passphrase: str, salt: bytes):
    return hashlib.scrypt(passphrase.encode("utf-8"), salt=salt, n=2**17, r=8, p=1,
                          maxmem=192*1024*1024, dklen=32)


def encrypt_archive(payload: Archive, passphrase: str) -> bytes:
    salt,nonce=secrets.token_bytes(16),secrets.token_bytes(12)
    header=MAGIC+salt+nonce
    data=payload.model_dump_json().encode("utf-8")
    encrypted=header+AESGCM(derive_key(passphrase,salt)).encrypt(nonce,data,header)
    if len(encrypted)>MAX_ARCHIVE:
        raise ValueError("backup exceeds the supported archive size")
    return encrypted


def decrypt_archive(blob: bytes, passphrase: str) -> Archive:
    if not blob.startswith(MAGIC) or not len(MAGIC)+16+12+16<=len(blob)<=MAX_ARCHIVE:
        raise ValueError("invalid or unsupported backup")
    offset=len(MAGIC)
    salt,nonce=blob[offset:offset+16],blob[offset+16:offset+28]
    header=blob[:offset+28]
    try:
        clear=AESGCM(derive_key(passphrase,salt)).decrypt(nonce,blob[offset+28:],header)
        payload=Archive.model_validate_json(clear)
        # Ensure real SIP/PIN secrets are present, never substitute local stored credentials.
        payload.config.with_secrets(Configuration())
        return payload
    except (InvalidTag,ValidationError,ValueError,UnicodeError) as exc:
        raise ValueError("invalid, modified or incorrectly decrypted backup") from exc


def capture(store):
    with store.connect() as c:
        store.begin_write(c)
        rev,config=store.current(c)
        accounts=[]
        for row in c.execute("""SELECT username,display_name,department,role,extension,enabled,salt,
                                password_hash,mfa_secret,mfa_last_step FROM accounts ORDER BY username"""):
            name,display,dept,role,ext,enabled,salt,digest,seed,step=row
            profile=Account(username=name,display_name=display,department=dept,role=role,extension=ext,enabled=bool(enabled))
            accounts.append(AccountRecord(profile=profile,salt=salt.hex(),password_hash=digest.hex(),
                                          mfa_secret=seed,mfa_last_step=step))
        prompts=[]
        for identifier,label in c.execute("SELECT id,label FROM prompts ORDER BY id"):
            with (store.prompts/(identifier+".wav")).open("rb") as stream:
                data=base64.b64encode(stream.read(1_100_001)).decode("ascii")
            actual,_,_=canonical_prompt(data)
            if actual!=identifier:
                raise ValueError("stored greeting failed integrity validation")
            prompts.append(PromptRecord(identifier=identifier,label=label,data=data))
        shared_contacts=[ContactWrite(identifier=identifier,version=version,name=name,number=number)
                         for identifier,version,name,number in c.execute("SELECT identifier,version,name,number FROM shared_contacts ORDER BY identifier LIMIT 501")]
        return Archive(created_utc=datetime.now(timezone.utc).isoformat(),source_revision=rev,
                       config=config.with_secrets(Configuration()),accounts=accounts,prompts=prompts,shared_contacts=shared_contacts)


def validated_prompts(payload:Archive):
    prompts={}
    for p in payload.prompts:
        identifier,wav,seconds=canonical_prompt(p.data)
        if identifier!=p.identifier:
            raise ValueError("greeting identifier does not match its content")
        prompts[identifier]=(p.label,wav,seconds)
    return prompts


def restore_digest(data,revision):
    # A binding to the exact authenticated encrypted archive and draft revision,
    # not a credential or substitute for the local recovery-token permission.
    digest=hashlib.sha256(b"pbx-backup-preview/v1\x00"+str(revision).encode("ascii")+b"\x00")
    digest.update(data)
    return digest.hexdigest()


def archive_data(body):
    try:
        return base64.b64decode(body.archive,validate=True)
    except (binascii.Error,ValueError) as exc:
        raise ValueError("invalid backup encoding") from exc


def preview_backup(store,body:RestoreRequest):
    if not BACKUP_LOCK.acquire(blocking=False):
        raise BackupBusy("Another backup operation is active")
    try:
        data=archive_data(body)
        payload=decrypt_archive(data,body.passphrase)
        prompts=validated_prompts(payload)
        with store.connect() as c:
            store.begin_write(c)
            current,_=store.current(c)
            if current!=body.revision:
                raise Conflict("Configuration changed; refresh before previewing")
            existing={r[0] for r in c.execute("SELECT id FROM prompts")}
            if len(existing|set(prompts))>MAX_PROMPTS:
                raise ValueError("greeting libraries exceed the combined capacity")
        # Never disclose account names, phone numbers, carrier credentials,
        # audio, hashes or plaintext archive contents in the preview.
        return {"source_revision":payload.source_revision,"target_revision":current,
                "extensions":len(payload.config.extensions),"accounts":len(payload.accounts),
                "shared_contacts":len(payload.shared_contacts),"greetings":len(prompts),
                "combined_greetings":len(existing|set(prompts)),
                "preview_digest":restore_digest(data,current),"status":"restore-preview"}
    finally:
        BACKUP_LOCK.release()


def restore(store,payload: Archive,expected: int,actor: str):
    # Fully validate assets and configuration before any writes.
    config=payload.config.with_secrets(Configuration())
    prompts=validated_prompts(payload)
    with store.connect() as c:
        store.begin_write(c)
        current,previous=store.current(c)
        if current!=expected:
            raise Conflict("Configuration changed; refresh before restoring")
        existing={r[0] for r in c.execute("SELECT id FROM prompts")}
        if len(existing|set(prompts))>MAX_PROMPTS:
            raise ValueError("greeting libraries exceed the combined capacity")
        # Files are content-addressed. If the DB transaction fails, any orphan file has no registry entry.
        for identifier,(label,wav,seconds) in prompts.items():
            with tempfile.NamedTemporaryFile(dir=store.prompts,delete=False) as tmp:
                path=Path(tmp.name)
                tmp.write(wav)
            try:
                path.chmod(0o600)
                os.replace(path,store.prompts/(identifier+".wav"))
                c.execute("INSERT INTO prompts VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET label=excluded.label,seconds=excluded.seconds",(identifier,label,seconds))
            finally:
                path.unlink(missing_ok=True)
        # Named sessions and pending MFA enrollment are never restored.
        c.execute("DELETE FROM account_sessions")
        c.execute("DELETE FROM oidc_bindings")
        c.execute("DELETE FROM declared_availability")
        # Device inventory is host-specific metadata, not portable config.
        if store.has_table(c,"device_inventory"):
            c.execute("DELETE FROM device_inventory")
        if store.has_table(c,"enrollments"):
            c.execute("DELETE FROM enrollments")
        c.execute("DELETE FROM login_attempts")
        for table in ("calendar_signal_grants","branch_delivery_sites","branch_fleet_sites","chat_messages","chat_members","portal_sms_attempts","portal_sms_grant","portal_sms_secondary_grants"):
            if store.has_table(c,table):
                c.execute("DELETE FROM "+table)
        c.execute("DELETE FROM accounts")
        for a in payload.accounts:
            p=a.profile
            c.execute("""INSERT INTO accounts(username,display_name,department,role,extension,enabled,salt,
                         password_hash,mfa_secret,mfa_last_step) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                      (p.username,p.display_name,p.department,p.role,p.extension,int(p.enabled),
                       bytes.fromhex(a.salt),bytes.fromhex(a.password_hash),a.mfa_secret,a.mfa_last_step))
        # Replace, never merge, the organization-wide directory to avoid sharing
        # prior deployment contacts with newly restored accounts. Legacy archives
        # have an empty directory.
        c.execute("DELETE FROM shared_contacts")
        c.executemany("INSERT INTO shared_contacts(identifier,version,name,number) VALUES(?,?,?,?)",
                      [(x.identifier,x.version,x.name,x.number) for x in payload.shared_contacts])
        store.validate_account_extensions(c,config)
        store.validate_prompts(c,config)
        c.execute("INSERT INTO previous_settings VALUES(1,?,?) ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,data=excluded.data",(current,previous.model_dump_json()))
        c.execute("UPDATE settings SET revision=?,data=? WHERE id=1",(current+1,config.model_dump_json()))
        store.audit_event(c,"encrypted-backup-restore",current+1,actor)
        return current+1


def create_backup(store,passphrase,actor):
    if not BACKUP_LOCK.acquire(blocking=False):
        raise BackupBusy("Another backup operation is active")
    try:
        payload=capture(store)
        data=encrypt_archive(payload,passphrase)
        with store.connect() as c:
            store.begin_write(c)
            store.audit_event(c,"encrypted-backup-export",payload.source_revision,actor)
        return data
    finally:
        BACKUP_LOCK.release()


def import_backup(store,body: RestoreRequest,actor):
    if not BACKUP_LOCK.acquire(blocking=False):
        raise BackupBusy("Another backup operation is active")
    try:
        data=archive_data(body)
        if body.preview_digest is not None and not hmac.compare_digest(
                body.preview_digest,restore_digest(data,body.revision)):
            raise Conflict("Archive or draft changed; preview restore again")
        payload=decrypt_archive(data,body.passphrase)
        return restore(store,payload,body.revision,actor)
    finally:
        BACKUP_LOCK.release()
