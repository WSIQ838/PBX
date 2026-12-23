"""Isolated, bounded Voxtelesys final-delivery observations; never send messages.

The gateway has no access to the PBX database or provider credential. The
administrator can see only observations matched to existing live attempts.
"""
from __future__ import annotations
import asyncio
from contextlib import asynccontextmanager, closing, suppress
from datetime import datetime, timezone
import hmac
import json
import os
from pathlib import Path
import re
import sqlite3
import time
from typing import Literal
from urllib.parse import quote, urlsplit
from fastapi import FastAPI, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

MAX_BODY=8192
MAX_ROWS=2000
MAX_AGE=7*86400
TOKEN=re.compile(r"[a-f0-9]{64}")
TAG=re.compile(r"[a-f0-9]{32}")
IDENT=re.compile(r"[A-Za-z0-9_-]{8,120}")
NUMBER=re.compile(r"\+1[2-9][0-9]{2}[2-9][0-9]{6}")
TERMINAL=frozenset(("delivered","failed","unknown","expired"))
ROUTE="/webhooks/voxtelesys/dlr"

def callback_url(value):
    """Operator-configured destination only; no request/user-supplied URLs."""
    if not isinstance(value,str) or len(value)>300 or not value or any(ord(c)<33 or ord(c)>126 for c in value):
        raise ValueError("Invalid delivery callback URL")
    u=urlsplit(value)
    if (u.scheme!="https" or u.path!=ROUTE or u.query or u.fragment or u.username is not None
        or u.password is not None or not u.hostname or u.netloc!=u.hostname or "." not in u.hostname
        or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?",s) for s in u.hostname.split("."))
        or not re.fullmatch(r"[a-z]{2,63}",u.hostname.rsplit(".",1)[-1])
        or u.hostname.rsplit(".",1)[-1] in ("local","localhost","internal","lan","home","test")):
        raise ValueError("Expected an explicit HTTPS delivery webhook hostname/path")
    return value

def number(value):
    normalized="+"+value.removeprefix("+")
    if not NUMBER.fullmatch(normalized):raise ValueError("Expected authorized NANP recipient")
    return normalized

def unique_json(pairs):
    result={}
    for key,value in pairs:
        if key in result:raise ValueError("Duplicate JSON key")
        result[key]=value
    return result

