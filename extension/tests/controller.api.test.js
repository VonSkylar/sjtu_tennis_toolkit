import test from "node:test";
import assert from "node:assert/strict";
import {environment} from "./fake-browser.js";
import {SCHOOL,API_CONFIG} from "../rules.js";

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
test("接口直连响应缺少有效结果码时立即报 unknown 停机，不尝试后续候选",async()=>{
  const e=environment();
  e.apiCandidates=[
    {hour:"21:00",court:4,fieldId:"f4"},
    {hour:"21:00",court:1,fieldId:"f1"},
  ];
  e.apiOutcomes=[{code:undefined,msg:"网关异常",data:null,responseKind:"unknown",serverError:false,dailyLimit:false}];
  await e.controller.start("rush",e.apiRush);
  await e.until(()=>!e.controller.task.active);
  assert.equal(e.apiSubmits,1);
  assert.equal(e.controller.task.status,"unknown");
  assert.equal(e.controller.task.autoHalted,true);
  assert.ok(e.controller.task.logs.some(x=>x.text.includes("缺少有效结果码")));
});
test("接口直连订单核实期间后台重启且超过截止时间后，仍能恢复核实并完成任务",async()=>{
  const e=environment();
  let verifyAttempts=0;
  let verifyOrderIds=[];
  let resolveFirstVerify=null;
  const origSend=e.api.tabs.sendMessage;
  e.api.tabs.sendMessage=async(id,m)=>{
    if(m.type==="AGENT_COMMAND"&&m.action==="api_verify_order") {
      verifyAttempts++;
      verifyOrderIds.push(m.orderId);
      if(verifyAttempts===1) return new Promise(resolve=>{resolveFirstVerify=resolve;});
      if(verifyAttempts===2) return {ok:true,documentId:"doc"+id,kind:"loading",message:"页面跳转中"};
      return {ok:true,documentId:"doc"+id,kind:"ready",orderId:m.orderId,verified:true,verifyStatus:"confirmed",orderState:"1",reason:""};
    }
    return origSend(id,m);
  };
  await e.controller.start("rush",e.apiRush);
  await e.until(()=>e.controller.task.phase==="api_grid");
  const hungStep=e.step();
  for(let i=0;i<30&&verifyAttempts===0;i++) await new Promise(resolve=>setImmediate(resolve));
  assert.equal(verifyAttempts,1);
  assert.equal(e.session.task.attempt?.stage,"api_verify");
  assert.equal(e.session.task.attempt?.orderId,"ord-api-1");
  assert.equal(e.session.task.active,true);

  const tabId=e.session.task.tabs[e.apiRush.venue];
  e.tabs.get(tabId).url=SCHOOL+"/pc/#/orderDetails/0";
  e.setTime(e.session.task.config.deadline+5000);
  e.newController();
  await e.controller.init();
  await e.controller.ready({tab:{id:tabId},frameId:0});
  await e.until(()=>!e.controller.task.active);
  assert.equal(e.apiSubmits,1);
  assert.equal(e.controller.task.status,"success");
  assert.equal(e.tabs.get(tabId).url,SCHOOL+"/pc/#/orderDetails/0");
  assert.deepEqual(verifyOrderIds,["ord-api-1","ord-api-1","ord-api-1"]);
  assert.ok(e.controller.task.logs.some(x=>x.text.includes("ord-api-1")&&x.text.includes("已核实抢场成功")));
  resolveFirstVerify({ok:false,error:"worker terminated"});
  await hungStep;
});
test("接口直连重启恢复核实时，等待超过原请求 6 秒超时后仍可完成核实，并在超时预算后转 unknown",async()=>{
  const e=environment();
  let verifyStartedAt=null;
  let verifyAttempts=0;
  let resolveFirstVerify=null;
  const origSend=e.api.tabs.sendMessage;
  e.api.tabs.sendMessage=async(id,m)=>{
    if(m.type==="AGENT_COMMAND"&&m.action==="api_verify_order") {
      verifyAttempts++;
      if(verifyStartedAt===null) verifyStartedAt=e.now();
      if(verifyAttempts===1) return new Promise(resolve=>{resolveFirstVerify=resolve;});
      if(e.now()-verifyStartedAt<6300) return {ok:true,documentId:"doc"+id,kind:"loading",message:"页面仍在忙碌"};
      return {ok:true,documentId:"doc"+id,kind:"ready",orderId:m.orderId,verified:true,verifyStatus:"confirmed",orderState:"1",reason:""};
    }
    return origSend(id,m);
  };
  await e.controller.start("rush",e.apiRush);
  await e.until(()=>e.controller.task.phase==="api_grid");
  const hungStep=e.step();
  for(let i=0;i<30&&verifyAttempts===0;i++) await new Promise(resolve=>setImmediate(resolve));
  e.newController();
  await e.controller.init();
  await e.until(()=>!e.controller.task.active,60);
  assert.equal(e.controller.task.status,"success");
  assert.ok(e.now()-verifyStartedAt>=6300);
  resolveFirstVerify({ok:false,error:"worker terminated"});
  await hungStep;

  // Permanent loading beyond the 9s budget terminates as unknown.
  const eTimeout=environment();
  let timeoutAttempts=0;
  let resolveHung=null;
  const origSend2=eTimeout.api.tabs.sendMessage;
  eTimeout.api.tabs.sendMessage=async(id,m)=>{
    if(m.type==="AGENT_COMMAND"&&m.action==="api_verify_order") {
      timeoutAttempts++;
      if(timeoutAttempts===1) return new Promise(resolve=>{resolveHung=resolve;});
      return {ok:true,documentId:"doc"+id,kind:"loading",message:"持续忙碌"};
    }
    return origSend2(id,m);
  };
  await eTimeout.controller.start("rush",eTimeout.apiRush);
  await eTimeout.until(()=>eTimeout.controller.task.phase==="api_grid");
  const hungStep2=eTimeout.step();
  for(let i=0;i<30&&timeoutAttempts===0;i++) await new Promise(resolve=>setImmediate(resolve));
  eTimeout.newController();
  await eTimeout.controller.init();
  await eTimeout.until(()=>!eTimeout.controller.task.active,80);
  assert.equal(eTimeout.controller.task.status,"unknown");
  resolveHung({ok:false,error:"worker terminated"});
  await hungStep2;
});
