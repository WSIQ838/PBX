import test from "node:test";
import assert from "node:assert/strict";
import {Phone} from "../src/phone-core.js";
import {SingleSessionUser} from "../src/session-user.js";
import {allowedTransferTarget,preparedFeatureNumber,quickFeatureCode,referNotifyResult} from "../src/call-features.js";

const base={extension:"101",sip_domain:"test.invalid"};
const native={...base,call_features:{native_refer_targets:["102","103"],dtmf_transfer:false,dtmf_transfer_targets:[],parking_slots:[],parking_targets:[],pickup:false}};
const park={...base,call_features:{native_refer_targets:[],dtmf_transfer:false,dtmf_transfer_targets:[],parking_slots:["721","722"],parking_targets:["102"],pickup:true}};
const direct={...base,call_features:{native_refer_targets:[],dtmf_transfer:true,dtmf_transfer_targets:["102"],parking_slots:[],parking_targets:[],pickup:false}};
const active={registration:"registered",call:"active",direction:"outgoing",peer:"102",held:false,busy:false};

test("assigned features allow only explicit destinations and eligible direct outgoing calls",()=>{
  assert.equal(allowedTransferTarget(native,"103"),"103");
  for(const n of ["101","104","*43","911","933","sip:103@test.invalid","103@outside.test"," 103","1234567890"])assert.equal(allowedTransferTarget(native,n),"");
  assert.equal(allowedTransferTarget(park,"103"),"");
  assert.equal(preparedFeatureNumber(park,"721"),"721");
  assert.equal(preparedFeatureNumber(park,"*8"),"*8");
  for(const n of ["701","723","*43","911","sip:721@test.invalid"])assert.equal(preparedFeatureNumber(park,n),"");
  assert.equal(preparedFeatureNumber(native,"*8"),"");
  assert.equal(quickFeatureCode(park,active,"park"),"#72");
  assert.equal(quickFeatureCode(direct,active,"blind"),"#1");
  assert.equal(quickFeatureCode(direct,active,"attended"),"*2");
  assert.equal(quickFeatureCode(native,active,"blind"),"");
  for(const bad of [{direction:"incoming"},{peer:"*43"},{peer:"103"},{held:true},{busy:true},{call:"idle"},{registration:"disconnected"}]){
    assert.equal(quickFeatureCode(park,{...active,...bad},"park"),"");
    assert.equal(quickFeatureCode(direct,{...active,...bad},"attended"),"");
  }
});

test("only bounded proper REFER SIP fragments are classified; no raw text is returned",()=>{
  const req=(body,event="refer;id=12",type="message/sipfrag;version=2.0")=>({body,getHeader:n=>n==="Event"?event:type});
  for(const [status,expected] of [["100 Trying","progress"],["180 Ringing","progress"],["200 OK","reported-answered"],["486 Busy Here","refused"],["302 Moved","refused"]])
    assert.equal(referNotifyResult(req("SIP/2.0 "+status+"\r\n")) ,expected);
  for(const malformed of [req("SIP/2.0 200 OK","presence"),req("SIP/2.0 200 OK","refer","text/plain"),req("SIP/2.0 2000 nope"),req("x".repeat(4097)),req("private raw message"),null])
    assert.equal(referNotifyResult(malformed),"");
});

function fixture(profile,transferTimeout=30){
  let delegate,notify,targets=[],codes=[];
  const ua={connect:async()=>{},register:async()=>{},disconnect:async()=>{},call:async()=>{},hangup:async()=>{},
    transfer:async(n,cb)=>{targets.push(n);notify=cb;},sendFeatureCode:async code=>codes.push(code)};
  const p=new Phone((_,__,d)=>(delegate=d,ua),()=>{},15000,35000,()=>10,()=>100,transferTimeout);
  return {p,ua,targets,codes,notify:()=>notify,delegate:()=>delegate,connect:async()=>{
    await p.connect(profile,"test");delegate.onRegistered();
  }};
}

