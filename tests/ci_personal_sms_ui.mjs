// Real browser UI smoke test, restricted to the disposable preview-only job.
import {spawn,execFileSync} from "node:child_process";
import {mkdtemp,readFile,rm} from "node:fs/promises";
import {tmpdir} from "node:os";
import {join} from "node:path";
import assert from "node:assert/strict";
import {createHash,X509Certificate} from "node:crypto";

if(process.env.GITHUB_ACTIONS!=="true"||process.env.PBX_DISPOSABLE_MESSAGING_UI!=="1"||
   !/^pbx-ci-inbox-[0-9]+-[0-9]+$/.test(process.env.COMPOSE_PROJECT_NAME||"")||
   process.env.PBX_MESSAGING_MODE!=="preview")throw Error("Disposable preview UI fixture required");
const fixture=JSON.parse(await readFile("/tmp/pbx-ci-personal-sms-ui.json","utf8"));
assert.equal(fixture.username,"ci-owner");
assert.match(fixture.password,/^[a-f0-9]{48}$/);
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
  await until(()=>evaluate("Boolean(document.getElementById('account-login'))"),"login UI");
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
  await evaluate("document.getElementById('logout').click()");
  await until(()=>evaluate("Boolean(document.getElementById('login'))&&!document.getElementById('login').hidden"),"logout");
  console.log("Native browser dedicated SMS preview: named user UI, exact correspondent, literal inbound/outbound display, explicit submission and page cleanup passed");
}finally{
  if(ws)ws.close();
  for(const x of pending.values())clearTimeout(x.timer);
  try{process.kill(-chrome.pid,"SIGTERM");}catch{}
  await sleep(200);
  try{process.kill(-chrome.pid,"SIGKILL");}catch{}
  await rm(profile,{recursive:true,force:true}).catch(()=>{});
}
