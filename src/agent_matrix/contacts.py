"""通讯录: everyone the owner deals with, colleagues and clients, found in what 小清 already keeps locally (the
chats it read, the meeting transcripts, the items), with what 小清 understands about each one, kept so the work can
use it ("who is asking, what do they care about, how do they like things").

    directory(root, self_names)   [{name, kind, guessed, messages, chats, meetings, last, understood, note}]
    meetings(root)                [{id, topic, at, url, people}], newest first
    understanding / note          the AI's text (state/people/<name>.md) and the owner's own words (the owner's win)
    live(root, person, items)     「最近和本人在做的事」「接下来怎么跟进」: worked out from the items and chats when shown,
                                  never kept in the file (they are about things going on, not about the person)
    due(root, people, now)        who is due a (re)write: enough dealings, never written, or much new since, or asked
    evidence(root, name, rows)    what the AI reads to write it: their words in chats and meetings, the items with them
    accept(root, name, text, now) keep the AI's text if it holds up

Nothing here calls Feishu or any other service: it only reads the local records.
"""
from datetime import datetime, timedelta
from pathlib import Path
import json
import re

from . import db as database

FOLDER = "state/people"
META, NOTES, ASKED = "people:meta", "people:notes", "people:asked"
SECTIONS = ("是谁", "在意什么", "怎么跟TA打交道")              # what is kept: about the person
LIVE = ("最近和本人在做的事", "接下来怎么跟进")                  # worked out when shown (live), never kept
RECENT_DAYS, SOON_DAYS = 14, 30
MIN_DEALINGS = 5          # a person needs this much (a message counts 1, a meeting together 3) before 小清 writes about them
NEW_DEALINGS = 6          # and this much new since the last time before it writes again
CLIENT_MIN, CLIENT_NEW = 2, 3   # a client is worth knowing sooner, and keeping up with
STYLE_MAX = 8             # 「偏商务」「偏交际」: a few words, shown next to the name
REWRITE_AFTER = timedelta(days=3)
RETRY_AFTER = timedelta(hours=6)   # a round that did not come back: the same person is tried again after this long
PER_ROUND = 3
# 「<cite user-name="X"></cite> 00:01:02」 is X speaking; 「说话人 1 用 <cite user-name="X"></cite> 的设备」 is someone in
# the room on X's device: X was there, but the words are not X's
CITE = re.compile(r'(说话人\s*\d+\s*用\s*)?<cite[^>]*user-name="([^"]+)"[^>]*>\s*</cite>(\s*的设备)?\s*(?:\d{2}:\d{2}:\d{2})?')
LABELED = re.compile(r"^\s*(?:\[[^\]]*\]\s*|\d{1,2}(?::\d{2}){1,2}\s+)?(?!\d+[：:])([^\s：:\[\]#]{1,20})[：:](.*)$")
_TRANSCRIPTS = {}   # path -> (mtime, [(speaker, words)])


def _one(value):
    return (value[0] if value else "") if isinstance(value, list) else (value or "")


def _name(value):
    return " ".join(str(value or "").split())[:60]


def _file(root, name):
    safe = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", _name(name)).strip(". ") or "_"
    return Path(root) / FOLDER / f"{safe}.md"


def self_names(root):
    """The owner's own names: never a contact."""
    try:
        from .config import load
        cfg = load(Path(root) / "config.yaml")
        return {"我", "本人", cfg.owner_name, *cfg.owner_aliases} - {"", None}
    except Exception:
        return {"我", "本人"}


def file_name(name):
    return _file(".", name).stem


def _get(root, key):
    from .thread import setting
    value = setting(Path(root), key, {}) or {}
    return value if isinstance(value, dict) else {}


def _put(root, key, value):
    from .thread import set_setting
    set_setting(Path(root), key, value)


# ---- what is known locally -------------------------------------------------------------------------

def _chat_rows(root):
    try:
        db = database.read(Path(root) / "state/state.db")
    except Exception:
        return [], set()
    try:
        rows = db.execute("SELECT chat_id, chat_name, chat_mode, sender_name, sent_at, text, status FROM chat_candidates").fetchall()
        row = db.execute("SELECT value FROM kv WHERE key='chats:external'").fetchone()
        external = set(json.loads(row[0])) if row else set()
        return rows, external
    except Exception:
        return [], set()
    finally:
        db.close()


