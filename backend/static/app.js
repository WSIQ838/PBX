"use strict";
const $ = id => document.getElementById(id);
let token = "", identity = null, state = null, portal = null, busy = false, editingTrunk = "carrier", editingAccount = null;

const titles = {overview:"Overview", extensions:"Extensions", provisioning:"Phone setup", trunk:"SIP trunks", inbound:"Inbound routes", outbound:"Outbound routes", emergency:"Emergency readiness", deploy:"Deployment", ring_groups:"Ring groups", queues:"Call queues", queue_report:"Queue analytics", operations_board:"Queue operations", parking:"Call parking", auto_attendants:"Auto attendants", business_hours:"Business hours", mailboxes:"Voicemail", conferences:"Conferences", conference_live:"Conference moderation", calls:"Call history", call_archive:"Historical reporting", messaging:"Messaging", recordings:"Call recordings", audit:"Configuration audit", engine:"Engine status", live_calls:"Live internal calls", branch_fleet:"Branch gateways", accounts:"User accounts", shared_contacts:"Shared directory", portal:"My extension", switchboard:"Switchboard", chat:"Internal messages", personal_sms:"SMS / MMS", webphone:"Web phone", security:"My security", backup:"Encrypted backup"};
function notice(message, error=false) {
  $("notice").hidden = false; $("notice").textContent = message;
  $("notice").classList.toggle("error", error);
}
async function request(path, method="GET", data, signal) {
  const response = await fetch(path, {method, signal, headers:{Authorization:"Bearer "+token, ...(data ? {"Content-Type":"application/json"} : {})}, ...(data ? {body:JSON.stringify(data)} : {})});
  let body; try { body = await response.json(); } catch (_) { throw Error("Unexpected server response"); }
  if (!response.ok) {
    const detail = body.detail;
    throw Error(Array.isArray(detail) ? detail.map(x=>x.field+": "+x.message).join("\n") : (typeof detail==="string" ? detail : "Request failed"));
  }
  return body;
}
function showPage(page,directoryNumber="") {
  if(identity?.mfa_required && page!=="security")return;
  if(!identity||!Object.hasOwn(titles,page)||![...document.querySelectorAll("nav button")].some(b=>b.dataset.page===page&&!b.hidden))return;
  if(importCommitting&&page!=="extensions"){notice("Wait for the extension import to finish.",true);return;}
  if(page!=="auto_attendants")disposeGreetingMedia();
  if(page!=="portal"){portalLoadEpoch++;clearVoicePreview();clearContacts();clearCalendarBusy();clearCalendarPresence();}
  if(page!=="chat")closeChat();
  if(page!=="personal_sms")closePersonalSms();
  if(page!=="messaging")clearLineOwner();
  if(page!=="queue_report")clearQueueHistory();
  if(page!=="switchboard")clearSwitchboard();
  if(page!=="operations_board")clearOperations();
  if(page!=="emergency")clearEmergencyReview();
  if(page!=="shared_contacts")clearSharedContacts();
  if(page!=="branch_fleet")clearFleet();
  if(identity.role!=="user"||identity.mfa_required)window.PBXWebphone?.close();
  if(page!=="overview")stopDashboard();
  if(page!=="recordings")clearRecordingPlayback();
  if(page!=="messaging")clearInbox();
  if(page!=="extensions"){clearImportSecrets();clearImportPreview();}
  if(page!=="provisioning"){clearSipSecret();clearEnrollment();clearBatchEnrollment();clearDeviceImport();clearBulkRotation();}
  document.querySelectorAll(".page").forEach(el=>el.hidden=el.id!==page);
  if(identity.role==="user"&&!identity.mfa_required)window.PBXWebphone?.workspacePage(page);
  document.querySelectorAll("nav button").forEach(el=>{
    const active=el.dataset.page===page;el.classList.toggle("active",active);
    if(active)el.setAttribute("aria-current","page");else el.removeAttribute("aria-current");
  });
  $("heading").textContent=titles[page]; $("notice").hidden=true; if(page==="overview")startDashboard(); if(page==="deploy")loadDeployment(); if(page==="calls")loadCalls(); if(page==="call_archive")loadCallArchive(); if(page==="queue_report")loadQueueReport(); if(page==="operations_board")openOperations(); if(page==="switchboard")openSwitchboard(); if(page==="conference_live")loadConferenceRooms(); if(page==="messaging")loadMessaging(); if(page==="recordings")loadRecordings(); if(page==="audit")loadAudit(); if(page==="engine")loadEngine(); if(page==="live_calls")loadLiveCalls(); if(page==="accounts")loadAccounts(); if(page==="shared_contacts")loadSharedContacts(); if(page==="branch_fleet")openFleet(); if(page==="portal")loadPortal(); if(page==="chat")openChat(); if(page==="personal_sms")openPersonalSms(); if(page==="provisioning")loadPhoneSetup(); if(page==="security")renderSecurity(); if(page==="backup")loadBackupSchedule(); if(page==="webphone"){
    const session=token,phoneIdentity=identity;
    const load=(path,signal,method="GET",body)=>{
      if(session!==token||identity!==phoneIdentity||identity.role!=="user"||identity.mfa_required)throw Error("Phone session changed");
      return request(path,method,body,signal);
    };
    if(window.PBXWebphone)window.PBXWebphone.open(()=>load("/api/portal/webphone"),directoryNumber,signal=>load("/api/portal/webphone/lease",signal),
      (method,body,signal)=>load("/api/portal/webphone/history",signal,method,body));
    else $("webphone-status").textContent="Browser phone bundle is unavailable. Rebuild the admin image.";
  }
}
function data(form) { return Object.fromEntries(new FormData($(form))); }
function set(form, values) {
  Object.entries(values).forEach(([key,value])=>{
    const field=$(form).elements.namedItem(key); if(field) field.value=value;
  });
}
function button(label, action, cls="secondary") {
  const b=document.createElement("button"); b.type="button"; b.className=cls; b.textContent=label;
  b.addEventListener("click",action); return b;
}
function table(id, headers, rows) {
  const root=$(id); root.replaceChildren();
  if(!rows.length){const p=document.createElement("p");p.className="empty";p.textContent="No entries yet.";root.append(p);return;}
  const wrapper=document.createElement("div");wrapper.className="table-scroll";
  const tbl=document.createElement("table"), head=tbl.createTHead().insertRow();
  headers.forEach(s=>{const th=document.createElement("th");th.textContent=s;head.append(th);});
  const body=tbl.createTBody();
  rows.forEach(row=>{const tr=body.insertRow();row.forEach(v=>{const td=tr.insertCell();if(Array.isArray(v))v.forEach(x=>td.append(x));else td.textContent=v;});});
  wrapper.append(tbl);root.append(wrapper);
}
function resetExtension() {
  $("extension-form").reset(); $("extension-form").elements.number.readOnly=false;
  $("extension-form").elements.password.type="password";$("show-password").textContent="Show password";
  $("ext-title").textContent="Add extension";$("ext-help").textContent="Save the password to your own password manager before saving. It will not be shown again.";
}
function editExtension(e) {
  set("extension-form",{number:e.number,name:e.name,password:"",device_transport:e.device_transport??"deployment",ring_timeout:e.ring_timeout,pickup_group:e.pickup_group,forward_mode:e.forward_mode,forward_to:e.forward_to,blf_targets:e.blf_targets.join(",")});$("extension-form").elements.number.readOnly=true;
  $("extension-form").elements.internal_transfer.checked=e.internal_transfer;
  $("extension-form").elements.native_refer.checked=e.native_refer;
  $("extension-form").elements.share_presence.checked=e.share_presence;
  $("extension-form").elements.share_blf.checked=e.share_blf;
  $("extension-form").elements.do_not_disturb.checked=e.do_not_disturb;
  $("ext-title").textContent="Edit extension "+e.number;$("ext-help").textContent="Leave password blank to keep the current SIP password.";
}
function syncTrunkMode(){
  const mode=$("trunk-form").elements.mode.value,reg=mode==="registration",credential=mode!=="ip";
  document.querySelectorAll(".reg-field").forEach(x=>{x.hidden=!reg;x.querySelector("input").disabled=!reg;});
  document.querySelectorAll(".credential-field").forEach(x=>{x.hidden=!credential;x.querySelector("input").disabled=!credential;});
  for(const provider of ["voxtelesys","twilio","telnyx"])$(provider+"-setup").hidden=$("trunk-form").elements.provider.value!==provider;
}
function render() {
  const c=state.config;
  set("outbound-admission-form",c.outbound_admission);
  $("outbound-admission-form").elements.international_enabled.checked=c.outbound_admission.international_enabled;
  $("ext-count").textContent=c.extensions.length;$("trunk-count").textContent=trunkEntries(c).length;$("in-count").textContent=c.inbound.length;$("out-count").textContent=c.outbound.length;
  const msg=state.generated_revision===state.revision?"Current revision "+state.revision+" generated. Engine application not verified.":"Revision "+state.revision+" has not been generated.";
  $("config-status").textContent=msg;$("deploy-status").textContent=msg;
  if(!$("deploy").hidden)loadDeployment();
  $("rollback-status").textContent=state.previous_revision===null?"No recovery point yet.":"Previous saved revision: "+state.previous_revision;
  $("rollback").disabled=state.previous_revision===null || busy;
  $("network-status").textContent="Advertised SIP host: "+(state.network.external_host||"not configured")+" · port "+state.network.sip_port+" · "+state.network.sip_security+
    (state.network.allow_desk_tls?" · Private desk TLS: 5063":"")+(state.network.allow_secure_carriers&&state.network.sip_security==="wss-dtls"?" · Separate carrier TLS: 5061":"")+". Lab only until network validation.";
  $("extension-device-transport").options[1].disabled=!state.network.allow_desk_tls;
  table("ext-table",["Extension","Name","Connection","DND","Forward","Internal transfer","Pickup group","Actions"],c.extensions.map(e=>[e.number,e.name,e.device_transport==="desk-tls"?"TLS desk":state.network.sip_security==="wss-dtls"?"WebRTC":state.network.sip_security==="tls-srtp"?"TLS":"SIP UDP",e.do_not_disturb?"On":"Off",e.forward_to||"Off",e.native_refer?"Native SIP REFER":e.internal_transfer?"Feature codes":"Disabled",e.pickup_group||"Off",[button("Edit",()=>editExtension(e)),button("Remove",()=>{if(confirm("Remove extension "+e.number+"?")) save(d=>d.extensions=d.extensions.filter(x=>x.number!==e.number));},"danger")]]));
  table("in-table",["Trunk","DID","Destination","Actions"],c.inbound.map(r=>[r.trunk,r.did,r.extension,[button("Remove",()=>save(d=>d.inbound=d.inbound.filter(x=>x.did!==r.did||x.trunk!==r.trunk)),"danger")]]));
  table("out-table",["Extension","Dialed number","Provider destination","Trunk","Failover","Permission","Max duration","Actions"],c.outbound.map(r=>[r.extension,r.dial+(r.accept_nanp_forms?" · all exact NANP forms":r.number_format==="international-e164"?" · international":""),r.destination,r.trunk,r.failover||"None",r.number_format==="international-e164"&&!c.outbound_admission.international_enabled?"Globally disabled":r.mode==="scheduled"?r.weekdays+" "+r.start+"–"+r.end+" "+r.timezone:r.mode, r.max_connected_seconds+" s",[button("Edit",()=>editOutbound(r)),button("Remove",()=>save(d=>d.outbound=d.outbound.filter(x=>x.extension!==r.extension||x.dial!==r.dial)),"danger")]]));
  for(const id of ["in-form","out-form"]){
    const s=$(id).elements.extension;s.replaceChildren();
    if(!c.extensions.length){const opt=document.createElement("option");opt.value="";opt.textContent="Create an extension first";s.append(opt);}
    const destinations = id==="in-form" ? allDestinations(c) : c.extensions;
    if(destinations.length && !c.extensions.length) s.replaceChildren();
    destinations.forEach(e=>{const opt=document.createElement("option");opt.value=e.number;opt.textContent=e.number+" — "+e.name;s.append(opt);});
  }
  renderTrunks(c);resetOutbound();
  const fwd=$("extension-form").elements.forward_to;fwd.replaceChildren();
  const none=document.createElement("option");none.value="";none.textContent="No forwarding";fwd.append(none);
  for(const e of c.extensions){const opt=document.createElement("option");opt.value=e.number;opt.textContent=e.number+" — "+e.name;fwd.append(opt);}
  resetExtension();renderFeatures(c);renderParking(c);renderSetupChoices(c);renderRecordingPolicy(c);renderLiveCallPolicy(c);
}
function setBusy(value){
  busy=value; document.querySelectorAll("form button[type=submit], #refresh, #generate").forEach(b=>{if(!b.closest("#webphone"))b.disabled=value;});
  $("rollback").disabled=value || state?.previous_revision===null;
}
async function save(change){
  if(busy)return;setBusy(true);
  try{const config=structuredClone(state.config);change(config);state=await request("/api/state","PUT",{revision:state.revision,config});render();if(!$("live_calls").hidden)await loadLiveCalls();notice("Saved. Generate a snapshot in Deployment, then restart Asterisk to apply.");}
  catch(err){notice(err.message,true);}finally{setBusy(false);}
}
function openConsole(){
  const allowed=identity.mfa_required?["security"]:identity.role==="admin"?Object.keys(titles).filter(p=>p!=="portal"&&p!=="switchboard"&&p!=="webphone"&&p!=="chat"&&p!=="personal_sms"&&(p!=="security"||!identity.recovery)&&(p!=="backup"||identity.recovery)):
    identity.role==="operator"?["engine","live_calls","calls","call_archive","queue_report","operations_board","conference_live","branch_fleet","security"]:["portal","switchboard","shared_contacts","webphone","chat","personal_sms","security"];
  document.querySelectorAll("nav button").forEach(b=>b.hidden=!allowed.includes(b.dataset.page));
  $("identity-label").textContent=identity.username+" · "+identity.role;
  $("shell").dataset.workspace=identity.role;
  $("workspace-name").textContent=identity.role==="user"?"PBX Connect":"PBX Console";
  $("workspace-label").textContent=identity.role==="user"?"Communications":identity.role==="operator"?"Operations":"Administration";
  $("login").hidden=true;$("shell").hidden=false;
  if(identity.mfa_required){showPage("security");}
  else if(identity.role==="admin"){render();showPage("overview");}
  else showPage(identity.role==="operator"?"engine":"portal");
}
async function signIn(raw){
  token=raw;
  identity=await request("/api/session");
  if(identity.role==="admin"&&!identity.mfa_required)state=await request("/api/state");
  $("token").value="";$("account-login").reset();openConsole();
}
$("login-form").addEventListener("submit",async event=>{
  event.preventDefault();
  try{await signIn($("token").value);}
  catch(err){token="";identity=null;$("login-error").textContent=err.message;}
});
$("account-login").addEventListener("submit",async event=>{
  event.preventDefault();if(busy)return;setBusy(true);
  try{token="";const result=await request("/api/session/login","POST",data("account-login"));await signIn(result.token);}
  catch(err){token="";identity=null;$("login-error").textContent=err.message;}
  finally{setBusy(false);}
});
// Internal chat stores only the current visible conversation in page memory.
// The server owns assignment identity, messages, read state, and retention.
let chatEpoch=0,chatTimer=null,chatReading=false,chatMutating=false,chatUnread=[],chatThreadKey="",chatOptionsKey="";
function chatCurrent(epoch,session){return epoch===chatEpoch&&session===token&&!$("chat").hidden;}
function clearChatThread(){
  chatUnread=[];chatThreadKey="";$("chat-messages").replaceChildren();$("chat-thread-status").textContent="";
  $("chat-read").hidden=true;$("chat-form").hidden=true;$("chat-body").value="";
}
function closeChat(){
  chatEpoch++;if(chatTimer!==null){clearInterval(chatTimer);chatTimer=null;}
  chatReading=false;chatMutating=false;chatOptionsKey="";
  ["chat-send","chat-join","chat-leave","chat-read","chat-peer"].forEach(id=>$(id).disabled=false);
  $("chat-peer").replaceChildren(new Option("Choose an extension",""));
  $("chat-consent").hidden=true;$("chat-active").hidden=true;
  $("chat-status").textContent="Checking availability…";clearChatThread();
}
function openChat(){
  closeChat();void refreshChat();
  chatTimer=setInterval(()=>{if(!document.hidden&&document.activeElement!==$("chat-peer"))void refreshChat();},5000);
}
function renderChatThread(result){
  const rows=result.messages, key=JSON.stringify(rows);
  chatUnread=rows.filter(x=>x.direction==="incoming"&&!x.read).map(x=>x.id);
  $("chat-thread-status").textContent=(result.truncated?"Showing the latest 100 retained messages. ":"")+
    (rows.length?"":"No messages yet.");
  $("chat-read").hidden=!chatUnread.length;$("chat-form").hidden=false;
  if(key===chatThreadKey)return;
  const root=$("chat-messages"),nearEnd=root.scrollHeight-root.scrollTop-root.clientHeight<60;
  root.replaceChildren();chatThreadKey=key;
  for(const row of rows){
    const item=document.createElement("article");item.className="chat-message "+row.direction;
    const heading=document.createElement("small");
    heading.textContent=(row.direction==="outgoing"?"You":result.peer.name)+" · "+
      new Date(row.at*1000).toLocaleString()+(row.direction==="outgoing"?(row.read?" · Read":" · Stored"):"");
    const message=document.createElement("p");message.textContent=row.body;item.append(heading,message);root.append(item);
  }
  if(nearEnd)root.scrollTop=root.scrollHeight;
}
async function refreshChat(){
  if($("chat").hidden||chatReading||chatMutating||identity?.role!=="user")return;
  const epoch=chatEpoch,session=token;chatReading=true;
  try{
    const status=await request("/api/portal/chat");
    if(!chatCurrent(epoch,session))return;
    $("chat-status").textContent=!status.enabled?"Internal messaging is disabled or requires HTTPS.":status.joined?
      "Choose an opted-in extension. Messages refresh while this page is open.":"Join to start a conversation.";
    $("chat-consent").hidden=!status.enabled||status.joined;$("chat-active").hidden=!status.joined;
    if(!status.joined){chatOptionsKey="";$("chat-peer").replaceChildren(new Option("Choose an extension",""));clearChatThread();return;}
    const options=$("chat-peer"),previous=options.value,key=JSON.stringify(status.peers);
    if(key!==chatOptionsKey){
      options.replaceChildren(new Option("Choose an extension",""));
      for(const peer of status.peers){
        options.append(new Option(peer.extension+" — "+peer.name+(peer.unread?" ("+peer.unread+" unread)":""),peer.id));
      }
      options.value=status.peers.some(p=>p.id===previous)?previous:"";chatOptionsKey=key;
    }
    const peer=options.value;
    if(!peer){clearChatThread();return;}
    const result=await request("/api/portal/chat/thread?peer="+encodeURIComponent(peer));
    if(chatCurrent(epoch,session)&&options.value===peer&&!chatMutating)renderChatThread(result);
  }catch(err){
    if(chatCurrent(epoch,session)){
      // Fail closed instead of leaving stale private messages visible after revocation.
      clearChatThread();$("chat-active").hidden=true;$("chat-consent").hidden=true;
      $("chat-status").textContent=err.message;
    }
  }finally{
    if(chatCurrent(epoch,session)){chatReading=false;}
  }
}
async function mutateChat(path,method,body,{clearDraft=false}={}){
  if(chatMutating||$("chat").hidden)return;
  chatEpoch++;chatReading=false;
  const epoch=chatEpoch,session=token;chatMutating=true;
  const buttons=["chat-send","chat-join","chat-leave","chat-read","chat-peer"];buttons.forEach(id=>$(id).disabled=true);
  try{
    await request(path,method,body);
    if(chatCurrent(epoch,session)&&clearDraft)$("chat-body").value="";
  }catch(err){if(chatCurrent(epoch,session))notice(err.message+" Refresh the conversation before retrying.",true);}
  finally{
    if(chatCurrent(epoch,session)){chatMutating=false;buttons.forEach(id=>$(id).disabled=false);await refreshChat();}
  }
}
$("chat-refresh").addEventListener("click",()=>void refreshChat());
$("chat-peer").addEventListener("change",()=>{
  // Invalidate any request for the previous conversation.
  chatEpoch++;chatReading=false;chatMutating=false;clearChatThread();void refreshChat();
});
$("chat-join").addEventListener("click",()=>void mutateChat("/api/portal/chat","PUT",{joined:true}));
$("chat-leave").addEventListener("click",()=>{
  if(confirm("Leave and remove all conversations with you from both participants' retained views?"))
    void mutateChat("/api/portal/chat","PUT",{joined:false},{clearDraft:true});
});
$("chat-read").addEventListener("click",()=>{
  if(chatUnread.length)void mutateChat("/api/portal/chat/read","POST",{peer:$("chat-peer").value,messages:[...chatUnread]});
});
$("chat-form").addEventListener("submit",event=>{
  event.preventDefault();const peer=$("chat-peer").value,body=$("chat-body").value;
  if(!peer||!body.trim()||!window.crypto?.randomUUID)return;
  void mutateChat("/api/portal/chat/send","POST",{peer,body,request_id:crypto.randomUUID().replaceAll("-","")},{clearDraft:true});
});
let oidcEnabled=false;
async function inspectOIDC(){
  const query=new URLSearchParams(location.search);
  const result=query.get("oidc");
  if(result){history.replaceState(null,"",location.pathname);}
  try{
    oidcEnabled=(await request("/api/oidc/status")).enabled;
    $("oidc-sign-in").hidden=!oidcEnabled;
    if(oidcEnabled&&result==="pending"){$("oidc-completion").hidden=false;$("oidc-completion").elements.code.focus();}
    if(result==="failed")$("login-error").textContent="Organization sign-in failed. Start again or use local sign-in.";
  }catch(_){$("oidc-sign-in").hidden=true;}
}
$("oidc-sign-in").addEventListener("click",async()=>{
  if(busy||!oidcEnabled)return;
  setBusy(true);
  try{
    const result=await request("/api/oidc/start","POST",{});
    const target=new URL(result.authorization_url);
    if(target.protocol!=="https:")throw Error("Organization sign-in unavailable.");
    location.assign(target.href);
  }catch(e){$("login-error").textContent=e.message;setBusy(false);}
});
$("oidc-completion").addEventListener("submit",async e=>{
  e.preventDefault();if(busy)return;setBusy(true);
  try{const result=await request("/api/oidc/complete","POST",data("oidc-completion"));$("oidc-completion").reset();$("oidc-completion").hidden=true;await signIn(result.token);}
  catch(err){token="";identity=null;$("oidc-completion").reset();$("oidc-completion").hidden=true;$("login-error").textContent=err.message;}
  finally{setBusy(false);}
});
void inspectOIDC();
$("logout").addEventListener("click",async()=>{stopDashboard();window.PBXWebphone?.close();clearBulkRotation();clearBatchEnrollment();clearInbox();clearContacts();clearSharedContacts();clearFleet();closeChat();clearDeviceImport();clearQueueHistory();clearEmergencyReview();clearSwitchboard();clearOperations();clearCalendarPresence();closePersonalSms();clearLineOwner();try{await request("/api/session/logout","POST",{});}finally{token="";location.reload();}});
document.querySelectorAll("[data-page]").forEach(b=>b.addEventListener("click",()=>showPage(b.dataset.page)));
document.querySelectorAll("[data-go]").forEach(b=>b.addEventListener("click",()=>showPage(b.dataset.go)));
$("refresh").addEventListener("click",async()=>{if(busy)return;const page=document.querySelector("nav .active")?.dataset.page;
  if(page==="overview"){await loadDashboard();}
  if(page==="engine"){await loadEngine();return;}
  if(page==="live_calls"){await loadLiveCalls();return;}
  if(page==="provisioning"){clearSipSecret();clearBulkRotation();await loadPhoneSetup();return;}
  if(page==="calls"){await loadCalls();return;}
  if(page==="call_archive"){await loadCallArchive();return;}
  if(page==="queue_report"){await loadQueueReport();return;}
  if(page==="switchboard"){await openSwitchboard();return;}
  if(page==="operations_board"){await openOperations();return;}
  if(page==="conference_live"){await loadConferenceRooms();return;}
  if(page==="messaging"){await loadMessaging();return;}
  if(page==="recordings"){await loadRecordings();return;}
  if(page==="portal"){await loadPortal();return;}
  if(page==="shared_contacts"){await loadSharedContacts();return;}
  if(page==="webphone")return;
  if(page==="backup"){await loadBackupSchedule();return;}
  if(page==="accounts"){await loadAccounts();return;}
  if(page==="security"||identity.role!=="admin")return;
  setBusy(true);try{state=await request("/api/state");render();notice("Refreshed.");}catch(err){notice(err.message,true);}finally{setBusy(false);}
});
$("extension-form").addEventListener("submit",event=>{event.preventDefault();const fields=data("extension-form");fields.device_transport=$("extension-device-transport").value;fields.internal_transfer=$("extension-form").elements.internal_transfer.checked;fields.native_refer=$("extension-form").elements.native_refer.checked;fields.share_presence=$("extension-form").elements.share_presence.checked;fields.share_blf=$("extension-form").elements.share_blf.checked;fields.blf_targets=fields.blf_targets.trim()?fields.blf_targets.split(",").map(n=>n.trim()):[];fields.do_not_disturb=$("extension-form").elements.do_not_disturb.checked;fields.ring_timeout=Number(fields.ring_timeout);fields.pickup_group=Number(fields.pickup_group);if(fields.forward_mode==="off")fields.forward_to="";save(d=>{const i=d.extensions.findIndex(x=>x.number===fields.number);if(i<0)d.extensions.push(fields);else d.extensions[i]=fields;});});
$("ext-reset").addEventListener("click",resetExtension);
$("make-password").addEventListener("click",()=>{
  const bytes=crypto.getRandomValues(new Uint8Array(24));
  $("extension-form").elements.password.value=Array.from(bytes,b=>b.toString(16).padStart(2,"0")).join("");
  $("extension-form").elements.password.type="text";$("show-password").textContent="Hide password";
});
$("show-password").addEventListener("click",()=>{const f=$("extension-form").elements.password;f.type=f.type==="password"?"text":"password";$("show-password").textContent=f.type==="password"?"Show password":"Hide password";});
$("trunk-form").elements.mode.addEventListener("change",syncTrunkMode);
$("trunk-form").elements.provider.addEventListener("change",syncTrunkMode);
$("trunk-form").addEventListener("submit",event=>{
  event.preventDefault();const t=data("trunk-form");
  t.port=Number(t.port);t.max_concurrent=Number(t.max_concurrent);t.source_ips=t.source_ips.split(",").map(s=>s.trim()).filter(Boolean);
  if(t.mode==="ip"){t.username="";t.password="";}if(t.mode!=="registration")t.contact_user="";
  if(t.identifier!==editingTrunk && trunkEntries(state.config).some(x=>x.identifier===t.identifier)){notice("Trunk ID is already configured.",true);return;}
  editingTrunk=t.identifier;
  save(d=>{
    if(t.identifier==="carrier"){const {identifier,...primary}=t;d.trunk=primary;}
    else{d.additional_trunks=d.additional_trunks.filter(x=>x.identifier!==t.identifier);d.additional_trunks.push(t);}
  });
});
$("remove-trunk").addEventListener("click",()=>{if(editingTrunk && confirm("Remove this trunk? Remove dependent inbound and outbound routes first."))save(d=>{
  if(editingTrunk==="carrier")d.trunk=null;else d.additional_trunks=d.additional_trunks.filter(x=>x.identifier!==editingTrunk);
});});
$("new-trunk").addEventListener("click",()=>{editingTrunk="";editTrunk(state.config);});
$("in-form").addEventListener("submit",event=>{event.preventDefault();const r=data("in-form");save(d=>{d.inbound=d.inbound.filter(x=>x.did!==r.did||x.trunk!==r.trunk);d.inbound.push(r);});});
function syncOutboundFormat(){
  const form=$("out-form"),international=form.elements.number_format.value==="international-e164";
  $("international-route-help").hidden=!international;
  form.elements.accept_nanp_forms.disabled=international;
  if(international){
    form.elements.accept_nanp_forms.checked=false;
    if(form.elements.mode.value==="always")form.elements.mode.value="scheduled";
    if(Number(form.elements.max_connected_seconds.value)>300)form.elements.max_connected_seconds.value="300";
  }
  form.elements.mode.options[0].disabled=international;
  form.elements.max_connected_seconds.max=international?300:3600;
  form.elements.dial.placeholder=international?"+country number":"10 or 11 digits";
  form.elements.destination.placeholder=international?"Same exact +number":"+1...";
}
function resetOutbound(){
  const form=$("out-form");form.reset();form.elements.extension.disabled=false;form.elements.dial.readOnly=false;
  syncOutboundFormat();
  $("out-title").textContent="Allow a test call";
}
function editOutbound(route){
  resetOutbound();set("out-form",route);const form=$("out-form");form.elements.extension.disabled=true;form.elements.dial.readOnly=true;form.elements.accept_nanp_forms.checked=route.accept_nanp_forms;syncOutboundFormat();
  $("out-title").textContent="Edit permission for "+route.extension+" → "+route.dial;
}
$("out-reset").addEventListener("click",resetOutbound);
$("out-form").elements.number_format.addEventListener("change",syncOutboundFormat);
$("outbound-admission-form").addEventListener("submit",event=>{
  event.preventDefault();
  const values=Object.fromEntries(Object.entries(data("outbound-admission-form")).filter(([key])=>key!=="international_enabled").map(([key,value])=>[key,Number(value)]));
  values.international_enabled=$("outbound-admission-form").elements.international_enabled.checked;
  save(d=>d.outbound_admission=values);
});
$("out-form").addEventListener("submit",event=>{
  event.preventDefault();const form=$("out-form"),r=data("out-form");r.extension=form.elements.extension.value;r.max_connected_seconds=Number(r.max_connected_seconds);r.accept_nanp_forms=form.elements.accept_nanp_forms.checked;
  if(!form.elements.extension.disabled && state.config.outbound.some(x=>x.extension===r.extension&&x.dial===r.dial)){
    notice("This permission already exists. Use Edit to change it.",true);return;
  }
  save(d=>{d.outbound=d.outbound.filter(x=>x.extension!==r.extension||x.dial!==r.dial);d.outbound.push(r);});
});
$("generate").addEventListener("click",async()=>{if(busy)return;setBusy(true);try{state=await request("/api/generate","POST",{revision:state.revision});render();notice("Snapshot generated. Restart Asterisk manually when safe.");}catch(err){notice(err.message,true);}finally{setBusy(false);}});

