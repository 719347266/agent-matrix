import { choiceField } from "./choice.js";
import {
  XB_CHAT, XB_HOME, itemSaid, itemXbOpen, loadChat, loadProjectFolder, xbForItem, xbNew, xbReq, xbSend, xbSwitch,
} from "./chat.js";
import {
  $, D, DEMO_N, DEMO_STEPS, LIVE, S, TODAY, addOpen, ago, announce, api, byN, clock, commands,
  drafts, esc, inlineForm, itemDates, live, load, openConfirm, pendingFor, rowDate, submitCommand,
  toast,
} from "./core.js";
import {
  chatDone, linkLabel, mdLite, openItem, sourceAttribution, viewPlan,
} from "./detail.js";
import {
  brandFace, demoWork, go, render,
} from "./frame.js";
import {
  laterList,
} from "./memory.js";
import {
  brandIcon, obHasSource, progressBoard, setupBusy, setupSteps,
} from "./onboarding.js";
import {
  SUB_OK, engName, loadSubs, runlogPage, setRow, setSec, setupProblems, switchCtl,
} from "./settings.js";

/* ---------- 术语：全软件只用这一套。状态是名词（待 / 已开头），按钮是动词开头，一个动作一个名字。
   新地方要用就从这里取，不另起说法（tests/test_client.cjs 守着） ---------- */
const TERM={
  status:{assign:"待分配",todo:"未开始",doing:"进行中",reply:"待答复",blocked:"已挂起",review:"待验收",done:"已完成",cancel:"已取消",handed:"交给你接着聊"},
  owner:{"我":"我负责","AI":"AI 负责","别人":"他人负责"},
  sec:{mine:"待我处理",assign:"待分配",maybe:"疑似已完成",me:"我负责",ai:"AI 负责",other:"他人负责",remind:"提醒",closed:"AI 已关闭"},
  act:{me:"我来做",ai:"交给 AI",prep:"小清跟进",done:"完成",cancel:"取消",restore:"恢复",approve:"通过",drop:"取消事项",focus:"让 AI 再改",answer:"答复…",
       cont:"不用等，继续",block:"等待某件事…",unblock:"继续执行",first:"优先处理",date:"修改截止日…",notdone:"未完成",evidence:"查看依据",
       allMe:"全部我来做",allAi:"全部交给 AI",allCancel:"全部取消",outlineOk:"按提纲写",outlineEdit:"修改提纲…",planOk:"开始执行",planEdit:"修改计划…",usable:"通过",elsewhere:"我已自行完成",
       chatDone:"聊完了，接着做",tell:"直接告诉 AI…"},
  mode:{fast:"快速",auto:"平衡",careful:"仔细"},
  health:{ok:"运行正常",errors:n=>`异常 ${n} 项`,you:n=>`待处理 ${n} 项`,down:{quota:"额度已耗尽",rate:"请求受限",login:"未登录",key:"Key 失效",balance:"余额不足"}},
};
const SUB_STATE={"没装":"未安装","没登录":"未登录","用不了":"不可用","不清楚":"待确认"};
const subStateText = s => SUB_STATE[s] || s || "";
const whoText = i => TERM.owner[i.who]||"";
const cur = () => LIVE ? (D.worker && D.worker.current) : (S.working ? {n:DEMO_N, step:DEMO_STEPS[S.step], minutes:2+S.step*3} : null);
const doingList = () => LIVE ? ((D.worker && D.worker.doing) || []).filter(d => d.kind === "item" && d.n) : (cur() ? [cur()] : []);
const jobOf = i => doingList().find(d => d.n === i.n);
const isWorking = i => !["完成","取消","待确认"].includes(i.status) && !!jobOf(i);
const stepIndex = c => { const m=String(c&&c.step||"").match(/(\d)\s*\/\s*4/); return m ? Math.min(4,+m[1]) : 1; };
const parked = i => i.status==="卡住" && i.progress==="本人挂起";   // the owner set it by hand (reply.PARKED)
const handedOver = i => i.status==="卡住" && i.progress==="交给你接着聊";   // the AI did its part; the owner talks it through (itemwork.HANDED)
const blockedAI = i => i.who==="AI" && i.status==="卡住" && !parked(i) && !handedOver(i);
/* parked by the owner, and someone else (Jira, a colleague) said something after it was parked and after the owner last
   spoke: the status stays, the item says 「对方已回复」 until the owner answers, goes on, or says to keep waiting */
const heardBack = i => {
  if(!parked(i)) return null;
  const th=(D.threads||{})[i.n]||[]; let other=-1, mine=-1;   // parking it is the owner's own line too (挂起：…)
  th.forEach((m,k)=>{ if(m.from==="me") mine=k; else if(!["ai","system"].includes(m.from)) other=k; });
  return other>mine?th[other]:null;
};
const planWaits = i => !!(i.plan&&i.plan.state==="waiting") && !["完成","取消","待确认"].includes(i.status);
const needsYou = i => live(i) && (blockedAI(i) || handedOver(i) || !!heardBack(i) || planWaits(i) || (i.status==="待验收"&&!isWorking(i)) || (i.status==="待确认"&&i.who!=="别人"));
function addDays(d,k){ const x=new Date(d); x.setDate(x.getDate()+k); return x.toISOString().slice(0,10); }

/* ---------- what is new: unread inbox messages, per item ---------- */
const unreadCount = () => (D?.inbox||[]).filter(m=>!m.read).length;
function unreadOf(n){ return (D.inbox||[]).filter(m=>!m.read&&(m.refs&&m.refs.length?m.refs:[m.n]).includes(n)); }
function markItemRead(n){
  const ids=unreadOf(n).map(m=>m.id); if(!ids.length) return;
  for(const m of D.inbox) if(ids.includes(m.id)) m.read=true;
  if(LIVE) api("/api/read",{ids}).catch(()=>{});
  announce();
}
const KIND={date:["客户日子","amber"],dates:["记下日子",""],plan:["小清的计划","amber"],done:["交付","amber"],blocked:[TERM.status.reply,"red"],new:["新事项","violet"],updated:["背景更新","blue"],pending:["到期提醒","amber"],waited:["在等的事","blue"],recall:["相关讨论","blue"],
  brief:["简报",""],prep:["会前准备",""],weekly:["周报",""],system:["系统",""]};
function kindOf(m){ return KIND[m.kind]||["消息",""]; }
function eventTitle(m){ const i=m.kind!=="waited"&&(m.refs||[]).length===1&&byN(m.refs[0]); return i?`#${i.n} ${i.title}`:String(m.title||""); }

/* ---------- status of one item ---------- */
function statusOf(i){
  const T=TERM.status;
  if(isWorking(i)) return [T.doing,"blue",true]; if(handedOver(i)) return [T.handed,"violet"]; if(blockedAI(i)) return [T.reply,"red"];
  if(i.status==="待验收") return [T.review,"amber"]; if(i.status==="待确认") return [T.assign,"violet"];
  if(i.status==="完成") return [T.done,"green"]; if(i.status==="取消") return [T.cancel,""]; if(heardBack(i)) return [T.blocked+" · 对方已回复","red"]; if(i.status==="卡住") return [T.blocked,"red"];
  if(i.status==="进行中") return [T.doing,""]; return [T.todo,""];
}
const pill = i => { const [l,c,livePulse]=statusOf(i); return `<span class="pill ${c}">${livePulse?'<span class="live"></span>':""}${l}</span>`; };
const avatar = i => `<span class="who ${i.who==="AI"?"ai":i.who==="我"?"me":""}" title="${whoText(i)}">${i.who==="AI"?"AI":i.who==="我"?"我":"他"}</span>`;

/* ---------- actions ---------- */
const CMD={usable:n=>`${n} 过`,elsewhere:n=>`${n} 完成`,restore:n=>`${n} 恢复`,approve:n=>`${n} 过`,reject:(n,t)=>`${n} 退 ${t}`,revise:(n,t)=>`${n} 改 ${t}`,add:(n,t)=>`${n} + ${t}`,me:n=>`${n} 我来`,ai:n=>`${n} AI做`,prep:n=>`${n} AI备`,cancel:n=>`${n} 不做`,
  done:n=>`${n} 完成`,link:(n,t)=>`${n} 交付链接 ${t}`,date:(n,t)=>`${n} ${t}`,first:n=>`${n} 先做`,cont:n=>`${n} 继续`,block:(n,t)=>`${n} 卡住 ${t}`,answer:(n,t)=>`${n} + ${t}`,
  rename:(n,t)=>`${n} 改名：${t}`,describe:(n,t)=>`${n} 说明：${String(t).replace(/\s*\n\s*/g," ")}`,undate:n=>`${n} 截止未定`,delegate:(n,t)=>`${n} 给 ${t}`};
/* The next AI actions are shared with inbox cards; lists add permanent completion/cancel controls. */
function rowButtons(i){ return stepButtons(i); }   // state-specific AI actions
/* Completion/cancel never depend on AI progress. Existing command submission handles all writes. */
function listButtons(i){ return isOpen(i)?[...rowButtons(i),...(hinted(i)?[[TERM.act.notdone,"not_done",""]]:[]),["取消","cancel",""]]:[[TERM.act.restore,"restore",""]]; }
/* Lists always offer 完成 / 取消; up to two AI decisions precede them.
   The completion circle and detail actions retain the same command path. */
const DONE_LIKE=new Set(["done","approve","usable","elsewhere"]);
function stepButtons(i){
  const A=TERM.act;
  if(["完成","取消"].includes(i.status)) return [];
  if(blockedAI(i)&&waitsOutline(i)) return [[A.outlineOk,"cont","pri"],[A.outlineEdit,"answer","","说明提纲修改意见"]];
  if(planWaits(i)) return [["查看计划","view_plan","pri"]];   // 开始执行 / 修改计划 sit under the plan itself: it is read before it is approved
  if(handedOver(i)) return [[A.chatDone,"chat_done",""],[A.tell,"answer","","说接下来怎么做，AI 照这个接着做完"]];   // 「在 X 中接着聊」 is its own button (chatOnBtn)
  if(blockedAI(i)) return [[A.answer,"answer","pri","请输入答复内容"],[A.cont,"cont",""]];
  if(isWorking(i)) return [];
  if(i.status==="待验收") return [[i.plan&&i.plan.state!=="skipped"?A.usable:A.approve,i.plan&&i.plan.state!=="skipped"?"usable":"approve","pri"],[A.focus,"focus",""]];
  if(i.status==="待确认") return [[A.ai,"ai","pri"],[A.me,"me",""]];
  if(i.status==="卡住") return [[A.unblock,"cont","pri"]];
  return [];
}
function baseButtons(i){   // what the 「⋯」 holds; a closed item only comes back
  const A=TERM.act;
  if(["完成","取消"].includes(i.status)) return [[A.restore,"restore",""]];
  return [...(i.status==="卡住"?[]:[[A.block,"block","","填写要等的事，例如：等客户回复报价"]]),[A.drop,"cancel",""]];
}
function detailButtons(i){ return [...stepButtons(i),...baseButtons(i)]; }
/* 圆圈：点一下完成（可撤销）；已结束的点一下恢复 */
async function quickDone(n){
  const i=byN(n); if(!i) return;
  if(["完成","取消"].includes(i.status)) return apply(n,"restore");
  await apply(n,"done");
  if(LIVE&&byN(n)?.status==="完成"&&!pendingFor(n)) toast(`#${n} 已完成`,"撤销",()=>submitCommand({kind:"cmd",text:CMD.restore(n)},[n]));
}
function doneCircle(i){
  const shut=["完成","取消"].includes(i.status);
  return `<button class="ck-hit${shut?" shut":""}" ${pendingFor(i.n)?"disabled":""} title="${shut?"恢复":"完成"}" aria-label="${shut?"恢复":"完成"} #${i.n}" onclick="event.stopPropagation();quickDone(${i.n})">${statusGlyph(i)}<span class="ck-tick" aria-hidden="true"><svg viewBox="0 0 16 16"><circle cx="8" cy="8" r="6"/><path d="M5.3 8.2l1.8 1.8 3.6-3.8"/></svg></span></button>`;
}
const waitsOutline = i => !!(i.work&&i.work.waiting_outline);
/* ---------- 执行策略：三个维度组合（开工 / 撰写前 / 完成后）；快速、平衡、仔细为预设方案，其余为「自定义」 ---------- */
const WS=[
  ["start","开工","新进入的事项，AI 是否自动评估并开始执行",[["auto","自动开工","AI 评估可独立完成的事项直接开始执行"],["ask","确认后开工","AI 评估完成后，等你点击「交给 AI」再开始"],["none","手动分配","AI 不自动评估新事项，仅处理你指定交给它的事项"]]],
  ["outline","撰写前","先调研并输出提纲，确认后再撰写正文",[["never","不生成提纲","直接撰写正文"],["new","新类型先出提纲","需求文档、方案、调研报告等尚未形成稳定规范的类型，先输出提纲"],["always","每项均先出提纲","每项任务均先输出提纲"]]],
  ["review","完成后","交付前的自查与复核方式",[["list","按清单自查","对照该类交付物的检查清单自查"],["new","新类型加审一轮","尚未形成稳定规范的类型，交付前额外进行一轮复核"],["always","每项加审一轮","每项任务交付前均额外进行一轮复核"]]]];
const WS_PRESETS={fast:{start:"auto",outline:"never",review:"list"},auto:{start:"auto",outline:"new",review:"new"},careful:{start:"ask",outline:"always",review:"always"}};
const WS_LEAD={fast:"常规轻任务，追求效率",auto:"日常通用场景",careful:"重要事项或初期磨合"};
const modeName = k => TERM.mode[k]||"自定义";
const wsOpt = (dim,v) => { const d=WS.find(x=>x[0]===dim); const o=d&&d[3].find(x=>x[0]===v); return o?o[1]:""; };
const wsText = st => WS.map(([k])=>wsOpt(k,st[k])).join(" · ");
function wsNow(){ const st={...WS_PRESETS.auto,...((D.settings||{}).work_style||{})}; const preset=Object.keys(WS_PRESETS).find(k=>WS.every(([d])=>WS_PRESETS[k][d]===st[d]))||"custom"; return {...st,preset}; }
/* 事项页：一排按钮切换执行策略，右侧展示当前组合，点击前往设置细调 */
function wsSwitch(){
  const st=wsNow(), keys=[...Object.keys(WS_PRESETS),...(st.preset==="custom"?["custom"]:[])];
  return `<div class="ws">${isDev()?`<button class="pill red ws-dev" onclick="openWorkSettings()" title="AI 执行对外操作前暂停等待批准">开发模式</button>`:""}<span class="ws-k">AI 执行</span><div class="seg ws-seg" role="radiogroup" aria-label="执行策略">${keys.map(k=>`<button class="${st.preset===k?"on":""}" role="radio" aria-checked="${st.preset===k}" title="${esc(k==="custom"?wsText(st):wsText(WS_PRESETS[k]))}" ${k==="custom"?`onclick="openWorkSettings()"`:`onclick="setGlobalMode('${k}')"`}>${modeName(k)}</button>`).join("")}</div>
    <button class="ws-sum" onclick="openWorkSettings()" title="前往设置逐项调整">${esc(wsText(st))}<span class="chev">›</span></button></div>`;
}
function openWorkSettings(){ S.setTab="work"; go("sys"); }
/* 设置 → AI 执行：普通模式 / 开发模式；开工、撰写前、完成后；暂停 */
const DEV_MODES=[["risky","仅拦截对外操作","git push、合并 PR、发布部署、连接远程服务器或数据库等影响本机以外的操作前暂停等待批准；本机修改代码或文件无需确认"],
  ["every","每步操作均需确认","AI 每次执行命令、写入文件或访问网络前均需你批准（读取当前事项目录内文件除外）"]];
const isDev = () => ["risky","every"].includes((D.settings||{}).dev_mode);
function workPage(){
  const st=wsNow(), s=D.settings||{}, dev=isDev(), paused=s.prework_enabled===false;
  const modeCard=(k,title,lead,lines)=>`<button class="ws-card ${(k==="dev")===dev?"on":""}" aria-pressed="${(k==="dev")===dev}" onclick="setDevMode(${k==="dev"?"'risky'":"'off'"})"><b>${title}</b><span class="lead">${lead}</span>${lines.map(l=>`<span class="ln">${l}</span>`).join("")}</button>`;
  const modes=`<div class="ws-cards two">${modeCard("normal","普通模式","文档撰写、材料整理与消息草拟",["AI 自动执行命令与文件读写，无需逐步确认","按下方「开工 / 撰写前 / 完成后」策略执行"])}
    ${modeCard("dev","开发模式","代码修改、版本发布与线上操作",["对外操作前自动暂停，等待你在小清中批准","仅对Claude 生效"])}</div>`;
  const card=k=>{ const p=WS_PRESETS[k]; return `<button class="ws-card ${st.preset===k?"on":""}" aria-pressed="${st.preset===k}" onclick="setGlobalMode('${k}')"><b>${modeName(k)}</b><span class="lead">${WS_LEAD[k]}</span>${WS.map(([d,l])=>`<span class="ln"><em>${l}</em>${wsOpt(d,p[d])}</span>`).join("")}</button>`; };
  const custom=st.preset==="custom"?`<div class="ws-card on custom"><b>自定义</b><span class="lead">当前自定义组合</span>${WS.map(([d,l])=>`<span class="ln"><em>${l}</em>${wsOpt(d,st[d])}</span>`).join("")}</div>`:"";
  const dim=([d,label,what,opts])=>`<div class="ws-dim"><div class="ws-dh"><b>${label}</b><span>${what}</span></div><div class="ws-opts">${opts.map(([v,l,desc])=>`<button class="ws-opt ${st[d]===v?"on":""}" aria-pressed="${st[d]===v}" onclick="setStyle('${d}','${v}')"><b>${l}</b><span>${desc}</span></button>`).join("")}</div></div>`;
  const [start,...docs]=WS;
  const devPart=`<div class="ws-dim"><div class="ws-dh"><b>操作审批</b><span>设置 AI 在哪些步骤前暂停，等待你在小清或移动端批准</span></div><div class="ws-opts">${DEV_MODES.map(([v,l,desc])=>`<button class="ws-opt ${s.dev_mode===v?"on":""}" aria-pressed="${s.dev_mode===v}" onclick="setDevMode('${v}')"><b>${l}</b><span>${desc}</span></button>`).join("")}</div>
      ${s.engine&&s.engine!=="claude"?`<p class="hint" style="margin:8px 2px 0;color:var(--red)">当前执行引擎非Claude：开发模式下交给 AI 的事项将暂缓执行。请前往「AI 引擎」将执行引擎切换为Claude。</p>`:""}
      <p class="hint" style="margin:8px 2px 0">支持移动端审批：在「数据接入」中绑定 Slack 后，待批准操作将通过私信推送。</p></div>`;
  const body=dev
    ?`<div class="set-sec"><div class="sec-h">开发模式</div><div class="ws-panel">${devPart}${dim(start)}</div>
       <details class="more-set"><summary>文档撰写策略（提纲、复核）：${esc(docs.map(([d])=>wsOpt(d,st[d])).join(" · "))}</summary><div class="ws-panel">${docs.map(dim).join("")}</div></details></div>`
    :`<div class="set-sec"><div class="sec-h">预设方案</div><div class="ws-cards">${Object.keys(WS_PRESETS).map(card).join("")}${custom}</div></div>
      <div class="set-sec"><div class="sec-h">自定义配置<span class="aside">修改任意一项即切换为「自定义」</span></div><div class="ws-panel">${WS.map(dim).join("")}</div></div>`;
  return `<div class="set-sec"><div class="sec-h">运行模式</div>${modes}</div>${intakePart()}${body}
    <div class="set-sec"><div class="list">${setRow("暂停 AI 执行",paused?"已暂停：交给 AI 的事项暂缓开工，保留在队列中。":"交给 AI 的事项将自动开始执行，完成后提交验收。",switchCtl(paused,`setSetting('prework_enabled',${paused})`))}</div></div>
    <p class="hint" style="margin:10px 2px 0">手动点击「交给 AI」的事项将直接开工；会议中提及的事项仅由 AI 提供建议，确认后才执行。单个事项可在详情页「更多」中单独调整策略。涉及删除数据、对外发送消息或付款等高风险操作，AI 仅准备材料，不自动执行。</p>`;
}
/* 自动接入规则：按来源分别配置 */
const INTAKE=[
  ["tasks","指派给我的任务","飞书任务、Jira 中指派给你的任务",[["all","自动接入","指派给你即接入，由 AI 按「开工」策略评估执行"],["accepted","确认后接入","先进入「待分配」，点击「我负责」或「交给 AI」后接入"]]],
  ["chats","聊天消息","飞书、Slack、微信中他人委托的事项",[["all","自动接入","识别到委托事项后直接接入"],["accepted","确认后接入","仅接入你已明确应承的事项；未回复的私聊暂存「待分配」"]]],
  ["meetings","会议纪要","会议中指派给你的事项",[["all","自动接入","会议中分配给你的事项直接接入"],["accepted","确认后接入","会议中分配的事项暂存「待分配」"]]]];
