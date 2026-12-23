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
from delivery_receipts import callback_url as validate_delivery_callback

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
    sender: str = ""  # omitted by legacy single-line API clients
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

    @field_validator("sender")
    @classmethod
    def optional_sender(cls,v):
        if v and not E164.fullmatch(v):raise ValueError("North American E.164 sender required")
        return v

    @field_validator("body")
    @classmethod
    def message_text(cls,v):
        if not v.strip() or any((ord(c)<32 and c not in "\n\t") or 0xD800<=ord(c)<=0xDFFF for c in v):raise ValueError("invalid message body")
        return v

def number_map(raw, *, max_lines=5, max_peers=10):
    """Bounded exact pair configuration; no duplicate keys or implicit cross-product."""
    def unique(items):
        result={}
        for key,value in items:
            if key in result:raise ValueError("Duplicate line in messaging policy")
            result[key]=value
        return result
    try:
        if not isinstance(raw,str) or len(raw)>8192:raise ValueError()
        obj=json.loads(raw,object_pairs_hook=unique)
    except (ValueError,RecursionError):
        raise ValueError("Invalid messaging line policy JSON") from None
    if not isinstance(obj,dict) or len(obj)>max_lines:raise ValueError("Invalid number of messaging lines")
    pairs={}
    for line,peers in obj.items():
        if not E164.fullmatch(line) or not isinstance(peers,list) or not 1<=len(peers)<=max_peers:
            raise ValueError("Invalid line or approved correspondent count")
        if any(not isinstance(peer,str) or not E164.fullmatch(peer) or peer==line for peer in peers):
            raise ValueError("Invalid approved correspondent")
        if len(set(peers))!=len(peers):raise ValueError("Duplicate approved correspondent")
        pairs[line]=sorted(peers)
    return pairs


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
    def __init__(self,store,mode,sender,recipients,approved_media=(),key_file=None,daily_limit=5,transport=provider_request,history=False,additional_lines="{}",delivery_callback=""):
        if mode not in ("preview","live") or not E164.fullmatch(sender) or not 1<=len(recipients)<=10 or any(not E164.fullmatch(n) or n==sender for n in recipients):
            raise ValueError("Configure a sender and 1–10 distinct authorized test recipients")
        if not 1<=daily_limit<=10:raise ValueError("Messaging daily limit must be 1–10")
        if len(approved_media)>5:raise ValueError("At most five approved media URLs")
        self.store,self.mode,self.sender,self.recipients=store,mode,sender,sorted(set(recipients))
        extra=number_map(additional_lines,max_lines=4)
        if sender in extra:raise ValueError("The primary sender cannot be repeated")
        self.lines={sender:self.recipients,**extra}
        if any(peer in self.lines for peers in self.lines.values() for peer in peers):
            raise ValueError("A configured sender cannot also be an approved correspondent")
        self.approved_media=[media_url(u) for u in approved_media if u]
        self.key_file,self.daily_limit,self.transport=key_file,daily_limit,transport
        self.history=history
        if delivery_callback and mode!="live":raise ValueError("Delivery callbacks require explicitly enabled live messaging")
        self.delivery_callback=validate_delivery_callback(delivery_callback) if delivery_callback else ""
        if mode=="live":
            if not store.allow_live_messaging:raise ValueError("Live messaging is unavailable in the synthetic lab")
            self.key()
        store.initialize_feature("messaging","""CREATE TABLE IF NOT EXISTS message_attempts(
                request_id TEXT PRIMARY KEY, timestamp INTEGER NOT NULL, actor TEXT NOT NULL,
                recipient TEXT NOT NULL, mode TEXT NOT NULL, kind TEXT NOT NULL,
                provider_id TEXT NOT NULL DEFAULT '', status TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS message_origins(
                  request_id TEXT PRIMARY KEY,sender TEXT NOT NULL);
                CREATE TRIGGER IF NOT EXISTS message_origin_deleted
                  AFTER DELETE ON message_attempts BEGIN
                  DELETE FROM message_origins WHERE request_id=OLD.request_id; END;
                """+("""CREATE TABLE IF NOT EXISTS message_text_history(
                    request_id TEXT PRIMARY KEY,sender TEXT NOT NULL,body TEXT NOT NULL);""" if history else ""))
        # Backfill only explicit, previously recorded origins; never guess.
        with store.connect() as c:
            store.begin_write(c)
            if store.has_table(c,"message_text_history"):
                rows=c.execute("""SELECT h.request_id,h.sender FROM message_text_history h
                    JOIN message_attempts m USING(request_id)
                    LEFT JOIN message_origins o USING(request_id) WHERE o.request_id IS NULL""").fetchall()
                c.executemany("INSERT INTO message_origins VALUES(?,?) ON CONFLICT(request_id) DO NOTHING",
                              [(rid,origin) for rid,origin in rows if E164.fullmatch(origin)])
        if history:self.prune_history()

    def _prune_history(self,c,now):
        c.execute("""DELETE FROM message_text_history WHERE request_id NOT IN
            (SELECT request_id FROM message_attempts WHERE timestamp >= ?)""",(now-HISTORY_AGE,))
        c.execute(f"""DELETE FROM message_text_history WHERE request_id IN (
            SELECT h.request_id FROM message_text_history h JOIN message_attempts m USING(request_id)
            ORDER BY m.timestamp DESC,m.{self.store.message_order} DESC {self.store.chat_unbounded_limit} OFFSET ?)""",(HISTORY_ROWS,))

    def prune_history(self):
        if not self.history:return
        with self.store.connect() as c:
            self.store.enable_secure_delete(c)
            self.store.begin_write(c)
            self._prune_history(c,int(time.time()))

    def conversation(self,peer,sender=""):
        if not self.history:raise ValueError("Conversation retention is disabled")
        sender=sender or self.sender
        if peer not in self.lines.get(sender,[]):raise ValueError("Line or peer is not approved")
        self.prune_history()
        with self.store.connect() as c:
            rows=c.execute(f"""SELECT m.timestamp,m.mode,m.kind,m.status,h.body
              FROM message_text_history h JOIN message_attempts m USING(request_id)
              WHERE h.sender=? AND m.recipient=? AND m.timestamp>=?
              ORDER BY m.timestamp DESC,m.{self.store.message_order} DESC LIMIT 101""",
              (sender,peer,int(time.time())-HISTORY_AGE)).fetchall()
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
            rows=c.execute(f"""SELECT m.request_id,m.timestamp,m.actor,m.recipient,m.mode,m.kind,m.provider_id,m.status,COALESCE(o.sender,'')
            FROM message_attempts m LEFT JOIN message_origins o USING(request_id)
            ORDER BY m.timestamp DESC,m.{self.store.message_order} DESC LIMIT 100""").fetchall()
        fields=("request_id","timestamp","actor","recipient","mode","kind","provider_id","status","sender")
        return [dict(zip(fields,r)) for r in rows]

    def granted_lines(self,c):
        names={name for name in ("portal_sms_grant","portal_sms_secondary_grants") if self.store.has_table(c,name)}
        result=set()
        if "portal_sms_grant" in names and c.execute("SELECT 1 FROM portal_sms_grant").fetchone():
            result.add(self.sender)
        if "portal_sms_secondary_grants" in names:
            result.update(row[0] for row in c.execute("SELECT sender FROM portal_sms_secondary_grants"))
        return result

    def settings(self):
        with self.store.connect() as c:assigned=self.granted_lines(c)
        return {"enabled":True,"mode":self.mode,"sender":self.sender,"recipients":self.recipients,
                "lines":[{"sender":line,"recipients":peers,"admin_send":line not in assigned}
                         for line,peers in self.lines.items()],
                "media":self.approved_media,"daily_limit":self.daily_limit,"history":self.history,"messages":self.listing()}

    def send(self,request,actor,portal_reservation=None):
        sender=request.sender or self.sender
        now=int(time.time())
        with self.store.connect() as c:
            if self.history:self.store.enable_secure_delete(c)
            self.store.begin_write(c)
            # A dedicated assigned line cannot be used for administrator-originated
            # messages, which could otherwise expose their replies to its owner.
            grant=None
            if portal_reservation is not None:
                grant,assigned_sender=portal_reservation(c,now)
                if request.sender and request.sender!=assigned_sender:
                    raise ValueError("The selected sender does not match the dedicated line")
                sender=assigned_sender
            elif sender in self.granted_lines(c):
                raise MessageConflict("The messaging line is assigned to an extension")
            if request.to not in self.lines.get(sender,[]) or (request.media and request.media not in self.approved_media):
                raise ValueError("Sender, recipient or media is not approved")
            if c.execute("SELECT 1 FROM message_attempts WHERE request_id=?",(request.request_id,)).fetchone():
                raise MessageConflict("This request was already recorded; no retry was sent")
            if self.mode=="live":
                count,latest=c.execute("SELECT COUNT(*),MAX(timestamp) FROM message_attempts WHERE mode='live' AND timestamp>?",(now-86400,)).fetchone()
                if count>=self.daily_limit or (latest is not None and now-latest<60):raise MessageLimited("Messaging attempt limit reached")
            if grant is not None:c.execute("INSERT INTO portal_sms_attempts VALUES(?,?)",(request.request_id,grant))
            # A pending attempt is persisted before network I/O. Ambiguous results are never retried.
            c.execute("INSERT INTO message_attempts(request_id,timestamp,actor,recipient,mode,kind,provider_id,status) VALUES(?,?,?,?,?,?,?,?)",(request.request_id,now,actor,request.to,self.mode,"MMS" if request.media else "SMS","","submitting" if self.mode=="live" else "preview"))
            c.execute("INSERT INTO message_origins VALUES(?,?)",(request.request_id,sender))
            c.execute("DELETE FROM message_attempts WHERE timestamp<?",(now-90*86400,))
            c.execute(f"DELETE FROM message_attempts WHERE mode='preview' AND request_id NOT IN (SELECT request_id FROM message_attempts WHERE mode='preview' ORDER BY timestamp DESC,{self.store.message_order} DESC LIMIT 100)")
            if self.history:
                c.execute("INSERT INTO message_text_history VALUES(?,?,?)",(request.request_id,sender,request.body))
                self._prune_history(c,now)
        status="preview";provider_id=""
        if self.mode=="live":
            payload={"to":request.to,"from":sender,"body":request.body,"tag":request.request_id}
            if request.media:payload["media"]=[request.media]
            if self.delivery_callback:
                payload["status_callback"]={"url":self.delivery_callback,"method":"POST"}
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
                self.store.begin_write(c)
                c.execute("UPDATE message_attempts SET provider_id=?,status=? WHERE request_id=?",(provider_id,status,request.request_id))
        with self.store.connect() as c:
            self.store.begin_write(c)
            revision,_=self.store.current(c)
            self.store.audit_event(c,"message-"+self.mode,revision,actor)
        return {"request_id":request.request_id,"mode":self.mode,"status":status,"provider_id":provider_id}

    def refresh(self,request_id):
        if self.mode!="live":raise ValueError("Live messaging is disabled")
        with self.store.connect() as c:
            row=c.execute("""SELECT m.provider_id,m.recipient,o.sender FROM message_attempts m
                JOIN message_origins o USING(request_id) WHERE m.request_id=? AND m.mode='live'""",(request_id,)).fetchone()
        if not row or not IDENT.fullmatch(row[0]) or row[1] not in self.lines.get(row[2],[]):
            raise ValueError("No approved provider message ID")
        result=self.transport(self.key(),"GET","/api/v2/sms/"+row[0])
        if result.get("id")!=row[0] or str(result.get("to","")).lstrip("+")!=row[1].lstrip("+") or str(result.get("from","")).lstrip("+")!=row[2].lstrip("+"):
            raise ValueError("Provider record did not match the original message")
        status=result.get("status")
        if not isinstance(status,str) or status not in STATES:raise ValueError("Unrecognized provider status")
        with self.store.connect() as c:
            self.store.begin_write(c)
            c.execute("UPDATE message_attempts SET status=? WHERE request_id=?",(status,request_id))
        return {"request_id":request_id,"status":status}
