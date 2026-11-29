"""小清的产品助手：本人问「超级清单怎么用 / 在哪设置 / 为什么没收进来」或请小清帮忙改设置时，带上产品说明回答，
并且只通过下面白名单里的设置操作代办。对所有用户开放（不看会员）；会员额度本身照常由 membership 判断。

    topics(text)                    这句话问的是产品的哪几块（空 = 不是产品使用问题，照常走事项对话）
    knowledge(root, config, topics) 交给小清的产品说明：对应模块的 prompts/product/*.md + 这台电脑的现状（不含任何密钥）
    setting(root, config, action, said, pending)
                                    小清写下的 {"type": "setting", ...}：能直接改的改；要确认的先挂起，
                                    本人下一句明确说「确认」且内容一致才改（代码判断，不靠模型自觉）

说明文件按模块放在 prompts/product/，既是小清的知识，也是我们自己维护的产品说明；改功能时一起改。
"""
from datetime import datetime, timedelta
import os
import re

from .timeutil import TZ

MODULES = ("overview", "sources", "ai", "organize", "reminders", "membership", "data", "actions")
# 每块说明对应的词。命中「问法」再加一个产品词，或者命中只会出现在产品问题里的「强词」，才算产品使用问题
_WORDS = {
    "sources": r"接入|连接|连上|来源|数据接入|读不到|收不到|没收进|没进来|同步|微信|飞书|钉钉|企业微信|邮箱|邮件|Jira|Slack|电报|Telegram|会议纪要|录音",
    "ai": r"AI ?引擎|订阅|套餐|API ?Key|按量|供应商|提示词驱动|Claude|ChatGPT|Codex|GPT|Gemini|Cindy|模型|额度用完|换(个|一个)?AI",
    "organize": r"分类|归类|归到|项目|日常工作|个人生活|客户|按联系人|按项目|通讯录|身边的人|未归类",
    "reminders": r"提醒|通知|打扰|免打扰|下班|上班时间|运行时间|早报|晚报|记住的日子|生日|续费",
    "membership": r"会员|Pro|免费版|升级|付费|充值|额度|上限|每月.{0,4}件|30 ?件|两种来源|2 ?种来源",
    "data": r"导出|备份|数据(在|存)|隐私|上传|多维表格|Notion|卸载|更新|新版本|版本|设备|登录|退出登录|注销|反馈|日志",
    "actions": r"帮我(把|设置|设|打开|开|关|关掉|换|改|切)|替我|你来(设置|改|开|关)",
}
_ASK = re.compile(r"怎么|如何|在哪|哪里|哪儿|为什么|为啥|咋|能不能|可不可以|可以.{0,12}吗|是不是|有没有|什么意思|是什么|区别|不同|多少|啥|教我|设置|帮我")
_STRONG = re.compile(r"超级清单|小清.{0,6}(功能|设置|会员|怎么用)|会员|Pro|免费版|升级|API ?Key|订阅套餐|提示词驱动|按量付费|"
                     r"数据接入|AI ?引擎|在哪(里)?(设置|改|开|关|找)|设置(里|页|→)|怎么(接入|连接|导出|备份|升级|设置)")
_ITEM = re.compile(r"#\d{1,5}|\d{1,5}\s*号事项|事项\s*#?\d{1,5}")   # 「#118 怎么改」是事项对话，不是产品问题


def topics(text):
    """The product modules this message asks about; [] when it is ordinary talk about the owner's items."""
    text = " ".join(str(text or "").split())
    if not text:
        return []
    strong = bool(_STRONG.search(text))
    if not strong and (_ITEM.search(text) or not _ASK.search(text)):
        return []
    hits = [m for m, pat in _WORDS.items() if re.search(pat, text, re.I)]
    if not hits and not strong:
        return []
    return ["overview"] + [m for m in MODULES if m in hits and m != "overview"]


def _read(root, name):
    from . import promptfile
    try:
        return promptfile.read(root, f"product/{name}.md").strip()
    except OSError:
        return ""


def windows():
    return os.name == "nt"


