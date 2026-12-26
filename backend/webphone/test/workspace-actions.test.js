import test from "node:test";
import assert from "node:assert/strict";
import {workspaceIntent,boardPhoneState} from "../src/workspace-actions.js";
const profile={extension:"101",sip_domain:"test.invalid",generated_revision:7,
  call_features:{native_refer_targets:["102","103"],parking_slots:["721","722"],parking_targets:["102"],pickup:true,dtmf_transfer:true,dtmf_transfer_targets:["102"]}};
const idle={registration:"registered",call:"idle",busy:false};
const active={...idle,call:"active",direction:"outgoing",peer:"102",held:false};
const intent=(kind,number="",changes={})=>({kind,number,revision:7,callEpoch:4,...changes});
const prepare=(state,kind,number="",changes={})=>workspaceIntent(profile,state,intent(kind,number,changes),4);

test("switchboard prepares only allowed internal or assigned retrieval/pickup inputs",()=>{
  assert.deepEqual(prepare(idle,"dial","102"),{field:"number",value:"102"});
  assert.deepEqual(prepare({...idle,registration:"disconnected"},"dial","102"),{field:"number",value:"102"});
  for(const n of ["911","988","101","*43","*8","sip:102@invalid","+15551234567"])assert.equal(prepare(idle,"dial",n),null);
  assert.deepEqual(prepare(idle,"pickup"),{field:"number",value:"*8"});
  assert.deepEqual(prepare(idle,"retrieve","721"),{field:"number",value:"721"});
  for(const n of ["723","*8","911","sip:721@invalid"])assert.equal(prepare(idle,"retrieve",n),null);
  assert.equal(prepare({...idle,registration:"disconnected"},"pickup"),null);
  assert.equal(prepare(active,"retrieve","721"),null);
  assert.equal(prepare({...idle,busy:true},"dial","102"),null);
  assert.equal(prepare(idle,"dial","102",{revision:6}),null);
  assert.equal(prepare(idle,"pickup","",{callEpoch:3}),null);
});

test("transfer and park shortcuts review only the current eligible dialog",()=>{
  assert.deepEqual(prepare(active,"transfer","103"),{field:"transfer",value:"103"});
  assert.deepEqual(prepare(active,"park"),{field:"park",value:""});
  assert.deepEqual(prepare(active,"dtmf"),{field:"dtmf",value:""});
  assert.equal(prepare(active,"transfer","102"),null);
  assert.equal(prepare(active,"transfer","999"),null);
  assert.equal(prepare(active,"transfer","103",{callEpoch:3}),null);
  assert.equal(prepare(active,"transfer","103",{revision:8}),null);
  for(const state of [{...active,held:true},{...active,busy:true},{...active,transferState:"accepted"},{...active,featureUsed:true},idle]){
    assert.equal(prepare(state,"transfer","103"),null);
    assert.equal(prepare(state,"park"),null);
  }
  assert.equal(prepare({...active,peer:"*43"},"park"),null);
  assert.equal(prepare({...active,direction:"incoming"},"dtmf"),null);
  const s=boardPhoneState(profile,active,4);
  assert.deepEqual(s.transferTargets,["103"]);
  assert.equal(s.canDial,false);
  assert.deepEqual(s.parkingSlots,[]);
  assert.equal(s.pickup,false);assert.equal(s.park,true);
  assert.equal("peer" in s,false);
  assert.equal(boardPhoneState(undefined,idle,4).revision,null);
});
