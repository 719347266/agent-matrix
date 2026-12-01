"""邮箱 → 别人找你的事。Gmail、QQ 邮箱、163 / 126 / yeah.net、iCloud、腾讯企业邮、阿里企业邮，或任何开了 IMAP 的邮箱。

Read over IMAP with the mailbox's own 授权码 / 应用专用密码 (not the login password: these mailboxes refuse it for
programs). Read only: messages are fetched with BODY.PEEK, so nothing is marked read, moved or deleted.

    收件箱   mail sent to the owner (in 收件人): kept, like a private chat; only 抄送 or a group list: kept when it
            names the owner. Newsletters, notices and auto-replies (List-Unsubscribe, Precedence: bulk, noreply…) are
            dropped before any AI sees them.
    已发送   what the owner wrote: a promise there (「周五前发你」) is the owner's own todo, as in chats.

One conversation per other person, keyed by their address (not by how their name happens to be written: 「A. Hakeem」
in their From and 「hakeemglass@gmail.com」 in the owner's To are the same person), named as they sign. So a
request and the owner's reply to it sit in the same conversation and are judged together, and a reply that came
later settles the item made from the request. 已发送 is read before 收件箱, and while it is still catching up
the inbox waits: a request is never judged before the reply the owner already sent to it has been read.

Each line goes into chat_candidates through outside.file_lines, so the same AI round as for chats picks out what
someone wants of the owner. Mail older than three days is not read (a first read does not dig up the past).

    PRESETS                      the mailboxes known by name: server, and where to get the 授权码
    preset_for(address)          which one an address belongs to
    collect(config, state, now)  talks to the servers (slow, no lock, no writes)
    store(config, root, state, now, read)   files it (quick, under the lock)
    check(account)               can this one be read: for the 「试一下」 button
"""
from datetime import datetime, timedelta
from email import message_from_bytes, policy
from email.header import decode_header, make_header
from email.utils import getaddresses, parseaddr, parsedate_to_datetime
import html
import imaplib
import re
import socket

from ..models import MatrixError
from . import outside

