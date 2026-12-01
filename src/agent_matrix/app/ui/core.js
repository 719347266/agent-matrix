import {
  isWin,
} from "./account.js";
import {
  XB_CHAT, loadChat,
} from "./chat.js";
import {
  dvRemove, openItem,
} from "./detail.js";
import {
  go, openFromHash, recoverToken, render, xbReact,
} from "./frame.js";
import {
  TERM, apply, eventTitle, isNotice, isWorking, itemOf, itemSaidSync, openMsg, removeProject, unreadCount,
  xbKicked,
} from "./items.js";
import {
  OB, setupBusy, xbAllow,
} from "./onboarding.js";
import {
  SUB_OK, loadSubs, trialNotice, wxBlocked, wxStale,
} from "./settings.js";

/* appearance: follow the system unless the owner picked one (remembered on this computer) */
const THEME_KEY="xinxiang-appearance";
function savedTheme(){ try{ return localStorage.getItem(THEME_KEY)||"auto"; }catch{ return "auto"; } }
function applyTheme(t){ if(t==="light"||t==="dark") document.documentElement.dataset.theme=t; else delete document.documentElement.dataset.theme; }
function setTheme(t){ try{ localStorage.setItem(THEME_KEY,t); }catch{} applyTheme(t); render(); }
const windowsFrame = /(?:^|[?&])window=windows(?:&|$)/.test(location.search) || location.hash==="#win";
if(windowsFrame){
  document.documentElement.classList.add("winapp");
  // The caption also covers the edge of a modal. Composite its actual backdrop over the toolbar.
  const meta=document.querySelector('meta[name="theme-color"]');
  meta.removeAttribute("media");
  function syncCaption(){
    const rgb=getComputedStyle(document.body).backgroundColor.match(/[\d.]+/g).map(Number);
    for(const mask of document.querySelectorAll(".modal,.ob-mask,.dlg-mask")){
      const [r,g,b,alpha=1]=getComputedStyle(mask).backgroundColor.match(/[\d.]+/g).map(Number);
      [r,g,b].forEach((v,k)=>rgb[k]=Math.round(rgb[k]*(1-alpha)+v*alpha));
    }
    const color="#"+rgb.slice(0,3).map(v=>v.toString(16).padStart(2,"0")).join("");
    if(meta.content!==color) meta.content=color;
    window.chrome?.webview?.postMessage(color);
  }
  const observer=new MutationObserver(syncCaption);
  for(const id of ["viewer","onboard","adder","dialog"]) observer.observe(document.getElementById(id),{childList:true});
  observer.observe(document.documentElement,{attributes:true,attributeFilter:["data-theme"]});
  for(const media of ["(prefers-color-scheme: dark)","(forced-colors: active)"]) matchMedia(media).addEventListener("change",syncCaption);
  syncCaption();
}
applyTheme(savedTheme());

let D = XINXIANG_BOOT.data;            /* the prototype embeds data here; the app loads it from /api/state */
const TOKEN = XINXIANG_BOOT.token;
const PAGE = XINXIANG_BOOT.page;   /* which version of this page is showing; a newer one on disk reloads it */
const LIVE = !D;
let TODAY = (D && D.today) || new Date().toISOString().slice(0,10);
/* 外部 AI 接入方式已停用：选过它的旧用户自动切回 AI 订阅套餐使用，一句话说明，不报错 */
const isPromptDriver=v=>String(v||"").startsWith("driver:");
async function dropPromptDriver(){
  const st=D.settings||{};
  if(!LIVE||S.driverDropped||!(isPromptDriver(st.engine)||isPromptDriver(st.engine_sort))) return;
  S.driverDropped=true;
  try{
    if(!S.subs) await loadSubs();
    const pick=(S.subs||[]).find(x=>SUB_OK(x)), to=pick?pick.name:"claude", body={};
    if(isPromptDriver(st.engine)) body.engine=to;
    if(isPromptDriver(st.engine_sort)) body.engine_sort=to;
    await api("/api/settings",body); toast("这种接入方式已停用，已切回 AI 订阅套餐使用"); await load();
  }catch(e){ S.driverDropped=false; }
}
async function api(path, body, ms=12000){
  const controller=new AbortController(), timer=setTimeout(()=>controller.abort(),ms);
  try {
    const r=await fetch(path,{method:body?"POST":"GET",headers:{"Content-Type":"application/json","X-Xinxiang-Token":TOKEN,
      ...(body && D?.gate?.user ? {"X-Xinxiang-Space":D.gate.user} : {})},
      ...(body?{body:JSON.stringify(body)}:{}),signal:controller.signal});
    const data=await r.json();
    if(!r.ok&&data.upgrade&&LIVE&&!isWin()) setTimeout(()=>{ S.cloudDlg={kind:"plans"}; render(); },0);   // 免费版的来源上限 / 微信仅 Pro：直接带去升级说明
    if(!r.ok){ const e=new Error(data.reply||data.error||("服务返回 "+r.status)); e.confirmed=r.status===400; e.status=r.status; throw e; }
    return data;
  } finally { clearTimeout(timer); }
}
let failing = false, failWhy = null, loadSequence=0, refreshTimer, newestSeen=null;
/* 页面出错就报给后台（后台写进 logs/debug.log）：出错位置、报错、堆栈、页面版本、当前视图，不带事项内容。
   同一条十分钟内只报一次，每分钟最多 5 条 */
