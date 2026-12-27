"""Short-lived HTTPS-only credential enrollment. Store digests, not raw URLs."""
from __future__ import annotations
import csv
import hashlib
import io
import json
import re
import secrets
import time
from xml.etree import ElementTree as ET
from typing import Literal
from pydantic import Field, field_validator, model_validator
from config import StrictModel, extension_number
from store import Conflict

TTL=600
MAX_PENDING=100
TOKEN_RE=re.compile(r"[A-Za-z0-9_-]{43}")


class EnrollmentRequest(StrictModel):
    revision:int
    extension:str
    format:Literal["generic","yealink-v73","grandstream-gxp21xx","cisco-mpp","poly-vvx-ucs64"]="generic"
    mac:str=Field(default="",max_length=17)

    @field_validator("extension")
    @classmethod
    def valid_extension(cls,v):return extension_number(v)

    @field_validator("mac")
    @classmethod
    def valid_mac(cls,v):
        v=v.lower().replace(":","").replace("-","")
        if v and (not re.fullmatch(r"[0-9a-f]{12}",v) or int(v,16)==0 or int(v[:2],16)&1):raise ValueError("A nonzero unicast MAC address is required")
        return v

    @model_validator(mode="after")
    def valid_format(self):
        if (self.format!="generic") != bool(self.mac):
            raise ValueError("MAC required for vendor-specific templates only")
        return self


class EnrollmentRevoke(StrictModel):
    extension:str

    @field_validator("extension")
    @classmethod
    def valid_extension(cls,v):return extension_number(v)


