import { choiceField, updateChoice } from "./choice.js";
import {
  accountPage, cloudCall, cloudQrPoll, cloudView, devicesPage, isWin, mbOf, memberPage,
} from "./account.js";
import {
  $, D, LIVE, S, TODAY, api, byN, clock, drafts, esc, load, openConfirm, openPrompt, savedTheme, scrollInPane, toast,
} from "./core.js";
import {
  go, render,
} from "./frame.js";
import {
  SRC_LABELS, TERM, betaTag, isDev, modeName, runChooser, runSummary, subStateText, workPage,
  wsNow,
} from "./items.js";
import {
  boostSection,
} from "./memory.js";
import {
  DIRECT_SOURCES, brandIcon, directSourceRows, obDriver, wxLocked, wxProTag, xbAllowed,
} from "./onboarding.js";

/* ---------- 设置: AI / 消息来源 / 数据 / 通用 ---------- */
const setRow=(title,desc,ctl,below="")=>`<div class="set-row"><div><div class="k">${title}</div>${desc?`<div class="d">${desc}</div>`:""}</div><div class="ctl">${ctl||""}</div>${below?`<div class="below">${below}</div>`:""}</div>`;
const setSec=(id,title,hint,rows,icon="")=>`<div class="set-sec" id="set-${id}">${title?`<div class="sec-h">${icon?`<span class="sec-h-brand">${icon}<span>${title}</span></span>`:title}</div>`:""}${hint?`<p class="hint">${hint}</p>`:""}<div class="list">${rows}</div></div>`;
const choice=(key,cur,opts)=>`<div class="chips">${opts.map(([v,l,ok])=>{ const ic=brandIcon(v,15); return ok===false?`<button class="chip" disabled title="本机未安装">${ic}<span>${l}（未安装）</span></button>`:`<button class="chip ${cur===v?"on":""}" onclick="setSetting('${key}','${v}')">${ic}<span>${l}</span></button>`; }).join("")}</div>`;
const SET_IC={user:'<circle cx="12" cy="8.5" r="3.5"/><path d="M5 20c.8-3.6 3.6-5.5 7-5.5s6.2 1.9 7 5.5"/>',star:'<path d="M12 3.5l2.5 5.2 5.7.8-4.1 4 1 5.6L12 16.4l-5.1 2.7 1-5.6-4.1-4 5.7-.8z"/>',device:'<rect x="3" y="5" width="13" height="9" rx="1.5"/><path d="M7 18h5M9.5 14v4"/><rect x="17" y="8" width="5" height="11" rx="1.2"/>',clock:'<circle cx="12" cy="12" r="8"/><path d="M12 8v4l2.5 2"/>',work:'<path d="M4 7h10M4 12h16M4 17h7"/><circle cx="17" cy="7" r="2"/><circle cx="14" cy="17" r="2"/>',bug:'<path d="M9 8a3 3 0 0 1 6 0M7 11h10v4a5 5 0 0 1-10 0zM4 13h3M17 13h3M5 19l2.5-2M19 19l-2.5-2M5 8l2.5 2M19 8l-2.5 2"/>',update:'<path d="M12 4v11M7.5 10.5L12 15l4.5-4.5M5 19h14"/>',check:'<path d="M5 12.5l4.5 4.5L19 7.5"/>',tool:'<path d="M4 7h16M4 12h16M4 17h10"/>',inbox:'<path d="M4 13l2-8h12l2 8v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1z"/><path d="M4 13h5l1 2h4l1-2h5"/>',ai:'<rect x="5" y="7" width="14" height="11" rx="3"/><path d="M12 3v4M9 12h.01M15 12h.01"/>',chat:'<path d="M5 5h14v10H9l-4 4z"/>',
  bell:'<path d="M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15z"/><path d="M10 20h4"/>',db:'<ellipse cx="12" cy="6" rx="7" ry="3"/><path d="M5 6v12c0 1.7 3.1 3 7 3s7-1.3 7-3V6M5 12c0 1.7 3.1 3 7 3s7-1.3 7-3"/>',eye:'<circle cx="12" cy="12" r="4"/><path d="M12 3v2M12 19v2M3 12h2M19 12h2"/>',guide:'<path d="M12 3l2.5 6 6.5.5-5 4.3 1.6 6.2L12 16.8 6.4 20l1.6-6.2-5-4.3 6.5-.5z"/>',adv:'<circle cx="12" cy="12" r="3"/><path d="M12 3v3M12 18v3M3 12h3M18 12h3"/>',
  link:'<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>'};
const engName = v => String(v||"").startsWith("api:")?(((D.settings||{}).provider_setup||{}).profiles||[]).find(p=>p.id===String(v).slice(4))?.name||"供应商 API":String(v||"").startsWith("driver:")?String(v).slice(7):v==="api"&&defaultProvider(D.settings)?defaultProvider(D.settings).name:v==="api"&&(((D.settings||{}).api||{}).target||[])[0]?`${D.settings.api.target[0]} API`:(ENGINE_NAME[v]||v||"");   // an AI that said hello goes by its own name
const ENGINE_NAME={cindy:"Cindy",codex:"Codex",claude:"Claude",gemini:"Gemini",api:"API Key"}, STORE_NAME={feishu:"飞书多维表格",notion:"Notion",device:"仅本地存储"}, THEME_NAME={auto:"跟随系统",light:"浅色",dark:"深色"};
/* every line of the menu says what is chosen now; the page behind it only shows options that follow from the choices made */
function setMenu(st,s){ const r=s.record||{};
  const probs=setupProblems(), left=probs.filter(x=>x.tab==="ai").length, toolLeft=probs.filter(x=>x.tab==="tool").length, upd=s.update||{}, waiting=(D.bugs||[]).filter(b=>b.status==="open").length;
  const tools=SRC_GROUPS.flatMap(([,ids])=>ids).filter(k=>srcStatus(k,st,s)[0]).map(k=>srcName(k,st)+(srcStatus(k,st,s)[0]==="bad"?"（无法读取）":"")).join("、");
  mcpEnsure();
  const c=cloudView(), acct=c.logged_in?(c.offline?"暂时连不上":c.label||"已登录"):"未登录";
  return [["",[["account","user","#007aff","账号",acct],...(isWin()?[]:[["member","star",c.wechat_held||c.selection_required||mbOf().sources?.selection_required?"#ff3b30":"#ff9500","我的会员",(c.logged_in?c.plan_name||c.limits?.name:"免费版")+(c.wechat_held||c.selection_required?" · 微信超出额度":mbOf().sources?.selection_required?" · 来源超出免费版":"")]]),["devices","device","#34c759","设备",c.logged_in?`${(c.devices||[]).filter(d=>!d.revoked_at).length} 台`:""]]],
    ["",[["ai","ai",left?"#ff3b30":"#5856d6","AI 引擎",[...new Set([engName(st.engine||"codex"),engName(st.engine_sort||st.engine||"codex")])].join(" / ")+(left?` · 待配置 ${left} 项`:"")],
      ["tool","tool",toolLeft?"#ff3b30":"#007aff","数据接入",(tools||"未接入")+(toolLeft?` · 待配置 ${toolLeft} 项`:"")],
      ...(S.mcp?.unavailable?[]:[["access","link","#32ade6","AI 访问",mcpMenuVal()]]),
      ["run","clock","#34c759","运行时间",runSummary(st.run)],
      ["work","work","#af52de","AI 执行",(isDev()?"开发模式 · ":"")+modeName(wsNow().preset)],
      ["data","db","#00c7be","数据与通知",STORE_NAME[r.mode||"feishu"]||""],
      ...(((D.permissions||{}).items||[]).length?[["perm","adv",permItems().some(x=>x.state==="off")?"#ff3b30":"#8e8e93","系统权限",(()=>{ const off=permItems().filter(x=>x.state==="off").length; return off?`${off} 项没开`:"已检查"; })()]]:[])]],
    ["通用",[["usage","clock","#8e8e93","AI 用量与费用",""],["runlog","clock","#8e8e93","运行日志",""],["bugs","bug","#ff9500","问题反馈",waiting?`${waiting} 条待提交`:""],["update","update",upd.newer&&upd.can?"#ff3b30":"#007aff","版本与更新",upd.newer?`有新版 ${upd.latest}`:(upd.current||"")],
      ["more","adv","#636366","更多",""]]]];
}
const SET_ALIAS={mcp:"access",check:"more",mode:"work",store:"data",notify:"data",look:"more",guide:"more",adv:"more",talk:"more"};   // older links land on the page that holds them now
/* 接入：一点「接入」，交给驱动小清的 AI 去配；还没有 AI 在驱动时，复制一段话发给你的 AI */
function setupState(what){ const v=(D.settings||{}).setup||{}; return {driver:v.driver||{}, ask:(v.asks||{})[what], doing:(v.doing||{})[what], gave:(v.gave_up||{})[what]}; }
function connectRow(what,name,desc,label="接入"){
  const x=setupState(what), who=esc(x.driver.name||"你的 AI");
  if(x.doing) return setRow(name,`<b>${esc(x.doing.by||"AI")} 正在接入</b>${x.doing.step?`：${esc(x.doing.step)}`:""}${x.doing.said?`<div class="said">需你操作：${esc(x.doing.said)}</div>`:""}`,`<span class="eng-state busy">接入中</span>`);
  if(x.ask) return setRow(name,x.driver.online?`已交由 ${who} 处理，即将开始接入。`:(aiDoer()||{}).here?"尚未完成接入。":`等待 ${who} 接入（当前离线，可改用小清直接接入）。`,
    `${x.driver.online?"":fixBtn(what,"由小清接入")}<button class="btn ghost" onclick="setupAsk('${what}',true)">取消接入</button>`);
  if(x.gave) return setRow(name,`${esc(x.gave.by||"AI")} 接入失败${x.gave.why?`：${esc(x.gave.why)}`:""}。`,`<button class="btn pri" onclick="setupAsk('${what}')">重试</button>`);
  return setRow(name,desc,`<button class="btn pri" onclick="setupAsk('${what}')">${label}</button>`);
}
async function setupAsk(what,cancel){
  if(!LIVE) return toast("演示模式下暂不支持接入");
  try{ const r=await api("/api/setup",cancel?{what,cancel:true}:{what},20000);
    if(cancel) toast("已取消接入");
    else if(r.terminal) toast(`已在终端打开 ${r.name}，按提示完成配置后此处将自动更新`);
    else if(r.name&&r.online) toast(`已交由 ${r.name} 处理，需要你配合的步骤将显示在此处`);
    else toast("还没有可用的 AI，请先在「设置 → AI 引擎」里连接一个");
    await load(); }
  catch(e){ toast(e.message||"提交失败，无法连接本地服务"); }
}
/* ---------- 配置检查：每一项现在通没通，没通的下一步做什么 ---------- */
function copyText(text,said){
  const done=()=>toast(said||"已复制");
  const fallback=()=>{ const t=document.createElement("textarea"); t.value=text; document.body.appendChild(t); t.select(); try{ if(document.execCommand("copy")) done(); else toast("复制失败，请手动复制"); }catch(e){ toast("复制失败，请手动复制"); } t.remove(); };
  if(navigator.clipboard) navigator.clipboard.writeText(text).then(done,fallback); else fallback();
}
const cmdBox = c => `<div class="cmd"><code>${esc(c)}</code><button class="btn" data-cmd="${esc(c)}" onclick="copyText(this.dataset.cmd,'已复制，粘贴至终端运行即可')">复制</button></div>`;
const howSteps = steps => steps.map(([text,c],k)=>`<div class="step-n"><i>${k+1}</i><div>${text}${c?cmdBox(c):""}</div></div>`).join("");
/* 配置里能交给 AI 做的事，按钮只有一个：绑了订阅或 API Key（小清自己的 AI）→「让小清来接/来修」，在终端里一步步做；
   有别的 AI 来报到 →「交给 它」；都没有 → 才「复制给 AI 的话」。只有本人能做的（系统权限）不走 AI。 */
function aiDoer(){
  const st=D.settings||{}, m=st.engine||"";
  if(apiReady(st)) return {here:true,name:engName("api")};
  if(LOCAL_MAIN(m)){ const sub=(S.subs||[]).find(x=>x.name===m); if(!S.subs||SUB_OK(sub)) return {here:true,name:(sub||{}).label||engName(m)}; }
  const d=obDriver(st); return d&&d.online?{here:false,name:d.name}:null;
}
function handedSay(r,next){   // background work asked of 小清: 小清's own AI does it here; else the AI that said hello; else a prompt to copy
  const who=aiDoer();
  if(who&&who.here) return toast(`已交由小清后台处理，${next}`);
  if(r.name&&r.online) return toast(`已交由 ${r.name} 处理，${next}`);
  toast("还没有可用的 AI，请先在「设置 → AI 引擎」里连接一个");
}
function fixBtn(what,label){
  const who=aiDoer();
  return who?`<button class="btn pri" onclick="setupAsk('${what}')" title="由 ${esc(who.name)} 执行">${who.here?label:"交由 "+esc(who.name)}</button>`
    :`<button class="btn pri" onclick="S.setTab='ai';go('sys')">连接 AI</button>`;
}
const fixTab=()=>(setupProblems()[0]||{}).tab||"ai";   // 「去配好」 opens the page the first problem belongs to
const wxOn = s => !!((s.wechat||{}).enabled&&(s.wechat||{}).installed);
function setupChecks(){
  const st=D.settings||{}, s=D.system||{}, r=s.record||{}, here=s.here||{}, found=s.engines||{}, tests=st.engine_tests||{}, me=st.me||{};
  const manual=st.intake_mode==="manual", reading=!manual&&(Object.keys(SRC_LABELS).some(k=>srcStatus(k,st,s)[0]==="ok")), busy=S.testing||{};
  const local=(name,job)=>{ const label=ENGINE_NAME[name], t=tests[name];
    if(found[name]===false) return {state:"bad",text:`本机尚未安装 ${label}，${job}。请在上方切换已安装的引擎，或配置 API Key。`};
    const sub=(S.subs||[]).find(x=>x.name===name);
    if(busy[name]) return {state:"todo",text:"正在测试连接，预计耗时 1–2 分钟…"};
    const dn=((D.system||{}).ai_down||{})[name];   // set up fine, just out for now (limit used up …): said once, at the top right
    if(dn) return {state:"bad",out:true,text:esc(dn.text)+"。",ctl:`<button class="btn ghost" onclick="testEngine('${name}')">重新测试</button>`};
    if(!t?.error&&sub&&SUB_OK(sub)&&sub.models?.length) return {state:"ok",text:`${esc(sub.label)} 已连接。`};
    if(!t) return {state:"todo",text:`${label} 已安装，尚未测试连接。`,ctl:`<button class="btn pri" onclick="testEngine('${name}')">测试连接</button>`};
    if(!t.ok&&/额度用完|被限流/.test(t.error||"")&&!(((D.system||{}).ai_down||{})[name])) return {state:"ok",text:`${label} 的额度已恢复（上次测试时已用尽）。`,ctl:`<button class="btn ghost" onclick="testEngine('${name}')">重新测试</button>`};   // over: not a step to do
    if(!t.ok) return {state:"bad",text:`${label} 连接失败：${esc(t.error||"无响应")}`,ctl:`<button class="btn pri" onclick="testEngine('${name}')">重新测试</button>`};
    return {state:"ok",text:`${label} 已连通（${esc(t.at||"")}）。`,ctl:`<button class="btn ghost" onclick="testEngine('${name}')">重新测试</button>`}; };
  const cindyState=(c,job)=>c.ready&&c.same_project?{state:"ok",text:"Cindy 定时任务运行正常（每 5 分钟检查一次）。"}
    :{state:"bad",text:`Cindy 尚未完成配置，${job}。`,ctl:`<button class="btn pri" onclick="S.setTab='ai';render()">前往配置</button>`};
  const out=[];
  out.push({key:"listener",tab:"ai",need:false,title:"后台服务",...(s.listener==="运行中"?{state:"ok",text:"运行中。负责消息同步、任务调度与提醒推送。"}
    :{state:"bad",text:`未运行，自动同步与任务调度已暂停。${here.client?"请从开始菜单重新启动「小清」，等待约 1 分钟。":"请点击菜单栏超级清单图标 →「重启监听」。"}`})});
  const pb=s.problems||{};   // what keeps failing right now, read from the recent errors
  if(pb.proxy) out.push({key:"proxy",tab:"tool",need:true,title:"网络代理",state:"bad",text:`系统已配置网络代理（${esc(pb.proxy)}），但代理客户端未启动，导致无法连接飞书。请启动代理软件或在系统设置中关闭代理，约 1 分钟后自动恢复。`});
  if(r.feishu_ready&&pb.scopes) out.push({key:"feishu_scope",tab:"tool",ai:"feishu",need:true,title:"飞书权限",state:"bad",text:`飞书权限不足${pb.scopes.length?`（缺少 ${esc(pb.scopes.join("、"))}）`:""}，可能导致会议纪要或聊天记录无法同步。补充授权即可恢复（需在浏览器中确认）。`});
  if(r.feishu_ready&&pb.fields) out.push({key:"feishu_fields",tab:"tool",ai:"feishu",need:true,title:"飞书事项表",state:"bad",text:`事项表缺少必要字段（${esc(pb.fields)}），AI 代做功能暂不可用。补齐字段即可恢复，不影响现有数据。`});
  const eng=st.engine||"codex", c=st.cindy||{};
  const outside=(v,job)=>{ const name=engName(v), d=(st.drivers||[]).find(x=>x.name===name);
    return d&&d.online?{state:"ok",text:`${esc(name)} 在线，应用打开时可接收任务${d.model?`（${esc(d.model)}）`:""}。`}
      :{state:"bad",text:`${esc(name)} 当前离线${d&&d.seen?`（上次在线：${esc(d.seen)}）`:""}，${job}。请切换其他 AI。`}; };
  const p=defaultProvider(st);
  const providerCheck=(account=p)=>{
    const p=account;
    const t=p?p.test:tests.api, name=p?.name||st.api?.target?.[0]||"供应商";
    const down=s.ai_down?.["api:"+p?.id]||(eng==="api"&&s.ai_down?.api);
    return {state:down?"bad":t?.ok?"ok":t?.ok===false?"bad":"todo",
      text:esc([name,p?.model,down?.text||(t?.ok?"连接通过":t?.error||"未测试"),t?.at].filter(Boolean).join(" · ")),
      ctl:p?`<button class="btn" ${S.providerBusy?"disabled":""} onclick="providerAction('test','${p.id}')">重新测试</button>`:'<button class="btn" onclick="S.setTab=\'ai\';render()">前往配置</button>'};
  };
  const who=(v,job,cindyJob)=>v.startsWith("api:")?providerCheck(st.provider_setup?.profiles.find(p=>p.id===v.slice(4))):v==="api"?providerCheck():String(v).startsWith("driver:")?outside(v,job):v==="cindy"?cindyState(c,cindyJob||job):local(v,job);
  if(st.provider_setup&&(eng!=="api"||roleProvider(st)?.id!==p?.id)) out.push({key:"provider",tab:"ai",need:false,title:"默认供应商",
    ...(p||st.api?.key?providerCheck():{state:"off",text:"尚未设置",ctl:'<button class="btn ghost" onclick="providerEdit()">添加供应商</button>'})});
  out.push({key:"engine",tab:"ai",need:true,title:eng==="api"&&roleProvider(st)?.id===p?.id?"默认供应商":`执行引擎：${engName(roleValue(st,"engine"))}`,...who(roleValue(st,"engine"),"交由 AI 的事项暂无法执行","交由 AI 的事项暂无法开工")});
  const sort=roleValue(st,"engine_sort");
  if(reading&&sort!==roleValue(st,"engine")) out.push({key:"sort",tab:"ai",need:true,title:`整理引擎：${engName(sort)}`,...who(sort,"会议与聊天事项暂无法提取")});
  out.push({key:"me",tab:"more",need:!!reading,title:"个人信息与称呼",...(me.name?{state:"ok",text:`${esc(me.name)}${(me.aliases||[]).length?`，别名：${esc(me.aliases.join("、"))}`:""}。会议与聊天中提及上述称呼时将归为你的事项。`,ctl:`<button class="btn ghost" onclick="S.ob={step:0};render()">编辑</button>`}
    :{state:reading?"bad":"todo",text:reading?"还没填你的名字：会议和聊天里指派给你的事认不出来，收不进你的待办。填一下名字即可。":"尚未填写。填写后系统才能准确识别会议和聊天中指派给你的事项。",ctl:`<button class="btn pri" onclick="S.ob={step:0};render()">前往填写</button>`})});
  const wxBad=wxOn(s)&&((s.wechat.status||{}).ok===false);
  if(r.feishu_ready&&r.feishu_broken) out.push({key:"feishu",tab:"tool",ai:"feishu",need:true,title:"飞书",state:"bad",
    text:`已接入，但自 ${esc(r.feishu_broken.since||"刚才")} 起无法读取：${esc(r.feishu_broken.why||"原因未知")}。会议、聊天与飞书任务暂无法同步，重新授权登录即可恢复。`});
  const fda=wxBad&&(s.wechat.status||{}).fda;   // macOS keeps WeChat's files from 小清: only the owner can allow it
  if(!fda&&wxStale(s)&&!wxBlocked(s)) out.push({key:"wechat-keys",tab:"tool",need:true,title:"需要手动获取微信最新消息",state:"bad",text:wxKeysText(s),ctl:wxKeysBtn()});
  if(fda) out.push({key:"wechat",tab:"tool",need:true,title:"微信：缺少系统权限",state:"bad",text:"macOS 尚未授予超级清单后台读取微信聊天文件的权限，需在系统设置中手动开启，开启后点击「已开启，检测」。"+fdaNote(),ctl:fdaBtn()});
  // 只有原来接好、现在断了的才算待处理；开始接入没接完的只在数据接入那一行标「未完成」，不打扰本人
  const extraSources=DIRECT_SOURCES.map(k=>{const [state,label]=srcStatus(k,st,s), name=SRC_LABELS[k], err=srcError(k,s);
    return {key:k,tab:"tool",src:k,title:state==="bad"?`${name}读取异常`:name,state:state==="ok"?"ok":state==="bad"?"bad":"off",need:state==="bad",
      text:state==="bad"?`${name}已接入，但现在读不到新内容${err?`：${esc(err)}`:""}。这里的新消息暂时收不进来，重新检测或重新接入即可恢复。`:srcPending(k,st)?"开始接入但没完成，不影响使用，可随时在数据接入里继续。":label,
      ctl:`<button class="btn ghost" onclick="S.srcOpen={${k}:true};S.setTab='tool';render()">管理</button>`};});
  if(wxBad&&!fda){ const err=(s.wechat.status||{}).error||"";
    out.push({key:"wechat-read",tab:"tool",src:"wechat",need:true,title:"微信读取异常",state:"bad",text:`微信已接入，但现在读不到新消息${err?`：${esc(err)}`:""}。微信里的新消息暂时收不进来；打开微信后在数据接入里点「检测读取」即可恢复。`}); }
  const unfinished=["feishu","wechat","slack",...DIRECT_SOURCES,"jira"].filter(k=>srcPending(k,st)).map(k=>SRC_LABELS[k]);
  const have=Object.keys(SRC_LABELS).filter(k=>srcStatus(k,st,s)[0]==="ok").map(k=>SRC_LABELS[k]);
  const manage=`<button class="btn ghost" onclick="S.setTab='tool';render()">${have.length||unfinished.length?"管理":"前往接入"}</button>`;
  out.push({key:"tools",tab:"tool",need:false,title:"办公工具",state:have.length?"ok":"off",
    text:[have.length?"已接入 "+have.join("、")+(manual?"；当前已暂停自动接入":""):"尚未接入任何工具",unfinished.length?"开始接入但没完成："+unfinished.join("、")+"，不影响使用，可随时在数据接入里继续":""].filter(Boolean).join("。"),ctl:manage},...extraSources);
  for(const [k,x] of Object.entries(st.context_sources||{})) if(CONTEXT_DESC[k]&&x.connected&&x.enabled&&x.error)
    out.push({key:k,tab:"tool",src:k,need:true,title:`${x.name}读取异常`,state:"bad",text:`${esc(x.name)}已接入，但最近一次读取失败：${esc(x.error)}。这里的资料暂时不会更新，重新配置或重新授权即可恢复。`});
  const store=s.store||{};
  out.push({key:"store",tab:"data",need:false,title:"数据存储",...(store.failed?{state:"todo",text:`数据已安全保存在本地；另有 ${store.failed} 条待同步。`,ctl:`<button class="btn" onclick="retryBackup()">重试</button>`}
    :{state:"ok",text:`${STORE_NAME[r.mode||"feishu"]||""}${r.mode==="device"?"":"，本地同步保留副本"}。`,ctl:`<button class="btn ghost" onclick="S.setTab='store';render()">更改</button>`})});
  return out;
}
function copySetupPrompt(){ toast("这种接入方式已停用"); }
// 待处理只放真正坏了、不处理就影响使用的事；没测过、没接完的可选设置都不算。AI 只是暂时用完额度：顶部单独说一次，不算配置步骤
const setupProblems = () => setupChecks().filter(x=>x.need&&x.state==="bad"&&!x.out);
/* 「待处理」浮层里每条一个按钮：直接打开处理它的地方 */
function openFix(key){
  const x=setupChecks().find(c=>c.key===key)||{}; S.health=false;
  if(key==="me"){ S.ob={step:0}; return render(); }
  if(x.src) S.srcOpen={...(S.srcOpen||{}),[x.src]:true};
  S.setTab=x.tab||"ai"; go("sys");
}
function checkList(){
  const list=setupChecks(), bad=setupProblems(), MARK={ok:"✓",bad:"!",todo:"…",off:""};
  const sum=bad.length?`<div class="sum ${bad.some(x=>x.state==="bad")?"bad":"todo"}"><div><b>还需完成 ${bad.length} 项配置</b><br><span>每完成一项，对应状态将自动变为绿色。</span></div>${bad.some(x=>x.ai)?fixBtn("fix","由小清配置"):""}</div>`
    :`<div class="sum"><div><b>配置完成，可正常使用</b></div></div>`;
  return sum+`<div class="list">${list.map(x=>`<div class="chk ${x.state}"><span class="mark">${MARK[x.state]}</span><div><div class="k">${esc(x.title)}${x.need||x.state==="ok"?"":`<span class="hint" style="margin:0 0 0 8px;font-weight:400">可选</span>`}</div><div class="d">${x.text}</div></div><div class="ctl">${probCtl(x)}</div></div>`).join("")}</div>`;
}
/* one problem's one action: its own button, or 小清 fixes it, or the page it lives on */
const probCtl=x=>x.state==="ok"?(x.ctl||""):x.ctl||(x.ai?fixBtn(x.ai,"由小清修复"):x.tab&&x.tab!==S.setTab?`<button class="btn ghost" onclick="S.setTab='${x.tab}';render();document.querySelector('.main').scrollTop=0">前往处理</button>`:"");
/* this page's problems, each once, said where it is fixed (those shown in their own rows are skipped) */
function problemRows(tab,skip=[]){
  const list=setupProblems().filter(x=>x.tab===tab&&!skip.includes(x.key));
  return list.length?setSec("fix","","",list.map(x=>setRow(x.title,x.text,probCtl(x))).join("")):"";
}
/* 读微信要 macOS 的「完全磁盘访问权限」：只有本人能开。一个按钮打开那一页并选中小清，之后自动检测；步骤收起来，要看再点 */
function wxFdaSteps(app){
  const name=String(app||"").split("/").pop().replace(/\.app$/,"")||"超级清单", where=String(app||"").replace(/^\/Users\/[^/]+/,"~")||"~/Applications/超级清单.app";
  const steps=[
    `点击「打开权限设置」：系统将打开「系统设置 → 隐私与安全性 → 完全磁盘访问权限」，并同步在访达中定位 <b>${esc(name)}</b>。`,
    `将访达中选中的「${esc(name)}」拖入权限列表；或点击列表下方 <b>＋</b>，按 <span class="kbd">⌘</span> <span class="kbd">Shift</span> <span class="kbd">G</span> 粘贴 <code>${esc(where)}</code> 后点击「打开」（需验证开机密码或触控 ID）。`,
    `确认「${esc(name)}」右侧开关呈<b>蓝色</b>开启状态。如果列表里原来就有「${esc(name)}」但读取仍失败，先选中它点 <b>－</b> 移除，再重新添加。`,
    `回到超级清单点击「已开启，检测」：软件会重启后台使权限生效，并显示检测结果。`];
  return `<ol class="wx-steps">${steps.map(x=>`<li>${x}</li>`).join("")}</ol>`;
}
function fdaBtn(){   // both buttons stay: the owner can open the settings again, or say it is done, at any time
  const c=S.fdaCheck||{};
  return `<button class="btn ${S.fdaOpened?"":"pri"}" onclick="fdaGo()">打开权限设置</button><button class="btn ${S.fdaOpened?"pri":""}" ${c.busy?"disabled":""} onclick="fdaCheck()">${c.busy?"检测中…":"已开启，检测"}</button>`;
}
function fdaNote(){
  const c=S.fdaCheck||{};
  return c.busy?`<div class="d">${esc(c.text||"正在检测…")}</div>`:c.error?`<div class="d" style="color:var(--red)">${esc(c.error)}</div>`:"";
}
function wxFdaRow(app){
  const name=String(app||"").split("/").pop().replace(/\.app$/,"")||"超级清单后台";
  return setRow("缺少系统权限",`macOS 默认限制读取微信本地文件，需授予「${esc(name)}」完全磁盘访问权限（只需一次，软件更新后仍然有效）。开启后点击「已开启，检测」，软件将重启后台使权限生效。数据仅在本地读取，不上传。`,fdaBtn(),
    fdaNote()+`<details class="wx-how" ${S.fdaHow?"open":""} ontoggle="S.fdaHow=this.open"><summary>查看操作步骤</summary>${wxFdaSteps(app)}</details>`);
}
async function fdaGo(){
  if(!LIVE) return toast("演示模式下无法打开系统设置");
  try{ await api("/api/wechat/fda",{}); }catch(e){ return toast(e.message||"打开失败"); }
  S.fdaOpened=true; S.fdaCheck=null; S.fdaHow=true; render();
}
// back from System Settings: check once by itself, so the owner does not have to come back and click
window.addEventListener("focus",()=>{ if(S.fdaOpened&&!(S.fdaCheck||{}).busy&&!(S.fdaCheck||{}).error) fdaCheck(); });
async function fdaBack(ms){   // the background restarts: wait until the service answers again
  const end=Date.now()+ms; await new Promise(r=>setTimeout(r,2500));
  while(Date.now()<end){ try{ await api("/api/state",null,8000); return true; }catch(e){} await new Promise(r=>setTimeout(r,1500)); }
  return false;
}
async function fdaCheck(){
  if(!LIVE) return toast("演示模式下暂不支持检测");
  if((S.fdaCheck||{}).busy) return;
  S.fdaCheck={busy:true,text:"正在重启后台，使新权限生效…"}; render();
  try{ await api("/api/wechat/fda",{restart:true}); }
  catch(e){ S.fdaCheck={error:e.message||"无法重启后台"}; return render(); }
  if(!(await fdaBack(60000))){ S.fdaCheck={error:"后台未能重新启动：请点击菜单栏超级清单图标 →「重启监听」，再点「已开启，检测」。"}; return render(); }
  S.fdaCheck={busy:true,text:"正在检测微信读取，约 30 秒…"}; render();
  let r; try{ r=await api("/api/wechat/check",{},120000); }catch(e){ r={ok:false,error:"检测未完成，无法连接本地服务"}; }
  if(r.ok){ S.fdaCheck=null; S.fdaOpened=false; toast("已获得权限，微信读取正常"); try{ await api("/api/wechat/retry",{}); }catch(e){} return load(); }
  S.fdaCheck={error:r.fda?`仍未获得权限：请确认列表中「${String(r.fda).split("/").pop().replace(/\.app$/,"")}」的开关已打开（蓝色）。如果它原来就在列表里，先选中它点「－」移除，再重新添加。`:(r.error||"读取失败")};
  await load();
}



