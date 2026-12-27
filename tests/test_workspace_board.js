const test=require("node:test");
const assert=require("node:assert/strict");
const {people,parkingView,choices,queueTotals,membershipActions,ForegroundPoll}=require("../backend/static/workspace-board.js");
const wait=()=>new Promise(resolve=>setImmediate(resolve));

test("switchboard filters favorites and consented statuses without inferring availability",()=>{
  const rows=[{number:"101",name:"Zed",presence:"private",favorite:false},{number:"102",name:"Ava",presence:"busy",favorite:true},{number:"103",name:"Ben",presence:"unknown",favorite:false}];
  assert.deepEqual(people(rows).map(r=>r.number),["102","103","101"]);
  assert.deepEqual(people(rows,{presence:"private"}).map(r=>r.number),["101"]);
  assert.deepEqual(people(rows,{query:" 10",favorites:true}).map(r=>r.number),["102"]);
  assert.deepEqual(people(rows,{presence:"idle"}),[]);
});

test("operations reports aggregate only observed queue membership and actions",()=>{
  const row=(queue,name,waiting,longest,idle,paused)=>({queue,name,waiting,longest_wait_seconds:longest,agents:{idle,paused}});
  const wall={status:"ready",queues:[row("201","Support",2,25,3,1),row("202","Sales",1,42,1,2)]};
  assert.deepEqual(queueTotals(wall),{waiting:3,longest:42,idle:4,paused:3});
  assert.deepEqual(queueTotals(wall,"201"),{waiting:2,longest:25,idle:3,paused:1});
  assert.equal(queueTotals(wall,"203"),null);
  assert.equal(queueTotals({...wall,status:"unavailable"}),null);
  const data={wallboard:wall,membership:{status:"ready",agents:[{queue:"203",queue_name:"Help"}]}};
  assert.deepEqual(choices(data),[["201","Support"],["202","Sales"],["203","Help"]]);
  for(const [state,dynamic,actions] of [["logged-in",true,["pause","logout"]],["paused",false,["resume"]],["logged-out",true,["login"]],["unknown",true,[]],["logged-out",false,[]]]){
    const agent={membership:state,dynamic};
    assert.deepEqual(membershipActions(data.membership,agent,true,false),actions);
    assert.deepEqual(membershipActions(data.membership,agent,false,false),[]);
    assert.deepEqual(membershipActions(data.membership,agent,true,true),[]);
    assert.deepEqual(membershipActions({status:"unavailable"},agent,true,false),[]);
  }
});

test("foreground refresh ignores late previous-account work and aborts on stop",async()=>{
  let scope={user:"old"},oldResolve,oldSignal;
  const applied=[],errors=[];
  const p=new ForegroundPoll({active:s=>s===scope,load:(s,signal)=>{
    if(s.user==="old"){oldSignal=signal;return new Promise(resolve=>oldResolve=resolve);}
    return Promise.resolve({user:s.user});
  },value:r=>applied.push(r.user),unavailable:()=>errors.push("unavailable"),reset:()=>{},delay:1000,timeout:50});
  const old=p.start(scope);await wait();
  scope={user:"new"};
  await p.start(scope);assert.equal(oldSignal.aborted,true);
  oldResolve({user:"old"});await old;
  assert.deepEqual(applied,["new"]);assert.deepEqual(errors,[]);
  p.stop();assert.equal(p.timer,null);
});

test("foreground refresh times out, drops stale data, and stops without retrying when hidden",async()=>{
  let visible=true,calls=0,errors=0;
  const p=new ForegroundPoll({active:()=>visible,load:()=>{calls++;return new Promise(()=>{});},
    value:()=>assert.fail("late response"),unavailable:()=>errors++,reset:()=>{},delay:10,timeout:15});
  await p.start({});assert.equal(errors,1);assert.equal(calls,1);
  visible=false;p.stop();await new Promise(r=>setTimeout(r,30));assert.equal(calls,1);
});

test("parking observations are exact assigned-slot and expire to unknown",()=>{
  const slots=["721","722"],report={status:"ready",timestamp:100,age_seconds:3,occupied:["721"]};
  assert.deepEqual(parkingView(report,slots),{known:true,labels:{"721":"occupied","722":"empty"}});
  for(const [data,elapsed] of [[report,12],[{...report,occupied:["701"]},0],[{...report,occupied:["721","721"]},0],[{...report,status:"unavailable"},0],[{...report,age_seconds:-1},0]]){
    assert.deepEqual(parkingView(data,slots,elapsed),{known:false,labels:{"721":"unknown","722":"unknown"}});
  }
});
