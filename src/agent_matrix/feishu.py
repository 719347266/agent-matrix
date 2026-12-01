import json
import hashlib
import os
import re
from pathlib import Path
import subprocess
import time
from . import activity
from .models import Config, MatrixError
from .delivery import require_message_receipt


READS = {"+base-get", "+table-list", "+table-get", "+field-list", "+view-list", "+view-get-filter"}
WRITES = {"+base-create", "+table-create", "+field-create", "+view-create", "+view-set-filter", "+record-batch-create", "+record-batch-update"}


def resolve_lark(binary):
    """On Windows the npm shim is lark-cli.cmd; run the native lark-cli.exe it wraps instead,
    so JSON arguments never pass through cmd.exe quoting. Elsewhere the name is used as is."""
    if os.name != "nt":
        return binary
    import shutil
    found = shutil.which(binary)
    if not found:
        return binary
    if found.lower().endswith((".cmd", ".bat", ".ps1")):
        exe = os.path.join(os.path.dirname(found), "node_modules", "@larksuite", "cli", "bin", "lark-cli.exe")
        if os.path.isfile(exe):
            return exe
    return found


def permission_scope(args):
    # Only stable operation/resource IDs, never message text, dates or secrets.
    flags = ("--as", "--base-token", "--table-id", "--calendar-id", "--user-id", "--chat-id", "--meeting-id", "--task-guid")
    resources = {flag: args[args.index(flag) + 1] for flag in flags
                 if flag in args and args.index(flag) + 1 < len(args)}
    digest = hashlib.sha256(json.dumps(resources, sort_keys=True).encode()).hexdigest()[:24]
    return ":".join(args[:2]) + ":" + digest


class FeishuError(MatrixError):
    def __init__(self, code="unknown", authorization=False, *, scope=None, detail=""):
        self.authorization = authorization
        self.code = str(code)
        self.not_sent = False
        self.scope = scope
        # What the command itself said stays on the error (it may quote content); the message only carries what is
        # safe to show: which permissions are missing, or which local proxy is down.
        self.detail = " ".join(str(detail or "").split())[:400]
        proxy, scopes = proxy_down(self.detail), missing_scopes(self)
        hint = (f"（代理 {proxy} 没开）" if proxy else f"（少了权限：{'、'.join(scopes)}）" if self.code == "missing_scope" and scopes
                else "（网络不稳，下一轮自动再试）" if self.code in TRANSIENT else "")
        super().__init__(f"飞书调用失败（{self.code}）{hint}；已停止，不自动重放写操作。")


SCOPE = re.compile(r"\b[a-z][a-z_]*(?::[a-z_.]+){1,3}\b")
TRANSIENT = {"timeout", "transport", "network", "storage", "429", "500", "502", "503", "504"}   # temporary server/network/keychain lock blips: worth another try
NETWORK = re.compile(r"dial tcp|connection (?:refused|reset)|TLS handshake|i/o timeout|no such host|unexpected EOF|\bEOF\b|"
                     r"context deadline|network is unreachable|proxyconnect|timeout|timed out|server misbehaving|"
                     r"\b(?:500|502|503|504|429)\b|bad gateway|service unavailable|too many requests|keychain|storage", re.I)
READ_VERB = re.compile(r"(?:list|search|get|detail|fetch|agenda|mget|transcript|view|query)$")
RETRY_DELAYS = (2, 6)       # a network blip is usually over within seconds
LAST_GOOD_SECONDS = 2 * 3600  # a sign-in verified recently still holds when only transient network/5xx/storage failed since


def network_blip(text):
    return bool(NETWORK.search(str(text or "")))


def retryable(args):
    """A request that only reads (or a dry run): sending it again changes nothing. Writes and sends are never repeated."""
    if "--dry-run" in args:
        return True
    if "--yes" in args:
        return False
    words = [a for a in args[:3] if not str(a).startswith("--")]
    if words[:1] == ["api"]:
        return len(words) > 1 and str(words[1]).upper() == "GET"
    return bool(words) and bool(READ_VERB.search(str(words[-1])))