let importPreview=null,importCredentials=[],importSecretTimer=null,importReveal=false,importCommitting=false;
function clearImportPreview(){
  importPreview=null;$("commit-extension-import").disabled=true;$("extension-import-preview").replaceChildren();
}
function clearImportSecrets(){
  if(importSecretTimer)clearTimeout(importSecretTimer);importSecretTimer=null;
  importCredentials=[];importReveal=false;$("extension-credential-table").replaceChildren();
  $("extension-import-secrets").hidden=true;
}
function renderImportedCredentials(){
  table("extension-credential-table",["Extension","Name","New SIP password"],importCredentials.map(x=>[x.number,x.name,importReveal?x.password:"••••••••••••"]));
  $("reveal-imported-credentials").textContent=importReveal?"Hide passwords":"Reveal passwords";
}
$("extension-import-text").addEventListener("input",clearImportPreview);
$("extension-import-file").addEventListener("change",async ()=>{
  clearImportPreview();
  const file=$("extension-import-file").files[0];
  if(!file)return;
  if(file.size>64000){notice("CSV file too large.",true);return;}
  try{
    const contents=await file.text();
    if(contents.length>16000)throw Error("CSV must be at most 16,000 characters.");
    $("extension-import-text").value=contents;
  }catch(err){notice(err.message,true);}
  finally{$("extension-import-file").value="";}
});
$("preview-extension-import").addEventListener("click",async ()=>{
  if(busy)return;
  clearImportPreview();const contents=$("extension-import-text").value,revision=state.revision;
  if(!contents.trim()){notice("Enter or choose the extension CSV.",true);return;}
  setBusy(true);$("preview-extension-import").disabled=true;
  try{
    const result=await request("/api/extensions/import/preview","POST",{revision,csv:contents});
    if($("extensions").hidden||$("extension-import-text").value!==contents)return;
    importPreview={revision,contents,count:result.extensions.length};
    table("extension-import-preview",["New extension","Name"],result.extensions.map(x=>[x.number,x.name]));
    $("commit-extension-import").disabled=false;
    notice(result.extensions.length+" new extension(s) validated. No changes saved yet.");
  }catch(err){notice(err.message,true);}
  finally{setBusy(false);$("preview-extension-import").disabled=false;}
});
$("commit-extension-import").addEventListener("click",async ()=>{
  if(busy||!importPreview)return;
  if(importCredentials.length){notice("Save or clear the existing one-time credentials before importing again.",true);return;}
  const preview=importPreview;
  if(!confirm("Create "+preview.count+" new extensions in the saved draft? Each will receive a new random SIP password."))return;
  setBusy(true);importCommitting=true;$("commit-extension-import").disabled=true;
  try{
    const result=await request("/api/extensions/import","POST",{revision:preview.revision,csv:preview.contents});
    clearImportPreview();$("extension-import-text").value="";
    if(!$("extensions").hidden&&identity.role==="admin"){
      importCredentials=result.credentials;importReveal=false;renderImportedCredentials();$("extension-import-secrets").hidden=false;
      importSecretTimer=setTimeout(clearImportSecrets,90000);
    }
    try{state=await request("/api/state");render();notice(result.credentials.length+" extensions saved. Generate and apply later.");}
    catch(err){notice("Import saved. Refresh configuration before further edits. Secure the credentials now.",true);}
  }catch(err){clearImportPreview();notice(err.message,true);}
  finally{importCommitting=false;setBusy(false);}
});
$("reveal-imported-credentials").addEventListener("click",()=>{importReveal=!importReveal;renderImportedCredentials();});
$("clear-imported-credentials").addEventListener("click",clearImportSecrets);
$("download-imported-credentials").addEventListener("click",()=>{
  if(!importCredentials.length)return;
  if(!confirm("Download plaintext SIP credentials to protected local storage? Delete unneeded copies after provisioning."))return;
  function cell(value){let v=String(value);if(/^[=+\-@]/.test(v))v="'"+v;return '"'+v.replaceAll('"','""')+'"';}
  const csv=["extension,name,sip_password",...importCredentials.map(x=>[x.number,x.name,x.password].map(cell).join(","))].join("\r\n")+"\r\n";
  const url=URL.createObjectURL(new Blob([csv],{type:"text/csv"}));
  const anchor=document.createElement("a");anchor.href=url;anchor.download="pbx-new-extension-credentials.csv";document.body.append(anchor);anchor.click();anchor.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
});

let setupRevision=null, setupTimer=null, enrollmentTimer=null;
function clearEnrollment(){
  clearTimeout(enrollmentTimer);enrollmentTimer=null;
  $("enrollment-url").value="";$("enrollment-url").type="password";
  $("enrollment-url-label").hidden=true;$("show-enrollment").hidden=true;$("show-enrollment").textContent="Show URL";
}
$("show-enrollment").addEventListener("click",()=>{
  const input=$("enrollment-url");input.type=input.type==="password"?"text":"password";$("show-enrollment").textContent=input.type==="password"?"Show URL":"Hide URL";
});
$("enrollment-form").addEventListener("submit",async e=>{
  e.preventDefault();if(busy||setupRevision===null)return;
  if(!confirm("Issue a one-time link containing the SIP credential for the selected extension? The previous link will be revoked."))return;
  clearEnrollment();setBusy(true);
  try{
    const fields=data("enrollment-form");
    const result=await request("/api/enrollments","POST",{...fields,extension:$("setup-extension").value,revision:setupRevision});
    if($("provisioning").hidden)return;
    $("enrollment-url").value=location.origin+result.path;
    $("enrollment-url-label").hidden=false;$("show-enrollment").hidden=false;
    $("enrollment-status").textContent=fields.format==="poly-vvx-ucs64"?"Expires in ten minutes. Download the exact CFG once over trusted HTTPS and use the dedicated Poly phone’s manual configuration import. Keep and delete the credential file securely.":fields.format==="cisco-mpp"?"Expires in ten minutes. Cisco MPP manual resync uses the complete HTTPS file URL. Remove the temporary Profile Rule after the claim.":"Expires in ten minutes. For phones that append the MAC filename, remove the last filename from the URL before entering it. Clear the phone's provisioning URL after enrollment.";
    enrollmentTimer=setTimeout(clearEnrollment,600000);void loadDevices();
  }catch(err){notice(err.message,true);}finally{setBusy(false);}
});
$("revoke-enrollment").addEventListener("click",async()=>{
  if(busy||!$("setup-extension").value)return;
  try{await request("/api/enrollments/revoke","POST",{extension:$("setup-extension").value});clearEnrollment();$("enrollment-status").textContent="Pending link revoked.";void loadDevices();}
  catch(e){notice(e.message,true);}
});

let enrollmentBatchPlan=null,enrollmentBatchSequence=0,enrollmentBatchTimer=null,enrollmentBatchBusy=false;
function hideBatchLinks(){
  clearTimeout(enrollmentBatchTimer);enrollmentBatchTimer=null;
  $("enrollment-batch-links").replaceChildren();$("enrollment-batch-secrets").hidden=true;
}
function invalidateEnrollmentBatch(){
  enrollmentBatchSequence++;enrollmentBatchPlan=null;
  $("enrollment-batch-issue").disabled=true;$("enrollment-batch-preview").replaceChildren();
}
function clearBatchEnrollment(){
  invalidateEnrollmentBatch();hideBatchLinks();
  $("enrollment-batch-numbers").value="";$("enrollment-batch-status").textContent="";
}
$("enrollment-batch-clear").addEventListener("click",clearBatchEnrollment);
$("enrollment-batch-numbers").addEventListener("input",()=>{
  invalidateEnrollmentBatch();hideBatchLinks();$("enrollment-batch-status").textContent="Selection changed; review again.";
});
$("enrollment-batch-form").addEventListener("submit",async event=>{
  event.preventDefault();
  if(enrollmentBatchBusy||setupRevision===null||location.protocol!=="https:")return;
  invalidateEnrollmentBatch();hideBatchLinks();
  const seq=enrollmentBatchSequence,session=token;
  const extensions=$("enrollment-batch-numbers").value.split(",").map(x=>x.trim());
  $("enrollment-batch-status").textContent="Reviewing selected devices…";
  try{
    const result=await request("/api/enrollments/batch/preview","POST",{revision:setupRevision,extensions});
    if(seq!==enrollmentBatchSequence||session!==token||$("provisioning").hidden)return;
    enrollmentBatchPlan={revision:result.revision,extensions,digest:result.digest};
    table("enrollment-batch-preview",["Extension","Device","Template","Pending link","Prior claim"],result.rows.map(r=>[r.extension,r.asset_tag+" · "+r.model,r.template,r.replaces_pending?"Will replace":"None",r.prior_claim?"Previously claimed":"None"]));
    $("enrollment-batch-status").textContent=result.count+" inventoried devices reviewed. Links expire in ten minutes.";
    $("enrollment-batch-issue").disabled=false;
  }catch(err){if(seq===enrollmentBatchSequence&&session===token&&!$("provisioning").hidden)$("enrollment-batch-status").textContent=err.message;}
});
$("enrollment-batch-issue").addEventListener("click",async()=>{
  if(!enrollmentBatchPlan||enrollmentBatchBusy)return;
  if(!confirm("Issue all reviewed one-time credential links and replace any pending links for these devices?"))return;
  const plan=enrollmentBatchPlan,seq=enrollmentBatchSequence,session=token;
  enrollmentBatchBusy=true;$("enrollment-batch-issue").disabled=true;
  try{
    const result=await request("/api/enrollments/batch/issue","POST",plan);
    if(seq!==enrollmentBatchSequence||session!==token||$("provisioning").hidden)return;
    invalidateEnrollmentBatch();
    $("enrollment-batch-status").textContent=result.issued.length+" one-time links issued.";
    const list=$("enrollment-batch-links");
    for(const link of result.issued){
      const label=document.createElement("label");label.textContent="Extension "+link.extension;
      const input=document.createElement("input");input.type="password";input.readOnly=true;input.autocomplete="off";input.value=location.origin+link.path;
      label.append(input);const toggle=button("Show link",()=>{input.type=input.type==="password"?"text":"password";toggle.textContent=input.type==="password"?"Show link":"Hide link";});
      list.append(label,toggle);
    }
    $("enrollment-batch-secrets").hidden=false;enrollmentBatchTimer=setTimeout(hideBatchLinks,300000);
    void loadDevices();
  }catch(err){
    if(seq===enrollmentBatchSequence&&session===token&&!$("provisioning").hidden){
      invalidateEnrollmentBatch();$("enrollment-batch-status").textContent=err.message;
    }
  }finally{enrollmentBatchBusy=false;}
});
window.addEventListener("pagehide",clearBatchEnrollment);
document.addEventListener("visibilitychange",()=>{if(document.hidden)clearBatchEnrollment();});

function clearSipSecret(){
  clearTimeout(setupTimer);setupTimer=null;
  $("setup-secret").value="";$("setup-secret").type="password";
  $("setup-secret-panel").hidden=true;$("reveal-sip").textContent="Show password";
}
let deviceRows=[],deviceSeq=0,deviceBusy=false;
function renderDeviceInventory(){
  if(enrollmentBatchPlan){invalidateEnrollmentBatch();$("enrollment-batch-status").textContent="Inventory refreshed; review again.";}
  if(deviceImportPlan){invalidateDeviceImport();$("device-import-status").textContent="Inventory refreshed; preview again before applying.";}
  const selected=$("setup-extension").value;
  const row=deviceRows.find(x=>x.extension===selected);
  $("device-inventory-form").reset();
  $("device-selected").textContent=selected?"Device for extension "+selected:"Select an extension before adding a device";
  $("save-device").disabled=!selected||deviceBusy;
  if(row)set("device-inventory-form",row);
  table("device-inventory-table",["Extension","Asset","Model","MAC","Template","Enrollment","Actions"],deviceRows.map(x=>[
    x.extension+(x.assigned?"":" (unassigned)"),x.asset_tag,x.model,x.mac,x.template,
    x.pending?"Pending link":x.current_claim?"Profile claimed (unverified phone)":x.claimed_at?"Previous revision claim":"No current claim",
    [button("Remove",()=>removeDevice(x),"danger")]
  ]));
  if(row&&row.template!=="manual")set("enrollment-form",{format:row.template,mac:row.mac});
}
async function loadDevices(){
  if(deviceBusy)return;
  const seq=++deviceSeq,session=token;
  try{
    const r=await request("/api/device-inventory");
    if(seq!==deviceSeq||session!==token||$("provisioning").hidden)return;
    deviceRows=r.devices;renderDeviceInventory();$("device-inventory-status").textContent=deviceRows.length+" inventoried devices";
  }catch(e){if(seq===deviceSeq&&session===token&&!$("provisioning").hidden)$("device-inventory-status").textContent=e.message;}
}
async function writeDevice(path,method,body){
  if(deviceBusy)return;
  deviceBusy=true;const seq=++deviceSeq,session=token;
  $("save-device").disabled=true;
  try{
    const r=await request(path,method,body);
    if(seq!==deviceSeq||session!==token||$("provisioning").hidden)return;
    clearEnrollment();deviceRows=r.devices;renderDeviceInventory();
    $("device-inventory-status").textContent="Inventory updated. Any pending link for this extension was invalidated.";
  }catch(e){if(seq===deviceSeq&&session===token&&!$("provisioning").hidden)$("device-inventory-status").textContent=e.message;}
  finally{if(session===token){deviceBusy=false;$("save-device").disabled=!$("setup-extension").value;}}
}
function removeDevice(record){
  if(!confirm("Remove this inventory record and invalidate its pending enrollment? This does not remove the SIP extension or revoke downloaded credentials."))return;
  void writeDevice("/api/device-inventory/remove","POST",{extension:record.extension,version:record.version});
}
$("refresh-devices").addEventListener("click",()=>{if(!deviceBusy)loadDevices();});
$("device-inventory-form").addEventListener("submit",event=>{
  event.preventDefault();
  const extension=$("setup-extension").value,row=deviceRows.find(x=>x.extension===extension);
  if(!extension||deviceBusy)return;
  if(!confirm("Save device metadata and invalidate any pending enrollment for this extension?"))return;
  void writeDevice("/api/device-inventory","PUT",{...data("device-inventory-form"),extension,version:row?.version||0});
});

let deviceImportPlan=null,deviceImportSeq=0,deviceImportBusy=false;
function invalidateDeviceImport(){
  deviceImportSeq++;deviceImportPlan=null;
  $("device-import-results").replaceChildren();$("device-import-apply").disabled=true;
}
function clearDeviceImport(){
  invalidateDeviceImport();$("device-import-text").value="";$("device-import-status").textContent="";
}
$("device-import-clear").addEventListener("click",()=>{if(!deviceImportBusy)clearDeviceImport();});
$("device-import-text").addEventListener("input",()=>{invalidateDeviceImport();$("device-import-status").textContent="Preview the current CSV before applying.";});
$("device-import-form").addEventListener("submit",async event=>{
  event.preventDefault();if(deviceImportBusy||deviceBusy||setupRevision===null)return;
  invalidateDeviceImport();const seq=deviceImportSeq,session=token;
  const body={revision:setupRevision,csv_text:$("device-import-text").value};
  deviceImportBusy=true;
  try{
    const plan=await request("/api/device-inventory/import/preview","POST",body);
    if(seq!==deviceImportSeq||session!==token||$("provisioning").hidden)return;
    deviceImportPlan={...body,digest:plan.digest,canApply:plan.can_apply,count:plan.counts.add};
    $("device-import-status").textContent=plan.counts.add+" new, "+plan.counts.unchanged+" unchanged, "+plan.counts.conflict+" conflicts"+(plan.capacity_exceeded?" · capacity exceeded":"")+".";
    table("device-import-results",["Extension","Asset","Model","MAC","Template","Action","Pending link"],plan.rows.map(r=>[
      r.extension,r.asset_tag,r.model,r.mac,r.template,r.action+" — "+r.reason,r.revokes_link?"Will be revoked":"—"
    ]));
    $("device-import-apply").disabled=!plan.can_apply;
  }catch(err){if(seq===deviceImportSeq&&session===token&&!$("provisioning").hidden)$("device-import-status").textContent=err.message;}
  finally{deviceImportBusy=false;}
});
$("device-import-apply").addEventListener("click",async()=>{
  if(deviceImportBusy||deviceBusy||!deviceImportPlan?.canApply)return;
  if(!confirm("Add "+deviceImportPlan.count+" device inventory records and revoke the listed pending enrollment links? No SIP credentials or routes will change."))return;
  const {revision,csv_text,digest}=deviceImportPlan,seq=deviceImportSeq,session=token;
  deviceImportBusy=true;deviceBusy=true;$("device-import-apply").disabled=true;
  try{
    const res=await request("/api/device-inventory/import/apply","POST",{revision,csv_text,digest});
    if(seq!==deviceImportSeq||session!==token||$("provisioning").hidden)return;
    invalidateDeviceImport();$("device-import-text").value="";clearEnrollment();
    $("device-import-status").textContent=res.added+" device inventory records added.";
  }catch(err){
    if(seq===deviceImportSeq&&session===token&&!$("provisioning").hidden){
      invalidateDeviceImport();$("device-import-status").textContent=err.message+" Preview again.";
    }
  }finally{deviceImportBusy=false;deviceBusy=false;if(session===token&&!$("provisioning").hidden)void loadDevices();}
});

let bulkRotationSequence=0,bulkRotationPlan=null,bulkRotationSecrets=[],bulkRotationTimer=null,bulkRotationReveal=false;
function clearBulkRotationSecrets(){
  if(bulkRotationTimer)clearTimeout(bulkRotationTimer);bulkRotationTimer=null;
  bulkRotationSecrets=[];bulkRotationReveal=false;
  $("bulk-rotation-credentials").replaceChildren();$("bulk-rotation-secrets").hidden=true;
}
function invalidateBulkRotation(){
  bulkRotationSequence++;bulkRotationPlan=null;
  $("bulk-rotation-commit").disabled=true;$("bulk-rotation-results").replaceChildren();
}
function clearBulkRotation(){
  invalidateBulkRotation();clearBulkRotationSecrets();$("bulk-rotation-status").textContent="";
  for(const o of $("bulk-rotation-extensions").options)o.selected=false;
}
function renderBulkRotationSecrets(){
  table("bulk-rotation-credentials",["Extension","Name","New SIP password"],bulkRotationSecrets.map(x=>[x.number,x.name,bulkRotationReveal?x.password:"••••••••••••"]));
  $("bulk-rotation-reveal").textContent=bulkRotationReveal?"Hide passwords":"Reveal passwords";
}
function bulkSelected(){return [...$("bulk-rotation-extensions").selectedOptions].map(o=>o.value).sort();}
$("bulk-rotation-extensions").addEventListener("change",invalidateBulkRotation);
$("bulk-rotation-clear").addEventListener("click",clearBulkRotationSecrets);
$("bulk-rotation-reveal").addEventListener("click",()=>{bulkRotationReveal=!bulkRotationReveal;renderBulkRotationSecrets();});
document.addEventListener("visibilitychange",()=>{if(document.hidden)clearBulkRotation();});
window.addEventListener("pagehide",clearBulkRotation);
$("bulk-rotation-preview").addEventListener("click",async()=>{
  if(busy)return;
  if(bulkRotationSecrets.length){$("bulk-rotation-status").textContent="Save or clear the existing passwords before rotating again.";return;}
  invalidateBulkRotation();const seq=bulkRotationSequence,session=token,extensions=bulkSelected(),revision=state.revision;
  if(extensions.length<2){$("bulk-rotation-status").textContent="Select at least two existing extensions.";return;}
  setBusy(true);
  try{
    const result=await request("/api/provisioning/bulk-rotation/preview","POST",{revision,extensions});
    if(seq!==bulkRotationSequence||session!==token||$("provisioning").hidden||document.hidden)return;
    bulkRotationPlan={revision,extensions,preview_digest:result.preview_digest};
    table("bulk-rotation-results",["Selected extension","Name"],result.extensions.map(x=>[x.number,x.name]));
    $("bulk-rotation-status").textContent="Validated "+result.extensions.length+" extensions. No changes saved.";
    $("bulk-rotation-commit").disabled=false;
  }catch(err){if(seq===bulkRotationSequence&&session===token)$("bulk-rotation-status").textContent=err.message;}
  finally{setBusy(false);}
});
$("bulk-rotation-commit").addEventListener("click",async()=>{
  if(busy||!bulkRotationPlan||bulkRotationSecrets.length)return;
  const plan=bulkRotationPlan;
  if(JSON.stringify(bulkSelected())!==JSON.stringify(plan.extensions)||state.revision!==plan.revision){invalidateBulkRotation();$("bulk-rotation-status").textContent="Selection or draft changed; preview again.";return;}
  if(!confirm("Replace SIP passwords for "+plan.extensions.length+" selected phones in one saved draft? They will need the new passwords after the next engine apply."))return;
  const seq=bulkRotationSequence,session=token;
  setBusy(true);$("bulk-rotation-commit").disabled=true;
  try{
    const result=await request("/api/provisioning/bulk-rotation","POST",{...plan,confirmed:true});
    if(seq!==bulkRotationSequence||session!==token||$("provisioning").hidden||document.hidden){
      if(session===token)notice("Passwords were rotated in the draft, but the one-time response was cleared. Rotate again if needed.",true);
      return;
    }
    invalidateBulkRotation();
    bulkRotationSecrets=result.credentials;bulkRotationReveal=false;renderBulkRotationSecrets();$("bulk-rotation-secrets").hidden=false;
    bulkRotationTimer=setTimeout(clearBulkRotationSecrets,90000);
    $("bulk-rotation-status").textContent="Saved draft revision "+result.revision+". Record the new passwords before applying.";
    // Never hold undisplayed returned passwords while waiting for another fetch.
    const fresh=await request("/api/state");if(session===token){state=fresh;render();setupRevision=null;$("rotate-sip").disabled=true;}
  }catch(err){
    if(session===token&&!$("provisioning").hidden){invalidateBulkRotation();$("bulk-rotation-status").textContent=err.message+" Refresh the draft before retrying.";}
  }finally{setBusy(false);}
});

function profileRows(p){return [["Extension",p.extension],["Display name",p.display_name],["Authentication username",p.auth_username],["Advertised host (verify reachability)",p.advertised_host||"Not configured"],["SIP port",String(p.port)],["Transport",p.transport],["Media encryption",p.media_security],["Codecs",p.codecs.join(", ")],["DTMF",p.dtmf],["Maximum registered contacts",String(p.max_contacts)]];}
function renderSetupChoices(c){
  const select=$("setup-extension"), previous=select.value;
  select.replaceChildren();
  for(const e of c.extensions){
    const o=document.createElement("option");o.value=e.number;o.textContent=e.number+" — "+e.name;select.append(o);
  }
  if(c.extensions.some(e=>e.number===previous))select.value=previous;
  const bulk=$("bulk-rotation-extensions"),selected=new Set(bulkSelected());
  bulk.replaceChildren();
  for(const e of c.extensions){const o=new Option(e.number+" — "+e.name,e.number);o.selected=selected.has(e.number);bulk.add(o);}
  if(bulkRotationPlan&&bulkRotationPlan.revision!==state.revision)invalidateBulkRotation();
}
async function loadPhoneSetup(){
  clearSipSecret();clearEnrollment();setupRevision=null;
  void loadDevices();
  $("enrollment-panel").hidden=true;
  $("rotate-sip").disabled=true;
  const number=$("setup-extension").value;
  if(!number){$("setup-status").textContent="Create an extension first.";table("setup-table",["Setting","Value"],[]);return;}
  try{
    const result=await request("/api/provisioning/"+encodeURIComponent(number));
    if($("setup-extension").value!==number||$("provisioning").hidden)return;
    setupRevision=result.revision;
    $("enrollment-panel").hidden=location.protocol!=="https:"||result.profile.transport!=="TLS";
    $("setup-status").textContent=result.revision===result.generated_revision?"Draft snapshot generated; engine application not verified.":"Saved draft pending deployment.";
    table("setup-table",["Setting","Value"],profileRows(result.profile));
    $("rotate-sip").disabled=false;
  }catch(e){$("setup-status").textContent=e.message;table("setup-table",["Setting","Value"],[]);}
}
$("setup-extension").addEventListener("change",loadPhoneSetup);
$("clear-sip").addEventListener("click",clearSipSecret);
$("reveal-sip").addEventListener("click",()=>{
  const f=$("setup-secret");f.type=f.type==="password"?"text":"password";$("reveal-sip").textContent=f.type==="password"?"Show password":"Hide password";
});
$("rotate-sip").addEventListener("click",async()=>{
  if(busy||setupRevision===null)return;
  const number=$("setup-extension").value;
  if(!confirm("Replace the SIP password for extension "+number+" in the saved draft? The existing phone will need the new password after deployment."))return;
  clearSipSecret();setBusy(true);$("rotate-sip").disabled=true;$("setup-extension").disabled=true;
  try{
    const result=await request("/api/provisioning/rotate","POST",{revision:setupRevision,extension:number});
    state=await request("/api/state");render();
    if($("provisioning").hidden){notice("A new password was saved but is no longer visible. Rotate again from Phone setup if needed.",true);return;}
    setupRevision=result.revision;$("setup-status").textContent="New SIP password saved in draft revision "+result.revision+". Apply only when ready.";
    $("setup-secret").value=result.password;$("setup-secret-panel").hidden=false;
    setupTimer=setTimeout(clearSipSecret,90000);
    notice("New SIP password generated. Save it privately before leaving this page.");
  }catch(e){notice(e.message,true);setupRevision=null;}
  finally{setBusy(false);$("rotate-sip").disabled=setupRevision===null;$("setup-extension").disabled=false;}
});

