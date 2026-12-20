"""Explicit, bounded Voxtelesys outbound messaging lab; no automatic sending or retries."""
from __future__ import annotations
import http.client
import json
import re
import ssl
import time
from pathlib import Path
from urllib.parse import urlsplit
from datetime import datetime, timezone
from typing import Literal
from pydantic import Field, field_validator
from config import StrictModel

HOST="smsapi.voxtelesys.net"
E164=re.compile(r"\+1[2-9][0-9]{2}[2-9][0-9]{6}")
IDENT=re.compile(r"[A-Za-z0-9_-]{8,120}")
KEY=re.compile(r"[A-Za-z0-9._~+/=-]{16,2048}")
HISTORY_AGE=30*86400
HISTORY_ROWS=1000
STATES={"queued","sending","sent","delivering","delivered","failed","unknown","expired","received","undelivered"}
class MessageLimited(Exception):pass
class MessageConflict(Exception):pass

class SendMessage(StrictModel):
    request_id: str
    to: str
    body: str = Field(min_length=1,max_length=480)
    media: str = Field(default="",max_length=500)
    confirmed: Literal[True]

    @field_validator("request_id")
    @classmethod
    def request_identifier(cls,v):
        if not re.fullmatch(r"[a-f0-9]{32}",v):raise ValueError("invalid request ID")
        return v

    @field_validator("to")
    @classmethod
    def number(cls,v):
        if not E164.fullmatch(v):raise ValueError("North American E.164 number required")
        return v

    @field_validator("body")
    @classmethod
    def message_text(cls,v):
        if not v.strip() or any((ord(c)<32 and c not in "\n\t") or 0xD800<=ord(c)<=0xDFFF for c in v):raise ValueError("invalid message body")
        return v

def media_url(url):
    u=urlsplit(url)
    if u.scheme!="https" or not u.hostname or u.username or u.password or u.fragment or len(url)>500:
        raise ValueError("approved media must be an HTTPS URL without credentials or fragment")
    return url

def provider_request(key,method,path,payload=None):
    """Fixed destination, validated TLS, bounded response, no redirects or retries."""
    conn=http.client.HTTPSConnection(HOST,timeout=12,context=ssl.create_default_context())
    try:
        conn.request(method,path,body=json.dumps(payload).encode() if payload is not None else None,
                     headers={"Authorization":"Bearer "+key,"Content-Type":"application/json","Accept":"application/json"})
        res=conn.getresponse()
        data=res.read(65537)
        if res.status!=200 or len(data)>65536:
            raise ValueError("Provider response unavailable")
        body=json.loads(data)
        if not isinstance(body,dict):raise ValueError("Invalid provider response")
        return body
    finally:conn.close()

