// Read-only, per-call WebRTC media observations. No candidate addresses,
// credentials, audio samples, session IDs or raw RTC reports leave the page.
export function summarizeMedia(report, previous, connection, ice) {
  let rx=0,tx=0,dtls=false,path="unknown";
  for(const row of report.values()){
    if(row.type==="transport" && row.dtlsState==="connected"){
      dtls=true;
      const pair=report.get(row.selectedCandidatePairId);
      const local=pair?.state==="succeeded" && report.get(pair.localCandidateId);
      if(local){
        if(local.candidateType==="relay")path="relay";
        else if(["host","srflx"].includes(local.candidateType))path="direct";
        // A peer-reflexive candidate can describe a translated TURN path.
        // Confirm only with explicit browser-reported TURN transport metadata
        // or an exact tuple match to a local relay; missing evidence stays unknown.
        else if(local.candidateType==="prflx" && (
          (typeof local.url==="string" && /^turns?:[^\s]+$/i.test(local.url) &&
            ["udp","tcp","tls"].includes(local.relayProtocol)) ||
          (typeof local.address==="string" && Number.isInteger(local.port) && typeof local.protocol==="string" &&
            [...report.values()].some(c=>c.type==="local-candidate" && c.candidateType==="relay" &&
              c.address===local.address && c.port===local.port && c.protocol===local.protocol))))path="relay";
      }
    }
    if(row.kind!=="audio" && row.mediaType!=="audio")continue;
    if(row.type==="inbound-rtp" && Number.isSafeInteger(row.packetsReceived) && row.packetsReceived>=0)rx+=row.packetsReceived;
    if(row.type==="outbound-rtp" && Number.isSafeInteger(row.packetsSent) && row.packetsSent>=0)tx+=row.packetsSent;
  }
  const flow=previous && rx>=previous.rx && tx>=previous.tx
    ? rx>previous.rx && tx>previous.tx?"both":rx>previous.rx?"receive":tx>previous.tx?"send":"none"
    : "pending";
  const state=connection==="failed"||ice==="failed"?"failed":
    connection==="closed"||ice==="closed"?"closed":
    connection==="disconnected"||ice==="disconnected"?"interrupted":
    dtls?"encrypted":"connecting";
  return {state,path,flow,rx,tx};
}

export function mediaLabel(summary, held=false, relayRequired=false) {
  if(!summary)return "Media: negotiating secure audio…";
  const {state,path,flow}=summary;
  if(state==="failed")return "Media: connection failed — check private network or TURN access";
  if(state==="interrupted")return "Media: connection interrupted — waiting for recovery";
  if(state==="closed")return "Media: connection closed";
  if(state==="unavailable")return "Media: browser statistics unavailable";
  if(state!=="encrypted")return "Media: negotiating secure audio…";
  const route=path==="relay"?"TURN relay":path==="direct"?"direct ICE":"path unconfirmed";
  if(relayRequired && path!=="relay")return "Media: encrypted transport — required relay path not confirmed";
  if(held)return "Media: encrypted · "+route+" · on hold";
  const activity=flow==="both"?"two-way packets observed":flow==="receive"?"receiving packets only":
    flow==="send"?"sending packets only":"waiting for packet activity";
  return "Media: encrypted · "+route+" · "+activity;
}

export class MediaMonitor {
  constructor(update, interval=1000){
    this.update=update;this.interval=interval;this.generation=0;this.latest=null;
  }
  attach(peer){
    this.stop();
    if(!peer || typeof peer.getStats!=="function")return;
    const generation=this.generation;
    let previous=null,busy=false;
    const sample=async()=>{
      if(busy || generation!==this.generation)return;
      busy=true;
      try{
        const report=await peer.getStats();
        if(generation!==this.generation)return;
        const summary=summarizeMedia(report,previous,peer.connectionState,peer.iceConnectionState);
        previous={rx:summary.rx,tx:summary.tx};
        this.latest=summary;
        this.update(summary);
      }catch{
        if(generation===this.generation){
          this.latest={state:"unavailable",path:"unknown",flow:"pending"};
          this.update(this.latest);
        }
      }finally{busy=false;}
    };
    this.peer=peer;this.sample=sample;
    this.timer=setInterval(sample,this.interval);
    this.timer.unref?.();
    void sample();
    // Add listeners without replacing SIP.js-owned event handlers.
    peer.addEventListener?.("connectionstatechange",sample);
    peer.addEventListener?.("iceconnectionstatechange",sample);
  }
  stop(){
    ++this.generation;clearInterval(this.timer);
    this.peer?.removeEventListener?.("connectionstatechange",this.sample);
    this.peer?.removeEventListener?.("iceconnectionstatechange",this.sample);
    this.peer=null;this.sample=null;this.latest=null;this.timer=null;
  }
}
