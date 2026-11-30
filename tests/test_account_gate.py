import tempfile,unittest,json,time,http.client,threading
from pathlib import Path
from unittest.mock import patch,Mock
from agent_matrix import account_gate as gate,cloudaccount as ca,itemstore,app,winclient
from agent_matrix.models import MatrixError,Config
class GateTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);winclient.ensure_config(self.root)
  gate._cache.clear()
  self.account={'server':'http://127.0.0.1:48020','user_id':'real-verified-test-user','access_token':'private-access','refresh_token':'private-refresh','access_until':time.time()+1000}
 def authenticate(self):
  ca._write(self.root,'account.json',self.account)
  p=patch.object(ca,'call',return_value={'id':self.account['user_id']});p.start();self.addCleanup(p.stop)
 def test_signed_out_no_business_or_old_onboarding(self):
  from agent_matrix.thread import set_setting
  set_setting(self.root,'onboarded',True)
  itemstore.create(self.root,{'标题':'must not leak'})
  d=app.build_state(self.root);self.assertFalse(d['gate']['allowed']);self.assertEqual(d['items'],[]);self.assertNotIn('must not leak',json.dumps(d))
 def test_valid_account_binds_only_empty_workspace(self):
  self.authenticate();self.assertTrue(gate.status(self.root)['allowed']);self.assertIsNotNone(gate.read_owner(self.root))
 def test_existing_data_needs_explicit_claim_and_backup(self):
  itemstore.create(self.root,{'标题':'keep this data'});self.authenticate()
  self.assertEqual(gate.status(self.root)['state'],'claim')
  with self.assertRaises(MatrixError):gate.claim(self.root,'yes')
  result=gate.claim(self.root,'确认这些本机资料属于当前账号')
  self.assertIn('备份',result['message']);self.assertTrue(gate.status(self.root)['allowed']);self.assertTrue(list((self.root/'backups').glob('*/items.db')))
  self.assertEqual(itemstore.rows(self.root)[0]['标题'],'keep this data')
 def test_cross_account_hidden_and_logout_preserves_data(self):
  self.authenticate();gate.bind(self.root,self.account);itemstore.create(self.root,{'标题':'first account only'})
  ca._write(self.root,'account.json',{**self.account,'user_id':'other'})
  with patch.object(ca,'call',return_value={'id':'other'}):
   d=app.build_state(self.root);self.assertEqual(d['gate']['state'],'different_account');self.assertEqual(d['items'],[])
  ca._signed_out(self.root);self.assertEqual(gate.status(self.root)['state'],'login');self.assertTrue(itemstore.rows(self.root))
 def test_timeout_keeps_credentials_and_only_signed_offline_entitlement_allows(self):
  self.authenticate();gate.bind(self.root,self.account)
  with patch.object(ca,'call',side_effect=ca.Unreachable()),patch.object(ca,'entitlement',return_value={'exp':time.time()+100}):
   self.assertTrue(gate.status(self.root)['allowed']);self.assertTrue(ca.account(self.root))
  gate._cache.clear()
  with patch.object(ca,'call',side_effect=ca.Unreachable()),patch.object(ca,'entitlement',return_value=None):
   self.assertEqual(gate.status(self.root)['state'],'offline');self.assertTrue(ca.account(self.root))
 def test_offline_reads_share_network_attempt_but_recheck_the_credential(self):
  self.authenticate();gate.bind(self.root,self.account)
  with patch.object(ca,"call",side_effect=ca.Unreachable()) as network, patch.object(ca,"entitlement",side_effect=[{"exp":1},None]):
   self.assertTrue(gate.status(self.root)["offline"])
   self.assertEqual(gate.status(self.root)["state"],"offline")
   network.assert_called_once()
 def test_confirmed_invalid_clears_session(self):
  self.authenticate()
  with patch.object(ca,'call',side_effect=ca.CloudError(401,'bad','invalid')):
   self.assertEqual(gate.status(self.root)['state'],'login');self.assertIsNone(ca.account(self.root))
 def test_business_api_and_document_protected(self):
  server=app.make_server(self.root,0);self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
  threading.Thread(target=server.serve_forever,daemon=True).start();port=server.server_port
  for method,path in [('POST','/api/commands'),('POST','/api/xiaobo'),('POST','/api/item/organization'),('GET','/doc/example/file'),('GET','/api/runlog')]:
   c=http.client.HTTPConnection('127.0.0.1',port);c.request(method,path,'{}',{'X-Xinxiang-Token':server.token,'Content-Type':'application/json'});r=c.getresponse();self.assertEqual(r.status,401,path);r.read();c.close()
 def test_background_no_new_work_signed_out(self):
  from agent_matrix import drive,workenv
  from agent_matrix.listen import Listener
  self.assertIsNone(drive.next_job(self.root,Config(),'test',builtin=True))
  self.assertEqual(workenv.kick(self.root,Config()),'login-required')
  listener=Listener(self.root/'config.yaml')
  with patch.object(listener,'locked') as operation:listener.timers();operation.assert_not_called()
