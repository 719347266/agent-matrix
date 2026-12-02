"""One conversation with a local AI program: CodexRun (GPT) and ClaudeRun, and which one the owner chose."""
from contextlib import contextmanager
from datetime import datetime, timedelta
from glob import glob
from hashlib import sha256
import json
import os
from pathlib import Path
import queue as queue_mod
import re
import shutil
import signal
import subprocess
import sys
import threading
import time

from .models import MatrixBusy, MatrixError
from .state import State, exclusive_lock
from .timeutil import TZ
from .workenv import (PROXY_KEYS, _env, claude_binary, codex_binary, gemini_binary, now, owner_claude_memory, provider_overrides,
                      scratch, system_proxy)


_runs_lock = threading.Lock()
_active_runs = set()


def stop_active_runs():
    """Stop even models launched in separate process groups before their owning space closes."""
    with _runs_lock:
        for run in _active_runs:
            run.stopped = True
            proc = getattr(run, "proc", None)
            if proc and proc.poll() is None:
                run._kill_tree(proc)


SENT_FILE = ".sent.json"   # fingerprints of what this program sent the AI in this folder (not the owner's words)


def _print(text):
    return sha256(" ".join(str(text or "").split())[:400].encode("utf-8")).hexdigest()[:16]


def note_sent(workdir, prompt):
    """Remember a prompt the program sent, so reading the conversation back does not count it as the owner's."""
    path = Path(workdir) / SENT_FILE
    try:
        seen = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []
    except (OSError, ValueError):
        seen = []
    mark = _print(prompt)
    if mark not in seen:
        try:
            path.write_text(json.dumps([*seen, mark][-300:]), encoding="utf-8")
        except OSError:
            pass


