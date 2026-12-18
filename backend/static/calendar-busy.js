"use strict";
// The external calendar snapshot is processed locally, never uploaded.
(function(root){
  function timestamp(value){
    if(!/^20\d{6}T\d{6}Z$/.test(value))throw Error("Use UTC calendar timestamps (YYYYMMDDTHHMMSSZ).");
    const y=Number(value.slice(0,4)),m=Number(value.slice(4,6)),d=Number(value.slice(6,8)),
      h=Number(value.slice(9,11)),min=Number(value.slice(11,13)),s=Number(value.slice(13,15));
    const time=Date.UTC(y,m-1,d,h,min,s),roundtrip=new Date(time);
    if(roundtrip.getUTCFullYear()!==y||roundtrip.getUTCMonth()!==m-1||roundtrip.getUTCDate()!==d||
      roundtrip.getUTCHours()!==h||roundtrip.getUTCMinutes()!==min||roundtrip.getUTCSeconds()!==s)
      throw Error("Invalid calendar timestamp.");
    return time/1000;
  }
  function duration(value){
    // Positive RFC 5545 exact durations, not calendar-relative months/years.
    const match=/^P(?:(\d{1,3})W|(?:(\d{1,3})D)?(?:T(?:(\d{1,3})H)?(?:(\d{1,3})M)?(?:(\d{1,3})S)?)?)$/.exec(value);
    if(!match||value.endsWith("T")||!match.slice(1).some(x=>x!==undefined))throw Error("Invalid busy-period duration.");
    return Number(match[1]||0)*604800+Number(match[2]||0)*86400+Number(match[3]||0)*3600+
      Number(match[4]||0)*60+Number(match[5]||0);
  }
  function parse(text){
    if(typeof text!=="string"||new TextEncoder().encode(text).length>65536||/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/.test(text))
      throw Error("Choose a valid UTF-8 free/busy file up to 64 KiB.");
    const normalized=text.replace(/^\uFEFF/,"").replace(/\r\n/g,"\n");
    if(normalized.includes("\r"))throw Error("Invalid calendar line ending.");
    const lines=[];
    for(const part of normalized.split("\n")){
      if(/^[ \t]/.test(part)){
        if(!lines.length||!lines[lines.length-1])throw Error("Invalid folded calendar line.");
        lines[lines.length-1]+=part.slice(1);
      }else lines.push(part);
      if(lines[lines.length-1].length>16384||lines.length>2000)throw Error("Calendar line or count limit exceeded.");
    }
    while(lines.length&&lines[lines.length-1]==="")lines.pop();
    if(lines.shift()?.toUpperCase()!=="BEGIN:VCALENDAR"||lines.pop()?.toUpperCase()!=="END:VCALENDAR")
      throw Error("Expected one VCALENDAR free/busy snapshot.");
    let inBusy=false,finished=false,version=false,total=0;
    const periods=[];
    for(const line of lines){
      const colon=line.indexOf(":");if(colon<1)throw Error("Invalid calendar property.");
      const property=line.slice(0,colon).toUpperCase(),value=line.slice(colon+1);
      const name=property.split(";")[0];
      if(property==="BEGIN"&&value.toUpperCase()==="VFREEBUSY"&&!inBusy&&!finished){inBusy=true;continue;}
      if(property==="END"&&value.toUpperCase()==="VFREEBUSY"&&inBusy){inBusy=false;finished=true;continue;}
      if(name==="BEGIN"||name==="END")throw Error("Import a VFREEBUSY snapshot, not event calendars or recurring meetings.");
      if(!inBusy){
        if(property==="VERSION"&&value==="2.0"&&!version){version=true;continue;}
        if(!["PRODID","CALSCALE","METHOD"].includes(name))throw Error("Unsupported calendar envelope property.");
        continue;
      }
      if(name!=="FREEBUSY"){
        // Ignore bounded metadata and never retain names, addresses, UIDs or URLs.
        if(!["UID","DTSTAMP","DTSTART","DTEND","ORGANIZER","ATTENDEE","CONTACT","COMMENT","URL","REQUEST-STATUS"].includes(name))
          throw Error("Unsupported free/busy property.");
        continue;
      }
      const match=/^FREEBUSY(?:;FBTYPE=(BUSY|BUSY-UNAVAILABLE|BUSY-TENTATIVE|FREE))?$/.exec(property);
      if(!match)throw Error("Unsupported free/busy type or parameter.");
      const type=match[1]||"BUSY";
      for(const valuePeriod of value.split(",")){
        if(++total>500)throw Error("At most 500 free/busy periods are accepted.");
        const pair=valuePeriod.split("/");
        if(pair.length!==2)throw Error("Invalid free/busy period.");
        const start=timestamp(pair[0]),end=pair[1].startsWith("P")?start+duration(pair[1]):timestamp(pair[1]);
        if(end<=start||end-start>31*86400)throw Error("Each free/busy period must be positive and at most 31 days.");
        if(type!=="FREE")periods.push({start,end,tentative:type==="BUSY-TENTATIVE"});
      }
    }
    if(inBusy||!finished||!version||!total)throw Error("Expected a VFREEBUSY snapshot with at least one period.");
    return {total,periods};
  }
  function compare(bookings,parsed){
    if(!Array.isArray(bookings)||bookings.length>1200)throw Error("Refresh your PBX bookings.");
    return bookings.flatMap(row=>{
      if(!Number.isInteger(row.start)||!Number.isInteger(row.end)||row.end<=row.start)throw Error("Invalid PBX booking.");
      const conflicts=parsed.periods.filter(p=>p.start<row.end&&row.start<p.end);
      if(!conflicts.length)return [];
      return [{number:row.number,name:row.name,start:row.start,end:row.end,
        busy:conflicts.filter(p=>!p.tentative).length,tentative:conflicts.filter(p=>p.tentative).length}];
    });
  }
  const api={parse,compare};
  if(typeof module!=="undefined"&&module.exports)module.exports=api;
  else root.PBXCalendarBusy=api;
})(typeof window!=="undefined"?window:globalThis);