function savedParkingLots(c){
  return [...(c.parking?[{...c.parking,base:700}]:[]),...(c.additional_parking??[])].sort((a,b)=>a.base-b.base);
}
function renderParking(c){
  const form=$("parking-form"),base=Number(form.elements.base.value),lots=savedParkingLots(c);
  const park=lots.find(x=>x.base===base),otherMembers=new Set(lots.filter(x=>x.base!==base).flatMap(x=>x.members));
  for(const name of ["members","fallback"]){
    const select=form.elements.namedItem(name);select.replaceChildren();
    if(name==="fallback"){
      const opt=document.createElement("option");opt.value="";opt.textContent="Select a member";select.append(opt);
    }
    for(const ext of c.extensions){
      const opt=document.createElement("option");opt.value=ext.number;
      opt.textContent=ext.number+" — "+ext.name+(otherMembers.has(ext.number)?" (another lot)":"");
      opt.disabled=otherMembers.has(ext.number);
      if(name==="members")opt.selected=!!park?.members.includes(ext.number);
      select.append(opt);
    }
  }
  form.elements.timeout.value=park?.timeout??90;
  form.elements.fallback.value=park?.fallback??"";
  $("parking-status").textContent=park?"Lot "+base+" saved: "+park.members.length+" authorized phones · "+park.timeout+" s":"Lot "+base+" is not enabled.";
  $("disable-parking").disabled=!park;
  table("parking-lots-table",["Lot","Spaces","Members","Timeout","Fallback"],lots.map(l=>[
    String(l.base),(l.base+1)+"–"+(l.base+10),l.members.join(", "),l.timeout+" s",l.fallback
  ]));
}
$("parking-lot").addEventListener("change",()=>{if(state)renderParking(state.config);});
$("parking-form").addEventListener("submit",e=>{
  e.preventDefault();const form=$("parking-form"),base=Number(form.elements.base.value),members=[...form.elements.members.selectedOptions].map(x=>x.value);
  if(members.length<2||!members.includes(form.elements.fallback.value)){notice("Select two or more members and a timeout destination in that lot.",true);return;}
  const lot={members,timeout:Number(form.elements.timeout.value),fallback:form.elements.fallback.value};
  save(c=>{
    if(base===700)c.parking=lot;
    else c.additional_parking=[...(c.additional_parking??[]).filter(x=>x.base!==base),{...lot,base}].sort((a,b)=>a.base-b.base);
  });
});
$("disable-parking").addEventListener("click",()=>{
  const base=Number($("parking-lot").value);
  if(confirm("Remove saved parking lot "+base+"? Apply this change only when no calls are parked."))
    save(c=>{if(base===700)c.parking=null;else c.additional_parking=(c.additional_parking??[]).filter(x=>x.base!==base);});
});

function renderRecordingPolicy(c){
  const form=$("recording-form"),policy=c.recording;
  form.elements.enabled.checked=policy.enabled;
  const members=form.elements.members;members.replaceChildren();
  for(const e of c.extensions){
    const opt=document.createElement("option");opt.value=e.number;opt.textContent=e.number+" — "+e.name+(e.pickup_group?" (pickup group enabled)":"");
    opt.selected=policy.members.includes(e.number);members.append(opt);
  }
  const queueSelect=form.elements.queue_numbers;queueSelect.replaceChildren();
  for(const q of c.queues){
    const opt=document.createElement("option");opt.value=q.number;opt.textContent=q.number+" — "+q.name;
    opt.selected=policy.queue_numbers.includes(q.number);queueSelect.append(opt);
  }
  for(const field of ["prompt","queue_consent_prompt","queue_agent_prompt"]){
    const prompts=form.elements[field];prompts.replaceChildren();
    const empty=document.createElement("option");empty.value="";empty.textContent="Select an uploaded notice";prompts.append(empty);
    for(const p of state.prompts){
      const opt=document.createElement("option");opt.value=p.id;opt.textContent=p.label;prompts.append(opt);
    }
    prompts.value=policy[field];
  }
  form.elements.queue_total_seconds.value=policy.queue_total_seconds;
  form.elements.allow_deletion.checked=policy.allow_deletion;
  form.elements.retention_days.value=policy.retention_days;
  form.elements.max_connected_seconds.value=policy.max_connected_seconds;
}
$("recording-form").addEventListener("submit",ev=>{
  ev.preventDefault();const f=$("recording-form"), value={
    enabled:f.elements.enabled.checked,allow_deletion:f.elements.allow_deletion.checked,members:[...f.elements.members.selectedOptions].map(x=>x.value),
    prompt:f.elements.prompt.value,retention_days:Number(f.elements.retention_days.value),
    max_connected_seconds:Number(f.elements.max_connected_seconds.value),
    queue_numbers:[...f.elements.queue_numbers.selectedOptions].map(x=>x.value),
    queue_consent_prompt:f.elements.queue_consent_prompt.value,queue_agent_prompt:f.elements.queue_agent_prompt.value,
    queue_total_seconds:Number(f.elements.queue_total_seconds.value)
  };
  if(value.enabled && (value.members.length<2||!value.prompt)){notice("Select at least two approved phones and an uploaded spoken recording notice.",true);return;}
  if(value.queue_numbers.length && (!value.queue_consent_prompt||!value.queue_agent_prompt||value.queue_consent_prompt===value.queue_agent_prompt)){notice("Choose separate caller consent and agent notices.",true);return;}
  if(value.queue_numbers.length && !confirm("Enable caller-consent recording in these queues? Confirm the approved agent list, prompt content, recording policy and total call duration."))return;
  if(value.enabled && !confirm("Enable recorded call codes for these approved phones? Verify the notice and participant agreement before making recorded calls."))return;
  if(value.allow_deletion&&!state.config.recording.allow_deletion&&!confirm("Allow permanent deletion of individual completed recordings? Backups and downloaded copies are not affected."))return;
  save(c=>c.recording=value);
});
let recordingUrl=null,recordingSequence=0;
function clearRecordingPlayback(){
  recordingSequence++;
  const player=$("recording-player");player.pause();player.removeAttribute("src");player.load();
  if(recordingUrl)URL.revokeObjectURL(recordingUrl);recordingUrl=null;$("recording-preview").hidden=true;
}
async function playRecording(row){
  clearRecordingPlayback();const generation=recordingSequence,session=token;
  try{
    const response=await fetch("/api/recordings/"+encodeURIComponent(row.id),{headers:{Authorization:"Bearer "+session}});
    if(!response.ok)throw Error("Recording no longer available. Refresh the list.");
    const blob=await response.blob();
    if(generation!==recordingSequence||token!==session||$("recordings").hidden)return;
    recordingUrl=URL.createObjectURL(blob);$("recording-player").src=recordingUrl;
    $("recording-preview-label").textContent=row.source+" → "+row.destination+" · "+new Date(row.completed*1000).toLocaleString();
    $("recording-preview").hidden=false;
  }catch(err){if(generation===recordingSequence)notice(err.message,true);}
}
async function downloadRecording(row){
  const session=token;
  try{
    const response=await fetch("/api/recordings/"+encodeURIComponent(row.id)+"?download=true",{headers:{Authorization:"Bearer "+session}});
    if(!response.ok)throw Error("Recording no longer available. Refresh the list.");
    const blob=await response.blob();
    if(session!==token||$("recordings").hidden)return;
    const url=URL.createObjectURL(blob),link=document.createElement("a");
    link.href=url;link.download="pbx-recording-"+row.id+".wav";document.body.append(link);link.click();link.remove();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
  }catch(err){if(session===token&&!$("recordings").hidden)notice(err.message,true);}
}
let recordDeleteBusy=false;
async function deleteRecording(revision,row){
  if(recordDeleteBusy||!confirm("Permanently delete this completed recording ("+row.source+" → "+row.destination+")? Downloaded copies and backups will not be deleted."))return;
  recordDeleteBusy=true;const session=token;clearRecordingPlayback();
  try{
    const r=await request("/api/recording-control/delete","POST",{revision,identifier:row.id});
    $("recording-status").textContent="Deletion submitted; waiting for storage verification…";
    let status="submitted";
    for(let i=0;i<32&&session===token;i++){
      await new Promise(resolve=>setTimeout(resolve,2000));
      if(session!==token)break;
      status=(await request("/api/recording-control/receipts/"+r.id)).status;
      if(status!=="submitted")break;
    }
    if(session===token&&!$("recordings").hidden)notice("Recording deletion: "+status+".",status!=="verified");
  }catch(err){if(session===token&&!$("recordings").hidden)notice(err.message,true);}
  finally{recordDeleteBusy=false;if(session===token&&!$("recordings").hidden)await loadRecordings();}
}
async function loadRecordings(){
  clearRecordingPlayback();$("recording-status").textContent="Loading recordings…";
  try{
    const result=await request("/api/recordings");
    if($("recordings").hidden)return;
    $("recording-status").textContent=result.status==="recent"?result.recordings.length+" retained recordings · "+result.retention_days+" day retention":"Recording mirror "+result.status+". Refresh after the engine has synchronized.";
    table("recording-table",["Completed","From","To","Duration","Size","Actions"],result.recordings.map(r=>[
      new Date(r.completed*1000).toLocaleString(),r.source==="queue"?"Consented queue call":r.source,r.destination,r.duration+" s",(r.bytes/1048576).toFixed(2)+" MiB",[button("Playback",()=>playRecording(r)),button("Download WAV",()=>downloadRecording(r)),...(result.can_delete&&!recordDeleteBusy?[button("Delete",()=>deleteRecording(result.revision,r),"danger")]:[])]
    ]));
  }catch(err){$("recording-status").textContent=err.message;$("recording-table").replaceChildren();}
}
$("refresh-recordings").addEventListener("click",loadRecordings);
$("close-recording").addEventListener("click",clearRecordingPlayback);

const featureSpecs = {
  ring_groups: {label:"ring group", detail:"Ring several phone extensions together or in order, then optionally fall back to another extension.",
    fields:[["number","Group extension","code"],["name","Name","text"],["members","Member extensions","members"],["strategy","Ring strategy","select",["parallel","sequential"]],["timeout","Ring time per attempt (seconds)","number",25,5,60],["agent_transfer","Allow answering members to transfer internally (all members must enable internal transfer; no pickup group)","checkbox"],["fallback","Fallback extension","optional-extension"]]},
  queues: {label:"call queue", detail:"Route callers to assigned agents. Optional dynamic membership starts logged out; agents use *47 + queue number to log in or *48 to log out. Pause/resume is separate.",
    fields:[["number","Queue extension","code"],["name","Name","text"],["members","Agent extensions","members"],["strategy","Distribution","select",["rrmemory","ringall","leastrecent","fewestcalls"]],["ring_timeout","Agent ring time (seconds)","number",15,5,45],["max_wait","Maximum wait (seconds)","number",90,10,600],["max_callers","Maximum waiting callers","number",30,1,100],["wrapup_seconds","After-call wrap-up (seconds)","number",0,0,120],["member_penalties","Member priorities (extension=penalty 0–20, one per line)","penalties"],["agent_controls","Allow agents to pause/resume their own queue","checkbox"],["agent_transfer","Allow answering agents to transfer internally (all agents must enable internal transfer; no pickup group)","checkbox"],["dynamic_membership","Require agents to log in after engine restart","checkbox"],["supervisor_controls","Allow administrators to control assigned queue agents","checkbox"],["agent_statistics","Report aggregate agent activity to operations monitors and administrators","checkbox"],["historical_statistics","Retain daily aggregate queue statistics for 30 UTC days (agents only if separately enabled)","checkbox"],["live_wallboard","Show live aggregate queue wallboard to administrators and operators","checkbox"],["supervision_mode","Consent-only call supervision access","select",["disabled","listen","whisper","barge"]],["supervisors","Approved supervisor phones (separate from agents; optional)","members"],["supervision_notice","Separate caller and agent supervision disclosure (uploaded)","custom-prompt"],["hold_music","Waiting audio (uploaded WAV; blank = ringback)","custom-prompt"],["fallback","Fallback extension","optional-extension"]]},
  auto_attendants: {label:"auto attendant", detail:"Route a caller's DTMF key to an extension or service. Select a bundled prompt or upload your own 8 kHz, mono, 16-bit PCM WAV greeting (60 seconds max).",
    fields:[["number","Menu extension","code"],["name","Name","text"],["prompt","Greeting","prompt"],["timeout","Time to choose (seconds)","number",8,3,30],["choices","Key destinations (one per line, e.g. 1=100)","choices"],["fallback","Invalid key / no input destination","direct"]]},
  business_hours: {label:"schedule", detail:"Route calls using standard weekly hours or custom daily shifts. Overnight shifts belong to their starting day. Exact-date, annual, recurring and optional US federal observed closures override hours. The US preset follows a standard Monday–Friday office calendar; special one-off closures must be added manually. Custom mode with no shifts is closed all week.",
    fields:[["number","Schedule extension","code"],["name","Name","text"],["schedule_mode","Schedule mode","select",["standard","custom"]],["start","Standard opening time","time","09:00"],["end","Standard closing time","time","17:00"],["weekdays","Standard open days","select",["mon-fri","mon-sat","sat-sun","sun-sat"]],["shifts","Custom shifts (days HH:MM-HH:MM, one per line; days use mon,tue,wed,thu,fri,sat,sun)","shifts"],["timezone","IANA time zone","text","America/Los_Angeles"],["closed_dates","Exact closure dates (YYYY-MM-DD, one per line)","dates"],["annual_closures","Annual closure dates (MM-DD, one per line)","dates","01-01\n12-25"],["recurring_closures","Repeating weekday closures (MM weekday 1-4 or last)","dates","01 mon 3\n05 mon last\n11 thu 4"],["holiday_calendar","Optional holiday calendar","select",["none","us-federal-observed"]],["open_destination","When open","routable"],["closed_destination","When closed","routable"]]},
  mailboxes: {label:"mailbox", detail:"Enable voicemail after an unanswered call. From the mailbox's own phone dial *97 and enter the PIN to listen.",
    fields:[["extension","Phone extension","extension"],["pin","Voicemail PIN (6–12 digits)","pin"],["web_access","Allow assigned extension user to preview latest voicemail messages","checkbox"],["web_manage","Allow assigned user to mark messages read/unread and delete","checkbox"],["email","Approved voicemail email address (optional)","optional-email"],["email_attachment","Attach the voice message to email","checkbox"]]},
  conferences: {label:"conference", detail:"Create a PIN-protected conference bridge. Optional participant controls: *1 toggles own mute, *2 hears the participant count, *0 leaves. The individual session limit is measured from joining, not room creation. Members-only rooms require approved extensions and a PIN; direct dialing only. Optional hosts use a separate PIN, admit waiting participants on entry and end the meeting when the last host leaves. Weekly or one-off booking windows apply to new joins only.",
    fields:[["number","Conference extension","code"],["name","Name","text"],["pin","Conference PIN (6–12 digits)","pin"],["max_members","Maximum participants","number",10,2,50],["access_mode","Admission","select",["pin","members-only"]],["members","Approved extensions (members-only; empty for PIN-only)","members"],["hosts","Meeting hosts (subset of approved members; optional)","members"],["host_pin","Separate host PIN (6–12 digits; required when enabling hosts)","optional-pin"],["join_window_enabled","Limit new joins to a weekly time window (members-only)","checkbox"],["join_start","Admission opens","time","09:00"],["join_end","Admission closes","time","17:00"],["join_weekdays","Admission days","select",["mon-fri","mon-sat","sat-sun","sun-sat"]],["join_timezone","Admission time zone (IANA)","text","America/Los_Angeles"],["booking_only","Limit joins to listed one-off bookings (members-only; turn off weekly window)","checkbox"],["exclusive_bookings","Reject overlap with other one-off rooms sharing a member (booking-only)","checkbox"],["bookings","Bookings in admission time zone (start,end; one per line; end exclusive)","bookings"],["participant_controls","Enable private participant keypad controls","checkbox"],["moderator_controls","Allow administrators to lock and unlock active rooms","checkbox"],["moderator_participant_removal","Allow administrator removal of individual non-host members (private moderated rooms only)","checkbox"],["moderator_participant_audio","Allow administrator server-side mute/unmute of non-host members (requires participant keypad controls and disclosure)","checkbox"],["join_muted","Join muted (requires keypad controls)","checkbox"],["session_limit_minutes","Participant session limit, minutes (0 = unlimited)","number",0,0,240]]}
};
function allDestinations(c) {
  return [...c.extensions,...c.ring_groups,...c.queues,...c.conferences.filter(r=>r.access_mode!=="members-only"),...c.auto_attendants,...c.business_hours];
}
function attachCalendarImport(form){
  const panel=document.createElement("div");panel.className="full";
  const heading=document.createElement("h3");heading.textContent="Import exact holiday dates";
  const instructions=document.createElement("p");instructions.className="small";
  instructions.textContent="Use a reviewed GOV.UK bank-holiday JSON file or a one-column CSV with header date. Preview selected years, merge dates into this schedule, then save normally. No automatic calendar updates.";
  const controls=document.createElement("div");controls.className="fieldgrid";
  function field(label,input){
    const holder=document.createElement("label");holder.textContent=label;holder.append(input);controls.append(holder);
  }
  const format=document.createElement("select");
  for(const [value,label] of [["date-csv","Date CSV (any region)"],["england-and-wales","UK — England and Wales"],["scotland","UK — Scotland"],["northern-ireland","UK — Northern Ireland"]]){
    const opt=document.createElement("option");opt.value=value;opt.textContent=label;format.append(opt);
  }
  field("File format / region",format);
  const file=document.createElement("input");file.type="file";file.accept=".csv,.json,text/csv,application/json";field("Local calendar file",file);
  const start=document.createElement("input"),end=document.createElement("input");
  for(const input of [start,end]){input.type="number";input.min="2000";input.max="2099";input.step="1";input.value=String(new Date().getFullYear());}
  field("First year",start);field("Last year",end);
  const status=document.createElement("p");status.className="small";status.setAttribute("role","status");
  const dates=document.createElement("p");dates.className="small";
  let selected=null,epoch=0;
  const merge=button("Merge preview into exact dates",()=>{
    if(!selected||!form.isConnected)return;
    const field=form.elements.namedItem("closed_dates");
    const previous=field.value.split(/\r?\n/).map(x=>x.trim()).filter(Boolean);
    const merged=[...new Set([...previous,...selected])].sort();
    if(merged.length>100){status.textContent="The merged schedule would exceed 100 dates. Remove old dates or select fewer years.";return;}
    field.value=merged.join("\n");clear();
    status.textContent="Dates merged into the editable form. Review and save the schedule to persist them.";
  });
  merge.disabled=true;
  const preview=button("Preview dates",async()=>{
    const current=++epoch;selected=null;merge.disabled=true;dates.textContent="";
    const chosen=file.files?.[0],first=Number(start.value),last=Number(end.value),mode=format.value,session=token;
    if(!chosen||chosen.size<1||chosen.size>200000){status.textContent="Choose a calendar file no larger than 200 KB.";return;}
    if(!Number.isInteger(first)||!Number.isInteger(last)||first<2000||last>2099||last<first||last-first>4){status.textContent="Select one to five years between 2000 and 2099.";return;}
    status.textContent="Checking closure dates…";preview.disabled=true;
    try{
      const source=await chosen.text();
      if(current!==epoch||session!==token||!form.isConnected)return;
      const result=await request("/api/holidays/preview","POST",{format:mode,first_year:first,last_year:last,source});
      if(current!==epoch||session!==token||!form.isConnected)return;
      selected=result.dates;dates.textContent=result.dates.join(", ");merge.disabled=false;
      status.textContent=result.count+" unique dates found. Review against your source before merging."+(result.missing_years.length?" No dates for: "+result.missing_years.join(", ")+".":"");
    }catch(err){if(current===epoch&&session===token&&form.isConnected)status.textContent=err.message;}
    finally{if(current===epoch)preview.disabled=false;}
  });
  function clear(){
    epoch++;selected=null;merge.disabled=true;preview.disabled=false;
    dates.textContent="";status.textContent="";
  }
  for(const input of [format,file,start,end]){
    input.addEventListener("change",clear);
    input.addEventListener("keydown",event=>{if(event.key==="Enter")event.preventDefault();});
  }
  const buttons=document.createElement("div");buttons.className="form-actions";buttons.append(preview,merge);
  panel.append(heading,instructions,controls,buttons,status,dates);form.append(panel);
  return clear;
}
function attachRepeatedBookings(form){
  const panel=document.createElement("div");panel.className="panel full";
  const title=document.createElement("h3");title.textContent="Repeat a private booking";
  const help=document.createElement("p");help.className="small";
  help.textContent="Preview a finite weekly series in the room timezone. Up to 24 total windows; ambiguous daylight-saving times are rejected. Merge and review before saving.";
  const fields=document.createElement("div");fields.className="fieldgrid";
  function addField(label,type,min,max,value){
    const holder=document.createElement("label");holder.textContent=label;const input=document.createElement("input");input.type=type;
    if(min!==undefined)input.min=min;if(max!==undefined)input.max=max;if(value!==undefined)input.value=value;
    holder.append(input);fields.append(holder);return input;
  }
  const start=addField("First local start","datetime-local"),end=addField("First local end","datetime-local");
  const count=addField("Occurrences","number","2","24","4"),weeks=addField("Repeat every (weeks)","number","1","4","1");
  const status=document.createElement("p");status.setAttribute("role","status");
  const result=document.createElement("pre");result.className="small";
  const source=()=>form.elements.namedItem("bookings").value;
  const zone=()=>form.elements.namedItem("join_timezone").value;
  let previewed=null,epoch=0;
  function clear(){epoch++;previewed=null;merge.disabled=true;status.textContent="";result.textContent="";}
  const merge=button("Merge into booking form",()=>{
    if(!previewed||!form.isConnected||previewed.source!==source()||previewed.zone!==zone()){clear();return;}
    form.elements.namedItem("bookings").value=previewed.rows.map(r=>r.start+","+r.end).join("\n");
    clear();
    status.textContent="Merged exact local dates. Enable booking-only members-only admission, review membership and save the room.";
  });merge.disabled=true;
  const preview=button("Preview weekly series",async()=>{
    clear();const seq=epoch,session=token,original=source(),timezone=zone();
    const existing=original.split(/\r?\n/).map(x=>x.trim()).filter(Boolean).map(line=>line.split(","));
    if(existing.some(x=>x.length!==2)){status.textContent="Correct the existing booking rows first.";return;}
    if(!start.value||!end.value||!count.validity.valid||!weeks.validity.valid||!timezone){status.textContent="Enter both dates, occurrence count, cadence and room timezone.";return;}
    preview.disabled=true;
    try{
      const r=await request("/api/conference-bookings/preview-repeat","POST",{
        first:{start:start.value,end:end.value},timezone,count:Number(count.value),every_weeks:Number(weeks.value),
        existing:existing.map(([a,b])=>({start:a.trim(),end:b.trim()}))
      });
      if(seq!==epoch||session!==token||!form.isConnected||original!==source()||timezone!==zone())return;
      previewed={rows:r.bookings,source:original,zone:timezone};
      result.textContent=r.bookings.map(b=>b.start+" – "+b.end+" ("+new Date(b.utc_start*1000).toISOString()+" UTC start)").join("\n");
      merge.disabled=!r.added;
      status.textContent=r.added+" new window(s), "+r.bookings.length+" total in "+timezone+". Review every date.";
    }catch(err){if(seq===epoch&&session===token&&form.isConnected)status.textContent=err.message;}
    finally{preview.disabled=false;}
  });
  for(const input of [start,end,count,weeks,form.elements.namedItem("bookings"),form.elements.namedItem("join_timezone")])
    input.addEventListener("input",clear);
  const actions=document.createElement("div");actions.className="form-actions";actions.append(preview,merge);
  panel.append(title,help,fields,actions,status,result);form.append(panel);return clear;
}
function attachBookingCalendarImport(form){
  const panel=document.createElement("div");panel.className="panel full";
  const title=document.createElement("h3");title.textContent="Import calendar booking windows";
  const help=document.createElement("p");help.className="small";help.textContent="Choose a static .ics file with explicit confirmed UTC start/end. Finite UTC weekly recurrence (COUNT 2–24, every 1–4 weeks) expands to reviewed dates, up to 24 total windows. Only UTC intervals are sent to PBX; titles and invitees remain in the browser. Local meeting hours can shift across daylight saving time. No live sync or automatic admission.";
  const label=document.createElement("label");label.textContent="Local calendar file";
  const file=document.createElement("input");file.type="file";file.accept=".ics,text/calendar";label.append(file);
  const status=document.createElement("p");status.setAttribute("role","status");
  const output=document.createElement("pre");output.className="small";
  const source=()=>form.elements.namedItem("bookings").value;
  const zone=()=>form.elements.namedItem("join_timezone").value;
  let staged=null,epoch=0;
  function clear(){epoch++;staged=null;merge.disabled=true;preview.disabled=false;status.textContent="";output.textContent="";}
  const merge=button("Merge reviewed windows",()=>{
    if(!staged||!form.isConnected||staged.session!==token||staged.source!==source()||staged.zone!==zone()){clear();return;}
    form.elements.namedItem("bookings").value=staged.rows.map(r=>r.start+","+r.end).join("\n");
    clear();file.value="";status.textContent="Merged into the editable room form. Review memberships, enable booking-only admission and save separately.";
  });merge.disabled=true;
  const preview=button("Preview local calendar",async()=>{
    clear();const seq=epoch,session=token,original=source(),timezone=zone(),chosen=file.files?.[0];
    if(!chosen||chosen.size<1||chosen.size>65536||!timezone){status.textContent="Choose a .ics calendar up to 64 KiB and enter the room timezone.";return;}
    const existing=original.split(/\r?\n/).map(x=>x.trim()).filter(Boolean).map(line=>line.split(","));
    if(existing.some(x=>x.length!==2)){status.textContent="Correct existing booking rows first.";return;}
    preview.disabled=true;
    try{
      if(!window.PBXCalendarBusy?.parseBookings)throw Error("Calendar helper unavailable. Rebuild the admin image.");
      // The raw file (which can contain private meeting details) never enters the request.
      const windows=window.PBXCalendarBusy.parseBookings(new TextDecoder("utf-8",{fatal:true}).decode(await chosen.arrayBuffer()));
      if(seq!==epoch||session!==token||!form.isConnected||original!==source()||timezone!==zone())return;
      const result=await request("/api/conference-bookings/preview-calendar","POST",{windows,timezone,existing:existing.map(([a,b])=>({start:a.trim(),end:b.trim()}))});
      if(seq!==epoch||session!==token||!form.isConnected||original!==source()||timezone!==zone())return;
      staged={rows:result.bookings,source:original,zone:timezone,session};
      output.textContent=result.bookings.map(b=>b.start+" – "+b.end+" ("+new Date(b.utc_start*1000).toISOString()+" UTC start)").join("\n");
      status.textContent=result.added+" new window(s), "+result.bookings.length+" total in "+timezone+". Review all dates before merging.";
      merge.disabled=!result.added;
    }catch(err){if(seq===epoch&&session===token&&form.isConnected)status.textContent=err.message;}
    finally{if(seq===epoch)preview.disabled=false;}
  });
  for(const input of [file,form.elements.namedItem("bookings"),form.elements.namedItem("join_timezone")]){
    input.addEventListener("input",clear);input.addEventListener("change",clear);
  }
  const actions=document.createElement("div");actions.className="form-actions";actions.append(preview,merge);
  panel.append(title,help,label,actions,status,output);form.append(panel);return ()=>{clear();file.value="";};
}

