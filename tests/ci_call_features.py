"""Native internal DTMF transfer and isolated parking call acceptance.

Only runs in a dedicated, disposable CI lab with fixed synthetic extensions;
never dials or accepts a carrier, external number, or arbitrary SIP target.
"""
import os
import re
import time
from threading import Event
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
    scenario=os.environ.get("PBX_CI_FEATURE_SCENARIO")
    if (set(phones)!={str(n) for n in range(101,108)} or cfg["trunk"] is not None
       or cfg["additional_trunks"] or cfg["inbound"] or cfg["outbound"] or cfg["recording"]["enabled"]
       or state["generated_revision"]!=state["revision"]):
        raise RuntimeError("Unexpected disposable feature routing configuration")
    transfer_members={n for n,e in phones.items() if e["internal_transfer"]}
    if scenario in ("transfer","attended-transfer","parking","second-lot","parking-timeout"):
        if (transfer_members!={"101"} or cfg["ring_groups"] or cfg["queues"] or
            cfg["parking"]["members"]!=["104","105","106"] or cfg["parking"]["timeout"]!=(30 if scenario=="parking-timeout" else 90)
            or len(cfg["additional_parking"])!=1 or cfg["additional_parking"][0]["base"]!=720
            or cfg["additional_parking"][0]["members"]!=["102","107"]):
            raise RuntimeError("Unexpected direct/parking fixture")
    elif scenario in ("group-transfer","queue-transfer"):
        routes=cfg["ring_groups"] if scenario=="group-transfer" else cfg["queues"]
        other=cfg["queues"] if scenario=="group-transfer" else cfg["ring_groups"]
        if (transfer_members!={"102"} or cfg["parking"] is not None or cfg["additional_parking"] or other
            or len(routes)!=1 or routes[0]["number"]!=("210" if scenario=="group-transfer" else "211")
            or routes[0]["members"]!=["102"] or not routes[0]["agent_transfer"]):
            raise RuntimeError("Unexpected service transfer fixture")
    elif scenario=="pickup":
        if (transfer_members or cfg["parking"] is not None or cfg["additional_parking"] or cfg["queues"] or cfg["ring_groups"]
            or {n:e["pickup_group"] for n,e in phones.items() if e["pickup_group"]}!={"102":1,"103":1}):
            raise RuntimeError("Unexpected pickup fixture")
    else:raise RuntimeError("Unknown feature fixture")
    return host,{str(n):secret for n,secret in zip(range(101,108),secrets)}


def connect(pool,caller,callee,target):
    answer=pool.submit(callee.answer)
    remote,to=caller.start_call(target)
    dialog,tag=answer.result(timeout=14)
    return remote,to,dialog,tag


def transfer(host,passwords,attended=False):
    a,b,c=(TestUA(host,passwords[n],n) for n in ("101","102","103"))
    try:
        for u in (a,b,c):u.register()
        with ThreadPoolExecutor(max_workers=2) as pool:
            remote,to,b_dialog,b_tag=connect(pool,a,b,"102")
            paired_media(a,b,[(a,a.callid,a.tag),(b,b_dialog,b_tag)])
            incoming=pool.submit(c.answer)
            a.feature_digits("*2" if attended else "#1")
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
            if attended:
                paired_media(a,c,[(a,a.callid,a.tag),(c,c_dialog,c_tag)])
                a.end_call(remote,to)
            else:a.answer_bye(a.callid,a.tag)
            paired_media(b,c,[(b,b_dialog,b_tag),(c,c_dialog,c_tag)])
            bye=pool.submit(b.answer_bye,b_dialog,b_tag)
            c.end_incoming()
            bye.result(timeout=10)
            print("Native "+("attended" if attended else "blind")+" transfer reached extension 103 with two-way RTP to original callee")
        for u in (a,b,c):u.register(expires=0)
    finally:
        for u in (a,b,c):u.close()



def service_transfer(host,passwords,target):
    a,b,c=(TestUA(host,passwords[n],n) for n in ("101","102","103"))
    try:
        for u in (a,b,c):u.register()
        with ThreadPoolExecutor(max_workers=2) as pool:
            remote,to,b_dialog,b_tag=connect(pool,a,b,target)
            paired_media(a,b,[(a,a.callid,a.tag),(b,b_dialog,b_tag)])
            incoming=pool.submit(c.answer)
            b.feature_digits("#1")
            deadline=time.monotonic()+2
            while time.monotonic()<deadline:
                a.pcm(bytes([0xff])*160);b.pcm(bytes([0xff])*160)
                a.pump_dialog(a.callid,a.tag);b.pump_dialog(b_dialog,b_tag);time.sleep(.02)
            b.feature_digits("103")
            deadline=time.monotonic()+14
            while not incoming.done() and time.monotonic()<deadline:
                a.pump_dialog(a.callid,a.tag);time.sleep(.05)
            c_dialog,c_tag=incoming.result(timeout=1)
            b.answer_bye(b_dialog,b_tag)
            paired_media(a,c,[(a,a.callid,a.tag),(c,c_dialog,c_tag)])
            bye=pool.submit(a.answer_bye,a.callid,a.tag)
            c.end_incoming()
            bye.result(timeout=10)
            print(f"Native service {target} answering agent transferred caller to 103 with two-way RTP and clean disconnect")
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


