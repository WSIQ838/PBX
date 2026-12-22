// Real browser UI smoke test, restricted to the disposable preview-only job.
import {spawn,execFileSync} from "node:child_process";
import {mkdtemp,readFile,rm} from "node:fs/promises";
import {tmpdir} from "node:os";
import {join} from "node:path";
import assert from "node:assert/strict";
import {createHash,X509Certificate,generateKeyPairSync} from "node:crypto";

if(process.env.GITHUB_ACTIONS!=="true"||process.env.PBX_DISPOSABLE_MESSAGING_UI!=="1"||
   !/^pbx-ci-inbox-[0-9]+-[0-9]+$/.test(process.env.COMPOSE_PROJECT_NAME||"")||
   process.env.PBX_MESSAGING_MODE!=="preview")throw Error("Disposable preview UI fixture required");
const fixture=JSON.parse(await readFile("/tmp/pbx-ci-personal-sms-ui.json","utf8"));
assert.equal(fixture.username,"ci-owner");
assert.match(fixture.password,/^[a-f0-9]{48}$/);
assert.match(fixture.otherPassword,/^[a-f0-9]{48}$/);
assert.equal(fixture.peer,"+12025550101");
const cert=new X509Certificate(await readFile("tls/admin.crt"));
assert.ok(cert.checkIP("127.0.0.1"));
const pin=createHash("sha256").update(cert.publicKey.export({type:"spki",format:"der"})).digest("base64");
let binary;
for(const name of ["google-chrome","chromium","chromium-browser"]){
  try{binary=execFileSync("which",[name],{encoding:"utf8"}).trim();break;}catch{}
}
assert.ok(binary,"Chrome/Chromium required");
const profile=await mkdtemp(join(tmpdir(),"pbx-ci-sms-ui-"));
const chrome=spawn(binary,["--headless=new","--no-first-run","--no-default-browser-check","--disable-background-networking",
  "--disable-component-update","--ignore-certificate-errors-spki-list="+pin,"--remote-debugging-address=127.0.0.1",
  "--remote-debugging-port=0","--user-data-dir="+profile,"about:blank"],{stdio:"ignore",detached:true});
