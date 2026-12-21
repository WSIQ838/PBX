// Session-local microphone preferences. Never upload, cache or persist device IDs.
export class AudioInputs {
  constructor(mediaDevices, update){
    this.mediaDevices=mediaDevices;this.update=update;this.generation=0;
    this.devices=[];this.selected="";this.busy=false;this.status="";
  }
  snapshot(){return {devices:this.devices.slice(),selected:this.selected,busy:this.busy,status:this.status};}
  emit(){this.update(this.snapshot());}
  select(id){
    if(this.busy || (id!==""&&!this.devices.some(d=>d.id===id)))return false;
    this.selected=id;this.emit();return true;
  }
  constraints(){return this.selected?{deviceId:{exact:this.selected}}:true;}
  reset(){
    ++this.generation;this.devices=[];this.selected="";this.busy=false;this.status="";this.emit();
  }
  async discover(){
    if(this.busy)return;
    if(!this.mediaDevices?.getUserMedia||!this.mediaDevices?.enumerateDevices){
      this.status="Microphone selection is not supported in this browser.";this.emit();return;
    }
    const generation=++this.generation;
    this.busy=true;this.status="Waiting for microphone permission…";this.emit();
    let stream;
    try{
      // Explicit user action only. Stop every probe track, including when
      // the user leaves the page while a browser permission dialog is open.
      stream=await this.mediaDevices.getUserMedia({audio:true,video:false});
      if(generation!==this.generation)return;
      const seen=new Set(),inputs=[];
      for(const device of await this.mediaDevices.enumerateDevices()){
        if(device.kind!=="audioinput" || typeof device.deviceId!=="string" ||
           !device.deviceId || ["default","communications"].includes(device.deviceId) ||
           seen.has(device.deviceId))continue;
        seen.add(device.deviceId);
        inputs.push({id:device.deviceId,label:(device.label||"Microphone "+(inputs.length+1)).slice(0,160)});
        if(inputs.length===50)break;
      }
      if(generation!==this.generation)return;
      this.devices=inputs;
      if(!inputs.some(d=>d.id===this.selected))this.selected="";
      this.status=inputs.length?"Select a microphone or keep the system default.":"No named microphone found; system default remains available.";
    }catch{
      if(generation===this.generation){
        this.devices=[];this.selected="";
        this.status="Could not list microphones. Check browser permission and device access.";
      }
    }finally{
      for(const track of stream?.getTracks?.()||[])track.stop();
      if(generation===this.generation){this.busy=false;this.emit();}
    }
  }
}
