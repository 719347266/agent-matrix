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
 assert.equal(h.run('listSplit()'),'need');assert.equal(h.run('listGroup()'),'action');assert.equal(h.run('S.listContext'),undefined);
 assert.deepEqual(h.plain('LIST_SPLITS.map(([k])=>[k,listItems().filter(i=>listMatches(i,k)).length])'),[['need',6],['due',7],['ai',3],['all',13],['done',2]]);
 assert.deepEqual(h.plain('listItems().map(i=>i.n)'),[1,2,3,4,5,6,7,8,9,10,13,14,15,16,17]);
 for(const [key] of h.plain('LIST_SPLITS')){
  h.run('pickListSplit('+JSON.stringify(key)+')');
  for(const [g] of h.plain('LIST_GROUPS')){
   h.run('setListGroup('+JSON.stringify(g)+')');
   assert.deepEqual(h.plain('listGroups(contextItems().filter(i=>listMatches(i,listSplit()))).flatMap(g=>g.items.map(i=>i.n)).sort((a,b)=>a-b)'),h.plain('contextItems().filter(i=>listMatches(i,listSplit())).map(i=>i.n).sort((a,b)=>a-b)'),key+' / '+g+' partitions once');
  }
 }
 h.run('pickListSplit("need");setListGroup("source");pickListSplit("all");setListGroup("project");pickListSplit("need")');assert.equal(h.run('listGroup()'),'source');
 const reload=harness({storage:legacy});assert.equal(reload.run('listSplit()'),'need');assert.equal(reload.run('listGroup()'),'source');
 h.run('S.space="personal";S.who="旧联系人";S.ent="m:旧会议";openListContext({kind:"project",id:1})');
 assert.equal(h.run('listSplit()'),'all');assert.equal(h.run('S.who'),null);assert.equal(h.run('S.ent'),null);
 assert.deepEqual(h.plain('contextItems().filter(isOpen).map(i=>i.n)'),[3,7,8,17]);
 assert.match(h.run('sideHTML()'),/示例 App<\/span><span class="c">4</);
 h.run('openPerson("示例玻璃公司")');assert.equal(h.run('S.proj'),'all');assert.deepEqual(h.plain('contextItems().map(i=>i.n)'),[2]);assert.match(h.run('allPage()'),/合作方案需先确认报价|续约/);
 h.run('openMeeting("meeting-1")');assert.equal(h.run('S.who'),null);assert.deepEqual(h.plain('contextItems().map(i=>i.n)'),[9]);assert.match(h.run('allPage()'),/会议记录 ↗/);
 h.run('openListContext({kind:"project",id:0})');assert(h.plain('contextItems().map(i=>i.n)').includes(10));assert.match(h.run('allPage()'),/未知项目也能找到/);
 h.run('D.projects=D.projects.filter(p=>p.id!==2);openListHome();pickListSplit("all");setListGroup("project")');
 assert(h.plain('listGroups(listItems().filter(isOpen)).find(g=>g.key==="loose").items.map(i=>i.n)').includes(1));
 for(const n of [1,2,3,4,5,6,7,17]){
  const actions=h.plain('listButtons(byN('+n+')).map(b=>b[1])');assert(!actions.includes('done'));assert(actions.includes('cancel'));
  assert.match(h.run('row(byN('+n+'))'),/class="t row-title"/);
 }
 assert.match(h.run('row(byN(2))'),/href="https:\/\/example.invalid\/delivery"/);
 h.run('globalThis.keys=[{dataset:{listSplit:"need"}},{dataset:{listSplit:"due"}},{dataset:{listSplit:"all"}}];document.querySelectorAll=s=>s==="[data-list-split]"?keys:[];globalThis.prevented=false;listSplitKey({key:"ArrowRight",preventDefault(){prevented=true}},keys[0])');
 assert.equal(h.run('listSplit()'),'due');assert.equal(h.run('prevented'),true);
 h.run('listSplitKey({key:"End",preventDefault(){}},keys[0])');assert.equal(h.run('listSplit()'),'all');
 h.run('document.querySelectorAll=()=>[];globalThis.dragged={};startItemDrag({dataTransfer:{setData(k,v){dragged[k]=v}}},1)');
 assert.deepEqual(h.plain('dragged'),{'text/plain':'1'});assert.match(h.run('listDrop(2)'),/moveItems\(\[n\],2\)/);
 h.run('openListHome();pickListSplit("all");S.picking=true;togglePick(1);S.moving=[...S.pick]');assert.match(h.run('moveView()'),/moveItems\(\[1\],0\)/);
 h.run('pickListSplit("done");S.picking=true;togglePick(13)');assert.match(h.run('allPage()'),/恢复事项/);assert.doesNotMatch(h.run('allPage()').split('class="batch"')[1],/groupDo/);
 h.run('D.items=[];pickListSplit("due")');assert.match(h.run('allPage()'),/data-list-split="due"/);assert.match(h.run('allPage()'),/当前分栏暂无事项/);
 assert.doesNotMatch(h.run('allPage()'),/data-list-split="ai"/);h.run('listPrefs().hideEmpty=false');assert.match(h.run('allPage()'),/data-list-split="ai"/);
 h.run('S.listMenu=true');for(const handler of h.events.get('keydown'))handler({key:'Escape'});assert.equal(h.run('S.listMenu'),false);assert(h.elements.get('#list-display').focused);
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
 console.log('Navigation checks passed: legacy preferences, 5 tab counts × 8 groups, hidden/child/orphan items, unknown projects, contexts, empty tabs, all AI actions, errors/undo/idempotency, refresh selection, keyboard markup.');
})().catch(e=>{console.error(e);process.exitCode=1});
