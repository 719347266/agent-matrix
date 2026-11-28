"""WeChat → the same candidate pile as Feishu chats and Slack. Pure code, no model.

Reads the owner's own WeChat on this computer through the `wechat-cli` command (npm: @canghe_ai/wechat-cli),
which decrypts the local message store. Nothing is sent anywhere: the same filter as the other chats keeps
only lines that can be about the owner's work, and only those are later shown to the model.

The command is slow (about 20 s to list chats, 30 s to read one), so reading is split in two:
  collect()  talks to the command; takes minutes; holds no lock and writes nothing
  store()    files what was read; quick; done under the project lock
A round reads the few chats that changed most recently; the rest wait for the next round.
"""
from datetime import datetime, timedelta
from hashlib import sha1
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading

from .. import db as database
from ..models import MatrixError
from .chats import classify, muted_chat, owner_words, recent_lines, skipped_chat, skipped_text

MAX_CHATS_PER_ROUND = 4
OWNER = "我"   # the sender of a private-chat line the owner wrote, when only the chat list tells it
AMBIGUOUS_HINT = "[提示：此条微信私聊已读、微信未标发送人，多为对方发来后你已看过，少数是你发完又点开窗口；若明显是你指派对方办事（如「你把文件发我」「帮我改下」），不算你的待办]"
LINE = re.compile(r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d)(?::\d\d)?\] (.*?): (.*)$", re.S)
NOT_TEXT = re.compile(r"^\[(图片|视频|语音|表情|动画表情|文件|链接|位置|通话|系统|名片|小程序|转账|红包|拍一拍|引用|合并转发|聊天记录)(?:/[^\]]*)?\]")
ALL = re.compile(r"@(所有人|全体成员|all|All|ALL|everyone)(?![\w])")
NOT_PEOPLE = {"filehelper", "weixin", "notifymessage", "fmessage", "medianote", "floatbottle", "qmessage", "newsapp", "mphelper",
              "brandsessionholder", "brandservicesessionholder"}
PROMO_CHAT = re.compile(r"客服|福利官|公众号|推送|服务号|订阅号|营销|优惠券|招商银行|信用卡|支付宝|微信支付|微信团队")
NO_WINDOW = 0x08000000 if os.name == "nt" else 0


NOW = threading.Event()   # 「开好了，马上试」: the reader in the background program reads at once


def blocked_app(error):
    """macOS keeps WeChat's files from a program without 「完全磁盘访问权限」. When that is why a read failed: the
    program to add there (the app bundle of the Python running 小清's background program), else ""."""
    import sys
    if sys.platform != "darwin" or "Operation not permitted" not in str(error or ""):
        return ""
    if os.environ.get("XIAOBO_APP"):   # started by 超级清单.app: that is what macOS asks about
        return os.environ["XIAOBO_APP"]
    exe = Path(sys.executable).resolve()
    app = next((p for p in [exe, *exe.parents] if p.suffix == ".app"), None)
    if app is None and exe.parent.name == "bin" and (exe.parent.parent / "Resources" / "Python.app").is_dir():
        app = exe.parent.parent / "Resources" / "Python.app"   # a framework Python runs as Python.app: that is what macOS asks about
    return str(app or exe)


def binary(config):
    return getattr(config, "wechat_binary", "") or shutil.which("wechat-cli")


def _why(stderr):
    """The line that says what went wrong: the exception itself, not the packager's 「Failed to execute script」."""
    lines = [ln.strip() for ln in str(stderr or "").splitlines() if ln.strip()]
    if not lines:
        return "微信命令行没有返回内容"
    named = [ln for ln in lines if re.search(r"(Error|Exception|错误|失败|不存在|无法)", ln) and "Failed to execute script" not in ln]
    return (named or lines)[-1][:160]


