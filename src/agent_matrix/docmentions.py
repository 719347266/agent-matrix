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
    """The lines of a document that cite the owner: [{line, title, text, by, todo, done, shared, lead}]. A to-do 「标题：内容
    （来自 X）@我」 gives its title, what it asks and who asked; any other line gives its words. shared: it names others too;
    lead: the owner is named first (with several people, the first named is the one who carries it); with: the others
    named, in order."""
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
                    "shared": len(set(cited)) > 1, "lead": cited[0] == owner_id,
                    "with": [n for uid, n in dict.fromkeys(CITE.findall(raw)) if uid != owner_id]})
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

MAYBE = 0.55   # below this a hint is more often wrong than right (12-01/12-02 minutes: 3 right kept, 4 wrong dropped)
SAME_DAY_SAME = 0.65   # at or above (with the same-day 0.15): the same thing as that item, said in its conversation
SAME_MEETING_MINUTES = 10   # the assistant sends a meeting's minutes together; two sent this close, saying the same to-do, are one meeting


def route(root, state, rows, mentions):
    """Each mention to where it belongs. A to-do that is clearly an open item (same title) is said in that item's
    conversation, no second item. The rest of one meeting are offered together, once, in 「可能漏掉的事」, each with the item
    it may be; two minutes of the same meeting (sent together, saying the same to-dos) are one meeting. Left alone: done
    to-dos, lines that only list the owner among others (attendees), and what was already put in front of the owner. A to-do several people share is offered too, saying who leads it.
    Returns {"merged": [(n, title)], "offered": [title], "skipped": n}."""
    from .merge import STRONG, find_same
    from . import thread
    said = {"merged": [], "offered": [], "skipped": 0}
    told = state.get("docmentions:told") or []   # [[title, group, document]]: to-dos already offered or said in an item
    named = {x["url"] for x in mentions if not x["todo"] and x["shared"]}   # minutes with a 会议主题/参会人 line
    todos = []
    for x in mentions:
        if x["done"] or (not x["todo"] and x["shared"]):
            said["skipped"] += 1
        else:
            todos.append(x)
    group = _meetings(todos)
    groups, now = {}, []
    for x in todos:
        key = group[x["url"]]
        before = [t for t, _, url in told if (t == x["title"] and url == x["url"]) or similarity(x["title"], t) >= STRONG]
        twin = [t for t, k, url in now if k == key and url != x["url"] and similarity(x["title"], t) >= 0.5]
        if before or twin:   # said before, or the other minutes of this meeting already say it
            said["skipped"] += 1
            continue
        words = f"{x['title']}：{x['text']}" if x["text"] != x["title"] else x["title"]
        target, _, _ = find_same(rows, x["title"])
        near, score = _nearest(rows, {**x, "words": words})
        same_day = near is not None and str(near.get("创建时间") or "")[:10] == str(x.get("at") or "")[:10] != ""
        if target is None and same_day and score >= SAME_DAY_SAME:
            target = near   # made the day of the meeting and reads the same: the same thing, said there
        if target is not None:
            where = f"「{x['doc']}」" + (f"（{x['via']} {x['at']}）" if x.get("at") else "")
            thread.add(root, target["record_id"], "system", "say",
                       f"文档{where}里 @ 了你" + (f"（{x['by']} 提的）" if x["by"] else "") + f"：{words}\n{x['url']}",
                       dedupe=f"docmention:{x['url']}:{x['title']}")
            said["merged"].append((target.get("编号"), x["title"]))
        else:
            g = groups.setdefault(key, {"docs": [], "todos": []})
            g["todos"].append({**x, "words": words, "maybe": near if score >= MAYBE else None})
        now.append([x["title"], key, x["url"]])
    for x in todos:   # every minutes of the meeting is named with it, the formal one (会议主题) first
        g = groups.get(group[x["url"]])
        if g is not None and x["url"] not in [u for _, u, _ in g["docs"]]:
            g["docs"].append((x["doc"], x["url"], x["meeting"]))
    for key, g in groups.items():
        g["docs"].sort(key=lambda d: d[1] not in named)
        said["offered"].append(_offer(state, key, g))
    state.set("docmentions:told", (told + now)[-500:])
    return said


