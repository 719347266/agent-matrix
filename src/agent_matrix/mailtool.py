"""查邮件（只读）：做事的 AI 用超级清单已经接好的邮箱找邮件、读全文，不用自己装别的邮件工具。

    xinxiang mail search "关键词" [--peer 对方邮箱] [--days 30] [--limit 10]
    xinxiang mail read <id>                       一封的全文（search / thread 给的 id）
    xinxiang mail thread <对方邮箱> [--days 60]     和这个人的往来：TA 的来信和本人的回信，按时间排

用的是超级清单已保存的邮箱授权：授权码账号用 IMAP 登录，一键授权的账号用 XOAUTH2。只读：文件夹以只读方式打开，
邮件用 BODY.PEEK 取，不会标已读、不会移动或删除。输出是 JSON，不含密码、授权码或令牌。

Claude / Codex 做事时在沙箱里：连不上邮箱服务器（Claude）、也写不了 state/（续期的令牌存不下）。这时命令不自己连，
把要查的写进做事文件夹里的 .xinxiang-mail/（沙箱里唯一能写的地方），由做事的程序（不在沙箱里）在它每个节拍里代查、
把结果写回来（relay_dir / serve）。不在沙箱里的 AI（外部接入的）直接查。不管哪条路，失败都只给一句中文，不报栈。
"""
import argparse
from datetime import datetime, timedelta
import os
import threading
import time
import uuid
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
RELAY_ENV = "XINXIANG_MAIL_DIR"
RELAY_WAIT = 150    # seconds the AI's command waits for the answer
_SERVING = set()
_SERVING_LOCK = threading.Lock()


def failed(why):
    """The one sentence the AI gets when mail cannot be looked up: say so in the deliverable, do not go around it."""
    why = str(why or "").strip().rstrip("。") or "原因不明"
    return {"ok": False, "error": f"查不到邮件：{why}。请在交付里注明这部分需要本人确认，不要改用别的邮件工具。"}


def relay_dir(workdir):
    return Path(workdir) / ".xinxiang-mail"


def run(root, config, op, args):
    """One lookup, done here (outside any sandbox); never raises, never shows a credential."""
    try:
        if op == "search":
            return {"ok": True, **search(root, config, args.get("query"), peer=args.get("peer"), days=args.get("days", 30),
                                         limit=args.get("limit", 10))}
        if op == "thread":
            return {"ok": True, **thread(root, config, args.get("peer"), days=args.get("days", 60), limit=args.get("limit", 8))}
        if op == "read":
            return {"ok": True, **read(root, config, args.get("id"))}
        return failed("不认识这个命令")
    except MatrixError as exc:
        return failed(exc)
    except Exception as exc:   # a server that answers oddly, a file that cannot be written: one sentence, no stack
        return failed(f"邮箱这次没能读（{type(exc).__name__}）")


def _write(path, data):
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:6]}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def ask(folder, op, args, wait=RELAY_WAIT):
    """In the sandbox: leave the request in the folder and wait for the program doing the job to answer it."""
    folder = Path(folder)
    try:
        folder.mkdir(parents=True, exist_ok=True)
        rid = uuid.uuid4().hex[:12]
        _write(folder / f"req-{rid}.json", {"op": op, "args": args})
    except OSError as exc:
        return failed(f"写不了查询请求（{type(exc).__name__}）")
    answer, until = folder / f"res-{rid}.json", time.monotonic() + wait
    while time.monotonic() < until:
        if answer.is_file():
            try:
                out = json.loads(answer.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                out = failed("结果没读出来")
            answer.unlink(missing_ok=True)
            return out
        time.sleep(0.5)
    (folder / f"req-{rid}.json").unlink(missing_ok=True)
    return failed("等了几分钟后台都没有回应")


def serve(root, config, folder):
    """Outside the sandbox (the program doing the job, every tick): answer what the AI asked, each in its own thread
    so the job's own loop never waits on a mail server."""
    folder = Path(folder)
    if not folder.is_dir():
        return 0
    started = 0
    for req in sorted(folder.glob("req-*.json")):
        rid = req.stem[4:]
        with _SERVING_LOCK:
            if rid in _SERVING:
                continue
            _SERVING.add(rid)
        try:
            data = json.loads(req.read_text(encoding="utf-8"))
            req.unlink(missing_ok=True)
        except (OSError, ValueError):
            with _SERVING_LOCK:
                _SERVING.discard(rid)
            continue

        def answer(data=data, rid=rid):
            try:
                out = run(root, config, str(data.get("op") or ""), data.get("args") if isinstance(data.get("args"), dict) else {})
                _write(folder / f"res-{rid}.json", out)
            except OSError:
                pass
            finally:
                with _SERVING_LOCK:
                    _SERVING.discard(rid)
        threading.Thread(target=answer, daemon=True, name="xinxiang-mail").start()
        started += 1
    return started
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
    from .spaces import command_config
    args.config = command_config(p, args.config)
    if args.command == "search":
        given = {"query": args.query, "peer": args.peer, "days": args.days, "limit": args.limit}
    elif args.command == "thread":
        given = {"peer": args.peer, "days": args.days, "limit": args.limit}
    else:
        given = {"id": args.id}
    if os.environ.get(RELAY_ENV):   # inside the sandbox of a job: the program doing the job looks it up
        out = ask(os.environ[RELAY_ENV], args.command, given)
    else:
        try:
            path = args.config.resolve()
            out = run(Path(root) if root else path.parent, load(path), args.command, given)
        except Exception as exc:
            out = failed(f"读不了超级清单的设置（{type(exc).__name__}）")
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
