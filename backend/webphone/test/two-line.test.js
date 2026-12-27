import {test} from "node:test";
import assert from "node:assert/strict";
import {TwoLineUser,guardedHandlerFactory} from "../src/two-line-user.js";
import {TwoLinePhone} from "../src/two-line-phone.js";
import {boardPhoneState,workspaceIntent} from "../src/workspace-actions.js";

const profile={extension:"101",sip_domain:"test.invalid",generated_revision:7,call_features:{native_refer_targets:["102"],parking_slots:["721"],pickup:true}};
const track=()=>({kind:"audio",enabled:false,readyState:"live",stop(){this.readyState="ended";this.enabled=false;}});
function dialog(incoming=false,n="102"){
  const sender=track(),receiver=track(),local={getTracks:()=>[sender]},remote={getTracks:()=>[receiver]};
  return {incoming,remoteIdentity:{uri:{user:n}},sender,receiver,local,remote,delegate:{},
    sessionDescriptionHandler:{peerConnection:{getSenders:()=>[{track:sender}],getReceivers:()=>[{track:receiver}]},
      enableReceiverTracks:v=>receiver.enabled=v,enableSenderTracks:v=>sender.enabled=v}};
}
function harness(timeout=1000){
  let manager,ua,now=0;const log=[],records=[];
  class Manager{
    constructor(_server,options){this.d=options.delegate;this.options=options;manager=this;this.muted=new Set();}
    connect(){log.push("connect");}
    register(){log.push("register");this.d.onRegistered();}
    disconnect(){log.push("disconnect");}
    call(target){const s=dialog(false);this.d.onCallCreated(s);log.push(["call",target,s]);return Promise.resolve(s);}
    incoming(n){const s=dialog(true,n);this.d.onCallCreated(s);this.d.onCallReceived(s);return s;}
    answer(s){log.push(["answer",s]);}
    decline(s){log.push(["decline",s]);this.d.onCallHangup(s);}
    hangup(s){log.push(["hangup",s]);}
    hold(s){log.push(["hold",s]);}
    unhold(s){log.push(["resume",s]);}
    mute(s){this.muted.add(s);s.sender.enabled=false;}
    unmute(s){this.muted.delete(s);s.sender.enabled=true;}
    isMuted(s){return this.muted.has(s);}
    sendDTMF(s,n){log.push(["dtmf",s,n]);}
    getLocalMediaStream(s){return s.local;}
    getRemoteMediaStream(s){return s.remote;}
  }
  const phone=new TwoLinePhone((_p,_pw,d)=>(ua=new TwoLineUser(Manager,"wss://test.invalid",{delegate:d},s=>s.incoming)),()=>{},()=>now,()=>1000+now,timeout,timeout,
    {start:()=>({nonce:records.length}),finish:(context,record)=>records.push({context,record})});
  return {phone,log,records,get manager(){return manager;},get ua(){return ua;},tick(n){now+=n;}};
}
test("one registration, explicit hold before answer, isolated media, third-call refusal and correct dialog history",async()=>{
  const h=harness(),p=h.phone;await p.connect(profile,"test-password");
  assert.equal(h.manager.options.maxSimultaneousSessions,2);
  await p.action("call","102");const a=h.log.find(x=>x[0]==="call")[2];
  assert.equal(p.state.call,"outgoing");assert.equal(a.sender.enabled,false);
  h.manager.d.onCallAnswered(a);assert.equal(p.state.call,"active");assert.equal(a.sender.enabled,true);assert.equal(p.media().stream,a.remote);
  const b=h.manager.incoming("103");assert.equal(p.state.lines[1].call,"incoming");assert.equal(p.state.peer,"102");
  assert.equal(p.select(2),false);assert.equal(p.state.lines[1].canSelect,false);
  const overflow=h.manager.incoming("104");await new Promise(r=>setImmediate(r));
  assert.ok(h.log.some(x=>x[0]==="decline"&&x[1]===overflow));assert.equal(p.state.lines[1].peer,"103");
  await p.action("hold");assert.equal(a.sender.enabled,false);assert.equal(p.state.busy,true);
  assert.equal(p.select(2),false,"outgoing re-INVITE submission is not hold confirmation");
  h.manager.d.onCallHold(a,true);assert.equal(p.state.held,true);assert.equal(p.state.busy,false);
  assert.equal(p.select(2),true);assert.equal(p.media().stream,undefined);
  await p.action("answer");assert.equal(b.sender.enabled,false);assert.equal(p.state.busy,true);
  h.tick(1000);h.manager.d.onCallAnswered(b);assert.equal(b.sender.enabled,true);
  assert.equal(a.sender.enabled,false);assert.equal(p.media().stream,b.remote);
  await p.action("dtmf","4");assert.deepEqual(h.log.at(-1),["dtmf",b,"4"]);
  await p.action("mute");assert.equal(b.sender.enabled,false);await p.action("mute");assert.equal(b.sender.enabled,true);
  await p.action("hold");h.manager.d.onCallHold(b,true);
  assert.equal(p.select(1),true);await p.action("hold");assert.equal(a.sender.enabled,false);
  h.manager.d.onCallHold(a,false);assert.equal(a.sender.enabled,true);assert.equal(b.sender.enabled,false);
  h.tick(3000);await p.action("hangup");assert.equal(a.sender.enabled,false);assert.equal(p.state.busy,true);
  h.manager.d.onCallHangup(a);assert.equal(p.state.call,"idle");assert.equal(p.state.lines[1].held,true);
  assert.equal(b.sender.enabled,false,"ending the foreground never resumes another call");
  await p.action("call","104");const c=h.log.filter(x=>x[0]==="call").at(-1)[2];
  h.manager.d.onCallHangup(a);assert.equal(p.state.call,"outgoing","stale dialog cannot end slot reuse");
  h.manager.d.onCallAnswered(c);assert.equal(c.sender.enabled,true);assert.equal(b.sender.enabled,false);
  await p.action("hangup");h.manager.d.onCallHangup(c);
  assert.equal(p.select(2),true);await p.action("hold");h.manager.d.onCallHold(b,false);assert.equal(p.media().stream,b.remote);
  await p.action("hangup");h.manager.d.onCallHangup(b);
  assert.deepEqual(h.records.map(x=>x.record.peer),["102","104","103"]);
  assert.equal(h.log.filter(x=>x==="register").length,1);await p.close();
  assert.equal(p.state.registration,"disconnected");assert.equal(p.state.recentCalls.length,0);
});
test("hold refusal does not unlock waiting call, and permission loss ends both media streams",async()=>{
  const h=harness(),p=h.phone;await p.connect(profile,"test-password");
  const a=h.manager.incoming("102");await p.action("answer");h.manager.d.onCallAnswered(a);
  const b=h.manager.incoming("103");await p.action("hold");h.manager.d.onCallHold(a,false);
  assert.equal(p.state.held,false);assert.equal(p.select(2),false);assert.equal(a.sender.enabled,true);
  await p.action("hold");h.manager.d.onCallHold(a,true);assert.equal(p.select(2),true);
  await p.action("answer");h.manager.d.onCallAnswered(b);
  await p.close();assert.equal(a.sender.readyState,"ended");assert.equal(b.sender.readyState,"ended");
  assert.equal(p.state.registration,"disconnected");assert.equal(h.records.length,0,"disconnect does not invent completed observations");
  h.manager.d.onCallHangup(a);assert.equal(h.records.length,0);
});
test("unconfirmed hold makes the phone disconnect rather than let another dialog acquire audio",async()=>{
  const h=harness(20),p=h.phone;await p.connect(profile,"test-password");
  await p.action("call","102");const a=h.log.find(x=>x[0]==="call")[2];h.manager.d.onCallAnswered(a);
  h.manager.incoming("103");await p.action("hold");assert.equal(p.select(2),false);
  await new Promise(r=>setTimeout(r,40));assert.equal(p.state.registration,"disconnected");assert.equal(a.sender.readyState,"ended");
});
test("external and emergency numbers and quick features are not added by two-line mode",async()=>{
  const h=harness(),p=h.phone;await p.connect(profile,"test-password");
  for(const number of ["911","933","112","999","988","+15551234567","1234567890"])await p.action("call",number);
  assert.equal(h.log.filter(x=>x[0]==="call").length,0);
  const board=boardPhoneState(profile,p.state,p.callEpoch);
  assert.deepEqual(board.parkingSlots,[]);assert.equal(board.pickup,false);
  assert.equal(workspaceIntent(profile,p.state,{kind:"retrieve",revision:7,callEpoch:p.callEpoch,number:"721"},p.callEpoch),null);
  await p.close();
});
test("per-dialog media factory defaults to silence and blocks SDK reactivation and closed acquisitions",async()=>{
  let permitted=null,current=true,acquired=track(),stream={getTracks:()=>[acquired]},remote=track(),onTrack,acquire;
  const factory=make=>(_session,_options)=>{
    acquire=make;
    return {enableSenderTracks:v=>acquired.enabled=v,enableReceiverTracks:v=>remote.enabled=v,
      peerConnection:{addEventListener:(event,cb)=>{assert.equal(event,"track");onTrack=cb;}}};
  };
  const a={},b={},f=guardedHandlerFactory(factory,async()=>stream,s=>s===permitted,()=>current);
  const handler=f(a,{});acquired.enabled=true;await acquire({audio:true});assert.equal(acquired.enabled,false);
  permitted=b;handler.enableSenderTracks(true);assert.equal(acquired.enabled,false);
  remote.enabled=true;onTrack({track:remote});assert.equal(remote.enabled,false);
  permitted=a;handler.enableSenderTracks(true);handler.enableReceiverTracks(true);
  assert.equal(acquired.enabled,true);assert.equal(remote.enabled,true);
  current=false;await assert.rejects(acquire({audio:true}),/closed/);assert.equal(acquired.readyState,"ended");
});
test("unsolicited outbound session and inbound REFER are rejected, not treated as a request",async()=>{
  const h=harness(),p=h.phone;await p.connect(profile,"test-password");
  const a=h.manager.incoming("102");await new Promise(r=>setImmediate(r));
  let denied=0;a.delegate.onRefer({reject:async()=>denied++});await new Promise(r=>setImmediate(r));
  assert.equal(denied,1);
  h.manager.d.onCallCreated(dialog(false));await new Promise(r=>setImmediate(r));
  assert.equal(p.state.registration,"disconnected");
});

