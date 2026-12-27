import test from "node:test";
import assert from "node:assert/strict";
import {PhoneLease,samePhoneBinding} from "../src/phone-lease.js";
const binding={extension:"101",aor:"sip:101@pbx.example.test",sip_domain:"pbx.example.test",
  wss_url:"wss://pbx.example.test:8089/ws",media_security:"DTLS-SRTP",
  generated_revision:3,ice_transport_policy:"all",call_features:{native_refer_targets:["102"],dtmf_transfer:false,
    dtmf_transfer_targets:[],parking_slots:[],parking_targets:[],external_dial_numbers:[],pickup:false}};

test("compare binding only, never relay credentials",()=>{
  assert.equal(samePhoneBinding({...binding,ice_servers:[{credential:"test"}]},binding),true);
  assert.equal(samePhoneBinding(binding,structuredClone(binding)),true);
  assert.equal(samePhoneBinding(binding,{...binding,call_features:{...binding.call_features,native_refer_targets:["103"]}}),false);
  assert.equal(samePhoneBinding(binding,{...binding,call_features:{...binding.call_features,pickup:true}}),false);
  assert.equal(samePhoneBinding(binding,{...binding,call_features:{...binding.call_features,external_dial_numbers:["2025550102"]}}),false);
  for(const key of Object.keys(binding)){
    assert.equal(samePhoneBinding(binding,{...binding,[key]:null}),false);
    const missing={...binding};delete missing[key];
    assert.equal(samePhoneBinding(binding,missing),false);
  }
});
test("deduplicate concurrent checks and stop on a changed binding",async()=>{
  let lost=0,loads=0,resolve;
  const lease=new PhoneLease(()=>lost++,10000,1000);
  try{
    lease.start(binding,()=>{loads++;return new Promise(r=>resolve=r);});
    const first=lease.check(),second=lease.check();
    assert.equal(first,second);
    await Promise.resolve();assert.equal(loads,1);
    resolve(binding);assert.equal(await first,true);
    const next=lease.check();await Promise.resolve();
    resolve({...binding,generated_revision:4});
    assert.equal(await next,false);assert.equal(lost,1);
    assert.equal(await lease.check(),false);
  }finally{lease.stop();}
});
test("timeout or rejected permission closes once",async()=>{
  for(const load of [()=>new Promise(()=>{}),()=>Promise.reject(Error("forbidden"))]){
    let lost=0;const lease=new PhoneLease(()=>lost++,10000,5);
    try{lease.start(binding,load);assert.equal(await lease.check(),false);assert.equal(lost,1);}
    finally{lease.stop();}
  }
});
test("stopping an in-flight check settles it without revoking a newer lease",async()=>{
  let resolve,lost=0;
  const lease=new PhoneLease(()=>lost++,10000,1000);
  try{
    lease.start(binding,()=>new Promise(r=>resolve=r));
    const old=lease.check();await Promise.resolve();
    lease.start(binding,()=>Promise.resolve(binding));
    assert.equal(await old,false);resolve({...binding,generated_revision:4});
    assert.equal(await lease.check(),true);assert.equal(lost,0);
  }finally{lease.stop();}
});
