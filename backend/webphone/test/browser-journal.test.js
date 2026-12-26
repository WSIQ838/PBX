import test from "node:test";
import assert from "node:assert/strict";
import {BrowserJournal,observationPayload} from "../src/browser-journal.js";
const gen="1".repeat(32), next="2".repeat(32), id="3".repeat(32);
const state=(enabled=true,generation=gen,entries=[])=>({supported:true,enabled,generation:enabled?generation:"",entries});
const call={direction:"outgoing",number:"102",result:"Connected",durationSeconds:7};
const tick=()=>new Promise(resolve=>setImmediate(resolve));

test("observations only contain bounded numeric identity and observed result",()=>{
  const ctx={generation:gen,revision:1};
  assert.deepEqual(observationPayload(ctx,{...call,label:"secret caller",sip:"sip:x@y"},id),
    {event_id:id,generation:gen,revision:1,direction:"outgoing",peer:"102",result:"connected",connected_seconds:7});
  for(const number of ["*43","911","+15551234567","sip:102@pbx","Mary 102"])
    assert.equal(observationPayload(ctx,{...call,number},id).peer,"");
  assert.equal(observationPayload(ctx,{...call,direction:"incoming",number:"+15551234567"},id).peer,"+15551234567");
  assert.equal(observationPayload(ctx,{...call,direction:"incoming",number:"",label:"5551234567"},id).peer,"");
  assert.equal(observationPayload(ctx,{...call,durationSeconds:NaN},id),null);
  assert.equal(observationPayload(ctx,{...call,result:"Not connected"},id).connected_seconds,null);
});

test("explicit consent, captured at start, prevents resurrection after clear and disable",async()=>{
  const requests=[];let current=state(false);
  const journal=new BrowserJournal(()=>{},()=>id);
  journal.attach(async(method,body)=>{
    requests.push({method,body});
    if(method==="PUT")current=body.action==="disable"?state(false):state(true,body.action==="clear"?next:gen);
    if(method==="POST")current={...current,entries:[body]};
    return current;
  });
  await journal.tail;
  assert.equal(journal.capture({generated_revision:1}),null);
  assert.equal(await journal.change("enable"),true);
  const context=journal.capture({generated_revision:1});
  assert.equal(context.generation,gen);
  assert.equal(await journal.observe(context,call),true);
  assert.equal(journal.snapshot().data.entries[0].peer,"102");
  assert.equal(await journal.change("clear"),true);
  assert.equal(await journal.observe(context,call),false);
  const nextContext=journal.capture({generated_revision:1});
  assert.equal(nextContext.generation,next);
  assert.equal(await journal.change("disable"),true);
  assert.equal(await journal.observe(nextContext,call),false);
  assert.equal(requests.filter(r=>r.method==="POST").length,1);
  assert.equal(journal.snapshot().data.enabled,false);
});

test("late old-account response is discarded; failed write suspends consent",async()=>{
  let resolveOld;
  const journal=new BrowserJournal(()=>{},()=>id,100);
  journal.attach(()=>new Promise(resolve=>{resolveOld=resolve;}));
  const old=journal.tail;await tick();
  journal.attach(async()=>state(false));
  await journal.tail;
  resolveOld(state(true));
  await old;
  assert.equal(journal.snapshot().data.enabled,false);
  journal.attach(async(method)=>{if(method==="POST")throw Error("private error");return state(true);});
  await journal.tail;
  const ctx=journal.capture({generated_revision:1});
  assert.equal(await journal.observe(ctx,call),false);
  assert.equal(journal.snapshot().data,null);
  assert.equal(journal.capture({generated_revision:1}),null);
  assert.doesNotMatch(journal.snapshot().message,/private error/);
  journal.detach();
  assert.equal(journal.snapshot().data,null);
});

test("a queued observation cannot use consent after a clear request",async()=>{
  let finish;const methods=[];
  const journal=new BrowserJournal(()=>{},()=>id);
  journal.attach(async(method,body)=>{
    methods.push(method);
    if(method==="POST")return new Promise(resolve=>{finish=resolve;});
    return method==="PUT"?state(true,next):state(true);
  });
  await journal.tail;
  const ctx=journal.capture({generated_revision:1});
  const first=journal.observe(ctx,call);await tick();
  const second=journal.observe(ctx,call);
  const clear=journal.change("clear");
  finish(state(true));
  assert.equal(await first,true);
  assert.equal(await second,false);
  assert.equal(await clear,true);
  assert.deepEqual(methods,["GET","POST","PUT"]);
  assert.equal(journal.snapshot().data.generation,next);
});
