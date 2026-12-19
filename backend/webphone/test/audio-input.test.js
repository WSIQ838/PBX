import {test} from "node:test";
import assert from "node:assert/strict";
import {AudioInputs} from "../src/audio-input.js";
test("only explicit discovery requests microphone, stops probe tracks and uses exact opted-in device",async()=>{
  let requests=0,stopped=0;
  const devices=[
    {kind:"audioinput",deviceId:"default",label:"Default"},
    {kind:"audioinput",deviceId:"mic1",label:"Headset"},
    {kind:"audioinput",deviceId:"mic1",label:"Duplicate"},
    {kind:"audioinput",deviceId:"mic2",label:""},
    {kind:"audiooutput",deviceId:"speaker",label:"Speaker"},
    {kind:"videoinput",deviceId:"camera",label:"Camera"}
  ];
  const inputs=new AudioInputs({
    getUserMedia:async c=>{requests++;assert.deepEqual(c,{audio:true,video:false});return {getTracks:()=>[{stop(){stopped++;}}]};},
    enumerateDevices:async()=>devices
  },()=>{});
  assert.equal(requests,0);
  assert.equal(inputs.constraints(),true);
  await inputs.discover();
  assert.equal(stopped,1);
  assert.deepEqual(inputs.snapshot().devices,[{id:"mic1",label:"Headset"},{id:"mic2",label:"Microphone 2"}]);
  assert.equal(inputs.select("speaker"),false);
  assert.equal(inputs.select("mic1"),true);
  assert.deepEqual(inputs.constraints(),{deviceId:{exact:"mic1"}});
  devices.splice(1,2);
  await inputs.discover();
  assert.equal(inputs.constraints(),true);
  assert.equal(stopped,2);
});
test("permission denial and stale permission completion clear preferences, stop late tracks, and expose no raw error",async()=>{
  let resolve,stopped=0;
  const inputs=new AudioInputs({
    getUserMedia:()=>new Promise(r=>resolve=r),
    enumerateDevices:async()=>[{kind:"audioinput",deviceId:"secret",label:"Private"}]
  },()=>{});
  const old=inputs.discover();
  assert.equal(inputs.snapshot().busy,true);
  inputs.reset();
  resolve({getTracks:()=>[{stop(){stopped++;}}]});
  await old;
  assert.equal(stopped,1);
  assert.deepEqual(inputs.snapshot(),{devices:[],selected:"",busy:false,status:""});
  inputs.mediaDevices.getUserMedia=async()=>{throw Error("private driver identifier");};
  await inputs.discover();
  assert.match(inputs.snapshot().status,/Could not list/);
  assert.doesNotMatch(JSON.stringify(inputs.snapshot()),/private driver/);
});
