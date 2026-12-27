// Only disposable CI: real Chrome + PBX web UI, fake microphone, private
// certificate SPKI pins. No production sessions, devices or external network
// targets. Mixed mode uses only a loopback TLS/SDES fixture. Verify observed
// DTLS connection and bidirectional RTP counters.
import {spawn,execFileSync} from "node:child_process";
import {mkdtemp,readFile,rm} from "node:fs/promises";
import {tmpdir} from "node:os";
import {join} from "node:path";
import assert from "node:assert/strict";
import {relayMediaPacketCount} from "./ci_turn_counter.mjs";
import {createHash, createHmac, X509Certificate} from "node:crypto";

const origin="https://127.0.0.1:8445";
const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
if(process.env.GITHUB_ACTIONS!=="true" || process.env.PBX_DISPOSABLE_BROWSER!=="1" ||
   !/^pbx-ci-webphone-[0-9]+-[0-9]+$/.test(process.env.COMPOSE_PROJECT_NAME||""))
  throw Error("Refusing to run outside the disposable browser CI fixture");
const expectRelay=process.env.PBX_BROWSER_EXPECT_RELAY==="1";
const expectMixed=process.env.PBX_BROWSER_EXPECT_MIXED==="1";
assert.ok(!expectMixed||!expectRelay,"Mixed carrier fixture must use private direct ICE");
const composeFiles=["-f","compose.yaml","-f","compose.webrtc.yaml",...(expectMixed?["-f","compose.webrtc-carrier.yaml","-f","compose.webrtc-desk.yaml","-f","compose.mixed-ci.yaml"]:[])];
if(expectRelay)assert.equal(process.env.PBX_TURN_URL,"turns:relay.example.test:5349?transport=tcp");
if(typeof WebSocket!=="function")throw Error("Node built-in WebSocket support is required");
const fixture=JSON.parse(await readFile("/tmp/pbx-ci-web-echo.json","utf8"));
assert.deepEqual(Object.keys(fixture).sort(),["account","admin_account","chat_account","operator_account","sip","username"]);
assert.equal(fixture.username,"web-user");
assert.match(fixture.account,/^[A-Za-z0-9_-]{32}$/);
assert.match(fixture.chat_account,/^[A-Za-z0-9_-]{32}$/);
assert.match(fixture.operator_account,/^[A-Za-z0-9_-]{32}$/);
assert.match(fixture.admin_account,/^[A-Za-z0-9_-]{32}$/);
assert.match(fixture.sip,/^[a-f0-9]{48}$/);
const pins=[];
for(const file of ["tls/admin.crt","tls/sip.crt"]){
  const cert=new X509Certificate(await readFile(file));
  assert.ok(cert.checkIP(file.endsWith("admin.crt")?"127.0.0.1":"10.77.88.1"));
  pins.push(createHash("sha256").update(cert.publicKey.export({type:"spki",format:"der"})).digest("base64"));
}
let binary;
for(const name of ["google-chrome","chromium","chromium-browser"]){
  try{binary=execFileSync("which",[name],{encoding:"utf8"}).trim();break;}catch{}
}
assert.ok(binary,"Chrome/Chromium must be installed on the disposable runner");
const profile=await mkdtemp(join(tmpdir(),"pbx-ci-chrome-"));
const chrome=spawn(binary,[
  "--headless=new","--no-first-run","--no-default-browser-check",
  "--disable-background-networking","--disable-component-update",
  "--disable-features=WebRtcHideLocalIpsWithMdns",
  ...(expectRelay?["--host-resolver-rules=MAP relay.example.test 127.0.0.1","--no-proxy-server"]:[]),
  "--use-fake-device-for-media-stream","--use-fake-ui-for-media-stream",
  "--autoplay-policy=no-user-gesture-required",
  "--ignore-certificate-errors-spki-list="+pins.join(","),
  "--remote-debugging-address=127.0.0.1","--remote-debugging-port=0",
  "--user-data-dir="+profile,"about:blank"],{stdio:["ignore","ignore","ignore"],detached:true});
