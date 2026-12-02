import { choiceField } from "./choice.js";
import {
  cloudDialog, quotaCard,
} from "./account.js";
import {
  XB_CHAT, clearAccountView, projectFolderPanel, xbAfter, xbLeaveItem, xiaoboPage,
} from "./chat.js";
import {
  $, D, LIVE, S, TODAY, active, addClose, addView, api, byN, calendarPage, commandView,
  dialogCancel, drafts, esc, failWhy, failing, live, load, openPrompt, pendingFor, putHTML,
  refreshTimer, renderDialog, reportClientError, toast, windowsFrame,
} from "./core.js";
import {
  closeItem, itemInfoModal, itemView, linkify, openItem, sessionControl, xbAv,
} from "./detail.js";
import {
  allPage, blockedAI, closeWaiting, contextTitle, doingList, healthDot, healthPanel, inboxPage, toggleSuggestions,
  isWorking, listNav, listPerspective, moveView, needCount, needsYou, offHoursBar, outageCard,
  projectTopMenu, runLine, searchPage, unreadCount,
} from "./items.js";
import {
  memPage,
} from "./memory.js";
import {
  brandIcon, guideFor, loginGatePage, newsClose, newsView, obView,
} from "./onboarding.js";
import {
  aiAccessPill, bugClose, bugView, closeAiDialog, feedbackMailto, permCard, providerDialog, setupCard, sourceDialog, subDialog,
  sysPage,
} from "./settings.js";

/* ---------- frame ---------- */
const wide = () => window.innerWidth >= 1020;
const ICON={calendar:'<rect x="2" y="3.5" width="12" height="10.5" rx="2"/><path d="M5 2v3m6-3v3M2 7h12"/>',
  today:'<circle cx="8" cy="8" r="5.8"/><path d="M8 4.8V8l2.2 1.4"/>',
  new:'<path d="M8 2.5v7M5 6.5l3 3 3-3"/><path d="M2.5 10v2.5a1 1 0 001 1h9a1 1 0 001-1V10"/>',
  inbox:'<path d="M2.5 9.5l1.6-5.2A1.5 1.5 0 015.5 3.2h5a1.5 1.5 0 011.4 1.1l1.6 5.2v3a1 1 0 01-1 1h-9a1 1 0 01-1-1z"/><path d="M2.5 9.5h3l1 1.5h3l1-1.5h3"/>',
  todo:'<circle cx="8" cy="8" r="5.8"/><path d="M5.6 8.2l1.7 1.7 3.2-3.4"/>',
  doing:'<circle cx="8" cy="8" r="5.8"/><path d="M8 4.8V8l2.2 1.4"/>',
  done:'<rect x="2.5" y="3" width="11" height="3" rx="1"/><path d="M3.5 6v6a1 1 0 001 1h7a1 1 0 001-1V6M6.5 9h3"/>',
  all:'<path d="M5.5 4.5h8M5.5 8h8M5.5 11.5h8"/><circle cx="2.8" cy="4.5" r=".6"/><circle cx="2.8" cy="8" r=".6"/><circle cx="2.8" cy="11.5" r=".6"/>',
  mem:'<path d="M8 3.2c-2.6 0-4.5 1.8-4.5 4.1 0 1.4.7 2.6 1.9 3.3V13h5.2v-2.4c1.2-.7 1.9-1.9 1.9-3.3 0-2.3-1.9-4.1-4.5-4.1z"/><path d="M6.4 13h3.2"/>',
  sys:'<circle cx="8" cy="8" r="2.1"/><path d="M8 1.8v1.6M8 12.6v1.6M1.8 8h1.6M12.6 8h1.6M3.6 3.6l1.1 1.1M11.3 11.3l1.1 1.1M3.6 12.4l1.1-1.1M11.3 4.7l1.1-1.1"/>'};
function engineTag(s){ const e=s.engine||""; const lbl=s.driver||({gpt:"Codex",claude:"Claude",gemini:"Gemini"})[e]||"AI"; return `<span class="eng ${e}">${brandIcon(e||lbl,14)}<span>${esc(lbl)}</span></span>`; }
/* every AI conversation replying right now: which app, what it is about, which item it is for */
const replyingNow = s => s.local?(s.working??s.status==="open"):s.status==="open";
function sessCard(s){
  const it=s.n&&byN(s.n), working=replyingNow(s);
  const about=s.local?(s.doing||""):String(s.step||"").replace(/^\d\/4\s*/,"")+(s.minutes!=null?`，已 ${s.minutes} 分钟`:"");
  const name=s.local?s.title:(it?it.title:s.title);
  const task=it?`<div class="task"><span class="k">事项</span><button onclick="openItem(${it.n})" title="打开这件事">#${it.n} ${esc(it.title)}</button></div>`
    :s.local?`<div class="task">${localBindControl(s)}</div>`:"";
  return `<div class="scard">
    <div class="top">${engineTag(s)}<span class="state ${working?"on":""}">${working?"回复中":""}</span>${sessionControl(s,"open","打开")}</div>
    <div class="name" title="${esc(name)}">${esc(name)}</div>${about?`<div class="doing" title="${esc(about)}">${esc(about)}</div>`:""}${task}</div>`;
}
/* 小清平时是活的（左上角、对话页的大头像、最新一条回复旁边都是它）：
   - 歇着：在几种待机姿势里换（呼吸眨眼、东张西望、扫一圈、转眼珠、打坐），每 15–30 秒换一种；夜里多打坐
   - 小动作：每 5–12 秒随机来一下（眨眼、果冻晃、害羞、星星眼、翻滚、好奇……），播完回到歇着的姿势，不连着重复
   - 跟着你：鼠标移到它身上它好奇地看你，点它兴奋一下；你在输入框打字它在旁边看着；两分钟没动静它犯困，你一回来它挥手
   - 跟着事：来了新事惊讶一下，有东西等你验收星星眼，回话办成了开心、没回上来哎呀；在干活时是思考的样子
   不管系统开没开「减少动态效果」都照常动；窗口在后台时不排小动作 */