/* ---------- 系统权限：按用到的功能列（不用的不列）。后台每几分钟自己查一遍；Mac 外壳不受后台卡住影响，也查一遍
   （在后台同样的进程里跑探针，带超时），直接交给页面（window.shellPermissions）。掉了的在顶部卡片、设置和新手引导里都看得到，
   按钮直接去对应的设置页，回来自动再查 ---------- */
const PERM_STATE={on:["eng-state ok","已开启"],off:["eng-state bad","没开"],closed:["eng-state","已关闭"],unknown:["eng-state","待检测"]};
const macShell=()=>window.webkit?.messageHandlers?.permissionAction;
const isMacApp=()=>!!document.documentElement?.classList?.contains("macapp");
window.shellPermissions=state=>{ S.shellPerm=state; S.shellPermAt=Date.now(); for(const k of Object.keys(S.permCheck||{})) permSettle(k); render(); };
function permFolders(probe){   // which folders the shell's probe could not read: hung (tonight's case) or refused
  const bad=Object.entries(probe||{}).filter(([,v])=>v==="hang"||v==="denied");
  const name=p=>{ const parts=String(p).split("/").filter(Boolean); const last=parts.pop()||p; return /\.[a-z]+$/i.test(last)?(parts.pop()||last):last; };
  return bad.length?{names:[...new Set(bad.map(([p])=>name(p)))].join("、"),hang:bad.some(([,v])=>v==="hang")}:null;
}
function permItems(){
  const P=D.permissions||{}, sh=S.shellPerm;
  return (P.items||[]).map(x=>{
    if(!sh) return x;
    if(x.key==="fda"&&sh.probe&&Object.keys(sh.probe).length){
      const bad=permFolders(sh.probe);
      return bad?{...x,state:"off",problem:`后台读不到「${bad.names}」：${bad.hang?"读的时候被系统挂起，等不到结果":"被系统拒绝读取"}，多半是完全磁盘访问失效`}:{...x,state:"on",problem:""};
    }
    if(x.key==="notify"&&sh.notify){   // the system's switch; the owner's own (in 超级清单) wins when it is off
      const on=["authorized","provisional"].includes(sh.notify);
      if(x.enabled===false) return {...x,state:"closed",problem:"",system:on?"on":"off"};
      return {...x,state:on?"on":"off",problem:on?"":sh.notify==="notDetermined"?"还没有允许超级清单发通知":"超级清单的通知被关掉了"};
    }
    if(x.key==="background"&&["on","off"].includes(sh.background)){
      if(sh.background==="off"&&x.owner_off) return {...x,state:"closed",problem:""};
      return {...x,state:sh.background,problem:sh.background==="off"?(sh.background_detail||"「超级清单后台」不在后台运行（登录项里被关掉，或后台任务没装上）"):""};
    }
    return x;
  });
}
/* 每项只留两行：一行状态、一行影响（十几个字）；为什么、怎么开收进「怎么开」 */
const PERM_USE={data:"后台起不来",wechat:"收不到微信",folders:"AI 进不了项目文件夹",ai:"读不到 AI 的资料"};
const PERM_IMPACT={notify:"有事找你时不会弹提醒",background:"关掉窗口后不收消息，AI 不干活",storage:"存不了数据，也没法更新"};
function permUses(x){   // what 完全磁盘访问 is for (the background says; older ones only wrote the reasons)
  if(Array.isArray(x.uses)) return x.uses;
  const w=(x.why||[]).join("|"), u=[];
  if(/数据/.test(w)) u.push("data"); if(/微信/.test(w)) u.push("wechat"); if(/项目文件夹/.test(w)) u.push("folders"); if(/记忆|AI 的资料|AI 留下/.test(w)) u.push("ai");
  return u;
}
function permImpact(x,skip=[]){
  if(x.key!=="fda") return PERM_IMPACT[x.key]||"";
  const u=["data","wechat","folders","ai"].filter(k=>permUses(x).includes(k)&&!skip.includes(k)).map(k=>PERM_USE[k]);
  return (u.length?u:["后台读不到这些文件夹"]).slice(0,2).join("，");
}
function permStatus(x){
  const p=x.problem||"";
  if(x.state==="on") return "已开启"; if(x.state!=="off") return "待检测";
  if(x.key==="fda") return "后台读不到你的文件夹";
  if(x.key==="notify") return /还没有/.test(p)?"还没允许通知":"通知被关掉了";
  if(x.key==="storage") return "文件夹写不进去";
  if(x.key==="background") return /起不来/.test(p)?"后台起不来，重启电脑后也不会自己恢复":/快捷方式/.test(p)?"开机自启的快捷方式丢了":/开机自启/.test(p)?"开机自启被关掉了"
    :/没有装上/.test(p)?"后台任务没装上":/等你允许/.test(p)?"登录项里等你允许":/还没有设成/.test(p)?"还没设成登录时打开":/登录项里.*被关掉了/.test(p)?"登录项里被关掉了":"没在后台运行";
  return "没开";
}
const permHow=(x,why=true)=>[why?x.problem:"",x.fix].filter(Boolean).map(t=>esc(String(t).replace(/[。；]+$/,""))).join("。")+"。";
const permHowBox=(x,why,open)=>`<details class="wx-how" ${open?"open":""}><summary>怎么开</summary><p class="d">${permHow(x,why)}</p></details>`;
const BG_OFF_TEXT="关掉后，重启电脑后不会自己在后台运行：不再收消息、不再让 AI 干活。";   // 只关开机和登录时的自动运行；这次正在跑的后台和 AI 作业不打断
function permButtons(x,ob){   // on: 关闭 (完全磁盘访问 only in System Settings); closed: 打开; not on yet: 打开设置 + 已开启，检测
  const [cls,label]=PERM_STATE[x.state]||PERM_STATE.unknown, c=(S.permCheck||{})[x.key]||{}, opened=(S.permOpened||{})[x.key], go=x.open||x.key;
  const chip=`<span class="${cls}">${label}</span>`;
  if(x.state==="on") return chip+(ob||x.key==="storage"?"":`<button class="btn" onclick="permSwitch('${x.key}',false)">关闭</button>`);
  if(x.state==="closed") return chip+`<button class="btn pri" onclick="permSwitch('${x.key}',true)">打开</button>`;
  return chip+`<button class="btn ${opened?"":"pri"}" onclick="permGo('${go}')">${x.key==="notify"&&ob?"打开通知":"打开设置"}</button><button class="btn ${opened?"pri":""}" ${c.busy?"disabled":""} onclick="permCheck('${x.key}')">${c.busy?"检测中…":"已开启，检测"}</button>`;
}
function permQuietRow(x){   // 夜里安静: notifications wait and come in the morning
  const q=x.quiet_hours||{on:true,from:"23:00",to:"08:00"};
  return `<div class="perm-quiet d"><label><input type="checkbox" ${q.on?"checked":""} onchange="permQuiet(this.checked)"> 夜里不弹</label>
    <input type="time" aria-label="开始" value="${esc(q.from)}" onchange="permQuiet(true,this.value,null)"> 到 <input type="time" aria-label="结束" value="${esc(q.to)}" onchange="permQuiet(true,null,this.value)">，攒到时间过了再一起发</div>`;
}
function permRow(x,ob=false){   // ob: 新手引导里只说为什么要、引导打开，不摆诊断，也不放关闭
  const c=(S.permCheck||{})[x.key]||{}, opened=(S.permOpened||{})[x.key];
  const desc=x.state==="off"&&!ob?`<span class="perm-bad">${esc(permStatus(x))}</span><br>影响：${esc(permImpact(x))}`:esc((x.why||[]).join("；"));
  const below=(c.busy?`<div class="d">正在检测…</div>`:c.error?`<div class="d perm-bad">${esc(c.error)}</div>${permHowBox(x,!ob,true)}`
    :!["on","closed"].includes(x.state)?permHowBox(x,!ob,opened):"")+(x.key==="notify"&&!ob&&x.state==="on"?permQuietRow(x):"");
  return setRow(esc(x.title),desc,permButtons(x,ob),below);
}
function permRows(ob=false,keep=()=>true){ const L=permItems().filter(keep); return L.length?L.map(x=>permRow(x,ob)).join(""):`<div class="empty">你选的功能不需要额外的系统权限</div>`; }
function permPage(){ return setSec("perm","","",permRows()); }
/* 顶部卡片：没开的每项两行，后台因为读不到文件夹起不来时和完全磁盘访问合成一项。没修好之前一直在（这次打开可以先收起） */
function permCardItems(){
  const off=permItems().filter(x=>x.state==="off"), fda=off.find(x=>x.key==="fda"), bg=off.find(x=>x.key==="background"&&x.open==="fda");
  return off.filter(x=>!(fda&&x===bg)).map(x=>fda&&bg&&x===fda
    ?{...x,title:"完全磁盘访问失效",status:"后台起不来，重启电脑后也不会自己恢复",impact:permImpact(x,["data"]),problem:[fda.problem,bg.problem].filter(Boolean).map(t=>String(t).replace(/[。；]+$/,"")).join("；")}
    :{...x,status:permStatus(x),impact:permImpact(x)});
}
function permCard(){
  const off=permCardItems(); if(!off.length||S.permHide) return "";
  return `<div class="perm-card" role="alert"><div class="perm-h"><b>需要你处理：${off.length} 项系统权限</b><button class="lnk" onclick="S.permHide=true;render()">先收起</button></div>${off.map(x=>{ const c=(S.permCheck||{})[x.key]||{};
    return `<div class="perm-i"><div class="perm-t"><div><b>${esc(x.title)}</b>：${esc(x.status)}</div><div class="d">影响：${esc(x.impact)}</div>${c.error?`<div class="d perm-bad">${esc(c.error)}</div>`:""}${permHowBox(x,true,!!c.error)}</div>
      <div class="perm-b"><button class="btn pri" onclick="permGo('${x.open||x.key}')">打开设置</button><button class="btn" ${c.busy?"disabled":""} onclick="permCheck('${x.key}')">${c.busy?"检测中…":"已开启，检测"}</button></div></div>`; }).join("")}</div>`;
}
async function permGo(key){
  if(!LIVE) return toast("演示模式下无法打开系统设置");
  const shell=macShell();
  if(shell) shell.postMessage("open:"+key);   // the shell opens it even when the background is stuck (通知: the system asks first)
  else { try{ await api("/api/permissions",{op:"open",key}); }catch(e){ return toast(e.message||"打开失败"); } }
  S.permOpened={...(S.permOpened||{}),[key]:true}; render();
}
/* 自己的开关：通知（超级清单的总开关）、后台运行可以在这里关、再开；完全磁盘访问只能在系统设置里关 */
async function permSwitch(key,on){
  if(!LIVE) return toast("演示模式下不能切换");
  const x=permItems().find(i=>i.key===key)||{title:key};
  if(key==="fda"){ toast("完全磁盘访问只能在系统设置里关，已经帮你打开那一页"); return permGo("fda"); }
  if(key==="background"&&!on&&!(await openConfirm({title:"关闭后台运行？",body:BG_OFF_TEXT,confirmText:"关闭",danger:true}))) return;
  try{
    const r=await api("/api/permissions",{op:key,on},30000);
    if(r.permissions) D.permissions=r.permissions;
    if(key==="background"&&r.shell&&macShell()) macShell().postMessage(on?"bg:on":"bg:off");   // the packaged app's login item is its own
  }catch(e){ return toast(e.message||"没切换成功，稍后再试一次"); }
  toast(on?`已打开「${x.title}」`:`已关闭「${x.title}」`);
  render();
  const now=permItems().find(i=>i.key===key);
  if(key==="notify"&&on&&now&&now.state!=="on") permGo("notify");   // the owner's switch is on; the system's may still be off
  else if(key!=="notify") setTimeout(()=>permCheck(key,true),1200);   // see that it took
}
async function permQuiet(on,from,to){
  if(!LIVE) return toast("演示模式下不能修改");
  try{ const r=await api("/api/permissions",{op:"quiet",on,...(from?{from}:{}),...(to?{to}:{})}); if(r.permissions) D.permissions=r.permissions; }
  catch(e){ return toast(e.message||"没保存成功"); }
  toast(on?"已保存安静时段":"夜里也会弹通知"); render();
}
// back in 超级清单 (from System Settings, say): look again by itself; what was just opened gets a result line
let permFocusAt=0;
window.addEventListener("focus",()=>{
  if(!LIVE||!D||Date.now()-permFocusAt<5000) return;
  permFocusAt=Date.now();
  const opened=Object.keys(S.permOpened||{}).filter(k=>S.permOpened[k]&&!((S.permCheck||{})[k]||{}).busy);
  if(opened.length) return opened.forEach(k=>permCheck(k));
  api("/api/permissions",{},30000).then(r=>{ if(r.permissions){ D.permissions=r.permissions; render(); } }).catch(()=>{});
});
function permBlocked(key){   // what cannot be checked from here, said plainly with the next step
  if((D.permissions||{}).platform!=="mac"||macShell()||!["notify","background"].includes(key)) return "";
  if(isMacApp()) return "这个版本的超级清单 App 太旧，查不了通知和后台：退出超级清单，装一次新版再点检测";
  return key==="notify"?"浏览器里查不到 Mac 的通知设置：请在超级清单 App 里点「已开启，检测」":"";
}
function permSettle(key,final=false){   // the look this click asked for came in: say the result, or why there is none
  const c=(S.permCheck||{})[key]; if(!c||!c.busy||!c.waiting) return;
  if(macShell()&&!final&&(S.shellPermAt||0)<c.asked) return;   // an older look: wait for this one
  const x=permItems().find(i=>i.key===key);
  if(!x||x.state==="unknown"){
    if(final) S.permCheck[key]={error:permBlocked(key)||(macShell()?"没等到检测结果：超级清单 App 没有回音。退出超级清单再打开，然后再点一次":"没查出来：稍后再点一次「已开启，检测」")};
    return;
  }
  delete S.permCheck[key];
  if(x.state==="on"){ S.permOpened={...(S.permOpened||{}),[key]:false}; if(!c.quiet) toast(`检测完：「${x.title}」已开启`); }
  else if(x.state==="closed"){ if(!c.quiet) toast(`「${x.title}」现在是关着的，要用就点「打开」`); }
  else S.permCheck[key]={error:`检测完还是没开：${permStatus(x)}`};
}
async function permCheck(key,quiet=false){
  if(!LIVE) return toast("演示模式下暂不支持检测");
  if(((S.permCheck||{})[key]||{}).busy) return;
  const shell=macShell(), asked=Date.now();
  S.permCheck={...(S.permCheck||{}),[key]:{busy:true}}; render();
  if(shell) shell.postMessage("check");   // the shell looks as the background would (new permissions count at once)
  try{ const r=await api("/api/permissions",{},30000); D.permissions=r.permissions||D.permissions; }
  catch(e){ if(!shell){ S.permCheck[key]={error:"检测没完成：连不上超级清单的后台。等它起来（或重新打开超级清单）再点一次"}; return render(); } }
  S.permCheck[key]={busy:true,waiting:true,asked,quiet};
  if(!shell) permSettle(key,true);
  else setTimeout(()=>{ permSettle(key,true); render(); },20000);   // the shell answers within its probe's timeout
  render();
}



/* ---------- 来源接入：开着的来源由超级清单自己检测、安装、授权、试读（sourcesetup.py），这里显示每一步 ---------- */
const SS_STATE={checking:["eng-state busy","检测中"],installing:["eng-state busy","安装中"],waiting:["eng-state warn","等你操作"],
  needs:["eng-state bad","要你处理"],ok:["eng-state ok","已接入"],failed:["eng-state bad","失败"]};
const SS_ICON={context:"google_workspace",ai:"terminal"};
const SS_NAMES={feishu:"飞书",wechat:"微信",wecom:"企业微信",dingtalk:"钉钉",slack:"Slack",telegram:"电报",jira:"Jira",mail:"邮箱",context:"Google / Microsoft 等资料",ai:"本机各 AI 的资料"};
const SS_ORDER=["feishu","wechat","wecom","dingtalk","slack","telegram","jira","mail","context","ai"];
function srcSetup(){   // what the background reported, plus a source chosen a moment ago (it shows at once)
  const st=D.settings||{}, v=st.sourcesetup||{}, order=[...(v.order||[])];
  for(const k of SS_ORDER) if(st["want_"+k]&&!order.includes(k)) order.push(k);
  order.sort((a,b)=>SS_ORDER.indexOf(a)-SS_ORDER.indexOf(b));
  return {order,jobs:v.jobs||{},names:v.names||{},busy:!!v.busy};
}
const ssActive=j=>["checking","installing","waiting"].includes((j||{}).state);
function ssButton(key,j){   // what the owner can do about this one right now; one that is stuck can also be let go (不接了)
  const off=`<button class="btn ghost" onclick="srcOff('${key}')">不接了</button>`;
  if(j.state==="failed") return `<button class="btn" onclick="srcStart('${key}')">重试</button>${off}`;
  if(j.state==="needs"){
    const a=String(j.action||"retry");
    if(a==="perm:fda") return `<button class="btn pri" onclick="permGo('fda')">去打开</button>${off}`;
    if(a.startsWith("open:")) return `<button class="btn pri" onclick="srcFill('${esc(a.slice(5))}')">去填写</button>${off}`;
    return `<button class="btn pri" onclick="srcStart('${key}')">去接入</button>${off}`;
  }
  return j.state?"":`<button class="btn pri" onclick="srcStart('${key}')">开始</button>`;
}
function srcJobRow(key){
  const v=srcSetup(), j=(v.jobs||{})[key]||{}, name=(v.names||{})[key]||SS_NAMES[key]||key, [cls,label]=SS_STATE[j.state]||["eng-state","等待开始"];
  const pct=j.state==="installing"&&j.progress!=null?Math.max(1,Math.min(100,j.progress)):null;
  const bar=ssActive(j)?`<div class="ss-bar${pct==null?" busy":""}"><i style="width:${pct==null?35:pct}%"></i></div>`:"";
  const text=j.state==="failed"?`${j.error||"接入失败"}`:(j.step||"等待开始");
  const link=j.state==="waiting"&&j.url?` <a href="${esc(j.url)}" target="_blank" rel="noopener">没弹出来？点这里打开</a>`:"";
  return `<div class="ss-row ${esc(j.state||"idle")}" data-src="${esc(key)}">${brandIcon(SS_ICON[key]||key,20)}<div class="ss-main"><div class="ss-top"><b>${esc(name)}</b><span class="${cls}">${label}${pct!=null?` ${pct}%`:""}</span></div><div class="ss-step">${esc(text)}${link}</div>${bar}</div><div class="ss-act">${ssButton(key,j)}</div></div>`;
}
function srcProgress(keys){   // 新手引导和「数据接入」页：开着的来源，每个一行
  keys=(keys||srcSetup().order||[]).filter(Boolean); if(!keys.length) return "";
  const jobs=srcSetup().jobs||{}, done=keys.filter(k=>(jobs[k]||{}).state==="ok").length, busy=keys.some(k=>ssActive(jobs[k]));
  if(busy) srcPoll();
  return `<div class="ss-list" role="status"><div class="ss-head"><b>接入进度</b><span>${done===keys.length?"全部已接入":`已接入 ${done} / ${keys.length}`}${busy?" · 正在进行":""}</span></div>${keys.map(srcJobRow).join("")}</div>`;
}
/* 顶部卡片：开着却没接好的来源（后台查出来的也在这），说清缺什么、点哪里补。
   「数据接入」页和新手引导里本来就有同样的一行（接入进度），那里不再叠一张；收起的这次打开超级清单期间不再出现，
   之后又有别的来源出问题时只显示新的那个 */
const SS_HIDDEN="xinxiang-ss-hidden";
function ssHidden(){
  const who=(D.gate||{}).user||"";
  if(!S.ssHidden||S.ssHidden.who!==who){ let keys=[]; try{ keys=JSON.parse(sessionStorage.getItem(`${SS_HIDDEN}:${who}`)||"[]"); }catch{}
    S.ssHidden={who,keys:new Set(Array.isArray(keys)?keys:[])}; }
  return S.ssHidden.keys;
}
const onToolPage=()=>S.view==="sys"&&(SET_ALIAS[S.setTab]||S.setTab||"ai")==="tool";
function ssProblems(){ const v=srcSetup(); return (v.order||[]).filter(k=>["needs","failed"].includes(((v.jobs||{})[k]||{}).state)); }
function setupCard(){
  const hidden=ssHidden(), bad=ssProblems().filter(k=>!hidden.has(k));
  if(!bad.length||S.ob||onToolPage()) return "";
  return `<div class="perm-card ss-card" role="alert"><div class="perm-h"><b>需要你处理：${bad.length} 个来源没接好</b><button class="lnk" onclick="srcHide()">先收起</button></div><div class="ss-list">${bad.map(srcJobRow).join("")}</div></div>`;
}
function srcHide(){
  const hidden=ssHidden();
  for(const k of ssProblems()) hidden.add(k);
  try{ sessionStorage.setItem(`${SS_HIDDEN}:${S.ssHidden.who}`,JSON.stringify([...hidden])); }catch{}
  render();
}
async function srcOff(key){   // 不接了: its switch goes off, it is no longer connected or asked about; 「接入」 brings it back
  if(!LIVE) return toast("演示模式下不能改");
  const name=(srcSetup().names||{})[key]||SS_NAMES[key]||key, v=srcSetup();
  D.settings={...(D.settings||{}),["want_"+key]:false,sourcesetup:{...v,order:(v.order||[]).filter(k=>k!==key)}};
  if(S.sourceDialog===key) S.sourceDialog=null;
  render();
  try{ ssApply(await api("/api/sources/setup",{op:"off",key},20000)); toast(`已不接${name}，以后想接在「设置 → 数据接入」里再点「接入」`); }
  catch(e){ toast(e.message||"没改成，稍后再试"); }
  load();
}
function ssApply(r){ if(r&&r.order) D.settings={...(D.settings||{}),sourcesetup:{order:r.order,jobs:r.jobs||{},names:r.names||{},busy:!!r.busy}}; }
async function srcStart(key){
  if(!LIVE) return toast("演示模式下不能接入");
  const v=srcSetup(); v.jobs={...(v.jobs||{}),[key]:{...((v.jobs||{})[key]||{}),state:"checking",step:"正在检测",error:""}};
  if(!(v.order||[]).includes(key)) v.order=[...(v.order||[]),key];
  D.settings={...(D.settings||{}),sourcesetup:v}; render();
  try{ ssApply(await api("/api/sources/setup",{op:"start",key},20000)); }catch(e){ return toast(e.message||"没开始，稍后再试"); }
  render(); srcPoll();
}
async function srcAuto(){
  if(!LIVE) return;
  try{ ssApply(await api("/api/sources/setup",{op:"auto"},20000)); render(); srcPoll(); }catch(e){}
}
/* 去填写: a token / account only the owner has. Its form is opened and the cursor put in the first box:
   in the guide in a dialog over it (the guide stays), elsewhere on 设置 → 数据接入, its card opened and scrolled to */