function renderFeatures(c) {
  disposeGreetingMedia();
  for(const [key,spec] of Object.entries(featureSpecs)) {
    const root=$(key); root.replaceChildren();
    const panel=document.createElement("div"); panel.className="panel";
    const heading=document.createElement("h2");heading.textContent=titles[key];
    const detail=document.createElement("p");detail.textContent=spec.detail;
    const list=document.createElement("div");list.id=key+"-table";
    panel.append(heading,detail,list);root.append(panel);
    if(key==="auto_attendants")root.append(uploadPanel());
    const editor=document.createElement("div");editor.className="panel";
    const editorTitle=document.createElement("h2");editorTitle.textContent="Add "+spec.label;
    const form=document.createElement("form");form.className="fieldgrid";
    const identity=key==="mailboxes"?"extension":"number";
    const direct=[...c.extensions,...c.ring_groups,...c.queues,...c.conferences.filter(r=>r.access_mode!=="members-only")];
    const opts={extension:c.extensions,"optional-extension":c.extensions,members:c.extensions,direct,routable:[...direct,...c.auto_attendants]};
    let editing=null;
    for(const [name,label,type,init,min,max] of spec.fields) {
      const holder=document.createElement("label");holder.textContent=label;
      let input;
      if(type==="select" || type==="prompt" || type==="custom-prompt" || opts[type]) {
        input=document.createElement("select");
        if(type==="members"){input.multiple=true;input.size=Math.min(6,Math.max(2,c.extensions.length));}
        if(type!=="members"){
          const opt=document.createElement("option");opt.value="";opt.textContent=type==="optional-extension"?"No fallback":name==="hold_music"?"Ringback (default)":"Select an option";input.append(opt);
        }
        const values=type==="select"?init.map(x=>[x,x]):type==="custom-prompt"?state.prompts.map(x=>[x.id,x.label]):type==="prompt"?
          [["beep","Beep (lab)"],["vm-enter-num-to-call","Enter extension (bundled)"],["vm-extension","Extension (bundled)"],...state.prompts.map(x=>[x.id,x.label+" ("+x.seconds.toFixed(1)+" s)"])]:opts[type].map(x=>[x.number,x.number+" — "+x.name]);
        for(const [v,l] of values){const opt=document.createElement("option");opt.value=v;opt.textContent=l;input.append(opt);}
        if(type==="select") input.value=init[0];
        if(type==="prompt") input.value="beep";
        if(type==="members")holder.classList.add("full");
      } else if(type==="choices" || type==="dates" || type==="penalties" || type==="shifts" || type==="bookings") {
        input=document.createElement("textarea");input.rows=4;input.placeholder=type==="choices"?"1=100\n2=200":type==="penalties"?"100=0\n101=2":type==="bookings"?"2027-02-15T09:00,2027-02-15T11:00":type==="shifts"?"mon,tue,wed,thu,fri 09:00-12:00\nmon,tue,wed,thu,fri 13:00-17:00\nsat 10:00-14:00":init||"2027-01-01\n2027-12-25";holder.classList.add("full");
      } else {
        input=document.createElement("input");input.type=type==="code"?"text":(type==="pin"||type==="optional-pin")?"password":type==="optional-email"?"email":type;
        if(type==="checkbox")holder.classList.add("full","toggle-field");
        if(type==="code"){input.pattern="[1-9][0-9]{2,3}";input.inputMode="numeric";}
        if(type==="pin"||type==="optional-pin"){input.pattern="[0-9]{6,12}";input.inputMode="numeric";input.autocomplete="new-password";}
        if(type==="number"){input.min=min;input.max=max;}
        if(type==="text")input.maxLength=64;
        if(init!==undefined)input.value=init;
      }
      input.name=name;input.required=!["optional-extension","dates","penalties","checkbox","optional-email","optional-pin","shifts","bookings","custom-prompt"].includes(type)&&!(key==="conferences"&&["members","hosts"].includes(name))&&name!=="supervisors";holder.append(input);form.append(holder);
    }
    const clearHolidayPreview=key==="business_hours"?attachCalendarImport(form):key==="conferences"?(()=>{
      const clearRepeat=attachRepeatedBookings(form),clearCalendar=attachBookingCalendarImport(form);
      return ()=>{clearRepeat();clearCalendar();};
    })():()=>{};
    const help=document.createElement("p");help.className="small full";help.textContent="PINs are not displayed after saving. Referenced services cannot be removed until their routes are updated.";
    const actions=document.createElement("div");actions.className="form-actions full";
    const commit=document.createElement("button");commit.type="submit";commit.textContent="Save "+spec.label;
    const reset=button("Clear",()=>renderFeatures(c));actions.append(commit,reset);
    form.append(help,actions);editor.append(editorTitle,form);root.append(editor);
    function edit(item) {
      clearHolidayPreview();
      editing=item[identity];editorTitle.textContent="Edit "+spec.label+" "+editing;
      for(const [name,label,type] of spec.fields) {
        const input=form.elements.namedItem(name), value=item[name];
        if(type==="members") for(const opt of input.options)opt.selected=value.includes(opt.value);
        else if(type==="dates") input.value=value.join("\n");
        else if(type==="bookings") input.value=value.map(x=>x.start+","+x.end).join("\n");
        else if(type==="shifts") input.value=value.map(x=>x.days.join(",")+" "+x.start+"-"+x.end).join("\n");
        else if(type==="penalties") input.value=Object.entries(value).map(([ext,penalty])=>ext+"="+penalty).join("\n");
        else if(type==="checkbox")input.checked=value;
        else if(type==="choices") input.value=value.map(x=>x.digit+"="+x.destination).join("\n");
        else input.value=value;
        if(type==="pin"||type==="optional-pin"){input.value="";input.required=false;input.placeholder="Leave blank to retain PIN";}
        if(name===identity){if(input.tagName==="SELECT")input.disabled=true;else input.readOnly=true;}
      }
      editor.scrollIntoView({block:"nearest"});
    }
    const displayFields=spec.fields.filter(x=>!["pin","optional-pin"].includes(x[2]));
    const summary=(item,name,type)=>(type==="members"||type==="dates")?item[name].join(", "):type==="shifts"?item[name].map(x=>x.days.join(",")+" "+x.start+"–"+x.end).join("; "):type==="penalties"?Object.entries(item[name]).map(([ext,p])=>ext+"="+p).join(", "):type==="checkbox"?(item[name]?"Enabled":"Disabled"):type==="choices"?item[name].map(x=>x.digit+" → "+x.destination).join(", "):(type==="prompt"||type==="custom-prompt")?(state.prompts.find(x=>x.id===item[name])?.label||item[name]):String(item[name]??"");
    table(list.id,[...displayFields.map(x=>x[1]),"Actions"],c[key].map(item=>[
      ...displayFields.map(([name,label,type])=>summary(item,name,type)),
      [button("Edit",()=>edit(item)),button("Remove",()=>{if(confirm("Remove "+spec.label+" "+item[identity]+"?"))save(d=>d[key]=d[key].filter(x=>x[identity]!==item[identity]));},"danger")]
    ]));
    form.addEventListener("submit",event=>{
      event.preventDefault();
      try {
        const item={};
        for(const [name,label,type] of spec.fields) {
          const input=form.elements.namedItem(name);
          let value=input.value;
          if(type==="members")value=[...input.selectedOptions].map(x=>x.value);
          if(type==="number")value=Number(value);
          if(type==="checkbox")value=input.checked;
          if(type==="penalties"){
            const pairs=value.split(/\r?\n/).map(x=>x.trim()).filter(Boolean).map(x=>{
              const m=x.match(/^([1-9][0-9]{2,3})\s*=\s*([0-9]|1[0-9]|20)$/);
              if(!m)throw Error("Each member priority must use extension=penalty (0–20).");
              return [m[1],Number(m[2])];
            });
            if(new Set(pairs.map(x=>x[0])).size!==pairs.length)throw Error("Duplicate member priority.");
            value=Object.fromEntries(pairs);
          }
          if(type==="dates")value=value.split(/\r?\n/).map(x=>x.trim()).filter(Boolean);
          if(type==="bookings")value=value.split(/\r?\n/).map(x=>x.trim()).filter(Boolean).map(line=>{
            const m=line.match(/^([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2})\s*,\s*([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2})$/);
            if(!m)throw Error("Each booking must use YYYY-MM-DDTHH:MM,YYYY-MM-DDTHH:MM.");
            return {start:m[1],end:m[2]};
          });
          if(type==="shifts")value=value.split(/\r?\n/).map(x=>x.trim()).filter(Boolean).map(line=>{
            const m=line.match(/^([a-z,]+)\s+([0-9]{2}:[0-9]{2})-([0-9]{2}:[0-9]{2})$/);
            if(!m)throw Error("Each custom shift must look like mon,tue 09:00-17:00.");
            return {days:m[1].split(","),start:m[2],end:m[3]};
          });
          if(type==="choices")value=value.split(/\r?\n/).map(x=>x.trim()).filter(Boolean).map(x=>{
            const match=x.match(/^([0-9])\s*=\s*([1-9][0-9]{2,3})$/);
            if(!match)throw Error("Each IVR key must use digit=destination (example: 1=100).");
            return {digit:match[1],destination:match[2]};
          });
          item[name]=value;
        }
        save(d=>{d[key]=d[key].filter(x=>x[identity]!==item[identity]);d[key].push(item);});
      } catch(err){notice(err.message,true);}
    });
  }
}

function callFilters(){
  const query=new URLSearchParams();
  for(const [key,value] of Object.entries(data("calls-filter")))if(value)query.set(key,value);
  return "?"+query.toString();
}
$("calls-filter").addEventListener("submit",e=>{e.preventDefault();loadCalls();});
$("clear-calls").addEventListener("click",()=>{$("calls-filter").reset();loadCalls();});
$("export-calls").addEventListener("click",async()=>{
  const b=$("export-calls");b.disabled=true;
  try{
    const response=await fetch("/api/calls/export"+callFilters(),{headers:{Authorization:"Bearer "+token}});
    if(!response.ok)throw Error("Call history export failed. Check access and date filters.");
    const url=URL.createObjectURL(await response.blob());
    const anchor=document.createElement("a");anchor.href=url;anchor.download="pbx-recent-calls.csv";document.body.append(anchor);anchor.click();anchor.remove();setTimeout(()=>URL.revokeObjectURL(url),30000);
    notice("Filtered call report downloaded. Store it securely.");
  }catch(err){notice(err.message,true);}finally{b.disabled=false;}
});
async function loadCalls(){
  $("calls-status").textContent="Loading call records…";
  $("refresh-calls").disabled=true;
  try {
    const result=await request("/api/calls"+callFilters());
    $("calls-status").textContent=result.status==="unavailable"?"Call history could not be read. Check engine log access.":result.status==="no_data"?"No call history file yet; place a test call after deployment.":result.records.length+" matching records from "+result.sample_size+" recent CDR entries";
    $("calls-summary").textContent=result.summary.answered+" answered · "+result.summary.other+" other · "+result.summary.answered_seconds+" answered seconds";
    table("calls-table",["Started (UTC)","Source","Destination","Context","Duration (s)","Answered (s)","Disposition"],result.records.map(x=>[x.start_utc,x.source,x.destination,x.context,x.duration_seconds,x.answered_seconds,x.disposition]));
  }catch(err){$("calls-status").textContent=err.message;$("calls-summary").textContent="";$("calls-table").replaceChildren();}
  finally{$("refresh-calls").disabled=false;}
}
$("refresh-calls").addEventListener("click",loadCalls);

function trunkEntries(c){return [...(c.trunk?[{...c.trunk,identifier:"carrier"}]:[]),...c.additional_trunks];}
function editTrunk(c){
  $("trunk-form").reset();
  const t=trunkEntries(c).find(x=>x.identifier===editingTrunk);
  const id=$("trunk-form").elements.identifier;
  id.readOnly=!!t;
  id.value=t?.identifier || (c.trunk?"":"carrier");
  if(!t&&state?.network?.allow_secure_carriers){$("trunk-form").elements.security.value="tls-srtp";$("trunk-form").elements.port.value=5061;}
  if(t)set("trunk-form",{...t,source_ips:t.source_ips.join(", "),password:""});
  $("trunk-title").textContent=t?"Edit trunk "+t.identifier:"Add SIP trunk";
  $("trunk-status").textContent=t?"Configured":"Not configured";
  $("remove-trunk").disabled=!t;
  syncTrunkMode();
}
function renderTrunks(c){
  const trunks=trunkEntries(c);
  table("trunk-table",["Trunk ID","Provider","Mode","Security","Host","Port","Caller ID","Local channel cap","Actions"],trunks.map(t=>[t.identifier,t.provider,t.mode,t.security,t.host,t.port,t.caller_id,t.max_concurrent||"Off",[button("Edit",()=>{editingTrunk=t.identifier;editTrunk(c);})]]));
  editTrunk(c);
  for(const [form,field,optional] of [["in-form","trunk",false],["out-form","trunk",false],["out-form","failover",true]]){
    const select=$(form).elements[field];select.replaceChildren();
    if(optional||!trunks.length){const opt=document.createElement("option");opt.value="";opt.textContent=optional?"None":"Create a trunk first";select.append(opt);}
    for(const t of trunks){const opt=document.createElement("option");opt.value=t.identifier;opt.textContent=t.identifier+" — "+t.host;select.append(opt);}
  }
}

$("rollback").addEventListener("click",async()=>{
  if(busy||state.previous_revision===null)return;
  if(!confirm("Restore previous draft? This can bring back old credentials and routes. Review them before generating."))return;
  setBusy(true);
  try{
    state=await request("/api/rollback","POST",{revision:state.revision,previous_revision:state.previous_revision});
    render();notice("Previous configuration restored as a new revision. No change to the live engine.");
  }catch(err){notice(err.message,true);}
  finally{setBusy(false);}
});
async function loadAudit(){
  $("refresh-audit").disabled=true;
  $("audit-status").textContent="Loading activity…";
  try{
    const result=await request("/api/audit");
    table("audit-table",["Time (UTC)","Action","Revision","Actor","Subject"],result.events.map(x=>[x.at,x.action,x.revision,x.actor,x.subject||"—"]));
    $("audit-status").textContent=result.events.length+" records";
  }catch(err){$("audit-status").textContent=err.message;}
  finally{$("refresh-audit").disabled=false;}
}
$("refresh-audit").addEventListener("click",loadAudit);

let deploymentSequence=0;
async function loadDeployment(){
  const seq=++deploymentSequence;
  $("running-snapshot").textContent="Checking engine…";
  try{
    const result=await request("/api/deployment");
    if(seq!==deploymentSequence||$("deploy").hidden)return;
    const labels={"not-generated":"No generated snapshot.","generated-unavailable":"Generated snapshot unavailable.","engine-waiting":"Waiting for engine telemetry.","engine-stale":"Engine telemetry is stale.","engine-unavailable":"Engine telemetry unavailable.","startup-unconfirmed":"Engine startup identity not confirmed.","network-changed":"Network settings changed; regenerate before restart.","restart-required":"Generated snapshot differs from running snapshot; restart when safe.","draft-pending":"Engine startup matches the generated snapshot; newer draft is not generated.","startup-matched":"Engine startup identity matches the current generated draft."};
    $("running-snapshot").textContent=(labels[result.status]||"Unknown deployment status.")+" Draft "+result.draft_revision+" · generated "+(result.generated_revision??"—")+" · engine "+(result.engine_revision??"—");
  }catch(err){if(seq===deploymentSequence)$("running-snapshot").textContent=err.message;}
}
$("refresh-deployment").addEventListener("click",loadDeployment);

let dashboardEpoch=0,dashboardTimer=null,dashboardBusy=false;
function stopDashboard(){
  dashboardEpoch++;clearInterval(dashboardTimer);dashboardTimer=null;dashboardBusy=false;
}
function startDashboard(){
  stopDashboard();void loadDashboard();
  dashboardTimer=setInterval(()=>{if(!document.hidden&&!$("overview").hidden)void loadDashboard();},15000);
}
async function loadDashboard(){
  if(dashboardBusy||$("overview").hidden||identity?.role!=="admin")return;
  const epoch=dashboardEpoch,session=token;dashboardBusy=true;
  $("refresh-dashboard").disabled=true;
  try{
    const r=await request("/api/dashboard","GET",undefined,AbortSignal.timeout(8000));
    if(epoch!==dashboardEpoch||session!==token||$("overview").hidden)return;
    const names={recent:"Recent engine report",stale:"Stale engine report — values withheld",waiting:"Waiting for engine telemetry",unavailable:"Engine telemetry unavailable"};
    const status=$("dashboard-status");status.dataset.quality=r.status;
    status.textContent=(names[r.status]||"Engine state unknown")+(r.timestamp?" · "+new Date(r.timestamp*1000).toLocaleString():"");
    for(const [id,value] of [["dashboard-calls",r.active_calls],["dashboard-channels",r.active_channels],["dashboard-processed",r.calls_processed]])$(id).textContent=r.status==="recent"&&Number.isSafeInteger(value)&&value>=0?String(value):"—";
    const d=r.deployment,labels={"startup-matched":"Running snapshot matches the current generated draft.","draft-pending":"Newer draft is not generated.","restart-required":"Restart required to apply the generated snapshot.","startup-unconfirmed":"Engine startup identity not confirmed.","network-changed":"Network settings changed — regenerate before restart.","not-generated":"No generated snapshot.","generated-unavailable":"Generated snapshot unavailable."};
    $("dashboard-deployment").textContent=labels[d?.status]||"Deployment status is not confirmed.";
  }catch(e){
    if(epoch===dashboardEpoch&&session===token&&!$("overview").hidden){
      $("dashboard-status").dataset.quality="unavailable";$("dashboard-status").textContent="Engine status unavailable. Refresh to retry.";
      for(const id of ["dashboard-calls","dashboard-channels","dashboard-processed"])$(id).textContent="—";
      $("dashboard-deployment").textContent="Deployment status is not confirmed.";
    }
  }finally{if(epoch===dashboardEpoch){dashboardBusy=false;$("refresh-dashboard").disabled=false;}}
}
$("refresh-dashboard").addEventListener("click",loadDashboard);

async function loadEngine(){
  $("refresh-engine").disabled=true;
  $("engine-status").textContent="Reading engine report…";
  try{
    const result=await request("/api/engine");
    const names={recent:"Recent report",stale:"Stale report — engine status not confirmed",waiting:"Waiting for first report",unavailable:"Report unavailable"};
    $("engine-status").textContent=(names[result.status]||"Unknown status")+(result.timestamp?" · "+new Date(result.timestamp*1000).toISOString():"");
    $("engine-report").textContent=result.report||"No report received.";
  }catch(err){$("engine-status").textContent=err.message;}
  finally{$("refresh-engine").disabled=false;}
}
$("refresh-engine").addEventListener("click",loadEngine);

let greetingCleanup=null;
function disposeGreetingMedia(){if(greetingCleanup)greetingCleanup();}
function uploadPanel(){
  const panel=document.createElement("div");panel.className="panel";
  const title=document.createElement("h2");title.textContent="Greeting library ("+state.prompts.length+"/60)";
  const form=document.createElement("form");form.className="fieldgrid";
  const nameLabel=document.createElement("label");nameLabel.textContent="Greeting name";
  const name=document.createElement("input");name.required=true;name.maxLength=60;nameLabel.append(name);
  const fileLabel=document.createElement("label");fileLabel.textContent="PCM WAV file";
  const file=document.createElement("input");file.type="file";file.accept=".wav,audio/wav,audio/x-wav";fileLabel.append(file);
  const player=document.createElement("audio");player.controls=true;player.hidden=true;player.className="full";
  const status=document.createElement("p");status.className="small full";status.setAttribute("role","status");
  const submit=document.createElement("button");submit.type="submit";submit.textContent="Upload greeting";
  const info=document.createElement("p");info.className="small full";info.textContent="Upload mono 8 kHz, 16-bit PCM WAV or record up to 60 seconds in your browser. Or generate a local synthetic voice preview from plain text. Review before uploading. Unused greetings may be removed; current and recovery-point references are protected.";
  let recording=null, recorded=null, previewUrl=null, generation=0,speechBusy=false;
  function clearPreview(){
    player.pause();player.removeAttribute("src");player.load();player.hidden=true;
    if(previewUrl)URL.revokeObjectURL(previewUrl);previewUrl=null;
  }
  function preview(blob){
    clearPreview();previewUrl=URL.createObjectURL(blob);player.src=previewUrl;player.hidden=false;
  }
  function stop(){
    if(recording?.recorder.state==="recording")recording.recorder.stop();
  }
  const record=button("Record greeting",async()=>{
    if(recording||busy||speechBusy)return;
    if(!navigator.mediaDevices?.getUserMedia||!window.MediaRecorder||!window.OfflineAudioContext||!window.AudioContext){
      status.textContent="Microphone recording is not available in this browser. Upload a WAV file instead.";return;
    }
    const attempt=++generation;
    record.disabled=true;submit.disabled=true;file.disabled=true;status.textContent="Waiting for microphone permission…";
    let stream;
    try{
      stream=await navigator.mediaDevices.getUserMedia({audio:{channelCount:1},video:false});
      if(attempt!==generation){stream.getTracks().forEach(t=>t.stop());return;}
      const recorder=new MediaRecorder(stream), chunks=[];
      const session={recorder,stream,timer:null,total:0};
      recording=session;recorded=null;file.value="";clearPreview();
      recorder.ondataavailable=e=>{
        session.total+=e.data.size;
        if(session.total>8*1024*1024){session.failed=true;stop();return;}
        if(e.data.size)chunks.push(e.data);
      };
      recorder.onerror=()=>{session.failed=true;stop();};
      recorder.onstop=async()=>{
        clearTimeout(session.timer);stream.getTracks().forEach(t=>t.stop());
        if(recording!==session||attempt!==generation)return;
        stopButton.disabled=true;status.textContent="Converting recording to 8 kHz mono WAV…";
        try{
          if(session.failed||!chunks.length)throw Error("Recording unavailable or too large.");
          const blob=new Blob(chunks,{type:recorder.mimeType});
          const wav=await recordingToGreetingWav(blob);
          if(recording!==session||attempt!==generation)return;
          recorded=wav;preview(wav);status.textContent="Recording ready. Listen, enter a name and upload when ready.";
        }catch(e){if(attempt===generation)status.textContent="Could not convert microphone audio. Upload a compatible WAV instead.";}
        finally{if(recording===session){recording=null;record.disabled=false;submit.disabled=false;file.disabled=false;}}
      };
      recorder.start(1000);stopButton.disabled=false;
      session.timer=setTimeout(stop,59000);status.textContent="Recording… stops automatically after 59 seconds.";
    }catch(e){
      stream?.getTracks().forEach(t=>t.stop());
      if(attempt===generation){recording=null;record.disabled=false;submit.disabled=false;file.disabled=false;stopButton.disabled=true;status.textContent="Microphone unavailable or permission denied.";}
    }
  });
  const stopButton=button("Stop recording",stop);stopButton.disabled=true;
  greetingCleanup=()=>{
    generation++;const old=recording;recording=null;recorded=null;speechBusy=false;generateSpeech.disabled=false;script.value="";
    if(old){clearTimeout(old.timer);if(old.recorder.state==="recording")old.recorder.stop();old.stream.getTracks().forEach(t=>t.stop());}
    clearPreview();record.disabled=false;submit.disabled=false;file.disabled=false;stopButton.disabled=true;status.textContent="";
  };
  file.addEventListener("change",()=>{recorded=null;clearPreview();if(file.files[0])preview(file.files[0]);});
  const actions=document.createElement("div");actions.className="form-actions full";actions.append(record,stopButton,submit);
  const scriptLabel=document.createElement("label");scriptLabel.className="full";scriptLabel.textContent="Text-to-speech greeting (up to 400 characters)";
  const script=document.createElement("textarea");script.rows=3;script.maxLength=400;script.placeholder="Thank you for calling. Press one for administration.";scriptLabel.append(script);
  const voiceLabel=document.createElement("label");voiceLabel.textContent="Synthetic voice";
  const voice=document.createElement("select");
  for(const [value,label] of [["en-us","English (US)"],["en-gb","English (UK)"],["es","Spanish"]]){
    const opt=document.createElement("option");opt.value=value;opt.textContent=label;voice.append(opt);
  }
  voiceLabel.append(voice);
  const generateSpeech=button("Generate speech preview",async()=>{
    if(speechBusy||recording||busy)return;
    if(!script.value.trim()){notice("Enter a greeting script first.",true);return;}
    speechBusy=true;const attempt=++generation,session=token;recorded=null;file.value="";clearPreview();
    generateSpeech.disabled=true;record.disabled=true;submit.disabled=true;file.disabled=true;status.textContent="Generating local voice preview…";
    try{
      const res=await fetch("/api/prompts/speech-preview",{method:"POST",headers:{Authorization:"Bearer "+session,"Content-Type":"application/json"},body:JSON.stringify({text:script.value,voice:voice.value})});
      if(!res.ok)throw Error("Speech preview unavailable. Use short plain text without markup, or upload a WAV.");
      const wav=await res.blob();
      if(attempt!==generation||session!==token||$("auto_attendants").hidden)return;
      recorded=wav;preview(wav);status.textContent="Speech ready. Listen, enter a greeting name and upload when ready.";
    }catch(err){if(attempt===generation&&session===token)status.textContent=err.message;}
    finally{if(attempt===generation){speechBusy=false;generateSpeech.disabled=false;record.disabled=false;submit.disabled=false;file.disabled=false;}}
  });
  form.append(nameLabel,fileLabel,info,scriptLabel,voiceLabel,generateSpeech,actions,status,player);panel.append(title,form);
  function addRow(prompt){
    const row=document.createElement("div");row.className="form-actions";
    const text=document.createElement("span");text.textContent=prompt.label+" · "+prompt.seconds.toFixed(1)+" s";
    row.append(text,button("Preview",async()=>{
      const at=generation;
      try{
        const r=await fetch("/api/prompts/"+encodeURIComponent(prompt.id),{headers:{Authorization:"Bearer "+token}});
        if(!r.ok)throw Error("Greeting preview unavailable.");
        const wav=await r.blob();if(generation!==at||$("auto_attendants").hidden)return;
        recorded=null;file.value="";preview(wav);status.textContent="Preview: "+prompt.label;
      }catch(e){notice(e.message,true);}
    }),button("Remove",async()=>{
      if(busy||recording||!confirm("Remove "+prompt.label+"? References in the current or previous draft prevent deletion."))return;
      setBusy(true);
      try{
        const result=await request("/api/prompts/remove","POST",{identifier:prompt.id,revision:state.revision});
        state.prompts=result.prompts;renderFeatures(state.config);
        notice(result.file_removed?"Greeting removed from the library.":"Greeting removed from the library; file cleanup was not confirmed.");
      }catch(e){notice(e.message,true);}finally{setBusy(false);}
    },"danger"));
    return row;
  }
  for(const p of state.prompts)panel.append(addRow(p));
  form.addEventListener("submit",async event=>{
    event.preventDefault();if(busy||recording||speechBusy)return;
    const selected=recorded||file.files[0];if(!selected){notice("Generate, record or select a WAV file first.",true);return;}
    if(selected.size>1100000){notice("WAV file exceeds the maximum upload size.",true);return;}
    setBusy(true);
    try{
      const bytes=new Uint8Array(await selected.arrayBuffer());
      let binary="";for(let at=0;at<bytes.length;at+=8192)binary+=String.fromCharCode(...bytes.subarray(at,at+8192));
      const result=await request("/api/prompts","POST",{label:name.value,data:btoa(binary)});
      state.prompts=result.prompts;renderFeatures(state.config);
      notice("Greeting uploaded. Select it in your auto attendant, save and generate a snapshot.");
    }catch(err){notice(err.message,true);}finally{setBusy(false);}
  });
  return panel;
}

