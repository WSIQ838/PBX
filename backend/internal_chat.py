"""Opt-in, single-host private internal messages. No SIP, SMS, or carrier access."""
from __future__ import annotations

import re
import secrets
import time
import unicodedata
from pydantic import Field, field_validator
from accounts import AuthError, SESSION_IDLE, SESSION_MAX, session_digest
from config import StrictModel

AGE = 30 * 86400
MAX_ROWS = 10_000
THREAD_ROWS = 100
ID = re.compile(r"[a-f0-9]{32}")


class ChatUnavailable(Exception):
    pass


class ChatConflict(Exception):
    pass


class ChatLimited(Exception):
    pass


def identifier(value):
    if not ID.fullmatch(value):
        raise ValueError("Invalid chat identifier")
    return value


class ChatMembership(StrictModel):
    joined: bool


class ChatSend(StrictModel):
    peer: str
    request_id: str
    body: str = Field(min_length=1, max_length=1000)

    _peer = field_validator("peer")(identifier)
    _request = field_validator("request_id")(identifier)

    @field_validator("body")
    @classmethod
    def valid_body(cls, value):
        if not value.strip() or len(value.encode("utf-8")) > 4000 or any(
            unicodedata.category(ch) in ("Cc", "Cs") and ch not in "\n\t" for ch in value
        ):
            raise ValueError("Invalid message text")
        return value


class ChatRead(StrictModel):
    peer: str
    messages: list[str] = Field(min_length=1, max_length=THREAD_ROWS)

    _peer = field_validator("peer")(identifier)

    @field_validator("messages")
    @classmethod
    def valid_messages(cls, values):
        if len(set(values)) != len(values):
            raise ValueError("Duplicate message identifiers")
        return [identifier(v) for v in values]


