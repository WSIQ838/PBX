"""Native internal DTMF transfer and isolated parking call acceptance.

Only runs in a dedicated, disposable CI lab with fixed synthetic extensions;
never dials or accepts a carrier, external number, or arbitrary SIP target.
"""
import io
import json
import os
import secrets
import struct
import urllib.request
import urllib.error
import wave
import re
import time
from pathlib import Path
from threading import Event
from concurrent.futures import ThreadPoolExecutor
from ci_sip import TestUA, check_fixture, management, paired_media, parse_request, auth, negotiated_media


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
            cfg["parking"]["members"]!=["104","105","106"] or cfg["parking"]["timeout"]!=(30 if scenario=="parking-timeout" else 90) or cfg["parking"]["fallback"]!=("106" if scenario=="parking-timeout" else "104")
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
    elif scenario=="native-refer":
        if (transfer_members or {n for n,e in phones.items() if e.get("native_refer")}!={"101"}
            or cfg["parking"] is not None or cfg["additional_parking"] or cfg["ring_groups"] or cfg["queues"]
            or cfg["conferences"] or cfg["mailboxes"] or cfg["auto_attendants"] or cfg["business_hours"]
            or cfg["active_call_members"] or cfg["recording"]["queue_numbers"]):
            raise RuntimeError("Unexpected isolated native REFER fixture")
    elif scenario=="pickup":
        if (transfer_members or cfg["parking"] is not None or cfg["additional_parking"] or cfg["queues"] or cfg["ring_groups"]
            or {n:e["pickup_group"] for n,e in phones.items() if e["pickup_group"]}!={"102":1,"103":1}):
            raise RuntimeError("Unexpected pickup fixture")
    elif scenario=="queue-hold-music":
        queues=cfg["queues"]
        if (transfer_members or cfg["parking"] is not None or cfg["additional_parking"] or cfg["ring_groups"]
            or cfg["conferences"] or cfg["recording"]["queue_numbers"]
            or len(queues)!=1 or queues[0]["number"]!="211" or queues[0]["members"]!=["102"]
            or not re.fullmatch(r"custom-[a-f0-9]{64}",queues[0]["hold_music"])
            or queues[0]["agent_transfer"] or queues[0]["max_wait"]!=25
            or not queues[0]["historical_statistics"] or not queues[0]["agent_statistics"] or not queues[0]["live_wallboard"]):
            raise RuntimeError("Unexpected queue hold audio fixture")
    elif scenario=="ivr-playback":
        menus=cfg["auto_attendants"]
        if (transfer_members or cfg["parking"] is not None or cfg["additional_parking"] or cfg["ring_groups"]
            or cfg["queues"] or cfg["conferences"] or cfg["mailboxes"] or cfg["business_hours"]
            or len(menus)!=1 or menus[0]["number"]!="210" or menus[0]["choices"]!=[{"digit":"1","destination":"102"}]
            or menus[0]["fallback"]!="103" or menus[0]["timeout"]!=8
            or not re.fullmatch(r"custom-[a-f0-9]{64}",menus[0]["prompt"])):
            raise RuntimeError("Unexpected IVR playback fixture")
    elif scenario=="blf":
        if (transfer_members or cfg["parking"] is not None or cfg["additional_parking"] or cfg["ring_groups"]
            or cfg["queues"] or cfg["conferences"] or cfg["mailboxes"] or cfg["auto_attendants"] or cfg["business_hours"]
            or {n:e["blf_targets"] for n,e in phones.items() if e["blf_targets"]}!={"101":["102","103"]}
            or {n for n,e in phones.items() if e["share_blf"]}!={"102"}):
            raise RuntimeError("Unexpected BLF fixture")
    elif scenario in ("voicemail-deposit","voicemail-mail"):
        boxes={m["extension"]:m for m in cfg["mailboxes"]}
        if (transfer_members or cfg["parking"] is not None or cfg["additional_parking"] or cfg["ring_groups"]
            or cfg["queues"] or cfg["conferences"] or cfg["auto_attendants"] or cfg["business_hours"]
            or {n for n,e in phones.items() if e["do_not_disturb"]}!={"102"}
            or set(boxes)!={"102","103"} or any(not m["web_access"] for m in boxes.values())
            or boxes["103"]["email"] or boxes["103"]["email_attachment"]
            or (boxes["102"]["email"] or "")!=("mailbox@example.invalid" if scenario=="voicemail-mail" else "")
            or boxes["102"]["email_attachment"]!=(scenario=="voicemail-mail")
            or not boxes["102"]["web_manage"] or boxes["103"]["web_manage"]):
            raise RuntimeError("Unexpected voicemail deposit fixture")
    elif scenario in ("hosted-conference","conference-kick","conference-audio"):
        rooms=cfg["conferences"]
        if (transfer_members or cfg["parking"] is not None or cfg["additional_parking"] or cfg["queues"] or cfg["ring_groups"]
            or len(rooms)!=1 or rooms[0]["number"]!="201" or rooms[0]["access_mode"]!="members-only"
            or rooms[0]["members"]!=["101","102","104"] or rooms[0]["hosts"]!=["101"]
            or not rooms[0]["moderator_controls"] or not rooms[0]["participant_controls"]
            or rooms[0]["moderator_participant_removal"]!=(scenario=="conference-kick")
            or rooms[0]["moderator_participant_audio"]!=(scenario=="conference-audio")
            or rooms[0]["booking_only"] or rooms[0]["join_window_enabled"] or rooms[0]["join_muted"]):
            raise RuntimeError("Unexpected hosted conference fixture")
    elif scenario=="booking-gate":
        rooms={r["number"]:r for r in cfg["conferences"]}
        if (transfer_members or cfg["parking"] is not None or cfg["additional_parking"] or cfg["queues"] or cfg["ring_groups"]
            or set(rooms)!={"201","202","204"}
            or any(r["access_mode"]!="members-only" or r["members"]!=["101","102"] or r["hosts"] or not r["booking_only"]
                   or r["join_timezone"]!="UTC" or len(r["bookings"])!=1 or r["join_muted"] for r in rooms.values())
            or not rooms["201"]["moderator_controls"]):
            raise RuntimeError("Unexpected booking gate fixture")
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