const SOURCE_ON={tasks:"tasks",chats:"chats",meetings:"meetings"};
function intakePart(){
  const s=D.settings||{}, cur=s.intake||{}, on=s.sources||{}, off=s.intake_mode==="manual";
  const row=([k,label,what,opts])=>{ const reading=on[SOURCE_ON[k]]!==false, v=cur[k]||s.intake_mode||"all";
    return `<div class="ws-dim ${off?"dim":""}"><div class="ws-dh"><b>${label}</b><span>${what}${reading?"":`。当前未开启读取，请前往<a href="#" onclick="S.setTab='tool';render();return false">「数据接入」</a>开启`}</span></div>
      <div class="ws-opts two">${opts.map(([o,l,desc])=>`<button class="ws-opt ${!off&&v===o?"on":""}" aria-pressed="${!off&&v===o}" ${off?"disabled":""} onclick="setIntake('${k}','${o}')"><b>${l}</b><span>${desc}</span></button>`).join("")}</div></div>`; };
  return `<div class="set-sec"><div class="sec-h">自动接入规则<span class="aside">接入后的执行方式取决于下方「开工」策略</span></div><div class="ws-panel">${INTAKE.map(row).join("")}</div>
    <div class="list" style="margin-top:8px">${setRow("暂停自动接入",off?"已暂停：仅保留你手动新建的事项。":"按上方规则自动接入外部来源的事项。",switchCtl(off,`setSetting('intake_mode','${off?"accepted":"manual"}')`))}</div></div>`;
}
async function setIntake(src,v){
  D.settings={...(D.settings||{}),intake:{...((D.settings||{}).intake||{}),[src]:v}}; render();
  if(!LIVE) return toast("已保存（演示模式）");
  try{ const r=await api("/api/settings",{["intake_"+src]:v}), n=(r.taken||[]).length;
    toast(n?`已接入 ${n} 项待确认任务${wsNow().start==="none"?"，均归入「我负责」":"，AI 正在评估处理方式"}`:"已保存"); }
  catch(e){ toast("保存失败，无法连接本地服务"); }
  load();
}
async function setDevMode(v){
  D.settings={...(D.settings||{}),dev_mode:v}; render();
  if(!LIVE) return;
  try{ await api("/api/settings",{dev_mode:v}); toast(v==="off"?"已切换为普通模式":`已开启开发模式：${(DEV_MODES.find(x=>x[0]===v)||[])[1]||""}`); }catch(e){ toast(e.message||"保存失败"); }
  load();
}
async function setStyle(dim,v){
  D.settings={...(D.settings||{}),work_style:{...wsNow(),[dim]:v}}; render();
  if(!LIVE) return;
  try{ const r=await api("/api/workstyle",{[dim]:v}); toast(`${WS.find(x=>x[0]===dim)[1]}：${wsOpt(dim,v)}`); load(); }
  catch(e){ toast(e.message||"保存失败"); load(); }
}
async function setWorkMode(mode,rid){
  if(rid){ const it=D.items.find(x=>x.rid===rid); if(it) it.work={...(it.work||{}),own_mode:mode,mode:mode||wsNow().preset}; }
  else D.settings={...(D.settings||{}),work_mode:mode,work_style:{...WS_PRESETS[mode]}};
  render();
  if(!LIVE) return;
  try{ await api("/api/workmode",{mode,...(rid?{rid}:{})}); toast(rid?(mode?`当前事项已设为「${modeName(mode)}」：${wsText(WS_PRESETS[mode])}`:"当前事项已改为跟随全局策略"):`全局策略已更新为「${modeName(mode)}」（${wsText(WS_PRESETS[mode])}）`); load(); }
  catch(e){ toast(e.message||"保存失败"); load(); }
}
const setGlobalMode = m => setWorkMode(m,null);
/* 单事项策略：跟随全局，或单独指定预设方案 */
function itemModeSeg(i){
  const own=(i.work||{}).own_mode||"", st=own?WS_PRESETS[own]:wsNow();
  return `<div class="seg ws-seg" role="radiogroup" aria-label="当前事项执行策略">${[["","跟随全局"],...Object.keys(WS_PRESETS).map(k=>[k,modeName(k)])].map(([k,l])=>`<button class="${own===k?"on":""}" role="radio" aria-checked="${own===k}" onclick="event.stopPropagation();setWorkMode('${k}',byN(${i.n}).rid)">${l}</button>`).join("")}</div><span class="hint" style="margin:0">${esc(wsText(st))}</span>`;
}
function btn(i,[label,k,cls,ph]){ return `<button data-n="${i.n}" ${pendingFor(i.n)?"disabled aria-busy=\"true\"":""} class="btn ${cls||""}" onclick="event.stopPropagation();act(${i.n},'${k}',${ph?`'${ph}'`:"null"},this)">${label}</button>`; }
function act(n,k,ph,el){
  if(k==="view_plan") return viewPlan(n);
  if(k==="log_view"){ S.logView=n; return render(); }
  if(k==="related_docs"){ S.relView=n; return render(); }
  if(k==="focus"){ const it=byN(n); if(it&&it.plan&&it.status==="待验收") planFeedback(n,"revise"); if(S.view==="xiaobo"&&el?.closest?.(".delivery-review")){
      if(S.xbWork||XB_CHAT.conv?.item!==it?.rid) return itemXbOpen(n);
    }else if(S.item!==n) openItem(n);
    render(); setTimeout(()=>$("#xbbox")?.focus(),30); return; }
  if(pendingFor(n))return;
  if(k==="done") return quickDone(n);
  if(k==="not_done") return notDone(n);
  if(ph){ S.inline={n,k,ph,at:el?.closest?.("[data-msg]")?.dataset?.msg??null};render();$("#inline-"+n)?.focus();return; }
  apply(n,k,null);
}
function say(n, from, kind, text){ (D.threads[n] ||= []).push({at:TODAY.slice(5)+" "+clock(), from, kind, text, driver: from==="ai"?"Codex":""}); }
const actWords=(k,arg)=>({rename:"标题改为："+arg,describe:"说明改为："+arg,undate:"清除截止日",delegate:"交给 "+arg,usable:"直接采用",elsewhere:"已自行处理",restore:"恢复",approve:"验收通过",reject:"退回："+arg,revise:"修改："+arg,add:"补充："+arg,answer:arg,me:"我负责",ai:"交给 AI",cancel:"取消",done:"标为完成",date:"截止日调整为 "+arg,link:"交付链接更新为 "+arg,first:"优先处理",cont:"按现有资料继续",block:"挂起等待："+arg})[k]||"";
const XB_KICK={};   // n → when the owner just acted on it: said at once, until the worker's own state shows (at most 3 min)
const xbKick=n=>{ XB_KICK[n]={at:Date.now(),plan:(byN(n)?.plan||{}).revision}; };
const xbKicked=i=>{ const k=LIVE&&XB_KICK[i.n]; return !!k&&Date.now()-k.at<180000&&!(planWaits(i)&&i.plan.revision!==k.plan); };   // a new plan waiting is the real state too
function itemSaidSync(n){
  const i=byN(n), go=()=>{ if(i?.rid&&(XB_CHAT.item===i.rid||S.view==="xiaobo"&&(XB_CHAT.conv||{}).item===i.rid)) loadChat(); };
  go(); setTimeout(go,2000);   // ponytail: once now, once after the command settles; the 15 s page refresh covers the rest
  // Pending commands already use the fast state poll. Chat refreshes do not need another full state fetch.
}
async function apply(n,k,arg){
  if(k==="plan_ok") return approvePlan(n);
  if(k==="answer"&&byN(n)&&handedOver(byN(n))) return chatDone(n,arg);   // handed to the owner: what they say is the hand-back
  if(k==="chat_done") return chatDone(n);
  if(k==="usable"||k==="elsewhere") planFeedback(n,k);   // what the owner said about it: 小清's score; then the action itself
  if(LIVE){
    if(pendingFor(n))return toast("这件事的上一条操作仍在处理，请稍后再试");
    const body=k==="answer"||k==="add"?{kind:"say",n,text:arg}:{kind:"cmd",text:CMD[k](n,arg)};
    itemSaid(n,actWords(k,arg));
    if(["add","answer","revise","reject","cont","ai","first"].includes(k)) xbKick(n);
    await submitCommand(body,[n]);
    itemSaidSync(n);
    if(k==="cancel"&&byN(n)?.status==="取消"&&!pendingFor(n))
      toast(`#${n} 已取消`,"撤销",()=>submitCommand({kind:"cmd",text:CMD.restore(n)},[n]));
    return;
  }
  const i=byN(n);
  const words=actWords(k,arg);
  say(n,"me","feedback",words);
  if(k==="restore"){ i.status="待确认"; i.finished=null; i.blocker=null; if(D.judgments) delete D.judgments[n]; }
  if(["cancel","done","approve"].includes(k) && n===DEMO_N){ S.working=false; clearInterval(demoWork.h); }
  if(["approve","done","usable","elsewhere"].includes(k)) { i.status="完成"; i.finished=TODAY; }
  if(k==="block"){ i.status="卡住"; i.blocker=arg; i.progress="本人挂起"; }
  const unblock=k==="cont"&&i.status==="卡住"&&(i.who!=="AI"||parked(i));
  if(unblock){ i.status=i.who==="AI"?"待确认":"未开始"; i.blocker=null; i.progress=""; }
  if(!unblock&&["reject","revise","add","answer","cont"].includes(k)){ i.status="进行中"; if(k==="revise") i.who="AI"; i.blocker=null; setTimeout(()=>{ say(n,"ai","say", k==="revise"||k==="reject"?"收到，将在上一版基础上修改并输出新版本。":"收到，继续推进当前事项。"); render(); }, 900); }
  if(k==="me"){ i.who="我"; if(["待确认","卡住"].includes(i.status)) i.status="未开始"; }
  if(k==="ai"){ i.who="AI"; if(i.status==="待确认") i.status="未开始"; }
  if(k==="cancel") i.status="取消";
  if(k==="date") i.due_note=arg;
  if(k==="rename") i.title=arg;
  if(k==="describe") i.next=arg;
  if(k==="undate") i.due=null;
  if(k==="delegate"){ i.who="别人"; i.owner_name=arg; }
  if(k==="link") i.url=arg;
  toast("操作已模拟生效（演示模式，不影响真实数据）");
  render();
}

function planFeedback(n,verdict){
  const i=byN(n); if(!i||!LIVE) return;
  api("/api/plan",{rid:i.rid,op:"feedback",verdict}).catch(()=>{});
}
async function approvePlan(n,choice=null){
  const i=byN(n); if(!i||!i.plan) return;
  if(!LIVE){S.detailInfo=null;i.plan={...i.plan,state:"ok"};render();return toast("已确认计划（演示模式）");}
  itemSaid(n,choice?`照小清的计划做，方向选：${choice}`:"照小清的计划做"); xbKick(n);
  try{ await api("/api/plan",{rid:i.rid,op:"approve",revision:i.plan.revision,...(choice?{choice}:{})}); if(S.detailInfo?.n===n&&S.detailInfo.key==="ai") S.detailInfo=null; toast("已确认计划，AI 将按计划开始执行"); itemSaidSync(n); }
  catch(e){ toast(e.message||"操作失败，请刷新重试");itemSaidSync(n);openItem(n);S.tab="plan";render(); }
  load();
}
/* ---------- rows ---------- */
function statusGlyph(i){
  if(blockedAI(i)||i.status==="卡住") return `<span class="st-glyph" title="等待处理"><svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="5.6" fill="none" stroke="var(--red-dot)" stroke-width="1.5"/><path d="M8 5.2v3.3M8 10.7h.01" stroke="var(--red-dot)" stroke-width="1.6" stroke-linecap="round"/></svg></span>`;
  if(isWorking(i)){ const pct=Math.max(20,Math.min(95,stepIndex(jobOf(i))*25)), dash=31.4, off=(dash*(1-pct/100)).toFixed(1);
    return `<span class="st-glyph" title="处理中"><svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="5.6" fill="none" stroke="var(--brand-soft)" stroke-width="1.6"/><circle cx="8" cy="8" r="5" fill="none" stroke="var(--brand)" stroke-width="1.7" stroke-linecap="round" stroke-dasharray="${dash}" stroke-dashoffset="${off}" transform="rotate(-90 8 8)"/></svg></span>`; }
  if(i.status==="待验收") return `<span class="st-glyph" title="待验收"><svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="5.6" fill="none" stroke="var(--amber-dot)" stroke-width="1.5"/><path d="M8 2.9A5.1 5.1 0 0 1 8 13.1Z" fill="var(--amber-dot)"/></svg></span>`;
  if(i.status==="完成") return `<span class="st-glyph" title="已完成"><svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="6" fill="var(--green-dot)"/><path d="M5.3 8.2l1.8 1.8 3.6-3.8" fill="none" stroke="#fff" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg></span>`;
  if(i.status==="取消") return `<span class="st-glyph" title="已取消"><svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="5.6" fill="none" stroke="var(--ink3)" stroke-width="1.4" opacity=".55"/><path d="M5.4 10.6L10.6 5.4" stroke="var(--ink3)" stroke-width="1.4" stroke-linecap="round" opacity=".55"/></svg></span>`;
  if(i.status==="待确认") return `<span class="st-glyph" title="待分配"><svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="5.6" fill="none" stroke="var(--ink3)" stroke-width="1.45" stroke-dasharray="2.4 2.1" opacity=".78"/></svg></span>`;
  if(i.status==="进行中") return `<span class="st-glyph" title="进行中"><svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="5.6" fill="none" stroke="var(--brand)" stroke-width="1.5"/><circle cx="8" cy="8" r="2.2" fill="var(--brand)"/></svg></span>`;
  return `<span class="st-glyph" title="未开始"><svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="5.6" fill="none" stroke="var(--ink3)" stroke-width="1.4" opacity=".6"/></svg></span>`;
}
function sub(i,showOrigin=true){
  if(isWorking(i)){ const c=jobOf(i), pct=Math.max(15,Math.min(100,stepIndex(c)*25)), dash=28.27, off=(dash*(1-pct/100)).toFixed(1);
    return `<div class="s work-row"><svg class="ring" viewBox="0 0 12 12" aria-hidden="true"><circle class="rt" cx="6" cy="6" r="4.5"/><circle class="rp" cx="6" cy="6" r="4.5" stroke-dasharray="${dash}" stroke-dashoffset="${off}"/></svg><span><b>${esc(c.driver||"AI")}</b> 处理中：${esc(String(c.step||"").replace(/^\d\/4\s*/,""))}${Number.isFinite(c.minutes)?`，已耗时 ${c.minutes} 分钟`:""}</span></div>`; }   // a job without a start time says nothing rather than "undefined"
  if(blockedAI(i)) return `<div class="s wrap"><b>${TERM.status.reply}：</b>${esc(i.blocker)}</div>`;
  const heard=heardBack(i);
  if(heard) return `<div class="s wrap"><b style="color:var(--red)">对方已回复</b>（${esc(heard.driver||"")}）：${esc(String(heard.text||"").slice(0,80))}</div>`;
  if(i.status==="卡住"&&i.blocker) return `<div class="s wrap"><b>${TERM.status.blocked}：</b>${esc(i.blocker)}</div>`;
  if(planWaits(i)) return `<div class="judge"><b>计划已生成，待确认</b>　${esc(i.plan.question?"待决策："+i.plan.question:i.plan.goal||"")}</div>`;
  const j = D.judgments && D.judgments[i.n];
  if(j && i.status==="待确认" && j.decision==="ask") return `<div class="judge"><b>待确认接入</b>　${esc(String(j.reason||"").replace(/[，,]?\s*等你确认接不接$/,"").replace(/^别人/,"他人").replace(/分给你的$/,"分配给你"))}</div>`;
  if(j && i.status==="待确认") return `<div class="judge"><b>AI 建议：${esc({ai:"交给 AI",prep:"我负责，小清跟进",me:"我负责",skip:"取消",done:"已完成"}[j.decision]||"")}</b>　${esc(j.reason||"")}</div>`;
  if(i.done_hint&&!["完成","取消"].includes(i.status)) return `<div class="s wrap"><b>依据：</b>${esc(i.done_hint.evidence)}${i.done_hint.where?`<span class="src">　${esc(i.done_hint.where)}</span>`:""}</div>`;
  const dv=(D.deliverables[i.n]||[]).length;
  const parts=[showOrigin?esc(why(i)):"", dv&&["完成","待验收"].includes(i.status)?`AI 交付 v${dv}`:"", i.rejected&&i.status==="进行中"?"按反馈修改中":""].filter(Boolean);
  return parts.length?`<div class="s">${parts.join("　")}</div>`:"";
}
/* ---------- 为什么在这：到期、谁在哪说的，原话一小段 ---------- */

function why(i){
  const o=originOf(i);
  if(o.kind==="会议") return o.group!=="会议"?o.group:"会议";
  if(o.kind==="聊天") return o.person||o.group||"聊天";
  if(o.kind==="手动") return "";
  return o.kind||"";
}
/* ---------- 备材料：AI 给一件事备的材料，并在那件事里，不单独占一行 ---------- */
const kidsOf = i => D.items.filter(k=>k.parent===i.n&&live(k));
const childOf = i => { const p=i.parent&&byN(i.parent); return p&&live(p)&&!p.archived&&!["完成","取消"].includes(p.status)?p:null; };
const topLevel = i => !i.prep&&!childOf(i);   // an old 备材料 is never a row of its own, whatever became of its item
function kidLine(i){
  const k=kidsOf(i)[0]; if(!k) return "";
  const s=blockedAI(k)?`AI 准备材料：${TERM.status.reply}`:k.status==="待验收"?`AI 已备好材料，${TERM.status.review}`:k.status==="完成"?"AI 已备好材料":isWorking(k)?"AI 准备材料中":"AI 待准备材料";
  return `<button class="lnk kid-link" onclick="event.stopPropagation();openItem(${k.n})">${s} ›</button>`;   // beside the row's buttons, on their line
}
/* the deliverable, one tap from any list: next to the title, never hidden on a narrow screen */
const docLink = url => `<a class="doc-link" href="${esc(url)}" target="_blank" rel="noopener" onclick="event.stopPropagation()" title="打开交付文档">文档 ↗</a>`;
function row(i, opts={}){
  const unread=unreadOf(i.n).length>0;
  const open = i.url && !opts.pick ? docLink(i.url) : "";
  const picked=opts.pick&&S.pick.has(i.n);
  const origin=originOf(i), meeting=listSplit()==="new"&&origin.kind==="会议"&&origin.group&&origin.group!=="会议";
  const shut=["完成","取消"].includes(i.status);
  const acts=opts.noButtons||opts.pick?"":listButtons(i).map(b=>btn(i,b)).join("");
  return `<div class="row ${unread?"unread":""} ${S.item===i.n||picked?"sel":""} ${shut?"shut":""} ${acts?"has-acts":""}" ${opts.drag?`draggable="true" ondragstart="startItemDrag(event,${i.n})"`:""} onclick="${opts.pick?`togglePick(${i.n})`:`openItem(${i.n})`}">${opts.pick?`<span class="pick ${picked?"on":""}">${picked?"✓":""}</span>`:doneCircle(i)}
    <div class="row-main"><div class="t-line"><button type="button" class="t row-title" title="${esc(i.title)}" onclick="event.stopPropagation();${opts.pick?`togglePick(${i.n})`:`openItem(${i.n})`}">${esc(i.title)}</button>${open}</div><div class="row-subline"><span class="home-tag" title="${esc(homeLabel(i))}">${esc(homeLabel(i))}</span>${rowSrc(i)}${meeting?`<span class="home-tag" title="${esc(origin.group)}">${esc(origin.group)}</span>`:""}${rowDate(i)}${sub(i,!meeting)}</div>${listPerspective()==="people"?`<div class="participant-line">${peopleFor(i).map(name=>`${esc(name)} · ${personRoles(i,name).join(" / ")}`).join("；")||"人物关系未设置"}</div>`:""}</div>
    <div class="meta">${pill(i)}<span class="no">#${i.n}</span><span class="ago opt">${esc(ago(i.updated))}</span></div>
    <div class="acts">${kidLine(i)}${acts}</div></div>${inlineForm(i)}`;
}
const section=(title,items,extra="")=>(items=items.filter(topLevel)).length?`<div class="sec-h">${title}<span class="n">${items.length}</span>${extra}</div><div class="list">${items.map(i=>row(i)).join("")}</div>`:"";
/* 事项列表的排序：进行中的在最上面（AI 正在做的最前），其余照原来的顺序 */
const liveRank=i=>isWorking(i)?0:i.status==="进行中"?1:2;
const liveFirst=cmp=>(a,b)=>liveRank(a)-liveRank(b)||cmp(a,b);
const byDue=liveFirst((a,b)=>(a.due||"9")>(b.due||"9")?1:(a.due||"9")<(b.due||"9")?-1:a.n-b.n);

/* ---------- pages ---------- */
const REPORTS=new Set(["brief","prep","weekly"]);   // read as a whole message, even when only one item is in it
const itemOf = m => !REPORTS.has(m.kind)&&(m.refs||[]).length===1&&byN(m.refs[0]);
/* What one message means to the owner, in plain words: [label, colour, title, one line under it]. */
function inboxText(m,one){
  const t=String(m.title||""), src=t.includes(" · ")?t.split(" · ")[0]:"", lead=cleanHint(leadOf(m).replace(MD_LINKS,"").trim());
  const name=one?`#${one.n} ${one.title}`:t;
  if(m.kind==="done") return ["AI 交付","amber",name,one?(one.status==="待验收"?"AI 已交付，待验收":`已交付，当前状态：${statusOf(one)[0]}`):"AI 已交付，待验收"];
  if(m.kind==="blocked") return [TERM.status.reply,"red",name,one&&one.blocker?one.blocker:lead];
  if(m.kind==="plan") return ["小清的计划","amber",one?name:t.split("\n")[0],one&&one.plan?(one.plan.state==="waiting"?"计划已生成，待确认":"计划已确认"):""];
  if(m.kind==="new") return ["新事项","violet",one?name:t.split("：")[0],one?(src?`来自${src}`:""):(m.refs||[]).map(n=>"#"+n).join(" ")];
  if(m.kind==="updated") return ["背景更新","blue",one?name:t,one?src:(m.refs||[]).map(n=>"#"+n).join("、")];
  if(m.kind==="prep") return ["会议","",t,meetingSoon(m)?"即将开始":"会前提醒"];
  if(m.kind==="date") return ["客户日期","amber",t,lead];
  if(/校验拦掉|和录音对不上/.test(t)) return ["提示","",t.replace(/^⚠\s*/,"").replace(/有内容被校验拦掉了.*/,"部分提取内容与录音不符，未采纳"),"点击查看详情"];
  if(/已并入/.test(t)) return ["会议","",t.replace(" · 另有 ","：").replace("是已有的事，已并入","已并入现有事项"),"无新增事项"];
  const [k,c]=kindOf(m); return [k,c,name,lead];
}
/* the system's own notices: how its processing went, not something the owner acts on. youNotice: only the owner can fix it */
const NOTICE=/已并入|看不了|没有查看权限|仍未取得可用逐字稿|没做成|校验拦掉|和录音对不上/;
const isNotice = m => m.kind==="system"||(!["updated","new"].includes(m.kind)&&NOTICE.test(String(m.title||"")));
const youNotice = m => /看不了|没有查看权限/.test(String(m.title||"")+String(m.text||""));
const meetingSoon = m => Date.now()-new Date(m.at).getTime() < 45*60000;          // sent ~30 minutes before the meeting
/* need: the owner has to do something now.  today / earlier: just so you know. */
function inboxBucket(m){
  // unread, or open right now, is never tucked away under "更早"
  const when=String(m.at||"").slice(0,10)===TODAY||!m.read||m.id===S.openMsg?"today":"old";
  // waiting on the owner only while one of its items still is: an approved or answered one is history
  if(m.kind==="done"||m.kind==="blocked") return (m.refs||[]).map(byN).some(i=>i&&["待验收","卡住"].includes(i.status))?"need":when;
  if(m.kind==="prep") return meetingSoon(m)?"need":"old";
  return when;
}
function inboxRow(m,list){
  const one=itemOf(m), unread=one?unreadOf(one.n).length>0:!m.read, more=one?list.filter(x=>itemOf(x)===one).length-1:0;
  const [k,c,title,sub]=inboxText(m,one), opens=!one&&hasBody(m), open=opens&&S.openMsg===m.id;
  // a bare notice (no item, nothing to unfold) still clicks: it is read, and it goes to the page it names
  const click=one?`openItem(${one.n})`:m.kind==="date"?`readMsg(${m.id});openClient(${esc(JSON.stringify(String(m.title||"").split(" · ")[0]))})`:opens?`openMsg(${m.id})`:`readMsg(${m.id})`;
  const join=m.kind==="prep"&&meetingSoon(m)&&(leadOf(m).match(MD_LINK)||[])[2];
  const acts=join?`<a class="btn pri" href="${esc(join)}" target="_blank" rel="noopener" onclick="event.stopPropagation()">进入会议</a>`
    :one?rowButtons(one).map(b=>btn(one,b)).join(""):opens?`<span class="fold">${open?"收起":"展开"}</span>`:"";
  return `<div class="row ev ${unread?"unread":""} ${one&&S.item===one.n||open?"sel":""} ${click?"":"flat"} ${acts?"has-acts":""}" ${click?`onclick="${click}"`:""} ${opens?`aria-expanded="${open}"`:""}><span class="ud"></span><span class="pill ${c}" style="justify-self:start">${k}</span>
      <div class="row-main"><div class="t">${esc(title)}${one&&one.url&&m.kind==="done"?docLink(one.url):""}</div><div class="s">${esc(sub)}${more>0?`　另有 ${more} 条`:""}</div></div>
      <div class="meta"><span class="due">${esc(ago(m.at))}</span></div><div class="acts">${acts}</div></div>${one?inlineForm(one):open?msgBody(m):""}`;
}
function inboxPage(){
  const tab=S.inboxTab||"";
  const tabs=`<div class="seg" role="tablist">${[["","全部动态"],["brief","简报"],["system","系统消息"],["log","运行日志"]].map(([k,l])=>`<button class="${tab===k?"on":""}" role="tab" aria-selected="${tab===k}" onclick="S.inboxTab='${k}';render()">${l}</button>`).join("")}</div>`;
  if(tab==="log") return `<div class="list-bar">${tabs}</div>${runlogPage()}`;
  const sys=tab==="system", briefOnly=tab==="brief";
  // one row per item: its newest message; no redundant 「待我处理」 (handled on the 事项 page)
  const seen=new Set(), todayRows=[], oldRows=[];
  for(const m of D.inbox){
    if(isNotice(m)!==sys) continue;
    if(briefOnly&&!(REPORTS.has(m.kind)||m.kind==="prep")) continue;
    const one=itemOf(m), key=one?"n"+one.n:"m"+m.id;
    if(seen.has(key)) continue; seen.add(key);
    const isTodayMsg=sys||String(m.at||"").slice(0,10)===TODAY||!m.read||m.id===S.openMsg;
    (isTodayMsg?todayRows:oldRows).push(inboxRow(m,D.inbox));
  }
  const sec=(title,rows,empty)=>rows.length||empty?`<div class="sec-h">${title}<span class="n">${rows.length||""}</span></div><div class="list">${rows.join("")||`<div class="empty">${empty}</div>`}</div>`:"";
  if(sys) return `<div class="list-bar">${tabs}</div>
    <p class="hint">系统运行通知：常规异常会自动重试或切换备用引擎；完整实时日志请切到上方「运行日志」。</p>${sec("系统消息",todayRows,"暂无系统消息")}`;
  if(briefOnly){
    const allBriefs=[...todayRows,...oldRows];
    return `<div class="list-bar">${tabs}</div>${sec("早晚报、周报与会前简报",allBriefs,"暂无简报")}`;
  }
  const older=oldRows.length?(S.inboxOld?sec("更早动态",oldRows,""):`<p class="hint" style="margin:14px 2px 0"><a href="#" onclick="S.inboxOld=true;render();return false">展开更早动态（${oldRows.length} 条）</a></p>`):"";
  return `<div class="list-bar">${tabs}${unreadCount()?`<button class="btn ghost" style="margin-left:auto" onclick="readAll()">全部标为已读</button>`:""}</div>
    ${sec("今天",todayRows,"今日暂无新动态")}${older}`;
}
function readMsg(id){
  const m=D.inbox.find(x=>x.id===id); if(!m) return;
  if(!m.read){ m.read=true; if(LIVE) api("/api/read",{ids:[id]}).catch(()=>{}); announce(); }
  if(/「记忆」/.test(String(m.title)+String(m.text||""))) return go("mem");
  render();
}
function openMsg(id){ const m=D.inbox.find(x=>x.id===id); if(!m) return; if(!m.read){ m.read=true; if(LIVE) api("/api/read",{ids:[id]}).catch(()=>{}); announce(); } S.openMsg=S.openMsg===id?null:id; render(); }