def meetings(root):
    """The meetings 小清 has a transcript of, newest first, with who spoke."""
    try:
        db = database.read(Path(root) / "state/state.db")
        try:
            meta = {str(mid): json.loads(m or "{}") for mid, m in db.execute("SELECT meeting_id, metadata FROM meeting_queue")}
        finally:
            db.close()
    except Exception:
        meta = {}
    out = []
    base = Path(root) / "state/meeting-transcripts"
    for path in base.glob("*/transcript.md") if base.is_dir() else ():
        mid = path.parent.name
        m = meta.get(mid) or {}
        speakers = []
        for who, _ in _speech(path):
            if who and who not in speakers:
                speakers.append(who)
        topic = re.sub(r"^\d{1,2}-\d{1,2}\s*\|\s*", "", str(m.get("topic") or "")).strip() or "会议"
        out.append({"id": mid, "topic": topic, "at": str(m.get("start_time") or "")[:16], "url": str(m.get("source_url") or ""),
                    "people": speakers})
    return sorted(out, key=lambda x: x["at"], reverse=True)


def _speech(path):
    """[(speaker, words)] of one transcript, read once per change of the file. Words said on someone's device by an
    unnamed speaker come with speaker "" after the device's owner with no words (they were there)."""
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return []
    hit = _TRANSCRIPTS.get(str(path))
    if hit and hit[0] == mtime:
        return hit[1]
    text = path.read_text(encoding="utf-8", errors="ignore")
    marks, out = list(CITE.finditer(text)), []
    if not marks:   # 企业微信 / 钉钉 transcripts: one 「说话人：话」 per line
        for line in text.splitlines():
            named = LABELED.match(line)
            if named and named.group(2).strip():
                out.append((_name(named.group(1)), " ".join(named.group(2).split())))
        _TRANSCRIPTS[str(path)] = (mtime, out)
        return out
    for k, m in enumerate(marks):
        end = marks[k + 1].start() if k + 1 < len(marks) else len(text)
        words = " ".join(re.sub(r"说话人\s*\d+\s*用\s*$", "", text[m.end():end].strip()).split())
        who = _name(m.group(2))
        if m.group(1) or m.group(3):
            out += [(who, ""), ("", words)]
        elif words:
            out.append((who, words))
    _TRANSCRIPTS[str(path)] = (mtime, out)
    return out


def speaker_at(root, meeting_id, quote):
    """Who said the words an item was taken from in a meeting: the quote starts with the time ("[00:01:32] …"), the
    transcript has the speaker just before that time. "" when it was someone on another's device, or not found."""
    at = re.match(r"\[?(\d{2}:\d{2}:\d{2})", str(quote or "").strip())
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", str(meeting_id or "")):
        return ""
    path = Path(root) / "state/meeting-transcripts" / meeting_id / "transcript.md"
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""
    if not CITE.search(text):   # 企业微信 / 钉钉: the line the words are on starts with who said them
        said = re.sub(r"^\s*(?:\[[^\]]*\]\s*)?(?:[^\s：:]{1,20}[：:])?", "", str(quote or "")).strip()[:30]
        where = text.find(said) if said else -1
        named = LABELED.match(text[text.rfind("\n", 0, where) + 1:]) if where >= 0 else None
        return _name(named.group(1)) if named else ""
    if not at:
        return ""
    where = text.find(at.group(1))
    marks = [m for m in CITE.finditer(text[:where + 9])] if where >= 0 else []
    if not marks or marks[-1].group(1) or marks[-1].group(3):
        return ""
    return _name(marks[-1].group(2))


# 企业微信的外部联系人在微信的数据库里是「ww_…」或「…@qy_u」这样的原始 ID：它们是企业微信的人，不是微信好友
WECOM_ID = re.compile(r"(^ww_\w+|@qy_u$)")


def wecom_id(value):
    return bool(WECOM_ID.search(str(value or "").strip()))


def wecom_label(raw):
    """没有昵称、备注、也没有发过话的企业微信联系人：不显示整串 ID，只给末 4 位。"""
    return "企业微信联系人 " + re.sub(r"[^0-9A-Za-z]", "", re.sub(r"@qy_u$", "", str(raw)))[-4:]