def second_lot(host,passwords):
    a,b,other=(TestUA(host,passwords[n],n) for n in ("102","107","104"))
    retriever=None
    try:
        for u in (a,b,other):u.register()
        with ThreadPoolExecutor(max_workers=2) as pool:
            remote,to,b_dialog,b_tag=connect(pool,a,b,"107")
            paired_media(a,b,[(a,a.callid,a.tag),(b,b_dialog,b_tag)])
            a.feature_digits("#72")
            a.answer_bye(a.callid,a.tag)
            other.start_call("721",expect_rejected=True)
            a.register(expires=0)
            retriever=TestUA(host,passwords["102"],"102")
            retriever.register()
            remote,to=retriever.start_call("721")
            paired_media(retriever,b,[(retriever,retriever.callid,retriever.tag),(b,b_dialog,b_tag)])
            bye=pool.submit(b.answer_bye,b_dialog,b_tag)
            retriever.end_call(remote,to);bye.result(timeout=10)
            print("Native second lot 720 rejected cross-lot access and retrieved 721 with two-way RTP")
        for u in (retriever,b,other):u.register(expires=0)
    finally:
        for u in (a,b,other,retriever):
            if u:u.close()


def pickup(host,passwords):
    a,b,c,outsider=(TestUA(host,passwords[n],n) for n in ("101","102","103","104"))
    try:
        for u in (a,b,c,outsider):u.register()
        ready=Event()
        with ThreadPoolExecutor(max_workers=2) as pool:
            ringing=pool.submit(b.ring_until_cancel,ready)
            original=pool.submit(a.start_call,"102")
            if not ready.wait(6):raise RuntimeError("Synthetic extension never rang")
            outsider.start_call("*8",expect_rejected=True)
            remote,to=c.start_call("*8")
            orig_remote,orig_to=original.result(timeout=9)
            ringing.result(timeout=9)
            paired_media(a,c,[(a,a.callid,a.tag),(c,c.callid,c.tag)])
            bye=pool.submit(a.answer_bye,a.callid,a.tag)
            c.end_call(remote,to);bye.result(timeout=10)
            print("Native ringing-call pickup rejected unassigned phone and connected the original caller to its approved group member with two-way RTP")
        for u in (a,b,c,outsider):u.register(expires=0)
    finally:
        for u in (a,b,c,outsider):u.close()


def parking_timeout(host,passwords):
    a,b=(TestUA(host,passwords[n],n) for n in ("104","105"))
    fallback=None
    try:
        for u in (a,b):u.register()
        with ThreadPoolExecutor(max_workers=2) as pool:
            remote,to,b_dialog,b_tag=connect(pool,a,b,"105")
            paired_media(a,b,[(a,a.callid,a.tag),(b,b_dialog,b_tag)])
            start=time.monotonic()
            a.feature_digits("#72")
            a.answer_bye(a.callid,a.tag)
            a.register(expires=0)
            fallback=TestUA(host,passwords["104"],"104");fallback.register()
            # The exact configured timeout is 30 seconds. Keep the fixture's
            # hold dialog responsive, then start listening before expiry.
            deadline=start+23
            while time.monotonic()<deadline:
                b.pump_dialog(b_dialog,b_tag);time.sleep(.05)
            answering=pool.submit(fallback.answer)
            while not answering.done() and time.monotonic()<start+44:
                b.pump_dialog(b_dialog,b_tag);time.sleep(.05)
            f_dialog,f_tag=answering.result(timeout=1)
            if time.monotonic()<start+28:raise RuntimeError("Parking returned too early")
            paired_media(fallback,b,[(fallback,f_dialog,f_tag),(b,b_dialog,b_tag)])
            bye=pool.submit(b.answer_bye,b_dialog,b_tag)
            fallback.end_incoming();bye.result(timeout=10)
            print("Native parking timed out to configured member with matching two-way RTP and clean teardown")
        for u in (fallback,b):u.register(expires=0)
    finally:
        for u in (a,b,fallback):
            if u:u.close()


if __name__=="__main__":
    host,passwords=fixture()
    scenario=os.environ.get("PBX_CI_FEATURE_SCENARIO")
    if scenario=="transfer":transfer(host,passwords)
    elif scenario=="attended-transfer":transfer(host,passwords,attended=True)
    elif scenario=="parking":parking(host,passwords)
    elif scenario=="group-transfer":service_transfer(host,passwords,"210")
    elif scenario=="queue-transfer":service_transfer(host,passwords,"211")
    elif scenario=="second-lot":second_lot(host,passwords)
    elif scenario=="pickup":pickup(host,passwords)
    elif scenario=="parking-timeout":parking_timeout(host,passwords)
    else:raise SystemExit("Unknown synthetic scenario")
