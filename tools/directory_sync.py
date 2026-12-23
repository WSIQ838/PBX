"""Review and explicitly apply an exact directory CSV through loopback HTTPS.

Works with approved Graph/HubSpot/manual CSV snapshots. Never deletes contacts,
schedules writes, sends calls or logs contact details or credentials. A plan is
private and bound to current PBX directory state by the server's digest.
"""
from __future__ import annotations
import argparse
import hashlib
import http.client
import csv
import io
import json
import re
import ssl
import urllib.error
import urllib.request

from calendar_presence_connector import NoRedirect,decode_json,pbx_endpoint,PBX_PATH
from microsoft_directory_connector import private_bytes,output_path,exclusive

TOKEN=re.compile(r"(?:[a-f0-9]{64}|pbxs_[A-Za-z0-9_-]{43})")
DIGEST=re.compile(r"[a-f0-9]{64}")
MODES=("add-only","update-names")
KEYS=("add","update","unchanged","conflict")
ENDPOINT="/api/shared-contacts/import/"
MAX_RESPONSE=256*1024

def origin(value):
    return pbx_endpoint(value).removesuffix(PBX_PATH)

def request(url,token,payload,context):
    req=urllib.request.Request(url,method="POST",data=json.dumps(payload,ensure_ascii=False).encode("utf-8"),
        headers={"Authorization":"Bearer "+token,"Content-Type":"application/json","Accept":"application/json"})
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect(),
                                      urllib.request.HTTPSHandler(context=context))
    with opener.open(req,timeout=10) as response:
        if response.status!=200 or response.geturl()!=url:raise ValueError("Unexpected PBX response")
        data=response.read(MAX_RESPONSE+1)
    if len(data)>MAX_RESPONSE:raise ValueError("Oversized PBX response")
    return decode_json(data)

def input_data(base,token,raw,mode,context):
    if not TOKEN.fullmatch(token) or mode not in MODES or not context.check_hostname or context.verify_mode!=ssl.CERT_REQUIRED:
        raise ValueError("Verified local HTTPS, exact token and import mode required")
    if type(raw)!=bytes or not 0<len(raw)<=65536:raise ValueError("Invalid CSV bytes")
    text=raw.decode("utf-8")
    reader=csv.reader(io.StringIO(text.removeprefix("\ufeff"),newline=""),strict=True)
    if next(reader,None)!=["name","number"]:raise ValueError("Invalid CSV header")
    rows=[];seen=set()
    for row in reader:
        if (len(row)!=2 or len(rows)>=500 or not 1<=len(row[0].strip())<=60 or
            not all(ch.isprintable() for ch in row[0]) or not re.fullmatch(r"\+[1-9][0-9]{6,14}",row[1])
            or row[1] in seen):raise ValueError("Invalid CSV row")
        rows.append((row[0].strip(),row[1]));seen.add(row[1])
    if not rows:raise ValueError("Empty CSV")
    return origin(base),{"csv_text":text,"mode":mode},rows

def verify_plan(plan):
    if (type(plan)!=dict or set(plan)!={"digest","counts","rows","capacity_exceeded","can_apply"}
        or not isinstance(plan["digest"],str) or not DIGEST.fullmatch(plan["digest"])
        or type(plan["counts"])!=dict or set(plan["counts"])!=set(KEYS)
        or any(type(v)!=int or not 0<=v<=500 for v in plan["counts"].values())
        or type(plan["rows"])!=list or not 1<=len(plan["rows"])<=500
        or type(plan["capacity_exceeded"])!=bool or type(plan["can_apply"])!=bool):
        raise ValueError("Unexpected PBX preview")
    counts=dict.fromkeys(KEYS,0);numbers=set()
    for row in plan["rows"]:
        if (type(row)!=dict or set(row)!={"number","name","current_name","action"} or row["action"] not in KEYS
            or not isinstance(row["number"],str) or not re.fullmatch(r"\+[1-9][0-9]{6,14}",row["number"])
            or row["number"] in numbers or not isinstance(row["name"],str) or not 1<=len(row["name"])<=60
            or not all(ch.isprintable() for ch in row["name"]) or
            (row["current_name"] is not None and (not isinstance(row["current_name"],str) or not 1<=len(row["current_name"])<=60
             or not all(ch.isprintable() for ch in row["current_name"])))):
            raise ValueError("Invalid preview row")
        if ((row["action"]=="add")!=(row["current_name"] is None)
            or (row["action"]=="unchanged")!=(row["name"]==row["current_name"])):
            raise ValueError("Preview action inconsistent with current name")
        numbers.add(row["number"]);counts[row["action"]]+=1
    can=not plan["capacity_exceeded"] and not counts["conflict"] and bool(counts["add"]+counts["update"])
    if counts!=plan["counts"] or plan["can_apply"]!=can:raise ValueError("Inconsistent PBX preview")
    return plan