function syncAccountRole(){
  const f=$("account-form").elements;
  const user=f.role.value==="user";
  $("account-extension-label").hidden=!user;f.extension.required=user;f.extension.disabled=!user;
}
function extensionSelect(select,extensions,placeholder){
  select.replaceChildren();
  const none=document.createElement("option");none.value="";none.textContent=placeholder;select.append(none);
  for(const e of extensions){const option=document.createElement("option");option.value=e.number;option.textContent=e.number+" — "+e.name;select.append(option);}
}
function resetAccount(){
  editingAccount=null;$("account-form").reset();
  $("account-form").elements.username.readOnly=false;
  $("account-form").elements.password.required=true;
  $("account-title").textContent="Create account";syncAccountRole();
}
function editAccount(account){
  editingAccount=account.username;
  set("account-form",{...account,password:""});
  const f=$("account-form").elements;f.enabled.checked=!!account.enabled;f.username.readOnly=true;f.password.required=false;
  $("account-title").textContent="Edit "+account.username+" (leave password blank to keep it)";syncAccountRole();
}
async function loadOIDCBindings(accountRows){
  const panel=$("oidc-bindings-panel");
  panel.hidden=true;$("oidc-bindings-table").replaceChildren();
  if(!identity?.recovery||!oidcEnabled)return;
  const result=await request("/api/oidc/bindings");
  if(!identity?.recovery||$("accounts").hidden)return;
  $("oidc-issuer").textContent="Configured issuer: "+result.issuer;
  const select=$("oidc-binding-form").elements.username;
  select.replaceChildren(new Option("Select account",""),...accountRows.filter(a=>a.enabled&&a.mfa).map(a=>new Option(a.username+" · "+a.role,a.username)));
  table("oidc-bindings-table",["Account","Provider subject","Role","Action"],result.bindings.map(b=>[
    b.username,b.subject,b.role,[button("Revoke",async()=>{
      if(!confirm("Revoke centralized sign-in and current sessions for "+b.username+"?"))return;
      try{await request("/api/oidc/bindings/revoke","POST",{username:b.username});await loadAccounts();notice("Identity mapping revoked.");}
      catch(e){notice(e.message,true);}
    },"danger")]]));
  panel.hidden=false;
}
$("oidc-binding-form").addEventListener("submit",async e=>{
  e.preventDefault();if(busy||!identity?.recovery)return;
  if(!confirm("Bind this exact identity-provider subject to the selected named account and revoke its sessions?"))return;
  setBusy(true);
  try{await request("/api/oidc/bindings","POST",data("oidc-binding-form"));$("oidc-binding-form").reset();await loadAccounts();notice("Identity mapping saved.");}
  catch(e){notice(e.message,true);}finally{setBusy(false);}
});
async function loadAccounts(){
  try{
    state=await request("/api/state");
    const result=await request("/api/accounts");
    extensionSelect($("account-form").elements.extension,state.config.extensions,"Select extension");
    table("accounts-table",["Username","Name","Department","Role","Extension","Enabled","MFA","Actions"],result.accounts.map(a=>{
      const actions=[button("Edit",()=>editAccount(a))];
      if(identity.recovery&&a.mfa)actions.push(button("Reset MFA",async()=>{if(!confirm("Reset the authenticator and revoke sessions for "+a.username+"?"))return;try{await request("/api/accounts/reset-mfa","POST",{username:a.username});await loadAccounts();notice("MFA reset.");}catch(e){notice(e.message,true);}},"danger"));
      return [a.username,a.display_name,a.department||"—",a.role,a.extension||"—",a.enabled?"Yes":"No",a.mfa?"Enabled":"Off",actions];
    }));
    resetAccount();await loadOIDCBindings(result.accounts);
  }catch(e){notice(e.message,true);}
}
$("refresh-accounts").addEventListener("click",loadAccounts);
$("account-clear").addEventListener("click",resetAccount);
$("account-form").elements.role.addEventListener("change",syncAccountRole);
$("account-form").addEventListener("submit",async ev=>{
  ev.preventDefault();if(busy)return;setBusy(true);
  try{
    const a=data("account-form");
    a.enabled=$("account-form").elements.enabled.checked;if(a.role!=="user")a.extension="";
    if(!a.password&&!editingAccount)throw Error("A new account requires a password.");
    if(editingAccount&&!confirm("Save changes and revoke this account’s existing sessions?"))return;
    await request("/api/accounts","POST",{account:a,create:!editingAccount});
    if(a.username===identity.username){alert("Account updated. Sign in again.");location.reload();return;}
    await loadAccounts();notice("Account saved.");
  }catch(e){notice(e.message,true);}finally{setBusy(false);}
});
let voicePreviewUrl=null, voiceRequest=0;
function clearVoicePreview(){
  voiceRequest++;
  const player=$("visual-voicemail-audio");player.pause();player.removeAttribute("src");player.load();player.hidden=true;
  if(voicePreviewUrl)URL.revokeObjectURL(voicePreviewUrl);voicePreviewUrl=null;
}
async function loadVisualVoicemail(enabled){
  clearVoicePreview();const status=$("visual-voicemail-status");
  table("visual-voicemail-list",["Received","Caller","Duration","Folder","Actions"],[]);
  if(!enabled){status.textContent="Web voicemail is disabled for this extension.";return;}
  const attempt=voiceRequest;
  try{
    const data=await request("/api/portal/voicemail");
    if(attempt!==voiceRequest||$("portal").hidden)return;
    status.textContent=data.status==="recent"?data.messages.length+" recent messages · "+(data.can_manage?"message management enabled":"read-only"):data.status==="stale"?"Voicemail preview is stale. Refresh later.":"Waiting for voicemail preview sync.";
    table("visual-voicemail-list",["Received","Caller","Duration","Folder","Actions"],data.messages.map(m=>[
      new Date(m.received*1000).toLocaleString(),m.caller,m.duration+" s",m.folder,[button("Listen",async()=>{
        clearVoicePreview();const at=voiceRequest;
        try{
          const r=await fetch("/api/portal/voicemail/"+encodeURIComponent(m.id),{headers:{Authorization:"Bearer "+token}});
          if(!r.ok)throw Error("Voicemail preview no longer available.");
          const blob=await r.blob();if(at!==voiceRequest||$("portal").hidden)return;
          voicePreviewUrl=URL.createObjectURL(blob);const player=$("visual-voicemail-audio");player.src=voicePreviewUrl;player.hidden=false;status.textContent="Message from "+m.caller+" · press play";
        }catch(e){notice(e.message,true);}
      }),...(data.can_manage&&m.manageable&&!voiceActionBusy?[
        button(m.folder==="INBOX"?"Mark read":"Mark unread",()=>changeVoicemail(m,m.folder==="INBOX"?"read":"unread")),
        button("Delete",()=>changeVoicemail(m,"delete"),"danger")]:[])]
    ]));
  }catch(e){status.textContent=e.message;}
}
let voiceActionBusy=false;
async function changeVoicemail(message,action){
  if(voiceActionBusy)return;
  if(action==="delete"&&!confirm("Permanently delete this voicemail from the original mailbox?"))return;
  voiceActionBusy=true;clearVoicePreview();
  try{
    await loadVisualVoicemail(true);
    const change=await request("/api/portal/voicemail/actions","POST",{identifier:message.id,action});
    let result="submitted";
    for(let i=0;i<12;i++){
      await new Promise(r=>setTimeout(r,2500));
      result=(await request("/api/portal/voicemail/actions/"+change.id)).status;
      if(!["submitted","processing"].includes(result))break;
    }
    notice("Mailbox operation: "+result+". The preview may take up to 20 seconds to refresh. Verify before retrying.",result!=="verified");
  }catch(err){notice(err.message,true);}
  finally{voiceActionBusy=false;if(!$("portal").hidden&&portalPane==="voicemail")await loadVisualVoicemail(true);}
}
function availabilityLabel(value){
  if(!value||value.expires<=Date.now()/1000)return "—";
  const label={available:"Available",away:"Away",busy:"Busy",meeting:"In a meeting"}[value.status];
  return label?label+" until "+new Date(value.expires*1000).toLocaleTimeString([],{hour:"numeric",minute:"2-digit"}):"—";
}
let availabilityBusy=false;
function renderAvailability(){
  $("availability-status").textContent=portal?.my_availability?availabilityLabel(portal.my_availability):"No declared status";
  $("save-availability").disabled=availabilityBusy||!portal?.extension?.share_presence;
}
async function updateAvailability(body){
  if(availabilityBusy||!portal)return;
  availabilityBusy=true;const session=token;renderAvailability();
  try{
    const r=await request("/api/portal/availability","PUT",body);
    if(session!==token||$("portal").hidden)return;
    portal.my_availability=r.availability;
    const mine=portal.directory.find(x=>x.number===portal.extension.number);
    if(mine)mine.declared_availability=r.availability;
    renderDirectory();
  }catch(err){if(session===token&&!$("portal").hidden)notice(err.message,true);}
  finally{availabilityBusy=false;if(session===token&&!$("portal").hidden)renderAvailability();}
}
$("availability-form").addEventListener("submit",e=>{
  e.preventDefault();const fields=data("availability-form");
  updateAvailability({status:fields.status,minutes:Number(fields.minutes)});
});
$("clear-availability").addEventListener("click",()=>updateAvailability({status:"clear"}));
let calendarPresenceEpoch=0,calendarPresenceTimer=null,calendarPresenceState=null,calendarPresenceBusy=false;
function hideCalendarPresenceSecret(){
  if(calendarPresenceTimer!==null)clearTimeout(calendarPresenceTimer);
  calendarPresenceTimer=null;
  $("calendar-presence-secret").value="";
  $("calendar-presence-secret-panel").hidden=true;
}
function clearCalendarPresence(){
  stopCalendarDirectory();
  calendarPresenceEpoch++;calendarPresenceState=null;calendarPresenceBusy=false;hideCalendarPresenceSecret();
  $("calendar-presence-consent").disabled=false;
  $("calendar-presence-consent").checked=false;
  $("calendar-presence-status").textContent="";
  $("calendar-presence-panel").hidden=true;
}
function renderCalendarPresenceStatus(r){
  calendarPresenceState=r;
  $("calendar-presence-panel").hidden=false;
  $("calendar-presence-status").textContent=!r.eligible?"Enable saved directory presence sharing first.":r.connected?
    "Connector active until "+new Date(r.token_expires*1000).toLocaleString()+" · "+(r.status==="busy"?"Calendar busy":r.status==="free"?"Calendar free":"No fresh calendar signal"):
    "No active calendar connector.";
  $("calendar-presence-issue").disabled=!r.eligible||!$("calendar-presence-consent").checked;
  $("calendar-presence-revoke").disabled=!r.connected;
}
async function openCalendarPresence(){
  clearCalendarPresence();
  if(!portal?.calendar_presence_enabled||$("portal").hidden||portalPane!=="people")return;
  const epoch=calendarPresenceEpoch,session=token;
  startCalendarDirectory();
  $("calendar-presence-panel").hidden=false;
  $("calendar-presence-issue").disabled=true;$("calendar-presence-revoke").disabled=true;
  try{
    const r=await request("/api/portal/calendar-presence");
    if(epoch===calendarPresenceEpoch&&session===token&&!$("portal").hidden)renderCalendarPresenceStatus(r);
  }catch(err){if(epoch===calendarPresenceEpoch&&session===token&&!$("portal").hidden)$("calendar-presence-status").textContent=err.message;}
}
async function changeCalendarPresence(issue){
  if(calendarPresenceBusy||!calendarPresenceState||$("portal").hidden)return;
  if(issue&&(!$("calendar-presence-consent").checked||!calendarPresenceState.eligible))return;
  const epoch=++calendarPresenceEpoch,session=token;
  calendarPresenceBusy=true;$("calendar-presence-consent").disabled=true;
  hideCalendarPresenceSecret();
  $("calendar-presence-issue").disabled=true;$("calendar-presence-revoke").disabled=true;
  try{
    const r=await request("/api/portal/calendar-presence/"+(issue?"issue":"revoke"),"POST",issue?{confirmed:true}:{});
    if(epoch!==calendarPresenceEpoch||session!==token||$("portal").hidden)return;
    const {token:issued,...safe}=r;
    $("calendar-presence-consent").checked=false;renderCalendarPresenceStatus(safe);
    if(issue&&issued){
      $("calendar-presence-secret").value=issued;$("calendar-presence-secret-panel").hidden=false;
      if(document.hidden)hideCalendarPresenceSecret();
      else calendarPresenceTimer=setTimeout(hideCalendarPresenceSecret,120000);
    }
    const mine=portal.directory.find(x=>x.number===portal.extension.number);
    if(mine)mine.calendar_availability=null;
    renderDirectory();startCalendarDirectory();
  }catch(err){
    if(epoch===calendarPresenceEpoch&&session===token&&!$("portal").hidden){
      $("calendar-presence-consent").checked=false;renderCalendarPresenceStatus(calendarPresenceState);
      $("calendar-presence-status").textContent=err.message;
    }
  }finally{if(epoch===calendarPresenceEpoch&&session===token){calendarPresenceBusy=false;$("calendar-presence-consent").disabled=false;}}
}
$("calendar-presence-consent").addEventListener("change",()=>{
  if(calendarPresenceState&&!calendarPresenceBusy)$("calendar-presence-issue").disabled=!calendarPresenceState.eligible||!$("calendar-presence-consent").checked;
});
$("calendar-presence-issue").addEventListener("click",()=>changeCalendarPresence(true));
$("calendar-presence-revoke").addEventListener("click",()=>changeCalendarPresence(false));
$("calendar-presence-hide-secret").addEventListener("click",hideCalendarPresenceSecret);
let calendarDirectoryEpoch=0,calendarDirectoryTimer=null,calendarDirectoryAbort=null;
function stopCalendarDirectory(){
  calendarDirectoryEpoch++;
  if(calendarDirectoryTimer!==null)clearTimeout(calendarDirectoryTimer);
  calendarDirectoryTimer=null;calendarDirectoryAbort?.abort();calendarDirectoryAbort=null;
  setCalendarSignals({});
}
function setCalendarSignals(signals){
  let changed=false;
  if(portal?.directory)for(const entry of portal.directory){
    const next=["busy","free"].includes(signals[entry.number])?signals[entry.number]:null;
    if(entry.calendar_availability!==next){entry.calendar_availability=next;changed=true;}
  }
  if(changed&&portal&&!$("portal").hidden)renderDirectory();
}
function startCalendarDirectory(){
  stopCalendarDirectory();
  if(!portal?.calendar_presence_enabled||$("portal").hidden||document.hidden)return;
  const epoch=calendarDirectoryEpoch,session=token;
  const current=()=>epoch===calendarDirectoryEpoch&&session===token&&!$("portal").hidden&&!document.hidden;
  async function tick(){
    if(!current())return;
    const controller=new AbortController();calendarDirectoryAbort=controller;
    const timeout=setTimeout(()=>controller.abort(),4500);
    try{
      const response=await fetch("/api/portal/calendar-presence/directory",{headers:{Authorization:"Bearer "+session},signal:controller.signal,cache:"no-store"});
      const r=await response.json();
      if(!current())return;
      if(!response.ok||r.revision!==portal.revision)throw Error("Calendar status unavailable");
      setCalendarSignals(r.signals||{});
    }catch(_){if(current())setCalendarSignals({});}
    finally{
      clearTimeout(timeout);if(calendarDirectoryAbort===controller)calendarDirectoryAbort=null;
      if(current())calendarDirectoryTimer=setTimeout(tick,15000);
    }
  }
  void tick();
}
window.addEventListener("pagehide",clearCalendarPresence);
document.addEventListener("visibilitychange",()=>{
  if(document.hidden){hideCalendarPresenceSecret();stopCalendarDirectory();}
  else if(!$("portal").hidden&&token)startCalendarDirectory();
});
let favoriteBusy=false;
function renderDirectory(){
  if(!portal)return;
  const query=$("directory-search").value.trim().toLowerCase(),only=$("directory-favorites-only").checked;
  const labels={idle:"Idle",busy:"Busy",unavailable:"Unavailable",unknown:"Unknown",private:"Private"};
  const rows=portal.directory.filter(x=>(!only||x.favorite)&&(!query||(x.name+" "+x.number).toLowerCase().includes(query)))
    .sort((a,b)=>Number(b.favorite)-Number(a.favorite)||a.name.localeCompare(b.name));
  const browserDial=portal.phone_profile?.transport==="WSS"&&portal.revision===portal.generated_revision&&!!window.PBXWebphone;
  function directoryActions(x){
    if(!browserDial||x.number===portal.extension.number||!(/^[1-9][0-9]{2,3}$/.test(x.number))||/^(911|933|112|999|988)$/.test(x.number))return [];
    const open=button("Open in web phone",()=>showPage("webphone",x.number));
    open.dataset.pbxDial=x.number;return [open];
  }
  table("portal-directory",["Extension","Name","Phone status","Declared availability",...(portal.calendar_presence_enabled?["Calendar"]:[]),"Favorites",...(browserDial?["Web phone"]:[])],rows.map(x=>[
    x.number,x.name,labels[x.presence]||"Unknown",availabilityLabel(x.declared_availability),...(portal.calendar_presence_enabled?[({busy:"Busy",free:"Free"})[x.calendar_availability]||"—"]:[]),x.number===portal.extension.number?[]:[button(x.favorite?"Remove favorite":"Add favorite",async()=>{
      if(favoriteBusy)return;favoriteBusy=true;
      try{
        const result=await request("/api/portal/favorites","PUT",{number:x.number,favorite:!x.favorite});
        for(const row of portal.directory)row.favorite=result.favorites.includes(row.number);
        renderDirectory();
      }catch(err){notice(err.message,true);}finally{favoriteBusy=false;}
    })],...(browserDial?[directoryActions(x)]:[])]));
}
$("directory-search").addEventListener("input",renderDirectory);
$("directory-favorites-only").addEventListener("change",renderDirectory);
$("refresh-directory").addEventListener("click",async()=>{
  try{const result=await request("/api/portal");if($("portal").hidden)return;portal.directory=result.directory;portal.my_availability=result.my_availability;portal.calendar_presence_enabled=result.calendar_presence_enabled;renderDirectory();renderAvailability();void openCalendarPresence();}
  catch(err){notice(err.message,true);}
});
let contacts=[],contactEdit=null,contactsGeneration=0,contactsBusy=false;
function clearContactEdit(){
  contactEdit=null;$("contact-form").reset();$("save-contact").textContent="Add contact";
}
function clearContacts(){
  contactsGeneration++;contacts=[];contactsBusy=false;clearContactEdit();clearPrivateImport();
  $("contact-search").value="";$("contacts-status").textContent="";$("contacts-table").replaceChildren();
}
function renderContacts(){
  const q=$("contact-search").value.trim().toLowerCase();
  const filtered=contacts.filter(x=>(x.name+" "+x.number).toLowerCase().includes(q));
  $("contacts-status").textContent=contacts.length+" / 100 private contacts";
  table("contacts-table",["Name","Phone number","Actions"],filtered.map(x=>[
    x.name,x.number,[button("Edit",()=>{contactEdit=x;set("contact-form",x);$("save-contact").textContent="Save changes";}),
      button("Remove",()=>{if(confirm("Remove this contact?"))changeContact("/api/portal/contacts/remove","POST",{identifier:x.identifier,version:x.version});},"danger")]
  ]));
}
async function loadContacts(){
  const generation=++contactsGeneration,session=token;
  try{
    const r=await request("/api/portal/contacts");
    if(generation!==contactsGeneration||session!==token||$("portal").hidden)return;
    contacts=r.contacts;renderContacts();
  }catch(err){if(generation===contactsGeneration&&session===token&&!$("portal").hidden){contacts=[];$("contacts-table").replaceChildren();$("contacts-status").textContent=err.message;}}
}
async function changeContact(path,method,body){
  if(contactsBusy)return;
  contactsBusy=true;invalidatePrivateImport();const generation=++contactsGeneration,session=token;
  try{
    const r=await request(path,method,body);
    if(generation!==contactsGeneration||session!==token||$("portal").hidden)return;
    contacts=r.contacts;clearContactEdit();invalidatePrivateImport();renderContacts();
  }catch(err){if(generation===contactsGeneration&&session===token&&!$("portal").hidden)notice(err.message,true);}
  finally{contactsBusy=false;}
}
$("contact-search").addEventListener("input",renderContacts);
$("refresh-contacts").addEventListener("click",()=>{if(!contactsBusy){clearContactEdit();invalidatePrivateImport();loadContacts();}});
$("clear-contact").addEventListener("click",clearContactEdit);
$("contact-form").addEventListener("submit",event=>{
  event.preventDefault();
  changeContact("/api/portal/contacts","PUT",{...data("contact-form"),identifier:contactEdit?.identifier||"",version:contactEdit?.version||0});
});

let privateImportSeq=0,privateImportPlan=null,privateImportBusy=false,privateImportFlight=0;
function invalidatePrivateImport(){
  privateImportSeq++;privateImportPlan=null;$("private-import-apply").disabled=true;
  $("private-import-results").replaceChildren();$("private-import-status").textContent="";
}
function clearPrivateImport(){
  invalidatePrivateImport();privateImportFlight++;$("private-import-form").reset();
  privateImportBusy=false;$("private-import-preview").disabled=false;
}
function privateImportInput(){
  return {csv_text:$("private-import-text").value,mode:$("private-import-mode").value};
}
function privateImportActive(seq,session){
  return seq===privateImportSeq&&session===token&&!document.hidden&&!$("portal").hidden&&identity?.role==="user";
}
$("private-import-text").addEventListener("input",invalidatePrivateImport);
$("private-import-mode").addEventListener("change",invalidatePrivateImport);
$("private-import-clear").addEventListener("click",clearPrivateImport);
$("private-import-file").addEventListener("change",async()=>{
  invalidatePrivateImport();$("private-import-text").value="";
  const file=$("private-import-file").files[0],seq=privateImportSeq,session=token;
  if(!file)return;
  if(file.size>65536){$("private-import-status").textContent="Choose a CSV no larger than 64 KiB.";return;}
  try{
    const value=new TextDecoder("utf-8",{fatal:true}).decode(await file.arrayBuffer());
    if(privateImportActive(seq,session))$("private-import-text").value=value;
  }catch{if(privateImportActive(seq,session))$("private-import-status").textContent="Could not read a valid UTF-8 CSV.";}
});
$("private-import-form").addEventListener("submit",async event=>{
  event.preventDefault();
  if(privateImportBusy||contactsBusy||identity?.role!=="user")return;
  invalidatePrivateImport();const seq=privateImportSeq,session=token,body=privateImportInput(),flight=++privateImportFlight;
  privateImportBusy=true;$("private-import-preview").disabled=true;
  try{
    const plan=await request("/api/portal/contacts/import/preview","POST",body);
    if(!privateImportActive(seq,session))return;
    const c=plan.counts;
    $("private-import-status").textContent=`${c.add} new, ${c.update} updates, ${c.unchanged} unchanged, ${c.conflict} conflicts.${plan.capacity_exceeded?" Private address book capacity exceeded.":""}`;
    table("private-import-results",["Action","Name","Phone number","Current name"],plan.rows.map(r=>[r.action,r.name,r.number,r.current_name||"—"]));
    if(plan.can_apply){privateImportPlan={...body,digest:plan.digest};$("private-import-apply").disabled=false;}
  }catch(err){if(privateImportActive(seq,session))$("private-import-status").textContent=err.message;}
  finally{if(session===token&&flight===privateImportFlight){privateImportBusy=false;$("private-import-preview").disabled=false;}}
});
$("private-import-apply").addEventListener("click",async()=>{
  if(!privateImportPlan||privateImportBusy||contactsBusy||identity?.role!=="user")return;
  if(!confirm("Apply the reviewed CSV to your private address book? Other contacts will remain unchanged."))return;
  const plan=privateImportPlan,seq=privateImportSeq,session=token,gen=++contactsGeneration;
  if(JSON.stringify(privateImportInput())!==JSON.stringify({csv_text:plan.csv_text,mode:plan.mode})){invalidatePrivateImport();return;}
  privateImportBusy=true;contactsBusy=true;$("private-import-apply").disabled=true;$("private-import-preview").disabled=true;
  try{
    const result=await request("/api/portal/contacts/import/apply","POST",{...plan,confirmed:true});
    if(session!==token||gen!==contactsGeneration||$("portal").hidden)return;
    contacts=result.contacts;clearContactEdit();renderContacts();
    if(privateImportActive(seq,session)){
      clearPrivateImport();$("private-import-status").textContent=`Import applied: ${result.counts.add} added, ${result.counts.update} updated.`;
    }
  }catch(err){
    if(privateImportActive(seq,session)){invalidatePrivateImport();$("private-import-status").textContent=err.message+" Preview again before applying.";}
  }finally{
    if(session===token&&gen===contactsGeneration){contactsBusy=false;privateImportBusy=false;$("private-import-preview").disabled=false;}
  }
});
window.addEventListener("pagehide",clearPrivateImport);
document.addEventListener("visibilitychange",()=>{if(document.hidden)clearPrivateImport();});

let fleetEpoch=0,fleetBusy=false,fleetReadBusy=false,fleetTimer=null,fleetSecretTimer=null,fleetEdit=null,fleetSecretEpoch=0;
function clearFleetSecret(){
  fleetSecretEpoch++;
  if(fleetSecretTimer!==null){clearTimeout(fleetSecretTimer);fleetSecretTimer=null;}
  $("fleet-secret").value="";$("fleet-secret").type="password";$("fleet-secret-expiry").textContent="";
  $("fleet-secret-panel").hidden=true;$("fleet-reveal").textContent="Reveal credential";
}
function resetFleetEdit(){
  fleetEdit=null;$("fleet-form").reset();$("fleet-form-title").textContent="Enroll a branch gateway";
  $("fleet-submit").textContent="Enroll and issue credential";
}
function stopFleetPoll(){
  if(fleetTimer!==null){clearInterval(fleetTimer);fleetTimer=null;}
}
function clearFleet(){
  fleetEpoch++;fleetBusy=false;fleetReadBusy=false;stopFleetPoll();clearFleetSecret();resetFleetEdit();
  $("fleet-table").replaceChildren();$("fleet-status").textContent="";$("fleet-editor").hidden=true;
  $("fleet-submit").disabled=false;clearDelivery();
}
function clearDelivery(){
  $("delivery-panel").hidden=true;$("delivery-table").replaceChildren();$("delivery-status").textContent="";
}
function fleetActive(epoch,session){
  return epoch===fleetEpoch&&session===token&&!document.hidden&&!$("branch_fleet").hidden;
}
function openFleet(){
  clearFleet();void loadFleet();if(!document.hidden)fleetTimer=setInterval(()=>{if(!document.hidden)void loadFleet();},30000);
}
function deploymentLabel(site){
  return site.deployment?site.deployment.snapshot+" · generation "+site.deployment.generation:"—";
}
function renderFleet(data){
  const admin=identity?.role==="admin";
  $("fleet-editor").hidden=!data.enabled||!admin;
  if(!data.enabled){$("fleet-status").textContent="Branch fleet is disabled. Enable the private HTTPS host setting."; $("fleet-table").replaceChildren();return;}
  $("fleet-status").textContent=data.sites.length+" / 50 sites · reports expire after "+data.fresh_seconds+" seconds";
  const status={healthy:"Healthy",degraded:"Degraded",unavailable:"Observation unavailable",waiting:"Waiting for report",stale:"Stale",revoked:"Credential revoked",expired:"Credential expired"};
  function edit(site){
    if(fleetBusy)return;clearFleetSecret();fleetEdit=site;set("fleet-form",site);
    $("fleet-form-title").textContent="Edit / rotate "+site.name;$("fleet-submit").textContent="Rotate credential";
  }
  table("fleet-table",["Site","Status","Upstream / expected","Desks / expected","Calls / channels","Reported startup","Last report","Credential expires",...(admin?["Actions"]:[])],data.sites.map(site=>[
    site.name,status[site.status]||"Unknown",site.upstream_registered===null?"—":site.upstream_registered+" / "+site.expected_phones,
    site.desk_contacts===null?"—":site.desk_contacts+" / "+site.expected_phones,
    site.active_calls===null?"—":site.active_calls+" / "+site.active_channels,
    deploymentLabel(site),
    site.last_seen===null?"—":new Date(site.last_seen*1000).toLocaleString(),
    site.credential_expires===null?"—":new Date(site.credential_expires*1000).toLocaleString(),
    ...(admin?[[button("Edit / rotate",()=>edit(site)),button("Revoke",()=>fleetAction(site,"revoke"),"danger"),button("Remove",()=>fleetAction(site,"remove"),"danger")]]:[])
  ]));
}
function renderDelivery(data){
  clearDelivery();
  if(identity?.role!=="admin"||!data.enabled)return;
  $("delivery-panel").hidden=false;
  $("delivery-status").textContent="Encrypted packages only. Startup evidence is branch-reported, not centrally attested. Local approval and engine recreation remain separate.";
  table("delivery-table",["Site","Retrieval grant","Package","Expires","Delivery revision","Reported startup","Package match","Actions"],data.sites.map(site=>[
    site.name,site.status==="active"?"Active":"Unavailable",
    site.package||"—",site.package_expires?new Date(site.package_expires*1000).toLocaleString():"—",
    String(site.revision),deploymentLabel(site),site.package&&site.deployment?(site.package===site.deployment.snapshot?"Matches active package":"Different snapshot"):"—",site.status==="active"?[
      ...(site.package?[button("Withdraw",()=>deliveryAction(site,"withdraw"),"danger")]:[]),
      button("Revoke retrieval",()=>deliveryAction(site,"revoke"),"danger")
    ]:"—"
  ]));
}
async function deliveryAction(site,action){
  if(fleetBusy||identity?.role!=="admin"||!["withdraw","revoke"].includes(action))return;
  if(!confirm((action==="revoke"?"Revoke future package retrieval for ":"Withdraw the available package for ")+site.name+"? This does not roll back any locally staged or applied configuration."))return;
  fleetBusy=true;fleetReadBusy=false;clearFleetSecret();const epoch=++fleetEpoch,session=token;
  $("fleet-submit").disabled=true;
  try{
    await request("/api/branch-delivery/"+action,"POST",{identifier:site.identifier,site_version:site.site_version,revision:site.revision,confirmed:true});
    if(fleetActive(epoch,session))notice(action==="revoke"?"Delivery grant revoked.":"Available package withdrawn.");
  }catch(err){if(fleetActive(epoch,session))notice(err.message,true);}
  finally{if(epoch===fleetEpoch&&session===token){fleetBusy=false;$("fleet-submit").disabled=false;void loadFleet();}}
}
async function loadFleet(){
  if(fleetBusy||fleetReadBusy||document.hidden||$("branch_fleet").hidden)return;
  fleetReadBusy=true;const epoch=fleetEpoch,session=token;
  try{
    const data=await request("/api/branch-fleet");
    if(fleetActive(epoch,session)&&!fleetBusy)renderFleet(data);
    if(fleetActive(epoch,session)&&!fleetBusy&&identity?.role==="admin"&&data.enabled){
      try{
        const delivery=await request("/api/branch-delivery");
        if(fleetActive(epoch,session)&&!fleetBusy)renderDelivery(delivery);
      }catch{
        if(fleetActive(epoch,session)&&!fleetBusy){clearDelivery();$("delivery-panel").hidden=false;$("delivery-status").textContent="Delivery status unavailable.";}
      }
    }else if(fleetActive(epoch,session))clearDelivery();
  }catch(err){
    if(fleetActive(epoch,session)){
      $("fleet-table").replaceChildren();$("fleet-editor").hidden=true;clearFleetSecret();clearDelivery();
      $("fleet-status").textContent=err.message;
    }
  }finally{if(epoch===fleetEpoch&&session===token)fleetReadBusy=false;}
}
async function fleetAction(site,action){
  if(fleetBusy||identity?.role!=="admin"||!confirm((action==="remove"?"Remove ":"Revoke reporting for ")+site.name+"? This immediately invalidates the branch credential."))return;
  fleetBusy=true;clearFleetSecret();const epoch=++fleetEpoch,session=token;fleetReadBusy=false;
  $("fleet-submit").disabled=true;
  try{
    await request("/api/branch-fleet/"+action,"POST",{identifier:site.identifier,version:site.version,confirmed:true});
    if(fleetActive(epoch,session)){resetFleetEdit();notice("Branch credential "+(action==="remove"?"removed.":"revoked."));}
  }catch(err){if(fleetActive(epoch,session))notice(err.message,true);}
  finally{if(epoch===fleetEpoch&&session===token){fleetBusy=false;$("fleet-submit").disabled=false;void loadFleet();}}
}
$("fleet-form").addEventListener("submit",async event=>{
  event.preventDefault();
  if(fleetBusy||identity?.role!=="admin"||!confirm(fleetEdit?"Rotate this branch's reporting credential? The previous credential will stop working.":"Enroll this branch and generate a reporting credential?"))return;
  const values=data("fleet-form"),body={identifier:fleetEdit?.identifier||"",version:fleetEdit?.version||0,
    name:values.name,expected_phones:Number(values.expected_phones),confirmed:true};
  clearFleetSecret();fleetBusy=true;fleetReadBusy=false;const epoch=++fleetEpoch,session=token,secretEpoch=fleetSecretEpoch;$("fleet-submit").disabled=true;
  try{
    const result=await request("/api/branch-fleet/sites","POST",body);
    if(!fleetActive(epoch,session))return;
    resetFleetEdit();
    if(secretEpoch===fleetSecretEpoch&&/^pbxbranch_[A-Za-z0-9_-]{43}$/.test(result.credential)){
      $("fleet-secret").value=result.credential;$("fleet-secret-panel").hidden=false;
      $("fleet-secret-expiry").textContent="Expires "+new Date(result.credential_expires*1000).toLocaleString();
      fleetSecretTimer=setTimeout(clearFleetSecret,90000);
    }
    notice(secretEpoch===fleetSecretEpoch?"Branch enrolled or rotated. Save the one-time credential before leaving this page.":"Branch enrolled or rotated, but the credential was cleared. Rotate it again before configuring the gateway.");
  }catch(err){if(fleetActive(epoch,session))notice(err.message,true);}
  finally{if(epoch===fleetEpoch&&session===token){fleetBusy=false;$("fleet-submit").disabled=false;void loadFleet();}}
});
$("fleet-refresh").addEventListener("click",()=>void loadFleet());
$("fleet-clear-edit").addEventListener("click",()=>{if(!fleetBusy){resetFleetEdit();clearFleetSecret();}});
$("fleet-clear-secret").addEventListener("click",clearFleetSecret);
$("fleet-reveal").addEventListener("click",()=>{
  const secret=$("fleet-secret");if(!secret.value)return;
  secret.type=secret.type==="password"?"text":"password";
  $("fleet-reveal").textContent=secret.type==="text"?"Hide credential":"Reveal credential";
});
document.addEventListener("visibilitychange",()=>{
  if(document.hidden){clearFleetSecret();stopFleetPoll();}
  else if(!$("branch_fleet").hidden&&token){void loadFleet();stopFleetPoll();fleetTimer=setInterval(()=>void loadFleet(),30000);}
});
window.addEventListener("pagehide",clearFleet);

