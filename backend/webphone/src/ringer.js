// A local foreground notification only. No microphone, media upload or
// service worker; browser autoplay/output policy can still prevent playback.
export class ForegroundRinger {
  constructor(createContext, timers=globalThis){
    this.createContext=createContext;this.timers=timers;
    this.context=null;this.timer=null;this.nodes=new Set();this.ringing=false;
  }
  arm(){
    try{
      if(!this.context)this.context=this.createContext();
      const context=this.context;
      if(!context)return;
      // Connect is an explicit user gesture. Never block SIP registration
      // on a browser's audio autoplay policy.
      Promise.resolve(context.resume()).then(()=>{
        if(this.context===context&&this.ringing)this.start();
      }).catch(()=>{});
    }catch{}
  }
  setRinging(active){
    this.ringing=!!active;
    if(this.ringing)this.start();
    else this.stop();
  }
  start(){
    if(this.timer!==null||this.context?.state!=="running")return;
    this.beep();
    this.timer=this.timers.setInterval(()=>this.beep(),2400);
  }
  beep(){
    const ctx=this.context;
    if(!this.ringing||ctx?.state!=="running")return;
    let oscillator,gain,node;
    try{
      oscillator=ctx.createOscillator();
      gain=ctx.createGain();
      oscillator.type="sine";oscillator.frequency.value=440;
      gain.gain.value=.035;
      oscillator.connect(gain);gain.connect(ctx.destination);
      node={oscillator,gain};
      this.nodes.add(node);
      oscillator.onended=()=>this.dispose(node);
      oscillator.start();oscillator.stop(ctx.currentTime+.45);
    }catch{
      if(node)this.dispose(node);
      else try{oscillator?.disconnect();gain?.disconnect();}catch{}
    }
  }
  dispose(node){
    if(!this.nodes.delete(node))return;
    try{node.oscillator.disconnect();node.gain.disconnect();}catch{}
  }
  stop(){
    if(this.timer!==null)this.timers.clearInterval(this.timer);
    this.timer=null;
    for(const node of this.nodes){
      // Disconnect immediately even if an implementation rejects stop twice.
      this.dispose(node);
      try{node.oscillator.stop();}catch{}
    }
  }
  close(){
    this.setRinging(false);
    const ctx=this.context;this.context=null;
    if(ctx)try{Promise.resolve(ctx.close()).catch(()=>{});}catch{}
  }
}
