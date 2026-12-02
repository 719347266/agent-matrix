import {
  $, D, LIVE, S, TODAY, TOKEN, api, byN, clock, drafts, esc, htmlCache, inlineForm, load,
  localCommands, openConfirm, openPrompt, putHTML, toast,
} from "./core.js";
import {
  CHAT_IN, chatOnBtn, choiceChips, deliveryReview, handedChat, hiddenRelated, linkify, planActions, planPending, replyState, routeView, sendNote, xbAv,
  xbOnce,
} from "./detail.js";
import {
  XB_LIFE, go, render, xbLive, xbReact,
} from "./frame.js";
import {
  TERM, XB_KICK, blockedAI, btn, handedOver, heardBack, isWorking, jobOf, planWaits, projOf, richText,
  statusOf, stepButtons, xbKicked,
} from "./items.js";
import {
  brandIcon, xbAllowed,
} from "./onboarding.js";

/* what the owner does on an item is said in its conversation at once (both 小清's page and the item's own chat);
   the server's record replaces it as soon as the command is done */
function itemSaid(n,text){
  const i=byN(n); if(!i||!text) return;
  const m={id:"local"+Date.now(),from:"me",kind:"thread",text,at:TODAY+"T"+clock()};
  if(i.rid&&(XB_CHAT.conv||{}).item===i.rid){
    XB_CHAT={...XB_CHAT,messages:[...(XB_CHAT.messages||[]),m]};
    render(); xbToEnd();
  }
}
/* 和小清说话：问事情的进展，或者让它办事（改计划、记一件事、记一条以后都照做的规矩）。它做了什么写在回复下面 */
let XB_CHAT={messages:[],thinking:false,live:null,queued:[],paused:false,loaded:false,cid:null,convs:[],conv:{},using:null,choices:{}};
const XB_TRY=["今天有哪些待处理事项？","目前哪些事项受阻，原因是什么？","帮我新建一条事项：","以后给管理层看的文档，开头先概述核心结论"];
const XB_MB=25, XB_HIST={i:-1,saved:"",shown:""};
const xbPref=()=>{ try{ return localStorage.getItem("xb.send")==="mod"?"mod":"enter"; }catch(e){ return "enter"; } };
const XI={   // the composer's icons (lucide-like strokes)
  plus:'<svg viewBox="0 0 16 16"><path d="M8 3v10M3 8h10"/></svg>',
  send:'<svg class="i-send" viewBox="0 0 16 16"><path d="M8 13V3M3.5 7.5 8 3l4.5 4.5"/></svg>',
  stop:'<svg class="i-stop" viewBox="0 0 16 16"><rect x="4.5" y="4.5" width="7" height="7" rx="1.5"/></svg>',
  ok:'<svg class="i-ok" viewBox="0 0 16 16"><path d="m3.5 8.5 3 3 6-7"/></svg>',
  clip:'<svg viewBox="0 0 16 16"><path d="m13.5 7.5-5.6 5.6a3.2 3.2 0 0 1-4.5-4.5l5.6-5.6a2.1 2.1 0 0 1 3 3l-5.6 5.6a1 1 0 0 1-1.5-1.5l5.1-5.1"/></svg>',
  item:'<svg viewBox="0 0 16 16"><rect x="2.5" y="2.5" width="11" height="11" rx="2.5"/><path d="m5.5 8 1.8 1.8L10.8 6"/></svg>',
  file:'<svg viewBox="0 0 16 16"><path d="M9 2H5a1.5 1.5 0 0 0-1.5 1.5v9A1.5 1.5 0 0 0 5 14h6a1.5 1.5 0 0 0 1.5-1.5V5.5Z"/><path d="M9 2v3.5h3.5"/></svg>',
  copy:'<svg viewBox="0 0 16 16"><rect x="5.5" y="5.5" width="8" height="8" rx="1.5"/><path d="M10.5 5.5V4a1.5 1.5 0 0 0-1.5-1.5H4A1.5 1.5 0 0 0 2.5 4v5A1.5 1.5 0 0 0 4 10.5h1.5"/></svg>',
  layers:'<svg viewBox="0 0 16 16"><path d="m8 2 6 3-6 3-6-3Z"/><path d="m2 8 6 3 6-3M2 11l6 3 6-3"/></svg>',
  chev:'<svg class="chev" viewBox="0 0 16 16"><path d="m6 4 4 4-4 4"/></svg>',
  down:'<svg class="dn" viewBox="0 0 16 16"><path d="m4.5 6.5 3.5 3.5 3.5-3.5"/></svg>',
  folder:'<svg viewBox="0 0 16 16"><path d="M2.5 4.5A1.5 1.5 0 0 1 4 3h2.6l1.4 1.5H12A1.5 1.5 0 0 1 13.5 6v5.5A1.5 1.5 0 0 1 12 13H4a1.5 1.5 0 0 1-1.5-1.5Z"/></svg>'};
function xbTake(r){   // what the server says now; true when what is on the page changed beyond the words being said
  const old=XB_CHAT, ms=r.messages||[];
  const sig=x=>(x.messages||[]).map(m=>(m.id||m.at)+(m.text||"").length).join()+"|"+!!x.thinking+"|"+(x.queued||[]).join()+"|"+((x.live||{}).answers||[]).join()+"|"+!!(x.live||{}).stopping+"|"+!!x.paused;
  const meta=x=>(x.cid||"")+"|"+JSON.stringify(x.conv||{})+"|"+JSON.stringify(x.using||{})+"|"+(x.convs||[]).map(c=>c.id+c.title+c.at+c.thinking).join();
  const before=meta(old);
  if(old.thinking&&!r.thinking&&old.loaded){ const last=[...ms].reverse().find(m=>m.from==="xiaobo"); setTimeout(()=>xbReact(last&&last.failed?"oops":"happy"),0); }
  XB_CHAT={...old,messages:ms,thinking:!!r.thinking,live:r.live||null,queued:r.queued||[],paused:!!r.paused,
    ...(r.cid!==undefined?{cid:r.cid}:{}),...(r.convs?{convs:r.convs}:{}),...(r.conv?{conv:r.conv}:{}),...(r.using?{using:r.using}:{}),...(r.choices?{choices:r.choices}:{})};
  return sig(old)!==sig(XB_CHAT)||before!==meta(XB_CHAT);
}
async function loadChat(){
  const epoch=xbEpoch, seq=++xbRead, first=!XB_CHAT.loaded, hadMessages=!!XB_CHAT.messages?.length; XB_CHAT.loaded=true; let redraw=true;
  if(LIVE){
    try{
      const r=await api("/api/xiaobo",{op:"messages",...xbReq()});
      if(epoch!==xbEpoch||seq!==xbRead) return;
      redraw=xbTake(r);
    }catch(e){ if(epoch!==xbEpoch||seq!==xbRead) return; }
  }
  const near=xbNearEnd();
  if(redraw||!$("#xc-live")) render(); else putHTML("#xc-live",xbLiveInner());   // while it talks only its words change: the box keeps focus and IME
  if(S.chatToEnd&&S.chatToEnd===S.item&&XB_CHAT.n===S.item){ S.chatToEnd=null; xbToEnd(); }   // opened to reply: land on the newest message
  else if((near||first)&&(!S.item||!XB_CHAT.item||hadMessages&&near)&&!S.viewingPlan&&!(S.item&&S.detailInfo?.n===S.item&&S.detailInfo.key)) xbToEnd();   // a panel the owner just opened stays in view; the default one does not stop the chat following
  clearTimeout(loadChat.h); if(XB_CHAT.thinking&&(S.view==="xiaobo"||XB_CHAT.item&&S.item)) loadChat.h=setTimeout(loadChat,700);
}
const xbReq=()=>XB_CHAT.cid!=null?{cid:XB_CHAT.cid}:XB_CHAT.item?{item:XB_CHAT.item,n:XB_CHAT.n,title:XB_CHAT.title}:{};
const xbDK=()=>{ const rid=XB_CHAT.item||XB_CHAT.conv?.item; return rid?"xb-chat-"+rid:"xb-chat"+(XB_CHAT.cid?"-"+XB_CHAT.cid:""); };
let XB_HOME, xbEpoch=0, xbRead=0; // Ignore replies to a chat the user has already left.
const xbUnsent=new Map();
function xbChangeChat(next){
  xbEpoch++; clearTimeout(loadChat.h);
  xbUnsent.set(xbDK(),{files:S.xbFiles||[],ref:S.xbN});
  XB_CHAT={...XB_CHAT,conv:{},cid:null,item:null,n:null,title:null,messages:[],thinking:false,live:null,queued:[],paused:false,loaded:false,...next};
  const saved=xbUnsent.get(xbDK());
  S.xbFiles=saved?.files||[]; S.xbN=saved?.ref||null; S.xbEdit=null; S.xbQ=null; S.xbMenu=null; S.xbModel=false; XB_HIST.i=-1;
}
function xbForItem(i){
  if(XB_CHAT.item===i.rid) return;
  if(XB_HOME===undefined) XB_HOME={cid:XB_CHAT.cid??null,item:XB_CHAT.item??null,conv:XB_CHAT.conv,n:XB_CHAT.n,title:XB_CHAT.title};
  xbChangeChat({item:i.rid,n:i.n,title:i.title,cid:null,conv:{item:i.rid,n:i.n},loaded:true});
  if(LIVE) setTimeout(loadChat,0);
}
function xbLeaveItem(){
  if(XB_HOME===undefined) return;
  const home=XB_HOME; XB_HOME=undefined; xbChangeChat(home);
}
/* 左边：垂直项目目录 + 「对话 / AI 做事」分段切换，窄栏零折行、零遮挡 */
const shortDriver=(driver,engine)=>driver||({gpt:"Codex",claude:"Claude",gemini:"Gemini",cindy:"Cindy"})[engine]||"AI";
function xbSide(){
  const projs=(D&&D.projects)||[], realNames=new Set(projs.map(p=>p.name)), fp=S.xbProj||"", tab=S.xbTab==="work"?"work":"chat";
  const allChats=XB_CHAT.convs||[], allWorks=((D&&D.conversations)||[]).filter(c=>c.kind==="item");
  const matchP=p=>!fp||String(p||"")===fp;
  const chats=allChats.filter(x=>matchP(x.project)), works=allWorks.filter(c=>matchP(c.project));
  const cntOf=name=>allChats.filter(x=>x.project===name).length+allWorks.filter(c=>c.project===name).length;
  const totalAll=allChats.length+allWorks.length;
  const day=t=>{ const s=String(t||""); const d=s.slice(0,10); return d===TODAY?s.slice(11,16):/^\d{4}-\d{2}-\d{2}/.test(d)?d.slice(5):s.slice(0,11); };
  const projBox=`<div class="xs-pbox"><div class="xs-ph"><span>项目</span><button class="xs-padd" onclick="quickNewProject()" title="新建项目">＋</button></div>
    <div class="xs-plist"><button class="xs-prow${fp?"":" on"}" onclick="S.xbProj='';render()"><span class="xs-pdot" style="background:var(--brand)"></span><span class="xs-pname">全部</span><span class="xs-pcnt">${totalAll}</span></button>
    ${projs.map(p=>`<button class="xs-prow${fp===p.name?" on":""}" onclick="S.xbProj=${esc(JSON.stringify(fp===p.name?"":p.name))};render()" title="${esc(p.folder?`${p.name} · ${p.folder}`:p.name)}"><span class="xs-pdot" style="background:${esc(p.color||"var(--ink3)")}"></span><span class="xs-pname">${esc(p.name)}</span><span class="xs-pcnt">${cntOf(p.name)||""}</span></button>`).join("")}</div></div>`;
  const seg=`<div class="xs-seg" role="tablist"><button class="${tab==="chat"?"on":""}" role="tab" aria-selected="${tab==="chat"}" onclick="S.xbTab='chat';render()">对话<em>${chats.length}</em></button><button class="${tab==="work"?"on":""}" role="tab" aria-selected="${tab==="work"}" onclick="S.xbTab='work';render()">AI 做事<em>${works.length}</em></button></div>`;
  let body="";
  if(tab==="chat"){
    body=chats.length?chats.map(x=>`<button class="xs-item${x.id===XB_CHAT.cid?" on":""}" onclick="xbSwitch('${esc(x.id)}')" title="${esc(x.title)}">
      <span class="t">${esc(x.title)}</span><span class="m">${!fp&&x.project&&realNames.has(x.project)?`<i>${esc(x.project)}</i>`:""}<span class="w">${x.thinking?`<span class="xc-spin"></span>`:esc(day(x.at))}</span></span></button>`).join("")
      :`<div class="xs-empty">${fp?`「${esc(fp)}」下暂无对话`:"暂无对话记录"}</div>`;
  }else{
    body=works.length?works.slice(0,50).map(c=>{
      const drv=shortDriver(c.driver,c.engine), tag=c.n?`#${c.n} `:"", sub=`${drv}${c.working?" · 工作中":c.at?` · ${day(c.at)}`:""}`;
      const pTag=!fp&&c.project&&realNames.has(c.project)?`<span class="wm-p">${esc(c.project)}</span>`:"";
      const open=chatOnBtn(c,"xs-chat",true);
      return `<div class="xs-work${c.id===S.xbWork?" on":""}" role="button" tabindex="0" onclick="xbOpenWork(${esc(JSON.stringify(c.id))})" title="${esc(tag+(c.title||""))}">
        <div class="wt">${brandIcon(drv,14)}<span class="wt-t">${esc(tag+(c.title||""))}</span></div>
        <div class="wm"><span class="wm-s">${esc(sub)}</span>${pTag}${open}</div></div>`;
    }).join(""):`<div class="xs-empty">${fp?`「${esc(fp)}」下暂无 AI 做事记录`:"暂无 AI 做事记录"}</div>`;
  }
  return `<aside class="xc-side"><button class="btn xs-new" onclick="xbNew()">${XI.plus}<span>新对话</span></button>${projBox}${seg}<div class="xs-list">${body}</div></aside>`;
}
async function quickNewProject(){
  const name=await openPrompt({title:"新建项目",body:"项目名将同时用于事项分组、背景档案与 AI 对话归类。",placeholder:"例如：官网改版 / 客户方案",confirmText:"创建"});
  if(!name||!name.trim()) return;
  if(!LIVE){ (D.projects ||= []).push({id:Date.now(),name:name.trim(),color:"#5856d6",folder:""}); S.xbProj=name.trim(); return render(); }
  try{ const r=await api("/api/projects",{add:name.trim()}); D.projects=r.projects||D.projects; S.xbProj=name.trim(); toast(`已创建项目「${name.trim()}」`); render(); }
  catch(e){ toast(e.message||"创建失败"); }
}

