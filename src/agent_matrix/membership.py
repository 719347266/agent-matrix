"""会员规则（只有免费和 Pro）：来源种类上限、微信仅 Pro、每月自动收进件数。

规则以服务器签名的权益凭证为准（离线沿用凭证的宽限），本机只数数：
  * 来源按「种类」计：飞书（聊天/任务/会议合起来算 1 个）、邮箱、Jira、钉钉、企业微信、Slack、电报各算 1 个，
    同一种来源接多个账号也只算 1 个；微信只有 Pro 能用。
  * 自动收进：AI 从来源收进来的新事项，按自然月、所有来源合计；手动新建、并入已有事项、AI 判断已办完不建的都不计。
计数、选择都按产品账号分开存放；联网时只向服务器补报数字，不报任何内容。
"""
import os

from . import cloudaccount as ca

from .sources import context_auth, context_readers

KIND_ORDER = ["feishu", "mail", "jira", "dingtalk", "wecom", "slack", "telegram", "wechat", *context_readers.LABELS]
KIND_NAMES = {"feishu": "飞书", "mail": "邮箱", "jira": "Jira", "dingtalk": "钉钉", "wecom": "企业微信",
              "slack": "Slack", "telegram": "电报", "wechat": "微信", **context_readers.LABELS}
AUTO_SOURCES = {"chat-review", "feishu-task", "jira"}   # workflow.Gateway.create 的来源标记：AI 从来源自动收进
FILE = "membership.json"


def month(now=None):
    return ca._month(now)


def _uid(root):
    acc = ca.account(root)
    return acc["user_id"] if acc else ""


def _all(root):
    data = ca._read(root, FILE, {}) or {}
    return data if isinstance(data, dict) else {}


def _mine(root):
    return _all(root).get(_uid(root)) or {}


def _update(root, fn):
    with ca._guard(root):
        data = _all(root)
        mine = data.get(_uid(root)) or {}
        fn(mine)
        data[_uid(root)] = mine
        ca._write(root, FILE, data)
        return mine


def limits(root):
    """The plan's membership limits (from the signed credential, else the free plan's): pro = unlimited."""
    lim = ca.limits(root)
    pro = lim.get("plan") != "free"
    return {"plan": "pro" if pro else "free", "name": "Pro" if pro else "免费版", "max_sources": lim.get("max_sources"),
            "wechat_allowed": bool(lim.get("wechat_allowed")), "monthly_auto_items": lim.get("monthly_auto_items")}


def source_kind(kind):
    return "wecom" if kind == "wecom_customers" else kind


def connected(config):
    on = {"feishu": bool(config.meeting_watch_enabled or config.chat_watch_enabled or config.feishu_tasks_enabled),
          "mail": bool(config.mail_enabled), "dingtalk": bool(config.dingtalk_enabled), "wecom": bool(config.wecom_enabled),
          "telegram": bool(config.telegram_enabled and config.telegram_token), "wechat": bool(config.wechat_enabled)}
    on["jira"] = bool(config.jira_site and config.jira_email and config.jira_token)
    on["slack"] = bool(config.slack_token or os.environ.get("SLACK_USER_TOKEN", ""))
    on.update(dict.fromkeys((source_kind(k) for k in context_auth.enabled(getattr(config, "_instance_root", None))), True))
    return [k for k in KIND_ORDER if on.get(k)]


def selection(root, config, lim=None):
    """Which connected source kinds may be read now."""
    lim = lim or limits(root)
    have = connected(config)
    if lim["max_sources"] is None and lim["wechat_allowed"]:
        return {"pro": True, "limit": None, "connected": have, "allowed": have, "locked": [], "wechat_locked": False,
                "selection_required": False}
    eligible = [k for k in have if k != "wechat" or lim["wechat_allowed"]]
    limit = lim["max_sources"]
    default = False
    if limit is None or len(eligible) <= limit:
        allowed, need = eligible, False
    else:
        kept = [k for k in (_mine(root).get("kept") or []) if k in eligible][:limit]
        if len(kept) == limit:
            allowed, need = kept, False
        else:
            # 没选过（或选得不够）：绝不全部停读，先保留最早接入的几种，其余暂停；本人随时可以改选
            order = _first_seen(root, eligible)
            allowed = (kept + [k for k in order if k not in kept])[:limit]
            need, default = True, True
    return {"pro": False, "limit": limit, "connected": have, "allowed": allowed, "locked": [k for k in eligible if k not in allowed],
            "wechat_locked": "wechat" in have and not lim["wechat_allowed"], "selection_required": need, "default_applied": default}


