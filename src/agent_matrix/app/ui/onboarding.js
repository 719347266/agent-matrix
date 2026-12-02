import {
  APPLE_LOGO, cloudCall, cloudIcon, cloudRegion, cloudView, emailOn, emailRow, loginMethods, mbOf,
  openOwnSpace,
} from "./account.js";
import {
  $, D, LIVE, S, api, esc, failing, load, openConfirm, toast, windowsFrame,
} from "./core.js";
import {
  xbAv,
} from "./detail.js";
import {
  brandFace, render, xbReact,
} from "./frame.js";
import {
  SRC_LABELS, betaTag, setSetting,
} from "./items.js";
import {
  SCAN, foundDefaults, scanReady,
} from "./memory.js";
import {
  LOCAL_MAIN, SUB_OK, WORK, apiReady, engName, fdaBtn, fdaNote, mailRows, mainAiCards, permItems, permRow, permRows,
  roleProvider, srcStatus, telegramRows, workRows, wxOn,
} from "./settings.js";

/* ---------- 新手引导：第一次打开时走一遍，之后在 设置 → 通用 里能再打开 ---------- */
/* 新手引导：你是谁 → 在哪收到工作 → 让 AI 认识你 → 交给你的 AI，然后看着它一步步配好（第几步、还剩几步、大约多久） */
const GUIDE_VERSION=7;   // bump when the guide asks for something new: everyone who went through an older one is told
const WHATS_NEW=["AI 引擎可使用多个供应商和编程套餐账号，支持按事项切换。","新手引导可直接接入企业微信、钉钉、邮箱和电报。","全新智能管家「小清」：交由 AI 的事项会先归类项目、梳理背景并制定计划（交付目标、受众与验收标准），重要事项先由你确认",
  "点击左上角「小清」即可随时对话：实时展示思考与检索步骤，支持随时暂停；支持附带文件/图片，输入 @ 关联事项，可直接查询进度、调整计划、新建事项或记录偏好规则",
  "AI 交付前先由小清按计划核对，通过后再提交验收；验收时可选择「直接采用」「让 AI 修改」或「已自行处理」，小清据此持续改进",
  "设置 →「AI 引擎」：支持直接复用已登录的 Claude Code、Codex 订阅，也支持配置 API Key 或自定义接入，并自动调用本机已安装的技能"];