class DeviceEntry(StrictModel):
    extension:str
    version:int=Field(default=0,ge=0,le=2**31-1)
    asset_tag:str=Field(min_length=1,max_length=40,pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
    model:str=Field(min_length=1,max_length=60)
    mac:str=Field(max_length=17)
    template:Literal["manual","yealink-v73","grandstream-gxp21xx","cisco-mpp","poly-vvx-ucs64"]="manual"

    _extension=field_validator("extension")(extension_number)

    @field_validator("model")
    @classmethod
    def valid_model(cls,v):
        v=v.strip()
        if not v or not all(c.isprintable() for c in v):raise ValueError("Invalid device model")
        return v

    @field_validator("mac")
    @classmethod
    def valid_mac(cls,v):
        v=v.lower().replace(":","").replace("-","")
        if not re.fullmatch(r"[0-9a-f]{12}",v) or int(v,16)==0 or int(v[:2],16)&1:
            raise ValueError("A nonzero unicast MAC address is required")
        return v


class DeviceRemove(StrictModel):
    extension:str
    version:int=Field(ge=1,le=2**31-1)
    _extension=field_validator("extension")(extension_number)


class DeviceImport(StrictModel):
    revision:int=Field(ge=0)
    csv_text:str=Field(min_length=1,max_length=65536)

    def entries(self):
        if len(self.csv_text.encode("utf-8"))>65536:raise ValueError("CSV exceeds 64 KiB")
        header=["extension","asset_tag","model","mac","template"]
        reader=csv.reader(io.StringIO(self.csv_text.removeprefix("\ufeff"),newline=""),strict=True)
        rows=[];extensions=set();assets=set();macs=set()
        try:
            if next(reader,None)!=header:raise ValueError("Incorrect device CSV header")
            for row in reader:
                if len(row)!=len(header) or len(rows)>=500:raise ValueError("Invalid or over-capacity device CSV")
                entry=DeviceEntry.model_validate(dict(zip(header,row)))
                asset=entry.asset_tag.lower()
                if entry.extension in extensions or asset in assets or entry.mac in macs:
                    raise ValueError("Duplicate extension, asset or MAC in device CSV")
                extensions.add(entry.extension);assets.add(asset);macs.add(entry.mac);rows.append(entry)
        except csv.Error as exc:raise ValueError("Malformed device CSV") from exc
        if not rows:raise ValueError("Device CSV has no rows")
        return rows


class EnrollmentBatch(StrictModel):
    revision:int=Field(ge=0)
    extensions:list[str]=Field(min_length=1,max_length=20)

    @field_validator("extensions")
    @classmethod
    def selected(cls,values):
        checked=[extension_number(n) for n in values]
        if len(set(checked))!=len(checked):raise ValueError("Duplicate enrollment extension")
        return sorted(checked)


class EnrollmentBatchIssue(EnrollmentBatch):
    digest:str=Field(pattern=r"^[a-f0-9]{64}$")


class DeviceImportApply(DeviceImport):
    digest:str=Field(pattern=r"^[a-f0-9]{64}$")


def digest(token):
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def filename(kind,mac):
    if kind=="yealink-v73":return mac+".cfg"
    if kind=="grandstream-gxp21xx":return "cfg"+mac+".xml"
    if kind=="cisco-mpp":return "cisco-"+mac+".xml"
    if kind=="poly-vvx-ucs64":return "poly-"+mac+".cfg"
    if kind=="generic":return "profile.json"
    raise ValueError("Unsupported enrollment format")


def render_profile(phone,network,kind):
    security,host,port=network.phone_connection(phone)
    if security!="tls-srtp" or not host:
        raise ValueError("A TLS desk extension and advertised host are required")
    if kind=="generic":
        return json.dumps({"extension":phone.number,"auth_username":phone.number,"password":phone.password,
            "host":host,"port":port,"transport":"TLS","media_encryption":"SDES-SRTP required",
            "codecs":["PCMU","PCMA"],"dtmf":"RFC4733"}),"application/json"
    if kind=="grandstream-gxp21xx":
        # Documented GXP21xx account-1 values; leave trust and firmware settings untouched.
        root=ET.Element("gs_provision",version="1")
        cfg=ET.SubElement(root,"config",version="1")
        values={"P271":"1","P270":phone.name,"P35":phone.number,"P36":phone.number,
                "P34":phone.password,"P3":phone.name,"P47":f"{host}:{port}",
                "P31":"1","P130":"2","P183":"2"}
        for key,value in values.items():ET.SubElement(cfg,key).text=value
        return ET.tostring(root,encoding="utf-8",xml_declaration=True).decode("utf-8"),"application/xml"
    if kind=="cisco-mpp":
        # Dedicated Cisco multiplatform firmware lab phone, first line only.
        # No changes to firmware, trust stores, admin credentials or recurring provisioning.
        root=ET.Element("flat-profile")
        values={"Line_Enable_1_":"Yes","Display_Name_1_":phone.name,"User_ID_1_":phone.number,
                "Use_Auth_ID_1_":"Yes","Auth_ID_1_":phone.number,"Password_1_":phone.password,
                "Proxy_1_":f"{host}:{port}","Register_1_":"Yes",
                "SIP_Transport_1_":"TLS","Secure_Call_Option_1_":"Required","Secure_Call_Serv":"Yes"}
        for key,value in values.items():ET.SubElement(root,key,ua="na").text=value
        return ET.tostring(root,encoding="utf-8",xml_declaration=True).decode("utf-8"),"application/xml"
    if kind=="poly-vvx-ucs64":
        # Manual line-1 XML overrides, per Poly UC Software 6.4.0 guide.
        # The documented explicit TLS transport uses the standard TLS port.
        if port!=5061:raise ValueError("Poly VVX template requires TLS port 5061")
        root=ET.Element("PHONE_CONFIG")
        values={
            "reg.1.address":phone.number,"reg.1.auth.userId":phone.number,
            "reg.1.auth.password":phone.password,"reg.1.auth.useLoginCredentials":"0",
            "reg.1.label":phone.name,"reg.1.displayName":phone.name,
            "reg.1.server.1.address":host,"reg.1.server.1.port":"5061",
            "reg.1.server.1.transport":"TLS","reg.1.server.1.register":"1",
            "reg.1.server.1.useOutboundProxy":"0",
            "reg.1.srtp.enable":"1","reg.1.srtp.offer":"1","reg.1.srtp.require":"1",
            "reg.1.srtp.simplifiedBestEffort":"0",
        }
        ET.SubElement(root,"OVERRIDES",values)
        return ET.tostring(root,encoding="utf-8",xml_declaration=True).decode("utf-8"),"application/xml"
    if kind!="yealink-v73":raise ValueError("Unsupported enrollment format")
    # Yealink V73 account-1 template. Values already have strict renderer allowlists.
    values={"enable":"1","label":phone.name,"display_name":phone.name,"auth_name":phone.number,
            "user_name":phone.number,"password":phone.password,"transport":"2",
            "sip_server.1.address":host,"sip_server.1.port":str(port),"srtp_encryption":"2"}
    return "#!version:1.0.0.1\n"+"".join(f"account.1.{k} = {v}\n" for k,v in values.items()),"text/plain"


class Enrollments:
    def __init__(self,store):
        self.store=store
        store.initialize_feature("enrollment","""CREATE TABLE IF NOT EXISTS enrollments(
              digest TEXT PRIMARY KEY, extension TEXT UNIQUE, revision INTEGER, kind TEXT,
              mac TEXT, expires INTEGER, issuer TEXT);
            CREATE TABLE IF NOT EXISTS device_inventory(
              extension TEXT PRIMARY KEY, version INTEGER NOT NULL, asset_tag TEXT NOT NULL COLLATE NOCASE UNIQUE,
              model TEXT NOT NULL, mac TEXT NOT NULL UNIQUE, template TEXT NOT NULL,
              claimed_at INTEGER, claimed_revision INTEGER);""")

    def snapshot_matches(self,revision,network):
        try:
            metadata=json.loads((self.store.generated/"current"/"revision.json").read_text())
            return metadata["revision"]==revision and metadata["network"]==network.model_dump()
        except (OSError,ValueError,KeyError,TypeError):
            return False

    def inventory(self,network):
        now=int(time.time())
        with self.store.connect() as c:
            self.store.begin_read(c)
            rev,cfg=self.store.current(c)
            valid={e.number for e in cfg.extensions}
            applied=self.snapshot_matches(rev,network)
            rows=[]
            for row in c.execute("SELECT extension,version,asset_tag,model,mac,template,claimed_at,claimed_revision FROM device_inventory ORDER BY extension LIMIT 501").fetchall():
                entry=dict(zip(("extension","version","asset_tag","model","mac","template","claimed_at","claimed_revision"),row))
                device=DeviceEntry.model_validate({k:entry[k] for k in DeviceEntry.model_fields})
                if not device.version:raise ValueError("Invalid inventory record")
                link=c.execute("SELECT revision,kind,mac,expires FROM enrollments WHERE extension=?",(device.extension,)).fetchone()
                pending=bool(link and link[0]==rev and link[3]>now and applied
                             and link[1]==device.template and link[2]==device.mac)
                entry.update({"assigned":device.extension in valid,"pending":pending,
                              "current_claim":bool(entry["claimed_at"] and entry["claimed_revision"]==rev and applied and device.extension in valid)})
                rows.append(entry)
            if len(rows)>500:raise ValueError("Inventory capacity exceeded")
            return {"revision":rev,"devices":rows}

    def _import_plan(self,c,body,entries):
        revision,config=self.store.current(c)
        if revision!=body.revision:raise Conflict("Configuration changed; refresh and preview again")
        existing=c.execute("""SELECT extension,version,asset_tag,model,mac,template
                             FROM device_inventory ORDER BY extension""").fetchall()
        if len(existing)>500:raise ValueError("Existing device capacity exceeded")
        inventory={r[0]:r for r in existing}
        assets={r[2].lower():r[0] for r in existing};macs={r[4]:r[0] for r in existing}
        valid={e.number for e in config.extensions}
        # The digest includes pending links for affected extensions without
        # returning any bearer/digest to the caller. New/replaced links require
        # preview again before a bulk import can revoke them.
        links=[r for r in c.execute("SELECT extension,digest,revision,kind,mac,expires FROM enrollments ORDER BY extension")
               if r[0] in {e.extension for e in entries}]
        linked={r[0] for r in links}
        rows=[];add=[];counts={"add":0,"unchanged":0,"conflict":0}
        for entry in entries:
            n=entry.extension;old=inventory.get(n)
            data=entry.model_dump(exclude={"version"})
            if n not in valid:
                action,reason="conflict","Extension does not exist"
            elif old and old[2:]==(entry.asset_tag,entry.model,entry.mac,entry.template):
                action,reason="unchanged","Exact record already exists"
            elif old:
                action,reason="conflict","Extension already has a different device"
            elif entry.asset_tag.lower() in assets or entry.mac in macs:
                action,reason="conflict","Asset tag or MAC is already assigned"
            else:
                action,reason="add","New inventory record";add.append(entry)
            counts[action]+=1
            rows.append({**data,"action":action,"reason":reason,"revokes_link":action=="add" and n in linked})
        over=len(existing)+len(add)>500
        # Bind approval to canonical CSV data, exact config revision, inventory
        # versions and outstanding relevant enrollment state.
        evidence={"revision":revision,"entries":[e.model_dump() for e in entries],
                  "inventory":existing,"links":links}
        digest=hashlib.sha256(json.dumps(evidence,sort_keys=True,separators=(",",":")).encode()).hexdigest()
        return {"revision":revision,"digest":digest,"rows":rows,"counts":counts,
                "capacity_exceeded":over,"can_apply":bool(add) and not counts["conflict"] and not over},add

    def preview_import(self,body):
        entries=body.entries()
        with self.store.connect() as c:
            self.store.begin_read(c)
            plan,_=self._import_plan(c,body,entries)
        return plan

    def apply_import(self,body,actor):
        entries=body.entries()
        with self.store.connect() as c:
            self.store.begin_write(c)
            plan,add=self._import_plan(c,body,entries)
            if not secrets.compare_digest(plan["digest"],body.digest):
                raise Conflict("Inventory or enrollment changed; preview again")
            if not plan["can_apply"]:raise ValueError("Import has conflicts, no additions or exceeds capacity")
            c.executemany("""INSERT INTO device_inventory(extension,version,asset_tag,model,mac,template,claimed_at,claimed_revision)
                             VALUES(?,1,?,?,?,?,NULL,NULL)""",
                          [(e.extension,e.asset_tag,e.model,e.mac,e.template) for e in add])
            c.executemany("DELETE FROM enrollments WHERE extension=?",[(e.extension,) for e in add])
            self.store.audit_event(c,"device-inventory-import",body.revision,actor,str(len(add)))
        return {"added":len(add),"revision":body.revision}

    def save_device(self,body,actor):
        with self.store.connect() as c:
            self.store.begin_write(c)
            rev,cfg=self.store.current(c)
            if not any(e.number==body.extension for e in cfg.extensions):raise ValueError("Unknown extension")
            old=c.execute("SELECT version FROM device_inventory WHERE extension=?",(body.extension,)).fetchone()
            if (old and old[0]!=body.version) or (not old and body.version):
                raise Conflict("Device inventory changed; refresh")
            if body.version>=2**31-1:raise ValueError("Device version limit reached")
            if not old and c.execute("SELECT COUNT(*) FROM device_inventory").fetchone()[0]>=500:
                raise ValueError("Inventory capacity reached")
            if c.execute("SELECT 1 FROM device_inventory WHERE extension!=? AND (lower(asset_tag)=lower(?) OR mac=?)",
                         (body.extension,body.asset_tag,body.mac)).fetchone():raise ValueError("Device MAC or asset tag is already assigned")
            c.execute("""INSERT INTO device_inventory(extension,version,asset_tag,model,mac,template,claimed_at,claimed_revision)
                         VALUES(?,?,?,?,?,?,NULL,NULL) ON CONFLICT(extension) DO UPDATE SET version=excluded.version,
                         asset_tag=excluded.asset_tag,model=excluded.model,mac=excluded.mac,template=excluded.template,
                         claimed_at=NULL,claimed_revision=NULL""",
                      (body.extension,body.version+1,body.asset_tag,body.model,body.mac,body.template))
            c.execute("DELETE FROM enrollments WHERE extension=?",(body.extension,))
            self.store.audit_event(c,"device-inventory-save",rev,actor,body.extension)

    def remove_device(self,body,actor):
        with self.store.connect() as c:
            self.store.begin_write(c)
            rev,_=self.store.current(c)
            if c.execute("DELETE FROM device_inventory WHERE extension=? AND version=?",(body.extension,body.version)).rowcount!=1:
                raise Conflict("Device inventory changed; refresh")
            c.execute("DELETE FROM enrollments WHERE extension=?",(body.extension,))
            self.store.audit_event(c,"device-inventory-remove",rev,actor,body.extension)

    def batch_plan(self,c,body,network,now):
        if (network.sip_security!="tls-srtp" and not network.allow_desk_tls) or not network.external_host:
            raise ValueError("HTTPS and TLS/SRTP desk deployment required")
        rev,cfg=self.store.current(c)
        if rev!=body.revision or not self.snapshot_matches(rev,network):
            raise Conflict("Generate the current TLS desk draft before reviewing enrollment")
        valid={e.number for e in cfg.extensions}
        selected=set(body.extensions)
        if not selected<=valid:raise ValueError("Unknown extension")
        plans=[];visible=[];devices=[];links=[]
        all_links=c.execute("SELECT extension,digest,revision,kind,mac,expires FROM enrollments ORDER BY extension").fetchall()
        if len(all_links)>MAX_PENDING:raise ValueError("Unexpected pending enrollment capacity")
        for row in all_links:
            if row[0] in selected:links.append(tuple(row))
        by_extension={row[0]:row for row in links}
        active_unselected=sum(row[0] not in selected and row[2]==rev and row[5]>now for row in all_links)
        if active_unselected+len(selected)>MAX_PENDING:raise ValueError("Too many pending enrollments")
        for extension in body.extensions:
            row=c.execute("""SELECT extension,version,asset_tag,model,mac,template,claimed_at,claimed_revision
                             FROM device_inventory WHERE extension=?""",(extension,)).fetchone()
            if not row:raise ValueError("Every selected extension needs a device inventory record")
            entry=DeviceEntry.model_validate(dict(zip(DeviceEntry.model_fields,row[:6],strict=True)))
            if not entry.version or entry.template=="manual":raise ValueError("Every selected device needs a supported vendor template")
            request=EnrollmentRequest(revision=rev,extension=extension,format=entry.template,mac=entry.mac)
            # Prove the exact rendered credential profile is supported, but
            # discard its bytes; preview never emits or stores secrets.
            phone=next(e for e in cfg.extensions if e.number==extension)
            render_profile(phone,network,request.format)
            pending=by_extension.get(extension)
            visible.append({"extension":extension,"asset_tag":entry.asset_tag,"model":entry.model,
                            "template":entry.template,"replaces_pending":bool(pending and pending[2]==rev and pending[5]>now),
                            "prior_claim":row[6] is not None})
            devices.append(tuple(row));plans.append(request)
        # Full selected metadata, previous link digest and claim state form
        # the lease. Never return those digests or the materialized config.
        manifest={"revision":rev,"network":network.model_dump(),
                  "snapshot":(self.store.generated/"current").resolve().name,
                  "devices":devices,"links":links,"active_unselected":active_unselected,
                  "visible":visible}
        plan_digest=hashlib.sha256(json.dumps(manifest,sort_keys=True,separators=(",",":")).encode("ascii")).hexdigest()
        return {"revision":rev,"digest":plan_digest,"rows":visible,"count":len(plans),"ttl_seconds":TTL},plans

    def preview_batch(self,body,network):
        with self.store.connect() as c:
            self.store.begin_read(c)
            result,_=self.batch_plan(c,body,network,int(time.time()))
            return result

    def issue_batch(self,body,network,actor):
        now=int(time.time())
        issued=[]
        with self.store.connect() as c:
            self.store.begin_write(c)
            result,plans=self.batch_plan(c,body,network,now)
            if body.digest!=result["digest"]:raise Conflict("Enrollment selection or pending link state changed; preview again")
            rev=result["revision"]
            c.execute("DELETE FROM enrollments WHERE expires<=? OR revision!=?",(now,rev))
            for req in plans:
                c.execute("DELETE FROM enrollments WHERE extension=?",(req.extension,))
                raw=secrets.token_urlsafe(32)
                c.execute("INSERT INTO enrollments VALUES(?,?,?,?,?,?,?)",(digest(raw),req.extension,rev,req.format,req.mac,now+TTL,actor))
                self.store.audit_event(c,"phone-enrollment-issued",rev,actor,req.extension)
                issued.append({"extension":req.extension,"path":f"/enroll/{raw}/{filename(req.format,req.mac)}",
                               "base_path":f"/enroll/{raw}/","expires":now+TTL})
            if not self.snapshot_matches(rev,network):raise Conflict("Generated snapshot changed; preview again")
        return {"revision":rev,"issued":issued,"expires":now+TTL}

    def issue(self,req,network,actor):
        if (network.sip_security!="tls-srtp" and not network.allow_desk_tls) or not network.external_host:
            raise ValueError("HTTPS and TLS/SRTP desk deployment required")
        if req.format=="poly-vvx-ucs64" and network.sip_security=="tls-srtp" and network.sip_port!=5061:
            raise ValueError("Poly VVX template requires TLS port 5061")
        now=int(time.time())
        raw=secrets.token_urlsafe(32)
        with self.store.connect() as c:
            self.store.begin_write(c)
            rev,config=self.store.current(c)
            if rev!=req.revision or not self.snapshot_matches(rev,network):
                raise Conflict("Generate the current TLS desk draft before issuing an enrollment")
            phone=next((e for e in config.extensions if e.number==req.extension),None)
            if phone is None:raise ValueError("Unknown extension")
            # Check the selected endpoint's actual TLS connection and template
            # before minting a one-time secret-bearing enrollment.
            render_profile(phone,network,req.format)
            device=c.execute("SELECT template,mac FROM device_inventory WHERE extension=?",(req.extension,)).fetchone()
            if device and device[0]!="manual" and tuple(device)!=(req.format,req.mac):
                raise ValueError("Enrollment must match the inventoried template and MAC")
            c.execute("DELETE FROM enrollments WHERE expires<=? OR revision!=? OR extension=?",(now,rev,req.extension))
            if c.execute("SELECT COUNT(*) FROM enrollments").fetchone()[0]>=MAX_PENDING:raise ValueError("Too many pending enrollments")
            c.execute("INSERT INTO enrollments VALUES(?,?,?,?,?,?,?)",(digest(raw),req.extension,rev,req.format,req.mac,now+TTL,actor))
            self.store.audit_event(c,"phone-enrollment-issued",rev,actor,req.extension)
        return {"path":f"/enroll/{raw}/{filename(req.format,req.mac)}","base_path":f"/enroll/{raw}/","expires":now+TTL,"extension":req.extension}

    def claim(self,raw,file,network):
        if not TOKEN_RE.fullmatch(raw) or (network.sip_security!="tls-srtp" and not network.allow_desk_tls):raise FileNotFoundError()
        now=int(time.time())
        with self.store.connect() as c:
            self.store.begin_write(c)
            row=c.execute("SELECT extension,revision,kind,mac,expires,issuer FROM enrollments WHERE digest=?",(digest(raw),)).fetchone()
            if not row:raise FileNotFoundError()
            extension,revision,kind,mac,expires,issuer=row
            rev,config=self.store.current(c)
            if expires<=now or rev!=revision or not self.snapshot_matches(rev,network) or file!=filename(kind,mac):
                raise FileNotFoundError()
            phone=next((e for e in config.extensions if e.number==extension),None)
            if phone is None:raise FileNotFoundError()
            body,mime=render_profile(phone,network,kind)
            c.execute("DELETE FROM enrollments WHERE digest=?",(digest(raw),))
            c.execute("UPDATE device_inventory SET claimed_at=?,claimed_revision=? WHERE extension=? AND template=? AND mac=?",
                      (now,rev,extension,kind,mac))
            self.store.audit_event(c,"phone-enrollment-claimed",rev,issuer,extension)
        return body,mime

    def revoke(self,extension,actor):
        with self.store.connect() as c:
            self.store.begin_write(c)
            rev,_=self.store.current(c)
            c.execute("DELETE FROM enrollments WHERE extension=?",(extension,))
            self.store.audit_event(c,"phone-enrollment-revoked",rev,actor,extension)