def _first_seen(root, kinds):
    """The connected kinds, earliest first: remembered when a kind was first seen connected (kinds seen together keep
    the usual order)."""
    seen = list(_mine(root).get("order") or [])
    new = [k for k in KIND_ORDER if k in kinds and k not in seen]
    if new and _uid(root) is not None:
        try:
            _update(root, lambda m: m.__setitem__("order", seen + new))
        except OSError:
            pass
    return [k for k in seen + new if k in kinds]


def source_on(root, config, kind):
    """May this source kind be read right now? (Settings are kept either way: nothing is disconnected or deleted.)"""
    if config is None:
        return True
    try:
        return kind in selection(root, config)["allowed"]
    except Exception:
        return True   # a rule that cannot be read never silently stops the work


def windows():
    return ca.windows()


def check_connect(root, config, kind):
    """(ok, code, why) for adding a new source kind. code: "" | "WECHAT_PRO_ONLY" | "SOURCE_LIMIT". The Windows build never
    mentions upgrading or Pro: it only says the current quota does not allow it."""
    kind = source_kind(kind)
    lim = limits(root)
    if kind == "wechat" and not lim["wechat_allowed"]:
        return False, "WECHAT_PRO_ONLY", "当前额度不支持" if windows() else "微信仅 Pro 可用，升级 Pro 后即可接入"
    if lim["max_sources"] is None:
        return True, "", ""
    sel = selection(root, config, lim)
    if kind in sel["connected"]:
        return True, "", ""
    if len([k for k in sel["connected"] if k != "wechat"]) >= lim["max_sources"]:
        return False, "SOURCE_LIMIT", "当前额度不支持" if windows() else f"免费版最多接入 {lim['max_sources']} 种来源，升级 Pro 可接入更多"
    return True, "", ""


def can_connect(root, config, kind):
    """(ok, why) for adding a new source kind."""
    ok, _, why = check_connect(root, config, kind)
    return ok, why


def choose(root, config, kinds):
    lim, kinds = limits(root), [k for k in kinds if k in KIND_NAMES]
    sel = selection(root, config, lim)
    if lim["max_sources"] is not None and len(set(kinds)) > lim["max_sources"]:
        raise ca.CloudError(400, "TOO_MANY", f"免费版最多保留 {lim['max_sources']} 种来源")
    if any(k not in sel["connected"] or k == "wechat" and not lim["wechat_allowed"] for k in kinds):
        raise ca.CloudError(400, "UNKNOWN_SOURCE", "列表已变化，请刷新后重选")
    _update(root, lambda m: m.update(kept=sorted(set(kinds), key=KIND_ORDER.index)))
    return selection(root, config)


# ---------- 自动收进 ----------

def used(root, now=None):
    return int((((_mine(root).get("auto") or {})).get(month(now)) or 0))


def record_auto(root, n=1, now=None):
    def add(m):
        auto = m.setdefault("auto", {})
        auto[month(now)] = int(auto.get(month(now)) or 0) + n
        for old in sorted(auto)[:-6]:
            del auto[old]
    _update(root, add)


def intake_open(root, now=None):
    """Is this month's room for automatic intake left? (Pro: always. Manual adding never asks.)"""
    limit = limits(root)["monthly_auto_items"]
    return limit is None or used(root, now) < limit


def intake_state(root, now=None):
    limit = limits(root)["monthly_auto_items"]
    n = used(root, now)
    return {"limit": limit, "used": n, "full": limit is not None and n >= limit, "month": month(now)}


