"""Official provider presets, aligned 2026-11-29 with the catalog Cindy ships and the providers' docs. No credential is part of this catalog.

An omitted endpoint means unverified, not unsupported. Keep document references alongside
each plan so regional/account-dependent addresses can be checked without guessing.
"""


def plan(label, endpoints, models, keys, docs, note='', fmt='anthropic'):
    return {'label': label, 'format': fmt, 'base': endpoints.get(fmt, ''), 'endpoints': endpoints,
            'models': models, 'keys': keys, 'docs': docs, 'note': note}


CATALOG = [
    {'id': 'zhipu', 'name': '智谱 GLM', 'plans': {
        'coding': plan('订阅 · Coding Plan', {'anthropic': 'https://open.bigmodel.cn/api/anthropic',
            'openai': 'https://open.bigmodel.cn/api/v1', 'chat': 'https://open.bigmodel.cn/api/coding/paas/v4'},
            ['glm-5.4[1m]', 'glm-5.3-flash[1m]'], 'https://bigmodel.cn/apikey/coding-plan-per',
            ['https://docs.bigmodel.cn/cn/coding-plan/tool/claude', 'https://docs.bigmodel.cn/cn/coding-plan/tool/others'],
            '个人套餐、团队套餐、按量 API 的 Key 分开管理，不互通。'),
        'metered': plan('按量 API', {'anthropic': 'https://open.bigmodel.cn/api/anthropic', 'chat': 'https://open.bigmodel.cn/api/paas/v4'},
            ['glm-5.3', 'glm-5.3-flash'], 'https://bigmodel.cn/usercenter/proj-mgmt/apikeys',
            ['https://docs.bigmodel.cn/cn/guide/develop/claude', 'https://docs.bigmodel.cn/cn/guide/develop/openai/introduction'])}},
    {'id': 'minimax', 'name': 'MiniMax', 'plans': {
        'coding': plan('订阅 · M Plan（原 Coding Plan）', {'anthropic': 'https://api.minimaxi.com/anthropic',
            'openai': 'https://api.minimaxi.com/v1', 'chat': 'https://api.minimaxi.com/v1'},
            ['MiniMax-M3.1-Flash'], 'https://platform.minimaxi.com/user-center/basic-information/interface-key',
            ['https://platform.minimaxi.com/docs/guides/pricing-paygo'], '与按量 API 同一地址；订阅 Key 与按量 Key 不通用。'),
        'metered': plan('按量 API', {'anthropic': 'https://api.minimaxi.com/anthropic', 'openai': 'https://api.minimaxi.com/v1',
            'chat': 'https://api.minimaxi.com/v1'}, ['MiniMax-M3.1-Flash'],
            'https://platform.minimaxi.com/user-center/basic-information/interface-key',
            ['https://platform.minimaxi.com/docs/guides/pricing-paygo'])}},
    {'id': 'kimi', 'name': 'Kimi', 'plans': {
        'coding': plan('订阅 · Kimi Code', {'anthropic': 'https://api.kimi.com/coding', 'openai': 'https://api.kimi.com/coding/v1',
            'chat': 'https://api.kimi.com/coding/v1'}, ['kimi-for-coding', 'kimi-for-coding-highspeed'], 'https://www.kimi.com/code/console',
            ['https://www.kimi.com/code/docs/'], '编程套餐使用独立地址和 Key；高速模型需相应会员档位。'),
        'metered': plan('按量 API', {'anthropic': 'https://api.moonshot.cn/anthropic', 'openai': 'https://api.moonshot.cn/v1',
            'chat': 'https://api.moonshot.cn/v1'}, ['kimi-k3.1-pro', 'kimi-k3.1-pro-highspeed'],
            'https://platform.kimi.com/console/api-keys', ['https://platform.kimi.com/docs/get-api-key'])}},
    {'id': 'ark', 'name': '火山方舟', 'plans': {
        'coding': plan('订阅 · Coding Plan', {'anthropic': 'https://ark.cn-beijing.volces.com/api/coding',
            'openai': 'https://ark.cn-beijing.volces.com/api/coding/v3', 'chat': 'https://ark.cn-beijing.volces.com/api/coding/v3'},
            ['ark-code-latest', 'doubao-seed-2.1-pro', 'glm-5.4'], 'https://ark.volcengine.com/region:cn-beijing/apikey',
            ['https://www.volcengine.com/docs/82379/1928261'], '套餐专用地址；仅限支持的编程或智能体工具。'),
        'agent': plan('订阅 · Agent Plan', {'anthropic': 'https://ark.cn-beijing.volces.com/api/plan',
            'openai': 'https://ark.cn-beijing.volces.com/api/plan/v3', 'chat': 'https://ark.cn-beijing.volces.com/api/plan/v3'},
            [''], 'https://ark.volcengine.com/region:cn-beijing/apikey', [], '套餐专用地址，与 Coding Plan 不同。'),
        'metered': plan('按量 API', {'openai': 'https://ark.cn-beijing.volces.com/api/v3', 'chat': 'https://ark.cn-beijing.volces.com/api/v3'},
            ['doubao-seed-2-1-pro-260915'], 'https://ark.volcengine.com/region:cn-beijing/apikey',
            ['https://www.volcengine.com/docs/82379/1399008'], '使用已开通的模型 ID。', fmt='openai')}},
    {'id': 'bailian', 'name': '阿里云百炼', 'plans': {
        'coding': plan('订阅 · Coding Plan', {'anthropic': 'https://coding.dashscope.aliyuncs.com/apps/anthropic',
            'chat': 'https://coding.dashscope.aliyuncs.com/v1'}, ['qwen3.7-plus', 'qwen3.6-plus', 'kimi-k2.5', 'glm-5', 'MiniMax-M2.5'],
            'https://bailian.console.aliyun.com/cn-beijing/subscription/coding-plan', ['https://help.aliyun.com/zh/model-studio/coding-plan'],
            '仅用 sk-sp- 套餐 Key，与按量 Key 不互通。套餐限编程工具，禁止后台批量调用。'),
        'token': plan('订阅 · Token Plan', {'anthropic': 'https://token-plan.cn-beijing.maas.aliyuncs.com/apps/anthropic',
            'openai': 'https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1',
            'chat': 'https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1'}, [''],
            'https://bailian.console.aliyun.com/', [], 'Token Plan 专用地址和 Key。'),
        'metered': plan('按量 API', {'anthropic': 'https://dashscope.aliyuncs.com/apps/anthropic',
            'openai': 'https://dashscope.aliyuncs.com/compatible-mode/v1', 'chat': 'https://dashscope.aliyuncs.com/compatible-mode/v1'},
            ['qwen4-max'], 'https://bailian.console.aliyun.com/?apiKey=1',
            ['https://help.aliyun.com/zh/model-studio/anthropic-api-messages',
             'https://help.aliyun.com/zh/model-studio/compatibility-of-openai-with-dashscope'])}},
    {'id': 'deepseek', 'name': 'DeepSeek', 'plans': {
        'metered': plan('按量 API', {'anthropic': 'https://api.deepseek.com/anthropic', 'openai': 'https://api.deepseek.com',
            'chat': 'https://api.deepseek.com'}, ['deepseek-flash', 'deepseek-v4-pro'],
            'https://platform.deepseek.com/api_keys', ['https://api-docs.deepseek.com/guides/anthropic_api/'],
            '使用开放平台 Key；网页会员不等于 API 额度。')}},
    {'id': 'tencent', 'name': '腾讯云', 'plans': {
        'coding': plan('订阅 · Coding Plan', {'anthropic': 'https://api.lkeap.cloud.tencent.com/coding/anthropic',
            'chat': 'https://api.lkeap.cloud.tencent.com/coding/v3'}, [''],
            'https://console.cloud.tencent.com/lkeap', [], '套餐专用地址和 Key。')}},
    {'id': 'mimo', 'name': '小米 MiMo', 'plans': {
        'token': plan('订阅 · Token Plan', {'anthropic': 'https://token-plan-cn.xiaomimimo.com/anthropic',
            'openai': 'https://token-plan-cn.xiaomimimo.com/v1', 'chat': 'https://token-plan-cn.xiaomimimo.com/v1'}, [''],
            'https://platform.xiaomimimo.com/token-plan', [], '套餐专用地址，与按量 Key 不通用。'),
        'metered': plan('按量 API', {'anthropic': 'https://api.xiaomimimo.com/anthropic', 'openai': 'https://api.xiaomimimo.com/v1',
            'chat': 'https://api.xiaomimimo.com/v1'}, [''], 'https://platform.xiaomimimo.com', [])}},
    {'id': 'siliconflow', 'name': '硅基流动', 'plans': {
        'metered': plan('按量 API', {'chat': 'https://api.siliconflow.cn/v1'},
            ['deepseek-ai/DeepSeek-V4-Flash', 'moonshotai/Kimi-K2.7-Code'], 'https://cloud.siliconflow.cn/account/ak',
            ['https://docs.siliconflow.cn/cn/userguide/quickstart'], '模型以当前账号可用列表为准。', fmt='chat')}},
    {'id': 'openrouter', 'name': 'OpenRouter', 'plans': {
        'metered': plan('按量 API', {'anthropic': 'https://openrouter.ai/api', 'openai': 'https://openrouter.ai/api/v1',
            'chat': 'https://openrouter.ai/api/v1'}, ['~openai/gpt-sol-latest', '~anthropic/claude-sonnet-latest'],
            'https://openrouter.ai/settings/keys', ['https://openrouter.ai/docs/quickstart'], '各接口格式共用同一个 Key。', fmt='openai')}},
    {'id': 'openai', 'name': 'OpenAI', 'plans': {
        'metered': plan('按量 API', {'openai': 'https://api.openai.com/v1'}, ['gpt-6.2-astra'], 'https://platform.openai.com/api-keys',
            ['https://developers.openai.com/api/docs/quickstart'], 'ChatGPT 订阅请在 Codex 里登录；API 单独计费。', fmt='openai')}},
    {'id': 'google', 'name': 'Google Gemini', 'plans': {
        'metered': plan('按量 API', {'chat': 'https://generativelanguage.googleapis.com/v1beta/openai'},
            ['gemini-4-hydrogen'], 'https://aistudio.google.com/apikey', ['https://ai.google.dev/gemini-api/docs/openai'],
            '使用 Google AI Studio 的 API Key。', fmt='chat')}},
    {'id': 'custom', 'name': '自定义', 'plans': {
        'custom': plan('自定义接入', {}, [''], '', [], '填写供应商提供的地址、Key 和模型。')}},
]


