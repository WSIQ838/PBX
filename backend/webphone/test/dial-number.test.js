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


test("external dialing requires an exact safe approved number and never broadens default transfer dialing",()=>{
  const approved=["2025550102","12025550102","+12025550102","+442079460001","911","sip:101@evil.test"];
  for(const number of approved.slice(0,4)){
    assert.equal(dialTarget(number,"pbx.invalid",approved),"sip:"+number+"@pbx.invalid");
    assert.throws(()=>dialTarget(number,"pbx.invalid"));
  }
  for(const number of ["911","933","112","999","988","2025550103","sip:101@evil.test","2025550102;transport=tcp","2025550102@evil.test"]){
    assert.throws(()=>dialTarget(number,"pbx.invalid",approved));
  }
  assert.equal(editDialNumber("","+ ",true),"");
  assert.equal(editDialNumber("","+",true),"+");
  assert.equal(editDialNumber("+12345678901234","5",true),"+123456789012345");
  assert.equal(editDialNumber("+123456789012345","6",true),"+123456789012345");
});
