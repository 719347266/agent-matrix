"""Which models each AI on this computer really answers with, under their real names.

A model name typed by hand, or one that worked with last month's account, fails the moment it is used ("model not
found"). So the names offered come from what this computer already uses (the owner's own Codex / Claude settings,
the account's model list, 小清's own settings, a few common ones), and each one is asked one tiny question through the
same route 小清 uses. Only those that answer are offered; the result is kept, with when it was checked.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
from pathlib import Path
import re
import threading
import time

from .timeutil import TZ

FIELD = {"codex": "worker_model", "claude": "worker_claude_model", "gemini": "worker_gemini_model", "api": "worker_api_model"}
COMMON = {   # tried as well; offered only when they answer here
    "claude": ["opus", "sonnet", "haiku"],
    "codex": ["gpt-6.1-sol", "gpt-6-astra", "gpt-5.5", "gpt-5.4-mini", "gpt-5.3-codex"],
    "gemini": ["gemini-2.5-pro", "gemini-2.5-flash"],
}
_BUSY = set()
_LOCK = threading.Lock()


def _codex_own():
    """The model the owner's own Codex uses, and the models its account lists (models_cache.json)."""
    from .workenv import owner_codex_home
    out = []
    home = owner_codex_home()
    try:
        import tomllib
        own = tomllib.loads((home / "config.toml").read_text(encoding="utf-8")).get("model")
        if own:
            out.append(str(own))
    except (OSError, ValueError):
        pass
    try:
        cache = json.loads((home / "models_cache.json").read_text(encoding="utf-8"))
        for m in cache.get("models") or []:
            slug = m.get("slug") or m.get("id")
            if slug and m.get("visibility", "list") in ("list", None):
                out.append(str(slug))
    except (OSError, ValueError, AttributeError):
        pass
    return out


def candidates(config, name):
    """Names worth trying for this AI, most likely first, without repeats."""
    own = getattr(config, FIELD.get(name, ""), "") or ""
    if name == "codex":
        names = [own, *_codex_own(), *COMMON["codex"]]
    elif name == "api":
        from .engines import api_target
        names = [api_target(config)[2]]
    else:   # "": what the account itself uses when no model is named
        names = ["", own, *COMMON.get(name, [])]
    return [n for n in dict.fromkeys(str(x).strip() for x in names) if n == "" or re.fullmatch(r"[\w.\-:/\[\]]{1,60}", n)]


def label(name, model, real=""):
    """How the owner reads a model: Claude's short names become 「Opus 5.5」, others keep their own name; no name is
    the account's own default, with what that is when known."""
    from .modelnames import display
    if not model:
        shown = display("", real) if real else ""
        return f"账号默认（{shown}）" if shown else "账号默认"
    return display(model, real)


def named(name, entry):
    """A kept model's name as it is shown now (lists kept before the names were tidied still read well)."""
    if not entry.get("value"):   # 「账号默认（Opus 5.5）」: named when it was tried
        return entry.get("label") or "账号默认"
    real = entry.get("id") if entry.get("id") and entry.get("id") != entry.get("value") else ""
    return label(name, entry["value"], real)


def probe(root, config, name, model):
    """Ask this model one tiny question the way 小清 would. {"ok", "real", "error", "seconds"}."""
    from .engines import diagnose, failure_text, run_class
    from .workenv import scratch
    base = run_class(name)
    cfg = config.model_copy(update={FIELD[name]: model}) if name in FIELD else config

    class Probe(base):
        raw = ()

        def _event(self, line, on_event):
            self.raw = (*self.raw, line)[-60:]
            super()._event(line, on_event)

    folder = scratch(root, "model-check", name, re.sub(r"[^\w.\-]", "_", model) or "default")
    (folder / ".last.txt").unlink(missing_ok=True)
    started = time.monotonic()
    try:
        run = Probe(cfg, folder, effort="low", timeout_minutes=2, ephemeral=True).run("只回复两个字：连通。不要运行任何命令。")
        reply = (folder / ".last.txt").read_text(encoding="utf-8").strip() if (folder / ".last.txt").is_file() else ""
        seen = " ".join(run.raw)
        real = next(iter(re.findall(r'"model"\s*:\s*"(claude-[a-z]+-\d+-\d+(?:-\d{8})?)"', seen)), "")
        ok = "连通" in reply
        diag = None if ok else diagnose(name, getattr(run, "tail", None) or run.raw, run.timed_out, "2 分钟")
        if diag and diag["kind"] == "other" and reply:
            diag = {"kind": "other", "text": failure_text(name, [reply], run.timed_out, "2 分钟")}
        error, kind = ("", "") if ok else (diag["text"], diag["kind"])
    except Exception as exc:
        ok, real, error, kind = False, "", str(exc)[:300], "other"
    return {"ok": ok, "real": real, "error": error[:300], "kind": kind, "seconds": round(time.monotonic() - started, 1)}