const FILL_FORM={slack:()=>{S.slackPaste=true;}, telegram:()=>{S.tgForm=S.tgForm||{};}, mail:()=>{S.mailForm=S.mailForm||{};}};
const fillable=id=>DIRECT_SOURCES.includes(id)||id==="slack"||id==="jira"||!!CONTEXT_DESC[id];
function fillRows(id,s){   // the same rows as the source's card on 数据接入
  if(DIRECT_SOURCES.includes(id)) return directSourceRows(id,s);
  if(id==="slack") return slackRow(s);
  if(id==="jira") return jiraRow(s);
  return contextRows(id,D.settings||{});
}
function srcFill(id){
  (FILL_FORM[id]||(()=>{ if(CONTEXT_DESC[id]) S.ctxForm=id; }))();
  if(S.ob&&fillable(id)){ S.sourceDialog=id; render(); return srcFocus("#ai-dialog"); }
  S.ob=null; S.sourceDialog=null; S.setTab="tool"; S.srcOpen={...(S.srcOpen||{}),[id]:true};
  if(S.view!=="sys") go("sys"); else render();
  srcFocus(`.src-card[data-src="${id}"]`);
}
function srcFocus(sel){   // scroll the form into sight and put the cursor in its first box (no box: its main button)
  const box=document.querySelector(sel); if(!box?.querySelector) return;
  const body=box.querySelector(".src-body")||box;
  const field=[...body.querySelectorAll("input:not([type=hidden]):not(:disabled),textarea:not(:disabled)")].find(x=>x.getClientRects().length)
    ||[...body.querySelectorAll("button.btn.pri:not(:disabled)")].find(x=>x.getClientRects().length);
  if(box.classList.contains("src-card")){
    scrollInPane(box,"start");
    if(field) scrollInPane(field,"nearest");
    box.classList.remove("src-flash"); void box.offsetWidth; box.classList.add("src-flash");
  }
  field?.focus({preventScroll:true});
}
function srcPoll(){   // while something is being connected: look every second and a half
  if(S.ssPolling||!LIVE) return; S.ssPolling=true;
  const tick=async()=>{
    let again=false;
    try{ const r=await api("/api/sources/setup",{},15000); ssApply(r); again=r.busy||Object.values(r.jobs||{}).some(ssActive); render(); }catch(e){ again=true; }
    if(again) setTimeout(tick,1500); else S.ssPolling=false;
  };
  setTimeout(tick,1500);
}

/* ---------- 问题反馈：随手记一条，攒起来一起交 ---------- */
const FEEDBACK_TO="ppt1748@gmail.com";
function feedbackMailto(){
  const b=D&&D.build||{}, v=b.version?`v${b.version}`:"版本未知", page=(document.querySelector("#ttl .context-title")||document.querySelector("#ttl"))?.textContent?.trim()||"事项";
  const body=["","","","---","版本："+v,"构建："+(b.commit||"未知"),"系统："+(b.system||"未知"),"当前页面："+page].join("\n");
  return `mailto:${FEEDBACK_TO}?subject=${encodeURIComponent("超级清单反馈 · "+v)}&body=${encodeURIComponent(body)}`;
}
function bugOpen(){ S.bugging={}; render(); setTimeout(()=>$("#bug-text")?.focus(),30); }
function bugClose(){ drafts.delete("bug-text"); S.bugging=null; render(); }
function bugView(){
  const n=(D.bugs||[]).filter(b=>b.status==="open").length;
  return `<div class="ob-mask" onclick="if(event.target===this)bugClose()"><div class="ob ob-compact" role="dialog" aria-modal="true" aria-label="反馈问题" style="width:min(520px,100%)">
    <div class="ob-h"><h2>反馈问题</h2><button class="d-close" aria-label="关闭" onclick="bugClose()">×</button></div><p class="ob-sub">简述遇到的问题及当时的操作场景。</p>
    <textarea id="bug-text" data-draft="bug-text" rows="4" style="width:100%" maxlength="2000" placeholder="例如：点击「更新」后长时间停留在更新中状态" onkeydown="if(event.key==='Escape')bugClose();if(event.key==='Enter'&&(event.metaKey||event.ctrlKey))bugSave()"></textarea>
    <p class="hint" style="margin:8px 2px 0">点击「记录」仅保存在本地，不会立即发送${n?`（当前已记录 ${n} 条）`:""}。后续提交时将附带超级清单版本号及运行错误日志，不包含你的事项或聊天内容。</p>
    <div class="ob-foot">${n?`<button class="btn ghost" onclick="bugClose();S.setTab='bugs';go('sys')">查看已记录（${n}）</button>`:""}<span style="flex:1"></span><button class="btn" onclick="bugClose()">取消</button><button class="btn pri" onclick="bugSave()">记录</button></div></div></div>`;
}
async function bugSave(){
  const el=$("#bug-text"), text=String(el&&el.value||"").trim(); if(!text) return el&&el.focus();
  if(LIVE){ try{ D.bugs=(await api("/api/bugs",{add:text},20000)).bugs; }catch(e){ return toast("记录失败，无法连接本地服务"); } }
  else (D.bugs ||= []).unshift({id:Date.now(),at:TODAY.slice(5)+" "+clock(),text,status:"open"});
  bugClose(); toast("已记录，可在「设置 → 问题反馈」中统一提交","查看",()=>{ S.setTab="bugs"; go("sys"); });
}
/* ---------- 聊天判断：读到的每条消息怎么处理的、为什么 ---------- */
const CL_TAG={item:["已建事项","ok"],merged:["已并入","ok"],settling:["沟通中","busy"],skip:["未建事项","amber"],drop:["已过滤","gray"],pending:["待提取","busy"],seen:["已处理","gray"]};
function chatlogPage(){
  if(!S.chatlog){ if(LIVE&&!S.chatlogLoading){ S.chatlogLoading=true; api("/api/chatlog",{},20000).then(r=>{S.chatlog=r.lines;}).catch(e=>{S.chatlog=[];toast(e.message);}).finally(()=>{S.chatlogLoading=false;render();}); }
    return `<div class="empty">${LIVE?"正在加载…":"演示模式下暂无聊天记录"}</div>`; }
  const f=S.clFilter||"", q=(S.clQ||"").trim().toLowerCase();
  const rows=S.chatlog.filter(x=>(!f||x.verdict===f)&&(!q||`${x.who} ${x.chat} ${x.text}`.toLowerCase().includes(q)));
  const count=k=>S.chatlog.filter(x=>x.verdict===k).length;
  const chips=[["","全部",S.chatlog.length],...Object.entries(CL_TAG).map(([k,[l]])=>[k,l,count(k)]).filter(x=>x[2])]
    .map(([k,l,n])=>`<button class="chip ${f===k?"on":""}" onclick="S.clFilter='${k}';render()">${l} ${n}</button>`).join("");
  const why=x=>x.verdict==="item"||x.verdict==="merged"?(x.why?`<a href="#" onclick="openItem(${x.why});return false">#${x.why}</a>`:"（原事项已删除）")
    :x.verdict==="pending"?"将在下一轮提取中交由 AI 分析":esc(x.why||"");
  const line=x=>{ const [l,tone]=CL_TAG[x.verdict]||[x.verdict,"gray"];
    return `<div class="row" style="display:block"><div style="display:flex;gap:8px;align-items:baseline;flex-wrap:wrap">
      <span class="eng-state ${tone==="ok"?"ok":tone==="busy"?"busy":tone==="amber"?"bad":""}">${l}</span><b>${esc(x.who||"")}</b>
      <span class="hint" style="margin:0">${esc(x.chat||"")}${x.p2p?" · 私聊":""} · ${esc(x.at||"")}</span>
      ${x.url?`<a class="hint" style="margin:0 0 0 auto" href="${esc(x.url)}" target="_blank" rel="noopener">原消息 ↗</a>`:""}</div>
      <div style="margin:4px 0 2px;white-space:pre-wrap;word-break:break-word">${esc(String(x.text||"").slice(0,300))}</div>
      <div class="hint" style="margin:0">${why(x)}</div></div>`; };
  return `<div class="chips" style="align-items:center"><button class="btn ghost" onclick="S.setTab='tool';render()">‹ 数据接入</button>${chips}<button class="btn ghost" style="margin-left:auto" onclick="S.chatlog=null;render()">刷新</button></div>
    <input data-draft="clq" style="width:100%;margin:8px 0" placeholder="按发送人、会话或内容搜索，例如 Carl" value="${esc(S.clQ||"")}" oninput="S.clQ=this.value;clearTimeout(S.clT);S.clT=setTimeout(()=>{render();const i=document.querySelector('.set-pane input');if(i){i.focus();i.setSelectionRange(i.value.length,i.value.length);}},250)">
    <p class="hint">聊天消息每 ${(D.system?.record||{}).poll_every||30} 分钟同步一次（可在「数据接入 → 过滤与频率」中调整），新消息将在下一轮同步后显示。</p>
    <div class="list">${rows.slice(0,300).map(line).join("")||'<div class="empty">暂无匹配的消息</div>'}</div>`;
}
function bugsPage(){
  const list=D.bugs||[], open=list.filter(b=>b.status==="open");
  const row=b=>`<div class="row flat mem"><span class="ud"></span><span class="pill ${b.status==="open"?"amber":"green"}" style="justify-self:start">${b.status==="open"?"待提交":"已提交"}</span><div style="min-width:0"><div class="t wrap">${esc(b.text)}</div><div class="s">${esc(b.at)}</div></div>
    <div class="acts"><button class="btn ghost" onclick="bugOp({remove:${b.id}})">删除</button></div></div>`;
  return `<div class="list">${setRow(open.length?`${open.length} 条待提交`:"暂无待提交记录",open.length?"提交至 GitHub 将打开预填好的 Issue 页面（需 GitHub 账号）；无账号可点击复制并发送给开发者。":"遇到异常时，可点击右上角「反馈问题」发邮件给我们。",
      `<button class="btn pri" onclick="bugOpen()">记录问题</button>${open.length?`<button class="btn" onclick="bugHandIn('copy')">复制全部</button><button class="btn" onclick="bugHandIn('github')">提交到 GitHub</button>`:""}`)}</div>
    ${list.length?`<div class="sec-h" style="margin-top:18px">历史记录<span class="n">${list.length}</span></div><div class="list">${list.map(row).join("")}</div>`:""}`;
}
async function bugOp(body){ if(LIVE){ try{ D.bugs=(await api("/api/bugs",body,20000)).bugs; }catch(e){ return toast("操作失败，无法连接本地服务"); } } else if(body.remove) D.bugs=D.bugs.filter(b=>b.id!==body.remove); render(); }
async function bugHandIn(how){
  if(!LIVE) return toast("演示模式下暂不支持提交");
  let r; try{ r=await api("/api/bugs",{report:true},30000); }catch(e){ return toast("获取反馈内容失败，无法连接本地服务"); }
  copyText(r.report, how==="github"?"内容已复制，正在打开 GitHub":"内容已复制，发送给开发者即可");
  if(how==="github") window.open(r.issue_url,"_blank","noopener");
  toast(how==="github"?"是否已完成提交？":"是否已发送反馈？","标为已提交",()=>bugOp({sent:true}));
}
/* ---------- 版本与更新：有新版时点一下就更新 ---------- */
function updatePage(u){
  const busy=S.updating||!!u.doing;
  const state=u.failed?`<span class="eng-state bad">${esc(u.failed)}</span>`:busy?`<span class="eng-state busy">${esc(u.doing||"正在启动更新…")}</span>`
    :u.newer?`<span class="eng-state bad">有新版本 ${esc(u.latest)}</span>`:u.latest?`<span class="eng-state ok">已是最新</span>`:`<span class="eng-state">${u.error?esc(u.error):"尚未检查"}</span>`;
  const go=u.newer&&u.can?`<button class="btn pri" ${busy?"disabled":""} onclick="updateNow()">${busy?"正在更新…":`更新到 ${esc(u.latest)}`}</button>`:"";
  return `<div class="list">${setRow(`当前版本　${esc(u.current||"未知")}`,
      u.newer?(u.can?"点击即可自动下载、安装并重启应用，本地数据不受影响。":esc(u.why||"")+(u.page?` <a href="${esc(u.page)}" target="_blank" rel="noopener">查看发布说明</a>`:""))
        :(u.checked?`上次检查于 ${esc(u.checked)}。`:"")+(u.can?"":esc(u.why||"")),
      `${state}${go}<button class="btn" ${S.checkingUpdate||busy?"disabled":""} onclick="checkUpdate()">${S.checkingUpdate?"正在检查…":"检查更新"}</button>`)}</div>`;
}
async function checkUpdate(){
  if(!LIVE) return toast("演示模式下暂不支持检查更新");
  S.checkingUpdate=true; render();
  try{ const r=await api("/api/update",{check:true},30000); (D.system ||= {}).update=r; toast(r.error?r.error:r.newer?`发现新版本 ${r.latest}`:"当前已是最新版本"); }
  catch(e){ toast("检查失败，无法连接本地服务"); }
  S.checkingUpdate=false; render();
}
async function updateNow(){
  if(!LIVE) return toast("演示模式下暂不支持更新");
  S.updating=true; render();
  try{ const r=await api("/api/update",{install:true},60000); toast(r.reply||"已开始更新"); if(!r.ok) S.updating=false; }
  catch(e){ S.updating=false; toast("启动更新失败，无法连接本地服务"); }
  render(); setTimeout(()=>{ S.updating=false; },180000);   // the page reloads itself once the new version is up
}
/* 超级清单账号：登录（浏览器授权）、会员与额度、设备、手机扫码登录。页面只拿到是否登录、档位和用量，拿不到任何登录凭证 */
const cloudSeen=(k,v)=>{ try{ if(v===undefined) return localStorage.getItem(k); localStorage.setItem(k,v); }catch(e){ return null; } };
/* 新账号送的 Pro 试用：每个账号只在这台电脑上提示一次，说清送了几天、到期后怎样 */
function trialNotice(){
  const c=cloudView(); if(isWin()||!c.logged_in||!c.trial||!(c.days_left>0)||S.dlg||S.ob) return;
  const end=new Date(c.trial_ends_at||""); if(!Number.isFinite(end.getTime())) return;
  const gift=c.trial_days>0?`送你 ${c.trial_days} 天 Pro 试用`:"已开通 Pro 试用";
  const key="trial-notice:"+(c.user_tail||"")+":"+(c.device_id||"");
  try{ if(localStorage.getItem(key)) return; localStorage.setItem(key,"1"); }catch{ return; }
  openConfirm({alert:true,title:"Pro 试用已开通",body:`${gift}，${end.getMonth()+1} 月 ${end.getDate()} 日到期。到期后自动回到免费版，不会扣费。`,confirmText:"知道了"});
}
const SET_PAGES={
  account:(st,s,w)=>["账号","",accountPage()],
  member:(st,s,w)=>isWin()?["账号","",accountPage()]:["我的会员","",memberPage()],
  devices:(st,s,w)=>["设备","",devicesPage()],
  ai:(st,s,w)=>["AI 引擎","",aiPage(st,s)],
  run:(st,s,w)=>["运行时间","设置小清同步消息与执行任务的生效时段。",runChooser(st,false)],
  work:(st,s,w)=>["AI 执行","配置外部事项自动接入规则与 AI 执行策略（开工、撰写前、完成后），可选择预设方案或逐项自定义。",workPage()],
  tool:(st,s,w)=>["数据接入","打开一个来源，超级清单会自己检测、安装、授权并试读一次，进度显示在这里；也可暂不接入，直接手动创建事项。",srcProgress()+toolPage(st,s)+`<p class="hint" style="margin:10px 2px 0">自动接入规则可在<a href="#" onclick="openWorkSettings();return false">「AI 执行」</a>中按来源分别配置。</p>`
    +setSec("chatlog","","",setRow("聊天判断","查看每条已同步消息的判定结果与过滤原因。",`<button class="btn" onclick="S.setTab='chatlog';S.chatlog=null;render()">查看</button>`))],
  access:(st,s,w)=>["AI 访问","让 ChatGPT、Claude、豆包等外部 AI 只读查你的事项、联系人和会议。",accessPage()],
  data:(st,s,w)=>["数据与通知","",dataSection(s)+boostSection(st)+setSec("notify","通知","",setRow("超级清单内","待验收、待答复、待分配等重要事项提醒。",`<span class="eng-state ok">始终开启</span>`)+notifyRow(s))],
  chatlog:(st,s,w)=>["聊天判断","查看每条聊天消息的处理结果：已建事项、已并入现有事项、AI 判定无需建单或被过滤规则拦截（附详细原因）。",chatlogPage()],
  bugs:(st,s,w)=>["问题反馈","遇到异常时可随时记录并统一提交。提交时仅附带版本号与系统错误日志，不包含事项与聊天内容。",bugsPage()],
  usage:()=>["AI 用量与费用","仅统计超级清单实际发起或已明确关联的调用",usagePage()],
  runlog:(st,s,w)=>["运行日志","后台每一步的实时记录：定时任务、AI 执行、各来源同步与系统错误，便于定位问题。",runlogPage()],
  update:(st,s,w)=>["版本与更新","",updatePage(s.update||{})],
  perm:(st,s,w)=>["系统权限","按你用到的功能列出。开完点「已开启，检测」。",permPage()],
  more:(st,s,w)=>["更多","",setSec("all","配置检查","",`<details ${S.checkOpen?"open":""} ontoggle="S.checkOpen=this.open"><summary class="set-sum">各项服务运行与配置状态${setupProblems().length?`<span class="eng-state bad" style="margin-left:8px">待配置 ${setupProblems().length} 项</span>`:`<span class="eng-state ok" style="margin-left:8px">配置完成</span>`}</summary><div style="padding:12px 14px">${checkList()}</div></details>`)+setSec("look","","",setRow("外观","",`<div class="chips">${Object.entries(THEME_NAME).map(([k,l])=>`<button class="chip ${savedTheme()===k?"on":""}" onclick="setTheme('${k}')">${l}</button>`).join("")}</div>`)
      +setRow("新手引导","配置工作来源和驱动小清的 AI。",`<button class="btn" onclick="obOpen()">打开引导</button><button class="btn ghost" onclick="obOpen(true,'tools')">工作来源</button><button class="btn ghost" onclick="obOpen(true,'ai')">连接 AI</button>`)
      +problemRows("more")
      +setRow("小清访问权限",xbAllowed()?"全部只读：本机项目目录及其他 AI 对话记录。":"未授权：仅读取已接入的会议、聊天与文档。",
        xbAllowed()?`<button class="btn ghost" onclick="confirmRevokeXb()">收回权限</button>`:`<button class="btn pri" onclick="xbAllow(true)">全部授权</button>`))
    +talkSection(st)+`<div class="set-sec"><div class="sec-h">高级</div>${advancedSection(st,s,w)}</div>`],
};
/* 运行日志：直接读后台 logs/listen.log，每 2 秒增量追加、自动滚动；独立于 60 秒的主刷新，离开本页自动停 */
function usagePage(){
  const u=S.usage;
  if(!u&&!S.usageBusy&&LIVE){S.usageBusy=true;setTimeout(()=>loadUsage(),0);}
  const value=v=>v==null?"未知":String(v).replace(/\B(?=(\d{3})+(?!\d))/g,",");
  const moneyKind={model_reference:"订阅模型计价参考（非扣费）",provider_reported:"供应商响应报告（非账单）",estimate:"按自定义价格估算",billed:"供应商账单实付"};
  const controls=`<div class="usage-controls"><button class="btn" onclick="S.usageRange='hour';loadUsage()">最近 60 分钟</button><button class="btn" onclick="S.usageRange='today';loadUsage()">今天</button><input type="date" id="usage-from" aria-label="开始日期" value="${esc(S.usageFrom||TODAY)}" onchange="S.usageFrom=this.value"><input type="date" id="usage-to" aria-label="结束日期" value="${esc(S.usageTo||TODAY)}" onchange="S.usageTo=this.value"><button class="btn" onclick="S.usageRange='custom';loadUsage()">查询</button>${choiceField({label:"用量拆分",value:S.usageGroup||"feature",change:"S.usageGroup=this.value;loadUsage()",rows:[["feature","按功能"],["task","按事项"],["conversation","按对话"],["model","按模型"],["provider","按供应商"],["account","按AI账号"]]})}<button class="btn ghost" onclick="loadUsage()">刷新</button></div>`;
  if(!u)return controls+`<p class="hint">${S.usageError?esc(S.usageError):"正在读取用量…"}</p>`;
  return controls+`<div class="usage-summary"><div><small>输入 Token</small><b>${value((u.exact_totals||u.totals)?.input)}</b></div><div><small>输出 Token</small><b>${value((u.exact_totals||u.totals)?.output)}</b></div><div><small>缓存读取</small><b>${value((u.exact_totals||u.totals)?.cache_read)}</b></div><div><small>缓存写入</small><b>${value((u.exact_totals||u.totals)?.cache_write)}</b></div></div><p class="hint">${u.requests||0} 条已记录调用 · ${u.complete_requests||0} 次有完整回执 · ${u.incomplete_requests||0} 次用量不完整。${esc(u.time_basis||"")}</p><div class="list">${(u.costs||[]).map(c=>`<div class="set-row"><div><b>${moneyKind[c.kind]||"费用参考"}</b><p>${esc(c.currency)} ${esc(c.amount)}</p></div></div>`).join("")||'<p class="hint">没有可核验费用。订阅消耗不等于额外扣款；无单价或回执时暂无法估算。</p>'}</div><p class="hint">${esc(u.history_note||"")}${u.started_at?` 开始记录：${new Date(u.started_at*1000).toLocaleString()}`:" 尚无用量记录。"}</p><div class="list">${(u.groups||[]).map(g=>`<div class="set-row"><div><b>${esc(g.label)}</b><p>${g.requests} 次 · 输入 ${value(g.input)} / 输出 ${value(g.output)} · 不完整 ${g.unknown}</p>${(g.costs||[]).map(c=>`<small>${esc(moneyKind[c.kind]||"费用参考")} · ${esc(c.currency)} ${esc(c.amount)}</small>`).join("")}</div></div>`).join("")}</div><details><summary>调用明细（最多 200 条）</summary>${(u.rows||[]).map(r=>`<div class="set-row"><div><b>${esc(r.feature)} · ${esc(r.model)}</b><p>${new Date(r.ended*1000).toLocaleString()} · ${esc(r.provider)} · ${esc(r.account||"账号未记录")} · ${esc(r.plan||"")} · ${r.complete?"有回执":"不完整"}</p><p>输入 ${value(r.tokens?.input)} / 输出 ${value(r.tokens?.output)} · ${esc(r.status)}</p></div></div>`).join("")}</details><div class="vendor-actions"><button class="btn" onclick="loadUsage(true)">回查本产品历史回执</button></div><details><summary>自定义单价（估算，非实际账单）</summary><div class="usage-controls"><input id="usage-provider" placeholder="供应商标识" aria-label="供应商标识"><input id="usage-model" placeholder="模型标识" aria-label="模型标识">${choiceField({id:"usage-currency",label:"币种",rows:["USD","CNY","EUR","JPY"].map(k=>[k,k])})}<input type="date" id="usage-effective" aria-label="价格生效日期" value="${TODAY}">${[["input","输入"],["output","输出"],["cache_read","缓存读"],["cache_write","缓存写"]].map(([k,l])=>`<input id="usage-price-${k}" placeholder="${l} / 百万Token" aria-label="${l}单价">`).join("")}<button class="btn" onclick="saveUsagePrice()">保存价格</button></div></details>`;
}
async function loadUsage(backfill=false){
  clearTimeout(loadUsage.timer);S.usageBusy=true;
  const end=Date.now()/1000,range=S.usageRange||"hour",start=range==="today"?new Date(new Date().toDateString()).getTime()/1000:range==="custom"?new Date((S.usageFrom||TODAY)+"T00:00:00").getTime()/1000:end-3600;
  try{S.usage=await api("/api/usage",{start,end:range==="custom"?new Date((S.usageTo||TODAY)+"T23:59:59").getTime()/1000:end,group:S.usageGroup||"feature",backfill});S.usageError="";}catch(e){S.usageError=e.message||"用量读取失败";toast(S.usageError);}
  S.usageBusy=false;render();if(S.view==="sys"&&S.setTab==="usage")loadUsage.timer=setTimeout(()=>loadUsage(),15000);
}
async function saveUsagePrice(){
  const price={provider:$('#usage-provider').value,model:$('#usage-model').value,currency:$('#usage-currency').value,effective:$('#usage-effective').value};
  for(const k of ['input','output','cache_read','cache_write'])price[k]=$('#usage-price-'+k).value;
  try{await api('/api/usage',{price});toast('已保存估算单价');await loadUsage();}catch(e){toast(e.message);}
}
function runlogLineClass(t){
  if(/failed|error|出错|失败|Error|Exception|Traceback|not permitted|额度/.test(t)) return "rl-err";
  if(/→|detect|发现|timer|worker|同步|全量导入|立即同步/.test(t)) return "rl-act";
  return "";
}
function runlogBodyHTML(){
  const L=(S.runlog&&S.runlog.lines)||[];
  if(!L.length) return `<div class="rl-empty">${S.runlog&&S.runlog.err?esc(S.runlog.err):"暂无日志（后台刚启动或日志为空）"}</div>`;
  return L.map(t=>`<div class="rl-line ${runlogLineClass(t)}">${esc(t)}</div>`).join("");
}
function runlogPage(){
  if(!S.runlog) S.runlog={lines:[],offset:0,paused:false,timer:null,atBottom:true};
  if(LIVE&&!S.runlog.timer) runlogPoll();   // start the independent poller while this page is open
  const p=S.runlog.paused;
  return setSec("runlog","",
    `<div class="rl-bar"><button class="btn" onclick="S.runlog.paused=!S.runlog.paused;render()">${p?"继续":"暂停"}</button>
      <button class="btn ghost" onclick="S.runlog.lines=[];render()">清空视图</button>
      <span class="rl-tip">${p?"已暂停":"实时更新中"} · 每 2 秒 · 完整日志在数据目录 logs/listen.log</span></div>
    <div class="rl-wrap" id="runlog-wrap" onscroll="runlogScroll(this)"><div class="rl-body" id="runlog-body">${runlogBodyHTML()}</div></div>`);
}
function runlogScroll(el){ if(S.runlog) S.runlog.atBottom = el.scrollHeight-el.scrollTop-el.clientHeight < 40; }
function runlogDraw(){
  const body=$("#runlog-body"), wrap=$("#runlog-wrap"); if(!body||!wrap) return;
  body.innerHTML=runlogBodyHTML();
  if(S.runlog.atBottom) wrap.scrollTop=wrap.scrollHeight;
}
const runlogActive = () => (S.view==="sys"&&(SET_ALIAS[S.setTab]||S.setTab||"ai")==="runlog") || (S.view==="inbox"&&S.inboxTab==="log");
async function runlogPoll(){
  if(!runlogActive()){ if(S.runlog) S.runlog.timer=null; return; }  // left the page: stop
  S.runlog.timer=1;
  if(!S.runlog.paused){
    try{
      const r=await api("/api/runlog"+(S.runlog.offset?("?after="+S.runlog.offset):""),null,8000);
      if(r&&r.ok){
        const reset=r.offset<S.runlog.offset||!S.runlog.offset;   // first look, or the file was cleared/rotated
        S.runlog.lines=(reset?[]:S.runlog.lines).concat(r.lines||[]).slice(-1200);
        S.runlog.offset=r.offset; S.runlog.err=null; runlogDraw();
      } else if(r){ S.runlog.err=r.error||"读日志失败"; }
    }catch(e){ S.runlog.err="连不上本地服务"; }
  }
  if(runlogActive()) S.runlog.timer=setTimeout(runlogPoll,2000);
  else S.runlog.timer=null;
}
function sysPage(){ const s=D.system||{}, st=D.settings||{}, w=D.worker||{}, menu=setMenu(st,s);
  const want=SET_ALIAS[S.setTab]||S.setTab, tab=SET_PAGES[want]?want:"ai", [title,lead,body]=SET_PAGES[tab](st,s,w);
  return `<div class="set-grid"><div class="set-menu">${menu.map(([cap,rows])=>`${cap?`<div class="set-cap">${cap}</div>`:""}<div class="list">${rows.map(([k,ic,color,label,val])=>
      `<button class="cell ${tab===k?"on":""}" aria-current="${tab===k}" onclick="S.setTab='${k}';render();document.querySelector('.main').scrollTop=0"><span class="ic" style="--ic-c:${color}"><svg viewBox="0 0 24 24" aria-hidden="true">${SET_IC[ic]}</svg></span><span class="txt"><span class="lab">${label}</span>${val?`<span class="val">${esc(val)}</span>`:""}</span><span class="chev">›</span></button>`).join("")}</div>`).join("")}</div>
    <div class="set-page-select">${choiceField({label:"设置分类",value:tab,rows:menu.flatMap(([,rows])=>rows.map(([k,,,name])=>[k,name])),change:"S.setTab=this.value;render()"})}</div><div class="set-pane"><h2 class="set-title">${title}</h2><p class="set-lead">${lead}</p>${body}</div></div>`;
}
const switchCtl=(on,call)=>`<div class="switch ${on?"on":""}" style="margin:0;padding:0;border:0;background:none" role="switch" aria-checked="${!!on}" tabindex="0" onclick="${call}" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();${call}}"><div class="tr"></div></div>`;
const toggle=(key,on)=>switchCtl(on,`setSetting('${key}',${!on})`);
const ENG={codex:["GPT","Codex","worker_model"],claude:["Claude","Claude Code","worker_claude_model"],gemini:["Gemini","Gemini","worker_gemini_model"],api:["API Key","你自己的 API Key","worker_api_model"]};
const LOCAL_ENGINES=["codex","claude","gemini","api"];
function engineRow(name,st,found){
  if(name==="api") return apiRow(st,found);
  const [label,cli,key]=ENG[name], t=(st.engine_tests||{})[name], busy=S.testing&&S.testing[name], model=(st.models||{})[name]||"";
  const state=found===false?`<span class="eng-state bad">未检测到 ${cli}</span>`:busy?`<span class="eng-state busy">正在测试…</span>`
    :!t?`<span class="eng-state">未测试</span>`:t.ok?`<span class="eng-state ok">已连通，${t.seconds} 秒（${esc(t.at)}）</span>`:`<span class="eng-state bad">连接失败（${esc(t.at)}）</span>`;
  const used=[st.engine===name?"做事":"",st.engine_sort===name?"整理":""].filter(Boolean).join("、");
  const err=t&&!t.ok&&!busy&&t.error?`<div class="d" style="color:var(--red);margin-top:6px">${esc(t.error)}</div>`:"";
  return setRow(`<span class="brand-ttl">${brandIcon(name,20)}<span>${label}</span></span><span class="hint" style="margin:0 0 0 8px;font-weight:400">${cli}${used?`　当前用于：${used}`:""}</span>`,
    modelPick(name,key,label,model,st),
    `${state}<button class="btn" ${busy||found===false?"disabled":""} onclick="testEngine('${name}')">测试连接</button>`, err);
}
/* 型号：只列在这台电脑上真问过、答上来的，用它们的真名；要用别的，填上会先试一次，试不通不换 */
function modelPick(name,key,label,model,st){
  const list=((st.model_lists||{})[name])||{}, ms=list.models||[], busy=list.checking||(S.checkingModels||{})[name];
  const cur=ms.find(m=>m.value===model), bad=model&&!cur&&(list.failed||{})[model];
  const chips=ms.map(m=>`<button class="chip ${m.value===model?"on":""}" onclick="saveModel('${key}',${esc(JSON.stringify(m.value))})" title="${esc(m.id||"")}">${esc(m.label)}</button>`).join("");
  const typing=!ms.length||S.otherModel===name;
  const input=typing?`<input class="model" data-draft="model-${name}" value="${esc(cur?"":model)}" placeholder="${name==="codex"?"输入模型名称，例如 gpt-5.5":"输入模型名称（留空使用账号默认）"}" onkeydown="if(event.key==='Enter')saveModel('${key}',this.value)" aria-label="${label} 模型"><button class="btn" onclick="saveModel('${key}',this.previousElementSibling.value)">测试并应用</button>`:"";
  const note=busy?`<span class="hint" style="margin:0">正在检测可用模型…</span>`
    :list.at?`<span class="hint" style="margin:0">${ms.length?`${ms.length} 个模型可用`:"暂无可用模型"} · ${esc(list.at)} 已检测</span><button class="lnk" onclick="checkModels('${name}')">重新检测</button>`
    :`<button class="lnk" onclick="checkModels('${name}')">检测可用模型</button>`;
  return `<div class="mdl"><div class="chips" style="margin:0">${chips}${ms.length&&!typing?`<button class="chip" onclick="S.otherModel='${name}';render()">其他模型…</button>`:""}</div>
    ${input?`<div class="mdl-in">${input}</div>`:""}${bad?`<div class="d" style="color:var(--red)">当前模型「${esc(model)}」测试失败：${esc(String(bad).slice(0,120))}</div>`:""}<div class="mdl-note">${note}</div></div>`;
}
async function checkModels(name){
  if(!LIVE) return;
  S.checkingModels={...(S.checkingModels||{}),[name]:true}; render();
  try{ const r=await api("/api/models/check",{engine:name},240000); ((D.settings||{}).model_lists ||= {})[name]={...r,checking:false};
    toast(r.models.length?`${ENG[name][0]} 可用模型：${r.models.map(m=>m.label).join("、")}`:`${ENG[name][0]} 暂无可用模型`); }
  catch(e){ toast(e.message||"检测未完成"); }
  S.checkingModels[name]=false; render();
}
function apiRow(st,found){   // in DIY: only how it is doing; it is filled in on the 「API Key」 card above
  const t=(st.engine_tests||{}).api, [pname,,model]=(st.api||{}).target||[];
  return setRow(`API Key<span class="hint" style="margin:0 0 0 8px;font-weight:400">${esc(pname||"")}${model?` · ${esc(model)}`:""}</span>`,
    "可在「AI 订阅套餐使用」中管理账号。", !t?`<span class="eng-state">未测试</span>`:t.ok?`<span class="eng-state ok">可用</span>`:`<span class="eng-state bad">连接失败</span>`);
}
/* API Key：服务商、接口格式、地址、Key → 保存后向服务商拉取它有的模型 → 选一个 → 自动测一次 */
function legacyApiCard(){
  const st=D.settings||{}, a=st.api||{}, on=(st.engine||"")==="api", t=(st.engine_tests||{}).api, testing=(S.testing||{}).api;
  const provs=a.providers||[], cur=provs.find(x=>x.id===a.provider)||provs[0]||{}, [pname,base,model]=a.target||["","",""];
  const L=a.list||{}, ms=L.models||[], pulling=(S.checkingModels||{}).api, fmt=a.format||"anthropic", custom=a.provider==="custom";
  const ready=!!(a.key&&model&&t&&t.ok);
  const [cls,word]=!a.key?["","无需订阅即可使用"]:testing?["busy","正在测试…"]:pulling?["busy","正在获取模型…"]:!model?["","请选择模型"]
    :!t?["","未测试"]:t.ok?["ok","可用"]:["bad","连接失败"];
  const open=S.apiOpen??(on&&!ready);
  const act=on&&ready?`<span class="eng-state ok nodot">✓ 使用中</span>`:ready?`<button class="btn pri" onclick="useMainAi('api')">启用</button>`
    :`<button class="btn" onclick="S.apiOpen=${!open};render()">${open?"收起":a.key?"编辑配置":"配置 API Key"}</button>`;
  const head=`<div class="sc-h">${brandIcon("api",24)}<b>API Key</b><span class="eng-state ${cls}">${esc(word)}</span>${a.key&&pname?`<span class="hint" style="margin:0">${esc(pname)}${model?` · ${esc(model)}`:""}</span>`:""}<span style="flex:1"></span>${act}${ready&&!open?`<button class="lnk" onclick="S.apiOpen=true;render()">编辑配置</button>`:""}</div>
    <div class="d">DeepSeek、Kimi、智谱、OpenAI，或任何 OpenAI / Anthropic 格式的地址。按用量付费，Key 只存在这台电脑上。</div>`;
  if(!open) return `<div class="sub-card ${on?"on":""}">${head}</div>`;
  const fmtLine=custom?`<div class="chips" style="margin:0">${Object.entries(a.formats||{}).map(([k,v])=>`<button class="chip ${k===fmt?"on":""}" onclick="saveApi({worker_api_format:'${k}'})" title="${esc(v)}">${esc(API_FMT[k]||k)}</button>`).join("")}</div>`
    :`<span>${esc(API_FMT[fmt]||fmt)}</span>`;
  const fmtNote=fmt==="openai"?"请选择支持 Responses 接口的服务地址。"
    :"填写供应商提供的 Anthropic 接入地址。";
  const models=pulling?`<span class="xc-spin"></span><span class="hint" style="margin:0">正在从 ${esc(pname)} 获取模型列表…</span>`
    :ms.length?`<div class="chips" style="margin:0">${ms.slice(0,S.apiAll?400:24).map(m=>`<button class="chip ${m.value===model?"on":""}" onclick="pickApiModel(${esc(JSON.stringify(m.value))})">${esc(m.label)}</button>`).join("")}${ms.length>24&&!S.apiAll?`<button class="chip" onclick="S.apiAll=true;render()">全部 ${ms.length} 个…</button>`:""}</div>`
    :`<span class="hint" style="margin:0">${L.error?`获取失败：${esc(L.error)}`:a.key?"点击「保存并获取模型」":"填写 Key 后将自动获取"}</span>`;
  const typed=`<input id="apimodel" data-draft="apimodel:${esc(a.provider)}:${esc(a.model||"")}" class="model" value="${esc(ms.some(m=>m.value===model)?"":(a.model||""))}" placeholder="${esc(cur.model||"如列表未包含，可手动输入模型名")}" onkeydown="if(event.key==='Enter')pickApiModel(this.value)"><button class="btn" onclick="pickApiModel($('#apimodel').value)">应用</button>`;
  const err=t&&!t.ok&&!testing&&t.error?`<div class="d" style="color:var(--red)">${esc(t.error)}</div>`:"";
  return `<div class="sub-card ${on?"on":""}">${head}<div class="api-form">
    <div class="api-r"><span class="k">服务商</span><div class="chips" style="margin:0">${provs.map(x=>`<button class="chip ${x.id===a.provider?"on":""}" onclick="saveApi({worker_api_provider:'${x.id}'})">${brandIcon(x.id,15)}<span>${esc(x.name)}</span></button>`).join("")}</div></div>
    <div class="api-r"><span class="k">接口格式</span><div>${fmtLine}<div class="hint" style="margin:4px 0 0">${fmtNote}</div></div></div>
    <div class="api-r"><span class="k">地址</span><input id="apibase" data-draft="apibase:${esc(a.provider)}:${esc(a.base||"")}" autocomplete="off" value="${esc(a.base||"")}" placeholder="${esc(cur.base||(fmt==="openai"?"https://…/v1":"https://…/anthropic"))}" onkeydown="if(event.key==='Enter')saveApi()">${cur.base?`<span class="hint" style="margin:0">留空则使用 ${esc(cur.name)} 默认地址</span>`:""}</div>
    <div class="api-r"><span class="k">API Key</span><input id="apikey" type="password" autocomplete="off" placeholder="${a.key?"已配置（粘贴新 Key 可替换）":"粘贴服务商提供的 API Key"}" onkeydown="if(event.key==='Enter')saveApi()">${cur.keys?`<a href="${esc(cur.keys)}" target="_blank" rel="noopener">前往 ${esc(cur.name)} 控制台获取</a>`:""}</div>
    <div class="api-r"><span class="k"></span><button class="btn pri" onclick="saveApi()">保存并获取模型</button></div>
    <div class="api-r"><span class="k">模型</span><div style="flex:1;min-width:0">${models}<div class="mdl-in" style="margin-top:8px">${typed}</div></div></div>
    <div class="api-r"><span class="k"></span><span class="eng-state ${t&&!testing?(t.ok?"ok":"bad"):""}">${testing?"正在测试…":t?(t.ok?`已连通，${t.seconds} 秒（${esc(t.at)}）`:`连接失败（${esc(t.at)}）`):"未测试"}</span><button class="btn" ${testing||!a.key||!model?"disabled":""} onclick="testEngine('api')">测试连接</button></div>
    ${err}</div></div>`;
}
const providerSetup=()=>D.settings?.provider_setup||{catalog:[],profiles:[]};
const defaultProvider=st=>st?.provider_setup?.profiles.find(p=>p.id===st.provider_setup.default);
const vendorOf=id=>providerSetup().catalog.find(v=>v.id===id);
function aiIcon(id){
  const img=brandIcon(id==="bailian"?"aliyun":id==="google"?"gemini":id,26);
  if(img) return img;
  return brandIcon("api",26);
}
function providerEdit(id,model){
  const old=providerSetup().profiles.find(p=>p.id===id);
  S.providerError="";
  S.providerEdit=old?{...old,savedBase:old.base_url,formatChosen:true,model:model??old.model,customModel:model===""}:{};
  render();
  $("#ai-dialog h2")?.focus?.();
}
function sourceDialog(){
  const id=S.sourceDialog, s=D.system||{};
  const undo=!CONTEXT_DESC[id]&&!srcStatus(id,D.settings,s)[0]&&s[id]?.connect?.state!=="doing"
    ?`<div class="vendor-actions"><button class="lnk" onclick="setSetting('want_${id}',false);closeAiDialog()">取消选择</button></div>`:"";
  return aiDialog(srcName(id,D.settings||{}),fillRows(id,s)+undo);
}
function closeAiDialog(){
  if(S.providerBusy) return;
  if(S.sourceDialog){ S.sourceDialog=null; S.mailPass=""; S.mailForm=null; S.tgForm=null; }
  if(S.cloudDlg){ const q=S.cloudDlg.kind==="qr"&&S.cloudDlg.q; clearTimeout(cloudQrPoll.t); if(q&&q.id&&["pending","scanned"].includes(q.status)) cloudCall({op:"qr_cancel",id:q.id}).catch(()=>{}); S.cloudDlg=null; }
  S.providerEdit=null; S.aiDetail=null; S.providerError=""; render();
}
function providerPick(field,value){
  const e=S.providerEdit;
  if(field==="format"){
    e.format=value; e.formatChosen=true;
    if(e.provider!=="custom"){
      const endpoints=vendorOf(e.provider).plans[e.plan].endpoints;
      if(endpoints[value]) e.base_url=endpoints[value];
    }
    resetModelLookup(e); render(); queueModelLookup();
    return;
  }
  if($("#provider-key")) $("#provider-key").value="";
  const v=vendorOf(field==="provider"?value:e.provider);
  const plan=field==="plan"?value:Object.keys(v.plans)[0], p=v.plans[plan];
  Object.assign(e,{provider:v.id,plan,format:v.id==="custom"?"chat":p.format,formatChosen:false,
    base_url:p.endpoints[p.format]||"",model:p.models[0]||"",customModel:!p.models[0],
    has_key:false,keyTyped:false,name:""});
  resetModelLookup(e); render();
}
function resetModelLookup(e){
  clearTimeout(e.lookupTimer);
  e.lookupSeq=(e.lookupSeq||0)+1; e.fetchedModels=[]; e.listState=""; e.listError="";
  S.providerError="";
}
function providerCredentialsReady(e){
  if(!e||!e.base_url||/[{}]/.test(e.base_url)) return false;
  try {
    const url=new URL(e.base_url);
    if(url.username||url.password||url.hash||url.search) return false;
    if(url.protocol!=="https:"&&!(url.protocol==="http:"&&["localhost","127.0.0.1","[::1]"].includes(url.hostname)))return false;
  } catch { return false; }
  return e.keyTyped ?? !!(e.has_key&&e.base_url===e.savedBase);
}
function providerCanSave(e){return providerCredentialsReady(e)&&!!e.model?.trim()&&!/\s/.test(e.model)&&!S.providerBusy;}
function providerInput(field,value){
  const e=S.providerEdit;
  if(field==="key"){
    e.keyTyped=value?value.length<=4096&&!/\s/.test(value):undefined;
  }else if(field==="base"){
    e.base_url=value.trim();
    if(e.provider==="custom"&&!e.formatChosen){
      e.format=/\/anthropic(?:\/|$)/i.test(e.base_url)?"anthropic":"chat";
      if($("#provider-format")) $("#provider-format").value=e.format;
    }
  }else e.model=value;
  if(field!=="model") resetModelLookup(e);
  const save=$("#provider-save"), fetch=$("#provider-fetch");
  if(save) save.disabled=!providerCanSave(e);
  if(fetch) fetch.disabled=!providerCredentialsReady(e);
}
function queueModelLookup(){
  const e=S.providerEdit;
  if(!providerCredentialsReady(e)||e.listState) return;
  clearTimeout(e.lookupTimer);
  e.lookupTimer=setTimeout(()=>{ if(S.providerEdit===e&&!S.providerBusy) fetchProviderModels(); },250);
}
function providerBody(e,action){
  return {action,id:e.id||e.saveId||"",provider:e.provider,plan:e.plan,format:e.format,base_url:e.base_url,name:e.name,model:e.model,key:$("#provider-key")?.value||""};
}
async function fetchProviderModels(){
  const e=S.providerEdit;
  if(!providerCredentialsReady(e)||!LIVE||S.providerBusy||e.listState==="loading") return;
  clearTimeout(e.lookupTimer);
  const seq=e.lookupSeq=(e.lookupSeq||0)+1, body=providerBody(e,"models");
  e.listState="loading"; e.listError=""; render();
  try{
    const r=await api("/api/providers",body,30000);
    if(S.providerEdit!==e||e.lookupSeq!==seq)return;
    if(!r.models?.length)throw new Error(r.error||"该接口未提供模型列表，请手动输入模型名。");
    e.fetchedModels=r.models; e.listState="ready";
    if(!e.model){ e.model=r.models[0]; e.customModel=false; }
  }catch(err){
    if(S.providerEdit!==e||e.lookupSeq!==seq)return;
    e.listState="failed"; e.listError=err.message||"获取失败，请检查地址和网络。"; e.customModel=true;
  }finally{ body.key=""; if(S.providerEdit===e&&e.lookupSeq===seq)render(); }
}
function aiDialog(title,body){
  return `<div class="ob-mask ai-mask" onclick="if(event.target===this)closeAiDialog()"><section class="ob ob-compact ai-dialog" id="ai-dialog" role="dialog" aria-modal="true" aria-labelledby="ai-dialog-title"><div class="ob-h"><h2 id="ai-dialog-title" tabindex="-1">${esc(title)}</h2><button class="d-close" aria-label="关闭" ${S.providerBusy?"disabled":""} onclick="closeAiDialog()">×</button></div>${body}</section></div>`;
}
function providerDialog(){
  const e=S.providerEdit, a=providerSetup(), v=vendorOf(e.provider);
  if(!v) return aiDialog("添加供应商",`<div class="vendor-grid">${a.catalog.map(x=>`<button title="${esc(x.name)}" onclick="providerPick('provider','${x.id}')">${aiIcon(x.id)}<span class="vendor-grid-label">${x.id==="kimi"?"Kimi":esc(x.name)}</span></button>`).join("")}</div>`);
  const p=v.plans[e.plan], fmt=e.format||p.format, model=e.model??p.models[0], busy=!!S.providerBusy;
  const models=[...new Set([...p.models,...(e.fetchedModels||[]),model].filter(Boolean))], custom=e.customModel||!models.length;
  const links=[p.keys&&`<a href="${esc(p.keys)}" target="_blank" rel="noopener">获取 Key ↗</a>`,p.docs[0]&&`<a href="${esc(p.docs[0])}" target="_blank" rel="noopener">官方文档 ↗</a>`].filter(Boolean);
  const planButton=([id,x])=>`<button type="button" aria-pressed="${id===e.plan}" onclick="providerPick('plan','${id}')">${id==="coding"?"订阅":id==="metered"?"按量":id==="agent"?"订阅 · Agent Plan":esc(x.label)}</button>`;
  const formats={anthropic:'Anthropic',openai:'OpenAI Responses',chat:'OpenAI Chat Completions'};
  const status=e.listState==="loading"?"正在获取模型…":e.listError||"";
  const controls=`<fieldset class="vendor-form" ${busy?"disabled":""}>
    <div class="vendor-name">${aiIcon(v.id)}<b>${esc(v.name)}</b>${e.id?"":'<button class="lnk" onclick="providerEdit()">重选供应商</button>'}</div>
    ${v.id!=="custom"?`<div class="v-field"><span>套餐类型</span><div class="vendor-segments">${Object.entries(v.plans).map(planButton).join("")}</div></div>`:""}
    <label class="v-field"><span>接入地址</span><input id="provider-base" value="${esc(e.base_url||'')}" oninput="providerInput('base',this.value)" onchange="queueModelLookup()" placeholder="https://…/v1" autocomplete="off"></label>
    <label class="v-field" for="provider-key"><span>API Key</span><input id="provider-key" data-profile="${esc([e.id,e.provider,e.plan].join('|'))}" type="password" autocomplete="new-password" oninput="providerInput('key',this.value)" onchange="queueModelLookup()" placeholder="${e.has_key?'已填 ····'+esc(e.key_last4||'')+'，留空保留':v.id==='custom'?'粘贴 API Key':'粘贴当前套餐的 Key'}"></label>
    <label class="v-field"><span>接口格式</span>${choiceField({id:"provider-format",label:"接口格式",value:fmt,rows:Object.entries(formats).filter(([k])=>v.id!=="google"||k==="chat"),change:"providerPick('format',this.value)"})}</label>
    <div class="v-field"><label for="provider-model">模型</label><div class="vendor-model-controls">${choiceField({id:"provider-model",label:"模型",value:custom?"":model,rows:[...models.map(m=>[m,m+(p.models.includes(m)?"（推荐）":""),{icon:v.id}]),["","手动输入模型名…"]],change:"S.providerEdit.customModel=!this.value;S.providerEdit.model=this.value;render()"})}<button class="btn" id="provider-fetch" ${!providerCredentialsReady(e)||e.listState==="loading"?"disabled":""} onclick="fetchProviderModels()">获取模型</button></div></div>
    ${custom?`<input id="provider-custom-model" aria-label="模型名称" value="${esc(model||'')}" oninput="providerInput('model',this.value)" placeholder="控制台中的模型名">`:""}
    ${status?`<div role="status" class="${e.listError?'vendor-error':'vendor-note'}">${esc(status)}</div>`:""}
    <label class="v-field"><span>账号名称</span><input id="provider-name" value="${esc(e.name||'')}" oninput="S.providerEdit.name=this.value" placeholder="选填，用于区分账号"></label>
    ${v.id!=="custom"?`<div class="vendor-note">${esc(p.note||'')} ${links.join('　')}</div>`:""}
    ${S.providerError||e.test?.error?`<div role="alert" class="vendor-error">${esc(S.providerError||e.test.error)}</div>`:""}
    <div class="vendor-actions">${e.id&&a.default!==e.id?`<button class="lnk" onclick="providerAction('remove','${e.id}')">删除配置</button>`:''}<button id="provider-save" class="btn pri" ${providerCanSave(e)?"":"disabled"} onclick="providerSave()">${busy?"测试中…":"测试并保存"}</button></div></fieldset>`;
  return aiDialog(e.id?"管理供应商":"添加供应商",controls);
}
async function providerSave(){
  if(S.providerBusy) return;
  if(!LIVE) return toast("演示模式下暂不支持保存");
  const e=S.providerEdit;
  if(!providerCanSave(e)) return;
  if(!e.id&&!e.saveId) e.saveId=crypto.randomUUID();
  const body=providerBody(e,"test_save");
  clearTimeout(e.lookupTimer);
  S.providerBusy="saving"; S.providerError=""; render();
  try{
    const r=await api("/api/providers",body,45000);
    if($("#provider-key")) $("#provider-key").value="";
    S.providerEdit=null;
    if(S.ob) await api("/api/providers",{action:"default",id:r.id});
    toast(S.ob?"连接通过，已设为默认":"连接通过，已保存");
    await load();
  }catch(err){ S.providerError=err.message||"连接失败"; toast(S.providerError); }
  finally{ body.key=""; S.providerBusy=null; render(); }
}
async function providerAction(action,id){
  if(!LIVE||S.providerBusy) return;
  S.providerBusy=id; render();
  try{
    const r=await api("/api/providers",{action,id},45000);
    if(action==="remove") S.providerEdit=null;
    toast(r.result?(r.result.ok?"连接通过":r.result.error):action==="default"?"已设为默认供应商":"已删除");
    await load();
  }catch(err){toast(err.message||"操作失败");}
  finally{S.providerBusy=null;render();}
}

