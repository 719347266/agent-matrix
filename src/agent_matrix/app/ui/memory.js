import { choiceField } from "./choice.js";
import {
  $, D, LIVE, S, TODAY, api, drafts, esc, load, openConfirm, toast,
} from "./core.js";
import {
  linkify, mdLite,
} from "./detail.js";
import {
  render,
} from "./frame.js";
import {
  TERM, projectMemoryItems, noteLine, oneLine, richText,
} from "./items.js";
import {
  obRole,
} from "./onboarding.js";
import {
  handedSay, setRow, setSec, switchCtl, wxOn,
} from "./settings.js";

/* 记忆 is how the system works: the owner's standing rules, read by every AI before any work. What a meeting left
   open or decided is a matter like any other, and lives with the items (事项 → 在等的 / 会上的结论). */
/* ---------- 记忆：AI 做事前会读的东西，分三类（和后台 memories.py 一致）：
   关于人（关于你、身边的人）/ 关于做法（经验、我的交付物）/ 关于事情（项目与版本；在等的、会上没定的跟着事项走）。
   大部分由 AI 自己记、自己更新（最近记下的，可以撤销）；不用你确认，你改过的 AI 不会覆盖。 ---------- */
const MEM_GROUPS=[["关于人",[["about","关于你"],["people","身边的人"]]],
                  ["关于做法",[["lib","经验"],["spec","记忆模板"]]],
                  ["关于事情",[["proj","项目与版本"]]]];
