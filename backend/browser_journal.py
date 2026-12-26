"""Opt-in, account-private browser observations; never an authoritative CDR."""
from __future__ import annotations

import json
import re
import secrets
import time
from typing import Literal
from pydantic import Field, model_validator
from config import StrictModel
from accounts import Principal, SESSION_IDLE, SESSION_MAX, session_digest

RETENTION_DAYS = 30
MAX_ENTRIES = 100
MAX_JSON = 65536
MAX_DURATION = 604800
HEX = r"^[a-f0-9]{32}$"
EMPTY = "{}"


class JournalUnavailable(Exception):
    pass


class JournalConflict(Exception):
    pass


class JournalChange(StrictModel):
    action: Literal["enable", "disable", "clear"]
    generation: str = Field(max_length=32, pattern=r"^(?:[a-f0-9]{32})?$")


class CallObservation(StrictModel):
    event_id: str = Field(pattern=HEX, min_length=32, max_length=32)
    direction: Literal["incoming", "outgoing"]
    # Empty means unknown caller or redacted internal feature. No caller
    # names, arbitrary SIP URI, keypad sequence, recording or credential.
    peer: str = Field(max_length=16, pattern=r"^(?:\+?[0-9]{1,15})?$")
    result: Literal["connected", "not-answered", "not-connected", "could-not-start"]
    connected_seconds: int | None = Field(default=None, ge=0, le=MAX_DURATION, strict=True)

    @model_validator(mode="after")
    def consistent(self):
        if (self.result == "connected") != (self.connected_seconds is not None):
            raise ValueError("Connected duration must match the observed result")
        if self.direction == "outgoing":
            if self.peer and (not re.fullmatch(r"[1-9][0-9]{2,3}", self.peer)
                              or self.peer in {"911","933","112","999","988"}):
                raise ValueError("Outgoing observation must be a numeric internal destination or redacted")
            if self.result == "not-answered":
                raise ValueError("Invalid outgoing observation")
        elif self.result not in ("connected","not-answered"):
            raise ValueError("Invalid incoming observation")
        return self


class JournalEntry(CallObservation):
    recorded_at: int = Field(ge=0, strict=True)


class JournalRecord(CallObservation):
    generation: str = Field(pattern=HEX, min_length=32, max_length=32)
    revision: int = Field(ge=0, strict=True)


class JournalState(StrictModel):
    generation: str = Field(pattern=HEX, min_length=32, max_length=32)
    entries: list[JournalEntry] = Field(max_length=MAX_ENTRIES)

    @model_validator(mode="after")
    def unique_events(self):
        if len({entry.event_id for entry in self.entries}) != len(self.entries):
            raise ValueError("Duplicate event")
        return self


