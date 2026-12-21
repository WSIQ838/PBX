import {test} from "node:test";
import assert from "node:assert/strict";
import {ForegroundRinger} from "../src/ringer.js";
function fixture(){
  let ticks,started=0,stopped=0,disconnected=0,closed=0;
  const ctx={state:"running",currentTime:0,destination:{},resume:async()=>{},close:async()=>{closed++;},
    createOscillator:()=>({frequency:{},connect(){},disconnect(){disconnected++;},start(){started++;},stop(){stopped++;}}),
    createGain:()=>({gain:{},connect(){},disconnect(){disconnected++;}})};
  const timers={setInterval(fn){ticks=fn;return 1;},clearInterval(){ticks=null;}};
  return {ctx,timers,counts:()=>({started,stopped,disconnected,closed}),tick:()=>ticks?.(),active:()=>!!ticks};
}
test("ringer starts only for incoming calls and stops/disconnects all nodes on answer, decline or page close",async()=>{
  const f=fixture(),r=new ForegroundRinger(()=>f.ctx,f.timers);
  r.arm();await Promise.resolve();
  assert.equal(f.counts().started,0);
  r.setRinging(true);r.setRinging(true);assert.equal(f.counts().started,1);
  f.tick();assert.equal(f.counts().started,2);
  r.setRinging(false);assert.equal(f.active(),false);assert.equal(f.counts().disconnected,4);
  f.tick();assert.equal(f.counts().started,2);
  r.setRinging(true);r.close();assert.equal(f.active(),false);assert.equal(f.counts().closed,1);
});
test("unavailable autoplay or delayed context resume never rings after cancellation",async()=>{
  const f=fixture();let resolve;
  f.ctx.state="suspended";
  f.ctx.resume=()=>new Promise(r=>resolve=r);
  const r=new ForegroundRinger(()=>f.ctx,f.timers);
  r.arm();r.setRinging(true);assert.equal(f.counts().started,0);
  r.close();f.ctx.state="running";resolve();await Promise.resolve();
  assert.equal(f.counts().started,0);assert.equal(f.active(),false);
  const denied=new ForegroundRinger(()=>{throw Error("audio unavailable");},f.timers);
  denied.arm();denied.setRinging(true);assert.equal(f.active(),false);
});