def was_sent(workdir, text):
    try:
        return _print(text) in json.loads((Path(workdir) / SENT_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return False


class CodexRun:
    """One `codex exec` turn in a folder, streamed so the panel can follow it."""
    THREAD_FILE = ".thread"
    KEY = "codex"
    NAME = "Codex"

    def __init__(self, config, workdir, *, thread=None, effort=None, timeout_minutes=None, ephemeral=False, guard=None,
                 stream=False):
        self.config, self.workdir, self.thread = config, Path(workdir), thread
        self.guard = guard  # 开发模式 {"root", "mode", "record_id"}: only ClaudeRun can wait for the owner
        self.stream = stream  # a conversation: ask for the words as they come, not only whole messages
        self.effort = effort or config.worker_effort
        self.timeout = 60 * (timeout_minutes or config.worker_timeout_minutes)
        self.ephemeral = ephemeral
        self.usage, self.commands, self.timed_out, self.returncode = {}, 0, False, None
        self.stopped = False
        self.messages = 0
        self.tail = []   # the last lines the program printed: why it failed, when it does
        self.error = ""  # the program said the turn failed (limit used up, not signed in …), in its own words
        # an item's work: the AI runs in the owner's own folder (cwd) with the owner's own setup (native), like when they
        # open it there themselves; the job's files stay in workdir, given to it as a second folder it may write
        self.cwd, self.native = None, False

    def argv(self):
        binary = codex_binary(self.config)
        if not binary:
            raise MatrixError("这台电脑上还没装好 ChatGPT 订阅需要的程序，请到「设置 → AI 引擎」按提示安装并登录。")
        argv = [binary, "exec"]
        if self.thread:
            argv += ["resume", self.thread]
        own = [] if self.native else ["--ignore-user-config"]   # native: the owner's config, plugins and hooks, as theirs
        argv += ["--json", "--skip-git-repo-check", *own, *provider_overrides(getattr(self.config, "task_account", None)), "-m", self.config.worker_model,
                 "-c", f"model_reasoning_effort={self.effort}", "-c", 'sandbox_mode="workspace-write"',
                 "-c", "sandbox_workspace_write.network_access=true", "-o", str(self.workdir / ".last.txt")]
        if not self.thread:
            argv += ["-C", str(self.folder)]
        if self.folder != self.workdir:   # the item's own folder writable too; `exec resume` takes no --add-dir
            argv += ["-c", f"sandbox_workspace_write.writable_roots=[{json.dumps(str(self.workdir), ensure_ascii=False)}]"] if self.thread \
                else ["--add-dir", str(self.workdir)]
        if self.ephemeral:
            argv.append("--ephemeral")
        return [*argv, "-"]

    @property
    def folder(self):
        """Where it runs: the owner's folder for an item's work, else the job's own folder."""
        return Path(self.cwd) if self.cwd else self.workdir

    def _kill_tree(self, proc):
        """Stop commands already started by this driver as well as the driver itself."""
        if os.name == "nt":
            if proc.poll() is None:
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True,
                               timeout=10, creationflags=0x08000000)
        else:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except PermissionError:
                # Some process hosts disallow group signals even for our own child. Only
                # target descendants of this exact process; never signal unrelated jobs.
                if proc.poll() is None:
                    result = subprocess.run(["ps", "-axo", "pid=,ppid="], capture_output=True, text=True, check=True)
                    children = {}
                    for line in result.stdout.splitlines():
                        pid, parent = map(int, line.split())
                        children.setdefault(parent, []).append(pid)
                    descendants = []
                    pending = [proc.pid]
                    while pending:
                        parent = pending.pop()
                        found = children.get(parent, [])
                        descendants.extend(found)
                        pending.extend(found)
                    for pid in reversed(descendants):
                        try:
                            os.kill(pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
        if proc.poll() is None:
            proc.kill()

    def env(self):
        env = _env(self.config)
        if self.native:   # the owner's own GPT folder: its conversation shows in their Codex history, with their skills
            env["CODEX_HOME"] = str(Path.home() / ".codex")
        return env

    def run(self, prompt, on_event=None, on_tick=None, should_stop=None):
        from .usage import RunMeter
        from . import accounts
        note_sent(self.workdir, prompt)
        name=engine_name(type(self))
        self.usage_account = (getattr(self.config, "task_account", accounts.chosen(name)) if name in accounts.NAMES else None)
        try:self._meter=RunMeter(self)
        except Exception:self._meter=None
        with _runs_lock:
            _active_runs.add(self)
        try:
            return self._run_metered(prompt,on_event,on_tick,should_stop)
        finally:
            with _runs_lock:
                _active_runs.discard(self)
            try:
                if self._meter:self._meter.finish()
            except Exception:pass

    def _run_metered(self, prompt, on_event=None, on_tick=None, should_stop=None):
        if should_stop and should_stop():
            self.stopped = True
            return self
        flags = 0x08000000 if os.name == "nt" else 0  # no console window on Windows
        with _runs_lock:
            if self.stopped:
                return self
            proc = subprocess.Popen(self.argv(), cwd=self.folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                                    env={**self.env(), **getattr(self, "extra_env", {})}, creationflags=flags,
                                    start_new_session=os.name != "nt")
            self.proc = proc
        lines = queue_mod.Queue()
        done = threading.Event()

        def read_lines():
            try:
                for line in proc.stdout:
                    lines.put(line)
            finally:
                lines.put(None)

        def watch_stop():
            # A progress callback can be waiting on Feishu; cancellation must still stop the process.
            while not done.wait(0.5):
                if should_stop():
                    self.stopped = True
                    self._kill_tree(proc)
                    return

        reader = threading.Thread(target=read_lines, daemon=True)
        watcher = threading.Thread(target=watch_stop, daemon=True) if should_stop else None
        reader.start()
        if watcher:
            watcher.start()
        try:
            try:
                self._send_prompt(proc, prompt)
            except BrokenPipeError:
                pass
            self._loop(proc, lines, time.monotonic() + self.timeout, on_event, on_tick, should_stop)
        finally:
            done.set()
            if watcher:
                watcher.join(timeout=2)
            self._finish()
            if self.stopped or proc.poll() is None:
                self._kill_tree(proc)
            try:
                self.returncode = proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                pass
            reader.join(timeout=2)
            proc.stdout.close()
        return self

    def _loop(self, proc, lines, deadline, on_event, on_tick, should_stop=None):
        finished = False
        last = time.monotonic()
        while not finished:
            # waiting for the owner (开发模式) does not count against the run's time: approvals has its own limit
            if getattr(self, "waiting", None):
                deadline += time.monotonic() - last
            last = time.monotonic()
            try:
                line = lines.get(timeout=0.5)
            except queue_mod.Empty:
                line = ""
            if self.stopped or (should_stop and should_stop()):
                self.stopped = True
                self._kill_tree(proc)
                return
            if line is None:
                finished = True
            elif line:
                if self.config.worker_api_key or self.config.worker_api_profiles:
                    from .api_profiles import redact
                    line = redact(line, self.config)
                if line.strip():
                    self.tail = [*self.tail[-39:], line.strip()[:2000]]
                try:
                    event=json.loads(line)
                    if getattr(self,"_meter",None):self._meter.event(event)
                except (ValueError,TypeError,OSError):pass
                self._event(line, on_event)
            self._poll()
            if on_tick:
                on_tick()
            if time.monotonic() > deadline:
                self.timed_out = True
                self._kill_tree(proc)
                finished = True

    def _send_prompt(self, proc, prompt):
        proc.stdin.write(prompt)
        proc.stdin.close()

    def _poll(self):
        pass

    def _finish(self):
        pass

    def _event(self, line, on_event):
        try:
            event = json.loads(line)
        except ValueError:
            return
        kind = event.get("type")
        if kind == "thread.started" and event.get("thread_id"):
            self.thread = event["thread_id"]
            if not self.ephemeral:
                (self.workdir / self.THREAD_FILE).write_text(self.thread)
        elif kind == "turn.completed":
            for k, v in (event.get("usage") or {}).items():
                self.usage[k] = self.usage.get(k, 0) + (v or 0)
        elif kind in ("error", "turn.failed"):
            err = event.get("error")
            self.error = str(event.get("message") or (err.get("message") if isinstance(err, dict) else err) or "出错了")[:500]
        item = event.get("item") or {}
        if item.get("type") == "command_execution" and kind == "item.started":
            self.commands += 1
        if item.get("type") == "agent_message" and kind == "item.completed":
            self.messages += 1
        if on_event:
            on_event(event)

    @staticmethod
    def live(event):
        """What a person watching would see in this event: [("text", whole message)] / [("step", "运行 …")]."""
        item = event.get("item") or {}
        kind, t = event.get("type"), item.get("type")
        if kind == "item.completed" and t == "agent_message" and item.get("text"):
            return [("text", item["text"])]
        if kind != "item.started":
            return []
        if t == "command_execution":
            return [("step", step_label("Bash", {"command": item.get("command")}))]
        if t == "mcp_tool_call":
            return [("step", step_label(f"mcp__{item.get('server')}__{item.get('tool')}", {}))]
        if t == "web_search":
            return [("step", step_label("WebSearch", {"query": item.get("query")}))]
        if t == "file_change":
            files = [Path(str(c.get("path") or "")).name for c in item.get("changes") or []]
            return [("step", "改 " + "、".join(files[:3]) + (f" 等 {len(files)} 个文件" if len(files) > 3 else ""))]
        return []


_SHELL_WRAP = re.compile(r"^(?:.*?/)?(?:ba|z)?sh\s+-l?c\s+(['\"])(.*)\1$", re.S)


def step_label(name, args):
    """One short line for one step, in product words (no command lines, paths or tool names)."""
    from .redact import user_text
    name = str(name or "")
    if name == "Bash":
        return "执行一步操作"
    if name.startswith("mcp__") or name in ("Skill", "Task", "Agent"):
        return "调用工具"
    return user_text(_step_label(name, args), fallback="执行一步操作")


def _step_label(name, args):
    """One short line for one tool call, the way a person would say it: 读 plan.md / 搜 #118 / 运行 lark-cli docs …"""
    args = args if isinstance(args, dict) else {}
    short = lambda s, n=60: (lambda x: x if len(x) <= n else x[:n - 1] + "…")(" ".join(str(s or "").split()))
    path = lambda k="file_path": Path(str(args.get(k) or args.get("path") or "")).name or "文件"
    if name == "Bash":
        cmd = str(args.get("command") or "").strip()
        m = _SHELL_WRAP.match(cmd)
        return "运行 " + short(m.group(2) if m else cmd)
    if name == "Read":
        return "读 " + path()
    if name in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        return "改 " + path()
    if name in ("Grep", "Glob"):
        return "搜 " + short(args.get("pattern"), 40)
    if name == "WebSearch":
        return "搜网页 " + short(args.get("query"), 40)
    if name == "WebFetch":
        url = str(args.get("url") or "")
        return "看网页 " + (url.split("/")[2] if "://" in url else short(url, 40))
    if name == "Skill":
        return "用技能 " + short(args.get("skill") or args.get("name"), 30)
    if name in ("Task", "Agent"):
        return "派助手 " + short(args.get("description"), 30)
    if name in ("TodoWrite", "TaskCreate", "TaskUpdate"):
        return "列待办"
    if name.startswith("mcp__"):
        parts = name.split("__")
        return f"用 {parts[1] if len(parts) > 1 else name} 的 {parts[-1]}"
    return "用 " + name


MCP_CACHE_SECONDS = 6 * 3600


# The owner's lark-cli is signed in as them: anything that talks to other people or acts on their behalf is
# refused outright, not just asked against in the prompt. Reading (docs, search, chat history) stays allowed.
# ponytail: a prefix list; a command spelled another way (full path, npx) is not caught. Only Claude honours it.
LARK_DENY = " ".join(f"Bash(lark-cli {c}:*)" for c in (
    "im +messages-send", "im +messages-reply", "im +messages-edit", "im +messages-forward", "im +chat-create",
    "im +chat-update", "task +comment", "mail", "approval", "api"))
from .approvals import MCP_DENY_WORDS  # noqa: E402  (shared with 开发模式, which asks for a let-through send)
MCP_DENY = " ".join(f"mcp__*{w}*" for w in MCP_DENY_WORDS)


def mcp_deny(servers, let_through=()):
    """MCP_DENY, except the exact tools the owner lets through (worker_mcp_send). A deny always beats an allow, so
    a word that hits a let-through tool is denied server by server, skipping that tool's own server.
    ponytail: that server loses the whole word (Slack's *send* also frees send_message_draft); fine for one or two tools."""
    if not let_through:
        return MCP_DENY
    out = []
    for w in MCP_DENY_WORDS:
        freed = [t for t in let_through if w in t]
        if not freed:
            out.append(f"mcp__*{w}*")
            continue
        out += [f"mcp__{p}__*{w}*" for p in servers if not any(t.startswith(f"mcp__{p}__") for t in freed)]
    return " ".join(out)


def mcp_servers(binary, *, run=subprocess.run, cache=None):
    """Tool-name prefixes of the MCP servers the owner's Claude has connected ("claude.ai Notion" → claude_ai_Notion).
    `claude mcp list` health-checks every server (~10 s), so the answer is cached for a few hours."""
    cache = Path(cache or Path.home() / ".cache/agent-matrix-mcp.json")
    try:
        saved = json.loads(cache.read_text())
        if time.time() - saved["at"] < MCP_CACHE_SECONDS:
            return saved["servers"]
    except (OSError, ValueError, KeyError):
        pass
    try:
        out = run([binary, "mcp", "list"], capture_output=True, text=True, timeout=120).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    servers = sorted({re.sub(r"[^A-Za-z0-9_-]", "_", line.split(": ", 1)[0].replace("claude.ai ", "claude_ai_"))
                      for line in out.splitlines() if ": " in line and "✔" in line})
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps({"at": time.time(), "servers": servers}))
    except OSError:
        pass
    return servers


class ClaudeRun(CodexRun):
    """One `claude -p` turn, same contract as CodexRun. Loads the owner's whole Claude setup like their own terminal
    does (CLAUDE.md, plugins, skills, hooks, every MCP server, their memory) and runs without asking; what keeps it
    in line: writes only inside the folder, network allowed (OS sandbox), and --disallowedTools (beats bypass) for
    anything that sends or changes things elsewhere."""
    THREAD_FILE = ".claude-session"
    KEY = "claude"
    NAME = "Claude"
    OWNER_SETUP = True
    SANDBOX = json.dumps({"sandbox": {"enabled": True, "autoAllowBashIfSandboxed": True, "allowUnsandboxedCommands": False,
                                      # macOS: lets Go tools (lark-cli) reach the system certificate check; without it every TLS call fails (x509 OSStatus -26276)
                                      "enableWeakerNetworkIsolation": True,
                                      "network": {"allowedDomains": ["*"]}}})

    def argv(self):
        binary = claude_binary(self.config)
        if not binary:
            raise MatrixError("这台电脑上还没装好 Claude 订阅需要的程序，请到「设置 → AI 引擎」按提示安装并登录。")
        settings = json.loads(self.SANDBOX)
        if not self.config.worker_sandbox:   # the owner turned the sandbox off (设置 → 高级): no OS sandbox at all
            settings["sandbox"] = {"enabled": False}
        if self.OWNER_SETUP:
            if not self.native:   # a job folder of its own: the owner's home memory, not a new island per folder
                settings["autoMemoryDirectory"] = owner_claude_memory()
            send = [t for t in self.config.worker_mcp_send if t.startswith("mcp__")]
            # the server names are only needed to free a let-through send, or to pre-allow MCP in 开发模式
            servers = [p for p in mcp_servers(binary) if self.config.worker_claudeai_mcp or not p.startswith("claude_ai_")] \
                if send or self.guard else []
            setup = []
        else:
            servers, send, setup = [], [], ["--safe-mode"]
        mcp = [f"mcp__{p}__*" for p in servers]
        allowed = ["--allowedTools", " ".join(["Bash Read Write Edit Glob Grep WebFetch WebSearch Skill", *mcp])]
        if self.guard:
            # 开发模式: whatever would prompt comes to us over stdin/stdout (control_request can_use_tool) and waits
            # for the owner in 小清. "risky": the RISKY commands prompt; "every": nothing is pre-allowed.
            from .approvals import RISKY
            settings["sandbox"] = {**settings["sandbox"], "autoAllowBashIfSandboxed": False}
            if self.guard["mode"] == "every":
                allowed = []
            else:
                settings["permissions"] = {"ask": [*RISKY, *send]}   # a let-through send still waits for the owner
            permission = ["--permission-mode", "default", "--input-format", "stream-json", "--permission-prompt-tool", "stdio"]
        elif self.OWNER_SETUP:
            permission, allowed = ["--permission-mode", "bypassPermissions"], []
        else:
            permission = ["--permission-mode", "dontAsk"]
        partial = ["--include-partial-messages"] if self.stream else []
        argv = [binary, "-p", *setup, "--output-format", "stream-json", "--verbose", *partial, *permission, *allowed,
                "--settings", json.dumps(settings), "--disallowedTools", " ".join([LARK_DENY, mcp_deny(servers, send)])]
        if self.folder != self.workdir:   # it works in the owner's folder; the job's files are in its own
            argv += ["--add-dir", str(self.workdir)]
        if self.config.worker_claude_model:
            argv += ["--model", self.config.worker_claude_model]
        if self.effort in {"low", "medium", "high", "xhigh", "max"}:
            argv += ["--effort", self.effort]
        if self.thread:
            argv += ["--resume", self.thread]
        if self.ephemeral:
            argv.append("--no-session-persistence")
        return argv

    def env(self):
        env = _env(self.config)
        if self.OWNER_SETUP and not any(env.get(k) for k in PROXY_KEYS):
            env.update(system_proxy())   # it does not follow the Mac's proxy setting on its own (a terminal's would have these)
        if not self.config.worker_claudeai_mcp:
            # A claude.ai connector and a plugin pointing at the same server (Notion, Atlassian…) collapse into one,
            # and the claude.ai one wins even when only the plugin is signed in: leave the claude.ai ones out.
            env["ENABLE_CLAUDEAI_MCP_SERVERS"] = "false"
        return env

    def _send_prompt(self, proc, prompt):
        if not self.guard:
            return super()._send_prompt(proc, prompt)
        # stdin stays open: the answers to permission requests go back this way; closed once the turn ends
        self.waiting = {}
        proc.stdin.write(json.dumps({"type": "user", "message": {"role": "user", "content": prompt}}, ensure_ascii=False) + "\n")
        proc.stdin.flush()

    def _reply(self, request_id, response):
        try:
            self.proc.stdin.write(json.dumps({"type": "control_response", "response": {
                "subtype": "success", "request_id": request_id, "response": response}}, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()
        except (BrokenPipeError, ValueError, OSError):
            pass

    def _ask_owner(self, event):
        from . import approvals
        request = event.get("request") or {}
        if request.get("subtype") != "can_use_tool":
            return self._reply(event.get("request_id"), {})
        root = self.guard["root"]
        if not approvals.needs_owner(root, request.get("tool_name"), request.get("input")):
            return self._reply(event.get("request_id"), {"behavior": "allow", "updatedInput": request.get("input") or {}})
        approval_id = approvals.ask(root, self.guard.get("record_id"), request.get("tool_name"), request.get("input"),
                                    request.get("description"))
        self.waiting[approval_id] = (event.get("request_id"), request.get("input") or {})
        try:
            from . import thread as conversation
            conversation.add(root, self.guard.get("record_id"), "ai", "say",
                             f"【开发模式】等你批准：{request.get('tool_name')} {approvals.summary(request.get('tool_name'), request.get('input'))[:200]}",
                             driver=self.NAME)
        except Exception as exc:
            from . import activity
            activity.swallowed(root, "开发模式：在对话里提示等你批准", exc)

    def _poll(self):
        from . import approvals
        for approval_id, (request_id, tool_input) in list(getattr(self, "waiting", {}).items()):
            entry = approvals.get(self.guard["root"], approval_id)
            if entry and entry["status"] == "pending" and \
                    datetime.now(TZ) - datetime.fromisoformat(entry["at"]) > timedelta(hours=approvals.OWNER_WAIT_HOURS):
                approvals.expire(self.guard["root"], approval_id)
                entry = {**entry, "status": "expired"}
            if not entry or entry["status"] == "pending":
                continue
            del self.waiting[approval_id]
            if entry["status"] == "allowed":
                self._reply(request_id, {"behavior": "allow", "updatedInput": tool_input})
            else:
                self._reply(request_id, {"behavior": "deny", "message": (f"本人 {approvals.OWNER_WAIT_HOURS} 小时没回，这一步不做" if entry["status"] == "expired" else "本人没有批准这一步") + (f"：{entry['note']}" if entry.get("note") else "。")
                                         + "不要换个办法绕过去做同样的事；做不了就在结果里写明需要本人做什么。"})

    def _finish(self):
        from . import approvals
        for approval_id in getattr(self, "waiting", {}):
            approvals.expire(self.guard["root"], approval_id)
        self.waiting = {}

    def _event(self, line, on_event):
        try:
            event = json.loads(line)
        except ValueError:
            return
        kind = event.get("type")
        if kind == "control_request" and self.guard:
            return self._ask_owner(event)
        if kind == "result" and self.guard:
            try:
                self.proc.stdin.close()  # the turn is over: let claude exit
            except (BrokenPipeError, OSError):
                pass
        if kind == "system" and event.get("subtype") == "init" and event.get("session_id"):
            self.thread = event["session_id"]
            if not self.ephemeral:
                (self.workdir / self.THREAD_FILE).write_text(self.thread)
        elif kind == "assistant":
            for part in (event.get("message") or {}).get("content") or []:
                if part.get("type") == "tool_use" and part.get("name") == "Bash":
                    self.commands += 1
                elif part.get("type") == "text":
                    self.messages += 1
        elif kind == "result":
            if event.get("is_error"):
                self.error = str(event.get("result") or event.get("subtype") or "出错了")[:500]
            for k in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
                self.usage[k] = self.usage.get(k, 0) + ((event.get("usage") or {}).get(k) or 0)
            if event.get("result") and not event.get("is_error"):  # codex writes its last message with -o; claude reports it here
                (self.workdir / ".last.txt").write_text(event["result"], encoding="utf-8")
        if on_event:
            on_event(event)

    @staticmethod
    def live(event):
        """("text+", piece) as words come (stream=True); ("text", whole) when a message is done; ("step", …) per tool."""
        kind = event.get("type")
        if kind == "stream_event":
            inner = event.get("event") or {}
            delta = inner.get("delta") or {}
            if inner.get("type") == "content_block_delta" and delta.get("type") == "text_delta" and delta.get("text"):
                return [("text+", delta["text"])]
            return []
        if kind != "assistant" or event.get("parent_tool_use_id"):   # a helper's own steps stay inside the helper
            return []
        out = []
        for part in (event.get("message") or {}).get("content") or []:
            if part.get("type") == "text" and part.get("text"):
                out.append(("text", part["text"]))
            elif part.get("type") == "tool_use":
                out.append(("step", step_label(str(part.get("name") or ""), part.get("input"))))
        return out


class GeminiRun(CodexRun):
    """One headless `gemini` turn (Google's Gemini CLI), the prompt on stdin, events as stream-json."""
    THREAD_FILE = ".gemini-session"
    KEY = "gemini"
    NAME = "Gemini"

    def argv(self):
        binary = gemini_binary(self.config)
        if not binary:
            raise MatrixError("这台电脑上还没装好 Gemini 订阅需要的程序，请到「设置 → AI 引擎」按提示安装并登录。")
        argv = [binary, "-o", "stream-json", "--approval-mode", "yolo"]   # headless: nobody is there to approve a tool
        if sys.platform == "darwin" and self.config.worker_gemini_sandbox:
            argv.append("-s")   # macOS Seatbelt: it can read, use the network, and write only inside this folder
        if self.config.worker_gemini_model:
            argv += ["-m", self.config.worker_gemini_model]
        if self.thread:
            argv += ["--resume", "latest"]   # sessions are kept per folder, and every job has its own folder
        return [*argv, "-p", ""]             # the prompt itself comes on stdin

    def env(self):
        env = _env(self.config)
        env["GEMINI_CLI_TRUST_WORKSPACE"] = "true"   # the job's own folder; without it a headless run refuses to start
        if self.config.worker_gemini_api_key:
            env["GEMINI_API_KEY"] = self.config.worker_gemini_api_key
        return env

    def _event(self, line, on_event):
        try:
            event = json.loads(line)
        except ValueError:
            return
        if not isinstance(event, dict):
            return
        kind = event.get("type")
        if kind == "init" and event.get("session_id"):
            self.thread = event["session_id"]
            if not self.ephemeral:
                (self.workdir / self.THREAD_FILE).write_text(self.thread, encoding="utf-8")
        elif kind == "message" and event.get("role") == "assistant":
            if not event.get("delta") or not getattr(self, "_said", ""):
                self.messages += 1
            self._said = (getattr(self, "_said", "") if event.get("delta") else "") + str(event.get("content") or "")
            (self.workdir / ".last.txt").write_text(self._said, encoding="utf-8")   # its last message is the answer
        elif kind == "tool_use":
            self._said = ""   # what it says after a tool is a new message
            if event.get("tool_name") == "run_shell_command":
                self.commands += 1
        elif kind == "result":
            stats = event.get("stats") or {}
            for k in ("input_tokens", "output_tokens", "cached"):
                self.usage[k] = self.usage.get(k, 0) + (stats.get(k) or 0)
        if on_event:
            on_event(event)

    @staticmethod
    def live(event):
        kind = event.get("type")
        if kind == "message" and event.get("role") == "assistant" and event.get("content"):
            return [("text+" if event.get("delta") else "text", str(event["content"]))]
        if kind == "tool_use":
            name = {"run_shell_command": "Bash", "read_file": "Read", "write_file": "Write", "replace": "Edit",
                    "search_file_content": "Grep", "glob": "Glob", "google_web_search": "WebSearch",
                    "web_fetch": "WebFetch"}.get(event.get("tool_name"), str(event.get("tool_name") or ""))
            return [("step", step_label(name, event.get("parameters")))]
        return []


from .api_providers import API_PROVIDERS, API_FORMATS, api_format, api_target  # public compatibility exports


class ApiOpenAIRun(CodexRun):
    """模型接口 in OpenAI's format: Codex pointed at the owner's own address and key (Responses API). Codex no longer
    speaks the older Chat Completions; a provider that only has that is told so when it is tried."""
    THREAD_FILE = ".api-session"
    KEY = "api"
    NAME = "API Key"
    KEY_ENV = "XIAOBO_API_KEY"

    def argv(self):
        binary = codex_binary(self.config)
        if not binary:
            raise MatrixError("这种接口格式需要先装好 ChatGPT 订阅需要的程序，请到「设置 → AI 引擎」按提示安装。")
        name, base, model = api_target(self.config)
        if not (self.config.worker_api_key and base and model):
            raise MatrixError(f"API Key 还没填好：{name} 的 Key、地址和模型都要有。在「设置 → AI 引擎」里填。")
        argv = [binary, "exec"]
        if self.thread:
            argv += ["resume", self.thread]
        provider = ["-c", 'model_provider="xiaobo_api"', "-c", f"model_providers.xiaobo_api.name={json.dumps(name)}",
                    "-c", f"model_providers.xiaobo_api.base_url={json.dumps(base.rstrip('/'))}",
                    "-c", f'model_providers.xiaobo_api.env_key="{self.KEY_ENV}"', "-c", 'model_providers.xiaobo_api.wire_api="responses"']
        argv += ["--json", "--skip-git-repo-check", "--ignore-user-config", *provider, "-m", model,
                 "-c", f"model_reasoning_effort={self.effort}", "-c", 'sandbox_mode="workspace-write"',
                 "-c", "sandbox_workspace_write.network_access=true", "-o", str(self.workdir / ".last.txt")]
        if not self.thread:
            argv += ["-C", str(self.workdir)]
        if self.ephemeral:
            argv.append("--ephemeral")
        return [*argv, "-"]

    def env(self):
        env = CodexRun.env(self)
        env[self.KEY_ENV] = self.config.worker_api_key
        return env


def api_interactive(config, prompt):
    """The 模型接口 opened for the owner to talk with in a terminal (接入飞书 / 微信 …): (argv, env). The key goes in the
    environment, never on the command line, so it is not seen in the terminal or its history."""
    from tempfile import gettempdir
    if api_format(config) == "chat":
        raise MatrixError("这个配置暂时不能用于此操作，请在「设置 → AI 引擎」换一个供应商或接口格式。")
    run = ApiRun(config, Path(gettempdir()), ephemeral=True)
    _, base, model = api_target(config)
    if not (config.worker_api_key and base and model):
        raise MatrixError("API Key 还没填好：在「设置 → AI 引擎」里填好地址、Key 和模型。")
    if run.openai:
        binary = codex_binary(config)
        if not binary:
            raise MatrixError("这种接口格式需要先装好 ChatGPT 订阅需要的程序，请到「设置 → AI 引擎」按提示安装。")
        provider = ApiOpenAIRun.argv(run)
        keep = [a for i, a in enumerate(provider) if provider[i - 1] == "-c" and a.startswith("model_provider")]
        argv = [binary, *[x for k in keep for x in ("-c", k)], "-m", model, prompt]
    else:
        binary = claude_binary(config)
        if not binary:
            raise MatrixError("这种接口格式需要先装好 Claude 订阅需要的程序，请到「设置 → AI 引擎」按提示安装。")
        argv = [binary, "--model", model, prompt]
    return argv, run.env()


class ApiRun(ClaudeRun):
    """模型接口: the owner's own provider and key, for owners without a subscription. Anthropic's format: the Claude
    command line, with its own settings folder (the owner's Claude account, settings and conversations are neither used
    nor touched). OpenAI's format: Codex (ApiOpenAIRun), made here so everything else just knows it as 「api」."""
    THREAD_FILE = ".api-session"
    KEY = "api"
    NAME = "API Key"
    OWNER_SETUP = False   # its own settings folder and provider: none of the owner's Claude setup applies

    KEY_ENV = ApiOpenAIRun.KEY_ENV

    FORMAT_FILE = ".api-format"

    def __init__(self, config, *args, **kwargs):
        super().__init__(config, *args, **kwargs)
        fmt = api_format(config)
        self.openai = fmt == "openai"   # then every step is Codex's (also in a subclass made around it)
        mark = self.workdir / self.FORMAT_FILE
        try:   # a conversation begun in the other format cannot be carried on in this one: start afresh
            began = mark.read_text(encoding="utf-8").strip() if mark.is_file() else "anthropic"   # before OpenAI's: Claude's
            if self.thread and began != fmt:
                self.thread = None
                if not self.ephemeral:
                    (self.workdir / self.THREAD_FILE).unlink(missing_ok=True)
            if not self.ephemeral and self.workdir.is_dir():
                mark.write_text(fmt, encoding="utf-8")
        except OSError:
            pass
        # A session belongs to one account/model, even if two profiles use the same protocol.
        from .api_profiles import signature
        target = self.workdir / ".api-target"
        current = signature(config)
        if (target.is_file() and target.read_text(encoding="utf-8") != current) or (not target.exists() and config.worker_api_profile):
            self.thread = None
            if not self.ephemeral:
                (self.workdir / self.THREAD_FILE).unlink(missing_ok=True)
        if not self.ephemeral and self.workdir.is_dir():
            target.write_text(current, encoding="utf-8")

    def run(self, prompt, **kwargs):
        from .api_profiles import redact
        original = self.config
        try:
            if api_format(original) == "chat":
                from .api_chat_bridge import serve
                with serve(original) as (base, token):
                    self.config = original.model_copy(update={"worker_api_base_url": base, "worker_api_key": token})
                    return super().run(prompt, **kwargs)
            return super().run(prompt, **kwargs)
        finally:
            self.config = original
            output = self.workdir / ".last.txt"
            if output.is_file():
                text = output.read_text(encoding="utf-8")
                safe = redact(text, original)
                if safe != text:
                    output.write_text(safe, encoding="utf-8")

    @staticmethod
    def live(event):   # either command line's events, whichever is running
        return CodexRun.live(event) + ClaudeRun.live(event)

    def _send_prompt(self, proc, prompt):
        return CodexRun._send_prompt(self, proc, prompt) if self.openai else super()._send_prompt(proc, prompt)

    def _poll(self):
        return CodexRun._poll(self) if self.openai else super()._poll()

    def _finish(self):
        return CodexRun._finish(self) if self.openai else super()._finish()

    def _event(self, line, on_event):
        return CodexRun._event(self, line, on_event) if self.openai else super()._event(line, on_event)

    def argv(self):
        if self.openai:
            return ApiOpenAIRun.argv(self)
        name, base, model = api_target(self.config)
        if not (self.config.worker_api_key and base and model):
            raise MatrixError(f"API Key 还没填好：{name} 的 Key、地址和模型都要有。在「设置 → AI 引擎」里填。")
        plain = self.config.model_copy(update={"worker_mcp_tools": [], "worker_claude_model": model})
        keep, self.config = self.config, plain
        try:
            return super().argv()
        finally:
            self.config = keep

    def env(self):
        if self.openai:
            return ApiOpenAIRun.env(self)
        env = super().env()
        _, base, model = api_target(self.config)
        home = Path.home() / ".agent-matrix" / "claude-api"
        home.mkdir(parents=True, exist_ok=True)
        for key in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"):
            env.pop(key, None)
        env.update(ANTHROPIC_BASE_URL=base, ANTHROPIC_AUTH_TOKEN=self.config.worker_api_key, ANTHROPIC_MODEL=model,
                   ANTHROPIC_DEFAULT_HAIKU_MODEL=model,
                   ANTHROPIC_DEFAULT_SONNET_MODEL=model, ANTHROPIC_DEFAULT_OPUS_MODEL=model,
                   CLAUDE_CODE_SUBAGENT_MODEL=model, ANTHROPIC_SMALL_FAST_MODEL=model, CLAUDE_CONFIG_DIR=str(home),
                   CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1")
        if self.config.worker_api_provider == "kimi" and "/coding" in base:
            env.pop("ANTHROPIC_AUTH_TOKEN", None)
            env["ANTHROPIC_API_KEY"] = self.config.worker_api_key
        if base.startswith("http://127.0.0.1:"):
            env["NO_PROXY"] = env["no_proxy"] = "127.0.0.1,localhost"
        return env


ENGINES = {"codex": "CodexRun", "claude": "ClaudeRun", "gemini": "GeminiRun", "api": "ApiRun"}


def engine_name(cls):
    """"codex" / "claude" / … for a run class (or a stand-in built on one); "" when it is none of them."""
    if getattr(cls, "KEY", None) in ENGINES:
        return cls.KEY
    names = {v: k for k, v in ENGINES.items()}
    return next((names[c.__name__] for c in getattr(cls, "__mro__", ()) if c.__name__ in names), "")


def run_info(run, config, effort=None):
    """Snapshot only non-secret fields passed to this invocation."""
    from .modelnames import ENGINE_NAMES, display, efforts
    from . import accounts
    key = engine_name(run)
    field = {"claude": "worker_claude_model", "codex": "worker_model", "gemini": "worker_gemini_model"}
    name = ENGINE_NAMES.get(key, "AI")
    model = getattr(config, field.get(key, ""), "")
    account = getattr(config, "task_account", "") or ""
    if key == "api":
        provider, _, model = api_target(config)
        name = provider or name
        account = config.worker_api_profile or ""
    elif key in accounts.NAMES and not hasattr(config, "task_account"):
        account = accounts.chosen(key)
    levels = efforts(key, model)
    selected = effort or config.worker_effort
    return {"engine": key, "account": account, "model": model, "name": name,
            "label": display(model) or "账号默认", "effort": selected if selected in levels else "", "efforts": levels}


def reported_model(event):
    """Use the model reported by the main assistant/session, excluding tool subagents."""
    if event.get("parent_tool_use_id"):
        return ""
    model = None
    if event.get("type") == "assistant":
        model = (event.get("message") or {}).get("model")
    elif event.get("type") == "init" or (event.get("type") == "system" and event.get("subtype") == "init"):
        model = event.get("model")
    return model if isinstance(model, str) and model and not model.startswith("<") else ""


def run_class(name):
    """The class for one local AI, looked up by name each time (a test may have put a stand-in in its place)."""
    return globals()[ENGINES.get(name, "CodexRun")]


def item_engine(root, record_id):
    """The local AI for one item: the one it was handed to, else the one chosen in settings."""
    from .thread import setting
    chosen = (setting(Path(root), "ai:for", None) or {}).get(record_id) if record_id else None
    profile = (setting(Path(root), "provider:for", {}) or {}).get(record_id)
    if profile and chosen == "api":
        return profile_run(profile)
    return run_class(chosen) if chosen in ENGINES else engine(root)


def profile_run(profile):
    class ProfileRun(ApiRun):
        PROFILE_ID = profile

        def __init__(self, config, *args, **kwargs):
            from .api_profiles import profile_config
            super().__init__(profile_config(config, profile), *args, **kwargs)
    return ProfileRun


def engine(root, purpose="work"):
    """Which local AI the built-in driver uses (设置 → AI 执行): one for doing items ("work"), one for sorting
    meetings and chats, judging new items and learning rules ("sort"; same as "work" unless chosen)."""
    from . import thread as conversation
    work = conversation.setting(Path(root), "engine", "codex")
    role, chosen = "engine", work
    if purpose == "sort":
        sort = conversation.setting(Path(root), "engine_sort", None)
        if sort is not None:
            role, chosen = "engine_sort", sort
    if chosen not in ENGINES:
        fallback = conversation.setting(Path(root), "engine_fallback", None)
        if fallback in ENGINES:   # done in another app: when the built-in driver stands in, the chosen fallback AI does it
            role, chosen = "engine_fallback", fallback
        else:                     # no fallback chosen: the work AI if it is a built-in one, else Codex (as before)
            role, chosen = ("engine", work) if work in ENGINES else ("engine", "codex")
    if chosen == "api":
        profile = conversation.setting(Path(root), role + "_profile", "")
        if profile:
            return profile_run(profile)
    return run_class(chosen)


def fallback_engine(root):
    """The local AI that stands in when the AI in another app cannot be woken (设置 → 叫不醒时谁来顶上).
    Not chosen: the local AI that does the items, else GPT. Chosen "" (不顶上): None."""
    from . import thread as conversation
    chosen = conversation.setting(Path(root), "engine_fallback", None)
    if chosen is None:
        work = conversation.setting(Path(root), "engine", "codex")
        return work if work in ENGINES else "codex"
    return chosen if chosen in ENGINES else None


# ---- 接入订阅：像 Cindy 一样直接用本人已经登录的 Claude Code、Codex；只问官方命令行，不读登录凭证 ----------------------

GEMINI_LOGIN_HELP = "个人 Google 账号已无法直接登录 Gemini。请在 aistudio.google.com 申请 API Key 后填入。"
SUBS = {"claude": ("Claude Code", ["auth", "status", "--json"], ["auth", "login"]),
        "codex": ("Codex（ChatGPT）", ["login", "status"], ["login"]),
        "gemini": ("Gemini", None, [])}


def _claude_relay():
    """The host Claude Code is pointed at in the owner's own settings (a third-party relay), or ""."""
    import json as _json
    try:
        env = (_json.loads((Path.home() / ".claude" / "settings.json").read_text(encoding="utf-8")).get("env") or {})
    except (OSError, ValueError, AttributeError):
        return ""
    url = str(env.get("ANTHROPIC_BASE_URL") or "")
    return url.split("/")[2] if "://" in url and "anthropic.com" not in url else ""


def _account_env(config, name, account):
    """The environment for asking one account of this AI: "" is the usual one, None the one chosen in 驱动小清."""
    from . import accounts
    from .workenv import _env, worker_codex_home
    env = _env(config)
    if account is None or name not in accounts.NAMES:
        return env
    var = accounts.VAR[name]
    if account:
        env.update(accounts.env(name, account))
    elif name == "codex" and worker_codex_home():
        env[var] = str(worker_codex_home())
    elif os.environ.get(var):
        env[var] = os.environ[var]
    else:
        env.pop(var, None)
    return env


def subscription(config, name, account=None):
    """{name, label, installed, state, detail}: is this AI on this computer, and is it signed in with a subscription,
    an API key, or not at all. Asks the official command line only; never reads the owner's credentials."""
    from .workenv import claude_binary, codex_binary, gemini_binary
    label, status_args, _ = SUBS[name]
    binary = {"claude": claude_binary, "codex": codex_binary, "gemini": gemini_binary}[name](config)
    out = {"name": name, "label": label, "installed": bool(binary), "state": "没装", "detail": "本机尚未安装。"}
    if not binary:
        return out
    if not status_args:
        out.update(state="不清楚", detail="已安装，请测试连接。")
        return out
    try:
        run = subprocess.run([binary, *status_args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                             timeout=20, env=_account_env(config, name, account))
        said = (run.stdout or "") + (run.stderr or "")
    except (OSError, subprocess.SubprocessError):
        out.update(state="不清楚", detail="无法确认登录状态，请测试连接。")
        return out
    if name == "claude":
        try:
            data = json.loads(run.stdout)
        except ValueError:
            data = {}
        method = str(data.get("authMethod") or "")
        if not data.get("loggedIn"):
            out.update(state="没登录", detail="请点击「登录」并完成 Claude 账号授权。")
        elif "api" in method.lower() and "key" in method.lower():
            out.update(state="API Key", detail="已配置 API Key，按量计费。")
        else:
            out.update(state="订阅", detail="已登录 Claude，使用订阅额度。")
        if data.get("loggedIn") and data.get("email"):
            out["who"] = str(data["email"])
        relay = _claude_relay()
        if relay:
            out.update(state="第三方中转", relay=relay, detail=f"Claude Code 当前通过第三方中转（{relay}）连接，可用模型以该服务为准。")
    elif name == "codex":
        low = said.lower()
        relay = _codex_relay(account)
        if relay:   # the owner's Codex sends to another provider (a relay like CC Switch, or their own): no ChatGPT sign-in needed
            out.update(state="第三方中转", relay=relay, detail=f"Codex 当前通过第三方中转（{relay}）连接，可用模型以该服务为准。")
        elif "chatgpt" in low and "logged in" in low:
            out.update(state="订阅", detail="已登录 ChatGPT，使用订阅额度。")
        elif "api key" in low:
            out.update(state="API Key", detail="已配置 API Key，按量计费。登录 ChatGPT 可使用订阅额度。")
        else:
            out.update(state="没登录", detail="请点击「登录」并完成 ChatGPT 账号授权。")
    return out


def _codex_relay(account=None):
    """The provider the owner's own Codex sends to when it is not OpenAI itself: its name and address, or ""."""
    import tomllib
    from urllib.parse import urlparse
    from .workenv import owner_codex_home
    try:
        from . import accounts
        account = accounts.chosen("codex") if account is None else account
        home = accounts.folder("codex", account) if account else owner_codex_home()
        data = tomllib.loads((home / "config.toml").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    name = str(data.get("model_provider") or "")
    if not name or name == "openai":
        return ""
    table = (data.get("model_providers") or {}).get(name) or {}
    host = urlparse(str(table.get("base_url") or "")).netloc
    return host or str(table.get("name") or name)


def subscriptions(config):
    """Each AI as it is used now (the chosen account), with its accounts when more than one can be signed in."""
    from . import accounts
    out = []
    for name in SUBS:
        if name not in accounts.NAMES or not accounts.supported():
            out.append(subscription(config, name))
            continue
        listed = []
        for a in accounts.listing(name):
            sub = subscription(config, name, a["id"])
            if a["id"] and sub.get("who") and a["label"] != sub["who"]:
                accounts.rename(name, a["id"], sub["who"])   # named after who signed in
                a["label"] = sub["who"]
            listed.append({**a, "state": sub["state"], "detail": sub["detail"], "installed": sub["installed"]})
        now = next(a for a in listed if a["chosen"])
        base = subscription(config, name, "") if not now["id"] else {**subscription(config, name, now["id"])}
        out.append({**base, "accounts": listed if base.get("installed") else []})
    return out


def login(config, name, account=""):
    """Open a terminal running the official login of this AI (for one of its accounts); the owner signs in there
    (小清 never sees it)."""
    import shlex
    from . import accounts
    from .sessions import open_terminal
    from .workenv import claude_binary, codex_binary, gemini_binary
    if name not in SUBS:
        raise MatrixError("不认识这个 AI。")
    binary = {"claude": claude_binary, "codex": codex_binary, "gemini": gemini_binary}[name](config)
    if not binary:
        raise MatrixError(f"这台电脑上没装 {SUBS[name][0]}。")
    where = [f"{k}={v}" for k, v in accounts.env(name, account).items()] if account else []
    open_terminal(shlex.join([*(["env", *where] if where else []), binary, *SUBS[name][2]]))
    return {"opened": True}


ENGINE_LABEL = {"claude": "Claude", "codex": "Codex", "gemini": "Gemini", "api": "API Key"}
QUOTA = re.compile(r"hit your (?:usage |session |weekly |5-hour )?limit|usage limit|(?:5-hour|weekly|daily) limit|(?<!rate )limit reached|"
                   r"usage_limit|quota exceeded|exceeded your current quota|resource_exhausted|out of credits|credit balance is too low", re.I)
RATE = re.compile(r"rate.?limit|too many requests|\b429\b|overloaded|\b529\b", re.I)
LOGIN = re.compile(r"not logged in|please run /login|log ?in again|login required|unauthori[sz]ed|\b401\b|invalid api key|"
                   r"invalid x-api-key|authentication|token (?:has )?expired|oauth token", re.I)
MODEL_NAMED = re.compile(r"\bmodel\s+[\"'“`]([^\"'”`\s]{1,60})[\"'”`]\s+(?:is\s+)?(?:not (?:available|found|supported)|unavailable|does not exist)", re.I)
BALANCE = re.compile(r"\b402\b|insufficient (?:balance|quota|funds)|insufficient_quota|余额不足|arrears|payment required", re.I)
from .aistatus import BLOCKING   # noqa: E402  nothing goes through this AI until it is over or fixed


def _until(text):
    """When a limit says it is over: an aware datetime, or None. 「resets 9:30pm」, 「try again in 2 hours 5 minutes」,
    「…|1764250200」 (a Unix time)."""
    from datetime import timedelta
    at = now()
    m = re.search(r"resets?\s+(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*([ap]m)\b", text, re.I) \
        or re.search(r"try again at\s+(\d{1,2}):(\d{2})\s*([ap]m)?", text, re.I)
    if m:
        h, mi = int(m.group(1)) % 12 if m.group(3) else int(m.group(1)), int(m.group(2) or 0)
        if (m.group(3) or "").lower() == "pm":
            h += 12
        if h < 24 and mi < 60:
            t = at.replace(hour=h, minute=mi, second=0, microsecond=0)
            return t if t > at else t + timedelta(days=1)
    m = re.search(r"(?:try again|retry|resets?) in\s+(?:(\d+)\s*(?:days?|d)\b)?\s*(?:(\d+)\s*(?:hours?|hrs?|h)\b)?\s*,?\s*(?:(\d+)\s*(?:minutes?|mins?|m)\b)?", text, re.I)
    if m and any(m.groups()):
        d, h, mi = (int(x or 0) for x in m.groups())
        return at + timedelta(days=d, hours=h, minutes=mi)
    m = re.search(r"limit reached\|(\d{10})", text)
    if m:
        from datetime import datetime
        return datetime.fromtimestamp(int(m.group(1)), TZ)
    return None


def diagnose(name, lines, timed_out=False, limit=""):
    """Why a run gave no answer, from what the program printed: {"kind", "text", "until"?}. kind is "quota" (the
    subscription's limit is used up), "rate" (too many requests just now), "login", "key", "balance", "timeout",
    "model" or "other"; text says it in words the owner can act on."""
    who = ENGINE_LABEL.get(name, name)
    if timed_out:
        return {"kind": "timeout", "text": f"超时了（{limit}没回）" if limit else "超时了"}
    said = [str(l).strip() for l in lines if str(l).strip()]
    plain = []
    for l in said:   # a JSON event: the words inside it
        try:
            e = json.loads(l)
        except ValueError:
            plain.append(l)
            continue
        if isinstance(e, dict):
            err = e.get("error")
            bits = [e.get("result") if e.get("is_error") or e.get("subtype", "").startswith("error") else "", e.get("message"),
                    err.get("message") if isinstance(err, dict) else err]
            plain += [str(b) for b in bits if b and isinstance(b, (str, int))]
    whole = "\n".join(plain or said)
    errors = [l for l in (plain or said) if any(w in l.lower() for w in ("error", "failed", "unauthorized", "401", "403", "not found", "invalid", "limit"))]
    problem = (errors or plain or said or ["没有回复"])[-1][:300]
    low = whole.lower()
    if "no longer supported" in whole or "IneligibleTier" in whole or "GEMINI_API_KEY" in whole:
        return {"kind": "login", "text": GEMINI_LOGIN_HELP}
    if BALANCE.search(whole) and (name == "api" or "insufficient" in low or "402" in low):
        return {"kind": "balance", "text": f"{who} 的账户余额或额度不够了：到服务商后台充值后就能接着用。"}
    if QUOTA.search(whole):
        until = _until(whole)
        return {"kind": "quota", "until": until.isoformat(timespec="minutes") if until else "",
                "text": f"{who} 的额度用完了" + (f"，{until.strftime('%m-%d %H:%M' if until.date() != now().date() else '%H:%M')} 恢复" if until else "，要等它的额度恢复")}
    # 「Model "x" is not available」 names the model, so the model is the problem even behind a 404 from a responses URL
    named = MODEL_NAMED.search(whole)
    if named:
        return {"kind": "model", "text": f"{who} 用不了模型「{named[1]}」：在「设置 → AI 引擎」里换一个能用的模型。"}
    if name == "api" and "responses" in low and any(w in low for w in ("404", "not found", "405")):
        return {"kind": "model", "text": "这个地址的接口格式暂时用不了。换成服务商提供的另一种格式地址（DeepSeek、Kimi、智谱都有 Anthropic 格式），或换一个供应商。"}
    if LOGIN.search(whole):
        if name == "api":
            return {"kind": "key", "text": "API Key 不对或已失效：到服务商后台重新复制一个填进来。"}
        return {"kind": "login", "text": f"{who} 没登录或登录过期了：在「设置 → AI 引擎」里点它的「登录」。"}
    if RATE.search(whole):
        until = _until(whole)
        return {"kind": "rate", "until": until.isoformat(timespec="minutes") if until else "",
                "text": f"{who} 现在请求太多，被限流了" + (f"，{until.strftime('%H:%M')} 后再试" if until else "，过一会儿自动再试")}
    if re.search(r"model .{0,40}(?:not found|does not exist|not supported|not available|unavailable|unknown)|invalid model", low):
        return {"kind": "model", "text": f"{who} 不认这个模型名：{problem}（在「设置 → AI 引擎」里换一个能用的模型）"}
    from .redact import debug, user_text, BUSY
    debug(f"engine {name} failed: {problem}")   # the program's own words stay in the debug log
    return {"kind": "other", "text": user_text(problem, fallback=f"{who}这次没有成功，详细情况已记在本机调试日志里，稍后会自动再试")}


def failure_text(name, lines, timed_out=False, limit=""):
    """Why a run gave no answer, in words the owner can act on, from what the program printed."""
    return diagnose(name, lines, timed_out, limit)["text"]


def test_engine(root, config, name):
    """Can this AI be reached right now? One tiny turn in a scratch folder: did it answer, how long, which model.
    The result is kept for the settings page."""
    from . import thread as conversation
    if name == "api":
        from .api_profiles import probe
        result = probe(config,usage_root=root)
        result.update(at=now().strftime("%m-%d %H:%M"), name="API Key")
        conversation.set_setting(Path(root), "engine_test:api", result)
        return {k: v for k, v in result.items() if k != "sig"}
    base = run_class(name)

    class Probe(base):
        raw = ()

        def _event(self, line, on_event):
            self.raw = (*self.raw, line)[-30:]
            super()._event(line, on_event)

    folder = scratch(root, "engine-test", name)
    (folder / ".last.txt").unlink(missing_ok=True)
    started = time.monotonic()
    model = {"claude": config.worker_claude_model or "Claude 账号默认", "gemini": config.worker_gemini_model or "Gemini 默认",
             "api": " · ".join(x for x in api_target(config)[::2] if x)}.get(name, config.worker_model)
    try:
        run = Probe(config, folder, effort="low", timeout_minutes=2, ephemeral=True).run("只回复两个字：连通。不要运行任何命令。")
        reply = (folder / ".last.txt").read_text(encoding="utf-8").strip() if (folder / ".last.txt").is_file() else ""
        ok = "连通" in reply
        # it answered, but not the AI: e.g. "Not logged in · Please run /login"
        from . import aistatus
        diag = None if ok else diagnose(name, run.tail or run.raw, run.timed_out, "2 分钟")
        if ok:
            aistatus.clear(root, name)
        else:
            aistatus.mark(root, name, diag)
        problem = "" if ok else (diag["text"] if diag["kind"] != "other" or not reply else failure_text(name, [reply], run.timed_out, "2 分钟"))
        result = {"ok": ok, "reply": reply[:60], "error": problem, "seconds": round(time.monotonic() - started, 1)}
    except MatrixError as exc:
        result = {"ok": False, "reply": "", "error": str(exc), "seconds": round(time.monotonic() - started, 1)}
    result.update(model=model, at=now().strftime("%m-%d %H:%M"), name=base.NAME)
    conversation.set_setting(Path(root), f"engine_test:{name}", result)
    return result


def translate_jira(root, texts):
    """{key: original} → {key: Chinese}, one short run of the sorting AI for the whole batch (Jira sync
    passes it in). Raises when the AI gives nothing usable; the rows then wait for a later round."""
    from .config import load
    from .workenv import scratch
    config = load(root / "config.yaml")
    folder = scratch(root, "jira-translate")
    (folder / ".last.txt").unlink(missing_ok=True)
    prompt = ("把下面 JSON 里每个 Jira 单子的标题和正文翻译成简体中文，给中国同事看：意思完整、不删不总结，"
              "单号、代码、链接、产品名、人名原样保留；本来就是中文的原样照抄。不要运行任何命令，"
              "最终回复只输出一个 JSON 对象，键不变，值是译文。\n\n" + json.dumps(texts, ensure_ascii=False))
    engine(root, "sort")(config, folder, effort="low", timeout_minutes=5, ephemeral=True).run(prompt)
    reply = (folder / ".last.txt").read_text(encoding="utf-8") if (folder / ".last.txt").is_file() else ""
    try:
        out = json.loads(reply[reply.index("{"):reply.rindex("}") + 1])
    except ValueError:
        raise MatrixError("Jira 翻译：AI 的回复格式不对，稍后再试") from None
    return {k: str(v).strip()[:3000] for k, v in out.items() if k in texts and str(v).strip()}


def judge_jira_reply(root, facts):
    """A finished Jira row got replies from others: {title, quote, replies: [{who, text}]} → {reopen, why}, one short
    run of the sorting AI (Jira sync passes it in). Raises when the AI gives nothing usable; the sync then reopens."""
    from .config import load
    from .workenv import scratch
    config = load(root / "config.yaml")
    folder = scratch(root, "jira-judge")
    (folder / ".last.txt").unlink(missing_ok=True)
    prompt = ("下面是一个本人已标记完成的 Jira 单子，完成之后别人又回复了。判断这些回复是否需要本人重新处理："
              "提出了新问题、原问题没解决或复现、追问、要求补充或改动 → reopen 为 true；"
              "只是致谢、确认已解决、关单通知、和本人无关的讨论 → reopen 为 false。拿不准就 true。"
              "不要运行任何命令，最终回复只输出一个 JSON 对象：{\"reopen\": true 或 false, \"why\": \"一句中文，说清回复里讲了什么\"}。\n\n"
              + json.dumps(facts, ensure_ascii=False))
    engine(root, "sort")(config, folder, effort="low", timeout_minutes=5, ephemeral=True).run(prompt)
    reply = (folder / ".last.txt").read_text(encoding="utf-8") if (folder / ".last.txt").is_file() else ""
    try:
        out = json.loads(reply[reply.index("{"):reply.rindex("}") + 1])
    except ValueError:
        raise MatrixError("Jira 回复判断：AI 的回复格式不对") from None
    if not isinstance(out.get("reopen"), bool):
        raise MatrixError("Jira 回复判断：AI 没给出是否重新打开")
    return {"reopen": out["reopen"], "why": str(out.get("why") or "").strip()}
