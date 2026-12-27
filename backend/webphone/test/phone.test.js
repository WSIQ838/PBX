import {test} from "node:test";
import assert from "node:assert/strict";
import {Phone,dialTarget,directoryDialNumber} from "../src/phone-core.js";
const profile={extension:"101",sip_domain:"pbx.test",aor:"sip:101@pbx.test",wss_url:"wss://pbx.test/ws"};
test("internal targets only",()=>{
  assert.equal(dialTarget(" 102 ","pbx.test"),"sip:102@pbx.test");
  for(const n of ["911","933","112","999","988","19095551212","sip:102@another.test","*123","1","*51911","*54211*102","*51211*1029*101"])assert.throws(()=>dialTarget(n,"pbx.test"));
  for(const n of ["*43","*97","*8","*45200","*49102","*51211*102","*52211*102","*53211*102"])assert.equal(dialTarget(n,"pbx.test"),"sip:"+n+"@pbx.test");
});
test("directory only prepares a different internal extension and refuses feature or emergency codes",()=>{
  assert.equal(directoryDialNumber("102",profile),"102");
  for(const n of ["101","911","933","112","999","988","*43","*97","19095551212"," 102 ","sip:102@other.test",null])
    assert.equal(directoryDialNumber(n,profile),"");
});
test("registration and calls follow observed callbacks; cleanup stops tracks",async()=>{
  let delegate,stopped=0,dialed="",muted=false,disconnected=0;
  const fake={connect:async()=>{},register:async()=>{},disconnect:async()=>{disconnected++;},
    localMediaStream:{getTracks:()=>[{stop:()=>stopped++}]},call:async n=>{dialed=n;},
    answer:async()=>{},hangup:async()=>{},decline:async()=>{},hold:async()=>{},unhold:async()=>{},
    mute:()=>muted=true,unmute:()=>muted=false,isMuted:()=>muted,sendDTMF:async()=>{}};
  const p=new Phone((_,__,d)=>(delegate=d,fake),()=>{});
  await p.connect(profile,"password");
  assert.equal(p.state.registration,"connecting");
  await p.action("call","102");assert.equal(dialed,"");
  delegate.onRegistered();assert.equal(p.state.registration,"registered");
  await p.action("call","102");assert.equal(dialed,"sip:102@pbx.test");assert.equal(p.state.call,"outgoing");
  delegate.onCallAnswered();assert.equal(p.state.call,"active");
  await p.action("mute");assert.equal(p.state.muted,true);
  await p.action("hold");delegate.onCallHold(true);assert.equal(p.state.held,true);
  delegate.onCallHangup();assert.equal(p.state.call,"idle");
  delegate.onCallReceived();assert.equal(p.state.call,"incoming");
  await p.action("decline");delegate.onCallHangup();
  await p.close();assert.equal(p.state.registration,"disconnected");assert.equal(stopped,1);assert.equal(disconnected,1);assert.equal(p.profile,null);
  delegate.onRegistered();assert.equal(p.state.registration,"disconnected");
});
test("unacknowledged registration times out and releases connection",async()=>{
  const p=new Phone(()=>({connect:async()=>{},register:async()=>{},disconnect:async()=>{}}),()=>{},5);
  await p.connect(profile,"password");await new Promise(r=>setTimeout(r,25));
  assert.equal(p.state.registration,"disconnected");assert.match(p.state.status,/timed out/);
});

