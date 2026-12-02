"""文档里 @ 我: what a document says to the owner by name — a to-do it assigns to them, a line that @s them — from whatever
reads documents.

A mention is {doc, url, line, title, text, by, at, meeting}: the document, the line that names the owner, the to-do's title
and what it asks, who it came from, when the owner was told, and the meeting when the document is a meeting's minutes.

Where it goes (route): the same as an item already open → its background, said in that item's conversation (no second
item); otherwise offered in 「可能漏掉的事」 for the owner to take or leave. Never made into an item on its own: the
words were written about the owner, not by the owner, and an AI wrote most minutes.

Readers (each returns mentions): Feishu — the documents the minutes and Docs assistants send the owner (智能纪要、云文档
提醒), read for lines that cite the owner by id. Another source that can say 「a document mentions you」 adds a reader.
"""
from datetime import datetime, timedelta
import json
import re

NOTICE_BOTS = ("智能纪要助手", "云文档助手")   # Feishu's own assistants: each message points at a document the owner is in
DOC_LINK = re.compile(r"https://[\w.-]+/(?:docx|docs|wiki)/([A-Za-z0-9]{20,})")
TODO = re.compile(r"^\s*[-*]\s*\[( |x|X)\]\s*(.+?)\s*$")
CITE = re.compile(r'<cite[^>]*user-id="([^"]+)"[^>]*user-name="([^"]*)"[^>]*>(?:</cite>)?')
FROM = re.compile(r"（来自([^）]{1,40})）\s*$")
MINUTES = re.compile(r"^智能纪要[:：]\s*(.+?)(?:\s+\d{4}年\d{1,2}月\d{1,2}日)?$")


def owner_lines(markdown, owner_id):
    """The lines of a document that cite the owner: [{line, title, text, by, todo, done}]. A to-do 「标题：内容（来自 X）@我」
    gives its title, what it asks and who asked; any other line gives its words."""
    out = []
    for raw in str(markdown or "").splitlines():
        cited = [uid for uid, _ in CITE.findall(raw)]
        if owner_id not in cited:
            continue
        words = re.sub(r"<[^>]+>", "", CITE.sub("", raw)).strip()
        todo = TODO.match(words)
        body = todo.group(2) if todo else words.lstrip("-*> ").strip()
        by = FROM.search(body)
        body = FROM.sub("", body).strip()
        title, _, text = body.partition("：") if "：" in body[:40] else (body[:40], "", body)
        out.append({"line": re.sub(r"\s+", " ", words)[:300], "title": title.strip()[:60], "text": (text or body).strip()[:300],
                    "by": by.group(1) if by else "", "todo": bool(todo), "done": bool(todo and todo.group(1).lower() == "x"),
                    "shared": len(set(cited)) > 1})
    return out


def doc_title(markdown):
    m = re.search(r"^#\s+(.+)$", str(markdown or ""), re.M)
    if m:
        return m.group(1).strip()
    m = re.search(r"<title>([^<]+)</title>", str(markdown or ""))
    return m.group(1).strip() if m else ""


# ---- Feishu ---------------------------------------------------------------------------------------------------------

def _bot_chats(client, state):
    """chat_id of the assistants' chats with the owner (looked up once a day)."""
    known = state.get("docmentions:bots") or {}
    if known.get("at", "") >= (datetime.now() - timedelta(days=1)).isoformat() and known.get("ids"):
        return known["ids"]
    data = client._exec(["im", "+chat-list", "--as", "user", "--types", "p2p", "--sort", "active_time", "--page-size", "100", "--format", "json"])
    chats = ((data or {}).get("data") or data or {}).get("chats") or []
    ids = {c["chat_id"]: c.get("name") for c in chats if c.get("p2p_target_type") == "bot" and c.get("name") in NOTICE_BOTS}
    state.set("docmentions:bots", {"at": datetime.now().isoformat(), "ids": ids})
    return ids


