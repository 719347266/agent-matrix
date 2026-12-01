"""How models are called, by their makers' own names (「Opus 5.5」, 「GPT-6.1 Sol」), not their ids, and how hard each can
think. The names are those Cindy's model catalog uses; a model not listed is named by the same rules."""
import re

NAMES = {'gpt-6.2-sol': 'GPT-6.2 Sol',
 'gpt-6.1-sol': 'GPT-6.1 Sol',
 'gpt-6.1-terra': 'GPT-6.1 Terra',
 'gpt-6-sol': 'GPT-6 Sol',
 'gpt-6-luna': 'GPT-6 Luna',
 'claude-opus-5-5': 'Opus 5.5',
 'claude-sonnet-5-5': 'Sonnet 5.5',
 'claude-haiku-5-5': 'Haiku 5.5',
 'gpt-5.6-sol': 'GPT-5.6-Sol',
 'gpt-5.6-terra': 'GPT-5.6-Terra',
 'gpt-5.6-luna': 'GPT-5.6-Luna',
 'gpt-5.5': 'GPT-5.5',
 'gpt-5.4': 'GPT-5.4',
 'gpt-5.4-mini': 'GPT-5.4-Mini',
 'gpt-5.4-pro': 'GPT-5.4 Pro',
 'gpt-5.5-pro': 'GPT-5.5 Pro',
 'gpt-5.6-cyber': 'GPT-5.6 Cyber',
 'gpt-6-cyber': 'GPT-6 Cyber',
 'gpt-6.2-astra': 'GPT-6.2 Astra',
 'gpt-6-astra': 'GPT-6 Astra',
 'claude-fable-5-2': 'Fable 5.2',
 'claude-fable-5-1': 'Fable 5.1',
 'claude-fable-5': 'Fable 5',
 'claude-mythos-5': 'Mythos 5',
 'claude-opus-5': 'Opus 5',
 'claude-opus-4-8': 'Opus 4.8',
 'claude-opus-4-7': 'Opus 4.7',
 'claude-opus-4-6': 'Opus 4.6',
 'claude-opus-4-5': 'Opus 4.5',
 'claude-sonnet-5': 'Sonnet 5',
 'claude-sonnet-4-6': 'Sonnet 4.6',
 'claude-sonnet-4-5': 'Sonnet 4.5',
 'claude-haiku-4-5': 'Haiku 4.5',
 'grok-4.7': 'Grok 4.7',
 'grok-4.7-build-fast': 'Grok 4.7 Fast',
 'grok-4.6': 'Grok 4.6',
 'grok-4.5': 'Grok 4.5',
 'grok-4.3': 'Grok 4.3',
 'grok-build-0.1': 'Grok Build 0.1',
 'grok-4.20-multi-agent-0309': 'Grok 4.20 Multi-Agent',
 'grok-4.20-0309-reasoning': 'Grok 4.20 Reasoning',
 'grok-4.20-0309-non-reasoning': 'Grok 4.20 Non-Reasoning',
 'grok-4.20': 'Grok 4.20 Legacy Alias',
 'grok-code-fast': 'Grok Code Fast (Deprecated)',
 'kimi-k2.7-code': 'Kimi K2.7 Code',
 'kimi-k2.7-code-highspeed': 'Kimi K2.7 Code Highspeed',
 'glm-5.3-flash': 'GLM-5.3-Flash',
 'gpt-5.4-nano': 'GPT-5.4-Nano',
 'minimax-m3': 'MiniMax M3',
 'minimax-m2.7': 'MiniMax M2.7',
 'minimax-m2.7-highspeed': 'MiniMax M2.7 Highspeed',
 'minimax-m2.5': 'MiniMax M2.5',
 'minimax-m2.5-highspeed': 'MiniMax M2.5 Highspeed',
 'minimax-m2.1': 'MiniMax M2.1',
 'minimax-m2.1-highspeed': 'MiniMax M2.1 Highspeed',
 'minimax-m2': 'MiniMax M2',
 'kimi-k3': 'Kimi K3',
 'kimi-k3.1-pro': 'Kimi K3.1 Pro',
 'kimi-k3.1-pro-highspeed': 'Kimi K3.1 Pro Highspeed',
 'minimax-m3.1-flash': 'MiniMax M3.1 Flash',
 'qwen3.6-plus': 'Qwen 3.6 Plus API',
 'qwen3.7-flash': 'Qwen 3.7 Flash',
 'qwen3.8-flash': 'Qwen 3.8 Flash',
 'qwen4-max': 'Qwen 4 Max',
 'qwen3.7-plus': 'Qwen 3.7 Plus',
 'qwen3.6-flash': 'Qwen 3.6 Flash',
 'glm-5.2': 'GLM-5.2',
 'glm-5.3': 'GLM-5.3',
 'glm-5.1': 'GLM-5.1',
 'kimi-k2.6': 'Kimi K2.6',
 'qwen3.7-max': 'Qwen 3.7 Max',
 'qwen3.8-max': 'Qwen 3.8 Max',
 'gemini-4-neon': 'Gemini 4 Neon',
 'gemini-4-carbon': 'Gemini 4 Carbon',
 'gemini-4-argon': 'Gemini 4 Argon',
 'gemini-4-hydrogen': 'Gemini 4 Hydrogen',
 'gemini-3.8-flash': 'Gemini 3.8 Flash',
 'gemini-3.7-flash': 'Gemini 3.7 Flash',
 'gemini-3.6-flash': 'Gemini 3.6 Flash',
 'gemini-3.5-flash': 'Gemini 3.5 Flash',
 'gemini-3.1-pro-preview': 'Gemini 3.1 Pro',
 'gemini-3-flash-preview': 'Gemini 3 Flash',
 'gemini-3.5-flash-lite': 'Gemini 3.5 Flash-Lite',
 'gemini-3.1-flash-lite': 'Gemini 3.1 Flash-Lite',
 'gemini-2.5-pro': 'Gemini 2.5 Pro',
 'gemini-2.5-flash': 'Gemini 2.5 Flash',
 'gemini-2.5-flash-lite': 'Gemini 2.5 Flash-Lite',
 'glm-5': 'ZHIPU/GLM-5',
 'glm-5.3-flashx': 'ZHIPU/GLM-5.3-FlashX',
 'deepseek-v4-pro': 'deepseek-v4-pro',
 'glm-5.2-fast-preview': 'glm-5.2-fast-preview',
 'glm-5.3-prime': 'glm-5.3-prime',
 'gui-plus': 'gui-plus',
 'gui-plus-2026-02-26': 'gui-plus-2026-02-26',
 'kimi-k2.5': 'kimi-k2.5',
 'qwen-doc-turbo': 'qwen-doc-turbo',
 'qwen-flash-character': 'qwen-flash-character',
 'qwen-flash-character-2026-02-26': 'qwen-flash-character-2026-02-26',
 'qwen-long': 'qwen-long',
 'qwen-max': 'qwen-max',
 'qwen-mt-flash': 'qwen-mt-flash',
 'qwen-mt-lite': 'qwen-mt-lite',
 'qwen-mt-plus': 'qwen-mt-plus',
 'qwen-plus-2024-12-20': 'qwen-plus-2024-12-20',
 'qwen-plus-2025-01-12': 'qwen-plus-2025-01-12',
 'qwen-plus-2025-01-25': 'qwen-plus-2025-01-25',
 'qwen-plus-character': 'qwen-plus-character',
 'qwen-vl-ocr': 'qwen-vl-ocr',
 'qwen-vl-ocr-2024-10-28': 'qwen-vl-ocr-2024-10-28',
 'qwen-vl-ocr-2025-11-20': 'qwen-vl-ocr-2025-11-20',
 'qwen3-omni-flash': 'qwen3-omni-flash',
 'qwen3.5-ocr': 'qwen3.5-ocr',
 'qwen3.5-omni-flash': 'qwen3.5-omni-flash',
 'qwen3.5-omni-flash-2026-03-15': 'qwen3.5-omni-flash-2026-03-15',
 'qwen3.5-omni-plus': 'qwen3.5-omni-plus',
 'qwen3.5-omni-plus-2026-03-15': 'qwen3.5-omni-plus-2026-03-15',
 'qwen3.6-27b': 'qwen3.6-27b',
 'qwen3.6-35b-a3b': 'qwen3.6-35b-a3b',
 'qwen3.7-max-2026-05-17': 'qwen3.7-max-2026-05-17',
 'qwen3.7-max-2026-05-20': 'qwen3.7-max-2026-05-20',
 'qwen3.7-max-2026-06-08': 'qwen3.7-max-2026-06-08',
 'qwen3.7-max-preview': 'qwen3.7-max-preview',
 'qwen3.8-2.4t-a95b': 'qwen3.8-2.4t-a95b',
 'qwen3.8-27b': 'qwen3.8-27b',
 'qwen3.8-max-0902': 'qwen3.8-max-0902',
 'qwen3.8-omni-flash': 'qwen3.8-omni-flash',
 'deepseek-r1-0528': 'siliconflow/deepseek-r1-0528',
 'deepseek-v3-0324': 'siliconflow/deepseek-v3-0324',
 'deepseek-v3.1-terminus': 'siliconflow/deepseek-v3.1-terminus',
 'deepseek-v3.2': 'siliconflow/deepseek-v3.2',
 'step-3.7-flash': 'stepfun/step-3.7-flash',
 'step-5-preview': 'stepfun/step-5-preview',
 'tongyi-intent-detect-v3': 'tongyi-intent-detect-v3',
 'tongyi-xiaomi-analysis-flash': 'tongyi-xiaomi-analysis-flash',
 'tongyi-xiaomi-analysis-pro': 'tongyi-xiaomi-analysis-pro',
 'unisound-u2': 'unisound/unisound-u2',
 'deepseek-ocr': 'vanchin/deepseek-ocr',
 'deepseek-r1': 'vanchin/deepseek-r1',
 'deepseek-v3': 'vanchin/deepseek-v3',
 'deepseek-v3.2-think': 'vanchin/deepseek-v3.2-think',
 'deepseek-v4-pro-0813': 'vanchin/deepseek-v4-pro-0813',
 'deepseek-v4.1-flash': 'vanchin/deepseek-v4.1-flash',
 'mimo-v2.6-pro-ultraspeed': 'xiaomi/mimo-v2.6-pro-ultraspeed',
 'glm-4.6v': 'glm-4.6v',
 'glm-4.6v-flash': 'glm-4.6v-flash',
 'glm-4.7-flash': 'glm-4.7-flash',
 'glm-5v-turbo': 'glm-5v-turbo'}