async function loadProjectFolder(id,automatic=false){
  const locations=S.projectLocations||(S.projectLocations={});
  if(automatic&&locations[id])return;
  locations[id]={...(locations[id]||{}),loading:true};
  try{const r=await api("/api/project/location",{id,op:automatic?"find":"status"});locations[id]=r.location||{state:"failed",reason:"未取得资料位置信息"};
    if(locations[id].state==="linked"){const p=projOf(id);if(p)p.folder=locations[id].folder;}
    if(locations[id].state==="searching"){clearTimeout(loadProjectFolder.timer);loadProjectFolder.timer=setTimeout(()=>loadProjectFolder(id),2500);}
  }catch(e){locations[id]={state:"failed",reason:e.message||"资料位置查找失败"};}
  render();
}
async function findProjectFolder(id){
  const locations=S.projectLocations||(S.projectLocations={});locations[id]={loading:true};render();
  try{const r=await api("/api/project/location",{id,op:"find",retry:true});locations[id]=r.location;if(r.location?.state==="linked"){const p=projOf(id);if(p)p.folder=r.location.folder;}if(r.location?.state==="searching")setTimeout(()=>loadProjectFolder(id),2500);}
  catch(e){locations[id]={state:"failed",reason:e.message||"未能查找"};}render();
}
async function chooseProjectFolder(id,candidate){
  const loc=S.projectLocations?.[id];if(!loc)return;
  try{const r=await api("/api/project/location",{id,op:"choose",candidate,version:loc.version});S.projectLocations[id]=r.location;const p=projOf(id);if(p)p.folder=r.location.folder;toast("已关联项目资料位置");render();}catch(e){toast(e.message);}
}
async function clearProjectFolder(id){
  if(!(await openConfirm({title:"重新查找资料位置",body:"只解除项目和目录的关联，不删除文件。小清会重新核对已授权的项目资料。",confirmText:"解除并查找"})))return;
  try{await api("/api/project/location",{id,op:"clear",version:S.projectLocations?.[id]?.version});const p=projOf(id);if(p)p.folder="";await findProjectFolder(id);}catch(e){toast(e.message);}
}
function projectFolderPanel(){
  const id=S.folderPanel,p=projOf(id),loc=S.projectLocations?.[id]||{},busy=loc.loading||loc.state==="searching";
  return `<div class="modal" onclick="if(event.target===this){S.folderPanel=null;render()}"><div class="box" role="dialog" aria-modal="true" aria-label="项目资料位置" style="width:min(520px,100%)"><div class="mh"><b>${esc(p?.name||"项目")} · 资料位置</b><button class="d-close" aria-label="关闭" onclick="S.folderPanel=null;render()">×</button></div><div class="mb"><p>${busy?"小清正在核对已授权的项目资料…":esc(loc.reason||"小清可从已授权的项目索引中查找资料位置")}</p>${loc.folder?`<p class="folder-path">${esc(loc.folder)}</p>`:""}${(loc.candidates||[]).map(c=>`<button class="folder-choice" onclick="chooseProjectFolder(${id},${esc(JSON.stringify(c.id))})"><b>${esc(c.name)}</b><span>${esc(c.reason)}</span><small>${esc(c.path)}</small></button>`).join("")}${loc.state==="linked"||loc.state==="missing"?`<button class="btn" onclick="clearProjectFolder(${id})">位置不对，重新查找</button>`:!busy?`<button class="btn pri" onclick="findProjectFolder(${id})">让小清查找</button>`:""}</div></div></div>`;
}
function xbHead(){
  const c=XB_CHAT.conv||{}, mine=(XB_CHAT.convs||[]).find(x=>x.id===XB_CHAT.cid)||{};
  const title=mine.title||c.title||(XB_CHAT.item&&XB_CHAT.title?`#${XB_CHAT.n} ${XB_CHAT.title}`:"")||((XB_CHAT.messages||[]).length?"当前对话":"新对话");
  const proj=c.project?`<span class="xh-proj" title="${esc((c.sources||[]).length?"读过："+c.sources.join("\n"):"小清判断这段对话属于这个项目")}">${XI.folder}${esc(c.project)}${(c.sources||[]).length?`<i>· 参考 ${c.sources.length} 份</i>`:""}</span>`:"";
  return `<div class="xh"><div class="xh-l"><b class="xh-t">${esc(title)}</b>${proj}</div></div>`;
}
/* 右下角：这段对话用哪个模型、想得多深（推理强度）。像 Cindy 一样：模型用它的正式名字，按 AI 分组；
   选了什么，这段对话就一直用什么（新开的对话接着用上一次选的），没有「跟设置走」 */