def missing_scopes(exc):
    """The permissions a missing_scope error names (e.g. vc:meeting:readonly), as far as the command said them."""
    text = f"{getattr(exc, 'detail', '')}"
    return sorted({s for s in SCOPE.findall(text) if not s.startswith(("http", "https"))})[:8]


def proxy_down(text):
    """This computer sends traffic through a local proxy (127.0.0.1:7890 and the like) that is not running."""
    m = re.search(r"proxyconnect tcp: dial tcp ((?:127\.0\.0\.1|localhost):\d+)", str(text or ""))
    return m.group(1) if m else None


def why_not(exc):
    """Why Feishu cannot be used right now, in words the owner can act on."""
    code = getattr(exc, "code", None)
    if code is None:
        return str(exc)[:160]   # already a sentence: bot not available, another app, another account
    proxy = proxy_down(getattr(exc, "detail", ""))
    if proxy:
        return f"这台电脑设了网络代理（{proxy}），但代理软件现在没开，所以连不上飞书"
    if str(code) == "missing_scope":
        scopes = missing_scopes(exc)
        return "飞书应用少了权限" + (f"：{'、'.join(scopes)}" if scopes else "")
    return {"user_needs_refresh": "飞书登录过期了，要重新登录一次",
            "cli_unavailable": "找不到飞书命令行（lark-cli）",
            "timeout": "飞书命令行太久没有响应",
            "network": "连不上飞书（网络不通）",
            "invalid_json": "飞书命令行返回的内容读不懂（可能版本太旧或没登录）",
            "no_permission": "你的飞书账号没有查看权限（东西是别人的）"}.get(str(code), f"飞书命令行报错（{code}）")


def note_health(state, exc=None):
    """Remember whether the sign-in check passed: the page says "connected" only while Feishu can really be read."""
    from datetime import datetime
    from .timeutil import TZ
    now = datetime.now(TZ)
    if exc is None:
        if (state.get("feishu:health") or {}).get("ok") is not True:
            state.set("feishu:health", {"ok": True, "at": now.strftime("%m-%d %H:%M")})
        return
    was = state.get("feishu:health") or {}
    state.set("feishu:health", {"ok": False, "why": why_not(exc), "at": now.strftime("%m-%d %H:%M"),
                                "since": was.get("since") if was.get("ok") is False else now.strftime("%m-%d %H:%M"),
                                "count": (was.get("count", 0) if was.get("ok") is False else 0) + 1})


def _envelope(run):
    """The JSON the command answered with. A failing command may print progress lines on stderr and its JSON on
    stdout (minutes +detail does), or the other way round: take whichever stream holds the JSON."""
    streams = (run.stdout,) if run.returncode == 0 else (run.stderr, run.stdout)
    for text in streams:
        try:
            return json.loads(text)
        except (ValueError, TypeError):
            continue
    return None


def _entry_errors(data):
    """The `error` of each entry in a batch answer ({"minutes": [{"error": …}]})."""
    if not isinstance(data, dict):
        return []
    return [str(x["error"]) for v in data.values() if isinstance(v, list) for x in v if isinstance(x, dict) and x.get("error")]


AUTH_KEEP_SECONDS = 45
_AUTH = {}   # (command, project) → (when, answer): the last good sign-in check
_GOOD = {}   # the same, kept longer: used only when a later check failed because of the network