let browserSpawnFailed=false;
chrome.once("error",()=>{browserSpawnFailed=true;});
let ws,seq=0;
const pending=new Map(),sipTrace=[],signalingTrace=[];
let optionsAnswered=0;
function nativeCli(command){
  return execFileSync("docker",["compose",...composeFiles,"exec","-T","asterisk","asterisk","-rx",command],{encoding:"utf8",timeout:8000});
}
function nativeContactLines(){
  return nativeCli("pjsip show contacts").split("\n").filter(line=>/^\s*Contact:\s+101\//.test(line));
}
function nativeContacts(){return nativeContactLines().length;}
function nativeContactState(){
  const lines=nativeContactLines();
  if(lines.length!==1)return "missing-or-duplicate";
  return /\sAvail\s/.test(lines[0])?"available":/\sUnavail\s/.test(lines[0])?"unavailable":"unqualified";
}
async function qualifyBrowserContact(){
  // A transient delayed OPTIONS response must not veto a later successful
  // actual native qualification. Never originate against an unavailable
  // contact; bounded repeat attempts do not skip the incoming media checks.
  for(let attempt=0;attempt<3;attempt++){
    const before=optionsAnswered;
    nativeCli("pjsip qualify 101");
    try{await until(()=>optionsAnswered>before&&nativeContactState()==="available","native WSS contact qualification",6000);return;}
    catch(err){if(err.message!=="Timed out: native WSS contact qualification"||attempt===2)throw err;}
  }
}
function relayMediaPackets(){
  const snapshot=execFileSync("sudo",["iptables-save","-c","-t","filter"],{encoding:"utf8",timeout:8000,maxBuffer:2_000_000});
  return relayMediaPacketCount(snapshot);
}
function nativeChannels(){
  return nativeCli("core show channels count").match(/(\d+) active channels?/)?.[1];
}
async function until(fn,description,ms=20000){
  const deadline=Date.now()+ms;
  while(Date.now()<deadline){
    if(browserSpawnFailed)throw Error("Disposable browser spawn failed");
    if(chrome.exitCode!==null||chrome.signalCode!==null)throw Error("Disposable browser exited");
    try{const result=await fn();if(result)return result;}catch(err){
      // A navigation can briefly destroy the execution context. Retry only
      // CDP transient failures within this bounded wait, never the assertions.
      if(err.message!=="CDP rejected browser fixture command")throw err;
    }
    await sleep(200);
  }
  throw Error("Timed out: "+description);
}
async function command(method,params={}){
  const id=++seq;
  const result=new Promise((resolve,reject)=>{
    const timer=setTimeout(()=>{pending.delete(id);reject(Error("CDP command timed out: "+method));},15000);
    pending.set(id,{resolve,reject,timer});
  });
  ws.send(JSON.stringify({id,method,params}));
  return result;
}
async function evaluate(expression){
  const response=await command("Runtime.evaluate",{expression,awaitPromise:true,returnByValue:true});
  if(response.exceptionDetails)throw Error("Browser fixture JavaScript failed");
  return response.result?.value;
}
try{
  // DevToolsActivePort can be delayed on a loaded disposable runner.
  // Wait for a real loopback page target, not merely a profile marker.
  // The longer startup budget does not relax SIP or media deadlines.
  const {port,target}=await until(async()=>{
    try{
      const port=Number((await readFile(join(profile,"DevToolsActivePort"),"utf8")).split("\n")[0]);
      if(!Number.isInteger(port)||port<1024||port>65535)return null;
      const response=await fetch("http://127.0.0.1:"+port+"/json/list",{signal:AbortSignal.timeout(2000)});
      if(!response.ok)return null;
      const targets=await response.json();
      const target=targets.find(t=>t.type==="page"&&t.url==="about:blank");
      return target?{port,target}:null;
    }catch{return null;}
  },"local browser DevTools port and page readiness",60000);
  const url=new URL(target.webSocketDebuggerUrl);
  assert.equal(url.protocol,"ws:");assert.equal(url.hostname,"127.0.0.1");assert.equal(Number(url.port),port);
  ws=new WebSocket(url);
  await new Promise((resolve,reject)=>{
    ws.addEventListener("open",resolve,{once:true});ws.addEventListener("error",reject,{once:true});
  });
  ws.addEventListener("message",ev=>{
    const response=JSON.parse(ev.data);
    if(response.method==="Runtime.consoleAPICalled"){
      const match=response.params?.args?.[0]?.value?.match?.(/^PBX signaling diagnostic: ([a-z-]+)$/);
      if(match&&["parse-rejected","parse-start-line","parse-framing","parse-header-via","parse-header-from","parse-header-to","parse-header-contact","parse-header-record-route","parse-header-call-id","parse-header-cseq","parse-header-max-forwards","parse-header-content-length","parse-header-content-type","parse-header-www-authenticate","parse-header-proxy-authenticate","parse-header-refer-to","agent-stopped","missing-header","via-mismatch","content-length","uri-mismatch","transport-error"].includes(match[1])){
        signalingTrace.push(match[1]);if(signalingTrace.length>40)signalingTrace.shift();
      }
    }
    if(["Network.webSocketFrameSent","Network.webSocketFrameReceived"].includes(response.method)){
      // Store only the SIP method, status and CSeq method. Never print raw
      // frames: these can contain digest credentials or contact addresses.
      const payload=response.params?.response?.payloadData||"";
      const first=payload.split("\r\n")[0];
      const method=first.match(/^(REGISTER|INVITE|ACK|BYE|CANCEL|OPTIONS|INFO) /)?.[1];
      const status=first.match(/^SIP\/2\.0 ([0-9]{3}) /)?.[1];
      const cseq=payload.match(/(?:^|\r\n)CSeq:\s+\d+\s+([A-Z]+)/i)?.[1];
      if(response.method==="Network.webSocketFrameSent"&&status==="200"&&cseq==="OPTIONS")optionsAnswered++;
      if(method||status){
        // Inspect only the shape of OPTIONS From host for fixture diagnosis.
        const fromHost=method==="OPTIONS"?payload.match(/(?:^|\r\n)From:[^\r\n]*?sip:[^@\r\n]*@([A-Za-z0-9.-]+)/i)?.[1]:undefined;
        const fromShape=fromHost?(/^\d[A-Za-z0-9-]*$/.test(fromHost)?"digit-leading-single-label":fromHost==="10.77.88.1"?"advertised-host":"other-host"):"unknown";
        const candidateTypes=[...payload.matchAll(/(?:^|\r\n)a=candidate:[^\r\n]* typ (host|srflx|prflx|relay)(?: |\r\n)/g)].map(m=>m[1]);
        const audio=payload.match(/(?:^|\r\n)m=audio (\d+) /)?.[1];
        sipTrace.push({direction:response.method.endsWith("Sent")?"out":"in",method,status,cseq,
          ...(audio!==undefined?{audioRejected:audio==="0",candidateTypes}: {}),
          ...(method==="OPTIONS"?{fromShape}:{})});
      }
      if(sipTrace.length>80)sipTrace.shift();
    }
    const entry=pending.get(response.id);if(!entry)return;
    pending.delete(response.id);clearTimeout(entry.timer);
    if(response.error)entry.reject(Error("CDP rejected browser fixture command"));else entry.resolve(response.result);
  });
  await command("Page.enable");
  await command("Runtime.enable");
  await command("Network.enable");
  // Observe the real SIP.js peer connection without changing media or signaling.
  await command("Page.addScriptToEvaluateOnNewDocument",{source:`
    window.__pbxTestPeers=[];window.__pbxIceEvents=[];window.__pbxRingStarts=0;
    if(window.OscillatorNode){
      const start=OscillatorNode.prototype.start;
      OscillatorNode.prototype.start=function(...args){const result=start.apply(this,args);window.__pbxRingStarts++;return result;};
    }
    const NativePC=window.RTCPeerConnection;
    window.RTCPeerConnection=class extends NativePC {
      constructor(...args){super(...args);const peer=window.__pbxTestPeers.push(this)-1;
        this.addEventListener("icecandidate",ev=>{if(ev.candidate)window.__pbxIceEvents.push({peer,type:ev.candidate.type,protocol:ev.candidate.protocol,
          approvedRelayAllocation:ev.candidate.type==="relay"&&ev.candidate.address==="10.77.88.2"&&ev.candidate.port>=49160&&ev.candidate.port<=49200});});
        this.addEventListener("icecandidateerror",ev=>window.__pbxIceEvents.push({errorCode:ev.errorCode,approvedUrl:ev.url==="turns:relay.example.test:5349?transport=tcp",
          cause:/network interface/i.test(ev.errorText)?"interface-mismatch":/certificat|ssl|tls/i.test(ev.errorText)?"tls":/lookup|resolv|dns/i.test(ev.errorText)?"dns":/timed out/i.test(ev.errorText)?"timeout":/connect/i.test(ev.errorText)?"connect":"other"}));
      }
    };
  `});
  await command("Page.navigate",{url:origin});
  await until(()=>evaluate(`location.origin===${JSON.stringify(origin)} && isSecureContext && document.readyState==="complete" && !!document.getElementById("account-login")`),"trusted PBX sign-in");
  if(expectRelay){
    // Independent, browser-native ICE allocation probe with the same
    // short-lived REST scheme. No direct ICE fallback and no media sent.
    const secret=(await readFile("/tmp/pbx-ci-turn-secret","utf8")).trim();
    assert.match(secret,/^[A-Za-z0-9_-]{32,128}$/);
    const username=Math.floor(Date.now()/1000+180)+":pbx-101";
    const credential=createHmac("sha1",secret).update(username).digest("base64");
    const probe=await evaluate(`(async()=>{
      const pc=new RTCPeerConnection({iceTransportPolicy:"relay",iceServers:[{
        urls:"turns:relay.example.test:5349?transport=tcp",username:${JSON.stringify(username)},credential:${JSON.stringify(credential)}}]});
      try{
        pc.createDataChannel("fixture-probe");await pc.setLocalDescription(await pc.createOffer());
        await new Promise(resolve=>{if(pc.iceGatheringState==="complete"){resolve();return;}
          const timer=setTimeout(resolve,10000);pc.addEventListener("icegatheringstatechange",()=>{if(pc.iceGatheringState==="complete"){clearTimeout(timer);resolve();}});});
        return {relay:/ typ relay(?: |\\r?\\n)/.test(pc.localDescription?.sdp||""),gathering:pc.iceGatheringState,events:window.__pbxIceEvents.slice(-20)};
      }finally{pc.close();}
    })()`);
    console.log("Browser-only TURN gathering diagnostic",probe);
    assert.equal(probe?.relay,true,"Browser could not allocate an authenticated TLS relay candidate");
    await evaluate("window.__pbxTestPeers=[];window.__pbxIceEvents=[];true");
  }
  await evaluate(`(()=>{const f=document.getElementById("account-login");
    f.elements.username.value=${JSON.stringify(fixture.username)};
    f.elements.password.value=${JSON.stringify(fixture.account)};f.requestSubmit();return true;})()`);
  await until(()=>evaluate(`(()=>{const b=document.querySelector('[data-page="webphone"]');return b&&!b.hidden&&document.getElementById("login").hidden})()`),"assigned user portal");
  const stats=async(index=-1)=>evaluate(`(async()=>{
    const pc=window.__pbxTestPeers.at(${index});
    if(!pc)return null;let dtls=false,rx=0,tx=0,energy=0,selected=null;
    const report=await pc.getStats();
    for(const row of report.values()){
      if(row.type==="transport"&&row.dtlsState==="connected"){
        dtls=true;
        const pair=report.get(row.selectedCandidatePairId),local=pair&&report.get(pair.localCandidateId);
        if(pair?.state==="succeeded" && local)selected={type:local.candidateType,protocol:local.protocol,
          relayProtocol:local.relayProtocol,address:local.address=== "10.77.88.2"?"expected-relay":undefined,
          expectedPort:Number.isInteger(local.port)&&local.port>=49160&&local.port<=49200,
          matchedRelay:[...report.values()].some(c=>c.type==="local-candidate"&&c.candidateType==="relay"&&
            c.address===local.address&&c.port===local.port&&c.protocol===local.protocol),
          expectedUrl:local.url==="turns:relay.example.test:5349?transport=tcp"};
      }
      if((row.kind==="audio"||row.mediaType==="audio")&&row.type==="inbound-rtp"){rx+=row.packetsReceived||0;energy+=row.totalAudioEnergy||0;}
      if((row.kind==="audio"||row.mediaType==="audio")&&row.type==="outbound-rtp")tx+=row.packetsSent||0;
    }
    const cfg=pc.getConfiguration();
    return {dtls,rx,tx,energy,selected,policy:cfg.iceTransportPolicy,
      approvedRelay:cfg.iceServers?.length===1 && [cfg.iceServers[0].urls].flat().length===1 &&
        [cfg.iceServers[0].urls].flat()[0]==="turns:relay.example.test:5349?transport=tcp",
      ice:pc.iceConnectionState,connection:pc.connectionState,gathering:pc.iceGatheringState};
  })()`);
  if(expectMixed){
    const countInvites=()=>sipTrace.filter(r=>r.direction==="out"&&r.method==="INVITE").length;
    const peerCli=command=>execFileSync("docker",["compose",...composeFiles,"exec","-T","asterisk","asterisk","-C","/tmp/pbx-mixed-peer/asterisk.conf","-rx",command],{encoding:"utf8",timeout:8000});
    await evaluate(`document.querySelector('[data-page="webphone"]').click();true`);
    await until(()=>evaluate(`!document.getElementById("webphone-connect").disabled`),"mixed WebRTC profile");
    for(const twoLines of [false,true]){
      await evaluate(`document.getElementById("webphone-two-lines").checked=${twoLines};
        document.getElementById("webphone-password").value=${JSON.stringify(fixture.sip)};
        document.getElementById("webphone-signin").requestSubmit();true`);
      await until(()=>evaluate(`!document.getElementById("webphone-call").disabled`),"mixed authenticated WSS registration");
      await until(()=>nativeContacts()===1,"native browser contact");
      if(!twoLines){
        await qualifyBrowserContact();
        const receivedInvites=()=>sipTrace.filter(r=>r.direction==="in"&&r.method==="INVITE").length;
        const inboundBefore=receivedInvites();
        // Raw synthetic requests exercise both the unapproved source and
        // an allowlisted source attempting to enter on the WSS listener.
        const result=execFileSync("docker",["compose",...composeFiles,"exec","-T","asterisk","python3","/run/pbx-test/negative.py"],{encoding:"utf8",timeout:20000});
        console.log(result.trim());
        await sleep(500);
        assert.equal(receivedInvites(),inboundBefore,"denied ingress must never ring the extension");
        await until(()=>nativeChannels()==="0","denied ingress cleanup");
        peerCli("channel originate PJSIP/+12025550101@pbx application Echo");
        await until(()=>evaluate(`!document.getElementById("webphone-answer").disabled`),"allowed TLS DID rings browser");
        await evaluate(`document.getElementById("webphone-answer").click();true`);
        await until(()=>evaluate(`document.getElementById("webphone-status").textContent==="Call connected"`),"native inbound carrier dialog");
        let inboundMedia;
        const first=await until(async()=>{const a=await stats();inboundMedia=a&&{dtls:a.dtls,rx:a.rx,tx:a.tx,energy:a.energy,ice:a.ice,connection:a.connection};return a?.dtls&&a.rx>=20&&a.tx>=20&&a.energy>0?a:null;},"inbound mixed audio",30000).catch(err=>{
          console.log("Sanitized inbound encrypted media counters",inboundMedia);throw err;
        });
        await sleep(2000);
        const second=await stats();
        assert.ok(second?.dtls&&second.rx-first.rx>=20&&second.tx-first.tx>=20&&second.energy>first.energy,"inbound encrypted echo must carry real audio");
        await evaluate(`document.getElementById("webphone-hangup").click();true`);
        await until(()=>nativeChannels()==="0"&&/0 active channels?/.test(peerCli("core show channels count")),"inbound mixed dialog teardown");
        await until(()=>evaluate(`!document.getElementById("webphone-call").disabled`),"browser ready after incoming call");
        console.log("Native approved TLS DID inbound encrypted echo and private ingress denial passed",{rx:second.rx,tx:second.tx});
        // The assigned synthetic desk phone calls the already-registered
        // browser directly, without any carrier route. Each independently
        // verifies encrypted audio from the other endpoint.
        const desk=spawn("/usr/bin/python3",["tests/ci_remote_phone.py","--call-browser"],{stdio:["ignore","pipe","ignore"]});
        let deskOutput="",deskFailed=false;
        desk.once("error",()=>{deskFailed=true;});
        desk.stdout.on("data",chunk=>{if(deskOutput.length<4096)deskOutput+=chunk.toString();});
        try{
          await until(async()=>{
            if(deskFailed||desk.exitCode!==null)throw Error("Disposable desk call exited before ringing");
            return await evaluate(`!document.getElementById("webphone-answer").disabled`);
          },"direct authenticated TLS desk rings browser");
          await evaluate(`document.getElementById("webphone-answer").click();true`);
          await until(()=>evaluate(`document.getElementById("webphone-status").textContent==="Call connected"`),"direct desk-to-browser dialog");
          const deskFirst=await until(async()=>{const a=await stats();return a?.dtls&&a.rx>=20&&a.tx>=20&&a.energy>0?a:null;},"direct desk encrypted audio",20000);
          await sleep(1500);
          const deskAfter=await stats();
          assert.ok(deskAfter?.dtls&&deskAfter.rx-deskFirst.rx>=20&&deskAfter.tx-deskFirst.tx>=20&&deskAfter.energy>deskFirst.energy,
            "browser must independently receive authenticated desk audio");
          await until(()=>deskFailed||desk.exitCode!==null,"direct desk test completion",20000);
          assert.equal(desk.exitCode,0,"Desk independent SRTP verification and deregistration");
          const verified=deskOutput.match(/Desk authenticated ([0-9]+) independent SRTP microphone frames from browser/);
          assert.ok(verified&&Number(verified[1])>=30,"missing independent desk SRTP result");
          await until(()=>nativeChannels()==="0","direct encrypted desk/browser teardown");
          await until(()=>evaluate(`!document.getElementById("webphone-call").disabled`),"browser ready after desk hangup");
          console.log("Native direct encrypted desk-to-browser call passed",{deskRx:Number(verified[1]),browserRx:deskAfter.rx,browserTx:deskAfter.tx});
        }finally{if(desk.exitCode===null&&!deskFailed)desk.kill();}

        // Reverse direction: browser places an exact internal call to the
        // second synthetic TLS desk. Each independently sends and verifies
        // encrypted microphone audio, without depending on preexisting echo.
        const callee=spawn("/usr/bin/python3",["tests/ci_remote_phone.py","--answer-browser"],{stdio:["ignore","pipe","ignore"]});
        let calleeOutput="",calleeFailed=false;
        const deskDiagnostics=()=>console.log(calleeOutput.split("\n").filter(line=>/^Synthetic desk (ready|received|deregistered)|^Desk reverse (media|BYE) sent=[0-9]+ received=[0-9]+ non_silent=[0-9]+$|^Desk reverse fixture failure: [A-Za-z]+$|^Desk verified [0-9]+ authenticated SRTP browser microphone frames$/.test(line)).slice(-12).join("\n"));
        callee.once("error",()=>{calleeFailed=true;});
        callee.stdout.on("data",chunk=>{if(calleeOutput.length<4096)calleeOutput+=chunk.toString();});
        try{
          await until(()=>{
            if(calleeFailed||callee.exitCode!==null)throw Error("Disposable desk callee exited before registration");
            return calleeOutput.includes("Synthetic desk ready to answer direct browser call");
          },"second TLS desk ready");
          await evaluate(`document.getElementById("webphone-number").value="104";document.getElementById("webphone-dial").requestSubmit();true`);
          await until(()=>evaluate(`document.getElementById("webphone-status").textContent==="Call connected"`),"browser-to-desk direct dialog");
          let directMedia;
          const directFirst=await until(async()=>{
            if(calleeFailed||callee.exitCode!==null)throw Error("Synthetic desk callee terminated during encrypted media");
            const a=await stats();directMedia=a&&{dtls:a.dtls,rx:a.rx,tx:a.tx,energy:a.energy,ice:a.ice,connection:a.connection};
            return a?.dtls&&a.rx>=20&&a.tx>=20&&a.energy>0?a:null;
          },"browser-to-desk encrypted audio",20000).catch(err=>{
            console.log("Sanitized reverse call media",directMedia);
            deskDiagnostics();
            throw err;
          });
          await sleep(1500);
          const directAfter=await stats();
          assert.ok(directAfter?.dtls&&directAfter.rx-directFirst.rx>=20&&directAfter.tx-directFirst.tx>=20&&directAfter.energy>directFirst.energy,
            "browser must receive independent authenticated desk microphone audio");
          await evaluate(`document.getElementById("webphone-hangup").click();true`);
          await until(()=>calleeFailed||callee.exitCode!==null,"second desk verifies encrypted audio and hangup",20000);
          if(callee.exitCode!==0)deskDiagnostics();
          assert.equal(callee.exitCode,0,"Second desk encrypted microphone and deregistration");
          const returned=calleeOutput.match(/Desk verified ([0-9]+) authenticated SRTP browser microphone frames/);
          assert.ok(returned&&Number(returned[1])>=30,"missing independent desk microphone verification");
          await until(()=>nativeChannels()==="0","reverse encrypted browser/desk teardown");
          await until(()=>evaluate(`!document.getElementById("webphone-call").disabled`),"browser ready after direct desk call");
          console.log("Native direct encrypted browser-to-desk call passed",{deskRx:Number(returned[1]),browserRx:directAfter.rx,browserTx:directAfter.tx});
        }finally{if(callee.exitCode===null&&!calleeFailed)callee.kill();}

      }
      assert.equal(await evaluate(`(()=>{const select=document.getElementById("webphone-external-number");
        return !document.getElementById("webphone-external-panel").hidden&&[...select.options].map(o=>o.value).join(",")===",+12025550102,12025550102,2025550102"})()`),true,"only assigned exact aliases are offered");
      const before=countInvites();
      await evaluate(`document.getElementById("webphone-number").value="2025550103";document.getElementById("webphone-dial").requestSubmit();true`);
      await until(()=>evaluate(`/Call could not start|Invalid or unavailable/.test(document.getElementById("webphone-status").textContent)`),"unapproved external number denied");
      assert.equal(countInvites(),before,"unapproved number emitted an INVITE");
      assert.equal(nativeChannels(),"0");
      await evaluate(`(()=>{const s=document.getElementById("webphone-external-number");s.value="+12025550102";
        s.dispatchEvent(new Event("change"));document.getElementById("webphone-prepare-external").click();return true})()`);
      assert.equal(await evaluate(`document.getElementById("webphone-number").value`),"+12025550102");
      assert.equal(countInvites(),before,"prepare must not dial");
      await evaluate(`document.getElementById("webphone-dial").requestSubmit();true`);
      await until(()=>evaluate(`document.getElementById("webphone-status").textContent.includes("Call connected")`),"native mixed carrier call");
      await until(()=>/!Echo!/.test(peerCli("core show channels concise")),"synthetic TLS peer echo channel");
      const beforeMedia=await until(async()=>{const a=await stats();return a?.dtls&&a.rx>=20&&a.tx>=20&&a.energy>0?a:null;},"mixed encrypted media",30000);
      await sleep(2000);
      const after=await stats();
      assert.ok(after?.dtls&&after.rx-beforeMedia.rx>=20&&after.tx-beforeMedia.tx>=20&&after.energy>beforeMedia.energy,
        "mixed WSS/SDES echo must return actual audio");
      assert.equal(await evaluate(`document.getElementById("webphone-transfer").disabled&&document.getElementById("webphone-park").disabled`),true,"carrier calls cannot transfer or park");
      await evaluate(`document.getElementById("webphone-hangup").click();true`);
      await until(()=>nativeChannels()==="0"&&/0 active channels?/.test(peerCli("core show channels count")),"mixed dialog teardown");
      await evaluate(`document.getElementById("webphone-disconnect").click();true`);
      await until(()=>nativeContacts()===0,"mixed browser deregistration",45000);
      await until(()=>evaluate(`!document.getElementById("webphone-connect").disabled`),"ready to reconnect",45000);
      console.log("Native mixed encrypted echo passed",twoLines?"two-line":"single-line",{rx:after.rx,tx:after.tx});
      if(!twoLines)await sleep(6000); // explicit minimum paid-attempt gap in fixture
    }
  }else{
  if(!expectRelay){
    // The second assigned user is exercised through the real authenticated
    // HTTPS API; the foreground browser uses only the actual portal controls.
    await evaluate(`document.querySelector('[data-page="chat"]').click();true`);
    await until(()=>evaluate(`!document.getElementById("chat-consent").hidden`),"internal messaging consent UI");
    await evaluate(`document.getElementById("chat-join").click();true`);
    await until(()=>evaluate(`!document.getElementById("chat-active").hidden`),"browser joins internal messaging");
    assert.equal(await evaluate(`document.getElementById("chat-peer").options.length`),1,"Nonconsenting peer must be absent");
    assert.equal(await evaluate(`(async()=>{
      const r=await fetch("/api/session/login",{method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({username:"turn-user",password:${JSON.stringify(fixture.chat_account)}})});
      if(!r.ok)return false;
      const other=(await r.json()).token;
      window.__pbxTestChatPeer=async(path,method="GET",body)=>{
        const res=await fetch("/api/portal/chat"+path,{method,headers:{Authorization:"Bearer "+other,
          ...(body?{"Content-Type":"application/json"}:{})},...(body?{body:JSON.stringify(body)}:{})});
        if(!res.ok)throw Error("Synthetic peer chat request rejected");
        return res.json();
      };
      return (await window.__pbxTestChatPeer("","PUT",{joined:true})).joined;
    })()`),true);
    await evaluate(`document.getElementById("chat-refresh").click();true`);
    await until(()=>evaluate(`document.getElementById("chat-peer").options.length===2`),"approved chat peer");
    await evaluate(`(()=>{const s=document.getElementById("chat-peer");s.selectedIndex=1;s.dispatchEvent(new Event("change"));return true})()`);
    await until(()=>evaluate(`!document.getElementById("chat-form").hidden`),"private conversation opens");
    const sent="Synthetic browser <b>plain text</b>";
    await evaluate(`document.getElementById("chat-body").value=${JSON.stringify(sent)};
      document.getElementById("chat-form").requestSubmit();true`);
    await until(()=>evaluate(`document.getElementById("chat-messages").textContent.includes(${JSON.stringify(sent)})`),"browser message stored");
    assert.equal(await evaluate(`document.querySelector("#chat-messages b")===null`),true,"Chat content must remain text");
    const received="Synthetic reply <img src=x>";
    assert.equal(await evaluate(`(async()=>{
      const status=await window.__pbxTestChatPeer("");
      const peer=status.peers.find(x=>x.extension==="101");
      if(!peer||peer.unread!==1)return false;
      const thread=await window.__pbxTestChatPeer("/thread?peer="+peer.id);
      if(thread.messages.length!==1||thread.messages[0].body!==${JSON.stringify(sent)})return false;
      return (await window.__pbxTestChatPeer("/send","POST",{peer:peer.id,
        body:${JSON.stringify(received)},request_id:crypto.randomUUID().replaceAll("-","")})).stored;
    })()`),true);
    await until(()=>evaluate(`document.getElementById("chat-messages").textContent.includes(${JSON.stringify(received)})`),"foreground peer reply");
    assert.equal(await evaluate(`document.querySelector("#chat-messages img")===null`),true);
    await evaluate(`document.getElementById("chat-read").click();true`);
    await until(()=>evaluate(`document.getElementById("chat-read").hidden`),"displayed reply read");
    assert.equal(await evaluate(`(async()=>{
      const status=await window.__pbxTestChatPeer("");
      const peer=status.peers.find(x=>x.extension==="101");
      const thread=await window.__pbxTestChatPeer("/thread?peer="+peer.id);
      return thread.messages.some(m=>m.direction==="outgoing"&&m.read);
    })()`),true,"Read receipt scoped to displayed message");
    await evaluate(`(async()=>{await window.__pbxTestChatPeer("","PUT",{joined:false});delete window.__pbxTestChatPeer;return true;})()`);
    await until(()=>evaluate(`document.getElementById("chat-peer").options.length===1&&document.getElementById("chat-messages").textContent===""`),"opt-out clears retained thread");
    await evaluate(`document.querySelector('[data-page="portal"]').click();true`);
    assert.equal(await evaluate(`document.getElementById("chat-body").value===""&&document.getElementById("chat-messages").textContent===""`),true);
    console.log("Native HTTPS browser internal chat: consent, scoped send/reply, literal text rendering, read receipt, opt-out and page cleanup passed");
    // Private contact import is intentionally separate from company directory
    // and never authorizes a call. Exercise the real user preview and apply.
    await evaluate(`document.querySelector('[data-portal-view="contacts"]').click();true`);
    const privateName="Synthetic <b>private contact</b>";
    const privateCSV="name,number\n"+privateName+",+12025550199";
    await until(()=>evaluate(`document.getElementById("contacts-status").textContent==="0 / 100 private contacts"`),"empty private phone book");
    await evaluate(`document.getElementById("private-import-text").value=${JSON.stringify(privateCSV)};document.getElementById("private-import-form").requestSubmit();true`);
    await until(()=>evaluate(`!document.getElementById("private-import-apply").disabled&&document.querySelectorAll("#private-import-results tbody tr").length===1`),"exact private CSV preview");
    assert.equal(await evaluate(`document.getElementById("private-import-results").textContent.includes(${JSON.stringify(privateName)})&&document.querySelector("#private-import-results b")===null`),true);
    assert.equal(await evaluate(`(()=>{const old=window.confirm;let asked=false;window.confirm=()=>{asked=true;return false};document.getElementById("private-import-apply").click();window.confirm=old;return asked&&document.getElementById("contacts-status").textContent==="0 / 100 private contacts"})()`),true);
    await evaluate(`(()=>{const old=window.confirm;window.confirm=()=>true;document.getElementById("private-import-apply").click();window.confirm=old;return true})()`);
    await until(()=>evaluate(`document.getElementById("contacts-status").textContent==="1 / 100 private contacts"&&document.getElementById("private-import-text").value===""&&document.getElementById("private-import-results").childElementCount===0`),"atomic private CSV apply and cleanup");
    assert.equal(await evaluate(`document.getElementById("contacts-table").textContent.includes(${JSON.stringify(privateName)})&&document.querySelector("#contacts-table b")===null`),true);
    assert.equal(nativeContacts(),0,"Private contact import must not register or dial");
    console.log("Native HTTPS private contact preview, confirmation, apply, literal text and cleanup passed");
    await evaluate(`document.querySelector('[data-portal-view="people"]').click();true`);

  }
  await until(()=>evaluate(`!!document.querySelector('[data-pbx-dial="102"]')`),"approved internal directory dial action");
  await evaluate(`document.querySelector('[data-pbx-dial="102"]').click();true`);
  await until(()=>evaluate(`document.getElementById("webphone-number").value==="102"`),"directory prefills internal extension only");
  assert.equal(nativeContacts(),0,"Directory selection must not auto-register or place a call");
  await until(()=>evaluate(`!document.getElementById("webphone-connect").disabled`),"browser phone profile");
  await evaluate(`document.getElementById("webphone-input-refresh").click();true`);
  await until(()=>evaluate(`(()=>{const s=document.getElementById("webphone-input");return !s.disabled&&s.options.length>1})()`),"explicit fake microphone discovery");
  await evaluate(`(()=>{const s=document.getElementById("webphone-input");s.selectedIndex=1;s.dispatchEvent(new Event("change"));return true})()`);
  assert.equal(nativeContacts(),0,"Microphone discovery must not register the phone");
  await evaluate(`document.getElementById("webphone-password").value=${JSON.stringify(fixture.sip)};
    document.getElementById("webphone-signin").requestSubmit();true`);
  await until(()=>evaluate(`!document.getElementById("webphone-call").disabled`),"digest-authenticated WSS registration");
  await until(()=>nativeContacts()===1,"native endpoint contact");
  await until(()=>evaluate(`!document.getElementById("webphone-history-enable").disabled`),"saved history available");
  assert.equal(await evaluate(`document.getElementById("webphone-saved-rows").rows.length===0&&document.getElementById("webphone-history-status").textContent==="Saved history is off."`),true,"History is opt-in");
  await evaluate(`(()=>{const old=window.confirm;window.confirm=()=>true;document.getElementById("webphone-history-enable").click();window.confirm=old;return true})()`);
  await until(()=>evaluate(`!document.getElementById("webphone-history-disable").disabled`),"explicit history consent");

  assert.equal(await evaluate(`document.getElementById("webphone-input").disabled&&document.getElementById("webphone-input-refresh").disabled`),true,"Device settings must stay fixed while registered");
  assert.equal(await evaluate(`(()=>{
    const select=document.getElementById("webphone-parking-slot"),prepare=document.getElementById("webphone-prepare-park");
    const values=[...select.options].map(o=>o.value);
    if(document.getElementById("webphone-parking").hidden||values.join(",")!==",721,722,723,724,725,726,727,728,729,730")return false;
    select.value="721";select.dispatchEvent(new Event("change"));if(prepare.disabled)return false;
    prepare.click();if(document.getElementById("webphone-number").value!=="721")return false;
    document.getElementById("webphone-prepare-pickup").click();
    return document.getElementById("webphone-number").value==="*8"&&document.getElementById("webphone-transfer").disabled&&document.getElementById("webphone-park").disabled;
  })()`),true,"Only assigned lot spaces and group pickup prepare explicit dialing; no native REFER permission");
  assert.equal(nativeChannels(),"0","Preparing parking retrieval and pickup must not originate a call");
  // Receptionist shortcuts use the same registered phone, and never dial.
  const beforeSwitchboard=sipTrace.filter(r=>r.direction==="out"&&r.method==="INVITE").length;
  await evaluate(`document.querySelector('[data-page="switchboard"]').click();true`);
  await until(()=>evaluate(`!!document.querySelector('[data-switchboard-dial="102"]')&&!document.getElementById("switchboard-pickup").disabled`),"assigned switchboard and pickup controls");
  // TURN setup regenerates the snapshot without restarting the engine:
  // same revision is not sufficient evidence of the applied parking policy.
  const occupancy=expectRelay?"unknown":"empty";
  await until(()=>evaluate(`document.querySelectorAll('[data-parking-space][data-occupancy="${occupancy}"]').length===10`),
    expectRelay?"regenerated-only parking snapshot remains unknown":"native empty assigned parking lot observed");
  assert.equal(await evaluate(`(()=>{const slots=[...document.querySelectorAll("[data-parking-space]")].map(b=>b.dataset.parkingSpace);
    const search=document.getElementById("switchboard-search");search.value="102";search.dispatchEvent(new Event("input"));
    return slots.join(",")==="721,722,723,724,725,726,727,728,729,730"&&document.querySelectorAll(".person-card").length===1&&!!document.querySelector('[data-switchboard-dial="102"]')&&document.querySelector('[data-page="operations_board"]').hidden})()`),true,"Receptionist filtering, assigned parking and role-separated navigation");
  await evaluate(`document.querySelector('[data-switchboard-dial="102"]').click();true`);
  await until(()=>evaluate(`!document.getElementById("webphone").hidden&&document.getElementById("webphone-number").value==="102"`),"switchboard prepares extension");
  await evaluate(`document.querySelector('[data-page="switchboard"]').click();true`);
  await until(()=>evaluate(`!!document.querySelector('[data-parking-space="721"]:not(:disabled)')`),"assigned parking retrieval shortcut");
  await evaluate(`document.querySelector('[data-parking-space="721"]').click();true`);
  await until(()=>evaluate(`!document.getElementById("webphone").hidden&&document.getElementById("webphone-number").value==="721"`),"switchboard prepares parking slot");
  await evaluate(`document.querySelector('[data-page="switchboard"]').click();true`);
  await until(()=>evaluate(`!document.getElementById("switchboard-pickup").disabled`),"assigned group pickup shortcut");
  await evaluate(`document.getElementById("switchboard-pickup").click();true`);
  await until(()=>evaluate(`!document.getElementById("webphone").hidden&&document.getElementById("webphone-number").value==="*8"`),"switchboard prepares group pickup");
  assert.equal(nativeContacts(),1,"Switchboard must preserve the existing contact");
  assert.equal(nativeChannels(),"0","Switchboard preparation must not originate a call");
  assert.equal(sipTrace.filter(r=>r.direction==="out"&&r.method==="INVITE").length,beforeSwitchboard,"Switchboard must not emit an INVITE");


  assert.equal(await evaluate(`(()=>{const field=document.getElementById("webphone-number");
    document.getElementById("webphone-dial-clear").click();
    for(const digit of ["1","0","2"])document.querySelector('[data-dial-digit="'+digit+'"]').click();
    if(field.value!=="102"||document.getElementById("webphone-call").disabled)return false;
    document.getElementById("webphone-dial-backspace").click();
    if(field.value!=="10")return false;
    document.getElementById("webphone-dial-clear").click();
    return field.value===""&&document.getElementById("webphone-incall").hidden;
  })()`),true,"Dialpad edits the pending number without originating a call");
  await evaluate(`document.getElementById("webphone-number").value="*43";document.getElementById("webphone-dial").requestSubmit();true`);
  await until(()=>evaluate(`document.getElementById("webphone-status").textContent==="Call connected"`),"native internal echo dialog");
  assert.equal(await evaluate(`document.getElementById("webphone-park").disabled&&document.getElementById("webphone-prepare-park").disabled&&document.getElementById("webphone-prepare-pickup").disabled&&document.getElementById("webphone-transfer").disabled`),true,"Echo feature dialog cannot park, transfer or prepare another call");

  assert.equal(await evaluate(`document.getElementById("webphone-dial-pad").hidden&&!document.getElementById("webphone-incall").hidden&&[...document.querySelectorAll("[data-dial-digit]")].every(b=>b.disabled)`),true,"In-call DTMF is separated from preparing a dial number");
  assert.equal(await evaluate(`document.getElementById("webphone-call-party").textContent==="Dialed: *43"`),true);
  await until(()=>evaluate(`!document.getElementById("webphone-duration").hidden&&document.getElementById("webphone-duration").textContent.startsWith("Connected ")`),"connected duration visible");
  await evaluate(`document.querySelector('[data-page="switchboard"]').click();true`);
  await until(()=>evaluate(`!document.getElementById("phone-dock").hidden&&document.querySelectorAll(".person-card").length>0`),"live call remains on switchboard");
  assert.equal(await evaluate(`document.querySelectorAll("[data-switchboard-dial],[data-switchboard-transfer]").length===0&&document.getElementById("switchboard-pickup").disabled`),true,"Active feature dialog cannot prepare another call or unsupported transfer");
  assert.equal(nativeContacts(),1,"Switchboard must not replace the active phone");
  await evaluate(`document.querySelector('[data-page="portal"]').click();true`);
  await until(()=>evaluate(`!document.getElementById("phone-dock").hidden&&document.getElementById("webphone").hidden&&!document.getElementById("phone-dock-mute").disabled&&!document.getElementById("phone-dock-hangup").disabled`),"active phone dock away from phone page");
  assert.equal(nativeContacts(),1,"Workspace navigation must preserve the SIP contact");
  await evaluate(`document.querySelector('[data-page="webphone"]').click();true`);
  await until(()=>evaluate(`document.getElementById("phone-dock").hidden&&document.getElementById("webphone-status").textContent==="Call connected"`),"same call on return to phone");
  assert.equal(nativeContacts(),1,"Returning to phone must not register a second contact");
  let lastStats=null;
  const before=await until(async()=>{const s=await stats();lastStats=s;return s?.dtls&&s.rx>=20&&s.tx>=20&&s.energy>0?s:null;},"DTLS and returned synthetic audio packets",30000).catch(err=>{console.log("Last browser media counters",lastStats);throw err;});
  assert.equal(await evaluate(`(()=>{const selected=document.getElementById("webphone-input").value;return !!selected&&window.__pbxTestPeers.at(-1)?.getSenders().some(s=>s.track?.kind==="audio"&&s.track.getSettings().deviceId===selected)})()`),true,"Native browser sender must use the selected fake microphone");
  console.log("Explicit microphone discovery and exact selected audio input verified");
  const relayBefore=expectRelay?relayMediaPackets():0;
  await sleep(2000);
  const after=await stats();
  const relayedPackets=expectRelay?relayMediaPackets()-relayBefore:0;
  assert.ok(after.dtls&&after.rx-before.rx>=20&&after.tx-before.tx>=20&&after.energy>before.energy,
    "Echo must deliver increasing inbound/outbound RTP and inbound audio energy");
  if(expectRelay){
    assert.equal(after.policy,"relay","Browser must use relay-only ICE policy");
    assert.equal(after.approvedRelay,true,"Browser must use exactly the approved TLS TURN URL");
    console.log("Sanitized selected ICE path",after.selected,{relayedPackets});
    assert.ok(["relay","prflx"].includes(after.selected?.type),"Selected local ICE candidate must belong to the relay, not a direct host or server-reflexive candidate");
    assert.equal(after.selected?.address,"expected-relay","Selected candidate must belong to the private fixture relay");
    // A peer-reflexive selected candidate may have a NAT-translated port.
    // Independently require that this call gathered a restricted allocation,
    // selected the exact relay address, reported TLS and sent real relay traffic.
    assert.equal(await evaluate("window.__pbxIceEvents.some(e=>e.approvedRelayAllocation)"),true,
      "Call must gather a candidate within the exact private TURN allocation range");
    if(after.selected.type==="relay")assert.equal(after.selected.expectedPort,true,"Selected relay candidate must be within the private allocation range");
    assert.equal(after.selected?.relayProtocol,"tls","Selected candidate must report the TLS relay transport");
    assert.equal(after.selected?.expectedUrl,true,"Selected candidate must report the approved TURN TLS URL");
    assert.equal(after.selected?.protocol,"udp","Asterisk media leg must be UDP");
    assert.ok(relayedPackets>=20,"Externally observed coturn UID media egress must increase with actual audio");
    console.log("Native browser used the approved TLS TURN relay with direct UDP blocked and independently observed media egress",
      {candidateType:after.selected.type,relayProtocol:after.selected.relayProtocol,relayedPackets});
  }
  console.log("Native browser WSS registration, connected DTLS and real echoed synthetic RTP verified",
    {received:after.rx-before.rx,sent:after.tx-before.tx});
  await until(()=>evaluate(`(()=>{const status=document.getElementById("webphone-media");if(!status||status.hidden)return false;
    const label=status.textContent;const relayConfirmed=${JSON.stringify(expectRelay && (after.selected.type==="relay"||after.selected.matchedRelay||(after.selected.expectedUrl&&after.selected.relayProtocol==="tls")))};
    if(${JSON.stringify(expectRelay)}&&!relayConfirmed)return label.includes("required relay path not confirmed");
    return label.includes("encrypted")&&label.includes("two-way packets observed")&&
    label.includes(${JSON.stringify(expectRelay?"TURN relay":"direct ICE")})})()`),
    "visible actual encrypted media and packet activity diagnostic");
  if(!expectRelay){
    await evaluate(`document.getElementById("webphone-mute").click();true`);
    await until(()=>evaluate(`document.getElementById("webphone-mute").textContent==="Unmute"&&window.__pbxTestPeers.at(-1)?.getSenders().some(s=>s.track?.kind==="audio"&&!s.track.enabled)`),"actual local sender muted");
    await evaluate(`document.getElementById("webphone-mute").click();true`);
    await until(()=>evaluate(`document.getElementById("webphone-mute").textContent==="Mute"&&window.__pbxTestPeers.at(-1)?.getSenders().some(s=>s.track?.kind==="audio"&&s.track.enabled)`),"actual local sender unmuted");
    const invites=()=>sipTrace.filter(s=>s.direction==="out"&&s.method==="INVITE").length;
    const inviteBefore=invites();
    await evaluate(`document.getElementById("webphone-hold").click();true`);
    await until(()=>evaluate(`document.getElementById("webphone-hold").textContent==="Resume"`),"native hold acknowledgment");
    assert.ok(invites()>inviteBefore,"Hold must produce an actual SIP re-INVITE");
    const heldInvites=invites();
    await evaluate(`document.getElementById("webphone-hold").click();true`);
    await until(()=>evaluate(`document.getElementById("webphone-hold").textContent==="Hold"`),"native resume acknowledgment");
    assert.ok(invites()>heldInvites,"Resume must produce an actual SIP re-INVITE");
    const resumed=await until(async()=>{const s=await stats();return s?.dtls&&s.rx>=20&&s.tx>=20?s:null;},"resumed DTLS");
    await sleep(1500);
    const resumedAfter=await stats();
    assert.ok(resumedAfter.dtls&&resumedAfter.rx-resumed.rx>=10&&resumedAfter.tx-resumed.tx>=10&&resumedAfter.energy>resumed.energy,
      "Resumed audio must restore bidirectional encrypted media");
    console.log("Native browser mute/unmute actual sender state and hold/resume SIP/DTLS/RTP verified");
  }
  await evaluate(`document.getElementById("webphone-hangup").click();true`);
  await until(()=>evaluate(`!document.getElementById("webphone-call").disabled`),"echo hangup");
  await until(()=>nativeChannels()==="0","native echo channel teardown",45000);
  assert.equal(await evaluate(`document.getElementById("webphone-media").hidden`),true);
  assert.equal(await evaluate(`(()=>{const body=document.getElementById("webphone-recent-calls"),r=body.rows[0];return body.rows.length===1&&r.cells[1].textContent==="Outgoing"&&r.cells[2].textContent==="*43"&&r.cells[3].textContent==="Connected"&&/^\\d+:\\d+(?::\\d+)?$/.test(r.cells[4].textContent)&&!r.querySelector("button")})()`),true,"Connected echo history without feature replay");
  await until(()=>evaluate(`document.getElementById("webphone-saved-rows").rows.length===1&&!document.getElementById("webphone-history-refresh").disabled`),"saved browser observation");
  assert.equal(await evaluate(`(()=>{const row=document.getElementById("webphone-saved-rows").rows[0];return row.cells[1].textContent==="Outgoing"&&row.cells[2].textContent==="Redacted outgoing"&&row.cells[3].textContent==="Connected"&&!row.querySelector("button")})()`),true,"Saved echo history redacts feature code and cannot redial");
  if(!expectRelay){
    // Exercise native browser RFC4733 digits through a fixed menu and PIN,
    // never an external number or arbitrary dialplan input.
    await evaluate(`document.getElementById("webphone-number").value="210";document.getElementById("webphone-dial").requestSubmit();true`);
    await until(()=>evaluate(`document.getElementById("webphone-status").textContent==="Call connected"`),"Web IVR answered");
    await until(()=>nativeCli("core show channels concise").includes("!Read!"),"native IVR digit collection");
    const digit=async d=>{
      await until(()=>evaluate(`!document.querySelector('[data-dtmf="${d}"]').disabled`),"native keypad available");
      await evaluate(`document.querySelector('[data-dtmf="${d}"]').click();true`);
      await sleep(250);
    };
    await sleep(500);
    await digit("1");
    await until(()=>nativeCli("core show channels concise").includes("!ConfBridge!"),"IVR digit selected conference");
    await sleep(1500);
    for(const d of "135790#")await digit(d);
    await until(()=>/PJSIP\/101-/.test(nativeCli("confbridge list 201")),"native DTMF conference PIN admission",20000);
    await evaluate(`document.getElementById("webphone-hangup").click();true`);
    await until(()=>evaluate(`!document.getElementById("webphone-call").disabled`),"conference hangup");
    await until(()=>nativeChannels()==="0","native menu/conference teardown",45000);
    const inviteCount=sipTrace.filter(s=>s.direction==="out"&&s.method==="INVITE").length;
    assert.equal(await evaluate(`(()=>{const r=document.getElementById("webphone-recent-calls").rows[0],b=r.querySelector("button");if(!b||b.disabled||b.textContent!=="Prepare 210"||r.cells[3].textContent!=="Connected")return false;document.getElementById("webphone-number").value="";b.click();return document.getElementById("webphone-number").value==="210"})()`),true,"History prepares only the prior numeric destination");
    assert.equal(sipTrace.filter(s=>s.direction==="out"&&s.method==="INVITE").length,inviteCount,"Preparing history must not initiate SIP");
    console.log("Native browser RFC4733 keypad selected IVR route and admitted correct conference PIN; numeric history preparation did not dial");
    // The fixed synthetic endpoint is called from the disposable engine.
    // No trunks, external destinations or caller credentials are involved.
    const ringBefore=await evaluate("window.__pbxRingStarts");
    await qualifyBrowserContact();
    nativeCli("channel originate PJSIP/101 application Echo");
    await until(()=>evaluate(`!document.getElementById("webphone-answer").disabled`),"native incoming call");
    assert.equal(await evaluate(`(()=>{const p=document.getElementById("webphone-call-party");return !p.hidden&&p.textContent.startsWith("Caller ID: ")&&p.textContent.length>11&&document.getElementById("webphone-duration").hidden})()`),true,"Inbound caller label must be visible before answer");
    await until(async()=>await evaluate("window.__pbxRingStarts")>ringBefore,"foreground incoming tone");
    await evaluate(`document.getElementById("webphone-decline").click();true`);
    await until(()=>evaluate(`!document.getElementById("webphone-call").disabled`),"native decline");
    await until(()=>nativeChannels()==="0","declined native channel removed",45000);
    assert.equal(await evaluate(`(()=>{const r=document.getElementById("webphone-recent-calls").rows[0];return r.cells[1].textContent==="Incoming"&&r.cells[3].textContent==="Not answered"&&!r.querySelector("button")})()`),true,"Declined incoming session is recorded without caller-ID replay");
    const declinedRings=await evaluate("window.__pbxRingStarts");
    await sleep(2600);
    assert.equal(await evaluate("window.__pbxRingStarts"),declinedRings,"Ringtone must stop after decline");
    const previousPeers=await evaluate("window.__pbxTestPeers.length");
    await qualifyBrowserContact();
    nativeCli("channel originate PJSIP/101 application Echo");
    await until(()=>evaluate(`!document.getElementById("webphone-answer").disabled`),"second native incoming call");
    await until(async()=>await evaluate("window.__pbxRingStarts")>declinedRings,"second incoming tone");
    await evaluate(`document.getElementById("webphone-answer").click();true`);
    await until(()=>evaluate(`document.getElementById("webphone-status").textContent==="Call connected"`),"native incoming answer");
    await until(async()=>await evaluate("window.__pbxTestPeers.length")>previousPeers,"new incoming peer");
    const answeredRings=await evaluate("window.__pbxRingStarts");
    const inboundBefore=await until(async()=>{const s=await stats();return s?.dtls&&s.rx>=20&&s.tx>=20&&s.energy>0?s:null;},"incoming DTLS and echoed audio",30000);
    await sleep(2700);
    const inboundAfter=await stats();
    assert.ok(inboundAfter.dtls&&inboundAfter.rx-inboundBefore.rx>=20&&inboundAfter.tx-inboundBefore.tx>=20&&inboundAfter.energy>inboundBefore.energy,
      "Answered incoming call must deliver bidirectional encrypted synthetic audio");
    assert.equal(await evaluate("window.__pbxRingStarts"),answeredRings,"Ringtone must stop after answer");
    await evaluate(`document.getElementById("webphone-hangup").click();true`);
    await until(()=>evaluate(`!document.getElementById("webphone-call").disabled`),"incoming hangup");
    await until(()=>nativeChannels()==="0","answered native channel removed",45000);
    assert.equal(await evaluate(`document.getElementById("webphone-call-party").hidden&&document.getElementById("webphone-duration").hidden`),true,"Incoming identity and duration must clear at hangup");
    assert.equal(await evaluate(`(()=>{const body=document.getElementById("webphone-recent-calls");return body.rows.length===4&&body.rows[0].cells[1].textContent==="Incoming"&&body.rows[0].cells[3].textContent==="Connected"&&!body.rows[0].querySelector("button")})()`),true,"Answered incoming session appears exactly once");
    assert.equal(await evaluate(`(()=>{document.getElementById("webphone-clear-calls").click();return document.getElementById("webphone-recent-calls").rows.length===0&&document.getElementById("webphone-recent-wrap").hidden})()`),true,"Explicit history clear");
    console.log("Native incoming WSS decline, answer, foreground ringtone lifecycle, session history and encrypted echo passed",
      {received:inboundAfter.rx-inboundBefore.rx,sent:inboundAfter.tx-inboundBefore.tx});
  }
  await evaluate(`document.getElementById("webphone-disconnect").click();true`);
  await until(()=>evaluate(`!document.getElementById("webphone-connect").disabled`),"browser deregistration",45000);
  await until(()=>nativeContacts()===0,"native contact removal");
  assert.equal(await evaluate(`document.getElementById("webphone-recent-calls").rows.length===0&&document.getElementById("webphone-clear-calls").disabled`),true,"Disconnect must clear phone session history");
  const savedCount=expectRelay?1:4;
  await until(()=>evaluate(`document.getElementById("webphone-saved-rows").rows.length===${savedCount}&&!document.getElementById("webphone-history-refresh").disabled`),"saved history survives manual disconnect");
  await evaluate(`document.getElementById("webphone-history-refresh").click();true`);
  await until(()=>evaluate(`document.getElementById("webphone-saved-rows").rows.length===${savedCount}&&!document.getElementById("webphone-history-clear").disabled`),"saved history reloaded from PBX");
  await evaluate(`(()=>{const old=window.confirm;window.confirm=()=>true;document.getElementById("webphone-history-clear").click();window.confirm=old;return true})()`);
  await until(()=>evaluate(`document.getElementById("webphone-saved-rows").rows.length===0&&!document.getElementById("webphone-history-disable").disabled`),"saved observations cleared");
  await evaluate(`(()=>{const old=window.confirm;window.confirm=()=>true;document.getElementById("webphone-history-disable").click();window.confirm=old;return true})()`);
  await until(()=>evaluate(`!document.getElementById("webphone-history-enable").disabled&&document.getElementById("webphone-saved-rows").rows.length===0`),"saved history disabled");
  console.log("Native browser hangup, deregistration, opt-in history, redaction, refresh, clear and disable verified");
  {
    // Opt in to two distinct dialogs on the same registered extension. All
    // calls stay in the isolated synthetic Echo fixture; no carrier access.
    const click=async id=>evaluate(`document.getElementById(${JSON.stringify(id)}).click();true`);
    const lineState=(slot,state)=>evaluate(`document.getElementById("webphone-line-${slot}").dataset.state===${JSON.stringify(state)}`);
    const peerQuiet=index=>evaluate(`(()=>{const pc=window.__pbxTestPeers.at(${index});return !!pc&&[...pc.getSenders(),...pc.getReceivers()].every(e=>!e.track||!e.track.enabled||e.track.readyState==="ended")})()`);
    const foreground=index=>evaluate(`(()=>{const pc=window.__pbxTestPeers.at(${index});const audio=document.getElementById("webphone-audio");return !!pc&&pc.getSenders().some(s=>s.track?.kind==="audio"&&s.track.enabled)&&pc.getReceivers().some(r=>r.track?.kind==="audio"&&r.track.enabled&&audio.srcObject?.getTracks().includes(r.track))})()`);
    const verifyAudio=async(index,label)=>{
      const initial=await until(async()=>{const v=await stats(index);return v?.dtls&&v.rx>=20&&v.tx>=20&&v.energy>0?v:null;},label+" encrypted echo media",30000);
      const relayStart=expectRelay?relayMediaPackets():0;
      await sleep(1200);
      const final=await stats(index);
      assert.ok(final.dtls&&final.rx>initial.rx&&final.tx>initial.tx&&final.energy>initial.energy,label+" two-way audio continues");
      assert.equal(await foreground(index),true,label+" is the selected media stream");
      if(expectRelay){
        assert.equal(final.policy,"relay");assert.equal(final.approvedRelay,true);
        assert.ok(["relay","prflx"].includes(final.selected?.type),label+" uses relay allocation");
        assert.equal(final.selected?.address,"expected-relay");
        assert.equal(final.selected?.relayProtocol,"tls");assert.equal(final.selected?.expectedUrl,true);
        assert.equal(final.selected?.protocol,"udp");
        if(final.selected.type==="relay")assert.equal(final.selected.expectedPort,true);
        assert.equal(await evaluate(`window.__pbxIceEvents.some(e=>e.peer===${index}&&e.approvedRelayAllocation)`),true,label+" gathered its own approved TLS relay candidate");
        assert.ok(relayMediaPackets()-relayStart>=10,label+" native TURN egress increases");
      }
    };
    await evaluate(`document.getElementById("webphone-two-lines").checked=true;
      document.getElementById("webphone-password").value=${JSON.stringify(fixture.sip)};
      document.getElementById("webphone-signin").requestSubmit();true`);
    await until(()=>nativeContacts()===1,"two-line mode single SIP contact",45000);
    await until(()=>evaluate(`!document.getElementById("webphone-lines").hidden&&!document.getElementById("webphone-call").disabled`),"two-line registration");
    const first=await evaluate("window.__pbxTestPeers.length");
    const dialEcho=()=>evaluate(`document.getElementById("webphone-number").value="*43";document.getElementById("webphone-dial").requestSubmit();true`);
    await dialEcho();
    await until(()=>lineState(1,"active"),"first two-line outgoing call",45000);
    await verifyAudio(first,"first dialog");
    const second=await evaluate("window.__pbxTestPeers.length");
    if(!expectRelay){
      await qualifyBrowserContact();
      nativeCli("channel originate PJSIP/101 application Echo");
      await until(()=>lineState(2,"incoming"),"second dialog waiting",45000);
    }
    assert.equal(await evaluate(`document.getElementById("webphone-line-2").disabled`),true,"Cannot switch away from an unheld foreground");
    assert.equal(nativeContacts(),1,"Two dialogs use one registration");
    await click("webphone-hold");await until(()=>lineState(1,"held"),"confirmed first hold");
    assert.equal(await peerQuiet(first),true,"Held first dialog is locally silent");
    assert.equal(await evaluate(`document.getElementById("webphone-audio").srcObject===null`),true,"Held audio is detached");
    await click("webphone-line-2");
    if(expectRelay)await dialEcho();else await click("webphone-answer");
    await until(()=>lineState(2,"active"),"second dialog connected",45000);
    await verifyAudio(second,"second dialog");
    assert.equal(await peerQuiet(first),true,"First dialog remains locally silent while second is live");
    assert.equal(nativeChannels(),"2","Two independent native Echo channels");
    await evaluate(`document.querySelector('[data-page="portal"]').click();true`);
    await until(()=>evaluate(`!document.getElementById("phone-dock").hidden&&!document.getElementById("phone-dock-lines").hidden&&
      document.getElementById("phone-dock-line-2").dataset.state==="active"&&document.getElementById("phone-dock-line-1").dataset.state==="held"`),"both lines remain visible in the persistent dock");
    assert.equal(await evaluate(`document.getElementById("phone-dock-line-1").disabled`),true,"Dock also requires holding the foreground");
    await click("phone-dock-hold");await until(()=>lineState(2,"held"),"confirmed second hold from the dock");
    await click("phone-dock-line-1");await click("phone-dock-hold");
    await until(()=>lineState(1,"active"),"confirmed first resume from the dock");
    await verifyAudio(first,"resumed first dialog");
    assert.equal(nativeContacts(),1,"Dock line switching preserves the single registration");
    await evaluate(`document.querySelector('[data-page="webphone"]').click();true`);
    await until(()=>evaluate(`document.getElementById("phone-dock").hidden&&!document.getElementById("webphone").hidden&&
      document.getElementById("webphone-line-1").getAttribute("aria-pressed")==="true"`),"phone selection follows persistent dock");
    assert.equal(await peerQuiet(second),true,"Second remains locally silent");
    await click("webphone-hangup");await until(()=>lineState(1,"idle"),"first dialog ended");
    await until(()=>nativeChannels()==="1","other native channel remains");
    assert.equal(await lineState(2,"held"),true,"Other dialog does not automatically resume");
    assert.equal(await peerQuiet(second),true);
    const third=await evaluate("window.__pbxTestPeers.length");
    await dialEcho();await until(()=>lineState(1,"active"),"new outgoing on freed line",45000);
    await verifyAudio(third,"reused first slot");
    assert.equal(await peerQuiet(second),true);
    await click("webphone-hangup");await until(()=>lineState(1,"idle"),"reused line ended");
    await click("webphone-line-2");await click("webphone-hold");
    await until(()=>lineState(2,"active"),"second explicit resume");
    await verifyAudio(second,"resumed second dialog");
    await click("webphone-hangup");await until(()=>lineState(2,"idle"),"second dialog ended");
    await until(()=>nativeChannels()==="0","both native channels torn down",45000);
    assert.equal(await evaluate(`document.getElementById("webphone-recent-calls").rows.length`),3,"Each completed dialog has one history row");
    await click("webphone-disconnect");await until(()=>nativeContacts()===0,"two-line deregistration",45000);
    await until(()=>evaluate(`!document.getElementById("webphone-connect").disabled`),"two-line disconnect completes",45000);
    console.log("Native two-line "+(expectRelay?"relay-only outbound":"direct waiting")+", hold, explicit switch/resume, slot reuse, independent encrypted echo, one SIP contact and teardown passed");
  }

  if(!expectRelay){
    // Verify real queue-operations navigation on the same disposable engine.
    // No caller is queued and no external call or provider is involved.
    const signOut=async()=>{
      await evaluate(`document.getElementById("logout").click();true`);
      await until(()=>evaluate(`document.readyState==="complete"&&document.getElementById("login")?.hidden===false`),"signed out browser");
    };
    const signIn=async(name,password)=>{
      await evaluate(`(()=>{const f=document.getElementById("account-login");f.elements.username.value=${JSON.stringify(name)};
        f.elements.password.value=${JSON.stringify(password)};f.requestSubmit();return true})()`);
      await until(()=>evaluate(`document.getElementById("shell")?.hidden===false`),"operations sign-in");
    };
    const openOperations=async()=>{
      await evaluate(`document.querySelector('[data-page="operations_board"]').click();true`);
      await until(()=>evaluate(`document.getElementById("operations-waiting").textContent==="0"&&
        document.querySelectorAll("#supervisor-table tbody tr").length===2&&
        document.getElementById("supervisor-status").textContent.startsWith("Membership observed")`),"native queue board and membership",45000);
    };
    await signOut();await signIn("web-operator",fixture.operator_account);await openOperations();
    assert.equal(await evaluate(`document.querySelectorAll("#supervisor-table button").length===0&&document.querySelector('[data-page="switchboard"]').hidden`),true,"Operations monitor may view but cannot change membership");
    assert.equal(await evaluate(`(()=>{const s=document.getElementById("operations-queue");s.value="221";s.dispatchEvent(new Event("change"));
      return document.querySelectorAll("#supervisor-table tbody tr").length===1&&document.querySelectorAll("#queue-wallboard-table tbody tr").length===1})()`),true,"Queue filter scopes both reports");
    await evaluate(`document.querySelector('[data-page="queue_report"]').click();true`);
    assert.equal(await evaluate(`document.querySelectorAll("#supervisor-table tbody tr").length===0&&document.getElementById("operations-waiting").textContent==="—"`),true,"Leaving operations clears live reports");
    await signOut();await signIn("web-admin",fixture.admin_account);await openOperations();
    await evaluate(`(()=>{const s=document.getElementById("operations-queue");s.value="221";s.dispatchEvent(new Event("change"));return true})()`);
    assert.equal(await evaluate(`(()=>{const b=[...document.querySelectorAll("#supervisor-table button")].find(b=>b.textContent==="Pause");
      if(!b)return false;const old=window.confirm;let asked=false;window.confirm=()=>{asked=true;return false};b.click();window.confirm=old;return asked})()`),true,"Administrator action requires explicit confirmation");
    assert.equal(await evaluate(`(()=>{const b=[...document.querySelectorAll("#supervisor-table button")].find(b=>b.textContent==="Pause");
      if(!b)return false;const old=window.confirm;window.confirm=()=>true;b.click();window.confirm=old;return true})()`),true);
    await until(()=>evaluate(`document.getElementById("supervisor-operation").textContent==="Queue operation verified by the engine."&&
      [...document.querySelectorAll("#supervisor-table button")].some(b=>b.textContent==="Resume")`),"native supervisor pause receipt",45000);
    await evaluate(`(()=>{const s=document.getElementById("operations-queue");s.value="221";s.dispatchEvent(new Event("change"));
      const b=[...document.querySelectorAll("#supervisor-table button")].find(b=>b.textContent==="Resume");if(!b)return false;
      const old=window.confirm;window.confirm=()=>true;b.click();window.confirm=old;return true})()`);
    await until(()=>evaluate(`document.getElementById("supervisor-operation").textContent==="Queue operation verified by the engine."&&
      [...document.querySelectorAll("#supervisor-table button")].some(b=>b.textContent==="Pause")`),"native supervisor resume receipt",45000);
    assert.equal(nativeChannels(),"0","Queue management does not originate calls");
    await signOut();
    console.log("Native operator read-only board, queue filtering, admin confirmation and engine-verified pause/resume passed");
  }

  } // internal-only direct/relay scenario
}catch(err){
  console.log("Sanitized browser SIP transaction trace",JSON.stringify(sipTrace));
  console.log("Sanitized browser signaling diagnostic codes",JSON.stringify(signalingTrace),{optionsAnswered});
  try{console.log("Native cleanup state",{contacts:nativeContacts(),contactState:nativeContactState(),channels:nativeChannels()});}catch{}
  if(ws?.readyState===WebSocket.OPEN){
    try{const status=await evaluate('({origin:location.origin,secure:isSecureContext,phone:document.getElementById("webphone-status")?.textContent||"",login:document.getElementById("login-error")?.textContent||""})');
      console.log("Disposable browser state",status);
      console.log("Sanitized ICE events",await evaluate("window.__pbxIceEvents?.slice(-25)"));
    }catch{}
  }
  throw err;
}finally{
  if(ws)ws.close();
  for(const entry of pending.values()){clearTimeout(entry.timer);entry.reject(Error("Browser fixture closed"));}
  // Stop only the private browser process group and its children. Retry
  // profile cleanup without masking the original media verification error.
  if(chrome.pid){
    try{process.kill(-chrome.pid,"SIGTERM");}catch{}
    await Promise.race([new Promise(resolve=>chrome.once("exit",resolve)),sleep(2000)]);
    try{process.kill(-chrome.pid,"SIGKILL");}catch{}
  }
  try{await rm(profile,{recursive:true,force:true,maxRetries:10,retryDelay:100});}
  catch{console.warn("Disposable Chrome profile cleanup will be completed by runner teardown");}
}