class ReferUA(TestUA):
    def __init__(self,*args):
        super().__init__(*args)
        self.refer_results=[]
        self.refer_bye=False

    def handle_auxiliary(self,request):
        method,_,headers,body=request
        if method=="NOTIFY" and headers["call-id"]==self.callid and headers.get("event","").split(";")[0]=="refer":
            self.response(200,"OK",headers,self.tag)
            match=re.match(r"SIP/2.0 ([0-9]{3})",body)
            if match:self.refer_results.append(int(match[1]))
        elif method=="BYE" and headers["call-id"]==self.callid:
            self.response(200,"OK",headers,self.tag)
            self.refer_bye=True
        elif method in ("INVITE","UPDATE") and headers["call-id"]==self.callid:
            if body:self.rtp.connect(negotiated_media(body,self.host))
            self.response(200,"OK",headers,self.tag,self.offer() if body else "")
        else:super().handle_auxiliary(request)

    def refer(self,remote,to,target):
        if target not in ("103","104","999"):raise ValueError("Only synthetic REFER targets")
        extra=(f"Refer-To: <sip:{target}@{self.host}>",)
        p=self.send("REFER",remote,3,self.branch(),to=to,extra=extra)
        code,headers,_=self.final(3,"REFER",p)
        if code in (401,407):
            challenge=headers.get("www-authenticate")
            if not challenge:raise RuntimeError("Unexpected REFER authentication challenge")
            digest=auth(challenge,self.user,self.password,"REFER",remote)
            p=self.send("REFER",remote,4,self.branch(),to=to,authorization=digest,extra=extra)
            code,_,_=self.final(4,"REFER",p)
        return code

    def poll_refer(self):
        self.signal.setblocking(False)
        try:
            while True:
                try:packet=self.signal.recv(32768)
                except BlockingIOError:break
                request=parse_request(packet)
                if request:self.handle_auxiliary(request)
        finally:self.signal.settimeout(.5)

    def finish(self,remote,to):
        p=self.send("BYE",remote,10,self.branch(),to=to)
        code,h,_=self.final(10,"BYE",p)
        if code==401:
            digest=auth(h["www-authenticate"],self.user,self.password,"BYE",remote)
            p=self.send("BYE",remote,11,self.branch(),to=to,authorization=digest)
            code,_,_=self.final(11,"BYE",p)
        if code!=200:raise RuntimeError("Native REFER fixture BYE failed")


def native_refer(host,passwords):
    # Positive and negative cases use separate dialogs and fixed private
    # destinations. No arbitrary URI or external network is contacted.
    a,b,c=(ReferUA(host,passwords[n],n) for n in ("101","102","103"))
    try:
        for u in (a,b,c):u.register()
        with ThreadPoolExecutor(max_workers=2) as pool:
            # Non-enabled caller cannot originate native transfer.
            r,t,cd,ct=connect(pool,b,c,"103")
            code=b.refer(r,t,"104")
            if code<400:raise RuntimeError("Unapproved handset native REFER accepted")
            paired_media(b,c,[(b,b.callid,b.tag),(c,cd,ct)])
            bye=pool.submit(c.answer_bye,cd,ct);b.finish(r,t);bye.result(timeout=10)
            # Approved caller still cannot transfer to an unknown number.
            r,t,bd,bt=connect(pool,a,b,"102")
            a.refer_results=[];a.refer_bye=False
            code=a.refer(r,t,"999")
            deadline=time.monotonic()+6
            while code<400 and not any(x>=200 for x in a.refer_results) and time.monotonic()<deadline:
                a.poll_refer();b.pump_dialog(bd,bt);time.sleep(.05)
            if code<400 and not any(x>=400 for x in a.refer_results):
                raise RuntimeError("Unknown REFER target did not receive explicit refusal")
            paired_media(a,b,[(a,a.callid,a.tag),(b,bd,bt)])
            bye=pool.submit(b.answer_bye,bd,bt);a.finish(r,t);bye.result(timeout=10)
            # Real native blind REFER and verified original-callee media.
            r,t,bd,bt=connect(pool,a,b,"102")
            a.refer_results=[];a.refer_bye=False
            paired_media(a,b,[(a,a.callid,a.tag),(b,bd,bt)])
            incoming=pool.submit(c.answer)
            code=a.refer(r,t,"103")
            if code not in (200,202):raise RuntimeError(f"Approved native REFER refused: {code}")
            deadline=time.monotonic()+14
            while not incoming.done() and time.monotonic()<deadline:
                a.poll_refer();b.pump_dialog(bd,bt);time.sleep(.05)
            cd,ct=incoming.result(timeout=1)
            # The actual transfer can end the subscription before this
            # simple UDP fixture sees a final NOTIFY. Verify the independent
            # native channel-count report instead of assuming a SIP receipt.
            after=int(time.time());deadline=time.monotonic()+35
            while time.monotonic()<deadline:
                a.poll_refer();b.pump_dialog(bd,bt);c.pump_dialog(cd,ct)
                b.pcm(bytes([0xff])*160);c.pcm(bytes([0xff])*160)
                status=management("/api/engine")
                if (status["status"]=="recent" and status["timestamp"]>after
                        and re.search(r"(?m)^2 active channels?\b",status["report"])):
                    break
                time.sleep(.15)
            else:raise RuntimeError("Native REFER did not confirm two surviving engine channels")
            print("Native transfer confirmed through independent engine count; NOTIFY statuses="+str(a.refer_results)+"; transferor BYE observed="+str(a.refer_bye))
            paired_media(b,c,[(b,bd,bt),(c,cd,ct)])
            bye=pool.submit(b.answer_bye,bd,bt);c.end_incoming();bye.result(timeout=10)
        for u in (a,b,c):u.register(expires=0)
        print("Native SIP REFER accepted exact internal destination; unknown target and unapproved endpoint denied; confirmed original-callee two-way RTP and teardown")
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