class InternalChat:
    def __init__(self, store, enabled):
        self.store, self.enabled = store, enabled
        store.initialize_feature("internal_chat","""
                CREATE TABLE IF NOT EXISTS chat_members (
                    username TEXT PRIMARY KEY, extension TEXT NOT NULL,
                    member_id TEXT NOT NULL UNIQUE
                );
                CREATE TABLE IF NOT EXISTS chat_messages (
                    id TEXT PRIMARY KEY, sender TEXT NOT NULL, recipient TEXT NOT NULL,
                    at INTEGER NOT NULL, body TEXT NOT NULL, seen INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS chat_sender_time ON chat_messages(sender,at);
                CREATE INDEX IF NOT EXISTS chat_recipient_time ON chat_messages(recipient,at);
                CREATE INDEX IF NOT EXISTS chat_time ON chat_messages(at);
                CREATE TRIGGER IF NOT EXISTS chat_account_changed
                AFTER UPDATE OF extension,role,enabled,salt,mfa_secret ON accounts
                WHEN OLD.extension<>NEW.extension OR OLD.role<>NEW.role OR
                     OLD.enabled<>NEW.enabled OR OLD.salt<>NEW.salt OR
                     (OLD.mfa_secret<>'' AND NEW.mfa_secret='')
                BEGIN
                    DELETE FROM chat_messages WHERE sender IN
                        (SELECT member_id FROM chat_members WHERE username=OLD.username)
                        OR recipient IN
                        (SELECT member_id FROM chat_members WHERE username=OLD.username);
                    DELETE FROM chat_members WHERE username=OLD.username;
                END;
                CREATE TRIGGER IF NOT EXISTS chat_account_removed
                AFTER DELETE ON accounts
                BEGIN
                    DELETE FROM chat_messages WHERE sender IN
                        (SELECT member_id FROM chat_members WHERE username=OLD.username)
                        OR recipient IN
                        (SELECT member_id FROM chat_members WHERE username=OLD.username);
                    DELETE FROM chat_members WHERE username=OLD.username;
                END;
                CREATE TRIGGER IF NOT EXISTS chat_binding_insert
                AFTER INSERT ON oidc_bindings
                BEGIN
                    DELETE FROM chat_messages WHERE sender IN
                        (SELECT member_id FROM chat_members WHERE username=NEW.username)
                        OR recipient IN
                        (SELECT member_id FROM chat_members WHERE username=NEW.username);
                    DELETE FROM chat_members WHERE username=NEW.username;
                END;
                CREATE TRIGGER IF NOT EXISTS chat_binding_update
                AFTER UPDATE ON oidc_bindings
                BEGIN
                    DELETE FROM chat_messages WHERE sender IN
                        (SELECT member_id FROM chat_members WHERE username=OLD.username)
                        OR recipient IN
                        (SELECT member_id FROM chat_members WHERE username=OLD.username);
                    DELETE FROM chat_members WHERE username=OLD.username;
                END;
                CREATE TRIGGER IF NOT EXISTS chat_binding_delete
                AFTER DELETE ON oidc_bindings
                BEGIN
                    DELETE FROM chat_messages WHERE sender IN
                        (SELECT member_id FROM chat_members WHERE username=OLD.username)
                        OR recipient IN
                        (SELECT member_id FROM chat_members WHERE username=OLD.username);
                    DELETE FROM chat_members WHERE username=OLD.username;
                END;
            """)
        self.cleanup()

    def _prune(self, c, now):
        c.execute("DELETE FROM chat_messages WHERE at < ?", (now - AGE,))
        c.execute(f"""DELETE FROM chat_messages WHERE id IN (
                   SELECT id FROM chat_messages ORDER BY at DESC,{self.store.chat_order} DESC {self.store.chat_unbounded_limit} OFFSET ?)""",
                  (MAX_ROWS,))

    def cleanup(self):
        with self.store.connect() as c:
            self.store.enable_secure_delete(c)
            self.store.begin_write(c)
            if not self.enabled:
                c.execute("DELETE FROM chat_messages")
                c.execute("DELETE FROM chat_members")
            else:
                self._prune(c, int(time.time()))

    def _actor(self, c, actor, authorization, now):
        # Recheck the actual session and assignment inside the same transaction as
        # message access. An earlier resolved Principal is not a durable grant.
        if not self.enabled:
            raise ChatUnavailable("Internal messaging is disabled")
        if not authorization.startswith("Bearer "):
            raise AuthError("Invalid or expired session")
        raw = authorization[7:]
        if not re.fullmatch(r"pbxs_[A-Za-z0-9_-]{43}", raw):
            raise AuthError("Invalid or expired session")
        row = c.execute("""SELECT a.extension FROM accounts a JOIN account_sessions s
                            ON a.username=s.username WHERE s.digest=? AND a.username=?
                            AND a.role='user' AND a.enabled=1 AND a.extension=?
                            AND s.issued>? AND s.last_seen>?""",
                        (session_digest(raw), actor.username, actor.extension,
                         now-SESSION_MAX, now-SESSION_IDLE)).fetchone()
        rev, config = self.store.current(c)
        if not row or actor.role != "user" or not any(e.number == actor.extension for e in config.extensions):
            raise AuthError("Account assignment or session changed")
        member = c.execute("SELECT member_id FROM chat_members WHERE username=? AND extension=?",
                           (actor.username, actor.extension)).fetchone()
        return rev, member[0] if member else ""

    def _peer(self, c, member, peer):
        if not member or peer == member or not ID.fullmatch(peer):
            raise ChatUnavailable("Conversation unavailable")
        row = c.execute("""SELECT a.extension,a.display_name FROM chat_members m
                           JOIN accounts a ON a.username=m.username AND a.extension=m.extension
                           WHERE m.member_id=? AND a.role='user' AND a.enabled=1""",
                        (peer,)).fetchone()
        if not row:
            raise ChatUnavailable("Conversation unavailable")
        return {"id": peer, "extension": row[0], "name": row[1]}

    def membership(self, actor, authorization, joined):
        with self.store.connect() as c:
            self.store.enable_secure_delete(c)
            self.store.begin_write(c)
            rev, member = self._actor(c, actor, authorization, int(time.time()))
            if joined and not member:
                c.execute("INSERT INTO chat_members VALUES(?,?,?)",
                          (actor.username, actor.extension, secrets.token_hex(16)))
                self.store.audit_event(c, "internal-chat-join", rev, actor.username)
            elif not joined and member:
                c.execute("DELETE FROM chat_messages WHERE sender=? OR recipient=?", (member, member))
                c.execute("DELETE FROM chat_members WHERE member_id=?", (member,))
                self.store.audit_event(c, "internal-chat-leave", rev, actor.username)
        return self.status(actor, authorization)

    def status(self, actor, authorization):
        now = int(time.time())
        with self.store.connect() as c:
            self.store.begin_read(c)
            _, member = self._actor(c, actor, authorization, now)
            if not member:
                return {"enabled": True, "joined": False, "peers": []}
            rows = c.execute("""SELECT m.member_id,a.extension,a.display_name,
                       (SELECT COUNT(*) FROM chat_messages t
                        WHERE t.sender=m.member_id AND t.recipient=? AND t.seen=0 AND t.at>=?)
                       FROM chat_members m JOIN accounts a
                       ON a.username=m.username AND a.extension=m.extension
                       WHERE m.member_id<>? AND a.role='user' AND a.enabled=1
                       ORDER BY a.extension""", (member, now-AGE, member)).fetchall()
            return {"enabled": True, "joined": True,
                    "peers": [{"id": i, "extension": e, "name": n, "unread": u} for i,e,n,u in rows]}

    def thread(self, actor, authorization, peer):
        now = int(time.time())
        with self.store.connect() as c:
            self.store.begin_read(c)
            _, member = self._actor(c, actor, authorization, now)
            target = self._peer(c, member, peer)
            rows = c.execute(f"""SELECT id,sender,at,body,seen FROM chat_messages
                  WHERE at>=? AND ((sender=? AND recipient=?) OR (sender=? AND recipient=?))
                  ORDER BY at DESC,{self.store.chat_order} DESC LIMIT ?""",
                (now-AGE,member, peer, peer, member, THREAD_ROWS+1)).fetchall()
            return {"peer": target, "truncated": len(rows)>THREAD_ROWS,
                    "messages": [{"id": i, "direction":"outgoing" if s==member else "incoming",
                                  "at": t, "body": b, "read": bool(seen)}
                                 for i,s,t,b,seen in reversed(rows[:THREAD_ROWS])]}

    def send(self, actor, authorization, request):
        now = int(time.time())
        with self.store.connect() as c:
            self.store.enable_secure_delete(c)
            self.store.begin_write(c)
            _, member = self._actor(c, actor, authorization, now)
            self._peer(c, member, request.peer)
            self._prune(c, now)
            if c.execute("SELECT 1 FROM chat_messages WHERE id=?", (request.request_id,)).fetchone():
                raise ChatConflict("Message identifier already recorded; refresh conversation")
            minute, daily = c.execute("""SELECT COALESCE(SUM(CASE WHEN at>? THEN 1 ELSE 0 END),0),COUNT(*) FROM chat_messages
                      WHERE sender=? AND at>?""",(now-60,member,now-86400)).fetchone()
            if minute >= 10 or daily >= 200:
                raise ChatLimited("Internal message sending limit reached")
            c.execute("INSERT INTO chat_messages(id,sender,recipient,at,body) VALUES(?,?,?,?,?)",
                      (request.request_id, member, request.peer, now, request.body))
            self._prune(c, now)
        return {"stored": True, "id": request.request_id}

    def read(self, actor, authorization, request):
        now = int(time.time())
        with self.store.connect() as c:
            self.store.begin_write(c)
            _, member = self._actor(c, actor, authorization, now)
            self._peer(c, member, request.peer)
            # Only exact IDs from the displayed peer to this recipient. No
            # sender-side access and no marking unseen concurrent arrivals.
            c.executemany("UPDATE chat_messages SET seen=1 WHERE id=? AND recipient=? AND sender=? AND at>=?",
                          [(i,member,request.peer,now-AGE) for i in request.messages])
        return {"updated": True}
