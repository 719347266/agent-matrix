"""文档里 @ 我: what a document says to the owner by name — a to-do it assigns to them, a line that @s them — from whatever
reads documents.

A mention is {doc, url, line, title, text, by, at, meeting, todo, done, shared, lead, with}: the document, the line that
names the owner, the to-do's title and what it asks, who it came from, when the owner was told, the meeting when the
document is a meeting's minutes, and who else it names.

Three steps:
- collect: the readers' mentions wait in the state (docmentions:pending). Done to-dos and attendee lists are left out;
  what was already put in front of the owner is not collected again.
- prepare: the waiting ones, meeting by meeting (two minutes of one meeting are one meeting), with the owner's items, for
  an AI to read (drive job 「mentions」, prompts/docmentions.md). Whether a to-do is already an item, is related to one,
  or is new is the AI's reading of what they mean; no similarity score decides it.
- publish: what the AI said, after the facts are checked (every to-do has one place; the items it names exist and are
  not cancelled): a to-do an item already holds is said in that item's conversation, with what is new; the rest are
  offered in 「可能漏掉的事」, one per line of work, never made into an item on their own (the words were written about the
  owner, not by the owner, and an AI wrote most minutes).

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

SAME_MEETING_MINUTES = 10   # the assistant sends a meeting's minutes together; two sent this close, saying the same to-do, are one meeting
RECENT_DONE_DAYS = 14       # done items the AI is shown too: a to-do may be what was just finished


def collect(state, mentions):
    """Keep the readers' mentions until an AI has read them. Returns how many wait now."""
    waiting = state.get("docmentions:pending") or []
    told = {(t[2] if len(t) > 2 else "", t[0]) for t in state.get("docmentions:told") or []}
    have = {(m["url"], m["title"]) for m in waiting}
    for x in mentions:
        if x["done"] or (not x["todo"] and x["shared"]) or (x["url"], x["title"]) in have | told:
            continue   # done, an attendee list, or already waiting or said
        waiting.append(x)
        have.add((x["url"], x["title"]))
    state.set("docmentions:pending", waiting[-300:])
    return len(waiting)


def _meetings(todos):
    """document → the meeting it belongs to (the first document of it): minutes the assistant sent within minutes of each
    other that name the same people for the same to-dos are one meeting (the AI still reads them as it sees fit)."""
    def minute(at):
        try:
            return datetime.strptime(str(at)[:16], "%Y-%m-%d %H:%M")
        except ValueError:
            return None
    docs = list(dict.fromkeys(x["url"] for x in todos))
    at = {x["url"]: minute(x.get("at")) for x in todos}
    who = {u: {x.get("by") for x in todos if x["url"] == u} for u in docs}
    group = {}
    for k, url in enumerate(docs):
        group[url] = url
        for other in docs[:k]:
            close = at[url] and at[other] and abs((at[url] - at[other]).total_seconds()) <= SAME_MEETING_MINUTES * 60
            if close and who[url] & who[other]:
                group[url] = group[other]
                break
    return group


def _one(v):
    return (v[0] if isinstance(v, list) and v else v) or ""


def items_for_ai(rows, now):
    """The owner's items the AI compares with: open or waiting, and done in the last two weeks; never cancelled ones."""
    since = (now - timedelta(days=RECENT_DONE_DAYS)).isoformat()[:10]
    out = []
    for r in rows:
        status = str(_one(r.get("状态")))
        if status == "取消" or (status == "完成" and str(r.get("完成时间") or "")[:10] < since):
            continue
        try:
            n = int(str(r.get("编号")).strip())
        except (TypeError, ValueError):
            continue
        out.append({"n": n, "title": str(_one(r.get("标题")))[:80], "status": status, "who": str(_one(r.get("执行方"))),
                    "next": str(_one(r.get("下一步动作")))[:200], "background": str(_one(r.get("补充材料")))[:300],
                    "source": str(_one(r.get("来源"))), "made": str(r.get("创建时间") or "")[:10]})
    return out


def prepare(state):
    """The waiting to-dos, meeting by meeting, each with an id for the AI to answer with: [{meeting, docs, at, todos}]."""
    waiting = state.get("docmentions:pending") or []
    group = _meetings(waiting)
    groups = {}
    for i, x in enumerate(waiting, 1):
        g = groups.setdefault(group[x["url"]], {"meeting": x["meeting"] or x["doc"], "docs": [], "at": x.get("at") or "", "todos": []})
        if x["doc"] not in [d["title"] for d in g["docs"]]:
            g["docs"].append({"title": x["doc"], "url": x["url"]})
        g["todos"].append({"id": f"t{i}", "title": x["title"], "text": x["text"], "by": x["by"], "doc": x["doc"],
                           "with": x.get("with") or [], "lead": x.get("lead", True), "line": x["line"]})
    return list(groups.values()), {f"t{i}": x for i, x in enumerate(waiting, 1)}


