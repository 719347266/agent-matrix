"""Jira issues assigned to the owner (and to the people the owner follows) → the task table. Pure code, no model.

- Every open issue (statusCategory != Done) assigned to the owner → one row (executor 我, source Jira, link back).
- One assigned to a followed person (config.jira_others) → a row with executor 别人, the name in front of the title.
- One nobody has taken yet in a watched project (config.jira_unassigned_projects), still in a 待办 status → a row
  waiting for the owner's yes. "Taken" is 经办人, or the field set in config.jira_owner_field (e.g. Issue Owner).
- The issue moves to a Done status in Jira → the row becomes 完成.
- The issue's description, translated into Chinese (translator passed in by the caller), goes into 原话引用 (shown under 来源).
- A row the owner set to 卡住 (受阻): the first round after that remembers the issue's status and the last comment
  someone else left; when either changes, the row goes back to 待确认 and the owner is told.
- The issue's comments go into the item's conversation (「Sherm · Jira」), read again only when the issue changed.
- A row the owner finished (完成) while the issue is still open in Jira: someone else's comment written after that
  is read by the AI the caller passes in (judge): a new problem, or the old one not solved → reopened (待确认) and the
  owner is told why; thanks, a confirmation, a closing note → stays 完成, the judgment said in the conversation.
  No judge, or it fails → reopened, as before: better one look too many than a problem missed. 取消 rows stay closed.
- Read only: nothing is ever written back to Jira.
Auth: Jira Cloud site + account email + API token (id.atlassian.com/manage-profile/security/api-tokens).
"""
import base64
from hashlib import sha1
import json
from urllib.error import HTTPError
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen

from .. import activity
from ..models import MatrixError, intake

OPEN_JQL = "assignee = currentUser() AND statusCategory != Done ORDER BY updated DESC"
FIELDS = ["summary", "duedate", "status", "assignee", "project", "description", "updated", "creator", "reporter"]


def _owner_field(config):
    return (config.jira_owner_field or {}).get("id") or ""


def _extra(config):
    """Fields read on top of FIELDS: the owner field and the ones shown in the title."""
    ids = [_owner_field(config)] + [x["id"] for x in config.jira_title_fields]
    return list(dict.fromkeys(i for i in ids if i))


BLANK = {"", "n/a", "na", "tbd", "none", "-"}


def _labels(issue, config):
    """Values of the title fields, one per field name (same-named fields: the first filled one)."""
    f, out = issue.get("fields") or {}, {}
    for x in config.jira_title_fields:
        v = f.get(x["id"])
        v = v.get("value") or v.get("name") if isinstance(v, dict) else v
        if x["name"] not in out and isinstance(v, (str, int, float)) and str(v).strip().lower() not in BLANK:
            out[x["name"]] = str(v).strip()
    return list(out.values())


def open_jql(config):
    ids = [o["id"] for o in config.jira_others if o.get("id")]
    projects, owner = config.jira_unassigned_projects, _owner_field(config)
    if not ids and not projects and not owner:
        return OPEN_JQL
    people = ", ".join(["currentUser()"] + [json.dumps(i) for i in ids])
    cf = f"cf[{owner.rsplit('_', 1)[-1]}]" if owner else ""
    who = [f"assignee in ({people})"] + ([f"{cf} in ({people})"] if cf else [])
    if projects:
        nobody = f"{cf} is EMPTY" if cf else "assignee is EMPTY"
        who.append(f'(project in ({", ".join(json.dumps(p) for p in projects)}) AND {nobody} AND statusCategory = "To Do")')
    return f"({' OR '.join(who)}) AND statusCategory != Done ORDER BY updated DESC"


def _handler(issue, config):
    """Who took the issue: the owner field when it is set and filled; else, in a watched project with that field,
    nobody; else 经办人. A user dict, or None."""
    f = issue.get("fields") or {}
    owner = _owner_field(config)
    if owner and isinstance(f.get(owner), dict):
        return f[owner]
    if owner and (f.get("project") or {}).get("key") in set(config.jira_unassigned_projects):
        return None
    return f.get("assignee") or None