const CLIENT_ERRORS=[];   // 这一页报过的，最近 20 条
const reportedAt=new Map(); let reportTimes=[];
function reportClientError(err,where=""){
  try{
    const message=String(err?.message??err??"").slice(0,300), stack=String(err?.stack||"").slice(0,3000);
    if(!message&&!stack) return;
    const now=Date.now(), key=where+"|"+message+"|"+stack.split("\n").slice(0,3).join("|");
    if(reportedAt.has(key)&&now-reportedAt.get(key)<600000) return;
    reportTimes=reportTimes.filter(t=>now-t<60000); if(reportTimes.length>=5) return;
    reportTimes.push(now); reportedAt.set(key,now);
    const body={where:String(where).slice(0,80),message,stack,page:PAGE||"",view:String(S?.view||""),tab:S?.view==="sys"?String(S.setTab||""):"",
      detail:!!S?.item,agent:typeof navigator!=="undefined"?String(navigator.userAgent||"").slice(0,160):""};
    CLIENT_ERRORS.push(body); if(CLIENT_ERRORS.length>20) CLIENT_ERRORS.shift();
    if(LIVE) fetch("/api/client-error",{method:"POST",headers:{"Content-Type":"application/json","X-Xinxiang-Token":TOKEN},body:JSON.stringify(body)}).catch(()=>{});
  }catch{}
}
if(typeof window!=="undefined"&&window.addEventListener){
  window.addEventListener("error",e=>{ if(e?.error||e?.message) reportClientError(e.error||e.message,"window.onerror"); });
  window.addEventListener("unhandledrejection",e=>reportClientError(e?.reason,"unhandledrejection"));
}
/* never reload under the owner's hands: something typed and not yet sent, or the first-run guide is open */
function midEdit(){ return !!S.emailLogin||!!S.cloudDlg||!!S.providerEdit||!!S.aiDetail||!!S.sourceDialog||!!S.dlg||!!S.ob||!!S.bugging||!!S.adding||!!S.moving||!!S.picking||!!S.newProj||!!S.dvEdit||[...document.querySelectorAll("input,textarea")].some(f=>f.id!=="q"&&f.type!=="password"&&f.value&&f.value!==f.defaultValue); }
let nativeStartup = !!window.webkit?.messageHandlers?.startupResult || (windowsFrame && new URLSearchParams(location.search).has("startup"));
function startupResult(message){
  const bridge=window.webkit?.messageHandlers?.startupResult || window.chrome?.webview;
  bridge?.postMessage(message);
}
/* what happened on an item (a report, an answer, a delivery) shows in its conversation without reloading the page:
   when the page's state says the open item has news, its conversation (drawer, or 小清's page on that item) is read again */
