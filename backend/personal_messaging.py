"""Single dedicated SMS/MMS line for an explicitly assigned HTTPS user.

Reuse the existing provider transport, attempt limit and bounded text history.
A grant is not a carrier credential or a general-purpose messaging permission.
"""
from datetime import datetime, timezone
import hashlib
import json
import re
import secrets
import time
from typing import Literal
from pydantic import Field, field_validator
from accounts import AuthError, SESSION_IDLE, SESSION_MAX, session_digest, normalize_username
from config import StrictModel, extension_number
from messaging import SendMessage, MessageConflict, MessageLimited, HISTORY_AGE
from inbox import inbox_listing

ID=re.compile(r"[a-f0-9]{32}")

def valid_grant(v):
    if not ID.fullmatch(v):raise ValueError("Invalid grant")
    return v

class LineUnavailable(Exception):pass

class LineAssign(StrictModel):
    username:str
    extension:str
    revision:int=Field(ge=0)
    confirmed:Literal[True]
    _username=field_validator("username")(normalize_username)
    _extension=field_validator("extension")(extension_number)

class LineRevoke(StrictModel):
    grant_id:str
    _grant=field_validator("grant_id")(valid_grant)

class LineSend(SendMessage):
    grant_id:str
    _grant=field_validator("grant_id")(valid_grant)