class BrowserJournal:
    def __init__(self,store):
        self.store=store
        self.supported=bool(getattr(store,"browser_history_supported",False))

    def _decode(self,value):
        if value==EMPTY:
            return None
        if not isinstance(value,str) or len(value)>MAX_JSON:
            raise JournalUnavailable("Saved history unavailable")
        try:
            return JournalState.model_validate_json(value)
        except ValueError:
            raise JournalUnavailable("Saved history unavailable") from None

    @staticmethod
    def _trim(state,now):
        if state is None:return None
        lower=now-RETENTION_DAYS*86400
        return JournalState(generation=state.generation,entries=[
            entry for entry in state.entries if lower<entry.recorded_at<=now
        ][:MAX_ENTRIES])

    def _public(self,state):
        return {"supported":self.supported,"enabled":state is not None,
                "generation":state.generation if state else "",
                "entries":[entry.model_dump() for entry in state.entries] if state else [],
                "retention_days":RETENTION_DAYS,"max_entries":MAX_ENTRIES}

    def _load(self,c,actor:Principal,authorization,now):
        # Recheck the exact live session *inside* the same Store transaction
        # as consent and record mutation; never accept a stale dependency
        # principal after logout, credential rotation, or reassignment.
        if actor.role!="user" or not re.fullmatch(r"Bearer pbxs_[A-Za-z0-9_-]{43}",authorization):
            raise JournalConflict("Assigned session changed")
        row=c.execute("""SELECT a.private_call_journal FROM accounts a
            JOIN account_sessions s ON a.username=s.username
            WHERE a.username=? AND a.role='user' AND a.enabled=1 AND a.extension=?
              AND s.digest=? AND s.issued>? AND s.last_seen>?""",
            (actor.username,actor.extension,session_digest(authorization[7:]),now-SESSION_MAX,now-SESSION_IDLE)).fetchone()
        if row is None:raise JournalConflict("Assigned session changed")
        revision,cfg=self.store.current(c)
        if not any(e.number==actor.extension for e in cfg.extensions):
            raise JournalConflict("Phone assignment unavailable")
        return self._trim(self._decode(row[0]),now),revision

    @staticmethod
    def _write(c,username,state):
        value=state.model_dump_json() if state else EMPTY
        if len(value)>MAX_JSON:raise JournalUnavailable("Saved history capacity exceeded")
        c.execute("UPDATE accounts SET private_call_journal=? WHERE username=?",(value,username))

    def read(self,actor,authorization,now=None):
        if not self.supported:return self._public(None)
        now=int(time.time() if now is None else now)
        with self.store.account_connection() as c:
            self.store.begin_read(c)
            state,_=self._load(c,actor,authorization,now)
            return self._public(state)

    def change(self,actor,authorization,change,now=None):
        if not self.supported:raise JournalUnavailable("Saved history unavailable on this database schema")
        now=int(time.time() if now is None else now)
        with self.store.account_connection() as c:
            self.store.begin_write(c)
            state,revision=self._load(c,actor,authorization,now)
            if change.generation!=(state.generation if state else ""):
                raise JournalConflict("Saved history setting changed; refresh first")
            if change.action=="enable" and state is None:
                state=JournalState(generation=secrets.token_hex(16),entries=[])
            elif change.action=="clear" and state is not None:
                # A delayed save after a clear/disable must not resurrect data.
                state=JournalState(generation=secrets.token_hex(16),entries=[])
            elif change.action=="disable":
                state=None
            else:raise JournalConflict("Saved history setting changed; refresh first")
            self._write(c,actor.username,state)
            self.store.audit_event(c,"browser-history-"+change.action,revision,actor.username)
            return self._public(state)

    def record(self,actor,authorization,record,now=None):
        if not self.supported:raise JournalUnavailable("Saved history unavailable on this database schema")
        now=int(time.time() if now is None else now)
        with self.store.account_connection() as c:
            self.store.begin_write(c)
            state,revision=self._load(c,actor,authorization,now)
            if state is None or state.generation!=record.generation or revision!=record.revision:
                raise JournalConflict("Saved history consent or phone configuration changed")
            data=record.model_dump(exclude={"generation","revision"})
            prior=next((entry for entry in state.entries if entry.event_id==record.event_id),None)
            if prior:
                if prior.model_dump(exclude={"recorded_at"})!=data:
                    raise JournalConflict("Observation identifier already used")
                return self._public(state)
            entry=JournalEntry(**data,recorded_at=now)
            state=JournalState(generation=state.generation,entries=[entry,*state.entries][:MAX_ENTRIES])
            self._write(c,actor.username,state)
            return self._public(state)

    def cleanup(self,now=None):
        if not self.supported:return
        now=int(time.time() if now is None else now)
        with self.store.account_connection() as c:
            self.store.begin_write(c)
            rows=c.execute("SELECT username,role,enabled,private_call_journal FROM accounts WHERE private_call_journal<>?",(EMPTY,)).fetchall()
            for row in rows:
                if row["role"]!="user" or not row["enabled"]:
                    self._write(c,row["username"],None)
                    continue
                try:state=self._decode(row["private_call_journal"])
                except JournalUnavailable:continue  # Fail closed on access, never log private contents.
                trimmed=self._trim(state,now)
                if state!=trimmed:self._write(c,row["username"],trimmed)