/* 小清 24 小时日常时间节点映射（折角蓝便签全天陪伴）：清晨早安 / 上午专注 / 午间充电 / 下午续航 / 傍晚收尾 / 深夜晚安 */
function xbTimeMood(h=new Date().getHours()){
  if(h>=6&&h<9) return "morning";
  if(h>=9&&h<12) return "focus";
  if(h>=12&&h<14) return "noon";
  if(h>=14&&h<18) return "afternoon";
  if(h>=18&&h<22) return "evening";
  return "night";
}
const XB_REST=["idle","idle","sideeye","scan","orbit","zen"];
const XB_MOVES={wink:2400,jelly:3000,shy:3600,starry:3000,roll:3600,curious:3200,surprised:2400,excited:2800,happy:2800,hello:3400};
const XB_LIFE={rest:xbTimeMood(),act:"",until:0,last:"",seen:Date.now(),asleep:false};
const xbNight=()=>{ const h=new Date().getHours(); return h>=22||h<6; };
function xbMood(){
  if(XB_CHAT.thinking) return "thinking";
  if(XB_LIFE.act&&Date.now()<XB_LIFE.until) return XB_LIFE.act;
  return XB_LIFE.asleep?"sleepy":XB_LIFE.rest;
}
const xbLive=(cls="")=>{ const m=xbMood(); return `<img class="xb-live ${cls}" data-mood="${m}" src="/xiaobo/${m}.svg" alt="" aria-hidden="true">`; };
function xbPaint(){
  if(typeof document==="undefined"||!document.querySelectorAll) return;
  const m=xbMood();
  document.querySelectorAll("img.xb-live").forEach(el=>{ if(el.dataset.mood===m) return;
    el.dataset.mood=m; el.src=`/xiaobo/${m}.svg`; });
}
function xbAct(mood,ms){
  ms=ms||XB_MOVES[mood]||3000;
  XB_LIFE.act=XB_LIFE.last=mood; XB_LIFE.until=Date.now()+ms; xbPaint();
  clearTimeout(xbAct.h); xbAct.h=setTimeout(()=>{ XB_LIFE.act=""; xbPaint(); },ms+30);
}
function xbReact(mood){   // something happened: wake up if dozing, and show it
  XB_LIFE.seen=Date.now();
  if(XB_LIFE.asleep){ XB_LIFE.asleep=false; if(mood!=="oops") mood="hello"; }
  if(!XB_CHAT.thinking) xbAct(mood);
}
function xbLifeStart(){
  if(xbLifeStart.on||typeof document==="undefined"||!document.addEventListener) return; xbLifeStart.on=true;
  const move=()=>{ setTimeout(()=>{   // calm micro-motion every 24–40s so SMIL loops finish smoothly
      const busy=document.hidden||XB_CHAT.thinking||XB_LIFE.asleep||(XB_LIFE.act&&Date.now()<XB_LIFE.until);
      if(!busy){ const pool=Object.keys(XB_MOVES).filter(m=>m!==XB_LIFE.last&&m!=="hello"&&m!=="happy"); xbAct(pool[Math.floor(Math.random()*pool.length)]); }
      move(); },24000+Math.random()*16000); };
  const rest=()=>{ setTimeout(()=>{   // follow 24h time-of-day rhythm without thrashing
      const tm=xbTimeMood();
      const base=xbNight()?["night","night","zen","sleepy"]:[tm,tm,tm,...XB_REST];
      const pool=base.filter(m=>m!==XB_LIFE.rest);
      XB_LIFE.rest=pool[Math.floor(Math.random()*pool.length)]||tm; xbPaint(); rest(); },55000+Math.random()*35000); };
  move(); rest();
  setInterval(()=>{ if(!XB_LIFE.asleep&&!XB_CHAT.thinking&&Date.now()-XB_LIFE.seen>120000){ XB_LIFE.asleep=true; xbPaint(); } },10000);   // nobody around: it dozes
  const back=()=>{ const was=XB_LIFE.asleep; XB_LIFE.seen=Date.now(); if(was){ XB_LIFE.asleep=false; xbAct("hello"); } };
  let t=0; const seen=()=>{ const n=Date.now(); if(n-t>1500){ t=n; back(); } };
  document.addEventListener("mousemove",seen,{passive:true}); document.addEventListener("keydown",back); document.addEventListener("visibilitychange",()=>{ if(!document.hidden) back(); });
  if(new Date().getHours()>=6&&new Date().getHours()<11) setTimeout(()=>xbAct("morning"),900);   // good morning
}
xbLifeStart();
const brandFace=()=>xbLive("brand-xb");
function perspectiveNav(){
  const view=listPerspective();
  return `<div class="side-perspectives" role="group" aria-label="事项视角"><button class="${S.view==="all"&&view==="project"?"on":""}" aria-pressed="${S.view==="all"&&view==="project"}" onclick="pickPerspective('project')">按项目</button><button class="${S.view==="all"&&view==="people"?"on":""}" aria-pressed="${S.view==="all"&&view==="people"}" onclick="pickPerspective('people')">按联系人</button></div>`;
}
function sideHTML(){
  const v=D.items.filter(live), todo=v.filter(needsYou).length, doing=v.filter(i=>(active(i)&&!blockedAI(i))||isWorking(i)).length, unread=unreadCount();
  const nav=[["all","事项",needCount(),"hot"],["calendar","日程",0,""],["inbox","消息",0,""],null,["mem","记忆",((D.memory||{}).updates||[]).length+(D.memory?.profile?.draft&&!D.memory.profile.text?1:0),"need"],["sys","设置",0,""]];
  const w=D.worker||{}, run=LIVE?(Array.isArray(D.running)?D.running:[]):doingList().map(d=>({...d,engine:"gpt",driver:"Codex",job:"demo",can_open:false,status:"open"}));
  // only 小清's own work counts (its jobs: items, plans, memory tidy…, and its chat reply); other AIs on this machine
  // are listed below for binding to an item, never counted. Finished conversations leave the list; they stay on their item.
  const now=run.filter(replyingNow), others=LIVE?(D.local_sessions||[]).filter(replyingNow):[], replying=now.length+(XB_CHAT.thinking?1:0);
  const idle=w.last&&w.last.n?`<button class="l" onclick="openItem(${w.last.n})">上一件 #${w.last.n} ${esc(w.last.outcome||"")}</button>`:`<div class="l">收到新事项后将自动开始</div>`;
  const upd=(D.system||{}).update||{};
  const updBtn=upd.newer&&upd.can?`<button class="pill red" style="margin-left:auto;border:0;cursor:pointer" onclick="S.setTab='update';go('sys')" title="有新版本 ${esc(upd.latest)}">更新</button>`:"";
  const aiOpen=!!(S.aiOpen||S.bindKey);
  const aiSvg=`<svg class="ai-wave" viewBox="0 0 36 16" aria-hidden="true"><path class="track" d="M1 9 L10 9 L13 5 L16 13 L19 3 L22 13 L25 9 L35 9"/><path class="pulse" pathLength="60" d="M1 9 L10 9 L13 5 L16 13 L19 3 L22 13 L25 9 L35 9"/></svg>`;
  const rs=((D.settings||{}).run||{}).state||{}, off=((D.system||{}).listener||"运行中")!=="运行中";
  const stCls=off?"off":rs.on?"on":rs.urgent?"amber":"off";
  const afterHours=["after_hours","owner"].includes(rs.why);
  const stText=off?"后台已暂停":afterHours?(rs.why==="owner"?"下班时间":"已下班"):replying?`AI 回复中 · ${replying}`:rs.on?"运行中":(rs.text||"AI 空闲");
  const stIcon=replying?aiSvg:`<span class="ai-dot ${stCls}" aria-hidden="true"></span>`;
  const xbOn=S.view==="xiaobo"&&!S.q;
  const appBrand=`<button type="button" class="app-brand" onclick="openListHome()" title="超级清单 · Hyper List"><svg class="app-brand-ic" viewBox="0 0 120 120" fill="none" aria-hidden="true"><defs><clipPath id="hl-sb-c"><rect x="4" y="4" width="112" height="112" rx="26"/></clipPath><linearGradient id="hl-sb-bg" x1="0" y1="0" x2="120" y2="120" gradientUnits="userSpaceOnUse"><stop offset="0%" stop-color="#ffffff"/><stop offset="100%" stop-color="#f1f5fc"/></linearGradient><linearGradient id="hl-sb-b" x1="16%" y1="10%" x2="86%" y2="92%"><stop offset="0%" stop-color="#3CA6FF"/><stop offset="48%" stop-color="#1676FF"/><stop offset="100%" stop-color="#0B50DE"/></linearGradient><linearGradient id="hl-sb-f" x1="0%" y1="100%" x2="100%" y2="0%"><stop offset="0%" stop-color="#8CE0FF"/><stop offset="100%" stop-color="#4CB8FF"/></linearGradient></defs><g clip-path="url(#hl-sb-c)"><rect x="4" y="4" width="112" height="112" rx="26" fill="url(#hl-sb-bg)"/><g transform="rotate(10 60 76)"><path d="M24 44C24 33 32 25 43 25H76L102 51V126H24V44Z" fill="url(#hl-sb-b)"/><path d="M76 44C76 48 79 51 83 51H102V55H81C75.5 55 72 51.5 72 46V25H76V44Z" fill="#083EA8" opacity="0.16"/><path d="M76 25V44C76 48 79 51 83 51H102L76 25Z" fill="url(#hl-sb-f)"/><rect x="44" y="59" width="8.5" height="23" rx="4.25" fill="#ffffff"/><rect x="64" y="62.5" width="8.5" height="18.5" rx="4.25" fill="#ffffff"/></g></g><rect x="4.75" y="4.75" width="110.5" height="110.5" rx="25.25" stroke="currentColor" stroke-opacity="0.10" stroke-width="1.5"/></svg><span class="app-brand-tx"><span class="app-brand-cn">超级清单</span><span class="app-brand-en">Hyper List</span></span></button>`;
  return appBrand+`<div class="side-scroll">`+nav.map(x=>x?(x[0]==="all"?perspectiveNav()+listNav():`<button class="nav ${(NAV_OF[S.view]||S.view)===x[0]&&!S.q&&(x[0]!=="all"||(!S.listContext&&!S.listDirectory))?"on":""}" onclick="${x[0]==="all"?"openListHome()":`go('${x[0]}')`}">${x[0]==="xiaobo"?(XB_CHAT.thinking?xbAv("thinking","nav-face"):`<span class="xb-face nav-face" aria-hidden="true"></span>`):`<svg viewBox="0 0 16 16" aria-hidden="true">${ICON[x[0]]}</svg>`}${x[1]}${x[0]==="xiaobo"&&XB_CHAT.thinking?`<span class="c">思考中</span>`:""}${x[2]?`<span class="c ${x[3]}">${x[2]}</span>`:""}</button>`):`<div class="sep"></div>`).join("")+
    `</div>`+
    `<div class="aicard ${replying?"busy":""} ${aiOpen?"open":""}"><div class="xb-dock ${xbOn?"on":""}"><button class="brand-hit ${xbOn?"on":""}" onmouseenter="if(!XB_LIFE.act)xbReact('curious')" onclick="xbReact('excited');go('xiaobo')" title="和小清聊天 · ${esc(rs.detail||stText)}">${brandFace()}<span class="xb-dock-tx"><span class="xb-dock-top"><span class="brand-name">小清</span>${XB_CHAT.thinking?`<span class="brand-st">思考中</span>`:""}</span><span class="xb-dock-sub">${stIcon}<span class="ai-lbl">${esc(stText)}</span></span></span></button>${updBtn}<button class="xb-dock-pop" onclick="event.stopPropagation();S.aiOpen=!S.aiOpen;render()" aria-expanded="${aiOpen}" title="查看运行状态与正在回复的 AI">${aiOpen?"↓":"↑"}</button></div><div class="ai-pop" role="dialog" aria-label="AI 运行状态"><div class="ai-pop-h"><b>${replying?`AI 正在回复（${replying}）`:"小清运行状态"}</b><button class="btn ghost" style="height:22px;padding:0 6px;font-size:12.5px" onclick="S.aiOpen=false;S.bindKey=null;render()">收起</button></div><div class="ai-pop-b"><p class="runtime-detail">${esc(rs.detail||rs.text||stText)}${rs.when?` · ${esc(rs.when)}恢复`:""}</p><button class="btn ghost" onclick="S.aiOpen=false;S.setTab='run';go('sys')">调整运行时段</button>${replying?(XB_CHAT.thinking?`<div class="l">小清对话正在回复</div>`:"")+now.map(sessCard).join(""):idle}${others.length?`<div class="l">本机其他 AI 在回复（不计入）</div>${others.map(sessCard).join("")}`:""}${runLine()?`<div class="ai-pop-foot">${runLine()}<button class="btn ghost" onclick="S.aiOpen=false;S.setTab='usage';go('sys')">AI 用量与费用</button></div>`:""}</div></div></div>`;
}
function localBindControl(s){
  if(S.bindKey!==s.key) return `<button data-key="${esc(s.key)}" onclick="S.bindKey=this.dataset.key;render()">关联到事项…</button>`;
  const options=D.items.filter(i=>!i.hidden&&!["完成","取消"].includes(i.status)).map(i=>[i.n,`#${i.n} ${i.title}`]);
  return `${choiceField({id:"bind-item",label:"选择事项",rows:[["","选择事项"],...options]})}<button class="ok" onclick="bindLocal()">确定</button><button class="ok" onclick="S.bindKey=null;render()">取消</button>`;
}
async function bindLocal(){
  const n=Number($("#bind-item")?.value);
  if(!n) return toast("请先选择一个事项");
  return bindTo(S.bindKey,n);
}
async function bindTo(key,n){
  if(!LIVE) return toast("演示模式下暂不支持关联");
  try{ await api("/api/session/associate",{key,n}); S.bindKey=null; await load(); toast(`已关联至 #${n}，可在该事项「AI 会话」中打开`); }
  catch(e){ toast(e.message||"关联失败"); }
}
async function unbind(key){
  if(!LIVE) return toast("演示模式下暂不支持修改");
  try{ await api("/api/session/unbind",{key}); await load(); toast("已解除关联，该对话不再自动绑定到此事项"); }
  catch(e){ toast(e.message||"解除关联失败"); }
}
const PICKUP_NAME={"cindy":"Cindy","claude":"Claude","terminal-claude":"终端 · Claude","terminal-codex":"终端 · Codex","terminal-gemini":"终端 · Gemini"};
/* another app for this one item, this once: the usual choice in 设置 stays as it is */
function appPicker(n){
  const apps=(D.settings||{}).apps||{}, usual=(D.settings||{}).pickup_app, others=Object.keys(PICKUP_NAME).filter(k=>apps[k]&&k!==usual);
  if(S.pickApp!==n) return `<button class="btn ghost" onclick="S.pickApp=${n};render()">切换应用</button>`;
  return `<div class="chips" style="margin:8px 0 0;flex-basis:100%;align-items:center"><span class="hint" style="margin:0 4px 0 0">仅本次生效，不影响默认应用：</span>${others.map(k=>`<button class="chip on" onclick="S.pickApp=null;pickUp(${n},'${k}')">${PICKUP_NAME[k]}</button>`).join("")||'<span class="hint" style="margin:0">本机无其他可用应用</span>'}<button class="chip" onclick="S.pickApp=null;render()">取消</button></div>`;
}
const pickupName = () => PICKUP_NAME[(D.settings||{}).pickup_app]||"Cindy";
async function pickUp(n,app){
  if(!LIVE) return toast("演示模式下暂不支持打开");
  const where=app?PICKUP_NAME[app]:pickupName(), chosen=app||(D.settings||{}).pickup_app;
  try{ const r=await api("/api/session/pickup",app?{n,app}:{n},30000);
    if(r.pickup){ const status={queued:"已排队，等待同步至 Cindy",delivered:"已同步至 Cindy 对话",error:"未收到 Cindy 送达回执，请打开原对话确认"}[r.pickup];
      toast(status+(r.navigation_failed?"；未能打开对话":"")); await load(); return; }
    toast(chosen==="cindy"?"已在 Cindy 中新建会话并关联事项目录，发送首条指令（如「继续」）即可开始":`已在 ${where} 中接管当前事项并同步上下文`); setTimeout(load,5000); }
  catch(e){ toast(e.message||`无法打开 ${where}`); }
}

