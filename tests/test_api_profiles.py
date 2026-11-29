import json
import io
import tempfile
import sys
import threading
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agent_matrix import api_profiles as profiles, api_chat_bridge as bridge, thread
from agent_matrix.config import load, save
from agent_matrix.engines import ApiRun, item_engine
from agent_matrix.models import Config, MatrixError


class Provider(BaseHTTPRequestHandler):
    calls = []

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.calls.append((self.path, {}, dict(self.headers)))
        if self.headers.get('Authorization') != 'Bearer fake-good-key':
            self.send_error(401)
        elif self.path in ('/v1/models', '/anthropic/v1/models'):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"data":[{"id":"fictional-model"}]}')
        else:
            self.send_error(404)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.calls.append((self.path, body, dict(self.headers)))
        model = body['model']
        if self.headers.get('Authorization') != 'Bearer fake-good-key':
            code, data = 401, {'error': {'message': 'invalid API key: ' + self.headers.get('Authorization', '')}}
        elif model == 'unavailable':
            code, data = 400, {'error': {'message': 'model not supported fake-good-key'}}
        elif model == 'empty':
            code, data = 200, {'ok': True}
        elif model == 'quota':
            code, data = 429, {'error': {'message': 'insufficient quota fake-good-key'}}
        elif self.path.endswith('messages'):
            code, data = 200, {'type': 'message', 'content': [{'type': 'text', 'text': 'OK'}]}
        elif self.path.endswith('responses'):
            code, data = 200, {'status': 'completed', 'output': [{'type': 'message'}]}
        elif body.get('tools'):
            code, data = 200, {'id': 'reply-1', 'choices': [{'finish_reason': 'tool_calls', 'message': {'content': None,
                'tool_calls': [{'id': 'tool-1', 'function': {'name': 'Read', 'arguments': '{"path":"fictional.txt"}'}}]}}]}
        else:
            code, data = 200, {'choices': [{'message': {'content': 'OK'}, 'finish_reason': 'stop'}]}
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())


class ProfileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), Provider)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = 'http://127.0.0.1:' + str(cls.server.server_port)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / 'state').mkdir()
        save(self.root / 'config.yaml', Config())

    def add(self, **kwargs):
        return profiles.save_profile(self.root, {'provider': 'custom', 'plan': 'custom', 'format': 'chat',
            'base_url': self.base + '/v1', 'key': 'fake-good-key', 'model': 'fictional', **kwargs})

    def post(self, path, body):
        from agent_matrix.app import Handler
        handler = Handler.__new__(Handler)
        raw = json.dumps(body).encode()
        handler.server = SimpleNamespace(root=self.root)
        handler.path, handler.headers, handler.rfile = path, {'Content-Length': str(len(raw))}, io.BytesIO(raw)
        handler._authorized = lambda: True
        handler._send = lambda status, data: (status, data)
        return handler.do_POST()

    def test_gemini_key_becomes_one_editable_local_account(self):
        save(self.root / 'config.yaml', Config(worker_gemini_api_key='fictional-gemini', worker_gemini_model='gemini-fictional'))
        for _ in range(2):
            profiles.migrate_gemini(self.root)
        cfg = load(self.root / 'config.yaml')
        self.assertEqual(list(cfg.worker_api_profiles), ['gemini-legacy'])
        entry = cfg.worker_api_profiles['gemini-legacy']
        self.assertEqual((entry['format'], entry['model'], entry['key']), ('chat','gemini-fictional','fictional-gemini'))
        self.assertNotIn('fictional-gemini', str(profiles.view(self.root, cfg)))
        profiles.remove(self.root, 'gemini-legacy')
        profiles.migrate_gemini(self.root)
        self.assertFalse(load(self.root / 'config.yaml').worker_api_profiles)

    def test_http_save_test_and_default_use_the_same_profile(self):
        status, body = self.post('/api/providers', {'action': 'save', 'provider': 'custom', 'plan': 'custom',
            'format': 'chat', 'base_url': self.base + '/v1', 'key': 'fake-good-key', 'model': 'fictional'})
        self.assertEqual(status, 200)
        self.assertNotIn('fake-good-key', json.dumps(body))
        pid = body['id']
        self.assertTrue(self.post('/api/providers', {'action': 'test', 'id': pid})[1]['result']['ok'])
        self.assertEqual(self.post('/api/providers', {'action': 'default', 'id': pid})[0], 200)
        self.assertEqual(load(self.root / 'config.yaml').worker_api_profile, pid)

    def test_model_discovery_validates_unsaved_drafts_without_replacing_an_account(self):
        for fmt, base, endpoint in [('chat', '/v1', '/v1/models'), ('openai', '/v1', '/v1/models'),
                                    ('anthropic', '/anthropic', '/anthropic/v1/models')]:
            body = {'action': 'models', 'provider': 'custom', 'plan': 'custom', 'format': fmt,
                    'base_url': self.base + base, 'key': 'fake-good-key'}
            status, result = self.post('/api/providers', body)
            self.assertEqual((status, result['models']), (200, ['fictional-model']))
            self.assertEqual(Provider.calls[-1][0], endpoint)
            if fmt == 'anthropic':
                headers = {k.lower(): v for k, v in Provider.calls[-1][2].items()}
                self.assertEqual(headers['x-api-key'], 'fake-good-key')
                self.assertIn('anthropic-version', headers)
        self.assertFalse(load(self.root / 'config.yaml').worker_api_profiles)
        self.assertIn('Key 不对', self.post('/api/providers', {**body, 'key': 'fake-invalid'})[1]['error'])
        self.assertIn('模型列表', self.post('/api/providers', {**body, 'base_url': self.base + '/missing'})[1]['error'])
        pid = self.add()
        self.assertEqual(self.post('/api/providers', {**body, 'id': pid, 'key': ''})[0], 400)

    def test_test_save_only_persists_successful_connections(self):
        draft = {'action': 'test_save', 'provider': 'custom', 'plan': 'custom', 'format': 'chat',
                 'base_url': self.base + '/v1', 'model': 'fictional', 'key': 'wrong-fictional-key'}
        status, body = self.post('/api/providers', draft)
        self.assertEqual(status, 400)
        self.assertIn('Key 不对', body['reply'])
        self.assertNotIn(draft['key'], str(body))
        self.assertFalse(load(self.root / 'config.yaml').worker_api_profiles)
        status, data = self.post('/api/providers', {**draft, 'key': 'fake-good-key'})
        self.assertEqual(status, 200)
        pid = data['id']
        profiles.set_default(self.root, pid)
        self.assertEqual(self.post('/api/providers', {**draft, 'id': pid})[0], 400)
        cfg = load(self.root / 'config.yaml')
        self.assertEqual(cfg.worker_api_key, 'fake-good-key')
        self.assertTrue(profiles.view(self.root, cfg)['profiles'][0]['test']['ok'])

    def test_http_item_selection_pins_a_profile_and_follow_default_clears_it(self):
        pid = self.add()
        snapshot = {'rows': [{'编号': 1, 'record_id': 'fictional-item', '标题': '虚构测试'}]}
        with patch('agent_matrix.snapshot._snapshot', return_value=snapshot), patch('agent_matrix.drive.hand_over', return_value={'ok': True}):
            self.assertEqual(self.post('/api/item/ai', {'n': 1, 'to': 'provider:' + pid})[0], 200)
            self.assertEqual(thread.setting(self.root, 'provider:for', {})['fictional-item'], pid)
            self.assertEqual(thread.setting(self.root, 'ai:for', {})['fictional-item'], 'api')
            self.assertEqual(self.post('/api/item/ai', {'n': 1, 'to': ''})[0], 200)
            self.assertNotIn('fictional-item', thread.setting(self.root, 'provider:for', {}))

    def test_role_choices_use_separate_tested_accounts_and_preserve_unavailable_choices(self):
        from agent_matrix.engines import engine
        work, sort = self.add(name='任务账号'), self.add(name='对话账号')
        self.assertEqual(self.post('/api/settings', {'engine_sort': 'api:' + sort})[0], 400)
        for pid in (work, sort):
            self.assertTrue(profiles.test_profile(self.root, pid)['ok'])
        for key, pid in [('engine', work), ('engine_sort', sort), ('engine_fallback', work)]:
            self.assertEqual(self.post('/api/settings', {key: 'api:' + pid})[0], 200)
        self.assertEqual(engine(self.root).PROFILE_ID, work)
        self.assertEqual(engine(self.root, 'sort').PROFILE_ID, sort)
        self.assertEqual(item_engine(self.root, 'fictional').PROFILE_ID, work)
        with self.assertRaises(ValueError):
            profiles.remove(self.root, sort)
        self.post('/api/settings', {'engine': 'cindy'})
        self.assertEqual(engine(self.root).PROFILE_ID, work)
        self.add(id=sort,key='rotated')
        self.assertEqual(engine(self.root, 'sort').PROFILE_ID, sort)
        profiles.set_default(self.root, work)
        self.assertFalse(thread.setting(self.root, 'engine_sort_profile', ''))
        self.assertEqual(thread.setting(self.root, 'engine_sort', ''), 'api')

    def test_profiles_are_independent_and_never_expose_the_key(self):
        first, second = self.add(name='第一家'), self.add(name='第二家', key='fake-second-key')
        cfg = load(self.root / 'config.yaml')
        public = profiles.view(self.root, cfg)
        self.assertEqual(len(public['profiles']), 2)
        self.assertNotIn('fake-good-key', json.dumps(public))
        self.assertNotIn('fake-second-key', json.dumps(public))
        self.assertEqual(public['profiles'][0]['key_last4'], '-key')
        with self.assertRaisesRegex(ValueError, '先测试'):
            profiles.set_default(self.root, first)
        self.assertTrue(profiles.test_profile(self.root, first)['ok'])
        profiles.set_default(self.root, first)
        cfg = load(self.root / 'config.yaml')
        self.assertEqual(cfg.worker_api_key, 'fake-good-key')
        self.assertEqual(cfg.worker_api_profile, first)
        self.assertEqual(thread.setting(self.root, 'engine', None), 'api')
        self.assertEqual(profiles.profile_config(cfg, second).worker_api_key, 'fake-second-key')

    def test_rotation_invalidates_test_and_default_changes_are_local(self):
        pid = self.add()
        profiles.test_profile(self.root, pid)
        profiles.set_default(self.root, pid)
        self.add(id=pid, key='rotated-secret')
        cfg = load(self.root / 'config.yaml')
        self.assertEqual(cfg.worker_api_key, 'rotated-secret')
        self.assertFalse(profiles.view(self.root, cfg)['profiles'][0]['test'])
        self.assertIsNone(thread.setting(self.root, 'engine_test:api', None))

    def test_plan_switch_requires_its_own_key(self):
        pid = self.add()
        with self.assertRaisesRegex(ValueError, '当前套餐'):
            profiles.save_profile(self.root, {'id': pid, 'provider': 'kimi', 'plan': 'coding'})

    def test_legacy_key_is_preserved_on_first_add(self):
        save(self.root / 'config.yaml', Config(worker_api_key='old-secret', worker_api_provider='deepseek'))
        self.add()
        cfg = load(self.root / 'config.yaml')
        self.assertEqual(cfg.worker_api_profiles['legacy']['key'], 'old-secret')
        self.assertEqual(cfg.worker_api_key, 'old-secret')

    def test_all_protocols_make_a_real_request_and_classify_errors(self):
        for fmt in ('anthropic', 'openai', 'chat'):
            pid = self.add(format=fmt)
            cfg = profiles.profile_config(load(self.root / 'config.yaml'), pid)
            self.assertTrue(profiles.probe(cfg)['ok'], fmt)
            for key, model, kind in [('bad-secret', 'fictional', 'key'), ('fake-good-key', 'unavailable', 'model'),
                                     ('fake-good-key', 'quota', 'quota')]:
                result = profiles.probe(cfg.model_copy(update={'worker_api_key': key, 'worker_api_model': model}))
                self.assertFalse(result['ok'])
                self.assertEqual(result['kind'], kind)
                self.assertNotIn(key, json.dumps(result))
            self.assertFalse(profiles.probe(cfg.model_copy(update={'worker_api_model': 'empty'}))['ok'])
        for _, body, _ in Provider.calls[-10:]:
            self.assertNotIn('用户', json.dumps(body))

    def test_item_profile_and_session_are_isolated(self):
        one, two = self.add(), self.add(key='second-key')
        cfg = load(self.root / 'config.yaml')
        thread.set_setting(self.root, 'provider:for', {'item-1': two})
        thread.set_setting(self.root, 'ai:for', {'item-1': 'api'})
        run = item_engine(self.root, 'item-1')(cfg, self.root)
        self.assertEqual(run.config.worker_api_key, 'second-key')
        previous = ApiRun(profiles.profile_config(cfg, one), self.root, thread='old-session')
        self.assertIsNone(previous.thread)
        (self.root / ApiRun.THREAD_FILE).write_text('old-session')
        self.assertIsNone(ApiRun(profiles.profile_config(cfg, two), self.root, thread='old-session').thread)
        self.assertFalse((self.root / ApiRun.THREAD_FILE).exists())
        with self.assertRaises(ValueError):
            profiles.remove(self.root, two)
        profiles.remove(self.root, one)
        with self.assertRaises(MatrixError):
            profiles.profile_config(load(self.root / 'config.yaml'), one)

    def test_bridge_preserves_tool_calls_results_and_stream_events(self):
        pid = self.add()
        cfg = profiles.profile_config(load(self.root / 'config.yaml'), pid)
        data = {'messages': [{'role': 'user', 'content': 'Read fictional.txt'}], 'max_tokens': 100,
                'tools': [{'name': 'Read', 'input_schema': {'type': 'object'}}], 'stream': True}
        with bridge.serve(cfg) as (base, token):
            req = urllib.request.Request(base + '/v1/messages', data=json.dumps(data).encode(), headers={'Authorization': 'Bearer ' + token})
            with urllib.request.urlopen(req) as response:
                output = response.read().decode()
            self.assertIn('input_json_delta', output)
            self.assertIn('message_stop', output)
            self.assertNotIn('fake-good-key', output)
            self.assertEqual(Provider.calls[-1][0], '/v1/chat/completions')
            with self.assertRaises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(urllib.request.Request(base + '/v1/messages', data=b'{}'))
            self.assertEqual(error.exception.code, 401)
            error.exception.close()
        translated = bridge.to_chat({'messages': [{'role': 'assistant', 'content': [{'type': 'tool_use', 'id': 'a', 'name': 'Read', 'input': {'x': 1}}]},
            {'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': 'a', 'content': 'fictional result'}]}]}, 'fictional')
        self.assertEqual(translated['messages'][1], {'role': 'tool', 'tool_call_id': 'a', 'content': 'fictional result'})

    def test_credentials_never_go_on_command_line_and_inherited_login_is_removed(self):
        cfg = Config(worker_api_provider='kimi', worker_api_base_url='https://api.kimi.com/coding', worker_api_model='kimi-for-coding', worker_api_key='secret-key')
        with patch('agent_matrix.engines.claude_binary', return_value='/fake/claude'):
            run = ApiRun(cfg, self.root)
            self.assertNotIn('secret-key', ' '.join(run.argv()))
            env = run.env()
            self.assertEqual(env['ANTHROPIC_API_KEY'], 'secret-key')
            self.assertNotIn('CLAUDE_CODE_OAUTH_TOKEN', env)
        self.assertNotIn('secret-key', profiles.redact('error secret-key', cfg))
        self.assertIsNone(profiles.NoRedirect().redirect_request(None, None, 302, '', {}, 'https://other.example'))

    def test_credentials_cannot_be_embedded_in_urls(self):
        for base in ['https://user:secret@example.com', 'https://example.com?key=secret', 'https://{WorkspaceId}.example.com', 'http://remote.example']:
            with self.assertRaises(ValueError):
                self.add(base_url=base)

    def test_cli_output_is_scrubbed_before_events_logs_and_result_file(self):
        cfg = Config(worker_api_key='fake-private-secret')
        script = "import os,pathlib; k=os.environ['ANTHROPIC_AUTH_TOKEN']; print('error '+k); pathlib.Path('.last.txt').write_text(k)"
        with patch.object(ApiRun, 'argv', return_value=[sys.executable, '-c', script]):
            run = ApiRun(cfg, self.root).run('fictional probe')
        self.assertNotIn('fake-private-secret', str(run.tail))
        self.assertNotIn('fake-private-secret', (self.root / '.last.txt').read_text())

    def test_an_item_supplier_failure_does_not_block_the_default_supplier(self):
        from agent_matrix import worker, aistatus
        pid = self.add()
        thread.set_setting(self.root, 'provider:for', {'item-1': pid})
        thread.set_setting(self.root, 'ai:for', {'item-1': 'api'})
        Run = item_engine(self.root, 'item-1')
        failed = SimpleNamespace(returncode=1, error='401 Unauthorized', messages=0, tail=['401 Unauthorized'])
        with self.assertRaises(MatrixError):
            worker._check_ai(self.root, Run, failed)
        self.assertIsNone(aistatus.down(self.root, 'api'))
        self.assertIsNotNone(aistatus.down(self.root, 'api:' + pid))
        self.assertTrue(profiles.test_profile(self.root, pid)['ok'])
        self.assertIsNone(aistatus.down(self.root, 'api:' + pid))


if __name__ == '__main__':
    unittest.main()


class ProbeBodyStatusTests(unittest.TestCase):
    """Some providers answer HTTP 200 with the real status in the body (智谱), or 400 for a bad key (Google)."""

    def test_a_bad_key_is_said_as_a_bad_key(self):
        from unittest.mock import patch
        from agent_matrix import api_profiles
        from agent_matrix.models import Config
        cfg = Config(worker_api_key="sk-fake", worker_api_base_url="https://open.bigmodel.cn/api/v1",
                     worker_api_model="glm-5.4", worker_api_format="openai")
        with patch.object(api_profiles, "request_json", return_value={"code": 401, "msg": "令牌已过期或验证不正确", "success": False}):
            out = api_profiles.probe(cfg)
        self.assertEqual((out["ok"], out["kind"]), (False, "key"))
        self.assertEqual(api_profiles.error_message(400, '{"error":{"message":"Please pass a valid API key"}}')[0], "key")


def setUpModule():
    global _auth
    _auth=patch("agent_matrix.account_gate.status",return_value={"allowed":True,"state":"ready","user":"test-owner"});_auth.start()
def tearDownModule():_auth.stop()
