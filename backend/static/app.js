"use strict";
const $ = id => document.getElementById(id);
let token = "", state = null, busy = false;

const titles = {overview:"Overview", extensions:"Extensions", trunk:"SIP trunk", inbound:"Inbound routes", outbound:"Outbound routes", deploy:"Deployment"};
function notice(message, error=false) {
  $("notice").hidden = false; $("notice").textContent = message;
  $("notice").classList.toggle("error", error);
}
async function request(path, method="GET", data) {
  const response = await fetch(path, {method, headers:{Authorization:"Bearer "+token, ...(data ? {"Content-Type":"application/json"} : {})}, ...(data ? {body:JSON.stringify(data)} : {})});
  let body; try { body = await response.json(); } catch (_) { throw Error("Unexpected server response"); }
  if (!response.ok) {
    const detail = body.detail;
    throw Error(Array.isArray(detail) ? detail.map(x=>x.field+": "+x.message).join("\n") : (typeof detail==="string" ? detail : "Request failed"));
  }
  return body;
}
function showPage(page) {
  document.querySelectorAll(".page").forEach(el=>el.hidden=el.id!==page);
  document.querySelectorAll("nav button").forEach(el=>el.classList.toggle("active",el.dataset.page===page));
  $("heading").textContent=titles[page]; $("notice").hidden=true;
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
  set("extension-form",{number:e.number,name:e.name,password:""});$("extension-form").elements.number.readOnly=true;
  $("ext-title").textContent="Edit extension "+e.number;$("ext-help").textContent="Leave password blank to keep the current SIP password.";
}
function syncTrunkMode(){
  const reg=$("trunk-form").elements.mode.value==="registration";
  document.querySelectorAll(".reg-field").forEach(x=>{x.hidden=!reg;x.querySelector("input").disabled=!reg;});
}
function render() {
  const c=state.config;
  $("ext-count").textContent=c.extensions.length;$("trunk-count").textContent=c.trunk?1:0;$("in-count").textContent=c.inbound.length;$("out-count").textContent=c.outbound.length;
  const msg=state.generated_revision===state.revision?"Current revision "+state.revision+" generated. Engine application not verified.":"Revision "+state.revision+" has not been generated.";
  $("config-status").textContent=msg;$("deploy-status").textContent=msg;
  $("network-status").textContent="Advertised SIP host: "+(state.network.external_host||"not configured")+" · port "+state.network.sip_port+". Internal lab only until network validation.";
  table("ext-table",["Extension","Name","Actions"],c.extensions.map(e=>[e.number,e.name,[button("Edit",()=>editExtension(e)),button("Remove",()=>{if(confirm("Remove extension "+e.number+"?")) save(d=>d.extensions=d.extensions.filter(x=>x.number!==e.number));},"danger")]]));
  table("in-table",["DID","Extension","Actions"],c.inbound.map(r=>[r.did,r.extension,[button("Remove",()=>save(d=>d.inbound=d.inbound.filter(x=>x.did!==r.did)),"danger")]]));
  table("out-table",["Extension","Dialed number","Provider destination","Actions"],c.outbound.map(r=>[r.extension,r.dial,r.destination,[button("Remove",()=>save(d=>d.outbound=d.outbound.filter(x=>x.extension!==r.extension||x.dial!==r.dial)),"danger")]]));
  for(const id of ["in-form","out-form"]){
    const s=$(id).elements.extension;s.replaceChildren();
    if(!c.extensions.length){const opt=document.createElement("option");opt.value="";opt.textContent="Create an extension first";s.append(opt);}
    c.extensions.forEach(e=>{const opt=document.createElement("option");opt.value=e.number;opt.textContent=e.number+" — "+e.name;s.append(opt);});
  }
  $("trunk-form").reset();
  if(c.trunk)set("trunk-form",{...c.trunk,source_ips:c.trunk.source_ips.join(", "),password:""});
  $("trunk-status").textContent=c.trunk?"Configured":"Not configured";syncTrunkMode();resetExtension();
}
function setBusy(value){
  busy=value; document.querySelectorAll("form button[type=submit], #refresh, #generate").forEach(b=>b.disabled=value);
}
async function save(change){
  if(busy)return;setBusy(true);
  try{const config=structuredClone(state.config);change(config);state=await request("/api/state","PUT",{revision:state.revision,config});render();notice("Saved. Generate a snapshot in Deployment, then restart Asterisk to apply.");}
  catch(err){notice(err.message,true);}finally{setBusy(false);}
}
$("login-form").addEventListener("submit",async event=>{
  event.preventDefault();token=$("token").value;
  try{state=await request("/api/state");$("token").value="";$("login").hidden=true;$("shell").hidden=false;render();showPage("overview");}
  catch(err){token="";$("login-error").textContent=err.message;}
});
$("logout").addEventListener("click",()=>location.reload());
document.querySelectorAll("[data-page]").forEach(b=>b.addEventListener("click",()=>showPage(b.dataset.page)));
document.querySelectorAll("[data-go]").forEach(b=>b.addEventListener("click",()=>showPage(b.dataset.go)));
$("refresh").addEventListener("click",async()=>{if(busy)return;setBusy(true);try{state=await request("/api/state");render();notice("Refreshed.");}catch(err){notice(err.message,true);}finally{setBusy(false);}});
$("extension-form").addEventListener("submit",event=>{event.preventDefault();const fields=data("extension-form");save(d=>{const i=d.extensions.findIndex(x=>x.number===fields.number);if(i<0)d.extensions.push(fields);else d.extensions[i]=fields;});});
$("ext-reset").addEventListener("click",resetExtension);
$("make-password").addEventListener("click",()=>{
  const bytes=crypto.getRandomValues(new Uint8Array(24));
  $("extension-form").elements.password.value=Array.from(bytes,b=>b.toString(16).padStart(2,"0")).join("");
  $("extension-form").elements.password.type="text";$("show-password").textContent="Hide password";
});
$("show-password").addEventListener("click",()=>{const f=$("extension-form").elements.password;f.type=f.type==="password"?"text":"password";$("show-password").textContent=f.type==="password"?"Show password":"Hide password";});
$("trunk-form").elements.mode.addEventListener("change",syncTrunkMode);
$("trunk-form").addEventListener("submit",event=>{event.preventDefault();const t=data("trunk-form");t.port=Number(t.port);t.source_ips=t.source_ips.split(",").map(s=>s.trim()).filter(Boolean);if(t.mode==="ip"){t.username="";t.password="";t.contact_user="";}save(d=>d.trunk=t);});
$("remove-trunk").addEventListener("click",()=>{if(confirm("Remove trunk? Remove dependent inbound and outbound routes first."))save(d=>d.trunk=null);});
$("in-form").addEventListener("submit",event=>{event.preventDefault();const r=data("in-form");save(d=>{d.inbound=d.inbound.filter(x=>x.did!==r.did);d.inbound.push(r);});});
$("out-form").addEventListener("submit",event=>{event.preventDefault();const r=data("out-form");save(d=>{d.outbound=d.outbound.filter(x=>x.extension!==r.extension||x.dial!==r.dial);d.outbound.push(r);});});
$("generate").addEventListener("click",async()=>{if(busy)return;setBusy(true);try{state=await request("/api/generate","POST",{revision:state.revision});render();notice("Snapshot generated. Restart Asterisk manually when safe.");}catch(err){notice(err.message,true);}finally{setBusy(false);}});
