"use strict";
// Encode only bounded 8 kHz mono samples from the browser's resampled audio.
function encodeGreetingWav(samples) {
  if (samples.length < 1 || samples.length > 480000) throw Error("Recording must be 1–480000 samples.");
  const data = new ArrayBuffer(44 + 2 * samples.length), view = new DataView(data);
  const chars = (pos, s) => { for (let i=0;i<s.length;i++) view.setUint8(pos+i,s.charCodeAt(i)); };
  chars(0,"RIFF");view.setUint32(4,data.byteLength-8,true);chars(8,"WAVE");chars(12,"fmt ");
  view.setUint32(16,16,true);view.setUint16(20,1,true);view.setUint16(22,1,true);
  view.setUint32(24,8000,true);view.setUint32(28,16000,true);view.setUint16(32,2,true);view.setUint16(34,16,true);
  chars(36,"data");view.setUint32(40,samples.length*2,true);
  for(let i=0;i<samples.length;i++){
    const sample=Number.isFinite(samples[i])?Math.max(-1,Math.min(1,samples[i])):0;
    view.setInt16(44+i*2,Math.round(sample*(sample<0?32768:32767)),true);
  }
  return data;
}
async function recordingToGreetingWav(blob) {
  const context=new AudioContext();
  try {
    const decoded=await context.decodeAudioData(await blob.arrayBuffer());
    const frames=Math.min(480000,Math.floor(decoded.duration*8000));
    if(frames<1)throw Error("No audio captured.");
    const offline=new OfflineAudioContext(1,frames,8000), source=offline.createBufferSource();
    source.buffer=decoded;source.connect(offline.destination);source.start();
    const rendered=await offline.startRendering();
    return new Blob([encodeGreetingWav(rendered.getChannelData(0))],{type:"audio/wav"});
  } finally { await context.close(); }
}
if(typeof module!=="undefined")module.exports={encodeGreetingWav};
