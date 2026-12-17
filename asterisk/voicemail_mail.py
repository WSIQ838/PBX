#!/usr/bin/python3
"""Asterisk mailcmd adapter; explicit SMTP over verified TLS, allowlisted recipients only."""
from __future__ import annotations
from email.message import EmailMessage
from email.parser import BytesParser
from email import policy
from email.utils import getaddresses
import io
import json
import os
from pathlib import Path
import re
import smtplib
import ssl
import sys
import wave

MAX_INPUT=5_000_000
MAX_AUDIO=3_000_000
EMAIL=re.compile(r"[A-Za-z0-9][A-Za-z0-9._+\-]{0,63}@[A-Za-z0-9][A-Za-z0-9.\-]{0,190}\.[A-Za-z]{2,24}")
HOST=re.compile(r"[A-Za-z0-9][A-Za-z0-9.\-]{0,251}")


def parse_message(raw, recipients, sender):
    if not 0<len(raw)<=MAX_INPUT or not EMAIL.fullmatch(sender):raise ValueError("invalid message")
    msg=BytesParser(policy=policy.default).parsebytes(raw)
    addresses=getaddresses(msg.get_all("To",[]))
    if len(addresses)!=1 or msg.get_all("Cc") or msg.get_all("Bcc"):
        raise ValueError("single approved mailbox recipient required")
    recipient=addresses[0][1]
    if not EMAIL.fullmatch(recipient) or recipient not in recipients:
        raise ValueError("unapproved mailbox recipient")
    result=EmailMessage()
    result["From"]=sender;result["To"]=recipient;result["Subject"]="New PBX voicemail"
    result.set_content("A new voicemail is available in your PBX mailbox. Dial *97 from your phone or open the approved visual voicemail portal.")
    if recipients[recipient]:
        for part in msg.iter_attachments():
            data=part.get_payload(decode=True)
            if not data or len(data)>MAX_AUDIO or not data.startswith(b"RIFF"):continue
            try:
                with wave.open(io.BytesIO(data),"rb") as wav:
                    if (wav.getnchannels(),wav.getsampwidth(),wav.getframerate(),wav.getcomptype())!=(1,2,8000,"NONE"):continue
                    frames=wav.getnframes()
                    if not 1<=frames<=1_440_000 or len(wav.readframes(frames))!=frames*2:continue
                result.add_attachment(data,maintype="audio",subtype="wav",filename="voicemail.wav")
                break
            except (wave.Error,EOFError):continue
    return result


def relay(message,host,port,username,password,mode):
    if not HOST.fullmatch(host) or not 1<=port<=65535 or not username or not password:
        raise ValueError("SMTP relay not configured")
    context=ssl.create_default_context()
    if mode=="implicit":
        with smtplib.SMTP_SSL(host,port,timeout=10,context=context) as smtp:
            smtp.login(username,password);smtp.send_message(message)
    elif mode=="starttls":
        with smtplib.SMTP(host,port,timeout=10) as smtp:
            smtp.ehlo();smtp.starttls(context=context);smtp.ehlo()
            smtp.login(username,password);smtp.send_message(message)
    else:raise ValueError("TLS is mandatory")


def main():
    try:
        host=os.environ.get("PBX_SMTP_HOST","")
        raw=sys.stdin.buffer.read(MAX_INPUT+1)
        if not host:return 0  # Default: no SMTP delivery. Original mailbox unaffected.
        mode=os.environ.get("PBX_SMTP_MODE","starttls")
        port=int(os.environ.get("PBX_SMTP_PORT","587"))
        username=os.environ.get("PBX_SMTP_USERNAME","")
        sender=os.environ.get("PBX_SMTP_FROM","")
        with Path("/run/pbx-smtp/password").open("rb") as f:
            password=f.read(4097).decode().rstrip("\r\n")
        if len(password)>4096:raise ValueError("invalid relay credential")
        with Path("/var/lib/pbx-config/current/voicemail-email.json").open("rb") as f:
            raw_policy=f.read(32769)
        if len(raw_policy)>32768:raise ValueError("invalid recipient policy")
        recipients=json.loads(raw_policy)["recipients"]
        if not isinstance(recipients,dict) or len(recipients)>100 or any(not EMAIL.fullmatch(k) or not isinstance(v,bool) for k,v in recipients.items()):
            raise ValueError("invalid recipient policy")
        message=parse_message(raw,recipients,sender)
        relay(message,host,port,username,password,mode)
        return 0
    except Exception:
        # No addresses, authentication data, message content or provider error details are logged.
        print("PBX voicemail email was not delivered; verify relay and mailbox settings.",file=sys.stderr)
        return 1


if __name__=="__main__":raise SystemExit(main())
