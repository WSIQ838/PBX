import {referNotifyResult} from "./call-features.js";
// Adapter around SIP.js' public SessionManager. Keep exactly one session and
// expose the remote identity on incoming INVITEs without accessing private API.
export function callerNumber(identity){
  return typeof identity?.uri?.user==="string"&&/^\+?[0-9]{1,15}$/.test(identity.uri.user)?identity.uri.user:"";
}
export function callerLabel(identity){
  const name=typeof identity?.displayName==="string"
    ?identity.displayName.replace(/[\p{Cc}\p{Cf}]/gu," ").trim().slice(0,60):"";
  const number=callerNumber(identity);
  return name&&number&&name!==number?name+" ("+number+")":name||number||"Unknown caller";
}

export class SingleSessionUser {
  constructor(Manager, server, options){
    this.session=null;
    const d=options.delegate;
    const own=(s,fn)=>{if(this.session===s)fn();};
    this.manager=new Manager(server,{...options,maxSimultaneousSessions:1,delegate:{
      onRegistered:()=>d.onRegistered?.(),
      onUnregistered:()=>d.onUnregistered?.(),
      onServerDisconnect:()=>d.onServerDisconnect?.(),
      onCallCreated:s=>{
        // Guard even if the manager reports a racing second invitation;
        // never replace the session the user is already handling.
        if(!this.session){this.session=s;d.onCallCreated?.();}
      },
      onCallReceived:s=>{
        if(this.session!==s){void Promise.resolve().then(()=>this.manager.decline(s)).catch(()=>{});return;}
        d.onCallReceived?.(callerLabel(s.remoteIdentity),callerNumber(s.remoteIdentity));
      },
      onCallAnswered:s=>own(s,()=>d.onCallAnswered?.()),
      onCallHangup:s=>own(s,()=>{this.session=null;d.onCallHangup?.();}),
      onCallHold:(s,held)=>own(s,()=>d.onCallHold?.(held))
    }});
  }
  get localMediaStream(){return this.session?this.manager.getLocalMediaStream(this.session):undefined;}
  get remoteMediaStream(){return this.session?this.manager.getRemoteMediaStream(this.session):undefined;}
  needSession(){if(!this.session)throw Error("No current call");return this.session;}
  connect(){return this.manager.connect();}
  register(){return this.manager.register();}
  disconnect(){return this.manager.disconnect();}
  call(target){if(this.session)return Promise.reject(Error("Call already active"));return this.manager.call(target);}
  answer(){return this.manager.answer(this.needSession());}
  decline(){return this.manager.decline(this.needSession());}
  hangup(){return this.manager.hangup(this.needSession());}
  hold(){return this.manager.hold(this.needSession());}
  unhold(){return this.manager.unhold(this.needSession());}
  mute(){return this.manager.mute(this.needSession());}
  unmute(){return this.manager.unmute(this.needSession());}
  isMuted(){return this.manager.isMuted(this.needSession());}
  sendDTMF(digit){return this.manager.sendDTMF(this.needSession(),digit);}
  // Queue the entire fixed sequence once, instead of overwriting the RTP DTMF
  // sender buffer with multiple back-to-back single-tone calls.
  sendFeatureCode(code){
    if(!["#1","*2","#72"].includes(code))throw Error("Unsupported feature code");
    const handler=this.needSession().sessionDescriptionHandler;
    if(typeof handler?.sendDtmf!=="function"||!handler.sendDtmf(code,{duration:120,interToneGap:90}))
      throw Error("Feature tones unavailable");
    return new Promise(resolve=>setTimeout(resolve,800));
  }
  transfer(target,report){
    const session=this.needSession();
    const own=result=>{if(this.session===session)report(result);};
    return this.manager.transfer(session,target,{
      requestDelegate:{onAccept:()=>own("accepted"),onReject:()=>own("refused"),onRedirect:()=>own("refused")},
      onNotify:notification=>{
        // Acknowledge the in-dialog NOTIFY even when the status is unknown.
        void Promise.resolve().then(()=>notification.accept()).catch(()=>{});
        const result=referNotifyResult(notification.request);
        if(result)own(result);
      }
    });
  }
}
