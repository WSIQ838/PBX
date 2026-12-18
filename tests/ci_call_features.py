"""Native internal DTMF transfer and isolated parking call acceptance.

Only runs in a dedicated, disposable CI lab with fixed synthetic extensions;
never dials or accepts a carrier, external number, or arbitrary SIP target.
"""
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from ci_sip import TestUA, check_fixture, management, paired_media


def fixture():
    host,p1,p2,p3=check_fixture()
    secrets=[p1,p2,p3]+[os.environ.get(f"PBX_CI_SIP_PASSWORD_{n}","") for n in range(104,108)]
    if not all(re.fullmatch(r"[a-f0-9]{48}",s) for s in secrets) or len(set(secrets))!=7:
        raise RuntimeError("Dedicated feature lab requires seven distinct synthetic credentials")
    state=management("/api/state")
    cfg=state["config"]
    phones={e["number"]:e for e in cfg["extensions"]}
    if (set(phones)!={str(n) for n in range(101,108)} or cfg["trunk"] is not None
       or cfg["additional_trunks"] or cfg["inbound"] or cfg["outbound"] or cfg["recording"]["enabled"]
       or cfg["ring_groups"] or cfg["queues"] or state["generated_revision"]!=state["revision"]
       or {n for n,e in phones.items() if e["internal_transfer"]}!={"101"}
       or cfg["parking"]["members"]!=["104","105","106"]
       or len(cfg["additional_parking"])!=1 or cfg["additional_parking"][0]["base"]!=720
       or cfg["additional_parking"][0]["members"]!=["102","107"]):
        raise RuntimeError("Unexpected disposable feature routing configuration")
    return host,{str(n):secret for n,secret in zip(range(101,108),secrets)}


def connect(pool,caller,callee,target):
    answer=pool.submit(callee.answer)
    remote,to=caller.start_call(target)
    dialog,tag=answer.result(timeout=14)
    return remote,to,dialog,tag


def transfer(host,passwords):
    a,b,c=(TestUA(host,passwords[n],n) for n in ("101","102","103"))
    try:
        for u in (a,b,c):u.register()
        with ThreadPoolExecutor(max_workers=2) as pool:
            remote,to,b_dialog,b_tag=connect(pool,a,b,"102")
            paired_media(a,b,[(a,a.callid,a.tag),(b,b_dialog,b_tag)])
            incoming=pool.submit(c.answer)
            a.feature_digits("#1")
            # Give the native feature prompt time to play before entering digits.
            deadline=time.monotonic()+2
            while time.monotonic()<deadline:
                a.pcm(bytes([0xff])*160);b.pcm(bytes([0xff])*160)
                a.pump_dialog(a.callid,a.tag);b.pump_dialog(b_dialog,b_tag);time.sleep(.02)
            a.feature_digits("103")
            deadline=time.monotonic()+14
            while not incoming.done() and time.monotonic()<deadline:
                b.pump_dialog(b_dialog,b_tag);time.sleep(.05)
            c_dialog,c_tag=incoming.result(timeout=1)
            a.answer_bye(a.callid,a.tag)
            paired_media(b,c,[(b,b_dialog,b_tag),(c,c_dialog,c_tag)])
            bye=pool.submit(b.answer_bye,b_dialog,b_tag)
            c.end_incoming()
            bye.result(timeout=10)
            print("Native blind transfer reached extension 103 with two-way RTP to original callee")
        for u in (a,b,c):u.register(expires=0)
    finally:
        for u in (a,b,c):u.close()


def parking(host,passwords):
    a,b,c,outsider=(TestUA(host,passwords[n],n) for n in ("104","105","106","107"))
    try:
        for u in (a,b,c,outsider):u.register()
        with ThreadPoolExecutor(max_workers=2) as pool:
            remote,to,b_dialog,b_tag=connect(pool,a,b,"105")
            paired_media(a,b,[(a,a.callid,a.tag),(b,b_dialog,b_tag)])
            a.feature_digits("#72")
            # Native parking announces the first empty slot in the default lot.
            a.answer_bye(a.callid,a.tag)
            outsider.start_call("701",expect_rejected=True)
            remote,to=c.start_call("701")
            paired_media(c,b,[(c,c.callid,c.tag),(b,b_dialog,b_tag)])
            bye=pool.submit(b.answer_bye,b_dialog,b_tag)
            c.end_call(remote,to)
            bye.result(timeout=10)
            print("Native internal parking rejected cross-lot retrieval, then retrieved slot 701 with two-way RTP and orderly disconnect")
        for u in (a,b,c,outsider):u.register(expires=0)
    finally:
        for u in (a,b,c,outsider):u.close()


if __name__=="__main__":
    host,passwords=fixture()
    scenario=os.environ.get("PBX_CI_FEATURE_SCENARIO")
    if scenario=="transfer":transfer(host,passwords)
    elif scenario=="parking":parking(host,passwords)
    else:raise SystemExit("Unknown synthetic scenario")
