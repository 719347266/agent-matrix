"""Local provider profiles. Public views explicitly exclude credentials."""
import hashlib
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from .models import MatrixError

LOCK = threading.RLock()
FIELDS = ('provider', 'base_url', 'model', 'format', 'key')


def migrate_gemini(root):
    """Expose the existing key as an account while older Gemini jobs can still use it."""
    from .api_providers import CATALOG
    from .config import load, save
    path = Path(root) / 'config.yaml'
    with LOCK:
        cfg = load(path)
        if not cfg.worker_gemini_api_key or 'gemini-legacy' in cfg.worker_api_profiles:
            return
        plan = next(v for v in CATALOG if v['id'] == 'google')['plans']['metered']
        pid, account = _prepare(cfg, {'id': 'gemini-legacy', 'provider': 'google', 'name': 'Google Gemini',
            'plan': 'metered', 'model': cfg.worker_gemini_model or plan['models'][0], 'key': cfg.worker_gemini_api_key})
        cfg.worker_api_profiles[pid] = account
        save(path, cfg)


def validate_base(base):
    u = urllib.parse.urlsplit(base)
    local = u.hostname in ('localhost', '127.0.0.1', '::1')
    if '{' in base or '}' in base:
        raise ValueError('请将地址中的业务空间 ID 等占位内容替换成控制台给出的实际值。')
    if not u.hostname or u.username or u.password or u.query or u.fragment or (u.scheme != 'https' and not (u.scheme == 'http' and local)):
        raise ValueError('地址须为 HTTPS；本机调试可用 localhost HTTP。请勿在地址里放 Key。')
    return base.rstrip('/')


def profile_config(config, profile_id):
    p = config.worker_api_profiles.get(profile_id)
    if not p:
        raise MatrixError('这项供应商配置已删除，请重新选择。')
    return config.model_copy(update={**{'worker_api_' + k: p.get(k, '') for k in FIELDS}, 'worker_api_profile': profile_id})


def signature(config):
    from .api_providers import api_target, api_format
    return hashlib.sha256(json.dumps([api_target(config), api_format(config), config.worker_api_key]).encode()).hexdigest()


def view(root, config):
    from .thread import setting
    from .api_providers import CATALOG
    profiles = []
    for pid, p in config.worker_api_profiles.items():
        test = setting(Path(root), 'provider_test:' + pid, None)
        if test and test.get('sig') != signature(profile_config(config, pid)):
            test = None
        profiles.append({'id': pid, **{k: p.get(k, '') for k in ('name', 'provider', 'plan', 'format', 'base_url', 'model')},
                         'has_key': bool(p.get('key')), 'key_last4': p.get('key', '')[-4:] if len(p.get('key', '')) > 4 else '',
                         'test': {k: v for k, v in (test or {}).items() if k != 'sig'}})
    return {'catalog': CATALOG, 'profiles': profiles, 'default': config.worker_api_profile}


def _prepare(cfg, body, *, require_model=True):
    from .api_providers import CATALOG
    if not cfg.worker_api_profiles and cfg.worker_api_key:
        from .api_providers import api_target, api_format
        _, old_base, old_model = api_target(cfg)
        cfg.worker_api_profiles = {'legacy': {'name': '原有 API 配置', 'plan': 'custom', 'provider': 'custom',
            'base_url': old_base, 'model': old_model, 'format': api_format(cfg), 'key': cfg.worker_api_key}}
        cfg.worker_api_profile = 'legacy'
    pid = str(body.get('id') or uuid.uuid4().hex)
    if not re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', pid):
        raise ValueError('配置编号无效。')
    old = cfg.worker_api_profiles.get(pid, {})
    provider = str(body.get('provider') or old.get('provider') or 'custom')
    vendor = next((p for p in CATALOG if p['id'] == provider), None)
    if not vendor:
        raise ValueError('请选择供应商。')
    plan = str(body.get('plan') or old.get('plan') or next(iter(vendor['plans'])))
    preset = vendor['plans'].get(plan)
    if not preset:
        raise ValueError('请选择该供应商支持的套餐。')
    fmt = str(body.get('format') or preset['format'])
    if fmt not in ('anthropic', 'openai', 'chat'):
        raise ValueError('请选择接口格式。')
    changed = any(old.get(k) != v for k, v in [('provider', provider), ('plan', plan)])
    key = str(body.get('key') or ('' if changed else old.get('key', ''))).strip()
    if not key or len(key) > 4096 or any(c.isspace() for c in key):
        raise ValueError('请粘贴当前套餐的完整 Key，不能包含空格。')
    base = validate_base(str(body.get('base_url') or preset.get('endpoints', {}).get(fmt) or '').strip())
    if old.get('key') and not body.get('key') and base != old.get('base_url'):
        raise ValueError('更换接入地址时，请重新填写该地址的 Key。')
    model = str(body.get('model') or preset.get('models', [''])[0]).strip()
    if require_model and (not model or len(model) > 160 or any(c.isspace() for c in model)):
        raise ValueError('请填写控制台显示的模型名。')
    p = {'name': str(body.get('name') or vendor['name'] + ' · ' + preset['label'])[:80], 'provider': provider,
         'plan': plan, 'format': fmt, 'base_url': base, 'model': model, 'key': key}
    return pid, p


