import tempfile,unittest,json
from pathlib import Path
from unittest.mock import patch
from agent_matrix import projects,project_locations as loc,thread,xiaobo
from agent_matrix.models import MatrixError,Config
class Locations(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name).resolve();self.home=patch("pathlib.Path.home",return_value=self.root);self.home.start();self.addCleanup(self.home.stop);self.pid=projects.create(self.root,'示例产品')
 def folder(self,name,proof=False):
  p=self.root/name;p.mkdir()
  if proof:
   (p/'README.md').write_text('# 示例产品\n这是示例产品的正式工作资料目录，用于开发和需求管理。')
   (p/'package.json').write_text('{"name":"示例产品"}')
  own=thread.setting(self.root,'xiaobo_folders',[]) or [];thread.set_setting(self.root,'xiaobo_folders',[*own,str(p)])
  return p
 def test_unique_strong_matches_and_keeps_manual(self):
  folder=self.folder('not-same-name',True);r=loc.start(self.root,self.pid)
  self.assertEqual(r['state'],'linked');self.assertEqual(Path(r['folder']),folder)
  other=self.folder('other',True);self.assertEqual(loc.start(self.root,self.pid,retry=True)['folder'],str(folder))
 def test_same_folder_name_not_enough_and_none_retries(self):
  folder=self.folder('示例产品')
  self.assertFalse(loc.candidates(self.root,self.pid)[0]['strong'])
  with patch.object(loc.threading,'Thread') as worker:
   r=loc.start(self.root,self.pid);self.assertEqual(r['state'],'searching');worker.return_value.start.assert_called_once()
  r=loc.finish(self.root,self.pid,r['request_id'],[],'没有内容证据');self.assertEqual(r['state'],'not_found');self.assertFalse(projects.folder_of(self.root,self.pid))
  (folder/'README.md').write_text('示例产品的正式需求与实现文档。');(folder/'package.json').write_text('{"name":"示例产品"}')
  self.assertEqual(loc.start(self.root,self.pid,retry=True)['state'],'linked')
 def test_multiple_candidates_require_named_selection(self):
  one=self.folder('desktop',True);two=self.folder('mobile',True);r=loc.start(self.root,self.pid)
  self.assertEqual(r['state'],'choose');self.assertEqual(len(r['candidates']),2);self.assertFalse(projects.folder_of(self.root,self.pid))
  r=loc.choose(self.root,self.pid,r['candidates'][1]['id'],r['version']);self.assertEqual(r['state'],'linked');self.assertEqual(r['folder'],str(two))
 def test_unauthorized_and_symlink_evidence_not_read(self):
  allowed=self.folder('allowed');outside=self.root/'private';outside.mkdir();(outside/'README.md').write_text('示例产品的私有资料不得读取')
  (allowed/'README.md').symlink_to(outside/'README.md')
  candidates=loc.candidates(self.root,self.pid);self.assertEqual(len(candidates),1);self.assertEqual(candidates[0]['sources'],[])
  with self.assertRaises(MatrixError):projects.set_folder(self.root,self.pid,str(outside),expected_version=projects.folder_version(self.root,self.pid),authorized_roots=[str(allowed)])
 def test_project_rename_and_manual_edit_reject_stale_ai(self):
  p=self.folder('candidate')
  with patch.object(loc.threading,'Thread'):r=loc.start(self.root,self.pid)
  projects.rename(self.root,self.pid,'新名字')
  with self.assertRaises(MatrixError):loc.finish(self.root,self.pid,r['request_id'],[])
  projects.set_folder(self.root,self.pid,str(p));self.assertEqual(loc.status(self.root,self.pid)['folder'],str(p))
 def test_structured_ai_proof_is_verified_and_written(self):
  folder=self.folder('candidate');quote='示例产品的工作资料存放在这个仓库，包含需求说明、界面设计与开发代码。';(folder/'README.md').write_text(quote)
  with patch.object(loc.threading,'Thread'):r=loc.start(self.root,self.pid)
  candidate=loc.candidates(self.root,self.pid)[0]
  self.assertEqual(loc.finish(self.root,self.pid,r['request_id'],[candidate['id']],'',[{'id':candidate['id'],'file':'README.md','quote':quote}])['folder'],str(folder))
 def test_actual_existing_ai_execution_path_and_error(self):
  folder=self.folder('candidate');quote='示例产品的工作资料存放在这个仓库，包含需求说明、界面设计与开发代码。';(folder/'README.md').write_text(quote)
  with patch.object(loc.threading,'Thread'):state=loc.start(self.root,self.pid)
  candidates=loc.candidates(self.root,self.pid)
  class Runner:
   def __init__(self,cfg,work,**kw):self.work=work
   def run(self,prompt):
    assert '不得执行任何命令' in prompt
    (self.work/'.last.txt').write_text(json.dumps({'candidate_ids':[candidates[0]['id']],'evidence':[{'id':candidates[0]['id'],'file':'README.md','quote':quote}]}))
    self.returncode=0;self.timed_out=False;return self
  with patch('agent_matrix.account_gate.require'),patch('agent_matrix.config.load',return_value=Config()),patch('agent_matrix.engines.engine',return_value=Runner):loc._run(self.root,self.pid,state['request_id'],candidates,state['version'])
  self.assertEqual(loc.status(self.root,self.pid)['state'],'linked')
 def test_empty_index_does_not_scan(self):
  with patch('agent_matrix.discover.scan',side_effect=AssertionError('must not scan')):
   r=loc.start(self.root,self.pid)
  self.assertEqual(r['state'],'not_found');self.assertIn('授权',r['reason'])