/* ---------- a message opened in place: briefs and meeting prep read as the whole report ----------
   Groups and lines as they were sent; a line about an item shows its number, title and status NOW,
   with the same buttons as a list row. Clicking the line opens the item. */
const firstText = m => (m.blocks||[]).find(b=>b.type==="text");
const leadOf = m => String(firstText(m)?.text??m.text??"").split("\n")[0];   // the line the inbox row shows
const shown = (m,b) => b.type==="section" || (b.type==="hint" ? !!cleanHint(b.text)
  : !!String(b.text||"").trim() && !(b===firstText(m)&&!String(b.text).includes("\n")));  // the row already shows it
const relatedNotice = m => ["new","updated"].includes(m.kind)&&(m.refs||[]).length>1;
const hasBody = m => relatedNotice(m) || (m.blocks||[]).some(b=>shown(m,b)) || (!(m.blocks||[]).length&&String(m.text||"").includes("\n"));
// Older cards told you what to reply in Feishu; those words are dropped here, where every line has its buttons.
const cleanHint = t => /^\s*回复/.test(t||"") ? "" : String(t||"").split(" · ").filter(p=>!/^回复/.test(p.trim()))
  .map(p=>p.replace(/[，,]?\s*(?:没问题|补材料|不做)?回「.*$/,"").trim()).filter(Boolean).join(" · ");