function obOpen(again,key="me"){ S.ob={step:Math.max(0,OB.findIndex(x=>x.key===key)),again:!!again}; S.news=false; render(); }
async function obSaveMe(){
  const name=$("#ob-name"), alias=$("#ob-alias"); if(!name) return;
  if(!name.value.trim()){ name.focus?.(); toast("先告诉小清你叫什么"); return false; }
  const body={owner_name:name.value.trim(), ...(alias?{owner_aliases:alias.value.split(/[,，、\s]+/).map(x=>x.trim()).filter(Boolean)}:{})};
  D.settings={...(D.settings||{}), me:{name:body.owner_name, aliases:alias?body.owner_aliases:((D.settings||{}).me||{}).aliases||[]}};
  if(LIVE){ try{ await api("/api/settings",body); }catch(e){ toast("称呼保存失败，请重试");return false; } }
  return true;
}
async function obGo(d){
  if(OB[S.ob.step].key==="me"&&await obSaveMe()===false)return;
  if(d>0&&OB[S.ob.step].key==="tools"&&!obHasSource()) return toast("先连一个工作来源");
  if(d>0&&OB[S.ob.step].key==="ai"&&!obReady(setupSteps())) return toast("请先连接所选 AI");
  S.ob.step=Math.max(0,Math.min(OB.length-1,S.ob.step+d));
  if(OB[S.ob.step].key==="ai") await obStart();
  try{ xbReact(OB[S.ob.step].key==="done"?"excited":OB[S.ob.step].key==="tools"?"curious":"hello"); }catch(e){}
  render();
}
/* 第一次引导：至少连上一个来源才能往下走（读到消息才算连上）；「再连一个」随时可以在设置里做 */
const obHasSource=()=>{ const st=D.settings||{}, s=D.system||{}; return ["feishu","wechat","slack",...DIRECT_SOURCES].some(id=>st["want_"+id]||srcStatus(id,st,s)[0]==="ok"); };
async function obStart(){   // what the owner chose goes to the AI as soon as the guide reaches its last step
  const st=D.settings||{}, tools=["feishu","slack","wechat"].filter(t=>st["want_"+t]), scan=S.ob.scan||[];
  if(!LIVE||S.ob.started) return; S.ob.started=true;
  try{ await api("/api/onboard/start",{tools,scan,organize:S.ob.organize!==false},15000); await load(); }catch(e){ S.ob.started=false; toast("提交失败，无法连接本地服务"); }
}
async function retryListener(){
  try{const r=await api("/api/listener/recover",{});toast(r.reply||"已请求后台恢复");setTimeout(load,1500);}catch(e){toast(e.message||"后台未能启动，请重试");}
}
async function obDone(){
  if(LIVE&&!D.gate?.allowed)return;
  const current=S.ob;if(!current||S.obSaving)return;
  if(!["done","ai","notify","perms"].includes(OB[current.step].key)&&!current.again&&!(D.settings||{}).onboarded) return;
  if(OB[current.step].key==="ai"&&!obReady(setupSteps()))return toast("请先连接所选 AI");
  S.obSaving=true;
  try{
    if(OB[current.step].key==="me"&&await obSaveMe()===false)return;
    const run=((D.settings||{}).run)||{};
    if(LIVE)await api("/api/settings",{guide_version:GUIDE_VERSION,onboarded:true,...(run.chosen?{}:{run_mode:"work"})});   // 没选过运行时段：默认上班时间（可在 设置 → 运行时间 改）
    D.settings={...D.settings,guide_version:GUIDE_VERSION,onboarded:true};S.ob=null;render();
    if(LIVE)await load();
  }catch(e){S.ob=current;toast(e.message||"配置未保存，请重试");render();}
  finally{S.obSaving=false;}
}
async function guideSeen(){ D.settings={...(D.settings||{}),guide_version:GUIDE_VERSION}; if(LIVE){ try{ await api("/api/settings",{guide_version:GUIDE_VERSION}); }catch(e){} } }
/* ---------- 真实官方品牌图标（本地 macOS 应用图标 + 官方矢量图标，由 /brands/*.png 提供） ---------- */
const BRAND_IMG=new Set(["googleworkspace","microsoftworkspace","tencentmeeting","obsidian","salesforce","hubspot","zoho","yuque","siyuan","fxiaoke","xiaoshouyi","feishu","wecom","dingtalk","wechat","slack","jira","mail","qq","163","gmail","exmail","aliyun","icloud","notion","claude","codex","gpt","gemini","cindy","cursor","antigravity","terminal","deepseek","kimi","zhipu"]);
const BRAND_BARE=new Set(["slack","jira","notion","gemini","gmail","qq","163","exmail","aliyun","deepseek","kimi","zhipu"]);
const BRAND_UTIL={
  telegram:'<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="12" fill="#2AABEE"/><path d="M5.4 11.7l11.6-4.5c.54-.2 1 .13.83.94l-1.98 9.32c-.14.66-.54.82-1.1.51l-3-2.22-1.45 1.4c-.16.16-.3.3-.6.3l.21-3.06 5.57-5.03c.24-.21-.05-.33-.38-.12l-6.88 4.33-2.96-.93c-.64-.2-.66-.64.14-.95z" fill="#fff"/></svg>',
  api:'<svg viewBox="0 0 24 24" aria-hidden="true"><rect width="24" height="24" rx="6" fill="var(--subtle)"/><circle cx="9.2" cy="12" r="2.9" fill="none" stroke="var(--ink2)" stroke-width="1.8"/><path d="M12.1 12h6.4M16 12v2.4M18.4 12v1.8" stroke="var(--ink2)" stroke-width="1.8" stroke-linecap="round"/></svg>',
  device:'<svg viewBox="0 0 24 24" aria-hidden="true"><rect width="24" height="24" rx="6" fill="var(--subtle)"/><rect x="5.2" y="6.2" width="13.6" height="9.2" rx="1.6" fill="none" stroke="var(--ink2)" stroke-width="1.7"/><path d="M3.8 17.6h16.4" stroke="var(--ink2)" stroke-width="1.7" stroke-linecap="round"/></svg>'
};
function brandKey(raw){
  const s=String(raw||"").toLowerCase();
  const asset=s.replaceAll("_","");
  if(BRAND_IMG.has(asset))return asset;
  if(BRAND_UTIL[s]) return s;
  if(s.includes("feishu")||s.includes("飞书")||s.includes("lark")) return "feishu";
  if(s.includes("wecom")||s.includes("企业微信")||s.includes("企微")) return "wecom";
  if(s.includes("dingtalk")||s.includes("钉钉")) return "dingtalk";
  if(s.includes("wechat")||s.includes("微信")) return "wechat";
  if(s.includes("slack")) return "slack";
  if(s.includes("telegram")||s.includes("电报")) return "telegram";
  if(s.includes("jira")) return "jira";
  if(s.includes("gmail")) return "gmail";
  if(s.includes("mail")||s.includes("邮箱")) return "mail";
  if(s.includes("notion")) return "notion";
  if(s.includes("device")||s.includes("本地")) return "device";
  if(s.includes("claude")) return "claude";
  if(s.includes("codex")||s.includes("gpt")||s.includes("openai")) return "codex";
  if(s.includes("gemini")) return "gemini";
  if(s.includes("cindy")) return "cindy";
  if(s.includes("cursor")) return "cursor";
  if(s.includes("antigravity")) return "antigravity";
  if(s.includes("deepseek")) return "deepseek";
  if(s.includes("kimi")) return "kimi";
  if(s.includes("zhipu")||s.includes("智谱")) return "zhipu";
  if(s.includes("api")) return "api";
  if(s.includes("terminal")||s.includes("终端")) return "terminal";
  return "";
}
function brandIcon(raw, size=20){
  const k=brandKey(raw);
  if(BRAND_IMG.has(k)) return `<span class="brand-ic${BRAND_BARE.has(k)?" bare":""}" style="font-size:${size}px;width:${size}px;height:${size}px"><img src="/brands/${k}.png" alt="" aria-hidden="true"></span>`;
  if(BRAND_UTIL[k]) return `<span class="brand-ic" style="font-size:${size}px;width:${size}px;height:${size}px">${BRAND_UTIL[k]}</span>`;
  return "";
}
const obDriver=st=>{ const name=String(st.engine||"").startsWith("driver:")?st.engine.slice(7):""; return (st.drivers||[]).find(d=>d.name===name&&d.online)||null; };
const OB_TOOL_SUB={feishu:"会议纪要、私聊群聊与飞书任务",slack:"频道讨论与私信协作事项",wechat:"本地只读微信聊天记录",wecom:"企业微信会议转写与日程",dingtalk:"群聊 @消息、单聊与 AI 听记",mail:"QQ、163、Gmail 及企业邮箱",telegram:"机器人群聊与私聊"};
const OB_CHK_SVG='<svg viewBox="0 0 12 12" aria-hidden="true"><path d="M2.2 6.3 4.9 9l4.9-5.6"/></svg>';
/* 微信只有 Pro 能用：只在微信绑定的地方标一个小「Pro」，点了才说明并给升级入口（Windows 版不显示升级） */
const wxLocked=()=>!windowsFrame&&mbOf().plan==="free"&&mbOf().wechat_allowed===false;
const wxProTag=()=>`<small class="beta-tag pro">Pro</small>`;
/* 引导里「读到了 N 条最近消息」：本机真实记录（/api/readstats），没读到就说正在读取，不编造数字 */
let readstatsBusy=false;
async function loadReadstats(){
  if(!LIVE||readstatsBusy||Date.now()-(S.rsAt||0)<5000) return; readstatsBusy=true; S.rsAt=Date.now();
  try{ S.readstats=await api("/api/readstats?hours=24"); S.rsErr=false; }catch(e){ S.rsErr=true; }
  readstatsBusy=false; if(S.ob&&["tools","done"].includes(OB[S.ob.step]?.key)) render();
}
const rsClock=iso=>{ const d=new Date(iso); return isNaN(d)?"":String(d.getHours()).padStart(2,"0")+":"+String(d.getMinutes()).padStart(2,"0"); };
function readBlock(){
  const st=D.settings||{}, s=D.system||{};
  const on=id=>st["want_"+id]||srcStatus(id,st,s)[0]==="ok";
  if(!LIVE) return "";
  loadReadstats();
  const R=S.readstats, rows=(R&&R.sources||[]).filter(x=>on(x.kind)||x.count>0||x.last_read_at);
  const connected=["feishu","wechat","slack",...DIRECT_SOURCES,"jira"].filter(on);
  if(!connected.length) return "";
  const line=x=>{ const detail=x.count>0?`${x.count} 条`:x.kind==="jira"&&x.last_read_at?`已连接，最近读取 ${rsClock(x.last_read_at)}`:"正在读取…";
    return `<div class="rs-row">${brandIcon(x.kind,18)}<span>${esc(x.name||SRC_LABELS[x.kind]||x.kind)}</span><b>${detail}</b></div>`; };
  const shown=connected.map(k=>rows.find(x=>x.kind===k)||{kind:k,name:SRC_LABELS[k]||k,count:0});
  const total=R&&R.total>0?R.total:0;
  return `<div class="rs-box" role="status"><div class="rs-h">${total?`读到了 ${total} 条最近消息`:"正在读取…"}</div>${shown.map(line).join("")}</div>`;
}
function wxProHint(){ toast("微信仅 Pro 可用，升级后即可接入"); S.cloudDlg={kind:"plans"}; render(); }
const obTool=(key,on,done,name)=>{
  const id=key.replace(/^want_/,""), active=!!(done||on);
  const locked=id==="wechat"&&wxLocked()&&!done;
  return `<button type="button" class="ob-tool-card ${active?"on":""}" ${done?"disabled":locked?`onclick="wxProHint()"`:`onclick="setSetting('${key}',${!on})"`}><span class="ob-tool-ic">${brandIcon(id,30)}</span><span class="ob-tool-meta"><span class="ob-tool-name">${done?`${name} · 已接入`:name}${locked?wxProTag():""}${betaTag(id)}</span><span class="ob-tool-sub">${OB_TOOL_SUB[id]||""}</span></span><span class="ob-tool-chk">${active?OB_CHK_SVG:""}</span></button>`;
};
const obCanScan=k=>{ const st=D.settings||{}; return scanReady(k)||(k==="feishu"&&st.want_feishu)||(k==="wechat"&&st.want_wechat); };   // chosen just now: it will be connected first
/* everything the AI is doing for the owner right now, in order, with how long each usually takes */
const DIRECT_SOURCES=["wecom","dingtalk","mail","telegram"];
const EST={telegram:2,driver:1,listener:2,feishu:6,slack:5,wechat:6,wecom:2,dingtalk:2,mail:2,know:4,organize:4};
function setupSteps(){
  const st=D.settings||{}, s=D.system||{}, r=s.record||{}, v=st.setup||{}, P=(D.memory||{}).profile||{}, d=obDriver(st), out=[];
  const tool=(k,name,done)=>{ const doing=(v.doing||{})[k], ask=(v.asks||{})[k], gave=(v.gave_up||{})[k];
    if(!done&&!doing&&!ask&&!gave&&!st["want_"+k]) return;
    const later=!done&&!doing&&!gave&&(LOCAL_MAIN(st.engine||"")||apiReady(st));   // a subscription drives 小清: connected when the owner clicks 接入
    out.push({k,name:`接入${k==="slack"?" ":""}${name}`,state:done?"ok":doing?"doing":gave?"bad":later?"later":"wait",
      text:done?"已接入":doing?(doing.step||"正在配置")+(doing.said?`　需你操作：${doing.said}`:""):gave?`接入失败${gave.why?"："+gave.why:""}`:later?"未接入":"排队中"}); };
  const main=st.engine||"", sub=(S.subs||[]).find(x=>x.name===main), local=LOCAL_MAIN(main)&&((S.subs&&SUB_OK(sub))||st.engine_tests?.[main]?.ok), viaApi=apiReady(st)||!!roleProvider(st)?.test?.ok;
  out.push({k:"driver",name:"AI 接管",state:d||local||viaApi?"ok":"wait",text:d?`${d.name} 在线`:local?`使用你的 ${(sub||{}).label||engName(main)}`
    :viaApi?`使用你的 ${engName("api")}`:main==="api"?"API Key 尚未测试通过":"等待连接 AI"});
  out.push({k:"listener",name:"后台服务",state:s.listener==="运行中"?"ok":"later",text:s.listener==="运行中"?"运行中":"后台暂未就绪，可完成配置后重试"});
  tool("feishu","飞书",!!r.feishu_ready); tool("slack","Slack",!!s.slack);
  const wxs=(s.wechat||{}).status||{}, wxBlocked=wxOn(s)&&wxs.ok===false;   // switched on is not connected: it has to read
  if(wxBlocked) out.push({k:"wechat",name:"接入微信",state:"bad",fda:!!wxs.fda,text:wxs.fda?"缺少系统权限，需你手动开启":"已开启但无法读取："+String(wxs.error||"").slice(0,60)});
  else tool("wechat","微信",wxOn(s));
  for(const k of DIRECT_SOURCES){
    const [tone,label]=srcStatus(k,st,s), connection=s[k]?.connect||{};
    if(!st["want_"+k]&&!tone) continue;
    out.push({k,name:"接入"+SRC_LABELS[k],state:tone==="ok"?"ok":connection.state==="doing"?"doing":tone==="bad"?"bad":"later",
      text:connection.state==="doing"?connection.step||"正在接入":label});
  }
  const known=!P.asked&&!P.scanning&&!!(P.text||P.draft);
  if(P.asked||P.scanning||(P.draft&&!P.text)||(S.ob&&S.ob.started&&known)) out.push({k:"know",name:"生成画像",state:known?"ok":P.scanning?"doing":"wait",
    text:known?"「关于你」已生成，可在「记忆」中查看与编辑":P.scanning?(P.scanning.step||"正在分析"):"排队中",go:known?"mem":""});
  const O=(D.memory||{}).organize||{}, versionCount=D.memory?.version_count??D.memory?.versions?.length??0;
  if(O.asked||O.doing||S.organizedNow) out.push({k:"organize",name:"整理项目与版本",state:O.doing?"doing":O.asked?"wait":"ok",
    text:O.doing?(O.doing.step||"正在整理"):O.asked?"排队中":`已整理 ${versionCount} 个版本，前往「记忆」查看`,go:!O.doing&&!O.asked?"mem":""});
  if(O.asked||O.doing) S.organizedNow=true;   // keep the finished step on the board while the guide is open
  return out;
}
function progressBoard(list){
  const open=x=>x.state==="wait"||x.state==="doing";   // one the AI gave up on is finished too: it says why, and can be asked again
  const done=list.filter(x=>!open(x)).length, left=list.filter(open).reduce((n,x)=>n+(EST[x.k]||3),0), now=list.findIndex(open), bad=list.filter(x=>x.state==="bad").length;
  const MARK={ok:"✓",doing:"",wait:"",bad:"!",later:"·"};
  return `<div class="pg"><div class="pg-top"><b>${done===list.length?(bad?`配置完成，${bad} 项接入失败`:"全部配置完成"):`第 ${now+1} 步，共 ${list.length} 步`}</b><span>${done===list.length?"":`预计剩余约 ${left} 分钟`}</span></div>
    <div class="pg-bar"><i style="width:${Math.round(done/list.length*100)}%"></i></div>
    ${list.map(x=>`<div class="pg-row ${x.state}"><span class="mark">${x.state==="doing"?'<i class="live"></i>':MARK[x.state]}</span><b class="brand-ttl">${brandIcon(x.k,16)}${esc(x.name)}</b><span>${x.go?`<a href="#" onclick="event.stopPropagation();S.ob=null;go('${x.go}');return false">${esc(x.text)}</a>`:esc(x.text)}${x.state==="bad"&&x.k!=="know"?`　<a href="#" onclick="event.stopPropagation();${WORK[x.k]?`workConnect('${x.k}')`:`setupAsk('${x.k}')`};return false">重试</a>`:""}</span></div>`).join("")}</div>`;
}
function obSource(id){
  S.sourceDialog=id;
  if(!D.settings["want_"+id]) setSetting("want_"+id,true); else render();
  $("#ai-dialog h2")?.focus?.();
}
function directSourceRows(id,s){
  return WORK[id]?workRows(id):id==="mail"?mailRows(s):telegramRows(s);
}
const setupBusy=()=>setupSteps().some(x=>(x.state==="wait"||x.state==="doing")&&x.k!=="driver"&&x.k!=="listener");   // the AI still has something of the owner's to set up
const OB=[
  {key:"me",title:"你叫什么？",sub:"小清据此认出哪些事项是你的。",body:st=>{ const me=st.me||{};
    return `<label class="ob-field"><span>你的姓名</span><input id="ob-name" data-draft="ob-name" value="${esc(me.name||"")}" placeholder="与同事日常称呼保持一致" autocomplete="name" onkeydown="if(event.key==='Enter')obGo(1)"></label>`; }},
  {key:"tools",title:"连一个工作来源",sub:"点一个，开始授权；连上后小清就能读到你的消息。",body:(st,s)=>{
    const direct=DIRECT_SOURCES.map(id=>{
      const [tone,state]=srcStatus(id,st,s);
      return `<button class="ob-tool-card ${st["want_"+id]||tone==="ok"?"on":""}" onclick="obSource('${id}')"><span class="ob-tool-ic">${brandIcon(id,28)}</span><span class="ob-tool-meta"><span class="ob-tool-name">${SRC_LABELS[id]}${betaTag(id)}</span><span class="ob-tool-sub">${tone?esc(state):OB_TOOL_SUB[id]}</span></span><span aria-hidden="true">›</span></button>`;
    });
    return `<div class="ob-tool-grid">${obTool("want_feishu",st.want_feishu,s.record?.feishu_ready,"飞书")}${obTool("want_wechat",st.want_wechat,wxOn(s),"微信")}${obTool("want_slack",st.want_slack,!!s.slack,"Slack")}${direct.join("")}</div>${readBlock()}`;
  }},
  {key:"store",title:"数据存放",sub:"数据始终先保存在本机，这里选择是否另做一份备份。",body:st=>{
    const r=(D.system||{}).record||{}, mode=r.mode||"feishu", ok=r.feishu_ready!==false;
    const opts=[["feishu","飞书多维表格","备份到你自己的飞书，可在飞书中查看"],["device","仅本地存储","不做外部备份，换设备后无法恢复"]].filter(([k])=>k!=="feishu"||ok);
    return `<div class="ob-tool-grid">${opts.map(([k,l,d])=>`<button class="ob-tool-card ${mode===k?"on":""}" onclick="pickStore('${k}')"><span class="ob-tool-ic">${brandIcon(k,28)}</span><span class="ob-tool-meta"><span class="ob-tool-name">${l}</span><span class="ob-tool-sub">${d}</span></span></button>`).join("")}</div>
      <p class="hint" style="margin:8px 2px 0">Notion 可稍后在「设置 → 数据与通知」连接。</p>`; }},
  {key:"ai",title:"选择驱动小清的 AI",sub:"默认用你已登录的 AI 订阅套餐，自动检测本机已登录的账号。",body:st=>{
    const main=st.engine||"", sub=(S.subs||[]).find(x=>x.name===main), local=LOCAL_MAIN(main)&&SUB_OK(sub)||apiReady(st);
    const list=setupSteps(), done=obReady(list), tools=list.filter(x=>["feishu","slack","wechat",...DIRECT_SOURCES].includes(x.k));
    const toolBtn=x=>DIRECT_SOURCES.includes(x.k)?`<button class="btn" onclick="obSource('${x.k}')">接入</button>`
      :`<button class="btn ${x.state==="later"?"pri":""}" onclick="setupAsk('${x.k}')">${x.state==="bad"?"重试":"接入"}</button>`;
    const toolRows=local&&tools.length?`<div class="ob-tools-list"><div class="k">接入已选工具</div>${tools.map(x=>`<div class="ob-tool ${x.state}">${brandIcon(x.k,20)}<b>${esc(x.name)}</b><span>${esc(x.text)}</span>${x.state==="ok"?'<span class="eng-state ok">✓</span>':x.fda?fdaBtn()+fdaNote():toolBtn(x)}</div>`).join("")}</div>`:"";
    const viaPrompt=!local&&obDriver(st);
    return mainAiCards(true)+toolRows+(!local&&(S.ob.copied||viaPrompt)?progressBoard(list):"")
      +`<p class="ob-tip ${done?"ok":""}">${done?"配置完成，可以开始使用。"+(list.some(x=>OB_BACKGROUND.includes(x.k)&&x.state!=="ok")?"小清将在后台继续完善你的画像，完成后可在「记忆」中查看。":"")
        :obWaiting(list).length?"等待完成："+obWaiting(list).map(x=>`${esc(x.name)}（${esc(x.text)}）`).join("；")
        :local?"已选定引擎。":"请选择已登录的账号，或添加供应商。"}</p>`; }},
  {key:"notify",title:"打开系统通知",sub:"新事项、事项变化、待验收、AI 提问时，用系统通知第一时间告诉你。",body:()=>{
    const x=permItems().find(i=>i.key==="notify");
    if(!x) return `<p class="ob-tip">${LIVE?"正在读取通知设置…":"演示模式下不会弹通知。"}</p>`;
    const on=x.state==="on";
    return `<div class="list ob-notify">${permRow(x,true)}</div><p class="ob-tip ${on?"ok":""}">${on?"✓ 已开启。夜里 23:00–8:00 不弹，攒到早上再发；可以在设置里改。"
      :"点「打开通知」，在系统弹出的提示里点「允许」；没弹的话会打开系统设置，打开「允许通知」后回来就行。"}</p>`; }},
  {key:"perms",title:"打开系统权限",sub:"按你选的功能列出。开完点「已开启，检测」，也可以以后在设置里开。",body:()=>{
    const L=permItems().filter(x=>x.key!=="notify"), off=L.filter(x=>x.state!=="on");
    return `<div class="list ob-perms">${permRows(true,x=>x.key!=="notify")}</div><p class="ob-tip ${L.length&&!off.length?"ok":""}">${!L.length?"不需要额外的系统权限。":off.length?"没开的也可以先继续，之后会在顶部提醒你。":"都已开启。"}</p>`; }},
  {key:"done",title:"准备好了",sub:"从现在起，小清开始替你看消息、整理事项。",body:()=>`<div class="ob-done"><p>我已经在帮你看消息了。</p><p class="hint">有需要你拍板的事，我会在事项里等你。</p></div>${readBlock()}`},
];
async function obRole(text){
  text=String(text||"").replace(/\s+/g," ").trim().slice(0,60); if(!text) return;
  D.settings={...(D.settings||{}),positioning:{text,by:"本人"}}; if(S.ob) S.ob.role=text;
  if(LIVE){ try{ await api("/api/positioning",{text}); }catch(e){ toast(e.message||"保存失败"); } }
}
const xbAllowed = () => !!(((D.settings||{}).xiaobo||{}).access);
async function xbAllow(on){
  D.settings={...(D.settings||{}),xiaobo:{...((D.settings||{}).xiaobo||{}),access:on}};
  if(on&&S.ob) S.ob.scan=[...new Set([...(S.ob.scan||[]),...SCAN.filter(x=>obCanScan(x[0])).map(x=>x[0]),...foundDefaults([])])];   // everything, at once
  render();
  if(!LIVE) return;
  try{ await api("/api/xiaobo",{op:"access",all:on}); toast(on?"已开启只读授权，小清将据此完善上下文理解":"已收回授权，小清不再读取本机项目目录与其他 AI 对话"); }catch(e){ toast(e.message||"保存失败"); }
  load();
}