def check(verdict, todo_ids, items):
    """The facts of the AI's answer: each to-do has exactly one place, and the items it names exist and are not cancelled.
    Returns the problem, or "" when it holds."""
    numbers = {i["n"] for i in items}
    seen = []
    if not isinstance(verdict, dict):
        return "docmentions.json 要是一个对象：{\"contained\": [...], \"suggest\": [...]}。"
    for c in verdict.get("contained") or []:
        if not isinstance(c, dict) or c.get("n") not in numbers:
            return f"contained 里的 #{c.get('n') if isinstance(c, dict) else c} 不在 items.json 里（或已取消），只能填里面有的编号。"
        seen.append(c.get("todo"))
    for g in verdict.get("suggest") or []:
        if not isinstance(g, dict) or not str(g.get("title") or "").strip() or not g.get("todos"):
            return "suggest 的每一条都要有 title 和 todos。"
        if g.get("near") is not None and g.get("near") not in numbers:
            return f"suggest 里的 near #{g.get('near')} 不在 items.json 里（或已取消）；没有就填 null。"
        seen += list(g["todos"])
    missing = [t for t in todo_ids if t not in seen]
    extra = [t for t in seen if t not in todo_ids]
    twice = sorted({t for t in seen if seen.count(t) > 1})
    if missing or extra or twice:
        return ("每条待办都要有且只有一个去处（contained 或 suggest）。" + (f"没有去处：{'、'.join(missing)}。" if missing else "")
                + (f"不存在：{'、'.join(extra)}。" if extra else "") + (f"出现了不止一次：{'、'.join(twice)}。" if twice else ""))
    return ""


def publish(root, state, verdict, todos, rows):
    """What the AI said, after check(): each contained to-do said in its item's conversation (with what is new); each
    suggestion offered once. The to-dos stop waiting. Returns {"merged": [(n, title)], "offered": [title]}."""
    from . import thread
    by_n = {}
    for r in rows:
        try:
            by_n[int(str(r.get("编号")).strip())] = r
        except (TypeError, ValueError):
            pass
    said, told = {"merged": [], "offered": []}, state.get("docmentions:told") or []
    for c in verdict.get("contained") or []:
        x, target = todos[c["todo"]], by_n[c["n"]]
        words = f"{x['title']}：{x['text']}" if x["text"] != x["title"] else x["title"]
        where = f"「{x['doc']}」" + (f"（{x['via']} {x['at']}）" if x.get("at") else "")
        new = str(c.get("new_info") or "").strip()
        thread.add(root, target["record_id"], "system", "say",
                   f"文档{where}里 @ 了你" + (f"（{x['by']} 提的）" if x["by"] else "") + f"：{words}"
                   + (f"\n新的信息：{new}" if new else "") + f"\n{x['url']}", dedupe=f"docmention:{x['url']}:{x['title']}")
        said["merged"].append((c["n"], x["title"]))
        told.append([x["title"], f"#{c['n']}", x["url"]])
    for g in verdict.get("suggest") or []:
        picked = [todos[t] for t in g["todos"]]
        near = by_n.get(g.get("near")) if g.get("near") is not None else None
        said["offered"].append(_offer(state, g, picked, near))
        told += [[x["title"], "offer", x["url"]] for x in picked]
    done = {(x["url"], x["title"]) for x in todos.values()}
    state.set("docmentions:pending", [m for m in state.get("docmentions:pending") or [] if (m["url"], m["title"]) not in done])
    state.set("docmentions:told", told[-500:])
    return said


def _together(t):
    """Who else the to-do names: 「（田沐牵头，你也在）」 when someone else is named first, 「（你牵头，和李四一起）」 when the
    owner is."""
    others = "、".join(t.get("with") or [])
    if not t.get("shared") or not others:
        return ""
    return f"（你牵头，和{others}一起）" if t.get("lead", True) else f"（{t['with'][0]}牵头，你也在）"


def _offer(state, g, todos, near):
    """One suggestion for one line of work: the AI's title, each to-do on its own line (who asked, who leads), the item it
    may continue."""
    from . import intake_suggestions
    lines = [f"{i}. {t['title']}：{t['text']}" + (f"（{t['by']} 提）" if t["by"] else "") + _together(t) for i, t in enumerate(todos, 1)]
    docs = list(dict.fromkeys(t["doc"] for t in todos))
    title = str(g["title"]).strip()[:40]
    fields = {"标题": title, "类型": ["临时"], "状态": ["待确认"], "执行方": ["我"], "进度": "0/1 待确认",
              "下一步动作": "\n".join(lines)[:1200], "来源": ["会议" if todos[0]["meeting"] else "聊天"], "来源链接": todos[0]["url"],
              "原话引用": "\n".join(f"[{t['doc']} {t.get('at') or ''} {t['by'] or '文档'}] {t['line']}" for t in todos)[:2000]}
    hint = f" · 可能接着 #{near.get('编号')}「{_one(near.get('标题'))}」" if near is not None else ""
    source = f"文档「{docs[0]}」" + "".join(f"（和「{d}」是同一场会）" for d in docs[1:]) + hint
    key = "docmention:" + todos[0]["url"] + ":" + "|".join(sorted(t["title"] for t in todos))[:200]
    intake_suggestions.offer(state, key, fields, source)
    return title + (f"（可能接着 #{near.get('编号')}）" if near is not None else "")


def poll(config, client, state, now):
    """Read: the background job (listen). The mentions wait for an AI to read them (drive job 「mentions」)."""
    mentions = feishu(config, client, state, now)
    return {"mentions": len(mentions), "waiting": collect(state, mentions) if mentions else len(state.get("docmentions:pending") or [])}