let sharedRows=[],sharedEdit=null,sharedSeq=0,sharedBusy=false;
let sharedImportPlan=null,sharedImportSeq=0,sharedImportBusy=false;
function resetSharedEdit(){
  sharedEdit=null;$("shared-contact-form").reset();$("shared-contact-title").textContent="Add shared contact";
}
function clearSharedContacts(){
  sharedSeq++;sharedRows=[];sharedBusy=false;clearSharedImport();resetSharedEdit();$("save-shared-contact").disabled=false;
  $("shared-contact-search").value="";$("shared-contacts-table").replaceChildren();$("shared-contacts-status").textContent="";
}
function renderSharedContacts(){
  const admin=identity?.role==="admin";
  $("shared-contact-editor").hidden=!admin;
  $("shared-import-panel").hidden=!admin;
  const q=$("shared-contact-search").value.trim().toLowerCase();
  $("shared-contacts-status").textContent=sharedRows.length+" / 500 shared contacts";
  const filtered=sharedRows.filter(x=>(x.name+" "+x.number).toLowerCase().includes(q));
  table("shared-contacts-table",admin?["Name","Phone number","Actions"]:["Name","Phone number"],filtered.map(x=>{
    const row=[x.name,x.number];
    if(admin)row.push([button("Edit",()=>{sharedEdit=x;set("shared-contact-form",x);$("shared-contact-title").textContent="Edit shared contact";}),
      button("Remove",()=>{if(confirm("Remove this contact for all users?"))writeSharedContact("/api/shared-contacts/remove","POST",{identifier:x.identifier,version:x.version});},"danger")]);
    return row;
  }));
}
async function loadSharedContacts(){
  if(sharedBusy)return;
  const seq=++sharedSeq,session=token;
  try{
    const result=await request("/api/shared-contacts");
    if(seq!==sharedSeq||token!==session||$("shared_contacts").hidden)return;
    sharedRows=result.contacts;renderSharedContacts();
  }catch(err){if(seq===sharedSeq&&token===session&&!$("shared_contacts").hidden){sharedRows=[];$("shared-contacts-table").replaceChildren();$("shared-contacts-status").textContent=err.message;}}
}
async function writeSharedContact(path,method,body){
  if(sharedBusy||identity?.role!=="admin")return;
  sharedBusy=true;const seq=++sharedSeq,session=token;
  $("save-shared-contact").disabled=true;
  try{
    const result=await request(path,method,body);
    if(seq!==sharedSeq||token!==session||$("shared_contacts").hidden)return;
    sharedRows=result.contacts;resetSharedEdit();renderSharedContacts();
  }catch(err){if(seq===sharedSeq&&token===session&&!$("shared_contacts").hidden)notice(err.message,true);}
  finally{if(seq===sharedSeq){sharedBusy=false;}$("save-shared-contact").disabled=sharedBusy;}
}
$("shared-contact-search").addEventListener("input",renderSharedContacts);
$("refresh-shared-contacts").addEventListener("click",()=>{if(!sharedBusy){resetSharedEdit();loadSharedContacts();}});
$("clear-shared-contact").addEventListener("click",resetSharedEdit);
$("shared-contact-form").addEventListener("submit",event=>{
  event.preventDefault();
  writeSharedContact("/api/shared-contacts","PUT",{...data("shared-contact-form"),identifier:sharedEdit?.identifier||"",version:sharedEdit?.version||0});
});

function invalidateSharedImport(){
  sharedImportSeq++;sharedImportPlan=null;$("shared-import-apply").disabled=true;
  $("shared-import-results").replaceChildren();$("shared-import-status").textContent="";
}
function clearSharedImport(){
  invalidateSharedImport();$("shared-import-form").reset();sharedImportBusy=false;
  $("shared-import-preview").disabled=false;
}
function sharedImportInput(){
  return {csv_text:$("shared-import-text").value,mode:$("shared-import-mode").value};
}
$("shared-import-text").addEventListener("input",invalidateSharedImport);
$("shared-import-mode").addEventListener("change",invalidateSharedImport);
$("shared-import-clear").addEventListener("click",()=>{if(!sharedImportBusy)clearSharedImport();});
$("shared-import-file").addEventListener("change",async()=>{
  invalidateSharedImport();$("shared-import-text").value="";
  const file=$("shared-import-file").files[0],seq=sharedImportSeq,session=token;
  if(!file)return;
  if(file.size>65536){$("shared-import-status").textContent="Choose a CSV no larger than 64 KiB.";return;}
  try{
    const value=new TextDecoder("utf-8",{fatal:true}).decode(await file.arrayBuffer());
    if(seq===sharedImportSeq&&session===token&&identity?.role==="admin")$("shared-import-text").value=value;
  }catch{if(seq===sharedImportSeq&&session===token)$("shared-import-status").textContent="Could not read a valid UTF-8 CSV.";}
});
$("shared-import-form").addEventListener("submit",async event=>{
  event.preventDefault();
  if(sharedImportBusy||sharedBusy||identity?.role!=="admin")return;
  invalidateSharedImport();const seq=sharedImportSeq,session=token,body=sharedImportInput();
  sharedImportBusy=true;$("shared-import-preview").disabled=true;
  try{
    const plan=await request("/api/shared-contacts/import/preview","POST",body);
    if(seq!==sharedImportSeq||session!==token||$("shared_contacts").hidden)return;
    const c=plan.counts;
    $("shared-import-status").textContent=`${c.add} new, ${c.update} updates, ${c.unchanged} unchanged, ${c.conflict} conflicts.${plan.capacity_exceeded?" Directory capacity exceeded.":""}`;
    table("shared-import-results",["Action","Name","Phone number","Current name"],plan.rows.map(r=>[r.action,r.name,r.number,r.current_name||"—"]));
    if(plan.can_apply){sharedImportPlan={...body,digest:plan.digest};$("shared-import-apply").disabled=false;}
  }catch(err){if(seq===sharedImportSeq&&session===token)$("shared-import-status").textContent=err.message;}
  finally{if(session===token){sharedImportBusy=false;$("shared-import-preview").disabled=false;}}
});
$("shared-import-apply").addEventListener("click",async()=>{
  if(!sharedImportPlan||sharedImportBusy||sharedBusy||identity?.role!=="admin")return;
  if(!confirm("Apply these approved organization-wide contacts? Existing contacts not in the CSV will stay unchanged."))return;
  const body=sharedImportPlan,seq=sharedImportSeq,session=token;
  if(JSON.stringify(sharedImportInput())!==JSON.stringify({csv_text:body.csv_text,mode:body.mode})){invalidateSharedImport();return;}
  sharedImportBusy=true;sharedBusy=true;
  $("shared-import-apply").disabled=true;$("shared-import-preview").disabled=true;
  try{
    const result=await request("/api/shared-contacts/import/apply","POST",body);
    if(session!==token||$("shared_contacts").hidden)return;
    sharedRows=result.contacts;resetSharedEdit();renderSharedContacts();
    if(seq===sharedImportSeq){
      clearSharedImport();$("shared-import-status").textContent=`Import applied: ${result.counts.add} added, ${result.counts.update} updated.`;
    }
  }catch(err){
    if(seq===sharedImportSeq&&session===token){
      invalidateSharedImport();$("shared-import-status").textContent=err.message+" Preview again before applying.";
    }
  }finally{if(session===token){sharedBusy=false;sharedImportBusy=false;$("shared-import-preview").disabled=false;}}
});

let portalPane="people";
function showPortalPane(name){
  if($("portal").hidden||!["people","contacts","voicemail","meetings","queues","settings"].includes(name))return;
  if(name!==portalPane){
    if(portalPane==="contacts"&&(privateImportBusy||contactsBusy)){notice("Wait for the contact operation to finish.",true);return;}
    if(portalPane==="people")clearCalendarPresence();
    if(portalPane==="contacts")clearPrivateImport();
    if(portalPane==="voicemail")clearVoicePreview();
    if(portalPane==="meetings")clearCalendarBusy();
  }
  portalPane=name;
  document.querySelectorAll("[data-portal-pane]").forEach(el=>el.hidden=el.dataset.portalPane!==name);
  document.querySelectorAll("[data-portal-view]").forEach(el=>el.setAttribute("aria-pressed",String(el.dataset.portalView===name)));
  if(name==="voicemail"&&portal)void loadVisualVoicemail(portal.web_voicemail);
  if(name==="people"&&portal)void openCalendarPresence();
}
document.querySelectorAll("[data-portal-view]").forEach(el=>el.addEventListener("click",()=>showPortalPane(el.dataset.portalView)));
let portalLoadEpoch=0;
async function loadPortal(){
  const epoch=++portalLoadEpoch,session=token;
  clearCalendarBusy();
  void loadContacts();
  try{
    const result=await request("/api/portal");
    if(epoch!==portalLoadEpoch||session!==token||$("portal").hidden)return;
    portal=result;
    const e=portal.extension;
    $("portal-title").textContent=e.name+" · Extension "+e.number;
    $("portal-status").textContent=portal.generated_revision===portal.revision?"Draft generated; engine application not verified.":"Preferences pending administrator deployment.";
    extensionSelect($("portal-form").elements.forward_to,portal.directory.filter(x=>x.number!==e.number),"No forwarding");
    set("portal-form",e);$("portal-form").elements.do_not_disturb.checked=e.do_not_disturb;$("portal-form").elements.share_presence.checked=e.share_presence;$("portal-form").elements.share_blf.checked=e.share_blf;
    $("portal-blf-panel").hidden=!portal.blf_targets?.length;table("portal-blf",["Extension","Name","Saved sharing"],(portal.blf_targets||[]).map(n=>[n.number,n.name,n.share_blf?"Allowed":"Not shared"]));
    renderDirectory();renderAvailability();void openCalendarPresence();
    $("portal-supervision-panel").hidden=!portal.supervision_codes.length;
    table("portal-supervision",["Queue","Agent","Listen","Whisper","Join"],portal.supervision_codes.map(x=>[x.queue+" — "+x.queue_name,x.agent+" — "+x.agent_name,x.listen_code,x.whisper_code||"—",x.barge_code||"—"]));
    table("portal-queues",["Queue","Log in","Log out","Pause","Resume"],portal.queue_controls.map(x=>[x.number+" — "+x.name,x.login_code||"—",x.logout_code||"—",x.pause_code||"—",x.resume_code||"—"]));
    $("portal-bookings-panel").hidden=!portal.conference_bookings.length;
    $("portal-no-meetings").hidden=!!portal.conference_bookings.length;
    table("portal-bookings",["Room","Opens","Closes","My role","Schedule"],portal.conference_bookings.slice(0,24).map(r=>[
      r.number+" — "+r.name,new Date(r.start*1000).toLocaleString(),new Date(r.end*1000).toLocaleString(),r.role,r.conflict?"Overlapping booking":"—"
    ]));
    $("portal-recording-panel").hidden=!portal.recording_targets.length;
    table("portal-recording-codes",["Destination","Recording code"],portal.recording_targets.map(x=>[x.number+" — "+x.name,x.code]));
    table("portal-profile",["Setting","Value"],profileRows(portal.phone_profile));
    if(portalPane==="voicemail")await loadVisualVoicemail(portal.web_voicemail);
  }catch(e){if(epoch===portalLoadEpoch&&session===token&&!$("portal").hidden)notice(e.message,true);}
}
let calendarBusySeq=0;
function clearCalendarBusy(){
  calendarBusySeq++;$("calendar-busy-file").value="";
  $("calendar-busy-status").textContent="";$("calendar-busy-results").replaceChildren();
}
$("clear-calendar-busy").addEventListener("click",clearCalendarBusy);
$("calendar-busy-file").addEventListener("change",async()=>{
  const file=$("calendar-busy-file").files[0];
  clearCalendarBusy();
  const seq=calendarBusySeq,session=token,bookings=portal?.conference_bookings;
  if(!file)return;
  if(file.size>65536){$("calendar-busy-status").textContent="Select a free/busy snapshot up to 64 KiB.";return;}
  try{
    const source=new TextDecoder("utf-8",{fatal:true}).decode(await file.arrayBuffer());
    if(seq!==calendarBusySeq||session!==token||$("portal").hidden)return;
    if(!window.PBXCalendarBusy||!bookings)throw Error("Refresh your PBX bookings.");
    const parsed=window.PBXCalendarBusy.parse(source);
    const matches=window.PBXCalendarBusy.compare(bookings,parsed);
    $("calendar-busy-status").textContent=`Checked ${parsed.total} periods against ${bookings.length} saved bookings. ${matches.length} booking(s) overlap busy or tentative periods. Only this snapshot was checked.`;
    table("calendar-busy-results",["Room","Opens","Closes","Busy periods","Tentative periods"],matches.map(r=>[
      r.number+" — "+r.name,new Date(r.start*1000).toLocaleString(),new Date(r.end*1000).toLocaleString(),String(r.busy),String(r.tentative)
    ]));
  }catch(e){if(seq===calendarBusySeq&&session===token&&!$("portal").hidden)$("calendar-busy-status").textContent=e.message;}
});
$("download-bookings").addEventListener("click",async()=>{
  const session=token;
  try{
    const r=await fetch("/api/portal/conference-bookings.ics",{headers:{Authorization:"Bearer "+session}});
    if(!r.ok)throw Error("Calendar export unavailable. Refresh the portal.");
    const blob=await r.blob();
    if(session!==token||$("portal").hidden)return;
    const url=URL.createObjectURL(blob),link=document.createElement("a");
    link.href=url;link.download="pbx-conference-bookings.ics";document.body.append(link);link.click();link.remove();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
  }catch(err){if(session===token&&!$("portal").hidden)notice(err.message,true);}
});
$("portal-form").addEventListener("submit",async ev=>{
  ev.preventDefault();if(!portal||busy)return;setBusy(true);
  try{
    const dataValue=data("portal-form");
    dataValue.revision=portal.revision;dataValue.ring_timeout=Number(dataValue.ring_timeout);
    dataValue.do_not_disturb=$("portal-form").elements.do_not_disturb.checked;dataValue.share_presence=$("portal-form").elements.share_presence.checked;dataValue.share_blf=$("portal-form").elements.share_blf.checked;
    if(dataValue.forward_mode==="off")dataValue.forward_to="";
    await request("/api/portal","PUT",dataValue);await loadPortal();notice("Preferences saved to draft; administrator deployment is required.");
  }catch(e){notice(e.message,true);}finally{setBusy(false);}
});
function renderSecurity(){
  $("mfa-status").textContent=identity.mfa_required?"Your account must enroll an authenticator before accessing the PBX. Confirm your password to start.":identity.mfa?"Authenticator MFA enabled.":"Authenticator MFA is not enabled.";
  $("password-panel").hidden=!!identity.mfa_required;
  $("mfa-start").hidden=identity.mfa;$("mfa-pending").hidden=true;$("mfa-key").textContent="";
  $("mfa-start").reset();$("mfa-confirm").reset();$("password-form").reset();
}
async function securityAction(path,body,message){
  if(busy)return;setBusy(true);
  try{await request(path,"POST",body);alert(message);token="";location.reload();}
  catch(e){notice(e.message,true);}finally{setBusy(false);}
}
$("password-form").addEventListener("submit",e=>{e.preventDefault();securityAction("/api/session/password",data("password-form"),"Password changed. Sign in again.");});
$("mfa-start").addEventListener("submit",async e=>{
  e.preventDefault();if(busy)return;setBusy(true);
  try{const setup=await request("/api/session/mfa/start","POST",data("mfa-start"));$("mfa-start").reset();$("mfa-key").textContent=setup.secret;$("mfa-pending").hidden=false;}
  catch(err){notice(err.message,true);}finally{setBusy(false);}
});
$("mfa-confirm").addEventListener("submit",e=>{e.preventDefault();securityAction("/api/session/mfa/confirm",data("mfa-confirm"),"MFA enabled. Sign in again with your next authenticator code.");});

$("backup-export").addEventListener("submit",async ev=>{
  ev.preventDefault();if(busy)return;setBusy(true);
  try{
    const response=await fetch("/api/backup/export",{method:"POST",headers:{"Authorization":"Bearer "+token,"Content-Type":"application/json"},body:JSON.stringify(data("backup-export"))});
    if(!response.ok){const error=await response.json();throw Error(typeof error.detail==="string"?error.detail:"Backup failed");}
    const url=URL.createObjectURL(await response.blob());
    const anchor=document.createElement("a");anchor.href=url;anchor.download="pbx-configuration-"+new Date().toISOString().slice(0,10)+".pbxbackup";document.body.append(anchor);anchor.click();anchor.remove();
    setTimeout(()=>URL.revokeObjectURL(url),30000);
    $("backup-export").reset();notice("Encrypted backup downloaded. Keep its passphrase separate.");
  }catch(e){notice(e.message,true);}finally{setBusy(false);}
});
$("backup-restore").addEventListener("submit",async ev=>{
  ev.preventDefault();if(busy)return;
  const f=$("backup-restore").elements, file=f.archive.files[0];
  if(!file||file.size>82*1024*1024){notice("Backup is too large or missing.",true);return;}
  setBusy(true);
  try{
    const bytes=new Uint8Array(await file.arrayBuffer());
    let binary="";for(let i=0;i<bytes.length;i+=8192)binary+=String.fromCharCode(...bytes.subarray(i,i+8192));
    const body={revision:state.revision,passphrase:f.passphrase.value,archive:btoa(binary)};
    const preview=await request("/api/backup/preview","POST",body);
    if(!confirm(
      `Verified archive revision ${preview.source_revision} → current draft revision ${preview.target_revision}.\n\n`+
      `Extensions: ${preview.extensions} · Accounts: ${preview.accounts} · Shared contacts: ${preview.shared_contacts} · Greetings: ${preview.greetings}\n\n`+
      "Replace draft, accounts and shared directory, revoke sessions and reset host-specific grants/inventory? "+
      "Call records and recordings are not restored. This does not apply the engine configuration."
    ))return;
    await request("/api/backup/restore","POST",{...body,preview_digest:preview.preview_digest});
    state=await request("/api/state");render();$("backup-restore").reset();notice("Saved draft, named accounts and shared directory recovered. Review credentials, generate and apply only when ready.");
  }catch(e){notice(e.message,true);}finally{setBusy(false);}
});

async function loadBackupSchedule(){
  try{const s=await request("/api/backup/schedule");
    $("backup-schedule-status").textContent=s.enabled?"Status: "+s.status+" · every "+s.interval_hours+" hours · retain "+s.retain+" archives"+(s.last_success?" · last successful archive: "+s.last_success:" · no successful archive yet"):"Disabled";
  }catch(err){$("backup-schedule-status").textContent=err.message;}
}

let inboxSequence=0,inboxBefore=null;
function clearInbox(){
  clearConversation();messagingSequence++;messagingMode="";messagingLines=[];
  $("messaging-form").reset();$("messaging-form").hidden=true;
  inboxSequence++;inboxBefore=null;$("inbox-table").replaceChildren();$("inbox-next").hidden=true;
  $("inbox-filter").reset();$("inbox-filter").hidden=true;$("inbox-status").textContent="Checking inbox…";
}
async function loadInbox(before=null){
  const seq=++inboxSequence,query=new URLSearchParams();
  for(const [key,value] of Object.entries(data("inbox-filter")))if(value.trim())query.set(key,value.trim());
  if(before!==null)query.set("before",String(before));
  try{
    const result=await request("/api/messaging/inbox?"+query);
    if(seq!==inboxSequence||$("messaging").hidden||!identity)return;
    $("inbox-status").textContent=!result.enabled?"Inbound receiver is disabled.":result.ready?"Approved test messages · last 30 days, up to 5,000 retained.":"Inbox receiver is not ready.";
    $("inbox-filter").hidden=!result.enabled;
    table("inbox-table",["Received","From","To","Message","Attachments"],result.messages.map(x=>[
      new Date(x.received).toLocaleString(),x.sender,x.recipient,x.body,String(x.media_count)]));
    inboxBefore=result.next_before;$("inbox-next").hidden=!inboxBefore;
  }catch(err){if(seq===inboxSequence){$("inbox-status").textContent=err.message;$("inbox-table").replaceChildren();$("inbox-next").hidden=true;}}
}
$("inbox-filter").addEventListener("submit",e=>{e.preventDefault();loadInbox();});
$("inbox-next").addEventListener("click",()=>{if(inboxBefore)loadInbox(inboxBefore);});

let conversationSequence=0;
function clearConversation(){
  conversationSequence++;$("conversation-table").replaceChildren();
  $("conversation-status").textContent="";$("conversation-panel").hidden=true;
}
async function loadConversation(){
  const seq=++conversationSequence, fields=$("conversation-filter").elements,peer=fields.peer.value,sender=fields.sender.value;
  $("conversation-table").replaceChildren();$("conversation-status").textContent="Loading history…";
  try{
    const c=await request("/api/messaging/conversation?"+new URLSearchParams({peer,sender}));
    if(seq!==conversationSequence||$("messaging").hidden||!identity)return;
    $("conversation-status").textContent="Approved pair: "+c.sender+" ↔ "+c.peer+
      (c.inbound_ready?"":c.inbound_enabled?" · Inbound receiver not ready":" · Inbound receiver disabled")+
      (c.inbound_truncated||c.outbound_truncated?" · Older retained records omitted":"");
    table("conversation-table",["Time","Direction","Mode","Status","Message","Attachments"],c.messages.map(x=>[
      new Date(x.at).toLocaleString(),x.direction,x.mode,x.status,x.body,String(x.media_count)]));
  }catch(err){if(seq===conversationSequence&&!$("messaging").hidden){$("conversation-status").textContent=err.message;}}
}
$("conversation-filter").addEventListener("submit",e=>{e.preventDefault();void loadConversation();});
function resetConversationView(){
  conversationSequence++;$("conversation-table").replaceChildren();$("conversation-status").textContent="Select View / refresh.";
}
$("conversation-filter").elements.peer.addEventListener("change",resetConversationView);
let messagingBusy=false,messagingMode="",messagingLines=[],messagingSequence=0;
function setLinePeer(form,peerName,lines,oldPeer=""){
  const peer=form.elements[peerName],selected=lines.find(line=>line.sender===form.elements.sender.value);
  const allowed=selected?.recipients||[];
  peer.replaceChildren(...allowed.map(n=>new Option(n,n)));
  if(allowed.includes(oldPeer))peer.value=oldPeer;
}
function setLineSelector(form,peerName,lines){
  const sender=form.elements.sender,oldSender=sender.value,oldPeer=form.elements[peerName].value;
  sender.replaceChildren(...lines.map(line=>new Option(line.sender,line.sender)));
  if(lines.some(line=>line.sender===oldSender))sender.value=oldSender;
  setLinePeer(form,peerName,lines,oldSender===sender.value?oldPeer:"");
}
$("conversation-filter").elements.sender.addEventListener("change",()=>{
  setLinePeer($("conversation-filter"),"peer",messagingLines);resetConversationView();
});
$("messaging-form").elements.sender.addEventListener("change",()=>{
  const form=$("messaging-form");
  setLinePeer(form,"to",messagingLines.filter(line=>line.admin_send));
  form.elements.confirmed.checked=false;
});
$("messaging-form").elements.to.addEventListener("change",()=>{$("messaging-form").elements.confirmed.checked=false;});
async function loadMessaging(){
  const seq=++messagingSequence,session=token;void loadInbox();
  try{
    const m=await request("/api/messaging");if(seq!==messagingSequence||session!==token||$("messaging").hidden||!identity)return;messagingMode=m.mode||"";
    messagingLines=m.lines||[];
    clearConversation();
    if(m.history){setLineSelector($("conversation-filter"),"peer",messagingLines);$("conversation-panel").hidden=false;$("conversation-status").textContent="Select View / refresh.";}
    $("messaging-status").textContent=m.enabled?(m.mode==="preview"?"Preview mode: no provider requests.":"Live test mode: carrier charges may apply.")+" · "+messagingLines.length+" configured line(s) · "+m.daily_limit+" maximum live attempts/day across all lines":"Messaging is disabled. Configure the explicit host overlay.";
    const sendable=messagingLines.filter(line=>line.admin_send);
    $("messaging-form").hidden=!m.enabled||!sendable.length;
    void loadLineOwner();
    if(m.enabled){const form=$("messaging-form");const media=form.elements.media;
      const oldMedia=media.value;
      setLineSelector(form,"to",sendable);form.elements.confirmed.checked=false;
      media.replaceChildren(new Option("No attachment",""),...m.media.map((url,i)=>new Option("Approved attachment "+(i+1),url)));if(m.media.includes(oldMedia))media.value=oldMedia;
      $("messaging-submit").textContent=m.mode==="preview"?"Preview message":"Send authorized test";
    }
    const receiptEnabled=m.delivery_observations?.enabled===true;
    $("delivery-observation-status").hidden=!receiptEnabled;
    $("delivery-observation-status").textContent=receiptEnabled?(m.delivery_observations.ready?"Matched final carrier callbacks are advisory; check provider status to verify. Conflicting observations are not treated as delivery.":"Delivery receipt store unavailable; no callback status is shown."):"";
    table("messaging-table",["Time","Sender","Recipient","Type","Mode","Status",...(receiptEnabled?["Callback observation"]:[]),"Actions"],(m.messages||[]).map(x=>[
      new Date(x.timestamp*1000).toLocaleString(),x.sender||"Unknown (legacy)",x.recipient,x.kind,x.mode,x.status,
      ...(receiptEnabled?[x.delivery_observation?x.delivery_observation.status+" · "+new Date(x.delivery_observation.observed_at*1000).toLocaleString():"—"]:[]),
      m.mode==="live"&&x.provider_id&&messagingLines.some(line=>line.sender===x.sender&&line.recipients.includes(x.recipient))?[button("Check status",async()=>{try{await request("/api/messaging/"+x.request_id+"/refresh","POST",{});await loadMessaging();}catch(err){notice(err.message,true);}})]:[]]));
  }catch(err){$("messaging-status").textContent=err.message;}
}
$("messaging-form").addEventListener("submit",async e=>{
  e.preventDefault();if(messagingBusy||!messagingMode)return;
  if(messagingMode==="live"&&!confirm("Send one authorized test message? Carrier charges may apply. Do not resend after an ambiguous result."))return;
  messagingBusy=true;$("messaging-submit").disabled=true;
  const f=$("messaging-form"),values=data("messaging-form");
  const requestId=Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,"0")).join("");
  try{
    const result=await request("/api/messaging/send","POST",{request_id:requestId,sender:values.sender,to:values.to,body:values.body,media:values.media,confirmed:f.elements.confirmed.checked});
    f.elements.body.value="";f.elements.confirmed.checked=false;
    notice("Message attempt: "+result.status+". Check provider status before considering another attempt.");
    await loadMessaging();
  }catch(err){notice(err.message+" If the result is ambiguous, verify with your provider before trying again.",true);}
  finally{messagingBusy=false;$("messaging-submit").disabled=false;}
});

