import test from "node:test";
import assert from "node:assert/strict";
import {environment} from "./fake-browser.js";
import {SCHOOL} from "../rules.js";

test("抢场优先次序、一次成功停止且保存原绝对截止时间",async()=>{
  const e=environment();await e.controller.start("rush",e.rush);const deadline=e.controller.task.config.deadline;
  await e.until(()=>!e.controller.task.active);assert.equal(e.submits,1);assert.equal(e.controller.task.status,"success");assert.equal(e.controller.task.config.deadline,deadline);
  assert.equal(e.controller.task.attempt.slot.court,"场地4");assert.equal(e.controller.task.attempt.slot.hour,"21:00");
});
test("重复频繁请求每次完整等待一秒，ready 事件不能缩短冷却",async()=>{
  const e=environment();e.frequent=2;await e.controller.start("rush",e.rush);
  await e.until(()=>e.controller.task.phase==="recover");const due=e.controller.task.nextAt;
  await e.controller.ready({tab:{id:Object.values(e.controller.task.tabs)[0]},frameId:0});
  assert.ok([...e.timers.values()].some(x=>x.delay===1000));
  const before=e.trace.filter(x=>x.action==="reload").length;e.setTime(due-1);await e.controller.pump();assert.equal(e.trace.filter(x=>x.action==="reload").length,before);
  await e.until(()=>e.submits===1);
  const detected=e.trace.filter(x=>x.action==="dates").slice(0,2),reloads=e.trace.filter(x=>x.action==="reload");
  for(const request of detected) assert.ok(reloads.find(x=>x.at>request.at).at-request.at>=1000);
});
test("冷却期间手动停止，不再刷新或下单",async()=>{
  const e=environment();e.frequent=2;await e.controller.start("rush",e.rush);await e.until(()=>e.controller.task.phase==="recover");
  const count=e.trace.length;await e.controller.stop();e.setTime(e.now()+10000);await e.controller.pump();assert.equal(e.trace.length,count);assert.equal(e.submits,0);
});
test("休眠恢复已过截止时间，不补抢、不刷新",async()=>{
  const e=environment();await e.controller.start("rush",e.rush);const initial=e.trace.length;e.setTime(e.controller.task.config.deadline+1000);await e.controller.pump();
  assert.equal(e.trace.length,initial);assert.equal(e.controller.task.status,"expired");assert.equal(e.submits,0);
});
test("抢场明确失败时严格按时段和场地优先级尝试",async()=>{
  const e=environment();e.outcome="failure";
  const config={...e.rush,venue:"huxiaoming",scope:"indoor",court:6,times:["19:00-20:00","20:00-21:00","21:00-22:00","18:00-19:00"]};
  await e.controller.start("rush",config);await e.until(()=>!e.controller.task.active);
  const selections=e.trace.filter(x=>x.action==="select").map(x=>`${x.slot.hour}|${x.slot.court}`);
  assert.deepEqual(selections,["19:00|场地6","19:00|场地7","20:00|场地6","20:00|场地7","21:00|场地6","21:00|场地7","18:00|场地6","18:00|场地7"]);
  assert.equal(e.submits,8);assert.equal(e.controller.task.status,"failed");
});
test("人工验证未完成且超过截止时间时停止抢场",async()=>{
  const e=environment();await e.controller.start("rush",e.rush);await e.until(()=>e.submits===1);
  e.controller.task.status="manual";e.setTime(e.controller.task.config.deadline+1000);await e.controller.pump();
  assert.equal(e.controller.task.active,false);assert.equal(e.controller.task.status,"unknown");assert.equal(e.submits,1);
});
test("订单提交后的结果页不会被纠正回场馆或再次提交",async()=>{
  const e=environment();await e.controller.start("rush",e.rush);await e.until(()=>e.submits===1);
  const t=e.controller.task,id=t.tabs[e.rush.venue],url=SCHOOL+"/pc/#/orderDetails/1";e.tabs.get(id).url=url;
  await e.until(()=>!t.active);assert.equal(t.status,"success");assert.equal(e.tabs.get(id).url,url);assert.equal(e.submits,1);
});
