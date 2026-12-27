import {callerLabel,callerNumber} from "./session-user.js";

// A single public SessionManager and a strict two-slot admission gate. The
// library's own limit is not relied on for races or incoming REFER-created
// sessions. No SIP identifiers or session objects are exposed to the UI.
// SIP.js publicly supports a media-stream factory and per-session description
// handlers. Newly acquired microphone tracks start disabled. A held or
// non-selected peer cannot be re-enabled by an SDK re-INVITE callback.
export function guardedHandlerFactory(factory,acquire,permitted,current,remember=()=>{}){
  return (session,options)=>{
    const handler=factory(async constraints=>{
      const stream=await acquire(constraints);
      for(const track of stream.getTracks())track.enabled=false;
      if(!current(session)){for(const track of stream.getTracks())track.stop();throw Error("Dialog closed");}
      remember(session,stream);
      // Preserve mute and hold: acquisition itself never activates a sender.
      return stream;
    })(session,options);
    for(const method of ["enableSenderTracks","enableReceiverTracks"]){
      const original=handler[method].bind(handler);
      handler[method]=enabled=>original(!!enabled&&permitted(session));
    }
    const quiet=event=>{if(!permitted(session)&&event.track)event.track.enabled=false;};
    handler.peerConnection?.addEventListener("track",quiet);
    return handler;
  };
}
export class TwoLineUser {
  constructor(Manager,server,options,isIncoming,mediaFactory=null){
    this.slots=new Map();this.acquired=new Map();this.sequence=0;this.outgoing=null;this.closed=false;this.permitted=null;
    this.isIncoming=isIncoming;this.delegate=options.delegate;
    const d=this.delegate;
    // Do not give the SDK a shared media element. Only the chosen established
    // dialog is attached by the UI; cleanup of another dialog cannot clear it.
    const uaOptions={...options.userAgentOptions};
    if(mediaFactory)uaOptions.sessionDescriptionHandlerFactory=guardedHandlerFactory(mediaFactory.factory,mediaFactory.acquire,
      session=>!this.closed&&this.permitted===session,session=>!this.closed&&!!this.find(session),
      (session,stream)=>{const tracks=this.acquired.get(session)||new Set();for(const track of stream.getTracks())tracks.add(track);this.acquired.set(session,tracks);});
    this.manager=new Manager(server,{...options,userAgentOptions:uaOptions,media:{constraints:options.media?.constraints},maxSimultaneousSessions:2,delegate:{
      onRegistered:()=>{if(!this.closed)d.onRegistered?.();},
      onUnregistered:()=>{if(!this.closed)d.onUnregistered?.();},
      onServerDisconnect:()=>{if(!this.closed)d.onServerDisconnect?.();},
      onCallCreated:s=>this.created(s),
      onCallReceived:s=>{
        const row=this.find(s);
        if(!row||this.closed){this.reject(s);return;}
        d.onReceived?.(row.slot,row.key,callerLabel(s.remoteIdentity),callerNumber(s.remoteIdentity));
      },
      onCallAnswered:s=>{
        const row=this.find(s);
        if(!row||this.closed){this.reject(s);return;}
        d.onAnswered?.(row.slot,row.key);
      },
      onCallHangup:s=>{
        const row=this.find(s);if(!row)return;
        // SIP.js may report Terminating before the handler has closed.
        // Revoke and stop this peer before releasing its slot.
        if(this.permitted===s)this.permitted=null;
        this.stopDialog(s);
        this.slots.delete(row.slot);
        if(!this.closed)d.onEnded?.(row.slot,row.key);
      },
      onCallHold:(s,held)=>{
        const row=this.find(s);
        if(row&&!this.closed)d.onHeld?.(row.slot,row.key,held);
      }
    }});
  }
  find(session){return [...this.slots.values()].find(row=>row.session===session);}
  created(session){
    // initSession installs its own REFER callback after onCallCreated. Replace
    // it once initialization is complete, before subsequent transport events.
    queueMicrotask(()=>{
      if(session.delegate)session.delegate.onRefer=referral=>{void Promise.resolve().then(()=>referral.reject()).catch(()=>{});};
    });
    const incoming=this.isIncoming(session),pending=this.outgoing;
    const slot=incoming?[1,2].find(n=>!this.slots.has(n)):pending?.slot;
    if(this.closed||!slot||this.slots.has(slot)||(!incoming&&!pending)){
      // Incoming invitations also pass through onCallReceived, which will
      // reject them. An unsolicited outgoing dialog is a protocol fault.
      if(!incoming)this.reject(session,true);
      return;
    }
    const row={slot,key:++this.sequence,session};
    this.slots.set(slot,row);
    if(!incoming)pending.created=true;
    this.delegate.onCreated?.(slot,row.key,incoming?"incoming":"outgoing");
  }
  reject(session,unexpected=false){
    // Defer until SDK has installed its termination handler.
    queueMicrotask(()=>{
      if(unexpected){this.delegate.onUnsafe?.();return;}
      if(!this.closed)void Promise.resolve().then(()=>this.manager.decline(session)).catch(()=>this.delegate.onUnsafe?.());
      else void Promise.resolve().then(()=>this.manager.hangup(session)).catch(()=>{});
    });
  }
  row(slot,key){
    const row=this.slots.get(slot);
    if(this.closed||!row||row.key!==key)throw Error("Dialog is no longer current");
    return row;
  }
  connect(){return this.manager.connect();}
  register(){return this.manager.register();}
  // All existing live peer tracks except the requested slot must be disabled
  // or absent. Confirmed hold signaling alone is not adequate media evidence.
  otherMediaQuiet(slot){
    for(const row of this.slots.values()){
      if(row.slot===slot)continue;
      const pc=row.session.sessionDescriptionHandler?.peerConnection;
      if(!pc)continue;
      for(const endpoint of [...pc.getSenders(),...pc.getReceivers()])
        if(endpoint.track?.readyState!=="ended"&&endpoint.track?.enabled===true)return false;
    }
    return true;
  }
  async call(slot,target){
    if(this.closed||![1,2].includes(slot)||this.slots.has(slot)||this.outgoing||this.permitted!==null||!this.otherMediaQuiet(slot))throw Error("Line unavailable");
    const pending={slot,created:false};this.outgoing=pending;
    try{
      const work=this.manager.call(target);
      // The pinned public manager creates Inviter synchronously before
      // returning the promise. Do not accidentally assign a later dialog.
      if(!pending.created){void Promise.resolve(work).catch(()=>{});this.delegate.onUnsafe?.();throw Error("No outgoing dialog created");}
      await work;
    }finally{if(this.outgoing===pending)this.outgoing=null;}
  }
  answer(slot,key){
    const row=this.row(slot,key);if(this.permitted!==null||!this.otherMediaQuiet(slot))throw Error("Other line media is not held");
    return this.manager.answer(row.session);
  }
  decline(slot,key){return this.manager.decline(this.row(slot,key).session);}
  hangup(slot,key){const {session}=this.row(slot,key);this.deactivate(session);return this.manager.hangup(session);}
  activate(slot,key){
    const {session}=this.row(slot,key),handler=session.sessionDescriptionHandler;
    if(!handler||!this.otherMediaQuiet(slot)||this.permitted&&this.permitted!==session)throw Error("Unsafe foreground media");
    this.permitted=session;
    handler.enableReceiverTracks(true);
    handler.enableSenderTracks(!this.manager.isMuted(session));
  }
  deactivate(session){
    if(this.permitted===session)this.permitted=null;
    const handler=session.sessionDescriptionHandler;
    if(handler?.peerConnection){handler.enableReceiverTracks(false);handler.enableSenderTracks(false);}
  }
  hold(slot,key){
    const {session}=this.row(slot,key);this.deactivate(session);
    return this.manager.hold(session);
  }
  resume(slot,key){
    const row=this.row(slot,key);if(this.permitted!==null||!this.otherMediaQuiet(slot))throw Error("Other line media is not held");
    return this.manager.unhold(row.session);
  }
  mute(slot,key,muted){
    const row=this.row(slot,key);
    if(this.permitted!==row.session||!this.otherMediaQuiet(slot))throw Error("Other line media is not held");
    if(muted)this.manager.mute(row.session);else this.manager.unmute(row.session);
    return this.manager.isMuted(row.session);
  }
  dtmf(slot,key,digit){const {session}=this.row(slot,key);if(this.permitted!==session||!this.otherMediaQuiet(slot))throw Error("No foreground dialog");return this.manager.sendDTMF(session,digit);}
  media(slot,key){
    try{
      const {session}=this.row(slot,key);
      return this.permitted===session?{peer:session.sessionDescriptionHandler?.peerConnection,stream:this.manager.getRemoteMediaStream(session)}:{};
    }catch{return {};}
  }
  stopDialog(session){
    const tracks=this.acquired.get(session)||new Set();
    this.acquired.delete(session);
    try{
      const pc=session.sessionDescriptionHandler?.peerConnection;
      if(pc)for(const endpoint of [...pc.getSenders(),...pc.getReceivers()])if(endpoint.track)tracks.add(endpoint.track);
    }catch{}
    for(const get of ["getLocalMediaStream","getRemoteMediaStream"]){
      try{for(const track of this.manager[get](session)?.getTracks()||[])tracks.add(track);}catch{}
    }
    for(const track of tracks){
      try{track.enabled=false;}catch{}
      try{track.stop();}catch{}
    }
  }
  stopMedia(){
    // Include all slots, not just the foreground dialog.
    for(const {session} of this.slots.values())this.stopDialog(session);
  }
  quiesce(){
    this.closed=true;this.permitted=null;
    // A media-cleanup problem must not suppress transport shutdown.
    try{this.stopMedia();}catch{}
  }
  async disconnect(){
    this.quiesce();
    await this.manager.disconnect();
    this.slots.clear();
  }
}