def _meetings(todos):
    """document → the meeting it belongs to (the first document of it): minutes sent within minutes of each other that
    say the same to-do are one meeting."""
    def minute(at):
        try:
            return datetime.strptime(str(at)[:16], "%Y-%m-%d %H:%M")
        except ValueError:
            return None
    docs = list(dict.fromkeys(x["url"] for x in todos))
    titles = {u: [x["title"] for x in todos if x["url"] == u] for u in docs}
    at = {x["url"]: minute(x.get("at")) for x in todos}
    group = {}
    for k, url in enumerate(docs):
        group[url] = url
        for other in docs[:k]:
            close = at[url] and at[other] and abs((at[url] - at[other]).total_seconds()) <= SAME_MEETING_MINUTES * 60
            if close and any(similarity(a, b) >= 0.5 for a in titles[url] for b in titles[other]):
                group[url] = group[other]
                break
    return group


def similarity(a, b):
    from .merge import similarity as sim
    return sim(a, b)


def _nearest(rows, x):
    """(the open item this to-do reads most like, how alike): items made the day of the minutes (from the meeting's
    transcript, or a task someone gave in it) count for more."""
    best, at = (0.0, None), str(x.get("at") or "")
    for r in rows:
        if any(w in str(r.get("状态") or "") for w in ("完成", "取消")):
            continue
        score = max(similarity(x["title"], r.get("标题")),
                    similarity(x.get("words") or x["title"], f"{r.get('标题') or ''}：{r.get('下一步动作') or ''}"))
        made = str(r.get("创建时间") or "")[:10]
        if at and made == at[:10]:
            score += 0.15   # made the day of the minutes
        best = max(best, (score, r), key=lambda p: p[0])
    return best[1], best[0]


def _together(t):
    """Who else the to-do names: 「（田沐牵头，你也在）」 when someone else is named first, 「（你牵头，和李四一起）」 when the
    owner is."""
    others = "、".join(t.get("with") or [])
    if not t.get("shared") or not others:
        return ""
    return f"（你牵头，和{others}一起）" if t.get("lead", True) else f"（{t['with'][0]}牵头，你也在）"


def _offer(state, key, g):
    """One suggestion for one meeting's (or document's) to-dos for the owner."""
    from . import intake_suggestions
    todos, (doc, url, meeting) = g["todos"], g["docs"][0]
    name = meeting or doc
    lines = [f"{i}. {t['words']}" + (f"（{t['by']} 提）" if t["by"] else "") + _together(t) +
             (f"　可能就是 #{t['maybe'].get('编号')}「{t['maybe'].get('标题')}」" if t["maybe"] is not None else "")
             for i, t in enumerate(todos, 1)]
    title = todos[0]["title"] if len(todos) == 1 else f"「{name[:24]}」里分给你的 {len(todos)} 件事"
    maybe = list(dict.fromkeys(f"#{t['maybe'].get('编号')}" for t in todos if t["maybe"] is not None))
    fields = {"标题": title, "类型": ["临时"], "状态": ["待确认"], "执行方": ["我"], "进度": "0/1 待确认",
              "下一步动作": "\n".join(lines)[:1200], "来源": ["会议" if meeting else "聊天"], "来源链接": url,
              "原话引用": "\n".join(f"[{t['doc']} {t.get('at') or ''} {t['by'] or '文档'}] {t['line']}" for t in todos)[:2000]}
    source = (f"文档「{doc}」" + "".join(f"（和「{d[0]}」是同一场会）" for d in g["docs"][1:]) +
              (f" · {'、'.join(maybe)} 可能已经是其中的事" if maybe else ""))
    intake_suggestions.offer(state, f"docmention:{key}", fields, source)
    return title + (f"（可能已有 {'、'.join(maybe)}）" if maybe else "")


def poll(config, client, state, now):
    """Read and route: the background job (listen)."""
    from .workflow import Gateway
    mentions = feishu(config, client, state, now)
    if not mentions:
        return {"mentions": 0}
    rows = Gateway(client, state).rows()
    out = route(client.root, state, rows, mentions)
    return {"mentions": len(mentions), "merged": len(out["merged"]), "offered": len(out["offered"])}