class Messaging:
    def __init__(self,store,mode,sender,recipients,approved_media=(),key_file=None,daily_limit=5,transport=provider_request,history=False):
        if mode not in ("preview","live") or not E164.fullmatch(sender) or not 1<=len(recipients)<=10 or any(not E164.fullmatch(n) or n==sender for n in recipients):
            raise ValueError("Configure a sender and 1–10 distinct authorized test recipients")
        if not 1<=daily_limit<=10:raise ValueError("Messaging daily limit must be 1–10")
        if len(approved_media)>5:raise ValueError("At most five approved media URLs")
        self.store,self.mode,self.sender,self.recipients=store,mode,sender,sorted(set(recipients))
        self.approved_media=[media_url(u) for u in approved_media if u]
        self.key_file,self.daily_limit,self.transport=key_file,daily_limit,transport
        self.history=history
        if mode=="live":self.key()
        with store.connect() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS message_attempts(
                request_id TEXT PRIMARY KEY, timestamp INTEGER NOT NULL, actor TEXT NOT NULL,
                recipient TEXT NOT NULL, mode TEXT NOT NULL, kind TEXT NOT NULL,
                provider_id TEXT NOT NULL DEFAULT '', status TEXT NOT NULL)""")
            if history:
                c.execute("""CREATE TABLE IF NOT EXISTS message_text_history(
                    request_id TEXT PRIMARY KEY, sender TEXT NOT NULL, body TEXT NOT NULL)""")
        if history:self.prune_history()

    def _prune_history(self,c,now):
        c.execute("""DELETE FROM message_text_history WHERE request_id NOT IN
            (SELECT request_id FROM message_attempts WHERE timestamp >= ?)""",(now-HISTORY_AGE,))
        c.execute("""DELETE FROM message_text_history WHERE request_id IN (
            SELECT h.request_id FROM message_text_history h JOIN message_attempts m USING(request_id)
            ORDER BY m.timestamp DESC,m.rowid DESC LIMIT -1 OFFSET ?)""",(HISTORY_ROWS,))

    def prune_history(self):
        if not self.history:return
        with self.store.connect() as c:
            c.execute("PRAGMA secure_delete=ON")
            self._prune_history(c,int(time.time()))

    def conversation(self,peer):
        if not self.history:raise ValueError("Conversation retention is disabled")
        if peer not in self.recipients:raise ValueError("Peer is not approved")
        self.prune_history()
        with self.store.connect() as c:
            rows=c.execute("""SELECT m.timestamp,m.mode,m.kind,m.status,h.body
              FROM message_text_history h JOIN message_attempts m USING(request_id)
              WHERE h.sender=? AND m.recipient=? AND m.timestamp>=?
              ORDER BY m.timestamp DESC,m.rowid DESC LIMIT 101""",
              (self.sender,peer,int(time.time())-HISTORY_AGE)).fetchall()
        return ([{"at":datetime.fromtimestamp(ts,timezone.utc).isoformat(timespec="microseconds"),"direction":"outbound",
                  "mode":mode,"status":status,"body":body,"media_count":int(kind=="MMS")}
                 for ts,mode,kind,status,body in rows[:100]],len(rows)>100)

    def key(self):
        if not self.key_file:raise ValueError("Provider credential file required")
        with Path(self.key_file).open("r",encoding="utf-8") as f:key=f.read(2049).strip()
        if not KEY.fullmatch(key):raise ValueError("Invalid provider credential file")
        return key

    def listing(self):
        with self.store.connect() as c:
            rows=c.execute("""SELECT request_id,timestamp,actor,recipient,mode,kind,provider_id,status
            FROM message_attempts ORDER BY timestamp DESC,rowid DESC LIMIT 100""").fetchall()
        fields=("request_id","timestamp","actor","recipient","mode","kind","provider_id","status")
        return [dict(zip(fields,r)) for r in rows]

    def settings(self):
        return {"enabled":True,"mode":self.mode,"sender":self.sender,"recipients":self.recipients,
                "media":self.approved_media,"daily_limit":self.daily_limit,"history":self.history,"messages":self.listing()}

    def send(self,request,actor,portal_reservation=None):
        now=int(time.time())
        with self.store.connect() as c:
            if self.history:c.execute("PRAGMA secure_delete=ON")
            c.execute("BEGIN IMMEDIATE")
            # A dedicated assigned line cannot be used for administrator-originated
            # messages, which could otherwise expose their replies to its owner.
            if portal_reservation is None and c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='portal_sms_grant'").fetchone() and c.execute("SELECT 1 FROM portal_sms_grant").fetchone():
                raise MessageConflict("The messaging line is assigned to an extension")
            grant=portal_reservation(c,now) if portal_reservation is not None else None
            if request.to not in self.recipients or (request.media and request.media not in self.approved_media):
                raise ValueError("Recipient or media is not approved")
            if c.execute("SELECT 1 FROM message_attempts WHERE request_id=?",(request.request_id,)).fetchone():
                raise MessageConflict("This request was already recorded; no retry was sent")
            if self.mode=="live":
                count,latest=c.execute("SELECT COUNT(*),MAX(timestamp) FROM message_attempts WHERE mode='live' AND timestamp>?",(now-86400,)).fetchone()
                if count>=self.daily_limit or (latest is not None and now-latest<60):raise MessageLimited("Messaging attempt limit reached")
            if grant is not None:c.execute("INSERT INTO portal_sms_attempts VALUES(?,?)",(request.request_id,grant))
            # A pending attempt is persisted before network I/O. Ambiguous results are never retried.
            c.execute("INSERT INTO message_attempts VALUES(?,?,?,?,?,?,?,?)",(request.request_id,now,actor,request.to,self.mode,"MMS" if request.media else "SMS","","submitting" if self.mode=="live" else "preview"))
            c.execute("DELETE FROM message_attempts WHERE timestamp<?",(now-90*86400,))
            c.execute("DELETE FROM message_attempts WHERE mode='preview' AND request_id NOT IN (SELECT request_id FROM message_attempts WHERE mode='preview' ORDER BY timestamp DESC,rowid DESC LIMIT 100)")
            if self.history:
                c.execute("INSERT INTO message_text_history VALUES(?,?,?)",(request.request_id,self.sender,request.body))
                self._prune_history(c,now)
        status="preview";provider_id=""
        if self.mode=="live":
            payload={"to":request.to,"from":self.sender,"body":request.body,"tag":request.request_id}
            if request.media:payload["media"]=[request.media]
            try:
                result=self.transport(self.key(),"POST","/api/v2/sms",payload)
                identifier=result.get("id","")
                returned=result.get("status","")
                if not isinstance(identifier,str) or not IDENT.fullmatch(identifier):raise ValueError("Invalid provider message ID")
                provider_id=identifier
                status=returned if isinstance(returned,str) and returned in STATES else "accepted"
            except (OSError,ValueError,http.client.HTTPException):
                status="unknown"
            with self.store.connect() as c:
                c.execute("UPDATE message_attempts SET provider_id=?,status=? WHERE request_id=?",(provider_id,status,request.request_id))
        with self.store.connect() as c:
            revision,_=self.store.current(c)
            self.store.audit_event(c,"message-"+self.mode,revision,actor)
        return {"request_id":request.request_id,"mode":self.mode,"status":status,"provider_id":provider_id}

    def refresh(self,request_id):
        if self.mode!="live":raise ValueError("Live messaging is disabled")
        with self.store.connect() as c:
            row=c.execute("SELECT provider_id,recipient FROM message_attempts WHERE request_id=? AND mode='live'",(request_id,)).fetchone()
        if not row or not IDENT.fullmatch(row[0]) or row[1] not in self.recipients:
            raise ValueError("No approved provider message ID")
        result=self.transport(self.key(),"GET","/api/v2/sms/"+row[0])
        if result.get("id")!=row[0] or str(result.get("to","")).lstrip("+")!=row[1].lstrip("+") or str(result.get("from","")).lstrip("+")!=self.sender.lstrip("+"):
            raise ValueError("Provider record did not match the original message")
        status=result.get("status")
        if not isinstance(status,str) or status not in STATES:raise ValueError("Unrecognized provider status")
        with self.store.connect() as c:c.execute("UPDATE message_attempts SET status=? WHERE request_id=?",(status,request_id))
        return {"request_id":request_id,"status":status}