def _state(root, config):
    """How this computer is set up now, in plain words (nothing secret: no keys, tokens, addresses)."""
    lines = []
    try:
        from . import membership
        sm = membership.summary(root, config)
        if not windows():
            lines.append(f"- 当前方案：{sm['name']}")
        src = sm["sources"]
        names = [s["name"] + ("" if s["allowed"] else "（超出免费版种类，暂不读取）") for s in src["connected"]]
        lines.append("- 已打开的来源：" + ("、".join(names) or "还没有"))
        if src.get("wechat_locked"):
            lines.append("- 微信：已打开但当前方案不能读取")
        it = sm["intake"]
        if it.get("limit"):
            lines.append(f"- 本月自动收进：{it['used']} / {it['limit']} 件" + ("（已满，新消息先留着）" if it.get("full") else ""))
    except Exception:
        pass
    try:
        from . import thread
        engine = thread.setting(root, "engine", "") or "codex"
        lines.append(f"- 小清用的 AI：{engine}")
    except Exception:
        pass
    lines.append(f"- 收进方式：{ {'all': '全能（AI 自己判断能做的）', 'accepted': '分给我才接', 'manual': '只手动'}.get(getattr(config, 'intake_mode', ''), '默认') }")
    lines.append(f"- 这台电脑：{'Windows' if windows() else 'Mac'}")
    return "\n".join(lines)


def knowledge(root, config, mods):
    """The product notes for these modules plus this computer's setup, to put in front of 小清's answer."""
    parts = [_read(root, m) for m in dict.fromkeys(["overview", *mods, "actions"])]
    head = ("## 产品说明（本人在问超级清单怎么用，或请你帮忙改设置）\n"
            "按下面的说明回答；说明里没有的功能就直说没有，不要编造入口。能代办的设置只走 `setting` 动作，"
            "其余告诉本人在哪里点。")
    if windows():
        head += "\n这台电脑是 Windows 版：不提会员页、升级入口和充值；额度满了只说明到了免费额度、什么会暂停。"
    return "\n\n".join([head, "### 这台电脑现在的设置\n" + _state(root, config), *[p for p in parts if p]])


# ---------- 小清代办的设置 ----------

SOURCE_KEYS = {"feishu_meeting": ("meeting_watch_enabled", "feishu", "飞书会议"),
               "feishu_chat": ("chat_watch_enabled", "feishu", "飞书聊天"),
               "feishu_tasks": ("feishu_tasks_enabled", "feishu", "飞书任务"),
               "wechat": ("wechat_enabled", "wechat", "微信"), "wecom": ("wecom_enabled", "wecom", "企业微信"),
               "dingtalk": ("dingtalk_enabled", "dingtalk", "钉钉"), "mail": ("mail_enabled", "mail", "邮箱")}
INTAKE = {"all": "全能（AI 自己判断能做的事）", "accepted": "分给我才接", "manual": "只手动新建"}
POLL = (1, 5, 10, 15, 30, 60)
CONFIRM = re.compile(r"^\s*(确认|确定|好的?|可以|行|是的?|对|嗯|ok|OK|改吧|去改|就这么(办|改)|没问题|同意)[\s,，。.!！~]*"
                     r"(改|吧|的|呀|啊|了|去改)?[\s,，。.!！~]*$")
PENDING_MINUTES = 30


class Refused(ValueError):
    pass


def _describe(op, args):
    if op == "source":
        return f"{'打开' if args['on'] else '关掉'}「{SOURCE_KEYS[args['kind']][2]}」"
    if op == "intake_mode":
        return f"收进方式改为「{INTAKE[args['value']]}」"
    if op == "main_ai":
        return f"小清用的 AI 换成「{args['value']}」"
    if op == "chat_poll_minutes":
        return f"每 {args['value']} 分钟读一次聊天"
    if op == "owner_name":
        return f"称呼改为「{args['value']}」"
    return op


