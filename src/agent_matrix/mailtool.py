"""查邮件（只读）：做事的 AI 用超级清单已经接好的邮箱找邮件、读全文，不用自己装别的邮件工具。

    xinxiang mail search "关键词" [--peer 对方邮箱] [--days 30] [--limit 10]
    xinxiang mail read <id>                       一封的全文（search / thread 给的 id）
    xinxiang mail thread <对方邮箱> [--days 60]     和这个人的往来：TA 的来信和本人的回信，按时间排

用的是超级清单已保存的邮箱授权：授权码账号用 IMAP 登录，一键授权的账号用 XOAUTH2。只读：文件夹以只读方式打开，
邮件用 BODY.PEEK 取，不会标已读、不会移动或删除。输出是 JSON，不含密码、授权码或令牌。
"""
import argparse
from datetime import datetime, timedelta
from email import message_from_bytes, policy
from email.utils import getaddresses, parseaddr, parsedate_to_datetime
import imaplib
import json
import socket
import sys
from pathlib import Path

from .models import MatrixError
from .sources import mail
from .timeutil import TZ

SCAN = 200          # newest messages looked at per folder and search
READ_CHARS = 12000
SNIPPET = 240


def _accounts(root, config, address=None):
    out = []
    for a in mail.accounts(config):
        if a.get("enabled", True) is False or (address and a["address"].strip().lower() != address):
            continue
        out.append(mail.with_token(root, config, a))
    if not out:
        raise MatrixError("超级清单里还没有接入邮箱：请本人在「设置 → 数据接入 → 邮箱」接入后再查。" if not address
                          else f"超级清单里没有 {address} 这个邮箱。")
    return out


def _uids(imap, criteria):
    typ, data = imap.uid("SEARCH", None, *criteria)
    return sorted(int(u) for u in (data[0] or b"").split()) if typ == "OK" else []


def _fetch(imap, uid):
    typ, got = imap.uid("FETCH", str(uid), "(BODY.PEEK[])")
    raw = next((p[1] for p in got or [] if isinstance(p, tuple) and len(p) > 1), None) if typ == "OK" else None
    return message_from_bytes(raw, policy=policy.default) if raw else None


def _entry(account, kind, uid, msg, words):
    name, address = parseaddr(mail._decode(msg.get("From")))
    try:
        at = parsedate_to_datetime(msg.get("Date")).astimezone(TZ).strftime("%Y-%m-%d %H:%M")
    except Exception:
        at = ""
    to = ", ".join(a for _, a in getaddresses([mail._decode(msg.get("To"))]) if a)
    return {"id": f"{account['address']}|{kind}|{uid}", "folder": "已发送" if kind == "sent" else "收件箱",
            "from": f"{name} <{address}>".strip() if name else address, "to": to, "date": at,
            "subject": mail._decode(msg.get("Subject")).strip(), "text": words}


def _folders(imap):
    return [(folder, "sent" if sent else "inbox") for folder, sent in mail._folders(imap)]


def _scan(root, config, *, criteria_for, keep, days, limit, chars=SNIPPET, address=None):
    since = (datetime.now(TZ) - timedelta(days=max(1, min(int(days), 365)))).strftime("%d-%b-%Y")
    found, problems = [], []
    for account in _accounts(root, config, address):
        try:
            imap = mail.connect(account)
        except MatrixError as exc:
            problems.append(f"{account['address']}：{exc}")
            continue
        try:
            for folder, kind in _folders(imap):
                typ, _ = imap.select(folder, readonly=True)
                if typ != "OK":
                    continue
                for uid in reversed(_uids(imap, ["SINCE", since, *criteria_for(kind)])[-SCAN:]):
                    msg = _fetch(imap, uid)
                    if msg is None:
                        continue
                    words = mail._body(msg)
                    if keep(msg, words):
                        found.append(_entry(account, kind, uid, msg, words[:chars]))
        except (imaplib.IMAP4.error, OSError, socket.timeout) as exc:
            problems.append(f"{account['address']}：读的时候断了（{type(exc).__name__}）")
        finally:
            mail._close(imap)
    found.sort(key=lambda e: e["date"], reverse=True)
    return {"messages": found[:max(1, min(int(limit), 50))], **({"problems": problems} if problems else {})}