const ITEM_SIG={};
function itemNews(){
  const ns=new Set([S.item,((D.items||[]).find(i=>i.rid===(XB_CHAT.conv||{}).item)||{}).n].filter(Boolean));
  for(const n of ns){
    const th=(D.threads||{})[n]||[], dv=(D.deliverables||{})[n]||[], i=byN(n);
    const sig=th.length+"|"+(th[th.length-1]||{}).at+"|"+dv.length+"|"+(i&&i.status)+"|"+(i&&i.plan&&i.plan.revision);
    if(ITEM_SIG[n]!==undefined&&ITEM_SIG[n]!==sig) itemSaidSync(n);
    ITEM_SIG[n]=sig;
  }
}
const itemBusy=()=>{ const i=byN(S.item)||(S.view==="xiaobo"&&D.items?.find(it=>it.rid===XB_CHAT.conv?.item)); return !!i&&(isWorking(i)||xbKicked(i)||((D.worker&&D.worker.doing)||[]).some(d=>d.n===i.n)); };   // AI on the open item: look every 4 s
async function load(){
  const seq=++loadSequence;
  let data, drawn=true;
  try{
  if(nativeStartup) startupResult("startup-request");
  try{ data=await api("/api/state",undefined,30000); if(nativeStartup) startupResult("startup-response"); }
  catch(e){
    if(seq!==loadSequence)return;
    failing=true;
    if(e?.name==="AbortError")failWhy="timeout";
    else if(e?.status===403)failWhy="session";
    else if(e?.status||e?.name==="SyntaxError")failWhy="response";
    else failWhy="connection";
    if(failWhy==="session"&&recoverToken())return;
  }
  if(seq!==loadSequence)return;
  if(data){
    if(PAGE&&data.page&&data.page!==PAGE&&!midEdit()){ location.reload(); return; }
    D=data; TODAY=D.today; failing=false; failWhy=null;
    if(data.gate?.allowed&&XB_CHAT.loaded&&!XB_CHAT.thinking&&(S.view==="xiaobo"||S.item&&XB_CHAT.item)) loadChat();
    try{ if(!LIVE||D.gate?.allowed){syncCommands();announce();dropPromptDriver();trialNotice();} }
    catch{ failing=true; failWhy="response"; }
  }
  try{ if(failing || LIVE&&!D?.gate?.allowed || !openFromHash()) drawn=render()!==false; }  // a notification or the menu may ask for one item or the inbox
  catch(e){ drawn=false; reportClientError(e,"load.render"); }
  if(data){ try{ itemNews(); }catch(e){ reportClientError(e,"load.itemNews"); } }
  // 页面没画出来、后台已经换了新版本：重新载入新页面（每个版本最多一次，和模块加载失败共用防循环记号）
  if(!drawn&&PAGE&&data?.page&&data.page!==PAGE&&typeof reloadUiVersion==="function") reloadUiVersion();
  if(nativeStartup){
    nativeStartup=false;
    startupResult(failing?"startup-error":"startup-data");
    if(!failing) requestAnimationFrame(()=>requestAnimationFrame(()=>startupResult("startup-ready")));
  }
  } finally {
    // 无论这一轮成没成，都排下一次刷新：一次出错不能让页面从此不再取数据
    if(seq===loadSequence){
      clearTimeout(refreshTimer);
      if(!document.hidden){
        let ms=15000;
        try{ ms=commands().some(waiting)?1500:D&&itemBusy()?4000:S.ob&&OB[S.ob.step]?.key==="ai"||(D&&setupBusy())?2500:15000; }   // waiting for the AI to say hello: look often; AI on the open item: every 4 s (the same one timer)
        catch(e){ reportClientError(e,"load.next"); }
        refreshTimer=setTimeout(load,ms);
      }
    }
  }
}
/* while the window is open, new things say so instead of waiting to be found */
function announce(){
  const top=Math.max(0,...D.inbox.map(m=>m.id));
  if(newestSeen!==null && top>newestSeen){
    const fresh=D.inbox.filter(m=>m.id>newestSeen&&!m.read);
    if(fresh.length) xbReact(fresh.some(m=>/验收|交付|交给你/.test(String(m.title||"")+String(m.text||"")))?"starry":fresh.some(m=>m.kind==="new")?"surprised":"curious");
    if(fresh.length){
      const m=fresh[0], single=fresh.length===1, item=single&&itemOf(m);
      const label=m.kind==="new"?"新事项":m.kind==="updated"?"事项背景更新":"新动态";
      toast(single?`${label}：${eventTitle(m)}`:`${fresh.length} 条新动态`,item?"打开事项":"查看",()=>{
        if(item) return openItem(item.n);
        S.item=null; S.inboxTab=single&&isNotice(m)?"system":""; go("inbox");
        if(single) openMsg(m.id);
      });
    }
  }
  newestSeen=Math.max(newestSeen||0,top);
  const n=unreadCount(); document.title=n?`(${n}) 超级清单`:"超级清单";
}
const S = {view:null, item:null, inline:null, q:"", tab:"talk", mode:"ai", all:"全部", proj:"all", pick:new Set(), picking:false, moving:null, doneTab:"已完成", inboxTab:null, openMsg:null, working:false, step:0, blocked:null};
// Requests stay visible across refreshes; an ambiguous transport error keeps the
// same ID for reconciliation instead of creating another write.
const localCommands = new Map();
try { for(const c of JSON.parse(sessionStorage.getItem("xinxiang-commands")||"[]")) localCommands.set(c.id,c); } catch {}
function keepCommands(){ try { sessionStorage.setItem("xinxiang-commands",JSON.stringify([...localCommands.values()])); } catch {} }
function commands(){
  const all=new Map((D?.commands||[]).map(c=>[c.id,c]));
  for(const c of localCommands.values()) all.set(c.id,c);
  return [...all.values()].sort((a,b)=>b.created-a.created);
}
const waiting = c => ["sending","queued","running","unknown"].includes(c.status);
const pendingFor = n => commands().find(c=>c.numbers.includes(n)&&waiting(c));
function forgetFailed(numbers){
  for(const c of commands()) if(c.status==="failed"&&c.numbers.some(n=>numbers.includes(n))){
    localCommands.delete(c.id); if(D&&D.commands) D.commands=D.commands.filter(x=>x.id!==c.id);
    if(LIVE) api("/api/commands/dismiss",{id:c.id}).catch(()=>{});
  }
  keepCommands();
}
function syncCommands(){
  for(const c of D.commands||[]) localCommands.delete(c.id);
  keepCommands();
}
function commandView(){
  const all=commands(), finished=all.filter(c=>c.status==="done"&&Date.now()/1000-(c.updated||c.created)<8).slice(0,3);
  return all.filter(c=>waiting(c)||c.status==="failed"||finished.includes(c)).map(c=>{
    const elapsed=Math.max(0,Math.floor(Date.now()/1000-c.created));
    const refs=c.message.startsWith("#")?"":c.numbers.map(n=>"#"+n).join("、");
    const extra=c.status==="unknown"?"":waiting(c)?`（已等 ${elapsed} 秒）`:"";
    const retry=["failed","unknown"].includes(c.status)?`<button class="btn" onclick="retryCommand('${c.id}')">核对并重试</button>`:"";
    const undo=c.status==="done"&&/^(?:\d+\s+)+(完成|不做)$/.test(c.text||"")?`<button class="btn" onclick="groupRestore([${c.numbers.join(",")}])">撤销</button>`:"";
    const close=["done","failed"].includes(c.status)?`<button class="btn ghost" aria-label="收起处理结果" onclick="dismissCommand('${c.id}')">收起</button>`:"";
    return `<div class="command-result ${c.status}"><div><b>${esc(refs)}</b> ${esc(c.message)}${extra}${failing&&waiting(c)?"，连接中断，正在重新核对":""}</div>${retry}${undo}${close}</div>`;
  }).join("");
}
async function submitCommand(body,numbers,existing=null){
  if(!existing && numbers.some(n=>pendingFor(n))) return toast("上一条指令仍在处理中，请稍候");
  if(!existing) forgetFailed(numbers);
  const id=existing?.id || (globalThis.crypto?.randomUUID?.() || ("r"+Date.now().toString(36)+Math.random().toString(36).slice(2)));
  const c={id,numbers,text:body.text,payload:body,status:"sending",message:"正在提交",created:existing?.created||Date.now()/1000};
  localCommands.set(id,c); keepCommands(); render();
  try {
    const r=await api("/api/commands",{...body,request_id:id});
    localCommands.delete(id); localCommands.set(r.command.id,r.command);
    const box=body.kind==="note"?$("#xbbox")||$("#saybox"):$("#saybox");
    const sameItem=box?.id==="xbbox"?S.item===numbers[0]:box?.dataset?.draft?.endsWith("-"+numbers[0]);
    if(box&&numbers.length===1&&sameItem&&box.value.trim()&&body.text.endsWith(box.value.trim())){
      drafts.delete(box.dataset.draft); box.value="";
    }
  } catch(e) {
    c.status=e.confirmed?"failed":"unknown";
    c.message=e.confirmed?e.message:"暂未收到服务回执，请核对结果；重复点击不会重复提交。";
    localCommands.set(id,c);
  }
  keepCommands(); render(); await load();
}
async function retryCommand(id){
  const c=commands().find(c=>c.id===id); if(!c)return;
  if(c.payload) return submitCommand(c.payload,c.numbers,c);
  localCommands.set(id,{...c,status:"sending",message:"正在核对上次操作"}); render();
  try { const r=await api("/api/commands/retry",{id}); localCommands.delete(id); localCommands.set(r.command.id,r.command); }
  catch(e) { localCommands.set(id,{...c,status:"failed",message:e.message||"连接中断，请稍后核对"}); }
  keepCommands(); await load();
}
async function dismissCommand(id){
  try { await api("/api/commands/dismiss",{id}); localCommands.delete(id); D.commands=(D.commands||[]).filter(c=>c.id!==id); keepCommands(); render(); }
  catch(e){ toast("无法连接本地服务，处理结果已保留"); }
}