class Feishu:
    def __init__(self, config: Config, root: Path, runner=None):
        self.config, self.root = config, root
        self.runner = runner or subprocess.run
        self.can_message_self = False
        self.authorized_scopes = set()
        self.use_local_items = True  # the backup sets False to write the Feishu table itself

    def local_items(self, args):
        from . import itemstore
        return self.use_local_items and itemstore.enabled(self.config) and itemstore.is_items_table(self.config, args)

    def feishu_free(self):
        from . import itemstore
        return itemstore.feishu_free(self.config)

    def _exec(self, args, *, auth=False, manifest=False):
        """One lark-cli call. A read that fails because of the network (timeout, connection cut) is tried again a couple
        of times a few seconds apart; a write or a send is not (it may have gone through)."""
        delays = getattr(self, "retry_delays", RETRY_DELAYS if self.runner is subprocess.run else ())
        tries = len(delays) + 1 if retryable(args) or auth else 1
        for attempt in range(tries):
            try:
                return self._exec_once(args, auth=auth, manifest=manifest)
            except FeishuError as exc:
                if exc.code not in TRANSIENT or attempt == tries - 1:
                    raise
                time.sleep(delays[attempt])

    def _exec_once(self, args, *, auth=False, manifest=False):
        from . import itemstore
        if not itemstore.reads_feishu(self.config):
            raise MatrixError("没接飞书：事项记在 Notion 或本机，这一步要用飞书，已跳过。")
        scope = permission_scope(args)
        # A later failure must supersede any earlier success in this same run.
        self.authorized_scopes.discard(scope)
        env = dict(os.environ, LARKSUITE_CLI_NO_UPDATE_NOTIFIER="1", LARKSUITE_CLI_NO_SKILLS_NOTIFIER="1")
        try:
            r = self.runner([resolve_lark(self.config.lark_binary), *args], cwd=self.root, env=env,
                            capture_output=True, text=True, timeout=self.config.timeout_seconds, check=False)
        except subprocess.TimeoutExpired as exc:
            raise FeishuError("timeout") from exc
        except OSError as exc:
            raise FeishuError("cli_unavailable") from exc
        d = _envelope(r)
        if d is None:
            said = (r.stderr or "") + " " + (r.stdout or "")
            raise FeishuError("network" if proxy_down(said) else "invalid_json", detail=said[:400])
        if not isinstance(d, dict):
            raise FeishuError("invalid_envelope")
        if r.returncode != 0 or d.get("ok") is False:
            e = d.get("error", {}) if isinstance(d.get("error"), dict) else {}
            code = "high-risk-write-refused" if r.returncode == 10 else e.get("code", e.get("subtype", r.returncode))
            said = " ".join(str(e.get(k) or "") for k in ("message", "hint", "detail", "permission_violations", "required_scopes", "missing_scopes"))
            if not e:   # a batch command (minutes +detail …) puts each failure on its own entry instead
                said = " ".join(_entry_errors(d.get("data")))[:400]
                code = "no_permission" if re.search(r"no (read )?permission|permission denied|无权限|没有权限", said, re.I) else code
            raise FeishuError(code, e.get("type") in {"authorization", "authentication"}, scope=scope, detail=said)
        if manifest:
            if d.get("manifest_version") != "v1" or d.get("format") != "ndjson":
                raise FeishuError("invalid_manifest")
            if "--dry-run" not in args:
                self.authorized_scopes.add(scope)
            return d
        if not auth and d.get("ok") is not True:
            raise FeishuError("missing_ok")
        if not auth and "--dry-run" not in args:
            self.authorized_scopes.add(scope)
        return d if auth else d.get("data", {})

    def auth(self, _retry=True):
        if self.feishu_free():  # nothing to verify: no Feishu account is used
            ok = {"status": "ready", "available": True, "verified": True}
            return {"app_id": self.config.app_id, "user": dict(ok), "bot": dict(ok)}
        # Every timer checks who is signed in before it works; several fire in the same second. Ask the command
        # once and let the others within the next moments use that answer (only a good answer is kept).
        key = (resolve_lark(self.config.lark_binary), str(self.root))
        kept = _AUTH.get(key)
        if self.runner is subprocess.run and kept and time.monotonic() - kept[0] < AUTH_KEEP_SECONDS:
            return json.loads(kept[1])
        try:
            raw = self._auth_exec()
        except FeishuError as exc:
            if exc.code in TRANSIENT:
                fallback = self._last_good(key)
                if fallback:
                    return fallback
            raise
        raw = raw.get("data", raw)
        user = raw.get("identities", {}).get("user", {})
        if _retry and user.get("status") == "needs_refresh":
            # The access token was at its refresh boundary; one re-check lets the CLI refresh it.
            if self.runner is subprocess.run:
                time.sleep(2)
            return self.auth(_retry=False)
        ids = raw.get("identities", {})
        result = {"app_id": raw.get("appId"), "user": {}, "bot": {}}
        for kind in ("user", "bot"):
            v = ids.get(kind, {})
            result[kind] = {k: v.get(k) for k in ("status", "available", "verified", "openId", "userName", "tokenStatus")}
            result[kind]["message"] = str(v.get("message") or "")[:300]
        good = all(result[k].get("verified") and result[k].get("status") == "ready" for k in ("user", "bot"))
        blip = not good and any(network_blip(result[k]["message"]) for k in ("user", "bot") if not result[k].get("verified"))
        if good:
            self._remember_good(key, result)
        if self.runner is subprocess.run and good:
            _AUTH[key] = (time.monotonic(), json.dumps(result))
        else:
            _AUTH.pop(key, None)
        if not good:
            # A sign-in does not vanish between two checks a few minutes apart: a failed check is the network, or
            # another program using the command at that moment. Ask once more; if a check passed recently (in this
            # program or any other), that still holds. Only a failure that lasts is said.
            if _retry and self.runner is subprocess.run:
                time.sleep(3)
                return self.auth(_retry=False)
            kept = self._last_good(key)
            if kept:
                return kept
            if blip:
                result["network"] = True
        return result

    def _auth_exec(self):
        """Serialize real `lark-cli auth status` calls across local processes so concurrent token refreshes never collide."""
        if self.runner is not subprocess.run:
            return self._exec(["auth", "status", "--json", "--verify"], auth=True)
        lock_path = Path(self.root) / "state" / "lark-auth.lock"
        if not lock_path.parent.is_dir():
            return self._exec(["auth", "status", "--json", "--verify"], auth=True)
        try:
            import fcntl
            with open(lock_path, "a+") as fh:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
                try:
                    return self._exec(["auth", "status", "--json", "--verify"], auth=True)
                finally:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        except ImportError:
            return self._exec(["auth", "status", "--json", "--verify"], auth=True)

    def _good_file(self):
        return Path(self.root) / "state" / "feishu-auth-ok.json"

    def _remember_good(self, key, result):
        _GOOD[key] = (time.monotonic(), json.dumps(result))
        try:   # for the other programs too (the reply check, the AI worker run on their own)
            path = self._good_file()
            if path.parent.is_dir():   # written whole, then put in place: another program never reads half of it
                tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
                tmp.write_text(json.dumps({"at": time.time(), "result": result}, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, path)
        except OSError:
            pass

    def _last_good(self, key):
        kept = _GOOD.get(key)
        if kept and time.monotonic() - kept[0] < LAST_GOOD_SECONDS:
            return json.loads(kept[1])
        try:
            saved = json.loads(self._good_file().read_text(encoding="utf-8"))
            if time.time() - float(saved.get("at") or 0) < LAST_GOOD_SECONDS and saved.get("result", {}).get("app_id") == self.config.app_id:
                return saved["result"]
        except (OSError, ValueError, TypeError, AttributeError):
            pass
        return None

    def verify_owner(self, status, *, require_user=True):
        self.authorized_scopes.discard("identity:user")
        user, bot = status["user"], status["bot"]
        if not bot.get("verified") or not bot.get("available"):
            if status.get("network") or network_blip(bot.get("message")):   # not the sign-in: the network was down
                raise FeishuError("network", detail=bot.get("message") or "")
            raise MatrixError("飞书机器人授权不可用。" + (f"（{bot['message'][:80]}）" if bot.get("message") else ""))
        if self.config.app_id and self.config.app_id != status.get("app_id"):
            raise MatrixError("飞书应用与已绑定应用不同，已阻止操作。")
        if self.config.owner_open_id and user.get("openId") and self.config.owner_open_id != user.get("openId"):
            raise MatrixError("飞书登录账号与事项中心所有者不同，已阻止操作。")
        self.can_message_self = True
        if require_user and (not user.get("verified") or user.get("status") != "ready"):
            raise FeishuError("user_needs_refresh", authorization=True, scope="identity:user")
        if user.get("verified") and user.get("status") == "ready":
            self.authorized_scopes.add("identity:user")
            self.authorized_scopes.add(permission_scope(["auth", "status"]))

    def call(self, command, *args, write=False):
        allowed = WRITES if write else READS
        if command not in allowed or "--yes" in args:
            raise MatrixError("命令不在当前框架允许范围内。")
        if command in {"+record-batch-update", "+record-batch-create"} and self.local_items(args):
            from . import itemstore, records
            records.ensure_local(self)  # first use: bring the Feishu table home before writing locally
            return itemstore.apply_call(self, command, args)  # 小清 local store; Feishu gets it via backup
        argv = ["base", command, *args, "--as", "user", "--format", "json"]
        if write:
            try:
                self._exec([*argv, "--dry-run"])
            except FeishuError as exc:
                exc.not_sent = True
                raise
        return self._exec(argv)

    def delete_item(self, record_id):
        """One record of the item table deleted: only the local store's backup asks for this, after the item was
        deleted here. Only that table, one record id, checked with --dry-run first (lark-cli asks --yes for any delete).
        Already gone from the table counts as done."""
        rid = str(record_id or "")
        if not re.fullmatch(r"rec[A-Za-z0-9]{6,40}", rid) or rid.startswith("recL"):
            raise MatrixError("只能删飞书事项表里的记录。")
        argv = ["base", "+record-delete", "--base-token", self.config.base_token, "--table-id", self.config.tables["事项表"],
                "--record-id", rid, "--as", "user", "--format", "json"]
        try:
            self._exec([*argv, "--dry-run"])
            return self._exec([*argv, "--yes"])
        except FeishuError as exc:
            if re.search(r"not.?found|NotFound|不存在|RecordIdNotFound|1254043", str(exc), re.I):
                return {"gone": rid}
            raise

    def send_card(self, card, key, channel=None):
        """Send an interactive card (display + open-url buttons only) to the owner."""
        if not self.can_message_self:
            raise MatrixError("尚未核验当前机器人与账号绑定，不发送消息。")
        if not self.config.owner_open_id.startswith("ou_") and (channel or self.config.notify_channel) != "local":
            raise MatrixError("尚未绑定本人 open_id，不发送消息。")
        argv = ["im", "+messages-send", "--user-id", self.config.owner_open_id, "--msg-type", "interactive",
                "--content", json.dumps(card, ensure_ascii=False), "--idempotency-key", key,
                "--as", "bot", "--format", "json"]
        return self._send_logged(argv, card, key, channel)

    def _send_logged(self, argv, content, key, channel=None):
        """Every message to the owner goes through here, so the local monitor sees all of them."""
        from . import activity
        title = activity.preview(content)
        from . import inbox
        if (channel or getattr(self.config, "notify_channel", "feishu")) == "local":
            # Nothing goes to Feishu: the message lands in the local client's inbox.
            receipt = inbox.add(self.root, key, content)
            activity.log(self.root, "send", receipt["title"] or title, status="ok", ref=receipt["message_id"])
            return receipt
        try:  # Feishu messages (the 08:30 / 21:00 briefs) keep a copy in the local inbox too
            inbox.add(self.root, "feishu:" + key, content, kind="brief" if str(key).startswith("brief") else None)
        except Exception as exc:
            activity.swallowed(self.root, "feishu._send_logged", exc)
        try:
            try:
                self._exec([*argv, "--dry-run"])
            except FeishuError as exc:
                exc.not_sent = True
                raise
            receipt = require_message_receipt(self._exec(argv))
        except Exception as exc:
            activity.log(self.root, "send", title, detail=str(exc), status="failed", ref=key)
            raise
        from .delivery import message_id
        activity.log(self.root, "send", title, detail=str(content)[:400] if not isinstance(content, dict) else "",
                     status="ok", ref=message_id(receipt) or key)
        if isinstance(content, dict) and message_id(receipt):
            from .cards import remember
            remember(self.root, message_id(receipt), content)
        return receipt

    def send_self(self, text, key, channel=None):
        if not self.can_message_self:
            raise MatrixError("尚未核验当前机器人与账号绑定，不发送消息。")
        if not self.config.owner_open_id.startswith("ou_") and (channel or self.config.notify_channel) != "local":
            raise MatrixError("尚未绑定本人 open_id，不发送消息。")
        # No recipient argument is exposed to agents or CLI callers.
        # Text links like [打开](url) only render in a post message; plain text stays text.
        kind = "--markdown" if re.search(r"\]\(https?://", text) else "--text"
        argv = ["im", "+messages-send", "--user-id", self.config.owner_open_id,
                kind, text, "--idempotency-key", key, "--as", "bot", "--format", "json"]
        return self._send_logged(argv, text, key, channel)