def matching_prompt_frames(caller,seconds):
    """Count the fixed, uploaded +/-1000 PCM signature received as PCMU."""
    matched=0
    deadline=time.monotonic()+seconds
    while time.monotonic()<deadline:
        caller.pump_dialog(caller.callid,caller.tag)
        caller.pcm(bytes([0xff])*160)
        time.sleep(.02)
        while True:
            try:frame=caller.rtp.recv(4096)
            except BlockingIOError:break
            if len(frame)==172 and frame[0]==0x80 and frame[1]&0x7f==0:
                payload=frame[12:]
                if sum(x in (0xce,0x4e) for x in payload)>=150 and 0xce in payload and 0x4e in payload:
                    matched+=1
    return matched


def queue_hold_music(host,passwords):
    """Verify custom WAV reaches a waiting caller, before an agent answers."""
    caller,agent=(TestUA(host,passwords[n],n) for n in ("101","102"))
    try:
        # Require an initialized history cursor before originating the call.
        for _ in range(24):
            r=management("/api/queue-history?queue=211")
            wall=management("/api/queue-wallboard")
            hourly=management("/api/queue-hourly?queue=211")
            cohort=management("/api/queue-cohort?queue=211")
            if r["status"]=="ready" and not r["rows"] and wall["status"]=="ready" and hourly["status"]=="ready" and not hourly["rows"] and cohort["status"]=="ready" and not cohort["rows"]:
                assert len(wall["queues"])==1 and wall["queues"][0]["queue"]=="211"
                assert wall["queues"][0]["waiting"]==wall["queues"][0]["longest_wait_seconds"]==0
                break
            time.sleep(2)
        else:raise RuntimeError("Native queue archive not ready before call")
        time.sleep(1.1)  # The cohort excludes the entire policy-activation second.
        caller.register();agent.register()
        with ThreadPoolExecutor(max_workers=1) as pool:
            ringing=Event()
            unanswered=pool.submit(agent.ring_until_cancel,ringing)
            remote,to=caller.start_call("211")
            try:
                if not ringing.wait(5):raise RuntimeError("Expected agent to ring")
                matched=matching_prompt_frames(caller,3)
                if matched<20:raise RuntimeError(f"Insufficient custom waiting audio RTP frames: {matched}")
                print(f"Native queue waiting caller received {matched} matching synthetic custom audio frames")
                for _ in range(8):
                    wall=management("/api/queue-wallboard")
                    row=wall["queues"][0] if wall["status"]=="ready" and len(wall["queues"])==1 else {}
                    if row.get("waiting")==1 and row.get("longest_wait_seconds",0)>=1:break
                    matching_prompt_frames(caller,1)
                else:raise RuntimeError("Native wallboard missed the waiting caller")
                assert 1<=row["longest_wait_seconds"]<25 and sum(row["agents"].values())==1
                assert set(row)=={"queue","name","waiting","longest_wait_seconds","agents"}
                assert "PJSIP/" not in json.dumps(wall)
                print("Native aggregate wallboard observed one waiting caller, measured wait and one agent state; no channel identity")
            finally:caller.end_call(remote,to)
            unanswered.result(timeout=10)
        for _ in range(10):
            wall=management("/api/queue-wallboard")
            if wall["status"]=="ready" and wall["queues"][0]["waiting"]==wall["queues"][0]["longest_wait_seconds"]==0:break
            time.sleep(1)
        else:raise RuntimeError("Native wallboard did not clear the waiting caller")
        print("Native queue wallboard cleared after caller hangup")
        caller.register(expires=0);agent.register(expires=0)
        # A real unanswered queue call generates native ABANDON on caller BYE.
        for _ in range(24):
            rolling=management("/api/queue-report")
            daily=management("/api/queue-history?queue=211")
            q=next((q for q in rolling["queues"] if q["queue"]=="211"),{})
            period=next((q for q in daily["period_rows"] if not q["agent"]),{})
            hourly=management("/api/queue-hourly?queue=211")
            hours=hourly["rows"]
            sample=management("/api/queue-cohort?queue=211")
            cohort_row=sample["rows"][0] if sample["status"]=="ready" and len(sample["rows"])==1 else {}
            if (q.get("abandoned_wait_samples")==1 and period.get("abandoned_wait_samples")==1
                    and hourly["status"]=="ready" and sum(h["abandoned_wait_samples"] for h in hours)==1
                    and cohort_row.get("matched")==1):break
            time.sleep(2)
        else:raise RuntimeError("Native ABANDON wait not published to both reports")
        for r in (q,period):
            assert r["entered"]==1 and r["connected"]==0 and r["abandoned"]==1
            assert 1<=r["abandoned_wait_seconds"]<25
            assert r["abandoned_over_30"]==r["abandoned_over_60"]==0
        assert q["abandoned_wait_seconds"]==period["abandoned_wait_seconds"]
        assert sum(h["entered"] for h in hours)==1 and sum(h["connected"] for h in hours)==0
        assert sum(h["abandoned"] for h in hours)==1
        assert sum(h["abandoned_wait_seconds"] for h in hours)==period["abandoned_wait_seconds"]
        assert all("agent" not in h for h in hours)
        assert cohort_row["abandoned"]==cohort_row["matched"]==1 and cohort_row["answered"]==0
        assert cohort_row["service_30_percent"]==cohort_row["service_60_percent"]==0
        assert cohort_row["ambiguous"]==cohort_row["orphan"]==cohort_row["unresolved"]==0
        assert "PJSIP/" not in json.dumps(sample)
        print("Native matched entry-to-abandon cohort reports one final miss, no caller ID")
        print("Native abandoned queue call: rolling, daily/period and hourly wait sample matched, no agent answered")
    finally:
        caller.close();agent.close()


