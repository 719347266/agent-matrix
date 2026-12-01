"""Read-only provider contracts. Each completed scan is a replacement snapshot, keyed by provider record ID."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
from urllib import error, parse, request
from uuid import UUID

from ..models import MatrixError

LABELS = {
    "google_workspace": "Google Workspace",
    "microsoft_workspace": "Microsoft 365",
    "notion_pages": "Notion",
    "obsidian": "Obsidian",
    "salesforce": "Salesforce",
    "hubspot": "HubSpot",
    "zoho": "Zoho CRM",
    "yuque": "语雀",
    "siyuan": "思源笔记",
    "wecom_customers": "企业微信 · 客户联系",
    "fxiaoke": "纷享销客",
    "xiaoshouyi": "销售易",
    "tencent_meeting": "腾讯会议",
}
ZOHO_DOMAINS = {
    "us": "com",
    "eu": "eu",
    "in": "in",
    "au": "com.au",
    "jp": "jp",
    "ca": "ca",
    "cn": "com.cn",
    "sa": "sa",
}
MAX_RECORDS = 20000


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def exchange(url, *, headers=None, form=None, payload=None):
    body = parse.urlencode(form).encode() if form is not None else None
    headers = {"Accept": "application/json", **(headers or {})}
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode()
        headers["Content-Type"] = "application/json"
    req = request.Request(
        url,
        headers=headers,
        data=body,
    )
    handlers = [NoRedirect()]
    if parse.urlsplit(url).hostname == "127.0.0.1":
        handlers.append(request.ProxyHandler({}))
    try:
        with request.build_opener(*handlers).open(req, timeout=20) as reply:
            raw = reply.read(8_000_001)
            if len(raw) > 8_000_000:
                raise MatrixError("来源返回的数据过大，请缩小授权范围。")
            return json.loads(raw) if raw else {}
    except error.HTTPError as exc:
        exc.close()
        if exc.code in (401, 403):
            raise MatrixError("来源拒绝访问，请核对只读权限或重新授权。") from None
        raise MatrixError(f"来源暂时无法读取（HTTP {exc.code}）。") from None
    except (OSError, ValueError):
        raise MatrixError("未能读取来源，请检查网络后重试。") from None


def query(path, **fields):
    return path + "?" + parse.urlencode(fields)


def row(kind, uid, name, *parts, refs=(), **extra):
    if not uid:
        raise MatrixError("来源返回了一条缺少标识的记录。")
    return {
        "id": f"{kind}:{uid}",
        "kind": kind,
        "name": str(name or "无标题")[:240],
        "text": "\n".join(str(p) for p in parts if p)[:4000],
        "refs": list(filter(None, refs)),
        **extra,
    }


def each(get, url, field, next_page):
    seen = set()
    while url:
        if url in seen or len(seen) >= 500:
            raise MatrixError("来源分页未能完成，已保留上次读取的资料。")
        seen.add(url)
        data = get(url)
        if not isinstance(data.get(field), list):
            raise MatrixError("来源未返回预期的数据列表。")
        yield from data[field]
        url = next_page(data)


def workspace(kind, get, now):
    lo, hi = [(now + timedelta(days=n)).isoformat() for n in (-7, 30)]
    if kind == "google_workspace":
        base = query(
            "https://www.googleapis.com/calendar/v3/calendars/primary/events",
            timeMin=lo,
            timeMax=hi,
            singleEvents="true",
            maxResults=250,
        )
        people = query(
            "https://people.googleapis.com/v1/people/me/connections",
            personFields="names,emailAddresses,organizations",
            pageSize=250,
        )

        def pages(url, field):
            return each(
                get,
                url,
                field,
                lambda d: (
                    url + "&pageToken=" + parse.quote(d["nextPageToken"], safe="")
                    if d.get("nextPageToken")
                    else ""
                ),
            )

        for e in pages(base, "items"):
            if e.get("status") == "cancelled" or any(
                a.get("self") and a.get("responseStatus") == "declined" for a in e.get("attendees", [])
            ):
                continue
            yield row(
                "event",
                e["id"],
                e.get("summary"),
                e.get("location"),
                start=e["start"].get("dateTime") or e["start"].get("date"),
                end=e["end"].get("dateTime") or e["end"].get("date"),
                attendees=[a.get("displayName") or a.get("email") for a in e.get("attendees", [])],
            )

        # People API omits connections for an empty address book.
        def get_people(url):
            data = get(url)
            return {"connections": [], **data}

        for p in each(
            get_people,
            people,
            "connections",
            lambda d: (
                people + "&pageToken=" + parse.quote(d["nextPageToken"], safe="") if d.get("nextPageToken") else ""
            ),
        ):
            emails = [v.get("value") for v in p.get("emailAddresses", [])]
            name = next(
                (n["displayName"] for n in p.get("names", []) if n.get("displayName")), next(iter(emails), "")
            )
            yield row(
                "person", p["resourceName"], name, *emails, *(o.get("name") for o in p.get("organizations", []))
            )
    else:
        base = "https://graph.microsoft.com/v1.0/me/"
        more = lambda d: d.get("@odata.nextLink")
        url = query(
            base + "calendarView",
            startDateTime=lo,
            endDateTime=hi,
            **{"$select": "id,subject,start,end,isAllDay,isCancelled,attendees,responseStatus"},
        )
        for e in each(get, url, "value", more):
            if e.get("isCancelled") or e.get("responseStatus", {}).get("response") == "declined":
                continue

            def stamp(part):
                dt = e[part]["dateTime"]
                return dt[:10] if e.get("isAllDay") else dt.rstrip("Z") + "Z"

            yield row(
                "event",
                e["id"],
                e.get("subject"),
                start=stamp("start"),
                end=stamp("end"),
                attendees=[
                    a["emailAddress"].get("name") or a["emailAddress"].get("address")
                    for a in e.get("attendees", [])
                ],
            )
        for p in each(
            get, base + "contacts?$select=id,displayName,emailAddresses,companyName,jobTitle", "value", more
        ):
            yield row(
                "person",
                p["id"],
                p.get("displayName"),
                p.get("companyName"),
                p.get("jobTitle"),
                *(v.get("address") for v in p.get("emailAddresses", [])),
            )


def crm(kind, base, get, now):
    if kind == "salesforce":
        for obj, typ, fields in [
            ("Account", "company", "Id,Name,Industry"),
            ("Contact", "person", "Id,Name,Email,Title,AccountId"),
            ("Opportunity", "deal", "Id,Name,StageName,CloseDate,AccountId"),
            ("Task", "activity", "Id,Subject,ActivityDate,WhoId,WhatId"),
            ("Event", "activity", "Id,Subject,StartDateTime,WhoId,WhatId"),
        ]:
            soql = f"SELECT {fields} FROM {obj}" + (
                " WHERE LastModifiedDate = LAST_N_DAYS:30" if typ == "activity" else ""
            )
            for p in each(
                get,
                query(base + "/services/data/v61.0/query", q=soql),
                "records",
                lambda d: base + d["nextRecordsUrl"] if not d.get("done", True) else "",
            ):
                yield row(
                    typ,
                    p["Id"],
                    p.get("Name") or p.get("Subject"),
                    *(p.get(f) for f in fields.split(",")[2:] if not f.endswith("Id")),
                    refs=[
                        ("person:" + p["WhoId"]) if p.get("WhoId") else "",
                        *["company:" + p[f] for f in ("AccountId", "WhatId") if p.get(f)],
                        "deal:" + p["WhatId"] if p.get("WhatId") else "",
                    ],
                )
    elif kind == "hubspot":
        for obj, typ, props in [
            ("contacts", "person", "firstname,lastname,email,jobtitle"),
            ("companies", "company", "name,domain"),
            ("deals", "deal", "dealname,dealstage,closedate"),
            ("calls", "activity", "hs_call_title,hs_timestamp"),
            ("meetings", "activity", "hs_meeting_title,hs_timestamp"),
            ("emails", "activity", "hs_email_subject,hs_timestamp"),
        ]:
            args = {
                "properties": props,
                "limit": 100,
                "associations": "companies" if obj == "contacts" else "contacts,companies",
            }
            path = base + "/crm/v3/objects/" + obj

            def more(d):
                after = d.get("paging", {}).get("next", {}).get("after")
                return query(path, **args, after=after) if after is not None else ""

            for v in each(get, query(path, **args), "results", more):
                p = v["properties"]
                if (
                    typ == "activity"
                    and str(p.get("hs_timestamp") or "")[:10] < (now - timedelta(days=30)).date().isoformat()
                ):
                    continue
                name = " ".join(filter(None, (p.get("firstname"), p.get("lastname")))) or next(
                    (p[f] for f in props.split(",") if p.get(f)), ""
                )
                refs = [
                    prefix + str(r["id"])
                    for group, prefix in (("contacts", "person:"), ("companies", "company:"))
                    for r in v.get("associations", {}).get(group, {}).get("results", [])
                ]
                yield row(
                    typ,
                    (obj + ":" if typ == "activity" else "") + v["id"],
                    name,
                    *(p.get(f) for f in props.split(",") if p.get(f) != name),
                    refs=refs,
                )
    else:
        for module, typ, fields in [
            ("Accounts", "company", "Account_Name,Industry"),
            ("Contacts", "person", "Full_Name,Email,Account_Name"),
            ("Deals", "deal", "Deal_Name,Stage,Closing_Date,Account_Name"),
            ("Tasks", "activity", "Subject,Due_Date,Who_Id,What_Id,Modified_Time"),
            ("Calls", "activity", "Subject,Call_Start_Time,Who_Id,What_Id,Modified_Time"),
            ("Events", "activity", "Event_Title,Start_DateTime,Who_Id,What_Id,Modified_Time"),
        ]:
            path = base + "/crm/v8/" + module
            args = {"fields": fields, "per_page": 200}
            page = 1
            while True:
                data = get(query(path, **args))
                if not data:
                    break  # HTTP 204
                for p in data["data"]:
                    if (
                        typ == "activity"
                        and str(p.get("Modified_Time") or "")[:10] < (now - timedelta(days=30)).date().isoformat()
                    ):
                        continue
                    refs = [
                        prefix + str(p[k]["id"])
                        for k, prefix in (
                            ("Who_Id", "person:"),
                            ("Account_Name", "company:"),
                            ("What_Id", "company:"),
                            ("What_Id", "deal:"),
                        )
                        if isinstance(p.get(k), dict) and p[k].get("id")
                    ]
                    yield row(
                        typ,
                        p["id"],
                        p.get(fields.split(",")[0]),
                        *(p.get(f) for f in fields.split(",")[1:] if not isinstance(p.get(f), dict)),
                        refs=refs,
                    )
                info = data.get("info", {})
                if not info.get("more_records"):
                    break
                page += 1
                if page > 500:
                    raise MatrixError("来源记录过多，请缩小读取范围。")
                args.pop("page", None)
                if info.get("next_page_token"):
                    args["page_token"] = info["next_page_token"]
                else:
                    args["page"] = page


def notion(get, pages):
    def rich(block):
        return "".join(str(t.get("plain_text", "")) for t in block.get("rich_text", []))

    for page in pages:
        pid = str(UUID(page["id"]))
        base = "https://api.notion.com/v1/"
        meta = get(base + "pages/" + pid)
        title = next(
            (
                "".join(t.get("plain_text", "") for t in p.get("title", []))
                for p in meta.get("properties", {}).values()
                if p.get("type") == "title"
            ),
            "",
        )
        todo, seen, parts = [pid], set(), []
        while todo:
            bid = todo.pop()
            if bid in seen or len(seen) >= 500:
                raise MatrixError("页面层级过多，请选择更具体的页面。")
            seen.add(bid)
            path = base + "blocks/" + bid + "/children?page_size=100"
            for b in each(
                get,
                path,
                "results",
                lambda d: path + "&start_cursor=" + parse.quote(d["next_cursor"]) if d.get("has_more") else "",
            ):
                typ = b["type"]
                if typ in ("child_page", "child_database", "synced_block", "link_to_page"):
                    continue
                parts.append(rich(b[typ]))
                if b.get("has_children"):
                    todo.append(str(UUID(b["id"])))
        yield row(page["kind"], pid, title, *parts)


def obsidian(folder):
    """Only Markdown files under the explicitly selected directory; skip links, junctions and private folders."""
    root = Path(folder)
    if (
        not root.is_absolute()
        or not root.is_dir()
        or root.is_symlink()
        or getattr(root, "is_junction", lambda: False)()
        or root.resolve() in {Path(root.anchor), Path.home().resolve()}
    ):
        raise MatrixError("请选择笔记库或具体的笔记文件夹。")
    for path, dirs, files in os.walk(root, followlinks=False, onerror=lambda _: _unreadable()):
        directory = Path(path)

        def regular(p):
            return (
                not p.is_symlink()
                and not getattr(p, "is_junction", lambda: False)()
                and p.resolve().is_relative_to(root.resolve())
            )

        dirs[:] = [n for n in dirs if not n.startswith(".") and regular(directory / n)]
        for name in files:
            p = directory / name
            if name.startswith(".") or p.suffix.lower() != ".md" or not regular(p) or not p.is_file():
                continue
            with p.open(encoding="utf-8-sig") as f:
                content = f.read(8000)
            kind = "project"
            front = re.match(r"^---\s*\n(.*?)\n---\s*\n", content, re.S)
            if front:
                props = front[1]
                if re.search(r"(?im)^type:\s*(person|contact|联系人|人物)\s*$", props):
                    kind = "person"
                content = content[front.end() :]
            yield row(kind, p.relative_to(root).as_posix(), p.stem, content)


def _unreadable():
    raise MatrixError("无法读取选择的文件夹，请检查本机权限和 iCloud 下载状态。")


def read(kind, credentials, *, get_json=exchange, now=None):
    now = now or datetime.now(timezone.utc)
    if kind == "obsidian":
        records = obsidian(credentials["folder"])
    else:
        base = {
            "hubspot": "https://api.hubapi.com",
            "notion_pages": "https://api.notion.com",
            "zoho": "https://www.zohoapis." + ZOHO_DOMAINS[credentials.get("dc", "us")] if kind == "zoho" else "",
            "salesforce": credentials.get("instance", ""),
        }.get(kind, "")
        hosts = {
            "google_workspace": {"www.googleapis.com", "people.googleapis.com"},
            "microsoft_workspace": {"graph.microsoft.com"},
        }.get(kind, {parse.urlsplit(base).hostname})
        if kind == "salesforce" and not re.fullmatch(r"https://[a-zA-Z0-9.-]+\.salesforce\.com", base):
            raise MatrixError("Salesforce 未返回有效的实例地址。")

        def get(url):
            u = parse.urlsplit(url)
            if (
                u.scheme != "https"
                or u.hostname not in hosts
                or u.port not in (None, 443)
                or u.username
                or u.password
            ):
                raise MatrixError("来源返回了未授权的分页地址。")
            headers = {
                "Authorization": ("Zoho-oauthtoken " if kind == "zoho" else "Bearer ")
                + credentials["access_token"]
            }
            if kind == "notion_pages":
                headers["Notion-Version"] = "2022-06-28"
            return get_json(url, headers=headers)

        if kind in ("google_workspace", "microsoft_workspace"):
            records = workspace(kind, get, now)
        elif kind == "notion_pages":
            records = notion(get, credentials["pages"])
        else:
            records = crm(kind, base, get, now)
    result = []
    for entry in records:
        result.append(entry)
        if len(result) > MAX_RECORDS:
            raise MatrixError("来源记录过多，请缩小授权范围。")
    return result


# ---- the owner's own Google Docs (habits learns how they write from them) ---------------------------------------------
# Needs the read-only Drive scope of the Google Workspace connection (context_auth.protocol). A connection made before it
# was asked for is refused (403): the page says to connect again. Read-only; nothing is changed or shared.

DOCS_SCOPE = "https://www.googleapis.com/auth/drive.readonly"
DOCS_HOSTS = {"www.googleapis.com"}
GOOGLE_DOC = "application/vnd.google-apps.document"
AUTHOR_SHARE = 0.5   # the owner made the first version and at least this share of its revisions: they wrote it


def fetch_text(url, *, headers=None, limit=2_000_000):
    """A document's text from a Google export address (not JSON), with the same guards as exchange."""
    u = parse.urlsplit(url)
    if u.scheme != "https" or u.hostname not in DOCS_HOSTS or u.port not in (None, 443) or u.username or u.password:
        raise MatrixError("来源返回了未授权的地址。")
    req = request.Request(url, headers={"Accept": "text/plain, text/markdown", **(headers or {})})
    try:
        with request.build_opener(NoRedirect()).open(req, timeout=30) as reply:
            raw = reply.read(limit + 1)
    except error.HTTPError as exc:
        exc.close()
        if exc.code in (401, 403):
            raise MatrixError("来源拒绝访问，请核对只读权限或重新授权。") from None
        raise MatrixError(f"来源暂时无法读取（HTTP {exc.code}）。") from None
    except OSError:
        raise MatrixError("未能读取来源，请检查网络后重试。") from None
    return raw[:limit].decode("utf-8", errors="replace")


