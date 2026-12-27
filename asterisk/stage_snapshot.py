"""Freeze the published snapshot in a private, engine-owned runtime directory on startup."""
from pathlib import Path
import hashlib
import ipaddress
import json
import os
import re
import shutil
import sys
import tempfile
from voice_mirror import read_file

ROOT = Path("/var/lib/pbx-config")
ACTIVE = Path("/run/asterisk/pbx-active")
NAME = re.compile(r"revision-[A-Za-z0-9_-]{1,80}")
PROMPT = re.compile(r"custom-([a-f0-9]{64})\.wav")
FILES = {
    "revision.json", "pjsip.conf", "extensions.conf", "voicemail.conf", "queues.conf",
    "confbridge.conf", "res_parking.conf", "http-pbx.conf", "rtp-ice.conf",
    "supervisor-policy.json", "queue-wallboard-policy.json", "parking-status-policy.json", "conference-policy.json", "live-call-policy.json", "queue-agent-policy.json", "queue-history-policy.json", "voicemail-web.json", "voicemail-management.json",
    "recording-policy.json", "voicemail-email.json", "queue-hold-music.json"
}
REQUIRED = {"revision.json", "pjsip.conf", "extensions.conf"}


def stage(root=ROOT, runtime=ACTIVE, mode="udp",secure_carriers=False,remote_phone_ip="",carrier_external_host="",desk_tls=False):
    root, runtime = Path(root), Path(runtime)
    mixed=mode=="wss-dtls" and secure_carriers
    if (mode not in ("udp","tls-srtp","wss-dtls") or (secure_carriers and mode=="udp")
        or bool(carrier_external_host)!=mixed or (desk_tls and mode!="wss-dtls") or (remote_phone_ip and (mode!="tls-srtp" or secure_carriers))):
        raise ValueError("invalid engine mode")
    current=root/"current"
    source=None
    if current.is_symlink():
        source=current.resolve(strict=True)
        if source.parent!=root.resolve() or not NAME.fullmatch(source.name) or not source.is_dir():
            raise ValueError("invalid snapshot directory")
    elif current.exists():
        raise ValueError("expected generated snapshot symlink")
    if source is None and mode!="udp":
        raise ValueError("secure engine requires generated snapshot")
    with tempfile.TemporaryDirectory(prefix=".pbx-stage-",dir=runtime.parent) as tmp:
        pending=Path(tmp)/"active"
        pending.mkdir(mode=0o700)
        if source:
            metadata=json.loads(read_file(source/"revision.json",8192))
            if type(metadata.get("revision")) is not int or metadata["revision"]<0:
                raise ValueError("invalid snapshot revision")
            network=metadata.get("network",{})
            if not isinstance(network,dict) or network.get("remote_phone_ip","")!=remote_phone_ip:
                raise ValueError("snapshot remote phone deployment identity mismatch")
            if network.get("carrier_external_host","")!=carrier_external_host or (mixed and network.get("sip_port")==5061):
                raise ValueError("snapshot mixed carrier deployment identity mismatch")
            if network.get("allow_desk_tls",False) is not desk_tls or (desk_tls and network.get("sip_port")==5063):
                raise ValueError("snapshot private desk TLS deployment identity mismatch")
            if remote_phone_ip:
                addr=ipaddress.IPv4Address(remote_phone_ip)
                private=[ipaddress.ip_network(n) for n in ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16")]
                if (mode!="tls-srtp" or secure_carriers or not any(addr in n for n in private)
                    or addr in ipaddress.ip_network(network["docker_subnet"])
                    or network.get("external_host")!=remote_phone_ip or network.get("sip_port")!=5061):
                    raise ValueError("invalid remote phone snapshot identity")
            if metadata.get("sip_security","udp")!=mode:
                raise ValueError("snapshot transport does not match engine mode")
            if metadata.get("network",{}).get("allow_secure_carriers",False) is not secure_carriers:
                raise ValueError("snapshot secure carrier permission does not match engine mode")
            for name in sorted(FILES):
                try: raw=read_file(source/name,8*1024*1024)
                except FileNotFoundError:
                    if name in REQUIRED or (mode=="wss-dtls" and name in {"http-pbx.conf","rtp-ice.conf"}):raise
                    continue
                if name=="extensions.conf":
                    raw=raw.replace(b"/var/lib/pbx-config/current/prompts/",str(runtime/"prompts").encode()+b"/")
                target=pending/name
                target.write_bytes(raw);target.chmod(0o600)
            prompts=source/"prompts"
            if prompts.exists():
                if prompts.is_symlink() or not prompts.is_dir():raise ValueError("invalid prompts directory")
                members=list(prompts.iterdir())
                if len(members)>60:raise ValueError("too many prompts")
                (pending/"prompts").mkdir(mode=0o700)
                for path in members:
                    match=PROMPT.fullmatch(path.name)
                    if not match:raise ValueError("unexpected prompt asset")
                    data=read_file(path,1_100_000)
                    if hashlib.sha256(data).hexdigest()!=match[1]:raise ValueError("prompt integrity failed")
                    target=pending/"prompts"/path.name
                    target.write_bytes(data);target.chmod(0o600)
            # Hold classes use only the approved digest-checked asset, not the
            # entire shared prompt directory (which can include private notices).
            # Derive paths and class names locally; never accept them from JSON.
            hold_path=pending/"queue-hold-music.json"
            hold=json.loads(read_file(hold_path,8192)) if hold_path.exists() else {}
            if not isinstance(hold,dict) or len(hold)>50:
                raise ValueError("invalid queue hold music policy")
            queues=(pending/"queues.conf").read_text() if (pending/"queues.conf").exists() else ""
            declared=re.findall(r"^musicclass=(pbx-q-[1-9][0-9]{2,3})$",queues,re.M)
            if len(declared)!=len(set(declared)) or set(declared)!={"pbx-q-"+n for n in hold}:
                raise ValueError("queue hold classes do not match policy")
            lines=[]
            for number,identifier in sorted(hold.items()):
                if not re.fullmatch(r"[1-9][0-9]{2,3}",number) or not isinstance(identifier,str) or not PROMPT.fullmatch(identifier+".wav"):
                    raise ValueError("invalid queue hold music reference")
                asset=pending/"prompts"/(identifier+".wav")
                if not asset.is_file():
                    raise ValueError("missing queue hold music asset")
                folder=pending/"hold-music"/number
                folder.mkdir(mode=0o700,parents=True)
                os.link(asset,folder/"track.wav")
                lines.extend([f"[pbx-q-{number}]","mode=files",f"directory={runtime/'hold-music'/number}","sort=alpha",""])
            if lines:
                conf=pending/"queue-musiconhold.conf"
                conf.write_text("\n".join(lines),encoding="utf-8");conf.chmod(0o600)
            # A parallel generate may have replaced or pruned the source during the copy.
            if current.resolve(strict=True)!=source:
                raise ValueError("generated snapshot changed during startup; retry")
        elif current.exists() or current.is_symlink():
            raise ValueError("generated snapshot appeared during startup; retry")
        if runtime.is_symlink() or (runtime.exists() and not runtime.is_dir()):
            raise ValueError("invalid runtime directory")
        # No Asterisk process is running yet. Never use a previous copy on failure.
        if runtime.exists():shutil.rmtree(runtime)
        os.replace(pending,runtime)
    return str(source) if source else ""


if __name__=="__main__":
    try:
        secure=os.environ.get("PBX_SECURE_CARRIERS","0")
        desk=os.environ.get("PBX_WEBRTC_DESK_TLS","0")
        if secure not in ("0","1") or desk not in ("0","1"):raise ValueError("invalid secure deployment flag")
        print(stage(mode=os.environ.get("PBX_SIP_SECURITY","udp"),secure_carriers=secure=="1",
                    remote_phone_ip=os.environ.get("PBX_REMOTE_PHONE_IP",""),
                    carrier_external_host=os.environ.get("PBX_CARRIER_EXTERNAL_HOST",""),desk_tls=desk=="1"))
    except (OSError,ValueError,TypeError,KeyError):
        print("PBX runtime snapshot could not be staged; verify generated configuration and restart.",file=sys.stderr)
        raise SystemExit(1)