def ivr_playback(host,passwords):
    caller,member,fallback=(TestUA(host,passwords[n],n) for n in ("101","102","103"))
    try:
        caller.register()
        with ThreadPoolExecutor(max_workers=1) as pool:
            for digit,agent in ((1,member),(2,fallback)):
                # Register only the intended destination immediately before each call
                # and service OPTIONS while the greeting plays.
                agent.register()
                answer=pool.submit(agent.answer)
                remote,to=caller.start_call("210")
                matched=matching_prompt_frames(caller,2.5)
                if matched<20:raise RuntimeError(f"Insufficient uploaded IVR greeting RTP: {matched}")
                caller.consent_digit(digit)
                dialog,tag=answer.result(timeout=13)
                paired_media(caller,agent,[(caller,caller.callid,caller.tag),(agent,dialog,tag)])
                bye=pool.submit(agent.answer_bye,dialog,tag)
                caller.end_call(remote,to);bye.result(timeout=10)
                print(f"Native IVR uploaded greeting ({matched} matching frames) and digit {digit} reached expected phone {agent.user}")
                agent.register(expires=0)
        caller.register(expires=0)
    finally:
        for ua in (caller,member,fallback):ua.close()


class BLFUA(TestUA):
    """Authenticated dialog-info acceptance limited to disposable BLF subjects."""
    def __init__(self,host,password,user):
        if user not in ("101","104"):raise ValueError("Synthetic watcher only")
        super().__init__(host,password,user)
        self.subject=None;self.events=[];self.allowed=False;self.terminated=False

    def handle_auxiliary(self,request):
        method,uri,headers,body=request
        if method!="NOTIFY":return super().handle_auxiliary(request)
        if (not self.allowed or headers["call-id"]!=self.callid or uri!=self.contact[1:-1]
            or headers.get("event","").split(";")[0].lower()!="dialog"
            or headers.get("content-type","").split(";")[0].lower()!="application/dialog-info+xml"
            or len(body)>12000 or "<!DOCTYPE" in body.upper()):
            raise RuntimeError("Unexpected or unauthorized BLF notification")
        from xml.etree import ElementTree as ET
        root=ET.fromstring(body)
        if root.tag.split("}")[-1]!="dialog-info" or not root.get("entity","").startswith(f"sip:{self.subject}@"):
            raise RuntimeError("BLF notification did not describe the authorized subject")
        states=frozenset(el.text for el in root.findall("./{*}dialog/{*}state"))
        if not states<={"trying","proceeding","early","confirmed","terminated"}:
            raise RuntimeError("Unknown BLF dialog state")
        if len(self.events)>=100:raise RuntimeError("Excessive fixture BLF notifications")
        self.events.append(states)
        if headers.get("subscription-state","").split(";")[0]=="terminated":self.terminated=True
        self.response(200,"OK",headers,self.tag)

    def subscribe(self,subject,allowed):
        if subject not in ("102","103") or (allowed and (self.user,subject)!=("101","102")):
            raise ValueError("Fixture BLF subject only")
        self.subject=subject;self.allowed=allowed;self.events=[];self.terminated=False
        self.callid=secrets.token_hex(12)+"@pbx-ci";self.tag=secrets.token_hex(8)
        uri=f"sip:{subject}@{self.host}";to=f"<{uri}>"
        extra=("Event: dialog","Accept: application/dialog-info+xml","Expires: 120")
        p=self.send("SUBSCRIBE",uri,1,self.branch(),to=to,extra=extra)
        code,h,_=self.final(1,"SUBSCRIBE",p)
        if code!=401:raise RuntimeError(f"Expected authenticated BLF subscription challenge, got {code}")
        digest=auth(h["www-authenticate"],self.user,self.password,"SUBSCRIBE",uri)
        p=self.send("SUBSCRIBE",uri,2,self.branch(),to=to,authorization=digest,extra=extra)
        code,h,_=self.final(2,"SUBSCRIBE",p)
        if allowed:
            if code not in (200,202):raise RuntimeError(f"Approved native BLF subscription failed: {code}")
            self.subscription_to=h["to"]
            contact=h.get("contact","")
            match=re.search(r"<([^>]+)>",contact)
            self.subscription_uri=match[1] if match else contact
            if not re.fullmatch(r"sip:(?:[A-Za-z0-9_.+~-]+@)?"+re.escape(self.host)+r"(?::5060)?(?:;transport=[uU][dD][pP])?",self.subscription_uri):
                raise RuntimeError("Unexpected native BLF contact")
        elif code not in (403,404):
            raise RuntimeError(f"Private BLF subscription was not denied: {code}")

    def wait_state(self,active,after=0):
        deadline=time.monotonic()+15
        while time.monotonic()<deadline:
            if len(self.events)>after:
                state=self.events[-1]
                if (active and "confirmed" in state) or (not active and state<={"terminated"}):
                    print("Native approved BLF state verified","busy" if active else "idle")
                    return len(self.events)
            try:packet=self.signal.recv(32768)
            except TimeoutError:continue
            req=parse_request(packet)
            if req:self.handle_auxiliary(req)
        raise RuntimeError(f"Expected native BLF state not observed: {active}, {self.events[-5:]}")

    def unsubscribe(self):
        uri=self.subscription_uri
        extra=("Event: dialog","Accept: application/dialog-info+xml","Expires: 0")
        p=self.send("SUBSCRIBE",uri,3,self.branch(),to=self.subscription_to,extra=extra)
        code,h,_=self.final(3,"SUBSCRIBE",p)
        if code==401:
            digest=auth(h["www-authenticate"],self.user,self.password,"SUBSCRIBE",uri)
            p=self.send("SUBSCRIBE",uri,4,self.branch(),to=self.subscription_to,authorization=digest,extra=extra)
            code,h,_=self.final(4,"SUBSCRIBE",p)
        if code not in (200,202):raise RuntimeError(f"BLF subscription termination failed: {code}")
        deadline=time.monotonic()+8
        while not self.terminated and time.monotonic()<deadline:
            try:packet=self.signal.recv(32768)
            except TimeoutError:continue
            req=parse_request(packet)
            if req:self.handle_auxiliary(req)
        if not self.terminated:raise RuntimeError("Native BLF termination notification not observed")


