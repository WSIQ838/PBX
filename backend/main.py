"""Local administration API. No Docker socket and no unauthenticated config access."""
import asyncio
import hmac
import json
import os
from contextlib import asynccontextmanager, suppress
from datetime import date
from pathlib import Path

from fastapi import FastAPI, Depends, Header, HTTPException, Request, Query
from fastapi.responses import FileResponse, JSONResponse, Response, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError, Field, field_validator
from config import Configuration, Network, StrictModel, matches, extension_number, validate_carrier_security
from store import Store, Conflict, StoreUnavailable
from history import recent_calls, filter_calls, csv_report
from call_archive import ArchiveUnavailable, CallArchive
from postgres_cdr import select_archive
from engine_status import engine_status, deployment_status, dashboard_summary
from presence import coarse_presence
from calendar_presence import CalendarPresence,CalendarConsent,CalendarSignal,CalendarDenied,CalendarLimited
from branch_fleet import BranchFleet,SiteWrite,SiteAction,BranchReport,FleetDenied,FleetLimited
from branch_delivery import BranchDelivery,DeliveryIssue,DeliveryStage,DeliveryAction
from queue_report import queue_report
from queue_wallboard import report as queue_wallboard_report
from parking_status import report as parking_status_report
from queue_history_report import report as queue_history_report, csv_export as queue_history_csv, period_csv_export as queue_period_csv
from queue_hourly_report import report as queue_hourly_report, csv_export as queue_hourly_csv
from queue_cohort_report import report as queue_cohort_report, csv_export as queue_cohort_csv
from queue_staffing_report import report as queue_staffing_report, csv_export as queue_staffing_csv
from emergency_readiness import EmergencyReview,review as emergency_review
from live_calls import Disconnect, available as live_calls_available, enqueue as live_calls_enqueue, receipt as live_calls_receipt
from conference_control import ConferenceAction, available as conference_available, enqueue as conference_enqueue, receipt as conference_receipt
from supervisor import QueueAction, available as supervisor_available, enqueue as supervisor_enqueue, receipt as supervisor_receipt
from voicemail import mailbox as voice_mailbox, audio as voice_audio
from voicemail_control import VoiceAction, ready as voice_manage_ready, enqueue as voice_manage_enqueue, receipt as voice_manage_receipt
from recordings import recordings as recording_list, audio as recording_audio
from speech import SpeechPreview,SpeechBusy,SpeechUnavailable,synthesize
from holiday_import import HolidayPreview, preview_calendar
from conference_calendar import upcoming as conference_bookings,calendar as bookings_calendar, RepeatBookings, repeat_preview, CalendarBookingImport, calendar_import_preview
from turn_access import ice_profile,read_secret as read_turn_secret,validate_secret as validate_turn_secret
from recording_control import DeleteRecording, status as recording_control_status, enqueue as recording_delete, receipt as recording_delete_receipt
from enrollment import EnrollmentRequest, EnrollmentRevoke, Enrollments, DeviceEntry, DeviceRemove, DeviceImport, DeviceImportApply, EnrollmentBatch, EnrollmentBatchIssue
from backup import BackupRequest, RestoreRequest, BackupBusy, create_backup, import_backup, preview_backup, MAX_ENCODED
from scheduled_backup import ScheduledBackup
from messaging import Messaging, SendMessage, MessageLimited, MessageConflict
from inbox import inbox_listing
from delivery_receipts import observations as delivery_observations
from personal_messaging import PersonalMessaging, LineAssign, LineRevoke, LineSend, LineUnavailable
from internal_chat import InternalChat, ChatMembership, ChatSend, ChatRead, ChatUnavailable, ChatConflict, ChatLimited
from oidc import OIDC, OIDCConfig, Binding, Complete, read_config as read_oidc_config, read_secret as read_oidc_secret, provider_json as oidc_transport_default, COOKIE_FLOW, COOKIE_PROOF, FLOW_TTL, PROOF_TTL
from browser_journal import BrowserJournal, JournalRecord, JournalChange, JournalUnavailable, JournalConflict
from accounts import (Accounts, Principal, AuthError, RateLimited, Login, AccountWrite, AccountTarget,
                      PasswordChange, MFAStart, MFAConfirm, PortalChange, FavoriteChange, AvailabilityChange, ContactWrite, ContactRemove, ContactConflict, DirectoryImport, DirectoryImportApply, PrivateContactImportApply)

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


class GreetingRemoval(StrictModel):
    revision: int
    identifier: str

    @field_validator("identifier")
    @classmethod
    def valid_identifier(cls,value): return matches(value,r"custom-[a-f0-9]{64}","greeting identifier")


class CredentialRotation(StrictModel):
    revision: int
    extension: str

    @field_validator("extension")
    @classmethod
    def valid_extension(cls,value): return extension_number(value)


class BulkRotationPreview(StrictModel):
    revision:int=Field(ge=0,strict=True)
    extensions:list[str]=Field(min_length=2,max_length=100)

    @field_validator("extensions")
    @classmethod
    def validate_extensions(cls,values):
        if len(set(values))!=len(values):raise ValueError("Select distinct extensions")
        return [extension_number(n) for n in values]


class BulkRotationCommit(BulkRotationPreview):
    preview_digest:str=Field(pattern=r"^[a-f0-9]{64}$")
    confirmed:bool=Field(strict=True)


class ExtensionImport(StrictModel):
    revision: int
    csv: str = Field(min_length=1,max_length=16000)


class Rollback(StrictModel):
    revision: int
    previous_revision: int


