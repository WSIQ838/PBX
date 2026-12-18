"""Short-lived coturn REST credentials for a reviewed operator-managed relay."""
import base64
import hmac
import re
import time
from pathlib import Path

TTL_SECONDS=3600
# Shared secret is deliberately limited to a file-safe, high-entropy alphabet.
SECRET=re.compile(rb"[A-Za-z0-9_-]{32,128}")


def read_secret(path:Path):
    with path.open("rb") as stream:
        raw=stream.read(4097)
    if len(raw)>4096:raise ValueError("TURN secret file too large")
    return validate_secret(raw.strip())


def validate_secret(raw):
    if not isinstance(raw,bytes) or not SECRET.fullmatch(raw):
        raise ValueError("TURN shared secret must be 32–128 URL-safe ASCII characters")
    return raw


def ice_profile(url,secret,extension,relay_only,now=None):
    validate_secret(secret)
    if not re.fullmatch(r"[1-9][0-9]{2,3}",extension):
        raise ValueError("Invalid extension")
    now=int(time.time() if now is None else now)
    # Same extension within a minute receives the same bounded credential,
    # not an unlimited series of distinct quota identities.
    expires=(now//60)*60+TTL_SECONDS
    username=f"{expires}:pbx-{extension}"
    credential=base64.b64encode(hmac.digest(secret,username.encode("ascii"),"sha1")).decode("ascii")
    return {"ice_servers":[{"urls":[url],"username":username,"credential":credential}],
            "ice_transport_policy":"relay" if relay_only else "all","turn_expires_at":expires}
