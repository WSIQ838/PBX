"""Short-lived HTTPS-only credential enrollment. Store digests, not raw URLs."""
from __future__ import annotations
import hashlib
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
    format:Literal["generic","yealink-v73","grandstream-gxp21xx","cisco-mpp"]="generic"
    mac:str=Field(default="",max_length=17)

    @field_validator("extension")
    @classmethod
    def valid_extension(cls,v):return extension_number(v)

    @field_validator("mac")
    @classmethod
    def valid_mac(cls,v):
        v=v.lower().replace(":","").replace("-","")
        if v and not re.fullmatch(r"[0-9a-f]{12}",v):raise ValueError("invalid MAC address")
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


def digest(token):
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def filename(kind,mac):
    if kind=="yealink-v73":return mac+".cfg"
    if kind=="grandstream-gxp21xx":return "cfg"+mac+".xml"
    if kind=="cisco-mpp":return "cisco-"+mac+".xml"
    if kind=="generic":return "profile.json"
    raise ValueError("Unsupported enrollment format")


def render_profile(phone,network,kind):
    if network.sip_security!="tls-srtp" or not network.external_host:
        raise ValueError("TLS-only deployment and advertised host required")
    if kind=="generic":
        return json.dumps({"extension":phone.number,"auth_username":phone.number,"password":phone.password,
            "host":network.external_host,"port":network.sip_port,"transport":"TLS","media_encryption":"SDES-SRTP required",
            "codecs":["PCMU","PCMA"],"dtmf":"RFC4733"}),"application/json"
    if kind=="grandstream-gxp21xx":
        # Documented GXP21xx account-1 values; leave trust and firmware settings untouched.
        root=ET.Element("gs_provision",version="1")
        cfg=ET.SubElement(root,"config",version="1")
        values={"P271":"1","P270":phone.name,"P35":phone.number,"P36":phone.number,
                "P34":phone.password,"P3":phone.name,"P47":f"{network.external_host}:{network.sip_port}",
                "P31":"1","P130":"2","P183":"2"}
        for key,value in values.items():ET.SubElement(cfg,key).text=value
        return ET.tostring(root,encoding="utf-8",xml_declaration=True).decode("utf-8"),"application/xml"
    if kind=="cisco-mpp":
        # Dedicated Cisco multiplatform firmware lab phone, first line only.
        # No changes to firmware, trust stores, admin credentials or recurring provisioning.
        root=ET.Element("flat-profile")
        values={"Line_Enable_1_":"Yes","Display_Name_1_":phone.name,"User_ID_1_":phone.number,
                "Use_Auth_ID_1_":"Yes","Auth_ID_1_":phone.number,"Password_1_":phone.password,
                "Proxy_1_":f"{network.external_host}:{network.sip_port}","Register_1_":"Yes",
                "SIP_Transport_1_":"TLS","Secure_Call_Option_1_":"Required","Secure_Call_Serv":"Yes"}
        for key,value in values.items():ET.SubElement(root,key,ua="na").text=value
        return ET.tostring(root,encoding="utf-8",xml_declaration=True).decode("utf-8"),"application/xml"
    if kind!="yealink-v73":raise ValueError("Unsupported enrollment format")
    # Yealink V73 account-1 template. Values already have strict renderer allowlists.
    values={"enable":"1","label":phone.name,"display_name":phone.name,"auth_name":phone.number,
            "user_name":phone.number,"password":phone.password,"transport":"2",
            "sip_server.1.address":network.external_host,"sip_server.1.port":str(network.sip_port),"srtp_encryption":"2"}
    return "#!version:1.0.0.1\n"+"".join(f"account.1.{k} = {v}\n" for k,v in values.items()),"text/plain"


class Enrollments:
    def __init__(self,store):
        self.store=store
        with store.connect() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS enrollments(
              digest TEXT PRIMARY KEY, extension TEXT UNIQUE, revision INTEGER, kind TEXT,
              mac TEXT, expires INTEGER, issuer TEXT)""")

    def snapshot_matches(self,revision,network):
        try:
            metadata=json.loads((self.store.generated/"current"/"revision.json").read_text())
            return metadata["revision"]==revision and metadata["network"]==network.model_dump()
        except (OSError,ValueError,KeyError,TypeError):
            return False

    def issue(self,req,network,actor):
        if network.sip_security!="tls-srtp" or not network.external_host:
            raise ValueError("HTTPS and TLS/SRTP deployment required")
        now=int(time.time())
        raw=secrets.token_urlsafe(32)
        with self.store.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            rev,config=self.store.current(c)
            if rev!=req.revision or not self.snapshot_matches(rev,network):
                raise Conflict("Generate the current TLS-only draft before issuing an enrollment")
            if not any(e.number==req.extension for e in config.extensions):raise ValueError("Unknown extension")
            c.execute("DELETE FROM enrollments WHERE expires<=? OR revision!=? OR extension=?",(now,rev,req.extension))
            if c.execute("SELECT COUNT(*) FROM enrollments").fetchone()[0]>=MAX_PENDING:raise ValueError("Too many pending enrollments")
            c.execute("INSERT INTO enrollments VALUES(?,?,?,?,?,?,?)",(digest(raw),req.extension,rev,req.format,req.mac,now+TTL,actor))
            self.store.audit_event(c,"phone-enrollment-issued",rev,actor,req.extension)
        return {"path":f"/enroll/{raw}/{filename(req.format,req.mac)}","base_path":f"/enroll/{raw}/","expires":now+TTL,"extension":req.extension}

    def claim(self,raw,file,network):
        if not TOKEN_RE.fullmatch(raw) or network.sip_security!="tls-srtp":raise FileNotFoundError()
        now=int(time.time())
        with self.store.connect() as c:
            c.execute("BEGIN IMMEDIATE")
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
            self.store.audit_event(c,"phone-enrollment-claimed",rev,issuer,extension)
        return body,mime

    def revoke(self,extension,actor):
        with self.store.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            rev,_=self.store.current(c)
            c.execute("DELETE FROM enrollments WHERE extension=?",(extension,))
            self.store.audit_event(c,"phone-enrollment-revoked",rev,actor,extension)
