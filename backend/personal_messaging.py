"""Dedicated SMS/MMS lines for explicitly assigned HTTPS extension users.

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
from messaging import SendMessage, MessageConflict, MessageLimited, HISTORY_AGE, E164
from inbox import inbox_listing
from delivery_receipts import observations as delivery_observations

ID=re.compile(r"[a-f0-9]{32}")

def valid_grant(v):
    if not ID.fullmatch(v):raise ValueError("Invalid grant")
    return v

class LineUnavailable(Exception):pass

class LineAssign(StrictModel):
    username:str
    extension:str
    sender:str=""
    revision:int=Field(ge=0)
    confirmed:Literal[True]
    _username=field_validator("username")(normalize_username)
    _extension=field_validator("extension")(extension_number)

    @field_validator("sender")
    @classmethod
    def approved_format(cls,v):
        if v and not E164.fullmatch(v):raise ValueError("Invalid sending number")
        return v

class LineRevoke(StrictModel):
    grant_id:str
    _grant=field_validator("grant_id")(valid_grant)

class LineSend(SendMessage):
    grant_id:str
    _grant=field_validator("grant_id")(valid_grant)

class PersonalMessaging:
    def __init__(self,store,messaging,inbox_path,enabled,delivery_receipts_path=None):
        self.store,self.messaging,self.inbox_path,self.enabled=store,messaging,inbox_path,enabled
        self.delivery_receipts_path=delivery_receipts_path
        if enabled and (not messaging or not messaging.history or not inbox_path):
            raise RuntimeError("Personal messaging requires messaging history and isolated inbound receiver")
        self.policies={line:hashlib.sha256(json.dumps([messaging.mode,line,peers,
            messaging.approved_media,messaging.daily_limit],separators=(",",":")).encode()).hexdigest()
            for line,peers in messaging.lines.items()} if messaging else {}
        self.policy=self.policies.get(messaging.sender,"") if messaging else ""
        store.initialize_feature("personal_messaging","""
              CREATE TABLE IF NOT EXISTS portal_sms_grant(
                singleton INTEGER PRIMARY KEY CHECK(singleton=1), grant_id TEXT NOT NULL UNIQUE,
                username TEXT NOT NULL, extension TEXT NOT NULL, policy TEXT NOT NULL, since INTEGER NOT NULL);
              CREATE TABLE IF NOT EXISTS portal_sms_attempts(
                request_id TEXT PRIMARY KEY, grant_id TEXT NOT NULL);
              -- Preserve the legacy singleton primary grant table so old
              -- versions cannot inadvertently originate on an assigned primary.
              CREATE TABLE IF NOT EXISTS portal_sms_secondary_grants(
                sender TEXT PRIMARY KEY, grant_id TEXT NOT NULL UNIQUE,
                username TEXT NOT NULL UNIQUE, extension TEXT NOT NULL UNIQUE,
                policy TEXT NOT NULL, since INTEGER NOT NULL);
              CREATE TRIGGER IF NOT EXISTS portal_sms_secondary_deleted
              AFTER DELETE ON portal_sms_secondary_grants
              BEGIN DELETE FROM portal_sms_attempts WHERE grant_id=OLD.grant_id; END;
              CREATE TRIGGER IF NOT EXISTS portal_sms_secondary_account_changed
              AFTER UPDATE OF extension,role,enabled,salt,mfa_secret ON accounts
              WHEN OLD.extension<>NEW.extension OR OLD.role<>NEW.role OR OLD.enabled<>NEW.enabled OR
                   OLD.salt<>NEW.salt OR (OLD.mfa_secret<>'' AND NEW.mfa_secret='')
              BEGIN DELETE FROM portal_sms_secondary_grants WHERE username=OLD.username; END;
              CREATE TRIGGER IF NOT EXISTS portal_sms_secondary_account_removed
              AFTER DELETE ON accounts
              BEGIN DELETE FROM portal_sms_secondary_grants WHERE username=OLD.username; END;
              CREATE TRIGGER IF NOT EXISTS portal_sms_secondary_binding_insert
              AFTER INSERT ON oidc_bindings
              BEGIN DELETE FROM portal_sms_secondary_grants WHERE username=NEW.username; END;
              CREATE TRIGGER IF NOT EXISTS portal_sms_secondary_binding_update
              AFTER UPDATE ON oidc_bindings
              BEGIN DELETE FROM portal_sms_secondary_grants WHERE username=OLD.username; END;
              CREATE TRIGGER IF NOT EXISTS portal_sms_secondary_binding_delete
              AFTER DELETE ON oidc_bindings
              BEGIN DELETE FROM portal_sms_secondary_grants WHERE username=OLD.username; END;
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
            """+("""CREATE TRIGGER IF NOT EXISTS portal_sms_attempt_deleted AFTER DELETE ON message_attempts
                             BEGIN DELETE FROM portal_sms_attempts WHERE request_id=OLD.request_id; END;""" if messaging else ""))
        with store.connect() as c:
            store.begin_write(c)
            if not enabled:
                c.execute("DELETE FROM portal_sms_grant")
                c.execute("DELETE FROM portal_sms_secondary_grants")
            else:
                c.execute("DELETE FROM portal_sms_grant WHERE policy<>?",(self.policy,))
                for line,policy in c.execute("SELECT sender,policy FROM portal_sms_secondary_grants").fetchall():
                    if line==messaging.sender or self.policies.get(line)!=policy:
                        c.execute("DELETE FROM portal_sms_secondary_grants WHERE sender=?",(line,))
            c.execute("""DELETE FROM portal_sms_attempts WHERE grant_id NOT IN
                         (SELECT grant_id FROM portal_sms_grant UNION SELECT grant_id FROM portal_sms_secondary_grants)""")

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

    def _rows(self,c):
        # Primary remains the legacy singleton; all others have exact line IDs.
        fields=("sender","grant_id","username","extension","policy","since")
        primary=c.execute("SELECT grant_id,username,extension,policy,since FROM portal_sms_grant").fetchone()
        rows=[dict(zip(fields,(self.messaging.sender,*primary)))] if primary else []
        rows.extend(dict(zip(fields,r)) for r in c.execute(
            "SELECT sender,grant_id,username,extension,policy,since FROM portal_sms_secondary_grants").fetchall())
        return rows

    def _public_grant(self,row):
        if not row:return None
        return {"id":row["grant_id"],"username":row["username"],"extension":row["extension"],"since":row["since"]}

    def admin_status(self,sender=""):
        if not self.enabled:return {"enabled":False,"grant":None,"lines":[]}
        sender=sender or self.messaging.sender
        if sender not in self.policies:raise LineUnavailable("Messaging line unavailable")
        with self.store.connect() as c:
            self.store.begin_read(c)
            rows={r["sender"]:r for r in self._rows(c) if self.policies.get(r["sender"])==r["policy"]}
            revision,_=self.store.current(c)
        return {"enabled":True,"sender":sender,"mode":self.messaging.mode,"revision":revision,
                "grant":self._public_grant(rows.get(sender)),
                "lines":[{"sender":line,"grant":self._public_grant(rows.get(line))} for line in self.messaging.lines]}

    def assign(self,actor,authorization,body):
        if not self.enabled:raise LineUnavailable("Personal messaging is disabled")
        sender=body.sender or self.messaging.sender
        if sender not in self.policies:raise LineUnavailable("Messaging line unavailable")
        with self.store.connect() as c:
            self.store.begin_write(c)
            self._session(c,actor,authorization,"admin")
            revision,config=self.store.current(c)
            if revision!=body.revision:raise MessageConflict("Configuration changed; refresh")
            rows=self._rows(c)
            if any(row["sender"]==sender for row in rows):
                raise MessageConflict("Revoke the existing line assignment first")
            if any(row["username"]==body.username or row["extension"]==body.extension for row in rows):
                raise MessageConflict("The user or extension already has a dedicated line")
            if c.execute("SELECT 1 FROM message_attempts WHERE mode='live' AND status='submitting'").fetchone():
                raise MessageConflict("An unresolved submission exists; reconcile it before assigning the line")
            if not c.execute("SELECT 1 FROM accounts WHERE username=? AND extension=? AND role='user' AND enabled=1",
                             (body.username,body.extension)).fetchone() or body.extension not in {e.number for e in config.extensions}:
                raise LineUnavailable("Choose an enabled assigned extension account")
            values=(secrets.token_hex(16),body.username,body.extension,self.policies[sender],int(time.time())+1)
            if sender==self.messaging.sender:
                c.execute("INSERT INTO portal_sms_grant VALUES(1,?,?,?,?,?)",values)
            else:
                c.execute("INSERT INTO portal_sms_secondary_grants VALUES(?,?,?,?,?,?)",(sender,*values))
            self.store.audit_event(c,"personal-line-assigned",revision,actor.username)
        return self.admin_status(sender)

    def revoke(self,actor,authorization,grant_id):
        if not self.enabled:raise LineUnavailable("Personal messaging is disabled")
        with self.store.connect() as c:
            self.store.begin_write(c);self._session(c,actor,authorization,"admin")
            revision,_=self.store.current(c)
            row=next((r for r in self._rows(c) if r["grant_id"]==grant_id and self.policies.get(r["sender"])==r["policy"]),None)
            if not row:raise MessageConflict("Line assignment changed; refresh")
            sender=row["sender"]
            if sender==self.messaging.sender:
                c.execute("DELETE FROM portal_sms_grant WHERE grant_id=?",(grant_id,))
            else:
                c.execute("DELETE FROM portal_sms_secondary_grants WHERE grant_id=?",(grant_id,))
            self.store.audit_event(c,"personal-line-revoked",revision,actor.username)
        return self.admin_status(sender)

    def _grant(self,c,actor,authorization,grant_id=None,required=True):
        if not self.enabled:
            if required:raise LineUnavailable("Messaging line unavailable")
            return None
        self._session(c,actor,authorization,"user")
        rows=[r for r in self._rows(c) if r["username"]==actor.username and r["extension"]==actor.extension
              and self.policies.get(r["sender"])==r["policy"]]
        _,config=self.store.current(c)
        if len(rows)!=1 or actor.extension not in {e.number for e in config.extensions} or (grant_id is not None and rows[0]["grant_id"]!=grant_id):
            if required:raise LineUnavailable("Messaging line unavailable or assignment changed")
            return None
        row=rows[0]
        return row["grant_id"],row["since"],row["sender"]

    def status(self,actor,authorization):
        with self.store.connect() as c:
            self.store.begin_read(c)
            row=self._grant(c,actor,authorization,required=False)
        if not row:return {"enabled":False}
        return {"enabled":True,"grant_id":row[0],"sender":row[2],"mode":self.messaging.mode,
                "recipients":self.messaging.lines[row[2]],"media":self.messaging.approved_media,"daily_limit":self.messaging.daily_limit}

    def thread(self,actor,authorization,grant_id,peer):
        if not self.enabled:raise LineUnavailable("Conversation unavailable")
        with self.store.connect() as c:
            self.store.begin_read(c)
            grant,since,sender=self._grant(c,actor,authorization,grant_id)
            if peer not in self.messaging.lines[sender]:raise LineUnavailable("Conversation unavailable")
            rows=c.execute(f"""SELECT m.timestamp,m.mode,m.kind,m.status,h.body,m.request_id,m.provider_id,COALESCE(o.sender,'')
                              FROM message_text_history h JOIN message_attempts m USING(request_id)
                              JOIN portal_sms_attempts p USING(request_id)
                              LEFT JOIN message_origins o USING(request_id)
                              WHERE p.grant_id=? AND h.sender=? AND m.recipient=? AND m.timestamp>=?
                              ORDER BY m.timestamp DESC,m.{self.store.message_order} DESC LIMIT 101""",
                           (grant,sender,peer,int(time.time())-HISTORY_AGE)).fetchall()
            inbound=inbox_listing(self.inbox_path,sender,peer,since=since)
            source,receipts=delivery_observations(self.delivery_receipts_path,[
                {"timestamp":ts,"mode":mode,"request_id":rid,"provider_id":pid,"sender":origin,"recipient":peer}
                for ts,mode,_,_,_,rid,pid,origin in rows[:100] if origin==sender],{sender:self.messaging.lines[sender]})
        messages=[{"at":datetime.fromtimestamp(ts,timezone.utc).isoformat(timespec="microseconds"),
                   "direction":"outbound","mode":mode,"status":status,"body":body,"media_count":int(kind=="MMS"),
                   **({"delivery_observation":receipts[rid]} if rid in receipts else {})}
                  for ts,mode,kind,status,body,rid,_,_ in rows[:100]]
        messages.extend({"at":m["received"],"direction":"inbound","mode":"inbound","status":"received",
                         "body":m["body"],"media_count":m["media_count"]} for m in inbound["messages"])
        messages.sort(key=lambda r:(r["at"],r["direction"]))
        return {"messages":messages,"inbound_ready":inbound["ready"],
                "truncated":len(rows)>100 or inbound["next_before"] is not None,
                **({"delivery_observations":source} if self.delivery_receipts_path else {})}

    def send(self,actor,authorization,body):
        if not self.enabled:raise LineUnavailable("Messaging line unavailable")
        def reserve(c,now):
            grant,_,sender=self._grant(c,actor,authorization,body.grant_id)
            count=c.execute("""SELECT COUNT(*) FROM portal_sms_attempts p JOIN message_attempts m USING(request_id)
                              WHERE p.grant_id=? AND m.timestamp>?""",(grant,now-60)).fetchone()[0]
            if count>=10:raise MessageLimited("Messaging attempt limit reached")
            return grant,sender
        return self.messaging.send(body,actor.username,portal_reservation=reserve)
