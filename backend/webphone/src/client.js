import {workspaceIntent,boardPhoneState} from "./workspace-actions.js";
import {BrowserJournal} from "./browser-journal.js";
import {allowedTransferTarget,preparedFeatureNumber,quickFeatureCode} from "./call-features.js";
import { Web,Invitation } from "sip.js";
import { TwoLineUser } from "./two-line-user.js";
import { TwoLinePhone } from "./two-line-phone.js";
import {approvedExternalDialNumber} from "./number-policy.js";
import { Phone, directoryDialNumber, connectedDuration, editDialNumber } from "./phone-core.js";
import { MediaMonitor,mediaLabel } from "./media-monitor.js";
import { AudioInputs } from "./audio-input.js";
import { ForegroundRinger } from "./ringer.js";
import { SingleSessionUser } from "./session-user.js";
import { signalingDiagnostic } from "./signaling-diagnostic.js";
import { PhoneLease } from "./phone-lease.js";
const $=id=>document.getElementById(id);
const audio=$("webphone-audio");
let profile, profileLoader, leaseLoader, view=0, connecting=false, callClock=null, workspace="", leaseNotice=false;
const lease=new PhoneLease(()=>close("Phone permission or configuration changed. Reopen the phone to reconnect.",true));
const ringer=new ForegroundRinger(()=>new (window.AudioContext||window.webkitAudioContext)());
const monitor=new MediaMonitor(()=>renderMedia(phone.state));
const inputs=new AudioInputs(navigator.mediaDevices,s=>{renderInputs(s);$("webphone-connect").disabled=!inputEditable()||s.busy;});
const defaultHandler=Web.defaultSessionDescriptionHandlerFactory();
const journal=new BrowserJournal(renderJournal);
let phone;
const singlePhone=new Phone((p,password,delegate)=>{
  const epoch=singlePhone.epoch;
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
      if(phone===singlePhone && epoch===singlePhone.epoch && singlePhone.state.registration==="registered")monitor.attach(handler.peerConnection);
      return handler;
    },
    sessionDescriptionHandlerFactoryOptions:{peerConnectionConfiguration:{iceServers:p.ice_servers??[],iceTransportPolicy:p.ice_transport_policy??"all"},iceGatheringTimeout:p.ice_servers?.length?10000:5000}}
  });
},s=>{if(phone===singlePhone)render(s);});
const twoLinePhone=new TwoLinePhone((p,password,delegate)=>new TwoLineUser(Web.SessionManager,p.wss_url,{
  aor:p.aor,delegate,reconnectionAttempts:0,sendDTMFUsingSessionDescriptionHandler:true,
  media:{constraints:{audio:inputs.constraints(),video:false}},
  userAgentOptions:{authorizationUsername:p.extension,authorizationPassword:password,contactName:p.extension,
    logBuiltinEnabled:false,logConfiguration:false,logLevel:"warn",
    logConnector:(level,category,_label,content)=>{
      const code=signalingDiagnostic(level,category,content);if(code)console.warn("PBX signaling diagnostic: "+code);
    },
    sessionDescriptionHandlerFactory:defaultHandler,
    sessionDescriptionHandlerFactoryOptions:{peerConnectionConfiguration:{iceServers:p.ice_servers??[],iceTransportPolicy:p.ice_transport_policy??"all"},iceGatheringTimeout:p.ice_servers?.length?10000:5000}}
},s=>s instanceof Invitation,{factory:Web.defaultSessionDescriptionHandlerFactory,
  acquire:constraints=>constraints.audio||constraints.video?navigator.mediaDevices.getUserMedia(constraints):Promise.resolve(new MediaStream())}),
  s=>{if(phone===twoLinePhone)render(s);});
phone=singlePhone;
const observer={start:p=>journal.capture(p),finish:(context,record)=>journal.observe(context,record)};
singlePhone.observer=observer;twoLinePhone.observer=observer;