def draft_config(root, body):
    """Validate an unsaved connection, including whether its stored credential may be reused."""
    from .config import load
    cfg = load(Path(root) / 'config.yaml')
    pid, profile = _prepare(cfg, body, require_model=False)
    cfg.worker_api_profiles[pid] = profile
    return profile_config(cfg, pid)


def save_profile(root, body, *, verify=False):
    from . import aistatus
    from .config import load, save
    from .thread import set_setting
    from .workenv import now

    path = Path(root) / 'config.yaml'
    with LOCK:
        cfg = load(path)
        pid, profile = _prepare(cfg, body)
        previous = cfg.worker_api_profiles.get(pid)
    tested = None
    if verify:
        cfg.worker_api_profiles[pid] = profile
        tested = probe(profile_config(cfg, pid),usage_root=root)
        if not tested['ok']:
            raise ValueError(tested['error'])
        tested['at'] = now().strftime('%m-%d %H:%M')
    with LOCK:
        # Reload after the network round trip so simultaneous edits to other accounts survive.
        cfg = load(path)
        _, current = _prepare(cfg, {**body, 'id': pid})
        if cfg.worker_api_profiles.get(pid) != previous or current != profile:
            raise ValueError('配置已更改，请重新打开后再试。')
        cfg.worker_api_profiles[pid] = profile
        if pid == 'gemini-legacy':
            cfg.worker_gemini_api_key = profile['key']
        if cfg.worker_api_profile == pid:
            cfg = profile_config(cfg, pid)
        save(path, cfg)
        if tested:
            set_setting(Path(root), 'provider_test:' + pid, tested)
        aistatus.clear(root, 'api:' + pid)
        if cfg.worker_api_profile == pid:
            set_setting(Path(root), 'engine_test:api', tested)
            if tested:
                aistatus.clear(root, 'api')
        return pid


ROLE_KEYS = ('engine', 'engine_sort', 'engine_fallback')


def select_roles(root, roles, value):
    from . import aistatus, thread
    from .config import load
    with LOCK:
        pid = value.removeprefix('api:') if value.startswith('api:') else ''
        if pid:
            cfg = profile_config(load(Path(root) / 'config.yaml'), pid)
            tested = thread.setting(root, 'provider_test:' + pid, {}) or {}
            if not tested.get('ok') or tested.get('sig') != signature(cfg) or aistatus.down(root, 'api:' + pid):
                raise ValueError('该供应商当前不可用，请重新测试或选择其他 AI。')
        thread.set_settings(root, {**{k: 'api' if pid else value for k in roles},
                                   **{k + '_profile': pid for k in roles}})


def set_default(root, pid):
    from .config import load, save
    from .thread import set_setting, setting
    with LOCK:
        path = Path(root) / 'config.yaml'
        cfg = profile_config(load(path), pid)
        tested = setting(Path(root), 'provider_test:' + pid, {}) or {}
        if not tested.get('ok') or tested.get('sig') != signature(cfg):
            raise ValueError('请先测试当前配置，连接通过后再设为默认。')
        save(path, cfg)
        set_setting(Path(root), 'engine_test:api', tested)
        select_roles(root, ('engine', 'engine_sort'), 'api')
        from . import aistatus
        aistatus.clear(root, 'api')


def remove(root, pid):
    from .config import load, save
    from .thread import setting
    with LOCK:
        path = Path(root) / 'config.yaml'
        cfg = load(path)
        in_use = any(setting(root, role, '') == 'api' and setting(root, role + '_profile', '') == pid for role in ROLE_KEYS)
        if in_use or cfg.worker_api_profile == pid or pid in (setting(Path(root), 'provider:for', {}) or {}).values():
            raise ValueError('这项配置仍是默认供应商，或已用于任务分工和事项，请先换到其他配置。')
        if pid == 'gemini-legacy':
            cfg.worker_gemini_api_key = ''
        cfg.worker_api_profiles = {k: v for k, v in cfg.worker_api_profiles.items() if k != pid}
        save(path, cfg)


def redact(text, config):
    keys = [config.worker_api_key, *(p.get('key', '') for p in config.worker_api_profiles.values())]
    for key in sorted(filter(None, keys), key=len, reverse=True):
        text = str(text).replace(key, '[密钥已隐藏]')
    return str(text)


