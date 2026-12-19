// Read exact fixture-only coturn egress counters from iptables-save -c.
// Do not scrape the human-oriented table, which varies by backend and locale.
export function relayMediaPacketCount(snapshot){
  if(typeof snapshot!=="string" || snapshot.length>2_000_000)throw Error("Invalid firewall counter snapshot");
  const targets=new Set(["10.77.88.1/32","172.29.88.10/32"]);
  let count=0;
  for(const line of snapshot.split(/\r?\n/)){
    const m=line.match(/^\[(\d+):\d+\]\s+-A\s+PBX_CI_TURN\s+(.+)$/);
    if(!m)continue;
    const tokens=m[2].split(/\s+/);
    const value=key=>{const i=tokens.indexOf(key);return i<0?undefined:tokens[i+1];};
    if(value("-j")!=="ACCEPT" || !["udp","17"].includes(value("-p")))continue;
    const destination=value("-d");
    if(!targets.delete(destination) || value("--dport")!=="10000:10200")throw Error("Unexpected or duplicate relay media counter rule");
    // The DNAT-specific rule must also restrict the original published peer.
    if(destination==="172.29.88.10/32" &&
       (!["10.77.88.1","10.77.88.1/32"].includes(value("--ctorigdst")) || value("--ctorigdstport")!=="10000:10200"))
      throw Error("Relay DNAT counter is not scoped to the published peer");
    const packets=Number(m[1]);
    if(!Number.isSafeInteger(packets)||packets<0||!Number.isSafeInteger(count+packets))
      throw Error("Invalid relay packet count");
    count+=packets;
  }
  if(targets.size!==0)throw Error("Missing expected relay media egress counter rule");
  return count;
}
