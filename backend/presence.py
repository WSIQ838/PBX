"""Coarse directory states from a fresh matching engine report; no contacts or call metadata."""
from pathlib import Path
import re
from engine_status import engine_status, deployment_status

ENDPOINT = re.compile(r"^\s*Endpoint:\s+([1-9][0-9]{2,3})(?:/\S+)?\s+(Not in use|In use|Ringing|On hold|Busy|Unavailable|Invalid|Unknown)\s+\d+\s+of\s+(?:inf|\d+)\s*$",re.M)
STATES={"Not in use":"idle","In use":"busy","Ringing":"busy","On hold":"busy","Busy":"busy","Unavailable":"unavailable","Invalid":"unknown","Unknown":"unknown"}


def coarse_presence(path:Path, generated:Path, revision:int, network:dict, opted_in:set[str]):
    if not opted_in:return {}
    if deployment_status(path,generated,revision,network)["status"]!="startup-matched":
        return {}
    report=engine_status(path)
    if report["status"]!="recent":return {}
    text=report["report"]
    if "=== SIP endpoints ===" not in text or "=== SIP contacts ===" not in text:return {}
    section=text.split("=== SIP endpoints ===",1)[1].split("=== SIP contacts ===",1)[0]
    result={}
    for match in ENDPOINT.finditer(section):
        if match[1] in opted_in:result[match[1]]=STATES[match[2]]
    return result