def preview(base,token,raw,mode,context,transport=request):
    base,payload,rows=input_data(base,token,raw,mode,context)
    plan=verify_plan(transport(base+ENDPOINT+"preview",token,payload,context))
    if [(row["name"],row["number"]) for row in plan["rows"]]!=rows or (mode=="add-only" and plan["counts"]["update"]) or (mode=="update-names" and plan["counts"]["conflict"]):
        raise ValueError("Preview does not match exact normalized CSV and policy")
    return {"version":1,"origin":base,"csv_sha256":hashlib.sha256(raw).hexdigest(),"mode":mode,"plan":plan}

def apply(base,token,raw,reviewed,confirmed_digest,context,transport=request):
    if (type(reviewed)!=dict or set(reviewed)!={"version","origin","csv_sha256","mode","plan"}
        or reviewed["version"]!=1 or reviewed["origin"]!=origin(base)
        or reviewed["csv_sha256"]!=hashlib.sha256(raw).hexdigest()
        or not DIGEST.fullmatch(confirmed_digest) or verify_plan(reviewed["plan"])["digest"]!=confirmed_digest
        or not reviewed["plan"]["can_apply"]):raise ValueError("Reviewed plan or explicit confirmation does not match")
    # Re-read exact current plan. A concurrent modification after this request
    # is also refused by the existing transactional server apply endpoint.
    current=preview(base,token,raw,reviewed["mode"],context,transport)
    if current!=reviewed:raise ValueError("Directory changed, review a new preview")
    base,payload,_=input_data(base,token,raw,reviewed["mode"],context)
    expected=reviewed["plan"]["counts"]
    # No automatic retry: an ambiguous response may have committed already.
    result=transport(base+ENDPOINT+"apply",token,{**payload,"digest":confirmed_digest},context)
    if (type(result)!=dict or set(result)!={"contacts","counts"}
        or result["counts"]!=expected or type(result["contacts"])!=list or len(result["contacts"])>500):
        raise ValueError("Apply response unconfirmed")
    return expected

def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pbx-origin",default="https://127.0.0.1:8445")
    parser.add_argument("--pbx-ca-file",required=True)
    parser.add_argument("--pbx-token-file",required=True)
    parser.add_argument("--csv",required=True)
    parser.add_argument("--mode",choices=MODES,default="add-only")
    action=parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--preview-output")
    action.add_argument("--apply-plan")
    parser.add_argument("--confirm-digest")
    args=parser.parse_args(argv)
    applying=False
    try:
        token=private_bytes(args.pbx_token_file,100).decode("ascii").rstrip("\r\n")
        raw=private_bytes(args.csv,65536);context=ssl.create_default_context(cafile=args.pbx_ca_file)
        if args.preview_output and not args.confirm_digest:
            path=output_path(args.preview_output,".json")
            result=preview(args.pbx_origin,token,raw,args.mode,context)
            exclusive(path,json.dumps(result,ensure_ascii=False,indent=2).encode("utf-8"))
            summary={"result":"preview-ready-for-review","counts":result["plan"]["counts"],"can_apply":result["plan"]["can_apply"]}
        elif args.apply_plan and args.confirm_digest:
            reviewed=decode_json(private_bytes(args.apply_plan,MAX_RESPONSE))
            applying=True
            counts=apply(args.pbx_origin,token,raw,reviewed,args.confirm_digest,context)
            summary={"result":"applied","counts":counts}
        else:raise ValueError("Exact plan and explicit confirmation required")
    except (OSError,ValueError,TypeError,KeyError,UnicodeError,RecursionError,csv.Error,http.client.HTTPException):
        print(json.dumps({"result":"apply-not-confirmed-review-current-directory" if applying else "preview-refused","exit_code":1}))
        return 1
    print(json.dumps({**summary,"exit_code":0}));return 0

if __name__=="__main__":raise SystemExit(main())
