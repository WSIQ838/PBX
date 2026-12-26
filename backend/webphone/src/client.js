import { Web } from "sip.js";
import { Phone, directoryDialNumber, connectedDuration, editDialNumber } from "./phone-core.js";
import { MediaMonitor,mediaLabel } from "./media-monitor.js";
import { AudioInputs } from "./audio-input.js";
import { ForegroundRinger } from "./ringer.js";
import { SingleSessionUser } from "./session-user.js";
import { signalingDiagnostic } from "./signaling-diagnostic.js";
const $=id=>document.getElementById(id);
const audio=$("webphone-audio");
let profile, profileLoader, view=0, connecting=false, callClock=null;
const ringer=new ForegroundRinger(()=>new (window.AudioContext||window.webkitAudioContext)());
const monitor=new MediaMonitor(()=>renderMedia(phone.state));
const inputs=new AudioInputs(navigator.mediaDevices,s=>{renderInputs(s);$("webphone-connect").disabled=!inputEditable()||s.busy;});
const defaultHandler=Web.defaultSessionDescriptionHandlerFactory();
const phone=new Phone((p,password,delegate)=>{
  const epoch=phone.epoch;
  return new SingleSessionUser(Web.SessionManager,p.wss_url,{
  aor:p.aor,delegate,reconnectionAttempts:0,
  sendDTMFUsingSessionDescriptionHandler:true,
  media:{constraints:{audio:inputs.constraints(),video:false},remote:{audio}},
  userAgentOptions:{authorizationUsername:p.extension,authorizationPassword:password,
    // Use the authenticated extension in the Contact user part instead of an
    // unrelated random alias for Asterisk's native reachability requests.
    contactName:p.extension,
    logBuiltinEnabled:false,logConfiguration:false,logLevel:"warn",
    logConnector:(level,category,_label,content)=>{
      const code=signalingDiagnostic(level,category,content);
      if(code)console.warn("PBX signaling diagnostic: "+code);
    },
    sessionDescriptionHandlerFactory:(session,options)=>{
      const handler=defaultHandler(session,options);
      if(epoch===phone.epoch && phone.state.registration==="registered")monitor.attach(handler.peerConnection);
      return handler;
    },
    sessionDescriptionHandlerFactoryOptions:{peerConnectionConfiguration:{iceServers:p.ice_servers??[],iceTransportPolicy:p.ice_transport_policy??"all"},iceGatheringTimeout:p.ice_servers?.length?10000:5000}}
  });
},render);
function renderMedia(s){
  const label=$("webphone-media");
  if(s.registration!=="registered"||s.call==="idle"){
    monitor.stop();label.hidden=true;return;
  }
  label.hidden=false;
  const message=mediaLabel(monitor.latest,s.held,profile?.ice_transport_policy==="relay");
  if(label.textContent!==message)label.textContent=message;
}
function inputEditable(){return !!profile&&!connecting&&phone.state.registration==="disconnected";}
function renderInputs(s=inputs.snapshot()){
  const select=$("webphone-input");
  select.replaceChildren(new Option("System default",""));
  for(const d of s.devices)select.add(new Option(d.label,d.id));
  select.value=s.selected;
  select.disabled=!inputEditable()||s.busy||!s.devices.length;
  $("webphone-input-refresh").disabled=!inputEditable()||s.busy;
  $("webphone-input-status").textContent=s.status;
}
$("webphone-input-refresh").addEventListener("click",()=>{if(inputEditable())void inputs.discover();});
$("webphone-input").addEventListener("change",e=>{if(inputEditable())inputs.select(e.target.value);});
function renderCallDetails(s){
  const party=$("webphone-call-party"),duration=$("webphone-duration");
  party.hidden=s.call==="idle";
  party.textContent=s.call==="idle"?"":(s.direction==="incoming"?"Caller ID: ":"Dialed: ")+s.peer;
  const running=s.registration==="registered"&&s.call==="active"&&s.startedAt!==null;
  duration.hidden=!running;
  if(running){
    const update=()=>duration.textContent="Connected "+connectedDuration(phone.state.startedAt,performance.now());
    update();
    if(callClock===null)callClock=setInterval(update,1000);
  }else{
    if(callClock!==null)clearInterval(callClock);
    callClock=null;duration.textContent="";
  }
}
function renderRinger(s){
  ringer.setRinging(!!profile&&s.registration==="registered"&&s.call==="incoming"&&!s.busy&&$("webphone-ringer").checked);
}
$("webphone-ringer").addEventListener("change",()=>{
  if($("webphone-ringer").checked)ringer.arm();
  renderRinger(phone.state);
});
function renderRecentCalls(s){
  const body=$("webphone-recent-calls"),rows=s.recentCalls;
  body.replaceChildren();
  $("webphone-recent-empty").hidden=rows.length>0;
  $("webphone-recent-wrap").hidden=!rows.length;
  $("webphone-clear-calls").disabled=!rows.length;
  for(const row of rows){
    const tr=document.createElement("tr");
    const values=[new Date(row.endedAt).toLocaleString(),row.direction==="incoming"?"Incoming":"Outgoing",
      row.peer,row.result,row.durationSeconds===null?"—":connectedDuration(0,row.durationSeconds*1000)];
    for(const value of values){const td=document.createElement("td");td.textContent=value;tr.append(td);}
    const td=document.createElement("td");
    // Only re-prepare a previously dialed numeric internal destination.
    // Caller ID is not proof of identity, and feature codes are never replayed.
    const number=row.direction==="outgoing"&&profile?directoryDialNumber(row.peer,profile):"";
    if(number){
      const button=document.createElement("button");button.type="button";button.className="secondary";
      button.textContent="Prepare "+number;button.disabled=s.registration!=="registered"||s.call!=="idle"||s.busy;
      button.addEventListener("click",()=>{if(phone.state.registration==="registered"&&phone.state.call==="idle"&&!phone.state.busy){$("webphone-number").value=number;$("webphone-number").focus();}});
      td.append(button);
    }else td.textContent="—";
    tr.append(td);body.append(tr);
  }
}
$("webphone-clear-calls").addEventListener("click",()=>phone.clearRecentCalls());
function render(s){
  $("webphone-status").textContent=s.status;
  const registered=s.registration==="registered", idle=s.call==="idle", active=s.call==="active";
  $("webphone-connect").disabled=!profile||connecting||inputs.busy||s.registration!=="disconnected";
  renderInputs();
  $("webphone-disconnect").disabled=["disconnected","disconnecting"].includes(s.registration);
  $("webphone-password").disabled=s.registration!=="disconnected";
  $("webphone-call").disabled=!registered||!idle||s.busy;
  $("webphone-number").disabled=!registered||!idle;
  $("webphone-dial-pad").hidden=!idle;
  $("webphone-incall").hidden=!active;
  for(const b of document.querySelectorAll("[data-dial-digit],#webphone-dial-backspace,#webphone-dial-clear"))b.disabled=!registered||!idle||s.busy;
  $("webphone-answer").disabled=!registered||s.call!=="incoming"||s.busy;
  $("webphone-decline").disabled=$("webphone-answer").disabled;
  $("webphone-hangup").disabled=!registered||!["outgoing","active"].includes(s.call)||s.busy;
  $("webphone-hold").disabled=!registered||!active||s.busy;
  $("webphone-mute").disabled=$("webphone-hold").disabled;
  $("webphone-hold").textContent=s.held?"Resume":"Hold";
  $("webphone-mute").textContent=s.muted?"Unmute":"Mute";
  document.querySelectorAll("[data-dtmf]").forEach(b=>b.disabled=!registered||!active||s.held||s.busy);
  if(idle){audio.srcObject=null;}
  renderMedia(s);
  renderRinger(s);
  renderCallDetails(s);
  renderRecentCalls(s);
}
$("webphone-signin").addEventListener("submit",async e=>{
  e.preventDefault();if(!profile||!profileLoader||connecting||inputs.busy)return;
  const password=$("webphone-password").value;$("webphone-password").value="";
  if(!window.isSecureContext||!navigator.mediaDevices){$("webphone-status").textContent="A trusted HTTPS browser with microphone access is required.";return;}
  const current=view;let error;connecting=true;
  if($("webphone-ringer").checked)ringer.arm();
  render(phone.state);
  try{
    const fresh=await profileLoader();
    if(current!==view)return;
    profile=fresh;
    renderProfile();
    if(profile.turn_expires_at && profile.turn_expires_at*1000<=Date.now())throw Error("TURN credentials expired. Reopen the phone.");
    await phone.connect(profile,password);
  }catch(err){error=err.message;}
  finally{connecting=false;render(phone.state);if(current===view&&error)$("webphone-status").textContent=error;}
});
$("webphone-dial").addEventListener("submit",e=>{e.preventDefault();void phone.action("call",$("webphone-number").value);});
function prepareDigit(key){
  const s=phone.state;
  if(s.registration!=="registered"||s.call!=="idle"||s.busy)return;
  const field=$("webphone-number");field.value=editDialNumber(field.value,key);
}
for(const b of document.querySelectorAll("[data-dial-digit]"))b.addEventListener("click",()=>prepareDigit(b.dataset.dialDigit));
$("webphone-dial-backspace").addEventListener("click",()=>prepareDigit("backspace"));
$("webphone-dial-clear").addEventListener("click",()=>prepareDigit("clear"));

