// Browser phone controller. No credentials are written to storage or logged.
export function dialTarget(value, domain) {
  const n = value.trim();
  if (!/^(?:[1-9][0-9]{2,3}|\*(?:43|97|8|4[5-9][1-9][0-9]{2,3}|5[123][1-9][0-9]{2,3}\*[1-9][0-9]{2,3}))$/.test(n) ||
      /^(?:911|933|112|999|988)$/.test(n)) throw Error("Enter an internal extension or supported feature code.");
  return "sip:" + n + "@" + domain;
}
// Number preparation never sends DTMF or originates a call. The existing
// dialTarget validator remains authoritative when the explicit Call action runs.
export function editDialNumber(value, key) {
  if(key==="clear")return "";
  if(key==="backspace")return value.slice(0,-1);
  if(typeof key==="string"&&/^[0-9*#]$/.test(key)&&/^[0-9*#]{0,11}$/.test(value))return value+key;
  return value;
}
// Directory navigation prepares an internal extension, never a feature code,
// emergency number, external phone or automatic call.
export function directoryDialNumber(value,profile) {
  if(typeof value!=="string" || !/^[1-9][0-9]{2,3}$/.test(value) || value===profile.extension)return "";
  try{dialTarget(value,profile.sip_domain);return value;}catch{return "";}
}
// UI elapsed duration only, not a billing record or CDR.
export function connectedDuration(startedAt,now){
  const seconds=Math.max(0,Math.floor((now-startedAt)/1000));
  const minutes=Math.floor(seconds/60);
  return (minutes>=60?Math.floor(minutes/60)+":":"")+String(minutes%60).padStart(2,"0")+":"+String(seconds%60).padStart(2,"0");
}
export class Phone {
  constructor(create, update, time = 15000, closeTime = 35000, now = () => performance.now(), wallClock = () => Date.now()) {
    this.create=create; this.update=update; this.time=time; this.closeTime=closeTime; this.now=now; this.wallClock=wallClock; this.epoch=0; this.ua=null; this.timer=null;
    this.state={registration:"disconnected",call:"idle",direction:"",peer:"",startedAt:null,held:false,muted:false,busy:false,status:"Not connected",recentCalls:[]};
  }
  patch(values){Object.assign(this.state,values);this.update({...this.state});}
  clearRecentCalls(){this.patch({recentCalls:[]});}
  // Browser observations only, deliberately not a durable CDR or verified
  // billing record. Never include SIP headers, DTMF, credentials or media.
  finishCall(failed=false){
    const s=this.state;
    const recentCalls=s.call!=="idle"&&s.direction
      ?[{direction:s.direction,peer:s.peer,endedAt:this.wallClock(),
          durationSeconds:s.startedAt===null?null:Math.max(0,Math.floor((this.now()-s.startedAt)/1000)),
          result:s.startedAt!==null?"Connected":failed?"Could not start":s.direction==="incoming"?"Not answered":"Not connected"},
          ...s.recentCalls].slice(0,30)
      :s.recentCalls;
    this.patch({call:"idle",direction:"",peer:"",startedAt:null,held:false,muted:false,busy:false,
      status:failed?"Call could not start. Check the internal number, microphone permission and engine.":"Call ended",recentCalls});
  }
  async connect(profile,password) {
    if(this.ua || this.closing || this.state.busy || this.state.registration!=="disconnected") return;
    const epoch=++this.epoch;
    this.profile=profile;
    this.patch({registration:"connecting",status:"Connecting securely…",busy:false});
    const only=fn=>(...args)=>{if(epoch===this.epoch)fn(...args);};
    const fail=only(()=>{void this.close("Connection lost. Reconnect manually.");});
    const delegate={
      onRegistered:only(()=>{clearTimeout(this.timer);this.patch({registration:"registered",status:"Registered — ready"});}),
      onUnregistered:fail,onServerDisconnect:fail,
      onCallCreated:only(()=>{if(this.state.call==="idle")this.patch({call:"incoming",direction:"incoming",peer:"Unknown caller",startedAt:null,status:"Incoming call"});}),
      onCallReceived:only(peer=>this.patch({call:"incoming",direction:"incoming",peer:peer||"Unknown caller",startedAt:null,status:"Incoming call — answer or decline",busy:false})),
      onCallAnswered:only(()=>this.patch({call:"active",startedAt:this.state.startedAt??this.now(),status:"Call connected",busy:false})),
      onCallHangup:only(()=>this.finishCall()),
      onCallHold:only(held=>this.patch({held,status:held?"On hold":"Call connected",busy:false}))
    };
    try{
      this.ua=this.create(profile,password,delegate);
      const ua=this.ua;
      this.timer=setTimeout(only(()=>{void this.close("Registration timed out. Check the extension password and PBX.");}),this.time);
      await ua.connect();
      if(epoch!==this.epoch){await ua.disconnect();return;}
      await ua.register();
      if(epoch!==this.epoch){await ua.disconnect();}
    }catch(_){if(epoch===this.epoch)await this.close("Could not connect or register. Check certificate trust, password and network.");}
  }
  async close(message="Disconnected") {
    this.clearRecentCalls();
    if(this.closing)return this.closing.catch(()=>{});
    if(!this.ua && this.state.registration==="disconnecting")return;
    const ua=this.ua;this.ua=null;++this.epoch;
    clearTimeout(this.timer);
    if(ua){
      this.patch({registration:"disconnecting",call:"idle",direction:"",peer:"",startedAt:null,held:false,muted:false,busy:false,status:"Disconnecting…"});
      for(const track of ua.localMediaStream?.getTracks()||[])track.stop();
      for(const track of ua.remoteMediaStream?.getTracks()||[])track.stop();
      // SIP.js graceful shutdown waits for the registrar and dialog
      // responses. Do not claim disconnection or allow a second registration
      // while the old transport may still be alive.
      const deadline=setTimeout(()=>this.patch({status:"Disconnect not confirmed. Close this phone page if cleanup does not finish."}),this.closeTime);
      this.closing=Promise.resolve().then(()=>ua.disconnect());
      try{await this.closing;}
      catch(_){
        this.profile=null;
        this.patch({status:"Disconnect failed. Close this phone page before reconnecting."});
        return;
      }finally{clearTimeout(deadline);this.closing=null;}
    }
    this.profile=null;
    this.patch({registration:"disconnected",call:"idle",direction:"",peer:"",startedAt:null,held:false,muted:false,busy:false,status:message});
  }
  async action(kind, value=""){
    const ua=this.ua,epoch=this.epoch,s=this.state;
    if(!ua || s.registration!=="registered" || s.busy)return;
    let action;
    try{
      if(kind==="call" && s.call==="idle"){
        const target=dialTarget(value,this.profile.sip_domain);
        this.patch({call:"outgoing",direction:"outgoing",peer:value.trim(),startedAt:null,status:"Dialing "+value.trim()});action=()=>ua.call(target);
      }else if(kind==="answer" && s.call==="incoming")action=()=>ua.answer();
      else if(kind==="decline" && s.call==="incoming")action=()=>ua.decline();
      else if(kind==="hangup" && ["outgoing","active"].includes(s.call))action=()=>ua.hangup();
      else if(kind==="hold" && s.call==="active")action=()=>s.held?ua.unhold():ua.hold();
      else if(kind==="mute" && s.call==="active"){
        if(s.muted)ua.unmute();else ua.mute();
        this.patch({muted:ua.isMuted()});return;
      }else if(kind==="dtmf" && s.call==="active" && !s.held && /^[0-9*#]$/.test(value))action=()=>ua.sendDTMF(value);
      else return;
      this.patch({busy:true});
      await action();
    }catch(_){
      if(epoch===this.epoch){
        if(kind==="call" && s.call==="outgoing")this.finishCall(true);
        else this.patch({status:kind==="call"?"Call could not start. Check the internal number, microphone permission and engine.":"Call action failed."});
      }
    }finally{if(epoch===this.epoch)this.patch({busy:false});}
  }
}
