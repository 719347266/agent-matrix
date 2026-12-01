"""Desktop Apple bridge contract, with fictional HTTP and isolated state."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from agent_matrix import cloudaccount as ca
from agent_matrix.models import Config

class AppleDesktopTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.config=Config()
        self.servers=patch.object(ca,'servers',return_value={'cn':'https://cn.example.invalid','global':'https://global.example.invalid'});self.servers.start();self.addCleanup(self.servers.stop)
    def test_server_methods_not_region_hardcoded(self):
        with patch.object(ca,'_http',return_value={'methods':[{'provider':'apple','configured':True,'native':True,'browser':False,'client_ids':['com.agent-matrix.monitor']},{'provider':'email','configured':True},{'provider':'carrier','configured':True}]}):
            methods=ca.methods(self.root,self.config,'cn')
        self.assertEqual([m['provider'] for m in methods],['apple','email'])
        self.assertTrue(methods[0]['native'])
    def test_native_proof_stays_local_and_region_pinned(self):
        calls=[]
        def http(server,method,path,body=None,*args):
            calls.append((server,path,body))
            if path.endswith('/methods'):return {'methods':[{'provider':'apple','configured':True,'native':True,'browser':False,'client_ids':['com.agent-matrix.monitor']}]}
            if path.endswith('/start'):return {'state':'s'*40,'nonce':'n'*40,'flow_token':'p'*64,'mode':'native','client_id':'com.agent-matrix.monitor'}
            if path.endswith('/complete'):return {'user_id':'fake-user','access_token':'fake-access','refresh_token':'fake-refresh'}
            return {}
        with patch.object(ca,'_http',side_effect=http),patch.object(ca,'_finish_login',return_value=False) as finish:
            flow=ca.start_apple_native(self.root,self.config,'cn','com.agent-matrix.monitor')
            self.assertNotIn('flow_token',flow)
            self.assertEqual(ca.pending(self.root)['flow_token'],'p'*64)
            with self.assertRaises(ca.CloudError):ca.complete_apple_native(self.root,'wrong','token','code')
            self.assertEqual(ca.complete_apple_native(self.root,flow['state'],'fake-apple-token','fake-code'),{'state':'done','switch':False})
            self.assertIsNone(ca.pending(self.root));self.assertEqual(finish.call_args.args[1]['region'],'cn')
        self.assertTrue(all(server=='https://cn.example.invalid' for server,_,_ in calls))
        complete=[body for _,path,body in calls if path.endswith('/complete')][0]
        self.assertEqual(complete['flow_token'],'p'*64)
    def test_missing_native_config_and_browser_route_fail_closed(self):
        with patch.object(ca,'methods',return_value=[{'provider':'apple','configured':True,'native':True,'browser':False,'client_ids':['some-other-app']}]):
            with self.assertRaises(ca.CloudError):ca.start_apple_native(self.root,self.config,'cn','com.agent-matrix.monitor')
            with self.assertRaises(ca.CloudError):ca.start_login(self.root,self.config,'cn','apple')
        self.assertIsNone(ca.pending(self.root))
    def test_cancel_proves_origin_flow_and_removes_local_secret(self):
        import time
        ca._write(self.root,'pending.json',{'server':'https://cn.example.invalid','provider':'apple','state':'s'*40,'flow_token':'p'*64,'until':time.time()+100})
        with patch.object(ca,'_http',return_value={}) as http:ca.cancel_login(self.root)
        self.assertEqual(http.call_args.args[2],'/v1/auth/apple/cancel');self.assertIsNone(ca.pending(self.root))