def wecom_nicks(root, self_names=()):
    """{原始 ID: 对方在会话里用的名字}：只取对方自己发话用的名字，取不到的 ID 不在表里（显示用 wecom_label）。"""
    nick = {}
    rows, _ = _chat_rows(root)
    for cid, chat, mode, sender, at, _, status in sorted(rows, key=lambda r: str(r[4] or "")):
        raw = str(cid) if wecom_id(cid) else re.sub(r"^(微信|企业微信) · ", "", _name(chat))
        if wecom_id(raw) and _name(sender) and _name(sender) not in self_names and not wecom_id(sender):
            nick[raw] = _name(sender)
    return nick


REAL = ("item:", "merged:", "merge:")   # a line that became an item, or was put into one


def directory(root, self_names, extra=()):
    """The people the owner really has something going on with: someone whose words became an item (or went into
    one), someone an item is about (extra), someone met in a meeting, or someone the owner wrote about or sorted.
    Who only talked in a group, sent an ad or an @所有人 is not filed. Someone from WeChat is a 好友 unless the owner
    said otherwise."""
    from . import people
    tags, notes, meta, alias_map = people.tags(root), _get(root, NOTES), _get(root, META), people.aliases(root)
    found = {}

    rows, external = _chat_rows(root)
    # 企业微信外部联系人的显示名：来源里的昵称/备注（对方在这个会话里发话用的名字）优先，取不到才用「企业微信联系人 末4位」
    nick = {}
    for cid, chat, mode, sender, at, _, status in sorted(rows, key=lambda r: str(r[4] or "")):
        raw = str(cid) if wecom_id(cid) else re.sub(r"^(微信|企业微信) · ", "", _name(chat))
        if wecom_id(raw) and _name(sender) and _name(sender) not in self_names and not wecom_id(sender):
            nick[raw] = _name(sender)

    def canon(name):
        name = people.canonical(_name(name), alias_map)
        if wecom_id(name):   # 备注/标签里存的是原始 ID 也一样：人物名永远不是整串 ID
            return nick.get(name) or wecom_label(name)
        return name

    def one(name):
        name = canon(name)
        if not name or name in self_names:
            return None
        return found.setdefault(name, {"name": name, "messages": 0, "chats": [], "meetings": [], "sources": [], "last": "", "client": False})

    def add_src(p, src):
        if src and src not in p["sources"]:
            p["sources"].append(src)

    def chat_src(chat, cid=""):
        s = str(chat or "")
        if wecom_id(cid) or wecom_id(re.sub(r"^(微信|企业微信) · ", "", s)): return "wecom"
        if s.startswith("微信 · "): return "wechat"
        if s.startswith("企业微信 · "): return "wecom"
        if s.startswith("钉钉 · "): return "dingtalk"
        if s.startswith("Slack · "): return "slack"
        if s.startswith(("电报 · ", "Telegram · ")): return "telegram"
        if s.startswith(("邮箱 · ", "邮件 · ")): return "mail"
        return "feishu"

    def who_of(chat, mode, sender, cid=""):   # the other person: in a private chat it is the chat (「微信 · 老张」 is 老张)
        raw_chat = str(cid) if wecom_id(cid) else re.sub(r"^(微信|企业微信) · ", "", _name(chat))
        name = canon(_name(sender)) if _name(sender) not in self_names else None
        if _name(sender) in self_names:
            raw = re.sub(r"^(微信|企业微信|钉钉|邮箱) · ", "", _name(chat)) if mode == "p2p" else None
            name = canon(raw) if raw else None
        if name and wecom_id(name):
            return nick.get(raw_chat) or nick.get(name) or wecom_label(name)
        return name
    real = {who_of(chat, mode, sender, cid) for cid, chat, mode, sender, at, _, status in rows if str(status or "").startswith(REAL)} - {None}
    chosen = {canon(n) for n in (*tags, *notes) if not str(n).startswith(("微信 · ", "企业微信 · ", "钉钉 · ", "邮箱 · "))}   # the owner wrote about or sorted them
    extra = {canon(n) for n in extra if _name(n)}
    met = {canon(w) for m in meetings(root) for w in m["people"]}
    real |= chosen | extra | met   # who is filed; what else they said in chats is theirs too
    for cid, chat, mode, sender, at, _, status in rows:
        who = who_of(chat, mode, sender, cid)
        if not who or who not in real:
            continue
        p = one(who)
        if not p:
            continue
        p["messages"] += 1
        p["last"] = max(p["last"], str(at or "")[:16])
        if mode != "p2p" and chat and chat not in p["chats"]:
            p["chats"].append(chat)
        src = chat_src(chat, cid)
        # An external address/chat proves a source, not a customer relationship.
        # Only the explicit people tag below makes someone a customer.
        add_src(p, src)
        if src == "wechat":
            p["wechat"] = True
        else:
            p["work"] = True
    for m in meetings(root):
        prefix = str(m["id"]).partition("-")[0]
        msrc = prefix if prefix in {"wecom", "dingtalk", "tencent_meeting"} else "feishu"
        for who in m["people"]:
            p = one(who)
            if p:
                p["meetings"].append(m["id"])
                add_src(p, msrc)
                p["last"] = max(p["last"], m["at"])
    for name in extra | chosen:
        one(name)
    out = []
    for p in found.values():
        tag = tags.get(p["name"])
        kind = tag if tag in people.KINDS else "好友" if p.get("wechat") and not p.get("work") else "同事"
        m = meta.get(p["name"]) or {}
        out.append({"name": p["name"], "kind": kind, "guessed": tag not in people.KINDS, "messages": p["messages"],
                    "chats": p["chats"][:8], "meetings": p["meetings"], "sources": p["sources"],
                    "aliases": sorted(a for a, t in alias_map.items() if t == p["name"]), "last": p["last"],
                    "understood": m.get("at") if _file(root, p["name"]).is_file() else None,
                    "note": str(notes.get(p["name"]) or "")})
    return sorted(out, key=lambda x: x["last"], reverse=True)