def search(root, config, query, *, peer=None, days=30, limit=10):
    """Mail whose subject, sender or words contain `query` (any case), newest first."""
    q = str(query or "").strip().lower()
    peer = str(peer or "").strip().lower()
    if not q and not peer:
        raise MatrixError("要给一个关键词，或用 --peer 指定对方邮箱。")

    def keep(msg, words):
        hay = " ".join([mail._decode(msg.get("Subject")), mail._decode(msg.get("From")), mail._decode(msg.get("To")), words]).lower()
        return not q or q in hay
    return _scan(root, config, criteria_for=lambda kind: (["TO" if kind == "sent" else "FROM", peer] if peer else []),
                 keep=keep, days=days, limit=limit)


def thread(root, config, peer, *, days=60, limit=8, chars=1200):
    """The exchange with one person: what they wrote and what the owner wrote them, oldest first."""
    peer = str(peer or "").strip().lower()
    if "@" not in peer:
        raise MatrixError("要给对方的邮箱地址。")
    out = _scan(root, config, criteria_for=lambda kind: ["TO" if kind == "sent" else "FROM", peer],
                keep=lambda msg, words: True, days=days, limit=limit, chars=chars)
    out["messages"].reverse()
    return out


def read(root, config, mail_id):
    """One message in full (its words, the quoted earlier mail cut off; attachment names listed)."""
    try:
        address, kind, uid = str(mail_id).rsplit("|", 2)
        uid = int(uid)
    except ValueError:
        raise MatrixError("id 不对：用 search 或 thread 返回的 id。") from None
    account = _accounts(root, config, address.strip().lower())[0]
    imap = mail.connect(account)
    try:
        folder = next((f for f, k in _folders(imap) if k == kind), None)
        if not folder or imap.select(folder, readonly=True)[0] != "OK":
            raise MatrixError("找不到这封邮件所在的文件夹。")
        msg = _fetch(imap, uid)
        if msg is None:
            raise MatrixError("这封邮件已经不在了。")
        entry = _entry(account, kind, uid, msg, mail._body(msg)[:READ_CHARS])
        entry["cc"] = ", ".join(a for _, a in getaddresses([mail._decode(msg.get("Cc"))]) if a)
        entry["attachments"] = [mail._decode(p.get_filename()) for p in msg.walk() if p.get_filename()]
        return entry
    except (imaplib.IMAP4.error, OSError, socket.timeout) as exc:
        raise MatrixError(f"读的时候断了（{type(exc).__name__}）。") from None
    finally:
        mail._close(imap)


def main(argv=None, root=None):
    from .config import load
    p = argparse.ArgumentParser(prog="xinxiang mail", description="查邮件（只读，用超级清单已接入的邮箱）")
    sub = p.add_subparsers(dest="command", required=True)
    s = sub.add_parser("search", help="按关键词找邮件")
    s.add_argument("query", nargs="?", default="")
    s.add_argument("--peer", help="只看和这个邮箱地址的往来")
    s.add_argument("--days", type=int, default=30)
    s.add_argument("--limit", type=int, default=10)
    r = sub.add_parser("read", help="读一封的全文")
    r.add_argument("id")
    t = sub.add_parser("thread", help="和一个人的往来（来信和本人的回信）")
    t.add_argument("peer")
    t.add_argument("--days", type=int, default=60)
    t.add_argument("--limit", type=int, default=8)
    p.add_argument("--config", type=Path, default=Path("config.yaml"))
    args = p.parse_args(argv)
    path = args.config.resolve()
    root = Path(root) if root else path.parent
    config = load(path)
    try:
        if args.command == "search":
            out = search(root, config, args.query, peer=args.peer, days=args.days, limit=args.limit)
        elif args.command == "thread":
            out = thread(root, config, args.peer, days=args.days, limit=args.limit)
        else:
            out = read(root, config, args.id)
    except MatrixError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps({"ok": True, **out}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