const API_FMT={anthropic:"Anthropic 格式",openai:"OpenAI 格式"};
async function saveApi(extra){
  const v=id=>{ const el=$("#"+id); return el?String(el.value||"").trim():undefined; };
  const body={...(extra||{})}, key=v("apikey"), base=v("apibase");
  if(key){ body.worker_api_key=key; const el=$("#apikey"); if(el) el.value=""; }
  if(extra&&extra.worker_api_provider) Object.assign(body,{worker_api_model:"",worker_api_base_url:"",worker_api_format:""});
  else if(base!==undefined) body.worker_api_base_url=base;
  if(!LIVE){ toast("演示模式下暂不支持保存"); return; }
  try{ await api("/api/settings",body); }catch(e){ return toast(e.message||"保存失败"); }
  await load(); const a=(D.settings||{}).api||{};
  if(a.key) await pullApiModels(); else toast("已保存，填写 API Key 后即可获取模型列表");
}
async function pullApiModels(){
  S.checkingModels={...(S.checkingModels||{}),api:true}; S.apiAll=false; render();
  let r=null;
  try{ r=await api("/api/models/check",{engine:"api"},60000); }catch(e){ toast(e.message||"获取模型列表失败"); }
  S.checkingModels.api=false; await load();
  const a=(D.settings||{}).api||{}, ms=(a.list||{}).models||[], model=(a.target||[])[2];
  if(!r) return render();
  if(!ms.length) return toast(r.error?`获取模型列表失败：${r.error}`:"该接口未返回模型列表，请手动输入模型名");
  if(model&&ms.some(m=>m.value===model)){ toast(`已获取 ${ms.length} 个模型，正在测试 ${model}`); return testEngine("api"); }
  if(ms.length===1) return pickApiModel(ms[0].value);
  toast(`已获取 ${ms.length} 个模型，请选择`); render();
}
async function pickApiModel(m){
  m=String(m||"").trim(); if(!m) return toast("请先选择或输入模型");
  try{ await api("/api/settings",{worker_api_model:m}); }catch(e){ return toast(e.message||"保存失败"); }
  await load(); return testEngine("api");
}
function roleValue(st,key){
  const value=st[key]??(key==="engine_sort"?st.engine:"codex")??"codex";
  const pid=st.role_profiles?.[key]||st.provider_setup?.default;
  return value==="api"&&pid?"api:"+pid:value;
}
function roleProvider(st,key="engine"){
  const value=roleValue(st,key);
  return value.startsWith("api:")?st.provider_setup?.profiles.find(p=>p.id===value.slice(4)):null;
}
function externalAis(st){
  const rows=[];
  const names=new Set(rows.flatMap(d=>[d.name,d.app].filter(Boolean).map(x=>x.toLowerCase())));
  if((st.cindy?.installed||st.cindy?.ready)&&(!names.has("cindy")||st.cindy.ready&&st.cindy.same_project)){
    const ready=!!(st.cindy.ready&&st.cindy.same_project);
    rows.push({value:"cindy",name:"Cindy",ready,state:ready?"已接入":"待接入"});names.add("cindy");
  }
  for(const t of S.found?.tools||[]){
    if(t.cloud||LOCAL_MAIN(t.id)||names.has(t.name.toLowerCase()))continue;
    rows.push({name:t.name,ready:false,state:"已检测，待接入"});names.add(t.name.toLowerCase());
  }
  return rows;
}
function availableRoleAis(st,external=true){
  const down=D.system?.ai_down||{},tests=st.engine_tests||{};
  const rows=(S.subs||[]).filter(x=>x.name in SUB_LABEL&&x.installed&&!down[x.name]&&tests[x.name]?.ok!==false&&
    (["订阅","API Key"].includes(x.state)||x.state==="第三方中转"&&(x.models?.length||tests[x.name]?.ok||st.model_lists?.[x.name]?.models?.length)));
  const opts=rows.map(x=>[x.name,SUB_LABEL[x.name]]);
  for(const p of st.provider_setup?.profiles||[])if(p.has_key&&p.test?.ok&&!down["api:"+p.id]&&!(st.provider_setup.default===p.id&&down.api))
    opts.push(["api:"+p.id,p.name+(p.key_last4?" ····"+p.key_last4:"")]);
  if(!st.provider_setup?.default&&st.api?.key&&st.api.target?.[2]&&tests.api?.ok&&!down.api)opts.push(["api",engName("api")]);
  if(external)opts.push(...externalAis(st).filter(d=>d.ready).map(d=>[d.value,d.name]));
  return opts;
}
function roleChoice(key,cur,opts){
  const missing=!opts.some(([v])=>v===cur);
  const buttons=opts.map(([v,name])=>`<button class="chip ${v===cur?"on":""}" onclick="setSetting('${key}','${esc(v)}')">${esc(name)}</button>`).join("");
  return `<div class="chips">${missing?`<span class="eng-state bad">${esc(engName(cur))} · 不可用，请选择其他 AI。</span>`:""}${buttons}</div>`;
}
function fallbackRow(st){
  const cur=roleValue(st,"engine_fallback")||"";
  const opts=[...availableRoleAis(st,false),["","不启用备用"]];
  return setRow("离线备用引擎","外部 AI 在 8 分钟内未响应时，由本机备用引擎接管。",cur?"":"未配置备用引擎：主引擎离线时任务将暂停等待",roleChoice("engine_fallback",cur,opts));
}
function wakeLine(st,value){
  const w=(st.wake||{})[value]; if(!w) return "";
  const s=w.standin, last=w.last_wake;
  return s?`<br><span class="eng-state bad">当前由 ${esc(engName(s.engine))} 接管（${esc(String(s.since).slice(11,16))} 起）：${esc(s.why)}</span>`
    :w.hook&&last&&!last.ok&&last.why?`<br><span class="hint" style="margin:0">上次唤醒失败：${esc(last.why)}</span>`:"";
}
async function saveWakeUrl(){
  const el=$("#wakeurl"), v=String(el&&el.value||"").trim();
  try{ const r=await api("/api/settings",{cindy_wake_url:v}), w=r&&r.wake;
    toast(!v?"已清除，将仅依赖 Cindy 定时任务":w&&w.ok?"已配置：唤醒测试通过":`地址已保存，但唤醒测试失败：${(w&&w.why)||"无响应"}`); load(); }
  catch(e){ toast(e.message||"保存失败"); }
}
function geminiKeyRow(st){
  return `<div class="d" style="margin-top:8px;display:flex;gap:6px;align-items:center;flex-wrap:wrap">API Key：<input id="gemkey" type="password" autocomplete="off" placeholder="${st.gemini_key?"已配置（粘贴新 Key 可替换）":"选填，个人账号无法登录时使用"}" style="width:230px;height:28px;padding:3px 8px" onkeydown="if(event.key==='Enter')saveGeminiKey()"><button class="btn" onclick="saveGeminiKey()">保存</button>${st.gemini_key?`<button class="btn ghost" onclick="saveGeminiKey(true)">清除</button>`:""}
    <span>在 <a href="https://aistudio.google.com/apikey" target="_blank" rel="noopener">aistudio.google.com</a> 申请；只存在这台电脑上。</span></div>`;
}
async function saveGeminiKey(clear){
  const el=$("#gemkey"), v=clear?"":String(el&&el.value||"").trim(); if(!clear&&!v) return el&&el.focus();
  try{ await api("/api/settings",{worker_gemini_api_key:v}); D.settings.gemini_key=!!v; if(el) el.value=""; toast(v?"已保存，正在使用新 Key 重新检测 Gemini":"已清除"); }catch(e){ return toast(e.message||"保存失败"); }
  if(v&&LIVE) await checkModels("gemini"); refreshSubs();
}
const sameTaskModel=(a,b)=>a&&b&&["engine","account","model"].every(k=>a[k]===b[k]);
function taskModelPicker(role,item=null){
  const t=D.settings?.task_models||{}, choices=t.choices||[], current=item?item.task_model:t[role];
  const recommended=!item&&!t.manual?.[role], selected=choices.findIndex(x=>sameTaskModel(x,current)), label=item?"此事项执行模型":role==="plan"?"规划用":"执行用";
  const legacy=item?.ai_for&&(item.provider_for?engName("api:"+item.provider_for):engName(item.ai_for));
  const inherited=item?(legacy?"沿用此事项的 "+legacy:"跟随已设执行模型"):"沿用当前 AI 配置";
  const rows=[["",inherited]];
  if(current && selected<0) rows.push(["unavailable",current.model+" · 暂不可用",{disabled:true}]);
  for(const [index,x] of choices.entries()){
    const key=JSON.stringify({engine:x.engine,model:x.model,account:x.account});
    const note=[recommended&&selected===index?"推荐":"",x.available===false?"暂不可用":""].filter(Boolean).join(" · ");
    rows.push([key,x.label,{icon:x.engine==="codex"?"gpt":x.engine,note,disabled:x.available===false}]);
  }
  return choiceField({label,rows,value:selected>=0?rows[1+selected][0]:current?"unavailable":"",
    change:`chooseTaskModel('${role}',this,${item?item.n:0})`});
}
async function saveTaskModel(body,control){
  if(control)control.disabled=true;
  try{await api("/api/task-model",body);await load();return true;}
  catch(e){
    if(control?.dataset?.initial!==undefined)updateChoice(control,control.dataset.initial);
    toast(e.message||"模型设置未保存");return false;
  }finally{if(control)control.disabled=false;}
}
function chooseTaskModel(role,select,n){return saveTaskModel({role,choice:select.value?JSON.parse(select.value):null,...(n?{rid:byN(n).rid}:{})},select);}
/* 任务分工：和「正在使用」「AI 订阅套餐使用」同一种卡片——左边一行名字（必要时一行小字），右边一个同宽的下拉框 */
function taskModelSection(st){
  const t=st.task_models||{};
  const line=(name,note,ctl)=>`<div class="ai-line task-line"><span class="task-k"><b>${name}</b>${note?`<small>${note}</small>`:""}</span>${ctl}</div>`;
  return `<div class="ai-group task-split" id="set-task-models"><h3>任务分工</h3><div class="ai-list">`
    +line("交给 AI 后","",choiceField({label:"执行方式",value:t.mode==="direct"?"direct":"confirm",rows:[["confirm","先出方案，确认后执行"],["direct","直接执行"]],change:"saveTaskModel({mode:this.value},this)"}))
    +line("规划用","分析事项、写方案",taskModelPicker("plan"))
    +line("执行用","按确认的方案完成，可选更省的模型",taskModelPicker("execute"))
    +`</div></div>`;
}
async function retryTaskPlan(n){
  try{await api("/api/plan",{rid:byN(n).rid,op:"retry"});await load();}
  catch(e){toast(e.message||"请求重试失败");}
}
function aiPage(st,s){
  const found=s.engines||{}, cindy=st.cindy||{};
  const work=st.engine||"codex", sort=st.engine_sort||work, useCindy=work==="cindy"||sort==="cindy";
  const outside=v=>v==="cindy"||String(v).startsWith("driver:"), standby=(outside(work)||outside(sort))?(st.engine_fallback??"codex"):"";
  const used=LOCAL_ENGINES.filter(e=>work===e||sort===e||standby===e);   // only the local AIs in use need a connection
  const who=v=>{ const d=(st.drivers||[]).find(x=>"driver:"+x.name===v);
    return (d?`<br>${esc([d.app!==d.name&&d.app,d.model].filter(Boolean).join(" · "))}${d.app||d.model?"　":""}<span class="eng-state ${d.online?"ok":""}">${d.online?"在线":`上次在线 ${esc(d.seen||"")}`}</span>`:"")+wakeLine(st,v); };
  const opts=availableRoleAis(st);
  const fix=problemRows("ai",outside(work)||outside(sort)?[]:["engine","sort"]);   // a subscription or API Key says how it is on its own card
  const whoDoes=setSec("who","默认 AI","",
      setRow("整理与对话","处理来源消息、交付核对与日常对话。"+who(sort),"",roleChoice("engine_sort",roleValue(st,"engine_sort"),opts))
      +setRow("执行","按小清计划执行任务，并根据反馈修改交付物。"+who(work),"",roleChoice("engine",roleValue(st,"engine"),opts))
      +setRow("单事项覆盖","可在单个事项详情页的「更多」中单独指定执行引擎。",""));
  const diy=`<details class="more-set diy" ${S.diyOpen?"open":""} ontoggle="S.diyOpen=this.open"><summary>自定义配置：模型设置</summary>`+setSec("diy","","",
      (useCindy?cindyRows(cindy,st):"")+(standby!==""||outside(work)||outside(sort)?fallbackRow(st,found):"")+used.map(e=>engineRow(e,st,found[e])).join("")
      )+`</details>`;
  const adv=`<details class="more-set" ${S.aiAdvOpen?"open":""} ontoggle="S.aiAdvOpen=this.open"><summary>高级配置：多账号切换、拆分规划与执行引擎、自定义接入</summary>${subsSection()}${whoDoes}${diy}</details>`;
  return mainAiCards()+taskModelSection(st)+fix+adv
   +`<p class="hint" style="margin:10px 2px 0">开发模式（对外操作前等待审批）可在<a href="#" onclick="openWorkSettings();return false">「AI 执行」</a>中开启。</p>`;
}
/* 驱动小清：一个 AI 管所有事（判断新事、写计划、做事、和你聊天）。先用你已经登录的订阅；接好就拉出它能用的模型让你挑。
   都没有订阅，或者想用别的 AI，再把一段话交给它。整理和做事分开用两个 AI，放在「高级」里 */
