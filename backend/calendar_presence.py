"""One narrow write-only calendar availability capability per consenting user.

Calendar providers and their OAuth credentials remain outside PBX. Only a
current busy/free signal and a short validity period may cross the boundary.
"""
import re, secrets, time
from typing import Literal
from pydantic import Field
from accounts import AuthError, SESSION_IDLE, SESSION_MAX, session_digest
from config import StrictModel

TOKEN=re.compile(r"pbxcal_[A-Za-z0-9_-]{43}")
SESSION=re.compile(r"pbxs_[A-Za-z0-9_-]{43}")
LIFETIME=7*86400
MIN_GAP=15


class CalendarConsent(StrictModel):
    confirmed:bool=Field(strict=True)


class CalendarSignal(StrictModel):
    status:Literal["busy","free","clear"]
    ttl_seconds:int=Field(default=300,strict=True,ge=60,le=900)


class CalendarDenied(Exception):pass
class CalendarLimited(Exception):pass


class CalendarPresence:
    def __init__(self,store,enabled,mfa_policy="optional",now=time.time):
        self.store,self.enabled,self.mfa_policy,self.now=store,enabled,mfa_policy,now
        with store.connect() as c:
            c.executescript("""
                CREATE TABLE IF NOT EXISTS calendar_signal_grants (
                    username TEXT PRIMARY KEY, extension TEXT NOT NULL,
                    revision INTEGER NOT NULL, digest TEXT NOT NULL UNIQUE,
                    expires INTEGER NOT NULL, last_seen INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT '', status_expires INTEGER NOT NULL DEFAULT 0
                );
                CREATE TRIGGER IF NOT EXISTS calendar_signal_revision
                AFTER UPDATE OF revision ON settings WHEN OLD.revision<>NEW.revision
                BEGIN DELETE FROM calendar_signal_grants; END;
                CREATE TRIGGER IF NOT EXISTS calendar_signal_account
                AFTER UPDATE OF extension,role,enabled,salt,mfa_secret ON accounts
                WHEN OLD.extension<>NEW.extension OR OLD.role<>NEW.role OR OLD.enabled<>NEW.enabled
                    OR OLD.salt<>NEW.salt OR OLD.mfa_secret<>NEW.mfa_secret
                BEGIN DELETE FROM calendar_signal_grants WHERE username=OLD.username; END;
                CREATE TRIGGER IF NOT EXISTS calendar_signal_account_removed
                AFTER DELETE ON accounts
                BEGIN DELETE FROM calendar_signal_grants WHERE username=OLD.username; END;
                CREATE TRIGGER IF NOT EXISTS calendar_signal_binding_insert
                AFTER INSERT ON oidc_bindings
                BEGIN DELETE FROM calendar_signal_grants WHERE username=NEW.username; END;
                CREATE TRIGGER IF NOT EXISTS calendar_signal_binding_update
                AFTER UPDATE ON oidc_bindings
                BEGIN DELETE FROM calendar_signal_grants WHERE username=OLD.username OR username=NEW.username; END;
                CREATE TRIGGER IF NOT EXISTS calendar_signal_binding_delete
                AFTER DELETE ON oidc_bindings
                BEGIN DELETE FROM calendar_signal_grants WHERE username=OLD.username; END;
            """)
        self.cleanup()

    def cleanup(self):
        with self.store.connect() as c:
            c.execute("PRAGMA secure_delete=ON")
            c.execute("BEGIN IMMEDIATE")
            if not self.enabled:c.execute("DELETE FROM calendar_signal_grants")
            else:self._prune(c,int(self.now()))

    def _prune(self,c,now):
        c.execute("DELETE FROM calendar_signal_grants WHERE expires<=?",(now,))
        c.execute("UPDATE calendar_signal_grants SET status='',status_expires=0 WHERE status<>'' AND status_expires<=?",(now,))

    def _actor(self,c,actor,authorization,now):
        raw=authorization[7:] if authorization.startswith("Bearer ") else ""
        if not SESSION.fullmatch(raw):raise AuthError("Invalid or expired session")
        row=c.execute("""SELECT a.mfa_secret FROM accounts a JOIN account_sessions s ON a.username=s.username
                WHERE s.digest=? AND a.username=? AND a.role='user' AND a.enabled=1
                  AND a.extension=? AND s.issued>? AND s.last_seen>?""",
                (session_digest(raw),actor.username,actor.extension,now-SESSION_MAX,now-SESSION_IDLE)).fetchone()
        if not row or (self.mfa_policy=="all" and not row[0]):raise AuthError("Account assignment or session changed")
        rev,cfg=self.store.current(c)
        phone=next((e for e in cfg.extensions if e.number==actor.extension),None)
        if not phone:raise AuthError("Account assignment changed")
        return rev,phone.share_presence

    def _own_status(self,c,actor,rev,eligible,now):
        row=c.execute("""SELECT expires,status,status_expires,last_seen FROM calendar_signal_grants WHERE
                        username=? AND extension=? AND revision=? AND expires>? AND expires<=?""",
                        (actor.username,actor.extension,rev,now,now+LIFETIME)).fetchone() if eligible else None
        return {"enabled":self.enabled,"eligible":eligible,"revision":rev,"connected":bool(row),
                "token_expires":row[0] if row else None,
                "status":row[1] if row and row[1] in ("busy","free") and row[3]<=now<row[2]<=row[3]+900 else None}

    def status(self,actor,authorization):
        with self.store.connect() as c:
            c.execute("BEGIN");now=int(self.now())
            rev,eligible=self._actor(c,actor,authorization,now)
            return self._own_status(c,actor,rev,eligible and self.enabled,now)

    def issue(self,actor,authorization,confirmed):
        if not self.enabled or not confirmed:raise CalendarDenied("Explicit calendar sharing consent required")
        with self.store.connect() as c:
            c.execute("PRAGMA secure_delete=ON");c.execute("BEGIN IMMEDIATE");now=int(self.now())
            rev,eligible=self._actor(c,actor,authorization,now)
            if not eligible:raise CalendarDenied("Enable saved directory presence sharing first")
            self._prune(c,now)
            raw="pbxcal_"+secrets.token_urlsafe(32)
            # Rotation invalidates the previous credential and previous signal.
            c.execute("DELETE FROM calendar_signal_grants WHERE username=?",(actor.username,))
            c.execute("""INSERT INTO calendar_signal_grants(username,extension,revision,digest,expires)
                         VALUES(?,?,?,?,?)""",(actor.username,actor.extension,rev,session_digest(raw),now+LIFETIME))
            self.store.audit_event(c,"calendar-presence-issue",rev,actor.username)
            return {**self._own_status(c,actor,rev,eligible,now),"token":raw}

    def revoke(self,actor,authorization):
        with self.store.connect() as c:
            c.execute("PRAGMA secure_delete=ON");c.execute("BEGIN IMMEDIATE");now=int(self.now())
            rev,eligible=self._actor(c,actor,authorization,now)
            c.execute("DELETE FROM calendar_signal_grants WHERE username=?",(actor.username,))
            self.store.audit_event(c,"calendar-presence-revoke",rev,actor.username)
            return self._own_status(c,actor,rev,eligible and self.enabled,now)

    def publish(self,authorization,body):
        raw=authorization[7:] if authorization.startswith("Bearer ") else ""
        if not self.enabled or not TOKEN.fullmatch(raw):raise AuthError("Invalid or expired calendar credential")
        with self.store.connect() as c:
            c.execute("PRAGMA secure_delete=ON");c.execute("BEGIN IMMEDIATE");now=int(self.now())
            rev,cfg=self.store.current(c)
            row=c.execute("""SELECT g.username,g.extension,g.expires,g.last_seen,a.mfa_secret
                FROM calendar_signal_grants g JOIN accounts a ON g.username=a.username AND g.extension=a.extension
                WHERE g.digest=? AND g.revision=? AND g.expires>? AND g.expires<=? AND a.enabled=1 AND a.role='user'""",
                (session_digest(raw),rev,now,now+LIFETIME)).fetchone()
            opted={e.number for e in cfg.extensions if e.share_presence}
            if not row or row[1] not in opted or (self.mfa_policy=="all" and not row[4]):
                raise AuthError("Invalid or expired calendar credential")
            if now-row[3]<MIN_GAP:raise CalendarLimited("Wait before publishing another calendar status")
            self._prune(c,now)
            value="" if body.status=="clear" else body.status
            expires=min(now+body.ttl_seconds,row[2]) if value else 0
            c.execute("UPDATE calendar_signal_grants SET status=?,status_expires=?,last_seen=? WHERE username=?",
                      (value,expires,now,row[0]))
        return {"accepted":True}

    def directory(self,actor,authorization,rev,now=None):
        if not self.enabled:return {}
        now=int(self.now()) if now is None else now
        with self.store.connect() as c:
            c.execute("BEGIN")
            actual,_=self._actor(c,actor,authorization,now)
            _,cfg=self.store.current(c)
            if actual!=rev:raise CalendarDenied("Configuration changed; refresh")
            opted={e.number for e in cfg.extensions if e.share_presence}
            rows=c.execute("""SELECT g.extension,g.status,a.mfa_secret FROM calendar_signal_grants g
                JOIN accounts a ON a.username=g.username AND a.extension=g.extension
                WHERE g.revision=? AND g.expires>? AND g.expires<=? AND g.status_expires>?
                  AND g.last_seen<=? AND g.status_expires<=g.last_seen+900 AND a.enabled=1 AND a.role='user'""",
                (rev,now,now+LIFETIME,now,now)).fetchall()
            return {n:status for n,status,mfa in rows if n in opted and status in ("busy","free")
                    and (self.mfa_policy!="all" or mfa)}