def blf(host,passwords):
    watcher=BLFUA(host,passwords["101"],"101")
    outsider=BLFUA(host,passwords["104"],"104")
    target=TestUA(host,passwords["102"],"102")
    peer=TestUA(host,passwords["103"],"103")
    try:
        for ua in (watcher,outsider,target,peer):ua.register()
        outsider.subscribe("102",False)
        watcher.subscribe("103",False)
        watcher.subscribe("102",True)
        idle=watcher.wait_state(False)
        with ThreadPoolExecutor(max_workers=2) as pool:
            remote,to,dialog,tag=connect(pool,target,peer,"103")
            busy=watcher.wait_state(True,idle)
            paired_media(target,peer,[(target,target.callid,target.tag),(peer,dialog,tag)])
            target.end_call(remote,to)
            peer.answer_bye(dialog,tag)
        watcher.wait_state(False,busy)
        watcher.unsubscribe()
        print("Native BLF denied unrelated watcher and unshared target, verified idle/busy/idle and unsubscribe")
        for ua in (watcher,outsider,target,peer):ua.register(expires=0)
    finally:
        for ua in (watcher,outsider,target,peer):ua.close()


class MailboxUA(TestUA):
    """Observe native unsolicited MWI for only the two synthetic mailboxes."""
    def __init__(self,host,password,user):
        if user not in ("102","103"):raise ValueError("Synthetic mailbox only")
        super().__init__(host,password,user)
        self.notifications=[]

    def handle_auxiliary(self,request):
        method,uri,headers,body=request
        if method!="NOTIFY":return super().handle_auxiliary(request)
        if (uri!=self.contact[1:-1] or headers.get("event","").split(";")[0].lower()!="message-summary"
            or headers.get("content-type","").split(";")[0].lower()!="application/simple-message-summary"):
            raise RuntimeError("Unexpected MWI SIP envelope")
        waiting=re.search(r"(?mi)^Messages-Waiting: *(yes|no)\r?$",body)
        voice=re.search(r"(?mi)^Voice-Message: *([0-9]{1,3})/([0-9]{1,3})(?: *\([0-9]+/[0-9]+\))?\r?$",body)
        if not waiting or not voice:raise RuntimeError("Malformed native MWI summary")
        counts=tuple(map(int,voice.groups()))
        if (waiting[1].lower()=="yes")!=(counts[0]>0):raise RuntimeError("Inconsistent MWI waiting status")
        if len(self.notifications)>=100:raise RuntimeError("Excessive synthetic MWI notifications")
        self.notifications.append(counts)
        self.response(200,"OK",headers,secrets.token_hex(8))

    def poll_mwi(self):
        self.signal.setblocking(False)
        try:
            for _ in range(100):
                try:packet=self.signal.recv(32768)
                except BlockingIOError:return
                req=parse_request(packet)
                if req:self.handle_auxiliary(req)
        finally:self.signal.settimeout(.5)


def expect_mwi(owner,outsider,expected,after=0):
    deadline=time.monotonic()+30
    while time.monotonic()<deadline:
        owner.poll_mwi();outsider.poll_mwi()
        if any(v!=(0,0) for v in outsider.notifications):raise RuntimeError("Cross-mailbox MWI count leaked")
        if len(owner.notifications)>after and owner.notifications[-1]==expected and outsider.notifications:
            print("Native SIP mailbox MWI verified",expected,"with unrelated mailbox unchanged")
            return len(owner.notifications)
        time.sleep(.2)
    raise RuntimeError(f"Native MWI summary did not reach {expected}; owner counts {owner.notifications[-8:]}; unrelated count observations {len(outsider.notifications)}")