def _parse(action):
    """(op, args, needs confirmation) from what 小清 wrote; ValueError when it is not one of ours."""
    op = str(action.get("op") or "")
    if op == "source":
        kind = str(action.get("kind") or "")
        if kind not in SOURCE_KEYS:
            raise Refused("不认识这个来源")
        on = bool(action.get("on"))
        return op, {"kind": kind, "on": on}, on   # 打开 = 开始读新的内容：先确认
    if op == "intake_mode":
        value = str(action.get("value") or "")
        if value not in INTAKE:
            raise Refused("收进方式只能是 all / accepted / manual")
        return op, {"value": value}, True
    if op == "main_ai":
        value = str(action.get("value") or "")
        if not re.fullmatch(r"(codex|claude|gemini|cindy|api|api:[\w-]{1,40}|driver:[\w .-]{1,40})", value):
            raise Refused("不认识这个 AI")
        return op, {"value": value}, True   # 可能涉及费用
    if op == "chat_poll_minutes":
        try:
            value = int(action.get("value"))
        except (TypeError, ValueError):
            raise Refused("间隔只能是 " + "、".join(map(str, POLL)) + " 分钟") from None
        if value not in POLL:
            raise Refused("间隔只能是 " + "、".join(map(str, POLL)) + " 分钟")
        return op, {"value": value}, False
    if op == "owner_name":
        value = " ".join(str(action.get("value") or "").split())[:40]
        if not value:
            raise Refused("称呼不能是空的")
        return op, {"value": value}, False
    raise Refused("这项设置要本人在设置页里改")


def _do(root, config, op, args):
    from .config import load, save
    path = root / "config.yaml"
    if op == "source":
        key, kind, name = SOURCE_KEYS[args["kind"]]
        cfg = load(path)
        if args["on"]:
            from . import membership
            ok, why = membership.can_connect(root, cfg, kind)   # 会员额度：后端硬判断，与页面无关
            if not ok:
                raise Refused(why.replace("，升级 Pro 后即可接入", "").replace("，升级 Pro 可接入更多", "") if windows() else why)
        setattr(cfg, key, bool(args["on"]))
        if key == "meeting_watch_enabled" and args["on"] and not cfg.meeting_watch_started_at:
            cfg.meeting_watch_started_at = datetime.now(TZ).replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
        save(path, cfg)
        extra = "" if not args["on"] else "；还没登录过的话，到「设置 → 数据接入」点「接入」完成登录"
        return f"已{_describe(op, args)}{extra}"
    if op == "intake_mode":
        cfg = load(path)
        cfg.intake_mode = args["value"]
        if cfg.intake_mode != "manual":
            cfg.prework_enabled = True
        save(path, cfg)
        if cfg.intake_mode == "all":
            from . import thread
            thread.set_setting(root, "auto_assign", True)
        return f"已把{_describe(op, args)}"
    if op == "main_ai":
        from . import api_profiles
        api_profiles.select_roles(root, ("engine", "engine_sort"), args["value"])   # 供应商没测通会拒绝
        return f"已把{_describe(op, args)}"
    if op == "chat_poll_minutes":
        cfg = load(path)
        cfg.chat_poll_minutes = args["value"]
        save(path, cfg)
        return f"已改为{_describe(op, args)}"
    if op == "owner_name":
        cfg = load(path)
        cfg.owner_name = args["value"]
        save(path, cfg)
        return f"已把{_describe(op, args)}"
    raise Refused("这项设置要本人在设置页里改")


def pending_note(pending, now=None):
    """One line for 小清 when a change waits for the owner's yes (so a bare 「确认」 is understood)."""
    now = now or datetime.now(TZ)
    try:
        if not pending or now - datetime.fromisoformat(pending["at"]) > timedelta(minutes=PENDING_MINUTES):
            return ""
        return (f"## 在等本人确认的设置\n- {_describe(pending['op'], pending['args'])}。本人这句如果是同意，"
                f"就再写一次同样的 setting 动作（{ {'type': 'setting', 'op': pending['op'], **pending['args']} }）；不同意就不写。")
    except (KeyError, TypeError, ValueError):
        return ""


def setting(root, config, action, said, pending, now=None):
    """(result for the reply, the pending change to keep or None). `said` is the owner's latest words this turn;
    `pending` what was waiting for a yes from the turn before."""
    from pathlib import Path
    root = Path(root)
    now = now or datetime.now(TZ)
    op, args, confirm = _parse(action)
    if confirm:
        fresh = bool(pending) and pending.get("op") == op and pending.get("args") == args and \
            now - datetime.fromisoformat(pending.get("at")) <= timedelta(minutes=PENDING_MINUTES)
        if not (fresh and CONFIRM.match(str(said or ""))):
            keep = {"op": op, "args": args, "at": now.isoformat(timespec="seconds")}
            return {"ok": True, "waiting": True, "text": f"等你确认：{_describe(op, args)}。回复「确认」我就改"}, keep
    return {"ok": True, "text": _do(root, config, op, args)}, None