const SUB_OK=x=>!!x&&x.installed&&["订阅","API Key","第三方中转","不清楚"].includes(x.state);
const SUB_HOW={claude:"https://code.claude.com/docs/en/quickstart",codex:"https://github.com/openai/codex",gemini:"https://github.com/google-gemini/gemini-cli"};
const LOCAL_MAIN=v=>["claude","codex","gemini"].includes(v);
const apiReady=st=>{ if(st?.engine==="api"&&roleProvider(st)) return !!roleProvider(st).test?.ok; const a=(st||{}).api||{}, t=((st||{}).engine_tests||{}).api; return (st||{}).engine==="api"&&!!a.key&&!!(a.target||[])[2]&&!!(t&&t.ok); };
function aiLine(id,name,subtitle,status,manage,label,act){
  return `<div class="ai-line"><button type="button" class="ai-line-info" onclick="${manage}" aria-label="${esc(name)}，管理">${aiIcon(id)}<span><b>${esc(name)}</b><small>${esc(subtitle)}</small></span></button><span class="ai-dot ${status[0]}" title="${esc(status[1])}" role="img" aria-label="${esc(status[1])}"></span><button class="btn" onclick="${act}" ${S.providerBusy?"disabled":""}>${label}</button></div>`;
}
const SUB_LABEL={claude:"Claude Code",codex:"Codex"};
function subStatus(x){
  const dn=D.system?.ai_down?.[x.name];
  if(dn) return ["bad",TERM.health.down[dn.kind]||"暂不可用"];
  if(!x.state) return ["","检测中"];
  return [SUB_OK(x)?"ok":x.installed?"bad":"",subStateText(x.state)];
}
function profileStatus(p){
  const down=D.system?.ai_down?.["api:"+p.id]||(D.settings.engine==="api"&&defaultProvider(D.settings)?.id===p.id&&D.system?.ai_down?.api);
  if(down) return ["bad",down.text||"暂不可用"];
  return p.test?.ok?["ok","连接通过"]:p.test?.ok===false?["bad",p.test.error||"连接失败"]:["","未测试"];
}
function providerRows(){
  const st=D.settings, a=providerSetup();
  return a.profiles.map(p=>{
    const manage=`providerEdit('${p.id}')`, active=st.engine==="api"&&roleProvider(st)?.id===p.id;
    const status=profileStatus(p), plan=vendorOf(p.provider)?.plans[p.plan]?.label||"自定义";
    const subtitle=plan+(p.has_key?" · Key 已填"+(p.key_last4?" ····"+p.key_last4:""):" · Key 未填");
    const use=!active&&status[0]==="ok";
    return aiLine(p.provider,p.name,subtitle,status,manage,use?"使用":"管理",use?`providerAction('default','${p.id}')`:manage);
  }).join("");
}
function modelSelect(opts,cur,action,icon=""){
  return choiceField({cls:"ai-model",label:"模型",rows:opts.map(([v,l])=>[v,l,{icon}]),value:cur,change:action,disabled:!action});
}
function activeAi(st,subs){
  const main=st.engine||"codex", x=subs.find(x=>x.name===main), p=main==="api"&&roleProvider(st);
  let id=main, name=engName(main), status, picker;
  if(x){
    id=x.name; name=SUB_LABEL[id]; status=subStatus(x);
    picker=subModels(x,st);
  }else if(p){
    id=p.provider; name=p.name; status=profileStatus(p);
    const models=[...new Set([p.model,...(vendorOf(p.provider)?.plans[p.plan]?.models||[])])].filter(Boolean);
    picker=modelSelect([...models.map(m=>[m,m]),["","其他模型…"]],p.model,`providerEdit('${p.id}',this.value);this.value=${JSON.stringify(p.model)}`,p.provider);
  }else{
    const d=obDriver(st), legacy=st.api||{}, ready=main==="api"?apiReady(st):main==="cindy"?st.cindy?.ready:d?.online;
    status=[ready?"ok":"",""+(ready?"可用":"待连接")];
    const model=main==="api"?legacy.target?.[2]:d?.model;
    picker=modelSelect([[model||"",model||"跟随引擎"]],model||"","");
  }
  const short=status[0]==="bad"&&p?"不可用":status[1];
  return `<div class="ai-current">${aiIcon(id)}<b title="${esc(name)}">${esc(name)}</b>${picker}<span class="ai-current-state" title="${esc(status[1])}"><i class="ai-dot ${status[0]}"></i>${esc(short)}</span></div>`;
}
function openSub(id){
  S.codexApiForm=false; S.aiDetail=id; if(id==="legacy") S.apiOpen=true; render(); $("#ai-dialog h2")?.focus?.();
}
function subAccounts(x){ return (x.accounts||[]).length?`<div class="acct-row">${x.accounts.map(a=>`<span class="acct${a.chosen?" on":""}"><button class="lnk" ${a.chosen?"disabled":""} onclick="subAccount('choose_account','${x.name}','${esc(a.id)}')" title="${esc(a.detail||"")}">${a.chosen?"✓ ":""}${esc(a.label)}</button><i class="${["订阅","API Key","第三方中转"].includes(a.state)?"ok":"bad"}">${esc(a.state==="第三方中转"?"API":subStateText(a.state))}</i>${a.id?`${a.state==="没登录"?`<button class="lnk" onclick="subLogin('${x.name}','${esc(a.id)}')">登录</button>`:""}<button class="lnk quiet" onclick="subAccount('remove_account','${x.name}','${esc(a.id)}')">删除</button>`:""}</span>`).join("")}<button class="lnk" onclick="${x.name==="codex"?`S.codexAdd=!S.codexAdd;S.codexApiForm=false;render()`:`subAccount('add_account','${x.name}','')`}">＋ 添加账号</button></div>`:""; }
function subModels(x,st){
  const cur=st.models?.[x.name]||"", checked=st.model_lists?.[x.name];
  const models=x.models?.length?x.models:checked?.models||[];
  const opts=models.map(m=>[m.value,m.label||m.value]);
  if(!opts.some(([v])=>v===cur)) opts.unshift([cur,cur||"账号默认"]);
  return modelSelect(opts,cur,opts.length>1?`saveModel('${ENG[x.name][2]}',this.value)`:"",x.name==="codex"?"gpt":x.name);
}
function subSubtitle(x){
  if(x.state==="第三方中转")return ["API",x.relay].filter(Boolean).join(" · ");
  const mode=x.state==="API Key"?"API":x.name==="codex"?"ChatGPT 订阅":"Claude 订阅";
  return [mode,x.who||x.accounts?.find(a=>a.chosen)?.label||subStateText(x.state)].filter(Boolean).join(" · ");
}
function subDialog(id){
  if(id==="legacy") return aiDialog("API Key",legacyApiCard());
  const x=(S.subs||[]).find(s=>s.name===id)||{name:id}, st=D.settings, account=x.accounts?.find(a=>a.chosen)?.id||"";
  const test=st.engine_tests?.[id], busy=S.testing?.[id];
  const result=busy?"正在测试连接…":test?test.ok?`连接通过 · ${test.model||""} · ${test.seconds} 秒`:test.error||"连接失败":"";
  const controls=x.installed?`<button class="btn" onclick="subLogin('${id}',${esc(JSON.stringify(account))})">${x.state==="没登录"?"登录":"重新登录"}</button><button class="btn" onclick="testEngine('${id}')" ${busy?"disabled":""}>测试连接</button>`:`<a class="btn" href="${SUB_HOW[id]}" target="_blank" rel="noopener">安装指南</a>`;
  const apiForm=id!=="codex"||!S.codexAdd?"":!S.codexApiForm
    ?`<div class="acct-add"><button class="btn" onclick="S.codexAdd=false;subAccount('add_account','codex','')">用 ChatGPT 订阅登录</button><button class="btn" onclick="S.codexApiForm=true;render()">填写 API 地址和 Key</button></div>`
    :`<div class="vendor-form" style="margin-top:8px"><label class="v-field">接入地址<input id="codex-api-base" data-draft="codex-api-base" placeholder="https://…/v1"></label><label class="v-field">API Key<input id="codex-api-key" type="password" autocomplete="new-password" placeholder="粘贴 API Key"></label><div class="vendor-actions"><button class="btn ghost" onclick="S.codexAdd=false;S.codexApiForm=false;render()">取消</button><button class="btn pri" onclick="addCodexApi()" ${S.codexApiBusy?"disabled":""}>保存</button></div></div>`;
  return aiDialog(SUB_LABEL[id]||"Gemini",`<p class="vendor-note">${esc(x.detail||"正在检测账号状态")}</p>${x.installed?`<label class="v-field">模型${subModels(x,st)}</label>`:""}${subAccounts(x)}${apiForm}${id==="gemini"&&x.installed?geminiKeyRow(st):""}<div class="vendor-actions">${controls}<button class="btn" onclick="refreshSubs()">刷新状态</button></div><p role="status" class="${test&&!test.ok?"vendor-error":"vendor-note"}">${esc(result)}</p>`);
}
async function addCodexApi(){
  if(!LIVE||S.codexApiBusy) return;
  const field=$("#codex-api-key"),base=$("#codex-api-base").value.trim();
  if(!base||!field.value.trim()) return toast("请填写接入地址和 API Key");
  S.codexApiBusy=true;
  try{
    await api("/api/subs",{op:"add_codex_api",name:"codex",base_url:base,key:field.value.trim()});
    field.value=""; S.codexApiForm=false; S.codexAdd=false; drafts.delete("codex-api-base"); $("#codex-api-base").value="";
    toast("已添加 API 账号，请选择要使用的账号"); await loadSubs();
  }catch(e){toast(e.message||"添加失败");}
  finally{S.codexApiBusy=false;render();}
}
function mainAiCards(guide=false){
  const st=D.settings||{}, X=S.subs, main=st.engine||"codex", sort=st.engine_sort||main;
  if(!X&&!S.subsLoading){ S.subsLoading=true; setTimeout(loadSubs,0); }
  const subs=Object.keys(SUB_LABEL).map(id=>X?.find(x=>x.name===id)||{name:id,state:X?"没装":"",installed:false});
  const rows=subs.map(x=>{
    const manage=`openSub('${x.name}')`, status=subStatus(x), ready=SUB_OK(x)&&status[0]==="ok";
    const use=ready&&x.name!==main;
    return aiLine(x.name,SUB_LABEL[x.name],subSubtitle(x),status,manage,use?"使用":ready?"管理":"连接",use?`useMainAi('${x.name}')`:manage);
  }).join("");
  const a=st.provider_setup;
  const legacy=(!a||(!a.profiles.length&&st.api?.key))?aiLine("api",st.api?.target?.[0]||"API Key","按量付费",[apiReady(st)?"ok":"","原有配置"],"openSub('legacy')","管理","openSub('legacy')"):"";
  const add=a?.catalog.length?`<button class="ai-add" onclick="providerEdit()"><span aria-hidden="true">＋</span>${guide?"填一个供应商的 Key":"添加供应商"}</button>`:"";
  const list=`<div class="ai-group"><h3>正在使用</h3>${activeAi(st,subs)}</div><div class="ai-group"><h3>AI 订阅套餐使用</h3><div class="ai-list">${rows}${providerRows()}${legacy}${add}</div></div>`;
  const other="";   // 外部 AI 接入方式已停用并隐藏
  const selectedWork=roleValue(st,"engine"),selectedSort=roleValue(st,"engine_sort");
  const split=selectedSort!==selectedWork?`<div class="sc-split">当前执行使用 ${esc(engName(selectedWork))}，规划与对话使用 ${esc(engName(selectedSort))}。<button class="btn" onclick="useMainAi(${esc(JSON.stringify(selectedWork))})">统一使用 ${esc(engName(selectedWork))}</button></div>`:"";
  return list+split+other;
}
async function useMainAi(v){
  const st=D.settings||{};
  if(!LIVE){ D.settings={...st,engine:v,engine_sort:v}; return render(); }
  try{ await api("/api/settings",{main_ai:v}); await load(); toast(`已切换，后续任务均由 ${engName(v)} 处理`); refreshSubs(); }
  catch(e){ toast(e.message||"切换失败"); }
  render(); load();
}
function refreshSubs(){   // read the AIs again; the cards stay as they are meanwhile (the page does not shrink and jump)
  if(S.subsLoading) return;
  S.subsLoading=true; render(); loadSubs();
}
async function loadSubs(){
  if(!LIVE){ S.subs=[{name:"claude",label:"Claude Code",installed:true,state:"订阅",detail:"已登录你的 Claude 账号，用订阅额度"},{name:"codex",label:"Codex（ChatGPT）",installed:true,state:"没登录",detail:"点「登录」"},{name:"gemini",label:"Gemini",installed:false,state:"没装",detail:"这台电脑上没装"}]; return render(); }
  try{ const r=await api("/api/subs",{op:"status"},60000); S.subs=r.subs||[]; }catch(e){ S.subs=[]; toast(e.message||"获取订阅状态失败"); }
  S.subsLoading=false; render();
  clearTimeout(loadSubs.h); if((S.subs||[]).some(x=>x.checking)) loadSubs.h=setTimeout(()=>{ if(S.subs) loadSubs(); },4000);   // models still being pulled
}
function subsSection(){
  const X=S.subs;
  if(!X){ if(!S.subsLoading){ S.subsLoading=true; setTimeout(loadSubs,0); } return setSec("subs","AI 订阅套餐使用","",`<div class="set-row"><div><div class="d">正在检测本机已安装的 AI 与登录状态…</div></div></div>`); }
  const ok=x=>["订阅","API Key","第三方中转"].includes(x.state), tested=t=>t?(t.ok?`<span class="eng-state ok">测试通过</span>`:`<span class="eng-state bad">测试失败</span>`):"";
  // several accounts of one AI: pick the one to use now; another one signs in through the official login
  const row=x=>setRow(`<span class="brand-ttl">${brandIcon(x.name,20)}<span>${esc(x.label)}</span></span>`,esc(x.detail)+subAccounts(x),
    `<span class="eng-state ${ok(x)?"ok":x.installed?"bad":""}">${esc(x.state==="第三方中转"?"API":subStateText(x.state))}</span>${tested(((D.settings||{}).engine_tests||{})[x.name])}`
    +(x.installed?`<button class="btn" onclick="subLogin('${x.name}','${esc(((x.accounts||[]).find(a=>a.chosen)||{}).id||"")}')">${x.state==="没登录"?"登录":"重新登录"}</button><button class="btn ghost" ${(S.testing||{})[x.name]?"disabled":""} onclick="testEngine('${x.name}')">${(S.testing||{})[x.name]?"测试中…":"测试"}</button>`:""));
  return setSec("subs","AI 订阅套餐使用","管理已登录的账号，可在同一服务的多个账号之间切换。",
    X.filter(x=>x.name in SUB_LABEL&&(ok(x)||x.name===D.settings.engine||x.name===D.settings.engine_sort)).map(row).join("")+`<div class="set-row"><div><div class="d"><a href="#" onclick="refreshSubs();return false">刷新状态</a></div></div></div>`);
}
async function subLogin(name,account){
  if(!LIVE) return toast("演示模式下暂不支持登录");
  try{ await api("/api/subs",{op:"login",name,account:account||""}); toast("请在登录窗口完成授权，然后点击「刷新状态」。"); }
  catch(e){ toast(e.message||"打开失败"); }
}
async function subAccount(op,name,account){
  if(!LIVE) return toast("演示模式下暂不支持切换账号");
  if(op==="remove_account"&&!(await openConfirm({title:"移除该账号",body:"仅从小清中解绑，不影响你的原账号。",confirmText:"移除",danger:true}))) return;
  try{
    const r=await api("/api/subs",{op,name,account},60000);
    if(op==="add_account"){ toast("请在登录窗口添加新账号，然后点击「刷新状态」。"); refreshSubs(); }
    else { S.subs=r.subs||S.subs; await load(); toast(op==="choose_account"?"已切换账号，后续任务将使用该账号执行":"已移除账号"); }
  }catch(e){ toast(e.message||"操作失败"); }
  render();
}
function copyPart(){ toast("这种接入方式已停用"); }
function advancedSection(st,s,w){
  const builtin=st.builtin_driver!==false, useCindy=st.engine==="cindy";
  return `<div class="list">`
    +setRow("本机 AI 执行", builtin?`本机 AI 将自动处理队列中的任务${useCindy?"（执行已交由 Cindy，本机仅负责整理）":"（最多并行 10 项）"}。`:"已关闭：本机暂停执行，仅等待外部 AI 领取任务。",toggle("builtin_driver",builtin))
    +setRow("允许Claude 调用 MCP 插件", st.worker_mcp?"允许通过已安装的 Claude 插件查询资料；发送、发布、删除与修改类工具保持禁用。":"已关闭：AI 仅访问本机文件、命令与网页。",toggle("worker_mcp",st.worker_mcp))
    +setRow("Claude 沙盒模式", st.worker_sandbox!==false?"已开启：AI 只能写自己的工作文件夹，连不上本机端口（本机隧道、ArgoCD、本地服务）。":"已关闭：AI 可读写本机任何文件、连接本机端口、使用你命令行里的凭证（git、AWS、kubectl、ArgoCD）。仅拦截 MCP 与飞书的发送类操作；需要逐步审批请开启「开发模式」。",switchCtl(st.worker_sandbox!==false,"setSandbox("+(st.worker_sandbox===false)+")"))
    +setRow("AI 干活的文件夹",`事项属于哪个项目，AI 就在那个项目的文件夹里做，和你直接用它时一样。没有关联文件夹的项目，在这里为它建一个固定文件夹（没归项目的放「收件箱」）：<b>${esc(st.work_root||"")}</b>`,
      `<button class="btn" onclick="setWorkRoot()">更改</button>`)
    +setRow("后台服务","负责消息同步、事项整理、提醒与数据备份。",`<span class="eng-state ${s.listener==="运行中"?"ok":"bad"}">${esc(s.listener||"未知")}</span>`)
    +`</div>`;
}
function cindyRows(c,st={}){
  const projects=c.projects||[], sch=c.schedule;
  const proj=setRow("Cindy 关联项目","按所选项目的规范与记忆执行任务。",
    `<div class="chips">${projects.slice(0,6).map(p=>`<button class="chip ${c.project===p.folder?"on":""}" title="${esc(p.folder)}" onclick="setSetting('cindy_project',${esc(JSON.stringify(p.folder))})">${esc(p.name)}</button>`).join("")||'<span class="hint" style="margin:0">Cindy 中暂无可用项目</span>'}</div>`);
  const state=!sch?`<span class="eng-state bad">未配置</span>`:sch.status!=="active"?`<span class="eng-state bad">已暂停</span>`
    :sch.hooked===false?`<span class="eng-state bad">缺少前置检查</span>`:!c.same_project?`<span class="eng-state bad">项目不匹配</span>`
    :sch.hooked==null?`<span class="eng-state">等待首次运行</span>`
    :`<span class="eng-state ok">已连通${sch.last_check?`，${esc(sch.last_check.at.slice(-5))} ${esc(sch.last_check.result)}`:sch.last_run?`，上次检查于 ${esc(sch.last_run)}`:"，尚未运行"}</span>`;
  const why=!sch?"Cindy 尚未配置定时任务。点击右侧复制设置内容并发送给 Cindy，即可自动创建。"
    :sch.status!=="active"?"Cindy 中的定时任务已暂停，请在 Cindy 中重新开启。"
    :sch.hooked===false?"定时任务在无任务时也会触发 AI，请复制设置内容发送给 Cindy 进行修正。"
    :sch.hooked==null?"已配置，等待首次运行（约 5 分钟内）。"
    :!c.same_project?`定时任务关联的项目与上方所选不一致，请复制设置内容发送给 Cindy 同步更新。`
    :`每 5 分钟检查一次，无任务时不触发 AI。`;
  const w=(st.wake||{}).cindy||{}, hook=w.hook;
  const wake=setRow("即时唤醒 Cindy",(hook?"已配置：有新任务时立即唤醒 Cindy 执行，无需等待定时检查。":"未配置：有新任务时将在下次定时检查时执行。可复制接入提示词或填写唤醒地址。")+wakeLine(st,"cindy"),
    hook?`<span class="eng-state ok">已配置</span>`:"",
    `<div class="d" style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">唤醒地址：<input id="wakeurl" data-draft="wakeurl" autocomplete="off" placeholder="${hook?"已配置（粘贴新地址可替换）":"粘贴 Cindy 的唤醒地址"}" style="width:320px;height:28px;padding:3px 8px" onkeydown="if(event.key==='Enter')saveWakeUrl()"><button class="btn" onclick="saveWakeUrl()">保存</button></div>`);
  return proj+setRow("Cindy 定时任务",why,`${state}<button class="btn" onclick="checkCindy()">检查</button><button class="btn ${c.ready&&c.same_project?"":"pri"}" onclick="copyCindySetup()">复制设置内容给 Cindy</button>`)+wake;
}
function talkSection(st){
  const f=st.apps||{};
  return setSec("talk","","",
    setRow("默认接管应用","在事项详情中点击接管执行时默认启动的应用。单个事项可在其「AI 会话」中临时切换，不影响此处默认配置。","",
      choice("pickup_app",st.pickup_app,[["cindy","Cindy",f.cindy],["claude","Claude",f.claude],["terminal-claude","终端 · Claude",f["terminal-claude"]],["terminal-codex","终端 · Codex",f["terminal-codex"]],["terminal-gemini","终端 · Gemini",f["terminal-gemini"]]])));
}
function wechatRows(st,s){
  const w=s.wechat||{}, t=w.status||{}, c=S.wechatCheck;
  if(!w.installed&&!w.enabled) return connectRow("wechat","微信","工作沟通集中在微信时可开启接入。仅在本地读取聊天记录，不上传；配置过程需输入一次系统密码。");
  const state=!w.installed?`<span class="eng-state bad">未检测到微信命令行工具</span>`:c&&c.busy?`<span class="eng-state busy">检测中，约需 20 秒…</span>`
    :c&&c.ok===false?`<span class="eng-state bad">无法读取</span>`:c&&c.ok?`<span class="eng-state ok">读取正常</span>`
    :t.ok===false?`<span class="eng-state bad">无法读取（${esc(t.at||"")}）</span>`:t.at?`<span class="eng-state ok">上次读取 ${esc(t.at)}</span>`:`<span class="eng-state">尚未读取</span>`;
  const note=(c&&c.ok===false&&c.error)||(t.ok===false&&t.error)||"";
  if(w.enabled&&t.ok===false&&t.fda) return setRow("读微信"+(wxLocked()?wxProTag():""),"已开启。",toggle("wechat_enabled",true))
    +wxFdaRow(t.fda);   // only the owner can allow it: one button, then it checks by itself
  if(w.enabled&&wxStale(s)){
    if(wxBlocked(s)) return setRow("读微信",`已开启，每 ${fmtInterval(srcIntervalSec(s,"wechat"))}自动同步一次新消息。Beta：可能漏读消息，仅供测试，不够稳定。`,`<button class="btn" onclick="wechatRetry()">立即同步</button>`+toggle("wechat_enabled",true))+wxWatchRow(s);
    return setRow("读微信","已开启。",toggle("wechat_enabled",true))+wxKeysRow(s)+wxWatchRow(s);
  }
  return setRow("读微信",w.enabled?`每 ${fmtInterval(srcIntervalSec(s,"wechat"))}自动同步一次新消息，仅提取与你相关的内容。全程本地处理，不上传。Beta：可能漏读消息，仅供测试，不够稳定。`:"已关闭。",toggle("wechat_enabled",!!w.enabled))
    +setRow("读取状态","单轮最多同步 4 个会话，其余会话排入下一轮。",
      `${state}<button class="btn" ${c&&c.busy||!w.installed?"disabled":""} onclick="wechatCheck()">检测读取</button>${t.ok===false?fixBtn("wechat","由小清修复"):""}`,note?`<div class="d" style="color:var(--red)">${esc(note)}</div>`:"")
    +(w.enabled&&w.installed?wxWatchRow(s):"");
}
/* 企业微信 / 钉钉: one button installs the command, opens its QR sign-in, then tries reading. No AI needed. */
const WORK={wecom:{name:"企业微信",what:"会议转写与日程",more:"群聊需企业开放后方可读取",desc:"从企业微信会议转写中提取你的事项，日程同步至「日程」。"},
  dingtalk:{name:"钉钉",what:"@你的群消息、单聊、AI 听记与日程",more:"",desc:"自动收录群聊中 @你的消息、单聊及 AI 听记中的事项，日程同步至「日程」。"}};
