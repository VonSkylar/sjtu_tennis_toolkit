import test,{describe} from "node:test";
import assert from "node:assert/strict";
import {environment} from "./fake-browser.js";
import {VENUES,SCHOOL,RUSH_DEFAULTS} from "../rules.js";
import {ALARM_AUTO_STOP_MS} from "../controller.js";

describe("监控与报警",()=>{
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
  test("提交前遇到每日限额仍记录冷却，不当作普通场地失败",async()=>{
    const e=environment();await e.controller.start("monitor",e.monitor);await e.until(()=>e.controller.task.attempt?.stage==="submit");
    const original=e.api.tabs.sendMessage;e.api.tabs.sendMessage=async(id,m)=>m.type==="AGENT_COMMAND"&&m.action==="submit"?{ok:true,documentId:"doc"+id,kind:"daily_limit",clicked:false}:original(id,m);
    await e.step();assert.equal(e.controller.task.active,false);assert.equal(e.controller.task.status,"limited");assert.ok(e.local.cooldown>e.now());assert.equal(e.submits,0);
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
  test("监控通知等待期间关闭自动下单后，不会提交旧候选且拒绝授权",async()=>{
    const e=environment();
    const origNotify=e.controller.notify.bind(e.controller);
    let releaseNotify=null;
    e.controller.notify=(t,message,sound)=>{
      const p=new Promise(resolve=>{releaseNotify=resolve;});
      return p.then(()=>origNotify(t,message,sound));
    };
    await e.controller.start("monitor",e.monitor);
    await e.until(()=>e.controller.task.roundIndex===1);
    const pendingStep=e.step();
    for(let i=0;i<30&&!releaseNotify;i++) await new Promise(resolve=>setImmediate(resolve));
    assert.ok(releaseNotify);
    await e.controller.save("monitor",{...e.monitor,autoOrder:false});
    releaseNotify();
    await pendingStep;
    assert.equal(e.submits,0);
    assert.equal(e.controller.task.attempt,null);
    assert.equal(e.controller.task.config.autoOrder,false);

    // Defense-in-depth: authorize() also rejects monitor submit when autoOrder is false.
    const t=e.controller.task,tabId=t.tabs.huxiaoming;
    t.attempt={slot:{venue:"huxiaoming",date:"2026-11-01",hour:"19:00",court:"场地6"},stage:"result"};
    t.pending={action:"submit",tabId,commandId:"cmd-stale",documentId:"doc"+tabId,authorized:false};
    assert.deepEqual(await e.controller.authorize({runId:t.id,commandId:"cmd-stale",documentId:"doc"+tabId},{tab:{id:tabId},frameId:0}),{ok:false});
  });
  test("保存关闭自动下单与发放提交授权在跨 await 时仍保持一致拒绝",async()=>{
    // 1. save() updates t.config synchronously before awaiting storage.local.set.
    const e=environment();
    await e.controller.start("monitor",e.monitor);
    await e.until(()=>e.controller.task.roundIndex===1);
    let releaseLocalSet=null;
    const origSet=e.api.storage.local.set;
    e.api.storage.local.set=values=>{
      if(values.settings) {
        return new Promise(resolve=>{releaseLocalSet=()=>origSet(values).then(resolve);});
      }
      return origSet(values);
    };
    const savePromise=e.controller.save("monitor",{...e.monitor,autoOrder:false});
    for(let i=0;i<20&&!releaseLocalSet;i++) await new Promise(resolve=>setImmediate(resolve));
    assert.ok(releaseLocalSet);
    await e.step();
    assert.equal(e.submits,0);
    assert.equal(e.controller.task.attempt,null);
    await releaseLocalSet();
    await savePromise;

    // 2. authorize() re-checks autoOrder after awaiting persist(t).
    const e2=environment();
    await e2.controller.start("monitor",e2.monitor);
    await e2.until(()=>e2.controller.task.attempt?.stage==="submit");
    const t=e2.controller.task,tabId=t.tabs.huxiaoming;
    t.attempt.stage="result";
    t.pending={action:"submit",tabId,commandId:"cmd-race",documentId:"doc"+tabId,authorized:false};
    let releasePersist=null;
    const origSessionSet=e2.api.storage.session.set;
    e2.api.storage.session.set=values=>new Promise(resolve=>{
      releasePersist=()=>origSessionSet(values).then(resolve);
    });
    const authPromise=e2.controller.authorize({runId:t.id,commandId:"cmd-race",documentId:"doc"+tabId},{tab:{id:tabId},frameId:0});
    for(let i=0;i<20&&!releasePersist;i++) await new Promise(resolve=>setImmediate(resolve));
    assert.ok(releasePersist);
    t.config.autoOrder=false;
    await releasePersist();
    assert.deepEqual(await authPromise,{ok:false});
  });
});

describe("配置、路由与生命周期",()=>{
  test("每日额度耗尽跨后台重建仍阻止启动",async()=>{
    const e=environment();e.daily=true;await e.controller.start("monitor",e.monitor);await e.until(()=>!e.controller.task.active);
    assert.equal(e.controller.task.status,"limited");assert.equal(e.local.cooldown,Date.parse("2026-11-01T00:10:00+08:00"));
    e.newController();await assert.rejects(()=>e.controller.start("monitor",e.monitor),/额度/);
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
});