def error_message(status, raw=''):
    # Inspect provider text only to classify it; never return or log their raw body.
    s = str(raw).lower()
    if status == 401 or any(x in s for x in ('invalid_api_key', 'invalid api key', 'authentication_error', 'api key not valid', 'pass a valid api key')):
        return 'key', 'API Key 不对或已失效，请重新复制当前套餐的 Key。'
    if status == 402 or any(x in s for x in ('insufficient', 'quota', 'balance', '余额', '额度', 'credit')):
        return 'quota', '余额或套餐额度已用完，请到供应商控制台查看额度。'
    if status == 429:
        return 'rate', '请求过于频繁或套餐限额已到，请稍后再试并查看套餐额度。'
    if status == 403:
        return 'permission', 'Key 没有访问权限，请核对套餐类型、模型权限和支持的工具。'
    if any(x in s for x in ('model', '模型')) and status in (400, 404, 422):
        return 'model', '当前套餐不支持这个模型，或模型名不正确，请选择套餐内模型。'
    if status == 404:
        return 'endpoint', '接入地址或接口格式不正确，请核对套餐专用地址。'
    if status >= 500:
        return 'service', '供应商服务暂时不可用，请稍后重试。'
    return 'request', '供应商未接受请求，请核对接口格式、模型和套餐权限。'


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # Never forward a credential to a redirected host.


def request_json(url, key, payload, *, timeout=30, anthropic=False):
    validate_base(url)
    headers = {'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json', 'User-Agent': 'superlist-connection-test'}
    if anthropic:
        headers.update({'x-api-key': key, 'anthropic-version': '2023-06-01'})
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers)
    with urllib.request.build_opener(NoRedirect).open(req, timeout=timeout) as resp:
        return json.loads(resp.read(16 * 1024 * 1024))


def probe(config, usage_root=None):
    from .api_providers import api_format, api_target
    _, base, model = api_target(config)
    fmt = api_format(config)
    started = time.monotonic()
    result = {'ok': False, 'reply': '', 'error': '', 'kind': '', 'model': model}
    try:
        if not config.worker_api_key or not base or not model:
            raise ValueError('配置不完整')
        base = validate_base(base)
        message = [{'role': 'user', 'content': 'Reply OK.'}]
        if fmt == 'anthropic':
            url = base + ('/messages' if base.endswith('/v1') else '/v1/messages')
            payload = {'model': model, 'messages': message, 'max_tokens': 64}
        elif fmt == 'chat':
            url, payload = base + '/chat/completions', {'model': model, 'messages': message, 'max_tokens': 64}
        else:
            url, payload = base + '/responses', {'model': model, 'input': message, 'max_output_tokens': 64}
        data = request_json(url, config.worker_api_key, payload, anthropic=fmt == 'anthropic')
        if usage_root:
            from .usage import write,normalize
            import uuid
            write(usage_root,str(uuid.uuid4()),{"feature":"连接测试","provider":config.worker_api_provider,"model":config.worker_api_model,"account":config.worker_api_profile or "默认账号","plan":"API","source":"provider_http","status":"done","complete":bool(data.get("usage")),"started":time.time(),"ended":time.time(),"tokens":normalize(data.get("usage")),"money":[]})
        code = data.get('code') if isinstance(data.get('code'), int) else 0
        if data.get('error'):
            result['kind'], result['error'] = error_message(400, json.dumps(data['error']))
        elif code >= 400 or data.get('success') is False:   # some (智谱) answer HTTP 200 with the real status in the body
            result['kind'], result['error'] = error_message(code or 400, json.dumps(data, ensure_ascii=False))
        else:
            if fmt == 'anthropic':
                valid = data.get('type') == 'message' and isinstance(data.get('content'), list) and bool(data['content'])
            elif fmt == 'chat':
                valid = bool(data.get('choices')) and isinstance(data['choices'][0].get('message'), dict)
            else:
                valid = bool(data.get('output')) and data.get('status') in ('completed', 'incomplete')
            result.update(ok=valid, reply='已收到模型回复' if valid else '', error='' if valid else '地址已响应，但没有返回有效模型回复。')
    except urllib.error.HTTPError as exc:
        raw = exc.read(65536).decode('utf-8', 'replace')
        result['kind'], result['error'] = error_message(exc.code, raw)
        exc.close()
    except (urllib.error.URLError, TimeoutError, OSError):
        result.update(kind='network', error='无法连接供应商，请检查网络、代理或接入地址。')
    except (ValueError, TypeError, KeyError, AttributeError):
        result.update(kind='request', error='配置不完整或接口返回格式不正确，请核对地址、Key 和模型。')
    if usage_root and not result.get('ok'):
        from .usage import unknown
        unknown(usage_root,'连接测试失败（用量未知）',provider=config.worker_api_provider,model=config.worker_api_model)
    result.update(seconds=round(time.monotonic() - started, 1), sig=signature(config))
    return result


def test_profile(root, pid):
    from .config import load
    from .thread import set_setting
    from .workenv import now
    cfg = profile_config(load(Path(root) / 'config.yaml'), pid)
    result = probe(cfg,usage_root=root)
    result['at'] = now().strftime('%m-%d %H:%M')
    set_setting(Path(root), 'provider_test:' + pid, result)
    if result['ok']:
        from . import aistatus
        aistatus.clear(root, 'api:' + pid)
    if pid == load(Path(root) / 'config.yaml').worker_api_profile:
        set_setting(Path(root), 'engine_test:api', result)
    return {k: v for k, v in result.items() if k != 'sig'}