let ws,sequence=0;
const pending=new Map();
const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
async function until(fn,label){
  const until=Date.now()+20000;
  while(Date.now()<until){
    if(chrome.exitCode!==null)throw Error("Fixture browser exited");
    try{if(await fn())return;}catch(err){if(err.message!=="CDP rejected command")throw err;}
    await sleep(200);
  }
  throw Error("Timed out: "+label);
}
function command(method,params={}){
  const id=++sequence;
  const result=new Promise((resolve,reject)=>{
    const timer=setTimeout(()=>{pending.delete(id);reject(Error("CDP command timeout"));},10000);
    pending.set(id,{resolve,reject,timer});
  });
  ws.send(JSON.stringify({id,method,params}));
  return result;
}
async function evaluate(expression){
  const res=await command("Runtime.evaluate",{expression,returnByValue:true,awaitPromise:true});
  if(res.exceptionDetails)throw Error("Browser fixture JavaScript failed");
  return res.result?.value;
}
try{
  let port;
  await until(async()=>{try{port=Number((await readFile(join(profile,"DevToolsActivePort"),"utf8")).split("\n")[0]);return port;}catch{return false;}},"local DevTools");
  const targets=await (await fetch("http://127.0.0.1:"+port+"/json/list")).json();
  const target=targets.find(x=>x.type==="page"&&x.url==="about:blank");
  assert.ok(target);
  const url=new URL(target.webSocketDebuggerUrl);
  assert.equal(url.protocol,"ws:");assert.equal(url.hostname,"127.0.0.1");assert.equal(Number(url.port),port);
  ws=new WebSocket(url);
  await new Promise((resolve,reject)=>{ws.addEventListener("open",resolve,{once:true});ws.addEventListener("error",reject,{once:true});});
  ws.addEventListener("message",event=>{
    const message=JSON.parse(event.data),entry=pending.get(message.id);
    if(!entry)return;
    pending.delete(message.id);clearTimeout(entry.timer);
    if(message.error)entry.reject(Error("CDP rejected command"));else entry.resolve(message.result);
  });
  await command("Page.enable");await command("Runtime.enable");
  await command("Page.navigate",{url:"https://127.0.0.1:8445/"});
  await until(()=>evaluate("document.readyState==='complete'&&typeof signIn==='function'&&Boolean(document.getElementById('account-login'))"),"login UI");
  await evaluate(`(()=>{const f=document.getElementById("account-login");f.elements.username.value=${JSON.stringify(fixture.username)};f.elements.password.value=${JSON.stringify(fixture.password)};f.requestSubmit();})()`);
  await until(()=>evaluate("!document.getElementById('shell').hidden"),"named user sign in");
  await evaluate("document.querySelector('[data-page=personal_sms]').click()");
  await until(()=>evaluate("!document.getElementById('personal-sms-active').hidden && document.getElementById('personal-sms-status').textContent.includes('Preview only')"),"dedicated preview UI");
  await evaluate(`(()=>{const s=document.getElementById("personal-sms-peer");s.value=${JSON.stringify(fixture.peer)};s.dispatchEvent(new Event("change"));})()`);
  await until(()=>evaluate("document.getElementById('personal-sms-thread').textContent.includes('New synthetic incoming user message')"),"new synthetic incoming displayed");
  assert.equal(await evaluate("document.getElementById('personal-sms-thread').textContent.includes('<b>New user preview</b>')"),true);
  assert.equal(await evaluate("Boolean(document.querySelector('#personal-sms-thread tbody b'))"),false);
  assert.equal(await evaluate("document.getElementById('personal-sms-thread').textContent.includes('Disposable synthetic inbox message')"),false);
  await evaluate(`(()=>{const f=document.getElementById("personal-sms-form");f.elements.body.value="Browser-only synthetic preview";f.elements.confirmed.checked=true;f.requestSubmit();})()`);
  await until(()=>evaluate("document.getElementById('personal-sms-thread').textContent.includes('Browser-only synthetic preview')"),"explicit UI preview appears");
  await evaluate("document.querySelector('[data-page=portal]').click()");
  assert.equal(await evaluate("document.getElementById('personal-sms-active').hidden && document.getElementById('personal-sms-thread').textContent==='' && document.getElementById('personal-sms-form').elements.body.value===''"),true);
  await until(()=>evaluate("!document.getElementById('calendar-presence-panel').hidden && document.getElementById('calendar-presence-status').textContent==='No active calendar connector.'"),"calendar connector available");
  await evaluate("document.getElementById('calendar-presence-consent').click();document.getElementById('calendar-presence-issue').click()");
  await until(()=>evaluate("!document.getElementById('calendar-presence-secret-panel').hidden && /^pbxcal_[A-Za-z0-9_-]{43}$/.test(document.getElementById('calendar-presence-secret').value)"),"one-time calendar credential");
  const publishResult=await evaluate(`(async()=>{
    const raw=document.getElementById('calendar-presence-secret').value;
    const response=await fetch('/api/calendar-presence',{method:'POST',headers:{Authorization:'Bearer '+raw,'Content-Type':'application/json'},body:JSON.stringify({status:'busy',ttl_seconds:900})});
    return {status:response.status,result:await response.json()};
  })()`);
  assert.deepEqual(publishResult,{status:200,result:{accepted:true}});
  await evaluate("document.querySelector('[data-page=personal_sms]').click()");
  assert.equal(await evaluate("document.getElementById('calendar-presence-secret').value===''&&document.getElementById('calendar-presence-secret-panel').hidden"),true);
  console.log("Native browser calendar connector: explicit consent, scoped one-time token, busy signal and navigation cleanup passed");
  await evaluate("document.getElementById('logout').click()");
  await until(()=>evaluate("document.readyState==='complete'&&Boolean(document.getElementById('login'))&&!document.getElementById('login').hidden"),"logout");
  console.log("Native browser dedicated SMS preview: named user UI, exact correspondent, literal inbound/outbound display, explicit submission and page cleanup passed");
  // Reuse the disposable HTTPS browser for the administrator's static
  // booking import. Inspect only the exact synthetic preview request body.
  const admin=(await readFile(".env","utf8")).split(/\r?\n/).find(x=>x.startsWith("PBX_ADMIN_TOKEN="))?.slice("PBX_ADMIN_TOKEN=".length);
  assert.match(admin,/^[a-f0-9]{64}$/);
  await evaluate(`(()=>{document.getElementById("token").value=${JSON.stringify(admin)};document.getElementById("login-form").requestSubmit();})()`);
  await until(()=>evaluate("!document.getElementById('shell').hidden && !!document.querySelector('#conferences form')"),"administrator conference editor");
  await evaluate("document.querySelector('[data-page=branch_fleet]').click()");
  await until(()=>evaluate("!document.getElementById('fleet-editor').hidden"),"enabled branch fleet editor");
  await evaluate(`(()=>{const f=document.getElementById('fleet-form');f.elements.name.value='Synthetic browser branch';f.elements.expected_phones.value='2';const old=window.confirm;window.confirm=()=>true;f.requestSubmit();window.confirm=old;})()`);
  await until(()=>evaluate("!document.getElementById('fleet-secret-panel').hidden && document.getElementById('fleet-secret').type==='password'"),"one-time masked branch credential");
  await until(()=>evaluate("document.getElementById('fleet-table').textContent.includes('Waiting for report')"),"waiting branch registry row");
  const fleetPublished=await evaluate(`(async()=>{const raw=document.getElementById('fleet-secret').value;if(!/^pbxbranch_[A-Za-z0-9_-]{43}$/.test(raw))return false;
    const response=await fetch('/api/branch-fleet/publish',{method:'POST',headers:{Authorization:'Bearer '+raw,'Content-Type':'application/json'},body:JSON.stringify({sampled_at:Math.floor(Date.now()/1000),expected_phones:2,upstream_registered:2,desk_contacts:2,active_channels:0,active_calls:0,deployment:{snapshot:"a".repeat(32),generation:2}})});
    return response.ok&&(await response.json()).accepted;})()`);
  assert.equal(fleetPublished,true);
  await evaluate("document.getElementById('fleet-refresh').click()");
  await until(()=>evaluate("document.getElementById('fleet-table').textContent.includes('Healthy')"),"central branch fleet observation");
  assert.equal(await evaluate("document.getElementById('fleet-table').textContent.includes('generation 2')"),true);
  await evaluate("document.getElementById('fleet-reveal').click()");
  assert.equal(await evaluate("document.getElementById('fleet-secret').type==='text'"),true);
  await evaluate("document.querySelector('[data-page=overview]').click()");
  assert.equal(await evaluate("document.getElementById('fleet-secret').value===''&&document.getElementById('fleet-secret-panel').hidden&&document.getElementById('delivery-panel').hidden"),true);
  await evaluate("document.querySelector('[data-page=branch_fleet]').click()");
  await until(()=>evaluate("document.getElementById('fleet-table').textContent.includes('Healthy')"),"branch fleet reload");
  await until(()=>evaluate("!document.getElementById('delivery-panel').hidden&&document.getElementById('delivery-table').textContent.includes('Synthetic browser branch')"),"delivery metadata panel");
  assert.equal(await evaluate("document.getElementById('delivery-table').textContent.includes('generation 2')"),true);
  const recipientPub=generateKeyPairSync("x25519").publicKey.export({type:"spki",format:"der"}).subarray(-32).toString("base64url");
  const signerPub=generateKeyPairSync("ed25519").publicKey.export({type:"spki",format:"der"}).subarray(-32).toString("base64url");
  assert.equal(await evaluate(`(async()=>{const data=await request('/api/branch-delivery');const site=data.sites.find(s=>s.name==='Synthetic browser branch');
    const grant=await request('/api/branch-delivery/enroll','POST',{identifier:site.identifier,site_version:site.site_version,revision:site.revision,recipient:${JSON.stringify(recipientPub)},signer:${JSON.stringify(signerPub)},confirmed:true});
    return /^pbxdelivery_[A-Za-z0-9_-]{43}$/.test(grant.credential)&&!document.getElementById('delivery-panel').textContent.includes(grant.credential);})()`),true);
  await evaluate("document.getElementById('fleet-refresh').click()");
  await until(()=>evaluate("Boolean([...document.querySelectorAll('#delivery-table button')].find(x=>x.textContent==='Revoke retrieval'))"),"active delivery grant shown");
  await evaluate(`(()=>{const b=[...document.querySelectorAll('#delivery-table button')].find(x=>x.textContent==='Revoke retrieval');const old=window.confirm;window.confirm=()=>true;b.click();window.confirm=old;})()`);
  await until(()=>evaluate("document.getElementById('delivery-table').textContent.includes('Unavailable')&&!document.querySelector('#delivery-table button')"),"delivery grant revoked");
  console.log("Native browser encrypted delivery metadata, separate grant and revoke passed");
  await evaluate(`(()=>{const b=[...document.querySelectorAll('#fleet-table button')].find(x=>x.textContent==='Revoke');const old=window.confirm;window.confirm=()=>true;b.click();window.confirm=old;})()`);
  await until(()=>evaluate("document.getElementById('fleet-table').textContent.includes('Credential revoked')"),"branch credential revoked");
  assert.equal(await evaluate("!document.getElementById('fleet-table').textContent.includes('generation 2')"),true);
  console.log("Native browser branch enrollment, masked credential, aggregate health, navigation cleanup and revocation passed");

  await evaluate(`(()=>{
    document.querySelector('[data-page=provisioning]').click();
    const select=document.getElementById('bulk-rotation-extensions');
    for(const o of select.options)o.selected=['101','102'].includes(o.value);
    select.dispatchEvent(new Event('change'));
    document.getElementById('bulk-rotation-preview').click();
  })()`);
  await until(()=>evaluate("!document.getElementById('bulk-rotation-commit').disabled&&document.querySelectorAll('#bulk-rotation-results tbody tr').length===2"),"exact bulk SIP rotation preview");
  assert.deepEqual(await evaluate("[...document.querySelectorAll('#bulk-rotation-results tbody tr')].map(r=>r.cells[0].textContent)"),["101","102"]);
  assert.equal(await evaluate(`(()=>{const old=window.confirm;let asked=false;window.confirm=()=>{asked=true;return false};document.getElementById('bulk-rotation-commit').click();window.confirm=old;return asked&&document.getElementById('bulk-rotation-secrets').hidden})()`),true,"Bulk rotation requires explicit confirmation");
  await evaluate("document.querySelector('[data-page=messaging]').click()");
  assert.equal(await evaluate("document.getElementById('bulk-rotation-results').childElementCount===0&&document.getElementById('bulk-rotation-secrets').hidden"),true,"Navigation clears bulk rotation preview");
  console.log("Native browser exact bulk SIP rotation preview, cancellation and navigation cleanup passed");
  await until(()=>evaluate("!document.getElementById('messaging-form').hidden && document.getElementById('messaging-form').elements.sender.value==='+12025550104'"),"secondary sender available while primary is assigned");
  assert.deepEqual(await evaluate("[...document.getElementById('messaging-form').elements.sender.options].map(o=>o.value)"),["+12025550104"]);
  assert.deepEqual(await evaluate("[...document.getElementById('messaging-form').elements.to.options].map(o=>o.value)"),["+12025550103"]);
  await evaluate(`(()=>{const f=document.getElementById('messaging-form');f.elements.body.value='Browser secondary preview';f.elements.confirmed.checked=true;f.requestSubmit();})()`);
  await until(()=>evaluate("document.getElementById('notice').textContent.includes('Message attempt: preview') && !document.getElementById('messaging-submit').disabled"),"secondary browser preview submitted");
  await evaluate(`(()=>{const f=document.getElementById('conversation-filter');f.elements.sender.value='+12025550104';f.elements.sender.dispatchEvent(new Event('change'));f.requestSubmit();})()`);
  await until(()=>evaluate("document.getElementById('conversation-table').textContent.includes('Browser secondary preview')"),"secondary exact browser conversation");
  assert.equal(await evaluate("document.getElementById('conversation-table').textContent.includes('New synthetic incoming user message')"),false);
  console.log("Native browser multi-line administrator: scoped sender and peer selectors, preview and exact conversation passed");

  await evaluate(`(()=>{
    document.querySelector('[data-page=conferences]').click();
    const form=document.querySelector('#conferences form');
    form.elements.join_timezone.value='America/Los_Angeles';
    const raw=window.fetch.bind(window);
    window.ciCalendarPayload=null;
    window.fetch=(path,options)=>{if(path==='/api/conference-bookings/preview-calendar')window.ciCalendarPayload=JSON.parse(options.body);return raw(path,options);};
    const content=['BEGIN:VCALENDAR','VERSION:2.0','PRODID:-//Synthetic//EN','BEGIN:VEVENT','UID:private-fixture','SUMMARY:Private synthetic event title','ATTENDEE:mailto:private@example.invalid','DTSTART:20270307T170000Z','DTEND:20270307T180000Z','RRULE:FREQ=WEEKLY;COUNT=3','END:VEVENT','END:VCALENDAR'].join(String.fromCharCode(13,10));
    const transfer=new DataTransfer();transfer.items.add(new File([content],'synthetic.ics',{type:'text/calendar'}));
    const panel=[...form.querySelectorAll('.panel')].find(p=>p.querySelector('h3')?.textContent==='Import calendar booking windows');
    const file=panel.querySelector('input[type=file]');file.files=transfer.files;file.dispatchEvent(new Event('change'));
    [...panel.querySelectorAll('button')].find(b=>b.textContent==='Preview local calendar').click();
  })()`);
  await until(()=>evaluate("[...document.querySelectorAll('#conferences button')].some(b=>b.textContent==='Merge reviewed windows'&&!b.disabled)"),"reviewed booking preview");
  assert.deepEqual(await evaluate("window.ciCalendarPayload"),{windows:[7,14,21].map(day=>({start:Date.parse("2027-03-"+String(day).padStart(2,"0")+"T17:00Z")/1000,end:Date.parse("2027-03-"+String(day).padStart(2,"0")+"T18:00Z")/1000})),timezone:"America/Los_Angeles",existing:[]});
  assert.equal(await evaluate("document.querySelector('#conferences form').elements.bookings.value"),"");
  await evaluate("[...document.querySelectorAll('#conferences button')].find(b=>b.textContent==='Merge reviewed windows').click()");
  assert.equal(await evaluate("document.querySelector('#conferences form').elements.bookings.value"),"2027-03-07T09:00,2027-03-07T10:00\n2027-03-14T10:00,2027-03-14T11:00\n2027-03-21T10:00,2027-03-21T11:00");
  console.log("Native browser bounded weekly booking import: exact UTC-only preview payload and DST conversion, local-time review, explicit merge into unsaved form and no metadata upload passed");
  await evaluate("document.querySelector('[data-page=messaging]').click()");
  await until(()=>evaluate("!document.getElementById('line-owner-panel').hidden && [...document.getElementById('line-owner-select').options].some(o=>o.value==='+12025550104')"),"administrator line assignments");
  await evaluate(`(()=>{const choice=document.getElementById('line-owner-select');choice.value='+12025550104';choice.dispatchEvent(new Event('change'));const f=document.getElementById('line-owner-form');f.elements.username.value='ci-other';f.elements.extension.value='102';f.elements.confirmed.checked=true;f.requestSubmit();})()`);
  await until(()=>evaluate("document.getElementById('line-owner-status').textContent.includes('ci-other / 102') && document.getElementById('messaging-form').hidden"),"secondary user assigned; both admin send lines blocked");
  await evaluate("document.getElementById('logout').click()");
  await until(()=>evaluate("document.readyState==='complete'&&typeof signIn==='function'&&!document.getElementById('login').hidden"),"administrator logout");
  await evaluate(`(()=>{const f=document.getElementById('account-login');f.elements.username.value='ci-other';f.elements.password.value=${JSON.stringify(fixture.otherPassword)};f.requestSubmit();})()`);
  await until(()=>evaluate("!document.getElementById('shell').hidden"),"secondary user login");
  await evaluate("document.querySelector('[data-page=portal]').click()");
  await until(()=>evaluate("Array.from(document.querySelectorAll('#portal-directory tbody tr')).some(row=>row.cells[0].textContent==='101'&&row.cells[4].textContent==='Busy')"),"second user's scoped calendar busy status");
  await until(()=>evaluate("document.getElementById('calendar-presence-status').textContent==='No active calendar connector.'"),"second user has no connector");
  assert.equal(await evaluate("document.getElementById('calendar-presence-secret').value"),"");
  await evaluate("document.querySelector('[data-page=personal_sms]').click()");
  await until(()=>evaluate("!document.getElementById('personal-sms-active').hidden && document.getElementById('personal-sms-status').textContent.includes('+12025550104')"),"secondary user's dedicated line");
  assert.deepEqual(await evaluate("[...document.getElementById('personal-sms-peer').options].map(o=>o.value)"),["","+12025550103"]);
  await evaluate(`(()=>{const s=document.getElementById('personal-sms-peer');s.value='+12025550103';s.dispatchEvent(new Event('change'));})()`);
  await until(()=>evaluate("!!document.querySelector('#personal-sms-thread .empty')"),"secondary user cannot read former administrator history");
  await evaluate(`(()=>{const f=document.getElementById('personal-sms-form');f.elements.body.value='Second assigned user browser preview';f.elements.confirmed.checked=true;f.requestSubmit();})()`);
  await until(()=>evaluate("document.getElementById('personal-sms-thread').textContent.includes('Second assigned user browser preview')"),"secondary user preview");
  assert.equal(await evaluate("document.getElementById('personal-sms-thread').textContent.includes('Browser secondary preview')"),false);
  assert.equal(await evaluate("document.getElementById('personal-sms-thread').textContent.includes('New synthetic incoming user message')"),false);
  await evaluate("document.getElementById('logout').click()");
  console.log("Native browser two dedicated lines: assign secondary with exact user, deny all admin origination, second user sees only scoped new history, preview and primary isolation passed");


}finally{
  if(ws)ws.close();
  for(const x of pending.values())clearTimeout(x.timer);
  try{process.kill(-chrome.pid,"SIGTERM");}catch{}
  await sleep(200);
  try{process.kill(-chrome.pid,"SIGKILL");}catch{}
  await rm(profile,{recursive:true,force:true}).catch(()=>{});
}
