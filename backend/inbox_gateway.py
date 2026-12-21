"""Dedicated loopback-only Voxtelesys MO receiver; separate credentials, volume and network."""
import asyncio
import hmac
import os
import sqlite3
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from fastapi import FastAPI, Request, Response
from pydantic import ValidationError
from inbox import InboxWriter, Origination, MAX_BODY, TOKEN


def create_gateway(writer: InboxWriter, token: str):
    if not TOKEN.fullmatch(token):
        raise ValueError("Use an independent random 64-character lowercase hex webhook secret")

    @asynccontextmanager
    async def lifespan(app):
        async def maintenance():
            while True:
                await asyncio.sleep(3600)
                try: await asyncio.to_thread(writer.prune)
                except sqlite3.Error: pass
        task = asyncio.create_task(maintenance())
        try: yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError): await task

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    @app.get("/healthz")
    def health():
        return {"status":"ok"}

    @app.post("/webhooks/voxtelesys/mo")
    async def incoming(request: Request):
        # Never use the admin token or expose the admin app to the public webhook listener.
        headers=request.headers.getlist("authorization")
        if len(headers)!=1 or not hmac.compare_digest(headers[0].encode(),("Bearer "+token).encode()):
            return Response(status_code=401)
        if request.headers.get("content-type","").split(";",1)[0].strip().lower()!="application/json":
            return Response(status_code=415)
        length=request.headers.get("content-length")
        if length is not None and (not length.isdigit() or len(length)>6 or int(length)>MAX_BODY):
            return Response(status_code=413)
        data=bytearray()
        async for chunk in request.stream():
            if len(data)+len(chunk)>MAX_BODY: return Response(status_code=413)
            data.extend(chunk)
        try:
            message=Origination.model_validate_json(data)
        except (ValidationError,ValueError):
            return Response(status_code=422)
        try:
            await asyncio.to_thread(writer.ingest,message)
        except sqlite3.Error:
            return Response(status_code=503)
        # Duplicate, stale and unapproved test events are intentionally acknowledged and discarded.
        return Response(status_code=204)

    return app


def from_env():
    os.umask(0o077)
    with Path("/run/pbx-inbox/token").open("r",encoding="utf-8") as f: token=f.read(67).strip()
    writer=InboxWriter(Path("/inbox/messages.sqlite3"),os.environ["PBX_INBOX_RECIPIENTS"].split(","),
                       os.environ["PBX_INBOX_SENDERS"].split(","),os.environ.get("PBX_INBOX_PAIRS",""))
    return create_gateway(writer,token)
