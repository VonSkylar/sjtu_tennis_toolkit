import {
  VENUES, OPEN_HOUR, CLOSE_HOUR, MAX_MONITOR_DATES, MIN_CHECK_INTERVAL_SECONDS,
  MAX_RUSH_TIME_SLOTS, RUSH_TARGET_DAYS_AHEAD, RUSH_ATTEMPT_WINDOW_SECONDS,
  DEFAULT_SUBMIT_MODE, allowedCourts, rushTargetDate, chinaDate, chinaTime,
} from "./rules.js";
const $=id=>document.getElementById(id),monitor=$("monitor-form"),rush=$("rush-form");
const isDesktop=new URLSearchParams(location.search).get("desktop")==="1";
let mode="monitor",snapshot=null,initialized=false,requestBusy=false,lastLogs="",lastSlots="";
const savingTimers={monitor:null,rush:null};
const pendingSaves={monitor:null,rush:null};
function clearPendingSave(targetMode) {
  if(savingTimers[targetMode]!==null) {clearTimeout(savingTimers[targetMode]);savingTimers[targetMode]=null;}
  pendingSaves[targetMode]=null;
}
function flushPendingSave(targetMode) {
  const pendingConfig=pendingSaves[targetMode];
  clearPendingSave(targetMode);
  if(!pendingConfig) return;
  chrome.runtime.sendMessage({type:"SAVE_SETTINGS",mode:targetMode,config:pendingConfig}).catch(()=>{});
}
let useDefaultDates=true;
function layoutDesktopColumns() {
  const main=document.querySelector("main");
  if(!main||main.querySelector(".desktop-col-left")) return;
  const left=document.createElement("div");left.className="desktop-col-left";
  const right=document.createElement("div");right.className="desktop-col-right";
  for(const sel of [".mode-tabs","#error","#monitor-form","#rush-form",".actions",".utility"]) {
    const el=main.querySelector(sel);if(el) left.append(el);
  }
  for(const sel of [".status-card","#alarm-banner",".results",".log-card"]) {
    const el=main.querySelector(sel);if(el) right.append(el);
  }
  const footer=main.querySelector("footer");
  if(footer) main.insertBefore(left,footer),main.insertBefore(right,footer);
  else main.append(left,right);
}
if(isDesktop) {
  document.body.classList.add("desktop-mode");
  layoutDesktopColumns();
}
const f=(form,name)=>form.elements.namedItem(name);
function error(text="") {$("error").textContent=text;$("error").hidden=!text;}
async function send(type,extra={}) {
  const result=await chrome.runtime.sendMessage({type,...extra});
  if(!result?.ok) throw Error(result?.error||"插件后台暂未响应");return result.data;
}
function options(select,start,end) {for(let h=start;h<=end;h++) {const o=document.createElement("option");o.value=h;o.textContent=`${String(h).padStart(2,"0")}:00`;select.append(o);}}
options(f(monitor,"start"),OPEN_HOUR,CLOSE_HOUR-1);
options(f(monitor,"end"),OPEN_HOUR+1,CLOSE_HOUR);
f(monitor,"interval").min=MIN_CHECK_INTERVAL_SECONDS;
$("monitor-date-hint").textContent=`默认按北京时间滚动更新 ${RUSH_TARGET_DAYS_AHEAD} 或 ${MAX_MONITOR_DATES} 天。手填日期会固定，支持单日、多日（逗号分隔）或日期范围，最多 ${MAX_MONITOR_DATES} 天。`;
$("target-date-hint").textContent=`自动计算 ${RUSH_TARGET_DAYS_AHEAD} 天后`;
$("rush-window-hint").textContent=`默认使用接口直连提交预约；遇验证码或连续服务器错误时自动切换页面点击。放场后 ${RUSH_ATTEMPT_WINDOW_SECONDS} 秒结束。`;
for(const option of f(monitor,"scope").options) {
  if(option.value!=="all") option.textContent+=` · ${allowedCourts("huxiaoming",option.value).join("、")} 号`;
}
const rushTimes=Array.from({length:CLOSE_HOUR-OPEN_HOUR},(_,i)=>{
  const hour=OPEN_HOUR+i;
  return `${String(hour).padStart(2,"0")}:00-${String(hour+1).padStart(2,"0")}:00`;
});
function timeRow(value) {
  const row=document.createElement("div");row.className="time-row";
  const number=document.createElement("span");number.className="time-number";
  const select=document.createElement("select");select.name="timeRange";
  for(const time of rushTimes) {const o=document.createElement("option");o.value=time;o.textContent=time;select.append(o);}
  select.value=value;select.setAttribute("aria-label","备选时段");
  const actions=document.createElement("div");
  actions.className="time-actions";
  for(const [direction, arrow, label] of [["up", "↑", "上移"], ["down", "↓", "下移"]]) {
    const move=document.createElement("button");
    move.type="button";
    move.className=`move-time time-${direction}`;
    move.textContent=arrow;
    move.title=label;
    move.addEventListener("click",()=>{
      const neighbor=direction==="up" ? row.previousElementSibling : row.nextElementSibling;
      if(!neighbor) return;
      if(direction==="up") neighbor.before(row);
      else neighbor.after(row);
      numberRows();
      const focusTarget=move.disabled ? actions.querySelector(".move-time:not(:disabled)") : move;
      focusTarget?.focus();
      changed();
    });
    actions.append(move);
  }
  const remove=document.createElement("button");remove.type="button";remove.className="remove-time";remove.textContent="×";remove.setAttribute("aria-label","删除这个时段");
  remove.addEventListener("click",()=>{row.remove();numberRows();changed();});
  actions.append(remove);
  row.append(number,select,actions);
  return row;
}
function numberRows() {
  const rows=[...$("time-rows").children];
  const locked=requestBusy||Boolean(snapshot?.task?.active);
  rows.forEach((row,index)=>{
    const priority=`第 ${index+1} 优先时段`;
    row.querySelector(".time-number").textContent=index+1;
    row.querySelector("select").setAttribute("aria-label",priority);
    const up=row.querySelector(".time-up"),down=row.querySelector(".time-down");
    up.setAttribute("aria-label",`上移${priority}`);
    down.setAttribute("aria-label",`下移${priority}`);
    up.disabled=locked||index===0;
    down.disabled=locked||index===rows.length-1;
    row.querySelector(".remove-time").disabled=locked||rows.length===1;
  });
  $("add-time").disabled=locked||rows.length>=MAX_RUSH_TIME_SLOTS;
}
function updateCourts(preferred=f(rush,"court").value) {
  const venue=f(rush,"venue").value,scope=f(rush,"scope");
  scope.disabled=venue==="east"||Boolean(snapshot?.task?.active&&snapshot.task.mode==="rush");
  if(venue==="east") scope.value="all";
  const courts=allowedCourts(venue,scope.value),select=f(rush,"court");select.replaceChildren(...courts.map(n=>{const o=document.createElement("option");o.value=n;o.textContent=`场地 ${n}`;return o;}));select.value=courts.includes(Number(preferred))?preferred:courts[0];
}
function apply(settings,targetMode=null) {
  if(!targetMode||targetMode==="monitor") {
    const m=settings.monitor;
    useDefaultDates=m.useDefaultDates;
    for(const input of monitor.querySelectorAll('[name="venue"]')) input.checked=m.venues.includes(input.value);
    for(const name of ["scope","dateText","start","end","interval"]) f(monitor,name).value=m[name];f(monitor,"autoOrder").checked=m.autoOrder;
  }
  if(!targetMode||targetMode==="rush") {
    const r=settings.rush;
    for(const name of ["venue","scope","releaseTime"]) f(rush,name).value=r[name];f(rush,"submitMode").value=r.submitMode||DEFAULT_SUBMIT_MODE;updateCourts(r.court);
    $("time-rows").replaceChildren(...r.times.map(timeRow));numberRows();
  }
}
function config(targetMode=mode) {
  if(targetMode==="monitor") return {venues:[...monitor.querySelectorAll('[name="venue"]:checked')].map(el=>el.value),scope:f(monitor,"scope").value,dateText:f(monitor,"dateText").value,useDefaultDates,start:Number(f(monitor,"start").value),end:Number(f(monitor,"end").value),interval:Number(f(monitor,"interval").value),autoOrder:f(monitor,"autoOrder").checked};
  const time=f(rush,"releaseTime").value;
  return {venue:f(rush,"venue").value,scope:f(rush,"scope").value,court:Number(f(rush,"court").value),submitMode:f(rush,"submitMode").value,releaseTime:time.length===5?time+":00":time,times:[...$("time-rows").querySelectorAll("select")].map(el=>el.value)};
}
function setMode(next) {
  mode=next;monitor.hidden=mode!=="monitor";rush.hidden=mode!=="rush";
  for(const m of ["monitor","rush"]) {$("mode-"+m).classList.toggle("selected",m===mode);$("mode-"+m).setAttribute("aria-pressed",String(m===mode));}
  chrome.storage.local.set({uiMode:mode});error();if(snapshot) render(snapshot);
}
const statusNames={preparing:"准备中",login:"等待登录",manual:"需要操作",running:"运行中",waiting:"等待放场",stopped:"已停止",expired:"已结束",failed:"未抢到",success:"已下单",unknown:"请核对订单",limited:"请求已达上限"};
let copyResetTimer=null;
function resolveLogSource(state) {
  if(state?.task?.logs?.length) return {logs:state.task.logs,meta:state.task,isArchived:false};
  if(state?.lastRush?.logs?.length) return {logs:state.lastRush.logs,meta:state.lastRush,isArchived:true};
  return {logs:[],meta:null,isArchived:false};
}
function formatLogsForCopy(state) {
  const {logs,meta,isArchived}=resolveLogSource(state);
  if(!logs.length) return "";
  const lines=[];
  if(meta) {
    const modeLabel=meta.mode==="rush"?"定时抢场":"空场监控";
    const statusLabel=statusNames[meta.status]||"运行中";
    if(isArchived) {
      const target=meta.targetDate?` · 目标 ${meta.targetDate}`:"";
      lines.push(`[${meta.date||""} ${modeLabel}${meta.venueName?` · ${meta.venueName}`:""}${target} · ${statusLabel}]`.trim());
    }else {
      lines.push(`[${modeLabel} · ${statusLabel}]`);
    }
  }
  for(const entry of logs) lines.push(`${entry.time} ${entry.text}`);
  return lines.join("\n");
}
async function copyText(text) {
  if(navigator.clipboard?.writeText) {
    try {await navigator.clipboard.writeText(text);return;}catch {}
  }
  const area=document.createElement("textarea");
  area.value=text;area.setAttribute("readonly","");area.style.cssText="position:fixed;left:-9999px;opacity:0";
  document.body.append(area);area.select();
  const ok=document.execCommand("copy");area.remove();
  if(!ok) throw Error("剪贴板不可用");
}
async function copyLogs() {
  const text=formatLogsForCopy(snapshot);
  if(!text) return;
  try {
    await copyText(text);
    const btn=$("copy-logs");btn.textContent="已复制";
    clearTimeout(copyResetTimer);
    copyResetTimer=setTimeout(()=>{btn.textContent="复制日志";},1500);
  }catch(e) {error(e.message);}
}
function render(state) {
  snapshot=state;const t=state.task,active=Boolean(t?.active),cooldown=state.cooldown>Date.now();
  if(initialized&&useDefaultDates&&state.settings.monitor.useDefaultDates) {
    const field=f(monitor,"dateText"),dateText=state.settings.monitor.dateText;
    if(field.value!==dateText) field.value=dateText;
  }
  $("status-badge").textContent=cooldown?"冷却中":t?statusNames[t.status]||"运行中":"未开始";
  $("status-badge").className="badge"+(active&&!['manual','login'].includes(t.status)?" running":["unknown","limited","failed"].includes(t?.status)?" error":"");
  $("status-text").textContent=cooldown?`每日请求额度已用完，${chinaDate(state.cooldown)} ${chinaTime(state.cooldown).slice(0,5)} 后可再试`:t?.message||"设置条件后即可开始";
  $("status-detail").textContent=active
    ? `${t.mode==="monitor"?"监控":"抢场"}运行中 · ${isDesktop?"仅关此窗仍继续，点学校页扩展图标可重开":"侧边栏可关闭"}`
    : (isDesktop?"桌面版 · 关全部窗口退出，仅关此窗可从学校页扩展图标重开":"关闭侧边栏不会停止任务");
  $("start").textContent=mode==="monitor"?"开始监控":"开始抢场";$("start").disabled=active||cooldown||requestBusy;
  $("stop").disabled=!active||requestBusy;$("resume").hidden=!(active&&t.status==="manual");
  const alarming=Boolean(t?.alarming);
  $("alarm-banner").hidden=!alarming;
  $("stop-alarm-banner").disabled=requestBusy;
  $("stop-alarm").disabled=requestBusy;
  $("stop-alarm").classList.toggle("alerting",alarming);
  $("reset").disabled=requestBusy||(active&&(t.mode==="rush"||Boolean(t.attempt)));
  const lockRush=active&&t.mode==="rush",lockMonitor=active&&Boolean(t.attempt);
  for(const el of rush.querySelectorAll("input,select,button")) el.disabled=lockRush;
  for(const el of monitor.querySelectorAll("input,select,textarea")) el.disabled=lockMonitor;
  f(rush,"scope").disabled=lockRush||f(rush,"venue").value==="east";
  f(monitor,"scope").disabled=lockMonitor||!monitor.querySelector('[name="venue"][value="huxiaoming"]').checked;
  numberRows();
  const slots=t?.slots||[],slotSignature=JSON.stringify(slots);$("slot-count").textContent=`${slots.length} 个`;
  if(slotSignature!==lastSlots||!initialized) {
    lastSlots=slotSignature;$("slots").replaceChildren();
    if(!slots.length) {const p=document.createElement("p");p.className="empty";p.textContent="符合条件的场次会显示在这里。";$("slots").append(p);}
    for(const slot of slots) {const row=document.createElement("div");row.className="slot";const info=document.createElement("div"),title=document.createElement("strong"),date=document.createElement("small"),time=document.createElement("span");title.textContent=`${VENUES[slot.venue].name} · ${slot.court}`;date.textContent=slot.date;time.textContent=`${slot.hour}–${String(Number(slot.hour.slice(0,2))+1).padStart(2,"0")}:00`;info.append(title,date);row.append(info,time);$("slots").append(row);}
  }
  const {logs,meta,isArchived}=resolveLogSource(state),signature=JSON.stringify({isArchived,logs});
  $("copy-logs").disabled=!logs.length;
  if(signature!==lastLogs) {lastLogs=signature;const box=$("logs"),follow=box.scrollHeight-box.scrollTop-box.clientHeight<40;box.replaceChildren();
    if(!logs.length) {const p=document.createElement("p");p.className="empty";p.textContent="准备就绪，等待开始。";box.append(p);}
    for(const entry of logs) {const row=document.createElement("div");row.className="log-line";const time=document.createElement("time"),text=document.createElement("span");time.textContent=entry.time;text.textContent=entry.text;row.append(time,text);box.append(row);}if(follow) box.scrollTop=box.scrollHeight;
  }
  $("last-check").textContent=t?.lastCheck?`最近 ${chinaTime(t.lastCheck)}`:isArchived?`上次抢场 ${meta.date}`:t?.mode==="rush"&&t?.logs?.length?"本次抢场":"尚未检查";tickClock();
}
function tickClock() {
  $("clock").textContent=`北京时间 ${chinaTime()}`;$("target-date").textContent=rushTargetDate();
  const t=snapshot?.task;
  if(t?.active&&t.mode==="rush") {const before=t.config.releaseAt>Date.now(),ms=(before?t.config.releaseAt:t.config.deadline)-Date.now(),seconds=Math.max(0,Math.ceil(ms/1000));$("status-detail").textContent=before?`距放场 ${Math.floor(seconds/3600)}:${String(Math.floor(seconds/60)%60).padStart(2,"0")}:${String(seconds%60).padStart(2,"0")}`:`剩余尝试时间 ${seconds} 秒`;}
}
async function refresh() {
  try {const state=await send("GET_STATE");if(!initialized) {apply(state.settings);initialized=true;const stored=await chrome.storage.local.get("uiMode");setMode(stored.uiMode==="rush"?"rush":"monitor");}render(state);}catch(e) {error(e.message);}
}
async function act(type,extra={}) {requestBusy=true;if(snapshot) render(snapshot);error();try {const state=await send(type,extra);render(state);return state;}catch(e){error(e.message);return null;}finally{requestBusy=false;if(snapshot) render(snapshot);}}
function changed(event) {
  if(!initialized) return;
  if(event?.target===f(monitor,"dateText")) useDefaultDates=false;
  const changedMode=event?.currentTarget===rush?"rush":event?.currentTarget===monitor?"monitor":mode;
  const changedConfig=config(changedMode);
  clearPendingSave(changedMode);
  pendingSaves[changedMode]=changedConfig;
  savingTimers[changedMode]=setTimeout(async()=>{
    savingTimers[changedMode]=null;
    pendingSaves[changedMode]=null;
    try{const state=await send("SAVE_SETTINGS",{mode:changedMode,config:changedConfig});error();render(state);}catch(e){error(e.message);}
  },500);
}
for(const form of [monitor,rush]) {form.addEventListener("submit",e=>e.preventDefault());form.addEventListener("input",changed);form.addEventListener("change",changed);}
f(rush,"venue").addEventListener("change",()=>updateCourts());f(rush,"scope").addEventListener("change",()=>updateCourts());
for(const m of ["monitor","rush"]) $("mode-"+m).addEventListener("click",()=>setMode(m));
$("add-time").addEventListener("click",()=>{
  const selects=[...$("time-rows").querySelectorAll("select")];
  if(selects.length>=MAX_RUSH_TIME_SLOTS) return;
  const used=new Set(selects.map(el=>el.value));
  const next=rushTimes.find(time=>!used.has(time));
  if(next) {$("time-rows").append(timeRow(next));numberRows();changed();}
});
$("start").addEventListener("click",()=>{clearPendingSave(mode);act("START",{mode,config:config()});});
$("stop").addEventListener("click",()=>act("STOP"));$("resume").addEventListener("click",()=>act("RESUME"));$("stop-alarm").addEventListener("click",()=>act("STOP_ALARM"));$("stop-alarm-banner").addEventListener("click",()=>act("STOP_ALARM"));$("copy-logs").addEventListener("click",copyLogs);
$("open-venue").addEventListener("click",()=>{
  const venue=mode==="rush"
    ? f(rush,"venue").value
    : (monitor.querySelector('[name="venue"]:checked')?.value||"huxiaoming");
  act("OPEN_VENUE",{venue});
});
$("reset").addEventListener("click",async()=>{const resetMode=mode;clearPendingSave(resetMode);const state=await act("RESET",{mode:resetMode});if(state) {apply(state.settings,resetMode);render(state);}});
window.addEventListener("pagehide",()=>{for(const m of ["monitor","rush"]) flushPendingSave(m);});
chrome.runtime.onMessage.addListener(message=>{if(message.type==="STATE_CHANGED") refresh();});
setInterval(tickClock,1000);setInterval(refresh,3000);refresh();
