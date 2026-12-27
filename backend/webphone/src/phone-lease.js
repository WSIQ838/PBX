// A UI lease is not a carrier authorization token. It only closes the existing
// single browser phone if the assigned portal session or configuration changes.
const fields=["extension","aor","sip_domain","wss_url","media_security","generated_revision","ice_transport_policy"];
function sameFeatures(a,b){
  if(!a||!b||typeof a.dtmf_transfer!=="boolean"||typeof a.pickup!=="boolean"||
    a.dtmf_transfer!==b.dtmf_transfer||a.pickup!==b.pickup)return false;
  return ["native_refer_targets","dtmf_transfer_targets","parking_slots","parking_targets","external_dial_numbers"].every(key=>
    Array.isArray(a[key])&&Array.isArray(b[key])&&a[key].length===b[key].length&&a[key].every((value,i)=>typeof value==="string"&&value===b[key][i]));
}
export function samePhoneBinding(profile,lease){
  return !!profile&&!!lease&&fields.every(key=>Object.hasOwn(profile,key)&&Object.hasOwn(lease,key)&&profile[key]===lease[key])&&
    sameFeatures(profile.call_features,lease.call_features);
}
export class PhoneLease {
  constructor(onLost,interval=15000,timeout=8000){
    this.onLost=onLost;this.interval=interval;this.timeout=timeout;
    this.epoch=0;this.timer=null;this.pending=null;this.checkTimer=null;this.controller=null;this.cancelCheck=null;
  }
  start(profile,load){
    this.stop();this.profile=profile;this.load=load;
    this.timer=setInterval(()=>void this.check(),this.interval);
  }
  stop(){
    this.epoch++;
    clearInterval(this.timer);clearTimeout(this.checkTimer);
    this.controller?.abort();this.cancelCheck?.(Error("lease stopped"));
    this.timer=null;this.checkTimer=null;this.controller=null;this.pending=null;this.cancelCheck=null;this.profile=null;this.load=null;
  }
  check(){
    if(!this.load)return Promise.resolve(false);
    if(this.pending)return this.pending;
    const epoch=this.epoch,profile=this.profile,load=this.load,controller=new AbortController();
    this.controller=controller;
    const deadline=new Promise((_,reject)=>{this.cancelCheck=reject;this.checkTimer=setTimeout(()=>{
      controller.abort();reject(Error("lease timeout"));
    },this.timeout);});
    const work=Promise.race([Promise.resolve().then(()=>load(controller.signal)),deadline]).then(lease=>{
      if(epoch!==this.epoch)return false;
      if(!samePhoneBinding(profile,lease))throw Error("lease changed");
      return true;
    }).catch(()=>{
      if(epoch===this.epoch){this.stop();this.onLost();}
      return false;
    }).finally(()=>{
      if(epoch===this.epoch){clearTimeout(this.checkTimer);this.checkTimer=null;this.controller=null;this.cancelCheck=null;this.pending=null;}
    });
    this.pending=work;
    return work;
  }
}
