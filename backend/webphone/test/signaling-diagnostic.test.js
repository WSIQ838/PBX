import test from "node:test";
import assert from "node:assert/strict";
import {signalingDiagnostic} from "../src/signaling-diagnostic.js";

test("SIP diagnostics expose only fixed problem categories, not private signaling text",()=>{
  assert.equal(signalingDiagnostic("warn","sip.Parser","bad header: Authorization private secret"),"parse-rejected");
  assert.equal(signalingDiagnostic("warn","sip.UserAgent","Failed to parse incoming message. Dropping."),"parse-rejected");
  assert.equal(signalingDiagnostic("warn","sip.user-agent-core","Request-URI does not point to us."),"uri-mismatch");
  assert.equal(signalingDiagnostic("warn","sip.UserAgent","Received OPTIONS request while stopped. Dropping."),"agent-stopped");
  assert.equal(signalingDiagnostic("warn","sip.UserAgent","Request missing mandatory header field. Dropping."),"missing-header");
  assert.equal(signalingDiagnostic("error","sip.Transport","wss://private.example with secret"),"transport-error");
  assert.equal(signalingDiagnostic("log","sip.Transport","raw SIP"),"");
  assert.equal(signalingDiagnostic("warn","sip.Other","Authorization private"),"");
});