test("remote termination retires both media tracks before slot reuse without touching the other dialog",async()=>{
  const h=harness(),p=h.phone;await p.connect(profile,"test-password");
  const a=h.manager.incoming("102");await p.action("answer");h.manager.d.onCallAnswered(a);
  const b=h.manager.incoming("103");
  await p.action("hold");h.manager.d.onCallHold(a,true);assert.equal(p.select(2),true);
  await p.action("answer");h.manager.d.onCallAnswered(b);
  h.manager.d.onCallHangup(a); // SDK may not have stopped its tracks yet.
  assert.equal(a.sender.readyState,"ended");assert.equal(a.receiver.readyState,"ended");
  assert.equal(b.sender.readyState,"live");assert.equal(b.sender.enabled,true);
  h.manager.d.onCallHangup(b);
  assert.equal(b.sender.readyState,"ended");assert.equal(b.receiver.readyState,"ended");
  assert.equal(p.state.call,"idle");
  await p.action("call","104");const c=h.log.find(x=>x[0]==="call")[2];
  h.manager.d.onCallAnswered(c);h.manager.d.onCallHold(a,false);h.manager.d.onCallHangup(b);
  assert.equal(p.media().stream,c.remote);assert.equal(c.sender.enabled,true);
  await p.close();
});

test("teardown stops acquired tracks even before the SDK attaches them to the peer",async()=>{
  const t=track(),stream={getTracks:()=>[t]};let manager,getMedia;
  class Manager{
    constructor(_server,options){manager=this;this.d=options.delegate;this.factory=options.userAgentOptions.sessionDescriptionHandlerFactory;}
    connect(){} register(){} disconnect(){}
    getLocalMediaStream(){return undefined;} getRemoteMediaStream(){return undefined;}
  }
  const u=new TwoLineUser(Manager,"wss://test.invalid",{delegate:{},userAgentOptions:{}},s=>s.incoming,{
    factory:acquire=>(_session,_options)=>{getMedia=acquire;return {enableSenderTracks(){},enableReceiverTracks(){}};},
    acquire:async()=>stream
  });
  const session={incoming:true,delegate:{},remoteIdentity:{uri:{user:"102"}}};
  manager.d.onCallCreated(session);manager.factory(session,{});
  await getMedia({audio:true});assert.equal(t.enabled,false);assert.equal(t.readyState,"live");
  u.quiesce();assert.equal(t.readyState,"ended");
  await u.disconnect();
});

test("mixed two-line mode permits exact assigned carrier dialing without broadening other actions",async()=>{
  const h=harness(),p=h.phone;
  await p.connect({...profile,call_features:{...profile.call_features,external_dial_numbers:["2025550102"]}},"test-password");
  for(const n of ["+12025550102","2025550103","911"]){await p.action("call",n);assert.equal(p.state.call,"idle");}
  assert.equal(h.log.filter(x=>x[0]==="call").length,0);
  await p.action("call","2025550102");
  const a=h.log.find(x=>x[0]==="call");
  assert.equal(a[1],"sip:2025550102@test.invalid");
  h.manager.d.onCallAnswered(a[2]);h.manager.d.onCallHangup(a[2]);
  assert.equal(h.records.length,1);assert.equal(h.records[0].record.number,"");
  await p.close();
});
