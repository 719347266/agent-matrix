"""Local source evidence for the person who asked and whether they requested a response."""
from contextlib import closing
import json
import re

from . import db as database
from . import responsibility


# Require words asking for a result back. Being assigned something is not a request for a message.
RETURN = re.compile(r"(?:回复|回覆|通知|告诉|告知|同步|反馈|发|回|交)(?:一下|一份|给)?我"
                    r"(?!们|的|方|同事|老板|朋友|客户|司|公司)|给我(?:发|回)|"
                    r"\b(?:let me know|send (?:it |the .{1,24} )?to me|send me|reply to me|get back to me)\b", re.I)
GROUP = re.compile(r"(?:发|回|同步|通知)(?:到|在|一下)?(?:本群|这个群|群里|本频道)|\b(?:reply|post) (?:in this (?:channel|group)|here)\b", re.I)


def expectation(words, group=False):
    text = re.sub(r'“[^”]*”|「[^」]*」|"[^"]*"|【[^】]*】', '', words or "")
    if re.search(r"不用|不必|不需要|无需|不要|别(?:再)?(?:回|发|通知)|(?:他|她|对方)说|转述|no need|do not|don't", text, re.I):
        return "", False
    for clause in re.split(r"[。；;！!\n]", text):
        in_group = group and GROUP.search(clause)
        if in_group or RETURN.search(clause):
            return clause.strip()[:300], bool(in_group)
    return "", False


def person(raw):
    raw = raw if isinstance(raw, dict) else {}
    return {"id": str(raw.get("id") or raw.get("open_id") or ""), "name": str(raw.get("name") or "")}


def task(task, owner_id):
    creator, assigner = person(task.get("creator")), person(task.get("assigner"))
    author = assigner if assigner["id"] else creator
    # A description written by the creator cannot speak on behalf of a different assigner.
    mine = bool(owner_id and owner_id in (creator["id"], assigner["id"]))
    words = " ".join(str(task.get(key) or "") for key in ("summary", "description"))
    evidence, _ = expectation(words)
    eligible = owner_id and author["id"] and not mine and creator["id"] == author["id"]
    return {"source": "feishu_task", "creator": creator, "assigner": assigner, **author, "self": mine,
            "evidence": evidence if eligible else "", "route": {"kind": "feishu_task", "task_id": task["guid"]}}


def chat(config, action, message, direction):
    mid = message["message_id"]
    src = mid.partition(":")[0]
    source = "feishu" if mid.startswith("om_") else "slack" if ".slack.com/archives/" in mid else src
    meta = message.get("source_metadata") or {}
    # Some readers supply display names only. In that case identify the speaker of THIS message;
    # a namesake in the address book must never become a destination.
    name = message.get("sender_name") or ""
    sender_id = meta.get("sender_id") or message.get("sender_id") or ""
    if sender_id == name or (not sender_id and name):
        sender_id = mid
    sender = {"id": str(sender_id), "name": name}
    own_names = {n for n in [config.owner_name, *config.owner_aliases, "我", "本人"] if n}
    mine = direction == "本人发出" or sender["name"] in own_names or bool(config.owner_open_id and config.owner_open_id == sender["id"])
    asked = ((action.basis or action.wechat_basis) == "对方交办" and action.owner_name == config.owner_name
             and direction == "他人发出" and not mine and meta.get("identity_known", True)
             and responsibility.request_to_recipient(message["text"], action.commitment_phrase))
    group = message.get("chat_mode") == "group"
    quote, notify = expectation(action.quote, group)
    if not asked or not quote or quote not in message["text"] or not expectation(message["text"], group)[0]:
        quote, notify = "", False
    route = dict(meta.get("route") or {})
    if source == "feishu" and not config.owner_open_id:
        quote, notify = "", False
    if source == "feishu" and re.fullmatch(r"om_[\w-]+", mid):
        route = {"kind": "lark", "message_id": mid, "group": group}
    if source == "wecom" and group and not notify:
        # The reader currently lists group conversations. Plain send to a whole group is
        # allowed only when that audience was explicitly requested.
        route = {"kind": "wecom", "chat_id": meta["direct_user"]} if meta.get("direct_user") else {}
    if source == "slack":
        match = re.fullmatch(r"https://[\w.-]+\.slack\.com/archives/([A-Z0-9]+)/p(\d{10})(\d{6})(?:\?thread_ts=(\d+\.\d+)(?:&[^#\s]*)?)?", mid)
        if match:
            cid, seconds, fraction, parent = match.groups()
            route = {"kind": "slack", "channel": cid, "thread_ts": parent or (None if cid.startswith("D") else seconds+"."+fraction)}
    return {"source": source, "sender": sender, "id": sender["id"] if asked or mine else "",
            "name": sender["name"] if asked or mine else "", "self": mine, "route": route,
            "evidence": quote, "notify": notify, "group_name": message.get("chat_name") if group else None}


def jira(issue, owner_id, assignee, words):
    fields = issue.get("fields") or {}
    reporter = fields.get("reporter") or {}
    creator = fields.get("creator") or {}
    rid = reporter.get("accountId") or ""
    mine = bool(owner_id and owner_id in (rid, creator.get("accountId")))
    evidence, _ = expectation(words)
    return {"source": "jira", "id": rid, "name": reporter.get("displayName") or "", "self": mine,
            "evidence": evidence if owner_id and assignee == owner_id and rid == creator.get("accountId") and not mine else "",
            "route": {"kind": "jira", "issue": issue["key"]}}


def meeting(config, action, speaker):
    mine = speaker in [config.owner_name, *config.owner_aliases] if speaker else False
    local = action.owner_name == config.owner_name and action.executor != "别人"
    named = responsibility.named(action.quote, responsibility.aliases(config.owner_name, config.owner_aliases)) if config.owner_name else False
    # someone else said it and it is the owner's: asked of the owner when they are named, or the words are a request
    asked = speaker and local and not mine and (named or responsibility.request_to_recipient(action.quote, action.commitment_phrase))
    evidence, _ = expectation(action.quote)
    return {"source": "meeting", "speaker": speaker, "name": speaker if mine or asked else "",
            "id": speaker if mine or asked else "", "self": mine, "route": {},
            "evidence": evidence if asked and not mine else ""}


def remember(root, rid, fact):
    if rid and fact:
        with closing(database.open(root, "xinxiang")) as db, db:
            db.execute("INSERT INTO item_requesters(record_id,fact) VALUES (?,?) "
                       "ON CONFLICT(record_id) DO UPDATE SET fact=excluded.fact "
                       "WHERE item_requesters.fact<>excluded.fact AND "
                       "json_extract(item_requesters.fact,'$.source')=json_extract(excluded.fact,'$.source')",
                       (rid, json.dumps(fact, ensure_ascii=False)))


def eligible(root, rid):
    with closing(database.open(root, "xinxiang")) as db:
        row = db.execute("SELECT fact,participants FROM item_requesters LEFT JOIN item_organization USING(record_id) "
                         "WHERE record_id=?", (rid,)).fetchone()
    if not row:
        return None
    fact = json.loads(row[0])
    if fact.get("self") or not fact.get("evidence") or not fact.get("id"):
        return None
    if row[1] and (not fact.get("name") or json.loads(row[1]).get("initiator") != fact["name"]):
        return None
    return fact