def notices(root, now=None):
    """80% of the month's automatic intake: said once per plan and month, in 消息 (the existing reminder mechanism)."""
    from . import inbox
    st = intake_state(root, now)
    if not st["limit"] or st["used"] < st["limit"] * 0.8:
        return []
    key = f"quota80:auto_items:{limits(root)['plan']}:{st['month']}"
    told = ca._read(root, "quota_told.json", []) or []
    if key in told:
        return []
    if windows():
        text = (f"本月自动收进已达 {st['used']} / {st['limit']} 件，快到上限了\n"
                + ("已满，新的消息会先留着，下个月自动补上。" if st["full"] else "满了之后自动收进会暂停，手动新建不受影响。"))
    else:
        text = (f"本月自动收进已达 {st['used']} / {st['limit']} 件（免费版），快到上限了\n"
                + ("已满，新的消息会先留着，升级 Pro 后自动补上。" if st["full"] else "满了之后自动收进会暂停，手动新建不受影响。")
                + "可在「设置 → 我的会员」查看。")
    inbox.add(root, key, text, kind="system")
    ca._write(root, "quota_told.json", (told + [key])[-48:])
    return ["auto_items"]


def report(root, config, now=None):
    """Counts only, to the account service, when online. Failures are quiet: the next sync tries again."""
    if not ca.account(root):
        return
    try:
        got = ca.call(root, "POST", "/v1/membership/usage", {"month": month(now), "sources": len(selection(root, config)["allowed"]),
                                                             "auto_items": used(root, now)})
        server = int((got or {}).get("auto_items") or 0)   # 服务器记的只增不减：本机计数被删或改小，这里补回来
        if (got or {}).get("month") == month(now) and server > used(root, now):
            _update(root, lambda m: m.setdefault("auto", {}).__setitem__(month(now), server))
    except Exception:
        pass


def can(root, feature):
    """The one place that says whether a member-only feature may be used now (the answer comes from the signed credential;
    nothing in the page or in local files can raise it). feature: "wechat" | "unlimited_sources" | "unlimited_intake"."""
    lim = limits(root)
    return {"wechat": lim["wechat_allowed"], "unlimited_sources": lim["max_sources"] is None,
            "unlimited_intake": lim["monthly_auto_items"] is None}.get(feature, False)


def integrity(root):
    """Why the membership credential is not in use ("" = fine), for 「设置 → 我的会员」 and the runlog:
    tampered / mismatch / expired / clock / untrusted_key / none."""
    return ca.credential_state(root)[1] if ca.account(root) else ""


def upgrade_info(config):
    """What the upgrade dialog shows for 开通 (no online payment): the WeChat id if one is set, and the shipped QR image."""
    from pathlib import Path
    qr = Path(__file__).resolve().parent / "app/upgrade/wechat-qr.jpg"
    return {"wechat_id": (os.environ.get("UPGRADE_WECHAT_ID") or getattr(config, "upgrade_wechat_id", "") or "").strip(),
            "qr": "/upgrade/wechat-qr.jpg" if qr.is_file() else ""}


def summary(root, config):
    lim = limits(root)
    sel = selection(root, config, lim)
    st = intake_state(root)
    return {"plan": lim["plan"], "name": lim["name"], "max_sources": lim["max_sources"], "wechat_allowed": lim["wechat_allowed"],
            "sources": {"connected": [{"kind": k, "name": KIND_NAMES[k], "allowed": k in sel["allowed"]} for k in sel["connected"]],
                        "detail": [{"kind": k, "name": KIND_NAMES[k], "reading": k in sel["allowed"],
                                    "paused": None if k in sel["allowed"] else ("quota" if windows() else "wechat_pro_only" if k == "wechat" and not lim["wechat_allowed"] else "over_limit")}
                                   for k in sel["connected"]],
                        "choose_count": sel["limit"], "default_applied": sel.get("default_applied", False),
                        "limit": sel["limit"], "selection_required": sel["selection_required"],
                        "wechat_locked": sel["wechat_locked"], "full": bool(sel["limit"] is not None and not sel["selection_required"]
                                                                          and len([k for k in sel["allowed"]]) >= sel["limit"])},
            "intake": st, "windows_edition": windows(),
            **({} if windows() else {"upgrade": upgrade_info(config), "account_id": _uid(root),
                                     "prices": ((ca._read(root, "cache.json", {}) or {}).get("membership") or {}).get("prices") or None})}
