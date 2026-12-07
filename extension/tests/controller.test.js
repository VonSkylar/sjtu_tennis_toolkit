import test from "node:test";
import assert from "node:assert/strict";
import {environment} from "./fake-browser.js";
import {VENUES,SCHOOL,RUSH_DEFAULTS,API_CONFIG} from "../rules.js";
import {ALARM_AUTO_STOP_MS} from "../controller.js";
test("监控恰好一个候选自动提交一次，成功后继续监控但不再提交",async()=>{
  const e=environment();await e.controller.start("monitor",e.monitor);await e.until(()=>e.controller.task.autoHalted);
  assert.equal(e.submits,1);assert.equal(e.controller.task.active,true);
  for(let n=0;n<15;n++) await e.step();assert.equal(e.submits,1);
});
test("多个候选只报警，不提交；停止报警不停止任务",async()=>{
  const e=environment();e.slots.push({court:"场地7",hour:"19:00"});await e.controller.start("monitor",e.monitor);
  await e.until(()=>e.controller.task.alarming);assert.equal(e.submits,0);
  await e.controller.stopAlarm();assert.equal(e.controller.task.alarming,false);assert.equal(e.controller.task.active,true);
});
test("明确失败的同一场次至少冷却六十秒",async()=>{
  const e=environment();e.outcome="failure";await e.controller.start("monitor",e.monitor);await e.until(()=>e.submits===2);
  const times=e.trace.filter(x=>x.action==="submit").map(x=>x.at);assert.ok(times[1]-times[0]>=60000);
});
test("提交后后台重建只查询结果，不重新提交",async()=>{
  const e=environment();e.outcome="unknown";await e.controller.start("monitor",e.monitor);await e.until(()=>e.submits===1);
  assert.equal(e.session.task.attempt.stage,"result");e.newController();await e.controller.init();await e.until(()=>e.controller.task.autoHalted);
  assert.equal(e.submits,1);assert.equal(e.controller.task.phase,"monitor");
  for(let n=0;n<10;n++) await e.step();assert.equal(e.submits,1);
});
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
test("每日额度耗尽跨后台重建仍阻止启动",async()=>{
  const e=environment();e.daily=true;await e.controller.start("monitor",e.monitor);await e.until(()=>!e.controller.task.active);
  assert.equal(e.controller.task.status,"limited");assert.equal(e.local.cooldown,Date.parse("2026-11-01T00:10:00+08:00"));
  e.newController();await assert.rejects(()=>e.controller.start("monitor",e.monitor),/额度/);
});
test("休眠恢复已过截止时间，不补抢、不刷新",async()=>{
  const e=environment();await e.controller.start("rush",e.rush);const initial=e.trace.length;e.setTime(e.controller.task.config.deadline+1000);await e.controller.pump();
  assert.equal(e.trace.length,initial);assert.equal(e.controller.task.status,"expired");assert.equal(e.submits,0);
});
test("只允许一个模式，关闭管理标签页停止任务",async()=>{
  const e=environment();await e.controller.start("monitor",e.monitor);await assert.rejects(()=>e.controller.start("rush",e.rush),/已有任务/);await e.step();
  await e.controller.removed(Object.values(e.controller.task.tabs)[0]);assert.equal(e.controller.task.active,false);
});
test("学校页面不能发起控制命令，过期提交授权被拒绝",async()=>{
  const e=environment();await assert.rejects(()=>e.controller.handle({type:"START",mode:"monitor",config:e.monitor},{tab:{id:3},url:"https://sports.sjtu.edu.cn/"}),/来源/);
  await e.controller.start("rush",e.rush);assert.deepEqual(await e.controller.authorize({runId:"old",commandId:"old",documentId:"old"},{tab:{id:9},frameId:0}),{ok:false});
});
test("人工验证暂停，手动继续之前不操作页面",async()=>{
  const e=environment();e.manual=true;await e.controller.start("monitor",e.monitor);await e.until(()=>e.controller.task.status==="manual");
  const count=e.trace.length;await e.step();assert.equal(e.trace.length,count);e.manual=false;await e.controller.resume();await e.until(()=>e.submits===1);
});
test("短间隔有计时器，后台被回收后由 alarm 恢复检查",async()=>{
  const e=environment();e.slots=[];e.monitor.interval=10;await e.controller.start("monitor",e.monitor);await e.until(()=>Boolean(e.controller.task.lastCheck));
  assert.ok([...e.timers.values()].some(x=>x.delay===10000));const saved=e.session.task.nextAt;
  e.newController();await e.controller.init();assert.equal(e.controller.task.nextAt,saved);e.setTime(saved+30000);await e.controller.onAlarm("sjtu-watchdog");
  assert.equal(e.controller.task.active,true);assert.ok(e.trace.filter(x=>x.action==="scan").length>=2);
});
test("并发开始请求只有一个可以创建任务",async()=>{
  const e=environment();const results=await Promise.allSettled([e.controller.start("monitor",e.monitor),e.controller.start("rush",e.rush)]);
  assert.equal(results.filter(x=>x.status==="fulfilled").length,1);assert.equal(results.filter(x=>x.status==="rejected").length,1);
});
test("抢场明确失败时严格按时段和场地优先级尝试",async()=>{
  const e=environment();e.outcome="failure";
  const config={...e.rush,venue:"huxiaoming",scope:"indoor",court:6,times:["19:00-20:00","20:00-21:00","21:00-22:00","18:00-19:00"]};
  await e.controller.start("rush",config);await e.until(()=>!e.controller.task.active);
  const selections=e.trace.filter(x=>x.action==="select").map(x=>`${x.slot.hour}|${x.slot.court}`);
  assert.deepEqual(selections,["19:00|场地6","19:00|场地7","20:00|场地6","20:00|场地7","21:00|场地6","21:00|场地7","18:00|场地6","18:00|场地7"]);
  assert.equal(e.submits,8);assert.equal(e.controller.task.status,"failed");
});
test("提交前遇到每日限额仍记录冷却，不当作普通场地失败",async()=>{
  const e=environment();await e.controller.start("monitor",e.monitor);await e.until(()=>e.controller.task.attempt?.stage==="submit");
  const original=e.api.tabs.sendMessage;e.api.tabs.sendMessage=async(id,m)=>m.type==="AGENT_COMMAND"&&m.action==="submit"?{ok:true,documentId:"doc"+id,kind:"daily_limit",clicked:false}:original(id,m);
  await e.step();assert.equal(e.controller.task.active,false);assert.equal(e.controller.task.status,"limited");assert.ok(e.local.cooldown>e.now());assert.equal(e.submits,0);
});
test("人工验证未完成且超过截止时间时停止抢场",async()=>{
  const e=environment();await e.controller.start("rush",e.rush);await e.until(()=>e.submits===1);
  e.controller.task.status="manual";e.setTime(e.controller.task.config.deadline+1000);await e.controller.pump();
  assert.equal(e.controller.task.active,false);assert.equal(e.controller.task.status,"unknown");assert.equal(e.submits,1);
});
test("提交授权绑定当前页面和命令且只能使用一次",async()=>{
  const e=environment();await e.controller.start("rush",e.rush);await e.until(()=>e.controller.task.attempt?.stage==="submit");
  const t=e.controller.task,tabId=t.tabs[e.rush.venue];t.attempt.stage="result";t.pending={action:"submit",tabId,commandId:"submit1",documentId:"page1",authorized:false};
  const sender={tab:{id:tabId},frameId:0},message={runId:t.id,commandId:"submit1",documentId:"page1"};
  assert.deepEqual(await e.controller.authorize({...message,documentId:"old"},sender),{ok:false});
  assert.deepEqual(await e.controller.authorize(message,sender),{ok:true});assert.deepEqual(await e.controller.authorize(message,sender),{ok:false});
});
test("损坏的配置回退默认值，不阻止插件启动",async()=>{
  const e=environment();e.local.settings={monitor:{interval:"bad"},rush:{times:null}};await e.controller.init();
  assert.equal(e.controller.settings.monitor.interval,20);assert.deepEqual(e.controller.settings.rush,RUSH_DEFAULTS);
});
test("旧版过期默认范围自动迁移，开始时计算日期并固定本次任务范围",async()=>{
  const e=environment();
  e.local.settings={monitor:{...e.monitor,dateText:"2026-10-31~2026-11-07",interval:25,autoOrder:false}};
  e.setTime(Date.parse("2026-11-08T20:36:38+08:00"));
  const {monitor}= (await e.controller.snapshot()).settings;
  assert.equal(monitor.dateText,"2026-11-08~2026-11-15");
  assert.equal(monitor.useDefaultDates,true);
  assert.equal(monitor.interval,25);
  assert.equal(monitor.autoOrder,false);
  await e.controller.save("monitor",{...monitor,interval:30});
  e.setTime(Date.parse("2026-11-08T21:00:00+08:00"));
  assert.equal((await e.controller.snapshot()).settings.monitor.dateText,"2026-11-09~2026-11-15");
  const {task}=await e.controller.start("monitor",{...monitor,interval:30});
  assert.equal(task.config.dates[0],"2026-11-09");
  assert.equal(task.config.interval,30);
  e.setTime(Date.parse("2026-11-09T12:00:00+08:00"));
  e.newController();
  assert.equal((await e.controller.snapshot()).settings.monitor.dateText,"2026-11-09~2026-11-15");
  assert.equal((await e.controller.stop()).settings.monitor.dateText,"2026-11-09~2026-11-16");
});
test("手填日期和仍有效的旧范围保持固定，恢复默认后重新滚动",async()=>{
  const e=environment();
  e.setTime(Date.parse("2026-11-08T10:00:00+08:00"));
  e.local.settings={monitor:{...e.monitor,dateText:"2026-11-08~2026-11-14"}};
  assert.equal((await e.controller.snapshot()).settings.monitor.useDefaultDates,false);
  e.setTime(Date.parse("2026-11-15T10:00:00+08:00"));
  e.newController();
  assert.equal((await e.controller.snapshot()).settings.monitor.dateText,"2026-11-08~2026-11-14");
  await e.controller.save("monitor",{...e.monitor,dateText:"2026-11-01,2026-11-03",useDefaultDates:false});
  e.newController();
  assert.equal((await e.controller.snapshot()).settings.monitor.dateText,"2026-11-01,2026-11-03");
  const state=await e.controller.handle({type:"RESET",mode:"monitor"},{url:"chrome-extension://test/sidepanel.html"});
  assert.equal(state.settings.monitor.useDefaultDates,true);
  assert.equal(state.settings.monitor.dateText,"2026-11-15~2026-11-21");
});
test("保留旧版超过 8 天的监控设置，缩短日期后才能启动",async()=>{
  const e=environment();
  const saved={...e.monitor,dateText:"2026-10-31~2026-11-09",interval:25,autoOrder:false};
  e.local.settings={monitor:saved};
  const {monitor}=(await e.controller.snapshot()).settings;
  assert.deepEqual(monitor,{...saved,useDefaultDates:false});
  await assert.rejects(()=>e.controller.save("monitor",monitor),/最多监控 8 天/);
  await assert.rejects(()=>e.controller.start("monitor",monitor),/最多监控 8 天/);
  assert.equal(e.controller.task,null);
  const {task}=await e.controller.start("monitor",{...monitor,dateText:"2026-10-31~2026-11-07"});
  assert.equal(task.config.dates.length,8);
  assert.equal(task.config.interval,25);
  assert.equal(task.config.autoOrder,false);
});
test("页面等待仅接受当前命令，停止后不恢复旧操作",async()=>{
  const e=environment();await e.controller.start("monitor",e.monitor);const t=e.controller.task;
  t.pending={tabId:9,commandId:"cmd",documentId:"doc"};
  const m={type:"AGENT_WAIT",runId:t.id,commandId:"cmd",documentId:"doc",delay:900},sender={tab:{id:9},frameId:0};
  assert.deepEqual(await e.controller.agentWait({...m,documentId:"old"},sender),{ok:false});
  assert.deepEqual(await e.controller.agentWait({...m,delay:30000},sender),{ok:false});
  const pending=e.controller.agentWait(m,sender);await new Promise(resolve=>setImmediate(resolve));
  const timer=[...e.timers.values()].find(x=>x.delay===900);assert.ok(timer);
  await e.controller.stop();timer.fn();assert.deepEqual(await pending,{ok:false});
});
test("首次登录只准备一个场馆，登录完成后再准备其他场馆",async()=>{
  const e=environment();let loggedIn=false;const original=e.api.tabs.sendMessage;
  e.api.tabs.sendMessage=async(id,m)=>m.type==="AGENT_COMMAND"&&m.action==="prepare"&&!loggedIn?{ok:true,documentId:"doc"+id,kind:"login"}:original(id,m);
  await e.controller.start("monitor",{...e.monitor,venues:["east","huxiaoming"]});await e.step();
  assert.equal(Object.keys(e.controller.task.tabs).length,1);assert.equal(e.controller.task.status,"login");
  loggedIn=true;await e.until(()=>e.controller.task.phase==="monitor");assert.equal(Object.keys(e.controller.task.tabs).length,2);
});
test("登录回到首页后必须纠正东区路由再检查日期",async()=>{
  const e=environment(),create=e.api.tabs.create;
  e.api.tabs.create=async data=>{const tab=await create(data);if(data.url.includes(VENUES.east.id)) tab.url=SCHOOL+"/pc/#/";return tab;};
  await e.controller.start("monitor",{...e.monitor,venues:["east","huxiaoming"],autoOrder:false});
  await e.until(()=>e.controller.task.phase==="monitor");
  assert.equal(e.tabs.get(e.controller.task.tabs.east).url,VENUES.east.url);
  assert.ok(e.controller.task.logs.some(x=>x.text.includes("东区网球场")&&x.text.includes("预约页")));
});
test("运行中跳回首页立即纠正，丢弃上轮候选而不误判日期缺失",async()=>{
  const e=environment();await e.controller.start("monitor",{...e.monitor,venues:["east","huxiaoming"],autoOrder:false});
  await e.until(()=>Boolean(e.controller.task.lastCheck));const t=e.controller.task,id=t.tabs.east,taskId=t.id;
  e.tabs.get(id).url=SCHOOL+"/pc/#/";
  await e.controller.ready({tab:{id},frameId:0,url:SCHOOL+"/pc/#/"});
  await e.step();assert.equal(e.tabs.get(id).url,VENUES.east.url);assert.equal(t.id,taskId);assert.equal(e.submits,0);
  assert.ok(!t.logs.some(x=>x.text.includes("东区网球场 当前没有可检查")));
});
test("订单提交后的结果页不会被纠正回场馆或再次提交",async()=>{
  const e=environment();await e.controller.start("rush",e.rush);await e.until(()=>e.submits===1);
  const t=e.controller.task,id=t.tabs[e.rush.venue],url=SCHOOL+"/pc/#/orderDetails/1";e.tabs.get(id).url=url;
  await e.until(()=>!t.active);assert.equal(t.status,"success");assert.equal(e.tabs.get(id).url,url);assert.equal(e.submits,1);
});
test("接口直连抢场完成预热、30秒检查、下单并核实订单成功",async()=>{
  const e=environment();await e.controller.start("rush",e.apiRush);
  await e.until(()=>!e.controller.task.active);
  assert.equal(e.controller.task.status,"success");
  assert.equal(e.apiSubmits,1);
  assert.equal(e.submits,0);
  const actions=e.trace.map(x=>x.action);
  assert.ok(actions.includes("api_warmup"));
  assert.ok(actions.includes("api_check_user"));
  assert.ok(actions.includes("api_dates"));
  assert.ok(actions.includes("api_grid"));
  assert.ok(actions.includes("api_submit"));
  assert.ok(actions.includes("api_verify_order"));
});
test("接口直连遇验证码自动切回页面点击模式",async()=>{
  const e=environment();
  e.apiOutcomes=[{code:1002,msg:"captcha",responseKind:"captcha",serverError:false,dailyLimit:false}];
  await e.controller.start("rush",e.apiRush);
  await e.until(()=>!e.controller.task.active);
  assert.equal(e.apiSubmits,1);
  assert.equal(e.submits,1);
  assert.equal(e.controller.task.status,"success");
  assert.ok(e.controller.task.logs.some(x=>x.text.includes("人工验证码")));
});
test("接口直连连续三次 500 自动切回页面点击模式，非 500 失败清零计数",async()=>{
  const err500={code:500,msg:"服务器错误，请联系管理员",responseKind:"taken_or_other",serverError:true,dailyLimit:false};
  const taken={code:1,msg:"该场地已被预订",responseKind:"taken_or_other",serverError:false,dailyLimit:false};
  const e=environment();
  e.apiCandidates=[
    {hour:"21:00",court:4,fieldId:"f4"},
    {hour:"21:00",court:1,fieldId:"f1"},
    {hour:"21:00",court:2,fieldId:"f2"},
    {hour:"21:00",court:3,fieldId:"f3"},
    {hour:"21:00",court:5,fieldId:"f5"},
    {hour:"21:00",court:6,fieldId:"f6"},
  ];
  e.apiOutcomes=[err500,err500,taken,err500,err500,err500];
  await e.controller.start("rush",e.apiRush);
  await e.until(()=>!e.controller.task.active);
  assert.equal(e.apiSubmits,6);
  assert.equal(e.submits,1);
  assert.equal(e.controller.task.status,"success");
  assert.ok(e.controller.task.logs.some(x=>x.text.includes("连续返回服务器错误")));
});
test("接口直连遇到频繁提示等待一秒而不刷新标签页",async()=>{
  const e=environment();e.frequent=1;
  await e.controller.start("rush",e.apiRush);
  await e.until(()=>!e.controller.task.active);
  assert.equal(e.controller.task.status,"success");
  assert.equal(e.trace.filter(x=>x.action==="reload").length,0);
});
test("接口直连命令使用大于请求超时的 IPC 超时（26000ms）",async()=>{
  const e=environment();
  const timeouts=[];
  const origSend=e.controller.send.bind(e.controller);
  e.controller.send=async(tabId,message,timeout=7000)=>{
    if(message.type==="AGENT_COMMAND") timeouts.push({action:message.action,timeout});
    return origSend(tabId,message,timeout);
  };
  await e.controller.start("rush",e.apiRush);
  await e.until(()=>!e.controller.task.active);
  const gridTimeout=timeouts.find(x=>x.action==="api_grid");
  const submitTimeout=timeouts.find(x=>x.action==="api_submit");
  assert.ok(gridTimeout&&gridTimeout.timeout===API_CONFIG.ipcTimeoutMs&&gridTimeout.timeout>API_CONFIG.requestTimeoutMs);
  assert.ok(submitTimeout&&submitTimeout.timeout===API_CONFIG.ipcTimeoutMs&&submitTimeout.timeout>API_CONFIG.requestTimeoutMs);
});
test("接口直连查空场连续两次返回错误时清空 dateId 重新获取并记录日志",async()=>{
  const e=environment();
  let gridCalls=0;
  const origSend=e.api.tabs.sendMessage;
  e.api.tabs.sendMessage=async(id,m)=>{
    if(m.type==="AGENT_COMMAND"&&m.action==="api_grid") {
      gridCalls++;
      if(gridCalls<=2) return {ok:true,documentId:"doc"+id,kind:"loading",message:"查询空场失败（code=500）：签名异常",apiError:true};
    }
    return origSend(id,m);
  };
  await e.controller.start("rush",e.apiRush);
  await e.until(()=>!e.controller.task.active);
  assert.equal(e.controller.task.status,"success");
  assert.equal(e.trace.filter(x=>x.action==="api_dates").length,2);
  assert.ok(e.controller.task.logs.some(x=>x.text.includes("查询空场失败")));
  assert.ok(e.controller.task.logs.some(x=>x.text.includes("重新获取目标日期 dateId")));
});
test("接口直连查到 0 个空位时记录轮询日志而非静默",async()=>{
  const e=environment();
  let gridCalls=0;
  const origSend=e.api.tabs.sendMessage;
  e.api.tabs.sendMessage=async(id,m)=>{
    if(m.type==="AGENT_COMMAND"&&m.action==="api_grid") {
      gridCalls++;
      if(gridCalls===1) return {ok:true,documentId:"doc"+id,kind:"ready",fieldCount:8,candidates:[]};
    }
    return origSend(id,m);
  };
  await e.controller.start("rush",e.apiRush);
  await e.until(()=>!e.controller.task.active);
  assert.equal(e.controller.task.status,"success");
  assert.ok(e.controller.task.logs.some(x=>x.text.includes("目标时段暂无空位")));
});
test("定时抢场成功（接口直连与页面点击）不触发提示音",async()=>{
  const e1=environment();await e1.controller.start("rush",e1.apiRush);await e1.until(()=>!e1.controller.task.active);
  assert.equal(e1.controller.task.status,"success");
  assert.equal(Boolean(e1.controller.task.alarming),false);
  assert.equal(e1.audioEvents.some(x=>x.type==="AUDIO_START"),false);

  const e2=environment();await e2.controller.start("rush",e2.rush);await e2.until(()=>!e2.controller.task.active);
  assert.equal(e2.controller.task.status,"success");
  assert.equal(Boolean(e2.controller.task.alarming),false);
  assert.equal(e2.audioEvents.some(x=>x.type==="AUDIO_START"),false);
});
test("监控提示音 20 秒后自动停止并关闭后台音频",async()=>{
  const e=environment();e.slots.push({court:"场地7",hour:"19:00"});
  await e.controller.start("monitor",e.monitor);
  await e.until(()=>e.controller.task.alarming);
  assert.equal(e.offscreenOpen,true);
  const startEvent=e.audioEvents.find(x=>x.type==="AUDIO_START");
  assert.equal(startEvent?.durationMs,ALARM_AUTO_STOP_MS);
  const alarmTimer=[...e.timers.values()].find(x=>x.delay===ALARM_AUTO_STOP_MS);
  assert.ok(alarmTimer);
  e.setTime(e.now()+ALARM_AUTO_STOP_MS);
  alarmTimer.fn();
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(e.controller.task.alarming,false);
  assert.equal(e.offscreenOpen,false);
  assert.ok(e.audioEvents.some(x=>x.type==="AUDIO_STOP"));
  assert.ok(e.audioEvents.some(x=>x.type==="closeDocument"));
});
test("无当前任务时点击停止报警仍可关闭残留后台音频",async()=>{
  const e=environment();e.offscreenOpen=true;
  await e.controller.init();
  assert.equal(e.controller.task,null);
  await e.controller.stopAlarm();
  assert.equal(e.offscreenOpen,false);
  assert.ok(e.audioEvents.some(x=>x.type==="AUDIO_STOP"));
  assert.ok(e.audioEvents.some(x=>x.type==="closeDocument"));
});
test("抢场日志持久化到 lastRush，重启清空会话后仍可在 snapshot 中读取",async()=>{
  const e=environment();await e.controller.start("rush",e.apiRush);await e.until(()=>!e.controller.task.active);
  delete e.session.task;
  e.newController();
  const snap=await e.controller.snapshot();
  assert.equal(snap.task,null);
  assert.ok(snap.lastRush);
  assert.equal(snap.lastRush.status,"success");
  assert.ok(snap.lastRush.logs.some(x=>x.text.includes("接口已返回订单号")));
  assert.ok(snap.lastRush.logs.some(x=>x.text.includes("已核实抢场成功")));
});
test("接口直连 api_submit 超时或中断立即以 unknown 停止且不重试",async()=>{
  for(const timedOut of [true,false]) {
    const e=environment();
    const origSend=e.api.tabs.sendMessage;
    e.api.tabs.sendMessage=async(id,m)=>{
      if(m.type==="AGENT_COMMAND"&&m.action==="api_submit") {
        e.apiSubmits++;
        return {ok:true,documentId:"doc"+id,kind:"loading",timedOut,message:timedOut?"接口提交超时":"连接中断"};
      }
      return origSend(id,m);
    };
    await e.controller.start("rush",e.apiRush);
    await e.until(()=>!e.controller.task.active);
    assert.equal(e.apiSubmits,1);
    assert.equal(e.controller.task.status,"unknown");
    assert.equal(e.controller.task.autoHalted,true);
  }
});
test("接口直连复核结果分类：已取消失败、信息不符或无效订单号报 unknown",async()=>{
  const eCancel=environment();
  eCancel.apiVerifyStatus="cancelled";
  eCancel.apiOrderState="2";
  await eCancel.controller.start("rush",eCancel.apiRush);
  await eCancel.until(()=>!eCancel.controller.task.active);
  assert.equal(eCancel.apiSubmits,1);
  assert.equal(eCancel.controller.task.status,"failed");
  assert.ok(eCancel.controller.task.logs.some(x=>x.text.includes("已取消")));

  for(const verifyStatus of ["mismatch","unknown_state","unverified"]) {
    const e=environment();
    e.apiVerifyStatus=verifyStatus;
    e.apiOrderState=verifyStatus==="unknown_state"?"99":"1";
    e.apiVerifyReason="核验异常";
    await e.controller.start("rush",e.apiRush);
    await e.until(()=>!e.controller.task.active);
    assert.equal(e.apiSubmits,1);
    assert.equal(e.controller.task.status,"unknown");
  }

  const eBadId=environment();
  eBadId.apiOutcomes=[{code:0,msg:"ok",data:true,responseKind:"success",serverError:false,dailyLimit:false}];
  await eBadId.controller.start("rush",eBadId.apiRush);
  await eBadId.until(()=>!eBadId.controller.task.active);
  assert.equal(eBadId.apiSubmits,1);
  assert.equal(eBadId.controller.task.status,"unknown");
  assert.ok(eBadId.controller.task.logs.some(x=>x.text.includes("缺少有效订单号")));
});
