"""Bounded, separately isolated inbound-message lab. No media retrieval or outbound actions."""
from __future__ import annotations
import hashlib
import json
import re
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlsplit
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator
from messaging import E164, number_map

MAX_BODY = 16_384
MAX_ROWS = 5000
MAX_AGE = 30 * 86400
TOKEN = re.compile(r"[a-f0-9]{64}")


def normalize_number(value: str) -> str:
    # Restrict this lab to canonical NANP sender/recipient numbers; carrier may omit '+'.
    value = "+" + value.removeprefix("+")
    if not E164.fullmatch(value):
        raise ValueError("Only NANP E.164 numbers are supported")
    return value


class Origination(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["mo"]
    to: str
    from_: str = Field(alias="from")
    body: str = Field(max_length=2000)
    media: list[str] = Field(default_factory=list, max_length=10)
    received_at: str = Field(max_length=40)

    @field_validator("to", "from_")
    @classmethod
    def valid_number(cls, value):
        return normalize_number(value)

    @field_validator("body")
    @classmethod
    def valid_body(cls, value):
        if any(ord(c)<32 and c not in "\n\t\r" for c in value):
            raise ValueError("Invalid message text")
        return value

    @field_validator("media")
    @classmethod
    def valid_media(cls, urls):
        for url in urls:
            if len(url)>2048 or any(c.isspace() for c in url):
                raise ValueError("Invalid media metadata")
            p = urlsplit(url)
            if p.scheme != "https" or not p.hostname or p.username or p.password:
                raise ValueError("Invalid media metadata")
        return urls

    @field_validator("received_at")
    @classmethod
    def valid_timestamp(cls, value):
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None or not 2000 <= dt.year <= 2100:
            raise ValueError("A bounded timezone-aware ISO timestamp is required")
        return dt.astimezone(timezone.utc).isoformat(timespec="microseconds")

    @property
    def fingerprint(self):
        # MO callback schema has no stable provider ID. Hash canonical payload for retries.
        return hashlib.sha256(json.dumps(self.model_dump(by_alias=True),sort_keys=True,
                         separators=(",",":"),ensure_ascii=True).encode()).hexdigest()


class InboxWriter:
    def __init__(self, path: Path, recipients: list[str], senders: list[str], pair_policy=""):
        self.path = path
        self.recipients = frozenset(normalize_number(n) for n in recipients)
        self.senders = frozenset(normalize_number(n) for n in senders)
        if not 1 <= len(self.recipients) <= 10 or not 1 <= len(self.senders) <= 20:
            raise ValueError("Configure explicit inbound test recipients and senders")
        self.pairs=None
        if pair_policy:
            pairs=number_map(pair_policy,max_lines=10,max_peers=20)
            if set(pairs)!=self.recipients or set(n for peers in pairs.values() for n in peers)!=self.senders:
                raise ValueError("Exact inbound pairs must match the configured recipient and sender sets")
            self.pairs={line:frozenset(peers) for line,peers in pairs.items()}
        with closing(self.connect()) as conn, conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS inbox(
                fingerprint TEXT PRIMARY KEY, inserted INTEGER NOT NULL,
                received TEXT NOT NULL, sender TEXT NOT NULL, recipient TEXT NOT NULL,
                body TEXT NOT NULL, media_count INTEGER NOT NULL)""")
            conn.execute("CREATE INDEX IF NOT EXISTS inbox_time ON inbox(inserted DESC, fingerprint DESC)")
            self._prune(conn, int(time.time()))

    def connect(self):
        c = sqlite3.connect(self.path, timeout=4)
        c.execute("PRAGMA secure_delete=ON")
        return c

    def _prune(self, conn, now):
        conn.execute("DELETE FROM inbox WHERE inserted < ?", (now-MAX_AGE,))
        conn.execute("""DELETE FROM inbox WHERE fingerprint IN
            (SELECT fingerprint FROM inbox ORDER BY inserted DESC,rowid DESC LIMIT -1 OFFSET ?)""",(MAX_ROWS,))

    def prune(self):
        with closing(self.connect()) as conn, conn:
            self._prune(conn, int(time.time()))

    def ingest(self, message: Origination):
        if (message.to not in self.recipients or message.from_ not in self.senders
                or (self.pairs is not None and message.from_ not in self.pairs.get(message.to,()))):
            return False  # authenticated but outside the test allowlist; do not retain
        now = int(time.time())
        received = datetime.fromisoformat(message.received_at).timestamp()
        if received < now-MAX_AGE or received > now+300:
            return False
        with closing(self.connect()) as conn, conn:
            # Do not store media URLs or fetch any content from the network.
            conn.execute("INSERT OR IGNORE INTO inbox VALUES(?,?,?,?,?,?,?)",
                         (message.fingerprint,now,message.received_at,message.from_,message.to,message.body,len(message.media)))
            self._prune(conn, now)
        return True


def inbox_listing(path: Path, recipient: str = "", sender: str = "", before: int | None = None, *, since: int | None=None):
    """Read-only data path for administrators, with no API access to the gateway secret."""
    if not path.is_file():
        return {"enabled":True,"ready":False,"messages":[],"next_before":None}
    clauses, params = ["inserted >= ?"], [int(time.time())-MAX_AGE]
    if recipient:
        clauses.append("recipient = ?");params.append(normalize_number(recipient))
    if sender:
        clauses.append("sender = ?");params.append(normalize_number(sender))
    if before is not None:
        clauses.append("rowid < ?");params.append(before)
    if since is not None:
        clauses.extend(("inserted >= ?","received >= ?"))
        params.extend((since,datetime.fromtimestamp(since,timezone.utc).isoformat(timespec="microseconds")))
    try:
        with closing(sqlite3.connect(f"file:{quote(str(path),safe='/')}?mode=ro",uri=True,timeout=4)) as conn:
            conn.row_factory = sqlite3.Row
            rows=conn.execute("SELECT rowid AS cursor,received,sender,recipient,body,media_count FROM inbox WHERE "+
                              " AND ".join(clauses)+" ORDER BY rowid DESC LIMIT 101",params).fetchall()
    except sqlite3.Error:
        return {"enabled":True,"ready":False,"messages":[],"next_before":None}
    messages=[dict(r) for r in rows[:100]]
    return {"enabled":True,"ready":True,"messages":messages,
            "next_before":messages[-1]["cursor"] if len(rows)>100 else None}