const MEM_TABS=MEM_GROUPS.flatMap(([,tabs])=>tabs);
function contextMemory(tab){
  if(!["people","proj"].includes(tab)||!Object.values(D.settings?.context_sources||{}).some(x=>x.connected)) return "";
  const t=tab==="people"?"people":"matters", data=S.ctxData, visible=data?.tab===t&&data.owner===S._authUser;
  const btn=(offset,label)=>`<button class="btn" onclick="loadContextMemory('${t}',${offset})">${label}</button>`;
  let rows="";
  if(visible){
    rows=data.rows.map(r=>setRow(esc(r.name),esc(r.source),"",`<div class="prof-text">${esc(r.text||"")}${r.related?.length?"<br>"+esc(r.related.join(" · ")):""}</div>`)).join("")||`<div class="empty">暂无资料</div>`;
    rows+=(data.offset?btn(Math.max(0,data.offset-30),"上一页"):"")+(data.more?btn(data.offset+30,"下一页"):"");
  }
  return setSec("source-memory","来源资料","",setRow("已接入的资料","",btn(0,visible?"刷新":"查看"))+rows);
}
async function loadContextMemory(tab,offset){
  const owner=S._authUser;
  try{
    const r=await api("/api/context",{op:"browse",tab,offset});
    if(owner!==S._authUser||S._locked) return;
    if(!r.ok) throw Error(r.reply);
    S.ctxData={tab,offset,owner,rows:r.rows,more:r.more};render();
  }catch(e){toast(e.message||"无法读取来源资料");}
}
function memPage(){
  const tab=MEM_TABS.some(([k])=>k===S.memTab)?S.memTab:"about";
  const [,tabs]=MEM_GROUPS.find(([,list])=>list.some(([k])=>k===tab));
  const body={about:aboutView,people:memPeopleView,lib:()=>libView()+effectView(),spec:specsView,proj:versionsView}[tab]();
  return (tab==="proj"?'<p class="hint">AI 做事前会参考这些项目资料，你可以随时修改。</p>':`<p class="hint">AI 执行任务前会自动读取以下记忆。日常由 AI 自动记录和更新，支持随时撤销或手动编辑；你手动修改的内容不会被 AI 覆盖。</p>`)
    +(tab==="proj"?"":roundBar()+conflictNotice()+updatesView())
    +`<div class="seg mem-tabs" role="tablist">${MEM_GROUPS.map(([label,list])=>{ const on=list===tabs, k=on?tab:list[0][0];
        return `<button class="${on?"on":""}" role="tab" aria-selected="${on}" onclick="S.memTab='${k}';render()">${label}</button>`; }).join("")}</div>`
    +(tabs.length>1?`<div class="seg mem-sub">${tabs.map(([k,l])=>`<button class="${tab===k?"on":""}" aria-pressed="${tab===k}" onclick="S.memTab='${k}';render()">${l}</button>`).join("")}</div>`:"")
    +`<div class="mem-body">${body||`<div class="list"><div class="empty">暂无内容</div></div>`}</div>`
    +contextMemory(tab)+(tab==="proj"?"":changedView());
}
/* 整理时段：复盘、学规矩、整理记忆每天集中做一轮（时间在「设置 → 运行时间」）；想马上看就「立即整理」 */
function roundBar(){
  const R=(D.memory||{}).round; if(!R||!R.time) return "";
  const busy=R.running||R.asked||S.tidyAsked, last=R.last?`上次 ${String(R.last).slice(5,16).replace("T"," ")}`:"还没整理过";
  return `<div class="spec-cat mem-round"><span class="hint" style="margin:0">${busy?"正在整理记忆，做完后小清会在对话里告诉你改了哪些":`${esc(R.text)}；${esc(last)}`}</span>${busy?"":`<button class="btn" onclick="tidyNow()">立即整理</button>`}</div>`;
}
async function tidyNow(){
  if(!LIVE) return toast("演示模式下暂不支持");
  S.tidyAsked=true; render();
  try{ await api("/api/memory/tidy",{}); toast("开始整理，做完后小清会在对话里告诉你改了哪些"); }catch(e){ toast(e.message||"没能开始整理"); }
  await load(); S.tidyAsked=false; render();
}
/* 待确认更新：修改或删除已有记录 */
function updatesView(){
  const U=(D.memory||{}).updates||[];
  if(!U.length) return "";
  return `<div class="sec-h">待确认更新<span class="n">${U.length}</span><span class="aside">以下变更将修改或删除已有记录，点击「采纳」后生效</span></div>
    <div class="list">${U.map(u=>noteLine(esc(u.label),TIDY_TAG[u.type]||"",u.content,esc(u.why)+(u.detail?`<details style="margin-top:6px"><summary>查看变更详情</summary><div class="prof-text">${esc(u.detail)}</div></details>`:""),
      `<button class="btn pri" onclick="memUpdate({use:${u.id}})">采纳</button><button class="btn ghost" onclick="memUpdate({drop:${u.id}})">忽略</button>`,u.old?`原内容：${u.old}`:"")).join("")}</div>`;
}
/* 近期自动记录：已自动生效，可随时撤销 */
function changedView(){
  const C=(D.memory||{}).changed||[]; if(!C.length) return "";
  const open=S.changedOpen, shown=open?C:C.slice(0,3);
  return `<div class="sec-h">近期自动记录<span class="n">${C.length}</span><span class="aside">已自动生效，如有误可撤销</span></div>
    <div class="list mem-chg-list">${shown.map(c=>`<div class="mem-chg ${c.status==="undone"?"undone":""}"><span class="pill ${TIDY_TAG[c.type]||""}">${esc(c.label)}</span>
      <div class="t"><div>${linkify(c.type==="profile"?String(c.content).replace(/^\s*\|\s*|\s*\|\s*$/g,"").replace(/\s*\|\s*/g," · "):c.content)}</div>${c.why?`<div class="s">${esc(c.why)}</div>`:""}</div><span class="at">${esc(c.at)}</span>
      ${c.status==="undone"?`<span class="hint" style="margin:0">已撤销</span>`:`<button class="btn ghost" onclick="memUndo(${c.id})">撤销</button>`}</div>`).join("")}</div>
    ${C.length>3?`<div style="margin:6px 2px 0"><a href="#" class="quiet-link" style="margin:0" onclick="S.changedOpen=!S.changedOpen;render();return false">${open?"收起":`查看全部 ${C.length} 条`}</a></div>`:""}`;
}
async function memUndo(id){
  if(!LIVE){ const c=((D.memory||{}).changed||[]).find(x=>x.id===id); if(c) c.status="undone"; toast("已撤销"); return render(); }
  try{ await api("/api/memory/undo",{id}); toast("已撤销，记忆已恢复原状"); }catch(e){ toast(e.message||"撤销失败"); }
  load();
}
async function memUpdate(body){
  const M=D.memory||{}, hit=u=>[body.use,body.drop].some(x=>x==="all"||x===u.id);
  if(!LIVE){ M.updates=(M.updates||[]).filter(u=>!hit(u)); toast(body.use?"已采纳":"已忽略"); return render(); }
  try{ const r=await api("/api/memory/updates",body,15000); toast(r.reply?`部分变更未生效：${r.reply}`:body.use?"已采纳，AI 执行任务前将自动参考":"已忽略，原记忆未变更"); }
  catch(e){ toast("保存失败，无法连接本地服务"); }
  load();
}
/* 关于你：按 Markdown 排好（标题、列表、表格），不是一堆 # 和 | */
function mdBlock(text){
  const lines=String(text||"").split("\n"), out=[]; let k=0;
  const cells=l=>l.trim().replace(/^\||\|$/g,"").split("|").map(c=>c.trim());
  while(k<lines.length){
    const l=lines[k];
    if(/^\s*\|.*\|\s*$/.test(l)&&k+1<lines.length&&/^\s*\|?\s*:?-{2,}/.test(lines[k+1])){
      const head=cells(l); k+=2; const rows=[];
      while(k<lines.length&&/^\s*\|.*\|\s*$/.test(lines[k])) rows.push(cells(lines[k++]));
      out.push(`<table class="md-table"><thead><tr>${head.map(c=>`<th>${richText(c)}</th>`).join("")}</tr></thead><tbody>${rows.map(r=>`<tr>${r.map(c=>`<td>${richText(c)}</td>`).join("")}</tr>`).join("")}</tbody></table>`);
      continue;
    }
    const h=l.match(/^(#{1,6})\s+(.*)$/); if(h){ out.push(`<div class="md-h h${h[1].length}">${richText(h[2])}</div>`); k++; continue; }
    const b=l.match(/^\s*[-*]\s+(.*)$/); if(b){ out.push(`<div class="md-li">${richText(b[1])}</div>`); k++; continue; }
    if(l.trim()) out.push(`<p>${richText(l)}</p>`);
    k++;
  }
  return out.join("");
}
function aboutView(){
  const P=(D.memory||{}).profile||{}, editing=S.profEdit||(!P.text&&!P.draft);
  const head=`<div class="mem-h"><span class="hint" style="margin:0">${P.at?`${esc(P.at)} 更新`:"关于你的工作档案"}</span>${P.text&&!editing?`<button class="btn" onclick="S.profEdit=true;render()">编辑</button>`:""}</div>`;
  const body=!editing&&!P.text?"":editing?`<div class="list" style="padding:12px 14px"><textarea id="prof" data-draft="prof" rows="14" style="width:100%" placeholder="${esc(PROFILE_HINT)}">${esc(P.text||"")}</textarea>
      <div class="acts" style="margin-top:8px;justify-content:flex-end">${P.text?`<button class="btn" onclick="S.profEdit=false;render()">取消</button>`:""}<button class="btn pri" onclick="saveProfile()">保存</button></div></div>`
    :`<div class="list mem-doc">${mdBlock(P.text)}</div>`;
  return positionRow()+head+body+scanView(P)+aiSourcesView()+(P.text&&P.draft?`<details style="margin-top:10px"><summary>查看历史草稿</summary><div class="prof-text">${esc(P.draft.text)}</div></details>`:"");
}
/* 本机其他 AI 的资料：读了什么、多少、最近什么时候，每个来源都能单独关掉（aisources.overview） */
const AI_KINDS=[["memory","记忆"],["rules","规则"],["skill","技能"],["chat","对话"]];
function aiSourcesView(){
  const L=(D.settings||{}).aisources||[];
  if(!L.length) return "";
  const when=at=>{ const t=new Date(at); return isNaN(t)?"":`${t.getMonth()+1}-${t.getDate()} ${String(t.getHours()).padStart(2,"0")}:${String(t.getMinutes()).padStart(2,"0")}`; };
  const rows=L.map(x=>{
    const read=AI_KINDS.filter(([k])=>(x.counts||{})[k]).map(([k,l])=>`${l} ${x.counts[k]}`).join("、");
    const desc=!x.readable?"聊天和记忆存在云端，这台电脑上读不到":!x.allowed?"还没授权读取（在上方「检查更新」里勾选后才会读）"
      :x.off?"已关掉：不再读取，读过的内容已从本机删除":`读了：${read||"还没读到"}${x.last_sync?`　最近同步 ${when(x.last_sync)}`:"　等待第一次同步"}`;
    return setRow(esc(x.name)+(x.project?'<span class="pill" style="margin-left:6px">项目</span>':""),esc(desc),
      x.readable&&x.allowed?switchCtl(!x.off,`aiSourceOff(${esc(JSON.stringify(x.key))},${!x.off})`):"");
  }).join("");
  return setSec("aisources","本机其他 AI 的资料","小清只读这些 AI 留在本机的记忆、规则、技能和你在里面说过的话，用来照你的习惯做事。只在本机处理，不上传；关掉的来源会立刻从本机索引里删除。",rows);
}
async function aiSourceOff(key,off){
  try{ const r=await api("/api/aisources",{key,off}); toast(r.reply||"已保存"); }catch(e){ toast(e.message||"保存失败"); }
  load();
}
/* 核心职责：一句话描述，用于推荐技能和规划任务 */
function positionRow(){
  const P=(D.settings||{}).positioning||{};
  return `<div class="list" style="margin-bottom:12px">${setRow("核心职责",P.by==="AI"?"由小清根据历史文档推测，如有偏差可直接修改。":"小清会据此匹配技能并规划任务执行方式。",
    `<input id="pos-line" data-draft="pos:${esc(P.text||"")}" maxlength="60" style="width:340px;max-width:100%;height:36px;border-radius:10px" value="${esc(P.text||"")}" placeholder="例如：产品经理，负责会员体系与用户增长" onchange="savePosition(this.value)">`)}</div>`;
}
async function savePosition(text){ await obRole(text); toast("已保存"); render(); }
/* 身边的人：AI 人物画像 */
function memPeopleView(){
  const P=(D.people||[]).filter(p=>p.text||p.note);
  const rest=(D.people||[]).length-P.length;
  if(!P.length) return `<div class="list"><div class="empty">AI 空闲时会自动为高频联系人生成画像，生成后可在此或「事项 → 按联系人」中查看。</div></div>`;
  return `<div class="list">${P.map(p=>`<button class="cell mem-person" onclick="S.view='all';openPerson(${esc(JSON.stringify(p.name))})"><span class="pill ${p.kind==="客户"?"amber":""}">${esc(p.kind)}</span><span class="lab">${esc(p.name)}</span><span class="val">${esc(oneLine(p))}</span><span class="chev">›</span></button>`).join("")}</div>
    ${rest>0?`<p class="hint" style="margin:8px 2px 0">另有 ${rest} 位联系人互动记录较少，积累后将自动生成画像。</p>`:""}`;
}
/* 交付规范：各类交付物的撰写规范与成熟度 */
const SPEC_TONE={"还没有":"","未建立":"","草稿":"violet","试用中":"blue","稳定":"green","待复核":"amber"};
function specsView(){
  const L=((D.settings||{}).specs)||[]; if(!L.length) return "";
  const ed=S.specEdit;
  const card=s=>{
    const stat=s.state==="none"?"首次执行该类任务时，AI 将通过调研生成规范草稿":`近 ${s.recent} 次一次通过 ${s.passed} 次 · 累计使用 ${s.uses} 次${s.reviewed?` · ${esc(String(s.reviewed).slice(5,10))} 复核`:""}${s.why?` · ${esc(s.why)}`:""}`;
    const prop=s.proposal?`<div class="dv-confirm" style="margin-top:8px"><b>有待确认的规范修订</b><details><summary>查看修订全文</summary><div class="prof-text">${esc(s.proposal)}</div></details>
        <div class="acts" style="margin-top:6px"><button class="btn pri" onclick="specProposal('${s.kind}','accept')">采纳</button><button class="btn ghost" onclick="specProposal('${s.kind}','drop')">忽略</button></div></div>`:"";
    const body=ed===s.kind?`<textarea id="spectext" data-draft="spec:${esc(s.kind)}:${(s.text||"").length}" rows="14" style="width:100%">${esc(s.text||"## 结构\n\n## 写法\n\n## 要求\n\n## 检查清单\n\n## 范例\n")}</textarea><div class="acts" style="margin-top:6px;justify-content:flex-end"><button class="btn" onclick="S.specEdit=null;render()">取消</button><button class="btn pri" onclick="specSave('${s.kind}')">保存</button></div>`
      :s.text?`<details><summary>查看规范</summary><div class="md" style="margin-top:6px">${mdLite(s.text)}</div></details>`:"";
    const from={history:"整理自历史文档",habits:"从你自己写的东西里提炼",AI:"执行过程沉淀","本人":"你改过"}[s.by]||"";
    const t=s.template;   // a memory template: where each sentence came from, and every change with its 撤销
    const K=esc(JSON.stringify(s.kind));   // two things the owner said that disagree and could not be settled: theirs to decide, here
    const cf=((t&&t.conflicts)||[]).map(c=>`<div class="dv-confirm spec-cf" style="margin-top:8px"><b>待你确认：「${esc(c.section)}」里这几句说法冲突</b>
        <div class="hint" style="margin:2px 0 6px">都是你说过的，分不出以哪句为准。定之前 AI 先照更贴那件事的一种做，并在交付里请你定。</div>
        ${c.lines.map((l,i)=>`<div style="display:flex;gap:8px;align-items:baseline;margin:3px 0"><span style="flex:1">「${esc(l)}」</span><button class="lnk" onclick="specChoose(${K},${esc(JSON.stringify(c.id))},${i})">以这句为准</button></div>`).join("")}
        <div class="acts" style="margin-top:6px"><button class="btn ghost" onclick="specChoose(${K},${esc(JSON.stringify(c.id))},'both')">不冲突，都留着</button></div></div>`).join("");
    const tpl=t?`<details class="spec-src"><summary>出处（${t.sources.length}）</summary><div class="prof-text">${t.sources.map(x=>`<div>${esc(x.id)} · ${x.url?`<a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.label)} ↗</a>`:esc(x.label)}${x.text?`<span class="hint" style="margin:0 0 0 6px">「${esc(x.text)}」</span>`:""}</div>`).join("")}</div></details>
      <details class="spec-hist"><summary>改动记录（第 ${t.version} 版）</summary><div class="prof-text">${t.history.map(h=>`<div class="spec-v"><b>第 ${h.v} 版</b> ${esc(h.at)} · ${esc(h.by||"")}：${esc(h.why||"")}${h.undone?'<span class="pill" style="margin-left:6px">已撤销</span>':h.undoes?"":`<button class="lnk" onclick="specUndo(${esc(JSON.stringify(s.kind))},${h.v})">撤销</button>`}
        ${h.changes.map(c=>`<div class="hint" style="margin:2px 0 0 12px">「${esc(c.section)}」${c.before?`原来「${esc(String(c.before).slice(0,80))}」→ `:"加了 "}${c.after?`「${esc(String(c.after).slice(0,80))}」`:"删去"}</div>`).join("")}</div>`).join("")}</div></details>`:"";
    const ex=(s.examples||[]).length?`<div class="spec-ex">${s.examples.map(x=>x.url?`<a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.title)} ↗</a>`:`<span>${esc(x.title)}</span>`).join("")}</div>`:"";
    const where=[s.where&&`存放于 ${esc(s.where)}`,s.audience&&`受众：${esc(s.audience)}`].filter(Boolean).join(" · ");
    const lab=s.label==="还没有"?"未建立":s.label;
    return `<div class="spec-card"><div class="spec-h"><b>${esc(s.kind)}</b><span class="pill ${SPEC_TONE[s.label]||""}">${esc(lab)}</span>${from?`<span class="hint" style="margin:0">${from}</span>`:""}<button class="btn ghost" style="margin-left:auto;height:24px;padding:0 8px" onclick="S.specEdit='${s.kind}';render()">${s.text?"编辑":"手动编写"}</button></div>
      <div class="hint" style="margin:4px 0 0">${stat}</div>${where?`<div class="hint" style="margin:2px 0 0">${where}</div>`:""}${ex}${prop}${cf}${body}${tpl}</div>`;
  };
  const done=L.filter(x=>x.state!=="none"||ed===x.kind), none=L.filter(x=>x.state==="none"&&ed!==x.kind);
  const C=(D.settings||{}).catalog||{}, running=C.tried&&(!C.at||C.tried>C.at)&&!(C.asked>C.tried), waiting=(S.catalogAsked||C.asked&&(!C.at||C.asked>C.at))&&!running;
  const cat=`<div class="spec-cat"><span class="hint" style="margin:0">${running?"正在从你自己写的东西里提炼…":waiting?"已加入队列，AI 空闲时将自动分析历史文档":C.at?`上次整理于 ${esc(String(C.at).slice(5,10))}，每周自动更新一次`:"AI 将从你自己写的文档、你的纠正和你与其他 AI 的对话里，提炼每类交付的记忆模板（每句写明出处）"}</span>${running||waiting?"":`<button class="btn" onclick="askCatalog()">${C.at?"重新整理":"立即整理"}</button>`}</div>`;
  return `<p class="hint" style="margin:0 2px 10px">每一类交付一份记忆模板：结构、必有内容、语气篇幅、依据怎么标、标题、读者、工具，每一句都写明从你哪份文档、哪次纠正、和别的 AI 说的哪句话来的。AI 照它写、小清照它审；你的每次反馈只改对应的那一句，这里能看到每一版、能撤销。</p>`+cat
    +(done.length?`<div class="spec-grid">${done.map(card).join("")}</div>`:"")
    +(none.length?`<div class="spec-none"><span class="hint" style="margin:0">尚未沉淀规范：</span>${none.map(x=>`<button class="chip" onclick="S.specEdit='${x.kind}';render()" title="手动编写规范">${esc(x.kind)}</button>`).join("")}</div>`:"");
}
async function askCatalog(){
  S.catalogAsked=true; render();   // the server's own time is what counts; until it answers, say it is on the way
  if(!LIVE) return;
  try{ await api("/api/spec",{catalog:true}); toast("已加入队列，AI 空闲时将分析历史文档"); }catch(e){ toast(e.message||"加入队列失败"); }
  await load(); S.catalogAsked=false; render();
}
async function specSave(kind){
  const text=$("#spectext")?.value||"";
  if(!LIVE){ S.specEdit=null; return toast("演示模式下暂不支持修改"); }
  try{ await api("/api/spec",{kind,text}); S.specEdit=null; toast(`「${kind}」规范已保存，后续同类任务将遵循此规范`); load(); }catch(e){ toast(e.message||"保存失败"); }
}
async function specChoose(kind,conflict,keep){
  if(!LIVE) return toast("演示模式下暂不支持修改");
  try{ const r=await api("/api/spec",{kind,conflict,keep}); toast(r.reply||"已保存"); load(); }catch(e){ toast(e.message||"保存失败"); }
}
/* 说法冲突、待本人确认：记忆页上提示一次（服务端记下已提示；这次打开期间留着，点「知道了」或「去看」收起；之后只留在那份模板的卡片里） */
function conflictNotice(){
  const N=S.cfNotice||(S.cfNotice={shown:{},list:[]});
  for(const s of ((D.settings||{}).specs)||[]){
    const fresh=((s.template||{}).conflicts||[]).filter(c=>!c.told&&!N.shown[s.kind+":"+c.id]);
    if(!fresh.length) continue;
    fresh.forEach(c=>{ N.shown[s.kind+":"+c.id]=1; N.list.push({kind:s.kind,id:c.id}); });
    if(LIVE) setTimeout(()=>api("/api/spec",{kind:s.kind,seen_conflicts:fresh.map(c=>c.id)}).catch(()=>{}),0);
  }
  if(!N.list.length) return "";
  const by={}; N.list.forEach(x=>by[x.kind]=(by[x.kind]||0)+1);
  return `<div class="dv-confirm" style="margin:0 0 12px"><b>你有 ${N.list.length} 处说法冲突，需要你定以哪句为准</b>
    <div class="hint" style="margin:2px 0 6px">${Object.entries(by).map(([k,n])=>`「${esc(k)}」${n} 处`).join("、")}：两句都是你说的，范围一样、分不出先后。定之前 AI 照更贴那件事的一种做，并在交付里请你定。</div>
    <div class="acts"><button class="btn pri" onclick="S.cfNotice.list=[];S.memTab='spec';render()">去看</button><button class="btn ghost" onclick="S.cfNotice.list=[];render()">知道了</button></div></div>`;
}
async function specUndo(kind,v){
  if(!LIVE) return toast("演示模式下暂不支持修改");
  try{ const r=await api("/api/spec",{kind,undo:v}); toast(r.reply||"已撤销"); load(); }catch(e){ toast(e.message||"撤销失败"); }
}
async function specProposal(kind,what){
  if(!LIVE) return toast("演示模式下暂不支持修改");
  try{ await api("/api/spec",{kind,proposal:what}); toast(what==="accept"?`已采纳「${kind}」的修订规范`:"已忽略该修订，保留原规范"); load(); }catch(e){ toast(e.message||"保存失败"); }
}
/* 经验库 */
const LIB_NEW="name：\ndescription：要……、……时打开。里面是……\n\n## 主题（一句能照做的话）\n做法……\n**Why:** 从哪件事、你哪句话来的\n**How to apply:** 什么情况下用、怎么用\n";
function libView(){
  const L=(D.memory||{}).library||[], bad=(D.memory||{}).library_problems||[], ed=S.libEdit;
  const editor=(i,text)=>`<div style="padding:12px 14px"><textarea id="libtext" data-draft="lib:${i}:${String(text||"").length}" rows="18" style="width:100%;font-family:var(--mono,monospace)">${esc(text)}</textarea>
      <div class="acts" style="margin-top:8px;justify-content:flex-end"><button class="btn" onclick="S.libEdit=undefined;render()">取消</button><button class="btn pri" onclick="libSave(${i})">保存</button></div></div>`;
  return `<div class="sec-h">经验库<span class="n">${L.length}</span>${verdictLine()}</div>
    <p class="hint">AI 做事时只取和这件事有关的几条经验。AI 记下的直接生效，不对可在下方撤销；你手动改的 AI 不会覆盖。</p>
    ${bad.length?`<div class="callout" style="margin:8px 0">${bad.map(esc).join("<br>")}（以下条目格式有误，AI 暂无法读取，修正后即可生效）</div>`:""}
    <div class="list">${L.map((e,i)=>ed===i?editor(i,e.raw):`<details style="padding:10px 14px"><summary><b>${esc(e.name)}</b> — ${esc(e.description)} <span class="rule-tag">${e.sections.length} 节</span></summary>
      <div class="prof-text" style="margin-top:8px">${esc(e.raw)}</div>
      <div class="acts" style="margin-top:8px;justify-content:flex-end"><button class="btn" onclick="S.libEdit=${i};render()">编辑</button><button class="btn ghost" style="color:var(--red)" onclick="libDelete(${i})">删除</button></div></details>`).join("")||'<div class="empty">暂无经验条目</div>'}
    ${ed===-1?editor(-1,LIB_NEW):`<div class="acts" style="padding:8px 14px;justify-content:flex-start"><button class="btn" onclick="S.libEdit=-1;render()">新建经验</button></div>`}</div>`;
}
async function libSave(i){
  const text=$("#libtext").value, L=(D.memory||{}).library||[];
  try{ await api("/api/memory/library",{text,old_name:i>=0?L[i].name:null},15000); S.libEdit=undefined; toast("已保存，AI 将按目录自动索引"); }
  catch(e){ return toast(e.confirmed?e.message:"保存失败，无法连接本地服务"); }
  load();
}
async function libDelete(i){
  const e=((D.memory||{}).library||[])[i]; if(!e||!(await openConfirm({title:`删除「${e.name}」`,body:"删除后无法恢复。",confirmText:"删除",danger:true}))) return;
  try{ await api("/api/memory/library",{delete:e.name}); toast("已删除"); }catch(err){ toast("删除失败，无法连接本地服务"); }
  load();
}
/* 记忆整理标签 */
const TIDY_TAG={memory:"brand",stale_moment:"amber",place_item:"blue",version_status:"green",profile:"violet"};
const PROFILE_HINT="简述你的背景信息，帮助 AI 产出更贴合预期的结果：\n岗位：例如 示例 App 产品经理，负责会员与增长\n业务背景：产品定位与核心用户\n协作同事：张三（设计）、李四（后端）\n交付偏好：使用飞书文档、结论先行、优先使用表格\n常用工具：需求池在飞书多维表格，代码托管于 GitHub xxx 仓库";
/* 扫描来源配置 */
const SCAN=[["feishu","飞书近 30 天","文档、群聊、会议与任务"],["wechat","微信近期聊天","仅扫描工作群与高频工作联系人"],["folders","桌面与文稿","近期本地文档，用于识别常用交付类型"]];
/* what is on this computer: the AI tools the owner uses and their projects (memory.found) */
async function loadFound(fresh){
  if(S.foundLoading) return; if(!LIVE){ S.found=S.found||D.found||{tools:[],projects:[]}; return; }
  S.foundLoading=true; try{ S.found=await api("/api/discover",{fresh:!!fresh},20000); }catch(e){ S.found=S.found||{tools:[],projects:[],error:true}; } S.foundLoading=false; render();
}
const RECENT_DAYS=90;
function foundDefaults(fixed){   // ticked to start with: every AI that left something readable, and projects worked on lately with AI
  const F=S.found||{}, cut=Date.now()/1000-RECENT_DAYS*86400;
  return [...fixed,...(F.tools||[]).filter(t=>t.readable).map(t=>t.key),...(F.projects||[]).filter(p=>p.via.length&&p.ts>cut).slice(0,10).map(p=>p.key)];
}
function pickList(sel,toggle,can){   // the same list in the guide and on the memory page
  const F=S.found, row=(k,name,note,on,ok=true)=>`<label class="scan-pick ${ok?"":"off"}"><input type="checkbox" ${on&&ok?"checked":""} ${ok?"":"disabled"} data-k="${esc(k)}" onchange="${toggle}(this.dataset.k)"><span><b>${esc(name)}</b>　${esc(note)}</span></label>`;
  const fixed=SCAN.filter(([k])=>can(k)).map(([k,l,d])=>row(k,l,d,sel.includes(k))).join("");
  if(!F) return fixed+`<p class="hint" style="margin:10px 2px 0">正在扫描本机已安装的 AI 工具与项目目录…</p>`;
  const tools=F.tools||[], ok=tools.filter(t=>t.readable), other=tools.filter(t=>!t.readable), P=F.projects||[], shown=S.pjMore?P:P.slice(0,6);
  const all=P.length&&P.every(p=>sel.includes(p.key));
  return fixed
    +`<div class="scan-h">已安装的 AI 工具<span>${ok.length?`共发现 ${tools.length} 个`:"本机未检测到"}</span></div>`
    +ok.map(t=>row(t.key,t.name,t.note,sel.includes(t.key))).join("")
    +(other.length?`<p class="hint scan-other">另检测到 ${other.map(t=>`${esc(t.name)}（${esc(t.cloud?"云端数据无法读取":"暂无本地记录")}）`).join("、")}</p>`:"")
    +(P.length?`<div class="scan-h">本地项目<span>共发现 ${P.length} 个　<a href="#" onclick="${toggle}('@projects',${all?0:1});return false">${all?"全不选":"全选"}</a></span></div>`
      +shown.map(p=>row(p.key,p.name,[p.code?"代码":"文件夹",p.via.length?p.via.join("、")+" 中使用":"",p.age].filter(Boolean).join(" · "),sel.includes(p.key))).join("")
      +(P.length>6?`<a href="#" class="scan-more" onclick="S.pjMore=!S.pjMore;render();return false">${S.pjMore?"收起":`展开其余 ${P.length-6} 个`}</a>`:""):"");
}
function pickToggle(list,k,all){
  if(k==="@projects"){ const P=((S.found||{}).projects||[]).map(p=>p.key); return all?[...new Set([...list,...P])]:list.filter(x=>!P.includes(x)); }
  return list.includes(k)?list.filter(x=>x!==k):[...list,k];
}
function scanReady(k){ const s=D.system||{}; return k==="feishu"?!!(s.record||{}).feishu_ready:k==="wechat"?wxOn(s):true; }
function scanView(P){
  const who=esc(((D.settings||{}).setup||{}).driver?.name||"你的 AI");
  if(P.draft&&!P.text) return `<div class="callout" style="margin-top:12px"><div class="what"><b>${esc(P.draft.by||"AI")} 已生成「关于你」画像草稿</b>　${esc(P.draft.at||"")}<div class="prof-text" style="margin-top:8px;max-height:320px;overflow:auto">${esc(P.draft.text)}</div></div>
    <div class="acts"><button class="btn pri" onclick="useDraft(true)">采纳此草稿</button><button class="btn" onclick="editDraft()">编辑后保存</button><button class="btn ghost" onclick="useDraft(false)">丢弃</button></div></div>`;
  if(P.scanning) return `<div class="callout" style="margin-top:12px"><div class="what"><b>${esc(P.scanning.by||"AI")} 正在生成画像</b>${P.scanning.step?`：${esc(P.scanning.step)}`:""}<br><span class="hint" style="margin:0">${P.text?"检测到变更时将列于记忆更新中。":"草稿生成后需你确认。"}</span></div></div>`;
  if(P.asked) return `<div class="callout" style="margin-top:12px"><div class="what">等待 ${who} 扫描以下来源：${esc((P.asked.labels||(P.asked.sources||[]).map(k=>(SCAN.find(x=>x[0]===k)||[])[1]||k)).join("、"))}</div><div class="acts"><button class="btn ghost" onclick="askScan([])">取消扫描</button></div></div>`;
  if(!S.scanPick) return `<div class="acts" style="margin-top:10px;justify-content:flex-end"><button class="btn" onclick="openScanPick()">${P.text?"检查更新":"让 AI 生成画像"}</button></div>`;
  return `<div class="list" style="margin-top:12px;padding:12px 14px"><div class="k" style="font-weight:600">选择扫描范围</div>
    <p class="hint" style="margin:4px 0 10px">${who} ${P.text?"仅核对所选来源，新发现将自动记录在「近期自动记录」中，可随时撤销。":"将基于所选来源整理画像草稿供你确认。"}仅提取摘要，不保存聊天与文档原文。</p>
    ${pickList(S.scanPick,"scanToggle",scanReady)}
    <div class="acts" style="margin-top:10px;justify-content:flex-end"><button class="btn" onclick="S.scanPick=null;render()">取消</button><button class="btn pri" ${S.scanPick.length?"":"disabled"} onclick="askScan(S.scanPick)">授权并开始扫描</button></div></div>`;
}
function scanToggle(k,all){ S.scanPick=pickToggle(S.scanPick,k,all); render(); }
async function openScanPick(){ S.scanPick=SCAN.filter(x=>scanReady(x[0])).map(x=>x[0]); render(); await loadFound(); S.scanPick=[...new Set([...S.scanPick,...foundDefaults([])])]; render(); }
async function askScan(list){
  if(!LIVE) return toast("演示模式下暂不支持扫描");
  try{ const r=await api("/api/profile",{scan:list},15000); S.scanPick=null;
    if(!list.length) toast("已取消扫描");
    else handedSay(r,D.memory?.profile?.text?"有新变化将自动记录在「近期自动记录」中":"草稿生成后将显示在此处");
    await load(); }
  catch(e){ toast(e.message||"提交失败，无法连接本地服务"); }
}
async function useDraft(use){
  try{ const r=await api("/api/profile",{draft:use},15000); (D.memory ||= {}).profile=r.profile; toast(use?"已采纳，AI 执行任务前将自动参考":"已丢弃草稿"); await load(); }
  catch(e){ toast("保存失败，无法连接本地服务"); }
}
function editDraft(){ const P=(D.memory||{}).profile||{}; drafts.set("prof",P.draft.text); S.profEdit=true; render(); setTimeout(()=>$("#prof")?.focus(),30); }
async function saveProfile(){
  const text=String($("#prof")?.value||"").trim();
  if(!LIVE){ (D.memory ||= {}).profile={text,at:"刚刚"}; S.profEdit=false; drafts.delete("prof"); return render(); }
  try{ const had=D.memory?.profile?.draft&&!D.memory.profile.text, r=await api("/api/profile",{text},15000);
    if(had) await api("/api/profile",{draft:false},15000);   // the AI's draft went into what was just saved
    (D.memory ||= {}).profile=r.profile; S.profEdit=false; drafts.delete("prof"); toast("已保存，AI 执行任务前将自动参考"); await load(); }
  catch(e){ toast("保存失败，无法连接本地服务"); }
}
/* 检索增强（可选）：接入腾讯混元 Hy Memory 语义检索 */
function boostSection(st){
  const b=st.memory_boost||{}, f=S.boost||null, P=b.presets||{}, stt=b.status||{};
  const on=b.enabled, state=!b.installed?`<span class="eng-state bad">当前版本未内置</span>`:b.ready?`<span class="eng-state ok">运行中</span>`:on?`<span class="eng-state bad">配置不完整</span>`:`<span class="eng-state">已关闭</span>`;
  const head=setRow("检索增强",`接入腾讯混元 Hy Memory 语义检索：AI 执行前按语义召回历史会议、交付与评审记录。核心记忆（关于你、交付规范、经验库）仅保存在小清本地，不会外传。需配置自有模型 API，费用由对应服务商计费；关闭时小清内置记忆照常运行。${b.ready?`<br>已写入 ${stt.written||0} 条，排队 ${stt.waiting||0} 条${stt.stuck?`，${stt.stuck} 条写入失败`:""}${stt.error?`<br><span style="color:var(--red)">最近错误：${esc(stt.error)}</span>`:""}`:""}`,
    `${state}${switchCtl(!!on,`boostSave({enabled:${!on}})`)}`);
  if(!on) return setSec("boost","","",head);
  const v=f||{base_url:b.base_url||"",llm:b.llm||"",embed:b.embed||"",embed_base_url:b.embed_base_url||"",dims:b.dims||1024};
  const chips=Object.entries(P).map(([k,p])=>`<button class="chip ${v.preset===k?"on":""}" onclick="boostPreset('${k}')">${esc(p.name)}</button>`).join("")+`<button class="chip ${v.preset==="custom"?"on":""}" onclick="boostPreset('custom')">其他</button>`;
  const pk=v.preset&&P[v.preset], inp=(id,val,ph,type="text")=>`<input id="${id}" data-draft="boost-${id}:${esc(val||"")}" type="${type}" value="${esc(val||"")}" placeholder="${esc(ph)}" autocomplete="off" style="width:100%;height:30px;padding:3px 8px;margin-top:4px">`;
  const form=`<div class="boost-form">
      <div class="d">选择任一兼容 OpenAI 接口的服务商并填写 API Key。推荐使用硅基流动或阿里云百炼，单一 Key 即可同时支持对话与向量模型。${pk&&pk.key_url?` <a href="${esc(pk.key_url)}" target="_blank" rel="noopener">前往 ${esc(pk.name)} 获取 Key ↗</a>`:""}</div>
      <div class="chips" style="margin:8px 0">${chips}</div>
      <label class="d">接口地址${inp("bz-base",v.base_url,"https://…/v1")}</label>
      <label class="d">API Key${inp("bz-key","",b.has_key?"已配置（如需更换请粘贴新 Key）":"sk-…","password")}</label>
      <label class="d">大模型${inp("bz-llm",v.llm,"例如：deepseek-chat、qwen-plus")}</label>
      <label class="d">向量模型${inp("bz-embed",v.embed,"例如：text-embedding-v3、BAAI/bge-m3")}</label>
      <details ${v.preset==="deepseek"||v.embed_base_url?"open":""}><summary class="d" style="cursor:pointer">独立配置向量模型（当主服务商无向量模型时使用）</summary>
        <label class="d">向量接口地址${inp("bz-ebase",v.embed_base_url,"留空则复用上方接口地址")}</label>
        <label class="d">向量 API Key${inp("bz-ekey","",b.has_embed_key?"已配置":"留空则复用上方 API Key","password")}</label>
        <label class="d">向量维度${inp("bz-dims",v.dims,"1024")}</label></details>
      <div class="acts" style="justify-content:flex-end;margin-top:8px">${S.boostTest?`<span class="hint" style="margin:0 auto 0 0;${S.boostTest.ok?"":"color:var(--red)"}">${S.boostTest.busy?"测试中…":S.boostTest.ok?"连接正常，读写检索测试通过":esc(S.boostTest.error||"连接失败")}</span>`:""}
        <button class="btn" onclick="boostTest()">测试连接</button><button class="btn pri" onclick="boostSave()">保存</button></div></div>`;
  return setSec("boost","","",head+setRow("","","",form));
}
function boostPreset(k){
  const b=(D.settings||{}).memory_boost||{}, p=(b.presets||{})[k]||{}, cur=boostForm();
  S.boost={...cur,preset:k,...(k==="custom"?{}:{base_url:p.base_url,llm:p.llm,embed:p.embed||"",dims:p.dims,embed_base_url:k==="deepseek"?cur.embed_base_url:""})}; render();
}
function boostForm(){ const g=id=>($(id)||{}).value; return {preset:(S.boost||{}).preset,base_url:g("#bz-base")??"",llm:g("#bz-llm")??"",embed:g("#bz-embed")??"",embed_base_url:g("#bz-ebase")??"",dims:Number(g("#bz-dims"))||1024,key:g("#bz-key")||"",embed_key:g("#bz-ekey")||""}; }
async function boostSave(only){
  if(!LIVE) return toast("演示模式下暂不支持保存");
  const body=only||(()=>{ const f=boostForm(); return {enabled:true,base_url:f.base_url,llm:f.llm,embed:f.embed,embed_base_url:f.embed_base_url,dims:f.dims,key:f.key,embed_key:f.embed_key}; })();
  try{ const r=await api("/api/hymem",{save:body},20000); if(!only) S.boost=null;
    toast(body.enabled===false?"检索增强已关闭，内置记忆照常运行":r.ready?(r.queued?`已启用，正在同步已有 ${r.queued} 条记忆`:"已保存"):"已保存，但配置尚未完整"); await load(); }
  catch(e){ toast("保存失败，无法连接本地服务"); }
}
async function boostTest(){
  if(!LIVE) return toast("演示模式下暂不支持测试");
  await boostSave(); S.boostTest={busy:true}; render();
  try{ S.boostTest=await api("/api/hymem",{test:true},120000); }catch(e){ S.boostTest={ok:false,error:"测试未完成，无法连接本地服务"}; }
  render();
}
/* 评审统计 */
function verdictLine(){ const v=(D.memory||{}).verdicts||{}, n=(v["通过"]||0)+(v["退回"]||0)+(v["要改"]||0);
  return n?`<span class="hint" style="margin:0 0 0 auto;font-weight:400">近 30 天评审：通过 ${v["通过"]||0} · 退回 ${v["退回"]||0} · 要改 ${v["要改"]||0}</span>`:""; }
