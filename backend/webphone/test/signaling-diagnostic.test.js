import test from "node:test";
import assert from "node:assert/strict";
import { Grammar } from "sip.js/lib/grammar/grammar.js";
import {signalingDiagnostic} from "../src/signaling-diagnostic.js";

test("SIP diagnostics expose only fixed problem categories, not private signaling text",()=>{
  assert.equal(signalingDiagnostic("warn","sip.Parser","bad header: Authorization private secret"),"parse-rejected");
  assert.equal(signalingDiagnostic("error","sip.Parser","error parsing header 'From'"),"parse-header-from");
  assert.equal(signalingDiagnostic("warn","sip.Parser",'error parsing first line of SIP message: "private URI"'),"parse-start-line");
  assert.equal(signalingDiagnostic("error","sip.Parser","error parsing header 'Authorization'"),"parse-rejected");
  assert.equal(signalingDiagnostic("warn","sip.UserAgent","Failed to parse incoming message. Dropping."),"parse-rejected");
  assert.equal(signalingDiagnostic("warn","sip.user-agent-core","Request-URI does not point to us."),"uri-mismatch");
  assert.equal(signalingDiagnostic("warn","sip.UserAgent","Received OPTIONS request while stopped. Dropping."),"agent-stopped");
  assert.equal(signalingDiagnostic("warn","sip.UserAgent","Request missing mandatory header field. Dropping."),"missing-header");
  assert.equal(signalingDiagnostic("error","sip.Transport","wss://private.example with secret"),"transport-error");
  assert.equal(signalingDiagnostic("log","sip.Transport","raw SIP"),"");
  assert.equal(signalingDiagnostic("warn","sip.Other","Authorization private"),"");
});

test("SIP.js accepts explicit advertised/private hostname rather than digit-leading Docker ID in From",()=>{
  // Synthetic examples reproduce a grammar incompatibility without emitting
  // any real contact, packet or address. Parser API is used only by this test.
  assert.equal(Grammar.parse("<sip:asterisk@123abc456def>;tag=test","From"),-1);
  for(const host of ["asterisk","pbx.example.test","10.77.88.1"])
    assert.notEqual(Grammar.parse("<sip:asterisk@"+host+">;tag=test","From"),-1);
});
