// Live request state, using mocked transport; no real tasks are changed.
const assert=require("node:assert/strict"), fs=require("node:fs"), vm=require("node:vm"), path=require("node:path");
const {loadClient}=require("./client_modules.cjs");
const clone=x=>JSON.parse(JSON.stringify(x));
const base={gate:{allowed:true,user:"test-owner",state:"ready"},today:"2026-11-17",items:[{n:1,title:"测试",status:"进行中",who:"我"}],threads:{},deliverables:{},inbox:[],worker:{},settings:{},judgments:{},commands:[]};
async function harness(fetch,storage=new Map()){
  const elements=new Map();
  const document={documentElement:{dataset:{}},addEventListener(){},activeElement:null,querySelectorAll:()=>[],querySelector:s=>{
    if(s.endsWith(".ixb>.xc-row:last-child"))return null; // This fixture has no rendered conversation rows.
    if(!elements.has(s))elements.set(s,{innerHTML:"",value:"",dataset:{},classList:{add(){},remove(){},toggle(){}},textContent:""});
    return elements.get(s);
  }};
  const context=vm.createContext({console,Date,URL,crypto:require('node:crypto').webcrypto,AbortController,fetch,document,
    sessionStorage:{getItem:k=>storage.get(k),setItem:(k,v)=>storage.set(k,v)}, location:{hash:""},window:{innerWidth:1440,scrollTo(){},addEventListener(){}},
    setTimeout:()=>1,clearTimeout(){},setInterval:()=>1,clearInterval(){}});
  await loadClient(context,base,{live:true});
  return {run:s=>vm.runInContext(s,context),elements,storage};
}
const response=data=>({ok:true,status:200,json:async()=>clone(data)});
(async()=>{
  let remote=clone(base), posts=[], resolvePost;
  const h=await harness(async(url,opts)=>{
    if(url==="/api/state")return response(remote);
    posts.push(JSON.parse(opts.body));
    return new Promise(resolve=>resolvePost=resolve);
  });
  const first=h.run('apply(1,"done",null)');
  await h.run('apply(1,"done",null)');
  assert.equal(posts.length,1,"double click sends only one request");
  assert.equal(h.run('byN(1).status'),"进行中","no optimistic success");
  assert.match(h.run('btn(byN(1),["完成","done"])'),/disabled/);
  assert.match(h.elements.get("#actions").innerHTML,/正在提交/);
  const command={id:posts[0].request_id,numbers:[1],text:"1 完成",status:"running",message:"正在核对保存结果",created:Date.now()/1000};
  remote.commands=[command];
  resolvePost(response({command}));
  await first;
  assert.match(h.elements.get("#actions").innerHTML,/核对保存结果/);
  assert.equal(h.run('pendingFor(1).id'),command.id);
  remote.items[0].status="完成";remote.commands[0]={...command,status:"done",message:"#1 完成 ✓"};
  await h.run("load()");
  assert.equal(h.run("byN(1).status"),"完成");
  assert.equal(h.run("pendingFor(1)"),undefined);
  assert.match(h.elements.get("#actions").innerHTML,/完成 ✓/);

  // POST response lost after acceptance: GET reconciles it, and the item stays locked.
  remote=clone(base);posts=[];
  const loss=await harness(async(url,opts)=>{
    if(url==="/api/state")return response(remote);
    const body=JSON.parse(opts.body);posts.push(body);
    remote.commands=[{...command,id:body.request_id}];
    throw new Error("connection lost");
  });
  await loss.run('apply(1,"done",null)');
  await loss.run('apply(1,"done",null)');
  assert.equal(posts.length,1);
  assert.equal(loss.run('pendingFor(1).status'),"running");

  // No acknowledgement at all: reload retains uncertainty; explicit retry uses the SAME ID.
  remote=clone(base);posts=[];const storage=new Map();
  let connected=false;
  const fetch=async(url,opts)=>{
    if(url==="/api/state")return response(remote);
    const body=JSON.parse(opts.body);posts.push(body);
    if(!connected)throw new Error("offline");
    remote.commands=[{...command,id:body.request_id}];
    return response({command:remote.commands[0]});
  };
  const lost=await harness(fetch,storage);
  await lost.run('apply(1,"done",null)');
  assert.equal(lost.run('pendingFor(1).status'),"unknown");
  const reloaded=await harness(fetch,storage);
  assert.equal(reloaded.run('pendingFor(1).status'),"unknown");
  connected=true;
  await reloaded.run('retryCommand(pendingFor(1).id)');
  assert.equal(posts.length,2);
  assert.equal(posts[0].request_id,posts[1].request_id);

  // A delayed older /state response must not resurrect the running status.
  let oldResolve, gets=0;
  const old=clone(base),fresh=clone(base);fresh.items[0].status="完成";
  const race=await harness(async()=>++gets===1?new Promise(r=>oldResolve=r):response(fresh));
  const oldLoad=race.run("load()");
  await race.run("load()");
  oldResolve(response(old));await oldLoad;
  assert.equal(race.run('byN(1).status'),"完成");

  // macOS can leave a textarea focused when a navigation button is clicked.
  const navigation=await harness(async()=>response(clone(base)));
  navigation.run('openItem(1); document.activeElement={tagName:"TEXTAREA",value:"尚未发送",dataset:{draft:"say-1"},closest:()=>true}; S.view="all"; render();');
  assert.match(navigation.elements.get("#ttl").innerHTML,/事项/);
  let writes=0, markup=navigation.elements.get("#main").innerHTML;
  Object.defineProperty(navigation.elements.get("#main"),"innerHTML",{get:()=>markup,set:v=>{writes++;markup=v}});
  navigation.run('for(let i=0;i<20;i++)render()');
  assert.equal(writes,0,"unchanged polling must not replace the page DOM");

  const live=await harness(async()=>response(clone(base)));
  live.run('D.items[0].who="AI"; D.threads[1]=[{from:"me",kind:"feedback",text:"改一下"}]; D.worker.queue=[2,1]');
  assert.match(live.run('replyState(byN(1))'), /已排队，前面有 1 件/);
  live.run('D.worker.doing=[{n:1,kind:"item",driver:"Claude",step:"2/4 阅读资料"}]; D.threads[1].push({from:"ai",kind:"step",text:"阅读资料"});');
  assert.equal(live.run('replyState(byN(1))'), ''); assert.match(live.run('itemLiveTurn(byN(1))'),/claude.png[\s\S]*正在做…[\s\S]*阅读资料/);
  live.run('D.threads[1].push({from:"ai",kind:"say",text:"做好了"})');
  assert.equal(live.run('replyState(byN(1))'),"");
  live.run('D.running=[{job:"one",n:1,engine:"other",driver:"Cindy",can_open:true,step:"阅读",status:"open"}]');
  assert.match(live.run('sideHTML()'),/Cindy/);
  assert.match(live.run('sideHTML()'),/打开/);
  live.run('D.running=[]; D.local_sessions=[{key:"cindy:one",job:"local:cindy:one",driver:"Cindy",local:true,title:"本机会话",can_open:true,status:"open"}]');
  assert.match(live.run('sideHTML()'),/关联到事项…/);
  assert.match(live.run('sideHTML()'),/本机其他 AI 在回复/);              // status open = replying right now: listed,
  assert.doesNotMatch(live.run('sideHTML()'),/AI 回复中 ·/);             // but only 小清's own work is counted
  live.run('XB_CHAT.thinking=true');
  assert.match(live.run('sideHTML()'),/AI 回复中 · 1/);                  // 小清's chat reply counts
  live.run('XB_CHAT.thinking=false');
  live.run('D.local_sessions[0].working=false');                     // finished: leaves the list
  assert.doesNotMatch(live.run('sideHTML()'),/本机会话/);
  live.run('D.local_sessions[0].working=true');
  live.run('S.bindKey="cindy:one"');
  assert.match(live.run('sideHTML()'),/选择事项/);
  live.run('D.local_sessions[0].n=1');
  assert.match(live.run('sideHTML()'),/<span class="k">事项<\/span><button onclick="openItem\(1\)"/);
  live.run('byN(1).reply_timing={sent_at:"2026-11-17T17:37:00+08:00",pickup_at:"2026-11-17T17:46:00+08:00",reply_at:"2026-11-17T17:47:00+08:00"}; D.reply_timing_summary={days:30,replies:1,pickups:1,median_reply_seconds:600,median_pickup_seconds:540}');
  assert.doesNotMatch(live.run('xbChatCol(byN(1))'),/从留言到首次回复或交付|近 30 天的记录/);
  assert.doesNotMatch(live.run('replyState(byN(1))'),/首次处理记录距留言/);
  live.run('byN(1).reply_timing.reply_at=null; D.threads[1]=[{from:"me",kind:"feedback",text:"再改一下"}]');
  assert.doesNotMatch(live.run('replyState(byN(1))'),/留言已等/);
  live.run('byN(1).who="我"');
  assert.doesNotMatch(live.run('replyState(byN(1))'),/留言已等/);
  // Opening a brief marks it read on the server; its buttons send the same command as the list.
  const sent=[], box=[{id:3,kind:"brief",title:"早报",text:"",refs:[1],read:false,blocks:[{type:"section",title:"今天你要做 · 1 件",rows:[{head:"#1 测试",hint:"今天到期",url:null,actions:[],refs:[1]}],more:""}]}];
  const brief=await harness(async(url,opts)=>{ if(url==="/api/state")return response({...clone(base),inbox:box}); sent.push([url,JSON.parse(opts.body)]); return response({command:{id:"c1",numbers:[1],status:"running",message:"正在处理",created:Date.now()/1000}}); });
  brief.run(`D.inbox=${JSON.stringify(box)}; S.view="inbox"`);
  brief.run("openMsg(3)");
  assert.deepEqual(sent[0],["/api/read",{ids:[3]}]);
  assert.match(brief.run("inboxPage()"),/act\(1,'done'/);
  await brief.run('apply(1,"done",null)');
  assert.equal(sent[1][1].text,"1 完成");
  assert.match(brief.run("inboxPage()"),/disabled/,"the brief's button waits like the list's");
  // the page says why it cannot show anything: the service answered with an error (its own words), or is not there at all
  const broken=await harness(async url=>url==="/api/state"?{ok:false,status:500,json:async()=>({error:"KeyError: 'superseded'"})}:response({}));
  await broken.run("load()");
  assert.match(broken.run("demoBar()"),/清单暂时读取失败/);
  const gone=await harness(async()=>{ throw new TypeError("Failed to fetch"); });
  await gone.run("load()");
  assert.match(gone.run("demoBar()"),/暂时连不上这台电脑上的超级清单/);
  let slow=true;
  const timeout=await harness(async()=>{if(slow)throw Object.assign(new Error("aborted"),{name:"AbortError"});return response(clone(base));});
  await timeout.run("load()");
  assert.match(timeout.run("demoBar()"),/清单刷新超时。当前显示上次的清单。.*onclick="load\(\)">重试/);
  slow=false;await timeout.run("load()");assert.equal(timeout.run("demoBar()"),"");
  const partly=await harness(async url=>response({...base,broken:{"本机 AI 会话":"OSError: no such folder"}}));
  await partly.run("load()");
  assert.match(partly.run("demoBar()"),/以下 1 项数据加载失败：本机 AI 会话（OSError: no such folder）/);
  // 发给 AI is never swallowed: an old failed request does not hold the item, and an empty box says so
  const failed={id:"old-fail",numbers:[1],text:"1 + 旧的",status:"failed",message:"没保存成功",created:Date.now()/1000-60};
  const says=[];
  const chat=await harness(async(url,opts)=>{ if(url==="/api/state")return response({...clone(base),commands:[failed]}); const b=JSON.parse(opts.body); says.push([url,b]);
    return response(url==="/api/commands"?{command:{id:b.request_id,numbers:[1],text:b.text,status:"queued",message:"已收到，等待处理",created:Date.now()/1000}}:{ok:true}); });
  await chat.run("load()");
  chat.run("S.item=1; render()");
  assert.doesNotMatch(chat.run('btn(byN(1),["完成","done"])'),/disabled/, "a failed request does not lock the buttons");
  chat.run('S.toastText=""; toast=t=>{S.toastText=t;}');
  chat.run('$("#saybox")'); Object.assign(chat.elements.get("#saybox"),{value:"",focus(){}});
  chat.run("sendSay()"); assert.match(chat.run("S.toastText"),/请先输入要发送给 AI 的内容/);
  chat.elements.get("#saybox").value="按 600 一天重算";
  await chat.run("sendSay()");
  const sentSay=says.find(([u])=>u==="/api/commands");
  assert.ok(sentSay, "it was sent"); assert.deepEqual([sentSay[1].kind,sentSay[1].n,sentSay[1].text],["say",1,"按 600 一天重算"]);
  assert.ok(says.some(([u,b])=>u==="/api/commands/dismiss"&&b.id==="old-fail"), "the old failure is put away");
  assert.match(chat.run("composer(byN(1))"),/将此事项交由 AI 执行/, "on the owner's item it says the AI will take it");
  // refused (the page carries a token of a copy that is gone): it loads itself again once, then says why
  const refused=await harness(async url=>({ok:false,status:403,json:async()=>({error:"forbidden"})}));
  refused.run("var reloads=0; location.reload=()=>{reloads++}");
  await refused.run("load()");
  assert.equal(refused.run("reloads"),1,"the page reloads itself to get the token");
  await refused.run("load()");
  assert.equal(refused.run("reloads"),1,"not again within a minute");
  assert.match(refused.run("demoBar()"),/窗口需要重新连接/);
  // The management dialog uses the same account and model routes as settings.
  const aiRemote=clone(base), calls=[], localSubs=["codex","claude"].map(name=>({name,installed:true,state:name==="codex"?"第三方中转":"订阅",relay:name==="codex"?"fictional.invalid":"",accounts:[{id:"",label:"默认账号",chosen:true,state:"订阅"},{id:"a2",label:"测试账号",state:"订阅"}]}));
  aiRemote.settings={engine:"claude",models:{codex:"m1",claude:"m1"},model_lists:{codex:{models:[{value:"m1",label:"m1"},{value:"m2",label:"m2"}]},claude:{models:[{value:"m2",label:"m2"}]}}};
  const local=await harness(async(url,opts)=>{
    if(url==="/api/state")return response(aiRemote);
    const body=JSON.parse(opts.body);calls.push([url,body]);
    if(url==="/api/subs")return response({ok:true,subs:localSubs});
    if(url==="/api/engine/test")return response({ok:true,seconds:1,model:"m2"});
    if(body.main_ai) aiRemote.settings.engine=body.main_ai;
    return response({ok:true});
  });
  await local.run("load()"); await local.run("loadSubs()");
  assert.match(local.run("mainAiCards()"),/API · fictional.invalid/);
  for(const name of ["codex","claude"]){
    const run=s=>local.run(s.replaceAll("ENGINE",name));
    await run("useMainAi('ENGINE')");run("openSub('ENGINE')");
    for(const button of ["重新登录","测试连接","添加账号","m2","测试账号"])assert.ok(run("subDialog('ENGINE')").includes(button),button);
    await run("testEngine('ENGINE')");assert.match(run("subDialog('ENGINE')"),/连接通过 · m2/);
    await run("subLogin('ENGINE','')");await run("subAccount('add_account','ENGINE','')");await run("subAccount('choose_account','ENGINE','a2')");
    await run("saveModel(ENG['ENGINE'][2],'m2')");
    assert.ok(calls.some(([u,b])=>u==="/api/settings"&&b.main_ai===name));
    assert.ok(calls.some(([u,b])=>u==="/api/engine/test"&&b.engine===name));
    for(const op of ["login","add_account","choose_account"])assert.ok(calls.some(([u,b])=>u==="/api/subs"&&b.name===name&&b.op===op));
    assert.ok(calls.some(([u,b])=>u==="/api/settings"&&b[name==="codex"?"worker_model":"worker_claude_model"]==="m2"));
  }
  local.run("openSub('codex');document.querySelector('#codex-api-base').value='https://fictional.invalid/v1';document.querySelector('#codex-api-key').value='fictional-secret'");
  await local.run("addCodexApi()");
  assert.ok(calls.some(([u,b])=>u==="/api/subs"&&b.op==="add_codex_api"&&b.key==="fictional-secret"));
  assert.equal(local.run("document.querySelector('#codex-api-key').value"),"");
  // Model discovery is transient. Saving tests once and clears the typed key.
  const providerRemote=clone(base), providerPosts=[];
  let modelResponse={models:['fictional-chat'],error:''};
  providerRemote.settings.provider_setup={default:'',profiles:[],catalog:[{id:'custom',name:'自定义',plans:{custom:{label:'自定义接入',format:'chat',endpoints:{},models:[],docs:[],note:''}}}]};
  const provider=await harness(async(url,opts)=>{
    if(url==='/api/state')return response(providerRemote);
    const body=JSON.parse(opts.body); providerPosts.push(body);
    if(body.action==='models')return response({ok:true,...modelResponse});
    if(body.action==='test_save'){
      providerRemote.settings.provider_setup.profiles=[{id:'p1',name:'测试供应商',provider:'custom',plan:'custom',model:'fictional',format:'chat',has_key:true,key_last4:'1234',test:{}}];
      return response({ok:true,id:'p1'});
    }
    if(body.action==='default')return response({ok:true});
    return response({ok:true});
  });
  await provider.run('load()');
  provider.run('S.ob=null;providerEdit();providerPick("provider","custom")');
  const form=()=>provider.run("providerDialog()");
  const fields=["provider-base","provider-key","provider-format","provider-model","provider-name"];
  const pos=fields.map(id=>form().indexOf('id="'+id+'"'));
  assert.ok(pos.every((n,i)=>n>=0&&(!i||n>pos[i-1])));
  assert.doesNotMatch(form(),/套餐类型|<details/);
  assert.match(form(),/id="provider-key"[^>]*placeholder="粘贴 API Key"/);
  assert.match(form(),/id="provider-save"[^>]*disabled/);
  provider.run('providerInput("base","https://example.invalid/anthropic")');
  assert.equal(provider.run("S.providerEdit.format"),"anthropic");
  provider.run('providerPick("format","chat");providerInput("base","https://example.invalid/v1")');
  assert.equal(provider.run("S.providerEdit.format"),"chat");
  provider.run('document.querySelector("#provider-key").value="fake-private-1234";providerInput("key","fake-private-1234")');
  assert.match(form(),/id="provider-save"[^>]*disabled/,"a model is still required");
  const lookup=provider.run("fetchProviderModels()");
  assert.match(form(),/正在获取模型/); await lookup;
  assert.match(form(),/id="provider-model"[^>]+value="fictional-chat"/);
  assert.doesNotMatch(form(),/id="provider-save"[^>]*disabled/);
  modelResponse={models:[],error:"此地址没有模型列表，请核对接入地址或手动输入模型名。"};
  provider.run('providerInput("key","fake-private-1234")'); await provider.run("fetchProviderModels()");
  assert.match(form(),/此地址没有模型列表/); assert.match(form(),/id="provider-custom-model"/);
  provider.run('providerInput("model","fictional");providerInput("base","")');
  assert.match(form(),/id="provider-save"[^>]*disabled/);
  provider.run('providerInput("base","https://example.invalid/v1");providerInput("key","")');
  assert.match(form(),/id="provider-save"[^>]*disabled/);
  provider.run('providerInput("key","fake-private-1234")');
  const saving=provider.run('providerSave()'); await provider.run('providerSave()'); await saving;
  assert.deepEqual(providerPosts.map(p=>p.action),['models','models','test_save']);
  assert.equal(providerPosts.at(-1).key,'fake-private-1234');
  assert.ok(providerPosts.filter(p=>!['models','test_save'].includes(p.action)).every(p=>!p.key));
  assert.equal(provider.elements.get('#provider-key').value,'');
  assert.doesNotMatch(provider.run('JSON.stringify(D.settings)'),/fake-private-1234/);
  assert.equal(provider.run('S.providerBusy'),null);
  provider.run('providerEdit("p1");S.providerEdit.savedBase="https://example.invalid/v1";providerInput("base",S.providerEdit.savedBase);providerInput("key","")');
  assert.doesNotMatch(form(),/id="provider-save"[^>]*disabled/,"editing can keep a saved key at the same address");
  provider.run('providerInput("key","invalid key")');
  assert.match(form(),/id="provider-save"[^>]*disabled/,"an invalid replacement key disables saving");
  // 超级清单账号: sign-in opens the browser, the page asks until it is done; WeChat picks and the phone QR go to the same endpoint
  const cloudState=clone(base), cloudPosts=[]; let polls=0;
  cloudState.settings={cloud:{servers:{cn:true},regions:{cn:"国内"},methods:{cn:[{provider:"feishu",name:"飞书"}]},logged_in:false,limits:{},usage:{wechat:{},meetings:{}}}};
  const cloud=await harness(async(url,opts)=>{
    if(url==="/api/state")return response(cloudState);
    const b=JSON.parse(opts.body); cloudPosts.push(b);
    if(b.op==="login")return response({ok:true,url:"http://127.0.0.1:8000/dev/authorize/feishu?state=x",provider:"feishu"});
    if(b.op==="poll"){ polls++; if(polls===1)return {ok:false,status:503,json:async()=>({ok:false,reply:"账号服务暂时连不上"})};
      if(polls===2)return response({ok:true,state:"pending"}); cloudState.settings.cloud={...cloudState.settings.cloud,logged_in:true,label:"飞书账号",provider:"feishu"}; return response({ok:true,state:"done"}); }
    if(b.op==="wechat")return response({ok:true,limit:1,used:2,chats:[{id:"x1",name:"虚构群",allowed:true},{id:"x2",name:"虚构好友",allowed:true}],other:0});
    if(b.op==="qr")return response({ok:true,id:"q9",status:"pending",svg:"<svg>qr</svg>",expires_at:"x"});
    if(b.op==="qr_status")return response({ok:true,id:"q9",status:"scanned",device_name:"虚构手机",confirmation_code:"654321"});
    if(b.op==="qr_confirm")return response({ok:true,id:"q9",status:"confirmed"});
    return response({ok:true,cloud:cloudState.settings.cloud});
  });
  await cloud.run("load()");
  cloud.run('S.cloudMethods={cn:[{provider:"feishu",name:"飞书",configured:true}]}');
  await cloud.run("cloudLogin('cn','feishu')");
  assert.deepEqual(cloudPosts[0],{op:"login",region:"cn",provider:"feishu"});
  assert.match(cloud.run("accountPage()"),/等待浏览器授权/);
  assert.equal(cloud.run("S.cloudLogin.provider"),"feishu","the account service could not be reached for a moment: still waiting");
  await cloud.run("cloudPoll()"); await cloud.run("cloudPoll()");
  assert.equal(cloud.run("S.cloudLogin"),null); assert.match(cloud.run("accountPage()"),/飞书账号[\s\S]*退出登录/);
  await cloud.run("cloudWechat()");
  assert.deepEqual(clone(cloud.run("S.cloudDlg.keep")),["x1"],"no more kept than the plan allows");
  cloud.run('cloudWxToggle("x1"); cloudWxToggle("x2")');
  await cloud.run("cloudWxSave()");
  assert.deepEqual(cloudPosts.at(-1),{op:"wechat_keep",keep:["x2"]}); assert.equal(cloud.run("S.cloudDlg"),null);
  await cloud.run("cloudQr()"); assert.match(cloud.run("cloudDialog()"),/<svg>qr<\/svg>/);
  await cloud.run("cloudQrPoll()"); assert.match(cloud.run("cloudDialog()"),/654 321/);
  await cloud.run("cloudQrConfirm()"); assert.deepEqual(cloudPosts.at(-1),{op:"qr_confirm",id:"q9",code:"654321"});
  assert.match(cloud.run("cloudDialog()"),/手机已登录/);
  cloud.run("closeAiDialog()"); assert.ok(!cloudPosts.some(b=>b.op==="qr_cancel"),"a phone already signed in is not cancelled by closing");
  await cloud.run("cloudQr()"); cloud.run("closeAiDialog()"); assert.equal(cloudPosts.at(-1).op,"qr_cancel","closing a code nobody used cancels it");
  // Native Apple uses server-declared audiences and only sends Apple credentials to the local bridge.
  const appleState=clone(base),applePosts=[];
  appleState.settings={cloud:{servers:{cn:true},regions:{cn:"国内"},methods:{},logged_in:false,limits:{},usage:{wechat:{},meetings:{}}}};
  const apple=await harness(async(url,opts)=>{
    if(url==="/api/state")return response(appleState);
    const b=JSON.parse(opts.body);applePosts.push(b);
    if(b.op==="methods")return response({ok:true,methods:[{provider:"apple",name:"Apple",configured:true,native:true,browser:false,client_ids:["com.agent-matrix.monitor"]},{provider:"email",name:"邮箱",configured:true}]});
    if(b.op==="apple_native_start")return response({ok:true,state:"s".repeat(40),nonce:"n".repeat(40),client_id:"com.agent-matrix.monitor"});
    if(b.op==="apple_native_complete"){appleState.settings.cloud.logged_in=true;return response({ok:true,state:"done"});}
    return response({ok:true});
  });
  await apple.run("load()");apple.run("accountPage()");await new Promise(setImmediate);
  assert.doesNotMatch(apple.run("accountPage()"),/暂未开通|Apple/,"an unavailable method has no row at all");assert.match(apple.run("accountPage()"),/用验证码登录/);
  apple.run('window.superlistApple={available:true,bundleID:"not-registered"}');assert.doesNotMatch(apple.run("accountPage()"),/cloudAppleNative|暂未开通/,"a native Apple that is not registered for this build shows no row");
  apple.run('window.superlistApple={available:true,bundleID:"com.agent-matrix.monitor"};window.webkit={messageHandlers:{superlistApple:{postMessage:async b=>({ok:true,state:b.state,id_token:"fake-apple-token",code:"fake-apple-code"})}}}');
  assert.match(apple.run("accountPage()"),/cloudAppleNative\('cn'\)/);
  await apple.run('cloudAppleNative("cn")');assert.equal(apple.run('S.cloudLogin'),null);
  assert.deepEqual(applePosts.find(b=>b.op==="apple_native_complete"),{op:"apple_native_complete",state:"s".repeat(40),id_token:"fake-apple-token",code:"fake-apple-code"});
  assert.doesNotMatch(apple.run('accountPage()'),/fake-apple-token|fake-apple-code/);
  apple.run('D.settings.cloud.logged_in=false;window.webkit.messageHandlers.superlistApple.postMessage=async()=>({ok:false,cancelled:true})');
  const count=applePosts.filter(b=>b.op==="apple_native_complete").length;await apple.run('cloudAppleNative("cn")');
  assert.equal(applePosts.filter(b=>b.op==="apple_native_complete").length,count);assert.equal(applePosts.at(-1).op,"cancel");
  apple.run('window.webkit.messageHandlers.superlistApple.postMessage=async()=>({ok:true,state:"wrong",id_token:"bad",code:"bad"})');await apple.run('cloudAppleNative("cn")');assert.equal(applePosts.filter(b=>b.op==="apple_native_complete").length,count);
  // 在等的事: 已告知 / 还没好 / a new one go to /api/reminders, and the list shows the change at once
  const remState=clone(base), remPosts=[];
  remState.reminders=[{id:5,kind:"wait",wait_for:"App 审核通过",then_do:"告诉马豪铭",status:"hit",hit:{where:"邮件",at:"2026-11-29 15:02"},days:1,source:"聊天"}];
  const rem=await harness(async(url,opts)=>{ if(url==="/api/state")return response(remState); remPosts.push([url,JSON.parse(opts.body)]); return response({ok:true,id:9}); });
  await rem.run("load()");
  await rem.run("remAct(5,'notyet')");
  assert.deepEqual(remPosts.at(-1),["/api/reminders",{op:"notyet",id:5}]);
  await rem.run("remAct(5,'done')"); assert.deepEqual(remPosts.at(-1)[1],{op:"done",id:5});
  rem.run(`document.querySelector('#rem-w-p').value='回复了报价';document.querySelector('#rem-t-p').value='跟进'`);
  await rem.run(`remSave({person:"王总",watch:true})`);
  assert.deepEqual(remPosts.at(-1)[1],{op:"add",wait_for:"王总回复了报价",then_do:"跟进",due:null,person:"王总",n:null,rid:"",watch:true});
  // 邮箱验证码登录 against a stand-in local service: send the code, sign in, signed in shows
  const emState=clone(base), emPosts=[];
  emState.settings={cloud:{servers:{cn:true},regions:{cn:"国内"},methods:{cn:[]},logged_in:false,limits:{},usage:{wechat:{},meetings:{}}}};
  const em=await harness(async(url,opts)=>{
    if(url==="/api/state")return response(emState);
    const b=JSON.parse(opts.body); emPosts.push(b);
    if(b.op==="methods")return response({ok:true,methods:[{provider:"email",name:"邮箱",configured:true}]});
    if(b.op==="email_code")return b.email==="busy@example.com"?{ok:false,status:400,json:async()=>({ok:false,reply:"发送太频繁，请稍后再试"})}:response({ok:true,expires_in:300});
    if(b.op==="email_login"){ if(b.code!=="123456")return {ok:false,status:400,json:async()=>({ok:false,reply:"验证码不对，还可以再试 4 次"})};
      emState.settings.cloud={...emState.settings.cloud,logged_in:true,provider:"email",label:"wang@example.com"}; return response({ok:true,state:"done",cloud:emState.settings.cloud}); }
    return response({ok:true});
  });
  await em.run("load()"); em.run("accountPage()"); await new Promise(r=>setImmediate(r));
  assert.match(em.run("accountPage()"),/用验证码登录/, "asked the server, which can send codes");
  em.run('S.emailLogin={region:"cn"}; document.querySelector("#em-addr").value="Miles"');
  await em.run("cloudEmailCode()"); assert.equal(em.run("S.emailLogin.msg"),"邮箱格式不对", "a real server: the test account's name is not let through");
  em.run('document.querySelector("#em-addr").value="not-an-email"');
  await em.run("cloudEmailCode()"); assert.equal(em.run("S.emailLogin.msg"),"邮箱格式不对"); assert.ok(!emPosts.some(b=>b.op==="email_code"));
  em.run('document.querySelector("#em-addr").value="busy@example.com"'); await em.run("cloudEmailCode()");
  assert.equal(em.run("S.emailLogin.msg"),"发送太频繁，请稍后再试"); assert.equal(em.run("!!S.emailLogin.sent"),false);
  em.run('document.querySelector("#em-addr").value="wang@example.com"'); await em.run("cloudEmailCode()");
  assert.deepEqual(emPosts.at(-1),{op:"email_code",region:"cn",email:"wang@example.com"});
  assert.equal(em.run("S.emailLogin.sent"),true); assert.ok(em.run("emailLeft(S.emailLogin)")>55, "60 s before another code");
  await em.run("cloudEmailCode()"); assert.equal(emPosts.filter(b=>b.op==="email_code").length,2, "no second send while counting down");
  em.run('document.querySelector("#em-code").value="12345"'); await em.run("cloudEmailLogin()"); assert.equal(em.run("S.emailLogin.msg"),"验证码是 6 位数字");
  em.run('document.querySelector("#em-code").value="000000"'); await em.run("cloudEmailLogin()"); assert.equal(em.run("S.emailLogin.msg"),"验证码不对，还可以再试 4 次");
  em.run('S.emailLogin.until=0; document.querySelector("#em-code").value="000000"; drafts.set("em-code","000000")');
  await em.run("cloudEmailCode()");
  assert.equal(em.run('document.querySelector("#em-code").value'), "", "resend clears the previous code from the visible input");
  assert.equal(em.run('drafts.has("em-code")'), false, "a redraw cannot restore the previous code");
  const beforeEmpty=emPosts.length;
  await em.run("cloudEmailLogin()"); assert.equal(emPosts.length,beforeEmpty,"empty input never spends an attempt");
  em.run('document.querySelector("#em-addr").value="other@example.com"; document.querySelector("#em-code").value="123456"');
  await em.run("cloudEmailLogin()"); assert.equal(emPosts.length,beforeEmpty,"do not verify against a hidden previous address");
  em.run('document.querySelector("#em-addr").value="wang@example.com"');
  em.run('document.querySelector("#em-code").value="123456"'); await em.run("cloudEmailLogin()");
  assert.deepEqual(emPosts.at(-1),{op:"email_login",region:"cn",email:"wang@example.com",code:"123456"});
  assert.equal(em.run("S.emailLogin"),null); assert.match(em.run("accountPage()"),/wang@example.com[\s\S]*退出登录/);
  // the local test environment (the server says test_login): Miles / 8888 goes through to it
  const tlState=clone(base), tlPosts=[];
  tlState.settings={cloud:{servers:{cn:true},regions:{cn:"国内"},methods:{cn:[]},logged_in:false,limits:{},usage:{wechat:{},meetings:{}}}};
  const tl=await harness(async(url,opts)=>{
    if(url==="/api/state")return response(tlState);
    const b=JSON.parse(opts.body); tlPosts.push(b);
    if(b.op==="methods")return response({ok:true,methods:[{provider:"email",name:"邮箱",configured:true,test_login:true}]});
    if(b.op==="email_code")return response({ok:true,expires_in:300});
    if(b.op==="email_login"){ tlState.settings.cloud={...tlState.settings.cloud,logged_in:true,provider:"email",provider_name:"邮箱",region:"cn",label:"Miles · 测试账号 · 仅本机"}; return response({ok:true,state:"done",cloud:tlState.settings.cloud}); }
    return response({ok:true});
  });
  await tl.run("load()"); tl.run("accountPage()"); await new Promise(r=>setImmediate(r));
  tl.run('S.emailLogin={region:"cn"}; document.querySelector("#em-addr").value="Miles"'); await tl.run("cloudEmailCode()");
  assert.deepEqual(tlPosts.at(-1),{op:"email_code",region:"cn",email:"Miles"});
  tl.run('document.querySelector("#em-code").value="8888"'); await tl.run("cloudEmailLogin()");
  assert.deepEqual(tlPosts.at(-1),{op:"email_login",region:"cn",email:"Miles",code:"8888"});
  assert.match(tl.run("accountPage()"),/Miles · 测试账号 · 仅本机/);
  // Required login gate: no stale items, deep-link views or onboarding before verified login.
  const gatedState=clone(base);gatedState.gate={allowed:false,state:"login",user:null};gatedState.settings={onboarded:true,cloud:{servers:{cn:true},methods:{},regions:{cn:"国内"}}};
  const gated=await harness(async(url,opts)=>url==="/api/state"?response(gatedState):response({ok:true,methods:[{provider:"email",configured:true}]}));
  await gated.run("load()");gated.run('S.item=1;S.view="mem";S.ob={step:0};render()');
  assert.match(gated.elements.get("#main").innerHTML,/真正的AI待办，自动收，直接办。/);assert.doesNotMatch(gated.elements.get("#main").innerHTML,/认识你|测试事项/);assert.equal(gated.elements.get("#side").innerHTML,"");
  gatedState.gate={allowed:true,state:"ready",user:"one"};gatedState.settings={onboarded:false,guide_version:7};await gated.run("load()");assert(gated.run("S.ob"));
  gated.run('S.ob={step:OB.findIndex(x=>x.key==="ai")};S.subs=[{name:"claude",state:"live",installed:true,label:"Claude",models:[{value:""}]}];D.settings.engine="claude";D.settings.engine_tests={claude:{ok:true}};D.system={listener:"没在运行",engines:{claude:true,codex:false}}');
  assert.equal(gated.run("obReady(setupSteps())"),true);assert.match(gated.run("obView()"),/>下一步</);assert.match(gated.run("obView()"),/retryListener/);
  gated.run('D.settings.engine="api";D.settings.api={key:true,target:["fake","https://example.invalid","model"]};D.settings.engine_tests={api:{ok:true}}');assert.equal(gated.run("obReady(setupSteps())"),true);
  gated.run('D.settings.engine="driver:External";D.settings.drivers=[{name:"External",online:true}]');assert.equal(gated.run("obReady(setupSteps())"),true);
  gated.run('D.settings.drivers=[];D.settings.api={};D.settings.engine_tests={}');assert.equal(gated.run("obReady(setupSteps())"),false);
  gatedState.gate={allowed:false,state:"switch",user:"two",message:"正在打开这个账号自己的资料…"};await gated.run("load()");assert.match(gated.elements.get("#main").innerHTML,/正在打开你的资料/);assert.doesNotMatch(gated.elements.get("#main").innerHTML,/测试事项|另一账号/);assert.equal(gated.run("S.item"),null);
  const saveFailure=await harness(async(url)=>url==="/api/state"?response({...clone(base),settings:{onboarded:false,engine:"claude",engine_tests:{claude:{ok:true}}}}):{ok:false,status:500,json:async()=>({error:"保存失败"})});
  await saveFailure.run("load()");saveFailure.run('S.ob={step:OB.findIndex(x=>x.key==="done")};D.system={listener:"没在运行"}');await saveFailure.run("obDone()");assert(saveFailure.run("S.ob"));assert.equal(saveFailure.run("D.settings.onboarded"),false);
  const usage=await harness(async(url)=>url==="/api/state"?response(base):response({requests:1,complete_requests:0,incomplete_requests:1,totals:{input:null,output:null},costs:[{kind:"model_reference",currency:"USD",amount:"0.1234"}],groups:[],rows:[],history_note:"历史不完整"}));
  await usage.run("load()");usage.run('S.view="sys";S.setTab="usage"');await usage.run("loadUsage()");
  assert.match(usage.run("usagePage()"),/未知/);assert.match(usage.run("usagePage()"),/订阅模型计价参考（非扣费）/);assert.match(usage.run("usagePage()"),/历史不完整/);
  usage.run('S.usage={requests:0,totals:{input:null,output:null},costs:[],groups:[],rows:[]}');assert.match(usage.run("usagePage()"),/暂无法估算/);assert.doesNotMatch(usage.run("usagePage()"),/已扣费/);
  // 运行时段：点了立刻选中；账号服务没连上（401）→ 退回、原因写在这个界面里；gate 没就绪时不弹引导
  const runSettings=run=>({...clone(base),settings:{onboarded:true,guide_version:99,run}});
  const runFail=await harness(async(url)=>url==="/api/state"?response(runSettings({chosen:false,mode:"always",days:[0,1,2,3,4],start:"09:00",end:"18:30",lead:30,state:{}})):{ok:false,status:401,json:async()=>({error:"请先登录",code:"LOGIN_REQUIRED"})});
  await runFail.run("load()");
  assert.match(runFail.run("runChooser(D.settings,true)"),/class="chip on" onclick="saveRun\(\{run_mode:'work'\}\)">上班时间<small class="rec">推荐/,"recommended and selected before any choice");
  const runSaving=runFail.run("saveRun({run_mode:'work'})");
  assert.equal(runFail.run("D.settings.run.chosen"),true,"selected at once, before the server answers");
  await runSaving;
  assert.equal(runFail.run("D.settings.run.chosen"),false,"rolled back");
  assert.match(runFail.run("runChooser(D.settings,true)"),/class="form-err" role="alert">账号服务暂时没有连上，设置没有保存/,"the reason is in the same panel");
  const okRun=await harness(async(url)=>url==="/api/state"?response(runSettings({chosen:true,mode:"work",days:[0,1,2,3,4],start:"09:00",end:"18:30",lead:30,state:{}})):response({ok:true}));
  await okRun.run("load()");assert.match(okRun.run("runChooser(D.settings,true)"),/工作日[\s\S]*工作时段/,"after the choice the days and hours open");
  const lockedGate=await harness(async()=>response({...clone(base),gate:{allowed:false,state:"offline",message:"暂时无法验证登录"},settings:{}}));
  await lockedGate.run("load()");assert.equal(lockedGate.run("S.ob"),undefined,"a not-ready account service never opens the guide");
  // 新手引导：每屏一件事；名字必填；至少连一个来源才能往下走；完成时没选过运行时段就默认上班时间
  const posts2=[];
  const guide=await harness(async(url,opts)=>{ if(url==="/api/state")return response({...clone(base),settings:{onboarded:false,guide_version:7,me:{name:"小王"},want_feishu:true,engine:"claude",engine_tests:{claude:{ok:true}},run:{chosen:false}}}); posts2.push([url,JSON.parse(opts.body)]); return response({ok:true}); });
  await guide.run("load()");
  assert.deepEqual(JSON.parse(JSON.stringify(guide.run("OB.map(o=>o.key)"))),["me","tools","store","ai","notify","perms","done"]);
  guide.run('S.ob={step:0}'); assert.doesNotMatch(guide.run("obView()"),/ob-alias|常用别名/,"one input: the name");
  guide.run('S.ob={step:1}'); assert.match(guide.run("obView()"),/连一个工作来源/);
  guide.run('D.settings.want_feishu=false;D.settings.want_wechat=false'); assert.match(guide.run("obView()"),/disabled onclick="obGo\(1\)">先连一个来源/,"no source yet: cannot go on");
  await guide.run("obGo(1)"); assert.equal(guide.run("S.ob.step"),1,"stays on the sources step");
  guide.run('D.settings.want_feishu=true'); assert.match(guide.run("obView()"),/onclick="obGo\(1\)">下一步/);
  guide.run('S.ob={step:OB.findIndex(x=>x.key==="done")}');
  await guide.run("obDone()");
  const final=posts2.find(([u,b])=>u==="/api/settings"&&b.onboarded);
  assert.deepEqual([final[1].guide_version,final[1].run_mode],[7,"work"],"nothing chosen for the run time: 上班时间 by default");
  // 「AI 提示词驱动」已停用：选过它的旧用户自动切回 AI 订阅套餐使用，一句话说明，不报错
  const dropPosts=[];
  const dropped=await harness(async(url,opts)=>{ if(url==="/api/state")return response({...clone(base),settings:{onboarded:true,guide_version:99,engine:"driver:Antigravity",engine_sort:"driver:Antigravity"}}); if(url==="/api/subs")return response({subs:[{name:"claude",installed:true,state:"订阅",label:"Claude Code"}]}); dropPosts.push([url,JSON.parse(opts.body)]); return response({ok:true}); });
  await dropped.run("load()"); await new Promise(r=>setImmediate(r)); await new Promise(r=>setImmediate(r));
  assert.deepEqual(dropPosts.find(([u])=>u==="/api/settings")[1],{engine:"claude",engine_sort:"claude"},"moved back to the signed-in subscription");
  // 引导里的真实读回：只用 /api/readstats 的数字；0 或没读过就「正在读取…」，Jira 只显示最近读取时间
  let rs={ok:true,hours:24,total:7,sources:[{kind:"feishu",name:"飞书",count:7,latest_message_at:"2026-11-30T09:00:00+08:00",last_read_at:"2026-11-30T09:05:00+08:00"},{kind:"mail",name:"邮箱",count:0,latest_message_at:null,last_read_at:null},{kind:"jira",name:"Jira",count:0,latest_message_at:null,last_read_at:"2026-11-30T09:10:00+08:00"}]};
  const rsPaths=[];
  const readback=await harness(async(url)=>{ if(url==="/api/state")return response({...clone(base),settings:{onboarded:false,guide_version:7,want_feishu:true,want_mail:true,mail_enabled:true,jira:{},engine:"claude"}}); rsPaths.push(url); return response(rs); });
  await readback.run("load()");
  readback.run('S.ob={step:OB.findIndex(x=>x.key==="tools")}'); readback.run("obView()");
  await new Promise(r=>setImmediate(r)); await new Promise(r=>setImmediate(r));
  assert.ok(rsPaths.includes("/api/readstats?hours=24"),"asks the real read-back");
  let rsHtml=readback.run("readBlock()");
  assert.match(rsHtml,/读到了 7 条最近消息/); assert.match(rsHtml,/飞书<\/span><b>7 条/);
  assert.match(rsHtml,/邮箱<\/span><b>正在读取…/,"zero is never shown as a number");
  rs.total=0; rs.sources[0].count=0; readback.run("S.rsAt=0"); readback.run("readBlock()"); await new Promise(r=>setImmediate(r)); await new Promise(r=>setImmediate(r));
  rsHtml=readback.run("readBlock()"); assert.match(rsHtml,/<div class="rs-h">正在读取…/); assert.doesNotMatch(rsHtml,/读到了/,"nothing read yet: no number");
  readback.run("D.settings.want_jira=true"); readback.run("S.rsAt=0"); readback.run("readBlock()"); await new Promise(r=>setImmediate(r)); await new Promise(r=>setImmediate(r));
  assert.match(readback.run("readBlock()"),/Jira<\/span><b>已连接，最近读取 \d{2}:\d{2}/,"Jira has only a last-read time");
  const cold=await harness(async()=>{throw new Error("offline");});
  await cold.run("D=null; load()");
  assert.match(cold.elements.get("#main").innerHTML,/无法连接本机服务[\s\S]*重试/);
  const oneSuggestion={id:"a".repeat(64),title:"核对报价",source:"隔离聊天",quote:"下周可能需要报价"};
  let suggested=[oneSuggestion], decisions=0;
  const intake=await harness(async(url,opts)=>{
    if(url==="/api/state") return response({...base,suggestions:suggested});
    assert.equal(url,"/api/intake/decision");
    assert.deepEqual(JSON.parse(opts.body),{id:oneSuggestion.id,action:"accept"});
    decisions++; suggested=[]; return response({ok:true});
  });
  await intake.run("load()");
  assert.match(intake.run("suggestionList()"),/核对报价[\s\S]*收进事项/);
  await intake.run('globalThis.b={disabled:false,parentElement:{querySelectorAll:()=>[b]}};Promise.all([decideSuggestion(b,D.suggestions[0].id,"accept"),decideSuggestion(b,D.suggestions[0].id,"accept")])');
  assert.equal(decisions,1);assert.equal(intake.run("suggestionList()"),"");
  assert.equal(intake.run("suggestButton()"),"", "no suggestion: no button");
  { // 建议、可能漏掉的事：不用事项列表的 .row 三列网格（标题会被塞进勾选框那 20px 一列，竖着一字一行）；来源写清谁、哪篇文档、什么时候，原话一句
    intake.run(`D.suggestions=[{id:"b".repeat(64),title:"补充需求文档",source:"文档「智能纪要：产品周会 2026年12月2日」 · 可能就是 #56「修改需求文档」",
      quote:"[智能纪要：产品周会 2026年12月2日 2026-12-02 12:04 张晓] - [ ] 补充需求文档：在需求文档对应位置补充默认开启的说明"},
      {id:"c".repeat(64),title:"研讨方案",source:"文档「智能纪要：例会」",quote:"[智能纪要：例会 2026-12-02 11:29 文档] - [ ] 研讨方案：共同研讨后续的处理方案"},
      {id:"d".repeat(64),title:"核对报价",source:"隔离聊天",quote:"下周可能需要报价"}]`);
    const list=intake.run("suggestionList()");
    assert.doesNotMatch(list,/class="row/, "not the item list's grid row");
    assert.equal((list.match(/class="sg-row"/g)||[]).length,3);
    assert.match(list,/<b class="sg-t" title="补充需求文档">补充需求文档<\/b><div class="sg-meta"><span class="" title="张晓 @ 了你">张晓 @ 了你<\/span><span class="sg-grow" title="文档「智能纪要：产品周会 2026年12月2日」">[^<]*<\/span><span class="" title="12-02 12:04">12-02 12:04<\/span><span class="sg-grow" title="可能就是 #56「修改需求文档」">/, "who @ 了你 · which document · when · maybe the same as");
    assert.match(list,/<div class="sg-quote" title="在需求文档对应位置补充默认开启的说明">“在需求文档对应位置补充默认开启的说明”<\/div>/, "the words once: the title is not said twice");
    assert.doesNotMatch(list,/>文档 @ 了你</, "no person named: no 「文档 @ 了你」");
    assert.match(list,/title="隔离聊天">隔离聊天<\/span><\/div><div class="sg-quote"[^>]*>“下周可能需要报价”/, "a suggestion from a chat (no brackets) still reads");
    assert.match(list,/<div class="sg-acts"><button class="btn pri" onclick="decideSuggestion\(this,'b{64}','accept'\)">收进事项<\/button><button class="btn" onclick="decideSuggestion\(this,'b{64}','merge',56\)">已经在 #56 里<\/button>/,
      "the item it may already be in: one click puts it there");
    assert.match(list,/onclick="S.sgPick='c{64}';render\(\)">已经在某件事里…<\/button><button class="btn ghost" onclick="decideSuggestion\(this,'c{64}','dismiss'\)">忽略/);
    // Pending suggestions are the last entry in the item filter row.
    const bar=intake.run("listPrefs().hideEmpty=false; listBar([])");
    assert.match(bar,/data-list-split="done"[^>]*>已结束<span class="n">\d+<\/span><\/button><button type="button" class="list-split suggestion-split" id="sugg-btn"[^>]*>建议<span class="n">3<\/span><\/button><\/div>/);
    assert.match(intake.run("S.sugg=true; suggestPanel()"),/class="health-panel sugg-panel"[\s\S]*建议 3[\s\S]*已经在 #56 里/);
    assert.match(intake.run("S.sgPick='c'.repeat(64); suggestionRows()"),/class="choice-field[^"]*" id="sg-n-c{64}"[\s\S]*>并进<\/button>/, "pick the item with the shared control");
    intake.run("S.sugg=false; S.sgPick=null");
    intake.run(`D.suggestions=[{id:"e".repeat(64),title:"「AI项目例会」里分给你的 4 件事",source:"文档「智能纪要：AI项目例会」（和「智能纪要：AI项目例会（下）」是同一场会） · #56、#86 可能已经是其中的事",
      quote:["[智能纪要：AI项目例会 2026-12-02 11:29 张晓] - [ ] 补充需求文档：补充默认开启的说明","[智能纪要：AI项目例会 2026-12-02 11:29 李明远] - [ ] 研讨方案：确定落地形式",
             "[智能纪要：AI项目例会 2026-12-02 11:29 张晓] - [ ] 配置日报：梳理核心数据","[智能纪要：AI项目例会 2026-12-02 11:29 王一凡] - [ ] 发布海报：制作并发布"].join("\\n")}]`);
    const group=intake.run("suggestionList()");
    assert.match(group,/title="张晓、李明远 等 3 人 @ 了你"/, "one meeting's to-dos: who asked, once each");
    assert.match(group,/sg-grow" title="文档「智能纪要：AI项目例会」（和「智能纪要：AI项目例会（下）」是同一场会）">[^<]*<\/span><span class="" title="12-02 11:29">/, "which document, when");
    assert.match(group,/title="#56、#86 可能已经是其中的事"/);
    assert.match(group,/“补充需求文档：补充默认开启的说明”<\/div><div class="sg-quote"[^>]*>“研讨方案：确定落地形式”<\/div><div class="sg-quote">还有 2 件<\/div>/, "each to-do its own line; more than three: two and 「还有 N 件」");
    intake.run(`S.view="all"; S.listContext=null; S.listDirectory=null; D.memory={...(D.memory||{}),project_suggestions:[{id:7,project_id:"p",title:"补上线公告",project:"会员体系",version:"二期",why:"上线清单里有，没人认领",url:"https://example.com/x"}]}`);
    const missed=intake.run("missedProjectWork()");
    assert.doesNotMatch(missed,/class="row/);
    assert.match(missed,/可能漏掉的事 · 1[\s\S]*sg-t" title="补上线公告"[\s\S]*会员体系[\s\S]*二期[\s\S]*上线清单里有，没人认领[\s\S]*sg-link"><a href="https:\/\/example.com\/x"[^>]*>查看来源 ↗[\s\S]*decideMissed\(this,7,'accept'\)">加为事项/);
    const css=fs.readFileSync(path.join(__dirname,"../src/agent_matrix/app/ui/app.css"),"utf8");
    assert.match(css,/\.sg-row\{display:flex;/); assert.match(css,/\.sg-t\{[^}]*-webkit-line-clamp:2/, "the title shows two lines, then …");
    assert.match(css,/\.sg-main\{[^}]*min-width:0/); assert.match(css,/\.sg-acts\{flex:none/, "the buttons keep their size and do not squeeze the title");
    intake.run("D.suggestions=[]; D.memory.project_suggestions=[]");
  }
  { // 系统权限的开关：开着的都能关、关了能再开；「已开启，检测」每次都有结果或说清为什么没有；新手引导的「打开系统通知」
    const items=()=>[
      {key:"fda",title:"完全磁盘访问",why:["读微信聊天和各 AI 的记忆、对话"],state:"on",problem:"",fix:"在「完全磁盘访问」里打开"},
      {key:"notify",title:"通知",why:["新事项、事项变化、待验收、AI 提问等"],state:notifyOn?notifyState:"closed",enabled:notifyOn,problem:"",fix:"在「通知」里打开",quiet_hours:{on:true,from:"23:00",to:"08:00"}},
      {key:"background",title:"后台运行",why:["开机后自己在后台运行"],state:bgOn?"on":"closed",owner_off:!bgOn,problem:"",fix:"在「登录项」里打开"}];
    let notifyOn=true,bgOn=true,notifyState="on"; const calls=[];
    const perm=await harness(async(url,opts)=>{
      if(url==="/api/state")return response({...clone(base),settings:{onboarded:true,guide_version:99},permissions:{platform:"mac",items:items(),off:[]}});
      const body=JSON.parse(opts.body); calls.push(body);
      if(body.op==="notify") notifyOn=body.on;
      if(body.op==="background") bgOn=body.on;
      return response({ok:true,shell:body.op==="background",permissions:{platform:"mac",items:items(),off:[]}});
    });
    await perm.run("load()");
    perm.run('globalThis.toasts=[]; toast=(t)=>toasts.push(t); globalThis.shellSaid=[]; window.webkit={messageHandlers:{permissionAction:{postMessage:m=>shellSaid.push(m)}}}');
    let page=perm.run('S.setTab="perm"; sysPage()');
    assert.match(page,/通知[\s\S]*已开启[\s\S]*permSwitch\('notify',false\)">关闭/, "on: it can be turned off");
    assert.match(page,/permSwitch\('fda',false\)">关闭/);
    assert.match(page,/夜里不弹[\s\S]*value="23:00"[\s\S]*value="08:00"/, "quiet hours under 通知");
    // 通知: off in 超级清单, then on again
    await perm.run("permSwitch('notify',false)");
    assert.deepEqual(calls.at(-1),{op:"notify",on:false});
    page=perm.run('sysPage()');
    assert.match(page,/通知[\s\S]*已关闭[\s\S]*permSwitch\('notify',true\)">打开/, "closed: 已关闭 and 打开");
    assert.equal(perm.run("permCard()"),"", "turned off by the owner: no card at the top");
    await perm.run("permSwitch('notify',true)");
    assert.deepEqual(calls.at(-1),{op:"notify",on:true});
    assert.match(perm.run('sysPage()'),/permSwitch\('notify',false\)">关闭/, "on again");
    // 后台运行: a sentence to confirm, then off; the Mac app switches its own login item; on again
    perm.run('globalThis.asked=[]; openConfirm=(o)=>{ asked.push(o.body); return Promise.resolve(false); }');
    await perm.run("permSwitch('background',false)");
    assert.equal(calls.at(-1).op,"notify", "not confirmed: nothing happens");
    assert.equal(perm.run("asked[0]"),"关掉后，重启电脑后不会自己在后台运行：不再收消息、不再让 AI 干活。", "the agreed sentence");
    perm.run('openConfirm=()=>Promise.resolve(true)');
    await perm.run("permSwitch('background',false)");
    assert.deepEqual(calls.at(-1),{op:"background",on:false});
    assert.ok(perm.run("shellSaid").includes("bg:off"), "the Mac app is told");
    assert.match(perm.run('sysPage()'),/后台运行[\s\S]*已关闭[\s\S]*permSwitch\('background',true\)">打开/);
    await perm.run("permSwitch('background',true)");
    assert.deepEqual(calls.at(-1),{op:"background",on:true});
    assert.ok(perm.run("shellSaid").includes("bg:on"));
    // 完全磁盘访问: software cannot take it back; 关闭 opens that page in System Settings
    await perm.run("permSwitch('fda',false)");
    assert.ok(perm.run("shellSaid").includes("open:fda"));
    assert.match(perm.run("toasts.join('|')"),/只能在系统设置里关/);
    // 「已开启，检测」: checking → the shell's answer → a result, every time
    perm.run('S.shellPerm=null; S.permCheck={}');
    await perm.run("permCheck('notify')");
    assert.ok(perm.run("shellSaid").includes("check"));
    assert.match(perm.run('sysPage()'),/正在检测/);
    perm.run('window.shellPermissions({at:"now",probe:{},notify:"authorized",background:"on"})');
    assert.match(perm.run("toasts.at(-1)"),/检测完：「通知」已开启/);
    await perm.run("permCheck('notify')");
    perm.run('window.shellPermissions({at:"now",probe:{},notify:"denied",background:"on"})');
    assert.match(perm.run("S.permCheck.notify.error"),/检测完还是没开：通知被关掉了/);
    perm.run('S.permCheck={}'); await perm.run("permCheck('background')"); perm.run('permSettle("background",true)');
    // no answer at all: say so and what to do
    notifyState="unknown"; perm.run('S.shellPerm=null; S.permCheck={}');
    await perm.run("permCheck('notify')"); perm.run('permSettle("notify",true)');
    assert.match(perm.run("S.permCheck.notify.error"),/没等到检测结果：超级清单 App 没有回音/);
    // an old Mac app (no permission bridge): it cannot check notifications, and says to update
    perm.run('S.permCheck={}; delete window.webkit; document.documentElement.classList={contains:c=>c==="macapp"}');
    await perm.run("permCheck('notify')");
    assert.match(perm.run("S.permCheck.notify.error"),/超级清单 App 太旧[\s\S]*装一次新版/);
    // 新手引导: 「打开系统通知」 asks the system right away and ticks when it is on
    notifyState="off"; perm.run('S.permCheck={}; window.webkit={messageHandlers:{permissionAction:{postMessage:m=>shellSaid.push(m)}}}; D.permissions.items[1].state="off"; D.permissions.items[1].problem="还没有允许超级清单发通知"');
    perm.run('S.ob={step:OB.findIndex(x=>x.key==="notify")}');
    let ob=perm.run("obView()");
    assert.match(ob,/打开系统通知[\s\S]*permGo\('notify'\)">打开通知/);
    assert.doesNotMatch(ob,/perm-bad|还没有允许|permSwitch/, "the guide only helps to turn it on: no diagnosis, no 关闭");
    await perm.run("permGo('notify')");
    assert.equal(perm.run("shellSaid.at(-1)"),"open:notify", "the Mac app asks the system (or opens System Settings)");
    perm.run('window.shellPermissions({at:"now",probe:{},notify:"authorized",background:"on"})');
    ob=perm.run("obView()");
    assert.match(ob,/✓ 已开启/);
    assert.match(perm.run('S.ob={step:OB.findIndex(x=>x.key==="perms")}; obView()'),/完全磁盘访问[\s\S]*后台运行/);
    assert.doesNotMatch(perm.run("obView()"),/ob-perms[\s\S]*<div class="k">通知/, "通知 has its own step");
    perm.run('S.ob=null');
  }
  { // 顶部「需要你处理」卡片：去填写把光标放进那个来源的填写框；先收起这次打开期间不再出现；每个来源都能「不接了」
    let said=[]; const storage=new Map();
    const stuck={order:["wecom","slack","jira"],names:{},busy:false,jobs:{wecom:{state:"needs",step:"企业微信要扫码登录：点「去接入」",action:"retry"},
      slack:{state:"needs",step:"要你粘贴 Slack 的 User Token（xoxp- 开头）",action:"open:slack"},jira:{state:"failed",step:"接入失败",error:"Jira 读不到",action:"retry"}}};
    const card=await harness(async(url,opts)=>{
      if(url==="/api/state")return response({...clone(base),settings:{want_slack:true,want_jira:true,want_wecom:true,sourcesetup:stuck}});
      const body=JSON.parse(opts.body); said.push([url,body]);
      if(url==="/api/sources/setup"&&body.op==="off")return response({ok:true,order:stuck.order.filter(k=>k!==body.key),jobs:stuck.jobs,names:{},busy:false});
      return response({ok:true,...stuck});
    },storage);
    await card.run("load()");
    card.run('S.view="all"; S.ob=null');
    let top=card.run("setupCard()");
    assert.match(top,/3 个来源没接好[\s\S]*onclick="srcHide\(\)">先收起/);
    assert.match(top,/srcStart\('wecom'\)">去接入<\/button><button class="btn ghost" onclick="srcOff\('wecom'\)">不接了/);
    assert.match(top,/srcFill\('slack'\)">去填写<\/button><button class="btn ghost" onclick="srcOff\('slack'\)">不接了/);
    assert.match(top,/srcStart\('jira'\)">重试<\/button><button class="btn ghost" onclick="srcOff\('jira'\)">不接了/);
    assert.equal(card.run('S.view="sys"; S.setTab="tool"; setupCard()'),"", "数据接入 lists the same rows (接入进度): no second copy above them");
    assert.equal(card.run('S.view="all"; S.ob={step:1}; setupCard()'),"", "the guide has its own 接入进度");
    card.run('S.ob=null; srcFill("slack")');
    assert.equal(card.run('JSON.stringify([S.view,S.setTab,S.srcOpen.slack,S.slackPaste,S.sourceDialog])'),'["sys","tool",true,true,null]', "去填写: 数据接入, Slack's card open with its token box");
    assert.match(card.run('slackRow(D.system||{})'),/id="slacktok"/, "the box itself is there, not behind 「直接粘贴」");
    card.run('S.view="all"; S.ob={step:OB.findIndex(x=>x.key==="tools")}; srcFill("jira")');
    assert.equal(card.run("S.sourceDialog"),"jira", "in the guide: the form opens over it, the guide stays");
    assert.ok(card.run("!!S.ob"));
    assert.match(card.run("sourceDialog()"),/id="jirasite"/);
    card.run('closeAiDialog(); S.ob=null; S.view="all"; srcFill("telegram")'); assert.ok(card.run("!!S.tgForm"), "telegram: its form is open");
    card.run('srcFill("mail")'); assert.ok(card.run("!!S.mailForm"), "mail: its form is open");
    card.run('srcFill("google_workspace")'); assert.equal(card.run("S.ctxForm"),"google_workspace", "Google 等资料: its form is open");
    card.run('S.view="all"; srcHide()');
    assert.equal(card.run("setupCard()"),"", "先收起 hides it at once");
    assert.deepEqual(JSON.parse(storage.get("xinxiang-ss-hidden:test-owner")).sort(),["jira","slack","wecom"], "kept for this session (a reload of the page)");
    const again=await harness(async(url)=>response({...clone(base),settings:{sourcesetup:{...stuck,order:[...stuck.order,"mail"],jobs:{...stuck.jobs,mail:{state:"needs",step:"要你添加一个邮箱",action:"open:mail"}}}}}),storage);
    await again.run("load()"); again.run('S.view="all"; S.ob=null');
    top=again.run("setupCard()");
    assert.match(top,/1 个来源没接好[\s\S]*srcFill\('mail'\)/, "same session (the page reloaded): the ones put away stay away, a new one shows");
    assert.doesNotMatch(top,/'slack'|'jira'|'wecom'/);
    said=[];
    await card.run('srcOff("slack")');
    assert.equal(JSON.stringify(said.find(([u])=>u==="/api/sources/setup")[1]),'{"op":"off","key":"slack"}');
    assert.equal(card.run("D.settings.want_slack"),false);
    assert.doesNotMatch(card.run('S.ssHidden.keys.clear(); setupCard()'),/'slack'/, "不接了: it is gone from the card");
  }
  console.log("Live client checks passed: immediate feedback, double click, verified success, lost acknowledgement, reload, safe retry, stale response, why it failed, token refresh.");
})().catch(e=>{console.error(e);process.exitCode=1});