SOURCE = "mail"
DAYS = 3
PER_ROUND = 40          # messages read per mailbox per round; the rest next round
SENT_PER_ROUND = 120    # 已发送 is often long (outreach): read it faster so the inbox is not held long
NAMES_KEPT = 500
TIMEOUT = 30
BODY_CHARS = 420
PRESETS = {
    "gmail": {"name": "Gmail", "host": "imap.gmail.com", "domains": ["gmail.com", "googlemail.com"],
              "code": "应用专用密码", "help": "https://myaccount.google.com/apppasswords", "oauth": "google",
              "steps": "先在 Google 账号里打开「两步验证」，再打开 myaccount.google.com/apppasswords，随便起个名字（如「超级清单」），点「创建」，把显示的 16 位密码填进来。"},
    "qq": {"name": "QQ 邮箱", "host": "imap.qq.com", "domains": ["qq.com", "foxmail.com", "vip.qq.com"],
           "code": "授权码", "help": "https://wx.mail.qq.com/",
           "steps": "网页版 QQ 邮箱 → 右上角「设置」→「账号与安全」→「安全设置」→ 开启「POP3/IMAP/SMTP/Exchange/CardDAV 服务」，按提示用手机验证后，把生成的授权码填进来。"},
    "163": {"name": "163 / 126 / yeah.net", "host": "imap.{domain}", "domains": ["163.com", "126.com", "yeah.net", "vip.163.com", "vip.126.com", "188.com"],
            "code": "授权码", "help": "https://mail.163.com/",
            "steps": "网页版邮箱 →「设置」→「POP3/SMTP/IMAP」→ 开启「IMAP/SMTP 服务」，按提示用手机验证后，把显示的授权码填进来（只显示一次）。"},
    "icloud": {"name": "iCloud 邮箱", "host": "imap.mail.me.com", "domains": ["icloud.com", "me.com", "mac.com"],
               "code": "App 专用密码", "help": "https://account.apple.com/",
               "steps": "打开 account.apple.com →「登录与安全」→「App 专用密码」→ 生成一个，填进来。"},
    "exmail": {"name": "腾讯企业邮", "host": "imap.exmail.qq.com", "domains": [],
               "code": "客户端专用密码", "help": "https://exmail.qq.com/",
               "steps": "网页版企业邮 →「设置」→「客户端设置」→ 勾上「开启 IMAP/SMTP 服务」；开了安全登录的话，在「微信绑定」→「客户端专用密码」里生成一个填进来。"},
    "aliyun": {"name": "阿里企业邮", "host": "imap.qiye.aliyun.com", "domains": [],
               "code": "三方客户端密码", "help": "https://qiye.aliyun.com/",
               "steps": "网页版企业邮 →「设置」→「账户与安全」→ 开启「三方客户端安全密码」，生成后填进来（没开的话就用登录密码）。"},
    "qiye163": {"name": "网易企业邮", "host": "imap.qiye.163.com", "domains": [],
                "code": "客户端授权密码", "help": "https://qiye.163.com/",
                "steps": "网页版企业邮 →「设置」→「客户端设置」→ 开启 IMAP，并在「客户端授权密码」里生成一个填进来。"},
    "outlook": {"name": "Outlook / Hotmail", "host": "outlook.office365.com",
                "domains": ["outlook.com", "hotmail.com", "live.com", "msn.com", "outlook.cn", "live.cn"],
                "code": "", "help": "", "oauth": "microsoft", "steps": "用微软账号授权即可，不需要密码或授权码。"},
    "other": {"name": "其他邮箱", "host": "", "domains": [], "code": "密码或授权码", "help": "",
              "steps": "填邮箱的 IMAP 服务器地址（在邮箱的「设置 → 客户端 / IMAP」里能找到，一般是 imap.你的域名），端口一般是 993。"},
}
# Microsoft stopped signing programs in with a password or app code (outlook.com since 2024-09; most companies on
# Microsoft 365 too): it takes Microsoft's own sign-in, which this does not do.
MICROSOFT = ["outlook.com", "hotmail.com", "live.com", "msn.com", "outlook.cn", "live.cn"]
BY_MX = [("google.com", "gmail"), ("googlemail.com", "gmail"), ("exmail.qq.com", "exmail"), ("qq.com", "qq"),
         ("mxhichina.com", "aliyun"), ("aliyun.com", "aliyun"), ("qiye.163.com", "qiye163"), ("163.com", "163"),
         ("icloud.com", "icloud"), ("me.com", "icloud")]
NOT_PEOPLE = re.compile(r"no-?reply|do-?not-?reply|notification|notice|mailer-daemon|postmaster|bounce|newsletter|"
                        r"system|service|support|marketing|news@|info@|alert|digest|robot|bot@|admin@|team@|hello@", re.I)
AUTO = re.compile(r"自动回复|auto[- ]?reply|out of office|不在办公室|退信|delivery status|undeliver", re.I)

imaplib.Commands.setdefault("ID", ("NONAUTH", "AUTH", "SELECTED"))


# ---- accounts --------------------------------------------------------------------------------------------

def domain_of(address):
    return str(address or "").rsplit("@", 1)[-1].strip().lower()


def preset_for(address):
    d = domain_of(address)
    return next((k for k, p in PRESETS.items() if d in p["domains"]), "other")


def host_of(account):
    """The IMAP server: the one typed in, else the preset's (163 → imap.163.com, 126 → imap.126.com)."""
    if str(account.get("host") or "").strip():
        return account["host"].strip()
    p = PRESETS.get(account.get("provider") or preset_for(account.get("address"))) or PRESETS["other"]
    d = domain_of(account.get("address")).removeprefix("vip.")
    return p["host"].replace("{domain}", d if d in ("163.com", "126.com", "yeah.net", "188.com") else "163.com")


def accounts(config):
    return [a for a in (getattr(config, "mail_accounts", None) or []) if isinstance(a, dict) and a.get("address")
            and (a.get("password") or a.get("auth") == "oauth")]


def public(account):
    """An account as the page sees it: never the password."""
    p = account.get("provider") or preset_for(account.get("address"))
    return {"address": account.get("address"), "provider": p, "name": PRESETS.get(p, PRESETS["other"])["name"],
            "host": host_of(account), "enabled": account.get("enabled", True) is not False,
            "auth": "oauth" if account.get("auth") == "oauth" else "code"}