let lineOwnerSequence=0,lineOwner=null;
function clearLineOwner(){
  lineOwnerSequence++;lineOwner=null;$("line-owner-panel").hidden=true;
  $("line-owner-status").textContent="";$("line-owner-form").reset();$("line-owner-select").replaceChildren();
}
function selectedLineOwner(){
  return lineOwner?.lines?.find(line=>line.sender===$("line-owner-select").value);
}
function renderLineOwner(){
  const current=selectedLineOwner(),enabled=Boolean(lineOwner?.enabled&&current);
  $("line-owner-form").hidden=!enabled||Boolean(current?.grant);
  $("line-owner-revoke").hidden=!enabled||!current?.grant;
  if(enabled)$("line-owner-status").textContent=current.grant?current.sender+" · "+current.grant.username+" / "+current.grant.extension+" · dedicated "+lineOwner.mode+" line":current.sender+" · No user assigned ("+lineOwner.mode+")";
}
$("line-owner-select").addEventListener("change",()=>{$("line-owner-form").reset();renderLineOwner();});
async function loadLineOwner(){
  const seq=++lineOwnerSequence,session=token;
  try{
    const r=await request("/api/messaging/owner");
    if(seq!==lineOwnerSequence||session!==token||$("messaging").hidden)return;
    lineOwner=r;$("line-owner-panel").hidden=!r.enabled;
    const select=$("line-owner-select"),old=select.value;
    select.replaceChildren(...(r.lines||[]).map(line=>new Option(line.sender+" · "+(line.grant?"Assigned":"Available"),line.sender)));
    if((r.lines||[]).some(line=>line.sender===old))select.value=old;
    renderLineOwner();
    if(r.enabled){
      // Exact grant ownership is authoritative; leave only unassigned lines
      // in the administrator sending selector even if the first fetch raced.
      messagingLines=messagingLines.map(line=>({...line,admin_send:!(r.lines||[]).find(owner=>owner.sender===line.sender)?.grant}));
      const form=$("messaging-form"),allowed=messagingLines.filter(line=>line.admin_send);
      setLineSelector(form,"to",allowed);form.hidden=!allowed.length;form.elements.confirmed.checked=false;
    }
  }catch(err){if(seq===lineOwnerSequence&&session===token&&!$("messaging").hidden){$("line-owner-panel").hidden=false;$("line-owner-form").hidden=true;$("line-owner-revoke").hidden=true;$("line-owner-status").textContent=err.message;}}
}
$("line-owner-form").addEventListener("submit",async e=>{
  e.preventDefault();const line=selectedLineOwner();if(!lineOwner?.enabled||!line||line.grant)return;
  const session=token,seq=lineOwnerSequence,form=$("line-owner-form"),button=form.querySelector("button"),select=$("line-owner-select");
  if(button.disabled||!form.elements.confirmed.checked)return;
  button.disabled=true;select.disabled=true;
  try{
    await request("/api/messaging/owner","POST",{sender:line.sender,username:form.elements.username.value.trim(),extension:form.elements.extension.value.trim(),revision:lineOwner.revision,confirmed:true});
    if(session===token&&seq===lineOwnerSequence&&!$("messaging").hidden){form.reset();await loadMessaging();}
  }catch(err){if(session===token&&seq===lineOwnerSequence)notice(err.message,true);}finally{button.disabled=false;select.disabled=false;}
});
$("line-owner-revoke").addEventListener("click",async()=>{
  const line=selectedLineOwner();
  if(!line?.grant||!confirm("Revoke this user's carrier messaging access? Already submitted delivery cannot be cancelled."))return;
  const id=line.grant.id,session=token,seq=lineOwnerSequence,b=$("line-owner-revoke"),select=$("line-owner-select");
  if(b.disabled)return;b.disabled=true;select.disabled=true;
  try{await request("/api/messaging/owner/revoke","POST",{grant_id:id});if(session===token&&seq===lineOwnerSequence&&!$("messaging").hidden)await loadMessaging();}
  catch(err){if(session===token&&seq===lineOwnerSequence)notice(err.message,true);}finally{b.disabled=false;select.disabled=false;}
});

let personalSms=null,personalSmsSequence=0,personalSmsThreadSequence=0,personalSmsTimer=null,personalSmsBusy=false;
function closePersonalSms(){
  personalSmsSequence++;personalSmsThreadSequence++;personalSms=null;
  if(personalSmsTimer!==null){clearInterval(personalSmsTimer);personalSmsTimer=null;}
  $("personal-sms-active").hidden=true;$("personal-sms-thread").replaceChildren();
  $("personal-sms-thread-status").textContent="";$("personal-sms-status").textContent="Checking your line…";
  $("personal-sms-form").reset();$("personal-sms-peer").replaceChildren();$("personal-sms-form").elements.media.replaceChildren();
}
function openPersonalSms(){
  closePersonalSms();void loadPersonalSms();
  personalSmsTimer=setInterval(()=>{if(!document.hidden&&!$("personal_sms").hidden&&!personalSmsBusy)void loadPersonalSms();},6000);
}
async function loadPersonalSms(){
  const sequence=++personalSmsSequence,session=token;
  try{
    const result=await request("/api/portal/sms");
    if(sequence!==personalSmsSequence||session!==token||$("personal_sms").hidden)return;
    if(!result.enabled){
      personalSms=null;personalSmsThreadSequence++;$("personal-sms-active").hidden=true;
      $("personal-sms-form").reset();$("personal-sms-peer").replaceChildren();$("personal-sms-form").elements.media.replaceChildren();
      $("personal-sms-thread").replaceChildren();$("personal-sms-status").textContent="No dedicated messaging line assigned.";return;
    }
    if(personalSms?.grant_id!==result.grant_id){
      const peer=$("personal-sms-peer"),media=$("personal-sms-form").elements.media;
      $("personal-sms-form").reset();$("personal-sms-thread").replaceChildren();
      peer.replaceChildren(new Option("Choose correspondent",""),...result.recipients.map(n=>new Option(n,n)));
      media.replaceChildren(new Option("No attachment",""),...result.media.map((u,i)=>new Option("Approved media "+(i+1),u)));
    }
    personalSms=result;
    $("personal-sms-active").hidden=false;
    $("personal-sms-status").textContent=result.sender+" · "+(result.mode==="live"?"Live carrier test · charges may apply":"Preview only · no provider delivery")+" · "+result.daily_limit+" maximum live attempts per day across all lines";
    $("personal-sms-form").hidden=!$("personal-sms-peer").value;
    if($("personal-sms-peer").value)void loadPersonalSmsThread();
  }catch(err){if(sequence===personalSmsSequence&&session===token&&!$("personal_sms").hidden){
    personalSms=null;personalSmsThreadSequence++;$("personal-sms-active").hidden=true;
    $("personal-sms-form").reset();$("personal-sms-peer").replaceChildren();$("personal-sms-form").elements.media.replaceChildren();$("personal-sms-thread").replaceChildren();$("personal-sms-status").textContent=err.message;
  }}
}
async function loadPersonalSmsThread(){
  if(!personalSms||!$("personal-sms-peer").value)return;
  const seq=++personalSmsThreadSequence,session=token,grant=personalSms.grant_id,peer=$("personal-sms-peer").value;
  try{
    const r=await request("/api/portal/sms/thread?"+new URLSearchParams({grant_id:grant,peer}));
    if(seq!==personalSmsThreadSequence||session!==token||$("personal_sms").hidden||grant!==personalSms?.grant_id||peer!==$("personal-sms-peer").value)return;
    $("personal-sms-thread-status").textContent=(r.inbound_ready?"":"Inbound receiver not ready. ")+(r.truncated?"Older retained records omitted. ":"")+(r.delivery_observations?.enabled?(r.delivery_observations.ready?"Delivery callbacks are advisory.":"Delivery receipt store unavailable."):"");
    const receiptEnabled=r.delivery_observations?.enabled===true;
    table("personal-sms-thread",["Time","Direction","Status",...(receiptEnabled?["Callback observation"]:[]),"Message","Attachments"],r.messages.map(m=>[new Date(m.at).toLocaleString(),m.direction,m.mode+" · "+m.status,...(receiptEnabled?[m.delivery_observation?.status||"—"]:[]),m.body,String(m.media_count)]));
  }catch(err){if(seq===personalSmsThreadSequence&&session===token&&!$("personal_sms").hidden){$("personal-sms-thread").replaceChildren();$("personal-sms-thread-status").textContent=err.message;}}
}
$("personal-sms-refresh").addEventListener("click",()=>{if(!personalSmsBusy)void loadPersonalSms();});
$("personal-sms-peer").addEventListener("change",()=>{
  personalSmsThreadSequence++;$("personal-sms-thread").replaceChildren();$("personal-sms-form").reset();
  $("personal-sms-form").hidden=!$("personal-sms-peer").value;
  if($("personal-sms-peer").value)void loadPersonalSmsThread();
});
$("personal-sms-form").addEventListener("submit",async e=>{
  e.preventDefault();if(!personalSms||personalSmsBusy)return;
  const form=$("personal-sms-form"),peer=$("personal-sms-peer").value,grant=personalSms.grant_id,session=token;
  if(!peer||!form.elements.confirmed.checked)return;
  personalSmsBusy=true;$("personal-sms-send").disabled=true;$("personal-sms-peer").disabled=true;
  try{
    const request_id=crypto.randomUUID().replaceAll("-","");
    const r=await request("/api/portal/sms/send","POST",{grant_id:grant,to:peer,request_id,body:form.elements.body.value,media:form.elements.media.value,confirmed:true});
    if(session===token&&!$("personal_sms").hidden&&grant===personalSms?.grant_id){
      form.reset();notice(r.status==="unknown"?"Delivery unknown. Verify with provider before another attempt.":r.mode+" · "+r.status,r.status==="unknown");
      void loadPersonalSms();
    }
  }catch(err){if(session===token&&!$("personal_sms").hidden&&grant===personalSms?.grant_id){
    form.elements.confirmed.checked=false;notice(err.message+" — verify status before attempting another message.",true);void loadPersonalSms();
  }}finally{personalSmsBusy=false;$("personal-sms-send").disabled=false;$("personal-sms-peer").disabled=false;}
});

function waitThreshold(row,seconds){
  const n=row.connected_threshold_samples,pct=row["connected_within_"+seconds+"_percent"],count=row["connected_within_"+seconds];
  if(!n||pct===null||pct===undefined)return "—";
  return pct.toFixed(1)+"% ("+count+"/"+n+" measured)"+(n<row.connected_wait_samples?" · partial history":"");
}
function abandonWait(row){
  const n=row.abandoned_wait_samples;
  if(!n||row.abandoned_wait_average===null||row.abandoned_wait_average===undefined)return "—";
  return row.abandoned_wait_average+" s ("+n+"/"+row.abandoned+" measured)";
}
function abandonOver(row,seconds){
  return row.abandoned_wait_samples?row["abandoned_over_"+seconds]+" / "+row.abandoned_wait_samples:"—";
}
async function loadQueueReport(){
  void loadQueueHistory();
  void loadQueueCohort();
  void loadQueueStaffing();
  try{const r=await request("/api/queue-report");
    $("queue-report-status").textContent=r.status+(r.timestamp?" · "+new Date(r.timestamp*1000).toLocaleString():"")+(r.truncated?" · partial sample (size limit)":"");
    table("queue-report-table",["Queue","Entered","Connected","Completed","Abandoned","Avg abandoned wait","Abandoned >30s","Abandoned >60s","Timed out","Empty / key exit","Unanswered rings","Avg connected wait (s)","Connected within 30s","Connected within 60s","Avg completed talk (s)"],r.queues.map(q=>[
      q.queue,q.entered,q.connected,q.completed,q.abandoned,abandonWait(q),abandonOver(q,30),abandonOver(q,60),q.timed_out,q.empty_exit+" / "+q.key_exit,q.ring_no_answer,
      q.connected_wait_average??"—",waitThreshold(q,30),waitThreshold(q,60),q.completed_talk_average??"—"]));
    $("agent-report-status").textContent=r.agents_truncated?"Agent sample is partial (250 queue-agent pairs maximum).":"Only queues with agent reporting enabled are shown.";
    table("agent-report-table",["Queue","Agent","Connected","Completed","Unanswered rings","Avg connected wait (s)","Connected within 30s","Connected within 60s","Avg completed talk (s)"],r.agents.map(a=>[
      a.queue,a.agent,a.connected,a.completed,a.ring_no_answer,a.connected_wait_average??"—",waitThreshold(a,30),waitThreshold(a,60),a.completed_talk_average??"—"]));
  }catch(err){$("queue-report-status").textContent=err.message;}
}

let emergencySequence=0;
function clearEmergencyReview(){
  emergencySequence++;
  $("emergency-plan").value="";
  $("emergency-results").replaceChildren();
  $("emergency-status").textContent="";
}
$("emergency-clear").addEventListener("click",clearEmergencyReview);
$("emergency-template").addEventListener("click",()=>{
  if(!state||identity?.role!=="admin")return;
  clearEmergencyReview();
  $("emergency-plan").value=JSON.stringify({revision:state.revision,direct_dial_design_reviewed:false,
    locations:state.config.extensions.map(e=>({extension:e.number,endpoint:"unknown",trunk:"",callback_did:"",
      callback_extension:"",location_ref:"",carrier_case_ref:"",reviewed_on:null,address_reviewed:false,
      callback_reviewed:false,notification_reviewed:false,alternate_service_reviewed:false,provider_test_plan_reviewed:false}))},null,2);
});
$("emergency-plan").addEventListener("input",()=>{
  emergencySequence++;
  $("emergency-results").replaceChildren();
  $("emergency-status").textContent="Inventory changed; review again.";
});
$("emergency-review").addEventListener("click",async()=>{
  const sequence=++emergencySequence,session=token;
  $("emergency-results").replaceChildren();
  $("emergency-status").textContent="Reviewing draft…";
  try{
    const plan=JSON.parse($("emergency-plan").value);
    const result=await request("/api/emergency-readiness","POST",plan);
    if(sequence!==emergencySequence||session!==token||$("emergency").hidden)return;
    $("emergency-status").textContent="Revision "+result.revision+" · "+(result.status==="inventory-complete-unverified"?
      "Inventory complete — NOT verified or ready for emergency calling":"Inventory incomplete")+
      (result.global_issues.length?" · "+result.global_issues.join(", "):"");
    table("emergency-results",["Extension","Inventory issues"],result.extensions.map(row=>[row.extension,row.issues.length?row.issues.join(", "):"Operator inventory complete (unverified)"]));
  }catch(err){if(sequence===emergencySequence&&session===token&&!$("emergency").hidden)$("emergency-status").textContent=err.message;}
});
window.addEventListener("pagehide",clearEmergencyReview);

let queueHistorySequence=0,queueHourlySequence=0,queueCohortSequence=0,queueStaffingSequence=0;
function clearQueueHistory(){
  queueHistorySequence++;
  queueHourlySequence++;
  queueCohortSequence++;
  queueStaffingSequence++;
  $("queue-staffing-table").replaceChildren();
  $("queue-staffing-status").textContent="";
  $("queue-cohort-table").replaceChildren();
  $("queue-cohort-status").textContent="";
  $("queue-hourly-table").replaceChildren();
  $("queue-hourly-status").textContent="";
  $("queue-history-table").replaceChildren();
  $("queue-period-table").replaceChildren();
  $("queue-history-status").textContent="";
  $("queue-period-status").textContent="";
}
async function loadQueueHistory(){
  const sequence=++queueHistorySequence,session=token;
  const params=new URLSearchParams();
  for(const [name,value] of new FormData($("queue-history-filter")))if(value)params.set(name,value);
  try{
    const r=await request("/api/queue-history?"+params.toString());
    if(sequence!==queueHistorySequence||session!==token||$("queue_report").hidden)return;
    $("queue-history-status").textContent=r.status+(r.timestamp?" · "+new Date(r.timestamp*1000).toLocaleString():"")+
      (r.gaps?" · "+r.gaps+" detected stream/policy discontinuities":"")+(r.truncated?" · showing 500 newest rows; narrow the filters":"");
    const columns=["Queue","Agent","Entered","Connected","Completed","Abandoned","Avg abandoned wait","Abandoned >30s","Abandoned >60s","Timed out","Unanswered rings","Avg wait (s)","Connected within 30s","Connected within 60s","Avg talk (s)"];
    const cells=x=>[x.queue,x.agent||"All agents",x.entered??"—",x.connected,x.completed,x.abandoned??"—",abandonWait(x),abandonOver(x,30),abandonOver(x,60),x.timed_out??"—",x.ring_no_answer,x.connected_wait_average??"—",waitThreshold(x,30),waitThreshold(x,60),x.completed_talk_average??"—"];
    $("queue-period-status").textContent=r.period_days?r.period_start+" to "+r.period_end+" UTC · "+r.period_days+" selected days · "+r.period_rows.length+" retained series":"No overlap with retained date range.";
    table("queue-period-table",["Observed days",...columns],r.period_rows.map(x=>[x.observed_days+" / "+r.period_days,...cells(x)]));
    table("queue-history-table",["UTC day",...columns],r.rows.map(x=>[x.day,...cells(x)]));
  }catch(err){if(sequence!==queueHistorySequence||session!==token||$("queue_report").hidden)return;$("queue-history-status").textContent=err.message;$("queue-history-table").replaceChildren();$("queue-period-status").textContent="Unavailable";$("queue-period-table").replaceChildren();}
}
$("queue-history-filter").addEventListener("submit",event=>{event.preventDefault();loadQueueHistory();});
async function exportQueueHistory(period){
  const button=$(period?"export-queue-period":"export-queue-history"),session=token;button.disabled=true;
  const params=new URLSearchParams();
  for(const [name,value] of new FormData($("queue-history-filter")))if(value)params.set(name,value);
  try{
    const r=await fetch("/api/queue-history/"+(period?"period-export":"export")+"?"+params.toString(),{headers:{Authorization:"Bearer "+token}});
    if(!r.ok){const error=await r.json().catch(()=>({}));throw Error(typeof error.detail==="string"?error.detail:"Queue history export unavailable");}
    const blob=await r.blob();if(session!==token||$("queue_report").hidden)return;
    const url=URL.createObjectURL(blob),a=document.createElement("a");a.href=url;a.download=period?"pbx-queue-period.csv":"pbx-queue-history.csv";a.click();setTimeout(()=>URL.revokeObjectURL(url),30000);
    notice("Queue history downloaded. Review report status and store securely.");
  }catch(err){notice(err.message,true);}finally{button.disabled=false;}
}
$("export-queue-history").addEventListener("click",()=>exportQueueHistory(false));
$("export-queue-period").addEventListener("click",()=>exportQueueHistory(true));

$("queue-hourly-filter").addEventListener("submit",async event=>{
  event.preventDefault();
  const sequence=++queueHourlySequence,session=token;
  const params=new URLSearchParams();
  for(const [name,value] of new FormData($("queue-hourly-filter")))if(value)params.set(name,value);
  $("queue-hourly-table").replaceChildren();
  $("queue-hourly-status").textContent="Loading…";
  try{
    const r=await request("/api/queue-hourly?"+params);
    if(sequence!==queueHourlySequence||session!==token||$("queue_report").hidden)return;
    $("queue-hourly-status").textContent=r.status+(r.timestamp?" · Snapshot "+new Date(r.timestamp*1000).toISOString():"")+
      (r.observed_since?" · Capture began "+new Date(r.observed_since*1000).toISOString():"")+
      (r.gaps?" · "+r.gaps+" detected discontinuities":"");
    table("queue-hourly-table",["UTC hour","Entered","Connected","Completed","Abandoned","Timed out","Unanswered rings","Mean wait (s)","Mean talk (s)","Mean abandoned wait (s)","Connected ≤30s (measured)"],
      r.rows.map(x=>[x.hour,x.entered,x.connected,x.completed,x.abandoned,x.timed_out,x.ring_no_answer,x.connected_wait_average??"—",x.completed_talk_average??"—",x.abandoned_wait_average??"—",x.connected_within_30_percent==null?"—":x.connected_within_30_percent+"% ("+x.connected_threshold_samples+")"]));
  }catch(err){if(sequence===queueHourlySequence&&session===token&&!$("queue_report").hidden)$("queue-hourly-status").textContent=err.message;}
});
$("export-queue-hourly").addEventListener("click",async()=>{
  if(!$("queue-hourly-filter").reportValidity())return;
  const button=$("export-queue-hourly"),session=token;button.disabled=true;
  const params=new URLSearchParams();
  for(const [name,value] of new FormData($("queue-hourly-filter")))if(value)params.set(name,value);
  try{
    const r=await fetch("/api/queue-hourly/export?"+params,{headers:{Authorization:"Bearer "+token}});
    if(!r.ok){const error=await r.json().catch(()=>({}));throw Error(typeof error.detail==="string"?error.detail:"Hourly queue export unavailable");}
    const blob=await r.blob();if(session!==token||$("queue_report").hidden)return;
    const url=URL.createObjectURL(blob),a=document.createElement("a");a.href=url;a.download="pbx-queue-hourly.csv";a.click();setTimeout(()=>URL.revokeObjectURL(url),30000);
    notice("Hourly queue report downloaded. Review the coverage and store securely.");
  }catch(err){notice(err.message,true);}finally{button.disabled=false;}
});

async function loadQueueCohort(){
  const seq=++queueCohortSequence,session=token;
  try{
    const r=await request("/api/queue-cohort");
    if(seq!==queueCohortSequence||session!==token||$("queue_report").hidden)return;
    $("queue-cohort-status").textContent=r.status+(r.window_start? " · UTC sample from "+new Date(r.window_start*1000).toISOString():"")+
      (r.truncated?" · Partial log sample":"")+(r.gaps?" · "+r.gaps+" detected discontinuities":"");
    const percent=(value,n)=>value==null?"—":value.toFixed(1)+"% ("+n+" matched)";
    table("queue-cohort-table",["Queue","Matched","Answered","Abandoned","Other exits","Within 30s","Within 60s","Pending","Ambiguous","Unmatched","Invalid events"],r.rows.map(x=>[
      x.queue,x.matched,x.answered,x.abandoned,x.timed_out+x.empty_exit+x.key_exit,percent(x.service_30_percent,x.matched),percent(x.service_60_percent,x.matched),x.unresolved,x.ambiguous,x.orphan,x.invalid_events]));
  }catch(err){if(seq===queueCohortSequence&&session===token&&!$("queue_report").hidden){$("queue-cohort-status").textContent=err.message;$("queue-cohort-table").replaceChildren();}}
}
$("refresh-queue-cohort").addEventListener("click",()=>void loadQueueCohort());
$("export-queue-cohort").addEventListener("click",async()=>{
  const button=$("export-queue-cohort"),session=token;button.disabled=true;
  try{
    const r=await fetch("/api/queue-cohort/export",{headers:{Authorization:"Bearer "+token}});
    if(!r.ok)throw Error("Queue sample unavailable for export");
    const blob=await r.blob();if(session!==token||$("queue_report").hidden)return;
    const url=URL.createObjectURL(blob),a=document.createElement("a");a.href=url;a.download="pbx-queue-cohort.csv";a.click();setTimeout(()=>URL.revokeObjectURL(url),30000);
    notice("Queue sample downloaded. Review coverage and exclusions.");
  }catch(err){if(session===token&&!$("queue_report").hidden)notice(err.message,true);}finally{button.disabled=false;}
});

async function loadQueueStaffing(){
  const seq=++queueStaffingSequence,session=token;
  try{
    const r=await request("/api/queue-staffing");
    if(seq!==queueStaffingSequence||session!==token||$("queue_report").hidden)return;
    $("queue-staffing-status").textContent=r.status+(r.window_start?" · UTC sample from "+new Date(r.window_start*1000).toISOString():"")+
      (r.truncated?" · Partial log sample":"")+(r.gaps?" · "+r.gaps+" detected discontinuities":"");
    table("queue-staffing-table",["Queue","Agent","Pauses","Resumes","Logins","Logouts","Matched pauses","Matched pause (s)","Mean pause (s)","Open observed pause","Unmatched resumes","Ambiguous","Membership interruption","Invalid events"],r.rows.map(x=>[
      x.queue,x.agent,x.pause_events,x.resume_events,x.login_events,x.logout_events,x.matched_pauses,x.matched_pause_seconds,x.mean_matched_pause_seconds??"—",x.open_observed_pause?"Yes":"No",x.unmatched_resumes,x.ambiguous,x.closed_by_membership,x.invalid_events]));
  }catch(err){if(seq===queueStaffingSequence&&session===token&&!$("queue_report").hidden){$("queue-staffing-status").textContent=err.message;$("queue-staffing-table").replaceChildren();}}
}
$("refresh-queue-staffing").addEventListener("click",()=>void loadQueueStaffing());
$("export-queue-staffing").addEventListener("click",async()=>{
  const button=$("export-queue-staffing"),session=token;button.disabled=true;
  try{
    const r=await fetch("/api/queue-staffing/export",{headers:{Authorization:"Bearer "+token}});
    if(!r.ok)throw Error("Staffing sample unavailable for export");
    const blob=await r.blob();if(session!==token||$("queue_report").hidden)return;
    const url=URL.createObjectURL(blob),a=document.createElement("a");a.href=url;a.download="pbx-queue-staffing.csv";a.click();setTimeout(()=>URL.revokeObjectURL(url),30000);
    notice("Staffing sample downloaded. Review coverage and exclusions.");
  }catch(err){notice(err.message,true);}finally{button.disabled=false;}
});