def doc_author(revisions, owners=()):
    """(the owner wrote it, how it was told): they made its first version and most of its revisions; with no revisions
    to read, owning it and having changed it last counts. Someone else's document they only edited is not theirs."""
    mine = [bool((r.get("lastModifyingUser") or {}).get("me")) for r in revisions or []]
    owned = any(o.get("me") for o in owners or [])
    if mine:
        share = sum(mine) / len(mine)
        ok = mine[0] and share >= AUTHOR_SHARE
        return ok, f"第一版{'是' if mine[0] else '不是'}本人，{sum(mine)}/{len(mine)} 次修改是本人"
    return owned, "本人是所有者（没有修改记录可看）" if owned else "不是本人的文档"


def google_docs(credentials, *, since, limit=10, kind_of=None, get_json=exchange, get_text=fetch_text):
    """The owner's own Google Docs changed since `since` (ISO day), newest first: those whose title names a kind of
    deliverable (kind_of), that they own and wrote (doc_author), with their text. [{id, title, url, created, updated,
    kind, author, text}]. Raises MatrixError when Drive refuses (the connection lacks the read-only Drive scope)."""
    headers = {"Authorization": "Bearer " + credentials["access_token"]}
    get = lambda url: get_json(url, headers=headers)
    base = "https://www.googleapis.com/drive/v3/files"
    q = f"mimeType='{GOOGLE_DOC}' and 'me' in owners and trashed=false and modifiedTime > '{since}T00:00:00'"
    first = query(base, q=q, orderBy="modifiedTime desc", pageSize=100,
                  fields="nextPageToken,files(id,name,createdTime,modifiedTime,webViewLink,owners(me,displayName))")
    out = []
    for f in each(get, first, "files", lambda d: first + "&pageToken=" + parse.quote(d["nextPageToken"], safe="") if d.get("nextPageToken") else ""):
        kind = kind_of(f.get("name") or "") if kind_of else ""
        if kind_of and not kind:
            continue
        fid = str(f.get("id") or "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{10,200}", fid):
            continue
        try:
            revisions = get(query(f"{base}/{fid}/revisions", pageSize=200,
                                  fields="revisions(id,modifiedTime,lastModifyingUser(me,displayName))")).get("revisions") or []
        except MatrixError:
            revisions = []
        mine, why = doc_author(revisions, f.get("owners"))
        if not mine:
            continue
        text = ""
        for mime in ("text/markdown", "text/plain"):   # Markdown keeps the headings (how the owner structures it)
            try:
                text = get_text(query(f"{base}/{fid}/export", mimeType=mime), headers=headers)
                break
            except MatrixError:
                continue
        out.append({"id": fid, "title": str(f.get("name") or ""), "url": f.get("webViewLink") or f"https://docs.google.com/document/d/{fid}",
                    "created": str(f.get("createdTime") or ""), "updated": str(f.get("modifiedTime") or ""), "kind": kind,
                    "author": why, "text": text})
        if len(out) >= limit:
            break
    return out