# Providers whose API speaks Claude's format: the Claude command line runs on them with the owner's own key.
API_PROVIDERS = {
    "deepseek": {"name": "DeepSeek", "base": "https://api.deepseek.com/anthropic", "model": "deepseek-chat",
                 "keys": "https://platform.deepseek.com/api_keys", "format": "anthropic"},
    "kimi": {"name": "Kimi", "base": "https://api.moonshot.cn/anthropic", "model": "kimi-k2-turbo-preview",
             "keys": "https://platform.moonshot.cn/console/api-keys", "format": "anthropic"},
    "zhipu": {"name": "智谱 GLM", "base": "https://open.bigmodel.cn/api/anthropic", "model": "glm-4.6",
              "keys": "https://open.bigmodel.cn/usercenter/apikeys", "format": "anthropic"},
    "openai": {"name": "OpenAI", "base": "https://api.openai.com/v1", "model": "", "keys": "https://platform.openai.com/api-keys",
               "format": "openai"},
    "custom": {"name": "自定义", "base": "", "model": "", "keys": "", "format": ""},
}
API_FORMATS = {"anthropic": "Anthropic（Claude Code）", "openai": "OpenAI Responses（Codex）",
               "chat": "OpenAI Chat Completions（Claude Code 兼容接入）"}


def api_format(config):
    """How the 模型接口 is spoken to: the owner's choice, else what the provider speaks, else Anthropic's."""
    chosen = str(getattr(config, "worker_api_format", "") or "")
    if chosen in API_FORMATS:
        return chosen
    return (API_PROVIDERS.get(config.worker_api_provider) or {}).get("format") or "anthropic"


def api_target(config):
    """(provider name, base address, model) of the 模型接口, the owner's own entries winning over the known ones."""
    known = API_PROVIDERS.get(config.worker_api_provider) or API_PROVIDERS["custom"]
    label = next((p["name"] for p in CATALOG if p["id"] == config.worker_api_provider), known["name"])
    return label, (config.worker_api_base_url or known["base"]).strip(), (config.worker_api_model or known["model"]).strip()