let liveCallBusy=false,liveCallSequence=0;
function renderLiveCallPolicy(config){
  $("live-call-policy").hidden=identity?.role!=="admin";
  const select=$("live-call-form").elements.members;
  select.replaceChildren();
  for(const ext of config.extensions){
    const opt=document.createElement("option");opt.value=ext.number;opt.textContent=ext.number+" — "+ext.name;
    opt.selected=config.active_call_members.includes(ext.number);select.append(opt);
  }
}
async function loadLiveCalls(){
  const sequence=++liveCallSequence,session=token;
  try{
    const r=await request("/api/live-calls");
    if(sequence!==liveCallSequence||session!==token||$("live_calls").hidden)return;
    $("live-call-policy").hidden=!r.can_control;
    $("live-call-status").textContent=r.status==="ready"?"Current eligible direct calls · Refresh to update":
      r.enabled?"Not ready. Generate and apply the current policy.":"Live-call supervision is disabled.";
    table("live-call-table",["From extension","To extension","Actions"],r.calls.map(row=>[
      row.from,row.to,r.can_control&&!liveCallBusy?[button("Disconnect",()=>disconnectInternalCall(r.revision,row),"danger")]:[]
    ]));
  }catch(err){if(sequence===liveCallSequence&&session===token&&!$("live_calls").hidden){
    $("live-call-status").textContent=err.message;$("live-call-table").replaceChildren();
  }}
}
async function disconnectInternalCall(revision,row){
  if(liveCallBusy||!confirm("Disconnect the active internal call between "+row.from+" and "+row.to+"? Both parties will be disconnected."))return;
  liveCallBusy=true;const session=token;await loadLiveCalls();
  try{
    const r=await request("/api/live-calls/disconnect","POST",{revision,call:row.id});
    $("live-call-status").textContent="Disconnect submitted; waiting for native verification…";
    let status="submitted";
    for(let n=0;n<10&&session===token;n++){
      await new Promise(resolve=>setTimeout(resolve,1500));
      status=(await request("/api/live-calls/receipts/"+r.id)).status;
      if(status!=="submitted")break;
    }
    if(session===token&&!$("live_calls").hidden)notice("Disconnect: "+status+". Refresh before retrying.",status!=="verified");
  }catch(err){if(session===token&&!$("live_calls").hidden)notice(err.message,true);}
  finally{liveCallBusy=false;if(session===token&&!$("live_calls").hidden)await loadLiveCalls();}
}
$("refresh-live-calls").addEventListener("click",loadLiveCalls);
$("live-call-form").addEventListener("submit",event=>{
  event.preventDefault();
  const members=[...$("live-call-form").elements.members.selectedOptions].map(o=>o.value);
  if(members.length===1){notice("Select at least two extensions, or none to disable.",true);return;}
  save(d=>d.active_call_members=members);
});

let conferenceBusy=false,conferenceSequence=0;
async function loadConferenceRooms(){
  const sequence=++conferenceSequence;
  try{
    const r=await request("/api/conferences/live");
    if(sequence!==conferenceSequence||$("conference_live").hidden)return;
    $("conference-status").textContent=r.status==="ready"?"Current engine room status · Refresh to update":"Not ready. Enable room moderation, generate the current configuration and apply it.";
    table("conference-table",["Room","Participants","Admission","Actions"],r.rooms.map(row=>{
      const actions=[];
      if(r.can_control&&r.status==="ready"&&row.status==="active"&&!conferenceBusy){
        const action=row.locked?"unlock":"lock";
        actions.push(button(row.locked?"Unlock room":"Lock room",()=>moderateConference(r.revision,row,action)));
        for(const member of row.audio_participants||[]){
          const action=member.muted?"unmute":"mute";
          actions.push(button((member.muted?"Unmute ":"Mute ")+member.extension,()=>moderateConference(r.revision,row,action,member)));
        }
        for(const member of row.removable_participants||[]){
          actions.push(button("Remove "+member.extension,()=>moderateConference(r.revision,row,"kick",member)));
        }
      }
      return [row.name+" ("+row.room+")",row.participants??"—",row.status==="active"?(row.locked?"Locked":"Open"):row.status,actions];
    }));
  }catch(err){if(sequence===conferenceSequence&&!$("conference_live").hidden){$("conference-status").textContent=err.message;$("conference-table").replaceChildren();}}
}
async function moderateConference(revision,row,action,member=null){
  const prompt=member?(action==="kick"?"Remove the current call from extension "+member.extension+" in room "+row.room+"? The caller can dial back in unless admission is locked.":"Confirm server-side "+action+" of extension "+member.extension+" in room "+row.room+"? "+(action==="unmute"?"This can make their microphone audible to others. Confirm their permission.":"The participant can change their own mute state.")):"Confirm "+action+" for room "+row.room+"? This changes admission for the active room.";
  if(conferenceBusy||!confirm(prompt))return;
  conferenceBusy=true;await loadConferenceRooms();
  try{
    const result=await request("/api/conferences/actions","POST",{revision,room:row.room,action,expected_participants:row.participants,expected_locked:row.locked,...(member?{participant:member.id}:{})});
    $("conference-status").textContent="Operation submitted. Waiting for engine verification…";
    let status="submitted";
    for(let i=0;i<8;i++){
      await new Promise(r=>setTimeout(r,2000));
      status=(await request("/api/conferences/actions/"+result.id)).status;
      if(status!=="submitted")break;
    }
    notice("Conference operation: "+status+". Refresh before retrying.",status!=="verified");
  }catch(err){notice(err.message,true);}
  finally{conferenceBusy=false;await loadConferenceRooms();}
}
$("refresh-conferences").addEventListener("click",loadConferenceRooms);

let archiveBefore=null,archiveNext=null,archiveSequence=0;
function archiveFilters(before=null){
  const q=new URLSearchParams();
  for(const [k,v] of Object.entries(data("archive-filter")))if(v)q.set(k,v);
  if(before!==null)q.set("before",String(before));
  return q.size?"?"+q.toString():"";
}
async function loadCallArchive(before=null){
  const sequence=++archiveSequence;$("archive-status").textContent="Loading archive…";
  $("archive-first").disabled=true;$("archive-next").disabled=true;$("archive-export").disabled=true;
  try{
    const r=await request("/api/call-archive"+archiveFilters(before));
    if(sequence!==archiveSequence||$("call_archive").hidden)return;
    archiveBefore=before;archiveNext=r.next_before??null;
    if(!r.enabled){
      $("archive-status").textContent="Historical archive is disabled. Enable the optional host configuration.";
      $("archive-summary").textContent="";$("archive-table").replaceChildren();$("archive-daily").replaceChildren();return;
    }
    $("archive-status").textContent=(r.storage==="postgresql"?"PostgreSQL":"SQLite")+" · "+r.status+" · "+r.retention_days+" day retention · at most "+r.max_records.toLocaleString()+" records"+
      (r.ingest.initial_truncated?" · Initial import was limited to the recent file tail.":"")+
      (r.ingest.rotations?" · CDR rotation/reset observed: "+r.ingest.rotations:"")+
      (r.ingest.invalid?" · Rejected records: "+r.ingest.invalid:"");
    $("archive-summary").textContent=r.summary.records.toLocaleString()+" CDR entries · "+r.summary.answered+" answered · "+r.summary.other+" other · "+r.summary.answered_seconds+" answered seconds";
    table("archive-table",["Started (UTC)","Source","Destination","Context","Duration (s)","Answered (s)","Disposition"],r.records.map(x=>[x.start_utc,x.source,x.destination,x.context,x.duration_seconds,x.answered_seconds,x.disposition]));
    table("archive-daily",["Date","Records","Answered","Answered seconds"],r.daily.map(d=>[d.day,d.records,d.answered,d.answered_seconds]));
    $("archive-export").disabled=false;$("archive-first").disabled=before===null;$("archive-next").disabled=archiveNext===null;
  }catch(err){if(sequence===archiveSequence){$("archive-status").textContent=err.message;$("archive-summary").textContent="";$("archive-table").replaceChildren();$("archive-daily").replaceChildren();$("archive-export").disabled=true;$("archive-first").disabled=true;$("archive-next").disabled=true;archiveNext=null;}}
}
$("archive-filter").addEventListener("submit",e=>{e.preventDefault();loadCallArchive();});
$("archive-clear").addEventListener("click",()=>{$("archive-filter").reset();loadCallArchive();});
$("archive-first").addEventListener("click",()=>loadCallArchive());
$("archive-next").addEventListener("click",()=>{if(archiveNext!==null)loadCallArchive(archiveNext);});
$("archive-export").addEventListener("click",async()=>{
  const b=$("archive-export");b.disabled=true;
  try{
    const r=await fetch("/api/call-archive/export"+archiveFilters(),{headers:{Authorization:"Bearer "+token}});
    if(!r.ok)throw Error("Historical export failed");
    const url=URL.createObjectURL(await r.blob()),a=document.createElement("a");a.href=url;a.download="pbx-call-archive.csv";a.click();setTimeout(()=>URL.revokeObjectURL(url),30000);
    notice(r.headers.get("X-PBX-Truncated")==="1"?"Export limited to 5,000 records. Narrow your date filter for the remaining entries.":"Historical report downloaded. Store securely.");
  }catch(err){notice(err.message,true);}finally{b.disabled=false;}
});

// The two live workspaces have separate, non-renewing read APIs. A captured
// account/session, foreground tab and page must remain current for rendering.
function boardScope(page){return {page,session:token,actor:identity};}
function boardCurrent(scope){
  return !!scope?.session&&scope.session===token&&scope.actor===identity&&!identity?.mfa_required&&!document.hidden&&!$(scope.page).hidden&&!$("shell").hidden;
}
async function boardRequest(scope,path,signal,method="GET",body){
  if(!boardCurrent(scope))throw Error("Workspace closed");
  const response=await fetch(path,{method,signal,cache:"no-store",headers:{Authorization:"Bearer "+scope.session,...(body?{"Content-Type":"application/json"}:{})},...(body?{body:JSON.stringify(body)}:{})});
  if(!response.ok)throw Error("Workspace request unavailable");
  return response.json();
}

let switchboardSnapshot=null,switchboardKey="",switchboardReadAt=0,parkingExpiry=null;
function resetSwitchboardData(){
  clearTimeout(parkingExpiry);parkingExpiry=null;
  switchboardSnapshot=null;switchboardKey="";switchboardReadAt=0;
  $("switchboard-count").textContent="";$("switchboard-people").replaceChildren();
  $("switchboard-slots").replaceChildren();$("switchboard-pickup").hidden=true;$("switchboard-pickup").disabled=true;
  $("switchboard-park").hidden=true;$("switchboard-park").disabled=true;$("switchboard-dtmf").hidden=true;$("switchboard-dtmf").disabled=true;
  $("switchboard-phone-status").textContent="Open the phone to connect.";
  $("switchboard-feature-status").textContent="";$("switchboard-parking-status").textContent="";
}
function clearSwitchboard(){
  switchboardPoll.stop();$("switchboard-search").value="";$("switchboard-presence").value="";$("switchboard-favorites").checked=false;
  $("switchboard-status").textContent="";
}
function openSwitchboard(){
  if(!boardCurrent(boardScope("switchboard")))return Promise.resolve();
  $("switchboard-status").textContent="Checking directory…";
  return switchboardPoll.start(boardScope("switchboard"));
}
const switchboardPoll=new PBXBoards.ForegroundPoll({
  active:scope=>boardCurrent(scope)&&scope.actor.role==="user",
  load:(scope,signal)=>boardRequest(scope,"/api/portal/switchboard",signal),
  value:(data,scope)=>{
    if(data.extension!==scope.actor.extension||!Number.isSafeInteger(data.revision)||!Array.isArray(data.directory)||data.directory.length>100)throw Error("Invalid directory");
    switchboardSnapshot=data;switchboardReadAt=performance.now();
    clearTimeout(parkingExpiry);parkingExpiry=null;
    if(data.parking?.status==="ready"&&Number.isFinite(data.parking.age_seconds)&&data.parking.age_seconds>=0&&data.parking.age_seconds<15){
      parkingExpiry=setTimeout(()=>renderSwitchboard(),(15-data.parking.age_seconds)*1000+20);
    }
    $("switchboard-status").textContent="Extension "+data.extension+" · refreshed "+new Date().toLocaleTimeString()+" · refreshes every 8 seconds";
    renderSwitchboard();
  },
  unavailable:()=>{resetSwitchboardData();$("switchboard-status").textContent="Directory unavailable. Check HTTPS, assignment or session, then refresh.";},
  reset:resetSwitchboardData,delay:8000
});
function switchboardPhone(){return window.PBXWebphone?.boardState?.()||null;}
function prepareBoardPhone(kind,number=""){
  const data=switchboardSnapshot,phone=switchboardPhone();
  if(!boardCurrent(boardScope("switchboard"))||!data?.phone_ready||!phone||performance.now()-switchboardReadAt>15000)return;
  const matched=phone.revision===data.revision,features=data.call_features||{};
  if(kind==="dial"){
    if(!phone.canDial||!data.directory.some(x=>x.number===number&&number!==data.extension)||!(/^[1-9][0-9]{2,3}$/.test(number))||/^(911|933|112|999|988)$/.test(number))return;
  }else if(!matched)return;
  else if(kind==="transfer"&&(!phone.transferTargets.includes(number)||!features.native_refer_targets?.includes(number)))return;
  else if(kind==="retrieve"&&(!phone.parkingSlots.includes(number)||!features.parking_slots?.includes(number)))return;
  else if(kind==="pickup"&&!(phone.pickup&&features.pickup))return;
  else if(kind==="park"&&!(phone.park&&features.parking_targets?.length))return;
  else if(kind==="dtmf"&&!(phone.dtmf&&features.dtmf_transfer))return;
  else if(!["transfer","retrieve","pickup","park","dtmf"].includes(kind))return;
  showPage("webphone",{kind,number,revision:data.revision,callEpoch:phone.callEpoch});
}
function renderSwitchboard(force=false){
  const data=switchboardSnapshot;if(!data||!boardCurrent(boardScope("switchboard")))return;
  const phone=switchboardPhone(),matched=phone?.revision===data.revision,features=data.call_features||{};
  const filters={query:$("switchboard-search").value,presence:$("switchboard-presence").value,favorites:$("switchboard-favorites").checked};
  const slots=features.parking_slots||[],parking=PBXBoards.parkingView(data.parking,slots,(performance.now()-switchboardReadAt)/1000);
  const key=JSON.stringify([data,phone,filters,parking]);if(!force&&key===switchboardKey)return;switchboardKey=key;
  const rows=PBXBoards.people(data.directory,filters);
  const canDial=data.phone_ready&&phone?.canDial&&(phone.registration==="disconnected"||matched);
  const presenceLabels={idle:"Idle",busy:"Busy / ringing",unavailable:"Unavailable",unknown:"Unknown",private:"Private"};
  $("switchboard-count").textContent=rows.length+" / "+data.directory.length+" extensions";
  const list=$("switchboard-people");list.replaceChildren();
  for(const row of rows){
    const card=document.createElement("article");card.className="person-card";
    const heading=document.createElement("h3");heading.textContent=row.name;
    const number=document.createElement("span");number.className="person-number";
    number.textContent="Extension "+row.number+(row.number===data.extension?" · You":"")+(row.favorite?" · Favorite":"");
    const badge=document.createElement("span");badge.className="presence";badge.dataset.presence=Object.hasOwn(presenceLabels,row.presence)?row.presence:"unknown";badge.textContent=presenceLabels[badge.dataset.presence];
    const meta=document.createElement("div");meta.className="person-meta";
    const declared=document.createElement("span");declared.textContent="Declared: "+availabilityLabel(row.declared_availability);meta.append(declared);
    if(data.calendar_presence_enabled){const calendar=document.createElement("span");calendar.textContent="Calendar: "+({busy:"Busy",free:"Free"}[row.calendar_availability]||"—");meta.append(calendar);}
    const actions=document.createElement("div");actions.className="person-actions";
    if(data.phone_ready&&row.number!==data.extension&&/^[1-9][0-9]{2,3}$/.test(row.number)&&! /^(911|933|112|999|988)$/.test(row.number)){
      if(canDial){const b=button("Prepare call",()=>prepareBoardPhone("dial",row.number));b.dataset.switchboardDial=row.number;actions.append(b);}
      if(matched&&phone.transferTargets.includes(row.number)&&features.native_refer_targets?.includes(row.number)){
        const b=button("Review transfer",()=>prepareBoardPhone("transfer",row.number));b.dataset.switchboardTransfer=row.number;actions.append(b);
      }
    }
    card.append(heading,number,badge,meta,actions);list.append(card);
  }
  if(!rows.length){const empty=document.createElement("p");empty.className="empty";empty.textContent="No matching extensions.";list.append(empty);}
  const registration={registered:"Registered",connecting:"Connecting",disconnecting:"Disconnecting",disconnected:"Not connected"};
  const call={idle:"Ready",incoming:"Incoming call",outgoing:"Dialing",active:"Call active"};
  $("switchboard-phone-status").textContent=!data.phone_ready?"Browser phone unavailable until the current private WSS configuration is generated.":
    !phone?"Rebuild the phone bundle.":(registration[phone.registration]||"Phone unavailable")+(phone.registration==="registered"?" · "+(call[phone.call]||"Status unknown"):"")+
    (phone.registration==="registered"&&!matched?" · Configuration changed; reconnect.":"");
  $("switchboard-slots").replaceChildren();
  for(const n of slots){
    const state=parking.labels[n],label={occupied:"Occupied",empty:"Empty",unknown:"Unknown"}[state];
    const b=button(n,()=>prepareBoardPhone("retrieve",n));b.dataset.parkingSpace=n;b.dataset.occupancy=state;
    const caption=document.createElement("span");caption.textContent=label;b.append(caption);
    b.setAttribute("aria-label","Prepare retrieval from "+n+" · "+label);
    b.disabled=!(matched&&phone.parkingSlots.includes(n));$("switchboard-slots").append(b);
  }
  $("switchboard-parking-status").textContent=!slots.length?"":parking.known?
    "Observed "+new Date(data.parking.timestamp*1000).toLocaleTimeString()+" · occupancy can change before retrieval.":
    "Occupancy unknown · check the engine or use the announced slot.";
  $("switchboard-feature-status").textContent=!data.phone_ready?"Phone policy unavailable.":
    (features.parking_slots?.length||features.pickup||features.dtmf_transfer||features.native_refer_targets?.length)?"Assigned features only. Connect the phone to use enabled controls.":"No parking, pickup or transfer features assigned.";
  $("switchboard-pickup").hidden=!features.pickup;$("switchboard-pickup").disabled=!(matched&&phone.pickup);
  $("switchboard-park").hidden=!features.parking_targets?.length;$("switchboard-park").disabled=!(matched&&phone.park);
  $("switchboard-dtmf").hidden=!features.dtmf_transfer;$("switchboard-dtmf").disabled=!(matched&&phone.dtmf);
}
$("refresh-switchboard").addEventListener("click",openSwitchboard);
$("switchboard-search").addEventListener("input",()=>renderSwitchboard(true));
$("switchboard-presence").addEventListener("change",()=>renderSwitchboard(true));
$("switchboard-favorites").addEventListener("change",()=>renderSwitchboard(true));
$("switchboard-pickup").addEventListener("click",()=>prepareBoardPhone("pickup"));
$("switchboard-park").addEventListener("click",()=>prepareBoardPhone("park"));
$("switchboard-dtmf").addEventListener("click",()=>prepareBoardPhone("dtmf"));
window.addEventListener("pbx-phone-state",()=>renderSwitchboard());

let operationsSnapshot=null,operationsKey="",operationsReadAt=0,queueOperation=null,queueOperationNotice=null;
function resetOperationsData(){
  operationsSnapshot=null;operationsKey="";operationsReadAt=0;
  for(const id of ["operations-waiting","operations-longest","operations-idle","operations-paused"])$(id).textContent="—";
  $("queue-wallboard-table").replaceChildren();$("supervisor-table").replaceChildren();
  $("queue-wallboard-status").textContent="";$("supervisor-status").textContent="";
  $("operations-queue").replaceChildren(new Option("All enabled queues",""));$("operations-queue").disabled=true;
}
function clearOperations(){
  operationsPoll.stop();
  if(queueOperation){queueOperationNotice={session:queueOperation.scope.session,message:"An earlier queue action may have been submitted. Its result was not confirmed; refresh before retrying."};queueOperation.controller.abort();queueOperation=null;}
  $("operations-status").textContent="";$("supervisor-operation").textContent="";
}
function openOperations(){
  if(!boardCurrent(boardScope("operations_board")))return Promise.resolve();
  $("operations-status").textContent="Checking queue status…";
  $("supervisor-operation").textContent=queueOperationNotice?.session===token?queueOperationNotice.message:"";
  return operationsPoll.start(boardScope("operations_board"));
}
const operationsPoll=new PBXBoards.ForegroundPoll({
  active:scope=>boardCurrent(scope)&&["admin","operator"].includes(scope.actor.role),
  load:(scope,signal)=>boardRequest(scope,"/api/operations/queue-board",signal),
  value:data=>{
    if(!Number.isSafeInteger(data.revision)||data.wallboard?.revision!==data.revision||data.membership?.revision!==data.revision||!Array.isArray(data.wallboard.queues)||!Array.isArray(data.membership.agents))throw Error("Invalid queue report");
    operationsSnapshot=data;operationsReadAt=performance.now();
    $("operations-status").textContent="Revision "+data.revision+" · refreshed "+new Date().toLocaleTimeString()+" · refreshes every 5 seconds · "+(data.can_control?"Administrator controls":"View only");
    renderOperations();
  },
  unavailable:()=>{resetOperationsData();$("operations-status").textContent="Queue status unavailable. Refresh or sign in again.";},
  reset:resetOperationsData,delay:5000
});
function renderOperations(force=false){
  const data=operationsSnapshot;if(!data||!boardCurrent(boardScope("operations_board")))return;
  const wall=data.wallboard,members=data.membership,selector=$("operations-queue");
  const choices=PBXBoards.choices(data),previous=selector.value;
  if(selector.options.length!==choices.length+1||choices.some(([n,name],i)=>selector.options[i+1]?.value!==n||selector.options[i+1]?.textContent!==n+" · "+name)){
    selector.replaceChildren(new Option("All enabled queues",""),...choices.map(([n,name])=>new Option(n+" · "+name,n)));
    selector.value=choices.some(([n])=>n===previous)?previous:"";
  }
  selector.disabled=!choices.length;
  const q=selector.value,totals=PBXBoards.queueTotals(wall,q);
  $("operations-waiting").textContent=totals?.waiting??"—";$("operations-longest").textContent=totals?totals.waiting?totals.longest+" s":"—":"—";
  $("operations-idle").textContent=totals?.idle??"—";$("operations-paused").textContent=totals?.paused??"—";
  const reportTime=r=>r.timestamp?new Date(r.timestamp*1000).toLocaleTimeString():"—";
  $("queue-wallboard-status").textContent=wall.status==="ready"?"Observed "+reportTime(wall):wall.status==="disabled"?"No wallboard queues enabled":"Unavailable · generate and apply the current configuration";
  $("supervisor-status").textContent=members.status==="ready"?"Membership observed "+reportTime(members)+(data.can_control?" · changes require confirmation":" · view only"):
    members.status==="disabled"?"No administrator-controlled queues enabled":"Membership unavailable · generate and apply the current configuration";
  const key=JSON.stringify([data.revision,wall.status,wall.queues,members.status,members.agents,data.can_control,q,!!queueOperation]);
  if(!force&&key===operationsKey)return;operationsKey=key;
  table("queue-wallboard-table",["Queue","Waiting","Longest wait","Idle","Busy / ringing","Paused","Unavailable","Unknown","Logged out"],wall.status==="ready"?wall.queues.filter(r=>!q||r.queue===q).map(r=>[
    r.queue+" · "+r.name,r.waiting,r.waiting?r.longest_wait_seconds+" s":"—",r.agents.idle,r.agents.busy,r.agents.paused,r.agents.unavailable,r.agents.unknown,r.agents.logged_out]):[]);
  table("supervisor-table",["Queue","Agent","Membership","Actions"],members.agents.filter(r=>!q||r.queue===q).map(r=>[
    r.queue+" · "+r.queue_name,r.extension+" · "+r.name,({"logged-in":"Logged in","logged-out":"Logged out",paused:"Paused",unknown:"Unknown"})[r.membership]||"Unknown",
    PBXBoards.membershipActions(members,r,data.can_control,!!queueOperation).map(action=>button(({pause:"Pause",resume:"Resume",login:"Log in",logout:"Log out"})[action],
      ()=>runQueueOperation(data.revision,r.queue,r.extension,action)))]));
}
async function queueOperationRequest(op,path,method="GET",body){
  const controller=new AbortController();op.controller=controller;
  const timer=setTimeout(()=>controller.abort(),4500);
  try{if(queueOperation!==op||!boardCurrent(op.scope))throw Error("Workspace closed");return await boardRequest(op.scope,path,controller.signal,method,body);}
  finally{clearTimeout(timer);}
}
async function runQueueOperation(revision,queue,extension,action){
  const data=operationsSnapshot,scope=boardScope("operations_board");
  if(!data||queueOperation||!boardCurrent(scope)||scope.actor.role!=="admin"||revision!==data.revision||performance.now()-operationsReadAt>12000)return;
  const agent=data.membership.agents.find(a=>a.queue===queue&&a.extension===extension);
  if(!agent||!PBXBoards.membershipActions(data.membership,agent,data.can_control,false).includes(action))return;
  if(!confirm("Confirm "+action+" for extension "+extension+" in queue "+queue+"? This changes live queue membership."))return;
  if(!boardCurrent(scope)||queueOperation)return;
  const latest=operationsSnapshot,observed=latest?.membership.agents.find(a=>a.queue===queue&&a.extension===extension);
  if(!latest||latest.revision!==revision||performance.now()-operationsReadAt>12000||!observed||
      observed.membership!==agent.membership||!PBXBoards.membershipActions(latest.membership,observed,latest.can_control,false).includes(action)){
    queueOperationNotice={session:scope.session,message:"Queue status changed during confirmation. Review the refreshed state before retrying."};
    void openOperations();return;
  }
  const op={scope,controller:new AbortController()};queueOperation=op;
  const current=()=>queueOperation===op&&boardCurrent(scope);
  function outcome(message){
    if(current()){queueOperationNotice={session:scope.session,message};$("supervisor-operation").textContent=message;}
  }
  renderOperations(true);outcome("Submitting queue operation…");
  try{
    const result=await queueOperationRequest(op,"/api/supervisor/actions","POST",{revision,queue,extension,action});
    if(!current())return;
    if(!/^[a-f0-9]{32}$/.test(result.id))throw Error("Invalid receipt");
    outcome("Submitted. Waiting for engine verification…");
    let status="submitted";
    for(let i=0;i<12&&current();i++){
      await new Promise(resolve=>setTimeout(resolve,2500));if(!current())return;
      const receipt=await queueOperationRequest(op,"/api/supervisor/actions/"+result.id);
      status=receipt.status;if(!["submitted","processing"].includes(status))break;
    }
    const verified=status==="verified";
    outcome(verified?"Queue operation verified by the engine.":"Queue operation not confirmed ("+(["not-member","unverified","stale","expired","submitted","processing"].includes(status)?status:"unknown")+"). Refresh before retrying.");
  }catch(_){outcome("Queue operation not confirmed. It may have been submitted; refresh before retrying.");}
  finally{
    if(queueOperation===op){queueOperation=null;if(boardCurrent(scope))await openOperations();}
  }
}
$("refresh-operations").addEventListener("click",openOperations);
$("operations-queue").addEventListener("change",()=>renderOperations(true));
document.addEventListener("visibilitychange",()=>{
  if(document.hidden){switchboardPoll.stop();clearOperations();if(!$("switchboard").hidden)$("switchboard-status").textContent="Paused while tab is hidden.";if(!$("operations_board").hidden)$("operations-status").textContent="Paused while tab is hidden.";}
  else if(token){if(!$("switchboard").hidden)void openSwitchboard();if(!$("operations_board").hidden)void openOperations();}
});
window.addEventListener("pagehide",()=>{clearSwitchboard();clearOperations();queueOperationNotice=null;});
