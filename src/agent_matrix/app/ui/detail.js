import { choiceField } from "./choice.js";
import {
  conversationPane, itemSaid, xbJobRow, xbLeaveItem, xbToEnd,
} from "./chat.js";
import {
  $, D, LIVE, S, TODAY, api, byN, clock, drafts, due, esc, inlineForm, late, load, openConfirm,
  openPrompt, pendingFor, scrollInPane, submitCommand, toast,
} from "./core.js";
import {
  appPicker, engineTag, openTranscript, pickupName, render, wide,
} from "./frame.js";
import {
  PARTICIPANT_ROLES, TERM, aboutWait, aboutWaitLink, apply, avatar, baseButtons, blockedAI, btn,
  detailButtons, handedOver, heardBack, homeLabel, homeOf, isWorking, itemModeSeg, itemSaidSync, jobOf,
  markItemRead, modeName, originOf, participantEditor, participantsOf, pill, planWaits, projDot,
  projOf, richText, say, statusOf, stepButtons, whoText, xbKick,
} from "./items.js";
import {
  ENGINE_NAME, LOCAL_ENGINES, engName, sameTaskModel, taskModelPicker,
} from "./settings.js";

/* ---------- one item: what it is, what to do now, the whole conversation ---------- */
function openItem(n,toChat){ if(!byN(n)) return; if(S.item!==n){ S.tab=null; S.chip=null; S.editTitle=null; S.editDesc=null; } S.item=n; S.inline=null; markItemRead(n);
  if(toChat||!S.tab) S.tab="progress";
  render();
  const pane=wide()?$("#detail"):document.querySelector(".main");
  if(pane) pane.scrollTop=0;
  if(toChat) xbToEnd();
}
function closeItem(){ S.item=null; S.inline=null; xbLeaveItem(); render(); }
function pastOf(i){
  const past=(D.history||{})[i.n]||[];
  if(!past.length) return "";
  return `<div class="past"><div style="color:var(--ink2);font-weight:600">历史相关讨论</div>${past.map(m=>
    `<div style="margin-top:8px"><span class="k">${esc(m.at)} ${esc(m.source)}，${esc(m.label)}</span><br>${esc(m.text)}${m.wait_for?`（等：${esc(m.wait_for)}）`:""}${m.quote?`<div class="quote">${esc(m.quote)}</div>`:""}</div>`).join("")}</div>`;
}
function linkLabel(u){
  try{ const x=new URL(u);
    if(/feishu\.cn|larksuite|larkoffice/.test(x.host)){
      if(/\/(docx|docs|wiki)\//.test(x.pathname)) return "飞书文档"; if(/\/sheets?\//.test(x.pathname)) return "飞书表格";
      if(/\/base\//.test(x.pathname)) return "多维表格"; if(/vctab|minutes/.test(x.pathname+x.search)) return "会议记录"; return "飞书链接"; }
    return x.host.replace(/^www\./,""); }catch{ return "链接"; }
}
function linkify(t){ return esc(t).replace(/https?:\/\/[^\s<>"'）)\]】」，。]+/g,u=>`<a href="${u}" target="_blank" rel="noopener" onclick="event.stopPropagation()">${esc(linkLabel(u.replace(/&amp;/g,"&")))} ↗</a>`); }
/* 日志：开始处理、AI 每一步、系统记下的变化，按时间排；只看，不用操作 */
/* 操作记录：「⋯」里打开的弹窗，不放在对话里 */
function itemInfoModal(){
  const related=!!S.relView, i=byN(S.relView||S.logView);
  if(!i){ S.logView=S.relView=null; return ""; }
  const title=related?"相关资料":"操作记录", contents=related?`<div class="related-docs">${workDocInfo(i).related}</div>`:logTab(i);
  return `<div class="modal" onclick="if(event.target===this){S.logView=S.relView=null;render()}"><div class="box" role="dialog" aria-modal="true" aria-label="${title}" style="width:min(560px,100%)"><div class="mh"><b>#${i.n} ${title}</b><span style="flex:1"></span><button class="d-close" aria-label="关闭" onclick="S.logView=S.relView=null;render()">×</button></div><div class="mb">${contents}</div></div></div>`;
}
function logTab(i){
  const th=(D.threads[i.n]||[]).filter(m=>m.from==="system"||m.kind==="step");
  if(!th.length) return `<div class="hint" style="margin:0">暂无操作日志</div>`;
  return `<div class="log">${th.map(m=>`<div class="log-row ${m.kind==="closed"?"closed":""}"><span class="at">${esc(m.at)}</span><span>${m.kind==="step"?`<b>${esc(m.driver||"AI")}</b> `:""}${linkify(m.text)}</span></div>`).join("")}</div>`;
}
function nowText(i){   // what is going on, in one line; the buttons say what can be done
  if(planWaits(i)) return ["计划已写好，看完再决定是否开始执行。","violet"];
  if(handedOver(i)) return [`先做到这里，交给你接着聊${i.handed?.next?`：<b>${esc(i.handed.next)}</b>`:"。"}`,"violet"];
  if(blockedAI(i)) return [`AI 需要你答复：<b>${esc(i.blocker)}</b>${i.tried?`<div class="hint" style="margin:4px 0 0">已尝试：${esc(i.tried)}</div>`:""}`,"red"];
  if(isWorking(i)){ const c=jobOf(i); return [`${esc(c.driver||"AI")} 执行中：${esc(c.step||"")}`,"blue"]; }
  if(i.status==="待验收") return ["AI 已完成，待你验收。","amber"];
  if(i.status==="待确认") return ["尚未确定负责人。","violet"];
  if(i.status==="完成") return [`${TERM.status.done}。`,""];
  if(i.status==="取消") return [`${TERM.status.cancel}。`,""];
  const heard=heardBack(i);   // parked, and the other side has answered: what they said, the status stays until you decide
  if(heard) return [`对方已回复${heard.driver?`（${esc(heard.driver)}）`:""}：<b>${esc(String(heard.text||"").slice(0,160))}</b><div class="hint" style="margin:4px 0 0">状态没动，看完决定继续执行还是继续等</div>`,"red"];
  if(i.status==="卡住") return [`等待中：${esc(i.blocker||"")}`,"red"];
  if(i.who==="AI") return ["已交给 AI，排队执行。",""];
  if(i.who==="我") return [`${TERM.owner["我"]}${due(i)?"，"+due(i):""}。`,""];
  return [`${TERM.owner["别人"]}，到期前会提醒跟进。`,""];
}
function closedText(i){
  const c=i.closed; if(!["完成","取消"].includes(i.status)) return "";
  if(c) return `${esc(String(c.at).slice(5,16).replace("T"," ").replace("-","/"))}，${esc(c.by)}${esc(c.how||"")}`;
  return i.finished_at?`${esc(i.finished_at.slice(5).replace("-","/"))}，未记录完成人`:"未记录完成人";
}
function durationLabel(seconds){
  if(!Number.isFinite(seconds)||seconds<0) return "";
  if(seconds<60) return "不到 1 分钟";
  const minutes=Math.floor(seconds/60);
  if(minutes<60) return minutes+" 分钟";
  if(minutes<1440) return Math.floor(minutes/60)+" 小时"+(minutes%60?" "+minutes%60+" 分钟":"");
  return Math.floor(minutes/1440)+" 天"+(Math.floor(minutes%1440/60)?" "+Math.floor(minutes%1440/60)+" 小时":"");
}
function replyTimingLine(t,done){
  const sent=Date.parse(t.sent_at), taken=Date.parse(t.pickup_at), end=done?Date.parse(t.reply_at):Date.now();
  const total=durationLabel((end-sent)/1000); if(!total) return "";
  const parts=[done?"从留言到首次回复或交付："+total:"留言已等 "+total];
  if(Number.isFinite(taken)&&sent<=taken&&taken<=end){
    parts.push("首次处理记录距留言 "+durationLabel((taken-sent)/1000));
  }
  const summary=D.reply_timing_summary;
  const ref=summary?.replies?`<details><summary>近 ${Number(summary.days)} 天的记录</summary>${Number(summary.replies)} 轮有回复，耗时中位数 ${(summary.median_reply_seconds/60).toFixed(1)} 分钟。${summary.pickups?`其中 ${Number(summary.pickups)} 轮有处理记录，首次处理距留言的中位数为 ${(summary.median_pickup_seconds/60).toFixed(1)} 分钟。`:""}</details>`:"";
  return `<div class="${done?"reply-state":"reply-timing"}">${parts.join("；")}。${ref}</div>`;
}
function replyState(i){
  const th=D.threads[i.n]||[]; let k=-1;
  th.forEach((m,x)=>{ if(m.from==="me"&&m.kind!=="note") k=x; });
  const t=i.reply_timing;
  if(t?.reply_at) return replyTimingLine(t,true);
  if(k<0||["完成","取消"].includes(i.status)) return "";
  if(Object.hasOwn(i,"reply_timing")&&!t) return "";
  if(th.slice(k+1).some(m=>m.kind==="deliver"||(m.from==="ai"&&["say","ask"].includes(m.kind)))) return "";
  let text, tone="";
  if(i.who!=="AI") text="已记为补充材料。这件事没有交给 AI，不会产生回复。";
  else if(isWorking(i)){ const c=jobOf(i); text=esc(c.driver||"AI")+" 已接手："+esc(String(c.step||"处理中").replace(/^\d\/4\s*/,""))+"。完成本轮后回复。"; tone="blue"; }
  else if(blockedAI(i)) {text="AI 遇到阻碍："+esc(i.blocker||"等待补充材料");tone="amber";}
  else if(i.status==="待确认") text="执行方或任务信息还待确认，尚未开工。";
  else if(D.settings && D.settings.prework_enabled===false) { text="AI 执行开关已关闭，请在「设置 → AI 执行」中开启。"; tone="amber"; }
  else if(D.settings?.builtin_driver===false) { text="本机 AI 已关闭，等待外部 AI 领取。"; tone="amber"; }
  else { const q=(D.worker&&D.worker.queue)||[], pos=q.indexOf(i.n); text=pos>=0?"已排队，前面有 "+pos+" 件。":"已记录，尚未收到 AI 接手回执。"; tone="amber"; }
  const expects=i.who==="AI" && i.status!=="待确认";
  return `<div class="reply-state ${tone}">${text}${expects&&t?replyTimingLine(t,false):""}</div>`;
}
function sessionControl(s, css, label, original=false){
  if(!s.can_open) return "";
  if(!s.native_job && s.link && /^https?:\/\//i.test(s.link)) return `<a class="${css}" href="${esc(s.link)}" target="_blank" rel="noopener noreferrer" onclick="event.stopPropagation()">${label}</a>`;
  const own=!original&&!s.native_job&&!s.local&&s.engine==="gpt";   // the built-in GPT's conversation is read here, in 小清
  return `<button class="${css}" data-job="${esc(s.native_job||s.job)}" onclick="event.stopPropagation();${own?"openTranscript(this.dataset.job)":original?"openSession(this.dataset.job,true)":"openSession(this.dataset.job)"}">${label}</button>`;
}
/* 「在 X 中接着聊 ↗」：打开做这件事的那个 AI 自己的桌面端，停在那段原对话上（只打开，不发消息）；落不到原对话的（Claude 命令行
   对话、没装桌面端）在终端里接上；都不行就说打不开，在本页显示原文。事项首屏、交接那句话、小清对话页的列表共用这一个按钮。
   compact：小清对话页左栏太窄，那一行已经写了是哪个 AI，只写「接着聊 ↗」 */
const CHAT_IN={chatgpt:"ChatGPT",codex:"ChatGPT",claude:"Claude",cindy:"Cindy",terminal:"终端"};
function chatOnBtn(s,css="btn",compact=false){
  if(!s||!s.can_open||!s.open_with) return "";
  const label=s.open_with==="link"?"打开原对话 ↗":compact?"接着聊 ↗":s.open_with==="terminal"?"在终端中接着聊 ↗":`在 ${CHAT_IN[s.open_with]} 中接着聊 ↗`;
  return `<button type="button" class="${css}" data-job="${esc(s.native_job||s.job||s.id)}" onclick="event.stopPropagation();continueChat(this.dataset.job)">${label}</button>`;
}
async function continueChat(job){
  if(!LIVE) return toast("演示模式下暂不支持打开");
  try{
    const r=await api("/api/session/open",{job,original:true},20000);
    if(r.link) return window.open(r.link,"_blank","noopener");
    toast(r.opened==="terminal"?"已在终端中接上这段对话":`已在 ${CHAT_IN[r.opened]||"桌面端"} 中打开这段对话`);
  }catch(e){ toast(`${e.message||"打不开这段对话"} 下面是原文。`); openTranscript(job); }
}
const latestChat = i => (i.sessions||[]).find(s=>s.can_open&&s.open_with);   // newest first
const handedChat = i => (i.sessions||[]).find(s=>s.job===i.handed?.job&&s.can_open&&s.open_with)||latestChat(i);
/* 聊完了，接着做：本人在原对话里聊定了，交回给 AI；summary 是点选的方向（交接时列的那几个） */
async function chatDone(n,summary=""){
  const i=byN(n); if(!i) return;
  if(!LIVE){ i.status="进行中"; i.progress=""; render(); return; }
  itemSaid(n,summary?`聊完了，接着做：${summary}`:"聊完了，接着做（按原对话里聊定的）"); xbKick(n);
  try{ await api("/api/item/chat-done",{rid:i.rid,summary}); toast("交回给 AI 了，它会先读原对话里聊的再接着做"); }
  catch(e){ toast(e.message||"没能交回，请稍后再试"); }
  itemSaidSync(n); load();
}
/* 要本人拍的方向，直接点：计划里的（点了就按这个方向开始执行），交接时的（点了就交回 AI 按这个方向做完） */
function choiceChips(i,list,handed){
  if(!list||!list.length) return "";
  return `<div class="pick-dir" role="group" aria-label="选一个方向">${list.map(c=>`<button type="button" class="chip" data-c="${esc(c)}" onclick="event.stopPropagation();${handed?`chatDone(${i.n},'选这个方向：'+this.dataset.c)`:`approvePlan(${i.n},this.dataset.c)`}">${esc(c)}</button>`).join("")}</div>`;
}
function sessionsTab(i){
  const list=i.sessions||[];
  const buddy=D.settings?.pickup_app==="cindy" && D.settings?.pickup_buddy;
  const label={queued:"排队中，等待同步至 Cindy",delivered:"已同步至 Cindy，可在原对话中继续",error:"未收到 Cindy 送达回执，请打开原对话确认"}[i.cindy_pickup];
  const start=buddy?`<div class="callout"><div class="what">${esc(label||"如需手动接管此事项，背景资料、历史对话与已有交付将自动同步至 Cindy 对话中。")}</div><div class="acts"><button class="btn pri" onclick="pickUp(${i.n})">在 Cindy 中继续</button>${appPicker(i.n)}</div></div>`:`<div class="callout" style="margin:0 0 12px"><div class="what">如需手动接管此事项，可在 ${esc(pickupName())} 中继续：背景资料、历史对话与已有交付将自动同步，新会话也会绑定至此事项。</div><div class="acts"><button class="btn pri" onclick="pickUp(${i.n})">在 ${esc(pickupName())} 中继续</button>${appPicker(i.n)}</div></div>`;
  if(!list.length) return start+`<div class="hint" style="margin:0">暂未关联 AI 会话。可在左下角「AI 会话」中将进行中的对话关联至此事项。</div>`;
  return `<div class="list sess">${list.map(s=>`<div class="row flat ev"><span class="ud"></span>${engineTag(s)}
    <div style="min-width:0"><div class="t">${esc(s.local?s.title:s.driver)}${s.status==="open"?'　<span class="pill blue"><span class="live"></span>回复中</span>':""}</div>
      <div class="s">${s.doing?esc(s.doing)+"　":""}${s.first&&s.first!==s.started?`第一次 ${esc(s.first)}，`:""}${s.started?"最近 "+esc(s.started):""}${s.rounds>1?`，共 ${s.rounds} 轮`:""}</div></div>
    <div class="acts">${s.can_open?(chatOnBtn(s,"btn")||sessionControl(s,"btn","继续原对话",true)):'<span class="hint" style="margin:0">当前会话未记录可跳转链接</span>'}${s.local&&s.key?`<button class="btn ghost" data-key="${esc(s.key)}" onclick="unbind(this.dataset.key)">解除关联</button>`:""}</div></div>`).join("")}</div><div class="acts"><button class="btn ghost" onclick="pickUp(${i.n})">在 ${esc(pickupName())} 中接管</button>${appPicker(i.n)}</div>`;
}

/* ---------- 事项详情 ----------
   上面：这件事是什么（标题、一行信息）；接着是唯一的「下一步」卡：交付（打开文档）、待你确认、要你点的按钮都在这一张里。
   不常用的（哪个 AI、做事方式、项目、串起来、交付链接）收进「更多」。下面是对话，最底下一个输入框：发给 AI，或只记备注。 */


function dvKind(i){ const w=i.work||{}; const t=[w.kind&&esc(w.kind),w.spec&&`规格：${esc(w.spec)}`,w.mode&&`策略：${esc(modeName(w.mode))}`].filter(Boolean).join(" · "); return t?`<div class="nc-tags">${t}</div>`:""; }
function dvReview(i){ const w=i.work||{}, rv=w.review||[]; return rv.length?`<details class="nc-review"><summary>自审 ${rv.length} 项${w.fixed?`，已修正 ${w.fixed} 处`:"，全部通过"}</summary><div class="prof-text">${rv.map(esc).join("<br>")}</div></details>`:""; }
function dvTags(i){
  const w=i.work||{}, rv=w.review||[];
  const tags=[w.kind&&esc(w.kind),w.spec&&`规格：${esc(w.spec)}`,w.mode&&`策略：${esc(modeName(w.mode))}`].filter(Boolean).join(" · ");
  const review=rv.length?`<details class="nc-review"><summary>自审 ${rv.length} 项${w.fixed?`，已修正 ${w.fixed} 处`:"，全部通过"}</summary><div class="prof-text">${rv.map(esc).join("<br>")}</div></details>`:"";
  return (tags?`<div class="nc-tags">${tags}</div>`:"")+review;
}
function dvVersions(i,list,flat=false){
  const e=S.dvEdit&&S.dvEdit.n===i.n?S.dvEdit:null;
  if(!list.length&&!e) return "";
  const form=(v,cur)=>`<div class="dv-form"><input id="dv-url" data-draft="dv-url-${i.n}-${v}" value="${esc(cur.url||"")}" placeholder="请输入文档链接（需以 http 开头）" aria-label="交付链接" onkeydown="if(event.key==='Enter')dvSave(${i.n},${v});if(event.key==='Escape')dvClose()">
      <input id="dv-sum" data-draft="dv-sum-${i.n}-${v}" value="${esc(cur.summary||"")}" placeholder="交付说明（选填）" maxlength="300" aria-label="交付说明" onkeydown="if(event.key==='Enter')dvSave(${i.n},${v});if(event.key==='Escape')dvClose()">
      <div class="acts"><button class="btn pri" onclick="dvSave(${i.n},${v})">保存</button><button class="btn" onclick="dvClose()">取消</button></div></div>`;
  const rows=[...list].reverse().map(v=>e&&e.v===v.v?form(v.v,v):`<div class="ver-row"><b>v${v.v}</b><span class="dv-sum">${linkify(v.summary||"交付")}</span><span class="at">${esc(v.at||"")}</span>
      ${v.url?`<a href="${esc(v.url)}" target="_blank" rel="noopener">打开 ↗</a>`:`<span class="hint" style="margin:0">无链接</span>`}<a href="#" onclick="dvOpen(${i.n},${v.v});return false">编辑</a><a href="#" onclick="confirmDvRemove(${i.n},${v.v});return false">删除</a></div>`).join("");
  const contents=`${rows}${e&&e.v===0?form(0,list.length?{}:{url:i.url}):`<a href="#" class="quiet-link" style="margin:6px 0 0;display:inline-block" onclick="dvOpen(${i.n},0);return false">＋ 手动添加版本</a>`}`;
  if(flat) return `<div class="versions-pane">${contents}</div>`;
  return `<details class="nc-vers" ${e||S.versOpen===i.n?"open":""} ontoggle="S.versOpen=this.open?${i.n}:null"><summary>全部版本（${list.length}）</summary>${contents}</details>`;
}
/* AI 能做到哪一步：判断新事时写下的；做不完的你来做，小清看进度、指出还缺什么 */
const REACH={full:"AI 可独立完成",click:"AI 起草，需你确认",tool:"缺少权限或工具，需你操作，小清跟进",owner:"需你本人处理，小清跟进"};
function lessonLine(i){   // 怎么做得更好: why this kind was sent back lately, so it is not done again
  const L=(i.work||{}).lessons||[]; if(!L.length||["待验收","完成","取消"].includes(i.status)) return "";
  return `<div class="lesson"><b>同类事项历史退回记录</b>${L.slice(0,2).map(x=>`<span>${esc(x)}</span>`).join("")}<span class="hint" style="margin:0">本次执行将重点规避</span></div>`;
}
function reachLine(i){
  const r=((D.judgments||{})[i.n]||{}).reach; if(!r||["完成","取消"].includes(i.status)) return "";
  return `<div class="reach ${r.can}"><b>${REACH[r.can]||""}</b>${r.does?`<span>AI 负责：${esc(r.does)}</span>`:""}${r.left?`<span>待补齐：${esc(r.left)}</span>`:""}</div>`;
}
function itemBackground(i){
  const text=String(i.extra||"").trim();
  if(!text) return "";
  const sections=text.split(/\n(?=\d{2}-\d{2} 并入（)/).map(block=>{
    const points=[],quotes=[];
    for(const line of block.split("\n").map(x=>x.trim()).filter(Boolean)){
      if(/^原话 \[/.test(line)) quotes.push(line.slice(3));
      else points.push(line);
    }
    const source=points.length&&/^\d{2}-\d{2} 并入（/.test(points[0])?points.shift():"";
    return `${source?`<div class="bg-source">${esc(source)}</div>`:""}<ul>${points.map(line=>`<li>${linkify(line.replace(/^•\s*/,""))}</li>`).join("")}</ul>${quotes.length?`<details><summary>查看会议原话（${quotes.length}）</summary>${quotes.map(q=>`<p>${esc(q)}</p>`).join("")}</details>`:""}`;
  });
  return `<section class="d-sec item-background"><h3>事项背景与要求</h3>${sections.join("")}</section>`;
}
/* 详情页上面：一张清晰的操作中枢卡——当前状态 + 主决策按钮置顶，次级管理按钮分组，有文档才展开文档区，无文档/无会话收成一条极简工具栏 */
function workDocInfo(i){
  const b=(i.plan||{}).brief||{}, m=b.material, place=b.place||{}, list=D.deliverables[i.n]||[], last=list[list.length-1];
  const doc=m&&m.url?{url:m.url,title:m.title||"参考材料",who:m.who,how:place.how==="新开一份"?"参考":"基于此文档继续"}
    :last&&last.url?{url:last.url,title:`v${last.v}　${String(last.summary||"交付").slice(0,30)}`,how:"最新交付"}
    :i.url?{url:i.url,title:"交付链接",how:"交付"}:null;
  const why=place.how==="新开一份"?`<div class="op-note">小清建议：新建文档${place.why?`，${esc(place.why)}`:""}</div>`:doc&&place.why?`<div class="op-note">${esc(place.why)}</div>`:"";
  const related=(b.related||[]).map(r=>`<div><a href="${esc(r.url)}" target="_blank" rel="noopener">${esc(r.title)} ↗</a>${r.who||r.note?`<span class="src">　${esc([r.who,r.note].filter(Boolean).join(" · "))}</span>`:""}</div>`).join("");
  const rel=related?`<details class="op-rel"><summary>相关资料（${b.related.length}）</summary>${related}</details>`:"";
  const vers=dvVersions(i,list), tags=dvTags(i);
  const editing=S.dvEdit&&S.dvEdit.n===i.n;
  return {doc,why,rel,related,vers,tags,hasCard:!!(doc||why||rel||vers||editing)};
}

function nextCard(i){
  const [what,tone]=nowText(i), list=D.deliverables[i.n]||[], last=list[list.length-1];
  const dv=last?`<div class="nc-dv"><span class="ver">v${last.v}</span><span class="dv-sum">${linkify(last.summary||"交付")}</span>${last.url?`<a class="btn pri" href="${esc(last.url)}" target="_blank" rel="noopener">打开文档 ↗</a>`:""}</div>
      ${dvTags(i)}${last.confirm?`<div class="nc-confirm"><b>待你确认</b>${esc(last.confirm)}</div>`:""}`:"";
  return `<div class="next ${tone}">${dv}${checkView(i)}<div class="what">${what}</div>${reachLine(i)}${lessonLine(i)}<div class="acts">${detailButtons(i).map(b=>btn(i,b)).join("")}</div>${inlineForm(i)}${dvVersions(i,list)}</div>`;
}
/* 小清的计划：归到哪、要做成什么、给谁看、做到什么算完、依据和假设。先给你看的，点「照计划做」才开工 */
const XB = () => `<span class="xb-face" aria-hidden="true"></span><b>小清</b>`;
const xbAv = (mood, cls="") => `<img class="xb-av ${cls}" src="/xiaobo/${mood}.svg" alt="" aria-hidden="true">`;
// a moment's face for a few seconds, then 小清 as usual (so the page does not keep bouncing)
const xbOnce = mood => `<span class="xb-mood" aria-hidden="true"><img class="xb-av" src="/xiaobo/idle.svg" alt=""><img class="xb-av once" src="/xiaobo/${mood}.svg" alt=""></span>`;
/* 小清的简报在最上面：为什么有这件事、要交什么、现在到哪了、还缺什么。交给 AI 的事，计划收在下面 */
function briefView(b,i){
  if(!b||!b.background) return "";
  const row=(k,v)=>v?`<div class="br-row"><span class="br-k">${k}</span><div class="br-v">${v}</div></div>`:"";
  return `<div class="brief">${row("背景",richText(b.background))}${row("交付目标",richText(b.deliver||""))}
    ${row("当前进展",richText(b.status||"")+documentRow(i,true))}
    ${(b.gaps||[]).length?row("待补齐",`<ul class="br-gaps">${b.gaps.map(g=>`<li>${richText(g)}</li>`).join("")}</ul>`):""}</div>`;
}
/* 「查看计划」：打开这件事，滚到对话里的完整计划；开始执行 / 修改计划就在计划下面 */
function viewPlan(n){
  S.viewingPlan=n;
  if(S.item!==n) openItem(n);
  S.detailInfo={n,key:"ai"}; render();
  setTimeout(()=>{ const el=$("#plan-"+n); if(el) scrollInPane(el,"start",true); },80);   // 只滚详情这一栏
}
/* 等本人确认的计划：作为对话里最新的一条，完整写出来，按钮紧跟在计划下面 */
function planPending(i){
  if(!planWaits(i)) return "";
  const keep=S.planOpen; S.planOpen=i.n; const plan=planCard(i); S.planOpen=keep;
  const A=TERM.act;
  const h=i.plan.handoff||{};
  return `<div class="plan-pending" id="plan-${i.n}" data-msg="plan">${plan}${h.choices?.length?`<div class="pp-pick"><b>选一个方向开始</b>${choiceChips(i,h.choices,false)}</div>`:""}<div class="pp-acts">${btn(i,[A.planOk,"plan_ok","pri"])}${btn(i,[A.planEdit,"add","","说明调整意见，小清将重新生成计划"])}</div>${inlineForm(i,"plan")}</div>`;
}
function planCard(i){
  const p=i.plan; if(!p||["完成","取消"].includes(i.status)) return "";
  if(p.state==="skipped") return `<div class="plan-card quiet">${XB()}<span class="hint" style="margin:0">${p.owner?"当前信息不足，小清稍后将重新评估。":`计划尚未生成。<button class="lnk" onclick="retryTaskPlan(${i.n})">重新规划</button>`}</span></div>`;
  const pj=p.project||{}, wait=p.state==="waiting", open=wait||S.planOpen===i.n, brief=briefView(p.brief,i);
  const list=(xs,f)=>(xs||[]).map(f).join("");
  const proj=pj.name?`<span class="pc-proj">${esc(pj.kind||"")}「${esc(pj.name)}」${pj.sure&&pj.sure!=="高"?`<i>把握${esc(pj.sure)}</i>`:""}</span>`:"";
  if(p.owner) return `<div class="plan-card">${`<div class="pc-h">${XB()}<span class="pc-t">已跟进进度</span>${proj}<span style="flex:1"></span><span class="src">${esc(p.at||"")}</span></div>`}${brief}</div>`;
  const head=`<div class="pc-h">${XB()}<span class="pill ${wait?"amber":""}">${esc(p.tier||"")}</span>${proj}<span style="flex:1"></span>${wait?"":`<button class="lnk" onclick="S.planOpen=S.planOpen===${i.n}?null:${i.n};render()">${open?"收起计划":"查看计划"}</button>`}</div>`;
  const goal=brief?"":`<div class="pc-goal">${esc(p.goal||"")}</div><div class="pc-reader">给 ${esc(p.reader||"")}</div>`;
  if(!open) return `<div class="plan-card">${head}${brief||goal}</div>`;
  const body=`${brief?`<div class="pc-sec"><div class="pc-k">目标交付</div><div class="pc-goal">${esc(p.goal||"")}</div><div class="pc-reader">给 ${esc(p.reader||"")}</div></div>`:""}
    ${routeView(i)}
    <div class="pc-sec"><div class="pc-k">验收标准</div><ul class="pc-done">${list(p.done_when,x=>`<li>${esc(x)}</li>`)}</ul></div>
    ${(p.basis||[]).length?`<div class="pc-sec"><div class="pc-k">依据</div><ul>${list(p.basis,b=>`<li>${esc(b.text)}<span class="src">　${esc(b.from)}</span></li>`)}</ul></div>`:""}
    ${(p.assumptions||[]).length?`<div class="pc-sec"><div class="pc-k">前提假设<span class="aside">如有偏差请点击「${TERM.act.planEdit}」</span></div><ul>${list(p.assumptions,x=>`<li>${esc(x)}</li>`)}</ul></div>`:""}
    <details class="pc-sec"><summary class="pc-k">步骤（${(p.steps||[]).length}）${(p.skills||[]).length?`· 用技能 ${esc(p.skills.join("、"))}`:""}</summary><ol>${list(p.steps,x=>`<li>${esc(x)}</li>`)}</ol>
      ${(p.folders||[]).length?`<div class="hint" style="margin:4px 0 0">先看：${list(p.folders,f=>`<code>${esc(f)}</code> `)}</div>`:""}</details>
    ${p.question?`<div class="nc-confirm"><b>待决策</b>${esc(p.question)}</div>`:""}`;
  return `<div class="plan-card ${wait?"wait":""}">${head}${brief}${goal}${body}</div>`;   // 照计划做 / 改计划 are in the panel above
}
/* 走哪条路：固定套路的事后台做完；其余做到交接点交给本人接着聊。小清写计划时定，本人在这里改 */
const ROUTES=["后台做完","先做几步再交给你"];
const planRoute = p => { const m=(p?.handoff||{}).mode; return m==="先做几步再交给你"?m:"后台做完"; };   // an older plan said 「AI 做完」
function routeView(i){
  const p=i.plan; if(!p||p.owner||["完成","取消"].includes(i.status)) return "";
  const route=planRoute(p), h=p.handoff||{};
  return `<div class="pc-sec"><div class="pc-k">走哪条路</div><div class="seg route-seg" role="radiogroup" aria-label="走哪条路">${ROUTES.map(r=>`<button type="button" class="${r===route?"on":""}" role="radio" aria-checked="${r===route}" onclick="event.stopPropagation();setRoute(${i.n},'${r}')">${r}</button>`).join("")}</div>${route===ROUTES[1]&&h.stop_at?`<div class="pc-stop">${esc(h.stop_at)}${h.why?`<span class="src">　${esc(h.why)}</span>`:""}</div>`:""}</div>`;
}
async function setRoute(n,mode){
  const i=byN(n); if(!i||!i.plan||planRoute(i.plan)===mode) return;
  if(!LIVE){ i.plan={...i.plan,handoff:{...(i.plan.handoff||{}),mode}}; return render(); }
  itemSaid(n,`改成：${mode}`);
  try{ await api("/api/plan",{rid:i.rid,op:"route",mode}); toast(mode===ROUTES[0]?"改成后台做完：做完再交你验收":"改成先做几步：做到交接点交给你接着聊"); }
  catch(e){ toast(e.message||"没改成，请稍后再试"); }
  itemSaidSync(n); load();
}
/* 验收卡上：小清核对的结论、计划里每条做到没有、这次照你以前的哪几条要求做了 */
function checkView(i){
  const p=i.plan; if(!p||i.status!=="待验收"||!p.check) return "";
  const c=p.check, mark={做到:"✓",没做到:"✗",没法验证:"?"};
  const head=c.state==="passed"?`<div class="ck-h ok">${XB()}<span>核对通过：${esc(c.summary)}</span></div>`
    :c.state==="failed"?`<div class="ck-h bad">${XB()}<span>经两轮核对仍有以下问题，请重点检查：</span></div><ul class="ck-p">${(c.problems||[]).map(x=>`<li>${esc(x)}</li>`).join("")}</ul>`:"";
  const ev=(p.evidence||[]).length?`<ul class="ck-ev">${p.evidence.map(e=>`<li class="${e.status==="做到"?"":"miss"}"><b>${mark[e.status]||"·"}</b>${esc(e.item)}<span class="src">　${esc(e.status==="做到"?e.where:e.why)}</span></li>`).join("")}</ul>`:"";
  const used=(p.basis||[]).filter(b=>/退回|经验|本人|要求|说过/.test(b.from)).slice(0,3);
  const mem=used.length?`<div class="ck-mem">本次已遵循以下历史要求：${used.map(b=>`${esc(b.text)}<span class="src">（${esc(b.from)}）</span>`).join("；")}</div>`:"";
  return head+ev+mem;
}
function composer(i){
  const n=i.n, busy=pendingFor(n), cancelled=i.status==="取消", v=(D.deliverables[n]||[]).length;
  const what=cancelled?"该事项已取消，点击「恢复」后才可交由 AI 处理"
    :["完成","待验收"].includes(i.status)?`发送给 AI：按意见修改并生成 v${v+1}`
    :isWorking(i)?"发送给 AI：作为补充说明发送给正在执行的 AI"
    :i.who==="AI"?"发送给 AI：按指令继续执行":"发送给 AI：将此事项交由 AI 执行";
  return `<div class="composer">${busy?`<div class="cmp-state">${esc(busy.message||"正在发送")}…</div>`:""}
    <textarea id="saybox" data-draft="say-${n}" aria-label="和 AI 说这件事" placeholder="说明具体要求交由 AI 处理，也可直接输入「完成」「周五」「取消」" onkeydown="if(event.key==='Enter'&&(event.metaKey||event.ctrlKey)){event.preventDefault();sendSay()}"></textarea>
    <div class="bot"><span>${what}，⌘↩ 发送</span><span class="btns"><button class="btn ghost" onclick="sendNote(false)" title="仅保存为本地备注，不发送给 AI">仅记备注</button><button class="btn pri" ${busy||cancelled?"disabled":""} onclick="sendSay()">发给 AI</button></span></div></div>`;
}
/* ---------- 事项详情：这件事本身在最上面，标题、截止、负责、项目都能直接改；AI 的计划和工作记录放在下面的分页 ---------- */
/* 打开事项先看任务、当前节点和聊天。出处与资料按需展开，一次看一栏。 */
function itemView(i){
  if(S.tab){
    const key={source:"source",plan:"ai",work:"ai",sessions:"source",prompt:"ai"}[S.tab];
    S.detailInfo=key?{n:i.n,key}:null;
    if(S.tab==="prompt") S.promptOpen=i.rid;
    S.tab=null;
  }
  return `<div class="d-head">${detailTop(i)}${titleView(i)}${metaChips(i)}${stageBar(i)}</div>
    <div class="d-main">${itemDescription(i)}${decisionCard(i)}${xbJobRow(i,false)}${(i.work||{}).waiting_outline?outlineCard(i):""}${replyView(i)}${noticeView(i)}${itemInfo(i)}</div>
    ${S.view==="xiaobo"&&wide()?`<div class="d-body"><div class="xc-item-foot"><button class="btn" onclick="itemXbOpen(${i.n})">在左边的对话里聊这件事</button></div></div>`
      :conversationPane(i)}`;
}
/* 打开事项默认展开「背景与要求」（没有内容就不展开）；本人点过之后按本人选的来，再点一次收起 */
function infoKey(i){ return S.detailInfo?.n===i.n?S.detailInfo.key:backgroundPanel(i)?"background":null; }
function toggleItemInfo(n,key){
  const i=byN(n); S.viewingPlan=null;
  S.detailInfo={n,key:i&&infoKey(i)===key?null:key};
  S.chip=null; render();
}
function itemInfo(i){
  const key=infoKey(i), list=D.deliverables[i.n]||[];
  const sections=[["background","背景与要求"],["ai","AI 判断"],["result","任务结果"]];
  if(list.length||S.dvEdit?.n===i.n) sections.push(["versions","全部版本"]);
  let body="";
  if(key==="source") body=sourceLine(i)+sourceQuote(i)+pastOf(i)+(i.sessions?.length?sessionsTab(i):"");
  if(key==="background") body=backgroundPanel(i)||'<p class="hint">暂无背景与要求</p>';
  if(key==="ai"){
    const notes=(D.threads[i.n]||[]).filter(m=>m.from==="ai"&&/^判断：/.test(m.text));
    const judgment=notes.map(m=>`<p class="judgment-note">${linkify(m.text.slice(3))}</p>`).join("");
    body=(planWaits(i)?planPending(i):planTab(i))+judgment+reachLine(i)+lessonLine(i)+dvKind(i)+aiPickView(i)+workTab(i);
  }
  if(key==="result") body=(documentRow(i,false)||`<p class="hint">暂无交付结果</p>`)+dvReview(i)+checkView(i);
  if(key==="versions") body=dvVersions(i,list,true);
  const buttons=sections.map(([k,label])=>`<button type="button" aria-expanded="${k===key}" onclick="toggleItemInfo(${i.n},'${k}')">${label}${k==="versions"?` <span>${list.length}</span>`:""}</button>`).join("");
  return `<div class="item-info"><div class="info-tabs" role="group" aria-label="事项资料">${buttons}</div>${body?`<section class="info-pane" aria-label="${key==="source"?"来源":sections.find(([k])=>k===key)?.[1]||""}">${body}</section>`:""}</div>`;
}
/* 顶部进度条：这件事现在走到哪一步、在等谁 */
function stageOf(i){
  const ai=i.who==="AI";
  const steps=ai?["收进","写计划","确认计划","AI 执行","验收","完成"]:["收进","进行中","完成"];
  if(i.status==="取消") return {steps,at:-1,note:"已取消"};
  if(i.status==="完成") return {steps,at:steps.length-1,note:""};
  if(!ai) return {steps,at:["待确认","未开始"].includes(i.status)?0:1,note:i.who==="别人"?"对方处理中":""};
  if(planWaits(i)) return {steps,at:2,note:""};
  if(i.status==="待验收") return {steps,at:4,note:TERM.status.review};
  if(handedOver(i)) return {steps,at:3,note:TERM.status.handed};
  if(blockedAI(i)) return {steps,at:3,note:TERM.status.reply};
  if(isWorking(i)||i.status==="进行中") return {steps,at:3,note:"执行中"};
  if(i.plan&&i.plan.state==="ok") return {steps,at:3,note:"排队开工"};
  if(i.status==="待确认") return {steps,at:0,note:TERM.status.assign};
  return {steps,at:1,note:"小清撰写中"};
}
function stageBar(i){
  const {steps,at,note}=stageOf(i);   // the due date is already in the line above
  const review=(planWaits(i)?`<button class="lnk" onclick="viewPlan(${i.n})">查看计划</button>`:"")+(handedOver(i)?"":chatOnBtn(latestChat(i),"lnk"));   // handed: the card below has it, once
  if(at<0) return `<div class="stage"><span class="st-note">${note}</span></div>`;
  return `<div class="stage" aria-label="进度：${esc(steps[at])}${note?"，"+note:""}"><div class="st-steps">${steps.map((s,k)=>`<span class="st ${k<at?"done":k===at?"on":""}">${esc(s)}${k===at&&note?`<em>${esc(note)}</em>`:""}</span>`).join('<span class="st-line"></span>')}</div>${review}</div>`;
}
/* 这件事怎么来的：一行，放在最上面 */
function sourceLine(i){
  const bits=[esc(i.source||"手动添加"),...sourceAttribution(i).map(([k,v])=>`${esc(k)}：${esc(v)}`)];
  const parent=i.parent&&byN(i.parent), kids=D.items.filter(x=>x.parent===i.n);
  const rel=[parent?`给 <a href="#" onclick="openItem(${parent.n});return false">#${parent.n} ${esc(parent.title)}</a> 准备的前置材料`:"",
    kids.length?`前置材料：${kids.map(k=>`<a href="#" onclick="openItem(${k.n});return false">#${k.n}</a>`).join("、")}`:""].filter(Boolean);
  return `<div class="d-src"><span class="k">来源</span><span>${bits.join(" · ")}</span>${i.source_url?`<a href="${esc(i.source_url)}" target="_blank" rel="noopener">查看来源 ↗</a>`:""}${rel.map(r=>`<span>${r}</span>`).join("")}</div>`;
}
/* 事项详情的规矩：
   顶栏左边是「这是哪件事」（编号、状态），右边是操作（完成、⋯、×），× 永远在最右；
   标题下一行灰字属性（负责 · 截止 · 归属 · 来源），末尾一个「＋」补充没填的东西——没填的字段一律不显示；
   AI 等你拍板时才出现一张决策卡；有交付时一条文件条；下面是这件事本身（说明、原话、背景、在等、人物、关联），不套大卡片。 */
function detailTop(i){
  const w=wide();
  return `<div class="d-top">${w?"":`<button class="btn ghost" onclick="closeItem()" aria-label="关闭详情">← 返回</button>`}<span class="d-no">#${i.n}</span>${pill(i)}<span style="flex:1"></span>
      ${headDone(i)}${headMore(i)}${w?`<button class="d-close" onclick="closeItem()" aria-label="关闭详情" title="关闭 (Esc)">×</button>`:""}</div>`;
}
function decisionCard(i){
  const [what,tone]=nowText(i), list=D.deliverables[i.n]||[], last=list[list.length-1];
  const step=!isWorking(i)&&(blockedAI(i)||planWaits(i))?[]:stepButtons(i);   // answering / the plan: the bar over the chat box has these buttons, once
  const review=i.status==="待验收", inspectingResult=S.detailInfo?.n===i.n&&S.detailInfo.key==="result";
  const confirm=review&&last?.confirm?`<div class="nc-confirm"><b>待你确认</b>${esc(last.confirm)}</div>`:"";
  const caution=review&&!inspectingResult&&i.plan?.check?.state==="failed"?`<button class="lnk" onclick="S.detailInfo={n:${i.n},key:'result'};render()">核对发现问题 · 查看详情</button>`:"";
  const form=inlineForm(i);
  if(planWaits(i)) return S.inline?.n===i.n&&S.inline?.k==="link"?form:"";
  if(!step.length&&!review&&!form) return "";
  const talk=handedOver(i)?chatOnBtn(handedChat(i),"btn pri"):"", picks=handedOver(i)&&!i.handed?.returned?choiceChips(i,i.handed?.choices,true):"";
  return `<section class="d-decide ${tone}">${review&&!inspectingResult?documentRow(i,false):""}<div class="dd-row"><div class="dd-what">${what}</div><div class="dd-acts">${talk}${step.map(b=>btn(i,b)).join("")}${heardBack(i)?`<button class="btn" onclick="keepWaiting(${i.n})">继续等</button>`:""}</div></div>${picks}${confirm}${caution}${form}</section>`;
}
const DOC_IC='<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M9 2H5a1.5 1.5 0 0 0-1.5 1.5v9A1.5 1.5 0 0 0 5 14h6a1.5 1.5 0 0 0 1.5-1.5V5.5Z"/><path d="M9 2v3.5h3.5"/></svg>';
function documentRow(i,reference){
  const last=(D.deliverables[i.n]||[]).at(-1), material=i.plan?.brief?.material;
  const doc=reference?material:last||{url:i.url}, title=reference?material?.title:doc?.summary;
  if(!doc?.url) return !reference&&title?`<div class="result-summary">${esc(title)}</div>`:"";
  const edit=reference?`editReference(${i.n})`:`dvOpen(${i.n},${last?.v||0})`;
  return `<div class="item-doc-row"><a class="ds-file" href="${esc(doc.url)}" target="_blank" rel="noopener" title="${esc(doc.url)}"><span class="ds-ic">${DOC_IC}</span><span class="ds-t">${esc(title||(reference?"参考文档":"交付文档"))}</span>${!reference&&last?`<span class="ds-v">v${last.v}</span>`:""}<span class="ds-go">↗</span></a><button class="lnk" onclick="${edit}">更换文档</button>${reference?`<button class="lnk" onclick="editReference(${i.n},true)">不使用</button>`:""}</div>`;
}
async function editReference(n,remove=false){
  const i=byN(n), plan=i?.plan, material=plan?.brief?.material;
  if(!material?.url) return;
  let url="";
  if(remove){
    if(!await openConfirm({title:"移除参考文档？",body:material.title||material.url,confirmText:"移除"})) return;
  }else{
    const value=await openPrompt({title:"更换参考文档",defaultValue:material.url,confirmText:"保存"});
    if(value==null) return;
    url=value.trim();
    if(!/^https?:\/\/\S+$/i.test(url)) return toast("请输入有效的文档链接");
  }
  if(LIVE){
    try{ await api("/api/plan",{op:"reference",rid:i.rid,revision:plan.revision,url}); await load(); }
    catch(e){ toast(e.message||"保存失败"); }
  }else{
    plan.brief.material=url?{title:new URL(url).hostname,url}:null;
    delete plan.brief.place; render();
  }
}
function itemDescription(i){
  const n=i.n, said=String(i.next||"").trim(), text=said===String(i.title||"").trim()?"":said, editing=S.editDesc===n;   // the same words as the title add nothing
  const desc=editing?`<div class="cz-sec"><div class="cz-k">说明</div><textarea id="d-desc-in" class="about-in" rows="${Math.min(8,Math.max(3,fitRows(text)))}" aria-label="这件事要做什么" onkeydown="if(event.key==='Enter'&&(event.metaKey||event.ctrlKey))saveDesc(${n});if(event.key==='Escape'){event.stopPropagation();S.editDesc=null;render()}">${esc(text)}</textarea>
      <div class="acts about-acts"><button class="btn pri" onclick="saveDesc(${n})">保存</button><button class="btn ghost" onclick="S.editDesc=null;render()">取消</button></div></div>`
    :text?`<div class="cz-sec"><div class="cz-desc" role="button" tabindex="0" title="点击修改" onclick="editDesc(${n})" onkeydown="if(event.key==='Enter')editDesc(${n})">${linkify(text)}</div></div>`:"";
  return desc;
}
function sourceQuote(i){
  const n=i.n, q=String(i.quote||"").split("\n").map(l=>l.trim()).filter(Boolean).join("\n"), open=S.quoteOpen===n, long=q.length>160||q.split("\n").length>3;
  const quote=q?`<div class="cz-sec"><div class="cz-k">原话</div><blockquote class="cz-quote${long&&!open?" clamp":""}">${esc(open?q:q.slice(0,400))}</blockquote>${long?`<button class="lnk cz-more" onclick="S.quoteOpen=${open?"null":n};render()">${open?"收起":"展开"}</button>`:""}</div>`:"";
  return quote;
}
function backgroundPanel(i){   // "" when there is nothing: the default view then stays closed
  const brief=i.plan?.brief||{};
  const criterion=i.criterion?`<div class="cz-sec"><div class="cz-k">验收标准</div>${esc(i.criterion)}</div>`:"";
  const briefText=brief.background?`<div class="cz-sec">${richText(brief.background)}</div>`:"";
  return criterion+itemBackground(i)+briefText+documentRow(i,true)+aboutWait(i)+peopleLine(i)+chainLine(i);
}
function peopleLine(i){
  if(S.peopleEdit===i.n) return participantEditor(i);
  const p=participantsOf(i), bits=PARTICIPANT_ROLES.map(([k,l])=>{ const v=k==="related"?(p.related||[]).join("、"):p[k]; return v?`<span><em>${l.replace(/人$/,"")}</em>${esc(v)}</span>`:""; }).filter(Boolean);
  if(!bits.length) return "";
  return `<div class="cz-line" role="button" tabindex="0" title="点击修改人物关系" onclick="S.peopleEdit=${i.n};S.organizationError='';render()"><span class="cz-k">人物</span><span class="cz-people">${bits.join('<i>·</i>')}</span></div>`;
}
const hiddenRelated=new Set();
function relatedKey(n,m){
  const ids=[byN(n)?.rid||n,byN(m)?.rid||m].sort();
  return JSON.stringify(["related",D.gate?.user||"",...ids]);
}
function maybeOff(n,m){ const key=relatedKey(n,m); if(hiddenRelated.has(key)) return true; try{return !!localStorage.getItem(key);}catch{return false;} }
function maybeHide(n,m){ const key=relatedKey(n,m); hiddenRelated.add(key); try{localStorage.setItem(key,"1");}catch{} render(); }
function chainLine(i){
  const has=(i.before||[]).length||(i.after||[]).length||(i.related||[]).some(n=>byN(n)&&!maybeOff(i.n,n))||S.linking===i.n;
  return has?`<div class="cz-chain">${chainView(i,true)}</div>`:"";
}
function sourceAttribution(i){
  const o=originOf(i);
  if(o.kind==="聊天") return [["原消息发送者",o.sender||"未确定"],...(o.recipient?[["接收人",o.recipient]]:[])];
  const person=(i.association_evidence||{}).source_person||o.person;
  return person?[["来源关联人",person]]:[];
}

/* 右上角：「完成」一直在（已结束的是「恢复」）；「⋯」里是等某件事、取消事项 */
function headDone(i){
  const shut=["完成","取消"].includes(i.status);
  return `<button class="d-done${shut?" shut":""}" ${pendingFor(i.n)?"disabled":""} onclick="quickDone(${i.n})">${shut?TERM.act.restore:`<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3.8 8.4l2.7 2.7 5.7-6"/></svg>${TERM.act.done}`}</button>`;
}
function headMore(i){
  const logs=(D.threads[i.n]||[]).filter(m=>m.from==="system"||m.kind==="step").length;
  const count=i.plan?.brief?.related?.length||0;
  const list=[...(count?[[`相关资料（${count}）`,"related_docs"]]:[]),...baseButtons(i).filter(b=>b[1]!=="restore"),...(logs?[[`操作记录（${logs}）`,"log_view"]]:[])]; if(!list.length) return "";
  const open=S.dmenu===i.n;
  return `<span class="d-more-wrap"><button class="d-more-btn" aria-label="更多操作" aria-expanded="${open}" onclick="event.stopPropagation();S.dmenu=${open?"null":i.n};render()">⋯</button>${open?`<div class="d-menu" role="menu">${list.map(([l,k,,ph])=>`<button role="menuitem" class="${k==="cancel"?"danger":""}" onclick="S.dmenu=null;act(${i.n},'${k}',${ph?`'${ph}'`:"null"},this)">${l}</button>`).join("")}</div>`:""}</span>`;
}
/* 标题：点一下就能改，回车保存，Esc 放弃 */
function titleView(i){
  if(S.editTitle===i.n) return `<input id="d-title-in" class="d-title-in" value="${esc(i.title)}" maxlength="120" aria-label="事项标题"
    onkeydown="if(event.key==='Enter'){event.preventDefault();saveTitle(${i.n})}if(event.key==='Escape'){event.stopPropagation();S.editTitle=null;render()}" onblur="saveTitle(${i.n})">`;
  return `<div class="d-title editable" role="button" tabindex="0" title="点击修改标题" onclick="editTitle(${i.n})" onkeydown="if(event.key==='Enter')editTitle(${i.n})">${esc(i.title)}<span class="pen" aria-hidden="true">✎</span></div>`;
}
function editTitle(n){ S.editTitle=n; render(); setTimeout(()=>{ const el=$("#d-title-in"); if(el){ el.focus(); el.select(); } },20); }
async function saveTitle(n){
  if(S.editTitle!==n) return;
  const v=String(($("#d-title-in")||{}).value||"").replace(/\s+/g," ").trim(), i=byN(n); S.editTitle=null;
  if(!i||!v||v===i.title) return render();
  if(pendingFor(n)){S.editTitle=n;return toast("上一条操作仍在处理，请稍后保存");}
  if(!LIVE)i.title=v; await apply(n,"rename",v);
}
/* 负责、截止、项目：每个都是一个可点的小标签，点开就地改 */
function metaChips(i){
  const d=due(i), pj=projOf(i.project), open=!["完成","取消"].includes(i.status), on=k=>S.chip&&S.chip.n===i.n&&S.chip.kind===k;
  const item=(k,html,cls="",call="")=>`<button class="dm${cls?" "+cls:""}${on(k)?" on":""}" aria-expanded="${on(k)}" onclick="${call||`toggleChip(${i.n},'${k}')`}">${html}</button>`;
  const parts=[
    open?item("who",i.status==="待确认"&&i.who==="我"?"待分配":`${avatar(i)}${esc(whoText(i)||"待定负责")}`):`<span class="dm flat">${avatar(i)}${esc(whoText(i))}</span>`,
    `<button class="dm source-chip" aria-label="来源：${esc(i.source||"手动添加")}" aria-expanded="${S.detailInfo?.n===i.n&&S.detailInfo.key==="source"}" onclick="toggleItemInfo(${i.n},'source')">${esc(i.source||"手动添加")} <span aria-hidden="true">⌄</span></button>`,
    open&&d?item("due",esc(d),late(i)?"late":""):"",
    item("home",`${homeOf(i).kind==="project"?projDot(pj):""}${esc(homeLabel(i))}${pj&&i.project_by==="猜"?`<em>AI 推测</em>`:""}`,"",`S.moving=[${i.n}];S.organizationError='';render()`),
    i.version?`<span class="dm flat">${esc(i.version.name)}</span>`:"",
    closedText(i)?`<span class="dm flat">${closedText(i)}</span>`:""].filter(Boolean);
  return `<div class="d-chips dmeta">${parts.join('<span class="dm-sep" aria-hidden="true">·</span>')}${item("add","＋","add")}</div>${chipMenu(i)}`;
}
function toggleChip(n,kind){ S.chip=S.chip&&S.chip.n===n&&S.chip.kind===kind?null:{n,kind}; render(); }
function chipMenu(i){
  if(!S.chip||S.chip.n!==i.n) return "";
  const n=i.n, opt=(label,call,cur=false)=>`<button class="cm-opt${cur?" on":""}" onclick="S.chip=null;${esc(call)}">${label}</button>`;   // the call may hold quotes: escape it for the attribute
  if(S.chip.kind==="who") return `<div class="chip-menu" role="menu">${opt("我负责",`apply(${n},'me')`,i.status!=="待确认"&&i.who==="我")}${opt("交给 AI",`apply(${n},'ai')`,i.who==="AI")}${opt("交给别人…",`delegateTo(${n})`,i.who==="别人")}</div>`;
  if(S.chip.kind==="add"){
    const live=!["完成","取消"].includes(i.status), said=String(i.next||"").trim(), p=participantsOf(i);
    const hasPeople=PARTICIPANT_ROLES.some(([k])=>k==="related"?(p.related||[]).length:p[k]);
    const rows=[
      !said||said===String(i.title||"").trim()?opt("说明",`editDesc(${n})`):"",
      live&&!i.due?opt("截止日",`toggleChip(${n},'due')`):"",
      opt(hasPeople?"修改人物":"人物",`S.detailInfo={n:${n},key:"background"};S.peopleEdit=${n};S.organizationError='';render()`),
      live?opt("等某件事后提醒我",`S.remAdd={n:${n}};render()`):"",
      opt("关联其他事项",`S.detailInfo={n:${n},key:"background"};S.linking=${n};render();setTimeout(()=>$('#link-pick')?.focus(),30)`),
      i.status!=="取消"&&!i.url&&!D.deliverables[i.n]?.length?opt("交付链接",`dvOpen(${n},0)`):""].filter(Boolean).join("");
    return `<div class="chip-menu add-menu" role="menu">${rows}</div>`;
  }
  if(S.chip.kind==="due") return `<div class="chip-menu" role="menu">${["今天","明天","周五","下周一"].map(t=>opt(t,`apply(${n},'date','${t}')`)).join("")}
    <label class="cm-date">选日期<input type="date" value="${esc(i.due||"")}" onchange="S.chip=null;apply(${n},'date',this.value)"></label>${i.due?opt("清除",`apply(${n},'undate')`):""}</div>`;
  return "";
}
async function delegateTo(n){
  const who=await openPrompt({title:"交给谁",placeholder:"同事的名字",confirmText:"确定"});
  if(who&&who.trim()) apply(n,"delegate",who.trim()); else render();
}
/* 「这件事」：要做什么（能改）、原话、做到什么算完、背景、前后关联——这些比 AI 的计划重要，放在最前面 */
function aboutCard(i){
  const n=i.n, said=String(i.next||"").trim(), text=said===String(i.title||"").trim()?"":said, editing=S.editDesc===n;   // the same words as the title add nothing
  const desc=editing?`<textarea id="d-desc-in" class="about-in" rows="${Math.min(8,Math.max(3,fitRows(text)))}" aria-label="这件事要做什么" onkeydown="if(event.key==='Enter'&&(event.metaKey||event.ctrlKey))saveDesc(${n});if(event.key==='Escape'){event.stopPropagation();S.editDesc=null;render()}">${esc(text)}</textarea>
      <div class="acts about-acts"><button class="btn pri" onclick="saveDesc(${n})">保存</button><button class="btn ghost" onclick="S.editDesc=null;render()">取消</button></div>`
    :`<div class="about-desc${text?"":" empty"}" role="button" tabindex="0" title="点击修改" onclick="editDesc(${n})" onkeydown="if(event.key==='Enter')editDesc(${n})">${text?linkify(text):"写下这件事要做什么"}</div>`;
  const q=String(i.quote||"").split("\n").map(l=>l.trim()).filter(Boolean).join("\n"), long=q.length>240||q.split("\n").length>4;   // blank lines squeezed out
  const quote=q?`<blockquote class="about-quote${long?" clamp":""}">${esc(long?q.slice(0,240):q)}</blockquote>${long?`<button class="lnk about-more-q" onclick="S.tab='source';render()">看全文</button>`:""}`:"";
  const done=i.criterion?`<div class="about-row"><span class="k">做到</span><span>${esc(i.criterion)}</span></div>`:"";
  const bg=String(i.extra||"").trim()?`<details class="about-more"${S.bgOpen===n?" open":""} ontoggle="S.bgOpen=this.open?${n}:null"><summary>背景与要求</summary>${itemBackground(i)}</details>`:"";
  const plan="";   // a plan waiting is said once, in the card above with its buttons
  const addDv=i.status!=="取消"&&!(D.deliverables[n]||[]).length?`<a href="#" class="quiet-link" style="margin:0" onclick="dvOpen(${n},0);return false">${i.url?"更换交付链接":"添加交付链接"}</a>`:"";
  const waitLink=aboutWaitLink(i), links=[addDv,waitLink].filter(Boolean).join("");
  return `<section class="about"><div class="about-h">这件事</div>${desc}${quote}${done}${aboutWait(i)}${plan}${bg}${participantEditor(i)}<div class="about-chain">${chainView(i)}${links?`<div class="about-dv">${links}</div>`:""}</div></section>`;
}
function editDesc(n){ S.editDesc=n; render(); setTimeout(()=>{ const el=$("#d-desc-in"); if(el){ el.focus(); el.setSelectionRange(el.value.length,el.value.length); } },20); }
async function saveDesc(n){
  const v=String(($("#d-desc-in")||{}).value||"").trim(), i=byN(n); S.editDesc=null;
  if(!i||v===String(i.next||"").trim()) return render();
  if(!v){ render(); return toast("说明不能为空"); }
  if(pendingFor(n)){S.editDesc=n;return toast("上一条操作仍在处理，请稍后保存");}
  if(!LIVE)i.next=v; await apply(n,"describe",v);
}
function planTab(i){
  const keep=S.planOpen; S.planOpen=i.n; const plan=planCard(i).replace(/<button class="lnk" onclick="S\.planOpen=[^"]*">[^<]*<\/button>/,""); S.planOpen=keep;   // the whole plan, no fold toggle
  const open=!["完成","取消"].includes(i.status);
  const w=i.work||{}, outline=w.waiting_outline?"":outlineCard(i);
  const tm=D.settings?.task_models||{}, selected=i.task_model||(!i.ai_for&&tm.execute), missing=selected&&!(tm.choices||[]).some(x=>sameTaskModel(x,selected)&&x.available!==false);
  const alternate=missing&&tm.plan&&(tm.choices||[]).some(x=>sameTaskModel(x,tm.plan)&&x.available!==false)?`<button class="btn" onclick="saveTaskModel({role:'execute',rid:byN(${i.n}).rid,choice:D.settings.task_models.plan})">此事项改用规划模型</button>`:"";
  const rows=[...(i.who==="AI"&&open?[["执行模型",taskModelPicker("execute",i)+alternate]]:[]),...(open?[["执行策略",itemModeSeg(i)+(w.kind?`<span class="hint" style="margin:0">类型：${esc(w.kind)} · 规格：${esc(w.spec||"")}</span>`:"")]]:[])];
  const how=rows.length?`<div class="plan-how">${rows.map(([k,v])=>`<div class="mr"><span class="k">${k}</span><span class="v">${v}</span></div>`).join("")}</div>`:"";
  return (plan||outline?plan+outline:`<div class="hint" style="margin:0">这件事还没有 AI 计划。</div>`)+how;
}
function workTab(i){
  const open=S.promptOpen===i.rid||S.tab==="prompt";   // asked for by name (the old 「AI 收到的说明」 tab): shown open
  return `<details class="log-fold"${open?" open":""} ontoggle="S.promptOpen=this.open?'${i.rid}':null;if(this.open)render()"><summary>AI 收到的说明</summary>${open?promptTab(i):""}</details>
    <div class="work-foot"><a href="#" class="quiet-link" onclick="pickUp(${i.n});return false">在 ${esc(pickupName())} 中继续做这件事</a></div>`;
}
/* 交给 AI 的说明：这件事最近一次交给 AI 时，AI 收到的完整文字（原样） */
const PROMPTS={};
function promptTab(i){
  const p=PROMPTS[i.rid];
  if(!p){ PROMPTS[i.rid]={loading:true}; loadPrompt(i.rid); return `<div class="hint">读取中…</div>`; }
  if(p.loading) return `<div class="hint">读取中…</div>`;
  if(p.error) return `<div class="hint">${esc(p.error)}</div>`;
  if(!p.text) return `<div class="hint">当前事项尚未交由 AI 执行（或提交于旧版本），暂无记录。下次交由 AI 执行后将在此完整展示输入说明。</div>`;
  return `<p class="hint" style="margin:0 0 8px">${esc(p.at)} 交给 AI 的完整说明，原样显示：本人的经验库目录、关于你、共同规矩、这件事的说明和要求。</p><pre class="prompt-text">${esc(p.text)}</pre>`;
}
async function loadPrompt(rid){
  if(!LIVE){ PROMPTS[rid]={text:"",at:""}; return render(); }
  try{ const r=await api("/api/item/prompt",{rid}); PROMPTS[rid]={text:r.text||"",at:r.at||""}; }
  catch(e){ PROMPTS[rid]={error:"加载失败，无法连接本地服务"}; }
  render();
}
/* ---------- 这一件交给哪个 AI：默认是设置里选的那个，单独换只影响这一件 ---------- */
const HANDOFF="handoff";
function aiOfItem(i){
  const st=D.settings||{}, mine=i.ai_for;
  const supplier=((st.provider_setup||{}).profiles||[]).find(p=>p.id===i.provider_for);
  const name=supplier?supplier.name:mine===HANDOFF?"等待外部 AI 接管":mine?engName(mine):engName(st.engine||"codex");
  return `<button class="proj-chip" onclick="S.aiPick=S.aiPick===${i.n}?null:${i.n};S.handoff=null;render()" title="仅调整当前事项">${esc(name)}</button>${mine&&mine!==HANDOFF?`<span class="quiet-link" style="margin:0">仅当前事项</span>`:""}`;
}
function aiPickView(i){
  const st=D.settings||{}, h=S.handoff&&S.handoff.n===i.n?S.handoff:null;
  if(h){ S.handoff=null; }
  if(S.aiPick!==i.n) return "";
  const found=(D.system||{}).engines||{}, usual=st.engine||"codex", now=i.provider_for?"provider:"+i.provider_for:i.ai_for||"";
  const opts=[["",`跟随默认设置（${engName(usual)}）`],["cindy","Cindy"],
    ...LOCAL_ENGINES.filter(e=>found[e]!==false&&(e!=="api"||!st.provider_setup?.profiles.length)).map(e=>[e,ENGINE_NAME[e]]),...((st.provider_setup||{}).profiles||[]).map(p=>["provider:"+p.id,p.name+(p.key_last4?" ····"+p.key_last4:"")]),[HANDOFF,"其他 AI…"]].filter(([v])=>v===""||v!==usual);
  return `<div class="chips" style="margin:12px 0 0;align-items:center"><span class="hint" style="margin:0 4px 0 0">仅调整当前事项，不影响默认配置：</span>${opts.map(([v,l])=>`<button class="chip ${v===now?"on":""}" data-v="${esc(v)}" onclick="handTo(${i.n},this.dataset.v)">${esc(l)}</button>`).join("")}</div>`;
}
async function handTo(n,to){
  S.aiPick=null;
  if(!LIVE){ const i=byN(n); i.provider_for=to.startsWith("provider:")?to.slice(9):null; i.ai_for=i.provider_for?"api":to||null; render(); return; }
  try{ const r=await api("/api/item/ai",{n,to},30000);
    if(r.message){ S.handoff={n,text:r.message,to:to===HANDOFF?"":r.to}; if(r.note) toast(r.note); }
    else toast(r.note||(to?`#${n} 已指派给 ${r.to}`:`#${n} 已恢复由 ${r.to} 处理`));
    await load(); }
  catch(e){ toast(e.message||"切换失败，无法连接本地服务"); render(); }
}
/* ---------- 回复对方：AI 起草，本人看过、可以改，点「发送」才以本人身份回到原消息下面 ---------- */
// ponytail: line count guessed at ~40 characters per line; the box can still be dragged taller
function fitRows(text){ const n=String(text||"").split("\n").reduce((a,l)=>a+Math.max(1,Math.ceil(l.length/40)),0); return Math.min(24,Math.max(8,n+1)); }
function replyView(i){
  const r=i.draft_reply; if(!r) return "";
  if(r.status==="sent") return `<div class="d-sec" style="padding-top:14px"><h3>已回复</h3><div class="inner-list"><div class="dv-row"><div style="min-width:0"><div class="t wrap">${linkify(r.text)}</div><div class="s">${esc(String(r.sent_at||"").slice(5,16).replace("T"," "))} 发出</div></div></div></div></div>`;
  const can=!!r.where;
  return `<div class="d-sec" style="padding-top:14px"><h3>待发送回复<span class="hint" style="margin:0 0 0 8px;font-weight:400">${can?`由 AI 起草，点击「发送」后将以你的身份回复至${esc(r.where)}`:"该事项非来源于飞书或 Slack 消息，请复制后自行发送"}</span></h3>
    <textarea id="reply-${i.n}" data-draft="reply-${i.n}" rows="${fitRows(r.text)}" style="width:100%" aria-label="待发送回复">${esc(r.text)}</textarea>
    <div class="acts" style="margin-top:6px">${can?`<button class="btn pri" onclick="sendReply(${i.n})">发送</button>`:""}<button class="btn" onclick="copyReply(${i.n})">复制</button><button class="btn ghost" onclick="dropReply(${i.n})">忽略</button></div></div>`;
}
function replyText(n){ const el=$("#reply-"+n); return String(el?el.value:(byN(n).draft_reply||{}).text||"").trim(); }
async function sendReply(n){
  const i=byN(n), text=replyText(n); if(!text) return toast("回复内容不能为空");
  if(!LIVE) return toast("演示模式：不会实际发送");
  try{ await api("/api/reply/send",{rid:i.rid,text},40000); drafts.delete("reply-"+n); toast("已发送"); }catch(e){ toast(e.message||"发送失败"); }
  load();
}
async function dropReply(n){
  const i=byN(n);
  if(LIVE){ try{ await api("/api/reply/drop",{rid:i.rid}); }catch(e){ return toast(e.message||"操作失败"); } } else i.draft_reply=null;
  drafts.delete("reply-"+n); toast("已忽略该回复"); LIVE?load():render();
}
function copyReply(n){ navigator.clipboard?.writeText(replyText(n)).then(()=>toast("已复制"),()=>toast("复制失败，请手动复制")); }
/* ---------- 群通知：AI 起草（比如 PR 发了通知 reviewer），本人看过、可以改，点「发送」才以本人身份发到那个 Slack 频道 ---------- */
function noticeView(i){
  const r=i.draft_notice; if(!r) return "";
  const where=esc(r.label||r.channel);
  if(r.status==="sent") return `<div class="d-sec" style="padding-top:14px"><h3>已发送群通知</h3><div class="inner-list"><div class="dv-row"><div style="min-width:0"><div class="t wrap">${linkify(r.text)}</div><div class="s">${esc(String(r.sent_at||"").slice(5,16).replace("T"," "))} 发到 Slack ${where}</div></div></div></div></div>`;
  return `<div class="d-sec" style="padding-top:14px"><h3>待发送群通知<span class="hint" style="margin:0 0 0 8px;font-weight:400">由 AI 起草，点击「发送」后将以你的身份发送至 Slack ${where}</span></h3>
    <textarea id="notice-${i.n}" data-draft="notice-${i.n}" rows="${fitRows(r.text)}" style="width:100%" aria-label="待发送群通知">${esc(r.text)}</textarea>
    <div class="acts" style="margin-top:6px"><button class="btn pri" onclick="sendNotice(${i.n})">发送</button><button class="btn" onclick="copyNotice(${i.n})">复制</button><button class="btn ghost" onclick="dropNotice(${i.n})">忽略</button></div></div>`;
}
function noticeText(n){ const el=$("#notice-"+n); return String(el?el.value:(byN(n).draft_notice||{}).text||"").trim(); }
async function sendNotice(n){
  const i=byN(n), text=noticeText(n); if(!text) return toast("通知内容不能为空");
  if(!LIVE) return toast("演示模式：不会实际发送");
  try{ await api("/api/notice/send",{rid:i.rid,text},40000); drafts.delete("notice-"+n); toast("群通知已发送"); }catch(e){ toast(e.message||"发送失败"); }
  load();
}
async function dropNotice(n){
  const i=byN(n);
  if(LIVE){ try{ await api("/api/notice/drop",{rid:i.rid}); }catch(e){ return toast(e.message||"操作失败"); } } else i.draft_notice=null;
  drafts.delete("notice-"+n); toast("已忽略该群通知"); LIVE?load():render();
}
function copyNotice(n){ navigator.clipboard?.writeText(noticeText(n)).then(()=>toast("已复制"),()=>toast("复制失败，请手动复制")); }
/* ---------- 交付：每一版的链接和说明都能改、能删，也能自己加一版 ---------- */
function mdLite(text){
  return String(text||"").split("\n").map(ln=>{
    const h=ln.match(/^#{1,6}\s+(.*)$/); if(h) return `<div class="md-h">${richText(h[1])}</div>`;
    const b=ln.match(/^\s*[-*]\s+(.*)$/); if(b) return `<div class="md-li">${richText(b[1])}</div>`;
    return ln.trim()?`<div>${richText(ln)}</div>`:"";
  }).join("");
}
function outlineCard(i){
  const w=i.work||{}; if(!w.outline) return "";
  const open=w.waiting_outline||S.outlineOpen===i.n;
  return `<div class="d-sec" style="padding-top:14px"><h3>${w.waiting_outline?"提纲（待确认）":"提纲"}${w.waiting_outline?"":`<button class="btn ghost" style="margin-left:auto;height:24px;padding:0 8px" onclick="S.outlineOpen=S.outlineOpen===${i.n}?null:${i.n};render()">${open?"收起":"展开"}</button>`}</h3>
    ${open?`<div class="outline-card md">${mdLite(w.outline)}</div>`:""}</div>`;
}
function dvOpen(n,v){ S.detailInfo={n,key:"versions"}; S.dvEdit={n,v}; render(); setTimeout(()=>$("#dv-url")?.focus(),30); }
function dvClose(){ const e=S.dvEdit; if(e){ drafts.delete(`dv-url-${e.n}-${e.v}`); drafts.delete(`dv-sum-${e.n}-${e.v}`); } S.dvEdit=null; render(); }
async function dvSend(n,body,done){
  if(LIVE){ try{ await api("/api/item/deliverable",{n,...body},40000); }catch(e){ return toast(e.confirmed?e.message:"保存失败，无法连接本地服务"); } }
  else{ const list=(D.deliverables[n] ||= []), i=byN(n);
    if(body.op==="add") list.push({v:Math.max(0,...list.map(x=>x.v))+1,at:TODAY.slice(5)+" "+clock(),summary:body.summary||"手动添加的交付",url:body.url});
    else if(body.op==="edit") Object.assign(list.find(x=>x.v===body.v)||{},body.url!==undefined?{url:body.url}:{},{summary:body.summary});
    else D.deliverables[n]=list.filter(x=>x.v!==body.v);
    i.url=(D.deliverables[n].at(-1)||{}).url||null; }
  dvClose(); toast(done); if(LIVE) load();
}
function dvSave(n,v){
  const url=String($("#dv-url")?.value||"").trim(), summary=String($("#dv-sum")?.value||"").trim();
  if(!/^https?:\/\/\S+$/.test(url)) { toast("请输入以 http 开头的有效链接"); return $("#dv-url")?.focus(); }
  return dvSend(n,v?{op:"edit",v,url,summary}:{op:"add",url,summary},v?"已更新":"已添加");
}
function dvRemove(n,v){ return dvSend(n,{op:"remove",v},"已删除"); }
/* ---------- 串起来的事：这件事前面接着哪件、后面还有哪件 ---------- */
function chainView(i,compact=false){   // compact: the 「＋」 in the detail head adds a link; no extra link here
  const tag=(n,dir)=>{ const x=byN(n); if(!x) return ""; const [e,l]=dir==="before"?[n,i.n]:[i.n,n];
    const ai=(i.ai_linked||[]).includes(n);  /* AI 加的关系：标出来，一键去掉 */
    return `<span class="chain-item${ai?" maybe":""}"><a href="#" onclick="openItem(${n});return false">#${n} ${esc(x.title)}</a><em>${esc(statusOf(x)[0])}${ai?" · AI 关联":""}</em>${ai?`<button class="btn link" title="移除 AI 自动关联" aria-label="移除与 #${n} 的关联" onclick="setLink(${e},${l},false)">移除</button>`:`<button class="x" title="解除关联" aria-label="解除与 #${n} 的关联" onclick="setLink(${e},${l},false)">×</button>`}</span>`; };
  const before=(i.before||[]).map(n=>tag(n,"before")).join(""), after=(i.after||[]).map(n=>tag(n,"after")).join("");
  const maybe=(i.related||[]).map(byN).filter(Boolean).filter(x=>!(i.before||[]).includes(x.n)&&!(i.after||[]).includes(x.n)&&!maybeOff(i.n,x.n));
  const picking=S.linking===i.n;
  const pick=picking?`<div class="inline chain-pick" onclick="event.stopPropagation()">${choiceField({id:"link-dir",label:"先后",rows:[["before","前置依赖（先做它）"],["after","后续事项（再做它）"]]})}
      <input id="link-pick" list="link-items" data-draft="link-pick-${i.n}" placeholder="输入事项编号或标题关键词" onkeydown="if(event.key==='Enter')pickLink(${i.n});if(event.key==='Escape'){S.linking=null;render()}">
      <datalist id="link-items">${D.items.filter(x=>x.n!==i.n&&!x.hidden).slice(0,200).map(x=>`<option value="#${x.n} ${esc(x.title)}">`).join("")}</datalist>
      <button class="btn pri" onclick="pickLink(${i.n})">关联</button><button class="btn ghost" onclick="S.linking=null;render()">取消</button></div>`:"";
  return `<div class="chain">
    ${before?`<div><span class="k">前置事项</span>${before}</div>`:""}${after?`<div><span class="k">后续事项</span>${after}</div>`:""}
    ${maybe.length&&!picking?`<div><span class="k">可能相关</span>${maybe.map(x=>`<span class="chain-item maybe"><a href="#" onclick="openItem(${x.n});return false">#${x.n} ${esc(x.title)}</a><button class="btn link" onclick="linkByAge(${i.n},${x.n})">关联</button><button class="chain-x" title="不相关，不再提示" aria-label="不再提示 #${x.n}" onclick="maybeHide(${i.n},${x.n})">×</button></span>`).join("")}</div>`:""}
    ${picking?pick:compact?"":`<div><a href="#" class="quiet-link" style="margin:0" onclick="S.linking=${i.n};render();setTimeout(()=>$('#link-pick')?.focus(),30);return false">${before||after?"继续关联":"关联其他事项"}</a></div>`}</div>`;
}
async function setLink(earlier,later,on){
  if(!LIVE){ const a=byN(earlier), b=byN(later); if(!a||!b) return;
    a.after=(a.after||[]).filter(n=>n!==later); b.before=(b.before||[]).filter(n=>n!==earlier);
    if(on){ a.after.push(later); b.before.push(earlier); } S.linking=null; render(); return; }
  try{ await api("/api/item/link",{earlier,later,on}); S.linking=null; toast(on?`已关联：#${earlier} → #${later}`:"已解除关联"); }
  catch(e){ toast(e.confirmed?e.message:"保存失败，无法连接本地服务"); }
  load();
}
function pickLink(n){
  const m=String($("#link-pick")?.value||"").match(/^#?(\d{1,5})/), other=m&&byN(+m[1]);
  if(!other||other.n===n){ toast("请从下拉列表中选择事项或输入编号"); return $("#link-pick")?.focus(); }
  drafts.delete("link-pick-"+n);
  return $("#link-dir").value==="before"?setLink(other.n,n,true):setLink(n,other.n,true);
}
/* a suggested pair: the one created first is the earlier step */
function linkByAge(n,other){ const a=byN(n), b=byN(other); return (a.created||"")<=(b.created||"")?setLink(n,other,true):setLink(other,n,true); }
function sendSay(){
  const box=$("#saybox"), t=box?box.value.trim():""; if(!t){ toast("请先输入要发送给 AI 的内容"); return box&&box.focus(); }
  if(LIVE) return submitCommand({kind:"say",n:S.item,text:t},[S.item]);
  const i=byN(S.item); apply(S.item, ["完成","待验收"].includes(i.status)?"revise":"add", t);
}
function sendNote(complete){
  const box=$("#saybox")||$("#xbbox"), t=box?box.value.trim():""; if(!t){ toast("请先输入备注内容"); return box&&box.focus(); }
  const n=S.item;
  if(LIVE) return submitCommand({kind:"note",n,text:t,complete:!!complete},[n]);
  say(n,"me","note",t); box.value=""; drafts.delete(box.dataset?.draft||"say-"+n);
  const i=byN(n); if(complete&&!["完成","取消"].includes(i.status)){ i.status="完成"; i.finished=TODAY; i.closed={by:"你",how:"标记完成",at:new Date().toISOString(),note:t}; }
  toast(complete?"备注已保存并标为完成（演示模式）":"备注已保存（演示模式）"); render();
}

export {
  chatDone, chatOnBtn, choiceChips, closeItem, dvRemove, handedChat, hiddenRelated, itemInfoModal,
  itemView, linkLabel, linkify, mdLite, openItem, planPending, replyState, sessionControl,
  sourceAttribution, viewPlan, xbAv, xbOnce,
};

// Entry points used by inline controls and the native window.
export const detailActions = {
  chatDone, closeItem, composer, continueChat, copyNotice, copyReply, delegateTo, dropNotice,
  dropReply, dvClose, dvOpen, dvSave, editDesc, editReference, editTitle, handTo, linkByAge,
  maybeHide, openItem, pickLink, saveDesc, saveTitle, sendNote, sendNotice, sendReply, sendSay,
  setLink, setRoute, toggleChip, toggleItemInfo, viewPlan,
};