# how hard each AI can think when asked (Claude Code: --effort; Codex: model_reasoning_effort)
EFFORTS = {"claude": ["low", "medium", "high", "xhigh", "max"], "codex": ["low", "medium", "high", "xhigh"]}
CODEX_EFFORTS = {'gpt-6.2-sol': ['low', 'medium', 'high', 'xhigh', 'max', 'ultra'],
 'gpt-6.1-sol': ['low', 'medium', 'high', 'xhigh', 'max', 'ultra'],
 'gpt-6-sol': ['low', 'medium', 'high', 'xhigh', 'max', 'ultra'],
 'gpt-5.6-sol': ['low', 'medium', 'high', 'xhigh', 'max', 'ultra'],
 'gpt-5.6-terra': ['low', 'medium', 'high', 'xhigh', 'max', 'ultra'],
 'gpt-6.2-astra': ['low', 'medium', 'high', 'xhigh', 'max', 'ultra'],
 'gpt-6-astra': ['low', 'medium', 'high', 'xhigh', 'max', 'ultra']}
EFFORT_DEFAULT = "medium"


def display(model, real=""):
    """「Opus 5.5」 for claude-opus-5-5, 「GPT-6.1 Sol」 for gpt-6.1-sol; Claude's short names (opus) as 「Opus」 until the
    model behind them is known."""
    key = str(real or model or "").strip()
    low = key.lower()
    if not low:
        return ""
    if low in NAMES:
        return NAMES[low]
    m = re.fullmatch(r"claude-([a-z]+)-(\d+)(?:-(\d+))?(?:-\d{8})?", low)
    if m:
        fam, a, b = m.groups()
        return f"{fam.capitalize()} {a}" + (f".{b}" if b and len(b) < 3 else "")
    if low in ("opus", "sonnet", "haiku", "fable", "mythos"):
        return low.capitalize()
    m = re.fullmatch(r"gpt-(\d+(?:\.\d+)?)(?:-(.+))?", low)
    if m:
        return f"GPT-{m.group(1)}" + (" " + " ".join(w.capitalize() for w in m.group(2).split("-")) if m.group(2) else "")
    m = re.fullmatch(r"gemini-(\d+(?:\.\d+)?)-(.+)", low)
    if m:
        return f"Gemini {m.group(1)} " + " ".join(w.capitalize() for w in m.group(2).split("-"))
    return key


def efforts(engine, model=""):
    """The thinking levels this AI offers for this model, lightest first ([] when it has no such choice)."""
    if engine == "codex":
        return CODEX_EFFORTS.get(str(model or "").lower(), EFFORTS["codex"])
    return list(EFFORTS.get(engine, []))


ENGINE_NAMES = {"codex": "Codex", "claude": "Claude", "gemini": "Gemini", "api": "API"}
LEGACY_DRIVERS = {"本机 GPT": "codex", "本机 Claude": "claude", "本机 Gemini": "gemini", "API Key": "api"}


def driver_label(driver):
    return ENGINE_NAMES.get(LEGACY_DRIVERS.get(driver, driver), driver)


def legacy_text(text):
    for old, key in LEGACY_DRIVERS.items():
        if old.startswith("本机 "):
            text = text.replace(old, ENGINE_NAMES[key])
    return text


def run_label(engine, model="", provider=""):
    return " · ".join(filter(None, [provider or ENGINE_NAMES.get(engine, engine), display(model)]))
