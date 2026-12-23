"""Read-only TLS certificate readiness for two explicitly selected loopback endpoints.

No HTTP, SIP or RTP is sent. No public endpoints, DNS lookup, credential input,
certificate renewal, service changes or live calls. Use in a separately
approved local secure lab, not as proof of remote client interoperability.
"""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
import hashlib
import ipaddress
import json
from pathlib import Path
import re
import socket
import ssl
import sys
from cryptography import x509

DNS_LABEL=re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")
MAX_CA=1024*1024

def hostname(value):
    if not isinstance(value,str) or not 1<=len(value)<=253 or value.endswith("."):
        raise ValueError("Specify exact DNS or IPv4 certificate identity")
    try:
        address=ipaddress.ip_address(value)
    except ValueError:
        if not all(DNS_LABEL.fullmatch(part) for part in value.split(".")):
            raise ValueError("Invalid certificate identity") from None
        if not any(c.isalpha() for c in value):
            raise ValueError("Invalid numeric identity")
    else:
        if address.version!=4 or str(address)!=value:
            raise ValueError("Use canonical IPv4 identity")
    return value

def client_context(ca):
    ca=Path(ca)
    if ca.is_symlink() or not ca.is_file() or ca.stat().st_size>MAX_CA:
        raise ValueError("Use a regular bounded operator-approved CA bundle")
    with ca.open("rb") as stream:
        data=stream.read(MAX_CA+1)
    if not 0<len(data)<=MAX_CA:raise ValueError("Invalid trust bundle size")
    context=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version=ssl.TLSVersion.TLSv1_2
    context.check_hostname=True
    context.hostname_checks_common_name=False
    context.verify_mode=ssl.CERT_REQUIRED
    context.load_verify_locations(cadata=data.decode("ascii"))
    return context

def endpoint(context,port,identity,warning_days,now=None):
    if type(port) is not int or not 1<=port<=65535 or type(warning_days) is not int or not 1<=warning_days<=90:
        raise ValueError("Invalid endpoint port or warning interval")
    identity=hostname(identity)
    if (context.verify_mode!=ssl.CERT_REQUIRED or not context.check_hostname
            or context.hostname_checks_common_name or context.minimum_version<ssl.TLSVersion.TLSv1_2):
        raise ValueError("Require hostname-verified TLS 1.2 or newer")
    try:
        with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as raw:
            raw.settimeout(4)
            raw.connect(("127.0.0.1",port))
            with context.wrap_socket(raw,server_hostname=identity) as secured:
                der=secured.getpeercert(binary_form=True)
                protocol=secured.version()
                # Send only TLS close_notify; never send an application
                # request. A server may close without acknowledging it.
                secured.settimeout(0.5)
                try:secured.unwrap().close()
                except OSError:pass
        if not der or protocol not in ("TLSv1.2","TLSv1.3"):
            return {"status":"unavailable","reason":"unverified-tls"}
        cert=x509.load_der_x509_certificate(der)
        # Make SAN mandatory even if a platform's SSL implementation has
        # unexpectedly accepted a CN-only certificate.
        cert.extensions.get_extension_for_class(x509.SubjectAlternativeName)
        current=now or datetime.now(timezone.utc)
        seconds=int((cert.not_valid_after_utc-current).total_seconds())
        if current<cert.not_valid_before_utc or seconds<=0:
            return {"status":"unavailable","reason":"certificate-time"}
        return {"status":"expiring" if seconds<=warning_days*86400 else "healthy",
                "tls_version":protocol,"not_after_utc":cert.not_valid_after_utc.isoformat(),
                "seconds_until_expiry":seconds,"leaf_sha256":hashlib.sha256(der).hexdigest()}
    except (OSError,ValueError,x509.ExtensionNotFound):
        return {"status":"unavailable","reason":"tls-handshake-or-certificate"}

def inspect(admin_port,admin_host,admin_ca,sip_port,sip_host,sip_ca,warning_days):
    if admin_port==sip_port:raise ValueError("Require two distinct local endpoints")
    for port in (admin_port,sip_port):
        if type(port) is not int or not 1<=port<=65535:raise ValueError("Invalid local TLS port")
    hostname(admin_host);hostname(sip_host)
    if type(warning_days) is not int or not 1<=warning_days<=90:raise ValueError("Invalid warning days")
    result={}
    for name,port,host,ca in (("admin",admin_port,admin_host,admin_ca),("sip",sip_port,sip_host,sip_ca)):
        try:result[name]=endpoint(client_context(ca),port,host,warning_days)
        except (OSError,ValueError):result[name]={"status":"unavailable","reason":"invalid-trust-bundle"}
    result["status"]="unavailable" if any(r["status"]=="unavailable" for r in result.values()) else "expiring" if any(r["status"]=="expiring" for r in result.values()) else "healthy"
    return result

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--admin-port",type=int,required=True)
    parser.add_argument("--admin-host",required=True)
    parser.add_argument("--admin-ca",type=Path,required=True)
    parser.add_argument("--sip-port",type=int,required=True)
    parser.add_argument("--sip-host",required=True)
    parser.add_argument("--sip-ca",type=Path,required=True)
    parser.add_argument("--warning-days",type=int,default=30)
    a=parser.parse_args()
    try:result=inspect(a.admin_port,a.admin_host,a.admin_ca,a.sip_port,a.sip_host,a.sip_ca,a.warning_days)
    except (OSError,ValueError):result={"status":"unavailable","reason":"invalid-probe-configuration"}
    print(json.dumps(result,sort_keys=True))
    return {"healthy":0,"expiring":1,"unavailable":2}[result["status"]]

if __name__=="__main__":raise SystemExit(main())