def feishu(config, client, state, now, hours=48):
    """Mentions of the owner in the documents Feishu's assistants pointed them to since the last look (first look: the
    last two days). Each document read once per notice."""
    owner = config.owner_open_id
    if not owner:
        return []
    since = state.get("docmentions:since") or (now - timedelta(hours=hours)).isoformat(timespec="seconds")
    out, seen = [], set(state.get("docmentions:read") or [])
    for chat_id, name in _bot_chats(client, state).items():
        data = client._exec(["im", "+chat-messages-list", "--as", "user", "--chat-id", chat_id, "--start-time", since,
                             "--order", "asc", "--page-size", "50", "--format", "json"])
        for m in ((data or {}).get("data") or data or {}).get("messages") or []:
            for token in dict.fromkeys(DOC_LINK.findall(str(m.get("content") or ""))):
                if token in seen:
                    continue
                seen.add(token)
                try:
                    got = client._exec(["docs", "+fetch", "--doc", token, "--doc-format", "markdown", "--as", "user", "--format", "json"])
                except Exception as exc:   # one the owner cannot open (deleted, no access): the others are still read
                    skipped = state.get("docmentions:unreadable") or []
                    state.set("docmentions:unreadable", [*skipped, {"doc": token, "why": str(exc)[:120]}][-50:])
                    continue
                text = (((got or {}).get("data") or got or {}).get("document") or {}).get("content") or ""
                try:   # the document's own name: its body starts at the first heading (「总结」), not at its title
                    info = client._exec(["drive", "+inspect", "--url", f"https://feishu.cn/docx/{token}", "--as", "user", "--format", "json"])
                    title = str(((info or {}).get("data") or info or {}).get("title") or "") or doc_title(text) or token
                except Exception:
                    title = doc_title(text) or token
                meeting = (MINUTES.match(title) or [None, ""])[1]
                url = f"https://{config.base_url.split('://')[-1].split('/')[0]}/docx/{token}" if getattr(config, "base_url", "") else token
                for x in owner_lines(text, owner):
                    out.append({**x, "doc": title, "url": url, "at": str(m.get("create_time") or ""), "via": name, "meeting": meeting})
    state.set("docmentions:since", now.isoformat(timespec="seconds"))
    state.set("docmentions:read", sorted(seen)[-500:])
    return out


# ---- where each goes ------------------------------------------------------------------------------------------------

def route(root, state, rows, mentions):
    """Each mention to where it belongs: an open item that is the same thing gets it as background in its conversation;
    the rest are offered in 「可能漏掉的事」. Done to-dos and lines that only list the owner among others (a meeting's
    attendees) are left alone. Returns {"merged": [(n, title)], "offered": [title], "skipped": n}."""
    from .merge import find_same, similarity
    from . import intake_suggestions, thread
    said = {"merged": [], "offered": [], "skipped": 0}
    offered = [x["title"] for x in intake_suggestions.pending(root)]   # two minutes of one meeting say the same to-do twice
    for x in mentions:
        if x["done"] or (not x["todo"] and x["shared"]):
            said["skipped"] += 1
            continue
        if any(similarity(x["title"], t) >= 0.5 for t in offered):
            said["skipped"] += 1
            continue
        where = f"「{x['doc']}」" + (f"（{x['via']} {x['at']}）" if x.get("at") else "")
        words = f"{x['title']}：{x['text']}" if x["text"] != x["title"] else x["title"]
        target, score, _ = find_same(rows, x["title"])
        near = None if target is not None else max(((similarity(x["title"], r.get("标题")), r) for r in rows
                                                     if str(r.get("状态") or "") not in ("['完成']", "['取消']", "完成", "取消")),
                                                    key=lambda p: p[0], default=(0, None))
        if target is not None:
            thread.add(root, target["record_id"], "system", "say",
                       f"文档{where}里 @ 了你" + (f"（{x['by']} 提的）" if x["by"] else "") + f"：{words}\n{x['url']}",
                       dedupe=f"docmention:{x['url']}:{x['title']}")
            said["merged"].append((target.get("编号"), x["title"]))
            continue
        fields = {"标题": x["title"], "类型": ["临时"], "状态": ["待确认"], "执行方": ["我"], "进度": "0/1 待确认",
                  "下一步动作": x["text"][:200], "来源": ["会议" if x["meeting"] else "聊天"], "来源链接": x["url"],
                  "原话引用": f"[{x['doc']} {x.get('at') or ''} {x['by'] or '文档'}] {x['line']}"}
        maybe = near[1] if near and near[0] >= 0.4 else None   # not sure it is the same: the owner says
        source = f"文档「{x['doc']}」" + (f" · 可能就是 #{maybe.get('编号')}「{maybe.get('标题')}」" if maybe is not None else "")
        intake_suggestions.offer(state, f"docmention:{x['url']}:{x['title']}", fields, source)
        said["offered"].append(x["title"] + (f"（可能是 #{maybe.get('编号')}）" if maybe is not None else ""))
        offered.append(x["title"])
    return said


def poll(config, client, state, now):
    """Read and route: the background job (listen)."""
    from .workflow import Gateway
    mentions = feishu(config, client, state, now)
    if not mentions:
        return {"mentions": 0}
    rows = Gateway(client, state).rows()
    out = route(client.root, state, rows, mentions)
    return {"mentions": len(mentions), "merged": len(out["merged"]), "offered": len(out["offered"])}