const drafts=new Map(), htmlCache=new Map();
/* 滚动只发生在元素所在的那一栏（主区、详情、侧栏列表、对话区）；外层（整个文档、.app）永远不动。
   用它代替 scrollIntoView：scrollIntoView 会把所有能滚的祖先一起滚，包括整个窗口。
   block："nearest" 只在看不全时滚到刚好露出；"start" 滚到本栏顶部（让出吸顶的标题栏） */
function paneOf(el){
  for(let p=el?.parentElement; p&&p!==document.body&&p!==document.documentElement; p=p.parentElement){
    if(p.classList?.contains("app")) return null;
    const oy=getComputedStyle(p).overflowY;
    if((oy==="auto"||oy==="scroll")&&p.scrollHeight>p.clientHeight) return p;
  }
  return null;
}
function scrollInPane(el,block="nearest",smooth=false){
  const pane=paneOf(el); if(!pane||!el.getBoundingClientRect) return null;
  const pr=pane.getBoundingClientRect(), er=el.getBoundingClientRect();
  let cover=0;   // 本栏吸顶的标题栏（主区顶栏、设置页标题、事项详情头部）挡住的那一截
  for(const h of pane.querySelectorAll(".topbar,.set-title,.d-head")) if(h!==el&&!h.contains(el)&&getComputedStyle(h).position==="sticky") cover=Math.max(cover,h.getBoundingClientRect().bottom-pr.top);
  const top=er.top-pr.top-cover, below=er.bottom-pr.bottom;
  const delta=block==="start"||top<0?top:below>0?Math.min(below,top):0;
  if(Math.abs(delta)>=1){ if(pane.scrollTo) pane.scrollTo({top:pane.scrollTop+delta,behavior:smooth?"smooth":"auto"}); else pane.scrollTop+=delta; }
  return pane;
}
function putHTML(selector,html){
  if(htmlCache.get(selector)===html)return false;
  $(selector).innerHTML=html; htmlCache.set(selector,html); return true;
}
function inlineForm(i,at=null){  // at: the inbox message (brief) the button was clicked in, so the box opens right there
  const f=S.inline;
  if(!f||f.n!==i.n||(f.at??null)!==(at==null?null:String(at)))return "";
  return `<div class="inline" onclick="event.stopPropagation()"><input id="inline-${i.n}" data-draft="inline-${i.n}-${f.k}" placeholder="${esc(f.ph)}" onkeydown="if(event.key==='Enter')submitInline();if(event.key==='Escape'){S.inline=null;render()}"><button class="btn pri" data-n="${i.n}" onclick="submitInline()">确定</button><button class="btn ghost" onclick="S.inline=null;render()">取消</button></div>`;
}
function submitInline(){
  const f=S.inline, input=f&&$("#inline-"+f.n); if(!input||pendingFor(f.n))return;
  const value=input.value.trim();if(!value)return input.focus();
  input.value=""; drafts.delete("inline-"+f.n+"-"+f.k); S.inline=null; apply(f.n,f.k,value);
}
const DEMO_N = 45, DEMO_STEPS = ["1/4 读任务单和背景","2/4 读数据看板文档","3/4 写需求文档","4/4 自检"];
const $ = s => document.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const byN = n => D.items.find(i => i.n === n);
const clock = () => new Date().toTimeString().slice(0,5);
const TOAST_IC={
  ok:'<svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="6.2"/><path d="M5.4 8.2l1.8 1.8 3.6-3.8"/></svg>',
  err:'<svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="6.2"/><path d="M8 5v3.4M8 11.1h.01"/></svg>',
  warn:'<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 2.4L14 13H2z"/><path d="M8 6.4v2.8M8 11.2h.01"/></svg>',
  info:'<svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="6.2"/><path d="M8 7.2v3.6M8 5h.01"/></svg>'
};
function toastTone(t, opts){
  if(opts&&opts.tone) return opts.tone;
  const s=String(t||"");
  if(/失败|无法|中断|超时|错误|异常|未找到|不能|无效|不支持/.test(s)) return "err";
  if(/已保存|已创建|已删除|已切换|已断开|已关闭|已开启|已连接|已批准|已移动|已添加|已移除|已记录|已复制|已完成|已取消|已撤销|完成|通过/.test(s)) return "ok";
  return "info";
}
const TOAST_ITEMS=[];
let toastSeq=0;
function dismissToast(id){
  const idx=TOAST_ITEMS.findIndex(x=>x.id===id);
  if(idx<0) return;
  const item=TOAST_ITEMS.splice(idx,1)[0];
  clearTimeout(item.timer);
  if(item.el&&item.el.classList){
    item.el.classList.add("leaving");
    setTimeout(()=>item.el&&item.el.remove&&item.el.remove(),190);
  }
}
function toast(t, label, fn, opts){
  const stack=$("#toast-stack");
  if(!stack||typeof document.createElement!=="function"){
    if(stack) stack.textContent=String(t||"");
    return;
  }
  const tone=toastTone(t,opts);
  const dur=(opts&&opts.ms)||(label?7000:tone==="err"?4600:2800);
  const id=++toastSeq;
  const el=document.createElement("div");
  el.className=`toast-item ${tone}`;
  el.setAttribute("role",tone==="err"?"alert":"status");
  el.innerHTML=`<span class="toast-ic">${TOAST_IC[tone]||TOAST_IC.info}</span><span class="toast-msg">${esc(t)}</span>${label?`<button type="button" class="toast-act">${esc(label)}</button>`:""}<button type="button" class="toast-x" aria-label="关闭">×</button>`;
  const item={id,el,timer:null,remain:dur,started:Date.now()};
  const arm=ms=>{ clearTimeout(item.timer); item.started=Date.now(); item.remain=ms; item.timer=setTimeout(()=>dismissToast(id),ms); };
  el.addEventListener("mouseenter",()=>{ clearTimeout(item.timer); item.remain=Math.max(1500,item.remain-(Date.now()-item.started)); });
  el.addEventListener("mouseleave",()=>arm(item.remain));
  const actBtn=el.querySelector(".toast-act");
  if(actBtn) actBtn.onclick=()=>{ dismissToast(id); fn&&fn(); };
  const closeBtn=el.querySelector(".toast-x");
  if(closeBtn) closeBtn.onclick=()=>dismissToast(id);
  while(TOAST_ITEMS.length>=3) dismissToast(TOAST_ITEMS[0].id);
  TOAST_ITEMS.push(item);
  stack.appendChild(el);
  arm(dur);
}