def create_app(store: Store, token: str, network: Network, cdr_path: Path = Path("/cdr/Master.csv"),
               telemetry_path: Path = Path("/telemetry/status.txt"), voice_path: Path = Path("/voice"),
               mfa_policy: str = "optional", scheduled_backup: ScheduledBackup | None = None, messaging: Messaging | None = None, call_archive: CallArchive | None = None, inbox_path: Path | None = None, turn_secret:bytes|None=None,
               oidc_config:OIDCConfig|None=None,oidc_secret:str|None=None,oidc_transport=oidc_transport_default, internal_chat_enabled:bool=False,personal_messaging_enabled:bool=False,calendar_presence_enabled:bool=False,branch_fleet_enabled:bool=False,branch_delivery_enabled:bool=False,delivery_receipts_path:Path|None=None):
    if len(token) < 32 or token.lower().startswith("replace"):
        raise RuntimeError("PBX_ADMIN_TOKEN must be a random secret of at least 32 characters")

    if mfa_policy not in ("optional","privileged","all"):
        raise RuntimeError("PBX_MFA_POLICY must be optional, privileged or all")

    if bool(network.turn_url)!=(turn_secret is not None):
        raise RuntimeError("TURN URL and protected secret must be configured together")
    if turn_secret is not None:validate_turn_secret(turn_secret)

    if personal_messaging_enabled and network.sip_security=="udp":
        raise RuntimeError("Personal messaging requires the secure HTTPS deployment")
    if internal_chat_enabled and network.sip_security=="udp":
        raise RuntimeError("Internal messaging requires the secure HTTPS deployment")
    if calendar_presence_enabled and network.sip_security=="udp":
        raise RuntimeError("Calendar presence requires the secure HTTPS deployment")
    if branch_fleet_enabled and network.sip_security=="udp":
        raise RuntimeError("Branch fleet requires the secure HTTPS deployment")
    if branch_delivery_enabled and not branch_fleet_enabled:
        raise RuntimeError("Branch delivery requires enabled private branch fleet")
    accounts = Accounts(store)
    browser_journal=BrowserJournal(store)
    branch_fleet=BranchFleet(store,branch_fleet_enabled,mfa_policy)
    branch_delivery=BranchDelivery(store,branch_fleet,branch_delivery_enabled)
    calendar_presence=CalendarPresence(store,calendar_presence_enabled,mfa_policy)
    chat = InternalChat(store,internal_chat_enabled)
    personal_line = PersonalMessaging(store,messaging,inbox_path,personal_messaging_enabled,delivery_receipts_path)
    enrollments = Enrollments(store)
    if (oidc_config is None)!=(oidc_secret is None):
        raise RuntimeError("OIDC configuration and client secret must be supplied together")
    if oidc_config and network.sip_security=="udp":
        raise RuntimeError("Centralized sign-in requires the private HTTPS deployment")
    oidc=OIDC(oidc_config,oidc_secret,accounts,oidc_transport) if oidc_config else None


    def resolve_actor(authorization: str, *, touch: bool):
        if hmac.compare_digest(authorization.encode(), ("Bearer " + token).encode()):
            return Principal("local-recovery","admin",recovery=True)
        if authorization.startswith("Bearer "):
            return accounts.resolve(authorization[7:],touch=touch)
        raise AuthError("Invalid administration token or session")

    def session_actor(authorization: str = Header(default="")):
        return resolve_actor(authorization,touch=True)

    def read_only_actor(authorization: str = Header(default="")):
        return resolve_actor(authorization,touch=False)

    def needs_mfa(actor: Principal):
        return (not actor.recovery and not actor.mfa and
                (mfa_policy=="all" or (mfa_policy=="privileged" and actor.role in ("admin","operator"))))

    def public_identity(actor: Principal):
        return {**actor.public(),"mfa_required":needs_mfa(actor),"mfa_policy":mfa_policy}

    def authenticated(actor: Principal=Depends(session_actor)):
        if needs_mfa(actor):
            raise HTTPException(403,"Authenticator enrollment required before using the PBX")
        return actor

    def authorize(actor: Principal = Depends(authenticated)):
        if actor.role != "admin":
            raise HTTPException(403,"Administrator permission required")
        return actor

    def monitor(actor: Principal = Depends(authenticated)):
        if actor.role not in ("admin","operator"):
            raise HTTPException(403,"Operations permission required")
        return actor

    def personal(actor: Principal = Depends(authenticated)):
        if actor.role != "user":
            raise HTTPException(403,"Assigned extension account required")
        return actor

    def recovery_only(actor: Principal = Depends(authorize)):
        if not actor.recovery:
            raise HTTPException(403,"Use the local recovery token")
        return actor

    def named(actor: Principal = Depends(authenticated)):
        if actor.recovery:
            raise HTTPException(403,"Sign in with a named account")
        return actor

    def enrollment_actor(actor: Principal=Depends(session_actor)):
        # The only password-authenticated exception to mandatory MFA is enrollment.
        if actor.recovery:
            raise HTTPException(403,"Sign in with a named account")
        return actor

    async def prune_message_history():
        while True:
            await asyncio.sleep(3600)
            try:await asyncio.to_thread(messaging.prune_history)
            except Exception:pass  # Startup, send and read also retry pruning; no message text logged.

    async def prune_internal_chat():
        while True:
            await asyncio.sleep(3600)
            try:await asyncio.to_thread(chat.cleanup)
            except Exception:pass  # Retrying on access/startup; never log private content.

    async def prune_calendar_presence():
        while True:
            await asyncio.sleep(60)
            try:await asyncio.to_thread(calendar_presence.cleanup)
            except Exception:pass

    async def prune_browser_history():
        while True:
            try:await asyncio.to_thread(browser_journal.cleanup)
            except Exception:pass  # Retry on the next interval; never log private contents.
            await asyncio.sleep(3600)

    @asynccontextmanager
    async def lifespan(_app):
        if scheduled_backup: scheduled_backup.start(store)
        if call_archive: call_archive.start()
        cleanup=asyncio.create_task(prune_message_history()) if messaging and messaging.history else None
        chat_cleanup=asyncio.create_task(prune_internal_chat()) if chat.enabled else None
        calendar_cleanup=asyncio.create_task(prune_calendar_presence()) if calendar_presence.enabled else None
        journal_cleanup=asyncio.create_task(prune_browser_history()) if browser_journal.supported else None
        try: yield
        finally:
            if journal_cleanup:
                journal_cleanup.cancel()
                with suppress(asyncio.CancelledError):await journal_cleanup
            if calendar_cleanup:
                calendar_cleanup.cancel()
                with suppress(asyncio.CancelledError):await calendar_cleanup
            if chat_cleanup:
                chat_cleanup.cancel()
                with suppress(asyncio.CancelledError):await chat_cleanup
            if cleanup:
                cleanup.cancel()
                with suppress(asyncio.CancelledError):await cleanup
            if call_archive: call_archive.stop()
            if scheduled_backup: scheduled_backup.stop()

    app = FastAPI(title="PBX administration", version="0.2.0", lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def secure_headers(request: Request, call_next):
        if request.method in ("POST", "PUT", "PATCH") and request.url.path.startswith("/api/"):
            if not request.headers.get("content-type", "").startswith("application/json"):
                return JSONResponse({"detail": "JSON required"}, 415)
            # Bearer auth plus no CORS; reject cross-origin browser mutations.
            if request.headers.get("sec-fetch-site") in ("cross-site", "same-site"):
                return JSONResponse({"detail": "Cross-origin request rejected"}, 403)
        if request.url.path.startswith(("/api/portal/webphone/history","/api/portal/chat","/api/portal/sms","/api/messaging/owner","/api/conference-bookings/preview-calendar","/api/portal/calendar-presence","/api/calendar-presence","/api/branch-fleet","/api/enrollments/batch/")) and request.method in ("POST","PUT"):
            try:size=int(request.headers.get("content-length","-1"))
            except ValueError:size=-1
            if not 0 < size <= 8192:
                return JSONResponse({"detail":"Invalid or oversized request"},413)
        if request.url.path.startswith("/api/branch-delivery/") and request.method=="POST":
            try:size=int(request.headers.get("content-length","-1"))
            except ValueError:size=-1
            limit=100000 if request.url.path=="/api/branch-delivery/stage" else 8192
            if not 0<size<=limit:
                return JSONResponse({"detail":"Invalid or oversized delivery request"},413)
        if request.url.path.startswith(("/api/device-inventory/import/","/api/portal/contacts/import/")) and request.method=="POST":
            try:size=int(request.headers.get("content-length","-1"))
            except ValueError:size=-1
            if not 0 < size <= 512_000:
                return JSONResponse({"detail":"Invalid or oversized import request"},413)
        if request.url.path=="/api/emergency-readiness" and request.method=="POST":
            try:size=int(request.headers.get("content-length","-1"))
            except ValueError:size=-1
            if not 0<size<=128_000:return JSONResponse({"detail":"Invalid or oversized emergency review request"},413)
        if request.url.path == "/api/holidays/preview":
            try:
                size=int(request.headers.get("content-length","-1"))
            except ValueError:
                size=-1
            if not 0 < size <= 512_000:
                return JSONResponse({"detail":"Invalid or oversized holiday preview body"},413)
        if request.url.path in ("/api/backup/restore","/api/backup/preview"):
            if not hmac.compare_digest(request.headers.get("authorization","").encode(),("Bearer "+token).encode()):
                return JSONResponse({"detail":"Use the local recovery token"},403)
            try:
                size=int(request.headers.get("content-length","-1"))
            except ValueError:
                size=-1
            if not 0 < size <= MAX_ENCODED+4096:
                return JSONResponse({"detail":"Invalid or oversized backup body"},413)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        if request.url.scheme=="https":
            response.headers["Strict-Transport-Security"] = "max-age=86400"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        websocket = f" wss://{network.external_host}:{network.sip_port}" if network.sip_security=="wss-dtls" else ""
        response.headers["Content-Security-Policy"] = f"connect-src 'self'{websocket}; default-src 'self'; script-src 'self'; style-src 'self'; media-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
        return response

    # Validation errors may include passwords; never echo raw user input.
    from fastapi.exceptions import RequestValidationError
    @app.exception_handler(RequestValidationError)
    async def invalid(_request, exc):
        return JSONResponse({"detail": [
            {"field": ".".join(map(str, e["loc"])), "message": e["msg"]}
            for e in exc.errors()]}, 422)

    @app.exception_handler(BackupBusy)
    async def backup_busy(_request,exc):
        return JSONResponse({"detail":str(exc)},409)

    @app.exception_handler(AuthError)
    async def authentication_error(_request, exc):
        if isinstance(exc, RateLimited):
            return JSONResponse({"detail":str(exc)},429,headers={"Retry-After":"300"})
        return JSONResponse({"detail":str(exc)},401,headers={"WWW-Authenticate":"Bearer"})

    @app.exception_handler(StoreUnavailable)
    async def store_unavailable(_request,exc):
        return JSONResponse({"detail":"PBX state unavailable"},503)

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

    @app.get("/sw.js")
    def service_worker():
        return FileResponse(STATIC/"sw.js",media_type="application/javascript",headers={"Service-Worker-Allowed":"/"})

    @app.get("/livez")
    def live():
        # Process-only probe; do not query a potentially unavailable database.
        return {"status": "ok", "component": "admin"}

    @app.get("/healthz")
    def health():
        store.read()
        return {"status": "ok", "component": "admin"}

    def fleet_https(request:Request):
        if request.url.scheme!="https":raise HTTPException(403,"Branch fleet requires the private HTTPS deployment")

    @app.get("/api/branch-fleet")
    def fleet_list(request:Request,actor:Principal=Depends(monitor)):
        fleet_https(request)
        try:return branch_fleet.listing(actor,request.headers.get("authorization",""))
        except FleetDenied:raise HTTPException(403,"Branch fleet unavailable")

    @app.post("/api/branch-fleet/sites")
    def fleet_write(body:SiteWrite,request:Request,actor:Principal=Depends(authorize)):
        fleet_https(request)
        try:return branch_fleet.write(actor,request.headers.get("authorization",""),body)
        except FleetDenied:raise HTTPException(403,"Branch fleet unavailable or confirmation missing")
        except ValueError:raise HTTPException(422,"Invalid site, duplicate name or fleet capacity reached")

    @app.post("/api/branch-fleet/revoke")
    def fleet_revoke(body:SiteAction,request:Request,actor:Principal=Depends(authorize)):
        fleet_https(request)
        try:return branch_fleet.action(actor,request.headers.get("authorization",""),body)
        except FleetDenied:raise HTTPException(403,"Branch fleet unavailable or confirmation missing")
        except ValueError:raise HTTPException(422,"Invalid site action")

    @app.post("/api/branch-fleet/remove")
    def fleet_remove(body:SiteAction,request:Request,actor:Principal=Depends(authorize)):
        fleet_https(request)
        try:return branch_fleet.action(actor,request.headers.get("authorization",""),body,remove=True)
        except FleetDenied:raise HTTPException(403,"Branch fleet unavailable or confirmation missing")
        except ValueError:raise HTTPException(422,"Invalid site action")

    @app.post("/api/branch-fleet/publish")
    def fleet_publish(body:BranchReport,request:Request):
        fleet_https(request)
        try:return branch_fleet.publish(request.headers.get("authorization",""),body)
        except FleetLimited:raise HTTPException(429,"Wait before publishing another branch observation",headers={"Retry-After":"15"})
        except ValueError:raise HTTPException(422,"Invalid branch report or scope")

    @app.get("/api/branch-delivery")
    def delivery_list(request:Request,actor:Principal=Depends(authorize)):
        fleet_https(request)
        try:return branch_delivery.listing(actor,request.headers.get("authorization",""))
        except FleetDenied:raise HTTPException(403,"Branch delivery unavailable")

    @app.post("/api/branch-delivery/enroll")
    def delivery_enroll(body:DeliveryIssue,request:Request,actor:Principal=Depends(authorize)):
        fleet_https(request)
        try:return branch_delivery.issue(actor,request.headers.get("authorization",""),body)
        except FleetDenied:raise HTTPException(403,"Branch delivery unavailable or confirmation missing")
        except ValueError:raise HTTPException(422,"Invalid delivery enrollment")

    @app.post("/api/branch-delivery/stage")
    def delivery_stage(body:DeliveryStage,request:Request,actor:Principal=Depends(authorize)):
        fleet_https(request)
        try:return branch_delivery.stage(actor,request.headers.get("authorization",""),body)
        except FleetDenied:raise HTTPException(403,"Branch delivery unavailable or confirmation missing")
        except (ValueError,TypeError,KeyError,RecursionError):raise HTTPException(422,"Invalid delivery package")

    @app.post("/api/branch-delivery/withdraw")
    def delivery_withdraw(body:DeliveryAction,request:Request,actor:Principal=Depends(authorize)):
        fleet_https(request)
        try:return branch_delivery.action(actor,request.headers.get("authorization",""),body)
        except FleetDenied:raise HTTPException(403,"Branch delivery unavailable or confirmation missing")

    @app.post("/api/branch-delivery/revoke")
    def delivery_revoke(body:DeliveryAction,request:Request,actor:Principal=Depends(authorize)):
        fleet_https(request)
        try:return branch_delivery.action(actor,request.headers.get("authorization",""),body,revoke=True)
        except FleetDenied:raise HTTPException(403,"Branch delivery unavailable or confirmation missing")

    @app.get("/api/branch-delivery/pull")
    def delivery_pull(request:Request):
        fleet_https(request)
        try:return branch_delivery.pull(request.headers.get("authorization",""))
        except FleetDenied:raise HTTPException(403,"Branch delivery unavailable")

    @app.get("/api/messaging")
    def list_messages(actor: Principal = Depends(authorize)):
        if not messaging:return {"enabled":False,"messages":[]}
        result=messaging.settings()
        if delivery_receipts_path:
            source,receipts=delivery_observations(delivery_receipts_path,result["messages"],messaging.lines)
            result["delivery_observations"]=source
            for attempt in result["messages"]:
                if attempt["request_id"] in receipts:attempt["delivery_observation"]=receipts[attempt["request_id"]]
        return result

    @app.get("/api/messaging/inbox")
    def inbound_messages(recipient: str = Query("",max_length=12), sender: str = Query("",max_length=12),
                         before: int | None = Query(None,ge=1), actor: Principal = Depends(authorize)):
        if not inbox_path:return {"enabled":False,"ready":False,"messages":[],"next_before":None}
        try: result=inbox_listing(inbox_path,recipient,sender,before)
        except ValueError: raise HTTPException(422,"Invalid inbox number filter")
        with store.connect() as c:
            store.begin_write(c)
            revision,_=store.current(c)
            store.audit_event(c,"messaging-inbox-read",revision,actor.username)
        return result

    @app.get("/api/messaging/conversation")
    def message_conversation(peer: str=Query(...,min_length=12,max_length=12),sender: str=Query("",max_length=12),actor:Principal=Depends(authorize)):
        if not messaging or not messaging.history:raise HTTPException(403,"Conversation history is disabled")
        sender=sender or messaging.sender
        try:outbound,truncated=messaging.conversation(peer,sender)
        except ValueError:raise HTTPException(422,"Select an approved conversation peer")
        inbound=inbox_listing(inbox_path,sender,peer) if inbox_path else {"enabled":False,"ready":False,"messages":[],"next_before":None}
        rows=outbound+[{"at":m["received"],"direction":"inbound","mode":"inbound","status":"received",
                        "body":m["body"],"media_count":m["media_count"]} for m in inbound["messages"]]
        rows.sort(key=lambda x:(x["at"],x["direction"]))
        with store.connect() as c:
            store.begin_write(c)
            revision,_=store.current(c)
            store.audit_event(c,"messaging-conversation-read",revision,actor.username)
        return {"sender":sender,"peer":peer,"messages":rows,
                "outbound_truncated":truncated,"inbound_truncated":inbound["next_before"] is not None,
                "inbound_enabled":inbound["enabled"],"inbound_ready":inbound["ready"]}

    @app.post("/api/messaging/send")
    def send_message(body: SendMessage, actor: Principal = Depends(authorize)):
        if not messaging: raise HTTPException(403,"Messaging is disabled")
        try:return messaging.send(body,actor.username)
        except MessageLimited:raise HTTPException(429,"Messaging attempt limit reached")
        except MessageConflict as exc:raise HTTPException(409,str(exc))
        except ValueError:raise HTTPException(422,"Sender, recipient or attachment is not approved")

    @app.post("/api/messaging/{request_id}/refresh")
    def refresh_message(request_id: str, actor: Principal = Depends(authorize)):
        if not messaging: raise HTTPException(403,"Messaging is disabled")
        try:return messaging.refresh(request_id)
        except Exception:raise HTTPException(422,"Provider status could not be verified")

    def line_admin(request:Request,actor:Principal=Depends(authorize)):
        if not personal_line.enabled or request.url.scheme!="https":
            raise HTTPException(403,"Personal messaging requires the enabled HTTPS deployment")
        return actor,request.headers.get("authorization","")

    @app.exception_handler(LineUnavailable)
    async def line_unavailable(_request,exc):
        return JSONResponse({"detail":str(exc)},403)

    @app.get("/api/messaging/owner")
    def line_owner(request:Request,actor:Principal=Depends(authorize)):
        return personal_line.admin_status() if request.url.scheme=="https" else {"enabled":False,"grant":None}

    @app.post("/api/messaging/owner")
    def assign_line(body:LineAssign,access=Depends(line_admin)):
        try:return personal_line.assign(*access,body)
        except MessageConflict as exc:raise HTTPException(409,str(exc))

    @app.post("/api/messaging/owner/revoke")
    def revoke_line(body:LineRevoke,access=Depends(line_admin)):
        try:return personal_line.revoke(*access,body.grant_id)
        except MessageConflict as exc:raise HTTPException(409,str(exc))

    def line_user(request:Request,actor:Principal=Depends(personal)):
        if not personal_line.enabled or request.url.scheme!="https":
            raise HTTPException(403,"Personal messaging requires the enabled HTTPS deployment")
        return actor,request.headers.get("authorization","")

    @app.get("/api/portal/sms")
    def personal_sms(request:Request,actor:Principal=Depends(personal)):
        if request.url.scheme!="https":return {"enabled":False}
        return personal_line.status(actor,request.headers.get("authorization",""))

    @app.get("/api/portal/sms/thread")
    def personal_sms_thread(grant_id:str=Query(...,pattern="[a-f0-9]{32}"),peer:str=Query(...,max_length=12),access=Depends(line_user)):
        return personal_line.thread(*access,grant_id,peer)

    @app.post("/api/portal/sms/send")
    def personal_sms_send(body:LineSend,access=Depends(line_user)):
        try:
            result=personal_line.send(*access,body)
            return {k:result[k] for k in ("request_id","mode","status")}
        except MessageConflict as exc:raise HTTPException(409,str(exc))
        except MessageLimited:raise HTTPException(429,"Messaging attempt limit reached")
        except ValueError:raise HTTPException(422,"Sender, recipient or attachment is not approved")

    @app.get("/api/backup/schedule")
    def backup_schedule(actor: Principal = Depends(recovery_only)):
        return dict(scheduled_backup.status) if scheduled_backup else {"enabled":False,"status":"disabled"}

    @app.post("/api/backup/export")
    def backup_export(body: BackupRequest, actor: Principal = Depends(recovery_only)):
        try:
            encrypted=create_backup(store,body.passphrase,actor.username)
        except (ValueError,OSError):
            raise HTTPException(422,"Backup could not be created; verify stored configuration and greeting files")
        return Response(encrypted,media_type="application/octet-stream",
                        headers={"Content-Disposition":'attachment; filename="pbx-configuration.pbxbackup"'})

    @app.post("/api/backup/preview")
    def backup_preview(body: RestoreRequest, actor: Principal = Depends(recovery_only)):
        try:
            return preview_backup(store,body)
        except (ValueError,OSError):
            raise HTTPException(422,"Invalid backup, passphrase or incompatible greeting library")

    @app.post("/api/backup/restore")
    def backup_restore(body: RestoreRequest, actor: Principal = Depends(recovery_only)):
        try:
            revision=import_backup(store,body,actor.username)
        except (ValueError,OSError):
            raise HTTPException(422,"Invalid backup, passphrase or incompatible greeting library")
        return {"revision":revision,"status":"draft-restored"}

    def oidc_origin(request:Request,mutation=False):
        if not oidc or request.url.scheme!="https" or f"https://{request.url.netloc}"!=oidc.config.origin:
            raise HTTPException(404,"Centralized sign-in unavailable")
        if mutation and request.headers.get("origin")!=oidc.config.origin:
            raise HTTPException(403,"Same-origin sign-in request required")

    def set_oidc_cookie(response,name,value,ttl):
        response.set_cookie(name,value,max_age=ttl,secure=True,httponly=True,samesite="lax",path="/")

    def clear_oidc_cookie(response,name):
        response.delete_cookie(name,path="/",secure=True,httponly=True,samesite="lax")

    @app.get("/api/oidc/status")
    def oidc_status(request:Request):
        return {"enabled":bool(oidc and request.url.scheme=="https" and f"https://{request.url.netloc}"==oidc.config.origin)}

    @app.post("/api/oidc/start")
    def oidc_start(request:Request):
        oidc_origin(request,True)
        browser,url=oidc.start()
        response=JSONResponse({"authorization_url":url})
        set_oidc_cookie(response,COOKIE_FLOW,browser,FLOW_TTL)
        clear_oidc_cookie(response,COOKIE_PROOF)
        return response

    @app.get("/oidc/callback")
    def oidc_callback(request:Request):
        oidc_origin(request)
        query=request.query_params
        try:
            if any(len(query.getlist(x))!=1 for x in ("state","code")) or len(query.getlist("iss"))>1 or "error" in query:
                raise AuthError("Centralized sign-in failed")
            proof=oidc.callback(request.cookies.get(COOKIE_FLOW),query["state"],query["code"],query.get("iss"))
        except AuthError:
            response=RedirectResponse("/?oidc=failed",status_code=303)
            clear_oidc_cookie(response,COOKIE_PROOF)
        else:
            response=RedirectResponse("/?oidc=pending",status_code=303)
            set_oidc_cookie(response,COOKIE_PROOF,proof,PROOF_TTL)
        clear_oidc_cookie(response,COOKIE_FLOW)
        return response

    @app.post("/api/oidc/complete")
    def oidc_complete(request:Request,body:Complete):
        oidc_origin(request,True)
        try:
            raw,actor=oidc.finish(request.cookies.get(COOKIE_PROOF),body.code)
        except AuthError:
            response=JSONResponse({"detail":"Centralized sign-in failed; start again"},status_code=401)
        else:
            response=JSONResponse({"token":raw,"account":public_identity(actor)})
        clear_oidc_cookie(response,COOKIE_PROOF)
        return response

    @app.get("/api/oidc/bindings")
    def oidc_bindings(request:Request,actor:Principal=Depends(recovery_only)):
        oidc_origin(request)
        return {"issuer":oidc.config.issuer,"bindings":accounts.oidc_bindings(oidc.config.fingerprint)}

    @app.post("/api/oidc/bindings")
    def oidc_bind(request:Request,body:Binding,actor:Principal=Depends(recovery_only)):
        oidc_origin(request,True)
        try:accounts.write_oidc_binding(oidc.config.fingerprint,body.username,body.subject,actor)
        except ValueError as exc:raise HTTPException(422,str(exc))
        return {"bindings":accounts.oidc_bindings(oidc.config.fingerprint)}

    @app.post("/api/oidc/bindings/revoke")
    def oidc_revoke(request:Request,body:AccountTarget,actor:Principal=Depends(recovery_only)):
        oidc_origin(request,True)
        accounts.revoke_oidc_binding(body.username,actor)
        return {"bindings":accounts.oidc_bindings(oidc.config.fingerprint)}

    @app.post("/api/session/login")
    def login(body: Login):
        raw, actor = accounts.login(body)
        return {"token":raw, "account":public_identity(actor)}

    @app.get("/api/session")
    def whoami(actor: Principal = Depends(session_actor)):
        return public_identity(actor)

    @app.post("/api/session/logout")
    def logout(actor: Principal = Depends(session_actor), authorization: str = Header(default="")):
        if not actor.recovery:
            accounts.logout(authorization[7:])
        return {"status":"signed_out"}

    @app.get("/api/accounts", dependencies=[Depends(authorize)])
    def list_accounts():
        return {"accounts":accounts.list()}

    @app.post("/api/accounts")
    def write_account(body: AccountWrite, actor: Principal = Depends(authorize)):
        try:
            accounts.write(body, actor)
        except ValueError as exc:
            raise HTTPException(422,str(exc))
        return {"accounts":accounts.list()}

    @app.post("/api/accounts/reset-mfa")
    def reset_mfa(body: AccountTarget, actor: Principal = Depends(authorize)):
        if not actor.recovery:
            raise HTTPException(403,"MFA recovery reset requires the local recovery token")
        try:
            accounts.reset_mfa(body.username,actor)
        except ValueError as exc:
            raise HTTPException(422,str(exc))
        return {"accounts":accounts.list()}

    @app.post("/api/session/password")
    def change_password(body: PasswordChange, actor: Principal = Depends(named)):
        accounts.change_password(actor,body)
        return {"status":"sign_in_again"}

    @app.post("/api/session/mfa/start")
    def mfa_start(body: MFAStart, actor: Principal = Depends(enrollment_actor)):
        return accounts.start_mfa(actor,body)

    @app.post("/api/session/mfa/confirm")
    def mfa_confirm(body: MFAConfirm, actor: Principal = Depends(enrollment_actor)):
        accounts.confirm_mfa(actor,body)
        return {"status":"sign_in_again"}

    def phone_profile(phone):
        try:security,host,port=network.phone_connection(phone)
        except ValueError:raise HTTPException(409,"Assigned TLS desk overlay is not enabled")
        return {"extension":phone.number,"display_name":phone.name,"auth_username":phone.number,
                "advertised_host":host,"port":port,"transport":{"tls-srtp":"TLS","wss-dtls":"WSS","udp":"UDP"}[security],
                "media_security":{"tls-srtp":"SRTP (SDES required)","wss-dtls":"DTLS-SRTP","udp":"Unencrypted RTP"}[security],
                "codecs":["PCMU","PCMA"],"dtmf":"RFC4733","max_contacts":1}

    @app.get("/api/device-inventory")
    def list_device_inventory(actor:Principal=Depends(authorize)):
        try:return enrollments.inventory(network)
        except ValueError:raise HTTPException(422,"Device inventory unavailable")

    @app.put("/api/device-inventory")
    def save_device_inventory(body:DeviceEntry,actor:Principal=Depends(authorize)):
        try:
            enrollments.save_device(body,actor.username)
            return enrollments.inventory(network)
        except ValueError:raise HTTPException(422,"Invalid extension, duplicate asset/MAC or inventory capacity reached")

    @app.post("/api/device-inventory/import/preview")
    def preview_device_import(body:DeviceImport,actor:Principal=Depends(authorize)):
        try:return enrollments.preview_import(body)
        except ValueError:raise HTTPException(422,"Invalid CSV, field or duplicate; use the exact header and at most 500 rows within 64 KiB")

    @app.post("/api/device-inventory/import/apply")
    def apply_device_import(body:DeviceImportApply,actor:Principal=Depends(authorize)):
        try:return enrollments.apply_import(body,actor.username)
        except ValueError:raise HTTPException(422,"Import has conflicts, invalid data, no additions or exceeds inventory capacity")

    @app.post("/api/device-inventory/remove")
    def remove_device_inventory(body:DeviceRemove,actor:Principal=Depends(authorize)):
        enrollments.remove_device(body,actor.username)
        return enrollments.inventory(network)

    @app.post("/api/enrollments/batch/preview")
    def preview_enrollment_batch(body:EnrollmentBatch,request:Request,actor:Principal=Depends(authorize)):
        if request.url.scheme!="https":raise HTTPException(403,"Enrollment is available only through HTTPS")
        try:return enrollments.preview_batch(body,network)
        except ValueError:raise HTTPException(422,"Select 1–20 valid inventoried vendor phones on the current TLS snapshot")

    @app.post("/api/enrollments/batch/issue")
    def issue_enrollment_batch(body:EnrollmentBatchIssue,request:Request,actor:Principal=Depends(authorize)):
        if request.url.scheme!="https":raise HTTPException(403,"Enrollment is available only through HTTPS")
        try:return enrollments.issue_batch(body,network,actor.username)
        except ValueError:raise HTTPException(422,"Select 1–20 valid inventoried vendor phones on the current TLS snapshot")

    @app.post("/api/enrollments")
    def issue_enrollment(body: EnrollmentRequest, request: Request, actor: Principal=Depends(authorize)):
        if request.url.scheme!="https":
            raise HTTPException(403,"Enrollment is available only through HTTPS")
        try:return enrollments.issue(body,network,actor.username)
        except ValueError:raise HTTPException(422,"TLS-only deployment, supported template port and valid extension/device required")

    @app.post("/api/enrollments/revoke")
    def revoke_enrollment(body: EnrollmentRevoke, actor: Principal=Depends(authorize)):
        enrollments.revoke(body.extension,actor.username)
        return {"status":"revoked"}

    @app.get("/enroll/{raw}/{file}")
    def claim_enrollment(raw:str,file:str,request:Request):
        if request.url.scheme!="https":
            raise HTTPException(404,"Enrollment unavailable")
        try: body,mime=enrollments.claim(raw,file,network)
        except (FileNotFoundError,ValueError):raise HTTPException(404,"Enrollment unavailable")
        # claim already compared file to the exact generated, allowlisted filename.
        return Response(body,media_type=mime,headers={"Content-Disposition":f'attachment; filename="{file}"'})

    @app.get("/api/provisioning/{number}")
    def phone_setup(number: str, actor: Principal = Depends(authorize)):
        rev,config=store.read()
        phone=next((e for e in config.extensions if e.number==number),None)
        if phone is None:
            raise HTTPException(404,"Phone extension not found")
        return {"revision":rev,"generated_revision":store.generated_revision(),"profile":phone_profile(phone)}

    @app.post("/api/provisioning/rotate")
    def rotate_credentials(body: CredentialRotation, actor: Principal = Depends(authorize)):
        try:
            rev,password=store.rotate_sip_password(body.revision,body.extension,actor.username)
        except ValueError:
            raise HTTPException(404,"Phone extension not found")
        return {"revision":rev,"extension":body.extension,"password":password,"status":"draft-rotated"}

    @app.post("/api/provisioning/bulk-rotation/preview")
    def preview_bulk_rotation(body:BulkRotationPreview,actor:Principal=Depends(authorize)):
        try:return store.preview_sip_rotation(body.revision,body.extensions)
        except ValueError:raise HTTPException(422,"Select existing phones only")

    @app.post("/api/provisioning/bulk-rotation")
    def commit_bulk_rotation(body:BulkRotationCommit,actor:Principal=Depends(authorize)):
        if not body.confirmed:raise HTTPException(422,"Explicit rotation confirmation required")
        try:return store.rotate_sip_passwords(body.revision,body.extensions,body.preview_digest,actor.username)
        except ValueError:raise HTTPException(422,"Invalid phone selection or rotation")

    def directory_snapshot(actor,rev,config,secure=False,authorization=""):
        opted={e.number for e in config.extensions if e.share_presence}
        presence=coarse_presence(telemetry_path,store.generated,rev,network.model_dump(),opted)
        try:
            favorites=accounts.own_favorites(actor)
            declared=accounts.availability(actor,rev)
            calendar_signals=calendar_presence.directory(actor,authorization,rev) if secure else {}
        except (ValueError,ContactConflict,CalendarDenied):raise HTTPException(409,"Account or configuration changed; refresh")
        return [{"number":e.number,"name":e.name,"favorite":e.number in favorites,
                 "presence":presence.get(e.number,"unknown") if e.share_presence else "private",
                 "declared_availability":declared.get(e.number),"calendar_availability":calendar_signals.get(e.number)}
                for e in config.extensions]

    def portal_state(actor,secure=False,authorization=""):
        rev, config = store.read()
        phone = next((e for e in config.extensions if e.number==actor.extension),None)
        if not phone:
            raise HTTPException(404,"Assigned phone extension not found")
        directory=directory_snapshot(actor,rev,config,secure,authorization)
        mine=next(e for e in directory if e["number"]==phone.number)
        return {"revision":rev,"generated_revision":store.generated_revision(),
                "extension":phone.model_dump(exclude={"password"}), "phone_profile":phone_profile(phone), "web_voicemail":any(m.extension==phone.number and m.web_access for m in config.mailboxes),
                "directory":directory,
                "my_availability":mine["declared_availability"],"calendar_presence_enabled":bool(secure and calendar_presence.enabled),
                "blf_targets":[{"number":e.number,"name":e.name,"share_blf":e.share_blf}
                    for e in config.extensions if e.number in phone.blf_targets],
                "conference_bookings":conference_bookings(config,phone.number),
                "recording_targets":[{"number":e.number,"name":e.name,"code":"*49"+e.number}
                    for e in config.extensions if phone.number in config.recording_members() and e.number in config.recording_members()-{phone.number}],
                "supervision_codes":[{"queue":q.number,"queue_name":q.name,"agent":e.number,"agent_name":e.name,
                    "listen_code":"*51"+q.number+"*"+e.number,
                    "whisper_code":"*52"+q.number+"*"+e.number if q.supervision_mode in ("whisper","barge") else "",
                    "barge_code":"*53"+q.number+"*"+e.number if q.supervision_mode=="barge" else ""}
                    for q in config.queues if phone.number in q.supervisors and q.supervision_mode!="disabled"
                    for e in config.extensions if e.number in q.members and not e.do_not_disturb],
                "queue_controls":[{"number":q.number,"name":q.name,
                                   **({"pause_code":"*45"+q.number,"resume_code":"*46"+q.number} if q.agent_controls else {}),
                                   **({"login_code":"*47"+q.number,"logout_code":"*48"+q.number} if q.dynamic_membership else {})}
                                  for q in config.queues if (q.agent_controls or q.dynamic_membership) and phone.number in q.members and not phone.do_not_disturb]}

    @app.get("/api/portal")
    def get_portal(request:Request,actor: Principal = Depends(personal)):
        return portal_state(actor,request.url.scheme=="https",request.headers.get("authorization",""))

    def chat_access(request:Request,actor:Principal=Depends(personal)):
        if not chat.enabled or request.url.scheme!="https":
            raise HTTPException(403,"Internal messaging requires the enabled HTTPS deployment")
        return actor,request.headers.get("authorization","")

    @app.exception_handler(ChatUnavailable)
    async def chat_unavailable(_request,exc):
        return JSONResponse({"detail":str(exc)},403)

    @app.exception_handler(ChatConflict)
    async def chat_conflict(_request,exc):
        return JSONResponse({"detail":str(exc)},409)

    @app.exception_handler(ChatLimited)
    async def chat_limited(_request,exc):
        return JSONResponse({"detail":str(exc)},429)

    @app.get("/api/portal/chat")
    def chat_status(request:Request,actor:Principal=Depends(personal)):
        if not chat.enabled or request.url.scheme!="https":
            return {"enabled":False,"joined":False,"peers":[]}
        return chat.status(actor,request.headers.get("authorization",""))

    @app.put("/api/portal/chat")
    def chat_membership(body:ChatMembership,access=Depends(chat_access)):
        return chat.membership(*access,body.joined)

    @app.get("/api/portal/chat/thread")
    def chat_thread(peer:str=Query(...,min_length=32,max_length=32),access=Depends(chat_access)):
        return chat.thread(*access,peer)

    @app.post("/api/portal/chat/send")
    def chat_send(body:ChatSend,access=Depends(chat_access)):
        return chat.send(*access,body)

    @app.post("/api/portal/chat/read")
    def chat_read(body:ChatRead,access=Depends(chat_access)):
        return chat.read(*access,body)

    @app.post("/api/conference-bookings/preview-repeat")
    def preview_repeat_bookings(body:RepeatBookings,actor:Principal=Depends(authorize)):
        try:return repeat_preview(body)
        except ValueError:raise HTTPException(422,"Invalid, ambiguous, overlapping or over-capacity booking windows")

    @app.post("/api/conference-bookings/preview-calendar")
    def preview_calendar_bookings(body:CalendarBookingImport,actor:Principal=Depends(authorize)):
        try:return calendar_import_preview(body)
        except ValueError:raise HTTPException(422,"Invalid, ambiguous, overlapping or over-capacity calendar booking windows")

    @app.get("/api/portal/conference-bookings.ics")
    def export_conference_bookings(actor:Principal=Depends(personal)):
        with store.connect() as conn:
            rev,cfg=store.current(conn)
            if not any(e.number==actor.extension for e in cfg.extensions):
                raise HTTPException(404,"Assigned phone extension not found")
            rows=conference_bookings(cfg,actor.extension)
            namespace=conn.execute("SELECT namespace FROM calendar_identity WHERE id=1").fetchone()[0]
            store.audit_event(conn,"conference-calendar-export",rev,actor.username)
        return Response(bookings_calendar(rows,namespace),media_type="text/calendar",
                        headers={"Content-Disposition":'attachment; filename="pbx-conference-bookings.ics"'})

    @app.put("/api/portal/favorites")
    def update_directory_favorite(body:FavoriteChange,actor:Principal=Depends(personal)):
        try:return {"favorites":accounts.update_favorite(actor,body)}
        except ValueError:raise HTTPException(422,"Choose an existing other internal extension")

    def calendar_access(request:Request,actor:Principal=Depends(personal)):
        if not calendar_presence.enabled or request.url.scheme!="https":
            raise HTTPException(403,"Calendar presence requires the enabled HTTPS deployment")
        return actor,request.headers.get("authorization","")

    @app.exception_handler(CalendarDenied)
    async def calendar_denied(_request,exc):
        return JSONResponse({"detail":str(exc)},403)

    @app.exception_handler(CalendarLimited)
    async def calendar_limited(_request,exc):
        return JSONResponse({"detail":str(exc)},429,headers={"Retry-After":"15"})

    @app.get("/api/portal/calendar-presence")
    def calendar_presence_status(access=Depends(calendar_access)):
        return calendar_presence.status(*access)

    @app.get("/api/portal/calendar-presence/directory")
    def calendar_presence_directory(access=Depends(calendar_access)):
        rev,_=store.read()
        return {"revision":rev,"signals":calendar_presence.directory(*access,rev)}

    @app.post("/api/portal/calendar-presence/issue")
    def calendar_presence_issue(body:CalendarConsent,access=Depends(calendar_access)):
        return calendar_presence.issue(*access,body.confirmed)

    @app.post("/api/portal/calendar-presence/revoke")
    def calendar_presence_revoke(access=Depends(calendar_access)):
        return calendar_presence.revoke(*access)

    @app.post("/api/calendar-presence")
    def calendar_presence_publish(body:CalendarSignal,request:Request):
        if not calendar_presence.enabled or request.url.scheme!="https":
            raise HTTPException(403,"Calendar presence requires the enabled HTTPS deployment")
        return calendar_presence.publish(request.headers.get("authorization",""),body)

    @app.put("/api/portal/availability")
    def set_availability(body:AvailabilityChange,actor:Principal=Depends(personal)):
        try:return {"availability":accounts.update_availability(actor,body)}
        except ContactConflict:raise HTTPException(409,"Account or configuration changed; refresh")
        except ValueError:raise HTTPException(422,"Enable directory presence sharing before declaring availability")

    @app.get("/api/portal/contacts")
    def user_contacts(actor:Principal=Depends(personal)):
        try:return {"contacts":accounts.own_contacts(actor)}
        except ContactConflict:raise HTTPException(409,"Account assignment changed")
        except ValueError:raise HTTPException(422,"Contact storage unavailable")

    @app.put("/api/portal/contacts")
    def user_contact_write(body:ContactWrite,actor:Principal=Depends(personal)):
        try:return {"contacts":accounts.write_contact(actor,body)}
        except ContactConflict:raise HTTPException(409,"Contact was changed or removed; refresh first")
        except ValueError:raise HTTPException(422,"Invalid, duplicate or unavailable contact; limit 100")

    @app.post("/api/portal/contacts/remove")
    def user_contact_remove(body:ContactRemove,actor:Principal=Depends(personal)):
        try:return {"contacts":accounts.remove_contact(actor,body)}
        except ContactConflict:raise HTTPException(409,"Contact was changed or removed; refresh first")
        except ValueError:raise HTTPException(422,"Contact storage unavailable")

    @app.post("/api/portal/contacts/import/preview")
    def preview_private_contacts(body:DirectoryImport,request:Request,actor:Principal=Depends(personal)):
        try:return accounts.preview_private_import(actor,request.headers.get("authorization",""),body)
        except ContactConflict:raise HTTPException(409,"Account, session or configuration changed; refresh")
        except ValueError:raise HTTPException(422,"Invalid CSV: unique international numbers, name,number header and up to 100 rows within 64 KiB")

    @app.post("/api/portal/contacts/import/apply")
    def apply_private_contacts(body:PrivateContactImportApply,request:Request,actor:Principal=Depends(personal)):
        try:return accounts.apply_private_import(actor,request.headers.get("authorization",""),body)
        except ContactConflict:raise HTTPException(409,"Session, contacts, configuration or import changed; preview again")
        except ValueError:raise HTTPException(422,"Private import invalid, unconfirmed, unchanged, conflicting or exceeds capacity")

    @app.get("/api/shared-contacts")
    def shared_contact_list(actor:Principal=Depends(authenticated)):
        if actor.role not in ("admin","user"):
            raise HTTPException(403,"Administrator or assigned extension account required")
        try:return {"contacts":accounts.shared_contacts(actor)}
        except ContactConflict:raise HTTPException(409,"Directory access changed")
        except ValueError:raise HTTPException(422,"Shared directory unavailable")

    @app.put("/api/shared-contacts")
    def shared_contact_write(body:ContactWrite,actor:Principal=Depends(authorize)):
        try:return {"contacts":accounts.write_shared_contact(actor,body)}
        except ContactConflict:raise HTTPException(409,"Shared contact was changed or access changed; refresh first")
        except ValueError:raise HTTPException(422,"Invalid, duplicate or unavailable shared contact; limit 500")

    @app.post("/api/shared-contacts/remove")
    def shared_contact_remove(body:ContactRemove,actor:Principal=Depends(authorize)):
        try:return {"contacts":accounts.remove_shared_contact(actor,body)}
        except ContactConflict:raise HTTPException(409,"Shared contact was changed or access changed; refresh first")
        except ValueError:raise HTTPException(422,"Shared directory unavailable")

    @app.post("/api/shared-contacts/import/preview")
    def preview_shared_import(body:DirectoryImport,actor:Principal=Depends(authorize)):
        try:return accounts.preview_directory_import(actor,body)
        except ContactConflict:raise HTTPException(409,"Directory access changed")
        except ValueError:raise HTTPException(422,"Invalid CSV: use name,number header, unique international numbers and up to 500 contacts within 64 KiB")

    @app.post("/api/shared-contacts/import/apply")
    def apply_shared_import(body:DirectoryImportApply,actor:Principal=Depends(authorize)):
        try:return accounts.apply_directory_import(actor,body)
        except ContactConflict:raise HTTPException(409,"Directory or import changed; preview again")
        except ValueError:raise HTTPException(422,"Import invalid, unchanged, conflicting or exceeds directory capacity")

    def webphone_binding(request: Request, actor: Principal, current=None):
        if request.url.scheme!="https" or network.sip_security!="wss-dtls":
            raise HTTPException(403,"Browser calling requires the private HTTPS WebRTC deployment")
        rev,cfg=store.read() if current is None else current
        phone=next((e for e in cfg.extensions if e.number==actor.extension),None)
        if phone is None:
            raise HTTPException(404,"Assigned extension not found")
        if phone.device_transport=="desk-tls":
            raise HTTPException(403,"This extension is assigned to a TLS desk phone")
        try:
            snapshot=json.loads((store.generated/"current"/"revision.json").read_text())
        except (OSError,ValueError):
            snapshot={}
        if snapshot.get("revision")!=rev or snapshot.get("network")!=network.model_dump():
            raise HTTPException(409,"Generate the current WebRTC configuration and restart the engine first")
        # A newly generated paid-call policy is not yet the running dialplan.
        # Require recent, exact startup identity in the experimental mixed
        # deployment, including lease renewals, without changing the default
        # internal-only direct/relay workflow.
        if (network.allow_secure_carriers or network.allow_desk_tls) and deployment_status(
            telemetry_path,store.generated,rev,network.model_dump())["status"]!="startup-matched":
            raise HTTPException(409,"Apply the current mixed encrypted configuration and confirm engine startup before connecting")
        # Saved policy only: Asterisk still decides whether the actual dialog
        # has transfer/parking bridge permissions. Forwarded destinations and
        # service dialogs are deliberately omitted from quick-code controls.
        mailboxes={m.extension for m in cfg.mailboxes}
        direct=sorted(e.number for e in cfg.extensions if e.number!=phone.number and e.forward_mode=="off"
                      and not e.do_not_disturb and e.number not in mailboxes)
        lot=next(((base,l) for base,l in cfg.parking_map().items() if phone.number in l.members),None)
        parking_slots=[str(n) for n in range(lot[0]+1,lot[0]+11)] if lot else []
        parking_targets=sorted(e.number for e in cfg.extensions if lot and not phone.internal_transfer
                               and e.number in lot[1].members and e.number in direct and not e.internal_transfer)
        external=sorted({form for r in cfg.outbound if r.extension==phone.number and r.mode!="disabled"
                         and (r.number_format!="international-e164" or cfg.outbound_admission.international_enabled)
                         for form in r.dial_forms()}) if network.allow_secure_carriers else []
        features={"external_dial_numbers":external,"native_refer_targets":sorted(e.number for e in cfg.extensions if e.number!=phone.number) if phone.native_refer else [],
                  "dtmf_transfer":phone.internal_transfer,
                  "dtmf_transfer_targets":direct if phone.internal_transfer else [],
                  "parking_slots":parking_slots,"parking_targets":parking_targets,
                  "pickup":bool(phone.pickup_group)}
        return {"extension":actor.extension,"aor":f"sip:{actor.extension}@{network.external_host}",
                "sip_domain":network.external_host,"wss_url":f"wss://{network.external_host}:{network.sip_port}/ws",
                "media_security":"DTLS-SRTP","generated_revision":rev,
                "ice_transport_policy":"relay" if network.turn_relay_only else "all","call_features":features}

    @app.get("/api/portal/webphone")
    def webphone_profile(request: Request, actor: Principal = Depends(personal)):
        binding=webphone_binding(request,actor)
        ice=ice_profile(network.turn_url,turn_secret,actor.extension,network.turn_relay_only) if turn_secret is not None else {
            "ice_servers":[],"ice_transport_policy":"all","turn_expires_at":None}
        return {**binding,**ice}

    @app.get("/api/portal/webphone/lease")
    def webphone_lease(request: Request, actor: Principal=Depends(read_only_actor)):
        # No credentials are issued and idle expiry is not extended by a
        # background permission check. Local recovery and other roles cannot
        # authenticate as an assigned webphone user.
        if actor.recovery or needs_mfa(actor) or actor.role!="user":
            raise HTTPException(403,"Assigned extension account required")
        return webphone_binding(request,actor)

    @app.get("/api/portal/switchboard")
    def receptionist_switchboard(request:Request,actor:Principal=Depends(read_only_actor),authorization:str=Header(default="")):
        # Background refresh must not keep a session alive. Return only the
        # existing consented directory metadata and assigned phone policy.
        if actor.recovery or needs_mfa(actor) or actor.role!="user" or request.url.scheme!="https":
            raise HTTPException(403,"Assigned extension HTTPS account required")
        rev,cfg=store.read()
        if not any(e.number==actor.extension for e in cfg.extensions):
            raise HTTPException(404,"Assigned phone extension not found")
        directory=directory_snapshot(actor,rev,cfg,True,authorization)
        features=None
        try:features=webphone_binding(request,actor,(rev,cfg))["call_features"]
        except HTTPException as exc:
            if exc.status_code not in (403,409):raise
        parking=parking_status_report(store,telemetry_path.with_name("parking-status.json"),rev,cfg,actor.extension)
        # Discard snapshots spanning configuration or account/session changes.
        if store.read()[0]!=rev or resolve_actor(authorization,touch=False)!=actor:
            raise HTTPException(409,"Account or configuration changed; refresh")
        return {"revision":rev,"extension":actor.extension,"directory":directory,
                "calendar_presence_enabled":calendar_presence.enabled,
                "phone_ready":features is not None,"call_features":features,"parking":parking}

    def journal_actor(request:Request,actor:Principal=Depends(read_only_actor)):
        if actor.recovery or needs_mfa(actor) or actor.role!="user" or request.url.scheme!="https":
            raise HTTPException(403,"Assigned extension HTTPS account required")
        return actor

    @app.get("/api/portal/webphone/history")
    def own_browser_history(request:Request,actor:Principal=Depends(journal_actor),authorization:str=Header(default="")):
        return browser_journal.read(actor,authorization)

    @app.put("/api/portal/webphone/history")
    def change_browser_history(body:JournalChange,request:Request,actor:Principal=Depends(journal_actor),authorization:str=Header(default="")):
        if body.action=="enable":webphone_binding(request,actor)
        return browser_journal.change(actor,authorization,body)

    @app.post("/api/portal/webphone/history")
    def append_browser_history(body:JournalRecord,request:Request,actor:Principal=Depends(journal_actor),authorization:str=Header(default="")):
        binding=webphone_binding(request,actor)
        if binding["generated_revision"]!=body.revision:
            raise JournalConflict("Phone configuration changed")
        return browser_journal.record(actor,authorization,body)

    @app.exception_handler(JournalConflict)
    async def browser_history_conflict(_request,exc):
        return JSONResponse({"detail":str(exc)},409,headers={"Cache-Control":"no-store"})

    @app.exception_handler(JournalUnavailable)
    async def browser_history_unavailable(_request,exc):
        return JSONResponse({"detail":str(exc)},503,headers={"Cache-Control":"no-store"})

    def own_web_mailbox(actor):
        _,cfg=store.read()
        if not any(m.extension==actor.extension and m.web_access for m in cfg.mailboxes):
            raise HTTPException(403,"Web voicemail is not enabled for your extension")
        return actor.extension

    @app.get("/api/portal/voicemail")
    def personal_voicemail(actor: Principal = Depends(personal)):
        extension=own_web_mailbox(actor)
        result=voice_mailbox(voice_path,extension)
        rev,cfg=store.read()
        return {"status":result["status"],"can_manage":voice_manage_ready(store,telemetry_path.with_name("voicemail-actions.json"),extension,rev,cfg) is not None,"messages":[{k:v for k,v in m.items() if k not in ("audio_sha256","bytes")} for m in result["messages"]]}

    @app.post("/api/portal/voicemail/actions")
    def voicemail_action(body:VoiceAction,actor:Principal=Depends(personal)):
        own_web_mailbox(actor)
        try:return voice_manage_enqueue(store,telemetry_path.with_name("voicemail-actions.json"),voice_path,actor,body)
        except FileNotFoundError:raise HTTPException(404,"Message not available")
        except (ValueError,OSError):raise HTTPException(422,"Mailbox operation not permitted")

    @app.get("/api/portal/voicemail/actions/{identifier}")
    def voicemail_action_status(identifier:str,actor:Principal=Depends(personal)):
        own_web_mailbox(actor)
        try:return voice_manage_receipt(store,telemetry_path.with_name("voicemail-actions.json"),actor,identifier)
        except FileNotFoundError:raise HTTPException(404,"Mailbox operation not available")

    @app.get("/api/portal/voicemail/{identifier}")
    def personal_voicemail_audio(identifier: str, actor: Principal = Depends(personal)):
        extension=own_web_mailbox(actor)
        try:
            data=voice_audio(voice_path,extension,identifier)
        except FileNotFoundError:raise HTTPException(404,"Voicemail message not available")
        except (ValueError,OSError):raise HTTPException(422,"Unreadable voicemail message")
        return Response(data,media_type="audio/wav")

    @app.put("/api/portal")
    def save_portal(body: PortalChange, request:Request, actor: Principal = Depends(personal)):
        try:
            store.update_portal(actor,body)
        except (ValueError,ValidationError):
            raise HTTPException(422,"Invalid forwarding, ring time or extension assignment")
        return portal_state(actor,request.url.scheme=="https",request.headers.get("authorization",""))

    @app.get("/readyz")
    def ready():
        store.read()
        return {"ready":True}

    @app.post("/api/emergency-readiness",dependencies=[Depends(authorize)])
    def emergency_readiness(body:EmergencyReview):
        revision,cfg=store.read()
        try:result=emergency_review(cfg,revision,body)
        except ValueError as exc:raise HTTPException(409,str(exc))
        return JSONResponse(result,headers={"Cache-Control":"no-store"})

    @app.get("/api/state", dependencies=[Depends(authorize)])
    def get_state(): return state()

    @app.post("/api/holidays/preview",dependencies=[Depends(authorize)])
    def holiday_preview(body:HolidayPreview):
        try:return preview_calendar(body)
        except ValueError as e:raise HTTPException(422,str(e)) from None

    @app.post("/api/prompts")
    def add_prompt(body: GreetingUpload, actor: Principal = Depends(authorize)):
        try:
            identifier = store.upload_prompt(body.label, body.data,actor.username)
        except ValueError:
            raise HTTPException(422, "Invalid WAV (mono 8 kHz 16-bit PCM, max 60 seconds), or greeting library full")
        return {"identifier": identifier, "prompts": store.prompt_list()}

    @app.post("/api/prompts/speech-preview")
    def speech_preview(body:SpeechPreview,actor:Principal=Depends(authorize)):
        try:wav=synthesize(body)
        except SpeechBusy:raise HTTPException(429,"Speech generation is busy; retry shortly")
        except SpeechUnavailable:raise HTTPException(503,"Local speech synthesizer unavailable")
        except ValueError:raise HTTPException(422,"Speech preview must be valid and at most 60 seconds")
        with store.connect() as conn:
            store.begin_write(conn)
            rev,_=store.current(conn)
            store.audit_event(conn,"greeting-speech-preview",rev,actor.username,body.voice)
        return Response(wav,media_type="audio/wav")

    @app.get("/api/prompts/{identifier}")
    def preview_prompt(identifier: str, actor: Principal = Depends(authorize)):
        try:
            matches(identifier,r"custom-[a-f0-9]{64}","greeting identifier")
            wav=store.read_prompt(identifier)
        except FileNotFoundError:
            raise HTTPException(404,"Greeting not found")
        except (ValueError,OSError):
            raise HTTPException(422,"Invalid or unreadable greeting")
        return Response(wav,media_type="audio/wav")

    @app.post("/api/prompts/remove")
    def remove_prompt(body: GreetingRemoval, actor: Principal = Depends(authorize)):
        try:
            deleted=store.remove_prompt(body.identifier,body.revision,actor.username)
        except FileNotFoundError:
            raise HTTPException(404,"Greeting not found")
        return {"prompts":store.prompt_list(),"file_removed":deleted}

    @app.get("/api/live-calls")
    def live_call_list(actor: Principal=Depends(monitor)):
        return {**live_calls_available(store,telemetry_path.with_name("live-calls.json")),"can_control":actor.role=="admin"}

    @app.post("/api/live-calls/disconnect")
    def live_call_disconnect(body: Disconnect,actor: Principal=Depends(authorize)):
        try:return live_calls_enqueue(store,telemetry_path.with_name("live-calls.json"),body,actor.username)
        except (ValueError,OSError):raise HTTPException(422,"Live call operation unavailable or not permitted")

    @app.get("/api/live-calls/receipts/{identifier}")
    def live_call_receipt(identifier:str,actor: Principal=Depends(authorize)):
        try:return live_calls_receipt(store,telemetry_path.with_name("live-calls.json"),identifier)
        except FileNotFoundError:raise HTTPException(404,"Live call operation not available")

    @app.get("/api/conferences/live")
    def conference_state(actor: Principal=Depends(monitor)):
        return {**conference_available(store,telemetry_path.with_name("conferences.json"),include_participants=actor.role=="admin"),"can_control":actor.role=="admin"}

    @app.post("/api/conferences/actions")
    def conference_action(body: ConferenceAction,actor: Principal=Depends(authorize)):
        try:return conference_enqueue(store,telemetry_path.with_name("conferences.json"),body,actor.username)
        except (ValueError,OSError):raise HTTPException(422,"Conference operation unavailable or not permitted")

    @app.get("/api/conferences/actions/{identifier}")
    def conference_action_status(identifier:str,actor: Principal=Depends(authorize)):
        try:return conference_receipt(store,telemetry_path.with_name("conferences.json"),identifier)
        except FileNotFoundError:raise HTTPException(404,"Conference operation not available")

    @app.get("/api/operations/queue-board")
    def operations_board(actor: Principal=Depends(read_only_actor),authorization:str=Header(default="")):
        if needs_mfa(actor) or actor.role not in ("admin","operator"):
            raise HTTPException(403,"Operations permission required")
        # Two independently observed reports. Never merge mismatched revisions
        # or claim the wallboard and membership readings were simultaneous.
        rev,_=store.read()
        snapshot=(store.generated/"current").resolve()
        wall=queue_wallboard_report(store,telemetry_path.with_name("queue-wallboard.json"))
        members=supervisor_available(store,telemetry_path.with_name("supervisor.json"))
        if wall["revision"]!=rev or members["revision"]!=rev or store.read()[0]!=rev or (store.generated/"current").resolve()!=snapshot or resolve_actor(authorization,touch=False)!=actor:
            raise HTTPException(409,"Queue configuration changed; refresh")
        return {"revision":rev,"wallboard":wall,"membership":members,"can_control":actor.role=="admin"}

    @app.get("/api/supervisor")
    def supervisor_state(actor: Principal=Depends(monitor)):
        # Preserve the established endpoint's public schema. The new board
        # has a distinct disabled state and independent observation timestamp.
        result=supervisor_available(store,telemetry_path.with_name("supervisor.json"))
        return {"revision":result["revision"],"status":"ready" if result["status"]=="ready" else "unavailable",
                "agents":result["agents"],"can_control":actor.role=="admin"}

    @app.post("/api/supervisor/actions")
    def supervisor_action(body: QueueAction,actor: Principal=Depends(authorize)):
        try:return supervisor_enqueue(store,telemetry_path.with_name("supervisor.json"),body,actor.username)
        except (ValueError,OSError):raise HTTPException(422,"Queue operation unavailable or not permitted")

    @app.get("/api/supervisor/actions/{identifier}")
    def supervisor_action_status(identifier:str,actor: Principal=Depends(read_only_actor)):
        if needs_mfa(actor) or actor.role!="admin":
            raise HTTPException(403,"Administrator permission required")
        try:return supervisor_receipt(store,telemetry_path.with_name("supervisor.json"),identifier)
        except FileNotFoundError:raise HTTPException(404,"Queue operation not available")

    @app.get("/api/queue-wallboard", dependencies=[Depends(monitor)])
    def queue_wallboard():
        return JSONResponse(queue_wallboard_report(store,telemetry_path.with_name("queue-wallboard.json")),
                            headers={"Cache-Control":"no-store"})

    @app.get("/api/queue-report", dependencies=[Depends(monitor)])
    def queue_statistics():
        report=queue_report(telemetry_path.with_name("queues.json"))
        _,configuration=store.read()
        allowed={(q.number,n) for q in configuration.queues if q.agent_statistics for n in q.members}
        report["agents"]=[row for row in report["agents"] if (row["queue"],row["agent"]) in allowed]
        return report

    def queue_history_query(queue: str=Query("",max_length=4), date_from:date|None=None, date_to:date|None=None):
        if queue:
            try:extension_number(queue)
            except ValueError:raise HTTPException(422,"Invalid queue number")
        if date_from and date_to and date_from>date_to:raise HTTPException(422,"Start date must not follow end date")
        _,configuration=store.read()
        policy={q.number:(q.members if q.agent_statistics else []) for q in configuration.queues if q.historical_statistics}
        return queue_history_report(telemetry_path.with_name("queue-history.json"),policy,queue,date_from,date_to)

    @app.get("/api/queue-history", dependencies=[Depends(monitor)])
    def queue_history(result:dict=Depends(queue_history_query)):
        return result

    @app.get("/api/queue-history/export")
    def queue_history_export(actor:Principal=Depends(monitor), result:dict=Depends(queue_history_query)):
        try:content=queue_history_csv(result)
        except ValueError as exc:raise HTTPException(409,str(exc))
        with store.connect() as c:
            store.begin_write(c)
            rev,_=store.current(c)
            store.audit_event(c,"queue-history-export",rev,actor.username)
        return Response(content,media_type="text/csv",headers={
            "Content-Disposition":'attachment; filename="pbx-queue-history.csv"',
            "Cache-Control":"no-store"})

    @app.get("/api/queue-history/period-export")
    def queue_period_export(actor:Principal=Depends(monitor), result:dict=Depends(queue_history_query)):
        try:content=queue_period_csv(result)
        except ValueError as exc:raise HTTPException(409,str(exc))
        with store.connect() as c:
            store.begin_write(c)
            rev,_=store.current(c)
            store.audit_event(c,"queue-period-export",rev,actor.username)
        return Response(content,media_type="text/csv",headers={
            "Content-Disposition":'attachment; filename="pbx-queue-period.csv"',
            "Cache-Control":"no-store"})

    def queue_hourly_query(queue: str=Query(...,min_length=3,max_length=4), date_from:date|None=None,date_to:date|None=None):
        try:extension_number(queue)
        except ValueError:raise HTTPException(422,"Invalid queue number")
        if date_from and date_to and date_from>date_to:raise HTTPException(422,"Start date must not follow end date")
        _,configuration=store.read()
        policy={q.number for q in configuration.queues if q.historical_statistics}
        return queue_hourly_report(telemetry_path.with_name("queue-hourly.json"),policy,queue,date_from,date_to)

    @app.get("/api/queue-hourly",dependencies=[Depends(monitor)])
    def queue_hourly(result:dict=Depends(queue_hourly_query)):
        return JSONResponse(result,headers={"Cache-Control":"no-store"})

    @app.get("/api/queue-hourly/export")
    def queue_hourly_export(actor:Principal=Depends(monitor),result:dict=Depends(queue_hourly_query)):
        try:content=queue_hourly_csv(result)
        except ValueError as exc:raise HTTPException(409,str(exc))
        with store.connect() as c:
            store.begin_write(c)
            rev,_=store.current(c)
            store.audit_event(c,"queue-hourly-export",rev,actor.username,result["queue"])
        return Response(content,media_type="text/csv",headers={
            "Content-Disposition":'attachment; filename="pbx-queue-hourly.csv"',
            "Cache-Control":"no-store"})

    def queue_cohort_query(queue: str=Query("",max_length=4)):
        if queue:
            try:extension_number(queue)
            except ValueError:raise HTTPException(422,"Invalid queue number")
        _,configuration=store.read()
        policy={q.number for q in configuration.queues if q.historical_statistics}
        return queue_cohort_report(telemetry_path.with_name("queue-cohort.json"),policy,queue)

    @app.get("/api/queue-cohort",dependencies=[Depends(monitor)])
    def queue_cohort(result:dict=Depends(queue_cohort_query)):
        return JSONResponse(result,headers={"Cache-Control":"no-store"})

    @app.get("/api/queue-cohort/export")
    def queue_cohort_export(actor:Principal=Depends(monitor),result:dict=Depends(queue_cohort_query)):
        try:content=queue_cohort_csv(result)
        except ValueError as exc:raise HTTPException(409,str(exc))
        with store.connect() as c:
            store.begin_write(c)
            rev,_=store.current(c)
            store.audit_event(c,"queue-cohort-export",rev,actor.username,result["queue"] or "all")
        return Response(content,media_type="text/csv",headers={
            "Content-Disposition":'attachment; filename="pbx-queue-cohort.csv"',
            "Cache-Control":"no-store"})

    def queue_staffing_query(queue: str=Query("",max_length=4)):
        if queue:
            try:extension_number(queue)
            except ValueError:raise HTTPException(422,"Invalid queue number")
        _,configuration=store.read()
        policy={q.number:q.members for q in configuration.queues if q.historical_statistics and q.agent_statistics}
        return queue_staffing_report(telemetry_path.with_name("queue-staffing.json"),policy,queue)

    @app.get("/api/queue-staffing",dependencies=[Depends(monitor)])
    def queue_staffing(result:dict=Depends(queue_staffing_query)):
        return JSONResponse(result,headers={"Cache-Control":"no-store"})

    @app.get("/api/queue-staffing/export")
    def queue_staffing_export(actor:Principal=Depends(monitor),result:dict=Depends(queue_staffing_query)):
        try:content=queue_staffing_csv(result)
        except ValueError as exc:raise HTTPException(409,str(exc))
        with store.connect() as c:
            store.begin_write(c)
            rev,_=store.current(c)
            store.audit_event(c,"queue-staffing-export",rev,actor.username,result["queue"] or "all")
        return Response(content,media_type="text/csv",headers={
            "Content-Disposition":'attachment; filename="pbx-queue-staffing.csv"',
            "Cache-Control":"no-store"})

    @app.get("/api/engine", dependencies=[Depends(monitor)])
    def engine():
        return engine_status(telemetry_path)

    @app.get("/api/dashboard")
    def dashboard(actor: Principal=Depends(read_only_actor)):
        if needs_mfa(actor) or actor.role not in ("admin","operator"):
            raise HTTPException(403,"Operations permission required")
        revision,_=store.read()
        report=engine_status(telemetry_path)
        return {**dashboard_summary(report),
                "deployment":deployment_status(telemetry_path,store.generated,revision,network.model_dump())}

    @app.get("/api/deployment",dependencies=[Depends(monitor)])
    def deployment():
        revision,_=store.read()
        return deployment_status(telemetry_path,store.generated,revision,network.model_dump())

    @app.get("/api/audit", dependencies=[Depends(authorize)])
    def audit():
        return {"events": store.audit_log()}

    @app.post("/api/rollback")
    def rollback(body: Rollback, actor: Principal = Depends(authorize)):
        try:
            store.restore_previous(body.revision, body.previous_revision,actor.username)
        except ValueError:
            raise HTTPException(422,"Recovery point is incompatible with current account assignments or greetings")
        return state()

    def call_query(source: str = Query("",max_length=100),
                   destination: str = Query("",max_length=100),
                   disposition: str = Query("",max_length=50),
                   date_from: date | None = None, date_to: date | None = None):
        if date_from and date_to and date_from>date_to:
            raise HTTPException(422,"Start date must not follow end date")
        return filter_calls(recent_calls(cdr_path),source,destination,disposition,date_from,date_to)

    def archive_filters(source: str = Query("",max_length=100),
                        destination: str = Query("",max_length=100),
                        disposition: str = Query("",max_length=50),
                        date_from:date|None=None,date_to:date|None=None):
        if date_from and date_to and date_from>date_to:raise HTTPException(422,"Start date must not follow end date")
        return {"source":source,"destination":destination,"disposition":disposition,"date_from":date_from,"date_to":date_to}

    @app.get("/api/call-archive",dependencies=[Depends(monitor)])
    def historical_calls(filters:dict=Depends(archive_filters),before:int|None=Query(None,ge=1,le=9223372036854775807)):
        if not call_archive:return {"enabled":False}
        try:return call_archive.query(**filters,before=before)
        except ArchiveUnavailable:raise HTTPException(503,"Historical archive unavailable") from None

    @app.get("/api/call-archive/export")
    def historical_export(filters:dict=Depends(archive_filters),actor:Principal=Depends(monitor)):
        if not call_archive:raise HTTPException(403,"Historical archive disabled")
        try:csv,truncated=call_archive.export(**filters)
        except ArchiveUnavailable:raise HTTPException(503,"Historical archive unavailable") from None
        with store.connect() as c:
            store.begin_write(c)
            rev,_=store.current(c)
            store.audit_event(c,"call-archive-export",rev,actor.username,"truncated" if truncated else "")
        return Response(csv,media_type="text/csv",headers={"Content-Disposition":'attachment; filename="pbx-call-archive.csv"',"X-PBX-Truncated":"1" if truncated else "0"})

    @app.get("/api/recordings",dependencies=[Depends(authorize)])
    def list_recordings():
        result=recording_list(voice_path/"recordings")
        return {**result,**recording_control_status(store,telemetry_path.with_name("recording-control.json")),"recordings":[{k:v for k,v in r.items() if k!="sha256"} for r in result["recordings"]]}

    @app.get("/api/recordings/{identifier}")
    def get_recording(identifier: str, download: bool=False, actor: Principal=Depends(authorize)):
        try:
            data=recording_audio(voice_path/"recordings",identifier)
        except FileNotFoundError:
            raise HTTPException(404,"Recording not available")
        except (OSError,ValueError):
            raise HTTPException(422,"Unreadable recording")
        # Never expose the spool path or audio in the activity history.
        with store.connect() as conn:
            store.begin_write(conn)
            rev,_=store.current(conn)
            store.audit_event(conn,"recording-export" if download else "recording-access",rev,actor.username,identifier)
        headers={"Content-Disposition":f'attachment; filename="pbx-recording-{identifier}.wav"'} if download else {}
        return Response(data,media_type="audio/wav",headers=headers)

    @app.post("/api/recording-control/delete")
    def delete_recording(body: DeleteRecording,actor: Principal=Depends(authorize)):
        try:return recording_delete(store,telemetry_path.with_name("recording-control.json"),voice_path/"recordings",body,actor.username)
        except FileNotFoundError:raise HTTPException(404,"Recording not available")
        except (OSError,ValueError):raise HTTPException(422,"Unreadable recording or request")

    @app.get("/api/recording-control/receipts/{identifier}")
    def delete_recording_receipt(identifier:str,actor: Principal=Depends(authorize)):
        try:return recording_delete_receipt(store,telemetry_path.with_name("recording-control.json"),identifier)
        except FileNotFoundError:raise HTTPException(404,"Recording deletion receipt not available")

    @app.get("/api/calls", dependencies=[Depends(monitor)])
    def calls(result: dict = Depends(call_query)):
        return result

    @app.get("/api/calls/export")
    def calls_export(actor: Principal = Depends(monitor), result: dict = Depends(call_query)):
        if result["status"]=="unavailable":
            raise HTTPException(503,"Call history unavailable")
        with store.connect() as conn:
            store.begin_write(conn)
            rev,_=store.current(conn)
            store.audit_event(conn,"call-history-export",rev,actor.username)
        return Response(csv_report(result["records"]),media_type="text/csv",
                        headers={"Content-Disposition":'attachment; filename="pbx-recent-calls.csv"'})

    @app.put("/api/state")
    def save(body: Change, actor: Principal = Depends(authorize)):
        try:validate_carrier_security(body.config,network)
        except ValueError as exc:raise HTTPException(422,str(exc))
        try:
            store.save(body.revision, body.config,actor.username)
        except (ValueError, ValidationError):
            raise HTTPException(422, "Missing or invalid credentials or configuration")
        return state()

    @app.post("/api/extensions/import/preview",dependencies=[Depends(authorize)])
    def preview_extension_import(body: ExtensionImport):
        try: rows=store.preview_import(body.revision,body.csv)
        except ValueError as exc:raise HTTPException(422,str(exc))
        return {"revision":body.revision,"extensions":rows}

    @app.post("/api/extensions/import")
    def import_extensions(body: ExtensionImport,actor: Principal=Depends(authorize)):
        try: revision,credentials=store.import_extensions(body.revision,body.csv,actor.username)
        except ValueError as exc:raise HTTPException(422,str(exc))
        return {"revision":revision,"credentials":credentials,"status":"draft-imported"}

    @app.post("/api/generate")
    def generate(body: Generate, actor: Principal = Depends(authorize)):
        try:validate_carrier_security(store.read()[1],network)
        except ValueError as exc:raise HTTPException(422,str(exc))
        try:
            store.generate(body.revision, network,actor.username)
        except ValueError:
            raise HTTPException(422, "Configuration or referenced greeting is invalid")
        return state()

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


def from_env():
    os.umask(0o077)
    store = Store(Path(os.environ.get("PBX_STATE_DIR", "/state")),
                  Path(os.environ.get("PBX_GENERATED_DIR", "/generated")))
    return app_from_store_env(store)


def from_postgres_core_lab_env():
    """Only the explicitly selected disposable PostgreSQL Compose lab."""
    from postgres_core_lab import PostgresCoreRuntimeLabStore
    os.umask(0o077)
    if os.environ.get("PBX_POSTGRES_CORE_LAB")!="1":
        raise RuntimeError("Explicit disposable PostgreSQL core lab selection required")
    # No live external infrastructure in this lab; do not silently downgrade.
    if any(os.environ.get(key,"0")!="0" for key in
           ("PBX_OIDC","PBX_SECURE_CARRIERS","PBX_WEBRTC_DESK_TLS","PBX_SCHEDULED_BACKUP","PBX_CDR_ARCHIVE","PBX_INBOX")):
        raise RuntimeError("External or recovery service not supported by the PostgreSQL core lab")
    if os.environ.get("PBX_MESSAGING_MODE","disabled") not in ("disabled","preview") or os.environ.get("PBX_TURN_URL"):
        raise RuntimeError("Live provider or public media services not supported by the PostgreSQL core lab")
    if os.environ.get("PBX_STATE_DIR","/state")!="/state" or os.environ.get("PBX_GENERATED_DIR","/generated")!="/generated":
        raise RuntimeError("Use only the dedicated lab volumes")
    return app_from_store_env(PostgresCoreRuntimeLabStore(Path("/state"),Path("/generated")))


def app_from_store_env(store):
    relay_only=os.environ.get("PBX_TURN_RELAY_ONLY","0")
    secure_carriers=os.environ.get("PBX_SECURE_CARRIERS","0")
    desk_tls=os.environ.get("PBX_WEBRTC_DESK_TLS","0")
    if any(flag not in ("0","1") for flag in (relay_only,secure_carriers,desk_tls)):
        raise RuntimeError("PBX_TURN_RELAY_ONLY, PBX_SECURE_CARRIERS and PBX_WEBRTC_DESK_TLS must be 0 or 1")
    net = Network(external_host=os.environ.get("PBX_EXTERNAL_HOST", ""),
                  sip_port=int(os.environ.get("PBX_SIP_PORT", "5060")),
                  sip_security=os.environ.get("PBX_SIP_SECURITY","udp"),
                  allow_secure_carriers=secure_carriers=="1",
                  allow_desk_tls=desk_tls=="1",
                  carrier_external_host=os.environ.get("PBX_CARRIER_EXTERNAL_HOST",""),
                  docker_subnet=os.environ.get("PBX_DOCKER_SUBNET", "172.29.88.0/24"),
                  remote_phone_ip=os.environ.get("PBX_REMOTE_PHONE_IP",""),
                  ice_container_ip=os.environ.get("PBX_ICE_CONTAINER_IP",""),
                  ice_media_ip=os.environ.get("PBX_ICE_MEDIA_IP",""),
                  turn_url=os.environ.get("PBX_TURN_URL",""),
                  turn_relay_only=relay_only=="1")
    turn_secret=read_turn_secret(Path("/run/pbx-turn/shared-secret")) if net.turn_url else None
    schedule=None
    if os.environ.get("PBX_SCHEDULED_BACKUP","")=="1":
        schedule=ScheduledBackup(Path("/scheduled-backups"),Path("/run/pbx-backup/passphrase"),
                                 int(os.environ.get("PBX_BACKUP_INTERVAL_HOURS","24")),
                                 int(os.environ.get("PBX_BACKUP_RETAIN","14")))
    messages=None
    mode=os.environ.get("PBX_MESSAGING_MODE","disabled")
    history=os.environ.get("PBX_MESSAGING_HISTORY","0")
    if history not in ("0","1") or (history=="1" and mode=="disabled"):
        raise RuntimeError("Messaging history requires enabled messaging and a 0 or 1 flag")
    delivery_receipts=os.environ.get("PBX_DLR","0")
    delivery_callback=os.environ.get("PBX_DLR_CALLBACK_URL","")
    if delivery_receipts not in ("0","1") or (delivery_receipts=="1" and mode=="disabled") or (delivery_callback and delivery_receipts!="1"):
        raise RuntimeError("Delivery receipt configuration requires enabled messaging and explicit overlay")
    if mode!="disabled":
        messages=Messaging(store,mode,os.environ.get("PBX_MESSAGING_SENDER",""),
                           os.environ.get("PBX_MESSAGING_RECIPIENTS","").split(","),
                           tuple(filter(None,os.environ.get("PBX_MESSAGING_MEDIA","").split("|"))),
                           Path("/run/pbx-messaging/token"),int(os.environ.get("PBX_MESSAGING_DAILY_LIMIT","5")),history=history=="1",additional_lines=os.environ.get("PBX_MESSAGING_ADDITIONAL_LINES") or "{}",delivery_callback=delivery_callback)
    personal_messaging_enabled=os.environ.get("PBX_PERSONAL_MESSAGING","0")
    if personal_messaging_enabled not in ("0","1"):raise RuntimeError("PBX_PERSONAL_MESSAGING must be 0 or 1")
    chat_enabled=os.environ.get("PBX_INTERNAL_CHAT","0")
    if chat_enabled not in ("0","1"):raise RuntimeError("PBX_INTERNAL_CHAT must be 0 or 1")
    fleet_enabled=os.environ.get("PBX_BRANCH_FLEET","0")
    if fleet_enabled not in ("0","1"):raise RuntimeError("PBX_BRANCH_FLEET must be 0 or 1")
    delivery_enabled=os.environ.get("PBX_BRANCH_DELIVERY","0")
    if delivery_enabled not in ("0","1"):raise RuntimeError("PBX_BRANCH_DELIVERY must be 0 or 1")
    calendar_enabled=os.environ.get("PBX_CALENDAR_PRESENCE","0")
    if calendar_enabled not in ("0","1"):raise RuntimeError("PBX_CALENDAR_PRESENCE must be 0 or 1")
    oidc_enabled=os.environ.get("PBX_OIDC","0")
    if oidc_enabled not in ("0","1"):raise RuntimeError("PBX_OIDC must be 0 or 1")
    oidc_config=read_oidc_config(Path("/run/pbx-oidc/config.json")) if oidc_enabled=="1" else None
    oidc_secret=read_oidc_secret(Path("/run/pbx-oidc/secret")) if oidc_enabled=="1" else None
    archive=select_archive(store.directory,Path("/cdr/Master.csv"),
                           os.environ.get("PBX_CDR_ARCHIVE","0"),os.environ.get("PBX_CDR_ARCHIVE_BACKEND","sqlite"),
                           os.environ.get("PBX_CDR_ARCHIVE_DAYS","90"),os.environ.get("PBX_CDR_ARCHIVE_MAX_ROWS","100000"))
    return create_app(store, os.environ["PBX_ADMIN_TOKEN"], net, mfa_policy=os.environ.get("PBX_MFA_POLICY","optional"),scheduled_backup=schedule,messaging=messages,call_archive=archive,
                      inbox_path=Path("/inbox/messages.sqlite3") if os.environ.get("PBX_INBOX")=="1" else None,turn_secret=turn_secret,oidc_config=oidc_config,oidc_secret=oidc_secret,internal_chat_enabled=chat_enabled=="1",personal_messaging_enabled=personal_messaging_enabled=="1",calendar_presence_enabled=calendar_enabled=="1",branch_fleet_enabled=fleet_enabled=="1",branch_delivery_enabled=delivery_enabled=="1",delivery_receipts_path=Path("/delivery-receipts/observations.sqlite3") if delivery_receipts=="1" else None)
