'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const {validateOrigin,sameOrigin,allowMediaRequest,allowMediaCheck} = require('./policy.cjs');
const origin = 'https://pbx.example.net:8445';
test('only an HTTPS origin can be selected', () => {
  assert.equal(validateOrigin(origin+'/'),origin);
  assert.equal(validateOrigin('https://192.168.1.202:8445'), 'https://192.168.1.202:8445');
  for(const bad of ['http://pbx.example.net','https://user:pass@pbx.example.net','https://pbx.example.net/path','https://pbx.example.net?','https://pbx.example.net#','file:///tmp/a','https:pbx.example.net','https://pbx.example.net\\foo','https://pbx.example.net/../','https://pbx.example.net/ ']) assert.throws(()=>validateOrigin(bad),bad);
});
test('navigation must stay within the selected HTTPS origin', () => {
  assert.ok(sameOrigin(origin+'/api/me',origin));
  for(const bad of ['http://pbx.example.net:8445','https://pbx.example.net','https://pbx.example.net.evil.net:8445','https://user@pbx.example.net:8445','file:///a','blob:'+origin+'/abc']) assert.equal(sameOrigin(bad,origin),false,bad);
});
test('only main-frame audio media, never video or screen capture, is allowed', () => {
  const d={requestingUrl:origin+'/',isMainFrame:true,mediaTypes:['audio'],mediaType:'audio'};
  assert.ok(allowMediaRequest('media',d,origin));
  assert.ok(allowMediaCheck('media',origin,d,origin));
  for(const override of [{isMainFrame:false},{requestingUrl:'https://other.example'},{mediaTypes:[]},{mediaTypes:['audio','video']}]) assert.equal(allowMediaRequest('media',{...d,...override},origin),false);
  assert.equal(allowMediaCheck('media',origin,{...d,mediaType:'video'},origin),false);
  assert.equal(allowMediaCheck('media','https://other.example',d,origin),false);
  assert.equal(allowMediaRequest('display-capture',d,origin),false);
  assert.equal(allowMediaRequest('notifications',d,origin),false);
});