$("webphone-disconnect").addEventListener("click",()=>void phone.close());
for(const action of ["answer","decline","hangup","hold","mute"])
  $("webphone-"+action).addEventListener("click",()=>void phone.action(action));
for(const digit of "123456789*0#"){
  const b=document.createElement("button");b.type="button";b.className="secondary";b.dataset.dtmf=digit;b.textContent=digit;
  b.addEventListener("click",()=>void phone.action("dtmf",digit));$("webphone-keypad").append(b);
}
function renderProfile(){
  $("webphone-extension").textContent="Extension "+profile.extension+" · WSS / DTLS-SRTP"
    +(profile.ice_transport_policy==="relay"?" · TURN relay required":profile.ice_servers?.length?" · TURN available":"");
}
function close(){
  ++view;profile=undefined;profileLoader=undefined;inputs.reset();ringer.close();$("webphone-ringer").checked=true;$("webphone-password").value="";$("webphone-number").value="";
  void phone.close();audio.srcObject=null;render(phone.state);
}
window.PBXWebphone={
  async open(load,directoryNumber=""){
    const id=++view;profile=undefined;profileLoader=load;inputs.reset();phone.clearRecentCalls();render(phone.state);
    $("webphone-status").textContent="Checking browser-phone availability…";
    try{
      const p=await load();if(id!==view)return;
      profile=p;renderProfile();
      // Prefill only after the assigned user's HTTPS profile is approved.
      // Connecting and initiating a call remain separate explicit actions.
      if(phone.state.call==="idle")$("webphone-number").value=directoryDialNumber(directoryNumber,p);
      render(phone.state);
    }catch(err){if(id===view)$("webphone-status").textContent=err.message;}
  },close
};
window.addEventListener("pagehide",close);
render(phone.state);
