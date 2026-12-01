"""Choose a verified account and model independently for the two stages of an AI item."""

from . import accounts, aistatus, api_profiles, db as database, modelcheck, thread

# Product preference order among models the account has actually answered with.
# IDs and aliases follow modelnames.NAMES and modelcheck.COMMON. This is not a price list.
PREFERENCE = {
    "plan": ("claude-opus-5-5", "opus", "gpt-6.2-astra", "gpt-6-astra", "gpt-6.2-sol",
             "gpt-6.1-sol", "gpt-5.5", "gemini-3.1-pro-preview", "gemini-2.5-pro"),
    "execute": ("claude-sonnet-5-5", "sonnet", "gpt-6.1-terra", "gpt-5.4-mini", "gpt-6.2-sol",
                "gpt-6.1-sol", "gemini-3-flash-preview", "gemini-2.5-flash"),
}
ROLES = {"plan": "engine_sort", "execute": "engine"}
NAMES = {"claude": "Claude", "codex": "Codex", "gemini": "Gemini"}
UNAVAILABLE = "所选模型暂不可用，请重新连接账号或在 AI 计划里更换执行模型。"


class ModelUnavailable(ValueError):
    def __init__(self, role, choice):
        self.choice = choice
        message = "规划模型暂不可用，请在设置中更换规划模型或稍后重试。" if role == "plan" else UNAVAILABLE
        if role == "chat":
            message = "所选对话模型暂不可用，请在输入框中选择其他模型。"
        super().__init__(message)


def mode(root):
    from .xiaobo import execution_mode
    return execution_mode(root)


def status_key(engine, account):
    if engine == "api" or (engine in accounts.NAMES and account != accounts.chosen(engine)):
        return f"{engine}:{account}"
    return engine


def options(root, cfg):
    choices = []
    for name, label in NAMES.items():
        known = modelcheck.known(root, name) or {}
        current = accounts.chosen(name) if name in accounts.NAMES else ""
        listed = accounts.listing(name) if name in accounts.NAMES else [{"id": "", "label": "默认账号"}]
        for account in listed:
            aid = account["id"]
            cache = thread.setting(root, f"task_models:{name}:{aid}", {}) or {}
            if known and aid == current and known.get("account", known.get("sig", "").rsplit("|", 1)[-1]) == aid:
                cache = known
            available = not cache.get("blocked") and not aistatus.down(root, status_key(name, aid))
            for m in cache.get("models", []):
                if m.get("unverified") or not m.get("value"):
                    continue
                choices.append({"available": bool(available), "engine": name, "account": aid, "model": m["value"], "id": m.get("id") or m["value"],
                                "label": f"{label} · {account['label']} · {modelcheck.named(name, m)}"})
    for p in api_profiles.view(root, cfg)["profiles"]:
        if p["test"].get("ok"):
            choices.append({"available": not bool(aistatus.down(root, "api:" + p["id"])), "engine": "api", "account": p["id"], "model": p["model"], "id": p["model"],
                            "label": f"{p['name']} · {p['model']}"})
    return choices


def identity(choice):
    return {k: choice[k] for k in ("engine", "account", "model")}


def recommended(root, cfg, role, choices):
    key = ROLES[role]
    name = thread.setting(root, key, None) or thread.setting(root, "engine", "codex")
    aid = thread.setting(root, key + "_profile", "") if name == "api" else accounts.chosen(name) if name in accounts.NAMES else ""
    candidates = [p for p in choices if p["engine"] == name and p["account"] == aid]
    for preferred in PREFERENCE[role]:
        for p in candidates:
            if preferred in (p["id"], p["model"]):
                return identity(p)
    # An API profile already has a user-selected and tested model.
    if name == "api" and len(candidates) == 1:
        return identity(candidates[0])
    return None


def view(root, cfg):
    choices = options(root, cfg)
    saved = {r: thread.setting(root, "task_model:" + r, None) for r in ROLES}
    return {"mode": mode(root), "choices": choices, "manual": {r: bool(v) for r, v in saved.items()},
            **{role: saved[role] or recommended(root, cfg, role, choices)
               for role in ROLES}}


def overrides(root):
    import json
    from contextlib import closing
    with closing(database.open(root, "xinxiang")) as db:
        return {key.removeprefix("task_model:item:"): json.loads(value) for key, value in
                db.execute("SELECT key, value FROM settings WHERE key GLOB 'task_model:item:*' AND value != 'null'")}


def select(root, cfg, role, value, rid=""):
    if role not in ROLES or (rid and role != "execute"):
        raise ValueError("请选择规划用或执行用模型。")
    if value is not None:
        from .modelnames import efforts
        if not isinstance(value, dict) or not all(isinstance(value.get(k), str) for k in ("engine", "account", "model")):
            raise ValueError(UNAVAILABLE)
        if not any(identity(p) == identity(value) and p["available"] for p in options(root, cfg)):
            raise ValueError(UNAVAILABLE)
        effort = value.get("effort")
        if effort and effort not in efforts(value["engine"], value["model"]):
            raise ValueError("这个模型不支持所选推理强度。")
        value = {**identity(value), **({"effort": effort} if effort else {})}
    thread.set_setting(root, "task_model:item:" + rid if rid else "task_model:" + role, value)


def resolve(root, cfg, role, base, rid=""):
    """Legacy engine/one-item assignments stay effective until the owner selects a task model."""
    value = thread.setting(root, "task_model:item:" + rid, None) if rid else None
    if not value and rid and (thread.setting(root, "ai:for", {}) or {}).get(rid):
        return base, cfg
    choices = options(root, cfg)
    value = value or thread.setting(root, "task_model:" + role, None) or recommended(root, cfg, role, choices)
    if not value:
        return base, cfg
    if not any(identity(p) == identity(value) and p.get("available", True) for p in choices):
        raise ModelUnavailable(role, value)
    from .engines import run_class
    name, aid = value["engine"], value["account"]
    if value.get("effort"):
        cfg = cfg.model_copy(update={"worker_effort": value["effort"]})
    if name == "api":
        return run_class(name), api_profiles.profile_config(cfg, aid)
    return run_class(name), cfg.model_copy(update={modelcheck.FIELD[name]: value["model"],
                                                  "task_account_engine": name, "task_account": aid})