def check(root, config, name, models=None, sig=None):
    """Try the candidates (or the given names) in parallel; keep the ones that answer. Saved for the menus."""
    from . import thread as conversation
    from . import accounts
    account = accounts.chosen(name) if name in accounts.NAMES else ""
    if name in accounts.NAMES:
        config = config.model_copy(update={"task_account_engine": name, "task_account": account})
    names = models or candidates(config, name)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda m: (m, probe(root, config, name, m)), names))
    found = {}
    for model, r in results:
        if not r["ok"]:
            continue
        key = (r["real"] or model) if model else "\0default"
        if key not in found:   # "opus" and "claude-opus-5-5" are the same model: show it once, by the short name
            found[key] = {"value": model, "label": label(name, model, r["real"]), "id": r["real"] or model}
    out = {"at": datetime.now(TZ).strftime("%m-%d %H:%M"), "models": list(found.values()), **({"sig": sig} if sig else {}),
           "failed": {m: r["error"] for m, r in results if not r["ok"]}}
    old = known(root, name) or {}
    from .aistatus import BLOCKING
    if not found and results and all(r.get("kind") in BLOCKING for _, r in results):
        # 额度用完 / 没登录: nothing was learnt about the models; keep what was known (or the usual names), say why
        kind = results[0][1]["kind"]
        keep = old.get("models") or ([] if kind in ("login", "key") else
                                     [{"value": m, "label": label(name, m) if m else "账号默认", "id": m, "unverified": True}
                                      for m in candidates(config, name)])
        out.update(models=keep, blocked={"kind": kind, "text": results[0][1]["error"]}, at=old.get("at") or out["at"])
        if old.get("sig") and not sig:
            out["sig"] = old["sig"]
    if models:   # one name checked on its own (the owner typed it): add to what was found before
        keep = [m for m in old.get("models") or [] if m["value"] not in names]
        if old.get("sig"):
            out["sig"] = old["sig"]
        out["models"] = keep + out["models"]
        out["failed"] = {**{k: v for k, v in (old.get("failed") or {}).items() if k not in names}, **out["failed"]}
    out["account"] = account
    conversation.set_settings(Path(root), {f"models:{name}": out, f"task_models:{name}:{account}": out})
    return out


def known(root, name):
    from . import thread as conversation
    return conversation.setting(Path(root), f"models:{name}", None)


def check_later(root, config, name, sig=None):
    """Check in the background, once at a time per AI (the menus show what is known meanwhile)."""
    with _LOCK:
        if name in _BUSY:
            return False
        _BUSY.add(name)

    def go():
        try:
            check(root, config, name, sig=sig)
        except Exception as exc:
            from . import activity
            activity.swallowed(root, "modelcheck.check", exc)
        finally:
            with _LOCK:
                _BUSY.discard(name)
    threading.Thread(target=go, daemon=True, name=f"model-check-{name}").start()
    return True


def busy(name):
    return name in _BUSY


# 模型接口 (the owner's own address and key): the models are asked of the provider itself, the way Cindy lists them.
NOT_CHAT = re.compile(r"embed|whisper|tts|dall-?e|image|audio|moderation|transcri|realtime|rerank|speech|babbage|davinci|ocr|"
                      r"sora|omni-moderation", re.I)


