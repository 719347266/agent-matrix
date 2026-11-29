"""Per-run loopback protocol adapter; Claude Code remains the agent and executes tools.

OpenAI Chat Completions providers do not necessarily implement Codex Responses.
No data is stored here; each listener has its own short-lived capability token.
"""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import json
import secrets
import threading
import urllib.error

from .api_profiles import request_json, error_message


def content(blocks):
    if isinstance(blocks, str):
        return blocks
    out = []
    for b in blocks or []:
        if b.get('type') == 'text':
            out.append({'type': 'text', 'text': b.get('text', '')})
        elif b.get('type') == 'image':
            s = b.get('source', {})
            url = s.get('url') if s.get('type') == 'url' else 'data:' + s.get('media_type', '') + ';base64,' + s.get('data', '')
            out.append({'type': 'image_url', 'image_url': {'url': url}})
        elif b.get('type') not in ('thinking', 'redacted_thinking', 'tool_use', 'tool_result'):
            raise ValueError('当前 Chat Completions 接口不支持这种内容，请使用 Anthropic 兼容接口。')
    return out


def to_chat(data, model):
    messages = []
    if data.get('system'):
        messages.append({'role': 'system', 'content': content(data['system'])})
    for m in data.get('messages', []):
        blocks = m.get('content', [])
        if isinstance(blocks, str):
            messages.append({'role': m['role'], 'content': blocks})
            continue
        tools = [b for b in blocks if b.get('type') == 'tool_use']
        results = [b for b in blocks if b.get('type') == 'tool_result']
        for r in results:
            messages.append({'role': 'tool', 'tool_call_id': r['tool_use_id'], 'content': content(r.get('content', ''))})
        ordinary = content(blocks)
        if ordinary or tools:
            entry = {'role': m['role'], 'content': ordinary or None}
            reasoning = ''.join(b.get('thinking', '') for b in blocks if b.get('type') == 'thinking')
            if reasoning:
                entry['reasoning_content'] = reasoning
            if tools:
                entry['tool_calls'] = [{'id': t['id'], 'type': 'function', 'function': {'name': t['name'], 'arguments': json.dumps(t['input'])}} for t in tools]
            messages.append(entry)
    out = {'model': model, 'messages': messages, 'stream': False, 'max_tokens': min(int(data.get('max_tokens', 4096)), 16384)}
    if data.get('tools'):
        out['tools'] = [{'type': 'function', 'function': {'name': t['name'], 'description': t.get('description', ''),
                        'parameters': t.get('input_schema', {'type': 'object', 'properties': {}})}} for t in data['tools']]
    choice = data.get('tool_choice', {})
    if choice.get('type') in ('auto', 'none', 'any'):
        out['tool_choice'] = {'any': 'required'}.get(choice['type'], choice['type'])
    elif choice.get('type') == 'tool':
        out['tool_choice'] = {'type': 'function', 'function': {'name': choice['name']}}
    for k in ('temperature', 'top_p'):
        if k in data:
            out[k] = data[k]
    if data.get('stop_sequences'):
        out['stop'] = data['stop_sequences']
    return out


def to_anthropic(data, model):
    c = data['choices'][0]
    m, blocks = c['message'], []
    if m.get('reasoning_content'):
        blocks.append({'type': 'thinking', 'thinking': m['reasoning_content'], 'signature': ''})
    if m.get('content'):
        blocks.append({'type': 'text', 'text': m['content']})
    for t in m.get('tool_calls') or []:
        blocks.append({'type': 'tool_use', 'id': t['id'], 'name': t['function']['name'], 'input': json.loads(t['function']['arguments'])})
    usage = data.get('usage') or {}
    return {'id': data.get('id', 'msg_bridge'), 'type': 'message', 'role': 'assistant', 'model': model, 'content': blocks,
            'stop_reason': {'tool_calls': 'tool_use', 'length': 'max_tokens'}.get(c.get('finish_reason'), 'end_turn'),
            'stop_sequence': None, 'usage': {**({'input_tokens':usage['prompt_tokens']} if 'prompt_tokens' in usage else {}),**({'output_tokens':usage['completion_tokens']} if 'completion_tokens' in usage else {}),**({'cache_read_input_tokens':usage['prompt_tokens_details']['cached_tokens']} if isinstance(usage.get('prompt_tokens_details'),dict) and 'cached_tokens' in usage['prompt_tokens_details'] else {}),**({'reasoning_tokens':usage['completion_tokens_details']['reasoning_tokens']} if isinstance(usage.get('completion_tokens_details'),dict) and 'reasoning_tokens' in usage['completion_tokens_details'] else {})}}