class PersonalMessaging:
    def __init__(self,store,messaging,inbox_path,enabled):
        self.store,self.messaging,self.inbox_path,self.enabled=store,messaging,inbox_path,enabled
        if enabled and (not messaging or not messaging.history or not inbox_path):
            raise RuntimeError("Personal messaging requires messaging history and isolated inbound receiver")
        self.policy=hashlib.sha256(json.dumps([messaging.mode,messaging.sender,messaging.recipients,
            messaging.approved_media,messaging.daily_limit],separators=(",",":")).encode()).hexdigest() if messaging else ""
        with store.connect() as c:
            c.executescript("""
              CREATE TABLE IF NOT EXISTS portal_sms_grant(
                singleton INTEGER PRIMARY KEY CHECK(singleton=1), grant_id TEXT NOT NULL UNIQUE,
                username TEXT NOT NULL, extension TEXT NOT NULL, policy TEXT NOT NULL, since INTEGER NOT NULL);
              CREATE TABLE IF NOT EXISTS portal_sms_attempts(
                request_id TEXT PRIMARY KEY, grant_id TEXT NOT NULL);
              CREATE TRIGGER IF NOT EXISTS portal_sms_grant_deleted
              AFTER DELETE ON portal_sms_grant
              BEGIN DELETE FROM portal_sms_attempts WHERE grant_id=OLD.grant_id; END;
              CREATE TRIGGER IF NOT EXISTS portal_sms_account_changed
              AFTER UPDATE OF extension,role,enabled,salt,mfa_secret ON accounts
              WHEN OLD.extension<>NEW.extension OR OLD.role<>NEW.role OR OLD.enabled<>NEW.enabled OR
                   OLD.salt<>NEW.salt OR (OLD.mfa_secret<>'' AND NEW.mfa_secret='')
              BEGIN DELETE FROM portal_sms_grant WHERE username=OLD.username; END;
              CREATE TRIGGER IF NOT EXISTS portal_sms_account_removed
              AFTER DELETE ON accounts
              BEGIN DELETE FROM portal_sms_grant WHERE username=OLD.username; END;
              CREATE TRIGGER IF NOT EXISTS portal_sms_binding_insert
              AFTER INSERT ON oidc_bindings
              BEGIN DELETE FROM portal_sms_grant WHERE username=NEW.username; END;
              CREATE TRIGGER IF NOT EXISTS portal_sms_binding_update
              AFTER UPDATE ON oidc_bindings
              BEGIN DELETE FROM portal_sms_grant WHERE username=OLD.username; END;
              CREATE TRIGGER IF NOT EXISTS portal_sms_binding_delete
              AFTER DELETE ON oidc_bindings
              BEGIN DELETE FROM portal_sms_grant WHERE username=OLD.username; END;
            """)
            if messaging:
                c.execute("""CREATE TRIGGER IF NOT EXISTS portal_sms_attempt_deleted AFTER DELETE ON message_attempts
                             BEGIN DELETE FROM portal_sms_attempts WHERE request_id=OLD.request_id; END""")
            if not enabled:c.execute("DELETE FROM portal_sms_grant")
            else:c.execute("DELETE FROM portal_sms_grant WHERE policy<>?",(self.policy,))
            c.execute("""DELETE FROM portal_sms_attempts WHERE grant_id NOT IN
                         (SELECT grant_id FROM portal_sms_grant)""")

    def _session(self,c,actor,authorization,role):
        if actor.role!=role:raise AuthError("Session changed")
        if role=="admin" and actor.recovery:return
        raw=authorization.removeprefix("Bearer ")
        if not re.fullmatch(r"pbxs_[A-Za-z0-9_-]{43}",raw):raise AuthError("Session changed")
        now=int(time.time())
        row=c.execute("""SELECT a.extension FROM accounts a JOIN account_sessions s ON a.username=s.username
                         WHERE s.digest=? AND a.username=? AND a.role=? AND a.enabled=1
                         AND s.issued>? AND s.last_seen>?""",
                      (session_digest(raw),actor.username,role,now-SESSION_MAX,now-SESSION_IDLE)).fetchone()
        if not row or row[0]!=actor.extension:raise AuthError("Session or assignment changed")

    def admin_status(self):
        if not self.enabled:return {"enabled":False,"grant":None}
        with self.store.connect() as c:
            row=c.execute("SELECT grant_id,username,extension,since FROM portal_sms_grant WHERE policy=?",(self.policy,)).fetchone()
            revision,_=self.store.current(c)
        return {"enabled":True,"sender":self.messaging.sender,"mode":self.messaging.mode,"revision":revision,
                "grant":dict(zip(("id","username","extension","since"),row)) if row else None}

    def assign(self,actor,authorization,body):
        if not self.enabled:raise LineUnavailable("Personal messaging is disabled")
        with self.store.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            self._session(c,actor,authorization,"admin")
            revision,config=self.store.current(c)
            if revision!=body.revision:raise MessageConflict("Configuration changed; refresh")
            if c.execute("SELECT 1 FROM portal_sms_grant").fetchone():raise MessageConflict("Revoke the existing line assignment first")
            if c.execute("SELECT 1 FROM message_attempts WHERE mode='live' AND status='submitting'").fetchone():
                raise MessageConflict("An unresolved submission exists; reconcile it before assigning the line")
            if not c.execute("SELECT 1 FROM accounts WHERE username=? AND extension=? AND role='user' AND enabled=1",
                             (body.username,body.extension)).fetchone() or body.extension not in {e.number for e in config.extensions}:
                raise LineUnavailable("Choose an enabled assigned extension account")
            # Use a conservative next-second boundary for inbound timestamps.
            c.execute("INSERT INTO portal_sms_grant VALUES(1,?,?,?,?,?)",
                      (secrets.token_hex(16),body.username,body.extension,self.policy,int(time.time())+1))
            self.store.audit_event(c,"personal-line-assigned",revision,actor.username)
        return self.admin_status()

    def revoke(self,actor,authorization,grant_id):
        if not self.enabled:raise LineUnavailable("Personal messaging is disabled")
        with self.store.connect() as c:
            c.execute("BEGIN IMMEDIATE");self._session(c,actor,authorization,"admin")
            revision,_=self.store.current(c)
            if not c.execute("DELETE FROM portal_sms_grant WHERE grant_id=? AND policy=?",(grant_id,self.policy)).rowcount:
                raise MessageConflict("Line assignment changed; refresh")
            self.store.audit_event(c,"personal-line-revoked",revision,actor.username)
        return self.admin_status()

    def _grant(self,c,actor,authorization,grant_id=None,required=True):
        if not self.enabled:
            if required:raise LineUnavailable("Messaging line unavailable")
            return None
        self._session(c,actor,authorization,"user")
        row=c.execute("SELECT grant_id,since FROM portal_sms_grant WHERE username=? AND extension=? AND policy=?",
                      (actor.username,actor.extension,self.policy)).fetchone()
        _,config=self.store.current(c)
        if not row or actor.extension not in {e.number for e in config.extensions} or (grant_id is not None and row[0]!=grant_id):
            if required:raise LineUnavailable("Messaging line unavailable or assignment changed")
            return None
        return row

    def status(self,actor,authorization):
        with self.store.connect() as c:
            c.execute("BEGIN")
            row=self._grant(c,actor,authorization,required=False)
        if not row:return {"enabled":False}
        return {"enabled":True,"grant_id":row[0],"sender":self.messaging.sender,"mode":self.messaging.mode,
                "recipients":self.messaging.recipients,"media":self.messaging.approved_media,"daily_limit":self.messaging.daily_limit}

    def thread(self,actor,authorization,grant_id,peer):
        if not self.enabled or peer not in self.messaging.recipients:raise LineUnavailable("Conversation unavailable")
        with self.store.connect() as c:
            c.execute("BEGIN")
            grant,since=self._grant(c,actor,authorization,grant_id)
            rows=c.execute("""SELECT m.timestamp,m.mode,m.kind,m.status,h.body
                              FROM message_text_history h JOIN message_attempts m USING(request_id)
                              JOIN portal_sms_attempts p USING(request_id)
                              WHERE p.grant_id=? AND h.sender=? AND m.recipient=? AND m.timestamp>=?
                              ORDER BY m.timestamp DESC,m.rowid DESC LIMIT 101""",
                           (grant,self.messaging.sender,peer,int(time.time())-HISTORY_AGE)).fetchall()
            inbound=inbox_listing(self.inbox_path,self.messaging.sender,peer,since=since)
        messages=[{"at":datetime.fromtimestamp(ts,timezone.utc).isoformat(timespec="microseconds"),
                   "direction":"outbound","mode":mode,"status":status,"body":body,"media_count":int(kind=="MMS")}
                  for ts,mode,kind,status,body in rows[:100]]
        messages.extend({"at":m["received"],"direction":"inbound","mode":"inbound","status":"received",
                         "body":m["body"],"media_count":m["media_count"]} for m in inbound["messages"])
        messages.sort(key=lambda r:(r["at"],r["direction"]))
        return {"messages":messages,"inbound_ready":inbound["ready"],
                "truncated":len(rows)>100 or inbound["next_before"] is not None}

    def send(self,actor,authorization,body):
        if not self.enabled:raise LineUnavailable("Messaging line unavailable")
        def reserve(c,now):
            grant,_=self._grant(c,actor,authorization,body.grant_id)
            count=c.execute("""SELECT COUNT(*) FROM portal_sms_attempts p JOIN message_attempts m USING(request_id)
                              WHERE p.grant_id=? AND m.timestamp>?""",(grant,now-60)).fetchone()[0]
            if count>=10:raise MessageLimited("Messaging attempt limit reached")
            return grant
        return self.messaging.send(body,actor.username,portal_reservation=reserve)
