import {test} from "node:test";
import assert from "node:assert/strict";
import {SingleSessionUser,callerLabel} from "../src/session-user.js";
import {Phone,connectedDuration} from "../src/phone-core.js";
test("public session manager forwards only current dialog events and scoped actions",async()=>{
  let options,manager,received,hangups=0,action;
  class Manager{
    constructor(url,o){assert.equal(url,"wss://test.invalid/ws");options=o;manager=this;}
    connect(){}
    register(){}
    disconnect(){}
    getLocalMediaStream(s){return s.local;}
    getRemoteMediaStream(s){return s.remote;}
    answer(s){action=["answer",s];}
    decline(s){action=["decline",s];}
    sendDTMF(s,d){action=["dtmf",s,d];}
    hangup(s){action=["hangup",s];}
    call(n){action=["call",n];}
  }
  const u=new SingleSessionUser(Manager,"wss://test.invalid/ws",{delegate:{
    onCallReceived:v=>received=v,onCallHangup:()=>hangups++
  }});
  assert.equal(options.maxSimultaneousSessions,1);
  assert.throws(()=>u.answer(),/No current call/);
  const a={remoteIdentity:{displayName:"Reception",uri:{user:"102"}},local:{},remote:{}};
  const b={remoteIdentity:{displayName:"Old",uri:{user:"103"}}};
  options.delegate.onCallCreated(a);
  options.delegate.onCallReceived(a);
  assert.equal(received,"Reception (102)");
  assert.equal(u.localMediaStream,a.local);
  assert.equal(u.remoteMediaStream,a.remote);
  u.answer();assert.deepEqual(action,["answer",a]);
  u.sendDTMF("5");assert.deepEqual(action,["dtmf",a,"5"]);
  await assert.rejects(()=>u.call("sip:103@test.invalid"),/Call already active/);
  options.delegate.onCallCreated(b);options.delegate.onCallReceived(b);await Promise.resolve();
  assert.deepEqual(action,["decline",b]);assert.equal(received,"Reception (102)");
  options.delegate.onCallHangup(b);
  assert.equal(hangups,0);assert.equal(u.localMediaStream,a.local);
  options.delegate.onCallHangup(a);assert.equal(hangups,1);assert.equal(u.localMediaStream,undefined);
  u.call("sip:102@test.invalid");assert.deepEqual(action,["call","sip:102@test.invalid"]);
  assert.equal(u.manager,manager);
});
test("caller label uses only bounded display name and phone number, never a raw SIP URI or control chars",()=>{
  assert.equal(callerLabel({displayName:"\u202eOffice\n",uri:{user:"102",host:"private.example"}}),"Office (102)");
  assert.equal(callerLabel({displayName:"102",uri:{user:"102"}}),"102");
  assert.equal(callerLabel({uri:{user:"sip:someone@private.example"}}),"Unknown caller");
  assert.equal(callerLabel({displayName:"x".repeat(1000)}).length,60);
  assert.equal(callerLabel(undefined),"Unknown caller");
});
test("connected timer begins only on actual answer, remains on hold and clears on termination",async()=>{
  let d,now=5000;
  const p=new Phone((_,__,delegate)=>(d=delegate,{connect:async()=>{},register:async()=>{},disconnect:async()=>{},answer:async()=>{}}),()=>{},15000,35000,()=>now);
  await p.connect({extension:"101",sip_domain:"test.invalid"},"password");
  d.onRegistered();d.onCallCreated();d.onCallReceived("Reception (102)");
  assert.equal(p.state.peer,"Reception (102)");
  assert.equal(p.state.direction,"incoming");assert.equal(p.state.startedAt,null);
  await p.action("answer");assert.equal(p.state.startedAt,null);
  d.onCallAnswered();assert.equal(p.state.startedAt,5000);
  now=71000;d.onCallHold(true);assert.equal(connectedDuration(p.state.startedAt,now),"01:06");
  assert.equal(connectedDuration(0,3605000),"1:00:05");
  d.onCallHangup();assert.equal(p.state.startedAt,null);assert.equal(p.state.peer,"");
  await p.close();
});