def mx(domain):
    """The mail servers a domain hands its mail to (lowercase), or [] when that cannot be looked up."""
    import subprocess
    if not re.fullmatch(r"[a-z0-9.-]{3,120}", domain or ""):
        return []
    try:
        done = subprocess.run(["nslookup", "-type=mx", domain], capture_output=True, text=True, timeout=8,
                              encoding="utf-8", errors="replace", creationflags=outside.NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return []
    return [m.rstrip(".").lower() for m in re.findall(r"mail exchanger\s*=\s*(?:\d+\s+)?(\S+)", done.stdout or "", re.I)]


def reachable(host, port=993, timeout=8):
    """An IMAP server answers there: its greeting, not just an open port (a proxy in TUN / fake-IP mode accepts any
    connection, even to a server that does not exist)."""
    try:
        imap = imaplib.IMAP4_SSL(host, port, timeout=timeout)
    except (OSError, imaplib.IMAP4.error, ValueError):
        return False
    ok = str(getattr(imap, "welcome", b"") or b"")[:20].find("OK") >= 0
    _close(imap)
    return ok


def probe(address, oauth=None):
    """Before any code is typed: can this mailbox be read at all, and where. {"ok", "provider", "name", "host", "why"?}.
    ok False says why it cannot (Microsoft's sign-in, a server that does not answer)."""
    address = str(address or "").strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", address):
        return {"ok": False, "why": "邮箱地址不对。"}
    domain = domain_of(address)
    kind = preset_for(address)
    servers = [] if kind != "other" else mx(domain)
    oauth = oauth or {}
    if domain in MICROSOFT or any(m.endswith(("outlook.com", "office365.com", "outlook.cn")) for m in servers):
        if oauth.get("microsoft"):
            return {"ok": True, "provider": "outlook", "name": PRESETS["outlook"]["name"], "host": PRESETS["outlook"]["host"],
                    "oauth": "microsoft"}
        return {"ok": False, "provider": "other", "name": "微软邮箱（Outlook / Microsoft 365）", "host": "",
                "why": "微软邮箱不再允许用密码或授权码给别的程序登录，要走微软自己的账号授权，超级清单现在还接不了。可以在 Outlook 里设置把邮件自动转发到一个 QQ / 163 邮箱，再接那个。"}
    if kind == "other":
        kind = next((k for suffix, k in BY_MX if any(m == suffix or m.endswith("." + suffix) for m in servers)), "other")
    host = host_of({"address": address, "provider": kind}) if kind != "other" else f"imap.{domain}"
    if not reachable(host):
        if kind == "gmail":
            return {"ok": False, "provider": kind, "name": PRESETS[kind]["name"], "host": host,
                    "why": "这台电脑现在连不上 Gmail 的服务器（imap.gmail.com）。在国内要开代理，而且要是全局 / TUN 模式，普通的浏览器代理不管用。"}
        if kind == "other":
            return {"ok": None, "provider": kind, "name": PRESETS[kind]["name"], "host": "",
                    "why": f"没找到这个邮箱的 IMAP 服务器（试过 {host}）。在邮箱的「设置 → 客户端 / IMAP」里找到服务器地址，填在下面。"}
        return {"ok": False, "provider": kind, "name": PRESETS[kind]["name"], "host": host,
                "why": f"这台电脑现在连不上 {host}：看看网络，或者公司网络是不是挡了 993 端口。"}
    out = {"ok": True, "provider": kind, "name": PRESETS[kind]["name"], "host": host}
    if PRESETS[kind].get("oauth") and oauth.get(PRESETS[kind]["oauth"]):
        out["oauth"] = PRESETS[kind]["oauth"]
    return out


# ---- talking to the server --------------------------------------------------------------------------------

def _say(exc):
    """What went wrong, in words the owner can act on."""
    text = str(exc.args[0] if getattr(exc, "args", None) else exc)
    if isinstance(exc, bytes):
        text = exc.decode("utf-8", "replace")
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    low = text.lower()
    if "unsafe login" in low or "blocked" in low:
        return "邮箱拦下了这次登录：在网页版邮箱的设置里打开 IMAP 服务，用生成的授权码登录。"
    if "authenticationfailed" in low or "authentication failed" in low or "login fail" in low or "invalid credentials" in low \
            or "password" in low or "auth" in low or "认证" in text or "密码" in text:
        return "邮箱登录不了：要填的是授权码 / 应用专用密码，不是平时的登录密码；也看一下邮箱设置里 IMAP 是不是开了。"
    if "imap" in low and ("disabled" in low or "not enabled" in low or "禁用" in text or "未开启" in text):
        return "这个邮箱还没开 IMAP：在网页版邮箱的设置里打开 IMAP 服务。"
    return f"邮箱连不上：{text[:100]}"


def connect(account):
    """A signed-in, read-only IMAP connection. MatrixError with what to do when it fails."""
    host, port = host_of(account), int(account.get("port") or 993)
    if not host:
        raise MatrixError("没填邮箱的 IMAP 服务器。")
    try:
        imap = imaplib.IMAP4_SSL(host, port, timeout=TIMEOUT)
    except (OSError, socket.timeout, imaplib.IMAP4.error) as exc:
        if host == "imap.gmail.com":
            raise MatrixError("连不上 Gmail 的服务器：在国内要开代理，而且要是全局 / TUN 模式。") from None
        raise MatrixError(f"连不上邮箱服务器 {host}（{type(exc).__name__}）：看看网络，或者服务器地址对不对。") from None
    try:
        if account.get("auth") == "oauth":
            from .mailoauth import xoauth2
            if not account.get("_token"):
                _close(imap)
                raise MatrixError("这个邮箱还没授权，请点「授权」。")
            imap.authenticate("XOAUTH2", lambda _: xoauth2(account["address"], account["_token"]))
        else:
            imap.login(account["address"], account["password"])
        if "ID" in imap.capabilities:   # 163 / 126 refuse 「Unsafe Login」 to a program that does not say who it is
            try:
                imap._simple_command("ID", '("name" "SuperList" "version" "1.0" "vendor" "SuperList")')
            except imaplib.IMAP4.error:
                pass
    except imaplib.IMAP4.error as exc:
        _close(imap)
        raise MatrixError("邮箱授权已失效，请重新点「授权」。" if account.get("auth") == "oauth" else _say(exc)) from None
    except (OSError, socket.timeout) as exc:
        _close(imap)
        raise MatrixError(f"邮箱连到一半断了（{type(exc).__name__}）。") from None
    return imap


def _close(imap):
    try:
        imap.logout()
    except Exception:
        pass


def _folders(imap):
    """INBOX, and the sent folder (by its \\Sent mark; else by the usual names)."""
    sent = None
    try:
        typ, rows = imap.list()
    except imaplib.IMAP4.error:
        rows = []
    names = []
    for raw in rows or []:
        line = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
        found = re.match(r'\((?P<flags>[^)]*)\)\s+(?:"[^"]*"|NIL)\s+(?P<name>.+)$', line)
        if not found:
            continue
        name = found.group("name").strip()
        names.append(name)
        if "\\sent" in found.group("flags").lower():
            sent = name
    if not sent:
        usual = ('"Sent Messages"', '"[Gmail]/Sent Mail"', '"Sent Items"', "Sent", '"Sent"', "&XfJT0ZAB-", '"&XfJT0ZAB-"')
        sent = next((n for n in names if n in usual), None)
    return [("INBOX", False)] + ([(sent, True)] if sent else [])


def _decode(value):
    try:
        return str(make_header(decode_header(str(value or ""))))
    except Exception:
        return str(value or "")


def _body(msg):
    """The words of a message: its plain text, else its HTML without tags; quoted earlier mail cut off."""
    plain = rich = ""
    for part in msg.walk() if msg.is_multipart() else [msg]:
        if part.get_content_maintype() != "text" or part.get("Content-Disposition", "").lower().startswith("attachment"):
            continue
        try:
            text = part.get_content()
        except Exception:
            payload = part.get_payload(decode=True) or b""
            text = payload.decode(part.get_content_charset() or "utf-8", "replace")
        if part.get_content_subtype() == "plain" and not plain:
            plain = text
        elif part.get_content_subtype() == "html" and not rich:
            rich = text
    if not plain and rich:
        rich = re.split(r"(?i)<blockquote\b|<div\b[^>]*(?:gmail_quote|divRplyFwdMsg)", rich, maxsplit=1)[0]
        rich = re.sub(r"(?i)<br\s*/?>|</(?:div|p)>", "\n", rich)
        plain = html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<(script|style).*?</\1>", " ", rich)))
    lines = []
    for line in plain.splitlines():
        s = line.strip()
        if s.startswith(">") or re.match(r"^(-{2,}\s*原始邮件|-{3,}\s*Original Message|On .+ wrote:|在 .+ 写道[：:]|发件人[：:]|From:)", s):
            break   # what follows is the mail being replied to
        if s:
            lines.append(s)
    return " ".join(" ".join(lines).split())


def _bulk(msg, sender):
    """A newsletter, notice or auto-reply: nobody is asking the owner anything."""
    if msg.get("List-Unsubscribe") or msg.get("List-Id"):
        return True
    if str(msg.get("Precedence") or "").lower() in ("bulk", "list", "junk"):
        return True
    if str(msg.get("Auto-Submitted") or "no").lower() != "no" or msg.get("X-Autoreply") or msg.get("X-Autorespond"):
        return True
    return bool(NOT_PEOPLE.search(sender)) or bool(AUTO.search(_decode(msg.get("Subject"))))


def _read_folder(imap, folder, sent, since, seen, me, now):
    """The messages in one folder after the last one read: [{peer, name, group, line}], the new last uid, and
    whether more are left for the next round."""
    typ, _ = imap.select(folder, readonly=True)
    if typ != "OK":
        return [], seen, False
    raw = (imap.response("UIDVALIDITY")[1] or [b""])[0] or b""
    validity = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
    last = int(seen.get("uid") or 0) if seen.get("validity") == validity else 0
    query = f"UID {last + 1}:*" if last else f"SINCE {since.strftime('%d-%b-%Y')}"
    typ, data = imap.uid("SEARCH", None, query)
    uids = sorted(int(u) for u in (data[0] or b"").split() if int(u) > last) if typ == "OK" else []
    per = SENT_PER_ROUND if sent else PER_ROUND
    behind, uids = len(uids) > per, uids[:per]
    lines = []
    for uid in uids:
        typ, got = imap.uid("FETCH", str(uid), "(BODY.PEEK[])")
        raw = next((part[1] for part in got or [] if isinstance(part, tuple) and len(part) > 1), None) if typ == "OK" else None
        if not raw:
            continue
        msg = message_from_bytes(raw, policy=policy.default)
        name, address = parseaddr(_decode(msg.get("From")))
        try:
            at = parsedate_to_datetime(msg.get("Date")).astimezone(now.tzinfo)
        except Exception:
            at = now
        if at < since:
            continue
        to_pairs = [(n, a.lower()) for n, a in getaddresses([_decode(msg.get("To"))]) if a]
        to = {a for _, a in to_pairs}
        cc = {a.lower() for _, a in getaddresses([_decode(msg.get("Cc"))]) if a}
        if not sent and (address.lower() == me or _bulk(msg, f"{name} {address}")):
            continue
        subject, words = _decode(msg.get("Subject")).strip(), _body(msg)
        text = (f"【{subject}】" if subject else "") + words[:BODY_CHARS]
        if not text.strip():
            continue
        mid = str(msg.get("Message-ID") or uid)
        if sent:
            peer_name, peer = next(((n, a) for n, a in to_pairs if a != me), ("", ""))
            others = (to | cc) - {me}
            lines.append({"peer": peer or "收件人", "name": peer_name.strip(), "group": len(others) > 1, "line": {
                "id": mid, "at": at.strftime("%Y-%m-%d %H:%M"), "sender": "我", "text": text, "mine": True}})
        else:
            direct = me in to
            lines.append({"peer": address.lower() or name, "name": name.strip(), "group": not direct or len(to | cc) > 1, "line": {
                "id": mid, "at": at.strftime("%Y-%m-%d %H:%M"), "sender": name or address, "text": text,
                "mine": False, "at_me": direct and len(to) == 1,
                "reply_source": {"sender_id": address.lower(), "identity_known": bool(address and me),
                                 "route": {"kind": "mail", "address": address.lower(), "subject": subject, "message_id": mid}}}})
    return lines, {"validity": validity, "uid": max([last, *uids])}, behind


def _folders_sent_first(imap):
    return sorted(_folders(imap), key=lambda f: not f[1])


def read_account(account, seen, now, *, days=DAYS):
    """Everything new in one mailbox: ([chat], new places). MatrixError when it cannot be read at all.
    A chat is one other person (by address), with what they wrote and what the owner wrote them, in time order."""
    imap = connect(account)
    me = account["address"].strip().lower()
    since = now - timedelta(days=days)
    places = dict(seen)
    names = dict(seen.get("names") or {})          # address → how that person signs (their From), kept across rounds
    got_all = []
    try:
        for folder, sent in _folders_sent_first(imap):
            key = "sent" if sent else "inbox"
            if not sent and places.get("sent_behind"):
                continue                            # the owner's replies first: the inbox waits for them
            try:
                got, places[key], behind = _read_folder(imap, folder, sent, since, seen.get(key) or {}, me, now)
            except (imaplib.IMAP4.error, OSError, socket.timeout):
                if not sent:
                    raise
                continue
            if sent:
                places["sent_behind"] = behind
            got_all += got
    except (imaplib.IMAP4.error, OSError, socket.timeout) as exc:
        raise MatrixError(_say(exc) if isinstance(exc, imaplib.IMAP4.error) else f"读邮件时断了（{type(exc).__name__}）。") from None
    finally:
        _close(imap)
    for g in got_all:
        if not g["line"]["mine"] and g["name"]:
            names[g["peer"]] = g["name"]
    for g in got_all:
        if g["line"]["mine"] and g["name"] and g["peer"] not in names:
            names[g["peer"]] = g["name"]
    chats = {}
    for g in got_all:
        cid = f"{me}|{g['peer']}"
        chat = chats.setdefault(cid, {"id": cid, "name": names.get(g["peer"]) or g["peer"], "group": g["group"], "lines": []})
        chat["group"] = chat["group"] and g["group"]
        chat["lines"].append({**g["line"], "group": g["group"]})
    for chat in chats.values():
        chat["lines"].sort(key=lambda ln: ln["at"])
    places["names"] = dict(list(names.items())[-NAMES_KEPT:])
    return list(chats.values()), places


# ---- rounds -------------------------------------------------------------------------------------------------

WANTS_ROOT = True   # the listener passes the project folder: authorized mailboxes keep their tokens under state/


def with_token(root, config, account):
    """The account ready to connect: an authorized one gets a fresh access token (MatrixError when it cannot)."""
    if account.get("auth") != "oauth":
        return account
    from .mailoauth import access_token
    return {**account, "_token": access_token(root, config, account["address"])}


def collect(config, state, now, root=None):
    """What is new in every mailbox that is on. Slow; no lock; no writes."""
    read = {"chats": [], "places": {}, "problems": {}, "read": []}
    for account in accounts(config):
        if account.get("enabled", True) is False:
            continue
        address = account["address"].strip().lower()
        try:
            account = with_token(root, config, account) if root else account
            chats, places = read_account(account, state.get(f"mail:place:{address}") or {}, now)
        except MatrixError as exc:
            read["problems"][address] = str(exc)
            continue
        read["chats"] += chats
        read["places"][address] = places
        read["read"].append(address)
    return read


def store(config, root, state, now, read):
    """File what collect() read. Quick; call under the project lock."""
    out = outside.file_lines(config, root, state, now, SOURCE, read["chats"], me=[])
    for address, places in read["places"].items():
        state.set(f"mail:place:{address}", places)
    status = dict(state.get("mail:status") or {})
    stamp = now.strftime("%m-%d %H:%M")
    for address in read["read"]:
        status[address] = {"ok": True, "at": stamp}
    for address, why in read["problems"].items():
        status[address] = {"ok": False, "at": stamp, "error": why[:160]}
    state.set("mail:status", status)
    return {"read": len(read["read"]), "problems": len(read["problems"]), **out}


def check(account):
    """Can this mailbox be read: {"ok", "error"?, "folders"}."""
    try:
        imap = connect(account)
    except MatrixError as exc:
        return {"ok": False, "error": str(exc)}
    try:
        folders = [f for f, _ in _folders(imap)]
        typ, _ = imap.select("INBOX", readonly=True)
        return {"ok": typ == "OK", "folders": folders, **({} if typ == "OK" else {"error": "登录上了，但打不开收件箱。"})}
    except (imaplib.IMAP4.error, OSError) as exc:
        return {"ok": False, "error": _say(exc)}
    finally:
        _close(imap)
