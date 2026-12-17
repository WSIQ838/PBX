"""Local administration API. No Docker socket and no unauthenticated config access."""
import hmac
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Depends, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError, Field, field_validator
from config import Configuration, Network, StrictModel, matches
from store import Store, Conflict
from history import recent_calls
from engine_status import engine_status

STATIC = Path(__file__).parent / "static"


class Change(StrictModel):
    revision: int
    config: Configuration


class Generate(StrictModel):
    revision: int


class GreetingUpload(StrictModel):
    label: str
    data: str = Field(min_length=4, max_length=1_500_000)

    @field_validator("label")
    @classmethod
    def valid_label(cls, value):
        return matches(value, r"[A-Za-z0-9 ._'-]{1,60}", "greeting label")


class Rollback(StrictModel):
    revision: int
    previous_revision: int


def create_app(store: Store, token: str, network: Network, cdr_path: Path = Path("/cdr/Master.csv"),
               telemetry_path: Path = Path("/telemetry/status.txt")):
    if len(token) < 32 or token.lower().startswith("replace"):
        raise RuntimeError("PBX_ADMIN_TOKEN must be a random secret of at least 32 characters")

    def authorize(authorization: str = Header(default="")):
        if not hmac.compare_digest(authorization.encode(), ("Bearer " + token).encode()):
            raise HTTPException(401, "Invalid administration token",
                                headers={"WWW-Authenticate": "Bearer"})

    app = FastAPI(title="PBX administration", version="0.2.0",
                  docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def secure_headers(request: Request, call_next):
        if request.method in ("POST", "PUT", "PATCH") and request.url.path.startswith("/api/"):
            if not request.headers.get("content-type", "").startswith("application/json"):
                return JSONResponse({"detail": "JSON required"}, 415)
            # Bearer auth plus no CORS; reject cross-origin browser mutations.
            if request.headers.get("sec-fetch-site") in ("cross-site", "same-site"):
                return JSONResponse({"detail": "Cross-origin request rejected"}, 403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
        return response

    # Validation errors may include passwords; never echo raw user input.
    from fastapi.exceptions import RequestValidationError
    @app.exception_handler(RequestValidationError)
    async def invalid(_request, exc):
        return JSONResponse({"detail": [
            {"field": ".".join(map(str, e["loc"])), "message": e["msg"]}
            for e in exc.errors()]}, 422)

    @app.exception_handler(Conflict)
    async def conflict(_request, exc):
        return JSONResponse({"detail": str(exc)}, 409)

    def state():
        rev, config = store.read()
        return {"revision": rev, "generated_revision": store.generated_revision(),
                "previous_revision": store.previous_revision(),
                "config": config.redacted(), "network": network.model_dump(), "prompts": store.prompt_list()}

    @app.get("/")
    def index(): return FileResponse(STATIC / "index.html")

    @app.get("/healthz")
    def health():
        store.read()
        return {"status": "ok", "component": "admin"}

    @app.get("/api/state", dependencies=[Depends(authorize)])
    def get_state(): return state()

    @app.post("/api/prompts", dependencies=[Depends(authorize)])
    def add_prompt(body: GreetingUpload):
        try:
            identifier = store.upload_prompt(body.label, body.data)
        except ValueError:
            raise HTTPException(422, "Invalid WAV (mono 8 kHz 16-bit PCM, max 60 seconds), or greeting library full")
        return {"identifier": identifier, "prompts": store.prompt_list()}

    @app.get("/api/engine", dependencies=[Depends(authorize)])
    def engine():
        return engine_status(telemetry_path)

    @app.get("/api/audit", dependencies=[Depends(authorize)])
    def audit():
        return {"events": store.audit_log()}

    @app.post("/api/rollback", dependencies=[Depends(authorize)])
    def rollback(body: Rollback):
        store.restore_previous(body.revision, body.previous_revision)
        return state()

    @app.get("/api/calls", dependencies=[Depends(authorize)])
    def calls():
        return recent_calls(cdr_path)

    @app.put("/api/state", dependencies=[Depends(authorize)])
    def save(body: Change):
        try:
            store.save(body.revision, body.config)
        except (ValueError, ValidationError):
            raise HTTPException(422, "Missing or invalid credentials or configuration")
        return state()

    @app.post("/api/generate", dependencies=[Depends(authorize)])
    def generate(body: Generate):
        try:
            store.generate(body.revision, network)
        except ValueError:
            raise HTTPException(422, "Configuration or referenced greeting is invalid")
        return state()

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


def from_env():
    os.umask(0o077)
    store = Store(Path(os.environ.get("PBX_STATE_DIR", "/state")),
                  Path(os.environ.get("PBX_GENERATED_DIR", "/generated")))
    net = Network(external_host=os.environ.get("PBX_EXTERNAL_HOST", ""),
                  sip_port=int(os.environ.get("PBX_SIP_PORT", "5060")),
                  docker_subnet=os.environ.get("PBX_DOCKER_SUBNET", "172.29.88.0/24"))
    return create_app(store, os.environ["PBX_ADMIN_TOKEN"], net)