def dealings(person):
    return int(person.get("messages") or 0) + 3 * len(person.get("meetings") or ())


def is_client(person):
    return person.get("kind") == "客户"


def enough(person):
    return dealings(person) >= (CLIENT_MIN if is_client(person) else MIN_DEALINGS)


def style(root, name):
    return str((_get(root, META).get(_name(name)) or {}).get("style") or "")


# ---- what 小清 understands ---------------------------------------------------------------------------

def understanding(root, name):
    try:
        return _file(root, name).read_text(encoding="utf-8")
    except OSError:
        return ""


def note(root, name):
    return str(_get(root, NOTES).get(_name(name)) or "")


def set_note(root, name, text):
    """The owner's own words about a person (their role, what to watch out for). They win over the AI's."""
    name, text = _name(name), str(text or "").strip()[:1000]
    if not name:
        raise ValueError("要写是谁。")
    notes = _get(root, NOTES)
    if text:
        notes[name] = text
    else:
        notes.pop(name, None)
    _put(root, NOTES, notes)
    return text


def ask(root, name, now):
    """The owner wants it written (again) now: the next round takes this person first."""
    name = _name(name)
    if not name:
        raise ValueError("要写是谁。")
    asked = _get(root, ASKED)
    asked[name] = now.isoformat(timespec="seconds")
    _put(root, ASKED, asked)


def _when(value):
    try:
        return datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def due(root, people, now):
    """Who to write about this round, at most PER_ROUND: asked by the owner first, then clients, then the most
    dealt-with."""
    meta, asked = _get(root, META), _get(root, ASKED)
    picked = []
    for p in people:
        m, score = meta.get(p["name"]) or {}, dealings(p)
        tried = _when(m.get("tried"))
        if tried and now - tried < RETRY_AFTER and not (p["name"] in asked and (_when(asked[p["name"]]) or now) > tried):
            continue
        client = is_client(p)
        if p["name"] in asked:
            picked.append((0, 0, -score, p))
            continue
        if not enough(p):
            continue
        written = _when(m.get("at")) if _file(root, p["name"]).is_file() else None
        if not written:
            picked.append((1, not client, -score, p))
        elif score - int(m.get("score") or 0) >= (CLIENT_NEW if client else NEW_DEALINGS) and now - written >= REWRITE_AFTER:
            picked.append((2, not client, -score, p))
    return [p for *_, p in sorted(picked, key=lambda x: x[:3])][:PER_ROUND]