function syncSelectedMedia(s){
  if(s.lineLimit!==2)return;
  const {peer,stream}=phone.media();
  if(monitor.peer!==peer){if(peer)monitor.attach(peer);else monitor.stop();}
  if(audio.srcObject!== (stream??null)){
    audio.srcObject=stream??null;
    if(stream)void audio.play().catch(()=>{});
  }
}
function renderLines(s){
  const panel=$("webphone-lines");panel.hidden=s.lineLimit!==2;
  $("webphone-two-lines").disabled=connecting||s.registration!=="disconnected";
  $("phone-dock-lines").hidden=panel.hidden||s.registration!=="registered";
  if(panel.hidden)return;
  for(const line of s.lines)for(const prefix of ["webphone-line-","phone-dock-line-"]){
    const b=$(prefix+line.slot);
    const label=line.call==="idle"?"Available":line.held?"On hold":{incoming:"Ringing",outgoing:"Dialing",active:"Connected"}[line.call];
    b.querySelector("span").textContent=label+(line.peer?" · "+line.peer:"");
    b.dataset.state=line.held?"held":line.call;
    b.setAttribute("aria-pressed",String(s.selectedLine===line.slot));
    b.disabled=s.selectedLine===line.slot||!line.canSelect;
  }
}
for(const prefix of ["webphone-line-","phone-dock-line-"])for(const slot of [1,2])$(prefix+slot).addEventListener("click",()=>{
  if(phone===twoLinePhone&&phone.select(slot)){
    $("webphone-number").value="";preparedBoardRevision=null;$("webphone-intent-status").textContent="";
  }
});