const MD_LINK=/\[([^\]]*)\]\((https?:\/\/[^\s)]+)\)/, MD_LINKS=new RegExp(MD_LINK.source,"g");
function richText(t){  // **bold**, [label](url), bare links, and #12 that opens item 12
  return esc(String(t||"").replace(/\*\*(.*?)\*\*/g,"$1")).replace(/\[([^\]]*)\]\((https?:\/\/[^\s)]+)\)|(https?:\/\/[^\s<>"'）)\]】」，。]+)|#(\d{1,5})/g,(all,label,url,bare,n)=>{
    if(url) return `<a href="${url}" target="_blank" rel="noopener" onclick="event.stopPropagation()">${label||esc(linkLabel(url.replace(/&amp;/g,"&")))} ↗</a>`;
    if(bare) return `<a href="${bare}" target="_blank" rel="noopener" onclick="event.stopPropagation()">${esc(linkLabel(bare.replace(/&amp;/g,"&")))} ↗</a>`;
    return byN(+n)?`<a href="#" onclick="event.stopPropagation();openItem(${+n});return false">#${n}</a>`:all;
  });
}
// your own open item also gets「完成」, as the old card had; everything else is exactly a list row's buttons
function briefButtons(i){
  const b=rowButtons(i);
  if(b.length||i.who!=="我"||isWorking(i)||["完成","取消","待确认","待验收","卡住"].includes(i.status)) return b;
  return [["完成","done",""]];
}
function briefLine(head,hint,url,mid){
  const n=+((String(head).match(/^#(\d{1,5})\b/)||[])[1]), i=n&&byN(n);
  hint=cleanHint(hint);
  const doc=i&&["待验收","完成"].includes(i.status)&&i.url&&!isWorking(i)?i.url:url;
  const open=doc?`<a class="btn link" href="${esc(doc)}" target="_blank" rel="noopener" onclick="event.stopPropagation()">打开文档</a>`:"";
  if(!i) return `<div class="row flat"><span class="ud"></span><div class="row-main"><div class="t wrap">${richText(head)}</div>${hint?`<div class="s wrap">${richText(hint)}</div>`:""}</div><div class="acts">${open}</div></div>`;
  const bActs=open+briefButtons(i).map(b=>btn(i,b)).join("");
  return `<div class="row ${S.item===i.n?"sel":""} ${["完成","取消"].includes(i.status)?"shut":""} ${bActs?"has-acts":""}" onclick="openItem(${i.n})">${statusGlyph(i)}
    <div class="row-main"><div class="t-line"><span class="t">${esc(i.title)}</span></div>${hint?`<div class="s wrap">${richText(hint)}</div>`:""}</div>
    <div class="meta">${pill(i)}<span class="no">#${i.n}</span></div><div class="acts">${bActs}</div></div>${inlineForm(i,mid)}`;
}
function textLines(text,mid){  // a text message (older briefs were text): "#12 …" lines become item lines
  const lines=String(text||"").split("\n").map(x=>x.trim()).filter(Boolean), out=[];
  let rows=[];
  const flush=()=>{ if(rows.length) out.push(`<div class="list">${rows.join("")}</div>`); rows=[]; };
  lines.forEach((line,k)=>{
    const m=line.match(/^#(\d{1,5})\s/);
    if(m&&byN(+m[1])){ const link=line.match(MD_LINK), rest=line.replace(MD_LINK,"").split(" · ").slice(1).join(" · ");
      rows.push(briefLine(line,rest,link&&link[2],mid)); return; }
    flush();
    const heading=line.length<=10&&!/[·，。：]/.test(line)&&/^#\d/.test(lines[k+1]||"");
    const said=cleanHint(line);
    if(said) out.push(heading?`<div class="b-h">${esc(said)}</div>`:`<p class="b-p">${richText(said)}</p>`);
  });
  flush();
  return out.join("");
}
function msgBody(m){
  if(relatedNotice(m)){
    const rows=m.refs.map(byN).filter(Boolean).map(i=>briefLine(`#${i.n} ${i.title}`,"",null,m.id));
    if(rows.length) return `<div class="msg-open" data-msg="${m.id}"><div class="list">${rows.join("")}</div></div>`;
  }
  const parts=[];
  (m.blocks||[]).forEach(b=>{
    if(!shown(m,b)) return;
    if(b.type==="section"){
      const rows=(b.rows||[]).map(r=>briefLine(r.head,r.hint,r.url,m.id)).join("");
      const more=b.more?`<div class="b-note">${String(b.more).split("\n").map(richText).join("<br>")}</div>`:"";
      parts.push(`${b.title?`<div class="b-h">${richText(b.title)}</div>`:""}${rows||more?`<div class="list">${rows}${more}</div>`:""}`);
    } else if(b.type==="hint") parts.push(`<p class="b-p quiet">${richText(cleanHint(b.text))}</p>`);
    else parts.push(textLines(b.text,m.id));
  });
  if(!(m.blocks||[]).length&&m.text) parts.push(textLines(m.text,m.id));  // prototype data without blocks
  return `<div class="msg-open" data-msg="${m.id}">${parts.join("")||`<p class="b-p quiet">暂无更多内容</p>`}</div>`;
}
function readAll(){ D.inbox.forEach(m=>m.read=true); if(LIVE) api("/api/read",{all:true}).catch(()=>{}); announce(); render(); }
/* ---------- 事项：唯一的一页。上面筛选（今天 / 全部 / 已结束），下面按来源、联系人、分工或项目分组。 ---------- */
const hinted = i => !!i.done_hint&&!["完成","取消"].includes(i.status);
const kidNeeds = i => kidsOf(i).some(needsYou);
const waitsOnYou = i => live(i)&&topLevel(i)&&(needsYou(i)||kidNeeds(i)||hinted(i));
const isOpen = i => !["完成","取消"].includes(i.status);
// 今天: what waits on you now, your own work due today or late, what the AI is doing, and what came in today
const isToday = i => isOpen(i)&&(needsYou(i)||kidNeeds(i)||hinted(i)||itemDates(i).some(p=>p.day===TODAY&&p.kind!=="建议时间")||(i.who==="我"&&i.due&&i.due<=TODAY)||isWorking(i)||String(i.created||"").slice(0,10)===TODAY);
const needCount = () => listItems().filter(listNeeds).length;

async function notDone(n){
  const i=byN(n); if(!i) return; const was=i.done_hint; delete i.done_hint; render();
  if(!LIVE) return toast("已标为未完成（演示模式）");
  try{ await api("/api/donehint",{rid:i.rid}); toast("已标为未完成，不再重复提示该依据"); }catch(e){ i.done_hint=was; render(); toast(e.message||"保存失败"); }
}
/* 按类型：每件事只进第一块对得上的 */
const TYPES=[
  [TERM.sec.mine, i=>blockedAI(i)||(i.status==="待验收"&&!isWorking(i))||kidNeeds(i)],
  [TERM.sec.assign, i=>i.status==="待确认"&&i.who!=="别人"],
  [TERM.sec.maybe, hinted],
  [TERM.sec.me, i=>i.who==="我"],
  [TERM.sec.ai, i=>i.who==="AI"],
  [TERM.sec.other, ()=>true]];

/* 待分配：按来源分组，可批量分配 */
const ORIGIN_NONE={kind:"手动",group:"手动",person:null,client:false,at:""};
/* 企业微信外部联系人在微信库里是 ww_… / …@qy_u 这样的原始 ID：永远不当显示名，也不算微信 */
const WECOM_ID=/(^|[\s·\[「])ww_\w+|@qy_u\b/;
const isWecomId=n=>/^ww_\w+$|@qy_u$/.test(String(n||"").trim());
const wecomShown=n=>isWecomId(n)?"企业微信联系人 "+String(n).replace(/@qy_u$/,"").replace(/[^0-9A-Za-z]/g,"").slice(-4):n;
const originOf = i => { const o=i.origin||{...ORIGIN_NONE,kind:i.source||"手动",group:i.source||"手动"}; return isWecomId(o.person)?{...o,person:wecomShown(o.person)}:o; };
function groupOf(i){
  const o=originOf(i), at=String(o.at||"");
  if(o.kind==="会议") return {key:"会议|"+o.group, label:o.group!=="会议"?o.group:"会议", tag:"会议", when:at.slice(5,10).replace("-","/")};
  if(o.kind==="聊天"){ const who=o.person||o.group; return {key:"聊天|"+who, label:who, tag:o.client?"客户":o.person&&o.group!==o.person?o.group:"聊天", when:""}; }
  if(o.kind==="手动") return {key:"手动", label:"手动创建", tag:"", when:""};
  return {key:o.kind+"|"+o.group, label:o.group, tag:"", when:""};
}
function freshGroupsOf(list){
  const g=new Map();
  for(const i of list){ const x=groupOf(i); if(!g.has(x.key)) g.set(x.key,{...x,items:[]}); g.get(x.key).items.push(i); }
  const last=x=>x.items.reduce((m,i)=>(i.created||"")>m?(i.created||""):m,"");
  return [...g.values()].sort((a,b)=>last(b)>last(a)?1:last(b)<last(a)?-1:0);
}
let FRESH_SHOWN=[];   // the groups as last drawn: a click names one by its place in this list
function freshGroups(list){
  const groups=FRESH_SHOWN=freshGroupsOf(list), open=S.grpOpen||(S.grpOpen=new Set()), auto=groups.length<=3;
  return groups.map((g,k)=>{
    const shown=open.has(g.key)!==(auto||k===0), ns=g.items.map(i=>i.n);
    return `<div class="grp"><div class="grp-h" onclick="toggleGroup(${k})" role="button" aria-expanded="${shown}">
      <span class="fold">${shown?"↓":"›"}</span><div style="min-width:0"><div class="t">${channelIcons(g,1)}${g.tag?`<span class="pill ${g.tag==="客户"?"amber":g.tag==="会议"?"blue":""}">${esc(g.tag)}</span> `:""}${esc(g.label)}</div>
      <div class="s">${g.items.length} 项${g.when?` · ${esc(g.when)}`:""}</div></div>
      <div class="acts" onclick="event.stopPropagation()"><button class="btn" onclick="groupDo([${ns}],'me')">${TERM.act.allMe}</button><button class="btn" onclick="groupDo([${ns}],'ai')">${TERM.act.allAi}</button><button class="btn ghost" onclick="groupDo([${ns}],'cancel')">${TERM.act.allCancel}</button></div></div>
      ${shown?`<div class="list">${g.items.map(i=>row(i)).join("")}</div>`:""}</div>`;
  }).join("");
}
function toggleGroup(k){ const g=FRESH_SHOWN[k]; if(!g) return; const o=S.grpOpen||(S.grpOpen=new Set()); o.has(g.key)?o.delete(g.key):o.add(g.key); render(); }
async function groupRestore(ns){ for(const n of ns) if(byN(n)&&!pendingFor(n)) await apply(n,"restore"); }
async function groupDo(ns,k){
  ns=ns.filter(n=>byN(n)&&!pendingFor(n)); if(!ns.length) return;
  for(const n of ns) await apply(n,k,null);
  const said={me:"已设为我负责",ai:"已交给 AI",cancel:"已取消"}[k];
  const confirmed=ns.filter(n=>!pendingFor(n)&&!commands().some(c=>c.numbers.includes(n)&&c.status==="failed")&&(k==="cancel"?byN(n)?.status==="取消":byN(n)?.who===(k==="ai"?"AI":"我")));
  if(confirmed.length) toast(`${confirmed.length} 项${said}`,"撤销",()=>confirmed.forEach(n=>apply(n,"restore",null)));
}
/* 今天才有：会快开了、等的条件到了（消息，不是事项） */
function remindRows(){
  const box=D.inbox||[], seen=new Set(), out=[];
  for(const m of box){
    if(isNotice(m)) continue;
    const soon=m.kind==="prep"&&meetingSoon(m), due=m.kind==="pending"&&!m.read;
    if(!soon&&!due) continue;
    const key=m.kind+"|"+m.title; if(seen.has(key)) continue; seen.add(key); out.push(inboxRow(m,box));
  }
  return out;
}
/* ---------- 状态点：小清自己的报错不进列表。它自己重试、顶上；只有要你本人做的（登录、授权）才叫你 ---------- */
/* 右上角的状态：不说「自动修复中」这种空话。先说 AI 用不了（额度用完、没登录…，什么时候恢复）；再说要你做的；
   再如实列最近一小时没做成的事：哪一步、原因、几次、最后一次几点。 */
function aiDown(){   // the AIs in use that cannot be used now
  const st=D.settings||{}, down=(D.system||{}).ai_down||{}, used=new Set([st.engine||"codex",st.engine_sort||st.engine||"codex"]);
  return Object.entries(down).filter(([k])=>used.has(k)).map(([k,v])=>({name:k,...v}));
}
/* 运行时间：用户自己选小清什么时候干活。先选方式，选了「上班时间」才展开日子和钟点；顶上一直写着现在是在跑还是停了 */
const RUN_MODES=[["work","上班时间","仅在工作时段同步消息并执行任务；上班前提前启动，同步夜间消息。",true],
  ["always","一直运行","24 小时持续同步消息并执行任务，额度消耗最高。"]];
const runDays = days => { const d=[...(days||[])].sort(); return d.length===7?"每天":d.join()==="0,1,2,3,4"?"周一至周五":d.join()==="0,1,2,3,4,5"?"周一至周六":d.map(i=>"周"+"一二三四五六日"[i]).join("、"); };
const runSummary = r => !r||!r.chosen?"未配置":r.mode==="always"?"一直运行":"上班时间";
function runLine(){   // bottom-left, above the AI sessions: running or stopped, in a few words; the whole sentence on hover
  const r=((D||{}).settings||{}).run; if(!r) return "";
  const x=r.state||{}, off=((D.system||{}).listener||"运行中")!=="运行中";
  const [cls,text,tip]=off?["off","已暂停 · 后台服务未运行","后台服务未运行：小清当前不会处理任何事项"]:[x.on?"on":x.urgent?"amber":"off",x.text,x.detail];
  return `<button class="run-line ${cls}" onclick="S.setTab='run';go('sys')" title="${esc(tip||text||"")}"><i></i><span>${esc(text||"")}</span></button>`;
}
function runChooser(st,inGuide){
  const r=st.run||{}, x=r.state||{}, picked=!!r.chosen, work=!picked||r.mode!=="always", urgent=picked&&r.mode==="urgent";
  const chip=(on,call,label)=>`<button class="chip ${on?"on":""}" onclick="${call}">${label}</button>`;
  const way=`<div class="chips">${chip(work,`saveRun({run_mode:'${urgent?"urgent":"work"}'})`,"上班时间"+(picked?"":'<small class="rec">推荐</small>'))}${chip(r.chosen&&r.mode==="always","saveRun({run_mode:'always'})","一直运行")}</div>`;
  const wayText=work&&picked?"仅在工作时段同步消息并执行任务，上班前同步夜间消息。":r.mode==="always"&&r.chosen?"24 小时持续同步消息并执行任务，额度消耗最高。"
    :"推荐「上班时间」：非工作时段不打扰，并节省额度。";
  const rows=(inGuide?"":setRow("当前状态","",`<span class="eng-state ${x.on?"ok":x.urgent?"warn":""}">${esc(x.detail||x.text||"")}</span>`))
    +setRow("运行方式",wayText,way)
    +(work&&picked?setRow("工作日","",`<div class="chips">${"一二三四五六日".split("").map((c,i)=>chip((r.days||[]).includes(i),`toggleRunDay(${i})`,"周"+c)).join("")}</div>`)
      +setRow("工作时段","",`<div class="run-times"><input type="time" data-draft="run-start:${esc(r.start)}" value="${esc(r.start)}" onchange="saveRun({run_start:this.value})"><span>至</span><input type="time" data-draft="run-end:${esc(r.end)}" value="${esc(r.end)}" onchange="saveRun({run_end:this.value})"></div>`)
      +setRow("提前开始","工作开始前提前同步并整理夜间消息",`<div class="chips">${[0,15,30,60].map(m=>chip(r.lead===m,`saveRun({run_lead:${m}})`,m?m+" 分钟":"不提前")).join("")}</div>`)
      +setRow("下班后盯着要紧事","非工作时段仅处理 @你、私聊及催办消息，其余延至下次上班时处理",switchCtl(urgent,`saveRun({run_mode:'${urgent?"work":"urgent"}'})`)):"");
  const T=r.tidy||{}, tidy=inGuide||!T.time?"":setRow("每天整理","复盘、学规矩、整理记忆不在白天做：每天到这个时间、小清空闲时集中做一轮，错过了下次开机后补做；第二天小清在对话里告诉你改了哪些",
      `<div class="run-times"><input type="time" data-draft="tidy-at:${esc(T.time)}" value="${esc(T.time)}" onchange="saveRun({tidy_at:this.value})">${T.follows_end?`<span class="hint" style="margin:0">跟着下班时间</span>`:`<button class="lnk" onclick="saveRun({tidy_at:''})">改回跟着下班时间</button>`}</div>`)
    +setRow("每周深度整理","这一天的整理顺带重新提炼各类交付的记忆模板",`<div class="chips">${"一二三四五六日".split("").map((c,i)=>chip(T.deep_day===i,`saveRun({tidy_deep_day:${i}})`,"周"+c)).join("")}</div>`);
  const err=S.runErr?`<p class="form-err" role="alert">${esc(S.runErr)}</p>`:"";
  return setSec("run","","",rows+tidy)+err+`<p class="hint" style="margin:10px 2px 0">只要你主动发起对话或指派任务，非工作时段仍会即时响应。${inGuide?"后续可在「设置 → 运行时间」中随时调整。":""}</p>`;
}
async function saveRun(body){
  if(!LIVE){ const r=D.settings.run||{}; D.settings.run={...r,chosen:true,mode:body.run_mode||r.mode,start:body.run_start||r.start,end:body.run_end||r.end,lead:body.run_lead??r.lead,days:body.run_days||r.days}; return render(); }
  // 先选中再保存：点了立刻看到结果；保存失败就退回并把原因写在这个界面里（不只靠全局提示）
  const before=D.settings.run, r=before||{};
  D.settings.run={...r,chosen:true,mode:body.run_mode||r.mode||"work",start:body.run_start||r.start,end:body.run_end||r.end,lead:body.run_lead??r.lead,days:body.run_days||r.days};
  S.runErr=""; render();
  try{ await api("/api/settings",body); }
  catch(e){ D.settings.run=before; S.runErr=e.status===401||/LOGIN|登录/.test(String(e.message))?"账号服务暂时没有连上，设置没有保存。请稍后重试。":"没有保存成功："+(e.message||"请稍后重试"); render(); toast(S.runErr); return; }
  await load();
}
function toggleRunDay(i){ const r=(D.settings||{}).run||{}, d=new Set(r.days||[]); d.has(i)?d.delete(i):d.add(i); saveRun({run_days:[...d].sort()}); }
/* AI 用不了时只说这一件事：哪个 AI、几点恢复；哪些事因此停着；能换成谁（点一下就换，换完马上接着做）；不换就到点自动接着做 */
function switchTo(exclude){
  const st=D.settings||{}, down=(D.system||{}).ai_down||{}, out=[];
  for(const x of S.subs||[]) if(SUB_OK(x)&&!down[x.name]&&x.name!==exclude) out.push([x.name,x.label]);
  const a=st.api||{}, t=(st.engine_tests||{}).api;
  if(a.key&&(a.target||[])[2]&&t&&t.ok&&!down.api&&exclude!=="api") out.push(["api",engName("api")]);
  return out;
}
function outageCard(inPanel){
  const d=aiDown()[0]; if(!d) return "";
  if(!inPanel&&S.outageWait===d.until) return "";   // 「暂不切换」: the dot at the top right still says it
  if(!S.subs&&!S.subsLoading&&LIVE){ S.subsLoading=true; setTimeout(loadSubs,0); }
  const H=TERM.health, hm=String(d.until||"").slice(11,16), wait=["quota","rate"].includes(d.kind);
  const items=(D.items||[]).filter(i=>i.who==="AI"&&!["完成","取消","待验收"].includes(i.status)), sorting=(D.system||{}).ai_waiting||"";
  const list=[...items.slice(0,4).map(i=>`<li><a href="#" onclick="openItem(${i.n});return false">#${i.n} ${esc(i.title)}</a></li>`),
    ...(items.length>4?[`<li class="more">另有 ${items.length-4} 项</li>`]:[]), ...(sorting?[`<li>${esc(sorting)}：有新内容待处理</li>`]:[])];
  const opts=switchTo(d.name);
  const acts=wait&&opts.length?opts.map(([v,l],k)=>`<button class="btn ${k?"":"pri"}" onclick="useMainAi(${esc(JSON.stringify(v))})">切换为 ${esc(l)}</button>`).join("")
    :`<button class="btn pri" onclick="S.setTab='ai';go('sys')">${d.kind==="login"?"前往登录":wait?"切换 AI":"前往设置"}</button>`;
  return `<div class="outage"><div class="oc-h"><b>${esc(engName(d.name))} ${esc(H.down[d.kind]||"不可用")}</b>${hm?`<span>${esc(hm)} 恢复</span>`:""}</div>
    <div class="oc-d">${list.length?`以下事项因当前引擎不可用已暂停：`:`当前无等待执行的事项，${wait?"到点后将自动恢复。":"但新事项暂无法处理。"}`}</div>
    ${list.length?`<ul class="oc-list">${list.join("")}</ul>`:""}
    <div class="oc-acts">${acts}${wait&&!inPanel?`<button class="btn ghost" onclick="S.outageWait=${esc(JSON.stringify(d.until))};render()">暂不切换${hm?`（${esc(hm)} 自动恢复）`:""}</button>`:""}</div>
    ${wait&&opts.length?`<div class="hint" style="margin:8px 0 0">切换后立即恢复执行，后续可在「设置 → AI 引擎」中随时切回。</div>`:""}</div>`;
}
const STEP_NAME={"代做 check":"任务预评估","后台定时任务":"后台定时检查","回复处理（poll）":"同步飞书回复"};
const stepName=w=>{ const k=String(w||"").trim(); return STEP_NAME[k]||k.replace(/领活$/," 领取任务"); };
/* 异常: only what stays broken until the owner does something. Each says what happened, what it stops, where to fix it,
   and opens to its details. What the system did on its own (a check that left something out, a retry that worked) is
   written where it happened (the item's conversation, the system messages), never here. */
const TROUBLE_NOTE=/^⚠|看不了|没有查看权限|仍未取得可用逐字稿/;
const SELF_MENDING=/没做成/;   // already listed from the log, with its reason and the item it was about
const FIX_TAB={ai:"去看 AI 引擎",tool:"去看数据接入",data:"去看数据与通知",work:"去看 AI 执行",runlog:"看运行日志"};
function healthIssues(){
  const since=addDays(TODAY,-1), out=[], seen=new Set();
  for(const e of (D.system||{}).errors||[])   // only what the owner must do (autofix.troubles): the rest is mended in the background
    out.push({at:e.last,text:e.plain||e.title||stepName(e.what),why:e.why,count:e.count,todo:e.do||"",fix:e.fix||"",fixLabel:e.fix_label||"",
      ref:e.ref||"",log:e.log||[],code:e.code||[],aiFound:e.ai_found||"",aiCid:e.ai_cid||""});
  for(const m of D.inbox||[]){
    const title=String(m.title||"");
    if(!TROUBLE_NOTE.test(title)||String(m.at||"").slice(0,10)<since) continue;
    if(SELF_MENDING.test(title)&&!youNotice(m)) continue;
    const text=title.replace(/^⚠\s*/,"").replace(/^[^】]*】/,s=>s.replace("】","：")), key=text.replace(/\d+/g,"#").slice(0,18);
    if(seen.has(key)) continue; seen.add(key);
    const body=[m.text||"",...(m.blocks||[]).map(b=>b.text||"")].join("\n");
    const links=[...body.matchAll(/\[([^\]]{1,20})\]\((https?:\/\/[^)\s]+)\)/g)].map(x=>[x[1],x[2]]);
    const why=body.replace(/\[([^\]]{1,20})\]\((https?:\/\/[^)\s]+)\)/g,"").split("\n").map(x=>x.trim()).filter(x=>x&&!title.includes(x)).join("\n");
    // mended in the background (autofix): the stalled background restarts, the backup retries — unless only the owner can
    if(/没检查会议和事项/.test(title)) continue;
    const backup=/备份有一条没写进去/.test(title), wake=/叫不醒/.test(title);
    if(backup&&!/授权|权限|登录|token/i.test(body)) continue;
    const fix=backup?"tab:tool":wake?"tab:work":"", fixLabel=backup?"去重新授权":wake?"去选顶班的 AI":"";
    const todo=backup?"重新授权一次飞书，备份才写得进去":wake?"选一个本机顶上的 AI，它不来时就由这个 AI 先做":"";
    if(!fix&&!links.length&&!youNotice(m)) continue;   // nothing for the owner to do: not an 异常
    out.push({id:m.id,at:m.at,text,you:true,detail:youNotice(m)?String(m.text||"").split("\n")[0]:"",why,links,fix,fixLabel,todo});
  }
  for(const [k,v] of Object.entries((D&&D.broken)||{})) out.push({at:"",text:"有一块页面没显示出来",why:`模块 ${k}：${v}`,todo:"重新加载一下页面",fix:"reload"});
  return out;
}
/* the one button that fixes it */
function fixButton(x){
  const f=String(x.fix||""), item=f.startsWith("item:")&&(D.items||[]).find(i=>i.rid===f.slice(5));
  if(item) return `<button class="btn pri" onclick="healthFix('item',${item.n})">打开事项 #${item.n}</button>`;
  if(f.startsWith("tab:")&&FIX_TAB[f.slice(4)]) return `<button class="btn pri" onclick="healthFix('tab','${f.slice(4)}')">${esc(x.fixLabel||FIX_TAB[f.slice(4)])}</button>`;
  if(f==="retry:backup") return `<button class="btn pri" onclick="healthFix('backup')">重试备份</button>`;
  if(f==="reload") return `<button class="btn pri" onclick="location.reload()">重新加载页面</button>`;
  if(f==="recover") return `<button class="btn pri" onclick="healthFix('recover')">${esc(x.fixLabel||"重启超级清单")}</button>`;
  if(f==="xiaobo"&&x.aiCid) return `<button class="btn pri" onclick="healthFix('xiaobo','${esc(x.aiCid)}')">${esc(x.fixLabel||"看 AI 查到了什么")}</button>`;
  if(f==="aifix") return `<button class="btn pri" onclick="healthAI('fix',${healthRows.push(x)-1})">${esc(x.fixLabel||"让 AI 再修一次")}</button>`;
  return "";
}
async function healthFix(what,arg){
  S.health=false;
  if(what==="item") return openItem(arg);
  if(what==="tab"){ S.setTab=arg; return go("sys"); }
  if(what==="backup"){ try{ const r=await api("/api/backup/retry",{}); toast(r.retried?`已重试 ${r.retried} 条备份`:"备份已重试"); }catch(e){ toast(e.message||"重试失败"); } return load(); }
  if(what==="recover"){ try{ await api("/api/listener/recover",{}); toast("正在重启，稍等几秒"); }catch(e){ toast(e.message||"重启没成功"); } return; }
  if(what==="xiaobo"){ go("xiaobo"); return xbSwitch(arg); }
}
/* 「让 AI 去修」「让 AI 去查」: what went wrong, as logged, handed to 小清 in a new conversation, which goes on there */
const HEALTH_ASK={fix:"请帮我把这个问题修好。先查清原因；能自己处理的直接处理，要改程序或数据的，按你平常的做法交给 AI 去做（新建一件 AI 做的事项，把下面的原因、日志和代码位置写进背景）；只有我能做的（授权、登录、付费、开权限），用大白话告诉我缺什么、去哪里点。过程和结果都写在这段对话里。修好后，下一次运行成功时这条异常会自己消失。",
  check:"请帮我查清这个问题，只查不改：不写动作、不改文件、不重跑会写东西的操作。结论写在这段对话里：发生了什么、是不是会自己恢复、影响到哪、要不要我做什么（要的话说清去哪里点）。"};
function healthBrief(x,mode){
  const plain=t=>String(t||"").replace(/<[^>]+>/g,"").replace(/&[a-z]+;/g," ").trim();
  return [`${mode==="fix"?"让 AI 去修":"让 AI 去查"}：${plain(x.text||x.title)}`,HEALTH_ASK[mode],"",x.impact?`影响：${plain(x.impact)}`:"",x.why||x.detail?`原因（原文）：${plain(x.why||x.detail)}`:"",
    x.at?`时间：${fullTime(x.at)}${x.count>1?`，近 3 小时 ${x.count} 次`:""}`:"",x.ref?`相关：${healthRef(x)}`:"",
    (x.links||[]).length?`相关链接：${x.links.map(([l,u])=>`${l} ${u}`).join("；")}`:"",
    (x.log||[]).length?`最近的记录：\n${x.log.join("\n")}`:"",(x.code||[]).length?`相关代码（只读参考）：${x.code.join("、")}`:""].filter(Boolean).join("\n");
}
function healthRef(x){
  const r=String(x.ref||""), item=r.startsWith("rec")&&(D.items||[]).find(i=>i.rid===r);
  return item?`事项 #${item.n}「${item.title}」`:r.startsWith("meeting")?`会议 ${r.split(":").pop()}`:r.startsWith("job:")?`后台检查 ${r.slice(4)}`:r;
}
const healthRows=[];   // the rows on screen, for the buttons to name
async function healthAI(mode,i){
  const x=healthRows[i]; if(!x) return;
  S.health=false; go("xiaobo"); await xbNew(); await xbSend(healthBrief(x,mode));
}
function aiButtons(x){
  const i=healthRows.push(x)-1;
  return `<button class="btn" onclick="healthAI('check',${i})">让 AI 去查</button>`;
}
/* when, in full, and what it is about */
const fullTime=t=>{ const d=new Date(t); return isNaN(d)?"":`${d.getMonth()+1}-${d.getDate()} ${String(d.getHours()).padStart(2,"0")}:${String(d.getMinutes()).padStart(2,"0")}`; };
function healthDetail(x){
  const rows=[x.why?`<div><b>原因</b><span>${esc(x.why)}</span></div>`:"",
    x.at?`<div><b>发生时间</b><span>${esc(fullTime(x.at))}${x.count>1?`，近 3 小时 ${x.count} 次`:""}</span></div>`:"",
    x.ref&&!String(x.ref).startsWith("rec")?`<div><b>相关</b><span>${esc(healthRef(x))}</span></div>`:"",
    (x.log||[]).length?`<div><b>记录</b><span>${x.log.map(esc).join("<br>")}</span></div>`:"",
    x.aiFound?`<div><b>AI 查到</b><span>${esc(x.aiFound)}</span></div>`:""].join("");
  // 「让 AI 去查」 stays here, to read more about it; mending is not the owner's to start (it runs on its own)
  return `<details class="hl-det"><summary>详情</summary>${rows}<div class="hl-acts">${aiButtons(x)}</div></details>`;
}
function healthDot(you){
  if(!D) return "";
  const H=TERM.health, down=aiDown();
  if(down.length) return `<button class="health red" onclick="S.health=!S.health;render()" aria-expanded="${!!S.health}" title="${esc(down[0].text)}"><i></i>${esc(engName(down[0].name))} ${H.down[down[0].kind]||"不可用"}</button>`;
  const issues=healthIssues(); you=(you??setupProblems().length)+issues.filter(x=>x.you).length; const n=issues.filter(x=>!x.you).length;
  if(!you&&!n&&!S.health) return "";   // all well: nothing to look at
  const [c,label]=you?["red",H.you(you)]:n?["amber",H.errors(n)]:["green",H.ok];
  return `<button class="health ${c}" onclick="S.health=!S.health;render()" aria-expanded="${!!S.health}" title="系统运行状态"><i></i>${label}</button>`;
}
async function dismissNotice(id){
  D.inbox=(D.inbox||[]).filter(m=>m.id!==id); render();
  if(!LIVE) return;
  try{ await api("/api/inbox/dismiss",{id}); }catch(e){ toast(e.message||"操作失败"); }
  load();
}
function healthPanel(){
  if(!S.health||!D) return "";
  const you=setupProblems(), fix=healthIssues(), down=aiDown(); healthRows.length=0;
  // each one: what happened, what the owner is to do, and one button that does it
  const rest=[...you.map(x=>`<div class="hl"><b>待处理：${esc(x.title)}</b><span>${x.text}</span><div class="hl-acts"><button class="btn pri" onclick="openFix('${x.key}')">去处理</button></div></div>`),
    ...fix.map(x=>`<div class="hl"><b>${x.you?"待处理：":""}${esc(x.text)}</b>${x.todo?`<span class="hl-do">要你做：${esc(x.todo)}</span>`:x.detail?`<span>${esc(x.detail)}</span>`:""}
      <div class="hl-acts">${fixButton(x)}${(x.links||[]).slice(0,2).map(([l,u])=>`<a class="btn ${fixButton(x)?"":"pri"}" href="${esc(u)}" target="_blank" rel="noopener">${esc(l)} ↗</a>`).join("")}${x.id?`<button class="btn ghost" onclick="dismissNotice(${x.id})">忽略</button>`:""}</div>
      ${healthDetail(x)}</div>`)];
  const onPage=down.length&&S.outageWait!==down[0].until;   // already at the top of the page: not said twice
  const rows=down.length?[...(onPage?[]:[`<div class="hl">${outageCard(true)}</div>`]),...(rest.length?[onPage?rest.join(""):`<details class="hl-more"><summary>其他 ${rest.length} 条</summary>${rest.join("")}</details>`]:[])]:rest;
  return `<div class="health-panel">${rows.join("")||`<div class="hl"><b>${TERM.health.ok}</b><span>消息同步、事项整理与 AI 执行均运行正常。</span></div>`}
    <div class="hl-foot"><button class="btn ghost hl-all" onclick="S.health=false;S.inboxTab='system';go('inbox')">全部系统消息</button><button class="btn ghost" onclick="S.health=false;render()">收起</button></div></div>`;
}
/* ---------- 事项：按项目看。项目是本人自己分的；没分的由系统猜，猜的会标出来 ---------- */
const projOf = id => (D.projects||[]).find(p=>p.id===id);
const projDot = p => `<span class="pdot" style="background:${p&&p.color?esc(p.color):"var(--ink3)"}"></span>`;
function startItemDrag(e,n){
  if(!e||!e.dataTransfer) return;
  e.dataTransfer.setData("text/plain",String(n));
  e.dataTransfer.effectAllowed="move";
  const it=byN(n), title=String((it&&it.title)||("#"+n));
  try{
    const ghost=document.createElement("div");
    ghost.textContent=`#${n} ${title}`;
    ghost.style.cssText="position:fixed;top:-999px;left:-999px;max-width:210px;padding:5px 11px;border-radius:99px;background:#1c1b18;color:#fff;font:550 12.5px/1.35 system-ui,-apple-system,sans-serif;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;box-shadow:0 6px 18px rgba(0,0,0,.22);pointer-events:none;z-index:9999";
    document.body.appendChild(ghost);
    e.dataTransfer.setDragImage(ghost,16,14);
    setTimeout(()=>ghost.remove(),0);
  }catch(err){}
}
const SPACES=[["all","全部"],["work","工作"],["client","客户"],["personal","个人"]];
const PARTICIPANT_ROLES=[["initiator","发起人"],["executor","执行人"],["feedback","反馈对象"],["related","相关人"]];
function homeOf(i){
  const h=i.ownership;
  if(h&&["project","daily","client","personal"].includes(h.kind)) return h.kind==="project"&&!projOf(h.project_id)?{kind:"daily",missing_project:h.project_id}:h;
  // Older snapshots only carry project membership. A source/owner never implies private life or client work.
  return projOf(i.project)?{kind:"project",project_id:i.project,by:i.project_by}:{kind:"daily"};
}
const homeLabel=i=>{ const h=homeOf(i); return h.kind==="project"?(projOf(h.project_id)?.name||"日常工作"):h.kind==="client"?`客户 · ${h.client}`:h.kind==="personal"?"个人生活":"日常工作"; };
const participantsOf=i=>{ const p={initiator:null,executor:i.owner_name||null,feedback:null,related:[],...(i.participants||{})}; for(const k of ["initiator","executor","feedback"]) p[k]=wecomShown(p[k]); p.related=(p.related||[]).map(wecomShown); return p; };
function personRoles(i,name){ const p=participantsOf(i),roles=PARTICIPANT_ROLES.filter(([k])=>k==="related"?(p.related||[]).includes(name):p[k]===name).map(([,l])=>l);if(originOf(i).person===name&&!roles.length)roles.push("来源关联");return roles; }
function peopleFor(i,role=S.listRole||"all"){
  const p=participantsOf(i), keys=role==="all"?PARTICIPANT_ROLES.map(([k])=>k):[role];
  return [...new Set([...keys.flatMap(k=>k==="related"?(p.related||[]):p[k]?[p[k]]:[]),...(role==="all"&&originOf(i).person?[originOf(i).person]:[])].filter(Boolean))];
}
function matchesPerson(i,ctx){
  const o=originOf(i),names=peopleFor(i), peers=(D.people||[]).filter(p=>p.name===ctx.name);
  if(!names.includes(ctx.name))return false;
  if(!ctx.id)return peers.length<=1;
  if(o.person_id&&o.person===ctx.name)return o.person_id===ctx.id;
  const typed=i.participant_ids||{};
  if(Object.values(typed).flat().includes(ctx.id))return true;
  if(peers.length<=1)return true;
  // A source channel can disambiguate a historical sender, never invent a task role.
  const channel=itemChannel(i),matching=peers.filter(p=>(p.sources||[]).includes(channel));
  return o.person===ctx.name&&matching.length===1&&matching[0].id===ctx.id;
}

const listPerspective=()=>S.listPerspective==="people"?"people":"project";

function listQueryMatches(i){ const q=String(S.q||"").trim().replace(/^#/,"").toLowerCase(); return !q||[i.n,i.title,i.quote,i.next,i.summary,homeLabel(i),...peopleFor(i,"all")].some(v=>String(v||"").toLowerCase().includes(q)); }
const filteredListItems=()=>listItems().filter(listQueryMatches);
function pickPerspective(key){ S.listPerspective=key; S.listContext=null; S.listDirectory=null; S.listRole="all"; S.listDate="all"; S.picking=false;S.pick=new Set();S.view="all";render(); }




/* The tabs, groups and sidebar share one collection. Legacy space/dim/all storage is ignored. */
const LIST_SPLITS=[["all","全部","project"],["new","新任务","received"],["need","等我处理","action"],["due","有截止","date"],["ai","AI 在做","progress"],["done","已结束","finished"]];
const LIST_GROUPS=[["received","按收进日期"],["action","按所需动作"],["date","按截止时间"],["progress","按进度"],["project","按项目"],["source","按来源"],["contact","按联系人"],["person","按分工"],["finished","按结束时间"]];
const LIST_PREF_KEY="xinxiang.list.v3";
function listPrefs(){
  if(!S.listPrefs){
    let saved={}; try{ saved=JSON.parse(localStorage.getItem(LIST_PREF_KEY)||"{}"); }catch{}
    const groups={};
    for(const [key] of LIST_SPLITS) if(LIST_GROUPS.some(([g])=>g===saved?.groups?.[key])) groups[key]=saved.groups[key];
    S.listPrefs={groups,hideEmpty:saved?.hideEmpty!==false,folds:{clients:!!saved?.folds?.clients,projects:!!saved?.folds?.projects,contacts:Object.fromEntries(Object.entries(saved?.folds?.contacts||{}).filter(([,v])=>v===true)),blocks:Object.fromEntries(Object.entries(saved?.folds?.blocks||{}).filter(([,v])=>v===true))}};
  }
  return S.listPrefs;
}
function saveListPrefs(){ try{ localStorage.setItem(LIST_PREF_KEY,JSON.stringify(listPrefs())); }catch{} }
const listSplit=()=>LIST_SPLITS.some(([k])=>k===S.listSplit)?S.listSplit:"all";
const listGroup=()=>listPrefs().groups[listSplit()]||LIST_SPLITS.find(([k])=>k===listSplit())[2];
const listItems=()=>D.items.filter(i=>!i.hidden&&!i.archived&&topLevel(i));
const listNeeds=i=>isOpen(i)&&(needsYou(i)||kidNeeds(i)||hinted(i));
const hasDeadline=i=>/^\d{4}-\d{2}-\d{2}$/.test(String(i.due||"").slice(0,10));
function listMatches(i,key){
  if(key==="done") return !isOpen(i);
  if(!isOpen(i)) return false;
  if(key==="new"){
    const day=String(i.created||"").slice(0,10);
    return /^\d{4}-\d{2}-\d{2}$/.test(day)&&day>=addDays(TODAY,-2)&&day<=TODAY;
  }
  return key==="need"?listNeeds(i):key==="due"?hasDeadline(i):key==="ai"?i.who==="AI"&&!listNeeds(i):true;
}
function contextItems(ctx=S.listContext,items=filteredListItems()){
  if(!ctx) return listPerspective()==="people"&&S.listRole&&S.listRole!=="all"?items.filter(i=>peopleFor(i).length):items;
  if(ctx.kind==="project") return items.filter(i=>ctx.id===0?homeOf(i).kind==="daily":homeOf(i).kind==="project"&&homeOf(i).project_id===ctx.id);
  if(ctx.kind==="category") return items.filter(i=>ctx.id==="work"?homeOf(i).kind!=="personal":homeOf(i).kind===ctx.id);
  if(ctx.kind==="space") return items.filter(i=>homeOf(i).kind===ctx.id);
  if(ctx.kind==="client") return items.filter(i=>homeOf(i).kind==="client"&&homeOf(i).client===ctx.name);
  if(ctx.kind==="person") return items.filter(i=>matchesPerson(i,ctx));
  if(ctx.kind==="meeting") return items.filter(i=>originOf(i).meeting===ctx.id);
  return items;
}
function clearListSelection(){ Object.assign(S,{space:"all",dim:null,all:"全部",proj:"all",who:null,ent:null,whoQ:"",inline:null,item:null,picking:false,pick:new Set(),renaming:false,listMenu:false,waitPanel:false,listDirectory:null}); drafts.delete("who-q"); }
function openListContext(ctx){
  S.listBack={directory:S.listDirectory||null,perspective:listPerspective(),split:listSplit()};S.projectMenu=false;
  clearListSelection(); S.listContext=ctx;S.listDate="all";
  S.listPerspective=ctx?.kind==="person"?"people":"project";
  if(ctx?.kind==="project"){ S.proj=ctx.id; if(LIVE&&ctx.id&&!projOf(ctx.id)?.folder)setTimeout(()=>loadProjectFolder(ctx.id,true),0); }
  if(ctx?.kind==="category"&&ctx.id==="project"){S.listDirectory="projects";}
  if(ctx?.kind==="person"){ S.who=ctx.name; S.dim="people"; }
  if(ctx?.kind==="meeting"){ S.ent="m:"+ctx.id; S.dim="recent"; }
  S.view="all";render();
}
function openListAll(){ clearListSelection(); S.listContext=null; S.listDate="all"; go("all"); }
function openListHome(){ clearListSelection(); S.listContext=null; S.listSplit="all"; S.listDate="all"; go("all"); }
function pickListSplit(key){
  if(!LIST_SPLITS.some(([k])=>k===key)) return;
  S.listSplit=key; S.sugg=false; S.sgPick=null; S.listMenu=false; S.inline=null; S.picking=false; S.pick=new Set(); render();
  document.querySelector(`[data-list-split="${key}"]`)?.focus?.();
}
// Arrow keys move between visible tabs; native Enter/Space remain available (WCAG 2.1.1).
function listSplitKey(e,button){
  if(!["ArrowLeft","ArrowRight","Home","End"].includes(e.key)) return;
  const tabs=[...document.querySelectorAll("[data-list-split]")], index=tabs.indexOf(button);
  if(index<0) return;
  e.preventDefault();
  const next=e.key==="Home"?0:e.key==="End"?tabs.length-1:(index+(e.key==="ArrowRight"?1:-1)+tabs.length)%tabs.length;
  pickListSplit(tabs[next].dataset.listSplit);
}
function setListGroup(key){
  if(!LIST_GROUPS.some(([k])=>k===key)) return;
  listPrefs().groups[listSplit()]=key; saveListPrefs(); S.listMenu=false; render();
  document.querySelector("#list-display")?.focus?.();
}
function foldListNav(key){ const f=listPrefs().folds; f[key]=!f[key]; saveListPrefs(); render(); }
const groupArrow='<span class="group-arrow" aria-hidden="true"></span>';
function groupOpenButton(key,label,action){
  return `<button type="button" class="group-open" data-nav-key="${key}-open" aria-label="${esc(label)}" title="${esc(label)}" onclick="${action}">→</button>`;
}
function listDrop(id){ return `ondragover="event.preventDefault();this.classList.add('drop')" ondragleave="if(!this.contains(event.relatedTarget))this.classList.remove('drop')" ondrop="event.preventDefault();this.classList.remove('drop');const n=+event.dataTransfer.getData('text/plain');if(n)moveItems([n],${id})"`; }
function listNav(){
  const items=filteredListItems().filter(i=>listMatches(i,listSplit())),prefs=listPrefs();
  const selected=ctx=>S.view==="all"&&S.listContext?.kind===ctx.kind&&(ctx.name?S.listContext.name===ctx.name&&(!ctx.id||S.listContext.id===ctx.id):S.listContext.id===ctx.id);
  const glyph=k=>`<svg viewBox="0 0 20 20" aria-hidden="true">${({projects:'<path d="M2.5 6V4.5h5l2 2h8v10h-15Z"/>',daily:'<rect x="4" y="3" width="12" height="14" rx="2"/><path d="M7 7h6M7 10h6M7 13h4"/>',clients:'<circle cx="10" cy="6" r="3"/><path d="M4 17v-2a6 6 0 0 1 12 0v2"/>',meetings:'<rect x="3" y="4" width="14" height="13" rx="2"/><path d="M6 2v4M14 2v4M3 8h14"/>',all:'<path d="M4 5.5h12M4 10h12M4 14.5h12"/>',personal:'<path d="m3 10 7-7 7 7v7h-5v-5H8v5H3Z"/>'})[k]}</svg>`;
  const cell=(name,ctx,extra="",dot="")=>`<button type="button" class="nav list-nav-item ${selected(ctx)?"on":""}" title="${esc(name)}" data-nav-key="${esc(ctx.kind+":"+(ctx.name??ctx.id))}" onclick="openListContext(${esc(JSON.stringify(ctx))})" ${extra}>${dot}<span class="lab">${esc(name)}</span><span class="c">${contextItems(ctx,items).length}</span></button>`;
  const primaryContents=(icon,label,count,foldable)=>`${icon}<span class="lab">${esc(label)}</span><span class="c">${count}</span>${foldable?groupArrow:""}`;
  const primary=(key,label,ctx,children="",directory="")=>{
    const home=key==="all", on=home?S.view==="all"&&!S.listContext&&!S.listDirectory:directory?S.listDirectory===directory:selected(ctx),count=directory==="meetings"?(D.meetings||[]).length:contextItems(home?null:ctx,items).length;
    const action=home?"openListAll()":directory?`openListDirectory('${directory}')`:`openListContext(${esc(JSON.stringify(ctx))})`;
    const folded=!!prefs.folds[key], toggle=children?`aria-label="${folded?"展开":"折叠"}${label}" aria-expanded="${!folded}" onclick="foldListNav('${key}')"`:`onclick="${action}"`;
    const overview=children&&!folded?`<button type="button" class="nav list-nav-item ${on?"on":""}" data-nav-key="${key}-open" onclick="${action}"><span class="lab">${label}总览</span></button>`:"";
    return `<div class="list-nav-group"><div class="list-primary-row ${on?"on":""}"><button type="button" class="list-primary" data-nav-key="${key}-${children?"fold":"open"}" ${toggle}>${primaryContents(glyph(key),label,count,!!children)}</button></div>${children&&!folded?`<div class="list-children">${overview}${children}</div>`:""}</div>`;
  };
  if(listPerspective()==="people"){
    // Directory membership is independent of the current status/search filter; only counts use it.
    const people=contactsOf(listItems()).people, q=String(S.contactQ||"").trim().toLocaleLowerCase();
    const matches=p=>!q||p.name.toLocaleLowerCase().includes(q);
    const entry=p=>{const ctx={kind:"person",name:p.name,...(p.id?{id:p.id}:{})},n=contextItems(ctx,items).length;
      return `<div data-contact-name="${esc(p.name)}" ${matches(p)?"":"hidden"}><button type="button" class="contact-entry ${selected(ctx)?"on":""}" data-nav-key="${esc(contactKey(p))}" onclick="openListContext(${esc(JSON.stringify(ctx))})"><span class="lab">${esc(p.name)}</span><span class="contact-role">${esc(p.kind||"联系人")}</span><span class="c">${n}</span></button></div>`;};
    // 渠道一级、人二级：同一个人有多个来源就在各渠道各出现一次（只是引用，不复制资料）；没有来源的归「其他来源」
    const groups=[...Object.keys(SRC_LABELS),"other"].map(c=>({c,xs:people.filter(p=>c==="other"?!channelsOf(p).length:channelsOf(p).includes(c))})).filter(g=>g.xs.length);
    const gFolds=q?(S.contactSearchFolds||{}):prefs.folds.contacts;
    const group=g=>{const label=g.c==="other"?"其他来源":SRC_LABELS[g.c],folded=gFolds[g.c]===true,hit=g.xs.some(matches);
      return `<section class="contact-group" data-channel="${g.c}" ${hit?"":"hidden"}><button type="button" class="list-primary contact-group-h" data-nav-key="contact-fold-${g.c}" aria-label="${folded?"展开":"折叠"}${label}" aria-expanded="${!folded}" onclick="foldContactGroup('${g.c}')">${primaryContents(g.c==="other"?glyph("clients"):brandIcon(g.c,17),label,g.xs.length,true)}</button><div class="contact-group-body" ${folded?"hidden":""}>${g.xs.map(entry).join("")}</div></section>`;};
    return `<div class="list-nav contact-nav ${q?"searching":""}"><input id="contact-search" class="contact-search" aria-label="搜索联系人" placeholder="搜索联系人" value="${esc(S.contactQ||"")}" oninput="filterContactNav(this.value)"><div class="contact-entries">${groups.map(group).join("")}</div><p class="list-nav-empty" id="contact-search-empty" ${people.some(matches)?"hidden":""}>${people.length?"没有匹配的联系人":"暂无已收录联系人"}</p></div>`;
  }
  const clients=[...new Set([...(D.people||[]).filter(p=>p.kind==="客户"&&!p.guessed).map(p=>p.name),...listItems().filter(i=>homeOf(i).kind==="client").map(i=>homeOf(i).client)])].filter(Boolean);
  const ps=(D.projects||[]).map(p=>cell(p.name,{kind:"project",id:p.id},listDrop(p.id),projDot(p))).join("");
  return `<div class="list-nav">${primary("all","全部事项",null)}${primary("projects","项目",{kind:"category",id:"project"},ps)}${primary("daily","日常工作",{kind:"project",id:0})}${primary("clients","客户",{kind:"category",id:"client"},clients.map(name=>cell(name,{kind:"client",name})).join(""))}${primary("meetings","会议记录",null,"","meetings")}<div class="sep"></div>${primary("personal","个人生活",{kind:"category",id:"personal"})}</div>`;
}
function foldContactGroup(c){
  const searching=!!S.contactQ?.trim(), folds=searching?(S.contactSearchFolds||={}):listPrefs().folds.contacts;
  folds[c]=!folds[c];
  if(!searching)saveListPrefs();
  render();
}
function filterContactNav(value){
  if(value!==S.contactQ)S.contactSearchFolds={};
  S.contactQ=value;
  const q=String(value||"").trim().toLocaleLowerCase();let visible=0;
  document.querySelector(".contact-nav")?.classList?.toggle("searching",!!q);
  for(const row of document.querySelectorAll(".contact-entries [data-contact-name]")){
    row.hidden=!!q&&!row.dataset.contactName.toLocaleLowerCase().includes(q);
    if(!row.hidden)visible++;
  }
  const folds=q?(S.contactSearchFolds||{}):listPrefs().folds.contacts;
  for(const g of document.querySelectorAll(".contact-group")){
    g.hidden=!!q&&![...g.querySelectorAll("[data-contact-name]")].some(r=>!r.hidden);
    const folded=!!folds[g.dataset.channel], button=g.querySelector(".contact-group-h");
    button.setAttribute("aria-expanded",String(!folded));
    button.setAttribute("aria-label",(folded?"展开":"折叠")+button.querySelector(".lab").textContent);
    g.querySelector(".contact-group-body").hidden=folded;
  }
  const empty=document.querySelector("#contact-search-empty");if(empty)empty.hidden=visible>0;
}
function listDisplay(){
  const key=listSplit(), def=LIST_SPLITS.find(([k])=>k===key)[2], cur=listGroup();
  return `<div class="list-display"><button type="button" class="btn" id="list-display" aria-expanded="${!!S.listMenu}" aria-controls="list-display-options" onclick="S.listMenu=!S.listMenu;render();document.querySelector('#list-display')?.focus()">显示 ↓</button>${S.listMenu?`<div class="list-menu" id="list-display-options"><div class="list-menu-title">分组方式</div>${LIST_GROUPS.map(([k,l])=>`<button type="button" id="list-group-${k}" aria-pressed="${cur===k}" onclick="setListGroup('${k}')"><span class="list-menu-check">${cur===k?"✓":""}</span>${l}${def===k?'<small>默认</small>':""}</button>`).join("")}<label class="list-menu-toggle"><input id="list-hide-empty" type="checkbox" ${listPrefs().hideEmpty?"checked":""} onchange="listPrefs().hideEmpty=this.checked;saveListPrefs();render()">隐藏空分栏</label><button type="button" onclick="S.picking=!S.picking;S.pick=new Set();S.listMenu=false;render()">${S.picking?"结束多选":"多选事项"}</button></div>`:""}</div>`;
}
function listBar(items){
  const key=listSplit();
  return `<div class="list-tabs"><div class="list-filter-group"><div class="list-splits" role="group" aria-label="事项分栏">${LIST_SPLITS.map(([k,l])=>{
    const xs=items.filter(i=>listMatches(i,k));
    if(listPrefs().hideEmpty&&!xs.length&&k!==key&&k!=="need"&&k!=="new"&&k!=="all") return "";
    return `<button type="button" class="list-split ${key===k?"on":""} ${k==="done"?"ended":""}" aria-pressed="${key===k}" data-list-split="${k}" ${k==="new"?'title="最近三天收进的未结束事项"':""} onkeydown="listSplitKey(event,this)" onclick="pickListSplit('${k}')">${l}<span class="n">${xs.length}</span></button>`;
  }).join("")}${suggestButton()}</div>${suggestPanel()}</div><div class="list-toolbar">${waitingButton()}${listDisplay()}</div></div>${missedProjectWork()}`;
}
function listGroups(items,group=listGroup()){
  const buckets=new Map(), order=[];
  const put=(key,label,i)=>{ if(!buckets.has(key)){ buckets.set(key,{key,label,items:[]}); order.push(key); } buckets.get(key).items.push(i); };
  const actions=["确认计划","答复 AI","验收交付","分配事项","确认完成","查看准备材料","其他事项"];
  const progress=["正在做","排队中","等待处理","已结束"];
  const dates=["已逾期","今天到期","明天到期","本周内","更晚","截止未定"];
  const ended=["今天结束","近七天结束","更早结束","结束时间未记录","尚未结束"];
  for(const i of items){
    let key,label;
    if(group==="received"){
      key=String(i.created||"").slice(0,10);
      label=key===TODAY?"今天收进":key===addDays(TODAY,-1)?"昨天收进":key?key+" 收进":"收进时间未记录";
    }else if(group==="action") key=label=planWaits(i)?actions[0]:blockedAI(i)?actions[1]:i.status==="待验收"&&!isWorking(i)?actions[2]:i.status==="待确认"?actions[3]:hinted(i)?actions[4]:kidNeeds(i)?actions[5]:actions[6];
    else if(group==="date"){
      const diff=hasDeadline(i)?Math.round((new Date(String(i.due).slice(0,10)+"T00:00:00Z")-new Date(TODAY+"T00:00:00Z"))/864e5):null;
      key=label=diff===null?dates[5]:diff<0?dates[0]:diff===0?dates[1]:diff===1?dates[2]:diff<=7?dates[3]:dates[4];
    }else if(group==="progress") key=label=!isOpen(i)?progress[3]:isWorking(i)?progress[0]:listNeeds(i)||i.status==="卡住"?progress[2]:progress[1];
    else if(group==="project"){ const h=homeOf(i); key=h.kind==="project"?"project:"+h.project_id:h.kind==="client"?"client:"+h.client:h.kind; label=homeLabel(i); }
    else if(group==="source"){ const g=groupOf(i); key=g.key; label=g.label; }
    else if(group==="contact"){ const names=peopleFor(i); key=names[0]||"none"; label=names[0]||"未设置人物关系"; }
    else if(group==="person") key=label=i.status==="待确认"?"待分配":i.who==="AI"?"AI 负责":i.who==="我"?"我负责":i.owner_name||"他人负责";
    else if(group==="finished"){
      const at=String(i.finished||i.updated||"").slice(0,10);
      key=label=isOpen(i)?ended[4]:!/^\d{4}-\d{2}-\d{2}$/.test(at)?ended[3]:at>=TODAY?ended[0]:at>=addDays(TODAY,-6)?ended[1]:ended[2];
    }
    put(key||"all",label||"事项",i);
  }
  const fixed={action:actions,date:dates,progress,finished:ended}[group];
  const keys=fixed?fixed.filter(k=>buckets.has(k)):group==="received"?order.sort((a,b)=>a==="all"?1:b==="all"?-1:b.localeCompare(a)):order;
  return keys.map(k=>buckets.get(k));
}
/* 第一次进来还没有任何事项：不留空白，说清小清在做什么、下一步可以做什么 */
function firstRunEmpty(){
  const srcs=(typeof obHasSource==="function"&&obHasSource());
  return `<div class="first-empty"><div class="fe-face">${brandFace()}</div><h2>还没有事项</h2><p>${srcs?"小清正在读你的消息，有需要你处理的事会出现在这里。":"连上一个工作来源，小清就会把消息里的事整理成清单。"}</p><div class="fe-acts"><button class="btn pri" onclick="addOpen()">＋ 新建事项</button><button class="btn" onclick="S.setTab='tool';go('sys')">${srcs?"再连一个来源":"连接工作来源"}</button></div></div>`;
}
function listBody(items){
  if(!items.length&&!(D.items||[]).length) return firstRunEmpty();
  if(!items.length) return emptyList(listSplit()==="new"?"最近三天没有新收进的待办":listSplit()==="need"?"暂无需要你处理的事项":"当前分栏暂无事项");
  return listGroups(items,listPerspective()==="people"&&listSplit()!=="new"?"contact":listGroup()).map(g=>{
    const pid=g.key.startsWith("project:")?Number(g.key.slice(8)):g.key==="daily"?0:null;
    const rows=sortListRows(g.items);
    return `<section class="list-section" ${pid===null?"":listDrop(pid)}>${S.listContext&&g.label===contextTitle()?"":`<h2 class="sec-h ${g.label==="已逾期"?"late":""}">${g.label==="已逾期"?`逾期 ${g.items.length} 项`:`${esc(g.label)}<span class="n">${g.items.length}</span>`}</h2>`}<div class="list">${rows.map(i=>row(i,{drag:true,pick:!!S.picking})).join("")}</div></section>`;
  }).join("");
}
function contextTitle(){
  const c=S.listContext;
  if(S.listDirectory)return {projects:"项目",people:"联系人",meetings:"会议记录"}[S.listDirectory]||"事项";
  if(!c)return "";
  return c.kind==="project"?(projOf(c.id)?.name||(c.id===0?"日常工作":"项目已删除")):c.kind==="category"?({project:"项目",daily:"日常工作",client:"客户",personal:"个人生活",work:"工作"}[c.id]||"事项"):c.kind==="space"?"个人生活":["person","client"].includes(c.kind)?c.name:c.kind==="meeting"?((D.meetings||[]).find(m=>m.id===c.id)?.topic||"会议记录"):"事项";
}
function backToList(){
  const back=S.listBack||{};clearListSelection();S.listContext=null;S.listDirectory=back.directory||null;S.listPerspective=back.perspective||listPerspective();S.listSplit=back.split||listSplit();S.projectMenu=false;S.newProj=false;S.folderPanel=null;render();
}
function projectTopMenu(){
  const here=S.listContext?.kind==="project"&&projOf(S.listContext.id), projects=S.listDirectory==="projects";
  if(S.view!=="all"||S.q||(!here&&!projects))return "";
  return `<span class="project-menu-wrap"><button id="project-menu-button" class="btn" aria-label="项目操作" aria-expanded="${!!S.projectMenu}" aria-controls="project-menu-panel" onclick="S.projectMenu=!S.projectMenu;render();$('#project-menu-button')?.focus()">⋯</button>${S.projectMenu?`<div class="project-menu-panel" id="project-menu-panel">${here?`<button class="btn ghost" onclick="S.folderPanel=${here.id};S.projectMenu=false;loadProjectFolder(${here.id})">项目资料位置</button><button class="btn ghost" onclick="S.renaming=true;render();$('#proj-rename')?.focus()">重命名</button><button class="btn ghost" onclick="S.projectMenu=false;confirmRemoveProject(${here.id},${esc(JSON.stringify(here.name))})">删除项目</button>`:""}<button class="btn ghost" onclick="S.newProj=true;render();$('#proj-name')?.focus()">＋ 新建项目</button>${listProjectTools()}</div>`:""}</span>`;
}
function listProjectTools(){
  const here=S.listContext?.kind==="project"&&projOf(S.listContext.id);
  if(S.renaming&&here)return `<div class="project-edit"><input id="proj-rename" data-draft="proj-rename" value="${esc(here.name)}" maxlength="20" aria-label="项目名称" onkeydown="if(event.key==='Enter')renameProject(${here.id});if(event.key==='Escape'){S.renaming=false;render()}"><button class="btn pri" onclick="renameProject(${here.id})">保存</button></div>`;
  if(S.newProj)return `<div class="project-edit"><input id="proj-name" data-draft="proj-name" maxlength="20" placeholder="输入项目名称" aria-label="新项目名称" onkeydown="if(event.key==='Enter'&&!event.isComposing)newProject(null,'proj-name');if(event.key==='Escape'){S.newProj=false;render()}"><button class="btn pri" onclick="newProject(null,'proj-name')">创建项目</button><button class="btn ghost" onclick="S.newProj=false;render()">取消</button></div>`;
  return "";
}
function sortListRows(xs){
  const split=listSplit();
  if(split==="new") return xs.slice().sort((a,b)=>String(b.created).localeCompare(String(a.created))||b.n-a.n);
  if(split==="done") return xs.slice().sort((a,b)=>String(b.finished||b.updated||"").localeCompare(String(a.finished||a.updated||""))||b.n-a.n);
  return xs.slice().sort(byDue);
}
const PROJECT_BLOCK_ROWS=5;
const projectEmptyText=()=>({new:"最近三天没有新任务",need:"没有等你处理的事",due:"没有有截止的事项",ai:"AI 没有在做的事",all:"没有事项",done:"没有已结束的事项"})[listSplit()]||"没有事项";
function foldProjectBlock(id){ const b=listPrefs().folds.blocks; if(b[id])delete b[id]; else b[id]=true; saveListPrefs(); render(); }
/* 点一级「项目」：每个项目一个区块，直接列出当前分栏下它的事项；总数与顶部分栏同一口径 */
function projectsDirectory(){
  const P=D.projects||[], blocks=listPrefs().folds.blocks, split=listSplit();
  const items=contextItems({kind:"category",id:"project"}).filter(i=>listMatches(i,split));
  if(!P.length) return emptyList("还没有项目。进入任意项目后，可在右上角「⋯」里新建。");
  return `<div class="proj-overview">${P.map(p=>{
    const ctx=esc(JSON.stringify({kind:"project",id:p.id})), xs=sortListRows(contextItems({kind:"project",id:p.id},items));
    const late=xs.filter(i=>isOpen(i)&&hasDeadline(i)&&String(i.due).slice(0,10)<TODAY).length;
    if(!xs.length) return `<div class="proj-empty" data-project="${p.id}">${projDot(p)}<button type="button" class="proj-title" onclick="openListContext(${ctx})">${esc(p.name)}</button><span>· ${projectEmptyText()}</span></div>`;
    const folded=blocks[p.id]===true;
    return `<section class="list-section proj-block" data-project="${p.id}" ${listDrop(p.id)}><div class="proj-block-h group-actions"><button type="button" class="proj-block-toggle" data-nav-key="project-block-${p.id}" aria-label="${folded?"展开":"折叠"}${esc(p.name)}" aria-expanded="${!folded}" onclick="foldProjectBlock(${p.id})">${groupArrow}${projDot(p)}<b>${esc(p.name)}</b><span class="n">${xs.length}</span>${late?`<span class="late proj-late">逾期 ${late}</span>`:""}</button>${groupOpenButton("project-block-"+p.id,"打开项目 "+p.name,`openListContext(${ctx})`)}</div>${folded?"":`<div class="list">${xs.slice(0,PROJECT_BLOCK_ROWS).map(i=>row(i,{drag:true})).join("")}</div>${xs.length>PROJECT_BLOCK_ROWS?`<button type="button" class="proj-more" onclick="openListContext(${ctx})">查看全部 ${xs.length} 件</button>`:""}`}</section>`;
  }).join("")}</div>`;
}
function openListDirectory(kind){ S.listBack={directory:null,perspective:listPerspective(),split:listSplit()};S.projectMenu=false;clearListSelection(); S.listContext=null; S.listDirectory=kind; if(kind==="meetings") S.listSplit="all"; S.directoryQ=""; drafts.delete("directory-q"); go("all"); }
function listDirectoryPage(){
  if(S.listDirectory==="projects") return projectsDirectory();
  const people=S.listDirectory==="people", q=String(S.directoryQ||"").trim();
  const search=`<input class="who-q" data-draft="directory-q" value="${esc(q)}" placeholder="${people?"搜索联系人":"搜索会议"}" aria-label="${people?"搜索联系人":"搜索会议"}" oninput="S.directoryQ=this.value;render()">`;
  let body;
  if(people){
    const all=contactsOf(filteredListItems().filter(i=>listMatches(i,listSplit()))).people, folded=peopleFolded();
    body=PEOPLE_KINDS.map(kind=>{
      const xs=all.filter(p=>whoKind(p.name,p.kind==="客户",p.kind==="好友")===kind&&(!q||p.name.includes(q))), open=!!q||!folded.has(kind);
      return xs.length?`<section><button class="sec-h" aria-expanded="${open}" onclick="foldKind('${kind}')">${kind}<span class="n">${xs.length}</span></button>${open?`<div class="directory-list">${xs.map(p=>`<button class="directory-entry" onclick="openPerson(${esc(JSON.stringify(p.name))})"><span><b>${esc(p.name)}</b><small>${esc(oneLine(p))}</small></span>${channelIcons(p)}<span class="n">${p.items.length} 项</span></button>`).join("")}</div>`:""}</section>`:"";
    }).join("");
  }else body=`<div class="directory-list">${(D.meetings||[]).filter(m=>!q||String(m.topic||"").includes(q)).map(m=>`<button class="directory-entry" onclick="openMeeting(${esc(JSON.stringify(m.id))})"><span><b>${esc(m.topic||"会议")}</b><small>${esc(String(m.at||"").slice(0,16))}</small></span><span class="n">${contextItems({kind:"meeting",id:m.id}).filter(isOpen).length} 项</span></button>`).join("")}</div>`;
  return `${search}${body||emptyList("暂无匹配记录")}`;
}
function allPage(){
  listPrefs();
  if(S.listDirectory==="meetings"){
    const meetings=filteredListItems().filter(i=>originOf(i).kind==="会议");
    return listBar(meetings)+(listSplit()==="all"?listDirectoryPage():listBody(meetings.filter(i=>listMatches(i,listSplit()))));
  }
  if(S.listDirectory) return listBar(S.listDirectory==="projects"?contextItems({kind:"category",id:"project"}):contextItems())+listDirectoryPage();
  const ctx=S.listContext, all=contextItems(), shown=all.filter(i=>listMatches(i,listSplit()));
  S.pick=new Set([...S.pick].filter(n=>shown.some(i=>i.n===n)));
  const top=todayTop(), reminders=!ctx&&listSplit()!=="done"?remind("今天"):"";
  let body=listBody(shown);
  if(["person","client"].includes(ctx?.kind)) body=personPage(ctx.name,shown,false,ctx.kind==="client"?"客户":contactsOf(all).people.find(p=>p.name===ctx.name&&(!ctx.id||p.id===ctx.id))?.kind||whoKind(ctx.name),true,ctx.id)+body;
  if(ctx?.kind==="meeting"){ const e=entityFromKey("m:"+ctx.id); if(e) body=meetingPage(e,shown,false,true)+body; }
  const batchActions=listSplit()==="done"?`<button class="btn" ${S.pick.size?"":"disabled"} onclick="groupRestore([...S.pick])">恢复事项</button>`
    :[ ["me","我来做"],["ai","交给 AI"],["cancel","取消事项"] ].map(([k,l])=>`<button class="btn" ${S.pick.size?"":"disabled"} onclick="groupDo([...S.pick],'${k}')">${l}</button>`).join("");
  const batch=S.picking?`<div class="batch">已选 ${S.pick.size} 项${batchActions}<button class="btn pri" ${S.pick.size?"":"disabled"} onclick="S.moving=[...S.pick];render()">移动至…</button><button class="btn ghost" onclick="S.picking=false;S.pick=new Set();render()">结束多选</button></div>`:"";
  return top+listBar(all)+reminders+body+batch+(listSplit()!=="done"?settlingBlock():"")+(!ctx&&listSplit()==="need"?closedByAI():"")+(!ctx&&listSplit()==="all"?laterBlock():"");
}
function laterBlock(){
  const M=D.memory||{}, n=(M.waiting||[]).length+(M.recent||[]).filter(m=>m.label==="还没定").length;
  return n?`<details class="later" ${S.laterOpen?"open":""} ontoggle="S.laterOpen=this.open"><summary class="sec-h">待后续确认<span class="n">${n}</span></summary>${laterList()}</details>`:"";
}
function settlingBlock(){
  const list=D&&D.settling_chats||[]; if(!list.length) return "";
  const rows=list.map(c=>`<div class="row flat settle-row"><span class="settle-dot"></span><div class="settle-main"><div class="settle-t">${esc(c.title||c.chat||"新对话")}</div><div class="settle-s">${esc(c.chat||c.who||"")}${c.count>1?` · ${c.count} 条消息`:""} · 约 ${c.settle_in||1} 分钟后收进</div></div><span class="pill" style="opacity:.72">生成中</span></div>`).join("");
  return `<div class="settle-sec"><div class="sec-h">正在进行中<span class="n">${list.length}</span><span class="aside">对话结束后自动收进待办</span><button class="btn ghost" style="margin-left:auto;padding:2px 8px;font-size:12px" onclick="flushSettling()">立即收进</button></div><div class="list">${rows}</div></div>`;
}
async function flushSettling(){
  if(!LIVE) return toast("演示模式下已模拟收进");
  try{ await api("/api/chat/flush",{}); toast("正在收进待办…"); setTimeout(load,1500); }
  catch(e){ toast(e.message||"操作失败"); }
}
/* 下班了：顶部栏「立即同步」旁一枚小标签，一句话说清——小清下班了、现在管什么、几点上班；点开去调运行时段。
   左下角只写「已下班」，放得下；完整的话在标签的悬停提示里。上班或一直运行时不出现 */
function offHoursBar(){
  const r=((D||{}).settings||{}).run||{}, x=r.state||{};
  if(!r.chosen||r.mode==="always"||!["after_hours","owner"].includes(x.why)) return "";
  const urgent=r.mode==="urgent", owner=x.why==="owner";
  const [lead,why]=owner?["下班时间","，你在用，小清照常做"]:["小清已下班",urgent?"，只提醒急事":"，暂停收新消息"];
  const when=!owner&&x.when?` · ${x.when} 上班`:"";
  const full=owner?`下班时间，你在用，小清先照常做；你离开后${urgent?"只盯紧急消息（@你、私聊、催你的）":"就停下"}。`
    :urgent?`已下班。有紧急消息（@你、私聊、催你的）会通知你${x.when?`；${x.when} 正常开始`:""}。`:`已下班，暂停扫描新消息、不收新事项${x.when?`；${x.when} 自动恢复`:""}。`;
  return `<button type="button" class="duty" onclick="S.setTab='run';go('sys')" title="${esc(full)} 点击调整运行时段"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M13.2 9.6A5.6 5.6 0 0 1 6.4 2.8a5.6 5.6 0 1 0 6.8 6.8Z"/></svg><span><b>${lead}</b><span class="why">${why}</span><span class="when">${esc(when)}</span></span></button>`;
}
/* 今天的最上面：未完成的配置项，以及配置进行中 */
/* 在等的事：「等…就提醒我」。已发生的高亮、只放一个主操作（已告知）；其余收进展开 */
const REMS=()=>(D&&D.reminders)||[];
const remsOf=f=>REMS().filter(f);
function remWhen(r){
  const h=r.hit;
  if(r.status==="hit") return [h&&h.where,h&&h.at?String(h.at).replace("T"," ").slice(5,16):""].filter(Boolean).join(" · ");
  return [r.person,r.days?`等了 ${r.days} 天`:"今天开始等",r.due?(r.late?`已过期限 ${r.due.slice(5)}`:`期限 ${r.due.slice(5)}`):""].filter(Boolean).join(" · ");
}
function remRow(r,where){
  const hit=r.status==="hit", open=S.remOpen===r.id, then=r.then_do?`<span class="rem-then">→ ${esc(r.then_do)}</span>`:"";
  const item=r.n&&where!=="item"?`<button class="lnk" onclick="openItem(${r.n})">#${r.n}${r.title?` ${esc(r.title.slice(0,18))}`:""}</button>`:"";
  const more=!open?"":`<div class="rem-more">${hit&&r.hit.quote?`<blockquote class="about-quote">${esc(r.hit.quote)}</blockquote>`:r.quote?`<blockquote class="about-quote">${esc(r.quote)}</blockquote>`:""}
    <div class="rem-acts">${item}<span class="rem-src">${esc(r.source)}</span><span style="flex:1"></span>${hit?`<button class="btn ghost" onclick="remDraft(${r.id})">帮我起草消息</button><button class="btn ghost" onclick="remAct(${r.id},'notyet')">还没好</button>`
      :`${r.kind==="watch"?"":remFix(r)}<button class="btn ghost" onclick="remAct(${r.id},'cancel')">${r.kind==="watch"?"不盯了":"不等了"}</button>`}</div></div>`;
  return `<div class="rem-row${hit?" hit":""}${open?" open":""}"><button type="button" class="rem-main" aria-expanded="${open}" onclick="S.remOpen=${open?"null":r.id};render()"><span class="rem-dot" aria-hidden="true"></span><span class="rem-txt"><b>${esc(r.wait_for)}${hit?"":""}</b>${then}<small>${esc(remWhen(r))||"&nbsp;"}</small></span></button>${hit?`<button class="btn pri rem-go" onclick="remAct(${r.id},'done')">${r.kind==="watch"?"知道了":"已告知"}</button>`:""}${more}</div>`;
}
/* 判错了一步改：其实是本人的事（变成本人事项），或者已经在某件事里（并进它的对话） */
function remFix(r){
  const open=(D.items||[]).filter(i=>i.n&&!["完成","取消"].includes(i.status)).slice(0,80);
  const pick=S.remPick===r.id?`<span class="sg-pick">${choiceField({id:`rem-n-${r.id}`,label:"并进哪件事",value:r.n||open[0]?.n,rows:open.map(i=>[i.n,`#${i.n} ${String(i.title).slice(0,24)}`])})}<button class="btn" onclick="remAct(${r.id},'merge',+$('#rem-n-${r.id}').value)">并进</button></span>`
    :`<button class="btn ghost" onclick="S.remPick=${r.id};render()">已经在 #N 里…</button>`;
  return `<button class="btn ghost" onclick="remAct(${r.id},'mine')">这是我的事</button>${pick}`;
}
/* 今天：已发生的置顶；还在等的收成一行，点开看 */
function scopedWaits(){
  const all=REMS().filter(r=>r.status==="hit"||r.status==="open");
  const ctx=S.listContext;if(!ctx)return all;
  const ids=new Set(contextItems(ctx,listItems()).map(i=>i.n));
  return all.filter(r=>{const item=r.n&&byN(r.n),parent=item&&childOf(item);return (r.n&&ids.has(r.n))||(parent&&ids.has(parent.n))||(["person","client"].includes(ctx.kind)&&r.person===ctx.name);});
}
const projectMemoryItems=id=>contextItems({kind:"project",id},listItems()).filter(isOpen);
function openMemoryItems(id){
  S.q="";S.listSplit="all";openListContext({kind:"project",id});
}
function missedProjectWork(){
  const ctx=S.listContext;
  if(S.view!=="all"||S.listDirectory&&S.listDirectory!=="projects"||ctx&&ctx.kind!=="project")return "";
  const rows=(D.memory?.project_suggestions||[]).filter(x=>!ctx||x.project_id===ctx.id);
  if(!rows.length)return "";
  return `<details class="intake-suggestions" ${S.pmSuggestions?"open":""} ontoggle="S.pmSuggestions=this.open"><summary>可能漏掉的事 · ${rows.length}</summary>${rows.map(x=>sgRow({title:x.title,
    meta:[[x.project],[x.version],[x.why,"grow"],[x.url?`<a href="${esc(x.url)}" target="_blank" rel="noopener">查看来源 ↗</a>`:"","html"]],
    acts:`<button class="btn" onclick="decideMissed(this,${x.id},'accept')">加为事项</button><button class="btn ghost" onclick="decideMissed(this,${x.id},'ignore')">忽略</button>`})).join("")}</details>`;
}
/* 建议、可能漏掉的事：一行一条。标题最多两行；下面一行写来源（谁、哪篇文档或哪个群、什么时候），再一行原话；按钮在右边。
   不用事项列表的 .row（那是「勾选框 · 标题 · 时间」三列，标题会被塞进勾选框那一列） */
function sgRow({title,meta=[],quotes=[],acts=""}){
  const parts=meta.filter(([v])=>v).map(([v,how])=>how==="html"?`<span class="sg-link">${v}</span>`:`<span class="${how==="grow"?"sg-grow":""}" title="${esc(v)}">${esc(v)}</span>`).join("");
  const shown=quotes.length>3?quotes.slice(0,2):quotes;
  const said=shown.map(q=>`<div class="sg-quote" title="${esc(q)}">“${esc(q)}”</div>`).join("")+(shown.length<quotes.length?`<div class="sg-quote">还有 ${quotes.length-shown.length} 件</div>`:"");
  return `<div class="sg-row"><div class="sg-main"><b class="sg-t" title="${esc(title)}">${esc(title)}</b>${parts?`<div class="sg-meta">${parts}</div>`:""}${said}</div><div class="sg-acts">${acts}</div></div>`;
}
/* 一行原话「[文档或群 2026-12-02 12:04 谁] - [ ] 原话」 → 谁、在哪、什么时候、原话 */
function quoteParts(quote){
  const m=String(quote||"").match(/^\[([^\]]*)\]\s*([\s\S]*)$/); if(!m) return {line:String(quote||"").trim()};
  const t=m[1].match(/(\d{4})-(\d{2}-\d{2})[ T](\d{2}:\d{2})(?::\d{2})?/);
  const place=(t?m[1].slice(0,t.index):m[1]).trim(), who=(t?m[1].slice(t.index+t[0].length):"").trim();
  return {place,who:["文档","发送人未确定"].includes(who)?"":who,when:t?`${t[2]} ${t[3]}`:"",line:m[2].replace(/^[-*]\s*(\[[ xX]\]\s*)?/,"").trim()};
}
/* 一条建议可能是一场会里分给本人的几件事（原话一件一行）：谁 @ 了你、哪篇文档、什么时候、可能已经是哪件事；原话每件一行 */
function suggestionMeta(x){
  const qs=String(x.quote||"").split("\n").map(quoteParts).filter(q=>q.line), [where,...more]=String(x.source||"").split(" · ");
  const doc=/^文档「/.test(where||""), t=String(x.title||""), who=[...new Set(qs.map(q=>q.who).filter(Boolean))];
  const people=who.length>2?`${who.slice(0,2).join("、")} 等 ${who.length} 人`:who.join("、");
  const quotes=qs.map(q=>q.line.startsWith(t)&&q.line.length>t.length?q.line.slice(t.length).replace(/^[：:，,\s]+/,""):q.line).filter(Boolean);   // the title is not said twice
  return {quotes,meta:[[people?(doc?`${people} @ 了你`:`${people} 说的`):""],[where||(qs[0]||{}).place||"","grow"],[(qs[0]||{}).when||""],...more.map(m=>[m,"grow"])]};
}
async function decideMissed(button,id,action){
  button.disabled=true;
  try{await api("/api/organize",{expected:id,action});await load();toast(action==="accept"?"已加为事项":"已忽略");}
  catch(err){toast(err.message||"处理失败，请重试");}
  finally{button.disabled=false;}
}
/* 「建议」: what may be the owner's but is not sure, from meetings, chats and documents that @ them. Its button follows the item filters when suggestions are pending; the list takes each one in, puts it into an item it is already in, or lets it go. */
const hintOf=x=>{ const m=String(x.source||"").match(/可能(?:接着|就是) #(\d+)/); return m?+m[1]:null; };
function suggestionRows(){
  return (D.suggestions||[]).map(x=>{ const n=hintOf(x), picking=S.sgPick===x.id;
    const open=(D.items||[]).filter(i=>i.n&&!["完成","取消"].includes(i.status)).slice(0,80);
    const pick=picking?`<span class="sg-pick">${choiceField({id:`sg-n-${x.id}`,label:"并进哪件事",value:n||open[0]?.n,
      rows:open.map(i=>[i.n,`#${i.n} ${String(i.title).slice(0,24)}`])})}<button class="btn" onclick="decideSuggestion(this,'${esc(x.id)}','merge',+$('#sg-n-${esc(x.id)}').value)">并进</button></span>`:"";
    return sgRow({title:x.title,...suggestionMeta(x),
      acts:`<button class="btn pri" onclick="decideSuggestion(this,'${esc(x.id)}','accept')">收进事项</button>`
        +(n&&!picking?`<button class="btn" onclick="decideSuggestion(this,'${esc(x.id)}','merge',${n})">已经在 #${n} 里</button>`:"")
        +(picking?pick:`<button class="btn" onclick="S.sgPick='${esc(x.id)}';render()">${n?"在别的事项里…":"已经在某件事里…"}</button>`)
        +`<button class="btn ghost" onclick="decideSuggestion(this,'${esc(x.id)}','dismiss')">忽略</button>`}); }).join("");
}
function suggestionList(){
  if(!D.suggestions?.length) return "";
  return `<details class="intake-suggestions" ${S.showSuggestions?"open":""} ontoggle="S.showSuggestions=this.open"><summary>建议 · ${D.suggestions.length}</summary>${suggestionRows()}</details>`;
}
const SG_SEEN="xx-sg-seen";
const sgSeen=()=>{ try{ return new Set(JSON.parse(localStorage.getItem(SG_SEEN)||"[]")); }catch(e){ return new Set(); } };
function suggestButton(){
  const list=D?.suggestions||[]; if(!list.length) return "";
  const seen=sgSeen(), fresh=list.filter(x=>!seen.has(x.id)).length;
  return `<button type="button" class="list-split suggestion-split" id="sugg-btn" onclick="toggleSuggestions()" aria-controls="suggestion-panel" aria-expanded="${!!S.sugg}" title="${fresh?`有 ${fresh} 条新建议`:"建议"}">建议<span class="n">${list.length}</span></button>`;
}
function toggleSuggestions(){
  S.sugg=!S.sugg; S.health=false; S.sgPick=null; S.listMenu=false; S.waitPanel=false;
  if(S.sugg){ try{ localStorage.setItem(SG_SEEN,JSON.stringify([...new Set([...sgSeen(),...(D.suggestions||[]).map(x=>x.id)])].slice(-300))); }catch(e){} }
  render();
  document.querySelector("#sugg-btn")?.focus?.({preventScroll:true});
}
function suggestPanel(){
  if(!S.sugg||!D?.suggestions?.length) return "";
  return `<div class="health-panel sugg-panel" id="suggestion-panel" role="region" aria-label="建议"><div class="sg-head"><b>建议 ${D.suggestions.length}</b><span>可能是你的事，还拿不准，由你定：收进事项、并进已有的事，或者忽略。</span></div>${suggestionRows()}
    <div class="hl-foot"><span></span><button class="btn ghost" onclick="toggleSuggestions()">收起</button></div></div>`;
}
async function decideSuggestion(button,id,action,n){
  const controls=button.parentElement.querySelectorAll("button,select");
  if(button.disabled)return;
  controls.forEach(b=>b.disabled=true);
  try{await api("/api/intake/decision",{id,action,...(n?{n}:{})});D.suggestions=D.suggestions.filter(x=>x.id!==id);S.sgPick=null;
    if(!D.suggestions.length) S.sugg=false;
    render();toast(action==="accept"?"已收进事项":action==="merge"?`已并进 #${n}`:"已忽略");await load();}
  catch(e){controls.forEach(b=>b.disabled=false);toast(e.message||"保存失败，请重试");}
}
function waitingButton(){
  const list=scopedWaits(),hits=list.filter(r=>r.status==="hit"),pending=list.filter(r=>r.status==="open");
  if(!list.length)return "";
  return `<div class="wait-tool"><button id="waiting-button" class="btn ghost waiting-button" aria-expanded="${!!S.waitPanel}" aria-controls="waiting-popover" onclick="S.waitPanel=!S.waitPanel;render();$('#waiting-button')?.focus()">${hits.length?'待跟进':'在等'} ${list.length}${hits.length?'<span class="waiting-dot" aria-label="有已发生的提醒"></span>':''}</button>${S.waitPanel?`<section class="waiting-popover" id="waiting-popover" role="region" aria-label="等待提醒"><div class="waiting-head"><b>等待提醒</b><button class="btn ghost" aria-label="关闭等待提醒" onclick="closeWaiting()">×</button></div><div class="waiting-scroll">${hits.length?`<h3>已发生 ${hits.length}</h3><div class="rem-list">${hits.map(r=>remRow(r,"today")).join('')}</div>`:''}${pending.length?`<h3>仍在等 ${pending.length}</h3><div class="rem-list">${pending.map(r=>remRow(r,"today")).join('')}</div>`:''}</div></section>`:''}</div>`;
}
function closeWaiting(){S.waitPanel=false;render();$('#waiting-button')?.focus?.();}
function waitBlock(){
  const hits=remsOf(r=>r.status==="hit"), waits=remsOf(r=>r.status==="open"&&r.kind!=="watch");
  if(!hits.length&&!waits.length) return "";
  const fold=waits.length?`<details class="rem-fold"${S.remFold?" open":""} ontoggle="S.remFold=this.open"><summary>还在等 ${waits.length} 件</summary><div class="rem-list">${waits.map(r=>remRow(r,"today")).join("")}</div></details>`:"";
  return `<section class="rem-sec"><div class="sec-h">在等的事${hits.length?`<span class="n hot">${hits.length} 件已发生</span>`:`<span class="n">${waits.length}</span>`}</div>${hits.length?`<div class="rem-list">${hits.map(r=>remRow(r,"today")).join("")}</div>`:""}${fold}</section>`;
}
/* 事项详情「这件事」里：在等什么；没有的话一个安静的入口 */
function aboutWait(i){
  const mine=remsOf(r=>r.n===i.n), live=!["完成","取消"].includes(i.status);
  const rows=mine.map(r=>remRow(r,"item")).join("");
  const form=S.remAdd&&S.remAdd.n===i.n?remForm({n:i.n,rid:i.rid}):"";
  if(!rows&&!form) return "";
  return `<div class="about-wait"><span class="k">在等</span><div class="rem-list">${rows}</div>${form}</div>`;
}
function aboutWaitLink(i){
  return !["完成","取消"].includes(i.status)&&!(S.remAdd&&S.remAdd.n===i.n)?`<a href="#" class="quiet-link" style="margin:0" onclick="S.remAdd={n:${i.n}};render();return false">等某件事后提醒我</a>`:"";
}
/* 同事、客户页「盯着」：盯的事、要记住的日子在一起 */
const WATCH_PRESETS=[["回复了报价","跟进报价"],["签了合同","发资料"],["提到续费或抱怨","马上告诉我"]];
function watchPart(p,client){
  const q=esc(JSON.stringify(p.name)), mine=remsOf(r=>r.person===p.name), dates=client?dateRows(p):"";
  const a=S.kdAsk&&S.kdAsk.name===p.name?S.kdAsk:null, said=a?(a.busy?"小清在改…":[...(a.acts||[]),a.reply].filter(Boolean).join("　")):"";
  const adding=S.remAdd&&S.remAdd.person===p.name;
  const presets=client&&!adding?WATCH_PRESETS.filter(([w])=>!mine.some(r=>r.wait_for===`${p.name}${w}`)).map(([w,t])=>`<button class="chip" onclick="remPreset(${q},'${w}','${t}')">＋ ${esc(w)}</button>`).join(""):"";
  const rows=mine.map(r=>remRow(r,"person")).join("")+dates;
  return `<div class="pc-sec"><div class="pc-t">盯着${mine.length+(client?(p.dates||[]).length:0)?`<span class="n">${mine.length+(client?(p.dates||[]).length:0)}</span>`:""}<span style="flex:1"></span>${adding?"":`<button class="btn ghost" onclick="S.remAdd={person:${q}};render()">＋ 盯一件事</button>`}</div>
    ${rows?`<div class="rem-list">${rows}</div>`:""}${adding?remForm({person:p.name,watch:true}):""}${presets?`<div class="chips rem-presets">${presets}</div>`:""}
    ${client?`<div class="pc-ask"><input id="kd-ask" data-draft="kd-ask:${esc(p.name)}" maxlength="300" placeholder="要记的日子，比如：生日 3 月 12 日；续费前一个月提醒我" aria-label="跟小清说要记的日子" onkeydown="if(event.key==='Enter'&&!event.isComposing)askDates(${q})"><button class="btn" ${a&&a.busy?"disabled":""} onclick="askDates(${q})">发送</button></div>${said?`<div class="pc-said">${esc(said)}</div>`:""}`:""}</div>`;
}
function remForm(ctx){
  const id=ctx.n?`i${ctx.n}`:"p";
  return `<div class="rem-form" role="group" aria-label="等…就提醒我"><input id="rem-w-${id}" data-draft="rem-w-${id}" maxlength="60" placeholder="${ctx.person?`等${esc(ctx.person)}…（例如：回复报价）`:"等什么（例如：App 审核通过）"}" aria-label="等什么">
    <input id="rem-t-${id}" data-draft="rem-t-${id}" maxlength="60" placeholder="然后做什么（选填）" aria-label="然后做什么"><input id="rem-d-${id}" type="date" aria-label="期限（选填）" title="期限（选填）">
    <div class="rem-acts"><span style="flex:1"></span><button class="btn ghost" onclick="S.remAdd=null;render()">取消</button><button class="btn pri" onclick='remSave(${esc(JSON.stringify(ctx))})'>保存</button></div></div>`;
}
async function remCall(body,done){
  if(!LIVE){ toast("演示模式下暂不支持"); return false; }
  try{ await api("/api/reminders",body); if(done) toast(done); await load(); return true; }catch(e){ toast(e.message||"没有保存"); return false; }
}
async function remSave(ctx){
  const id=ctx.n?`i${ctx.n}`:"p", w=($("#rem-w-"+id)?.value||"").trim(), t=($("#rem-t-"+id)?.value||"").trim(), d=$("#rem-d-"+id)?.value||"";
  if(!w) return $("#rem-w-"+id)?.focus();
  const wait=ctx.person&&!w.includes(ctx.person)?`${ctx.person}${w.replace(/^等/,"")}`:w.replace(/^等/,"");
  if(await remCall({op:"add",wait_for:wait,then_do:t,due:d||null,person:ctx.person||"",n:ctx.n||null,rid:ctx.rid||"",watch:!!ctx.watch},"记下了，发生了会提醒你")){
    ["rem-w-","rem-t-"].forEach(k=>drafts.delete(k+id)); S.remAdd=null; render(); }
}
const remPreset=(name,w,t)=>remCall({op:"add",wait_for:`${name}${w}`,then_do:t,person:name,watch:true},`在盯着：${name}${w}`);
async function remAct(id,op,n){
  const r=REMS().find(x=>x.id===id);
  if(r){ if(op==="cancel"){ r.status="cancelled"; } else if(op==="done"){ r.status=r.kind==="watch"?"open":"done"; r.hit=null; } else if(op==="notyet"){ r.status="open"; r.hit=null; }
    else if(op==="mine"||op==="merge"){ r.status=op; } }
  S.remOpen=null; S.remPick=null; render();
  await remCall({op,id,...(n?{n}:{})},{done:"好的，这件关掉了",notyet:"好，这条不算，接着等",cancel:"不等了",mine:"已变成你的事项",merge:`已并进 #${n}`}[op]);
}
async function remDraft(id){
  const r=REMS().find(x=>x.id===id); if(!r) return;
  const h=r.hit||{}, text=`帮我起草一条${r.person?`发给${r.person}的`:""}消息，我自己发，你不要代发：${r.then_do||`告诉对方${r.wait_for}`}。背景：${r.wait_for}已经发生${h.where?`（${h.where}）`:""}${h.quote?`，原话：「${h.quote}」`:""}。`;
  if(!LIVE) return toast("演示模式下暂不支持");
  if(r.n&&byN(r.n)){
    openItem(r.n);
    xbForItem(byN(r.n));
    if(S.view==="xiaobo") await itemXbOpen(r.n);
    return xbSend(text);
  }
  go("xiaobo");
  return xbSend(text);
}
function todayTop(){
  if(aiDown().length) return "";   // the AI that is out is said at the top of every page; nothing else competes with it
  const left=setupProblems();
  if(setupBusy()) return `<div class="pg-card" onclick="S.ob={step:OB.findIndex(x=>x.key==='ai'),started:true};render()">${progressBoard(setupSteps())}</div>`;
  return left.length?`<div class="sum bad" style="cursor:pointer" onclick="openFix('${left[0].key}')"><div><b>有 ${left.length} 件事要你处理</b><br><span>${left.map(x=>esc(x.title.split("：")[0])).join("、")}，不处理会影响使用</span></div><button class="btn pri">前往处理</button></div>`:"";
}
const remind = all => { if(all!=="今天") return ""; const r=remindRows(); return r.length?`<div class="sec-h">${TERM.sec.remind}<span class="n">${r.length}</span></div><div class="list">${r.join("")}</div>`:""; };
/* ---------- 事项页左栏：按来源 / 按联系人 / 按分工 / 按项目，在左栏顶上直接切 ----------
   最近：有事的会议、同事、客户、群聊、任务列表混在一起，等你的排前面（像聊天软件的会话列表）
   通讯录：打过交道的所有人，客户、同事分开；点一个人，右边是TA（理解默认收起）和TA的事 */
const DIMS=[["recent","按来源"],["people","按联系人"],["due","按截止时间"],["type","按分工"],["proj","按项目"]];

const dimSeg = by => `<div class="seg dim-seg" role="tablist" aria-label="事项分组方式">${DIMS.map(([k,l])=>`<button class="${k===by?"on":""}" role="tab" aria-selected="${k===by}" onclick="setDim('${k}')">${l}</button>`).join("")}</div>`;
function setDim(k){ S.dim=k; S.who=null; S.ent=null; S.whoQ=""; drafts.delete("who-q"); try{ localStorage.setItem("xinxiang.dim",k); }catch(e){} render(); }

const split = (left,right) => `<div class="proj-grid"><div class="proj-list${String(S.whoQ||"").trim()?" q":""}">${left}</div><div>${right}</div></div>`;
const PEOPLE_KINDS=["客户","同事","好友"];   // 微信来的默认好友；同事、客户只由你来标
const personInfo = (name,id=null) => {const list=(D.people||[]).filter(p=>id?p.id===id:p.name===name);return list.length===1?list[0]:null;};
const contactKey=p=>p.id||"legacy:"+p.name;
const whoKind = (name,client,friend) => { const p=personInfo(name), t=((D.settings||{}).people||{})[name]; return PEOPLE_KINDS.includes(t)?t:p?p.kind:client?"客户":friend?"好友":"同事"; };
const shortAt = at => { const s=String(at||"").replace("T"," "); return s.startsWith(D.today||"~")?s.slice(11,16):s.slice(5,10).replace("-","/"); };
const hideCell = name => { const q=String(S.whoQ||"").trim(); return q&&!String(name).includes(q)?' style="display:none"':""; };
function filterCells(q){ S.whoQ=q; q=String(q||"").trim(); document.querySelectorAll(".proj-list").forEach(e=>e.classList?.toggle("q",!!q)); document.querySelectorAll(".proj-list [data-name]").forEach(e=>{ e.style.display=!q||e.dataset.name.includes(q)?"":"none"; }); }
/* 客户 / 同事 / 好友 each fold away; remembered on this computer. Searching shows the folded ones too */
const PEOPLE_FOLD_KEY="people.fold";
function peopleFolded(){ try{ return new Set(JSON.parse(localStorage.getItem(PEOPLE_FOLD_KEY)||"[]")); }catch(e){ return S.peopleFold||new Set(); } }
function foldKind(kind){ const f=peopleFolded(); f.has(kind)?f.delete(kind):f.add(kind); S.peopleFold=f; try{ localStorage.setItem(PEOPLE_FOLD_KEY,JSON.stringify([...f])); }catch(e){} render(); }
const findBox = ph => `<input class="who-q" data-draft="who-q" value="${esc(S.whoQ||"")}" placeholder="${ph}" aria-label="${ph}" oninput="filterCells(this.value)">`;
const rowsOf = (list,pick) => `<div class="list">${list.slice().sort(byDue).map(i=>row(i,{pick})).join("")}</div>`;
const emptyList = t => `<div class="list"><div class="empty">${t||"暂无事项"}</div></div>`;
/* 一件事属于谁：说这句话的人；没有人就是那场会、那个群、那个任务列表 */
function entityOf(i){
  const o=originOf(i);
  if(o.person) return {key:"p:"+o.person, name:o.person, kind:whoKind(o.person,o.client,o.friend), person:o.person};
  if(o.kind==="会议"){ const m=(D.meetings||[]).find(x=>x.id===o.meeting); return {key:"m:"+(o.meeting||o.group), name:o.group!=="会议"?o.group:"会议", kind:"会议", meeting:m||null, at:m?m.at:o.at}; }
  if(o.kind==="聊天") return {key:"g:"+o.group, name:o.group, kind:o.client?"客户":"群聊"};
  if(o.kind==="手动") return {key:"s:手动", name:"手动创建", kind:"自己"};
  return {key:"s:"+o.group, name:o.group, kind:o.kind};
}
function entitiesOf(list){
  const m=new Map();
  for(const i of list){ const e=entityOf(i); if(!m.has(e.key)) m.set(e.key,{...e,items:[]}); m.get(e.key).items.push(i); }
  const need=e=>e.items.filter(needsYou).length, last=e=>e.items.reduce((t,i)=>{ const x=String(i.updated||i.created||""); return x>t?x:t; },String(e.at||""));
  return [...m.values()].map(e=>({...e,need:need(e),last:last(e)})).sort((a,b)=>(b.need>0)-(a.need>0)||(b.last>a.last?1:b.last<a.last?-1:0));
}
const TAG_CLS={"客户":"amber","会议":"blue"};
const entTag = e => e.kind===e.name||e.kind==="自己"?"":`<span class="pill ${TAG_CLS[e.kind]||""}">${esc(e.kind)}</span>`;
const betaTag=id=>id==="wechat"?`<span class="beta-tag" title="可能漏读消息，仅供测试，不够稳定">Beta</span>`:"";
const SRC_LABELS={feishu:"飞书",wechat:"微信",wecom:"企业微信",dingtalk:"钉钉",slack:"Slack",telegram:"电报",mail:"邮箱",jira:"Jira",tencent_meeting:"腾讯会议"};
function itemChannel(i){
  const q=String(i.quote||""), l=String(i.source_url||i.link||""), s=String(i.source||""), o=originOf(i), g=String(o.group||"");
  if(WECOM_ID.test(q.split("]")[0].slice(0,160))||WECOM_ID.test(g)||String(o.person||"").startsWith("企业微信联系人")) return "wecom";
  if(String(o.meeting||"").startsWith("tencent_meeting-")) return "tencent_meeting";
  if(o.channel&&SRC_LABELS[o.channel]) return o.channel;
  if(/^\[微信\s*·/.test(q)||g.startsWith("微信")) return "wechat";
  if(/^\[企业微信\s*·/.test(q)||g.startsWith("企业微信")||String(o.meeting||"").startsWith("wecom-")) return "wecom";
  if(/^\[钉钉\s*·/.test(q)||g.startsWith("钉钉")||String(o.meeting||"").startsWith("dingtalk-")) return "dingtalk";
  if(/^\[Slack\s*·/i.test(q)||g.startsWith("Slack")||l.includes("slack.com")) return "slack";
  if(/^\[(电报|Telegram)\s*·/i.test(q)||g.startsWith("电报")||l.includes("t.me/")) return "telegram";
  if(/^\[(邮件|邮箱)\s*·/.test(q)||s==="邮件"||g.startsWith("邮箱")||g.startsWith("邮件")) return "mail";
  if(s==="Jira"||g==="Jira"||l.includes("atlassian.net")) return "jira";
  if(l.includes("feishu.cn")||l.includes("larksuite.com")||s==="飞书任务"||g==="飞书任务"||s==="会议"||(s==="聊天"&&q.startsWith("["))) return "feishu";
  return "";
}
const rowSrc = i => { const c=itemChannel(i); return c?`<span class="row-src" title="来源：${SRC_LABELS[c]}">${brandIcon(c,13)}</span>`:""; };
function channelsOf(x){
  if(!x) return [];
  if(Array.isArray(x.sources)&&x.sources.length) return x.sources.filter(c=>SRC_LABELS[c]);
  const info=x.person||x.kind==="同事"||x.kind==="客户"||x.kind==="好友"?(x.name?personInfo(x.name):null):null;
  if(info&&Array.isArray(info.sources)&&info.sources.length) return info.sources.filter(c=>SRC_LABELS[c]);
  const seen=new Set(), nm=x.person?x.name:null;
  const allItems=x.items||[];
  const direct=nm?allItems.filter(i=>originOf(i).person===nm):allItems;
  for(const i of direct){ const c=itemChannel(i); if(c) seen.add(c); }
  if((x.meetings||[]).length) seen.add("feishu");
  return [...seen].filter(c=>SRC_LABELS[c]);
}
const channelBadges=(x,max=2)=>channelsOf(x).slice(0,max).map(c=>`<span class="src-tag" title="来源：${SRC_LABELS[c]}">${brandIcon(c,13)}<span>${SRC_LABELS[c]}</span></span>`).join("");
const channelIcons=(x,max=2)=>{ const cs=channelsOf(x).slice(0,max); return cs.length?`<span class="src-icons" title="${cs.map(c=>SRC_LABELS[c]).join(" / ")}">${cs.map(c=>brandIcon(c,13)).join("")}</span>`:""; };
let ENTS=[];   // the entries as last drawn: a click names one by its place in this list
function recentView(shown,pick){
  const ents=ENTS=entitiesOf(shown), cur=ents.find(e=>e.key===S.ent)||(S.ent?entityFromKey(S.ent):null);
  const cell=(e,k)=>`<button class="cell ${cur&&cur.key===e.key?"on":""}" data-name="${esc(e.name)}"${hideCell(e.name)} onclick="S.ent=ENTS[${k}].key;render()"><span class="lab">${esc(e.name)}</span>${channelIcons(e,1)}${e.need?`<span class="need-dot" title="含 ${e.need} 项待处理"></span>`:""}<span class="val" title="${e.need?`共 ${e.items.length} 项，其中 ${e.need} 项待处理`:`共 ${e.items.length} 项`}">${e.items.length}</span></button>`;   // the same number as on the right; red: something waits on you
  const left=findBox("搜索联系人、会议或群聊")+`<div class="list"><button class="cell ${cur?"":"on"}" onclick="S.ent=null;render()"><span class="lab">全部</span><span class="val">${shown.length}</span></button>${ents.map(cell).join("")}</div>`;
  let right;
  if(cur&&cur.person) right=personPage(cur.person,cur.items,pick,cur.kind);
  else if(cur&&cur.kind==="会议") right=meetingPage(cur,cur.items,pick);
  else if(cur) right=`<div class="ent-head">${channelIcons(cur,1)}${entTag(cur)}<b>${esc(cur.name)}</b></div>`+(cur.items.length?rowsOf(cur.items,pick):emptyList());
  else right=remind(S.all)+(ents.length?ents.map(e=>`<div class="sec-h">${esc(e.name)}${channelBadges(e)}${entTag(e)}<span class="n">${e.items.length}</span>${e.need?`<span class="sec-need">其中 ${e.need} 项待处理</span>`:""}</div>${rowsOf(e.items,pick)}`).join("")
    :emptyList(S.all==="今天"?"今日暂无待办事项":"暂无事项"));
  return split(left,right);
}
function entityFromKey(key){   // an entry with nothing in this tab (a meeting opened from a person's page)
  if(key.startsWith("m:")){ const m=(D.meetings||[]).find(x=>x.id===key.slice(2)); return m?{key,name:m.topic,kind:"会议",meeting:m,items:[]}:null; }
  if(key.startsWith("p:")) return {key,name:key.slice(2),kind:whoKind(key.slice(2)),person:key.slice(2),items:[]};
  return null;
}
/* 通讯录 */
function contactsOf(shown){
  const by=new Map((D.people||[]).map(p=>isWecomId(p.name)?{...p,name:wecomShown(p.name),sources:["wecom"]}:p).map(p=>[contactKey(p),{...p,items:[]}])) ,loose=[];
  for(const i of shown){
    const names=peopleFor(i,"all"),o=originOf(i);let attached=false;
    for(const name of names){
      let targets=[...by.values()].filter(p=>p.name===name);
      if(!targets.length){const p={name,kind:whoKind(name,o.client,o.friend),guessed:true,messages:0,meetings:[],chats:[],last:"",text:"",note:"",items:[]};by.set(contactKey(p),p);targets=[p];}
      for(const p of targets)if(matchesPerson(i,{name,id:p.id})){p.items.push(i);attached=true;}
    }
    if(!attached)loose.push(i);
  }
  return {people:[...by.values()].sort((a,b)=>b.items.length-a.items.length||a.name.localeCompare(b.name)),loose};
}
let PEOPLE_SHOWN=[];   // the people as last drawn: a click names one by its place in this list

/* 联系人详情 */
function oneLine(p){
  const t=String(p.text||"").split("\n").map(s=>s.replace(/^\s*[-*]\s*/,"").trim()).filter(s=>s&&!s.startsWith("#"));
  return p.note||t[0]||"";
}
/* 一节理解里的几条（「## 接下来怎么跟进」），和去掉这一节的其余部分 */
const secLines = (text,head) => { const part=String(text||"").split(/^##\s*/m).find(x=>x.startsWith(head)); return part?part.slice(head.length).split("\n").map(x=>x.replace(/^\s*[-*\d.]+\s*/,"").trim()).filter(Boolean):[]; };
const withoutSec = (text,head) => String(text||"").split(/(?=^##\s)/m).filter(x=>!x.replace(/^##\s*/,"").startsWith(head)).join("").trim();
const FOLLOW="接下来怎么跟进";
/* 「接下来怎么跟进」由后台从事项、提醒和聊天现算（contacts.live）：已经是事项的点开那件事，在等的、要记住的日子和现状只列出来，
   其余的才给「记成事项」 */
function followRows(p){
  const q=esc(JSON.stringify(p.name));
  const made=new Set(D.items.filter(live).map(i=>i.title));   // made into an item already: not suggested again
  return secLines(p.text,FOLLOW).map((line,k)=>{
    const n=line.match(/^#(\d+)[：:]\s*(.*)$/);
    if(n) return `<div class="pc-row"><div class="pc-main"><b><a href="#" onclick="openItem(${n[1]});return false">#${n[1]}</a> ${esc(n[2])}</b></div></div>`;
    const [what,...why]=line.split(/[：:]/); if(made.has(what.slice(0,60))) return "";
    const told=/^(在等：|目前没有和TA在办的事)/.test(line)||/^\d{2}-\d{2} .*（还有 \d+ 天）$/.test(line);
    return `<div class="pc-row"><div class="pc-main"><b>${esc(what)}</b>${why.length?`<span title="${esc(why.join("："))}">${esc(why.join("："))}</span>`:""}</div>${told?"":`<button class="btn ghost" onclick="followToItem(${q},${k})">记成事项</button>`}</div>`; }).join("");
}
function followToItem(name,k){
  const p=personInfo(name)||{}, line=secLines(p.text,FOLLOW)[k]; if(!line) return;
  const [what,...why]=line.split(/[：:]/);
  drafts.set("add-title",what.slice(0,60)); drafts.set("add-note",`跟进客户「${name}」：${why.join("：")||line}`); addOpen();
}
const dayWord = d => d.left==null?"已过":d.left===0?"今天":d.left===1?"明天":`还有 ${d.left} 天`;
function dateRows(p){
  const q=esc(JSON.stringify(p.name));
  return (p.dates||[]).map(d=>{ const on=d.on!==false, at=d.next||d.date, sub=[d.yearly?"每年":"一次",dayWord(d),on?`提前 ${(d.remind||[7]).join("、")} 天提醒`:"不提醒",d.source?`出处：${d.source}`:""].filter(Boolean).join(" · ");
    return `<div class="pc-row ${on?"":"off"}"><span class="pc-day">${esc(String(at).slice(-5))}</span><div class="pc-main"><b>${esc(d.what)}</b><span title="${esc(sub)}">${esc(sub)}</span></div>${switchCtl(on,`dateOn(${q},'${esc(d.id)}',${!on})`)}<button class="btn ghost del" onclick="dateRemove(${q},'${esc(d.id)}')" aria-label="删掉${esc(d.what)}">删掉</button></div>`; }).join("");
}
const dateOn = (name,date,on) => personApi({name,date,on},on?"到点前会提醒你":"这个日子不提醒了");
const dateRemove = (name,date) => personApi({name,date,remove:true},"删掉了");
/* 跟小清说一句：小清改日子和提醒，回话显示在输入框下面（也留在和小清的对话里） */
async function askDates(name){
  const box=$("#kd-ask"), text=(box?.value||"").trim(); if(!text) return box?.focus();
  if(!LIVE) return toast("原型里不能改");
  const said=`关于客户「${name}」的日子和提醒：${text}`;
  S.kdAsk={name,busy:true,reply:""}; box.value=""; drafts.delete("kd-ask:"+name); render();
  try{
    const r=await api("/api/xiaobo",{op:"say",text:said,...(XB_HOME?.cid!=null?{cid:XB_HOME.cid}:XB_HOME?{}:xbReq())});
    const mine=[...(r.messages||[])].reverse().find(m=>m.from==="me"&&m.text===said);
    S.kdAsk={name,busy:true,reply:"",id:mine&&mine.id,cid:r.cid}; waitDates(0);
  }catch(e){ S.kdAsk=null; drafts.set("kd-ask:"+name,text); toast(e.message||"没发出去，连不上本机服务"); render(); }
}
async function waitDates(tries){
  const a=S.kdAsk; if(!a||!a.busy) return;
  try{
    const r=await api("/api/xiaobo",{op:"messages",...(a.cid!=null?{cid:a.cid}:{})});
    const back=(r.messages||[]).find(m=>m.from==="xiaobo"&&(m.answers||[]).includes(a.id));
    if(back){ S.kdAsk={...a,busy:false,reply:back.text||"",acts:(back.actions||[]).map(x=>x.text)}; await load(); return render(); }
  }catch(e){}
  if(tries>240){ S.kdAsk={...a,busy:false,reply:"小清还没回，去和小清的对话里看看。"}; return render(); }
  setTimeout(()=>waitDates(tries+1),2500);
}
function clientPart(p){
  const q=esc(JSON.stringify(p.name)), follow=followRows(p), dates=dateRows(p), a=S.kdAsk&&S.kdAsk.name===p.name?S.kdAsk:null;
  const said=a?(a.busy?"小清在改…":[...(a.acts||[]),a.reply].filter(Boolean).join("　")):"";
  return follow?`<div class="pc-sec"><div class="pc-t">${FOLLOW}</div><div class="pc-rows">${follow}</div></div>`:"";
}
function openClient(name){ openListContext({kind:"client",name}); }
function personPage(name,items,pick,kind,headerOnly=false,identity=null){
  const p={name,guessed:true,messages:0,meetings:[],chats:[],last:"",text:"",note:"",dates:[],...(personInfo(name,identity)||{})};
  p.kind=kind||whoKind(name);
  const client=p.kind==="客户"||(p.dates||[]).length>0;
  const open=S.pcOpen===name, q=esc(JSON.stringify(name));
  const facts=[p.messages?`聊天 ${p.messages} 条`:"",p.meetings.length?`共同参会 ${p.meetings.length} 场`:"",p.last?`最近互动 ${shortAt(p.last)}`:""].filter(Boolean).join(" · ");
  const when=p.understood?`更新于 ${shortAt(p.understood)}`:"";
  const empty=p.asked?"已加入队列，AI 空闲时将自动生成画像。":p.enough===false?"当前互动记录较少，积累足够信息后 AI 将自动生成。":"AI 空闲时将自动生成画像。";
  const ms=(D.meetings||[]).filter(m=>p.meetings.includes(m.id));
  const line=oneLine(p);
  const editKind=S.pcEditKind===name, draftKind=editKind?(S.pcKindDraft||p.kind):p.kind;
  const aliases=Array.isArray(p.aliases)?p.aliases:[];
  const merging=S.pcMerge===name;
  const others=(D.people||[]).map(x=>x.name).filter(n=>n&&n!==name&&!aliases.includes(n))
    .sort((a,b)=>((b.includes(name)||name.includes(b))?1:0)-((a.includes(name)||name.includes(a))?1:0));
  const kindCtl=editKind
    ?`<span>身份：</span><span class="chips" style="margin:0">${PEOPLE_KINDS.map(k=>`<button class="chip ${draftKind===k?"on":""}" onclick="S.pcKindDraft='${k}';render()">${k}</button>`).join("")}</span><button class="btn pri" style="height:24px;padding:0 9px;font-size:12px" onclick="savePersonKind(${q})">保存</button><button class="btn ghost" style="height:24px;padding:0 8px;font-size:12px" onclick="S.pcEditKind=null;S.pcKindDraft=null;render()">取消</button>`
    :`<button class="pc-act" onclick="S.pcEditKind=${q};S.pcKindDraft='${esc(p.kind)}';S.pcMerge=null;render()">修改身份（${esc(p.kind)}）</button>`;
  const mergeCtl=merging
    ?`${choiceField({id:"merge-target",label:"合并到",rows:[["","合并到…"],...others.map(n=>[n,n])]})}<button class="btn pri" style="height:24px;padding:0 9px;font-size:12px" onclick="doMergePerson(${q})">确认合并</button><button class="btn ghost" style="height:24px;padding:0 8px;font-size:12px" onclick="S.pcMerge=null;render()">取消</button>`
    :(others.length?`<button class="pc-act" onclick="S.pcMerge=${q};S.pcEditKind=null;render()">角色合并</button>`:"");
  const aliasMeta=aliases.length?`<span class="pc-sep">·</span>${aliases.map(a=>`<span>已合并 ${esc(a)} <button class="pc-act" style="padding:0 4px" onclick="unmergePerson(${esc(JSON.stringify(a))})">拆分</button></span>`).join(" ")}`:"";
  const footBar=`<div class="pc-foot">${kindCtl}${mergeCtl?`<span class="pc-sep">·</span>${mergeCtl}`:""}${aliasMeta}</div>`;
  const more=!open?"":`<div class="pc-sec"><div class="pc-t">AI 人物画像${when?`<span class="hint" style="margin:0 0 0 8px">${when}</span>`:""}<span style="flex:1"></span>${p.asked?"":`<button class="btn ghost" onclick="askPerson(${q})">${p.text?"重新生成":"立即生成"}</button>`}</div>
      ${p.text?`<div class="md">${mdLite(client?withoutSec(p.text,FOLLOW):p.text)}</div>`:`<div class="hint" style="margin:0">${empty}</div>`}</div>
    <div class="pc-sec"><div class="pc-t">个人备注<span class="hint" style="margin:0 0 0 8px">AI 处理与TA相关的事项时优先参考此备注</span></div>
      <div class="pc-note"><textarea id="pnote" data-draft="pnote:${esc(name)}" rows="2" maxlength="1000" placeholder="例如：产品负责人，汇报需结论先行；对外报价须先确认">${esc(p.note||"")}</textarea><button class="btn" onclick="savePersonNote(${q})">保存</button></div></div>
    ${ms.length?`<div class="pc-sec"><div class="pc-t">共同参会记录<span class="hint" style="margin:0 0 0 8px">${ms.length} 场</span></div><div class="chips">${ms.slice(0,12).map(m=>`<button class="btn ghost" onclick="openMeeting('${esc(m.id)}')">${shortAt(m.at)} ${esc(m.topic)}</button>`).join("")}</div></div>`:""}${footBar}`;
  return `<div class="person-card ${open?"open":""}">
    <div class="pc-h">${headerOnly?"":`<b>${esc(name)}</b>`}<span class="pill ${p.kind==="客户"?"amber":""}">${esc(p.kind)}</span>${channelBadges({...p,items})}${client&&p.style?`<span class="pc-style">${esc(p.style)}</span>`:""}${facts?`<span class="hint" style="margin:0">${facts}</span>`:""}<span style="flex:1"></span>
      <button class="btn ghost" onclick="S.pcOpen=S.pcOpen===${q}?null:${q};render()">${open?"收起":"展开"}</button></div>
    ${open?"":`<div class="pc-one">${line?esc(line):`<span class="hint" style="margin:0">${empty}</span>`}</div>`}${client?clientPart(p):""}${watchPart(p,client)}${more}</div>`
    +(headerOnly?"":`<div class="sec-h">关联事项<span class="n">${items.length}</span></div>`+(items.length?rowsOf(items,pick):emptyList("暂无事项")));
}
function meetingPage(e,items,pick,headerOnly=false){
  const m=e.meeting||{people:[],topic:e.name,at:e.at||""};
  const who=(m.people||[]).map(n=>`<button class="btn ghost" onclick="openPerson(${esc(JSON.stringify(n))})">${esc(n)}</button>`).join("");
  return `<div class="person-card"><div class="pc-h"><span class="pill blue">会议</span>${headerOnly?"":`<b>${esc(m.topic||e.name)}</b>`}<span class="hint" style="margin:0">${esc(String(m.at||"").slice(0,16))}</span><span style="flex:1"></span>${m.url?`<a class="doc-link" href="${esc(m.url)}" target="_blank" rel="noopener">会议记录 ↗</a>`:""}</div>
    ${who?`<div class="pc-people"><span class="hint" style="margin:0">参会人</span>${who}</div>`:""}</div>`
    +(headerOnly?"":`<div class="sec-h">会议产出事项<span class="n">${items.length}</span></div>`+(items.length?rowsOf(items,pick):emptyList()));
}

function openPerson(name){ openListContext({kind:"person",name}); }
function openMeeting(id){ openListContext({kind:"meeting",id}); }
async function personApi(body,done){
  if(!LIVE) return toast("演示模式下暂不支持修改");
  try{ await api("/api/person",body); await load(); toast(done); }
  catch(e){ toast(e.message||"保存失败"); }
}
const markPerson = (name,kind) => personApi({name,kind},`已将「${name}」标记为${kind}`);
async function savePersonKind(name){
  const kind=S.pcKindDraft;
  S.pcEditKind=null; S.pcKindDraft=null;
  if(!kind) return render();
  return markPerson(name,kind);
}
async function doMergePerson(alias){
  const sel=$("#merge-target"), target=(sel&&sel.value||"").trim();
  if(!target) return toast("请先选择要合并到的联系人");
  if(!LIVE) return toast("演示模式下暂不支持合并");
  try{
    const r=await api("/api/person",{merge:{alias,target}});
    S.pcMerge=null;
    const finalName=(r&&r.target)||target;
    if(S.who===alias) S.who=finalName;
    if(S.listContext?.kind==="person"&&S.listContext.name===alias) S.listContext.name=finalName;
    if(S.ent==="p:"+alias) S.ent="p:"+finalName;
    S.pcOpen=finalName;
    await load();
    toast(`已将「${alias}」合并到「${finalName}」，操作已记入日志`);
  }catch(e){ toast(e.message||"合并失败"); }
}
async function unmergePerson(alias){
  if(!LIVE) return toast("演示模式下暂不支持拆分");
  try{
    await api("/api/person",{unmerge:alias});
    await load();
    toast(`已将「${alias}」拆分为独立联系人，操作已记入日志`);
  }catch(e){ toast(e.message||"拆分失败"); }
}
const askPerson = name => personApi({name,ask:true},`已加入队列，AI 空闲时将生成「${name}」的画像`);
function savePersonNote(name){ const v=($("#pnote")||{}).value||""; drafts.delete("pnote:"+name); return personApi({name,note:v},"备注已保存"); }
/* 分类：顶部水平锚点条，全宽展示列表 */


function togglePick(n){ S.pick.has(n)?S.pick.delete(n):S.pick.add(n); render(); }
function moveView(){
  const ns=S.moving.filter(n=>byN(n)),one=ns.length===1&&byN(ns[0]);
  const choose=(label,h,dot="")=>`<button class="cell" onclick="saveOwnership([${ns}],${esc(JSON.stringify(h))})">${dot}<span class="lab">${esc(label)}</span></button>`;
  const clients=[...new Set([...(D.people||[]).filter(p=>p.kind==="客户"&&!p.guessed).map(p=>p.name),...D.items.map(i=>homeOf(i).client).filter(Boolean)])];
  return `<div class="modal" onclick="if(event.target===this){S.moving=null;render()}"><div class="box" role="dialog" aria-modal="true" aria-label="修改事项归属" style="width:min(460px,100%)"><div class="mh"><b>${one?"修改事项归属":`修改 ${ns.length} 项归属`}</b><button class="d-close" aria-label="关闭" onclick="S.moving=null;render()">×</button></div><div class="mb ownership-options"><div class="hint">${one?`当前：${esc(homeLabel(one))}`:"每件事项只保留一处归属"}</div><h3>工作</h3><h4>项目工作</h4>${(D.projects||[]).map(p=>choose(p.name,{kind:"project",project_id:p.id},projDot(p))).join("")}${choose("日常工作",{kind:"daily"})}<h4>客户</h4>${clients.map(name=>choose(name,{kind:"client",client:name})).join("")}<div class="new-project"><input id="ownership-client" data-draft="ownership-client" aria-label="客户名称" placeholder="客户名称"><button class="btn" onclick="saveOwnership([${ns}],{kind:'client',client:$('#ownership-client').value.trim()})">归到客户</button></div><h3>个人生活</h3>${choose("个人生活",{kind:"personal"})}<div class="cell new"><input id="proj-name-m" data-draft="proj-name-m" maxlength="20" placeholder="新建项目并移入" aria-label="新项目名称" onkeydown="if(event.key==='Enter')newProject([${ns}],'proj-name-m')"><button class="btn" onclick="newProject([${ns}],'proj-name-m')">＋</button></div>${S.organizationError?`<p role="alert">${esc(S.organizationError)}</p>`:""}</div></div></div>`;
}
async function saveOrganization(ns,patch){
  ns=[...new Set(ns)].filter(n=>byN(n));if(!ns.length||S.organizationBusy)return false;
  const revisions=Object.fromEntries(ns.filter(n=>byN(n).rid).map(n=>[byN(n).rid,byN(n).organization_revision||0]));
  const content=JSON.stringify({numbers:ns,...patch,revisions});
  if(!S.organizationRequest||S.organizationRequest.content!==content) S.organizationRequest={content,id:globalThis.crypto?.randomUUID?.()||`org-${Date.now()}-${Math.random().toString(36).slice(2)}`};
  S.organizationBusy=true;S.organizationError="";
  try{
    if(LIVE){
      const r=await api("/api/item/organization",{...JSON.parse(content),request_id:S.organizationRequest.id});
      for(const n of ns){const i=byN(n),v=r.items?.[i.rid];if(v)Object.assign(i,{ownership:v.ownership||i.ownership,participants:v.participants||i.participants,organization_revision:v.revision});}
    }else for(const n of ns){const i=byN(n);Object.assign(i,patch,{organization_revision:(i.organization_revision||0)+1});}
    for(const n of ns){const i=byN(n),h=homeOf(i);i.project=h.project_id||null;i.project_by=h.kind==="project"?"本人":null;}
    S.organizationRequest=null;S.moving=null;S.peopleEdit=null;S.picking=false;S.pick=new Set();
    toast("已保存归属与人物关系");if(LIVE)await load();else render();return true;
  }catch(e){S.organizationError=e.message||"保存失败，请重试";toast(S.organizationError);render();return false;}
  finally{S.organizationBusy=false;}
}
function saveOwnership(ns,ownership){return saveOrganization(ns,{ownership});}
function moveItems(ns,pid){return saveOwnership(ns,{kind:pid?"project":"daily",project_id:pid||null});}
function participantEditor(i){
  const p=participantsOf(i), editing=S.peopleEdit===i.n;
  if(editing) return `<section class="item-people cz-sec"><div class="cz-k">人物关系</div>${PARTICIPANT_ROLES.map(([k,l])=>`<label>${l}<input id="people-${k}" data-draft="people-${i.n}-${k}" aria-label="${l}" value="${esc(k==="related"?(p.related||[]).join("、"):p[k]||"")}" placeholder="${k==="related"?"多位姓名用顿号分隔":"未知可留空"}"></label>`).join("")}<div class="acts"><button class="btn" onclick="S.peopleEdit=null;render()">取消</button><button class="btn pri" ${S.organizationBusy?"disabled":""} onclick="saveParticipants(${i.n})">保存关系</button></div>${S.organizationError?`<p role="alert">${esc(S.organizationError)}</p>`:""}</section>`;
  const evidence=i.association_evidence||{}, source=sourceAttribution(i);
  return `<section class="item-people"><div class="pc-h"><h3>人物关系</h3><button class="btn ghost" onclick="S.peopleEdit=${i.n};S.organizationError='';render()">编辑关系</button></div><dl>${PARTICIPANT_ROLES.map(([k,l])=>`<div><dt>${l}</dt><dd>${esc(k==="related"?(p.related||[]).join("、")||"未设置":p[k]||"未设置")}</dd></div>`).join("")}</dl>${source.length||evidence.legacy_project?`<details><summary>来源与历史关联</summary>${source.map(([label,value])=>`<p>${label}：${esc(value)}</p>`).join("")}${evidence.legacy_project?`<p>历史项目关联：${esc(projOf(evidence.legacy_project)?.name||"#"+evidence.legacy_project)}</p>`:""}<p>来源关联不代表发起或执行关系。</p></details>`:""}</section>`;
}
function saveParticipants(n){
  const p=Object.fromEntries(PARTICIPANT_ROLES.map(([k])=>{const v=$("#people-"+k).value.trim();return [k,k==="related"?v.split(/[、,，\n]/).map(x=>x.trim()).filter(Boolean):v||null];}));
  return saveOrganization([n],{participants:p});
}
async function newProject(ns,field){
  const el=$("#"+field), name=String(el&&el.value||"").trim(); if(!name) return el&&el.focus();
  let id;
  if(LIVE){ try{ const r=await api("/api/projects",{add:name}); D.projects=r.projects; id=r.id; }catch(e){ return toast(e.confirmed?e.message:"创建失败，无法连接本地服务"); } }
  else{ const old=(D.projects||=[]).find(p=>p.name===name); id=old?old.id:Math.max(0,...D.projects.map(p=>p.id))+1; if(!old) D.projects.push({id,name,color:"#5856d6"}); }
  drafts.delete(field); if(el) el.value=""; S.newProj=false;
  if(ns&&ns.length) return moveItems(ns,id);
  S.proj=id; toast(`已创建项目「${name}」`); openListContext({kind:"project",id});
}
async function renameProject(id){
  const el=$("#proj-rename"), name=String(el&&el.value||"").trim(); if(!name) return el&&el.focus();
  if(LIVE){ try{ D.projects=(await api("/api/projects",{rename:id,name})).projects; }catch(e){ return toast(e.confirmed?e.message:"保存失败，无法连接本地服务"); } }
  else projOf(id).name=name;
  drafts.delete("proj-rename"); S.renaming=false;S.projectMenu=false; render();
}
async function removeProject(id){
  if(LIVE){ try{ D.projects=(await api("/api/projects",{remove:id})).projects; }catch(e){ return toast("删除失败，无法连接本地服务"); } }
  else D.projects=D.projects.filter(p=>p.id!==id);
  D.items.forEach(i=>{ if(i.project===id) Object.assign(i,{project:null,project_by:null}); });
  S.proj="all"; S.listContext=null; S.listSplit="all"; render(); if(LIVE) load();
}
function searchPage(){
  const q=S.q.replace(/^#/,"").toLowerCase();
  const hit=i=>String(i.n)===q||[i.title,i.source,i.quote,i.next,i.summary].some(x=>String(x||"").toLowerCase().includes(q));
  const list=D.items.filter(i=>!i.hidden&&hit(i)).sort((a,b)=>(b.updated||"")>(a.updated||"")?1:-1);
  return `<p class="hint">搜索范围包含已完成事项。</p><div class="list">${list.map(i=>row(i,{noButtons:true})).join("")||`<div class="empty">未找到包含「${esc(S.q)}」的事项</div>`}</div>`;
}
function closedByAI(){
  const J=D.judgments||{}, week=addDays(TODAY,-7);
  const list=listItems().filter(i=>J[i.n]&&["skip","done"].includes(J[i.n].decision)&&["取消","完成"].includes(i.status)&&String(J[i.n].at||"")>=week.slice(5));
  if(!list.length) return "";
  return `<div class="sec-h">${TERM.sec.closed}<span class="n">${list.length}</span></div><div class="list">${list.map(i=>`<div class="row shut has-acts" onclick="openItem(${i.n})">${statusGlyph(i)}<div class="row-main"><div class="t-line"><span class="t">${esc(i.title)}</span></div>
    <div class="judge"><b>${J[i.n].decision==="done"?"已完成":"已忽略"}</b>　${esc(J[i.n].reason||"")}</div></div><div class="meta">${pill(i)}<span class="no">#${i.n}</span></div><div class="acts">${btn(i,[TERM.act.restore,"restore",""])}</div></div>`).join("")}</div>`;
}
/* settings the server keeps as they are sent */
const SOURCE_KEY={meeting_watch_enabled:"meetings",chat_watch_enabled:"chats",feishu_tasks_enabled:"tasks",wecom_enabled:"wecom",dingtalk_enabled:"dingtalk",mail_enabled:"mail"};
/* settings that live elsewhere on the page data, so a click shows at once */
async function keepWaiting(n){   // seen what they said, still waiting: said in the conversation, the mark goes
  if(!LIVE) return toast("演示模式下暂不支持");
  itemSaid(n,"看过对方的回复，继续等"); await submitCommand({kind:"note",n,text:"看过对方的回复，继续等"},[n]); itemSaidSync(n);
}
async function setSetting(key, on){
  if(["engine","engine_sort","engine_fallback"].includes(key)&&LIVE){
    try{await api("/api/settings",{[key]:on});await load();toast("已保存");}catch(e){toast(e.message||"保存失败");}
    return;
  }
  D.settings = {...(D.settings||{}), [key]:on};
  if(SOURCE_KEY[key]) D.settings.sources={...(D.settings.sources||{}), [SOURCE_KEY[key]]:on};
  if(key==="wechat_enabled"&&D.system) D.system.wechat={...(D.system.wechat||{}),enabled:on};
  for(const k of ["wecom","dingtalk","mail"]) if(key===k+"_enabled"&&D.system) D.system[k]={...(D.system[k]||{}),enabled:on};
  if(key==="intake_mode"){ if(on!=="manual") D.settings.prework_enabled=true; if(on==="all") D.settings.auto_assign=true; }
  render();
  if(LIVE){ try{ await api("/api/settings",{[key]:on}); toast("已保存"); }catch(e){ toast("保存失败，无法连接本地服务"); } load(); }
  const source=key.startsWith("want_")?key.slice(5):{wechat_enabled:"wechat",wecom_enabled:"wecom",dingtalk_enabled:"dingtalk"}[key];
  if(on===true&&source&&LIVE) globalThis.srcStart?.(source);   // 打开一个来源：超级清单马上去接（检测、安装、授权、试读）
}
async function setSandbox(on){   // turning it off says plainly what that lets the AI do, and asks first
  if(!on&&!(await openConfirm({title:"关闭沙盒模式",body:"关闭后，Claude 执行事项时不再询问，可读写这台电脑上的任何文件、连接本机端口，并使用你命令行里的凭证（git、AWS、kubectl、ArgoCD 等）操作对应环境。仅 MCP 与飞书的发送类操作仍被拦截。建议同时开启「开发模式」，让高风险命令先等你批准。",confirmText:"关闭沙盒",danger:true}))) return render();
  setSetting("worker_sandbox",on);
}


/* one line of a rule, or of something said in a meeting */
const noteLine=(tag,cls,title,sub,acts,quote="")=>`<div class="row flat mem"><span class="ud"></span><span class="pill ${cls}" style="justify-self:start">${tag}</span><div style="min-width:0"><div class="t wrap">${esc(title)}</div>
    <div class="s wrap">${sub}</div>${quote?`<q>${esc(quote)}</q>`:""}</div><div class="acts">${acts}</div></div>`;

export {
  PARTICIPANT_ROLES, SRC_LABELS, TERM, XB_KICK, aboutWait, aboutWaitLink, allPage, apply, avatar,
  baseButtons, betaTag, blockedAI, btn, closeWaiting, contextTitle, detailButtons, doingList,
  eventTitle, handedOver, healthDot, healthPanel, heardBack, homeLabel, homeOf, inboxPage, isDev, isNotice,
  isWorking, itemModeSeg, itemOf, itemSaidSync, jobOf, listNav, listPerspective, markItemRead,
  modeName, moveView, needCount, needsYou, noteLine, offHoursBar, oneLine, openMsg, originOf,
  projectMemoryItems, outageCard, participantEditor, participantsOf, pill, planWaits, projDot, projOf, projectTopMenu,
  removeProject, richText, runChooser, runLine, runSummary, say, searchPage, setSetting, statusOf,
  stepButtons, subStateText, toggleSuggestions, unreadCount, whoText, workPage, wsNow, xbKick, xbKicked,
};

// Entry points used by inline controls and the native window.
export const itemsActions = {
  healthAI, healthFix, toggleSuggestions,
  act, apply, approvePlan, askDates, askPerson, backToList, btn, closeWaiting, dateOn, dateRemove,
  openMemoryItems, decideMissed, decideSuggestion, dismissNotice, doMergePerson, filterCells, filterContactNav, flushSettling,
  foldContactGroup, foldKind, foldListNav, foldProjectBlock, followToItem, groupDo, groupRestore, keepWaiting,
  listPrefs, listSplitKey, moveItems, newProject, openClient, openListAll, openListContext,
  openListDirectory, openListHome, openMeeting, openMsg, openPerson, openWorkSettings,
  pickListSplit, pickPerspective, pill, quickDone, readAll, readMsg, remAct, remDraft, remPreset,
  remSave, renameProject, row, saveListPrefs, saveOwnership, saveParticipants, savePersonKind,
  savePersonNote, saveRun, say, section, setDevMode, setDim, setGlobalMode, setIntake,
  setListGroup, setSandbox, setSetting, setStyle, setWorkMode, split, startItemDrag, sub,
  toggleGroup, togglePick, toggleRunDay, unmergePerson, why,
};
Object.defineProperties(itemsActions, {
  ENTS: { enumerable: true, get: () => ENTS },
});
