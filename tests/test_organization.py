import tempfile,unittest,json
from pathlib import Path
from unittest.mock import patch
from agent_matrix import organization as org,projects,itemstore,db
from agent_matrix.models import MatrixError

class OrganizationTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
  self.pid=projects.create(self.root,'项目A')
 def test_exclusive_projection_and_source_not_identity(self):
  ps=projects.all(self.root)
  rows=[{'record_id':'a','标题':'工作','执行方':'我'},{'record_id':'b','来源':'微信','好友':True},{'record_id':'c','来源':'邮件','客户邮箱':'test@example.com'},{'record_id':'d','归属类型':'个人生活'},{'record_id':'e','客户':'公司甲'}]
  self.assertEqual([org.resolve(r,projects=ps)['kind'] for r in rows],['daily','daily','daily','personal','client'])
  for r in rows:
   h=org.resolve(r,projects=ps);self.assertEqual(sum(h['kind']==k for k in org.KINDS),1)
 def test_owner_priority_reopen_ai_not_overwrite(self):
  org.edit(self.root,['r'],ownership={'kind':'client','client':'客户甲'},request_id='request-01')
  projects.ai_pick(self.root,'r',self.pid)
  projects.assign(self.root,['r'],self.pid,overwrite=False)
  self.assertEqual(org.stored(self.root)['r']['ownership']['kind'],'client')
  self.assertNotIn('r',projects.place(self.root,[{'record_id':'r','标题':'项目A'}]))
  self.assertIsNone(projects.project_for_item(self.root,'r'))
  projects.assign(self.root,['r'],self.pid)
  self.assertEqual(org.stored(self.root)['r']['ownership']['project_id'],self.pid)
  projects.assign(self.root,['r'],0);self.assertEqual(org.stored(self.root)['r']['ownership']['kind'],'daily')
 def test_transaction_conflict_idempotency_and_history(self):
  body={'ownership':{'kind':'personal'},'request_id':'same-request','revisions':{'a':0,'b':0}}
  first=org.edit(self.root,['a','b'],**body)
  self.assertEqual(org.edit(self.root,['a','b'],**body),first)
  with self.assertRaises(MatrixError):org.edit(self.root,['a'],ownership={'kind':'daily'},request_id='same-request')
  with self.assertRaises(MatrixError):org.edit(self.root,['c','a'],ownership={'kind':'daily'},revisions={'a':0})
  self.assertNotIn('c',org.stored(self.root))
  conn=db.open(self.root,'xinxiang')
  self.assertEqual(conn.execute('SELECT count(*) FROM organization_history').fetchone()[0],2);conn.close()
 def test_unknown_project_and_legacy_projection_non_destructive(self):
  conn=db.open(self.root,'xinxiang')
  with conn:conn.execute('INSERT INTO item_projects VALUES(?,?,?)',('legacy',999,'old'))
  conn.close();before=org.stored(self.root)
  home=org.resolve({'record_id':'legacy'},chosen=projects.chosen(self.root),projects=projects.all(self.root))
  self.assertEqual(home['kind'],'daily');self.assertEqual(home['missing_project'],999)
  self.assertEqual(org.stored(self.root),before)
  projects.assign(self.root,['r'],self.pid);projects.remove(self.root,self.pid)
  self.assertEqual(org.resolve({'record_id':'r'},org.stored(self.root)['r'],projects=projects.all(self.root))['kind'],'daily')
  self.assertEqual(org.stored(self.root)['r']['ownership']['project_id'],self.pid)
 def test_roles_not_sender_and_multivalue_roundtrip(self):
  row={'record_id':'r','原话引用':'[私聊 2026-11-29 10:00 张三] 同事让我转告','负责人':[{'name':'李四'}],'来源':'聊天'}
  self.assertEqual(org.legacy_people(row),{'initiator':None,'executor':'李四','feedback':None,'related':[]})
  roles={'initiator':None,'executor':'王五','feedback':'客户甲','related':['甲','乙','甲']}
  org.edit(self.root,['r'],participants=roles,request_id='roles-01')
  record=org.stored(self.root)['r'];self.assertEqual(record['participants']['related'],['甲','乙'])
  items=[{'rid':'r','n':1,'origin':{'person':'张三'}}]
  org.decorate(self.root,[row],items,projects.all(self.root),{})
  self.assertIsNone(items[0]['participants']['initiator']);self.assertEqual(items[0]['association_evidence']['source_person'],'张三')
  self.assertEqual(items[0]['participants']['executor'],'王五')
 def test_invalid_home_never_partially_writes(self):
  for h in ({'kind':'project','project_id':999},{'kind':'client','client':''},{'kind':'unknown'}):
   with self.assertRaises(MatrixError):org.edit(self.root,['r'],ownership=h)
  self.assertEqual(org.stored(self.root),{})
 def test_real_local_item_update_does_not_overwrite_manual_home(self):
  rid=itemstore.create(self.root,{'标题':'新工作','执行方':'我'})
  org.edit(self.root,[rid],ownership={'kind':'personal'},participants={'executor':'本人'})
  itemstore.update(self.root,rid,{'标题':'项目A 新提取标题','归属类型':'工作'})
  rows=itemstore.rows(self.root);items=[{'rid':rid,'n':1,'origin':{}}]
  org.decorate(self.root,rows,items,projects.all(self.root),projects.place(self.root,rows))
  self.assertEqual(items[0]['ownership']['kind'],'personal')
 def test_api_batch_unknown_item_rejected_whole(self):
  from agent_matrix.app import organization_action
  with patch('agent_matrix.snapshot._snapshot',return_value={'rows':[{'record_id':'r','编号':'1'}]}):
   with self.assertRaises(MatrixError):organization_action(self.root,{'numbers':[1,9],'ownership':{'kind':'daily'}})
  self.assertEqual(org.stored(self.root),{})