const workOn=(s,k)=>!!((s[k]||{}).enabled);
const mailOn=s=>!!((s.mail||{}).enabled&&((s.mail||{}).accounts||[]).some(a=>a.enabled));
function workRows(k){
  const w=(D.system||{})[k]||{}, t=w.status||{}, c=w.connect||{}, W=WORK[k], chk=S["chk_"+k];
  if(c.state==="doing") return setRow(`接入${W.name}`,`<b>${esc(c.step||"接入中")}</b>${c.url?`　<a href="${esc(c.url)}" target="_blank" rel="noopener">未自动打开登录页？点此打开</a>`:""}`,`<span class="eng-state busy">接入中</span>`);
  if(!w.enabled) return setRow(`接入${W.name}`,c.state==="bad"?`<span style="color:var(--red)">接入失败：${esc(c.error||"")}</span>`:`${W.desc}点击「连接」将打开登录页，使用${W.name} App 扫码即可${w.installed?"":"（将先自动安装命令行工具，约 1 分钟）"}。`,
    `<button class="btn pri" onclick="workConnect('${k}')">${c.state==="bad"?"重试":"连接"}</button>`);
  const closed=[...new Set((t.closed||[]).map(x=>String(x).split("：")[0]))], can=chk&&chk.can?Object.entries(chk.can):null;
  const desc=t.ok===false?`<span style="color:var(--red)">读取失败：${esc(t.error||"")}</span>`
    :`${t.me?`已登录：${esc(t.me)}。`:""}每 5 分钟同步一次${W.what}。${closed.length?`企业未开放：${esc(closed.join("、"))}。`:W.more?W.more+"。":""}${t.at?`最近同步 ${esc(t.at)}`:""}`;
  const tried=!chk?"":chk.busy?`<div class="d">正在检测…</div>`:can?`<div class="d">${can.map(([n,v])=>`${esc(n)} ${v===true?"✓":v===false?"企业未开放":"读取失败"}`).join("　")}</div>`:`<div class="d" style="color:var(--red)">${esc(chk.error||"检测未完成")}</div>`;
  return setRow(`读${W.name}`,desc,`${toggle(k+"_enabled",true)}<button class="btn" ${chk&&chk.busy?"disabled":""} onclick="workCheck('${k}')">检测读取</button>${t.ok===false?`<button class="btn ghost" onclick="workConnect('${k}')">重新登录</button>`:""}`,tried);
}
async function workConnect(k){
  if(!LIVE) return toast("演示模式下无法接入");
  try{ await api("/api/connect",{tool:k},20000); }catch(e){ return toast(e.message||"无法连接本地服务"); }
  await load(); workPoll(k);
}
function workPoll(k){   // the sign-in runs in the background: look again every few seconds until it is done
  clearTimeout(S["poll_"+k]);
  S["poll_"+k]=setTimeout(async()=>{ let v={}; try{ v=await api("/api/connect",{tool:k,view:true},10000); }catch(e){}
    D.system=D.system||{}; D.system[k]={...(D.system[k]||{}),connect:v}; render();
    if(v.state==="doing") return workPoll(k);
    if(v.state==="ok"){ toast(`${WORK[k].name}已接入`); load(); } else if(v.state==="bad") toast(`${WORK[k].name}接入失败`); },3000);
}
async function workCheck(k){
  S["chk_"+k]={busy:true}; render();
  try{ S["chk_"+k]=await api("/api/outside/check",{tool:k},150000); }catch(e){ S["chk_"+k]={ok:false,error:"检测未完成，无法连接本地服务"}; }
  render();
}
/* 邮箱: Gmail, QQ, 163 / 126, iCloud, company mail or any IMAP; the 授权码 is typed here and stays on this computer */
const MAIL_ORDER=["qq","163","gmail","outlook","exmail","aliyun","icloud","other"];
function mailRows(s){
  const m=s.mail||{}, P=m.presets||{}, boxes=m.accounts||[], f=S.mailForm;
  const rows=boxes.map(a=>{ const t=a.status||{}, chk=(S.mailChk||{})[a.address];
    const desc=t.ok===false?`<span style="color:var(--red)">${esc(t.error||"读取失败")}</span>`:`${esc(a.name)}。${a.enabled?"每 5 分钟同步一次新邮件，仅收录发给你、与你相关的邮件；通知、订阅和自动回复不予处理。":"已暂停。"}${t.at?`最近同步 ${esc(t.at)}`:""}`;
    const tried=!chk?"":chk.busy?`<div class="d">正在检测…</div>`:chk.ok?`<div class="d">读取正常 ✓</div>`:`<div class="d" style="color:var(--red)">${esc(chk.error||"读取失败")}</div>`;
    const again=a.auth==="oauth"&&t.ok===false?`<button class="btn" onclick="mailOauth('${(P[a.provider]||{}).oauth||"google"}')">重新授权</button>`:"";
    return setRow(esc(a.address),desc,`${again}${switchCtl(a.enabled,`mailApi({enabled:'${esc(a.address)}',on:${!a.enabled}})`)}<button class="btn" onclick="mailTest('${esc(a.address)}')">检测读取</button><button class="btn ghost" onclick="mailRemove('${esc(a.address)}')">移除</button>`,tried); }).join("");
  if(!f) return rows+setRow(boxes.length?"再加一个邮箱":"接入邮箱",boxes.length?"":"自动收录他人通过邮件发给你的事项，支持 QQ、163、Gmail 及企业邮箱。",`<button class="btn ${boxes.length?"":"pri"}" onclick="S.mailForm={};render()">添加邮箱</button>`);
  const kind=f.provider||guessMail(f.address,P), p=P[kind]||{}, oa=p.oauth&&(m.oauth||{})[p.oauth]?p.oauth:"";
  const chips=MAIL_ORDER.filter(k=>P[k]).map(k=>`<button class="chip ${kind===k?"on":""}" onclick="mailPick('${k}')">${brandIcon(k,15)}<span>${esc(P[k].name)}</span></button>`).join("");
  if(oa&&!f.useCode){
    const who=oa==="google"?"Google":"微软";
    const body=f.oauthWait?`<div class="d">请在浏览器里登录${who}账号并点「允许」，完成后这里会自动接入。</div><div style="display:flex;gap:8px;margin-top:6px"><button class="btn ghost" onclick="mailOauthStop()">取消</button></div>`
      :`<div class="d">在浏览器里登录${who}账号并点「允许」，不需要密码或授权码。</div>
        <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:6px"><button class="btn pri" onclick="mailOauth('${oa}')">用${who}账号授权</button>${kind==="gmail"?`<button class="lnk" onclick="S.mailForm.useCode=true;render()">改用应用专用密码</button>`:""}<button class="btn ghost" onclick="S.mailForm=null;render()">取消</button></div>`;
    return rows+setRow("接入邮箱","","",`<div class="mail-form"><div class="chips">${chips}</div>${body}${f.error?`<div class="d" style="color:var(--red)">${esc(f.error)}</div>`:""}</div>`);
  }
  if(kind==="outlook") return rows+setRow("接入邮箱","","",`<div class="mail-form"><div class="chips">${chips}</div><div class="d">微软邮箱只能用微软账号授权接入，当前版本还没开通。</div><div style="margin-top:6px"><button class="btn ghost" onclick="S.mailForm=null;render()">取消</button></div></div>`);
  const form=`<div class="mail-form">
    <div class="chips">${chips}</div>
    <label class="ob-field"><span>邮箱地址</span><input id="mail-addr" value="${esc(f.address||"")}" placeholder="name@qq.com" oninput="S.mailForm.address=this.value" onchange="mailProbe(this.value)"></label>
    ${f.probe?`<div class="d" style="${f.probe.ok===false?"color:var(--red)":""}">${f.probe.busy?"正在检测该邮箱能否接入…":f.probe.ok?`可接入：${esc(f.probe.name)}${f.probe.provider==="other"&&f.probe.host?`（${esc(f.probe.host)}）`:""}`:esc(f.probe.why||"")}</div>`:""}
    <label class="ob-field"><span>${esc(p.code||"授权码")}</span><input id="mail-pass" type="password" autocomplete="off" value="${esc(S.mailPass||"")}" placeholder="非邮箱登录密码" oninput="S.mailPass=this.value" onkeydown="if(event.key==='Enter')mailAdd()"></label>
    ${kind==="other"&&!(f.probe&&f.probe.ok)?`<label class="ob-field"><span>IMAP 服务器</span><input id="mail-host" value="${esc(f.host||"")}" placeholder="imap.example.com" oninput="S.mailForm.host=this.value"></label>`:""}
    <div class="d"><b>获取${esc(p.code||"授权码")}：</b>${esc(p.steps||"")}${p.help?`　<a href="${esc(p.help)}" target="_blank" rel="noopener">打开邮箱网页版</a>`:""}</div>
    <div class="d">只读访问：不会标记已读、移动或删除邮件；${esc(p.code||"授权码")}仅保存在本机。</div>
    ${f.error?`<div class="d" style="color:var(--red)">${esc(f.error)}</div>`:""}
    <div style="display:flex;gap:8px;margin-top:6px"><button class="btn pri" ${f.busy||(f.probe&&f.probe.ok===false)?"disabled":""} onclick="mailAdd()">${f.busy?"正在检测…":"检测并保存"}</button><button class="btn ghost" onclick="S.mailForm=null;S.mailPass='';render()">取消</button></div></div>`;
  return rows+setRow("接入邮箱","","",form);
}
async function mailOauth(provider){
  if(!LIVE) return toast("演示模式下无法接入");
  let r; try{ r=await api("/api/mail",{oauth_start:provider},20000); }catch(e){ r={ok:false,reply:e.message||"无法连接本地服务"}; }
  if(!r.ok){ S.mailForm={...(S.mailForm||{}),error:r.reply||"打不开授权页"}; return render(); }
  S.mailForm={...(S.mailForm||{}),oauthWait:r.state,error:""}; render(); mailOauthPoll(r.state,Date.now());
}
function mailOauthStop(){ if(S.mailForm) S.mailForm={...S.mailForm,oauthWait:null}; clearTimeout(S.mailOauthT); render(); }
function mailOauthPoll(state,since){
  clearTimeout(S.mailOauthT);
  S.mailOauthT=setTimeout(async()=>{
    if(!S.mailForm||S.mailForm.oauthWait!==state) return;
    let r={}; try{ r=await api("/api/mail",{oauth_status:state},10000); }catch(e){}
    if(r.state==="ok"){ S.mailForm=null; toast(`邮箱已接入：${r.address}`); await load(); return; }
    if(r.state==="error"||r.state==="gone"||Date.now()-since>15*60000){ S.mailForm={...S.mailForm,oauthWait:null,error:r.error||"授权已过期，请重新点「授权」"}; return render(); }
    mailOauthPoll(state,since);
  },2000);
}
async function mailProbe(address){
  address=String(address||"").trim(); if(!address.includes("@")||!LIVE) return;
  S.mailForm={...(S.mailForm||{}),address,probe:{busy:true}}; render();
  let r; try{ r=await api("/api/mail",{probe:address},30000); }catch(e){ r=null; }
  if(!S.mailForm||S.mailForm.address!==address) return;
  S.mailForm={...S.mailForm,probe:r||undefined,...(r&&r.provider&&!S.mailForm.picked?{provider:r.provider}:{}),...(r&&r.ok&&r.provider==="other"?{host:r.host}:{})}; render();
}
function guessMail(address,P){ const d=String(address||"").split("@")[1]||""; return Object.keys(P).find(k=>(P[k].domains||[]).includes(d.toLowerCase()))||(d?"other":"qq"); }
function mailPick(k){ S.mailForm={...(S.mailForm||{}),provider:k,picked:true,address:($("#mail-addr")||{}).value||(S.mailForm||{}).address}; render(); }
async function mailApi(body){
  if(!LIVE) return toast("演示模式下无法接入");
  try{ const r=await api("/api/mail",body,90000); if(r.ok===false) throw new Error(r.reply||"操作失败"); await load(); return r; }catch(e){ toast(e.message||"无法连接本地服务"); }
}
async function mailAdd(){
  const f=S.mailForm||{}, address=(($("#mail-addr")||{}).value||"").trim(), password=(($("#mail-pass")||{}).value||"").trim();
  if(!address||!password) return toast("请填写邮箱地址和授权码");
  S.mailForm={...f,address,busy:true,error:""}; render();
  let r; try{ r=await api("/api/mail",{add:{address,password,provider:f.picked?f.provider:"",host:(($("#mail-host")||{}).value||f.host||"").trim()}},90000); }catch(e){ r={ok:false,reply:"无法连接本地服务"}; }
  if(r.ok){ S.mailForm=null; S.mailPass=""; toast("邮箱已接入，正在同步"); await load(); }
  else { S.mailForm={...S.mailForm,busy:false,error:r.reply||"无法读取该邮箱"}; render(); }
}
async function mailTest(address){
  S.mailChk={...(S.mailChk||{}),[address]:{busy:true}}; render();
  let r; try{ r=await api("/api/mail",{test:address},90000); }catch(e){ r={ok:false,error:"无法连接本地服务"}; }
  S.mailChk[address]=r; render();
}
async function mailRemove(address){ if(!(await openConfirm({title:`移除邮箱 ${address}`,body:"移除后不再读取该邮箱，已收录的事项不受影响。",confirmText:"移除",danger:true}))) return; await mailApi({remove:address}); }
/* 电报：本人自己的机器人（@BotFather 给的 token），只读；token 只存在本机，页面拿不到 */
const tgOn=s=>!!((s.telegram||{}).enabled&&(s.telegram||{}).configured);
function telegramRows(s){
  const g=s.telegram||{}, t=g.status||{}, f=S.tgForm, chk=S.tgChk;
  if(g.configured&&!f){
    const desc=t.ok===false?`<span style="color:var(--red)">${esc(t.error||"读取失败")}</span>`
      :`${t.bot?`@${esc(t.bot)}。`:""}${g.enabled?`每 ${fmtInterval(srcIntervalSec(s,"telegram"))}同步一次机器人所在的群、发给机器人的话，以及通过 Telegram Business 连接的私聊。`:"已暂停。"}${t.at?`最近同步 ${esc(t.at)}`:""}`;
    const tried=!chk?"":chk.busy?`<div class="d">正在检测…</div>`:chk.ok?`<div class="d">读取正常 ✓${chk.note?`　${esc(chk.note)}`:""}</div>`:`<div class="d" style="color:var(--red)">${esc(chk.error||"读取失败")}</div>`;
    const who=g.owner_known?"":`<div class="d">还没认出哪个账号是你：点「修改」填上你的电报 ID，或用 Telegram Business 连接机器人。</div>`;
    return setRow("读电报",desc,`${switchCtl(g.enabled,`tgApi({on:${!g.enabled}})`)}<button class="btn" ${chk&&chk.busy?"disabled":""} onclick="tgTest()">检测读取</button><button class="btn ghost" onclick="S.tgForm={owner:'${esc(g.owner_id||"")}'};render()">修改</button><button class="btn ghost" onclick="tgRemove()">移除</button>`,tried+who);
  }
  if(!f) return setRow("接入电报","收录群里和私聊中别人找你的事。",`<button class="btn pri" onclick="S.tgForm={};render()">接入</button>`);
  const form=`<div class="mail-form">
    <div class="d"><b>1.</b> 在电报里找 @BotFather，发 /newbot，起好名字后会给你一串 token。</div>
    <div class="d"><b>2.</b> 要看到群里所有消息：给 @BotFather 发 /setprivacy，选你的机器人 → Disable，再把机器人拉进群。</div>
    <div class="d"><b>3.</b> 有电报会员：设置 → Telegram Business → 聊天机器人，选你的机器人，你自己的私聊也能收进来。</div>
    <label class="ob-field"><span>机器人 token</span><input id="tg-token" type="password" autocomplete="off" placeholder="${g.configured?"留空则沿用已保存的":"123456789:AA…"}" onkeydown="if(event.key==='Enter')tgSave()"></label>
    <label class="ob-field"><span>你的电报 ID（选填）</span><input id="tg-owner" inputmode="numeric" value="${esc(f.owner||"")}" placeholder="给 @userinfobot 发一句话就能看到"></label>
    <div class="d">只读，不会以机器人或你的名义发消息；token 只保存在本机。</div>
    ${f.error?`<div class="d" style="color:var(--red)">${esc(f.error)}</div>`:""}
    <div style="display:flex;gap:8px;margin-top:6px"><button class="btn pri" ${f.busy?"disabled":""} onclick="tgSave()">${f.busy?"正在检测…":"检测并保存"}</button><button class="btn ghost" onclick="S.tgForm=null;render()">取消</button></div></div>`;
  return setRow("接入电报","","",form);
}
async function tgApi(body){
  if(!LIVE) return toast("演示模式下无法接入");
  try{ const r=await api("/api/telegram",body,60000); if(r.ok===false) throw new Error(r.reply||r.error||"操作失败"); await load(); return r; }catch(e){ toast(e.message||"无法连接本地服务"); }
}
async function tgSave(){
  const token=(($("#tg-token")||{}).value||"").trim(), owner_id=(($("#tg-owner")||{}).value||"").trim();
  if(!token&&!((D.system||{}).telegram||{}).configured) return toast("请填写机器人 token");
  if(!LIVE) return toast("演示模式下无法接入");
  S.tgForm={...(S.tgForm||{}),owner:owner_id,busy:true,error:""}; render();
  let r; try{ r=await api("/api/telegram",{save:{token,owner_id}},60000); }catch(e){ r={ok:false,reply:"无法连接本地服务"}; }
  if(r.ok){ S.tgForm=null; S.tgChk=r.note?{ok:true,note:r.note}:null; toast(`电报已接入${r.bot?`：@${r.bot}`:""}`); await load(); }
  else { S.tgForm={...S.tgForm,busy:false,error:r.reply||"这个 token 用不了"}; render(); }
}
async function tgTest(){
  S.tgChk={busy:true}; render();
  let r; try{ r=await api("/api/telegram",{test:true},60000); }catch(e){ r={ok:false,error:"无法连接本地服务"}; }
  S.tgChk=r; render();
}
async function tgRemove(){ if(!(await openConfirm({title:"移除电报",body:"移除后不再读取电报，已收录的事项不受影响。",confirmText:"移除",danger:true}))) return; S.tgChk=null; await tgApi({remove:true}); }
/* 微信读取钥匙过期：微信新开了聊天记录文件，最近的消息读不到。一个按钮：系统自己的密码框，更新后自动补读 */
const wxStale=s=>{ const w=(s||{}).wechat||{}; return !!(w.enabled&&(w.stale||((w.status||{}).stale))); };
// 微信新版（及当前 macOS 上的 4.x）不允许其他程序读取聊天记录，钥匙没法更新：这是微信自身的限制，不是用户能点开的
const wxBlocked=s=>{ const w=(s||{}).wechat||{}; return !!(w.enabled&&(w.blocked||((w.status||{}).blocked))); };
const fmtInterval=sec=>sec<60?`${sec} 秒`:sec===3600?"1 小时":`${Math.round(sec/60)} 分钟`;
function srcIntervalSec(s,src){
  const pi=((s||{}).record||{}).poll_intervals||{};
  if(pi[src]!=null) return Number(pi[src]);
  if(src==="wechat") return wxBlocked(s)?25:120;
  if(src==="feishu"||src==="slack") return ((((s||{}).record||{}).poll_every)||30)*60;
  return 300;
}
async function setSyncInterval(source,seconds){
  if(!LIVE){ if(D&&D.system&&D.system.record){ D.system.record.poll_intervals={...(D.system.record.poll_intervals||{}),[source]:seconds}; } return render(); }
  try{
    const r=await api("/api/sync/interval",{source,seconds});
    if(D&&D.system&&D.system.record) D.system.record.poll_intervals=r.poll_intervals||{};
    toast(`已设为每 ${fmtInterval(seconds)} 同步一次`);
    render();
  }catch(e){ toast(e.message||"保存同步频率失败"); }
}
function wxKeysText(s){
  const n=((((s||{}).wechat||{}).status)||{}).missed||0;
  if(wxBlocked(s)) return `每 ${fmtInterval(srcIntervalSec(s,"wechat"))}自动同步一次新消息。Beta：可能漏读消息，仅供测试，不够稳定。在下方添加重点关注的好友后，即使已读也会持续跟进。`;
  return `由于微信限制，需要手动获取最新消息${n?`（已记下 ${n} 个会话，获取后自动补读）`:""}。点击「获取」，在系统弹出的窗口输入电脑密码即可，请保持微信打开。`;
}
function wxKeysBtn(){ const b=S.wxRenew||{}; return `<button class="btn pri" ${b.busy?"disabled":""} onclick="wxRenew()">${b.busy?"获取中…":"获取"}</button>`; }
function wxKeysRow(s){
  if(wxBlocked(s)) return "";
  const b=S.wxRenew||{};
  return setRow("需要手动获取微信最新消息",wxKeysText(s),wxKeysBtn(),b.busy?`<div class="d">请在系统弹出的窗口中输入电脑密码…</div>`:b.error?`<div class="d" style="color:var(--red)">${esc(b.error)}</div>`:"");
}
function wxWatchRow(s){
  const w=(s||{}).wechat||{}, watch=Array.isArray(w.watch)?w.watch:[], st=S.wxFind||{};
  const watchedIds=new Set(watch.map(x=>x.id||x.name));
  const pills=watch.length?`<div class="chips" style="margin:0 0 4px">${watch.map(x=>`<span class="chip on">${esc(x.name)}<button class="x" style="border:0;background:none;padding:0 0 0 4px;cursor:pointer;color:inherit" onclick="wxWatchRemove(${esc(JSON.stringify(x.id||x.name))})" title="取消关注">×</button></span>`).join("")}</div>`:"";
  const list=st.busy?`<div class="d" style="margin-top:8px">正在从本地微信通讯录与最近会话拉取…</div>`
    :st.error?`<div class="d" style="margin-top:8px;color:var(--red)">${esc(st.error)}</div>`
    :Array.isArray(st.items)?(st.items.length?`<div class="wx-watch-res">${st.items.slice(0,12).map(x=>{
        const on=watchedIds.has(x.id)||watchedIds.has(x.name);
        return `<div class="wx-watch-item"><div class="tx"><b>${esc(x.name)}${x.group?' <span class="pill" style="margin-left:4px">群聊</span>':""}</b>${x.last?`<span>${esc(x.last)}</span>`:""}</div>`
          +(on?`<span class="eng-state ok nodot">✓ 已关注</span>`:`<button class="btn pri" onclick='wxWatchAdd(${esc(JSON.stringify({id:x.id,name:x.name,group:!!x.group}))})'>＋ 关注</button>`)+`</div>`;
      }).join("")}</div>`:`<div class="d" style="margin-top:8px">没有找到匹配的微信好友或会话，试试换个关键词。</div>`):"";
  const body=`${pills}<div class="wx-watch-bar"><input id="wx-find-q" data-draft="wx-find-q" placeholder="搜索最新添加的微信好友备注、昵称或群名…" value="${esc(st.q||"")}" onkeydown="if(event.key==='Enter')wxFindContacts()">`
    +`<button class="btn" ${st.busy?"disabled":""} onclick="wxFindContacts()">${st.busy?"搜索中…":"搜索好友"}</button>`
    +`<button class="btn ghost" ${st.busy?"disabled":""} onclick="wxFindContacts(true)">拉取最近会话</button></div>${list}`;
  return setRow("重点关注微信好友 / 会话","直接从本地微信通讯录与最近会话中添加最新好友（同时加入「身边的人」）；重点关注的好友即使已读也会实时捕获最新消息。","",body);
}
async function wxFindContacts(recent){
  if(!LIVE) return toast("演示模式下暂不支持搜索本地微信");
  const inp=$("#wx-find-q"), q=recent?"":String((inp&&inp.value)||"").trim();
  if(recent&&inp) inp.value="";
  S.wxFind={q,busy:true}; render();
  try{
    const r=await api("/api/wechat/contacts",{q,limit:30},90000);
    S.wxFind={q,items:r.contacts||[]};
  }catch(e){ S.wxFind={q,error:e.message||"拉取微信好友失败"}; }
  render();
}
async function wxWatchAdd(item){
  if(!LIVE) return toast("演示模式下暂不支持此操作");
  try{
    const r=await api("/api/wechat/watch",{add:item});
    if(D&&D.system&&D.system.wechat) D.system.wechat.watch=r.watch||[];
    toast(`已关注「${item.name}」，正在同步其最新消息`);
    load();
  }catch(e){ toast(e.message||"添加关注失败"); }
  render();
}
async function wxWatchRemove(id){
  if(!LIVE) return toast("演示模式下暂不支持此操作");
  try{
    const r=await api("/api/wechat/watch",{remove:id});
    if(D&&D.system&&D.system.wechat) D.system.wechat.watch=r.watch||[];
    toast("已取消关注");
    load();
  }catch(e){ toast(e.message||"取消失败"); }
  render();
}
async function wxRenew(){
  if(!LIVE) return toast("演示模式下暂不支持此操作");
  if((S.wxRenew||{}).busy) return;
  S.wxRenew={busy:true}; render();
  let r; try{ r=await api("/api/wechat/renew",{},260000); }catch(e){ r={ok:false,error:e.message||"无法连接本地服务"}; }
  if(r.ok){ S.wxRenew=null; toast("已获取，正在补读最近的微信消息"); return load(); }
  if(r.blocked){ S.wxRenew=null; toast(r.error||"你的微信版本不允许其他程序读取聊天记录，这是微信自身的限制"); await load(); return; }   // 说明原因，界面随即改成说明、不再有按钮
  S.wxRenew={error:r.error||"获取未完成"}; render();
}
async function wechatCheck(){
  if(!LIVE) return toast("演示模式下暂不支持检测");
  S.wechatCheck={busy:true}; render();
  try{ S.wechatCheck=await api("/api/wechat/check",{},120000); toast(S.wechatCheck.ok?"微信读取正常":"无法读取微信"); }
  catch(e){ S.wechatCheck={ok:false,error:"检测未完成，无法连接本地服务"}; }
  render();
}
function slackRow(s){
  const me=s.slack, t=S.slackTry;
  const slackCtl=me?`<button class="btn" onclick="slackTry()">测试拉取近 24 小时</button><button class="btn ghost" onclick="slackOff()">断开</button>`
    :`<input id="slacktok" type="password" autocomplete="off" data-draft="slack-token" placeholder="xoxp-…" style="width:200px;height:28px;padding:3px 8px" onkeydown="if(event.key==='Enter')slackOn()"><button class="btn pri" onclick="slackOn()">连接</button>`;
  const slackDesc=me?`已连接 ${esc(me.team||"")}，@${esc(me.user||"")}。每分钟搜一次你能看到的新消息，只留跟你有关的话。`
    :`AI 会带你拿到一串 xoxp- 开头的 Token，请你自己粘贴到右边，不要发到对话里。`;
  const slackHelp=me?"":`<details><summary>如何获取 Token</summary><div class="d" style="margin-top:6px">在 <a href="https://api.slack.com/apps" target="_blank" rel="noopener">api.slack.com/apps</a> 打开你的 App → OAuth &amp; Permissions → User Token Scopes 加上 <code>${SLACK_SCOPES}</code> → Install to Workspace → 复制 User OAuth Token（xoxp- 开头）。</div></details>`;
  const tried=!t?"":t.busy?`<div class="hint" style="margin:0">正在读取 Slack 消息，预计耗时 1 分钟内…</div>`:t.error?`<div class="hint" style="margin:0;color:var(--red)">${esc(t.error)}</div>`
    :`<div class="hint" style="margin:0 0 6px">最近 24 小时：看了 ${t.chats} 个会话、${t.messages_scanned} 条消息，筛中 ${t.candidates} 条（试跑，不建事项）</div>${(t.lines||[]).map(m=>`<div class="d">· ${esc(m.text)}（${esc(m.chat_name)} ${esc(m.sender_name)}）</div>`).join("")}`;
  const st=D.settings||{};
  const x=setupState("slack");
  if(!me&&!x.ask&&!x.doing&&!S.slackPaste) return connectRow("slack","Slack","团队用 Slack 沟通的话接上，会从里面找出别人找你的事。")+`<p class="hint" style="margin:8px 14px">已经有 Token？<a href="#" onclick="S.slackPaste=true;render();return false">直接粘贴</a></p>`;
  return (me?"":connectRow("slack","Slack",""))+setRow(me?"Slack":"粘贴 Token",slackDesc,slackCtl,slackHelp+tried)+(me?slackApprovalRow(me):"");
}
function slackApprovalRow(me){
  const on=me.approvals;
  if(on) return setRow("移动端审批",`开发模式待批准、新事项待分配、交付待验收时，Slack 机器人 @${esc(on.bot||"")} 私信你，点按钮就行；也可以直接在私信里打字回复，和在小清里回复一样。`,
    `<button class="btn ghost" onclick="slackApprovalsOff()">关闭</button>`,"");
  const ctl=`<input id="slackbot" data-draft="slackbot" type="password" autocomplete="off" placeholder="xoxb-…" style="width:130px;height:28px;padding:3px 8px"><input id="slackapp" data-draft="slackapp" type="password" autocomplete="off" placeholder="xapp-…" style="width:130px;height:28px;padding:3px 8px" onkeydown="if(event.key==='Enter')slackApprovalsOn()"><button class="btn pri" onclick="slackApprovalsOn()">开启</button>`;
  const help=`<details><summary>如何获取这两个 Token</summary><div class="d" style="margin-top:6px">在 <a href="https://api.slack.com/apps" target="_blank" rel="noopener">api.slack.com/apps</a> 打开同一个 App（或按仓库里 slack-app-manifest.yaml 新建）：Socket Mode 打开；Interactivity &amp; Shortcuts 打开；OAuth &amp; Permissions → Bot Token Scopes 加 <code>chat:write im:write im:history</code>；Event Subscriptions 打开，Subscribe to bot events 加 <code>message.im</code>；App Home 里勾上「Allow users to send messages」→ 重新 Install → 复制 Bot User OAuth Token（xoxb-）；Basic Information → App-Level Tokens 新建一个，权限选 <code>connections:write</code>（xapp-）。</div></details>`;
  return setRow("移动端审批",`不在电脑前时，开发模式要你批准的步骤由 Slack 机器人私信你，带「批准」「拒绝」按钮。两个 Token 请你自己粘贴，不要发到对话里。`,ctl,help);
}
async function slackApprovalsOn(){
  const bot=$("#slackbot"), app=$("#slackapp"), b=bot&&bot.value.trim(), a=app&&app.value.trim();
  if(!b) return bot&&bot.focus(); if(!a) return app&&app.focus();
  if(!LIVE) return toast("演示模式下暂不支持连接");
  try{ const r=await api("/api/slack/approvals/connect",{bot:b,app:a},30000); bot.value=""; app.value=""; toast(`已开启，机器人 @${r.bot||""}`); load(); }
  catch(e){ toast(e.name==="AbortError"?"连接 Slack 超时，请重试":e.message); }
}
async function slackApprovalsOff(){
  if(!(await openConfirm({title:"关闭 Slack 移动端审批",body:"开发模式审批仍会在小清和飞书中提醒。",confirmText:"关闭审批",danger:true}))) return;
  try{ await api("/api/slack/approvals/disconnect",{}); toast("已关闭"); load(); }catch(e){ toast(e.message); }
}
function jiraRow(s){
  const me=s.jira;
  if(me){ const others=me.others||[];
    return setRow("Jira",`已连接 ${esc(me.site||"")}，${esc(me.user||"")}。每 10 分钟把指派给你、没完成的单子同步进来；在 Jira 里完成、改派或删除后，这里同步关闭。`,
    `<button class="btn" onclick="jiraSync(this)">立即同步</button><button class="btn ghost" onclick="jiraOff()">断开</button>`)
    +setRow("同步关注以下成员的任务",`同步指派给以下成员的未完成任务，归类为「他人负责」并在标题前附带姓名。${others.length?"":"暂未添加。"}`
      +(others.length?`<div style="margin-top:6px;display:flex;flex-wrap:wrap;gap:6px">${others.map(o=>`<span class="chip on">${esc(o.name)}<button class="btn ghost" style="padding:0 4px;margin-left:4px" title="移除" data-id="${esc(o.id)}" onclick="jiraOther({remove:this.dataset.id})">×</button></span>`).join("")}</div>`:""),
      `<input id="jiraother" data-draft="jiraother" placeholder="名字或邮箱" style="width:150px;height:28px;padding:3px 8px" onkeydown="if(event.key==='Enter')jiraOther()"><button class="btn" onclick="jiraOther()">添加</button>`)
    +setRow("同步未指派任务",`同步指定项目中未指派的待办任务，并标记为「待分配」；在 Jira 中被认领后将自动同步更新。负责人默认读取「经办人」字段，如项目使用自定义字段（例如 Issue Owner）可在右侧指定。${(me.unassigned||[]).length?`当前范围：${esc(me.unassigned.join("、"))}，负责人字段：${esc(me.owner_field||"经办人")}。`:""}`,
      `<input id="jiraproj" data-draft="jiraproj:${esc((me.unassigned||[]).join(", "))}" placeholder="项目 key，如 LGS, LPB" value="${esc((me.unassigned||[]).join(", "))}" style="width:150px;height:28px;padding:3px 8px" onkeydown="if(event.key==='Enter')jiraProjects()"><input id="jirafield" data-draft="jirafield:${esc(me.owner_field||"")}" placeholder="负责人字段：经办人" value="${esc(me.owner_field||"")}" style="width:120px;height:28px;padding:3px 8px" onkeydown="if(event.key==='Enter')jiraProjects()"><button class="btn" onclick="jiraProjects()">保存</button>`)
    +setRow("标题前缀字段",`将指定字段值自动添加到事项标题前（例如填写 App Plan 将显示为「[Pro] LGS-83 …」），空值、N/A 及 TBD 自动跳过，多个字段以逗号分隔。`,
      `<input id="jiratitle" data-draft="jiratitle:${esc((me.title_fields||[]).join(", "))}" placeholder="例如 App Plan" value="${esc((me.title_fields||[]).join(", "))}" style="width:150px;height:28px;padding:3px 8px" onkeydown="if(event.key==='Enter')jiraTitle()"><button class="btn" onclick="jiraTitle()">保存</button>`); }
  const field=(id,ph,w,extra="")=>`<input id="${id}" data-draft="${id}" placeholder="${ph}" style="width:${w}px;height:28px;padding:3px 8px" ${extra}>`;
  return setRow("连接 Jira","指派给你、没完成的 Jira 单子自动收进来。只读，不会改 Jira。",
    field("jirasite","xxx.atlassian.net",150)+field("jiraemail","登录邮箱",150)
    +field("jiratok","API Token",120,`type="password" autocomplete="off" onkeydown="if(event.key==='Enter')jiraOn()"`)
    +`<button class="btn pri" onclick="jiraOn()">连接</button>`,
    `<details><summary>如何获取 API Token</summary><div class="d" style="margin-top:6px">打开 <a href="https://id.atlassian.com/manage-profile/security/api-tokens" target="_blank" rel="noopener">id.atlassian.com → 安全 → API Token</a>，创建一个，复制过来。</div></details>`);
}
async function jiraOn(){
  const v=id=>($("#"+id)||{}).value?.trim()||"", site=v("jirasite"), email=v("jiraemail"), token=v("jiratok");
  if(!site||!email||!token) return toast("请完整填写地址、邮箱和 API Token");
  try{ const r=await api("/api/jira/connect",{site,email,token},30000); ["jiratok","jirasite","jiraemail"].forEach(k=>drafts.delete(k)); toast(`已连接 ${r.user||""}`); load(); }
  catch(e){ toast(e.name==="AbortError"?"连接 Jira 超时，请重试":e.message); }
}
async function jiraSync(btn){
  btn.disabled=true; btn.textContent="同步中…";
  try{ const r=await api("/api/jira/sync",{},60000);
    const said=[r.created&&`新增 ${r.created} 项`,r.merged&&`并入现有事项 ${r.merged} 项`,r.completed&&`完成 ${r.completed} 项`,r.closed&&`关闭 ${r.closed} 项`,r.edited&&`更新 ${r.edited} 项`].filter(Boolean);
    toast(said.length?`同步完成：${said.join("，")}`:"同步完成，暂无变更"); load(); }
  catch(e){ toast(e.message); }
  finally{ btn.disabled=false; btn.textContent="立即同步"; }
}
async function jiraTitle(){
  const fields=(($("#jiratitle")||{}).value||"").split(/[,，]+/).map(x=>x.trim()).filter(Boolean);
  try{ const r=await api("/api/jira/title",{fields},30000); toast(r.fields.length?`已保存，标题将附带 ${r.fields.join("、")}，点击「立即同步」即可生效`:"已清除标题前缀字段"); load(); }
  catch(e){ toast(e.message); }
}
async function jiraProjects(){
  const projects=(($("#jiraproj")||{}).value||"").split(/[,，\s]+/).filter(Boolean);
  const field=(($("#jirafield")||{}).value||"").trim();
  try{ const r=await api("/api/jira/unassigned",{projects,field},30000); toast(r.projects.length?`已保存，将同步 ${r.projects.join("、")} 中「${r.field||"经办人"}」为空的任务，点击「立即同步」查看`:"已停止同步未指派任务"); load(); }
  catch(e){ toast(e.message); }
}
async function jiraOther(body){
  if(!body){ const add=($("#jiraother")||{}).value?.trim()||""; if(!add) return toast("请输入姓名或邮箱"); body={add}; }
  try{ await api("/api/jira/others",body,30000); drafts.delete("jiraother"); toast(body.add?"已添加，下一轮同步生效":"已移除，对应任务将在下一轮同步时关闭"); load(); }
  catch(e){ toast(e.message); }
}
async function jiraOff(){
  if(!(await openConfirm({title:"断开 Jira 连接",body:"断开后将停止同步新任务，已同步的事项不受影响。",confirmText:"断开连接",danger:true}))) return;
  try{ await api("/api/jira/disconnect",{}); toast("已断开"); load(); }catch(e){ toast(e.message); }
}
/* 数据接入：一份列表、一种来源卡。按用途分组，国内海外放在一起；组内已接入的在前，没接完的其次。
   接好且正常的默认收起，异常的默认展开；每个已接入来源自带专属同步频率 */
