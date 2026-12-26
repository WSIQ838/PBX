import test from "node:test";
import assert from "node:assert/strict";
import {editDialNumber, dialTarget} from "../src/phone-core.js";

test("dialpad prepares bounded digits and never broadens allowed call targets",()=>{
  assert.equal(editDialNumber("10","2"),"102");
  assert.equal(editDialNumber("*4","3"),"*43");
  assert.equal(editDialNumber("102","backspace"),"10");
  assert.equal(editDialNumber("102","clear"),"");
  assert.equal(editDialNumber("123456789012","3"),"123456789012");
  assert.equal(editDialNumber("10","sip:102@host"),"10");
  assert.equal(editDialNumber("10a","2"),"10a");
  assert.throws(()=>dialTarget(editDialNumber("91","1"),"pbx.invalid"));
  assert.throws(()=>dialTarget(editDialNumber("202555010","1"),"pbx.invalid"));
  assert.equal(dialTarget(editDialNumber("10","2"),"pbx.invalid"),"sip:102@pbx.invalid");
});
