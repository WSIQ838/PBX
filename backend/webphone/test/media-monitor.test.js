import {test} from "node:test";
import assert from "node:assert/strict";
import {MediaMonitor,mediaLabel,summarizeMedia} from "../src/media-monitor.js";
function report(rx,tx,type="relay",dtls="connected"){
  return new Map([
    ["transport",{type:"transport",dtlsState:dtls,selectedCandidatePairId:"pair"}],
    ["pair",{type:"candidate-pair",state:"succeeded",localCandidateId:"candidate"}],
    ["candidate",{type:"local-candidate",candidateType:type,address:"192.0.2.77",url:"turns:private.invalid",usernameFragment:"private"}],
    ["rx",{type:"inbound-rtp",kind:"audio",packetsReceived:rx}],
    ["tx",{type:"outbound-rtp",mediaType:"audio",packetsSent:tx}],
    ["video",{type:"inbound-rtp",kind:"video",packetsReceived:99999}]
  ]);
}
test("actual DTLS, selected candidate and observed audio packet delta are independent",()=>{
  const first=summarizeMedia(report(20,30),null,"connected","connected");
  assert.deepEqual(first,{state:"encrypted",path:"relay",flow:"pending",rx:20,tx:30});
  const next=summarizeMedia(report(40,50),first,"connected","connected");
  assert.equal(next.flow,"both");
  assert.match(mediaLabel(next,false,true),/TURN relay · two-way packets observed/);
  assert.doesNotMatch(JSON.stringify(next),/192\.0\.2|private/);
  assert.equal(summarizeMedia(report(42,50),next,"connected","connected").flow,"receive");
  assert.equal(summarizeMedia(report(40,52),next,"connected","connected").flow,"send");
  assert.equal(summarizeMedia(report(40,50),next,"connected","connected").flow,"none");
  assert.equal(summarizeMedia(report(1,1),next,"connected","connected").flow,"pending");
  const direct=summarizeMedia(report(40,50,"host"),first,"connected","connected");
  assert.match(mediaLabel(direct,false,true),/required relay path not confirmed/);
  assert.match(mediaLabel(direct,true,false),/on hold/);
});
test("peer-reflexive candidates require explicit TURN metadata or an exact observed relay tuple",()=>{
  const r=report(40,50,"prflx");
  Object.assign(r.get("candidate"),{port:49160,protocol:"udp"});
  const previous={rx:20,tx:30};
  const summary=()=>summarizeMedia(r,previous,"connected","connected");
  assert.equal(summary().path,"unknown");
  assert.match(mediaLabel(summary(),false,true),/required relay path not confirmed/);
  r.set("relay",{type:"local-candidate",candidateType:"relay",address:"192.0.2.77",port:49161,protocol:"udp"});
  assert.equal(summary().path,"unknown");
  r.get("relay").port=49160;
  assert.equal(summary().path,"relay");
  assert.match(mediaLabel(summary(),false,true),/TURN relay · two-way packets observed/);
  assert.doesNotMatch(JSON.stringify(summary()),/192\.0\.2|49160/);
  r.delete("relay");
  r.get("candidate").relayProtocol="tls";
  assert.equal(summary().path,"relay");
  r.get("candidate").url="stun:private.invalid";
  assert.equal(summary().path,"unknown");
  r.get("candidate").url="turns:private.invalid";
  r.get("candidate").relayProtocol=undefined;
  assert.equal(summary().path,"unknown");
});
test("failed, disconnected and non-DTLS states cannot report working encrypted audio",()=>{
  const encrypted=report(20,30);
  assert.match(mediaLabel(summarizeMedia(encrypted,null,"failed","connected")),/failed/);
  assert.match(mediaLabel(summarizeMedia(encrypted,null,"connected","disconnected")),/interrupted/);
  assert.match(mediaLabel(summarizeMedia(report(20,30,"host","new"),null,"connected","connected")),/negotiating/);
});
test("monitor discards delayed reports after hangup or peer replacement",async()=>{
  let finish,observations=0;
  const events=new Map();
  const stale={getStats:()=>new Promise(resolve=>finish=resolve),
    addEventListener:(name,fn)=>events.set(name,fn),
    removeEventListener:name=>events.delete(name)};
  const monitor=new MediaMonitor(()=>observations++,100000);
  monitor.attach(stale);
  assert.equal(events.size,2);
  monitor.stop();assert.equal(events.size,0);
  finish(report(1,1));await Promise.resolve();await Promise.resolve();
  assert.equal(observations,0);assert.equal(monitor.latest,null);
  monitor.attach({getStats:async()=>report(2,2),connectionState:"connected",iceConnectionState:"connected"});
  await Promise.resolve();await Promise.resolve();
  assert.equal(observations,1);assert.equal(monitor.latest.path,"relay");
  monitor.stop();
});
test("statistics failure is reported without exceptions or raw error details",async()=>{
  const monitor=new MediaMonitor(()=>{},100000);
  monitor.attach({getStats:async()=>{throw Error("private failure details");}});
  await Promise.resolve();await Promise.resolve();
  assert.equal(mediaLabel(monitor.latest),"Media: browser statistics unavailable");
  monitor.stop();
});
