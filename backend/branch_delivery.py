"""Explicit opt-in transport for one signed encrypted capsule per private fleet site.

The delivery grant is distinct from write-only health reporting. No plaintext,
engine command, automatic activation or remote credentials are exposed.
"""
from __future__ import annotations
import json
import re
import secrets
import time
from typing import Annotated
from pydantic import Field, field_validator

from accounts import AuthError, session_digest
from branch_fleet import IDENTIFIER, LIFETIME, LIMIT, FleetDenied
from branch_capsule import b64, unb64, verify, canonical
from config import StrictModel
from store import Conflict

TOKEN=re.compile(r"pbxdelivery_[A-Za-z0-9_-]{43}")
Revision=Annotated[int,Field(strict=True,ge=0,lt=2**31-1)]

class DeliveryAction(StrictModel):
    identifier:str
    site_version:Annotated[int,Field(strict=True,ge=1,lt=2**31)]
    revision:Revision
    confirmed:bool=Field(strict=True)

    @field_validator("identifier")
    @classmethod
    def valid_site(cls,v):
        if not IDENTIFIER.fullmatch(v):raise ValueError("Invalid site identifier")
        return v

class DeliveryIssue(DeliveryAction):
    recipient:str=Field(min_length=43,max_length=43)
    signer:str=Field(min_length=43,max_length=43)

    @field_validator("recipient","signer")
    @classmethod
    def valid_key(cls,v):
        unb64(v,32)
        return v

class DeliveryStage(DeliveryAction):
    capsule:dict