const OB_BACKGROUND=["know","organize","listener"];   // getting to know the owner goes on in the background: it does not hold up 开始使用
const obReady=list=>(!LIVE||D.gate?.allowed===true)&&list.filter(x=>x.k==="driver").every(x=>x.state==="ok");   // 「later」: a tool the owner connects when they like
const obWaiting=list=>list.filter(x=>!OB_BACKGROUND.includes(x.k)&&(x.state==="wait"||x.state==="doing"));   // everything set up (or the AI said why it could not)
function obStepMood(key, ready){
  if(key==="me") return "hello";
  if(key==="tools") return "curious";
  if(key==="account") return cloudView().logged_in?"aidone":"hello";
  if(key==="ai") return obReady(setupSteps())?"aidone":"thinking";
  if(key==="done") return "excited";
  if(key==="perms") return permItems().some(x=>x.state==="off")?"thinking":"aidone";
  if(key==="notify") return (permItems().find(x=>x.key==="notify")||{}).state==="on"?"aidone":"thinking";
  return "idle";
}
function obView(){
  const i=S.ob.step, step=OB[i], last=step.key==="ai", fin=step.key==="done", st=D.settings||{}, ready=last&&obReady(setupSteps()), free=S.ob.again||!!st.onboarded;   // the first time, 小清 opens only once the AI has set it up
  const mood=obStepMood(step.key, ready);
  return `<div class="ob-mask"><div class="ob" role="dialog" aria-modal="true" aria-label="开始使用超级清单">
    <div class="ob-hero">
      <div class="ob-top-bar">
        <span class="ob-step-pill">超级清单 · 第 ${i+1} / ${OB.length} 步</span>
        <div class="ob-steps" aria-label="第 ${i+1} 步，共 ${OB.length} 步">${OB.map((_,k)=>`<i class="${k<i?"done":k===i?"on":""}"></i>`).join("")}</div>
      </div>
      ${S.ob.again&&i===0?`<div class="ob-again">超级清单已更新：${esc(WHATS_NEW.slice(0,2).join("；"))}。花一分钟重新确认配置，已有内容均已保留。</div>`:""}
      <div class="ob-hero-row">
        <div class="ob-mascot-tile"><img src="/xiaobo/${mood}.svg" alt="" aria-hidden="true"></div>
        <div class="ob-hero-txt"><h2>${step.title}</h2><p class="ob-sub">${step.sub}</p></div>
      </div>
    </div>
    <div class="ob-body">${step.body(st,D.system||{})}${last&&(D.system||{}).listener!=="运行中"?`<div class="runtime-notice"><span>后台服务暂未就绪，不影响保存配置。自动同步将在后台恢复后开始。</span><button class="btn" onclick="retryListener()">重试后台连接</button></div>`:""}</div>
    <div class="ob-foot">${free&&!fin?`<button class="btn ghost" onclick="obDone()">关闭</button>`:""}<span style="flex:1"></span>
      ${i&&!fin?`<button class="btn" onclick="obGo(-1)">上一步</button>`:""}${fin?`<button class="btn pri" onclick="obDone()">进入超级清单</button>`
        :step.key==="tools"?`<button class="btn pri" ${obHasSource()?"":"disabled"} onclick="obGo(1)">${obHasSource()?"下一步":"先连一个来源"}</button>`
        :last?`<button class="btn pri" ${ready?"":"disabled"} onclick="obGo(1)">${ready?"下一步":"连接后继续"}</button>`
        :`<button class="btn pri" onclick="obGo(1)">下一步</button>`}</div></div></div>`;
}
/* new: the guide. Went through an older guide and the AI never got to know them: the guide again. Already known: only what is new */
function guideFor(st,P){ P=P||{}; const known=!!(P.text||P.draft), old=(st.guide_version||0)<GUIDE_VERSION;
  return {ob:!st.onboarded, news:!!st.onboarded&&old}; }
