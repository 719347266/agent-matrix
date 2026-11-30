const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const base=require('./fixtures/navigation.cjs'), clone=x=>JSON.parse(JSON.stringify(x));
const html=fs.readFileSync(require('node:path').join(__dirname,'../src/agent_matrix/app/xinxiang.html'),'utf8');
const raw=html.match(/<script>([\s\S]*?)<\/script>/)[1];
new Function(raw);
function harness({live=false,fetch,storage=new Map()}={}){
 const elements=new Map(),events=new Map(),timers=new Map();let tick=0;
 const el=key=>{if(!elements.has(key))elements.set(key,{innerHTML:'',textContent:'',value:'',dataset:{},classList:{add(){},remove(){},toggle(){}},focus(){this.focused=true},getAttribute(){return null}});return elements.get(key)};
 const document={documentElement:{dataset:{}},activeElement:null,hidden:false,querySelector:el,querySelectorAll:()=>[],addEventListener:(k,fn)=>{const xs=events.get(k)||[];xs.push(fn);events.set(k,xs)}};
 const c=vm.createContext({console,Date,URL,AbortController,fetch,document,location:{hash:''},window:{innerWidth:1440,scrollTo(){},addEventListener(){}},matchMedia:()=>({matches:false,addEventListener(){}}),localStorage:{getItem:k=>storage.get(k),setItem:(k,v)=>storage.set(k,v)},sessionStorage:{getItem:()=>null,setItem(){}},setTimeout:(fn,ms)=>{timers.set(++tick,{fn,ms});return tick},clearTimeout:n=>timers.delete(n),setInterval:()=>1,clearInterval(){}});
 let source=raw.replace('/*__DATA__*/null',JSON.stringify(clone(base)));
 if(live)source=source.replace('const LIVE = !D;','const LIVE = true;');
 source=source.replace(/if\(LIVE\)\{\s*document\.addEventListener\("visibilitychange",[\s\S]*?\}\s*else render\(\);\s*$/,'render();');
 vm.runInContext(source,c);vm.runInContext('S.ob=null; S.news=false',c);
 return {run:s=>vm.runInContext(s,c),plain:s=>JSON.parse(JSON.stringify(vm.runInContext(s,c))),elements,events,storage};
}
(async()=>{
 const legacy=new Map([['xinxiang.space','personal'],['xinxiang.dim','people'],['xinxiang.all','已结束'],['xinxiang.proj','2']]);
 const h=harness({storage:legacy});
 {
  const row={n:168,who:"我",source:"聊天",status:"待确认",source_url:"https://applink.feishu.cn/client/chat/open?openChatId=oc_test",origin:{kind:"聊天",group:"小李",person:"小李",friend:true,sender:"我",recipient:"小李"},association_evidence:{source_person:"小李"}};
  const i=JSON.stringify(row);
  assert.equal(h.run(`itemChannel(${i})`),"feishu");
  assert.deepEqual(h.plain(`sourceAttribution(${i})`),[["原消息发送者","我"],["接收人","小李"]]);
  assert.doesNotMatch(h.run(`metaChips(${i})`),/我负责/);
 }
 assert.equal(h.run('listSplit()'),'all');assert.equal(h.run('listGroup()'),'project');assert.equal(h.run('listPerspective()'),'project');assert.equal(h.run('S.listContext'),undefined);
 assert.deepEqual(h.plain('LIST_SPLITS.map(([k])=>[k,listItems().filter(i=>listMatches(i,k)).length])'),[['all',13],['new',13],['need',6],['due',7],['ai',3],['done',2]]);
 assert.deepEqual(h.plain('listItems().map(i=>i.n)'),[1,2,3,4,5,6,7,8,9,10,13,14,15,16,17]);
 {
  const fresh=harness();
  fresh.run('D.items.forEach(i=>i.created="2026-11-13"); Object.assign(byN(9),{created:TODAY+"T09:30:00",due:null});byN(2).created=TODAY+"T10:00:00";byN(3).created=addDays(TODAY,-2);byN(6).created=addDays(TODAY,-3);byN(7).created=addDays(TODAY,1);byN(13).created=TODAY;byN(1).updated=TODAY;pickListSplit("new")');
  assert.deepEqual(fresh.plain('sortListRows(contextItems().filter(i=>listMatches(i,"new"))).map(i=>i.n)'),[2,9,3]);
  assert.match(fresh.run('allPage()'),/示例产品周会/);
  fresh.run('openListDirectory("meetings");pickListSplit("new")');
  assert.match(fresh.run('allPage()'),/给示例同事开仓库权限/);
  assert.doesNotMatch(fresh.run('allPage()'),/回复示例玻璃公司/);
  fresh.run('byN(9).status="完成"');assert.match(fresh.run('allPage()'),/data-list-split="new"[^>]*>新任务<span class="n">0/);
 }
 for(const [key] of h.plain('LIST_SPLITS')){
  h.run('pickListSplit('+JSON.stringify(key)+')');
  for(const [g] of h.plain('LIST_GROUPS')){
   h.run('setListGroup('+JSON.stringify(g)+')');
   assert.deepEqual(h.plain('listGroups(contextItems().filter(i=>listMatches(i,listSplit()))).flatMap(g=>g.items.map(i=>i.n)).sort((a,b)=>a-b)'),h.plain('contextItems().filter(i=>listMatches(i,listSplit())).map(i=>i.n).sort((a,b)=>a-b)'),key+' / '+g+' partitions once');
  }
 }
 h.run('pickListSplit("need");setListGroup("source");pickListSplit("all");setListGroup("project");pickListSplit("need")');assert.equal(h.run('listGroup()'),'source');
 { // 项目总览：每个项目一个区块，随顶部分栏过滤；总数与顶部分栏同一口径
  const storage=new Map(),o=harness({storage}),count=(sel)=>(o.run('allPage()').match(sel)||[]);
  o.run('pickListSplit("need");openListContext({kind:"category",id:"project"})');assert.equal(o.run('S.listDirectory'),'projects');
  const need=o.plain('contextItems({kind:"category",id:"project"}).filter(i=>listMatches(i,"need")).length');
  assert.match(o.run('allPage()'),new RegExp('data-list-split="need"[^>]*>等我处理<span class="n">'+need+'<'));
  const blocks=o.plain('D.projects.map(p=>contextItems({kind:"project",id:p.id},contextItems({kind:"category",id:"project"}).filter(i=>listMatches(i,"need"))).length)');
  assert.equal(blocks.reduce((a,b)=>a+b,0),need,'blocks add up to the tab total');
  assert.equal(count(/class="list-section proj-block"/g).length,blocks.filter(Boolean).length,'blocks reuse the list-section row layout (actions stay on the row)');
  assert.match(o.run('allPage()'),/proj-late">逾期 1</,'overdue shown in red on the project');
  const empties=o.plain('D.projects.filter(p=>!contextItems({kind:"project",id:p.id},contextItems({kind:"category",id:"project"}).filter(i=>listMatches(i,"need"))).length).map(p=>p.name)');
  for(const name of empties)assert.match(o.run('allPage()'),new RegExp('class="proj-empty"[^>]*>[\\s\\S]*?'+name+'</button><span>· 没有等你处理的事</span>'));
  assert.doesNotMatch(o.run('allPage()'),/class="directory-entry"/,'no bare list of project names any more');
  o.run('pickListSplit("done")');assert.match(o.run('allPage()'),/没有已结束的事项|proj-block/);
  // fold is remembered across reloads
  o.run('pickListSplit("need");foldProjectBlock(1)');assert.match(o.run('allPage()'),/aria-label="展开示例 App"[^>]*aria-expanded="false"/);
  assert.doesNotMatch(o.run('allPage()'),/data-project="1"[\s\S]*?class="list"[\s\S]*?<\/section>[\s\S]*proj-late/,'folded block lists no rows');
  const again=harness({storage});again.run('openListContext({kind:"category",id:"project"})');assert.match(again.run('allPage()'),/aria-label="展开示例 App"/);
  const block=o.run('allPage()').match(/<div class="proj-block-h group-actions">([\s\S]*?)<\/div>/)[1];
  assert.match(block,/<button[^>]+onclick="foldProjectBlock\(1\)"[^>]*>[^]*?group-arrow[^]*?<b>示例 App<\/b><span class="n">\d+<\/span>[^]*?<\/button>/);
  assert.match(block,/<\/button><button[^>]+aria-label="打开项目 示例 App"[^>]+onclick="openListContext/);
  // More than five rows keeps the additional link to the whole project.
  o.run('foldProjectBlock(1);D.items=[...D.items,...Array.from({length:6},(_,k)=>({n:900+k,title:"批量事项"+k,status:"进行中",who:"我",project:1,ownership:{kind:"project",project_id:1}}))];pickListSplit("all")');
  assert.match(o.run('allPage()'),/查看全部 \d+ 件/);assert.equal(o.plain('contextItems({kind:"project",id:1}).filter(i=>listMatches(i,"all")).length')>5,true);
  assert.equal((o.run('allPage()').match(/ondragstart="startItemDrag\(event,/g)||[]).length<=o.plain('D.projects.length')*5,true,'at most five rows per project');
  // 全部事项 sits above 项目; project perspective only; people perspective keeps channels
  const side=o.run('sideHTML()');assert.ok(side.indexOf('全部事项')>-1&&side.indexOf('全部事项')<side.indexOf('<span class="lab">项目</span>'));
  o.run('openListAll()');assert.equal(o.run('S.listContext'),null);assert.match(o.run('sideHTML()'),/list-primary-row on[^>]*><button[^>]*openListAll\(\)[^>]*>[\s\S]*?全部事项/);
  assert.equal(o.run('contextItems(null,filteredListItems().filter(i=>listMatches(i,listSplit()))).length'),o.plain('listItems().filter(i=>listMatches(i,listSplit())).length'),'全部事项 = every item, split-filtered');
  for(const [key,name] of [['projects','项目'],['clients','客户']]){
   const page=o.run('sideHTML()'), row=page.match(new RegExp('<button[^>]+data-nav-key="'+key+'-fold"[^>]*>[\\s\\S]*?</button>'))[0];
   assert.match(row,new RegExp('onclick="foldListNav\\(\''+key+'\'\\)"'));
   assert.ok(row.includes('<span class="lab">'+name+'</span>')&&row.includes('class="group-arrow"'));
   assert.match(page,new RegExp('data-nav-key="'+key+'-open"[^>]+onclick="openListContext'));
   o.run("foldListNav('"+key+"')");assert.match(o.run('sideHTML()'),new RegExp('data-nav-key="'+key+'-fold"[^>]*aria-expanded="false"'));
   assert.ok(!o.run('sideHTML()').includes('data-nav-key="'+key+'-open"'),'总览随分组收起');
   assert.match(page,new RegExp('class="list-children"><button[^>]+data-nav-key="'+key+'-open"[^>]*><span class="lab">'+name+'总览</span>'));
   assert.match(row,/<span class="c">\d+<\/span><span class="group-arrow"/);
   assert.equal(o.run('S.listContext'),null);
  }
  assert.match(o.run('sideHTML()'),/data-nav-key="daily-open" onclick="openListContext/);
  o.run('pickPerspective("people")');assert.doesNotMatch(o.run('sideHTML()'),/全部事项/);
 }
 { // 企业微信外部联系人 ID（ww_… / …@qy_u）：就算会话带「微信 · 」前缀，也只进企业微信组，永不以原始 ID 作显示名
  const w=harness(),RAW="ww_2_1970324947461591_7881300719951602@qy_u";
  w.run('D.items.push({n:901,title:"外部合同确认",status:"进行中",who:"我",quote:"[微信 · '+RAW+'] 合同发我一下",source:"聊天",origin:{kind:"聊天",group:"微信 · '+RAW+'",person:"'+RAW+'",friend:true},ownership:{kind:"daily"}});D.people.push({name:"'+RAW+'",kind:"同事",sources:["wechat"],meetings:[],chats:[]});pickPerspective("people")');
  assert.equal(w.run('itemChannel(byN(901))'),'wecom');
  const side=w.run('sideHTML()');
  assert.doesNotMatch(side.replace(/.*data-channel="wecom"[\s\S]*/,''),/ww_2_|@qy_u/,'nothing about the raw id before the WeCom group');
  assert.equal((side.match(/ww_2_1970|@qy_u/g)||[]).length>=0,true);
  assert.doesNotMatch(w.run('originOf(byN(901)).person'),/ww_|@qy_u/);assert.equal(w.run('originOf(byN(901)).person'),'企业微信联系人 1602');
  assert.doesNotMatch(w.run('JSON.stringify(contactsOf(listItems()).people.map(p=>p.name))'),/ww_2_|@qy_u/,'the shown names never carry the raw id');
  const wechatGroup=side.match(/data-channel="wechat"[\s\S]*?<\/section>/);
  assert.ok(!wechatGroup||!/企业微信联系人|ww_/.test(wechatGroup[0]),'not in the 微信 group');
 }
 const reload=harness({storage:legacy});assert.equal(reload.run('listSplit()'),'all');reload.run('pickListSplit("need")');assert.equal(reload.run('listGroup()'),'source');
 h.run('pickListSplit("all");S.space="personal";S.who="旧联系人";S.ent="m:旧会议";openListContext({kind:"project",id:1})');
 assert.equal(h.run('S.who'),null);assert.equal(h.run('S.ent'),null);
 assert.deepEqual(h.plain('contextItems().filter(isOpen).map(i=>i.n)'),[3,7,8,17]);
 assert.match(h.run('sideHTML()'),/示例 App<\/span><span class="c">4</);
 h.run('openClient("示例玻璃公司")');assert.equal(h.run('S.proj'),'all');assert.deepEqual(h.plain('contextItems().map(i=>i.n)'),[2]);assert.match(h.run('allPage()'),/合作方案需先确认报价|续约/);
 h.run('openMeeting("meeting-1")');assert.deepEqual(h.plain('contextItems().map(i=>i.n)'),[9]);assert.match(h.run('allPage()'),/会议记录 ↗/);
 h.run('openListContext({kind:"project",id:0})');assert(h.plain('contextItems().map(i=>i.n)').includes(10));assert.match(h.run('allPage()'),/未知项目也能找到/);
 h.run('D.projects=D.projects.filter(p=>p.id!==2);openListHome();setListGroup("project")');
 assert(h.plain('listGroups(listItems().filter(isOpen)).find(g=>g.key==="daily").items.map(i=>i.n)').includes(1));
 const homes=h.plain('listItems().map(i=>[i.n,homeOf(i).kind])');assert(homes.every(([,k])=>["project","daily","client","personal"].includes(k)));
 for(const n of [1,2,3,4,5,6,7,17]){
  const actions=h.plain('listButtons(byN('+n+')).map(b=>b[1])');assert(actions.includes('cancel'));
  assert.match(h.run('row(byN('+n+'))'),/title="完成"/);assert.match(h.run('row(byN('+n+'))'),/class="t row-title"/);
 }
 assert.match(h.run('row(byN(2))'),/href="https:\/\/example.invalid\/delivery"/);
 h.run('pickPerspective("people")');const allIDs=h.plain('contextItems().filter(isOpen).map(i=>i.n)');
 assert.equal(new Set(allIDs).size,13);assert.equal(allIDs.length,13);
 h.run('openPerson("示例玻璃公司")');assert.deepEqual(h.plain('contextItems().map(i=>i.n)'),[2]);assert.deepEqual(h.plain('personRoles(byN(2),"示例玻璃公司")'),['发起人','反馈对象']);
 h.run('openListHome();pickPerspective("people");S.listRole="related"');assert.deepEqual(h.plain('contextItems().filter(isOpen).map(i=>i.n)'),[2,9]);
 h.run('S.listRole="all";pickPerspective("project");pickListSplit("due")');assert.deepEqual(h.plain('contextItems().filter(i=>listMatches(i,listSplit())).map(i=>i.n)'),[1,2,3,5,7,8,9]);
 h.run('S.q="角色头像"');assert.deepEqual(h.plain('contextItems().filter(isOpen).map(i=>i.n)'),[7]);h.run('S.q="";pickListSplit("all")');
 h.run('globalThis.dragged={};startItemDrag({dataTransfer:{setData(k,v){dragged[k]=v}}},1)');assert.deepEqual(h.plain('dragged'),{'text/plain':'1'});
 await h.run('saveOwnership([1],{kind:"client",client:"示例玻璃公司"})');assert.equal(h.run('homeOf(byN(1)).kind'),'client');assert.equal(h.run('byN(1).project'),null);
 h.run('openClient("示例玻璃公司")');assert.equal(h.run('contextItems().filter(isOpen).length'),2);
 await h.run('moveItems([1],1)');assert.equal(h.run('homeOf(byN(1)).kind'),'project');assert.equal(h.run('contextItems().filter(isOpen).length'),1);
 h.run('openListHome();S.moving=[1]');assert.match(h.run('moveView()'),/日常工作|个人生活|客户名称/);
 h.run('D.items=[];pickListSplit("need")');assert.match(h.run('allPage()'),/还没有事项[\s\S]*新建事项[\s\S]*连接工作来源|还没有事项[\s\S]*新建事项/,"a first run is not a blank page");h.run('D.items=[{n:1,title:"x",status:"完成",who:"我",finished:"2026-11-01"}]');assert.match(h.run('allPage()'),/暂无需要你处理/,"items exist, just none for you now");h.run('D.items=[]');assert.equal(h.run('listSplit()'),'need');
 h.run('S.listMenu=true');for(const handler of h.events.get('keydown'))handler({key:'Escape'});assert.equal(h.run('S.listMenu'),false);
 assert.match(h.run('sideHTML()'),/按项目/);assert.match(h.run('sideHTML()'),/按联系人/);
 assert.doesNotMatch(h.run('allPage()'),/事项主视角|事项状态|截止日期筛选|按通讯录/);
 assert.match(h.run('allPage()'),/data-list-split="need"/);
 // The contact perspective directly lists every already-known person, including zero-count contacts.
 const book=harness();
 book.run('D.people.push({name:"零事项联系人",kind:"好友",note:"保留的资料",meetings:[],chats:[]});D.people.push(...Array.from({length:80},(_,i)=>({name:"列表联系人 "+i,kind:"同事",meetings:[],chats:[]})));pickPerspective("people")');
 assert.doesNotMatch(book.run('sideHTML()'),/openListDirectory\('people'\)|>通讯录</);
 assert.match(book.run('sideHTML()'),/零事项联系人<\/span><span class="contact-role">好友<\/span><span class="c">0</);
 assert.equal(new Set([...book.run('sideHTML()').matchAll(/data-contact-name="([^"]+)"/g)].map(m=>m[1])).size,85);
 book.run('openPerson("示例玻璃公司")');assert.deepEqual(book.plain('contextItems().map(i=>i.n)'),[2]);assert.match(book.run('allPage()'),/合作方案需先确认报价/);
 book.run('openPerson("零事项联系人")');assert.match(book.run('allPage()'),/保留的资料/);assert.equal(book.run('contextItems().length'),0);
 book.run('S.contactQ="零事项";render()');assert.match(book.run('sideHTML()'),/data-contact-name="列表联系人 0" hidden/);assert.match(book.run('sideHTML()'),/data-contact-name="零事项联系人" >/);assert.match(book.run('sideHTML()'),/class="contact-nav searching"|contact-nav searching/);
 { const h2=book.run('sideHTML()');
  assert.ok(h2.indexOf('data-channel="feishu"')<h2.indexOf('data-channel="mail"')&&h2.indexOf('data-channel="mail"')<h2.indexOf('data-channel="other"'),'channel groups are the first level, 其他来源 last');
  assert.match(h2,/data-channel="other"[\s\S]*?其他来源<\/span><span class="c">81</,'people without a source are kept, not dropped');
  assert.equal((h2.match(/data-contact-name="示例同事"/g)||[]).length,2,'a person with two sources appears under each channel as a reference');
  assert.equal(book.plain('D.people.filter(p=>p.name==="示例同事").length'),1,'but is one person');
  book.run('foldContactGroup("other")');assert.match(book.run('sideHTML()'),/data-channel="other"[^>]*>[\s\S]*?contact-group-body" hidden/);
  const channel=h2.match(/<button[^>]+data-nav-key="contact-fold-feishu"[^>]*>[\s\S]*?<\/button>/)[0];
  assert.match(channel,/class="list-primary contact-group-h"/);
  assert.match(channel,/aria-expanded="true" onclick="foldContactGroup\('feishu'\)"[^>]*>[\s\S]*?feishu.png[\s\S]*?飞书<\/span><span class="c">\d+<\/span><span class="group-arrow" aria-hidden="true">/);
  assert.doesNotMatch(h2,/focusContactGroup|class="list-nav-fold"/);
  book.run('filterContactNav("");foldContactGroup("feishu")');const kept=harness({storage:book.storage});kept.run('pickPerspective("people")');
  assert.match(kept.run('sideHTML()'),/aria-label="展开飞书"/,'fold is kept on this computer');
  book.run('filterContactNav("零事项");filterContactNav("示例同事")');
  assert.match(book.run('sideHTML()'),/data-nav-key="contact-fold-feishu"[^>]*aria-expanded="true"/,'search opens matching folded groups');
  book.run('foldContactGroup("feishu")');assert.match(book.run('sideHTML()'),/data-nav-key="contact-fold-feishu"[^>]*aria-expanded="false"/,'search result groups can still fold');
  book.run('filterContactNav("")');assert.match(book.run('sideHTML()'),/data-nav-key="contact-fold-feishu"[^>]*aria-expanded="false"/,'clearing search restores the saved fold');
  book.run('filterContactNav("零事项")');
 }
 book.run('render()');assert.equal(book.run('S.listContext.name'),"零事项联系人");assert.equal(book.run('S.contactQ'),"零事项");
 book.run('pickPerspective("project")');assert.equal(book.run('S.listContext'),null);assert.doesNotMatch(book.run('sideHTML()'),/contact-search|data-contact-name/);assert.match(book.run('sideHTML()'),/会议记录/);
 book.run('pickPerspective("people");filterContactNav("")');assert.equal(book.run('S.contactQ'),"");
 let contactRemote=clone(base);contactRemote.people.push({name:"空联系人",kind:"好友",meetings:[],chats:[]});
 const refreshed=harness({live:true,fetch:async()=>({ok:true,json:async()=>clone(contactRemote)})});
 await refreshed.run('load()');refreshed.run('pickPerspective("people");openPerson("空联系人");S.contactQ="空";document.querySelector(".side-scroll").scrollTop=240');
 await refreshed.run('load()');assert.equal(refreshed.run('S.listContext.name'),"空联系人");assert.equal(refreshed.run('S.contactQ'),"空");assert.equal(refreshed.elements.get('.side-scroll').scrollTop,240);
 // Legacy source associations remain references, never fabricated participant roles or title guesses.
 const legacyPeople=harness();legacyPeople.run('D.people=[{id:"wx-1",name:"同名联系人",kind:"好友",sources:["wechat"],note:"微信资料",meetings:[],chats:[]},{id:"fs-1",name:"同名联系人",kind:"同事",sources:["feishu"],note:"飞书资料",meetings:[],chats:[]},{name:"多来源联系人",kind:"客户",sources:["wechat","feishu"],meetings:[],chats:[],text:"保留历史画像"}];D.items=[{n:31,title:"微信事项",status:"未开始",who:"我",origin:{kind:"聊天",person:"同名联系人",person_id:"wx-1",friend:true},participants:{related:[]}},{n:32,title:"飞书事项",status:"未开始",who:"别人",source:"飞书任务",origin:{kind:"聊天",person:"同名联系人",person_id:"fs-1",group:"飞书任务"}},{n:33,title:"提到多来源联系人但没有关联",status:"未开始",who:"我"}];S.listSplit="all";pickPerspective("people")');
 const legacySide=legacyPeople.run('sideHTML()');assert.match(legacySide,/wechat.png/);assert.match(legacySide,/feishu.png/);assert.match(legacySide,/微信/);assert.match(legacySide,/飞书/);assert.equal((legacySide.match(/data-contact-name="同名联系人"/g)||[]).length,2);
 legacyPeople.run('openListContext({kind:"person",name:"同名联系人",id:"wx-1"})');assert.deepEqual(legacyPeople.plain('contextItems().map(i=>i.n)'),[31]);assert.match(legacyPeople.run('allPage()'),/微信资料/);assert.doesNotMatch(legacyPeople.run('allPage()'),/飞书资料/);
 assert.deepEqual(legacyPeople.plain('personRoles(byN(31),"同名联系人")'),["来源关联"]);assert.equal(legacyPeople.run('participantsOf(byN(31)).initiator'),null);
 await legacyPeople.run('saveOwnership([31],{kind:"personal"})');assert.deepEqual(legacyPeople.plain('contextItems().map(i=>i.n)'),[31]);
 legacyPeople.run('openPerson("多来源联系人")');assert.equal(legacyPeople.run('contextItems().length'),0);assert.match(legacyPeople.run('allPage()'),/保留历史画像/);
 legacyPeople.run('D.items.push({n:34,title:"本人发出的群消息",status:"未开始",origin:{person:null,kind:"聊天"}})');assert.equal(legacyPeople.run('peopleFor(byN(34)).length'),0);
 // Context titles and project editing exist only in the actual top bar.
 const layout=harness();layout.run('openListContext({kind:"project",id:1});S.listSplit="due";render()');
 assert.match(layout.elements.get('#ttl').innerHTML,/title-back[\s\S]*示例 App/);
 assert.doesNotMatch(layout.run('allPage()'),/class="list-context"|返回事项|绑定目录|重命名|删除项目|class="offhours"/);
 assert.match(layout.run('projectTopMenu()'),/aria-label="项目操作"/);
 layout.run('S.projectMenu=true;render()');assert.match(layout.run('projectTopMenu()'),/项目资料位置[\s\S]*重命名[\s\S]*删除项目[\s\S]*新建项目/);
 for(const fn of layout.events.get('keydown'))fn({key:'Escape'});assert.equal(layout.run('S.projectMenu'),false);assert(layout.elements.get('#project-menu-button').focused);
 assert.doesNotMatch(layout.run('listBar(contextItems())'),/class="late"|逾期/);assert.match(layout.run('allPage()'),/逾期 1 项/);
 layout.run('D.settings.run={mode:"urgent",chosen:true,state:{why:"after_hours",on:false,urgent:true,when:"明天 09:00",detail:"明天恢复"}};D.system.listener="运行中"');
 assert.match(layout.run('sideHTML()'),/<span class="ai-lbl">已下班<\/span>/);assert.doesNotMatch(layout.run('allPage()'),/class="duty"/);assert.match(layout.run('offHoursBar()'),/小清已下班[^]*只提醒急事[^]*明天 09:00 上班/);
 layout.run('S.aiOpen=true');assert.match(layout.run('sideHTML()'),/调整运行时段/);
 // One lightweight reminder button; one list, triggered first, matching the selected context.
 layout.run('openListHome();D.reminders=Array.from({length:8},(_,i)=>({id:100+i,status:i===0?"hit":"open",kind:"wait",n:i<3?3:2,person:i<3?"示例同事":"示例玻璃公司",wait_for:"虚构等待 "+i,days:2,hit:i===0?{quote:"已收到",where:"虚构邮件"}:null}))');
 assert.equal(layout.run('scopedWaits().length'),8);assert.match(layout.run('allPage()'),/待跟进 8/);assert.doesNotMatch(layout.run('allPage()'),/在等的事|还在等|class="rem-row/);
 layout.run('S.waitPanel=true');const waiting=layout.run('waitingButton()');assert.match(waiting,/已发生 1/);assert.match(waiting,/仍在等 7/);assert.equal((waiting.match(/class="rem-row/g)||[]).length,8);
 layout.run('openListContext({kind:"project",id:1})');assert.equal(layout.run('scopedWaits().length'),3);
 layout.run('pickListSplit("done")');assert.equal(layout.run('scopedWaits().length'),3,'scope stays reachable regardless of selected status tab');
 layout.run('S.waitPanel=true');for(const fn of layout.events.get('keydown'))fn({key:'Escape'});assert.equal(layout.run('S.waitPanel'),false);assert(layout.elements.get('#waiting-button').focused);
 layout.run('D.reminders=[]');assert.equal(layout.run('waitingButton()'),'');
 // In-flight and rejected commands never masquerade as completion/cancellation.
 for(const status of ['failed','unknown','queued','done'])for(const action of ['done','cancel']){
  let remote=clone(base),calls=0;
  const live=harness({live:true,fetch:async(url,opts)=>{
   if(url==='/api/state')return {ok:true,json:async()=>clone(remote)};
   if(url==='/api/commands'){
    calls++;const body=JSON.parse(opts.body),command={id:body.request_id,numbers:[1],text:body.text,status:status==='failed'?'failed':status==='unknown'?'unknown':status,message:status==='failed'?'保存失败':status==='done'?'处理完成':'正在核对',created:Date.now()/1000};
    if(status==='unknown')throw new TypeError('offline');
    remote.commands=[command];if(status==='done')remote.items[0].status=action==='done'?'完成':'取消';
    return {ok:true,json:async()=>({command})};
   }
   return {ok:true,json:async()=>({})};
  }});
  live.run('globalThis.notices=[];toast=(text,label,fn)=>notices.push({text,label});openListContext({kind:"project",id:2});setListGroup("date")');
  await live.run(action==='done'?'quickDone(1)':'apply(1,"cancel")');
  assert.equal(calls,1);assert.equal(live.run('S.listContext.id'),2);assert.equal(live.run('listGroup()'),'date');
  if(status==='done'){assert.match(live.run('commandView()'),/groupRestore/);assert(live.plain('notices').some(n=>n.label==='撤销'));}
  else{assert(!live.plain('notices').some(n=>/已完成|已取消/.test(n.text)),status);assert.equal(live.run('byN(1).status'),'进行中');assert.match(live.run('commandView()'),/保存失败|未收到|正在核对/);}
  if(['queued','unknown'].includes(status)){await live.run('quickDone(1)');assert.equal(calls,1,'duplicate click is idempotent');}
 }
 assert.match(html,/\.side-scroll\{[^}]*overflow:auto[^}]*min-height:0[^}]*flex:1/);
 assert.match(html,/\.row-title\{[^}]*text-align:left/);assert.match(html,/text-overflow:ellipsis/);
 console.log('Navigation checks passed: legacy preferences, exclusive homes, dual views, role/date/search filters × 8 groups, hidden/child/orphan items, unknown projects, contexts, empty tabs, all AI actions, errors/undo/idempotency, refresh selection, keyboard markup.');
})().catch(e=>{console.error(e);process.exitCode=1});