class BranchDelivery:
    def __init__(self,store,fleet,enabled,now=time.time):
        self.store,self.fleet,self.enabled,self.now=store,fleet,enabled,now
        store.initialize_feature("branch_delivery","""CREATE TABLE IF NOT EXISTS branch_delivery_sites(
              identifier TEXT PRIMARY KEY, site_version INTEGER NOT NULL, revision INTEGER NOT NULL,
              digest TEXT UNIQUE, expires INTEGER NOT NULL, recipient TEXT NOT NULL, signer TEXT NOT NULL,
              package_id TEXT NOT NULL DEFAULT '', package_expires INTEGER NOT NULL DEFAULT 0,
              capsule TEXT NOT NULL DEFAULT '');""")
        with store.connect() as c:
            store.enable_secure_delete(c)
            store.begin_write(c)
            if not enabled:c.execute("DELETE FROM branch_delivery_sites")
            else:
                c.execute("""DELETE FROM branch_delivery_sites WHERE NOT EXISTS (
                  SELECT 1 FROM branch_fleet_sites f WHERE f.identifier=branch_delivery_sites.identifier
                  AND f.version=branch_delivery_sites.site_version AND f.digest IS NOT NULL)""")

    def _access(self,c,actor,authorization):
        if not self.enabled:raise FleetDenied("Branch delivery disabled")
        self.fleet._access(c,actor,authorization,True)

    def _scope(self,c,body,now):
        site=c.execute("""SELECT expected_phones,version,digest,expires FROM branch_fleet_sites
                          WHERE identifier=?""",(body.identifier,)).fetchone()
        if not site or site[1]!=body.site_version:raise Conflict("Fleet site changed; refresh")
        if not site[2] or site[3]<=now:raise FleetDenied("Active fleet enrollment required")
        row=c.execute("SELECT * FROM branch_delivery_sites WHERE identifier=?",(body.identifier,)).fetchone()
        # Current fleet enrollment version is mandatory. A previous enrollment
        # may not carry its retrieval grant or encrypted capsule forward.
        if row and row[1]!=site[1]:
            c.execute("DELETE FROM branch_delivery_sites WHERE identifier=?",(body.identifier,))
            row=None
        if body.revision!=(row[2] if row else 0):raise Conflict("Delivery changed; refresh")
        return site,row

    def _audit(self,c,actor,event,identifier):
        revision,_=self.store.current(c)
        self.store.audit_event(c,event,revision,actor.username,identifier)

    def listing(self,actor,authorization):
        if not self.enabled:return {"enabled":False,"sites":[]}
        with self.store.connect() as c:
            self.store.begin_read(c)
            self._access(c,actor,authorization)
            now=int(self.now())
            rows=c.execute("""SELECT f.identifier,f.name,f.version,f.expected_phones,f.digest,f.expires,f.last_seen,f.sampled_at,f.report,
                 d.revision,d.digest,d.expires,d.recipient,d.signer,d.package_id,d.package_expires
                 FROM branch_fleet_sites f LEFT JOIN branch_delivery_sites d
                 ON f.identifier=d.identifier AND f.version=d.site_version ORDER BY lower(f.name)""").fetchall()
            if len(rows)>LIMIT:raise FleetDenied("Fleet registry exceeds limit")
            result=[]
            for ident,name,version,count,health,health_exp,last,sampled,report,rev,digest,exp,recipient,signer,package,pkg_exp in rows:
                active=bool(health and health_exp>now and digest and exp>now)
                deployment=self.fleet._row((ident,name,count,version,health,health_exp,last,sampled,report),now)["deployment"]
                result.append({"identifier":ident,"name":name,"site_version":version,"expected_phones":count,
                    "revision":rev or 0,"status":"active" if active else "unavailable",
                    "credential_expires":exp if active else None,"recipient":recipient if active else None,
                    "signer":signer if active else None,
                    "package":package if active and pkg_exp>now else None,
                    "package_expires":pkg_exp if active and pkg_exp>now else None,"deployment":deployment})
            return {"enabled":True,"sites":result}

    def issue(self,actor,authorization,body):
        if not body.confirmed:raise FleetDenied("Explicit delivery enrollment confirmation required")
        # Independently provisioned public keys must not be the same byte value.
        if body.recipient==body.signer:raise ValueError("Independent key pairs required")
        with self.store.connect() as c:
            self.store.enable_secure_delete(c);self.store.begin_write(c)
            self._access(c,actor,authorization)
            now=int(self.now());site,row=self._scope(c,body,now)
            if c.execute("""SELECT 1 FROM branch_delivery_sites d JOIN branch_fleet_sites f
                 ON f.identifier=d.identifier AND f.version=d.site_version
                 WHERE d.identifier<>? AND d.recipient=? AND d.digest IS NOT NULL
                 AND d.expires>? AND f.digest IS NOT NULL AND f.expires>?""",
                 (body.identifier,body.recipient,now,now)).fetchone():
                raise ValueError("Recipient key already assigned to another active site")
            raw="pbxdelivery_"+secrets.token_urlsafe(32)
            revision=body.revision+1;expires=min(site[3],now+LIFETIME)
            c.execute("""INSERT INTO branch_delivery_sites(identifier,site_version,revision,digest,expires,recipient,signer)
              VALUES(?,?,?,?,?,?,?) ON CONFLICT(identifier) DO UPDATE SET site_version=excluded.site_version,
              revision=excluded.revision,digest=excluded.digest,expires=excluded.expires,
              recipient=excluded.recipient,signer=excluded.signer,package_id='',package_expires=0,capsule=''""",
              (body.identifier,body.site_version,revision,session_digest(raw),expires,body.recipient,body.signer))
            self._audit(c,actor,"branch-delivery-enroll",body.identifier)
            return {"identifier":body.identifier,"site_version":body.site_version,"revision":revision,
                    "credential":raw,"credential_expires":expires}

    def stage(self,actor,authorization,body):
        if not body.confirmed:raise FleetDenied("Explicit package staging confirmation required")
        with self.store.connect() as c:
            self.store.enable_secure_delete(c);self.store.begin_write(c)
            self._access(c,actor,authorization)
            now=int(self.now());site,row=self._scope(c,body,now)
            if not row or not row[3] or row[4]<=now:raise FleetDenied("Active delivery grant required")
            capsule=verify(body.capsule,unb64(row[5],32),unb64(row[6],32),body.identifier,site[0],now)
            if capsule["expires"]>min(row[4],site[3]):raise ValueError("Capsule extends beyond enrollment")
            if capsule["package"]==row[7]:raise Conflict("Package already staged")
            revision=body.revision+1
            c.execute("""UPDATE branch_delivery_sites SET revision=?,package_id=?,package_expires=?,capsule=?
                         WHERE identifier=?""",(revision,capsule["package"],capsule["expires"],canonical(capsule).decode("ascii"),body.identifier))
            self._audit(c,actor,"branch-delivery-stage",body.identifier)
            return {"identifier":body.identifier,"revision":revision,"package":capsule["package"],"status":"available-not-applied"}

    def action(self,actor,authorization,body,revoke=False):
        if not body.confirmed:raise FleetDenied("Explicit delivery action confirmation required")
        with self.store.connect() as c:
            self.store.enable_secure_delete(c);self.store.begin_write(c)
            self._access(c,actor,authorization)
            now=int(self.now());_,row=self._scope(c,body,now)
            if not row:raise Conflict("No delivery enrollment")
            revision=body.revision+1
            c.execute("""UPDATE branch_delivery_sites SET revision=?,package_id='',package_expires=0,
              capsule='' WHERE identifier=?""",(revision,body.identifier))
            if revoke:
                c.execute("UPDATE branch_delivery_sites SET digest=NULL,expires=0,recipient='',signer='' WHERE identifier=?",(body.identifier,))
            self._audit(c,actor,"branch-delivery-revoke" if revoke else "branch-delivery-withdraw",body.identifier)
            return {"identifier":body.identifier,"revision":revision,"status":"revoked" if revoke else "withdrawn"}

    def pull(self,authorization):
        raw=authorization[7:] if authorization.startswith("Bearer ") else ""
        if not self.enabled or not TOKEN.fullmatch(raw):raise AuthError("Invalid delivery credential")
        now=int(self.now())
        with self.store.connect() as c:
            self.store.begin_read(c)
            row=c.execute("""SELECT d.identifier,d.package_id,d.package_expires,d.capsule,d.recipient,d.signer,
               f.expected_phones,d.expires,f.expires FROM branch_delivery_sites d JOIN branch_fleet_sites f
               ON f.identifier=d.identifier AND f.version=d.site_version
               WHERE d.digest=? AND d.expires>? AND d.expires<=? AND f.digest IS NOT NULL AND f.expires>?""",
               (session_digest(raw),now,now+LIFETIME,now)).fetchone()
            if not row:raise AuthError("Invalid delivery credential")
            if not row[1] or row[2]<=now:return {"capsule":None}
            try:
                capsule=json.loads(row[3])
                verify(capsule,unb64(row[4],32),unb64(row[5],32),row[0],row[6],now)
                if capsule["package"]!=row[1] or capsule["expires"]!=row[2] or row[2]>min(row[7],row[8]):
                    raise ValueError("Stored package scope changed")
            except (ValueError,TypeError,KeyError):raise FleetDenied("Delivery package unavailable")
            return {"capsule":capsule}