def voicemail_deposit(host,passwords):
    """Deposit real native synthetic SIP/RTP audio; retrieve and manage as owner."""
    def request(path,token="",body=None,raw=False):
        req=urllib.request.Request("http://127.0.0.1:8080"+path,
            headers={"Authorization":"Bearer "+token,"Content-Type":"application/json"},
            data=None if body is None else json.dumps(body).encode())
        with urllib.request.urlopen(req,timeout=10) as response:
            return response.read() if raw else json.load(response)

    tokens={}
    for n in ("102","103"):
        user="synthetic-vm-"+n;password=secrets.token_urlsafe(24)
        management("/api/accounts",{"create":True,"account":{"username":user,
            "display_name":"Synthetic mailbox "+n,"role":"user","extension":n,"password":password}})
        tokens[n]=request("/api/session/login",body={"username":user,"password":password})["token"]

    def message(folder):
        # Allow the normal asynchronous engine mirror/receipt loop to run.
        deadline=time.monotonic()+80
        while time.monotonic()<deadline:
            data=request("/api/portal/voicemail",tokens["102"])
            rows=data["messages"]
            if data["status"]=="recent" and data["can_manage"]:
                if folder is None and not rows:return None
                if len(rows)==1 and rows[0]["folder"]==folder and rows[0]["manageable"]:return rows[0]
            time.sleep(2)
        raise RuntimeError("Expected native voicemail mirror not available")

    caller=TestUA(host,passwords["101"],"101")
    # The email variant keeps its own independent acceptance; this scenario
    # additionally exercises the registered SIP mailbox notification lifetime.
    check_mwi=os.environ.get("PBX_CI_FEATURE_SCENARIO")=="voicemail-deposit"
    owner=MailboxUA(host,passwords["102"],"102") if check_mwi else None
    outsider=MailboxUA(host,passwords["103"],"103") if check_mwi else None
    try:
        if check_mwi:
            owner.register(expires=300);outsider.register(expires=300)
            mwi_position=expect_mwi(owner,outsider,(0,0))
        caller.register()
        remote,to=caller.start_call("102")
        try:
            # No artificial spool seeding: send fixed non-speech RTP through
            # the native unavailable greeting, beep, and actual recording.
            deadline=time.monotonic()+15
            while time.monotonic()<deadline:
                caller.pump_dialog(caller.callid,caller.tag)
                caller.pcm(bytes([0xce,0x4e])*80)
                time.sleep(.02)
                while True:
                    try:caller.rtp.recv(4096)
                    except BlockingIOError:break
        finally:caller.end_call(remote,to)
        caller.register(expires=0)
        row=message("INBOX")
        if check_mwi:mwi_position=expect_mwi(owner,outsider,(1,0),mwi_position)
        path="/api/portal/voicemail/"+row["id"]
        wav=request(path,tokens["102"],raw=True)
        with wave.open(io.BytesIO(wav),"rb") as f:
            if (f.getnchannels(),f.getsampwidth(),f.getframerate())!=(1,2,8000):
                raise RuntimeError("Unexpected native voicemail format")
            samples=f.readframes(f.getnframes())
        count=sum(1 for (value,) in struct.iter_unpack("<h",samples) if 950<=abs(value)<=1050)
        if count<16000:raise RuntimeError(f"Native voicemail missing synthetic RTP signature: {count} samples")
        assert request("/api/portal/voicemail",tokens["103"])["messages"]==[]
        try:request(path,tokens["103"],raw=True)
        except urllib.error.HTTPError as exc:
            if exc.code not in (403,404):raise
        else:raise RuntimeError("Wrong mailbox accessed native voicemail")
        print(f"Native voicemail recorded {count} synthetic audio samples; owner WAV retrieval and cross-mailbox denial verified")
        if os.environ.get("PBX_CI_FEATURE_SCENARIO")=="voicemail-mail":
            from pathlib import Path
            import hashlib
            receipt=Path("/tmp/pbx-ci-native-smtp/receipt.json")
            deadline=time.monotonic()+60
            while not receipt.is_file() and time.monotonic()<deadline:time.sleep(1)
            assert receipt.is_file(),"Native notification not received by the isolated TLS SMTP peer"
            result=json.loads(receipt.read_text())
            assert result["authenticated"] and result["starttls"] and result["generic_notice"]
            assert result["matching_samples"]==count and result["sample_digest"]==hashlib.sha256(samples).hexdigest()
            print("Native Asterisk mailcmd delivered the exact recorded voicemail PCM via authenticated private-CA STARTTLS")
        for action,folder in (("read","Old"),("unread","INBOX"),("delete",None)):
            response=request("/api/portal/voicemail/actions",tokens["102"],{"identifier":row["id"],"action":action})
            deadline=time.monotonic()+35
            while time.monotonic()<deadline:
                receipt=request("/api/portal/voicemail/actions/"+response["id"],tokens["102"])
                if receipt["status"]=="verified":break
                if receipt["status"] not in ("submitted","processing"):
                    raise RuntimeError("Native voicemail operation was not verified")
                time.sleep(2)
            else:raise RuntimeError("Native voicemail action timed out")
            row=message(folder)
            if check_mwi:
                expected={"read":(0,1),"unread":(1,0),"delete":(0,0)}[action]
                mwi_position=expect_mwi(owner,outsider,expected,mwi_position)
        print("Native deposited voicemail moved read/unread and was deleted with verified engine receipts")
        if check_mwi:
            owner.register(expires=0);outsider.register(expires=0)
    finally:
        caller.close()
        if owner:owner.close()
        if outsider:outsider.close()
        for token in tokens.values():request("/api/session/logout",token,{})


def wait_parking_observation(expected, live=None):
    """Observe the private aggregate file from the read-only lab mount."""
    deadline=time.monotonic()+16
    while time.monotonic()<deadline:
        if live:
            ua,dialog,tag=live
            ua.pump_dialog(dialog,tag)
        try:
            snapshot=json.loads(Path("/telemetry/parking-status.json").read_text())
            assert set(snapshot)=={"revision","snapshot","lots"}
            assert set(snapshot["lots"])=={"700","720"}
            for base,slots in expected.items():
                lot=snapshot["lots"][base]
                assert set(lot)=={"timestamp","occupied"}
                assert type(lot["timestamp"]) is int and 0<=time.time()-lot["timestamp"]<=15
                assert lot["occupied"]==slots
            print("Native private parking observations matched expected assigned-lot slots: "+str(expected))
            return
        except (OSError,ValueError,KeyError,TypeError,AssertionError):
            time.sleep(.25)
    raise RuntimeError("Native parking occupancy did not reach expected observation")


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
            wait_parking_observation({"700":["701"],"720":[]},(b,b_dialog,b_tag))
            remote,to=c.start_call("701")
            paired_media(c,b,[(c,c.callid,c.tag),(b,b_dialog,b_tag)])
            bye=pool.submit(b.answer_bye,b_dialog,b_tag)
            c.end_call(remote,to)
            bye.result(timeout=10)
            wait_parking_observation({"700":[],"720":[]})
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
            wait_parking_observation({"700":[],"720":["721"]},(b,b_dialog,b_tag))
            a.register(expires=0)
            retriever=TestUA(host,passwords["102"],"102")
            retriever.register()
            remote,to=retriever.start_call("721")
            paired_media(retriever,b,[(retriever,retriever.callid,retriever.tag),(b,b_dialog,b_tag)])
            bye=pool.submit(b.answer_bye,b_dialog,b_tag)
            retriever.end_call(remote,to);bye.result(timeout=10)
            wait_parking_observation({"700":[],"720":[]})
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
    a,b,fallback=(TestUA(host,passwords[n],n) for n in ("104","105","106"))
    try:
        for u in (a,b):u.register()
        with ThreadPoolExecutor(max_workers=2) as pool:
            remote,to,b_dialog,b_tag=connect(pool,a,b,"105")
            paired_media(a,b,[(a,a.callid,a.tag),(b,b_dialog,b_tag)])
            start=time.monotonic()
            a.feature_digits("#72")
            a.answer_bye(a.callid,a.tag)
            # Register the distinct fallback after parking, then immediately
            # answer OPTIONS. The previous idle pre-registered fixture missed
            # the initial qualify and Asterisk reported it unreachable.
            fallback.register(expires=120)
            answering=pool.submit(fallback.answer,45)
            while not answering.done() and time.monotonic()<start+47:
                b.pump_dialog(b_dialog,b_tag);time.sleep(.05)
            f_dialog,f_tag=answering.result(timeout=1)
            if time.monotonic()<start+28:raise RuntimeError("Parking returned too early")
            paired_media(fallback,b,[(fallback,f_dialog,f_tag),(b,b_dialog,b_tag)])
            bye=pool.submit(b.answer_bye,b_dialog,b_tag)
            fallback.end_incoming();bye.result(timeout=10)
            print("Native parking timed out to distinct configured member 106 with matching two-way RTP and clean teardown")
        for u in (a,fallback,b):u.register(expires=0)
    finally:
        for u in (a,b,fallback):u.close()