test("unconfirmed shutdown reports uncertainty and refuses a second registration",async()=>{
  let release, created=0, delegate;
  const p=new Phone((_,__,d)=>{created++;delegate=d;return {connect:async()=>{},register:async()=>{},
    disconnect:()=>new Promise(resolve=>{release=resolve})};},()=>{},100,5);
  await p.connect(profile,"password");delegate.onRegistered();
  const close=p.close();await new Promise(r=>setTimeout(r,25));
  assert.equal(p.state.registration,"disconnecting");assert.match(p.state.status,/not confirmed/);
  await p.connect(profile,"password");assert.equal(created,1);
  release();await close;assert.equal(p.state.registration,"disconnected");
});
test("failed shutdown does not falsely report disconnection",async()=>{
  let delegate,created=0;
  const p=new Phone((_,__,d)=>{created++;delegate=d;return {connect:async()=>{},register:async()=>{},
    disconnect:async()=>{throw Error("transport error")}};},()=>{},100,5);
  await p.connect(profile,"password");delegate.onRegistered();await p.close();
  assert.equal(p.state.registration,"disconnecting");assert.match(p.state.status,/Disconnect failed/);
  await p.close();await p.connect(profile,"password");assert.equal(created,1);
});
test("recent browser calls are bounded, nonduplicated and cleared on disconnect",async()=>{
  let delegate,clock=0,wall=1700000000000;
  const fake={connect:async()=>{},register:async()=>{},disconnect:async()=>{},call:async()=>{},decline:async()=>{}};
  const p=new Phone((_,__,d)=>(delegate=d,fake),()=>{},15000,35000,()=>clock,()=>wall);
  await p.connect(profile,"private-password");delegate.onRegistered();
  await p.action("call","102");delegate.onCallAnswered();clock=2500;delegate.onCallHangup();
  assert.deepEqual(p.state.recentCalls,[{direction:"outgoing",peer:"102",endedAt:wall,durationSeconds:2,result:"Connected"}]);
  delegate.onCallHangup();assert.equal(p.state.recentCalls.length,1);
  delegate.onCallReceived("Synthetic caller (103)");await p.action("decline");delegate.onCallHangup();
  assert.deepEqual(p.state.recentCalls[0],{direction:"incoming",peer:"Synthetic caller (103)",endedAt:wall,durationSeconds:null,result:"Not answered"});
  fake.call=async()=>{throw Error("private error");};
  await p.action("call","102");assert.equal(p.state.recentCalls[0].result,"Could not start");
  assert.equal(p.state.recentCalls.length,3);
  fake.call=async()=>{};
  for(let i=0;i<31;i++){wall++;await p.action("call","102");delegate.onCallHangup();}
  assert.equal(p.state.recentCalls.length,30);assert.equal(p.state.recentCalls[0].endedAt,wall);
  assert.equal(p.state.recentCalls[0].result,"Not connected");
  assert.ok(!JSON.stringify(p.state.recentCalls).includes("private"));
  p.clearRecentCalls();assert.deepEqual(p.state.recentCalls,[]);
  await p.action("call","102");delegate.onCallHangup();assert.equal(p.state.recentCalls.length,1);
  await p.close();assert.deepEqual(p.state.recentCalls,[]);
  delegate.onCallReceived("stale");delegate.onCallHangup();assert.deepEqual(p.state.recentCalls,[]);
});

test("single-line carrier permission allows only exact approved calls and redacts the observation",async()=>{
  let delegate;const dialed=[],observed=[];
  const fake={connect:async()=>{},register:async()=>{},disconnect:async()=>{},call:async n=>dialed.push(n)};
  const p=new Phone((_,__,d)=>(delegate=d,fake),()=>{});
  p.observer={start:()=>({}),finish:(_,r)=>observed.push(r)};
  const mixed={...profile,call_features:{external_dial_numbers:["+12025550102"]}};
  await p.connect(mixed,"password");delegate.onRegistered();
  for(const n of ["911","12025550102","+12025550103","sip:102@elsewhere.test"]){
    await p.action("call",n);assert.equal(p.state.call,"idle");
  }
  assert.deepEqual(dialed,[]);
  assert.equal(directoryDialNumber("+12025550102",mixed),"");
  await p.action("call","+12025550102");
  assert.deepEqual(dialed,["sip:+12025550102@pbx.test"]);
  delegate.onCallAnswered();delegate.onCallHangup();
  assert.equal(observed.length,1);assert.equal(observed[0].number,"");
  await p.close();
});
