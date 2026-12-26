/* Foreground-only read models. Neither polling nor preparation executes a
   PBX operation; the existing server and phone controllers authorize writes. */
(function(root){
  "use strict";
  const PRESENCE=["idle","busy","unavailable","unknown","private"];
  function people(rows,{query="",presence="",favorites=false}={}){
    const q=query.trim().toLocaleLowerCase();
    return rows.filter(row=>(!favorites||row.favorite)&&(!presence||(PRESENCE.includes(row.presence)?row.presence:"unknown")===presence)&&
      (!q||(row.name+" "+row.number).toLocaleLowerCase().includes(q)))
      .sort((a,b)=>Number(b.favorite)-Number(a.favorite)||a.name.localeCompare(b.name)||a.number.localeCompare(b.number));
  }
  function parkingView(report,slots,elapsed=0){
    const unknown={known:false,labels:Object.fromEntries(slots.map(n=>[n,"unknown"]))};
    if(report?.status!=="ready"||!Number.isFinite(report.age_seconds)||report.age_seconds<0||
       !Number.isFinite(elapsed)||elapsed<0||report.age_seconds+elapsed>=15||
       !Number.isSafeInteger(report.timestamp)||!Array.isArray(report.occupied)||
       new Set(report.occupied).size!==report.occupied.length||report.occupied.some(n=>!slots.includes(n)))return unknown;
    return {known:true,labels:Object.fromEntries(slots.map(n=>[n,report.occupied.includes(n)?"occupied":"empty"]))};
  }
  function choices(snapshot){
    const queues=new Map();
    for(const q of snapshot.wallboard.queues)queues.set(q.queue,q.name);
    for(const a of snapshot.membership.agents)if(!queues.has(a.queue))queues.set(a.queue,a.queue_name);
    return [...queues.entries()].sort((a,b)=>a[0].localeCompare(b[0]));
  }
  function queueTotals(report,queue=""){
    const rows=report.queues.filter(q=>!queue||q.queue===queue);
    if(report.status!=="ready"||!rows.length)return null;
    return {waiting:rows.reduce((n,q)=>n+q.waiting,0),longest:Math.max(...rows.map(q=>q.longest_wait_seconds)),
      idle:rows.reduce((n,q)=>n+q.agents.idle,0),paused:rows.reduce((n,q)=>n+q.agents.paused,0)};
  }
  function membershipActions(report,agent,canControl,busy){
    if(report.status!=="ready"||!canControl||busy)return [];
    if(agent.membership==="logged-in"||agent.membership==="paused")return [
      agent.membership==="paused"?"resume":"pause",...(agent.dynamic?["logout"]:[])];
    return agent.dynamic&&agent.membership==="logged-out"?["login"]:[];
  }
  class ForegroundPoll {
    constructor({active,load,value,unavailable,reset,delay=8000,timeout=4500}){
      Object.assign(this,{active,load,value,unavailable,reset,delay,timeout});
      this.epoch=0;this.timer=null;this.controller=null;this.scope=null;
    }
    stop(){
      ++this.epoch;clearTimeout(this.timer);this.timer=null;
      this.controller?.abort();this.controller=null;this.scope=null;this.reset();
    }
    start(scope){
      this.stop();
      if(!this.active(scope))return Promise.resolve();
      this.scope=scope;
      return this.tick(this.epoch,scope);
    }
    current(epoch,scope){return epoch===this.epoch&&scope===this.scope&&this.active(scope);}
    async tick(epoch,scope){
      if(!this.current(epoch,scope)||this.controller)return;
      const controller=new AbortController();this.controller=controller;
      let timeout;
      try{
        const result=await Promise.race([
          Promise.resolve().then(()=>{if(!this.current(epoch,scope))throw Error("Scope changed");return this.load(scope,controller.signal);}),
          new Promise((_,reject)=>{timeout=setTimeout(()=>{controller.abort();reject(Error("Refresh timed out"));},this.timeout);})
        ]);
        if(this.current(epoch,scope)&&!controller.signal.aborted)this.value(result,scope);
      }catch(_){if(this.current(epoch,scope))this.unavailable();}
      finally{
        clearTimeout(timeout);if(this.controller===controller)this.controller=null;
        if(this.current(epoch,scope))this.timer=setTimeout(()=>void this.tick(epoch,scope),this.delay);
      }
    }
  }
  const api={people,parkingView,choices,queueTotals,membershipActions,ForegroundPoll};
  if(typeof module==="object"&&module.exports)module.exports=api;
  else root.PBXBoards=api;
})(typeof window==="undefined"?null:window);
