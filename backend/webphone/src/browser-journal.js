// Explicit opt-in and account/session-scoped transport. No localStorage,
// sessionStorage, raw caller labels, SIP headers, credentials or offline queue.
const RESULTS={"Connected":"connected","Not answered":"not-answered","Not connected":"not-connected","Could not start":"could-not-start"};
export function observationPayload(context,record,eventId){
  const result=RESULTS[record.result];
  if(!context||!result||!["incoming","outgoing"].includes(record.direction)||!/^[a-f0-9]{32}$/.test(eventId))return null;
  const incoming=record.direction==="incoming";
  // Do not infer a number from an arbitrary display name.
  let peer=typeof record.number==="string"?record.number:"";
  if(incoming){if(!/^\+?[0-9]{1,15}$/.test(peer))peer="";}
  else if(!/^[1-9][0-9]{2,3}$/.test(peer)||/^(911|933|112|999|988)$/.test(peer))peer="";
  const duration=result==="connected"&&Number.isSafeInteger(record.durationSeconds)&&record.durationSeconds>=0
    ?Math.min(604800,record.durationSeconds):null;
  if(result==="connected"&&duration===null)return null;
  return {event_id:eventId,generation:context.generation,revision:context.revision,
    direction:record.direction,peer,result,connected_seconds:duration};
}
export class BrowserJournal {
  constructor(update,id=()=>crypto.randomUUID().replaceAll("-",""),timeout=8000){
    this.update=update;this.id=id;this.timeout=timeout;this.epoch=0;this.transport=null;this.tail=Promise.resolve();
    this.controller=null;this.pending=0;this.mutating=false;this.data=null;this.message="";
  }
  snapshot(){return {data:this.data,busy:this.pending>0,mutating:this.mutating,message:this.message};}
  emit(){this.update(this.snapshot());}
  detach(){
    ++this.epoch;this.controller?.abort();this.transport=null;this.controller=null;this.tail=Promise.resolve();
    this.pending=0;this.mutating=false;this.data=null;this.message="";this.emit();
  }
  attach(transport){
    this.detach();this.transport=transport;
    if(transport)void this.refresh();
  }
  capture(profile){
    if(!this.transport||!this.data?.enabled||this.mutating||!Number.isSafeInteger(profile?.generated_revision))return null;
    return {epoch:this.epoch,generation:this.data.generation,revision:profile.generated_revision};
  }
  async request(transport,method,body){
    const controller=new AbortController();this.controller=controller;
    let timer;
    const timeout=new Promise((_,reject)=>{timer=setTimeout(()=>{controller.abort();reject(Error("History request timeout"));},this.timeout);});
    try{return await Promise.race([Promise.resolve().then(()=>transport(method,body,controller.signal)),timeout]);}
    finally{clearTimeout(timer);if(this.controller===controller)this.controller=null;}
  }
  enqueue(method,body,success,guard=()=>true,settled=()=>{}){
    if(!this.transport||this.pending>=8)return Promise.resolve(false);
    const epoch=this.epoch,transport=this.transport;this.pending++;this.emit();
    const run=async()=>{
      if(epoch!==this.epoch)return false;
      try{
        if(!guard())return false;
        const data=await this.request(transport,method,body);
        if(epoch!==this.epoch)return false;
        if(!data||typeof data.supported!=="boolean"||typeof data.enabled!=="boolean"||
           !Array.isArray(data.entries)||data.entries.length>100||
           (data.enabled&&!/^[a-f0-9]{32}$/.test(data.generation)))throw Error("Invalid history response");
        this.data=data;this.message=success;return true;
      }catch(_){
        if(epoch===this.epoch){
          // Fail closed locally: no queued observations use unconfirmed consent.
          this.data=null;this.message="Saved history unavailable or changed. Refresh to verify; a call may not have been saved.";
        }
        return false;
      }finally{
        if(epoch===this.epoch){this.pending--;settled();this.emit();}
      }
    };
    const work=this.tail.then(run,run);this.tail=work.catch(()=>false);return work;
  }
  refresh(){
    if(this.pending)return Promise.resolve(false);
    return this.enqueue("GET",undefined,"");
  }
  change(action){
    if(!this.data?.supported||this.mutating||this.pending>=8||!["enable","disable","clear"].includes(action))return Promise.resolve(false);
    if(action==="enable"&&this.data.enabled||action!=="enable"&&!this.data.enabled)return Promise.resolve(false);
    const body={action,generation:this.data.generation};this.mutating=true;
    return this.enqueue("PUT",body,action==="disable"?"Saved history disabled and cleared.":action==="clear"?"Saved history cleared.":"Saved history enabled for future browser calls.",
      ()=>true,()=>{this.mutating=false;});
  }
  observe(context,record){
    if(!context||context.epoch!==this.epoch||!this.data?.enabled||this.mutating||context.generation!==this.data.generation)return Promise.resolve(false);
    let id;
    try{id=this.id();}catch(_){return Promise.resolve(false);}
    const body=observationPayload(context,record,id);
    if(!body)return Promise.resolve(false);
    if(this.pending>=8){this.message="Saved history queue is full. A call may not have been saved.";this.emit();return Promise.resolve(false);}
    return this.enqueue("POST",body,"Observation saved.",()=>!this.mutating&&this.data?.enabled&&this.data.generation===context.generation);
  }
}
