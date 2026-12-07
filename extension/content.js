/* Runs in Chrome's isolated world. No page globals, credentials, or API secrets. */
(() => {
  "use strict";
  if(globalThis.__sjtuAgent) return;
  globalThis.__sjtuAgent=true;
  const P=globalThis.SJTU_PROBES, API=globalThis.SJTU_API, docId=crypto.randomUUID();
  let binding=null, highest=0, busy=false,executing=null;
  let noticeCapture=null;
  let lastApiFields=new Map();
  const cache=new Map();
  const orderActions=new Set(["select","open_order","accept","submit","result"]);
  const norm=s=>String(s||"").replace(/\s+/g,"").trim();
  const visible=el=>{const r=el.getBoundingClientRect(),s=getComputedStyle(el);return r.width>4&&r.height>4&&s.visibility!=="hidden"&&s.display!=="none";};
  const all=()=>Array.from(document.querySelectorAll("body *")).filter(visible);
  const args=value=>({...value,geom:P.geometry});
  // Hidden school tabs can heavily throttle DOM timers. Request bounded waits
  // from the extension worker instead; this also rechecks cancellation.
  const sleep=async ms=>{
    const reply=await chrome.runtime.sendMessage({type:"AGENT_WAIT",runId:executing?.runId,commandId:executing?.commandId,documentId:docId,delay:ms});
    if(!reply?.ok||!reply.data?.ok) throw Error("STALE_COMMAND");
  };
  const noticeText=()=>P.notice(args({}));
  const notices=()=>norm(noticeText());
  const noticePatterns=()=>globalThis.SJTU_BOOKING_RULES.noticePatterns;
  const matchNotice=(text,patterns)=>patterns.some(pattern=>text.includes(pattern))?text:"";
  const failure=()=>matchNotice(notices(),noticePatterns().failure);
  const success=()=>matchNotice(notices(),noticePatterns().success);
  const labels=date=>{const [y,m,d]=date.split("-");return [date,`${m}月${d}日`,`${Number(m)}月${Number(d)}日`];};
  function health() {
    const text=norm(document.body?.innerText);
    if(/每日请求超过限制|请求超过限制/.test(text)) return {kind:"daily_limit",message:"学校系统提示每日请求超过限制"};
    if(text.includes("请求过于频繁")) return {kind:"frequent",message:"请求过于频繁，等待一秒后重试"};
    if(/统一身份认证|登录jAccount|校内人员登录/.test(text)) return {kind:"login",message:"请在学校页面完成登录"};
    const captcha=Array.from(document.querySelectorAll(".verifybox,.verify-box,.captcha-popup,.verifybox-top,[class*='captcha-dialog']")).some(visible);
    if(captcha||/拖动滑块|请完成安全验证|请完成验证|向右滑动完成验证/.test(text)) return {kind:"manual",message:"请在学校页面完成人工验证，再点击检查并继续"};
    return {kind:"ready"};
  }
  function guard(message,{deadline=true}={}) {
    if(!binding||binding.id!==message.runId||binding.cancelled||message.documentId!==docId) throw Error("STALE_COMMAND");
    if(deadline&&binding.deadline&&Date.now()>=binding.deadline) throw Error("DEADLINE");
  }
  function click(el,message,point) {
    guard(message);if(!el||!visible(el)) throw Error("目标元素不可见");
    el.dispatchEvent(new MouseEvent("click",{bubbles:true,cancelable:true,view:window,clientX:point?.x||0,clientY:point?.y||0}));
  }
  function button(text,root=document) {
    return Array.from(root.querySelectorAll("button,[role=button],.el-button,.ant-btn")).filter(visible).filter(el=>norm(el.innerText).includes(text)&&!el.disabled&&!/disabled/.test(String(el.className))).at(-1);
  }
  function dialog() {return Array.from(document.querySelectorAll(".el-dialog,[role=dialog],.ant-modal,.van-dialog")).filter(visible).find(el=>/预订须知|预定须知|本人已认真阅读|自愿接受/.test(norm(el.innerText)));}
  function selectionKey(slot) {
    const end=`${String(Number(slot.hour.slice(0,2))+1).padStart(2,"0")}:00`;
    return `${slot.court}|${slot.hour}-${end}`;
  }
  function extractDates(text) {
    const found=new Set();
    for(const [,y,m,d] of text.matchAll(/(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})/g)) {
      found.add(`${y}-${m.padStart(2,"0")}-${d.padStart(2,"0")}`);
    }
    for(const [,m,d] of text.matchAll(/(\d{1,2})月(\d{1,2})日/g)) {
      found.add(`${m.padStart(2,"0")}-${d.padStart(2,"0")}`);
    }
    return Array.from(found);
  }
  function selectedEntries() {
    const entries=new Map();
    // Check a small order-summary container, not the whole body (which contains all court labels).
    for(let el of all().filter(el=>el.children.length===0&&/\d{2}:00-\d{2}:00/.test(norm(el.innerText).replace(/[~～—至]/g,"-")))) {
      for(let depth=0;el&&depth<5;depth++,el=el.parentElement) {
        if(el===document.body||el.tagName==="TABLE") break;
        const text=norm(el.innerText).replace(/[~～—至]/g,"-");
        if(text.length>400) break;
        // Whitespace normalization can join "场地6 19:00" into "场地619:00".
        const courts=new Set();
        for(const [,number] of text.matchAll(/场地(\d+?)(?=\d{2}:00|\D|$)/g)) {
          const court=Number(number);
          if(court>=1&&court<=P.geometry.courtCount) courts.add(court);
        }
        if(courts.size===1) {
          const [court]=courts;
          let dates=extractDates(text);
          if(!dates.length) {
            let parent=el.parentElement;
            for(let up=depth+1;parent&&up<5;up++,parent=parent.parentElement) {
              if(parent===document.body||parent.tagName==="TABLE") break;
              const parentText=norm(parent.innerText).replace(/[~～—至]/g,"-");
              if(parentText.length>400) break;
              const parentCourts=new Set();
              for(const [,number] of parentText.matchAll(/场地(\d+?)(?=\d{2}:00|\D|$)/g)) {
                const courtNum=Number(number);
                if(courtNum>=1&&courtNum<=P.geometry.courtCount) parentCourts.add(courtNum);
              }
              if(parentCourts.size!==1) break;
              dates=extractDates(parentText);
              if(dates.length) break;
            }
          }
          for(const time of text.match(/\d{2}:00-\d{2}:00/g)||[]) {
            const key=`场地${court}|${time}`;
            entries.set(`${key}|${dates.join(",")}`,{key,dates});
          }
          break;
        }
      }
    }
    return Array.from(entries.values());
  }
  function entryMatchesSlot(entry,slot) {
    if(!entry||entry.key!==selectionKey(slot)) return false;
    const expectedIso=String(slot.date||"").trim();
    if(!expectedIso) return true;
    const expectedMd=expectedIso.slice(5,10);
    for(const dateText of entry.dates||[]) {
      if(dateText.length===10) {if(dateText!==expectedIso) return false;}
      else if(dateText!==expectedMd) return false;
    }
    return true;
  }
  const onlySelected=(entries,slot)=>entries.length===1&&entryMatchesSlot(entries[0],slot);
  const selected=slot=>onlySelected(selectedEntries(),slot);
  const selectionConflict=()=>({kind:"manual",message:"订单栏已有其他场次，请清空后点击检查并继续"});
  async function slotTarget(slot,message) {
    const query=args({targetCourt:slot.court,targetHour:slot.hour});
    let cell=P.cell(query);
    if(["available","selected"].includes(cell.state)&&(cell.x<4||cell.x>innerWidth-4||cell.y<4||cell.y>innerHeight-4)) {
      const candidate=all().find(el=>{const r=el.getBoundingClientRect();return r.width>=25&&r.width<=120&&r.height>=20&&r.height<=90&&Math.abs(r.left+r.width/2-cell.x)<2&&Math.abs(r.top+r.height/2-cell.y)<2;});
      candidate?.scrollIntoView({block:"center",inline:"center"});await sleep(80);guard(message);
      cell=P.cell(query);
    }
    const el=["available","selected"].includes(cell.state)?document.elementFromPoint(cell.x,cell.y):null;
    return {cell,el};
  }
  async function clearRejectedSelection(slot,message) {
    const {cell,el}=await slotTarget(slot,message);
    const entries=selectedEntries();
    if(!entries.length) return true;
    const toggle=el?.closest(".inner-seat.selected-seat");
    if(!toggle||!onlySelected(entries,slot)) return false;
    click(toggle,message,cell);
    for(let n=0;n<12;n++) {
      await sleep(100);guard(message);
      const current=selectedEntries();
      if(!current.length) return true;
      if(!onlySelected(current,slot)) return false;
    }
    return false;
  }
  function clearNotices() {for(const el of document.querySelectorAll(".el-message,.ant-message,.van-toast,.toast,[role=alert]")) el.remove();}
  function visibleOrderNotices() {
    const dialogs=document.querySelectorAll('[role="alertdialog"],.el-message-box,.el-notification,.ant-modal-confirm,.ant-notification-notice');
    const text=[...noticeText().split("\n"),...Array.from(dialogs).filter(visible).map(el=>el.innerText)];
    return text.map(value=>value.trim().replace(/\s+/g," ").slice(0,300)).filter(Boolean);
  }
  function stopNoticeCapture() {
    noticeCapture?.observer.disconnect();
    noticeCapture=null;
  }
  function trackOrderNotices(action) {
    if(action==="select"||!orderActions.has(action)) stopNoticeCapture();
    if(!orderActions.has(action)) return;
    if(!noticeCapture) {
      // On a new result document, visible alerts may already be the outcome.
      const baseline=new Set(action==="result"?[]:visibleOrderNotices());
      const seen=new Set();
      const entries=[];
      let count=0;
      const collect=()=>{
        if(count>=12) return;
        const current=visibleOrderNotices();
        for(const text of baseline) if(!current.includes(text)) baseline.delete(text);
        for(const text of current) {
          if(baseline.has(text)||seen.has(text)) continue;
          seen.add(text);
          entries.push({action:noticeCapture.action,text});
          if(++count>=12) break;
        }
      };
      const observer=new MutationObserver(collect);
      noticeCapture={action,observer,entries,collect};
      observer.observe(document.body,{subtree:true,childList:true,characterData:true,attributes:true,attributeFilter:["class","style","hidden","role"]});
    }
    noticeCapture.collect();
    noticeCapture.action=action;
  }
  function withOrderNotices(response) {
    if(!noticeCapture) return response;
    noticeCapture.collect();
    // Keep the bounded list on the page so a restarted worker can read it again.
    const orderNotices=[...noticeCapture.entries];
    return orderNotices.length?{...response,orderNotices}:response;
  }
  async function selectDate(date,message) {
    const wanted=labels(date).map(norm);
    const candidates=all().filter(el=>wanted.some(l=>norm(el.innerText).includes(l))).sort((a,b)=>norm(a.innerText).length-norm(b.innerText).length);
    const target=candidates.find(el=>norm(el.innerText).length<80);
    if(!target) return false;
    click(target,message);await sleep(900);guard(message);return true;
  }
  async function perform(m) {
    guard(m,{deadline:m.action!=="result"&&m.action!=="api_verify_order"});
    trackOrderNotices(m.action);
    const h=health();
    if(m.action==="prepare") {
      if(h.kind==="login") {const target=all().find(el=>norm(el.innerText)==="校内人员登录");if(target) click(target,m);return h;}
      if(h.kind!=="ready") return h;
      return globalThis.SJTU_ROUTE.matches(location.href,m.venueId)?{kind:"ready"}:{kind:"wrong_venue",clicked:false};
    }
    if(m.action==="result") {
      const end=Date.now()+Math.max(0,Math.min(3100,m.timeout??3100));
      do {
        guard(m,{deadline:false});const bad=failure(),good=success();
        if(bad) return {kind:"failure",message:bad};
        if(good) return {kind:"success",message:good};
        if(health().kind==="manual") return {kind:"manual",message:health().message};
        await sleep(120);
      }while(Date.now()<end);
      return {kind:"unknown",message:"提交后没有看到明确成功或失败提示，请核对学校订单"};
    }
    if(m.action==="api_verify_order") return await API.verifyAndOpenOrder(m.orderId,{venueId:m.apiVenueId,targetDate:m.targetDate,scheduleTime:m.scheduleTime,fieldName:m.fieldName,fieldId:m.fieldId},{wait:sleep});
    if(h.kind!=="ready") return (m.action==="submit"||m.action==="api_submit")?{...h,clicked:false}:h;
    // Home recommendations contain both venue names. Only the appointment
    // route and its exact venue ID authorize scanning or booking actions.
    if(!globalThis.SJTU_ROUTE.matches(location.href,m.venueId)) return {kind:"wrong_venue",clicked:false};
    if(m.action==="api_warmup") return await API.warmup(m.venueId);
    if(m.action==="api_check_user") return await API.checkUser();
    if(m.action==="api_dates") return await API.findDateId(m.venueId,m.motionTypeId,m.today,m.targetDate);
    if(m.action==="api_grid") {
      const res=await API.queryCandidates(m.motionTypeId,m.targetDate,m.apiVenueId,m.dateId,m.times,m.courts);
      if(res.kind!=="ready") return res;
      lastApiFields=new Map(res.fields.map(field=>[String(field.fieldId),field]));
      return {kind:"ready",fieldCount:res.fieldCount,candidates:res.candidates};
    }
    if(m.action==="api_submit") {
      if(binding.submitted) return {kind:"unknown",clicked:false,message:"当前页面已执行过提交，不重复操作"};
      const field=lastApiFields.get(String(m.fieldId));
      const hour=Number(String(m.slot.hour).slice(0,2));
      if(!field||!API.slotAvailable(field,hour)) return {kind:"unavailable",clicked:false,message:"目标场次当前不可用"};
      const spaces=API.buildSpaces(field,hour);
      const payload=API.buildOrderPayload(m.apiVenueId,m.motionType,m.targetDate,spaces);
      const permit=await chrome.runtime.sendMessage({type:"AUTHORIZE_SUBMIT",runId:m.runId,commandId:m.commandId,documentId:docId});
      guard(m);if(!permit?.ok||!permit.data?.ok) throw Error("STALE_COMMAND");
      binding.submitted=true;
      const res=await API.confirmOrder(payload);
      if(res.kind!=="ready") {
        if(["login","daily_limit","frequent"].includes(res.kind)) binding.submitted=false;
        return {...res,clicked:res.kind!=="login"};
      }
      if(res.responseKind!=="success"&&res.responseKind!=="unknown") binding.submitted=false;
      return {...res,clicked:true};
    }
    if(m.action==="dates") return {kind:"ready",...P.dates(args({labels:labels(m.date).map(norm),readyCount:globalThis.SJTU_BOOKING_RULES.dateTabReadyCount}))};
    if(m.action==="scan") {
      if(!await selectDate(m.date,m)) return {kind:"not_open",message:`${m.date} 尚未出现在日期条`};
      const state=health();if(state.kind!=="ready") return state;
      const result=P.scan(args({targetHours:Array.from({length:m.end-m.start},(_,i)=>`${String(m.start+i).padStart(2,"0")}:00`)}));
      return result.error?{kind:"loading",message:result.error}:{kind:"ready",slots:result.slots};
    }
    if(m.action==="date") return await selectDate(m.date,m)?{kind:"ready"}:{kind:"not_open"};
    if(m.action==="grid") return {kind:"ready",...P.grid(args({targetHour:m.hour}))};
    if(m.action==="select") {
      binding.submitted=false;
      clearNotices();P.scroll(args({targetHour:m.slot.hour}));await sleep(100);guard(m);
      const entries=selectedEntries();
      const rejected=binding.deadline?binding.rejectedSlot:null;
      if(rejected&&onlySelected(entries,rejected)) {
        if(!await clearRejectedSelection(rejected,m)) return selectionConflict();
      }else if(onlySelected(entries,m.slot)) {
        binding.rejectedSlot=null;return {kind:"selected"};
      }else if(entries.length) return selectionConflict();
      binding.rejectedSlot=null;

      const {cell,el}=await slotTarget(m.slot,m);
      if(!["available","selected"].includes(cell.state)) return {kind:"unavailable",message:cell.reason};
      if(!el) return {kind:"loading",message:"目标格子不在可点击区域"};
      if(selectedEntries().length) return selectionConflict();
      click(el,m,cell);
      for(let n=0;n<12;n++) {
        await sleep(100);guard(m);
        if(selected(m.slot)) return {kind:"selected"};
        const bad=failure();if(bad) return {kind:"failure",message:bad};
      }
      return {kind:"unavailable",message:"点击后未能在订单栏确认目标场次"};
    }
    if(m.action==="open_order") {
      if(!selected(m.slot)) return {kind:"unavailable",message:"订单栏与目标场次不一致"};
      if(!dialog()) {const el=button("立即下单");if(!el) return {kind:"loading",message:"等待立即下单按钮"};click(el,m);await sleep(180);}
      return failure()?{kind:"failure",message:failure()}:health();
    }
    if(m.action==="accept") {
      for(let n=0;n<20;n++) {
        guard(m);const box=dialog();
        if(box) {
          const input=box.querySelector('input[type="checkbox"]');
          const checked=input?.checked||Array.from(box.querySelectorAll('.is-checked,[aria-checked="true"]')).some(visible);
          if(checked) return {kind:"accepted"};
          const label=Array.from(box.querySelectorAll("label")).find(el=>visible(el)&&/本人已认真阅读|自愿接受|同意/.test(norm(el.innerText)));
          const target=label||input||Array.from(box.querySelectorAll(".el-checkbox,.ant-checkbox-wrapper")).find(visible);
          if(target) {if(visible(target)) click(target,m);else {guard(m);target.click();}}
        }
        await sleep(100);
      }
      return {kind:"manual",message:"未能确认预订须知已勾选，请检查学校页面"};
    }
    if(m.action==="submit") {
      if(binding.submitted) return {kind:"unknown",clicked:false,message:"当前页面已执行过提交，不重复操作"};
      if(!selected(m.slot)) return {kind:"unavailable",clicked:false,message:"提交前目标场次校验失败"};
      const box=dialog(),input=box?.querySelector('input[type="checkbox"]');
      if(!box||!(input?.checked||Array.from(box.querySelectorAll('.is-checked,[aria-checked="true"]')).some(visible))) return {kind:"manual",clicked:false,message:"请核对预订须知"};
      const target=button("提交订单",box);if(!target) return {kind:"manual",clicked:false,message:"未找到可用的提交订单按钮"};
      // Obtain fresh authorization immediately before the irreversible click.
      const permit=await chrome.runtime.sendMessage({type:"AUTHORIZE_SUBMIT",runId:m.runId,commandId:m.commandId,documentId:docId});
      guard(m);if(!permit?.ok||!permit.data?.ok) throw Error("STALE_COMMAND");
      binding.submitted=true;click(target,m);
      return {kind:"submitted",clicked:true};
    }
    throw Error("未知页面操作");
  }
  chrome.runtime.onMessage.addListener((m,sender,respond)=>{
    if(sender.id!==chrome.runtime.id||sender.tab) return;
    if(m.type==="AGENT_HELLO") {respond({ok:true,documentId:docId,url:location.href,health:health()});return;}
    if(m.type==="AGENT_CANCEL") {if(binding?.id===m.runId) {binding.cancelled=true;stopNoticeCapture();}respond({ok:true});return;}
    if(m.type==="AGENT_BIND") {
      if(binding?.id!==m.runId) {stopNoticeCapture();lastApiFields.clear();binding={id:m.runId,deadline:m.deadline,cancelled:false,submitted:false};highest=0;cache.clear();}
      respond({ok:true,documentId:docId});return;
    }
    if(m.type!=="AGENT_COMMAND") return;
    if(cache.has(m.commandId)) {respond(cache.get(m.commandId));return;}
    if(m.documentId!==docId||m.runId!==binding?.id||binding?.cancelled||m.seq<=highest||busy) {respond({ok:false,error:"STALE_COMMAND",documentId:docId});return;}
    highest=m.seq;busy=true;executing=m;
    perform(m).then(result=>{
      if(binding?.id===m.runId&&result.kind==="failure"&&(m.action==="result"||m.action==="open_order")) binding.rejectedSlot=m.slot;
      const response=withOrderNotices({ok:true,documentId:docId,...result});cache.set(m.commandId,response);
      if(cache.size>64) cache.delete(cache.keys().next().value);respond(response);
    }).catch(e=>respond(withOrderNotices({ok:false,error:e.message,documentId:docId}))).finally(()=>{busy=false;});return true;
  });
  const announce=()=>chrome.runtime.sendMessage({type:"AGENT_READY",documentId:docId}).catch(()=>{});
  addEventListener("hashchange",announce);
  addEventListener("popstate",announce);
  announce();
})();