async function openSession(job,original=false){
  if(!LIVE) return toast("演示模式下暂不支持打开");
  try{ const r=await api("/api/session/open",{job,original},20000);
    if(r.link) window.open(r.link,"_blank","noopener");
    else if(r.transcript) openTranscript(job);
    else toast(r.opened==="claude"?"已在 Claude 中打开该对话":r.opened==="cindy"?"已在 Cindy 中打开该对话":"已打开该对话");
  }catch(e){ toast(e.message||"无法打开该对话"); }
}
/* the built-in GPT's conversation, read in 小清: the task it got, what it said and ran; live while it works */
const TV={job:null,data:null,timer:null,run:false};
async function openTranscript(job,run=false){   // run: only that run's part of the conversation (an item goes on in one, round after round)
  if(!LIVE) return toast("演示模式下暂不支持打开");
  TV.job=job; TV.run=run===true; TV.data=null; drawTranscript();
  await refreshTranscript();
}
async function refreshTranscript(){
  clearTimeout(TV.timer); if(!TV.job) return;
  try{ TV.data=await api("/api/session/transcript",TV.run?{job:TV.job,run:true}:{job:TV.job},15000); }
  catch(e){ TV.data={error:e.message||"无法读取该对话"}; }
  drawTranscript(true);
  if(TV.data&&TV.data.running) TV.timer=setTimeout(refreshTranscript,4000);
}
function closeTranscript(){ clearTimeout(TV.timer); TV.job=null; TV.data=null; $("#viewer").innerHTML=""; }
function drawTranscript(scroll){
  const d=TV.data, box=$("#viewer");
  const body=!d?`<div class="hint">读取中…</div>`:d.error?`<div class="hint">${esc(d.error)}</div>`
    :d.unreadable?`<div class="hint">这一轮的过程在 ${esc(d.app||d.driver||"AI")} 的原对话里，这台电脑上读不到。</div>${d.open_with?`<button class="btn" data-job="${esc(d.job)}" onclick="continueChat(this.dataset.job)">在 ${esc(d.app||"原 AI")} 中打开 ↗</button>`:""}`
    :(d.entries||[]).map(e=>
    e.who==="task"?`<div><div class="tr-at">${esc(e.at)}　任务指令</div><div class="tr-task short" onclick="this.classList.toggle('short')" title="点击展开或收起">${esc(e.text)}</div></div>`
    :e.who==="run"?`<div><div class="tr-at">${esc(e.at)}　执行命令</div><div class="tr-run">${esc(e.text)}</div></div>`
    :e.who==="sys"?`<div class="tr-sys">✓ ${esc(e.at)}　${esc(e.text)}</div>`
    :`<div><div class="tr-at">${esc(e.at)}　${esc(d.driver||"AI")}</div><div class="tr-ai">${linkify(e.text)}</div></div>`).join("")||`<div class="hint">暂无内容</div>`;
  const foot=!d||d.error?"":d.running?`<span>当前轮次执行中，每 4 秒自动刷新。如需补充要求，关闭后在事项下方输入框发送即可。</span>`
    :`<span>本轮执行已完成。如需手动接管，可在 ${esc(pickupName())} 中继续，系统会自动同步上下文。</span>${d.n?`<button class="btn pri" onclick="closeTranscript();pickUp(${d.n})">在 ${esc(pickupName())} 中继续</button>`:""}`;
  const old=box.querySelector(".mb"), atEnd=!old||old.scrollTop+old.clientHeight>=old.scrollHeight-40;
  box.innerHTML=`<div class="modal" onclick="if(event.target===this)closeTranscript()"><div class="box" role="dialog" aria-modal="true" aria-label="AI 对话">
    <div class="mh">${engineTag(d||{})}<b>${d&&d.n?`#${d.n} `:""}${esc(d&&d.title||"这段对话")}</b>${d&&d.running?'<span class="pill blue"><span class="live"></span>回复中</span>':""}<button class="d-close" aria-label="关闭" onclick="closeTranscript()">×</button></div>
    <div class="mb">${body}</div><div class="mf">${foot}</div></div></div>`;
  const mb=box.querySelector(".mb"); if(mb&&(scroll&&atEnd||!old)) mb.scrollTop=mb.scrollHeight;
}
function go(view){ if(view==="xiaobo"){ xbLeaveItem(); XB_CHAT.loaded=false; S.item=null; } S.view=view; S.q=""; $("#q").value=""; $("#search-box")?.classList?.remove("has-q"); S.inline=null; S.openMsg=null; if(!wide()) S.item=null; render(); document.querySelector(".main").scrollTop=0; }
const NAV_OF={};   // pages that are reached from another one
const TITLES={calendar:"日程",inbox:"消息",all:"事项",xiaobo:"小清",mem:"记忆",sys:"设置"};
function searchKey(e){ if(e.key==="Escape"){ e.target.value=""; S.q=""; $("#search-box")?.classList?.remove("has-q"); e.target.blur(); render(); } }
/* 开发模式: steps the AI is waiting on you for, shown above every page */
function approvalView(){
  const list=(D&&D.approvals)||[];
  if(!list.length) return "";
  return `<div class="sec-h">待审批操作<span class="n">${list.length}</span><span class="aside">开发模式：AI 停在这一步</span></div><div class="list">${list.map(a=>`<div class="set-row"><div style="min-width:0">
    <div class="k">${a.n?`#${a.n} `:""}${esc(a.tool||"")}${a.why?`　<span class="hint" style="margin:0;font-weight:400">${esc(a.why)}</span>`:""}</div>
    <pre style="white-space:pre-wrap;word-break:break-all;margin:6px 0 0">${esc(a.what||"")}</pre></div>
    <div class="ctl"><button class="btn pri" onclick="decide('${a.id}',true)">批准</button><button class="btn" onclick="decide('${a.id}',false)">拒绝</button></div></div>`).join("")}</div>`;
}
async function decide(id, allow){
  let note="";
  if(!allow){
    const input=await openPrompt({title:"拒绝该操作",body:"可选填拒绝原因，帮助 AI 调整后续方案。",placeholder:"请填写拒绝原因（选填）",confirmText:"确认拒绝",danger:true});
    if(input===null) return;
    note=input.trim();
  }
  D.approvals=(D.approvals||[]).filter(a=>a.id!==id); render();
  try{ await api("/api/approval",{id,allow,note}); toast(allow?"已批准，AI 将继续执行":"已拒绝，AI 将调整方案或暂停等待"); }catch(e){ toast(e.message||"提交失败"); }
  load();
}
/* refused: this page carries the token of a copy of the service that is gone. The service serves the page with its
   own token, so loading the page again fixes it; at most once a minute, so a real mismatch cannot loop */
function recoverToken(){
  try{ const last=+sessionStorage.getItem("xinxiang-token-reload")||0; if(Date.now()-last<60000) return false;
    sessionStorage.setItem("xinxiang-token-reload",String(Date.now())); }catch{ return false; }
  location.reload(); return true;
}
function failText(){
  if(failWhy==="session") return `窗口需要重新连接。 <button type="button" class="btn" onclick="location.reload()">重新连接</button>`;
  const message=failWhy==="timeout"?"清单刷新超时。":failWhy==="response"?"清单暂时读取失败。":"暂时连不上这台电脑上的超级清单。";
  return `${message}${D?.gate?.allowed?"当前显示上次的清单。":""} <button type="button" class="btn" onclick="load()">重试</button>`;
}
/* parts of the page that could not be read this time: the rest still works, and these say why */
function brokenText(){
  const b=(D&&D.broken)||{}, keys=Object.keys(b); if(!keys.length) return "";
  return `以下 ${keys.length} 项数据加载失败：${keys.slice(0,3).map(k=>`${esc(k)}（${esc(b[k])}）`).join("；")}${keys.length>3?" 等":""}。其余功能可正常使用，详情请查看 logs/listen.log。`;
}
function demoBar(){ if(LIVE) return failing ? failText() : brokenText(); if(!D.demo) return ""; return `演示模式：基于真实事项快照（${esc(D.generated_at)} 只读），所有操作仅在本地模拟。演示：<label><input type="checkbox" ${S.blocked?"checked":""} onchange="demoBlock(this.checked)"> 待答复</label><label><input type="checkbox" ${S.working?"checked":""} onchange="demoWork(this.checked)"> 进行中</label>`; }
function demoBlock(on){ const i=byN(44); if(!i) return; if(on){ S.blocked={status:i.status,blocker:i.blocker,tried:i.tried}; Object.assign(i,{status:"卡住",blocker:"缺广告归因的实付和退款，收入 ROI 算不出来。能给一份收入导出吗？",tried:"数据平台查了两次都被限流；搜了飞书文档和群聊，没有收入明细"}); } else if(S.blocked){ Object.assign(i,S.blocked); S.blocked=null; } render(); }
function demoWork(on){ S.working=on; S.step=0; clearInterval(demoWork.h); if(on) demoWork.h=setInterval(()=>{ S.step=(S.step+1)%4; render(); },4000); render(); }
function alignRows(){ /* flat borderless Superlist×Linear rows use natural flex alignment */ }
/* 页面分区各自兜住：一个区出错只影响这个区（主区换成一张说明卡，其他区留空或保持原样），错误报给后台；
   render() 返回这一轮是否全部画好，加载流程据此决定要不要换新版本页面 */
let renderOk=true;
/* 顶栏在窄栏里会折成两行：吸顶的设置菜单、设置页标题按顶栏的实际高度停在它下面 */
function syncTopbarHeight(){
  const tb=document.querySelector(".topbar"), main=document.querySelector(".main");
  const h=tb?.offsetHeight; if(main?.style&&h&&main.style.getPropertyValue?.("--topbar-h")!==h+"px") main.style.setProperty("--topbar-h",h+"px");
}
function region(name,build,fallback=""){
  try{ return build(); }
  catch(e){ renderOk=false; reportClientError(e,"render:"+name); return typeof fallback==="function"?fallback(e):fallback; }
}
const pageErrorCard=()=>`<div class="sum bad" role="alert"><div><b>这一页没显示出来</b><br><span>页面出了点问题，已自动记录。点「重新加载」再试一次；左侧其他页面照常可以打开。</span></div><button class="btn pri" onclick="location.reload()">重新加载</button></div>`;
function render(){
  renderOk=true;
  try{ draw(); }
  catch(e){ renderOk=false; reportClientError(e,"render"); }
  return renderOk;
}
function draw(){
  const authUser=D?.gate?.user||null, locked=LIVE&&(!D||D.gate?.allowed!==true);
  if(LIVE&&S._authUser!==authUser){if(S._authUser!==undefined)clearAccountView();S._authUser=authUser;S.projectMemoryEdit=null;S.pmHistory=null;S.pmSuggestions=false;S.cloudMethods=null;S.usage=null;S.ctxData=null;S.ctxForm=null;}
  if(locked){
    if(!S._locked){clearAccountView();S._locked=true;}
    const app=$("#app");if(app?.dataset)app.dataset.auth="locked";
    const focused=document.activeElement, draft=focused?.dataset?.draft;
    for(const f of document.querySelectorAll("#main [data-draft]"))drafts.set(f.dataset.draft,f.value);
    putHTML("#main",region("login",loginGatePage,pageErrorCard));
    for(const f of document.querySelectorAll("#main [data-draft]")){if(drafts.has(f.dataset.draft))f.value=drafts.get(f.dataset.draft);if(draft===f.dataset.draft)f.focus?.();}
    renderDialog();return;
  }
  S._locked=false;if($("#app")?.dataset)$("#app").dataset.auth="ready";
  const apiSecret=$("#codex-api-key"), typedApiSecret=S.aiDetail==="codex"&&apiSecret?.value;
  const pk=$("#provider-key"), pkDraft=pk?.dataset?.profile?{value:pk.value,profile:pk.dataset.profile,focused:document.activeElement===pk}:null;
  const focused=document.activeElement, focusKey=focused?.dataset?.draft;
  const listFocus=focused?.closest?.(".list-tabs")?focused.getAttribute?.("data-list-split")||focused.id:null;
  const filterScrollLeft=document.querySelector(".list-splits")?.scrollLeft||0;
  const waitingScrollTop=document.querySelector(".waiting-scroll")?.scrollTop||0;
  const contactScroll=document.querySelector(".contact-nav")?.scrollTop||0;
  const contactSelection=focused?.id==="contact-search"?[focused.selectionStart,focused.selectionEnd]:null;
  const projectFocus=focused?.closest?.(".project-menu-wrap")?focused.id:null;
  const navigationKey=focused?.dataset?.navKey, sideTop=document.querySelector(".side-scroll")?.scrollTop||0;
  const vendorInput=S.providerEdit&&focused?.closest?.("#ai-dialog")&&focused.tagName==="INPUT"&&focused.type!=="password"?{id:focused.id,start:focused.selectionStart,end:focused.selectionEnd}:null;
  const selection=focusKey?[focused.selectionStart,focused.selectionEnd]:null;
  for(const field of document.querySelectorAll("#context-tools [data-draft], #main [data-draft], #detail [data-draft], #onboard [data-draft], #adder [data-draft]")) drafts.set(field.dataset.draft,field.value);
  putHTML("#actions",region("actions",commandView));
  for(const b of document.querySelectorAll("[data-n]")) b.disabled=!!pendingFor(Number(b.dataset.n));
  if(!D){ $("#demo").className="demo"; $("#demo").innerHTML=failing?region("demo",demoBar):"读取中…"; return; }
  $("#demo").className=(D.demo||failing||region("demo",brokenText))?"demo":""; $("#demo").innerHTML=region("demo",demoBar);
  if($("#perm")) putHTML("#perm",region("perm",permCard));
  if($("#srcsetup")) putHTML("#srcsetup",region("srcsetup",setupCard));   // a system permission that is off: what it stops, where to switch it on
  if(!S.view) S.view="all";
  if(S.ob===undefined&&D.settings&&(!LIVE||D.gate?.allowed===true)){ const g=guideFor(D.settings,(D.memory||{}).profile); S.ob=LIVE&&g.ob?{step:0,again:!!D.settings.onboarded}:null; S.news=LIVE&&g.news; }   // decided once the settings are read
  if(S.item&&!byN(S.item)) S.item=null;
  if(S.viewingPlan&&S.viewingPlan!==S.item) S.viewingPlan=null;
  if(S.item!==S._lastItem){ S._lastItem=S.item; if(S.item) S.aiOpen=false; }
  const item=S.item&&byN(S.item), split=!!item&&wide(), solo=!!item&&!split;
  if(!item||split&&S.view==="xiaobo") xbLeaveItem();
  const appEl=$("#app");
  appEl.classList.toggle("with-detail",split);
  if(appEl.dataset) { appEl.dataset.view=solo?"detail":S.q&&S.view!=="all"?"search":S.view; if(S.view==="all"&&S.listDirectory&&!S.q&&!solo) appEl.dataset.dir="1"; else delete appEl.dataset.dir; }
  const side=region("side",sideHTML,null); if(side!==null) putHTML("#side",side);   // 侧栏出错时保留上一次的样子
  const contactNav=document.querySelector(".contact-nav");if(contactNav)contactNav.scrollTop=contactScroll;
  if(contactSelection){const input=document.querySelector("#contact-search");input?.focus?.({preventScroll:true});input?.setSelectionRange?.(...contactSelection);}
  const sideScroll=document.querySelector(".side-scroll"); if(sideScroll) sideScroll.scrollTop=sideTop;
  const context=!solo&&!S.q&&S.view==="all"?region("title",contextTitle):"";
  const title=solo?`#${item.n}`:S.q?`搜索：${S.q}`:context||TITLES[S.view];
  const dateTag=!S.q&&!solo&&S.view==="all"&&!context&&/^\d{4}-\d{2}-\d{2}$/.test(TODAY)?`<span class="today-date">${Number(TODAY.slice(5,7))}月${Number(TODAY.slice(8,10))}日</span>`:"";
  putHTML("#ttl",(context?`<button class="title-back" aria-label="返回列表" onclick="backToList()">←</button><span class="context-title" title="${esc(title)}">${esc(title)}</span>`:esc(title))+dateTag);
  const projectChanged=putHTML("#context-tools",solo?"":region("context-tools",projectTopMenu));
  const fb=$("#feedback-link"); if(fb) fb.href=feedbackMailto();
  if(projectFocus&&projectChanged)document.querySelector("#"+projectFocus)?.focus?.({preventScroll:true});
  if(!["all","xiaobo","calendar","inbox","mem","sys"].includes(S.view)) S.view="all";   // 今天、新进来 and the rest became filters of 事项
  const page=S.q&&S.view!=="all"?searchPage:{calendar:calendarPage,inbox:inboxPage,all:allPage,xiaobo:xiaoboPage,mem:memPage,sys:sysPage}[S.view];
  putHTML("#health",region("health",()=>healthDot()+aiAccessPill()));   // 顶部状态区：要本人处理的事，和「AI 访问已开启」的小标记
  putHTML("#duty",region("duty",offHoursBar));
  const scroller=document.querySelector(".main"), where=[S.view,S.setTab,S.item,S.q].join("|"), keepTop=scroller?scroller.scrollTop:0;
  const chatBox=document.querySelector(".xc-scroll"), chatTop=chatBox?.scrollTop||0, chatAtEnd=!!chatBox&&chatBox.scrollHeight-chatBox.scrollTop-chatBox.clientHeight<4;   // 小清页的对话区：整块重画后放回原处
  const notes=[["health-panel",healthPanel],["outage",outageCard],["quota",quotaCard],["approvals",approvalView]].map(([k,f])=>region(k,f)).join("");
  let changed=putHTML("#main",notes+(solo?region("item",()=>`<div class="solo">${itemView(item)}</div>`,pageErrorCard):region("page:"+(S.q&&S.view!=="all"?"search":S.view),page,pageErrorCard)));
  if(navigationKey) [...document.querySelectorAll("[data-nav-key]")].find(e=>e.dataset.navKey===navigationKey)?.focus?.({preventScroll:true});
  const waitingScroll=document.querySelector(".waiting-scroll");if(waitingScroll)waitingScroll.scrollTop=waitingScrollTop;
  const filterRow=document.querySelector(".list-splits"); if(filterRow&&filterScrollLeft) filterRow.scrollLeft=filterScrollLeft;
  const hp=document.querySelector(".health-panel:not(.sugg-panel)"), hb=$("#health");
  if(hp&&hb&&scroller&&hb.getBoundingClientRect&&scroller.getBoundingClientRect){
    const hr=hb.getBoundingClientRect(), mr=scroller.getBoundingClientRect();
    const top=Math.max(54,Math.round(hr.bottom-mr.top+scroller.scrollTop+8));
    const left=Math.max(16,Math.min(Math.round(hr.left-mr.left),Math.max(16,Math.round(mr.width-416))));
    hp.style.top=top+"px"; hp.style.left=left+"px";
  }
  changed=putHTML("#detail",split?region("detail",()=>itemView(item),pageErrorCard):"")||changed;
  if(listFocus) (document.querySelector("#"+listFocus)||document.querySelector(`[data-list-split="${listFocus}"]`))?.focus?.({preventScroll:true});
  const head=$("#detail .d-head"), pane=$("#detail"); if(head&&head.getBoundingClientRect&&pane&&pane.style) pane.style.setProperty("--headh",Math.floor(head.getBoundingClientRect().height)-1+"px");   // tabs stay under the sticky head
  changed=putHTML("#onboard",region("onboard",()=>S.ob?obView():S.news?newsView():""))||changed;
  changed=putHTML("#adder",region("dialog",()=>(S.providerEdit?providerDialog():S.aiDetail?subDialog(S.aiDetail):S.sourceDialog?sourceDialog():S.cloudDlg?cloudDialog():"")
    || (S.logView||S.relView?itemInfoModal():S.folderPanel?projectFolderPanel():S.adding?addView():S.moving?moveView():S.bugging?bugView():"")))||changed;
  syncTopbarHeight();
  if(changed&&scroller&&S._where===where&&scroller.scrollTop!==keepTop) scroller.scrollTop=keepTop;   // a refresh does not move the page
  const chatNow=document.querySelector(".xc-scroll");
  if(chatBox&&chatNow&&chatNow!==chatBox&&S._where===where) chatNow.scrollTop=chatAtEnd?chatNow.scrollHeight:chatTop;   // 原本在底部就继续贴底，翻上去了就留在原处
  S._where=where;
  if(changed) alignRows();
  const freshKey=$("#provider-key");
  if(typedApiSecret&&$("#codex-api-key")) $("#codex-api-key").value=typedApiSecret;
  if(pkDraft&&freshKey&&freshKey.dataset.profile===pkDraft.profile){ freshKey.value=pkDraft.value; if(pkDraft.focused)freshKey.focus({preventScroll:true}); }
  if(vendorInput&&S.providerEdit){
    const input=document.getElementById(vendorInput.id);
    if(input&&input!==focused){ input.focus({preventScroll:true}); input.setSelectionRange(vendorInput.start,vendorInput.end); }
  }
  if(changed||projectChanged){
    for(const field of document.querySelectorAll("#context-tools [data-draft], #main [data-draft], #detail [data-draft], #onboard [data-draft], #adder [data-draft]")){
      if(drafts.has(field.dataset.draft))field.value=drafts.get(field.dataset.draft);
      if(focusKey===field.dataset.draft){
        field.focus({preventScroll:true});
        if(selection&&field.setSelectionRange)field.setSelectionRange(...selection);
      }
    }
    if($("#xbbox")) xbAfter();
  }
}
if(typeof document!=="undefined"&&document.addEventListener){   // 「⋯」 closes on a click elsewhere or Esc
  document.addEventListener("click",e=>{
    if(S.sugg&&e.target?.closest&&!e.target.closest(".sugg-panel,#sugg-btn")){ S.sugg=false; S.sgPick=null; render(); }
  });
  document.addEventListener("click",e=>{ if(S.dmenu!=null&&!(e.target&&e.target.closest&&e.target.closest(".d-more-wrap"))){ S.dmenu=null; render(); } });
  document.addEventListener("keydown",e=>{ if(e.key==="Escape"&&S.dmenu!=null){ S.dmenu=null; render(); } });
}
// "#item-61" (a notification, the menu or a link) opens that item; "#inbox" opens the inbox; "#xiaobo" the chat with 小清.
function openFromHash(){
  if(LIVE&&!D?.gate?.allowed)return false;
  const h=location.hash;
  if(h==="#calendar"&&D){ history.replaceState(null,"",location.pathname+location.search); go("calendar"); return true; }
  if(h==="#xiaobo"&&D){ history.replaceState(null,"",location.pathname+location.search); go("xiaobo"); return true; }
  const sys=h.match(/^#sys-([a-z]+)$/); if(sys&&D){ history.replaceState(null,"",location.pathname+location.search); S.setTab=sys[1]; if(sys[1]==="check") S.checkOpen=true; go("sys"); return true; }   // a settings page by name
  if(h==="#list"&&D){ history.replaceState(null,"",location.pathname+location.search); S.view="all"; S.item=null; S.q=""; render(); return true; }   // several items at once (a notification)
  if(h==="#inbox"&&D){ history.replaceState(null,"",location.pathname+location.search); S.view="inbox"; S.inboxTab=""; S.q=""; render(); return true; }
  const m=h.match(/^#item-(\d+)$/);
  if(!m||!D||!byN(+m[1])) return false;
  history.replaceState(null,"",location.pathname+location.search);
  if(!S.view) S.view="all";
  openItem(+m[1]);
  return true;
}
window.addEventListener("hashchange",()=>{ if(D) openFromHash(); });
let resizeTimer;
window.addEventListener("resize",()=>{ clearTimeout(resizeTimer); resizeTimer=setTimeout(render,120); });
document.addEventListener("keydown",e=>{
  const typing=["INPUT","TEXTAREA"].includes(document.activeElement?.tagName);
  if(e.key==="Escape"&&(S.logView||S.relView)){S.logView=S.relView=null;render();return;}
  if(e.key==="Escape"&&S.waitPanel){closeWaiting();return;}
  if(e.key==="Escape"&&S.folderPanel){S.folderPanel=null;render();$("#project-menu-button")?.focus?.();return;}
  if(e.key==="Escape"&&S.projectMenu){S.projectMenu=false;S.newProj=false;S.renaming=false;render();$("#project-menu-button")?.focus?.();return;}
  if(e.key==="Escape"&&S.sugg){ toggleSuggestions(); return; }
  if(e.key==="Escape"&&S.listMenu){ S.listMenu=false; render(); document.querySelector("#list-display")?.focus?.(); return; }
  if(e.key==="Escape"&&S.dlg){ dialogCancel(); return; }
  if(S.providerEdit||S.aiDetail||S.sourceDialog){
    if(e.key==="Escape"){ e.preventDefault(); closeAiDialog(); }
    if(e.key==="Tab"){
      const controls=[...document.querySelectorAll("#ai-dialog button:not(:disabled), #ai-dialog input:not(:disabled), #ai-dialog a, #ai-dialog summary")].filter(el=>el.getClientRects().length);
      if(controls.length&&(e.shiftKey&&document.activeElement===controls[0]||!e.shiftKey&&document.activeElement===controls[controls.length-1])){
        e.preventDefault(); controls[e.shiftKey?controls.length-1:0].focus();
      }
    }
    return;
  }
  if(e.key==="Escape"&&TV.job){ closeTranscript(); return; }
  if(e.key==="Escape"&&S.adding){ addClose(); return; }
  if(e.key==="Escape"&&S.bugging){ bugClose(); return; }
  if(e.key==="Escape"&&S.moving){ S.moving=null; render(); return; }
  if(e.key==="Escape"&&S.news){ newsClose(); return; }
  if(e.key==="Escape"&&(S.aiOpen||S.bindKey)&&!typing){ S.aiOpen=false; S.bindKey=null; render(); return; }
  if(e.key==="Escape"&&S.item&&!typing) closeItem();
  if(e.key==="/"&&!typing&&!S.dlg){ e.preventDefault(); $("#q").focus(); }
});
document.addEventListener("click",e=>{
  if(S.waitPanel&&e.target?.closest&&!e.target.closest(".wait-tool")){S.waitPanel=false;render();}
  if(S.projectMenu&&e.target?.closest&&!e.target.closest(".project-menu-wrap")){S.projectMenu=false;render();}
  if(S.listMenu&&e.target?.closest&&!e.target.closest(".list-display")){ S.listMenu=false; render(); }
  if((S.aiOpen||S.bindKey)&&e.target&&e.target.closest&&!e.target.closest(".aicard")){ S.aiOpen=false; S.bindKey=null; render(); }
});
// Opened by the Windows client ("#win"): Edge reuses the size of its last app window, which may be a sliver.
function fitWindow(){
  if(!windowsFrame) return;
  if(location.hash==="#win"){
    const url=new URL(location.href); url.hash=""; url.searchParams.set("window","windows"); history.replaceState(null,"",url);
  }
  if(window.chrome?.webview) return;  // the native host sizes itself to the monitor
  try{
    if(sessionStorage.getItem("xinxiang-fitted")) return;
    sessionStorage.setItem("xinxiang-fitted","1");
    if(window.outerWidth>=1180&&window.outerHeight>=720) return;
    const w=Math.min(screen.availWidth,1320), h=Math.min(screen.availHeight,880);
    window.resizeTo(w,h); window.moveTo(Math.max(0,(screen.availWidth-w)/2),Math.max(0,(screen.availHeight-h)/2));
  }catch(e){}
}
export function startApp(){
  fitWindow();
  if(LIVE){
    document.addEventListener("visibilitychange",()=>{ clearTimeout(refreshTimer); if(!document.hidden) load(); });
    load();
  } else render();
}

export {
  XB_LIFE, appPicker, brandFace, demoWork, engineTag, go, openFromHash, openTranscript, pickupName,
  recoverToken, render, wide, xbLive, xbReact,
};

// Entry points used by inline controls and the native window.
export const frameActions = {
  XB_LIFE, bindLocal, closeTranscript, decide, demoBlock, demoWork, go, openFromHash, openSession,
  openTranscript, pickUp, render, searchKey, unbind, xbReact,
};