def _api_urls(base, fmt):
    """Where a provider lists its models, most likely first. Anthropic-format addresses (…/anthropic) usually list them
    at the provider's own root, the OpenAI way."""
    base = base.rstrip("/")
    urls = []
    if fmt in {"openai", "chat"}:
        urls += [base + "/models"] + ([] if base.endswith("/v1") else [base + "/v1/models"])
    else:
        urls.append(base + ("/models" if base.endswith("/v1") else "/v1/models"))
        root = re.sub(r"/anthropic(/v1)?$", "", base)
        if root != base:
            urls += [root + "/v1/models", root + "/models"] + ([root + "/paas/v4/models"] if "bigmodel" in root else [])
    return list(dict.fromkeys(urls))


def api_sig(config):
    """Which address, format and key a list was fetched with: a list for another key is not offered as this one's."""
    import hashlib
    from .engines import api_format, api_target
    _, base, _ = api_target(config)
    return hashlib.sha1(f"{base}|{api_format(config)}|{config.worker_api_key}".encode()).hexdigest()[:12]


def api_fetch(config, timeout=20, *, exact=False):
    """The provider's model names for this key: (names, error). Nothing is guessed: no list is an empty list."""
    import urllib.error
    import urllib.request
    from .engines import api_format, api_target
    _, base, _ = api_target(config)
    key = config.worker_api_key
    if not (base and key):
        return [], "先填地址和 API Key。"
    from .api_profiles import NoRedirect
    fmt = api_format(config)
    headers = {"Authorization": f"Bearer {key}", "Accept": "application/json", "User-Agent": "xiaobo"}
    if fmt == "anthropic":
        headers.update({"x-api-key": key, "anthropic-version": "2023-06-01"})
    opener = urllib.request.build_opener(NoRedirect)
    urls = _api_urls(base, fmt)
    error = ""
    for url in (urls[:1] if exact else urls):
        try:
            with opener.open(urllib.request.Request(url, headers=headers), timeout=timeout) as resp:
                data = json.loads(resp.read(4 * 1024 * 1024).decode("utf-8", "replace"))
        except urllib.error.HTTPError as exc:
            exc.close()
            if exc.code in (401, 403):
                return [], "API Key 不对或没有权限：到服务商后台重新复制一个。"
            if exc.code == 402:
                return [], "账户余额或额度不够了：到服务商后台充值。"
            if exc.code in (404, 405, 501):
                error = "此地址没有模型列表，请核对接入地址或手动输入模型名。"
            elif 300 <= exc.code < 400:
                return [], "接入地址发生跳转，请填写供应商最终的接口地址。"
            else:
                error = f"模型列表请求失败（HTTP {exc.code}），请核对地址或稍后重试。"
            continue
        except (urllib.error.URLError, TimeoutError, OSError):
            error = "无法连接，请核对接入地址、网络或代理。"
            continue
        except ValueError:
            error = "接入地址返回的不是模型列表，请核对接口地址。"
            continue
        rows = (data.get("data") or data.get("models") or []) if isinstance(data, dict) else data if isinstance(data, list) else []
        names = []
        for row in rows:
            name = (row.get("id") or row.get("name") or "") if isinstance(row, dict) else str(row)
            name = str(name).removeprefix("models/").strip()
            if name and key not in name and not NOT_CHAT.search(name) and re.fullmatch(r"[\w.\-:/\[\]@~]{1,160}", name):
                names.append(name)
        if names:
            return sorted(dict.fromkeys(names), key=str.lower), ""
        error = "该接口未提供可用模型列表，请手动输入模型名。"
    return [], error or "这个地址没有列出模型。"


def api_list(root, config):
    """Fetch the provider's models for this key and keep them for the menus (as 「models:api」)."""
    from . import thread as conversation
    names, error = api_fetch(config)
    out = {"at": datetime.now(TZ).strftime("%m-%d %H:%M"), "sig": api_sig(config),
           "models": [{"value": n, "label": n, "id": n} for n in names], "failed": {}, **({"error": error} if error else {})}
    conversation.set_setting(Path(root), "models:api", out)
    return out
