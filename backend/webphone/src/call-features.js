// These UI checks never grant a SIP feature. The generated Asterisk contexts,
// endpoint opt-ins and actual bridge flags are the authority.
import {directoryDialNumber} from "./number-policy.js";

export function allowedTransferTarget(profile,value){
  if(!profile||!Array.isArray(profile.call_features?.native_refer_targets))return "";
  const n=directoryDialNumber(value,profile);
  return n&&profile.call_features.native_refer_targets.includes(n)?n:"";
}
export function preparedFeatureNumber(profile,value){
  if(!profile)return "";
  const f=profile.call_features;
  if(value==="*8"&&f?.pickup===true)return value;
  if(typeof value==="string"&&/^[7-8][0-9]{2}$/.test(value)&&Array.isArray(f?.parking_slots)&&f.parking_slots.includes(value))return value;
  return "";
}
export function quickFeatureCode(profile,state,kind){
  if(!profile||state.registration!=="registered"||state.call!=="active"||state.held||state.busy||
      state.direction!=="outgoing"||!directoryDialNumber(state.peer,profile))return "";
  const f=profile.call_features;
  if(kind==="park"&&Array.isArray(f?.parking_targets)&&f.parking_targets.includes(state.peer))return "#72";
  if(f?.dtmf_transfer===true&&Array.isArray(f.dtmf_transfer_targets)&&f.dtmf_transfer_targets.includes(state.peer)){
    if(kind==="blind")return "#1";
    if(kind==="attended")return "*2";
  }
  return "";
}

// Only fixed SIP-fragment status classifications are exported to UI.
// No raw SIP body, address, reason phrase, caller information or headers.
export function referNotifyResult(request){
  if(typeof request?.getHeader!=="function")return "";
  const event=request.getHeader("Event"),type=request.getHeader("Content-Type");
  if(typeof event!=="string"||event.split(";")[0].trim().toLowerCase()!=="refer"||
     typeof type!=="string"||type.split(";")[0].trim().toLowerCase()!=="message/sipfrag"||
     typeof request.body!=="string"||request.body.length>4096)return "";
  const code=Number(/^SIP\/2\.0 ([1-6][0-9]{2})(?:[ \t]|\r?\n|$)/.exec(request.body)?.[1]);
  return code>=200&&code<300?"reported-answered":code>=300&&code<700?"refused":code>=100&&code<200?"progress":"";
}
