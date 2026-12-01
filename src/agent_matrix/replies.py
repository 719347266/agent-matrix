"""Owner-reviewed drafts. Only source evidence can supply a recipient or destination."""
from datetime import datetime
import json
import os
from pathlib import Path
import re
from urllib.parse import quote, urlencode
from uuid import uuid4

from . import requesters
from .models import MatrixError
from .state import exclusive_lock
from .timeutil import TZ

NOTICE = "notify"
MAX_TEXT = 2000


def _path(root, rid, slot=""):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", str(rid or "")) or slot not in ("", NOTICE):
        raise MatrixError("事项编号不对。")
    return Path(root) / "state/replies" / f"{rid}{'.notify' if slot else ''}.json"


def get(root, rid, slot=""):
    try:
        return json.loads(_path(root, rid, slot).read_text(encoding="utf-8"))
    except (FileNotFoundError, MatrixError):
        return None


def _lock(root, rid):
    return exclusive_lock(_path(root, rid).parent / ".locks" / rid, wait=2)


def _write(root, rid, entry, slot=""):
    path = _path(root, rid, slot)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(entry, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _same_destination(entry, fact):
    return (fact and entry.get("recipient") == fact["id"]
            and entry.get("route") == fact["route"] and entry.get("evidence") == fact["evidence"])


def _now():
    return datetime.now(TZ).isoformat(timespec="seconds")


def instructions(root, rid):
    fact = requesters.eligible(root, rid) if rid else None
    if not fact:
        return "这件事没有需要回复的发起人。只交付给本人，省略 reply 和 notify，也不要建议联系别人。"
    slot = "notify" if fact.get("notify") else "reply"
    return (f"收进时核实的发起人和等答复的原话：{json.dumps([fact['name'], fact['evidence']], ensure_ascii=False)}。"
            f"只可写 {slot}，格式 " + json.dumps({"recipient": fact["id"], "text": "结果正文"}, ensure_ascii=False)
            + "。只写本人会说的简短结果，不写称呼、步骤、内部文件名或转告其他人。")


def save(root, rid, draft, slot="", *, delivery_url=None):
    fact = requesters.eligible(root, rid)
    if not fact or slot != (NOTICE if fact.get("notify") else "") or not isinstance(draft, dict):
        return None
    if set(draft) != {"recipient", "text"} or draft["recipient"] != fact["id"]:
        return None
    text = draft["text"].strip() if isinstance(draft["text"], str) else ""
    if not text or len(text) > MAX_TEXT or re.match(r"^(?:@|<@|(?:Hi|Dear|你好)[ ,，：:])", text, re.I):
        return None
    # No name-prefixed addresses: the card supplies the recipient from the source.
    if re.match(r"^[\u3400-\u9fffA-Za-z· ]{2,8}[，,:：]", text) and not text.startswith(("已", "排期", "结果", "链接", "附件", "时间")):
        return None
    if delivery_url and re.match(r"^https?://", delivery_url) and delivery_url not in text:
        text += "\n" + delivery_url
    with _lock(root, rid):
        old = get(root, rid, slot)
        if old and old.get("status") != "draft":
            return None
        entry = {"text": text, "recipient": fact["id"], "name": fact["name"] or "发起人",
                 "route": fact["route"], "evidence": fact["evidence"], "status": "draft", "version": uuid4().hex, "at": _now()}
        _write(root, rid, entry, slot)
        return entry


def _record(root, rid, entry, slot, text):
    from . import activity, thread
    try:
        thread.add(root, rid, "system", "outgoing_" + (slot or "reply"), text,
                   dedupe="outgoing:" + (slot or "reply") + ":" + entry["status"] + ":" + entry["version"])
        activity.log(root, "send", text.split(" · ", 1)[0], status="ok")
    except Exception as exc:
        # The durable send/discard receipt is already saved. Never replay a send to repair a timeline entry.
        activity.swallowed(root, "replies.record", exc)


def discard(root, rid, slot="", *, version=None):
    with _lock(root, rid):
        entry = get(root, rid, slot)
        if not entry or entry["status"] not in ("draft", "unconfirmed") or (version is not None and version != entry.get("version")):
            return False
        entry = {**entry, "status": "dropped", "decided_at": _now()}
        _write(root, rid, entry, slot)
        _record(root, rid, entry, slot, "已决定不发群通知" if slot else "已决定不用回复 " + entry["name"])
    return True


def _lark(root, config, route, text, key):
    from .feishu import Feishu
    return Feishu(config, root)._exec(["im", "+messages-reply", "--message-id", route["message_id"], "--content",
                                      json.dumps({"text": text}, ensure_ascii=False), "--msg-type", "text",
                                      "--idempotency-key", key, "--as", "user", "--format", "json"]).get("message_id")


def _task(root, config, route, text, key):
    from .feishu import Feishu
    data = Feishu(config, root)._exec(["task", "+comment", "--task-id", route["task_id"], "--content",
                                      text, "--as", "user", "--format", "json"])
    return (data.get("comment") or data).get("id")


def _slack(root, config, route, text, key):
    from .sources import slack
    if not slack.token(config):
        raise MatrixError("请先连接 Slack。")
    return slack.post(slack.token(config), "chat.postMessage", channel=route["channel"],
                      thread_ts=route.get("thread_ts"), text=text)["ts"]


def _wecom(root, config, route, text, key):
    from .sources import wecom
    data = wecom.call(wecom.binary(config), "message", "send", body={
        "chat_id": route["chat_id"], "msg_type": "text", "text": {"content": text}})
    return data.get("msgid") if isinstance(data, dict) else None


def _ding(root, config, route, text, key):
    from .sources import dingtalk
    data = dingtalk.call(dingtalk.binary(config), "chat", "+messages-reply", "--message-id", route["message_id"],
                         "--as", "user", "--content", text, "--idempotency-key", key, "--wait-delivery")
    if data.get("deliveryStatus") in ("unknown", "failed"):
        raise MatrixError("钉钉尚未确认送达，请核对原消息。")
    return data.get("messageId")


def _jira(root, config, route, text, key):
    from .sources import jira
    body = {"type":"doc", "version":1, "content":[{"type":"paragraph", "content":[{"type":"text", "text":text}]}]}
    return jira.call(config, "POST", "/rest/api/3/issue/" + quote(route["issue"], safe="") + "/comment", {"body": body})["id"]


def _telegram(root, config, route, text, key):
    from .sources import telegram
    if not telegram.token(config):
        raise MatrixError("请先连接电报。")
    params = {"chat_id": route["chat_id"], "text": text, "reply_parameters": {"message_id": route["message_id"]}}
    if route.get("business"):
        params["business_connection_id"] = route["business"]
    return telegram._call(telegram.token(config), "sendMessage", params)["message_id"]


# Label, required provider identifiers, delivery adapter. Unregistered sources remain copyable.
CHANNELS = {
    "lark": ("发到飞书私聊", ("message_id",), _lark),
    "feishu_task": ("回复到飞书任务", ("task_id",), _task),
    "jira": ("回复到 Jira 工单", ("issue",), _jira),
    "slack": ("回复到 Slack 原消息", ("channel",), _slack),
    "wecom": ("发到企业微信原会话", ("chat_id",), _wecom),
    "dingtalk": ("回复到钉钉原消息", ("message_id",), _ding),
    "telegram": ("通过电报机器人回复", ("chat_id", "message_id"), _telegram),
    "mail": ("在邮件中回复", ("address",), None),
}


def connected(kind, config):
    from .itemstore import reads_feishu
    from .sources import jira, slack
    if kind == "jira":
        return jira.connected(config)
    if kind in ("lark", "feishu_task"):
        return reads_feishu(config) and (kind != "feishu_task" or config.feishu_tasks_enabled)
    if kind == "slack":
        return bool(slack.token(config))
    return getattr(config, kind + "_enabled", True)


def capability(route, config=None):
    cap = CHANNELS.get(route.get("kind"))
    if not cap or not all(route.get(field) for field in cap[1]) or (config and not connected(route["kind"], config)):
        return None
    if route["kind"] == "mail" and not re.fullmatch(r"[\w.+%-]+@[\w.-]+\.[\w-]+", route["address"]):
        return None
    return cap


def view(root, rid, slot="", config=None):
    entry = get(root, rid, slot)
    if not entry:
        return None
    if entry.get("status") not in ("draft", "unconfirmed"):
        return {k: v for k, v in entry.items() if k not in ("route", "evidence", "recipient")}
    fact = requesters.eligible(root, rid)
    if not _same_destination(entry, fact) or bool(slot) != bool(fact.get("notify")):
        return None
    route = fact["route"]
    cap = capability(route, config)
    label = "回复到飞书群聊" if cap and route.get("kind") == "lark" and route.get("group") else cap[0] if cap else None
    display = {**entry, "where": label}
    if cap and route["kind"] == "mail":
        # Mail intake has read-only grants. Open the owner's mail composer, which handles delivery.
        subject = re.sub(r"[\r\n]", " ", route.get("subject", ""))[:200]
        headers = {"subject": subject if subject.lower().startswith("re:") else "Re: " + subject}
        mid = route.get("message_id") or ""
        if re.fullmatch(r"<[^<>\s]+@[^<>\s]+>", mid):
            headers["in-reply-to"] = mid
        display["compose"] = "mailto:" + quote(route["address"], safe="@") + "?" + urlencode(headers, quote_via=quote)
    return {k: v for k, v in display.items() if k not in ("route", "evidence", "recipient")}


def send(root, config, rid, text, slot="", *, version=None):
    with _lock(root, rid):
        entry = view(root, rid, slot, config)
        if not entry or entry["status"] != "draft" or (version is not None and version != entry.get("version")):
            raise MatrixError("这条草稿已处理，或来源无法核实。")
        fact = requesters.eligible(root, rid)
        stored = get(root, rid, slot)
        if not _same_destination(stored, fact):
            raise MatrixError("发起人或原会话发生变化，请刷新。")
        route = fact["route"]
        cap = capability(route, config)
        if not cap or not cap[2]:
            raise MatrixError("请使用草稿卡上的操作。")
        if not isinstance(text, str) or not text.strip() or len(text) > 4096:
            raise MatrixError("请填写 4096 字以内的回复。")
        text = text.strip()
        # Persist the attempt before the external write. A crash or a lost acknowledgement cannot resend it.
        sending = {**stored, "text": text, "status": "unconfirmed"}
        _write(root, rid, sending, slot)
        ref = cap[2](root, config, route, text, ("reply-" + rid)[:50])
        receipt = {**sending, "status": "sent", "sent_at": _now(), "ref": ref}
        _write(root, rid, receipt, slot)
        _record(root, rid, receipt, slot, ("已发出群通知" if slot else "已回复 " + receipt["name"]) + " · " + text)
    return {"ok": True, "where": route["kind"]}
