import { Web } from "sip.js";
import { Phone } from "./phone-core.js";
const $=id=>document.getElementById(id);
const audio=$("webphone-audio");
let profile, view=0;
const phone=new Phone((p,password,delegate)=>new Web.SimpleUser(p.wss_url,{
  aor:p.aor,delegate,reconnectionAttempts:0,
  sendDTMFUsingSessionDescriptionHandler:true,
  media:{constraints:{audio:true,video:false},remote:{audio}},
  userAgentOptions:{authorizationUsername:p.extension,authorizationPassword:password,
    logBuiltinEnabled:false,logConfiguration:false,logLevel:"error",
    sessionDescriptionHandlerFactoryOptions:{peerConnectionConfiguration:{iceServers:[]},iceGatheringTimeout:5000}}
}),render);
function render(s){
  $("webphone-status").textContent=s.status;
  const registered=s.registration==="registered", idle=s.call==="idle", active=s.call==="active";
  $("webphone-connect").disabled=!profile||s.registration!=="disconnected";
  $("webphone-disconnect").disabled=["disconnected","disconnecting"].includes(s.registration);
  $("webphone-password").disabled=s.registration!=="disconnected";
  $("webphone-call").disabled=!registered||!idle||s.busy;
  $("webphone-number").disabled=!registered||!idle;
  $("webphone-answer").disabled=!registered||s.call!=="incoming"||s.busy;
  $("webphone-decline").disabled=$("webphone-answer").disabled;
  $("webphone-hangup").disabled=!registered||!["outgoing","active"].includes(s.call)||s.busy;
  $("webphone-hold").disabled=!registered||!active||s.busy;
  $("webphone-mute").disabled=$("webphone-hold").disabled;
  $("webphone-hold").textContent=s.held?"Resume":"Hold";
  $("webphone-mute").textContent=s.muted?"Unmute":"Mute";
  document.querySelectorAll("[data-dtmf]").forEach(b=>b.disabled=!registered||!active||s.held||s.busy);
  if(idle){audio.srcObject=null;}
}
$("webphone-signin").addEventListener("submit",async e=>{
  e.preventDefault();if(!profile)return;
  const password=$("webphone-password").value;$("webphone-password").value="";
  if(!window.isSecureContext||!navigator.mediaDevices){$("webphone-status").textContent="A trusted HTTPS browser with microphone access is required.";return;}
  await phone.connect(profile,password);
});
$("webphone-dial").addEventListener("submit",e=>{e.preventDefault();void phone.action("call",$("webphone-number").value);});
$("webphone-disconnect").addEventListener("click",()=>void phone.close());
for(const action of ["answer","decline","hangup","hold","mute"])
  $("webphone-"+action).addEventListener("click",()=>void phone.action(action));
for(const digit of "123456789*0#"){
  const b=document.createElement("button");b.type="button";b.className="secondary";b.dataset.dtmf=digit;b.textContent=digit;
  b.addEventListener("click",()=>void phone.action("dtmf",digit));$("webphone-keypad").append(b);
}
function close(){
  ++view;profile=undefined;$("webphone-password").value="";$("webphone-number").value="";
  void phone.close();audio.srcObject=null;render(phone.state);
}
window.PBXWebphone={
  async open(load){
    const id=++view;profile=undefined;render(phone.state);
    $("webphone-status").textContent="Checking browser-phone availability…";
    try{
      const p=await load();if(id!==view)return;
      profile=p;$("webphone-extension").textContent="Extension "+p.extension+" · WSS / DTLS-SRTP";
      render(phone.state);
    }catch(err){if(id===view)$("webphone-status").textContent=err.message;}
  },close
};
window.addEventListener("pagehide",close);
render(phone.state);