function renderMedia(s){
  const label=$("webphone-media");
  if(s.registration!=="registered"||s.call==="idle"){
    monitor.stop();label.hidden=true;return;
  }
  label.hidden=false;
  const message=s.lineLimit===2&&s.held?"Media: on hold — local audio detached":mediaLabel(monitor.latest,s.held,profile?.ice_transport_policy==="relay");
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
  const incoming=s.lineLimit===2?s.lines.some(l=>l.call==="incoming")&&!s.lines.some(l=>l.call==="active"&&!l.held||l.call==="outgoing"):s.call==="incoming";
  ringer.setRinging(!!profile&&s.registration==="registered"&&incoming&&!s.busy&&$("webphone-ringer").checked);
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
function renderJournal(snapshot=journal.snapshot()){
  const {data,busy,message}=snapshot;
  const enabled=data?.enabled===true,supported=data?.supported===true;
  $("webphone-history-refresh").disabled=!journal.transport||busy;
  $("webphone-history-enable").disabled=!supported||enabled||busy||!profile;
  $("webphone-history-clear").disabled=!enabled||busy;
  $("webphone-history-disable").disabled=!enabled||busy;
  const rows=enabled?data.entries:[];
  const body=$("webphone-saved-rows");body.replaceChildren();
  $("webphone-saved-wrap").hidden=!rows.length;
  $("webphone-history-status").textContent=message||(busy?"Checking saved history…":!data?
    "Open or refresh the assigned phone workspace to check history.":!supported?
    "Saved history is not available on this database schema.":enabled?
    rows.length+" saved observations.":"Saved history is off.");
  const labels={"connected":"Connected","not-answered":"Not answered","not-connected":"Not connected","could-not-start":"Could not start"};
  for(const row of rows){
    const tr=document.createElement("tr"),values=[new Date(row.recorded_at*1000).toLocaleString(),
      row.direction==="incoming"?"Incoming":"Outgoing",row.peer||(row.direction==="incoming"?"Unknown caller":"Redacted outgoing"),
      labels[row.result]||"Unknown",row.connected_seconds===null?"—":connectedDuration(0,row.connected_seconds*1000)];
    for(const value of values){const td=document.createElement("td");td.textContent=value;tr.append(td);}
    const cell=document.createElement("td"),number=row.direction==="outgoing"&&profile?directoryDialNumber(row.peer,profile):"";
    if(number){
      const button=document.createElement("button");button.type="button";button.className="secondary";button.textContent="Prepare "+number;
      button.disabled=phone.state.registration!=="registered"||phone.state.call!=="idle"||phone.state.busy;
      button.addEventListener("click",()=>{
        if(journal.data?.enabled&&journal.data.generation===data.generation&&phone.state.registration==="registered"&&phone.state.call==="idle"&&!phone.state.busy&&directoryDialNumber(number,profile)){
          $("webphone-number").value=number;$("webphone-number").focus();
        }
      });cell.append(button);
    }else cell.textContent="—";
    tr.append(cell);body.append(tr);
  }
}
$("webphone-history-refresh").addEventListener("click",()=>void journal.refresh());
$("webphone-history-enable").addEventListener("click",()=>{
  if(!$("webphone-history-enable").disabled&&confirm("Save future browser-observed call metadata on this PBX for up to 30 days?"))
    void journal.change("enable");
});
$("webphone-history-clear").addEventListener("click",()=>{
  if(!$("webphone-history-clear").disabled&&confirm("Clear all saved call observations for this account?"))void journal.change("clear");
});
$("webphone-history-disable").addEventListener("click",()=>{
  if(!$("webphone-history-disable").disabled&&confirm("Disable saved history and delete all saved observations for this account?"))void journal.change("disable");
});
function renderChoices(select,values,label,predicate=()=>true){
  const previous=select.value;
  const choices=Array.isArray(values)?values:[];
  // Keep the selected value across ordinary media/registration renders.
  if(select.options.length!==choices.length+1||choices.some((n,i)=>select.options[i+1]?.value!==n)){
    select.replaceChildren(new Option(label,""),...choices.map(n=>new Option(n,n)));
  }
  for(const option of select.options)option.disabled=!!option.value&&!predicate(option.value);
  select.value=choices.includes(previous)&&predicate(previous)?previous:"";
}
let featureCallEpoch=-1,boardPhoneKey="",preparedBoardRevision=null;
function renderFeatures(s){
  if(featureCallEpoch!==phone.callEpoch){
    featureCallEpoch=phone.callEpoch;$("webphone-transfer-target").value="";
  }
  const f=s.lineLimit===2?null:profile?.call_features;
  const native=Array.isArray(f?.native_refer_targets)&&f.native_refer_targets.length>0;
  const parking=Array.isArray(f?.parking_slots)&&f.parking_slots.length>0;
  const dtmf=f?.dtmf_transfer===true,pickup=f?.pickup===true;
  $("webphone-features").hidden=!(native||parking||dtmf||pickup);
  $("webphone-native-transfer").hidden=!native;
  $("webphone-dtmf-transfer").hidden=!dtmf;
  $("webphone-parking").hidden=!parking;
  $("webphone-pickup").hidden=!pickup;
  const active=s.registration==="registered"&&s.call==="active"&&!s.held&&!s.busy&&!s.transferState&&!s.featureUsed;
  const idle=s.registration==="registered"&&s.call==="idle"&&!s.busy;
  const target=$("webphone-transfer-target"),slot=$("webphone-parking-slot");
  renderChoices(target,f?.native_refer_targets,"Choose extension",n=>!!allowedTransferTarget(profile,n)&&!(s.direction==="outgoing"&&s.peer===n));
  renderChoices(slot,f?.parking_slots,"Choose space",n=>!!preparedFeatureNumber(profile,n));
  target.disabled=!(native&&active);
  $("webphone-transfer").disabled=target.disabled||!target.value;
  for(const [id,kind] of [["webphone-blind-code","blind"],["webphone-attended-code","attended"],["webphone-park","park"]])
    $(id).disabled=!active||!quickFeatureCode(profile,s,kind);
  slot.disabled=!(parking&&idle);
  $("webphone-prepare-park").disabled=slot.disabled||!slot.value;
  $("webphone-prepare-pickup").disabled=!(pickup&&idle);
  $("webphone-feature-status").textContent=s.featureMessage||"";
}
function renderDock(s){
  const dock=$("phone-dock");
  const visible=workspace&&workspace!=="webphone"&&(s.registration!=="disconnected"||connecting||leaseNotice);
  dock.hidden=!visible;
  $("phone-dock-status").textContent=s.lineLimit===2?"Line "+s.selectedLine+" · "+s.status:s.status;
  $("phone-dock-peer").hidden=s.call==="idle";$("phone-dock-peer").textContent=s.call==="idle"?"":s.peer;
  const allowed=s.registration==="registered"&&!s.busy;
  for(const [kind,show] of [["answer",s.call==="incoming"],["decline",s.call==="incoming"],
      ["hangup",["outgoing","active"].includes(s.call)],["hold",s.call==="active"],["mute",s.call==="active"]]){
    const control=$("phone-dock-"+kind);control.hidden=!show;control.disabled=!allowed||(kind==="mute"&&s.lineLimit===2&&s.held);
  }
  $("phone-dock-hold").textContent=s.held?"Resume":"Hold";
  $("phone-dock-mute").textContent=s.muted?"Unmute":"Mute";
}
function render(s){
  $("webphone-status").textContent=s.status;
  const registered=s.registration==="registered", idle=s.call==="idle", active=s.call==="active";
  $("webphone-connect").disabled=!profile||connecting||inputs.busy||s.registration!=="disconnected";
  renderInputs();
  $("webphone-disconnect").disabled=["disconnected","disconnecting"].includes(s.registration);
  $("webphone-password").disabled=s.registration!=="disconnected";
  $("webphone-call").disabled=!registered||!idle||s.busy;
  $("webphone-number").disabled=!registered||!idle;
  const approved=profile?.call_features?.external_dial_numbers;
  const external=Array.isArray(approved)?approved.filter(n=>approvedExternalDialNumber(n,approved)):[];
  const externalSelect=$("webphone-external-number");
  $("webphone-external-panel").hidden=!external.length;
  renderChoices(externalSelect,external,"Choose approved number");
  externalSelect.disabled=!registered||!idle||s.busy;
  $("webphone-prepare-external").disabled=externalSelect.disabled||!externalSelect.value;
  $("webphone-number").maxLength=external.length?16:12;
  $("webphone-dial-pad").hidden=!idle;
  $("webphone-incall").hidden=!active;
  for(const b of document.querySelectorAll("[data-dial-digit],#webphone-dial-backspace,#webphone-dial-clear"))b.disabled=!registered||!idle||s.busy;
  $("webphone-answer").disabled=!registered||s.call!=="incoming"||s.busy;
  $("webphone-decline").disabled=$("webphone-answer").disabled;
  $("webphone-hangup").disabled=!registered||!["outgoing","active"].includes(s.call)||s.busy;
  $("webphone-hold").disabled=!registered||!active||s.busy;
  $("webphone-mute").disabled=$("webphone-hold").disabled||(s.lineLimit===2&&s.held);
  $("webphone-hold").textContent=s.held?"Resume":"Hold";
  $("webphone-mute").textContent=s.muted?"Unmute":"Mute";
  document.querySelectorAll("[data-dtmf]").forEach(b=>b.disabled=!registered||!active||s.held||s.busy);
  if(idle){audio.srcObject=null;}
  syncSelectedMedia(s);renderLines(s);
  renderMedia(s);
  renderRinger(s);
  renderCallDetails(s);
  renderRecentCalls(s);renderFeatures(s);renderJournal();renderDock(s);
  const boardKey=JSON.stringify(boardPhoneState(profile,s,phone.callEpoch));
  if(boardPhoneKey!==boardKey){boardPhoneKey=boardKey;window.dispatchEvent(new Event("pbx-phone-state"));}
  if(s.registration==="registered"&&profile&&leaseLoader&&!lease.load){lease.start(profile,leaseLoader);void lease.check();}
  else if(s.registration==="disconnected"||s.registration==="disconnecting")lease.stop();
}
$("webphone-signin").addEventListener("submit",async e=>{
  e.preventDefault();if(!profile||!profileLoader||!leaseLoader||connecting||inputs.busy||phone.state.registration!=="disconnected")return;
  const password=$("webphone-password").value;$("webphone-password").value="";
  if(!window.isSecureContext||!navigator.mediaDevices){$("webphone-status").textContent="A trusted HTTPS browser with microphone access is required.";return;}
  const current=view;let error;connecting=true;
  if($("webphone-ringer").checked)ringer.arm();
  render(phone.state);
  try{
    const fresh=await profileLoader();
    if(current!==view)return;
    profile=fresh;
    if(preparedBoardRevision!==null&&preparedBoardRevision!==fresh.generated_revision){
      preparedBoardRevision=null;$("webphone-number").value="";
      $("webphone-intent-status").textContent="Configuration changed after selection. Prepare the destination again.";
    }
    renderProfile();
    if(profile.turn_expires_at && profile.turn_expires_at*1000<=Date.now())throw Error("TURN credentials expired. Reopen the phone.");
    phone=$("webphone-two-lines").checked?twoLinePhone:singlePhone;
    monitor.stop();audio.srcObject=null;render(phone.state);
    await phone.connect(profile,password);
  }catch(err){error=err.message;}
  finally{connecting=false;render(phone.state);if(current===view&&error)$("webphone-status").textContent=error;}
});
async function workspaceAction(kind,value=""){
  const controller=phone,epoch=phone.epoch,callEpoch=phone.callEpoch;
  const state={...phone.state};
  if(state.registration!=="registered"||state.busy)return;
  if(["call","answer","transfer","feature"].includes(kind)||(kind==="hold"&&state.lineLimit===2&&state.held)){
    if(kind==="call"&&state.call!=="idle"||kind==="answer"&&state.call!=="incoming")return;
    const allowed=await lease.check();
    if(!allowed||phone!==controller||phone.epoch!==epoch||phone.callEpoch!==callEpoch||phone.state.call!==state.call||phone.state.peer!==state.peer||phone.state.startedAt!==state.startedAt)return;
  }
  await phone.action(kind,value);
}
$("webphone-dial").addEventListener("submit",e=>{e.preventDefault();preparedBoardRevision=null;$("webphone-intent-status").textContent="";void workspaceAction("call",$("webphone-number").value);});
$("webphone-number").addEventListener("input",()=>{preparedBoardRevision=null;$("webphone-intent-status").textContent="";});
function prepareDigit(key){
  const s=phone.state;
  if(s.registration!=="registered"||s.call!=="idle"||s.busy)return;
  preparedBoardRevision=null;$("webphone-intent-status").textContent="";
  const field=$("webphone-number");field.value=editDialNumber(field.value,key,!!profile?.call_features?.external_dial_numbers?.length);
}
for(const b of document.querySelectorAll("[data-dial-digit]"))b.addEventListener("click",()=>prepareDigit(b.dataset.dialDigit));
$("webphone-dial-backspace").addEventListener("click",()=>prepareDigit("backspace"));
$("webphone-dial-clear").addEventListener("click",()=>prepareDigit("clear"));

$("webphone-transfer-target").addEventListener("change",()=>renderFeatures(phone.state));
$("webphone-external-number").addEventListener("change",()=>render(phone.state));
$("webphone-prepare-external").addEventListener("click",()=>{
  const s=phone.state,number=$("webphone-external-number").value;
  if(s.registration!=="registered"||s.call!=="idle"||s.busy||
    !approvedExternalDialNumber(number,profile?.call_features?.external_dial_numbers))return;
  preparedBoardRevision=null;$("webphone-number").value=number;
  $("webphone-intent-status").textContent="Review the number and press Call to place the carrier call.";
  $("webphone-number").focus();
});
$("webphone-parking-slot").addEventListener("change",()=>renderFeatures(phone.state));
$("webphone-transfer").addEventListener("click",()=>{
  const target=$("webphone-transfer-target").value;
  if(!$("webphone-transfer").disabled&&allowedTransferTarget(profile,target)&&confirm("Transfer this call to extension "+target+"?"))
    void workspaceAction("transfer",target);
});
for(const [id,kind] of [["webphone-blind-code","blind"],["webphone-attended-code","attended"],["webphone-park","park"]]){
  $(id).addEventListener("click",()=>{
    if(!$(id).disabled&&quickFeatureCode(profile,phone.state,kind)&&confirm("Send the PBX feature tones on this call? Listen for the PBX prompt; the request may not complete."))
      void workspaceAction("feature",kind);
  });
}
function prepareFeature(value){
  const s=phone.state,n=preparedFeatureNumber(profile,value);
  if(n&&s.registration==="registered"&&s.call==="idle"&&!s.busy){
    $("webphone-number").value=n;$("webphone-number").focus();
  }
}
$("webphone-prepare-park").addEventListener("click",()=>prepareFeature($("webphone-parking-slot").value));
$("webphone-prepare-pickup").addEventListener("click",()=>prepareFeature("*8"));
$("webphone-disconnect").addEventListener("click",()=>void phone.close());
for(const action of ["answer","decline","hangup","hold","mute"])
  {
    $("webphone-"+action).addEventListener("click",()=>void workspaceAction(action));
    $("phone-dock-"+action).addEventListener("click",()=>void workspaceAction(action));
  }
for(const digit of "123456789*0#"){
  const b=document.createElement("button");b.type="button";b.className="secondary";b.dataset.dtmf=digit;b.textContent=digit;
  b.addEventListener("click",()=>void phone.action("dtmf",digit));$("webphone-keypad").append(b);
}
function renderProfile(){
  $("webphone-extension").textContent="Extension "+profile.extension+" · WSS / DTLS-SRTP"
    +(profile.ice_transport_policy==="relay"?" · TURN relay required":profile.ice_servers?.length?" · TURN available":"");
}
function applyWorkspaceIntent(selection){
  if(!selection||workspace!=="webphone")return;
  // Preserve the existing directory shortcut for legacy People navigation.
  if(typeof selection==="string"){
    if(phone.state.call==="idle"&&!phone.state.busy){
      const number=directoryDialNumber(selection,profile);
      if(number){preparedBoardRevision=null;$("webphone-number").value=number;}
    }
    return;
  }
  const result=workspaceIntent(profile,phone.state,selection,phone.callEpoch);
  if(!result){
    $("webphone-intent-status").textContent="That switchboard selection is no longer available. Review the current phone state.";
    return;
  }
  if(result.field==="number"){
    preparedBoardRevision=profile.generated_revision;$("webphone-number").value=result.value;
    $("webphone-intent-status").textContent="Number prepared. Connect if required, then choose Call when ready.";
    $("webphone-number").focus();
  }else if(result.field==="transfer"){
    $("webphone-transfer-target").value=result.value;renderFeatures(phone.state);
    $("webphone-intent-status").textContent="Transfer destination selected. Review and confirm on the phone.";
    $("webphone-transfer-target").focus();
  }else{
    $("webphone-intent-status").textContent="Review the enabled call feature and confirm before sending tones.";
    $(result.field==="park"?"webphone-park":"webphone-blind-code").focus();
  }
}

function close(reason="Disconnected",showNotice=false){
  ++view;profile=undefined;profileLoader=undefined;leaseLoader=undefined;lease.stop();journal.detach();leaseNotice=showNotice;
  if(!showNotice)workspace="";
  $("webphone-extension").textContent="Assigned extension";$("webphone-intent-status").textContent="";preparedBoardRevision=null;
  inputs.reset();ringer.close();$("webphone-ringer").checked=true;$("webphone-two-lines").checked=false;$("webphone-password").value="";$("webphone-number").value="";
  void phone.close(typeof reason==="string"?reason:"Disconnected");audio.srcObject=null;render(phone.state);
}
window.PBXWebphone={
  boardState(){return boardPhoneState(profile,phone.state,phone.callEpoch);},
  workspacePage(page){
    workspace=page;
    // Never retain a typed SIP password in a hidden form.
    if(page!=="webphone")$("webphone-password").value="";
    renderDock(phone.state);
    if(phone.state.registration==="registered")void lease.check();
  },
  async open(load,directoryNumber="",checkLease,historyTransport){
    workspace="webphone";leaseNotice=false;$("webphone-intent-status").textContent="";
    if(!journal.transport)journal.attach(historyTransport);
    else void journal.refresh();
    if(profile&&phone.state.registration!=="disconnected"){
      render(phone.state);applyWorkspaceIntent(directoryNumber);
      if(phone.state.registration==="registered")void lease.check();
      return;
    }
    if(connecting||phone.state.registration==="disconnecting")return;
    const id=++view;profile=undefined;profileLoader=load;leaseLoader=checkLease;inputs.reset();render(phone.state);
    $("webphone-status").textContent="Checking browser-phone availability…";
    try{
      const p=await load();if(id!==view)return;
      profile=p;renderProfile();
      // Prefill only after the assigned user's HTTPS profile is approved.
      render(phone.state);applyWorkspaceIntent(directoryNumber);
    }catch(err){if(id===view)$("webphone-status").textContent=err.message;}
  },close
};
document.addEventListener("visibilitychange",()=>{if(!document.hidden&&phone.state.registration==="registered")void lease.check();});
window.addEventListener("pagehide",()=>close());
render(phone.state);