/* Native-grade AppDialog (replaces window.confirm / window.prompt) */
function renderDialog(){
  const host=$("#dialog"); if(!host) return;
  const d=S.dlg;
  if(!d){ host.innerHTML=""; return; }
  const danger=!!d.danger;
  const ic=danger
    ?'<div class="dlg-ic danger"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 2.4L14 13H2z"/><path d="M8 6.4v2.8M8 11.2h.01"/></svg></div>'
    :'<div class="dlg-ic"><svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="6.2"/><path d="M8 7.2v3.6M8 5h.01"/></svg></div>';
  const input=d.kind==="prompt"
    ?`<input class="dlg-input" id="dlg-input" value="${esc(d.defaultValue||"")}" placeholder="${esc(d.placeholder||"")}" onkeydown="if(event.key==='Enter')dialogSubmit();if(event.key==='Escape')dialogCancel()">`
    :"";
  host.innerHTML=`<div class="dlg-mask" onclick="if(event.target===this)dialogCancel()"><div class="dlg" role="alertdialog" aria-modal="true" aria-labelledby="dlg-title">
    <div class="dlg-head">${ic}<h3 class="dlg-title" id="dlg-title">${esc(d.title||"请确认")}</h3></div>
    ${d.body?`<p class="dlg-body">${esc(d.body)}</p>`:""}${input}
    <div class="dlg-foot">${d.alert?"":`<button type="button" class="btn" id="dlg-cancel" onclick="dialogCancel()">${esc(d.cancelText||"取消")}</button>`}<button type="button" class="btn ${danger?"danger":"pri"}" id="dlg-ok" onclick="dialogSubmit()">${esc(d.confirmText||"确定")}</button></div>
  </div></div>`;
  setTimeout(()=>{
    const target=d.kind==="prompt"?$("#dlg-input"):(danger?$("#dlg-cancel"):$("#dlg-ok"));
    target&&target.focus&&target.focus();
  },20);
}
function dialogCancel(){
  const d=S.dlg; if(!d) return;
  S.dlg=null; renderDialog();
  d.resolve(d.kind==="prompt"?null:false);
}
function dialogSubmit(){
  const d=S.dlg; if(!d) return;
  const val=d.kind==="prompt"?String($("#dlg-input")?.value||""):true;
  S.dlg=null; renderDialog();
  d.resolve(val);
}
function openConfirm(opts){
  const cfg=typeof opts==="string"?{title:"请确认",body:opts}:(opts||{});
  if(S.dlg) dialogCancel();
  return new Promise(resolve=>{ S.dlg={kind:"confirm",...cfg,resolve}; renderDialog(); });
}
function openPrompt(opts){
  const cfg=typeof opts==="string"?{title:opts}:(opts||{});
  if(S.dlg) dialogCancel();
  return new Promise(resolve=>{ S.dlg={kind:"prompt",...cfg,resolve}; renderDialog(); });
}
async function confirmRevokeXb(){
  if(await openConfirm({title:"收回小清读取权限",body:"收回后，小清制定计划时将无法读取你在其他 AI 中的对话记录。",confirmText:"收回权限",danger:true})) xbAllow(false);
}
async function confirmRemoveProject(id, name){
  if(await openConfirm({title:`删除项目「${name}」`,body:"删除后，该项目下的事项将移至「未归类」，事项本身不会被删除。",confirmText:"删除项目",danger:true})) removeProject(id);
}
async function confirmDvRemove(n, v){
  if(await openConfirm({title:`删除 v${v} 版本交付`,body:"删除后该版本记录将从列表中移除，原外部文档不受影响。",confirmText:"删除",danger:true})) dvRemove(n,v);
}
function ago(s){
  if(!s) return ""; const t=new Date(String(s).replace(" ","T")); if(isNaN(t)) return "";
  const m=Math.round((Date.now()-t)/6e4);
  if(m<1) return "刚刚"; if(m<60) return `${m} 分钟前`; if(m<24*60&&t.toDateString()===new Date().toDateString()) return `${Math.floor(m/60)} 小时前`;
  const y=new Date(Date.now()-864e5); if(t.toDateString()===y.toDateString()) return "昨天 "+String(s).slice(11,16);
  return String(s).slice(5,10).replace("-","/");
}
const live = i => !i.hidden && i.status !== "取消";
const active = i => live(i) && !["完成","待验收","待确认"].includes(i.status);
const late = i => i.due && i.due < TODAY && !["完成","取消","待验收"].includes(i.status);
function itemDates(i){
  if(Array.isArray(i.dates)) return i.dates;
  return i.due?[{day:i.due,kind:"截止",text:i.next||"",source:""}]:[];
}
function dateLabel(day){
  const [year,month,date]=day.split("-").map(Number);
  return (year!==Number(TODAY.slice(0,4))?year+"年":"")+month+"月"+date+"日";
}
function rowDate(i){
  const dates=itemDates(i);
  const fixed=dates.find(p=>p.kind==="截止"||p.kind==="会议约定");
  const point=fixed||dates.find(p=>p.day>=TODAY)||dates.at(-1);
  if(!point) return "";
  const kind=point.kind==="建议时间"?"建议":point.kind;
  const label=point.day===TODAY?"今天":dateLabel(point.day);
  return `<span class="row-date ${fixed&&late(i)?"overdue":""}"><time datetime="${esc(point.day)}">${esc(label)}</time>${kind==="截止"?"截止":" "+esc(kind)}</span>`;
}
const calWeek=["周一","周二","周三","周四","周五","周六","周日"];
/* 客户要记住的日子 on one day: a yearly one falls on the same month-day every year (02-29 on 02-28 when there is none) */
function clientDays(key){
  const md=key.slice(5), leap=y=>new Date(Date.UTC(y,1,29)).getUTCMonth()===1;
  const hit=d=>d.date===key||(d.yearly&&(d.date===md||(d.date==="02-29"&&md==="02-28"&&!leap(+key.slice(0,4)))));
  return (D.people||[]).flatMap(p=>(p.dates||[]).filter(hit).map(d=>({kind:"客户",text:`${p.name} · ${d.what}`,person:p.name,on:d.on!==false,remind:(d.remind||[7]).join("、")})));
}
const calDay = date => date.toISOString().slice(0,10);
function moveCalendarMonth(delta){
  const date=new Date((S.calDay||TODAY)+"T00:00:00Z"), day=date.getUTCDate();
  date.setUTCDate(1); date.setUTCMonth(date.getUTCMonth()+delta);
  const end=new Date(Date.UTC(date.getUTCFullYear(),date.getUTCMonth()+1,0));
  date.setUTCDate(Math.min(day,end.getUTCDate()));
  selectCalendarDay(calDay(date));
}
function selectCalendarDay(day){ S.calDay=day; S.calUndated=false; S.item=null; render(); }
function calendarPage(){
  const day=S.calDay||TODAY, first=new Date(day.slice(0,7)+"-01T00:00:00Z");
  const month=first.getUTCMonth(), year=first.getUTCFullYear();
  const offset=(first.getUTCDay()+6)%7;
  const count=new Date(Date.UTC(year,month+1,0)).getUTCDate();
  const items=D.items.filter(i=>live(i)&&i.status!=="完成"), byDay=new Map(), undated=[];
  for(const i of items){
    const points=itemDates(i);
    if(!points.length) undated.push(i);
    for(const p of points){
      if(!byDay.has(p.day)) byDay.set(p.day,[]);
      byDay.get(p.day).push({...p,i});
    }
  }
  const appointments=D.appointments||[];
  function entries(key){
    const tasks=byDay.get(key)||[];
    const meetings=appointments.filter(e=>e.start<=key&&key<=e.last).map(e=>{
      const from=e.start===key?e.from:"", to=e.end_day===key?e.to:"";
      const time=from&&to?from+"–"+to:from?from+" 起":to?"至 "+to:e.from?"跨日":"全天";
      return {kind:"日历",text:e.title,time};
    });
    return [...meetings,...clientDays(key),...tasks];
  }
  const cells=[];
  for(let index=0;index<Math.ceil((offset+count)/7)*7;index++){
    const date=new Date(Date.UTC(year,month,index-offset+1)), key=calDay(date), list=entries(key);
    const short=e=>e.i?e.i.title:e.text;
    cells.push(`<button type="button" class="cal-day ${date.getUTCMonth()!==month?"outside":""} ${key===TODAY?"today":""} ${key===day&&!S.calUndated?"selected":""}" data-day="${key}" onclick="selectCalendarDay(this.dataset.day)" aria-label="${key}，${list.length} 条安排" aria-pressed="${key===day&&!S.calUndated}"><span class="cal-num">${date.getUTCDate()}</span>${list.slice(0,2).map(e=>`<span class="cal-mini" data-kind="${esc(e.kind)}">${esc(short(e))}</span>`).join("")}${list.length>2?`<small>＋${list.length-2}</small>`:""}</button>`);
  }
  const selected=entries(day);
  const detail=S.calUndated?undated.map(i=>({i,kind:"截止未定",text:i.next||i.criterion||""})):selected;
  const agenda=detail.map(e=>{
    if(e.person) return `<button class="cal-entry" onclick="openClient(${esc(JSON.stringify(e.person))})"><span class="cal-type" data-kind="客户">客户</span><strong>${esc(e.text)}</strong><small>${esc(e.on?`提前 ${e.remind} 天提醒你`:"没开提醒")}</small></button>`;
    if(!e.i) return `<div class="cal-entry"><span class="cal-type" data-kind="日历">${esc(e.time)}</span><strong>${esc(e.text)}</strong></div>`;
    const i=e.i, context=e.text&&e.text!==i.title?e.text:"";
    const origin=e.source||i.origin?.label||i.source||"";
    return `<button class="cal-entry" onclick="openItem(${i.n})"><span class="cal-type" data-kind="${esc(e.kind)}">${esc(e.kind)}</span><strong>${esc(i.title)}</strong>${context?`<span class="cal-context">${esc(context)}</span>`:""}<small>${esc([origin,TERM.owner[i.who]].filter(Boolean).join(" · "))}</small></button>`;
  }).join("");
  return `<div class="cal-head"><h2>${year} 年 ${month+1} 月</h2><div class="cal-tools"><button class="btn" aria-label="上个月" onclick="moveCalendarMonth(-1)">‹</button><button class="btn" onclick="selectCalendarDay(TODAY)">今天</button><button class="btn" aria-label="下个月" onclick="moveCalendarMonth(1)">›</button></div><button class="btn cal-undated" aria-pressed="${!!S.calUndated}" onclick="S.calUndated=!S.calUndated;S.item=null;render()">未定日期 ${undated.length}</button></div>
    <div class="cal-layout"><section class="cal-month" aria-label="月历"><div class="cal-week">${calWeek.map(w=>`<span>${w}</span>`).join("")}</div><div class="cal-days">${cells.join("")}</div></section>
    <section class="cal-agenda"><div class="cal-agenda-head"><h3>${S.calUndated?"未定日期":dateLabel(day)+" · "+calWeek[(new Date(day+"T00:00:00Z").getUTCDay()+6)%7]}</h3>${S.calUndated?"":`<button class="btn" onclick="addOpen(S.calDay||TODAY)" aria-label="在选中日期新建事项">＋ 事项</button>`}</div>${agenda||`<div class="cal-empty">${S.calUndated?"暂无未定日期的事项":"当日暂无安排"}</div>`}</section></div>`;
}

