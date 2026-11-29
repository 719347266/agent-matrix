"""Fictional browser acceptance using the real organization SQLite repository. No production state."""
import json,subprocess,tempfile,time,sys
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from agent_matrix import organization,projects
from agent_matrix.models import MatrixError
ROOT=Path(__file__).resolve().parents[1]
DATA=Path(tempfile.mkdtemp(prefix='superlist-organization-'))
fixture=json.loads(subprocess.check_output(['node','-e','process.stdout.write(JSON.stringify(require("./tests/fixtures/navigation.cjs")))'],cwd=ROOT))
for p in fixture['projects']:projects.create(DATA,p['name'])
for i in fixture['items']:
 organization.edit(DATA,[i['rid']],ownership=i['ownership'],participants=i['participants'])
# Add misleading source evidence: it must never become private/customer ownership by itself.
fixture['items'].extend([{'n':21,'rid':'fake-21','title':'微信好友转来的工作事项','who':'我','status':'未开始','source':'聊天','origin':{'kind':'聊天','person':'微信好友','friend':True}}, {'n':22,'rid':'fake-22','title':'邮件沟通不等于客户事项','who':'我','status':'未开始','source':'邮件','origin':{'kind':'邮件','person':'邮件联系人','client':True}}])

def state():
 d=json.loads(json.dumps(fixture));d['projects']=projects.all(DATA)
 rows=[{'record_id':i['rid'],'标题':i['title'],'编号':i['n']} for i in d['items']]
 organization.decorate(DATA,rows,d['items'],d['projects'],projects.place(DATA,rows));return d
class Handler(BaseHTTPRequestHandler):
 def log_message(self,*args):pass
 def send(self,status,data,kind='application/json'):
  raw=data.encode() if isinstance(data,str) else json.dumps(data,ensure_ascii=False).encode();self.send_response(status);self.send_header('Content-Type',kind+'; charset=utf-8');self.send_header('Content-Length',str(len(raw)));self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(raw)
 def do_GET(self):
  if self.path=='/api/state':return self.send(200,state())
  if self.path=='/':
   html=(ROOT/'src/agent_matrix/app/xinxiang.html').read_text().replace('/*__DATA__*/null',json.dumps(state(),ensure_ascii=False)).replace('const LIVE = !D;','const LIVE = true;')
   html=html.replace('const setupProblems = () => setupChecks().filter(x=>x.need&&x.state!=="ok"&&!x.out);','const setupProblems=()=>[];').replace('fitWindow();\nif(LIVE){','S.ob=null;S.news=false;fitWindow();\nif(LIVE){')
   return self.send(200,html,'text/html')
  if self.path.startswith(('/xiaobo/','/brands/')):
   p=ROOT/'src/agent_matrix/app'/self.path.lstrip('/')
   if p.is_file():self.send_response(200);self.send_header('Content-Type','image/svg+xml' if p.suffix=='.svg' else 'image/png');self.end_headers();self.wfile.write(p.read_bytes());return
  self.send(404,{})
 def do_POST(self):
  body=json.loads(self.rfile.read(int(self.headers.get('Content-Length',0))) or '{}')
  try:
   if self.path=='/api/item/organization':
    ids={i['n']:i['rid'] for i in fixture['items']}
    if any(n not in ids for n in body['numbers']):raise MatrixError('事项不存在')
    result=organization.edit(DATA,[ids[n] for n in body['numbers']],ownership=body.get('ownership'),participants=body.get('participants'),revisions=body.get('revisions'),request_id=body.get('request_id'))
    return self.send(200,{'items':result})
   if self.path=='/api/projects':
    made=projects.create(DATA,body['add']) if body.get('add') else None
    if body.get('rename'):projects.rename(DATA,body['rename'],body['name'])
    if body.get('remove'):projects.remove(DATA,body['remove'])
    return self.send(200,{'id':made,'projects':projects.all(DATA)})
   if self.path=='/api/commands':
    text=body.get('text','');n=body.get('n') or int(text.split()[0]);item=next(i for i in fixture['items'] if i['n']==n)
    if text.endswith(' 不做'):item['status']='取消'
    elif text.endswith((' 完成',' 过')):item['status']='完成'
    elif text.endswith(' 恢复'):item['status']='待确认'
    c={'id':body['request_id'],'numbers':[n],'text':text,'status':'done','message':'#'+str(n)+' 已处理','created':time.time()}
    fixture['commands'].append(c);return self.send(200,{'command':c})
   if self.path=='/api/xiaobo':return self.send(200,{'messages':[],'cid':1,'thinking':False})
   self.send(200,{'ok':True})
  except (MatrixError,ValueError,KeyError) as e:self.send(400,{'error':str(e)})
print('Fictional organization preview http://127.0.0.1:47893/ (real SQLite ownership writes, isolated)',flush=True)
ThreadingHTTPServer(('127.0.0.1',47893),Handler).serve_forever()
