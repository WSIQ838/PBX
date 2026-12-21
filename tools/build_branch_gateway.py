"""Generate an isolated private branch SIP gateway configuration.

The central PBX remains the registrar/routing authority. Each desk has a
different local and upstream digest credential. No public trunk, paid
dial route, automatic discovery, VPN configuration or emergency service.
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import os
from pathlib import Path
import re

PRIVATE = tuple(ipaddress.ip_network(x) for x in ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16"))
RESERVED = {"911","933","112","999","988"}
EXT = re.compile(r"[1-9][0-9]{2,3}")
SECRET = re.compile(r"[A-Za-z0-9_.!@%+\-]{24,128}")


def ipv4(value):
    if not isinstance(value,str):raise ValueError("Expected explicit private IPv4")
    ip = ipaddress.IPv4Address(value)
    if str(ip)!=value or not any(ip in net for net in PRIVATE):
        raise ValueError("RFC1918 IPv4 required")
    return ip


def number(value):
    if not isinstance(value,str) or not EXT.fullmatch(value) or value in RESERVED:
        raise ValueError("Exact non-reserved internal phone number required")
    return value


def validate(doc):
    if type(doc) is not dict or set(doc)!={"core_ip","vpn_ip","lan_ip","lan_cidr","phones"}:
        raise ValueError("Unexpected gateway configuration fields")
    core,vpn,lan=map(ipv4,(doc["core_ip"],doc["vpn_ip"],doc["lan_ip"]))
    lan_net=ipaddress.IPv4Network(doc["lan_cidr"],strict=True)
    if (len({core,vpn,lan})!=3 or not any(lan_net.subnet_of(net) for net in PRIVATE)
            or lan not in lan_net or lan in (lan_net.network_address,lan_net.broadcast_address)
            or vpn in lan_net or core in lan_net or not 16<=lan_net.prefixlen<=30):
        raise ValueError("Distinct private LAN and VPN interfaces are required")
    phones=doc["phones"]
    if type(phones) is not list or not 1<=len(phones)<=25:
        raise ValueError("Supply 1–25 individually assigned phones")
    seen=set();secrets=set()
    for p in phones:
        if type(p) is not dict or set(p)!={"number","desk_password","core_password","allowed_targets"}:
            raise ValueError("Unexpected phone fields")
        n=number(p["number"])
        if n in seen:raise ValueError("Duplicate extension")
        seen.add(n)
        for secret in (p["desk_password"],p["core_password"]):
            if not isinstance(secret,str) or not SECRET.fullmatch(secret) or secret in secrets:
                raise ValueError("Unique independent credentials required per desk and core registration")
            secrets.add(secret)
        targets=p["allowed_targets"]
        if (type(targets) is not list or not 1<=len(targets)<=100
                or any(number(t)==n for t in targets) or len(set(targets))!=len(targets)):
            raise ValueError("Explicit distinct internal allowed target list required")
    return doc


def render(doc):
    c=validate(doc);core,vpn,lan,cidr=(c[k] for k in ("core_ip","vpn_ip","lan_ip","lan_cidr"))
    sip=["; Generated private branch configuration (contains secrets).","[global]","type=global",
         "endpoint_identifier_order=username,ip",
         "[transport-branch-lan]","type=transport","protocol=tls",f"bind={lan}:5061","method=tlsv1_2",
         "cert_file=/run/pbx-branch/branch.crt","priv_key_file=/run/pbx-branch/branch.key",
         "ca_list_file=/run/pbx-branch/core-ca.pem","verify_server=yes","verify_client=no","require_client_cert=no",
         "[transport-branch-vpn]","type=transport","protocol=tls",f"bind={vpn}:5061","method=tlsv1_2",
         "cert_file=/run/pbx-branch/branch.crt","priv_key_file=/run/pbx-branch/branch.key",
         "ca_list_file=/run/pbx-branch/core-ca.pem","verify_server=yes","verify_client=no","require_client_cert=no"]
    dial=["; Generated exact internal-only routing.","[default]","exten => s,1,Hangup(21)"]
    common=["disallow=all","allow=ulaw,alaw","dtmf_mode=rfc4733","direct_media=no","rtp_symmetric=yes",
            "force_rport=yes","rewrite_contact=yes","media_encryption=sdes","media_encryption_optimistic=no",
            "allow_transfer=no","redirect_method=user","ice_support=no","allow_subscribe=no"]
    for p in sorted(c["phones"],key=lambda p:p["number"]):
        n=p["number"]
        sip+=["",f"[{n}]","type=endpoint","transport=transport-branch-lan",f"context=desk-{n}",
              f"auth=desk-auth-{n}",f"aors={n}","identify_by=username",
              "deny=0.0.0.0/0",f"permit={cidr}",f"media_address={lan}","bind_rtp_to_media_address=yes",
              *common,"",f"[desk-auth-{n}]","type=auth","auth_type=userpass",f"username={n}",f"password={p['desk_password']}",
              "",f"[{n}]","type=aor","max_contacts=1","remove_existing=yes",
              "",f"[core-{n}]","type=endpoint","transport=transport-branch-vpn",f"context=from-core-{n}",
              f"outbound_auth=core-auth-{n}",f"aors=core-{n}","identify_by=ip",
              f"from_user={n}",f"from_domain={core}","deny=0.0.0.0/0",f"permit={core}/32",
              f"media_address={vpn}","bind_rtp_to_media_address=yes",*common,
              "",f"[core-auth-{n}]","type=auth","auth_type=userpass",f"username={n}",f"password={p['core_password']}",
              "",f"[core-{n}]","type=aor",f"contact=sips:{core}:5061",
              "",f"[core-reg-{n}]","type=registration","transport=transport-branch-vpn",
              f"outbound_auth=core-auth-{n}",f"server_uri=sips:{core}:5061",
              f"client_uri=sips:{n}@{core}:5061",f"contact_user={n}","line=yes",f"endpoint=core-{n}",
              "retry_interval=60","forbidden_retry_interval=0","expiration=300"]
        dial+=["",f"[desk-{n}]"]
        for target in sorted(p["allowed_targets"]):
            dial += [f"exten => {target},1,Dial(PJSIP/{target}@core-{n},30,i)"," same => n,Hangup()"]
        dial+=["exten => s,1,Hangup(21)","",f"[from-core-{n}]",
               f"exten => {n},1,Dial(PJSIP/{n},25,i)"," same => n,Hangup()","exten => s,1,Hangup(21)"]
    return {"pjsip.conf":"\n".join(sip)+"\n","extensions.conf":"\n".join(dial)+"\n"}


def load(path):
    path=Path(path)
    if path.is_symlink() or not path.is_file():raise ValueError("Protected regular config file required")
    with path.open("rb") as f:raw=f.read(65537)
    if len(raw)>65536:raise ValueError("Gateway config exceeds limit")
    def unique(pairs):
        result={}
        for k,v in pairs:
            if k in result:raise ValueError("Duplicate config key")
            result[k]=v
        return result
    return json.loads(raw,object_pairs_hook=unique)


def write(config, output):
    files=render(config)
    output=Path(output)
    output.mkdir(mode=0o700,exist_ok=False)
    written=[]
    try:
        for name,content in files.items():
            path=output/name
            fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            written.append(path)
            with os.fdopen(fd,"w",encoding="ascii",newline="\n") as f:
                f.write(content);f.flush();os.fsync(f.fileno())
    except BaseException:
        for path in written:path.unlink(missing_ok=True)
        output.rmdir()
        raise
    return len(config["phones"])


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config",required=True)
    parser.add_argument("--output-dir",required=True)
    args=parser.parse_args(argv)
    try:
        config=load(args.config)
        count=write(config,args.output_dir)
    except (OSError,ValueError,TypeError,KeyError,RecursionError):
        print(json.dumps({"status":"branch-configuration-refused","exit_code":1}))
        return 1
    print(json.dumps({"status":"branch-configuration-written","phones":count,"exit_code":0}))
    return 0


if __name__=="__main__":raise SystemExit(main())