def wait_room(count,phones,minimum=0):
    started=time.monotonic();deadline=started+12
    while time.monotonic()<deadline:
        for ua in phones:
            ua.pump_dialog(ua.callid,ua.tag);ua.pcm(bytes([0xff])*160)
        state=management("/api/conferences/live")
        if state["status"]=="ready":
            rooms=state["rooms"]
            if len(rooms)==1 and rooms[0]["room"]=="201" and rooms[0]["participants"]==count and time.monotonic()-started>=minimum:
                return
        time.sleep(.2)
    raise RuntimeError(f"Expected {count} conference participants")


def conference_pin(ua,pin,others=()):
    # Feed silence during the native PIN prompt and respond to OPTIONS.
    deadline=time.monotonic()+2
    while time.monotonic()<deadline:
        for phone in (ua,*others):
            phone.pump_dialog(phone.callid,phone.tag);phone.pcm(bytes([0xff])*160)
        time.sleep(.02)
    ua.feature_digits(pin)


def hosted_conference(host,passwords):
    h,a,b,outside=(TestUA(host,passwords[n],n) for n in ("101","102","104","103"))
    try:
        for ua in (h,a,b,outside):ua.register()
        outside.start_call("201",expect_rejected=True)
        a_remote,a_to=a.start_call("201")
        conference_pin(a,"246810#")  # Host PIN must not admit an attendee.
        wait_room(0,[a],minimum=3)
        conference_pin(a,"135790#")
        wait_room(1,[a])
        b_remote,b_to=b.start_call("201")
        conference_pin(b,"135790#",others=(a,))
        wait_room(2,[a,b])
        paired_media(a,b,[(a,a.callid,a.tag),(b,b.callid,b.tag)],expect_isolated=True)
        h_remote,h_to=h.start_call("201")
        conference_pin(h,"246810#",others=(a,b))
        wait_room(3,[h,a,b])
        paired_media(h,a,[(h,h.callid,h.tag),(a,a.callid,a.tag),(b,b.callid,b.tag)])
        with ThreadPoolExecutor(max_workers=2) as pool:
            bye_a=pool.submit(a.answer_bye,a.callid,a.tag)
            bye_b=pool.submit(b.answer_bye,b.callid,b.tag)
            h.end_call(h_remote,h_to)
            bye_a.result(timeout=12);bye_b.result(timeout=12)
        wait_room(0,[])
        print("Native hosted conference denied outsider and host PIN for attendee, isolated waiting attendees, joined host RTP, and ended both attendees on host departure")
        for ua in (h,a,b,outside):ua.register(expires=0)
    finally:
        for ua in (h,a,b,outside):ua.close()


def conference_kick(host,passwords):
    h,a,b=(TestUA(host,passwords[n],n) for n in ("101","102","104"))
    try:
        for ua in (h,a,b):ua.register()
        h_remote,h_to=h.start_call("201")
        conference_pin(h,"246810#")
        wait_room(1,[h])
        a_remote,a_to=a.start_call("201")
        conference_pin(a,"135790#",others=(h,))
        wait_room(2,[h,a])
        b_remote,b_to=b.start_call("201")
        conference_pin(b,"135790#",others=(h,a))
        wait_room(3,[h,a,b])
        # The admin sees only current non-host member identities, never raw channels.
        deadline=time.monotonic()+12
        while time.monotonic()<deadline:
            state=management("/api/conferences/live")
            row=next(r for r in state["rooms"] if r["room"]=="201")
            members={m["extension"]:m["id"] for m in row.get("removable_participants",[])}
            if set(members)=={"102","104"}:break
            for ua in (h,a,b):
                ua.pump_dialog(ua.callid,ua.tag);ua.pcm(bytes([0xff])*160)
            time.sleep(.1)
        else:raise RuntimeError("No exact non-host participant identities")
        with ThreadPoolExecutor(max_workers=1) as pool:
            bye=pool.submit(b.answer_bye,b.callid,b.tag)
            submitted=management("/api/conferences/actions",{"revision":state["revision"],"room":"201","action":"kick",
                "participant":members["104"],"expected_participants":3,"expected_locked":row["locked"]})
            deadline=time.monotonic()+14
            while time.monotonic()<deadline:
                receipt=management("/api/conferences/actions/"+submitted["id"])
                if receipt["status"]=="verified":break
                if receipt["status"]!="submitted":raise RuntimeError("Participant removal not verified")
                for ua in (h,a):
                    ua.pump_dialog(ua.callid,ua.tag);ua.pcm(bytes([0xff])*160)
                time.sleep(.25)
            else:raise RuntimeError("Participant removal timed out")
            bye.result(timeout=10)
            wait_room(2,[h,a])
            paired_media(h,a,[(h,h.callid,h.tag),(a,a.callid,a.tag)])
            bye=pool.submit(a.answer_bye,a.callid,a.tag)
            h.end_call(h_remote,h_to);bye.result(timeout=10)
        wait_room(0,[])
        print("Native participant removal targeted only extension 104; host and remaining attendee maintained two-way RTP")
        for ua in (h,a,b):ua.register(expires=0)
    finally:
        for ua in (h,a,b):ua.close()


