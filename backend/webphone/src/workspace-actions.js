import {directoryDialNumber} from "./number-policy.js";
import {allowedTransferTarget,preparedFeatureNumber,quickFeatureCode} from "./call-features.js";

// A switchboard shortcut can only prepare an input or focus a review
// control. It cannot send SIP, tones, REFER, or any engine command.
export function workspaceIntent(profile,state,intent,callEpoch){
  if(!profile||!intent||typeof intent!=="object"||intent.revision!==profile.generated_revision||state.busy)return null;
  const idle=state.call==="idle",registered=state.registration==="registered";
  if(intent.kind==="dial"){
    if(!idle||!["registered","disconnected"].includes(state.registration))return null;
    const value=directoryDialNumber(intent.number,profile);
    return value?{field:"number",value}:null;
  }
  if(state.lineLimit===2)return null; // Multi-dialog feature use is deliberately not enabled.
  if(!registered||!Number.isSafeInteger(intent.callEpoch)||intent.callEpoch!==callEpoch)return null;
  if(intent.kind==="retrieve"||intent.kind==="pickup"){
    const value=preparedFeatureNumber(profile,intent.kind==="pickup"?"*8":intent.number);
    return idle&&value&&(intent.kind==="pickup"||value!=="*8")?{field:"number",value}:null;
  }
  if(state.call!=="active"||state.held||state.transferState||state.featureUsed)return null;
  if(intent.kind==="transfer"){
    const value=allowedTransferTarget(profile,intent.number);
    return value&&!(state.direction==="outgoing"&&state.peer===value)?{field:"transfer",value}:null;
  }
  if(intent.kind==="park"&&quickFeatureCode(profile,state,"park"))return {field:"park",value:""};
  if(intent.kind==="dtmf"&&quickFeatureCode(profile,state,"blind"))return {field:"dtmf",value:""};
  return null;
}

export function boardPhoneState(profile,state,callEpoch){
  const revision=profile?.generated_revision??null;
  const candidate={revision,callEpoch};
  const ready=(kind,number)=>!!workspaceIntent(profile,state,{...candidate,kind,number},callEpoch);
  return {revision,callEpoch,registration:state.registration,call:state.call,
    canDial:!state.busy&&state.call==="idle"&&["disconnected","registered"].includes(state.registration),
    transferTargets:(profile?.call_features?.native_refer_targets||[]).filter(number=>ready("transfer",number)),
    parkingSlots:(profile?.call_features?.parking_slots||[]).filter(number=>ready("retrieve",number)),
    pickup:ready("pickup"),park:ready("park"),dtmf:ready("dtmf")};
}