def _run(cli, *args, timeout=150, tries=2):
    """One `wechat-cli` call, its JSON answer. The command's own words are the error (never message text).
    It sometimes crashes once while WeChat is writing its files: tried again a moment later before giving up."""
    for attempt in range(tries):
        try:
            done = subprocess.run([cli, *args, "--format", "json"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                                  timeout=timeout, creationflags=NO_WINDOW)
        except subprocess.TimeoutExpired:
            raise MatrixError("微信命令行太久没有返回。") from None
        except OSError as exc:
            raise MatrixError(f"微信命令行启动不了（{type(exc).__name__}）。") from None
        if done.returncode == 0 and done.stdout.strip():
            break
        if attempt + 1 < tries and "Failed to execute script" in (done.stderr or ""):
            import time
            time.sleep(3)
            continue
        raise MatrixError(_why(done.stderr))
    try:
        return json.loads(done.stdout)
    except ValueError:
        raise MatrixError("微信命令行返回的不是预期的格式。") from None


# ---- the reading keys ------------------------------------------------------------------------------------
# wechat-cli reads WeChat's encrypted files with keys taken once (`init`). WeChat opens a new message file now and
# then (message_1.db, message_2.db …); its messages cannot be read until the keys are taken again. Then the chat
# list still shows each chat's last message, but its history comes back empty: messages would be lost.

def _cli_home():
    return Path.home() / ".wechat-cli"


def stale_keys(home=None):
    """The message files WeChat writes that have no key: [] when all can be read, None when it cannot be told."""
    home = Path(home) if home else _cli_home()
    try:
        db_dir = Path(json.loads((home / "config.json").read_text(encoding="utf-8")).get("db_dir") or "")
        keys = json.loads((home / "all_keys.json").read_text(encoding="utf-8"))
        files = sorted(f"message/{f.name}" for f in (db_dir / "message").glob("*.db")
                       if re.fullmatch(r"(biz_)?message_\d+\.db", f.name))
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    if not files:
        return None
    return [f for f in files if f not in keys]


def last_senders(cache=None):
    """{private chat id: "me" | "them"}: who wrote the last message of each private chat, from WeChat's own session
    table (the decrypted copy wechat-cli keeps after listing chats). The chat list it prints names no sender in a
    private chat, but the table tells: a message from the other side is unread until the owner reads it, and reading
    moves last_clear_unread_timestamp past it; the owner's own message is never unread, so it stays after the last
    clear. A chat where it cannot be told is left out. {} when the copy cannot be read: nobody is guessed."""
    base = Path(cache) if cache else Path(tempfile.gettempdir()) / "wechat_cli_cache"
    try:
        path = json.loads((base / "_mtimes.json").read_text(encoding="utf-8"))["session/session.db"]["path"]
        db = database.read(path, timeout=1)
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
        return {}
    try:
        rows = db.execute("SELECT username, unread_count, last_clear_unread_timestamp, last_timestamp FROM SessionTable "
                          "WHERE username NOT LIKE '%@chatroom' AND last_timestamp > 0").fetchall()
    except sqlite3.Error:
        return {}
    finally:
        db.close()
    out = {}
    for u, unread, clear, last in rows:
        if int(unread or 0) > 0:
            out[str(u)] = "them"            # sure: the owner's own message is never unread
        elif int(clear or 0) < int(last or 0):
            out[str(u)] = "me"              # never unread since the last read: the owner's own
        # read, cleared after it came: mostly the other side, but also the owner's line when the chat was opened
        # later (checked on real chats: wrong about 1 in 10) → not told, so not filed as the other side's ask
    return out


def _wechat_app():
    """Where WeChat.app is, or None. Common spots first, then Spotlight."""
    for p in ("/Applications/WeChat.app", str(Path.home() / "Applications/WeChat.app")):
        if os.path.isdir(p):
            return p
    try:
        out = subprocess.run(["mdfind", "kMDItemCFBundleIdentifier == 'com.tencent.xinWeChat'"],
                             capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    return next((ln for ln in out.splitlines() if ln.strip().endswith("WeChat.app")), None)


def blocked_by_wechat():
    """True when this WeChat forbids other programs from reading its memory, so the reading keys cannot be taken
    again at all (macOS hardened runtime without a debug entitlement; 微信 4.x on current macOS). None when it
    cannot be told (not macOS, or WeChat not found). The only known workaround is re-signing WeChat itself, which
    超级清单 does not do: it modifies 微信, breaks after every 微信 update, and is against 微信's terms."""
    import sys
    if sys.platform != "darwin":
        return None
    app = _wechat_app()
    if not app:
        return None
    try:
        sig = subprocess.run(["codesign", "-dv", "--verbose=2", app], capture_output=True, text=True, timeout=15)
        ent = subprocess.run(["codesign", "-d", "--entitlements", ":-", app], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return None
    info = (sig.stderr or "") + (sig.stdout or "")
    hardened = "(runtime)" in info or bool(re.search(r"flags=0x[0-9a-f]*", info) and "runtime" in info)
    can_debug = "get-task-allow" in (ent.stdout or "") + (ent.stderr or "")
    return bool(hardened and not can_debug)


def renew(config, *, timeout=240):
    """Take the reading keys again, so WeChat's newest messages can be read. macOS shows its own password box (the
    owner types the computer's password there, never to 小清), Windows its 「以管理员身份运行」 prompt. WeChat must
    be open and signed in. {"ok": True} or {"ok": False, "error", "cancelled"?, "blocked"?}.
    When this WeChat forbids reading its memory, returns blocked at once without asking for a password: there is
    nothing a password could do, so the owner is not made to try."""
    import sys
    cli = binary(config)
    if not cli:
        return {"ok": False, "error": "这台电脑上没有装微信命令行（wechat-cli）。"}
    if sys.platform == "darwin":
        if blocked_by_wechat():
            return {"ok": False, "blocked": True,
                    "error": "你的微信版本不允许其他程序读取聊天记录，所以读不到最新的消息。这是微信自身的安全限制，不是权限没给够；为了不改动你的微信，超级清单不会绕过它。"}
        if subprocess.run(["pgrep", "-x", "WeChat"], capture_output=True).returncode != 0:
            return {"ok": False, "error": "请先打开微信并登录，再试一次。"}
        import platform
        pkg = Path(os.path.realpath(cli)).parent.parent   # …/@canghe_ai/wechat-cli: its native program runs under sudo
        arch = "arm64" if platform.machine() == "arm64" else "x64"
        native = pkg / "node_modules/@canghe_ai" / f"wechat-cli-darwin-{arch}" / "bin/wechat-cli"
        program = str(native if native.exists() else cli)
        home, uid, gid = str(Path.home()), os.getuid(), os.getgid()
        q = lambda v: "'" + str(v).replace("'", "'\\''") + "'"
        # absolute paths: `do shell script with administrator privileges` runs with a bare PATH where chown/env are not found
        script = (f"/usr/bin/env HOME={q(home)} {q(program)} init --force; rc=$?; "
                  f"/usr/sbin/chown -R {uid}:{gid} {q(home + '/.wechat-cli')} 2>/dev/null; exit $rc")
        apple = 'do shell script "{}" with administrator privileges with prompt "超级清单要更新微信的读取钥匙"'.format(
            script.replace("\\", "\\\\").replace('"', '\\"'))
        try:
            done = subprocess.run(["osascript", "-e", apple], capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", timeout=timeout)
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": "更新钥匙太久没有完成，请再试一次。"}
        if done.returncode != 0:
            said = (done.stderr or done.stdout or "").strip()
            if "-128" in said or "canceled" in said.lower() or "取消" in said:
                return {"ok": False, "cancelled": True, "error": "已取消，没有更新。"}
            if "task_for_pid" in said or "重新签名" in said or "重签" in said:   # the block showed up only on trying
                return {"ok": False, "blocked": True,
                        "error": "你的微信版本不允许其他程序读取聊天记录，这是微信自身的安全限制。超级清单不会改动你的微信去绕过它。"}
            return {"ok": False, "error": "更新钥匙没有完成：" + _why(said)}
    elif os.name == "nt":
        ps = f"$p = Start-Process -FilePath '{cli}' -ArgumentList 'init','--force' -Verb RunAs -Wait -PassThru; exit $p.ExitCode"
        try:
            done = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=timeout, creationflags=NO_WINDOW)
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": "更新钥匙太久没有完成，请再试一次。"}
        if done.returncode != 0:
            said = (done.stderr or done.stdout or "").strip()
            if "canceled" in said.lower() or "取消" in said:
                return {"ok": False, "cancelled": True, "error": "已取消，没有更新。"}
            return {"ok": False, "error": "更新钥匙没有完成：" + _why(said)}
    else:
        return {"ok": False, "error": "这台电脑的系统不支持读微信。"}
    left = stale_keys()
    if left:
        return {"ok": False, "error": f"钥匙更新了，但还有 {len(left)} 个消息文件读不了：请确认登录的是同一个微信号，再试一次。"}
    NOW.set()   # read at once, and the chats missed while the keys were old
    return {"ok": True}


def cursors(state):
    """{chat id: timestamp of the last message already read}."""
    return {k[len("wechat:cursor:"):]: int(json.loads(v)) for k, v in
            state.db.execute("SELECT key, value FROM kv WHERE key LIKE 'wechat:cursor:%'")}


def last_sigs(state):
    """{chat id: 'timestamp|last_message'} of the last session preview already processed."""
    out = {}
    for k, v in state.db.execute("SELECT key, value FROM kv WHERE key LIKE 'wechat:sig:%'"):
        try:
            out[k[len("wechat:sig:"):]] = str(json.loads(v) or "")
        except ValueError:
            pass
    return out


def _chat_ok(config, s):
    user, name = str(s.get("username") or ""), str(s.get("chat") or "")
    return (bool(user and name) and not user.startswith(("gh_", "@")) and user not in NOT_PEOPLE
            and not skipped_chat(config, name) and not PROMO_CHAT.search(name))


def collect(config, seen, now, *, run=_run, since_hours=2, max_chats=MAX_CHATS_PER_ROUND, missed=None, stale=None, sessions_limit=40, watched=None, fast_session_only=False, sigs=None,
            senders=None):
    """Read what changed since `seen` ({chat id: timestamp}). Slow; no lock, no writes. Raises MatrixError when
    the command cannot list chats at all.

    When `fast_session_only` is True (macOS WeChat 4.x hardened runtime blocks extracting keys for new message_N.db
    shards, while session.db & contact.db remain readable), skip slow guaranteed-empty `history` calls and capture
    ALL changed sessions immediately from `sessions` — including private chats that were already glanced at on phone
    (`unread=0`) and quote/reply messages — deduplicated via `sigs` (`ts|last_message`)."""
    cli = binary(config)
    if not cli:
        raise MatrixError("这台电脑上没有装微信命令行（wechat-cli）。")
    floor = int((now - timedelta(hours=since_hours)).timestamp())
    sessions = run(cli, "sessions", "--limit", str(sessions_limit))
    watch_set = {str(w).strip() for w in (watched or ()) if str(w).strip()}
    prev_sigs = sigs or {}
    is_watched = lambda s: bool(watch_set and (str(s.get("username") or "") in watch_set or str(s.get("chat") or "") in watch_set))

    def has_change(s, since):
        ts = int(s.get("timestamp") or 0)
        if ts > since:
            return True
        if fast_session_only and ts >= since and ts > 0:
            msg = " ".join(str(s.get("last_message") or "").split())
            sig = f"{ts}|{msg}"
            prev = prev_sigs.get(s["username"], "")
            return bool(msg and prev and sig != prev)
        return False

    changed = [(s, seen.get(s["username"], floor)) for s in sessions if isinstance(s, dict) and (_chat_ok(config, s) or is_watched(s))]
    changed = sorted((x for x in changed if has_change(x[0], x[1])),
                     key=lambda x: (0 if is_watched(x[0]) else 1, -int(x[0]["timestamp"])))
    stale = stale_keys() if stale is None else stale
    todo = changed if fast_session_only else changed[:max_chats]
    if missed and stale == [] and not fast_session_only:   # the keys are new again: read the chats that were missed, from where they stopped
        by_user = {s["username"]: s for s in sessions if isinstance(s, dict) and s.get("username")}
        again = [(by_user[u], int(t)) for u, t in sorted(missed.items(), key=lambda x: -int(x[1])) if u in by_user]
        todo = [x for x in todo if x[0]["username"] not in missed] + again[:max_chats]
    chats, behind = [], 0
    # who wrote each private chat's last line (last_senders); a stand-in command (tests) never reads this computer's WeChat
    who = senders if senders is not None else (
        last_senders() if run is _run and any(not x[0].get("is_group") for x in todo) else {})
    for s, since in todo:
        w_chat = is_watched(s)
        if fast_session_only:
            lines = []
        else:
            start = datetime.fromtimestamp(since, now.tzinfo).strftime("%Y-%m-%d %H:%M")
            try:
                lines = run(cli, "history", s["username"], "--start-time", start, "--limit", "80").get("messages") or []
            except MatrixError:
                lines = []   # a chat the command cannot open: do not ask again for the same message
        missing = not lines and int(s.get("timestamp") or 0) > since
        last_from = who.get(s["username"])
        ambiguous = False
        if not lines:
            behind += 1
            lines = _last_line(s, now, watched=w_chat, session_stream=fast_session_only, last_from=last_from)
            ambiguous = bool(lines and not s.get("is_group") and not str(s.get("sender") or "").strip()
                             and int(s.get("unread") or 0) == 0 and last_from is None and (fast_session_only or w_chat))
        msg_preview = " ".join(str(s.get("last_message") or "").split())
        chats.append({"id": s["username"], "name": s["chat"], "group": bool(s.get("is_group")), "upto": int(s["timestamp"]),
                      "lines": lines, "watched": w_chat, "sig": f"{int(s['timestamp'])}|{msg_preview}",
                      **({"ambiguous_sender": True} if ambiguous else {}),
                      **({"missed_since": since} if missing else {})})
    return {"chats": chats, "waiting": max(0, len(changed) - len(chats)), "listed": len(sessions), "behind": behind,
            "stale": stale}


def search_contacts(config, query="", *, limit=30, run=_run):
    """List recent WeChat sessions and search contacts from contact.db + session.db (both readable with existing keys),
    so the owner can find and watch newly added friends even when newer message_N.db shards are locked."""
    cli = binary(config)
    if not cli:
        raise MatrixError("这台电脑上没有装微信命令行（wechat-cli）。")
    q = " ".join(str(query or "").split())
    ql = q.lower()
    out, seen_ids = [], set()

    def add(uid, name, group=False, last="", at=0):
        uid, name = str(uid or "").strip(), " ".join(str(name or "").split())[:60]
        if not uid or not name or uid in seen_ids:
            return
        if uid.startswith(("gh_", "@")) or uid in NOT_PEOPLE:
            return
        seen_ids.add(uid)
        out.append({"id": uid, "name": name, "group": bool(group), "last": " ".join(str(last or "").split())[:80], "at": int(at or 0)})

    try:
        sessions = run(cli, "sessions", "--limit", str(max(40, limit)), timeout=60)
    except MatrixError:
        sessions = []
    if isinstance(sessions, list):
        for s in sessions:
            if not isinstance(s, dict):
                continue
            uid, name = str(s.get("username") or ""), str(s.get("chat") or "")
            if q and ql not in name.lower() and ql not in uid.lower():
                continue
            add(uid, name, bool(s.get("is_group")), s.get("last_message") or "", s.get("timestamp") or 0)

    c_args = ["contacts", "--limit", str(limit)] + (["--query", q] if q else [])
    try:
        contacts = run(cli, *c_args, timeout=60)
    except MatrixError:
        contacts = []
    if isinstance(contacts, dict):
        contacts = contacts.get("contacts") or contacts.get("items") or []
    if isinstance(contacts, list):
        for c in contacts:
            if not isinstance(c, dict):
                continue
            uid = c.get("username") or c.get("wxid") or c.get("id") or ""
            name = c.get("remark") or c.get("nickname") or c.get("nick_name") or c.get("name") or c.get("chat") or ""
            if q and ql not in str(name).lower() and ql not in str(uid).lower():
                continue
            add(uid, name, str(uid).endswith("@chatroom"))
    return out[:limit]


def _last_line(s, now, *, watched=False, session_stream=False, last_from=None):
    """The chat list's last message as one history line; [] when it is not text or it is not clear who said it.
    A private chat names no sender. `last_from` (from SessionTable via last_senders) tells:
    - "me"   → definitely the owner's line (OWNER, kind="我说的")
    - "them" or unread > 0 → definitely the other person's line
    - None + unread == 0 (already read, clear >= last, or cache unavailable):
      In real-time session-stream mode or for explicitly watched friends, DO NOT silently drop it (~90% are real
      incoming messages the owner already glanced at on phone/desktop within the 25s poll window). Keep it with the
      partner as sender and let store() attach AMBIGUOUS_HINT so the AI filters out the rare ~10% owner-to-partner asks."""
    text = " ".join(str(s.get("last_message") or "").split())
    mtype = str(s.get("msg_type") or "").strip()
    allowed = ("文本", "text", "引用", "") if (session_stream or watched) else ("文本", "text")
    if not text or mtype not in allowed or NOT_TEXT.match(text):
        return []
    sender = str(s.get("sender") or "").strip()
    if not sender and not s.get("is_group"):
        if last_from == "me":
            sender = OWNER
        elif last_from == "them" or int(s.get("unread") or 0) > 0:
            sender = s["chat"]
        elif session_stream or watched:
            sender = s["chat"]
    if not sender:
        return []
    return [f"[{datetime.fromtimestamp(int(s['timestamp']), now.tzinfo).strftime('%Y-%m-%d %H:%M')}] {sender}: {text}"]


def _not_for_owner(kind, mode, text, from_owner, muted, *, watched=False):
    """Why a WeChat line is not for the owner (None: it may be). WeChat groups are mostly not work: only a line that
    @-s the owner by name or names them is (unless the owner explicitly watched this group); @所有人 is everyone's, mostly ads.
    In a private chat, what the other person says may be for them."""
    if not kind:
        return "只是客套话或表情"
    if muted and kind != "@你":
        return "这个会话设成只看 @你"
    if mode == "group" and not from_owner and kind not in ("@你", "找你的"):
        if ALL.search(text):
            return "@所有人，不是点名找你"
        if not watched:
            return "群里没有点名找你"
    return None   # the owner's own words (a promise in a group), watched groups, and private chats: the AI judges


def store(config, root, state, now, read):
    """File what collect() read: candidates into chat_candidates, cursors forward. Quick; call under the lock."""
    names = owner_words(config)
    me = state.get("wechat:me") or ""
    kept = scanned = 0
    missed = dict(state.get("wechat:missed") or {})
    # private chats first: they tell which name is the owner's, so the owner's own words in a group are known as theirs
    for chat in sorted(read["chats"], key=lambda c: bool(c["group"])):
        mode, cname = ("group" if chat["group"] else "p2p"), "微信 · " + chat["name"]
        muted = muted_chat(config, chat["name"])   # a chat the owner muted: only someone @-ing them gets through
        history_key = "wechat:recent:" + chat["id"]
        history = recent_lines(state, history_key)
        for raw in chat["lines"]:
            found = LINE.match(str(raw))
            if not found:
                continue
            sent, sender, text = found.group(1), found.group(2).strip(), " ".join(found.group(3).split())
            if mode == "p2p" and sender and sender not in (chat["name"], OWNER) and not me:
                me = sender   # in a private chat whoever is not the other person is the owner: that is their WeChat name
                state.set("wechat:me", me)
            from_owner = bool(sender) and (sender in (me, OWNER) or (mode == "p2p" and sender != chat["name"]))
            if not text or NOT_TEXT.match(text) or skipped_text(config, text):
                continue
            scanned += 1
            mine = names | ({me} if len(me) >= 2 else set())
            kind = classify(text, from_owner=from_owner, chat_mode=mode, names=mine,
                            mentioned=not from_owner and any("@" + w in text for w in mine))
            why = _not_for_owner(kind, mode, text, from_owner, muted, watched=bool(chat.get("watched")))
            if why is not None:   # a group's chatter, @所有人, an ad: not looked at by the AI, and nobody from it is filed
                history.append(f"{'我' if from_owner else sender}：{text[:120]}")
                continue
            mid = "wechat:" + sha1(f"{chat['id']}|{sent}|{sender}|{text}".encode("utf-8")).hexdigest()[:24]
            ctx = list(history[-2:])
            if chat.get("ambiguous_sender") and mode == "p2p" and not from_owner:
                ctx.append(AMBIGUOUS_HINT)
            state.db.execute("INSERT OR IGNORE INTO chat_candidates VALUES (?,?,?,?,?,?,?,?,?,?,?,NULL)", (
                mid, chat["id"], cname, mode, sender, "我" if from_owner else sender, sent, text[:500],
                json.dumps(ctx, ensure_ascii=False), kind, "pending"))
            kept += state.db.execute("SELECT changes()").fetchone()[0]
            history.append(f"{'我' if from_owner else sender}：{text[:120]}")
        state.set(history_key, history[-2:])
        state.set("wechat:cursor:" + chat["id"], chat["upto"])
        if chat.get("sig"):
            state.set("wechat:sig:" + chat["id"], chat["sig"])
        if chat.get("missed_since") is not None:   # read again once the keys are new (kept no longer than 3 days)
            missed.setdefault(chat["id"], chat["missed_since"])
        else:
            missed.pop(chat["id"], None)
    floor = int((now - timedelta(days=3)).timestamp())
    state.set("wechat:missed", {k: v for k, v in missed.items() if int(v) >= floor})
    state.db.commit()
    if kept:
        from .. import activity
        activity.log(root, "detect", f"微信里发现 {kept} 条可能跟你有关的话，很快统一提取")
    state.set("wechat:last-poll", now.isoformat())
    out = {"chats": len(read["chats"]), "messages_scanned": scanned, "candidates": kept, "waiting": read.get("waiting", 0)}
    # behind: chats whose records could not be read this round, so only their last message was looked at
    behind = bool(read["chats"]) and read.get("behind", 0) == len(read["chats"])
    was = (state.get("wechat:status") or {}).get("behind", False)
    stale = read.get("stale")
    blocked = bool(stale) and bool(blocked_by_wechat())   # stale and WeChat forbids reading its memory: no fix possible
    state.set("wechat:status", {"ok": True, "at": now.strftime("%m-%d %H:%M"), "behind": behind if read["chats"] else was, **out,
                                "stale": len(stale) if stale else 0, "missed": len(state.get("wechat:missed") or {}), "blocked": blocked})
    return out


def check(config, *, run=_run):
    """Can WeChat be read right now? {"ok", "chats" | "error"}: for the settings page and the setup check."""
    cli = binary(config)
    if not cli:
        return {"ok": False, "installed": False, "error": "这台电脑上没有装微信命令行（wechat-cli）。"}
    try:
        sessions = run(cli, "sessions", "--limit", "5", timeout=90)
        return {"ok": True, "installed": True, "chats": len(sessions)}
    except MatrixError as exc:
        blocked = blocked_app(exc)   # still no 完全磁盘访问权限: the page keeps asking for it
        return {"ok": False, "installed": True, "error": str(exc), **({"fda": blocked} if blocked else {})}


def dry_run(config, *, hours=24, run=_run, max_chats=MAX_CHATS_PER_ROUND):
    """Read WeChat, return what the filter keeps. Throwaway state: no cursor moves, nothing is written."""
    import tempfile
    from pathlib import Path
    from ..state import State
    from ..timeutil import TZ
    from .chats import pending
    tmp = Path(tempfile.mkdtemp())
    state = State(tmp / "state.db")
    try:
        now = datetime.now(TZ)
        out = store(config, tmp, state, now, collect(config, {}, now, run=run, since_hours=hours, max_chats=max_chats))
        return {**out, "lines": pending(state)}
    finally:
        state.close()


def main(argv=None):
    """Dry run: read WeChat, print how much the filter keeps (not the messages). Writes nothing real.

    python -m agent_matrix.sources.wechat --hours 24
    """
    import argparse
    from pathlib import Path
    from ..config import load
    p = argparse.ArgumentParser(description="微信试跑：只读，不写表")
    p.add_argument("--hours", type=float, default=24, help="往回看多少小时")
    p.add_argument("--config", type=Path, default=Path("config.yaml"))
    p.add_argument("--show", action="store_true", help="把筛中的话也打印出来")
    args = p.parse_args(argv)
    try:
        out = dry_run(load(args.config), hours=args.hours)
    except MatrixError as exc:
        print(exc)
        return 1
    print(f"看了 {out['chats']} 个聊天、{out['messages_scanned']} 条消息，筛中 {out['candidates']} 条；还有 {out['waiting']} 个聊天等下一轮。")
    if args.show:
        for m in out["lines"]:
            print(f"[{m['kind']}] {m['chat_name']} {m['sent_at']} {m['sender_name']}：{m['text']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