def conference_audio(host,passwords):
    h,a=(TestUA(host,passwords[n],n) for n in ("101","102"))
    def pump(seconds,drain=False):
        deadline=time.monotonic()+seconds
        while time.monotonic()<deadline:
            for ua in (h,a):
                ua.pump_dialog(ua.callid,ua.tag);ua.pcm(bytes([0xff])*160)
                if drain:
                    while True:
                        try:ua.rtp.recv(4096)
                        except BlockingIOError:break
            time.sleep(.02)
    def action(name,expected):
        deadline=time.monotonic()+12
        while time.monotonic()<deadline:
            state=management("/api/conferences/live")
            row=next(r for r in state["rooms"] if r["room"]=="201")
            members=row.get("audio_participants",[])
            if len(members)==1 and members[0]["extension"]=="102" and members[0]["muted"] is expected:
                break
            pump(.1)
        else:raise RuntimeError("No exact non-host participant audio state")
        submitted=management("/api/conferences/actions",{"revision":state["revision"],"room":"201","action":name,
            "participant":members[0]["id"],"expected_participants":2,"expected_locked":row["locked"]})
        deadline=time.monotonic()+14
        while time.monotonic()<deadline:
            status=management("/api/conferences/actions/"+submitted["id"])["status"]
            if status=="verified":
                pump(1.5,drain=True);return
            if status!="submitted":raise RuntimeError("Participant audio control not verified")
            pump(.25)
        raise RuntimeError("Participant audio control timed out")
    try:
        h.register();a.register()
        h_remote,h_to=h.start_call("201")
        conference_pin(h,"246810#");wait_room(1,[h])
        a_remote,a_to=a.start_call("201")
        conference_pin(a,"135790#",others=(h,));wait_room(2,[h,a])
        dialogs=[(h,h.callid,h.tag),(a,a.callid,a.tag)]
        paired_media(h,a,dialogs)
        action("mute",False)
        paired_media(h,a,dialogs,expect_muted_callee=True)
        action("unmute",True)
        paired_media(h,a,dialogs)
        with ThreadPoolExecutor(max_workers=1) as pool:
            bye=pool.submit(a.answer_bye,a.callid,a.tag)
            h.end_call(h_remote,h_to);bye.result(timeout=10)
        wait_room(0,[])
        print("Native verified administrator mute blocked attendee RTP injection; unmute restored two-way RTP")
        h.register(expires=0);a.register(expires=0)
    finally:h.close();a.close()


def booking_gate(host,passwords):
    a,b,outside=(TestUA(host,passwords[n],n) for n in ("101","102","103"))
    try:
        for ua in (a,b,outside):ua.register()
        # The approved participant still cannot enter before or after the
        # saved UTC date window. The active room also requires membership.
        a.start_call("202",expect_rejected=True)
        a.start_call("204",expect_rejected=True)
        outside.start_call("201",expect_rejected=True)
        a_remote,a_to=a.start_call("201")
        conference_pin(a,"135790#")
        wait_room(1,[a])
        b_remote,b_to=b.start_call("201")
        conference_pin(b,"135790#",others=(a,))
        wait_room(2,[a,b])
        paired_media(a,b,[(a,a.callid,a.tag),(b,b.callid,b.tag)])
        a.end_call(a_remote,a_to);b.end_call(b_remote,b_to)
        wait_room(0,[])
        print("Native booking admission rejected future/expired windows and outsider, accepted approved members during open window with two-way RTP")
        for ua in (a,b,outside):ua.register(expires=0)
    finally:
        for ua in (a,b,outside):ua.close()


if __name__=="__main__":
    host,passwords=fixture()
    scenario=os.environ.get("PBX_CI_FEATURE_SCENARIO")
    if scenario=="native-refer":native_refer(host,passwords)
    elif scenario=="transfer":transfer(host,passwords)
    elif scenario=="attended-transfer":transfer(host,passwords,attended=True)
    elif scenario=="parking":parking(host,passwords)
    elif scenario=="group-transfer":service_transfer(host,passwords,"210")
    elif scenario=="queue-transfer":service_transfer(host,passwords,"211")
    elif scenario=="second-lot":second_lot(host,passwords)
    elif scenario=="pickup":pickup(host,passwords)
    elif scenario=="parking-timeout":parking_timeout(host,passwords)
    elif scenario=="hosted-conference":hosted_conference(host,passwords)
    elif scenario=="conference-kick":conference_kick(host,passwords)
    elif scenario=="conference-audio":conference_audio(host,passwords)
    elif scenario=="booking-gate":booking_gate(host,passwords)
    elif scenario=="queue-hold-music":queue_hold_music(host,passwords)
    elif scenario=="ivr-playback":ivr_playback(host,passwords)
    elif scenario=="blf":blf(host,passwords)
    elif scenario in ("voicemail-deposit","voicemail-mail"):voicemail_deposit(host,passwords)
    else:raise SystemExit("Unknown synthetic scenario")
