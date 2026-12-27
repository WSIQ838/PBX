import {dialTarget} from "./number-policy.js";
export {dialTarget,editDialNumber,directoryDialNumber} from "./number-policy.js";
import {allowedTransferTarget,quickFeatureCode} from "./call-features.js";
// UI elapsed duration only, not a billing record or CDR.
export function connectedDuration(startedAt,now){
  const seconds=Math.max(0,Math.floor((now-startedAt)/1000));
  const minutes=Math.floor(seconds/60);
  return (minutes>=60?Math.floor(minutes/60)+":":"")+String(minutes%60).padStart(2,"0")+":"+String(seconds%60).padStart(2,"0");
}
export class Phone {
  constructor(create, update, time = 15000, closeTime = 35000, now = () => performance.now(), wallClock = () => Date.now(), transferTimeout = 30000, observer = {}) {
    this.create=create; this.update=update; this.time=time; this.closeTime=closeTime; this.now=now; this.wallClock=wallClock; this.epoch=0; this.ua=null; this.timer=null;
    this.callEpoch=0;this.transferAttempt=null;this.transferTimer=null;this.transferTimeout=transferTimeout;
    this.observer=observer;this.observation=null;this.observedNumber="";
    this.state={registration:"disconnected",call:"idle",direction:"",peer:"",startedAt:null,held:false,muted:false,busy:false,status:"Not connected",recentCalls:[],
      transferState:"",featureUsed:false,featureMessage:""};
  }
  patch(values){Object.assign(this.state,values);this.update({...this.state});}
  clearRecentCalls(){this.patch({recentCalls:[]});}
  clearFeatureAttempt(){
    ++this.callEpoch;clearTimeout(this.transferTimer);this.transferTimer=null;this.transferAttempt=null;
  }
  newCall(){
    this.clearFeatureAttempt();
    this.observedNumber="";
    try{this.observation=this.observer.start?.(this.profile)??null;}catch(_){this.observation=null;}
    return {transferState:"",featureUsed:false,featureMessage:""};
  }
  async requestTransfer(value){
    const s=this.state,ua=this.ua,n=allowedTransferTarget(this.profile,value);
    if(!ua||!n||s.registration!=="registered"||s.call!=="active"||s.held||s.busy||s.transferState||s.featureUsed||
       (s.direction==="outgoing"&&s.peer===n))return;
    const attempt={callEpoch:this.callEpoch};this.transferAttempt=attempt;
    const current=()=>this.transferAttempt===attempt&&this.callEpoch===attempt.callEpoch&&this.state.call==="active";
    const update=result=>{
      if(!current()||["reported-answered","refused","unknown"].includes(this.state.transferState))return;
      const messages={accepted:"PBX accepted the transfer request; destination answer not confirmed.",
        progress:"PBX reported transfer progress; wait for the destination.",
        "reported-answered":"PBX reported a destination answer. Verify the transferred call.",
        refused:"PBX refused the transfer. Check the original call before retrying from a new dialog."};
      // A late acceptance must not replace more advanced progress.
      if(!messages[result]||(result==="accepted"&&this.state.transferState==="progress"))return;
      if(["reported-answered","refused"].includes(result)){clearTimeout(this.transferTimer);this.transferTimer=null;}
      this.patch({transferState:result,featureMessage:messages[result]});
    };
    this.patch({transferState:"pending",featureMessage:"Sending blind transfer to "+n+"; do not hang up just to complete it.",busy:true});
    this.transferTimer=setTimeout(()=>{
      if(current()&&!["reported-answered","refused"].includes(this.state.transferState))
        this.patch({transferState:"unknown",busy:false,featureMessage:"No final transfer result. Verify the destination; do not repeat in this dialog."});
    },this.transferTimeout);
    try{
      await ua.transfer(dialTarget(n,this.profile.sip_domain),update);
    }catch(_){
      if(current()&&!["reported-answered","refused","unknown"].includes(this.state.transferState)){
        clearTimeout(this.transferTimer);this.transferTimer=null;
        this.patch({transferState:"unknown",featureMessage:"Transfer submission was not confirmed. Check the original call."});
      }
    }finally{if(current())this.patch({busy:false});}
  }
  async requestFeature(kind){
    const ua=this.ua,s=this.state,code=quickFeatureCode(this.profile,s,kind);
    if(!ua||!code||s.transferState||s.featureUsed)return;
    const epoch=this.callEpoch;
    this.patch({busy:true,featureUsed:true,featureMessage:"Sending "+code+"; listen for the PBX prompt."});
    try{
      await ua.sendFeatureCode(code);
      if(this.callEpoch===epoch&&this.state.call==="active")
        this.patch({featureMessage:"Tones queued, not confirmed by the PBX. Listen for the prompt or announcement before continuing."});
    }catch(_){
      if(this.callEpoch===epoch)this.patch({featureMessage:"Feature tones were not confirmed. Check the call and use the keypad only if needed."});
    }finally{if(this.callEpoch===epoch)this.patch({busy:false});}
  }
  // Browser observations only, deliberately not a durable CDR or verified
  // billing record. Never include SIP headers, DTMF, credentials or media.
  finishCall(failed=false){
    const s=this.state;
    const record=s.call!=="idle"&&s.direction?{direction:s.direction,peer:s.peer,endedAt:this.wallClock(),
          durationSeconds:s.startedAt===null?null:Math.max(0,Math.floor((this.now()-s.startedAt)/1000)),
          result:s.startedAt!==null?"Connected":failed?"Could not start":s.direction==="incoming"?"Not answered":"Not connected"}:null;
    const recentCalls=record?[record,...s.recentCalls].slice(0,30):s.recentCalls;
    const observation=this.observation,number=this.observedNumber;
    this.observation=null;this.observedNumber="";
    this.clearFeatureAttempt();
    const featureMessage=s.transferState&&s.transferState!=="reported-answered"&&s.transferState!=="refused"?
      "Original dialog ended; transfer outcome was not confirmed. Verify the destination.":s.featureUsed?
      "Original dialog ended. Verify the PBX feature outcome.":s.featureMessage;
    this.patch({call:"idle",direction:"",peer:"",startedAt:null,held:false,muted:false,busy:false,featureMessage,
      status:failed?"Call could not start. Check the number, microphone permission and engine.":"Call ended",recentCalls});
    // A completed observation may be saved only under the consent captured
    // when this exact dialog began. Disconnect/lost dialog is not invented.
    if(record&&observation){
      try{void Promise.resolve(this.observer.finish?.(observation,{...record,number})).catch(()=>{});}catch(_){}
    }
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
      onCallCreated:only(()=>{if(this.state.call==="idle")this.patch({...this.newCall(),call:"incoming",direction:"incoming",peer:"Unknown caller",startedAt:null,status:"Incoming call"});}),
      onCallReceived:only((peer,number)=>{
        const reset=this.state.call==="idle"?this.newCall():{};
        this.observedNumber=typeof number==="string"&&/^\+?[0-9]{1,15}$/.test(number)?number:"";
        this.patch({...reset,call:"incoming",direction:"incoming",peer:peer||"Unknown caller",startedAt:null,status:"Incoming call — answer or decline",busy:false});
      }),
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
    this.observation=null;this.observedNumber="";
    this.clearFeatureAttempt();
    this.patch({transferState:"",featureUsed:false,featureMessage:""});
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
    if(kind==="transfer")return this.requestTransfer(value);
    if(kind==="feature")return this.requestFeature(value);
    let action;
    try{
      if(kind==="call" && s.call==="idle"){
        const target=dialTarget(value,this.profile.sip_domain,this.profile.call_features?.external_dial_numbers);
        const reset=this.newCall();this.observedNumber=/^[1-9][0-9]{2,3}$/.test(value.trim())?value.trim():"";
        this.patch({...reset,call:"outgoing",direction:"outgoing",peer:value.trim(),startedAt:null,status:"Dialing "+value.trim()});action=()=>ua.call(target);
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
        else this.patch({status:kind==="call"?"Call could not start. Check the number, microphone permission and engine.":"Call action failed."});
      }
    }finally{if(epoch===this.epoch)this.patch({busy:false});}
  }
}