def _nobody(issue, config):
    """Nobody has taken it yet, in a project the owner watches for that."""
    f = issue.get("fields") or {}
    return _handler(issue, config) is None and (f.get("project") or {}).get("key") in set(config.jira_unassigned_projects)


def _other(issue, config):
    """The followed person who took this issue, or None when it is the owner's (or nobody's)."""
    aid = (_handler(issue, config) or {}).get("accountId")
    return next((o for o in config.jira_others if aid and o.get("id") == aid), None)


class JiraHTTPError(MatrixError):
    def __init__(self, message, status):
        super().__init__(message)
        self.status = status


def site_url(site):
    site = (site or "").strip().rstrip("/")
    if site and "://" not in site:
        site = "https://" + site
    host = urlparse(site).hostname or ""
    if not host:
        raise MatrixError("Jira 地址不对，填成 https://你的公司.atlassian.net 这样。")
    return "https://" + host


def call(config, method, path, body=None):
    auth = base64.b64encode(f"{config.jira_email}:{config.jira_token}".encode()).decode()
    req = Request(site_url(config.jira_site) + path, method=method,
                  data=json.dumps(body).encode() if body is not None else None,
                  headers={"Authorization": "Basic " + auth, "Accept": "application/json", "Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=30) as resp:
            return json.load(resp)
    except HTTPError as exc:   # status only, never the token
        why = {401: "邮箱或 API Token 不对", 403: "这个账号没有权限",
               404: "没找到（站点地址不对，或这个单子不在了）"}.get(exc.code, f"HTTP {exc.code}")
        raise JiraHTTPError(f"Jira {path.split('?')[0]} 失败：{why}", exc.code) from None


def search(config, jql, *, api=call):
    issues, token = [], None
    while True:
        body = {"jql": jql, "fields": FIELDS + _extra(config), "maxResults": 100, **({"nextPageToken": token} if token else {})}
        data = api(config, "POST", "/rest/api/3/search/jql", body)
        issues += data.get("issues") or []
        token = data.get("nextPageToken")
        if data.get("isLast", True) or not token:
            return issues


def connected(config):
    return bool(config.jira_site and config.jira_email and config.jira_token)


def fields_for(issue, config):
    f = issue.get("fields") or {}
    other = _other(issue, config)
    tag = other["name"] + " · " if other else "没人领 · " if _nobody(issue, config) else ""
    labels = "".join(f"[{v}]" for v in _labels(issue, config))
    title = " ".join(f"{tag}{labels} {issue['key']} {f.get('summary') or ''}".split())[:60]
    out = {"标题": title, "执行方": ["别人" if other else "我"], "状态": ["未开始"], "进度": "0/1 未开始",
           "负责人": [{"id": config.owner_open_id}], "来源": ["Jira"], "类型": ["临时"],
           "来源链接": f"{site_url(config.jira_site)}/browse/{issue['key']}"}
    if f.get("duedate"):
        out["截止日"] = f["duedate"] + " 00:00"
    return out


def plain(node):
    """Jira's description (Atlassian document format, or plain text on old issues) → plain text."""
    if isinstance(node, str):
        return node
    if not isinstance(node, dict):
        return ""
    kind = node.get("type")
    if kind == "text":
        return node.get("text") or ""
    if kind == "hardBreak":
        return "\n"
    if kind in ("mention", "emoji", "status"):
        return (node.get("attrs") or {}).get("text") or ""
    if kind in ("inlineCard", "blockCard"):
        return (node.get("attrs") or {}).get("url") or ""
    inner = "".join(plain(c) for c in node.get("content") or [])
    return inner + "\n" if kind in ("paragraph", "heading", "listItem", "codeBlock", "blockquote", "tableRow") else inner


def _original(issue):
    f = issue.get("fields") or {}
    body = "\n".join(line.rstrip() for line in plain(f.get("description")).splitlines() if line.strip())
    return f"{f.get('summary') or ''}\n\n{body}"[:3000] if body else ""


TRANSLATE_PER_ROUND = 10
TRANSLATE_RETRY_MINUTES = 60


def _translations(root, state, now, issues, *, translate):
    """Translations for these issues (newest first, a handful per round); {} without a translator or while a failed
    try is cooling down. The translator ({key: text} → {key: 中文}) comes from the caller: this layer runs no AI."""
    if translate is None:
        return {}
    texts = {i["key"]: t for i in issues if (t := _original(i))}
    texts = dict(list(texts.items())[:TRANSLATE_PER_ROUND])
    failed = state.get("jira:translate-failed")
    if not texts or failed and now.isoformat() < failed:
        return {}
    try:
        return translate(root, texts)
    except Exception as exc:   # no AI set up, a timeout …: the sync itself goes on
        from datetime import timedelta
        state.set("jira:translate-failed", (now + timedelta(minutes=TRANSLATE_RETRY_MINUTES)).isoformat())
        activity.swallowed(root, "sources.jira.translate", exc)
        return {}


def sync(config, client, state, now, *, api=call, translate=None, judge=None):
    if not connected(config):
        return "no_token"
    from ..brief_migration import single
    from ..itemstore import feishu_free
    from ..merge import find_same, merge_into
    from ..workflow import Gateway, ensure_options
    if not state.get("jira:source-option") and not feishu_free(config):
        ensure_options(client, state, "来源", ["Jira"])
        state.set("jira:source-option", True)
    gateway = Gateway(client, state)
    rows = gateway.rows()
    by_key = {str(r.get("去重键") or "")[5:]: r for r in rows if str(r.get("去重键") or "").startswith("jira:")}
    others = [r for r in rows if not str(r.get("去重键") or "").startswith("jira:")]   # two issues are never one thing
    created, merged, completed, created_ids, woken = [], [], [], [], []
    open_issues = {i["key"]: i for i in search(config, open_jql(config), api=api)}
    tracked = {k: r for k, r in by_key.items()
               if single(r.get("状态")) not in {"完成", "取消"} and single(r.get("执行方")) in {"我", "别人"}}
    fresh = [i for k, i in open_issues.items() if k not in by_key and not state.get("jira:merged:" + k)]
    untranslated = [open_issues[k] for k, r in tracked.items() if k in open_issues and not r.get("原话引用")]
    chinese = _translations(client.root, state, now, fresh + untranslated, translate=translate)
    for issue in open_issues.values():
        key = issue["key"]
        from .. import requesters
        fact = requesters.jira(issue, state.get("jira:account"), (_handler(issue, config) or {}).get("accountId"),
                               _original(issue) or str((issue.get("fields") or {}).get("summary") or ""))
        if key in by_key:
            requesters.remember(client.root, by_key[key]["record_id"], fact)
            continue
        if state.get("jira:merged:" + key):
            continue
        summary = (issue.get("fields") or {}).get("summary") or ""
        target, _, _ = find_same(others, summary)
        if target is not None:   # a meeting or chat already brought in the same thing
            merge_into(gateway, target, title=f"{key} {summary}", source="Jira", key="jira-merge:" + key, now=now)
            state.set("jira:merged:" + key, target["record_id"])
            merged.append(key)
            continue
        fields = fields_for(issue, config)
        if chinese.get(key):
            fields["原话引用"] = chinese[key]
        nobody = _nobody(issue, config)
        waits = nobody or (intake(config, "tasks") == "accepted" and fields["执行方"] == ["我"])
        if waits:   # 全自动 (or nobody has it yet): waits for the owner's yes
            fields.update({"状态": ["待确认"], "进度": "0/1 待确认"})
        rid = gateway.create(fields, "jira:" + key, "jira")["record_id_list"][0]
        created.append(key)
        created_ids.append(rid)
        requesters.remember(client.root, rid, fact)
        if waits:
            from ..thread import judge
            judge(client.root, rid, "ask", "Jira 里还没人领的单子，待确认是否接下" if nobody
                  else "Jira 单子已分配给你")
    for key, row in by_key.items():   # whoever does it (an AI's item too)
        if key not in open_issues:
            continue
        theirs = _comments(config, client, state, key, row, open_issues[key], api)
        if why := _reopen(gateway, row, theirs, client.root, judge):
            woken.append((key, row, why))
        elif what := _parked(config, client, state, gateway, key, row, api):   # parked by the owner
            woken.append((key, row, what + "，已贴进对话，还在等你决定"))
    # Rows this sync made and still open (``tracked`` above). Merged rows keep the owner's own judgment.
    closed_rows, edited = [], []
    for key, row in tracked.items():
        if key in open_issues:   # still open and still followed: follow a new title / due date / assignee
            want = fields_for(open_issues[key], config)
            patch = {k: want[k] for k in ("标题", "截止日", "执行方") if want.get(k) and want[k] != row.get(k)}
            if chinese.get(key) and not row.get("原话引用"):   # rows made before translations, or a missed round
                patch["原话引用"] = chinese[key]
            if patch:
                gateway.update(row, patch, f"jira-edit:{row['record_id']}:{sha1(json.dumps(patch, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:10]}", "jira")
                edited.append(key)
            continue
        # dropped out of "open and mine": look at this one issue; a failure skips only it, the next round tries again
        try:
            how = _left(config, state, key, api)
        except MatrixError as exc:
            activity.swallowed(client.root, f"sources.jira.sync {key}", exc)
            continue
        if not how:
            continue
        status, by, why = how
        patch = {"状态": [status], "进度": status}
        if status == "完成":
            patch["完成时间"] = now.isoformat()
        gateway.update(row, patch, f"jira-{'done' if status == '完成' else 'gone'}:{row['record_id']}", "jira")
        (completed if status == "完成" else closed_rows).append(key)
        try:
            from ..thread import closed
            closed(client.root, row["record_id"], "Jira", why)
        except Exception as exc:
            activity.swallowed(client.root, "sources.jira.sync", exc)
    if created:
        _announce(client, state, gateway, created_ids)
    for key, row, what in woken:
        _woke(client, state, key, row, what)
    if created or merged or completed or closed_rows or edited or woken:
        activity.log(client.root, "detect", "Jira：" + "，".join(x for x in [
            f"新增 {len(created)} 件（{'、'.join(created[:5])}）" if created else "",
            f"{len(merged)} 件是已有的事，已关联" if merged else "",
            f"完成 {len(completed)} 件" if completed else "",
            f"{len(closed_rows)} 件不再是你的（改派或删除），已关掉" if closed_rows else "",
            f"{len(edited)} 件标题或截止日在 Jira 里改了，已跟上" if edited else "",
            f"{len(woken)} 件在等或已完成的有了新动静，已放回待确认（{'、'.join(k for k, _, _ in woken[:5])}）" if woken else ""] if x))
    state.set("jira:last-sync", now.isoformat())
    return {"created": len(created), "merged": len(merged), "completed": len(completed),
            "closed": len(closed_rows), "edited": len(edited), "woken": len(woken)}


def _when(text):
    """Jira's time (2026-11-27T14:44:00.000+0800) → the conversation's (local, seconds)."""
    from datetime import datetime
    from ..timeutil import TZ
    try:
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%S.%f%z").astimezone(TZ).isoformat(timespec="seconds")
    except (TypeError, ValueError):
        return None


def _comments(config, client, state, key, row, issue, api):
    """New comments on the issue → the item's conversation, at the time they were written; once each (the comment id).
    Asked only when the issue's 更新时间 moved since the last look, so a quiet issue costs nothing.
    Returns what someone other than the owner wrote in this batch: [(when, who, text)], oldest first ([]: none)."""
    updated = (issue.get("fields") or {}).get("updated") or ""
    mark = f"jira:updated:{key}"
    if not updated or state.get(mark) == updated:
        return []
    theirs = []
    try:
        # ponytail: the newest 50; a thread that grows by more than that between two rounds loses the oldest of them
        got = api(config, "GET", f"/rest/api/3/issue/{key}/comment?orderBy=-created&maxResults=50") or {}
        me = _me(config, state, api)
        from ..thread import add
        for c in reversed(got.get("comments") or []):
            author = c.get("author") or {}
            text = "\n".join(line.rstrip() for line in plain(c.get("body")).splitlines() if line.strip())
            mine = bool(me) and author.get("accountId") == me
            who = "你" if mine else author.get("displayName") or "Jira"
            if not mine and (at := _moment(_when(c.get("created")))):
                theirs.append((at, who, text))
            add(client.root, row["record_id"], "jira", "say", text, driver=f"{who} · Jira", at=_when(c.get("created")),
                url=f"{site_url(config.jira_site)}/browse/{key}?focusedCommentId={c.get('id')}", dedupe=f"jira-comment:{c.get('id')}")
        state.set(mark, updated)
        return theirs
    except Exception as exc:   # comments are extra: a failure never stops the sync, the next round tries again
        activity.swallowed(client.root, f"sources.jira.comments {key}", exc)
        return []


def _moment(value):
    """A time from the table (ISO text, or Feishu's epoch milliseconds) → an aware datetime, or None."""
    from datetime import datetime
    from ..timeutil import TZ
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value / 1000 if value > 1e11 else value, TZ)
        at = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return at if at.tzinfo else at.replace(tzinfo=TZ)
    except (TypeError, ValueError, OSError):
        return None


def _reopen(gateway, row, theirs, root=None, judge=None):
    """完成 in 小清, still open in Jira, and someone else wrote after it was finished → the judge reads those replies.
    A new problem (or no judge, or it fails) → back to 待确认, and why is said in the item's conversation; returns the
    words for the notice. Not one → stays 完成, the judgment said in the conversation; returns None."""
    from ..brief_migration import single
    done = _moment(row.get("完成时间"))
    after = [c for c in theirs if done and c[0] > done]
    if single(row.get("状态")) != "完成" or not after:
        return None
    newest = after[-1][0].isoformat()
    verdict = {"reopen": True, "why": ""}
    if judge is not None and root is not None:
        try:
            got = judge(root, {"title": str(row.get("标题") or ""), "quote": str(row.get("原话引用") or "")[:2000],
                               "replies": [{"who": w, "text": t[:1500]} for _, w, t in after[-10:]]})
            verdict = {"reopen": bool(got.get("reopen", True)), "why": str(got.get("why") or "").strip()[:200]}
        except Exception as exc:   # the AI could not tell: reopen, the owner looks
            activity.swallowed(root, "sources.jira.judge", exc)
    why = verdict["why"]
    if not verdict["reopen"]:
        if root is not None:
            from ..thread import add
            add(root, row["record_id"], "system", "say", f"完成后 Jira 又有新回复，看过了不是新问题{f'（{why}）' if why else ''}，保持完成。",
                dedupe=f"jira-reply-kept:{row['record_id']}:{newest}")
        return None
    gateway.update(row, {"状态": ["待确认"], "进度": "0/1 待确认", "完成时间": None, "交付情况": None, "验收结果": None},
                   f"jira-reopen:{row['record_id']}:{newest}", "jira")
    if root is not None:
        from ..thread import add
        add(root, row["record_id"], "system", "say", f"完成后 Jira 又有新回复{f'：{why}' if why else ''}，重新打开，待你确认。",
            dedupe=f"jira-reopen:{row['record_id']}:{newest}")
    return f"完成后又有新回复{f'（{why}）' if why else ''}，已重新打开"


def _snapshot(config, state, key, api):
    """A parked issue as it is now: its status and the id of the last comment someone other than the owner left."""
    # ponytail: the issue's own comment list (Jira may cap it on very long threads); use /comment?orderBy=-created if that bites
    f = api(config, "GET", f"/rest/api/3/issue/{key}?fields=status,comment").get("fields") or {}
    me = _me(config, state, api)
    theirs = [c for c in (f.get("comment") or {}).get("comments") or [] if (c.get("author") or {}).get("accountId") != me]
    return {"status": (f.get("status") or {}).get("name") or "", "comment": str(theirs[-1].get("id") or "") if theirs else ""}


def _parked(config, client, state, gateway, key, row, api):
    """A row the owner set to 卡住: remember the issue the first time, then compare each round. Something changed →
    it is said in the item's conversation (the reply itself is there already) and the words for the notice come back;
    the row stays 卡住: the owner decides whether to go on (the page marks it 「对方已回复」). Else None. Only the
    owner's own 卡住 (进度 本人挂起): an AI stuck on a question, or a step waiting on an AI child, is left alone."""
    from ..brief_migration import single
    from ..reply import PARKED
    hold = "jira:hold:" + key
    if single(row.get("状态")) != "卡住" or row.get("进度") != PARKED:
        if state.get(hold):
            state.set(hold, None)   # unblocked by hand: the next block takes a fresh look
        return None
    try:
        seen = _snapshot(config, state, key, api)
    except MatrixError as exc:
        activity.swallowed(client.root, f"sources.jira.parked {key}", exc)
        return None
    before = state.get(hold)
    if not before:
        state.set(hold, seen)
        return None
    if seen == before:
        return None
    what = f"状态变成了「{seen['status']}」" if seen["status"] != before.get("status") else "有新回复"   # caller adds the outcome
    tag = sha1(json.dumps(seen, sort_keys=True).encode()).hexdigest()[:10]
    try:
        from ..thread import add
        add(client.root, row["record_id"], "system", "say", f"Jira {what}。这件事还在等，状态没动：看完决定接着做还是继续等。",
            dedupe=f"jira-wake:{row['record_id']}:{tag}")
    except Exception as exc:
        activity.swallowed(client.root, f"sources.jira.parked {key}", exc)
    state.set(hold, None)
    return what


def _woke(client, state, key, row, what):
    """「Jira · #12 LL-1 有新回复，已解除受阻，待确认」, once per change; and the reason shows on the item."""
    from ..brief_migration import number
    from ..delivery import send_once
    try:
        from ..thread import judge
        judge(client.root, row["record_id"], "ask", f"Jira {what}")
        n = number(row["编号"]) if row.get("编号") is not None else None
        text = f"Jira · {f'#{n} ' if n else ''}{key} {what}" + (f"\n回复：展开 {n} 看单子" if n else "")
        tag = "jira-wake-" + sha1(f"{row['record_id']}:{what}:{state.get('jira:last-sync')}".encode()).hexdigest()[:24]
        if hasattr(client, "send_self"):
            send_once(state, tag, lambda: client.send_self(text, tag))
    except Exception as exc:
        activity.swallowed(client.root, "sources.jira.woke", exc)


def _announce(client, state, gateway, record_ids):
    """The same 「新事项」 notice a chat round sends: 「Jira · 新增 2 件：你 #12 #13」, once per batch of issues.
    A notice that cannot go out never undoes the sync."""
    from hashlib import sha256
    from ..brief_migration import number
    from ..delivery import send_once
    try:
        made = [r for r in gateway.rows() if r["record_id"] in set(record_ids)]
        nums = " ".join(f"#{number(r['编号'])}" for r in made if r.get("编号") is not None)
        if not nums:
            return
        waiting = "，待确认是否接下" if any("待确认" in (r.get("状态") or []) for r in made) else ""
        text = f"Jira · 新增 {len(made)} 件：你 {nums}{waiting}\n回复：展开 {nums.split()[0].lstrip('#')} 看单子"
        key = "jira-new-" + sha256(",".join(sorted(record_ids)).encode()).hexdigest()[:24]
        send_once(state, key, lambda: client.send_self(text, key))
    except Exception as exc:
        activity.swallowed(client.root, "sources.jira.announce", exc)


def _me(config, state, api):
    """The owner's Jira accountId (saved by connect; fetched once for a connection made before it was saved)."""
    me = state.get("jira:account")
    if not me:
        me = api(config, "GET", "/rest/api/3/myself").get("accountId")
        state.set("jira:account", me)
    return me


def _left(config, state, key, api):
    """Why an issue is no longer open-and-followed: ("完成"|"取消", by, why), or None when it still is (a race)."""
    try:
        issue = api(config, "GET", f"/rest/api/3/issue/{key}?fields=" + ",".join(["status", "assignee", "project"] + ([_owner_field(config)] if _owner_field(config) else [])))
    except JiraHTTPError as exc:
        if exc.status in (404, 403):
            return "取消", "Jira", "Jira 里这个单子删了，或你已经看不到它"
        raise
    f = issue.get("fields") or {}
    if ((f.get("status") or {}).get("statusCategory") or {}).get("key") == "done":
        return "完成", "Jira", "在 Jira 里改成了完成"
    taken = _handler(issue, config)
    if not taken:
        if (f.get("project") or {}).get("key") in set(config.jira_unassigned_projects):
            return None
        return "取消", "Jira", "没人领，且不再看这个项目没人领的单子"
    me = _me(config, state, api)
    if not me:
        return None   # without the owner's id a reassignment cannot be told apart: close nothing
    if taken.get("accountId") not in {me} | {o.get("id") for o in config.jira_others}:
        return "取消", "Jira", f"在 Jira 里给了{taken.get('displayName') or '别人'}（不在你跟的人里）"
    return None


def _find_user(config, name, api):
    """One Jira user for a name or email the owner typed; several or none → a plain message to type it fully."""
    name = (name or "").strip()
    if not name:
        raise MatrixError("填一个名字或邮箱。")
    found = [u for u in api(config, "GET", "/rest/api/3/user/search?maxResults=20&query=" + quote(name)) or []
             if u.get("accountId") and u.get("accountType", "atlassian") == "atlassian" and u.get("active", True)]
    exact = [u for u in found if name.lower() in {(u.get("displayName") or "").lower(), (u.get("emailAddress") or "").lower()}]
    pick = exact if exact else found
    if len(pick) == 1:
        return pick[0]
    if not pick:
        raise MatrixError(f"Jira 里没找到「{name}」，换成全名或邮箱试试。")
    raise MatrixError(f"「{name}」对上了好几个人：{'、'.join(u.get('displayName') or '?' for u in pick[:5])}，写全名或邮箱。")


def sync_now(root, *, api=call, translate=None, judge=None):
    """The 「立即同步」 button: one sync right away, under the same project lock as the 10-minute timer
    (waits up to 20 s behind a running round)."""
    from datetime import datetime
    from ..config import load
    from ..feishu import Feishu
    from ..state import State, exclusive_lock
    from ..timeutil import TZ
    config = load(root / "config.yaml")
    if not connected(config):
        raise MatrixError("先连接 Jira。")
    with exclusive_lock(root / "state", wait=20):
        state = State(root / "state/state.db")
        try:
            client = Feishu(config, root)
            client.verify_owner(client.auth())   # same check as the timer before it touches the table
            return sync(config, client, state, datetime.now(TZ), api=api, translate=translate, judge=judge)
        finally:
            state.close()


def watch_projects(root, keys, field=None, *, api=call):
    """The projects whose not-yet-taken issues come in (each key checked with Jira first), and optionally the field
    that says who took one (by its name; "" or 经办人 = assignee)."""
    from ..config import load, save
    path = root / "config.yaml"
    config = load(path)
    if not connected(config):
        raise MatrixError("先连接 Jira。")
    wanted = list(dict.fromkeys(k.strip().upper() for k in keys if k and k.strip()))
    for k in wanted:
        try:
            api(config, "GET", f"/rest/api/3/project/{quote(k)}")
        except JiraHTTPError as exc:
            if exc.status in (404, 403):
                raise MatrixError(f"Jira 里没有项目 {k}，或你看不到它。填项目 key（单号前面那段，比如 LGS-123 的 LGS）。") from None
            raise
    config.jira_unassigned_projects = wanted
    if field is not None:
        name = field.strip()
        if name.lower() in {"", "经办人", "assignee"}:
            config.jira_owner_field = {}
        else:
            hit = [x for x in api(config, "GET", "/rest/api/3/field") or [] if (x.get("name") or "").lower() == name.lower()]
            if not hit:
                raise MatrixError(f"Jira 里没有叫「{name}」的字段，照单子页面上显示的名字填。")
            config.jira_owner_field = {"id": hit[0]["id"], "name": hit[0]["name"]}
    save(path, config)
    return {"projects": wanted, "field": config.jira_owner_field.get("name", "")}


def title_fields(root, names, *, api=call):
    """The fields shown in front of item titles, by the names Jira shows (every field with that name)."""
    from ..config import load, save
    path = root / "config.yaml"
    config = load(path)
    if not connected(config):
        raise MatrixError("先连接 Jira。")
    wanted = list(dict.fromkeys(n.strip() for n in names if n and n.strip()))
    all_fields = api(config, "GET", "/rest/api/3/field") or [] if wanted else []
    picked = []
    for name in wanted:
        hit = [x for x in all_fields if (x.get("name") or "").lower() == name.lower()]
        if not hit:
            raise MatrixError(f"Jira 里没有叫「{name}」的字段，照单子页面上显示的名字填。")
        picked += [{"id": x["id"], "name": hit[0]["name"]} for x in hit]
    config.jira_title_fields = picked
    save(path, config)
    return list(dict.fromkeys(x["name"] for x in picked))


def follow(root, name=None, remove=None, *, api=call):
    """Add a person (looked up in Jira by name or email) or remove one (by accountId); returns the list."""
    from ..config import load, save
    path = root / "config.yaml"
    config = load(path)
    if not connected(config):
        raise MatrixError("先连接 Jira。")
    from ..state import State
    others = [o for o in config.jira_others if o.get("id") != remove]
    if name:
        u = _find_user(config, name, api)
        state = State(root / "state/state.db")
        try:
            me = _me(config, state, api)
        finally:
            state.close()
        if u["accountId"] == me:
            raise MatrixError("这是你自己，指派给你的单子本来就会收进来。")
        if all(o["id"] != u["accountId"] for o in others):
            others.append({"id": u["accountId"], "name": u.get("displayName") or name})
    config.jira_others = others
    save(path, config)
    return others



def connect(root, site, email, token, *, api=call):
    """Check the credentials with Jira, then save them to config.yaml. Never echoes the token back."""
    from ..config import load, save
    from ..state import State
    path = root / "config.yaml"
    config = load(path)
    config.jira_site, config.jira_email, config.jira_token = site_url(site), (email or "").strip(), (token or "").strip()
    if not config.jira_email or not config.jira_token:
        raise MatrixError("邮箱和 API Token 都要填。")
    me = api(config, "GET", "/rest/api/3/myself")
    save(path, config)
    who = {"site": config.jira_site, "user": me.get("displayName"), "tail": config.jira_token[-4:]}
    state = State(root / "state/state.db")
    try:
        state.set("jira:identity", who)
        state.set("jira:account", me.get("accountId"))
    finally:
        state.close()
    return who


def disconnect(root):
    from ..config import load, save
    from ..state import State
    path = root / "config.yaml"
    config = load(path)
    config.jira_token = ""
    save(path, config)
    state = State(root / "state/state.db")
    try:
        state.set("jira:identity", None)
        state.set("jira:account", None)
    finally:
        state.close()