/* an older guide was gone through: someone who already let the AI get to know them just hears what is new */
function newsView(){
  return `<div class="ob-mask" onclick="if(event.target===this)newsClose()"><div class="ob ob-compact" role="dialog" aria-modal="true" aria-label="版本更新说明" style="width:min(540px,100%)">
    <div class="ob-h"><h2>版本更新说明</h2><button class="d-close" aria-label="关闭" onclick="newsClose()">×</button></div><ul class="news">${WHATS_NEW.map((x,i)=>`<li>${esc(x)} ${i===0?'<button class="lnk" onclick="S.news=false;S.setTab=\'ai\';go(\'sys\')">查看 AI 引擎</button>':i===1?'<button class="lnk" onclick="obOpen(true,\'tools\')">查看工作来源</button>':""}</li>`).join("")}</ul>
    ${xbAllowed()?"":`<div class="ob-allow">${xbAv("curious")}<div><b>授权小清了解你的工作</b><div class="hint" style="margin:4px 0 0">小清需只读访问本机项目目录与其他 AI 对话，以提升规划与交付准确度。所有数据仅在本地处理。</div></div><button class="btn pri" onclick="xbAllow(true)">全部授权</button></div>`}
    <p class="hint" style="margin:10px 2px 0">若 AI 执行效果与预期存在偏差，可重新运行新手引导以校准偏好。</p>
    <div class="ob-foot"><button class="btn ghost" onclick="newsClose();obOpen(true)">重新引导</button><button class="btn" onclick="newsClose();go('mem')">修改「核心职责」</button><span style="flex:1"></span><button class="btn pri" onclick="newsClose()">知道了</button></div></div></div>`;
}
async function newsClose(){ S.news=false; render(); await guideSeen(); }
/* 专用登录页：品牌 + 小清；可用的登录方式才出现（没开通的整行不出现）；Apple 按官方样式；邮箱验证码展开成表单 */
function loginCard(c){
  const have=Object.keys(c.servers||{}), region=cloudRegion(c), wait=S.cloudLogin, M=S.cloudMethods||(S.cloudMethods={});
  const head=`<div class="login-hero">${brandFace()}<div class="login-brand">超级清单<span>Hyper List</span></div></div>`;
  const L=c.legal||{}, legal=L.terms&&L.privacy?`<p class="legal-line">登录即表示你同意<a href="${esc(L.terms)}" target="_blank" rel="noopener">《用户协议》</a>和<a href="${esc(L.privacy)}" target="_blank" rel="noopener">《隐私政策》</a></p>`:"";
  if(!have.length) return `<section class="login-page">${head}<h1>账号服务暂时不可用</h1><p>请稍后重试。</p><button class="btn pri" onclick="load()">重试</button></section>`;
  if(LIVE&&!(region in M)) emailOn(region);
  const err=S.cloudMethodsError?.[region];
  if(err) return `<section class="login-page">${head}<h1>暂时连不上账号服务</h1><p>${esc(err)}</p><button class="btn pri" onclick="delete S.cloudMethods['${region}'];delete S.cloudMethodsError['${region}'];render()">重试</button></section>`;
  if(M[region]===null||M[region]===undefined) return `<section class="login-page">${head}<h1>真正的AI待办，自动收，直接办。</h1><p class="login-wait" role="status">正在连接账号服务…</p></section>`;
  const seg=have.length>1?`<div class="vendor-segments cloud-regions" role="group" aria-label="地区">${have.map(r=>`<button aria-pressed="${r===region}" onclick="S.cloudRegion='${r}';render()">${esc((c.regions||{})[r]||r)}</button>`).join("")}</div>`:"";
  const ms=loginMethods(region), email=emailOn(region);
  const act=m=>m.native?`cloudAppleNative('${region}')`:`cloudLogin('${region}','${m.provider}')`;
  const apple=ms.find(m=>m.provider==="apple"), others=ms.filter(m=>m.provider!=="apple");
  const appleBtn=apple?(apple.busy?`<div class="login-wait-row" role="status"><span>${apple.native?"等待 Apple 授权…":"等待浏览器授权…"}</span><button class="lnk quiet" onclick="cloudCancel()">取消</button></div>`
    :`<button type="button" class="apple-btn" ${wait?"disabled":""} onclick="${act(apple)}">${APPLE_LOGO}<span>通过 Apple 登录</span></button>`):"";
  const otherBtns=others.map(m=>m.busy?`<div class="login-wait-row" role="status"><span>等待浏览器授权…</span><button class="lnk quiet" onclick="cloudCancel()">取消</button></div>`
    :`<button type="button" class="login-alt" ${wait?"disabled":""} onclick="${act(m)}">${cloudIcon(m.provider,20)}<span>通过${esc(m.name)}登录</span></button>`).join("");
  const e=S.emailLogin&&S.emailLogin.region===region?S.emailLogin:null;
  const emailBlock=!email?"":e?emailRow(region,true):`<button type="button" class="login-alt" ${wait?"disabled":""} onclick="S.emailLogin={region:'${region}'};render();setTimeout(()=>$('#em-addr')?.focus?.(),20)">${cloudIcon("mail",20)}<span>使用邮箱验证码登录</span></button>`;
  const dev=devLoginForm(c,region);
  const none=!ms.length&&!email&&!dev?`<p class="login-none">暂时没有可用的登录方式，请稍后重试。</p><button class="btn pri" onclick="delete S.cloudMethods['${region}'];render()">重试</button>`:"";
  const divider=(appleBtn||otherBtns)&&emailBlock?`<div class="login-or" aria-hidden="true"><span>或</span></div>`:"";
  return `<section class="login-page">${head}<h1>真正的AI待办，自动收，直接办。</h1>${seg}<div class="login-methods">${appleBtn}${otherBtns}${divider}${emailBlock}${dev}${none}</div>${legal}${S.cloudLoginUrl?`<p class="hint" style="margin:8px 3px 0">浏览器没有打开？<a href="${esc(S.cloudLoginUrl)}" target="_blank" rel="noopener">点此打开授权页</a></p>`:""}</section>`;
}
/* 开发版打开了开发者账号开关时（后台下发 dev_login），按需加载 ui/devlogin.js；正式安装包里没有这个文件，也不会下发开关 */
function devLoginForm(c,region){
  if(!c.dev_login) return "";
  if(!globalThis.devLogin&&!devLoginForm.loading){ devLoginForm.loading=true; import("./devlogin.js").then(()=>render()).catch(()=>{}); }
  return globalThis.devLogin?.form?.(region)||"";
}
function loginGatePage(){
  const g=D?.gate;
  if(!D) return `<section class="login-page"><h1>超级清单</h1><p>${failing?"无法连接本机服务，请重试":"正在检查登录状态…"}</p>${failing?'<button class="btn" onclick="load()">重试</button>':""}</section>`;
  if(S.switchingSpace||g?.state==="switch"){   // signed in with another account: its own data opens (nothing to confirm)
    if(S.spaceRetry) return `<section class="login-page"><h1>资料暂时无法打开</h1><button class="btn" onclick="location.reload()">重试</button></section>`;
    if(g?.state==="switch") setTimeout(openOwnSpace,0);
    return `<section class="login-page"><h1 role="status">正在打开你的资料</h1></section>`;
  }
  if(g?.state==="offline")return `<section class="login-page"><h1>暂时无法验证登录</h1><p>${esc(g.message)}</p><button class="btn pri" onclick="load()">重试</button><button class="btn" onclick="cloudLogout()">退出登录</button></section>`;
  return loginCard(cloudView());
}

export {
  DIRECT_SOURCES, OB, brandIcon, directSourceRows, guideFor, loginGatePage, newsClose, newsView,
  obDriver, obHasSource, obRole, obView, progressBoard, setupBusy, setupSteps, wxLocked, wxProTag,
  xbAllow, xbAllowed,
};

// Entry points used by inline controls and the native window.
export const onboardingActions = {
  OB, newsClose, obDone, obGo, obOpen, obSource, retryListener, wxProHint, xbAllow,
};