const EFFORT_ZH={minimal:"最小",low:"低",medium:"中",high:"高",xhigh:"超高",max:"最高",ultra:"极致"};
function xbModelBtn(){
  const u=XB_CHAT.using; if(!u) return "";
  const rid=XB_CHAT.item||XB_CHAT.conv?.item, item=rid&&(D.items||[]).find(i=>i.rid===rid);
  const ch=XB_CHAT.choices||{}, open=S.xbModel, follows=!rid&&XB_CHAT.conv?.engine==="plan", levels=u.efforts||[];
  const choices=D.settings?.task_models?.choices||[];
  const itemRows=rid?choices.map((x,index)=>{
    const on=!!item?.task_model&&x.engine===u.engine&&x.model===u.model&&x.account===u.account;
    return `<button class="xc-mi${on?" on":""}" ${x.available===false?"disabled":""} onclick="xbItemModel(${index})">${brandIcon(x.engine,15)}<span>${esc(x.label)}</span>${on?"<i>✓</i>":""}</button>`;
  }).join(""):"";
  const effort=levels.length?`<div class="xc-eff"><div class="xc-eh"><span>推理强度</span><span class="ends">更快 ⟷ 更智能</span></div>
      <div class="seg">${levels.map(l=>`<button class="${l===u.effort?"on":""}" onmousedown="event.preventDefault()" onclick="xbSetModel('${follows?'plan':esc(u.engine)}','${esc(follows?'':u.model||"")}','${l}')">${EFFORT_ZH[l]||l}</button>`).join("")}</div></div>`:"";
  const rows=Object.entries(ch).map(([e,info])=>{ const dn=info.down, hm=dn&&String(dn.until||"").slice(11,16);
    const note=dn?`<span class="xc-mn bad">${esc(TERM.health.down[dn.kind]||"不可用")}${hm?` · ${esc(hm)} 恢复`:""}</span>`:info.checking?`<span class="xc-mn">正在检测可用模型</span>`:"";
    return `<div class="xc-mh">${brandIcon(e,15)}<span>${esc(info.name)}</span>${note}</div>`+((info.models||[]).length?"":dn?`<div class="xc-mx">${esc(dn.text)}</div>`:"")+(info.models||[]).map(([v,l])=>{
      const on=!follows&&u.engine===e&&(u.model||"")===(v||"");
      return `<button class="xc-mi${on?" on":""}${dn?" out":""}" onmousedown="event.preventDefault()" onclick="xbSetModel('${esc(e)}','${esc(v)}')"><span>${esc(l)}</span>${on?`<i>✓</i>`:""}</button>`; }).join(""); }).join("");
  const now=`${esc([u.name,u.label].filter(Boolean).join(" · "))}${u.effort?`<em>${esc(EFFORT_ZH[u.effort]||u.effort)}</em>`:""}`;
  return `<div class="xc-model"><button class="xc-mp${open?" on":""}" onmousedown="event.preventDefault()" onclick="S.xbModel=!S.xbModel;S.xbMenu=null;render()" title="选择模型。当前：${esc(u.label||"")}${u.effort?`，推理强度：${esc(EFFORT_ZH[u.effort]||u.effort)}`:""}"><b>${now}</b>${XI.down}</button>
    ${open?`<div class="xc-menu right">${rid?`<button class="xc-mi" onclick="xbSetModel('execute','')">跟随设置中的执行模型${item?.task_model?"":" ✓"}</button>`:`<button class="xc-mi${follows?" on":""}" onclick="xbSetModel('plan','')">跟随规划模型${follows?"<i>✓</i>":""}</button>`}${effort}${(rid?itemRows:rows)||`<div class="xc-mh">本机暂无可用 AI 引擎</div>`}</div>`:""}</div>`;
}
document.addEventListener("mousedown",e=>{   // a click elsewhere closes the conversation list, model menu, and health popover
  const t=e.target; if(!t||!t.closest) return;
  let dirty=false;
  if(S.xbModel&&!t.closest(".xc-model")){ S.xbModel=false; dirty=true; }
  if(S.health&&!t.closest(".health-panel")&&!t.closest("#health")){ S.health=false; dirty=true; }
  if(dirty) render();
});
async function xbNew(){
  S.xbWork=null; S.xbTab="chat"; XB_HOME=undefined;
  const epoch=++xbEpoch;
  try{
    const r=LIVE?await api("/api/xiaobo",{op:"new"}):{cid:"demo"+Date.now(),messages:[]};
    if(epoch!==xbEpoch) return;
    xbChangeChat({cid:r.cid,conv:r.conv,loaded:true}); xbTake(r);
  }catch(e){toast(e.message||"新建对话失败");}
  render(); xbReact("hello"); setTimeout(()=>$("#xbbox")?.focus(),30);
}
async function xbSwitch(cid){
  S.xbWork=null;
  if(cid===XB_CHAT.cid) return render();
  if(!LIVE) return render();
  const epoch=++xbEpoch;
  try{
    const r=await api("/api/xiaobo",{op:"switch",cid});
    if(epoch!==xbEpoch) return;
    XB_HOME=undefined; xbChangeChat({cid:r.cid,conv:r.conv,loaded:true}); xbTake(r);
  }catch(e){toast(e.message||"切换对话失败");}
  render(); xbToEnd(); if(XB_CHAT.thinking) loadChat.h=setTimeout(loadChat,700);
}
async function xbOpenWork(id, refresh=false){
  S.xbWork=id; S.xbTab="work"; S.item=null;
  S.xbWorkCache=S.xbWorkCache||{};
  if(!LIVE){ S.xbWorkCache[id]={entries:[],loaded:true}; return render(); }
  if(!refresh&&S.xbWorkCache[id]?.loaded) return render();
  S.xbWorkCache[id]={...(S.xbWorkCache[id]||{}),loading:true,error:""};
  render();
  try{
    const r=await api("/api/session/transcript",{job:id},15000);
    S.xbWorkCache[id]={entries:r.entries||[],running:!!r.running,driver:r.driver||"",loaded:true,loading:false};
  }catch(e){
    S.xbWorkCache[id]={entries:[],loaded:true,loading:false,error:e.message||""};
  }
  render();
}
async function xbWorkReply(n){
  const el=$("#xw-reply"), text=String(el?.value||"").trim();
  if(!text||!n) return;
  el.value="";
  if(!LIVE) return toast("演示模式下已模拟回复");
  try{ await api("/api/say",{n,text}); toast(`已补充给 #${n}`); load(); }
  catch(e){ el.value=text; toast(e.message||"发送失败"); }
}
function xbWorkPane(){
  const conv=((D&&D.conversations)||[]).find(c=>c.kind==="item"&&c.id===S.xbWork);
  if(!conv){ S.xbWork=null; return ""; }
  const drv=shortDriver(conv.driver,conv.engine), it=conv.n?byN(conv.n):null;
  const projs=new Set(((D&&D.projects)||[]).map(p=>p.name));
  const proj=conv.project&&projs.has(conv.project)?`<span class="xh-proj">${XI.folder}${esc(conv.project)}</span>`:"";
  const head=`<div class="xw-head"><div class="xw-hl">${brandIcon(drv,18)}<b class="xw-ht" title="${esc((conv.n?`#${conv.n} `:"")+(it?.title||conv.title||"AI 做事记录"))}">${esc((conv.n?`#${conv.n} `:"")+(it?.title||conv.title||"AI 做事记录"))}</b>${proj}<span class="pill ${conv.working?"blue":""}">${esc(drv)}${conv.working?" · 工作中":""}</span></div>
    <div class="xw-hr">${conv.can_open?`<button class="btn pri" style="height:28px;padding:0 10px;font-size:12.5px" onclick="openSession(${esc(JSON.stringify(conv.id))},true)">打开原对话 ↗</button>`:""}${it?`<button class="btn" style="height:28px;padding:0 10px;font-size:12.5px" onclick="openItem(${it.n})">事项详情</button>`:""}<button class="btn ghost" style="height:28px;padding:0 8px;font-size:12.5px" onclick="xbOpenWork(${esc(JSON.stringify(conv.id))},true)" title="刷新对话内容">刷新</button></div></div>`;
  let intro="";
  if(it){
    const [stLbl,stTone]=statusOf(it);
    const brief=(it.plan&&it.plan.plan&&it.plan.plan.brief)||{};
    const desc=brief.background||brief.deliver||it.next||it.summary||"";
    const meta=[`<span class="pill ${stTone}">${esc(stLbl)}</span>`,it.who?`执行方：${esc(it.who)}`:"",it.due?`截止：${esc(it.due)}`:"",it.source?`来源：${esc(it.source)}`:""].filter(Boolean).join("<span>·</span>");
    const dv=it.url?`<div class="xw-meta"><span>最新交付：</span><a href="${esc(it.url)}" target="_blank" rel="noopener">${esc(it.summary||it.url)} ↗</a></div>`:"";
    intro=`<div class="xw-intro"><div class="xw-meta">${meta}</div>${desc?`<div class="xw-desc">${esc(desc)}</div>`:""}${it.quote?`<div class="xw-quote">${esc(it.quote)}</div>`:""}${dv}</div>`;
  }
  const cache=(S.xbWorkCache||{})[conv.id]||{};
  let chatHTML="";
  if(cache.loading){
    chatHTML=`<div class="empty" style="padding:36px 0">正在读取 ${esc(drv)} 对话记录…</div>`;
  }else if((cache.entries||[]).length){
    chatHTML=`<div class="xw-chat">${cache.entries.map(e=>{
      if(e.who==="run") return `<div class="xw-run" title="${esc(e.text)}">⌘ ${esc(e.text)}</div>`;
      if(e.who==="sys") return `<div class="hint" style="text-align:center;margin:4px 0">${esc(e.text)}${e.at?` · ${esc(e.at)}`:""}</div>`;
      if(e.who==="task"){
        const t=String(e.text||"");
        const body=t.length>320?`${esc(t.slice(0,260))}…<details class="xw-fold"><summary>已发送的完整指令 · ${t.length} 字</summary><div style="margin-top:6px">${esc(t)}</div></details>`:esc(t);
        return `<div class="xw-turn me"><div class="xw-bub">${body}${e.at?`<div class="xw-at">${esc(e.at)}</div>`:""}</div></div>`;
      }
      return `<div class="xw-turn ai">${brandIcon(drv,22)}<div class="xw-bub">${richText(e.text||"")}${e.at?`<div class="xw-at">${esc(e.at)}</div>`:""}</div></div>`;
    }).join("")}</div>`;
  }else{
    const th=(it&&(D.threads||{})[it.n])||[];
    chatHTML=th.length?`<div class="xw-chat">${th.map(m=>m.from==="me"
      ?`<div class="xw-turn me"><div class="xw-bub">${esc(m.text||"")}${m.at?`<div class="xw-at">${esc(m.at)}</div>`:""}</div></div>`
      :`<div class="xw-turn ai">${brandIcon(m.driver||drv,22)}<div class="xw-bub">${richText(m.text||"")}${m.url?`<div style="margin-top:4px"><a href="${esc(m.url)}" target="_blank" rel="noopener">${esc(m.url)} ↗</a></div>`:""}${m.at?`<div class="xw-at">${esc(m.driver||drv)} · ${esc(m.at)}</div>`:""}</div></div>`).join("")}</div>`
      :`<div class="empty" style="padding:36px 0">暂无本地对话原文${conv.can_open?`，可点击右上角「打开原对话 ↗」在 ${esc(drv)} 中查看`:""}。</div>`;
  }
  const foot=it&&!["完成","取消"].includes(it.status)?`<div class="xw-foot"><div class="xw-foot-in"><input id="xw-reply" placeholder="给 #${it.n} 补充要求或进展，回车直接发给执行 AI…" onkeydown="if(event.key==='Enter')xbWorkReply(${it.n})"><button class="btn pri" onclick="xbWorkReply(${it.n})">发送</button></div></div>`:"";
  return `${head}<div class="xc-scroll"><div class="xw-body">${intro}${chatHTML}</div></div>${foot}`;
}
function xbItemModel(index){
  const choice=D.settings?.task_models?.choices?.[index];
  if(choice&&choice.available!==false) return xbSetModel(choice.engine,choice.model,undefined,choice.account);
}
async function xbSetModel(engine,model,effort,account=XB_CHAT.using?.account||""){
  if(effort===undefined) S.xbModel=false;   // a level: the menu stays open, so the model can be picked too
  if(!LIVE) return render();
  const rid=XB_CHAT.item||XB_CHAT.conv?.item, item=rid&&(D.items||[]).find(i=>i.rid===rid);
  const saved=await xbOp({op:"model",engine,model,account,...(effort!==undefined?{effort}:{}),...xbReq()},"切换模型失败");
  if(saved&&item){ item.task_model=engine==="execute"?null:{engine,account,model,...(effort?{effort}:{})}; if(isWorking(item)) toast("模型已保存，下一轮生效"); }
  render(); if(effort===undefined) $("#xbbox")?.focus();
}
const xbScroller=()=>document.querySelector(".solo .d-chat")?document.querySelector(".main"):document.querySelector("#detail .d-chat")?$("#detail"):document.querySelector(".xc-scroll")||document.querySelector(".main");
function xbNearEnd(){ const m=xbScroller(); return !m||m.scrollHeight-m.scrollTop-m.clientHeight<48; }   // 本来就在底部才跟随输出；往上翻过就不拽回去
function xbToEnd(){ const m=xbScroller(); if(m) m.scrollTop=m.scrollHeight; }
const cleanStep = text=>String(text||"").replace(/^\s*\d{1,2}\/\d{1,2}\s+/, "");
function chatText(t,item=null){
  const plain=text=>esc(text).replace(/(^|[\s（(，,、：:；;])#(\d{1,5})/g,(all,pre,n)=>byN(+n)?`${pre}<button class="lnk" onclick="openItem(${n},true)">#${n}</button>`:all);
  const inline=line=>line.split(/(`[^`\n]+`|\[[^\]\n]+\]\([^) \n]+\)|https?:\/\/[^\s<>"'）)\]】」，。]+|\*\*[^*\n]+\*\*)/g).map(token=>{
    if(token.startsWith("`")&&token.endsWith("`")) return "<code>"+esc(token.slice(1,-1))+"</code>";
    if(token.startsWith("**")&&token.endsWith("**")) return "<b>"+inline(token.slice(2,-2))+"</b>";
    const md=token.match(/^\[([^\]]+)\]\(([^)]+)\)$/);
    if(md){
      const [,label,url]=md;
      if(/^https?:\/\//i.test(url)) return `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(label)}</a>`;
      if(item && /^(?:\.\/)?(?:交付|上一版|提纲|自审)\.md$/.test(url)) return `<button class="lnk" data-file="${esc(url.replace(/^\.\//,""))}" onclick="xbDocument(${item.n},this.dataset.file)">${esc(label)}</button>`;
      return plain(label);
    }
    if(/^https?:\/\//i.test(token)) return linkify(token);
    return plain(token);
  }).join("");
  const lines=String(t||"").split("\n"), blocks=[];
  for(let n=0;n<lines.length;n++){
    const line=lines[n];
    if(/^\s*```/.test(line)){
      const code=[];
      while(++n<lines.length&&!/^\s*```/.test(lines[n])) code.push(lines[n]);
      blocks.push("<pre><code>"+esc(code.join("\n"))+"</code></pre>");
      continue;
    }
    const mark=/^(\s*)([-*]|\d+\.)\s+/.exec(line);
    if(mark){
      const numbered=mark[2].endsWith("."), pattern=numbered?/^\s*\d+\.\s+/:/^\s*[-*]\s+/;
      const list=[inline(line.replace(pattern,""))];
      while(n+1<lines.length&&pattern.test(lines[n+1])) list.push(inline(lines[++n].replace(pattern,"")));
      const tag=numbered?"ol":"ul",start=numbered?parseInt(mark[2],10):1;
      blocks.push(`<${tag}${numbered&&start!==1?` start="${start}"`:""}><li>${list.join("</li><li>")}</li></${tag}>`);
    }else blocks.push(/^#{1,6}\s/.test(line)?"<strong>"+inline(line.replace(/^#{1,6}\s+/,""))+"</strong>":inline(line));
  }
  return blocks.join("<br>").replace(/(<\/(?:ul|ol|pre)>)<br>|<br>(<(?:ul|ol|pre)\b)/g,"$1$2");
}
async function xbDocument(n,name){
  const i=byN(n); if(!i)return;
  const dialog=document.createElement("dialog");
  dialog.className="xc-document";
  dialog.innerHTML=`<form method="dialog"><h2>${esc(name)}</h2><button class="btn">关闭</button></form><div role="status">正在读取…</div>`;
  $("#viewer").append(dialog);
  dialog.addEventListener("keydown",event=>{if(event.key==="Escape")event.stopPropagation();});
  dialog.addEventListener("close",()=>dialog.remove(),{once:true});dialog.showModal();
  try{const r=await api("/api/item/document",{rid:i.rid,name});dialog.lastElementChild.innerHTML=chatText(r.text);}
  catch(e){dialog.lastElementChild.textContent=e.message||"文档暂时无法打开。";}
}
const xbSize=b=>b>=1048576?(b/1048576).toFixed(1)+" MB":Math.max(1,Math.round(b/1024))+" KB";
const xbExt=n=>(String(n).match(/\.([a-z0-9]{1,6})$/i)||[,"文件"])[1].toUpperCase();
const xbSrc=f=>f.url||(LIVE&&f.path?`/api/xiaobo/file?p=${encodeURIComponent(f.path)}&t=${encodeURIComponent(TOKEN)}`:"");
function xbFileChip(f,k){   // a picture is a square thumbnail; any other file a card with its type and size
  const x=k==null?"":`<button class="xc-x" onclick="event.stopPropagation();xbDrop(${k})" aria-label="移除">×</button>`;
  const state=f.busy?`<span class="xc-up"></span>`:f.err?`<span class="xc-ferr">${esc(f.err)}</span>`:"";
  if(f.image&&xbSrc(f)&&!f.err) return `<span class="xc-img${f.busy?" busy":""}" title="${esc(f.name)}"><img src="${esc(xbSrc(f))}" alt="${esc(f.name)}">${state}${x}</span>`;
  return `<span class="xc-file${f.err?" bad":""}" title="${esc(f.name)}"><span class="ic">${XI.file}</span><span class="tx"><b>${esc(f.name)}</b><i>${f.err?state:`${esc(xbExt(f.name))} · ${xbSize(f.size||0)}`}</i></span>${f.busy?state:""}${x}</span>`;
}
function xbWorkRows(rows,live){
  const current=live?rows.findLastIndex(row=>!/^(?:[-*] )?\[ \]\s+./.test(row)):-1;
  return rows.map((row,index)=>{
    const note=row.startsWith("「");
    const checkbox=row.match(/^(?:[-*] )?\[([ xX])\]\s+(.+)$/);
    const state=checkbox?(checkbox[1]===" "?"pending":"done"):index===current?"running":note?"":"done";
    const text=checkbox?checkbox[2]:note?row.slice(1,-1):row;
    const label={pending:"未开始",running:"正在做",done:"已完成"}[state];
    const icon=state==="running"?'<span class="xc-spin"></span>':state==="done"?"✓":"";
    return `<div class="xc-act${note?" note":""}"><span class="xc-step-icon ${state}" ${label?`role="img" aria-label="${label}"`:'aria-hidden="true"'}>${icon}</span><span>${esc(text)}</span></div>`;
  }).join("");
}
/* Grokbot 风格趣味思考轮播词库（220 条原创，每轮洗牌不重样，每 3.5 秒自然切换） */
const XB_QUIPS=[
  "正在把折角捋平，顺便理清思路…","翻箱倒柜找线索中，灰尘有点大…","给大脑倒杯浓缩美式，马上就好…","正在把散落的便签按颜值排好队…",
  "把你的问题揉碎了再拼成答案…","正在和注意力机制展开友好协商…","把「待会儿再看」从角落里拎出来…","悄悄给重要事项贴上高光标记…",
  "在信息的海洋里精准捞针…","正在破解人类自然语言里的言外之意…","把两小时的会议压缩成三行重点…","给待办事项做一次深度马杀鸡…",
  "正在把「原则上可以」翻译成人话…","神经元全速运转，风扇微微发烫…","把一堆零碎念头串成珍珠项链…","正在核对每个细节，拒绝一本正经胡说…",
  "翻开记忆抽屉第三层找参考…","把复杂度降维打击成一句话…","正在给时间线做对齐校准…","顺着线索摸过去，快抓到重点了…",
  "给蓝便签充能中，电量 99%…","正在从字里行间提取隐藏任务…","把模糊的灵感打磨成可执行清单…","正在对焦核心问题，别眨眼…",
  "把千头万绪梳成清爽的中分头…","正在给优先级做公平公正的裁判…","翻阅历史纪要，顺便擦亮镜片…","把冗长的铺垫先帮你过滤掉…",
  "正在计算最优路径，避开所有坑…","小清的折角微微一动，有了眉目…","把碎片信息拼成完整拼图…","正在把「回头聊聊」变成明确日期…",
  "给大脑做一次轻量级垃圾回收…","正在检索上下文里的关键伏笔…","把复杂流程折叠成极简三步…","正在推演下一步的连锁反应…",
  "替你把没说出口的需求也想到了…","正在给逻辑链条逐环拧紧螺丝…","把聊天记录里的重点一网打尽…","正在挑选最省你时间的那种答法…",
  "给思考引擎加了一勺灵感燃料…","正在核实事实，拒绝凭空捏造…","把杂乱的桌面瞬间整理成样板间…","正在给关键结论抛光打蜡…",
  "顺手帮你挡掉三条无关噪音…","正在把「尽快」换算成具体时间点…","给多巴胺和条理性找个平衡点…","正在仔细对照你之前的偏好规则…",
  "把长篇大论蒸馏成一滴精华…","正在连接两个看似无关的线索…","小清正踮着脚看你的项目文档…","把「好像说过」变成确凿依据…",
  "正在为你的下一个决定铺平跑道…","给思绪系上安全带，准备起飞…","正在把风险点一个个标成荧光色…","从记忆库里调出最趁手的模板…",
  "正在用放大镜检查有没有遗漏…","把多线程任务编织成顺滑单线程…","正在给方案做一轮内部头脑风暴…","替你先把弯路在脑子里走一遍…",
  "正在把散落的待办收进蓝便签里…","给这段回复去掉多余的客套话…","正在确认谁负责、何时交、怎么验…","把「大概齐」进化成「刚刚好」…",
  "正在默默消化刚才那段海量信息…","给推理过程加点清醒剂…","正在排查潜在冲突，防患未然…","把零散上下文缝合成一张地图…",
  "小清眯起眼睛，发现了关键突破口…","正在把大象优雅地切成可口小块…","给结论找一个站得住脚的理由…","正在比对不同方案的性价比…",
  "把堆积的信号排个轻重缓急…","正在把「看情况」变成清晰选项…","给这一页便签折一个完美 45 度角…","正在把废话文学反向翻译成干货…",
  "从历史踩坑记录里提取避雷针…","正在把你的风格偏好融进字里行间…","给思考进度条偷偷抹了点润滑油…","正在把分散在各处的进度拼起来…",
  "替你盯着那些快到期的隐形死线…","正在整理一份老板一眼能看懂的结论…","把纠结的问题掰开揉碎看清楚…","正在给每个步骤做可行性体检…",
  "小清正在脑内白板上疯狂连线…","把看似棘手的事拆成三件小事…","正在给语气调到「礼貌但直接」档…","从字缝里揪出那个被忽略的前提…",
  "正在核对前置依赖，防止卡脖子…","把「有空再说」温柔地安排上日程…","正在给灵感装上防跑偏护栏…","把海量背景压缩进三秒阅读体验…",
  "正在检查有没有更好更省事的做法…","给待验收清单逐条打上心理勾…","正在同步所有上下文，不漏半句…","把模糊的焦虑变成清晰的下一步…",
  "小清转了转眼珠，想到了更妙的写法…","正在给核心观点找最精准的动词…","把繁琐细节藏在背后，只留清清爽爽…","正在推敲措辞，争取一遍过稿…",
  "给时间颗粒度调到刚刚好…","正在把「大家看看」落实到具体人…","把历史反馈意见一条条对照核验…","正在用第一性原理拆解这件事…",
  "小清拍了拍便签纸，灵感就位…","正在把一团毛线理出最顺的那根头…","给复杂局势画一张极简作战图…","正在帮你的注意力做断舍离…",
  "把「下次一定」变成今天就能做完…","正在交叉验证两份材料里的说法…","给这份答复注入一点乔布斯式克制…","正在打捞沉在群聊底部的关键决定…",
  "把待办列表按紧迫度重新洗牌…","正在把大目标拆成今天可落地的一步…","小清正用蓝光扫描重点段落…","把冗长邮件拧干，只剩纯干货…",
  "正在模拟你读到第一句时的反应…","给逻辑漏洞悄悄贴上创可贴…","正在核对数据口径，确保前后一致…","把「挺急的」和「真急的」区分开…",
  "正在给你的精力预算精打细算…","从过往成功交付里借一点好运…","正在把零碎信息熬成一碗浓汤…","给每个结论配齐出处，心里有底…",
  "小清轻晃了一下脑袋，思路通畅…","正在把隐性成本拉到阳光底下…","把复杂选择收敛成「A 还是 B」…","正在给执行计划做防呆检查…",
  "替你把重复劳动悄悄打包消化…","正在把文档脉络捋成一根直线…","给大脑腾出内存，专心干这件大事…","正在寻找那个四两拨千斤的支点…",
  "把「先这样吧」升级成「就这么办」…","正在核对日程缝隙，帮你见缝插针…","小清把折角压了压，进入专注态…","把一堆待确认整理成一次问清…",
  "正在用极简主义修剪多余枝节…","给关键数字做一次二次复核…","正在把跨部门黑话译成清晰动作…","把散落的文件线索收束到同一处…",
  "正在为你的下一个里程碑校准罗盘…","给这段分析加一点洞见、减一点水分…","正在检查有没有忘了交代的边界条件…","把看似矛盾的需求找到最大公约数…",
  "小清偷偷比了个 OK，马上出炉…","正在把拖延症克星装进回复里…","给长链路任务画出最短闭环…","正在翻找你上次提过的那条铁律…",
  "把杂音静音，只保留真正有用的信号…","正在把想法从草图渲染成成品…","给每个行动项配好清晰的完成标准…","正在确认有没有更优雅的解法…",
  "把「以后再整理」现在就顺手搞定…","正在给你的待办宇宙建立秩序…","小清的思考泡泡正在咕嘟冒泡…","把散落的知识点连成一张星图…",
  "正在替你把关，避免返工两次…","给核心结论留出最显眼的 C 位…","正在把信息差抹平到零毫米…","把一团迷雾吹散，露出清晰路径…",
  "正在用侦探模式复盘前因后果…","给执行步骤排好最顺手的顺序…","正在检查时间冲突，绝不撞车…","把「随便吧」变成贴心推荐选项…",
  "小清正在给答案系上漂亮的蝴蝶结…","正在从十个角度里挑出最犀利那个…","把复杂现状浓缩成一眼可读摘要…","正在核实交付标准，争取一次验收…",
  "给你的专注力留出一块清净自留地…","正在把卡点拆解成可沟通的小问题…","把「再研究研究」推进到「可决策」…","正在把历史经验悄悄派上用场…",
  "小清正在认真打草稿，字迹很工整…","正在给思路做一次快速压力测试…","把看似遥远的目标拉到触手可及…","正在为这段回复减去最后三句废话…",
  "给关键节点装上温柔的提醒铃…","正在把零散的灵光一闪稳稳接住…","把混乱日程理成呼吸感满满的节奏…","正在核对人物关系和分工边界…",
  "小清眨了眨眼，找到了最妙的切入点…","正在把高价值动作置顶到第一行…","给每一个「为什么」配上扎实答案…","正在把待办压力转化为掌控感…",
  "把散落在各处的上下文汇成一条河…","正在对最终输出做一遍质检扫描…","给你的工作日腾出半小时喘息空间…","正在把「好像漏了啥」彻底查清…",
  "小清把蓝色便签擦得锃亮，准备交付…","正在给这份回答注入 100% 清晰度…","把复杂的技术细节讲得像聊天一样顺…","正在把零碎反馈汇总成行动清单…",
  "给下一步动作装上清晰的启动按钮…","正在做最后一轮逻辑闭环校验…","把一切化繁为简，马上呈上…","正在核对有没有更好的表达方式…",
  "小清深吸一口气，结论已经成型…","正在把最关键的那句话放到最前面…","把所有线索收网，大鱼上钩了…","正在把这份思考打磨到刚刚好…",
  "深夜也在陪你保持思路在线…","清晨第一缕思路正在加载中…","给创意和执行搭一座稳稳的桥…","正在把琐事清场，留出思考空间…",
  "把每一分钟都花在刀刃上…","正在替你把复杂世界折叠整齐…","小清已经记好重点，马上说给你听…","正在给答案做最后一次微调润色…",
  "把「有点乱」变成「原来如此」…","正在把你最关心的结果提炼出来…","思路已经对齐，正在组织清爽表达…","最后检查一遍细节，马上就来…"
];
const XB_QSEED={since:"",order:[]};
function xbThinkQuip(secs){
  const since=String((XB_CHAT.live||{}).since||"");
  if(XB_QSEED.since!==since||!XB_QSEED.order.length){
    XB_QSEED.since=since;
    const arr=XB_QUIPS.map((_,i)=>i);
    for(let i=arr.length-1;i>0;i--){ const j=Math.floor(Math.random()*(i+1)); [arr[i],arr[j]]=[arr[j],arr[i]]; }
    XB_QSEED.order=arr;
  }
  const slot=Math.floor(Math.max(0,secs)/3.5)%XB_QSEED.order.length;
  return XB_QUIPS[XB_QSEED.order[slot]];
}
function xbWorkHead(rows,secs,live,label=""){
  const read=rows.filter(r=>/^读 /.test(r)).length, find=rows.filter(r=>/^搜/.test(r)).length;
  const took=secs>=60?`${Math.floor(secs/60)} 分 ${secs%60} 秒`:`${secs} 秒`;
  return live?`<span class="xc-spin"></span><span class="xb-sr">正在工作…</span><span class="xc-quip">${esc(label||xbThinkQuip(secs))}</span><span class="xc-time">${Number.isFinite(secs)?secs+"s":""}</span>`
    :`${XI.layers}<span>${esc(label||"已处理")} ${took} · ${rows.length} 步${read?` · 读取 ${read} 个文件`:""}${find?` · 搜索 ${find} 次`:""}</span>${XI.chev}`;
}
function xbLiveInner(t=XB_CHAT.live||{},label=""){   // also the item drawer's own chat
  const bl=t.blocks||[], secs=t.since?Math.max(0,Math.round((Date.now()-Date.parse(t.since))/1000)):(label?null:0);
  const last=bl[bl.length-1], answer=last&&last.k==="text"?last.t:"";
  const rows=bl.filter(b=>b!==(answer?last:null)).map(b=>b.k==="step"?b.t:"「"+b.t.trim()+"」").filter(r=>r!=="「」");
  const work=`<div class="xc-work live"><div class="xc-wh">${xbWorkHead(rows,secs,true,label)}</div>${rows.length?`<div class="xc-wl">${xbWorkRows((label?rows:rows.slice(-5)),!answer)}</div>`:""}</div>`;
  return work+(answer?`<div class="xc-text">${chatText(answer)}<span class="xc-caret"></span></div>`:"")+(t.stopping?`<div class="xc-meta">正在停止…</div>`:"");
}
function xbMe(m,waiting){
  const files=(m.files||[]).length?`<div class="xc-files sent">${m.files.map(f=>xbFileChip(f)).join("")}</div>`:"";
  const editing=S.xbEdit===m.id;
  const q=waiting?`<div class="xc-q">${editing?`<span>✎ 正在下方输入框编辑…</span>`:`<button class="lnk" onclick="S.xbQ=S.xbQ==='${esc(m.id)}'?null:'${esc(m.id)}';render()">排队中 ↓</button>`}
    ${S.xbQ===m.id&&!editing?`<div class="xc-qm"><button onclick="xbEditStart('${esc(m.id)}')">编辑</button><button onclick="xbWithdraw('${esc(m.id)}')">取消发送</button></div>`:""}</div>`:"";
  return `<div class="xc-row me${waiting?" queued":""}"><div class="xc-mine">${m.kind==="thread"?`<div class="xc-who">${m.note?"记录":"给执行 AI"}</div>`:""}${files}${m.text?`<div class="xc-b">${chatText(m.text)}</div>`:""}${q}</div></div>`;
}
function itemLiveTurn(item){
  if(!item||!isWorking(item)) return "";
  const j=jobOf(item), steps=(j.steps?.length?j.steps:[j.step]).filter(Boolean).map(cleanStep);
  const turn={since:j.since,blocks:steps.map(t=>({k:"step",t}))};
  return `<div class="xc-row xb xc-stage">${brandIcon(j.driver,26)}<div class="xc-turn"><div class="xc-who">${esc(j.driver||"执行 AI")}</div>${xbLiveInner(turn,steps.length?"正在做…":"正在思考…")}</div></div>`;
}
// Both entrances show the same timeline. Combine a completed run with its last plain
// execution reply; retain questions, deliveries, actions and all original message IDs.
function itemTurnMessages(messages){
  const hidden=new Set(), replies=new Map();
  let run=null, reply=null, previous=null;
  const finish=()=>{
    if(!reply) return;
    hidden.add(run);
    replies.set(reply,{...reply,run});
  };
  for(const m of messages){
    if(run&&(m.kind==="item_run"||m.from==="me"||m.at>run.ended)){
      finish(); run=reply=previous=null;
    }
    if(m.kind==="item_run"){run=m.ended?m:null; continue;}
    if(!run||m.at<run.at||!m.at) continue;
    if(m.sender==="system") continue;
    if(m.model!==run.model||!m.text||m.ask||m.note||m.handoff||m.url||m.v||m.plan_round||m.undo){
      previous=null; continue;
    }
    if(m.kind==="thread"&&m.sender==="ai"){
      reply=m;
      if(previous&&!previous.kind&&previous.text===m.text) hidden.add(previous);
      previous=m;
    }else if(!m.kind&&m.from==="xiaobo"&&!m.failed&&!m.stopped&&!m.fallback&&!m.steps?.length&&!m.actions?.length&&!m.files?.length){
      // The chat log and item history can both echo the same words in one run.
      // Repeated words on a later turn or from a different AI remain independent.
      if(previous?.kind==="thread"&&previous.text===m.text) hidden.add(m);
      previous=m;
    }else previous=null;
  }
  finish();
  return messages.filter(m=>!hidden.has(m)).map(m=>replies.get(m)||m);
}
function finishedWork(m){
  const rows=(m.steps||[]).map(cleanStep);
  const label=({blocked:"遇到阻碍 · 处理了",failed:"未完成 · 处理了",released:"已退回队列 · 处理了",cancelled:"已停止 · 处理了"})[m.status]||"处理了";
  // the whole process (what it said, what it ran) stays in the AI's own conversation: read from there, this run's part
  const all=m.job?`<button class="lnk xc-all" data-job="${esc(m.job)}" onclick="event.preventDefault();event.stopPropagation();openTranscript(this.dataset.job,true)">完整过程</button>`:"";
  return rows.length?`<details class="xc-work"><summary class="xc-wh">${xbWorkHead(rows,m.seconds,false,label)}</summary><div class="xc-wl">${xbWorkRows(rows,false)}${all?`<div>${all}</div>`:""}</div></details>`:`<div class="xc-wh">${label} ${m.seconds} 秒${all?" · "+all:""}</div>`;
}
/* 读不到原对话（换了电脑、对话被清理）：留着的摘要，和去那个 AI 里看全文的按钮 */
function awayNote(o){
  if(!o) return "";
  const where=o.open_with==="link"?"打开原对话":o.open_with==="terminal"?"在终端中打开":`在 ${esc(CHAT_IN[o.open_with]||o.app||"原 AI")} 中打开`;
  return `<div class="xc-link xc-away"><span class="hint" style="margin:0">全文在 ${esc(o.app||"AI")} 的原对话里，这台电脑上读不到，上面是摘要。</span>${o.open_with?`<button class="btn" data-job="${esc(o.job)}" onclick="continueChat(this.dataset.job)">${where} ↗</button>`:""}</div>`;
}
const planMessage=m=>m.kind==="thread"&&m.from!=="me"&&(m.plan_round||m.model==="小清"&&/^(?:计划写好了，等你看一眼：|计划：)/.test(m.text));
function planMessageCard(m,item,v,latest,actionable){
  const old=v<latest, wait=actionable&&planWaits(item);
  const state=old?`旧版，已被 v${latest} 替代`:wait?"待你确认":item?.plan?.state==="ok"?(/^计划：/.test(m.text)?"直接执行":"已确认"):item?.plan?.state==="skipped"?"等待重新规划":["取消","完成"].includes(item?.status)?"事项已结束":"计划记录";
  const time=String(m.at||"").slice(5,16).replace("T"," ");
  const text=String(m.text||"").replace(/^(?:计划写好了，等你看一眼：|计划：)/,"");
  return `<article class="xc-plan${old?" past":""}" ${wait?`id="plan-${item.n}"`:""}><header><strong>执行计划</strong><span class="plan-version">v${v}</span>${m.plan_round&&m.model!=="小清"?`<span class="xc-who">${esc(m.model)}</span>`:""}<time datetime="${esc(m.at)}">${esc(time)}</time><span class="pill ${wait?"amber":old?"":"blue"}">${state}</span></header><div class="xc-plan-body">${chatText(text,item)}</div>${wait?routeView(item)+planActions(item):""}</article>`;
}
function xbHim(m,newest,item=null){
  const undoBtn=(u,undone)=>u&&u.round?`<button class="lnk" onclick="xbFolderUndo(${esc(JSON.stringify(u.rid))},${esc(JSON.stringify(u.round))})">撤销这一轮的改动</button>`   // what a run changed in a git folder
    :u&&u.kind&&u.v?`<button class="lnk" onclick="specUndo(${esc(JSON.stringify(u.kind))},${Number(u.v)})">撤销</button>`   // a memory template changed: take it back here
    :u&&u.memory?(undone?`<span class="hint" style="margin:0">已撤销</span>`:`<button class="lnk" onclick="xbMemUndo(${Number(u.memory)})">撤销</button>`):"";   // what the day's round changed in the memory
  if(m.sender==="system"||m.kind==="thread"&&m.model==="系统") return `<div class="xc-notice">${chatText(cleanStep(m.text),item)}${m.undo?" "+undoBtn(m.undo):""}</div>`;
  const rows=m.steps||[];
  const work=m.run?finishedWork(m.run):rows.length?`<details class="xc-work"><summary class="xc-wh">${xbWorkHead(rows,m.seconds||0,false)}</summary><div class="xc-wl">${xbWorkRows(rows,false)}</div></details>`:"";
  const shown=(m.actions||[]).filter(a=>!a.focus);
  const acts=shown.length?`<ul class="xc-acts">${shown.map(a=>`<li class="${a.ok?"":"bad"}">${a.ok?"✓":"!"} ${chatText(a.text)}${undoBtn(a.undo,a.undone)}</li>`).join("")}</ul>`:"";
  const body=m.failed?`<div class="xc-err"><span>!</span><div>${chatText(m.text||"")}</div></div>`:m.text?`<div class="xc-text">${chatText(cleanStep(m.text),item)}${m.undo?" "+undoBtn(m.undo):""}</div>`:"";
  const link=m.url?`<div class="xc-link"><a class="btn${m.v?" pri":""}" href="${esc(m.url)}" target="_blank" rel="noopener">${m.v?`打开文档 v${m.v}`:"查看原文"} ↗</a>${m.confirm?`<span class="hint" style="margin:0">待你确认：${esc(m.confirm)}</span>`:""}</div>`:"";
  const ok=shown.length&&shown.every(a=>a.ok);
  const own=m.kind==="thread";   // said on the item itself (the working AI, system, Jira), woven in by the server
  const face=(own||item)&&m.model&&m.model!=="小清"?brandIcon(m.sender==="jira"?"jira":(m.driver||m.model),26):own?xbAv("idle"):!newest?`<span class="xb-face"></span>`:m.failed?xbAv("oops"):ok?xbOnce("happy"):xbLive("xb-av");
  return `<div class="xc-row xb${own?" xc-th":""}${m.ask?" xc-ask":""}">${face}<div class="xc-turn">${own?`<div class="xc-who">${esc(m.model||"")}</div>`:""}${work}${m.fallback?`<div class="xc-notice">${esc(m.fallback)}</div>`:""}${body}${awayNote(m.open)}${link}${acts}
    <div class="xc-bar">${m.text&&!m.failed?`<button onclick="xbCopy('${esc(m.id||"")}')" title="复制">${XI.copy}</button>`:""}<span>${m.stopped?"已停止 · ":""}${m.model?esc(m.model)+" · ":""}${esc(String(m.at||"").slice(5,16).replace("T"," "))}</span></div></div></div>`;
}
function xbMenuItems(){
  const q=String((S.xbMenu||{}).q||"").trim().toLowerCase();
  const items=(D&&D.items||[]).filter(i=>!["完成","取消"].includes(i.status)).filter(i=>!q||String(i.n).includes(q.replace(/^#/,""))||String(i.title||"").toLowerCase().includes(q))
    .sort((a,b)=>b.n-a.n).slice(0,8).map(i=>({kind:"item",n:i.n,label:`#${i.n} ${i.title||""}`,hint:i.status||""}));
  const add=!q||"添加文件图片附件".includes(q)?[{kind:"file",label:"添加文件或图片…"}]:[];
  const linked=byN(S.item)||(D.items||[]).find(i=>i.rid===XB_CHAT.conv?.item);
  if(linked&&S.xbMenu&&!S.xbMenu.at&&(!q||"仅记备注".includes(q))) add.push({kind:"note",n:linked.n,label:"仅记备注"});
  return [...add,...items];
}
function xbMenuList(){
  const list=xbMenuItems(), sel=Math.min((S.xbMenu||{}).sel||0,Math.max(0,list.length-1));
  const row=(x,k)=>`<button class="xc-mi${k===sel?" on":""}" onmousedown="event.preventDefault()" onclick="xbPick(${k})">${x.kind==="file"?XI.clip:XI.item}<span>${esc(x.label)}</span>${x.hint?`<i>${esc(x.hint)}</i>`:""}</button>`;
  const head=t=>`<div class="xc-mh">${t}</div>`;
  const files=list.filter(x=>x.kind!=="item"), items=list.filter(x=>x.kind==="item");
  return (files.length?head("添加")+files.map(x=>row(x,list.indexOf(x))).join(""):"")+(items.length?head("事项")+items.map(x=>row(x,list.indexOf(x))).join(""):"")
    +(list.length?"":`<div class="xc-mh">未找到匹配事项</div>`)
    +(S.xbMenu&&!S.xbMenu.at?`<div class="xc-mf"><button class="lnk" onmousedown="event.preventDefault()" onclick="xbSwapPref()">${xbPref()==="mod"?"⌘↩ 发送，Enter 换行":"Enter 发送，Shift+Enter 换行"}</button></div>`:"");
}
function xbJobRow(i,named){   // one item's AI progress (step, how long), its question for you, or its plan waiting; "" when none. named: with its number and title
  const c=isWorking(i)&&jobOf(i), step=c&&String(c.step||""), ph=step&&step.match(/^(\d+\s*\/\s*\d+)\s*(.*)$/), ask=!c&&blockedAI(i);
  const pj=!c&&LIVE&&((D.worker&&D.worker.doing)||[]).find(d=>d.kind==="plan"&&d.n===i.n);
  const heard=!c&&!pj&&heardBack(i);
  const dvs=(D.deliverables||{})[i.n]||[], review=!c&&!pj&&i.status==="待验收"&&dvs[dvs.length-1];
  if(c||pj) delete XB_KICK[i.n];   // the real state is here   // 小清 (re)writing its plan: new words from the owner make the old one stale
  const what=c?`<span class="xc-job-dot"></span><b>${esc(c.driver||"AI")} 执行中</b>${ph?`<span class="xc-job-ph">第 ${esc(ph[1].replace(/\s/g,""))} 步</span>${esc(ph[2])}`:esc(step||"开工了")}${c.minutes?`<span class="xc-job-t">· ${c.minutes} 分钟</span>`:""}`
    :xbKicked(i)?`<span class="xc-job-dot"></span><b>已收到</b>${planWaits(i)||(i.plan&&i.plan.state!=="ok")?"小清马上按你的话重写计划":"AI 马上开始"}`
    :pj?`<span class="xc-job-dot"></span><b>${esc(pj.driver||"小清")} 在写计划</b>${esc(pj.step&&pj.step!=="领到了"?pj.step:"写好后完整计划会出现在对话里")}${pj.minutes?`<span class="xc-job-t">· ${pj.minutes} 分钟</span>`:""}`
    :handedOver(i)?`<span class="xc-job-dot wait"></span><b>${TERM.status.handed}</b>${esc(i.handed?.next||"")}`
    :heard?`<span class="xc-job-dot ask"></span><b>对方已回复</b>${esc(heard.driver||"")}　状态没动，看完决定`
    :ask?`<span class="xc-job-dot ask"></span><b>AI 在等你答复</b>`
    :review?`<span class="xc-job-dot wait"></span><b>AI 已交付，待你验收</b>${esc(String(review.summary||"").slice(0,40))}`
    :planWaits(i)?`<span class="xc-job-dot wait"></span><b>计划等你确认</b>`:"";
  if(!what||!named&&planWaits(i)&&!c&&!pj&&!ask&&!xbKicked(i)||!named&&handedOver(i)&&!c&&!pj&&!xbKicked(i)
     ||!named&&(heard||review)&&!ask&&!xbKicked(i)) return "";   // in the item the card above says it (and holds its buttons)
  // the same 答复… / 不用等，继续 as the list row; its answer box opens here (at "xbc" in 小清's chat, "xbi" in the item's), not in the row
  const doc=review&&review.url?`<a class="btn pri" href="${esc(review.url)}" target="_blank" rel="noopener" onclick="event.stopPropagation()">打开文档 v${review.v} ↗</a>`:"";
  const acts=(ask||planWaits(i)||handedOver(i)||review)&&!c&&!pj&&!xbKicked(i)?`<div class="xc-job-acts">${handedOver(i)?chatOnBtn(handedChat(i),"btn pri"):""}${doc}${stepButtons(i).map(b=>btn(i,b)).join("")}</div>${inlineForm(i,named?"xbc":"xbi")}`:"";
  const kept=heard?`<div class="xc-job-q">${esc(String(heard.text||"").slice(0,160))}</div><div class="xc-job-acts">${btn(i,[TERM.act.unblock,"cont","pri"])}<button class="btn" onclick="event.stopPropagation();keepWaiting(${i.n})">继续等</button></div>`:"";
  const q=(ask?`<div class="xc-job-q">${esc(i.blocker||"")}</div>`:"")+acts+kept;
  const head=named?`<span class="xc-job-n">#${i.n}</span><span class="xc-job-ti">${esc(String(i.title||"").slice(0,24))}</span>`:"";
  return `<div class="xc-job${named?"":" here"}${acts||kept?" ask":""}${ask||heard?" red":""}" data-msg="${named?"xbc":"xbi"}"${named?` role="button" tabindex="0" onclick="openItem(${i.n},true)" onkeydown="if(event.key==='Enter'&&event.target===this)openItem(${i.n},true)"`:""}>${head}<span class="xc-job-w">${what}</span>${q}</div>`;
}
/* above the box: the items this conversation is about, while AI works on them (step, how long) or their plan waits for you */
function xbJobs(ms,linked=null){
  const ns=[], add=n=>{ n=+n; if(n&&!ns.includes(n)&&byN(n)) ns.push(n); };
  const rid=(XB_CHAT.conv||{}).item; if(rid) add(((D.items||[]).find(i=>i.rid===rid)||{}).n);
  for(const m of ms.slice(-6).reverse()) for(const t of [m.text||"",...(m.actions||[]).map(a=>a.text||"")]) for(const x of String(t).matchAll(/#?(\d{1,5})\b/g)) if(/^#/.test(x[0])||t.startsWith("已照办："+x[1])) add(x[1]);
  const rows=ns.filter(n=>n!==linked?.n).map(byN).map(i=>xbJobRow(i,true)).filter(Boolean).slice(0,3);
  return rows.length?`<div class="xc-jobs">${rows.join("")}</div>`:"";   // ponytail: refreshed with the page's own state (every few seconds), not its own poll
}
function xiaoboPage(){
  if(!XB_CHAT.loaded) setTimeout(loadChat,0);
  if(S.xbWork){
    const wp=xbWorkPane();
    if(wp) return `<div class="xcl">${xbSide()}<div class="xc-main">${wp}</div></div>`;
  }
  return `<div class="xcl">${xbSide()}<div class="xc-main">${xbHead()}${conversationPane()}</div></div>`;
}
/* 小清的聊天区：小清对话页和事项详情共用这一份（思考过程、切换模型、停止、附件、排队、改写都一样）。
   i：事项详情里用，这件事自己的对话——说第一句时才在小清的对话列表里出现。 */
const outgoingBusy=new Set();
function outgoingCard(i,slot){
  const r=i[slot==="notice"?"draft_notice":"draft_reply"];
  if(!r)return "";
  const notice=slot==="notice",who=esc(r.name||"发起人"),key=slot+"-"+i.n;
  if(["sent","dropped"].includes(r.status)&&XB_CHAT.messages?.some(m=>m.outgoing_slot===(notice?"notify":"reply")))return "";
  if(r.status==="dropped")return `<div class="xc-system">已决定${notice?"不发群通知":"不用回复 "+who}</div>`;
  if(r.status==="sent")return `<div class="xc-system">已${notice?"发出群通知":"回复 "+who} · ${esc(r.text)}</div>`;
  const pending=r.status==="unconfirmed", args=`${i.n},'${slot}'`, disabled=outgoingBusy.has(key)?"disabled":"";
  const send=pending||!r.where?"":r.compose?`<a class="btn pri" href="${esc(r.compose)}" onclick="this.href=outgoingMail(${args})">${esc(r.where)}</a>`:`<button class="btn pri" ${disabled} onclick="outgoingAct(${args},'send')">${esc(r.where)}</button>`;
  return `<section class="xc-outgoing"><strong>${notice?"可以这样在群里答复":"可以这样回复"} ${who}</strong>
    <textarea id="${key}" data-draft="${key}" rows="3" aria-label="回复正文">${esc(r.text)}</textarea>
    ${pending?'<p>未收到发送回执，请先核对原会话。</p>':""}<div class="acts">${send}<button class="btn" onclick="outgoingAct(${args},'copy')">复制</button><button class="btn ghost" ${disabled} onclick="outgoingAct(${args},'drop')">${notice?"不用通知":"不用回"}</button></div></section>`;
}
function outgoingMail(n,slot){
  const r=byN(n)?.draft_reply;
  return r?.compose?r.compose+"&body="+encodeURIComponent($("#"+slot+"-"+n)?.value??r.text):"";
}
async function outgoingAct(n,slot,action){
  const i=byN(n),r=i?.[slot==="notice"?"draft_notice":"draft_reply"];
  if(!r)return;
  const key=slot+"-"+n,text=($("#"+key)?.value??r.text).trim();
  if(action==="copy"){
    try{await navigator.clipboard.writeText(text);toast("已复制");}catch{toast("请选中回复正文复制");}
    return;
  }
  if(outgoingBusy.has(key))return;
  if(action==="send"&&!text)return toast("请填写回复正文");
  if(!LIVE&&action==="send")return toast("演示模式不会发送消息");
  outgoingBusy.add(key);
  try{
    if(LIVE)await api("/api/"+slot+"/"+action,{rid:i.rid,text,version:r.version},40000);
    r.status=action==="send"?"sent":"dropped"; drafts.delete(key); render();
  }catch(e){toast(e.message||"操作失败，请刷新后核对");}
  finally{outgoingBusy.delete(key);if(LIVE)await load();}
}
function conversationPane(item=null){
  if(item) xbForItem(item);
  return xbChatCol(item);
}
function xbChatCol(i=null){
  S.xbFiles=S.xbFiles||[];
  const linked=i||(D.items||[]).find(it=>it.rid&&it.rid===XB_CHAT.conv?.item);
  const ms=linked?itemTurnMessages(XB_CHAT.messages||[]):XB_CHAT.messages||[], now=new Set(((XB_CHAT.live||{}).answers)||[]), waiting=new Set((XB_CHAT.queued||[]).filter(id=>!now.has(id)&&(XB_CHAT.thinking||XB_CHAT.paused)));
  const hello=`<div class="xc-hello">${xbLive("xb-av big")}<b>你好，我是小清</b><p>交由 AI 的事项，我会先梳理背景并制定计划，完成后自动核对再交给你验收。你可以随时询问进度，或直接让我调整计划、新建事项、记录偏好规则。</p>
    <div class="chips">${XB_TRY.map(t=>`<button class="chip" onclick="xbTry(${esc(JSON.stringify(t))})">${esc(t)}</button>`).join("")}</div></div>`;
  const liveRow=XB_CHAT.thinking?`<div class="xc-row xb xc-stage">${xbAv("thinking","stage-av")}<div class="xc-turn">${XB_CHAT.live?.model?`<div class="xc-who">${esc(XB_CHAT.live.model)}</div>`:""}<div id="xc-live">${xbLiveInner()}</div></div></div>`:"";
  const newest=XB_CHAT.thinking?null:[...ms].reverse().find(m=>m.from==="xiaobo");
  const plans=ms.filter(planMessage), latest=Math.max(plans.length,linked?.plan?.rounds||0,...plans.map(m=>m.plan_round||0));
  const current=plans.findLast(m=>m.current_plan&&(!m.plan_round||!linked?.plan?.rounds||m.plan_round===linked.plan.rounds))||plans.findLast(m=>m.plan_round&&m.plan_round===linked?.plan?.rounds);
  const pending=!current&&linked&&planWaits(linked)?planPending(linked):"";
  const needsReply=linked&&!isWorking(linked)&&blockedAI(linked);
  const askAt=needsReply&&ms.findLast(m=>m.ask&&m.text==="等你答复："+linked.blocker);
  const replyActions=needsReply?`<div class="xc-reply-acts">${stepButtons(linked).map(b=>btn(linked,b)).join("")}</div>${inlineForm(linked,i?"xbi":"xbc")}`:"";
  const lastHand=linked&&handedOver(linked)&&!linked.handed?.returned?ms.findLast(m=>m.handoff):null;
  const one=m=>{
    if(m.outgoing_slot)return `<div class="xc-system">${esc(m.text)}</div>`;
    if(m===lastHand){   // 交给你接着聊: right on that line, open the conversation, pick a direction, or say it is settled
      const A=TERM.act;
      return xbHim(m,m===newest)+`<div class="xc-hand">${chatOnBtn(handedChat(linked),"btn pri")}${btn(linked,[A.chatDone,"chat_done",""])}</div>${choiceChips(linked,linked.handed?.choices,true)}`;
    }
    if(m===askAt) return xbHim(m,m===newest,linked)+replyActions;
    if(m.kind==="item_run")return `<div class="xc-row xb">${brandIcon(m.model,26)}<div class="xc-turn"><div class="xc-who">${esc(m.model)}</div>${finishedWork(m)}</div></div>`;
    if(planMessage(m)){
      const v=m.plan_round||latest-plans.length+plans.indexOf(m)+1;
      return planMessageCard(m,linked,v,latest,!!linked&&m===current);
    }
    return m.from==="me"?xbMe(m,waiting.has(m.id)):xbHim(m,m===newest,linked);
  };
  // the words being answered come before the live turn; words sent since then wait below it
  const before=ms.filter(m=>!waiting.has(m.id)), after=ms.filter(m=>waiting.has(m.id));
  const ask=!linked&&!i&&LIVE&&!xbAllowed()?`<div class="ob-allow" style="margin:0 0 4px">${xbAv("curious")}<div><b>授权小清了解你的工作</b><div class="hint" style="margin:4px 0 0">小清需只读访问本机项目目录与其他 AI 对话，以提升规划与交付准确度。所有数据仅在本地处理。</div></div><button class="btn pri" onclick="xbAllow(true)">全部授权</button></div>`:"";
  const paused=XB_CHAT.paused&&!XB_CHAT.thinking?`<div class="xc-paused">${xbAv("sleepy")}<span>已暂停，队列中剩余 ${after.length||""} 条消息暂不发送</span><button class="btn" onclick="xbResume()">继续发送</button></div>`:"";
  const chipN=S.xbN?`<span class="xc-ref">#${S.xbN} ${esc(String((byN(S.xbN)||{}).title||"").slice(0,16))}<button class="xc-x" onclick="S.xbN=null;render()" aria-label="不带这件事">×</button></span>`:"";
  const files=S.xbFiles.length||chipN?`<div class="xc-files" id="xc-files">${chipN}${S.xbFiles.map((f,k)=>xbFileChip(f,k)).join("")}</div>`:`<div id="xc-files"></div>`;
  const menu=S.xbMenu?`<div class="xc-menu">${S.xbMenu.at?"":`<input id="xbq" data-draft="xb-q" placeholder="搜索事项" autocomplete="off" oninput="S.xbMenu.q=this.value;S.xbMenu.sel=0;putHTML('#xc-ml',xbMenuList())" onkeydown="xbMenuKey(event)">`}<div id="xc-ml">${xbMenuList()}</div></div>`:"";
  const edit=S.xbEdit?`<button class="xc-cancel" onmousedown="event.preventDefault()" onclick="xbEditCancel()" title="取消编辑（Esc）">×</button>`:"";
  const ph=i||XB_CHAT.conv?.item?"和小清聊这件事…":ms.length?"继续对话…":"向小清提问或下达指令（输入 #编号 或 @ 关联事项）";
  const empty=!ms.length&&!XB_CHAT.thinking;
  const status=linked&&!askAt?replyState(linked)+(needsReply?replyActions:""):"";
  const review=deliveryReview(linked);
  const relatedActions=!review&&!i&&linked&&!needsReply&&!planWaits(linked)&&!isWorking(linked)?xbJobRow(linked,true):"";
  const tail=pending+itemLiveTurn(linked)+status+relatedActions+(linked?outgoingCard(linked,"reply")+outgoingCard(linked,"notice"):"");
  const scroll=`<div class="xc-scroll"><div class="xc${empty&&!i?" empty-chat":" has-msg"}">${ask}${ms.length?before.map(one).join("")+liveRow+after.map(one).join(""):(i||XB_CHAT.conv?.item?"":hello)+liveRow}${tail}</div></div>`;
  // in an item the box sits outside the messages, straight in the pane: it stays at the bottom however long the item's details above get
  return (i?`<div class="d-body d-chat">${scroll}</div>`:scroll)+`
    <div class="xc-foot${i?" d-foot":""}">${paused}${xbJobs(ms,linked)}${review}<div class="xc-wrap">${menu}
      <div class="xc-card${XB_CHAT.thinking?" busy":""}${S.xbEdit?" editing":""}" ondragenter="xbDrag(event,1)" ondragover="event.preventDefault()" ondragleave="xbDrag(event,-1)" ondrop="xbDropFiles(event)" onclick="xbBlank(event)">
        ${files}<textarea id="xbbox" data-draft="${xbDK()}" rows="1" placeholder="${esc(ph)}" onpointerdown="xbToEnd()" oninput="xbInput(this)" onkeydown="xbKey(event)" onpaste="xbPaste(event)"></textarea>
        <div class="xc-tools"><div class="l"><button class="xc-plus${S.xbMenu&&!S.xbMenu.at?" on":""}" onmousedown="event.preventDefault()" onclick="xbMenuToggle()" title="更多操作" aria-label="操作菜单">${XI.plus}</button></div>
          <div class="r">${xbModelBtn()}${edit}<button class="xc-stop2" onmousedown="event.preventDefault()" onclick="xbStop()" title="停止生成">${XI.stop}</button><button class="xc-send" onmousedown="event.preventDefault()" onclick="xbPrimary()">${XI.send}${XI.stop}${XI.ok}</button></div></div>
        <input type="file" id="xbfile" multiple hidden onchange="xbAddFiles(this.files);this.value=''">
      </div></div></div>`;
}
/* after each redraw: the box fits its words and the buttons match what is in it */
function xbAfter(){ const b=$("#xbbox"); if(b){ xbGrow(b); xbSync(); } if(S.xbMenu&&!S.xbMenu.at&&document.activeElement?.id!=="xbq") $("#xbq")?.focus(); }
function xbGrow(b){ if(!b.style) return; b.style.height="auto"; b.style.height=Math.min(Math.max(b.scrollHeight,22),186)+"px"; }
function xbHas(){ return !!(($("#xbbox")||{}).value||"").trim()||(S.xbFiles||[]).some(f=>!f.err); }
function xbSync(){
  const card=document.querySelector(".xc-card"), send=document.querySelector(".xc-send"); if(!card?.classList||!send) return;
  const has=xbHas(); card.classList.toggle("has",has);
  const pref=xbPref()==="mod"?"⌘↩":"Enter";
  send.title=S.xbEdit?"保存编辑（回车）":XB_CHAT.thinking&&!has?"停止生成":XB_CHAT.thinking?`排队发送 · ${pref}`:`发送消息 · ${pref}`;
  send.disabled=!S.xbEdit&&!has&&!XB_CHAT.thinking;
}
function xbBlank(e){ if(e.target.classList?.contains("xc-card")||e.target.classList?.contains("xc-tools")){ const b=$("#xbbox"); if(b){ b.focus(); b.setSelectionRange(b.value.length,b.value.length); } } }
function xbInput(b){
  xbGrow(b); xbSync(); drafts.set(xbDK(),b.value);
  if(Date.now()-(xbInput.t||0)>9000&&!XB_LIFE.act){ xbInput.t=Date.now(); xbReact("curious"); }   // it watches you type
  if(XB_HIST.i>=0&&b.value!==XB_HIST.shown) XB_HIST.i=-1;
  const before=b.value.slice(0,b.selectionStart), at=before.match(/(?:^|\s)@([^\s@]*)$/);   // 「@」 picks an item, like Cindy
  if(at){ const had=!!S.xbMenu; S.xbMenu={at:true,q:at[1],sel:had?S.xbMenu.sel||0:0}; had?putHTML("#xc-ml",xbMenuList()):render(); }
  else if(S.xbMenu&&S.xbMenu.at){ S.xbMenu=null; render(); }
}
function xbKey(e){
  const b=e.target;
  if(e.isComposing||e.keyCode===229) return;   // the input method is still choosing characters
  if(S.xbMenu&&S.xbMenu.at&&xbMenuNav(e)) return;
  if(e.key==="Escape"){ if(S.xbMenu){ S.xbMenu=null; render(); } else if(S.xbEdit) xbEditCancel(); else if(XB_CHAT.thinking) xbStop(); e.preventDefault(); return; }
  if(e.key==="Enter"){
    const mod=e.metaKey||e.ctrlKey, plain=!mod&&!e.shiftKey&&!e.altKey;
    if((xbPref()==="enter"&&(plain||mod))||(xbPref()==="mod"&&mod)){ e.preventDefault(); if(!e.repeat) xbPrimary(true); }
    return;
  }
  const mine=(XB_CHAT.messages||[]).filter(m=>m.from==="me"&&m.text).map(m=>m.text).reverse();
  const browsing=b.value===""||(XB_HIST.i>=0&&b.value===XB_HIST.shown);
  if(e.key==="ArrowUp"&&browsing&&XB_HIST.i<mine.length-1){ e.preventDefault(); if(XB_HIST.i<0) XB_HIST.saved=b.value; XB_HIST.i++; xbShow(b,mine[XB_HIST.i]); }
  else if(e.key==="ArrowDown"&&XB_HIST.i>=0&&b.value===XB_HIST.shown){ e.preventDefault(); XB_HIST.i--; xbShow(b,XB_HIST.i<0?XB_HIST.saved:mine[XB_HIST.i]); }
}
function xbShow(b,t){ b.value=t; XB_HIST.shown=t; drafts.set(xbDK(),t); xbGrow(b); xbSync(); b.setSelectionRange(t.length,t.length); }
function xbMenuNav(e){
  const n=xbMenuItems().length; if(!n&&e.key!=="Escape") return false;
  if(e.key==="ArrowDown"||e.key==="ArrowUp"){ e.preventDefault(); S.xbMenu.sel=((S.xbMenu.sel||0)+(e.key==="ArrowDown"?1:-1)+n)%n; putHTML("#xc-ml",xbMenuList()); return true; }
  if(e.key==="Enter"||e.key==="Tab"){ e.preventDefault(); xbPick(Math.min(S.xbMenu.sel||0,n-1)); return true; }
  if(e.key==="Escape"){ e.preventDefault(); S.xbMenu=null; render(); $("#xbbox")?.focus(); return true; }
  return false;
}
function xbMenuKey(e){
  if(e.isComposing||e.keyCode===229) return;
  if(e.key==="Backspace"&&!e.target.value){ e.preventDefault(); S.xbMenu=null; render(); $("#xbbox")?.focus(); return; }
  xbMenuNav(e);
}
function xbMenuToggle(){ S.xbMenu=S.xbMenu&&!S.xbMenu.at?null:{q:"",sel:0}; drafts.set("xb-q",""); render(); if(!S.xbMenu) $("#xbbox")?.focus(); }
function xbPick(k){
  const x=xbMenuItems()[k], b=$("#xbbox"), at=S.xbMenu&&S.xbMenu.at; S.xbMenu=null; if(!x||!b) return render();
  if(x.kind==="note"){render();return sendNote(false,x.n);}
  let v=b.value, pos=b.selectionStart??v.length;
  if(at){ const m=v.slice(0,pos).match(/@([^\s@]*)$/); if(m){ v=v.slice(0,pos-m[0].length)+v.slice(pos); pos-=m[0].length; } }
  if(x.kind==="item"){ const ins=(pos>0&&!/\s/.test(v[pos-1])?" ":"")+`#${x.n} `; v=v.slice(0,pos)+ins+v.slice(pos); pos+=ins.length; }
  b.value=v; drafts.set(xbDK(),v); render(); const nb=$("#xbbox"); if(nb){ nb.focus(); nb.setSelectionRange(pos,pos); }
  if(x.kind==="file") $("#xbfile")?.click();
}
function xbSwapPref(){ try{ localStorage.setItem("xb.send",xbPref()==="mod"?"enter":"mod"); }catch(e){} putHTML("#xc-ml",xbMenuList()); xbSync(); }
/* files and pictures: from 「+」, pasted, or dropped on the box; each goes up at once and is sent with the words */
function xbAddFiles(list){
  for(const f of Array.from(list||[])){
    const image=/^image\//.test(f.type), name=image&&/^image\.\w+$/.test(f.name)?`截图-${new Date().toTimeString().slice(0,8).replace(/:/g,"")}.${f.name.split(".").pop()}`:f.name;
    const entry={name,size:f.size,image,url:image?URL.createObjectURL(f):"",busy:true};
    S.xbFiles.push(entry);
    if(!f.size){ Object.assign(entry,{busy:false,err:"文件内容为空"}); continue; }
    if(f.size>XB_MB*1048576){ Object.assign(entry,{busy:false,err:`超过 ${XB_MB} MB`}); continue; }
    if(!LIVE){ Object.assign(entry,{busy:false,path:"demo/"+name}); continue; }
    fetch("/api/xiaobo/file",{method:"POST",headers:{"X-Xinxiang-Token":TOKEN,"X-Name":encodeURIComponent(name)},body:f})
      .then(r=>r.json().then(d=>{ if(!r.ok) throw new Error(d.reply||"上传失败"); entry.path=d.file.path; }))
      .catch(e=>{ entry.err=e.message||"上传失败"; }).finally(()=>{ entry.busy=false; xbFilesRedraw(); });
  }
  xbFilesRedraw();
}
function xbFilesRedraw(){ if(!$("#xc-files")) return; render(); xbSync(); }
function xbDrop(k){ const f=S.xbFiles[k]; if(f&&f.url) URL.revokeObjectURL(f.url); S.xbFiles.splice(k,1); xbFilesRedraw(); $("#xbbox")?.focus(); }
function xbPaste(e){ const fs=e.clipboardData&&e.clipboardData.files; if(fs&&fs.length){ e.preventDefault(); xbAddFiles(fs); } }
function xbDrag(e,d){ e.preventDefault(); const c=e.currentTarget; c._n=Math.max(0,(c._n||0)+d); c.classList.toggle("drop",c._n>0); }
function xbDropFiles(e){ e.preventDefault(); const c=e.currentTarget; c._n=0; c.classList.remove("drop"); if(e.dataTransfer&&e.dataTransfer.files&&e.dataTransfer.files.length) xbAddFiles(e.dataTransfer.files); }
function xbTry(t){ drafts.set(xbDK(),t); render(); const b=$("#xbbox"); if(b){ b.value=t; b.focus(); xbGrow(b); xbSync(); } }
function askXiaobo(n){ go("xiaobo"); S.xbN=n; render(); setTimeout(()=>$("#xbbox")?.focus(),50); }
function xbCopy(id){ const m=(XB_CHAT.messages||[]).find(x=>x.id===id); if(!m) return; navigator.clipboard?.writeText(m.text||"").then(()=>toast("已复制"),()=>toast("复制失败")); }
function xbPrimary(fromKey){
  if(S.xbEdit) return xbEditSave();
  if(XB_CHAT.thinking&&!xbHas()) return fromKey?null:xbStop();
  return xbSend();
}
async function xbSend(preset){
  const epoch=xbEpoch, draft=xbDK(), target=xbReq(), box=$("#xbbox");
  const text=(preset??box?.value??"").trim(), files=preset?[]:(S.xbFiles||[]).filter(f=>!f.err);
  xbRead++; S.viewingPlan=null;
  if(!text&&!files.length) return box?.focus();
  if(files.some(f=>f.busy)) return toast("附件上传中，请稍候");
  const n=preset?null:S.xbN;
  if(!preset){ if(box) box.value=""; drafts.delete(draft); S.xbN=null; S.xbFiles=[]; S.xbMenu=null; XB_HIST.i=-1; }
  const mine={id:"local-"+Date.now(),from:"me",text,at:new Date().toISOString(),files:files.map(f=>({name:f.name,size:f.size,image:f.image,url:f.url,path:f.path}))};
  if(XB_CHAT.thinking) XB_CHAT.queued=[...(XB_CHAT.queued||[]),mine.id];
  XB_CHAT.messages=[...(XB_CHAT.messages||[]),mine]; XB_CHAT.thinking=true; XB_CHAT.paused=false; render(); xbToEnd(); box?.focus?.();
  if(!LIVE){ setTimeout(()=>{ if(epoch!==xbEpoch) return; XB_CHAT.messages.push({id:"x"+Date.now(),from:"xiaobo",text:"（演示模式）已收到。连接本地服务后，我将为你查询进度或执行指令。",actions:[]}); XB_CHAT.thinking=false; XB_CHAT.queued=[]; render(); },600); return; }
  try{
    const r=await api("/api/xiaobo",{op:"say",text,...(n?{n}:{}),files:files.map(f=>f.path),...target});
    if(epoch!==xbEpoch){ if(S.view==="xiaobo"||S.item) loadChat(); return; }
    xbRead++; xbTake(r);
  }catch(e){
    if(!preset&&!drafts.get(draft)){
      drafts.set(draft,text);
      if(epoch===xbEpoch){ const b=$("#xbbox"); if(b) b.value=text; S.xbFiles=files; S.xbN=n; }
      else xbUnsent.set(draft,{files,ref:n});
    }
    toast(e.message||"发送失败");
    if(epoch!==xbEpoch) return;
    XB_CHAT.messages=XB_CHAT.messages.filter(m=>m!==mine); XB_CHAT.thinking=!!XB_CHAT.live;
  }
  render(); xbToEnd(); clearTimeout(loadChat.h); loadChat.h=setTimeout(loadChat,700);
}
async function xbOp(body,fail){
  if(!LIVE) return;
  const epoch=xbEpoch;
  try{ const r=await api("/api/xiaobo",body); if(epoch===xbEpoch){ xbRead++; xbTake(r); return true; } }catch(e){ toast(e.message||fail); }
}
async function xbMemUndo(id){   // one change the day's round of sorting made in the memory (the same as 记忆 → 近期自动记录)
  if(!LIVE) return toast("演示模式下暂不支持修改");
  try{ await api("/api/memory/undo",{id}); toast("已撤销，记忆已恢复原状"); loadChat(); }
  catch(e){ toast(e.message||"撤销失败"); }
}
async function xbFolderUndo(rid,round){   // only the files this run changed; the owner's own uncommitted changes stay
  if(!LIVE) return toast("演示模式下暂不支持修改");
  try{ const r=await api("/api/folder/undo",{record_id:rid,round}); toast(r.reply||"已撤销"); loadChat(); }
  catch(e){ toast(e.message||"撤销失败"); }
}
async function xbStop(){
  if(!LIVE){ XB_CHAT.thinking=false; XB_CHAT.live=null; return render(); }
  await xbOp({...{op:"stop"},...xbReq()},"停止失败"); render(); clearTimeout(loadChat.h); loadChat.h=setTimeout(loadChat,500);
}
async function xbResume(){ await xbOp({...{op:"resume"},...xbReq()},"恢复发送失败"); render(); clearTimeout(loadChat.h); loadChat.h=setTimeout(loadChat,700); }
async function xbWithdraw(id){
  S.xbQ=null; if(!LIVE){ XB_CHAT.messages=XB_CHAT.messages.filter(m=>m.id!==id); return render(); }
  await xbOp({op:"withdraw",id,...xbReq()},"撤回失败"); render();
}
function xbEditStart(id){
  const m=(XB_CHAT.messages||[]).find(x=>x.id===id); if(!m) return;
  S.xbQ=null; S.xbEdit=id; S.xbEditSaved=drafts.get(xbDK())||""; drafts.set(xbDK(),m.text||""); render();
  const b=$("#xbbox"); if(b){ b.value=m.text||""; b.focus(); xbGrow(b); }
}
function xbEditCancel(){ S.xbEdit=null; drafts.set(xbDK(),S.xbEditSaved||""); render(); const b=$("#xbbox"); if(b){ b.value=S.xbEditSaved||""; b.focus(); xbGrow(b); xbSync(); } }
async function xbEditSave(){
  const id=S.xbEdit, text=($("#xbbox")?.value||"").trim(); if(!text) return;
  if(!LIVE){ const m=XB_CHAT.messages.find(x=>x.id===id); if(m) m.text=text; }
  else await xbOp({op:"edit",id,text,...xbReq()},"修改失败");
  S.xbEdit=null; drafts.set(xbDK(),S.xbEditSaved||""); render(); const b=$("#xbbox"); if(b){ b.value=S.xbEditSaved||""; xbGrow(b); xbSync(); }
}
/* 分页：进展（和 AI 的来回 + 折叠的操作记录）、AI 计划、来源、AI 工作记录 */
async function itemXbOpen(n){   // the same conversation, on 小清's page (started there if nothing was said yet)
  const i=byN(n); if(!i) return;
  if(XB_CHAT.item!==i.rid) xbForItem(i);
  S.xbWork=null; S.xbTab="chat"; S.xbProj="";
  const epoch=xbEpoch;
  XB_HOME=undefined;   // it stays the one shown there
  if(LIVE&&XB_CHAT.cid){ try{ await api("/api/xiaobo",{op:"switch",cid:XB_CHAT.cid}); }catch(e){} }
  if(epoch!==xbEpoch) return;
  go("xiaobo"); setTimeout(()=>{ xbToEnd(); $("#xbbox")?.focus(); },60);
}
function clearAccountView(){
  for(const key of ["item","inline","ob","news","adding","moving","peopleEdit","dlg","sourceDialog","aiDetail","providerEdit","cloudDlg","health","cloudDeletion","folderPanel","projectMenu"]) S[key]=null;
  S.ob=undefined;S.q="";S.contactQ="";S.view=null;S.pick=new Set();S.listContext=null;S.listDirectory=null;S.aiOpen=false;
  drafts.clear();htmlCache.clear();localCommands.clear();
  try{sessionStorage.removeItem("xinxiang-commands");}catch{}
  xbEpoch++; clearTimeout(loadChat.h); XB_HOME=undefined;
  XB_CHAT={loaded:false,messages:[],convs:[],conv:{},cid:null};
  S.xbFiles=[]; S.xbN=null; S.xbEdit=null; S.xbWork=null; S.xbModel=false; S.xbMenu=null;
  S.relView=null; S.logView=null; xbUnsent.clear(); hiddenRelated.clear();
  for(const selector of ["#side","#detail","#actions","#onboard","#adder","#dialog","#viewer","#health"]) putHTML(selector,"");
  if($("#q"))$("#q").value="";
}

export {
  XB_CHAT, XB_HOME, clearAccountView, conversationPane, itemSaid, itemXbOpen, loadChat, loadProjectFolder,
  projectFolderPanel, xbAfter, xbChatCol, xbForItem, xbJobRow, xbLeaveItem, xbNew, xbReq, xbSend, xbSwitch, xbToEnd,
  xiaoboPage,
};

// Entry points used by inline controls and the native window.
export const chatActions = {
  outgoingAct, outgoingMail,
  chooseProjectFolder, clearProjectFolder, findProjectFolder, itemXbOpen, loadProjectFolder,
  quickNewProject, xbDocument, xbAddFiles, xbBlank, xbCopy, xbDrag, xbDrop, xbDropFiles, xbEditCancel,
  xbEditStart, xbFolderUndo, xbMemUndo, xbInput, xbKey, xbMenuKey, xbMenuList, xbMenuToggle, xbNew, xbOpenWork, xbPaste,
  xbPick, xbPrimary, xbResume, xbItemModel, xbSetModel, xbStop, xbSwapPref, xbSwitch, xbTry, xbWithdraw,
  xbWorkReply, xbToEnd,
};