const SRC_GROUPS=[
  ["聊天与邮件",["feishu","wechat","wecom","dingtalk","slack","telegram","mail"]],
  ["会议与日历",["tencent_meeting","google_workspace","microsoft_workspace"]],
  ["任务",["jira"]],
  ["客户",["wecom_customers","salesforce","hubspot","zoho","fxiaoke","xiaoshouyi"]],
  ["笔记",["notion_pages","obsidian","yuque","siyuan"]],
];
const isCtxSrc=(id,st)=>!!(CONTEXT_DESC[id]&&((st||{}).context_sources||{})[id]);
const srcName=(id,st)=>(isCtxSrc(id,st)&&st.context_sources[id].name)||SRC_LABELS[id]||id;
const srcError=(k,s)=>((s[k]||{}).status||{}).error||(((s[k]||{}).accounts||[]).find(a=>a.error)||{}).error||"";
// 开始接入（勾过、或交给 AI 接）但还没接上：不算待处理，只在这一行标「未完成」，可以继续，也可以不接了
const srcPending=(id,st)=>!srcStatus(id,st||{},D.system||{})[0]&&!!((st||{})["want_"+id]||setupState(id).ask||setupState(id).doing);
const srcTag=(text,title)=>`<span class="beta-tag" title="${title}">${text}</span>`;
function srcIsOpen(id,st,s){
  const o=S.srcOpen||{};
  if(id in o) return o[id];
  return srcStatus(id,st,s)[0]==="bad";
}
function toggleSrc(id,cur){ (S.srcOpen||(S.srcOpen={}))[id]=!cur; render(); if(!cur){ const el=document.querySelector(`.src-card[data-src="${id}"]`); if(el) scrollInPane(el,"nearest"); } }   // 只滚设置页这一栏
const srcChip=(state,text)=>`<span class="eng-state ${state}">${text}</span>`;   // state: ok / bad / warn / ""
function srcStatus(id,st,s){
  const r=s.record||{};
  if(id==="feishu") return r.feishu_ready?(r.feishu_broken?["bad","无法读取"]:["ok","已接入"]):["","未接入"];
  if(id==="wecom"||id==="dingtalk"){ const w=(s[id]||{}); const t=w.status||{}; return w.enabled?(t.ok===false?["bad","读取异常"]:["ok","已接入"]):["","未接入"]; }
  if(id==="wechat"){ if(!wxOn(s)) return ["","未接入"]; const t=(s.wechat||{}).status||{}; return t.ok===false?["bad","无法读取"]:["ok","读取正常"]; }
  if(id==="slack") return s.slack?["ok","已接入"]:["","未接入"];
  if(id==="jira") return s.jira?["ok","已接入"]:["","未接入"];
  if(id==="mail"){ const b=((s.mail||{}).accounts||[]); return mailOn(s)?["ok",`已接入 ${b.length} 个`]:(b.length?["warn","已暂停"]:["","未接入"]); }
  if(id==="telegram"){ const g=s.telegram||{}; if(!g.configured) return ["","未接入"]; if(!g.enabled) return ["warn","已暂停"]; return (g.status||{}).ok===false?["bad","读取异常"]:["ok","已接入"]; }
  const cx=((st||{}).context_sources||{})[id];
  if(cx&&CONTEXT_DESC[id]){ if(!cx.connected) return ["","未接入"]; if(!cx.enabled) return ["warn","已暂停"]; return cx.error?["bad","读取异常"]:["ok","已接入"]; }
  return ["",""];
}
const SRC_POLL_OPTS={
  wechat:[15,25,60,120,300],
  feishu:[60,300,600,900,1800,3600],
  wecom:[60,300,900,1800,3600],
  dingtalk:[60,300,900,1800,3600],
  slack:[60,300,600,900,1800,3600],
  mail:[300,900,1800,3600],
  telegram:[60,300,900,1800,3600],
};
function srcPollRow(s,id){
  const opts=SRC_POLL_OPTS[id];
  if(!opts) return "";
  const cur=srcIntervalSec(s,id);
  return setRow("同步频率",`每 ${fmtInterval(cur)}扫描一次新消息，频率越高响应越快，消耗也略高。`,"",
    `<div class="chips" style="margin:0">${opts.map(v=>`<button class="chip ${cur===v?"on":""}" onclick="setSyncInterval('${id}',${v})">${fmtInterval(v)}</button>`).join("")}</div>`);
}
function srcCard(id,name,st,s,rows){
  const open=srcIsOpen(id,st,s), [cls,txt]=srcStatus(id,st,s);
  const configured=cls!=="", hasPoll=configured&&!!SRC_POLL_OPTS[id], pending=!configured&&srcPending(id,st);
  const freqPill=hasPoll&&cls!=="warn"?`<span class="src-freq">每 ${fmtInterval(srcIntervalSec(s,id))}</span>`:"";
  const rightMeta=configured?`${freqPill}${txt?srcChip(cls,txt):""}`:`<span class="src-add-hint">${pending?"继续接入":"去接入"}</span>`;
  const undo=pending&&(st||{})["want_"+id]?setRow("暂时不接","不想接了就取消，以后想接再点「接入」。",`<button class="btn ghost" onclick="setSetting('want_${id}',false)">不接了</button>`):"";
  const bodyRows=rows+(hasPoll?srcPollRow(s,id):"")+undo;
  const tags=betaTag(id)+(pending?srcTag("未完成","开始接入但还没完成，不影响使用，可随时继续"):"");
  return `<div class="src-card${cls==="bad"?" attn":""}${configured?"":" unconf"}" data-src="${id}">
    <button class="src-head" onclick="toggleSrc('${id}',${open})" aria-expanded="${open}">${brandIcon(id,22)}<span class="src-name">${name}${tags}</span>${rightMeta}<span class="src-chev">${open?"↓":"›"}</span></button>
    ${open?`<div class="src-body"><div class="list">${bodyRows}</div></div>`:""}</div>`;
}
const CONTEXT_DESC={
  google_workspace:"读取 Google 日历和通讯录，用于会前准备和了解参会人；读取你自己写的 Google 文档（只读），用来学你的写法。",
  microsoft_workspace:"读取 Outlook 日历和联系人。",
  notion_pages:"读取你选择的联系人或项目页面。",
  obsidian:"从本机或 iCloud 笔记库读取人物和项目资料。",
  salesforce:"读取联系人、公司、商机和最近往来。",
  hubspot:"读取联系人、公司、商机和最近往来。",
  zoho:"按账号所在数据中心读取客户和商机。",
  yuque:"读取所选知识库或文档中的人物和项目资料。",
  siyuan:"从这台电脑上的思源读取所选笔记本。",
  tencent_meeting:"从选定的导出文件夹读取逐字稿或纪要，用于会后跟进。",
  wecom_customers:"读取授权成员的客户资料、标签和跟进备注。",
  fxiaoke:"读取客户、联系人、商机与销售记录。",
  xiaoshouyi:"读取客户、联系人、商机和最近 30 天的跟进记录。",
};
const CRM_FIELDS={
  wecom_customers:[["corp_id","企业 ID"],["secret","客户联系应用 Secret","password"],["members","获授权成员的 UserID，用逗号分隔"]],
  fxiaoke:[["app_id","应用 ID"],["secret","应用 Secret","password"],["permanent_code","企业永久授权码","password"],["user","读取成员的 OpenUserID"]],
  xiaoshouyi:[["access_token","企业集成连接器的访问令牌","password"],["company_type","活动关联的客户对象编号（选填）"],["person_type","联系人对象编号（选填）"],["deal_type","商机对象编号（选填）"]],
};
/* 新来源在来源卡里的内容：没接时一行说明和「接入」；接好后读取开关、立即读取、重新配置、移除；表单在同一行下面展开 */
function contextRows(k,st){
  const x=((st||{}).context_sources||{})[k]||{}, desc=CONTEXT_DESC[k];
  const button=(action,label,cls="btn")=>`<button class="${cls}" onclick="contextAction('${k}','${action}')">${label}</button>`;
  let form="";
  if(S.ctxForm===k){
    const input=(id,label,type="text")=>`<label class="ob-field"><span>${label}</span><input id="ctx-${id}" type="${type}" autocomplete="off"></label>`;
    const token=["yuque","siyuan","hubspot","notion_pages"].includes(k)?input("token",k==="hubspot"?"Private app 访问令牌":"访问令牌","password"):"";
    const pages=["notion_pages","yuque"].includes(k)?["person","project"].map(t=>`<label class="ob-field"><span>${t==="person"?"人物资料":"项目资料"}（每行一个${k==="yuque"?"知识库或文档链接":"页面 ID"}）</span><textarea id="ctx-${t}"></textarea></label>`).join(""):k==="siyuan"?`<div class="vendor-actions">${button("notebooks","选择笔记本")}</div><div id="ctx-books"></div>`:"";
    const folder=["obsidian","tencent_meeting"].includes(k)?input("folder",k==="obsidian"?"笔记库或文件夹":"腾讯会议导出文件夹")+`<div class="vendor-actions">${button("folder","选择文件夹")}</div>`:"";
    const enterprise=k==="tencent_meeting"&&x.enterprise?"<details><summary>使用企业自建应用</summary>"+[["app_id","企业 AppId"],["sdk_id","应用 SdkId"],["secret_id","企业 AK","password"],["secret_key","企业 SK","password"],["user","本人企业用户 ID"],["ticket_file","管理员更新的本机 STS 票据文件"]].map(args=>input(...args)).join("")+"</details>":"";
    const dc=k==="zoho"?`<label class="ob-field"><span>数据中心</span>${choiceField({id:"ctx-dc",label:"数据中心",rows:[["cn","中国"],["us","美国"],["eu","欧洲"],["in","印度"],["au","澳大利亚"],["jp","日本"],["ca","加拿大"],["sa","沙特阿拉伯"]].filter(([v])=>!x.regions?.length||x.regions.includes(v))})}</label>`:"";
    const fields=(CRM_FIELDS[k]||[]).map(args=>input(...args)).join("");
    const deal=k==="fxiaoke"?`<label class="ob-field"><span>商机对象</span>${choiceField({id:"ctx-deal_object",label:"商机对象",rows:["NewOpportunityObj","SalesOpportunityObj","OpportunityObj"].map(v=>[v,v])})}</label>`:"";
    const auth=x.oauth?button("authorize","通过账号授权","btn pri"):!folder&&!pages&&!fields?`<p class="hint">如需账号授权，请先配置 ${esc(x.name)} 的开发者应用。</p>`:"";
    form=`<div class="mail-form">${token}${pages}${folder}${enterprise}${dc}${fields}${deal}<div class="vendor-actions">${token||folder||fields?button("connect","检测并接入","btn pri"):""}${auth}${button("close","收起","btn ghost")}</div></div>`;
  }
  if(!x.connected) return setRow(esc(x.name||k),desc,S.ctxForm===k?"":button("form","接入","btn pri"),form);
  const status=x.error?`<div class="d" role="status" style="color:var(--red)">${esc(x.error)}</div>`:x.count!=null?`<div class="d">上次读到 ${esc(String(x.count))} 条资料</div>`:"";
  return setRow(x.enabled?"读取":"已暂停读取",desc+status,`${x.enabled?button("sync","立即读取"):""}${button("form","重新配置")}${button("forget","移除","btn ghost")}${switchCtl(x.enabled,`contextAction('${k}','${x.enabled?"pause":"resume"}')`)}`,form);
}
async function contextAction(kind,op){
  if(!CONTEXT_DESC[kind]) return;
  if(op==="form"||op==="close"){S.ctxForm=op==="form"?kind:null;return render();}
  if(S.ctxBusy) return;
  if(op==="forget"&&!await openConfirm({title:"移除这个来源？", body:"同时移除从这里读取的本机资料。",confirmText:"移除",danger:true})) return;
  const val=id=>$("#ctx-"+id)?.value?.trim()||"";
  const body={op,kind};
  if(op==="notebooks") body.token=val("token");
  if(op==="authorize") body.dc=val("dc")||"us";
  if(op==="connect"){
    if(kind==="tencent_meeting")for(const key of ["app_id","sdk_id","secret_id","secret_key","user","ticket_file"])body[key]=val(key);
    for(const [key] of CRM_FIELDS[kind]||[])body[key]=val(key);
    if(kind==="fxiaoke")body.deal_object=val("deal_object");
    body.token=val("token"); body.folder=val("folder");
    body.pages=["person","project"].flatMap(type=>val(type).split(/\s+/).filter(Boolean).map(id=>({kind:type,id})));
    if(kind==="siyuan") body.pages=Array.from(document.querySelectorAll("#ctx-books [data-book]")).filter(el=>el.value).map(el=>({id:el.dataset.book,kind:el.value}));
  }
  const owner=S._authUser;
  S.ctxBusy=true;
  try{
    const r=await api("/api/context",body,op==="folder"?190000:120000);
    if(owner!==S._authUser||S._locked) return;
    if(!r.ok) throw Error(r.reply||"读取失败，请重试。");
    if(op==="notebooks"){
      const box=$("#ctx-books");
      if(box)box.innerHTML=(r.notebooks||[]).map(b=>`<label class="ob-field"><span>${esc(b.name)}</span>${choiceField({book:b.id,label:b.name,rows:[["","不导入"],["person","人物资料"],["project","项目资料"]]})}</label>`).join("")||"请先在思源打开一个笔记本。";
      return;
    }
    if(op==="folder"){if(r.folder&&$("#ctx-folder")) $("#ctx-folder").value=r.folder;return;}
    S.ctxForm=null; S.ctxData=null;
    toast(op==="authorize"?"请在系统浏览器完成授权。":r.count!=null?`读到 ${r.count} 条资料。`:"已保存");
    await load();
  }catch(e){toast(e.message||"连接失败，请重试。");}
  finally{S.ctxBusy=false;}
}
/* ---------- AI 访问（远程 MCP）：ChatGPT、Claude、豆包等通过一个网址只读查本人的超级清单。设置里的一级页面 ---------- */
async function mcpLoad(){
  if(!LIVE){ S.mcp={ok:true,enabled:false,link:{connected:false}}; return render(); }
  if(S.mcpBusy) return;
  S.mcpBusy="status"; S.mcpAt=Date.now();
  try{ S.mcp=await api("/api/mcp",{action:"status"},20000); }catch(e){ S.mcp={ok:false,reply:e.message||"读取失败"}; }
  S.mcpBusy=false; render();
}
// 没读过就读一次；读失败（比如还没登录）过一分钟再试
function mcpEnsure(){ if(!S.mcpBusy&&(S.mcp===undefined||(S.mcp.ok===false&&Date.now()-(S.mcpAt||0)>60000))) setTimeout(mcpLoad,0); }
async function mcpAct(action,extra){
  if(S.mcpBusy) return;
  if(action==="off"&&!S.mcpConfirmOff){ S.mcpConfirmOff=true; return render(); }
  S.mcpConfirmOff=false; S.mcpBusy=action; if(action!=="token") S.mcpToken=null; render();
  try{
    const r=await api("/api/mcp",{action,...(extra||{})},20000);
    S.mcp={...(S.mcp||{}),...r};
    if(r.token) S.mcpToken=r.token;
    toast(r.reply||{on:"已打开，把连接提示词发给你的 AI 即可",off:"已关闭，所有授权已失效",revoke:"已撤销",token:"已生成，只显示这一次"}[action]||"已完成");
  }catch(e){ toast(e.message||"操作没有成功，请稍后再试"); }
  S.mcpBusy=false; render();
}
function mcpCancelOff(){ S.mcpConfirmOff=false; render(); }
const mcpGrants=m=>((m||{}).grants||[]).filter(g=>g.kind!=="pat");
function mcpMenuVal(){
  const m=S.mcp; if(!m) return "";
  if(m.ok===false) return "暂时读不到";
  const n=mcpGrants(m).length;
  return m.enabled?`已开启${n?` · ${n} 个 AI`:""}`:"未开启";
}
/* 顶部状态区：开着时放一个小标记，点了直达这一页；关着不显示 */
function aiAccessPill(){
  if(LIVE) mcpEnsure();
  const m=S.mcp||{};
  return m.enabled&&!m.unavailable?`<button class="health" onclick="S.health=false;S.setTab='access';go('sys')" title="外部 AI 可以只读查你的超级清单，点开管理"><i></i>AI 访问已开启</button>`:"";
}
const mcpCopy=(text,label,said)=>`<div class="cmd"><code>${esc(text)}</code><button class="btn" data-text="${esc(text)}" onclick="copyText(this.dataset.text,'${said}')">${label}</button></div>`;
function accessPage(){
  mcpEnsure();
  const m=S.mcp||{}, on=!!m.enabled, busy=S.mcpBusy, link=m.link||{};
  if(m.unavailable) return setSec("mcp","","",setRow("允许 AI 访问","当前账号服务还没开放这个功能，开放后会在这里出现开关。",""));
  const head=setRow("允许 AI 访问","打开后，ChatGPT、Claude、豆包等 AI 可以只读查你的事项、联系人和会议。数据从这台电脑经服务器转发，服务器不保存；这台电脑要开着。",
    busy==="on"||busy==="off"?`<span class="eng-state busy">${busy==="on"?"正在打开…":"正在关闭…"}</span>`:switchCtl(on,`mcpAct('${on?"off":"on"}')`),
    S.mcpConfirmOff?`<div class="vendor-actions"><span>关闭后立刻断开，已授权的 AI 全部失效，以后要用需重新授权。</span><button class="btn pri" onclick="mcpAct('off')">确认关闭</button><button class="btn" onclick="mcpCancelOff()">取消</button></div>`
      :(m.ok===false&&m.reply?`<p class="hint">${esc(m.reply)}</p>`:m.hint&&!on?`<p class="hint">${esc(m.hint)}</p>`:""));
  if(!on) return setSec("mcp","","",head);
  const state=(m.online||link.connected)?`<span class="eng-state ok">这台电脑已连上</span>`:`<span class="eng-state bad">这台电脑还没连上${link.error?`：${esc(link.error)}`:""}</span>`;
  const prompt=m.prompt?setRow("发给 AI 的连接提示词","复制后发给你的 AI，它会带你登录超级清单并确认授权。","",mcpCopy(m.prompt,"复制","已复制，发给你的 AI 即可")):"";
  const grants=mcpGrants(m), tokens=(m.grants||[]).filter(g=>g.kind==="pat");
  const day=v=>{ const d=new Date(v); return isNaN(d)?String(v||"").slice(0,10):`${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,"0")}-${String(d.getDate()).padStart(2,"0")}`; };   // 服务器给的是带时区的时间，按本地日期显示
  const when=g=>`授权于 ${esc(day(g.created_at))} · ${g.last_used_at?`最近使用 ${esc(ago(g.last_used_at)||day(g.last_used_at))}`:"还没用过"}`;
  const revokeBtn=g=>`<button class="btn" ${busy?"disabled":""} onclick="mcpAct('revoke',{id:'${esc(g.id)}'})">撤销</button>`;
  const list=grants.length?grants.map(g=>setRow(esc(g.label||"AI 客户端"),when(g),revokeBtn(g))).join(""):setRow("还没有 AI 连上","把上面的提示词发给 AI，按它的指引授权后会出现在这里。","");
  const adv=`<details ${S.mcpAdv?"open":""} ontoggle="S.mcpAdv=this.open"><summary class="set-sum">高级</summary><div style="padding:12px 14px">
    ${m.resource?`<p class="hint">远程地址（AI 应用要求填写 MCP 服务器地址时用）</p>${mcpCopy(m.resource,"复制","已复制")}`:""}
    <p class="hint" style="margin-top:12px">个人访问令牌：给不支持网页授权的工具用，填在请求头 Authorization: Bearer 后面。令牌只显示一次，请妥善保管。</p>
    ${S.mcpToken?mcpCopy(S.mcpToken,"复制","已复制，请妥善保管"):""}
    ${tokens.map(g=>setRow(esc(g.label||"个人访问令牌"),when(g),revokeBtn(g))).join("")}
    <div class="vendor-actions"><button class="btn" ${busy?"disabled":""} onclick="mcpAct('token',{label:'个人访问令牌'})">${busy==="token"?"正在生成…":"生成个人访问令牌"}</button></div>
  </div></details>`;
  return setSec("mcp","","",head+setRow("连接状态","",state)+prompt)+setSec("mcp-grants","有效授权","",list)+setSec("mcp-adv","","",adv);
}
function toolPage(st,s){
  const r=s.record||{}, every=r.review_every??5, on=st.sources||{}, manual=st.intake_mode==="manual", fs=r.feishu_ready, any=fs||s.slack||s.jira||wxOn(s)||workOn(s,"wecom")||workOn(s,"dingtalk")||mailOn(s)||tgOn(s);
  // ponytail: 版本只在接入前选；lark-cli 的 --brand 在 config init 时定死，接好后要换得重新接入
  const brand=setRow("版本","公司用海外的 Lark（larksuite.com）就选 Lark。",choiceField({label:"飞书版本",value:st.lark_brand||"feishu",rows:[["feishu","飞书"],["lark","Lark 国际版"]],change:"setSetting('lark_brand',this.value)"}));
  const feishu=!fs?connectRow("feishu","飞书","开完会、私聊和群里别人找你的事、分给你的飞书任务，自动收进来。")+(setupState("feishu").doing?"":brand)
    :(r.feishu_broken?setRow("飞书读取异常",`${esc(r.feishu_broken.why||"原因未知")}（自 ${esc(r.feishu_broken.since||"刚才")} 起）。会议、聊天与飞书任务暂无法同步，重新授权登录即可恢复。`,`<span class="eng-state bad">无法读取</span>${fixBtn("feishu","由小清修复")}`):"")
     +setRow("推送状态","","",pushLine(s))
     +setRow("读会议","开完会从录音文字里找出你的事。",toggle("meeting_watch_enabled",on.meetings))
     +setRow("读聊天","从私聊和群里找出别人找你的事。",toggle("chat_watch_enabled",on.chats))
     +setRow("读飞书任务","分给你的飞书任务同步进来。",toggle("feishu_tasks_enabled",on.tasks));
  const rowsOf={wechat:()=>wechatRows(st,s),feishu:()=>feishu,slack:()=>S.sourceDialog==="slack"?"":slackRow(s),jira:()=>S.sourceDialog==="jira"?"":jiraRow(s)};
  for(const k of DIRECT_SOURCES) rowsOf[k]=()=>S.sourceDialog===k?"":directSourceRows(k,s);   // its form is open in the dialog: one copy of each box
  const rank=id=>srcStatus(id,st,s)[0]?0:srcPending(id,st)?1:2;   // 组内：已接入在前，没接完的其次
  const groups=SRC_GROUPS.map(([title,ids])=>{
    const list=ids.filter(id=>rowsOf[id]||isCtxSrc(id,st)).map((id,i)=>[id,i]).sort((a,b)=>rank(a[0])-rank(b[0])||a[1]-b[1]).map(([id])=>id);
    if(!list.length) return "";
    const conn=list.filter(id=>srcStatus(id,st,s)[0]).length;
    return `<div class="src-group"><div class="src-group-hd"><span>${title}</span><span class="cnt" title="已接入 ${conn} 个，共 ${list.length} 个">${conn}/${list.length}</span></div><div class="src-cards">${list.map(id=>srcCard(id,srcName(id,st),st,s,rowsOf[id]?rowsOf[id]():S.sourceDialog===id?"":contextRows(id,st))).join("")}</div></div>`;
  }).join("");
  const anyCtx=Object.keys(CONTEXT_DESC).some(k=>srcStatus(k,st,s)[0]);
  const cards=[...Object.keys(rowsOf),...Object.keys(CONTEXT_DESC)];   // 来源自己的问题在它那张卡上说（卡变红并展开），不在页顶重复
  return problemRows("tool",["tools","wechat-read",...cards])
   +(manual&&any?`<p class="hint" style="margin:2px 2px 12px">当前已暂停自动接入，以下来源暂不自动同步。</p>`:"")
   +groups
   +(any?setSec("filter","过滤与频率","",filterRow(r)
      +setRow("多久整理一次待办",every?`每 ${every} 分钟把新消息整理成待办；@你或紧急消息会优先处理（22:00 后仅处理紧急消息）。`:`每天 ${esc((r.review_times||[]).join("、"))} 定时把新消息整理成待办；@你或紧急消息会优先处理。`,
        `<div class="chips">${[[5,"5 分钟"],[15,"15 分钟"],[30,"30 分钟"],[60,"1 小时"],[0,"固定时间"]].map(([m,l])=>`<button class="chip ${every===m?"on":""}" onclick="setSetting('chat_review_every_minutes',${m})">${l}</button>`).join("")}</div>`)
      +(()=>{ const sm=r.settle_minutes??3; return setRow("聊完再合并待办",sm?`对方连续发消息时先等 ${sm} 分钟，聊完再合并成一条待办，不会一句拆一条；聊完已解决就不建待办。`:"已关闭：收到新消息就直接整理，不等对方说完。",
        `<div class="chips">${[[0,"关闭"],[2,"2 分钟"],[3,"3 分钟"],[5,"5 分钟"],[10,"10 分钟"]].map(([m,l])=>`<button class="chip ${sm===m?"on":""}" onclick="setSetting('chat_settle_minutes',${m})">${l}</button>`).join("")}</div>`); })())
     :anyCtx?"":`<p class="hint" style="margin:14px 2px 0">暂未接入任何外部工具，可点击上方工具卡片接入，或点击右上角「＋ 新建事项」手动创建。</p>`);
}
const PUSH=[["im.message.receive_v1","你的回复"],["card.action.trigger","卡片按钮"],["task.task.update_user_access_v2","飞书任务"]];
function pushLine(s){
  const p=s.push||{}, state=(ok,text)=>`<span class="eng-state ${ok?"ok":"bad"}">${text}</span>`;
  const meeting=["vc.meeting.participant_meeting_ended_v1","vc.note.generated_v1"].every(k=>p[k]==="live");
  return `<div class="states">${PUSH.map(([k,l])=>state(p[k]==="live",`${l} ${p[k]==="live"?"实时":"未连接"}`)).join("")}${state(true,meeting?"会议 实时":"会议 约 5 分钟发现")}</div>`;
}
function filterRow(r){
  const skipC=r.skip_chats||[], skipW=r.skip_words||[], pick=(r.recent_chats||[]).filter(n=>!skipC.some(w=>n.includes(w))).slice(0,12);
  return setRow("屏蔽与过滤","名称包含以下关键词的群聊仅接收 @你 的消息；消息正文包含以下关键词时自动跳过（精确字面匹配）。适用于所有已接入的聊天工具，每行一项。",`<button class="btn pri" onclick="saveFilters()">保存过滤</button>`,
    `<div style="display:grid;grid-template-columns:1fr 1fr;gap:10px"><div><div class="hint" style="margin:0 0 4px">屏蔽群聊</div><textarea id="skipchats" rows="3" data-draft="skip-chats" placeholder="例：bot-shop&#10;all-member" style="width:100%">${esc(skipC.join("\n"))}</textarea></div>
     <div><div class="hint" style="margin:0 0 4px">忽略关键词</div><textarea id="skipwords" rows="3" data-draft="skip-words" placeholder="例：Issue created&#10;部署通知" style="width:100%">${esc(skipW.join("\n"))}</textarea></div></div>
     ${pick.length?`<div class="chips" style="margin:6px 0 0">${pick.map(n=>`<button class="chip" onclick="addSkipChat(${esc(JSON.stringify(n.replace(/^Slack · /,"")))})">+ ${esc(n)}</button>`).join("")}</div>`:""}
     <div style="margin-top:10px"><div class="hint" style="margin:0 0 4px">客户群：群名包含以下关键词的群，客户提问、没点名谁回答的，也算找你的事——马上建事项，AI 先起草答复给你确认后再由你发；你或同事在群里回了，事项自动关掉</div><textarea id="customerchats" rows="2" data-draft="customer-chats" placeholder="例：CWILL&#10;会员插件沟通群" style="width:100%">${esc((r.customer_chats||[]).join("\n"))}</textarea></div>`);
}
function dataSection(s){
  const r=s.record||{}, mode=r.mode||"feishu";
  const say={feishu:"数据保存在本地，操作即时生效；后台备份至飞书多维表格，可在飞书中查看。",notion:"数据保存在本地，后台同步至 Notion「小清事项」数据库（Notion 端修改将在下次同步时被覆盖）。",device:"数据仅保存在本地，不备份至外部平台，更换设备后无法从外部恢复。"}[mode];
  const form=(S.pickNotion||(mode==="notion"&&!r.notion))?`<div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:4px"><input id="notiontok" data-draft="notiontok" type="password" autocomplete="off" placeholder="Integration Secret（ntn_…）" style="height:28px;padding:3px 8px"><input id="notionpage" data-draft="notionpage" autocomplete="off" placeholder="共享给它的页面链接" style="height:28px;padding:3px 8px;flex:1;min-width:200px" onkeydown="if(event.key==='Enter')notionOn()"><button class="btn pri" onclick="notionOn()">连接 Notion</button></div>
    <div class="hint" style="margin:6px 0 0">在 <a href="https://www.notion.so/profile/integrations" target="_blank" rel="noopener">notion.so/profile/integrations</a> 新建 Internal integration，复制 Secret；再打开一个页面，··· → Connections 加上它，Share → Copy link 粘过来。</div>`:"";
  const stores=Object.entries(STORE_NAME).filter(([k])=>k!=="feishu"||(r.feishu_table??r.feishu_ready)!==false||mode==="feishu");
  return setSec("data","","",
    setRow("存储与同步",`${say}${mode==="notion"&&r.notion_url?` <a href="${esc(r.notion_url)}" target="_blank" rel="noopener">打开 Notion 数据库</a>`:""}`,
      `<div class="chips">${stores.map(([k,l])=>`<button class="chip ${mode===k?"on":""}" onclick="pickStore('${k}')">${brandIcon(k,16)}<span>${l}</span></button>`).join("")}</div>`,form)
    +setRow("备份状态",storeLine(s.store||{},mode),""));
}
function notifyRow(s){
  const st=D.settings||{}, fs=(s.record||{}).feishu_ready;
  return fs?setRow("同步早晚简报至飞书",st.brief_channel==="local"?"已关闭：08:30 早报与 21:00 晚报仅在小清内显示。":"08:30 早报与 21:00 晚报同步推送至飞书，其余提醒仅在小清内显示。",
      `<div class="switch ${st.brief_channel!=="local"?"on":""}" style="margin:0;padding:0;border:0;background:none" role="switch" aria-checked="${st.brief_channel!=="local"}" tabindex="0" onclick="setSetting('brief_channel','${st.brief_channel==="local"?"feishu":"local"}')"><div class="tr"></div></div>`)
    :setRow("通知","所有提醒均仅在小清内显示。","");
}
function copyCindySetup(){
  const text=((D.settings||{}).cindy||{}).setup_text;
  if(!text) return toast("数据加载中，请稍后重试");
  const done=()=>toast("已复制设置内容，在 Cindy 任意会话中粘贴发送即可自动创建定时任务");
  const fallback=()=>{ const t=document.createElement("textarea"); t.value=text; document.body.appendChild(t); t.select();
    try{ document.execCommand("copy"); done(); }catch(e){ toast("复制失败，请手动复制"); } t.remove(); };
  if(navigator.clipboard) navigator.clipboard.writeText(text).then(done,fallback); else fallback();
}
async function checkCindy(){ await load(); const c=(D.settings||{}).cindy||{}; toast(c.ready&&c.same_project?"Cindy 已连通":"Cindy 尚未就绪，请查看下方配置说明"); }
async function testEngine(name){
  if(!LIVE) return toast("演示模式下暂不支持测试");
  if(S.testing?.[name])return;
  S.testing={...(S.testing||{}),[name]:true}; render();
  try{ const r=await api("/api/engine/test",{engine:name},180000); (D.settings.engine_tests ||= {})[name]=r;
    if(r.ok&&D.system?.ai_down)delete D.system.ai_down[name];
    toast(r.ok?`${ENG[name][0]} 已连通，${r.seconds} 秒`:`${ENG[name][0]} 连接失败：${r.error||"无响应"}`); }
  catch(e){ toast(e.name==="AbortError"?"测试超时，请重试":e.message||"测试未完成"); }
  S.testing[name]=false; render();
}
async function saveModel(key,value){
  value=String(value||"").trim(); const name=Object.keys(ENG).find(e=>ENG[e][2]===key);
  if(((D.settings||{}).models||{})[name]===value) return;
  if(key==="worker_model"&&!value) return toast("请填写 GPT 模型名称");
  const known=((((D.settings||{}).model_lists||{})[name]||{}).models||[]).some(m=>m.value===value);
  if(!known) toast(`正在测试「${value||"账号默认"}」…`);
  try{ await api("/api/settings",{[key]:value},180000); (D.settings.models ||= {})[name]=value; S.otherModel=null; toast("模型已切换，将在下一项任务中生效"); load(); }
  catch(e){ toast(e.message||"切换失败"); }
  render();
}
async function pickStore(mode){
  const r=(D.system||{}).record||{};
  if(mode===r.mode) return;
  if(mode==="notion"&&!r.notion){ S.pickNotion=true; return render(); }
  if(mode==="device"&&!(await openConfirm({title:"切换为仅本地存储",body:"切换后，事项将仅保存在本机，不再同步至外部平台。",confirmText:"确认切换",danger:true}))) return;
  try{ await api("/api/store",{mode},60000); S.pickNotion=false; toast("已切换"); load(); }catch(e){ toast(e.message); }
}
async function notionOn(){
  const tok=$("#notiontok"), page=$("#notionpage");
  if(!tok.value.trim()) return tok.focus(); if(!page.value.trim()) return page.focus();
  if(!LIVE) return toast("演示模式下暂不支持连接");
  try{ await api("/api/notion/connect",{token:tok.value.trim(),page:page.value.trim()},60000); tok.value=""; S.pickNotion=false; toast("已连接 Notion，事项开始同步"); load(); }
  catch(e){ toast(e.name==="AbortError"?"连接 Notion 超时，请重试":e.message); }
}
const SLACK_SCOPES="search:read channels:history groups:history im:history mpim:history channels:read groups:read im:read mpim:read users:read";
function addSkipChat(name){ const box=$("#skipchats"); if(!box) return; const have=box.value.split("\n").map(s=>s.trim()).filter(Boolean);
  if(!have.includes(name)) box.value=[...have,name].join("\n"); box.focus(); }