function due(i){ if(!i.due||["完成","待验收","取消"].includes(i.status)) return ""; const d=Math.round((new Date(i.due)-new Date(TODAY))/864e5);
  return d<0?`逾期 ${-d} 天`:d===0?"今天到期":d===1?"明天到期":`${i.due.slice(5).replace("-","/")} 到期`; }
/* ---------- 立即同步：不等下一轮，马上读各个来源，读到的新消息马上交给 AI 提取 ---------- */
function paintSync(){
  const b=$("#sync-btn"); if(!b) return; const busy=!!(S.sync&&S.sync.busy);
  b.classList.toggle("busy",busy); b.disabled=busy; b.querySelector("span").textContent=busy?"同步中…":"立即同步";
}
async function syncNow(){
  if(!LIVE) return toast("演示模式下无法同步");
  if(S.sync&&S.sync.busy) return;
  let r; try{ r=await api("/api/sync",{}); }catch(e){ return toast(e.message||"同步失败，无法连接本地服务"); }
  if(!r.ok) return toast(`刚刚同步过，${r.wait||60} 秒后可再次同步`);
  S.sync={busy:true,start:Date.now(),n:0}; paintSync();
  toast("正在从各来源拉取最新消息，发现的待办将立即提取");
  syncPoll();
}
function syncPoll(){   // the reads take seconds to a minute, the AI round a minute or two: look every 10 seconds, up to 3 minutes
  setTimeout(async()=>{
    if(!S.sync) return;
    let v={}; try{ v=await api("/api/sync",{view:true},10000); }catch(e){}
    const n=v.new||0, gone=Date.now()-S.sync.start;
    if(n>S.sync.n){ S.sync.n=n; await load(); }
    if(gone>=180000||(n&&gone>=90000)){
      await load();
      const held=(wxStale(D.system)&&!wxBlocked(D.system))?"；由于微信限制，最近的微信消息还没读到，可在设置的微信处点击获取":"";
      toast((S.sync.n?`同步完成，新增 ${S.sync.n} 件事项`:"同步完成，暂无新待办")+held); S.sync=null; paintSync(); return;
    }
    syncPoll();
  },10000);
}
/* ---------- 手动新建事项 ---------- */
function addOpen(day=""){ S.adding={who:"我",day}; render(); setTimeout(()=>$("#add-title")?.focus(),30); }
function addClose(){ ["add-title","add-note","add-due"].forEach(k=>drafts.delete(k)); S.adding=null; render(); }
function addView(){
  const a=S.adding;
  return `<div class="ob-mask" onclick="if(event.target===this)addClose()"><div class="ob ob-compact" role="dialog" aria-modal="true" aria-label="新建事项">
    <div class="ob-h"><h2>新建事项</h2><button class="d-close" aria-label="关闭" onclick="addClose()">×</button></div>
    <label class="ob-field"><span>事项标题</span><input id="add-title" data-draft="add-title" maxlength="60" placeholder="简述要完成的事项" onkeydown="if(event.key==='Enter')addSubmit();if(event.key==='Escape')addClose()"></label>
    <label class="ob-field"><span>补充说明（选填）</span><textarea id="add-note" data-draft="add-note" rows="3" style="width:100%" placeholder="背景信息、具体要求与完成标准"></textarea></label>
    <div class="ob-field"><span>执行方</span><div class="chips" style="margin:0">${[["我","我负责"],["AI","交给 AI"]].map(([k,l])=>`<button class="chip ${a.who===k?"on":""}" onclick="S.adding.who='${k}';render()">${l}</button>`).join("")}</div></div>
    <label class="ob-field"><span>截止日期（选填）</span><input id="add-due" data-draft="add-due" value="${esc(a.day||"")}" placeholder="例如：明天、周五、11-25" onkeydown="if(event.key==='Enter')addSubmit()"></label>
    <div class="ob-foot"><span style="flex:1"></span><button class="btn" onclick="addClose()">取消</button><button class="btn pri" ${a.busy?"disabled":""} onclick="addSubmit()">${a.busy?"正在创建…":"创建"}</button></div></div></div>`;
}
async function addSubmit(){
  const a=S.adding; if(!a||a.busy) return;
  const title=$("#add-title").value.trim(), note=$("#add-note").value.trim(), due=$("#add-due").value.trim();
  if(!title) return $("#add-title").focus();
  if(!LIVE){ const n=Math.max(0,...D.items.map(i=>i.n))+1; D.items.unshift({n,title,who:a.who,status:"未开始",next:note||title,due:due||null,created:TODAY,before:[],after:[],related:[]}); addClose(); toast(`已创建 #${n}（演示模式）`); return openItem(n); }
  const fields={title,note,due,who:a.who}, signature=JSON.stringify(fields);
  if(a.signature!==signature){ a.signature=signature; a.requestId=globalThis.crypto?.randomUUID?.()||("m"+Date.now().toString(36)+Math.random().toString(36).slice(2)); }
  a.busy=true; render();
  try{ const r=await api("/api/item/new",{...fields,request_id:a.requestId},40000); addClose(); toast(`已创建 #${r.n}${r.wake_pending?"，后台稍后继续处理":a.who==="AI"?"，已交给 AI":""}`); await load(); if(byN(r.n)) openItem(r.n); }
  catch(e){ a.busy=false; render(); toast(e.confirmed?e.message:"尚未收到创建回执，请重试以核对结果"); }
}

export {
  $, CLIENT_ERRORS, D, DEMO_N, DEMO_STEPS, LIVE, PAGE, S, TODAY, TOKEN, active, addClose, addOpen, addView, ago,
  announce, api, byN, calendarPage, clock, commandView, commands, dialogCancel, drafts, due, esc,
  failWhy, failing, htmlCache, inlineForm, itemDates, late, live, load, localCommands, openConfirm,
  openPrompt, pendingFor, putHTML, refreshTimer, renderDialog, reportClientError, rowDate, savedTheme, scrollInPane, submitCommand,
  toast, windowsFrame,
};

// Entry points used by inline controls and the native window.
export const coreActions = {
  $, S, active, addClose, addOpen, addSubmit, ago, api, byN, calDay, clock, commands,
  confirmDvRemove, confirmRemoveProject, confirmRevokeXb, dialogCancel, dialogSubmit,
  dismissCommand, due, late, live, load, moveCalendarMonth, putHTML, retryCommand, savedTheme,
  selectCalendarDay, setTheme, submitInline, syncNow, toast, waiting,
};
Object.defineProperties(coreActions, {
  D: { enumerable: true, get: () => D },
  TODAY: { enumerable: true, get: () => TODAY },
});
