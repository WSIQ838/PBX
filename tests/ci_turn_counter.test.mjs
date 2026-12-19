import {test} from "node:test";
import assert from "node:assert/strict";
import {relayMediaPacketCount} from "./ci_turn_counter.mjs";
const rules=[
  "[10:1000] -A PBX_CI_TURN -s 127.0.0.1/32 -o lo -p tcp -m tcp --sport 5349 -m conntrack --ctstate ESTABLISHED -j ACCEPT",
  "[100:10000] -A PBX_CI_TURN -d 10.77.88.1/32 -p udp -m udp --dport 10000:10200 -j ACCEPT",
  "[23:2300] -A PBX_CI_TURN -d 172.29.88.10/32 -p udp -m udp --dport 10000:10200 -m conntrack --ctorigdst 10.77.88.1 --ctorigdstport 10000:10200 -j ACCEPT",
  "[100000:8000000] -A PBX_CI_TURN -j REJECT --reject-with icmp-port-unreachable",
  "[999:9999] -A OUTPUT -d 10.77.88.1/32 -p udp -m udp --dport 10000:10200 -j ACCEPT"
];
test("counts only exact relay UDP rules from machine-readable save output",()=>{
  assert.equal(relayMediaPacketCount(rules.join("\n")),123);
  assert.equal(relayMediaPacketCount(rules.join("\r\n").replace("-p udp","-p 17").replace("--ctorigdst 10.77.88.1 ","--ctorigdst 10.77.88.1/32 ")),123);
});
test("rejects missing, duplicate, foreign, wrong-port or unscoped rules",()=>{
  for(const snapshot of [
    rules.filter((_,i)=>i!==1).join("\n"),
    [...rules,rules[1]].join("\n"),
    rules.join("\n").replace("-d 172.29.88.10/32","-d 172.29.88.11/32"),
    rules.join("\n").replace("--dport 10000:10200","--dport 10000:10201"),
    rules.join("\n").replace("--ctorigdst 10.77.88.1","--ctorigdst 10.77.88.2"),
    rules.join("\n").replace("[100:10000]","[9007199254740992:10000]")
  ])assert.throws(()=>relayMediaPacketCount(snapshot));
});