def events(message):
    yield {'type': 'message_start', 'message': {**message, 'content': [], 'stop_reason': None, 'usage': {**message['usage'], 'output_tokens': 0}}}
    for i, b in enumerate(message['content']):
        kind = b['type']
        field = {'text': 'text', 'thinking': 'thinking', 'tool_use': 'input'}[kind]
        yield {'type': 'content_block_start', 'index': i, 'content_block': {**b, field: {} if kind == 'tool_use' else ''}}
        delta = {'type': 'input_json_delta', 'partial_json': json.dumps(b['input'])} if kind == 'tool_use' else {'type': field + '_delta', field: b[field]}
        yield {'type': 'content_block_delta', 'index': i, 'delta': delta}
        if kind == 'thinking':
            yield {'type': 'content_block_delta', 'index': i, 'delta': {'type': 'signature_delta', 'signature': ''}}
        yield {'type': 'content_block_stop', 'index': i}
    yield {'type': 'message_delta', 'delta': {'stop_reason': message['stop_reason'], 'stop_sequence': None}, 'usage': message['usage']}
    yield {'type': 'message_stop'}


@contextmanager
def serve(config):
    from .api_providers import api_target
    _, base, model = api_target(config)
    token = secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            supplied = self.headers.get('Authorization', '').removeprefix('Bearer ') or self.headers.get('x-api-key', '')
            if not hmac.compare_digest(supplied, token):
                self.reply(401, {'type': 'error', 'error': {'type': 'authentication_error', 'message': '本机连接凭证无效。'}})
                return
            if self.path.split('?')[0] != '/v1/messages':
                self.reply(404, {'type': 'error', 'error': {'type': 'not_found_error', 'message': '接口不存在。'}})
                return
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 < size <= 16 * 1024 * 1024:
                    raise ValueError('请求过大或为空。')
                data = json.loads(self.rfile.read(size))
                upstream = request_json(base.rstrip('/') + '/chat/completions', config.worker_api_key, to_chat(data, model), timeout=120)
                if upstream.get('error'):
                    raise ValueError(error_message(400, json.dumps(upstream['error']))[1])
                message = to_anthropic(upstream, model)
                if data.get('stream'):
                    self.send_response(200)
                    self.send_header('Content-Type', 'text/event-stream')
                    self.send_header('Cache-Control', 'no-cache')
                    self.end_headers()
                    for event in events(message):
                        self.wfile.write(('event: ' + event['type'] + '\ndata: ' + json.dumps(event) + '\n\n').encode())
                    self.wfile.flush()
                else:
                    self.reply(200, message)
            except urllib.error.HTTPError as exc:
                _, text = error_message(exc.code, exc.read(65536).decode('utf-8', 'replace'))
                self.reply(exc.code, {'type': 'error', 'error': {'type': 'api_error', 'message': text}})
                exc.close()
            except (urllib.error.URLError, TimeoutError, OSError):
                self.reply(502, {'type': 'error', 'error': {'type': 'api_error', 'message': '无法连接供应商，请检查网络或代理。'}})
            except (ValueError, KeyError, TypeError, IndexError):
                self.reply(400, {'type': 'error', 'error': {'type': 'invalid_request_error', 'message': '供应商不支持该请求或响应格式，请核对模型及接口。'}})

        def reply(self, status, data):
            raw = json.dumps(data).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            try:
                self.wfile.write(raw)
            except (BrokenPipeError, ConnectionResetError):
                pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield 'http://127.0.0.1:' + str(server.server_port), token
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