/* 效果统计 */
function effectView(){
  const E=(D.memory||{}).effect||{}, head=`<div class="sec-h">效果</div>`;
  if(!E.has) return head+`<div class="list"><div class="empty">完成几次交付验收后，此处将展示 AI 交付表现</div></div>`;
  const pct=v=>v==null?"—":v+"%", r=E.recent||{}, b=E.before||{}, W=E.weeks||[];
  const big=`<div style="font-size:20px;font-weight:650;line-height:1.35">最近 4 周一次通过率 ${pct(r.rate)}<span style="font-size:14px;font-weight:400;color:var(--ink3)">（前 4 周 ${b.rate==null?"无验收记录":b.rate+"%"}）</span></div>`;
  const bw=28, gap=12, H=60, chart=`<svg viewBox="0 0 ${W.length*(bw+gap)} ${H+30}" style="display:block;width:100%;max-width:${W.length*(bw+gap)*1.4}px;height:auto;margin:10px 0 4px" role="img" aria-label="最近 8 周每周一次通过率">${W.map((w,i)=>{
      const x=i*(bw+gap)+gap/2, h=w.rate==null?0:Math.max(2,w.rate*H/100);
      return `<g><title>${esc(w.start)} 当周：${w.total?`验收 ${w.total} 项，一次通过 ${w.first} 项`:"无验收记录"}</title>`
        +(w.rate==null?`<rect x="${x}" y="${H-1}" width="${bw}" height="1" fill="var(--line)"/>`:`<rect x="${x}" y="${H-h}" width="${bw}" height="${h}" rx="3" fill="var(--brand)" opacity="${i>=W.length-4?1:.45}"/><text x="${x+bw/2}" y="${H-h-4}" text-anchor="middle" font-size="10" fill="var(--ink2)">${w.rate}%</text>`)
        +`<text x="${x+bw/2}" y="${H+14}" text-anchor="middle" font-size="9.5" fill="var(--ink3)">${esc(w.start)}</text></g>`; }).join("")}</svg>`;
  const facts=[E.rounds!=null?`通过前平均修改 ${E.rounds} 轮`:"",`${TERM.status.reply} ${E.blocked||0} 次`,`失败 ${E.failed||0} 次`].filter(Boolean).join(" · ");
  const table=(title,G)=>G&&G.length?`<div style="min-width:0"><div class="k" style="font-weight:600;font-size:13.5px;margin:12px 0 4px">${title}</div><table style="width:100%;border-collapse:collapse;table-layout:fixed;font-size:13.5px">${G.slice(0,6).map(g=>`<tr style="border-top:1px solid var(--line2)"><td style="padding:4px 0;overflow-wrap:anywhere">${esc(g.name)}</td><td style="width:4.5em;color:var(--ink3);text-align:right">${g.total} 项</td><td style="width:6.5em;text-align:right">${g.few?`<span class="rule-tag" style="margin:0">样本不足</span>`:pct(g.rate)}</td></tr>`).join("")}</table></div>`:"";
  const R=(E.reasons||[]).slice(0,3), why=R.length?`<div class="k" style="font-weight:600;font-size:13.5px;margin:12px 0 4px">退回与修改的主要原因</div>${R.map((x,i)=>`<div style="font-size:13.5px;padding:2px 0;overflow-wrap:anywhere">${i+1}. ${esc(x.kind)} <span style="color:var(--ink3)">${x.count} 次${x.example?`，例如「${esc(x.example)}」`:""}</span></div>`).join("")}`:"";
  return head+`<div class="list" style="padding:12px 14px;min-width:0">${big}${chart}<div class="hint" style="margin:0">近 8 周 · ${facts}</div>${table("按交付类型",E.by_type)}${table("按 AI",E.by_ai)}${why}</div>`;
}
/* 项目与版本 */
const PHASES=[["planned","规划中"],["next","下一版"],["current","进行中"],["review","已提审"],["done","已结束"]];
const PROJECT_FIELDS=[["summary","项目简介"],["decisions","已定的事"],["resources","资料入口"]];
function projectEditor(edit){
  const field=(label,key,text,lines)=>`<label>${label}<textarea rows="${lines}" aria-label="${label}" oninput="S.projectMemoryEdit.value.${key}=this.value">${esc(text||"")}</textarea></label>`;
  const versions=edit.value.versions.map((v,i)=>{
    const ref=`S.projectMemoryEdit.value.versions[${i}]`, input=(key,label)=>`<input aria-label="${label}" placeholder="${label}" value="${esc(v[key]||"")}" oninput="${ref}.${key}=this.value">`;
    return `<div class="pm-edit-version">${input("name","版本号")}${choiceField({label:"阶段",rows:PHASES,value:v.status,change:ref+".status=this.value"})}${input("period","关键时间")}${input("note","版本范围")}</div>`;
  }).join("");
  return `<form class="pm-editor" onsubmit="event.preventDefault();saveProjectMemory()"><fieldset ${edit.busy?"disabled":""}>${PROJECT_FIELDS.map(([k,l])=>field(l,k,edit.value[k],k==="summary"?2:3)).join("")}<div class="pm-label">版本</div>${versions}<button type="button" class="btn ghost" onclick="addMemoryVersion()">添加版本</button><p class="pm-error" role="alert">${esc(edit.error||"")}</p><div class="acts"><button type="button" class="btn" onclick="S.projectMemoryEdit=null;render()">取消</button><button class="btn pri" type="submit">${edit.busy?"正在保存…":"保存"}</button></div></fieldset></form>`;
}
function editProjectMemory(id){
  const card=D.memory?.project_cards?.find(p=>p.id===id);
  if(!card)return;
  S.projectMemoryEdit={owner:S._authUser,base:card,value:JSON.parse(JSON.stringify(card))};render();
  document.querySelector(".pm-editor textarea")?.focus();
}
function addMemoryVersion(){
  S.projectMemoryEdit.value.versions.push({id:null,name:"",status:"planned",period:"",note:""});render();
  document.querySelectorAll(".pm-edit-version input[aria-label=版本号]").item(S.projectMemoryEdit.value.versions.length-1)?.focus();
}
async function saveProjectMemory(){
  const e=S.projectMemoryEdit;
  if(!e||e.busy||e.owner!==S._authUser)return;
  const fields=Object.fromEntries(PROJECT_FIELDS.filter(([k])=>e.base[k]!==e.value[k]).map(([k])=>[k,e.value[k]]));
  const versions=e.value.versions.filter(v=>!v.id||["name","status","period","note"].some(k=>v[k]!==e.base.versions.find(old=>old.id===v.id)?.[k]));
  e.busy=true;e.error="";render();
  try{
    const result=await api("/api/organize",{project_memory:e.base.id,revision:e.base.revision,fields,versions});
    if(S.projectMemoryEdit!==e||e.owner!==S._authUser)return;
    if(!result.card)throw Error("未能确认保存，请重试。");
    D.memory.project_cards=D.memory.project_cards.map(p=>p.id===result.card.id?result.card:p);
    S.projectMemoryEdit=null;render();toast("项目资料已保存");await load();
  }catch(err){if(S.projectMemoryEdit===e){e.busy=false;e.error=err.message||"保存失败，请重试。";render();}}
}
function pmSection(title,text,limit){
  const lines=(text||"").split("\n").filter(Boolean);
  if(!lines.length)return "";
  const content=rows=>rows.map(x=>`<div>${richText(x)}</div>`).join("");
  return `<section class="pm-section"><h4>${title}</h4>${content(lines.slice(0,limit))}${lines.length>limit?`<details><summary><span class="fold-more">还有 ${lines.length-limit} 条</span><span class="fold-less">收起其余 ${lines.length-limit} 条</span></summary>${content(lines.slice(limit))}</details>`:""}</section>`;
}
/* 各 AI 在这个项目里记的：存在各自的地方，在这里看、在原处改（Claude 直接改、可撤销；Cindy 排进整理时段交给她；项目里的规则文件只看） */
function nativeView(c){
  const L=c.native||[];
  if(!L.length) return "";
  const ed=S.nativeEdit;
  const row=(m,i)=>{
    const editing=ed&&ed.project===c.id&&ed.path===m.path;
    const act=m.how==="read"?`<span class="hint">本人的项目文件，只看</span>`
      :`<button class="lnk" onclick="nativeEditStart(${c.id},${i})">${m.how==="tell"?"让 Cindy 改":"改"}</button>${m.undo?` <button class="lnk" onclick="nativeUndo(${c.id},${esc(JSON.stringify(m.path))})">撤销上次修改</button>`:""}`;
    const head=`<b>${esc(m.ai)}</b> · ${esc(m.name)}${m.description?`<span class="hint"> — ${esc(m.description)}</span>`:""}`;
    if(editing) return `<div class="pm-native">${head}<textarea id="nativetext" rows="6" aria-label="改成" oninput="S.nativeEdit.text=this.value">${esc(ed.text)}</textarea><p class="hint">${m.how==="tell"?"会排进「待写回 Cindy」，每天整理时段等她这段对话空闲时交给她改。":"直接改在 Claude 这个项目的记忆文件里，改错了可以撤销。"}</p><div class="acts"><button class="btn" onclick="S.nativeEdit=null;render()">取消</button><button class="btn pri" onclick="nativeSave()">${m.how==="tell"?"交给 Cindy":"保存"}</button></div></div>`;
    return `<details class="pm-native"><summary>${head}</summary><div class="prof-text">${esc(m.text)}${m.full?"":"…"}</div><div>${act}</div></details>`;
  };
  const shown=L.slice(0,5).map(row).join(""), rest=L.slice(5).map((m,i)=>row(m,i+5)).join("");
  return `<section class="pm-section"><h4>各 AI 在这个项目里记的（${L.length} 条，存在各自的地方）</h4>${shown}${rest?`<details><summary><span class="fold-more">还有 ${L.length-5} 条</span><span class="fold-less">收起其余 ${L.length-5} 条</span></summary>${rest}</details>`:""}</section>`;
}
async function nativeEditStart(id,i){
  const m=(D.memory?.project_cards?.find(p=>p.id===id)?.native||[])[i];
  if(!m) return;
  let text=m.text;
  if(!m.full&&LIVE){ try{ text=(await api("/api/native-memory",{project:id,path:m.path,read:true})).text; }catch(e){ return toast(e.message||"读不到这条记忆"); } }
  S.nativeEdit={project:id,path:m.path,text};render();
  setTimeout(()=>$("#nativetext")?.focus(),30);
}
async function nativeSave(){
  const e=S.nativeEdit;
  if(!e) return;
  if(!LIVE) return toast("演示模式下暂不支持修改");
  try{ const r=await api("/api/native-memory",{project:e.project,path:e.path,text:e.text}); S.nativeEdit=null; toast(r.reply||"已保存"); load(); }
  catch(err){ toast(err.message||"保存失败"); }
}
async function nativeUndo(id,path){
  if(!LIVE) return toast("演示模式下暂不支持修改");
  try{ const r=await api("/api/native-memory",{project:id,path,undo:true}); toast(r.reply||"已撤销"); load(); }
  catch(err){ toast(err.message||"撤销失败"); }
}
function versionsView(){
  const M=D.memory||{}, cards=M.project_cards||[], O=M.organize||{};
  const status=O.doing?"正在整理项目资料…":O.asked?"等待整理项目资料":"";
  const tool=status?`<span class="hint" role="status">${status}</span>${O.asked&&!O.doing?'<button class="btn ghost" onclick="organize({cancel:true})">取消整理</button>':""}`:`<button class="btn ghost" onclick="organize({ask:true})">${cards.length?"重新整理":"整理项目与版本"}</button>`;
  const card=c=>{
    const edit=S.projectMemoryEdit, editing=edit?.base.id===c.id&&edit.owner===S._authUser;
    const count=projectMemoryItems(c.id).length, old=c.versions.filter(v=>v.status==="done"), active=c.versions.filter(v=>v.status!=="done");
    const version=v=>`<div class="pm-version"><strong>${esc(v.name)}</strong><span class="pm-stage">${esc(v.stage)}</span><time>${esc(v.period)}</time><span>${esc(v.note)}</span></div>`;
    return `<article class="project-memory"><header><h3>${esc(c.name)}</h3>${editing?"":`<button class="btn ghost" onclick="editProjectMemory(${c.id})" aria-label="编辑${esc(c.name)}资料">编辑</button>`}</header>${editing?projectEditor(edit):`<p class="pm-summary">${esc(c.summary||"尚未填写项目简介")}</p>${active.length?`<section><h4>当前版本</h4>${active.map(version).join("")}</section>`:""}${old.length?`<details class="pm-history" ${S.pmHistory?.[c.id]?"open":""} ontoggle="(S.pmHistory||={})[${c.id}]=this.open"><summary><span class="fold-more">展开历史版本</span><span class="fold-less">收起历史版本</span>（${old.length}）</summary>${old.map(version).join("")}</details>`:""}${pmSection("已定的事",c.decisions,2)}${pmSection("资料入口",c.resources,3)}${nativeView(c)}<button class="pm-count" onclick="openMemoryItems(${c.id})">相关事项 · ${count} 件未结束 <span aria-hidden="true">→</span></button>`}</article>`;
  };
  return cards.map(card).join("")+`<div class="pm-tools">${tool}</div>`;
}
async function organize(body){
  if(!LIVE) return toast("演示模式下暂不支持整理");
  try{ const r=await api("/api/organize",body,15000);
    if(body.ask) handedSay(r,"整理完成后将展示在此处");
    await load(); }
  catch(e){ toast(e.message||"操作失败，无法连接本地服务"); }
}
/* 待后续确认 */
function laterList(){
  const M=D.memory||{}, W=M.waiting||[], O=(M.recent||[]).filter(m=>m.label==="还没定");
  const rows=W.map(m=>noteLine("等待条件","amber",m.text,
      `等待：${esc(m.wait_for||"")}${m.due?`，${esc(m.due.slice(5))} 到期`:""}　${esc(m.source)} ${esc(m.at)}${m.status==="alerted"?"　已提醒":""}`,
      `<button class="btn" onclick="ruleOp({waiting_done:${m.id}})">标为已定</button>`,m.quote)).join("")
    +O.map(m=>noteLine("待定","violet",m.text,`${esc(m.source)}　${esc(m.at)}`,"")).join("");
  return `<div class="list">${rows||'<div class="empty">暂无待后续确认的事项</div>'}</div>`;
}
async function ruleOp(body){ try{ await api("/api/rules",body); toast("已保存"); }catch(e){ toast("保存失败"); } load(); }

export {
  SCAN, boostSection, foundDefaults, laterList, memPage, scanReady,
};

// Entry points used by inline controls and the native window.
export const memoryActions = {
  aiSourceOff, nativeEditStart, nativeSave, nativeUndo, specUndo, specChoose,
  loadContextMemory, editProjectMemory, addMemoryVersion, saveProjectMemory,
  askCatalog, askScan, boostPreset, boostSave, boostTest, editDraft, libDelete, libSave, memUndo,
  memUpdate, openScanPick, organize, ruleOp, savePosition, saveProfile, scanToggle, specProposal,
  specSave, tidyNow, useDraft,
};
