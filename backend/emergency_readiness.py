"""Offline US fixed-location Voxtelesys E911 inventory review, never activation.

Operator-reported evidence is not carrier or emergency-service verification.
No addresses, credentials, live provider requests, route rendering or calls.
"""
from datetime import date,datetime,timezone,timedelta
import re
from typing import Literal
from pydantic import Field,field_validator,model_validator
from config import StrictModel,extension_number

MAX_AGE_DAYS=30  # Local review policy, not a regulatory requirement.


def nanp_e164(value):
    if not isinstance(value,str):raise ValueError("Invalid callback number")
    if re.fullmatch(r"[2-9][0-9]{2}[2-9][0-9]{6}",value):return "+1"+value
    if re.fullmatch(r"1[2-9][0-9]{2}[2-9][0-9]{6}",value):return "+"+value
    if re.fullmatch(r"\+1[2-9][0-9]{2}[2-9][0-9]{6}",value):return value
    raise ValueError("US NANP callback number required")


class LocationReview(StrictModel):
    extension:str
    endpoint:Literal["fixed","nomadic","unknown"]
    trunk:str=Field(default="",max_length=24)
    callback_did:str=""
    callback_extension:str=""
    location_ref:str=Field(default="",pattern=r"^[A-Za-z0-9_-]{0,64}$")
    carrier_case_ref:str=Field(default="",pattern=r"^[A-Za-z0-9_-]{0,64}$")
    reviewed_on:date|None=None
    address_reviewed:bool=False
    callback_reviewed:bool=False
    notification_reviewed:bool=False
    alternate_service_reviewed:bool=False
    provider_test_plan_reviewed:bool=False

    @field_validator("extension")
    @classmethod
    def numbers(cls,value):return extension_number(value)

    @field_validator("callback_extension")
    @classmethod
    def callback_number(cls,value):return extension_number(value) if value else value

    @field_validator("callback_did")
    @classmethod
    def did(cls,value):return nanp_e164(value) if value else value

    @field_validator("trunk")
    @classmethod
    def trunk_id(cls,value):
        if value and not re.fullmatch(r"[a-z][a-z0-9-]{1,23}",value):raise ValueError("Invalid trunk identifier")
        return value


class EmergencyReview(StrictModel):
    revision:int=Field(ge=0)
    direct_dial_design_reviewed:bool=False
    locations:list[LocationReview]=Field(max_length=100)

    @model_validator(mode="after")
    def unique_extensions(self):
        if len({row.extension for row in self.locations})!=len(self.locations):
            raise ValueError("Duplicate extension review")
        return self


def review(configuration,revision,request,today=None):
    """Return only draft-bound issue codes, never sensitive evidence references."""
    if request.revision!=revision:raise ValueError("Draft revision changed; refresh and review again")
    today=today or datetime.now(timezone.utc).date()
    phones={e.number:e for e in configuration.extensions}
    numbers=set(phones)
    by_extension={row.extension:row for row in request.locations}
    if set(by_extension)-numbers:raise ValueError("Review contains unknown extensions")
    trunks=configuration.trunk_map()
    routes={}
    for route in configuration.inbound:
        try:key=(route.trunk,nanp_e164(route.did))
        except ValueError:continue
        routes.setdefault(key,set()).add(route.extension)
    # Same callback number cannot stand for different physical locations,
    # trunks or callback targets. Conservative fixed-location design only.
    bindings={}
    for row in request.locations:
        if row.callback_did:bindings.setdefault(row.callback_did,set()).add((row.trunk,row.location_ref,row.callback_extension))
    results=[]
    for extension in sorted(numbers):
        row=by_extension.get(extension)
        issues=[]
        if row is None:issues=["extension-review-missing"]
        else:
            trunk=trunks.get(row.trunk)
            if trunk is None or trunk.provider!="voxtelesys":issues.append("voxtelesys-trunk-missing")
            else:
                try:caller_id=nanp_e164(trunk.caller_id)
                except ValueError:caller_id=None
                if caller_id!=row.callback_did:issues.append("trunk-caller-id-differs")
            if row.endpoint!="fixed":issues.append("nomadic-or-unknown-location-not-supported")
            if (row.callback_extension not in numbers
                    or routes.get((row.trunk,row.callback_did))!={row.callback_extension}):
                issues.append("exact-direct-callback-route-missing")
            elif phones[row.callback_extension].do_not_disturb or phones[row.callback_extension].forward_mode!="off":
                issues.append("callback-phone-dnd-or-forwarding-enabled")
            if not row.location_ref:issues.append("dispatchable-location-reference-missing")
            if not row.callback_did:issues.append("callback-number-missing")
            elif len(bindings[row.callback_did])!=1:issues.append("callback-number-location-conflict")
            if not row.carrier_case_ref:issues.append("carrier-review-reference-missing")
            if row.reviewed_on is None or not today-timedelta(days=MAX_AGE_DAYS)<=row.reviewed_on<=today:
                issues.append("review-date-missing-stale-or-future")
            for field,issue in (
                ("address_reviewed","dispatchable-address-review-missing"),
                ("callback_reviewed","callback-review-missing"),
                ("notification_reviewed","notification-review-missing"),
                ("alternate_service_reviewed","alternate-service-review-missing"),
                ("provider_test_plan_reviewed","provider-coordinated-test-plan-missing"),
            ):
                if not getattr(row,field):issues.append(issue)
        results.append({"extension":extension,"issues":issues,"inventory_complete":not issues})
    global_issues=[]
    if not numbers:global_issues.append("no-phone-extensions")
    if not request.direct_dial_design_reviewed:global_issues.append("direct-dial-design-review-missing")
    service_numbers={s.number for s in configuration.ring_groups+configuration.queues+configuration.conferences+configuration.auto_attendants+configuration.business_hours}
    if "922" in numbers|service_numbers:global_issues.append("voxtelesys-test-code-used-as-internal-extension")
    complete=not global_issues and all(row["inventory_complete"] for row in results)
    return {"revision":revision,"status":"inventory-complete-unverified" if complete else "inventory-incomplete",
            "emergency_dialing_enabled":False,"provider_verified":False,"production_ready":False,
            "global_issues":global_issues,"extensions":results,
            "review_window_days":MAX_AGE_DAYS}
