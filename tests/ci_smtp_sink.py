"""Receive one native synthetic voicemail notification inside the CI admin network."""
import hashlib
import io
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import struct
import wave
from smtp_fixture import SMTPFixture, SENDER, RECIPIENT

ROOT=Path("/tmp/pbx-ci-native-smtp")


def main():
    if (os.environ.get("GITHUB_ACTIONS")!="true" or os.environ.get("PBX_DISPOSABLE_SIP")!="1"
            or os.environ.get("PBX_CI_FEATURE_SCENARIO")!="voicemail-mail"
            or not re.fullmatch(r"pbx-ci-sip-\d+-\d+",os.environ.get("COMPOSE_PROJECT_NAME",""))):
        raise RuntimeError("Not the disposable voicemail mail fixture")
    host=socket.gethostbyname("admin")
    if ipaddress.ip_address(host) not in ipaddress.ip_network("172.29.88.0/24"):
        raise RuntimeError("Unexpected fixture interface")
    password=(ROOT/"password").read_text().strip()
    if not re.fullmatch(r"[a-f0-9]{48}",password):raise ValueError("Expected synthetic SMTP credential")
    server=SMTPFixture(ROOT/"server.crt",ROOT/"server.key","starttls",
                       listen_host=host,port=1587,password=password,accept_timeout=150,
                       on_event=lambda event:print("Synthetic SMTP event:",event,flush=True))
    server.thread.start()
    (ROOT/"ready").touch(exist_ok=False)
    server.thread.join(160)
    server.sock.close()
    if server.thread.is_alive() or server.error or not server.authenticated or len(server.messages)!=1:
        raise RuntimeError("Native SMTP delivery was not authenticated and received")
    msg=server.messages[0]
    assert str(msg["From"])==SENDER and str(msg["To"])==RECIPIENT and msg["Subject"]=="New PBX voicemail"
    assert not msg.get_all("Cc") and not msg.get_all("Bcc")
    assert msg.get_body(preferencelist=("plain",)).get_content().strip()==(
        "A new voicemail is available in your PBX mailbox. Dial *97 from your phone or open the approved visual voicemail portal.")
    parts=list(msg.iter_attachments())
    assert len(parts)==1 and parts[0].get_filename()=="voicemail.wav"
    audio=parts[0].get_payload(decode=True)
    with wave.open(io.BytesIO(audio),"rb") as wav:
        assert (wav.getnchannels(),wav.getsampwidth(),wav.getframerate(),wav.getcomptype())==(1,2,8000,"NONE")
        samples=wav.readframes(wav.getnframes())
    matching=sum(1 for (value,) in struct.iter_unpack("<h",samples) if 950<=abs(value)<=1050)
    assert matching>=16000
    result={"authenticated":True,"starttls":True,"generic_notice":True,
            "matching_samples":matching,"sample_digest":hashlib.sha256(samples).hexdigest()}
    temp=ROOT/"receipt.tmp"
    temp.write_text(json.dumps(result))
    temp.replace(ROOT/"receipt.json")
    print("Native SMTP accepted one generic notification and matching synthetic WAV")


if __name__=="__main__":main()