async function saveFilters(){
  const lines=id=>($("#"+id)?.value||"").split("\n").map(s=>s.trim()).filter(Boolean);
  const body={chat_skip_chats:lines("skipchats"), chat_skip_words:lines("skipwords"), chat_customer_chats:lines("customerchats")};
  if(!LIVE) return toast("演示模式下暂不支持保存");
  try{ await api("/api/settings",body); drafts.delete("skip-chats"); drafts.delete("skip-words"); drafts.delete("customer-chats"); toast("过滤规则已保存，下一轮同步生效"); load(); }
  catch(e){ toast("保存失败"); }
}
async function slackOn(){
  const box=$("#slacktok"), tok=box&&box.value.trim(); if(!tok) return box&&box.focus();
  if(!LIVE) return toast("演示模式下暂不支持连接");
  try{ const r=await api("/api/slack/connect",{token:tok},30000); box.value=""; drafts.delete("slack-token"); toast(`已连接 ${r.team||""}`); load(); }
  catch(e){ toast(e.name==="AbortError"?"连接 Slack 超时，请重试":e.message); }
}
async function slackOff(){
  if(!(await openConfirm({title:"断开 Slack 连接",body:"断开后将停止同步消息，已同步的事项不受影响。",confirmText:"断开连接",danger:true}))) return;
  try{ await api("/api/slack/disconnect",{}); S.slackTry=null; toast("已断开"); load(); }catch(e){ toast(e.message); }
}
async function slackTry(){
  S.slackTry={busy:true}; render();
  try{ S.slackTry=await api("/api/slack/try",{hours:24},90000); }
  catch(e){ S.slackTry={error:e.name==="AbortError"?"读取 Slack 超时，请稍后重试":e.message}; }
  render();
}
/* where conversations open and items are picked up: each person's computer has different apps */
function storeLine(t, mode){
  if(!t.local) return "事项：飞书多维表格；对话、交付版本、时间线：本机";
  if(mode==="device") return "仅本地存储，不同步至外部平台";
  const b=t.failed?`<b class="late">${t.failed} 条同步失败</b> <button class="btn" onclick="retryBackup()">重试</button>`
    :t.pending?`另有 ${t.pending} 条正在同步`:`已全部同步${t.ok_at?`（${esc(t.ok_at)}）`:""}`;
  return `本地优先，操作即时生效。${mode==="notion"?"Notion 同步":"飞书多维表格备份"}：${b}`;
}
async function retryBackup(){ try{ await api("/api/backup/retry",{}); toast("已重新排队备份"); }catch(e){ toast("无法连接本地服务"); } load(); }

export {
  ENGINE_NAME, LOCAL_ENGINES, LOCAL_MAIN, SUB_OK, WORK, aiDialog, apiReady, bugClose, bugView,
  closeAiDialog, cloudSeen, engName, fdaBtn, fdaNote, feedbackMailto, handedSay, loadSubs, permCard, permItems, permRow, permRows, setupCard, srcAuto, srcProgress, srcSetup, srcStart,
  mailRows, mainAiCards, providerDialog, roleProvider, runlogPage, sameTaskModel, setRow, setSec,
  aiAccessPill, setupProblems, sourceDialog, srcStatus, subDialog, switchCtl, sysPage, taskModelPicker,
  telegramRows, trialNotice, workRows, wxBlocked, wxOn, wxStale,
};

// Entry points used by inline controls and the native window.
async function setWorkRoot(){   // where projects without a folder of their own get one
  const st=D.settings||{};
  const value=await openPrompt({title:"AI 干活的文件夹",body:"没有关联文件夹的项目，会在这里各建一个固定文件夹（没归项目的放「收件箱」）。留空用默认的「文稿/超级清单」。",
    defaultValue:st.work_root||"",confirmText:"保存"});
  if(value==null) return;
  if(!LIVE){ st.work_root=value; return render(); }
  try{ await api("/api/settings",{work_root:value}); toast("已保存"); }catch(e){ toast(e.message||"保存失败"); }
  await load(); render();
}

export const settingsActions = {
  setWorkRoot,
  contextAction,
  addCodexApi, addSkipChat, bugClose, bugHandIn, bugOp, bugOpen, bugSave, checkCindy, checkModels,
  checkUpdate, choice, chooseTaskModel, closeAiDialog, copyCindySetup, copyText, fdaCheck, fdaGo, permCheck, permGo, permQuiet, permSwitch, srcAuto, srcFill, srcHide, srcOff, srcStart,
  feedbackMailto, fetchProviderModels, fixTab, jiraOff, jiraOn, jiraOther, jiraProjects, jiraSync,
  jiraTitle, loadUsage, mailAdd, mailApi, mailOauth, mailOauthStop, mailPick, mailProbe,
  mailRemove, mailTest, mcpAct, mcpCancelOff, mcpLoad, notionOn, openFix, openSub, pickApiModel, pickStore, providerAction, providerEdit,
  providerInput, providerPick, providerSave, queueModelLookup, refreshSubs, retryBackup,
  retryTaskPlan, runlogScroll, saveApi, saveFilters, saveGeminiKey, saveModel, saveTaskModel,
  saveUsagePrice, saveWakeUrl, setSyncInterval, setupAsk, slackApprovalsOff, slackApprovalsOn,
  slackOff, slackOn, slackTry, sourceDialog, subAccount, subLogin, testEngine, tgApi, tgRemove,
  tgSave, tgTest, toggle, toggleSrc, updateNow, useMainAi, wechatCheck, workCheck, workConnect,
  wxFindContacts, wxRenew, wxWatchAdd, wxWatchRemove,
};