class ReceiptError(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    code:str=Field(max_length=120)
    description:str=Field(max_length=1000)

class DeliveryReceipt(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    type:Literal["per_recipient"]
    batch_id:str
    message_id:str
    tag:str
    to:list[str]=Field(min_length=1,max_length=1)
    status:Literal["delivered","failed","unknown","expired"]
    time:str=Field(max_length=40)
    error:ReceiptError

    @field_validator("batch_id","message_id")
    @classmethod
    def id_valid(cls,v):
        if not IDENT.fullmatch(v):raise ValueError("Invalid provider identifier")
        return v

    @field_validator("tag")
    @classmethod
    def tag_valid(cls,v):
        if not TAG.fullmatch(v):raise ValueError("Expected exact locally generated message tag")
        return v

    @field_validator("to")
    @classmethod
    def target_valid(cls,v):
        return [number(v[0])]

    @field_validator("time")
    @classmethod
    def time_valid(cls,v):
        d=datetime.fromisoformat(v)
        if d.tzinfo is None or not 2000<=d.year<=2100:
            raise ValueError("Expected timezone-aware bounded timestamp")
        return d.astimezone(timezone.utc).isoformat(timespec="microseconds")

class ReceiptWriter:
    def __init__(self,path,recipients):
        self.path=Path(path)
        self.recipients=frozenset(number(n) for n in recipients)
        if not 1<=len(self.recipients)<=50 or len(recipients)!=len(self.recipients):
            raise ValueError("Require 1–50 unique authorized delivery recipients")
        with closing(self.connect()) as c,c:
            c.execute("""CREATE TABLE IF NOT EXISTS delivered_observations(
                tag TEXT NOT NULL, message_id TEXT NOT NULL, recipient TEXT NOT NULL,
                status TEXT NOT NULL, sent_at TEXT NOT NULL, inserted INTEGER NOT NULL,
                PRIMARY KEY(tag,message_id,recipient,status,sent_at))""")
            c.execute("CREATE INDEX IF NOT EXISTS observed_inserted ON delivered_observations(inserted)")
            self._prune(c,int(time.time()))

    def connect(self):
        c=sqlite3.connect(self.path,timeout=4)
        c.execute("PRAGMA secure_delete=ON")
        return c

    def _prune(self,c,now):
        c.execute("DELETE FROM delivered_observations WHERE inserted<?",(now-MAX_AGE,))
        c.execute("""DELETE FROM delivered_observations WHERE rowid IN
          (SELECT rowid FROM delivered_observations ORDER BY inserted DESC,rowid DESC LIMIT -1 OFFSET ?)""",(MAX_ROWS,))

    def prune(self):
        with closing(self.connect()) as c,c:self._prune(c,int(time.time()))

    def ingest(self,receipt):
        now=int(time.time())
        ts=datetime.fromisoformat(receipt.time).timestamp()
        if receipt.to[0] not in self.recipients or not now-MAX_AGE<=ts<=now+300:return False
        with closing(self.connect()) as c,c:
            # No batch ID, message text, URL, freeform error details or raw body.
            c.execute("INSERT OR IGNORE INTO delivered_observations VALUES(?,?,?,?,?,?)",
                      (receipt.tag,receipt.message_id,receipt.to[0],receipt.status,receipt.time,now))
            self._prune(c,now)
        return True

def observations(path,attempts,lines,now=None):
    """Read-only local join. Only exact live tag/provider/recipient/time tuples.

    Conflicting final observations are displayed as conflict, never as delivery.
    They do not overwrite the ledger or constitute independent provider proof.
    """
    if not path:return {"enabled":False,"ready":False},{}
    if not Path(path).is_file():return {"enabled":True,"ready":False},{}
    now=int(time.time()) if now is None else now
    candidates={}
    for a in attempts:
        ts=a.get("timestamp")
        if (a.get("mode")=="live" and isinstance(a.get("provider_id"),str) and IDENT.fullmatch(a["provider_id"])
            and isinstance(a.get("request_id"),str) and TAG.fullmatch(a["request_id"])
            and a.get("recipient") in lines.get(a.get("sender"),[]) and type(ts) is int and now-MAX_AGE<=ts<=now):
            candidates[a["request_id"]]=a
    found={}
    try:
        uri=f"file:{quote(str(path),safe='/')}?mode=ro"
        with closing(sqlite3.connect(uri,uri=True,timeout=2)) as c:
            # Probe for exact table shape even if there are no eligible attempts.
            rows=c.execute("""SELECT tag,message_id,recipient,status,sent_at,inserted
                FROM delivered_observations WHERE inserted>=? LIMIT ?""",(now-MAX_AGE,MAX_ROWS+1)).fetchall()
    except sqlite3.Error:return {"enabled":True,"ready":False},{}
    if len(rows)>MAX_ROWS:return {"enabled":True,"ready":False},{}
    groups={}
    for tag,mid,recipient,status,stamp,inserted in rows:
        a=candidates.get(tag) if isinstance(tag,str) else None
        if not a or mid!=a["provider_id"] or recipient!=a["recipient"]:continue
        try:
            if not isinstance(stamp,str) or len(stamp)>40 or type(inserted) is not int:raise ValueError()
            dt=datetime.fromisoformat(stamp)
            if dt.tzinfo is None:raise ValueError()
            sent=dt.timestamp()
        except (ValueError,OverflowError):continue
        if status not in TERMINAL or not a["timestamp"]-300<=sent<=inserted+300 or not a["timestamp"]-300<=inserted<=now:continue
        times=groups.setdefault(tag,{})
        times[status]=max(inserted,times.get(status,0))
    for tag,states in groups.items():
        found[tag]={"status":next(iter(states)) if len(states)==1 else "conflict",
                    "observed_at":max(states.values())}
    return {"enabled":True,"ready":True},found

def create_gateway(writer,token):
    if not TOKEN.fullmatch(token):raise ValueError("Use an independent protected 64-hex delivery receipt token")
    @asynccontextmanager
    async def lifespan(_app):
        async def maintenance():
            while True:
                await asyncio.sleep(3600)
                try:await asyncio.to_thread(writer.prune)
                except sqlite3.Error:pass
        task=asyncio.create_task(maintenance())
        try:yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):await task
    app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None,lifespan=lifespan)
    @app.get("/healthz")
    def health():return {"status":"ok"}
    @app.post(ROUTE)
    async def incoming(request:Request):
        headers=request.headers.getlist("authorization")
        if len(headers)!=1 or not hmac.compare_digest(headers[0].encode(),("Bearer "+token).encode()):
            return Response(status_code=401)
        if request.headers.get("content-type","").split(";",1)[0].strip().lower()!="application/json":
            return Response(status_code=415)
        length=request.headers.get("content-length")
        if length is not None and (not length.isdigit() or len(length)>5 or int(length)>MAX_BODY):
            return Response(status_code=413)
        data=bytearray()
        async for chunk in request.stream():
            if len(data)+len(chunk)>MAX_BODY:return Response(status_code=413)
            data.extend(chunk)
        try:receipt=DeliveryReceipt.model_validate(json.loads(data,object_pairs_hook=unique_json))
        except (ValidationError,ValueError,RecursionError):return Response(status_code=422)
        try:await asyncio.to_thread(writer.ingest,receipt)
        except sqlite3.Error:return Response(status_code=503)
        return Response(status_code=204)
    return app

def from_env():
    os.umask(0o077)
    with Path("/run/pbx-dlr/token").open("r",encoding="ascii") as stream:token=stream.read(67).strip()
    return create_gateway(ReceiptWriter(Path("/delivery-receipts/observations.sqlite3"),
        os.environ["PBX_DLR_RECIPIENTS"].split(",")),token)