def mark_tried(root, names, now):
    meta = _get(root, META)
    for name in names:
        meta.setdefault(name, {})["tried"] = now.isoformat(timespec="seconds")
    _put(root, META, meta)


def evidence(root, person, rows=(), cap=9000):
    """What the AI reads about one person: their words in chats, what they said in meetings, the items with them,
    what 小清 wrote last time and the owner's own words. Newest kept when it is too long."""
    name = person["name"]
    chats = []
    for cid, chat, mode, sender, at, text, _status in _chat_rows(root)[0]:
        chat_partner = re.sub(r"^(?:微信|企业微信|钉钉|邮箱) · ", "", _name(chat))
        if _name(sender) == name or (mode == "p2p" and chat_partner == name):
            where = "私聊" if mode == "p2p" else f"群「{chat}」"
            chats.append(f"[{str(at)[:16]} {where} {sender}] {' '.join(str(text or '').split())[:300]}")
    chats = sorted(chats)[-60:]
    said = []
    by_id = {m["id"]: m for m in meetings(root)}
    for mid in person.get("meetings", [])[:8]:
        m = by_id.get(mid)
        path = Path(root) / "state/meeting-transcripts" / mid / "transcript.md"
        words = " / ".join(w for who, w in _speech(path) if who == name and w)
        if m and words:
            said.append(f"### {m['at'][:10]} {m['topic']}\n{words[:1200]}")
    others = _mentions(root, name) if is_client(person) else []
    items = []
    for r in rows:
        text = f"{_one(r.get('标题'))} {_one(r.get('原话引用'))} {_one(r.get('下一步动作'))}"
        if name in text:
            items.append(f"- #{_one(r.get('编号'))} {_one(r.get('标题'))}（{_one(r.get('状态'))}）")
    parts = [f"# {name}", f"- 小清的分组：{person.get('kind') or '同事'}" + ("（本人标的）" if not person.get("guessed", True) else "（程序猜的）")]
    from . import projects as proj_store
    pnames = [p["name"] for p in proj_store.all(root)]
    if pnames:
        parts.append("- 现有项目：" + "、".join(pnames))
    if person.get("note"):
        parts += ["", "## 本人写的（以这里为准）", person["note"]]
    old = understanding(root, name)
    if old:
        parts += ["", "## 上一次写的理解（有新材料就更新，没被推翻的保留）", old]
    if items:
        parts += ["", "## 和TA有关的事项", *items[-15:]]
    if said:
        parts += ["", "## TA在会上说的", *said]
    if chats:
        parts += ["", "## TA在聊天里说的（和本人私聊里双方的话都在）", *chats]
    if others:
        parts += ["", "## 别人提到TA的话（会上、群里；说话的人写在前面）", *others]
    if is_client(person):
        from . import keydates
        kept = [f"- {e.get('what')}：{e.get('date')}" + ("（本人定的）" if e.get("by") == "本人" else "") for e in keydates.of(root, name)]
        if kept:
            parts += ["", "## 已经记下的日子（不用重复交，日期变了再交）", *kept]
    text = "\n".join(parts)
    return text if len(text) <= cap else text[:cap // 3] + "\n…（中间略）…\n" + text[-(cap * 2 // 3):]


def _mentions(root, name, limit=30):
    """What others said about this person, in chats and meetings: where the background of a client often is
    (「王总那边合同一月到期」). Only for a name long enough not to match by chance."""
    if len(name) < 2:
        return []
    out = []
    for cid, chat, mode, sender, at, text, _status in _chat_rows(root)[0]:
        if name in str(text or "") and _name(sender) != name:
            where = "私聊" if mode == "p2p" else f"群「{chat}」"
            out.append(f"[{str(at)[:16]} {where} {sender}] {' '.join(str(text or '').split())[:240]}")
    for m in meetings(root)[:40]:
        path = Path(root) / "state/meeting-transcripts" / m["id"] / "transcript.md"
        for who, words in _speech(path):
            if who != name and name in words:
                k = words.find(name)
                out.append(f"[{m['at'][:10]} 会议「{m['topic']}」 {who or '有人'}] {words[max(0, k - 80):k + 160]}")
    return sorted(out)[-limit:]


def _plain(text):
    return re.sub(r"[#>*`\-\s|]", "", str(text or ""))


def strip_live(text):
    """An understanding without the sections that are worked out when shown (an older file, an AI on an old prompt)."""
    parts = re.split(r"(?m)^(?=## )", str(text or ""))
    kept = [x for x in parts if not (x.startswith("## ") and x[3:].split("\n", 1)[0].strip() in LIVE)]
    return re.sub(r"\n{3,}", "\n\n", "".join(kept)).strip()


def check(text):
    """None when the text holds up, else what is wrong with it (said back to the AI)."""
    text = strip_live(str(text or "").strip())
    heads = re.findall(r"^##\s*(.+?)\s*$", text, re.M)
    if "是谁" not in heads:
        return "要有「## 是谁」一节。"
    if len([h for h in heads if h in SECTIONS]) < 2:
        return f"至少写两节：{'、'.join(SECTIONS)}。材料里看不出来的节可以不写。"
    if not 40 <= len(_plain(text)) <= 2500:
        return "正文要在 40 到 2500 字之间。"
    return None


def accept(root, person, text, now, style=None):
    """Keep what the AI wrote about one person (and, for a client, the few words on how they are to deal with).
    Returns None when kept, else the problem."""
    text = strip_live(text)
    problem = check(text)
    if problem:
        return problem
    style = " ".join(str(style or "").split())
    if len(style) > STYLE_MAX:
        return f"style 要在 {STYLE_MAX} 个字以内，比如「偏商务」「偏交际」。"
    name = person["name"]
    path = _file(root, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    body = re.sub(r"^#\s+.*\n+", "", str(text).strip())   # the name heading is ours
    path.write_text(f"# {name}\n\n{body}\n", encoding="utf-8")
    meta = _get(root, META)
    meta[name] = {"at": now.isoformat(timespec="seconds"), "score": dealings(person), **({"style": style} if style and is_client(person) else {})}
    _put(root, META, meta)
    asked = _get(root, ASKED)
    if asked.pop(name, None):
        _put(root, ASKED, asked)
    return None


def about(root, names, cap=1500):
    """For the work: what 小清 understands about these people, with the owner's words first. [] when nothing."""
    out = []
    for name in dict.fromkeys(_name(n) for n in names if n):
        own, text = note(root, name), strip_live(understanding(root, name))
        if not own and not text:
            continue
        body = re.sub(r"^#\s+.*\n+", "", text.strip())
        body = re.sub(r"^##\s+", "#### ", body, flags=re.M)
        out.append(f"### {name}" + (f"\n本人写的：{own}" if own else "") + (f"\n{body[:cap]}" if body else ""))
    return out


def known_names(root):
    """The people 小清 has something on (an understanding or the owner's words)."""
    folder = Path(root) / FOLDER
    names = {f.stem for f in folder.glob("*.md")} if folder.is_dir() else set()
    return names | set(_get(root, NOTES))


def mentioned(root, text, first=(), limit=3):
    """Who of the known people this text is about: the ones named first (who said it), then those mentioned."""
    known = known_names(root)
    out = [n for n in first if n in known]
    out += sorted((n for n in known if n not in out and len(n) >= 2 and n in str(text or "")), key=lambda n: str(text).find(n))
    return out[:limit]


# ---- worked out when shown: what is going on with someone, and how to follow up ---------------------------------

def _mine(item, name):
    """Is this item with this person: named in who does what, where it came from, whose client, or in its words."""
    p = item.get("participants") or {}
    who = {p.get("initiator"), p.get("executor"), p.get("feedback"), *(p.get("related") or []),
           (item.get("origin") or {}).get("person"), (item.get("ownership") or {}).get("client")}
    if name in {_name(w) for w in who if w}:
        return True
    words = f"{item.get('title') or ''} {item.get('next') or ''} {item.get('quote') or ''}"
    return len(name) >= 2 and name in words


def _day(value):
    return str(value or "")[5:10].replace("T", " ")


def live(root, person, items, now, self_names=(), dates=(), waiting=()):
    """Markdown for 「最近和本人在做的事」 and 「接下来怎么跟进」, from the items with this person, the reminders waiting
    on them, the last words in private chat, the meetings together and (a client's) dates to remember. "" when none.
    `waiting` is what is waited on (reminders.listing), `dates` this person's dates (keydates.view)."""
    name = person["name"]
    today = now.date()
    since = (now - timedelta(days=RECENT_DAYS)).isoformat(timespec="seconds")
    open_items, done = [], []
    for i in items:
        if i.get("hidden") or not _mine(i, name):
            continue
        if i.get("status") in ("完成", "取消"):
            if i.get("status") == "完成" and str(i.get("finished_at") or i.get("updated") or "") >= since:
                done.append(i)
        else:
            open_items.append(i)
    doing, follow = [], []
    for i in open_items[:6]:
        due = str(i.get("due") or "")[:10]
        doing.append(f"- #{i['n']} {i.get('title')}（{i.get('status') or '未开始'}" + (f"，{due[5:]} 截止" if due else "") + "）")
        if i.get("next"):
            follow.append(f"- #{i['n']}：{' '.join(str(i['next']).split())[:120]}" + (f"（{due[5:]} 前）" if due else ""))
    for i in done[:3]:
        doing.append(f"- #{i['n']} {i.get('title')}（{_day(i.get('finished_at') or i.get('updated'))} 已办完）")
    by_id = {m["id"]: m for m in meetings(root)}
    met = sorted((by_id[m] for m in person.get("meetings") or [] if m in by_id), key=lambda m: m["at"], reverse=True)
    if met and met[0]["at"] >= since[:10]:
        doing.append(f"- {met[0]['at'][5:10]} 一起开了「{met[0]['topic']}」" + (f"，最近两周一共 {sum(1 for m in met if m['at'] >= since[:10])} 场会" if len(met) > 1 else ""))
    private = []
    for cid, chat, mode, sender, at, text, status in _chat_rows(root)[0]:
        partner = re.sub(r"^(?:微信|企业微信|钉钉|邮箱|邮件) · ", "", _name(chat))
        if mode == "p2p" and partner == name or (mode != "p2p" and _name(sender) == name and str(chat).startswith(("邮箱", "邮件"))):
            private.append((str(at or ""), _name(sender), " ".join(str(text or "").split()), str(status or "")))
    private.sort()
    said = lambda s: "你" if s in self_names or s in ("我", "本人") else "TA"
    for at, sender, text, _ in private[-3:]:   # what was said lately, both sides, as it was said
        if at >= since:
            doing.append(f"- {_day(at)} {said(sender)}：「{text[:60]}」")
    if private:
        at, sender, text, status = private[-1]
        if at >= since and said(sender) == "TA" and not status.startswith(REAL):
            follow.append(f"- 看要不要回TA {_day(at)} 发来的：「{text[:50]}」（还没收成事项）")
        elif at < since and not open_items and is_client(person):
            days = (today - datetime.fromisoformat(at[:10]).date()).days
            follow.append(f"- 上次往来是 {at[5:10]}（{days} 天前），没有在办的事；需要的话问问TA最近有没有新需要。")
    for r in waiting:
        if r.get("person") == name or (len(name) >= 2 and name in f"{r.get('wait_for') or ''}{r.get('then_do') or ''}"):
            follow.append(f"- 在等：{r.get('wait_for')}" + (f" → {r['then_do']}" if r.get("then_do") else ""))
    for d in dates:
        if d.get("left") is not None and 0 <= d["left"] <= SOON_DAYS and d.get("on", True):
            follow.append(f"- {d['next'][5:]} {d.get('what')}（还有 {d['left']} 天）")
    if is_client(person) and not open_items:   # a client is followed up even when nothing is open: say where it stands
        last = person.get("last") or ""
        who = ("TA 来信" if said(private[-1][1]) == "TA" else "你发的") if private else ""
        line = "- 目前没有和TA在办的事" + (f"；上次往来是 {last[5:10]}" + (f"（{who}）" if who else "") if last else "") + "。"
        if not follow:
            follow.append(line)
        if not doing:
            doing.append(line)
    out = []
    if doing:
        out += ["## 最近和本人在做的事", *doing]
    if follow:
        out += ["", "## 接下来怎么跟进", *follow] if out else ["## 接下来怎么跟进", *follow]
    return "\n".join(out)