test("native REFER must be an active allowed call and reports acceptance without inventing completion",async()=>{
  const {p,targets,notify,delegate,connect}=fixture(native,1000);
  try{
    await connect();await p.action("transfer","103");assert.equal(targets.length,0);
    await p.action("call","102");delegate().onCallAnswered();
    for(const n of ["102","101","911","*43","104"])await p.action("transfer",n);
    assert.equal(targets.length,0);
    await p.action("transfer","103");
    assert.deepEqual(targets,["sip:103@test.invalid"]);
    assert.equal(p.state.transferState,"pending");
    notify()("accepted");assert.equal(p.state.transferState,"accepted");assert.match(p.state.featureMessage,/not confirmed/);
    notify()("progress");notify()("accepted");assert.equal(p.state.transferState,"progress");
    notify()("reported-answered");assert.equal(p.state.transferState,"reported-answered");
    await p.action("transfer","103");assert.equal(targets.length,1);
    const late=notify();delegate().onCallHangup();await p.action("call","102");delegate().onCallAnswered();
    late("refused");assert.equal(p.state.transferState,"");assert.equal(p.state.featureMessage,"");
  }finally{await p.close();}
});

test("uncertain transfer is not retried and late notifications cannot revive it",async()=>{
  const {p,targets,notify,delegate,connect}=fixture(native,5);
  try{
    await connect();await p.action("call","102");delegate().onCallAnswered();
    await p.action("transfer","103");
    await new Promise(r=>setTimeout(r,20));
    assert.equal(p.state.transferState,"unknown");
    notify()("reported-answered");assert.equal(p.state.transferState,"unknown");
    await p.action("transfer","103");assert.equal(targets.length,1);
    delegate().onCallHangup();assert.match(p.state.featureMessage,/outcome was not confirmed/);
  }finally{await p.close();}
});

test("park tones are fixed, explicitly requested once per eligible dialog, with no invented result",async()=>{
  const {p,codes,delegate,connect}=fixture(park);
  try{
    await connect();await p.action("feature","park");assert.deepEqual(codes,[]);
    await p.action("call","102");delegate().onCallAnswered();
    await p.action("feature","blind");assert.deepEqual(codes,[]);
    await p.action("feature","park");await p.action("feature","park");
    assert.deepEqual(codes,["#72"]);assert.match(p.state.featureMessage,/not confirmed/);
    delegate().onCallHangup();assert.match(p.state.featureMessage,/Verify/);
    delegate().onCallReceived("102");delegate().onCallAnswered();
    await p.action("feature","park");assert.deepEqual(codes,["#72"]);
  }finally{await p.close();}
});

test("SIP adapter routes REFER to current dialog, acknowledges NOTIFY and queues only fixed tone strings",async()=>{
  let manager,options,request,tones=[],reports=[],ack=0;
  class Manager{
    constructor(_,o){options=o;manager=this;}
    transfer(s,t,o){request={s,t,o};return Promise.resolve();}
  }
  const u=new SingleSessionUser(Manager,"wss://test.invalid/ws",{delegate:{}});
  const s={sessionDescriptionHandler:{sendDtmf:(code,opts)=>(tones.push([code,opts]),true)}};
  options.delegate.onCallCreated(s);
  assert.throws(()=>u.sendFeatureCode("123"),/Unsupported/);
  await u.sendFeatureCode("#72");assert.deepEqual(tones,[["#72",{duration:120,interToneGap:90}]]);
  await u.transfer("sip:103@test.invalid",r=>reports.push(r));
  assert.equal(request.s,s);assert.equal(request.t,"sip:103@test.invalid");assert.equal(u.manager,manager);
  request.o.requestDelegate.onAccept();
  request.o.onNotify({accept:async()=>ack++,request:{body:"SIP/2.0 200 OK",getHeader:n=>n==="Event"?"refer":"message/sipfrag"}});
  await Promise.resolve();
  assert.equal(ack,1);assert.deepEqual(reports,["accepted","reported-answered"]);
  options.delegate.onCallHangup(s);request.o.requestDelegate.onReject();
  assert.equal(reports.length,2);
});
