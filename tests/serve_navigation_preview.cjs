// Isolated browser acceptance: all API calls stay in this page and use fictional data.
// node tests/serve_navigation_preview.cjs [port]; no business database or external API access.
const http=require('node:http'),fs=require('node:fs'),path=require('node:path');
const root=path.resolve(__dirname,'../src/agent_matrix/app'),fixture=require('./fixtures/navigation.cjs');
const bootstrap=String.raw`
window.previewErrors=[];window.addEventListener("error",e=>window.previewErrors.push({message:e.message,line:e.lineno}));
window.addEventListener("unhandledrejection",e=>window.previewErrors.push({message:String(e.reason),stack:e.reason?.stack}));
window.NAV_PREVIEW=__FIXTURE__;
Object.assign(window.NAV_PREVIEW.settings,{onboarded:true,guide_version:7});
window.previewFailNext=false;
const previewClone=x=>JSON.parse(JSON.stringify(x));
window.fetch=async(url,options={})=>{
 const data=window.NAV_PREVIEW, body=options.body?JSON.parse(options.body):{};
 let result={};
 if(url==='/api/state') result=previewClone(data);
 else if(url==='/api/commands'){
  if(window.previewFailNext){Object.assign(window.NAV_PREVIEW.settings,{onboarded:true,guide_version:7});
window.previewFailNext=false;return {ok:false,status:400,json:async()=>({error:'模拟保存失败，请重试'})};}
  const old=data.commands.find(c=>c.id===body.request_id);if(old)return {ok:true,json:async()=>({command:previewClone(old)})};
  const n=body.n||Number(String(body.text).split(' ')[0]),it=data.items.find(i=>i.n===n),text=body.text||'';
  if(it){if(/ 不做$/.test(text))it.status='取消';else if(/ 完成$| 过$/.test(text)){it.status='完成';it.finished=data.today;}else if(/ 恢复$/.test(text)){it.status='待确认';it.finished=null;}else if(/ 我来$/.test(text)){it.who='我';it.status='未开始';}else if(/ AI做$/.test(text)){it.who='AI';it.status='未开始';}else {it.status='进行中';it.blocker=null;}}
  const command={id:body.request_id,numbers:[n],text,status:'done',message:'#'+n+' 已处理',created:Date.now()/1000,updated:Date.now()/1000};data.commands.push(command);result={command};
 }else if(url==='/api/plan'){
  const it=data.items.find(i=>i.rid===body.rid);if(it&&body.op==='approve')it.plan.state='ok';
 }else if(url==='/api/item/project'){
  data.items.filter(i=>body.numbers.includes(i.n)).forEach(i=>i.project=body.project);
 }else if(url==='/api/projects'){
  if(body.add){const id=Math.max(0,...data.projects.map(p=>p.id))+1;data.projects.push({id,name:body.add});result.id=id;}
  if(body.rename){const p=data.projects.find(p=>p.id===body.rename);if(p)p.name=body.name;}
  if(body.remove){data.projects=data.projects.filter(p=>p.id!==body.remove);data.items.filter(i=>i.project===body.remove).forEach(i=>i.project=null);}
  result.projects=data.projects;
 }else if(url==='/api/commands/dismiss'){data.commands=data.commands.filter(c=>c.id!==body.id);}
 else if(url==='/api/xiaobo'){result={messages:[],thinking:false,cid:1};}
 else if(url==='/api/read'){data.inbox.filter(m=>body.ids?.includes(m.id)).forEach(m=>m.read=true);}
 else if(!String(url).startsWith('/xiaobo/')) result={};
 return {ok:true,status:200,json:async()=>previewClone(result)};
};
`;
const server=http.createServer((req,res)=>{
 const route=new URL(req.url,'http://localhost').pathname;
 if(route==='/'){
  let html=fs.readFileSync(path.join(root,'xinxiang.html'),'utf8');
  html=html.replace('<script>','<script>'+bootstrap.replace('__FIXTURE__',JSON.stringify(fixture))+'</script><script>');
  html=html.replaceAll('__VERSION__','preview');
  html=html.replace('<title>超级清单</title>','<title>事项导航 · 虚构数据验收</title>');
  res.writeHead(200,{'Content-Type':'text/html; charset=utf-8','Cache-Control':'no-store'});return res.end(html);
 }
 const asset=route.match(/^\/ui\/preview\/([a-z]+\.(js|css))$/);
 if(asset){
  const file=path.join(root,'ui',asset[1]);
  if(fs.existsSync(file)){res.writeHead(200,{'Content-Type':asset[2]==='js'?'text/javascript':'text/css','Cache-Control':'no-store'});return res.end(fs.readFileSync(file));}
 }
 if(/^\/(xiaobo|brands)\/[a-zA-Z0-9_.-]+$/.test(route)){
  const file=path.join(root,route);if(fs.existsSync(file)){res.writeHead(200,{'Content-Type':route.endsWith('.svg')?'image/svg+xml':'image/png'});return res.end(fs.readFileSync(file));}
 }
 res.writeHead(404);res.end('Not found');
});
server.listen(Number(process.argv[2]||47892),'127.0.0.1',()=>console.log('Fictional navigation preview: http://127.0.0.1:'+server.address().port));
