// Run with: node tests/test_client.cjs (no browser or npm dependencies).
const assert = require("node:assert/strict");
const vm = require("node:vm");
const {html, loadClient} = require("./client_modules.cjs");
const fixture = {
  today: "2026-11-17", demo: true, generated_at: "10:00", settings: {}, judgments: {},
  items: [], threads: {}, deliverables: {}, inbox: [], worker: {}, system: {}
};
const element = {innerHTML: "", textContent: "", className: "", classList: {add(){},remove(){},toggle(){}}, value:""};
const context = vm.createContext({ location:{hash:""},
  console, Date, URL, document: {addEventListener(){},querySelector: () => element, querySelectorAll: () => [], activeElement: null, documentElement: {dataset: {}}},
  setTimeout: () => 1, clearTimeout(){}, setInterval: () => 1, clearInterval(){},
  matchMedia: () => ({matches: false, addEventListener(){}}),
  window: {scrollTo(){}, addEventListener(){}, matchMedia: () => ({matches: false, addEventListener(){}})},
});
const evaluate = s => vm.runInContext(s, context);
const plain = s => JSON.parse(JSON.stringify(evaluate(s)));
function reset(item) {
  evaluate(`D.items = [${JSON.stringify(item)}]; D.threads = {}; D.judgments = {}; S.working = false; S.view = "todo"; S.stage = null;`);
}
(async () => {
  await loadClient(context, fixture);
  assert.doesNotMatch(html,/<select\b/i,"all picker entry points use the shared control");
  { // 开发者账号的密码登录只在 ui/devlogin.js（开发版专用，打包时删掉）：其它页面文件里找不到它的文字和接口调用
    const fs=require("node:fs"), path=require("node:path"), dir=path.join(__dirname,"../src/agent_matrix/app");
    for (const name of ["xinxiang.html", ...fs.readdirSync(path.join(dir,"ui")).map(n=>"ui/"+n)]) {
      if (name === "ui/devlogin.js") continue;
      assert.doesNotMatch(fs.readFileSync(path.join(dir,name),"utf8"), /专用账号|password_login|\/v1\/auth\/password/, name);
    }
  }
  context.Event=Event;
  evaluate(`globalThis.keyFixture=()=>{
    const rows=[["confirm","确认"],["old","不可用",{disabled:true}],["direct","直接执行"]];
    const text={textContent:"确认"}, events=[];
    const field={value:"confirm",dataset:{choices:JSON.stringify(rows)},isConnected:true,querySelector:()=>text,
      focus(){this.focused=true},setAttribute(){},removeAttribute(){},dispatchEvent(e){if(e.type==="change")events.push(this.value)}};
    const children=rows.map(([v],i)=>({id:"test-choice-"+i,classList:{add(){},remove(){}},getAttribute:()=>String(v==="old")}));
    opened={button:field,rows,index:0,observer:{disconnect(){}},menu:{children,setAttribute(){},remove(){}}};
    return {field,text,events};
  }; globalThis.pressChoice=key=>choiceKeys({key,preventDefault(){},stopPropagation(){}})`);
  evaluate('globalThis.pick=keyFixture();pressChoice("ArrowDown")');assert.equal(evaluate("opened.index"),2);
  evaluate('pressChoice("ArrowUp")');assert.equal(evaluate("opened.index"),0);
  evaluate('pressChoice("ArrowDown");pressChoice("Enter")');assert.deepEqual(plain("pick.events"),["direct"]);
  assert.equal(evaluate("pick.text.textContent"),"直接执行");assert.equal(evaluate("pick.field.focused"),true);
  evaluate('globalThis.pick=keyFixture();pressChoice("ArrowDown");pressChoice("Escape")');
  assert.deepEqual(plain("pick.events"),[]);assert.equal(evaluate("pick.field.value"),"confirm");
  {
    const previousApi=context.api, previousLoad=context.load, writes=[];
    try {
      context.api=async(path,body)=>{writes.push([path,body.mode]);return {ok:true};};
      context.load=async()=>{};
      const change=evaluate("taskModelSection(D.settings)").match(/aria-label="执行方式"[^>]*onchange="([^"]+)"/)[1];
      evaluate('globalThis.pick=keyFixture();pick.field.dataset.initial="confirm";pick.field.dispatchEvent=function(){globalThis.saveAttempt='+change+'}');
      evaluate('pressChoice("ArrowDown");pressChoice("Enter")');assert.equal(await evaluate("saveAttempt"),true);
      assert.deepEqual(writes,[["/api/task-model","direct"]]);assert.equal(evaluate("pick.field.value"),"direct");
      context.api=async()=>{throw Error("网络暂时不可用");};
      evaluate('globalThis.pick=keyFixture();pick.field.dataset.initial="confirm";pick.field.dispatchEvent=function(){globalThis.saveAttempt='+change+'}');
      evaluate('pressChoice("ArrowDown");pressChoice("Enter")');assert.equal(await evaluate("saveAttempt"),false);
      assert.equal(evaluate("pick.field.value"),"confirm");assert.equal(evaluate("pick.text.textContent"),"确认");
    } finally {context.api=previousApi;context.load=previousLoad;}
  }
  reset({n:45,title:"测试事项",status:"待确认",who:"AI"});
  evaluate('byN(45).draft_reply={status:"draft",name:"林舟",text:"新版排期已确定。",where:"回复到飞书任务"}');
  const replyCard=evaluate('outgoingCard(byN(45),"reply")');
  for(const label of ["可以这样回复 林舟","回复到飞书任务","复制","不用回"]) assert.ok(replyCard.includes(label),label);
  evaluate('byN(45).draft_reply.where=null');
  assert.doesNotMatch(evaluate('outgoingCard(byN(45),"reply")'),/onclick="[^"]*'send'|不是飞书|非来源/);
  await evaluate('outgoingAct(45,"reply","drop")');
  assert.match(evaluate('outgoingCard(byN(45),"reply")'),/已决定不用回复 林舟/);
  assert.doesNotMatch(evaluate('outgoingCard(byN(45),"reply")'),/<textarea|<button/);
  evaluate('delete byN(45).draft_reply');
  assert.match(evaluate("sideHTML()"),/go\('calendar'\)/);
  assert.equal(evaluate('rowDate({created:"2026-11-27T09:00"})'),"", "no due date: the row says nothing about dates");
  assert.match(evaluate('rowDate({due:"2026-12-02"})'),/12月2日<\/time>截止/);
  evaluate('S.calDay="2028-01-31"; moveCalendarMonth(1)');
  assert.equal(evaluate("S.calDay"),"2028-02-29");
  evaluate('D.appointments=[{title:"已约评审",start:"2028-02-28",last:"2028-02-29",end_day:"2028-02-29",from:"23:00",to:"01:00"}];byN(45).dates=[{day:"2028-02-29",kind:"建议时间",text:"建议三人碰头"}]');
  const cal=evaluate("calendarPage()");
  assert.match(cal,/建议三人碰头/); assert.match(cal,/至 01:00/); assert.match(cal,/openItem\(45\)/);
  evaluate('delete byN(45).dates; D.appointments=[]; S.calUndated=true');
  assert.match(evaluate("calendarPage()"),/截止未定/);
  evaluate('S.calUndated=false;S.calDay=null');
  assert.deepEqual(plain("detailButtons(byN(45)).map(b=>b[1])"), ["ai","me","block","cancel"]);
  assert.match(evaluate("itemView(byN(45))"), /class="d-done"[^>]*>[\s\S]*?完成<\/button>/);
  const background=evaluate('itemBackground({extra:"11-27 并入（会议）：评审\\n• 私聊截图打码\\n原话 [00:32] <匿名>"})');
  assert.match(background,/私聊截图打码/);
  assert.match(background,/<details><summary>查看会议原话（1）/);
  assert.match(background,/&lt;匿名&gt;/);
  assert.equal(evaluate('hasBody({kind:"updated",refs:[45,46]})'),true);
  evaluate('byN(45).status="进行中"; S.working=true');
  assert.deepEqual(plain("detailButtons(byN(45)).map(b=>b[1])"), ["block","cancel"]);
  await evaluate('apply(45,"cancel",null)');
  assert.equal(evaluate("byN(45).status"), "取消");
  assert.equal(evaluate("isWorking(byN(45))"), false);
  assert.deepEqual(plain("statusOf(byN(45))"), ["已取消",""]);
  assert.deepEqual(plain("detailButtons(byN(45)).map(b=>b[1])"), ["restore"]);
  evaluate('D.judgments[45]={decision:"skip"}');
  await evaluate('apply(45,"restore",null)');
  assert.equal(evaluate("byN(45).status"), "待确认");
  assert.equal(evaluate("D.judgments[45]"), undefined);
  await evaluate('apply(45,"done",null)');
  evaluate('S.item=45; document.querySelector("#saybox").value="补充留档"; sendNote(false)');
  assert.equal(evaluate("byN(45).status"), "完成");
  assert.equal(evaluate('D.threads[45].at(-1).text'), "补充留档");
  evaluate('S.working=true'); // a late job snapshot cannot resurrect a closed item
  assert.equal(evaluate("isWorking(byN(45))"), false);
  assert.match(evaluate("statusOf(byN(45))[0]"),/已完成/);
  // 数据接入现在用可折叠的来源卡（默认只展开未接入/异常的）；检查里要看配置行，就把来源卡全展开
  const pane = tab => evaluate(`S.setTab="${tab}"; ${tab==="tool"?"S.srcOpen={feishu:true,wecom:true,dingtalk:true,wechat:true,slack:true,jira:true,mail:true};":""} sysPage()`).split('class="set-pane"')[1];
  const settings = ["tool","mode","ai","talk","store","notify","look","guide","adv"].map(pane).join("");
  for (const label of ["Slack","Notion","仅本地存储","本机 AI","整理","打开引导","跟随系统","默认接管应用"]) assert.ok(settings.includes(label), label);
  assert.ok(!pane("ai").includes("setupAsk('slack')") && !pane("ai").includes("Notion"), "one settings page at a time");
  // the menu says what is chosen now, and a page only shows what follows from the choices made
  evaluate('D.settings={engine:"cindy",engine_sort:"codex",intake_mode:"manual"}; D.system={record:{feishu_ready:false,mode:"device"},store:{local:true}}');
  const menu = evaluate('S.setTab="tool"; sysPage()').split('class="set-pane"')[0];
  for (const label of ["账号","我的会员","设备","未登录","免费版","AI 引擎","数据接入","AI 访问","运行时间","AI 执行","数据与通知","运行日志","问题反馈","版本与更新","更多","未接入","Cindy","仅本地存储","平衡"]) assert.ok(menu.includes(label), label);
  assert.equal((menu.match(/class="cell /g)||[]).length, 14, "fourteen places in the settings (账号、会员、设备 first; AI 访问 right under 数据接入), no more");
  assert.ok(menu.indexOf("数据接入") < menu.indexOf("AI 访问") && menu.indexOf("AI 访问") < menu.indexOf("运行时间"), "AI 访问 is a top-level entry near the top, right under 数据接入");
  // 运行时间: the same grouped rows as every settings page. Two ways; the days, hours and the after-hours switch only for 上班时间
  evaluate(`D.settings.run={mode:"always",chosen:false,days:[0,1,2,3,4],start:"09:00",end:"18:30",lead:30,state:{on:true,text:"运行中 · 没设上班时间",detail:"还没设上班时间，现在 24 小时都在运行。"}}`);
  let runPg = evaluate('S.setTab="run"; sysPage()');
  assert.match(runPg.split('class="set-pane"')[0],/运行时间<\/span><span class="val">未配置/);
  assert.match(runPg,/class="chip on" onclick="saveRun\(\{run_mode:'work'\}\)">上班时间<small class="rec">推荐<\/small>[\s\S]*>一直运行</,"nothing chosen yet: 上班时间 is shown selected and marked 推荐");
  assert.doesNotMatch(runPg,/run-card|class="chip on"[^>]*>一直运行/, "一直运行 is never preselected");
  assert.doesNotMatch(runPg,/工作日|下班后盯着要紧事/);
  // 点了立刻选中并展开；保存失败（账号服务没连上 → 401）退回并把原因写在这个界面里；提示层高于引导和弹窗
  assert.match(html,/\.notify-dock\{position:fixed;right:20px;bottom:20px;z-index:90;/);
  assert.ok(Number(html.match(/\.ob-mask,\.modal,\.dlg-mask\{position:fixed;inset:0;z-index:(\d+)/)[1])<90,"toasts sit above the guide and every dialog");
  evaluate('D.settings.run={...D.settings.run,chosen:false,mode:"always"}');
  evaluate(`D.settings.run={...D.settings.run,mode:"work",chosen:true,state:{on:false,text:"已停 · 明天 08:30 开始",detail:"下班了，已停；明天 08:30 开始，先把夜里的消息补上。"}}`);
  runPg = evaluate('S.setTab="run"; sysPage()');
  assert.match(runPg,/class="chip on" onclick="saveRun\(\{run_mode:'work'\}\)">上班时间/);
  assert.match(runPg,/工作日[\s\S]*周一[\s\S]*工作时段[\s\S]*type="time"[\s\S]*提前开始[\s\S]*30 分钟[\s\S]*下班后盯着要紧事[\s\S]*role="switch" aria-checked="false"[^>]*saveRun\(\{run_mode:'urgent'\}\)/);
  assert.match(runPg,/当前状态[\s\S]*下班了，已停；明天 08:30 开始/); assert.match(runPg.split('class="set-pane"')[0],/运行时间<\/span><span class="val">上班时间/);
  evaluate(`D.settings.run.mode="urgent"`); runPg = evaluate('S.setTab="run"; sysPage()');
  assert.match(runPg,/class="chip on" onclick="saveRun\(\{run_mode:'urgent'\}\)">上班时间/, "still 上班时间, with the switch on");
  assert.match(runPg,/role="switch" aria-checked="true"[^>]*saveRun\(\{run_mode:'work'\}\)/); evaluate(`D.settings.run.mode="work"`);
  // whether 小清 runs now: a line at the bottom left, a few words; the whole sentence on hover; nothing next to the title
  evaluate('D.system.listener="运行中"'); assert.match(evaluate("runLine()"),/class="run-line off" onclick="S.setTab='run';go\('sys'\)" title="下班了，已停；明天 08:30 开始[^"]*"><i><\/i><span>已停 · 明天 08:30 开始/);
  assert.match(evaluate("sideHTML()"),/run-line/); assert.doesNotMatch(evaluate("healthDot(0)")||"",/run/);
  // 下班了：顶部栏一枚小标签，一句短话；开了「盯着要紧事」说只提醒急事，没开说暂停收新消息；你在用就照常做；上班或一直运行时不出现
  evaluate(`D.settings.run={...D.settings.run,mode:"work",chosen:true,state:{on:false,why:"after_hours",when:"明天 08:30",text:"已停 · 明天 08:30 开始"}}`);
  assert.match(evaluate("offHoursBar()"),/class="duty" onclick="S\.setTab='run';go\('sys'\)" title="已下班，暂停扫描新消息、不收新事项；明天 08:30 自动恢复。[^"]*"><svg[^]*<b>小清已下班<\/b><span class="why">，暂停收新消息<\/span><span class="when"> · 明天 08:30 上班<\/span>/);
  assert.doesNotMatch(evaluate('S.view="all"; S.listSplit="all"; allPage()'),/class="duty"/, "it is in the top bar, not in the list");
  assert.match(evaluate("sideHTML()"),/<span class="ai-lbl">已下班<\/span>/, "bottom left: a word that fits");
  evaluate(`D.settings.run.mode="urgent"; D.settings.run.state={...D.settings.run.state,urgent:true}`);
  assert.match(evaluate("offHoursBar()"),/title="已下班。有紧急消息（@你、私聊、催你的）会通知你；明天 08:30 正常开始。[^]*<b>小清已下班<\/b><span class="why">，只提醒急事<\/span><span class="when"> · 明天 08:30 上班/);
  assert.doesNotMatch(evaluate("sideHTML()"),/已下班·/, "the bottom left stays short");
  evaluate(`D.settings.run.state={on:true,why:"owner",when:"明天 08:30"}`);
  assert.match(evaluate("offHoursBar()"),/title="下班时间，你在用，小清先照常做；你离开后只盯紧急消息[^]*<b>下班时间<\/b><span class="why">，你在用，小清照常做<\/span><span class="when"><\/span>/);
  evaluate(`D.settings.run.state={on:true,why:"",text:"运行中 · 18:30 下班"}`); assert.equal(evaluate("offHoursBar()"),"");
  evaluate(`D.settings.run.mode="always"; D.settings.run.state={on:true,why:""}`); assert.equal(evaluate("offHoursBar()"),""); evaluate(`D.settings.run.mode="work"`);
  evaluate(`D.settings.run.state={on:true,text:"运行中 · 18:30 下班",detail:"上班时间，正常运行"}`); assert.match(evaluate("runLine()"),/class="run-line on"[\s\S]*运行中 · 18:30 下班/);
  evaluate('D.system.listener="没在运行"'); assert.match(evaluate("runLine()"),/已暂停 · 后台服务未运行/);
  assert.ok(!plain('OB.map(o=>o.key)').includes("run"), "the guide no longer asks it: 上班时间 is the default, changed in 设置 → 运行时间");
  evaluate('delete D.settings.run; D.system.listener=undefined');
  // 聊天判断: every line read says what became of it, and why it was not taken
  evaluate('S.chatlog=[{who:"Carl",chat:"Slack · Carl",p2p:true,at:"2026-11-23 18:40",text:"好的",verdict:"drop",why:"只是客套话或表情"},{who:"Carl",chat:"Slack · Carl",p2p:true,at:"2026-11-23 14:24",text:"部署后通知我",verdict:"item",why:31}]');
  const log = evaluate('S.setTab="chatlog"; S.clQ="carl"; sysPage()');
  for (const label of ["已过滤","只是客套话或表情","已建事项","#31","‹ 数据接入"]) assert.ok(log.includes(label), label);
  evaluate('S.chatlog=null; S.clQ=""');
  assert.doesNotMatch(pane("store"),/飞书多维表格/, "no Feishu sheet without Feishu");
  // 记忆增强: off by default; on → the owner's own endpoint and key, a few suggested providers, a test button
  evaluate('D.settings.memory_boost={enabled:false,installed:true,presets:{siliconflow:{name:"硅基流动",base_url:"https://api.siliconflow.cn/v1",llm:"deepseek-ai/DeepSeek-V3",embed:"BAAI/bge-m3",dims:1024,key_url:"https://cloud.siliconflow.cn/account/ak"},deepseek:{name:"DeepSeek（向量另配）",base_url:"https://api.deepseek.com",llm:"deepseek-chat",embed:"",dims:1024}},status:{}}');
  let boost = pane("data");
  for (const label of ["检索增强","Hy Memory","按语义","不会外传","已关闭","boostSave({enabled:true})","内置记忆照常运行"]) assert.ok(boost.includes(label), label);
  assert.doesNotMatch(boost,/bz-key/, "off: no form");
  evaluate('D.settings.memory_boost.enabled=true; D.settings.memory_boost.has_key=true; S.boost=null');
  boost = pane("data");
  for (const label of ["配置不完整","硅基流动","DeepSeek（向量另配）","其他","bz-base","bz-key","已配置（如需更换请粘贴新 Key）","bz-embed","独立配置向量模型","boostTest()"]) assert.ok(boost.includes(label), label);
  evaluate('D.settings.memory_boost={...D.settings.memory_boost,ready:true,status:{written:12,waiting:3,stuck:1,error:"401 key 不对"}}');
  for (const label of ["运行中","已写入 12 条，排队 3 条，1 条写入失败","最近错误：401 key 不对"]) assert.ok(pane("data").includes(label), label);
  evaluate('delete D.settings.memory_boost');
  assert.doesNotMatch(pane("tool"),/自动开工|AI 先判断|细调|开发模式/, "接入 is only about what comes in: how the AI works is in AI 做事");
  assert.match(pane("ai"),/checkModels\('codex'\)/); assert.doesNotMatch(pane("ai"),/checkModels\('claude'\)/, "only the engines in use");
  // the page is just who does what: 做事 and 整理 each with its own choice, and only the AIs in use show their own setup
  assert.match(evaluate('S.setTab="ai"; sysPage()').split('class="set-pane"')[0],/Cindy \/ Codex/);
  evaluate('D.settings.engine_sort="cindy"');
  let one = pane("ai");
  assert.doesNotMatch(one,/分给了两个|setAll/, "no box urging one AI for all");
  assert.match(one,/离线备用引擎/); assert.match(one,/checkModels\('codex'\)/, "GPT stands in when Cindy cannot be woken: its row shows");
  assert.match(one,/即时唤醒 Cindy/);
  evaluate('D.settings.engine_fallback=""');
  assert.doesNotMatch(pane("ai"),/checkModels\('codex'\)/, "no GPT row once nothing uses it");
  evaluate('D.settings.engine_fallback="api"; D.settings.api={provider:"deepseek",key:false,target:["DeepSeek","https://api.deepseek.com/anthropic","deepseek-chat"],providers:[{id:"deepseek",name:"DeepSeek",model:"deepseek-chat",keys:"https://platform.deepseek.com/api_keys"},{id:"custom",name:"自定义"}]}');
  one = pane("ai");
  assert.match(one,/<b>DeepSeek<\/b>/); assert.match(one,/按量付费/); assert.doesNotMatch(one,/id="apikey"/, "folded until opened");
  one=evaluate('S.apiOpen=true;subDialog("legacy")');
  assert.match(one,/前往 DeepSeek 控制台获取/); assert.match(one,/保存并获取模型/); assert.match(one,/Anthropic 格式/);
  assert.equal((one.match(/id="apikey"/g)||[]).length, 1, "one place to fill the key in, not again under DIY");
  // 自定义: the owner picks the format; OpenAI's is said to need the Responses API. The provider's list is offered as chips.
  evaluate('D.settings.api={...D.settings.api,provider:"custom",key:true,format:"openai",formats:{anthropic:"a",openai:"o"},target:["自定义","https://relay.example/v1","m-2"],list:{models:[{value:"m-1",label:"m-1"},{value:"m-2",label:"m-2"}]}}');
  one=evaluate('subDialog("legacy")');
  assert.match(one,/saveApi\(\{worker_api_format:'anthropic'\}\)/); assert.match(one,/class="chip on" onclick="saveApi\(\{worker_api_format:'openai'\}\)/);
  assert.match(one,/Responses 接口/); assert.match(one,/class="chip on" onclick="pickApiModel\(&quot;m-2&quot;\)"/);
  // an API Key that answers drives 小清 like a subscription: the guide's 「AI 接手」 is ticked
  evaluate('D.settings.engine="api"; D.settings.engine_tests={api:{ok:true,seconds:2,at:"11-27 20:00"}}');
  assert.deepEqual(plain('setupSteps().find(x=>x.k==="driver")').state, "ok");
  assert.match(evaluate('activeAi(D.settings,[])'),/自定义 API[\s\S]*可用/);
  evaluate('D.settings.engine_tests={api:{ok:false,at:"11-27 20:00",error:"x"}}');
  assert.equal(plain('setupSteps().find(x=>x.k==="driver")').text, "API Key 尚未测试通过");
  // Gemini's own key is filled in on the Gemini card, where its trouble is said, and only there
  evaluate('S.subs=[{name:"gemini",label:"Gemini",installed:true,state:"用不了",detail:"到 aistudio.google.com 申请"}]; D.settings.engine="gemini"');
  assert.doesNotMatch(pane("ai"),/id="gemkey"/);
  assert.equal((evaluate('subDialog("gemini")').match(/id="gemkey"/g)||[]).length, 1);
  evaluate('S.subs=null');
  evaluate('delete D.settings.engine_tests; D.settings.engine="codex"; S.apiOpen=undefined; D.settings.api={provider:"deepseek",key:false,target:["DeepSeek","https://api.deepseek.com/anthropic","deepseek-chat"],providers:[{id:"deepseek",name:"DeepSeek",model:"deepseek-chat",keys:"https://platform.deepseek.com/api_keys"},{id:"custom",name:"自定义"}]}');
  evaluate('D.settings.wake={cindy:{name:"Cindy",hook:false,standin:{since:"2026-11-23T15:20:00+08:00",why:"Cindy 没开着",engine:"api"}}}');
  assert.match(pane("ai"),/当前由 DeepSeek API 接管（15:20 起）：Cindy 没开着/);
  evaluate('delete D.settings.engine_fallback; delete D.settings.api; delete D.settings.wake');
  // Local provider profiles expose only a presence flag and suffix; per-item choices remain separate.
  evaluate('D.settings.provider_setup={default:"p1",profiles:[{id:"p1",name:"智谱套餐",model:"fictional-model",has_key:true,key_last4:"1234",test:{ok:true},provider:"zhipu",plan:"coding",format:"anthropic"}],catalog:[{id:"zhipu",name:"智谱 GLM",plans:{coding:{label:"订阅 · Coding Plan",format:"anthropic",endpoints:{anthropic:"https://example.invalid/anthropic"},models:["fictional-model"],note:"套餐 Key 不互通",keys:"https://example.invalid/keys",docs:["https://example.invalid/docs"]}}}]}');
  assert.match(evaluate('providerRows()'),/Key 已填 ····1234/);
  assert.match(pane('ai'),/添加供应商/);
  evaluate('providerEdit("p1")');
  const providerForm=evaluate('providerDialog()');
  assert.doesNotMatch(pane('ai'),/id="provider-key"/);
  assert.match(evaluate('mainAiCards(true)'), /填一个供应商的 Key/);
  assert.match(evaluate('checkList()'), /默认供应商[\s\S]*智谱套餐[\s\S]*连接通过/);
  for(const label of ['供应商','套餐类型','API Key','模型','测试并保存']) assert.ok(providerForm.includes(label));
  assert.match(providerForm,/id="provider-key"[^>]+type="password"/);
  assert.doesNotMatch(providerForm,/id="provider-key"[^>]+value=/);
  assert.doesNotMatch(providerForm,/id="provider-key"[^>]+data-draft=/);
  evaluate('S.aiPick=45');
  assert.match(evaluate('aiPickView(byN(45))'),/provider:p1/);
  assert.match(evaluate('aiOfItem({...byN(45),ai_for:"api",provider_for:"p1"})'),/智谱套餐/);
  assert.match(evaluate('aiPickView({...byN(45),ai_for:"api",provider_for:"p1"})'), /class="chip on" data-v="provider:p1"/);
  const vendors=[["kimi","Kimi（月之暗面）"],["ark","火山方舟"],["tencent","腾讯云"],["mimo","小米 MiMo"],["siliconflow","硅基流动"],["minimax","MiniMax"],["custom","自定义"]];
  evaluate(`D.settings.provider_setup.catalog.push(...${JSON.stringify(vendors)}.map(([id,name])=>({id,name,plans:D.settings.provider_setup.catalog[0].plans})))`);
  evaluate('providerEdit()');
  const grid=evaluate('providerDialog()');
  assert.match(grid, /vendor-grid[\s\S]*智谱/);
  assert.match(grid, /title="Kimi（月之暗面）"[^>]*>[\s\S]*?src="\/brands\/kimi.png"[\s\S]*?class="vendor-grid-label">Kimi<\/span>/);
  for(const [id] of vendors.filter(([id])=>id!=="kimi")){
    assert.equal(evaluate(`aiIcon("${id}")`), evaluate('brandIcon("api",26)'));
  }
  evaluate('providerPick("provider","kimi")'); assert.match(evaluate('providerDialog()'), /<b>Kimi（月之暗面）<\/b>/);
  evaluate('providerPick("provider","zhipu")'); assert.match(evaluate('providerDialog()'), /vendor-segments[\s\S]*订阅/);
  evaluate('S.providerEdit.fetchedModels=["from-list","fictional-model"]');
  const offered=evaluate("providerDialog()");
  assert.match(offered,/placeholder="粘贴当前套餐的 Key"/);
  assert.ok(offered.indexOf("fictional-model（推荐）")<offered.indexOf("from-list"));
  const providerRows=JSON.parse(offered.match(/id="provider-model"[^>]*data-choices="([^"]+)"/)[1].replaceAll("&quot;",'"'));
  assert.equal(providerRows.filter(([v])=>v==="fictional-model").length,1);
  for (const id of ["wecom","dingtalk","mail","telegram"]){
    assert.ok(evaluate('OB.find(s=>s.key==="tools").body(D.settings,D.system)').includes("obSource('"+id+"')"));
    assert.equal(evaluate("setupChecks().some(c=>c.key==="+JSON.stringify(id)+")"),true);
  }
  evaluate('delete D.settings.provider_setup;S.providerEdit=null;S.aiPick=null;S.apiOpen=undefined');
  one=evaluate('D.settings.engine="cindy";D.settings.engine_sort="cindy"; S.setTab="ai";sysPage()');
  assert.match(one,/Cindy · 不可用，请选择其他 AI/);
  assert.doesNotMatch(one,/setSetting\('engine(?:_sort)?','cindy'\)/,"an unavailable choice cannot be activated");
  evaluate('D.settings.engine_sort="codex"');
  evaluate('D.settings={intake_mode:"all"}; D.system={record:{feishu_ready:true,mode:"feishu"}}');
  assert.match(pane("tool"),/openWorkSettings\(\)/, "it points to AI 做事"); assert.match(pane("store"),/飞书多维表格/);
  // AI 做事: 普通模式 / 开发模式 on top, with the difference said; 开发模式 shows what the AI stops for, the writing choices fold away
  evaluate('D.settings={...D.settings,dev_mode:"off",auto_assign:true,prework_enabled:true,work_style:{start:"auto",outline:"new",review:"new"}}');
  let workPg = evaluate('S.setTab="work"; sysPage()');
  for (const label of ["普通模式","开发模式","文档撰写、材料整理与消息草拟","代码修改、版本发布","AI 自动执行命令与文件读写，无需逐步确认","对外操作前自动暂停","预设方案","手动分配","AI 不自动评估新事项","暂停 AI 执行"]) assert.ok(workPg.includes(label), label);
  assert.match(workPg, /class="ws-card on" aria-pressed="true" onclick="setDevMode\('off'\)"/);
  assert.doesNotMatch(pane("ai"), /setSetting\('dev_mode'/, "开发模式 is set in one place");
  await evaluate("setDevMode('risky')"); workPg = evaluate('S.setTab="work"; sysPage()');
  for (const label of ["操作审批","仅拦截对外操作","每步操作均需确认","git push","文档撰写策略（提纲、复核）"]) assert.ok(workPg.includes(label), label);
  assert.doesNotMatch(workPg, /sec-h">预设方案/, "开发模式 page is about what the AI stops for");
  await evaluate("setDevMode('off')"); evaluate('S.view="sys"');
  await evaluate("setStyle('start','none')"); assert.equal(evaluate("wsNow().preset"), "custom"); await evaluate("setGlobalMode('auto')");
  // setup check: every essential thing says whether it works, and what to do next when it does not
  evaluate('D.settings={engine:"codex",intake_mode:"all",me:{name:"",aliases:[]},engine_tests:{}}; D.system={listener:"没在运行",engines:{codex:false,claude:true},record:{feishu_ready:true,mode:"feishu"},store:{local:true},here:{platform:"mac",root:"/x/小清",python:"/x/py",lark_cli:true}}');
  assert.deepEqual(plain("setupProblems().map(x=>x.key)"),["engine","me"]);
  let check = evaluate("checkList()");
  for (const label of ["还需完成 2 项配置","前往填写","前往处理"]) assert.ok(check.includes(label), label);
  assert.doesNotMatch(check,/复制给 AI 的话|copySetupPrompt|不用自己动手/, "nothing here an AI can do: no prompt to copy");
  assert.doesNotMatch(check,/npm install|install-listen|class="cmd"/, "the owner is not handed commands: the AI gets them");
  assert.match(evaluate('S.setTab="check"; sysPage()').split('class="set-pane"')[0],/AI 引擎<\/span><span class="val">[^<]* · 待配置 1 项/, "the menu counts each page's own: 称呼 is not the AI's");
  assert.match(evaluate('(S.view="all",S.listSplit="need",S.dim="type",allPage())'),/有 2 件事要你处理[\s\S]*不处理会影响使用/);
  evaluate('D.system.here.client=true'); assert.match(evaluate("checkList()"),/从开始菜单重新启动/); evaluate('D.system.here.client=false');
  // what an AI can fix has one button: 小清's own AI (a subscription) does it; with no AI yet, a prompt to copy
  evaluate('D.settings.engine="claude"; S.subs=null; D.system.problems={scopes:["vc:note:read"]}');
  let tool = pane("tool");
  assert.match(tool,/飞书权限/); assert.match(tool,/onclick="setupAsk\('feishu'\)" title="由 [^"]+ 执行">由小清修复/); assert.doesNotMatch(tool,/复制给 AI 的话/);
  assert.doesNotMatch(pane("ai"),/飞书权限/, "a Feishu problem is on 接入, not on 驱动小清");
  evaluate('D.settings.engine="driver:Cursor"; D.settings.drivers=[{name:"Cursor",online:false}]');
  assert.match(pane("tool"),/onclick="S.setTab='ai';go\('sys'\)">连接 AI/, "no AI that can do it: say to connect one, never a prompt to copy");
  // WeChat's system permission: only the owner can allow it: one button, steps folded, nothing about AIs; not on 驱动小清
  evaluate('D.settings.engine="claude"; D.settings.drivers=[]; D.system.problems={}; D.system.wechat={enabled:true,installed:true,status:{ok:false,fda:"/Users/a/Applications/小清.app"}}');
  tool = pane("tool");
  assert.match(tool,/fdaGo\(\)">打开权限设置/); assert.match(tool,/<details class="wx-how"\s+ontoggle="S.fdaHow=this.open"><summary>查看操作步骤/); assert.doesNotMatch(tool,/引导词|由小清/);
  assert.equal((tool.match(/fdaGo\(\)">打开权限设置/g)||[]).length, 1, "one button, on 接入");
  assert.doesNotMatch(pane("ai"),/系统权限|打开系统设置/);
  evaluate('D.system.wechat={}; D.settings.engine="codex"');
  evaluate('D.settings.me={name:"王小明",aliases:[]}; D.settings.engine_tests={codex:{ok:true,seconds:3,at:"11-20 10:00"}}; D.system.engines.codex=true; D.system.listener="运行中"');
  assert.deepEqual(plain("setupProblems()"),[]); assert.match(evaluate("checkList()"),/配置完成，可正常使用/); assert.doesNotMatch(evaluate('(S.view="all",S.listSplit="need",S.dim="type",allPage())'),/件事要你处理/);
  evaluate('D.settings.engine_tests={}'); assert.match(evaluate("checkList()"),/testEngine\('codex'\)">测试连接/);
  evaluate('D.settings.intake_mode="manual"; D.settings.me={name:""}; D.settings.engine_tests={codex:{ok:true,seconds:3,at:"x"}}; D.system.record.feishu_ready=false');
  assert.deepEqual(plain("setupProblems()"),[], "nothing connected and manual: the name is not needed");
  for (const label of ["尚未接入任何工具","前往接入"]) assert.ok(evaluate("checkList()").includes(label), label);
  for (const label of ["setupAsk('feishu')","setupAsk('slack')","setupAsk('wechat')"]) assert.ok(pane("tool").includes(label), label);
  assert.doesNotMatch(pane("tool"),/want_feishu|want_slack|want_wechat/, "connecting is one click that goes to the AI, not a wish switch");
  // the guide's step for office tools: three plain choices when nothing is connected, no technical rows
  let step = evaluate('OB.find(o=>o.key==="tools").body(D.settings,D.system)');
  for (const label of ["setSetting('want_feishu',true)","setSetting('want_slack',true)","setSetting('want_wechat',true)",">飞书<",">Slack<",">微信<"]) assert.ok(step.includes(label), label);
  assert.doesNotMatch(step,/Token|后台程序|实时/, "nothing a newcomer cannot read");
  // 勾了 Slack 但没接完：不算待处理，顶部不亮红点；只在数据接入那一行标「未完成」，给「继续接入」和「不接了」
  evaluate('D.settings.want_slack=true');
  assert.deepEqual(plain("setupProblems().map(x=>x.key)"),[], "a source started but not finished is not a problem");
  assert.equal(evaluate("healthDot()"),"", "nothing red at the top for it");
  assert.doesNotMatch(evaluate('S.health=true; healthPanel()'),/待处理/); evaluate('S.health=false');
  assert.match(evaluate("checkList()"),/开始接入但没完成：Slack，不影响使用/); assert.doesNotMatch(evaluate("checkList()"),/还需完成/);
  const slackCard=evaluate('srcCard("slack","Slack",D.settings,D.system,slackRow(D.system))');
  assert.match(slackCard,/Slack<span class="beta-tag"[^>]*>未完成<\/span>/); assert.match(slackCard,/继续接入/);
  assert.match(evaluate('S.srcOpen={slack:true}; srcCard("slack","Slack",D.settings,D.system,slackRow(D.system))'),/setSetting\('want_slack',false\)">不接了/); evaluate('S.srcOpen={}');
  evaluate('D.settings.want_wecom=true'); assert.deepEqual(plain("setupProblems().map(x=>x.key)"),[], "企业微信 started, not finished: not a problem");
  evaluate('D.settings.want_wecom=false; D.system.wecom={enabled:true,status:{ok:false,error:"登录已过期"}}');
  assert.deepEqual(plain("setupProblems().map(x=>x.key)"),["wecom"], "connected, then broken: a problem");
  assert.match(evaluate("checkList()"),/企业微信已接入，但现在读不到新内容：登录已过期/);
  evaluate('D.system.wecom=null');
  evaluate('D.settings.want_slack=false; D.system.record.feishu_ready=true; D.settings.sources={meetings:true,chats:true,tasks:false}');
  step = evaluate('OB.find(o=>o.key==="tools").body(D.settings,D.system)');
  for (const label of ["飞书 · 已接入","setSetting('want_slack',true)"]) assert.ok(step.includes(label), label);
  assert.doesNotMatch(step,/后台程序|实时|want_feishu/);
  evaluate('D.system.record.feishu_ready=false; D.settings.sources={}');
  // WeChat: wanted is a step for the AI; installed and on shows whether it can be read
  evaluate('D.settings.want_wechat=true'); assert.deepEqual(plain("setupProblems().map(x=>x.key)"),[]); assert.match(evaluate("checkList()"),/开始接入但没完成：微信/);
  assert.match(pane("tool"),/setupAsk\('wechat'\)/);
  evaluate('D.settings.want_wechat=false; D.settings.me={name:"王小明"}; D.system.wechat={installed:true,enabled:true,status:{ok:true,at:"11-20 14:00",behind:true}}');
  let wx = pane("tool");
  for (const label of ["读微信","setSetting('wechat_enabled',false)","上次读取 11-20 14:00","单轮最多同步 4 个会话","wechatCheck()"]) assert.ok(wx.includes(label), label);
  assert.deepEqual(plain("setupProblems()"),[]); assert.match(evaluate("checkList()"),/已接入 微信/);
  evaluate('D.system.wechat.stale=1'); assert.deepEqual(plain("setupProblems().map(x=>x.key)"),["wechat-keys"]); assert.match(pane("tool"),/获取/);
  evaluate('D.system.wechat.stale=0');
  assert.match(evaluate('S.setTab="tool"; sysPage()').split('class="set-pane"')[0],/数据接入<\/span><span class="val">微信/);
  evaluate('D.system.wechat.status={ok:false,error:"微信没有打开",at:"11-20 14:02"}');
  // 接好的微信现在读不到：这才是待处理，说清是什么、影响什么、点一下去哪
  assert.deepEqual(plain("setupProblems().map(x=>x.key)"),["wechat-read"]); assert.match(pane("tool"),/微信没有打开/);
  assert.match(evaluate("healthDot()"),/待处理 1 项/);
  const wxPanel=evaluate('S.health=true; healthPanel()'); evaluate('S.health=false');
  assert.match(wxPanel,/待处理：微信读取异常[\s\S]*微信没有打开[\s\S]*新消息暂时收不进来[\s\S]*openFix\('wechat-read'\)">去处理/);
  evaluate('D.system.wechat=null; D.settings.me={name:""}');
  evaluate('D.settings.want_feishu=true');   // the owner started on Feishu and stopped: not a step, and no name is asked for yet
  assert.deepEqual(plain("setupProblems().map(x=>x.key)"),[]); assert.match(evaluate("checkList()"),/开始接入但没完成：飞书/);
  evaluate('D.settings.want_feishu=false');
  assert.deepEqual(plain("OB.map(o=>o.key)"),["me","tools","store","ai","notify","perms","done"], "login comes first on its own page; then a name, one work source, where the data is kept, the AI that drives 小清, system notifications, the other system permissions those need, and the finish page");
  { // 系统权限：按选了的功能列；每项只留一行状态、一行影响，诊断和步骤收进「怎么开」；外壳的探针结果直接并进来
    const items=[
      {key:"fda",title:"完全磁盘访问",why:["数据放在「桌面」里，没它后台起不来","读微信聊天记录","AI 在「文稿」里的项目文件夹干活"],uses:["data","wechat","folders"],state:"on",problem:"",affects:"后台读不到这些文件夹",fix:"在「完全磁盘访问」里把「超级清单后台」关掉再打开",paths:["/Users/x/Desktop/清单/config.yaml"]},
      {key:"notify",title:"通知",why:["有事找你时弹提醒"],state:"on",problem:"",affects:"有事找你时不会弹提醒",fix:"在「通知」里打开"},
      {key:"background",title:"后台运行",why:["关掉窗口也照常收消息、干活"],state:"on",problem:"",affects:"关掉窗口后不收消息，AI 不干活",fix:"在「登录项与扩展」里打开"}];
    evaluate(`D.permissions=${JSON.stringify({platform:"mac",items,off:[]})}; S.shellPerm=null; S.permHide=false; S.permCheck={}`);
    assert.equal(evaluate("permCard()"),"","all on: no card");
    let ob=evaluate('OB.find(o=>o.key==="perms").body()');
    for (const label of ["完全磁盘访问","读微信聊天记录","后台运行","都已开启"]) assert.ok(ob.includes(label), label);
    assert.match(evaluate('OB.find(o=>o.key==="notify").body()'),/有事找你时弹提醒[\s\S]*✓ 已开启/, "通知 has its own step, ticked when on");
    evaluate('window.shellPermissions({probe:{"/Users/x/Desktop/清单/config.yaml":"hang"},notify:"denied",background:"off",background_detail:"登录项里「超级清单后台」被关掉了"})');
    assert.deepEqual(plain('permItems().map(x=>[x.key,x.state])'),[["fda","off"],["notify","off"],["background","off"]]);
    let card=evaluate("permCard()");
    const shown=html=>html.replace(/<details[\s\S]*?<\/details>/g,"");   // what is visible before 「怎么开」 is opened
    for (const label of ["需要你处理：3 项系统权限","<b>完全磁盘访问</b>：后台读不到你的文件夹","影响：后台起不来，收不到微信","<b>通知</b>：通知被关掉了","影响：有事找你时不会弹提醒",
      "<b>后台运行</b>：登录项里被关掉了","permGo('fda')","permGo('notify')","permGo('background')","已开启，检测","先收起"]) assert.ok(card.includes(label), label);
    assert.doesNotMatch(shown(card),/多半是|关掉再打开|挂起/, "diagnosis and steps only inside 怎么开");
    assert.match(card,/<summary>怎么开<\/summary><p class="d">后台读不到「清单」：读的时候被系统挂起，等不到结果，多半是完全磁盘访问失效。在「完全磁盘访问」里把「超级清单后台」关掉再打开。/);
    ob=evaluate('OB.find(o=>o.key==="perms").body()');
    assert.doesNotMatch(ob,/perm-bad|多半是|挂起|影响：/, "a new owner sees why and the buttons, not a diagnosis");
    assert.match(ob,/还有|没开的也可以先继续/);
    assert.match(evaluate('S.setTab="perm"; sysPage()'),/后台读不到你的文件夹[\s\S]*影响：后台起不来，收不到微信/, "设置 → 系统权限: the same two lines");
    // the background cannot start because it cannot read its folders: one item, not two
    evaluate(`S.shellPerm={...S.shellPerm,background:"off",background_detail:"后台任务自己起不来：每次启动都马上退出（最近一次退出码 1）"}; D.permissions.items[2].open="fda"`);
    card=evaluate("permCard()");
    assert.equal((card.match(/class="perm-i"/g)||[]).length,2, "完全磁盘访问 and the background merged, plus 通知");
    assert.ok(card.includes("<b>完全磁盘访问失效</b>：后台起不来，重启电脑后也不会自己恢复"));
    assert.ok(card.includes("影响：收不到微信，AI 进不了项目文件夹"), "the merged line already says the background does not start");
    assert.doesNotMatch(card,/permGo\('background'\)/);
    assert.match(card,/<summary>怎么开<\/summary><p class="d">[^<]*挂起[^<]*；后台任务自己起不来[^<]*。在「完全磁盘访问」里/);
    evaluate('S.permCheck={fda:{busy:true,waiting:true}}; permSettle("fda",true)');
    assert.equal(evaluate('S.permCheck.fda.error'),"检测完还是没开：后台读不到你的文件夹");
    evaluate('S.permCheck={}; S.permHide=true'); assert.equal(evaluate("permCard()"),"","put away for now");
    evaluate(`S.permHide=false; S.shellPerm=null; D.permissions={platform:"mac",items:[],off:[]}`);
    assert.match(evaluate('OB.find(o=>o.key==="perms").body()'),/不需要额外的系统权限/);
    evaluate('D.permissions={}');
  }
  // 超级清单账号: sign-in by region in the browser; signed out it runs as the free plan on this computer
  const cloudFree={servers:{},regions:{cn:"国内",global:"海外"},methods:{cn:[{provider:"dingtalk",name:"钉钉"},{provider:"feishu",name:"飞书"},{provider:"wecom",name:"企业微信"}],global:[{provider:"google",name:"Google"},{provider:"apple",name:"Apple"}]},
    logged_in:false,limits:{name:"免费版",wechat_conversations:5,monthly_meetings:10},usage:{wechat:{used:4,limit:5},meetings:{used:2,limit:10}},wechat_held:0,meetings_waiting:0};
  evaluate(`D.settings.cloud=${JSON.stringify(cloudFree)}`);
  assert.match(pane("account"),/账号服务尚未开通/); assert.doesNotMatch(pane("account"),/登录即表示/, "no sign-in, no line");
  evaluate('D.settings.cloud.servers={cn:true,global:true}; S.cloudMethods=Object.fromEntries(Object.entries(D.settings.cloud.methods).map(([r,ms])=>[r,ms.map(m=>({...m,configured:true,...(m.provider==="apple"?{browser:true,native:false}:{})}))])); S.cloudRegion="cn"');
  let acct = pane("account");
  for (const label of ["钉钉","飞书","企业微信","cloudLogin('cn','dingtalk')","国内","海外","登录后可使用超级清单"]) assert.ok(acct.includes(label), label);
  assert.doesNotMatch(acct,/本机号码|Google|退出登录/, "one region at a time; the phone-number sign-in is only on the phone");
  evaluate('S.cloudRegion="global"'); assert.match(pane("account"),/cloudLogin\('global','apple'\)/);
  // 用户协议、隐私政策: one quiet line under the sign-in list, opened in the system browser; no box to tick
  evaluate('D.settings.cloud.legal={terms:"https://hyperlist.example/terms",privacy:"https://hyperlist.example/privacy"}');
  acct = pane("account");
  assert.match(acct,/<p class="legal-line">登录即表示你同意<a href="https:\/\/hyperlist.example\/terms" target="_blank" rel="noopener">《用户协议》<\/a>和<a href="https:\/\/hyperlist.example\/privacy" target="_blank" rel="noopener">《隐私政策》<\/a><\/p>/);
  assert.doesNotMatch(acct,/type="checkbox"[^>]*协议/, "nothing to tick, nothing in the way");
  assert.match(evaluate("loginGatePage()"),/登录即表示你同意[\s\S]*《隐私政策》/,"dedicated login page shows agreements before onboarding");
  { // 资料跟着账号走：没有「确认资料归属」「请使用资料所属账号」；换账号时只显示正在打开这个账号自己的资料
    evaluate('S._keepGate=D.gate; S._keepST=globalThis.setTimeout; D.gate={allowed:false,state:"switch",message:"正在打开这个账号自己的资料…"}');
    evaluate('globalThis.setTimeout=(f)=>0');   // the page would start waiting for the background to come back
    const switching=evaluate("loginGatePage()");
    assert.match(switching,/正在打开你的资料/);
    assert.doesNotMatch(switching,/确认本机资料归属|请使用资料所属账号|claimLocalData/);
    evaluate('D.gate={allowed:false,state:"offline",message:"账号服务暂时无法连接"}');
    assert.match(evaluate("loginGatePage()"),/暂时无法验证登录[\s\S]*重试[\s\S]*退出登录/);
    assert.equal(evaluate('typeof onboardingActions.claimLocalData'),"undefined","no claim action is left");
    evaluate('D.gate=S._keepGate; globalThis.setTimeout=S._keepST');
  }
  evaluate('S.cloudLogin={provider:"apple"}'); assert.match(pane("account"),/等待浏览器授权[\s\S]*cloudCancel\(\)/); evaluate('S.cloudLogin=null');
  { // 专用登录页：Apple 官方样式按钮；没开通的登录方式整行不出现；邮箱验证码展开成表单
    evaluate('S._keepCloud=D.settings.cloud; S._keepM=S.cloudMethods; S._keepAuth=S._authUser; D.settings.cloud={...D.settings.cloud,servers:{cn:true},regions:{cn:"国内"}}; S._authUser=undefined; S.emailLogin=null; S.cloudMethods={cn:[{provider:"apple",configured:true,browser:true,native:false,name:"Apple"},{provider:"dingtalk",configured:false,name:"钉钉"},{provider:"email",configured:true,name:"邮箱"}]}');
    let gate=evaluate("loginGatePage()");
    assert.match(gate,/class="apple-btn"[^>]*onclick="cloudLogin\('cn','apple'\)"[\s\S]*通过 Apple 登录/);
    assert.doesNotMatch(gate,/专用账号/);
    evaluate('S.cloudMethods.cn.push({provider:"password",configured:true})');   // an older account service still listing it
    assert.doesNotMatch(evaluate("loginGatePage()"),/专用账号|type="password"/, "the release page never offers the developer sign-in");
    // 开发版（源码运行并打开开关）：后台下发 dev_login，登录页按需加载 ui/devlogin.js；一行标签对一个输入框
    evaluate(require("node:fs").readFileSync(require("node:path").join(__dirname,"../src/agent_matrix/app/ui/devlogin.js"),"utf8"));
    evaluate('D.settings.cloud={...D.settings.cloud,dev_login:true}');
    assert.match(evaluate("loginGatePage()"),/class="lnk quiet dev-login-open" onclick="[^"]*">使用专用账号登录<\/button>/);
    evaluate('S.devLoginRegion="cn"');
    const dev=evaluate("loginGatePage()");
    assert.match(dev,/<form class="dev-login" onsubmit="[^"]*">\s*<label for="dev-login-user">专用账号<\/label><input id="dev-login-user" name="username"[^>]*>\s*<label for="dev-login-pass">密码<\/label><input id="dev-login-pass" name="password" type="password" autocomplete="current-password"/);
    assert.doesNotMatch(dev,/<label>[^<]*<input|data-draft="dev-login-pass"|dev@hyperlist/, "each label sits beside its own field; the password is never kept as a draft");
    evaluate('S.devLoginRegion=null; delete globalThis.devLogin; S.cloudMethods.cn.pop()');
    assert.match(gate,/使用邮箱验证码登录/); assert.match(gate,/<h1>真正的AI待办，自动收，直接办。<\/h1>/); assert.doesNotMatch(gate,/登录后开始使用|登录超级清单/,"the slogan replaces the heading and its explanation"); assert.doesNotMatch(gate,/钉钉|暂未开通|灰色/, "a method that is not switched on is not shown at all");
    assert.match(gate,/登录即表示你同意/); assert.doesNotMatch(gate,/>跳过<|游客|先试用/);
    evaluate('S.cloudMethods={cn:[{provider:"apple",configured:false,name:"Apple"},{provider:"email",configured:true,name:"邮箱"}]}');
    gate=evaluate("loginGatePage()"); assert.doesNotMatch(gate,/Apple|apple-btn/, "Apple not available here: no row, not a disabled button"); assert.doesNotMatch(gate,/login-or/);
    evaluate('S.cloudMethods={cn:[{provider:"apple",configured:false}]}'); assert.match(evaluate("loginGatePage()"),/暂时没有可用的登录方式[\s\S]*重试/);
    evaluate('S.cloudMethods={cn:null}'); assert.match(evaluate("loginGatePage()"),/正在连接账号服务/);
    evaluate('S.cloudMethods={cn:[]}; S.cloudMethodsError={cn:"账号服务暂时无法连接，请稍后重试"}'); assert.match(evaluate("loginGatePage()"),/暂时连不上账号服务[\s\S]*重试/); evaluate('S.cloudMethodsError={}');
    evaluate('S.cloudMethods={cn:[{provider:"apple",configured:true,browser:true,name:"Apple"},{provider:"email",configured:true}]}; S.emailLogin={region:"cn"}');
    assert.match(evaluate("loginGatePage()"),/id="em-addr"/, "the email form opens in place");
    evaluate('S.emailLogin=null; D.settings.cloud=S._keepCloud; S.cloudMethods=S._keepM; S._authUser=S._keepAuth; delete S._keepCloud; delete S._keepM; delete S._keepAuth'); }
  let member = pane("member");
  for (const label of ["免费版","未登录","接入来源","本月自动收进","免费版与 Pro","手机 App","（开发中）","升级 Pro"]) assert.ok(member.includes(label), label);
  assert.doesNotMatch(member,/会议（本月）|微信会话|基础会员|高级会员/, "per-channel quotas and the old tiers are gone");
  assert.doesNotMatch(member,/AI 点数/, "points come with an account");
  evaluate('S.cloudDlg={kind:"plans"}'); const plans=evaluate("cloudDialog()");
  for (const label of ["升级 Pro","扫码加我微信，付款后开通","添加时发送你的账号 ID","接入来源","每月自动收进","（开发中）"]) assert.ok(plans.includes(label), label);
  assert.doesNotMatch(plans,/基础会员|高级会员|在线购买|立即支付/, "no online payment, no old tiers");
  assert.doesNotMatch(plans,/月付|年付/, "no price shown until the server gave one");
  evaluate('D.settings.cloud.membership={plan:"free",account_id:"acc-0000-1111",upgrade:{wechat_id:"",qr:"/upgrade/wechat-qr.jpg"},prices:{monthly_cny:29,yearly_cny:199}}');
  const upgrade=evaluate("cloudDialog()");
  for (const label of ["月付 ¥29","年付 ¥199","约 ¥16.6/月","推荐","/upgrade/wechat-qr.jpg","acc-0000-1111","复制账号 ID"]) assert.ok(upgrade.includes(label), label);
  evaluate('D.settings.cloud.membership={plan:"free",account_id:"acc-0000-1111",upgrade:{wechat_id:"",qr:""}}');
  assert.match(evaluate("cloudDialog()"),/联系方式即将提供/, "no QR and no id: say so, never blank");
  evaluate('D.settings.cloud.membership=undefined');
  evaluate('S.cloudDlg=null');
  assert.match(pane("devices"),/登录后可管理/);
  const signedIn={...cloudFree,servers:{cn:true},logged_in:true,region:"cn",provider:"dingtalk",provider_name:"钉钉",label:"钉钉账号",device_id:"d1",plan:"pro",plan_name:"Pro",trial:true,days_left:12,
    membership:{plan:"pro",name:"Pro",max_sources:null,wechat_allowed:true,sources:{connected:[{kind:"feishu",name:"飞书",allowed:true},{kind:"wechat",name:"微信",allowed:true}],limit:null,selection_required:false,wechat_locked:false},intake:{limit:null,used:42,full:false},account_id:"acc-0000-1111",upgrade:{wechat_id:"",qr:""}},
    limits:{name:"Pro",wechat_conversations:null,monthly_meetings:null},usage:{wechat:{used:7,limit:null},meetings:{used:3,limit:null}},credits:{remaining:900,limit:1000,used:100},
    devices:[{id:"d1",kind:"desktop",name:"工作电脑",online:true},{id:"m1",kind:"mobile",name:"虚构的手机",online:false,last_seen:"2026-11-28T08:00:00Z"},{id:"old",kind:"mobile",name:"已下线",revoked_at:"2026-11-01T00:00:00Z"}]};
  evaluate(`D.settings.cloud=${JSON.stringify(signedIn)}`);
  acct = pane("account");
  for (const label of ["钉钉账号","钉钉 · 国内","手机扫码登录","显示二维码","退出登录","账号 ID","acc-0000-1111","复制"]) assert.ok(acct.includes(label), label);
  assert.doesNotMatch(acct,/token|cloudLogin\(/i);
  member = pane("member");
  for (const label of ["Pro","试用剩余 12 天","2 种 · 不限","42 件 · 不限","AI 点数","余额 900"]) assert.ok(member.includes(label), label);
  assert.match(member,/购买 Pro/);
  assert.match(evaluate("upgradeDialog()"),/购买 Pro/);
  evaluate("D.settings.cloud.trial=false");
  assert.match(pane("member"),/续费/); assert.match(evaluate("upgradeDialog()"),/续费/);
  evaluate("D.settings.cloud.trial=true");
  let devs = pane("devices");
  for (const label of ["工作电脑","这台电脑","虚构的手机","手机 · 最近在线","添加手机","管理"]) assert.ok(devs.includes(label), label);
  assert.doesNotMatch(devs,/已下线/, "a device kicked out is not listed");
  evaluate('S.cloudDlg={kind:"device",id:"m1"}'); assert.match(evaluate("cloudDialog()"),/value="虚构的手机"[\s\S]*cloudRemove\('m1',false\)[\s\S]*cloudRename\('m1'\)/);
  evaluate('S.cloudDlg={kind:"qr",q:{id:"q1",status:"scanned",device_name:"虚构的手机",confirmation_code:"123456",svg:"<svg></svg>"}}');
  assert.match(evaluate("cloudDialog()"),/「虚构的手机」请求登录[\s\S]*123 456[\s\S]*不是我，取消[\s\S]*确认登录/);
  // 免费版：自动收进满 30 件的弱提示、来源超出时选择保留、微信仅 Pro、升级弹窗
  { const free=(m)=>`D.settings.cloud={...${JSON.stringify(signedIn)},plan:"free",plan_name:"免费版",trial:false,days_left:null,membership:${JSON.stringify(m)}}`;
    const base={plan:"free",name:"免费版",max_sources:2,wechat_allowed:false,account_id:"acc-0000-1111",upgrade:{wechat_id:"",qr:"/upgrade/wechat-qr.jpg"},prices:{monthly_cny:29,yearly_cny:199}};
    evaluate(free({...base,sources:{connected:[{kind:"feishu",name:"飞书",allowed:true},{kind:"mail",name:"邮箱",allowed:true}],limit:2,selection_required:false,wechat_locked:false,full:true},intake:{limit:30,used:12,full:false}}));
    let mem=pane("member");
    for (const label of ["免费版","2 / 2","12 / 30","免费版与 Pro","升级 Pro","已用完"]) assert.ok(mem.includes(label), label);
    assert.equal(evaluate("quotaCard()"),"","nothing in the way while there is room");
    evaluate(free({...base,sources:{connected:[],limit:2,selection_required:false,wechat_locked:false,full:false},intake:{limit:30,used:30,full:true}}));
    assert.match(evaluate("quotaCard()"),/本月自动收进已满 30 件，升级 Pro 继续；已读到的消息会在升级后自动补上/);
    assert.match(pane("member"),/本月自动收进已满 30 件[\s\S]*已读到的消息会保留，升级后自动补上；手动新建不受限/);
    evaluate(free({...base,sources:{connected:[{kind:"feishu",name:"飞书",allowed:false},{kind:"mail",name:"邮箱",allowed:false},{kind:"jira",name:"Jira",allowed:false},{kind:"wechat",name:"微信",allowed:false}],limit:2,selection_required:true,wechat_locked:true,full:false},intake:{limit:30,used:3,full:false}}));
    assert.match(evaluate("quotaCard()"),/来源超出免费版[\s\S]*mbPickSources\(\)/);
    mem=pane("member"); for (const label of ["来源超出免费版","授权和数据都保留"]) assert.ok(mem.includes(label), label);
    assert.ok(!mem.includes("微信仅 Pro"), "WeChat-only-Pro is not listed on the member page; it is only marked where WeChat is bound");
    assert.match(evaluate('S.setTab="member"; sysPage()').split('class="set-pane"')[0],/来源超出免费版/);
    evaluate("mbPickSources()"); assert.deepEqual(plain("S.cloudDlg.keep"),[], "nothing is kept until the owner picks");
    let dlg=evaluate("cloudDialog()"); assert.doesNotMatch(dlg,/微信/, "WeChat is not one of the choices");
    evaluate('mbToggle("feishu"); mbToggle("mail"); mbToggle("jira")'); assert.deepEqual(plain("S.cloudDlg.keep"),["feishu","mail"], "never more than the plan allows");
    dlg=evaluate("cloudDialog()"); assert.match(dlg,/已选 2 \/ 2/); assert.match(dlg,/<input type="checkbox"  disabled onchange="mbToggle\('jira'\)/);
    evaluate("mbToggle('mail')"); assert.deepEqual(plain("S.cloudDlg.keep"),["feishu"]);
    // 来源明细：在读/暂停原因、选保留哪几种、默认已保留提示、列表上的一句可点提示
    evaluate(free({...base,sources:{connected:[{kind:"feishu",name:"飞书",allowed:true},{kind:"mail",name:"邮箱",allowed:true},{kind:"jira",name:"Jira",allowed:false},{kind:"wechat",name:"微信",allowed:false}],detail:[{kind:"feishu",name:"飞书",reading:true,paused:null},{kind:"mail",name:"邮箱",reading:true,paused:null},{kind:"jira",name:"Jira",reading:false,paused:"over_limit"},{kind:"wechat",name:"微信",reading:false,paused:"wechat_pro_only"}],choose_count:2,default_applied:true,limit:2,selection_required:false,wechat_locked:true,full:true},intake:{limit:30,used:3,full:false}}));
    mem=pane("member");
    for (const label of ["已接入的来源","正在读取","已暂停 · 超出免费版","已先帮你保留最早接入的 2 种，可以改","选择保留的 2 种","2 / 2"]) assert.ok(mem.includes(label), label);
    assert.match(evaluate("quotaCard()"),/Jira 因免费版来源上限已暂停读取[\s\S]*去选择/);
    assert.ok(!evaluate("quotaCard()").includes("微信仅 Pro")&&!mem.includes("已暂停 · 微信"),"no WeChat line in the sources list or on the items page");
    // 微信仅 Pro：只在微信绑定处一个小「Pro」，点了才说明并给升级入口
    assert.match(evaluate('OB.find(o=>o.key==="tools").body(D.settings,D.system)'),/微信<small class="beta-tag pro">Pro<\/small>[\s\S]*onclick="wxProHint\(\)"|onclick="wxProHint\(\)"[\s\S]*微信<small class="beta-tag pro">Pro<\/small>/);
    evaluate("wxProHint()"); assert.equal(evaluate("S.cloudDlg.kind"),"plans"); assert.doesNotMatch(evaluate("cloudDialog()"),/<span>微信<\/span>/,"the upgrade comparison has no WeChat line");
    evaluate("mbPickSources()"); assert.deepEqual(plain("S.cloudDlg.keep"),["feishu","mail"]);
    evaluate(`S.cloudDlg=null; D.settings.cloud=${JSON.stringify(signedIn)}`); }
  // Windows 版：不显示会员页、价格、升级入口、「仅 Pro」文案；额度照常生效，被拒绝只说「当前额度不支持」
  { const win=(m)=>`D.settings.cloud={...${JSON.stringify(signedIn)},windows_edition:true,membership:${JSON.stringify(m)}}`;
    const base={plan:"free",name:"免费版",max_sources:2,wechat_allowed:false,windows_edition:true};
    const sys=()=>evaluate('S.setTab="ai"; sysPage()'), all=()=>[sys(),evaluate("quotaCard()"),evaluate("cloudDialog()"),evaluate('S.setTab="member"; sysPage()')].join("\n");
    evaluate(win({...base,sources:{connected:[{kind:"feishu",name:"飞书",allowed:true},{kind:"wechat",name:"微信",allowed:false}],detail:[{kind:"feishu",name:"飞书",reading:true,paused:null},{kind:"wechat",name:"微信",reading:false,paused:"quota"}],limit:2,choose_count:2,selection_required:false,wechat_locked:true,full:false},intake:{limit:30,used:30,full:true}}));
    assert.doesNotMatch(sys(),/我的会员/, "no membership entry in the settings menu");
    assert.match(evaluate("quotaCard()"),/微信 当前额度不支持，已暂停读取/);
    evaluate(win({...base,sources:{connected:[{kind:"feishu",name:"飞书",allowed:true}],detail:[{kind:"feishu",name:"飞书",reading:true,paused:null}],limit:2,choose_count:2,selection_required:false,wechat_locked:false,full:false},intake:{limit:30,used:30,full:true}}));
    assert.match(evaluate("quotaCard()"),/本月自动收进已满 30 件，已读到的消息会保留，下个月自动补上/);
    evaluate(win({...base,sources:{connected:[{kind:"feishu",name:"飞书",allowed:false},{kind:"mail",name:"邮箱",allowed:false},{kind:"jira",name:"Jira",allowed:false}],limit:2,choose_count:2,selection_required:true,wechat_locked:false,full:false},intake:{limit:30,used:1,full:false}}));
    assert.match(evaluate("quotaCard()"),/当前额度不支持更多来源[\s\S]*mbPickSources\(\)/);
    evaluate("mbPickSources()"); assert.match(evaluate("cloudDialog()"),/当前额度最多读取 2 种来源/);
    for (const text of [evaluate("quotaCard()"),evaluate("cloudDialog()"),evaluate('S.setTab="member"; sysPage()'),sys()]) assert.doesNotMatch(text,/升级|Pro\b|免费版|会员|价格|充值|扫码加我微信/, "nothing about plans on Windows");
    evaluate(`S.cloudDlg=null; D.settings.cloud=${JSON.stringify(signedIn)}`); }
  // over the WeChat quota: a card, and the owner picks which to keep (no more than the plan allows)
  evaluate('D.settings.cloud.wechat_held=2; S.cloudDlg={kind:"wechat",w:{limit:2,used:2,chats:[{id:"a",name:"虚构群甲",allowed:true},{id:"b",name:"虚构群乙",allowed:true},{id:"c",name:"虚构好友",allowed:false,held:true}],other:0},keep:["a","b"]}');
  assert.match(evaluate("quotaCard()"),/2 个微信会话超出额度/);
  let wxPick = evaluate("cloudDialog()");
  assert.match(wxPick,/已选 2 \/ 2/); assert.match(wxPick,/<input type="checkbox"  disabled onchange="cloudWxToggle\(&quot;c&quot;\)/, "the plan is full: the third cannot be ticked");
  evaluate('cloudWxToggle("b"); cloudWxToggle("c")'); assert.deepEqual(plain("S.cloudDlg.keep"),["a","c"]);
  assert.match(evaluate('S.setTab="member"; sysPage()').split('class="set-pane"')[0],/我的会员<\/span><span class="val">Pro · 微信超出额度/);
  evaluate('S.cloudDlg=null; D.settings.cloud.wechat_held=0'); assert.equal(evaluate("quotaCard()"),"");
  evaluate('S.ob={step:1,started:true}'); let obAcct = evaluate("accountPage()");
  assert.match(obAcct,/钉钉账号[\s\S]*退出登录/);
  evaluate(`D.settings.cloud=${JSON.stringify({...cloudFree,servers:{cn:true}})}`); obAcct = evaluate("loginGatePage()");
  assert.match(obAcct,/cloudLogin\('cn','feishu'\)/);assert.doesNotMatch(obAcct,/>跳过</,"login cannot be skipped");
  // 邮箱验证码登录: only when the server can send the code; email → code (60 s before another) → sign in
  evaluate(`D.settings.cloud=${JSON.stringify({...cloudFree,servers:{cn:true}})}; S.ob=null; S.cloudMethods={cn:[]}; S.emailLogin=null`);
  assert.doesNotMatch(pane("account"),/用验证码登录/, "the server has no email sign-in: nothing shown");
  evaluate('S.cloudMethods={cn:[{provider:"feishu"},{provider:"email",name:"邮箱"}]}');
  acct = pane("account");
  assert.match(acct,/<b>邮箱<\/b><small>用验证码登录<\/small>[\s\S]*S.emailLogin=\{region:'cn'\}/);
  evaluate('S.emailLogin={region:"cn"}'); acct = pane("account");
  // 新账号送的 Pro 试用：弹一次「送你 N 天 Pro 试用」，只有「知道了」，同一账号同一台电脑不再弹
  evaluate(`globalThis.localStorage=(()=>{const m={};return {getItem:k=>m[k]??null,setItem:(k,v)=>{m[k]=String(v)}};})(); var keepCloud=D.settings.cloud, keepOb=S.ob; S.ob=null; S.dlg=null; D.settings.cloud={...(keepCloud||{}),logged_in:true,trial:true,days_left:1,trial_days:3,trial_ends_at:"2026-12-03T12:00:00Z",user_tail:"a1b2",device_id:"d1"}; trialNotice()`);
  assert.match(evaluate("S.dlg.body"), /送你 3 天 Pro 试用，12 月 3 日到期/); assert.ok(evaluate("S.dlg.alert")); assert.equal(evaluate("S.dlg.confirmText"), "知道了"); assert.match(evaluate("renderDialog.toString()"), /d\.alert\?"":/, "an alert dialog has no 取消 button");
  evaluate("S.dlg=null; trialNotice()"); assert.equal(evaluate("S.dlg"), null, "shown once per account on this computer");
  evaluate("D.settings.cloud=keepCloud; S.ob=keepOb; S.dlg=null");
  assert.match(acct,/id="em-addr" type="email"[\s\S]*id="em-send"[^>]*>获取验证码</); assert.doesNotMatch(acct,/id="em-addr"[^>]*onkeydown/, "Enter in the email box never sends a code: only the button does"); assert.doesNotMatch(acct,/id="em-code"/, "the code box comes once a code was sent");
  evaluate('S.emailLogin={region:"cn",addr:"wang@example.com",sent:true,until:Date.now()+60000,msg:"验证码已发到 wang@example.com，5 分钟内有效"}'); acct = pane("account");
  assert.match(acct,/id="em-send"[^>]* disabled [^>]*>60 秒后重发</); assert.match(acct,/id="em-code"[^>]*maxlength="6"[\s\S]*cloudEmailLogin\(\)">登录/);
  assert.match(acct,/id="em-hint"[^>]*>没收到？看看垃圾邮件，或 \d+ 秒后重发</);
  assert.match(acct,/验证码已发到 wang@example.com/);
  evaluate('S.emailLogin.until=0'); assert.match(pane("account"),/id="em-send" class="btn"  onclick="cloudEmailCode\(\)">重新发送</);
  assert.match(pane("account"),/id="em-hint"[^>]*>没收到？看看垃圾邮件，或<button[^>]*onclick="cloudEmailCode\(\)">重新发送</);
  evaluate('S.emailLogin={region:"cn"}; S.ob={step:1,started:true}'); assert.match(evaluate("loginGatePage()"),/真正的AI待办，自动收，直接办。[\s\S]*id="em-addr"/, "email is available before onboarding");
  evaluate('S.ob=null; S.emailLogin=null; S.cloudMethods=null; delete D.settings.cloud');
  // 你主要做什么: one line in the owner's own words, no fixed roles; a guess by 小清 says so
  evaluate(`D.settings.positioning={text:"产品",by:"AI"}`);
  await evaluate("obRole('  做产品，负责 会员和增长 ')"); assert.deepEqual(plain("D.settings.positioning"), {text:"做产品，负责 会员和增长",by:"本人"});
  assert.match(evaluate('S.memTab="about"; memPage()'), /核心职责[\s\S]*value="做产品，负责 会员和增长"/, "and it can be changed later, in 关于你");
  evaluate("S.ob=null");
  // 在等的事: what happened sits on top with one action; what is still waited for folds into one line
  evaluate(`D.items.push({n:812,rid:"recW",title:"上线新版（虚构）",status:"卡住",who:"我"}); D.reminders=[
    {id:1,kind:"wait",wait_for:"App 审核通过",then_do:"告诉马豪铭可以上线了",person:"马豪铭",n:812,title:"上线新版（虚构）",days:3,source:"卡住",status:"hit",hit:{where:"邮件 App Store",at:"2026-11-29 15:02",quote:"您的 App 已通过审核"}},
    {id:2,kind:"wait",wait_for:"周五的投放数据",then_do:"再定：定价方案",person:"",n:null,days:5,due:"2026-11-20",late:true,source:"会议",status:"open"},
    {id:3,kind:"watch",wait_for:"王总回复了报价",then_do:"跟进报价",person:"王总",days:1,source:"盯着",status:"open"}]`);
  let waits = evaluate("waitBlock()");
  assert.match(waits,/在等的事[\s\S]*1 件已发生/);
  assert.ok(waits.indexOf("App 审核通过") < waits.indexOf("还在等 1 件"), "what happened first");
  assert.match(waits,/→ 告诉马豪铭可以上线了[\s\S]*邮件 App Store · 11-29 15:02[\s\S]*remAct\(1,'done'\)">已告知/);
  assert.doesNotMatch(waits,/王总回复了报价/, "a client watch lives on the client's page, not in today's list");
  assert.doesNotMatch(waits,/帮我起草消息|还没好/, "the rest is in the expansion");
  evaluate("S.remOpen=1"); waits = evaluate("waitBlock()");
  assert.match(waits,/您的 App 已通过审核[\s\S]*remDraft\(1\)">帮我起草消息[\s\S]*remAct\(1,'notyet'\)">还没好/);
  evaluate("S.remOpen=null");
  assert.match(evaluate('S.listSplit="need"; S.dim="recent"; allPage()'),/waiting-button/);
  const about = evaluate("aboutCard(byN(812))");
  assert.match(about,/<section class="about">[\s\S]*class="about-wait"><span class="k">在等<\/span>[\s\S]*App 审核通过[\s\S]*<\/section>/, "在等 is inside 这件事");
  assert.doesNotMatch(about,/openItem\(812\)/, "no link to the item it is already in");
  evaluate("D.reminders=[]"); assert.match(evaluate("aboutCard(byN(812))"),/等某件事后提醒我/);
  evaluate("S.remAdd={n:812}"); assert.match(evaluate("aboutCard(byN(812))"),/rem-w-i812[\s\S]*然后做什么（选填）[\s\S]*type="date"/);
  evaluate("S.remAdd=null");
  evaluate(`D.reminders=[{id:3,kind:"watch",wait_for:"王总回复了报价",then_do:"跟进报价",person:"王总",days:1,source:"盯着",status:"open"}]`);
  const watched = evaluate(`watchPart({name:"王总",dates:[{id:"d1",what:"合同到期",date:"2027-01-31",yearly:false,remind:[7],on:true,next:"2027-01-31",left:65}]},true)`);
  for (const label of ["盯着","王总回复了报价","→ 跟进报价","合同到期","＋ 盯一件事","签了合同","提到续费或抱怨","askDates"]) assert.ok(watched.includes(label), label);
  assert.doesNotMatch(watched,/＋ 回复了报价/, "a preset already watched is not offered again");
  assert.doesNotMatch(evaluate(`watchPart({name:"李工",dates:[]},false)`),/签了合同|askDates/, "a colleague: no client presets or dates");
  evaluate("D.reminders=[]; D.items=D.items.filter(i=>i.n!==812)");
  // a newer version: one button, and a mark in the sidebar; a copy under development says why it does not update itself
  evaluate('D.system.update={current:"0.4.0",latest:"0.4.1",newer:true,can:true,kind:"client",checked:"11-20 12:00"}');
  let up = pane("update");
  for (const label of ["当前版本　0.4.0","updateNow()","更新到 0.4.1","检查更新","本地数据不受影响"]) assert.ok(up.includes(label), label);
  assert.match(evaluate('S.setTab="update"; sysPage()').split('class="set-pane"')[0],/版本与更新<\/span><span class="val">有新版 0.4.1/);
  assert.match(evaluate("sideHTML()"),/title="有新版本 0.4.1">更新</);
  evaluate('D.system.update={current:"0.4.1",latest:"0.4.1",newer:false,can:false,kind:"git",why:"这份是开发中的版本"}');
  up = pane("update"); assert.match(up,/已是最新/); assert.doesNotMatch(up,/updateNow/); assert.match(up,/开发中的版本/);
  assert.doesNotMatch(evaluate("sideHTML()"),/>更新</);
  evaluate('D.system.update={current:"0.4.0",latest:"0.4.1",newer:true,can:true,doing:"正在下载 0.4.1…"}'); assert.match(pane("update"),/正在下载 0\.4\.1…/);
  evaluate('D.system.update=null');
  // deliverables: each version can be corrected or removed, one can be added; the item follows the newest
  const keepD = evaluate("JSON.stringify([D.items,D.deliverables,D.threads])");
  evaluate('D.items=[{n:9,title:"写方案",status:"待验收",who:"AI",url:"https://x/docx/AI"}]; D.deliverables={9:[{v:1,at:"11-20 10:00",summary:"AI 写的",url:"https://x/docx/AI"}]}; D.threads={9:[]}; S.dvEdit=null');
  evaluate('D.judgments={9:{decision:"prep",reason:"要在后台改",reach:{can:"tool",does:"写好配置和步骤",left:"你在后台改"}}}');
  assert.match(evaluate("nextCard(byN(9))"), /缺少权限或工具，需你操作，小清跟进[\s\S]*AI 负责：写好配置和步骤[\s\S]*待补齐：你在后台改/, "how far the AI can take it, said before it starts");
  evaluate('byN(9).status="进行中"; byN(9).work={kind:"方案",lessons:["没写成本","太长了"]}');
  assert.match(evaluate("nextCard(byN(9))"), /同类事项历史退回记录[\s\S]*没写成本[\s\S]*本次执行将重点规避/, "what was sent back before, said before the AI starts");
  evaluate('byN(9).status="待验收"; delete byN(9).work');
  evaluate("D.judgments={}");
  let dv = evaluate("nextCard(byN(9))");
  for (const label of ["v1","AI 写的","打开文档 ↗","全部版本（1）","dvOpen(9,1)","编辑","删除","＋ 手动添加版本","通过"]) assert.ok(dv.includes(label), label);
  assert.doesNotMatch(dv, /<details class="nc-vers" open/, "the versions are folded away");
  evaluate('S.dvEdit={n:9,v:1}'); assert.match(evaluate("nextCard(byN(9))"),/<details class="nc-vers" open[\s\S]*id="dv-url"[^>]*value="https:\/\/x\/docx\/AI"/);
  await evaluate('dvSend(9,{op:"edit",v:1,url:"https://x/docx/MINE",summary:"我自己建的"},"改好了")');
  assert.deepEqual(plain("[D.deliverables[9][0].url,D.deliverables[9][0].summary,byN(9).url,S.dvEdit]"),["https://x/docx/MINE","我自己建的","https://x/docx/MINE",null]);
  await evaluate('dvSend(9,{op:"add",url:"https://x/docx/V2",summary:""},"加上了")');
  assert.deepEqual(plain("[D.deliverables[9].map(v=>v.v),byN(9).url]"),[[1,2],"https://x/docx/V2"]);
  await evaluate('dvSend(9,{op:"remove",v:2},"删掉了")'); await evaluate('dvSend(9,{op:"remove",v:1},"删掉了")');
  assert.deepEqual(plain("[D.deliverables[9],byN(9).url]"),[[],null]); assert.doesNotMatch(evaluate("nextCard(byN(9))"),/nc-vers|nc-dv/);
  assert.match(evaluate('S.chip={n:9,kind:"add"}; itemView(byN(9))'),/S\.chip=null;dvOpen\(9,0\)">交付链接/, "adding a deliverable is in the 「＋」 menu of the detail head"); evaluate("S.chip=null");
  // 详情页的规矩：× 在最右；没有「问小清」按钮（下面的输入框就是小清）；没填的字段不显示（不再有「未设置」）；属性一行灰字末尾一个「＋」
  { const w0 = evaluate("window.innerWidth"); evaluate("window.innerWidth=1280");
    const v = evaluate("itemView(byN(9))"), top = v.slice(0, v.indexOf("</div>")); evaluate(`window.innerWidth=${w0}`);
    assert.ok(top.lastIndexOf("d-close") > top.indexOf("d-done"), "× is the rightmost thing in the top row");
    assert.doesNotMatch(v, /d-ask-btn|未设置|写下这件事要做什么/);
    assert.match(v, /class="d-chips dmeta"[\s\S]*?class="dm add"/);
    assert.match(v, /class="d-decide amber delivery-review"[\s\S]*?通过/, "a decision is one card with its buttons"); }
  // another app for one item: offered there, and the usual one in settings is not what changes
  evaluate('D.settings={pickup_app:"cindy",apps:{cindy:true,claude:true,"terminal-codex":true,"terminal-claude":false}}; S.pickApp=null');
  assert.match(evaluate("sessionsTab(byN(9))"),/S\.pickApp=9;render\(\)">切换应用/); assert.doesNotMatch(evaluate("sessionsTab(byN(9))"),/go\('sys'\)/);
  const finishedChat = {driver:"Cindy", job:"finished-job", status:"done", can_open:true};
  const finishedItem = {...evaluate("byN(9)"),status:"完成",sessions:[finishedChat]};
  const reopen = evaluate("S.tab='source'; itemView("+JSON.stringify(finishedItem)+")");
  assert.match(reopen,/data-job="finished-job"[^>]+openSession\(this.dataset.job,true\)">继续原对话/);
  const roundList = {...finishedItem,sessions:[finishedChat,{...finishedChat,job:"older-job"}]};
  // 「在 X 中接着聊」: one button, named after where it really opens; nothing when nothing here can open it
  for (const [w,label] of [["chatgpt","在 ChatGPT 中接着聊 ↗"],["claude","在 Claude 中接着聊 ↗"],["cindy","在 Cindy 中接着聊 ↗"],["terminal","在终端中接着聊 ↗"]])
    assert.match(evaluate(`chatOnBtn({job:"j1",can_open:true,open_with:"${w}"})`), new RegExp(`data-job="j1"[^>]*continueChat\\(this.dataset.job\\)">${label}<`), w);
  assert.equal(evaluate('chatOnBtn({job:"j1",can_open:true,open_with:""})'), "", "nothing here opens it: no button");
  assert.match(evaluate('chatOnBtn({id:"j2",can_open:true,open_with:"chatgpt"},"xs-chat",true)'), /data-job="j2"[^>]*>接着聊 ↗</, "小清's narrow list: the row already says which AI");
  { const it={...finishedItem,status:"进行中",who:"AI",sessions:[{...finishedChat,open_with:"chatgpt",engine:"gpt"}]};
    const v=evaluate("S.tab=null; itemView("+JSON.stringify(it)+")");
    assert.ok(v.indexOf("在 ChatGPT 中接着聊 ↗")>0 && v.indexOf("在 ChatGPT 中接着聊 ↗")<v.indexOf('class="stage"')+3000 && v.indexOf("在 ChatGPT 中接着聊 ↗")<v.indexOf('class="info-tabs"'),
      "the original conversation is on the first screen, beside the progress"); }
  const chooser = evaluate("sessionsTab("+JSON.stringify(roundList)+")");
  assert.ok(chooser.indexOf("继续原对话") < chooser.indexOf("pickUp("));
  assert.match(chooser,/data-job="older-job"/);
  evaluate('S.pickApp=9'); let apps = evaluate("sessionsTab(byN(9))");
  for (const label of ["仅本次生效，不影响默认应用","pickUp(9,'claude')","pickUp(9,'terminal-codex')"]) assert.ok(apps.includes(label), label);
  assert.doesNotMatch(apps,/pickUp\(9,'cindy'\)|terminal-claude/); assert.equal(evaluate("D.settings.pickup_app"),"cindy");
  evaluate(`[D.items,D.deliverables,D.threads]=${keepD}; D.settings={}; S.pickApp=null`);
  // a problem can be written down from anywhere, and they are handed in together
  evaluate('D.bugs=[]; S.bugging=null');
  assert.doesNotMatch(evaluate("sideHTML()"),/反馈问题|bug-link/, "feedback left the sidebar");
  evaluate('D.build={version:"0.9.1",commit:"abc1234",system:"macOS 15.1"}');
  const mail=evaluate("feedbackMailto()"), q=new URL(mail);
  assert.equal(q.protocol,"mailto:"); assert.equal(q.pathname,"ppt1748@gmail.com");
  assert.equal(q.searchParams.get("subject"),"超级清单反馈 · v0.9.1");
  assert.match(q.searchParams.get("body"),/^\n\n\n---\n版本：v0.9.1\n构建：abc1234\n系统：macOS 15.1\n当前页面：/);
  assert.doesNotMatch(mail,/[ \n]/, "fully percent-encoded");
  evaluate('S.bugging={}'); assert.match(evaluate("bugView()"),/id="bug-text"/);
  evaluate('S.bugging=null; D.bugs=[{id:2,at:"11-20 15:20",text:"更新一直转圈",status:"open"},{id:1,at:"11-20 15:14",text:"窗口太窄",status:"sent"}]');
  assert.doesNotMatch(evaluate("sideHTML()"),/已记 1 条/, "no recorded-count form link in the sidebar any more; old records stay in 设置");
  let bugs = pane("bugs");
  for (const label of ["1 条待提交","更新一直转圈","窗口太窄","已提交","bugHandIn('copy')","bugHandIn('github')","bugOp({remove:2})"]) assert.ok(bugs.includes(label), label);
  assert.match(evaluate('S.setTab="bugs"; sysPage()').split('class="set-pane"')[0],/问题反馈<\/span><span class="val">1 条待提交/);
  await evaluate("bugOp({remove:2})"); assert.doesNotMatch(pane("bugs"),/bugHandIn/);
  evaluate('D.bugs=null');
  // an update that never landed says so instead of spinning for ever
  evaluate('D.system.update={current:"0.4.2",latest:"0.4.6",newer:true,can:true,failed:"更新没有完成。再点一次试试"}');
  assert.match(pane("update"),/更新没有完成/); assert.match(pane("update"),/onclick="updateNow\(\)">更新到 0\.4\.6/);
  evaluate('D.system.update=null');
  // Feishu connected on paper but unreadable: it is a step, with the reason, wherever "connected" was shown
  evaluate('D.settings={engine:"codex",intake_mode:"all",me:{name:"王小明"},engine_tests:{codex:{ok:true,at:"x"}}}; D.system={listener:"运行中",engines:{codex:true},record:{feishu_ready:true,mode:"feishu",feishu_broken:{why:"飞书登录过期了，要重新登录一次",since:"11-20 14:36"}},store:{local:true},here:{platform:"windows",client:true}}');
  assert.deepEqual(plain("setupProblems().map(x=>x.key)"),["feishu"]);
  for (const label of ["还需完成 1 项配置","飞书登录过期了","11-20 14:36","暂无法同步"]) assert.ok(evaluate("checkList()").includes(label), label);
  assert.match(pane("tool"),/飞书读取异常/); assert.match(evaluate('(S.view="all",S.listSplit="need",S.dim="type",allPage())'),/有 1 件事要你处理/);
  assert.match(evaluate('S.setTab="tool"; sysPage()').split('class="set-pane"')[0],/飞书（无法读取）/);
  evaluate('D.system.record.feishu_broken=null'); assert.deepEqual(plain("setupProblems()"),[]); assert.doesNotMatch(pane("tool"),/飞书读取异常/);
  // 数据接入：折叠式来源卡——接好且正常的默认收起（只看状态），未接入/异常的默认展开，点一下能展开或收起
  // 邮箱一键授权：Gmail / Outlook 选中后是一个「用 Google / 微软账号授权」按钮；没开通时 Gmail 退回应用专用密码，Outlook 说明还没开通
  const P = {gmail:{name:"Gmail",code:"应用专用密码",oauth:"google",steps:"…",help:""},outlook:{name:"Outlook / Hotmail",code:"",oauth:"microsoft",steps:"",help:""},qq:{name:"QQ 邮箱",code:"授权码",steps:"…",help:""},other:{name:"其他邮箱",code:"密码或授权码",steps:"",help:""}};
  const mailWith = (oauth, form) => evaluate(`S.mailForm=${JSON.stringify(form)}; mailRows({mail:{enabled:false,accounts:[],presets:${JSON.stringify(P)},oauth:${JSON.stringify(oauth)}}})`);
  let mf = mailWith({google:true,microsoft:true},{provider:"gmail"});
  assert.match(mf,/mailOauth\('google'\)">用Google账号授权/); assert.match(mf,/改用应用专用密码/); assert.doesNotMatch(mf,/id="mail-pass"/);
  assert.match(mailWith({google:true,microsoft:true},{provider:"gmail",useCode:true}),/id="mail-pass"/, "Gmail can still use an app password");
  assert.match(mailWith({google:true,microsoft:true},{provider:"outlook"}),/mailOauth\('microsoft'\)">用微软账号授权/);
  assert.match(mailWith({google:true,microsoft:true},{provider:"gmail",oauthWait:"s1"}),/完成后这里会自动接入/);
  assert.match(mailWith({google:false,microsoft:false},{provider:"gmail"}),/id="mail-pass"/, "not opened yet: the app password way");
  assert.match(mailWith({google:false,microsoft:false},{provider:"outlook"}),/还没开通/);
  assert.match(mailWith({google:true},{provider:"qq"}),/id="mail-pass"/, "QQ / 163 keep the 授权码");
  evaluate('S.mailForm=null');
  evaluate('S.srcOpen={}; D.settings={sources:{}}; D.system={record:{feishu_ready:true},slack:{team:"t"},wechat:{},jira:null,mail:{}}');
  const raw = evaluate('S.setTab="tool"; sysPage()');
  assert.match(raw,/class="src-card/); assert.match(raw,/class="src-head"/, "每个来源一张可折叠卡");
  assert.ok(raw.includes("飞书</span>")&&raw.includes("已接入"), "接好的飞书显示状态");
  assert.match(raw,/toggleSrc\('wechat'/, "点卡头可展开/收起");
  // 一份列表、一种卡片：按用途分组（聊天与邮件、会议与日历、任务、客户、笔记），组内已接入的在前；不再分「已接入 / 更多可接入」两段
  assert.doesNotMatch(raw,/更多可接入|日历、客户与笔记|src-monogram/, "no second list or second style");
  assert.ok(raw.indexOf(">聊天与邮件<")>=0 && raw.indexOf(">任务<")>raw.indexOf(">聊天与邮件<"), "grouped by what the source is for");
  assert.match(raw,/>聊天与邮件<\/span><span class="cnt"[^>]*>2\/7</, "the group says how many of its sources are connected");
  assert.ok(raw.indexOf('data-src="slack"')<raw.indexOf('data-src="wechat"'), "connected ones first within a group");
  assert.ok(raw.indexOf('data-src="feishu"')>=0 && raw.indexOf('data-src="jira"')>raw.indexOf('data-src="feishu"'));
  const fOpen = evaluate('srcIsOpen("feishu",D.settings,D.system)'), jOpen = evaluate('srcIsOpen("jira",D.settings,D.system)');
  assert.equal(fOpen,false,"接好的飞书默认收起"); assert.equal(jOpen,false,"未接入的 Jira 默认收起，按需点开");
  assert.equal(evaluate('S.srcOpen={feishu:true}; srcIsOpen("feishu",D.settings,D.system)'),true,"手动展开优先");
  const fExpanded = evaluate('srcCard("feishu","飞书",D.settings,D.system,"")');
  assert.match(fExpanded,/同步频率[\s\S]*setSyncInterval\('feishu'/,"展开飞书卡片内自带专属同步频率");
  evaluate('S.srcOpen={}');
  // 电报：没接入时聚在下方默认收起；点开是三步说明和 token 框；接好后显示机器人名、开关、检测、移除；token 不回到页面
  assert.match(raw,/data-src="telegram"/); assert.equal(evaluate('srcIsOpen("telegram",D.settings,D.system)'),false,"未接入的电报默认收起");
  assert.match(evaluate('telegramRows({telegram:{}})'),/onclick="S.tgForm=\{\};render\(\)">接入/);
  const tgForm = evaluate('S.tgForm={}; telegramRows({telegram:{}})');
  assert.match(tgForm,/@BotFather/); assert.match(tgForm,/\/setprivacy/); assert.match(tgForm,/Telegram Business/); assert.match(tgForm,/id="tg-token" type="password"/);
  evaluate('S.tgForm=null');
  const tgOk = evaluate('telegramRows({telegram:{configured:true,enabled:true,owner_known:true,status:{ok:true,bot:"my_helper_bot",at:"11-28 18:30"}}})');
  assert.match(tgOk,/@my_helper_bot/); assert.match(tgOk,/tgTest\(\)/); assert.match(tgOk,/tgRemove\(\)/); assert.doesNotMatch(tgOk,/还没认出/);
  assert.match(evaluate('telegramRows({telegram:{configured:true,enabled:true,owner_known:false,status:{}}})'),/还没认出哪个账号是你/);
  assert.match(evaluate('telegramRows({telegram:{configured:true,enabled:true,status:{ok:false,error:"机器人 token 不对"}}})'),/机器人 token 不对/);
  assert.deepEqual(plain('srcStatus("telegram",{}, {telegram:{configured:true,enabled:false}})'),["warn","已暂停"]);
  assert.match(evaluate('brandIcon("telegram",20)'),/#2AABEE/);
  // any AI the message was sent to: it says who it is, shows up by name, and is missed when it stops asking
  evaluate('D.settings={engine:"driver:Antigravity",engine_sort:"driver:Antigravity",intake_mode:"all",me:{name:"王小明"},engine_tests:{},drivers:[{name:"Antigravity",app:"Antigravity",model:"gemini-3",seen:"11-20 16:40",online:true},{name:"Claude Code",app:"终端",model:"opus",seen:"11-20 09:00",online:false}]}; D.system={listener:"运行中",engines:{codex:false,claude:false,gemini:false},record:{feishu_ready:true,mode:"feishu"},store:{local:true},here:{platform:"windows",client:true}}');
  assert.deepEqual(plain("setupProblems()"),[]);
  let any = pane("ai");
  for (const label of ["AI 订阅套餐使用","执行","小清","自定义配置"]) assert.ok(any.includes(label), label);
  for (const bad of ["AI 提示词驱动","copySetupPrompt","copyPart("]) assert.ok(!any.includes(bad), "gone from the AI page: "+bad);
  assert.ok(any.indexOf("AI 订阅套餐使用") < any.indexOf("任务分工") && any.indexOf("任务分工") < any.indexOf("自定义配置"), "subscriptions first, then who does what, then build your own");
  assert.doesNotMatch(any,/setSetting\('engine','driver:Claude Code'\)/);
  const ready=plain('availableRoleAis({cindy:{installed:true,ready:false},drivers:[{name:"登记在线",online:true},{name:"登记离线",online:false}],provider_setup:{profiles:[{id:"good",name:"可用账号",has_key:true,test:{ok:true}},{id:"bad",has_key:true,test:{ok:false}}]}}).map(x=>x[0])');
  assert.ok(ready.includes("api:good"));
  for(const value of ["api:bad","cindy","driver:登记离线","driver:登记在线"])assert.ok(!ready.includes(value),"external drivers are never offered");
  for (const bad of ["引导词","提示词驱动"]) assert.ok(!html.includes(bad), "nothing in the page says "+bad);
  // several accounts of one AI: the one in use is ticked, another can be picked, added (official login) or removed
  evaluate(`S.subs=[{name:"claude",label:"Claude Code",installed:true,state:"订阅",detail:"已登录",accounts:[
    {id:"",label:"默认账号",chosen:false,state:"订阅"},{id:"a2",label:"b@example.com",chosen:true,state:"订阅"},{id:"a3",label:"账号 3",chosen:false,state:"没登录"}]},
    {name:"gemini",label:"Gemini",installed:false,state:"没装",detail:"这台电脑上没装"}]`);
  const subs = evaluate("subsSection()");
  assert.match(subs, /acct on"><button class="lnk" disabled[^>]*>✓ b@example.com/);
  assert.match(subs, /subAccount\('choose_account','claude',''\)[^>]*>默认账号/);
  assert.match(subs, /账号 3<\/button><i class="bad">未登录<\/i><button class="lnk" onclick="subLogin\('claude','a3'\)">登录/);
  assert.match(subs, /subAccount\('add_account','claude',''\)">＋ 添加账号/);
  assert.match(subs, /subLogin\('claude','a2'\)">重新登录/, "signing in again is for the account in use");
  assert.ok(!/subAccount\('remove_account','claude',''\)/.test(subs), "the usual one cannot be removed");
  evaluate("S.subs=null");
  // the external-driver (prompt) way is stopped: an old setup that chose it is moved back, once, with one sentence
  assert.deepEqual(plain("isPromptDriver('driver:X')"),true); assert.deepEqual(plain("isPromptDriver('claude')"),false);
  evaluate('D.settings={engine:"codex",intake_mode:"manual",me:{name:""},engine_tests:{},drivers:[]}');
  assert.match(evaluate("checkList()"),/请在上方切换已安装的引擎，或配置 API Key/);
  // WeChat blocked by macOS: two buttons that stay; every click spelled out underneath, folded; 「已开启，检测」 restarts the background so the permission takes
  let wxGuide = evaluate('wxFdaRow("/Users/me/Applications/小清.app")');
  for (const label of ["fdaGo()\">打开权限设置","查看操作步骤","隐私与安全性","完全磁盘访问权限","＋","开机密码","⌘","Shift","~/Applications/小清.app","拖入权限列表","<b>蓝色</b>","已开启，检测","重启后台使权限生效","移除"]) assert.ok(wxGuide.includes(label), label);
  // three local AIs and Cindy, for doing items and for sorting
  evaluate('D.settings={engine:"gemini",engine_sort:"cindy",engine_fallback:"gemini",intake_mode:"all",me:{name:"王小明"},engine_tests:{},cindy:{installed:true,ready:true,same_project:true,projects:[],schedule:{status:"active",hooked:true}}}; D.system={listener:"运行中",engines:{codex:true,claude:true,gemini:true},record:{feishu_ready:true,mode:"feishu"},store:{local:true},here:{platform:"mac"}}');
  let ai = pane("ai");
  for (const label of ["Gemini","checkModels('gemini')","API Key","setSetting('engine_sort','cindy')","Cindy 定时任务"]) assert.ok(ai.includes(label), label);
  assert.doesNotMatch(ai,/checkModels\('codex'\)/, "only the engines in use (Gemini also stands in for Cindy)");
  assert.deepEqual(plain("setupChecks().filter(x=>['engine','sort'].includes(x.key)).map(x=>[x.key,x.state])"),[["engine","todo"],["sort","ok"]]);
  evaluate('D.system.engines.gemini=false'); assert.match(evaluate("checkList()"),/尚未安装 Gemini/);
  // 经验库: a topic per memory, its index line and its text; the owner edits it, the AI only drafts
  evaluate('D.memory={library:[{name:"做事通用规矩",description:"每件事动手前都读",sections:["先给结论"],raw:"name：做事通用规矩\\ndescription：每件事动手前都读\\n\\n## 先给结论\\n第一屏给结论"}],waiting:[{id:7,text:"年卡要不要打折",wait_for:"付费数据",source:"周会",at:"11-19"}],recent:[]}; S.memTab="rules"');
  evaluate('S.memTab=null'); let mem = evaluate("memPage()"); const memLib = evaluate('S.memTab="lib"; memPage()'); evaluate('S.memTab=null');
  assert.match(mem,/关于你/); assert.match(mem,/<textarea id="prof"/, "nothing written yet: a box to write it, with an example");
  // three kinds the owner understands, each with its own few pages
  assert.match(mem,/role="tab" aria-selected="true"[^>]*>关于人<[\s\S]*>关于做法<[\s\S]*>关于事情</, "关于人 / 关于做法 / 关于事情");
  assert.match(mem,/class="seg mem-sub">[\s\S]*>关于你<[\s\S]*>身边的人</, "关于人: 关于你 and 身边的人");
  assert.match(memLib,/aria-selected="true"[^>]*>关于做法</); assert.match(memLib,/class="seg mem-sub">[\s\S]*>经验<[\s\S]*>记忆模板</);
  const memProj = evaluate('S.memTab="proj"; memPage()'); evaluate('S.memTab=null');
  assert.match(memProj,/aria-selected="true"[^>]*>关于事情</); assert.doesNotMatch(memProj,/mem-sub/, "one page: no second row");
  evaluate('D.memory.profile={text:"岗位：产品经理",at:"11-21 10:00"}'); let mem2 = evaluate("memPage()");
  assert.match(mem2,/岗位：产品经理/); assert.doesNotMatch(mem2,/<textarea id="prof"/); assert.match(mem2,/S\.profEdit=true/);
  // 让 AI 认识我: tick the places, agree, the AI looks; its draft waits for the owner
  evaluate('D.memory.profile={text:""}; S.found=null; S.scanPick=SCAN.filter(x=>scanReady(x[0])).map(x=>x[0])'); let pick = evaluate("memPage()");
  assert.match(pick,/正在扫描本机已安装的 AI 工具与项目目录/, "while looking around the computer");
  // what was found on the computer: every AI tool (readable ones can be ticked) and the projects
  evaluate(`S.found={tools:[{key:"ai:claude",name:"Claude Code",note:"3 份说明和记忆",readable:true},{key:"ai:codex",name:"Codex",note:"近 30 天 5 次对话",readable:true},{key:"ai:chatgpt",name:"ChatGPT",cloud:true,readable:false}],
    projects:${JSON.stringify(Array.from({length:8},(_,i)=>({key:"project:/p/app"+i,name:"app"+i,code:true,via:i?[]:["Codex"],ts:Date.now()/1000,age:"今天"})))}}`);
  evaluate('S.scanPick=[...new Set(foundDefaults(S.scanPick))]'); pick = evaluate("memPage()");
  for (const label of ["选择扫描范围","飞书近 30 天","桌面与文稿","已安装的 AI 工具","共发现 3 个","Claude Code","3 份说明和记忆","Codex","ChatGPT（云端数据无法读取）","本地项目","共发现 8 个","app0","Codex 中使用","展开其余 2 个","授权并开始扫描","不保存聊天与文档原文"]) assert.ok(pick.includes(label), label);
  assert.deepEqual(plain("S.scanPick.filter(k=>k.includes(':'))"), ["ai:claude","ai:codex","project:/p/app0"], "readable AI and projects worked on with AI start ticked");
  evaluate("scanToggle('@projects',1)"); assert.equal(plain("S.scanPick.filter(k=>k.startsWith('project:')).length"), 8, "全选");
  evaluate("scanToggle('ai:codex')"); assert.ok(!plain("S.scanPick").includes("ai:codex"));
  evaluate('S.found=null');
  evaluate('S.scanPick=null; D.memory.profile={text:"",scanning:{by:"Antigravity",step:"2/4 看飞书文档"}}'); assert.match(evaluate("memPage()"),/Antigravity 正在生成画像<\/b>：2\/4 看飞书文档/);
  evaluate('D.memory.profile={text:"",draft:{text:"## 岗位和职责\\n产品经理",by:"Antigravity",at:"11-21 10:00"}}'); let dr = evaluate("memPage()");
  for (const label of ["Antigravity 已生成「关于你」画像草稿","产品经理","useDraft(true)","editDraft()","useDraft(false)"]) assert.ok(dr.includes(label), label);
  evaluate('D.memory.profile.text="已经确认的正式版"');
  const archived=evaluate("memPage()");
  assert.match(archived,/查看历史草稿/); assert.match(archived,/检查更新/);
  assert.doesNotMatch(archived,/useDraft\(true\)/);
  evaluate('D.memory.profile=null');
  // 项目与版本 and scoped rules
  evaluate('S.memTab="proj"'); assert.match(evaluate("memPage()"),/整理项目与版本/, "nothing sorted yet: one button");
  evaluate("globalThis.keptLib=D.memory.library");
  evaluate(`D.memory.project_cards=[{id:1,name:"示例 App",summary:"团队的排期工具。",decisions:"先验证再发布",resources:"[评审稿](https://example.com/review)",versions:[{id:1,name:"2.3",status:"current",stage:"进行中",period:"11 月",note:"会员改版"},{id:2,name:"2.2",status:"done",stage:"已结束",period:"",note:""}]}]; D.memory.verdicts={"通过":3,"退回":1,"要改":0}`);
  const ver=evaluate('memPage()');
  for (const label of ["示例 App","团队的排期工具","2.3","进行中","会员改版","展开历史版本","收起历史版本","（1）","已定的事","评审稿","相关事项","openMemoryItems(1)","editProjectMemory(1)","重新整理"]) assert.ok(ver.includes(label),label);
  assert.doesNotMatch(ver,/AI 归类|预期事项|已发生|不适用|近期自动记录|ver-item/);
  assert.match(evaluate('S.memTab="lib"; memPage()'),/近 30 天评审：通过 3 · 退回 1 · 要改 0/);
  evaluate('D.memory.project_cards=[]; D.memory.verdicts={}; D.memory.library=globalThis.keptLib');
  // 效果: below the rules; nothing reviewed yet → one plain line, no chart
  evaluate('S.memTab="lib"'); let eff0 = evaluate("memPage()");
  assert.match(eff0,/经验库[\s\S]*效果[\s\S]*完成几次交付验收后，此处将展示 AI 交付表现/); assert.doesNotMatch(eff0,/一次通过率|<svg/);
  evaluate(`D.memory.effect={has:true,recent:{total:5,first:4,rate:80},before:{total:4,first:2,rate:50},rounds:0.6,blocked:2,failed:1,
    weeks:[{start:"09-28",total:0,first:0,rate:null},{start:"10-05",total:1,first:0,rate:0},{start:"10-12",total:2,first:1,rate:50},{start:"10-19",total:1,first:1,rate:100},
           {start:"10-26",total:1,first:1,rate:100},{start:"11-02",total:2,first:1,rate:50},{start:"11-09",total:1,first:1,rate:100},{start:"11-16",total:1,first:1,rate:100}],
    by_type:[{name:"方案",total:4,first:3,rate:75,few:false},{name:"报告<b>",total:1,first:1,rate:100,few:true}],by_ai:[{name:"Claude",total:5,first:4,rate:80,few:false}],by_project:[],
    reasons:[{kind:"太长/格式",count:3,example:"写得太长"},{kind:"方向不对",count:2,example:""},{kind:"缺数据/背景",count:1,example:"没数据"},{kind:"其他",count:1,example:""}]}`);
  let eff = evaluate("memPage()");
  for (const label of ["最近 4 周一次通过率 80%","（前 4 周 50%）","<svg","11-16","按交付类型","方案","75%","样本不足","按 AI","Claude","通过前平均修改 0.6 轮","待答复 2 次","失败 1 次","太长/格式","例如「写得太长」","缺数据/背景"]) assert.ok(eff.includes(label), label);
  assert.ok(!eff.includes("报告<b>") && eff.includes("报告&lt;b&gt;"), "names are escaped");
  assert.doesNotMatch(eff,/其他 <span/, "only the top three reasons");
  assert.equal((eff.match(/<rect /g)||[]).length, 8, "one mark per week");
  evaluate('D.memory.effect={has:true,recent:{total:2,first:1,rate:50},before:{total:0,first:0,rate:null},weeks:[],by_type:[],by_ai:[],reasons:[],blocked:0,failed:0}');
  assert.match(evaluate("memPage()"),/最近 4 周一次通过率 50%.*（前 4 周 无验收记录）/);
  evaluate('delete D.memory.effect');
  // 待你确认: only what rewrites or removes what is written waits on top, above the tabs; nothing when there is none
  evaluate('S.memTab=null'); assert.doesNotMatch(evaluate("memPage()"),/待确认更新/);
  evaluate(`D.memory.updates=[{id:4,type:"memory",label:"经验库",content:"「做事通用规矩」加上：对外文案先给两版",why:"说的是一件事",detail:"加上：\\n## 对外文案先给两版"},{id:5,type:"profile",label:"关于你",content:"## 在做的事\\n年卡",why:"最近都在谈",old:"## 在做的事\\n会员"}]`);
  let upd = evaluate("memPage()");
  for (const label of ["待确认更新","经验库","加上：对外文案先给两版","查看变更详情","## 对外文案先给两版","说的是一件事","memUpdate({use:4})","memUpdate({drop:4})","原内容：## 在做的事"]) assert.ok(upd.includes(label), label);
  assert.ok(upd.indexOf("待确认更新") < upd.indexOf(">关于你<"), "above the tabs");
  assert.match(evaluate("sideHTML()"),/记忆<span class="c need">2</);
  await evaluate("memUpdate({drop:4})"); assert.match(evaluate("memPage()"),/待确认更新<span class="n">1</);
  await evaluate("memUpdate({use:5})"); assert.doesNotMatch(evaluate("memPage()"),/待确认更新/);
  for (const label of ["经验库","做事通用规矩","每件事动手前都读","1 节","第一屏给结论","S.libEdit=0","libDelete(0)","新建经验"]) assert.ok(memLib.includes(label), label);
  evaluate('S.memTab="lib"; S.libEdit=-1'); assert.match(evaluate("memPage()"),/<textarea id="libtext"[\s\S]*description：要……/); evaluate("S.libEdit=undefined; S.memTab=null");
  // 最近 AI 记下的: already in effect, three shown, each can be undone
  evaluate(`D.memory.changed=[{id:21,type:"stale_moment",label:"经历过时",content:"「暂定下周二讨论」已经不算数",why:"11-25 已定",status:"used",at:"11-26 11:36"},
    {id:22,type:"profile",label:"关于你",content:"在做的事加上：记忆框架",why:"",status:"used",at:"11-26 11:36"},{id:23,type:"memory",label:"经验库",content:"加上：会上定的照写",why:"",status:"used",at:"11-26 11:53"},
    {id:24,type:"memory",label:"经验库",content:"第四条",why:"",status:"undone",at:"11-26 12:00"}]`);
  let chg = evaluate("memPage()");
  for (const label of ["近期自动记录","已自动生效，如有误可撤销","暂定下周二讨论","memUndo(21)","查看全部 4 条"]) assert.ok(chg.includes(label), label);
  assert.doesNotMatch(chg, /第四条/, "three at first");
  await evaluate("memUndo(21)"); evaluate("S.changedOpen=true"); chg = evaluate("memPage()");
  assert.doesNotMatch(chg, /memUndo\(21\)/); assert.match(chg, /第四条[\s\S]*已撤销/); evaluate("S.changedOpen=false; D.memory.changed=[]");
  // 关于你 reads as a document: headings and tables, not # and |
  evaluate('D.memory.profile={text:"# 关于你\\n## 常一起干活的人\\n| 同事 | 分工 |\\n|---|---|\\n| 张三 | 设计 |",at:"11-25"}');
  const doc = evaluate("memPage()");
  assert.match(doc, /<table class="md-table"><thead><tr><th>同事<\/th><th>分工<\/th><\/tr><\/thead><tbody><tr><td>张三<\/td><td>设计<\/td>/);
  assert.doesNotMatch(doc, /\| 同事 \|/); evaluate("D.memory.profile=null");
  assert.doesNotMatch(evaluate("sideHTML()"),/记忆<span class="c need">/);
  // 记忆 holds only the rules; what a meeting left waiting or decided is shown with the items
  assert.doesNotMatch(mem,/年卡要不要打折|在等的|会上的结论/);
  evaluate('D.memory.recent=[{label:"还没定",text:"投流方案怎么定",source:"周会",at:"11-19"},{label:"定了",text:"先做周视图",source:"周会",at:"11-19"}]; S.listSplit="all"; S.dim="type"; S.laterOpen=true');
  let later = evaluate("allPage()");
  for (const label of ["年卡要不要打折","ruleOp({waiting_done:7})","投流方案怎么定","待后续确认<span class=\"n\">2<"]) assert.ok(later.includes(label), label);
  assert.doesNotMatch(later,/先做周视图/, "what is decided is not something to confirm later");
  assert.doesNotMatch(evaluate('S.listSplit="need"; allPage()'),/待后续确认/, "a folded block at the bottom of 全部, not a filter of its own"); evaluate('S.listSplit="all"; S.laterOpen=false');
  assert.doesNotMatch(evaluate("allPage()"),/会上的结论/);
  evaluate('D.memory=null; D.settings={}; D.system={}; S.memTab=null');
  // projects: the owner's own sorting; a guess is marked, and moving is one call
  evaluate('S.dim="proj"; S.listSplit="all"');
  const keep = evaluate("JSON.stringify(D.items)");
  evaluate('D.projects=[{id:1,name:"数据看板",color:"#5856d6"},{id:2,name:"招人",color:"#ff9500"}]; D.items=[{n:1,title:"写标签文档",status:"进行中",who:"AI",project:1,project_by:"本人"},{n:2,title:"标签更新",status:"待验收",who:"AI",project:1,project_by:"猜"},{n:3,title:"发招聘",status:"进行中",who:"我"}]; S.listSplit="all"; S.proj="all"');
  let all = evaluate("allPage()");
  for (const label of ["数据看板","招人","日常工作","个人"]) assert.ok(evaluate("sideHTML()").includes(label), label);
  assert.match(all,/数据看板|日常工作/); assert.doesNotMatch(all,/class="proj-grid"/);
  assert.equal(evaluate("contextItems({kind:\"project\",id:1}).filter(isOpen).length"),2,"sidebar and project view share the same collection");
  evaluate("S.more=2"); assert.match(evaluate("itemView(byN(2))"),/AI 推测/); evaluate("S.more=1"); assert.doesNotMatch(evaluate("itemView(byN(1))"),/AI 推测/); evaluate("S.more=null");
  evaluate("S.more=3"); assert.match(evaluate("itemView(byN(3))"),/日常工作/); evaluate("S.more=null");
  await evaluate("moveItems([2,3],2)");
  assert.deepEqual(plain("D.items.map(i=>[i.project,i.project_by])"),[[1,"本人"],[2,"本人"],[2,"本人"]]);
  evaluate('openListContext({kind:"project",id:2})'); assert.doesNotMatch(evaluate("allPage()"),/写标签文档/);
  evaluate('openListHome(); S.listSplit="all"; S.picking=true; togglePick(1); S.moving=[...S.pick]');
  assert.match(evaluate("moveView()"),/修改事项归属/); assert.match(evaluate("moveView()"),/日常工作/);
  await evaluate("moveItems([1],0)");
  assert.deepEqual(plain("[byN(1).project,S.picking,S.moving,S.pick.size]"),[null,false,null,0]);
  await evaluate("removeProject(2)");
  assert.deepEqual(plain("[D.projects.length,byN(3).project,S.proj]"),[1,null,"all"]);
  evaluate(`D.items=${keep}; D.projects=[]; S.proj="all"`);
  { const none=evaluate("allPage()"); assert.doesNotMatch(none,/class="proj-grid"/, "no second project sidebar");
    assert.equal((evaluate("sideHTML()").match(/新建项目/g)||[]).length,0,"no creation entry in the sidebar");
    evaluate('openListDirectory("projects");S.projectMenu=true'); assert.match(evaluate("projectTopMenu()"),/＋ 新建项目/,"created from the project toolbar menu"); evaluate("openListHome()"); }
  evaluate("S.newProj=true"); assert.match(evaluate("listProjectTools()"),/id="proj-name"/); evaluate("S.newProj=false");
  // 事项 is the one page: 今天 is a filter, and by type: 要你看, 等你定 (grouped by where it came from), 看起来已经办完, 你来做, AI 做, 别人做
  const keepAll = evaluate("JSON.stringify([D.items,D.inbox])");
  evaluate(`D.items=[{n:1,title:"等验收的事",status:"待验收",who:"AI"},{n:2,title:"问你的事",status:"卡住",who:"AI",blocker:"按哪个口径"},{n:3,title:"今天要交的事",status:"进行中",who:"我",due:TODAY},{n:4,title:"排队的事",status:"进行中",who:"AI"},{n:5,title:"别人的事",status:"进行中",who:"别人"},{n:6,title:"下周的事",status:"进行中",who:"我",due:"2099-01-01"}];
    D.inbox=[{id:1,at:TODAY+"T09:00:00",kind:"done",title:"#1 做完了",refs:[1],read:false},{id:2,at:TODAY+"T08:30:00",kind:"brief",title:"早报",text:"早报\\n第二行",read:false},{id:3,at:"2026-01-01T08:30:00",kind:"pending",title:"「投流方案」该定了",read:false}]; S.view=null; S.listSplit="need"; S.dim="type"; S.openMsg=null; S.working=false; render()`);
  assert.equal(evaluate("S.view"),"all", "事项 opens first");
  const today = evaluate("allPage()");
  for (const label of ["等我处理","有截止","AI 在做","全部","显示","等验收的事","问你的事","提醒","投流方案"]) assert.ok(today.includes(label),label);
  assert.doesNotMatch(today,/别人的事|下周的事|排队的事|今天要交的事/, "default only needs an owner decision; due work has its own tab");
  assert.match(today,/验收交付|答复 AI/);
  const everything = evaluate('S.listSplit="all"; allPage()');
  for (const label of ["排队的事","别人的事","下周的事"]) assert.ok(everything.includes(label),label);
  assert.equal(evaluate("needCount()"),2);
  const side = evaluate("sideHTML()");
  assert.match(side,/按项目/);assert.match(side,/按联系人/); assert.doesNotMatch(side,/今天|新进来|收件箱|等我处理/);
  assert.match(today,/等我处理<span class="n">2</,"real counts appear in tabs");
  assert.match(side,/>消息</, "消息 has its own quiet place in the menu");
  evaluate('S.view="inbox"'); assert.match(evaluate("sideHTML()"),/class="nav on" onclick="go\('inbox'\)"/);
  evaluate('S.view="today"; render()'); assert.equal(evaluate("S.view"),"all", "an old link to 今天 lands on 事项");
  // 等你定: grouped by where they came from, a group taken or dropped at once; 备材料 sits inside its item
  evaluate(`D.items=[
    {n:11,title:"暂停代运营",status:"待确认",who:"我",created:"2026-11-25 10:00",origin:{kind:"会议",group:"观己日常运营沟通",person:null,client:false,at:"2026-11-25 10:00"},quote:"[00:05:13]  00:05:13   代运营先停"},
    {n:12,title:"试投搜索广告",status:"待确认",who:"我",created:"2026-11-25 10:01",origin:{kind:"会议",group:"观己日常运营沟通",person:null,client:false,at:"2026-11-25 10:00"}},
    {n:13,title:"给实习生排工作",status:"待确认",who:"我",created:"2026-11-26 09:00",origin:{kind:"聊天",group:"陈娈娇",person:"陈娈娇",client:false,at:"2026-11-26 09:45"},quote:"[陈娈娇 2026-11-26 09:45 陈娈娇] 你直接跟她说一声就行"},
    {n:14,title:"客户要发票",status:"待确认",who:"我",created:"2026-11-26 10:00",origin:{kind:"聊天",group:"曼朗外部群",person:"王客户",client:true,at:"2026-11-26 10:00"}},
    {n:15,title:"告诉实习生安排",status:"进行中",who:"我",due:TODAY,created:"2026-11-26 09:46",origin:{kind:"聊天",group:"陈娈娇",person:"陈娈娇",client:false,at:"2026-11-26 09:45"},quote:"[陈娈娇 2026-11-26 09:45 陈娈娇] 你直接跟她说一声就行，谢谢~"},
    {n:16,title:"备材料：告诉实习生安排",status:"待验收",who:"AI",parent:15},
    {n:17,title:"让小何加返回按钮",status:"未开始",who:"我",done_hint:{evidence:"[11-25 14:02 李瑞轩] 返回按钮加上了",where:"和李瑞轩的私聊"}}];
    D.inbox=[{id:9,at:TODAY+"T09:06:00",kind:"system",title:"⚠ AI 员工已经 269 分钟没检查会议和事项了。",read:false}]; S.view="all"; S.listSplit="all"; S.dim="type"; render()`);
  const groups = plain("freshGroupsOf(D.items.filter(i=>i.status==='待确认')).map(g=>[g.label,g.tag,g.items.map(i=>i.n)])");
  assert.deepEqual(groups,[["王客户","客户",[14]],["陈娈娇","聊天",[13]],["观己日常运营沟通","会议",[11,12]]]);
  const t2 = evaluate("allPage()");
  for (const label of ["待分配","观己日常运营沟通","完成","取消"]) assert.ok(t2.includes(label),label);
  for (const label of ["全部我来做","全部交给 AI","全部取消"]) assert.ok(evaluate("freshGroups(D.items.filter(i=>i.status===\"待确认\"))").includes(label),label);
  const heads = [...t2.matchAll(/class="sec-h"[^>]*>([^<]+)</g)].map(m=>m[1]);
  assert.match(t2,/日常工作/); assert.equal(evaluate("listGroups(listItems().filter(isOpen)).flatMap(g=>g.items).length"),6,"each root item occurs once");
  assert.ok(t2.includes("告诉实习生安排") && t2.includes("AI 已备好材料，待验收"), "the 备材料 shows inside its item");
  assert.doesNotMatch(t2,/备材料：告诉实习生安排/, "not as a row of its own");
  // an old 备材料 left over is never a row of its own, whatever became of its item: closed, gone, or in 已结束
  evaluate(`D.items.push({n:18,title:"看小组件文档",status:"完成",who:"我",finished:TODAY},{n:19,title:"备材料：看小组件文档",status:"待验收",who:"AI",parent:18,prep:true},
    {n:20,title:"备材料：无主的旧材料",status:"完成",who:"AI",parent:999,prep:true},{n:21,title:"核对标签文档",status:"完成",who:"AI",parent:18})`);
  const rowsOf = html => [...html.matchAll(/<span class="no">#(\d+)<\/span>/g)].map(m=>+m[1]);
  const all2 = rowsOf(evaluate("allPage()")), ended2 = rowsOf(evaluate("S.listSplit='done'; allPage()"));
  for (const n of [19,20]) { assert.ok(!all2.includes(n) && !ended2.includes(n), "#"+n+" never a row of its own"); }
  assert.ok(ended2.includes(18) && ended2.includes(21), "its item and an old AI draft that is not a 备材料 still show");
  assert.equal(evaluate("listItems().filter(i=>/^备材料/.test(i.title)).length"),0);
  evaluate("S.listSplit='all'; D.items=D.items.filter(i=>![18,19,20,21].includes(i.n))");
  assert.ok(t2.includes("陈娈娇"), "why it is here: who it came from (the words themselves are in the item)");
  assert.ok(t2.includes("返回按钮加上了") && t2.includes("未完成"), "done, with the words that show it");
  assert.doesNotMatch(t2,/269 分钟/, "no system notice in the list");
  // the status dot: the system's own trouble, handled in the background
  assert.doesNotMatch(evaluate("healthDot()"),/待处理/, "an engine not yet tested is not something to do");
  evaluate('S._eng=D.system.engines; D.system.engines={...(D.system.engines||{}),codex:false}');   // a real problem only the owner can solve: the engine is not installed
  assert.match(evaluate("healthDot()"),/待处理 \d+ 项/, "what only the owner can do comes first");
  evaluate('D.system.engines=S._eng');
  // the background restarting itself is not the owner's to do: not an 异常
  assert.doesNotMatch(evaluate("healthDot(0)"),/异常/); assert.doesNotMatch(evaluate("S.health=true; healthPanel()"),/269 分钟没检查/); evaluate("S.health=false");
  // what only the owner can do: what happened, what to do, one button that does it; 「让 AI 去查」 inside 详情, no 「让 AI 去修」 (it runs by itself)
  evaluate(`D.system.errors=[{what:"飞书授权失效",title:"飞书授权失效",plain:"飞书授权失效了",why:"飞书机器人授权不可用。",count:3,
    last:new Date(Date.now()-600000).toISOString(),do:"重新授权一次飞书，会议、聊天和任务才读得到",fix:"tab:tool",fix_label:"去重新授权"}]`);
  let hp = evaluate("S.health=true; healthPanel()");
  assert.match(hp,/<b>飞书授权失效了<\/b><span class="hl-do">要你做：重新授权一次飞书，会议、聊天和任务才读得到<\/span>/, "what happened, then what to do");
  assert.doesNotMatch(hp,/执行失败|影响：/, "no vague 执行失败, no 「影响」 without a way out");
  assert.match(hp,/<div class="hl-acts"><button class="btn pri" onclick="healthFix\('tab','tool'\)">去重新授权<\/button>/, "one button that does it");
  assert.match(hp,/<details class="hl-det"><summary>详情<\/summary><div><b>原因<\/b><span>飞书机器人授权不可用。<\/span><\/div><div><b>发生时间<\/b><span>[^<]*，近 3 小时 3 次/);
  assert.match(hp.split("<details")[1],/healthAI\('check',\d+\)">让 AI 去查</, "looking into it is there, folded");
  assert.doesNotMatch(hp,/让 AI 去修/, "mending is not the owner's to start: it runs by itself");
  // an AI looked and could not mend it: what it found, and the owner can let it go again
  evaluate(`D.system.errors=[{what:"后台定时任务",title:"后台定时任务出错：docmentions",plain:"读取文档里 @ 你的提醒失败",why:"FeishuError 3380002 doc not readable",count:5,
    last:new Date(Date.now()-600000).toISOString(),do:"AI 今天修过一次，还是没好；可以让它再修一次",fix:"aifix",fix_label:"让 AI 再修一次",ref:"job:docmentions",
    ai_found:"这篇文档已经删了，读不到",log:["12-02 12:33 后台定时任务出错：docmentions：FeishuError 3380002"],code:["/app/src/agent_matrix/docmentions.py"]}]`);
  hp = evaluate("healthPanel()");
  assert.match(hp,/<b>读取文档里 @ 你的提醒失败<\/b>/, "the title says what it is, in plain words");
  assert.doesNotMatch(hp.split('<details')[0],/docmentions|FeishuError|3380002/, "names and codes only inside 详情");
  assert.match(hp,/<details class="hl-det">[\s\S]*3380002/, "the code is still there, folded");
  assert.match(hp,/onclick="healthAI\('fix',\d+\)">让 AI 再修一次</); assert.match(hp,/<b>AI 查到<\/b><span>这篇文档已经删了，读不到/);
  const ask = evaluate("healthBrief(healthIssues()[0],'fix')"), look = evaluate("healthBrief(healthIssues()[0],'check')");
  assert.match(ask,/^让 AI 去修：读取文档里 @ 你的提醒失败\n请帮我把这个问题修好/, "the first line names the conversation in 小清's list"); assert.match(ask,/原因（原文）：FeishuError 3380002/); assert.match(ask,/最近的记录：\n12-02 12:33/);
  assert.match(ask,/相关代码（只读参考）：\/app\/src\/agent_matrix\/docmentions.py/); assert.match(ask,/相关：后台检查 docmentions/);
  assert.match(look,/^让 AI 去查：读取文档里 @ 你的提醒失败\n[^\n]*只查不改/); assert.doesNotMatch(look,/修好/);
  const rows = evaluate("S.health=true; healthPanel()").split('<div class="hl">').slice(1);
  assert.ok(rows.length && rows.every(r=>/要你做：|待处理：/.test(r) && /class="btn pri"|class="btn" href/.test(r)), "every anomaly says what to do and has a button that does it");
  evaluate(`D.items.push({n:301,rid:"recFAIL1",title:"写周报",who:"AI",status:"进行中"});
    D.system.errors=[{what:"写周报",title:"写周报：没做成",why:"模型没有响应",count:1,last:new Date(Date.now()-60000).toISOString(),impact:"这件事没有往下做，30 分钟后自动再试",fix:"item:recFAIL1",ref:"recFAIL1"}]`);
  assert.match(evaluate("healthPanel()"),/onclick="healthFix\('item',301\)">打开事项 #301</, "about one item: open it");
  // what the system did on its own is not an 异常: a meeting check that left a sentence out is said where it belongs
  evaluate(`D.system.errors=[]`); const dotBefore = evaluate("healthDot(0)");
  evaluate(`D.inbox.push({id:89,at:TODAY+"T11:35:49",kind:"system",title:"会议「AI项目例会」（2026-12-02 10:00）整理时：",
    text:"有 1 条没有记下：AI 引的原话在录音文字里找不到一样的句子\\n- 去掉结论「广州线下实习生由麦鹏辉负责」",read:false,blocks:[]})`);
  assert.doesNotMatch(evaluate("healthPanel()"),/AI项目例会/); assert.equal(evaluate("healthDot(0)"),dotBefore, "nothing broken: not counted");
  evaluate("D.inbox=D.inbox.filter(m=>m.id!==89); D.items.pop(); S.health=false");
  // the AI in use cannot be used: said first, by name and reason, with what to do; not 「出错」
  evaluate(`D.settings.engine="claude"; D.settings.engine_sort="claude"; D.system.ai_down={claude:{kind:"quota",text:"Claude 的额度用完了，21:30 恢复",until:"2026-11-27T21:30+08:00"}}`);
  assert.match(evaluate("healthDot(0)"),/class="health red"[\s\S]*Claude 额度已耗尽/);
  // one card, at the top of every page: which AI, when back, what stops, what to switch to (one click)
  evaluate(`S.subs=[{name:"claude",label:"Claude Code",installed:true,state:"订阅"},{name:"codex",label:"Codex（ChatGPT）",installed:true,state:"第三方中转"}];
    D.items.push({n:300,title:"调研运营活动玩法",who:"AI",status:"进行中"}); D.system.ai_waiting="整理聊天"`);
  let card = evaluate("outageCard()");
  assert.match(card,/<b>Claude 额度已耗尽<\/b><span>21:30 恢复<\/span>/); assert.match(card,/已暂停/);
  assert.match(card,/#300 调研运营活动玩法/); assert.match(card,/整理聊天：有新内容待处理/);
  assert.match(card,/useMainAi\(&quot;codex&quot;\)">切换为 Codex（ChatGPT）/); assert.doesNotMatch(card,/切换为 Claude Code/, "not the one that is out");
  assert.match(card,/暂不切换（21:30 自动恢复）/);
  hp = evaluate("S.health=true; healthPanel()"); assert.doesNotMatch(hp,/class="outage"/, "on the page already: not twice"); evaluate("S.health=false");
  assert.doesNotMatch(evaluate("todayTop()"),/件事要你处理/, "nothing competes with it");
  evaluate(`S.outageWait=D.system.ai_down.claude.until`); assert.equal(evaluate("outageCard()"),"", "先等着: off the page");
  assert.match(evaluate("S.health=true; healthPanel()"),/class="outage"/, "still there from the dot"); evaluate("S.health=false; S.outageWait=null; S.subs=null; D.items.pop(); D.system.ai_waiting=''");
  assert.doesNotMatch(plain("setupProblems().map(x=>x.key)").join(),/engine/, "set up fine, just out for now: not a setup step, said once");
  assert.doesNotMatch(hp,/待处理：执行引擎/);
  evaluate(`D.system.ai_down={codex:{kind:"quota",text:"x"}}`); assert.doesNotMatch(evaluate("healthDot(0)"),/额度已耗尽/, "an AI not in use is not the owner's trouble");
  // the chat's model picker: every AI's group, an AI that is out still listed with its models and saying so
  evaluate(`XB_CHAT.using={engine:"claude",name:"Claude Code",model:"sonnet",label:"Sonnet 5.5",effort:"high",efforts:["low","medium","high","xhigh","max"]}; XB_CHAT.conv={}; S.xbModel=true;
    XB_CHAT.choices={claude:{name:"Claude Code",models:[["opus","Opus 5.5"],["sonnet","Sonnet 5.5"]],down:{kind:"quota",text:"Claude 的额度用完了",until:"2026-11-27T21:30+08:00"}},codex:{name:"Codex",models:[["gpt-5.5","GPT-5.5"]]}}`);
  const picker = evaluate("xbModelBtn()");
  assert.match(picker,/<span>Claude Code<\/span><span class="xc-mn bad">额度已耗尽 · 21:30 恢复<\/span>/); assert.match(picker,/xbSetModel\('claude','sonnet'\)"><span>Sonnet 5.5<\/span><i>✓/);
  assert.match(picker,/<span>Codex<\/span>/); assert.equal((picker.match(/<i>✓<\/i>/g)||[]).length, 1, "one tick");
  assert.match(picker,/<b>Claude Code · Sonnet 5.5<em>高<\/em><\/b>/, "the button says the model by name and how hard it thinks");
  assert.match(picker,/推理强度[\s\S]*更快 ⟷ 更智能[\s\S]*>低<[\s\S]*>中<[\s\S]*class="on"[^>]*>高<[\s\S]*>超高<[\s\S]*>最高</);
  assert.match(picker,/xbSetModel\('claude','sonnet','max'\)">最高/);
  assert.doesNotMatch(picker,/跟设置走|账号默认/, "what is picked is what it uses");
  evaluate("S.xbModel=false");
  // a test that ran into a used-up limit is over once the limit is: not a step left to do
  evaluate(`D.system.ai_down={}; D.system.engines={claude:true}; D.settings.engine_tests={claude:{ok:false,error:"Claude 的额度用完了，21:30 恢复"}}`);
  assert.doesNotMatch(plain("setupProblems().map(x=>x.key)").join(), /engine/);
  evaluate(`delete D.settings.engine_tests`);
  evaluate(`D.system.ai_down={}; D.system.errors=[]; D.settings.engine="codex"; delete D.settings.engine_sort`);
  // what only the owner can do comes with the way to do it, and can be put away
  evaluate(`D.inbox.push({id:88,at:TODAY+"T08:00:00",kind:"other",title:"会议妙记看不了】观己需求对齐会",text:"妙记属于别人，你的飞书账号没有查看权限",
    blocks:[{type:"text",text:"在飞书里申请查看。\\n[打开会议](https://applink.feishu.cn/x?meetingId=1)"}],read:false})`);
  const youPanel = evaluate("S.health=true; healthPanel()");
  assert.match(youPanel, /待处理：[\s\S]*href="https:\/\/applink.feishu.cn\/x\?meetingId=1"[^>]*>打开会议 ↗<[\s\S]*dismissNotice\(88\)/);
  await evaluate("dismissNotice(88)"); assert.doesNotMatch(evaluate("healthPanel()"), /观己需求对齐会/); evaluate("S.health=false");
  evaluate("D.inbox=[]"); assert.equal(evaluate("healthDot(0)"),"", "all well: no dot at all");
  // 事项: the left column switches how to look (按来源 / 按联系人 / 按分工 / 按项目), no switch at the top right.
  // 最近: the people, meetings, groups with something on, mixed, what waits on you first. 通讯录: everyone dealt with.
  evaluate(`S.view="all"; S.dim=null; S.listSplit="all"; S.who=null; S.ent=null; S.pcOpen=null; D.people=[{name:"许佳婷",kind:"同事",guessed:true,messages:7,meetings:["m1"],chats:[],last:"2026-11-26 14:06",
    text:"## 是谁\\n- 测试，负责走查（11-24 例会）",note:"",understood:"2026-11-26T14:52:00",enough:true}];
    D.meetings=[{id:"m1",topic:"AI项目例会",at:"2026-11-24 09:15",url:"https://x.test/m",people:["许佳婷","陈娈娇"]}]`);
  evaluate('for(const i of D.items){const name=i.origin?.person;i.participants={initiator:null,executor:null,feedback:null,related:name?[name]:[]};}');
  const recent = evaluate("allPage()");
  for (const label of ["王客户","陈娈娇"]) assert.ok(recent.includes(label),label);
  assert.doesNotMatch(recent,/class="proj-grid"|搜索联系人、会议或群聊/);
  evaluate("S.listMenu=true"); for(const label of ["按来源","按联系人","按分工","按项目"]) assert.ok(evaluate("allPage()").includes(label)); evaluate("S.listMenu=false");
  assert.doesNotMatch(recent, /怎么分组|按类型/, "the way to look is switched on the left");
  evaluate('openClient("王客户")'); assert.match(evaluate("allPage()"),/<span class="pill amber">客户<\/span>/, "collapsed header shows read-only identity pill");
  assert.doesNotMatch(evaluate("allPage()"),/savePersonKind\(&quot;王客户&quot;/, "identity editing stays inside expanded panel");
  evaluate('S.pcOpen="王客户"'); assert.match(evaluate("allPage()"),/class="pc-foot"[\s\S]*修改身份（客户）/, "expanded footer has quiet identity edit button");
  evaluate('S.pcEditKind="王客户"; S.pcKindDraft="客户"'); assert.match(evaluate("allPage()"),/savePersonKind\(&quot;王客户&quot;\)/, "explicit save required after clicking 修改");
  evaluate('S.pcOpen=null; S.pcEditKind=null; S.pcKindDraft=null');
  evaluate('openListDirectory("people")'); const book = evaluate("allPage()");
  for (const label of ["搜索联系人","许佳婷","陈娈娇","王客户"]) assert.ok(book.includes(label), label);
  assert.ok(book.indexOf('>客户<span') < book.indexOf('>同事<span'), "clients first");
  // each group folds away with a click on its heading, and is remembered; a search still finds who is folded
  assert.match(book,/<button class="sec-h" aria-expanded="true" onclick="foldKind\('同事'\)">同事<span class="n">\d+<\/span>/);
  evaluate('foldKind("同事")'); const fold = evaluate("allPage()");
  assert.match(fold,/aria-expanded="false" onclick="foldKind\('同事'\)"/,"folded");
  assert.doesNotMatch(fold,/openPerson\(&quot;陈娈娇/,"fold hides colleague entries");
  evaluate('S.directoryQ="陈"'); assert.match(evaluate("allPage()"),/openPerson\(&quot;陈娈娇/,"search includes folded contacts"); evaluate('S.directoryQ=""');
  evaluate('foldKind("同事")'); assert.doesNotMatch(evaluate("allPage()"),/data-fold/, "and back");
  evaluate('openPerson("陈娈娇"); S.pcOpen="陈娈娇"'); const chen = evaluate("allPage()");
  assert.match(chen,/class="pc-foot"[\s\S]*修改身份（同事）/); assert.match(chen,/AI 空闲时将自动生成画像/, "nobody written about yet says so");
  evaluate('S.pcOpen=null');
  // someone from WeChat is a 好友 unless the owner says otherwise; the 好友 group comes after 同事
  assert.equal(evaluate('whoKind("微信里的人",false,true)'), "好友"); assert.equal(evaluate('whoKind("飞书外部",true,false)'), "客户");
  evaluate('openPerson("许佳婷")'); const folded = evaluate("allPage()");
  assert.ok(folded.includes("测试，负责走查") && folded.includes(">展开<"), "one line on who they are");
  assert.doesNotMatch(folded, /个人备注|AI 人物画像/, "the rest is folded away");
  evaluate('S.pcOpen="许佳婷"'); const xu = evaluate("allPage()");
  for (const label of ["AI 人物画像","重新生成","个人备注","优先参考此备注","共同参会记录","AI项目例会","聊天 7 条",">收起<"]) assert.ok(xu.includes(label), label);
  evaluate('openMeeting("m1")'); assert.equal(plain("[S.dim,S.ent]").join(), "recent,m:m1");
  const meet = evaluate("contextTitle()+allPage()");
  for (const label of ["AI项目例会","参会人","许佳婷","陈娈娇","会议记录 ↗","全部"]) assert.ok(meet.includes(label), label);
  evaluate('openPerson("陈娈娇")'); assert.equal(plain("[S.dim,S.who]").join(), "people,陈娈娇", "an attendee opens their page");
  evaluate('openListHome();S.listSplit="all";setListGroup("person")'); assert.doesNotMatch(evaluate("allPage()"),/class="proj-grid"/,"grouping is full-width");
  // a client: who they are, what to follow up (each can become an item), the dates to remember, and a word to 小清
  evaluate(`S.listContext={kind:"client",name:"王总"}; S.listSplit="all"; S.dim="people"; S.who="王总"; S.pcOpen=null; S.kdAsk=null; D.people=[{name:"王总",kind:"客户",guessed:false,messages:3,meetings:[],chats:[],last:"2026-11-26 10:00",style:"偏商务",
    text:"## 是谁\\n- 曼朗采购负责人，在谈明年续约（11-25 续约会）\\n\\n## 接下来怎么跟进\\n- 12-05 前发报价单：11-25 会上TA说等报价再定（11-25 续约会）",note:"",enough:true,
    dates:[{id:"d1",what:"合同到期",date:"2027-01-31",yearly:false,remind:[7],on:true,by:"AI",source:"11-25 续约会",next:"2027-01-31",left:65},
           {id:"d2",what:"生日",date:"03-12",yearly:true,remind:[7],on:false,by:"本人",next:"2027-03-12",left:105}]}]`);
  const client = evaluate("allPage()");
  for (const label of ["偏商务","曼朗采购负责人","接下来怎么跟进","12-05 前发报价单","11-25 会上TA说等报价再定","记成事项","盯着","合同到期","01-31","一次 · 还有 65 天 · 提前 7 天提醒 · 出处：11-25 续约会",
                       "每年 · 还有 105 天 · 不提醒","跟小清说","发送"]) assert.ok(client.includes(label), label);
  assert.match(client,/role="switch" aria-checked="true"[^>]*onclick="dateOn\(&quot;王总&quot;,'d1',false\)"/, "a date's reminder switches off in one click");
  assert.match(client,/class="pc-row off"/, "a date not reminded reads dimmer");
  evaluate('S.pcOpen="王总"'); const opened = evaluate("allPage()");
  assert.equal((opened.match(/12-05 前发报价单/g)||[]).length, 1, "the follow-ups are shown once, not again in the understanding");
  evaluate('S.pcOpen=null; followToItem("王总",0)');
  assert.equal(plain('[drafts.get("add-title"),drafts.get("add-note"),!!S.adding]').join("|"), "12-05 前发报价单|跟进客户「王总」：11-25 会上TA说等报价再定（11-25 续约会）|true", "记成事项: the new-item form, filled in");
  evaluate("addClose()");
  evaluate('D.items.push({n:990,title:"12-05 前发报价单",status:"未开始",who:"我"})');
  assert.doesNotMatch(evaluate("allPage()"),/<b>12-05 前发报价单<\/b>/, "made into an item: no longer suggested");
  evaluate('D.items=D.items.filter(i=>i.n!==990)');
  // worked out from the items and reminders (contacts.live): an item opens, a wait is only listed, the rest can become one
  evaluate('D.people[0].text+="\\n- #11：把报价单发给王总（12-05 前）\\n- 在等：王总确认预算 → 再报价\\n- 看要不要回TA 11-30 发来的：「价格能再谈吗」（还没收成事项）"');
  const worked = evaluate("allPage()");
  assert.match(worked,/<a href="#" onclick="openItem\(11\);return false">#11<\/a> 把报价单发给王总（12-05 前）<\/b><\/div><\/div>/, "already an item: it opens, no 记成事项");
  assert.match(worked,/<b>在等<\/b><span[^>]*>王总确认预算 → 再报价<\/span><\/div><\/div>/, "a wait is listed, not made into an item");
  assert.match(worked,/<b>看要不要回TA 11-30 发来的<\/b>[\s\S]*?记成事项/, "a message not taken in yet can become an item");
  evaluate('D.people[0].text=D.people[0].text.split("\\n- #11")[0]');
  evaluate('S.kdAsk={name:"王总",busy:true}'); assert.match(evaluate("allPage()"),/小清在改…/);
  evaluate('S.kdAsk={name:"王总",busy:false,reply:"好，改好了。",acts:["王总的「生日」记为 03-14（每年），提前 7 天提醒你"]}');
  assert.match(evaluate("allPage()"),/王总的「生日」记为 03-14（每年），提前 7 天提醒你　好，改好了。/, "what 小清 did and said, under the box");
  evaluate('S.kdAsk=null');
  // the calendar shows the client's days, every year for a yearly one; a click opens the client
  evaluate('S.calDay="2027-03-12"; S.calUndated=false'); const calc = evaluate("calendarPage()");
  assert.match(calc,/王总 · 生日/); assert.match(calc,/openClient\(&quot;王总&quot;\)/); assert.match(calc,/没开提醒/);
  evaluate('S.calDay="2028-03-12"'); assert.match(evaluate("calendarPage()"),/王总 · 生日/, "next year too");
  evaluate('S.calDay="2027-01-31"'); assert.match(evaluate("calendarPage()"),/王总 · 合同到期[\s\S]*提前 7 天提醒你/);
  // the reminder in 消息: says whose and when, a click opens the client
  const remindRow = evaluate('inboxRow({id:501,kind:"date",title:"王总 · 生日 · 03-05（周五，还有 7 天）",read:false,at:"2027-03-05T09:00:00+08:00",blocks:[{type:"text",text:"出处：本人说的"}],refs:[]},[])');
  assert.match(remindRow,/客户日期/); assert.match(remindRow,/王总 · 生日 · 03-05（周五，还有 7 天）/); assert.match(remindRow,/openClient\(&quot;王总&quot;\)/);
  evaluate('S.calDay=null; S.view="all"');
  evaluate("D.people=[]; D.meetings=[]; S.pcOpen=null");
  evaluate('openListHome(); S.dim="proj"; S.who=null');
  evaluate(`[D.items,D.inbox]=${keepAll}; S.view="all"; S.listSplit="need"; S.dim="type"`);
  assert.ok(!/62 改|输入指令|编号 \+ 动作/.test(html), "no command syntax shown to the owner");
  for (let step = 0; step < evaluate("OB.length"); step++) {  // the first-run guide: every step renders its own title
    evaluate(`S.ob={step:${step}}`);
    assert.ok(evaluate("obView()").includes(evaluate(`OB[${step}].title`)));
  }
  // the guide's last step and 今天 show each step the AI is on, how many are left and about how long
  evaluate('D.settings={...D.settings,engine:"driver:Antigravity",drivers:[{name:"Antigravity",online:true,model:"gemini-3"}],want_feishu:true,setup:{driver:{name:"Antigravity",online:true},asks:{feishu:{at:"x"}},doing:{feishu:{by:"Antigravity",step:"2/4 登录飞书",said:"请在浏览器里点授权"}},gave_up:{}}}; D.system={...D.system,listener:"运行中",record:{feishu_ready:false}}; D.memory={...D.memory,profile:{text:"",asked:{sources:["folders"]}}}');
  let board = evaluate("progressBoard(setupSteps())");
  for (const label of ["第 3 步，共 4 步","预计剩余约 10 分钟","接入飞书","2/4 登录飞书","需你操作：请在浏览器里点授权","生成画像","排队中"]) assert.ok(board.includes(label), label);
  evaluate('D.memory.organize={asked:{at:"x"}}'); board = evaluate("progressBoard(setupSteps())");
  for (const label of ["共 5 步","整理项目与版本","预计剩余约 14 分钟"]) assert.ok(board.includes(label), label);
  evaluate('D.memory.organize={}; D.memory.versions=[{id:1}]'); board = evaluate("progressBoard(setupSteps())");
  assert.match(board,/go\('mem'\)[^>]*>已整理 1 个版本，前往「记忆」查看/, "finished: one click to see it");
  evaluate('D.memory.versions=[]; S.organizedNow=false');
  assert.match(evaluate('(S.view="all",S.listSplit="need",S.dim="type",allPage())'),/pg-card/, "today shows the progress while the AI works");
  evaluate('D.settings.setup={driver:{},asks:{},doing:{},gave_up:{}}; D.settings.want_feishu=false; D.memory.profile={text:"x"}');
  assert.doesNotMatch(evaluate('(S.view="all",S.listSplit="need",S.dim="type",allPage())'),/pg-card/, "nothing going on: no progress card");
  // who sees the guide: a new owner; an owner from an older guide who was never got to know; the rest only hear what is new
  for (const [st, known, ob, news] of [[{onboarded:false},false,true,false],[{onboarded:true,guide_version:1},false,false,true],[{onboarded:true,guide_version:1},true,false,true],[{onboarded:true,guide_version:7},true,false,false],[{onboarded:true,guide_version:5},true,false,true],[{onboarded:true,guide_version:2},true,false,true]]) {
    const g = plain(`guideFor(${JSON.stringify(st)}, ${known?'{text:"岗位"}':'{text:""}'})`);
    assert.deepEqual([g.ob, g.news], [ob, news], JSON.stringify(st)+known);
  }
  assert.match(evaluate("newsView()"),/重新引导/); evaluate("S.ob=null; S.news=false");
  // no subscription that works here: the guide offers the subscriptions it found, and the paste-a-prompt way for any other AI
  const last = evaluate(`D.settings.drivers=[]; D.settings.engine="codex"; S.subs=[{name:"claude",label:"Claude Code",installed:false,state:"没装",detail:"这台电脑上没装"},{name:"codex",label:"Codex（ChatGPT）",installed:true,state:"没登录",detail:"点「登录」"}]; S.ob={step:OB.findIndex(x=>x.key==="ai"),copied:true}; obView()`);
  for (const label of ["选择驱动小清的 AI","连接后继续","openSub('codex')","openSub('claude')"]) assert.ok(last.includes(label), label);
  for (const gone of ["AI 提示词驱动","copySetupPrompt","等待将引导词发送给 AI","复制接入提示词"]) assert.ok(!last.includes(gone), "no prompt-driven way in the guide: "+gone);
  assert.match(evaluate('subDialog("codex")'), /subLogin\(/);
  assert.match(evaluate('subDialog("claude")'), /安装指南/);
  // Codex: one 「＋ 添加账号」 — it asks which kind (subscription sign-in, or an API address and key), done in the same place
  evaluate('S.subs=S.subs.map(x=>x.name==="codex"?{...x,state:"第三方中转",accounts:[{id:"",label:"默认账号",chosen:true,state:"第三方中转"}]}:x); S.codexAdd=false; S.codexApiForm=false');
  let codexDlg = evaluate('subDialog("codex")');
  assert.equal((codexDlg.match(/添加账号/g)||[]).length, 1, "one way to add an account"); assert.doesNotMatch(codexDlg,/添加 API 账号/);
  codexDlg = evaluate('S.codexAdd=true; subDialog("codex")');
  assert.match(codexDlg,/用 ChatGPT 订阅登录/); assert.match(codexDlg,/填写 API 地址和 Key/); assert.doesNotMatch(codexDlg,/id="codex-api-key"/);
  codexDlg = evaluate('S.codexApiForm=true; subDialog("codex")');
  assert.match(codexDlg,/id="codex-api-base"/); assert.match(codexDlg,/id="codex-api-key" type="password"/); assert.match(codexDlg,/addCodexApi\(\)/);
  evaluate('S.codexAdd=false; S.codexApiForm=false');
  // the item list: what is in progress comes first (an AI at work before 「进行中」), the rest keep their order
  const order = plain(`[{n:1,status:"未开始",due:"2026-01-01"},{n:2,status:"进行中",due:"2026-03-01"},{n:3,status:"未开始",due:"2026-02-01"},{n:4,status:"进行中",due:"2026-04-01",_ai:true}]
    .map(i=>({...i,__w:i._ai})).sort((a,b)=>{ const r=i=>i.__w?0:i.status==="进行中"?1:2; return r(a)-r(b)||byDue({...a,status:"x"},{...b,status:"x"}); }).map(i=>i.n)`);
  assert.deepEqual(order, [4,2,1,3]);
  assert.deepEqual(plain(`[{n:1,status:"未开始",due:"2026-01-01"},{n:2,status:"进行中",due:"2026-03-01"},{n:3,status:"未开始"}].sort(byDue).map(i=>i.n)`), [2,1,3], "byDue puts 进行中 first");
  assert.equal(evaluate('liveRank({n:999999,status:"进行中"})'), 1);
  assert.match(last,/<button class="btn pri" disabled onclick="obGo\(1\)">/, "the first time, the guide goes on only once the AI has set it up");
  assert.doesNotMatch(last,/先进去用|跳过|>关闭</);
  assert.match(evaluate('D.settings.onboarded=true; obView()'),/>关闭</, "an owner who already uses 小清 can leave the guide");
  // a signed-in subscription: pick it and 小清 can start; the models it answers with are there to pick; tools are connected in a terminal by it
  let sub = evaluate(`D.settings.onboarded=false; D.settings.want_wechat=true; D.settings.models={claude:""}; D.settings.setup={driver:{},asks:{},doing:{},gave_up:{}}; D.system.listener="运行中";
    S.subs=[{name:"claude",label:"Claude Code",installed:true,state:"订阅",detail:"已登录",who:"me@x.com",models:[{value:"",label:"账号默认（Opus 5.5）"},{value:"sonnet",label:"Sonnet 5.5"}],models_at:"11-27 19:00"}];
    D.settings.engine="claude"; D.settings.engine_sort="claude"; obView()`);
  assert.match(sub, /正在使用[\s\S]*账号默认（Opus 5.5）[\s\S]*Sonnet 5.5/);
  assert.match(sub, /接入进度[\s\S]*微信[\s\S]*等待开始[\s\S]*srcStart\('wechat'\)">开始/, "a chosen tool is connected by 小清 itself, not by an AI in a terminal");
  assert.doesNotMatch(sub, /setupAsk\(/); assert.match(sub, />下一步</, "a tool not yet connected does not hold the owner back");
  assert.match(evaluate(`D.settings.engine_sort="cindy"; mainAiCards()`), /统一使用 Claude/, "split: one click puts it back on one AI");
  // getting to know the owner goes on in the background: it does not hold up 开始使用; WeChat switched on but unreadable is not 「接好了」
  sub = evaluate(`D.memory.profile={scanning:{step:"读 Claude 的对话"}}; S.ob.started=true; D.system.wechat={enabled:true,installed:true,status:{ok:false,fda:"/Users/me/Applications/小清.app"}}; obView()`);
  assert.match(sub, />下一步</); assert.match(sub, /后台继续完善你的画像/);
  evaluate(`D.settings.sourcesetup={order:["wechat"],jobs:{wechat:{state:"needs",step:"超级清单后台读不到微信的聊天文件：要在系统设置里打开「完全磁盘访问」",action:"perm:fda"}}}`);
  sub = evaluate("obView()");
  assert.match(sub, /要你处理[\s\S]*完全磁盘访问[\s\S]*permGo\('fda'\)">去打开/, "WeChat on but unreadable is not 「接好了」: it says what is missing and where");
  assert.doesNotMatch(sub, /微信<\/b><span class="eng-state ok">已接入/);
  evaluate('delete D.settings.sourcesetup');
  evaluate('D.memory.profile={text:"x"}; D.system.wechat={}');
  evaluate('D.settings.engine_sort="claude"; delete D.settings.want_wechat; S.subs=null');
  evaluate('D.settings.onboarded=false; D.settings.drivers=[{name:"Codex",online:true}]; D.settings.engine="driver:Codex"; D.system.listener="运行中"; D.memory.profile={text:"x"}; D.settings.setup={driver:{},asks:{},doing:{},gave_up:{}}');
  assert.match(evaluate("obView()"),/>下一步</, "all set up: on to the finish page");
  evaluate('S.ob.step=OB.findIndex(x=>x.key==="done")'); { const fin=evaluate("obView()"); assert.match(fin,/进入超级清单/); assert.match(fin,/我已经在帮你看消息了/); assert.doesNotMatch(fin,/上一步|>关闭<|跳过/, "the finish page has one button"); }
  assert.doesNotMatch(last,/id="gemkey"|id="provider-key"|onclick="testEngine/, "onboarding keeps connection details in the selected dialog");
  evaluate("S.ob=null");
  evaluate('S.item=45; byN(45).status="进行中"; document.querySelector("#saybox").value="电话确认了"; sendNote(true)');
  assert.equal(evaluate("byN(45).closed.by"),"你");
  assert.ok(plain("(D.threads[45]||[]).some(m=>m.kind==='note'&&m.text==='电话确认了')"), "the note is on the item's record, which the conversation shows");
  assert.match(evaluate("closedText(byN(45))"),/你标记完成/);

  // A brief in the inbox opens in place as the whole report: groups, lines, each item's status NOW and its buttons.
  evaluate(`D.items=${JSON.stringify([
    {n:26,title:"核对清单",status:"待验收",who:"AI",url:"https://x.feishu.cn/docx/a"},
    {n:24,title:"定发布日期",status:"待确认",who:"我"},
    {n:9,title:"写周报",status:"进行中",who:"我",due:"2026-11-17"},
    {n:31,title:"算 ROI",status:"卡住",who:"AI",blocker:"缺收入导出"}])}; D.threads={}; D.deliverables={}; S.item=null; S.inline=null; S.openMsg=null;`);
  const brief={id:7,kind:"brief",title:"11/17 周二 · 早报",text:"1 场会 · 你要做 1 件",refs:[26],read:false,at:"2026-11-17T08:30:00",blocks:[
    {type:"text",text:"1 场会 · 你要做 1 件"},
    {type:"section",title:"今天的会 · 1 场",rows:[],more:"10:00  周会"},
    {type:"section",title:"今天你要做 · 1 件",rows:[{head:"#9 写周报",hint:"今天到期",url:null,actions:[],refs:[9]}],more:""},
    {type:"section",title:"AI 做好了，等你看 · 1 件",rows:[{head:"#26 核对清单",hint:"清单已整理",url:"https://x.feishu.cn/docx/a",actions:[],refs:[26]}],more:"还有 2 件，在看板里"},
    {type:"section",title:"需要你定 · 1 件",rows:[{head:"#24 定发布日期",hint:"还没定什么时候做完",url:null,actions:[],refs:[24]}],more:""},
    {type:"text",text:"[进入会议](https://vc.feishu.cn/j/1)"}]};
  // Older messages: a card that still told you what to reply, and a text brief.
  const oldCard={id:6,kind:"brief",title:"11/16 周一 · 早报",text:"",refs:[24,31],read:true,at:"2026-11-16T08:30:00",blocks:[
    {type:"section",title:"需要你定 · 1 件",rows:[{head:"#24 定发布日期",hint:"什么时候做完？回「24 周五」，不做回「24 不做」",url:null,actions:[],refs:[24]}],more:""},
    {type:"section",title:"AI 正在做 · 1 件",rows:[{head:"#31 算 ROI",hint:"AI 卡住：缺收入导出，补材料回「31 + 材料」",url:null,actions:[{label:"通过",cmd:"31 过"}],refs:[31]}],more:""},
    {type:"hint",text:"回复「编号 + 动作」就行：24 过 · 24 退 要改的地方"}]};
  const oldText={id:5,kind:"brief",title:"11/15 早报 · 会1场",text:"你要做\n#9 写周报 · 逾期1天",refs:[9,26],read:true,at:"2026-11-15T08:30:00",
    blocks:[{type:"text",text:"你要做\n#9 写周报 · 逾期1天\n等你验收\n#26 核对清单 · 清单已整理 [打开](https://x.feishu.cn/docx/a)\n其余3件 · [看板](https://x.feishu.cn/base/b) · 回复：26 过 / 26 退 意见"}]};
  evaluate(`D.inbox=${JSON.stringify([brief,oldCard,oldText])}; S.view="inbox"; S.inboxTab=""; S.inboxOld=true;`);
  let page=evaluate("inboxPage()");
  assert.match(page,/onclick="openMsg\(7\)"/,"a brief about one item still opens as a brief");
  assert.doesNotMatch(page,/今天你要做/,"closed until clicked");
  evaluate("openMsg(7)");
  assert.equal(evaluate("D.inbox[0].read"),true);
  page=evaluate("S.inboxOld=false; inboxPage()");
  for (const words of ["今天的会 · 1 场","10:00  周会","今天你要做 · 1 件","AI 做好了，等你看 · 1 件","需要你定 · 1 件","还有 2 件","收起"]) assert.ok(page.includes(words),words);
  assert.match(page,/onclick="openItem\(26\)"/);
  assert.match(page,/<span class="pill amber">待验收<\/span>/);
  assert.match(page,/act\(26,'approve'/,"same buttons as a list row");
  assert.match(page,/act\(24,'me'/); assert.match(page,/act\(24,'ai'/);
  assert.match(page,/act\(9,'done'/,"your own open item can be finished from the brief");
  assert.match(page,/href="https:\/\/x\.feishu\.cn\/docx\/a"[^>]*>打开文档/);
  assert.match(page,/href="https:\/\/vc\.feishu\.cn\/j\/1"[^>]*>进入会议 ↗/);
  assert.equal((page.match(/1 场会 · 你要做 1 件/g)||[]).length,1,"the first line is not repeated");
  await evaluate('apply(26,"approve",null)');               // a click in the brief acts like the list row
  page=evaluate("S.inboxOld=false; inboxPage()");
  assert.match(page,/<span class="pill green">已完成<\/span>/);
  assert.doesNotMatch(page,/act\(26,'approve'/);
  // The answer box opens in the brief it was clicked in, not on another row of the same item.
  evaluate('document.querySelector("#x").focus=()=>{}');
  evaluate('act(31,"answer","直接回答 AI 的问题",{closest:()=>({dataset:{msg:"6"}})})');
  assert.equal(evaluate("S.inline.at"),"6");
  assert.doesNotMatch(evaluate("inboxPage()"),/inline-31/,"brief 6 is closed");
  evaluate("openMsg(6)");
  page=evaluate("S.inboxOld=false; inboxPage()");
  assert.equal((page.match(/id="inline-31"/g)||[]).length,1);
  assert.doesNotMatch(page,/回「|回复「|退 要改的地方/,"old reply instructions are dropped, the whole footer too");
  assert.match(page,/什么时候做完？/); assert.match(page,/AI 卡住：缺收入导出/);
  assert.match(page,/act\(31,'answer'/);
  evaluate("S.inline=null; openMsg(5)");
  page=evaluate("S.inboxOld=false; inboxPage()");
  assert.match(page,/<div class="b-h">你要做<\/div>/);
  assert.match(page,/onclick="openItem\(9\)"/); assert.match(page,/逾期1天/);
  assert.doesNotMatch(page,/回复：/);
  assert.match(page,/>看板 ↗/);
  // An item shows the line it is on, offers likely relatives, and lets the owner replace the deliverable link.
  evaluate(`D.items=[{n:1,title:"标签调研",status:"完成",who:"AI",created:"2026-11-10",after:[2],before:[],related:[]},
    {n:2,title:"标签需求文档",status:"待验收",who:"AI",created:"2026-11-12",before:[1],after:[],related:[3],url:"https://x/docx/OLD"},
    {n:3,title:"标签上线排期",status:"未开始",who:"我",created:"2026-11-14",before:[],after:[],related:[2]}]; S.item=2; S.linking=null;`);
  let view=evaluate("S.detailInfo=null; itemView(byN(2))");   // 背景与要求 is open when the item opens
  assert.match(view,/前置事项[\s\S]*#1 标签调研/); assert.match(view,/可能相关[\s\S]*#3 标签上线排期[\s\S]*关联/); assert.match(view,/class="ds-file"[^>]*href="https:\/\/x\/docx\/OLD"[\s\S]*?更换文档/, "the deliverable is one file strip, replaceable right there");
  assert.match(evaluate('S.chip={n:3,kind:"add"}; itemView(byN(3))'),/dvOpen\(3,0\)">交付链接/); evaluate("S.chip=null");
  assert.match(view,/maybeHide\(2,3\)/);
  evaluate("maybeHide(2,3)");
  assert.doesNotMatch(evaluate("chainLine(byN(2))"),/可能相关/);
  assert.doesNotMatch(evaluate("chainLine(byN(3))"),/可能相关/);
  evaluate('byN(2).plan={brief:{related:[{title:"参考手册",url:"https://example.com/guide"}]}};S.dmenu=2');
  assert.match(evaluate("headMore(byN(2))"), /相关资料（1）/);
  assert.doesNotMatch(evaluate("documentRow(byN(2),false)"), /参考手册/);
  evaluate('act(2,"related_docs")'); assert.match(evaluate("itemInfoModal()"), /参考手册/);
  evaluate("S.relView=null;S.dmenu=null");
  await evaluate("linkByAge(2,3)");
  assert.deepEqual(plain("[byN(2).after,byN(3).before]"),[[3],[2]],"the item created first is the earlier step");
  await evaluate("setLink(1,2,false)");
  assert.deepEqual(plain("[byN(1).after,byN(2).before]"),[[],[]]);
  assert.equal(evaluate('CMD.link(2,"https://x/docx/NEW")'),"2 交付链接 https://x/docx/NEW");
  // Every path is the owner's choice: what is taken in, which tools are read, where briefs go; and items can be added by hand.
  evaluate('D.settings={intake_mode:"accepted",sources:{meetings:true,chats:false,tasks:true},brief_channel:"feishu"}; D.system={record:{feishu_ready:true}}; S.setTab="tool"; S.srcOpen={feishu:true}');
  let src=evaluate("sysPage()");
  for (const label of ["读会议","读聊天","读飞书任务","Slack","「AI 执行」"]) assert.ok(src.includes(label), label);
  evaluate('S.srcOpen={}');
  // 接哪些事: chosen per source in AI 做事 (an old link to 「mode」 lands there); assigned tasks can be taken while chats wait
  evaluate('D.settings.intake={tasks:"all",chats:"accepted",meetings:"accepted"}');
  let take=pane("mode");
  for (const label of ["自动接入规则","指派给我的任务","自动接入","确认后接入","暂停自动接入","开工"]) assert.ok(take.includes(label), label);
  assert.match(take,/ws-opt on" aria-pressed="true"\s*onclick="setIntake\('tasks','all'\)"/);
  assert.match(take,/ws-opt on" aria-pressed="true"\s*onclick="setIntake\('chats','accepted'\)"/);
  assert.match(take,/聊天消息<\/b><span>[^<]*当前未开启读取/, "a source that is not read says where to switch it on");
  await evaluate('setIntake("meetings","all")'); assert.equal(evaluate("D.settings.intake.meetings"),"all");
  evaluate('D.settings.intake_mode="manual"'); take=pane("work");
  assert.match(take,/已暂停：仅保留你手动新建的事项/); assert.doesNotMatch(take,/ws-opt on"[^>]*setIntake/, "paused: no source shows as taken");
  evaluate('D.settings.intake_mode="accepted"');
  assert.match(pane("notify"),/同步早晚简报至飞书/);
  evaluate('D.system={record:{feishu_ready:false}}');   // nothing connected: no Feishu switches, notifications stay in the app
  assert.match(pane("tool"),/setupAsk\('feishu'\)/); assert.doesNotMatch(pane("tool"),/读会议/);
  assert.match(pane("notify"),/所有提醒均仅在小清内显示/);
  await evaluate('setSetting("intake_mode","all")');
  assert.deepEqual(plain("[D.settings.intake_mode,D.settings.auto_assign,D.settings.prework_enabled]"),["all",true,true]);
  evaluate("addOpen()"); assert.match(evaluate("addView()"),/事项标题[\s\S]*执行方[\s\S]*创建/); evaluate("S.adding=null");
  // The inbox sorts by what the owner has to do, and says it in plain words.
  evaluate(`TODAY="2026-11-17"; D.items=[{n:65,title:"标签更新",status:"待验收",who:"AI"},{n:66,title:"付费归因",status:"完成",who:"AI"},{n:74,title:"加到总表",status:"未开始",who:"AI"}];
    D.inbox=[{id:1,at:"2026-11-17T09:00:00",kind:"done",title:"AI 做完了，请你验收",refs:[65],read:true,blocks:[]},
             {id:2,at:"2026-11-17T09:01:00",kind:"done",title:"AI 做完了，请你验收",refs:[66],read:true,blocks:[]},
             {id:3,at:"2026-11-17T09:02:00",kind:"new",title:"聊天 · 新增 1 件：AI #74",text:"回复：展开 74 看原话",refs:[74],read:true,blocks:[]},
             {id:4,at:"2026-11-16T12:29:00",kind:"prep",title:"13:00 复盘会",text:"30 分钟后开始",refs:[],read:true,blocks:[]},
             {id:5,at:"2026-11-17T12:46:00",kind:"system",title:"⚠ 会议「例会」有内容被校验拦掉了，可能漏了待办",text:"去掉 1 条",refs:[],read:true,blocks:[]}]; S.inboxTab="";`);
  assert.deepEqual(plain("D.inbox.map(inboxBucket)"), ["need","today","today","old","today"]);
  assert.equal(evaluate('inboxBucket({kind:"blocked",at:"2026-11-15T09:00:00",title:"AI 卡住，需要你补材料",refs:[],read:true})'),"old","an old question about an item that is gone asks nothing of the owner");
  page=evaluate("S.inboxOld=false; inboxPage()");
  assert.doesNotMatch(page,/>待我处理</,"no redundant 待我处理 section in 消息");
  assert.match(page,/全部动态[\s\S]*简报[\s\S]*系统消息[\s\S]*运行日志/);
  assert.match(page,/今天[\s\S]*#65 标签更新[\s\S]*#74 加到总表/);
  assert.match(page,/来自聊天/); assert.match(page,/展开更早动态（1 条）/);
  assert.doesNotMatch(page,/和录音对不上/, "the system's own notices are not in the owner's messages");
  assert.match(evaluate('S.inboxTab="brief"; inboxPage()'),/13:00 复盘会/);
  assert.match(evaluate('S.inboxTab="log"; inboxPage()'),/id="runlog-wrap"/);
  assert.match(evaluate('S.inboxTab="system"; inboxPage()'),/与录音不符，未采纳/); evaluate('S.inboxTab=""');
  assert.doesNotMatch(page,/校验拦掉|展开 74 看原话|13:00 复盘会/);
  assert.match(evaluate('S.inboxTab=""; S.inboxOld=true; inboxPage()'),/更早动态[\s\S]*13:00 复盘会/);
  // 交给 AI 的说明: the item detail shows the words the AI got, as they were
  evaluate('D.items=[{n:61,rid:"rec61",title:"写需求",status:"待验收",who:"AI"}]; PROMPTS.rec61={text:"## 共同规矩\\n读者没参加那场会",at:"11-26 15:00"}; S.tab="prompt"');
  const sent = evaluate("itemView(byN(61))");
  assert.match(sent, /AI 收到的说明/); assert.match(sent, /class="prompt-text">## 共同规矩/); assert.match(sent, /11-26 15:00 交给 AI 的完整说明/);
  evaluate('PROMPTS.rec61={text:"",at:""}'); assert.match(evaluate("itemView(byN(61))"), /尚未交由 AI 执行/);
  evaluate('S.tab="talk"');
  // 做事方式: one switch on 事项 for everything, one in the item for that item; the outline and the delivery are shown plainly
  evaluate(`D.settings={...(D.settings||{}),work_mode:"auto",specs:[{kind:"需求文档",state:"trial",label:"试用中",uses:3,passed:2,recent:3,reviewed:"",why:"",text:"## 结构\\n1. 背景",proposal:"## 结构\\n1. 背景\\n2. 验收"},{kind:"周报",state:"none",label:"还没有",uses:0,passed:0,recent:0,reviewed:"",why:"",text:"",proposal:""}]};
    D.items=[{n:71,rid:"rec71",title:"写切换模型需求",status:"卡住",who:"AI",blocker:"提纲好了：按这个提纲写吗？",work:{kind:"需求文档",spec:"试用中",mode:"auto",own_mode:"",outline:"## 提纲\\n1. 要解决什么问题",waiting_outline:true,review:[],fixed:0}},
             {n:72,rid:"rec72",title:"写周报",status:"待验收",who:"AI",work:{kind:"周报",spec:"草稿",mode:"careful",own_mode:"careful",outline:"",waiting_outline:false,review:["✓ 有结果","改了：补了风险"],fixed:1}}];
    D.deliverables={72:[{v:1,at:"11-26 18:00",summary:"本周周报",url:"https://x.feishu.cn/docx/a",confirm:"下周计划要不要加评审"}]}; D.inbox=[]; S.view="all"; S.listSplit="all"; S.dim="type"`);
  const bar = evaluate("wsSwitch()");   // the strategy switch (no longer at the foot of 事项)
  for (const label of ["AI 执行","快速","平衡","仔细","setGlobalMode","自动开工 · 新类型先出提纲 · 新类型加审一轮"]) assert.ok(bar.includes(label), label);
  assert.doesNotMatch(bar, /<select aria-label="做事方式"/, "no dropdown: the choices are on the page, with what the current one means");
  assert.match(bar, /class="on" role="radio" aria-checked="true"[^>]*>平衡</);
  // a mix of the three choices that is none of the ready-made ones is 自定义, and says what it is
  evaluate('D.settings.work_style={start:"ask",outline:"new",review:"list"}');
  const mixed = evaluate("wsSwitch()");
  assert.match(mixed, /aria-checked="true"[^>]*>自定义</); assert.match(mixed, /确认后开工 · 新类型先出提纲 · 按清单自查/);
  const work = evaluate('S.setTab="work"; sysPage()');
  for (const label of ["预设方案","自定义配置","开工","撰写前","完成后","自动开工","确认后开工","不生成提纲","每项均先出提纲","按清单自查","每项加审一轮","自定义","setStyle('start','auto')","会议中提及的事项"]) assert.ok(work.includes(label), label);
  assert.match(work, /class="ws-opt on" aria-pressed="true" onclick="setStyle\('start','ask'\)"/);
  await evaluate("setStyle('outline','never')"); assert.equal(evaluate("wsNow().preset"), "custom");
  await evaluate("setGlobalMode('careful')"); assert.deepEqual(plain("[wsNow().preset,wsNow().start,wsNow().outline,wsNow().review]"), ["careful","ask","always","always"]);
  await evaluate("setGlobalMode('auto')");
  const outline = evaluate("S.tab='progress'; itemView(byN(71))");   // waiting for the owner: above the tabs, not tucked away
  for (const label of ["提纲（待确认）","按提纲写","修改提纲…","要解决什么问题"]) assert.ok(outline.includes(label), label);
  assert.match(evaluate("S.tab='plan'; itemView(byN(71))"), /类型：需求文档 · 规格：试用中/); evaluate("S.tab='progress'");
  assert.doesNotMatch(outline, /不用等，继续/, "an outline waits for 按提纲写, not a generic continue");
  assert.deepEqual(plain("rowButtons(byN(71)).map(b=>b[0])"), ["按提纲写","修改提纲…"]);
  const donePlan = evaluate("S.tab='plan'; itemView(byN(72))"), done = evaluate("S.tab='progress'; itemView(byN(72))");
  for (const label of ["周报","规格：草稿","策略：仔细","v1","本周周报","待你确认","下周计划要不要加评审","通过","让 AI 再改"]) assert.ok((done+donePlan).includes(label), label);
  const cardAt=done.indexOf(">通过<");
  assert.ok(done.indexOf('class="xc-foot d-foot"')<done.indexOf('class="item-doc-row"') && done.indexOf("更换文档")<cardAt && cardAt<done.indexOf('id="xbbox"'), "the latest delivery and acceptance actions stay with the composer");
  assert.doesNotMatch(done,/自审 2 项|执行策略<\/span>|跟随全局|执行引擎/);
  assert.match(evaluate("toggleItemInfo(72,'result'); itemView(byN(72))"),/自审 2 项，已修正 1 处/);
  assert.match(donePlan,/执行策略/);
  assert.equal((done.match(/>通过</g)||[]).length,1);
  assert.match(donePlan, /aria-checked="true" onclick="event.stopPropagation\(\);setWorkMode\('careful'/, "this item's own mode is shown as chosen");
  assert.match(donePlan, /确认后开工 · 每项均先出提纲 · 每项加审一轮/, "and what it means");
  assert.match(evaluate("S.tab='plan'; itemView(byN(71))"), /跟随全局/); evaluate("S.tab='progress'");
  assert.equal((outline.match(/按提纲写/g)||[]).length, 1, "one place for each button");
  assert.match(evaluate('row({n:99,title:"交付",status:"待验收",who:"AI",url:"https://x.test/d"})'), /class="doc-link" href="https:\/\/x.test\/d"[^>]*>文档 ↗</, "the deliverable opens straight from the row");
  assert.doesNotMatch(evaluate('row({n:98,title:"无",status:"未开始",who:"我"})'), /doc-link/);
  // 事项详情：标题、说明、截止、负责都能就地改；「这件事」在 AI 内容之上；分页是 进展 / AI 计划 / 来源 / AI 工作记录
  evaluate(`D.items.push({n:130,rid:"rec130",title:"发报价给陈总",status:"未开始",who:"我",due:"2026-12-04",next:"先确认折扣再发",quote:"陈总：周五前把报价发我",source:"微信",criterion:"陈总回复收到"})`);
  let dview = evaluate("S.tab=null; S.chip=null; itemView(byN(130))");
  assert.match(dview, /class="d-title editable"[^>]*onclick="editTitle\(130\)"/);
  assert.match(dview,/先确认折扣再发/); assert.doesNotMatch(dview,/陈总：周五前把报价发我|AI 工作记录/);
  assert.match(dview,/aria-expanded="true"[^>]*>背景与要求<[\s\S]*class="info-pane" aria-label="背景与要求"[\s\S]*验收标准[\s\S]*陈总回复收到/, "背景与要求 is open by default");
  assert.doesNotMatch(evaluate('itemView({...byN(130),n:131,criterion:"",next:""})'), /class="info-pane"|暂无背景与要求/, "nothing to show: it stays closed");
  assert.match(dview,/AI 判断<\/button>/);
  assert.ok(dview.indexOf('class="dm source-chip"')<dview.indexOf('class="stage"') && dview.indexOf('class="info-tabs"')<dview.indexOf('class="d-body'));
  assert.match(evaluate("toggleItemInfo(130,'source'); itemView(byN(130))"), /原话[\s\S]*陈总：周五前把报价发我/);
  const bg=evaluate("toggleItemInfo(130,'background'); itemView(byN(130))");   // from 来源 back to 背景与要求
  assert.match(bg,/验收标准[\s\S]*陈总回复收到/); assert.doesNotMatch(bg,/陈总：周五前把报价发我/);
  assert.doesNotMatch(evaluate("toggleItemInfo(130,'background'); itemView(byN(130))"), /class="info-pane"/);
  assert.doesNotMatch(dview, />更多</); assert.doesNotMatch(dview, />对话</); assert.doesNotMatch(dview, />AI 会话</, "one name for each thing");
  assert.match(evaluate("S.tab='talk'; itemView(byN(130))"), /class="d-body/, "old tab names still land on the conversation"); evaluate("S.tab=null");
  evaluate('D.threads[130]=[{from:"system",kind:"log",text:"收进事项",at:"11-30 09:00"}]; S.dmenu=130');
  { const v=evaluate("itemView(byN(130))"); assert.doesNotMatch(v.replace(/<div class="d-menu"[^]*?<\/div>/,""), /操作记录/, "操作记录 is not in the conversation"); assert.match(v, /class="d-menu"[^]*操作记录（1）/, "it is in 「⋯」"); }
  evaluate('act(130,"log_view"); S.dmenu=null'); assert.match(evaluate("itemInfoModal()"), /#130 操作记录[\s\S]*收进事项/); evaluate("S.logView=null; D.threads[130]=[]");
  evaluate("editTitle(130)"); assert.match(evaluate("itemView(byN(130))"), /id="d-title-in"[^>]*value="发报价给陈总"/);
  evaluate("document.querySelector('#d-title-in').value='周五前发报价给陈总'"); await evaluate("saveTitle(130)"); evaluate("document.querySelector('x').value=''");
  assert.equal(evaluate("byN(130).title"), "周五前发报价给陈总"); assert.equal(evaluate("CMD.rename(130,'x')"), "130 改名：x");
  assert.equal(evaluate("CMD.describe(130,'a\\nb')"), "130 说明：a b"); assert.equal(evaluate("CMD.undate(130)"), "130 截止未定");
  evaluate("toggleChip(130,'due')"); let chipMenuView = evaluate("itemView(byN(130))");
  for (const t of ["今天","明天","周五","下周一","清除"]) assert.ok(chipMenuView.includes(`>${t}</button>`), t);
  assert.match(chipMenuView, /type="date" value="2026-12-04"/);
  evaluate("toggleChip(130,'who')"); chipMenuView = evaluate("itemView(byN(130))");
  assert.match(chipMenuView, /class="cm-opt on"[^>]*>我负责<\/button>/); assert.match(chipMenuView, /交给 AI/); assert.match(chipMenuView, /交给别人…/);
  // ＋ menu: calls carrying quotes (key:"background", => …) stay inside the attribute; no code leaks into the label
  evaluate("toggleChip(130,'add')"); chipMenuView = evaluate("itemView(byN(130))");
  const addMenu = chipMenuView.slice(chipMenuView.indexOf('class="chip-menu add-menu"'));
  const addLabels = [...addMenu.matchAll(/<button class="cm-opt[^"]*" onclick="[^"]*">([^<]*)<\/button>/g)].map(m => m[1]);
  assert.ok(addLabels.includes("关联其他事项") && addLabels.some(t => /人物$/.test(t)), addLabels.join("|"));
  assert.ok(addLabels.every(t => !/[()$'=;]/.test(t)), "菜单文字里混进了代码：" + addLabels.join("|"));
  assert.match(addMenu, /onclick="S\.chip=null;S\.detailInfo=\{n:130,key:&quot;background&quot;\};S\.linking=130;render\(\);setTimeout\(\(\)=&gt;\$\('#link-pick'\)\?\.focus\(\),30\)">关联其他事项</);
  evaluate("S.chip=null");
  // 小清's plan: one to look at first waits for the owner, shows what it will make, for whom, and when it is done
  const PLAN='{state:"waiting",tier:"先给你看",project:{name:"人生模拟器",kind:"项目",sure:"中"},goal:"定下第三阶段玩法",reader:"本人和设计同事",'
    +'done_when:["写清第三阶段为什么做","出 3 屏原型"],basis:[{text:"要用前两阶段的经历",from:"#118 退回意见"}],assumptions:["原型做成本地 HTML"],'
    +'steps:["读项目 README","写玩法说明"],skills:["frontend-design"],folders:["/x/人生模拟器"],question:""}';
  evaluate(`D.items.push({n:118,rid:"rec118",title:"人生模拟器开脑洞",status:"未开始",who:"AI",plan:${PLAN}})`);
  assert.ok(evaluate("needsYou(byN(118))"), "a plan waiting for the owner is something to do");
  assert.deepEqual(plain("listButtons(byN(118)).map(b=>b[0])"), ["查看计划","取消"], "a waiting plan is read before it is approved: lists only open it"); assert.deepEqual(plain("stepButtons(byN(118)).map(b=>b[0])"), ["查看计划"], "everywhere but under the plan: 查看计划");
  assert.match(evaluate("row(byN(118))"), /计划已生成，待确认/);
  let pv = evaluate("S.tab=null; itemView(byN(118))");   // a plan waiting for the owner: the detail opens on it
  assert.match(pv, /class="stage"[^>]*>[\s\S]*class="st done">写计划[\s\S]*class="st on">确认计划<\/span>[\s\S]*class="st ">AI 执行/, "the top shows where it is now and who it waits for");
  assert.deepEqual(plain('stageOf({...byN(130)}).steps'), ["收进","进行中","完成"], "my own item: a short way");
  assert.match(pv,/查看计划/); assert.match(pv,/id="plan-118"[\s\S]*>开始执行</);
  pv=evaluate("viewPlan(118); itemView(byN(118))");
  for (const label of ["xc-plan plan-pending","待你确认","先给你看","项目「人生模拟器」","把握中","定下第三阶段玩法","给 本人和设计同事","验收标准","出 3 屏原型","#118 退回意见","前提假设","开始执行","修改计划…","frontend-design"])
    assert.ok(pv.includes(label), label);
  assert.ok(pv.indexOf("查看计划") < pv.indexOf('id="plan-118"'), "the top says a plan waits and offers 查看计划; the full plan opens when requested");
  assert.equal(pv.split(">开始执行<").length - 1, 1, "开始执行 only under the plan: it is read before it is approved");
  assert.ok(pv.indexOf('id="plan-118"') < pv.indexOf(">开始执行<") && pv.indexOf(">开始执行<") < pv.indexOf(">修改计划…<"), "开始执行 / 修改计划 come right after the plan");
  await evaluate("approvePlan(118)"); pv = evaluate("S.tab=null; itemView(byN(118))");
  assert.ok(!evaluate("needsYou(byN(118))")); assert.doesNotMatch(pv, /验收标准/, "an agreed plan is out of the way, under its tab");
  assert.match(pv, /AI 判断<\/button>/); assert.match(evaluate("S.tab='plan'; itemView(byN(118))"), /验收标准/); evaluate("S.tab=null; S.fold=null");
  evaluate("byN(118).plan={state:'skipped',why:'x'}"); assert.match(evaluate("S.tab='plan'; itemView(byN(118))"), /计划尚未生成[\s\S]*重新规划/); evaluate("S.tab=null");
  assert.deepEqual(plain('inboxText({kind:"plan",title:"小清 · #118 的计划写好了，等你看一眼\\n定下",refs:[118]},byN(118)).slice(0,2)'), ["小清的计划","amber"]);
  // no 小清 block in AI 做事: what it may read is allowed once, all of it, in the guide (and can be taken back in 更多)
  evaluate('D.settings.xiaobo={access:false}');
  assert.doesNotMatch(evaluate('S.setTab="work"; sysPage()'), /能看的项目文件夹/);
  assert.ok(!plain("OB.map(o=>o.key)").includes("know"), "reading the owner's work is no longer a guide step: it is asked in 设置 and once after an update");
  await evaluate("xbAllow(true)"); assert.ok(evaluate("xbAllowed()"));
  evaluate("S.ob=null"); assert.match(evaluate('S.setTab="more"; sysPage()'), /小清访问权限[\s\S]*全部只读[\s\S]*收回权限/);
  evaluate('D.settings.xiaobo={access:false}'); assert.match(evaluate("newsView()"), /授权小清了解你的工作[\s\S]*全部授权/, "those who went through an older guide are asked once too");
  // talking with 小清: a page of its own, from the sidebar and from an item
  let xbSide = evaluate("sideHTML()");
  assert.match(xbSide, /class="brand-hit[^"]*"[^>]*onclick="xbReact\('excited'\);go\('xiaobo'\)"[\s\S]*class="xb-live brand-xb" data-mood="[a-z]+" src="\/xiaobo\/[a-z]+\.svg"[\s\S]*brand-name">小清/, "the face top-left opens the chat");
  // 小清 is alive: resting poses, little moves, reacting; what it shows follows what is going on
  evaluate('XB_LIFE.act="";XB_LIFE.asleep=false;XB_LIFE.rest="zen"'); assert.equal(evaluate("xbMood()"), "zen");
  evaluate('xbAct("wink")'); assert.equal(evaluate("xbMood()"), "wink", "a little move shows");
  evaluate('XB_LIFE.act="";XB_LIFE.asleep=true'); assert.equal(evaluate("xbMood()"), "sleepy", "nobody around: it dozes");
  evaluate('xbReact("surprised")'); assert.equal(evaluate("xbMood()"), "hello", "woken up by something: it says hello first");
  evaluate('XB_CHAT.thinking=true'); assert.equal(evaluate("xbMood()"), "thinking"); evaluate('XB_CHAT.thinking=false;XB_LIFE.act="";XB_LIFE.rest="idle"');
  assert.doesNotMatch(xbSide, /class="nav[^"]*" onclick="go\('xiaobo'\)"/, "no separate 小清 row");
  evaluate('XB_CHAT={messages:[],thinking:false,loaded:true}; S.view="xiaobo"');
  // several conversations: the title opens the list, a new one starts clean; the AI and model sit bottom right
  evaluate(`XB_CHAT={...XB_CHAT,cid:"aaaaaaaaaaaa",convs:[{id:"aaaaaaaaaaaa",title:"#118 开脑洞",at:"2026-11-27T15:00",project:"观己 App"},{id:"",title:"早上的",at:"2026-11-27T09:00"}],
    conv:{id:"aaaaaaaaaaaa",project:"观己 App",sources:["~/a/AGENTS.md","~/.claude/projects/x/memory/m.md"]},using:{engine:"claude",name:"Claude",model:"opus",label:"Opus"},
    choices:{claude:{name:"Claude",default:"",models:[["","账号默认"],["opus","Opus"]]},codex:{name:"GPT（Codex）",default:"gpt-x",models:[["gpt-x","gpt-x"]]}}}`);
  let xh = evaluate("xiaoboPage()");
  assert.match(xh, /class="xc-side"><button class="btn xs-new" onclick="xbNew\(\)"[\s\S]*xs-item on[\s\S]*#118 开脑洞[\s\S]*早上的[\s\S]*class="xh-t">#118 开脑洞[\s\S]*xh-proj[\s\S]*观己 App[\s\S]*参考 2 份/, "the conversations on the left, the one open on top of the chat");
  assert.match(xh, /class="xc-mp[^"]*"[\s\S]*<b>Claude · Opus<\/b>/, "the model shows bottom right, by its name");
  evaluate("S.xbModel=true"); xh = evaluate("xiaoboPage()");
  assert.match(xh, /xbSetModel\('claude','opus'\)"><span>Opus<\/span><i>✓<\/i>[\s\S]*GPT（Codex）[\s\S]*xbSetModel\('codex','gpt-x'\)/);
  evaluate("S.xbModel=false");
  assert.match(evaluate(`xbHim({id:"m1",from:"xiaobo",text:"好",at:"2026-11-27T15:01",model:"Claude · Opus",actions:[{ok:true,text:"按「观己 App」来",focus:true}]},true)`), /Claude · Opus · 11-27 15:01/);
  assert.doesNotMatch(evaluate(`xbHim({id:"m1",from:"xiaobo",text:"好",actions:[{ok:true,text:"按「观己 App」来",focus:true}]},true)`), /xc-acts/, "the project shows on top, not as a done line");
  { // 整理时段：第二天小清在对话里说昨晚改了哪些记忆，每条能撤销；已撤销的不再给按钮
    const said=evaluate(`xbHim({id:"s1",from:"xiaobo",model:"整理记忆",kind:"tidy_summary",text:"昨晚整理记忆，改了 2 条",actions:[{ok:true,text:"经验库：先给两版",undo:{memory:7}},{ok:true,text:"关于你：在做会员",undo:{memory:8},undone:true}]},false)`);
    assert.match(said,/经验库：先给两版<button class="lnk" onclick="xbMemUndo\(7\)">撤销<\/button>/);
    assert.match(said,/关于你：在做会员<span class="hint"[^>]*>已撤销<\/span>/);
    assert.doesNotMatch(said,/xbMemUndo\(8\)/);
    const run={chosen:true,mode:"work",days:[0,1,2,3,4],start:"09:00",end:"18:30",lead:30,state:{on:true,text:"运行中"},tidy:{time:"18:30",follows_end:true,deep_day:4}};
    const rc=evaluate(`runChooser(${JSON.stringify({run})},false)`);
    assert.match(rc,/每天整理[\s\S]*value="18:30" onchange="saveRun\(\{tidy_at:this.value\}\)"[\s\S]*跟着下班时间/);
    assert.match(rc,/每周深度整理[\s\S]*<button class="chip on" onclick="saveRun\(\{tidy_deep_day:4\}\)">周五<\/button>/);
    assert.doesNotMatch(evaluate(`runChooser(${JSON.stringify({run})},true)`),/每天整理/,"the guide keeps to the run time");
    evaluate('D.memory={...(D.memory||{}),round:{time:"18:30",text:"每天 18:30（下班后）整理一次，周五深度整理",last:"2026-11-30T18:42:00+08:00",running:false,asked:false}}; S.memTab="about"');
    assert.match(evaluate("memPage()"),/每天 18:30（下班后）整理一次，周五深度整理；上次 11-30 18:42<\/span><button class="btn" onclick="tidyNow\(\)">立即整理<\/button>/);
    evaluate('D.memory.round.running=true');
    assert.match(evaluate("memPage()"),/正在整理记忆，做完后小清会在对话里告诉你改了哪些/);
    assert.doesNotMatch(evaluate("memPage()"),/tidyNow\(\)/);
    evaluate('delete D.memory.round; S.memTab=null');
  }
  // the owner's words on the item go to the working AI; a note or what the owner did by hand (挂起、换链接) is only on record
  assert.match(evaluate(`xbMe({id:"t1",from:"me",kind:"thread",text:"退回：少了定价"},false)`), /class="xc-row me"[\s\S]*>给执行 AI<[\s\S]*退回：少了定价/);
  const kept = evaluate(`xbMe({id:"t2",from:"me",kind:"thread",note:true,text:"挂起：等法务确认第 3 条"},false)`);
  assert.match(kept, /class="xc-row me"[\s\S]*>记录<[\s\S]*挂起：等法务确认第 3 条/); assert.doesNotMatch(kept, /给执行 AI/);
  evaluate('XB_CHAT={messages:[],thinking:false,loaded:true}');
  let xc = evaluate("xiaoboPage()");
  for (const label of ["你好，我是小清","今天有哪些待处理事项？","以后给管理层看的文档","向小清提问或下达指令",'class="xc-send"','title="更多操作"','id="xbfile"']) assert.ok(xc.includes(label), label);
  evaluate('XB_CHAT={loaded:true,thinking:true,messages:[{from:"me",text:"#118 先别做原型",at:"2026-11-27T15:00"},{from:"xiaobo",text:"好，#118 只写玩法说明。",at:"2026-11-27T15:01",actions:[{ok:true,text:"已照办：118 + 不做原型"},{ok:false,text:"没办成（command）：x"}]}]}');
  xc = evaluate("xiaoboPage()");
  assert.match(xc, /xc-row me[\s\S]*先别做原型/); assert.match(xc, /onclick="openItem\(118,true\)">#118</, "an item named in the talk opens with one click, on its conversation");
  assert.match(xc, /✓ 已照办：118 \+ 不做原型/); assert.match(xc, /class="bad">! 没办成/); assert.match(xc, /id="xc-live"[\s\S]*正在工作…/);
  // the words come as they are said; what it does on the way shows under 「正在工作」; words sent meanwhile wait, and can be edited or taken back
  evaluate(`XB_CHAT={loaded:true,thinking:true,queued:["a","b"],live:{since:new Date(Date.now()-12000).toISOString(),answers:["a"],blocks:[{k:"text",t:"我先查一下"},{k:"step",t:"读 r118.json"},{k:"text",t:"#118 在等你验收"}]},
    messages:[{id:"a",from:"me",text:"#118 怎样了"},{id:"b",from:"me",text:"52 呢"}]}`);
  xc = evaluate("xiaoboPage()");
  const steps=evaluate('xbWorkRows(["核对尺寸","整理文档","- [ ] 等待发布"],true)');
  assert.doesNotMatch(steps,/class="st"/,"conversation steps do not use the stage bar’s dot");
  assert.match(steps,/aria-label="已完成">✓<\/span><span>核对尺寸/);
  assert.match(steps,/class="xc-step-icon pending" role="img" aria-label="未开始"><\/span><span>等待发布/);
  assert.match(steps,/aria-label="正在做"><span class="xc-spin"><\/span><\/span><span>整理文档/);
  assert.match(xc, /怎样了[\s\S]*id="xc-live"[\s\S]*正在工作…[\s\S]*1[12]s[\s\S]*xc-act note[\s\S]*我先查一下[\s\S]*✓<\/span><span>读 r118.json[\s\S]*xc-text">[\s\S]*在等你验收<span class="xc-caret">[\s\S]*52 呢[\s\S]*排队中 ↓/, "the live turn sits between the words it answers and the ones that wait");
  assert.match(xc, /class="xc-card busy"/, "busy: an empty box's send button stops it");
  evaluate('S.xbQ="b"'); xc = evaluate("xiaoboPage()");
  assert.match(xc, /xbEditStart\('b'\)">编辑<[\s\S]*xbWithdraw\('b'\)">取消发送</); assert.ok(!/xbWithdraw\('a'\)/.test(xc), "the words being answered cannot be taken back");
  evaluate('S.xbQ=null; S.xbEdit="b"'); xc = evaluate("xiaoboPage()");
  assert.match(xc, /正在下方输入框编辑…/); assert.match(xc, /xc-card busy editing[\s\S]*title="取消编辑（Esc）"/);
  evaluate('S.xbEdit=null');
  evaluate(`XB_CHAT={loaded:true,thinking:false,paused:true,queued:["b"],live:null,messages:[{id:"c",from:"xiaobo",text:"查过了。",steps:["读 a.md","搜 118","运行 rg 118"],seconds:75,stopped:true},{id:"b",from:"me",text:"52 呢"}]}`);
  xc = evaluate("xiaoboPage()");
  assert.match(xc, /已处理 1 分 15 秒 · 3 步 · 读取 1 个文件 · 搜索 1 次[\s\S]*查过了。[\s\S]*xbCopy\('c'\)[\s\S]*已停止/);
  assert.match(xc, /已暂停，队列中剩余 1 条消息暂不发送[\s\S]*xbResume\(\)">继续发送/, "after a stop the waiting words are held");
  // files: a picture is a thumbnail, any other file a card with its type and size; the item it is about is a chip too
  evaluate(`S.xbFiles=[{name:"截图.png",size:2048,image:true,url:"blob:x"},{name:"方案.pdf",size:1300000,image:false,path:"/p"},{name:"大.zip",size:0,err:"文件是空的"}]; S.xbN=118`);
  xc = evaluate("xiaoboPage()");
  assert.match(xc, /xc-ref">#118 人生模拟器[\s\S]*xc-img[\s\S]*src="blob:x"[\s\S]*PDF · 1.2 MB[\s\S]*xc-file bad[\s\S]*文件是空的/);
  evaluate('S.xbFiles=[]; S.xbN=null');
  // 「+」: add a file, or name an item; 「@」 opens the same list
  evaluate('S.xbMenu={q:"",sel:0}'); xc = evaluate("xiaoboPage()");
  assert.match(xc, /placeholder="搜索事项"[\s\S]*添加文件或图片…[\s\S]*事项[\s\S]*#118 人生模拟器/); assert.match(xc, /Enter 发送，Shift\+Enter 换行/);
  evaluate(`S.xbMenu={q:"#118",sel:0}`); assert.deepEqual(JSON.parse(evaluate("JSON.stringify(xbMenuItems().map(x=>x.n||x.kind))")), [118], "searching by number leaves only that item");
  evaluate('S.xbMenu=null');
  // 小清's face says how it is going: thinking while it works; the newest reply happy (for a moment) or oops; older ones still
  evaluate(`XB_CHAT={loaded:true,thinking:true,queued:[],live:{since:new Date().toISOString(),answers:[],blocks:[]},messages:[{id:"r",from:"xiaobo",text:"好"}]}`);
  xc = evaluate("xiaoboPage()");
  assert.match(xc, /src="\/xiaobo\/thinking.svg"[^>]*>[\s\S]*id="xc-live"/); assert.match(evaluate("sideHTML()"), /xiaobo\/thinking.svg/, "the sidebar shows it thinking too");
  evaluate(`XB_CHAT={loaded:true,thinking:false,queued:[],live:null,messages:[{id:"r0",from:"xiaobo",text:"早"},{id:"r1",from:"xiaobo",text:"办好了",actions:[{ok:true,text:"已照办"}]}]}`);
  xc = evaluate("xiaoboPage()");
  assert.match(xc, /<span class="xb-face"><\/span><div class="xc-turn">[\s\S]*早[\s\S]*xb-mood[\s\S]*\/xiaobo\/happy.svg[\s\S]*办好了/);
  assert.ok(!/xiaobo\/thinking.svg/.test(evaluate("sideHTML()")));
  evaluate(`XB_CHAT.messages.push({id:"r2",from:"xiaobo",text:"没回上来",failed:true})`);
  assert.match(evaluate("xiaoboPage()"), /\/xiaobo\/oops.svg[\s\S]*没回上来/);
  evaluate(`XB_CHAT={loaded:true,thinking:false,queued:[],live:null,messages:[]}`);
  assert.match(evaluate("xiaoboPage()"), /class="xb-live xb-av big" data-mood="[a-z]+" src="\/xiaobo\/[a-z]+\.svg"/, "the greeting is the live 小清");
  assert.match(evaluate("window.innerWidth=1200;S.tab='progress'; itemView(byN(118))"), /itemXbOpen\(118\)[^>]*>在左边的对话里聊这件事</, "over 小清's own page the item's chat is the one on the left: no second box"); evaluate("S.tab=null;delete window.innerWidth");
  // 事项里的聊天区就是小清对话页那一份：同一个输入框、模型切换、思考过程；没说过话的事项不在小清的对话列表里留空对话
  evaluate(`S.view="all"; XB_HOME=undefined; XB_CHAT={loaded:true,thinking:false,queued:[],live:null,messages:[],cid:"home1",using:{engine:"codex",label:"GPT",name:"Codex"},choices:{}}`);
  { const v=evaluate("itemView(byN(118))");
    assert.match(v, /class="d-body d-chat"[\s\S]*id="xbbox"[\s\S]*class="xc-model"/, "the item's chat is 小清's chat column: box, model switch");
    assert.doesNotMatch(v, /id="saybox"/, "no second, simpler box");
    assert.doesNotMatch(v,/在小清中打开|仅记备注/); }
  assert.deepEqual(plain("xbReq()"), {item:"rec118",n:118,title:evaluate("byN(118).title")}, "not started yet: asked for by the item, started by the first words");
  evaluate("closeItem()"); assert.equal(evaluate("XB_CHAT.cid"), "home1", "closing the item gives 小清's page its own conversation back"); assert.equal(evaluate("XB_CHAT.item"), null);
  evaluate("askXiaobo(118)"); assert.equal(evaluate("S.view"), "xiaobo"); assert.match(evaluate("xiaoboPage()"), /xc-ref">#118 /, "asked from an item: that item rides along as a chip");
  evaluate('S.xbN=null; S.view="all"');
  // 小清's brief comes first on the item: why, what to hand in, where it stands (the real material), what is missing
  evaluate(`byN(118).plan={state:"ok",tier:"先给你看",project:{name:"人生模拟器",kind:"项目",sure:"高"},goal:"想一个能讨论的玩法",reader:"本人",done_when:["讲清三件事"],steps:["读会议记录"],
    brief:{background:"11-26 例会上田沐说第三阶段太难，[会议记录](https://x/minutes?t=1)",deliver:"本周带一个能讲清的想法去讨论",status:"本人在写草稿",material:{url:"https://x/mine",title:"我的草稿",who:"本人"},gaps:["没写用户带走什么"]}}; byN(118).status="进行中"`);
  let pc = evaluate("planCard(byN(118))");
  assert.match(pc, /背景[\s\S]*href="https:\/\/x\/minutes\?t=1"[\s\S]*交付目标[\s\S]*本周带一个[\s\S]*当前进展[\s\S]*我的草稿[\s\S]*editReference\(118\)[\s\S]*更换文档[\s\S]*待补齐[\s\S]*没写用户带走什么/);
  assert.ok(!pc.includes("验收标准"), "the plan for the AI stays folded under the brief");
  evaluate(`byN(118).plan={state:"ok",owner:true,at:"11-27 18:00",project:{name:"人生模拟器",kind:"项目"},brief:byN(118).plan.brief}`);
  pc = evaluate("planCard(byN(118))");
  assert.match(pc, /已跟进进度[\s\S]*当前进展/); assert.ok(!pc.includes("查看计划"), "the owner's own item: just the brief");
  evaluate("byN(118).plan=null");
  // 交给你接着聊: the AI did its part; the owner talks it through in that AI's own conversation, then hands it back
  evaluate(`D.items.push({n:301,rid:"rec301",title:"人生模拟器开脑洞",status:"卡住",who:"AI",progress:"交给你接着聊",blocker:"交给你接着聊",
    sessions:[{job:"item-rec301-a",driver:"Codex",engine:"gpt",can_open:true,open_with:"chatgpt"}],
    handed:{job:"item-rec301-a",next:"三个玩法里选一个往下展开",choices:["人生倒带：从结局往回过","平行人生：同一天两种选择"],returned:false}})`);
  { const h=evaluate("byN(301)");
    assert.equal(evaluate("statusOf(byN(301))[0]"),"交给你接着聊"); assert.equal(evaluate("blockedAI(byN(301))"),false,"not 待答复");
    assert.equal(evaluate("needsYou(byN(301))"),true); assert.doesNotMatch(evaluate("pill(byN(301))"),/待验收|待答复/);
    const v=evaluate("S.tab=null; S.detailInfo=null; itemView(byN(301))");
    assert.match(v,/class="d-decide violet"[\s\S]*先做到这里，交给你接着聊：<b>三个玩法里选一个往下展开<\/b>[\s\S]*在 ChatGPT 中接着聊 ↗[\s\S]*聊完了，接着做/);
    assert.match(v,/chatDone\(301,'选这个方向：'\+this.dataset.c\)">人生倒带：从结局往回过/, "the directions are picked right there");
    assert.equal((v.match(/在 ChatGPT 中接着聊 ↗/g)||[]).length,1,"once on the first screen");
    assert.match(evaluate("stageBar(byN(301))"),/AI 执行<em>交给你接着聊<\/em>/);
    // in its conversation: the hand-off line carries the same buttons
    evaluate(`XB_CHAT={loaded:true,thinking:false,queued:[],live:null,conv:{item:"rec301"},messages:[{id:"t1",from:"xiaobo",kind:"thread",handoff:true,model:"Codex",text:"先做到这里，交给你接着聊。"}]}`);
    const chat=evaluate("xbChatCol(byN(301))");
    assert.match(chat,/先做到这里，交给你接着聊。[\s\S]*class="xc-hand"[\s\S]*在 ChatGPT 中接着聊 ↗[\s\S]*聊完了，接着做[\s\S]*平行人生/);
    // and in 小清's own page, the item's row says so with the same buttons
    assert.match(evaluate("xbJobRow(byN(301),true)"),/交给你接着聊[\s\S]*在 ChatGPT 中接着聊 ↗[\s\S]*聊完了，接着做/);
    assert.equal(evaluate("xbJobRow(byN(301),false)"),"","in the item the card says it once");
    evaluate("byN(301).handed.returned=true"); assert.doesNotMatch(evaluate("itemView(byN(301))"),/选这个方向/,"handed back: no more picking");
    evaluate("D.items=D.items.filter(x=>x.n!==301); XB_CHAT={messages:[],thinking:false,loaded:true}"); }
  // 挂起的事对方回了（Jira 评论）、AI 交付了等验收：小清页的进度条直接说、直接点；事项里只在「下一步」卡说一次、按钮只有一份
  { evaluate(`D.items.push({n:302,rid:"rec302",title:"等法务回复合同",status:"卡住",progress:"本人挂起",who:"我",blocker:"等法务回复"},{n:303,rid:"rec303",title:"写本周周报",status:"待验收",who:"AI"});
      D.threads={...(D.threads||{}),302:[{from:"jira",driver:"王律师 · Jira",text:"先挂着吧",at:"11-30 09:00"},{from:"me",kind:"note",text:"挂起：等法务回复",at:"11-30 10:00"},{from:"jira",driver:"王律师 · Jira",text:"第 3 条改好了，请看",at:"11-30 11:00",url:"https://jira.example/browse/LG-1"}]};
      D.deliverables={...(D.deliverables||{}),303:[{v:2,at:"11-30 12:00",summary:"本周周报",url:"https://x.feishu.cn/docx/w2"}]}`);
    assert.equal(evaluate("heardBack(byN(302)).text"),"第 3 条改好了，请看", "what they said after it was parked, not before"); assert.equal(evaluate("needsYou(byN(302))"),true);
    evaluate('D.threads[3025]=D.threads[302].slice(0,2)'); assert.equal(evaluate("heardBack({...byN(302),n:3025})"),null, "they spoke, then the owner parked it: nothing new");
    assert.equal(evaluate("statusOf(byN(302))[0]"),"等待中 · 对方已回复".replace("等待中",evaluate("TERM.status.blocked")));
    const heard=evaluate("xbJobRow(byN(302),true)");
    assert.match(heard,/class="xc-job ask red"[\s\S]*对方已回复<\/b>王律师 · Jira[\s\S]*第 3 条改好了，请看[\s\S]*>继续执行<[\s\S]*keepWaiting\(302\)">继续等/);
    const review=evaluate("xbJobRow(byN(303),true)");
    assert.match(review,/AI 已交付，待你验收<\/b>本周周报[\s\S]*href="https:\/\/x.feishu.cn\/docx\/w2"[^>]*>打开文档 v2 ↗/, "小清页：待验收就能打开文档");
    assert.equal(evaluate("xbJobRow(byN(302),false)"),"","in the item the card says it"); assert.equal(evaluate("xbJobRow(byN(303),false)"),"");
    const d302=evaluate("S.tab=null; S.detailInfo=null; itemView(byN(302))"), d303=evaluate("itemView(byN(303))");
    assert.match(d302,/对方已回复（王律师 · Jira）：<b>第 3 条改好了，请看<\/b>[\s\S]*keepWaiting\(302\)">继续等/);
    assert.equal((d302.match(/>继续等</g)||[]).length,1,"one 继续等"); assert.equal((d303.match(/href="https:\/\/x.feishu.cn\/docx\/w2"/g)||[]).length,1,"one way to open the delivery"); assert.equal((d303.match(/>通过</g)||[]).length+(d303.match(/>可以用</g)||[]).length,1);
    const prevView=evaluate("S.view"), prevItem=evaluate("S.item");
    const linkedReview=evaluate("S.view='xiaobo'; S.item=null; xbLeaveItem(); XB_CHAT.conv={item:'rec303'}; xbChatCol()");
    assert.match(linkedReview,/class="xc-foot">[\s\S]*?aria-label="交付验收"[\s\S]*?更换文档[\s\S]*?>通过<[\s\S]*?让 AI 再改[\s\S]*?id="xbbox"/);
    assert.equal((linkedReview.match(/>通过</g)||[]).length,1);
    const edited=evaluate("dvOpen(303,2,true); xbChatCol()");
    assert.match(edited,/aria-label="交付验收"[^]*?id="dv-url"[^]*?dvSave\(303,2\)/);
    evaluate("dvClose(); byN(303).status='完成'");
    const accepted=evaluate("xbChatCol()");
    assert.match(accepted,/aria-label="最新交付"[^]*?href="https:\/\/x.feishu.cn\/docx\/w2"/);
    assert.doesNotMatch(accepted,/aria-label="交付验收"|>让 AI 再改</);
    evaluate(`byN(303).status="待验收"; XB_CHAT.conv={}; S.view=${JSON.stringify(prevView)}; S.item=${JSON.stringify(prevItem)}`);
    evaluate('byN(302).progress=""'); assert.equal(evaluate("heardBack(byN(302))"),null,"only a parked item waits for the other side");
    evaluate('byN(302).progress="本人挂起"; D.threads[302].push({from:"me",text:"看过对方的回复，继续等",at:"11-30 11:05"})');
    assert.equal(evaluate("heardBack(byN(302))"),null,"answered or kept waiting: the mark goes");
    // 对话里：交付带「打开文档 vN」和待你确认；Jira 消息带「查看原文」；没有链接的不出按钮
    const dv=evaluate(`xbHim({id:"t9",from:"xiaobo",kind:"thread",model:"交付",v:2,url:"https://x.feishu.cn/docx/w2",confirm:"要不要加评审",text:"交付 v2：本周周报"},false)`);
    assert.match(dv,/class="xc-link"><a class="btn pri" href="https:\/\/x.feishu.cn\/docx\/w2" target="_blank" rel="noopener">打开文档 v2 ↗<\/a><span class="hint"[^>]*>待你确认：要不要加评审/);
    assert.match(evaluate(`xbHim({id:"t10",from:"xiaobo",kind:"thread",model:"王律师 · Jira",url:"https://jira.example/browse/LG-1",text:"第 3 条改好了"},false)`),/<a class="btn" href="https:\/\/jira.example\/browse\/LG-1"[^>]*>查看原文 ↗/);
    assert.doesNotMatch(evaluate(`xbHim({id:"t11",from:"xiaobo",text:"好"},false)`),/xc-link/);
    assert.match(html,/\.xc-link\{display:flex/);
    evaluate("D.items=D.items.filter(x=>![302,303].includes(x.n))"); }
  // 小清's plan puts directions to the owner: picked right in the plan, and that starts it
  evaluate(`byN(118).plan={state:"waiting",revision:"r1",tier:"先给你看",project:{name:"人生模拟器",kind:"项目",sure:"高"},goal:"想一个能讨论的玩法",reader:"本人",done_when:["讲清三件事"],steps:["读会议记录"],
    handoff:{mode:"先做几步再交给你",why:"开脑洞",stop_at:"列出 3 个玩法后交给你",choices:["人生倒带","平行人生"]}}; byN(118).status="未开始"; byN(118).who="AI"`);
  assert.match(evaluate("planPending(byN(118))"),/选一个方向开始[\s\S]*approvePlan\(118,this.dataset.c\)">人生倒带/);
  assert.match(evaluate("planPending(byN(118))"),/走哪条路[\s\S]*aria-checked="true"[^>]*>先做几步再交给你<[\s\S]*列出 3 个玩法后交给你[\s\S]*开脑洞/, "which way it goes, and where the AI stops, read before saying go");
  assert.match(evaluate("planPending(byN(118))"),/setRoute\(118,'后台做完'\)">后台做完</, "the owner can change the way");
  evaluate("byN(118).plan.handoff={mode:'AI 做完'}"); assert.match(evaluate("routeView(byN(118))"),/aria-checked="true"[^>]*>后台做完</, "an older plan went all the way");
  evaluate("byN(118).plan.handoff={mode:'先做几步再交给你',why:'开脑洞',stop_at:'列出 3 个玩法后交给你',choices:['人生倒带','平行人生']}");
  evaluate(`XB_CHAT={loaded:true,thinking:false,queued:[],live:null,conv:{item:byN(118).rid},messages:[{id:"p1",from:"xiaobo",kind:"thread",current_plan:true,model:"小清",text:"计划写好了，等你看一眼：想一个能讨论的玩法。\\n\\n**步骤**\\n1. 读会议记录"}]}`);
  evaluate('XB_CHAT.item="rec118"; XB_CHAT.messages[0].at="2026-12-01T15:53:00"; XB_CHAT.messages.unshift({id:"old",from:"xiaobo",kind:"thread",model:"小清",text:"计划：先读旧资料",at:"2026-12-01T14:00:00"})');
  for(const view of ["xbChatCol(byN(118))","xbChatCol()"]){
    const c=evaluate(view);assert.doesNotMatch(c,/<details class="chat-plan"|查看完整计划/);
    assert.match(c,/执行计划[\s\S]*v1[\s\S]*旧版，已被 v2 替代[\s\S]*先读旧资料/);
    assert.match(c,/执行计划[\s\S]*v2[\s\S]*12-01 15:53[\s\S]*待你确认[\s\S]*读会议记录[\s\S]*approvePlan\(118,this.dataset.c\)">平行人生/);
    assert.equal(c.split(">开始执行<").length-1,1);
  }
  {
    const saved=plain("XB_CHAT.messages");
    const at="2026-12-01T15:51:01+08:00",model="Codex · GPT-6.1 Sol";
    const run={id:"run-a",at,ended:at,kind:"item_run",from:"xiaobo",status:"done",model,seconds:0,steps:[]};
    const chat={id:"answer-a",at,from:"xiaobo",text:"两处节点已核对",model};
    const reply={...chat,id:"t3",kind:"thread",sender:"ai",driver:model};
    for(const pair of [[chat,reply],[reply,chat]]){
      evaluate("XB_CHAT.messages="+JSON.stringify([run,...pair]));
      for(const view of ["xbChatCol(byN(118))","xbChatCol()"]){
        const page=evaluate(view);
        assert.equal(page.split(chat.text).length-1,1);
        assert.match(page,/brand-ic[^>]*>[\s\S]*?Codex · GPT-6.1 Sol[\s\S]*?处理了 0 秒[\s\S]*?两处节点已核对/);
        assert.equal(page.split("处理了 0 秒").length-1,1);
        const pending=page.match(/<article class="xc-plan plan-pending"[\s\S]*?<\/article>/)[0];
        assert.doesNotMatch(pending,/class="plan-card|src="\/xiaobo\/|class="pill amber"><\/span>/);
        assert.equal((pending.match(/>开始执行</g)||[]).length,1);
      }
    }
    // the run's words live in the AI's own conversation: read from there; its whole process opens from the turn; unreadable → the summary and where to open it
    {
      const native={...reply,id:"t4",text:"两处节点已核对（读自 Codex 原对话）",native:"Codex"};
      const away={...reply,id:"t5",text:"两处节点已核对…",open:{job:"item-rec118-a",app:"Codex",open_with:"chatgpt"}};
      for(const view of ["xbChatCol(byN(118))","xbChatCol()"]){
        evaluate("XB_CHAT.messages="+JSON.stringify([{...run,job:"item-rec118-a"},native]));
        const page=evaluate(view);
        assert.match(page,/处理了 0 秒[\s\S]*openTranscript\(this.dataset.job,true\)">完整过程<[\s\S]*读自 Codex 原对话/, view+": the whole process, this run's part");
        assert.ok(page.includes('data-job="item-rec118-a"'));
        assert.doesNotMatch(page,/这台电脑上读不到/);
        evaluate("XB_CHAT.messages="+JSON.stringify([{...run,job:"item-rec118-a"},away]));
        const off=evaluate(view);
        assert.match(off,/两处节点已核对…[\s\S]*全文在 Codex 的原对话里，这台电脑上读不到，上面是摘要。[\s\S]*continueChat\(this.dataset.job\)">在 ChatGPT 中打开 ↗</, view+": the summary, and where to open it");
      }
      assert.doesNotMatch(evaluate(`awayNote({job:"j",app:"Gemini",open_with:""})`),/<button/, "nowhere to open it here: only says so");
    }
    for(const other of [{...chat,model:"Claude · Opus 5.5"},{...chat,at:"2026-12-01T15:54:00+08:00"},{...chat,actions:[{ok:true,text:"已更新"}]}]){
      evaluate("XB_CHAT.messages="+JSON.stringify([run,reply,other]));
      assert.equal(evaluate("xbChatCol(byN(118))").split(chat.text).length-1,2);
    }
    evaluate("XB_CHAT.messages="+JSON.stringify(saved));
  }
  evaluate('byN(118).plan.state="ok"');assert.match(evaluate("xbChatCol(byN(118))"),/已确认[\s\S]*读会议记录/);
  assert.doesNotMatch(evaluate("xbChatCol(byN(118))"),/>开始执行</);
  evaluate('XB_CHAT={messages:[],thinking:false,loaded:true}; byN(118).plan=null');
  // the acceptance card: what 小清's check found, each point of the plan, and which of the owner's earlier words were followed
  evaluate(`byN(118).plan=${PLAN}; byN(118).plan.state="ok"; byN(118).status="待验收"; D.deliverables[118]=[{v:1,summary:"原型三屏",url:"https://x/d"}];
    byN(118).plan.basis.push({text:"给老板看的先讲用途",from:"#45 退回意见"});
    byN(118).plan.check={state:"passed",round:1,summary:"三屏都能点，写清了为什么做",problems:[]};
    byN(118).plan.evidence=[{item:"写清第三阶段为什么做",status:"做到",where:"## 为什么做"},{item:"出 3 屏原型",status:"没法验证",why:"设计稿没权限"}]`);
  pv = evaluate("S.tab='progress'; itemView(byN(118))");
  assert.match(pv,/原型三屏/); assert.doesNotMatch(pv,/核对通过：三屏都能点/);
  pv=evaluate("toggleItemInfo(118,'result'); itemView(byN(118))");
  for (const label of ["核对通过：三屏都能点","✓</b>写清第三阶段为什么做","## 为什么做","?</b>出 3 屏原型","设计稿没权限","本次已遵循以下历史要求","给老板看的先讲用途","通过","让 AI 再改"])
    assert.ok(pv.includes(label), label);
  assert.deepEqual(plain("listButtons(byN(118)).map(b=>b[0])"), ["通过","让 AI 再改","取消"]);
  evaluate('byN(118).plan.check={state:"failed",round:2,summary:"还差",problems:["读者：开头先讲用途"]}');
  assert.match(evaluate("itemView(byN(118))"), /经两轮核对仍有以下问题，请重点检查[\s\S]*开头先讲用途/);
  await evaluate("apply(118,'usable',null)"); assert.equal(evaluate("byN(118).status"), "完成");
  evaluate("D.items=D.items.filter(i=>i.n!==118); S.setTab=null");
  // Lists keep completion/cancel available alongside the current AI decisions.
  assert.deepEqual(plain('listButtons({n:98,title:"无",status:"未开始",who:"我"}).map(b=>b[0])'), ["取消"]);
  assert.deepEqual(plain("listButtons(byN(71)).map(b=>b[0])"), ["按提纲写","修改提纲…","取消"]);
  assert.deepEqual(plain('listButtons({n:97,title:"完",status:"完成",who:"我"}).map(b=>b[1])'), ["restore"]);
  assert.match(evaluate('row({n:98,title:"无",status:"未开始",who:"我"})'), /class="ck-hit"[^>]*title="完成"[^>]*onclick="event.stopPropagation\(\);quickDone\(98\)"/);
  assert.doesNotMatch(outline, /## 提纲/, "the outline reads as headings, not as # marks");
  // no built-in workflows any more: no 「建议按…来做」 card on an item, no 工作流 tab in the memory
  assert.doesNotMatch(evaluate("itemView(byN(71))"), /flow-card|建议按|这类事以前没做过/);
  assert.doesNotMatch(evaluate('S.memTab=null; memPage()'), /工作流/); evaluate("S.memTab=null");
  // 本机其他 AI 的资料: what was read from each, when, and a switch per source; cloud apps say they cannot be read
  evaluate(`D.settings.aisources=[{key:"ai:claude",name:"Claude Code",found:true,readable:true,allowed:true,counts:{memory:14,rules:2,skill:160,chat:40},last_sync:"2026-12-01T10:05:00+00:00",off:false},
    {key:"ai:codex",name:"Codex",found:true,readable:true,allowed:true,counts:{},last_sync:"",off:true},
    {key:"ai:chatgpt",name:"ChatGPT",found:true,readable:false,allowed:false,counts:{},last_sync:"",off:false},
    {key:"project:/Users/me/Angles",name:"Angles",found:true,readable:true,allowed:true,counts:{rules:1},last_sync:"2026-12-01T10:05:00+00:00",off:false,project:true}]`);
  const aiSrc = evaluate("aiSourcesView()");
  for (const label of ["本机其他 AI 的资料","Claude Code","读了：记忆 14、规则 2、技能 160、对话 40","最近同步","已关掉：不再读取，读过的内容已从本机删除",
                       "聊天和记忆存在云端，这台电脑上读不到","项目","aiSourceOff(&quot;ai:claude&quot;,true)","aiSourceOff(&quot;ai:codex&quot;,false)"]) assert.ok(aiSrc.includes(label), label);
  assert.ok(!aiSrc.includes("aiSourceOff(&quot;ai:chatgpt&quot;"), "nothing to switch off where nothing can be read");
  assert.ok(evaluate("aboutView()").includes("本机其他 AI 的资料"), "on the 关于你 page, under what the AI may look at");
  evaluate("D.settings.aisources=[]");
  const specCards = evaluate("specsView()");
  for (const label of ["需求文档","试用中","近 3 次一次通过 2 次","尚未沉淀规范：","周报","提炼每类交付的记忆模板","立即整理"]) assert.ok(specCards.includes(label), label);
  // 我的交付物: the owner's own kinds, found in what they wrote, with the examples and where they live
  evaluate(`D.settings.specs=[{kind:"渠道复盘表",state:"draft",label:"草稿",uses:0,passed:0,recent:0,by:"history",like:"数据汇总",where:"飞书运营盘点",audience:"老板",
    examples:[{title:"11 月第 3 周渠道复盘",url:"https://x.feishu.cn/sheets/a"}],text:"## 结构\\n1. 结论"},...D.settings.specs]; D.settings.catalog={at:"2026-11-26T18:00:00"}`);
  const own = evaluate("specsView()");
  for (const label of ["渠道复盘表","整理自历史文档","11 月第 3 周渠道复盘 ↗","存放于 飞书运营盘点","受众：老板","上次整理于 11-26","重新整理"]) assert.ok(own.includes(label), label);
  evaluate("S.catalogAsked=true"); assert.match(evaluate("specsView()"), /已加入队列，AI 空闲时将自动分析历史文档/); evaluate("S.catalogAsked=false");
  // 记忆模板: every sentence says where it came from; every change is a version, and a feedback change can be taken back
  evaluate(`D.settings.specs=[{kind:"需求文档",state:"trial",label:"试用中",uses:2,passed:1,recent:2,by:"habits",like:"需求文档",examples:[{title:"需求文档模板",url:"https://x.feishu.cn/docx/T"}],
    text:"## 结构\\n- 按背景、目标、需求、验收写（来自《需求文档模板》）",template:{version:2,needs_prototype:true,aliases:["PRD"],
    sources:[{id:"D1",label:"《需求文档模板》",url:"https://x.feishu.cn/docx/T",type:"doc"},{id:"A2",label:"本人在 Cindy 里交代的（12-01）",type:"ai_chat",text:"我要的是背景、目标、需求、验收这个框架"}],
    history:[{v:2,at:"12-01 18:00",by:"反馈",why:"#176 你说：要画原型",undone:false,changes:[{section:"必有内容",before:null,after:"每个状态一张原型图"}]},
             {v:1,at:"12-01 17:00",by:"提炼",why:"从你自己写的 6 份文档提炼",undone:false,changes:[{section:"结构",before:null,after:"按背景、目标、需求、验收写"}]}]}},...D.settings.specs]`);
  const tpl = evaluate("specsView()");
  for (const label of ["从你自己写的东西里提炼","出处（2）","《需求文档模板》 ↗","本人在 Cindy 里交代的（12-01）","我要的是背景、目标、需求、验收这个框架","改动记录（第 2 版）",
                       "第 2 版","#176 你说：要画原型","「必有内容」加了 「每个状态一张原型图」","specUndo(&quot;需求文档&quot;,2)"]) assert.ok(tpl.includes(label), label);
  assert.ok(tpl.includes("specUndo(&quot;需求文档&quot;,1)"), "what was distilled can be taken back too");
  // two things the owner said that disagree, undecided: 待本人确认, on the template's card, and once at the top of the memory page
  evaluate(`D.settings.specs[0].template.conflicts=[{id:"C1",section:"依据怎么标",told:false,lines:["链接放文末","链接放在用到的那段"]}]`);
  const cf = evaluate("specsView()");
  for (const label of ["待你确认：「依据怎么标」里这几句说法冲突","「链接放文末」","specChoose(&quot;需求文档&quot;,&quot;C1&quot;,1)","specChoose(&quot;需求文档&quot;,&quot;C1&quot;,'both')","不冲突，都留着"])
    assert.ok(cf.includes(label), label);
  evaluate("S.memTab='about'");
  const top = evaluate("memPage()");
  assert.ok(top.includes("你有 1 处说法冲突，需要你定以哪句为准") && top.includes("「需求文档」1 处"), "told at the top of the memory page");
  evaluate(`D.settings.specs[0].template.conflicts[0].told=true`);
  assert.ok(evaluate("memPage()").includes("你有 1 处说法冲突"), "still there while the page is open");
  evaluate("S.cfNotice.list=[]");
  assert.ok(!evaluate("memPage()").includes("说法冲突，需要你定"), "once: not again after it was told");
  assert.ok(evaluate("specsView()").includes("待你确认："), "it stays on the template's card until decided");
  evaluate(`delete D.settings.specs[0].template.conflicts`);
  const carried = evaluate(`carriedView({carried:{summary:"这次带给 AI 的记忆：必带 2 条、全文 1 条、只给目录 3 条，记忆正文共 1,200 字；整份说明 9,000 字",used:["Cindy · 小组件按苹果规范"],
    items:[{name:"本人的「需求文档」写法",tier:"must",chars:800},{name:"Cindy · 小组件按苹果规范",tier:"full",chars:400},{name:"上一版交付",tier:"index",chars:0}]}})`);
  for (const label of ["必带 2 条、全文 1 条、只给目录 3 条","<b>必带</b>本人的「需求文档」写法","800 字","<b>全文</b>Cindy · 小组件按苹果规范","用到了","<b>目录</b>上一版交付"]) assert.ok(carried.includes(label), label);
  assert.ok(!carried.includes("<details"), "what was given is shown, not folded away");
  assert.equal(evaluate("carriedView({})"), "");
  const told = evaluate(`xbHim({id:"t1",from:"xiaobo",kind:"thread",model:"系统",text:"改了「需求文档」记忆模板的「必有内容」，加了一句：「每个状态一张原型图」。不对的话点「撤销」改回去。",undo:{kind:"需求文档",v:2}},false)`);
  assert.match(told, /改了「需求文档」记忆模板[\s\S]*onclick="specUndo\(&quot;需求文档&quot;,2\)">撤销</, "said in the conversation, with 撤销 right there");
  assert.match(evaluate(`xbHim({id:"m9",from:"xiaobo",text:"好",actions:[{ok:true,text:"改了「需求文档」记忆模板的「标题」",undo:{kind:"需求文档",v:3}}]},false)`), /specUndo\(&quot;需求文档&quot;,3\)/);
  const native = evaluate(`nativeView({id:7,native:[
    {ai:"Claude Code",how:"edit",name:"标题带版本",description:"需求标题带版本号",text:"标题带版本号",full:true,path:"/h/.claude/projects/p/memory/feedback_a.md",undo:true},
    {ai:"Cindy",how:"tell",name:"需求写短",description:"",text:"只写这次改的",full:true,path:"/c/feedback_b.md"},
    {ai:"项目里的规则文件",how:"read",name:"AGENTS",description:"",text:"先读背景",full:true,path:"/p/AGENTS.md"}]})`);
  for (const label of ["各 AI 在这个项目里记的（3 条，存在各自的地方）","<b>Claude Code</b> · 标题带版本","nativeEditStart(7,0)\">改<","撤销上次修改","nativeEditStart(7,1)\">让 Cindy 改<","本人的项目文件，只看"])
    assert.ok(native.includes(label), label);
  assert.equal(evaluate("nativeView({id:8,native:[]})"), "", "nothing kept: no section");
  const round = evaluate(`xbHim({id:"t2",from:"xiaobo",kind:"thread",model:"系统",sender:"system",text:"这一轮在项目文件夹（/p/纸月）里改了这些文件：a.md、d.md",undo:{rid:"recR1abcdef",round:"0123456789ab"}},false)`);
  assert.match(round, /改了这些文件[\s\S]*onclick="xbFolderUndo\(&quot;recR1abcdef&quot;,&quot;0123456789ab&quot;\)">撤销这一轮的改动</, "a run's changes in a git folder: taken back right in the conversation");
  assert.doesNotMatch(evaluate(`xbHim({id:"t3",from:"xiaobo",kind:"thread",model:"系统",sender:"system",text:"这一轮在项目文件夹（/p/纸月）里改了这些文件：a.md",undo:null},false)`), /撤销/, "outside git, or taken back already: only the list");
  assert.doesNotMatch(specCards, /<b>周报<\/b>/, "a kind not done yet is a name in one line, not a card");
  // 术语：状态、分区、按钮只用 TERM 里的说法；这些口语和旧叫法在页面上一处都不许出现
  const BANNED = /卡住|要你来|看起来|都不要|都我来|我自己来|办完|AI 问你|等你定|你来做|别人在做|AI 排队|AI 正在做|等你验收|关掉|没办完|恢复（标错了）|先做这件|要你看|等你看|等你确认接不接|AI 问：|等你回答|先放着，在等|不等了，接着做|我去别处做了|小波看进度|全部不做/;
  evaluate(`D.items=[{n:1,title:"甲",status:"待确认",who:"我"},{n:2,title:"乙",status:"未开始",who:"我",due:TODAY},{n:3,title:"丙",status:"进行中",who:"AI"},
    {n:4,title:"丁",status:"卡住",who:"AI",blocker:"口径"},{n:5,title:"戊",status:"卡住",who:"我",blocker:"等合同"},{n:6,title:"己",status:"待验收",who:"AI"},
    {n:7,title:"庚",status:"完成",who:"我"},{n:8,title:"辛",status:"取消",who:"别人"},{n:9,title:"壬",status:"进行中",who:"别人"},
    {n:10,title:"癸",status:"未开始",who:"我",done_hint:{evidence:"已发",where:"群"}}]; D.inbox=[]; D.judgments={1:{decision:"prep",reason:"要拍板"}}; S.view="all"; S.dim="type"`);
  for (const all of ["need","due","ai","all","done"]) {
    const page = evaluate(`S.listSplit="${all}"; allPage()`); const hit = page.match(BANNED);
    assert.ok(!hit, `事项·${all} 里出现了「${hit&&hit[0]}」`);
  }
  for (let n = 1; n <= 10; n++) { const view = evaluate(`itemView(byN(${n}))`); const hit = view.match(BANNED); assert.ok(!hit, `#${n} 的详情里出现了「${hit&&hit[0]}」`); }
  assert.deepEqual(plain("D.items.map(i=>statusOf(i)[0])"), ["待分配","未开始","进行中","待答复","已挂起","待验收","已完成","已取消","进行中","未开始"]);
  evaluate('D.items.push({n:49,title:"挂起",status:"卡住",who:"AI",progress:"本人挂起",blocker:"等客服回复"})');
  assert.deepEqual(plain("detailButtons(byN(49)).map(b=>b[1])"), ["cont","cancel"], "parked by hand: 不等了，接着做, not the AI-question buttons");
  assert.match(evaluate("sub(byN(49))"), /已挂起：.*等客服回复/);
  evaluate("D.items.pop()");
  // 按钮规则：圆圈和右上角「完成」任何没结束的事项都在；「⋯」里有取消事项；AI 等你拍板时才有决定按钮，最多两个；结束的只有「恢复」
  evaluate(`D.items.push({n:131,title:"示例：整理报价单",status:"进行中",who:"AI",plan:{state:"waiting"}},{n:132,title:"示例：整理报价单",status:"待验收",who:"AI",plan:{state:"done"}},
    {n:133,title:"示例：整理报价单",status:"卡住",who:"AI",work:{waiting_outline:true}},{n:134,title:"示例：整理报价单",status:"未开始",who:"别人"})`);
  for (const n of [1,2,3,4,5,6,9,10,131,132,133,134]) {
    const st = evaluate(`byN(${n}).status`), view = evaluate(`itemView(byN(${n}))`), steps = plain(`stepButtons(byN(${n})).map(b=>b[1])`);
    assert.match(view, /class="d-done"[^>]*onclick="quickDone/, `#${n}（${st}）右上角没有「完成」`);
    assert.match(evaluate(`row(byN(${n}))`), /class="ck-hit[^"]*"[^>]*title="完成"/, `#${n}（${st}）列表圆圈不能点完成`);
    assert.ok(plain(`baseButtons(byN(${n})).map(b=>b[1])`).includes("cancel"), `#${n}（${st}）「⋯」里没有取消事项`);
    assert.ok(steps.length <= 2 && !steps.includes("done") && !steps.includes("cancel"), `#${n} 决定按钮：${steps}`);
    assert.ok(plain(`rowButtons(byN(${n})).length`) <= 2);
  }
  assert.deepEqual(plain("stepButtons(byN(131)).map(b=>b[0])"), ["查看计划"]);
  assert.deepEqual(plain("rowButtons(byN(131)).map(b=>b[0])"), ["查看计划"]);
  for (const n of [7,8]) { assert.deepEqual(plain(`detailButtons(byN(${n})).map(b=>b[1])`), ["restore"]); assert.match(evaluate(`itemView(byN(${n}))`), /class="d-done shut"[^>]*>恢复/); }
  // 按来源：左边的数字和右边分组的数字是同一个（总数）；待处理的单独写明，不再左边写待处理数、右边写总数
  { const shown = plain("D.items.filter(i=>!i.hidden&&topLevel(i))"), ents = plain(`entitiesOf(D.items.filter(i=>!i.hidden&&topLevel(i))).map(e=>[e.name,e.items.length,e.need])`);
    const view = evaluate(`recentView(D.items.filter(i=>!i.hidden&&topLevel(i)),false)`);
    for (const [name, total, need] of ents) {
      const cell = view.match(new RegExp(`data-name="${name.replace(/[.*+?^${}()|[\]\\]/g,"\\$&")}"[\\s\\S]*?<span class="val[^"]*"[^>]*>(\\d+)<`));
      assert.ok(cell && +cell[1] === total, `「${name}」左边 ${cell&&cell[1]}，右边 ${total}`);
      if (need) assert.ok(view.includes(`其中 ${need} 项待处理`), `「${name}」右边没写待处理数`);
    } }
  evaluate("D.items.splice(-4)");
  const labels = plain("D.items.flatMap(i=>[...rowButtons(i),...detailButtons(i)].map(b=>b[0]))"), acts = plain("Object.values(TERM.act)");
  for (const l of labels) assert.ok(acts.includes(l), `按钮「${l}」不在 TERM.act 里：新按钮先在术语表里起名`);
  for (const html of [evaluate("healthDot(1)"), evaluate("healthDot(0)"), evaluate("sideHTML()")]) assert.doesNotMatch(html, BANNED);
  { // Two independent task model pickers; unavailable choices stay visible and require an explicit alternative.
    evaluate(`D.settings.task_models={mode:"confirm",plan:{engine:"claude",account:"",model:"opus"},execute:{engine:"codex",account:"a",model:"mini"},choices:[{engine:"claude",account:"",model:"opus",label:"Claude Opus"},{engine:"codex",account:"a",model:"mini",label:"ChatGPT Mini",available:false}]}`);
    const panel=evaluate('taskModelSection(D.settings)');
    assert.match(panel,/先出方案，确认后执行/);
    assert.match(panel,/class="ai-group task-split" id="set-task-models"><h3>任务分工<\/h3><div class="ai-list">/, "the same card as the AI lists above it");
    for(const role of ['规划用','执行用'])assert.ok(panel.includes('aria-label="'+role+'"'));
    assert.match(panel,/ChatGPT Mini[^<]*推荐 · 暂不可用[^<]*disabled&quot;:true/);
    assert.match(evaluate('planTab({...byN(118),who:"AI",status:"进行中"})'),/此事项改用规划模型/);
    const legacyItem=evaluate('planTab({...byN(118),who:"AI",status:"进行中",ai_for:"claude"})');
    assert.match(legacyItem,/沿用此事项的 /);
    assert.doesNotMatch(legacyItem,/此事项改用规划模型/);
    evaluate('delete D.settings.task_models');
  }
  // Phase 2 UI polish: unified AppDialog & Toast Stack (zero native browser confirm/prompt)
  assert.ok(!/\b(?:confirm|prompt)\(/.test(html), "no raw browser confirm()/prompt() calls in xinxiang.html");
  assert.equal(evaluate('toastTone("已保存")'), "ok");
  assert.equal(evaluate('toastTone("保存失败，无法连接本地服务")'), "err");
  assert.equal(evaluate('toastTone("已复制设置内容")'), "ok");
  assert.equal(evaluate('toastTone("正在处理中")'), "info");
  const c1 = await evaluate('(() => { const p = openConfirm({title:"删除",danger:true}); const mid = midEdit(); dialogCancel(); return p.then(v => ({v, mid, after: midEdit()})); })()');
  assert.deepEqual({ v: c1.v, mid: c1.mid, after: c1.after }, { v: false, mid: true, after: false }, "openConfirm cancel resolves false and tracks midEdit()");
  const c2 = evaluate('(() => { const p = openConfirm({title:"确认"}); dialogSubmit(); return p; })()');
  assert.equal(await c2, true, "openConfirm submit resolves true");
  const p1 = evaluate('(() => { const p = openPrompt({title:"原因"}); dialogCancel(); return p; })()');
  assert.equal(await p1, null, "openPrompt cancel resolves null");
  // 微信授权：两个按钮一直在，检测中、检测失败都不消失；材料状态固定靠右
  for (const c of ['null','{busy:true,text:"正在检测"}','{error:"仍未获得权限"}']) {
    const fda = evaluate(`S.fdaCheck=${c}; S.fdaOpened=true; wxFdaRow("/Users/x/Applications/超级清单后台.app")`);
    assert.match(fda, /打开权限设置/); assert.match(fda, /fdaCheck\(\)/);
  }
  assert.match(evaluate('S.fdaCheck={error:"仍未获得权限"}; wxFdaRow("/x.app")'), /仍未获得权限/);
  evaluate('S.fdaCheck=null; S.fdaOpened=false');
  assert.ok(html.includes(".row>.acts .kid-link{flex:none;white-space:nowrap"), "AI 备材料的状态固定靠右，不折行");
  // 不出现滚动条：全站隐藏，弹出框按内容和窗口伸缩
  assert.ok(html.includes("*{scrollbar-width:none}") && html.includes("*::-webkit-scrollbar{display:none"), "no scroll bars anywhere");
  assert.doesNotMatch(html, /scrollbar-width:thin|scrollbar-color:/, "no place brings a scroll bar back");
  assert.match(html, /\.xc-menu\.right\{[^}]*width:max-content[^}]*max-height:calc\(100vh/, "the model menu is as wide as its contents and as tall as the window allows");
  const keepItems=evaluate("JSON.stringify(D.items)");
  assert.match(evaluate('D.items=[{n:301,title:"父",status:"未开始",who:"我"},{n:302,title:"子",status:"待验收",who:"AI",parent:301}]; row(byN(301))'),
    /<div class="acts"><button class="lnk kid-link"[^>]*openItem\(302\)[^>]*>AI 已备好材料，待验收 ›<\/button><button[^>]*>取消</, "on the same line as the row's buttons, not in the line under the title");
  evaluate("D.items="+keepItems);
  // 立即同步：顶栏常驻一个按钮；同步中按钮转圈、不能重复点
  assert.ok(html.includes('id="sync-btn" onclick="syncNow()"'), "立即同步 is in the top bar");
  assert.ok(/<span>立即同步<\/span>/.test(html));
  // 微信读取钥匙过期：一张卡说清是什么、影响什么，一个「更新钥匙」按钮；更新中按钮不消失
  const keysCard = evaluate('wxKeysRow({wechat:{enabled:true,installed:true,stale:2,status:{missed:3}}})');
  assert.match(keysCard, /需要手动获取微信最新消息/); assert.match(keysCard, /已记下 3 个会话，获取后自动补读/); assert.match(keysCard, /onclick="wxRenew\(\)">获取/);
  assert.match(evaluate('S.wxRenew={busy:true}; wxKeysRow({wechat:{enabled:true,stale:1,status:{}}})'), /获取中…[\s\S]*输入电脑密码/);
  // 微信无法更新密钥时：不给会失败的更新按钮；展开微信卡片时自带微信专属同步频率，不在下方「过滤与频率」重复出现
  const blockedSys = '{wechat:{enabled:true,installed:true,stale:4,status:{blocked:true}}}';
  const blocked = evaluate(`wechatRows({}, ${blockedSys})`);
  assert.match(blocked, /每 25 秒自动同步一次/); assert.match(blocked, /可能漏读消息，仅供测试，不够稳定/); assert.match(blocked, /wechatRetry\(\)/); assert.doesNotMatch(blocked, /wxRenew\(\)/, "blocked: no doomed button");
  const wxCardOpen = evaluate(`S.srcOpen={wechat:true}; srcCard("wechat","微信",{},${blockedSys},wechatRows({},${blockedSys}))`);
  assert.match(wxCardOpen, /同步频率[\s\S]*setSyncInterval\('wechat'/);
  evaluate('S.srcOpen={}');
  evaluate('D.system.wechat={installed:true,enabled:true,stale:4,status:{blocked:true,stale:4}}');
  assert.deepEqual(plain("setupProblems().map(x=>x.key)").filter(k=>k==="wechat-keys"),[],"blocked is not an actionable problem");
  evaluate('S.wxRenew=null');
  assert.ok(!evaluate('wxStale({wechat:{enabled:true,stale:0,status:{stale:0}}})'));
  evaluate('D.settings.context_sources={obsidian:{name:"Obsidian",connected:true,enabled:true,count:0},zoho:{name:"Zoho CRM",oauth:false},hubspot:{name:"HubSpot",connected:true,enabled:true,error:"授权已过期"},microsoft_workspace:{name:"Microsoft 365"},google_workspace:{name:"Google Workspace"}}; S.ctxForm="zoho"');
  assert.match(evaluate('contextRows("obsidian",D.settings)'),/上次读到 0 条资料[\s\S]*立即读取[\s\S]*role="switch" aria-checked="true"/);
  const zohoRows=evaluate('contextRows("zoho",D.settings)');
  assert.match(zohoRows,/Zoho CRM[\s\S]*数据中心[\s\S]*先配置 Zoho CRM 的开发者应用/); assert.doesNotMatch(zohoRows,/通过账号授权/);
  const allSrc=evaluate('S.ctxForm=null; S.srcOpen={}; S.setTab="tool"; sysPage()');
  for (const [id,group] of [["obsidian","笔记"],["zoho","客户"],["hubspot","客户"]]) {
    assert.match(allSrc,new RegExp(`<div class="src-card[^"]*" data-src="${id}">\\s*<button class="src-head"`), id+" is a source card like the others");
    assert.ok(allSrc.lastIndexOf(">"+group+"<",allSrc.indexOf(`data-src="${id}"`))>allSrc.lastIndexOf('class="src-group-hd"',allSrc.indexOf(`data-src="${id}"`))-60, id+" sits in "+group);
  }
  assert.doesNotMatch(allSrc,/待实测/);
  assert.match(allSrc,/data-src="microsoft_workspace">[\s\S]*?<span class="src-name">Microsoft 365</, "the card shows the name the service gives: Microsoft 365");
  assert.match(allSrc,/data-src="google_workspace">[\s\S]*?<span class="src-name">Google Workspace</);
  for(const source of ["tencent_meeting","google_workspace","microsoft_workspace","salesforce","hubspot","zoho","fxiaoke","xiaoshouyi","obsidian","yuque","siyuan"]){
    const path="/brands/"+source.replaceAll("_","")+".png";
    assert.ok(evaluate("brandIcon("+JSON.stringify(source)+",22)").includes(path),source);
    assert.ok(require("fs").existsSync(require("path").join(__dirname,"../src/agent_matrix/app",path)),path);
  }
  // 原来接好、现在断了的新来源：是待处理，卡片变红并展开
  assert.ok(plain("setupProblems().map(x=>x.key)").includes("hubspot"));
  assert.match(allSrc,/class="src-card attn" data-src="hubspot"/); assert.equal(evaluate('srcIsOpen("hubspot",D.settings,D.system)'),true);
  evaluate('delete D.settings.context_sources');
  evaluate('S._authUser="new"; S.ctxData={tab:"people",owner:"old",rows:[{name:"other-account"}]}');
  assert.doesNotMatch(evaluate('contextMemory("people")'),/other-account/);
  // 允许 AI 访问：关着时只有开关；开着时有连接提示词（无密钥）、逐个撤销的授权、收起的高级；关之前先确认
  evaluate('S.mcp={ok:true,enabled:false,link:{connected:false}}; S.mcpConfirmOff=false; S.mcpToken=null');
  let mcpOff=evaluate("accessPage()");
  assert.match(mcpOff,/允许 AI 访问[\s\S]*role="switch" aria-checked="false"[\s\S]*mcpAct\('on'\)/);
  assert.doesNotMatch(mcpOff,/有效授权|连接提示词/);
  evaluate(`S.mcp={ok:true,enabled:true,online:true,link:{connected:true},resource:"https://mcp.example/mcp",prompt:"请帮我把「超级清单」连接为远程 MCP。地址：https://mcp.example/mcp",
    grants:[{id:"g1",kind:"oauth",label:"Claude",created_at:"2026-12-01T08:00:00",last_used_at:null},{id:"g2",kind:"pat",label:"个人访问令牌",created_at:"2026-12-01T09:00:00",last_used_at:null}]}`);
  let mcpOn=evaluate("accessPage()");
  assert.match(mcpOn,/这台电脑已连上/);
  assert.match(mcpOn,/发给 AI 的连接提示词[\s\S]*地址：https:\/\/mcp.example\/mcp[\s\S]*复制/);
  assert.match(mcpOn,/Claude[\s\S]*还没用过[\s\S]*mcpAct\('revoke',\{id:'g1'\}\)/);
  evaluate(`S.mcp.grants[0].last_used_at=new Date(Date.now()-5*60000).toISOString().replace("Z","+00:00")`);
  assert.match(evaluate("accessPage()"),/最近使用 5 分钟前/, "the server's UTC time is read with its zone");
  assert.match(mcpOn,/<details\s+ontoggle="S.mcpAdv=this.open"><summary class="set-sum">高级<\/summary>[\s\S]*远程地址[\s\S]*个人访问令牌[\s\S]*mcpAct\('revoke',\{id:'g2'\}\)/);
  assert.ok(mcpOn.indexOf("Claude") < mcpOn.indexOf('<summary class="set-sum">高级'), "oauth clients are listed before the collapsed advanced part");
  await evaluate("mcpAct('off')");
  assert.match(evaluate("accessPage()"),/关闭后立刻断开，已授权的 AI 全部失效[\s\S]*确认关闭/);
  evaluate("mcpCancelOff()");
  assert.doesNotMatch(evaluate("accessPage()"),/确认关闭/);
  const accessPg=evaluate('S.setTab="access"; sysPage()');
  assert.match(accessPg,/<h2 class="set-title">AI 访问<\/h2>[\s\S]*id="set-mcp"/, "the switch has its own page in settings");
  assert.match(accessPg,/AI 访问<\/span><span class="val">已开启 · 1 个 AI/, "the menu says whether it is on");
  assert.match(evaluate('S.setTab="mcp"; sysPage()'),/<h2 class="set-title">AI 访问/, "old links land on the new page");
  assert.doesNotMatch(evaluate('S.setTab="tool"; sysPage()'),/id="set-mcp"|允许 AI 访问/, "数据接入 does not repeat it");
  assert.match(evaluate("aiAccessPill()"),/onclick="S.health=false;S.setTab='access';go\('sys'\)"[^>]*><i><\/i>AI 访问已开启/, "on: a small mark at the top goes straight there");
  evaluate('S.mcp.enabled=false'); assert.equal(evaluate("aiAccessPill()"),"", "off: nothing at the top");
  evaluate('S.mcp={ok:true,unavailable:true,enabled:false,link:{}}');
  assert.doesNotMatch(evaluate('S.setTab="tool"; sysPage()').split('class="set-pane"')[0],/AI 访问/, "not in the menu until the account service offers it");
  assert.match(evaluate("accessPage()"),/还没开放这个功能/);
  // 整个检查过程中，没有哪个页面区是靠兜底才画出来的（兜底不能掩盖真实的报错）
  assert.deepEqual(plain("CLIENT_ERRORS.map(e=>e.where+': '+e.message)"),[], "no part of the page failed to draw during these checks");

  // 页面某个区画的时候出错：那一区换成说明卡，其他区照常；刷新计时照样排上；错误报给后台；下一轮正常了页面就恢复
  {
    const posts=[], timers=[], els=new Map(); let reloads=0, uiReloads=0, statePage="v1";
    const state={gate:{allowed:true,user:"owner",state:"ready"},today:"2026-11-17",items:[{n:1,title:"测试事项",status:"进行中",who:"我"}],threads:{},deliverables:{},inbox:[],worker:{},settings:{},judgments:{},commands:[]};
    const doc={documentElement:{dataset:{}},addEventListener(){},activeElement:null,hidden:false,querySelectorAll:()=>[],querySelector:q=>{
      if(!els.has(q)) els.set(q,{innerHTML:"",value:"",dataset:{},classList:{add(){},remove(){},toggle(){}},textContent:""}); return els.get(q); }};
    const live=vm.createContext({console,Date,URL,AbortController,crypto:require("node:crypto").webcrypto,document:doc,
      fetch:async(url,opts)=>{ if(url==="/api/client-error") posts.push(JSON.parse(opts.body)); return {ok:true,status:200,json:async()=>url==="/api/state"?{...JSON.parse(JSON.stringify(state)),page:statePage}:{ok:true}}; },
      sessionStorage:{getItem(){},setItem(){}},location:{hash:"",search:"",reload(){reloads++;}},window:{innerWidth:1440,scrollTo(){},addEventListener(){}},
      reloadUiVersion:()=>{uiReloads++;}, setTimeout:(fn,ms)=>{timers.push([fn,ms]);return timers.length;},clearTimeout(){},setInterval:()=>1,clearInterval(){},
      matchMedia:()=>({matches:false,addEventListener(){}}),requestAnimationFrame:()=>1});
    await loadClient(live,state,{live:true,start:false,page:"v1"});
    const run=x=>vm.runInContext(x,live), main=()=>els.get("#main").innerHTML;
    run('S.ob=null; S.news=false; S.view="all"; globalThis.__allPage=allPage; allPage=()=>{ throw new Error("boom in page"); }');
    timers.length=0; await run("load()");
    assert.match(main(),/这一页没显示出来[\s\S]*onclick="location.reload\(\)">重新加载/, "the broken page says so, with a reload button");
    assert.ok(els.get("#side").innerHTML.length>100, "the sidebar still works");
    assert.equal(timers.at(-1)[0],run("load"), "the next refresh is still scheduled"); assert.equal(timers.at(-1)[1],15000);
    assert.equal(posts.length,1, "the error is reported once");
    assert.equal(posts[0].where,"render:page:all"); assert.equal(posts[0].message,"boom in page"); assert.equal(posts[0].view,"all"); assert.equal(posts[0].page,"v1");
    assert.match(posts[0].stack,/boom in page/); assert.doesNotMatch(JSON.stringify(posts[0]),/测试事项/, "nothing of the items goes with it");
    await run("load()"); assert.equal(posts.length,1, "the same error is not sent again and again");
    assert.equal(reloads+uiReloads,0, "same version on the server: no reload loop");
    // 另一个区坏了，主区照常画
    run('allPage=globalThis.__allPage; globalThis.__health=healthDot; healthDot=()=>{ throw new Error("boom in health"); }');
    await run("load()");
    assert.doesNotMatch(main(),/这一页没显示出来/); assert.match(main(),/list-tabs/, "one region failing does not take the page down");
    assert.equal(posts.at(-1).where,"render:health");
    // 下一轮正常：页面恢复，计时照旧
    run("healthDot=globalThis.__health"); timers.length=0;
    await run("load()");
    assert.doesNotMatch(main(),/这一页没显示出来/); assert.match(main(),/测试事项/); assert.equal(timers.at(-1)[0],run("load"));
    // 画不出来、后台已经是新版本（正在输入时不会直接刷新）：换新版本页面
    run('S.adding=true; allPage=()=>{ throw new Error("boom again"); }'); statePage="v2";
    await run("load()");
    assert.equal(reloads,0, "typing: the plain version reload waits"); assert.equal(uiReloads,1, "but a page that cannot draw is replaced by the new version");
    assert.equal(timers.at(-1)[0],run("load"));
    // 连取数据都出错（比如渲染以外的地方抛错）：下一次刷新仍然排上
    run('S.adding=false; allPage=globalThis.__allPage; globalThis.__cmds=commands; commands=()=>{ throw new Error("boom in timer"); }'); statePage="v1"; timers.length=0;
    await run("load()"); assert.equal(timers.at(-1)[1],15000, "even when working out the next delay fails"); run("commands=globalThis.__cmds");
    // AI 在做打开的这件事：还是这一个计时器，只是 4 秒一次；有新消息就重读它的对话
    run('S.item=1; D.items[0].who="AI"; D.worker={doing:[{n:1,kind:"work"}]}'); timers.length=0;
    state.worker={doing:[{n:1,kind:"work"}]}; state.items[0].who="AI";
    const refresh=()=>timers.filter(t=>t[0]===run("load")).map(t=>t[1]), reread=()=>timers.filter(t=>t[1]===2000).length;
    await run("load()"); assert.deepEqual(refresh(),[4000], "one refresh timer, every 4 s while the AI works on the open item"); assert.equal(reread(),0);
    state.threads={1:[{from:"ai",text:"第 1 步做完",at:"11-17 10:00"}]}; timers.length=0;
    await run("load()"); assert.deepEqual(refresh(),[4000], "still one refresh timer"); assert.equal(reread(),1, "news on the open item: its conversation is read again (once more after 2 s, no new poll)");
    timers.length=0; await run("load()"); assert.equal(reread(),0, "nothing new: not read again");
    state.worker={}; state.items[0].who="我"; timers.length=0;
    await run("load()"); assert.deepEqual(refresh(),[15000], "back to 15 s when nothing runs on it"); run("S.item=null");
  }
  // 滚动只发生在各栏自己的内容区：展开来源卡、打开计划、对话追加消息之后，整个文档和 .app 的 scrollTop 始终为 0。
  // 这里的假页面有层级和尺寸；它的 scrollIntoView 像真浏览器一样把所有祖先（连同 .app 和整个文档）一起滚，谁再用它就会被抓到
  {
    const rects=new Map(); let intoViews=0;
    const make=(cls,{parent=null,offset=0,height=40,scrollHeight=0,clientHeight=0,overflowY="visible",position="static"}={})=>{
      const e={className:cls,parentElement:parent,offset,height,scrollHeight,clientHeight,_st:0,__oy:overflowY,__pos:position,innerHTML:"",value:"",dataset:{},textContent:"",
        classList:{contains:c=>cls.split(" ").includes(c),add(){},remove(){},toggle(){}},style:{setProperty(){},getPropertyValue(){return ""}},
        get scrollTop(){return this._st;}, set scrollTop(v){ this._st=Math.max(0,Math.min(Number(v)||0,Math.max(0,(this.scrollHeight||0)-(this.clientHeight||0)))); },
        scrollTo(o){ this.scrollTop=o.top; },
        scrollIntoView(){ intoViews++; for(let p=this.parentElement;p;p=p.parentElement) p._st+=500; },   // 真浏览器：所有能滚的祖先都会动
        getBoundingClientRect(){ const top=rectTop(this); return {top,bottom:top+this.height,height:this.height,left:0,right:100,width:100}; },
        querySelectorAll:()=>[], querySelector:()=>null, contains:x=>{ for(let n=x;n;n=n.parentElement) if(n===e) return true; return false; }, focus(){}};
      return e;
    };
    const rectTop=e=>!e.parentElement?-e._st:e.__pos==="sticky"?rectTop(e.parentElement):rectTop(e.parentElement)+e.offset-e.parentElement._st;
    const docEl=make("html",{height:832}), body=make("body",{parent:docEl,height:832}), app=make("app",{parent:body,height:832,scrollHeight:832,clientHeight:832,overflowY:"clip"});
    const main=make("main",{parent:app,offset:28,height:796,scrollHeight:3000,clientHeight:796,overflowY:"auto"});
    const detail=make("detail",{parent:app,offset:28,height:796,scrollHeight:4000,clientHeight:796,overflowY:"auto"});
    const card=make("src-card",{parent:main,offset:2500,height:120}), head=make("d-head",{parent:detail,offset:0,height:150,position:"sticky"});
    const plan=make("plan-pending",{parent:detail,offset:2000,height:300}), dchat=make("d-chat",{parent:detail,offset:900,height:2000});
    detail.querySelectorAll=sel=>sel.includes(".d-head")?[head]:[];
    const known={".app":app,".main":main,"#detail":detail,'.src-card[data-src="siyuan"]':card,"#plan-15":plan,"#detail .d-chat":dchat,".solo .d-chat":null,".xc-scroll":null};
    const generic=new Map();
    const fdoc={documentElement:docEl,scrollingElement:docEl,body,activeElement:null,hidden:false,addEventListener(){},querySelectorAll:()=>[],
      querySelector:q=>q in known?known[q]:(generic.get(q)||(generic.set(q,make("x "+q)),generic.get(q)))};
    const timers=[];
    const ctx=vm.createContext({console,Date,URL,AbortController,crypto:require("node:crypto").webcrypto,document:fdoc,location:{hash:"",search:""},
      window:{innerWidth:1311,innerHeight:832,scrollTo(){},addEventListener(){}},getComputedStyle:e=>({overflowY:e.__oy||"visible",position:e.__pos||"static"}),
      sessionStorage:{getItem(){},setItem(){}},setTimeout:(fn,ms)=>{timers.push([fn,ms]);return timers.length;},clearTimeout(){},setInterval:()=>1,clearInterval(){},
      matchMedia:()=>({matches:false,addEventListener(){}}),requestAnimationFrame:()=>1});
    await loadClient(ctx,{...fixture,items:[{n:15,rid:"r15",title:"想活动玩法",status:"进行中",who:"AI"}],settings:{context_sources:{siyuan:{name:"思源笔记"}}}},{start:false});
    const run=x=>vm.runInContext(x,ctx), outer=()=>[docEl.scrollTop,app.scrollTop];
    run('S.ob=null; S.news=false; S.view="sys"; S.setTab="tool"');
    run("toggleSrc('siyuan',false)");
    assert.deepEqual(outer(),[0,0], "展开来源卡：整个文档和 .app 不动");
    assert.ok(main.scrollTop>0&&rectTop(card)+card.height<=rectTop(main)+main.height+1, "只滚设置这一栏，卡片露出来");
    timers.length=0; run("viewPlan(15)"); for(const [fn,ms] of timers.splice(0)) if(ms===80) fn();
    assert.deepEqual(outer(),[0,0], "打开计划：整个文档和 .app 不动");
    assert.equal(rectTop(plan),rectTop(detail)+head.height, "只滚详情这一栏，计划停在详情头部下面");
    run('XB_CHAT={...XB_CHAT,conv:{item:"r15"},messages:[]}; S.item=15'); run('itemSaid(15,"这个事情完成了")');
    assert.deepEqual(outer(),[0,0], "对话追加消息：整个文档和 .app 不动");
    assert.equal(detail.scrollTop,detail.scrollHeight-detail.clientHeight, "对话跟到详情这一栏的底部");
    detail.scrollTop=0; run('XB_CHAT={...XB_CHAT,item:"r15",n:15,loaded:true,messages:[]}; S.chatToEnd=15'); await run("loadChat()");
    assert.equal(detail.scrollTop,detail.scrollHeight-detail.clientHeight, "从快捷回复打开：消息到了以后停在最新一条"); assert.equal(run("S.chatToEnd"),null);
    assert.equal(intoViews,0, "没有任何地方再用会连带滚动外层的 scrollIntoView");
    assert.match(html,/@media \(min-width:821px\)\{\s*html,body\{overflow:hidden;overflow:clip;overscroll-behavior:none\}\s*\.app\{position:relative;overflow:hidden;overflow:clip\}/, "外层在宽窗口下裁掉、不可滚");
    assert.match(html,/\.xc-work\.live\{position:relative\}/, "读屏用的「正在工作…」以对话行为准定位，不撑高整个页面");
    assert.match(html,/\.main,\.detail,\.side-scroll,\.xc-scroll[^{]*\{overscroll-behavior:contain\}/, "滚到头不带着外层一起滚");
    assert.doesNotMatch(html,/\.scrollIntoView\(/, "界面代码里不再直接调用 scrollIntoView");
  }
  console.log("Client checks passed: new, running, cancel, restore, complete, closed-item conversation, stale status, concurrency copy, briefs opened in the inbox, a region that fails to draw, scrolling stays inside each pane.");
})().catch(e => { console.error(e); process.exitCode=1; });
