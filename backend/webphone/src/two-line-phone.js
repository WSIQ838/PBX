import {dialTarget} from "./number-policy.js";

const empty=slot=>({slot,key:null,call:"idle",direction:"",peer:"",number:"",startedAt:null,held:false,muted:false,observation:null});

// Optional explicit two-line mode. Hold/answer/resume transitions wait for
// native callbacks. No automatic switching/resume, conferencing or REFER.
export class TwoLinePhone {
  constructor(create,update,now=()=>performance.now(),wall=()=>Date.now(),timeout=15000,closeTime=35000,observer={}){
    Object.assign(this,{create,update,now,wall,timeout,closeTime,observer});
    this.epoch=0;this.callEpoch=0;this.ua=null;this.selected=1;this.lines=[empty(1),empty(2)];
    this.registration="disconnected";this.status="Not connected";this.recentCalls=[];this.pending=null;this.timer=null;this.publish(false);
  }
  line(slot=this.selected){return this.lines[slot-1];}
  current(slot,key){const line=this.line(slot);return line?.key===key&&key!==null?line:null;}
  otherSafe(slot){
    return this.lines.every(l=>l.slot===slot||["idle","incoming"].includes(l.call)||l.call==="active"&&l.held);
  }
  canSelect(slot){return this.registration==="registered"&&!this.pending&&this.otherSafe(slot)&&[1,2].includes(slot);}
  publish(notify=true){
    const l=this.line();
    this.state={registration:this.registration,call:l.call,direction:l.direction,peer:l.peer,startedAt:l.startedAt,held:l.held,muted:l.muted,
      busy:!!this.pending,status:this.status,recentCalls:[...this.recentCalls],transferState:"",featureUsed:false,featureMessage:"",
      lineLimit:2,selectedLine:this.selected,lines:this.lines.map(({slot,call,peer,held})=>({slot,call,peer,held,canSelect:this.canSelect(slot)}))};
    if(notify)this.update({...this.state});
  }
  select(slot){
    if(slot===this.selected||!this.canSelect(slot))return false;
    this.selected=slot;++this.callEpoch;this.status=this.line().call==="idle"?"Ready on line "+slot:this.line().held?"On hold":"Incoming call";
    this.publish();return true;
  }
  clearRecentCalls(){this.recentCalls=[];this.publish();}
  capture(){try{return this.observer.start?.(this.profile)??null;}catch{return null;}}
  arrival(slot,key,direction){
    if(this.registration!=="registered"||!this.line(slot)||this.line(slot).key!==null||
       !["incoming","outgoing"].includes(direction)||
       direction==="outgoing"&&(this.pending?.kind!=="call"||this.pending.slot!==slot)){
      void this.close("Unexpected dialog; phone disconnected for safety.");return;
    }
    const l={...empty(slot),key,call:direction,direction,peer:direction==="incoming"?"Unknown caller":this.pending.number,
      number:direction==="outgoing"&&/^[1-9][0-9]{2,3}$/.test(this.pending.number)?this.pending.number:"",
      observation:this.capture()};
    this.lines[slot-1]=l;++this.callEpoch;
    if(slot===this.selected)this.status=direction==="incoming"?"Incoming call — answer or decline":"Dialing "+l.peer;
    this.publish();
  }
  received(slot,key,peer,number){
    const l=this.current(slot,key);if(!l||l.call!=="incoming")return;
    l.peer=peer||"Unknown caller";l.number=/^\+?[0-9]{1,15}$/.test(number||"")?number:"";
    this.publish();
  }
  settle(op=this.pending){
    if(!op||this.pending!==op)return false;
    clearTimeout(op.timer);this.pending=null;return true;
  }
  established(slot,key){
    const l=this.current(slot,key);if(!l)return;
    if(slot!==this.selected||!this.otherSafe(slot)||!this.ua?.otherMediaQuiet(slot)||
       !(l.call==="outgoing"||l.call==="incoming"&&this.pending?.kind==="answer"&&this.pending.slot===slot&&this.pending.key===key)){
      void this.close("Unexpected media state; phone disconnected for safety.");return;
    }
    try{this.ua.activate(slot,key);}catch{void this.close("Media isolation not confirmed; phone disconnected.");return;}
    l.call="active";l.startedAt=this.now();this.status="Call connected";
    if(this.pending?.slot===slot&&["answer","call"].includes(this.pending.kind))this.settle();
    this.publish();
  }
  held(slot,key,value){
    const l=this.current(slot,key),op=this.pending;
    if(!l||l.call!=="active"||typeof value!=="boolean")return;
    if(!op||op.slot!==slot||op.key!==key||!["hold","resume"].includes(op.kind)){
      // SDK updates only on our own re-INVITEs. A late/unexpected result must
      // not revive a muted foreground or permit a racing second call.
      void this.close("Unmatched hold result; phone disconnected for safety.");return;
    }
    l.held=value;this.settle(op);++this.callEpoch;
    if(!value&&(slot!==this.selected||!this.otherSafe(slot)||!this.ua?.otherMediaQuiet(slot))){
      void this.close("Unsafe resume result; phone disconnected for safety.");return;
    }
    if(!value){try{this.ua.activate(slot,key);}catch{void this.close("Resume isolation not confirmed; phone disconnected.");return;}}
    this.status=value===(op.kind==="hold")?(value?"On hold":"Call connected"):"PBX rejected the requested hold change.";
    this.publish();
  }
  ended(slot,key,failed=false){
    const l=this.current(slot,key);if(!l)return;
    if(this.pending?.slot===slot)this.settle();
    const record={direction:l.direction,peer:l.peer,endedAt:this.wall(),durationSeconds:l.startedAt===null?null:Math.max(0,Math.floor((this.now()-l.startedAt)/1000)),
      result:l.startedAt!==null?"Connected":failed?"Could not start":l.direction==="incoming"?"Not answered":"Not connected"};
    this.recentCalls=[record,...this.recentCalls].slice(0,30);
    this.lines[slot-1]=empty(slot);++this.callEpoch;
    if(slot===this.selected)this.status="Call ended";
    if(l.observation){try{void Promise.resolve(this.observer.finish?.(l.observation,{...record,number:l.number})).catch(()=>{});}catch{}}
    this.publish();
  }
  async connect(profile,password){
    if(this.ua||this.closing||this.registration!=="disconnected")return;
    const epoch=++this.epoch;this.profile=profile;this.registration="connecting";this.status="Connecting securely…";this.publish();
    const only=fn=>(...a)=>{if(this.epoch===epoch)fn(...a);};
    const lost=only(()=>void this.close("Connection lost. Reconnect manually."));
    const d={onRegistered:only(()=>{clearTimeout(this.timer);this.registration="registered";this.status="Registered — ready";this.publish();}),
      onUnregistered:lost,onServerDisconnect:lost,onUnsafe:only(()=>void this.close("Unsafe dialog state; phone disconnected.")),
      onCreated:only((...a)=>this.arrival(...a)),onReceived:only((...a)=>this.received(...a)),
      onAnswered:only((...a)=>this.established(...a)),onHeld:only((...a)=>this.held(...a)),onEnded:only((...a)=>this.ended(...a))};
    try{
      const ua=this.ua=this.create(profile,password,d);
      this.timer=setTimeout(only(()=>void this.close("Registration timed out.")),this.timeout);
      await ua.connect();if(this.epoch!==epoch){await ua.disconnect();return;}
      await ua.register();if(this.epoch!==epoch)await ua.disconnect();
    }catch{if(this.epoch===epoch)await this.close("Could not connect or register.");}
  }
  async close(message="Disconnected"){
    if(this.closing)return this.closing.catch(()=>{});
    if(!this.ua&&this.registration==="disconnecting")return;
    const ua=this.ua;this.ua=null;++this.epoch;++this.callEpoch;clearTimeout(this.timer);this.settle();
    this.lines=[empty(1),empty(2)];this.selected=1;this.recentCalls=[];this.profile=null;
    if(ua){
      ua.quiesce?.();
      this.registration="disconnecting";this.status="Disconnecting…";this.publish();
      const deadline=setTimeout(()=>{this.status="Disconnect not confirmed. Close this phone page.";this.publish();},this.closeTime);
      this.closing=Promise.resolve().then(()=>ua.disconnect());
      try{await this.closing;}catch{this.status="Disconnect failed. Close this phone page before reconnecting.";this.publish();return;}
      finally{clearTimeout(deadline);this.closing=null;}
    }
    this.registration="disconnected";this.status=message;this.publish();
  }
  media(){
    const l=this.line();
    if(this.registration!=="registered"||l.call!=="active"||l.held||!this.otherSafe(l.slot)||
       ["hold","resume","hangup"].includes(this.pending?.kind))return {};
    return this.ua?.media(l.slot,l.key)??{};
  }
  async action(kind,value=""){
    const ua=this.ua,l=this.line(),slot=l.slot,key=l.key,epoch=this.epoch;
    if(!ua||this.registration!=="registered"||this.pending)return;
    let work,number,wait=false;
    try{
      if(kind==="call"&&l.call==="idle"&&this.otherSafe(slot)){
        number=value.trim();const target=dialTarget(number,this.profile.sip_domain,this.profile.call_features?.external_dial_numbers);
        work=()=>ua.call(slot,target);
      }else if(kind==="answer"&&l.call==="incoming"&&this.otherSafe(slot)){work=()=>ua.answer(slot,key);wait=true;}
      else if(kind==="decline"&&l.call==="incoming"){work=()=>ua.decline(slot,key);wait=true;}
      else if(kind==="hangup"&&["outgoing","active"].includes(l.call)){work=()=>ua.hangup(slot,key);wait=true;}
      else if(kind==="hold"&&l.call==="active"){
        if(l.held){if(!this.otherSafe(slot))return;kind="resume";work=()=>ua.resume(slot,key);}
        else work=()=>ua.hold(slot,key);
        wait=true;
      }else if(kind==="mute"&&l.call==="active"&&!l.held&&this.otherSafe(slot)){
        l.muted=ua.mute(slot,key,!l.muted);this.publish();return;
      }else if(kind==="dtmf"&&l.call==="active"&&!l.held&&this.otherSafe(slot)&&/^[0-9*#]$/.test(value)){work=()=>ua.dtmf(slot,key,value);}
      else return;
    }catch{this.status="Invalid or unavailable call action.";this.publish();return;}
    const op={kind,slot,key,number,epoch,timer:null};
    this.pending=op;op.timer=setTimeout(()=>{if(this.pending===op)void this.close("Call action not confirmed. Phone disconnected for safety.");},this.timeout);
    this.publish();
    try{
      await work();
      if(this.pending===op&&!wait){this.settle(op);this.publish();}
    }catch{
      if(this.epoch===epoch&&this.pending===op){
        // Failed requests can still leave a SIP dialog alive. Do not free
        // the slot or let another call start without verified termination.
        void this.close("Call action failed or was not confirmed. Phone disconnected.");
      }
    }
  }
}
