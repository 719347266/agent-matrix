"""Always-on listener: Feishu pushes events here, plain code handles them at once. No model.

    python -m agent_matrix.listen            # runs forever (installed as a launchd agent)
    python -m agent_matrix.listen --status   # what is connected right now

Pushed events (one `lark-cli event consume` child each):
  im.message.receive_v1                    owner's replies to the bot → applied, ✓ within seconds
  vc.meeting.participant_meeting_ended_v1  meeting ended → queued immediately
  vc.note.generated_v1                     notes/transcript ready → marked ready; the AI employee
                                           (worker.py) is woken at once for extraction
  task.task.update_user_access_v2          Feishu task changed → synced into the task table
  card.action.trigger                      a tapped card button → applied, the card turns into "✓ 已完成"
开发模式 waiting for the owner → a Feishu card + a Slack DM with 批准/拒绝 buttons (approval_push.py, every 5 s;
Slack taps arrive over a Socket Mode websocket in their own thread).
Timers: prep cards ~30 min before meetings, brief catch-up, Friday review (every minute);
chat reading (every 30 min); Feishu task sync fallback (every 15 min); the AI employee is
started every 2 minutes when it is not already working (it exits when nothing is left).

A subscription the Feishu console has not enabled yet is retried every 10 minutes, so
enabling it later needs no restart. Every job is idempotent with the 5-minute fallback poll.
"""
import argparse
from contextlib import closing
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import queue as queuelib
import sqlite3
import subprocess
import sys
import threading
import time
import traceback

from .bitable import js
from .config import load
from .account_gate import allowed as account_allowed
from .feishu import Feishu
from .models import MatrixError, MatrixBusy
from .state import State, exclusive_lock
from .timeutil import TZ

EVENTS = [("im.message.receive_v1", "bot"), ("vc.meeting.participant_meeting_ended_v1", "user"),
          ("vc.note.generated_v1", "user"), ("task.task.update_user_access_v2", "user"),
          ("card.action.trigger", "bot")]


def log(*parts):
    print(datetime.now(TZ).strftime("%m-%d %H:%M:%S"), *parts, flush=True)


def hymem_loop(root, path):
    """检索增强: writes what is queued into Hy Memory in the background (the model calls take seconds each)."""
    from . import hymem
    while True:
        time.sleep(30)
        try:
            if not account_allowed(root):continue
            config = load(path)
            hymem.mark(root, hymem.ready(config))   # writers in other processes check this flag
            if hymem.ready(config):
                written, failed = hymem.flush(root, config)
                if written or failed:
                    log("hymem", f"写入 {written}，失败 {failed}")
        except Exception as exc:
            log("hymem failed", type(exc).__name__, str(exc)[:200])


def _poll_sec(root, source, default_sec, *, lo=60, hi=3600):
    """Per-channel sync interval in seconds from state.db `sync:intervals`, falling back to default_sec."""
    try:
        st = State(root / "state/state.db")
        try:
            saved = st.get("sync:intervals") or {}
        finally:
            st.close()
        val = int(saved.get(source)) if isinstance(saved, dict) and saved.get(source) is not None else None
        if val is not None:
            return max(lo, min(hi, val))
    except Exception:
        pass
    return default_sec


class WechatGate:
    """Conversations over the plan's quota are not read: their history is never asked for, and nothing of them is
    filed (cursors stay, so a conversation the owner keeps later is read from where it stopped)."""

    def __init__(self, root, wechat):
        self.root, self.wechat, self.held, self.names, self._senders = root, wechat, set(), {}, None

    def run(self, cli, *args, **kw):
        from . import cloudaccount
        if len(args) > 1 and args[0] == "history" and not cloudaccount.wechat_allow(self.root, args[1], self.names.get(args[1], "")):
            self.held.add(args[1])
            return {"messages": []}
        out = self.wechat._run(cli, *args, **kw)
        if args and args[0] == "sessions" and isinstance(out, list):
            self.names = {s.get("username"): s.get("chat") for s in out if isinstance(s, dict)}
        return out

    def get(self, chat_id, default=None):   # who wrote each private chat's last line, read only when asked
        if self._senders is None:
            self._senders = self.wechat.last_senders()
        return self._senders.get(chat_id, default)

    def keep(self, chats):
        from . import cloudaccount
        return [c for c in chats if c["id"] not in self.held and cloudaccount.wechat_allow(self.root, c["id"], c.get("name", ""))]


def wechat_loop(root, path, wake=None):
    """WeChat is read in its own thread: the command takes minutes, so nothing waits for it and the project lock
    is only held for the moment the result is filed."""
    from .sources import wechat
    first_boot = True
    while True:
        # Check persisted blocked status immediately so startup never sleeps 120s before fast session-stream kicks in
        try:
            st0 = State(root / "state/state.db")
            try:
                fast_mode = bool((st0.get("wechat:status") or {}).get("blocked")) and bool(st0.get("wechat:backfilled"))
            finally:
                st0.close()
        except Exception:
            fast_mode = False
        wait_sec = 5 if first_boot else _poll_sec(root, "wechat", 25 if fast_mode else 120, lo=10, hi=600)
        first_boot = False
        wechat.NOW.wait(wait_sec)   # customizable per-channel interval (default 25s in session-stream mode)
        wechat.NOW.clear()
        try:
            if not account_allowed(root):continue
            config = load(path)
            from . import membership
            if not config.wechat_enabled or config.intake_mode == "manual" or not membership.source_on(root, config, "wechat"):
                continue
            from . import worktime
            run = worktime.state(root)
            if not run["on"] and not run.get("urgent"):   # after hours: read in the morning (the cursors keep the place)
                continue
            state = State(root / "state/state.db")
            try:
                seen = wechat.cursors(state)
                sigs = wechat.last_sigs(state)
                missed = dict(state.get("wechat:missed") or {})   # chats not read while the keys were old
                full = not state.get("wechat:backfilled")   # first time WeChat is on here: read all readable history once
                prev_status = state.get("wechat:status") or {}
                watch_items = state.get("wechat:watch") or []
            finally:
                state.close()
            watched = {w.get("id") or w.get("name") for w in watch_items if isinstance(w, dict)} | {
                w.get("name") for w in watch_items if isinstance(w, dict) and w.get("name")}
            fast_mode = bool(prev_status.get("blocked")) and not full
            now = datetime.now(TZ)
            try:
                # a full import reads every readable chat of the last week in one pass (no 4-per-round trickle);
                # when macOS WeChat 4.x locks new message_N.db shards, switch to fast session.db-only streaming
                gate = WechatGate(root, wechat)
                read = wechat.collect(config, seen, now, missed=missed,
                                      since_hours=24 * 7 if full else 2,
                                      max_chats=200 if full else (60 if fast_mode else wechat.MAX_CHATS_PER_ROUND),
                                      sessions_limit=200 if full else (80 if fast_mode else 40),
                                      watched=watched, fast_session_only=fast_mode, sigs=sigs, run=gate.run, senders=gate)
                read["chats"] = gate.keep(read["chats"])
            except MatrixError as exc:
                state = State(root / "state/state.db")
                try:
                    blocked = wechat.blocked_app(exc)   # macOS keeps WeChat's files from this program: the owner grants it once
                    state.set("wechat:status", {"ok": False, "at": now.strftime("%m-%d %H:%M"), "error": str(exc)[:160], **({"fda": blocked} if blocked else {})})
                finally:
                    state.close()
                log("wechat", "→", str(exc)[:160])
                continue
            for _ in range(20):   # the lock is busy only for moments
                try:
                    with exclusive_lock(root / "state"):
                        state = State(root / "state/state.db")
                        try:
                            out = wechat.store(config, root, state, now, read)
                        finally:
                            state.close()
                    break
                except MatrixBusy:
                    time.sleep(3)
            else:
                continue
            if full:   # the one-time full import ran: do not do it again on this computer
                state = State(root / "state/state.db")
                try:
                    state.set("wechat:backfilled", now.isoformat())
                finally:
                    state.close()
                log("wechat", "首次全量导入完成", json.dumps(out, ensure_ascii=False))
            if out["chats"] or out["candidates"]:
                log("timer", "wechat", "→", json.dumps(out, ensure_ascii=False))
            if out["candidates"] and wake:
                wake(config)
        except Exception as exc:
            log("wechat failed", type(exc).__name__, str(exc)[:200])


def cloud_loop(root, stop=None):
    """超级清单账号: once a minute a heartbeat and what was counted offline (a full refresh every 5 minutes), and
    meetings held for the month's quota go on once there is room. Nothing here stops the local work."""
    from . import cloudaccount
    from .meeting_watch import MeetingQueue, release_quota
    n = 0
    while not (stop and stop.is_set()):
        try:
            if cloudaccount.account(root):
                cloudaccount.sync(root, full=n % 5 == 0)
                if n % 5 == 0:
                    from . import membership
                    from .config import load as load_config
                    membership.report(root, load_config(root / "config.yaml"))
            if not account_allowed(root):
                (stop.wait if stop else time.sleep)(60)
                continue
            told = cloudaccount.quota_notices(root)   # 80% of the plan: said once a month in 消息
            from . import membership
            told = told + membership.notices(root)
            if told:
                log("cloud", "额度提醒", told)
            if n % 5 == 0 and (root / "state/state.db").exists():
                with exclusive_lock(root / "state", wait=5):
                    state = State(root / "state/state.db")
                    try:
                        released = release_quota(root, MeetingQueue(state), datetime.now(TZ))
                    finally:
                        state.close()
                if released:
                    log("cloud", "会议额度恢复，继续整理", len(released))
        except Exception as exc:
            log("cloud failed", type(exc).__name__, str(exc)[:160])
        n += 1
        (stop.wait if stop else time.sleep)(60)


def outside_loop(root, path, wake=None):
    """企业微信, 钉钉, the mailboxes and 电报 are read in their own thread, each at its own configured interval (default 5 min,
    or at once when just connected / manually synced). One that fails does not stop the others."""
    from .sources import dingtalk, mail, outside, telegram, wecom
    last_run = {}
    while True:
        forced = outside.NOW.wait(30)
        outside.NOW.clear()
        try:
            if not account_allowed(root):continue
            config = load(path)
            if config.intake_mode == "manual":
                continue
            from . import worktime
            run = worktime.state(root)
            if not run["on"] and not run.get("urgent"):   # after hours: read in the morning (each keeps its place)
                continue
        except Exception as exc:
            log("outside failed", type(exc).__name__, str(exc)[:200])
            continue
        now_m = time.monotonic()
        from . import membership
        for module, on in ((wecom, config.wecom_enabled and membership.source_on(root, config, "wecom")),
                           (dingtalk, config.dingtalk_enabled and membership.source_on(root, config, "dingtalk")),
                           (mail, config.mail_enabled and bool(mail.accounts(config)) and membership.source_on(root, config, "mail")),
                           (telegram, config.telegram_enabled and bool(telegram.token(config)) and membership.source_on(root, config, "telegram"))):
            if not on:
                continue
            every = _poll_sec(root, module.SOURCE, outside.EVERY_MINUTES * 60, lo=60, hi=3600)
            if not forced and module.SOURCE in last_run and now_m - last_run[module.SOURCE] < every:
                continue
            last_run[module.SOURCE] = now_m
            try:
                _read_outside(root, config, module, wake)
            except Exception as exc:
                log("outside failed", module.SOURCE, type(exc).__name__, str(exc)[:200])


def context_loop(root, path):
    """CRM and note pagination can take minutes. Keep it off the mail and message polling thread."""
    from . import context_sources, worktime
    from .sources import context_auth
    while True:
        time.sleep(60)
        try:
            if not context_auth.store_path(root).is_file() or not account_allowed(root):
                continue
            cfg = load(path)
            if cfg.intake_mode != "manual" and worktime.state(root)["on"]:
                context_sources.tick(root, cfg)
        except Exception as exc:
            log("context sources", type(exc).__name__)


def _read_outside(root, config, module, wake):
    from .sources import outside
    now = datetime.now(TZ)
    state = State(root / "state/state.db")
    try:
        read = module.collect(config, state, now, root=root) if getattr(module, "WANTS_ROOT", False) else module.collect(config, state, now)
    except MatrixError as exc:
        outside.set_status(state, module.SOURCE, now, ok=False, error=str(exc)[:160])
        log(module.SOURCE, "→", str(exc)[:160])
        return
    finally:
        state.close()
    for _ in range(20):   # the lock is busy only for moments
        try:
            with exclusive_lock(root / "state"):
                state = State(root / "state/state.db")
                try:
                    out = module.store(config, root, state, now, read)
                finally:
                    state.close()
            break
        except MatrixBusy:
            time.sleep(3)
    else:
        return
    if any(out.get(k) for k in ("meetings", "candidates")):
        log("timer", module.SOURCE, "→", json.dumps(out, ensure_ascii=False))
        if wake:
            wake(config)


def backup_loop(root, path):
    """小清 keeps the items on this computer; this copies every change to the Feishu table in the background,
    in its own thread, so a slow or failing Feishu never holds up a click or another timer."""
    from . import itemstore
    client, wait = None, 3
    while True:
        time.sleep(wait)
        try:
            if not account_allowed(root):continue
            config = load(path)
            if not itemstore.enabled(config) or not itemstore.imported(root) or not itemstore.status(root)["pending"]:
                wait = 3
                continue
            if config.item_store in ("notion", "device"):
                from . import notion
                out = itemstore.backup(root, push=notion.push(config) if config.item_store == "notion" else lambda *a: None,
                                       target="Notion ")
                if out["pushed"] and config.item_store == "notion":
                    log("backup", out["pushed"], "→ Notion", "· 还剩", out["pending"])
                wait = 3 if out["pushed"] or not out["pending"] else 60
                continue
            if client is None:
                client = Feishu(config, root)
                client.use_local_items = False  # this one writes the Feishu table itself
                client.verify_owner(client.auth())
            out = itemstore.backup(root, client)
            if out["pushed"]:
                log("backup", out["pushed"], "→ 飞书", "· 还剩", out["pending"])
            wait = 3 if out["pushed"] or not out["pending"] else 60
        except Exception as exc:
            client, wait = None, 60
            log("backup failed", type(exc).__name__, str(exc)[:160])


class Consumer(threading.Thread):
    """Keeps one `lark-cli event consume` alive and forwards each event line."""

    def __init__(self, key, identity, inbox, status, binary):
        super().__init__(daemon=True)
        self.key, self.identity, self.inbox, self.status, self.binary = key, identity, inbox, status, binary
        self.stopped=threading.Event();self.proc=None

    def stop(self):
        self.stopped.set()
        if self.proc and self.proc.poll() is None:self.proc.terminate()

    def run(self):
        delay = 10
        while not self.stopped.is_set():
            env = dict(os.environ, LARKSUITE_CLI_NO_UPDATE_NOTIFIER="1", LARKSUITE_CLI_NO_SKILLS_NOTIFIER="1")
            from .feishu import resolve_lark
            proc = subprocess.Popen([resolve_lark(self.binary), "event", "consume", self.key, "--as", self.identity],
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    text=True, env=env)  # stdin stays open: EOF would end the stream
            self.proc=proc
            if self.stopped.is_set():
                proc.terminate()
                proc.wait()
                return
            errors = []
            def read_errors():
                for line in proc.stderr:
                    errors.append(line)
                    if "ready event_key" in line:
                        self.status[self.key] = "live"
            threading.Thread(target=read_errors, daemon=True).start()
            self.status[self.key] = "connecting"
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                self.status[self.key] = "live"
                delay = 10
                try:
                    self.inbox.put((self.key, json.loads(line)))
                except ValueError:
                    log("bad event line", self.key)
            proc.wait()
            if self.stopped.is_set():return
            text = "".join(errors)
            if "not subscribed in console" in text:
                self.status[self.key] = "not_subscribed"
                import re as _re
                link = _re.search(r"https://open\.feishu\.cn/page/launcher[^\s\"]+", text)
                if link:
                    self.status["link:" + self.key] = link.group(0)  # kept locally, shown by the monitor
                time.sleep(600)
                continue
            if "ready event_key" in text and proc.returncode == 0:
                self.status[self.key] = "reconnecting"
            else:
                self.status[self.key] = f"error {proc.returncode}"
                log("consumer stopped", self.key, text[-300:].replace("\n", " "))
            time.sleep(delay)
            delay = min(delay * 2, 300)


class Listener:
    def __init__(self, path):
        self.path, self.root = path, path.parent
        self.inbox = queuelib.Queue()
        self.status = {}
        self.retry = []
        self.last = {}
        self.fixed_done = {}

    def locked(self, job):
        """Run a job under the project lock; a busy lock means try again shortly."""
        config = load(self.path)
        with exclusive_lock(self.root / "state"):
            state = State(self.root / "state/state.db")
            try:
                client = Feishu(config, self.root)
                try:
                    client.verify_owner(client.auth())
                except MatrixError as exc:
                    if not isinstance(exc, MatrixBusy) and not client.feishu_free():
                        from .feishu import note_health
                        note_health(state, exc)   # every timer stops here while Feishu cannot be used: say so on the page
                    raise
                if not client.feishu_free():
                    from .feishu import note_health
                    note_health(state)
                return job(config, client, state)
            finally:
                state.close()

    def heartbeat(self):
        state = State(self.root / "state/state.db")
        try:
            state.set("listen:heartbeat", datetime.now(TZ).isoformat())
            state.set("listen:status", {k: v for k, v in self.status.items() if not k.startswith("link:")})
            state.set("listen:links", {k[5:]: v for k, v in self.status.items() if k.startswith("link:")})
        finally:
            state.close()
        from . import activity
        activity.beat(self.root, "实时监听", " / ".join(f"{k.split('.')[0]}:{v}" for k, v in self.status.items()))

    # ---- event handlers -------------------------------------------------------
    def on_message(self, config, client, state, event):
        from .reply import handle
        from .delivery import send_once
        from hashlib import sha256
        sender = event.get("sender_id") or {}
        sender = sender.get("open_id") if isinstance(sender, dict) else sender
        mid = event.get("message_id") or event.get("id")
        if event.get("chat_type") != "p2p" or sender != config.owner_open_id or not mid:
            return "ignored"
        if state.get("inbox:seen:" + mid):
            return "seen"
        body = event.get("content") or ""
        try:
            parsed = json.loads(body) if isinstance(body, str) else body
            text = parsed.get("text", "") if isinstance(parsed, dict) else str(body)
        except ValueError:
            text = str(body)
        if event.get("chat_id"):
            state.set("inbox:chat_id", event["chat_id"])
        reply = handle(config, client, state, text, source="feishu", message_ref=mid) if text.strip() else None
        if reply:
            send_once(state, "reply-ack:" + mid, lambda: client.send_self(reply, "ack-" + sha256(mid.encode()).hexdigest()[:32]))
        state.set("inbox:seen:" + mid, True)
        return "handled" if reply else "not_a_command"

    def on_card(self, config, client, state, event):
        """A「✓ 完成」/「✓ 通过」button on a card: run its command like a typed reply, then confirm."""
        from .reply import handle
        from .delivery import send_once
        from hashlib import sha256
        if event.get("operator_id") != config.owner_open_id or event.get("action_tag") != "button":
            return "ignored"
        try:
            value = json.loads(event.get("action_value") or "{}")
        except ValueError:
            value = {}
        cmd = value.get("cmd") if isinstance(value, dict) else None
        eid = event.get("event_id") or ""
        if not cmd or not eid:
            return "no_command"
        if state.get("card:seen:" + eid):
            return "seen"
        # The test card's button ("给我发张测试卡片"): changes nothing, only proves taps arrive.
        reply = "✓ 按钮可用" if cmd == "__ping__" else handle(config, client, state, cmd, source="card", message_ref=eid)
        # The card itself changes ("✓ 已完成 14:52"); a chat message only when the card cannot be updated.
        from .cards import update_in_place
        in_place = bool(reply) and update_in_place(client, client.root, event, cmd, reply, datetime.now(TZ))
        if reply and not in_place:
            send_once(state, "card-ack:" + eid, lambda: client.send_self(reply, "card-" + sha256(eid.encode()).hexdigest()[:32]))
        state.set("card:seen:" + eid, True)
        return "updated" if in_place else "handled"

    def on_slack_item(self, config, client, state, payload):
        """A choice tapped on a Slack item message (我来 / 交给 AI / 不做 / 通过…): run like the 小清 button."""
        from .approval_push import on_item_tap
        return on_item_tap(config, client, state, payload)   # reply.handle wakes the AI itself for 交给 AI / 继续

    def on_slack_text(self, config, client, state, event):
        """The owner typed in the Slack bot's DM: a reply command, answered in the same DM."""
        from .approval_push import on_text
        return on_text(config, client, state, event)

    def on_meeting(self, config, client, state, event):
        if config.intake_mode == "manual":
            return "manual"
        from .meeting_watch import MeetingQueue, MeetingSource, ingest
        mid = event.get("meeting_id") or (event.get("note_source") or {}).get("source_entity_id")
        if not mid:
            return "no_meeting_id"
        result = ingest(config, MeetingSource(client), MeetingQueue(state), str(mid), datetime.now(TZ))
        self.wake_worker(config, force=True)
        return result

    def on_task(self, config, client, state, event):
        from .sources import feishu_tasks
        if config.intake_mode == "manual":
            return "manual"
        return feishu_tasks.sync(config, client, state, datetime.now(TZ)) if config.feishu_tasks_enabled else "off"

    def dispatch(self, key, event):
        if not account_allowed(self.root):return
        handler = {"im.message.receive_v1": self.on_message, "vc.note.generated_v1": self.on_meeting,
                   "vc.meeting.participant_meeting_ended_v1": self.on_meeting,
                   "task.task.update_user_access_v2": self.on_task, "card.action.trigger": self.on_card, "slack.item": self.on_slack_item, "slack.text": self.on_slack_text}[key]
        try:
            result = self.locked(lambda c, cl, s: handler(c, cl, s, event))
            log("event", key, "→", json.dumps(result, ensure_ascii=False, default=str)[:160])
        except MatrixBusy:
            self.retry.append((time.time() + 15, key, event))
        except Exception as exc:  # one bad event must not stop the listener
            log("event failed", key, type(exc).__name__, str(exc)[:200])
            from . import activity
            activity.log(self.root, "error", f"实时事件处理出错：{key}", detail=str(exc), status="failed")

    # ---- timers -----------------------------------------------------------------
    def push_approvals(self, config, no_feishu):
        """开发模式 waiting for the owner → a Feishu card and a Slack message with 批准 / 拒绝 buttons."""
        from . import approval_push
        if approval_push.slack_ready(config):
            state = State(self.root / "state/state.db")
            try:
                if approval_push.push_slack(self.root, config, state):
                    log("approvals", "slack updated")
                from .snapshot import _snapshot
                if approval_push.push_items(self.root, config, state, _snapshot(self.root).get("rows") or []):
                    log("attention", "slack updated")
            except Exception as exc:
                self.trouble("approvals-slack", f"{type(exc).__name__} {str(exc)[:300]}")
            finally:
                state.close()
        if no_feishu:
            return
        state = State(self.root / "state/state.db")
        try:   # the Feishu login check costs a lark-cli call: only when a card is actually due
            due = approval_push.unsent_feishu(self.root, config, state)
        finally:
            state.close()
        if due:
            try:
                log("approvals", "feishu cards", self.locked(lambda c, cl, s: approval_push.push_feishu(c, cl, s)))
            except MatrixBusy:
                self.last["approvals"] = 0
            except Exception as exc:
                self.trouble("approvals-feishu", f"{type(exc).__name__} {str(exc)[:300]}")

    def every(self, name, seconds):
        now = time.time()
        if now - self.last.get(name, 0) >= seconds:
            self.last[name] = now
            return True
        return False

    def trouble(self, name, what):
        """A timer went wrong: always in the log. Transient server/network/storage blips are logged as swallowed until
        3 consecutive rounds fail so users are never spammed with unactionable 502/network alerts."""
        log("timer failed", name, what[:300])
        from . import activity
        streaks = getattr(self, "trouble_streaks", {})
        streaks[name] = streaks.get(name, 0) + 1
        self.trouble_streaks = streaks
        if activity.is_transient(what) and streaks[name] < 3:
            activity.log(self.root, "error", f"后台定时任务出错：{name}", detail=what, status="swallowed", ref=f"job:{name}")
            return
        key, seen = f"{name}|{what[:80]}", getattr(self, "troubles", {})
        if time.time() - seen.get(key, 0) < 1800:
            return
        seen[key] = time.time()
        self.troubles = seen
        activity.log(self.root, "error", f"后台定时任务出错：{name}", detail=what, status="failed", ref=f"job:{name}")

    def _job_ok(self, name):
        streaks = getattr(self, "trouble_streaks", {})
        resolved = getattr(self, "_resolved_jobs", None)
        if resolved is None:
            resolved = set()
            self._resolved_jobs = resolved
        if streaks.pop(name, 0) or name not in resolved:
            resolved.add(name)
            from . import activity
            activity.resolve(self.root, f"job:{name}")

    def tidy_round(self, cfg, run):
        """整理时段 (tidytime): learn, catalog, people and tidy wait for the day's round; once it is due and 小清 is idle
        the AI employee is woken for it (after hours too), the round's other work is started (the local index of the
        owner's AIs, write-backs to Cindy) and a round that has nothing left is closed."""
        try:
            from . import drive, improve, tidytime
            began = tidytime.hooks(self.root, extra=[("improve", improve.tidy_hook)])   # 量和改：一轮一次
            if began:
                log("tidy", "round", ",".join(began))
            drive.evening_finish(self.root)
            if not run["on"] and drive._evening(self.root) and tidytime.due(self.root):
                self.wake_worker(cfg)   # in the hours the regular kick below does it
            self._job_ok("tidy_round")
        except Exception as exc:
            self.trouble("tidy_round", f"{type(exc).__name__} {str(exc)[:300]}")

    def wake_worker(self, config, force=False):
        """The AI employee runs in its own process; this only starts it when it is idle."""
        try:
            if not account_allowed(self.root):return
            from .workenv import kick
            if kick(self.root, config, force=force) == "started":
                log("worker", "started")
        except Exception as exc:
            log("worker kick failed", type(exc).__name__, str(exc)[:200])

    def pending_worker_wake(self, *, items, chats):
        """Check local deadlines even in manual intake mode. The picker revalidates each item."""
        from . import db as database
        path = self.root / "state/state.db"
        if not path.is_file():
            return False
        try:
            with closing(database.read(path)) as db:
                now = datetime.now(TZ).isoformat(timespec="microseconds")
                retry = items and db.execute("""SELECT 1 FROM prework_queue
                    WHERE status='queued' AND attempts>0 AND next_attempt_at<=? LIMIT 1""", (now,)).fetchone()
                pending = retry or (chats and db.execute("SELECT 1 FROM chat_candidates WHERE status='pending' LIMIT 1").fetchone())
            self._job_ok("queue_wake")
            return bool(pending)
        except sqlite3.Error as exc:
            self.trouble("queue_wake", str(exc))
            return False

    def meeting_check(self, config, client, state, now):
        """Finds finished meetings on the meeting_watch schedule (every 5 minutes while
        Feishu does not push meeting events) and starts the AI employee as soon as a transcript is ready.
        Returns the meetings that just became ready (empty when nothing happened, so the log stays quiet).
        A failure here is recorded and never stops the other minute jobs."""
        from . import membership
        if not config.meeting_watch_enabled or config.intake_mode == "manual" or not membership.source_on(self.root, config, "feishu"):
            return None
        from .meeting_watch import MeetingQueue, MeetingSource, check, fetch_ready
        from . import activity
        queue = MeetingQueue(state)
        before = {r["meeting_id"]: r["status"] for r in queue.list()}
        try:
            check(config, MeetingSource(client), queue, now)
            fetch_ready(config, client, queue, now)   # the transcript, in code, before any AI is woken for it
        except Exception as exc:
            detail = f"{type(exc).__name__}: {exc}"[:300]
            streaks = getattr(self, "trouble_streaks", {})
            streaks["meeting_check"] = streaks.get("meeting_check", 0) + 1
            self.trouble_streaks = streaks
            st_lbl = "swallowed" if activity.is_transient(detail) and streaks["meeting_check"] < 3 else "failed"
            activity.log(self.root, "error", "会议检查出错", detail=detail, status=st_lbl, ref="job:meeting_check")
            return None
        self._job_ok("meeting_check")
        activity.resolve(self.root, "job:meeting_check")
        rows = queue.list()
        activity.beat(self.root, "会议检查", f"待处理 {sum(r['status'] in {'ready', 'prepared', 'needs_attention'} for r in rows)} 场")
        # a meeting whose transcript could not be fetched went back to waiting: it wakes nobody
        new = [r["meeting_id"] for r in rows if r["status"] in {"ready", "prepared", "needs_attention"} and before.get(r["meeting_id"]) != r["status"]]
        if new:
            self.wake_worker(config, force=True)
        return new

    SCHEDULE = [("recurring", (6, 0), False), ("morning", (8, 30), True), ("evening", (21, 0), True)]

    def fixed_times(self):
        """06:00 周期事项, workday 08:30 早报 and 21:00 晚报, run here so no other scheduler is needed.

        Each runs once a day (also safe next to another scheduler: the brief keys are per date)."""
        now = datetime.now(TZ)
        for job, (h, m), workdays in self.SCHEDULE:
            if workdays and now.weekday() >= 5:
                continue
            if (now.hour, now.minute) < (h, m) or (now.hour, now.minute) > (h + 2, m):
                continue  # only within two hours of the slot; later catch-up is done by the brief itself
            key = f"listen:fixed:{job}:{now.date().isoformat()}"
            if self.fixed_done.get(key):
                continue
            self.fixed_done[key] = True
            def go(job=job):
                done = subprocess.run([sys.executable, "-m", "agent_matrix.scheduled", job], cwd=self.root, capture_output=True,
                                      env=dict(os.environ, XINXIANG_BOUND_ROOT=str(self.root.resolve())),
                                      text=True, encoding="utf-8", timeout=600)
                log("fixed", job, "→", (done.stdout or done.stderr or "").strip()[-160:])
            threading.Thread(target=go, daemon=True).start()

    def only_copy(self):
        """One background program per data folder: a second one (two windows opened at once, the installer's own
        start next to the owner's) would serve the same port and do every job twice. Held while this one runs."""
        from .state import _try_lock
        from .spaces import base_of
        base = base_of(self.root)   # one per computer's data folder, whichever account's space it runs for
        (base / "state").mkdir(parents=True, exist_ok=True)
        self._only = open(base / "state/listen.lock", "a+")
        try:
            _try_lock(self._only)
            return True
        except (BlockingIOError, OSError):
            self._only.close()
            return False

    def timers(self):
        if not account_allowed(self.root):return
        jobs = []
        from .itemstore import feishu_free, reads_feishu
        cfg = load(self.path)
        auto = cfg.intake_mode != "manual"
        no_feishu = feishu_free(cfg)        # no Feishu table: briefs, meeting prep cards, weekly review are off
        no_source = not reads_feishu(cfg)   # Feishu / Lark meetings, chats and tasks need it; Slack does not
        lark = cfg.lark_brand == "lark"     # Lark's API quota is per company and small: read less often
        from . import activity, syncnow, worktime
        forced = syncnow.ASKED.is_set()   # 立即同步: every source now, not on its own pace
        if forced:
            syncnow.ASKED.clear()
            for name in ("minute", "chats", "slack", "jira", "tasks"):
                self.last[name] = 0
            log("sync", "立即同步")
        run = worktime.state(self.root)   # the click marked the owner as here: after hours too it runs
        chats_on = run["on"] or bool(run.get("urgent"))   # 下班后只盯急事: chats are still read
        if self.every("permissions", 300):   # 系统权限: what the background can read now; the list the shell probes with
            def look(root=self.root, cfg=cfg):   # its own thread: a hung folder waits seconds, the loop does not
                try:
                    from . import permissions
                    permissions.refresh(root, cfg)
                except Exception as exc:
                    activity.swallowed(root, "listen.permissions", exc)
            threading.Thread(target=look, daemon=True, name="permissions").start()
        if self.every("sourcesetup", 600):   # 来源接入: sources that are on but not connected are connected (no browser here)
            try:
                from . import sourcesetup
                sourcesetup.auto(self.root, interactive=False)
            except Exception as exc:
                activity.swallowed(self.root, "listen.sourcesetup", exc)
        if self.every("notices", 20):   # 系统通知: what changed on the items, merged; the shells send it as system notifications
            try:
                from . import notices
                notices.collect(self.root)
            except Exception as exc:
                activity.swallowed(self.root, "listen.notices", exc)
        if self.every("tidy_round", 300):   # the day's round of sorting (tidytime): the local index of the owner's other AIs,
            self.tidy_round(cfg, run)        # write-backs to Cindy; the AI employee is woken for it after hours too
        if self.every("run_state", 60):
            activity.beat(self.root, "运行时间", run["text"])
        if run["on"] and self.every("minute", 300) and not no_source:   # after hours: meetings wait for the morning
            def minute(config, client, state):
                from .agents import meeting_prep, weekly_review
                from .reply import catch_up_briefs
                from . import monitor
                now = datetime.now(TZ)
                parts = []
                if not no_feishu and self.every("meeting_prep", 600):
                    parts.append(("prep", lambda: meeting_prep.run(config, client, state, now, horizon=35, lead=20)))
                if state.get("brief-v1:migration-stage") == "v1_active" and not no_feishu:
                    parts += [("catch_up", lambda: catch_up_briefs(config, client, state, now)),
                              ("weekly", lambda: weekly_review.run(config, client, state, now))]
                if not no_feishu:
                    parts += [("cindy_alert", lambda: monitor.alert_if_cindy_stalled(self.root, client, state, now))]
                parts += [("meetings", lambda: self.meeting_check(config, client, state, now))]
                out, wrong = {}, []
                for name, part in parts:   # each on its own: one that fails must not stop the others
                    try:
                        out[name] = part()
                    except MatrixBusy:
                        raise
                    except Exception as exc:
                        wrong.append(f"{name}: {type(exc).__name__} {str(exc)[:120]}")
                if wrong:
                    self.trouble("minute", "；".join(wrong))
                else:
                    self._job_ok("minute")
                return out
            jobs.append(("minute", minute))
        if run["on"] and self.every("snapshot", 600):
            def snapshot(config, client, state):
                from .workflow import Gateway
                from . import monitor
                rows = Gateway(client, state).rows()
                monitor.save_snapshot(self.root, rows)
                return {"rows": len(rows)}
            jobs.append(("snapshot", snapshot))
        from .sources import chats, slack
        # per-channel poll interval (default chat_poll_minutes for Feishu / Slack)
        fs_sec = _poll_sec(self.root, "feishu", cfg.chat_poll_minutes * 60)
        from . import membership
        if chats_on and auto and cfg.chat_watch_enabled and not no_source and self.every("chats", fs_sec):
            def chat_poll(config, client, state, _sec=fs_sec, _forced=forced):
                if not config.chat_watch_enabled or config.intake_mode == "manual" or not membership.source_on(self.root, config, "feishu"):
                    return "off"
                hour = datetime.now(TZ).strftime("%H:%M")
                if (hour < config.chat_extract_from or hour >= config.chat_extract_until) and not syncnow.active(state):
                    return "off_hours"
                out = chats.poll(config, client, state, datetime.now(TZ), skip_chat_ids=[state.get("inbox:chat_id")],
                                 every_seconds=_sec, force=_forced or syncnow.active(state))
                self._job_ok("chats")
                return out
            jobs.append(("chats", chat_poll))
        if chats_on and auto and not no_source and self.every("docmentions", 600):   # 文档里 @ 我: minutes and Docs notices
            def doc_poll(config, client, state):
                from . import docmentions
                if config.intake_mode == "manual" or not membership.source_on(self.root, config, "feishu"):
                    return "off"
                return docmentions.poll(config, client, state, datetime.now(TZ))
            jobs.append(("docmentions", doc_poll))
        if chats_on and auto and cfg.chat_watch_enabled and slack.token(cfg) and self.every("slack", _poll_sec(self.root, "slack", cfg.chat_poll_minutes * 60)):
            def slack_poll(config, client, state):
                if not config.chat_watch_enabled or config.intake_mode == "manual" or not membership.source_on(self.root, config, "slack"):
                    return "off"
                out = slack.poll(config, self.root, state, datetime.now(TZ))
                if isinstance(out, dict) and out.get("candidates"):
                    self.wake_worker(config)  # don't wait for the periodic kick; the worker decides if it's time
                return out
            jobs.append(("slack", slack_poll))
        if run["on"] and auto and self.every("jira", 600):  # Jira Cloud limits are per user and generous; no Feishu needed
            from .sources import jira as jira_source
            if jira_source.connected(cfg):
                def jira_sync(config, client, state):
                    from .sources import jira
                    if config.intake_mode == "manual" or not membership.source_on(self.root, config, "jira"):
                        return "off"
                    if not membership.intake_open(self.root):
                        return "quota_full"   # 本月自动收进已满：Jira 里的事先不动，升级后下一轮自然补上
                    from .engines import judge_jira_reply, translate_jira
                    return jira.sync(config, client, state, datetime.now(TZ), translate=translate_jira, judge=judge_jira_reply)
                jobs.append(("jira", jira_sync))
        if run["on"] and auto and cfg.feishu_tasks_enabled and not no_source and self.every("tasks", 3600 if lark else 900):   # Lark: hourly
            def tasks(config, client, state):
                from .sources import feishu_tasks
                on = (config.feishu_tasks_enabled and config.intake_mode != "manual" and membership.source_on(self.root, config, "feishu")
                      and membership.intake_open(self.root))
                return feishu_tasks.sync(config, client, state, datetime.now(TZ)) if on else "off"
            jobs.append(("tasks", tasks))
        if chats_on and self.every("worker", 600):   # after hours the AI is not woken (「urgent」: only for chats)
            self.wake_worker(cfg)
        elif chats_on and self.every("queue_wake", 60):
            if self.pending_worker_wake(items=run["on"], chats=auto):
                self.wake_worker(cfg)
        if self.every("schedule", 60):
            self.fixed_times()
        if self.every("memory", 600):
            try:  # 在等的事: a date passed with nothing happening is said once (local only, no model)
                from . import reminders
                reminders.migrate_meetings(self.root)
                told = reminders.due_check(self.root)
                if told:
                    log("reminders", "due", told)
            except Exception as exc:
                log("memory failed", type(exc).__name__, str(exc)[:200])
        if self.every("wake", 120):
            def wake():   # its own thread: checking for items takes the project lock and may take a while
                try:
                    from . import wakeup
                    if not 8 <= datetime.now(TZ).hour < 23 and not wakeup.chosen(self.root):
                        return
                    from . import worktime
                    if not worktime.running(self.root):   # after hours: the AI in another app is not called either
                        return
                    done = wakeup.watch(self.root, load(self.path))
                    if done:
                        log("wake", done)
                except Exception as exc:
                    log("wake failed", type(exc).__name__, str(exc)[:200])
            threading.Thread(target=wake, daemon=True, name="xinxiang-wake").start()
        if self.every("approvals", 5):
            self.push_approvals(cfg, no_feishu)   # card taps arrive only where the Feishu events run
        if self.every("expected", 600):
            try:
                from . import versions
                versions.expire_expected(self.root)
            except Exception as exc:
                log("expected failed", type(exc).__name__, str(exc)[:200])
        if self.every("keydates", 600):
            try:  # 客户要记住的日子: told the set number of days before (local only; once per date and lead)
                from . import keydates
                told = keydates.remind(self.root, datetime.now(TZ))
                if told:
                    log("keydates", "told", told)
            except Exception as exc:
                log("keydates failed", type(exc).__name__, str(exc)[:200])
        for name, job in jobs:
            try:
                result = self.locked(job)
                if name != "minute":
                    self._job_ok(name)
                if name != "minute" or any(v for v in (result or {}).values()):
                    log("timer", name, "→", json.dumps(result, ensure_ascii=False, default=str)[:200])
            except MatrixBusy:
                self.last[name] = 0  # try again on the next loop
            except Exception as exc:
                self.trouble(name, f"{type(exc).__name__} {str(exc)[:300]}")
        if forced:   # what was just read goes to the AI now (WeChat, 企业微信, 钉钉, mail wake it when they are done)
            self.wake_worker(cfg, force=True)

    def run(self):
        if not self.only_copy():
            log("another 小清 background program is already running for", self.root, "· this copy stops")
            return
        from . import spaces
        spaces.restartable = True   # signing in with another account restarts this program into that account's space
        config = load(self.path)
        from . import toolbox
        toolbox.activate()   # the command-line tools 超级清单 installed itself (and their node) are found by everything it runs
        from .itemstore import reads_feishu
        self._consumers_started=False;self._consumers=[]
        stop = threading.Event()
        from . import mcp_link

        def pause_sources():
            from . import engines, xiaobo_chat
            xiaobo_chat.pause_space(self.root)
            engines.stop_active_runs()
            for consumer in tuple(self._consumers):
                consumer.stop()
            self._consumers.clear()
            self._consumers_started = False
            mcp_link.disconnect()

        def shutdown_space():
            stop.set()
            pause_sources()

        spaces.pause_sources = pause_sources
        spaces.before_restart = shutdown_space
        from .app import start_background
        served = start_background(self.root, config)
        threading.Thread(target=backup_loop, args=(self.root, self.path), daemon=True, name="xinxiang-backup").start()
        from . import autofix   # 异常: what keeps failing is mended first (the program's way, or by an AI)
        threading.Thread(target=autofix.loop, args=(self.root, self.path, served, stop), daemon=True, name="xinxiang-autofix").start()
        threading.Thread(target=wechat_loop, args=(self.root, self.path, self.wake_worker), daemon=True, name="xinxiang-wechat").start()
        threading.Thread(target=outside_loop, args=(self.root, self.path, self.wake_worker), daemon=True, name="xinxiang-outside").start()
        threading.Thread(target=context_loop, args=(self.root, self.path), daemon=True, name="xinxiang-context").start()
        threading.Thread(target=hymem_loop, args=(self.root, self.path), daemon=True, name="xinxiang-hymem").start()
        threading.Thread(target=cloud_loop, args=(self.root, stop), daemon=True, name="xinxiang-cloud").start()
        threading.Thread(target=mcp_link.loop, args=(self.root, stop), daemon=True, name="xinxiang-mcp").start()
        from .approval_push import slack_loop
        threading.Thread(target=slack_loop, args=(self.root, self.path, log, lambda p: self.inbox.put(("slack.item", p)),
                                                     lambda e: self.inbox.put(("slack.text", e))), daemon=True, name="xinxiang-slack-approval").start()
        from . import redact
        redact.set_root(self.root)   # technical detail goes to logs/debug.log
        log("listener started", self.root, "· 小清", f"http://127.0.0.1:{config.app_port}/" if served else "(port busy, served elsewhere)")
        while not stop.is_set():
            if account_allowed(self.root) and not self._consumers_started:
                for key, identity in EVENTS if reads_feishu(load(self.path)) else []:   # Feishu read as a source counts too
                    consumer=Consumer(key, identity, self.inbox, self.status, config.lark_binary);consumer.start();self._consumers.append(consumer)
                self._consumers_started=True
            if not account_allowed(self.root) and self._consumers_started:
                for consumer in self._consumers:consumer.stop()
                self._consumers=[];self._consumers_started=False
            try:
                key, event = self.inbox.get(timeout=5)
                self.dispatch(key, event)
            except queuelib.Empty:
                pass
            due = [r for r in self.retry if r[0] <= time.time()]
            self.retry = [r for r in self.retry if r[0] > time.time()]
            for _, key, event in due:
                self.dispatch(key, event)
            self.timers()
            if self.every("heartbeat", 60):
                try:
                    self.heartbeat()
                except Exception as exc:
                    log("heartbeat failed", type(exc).__name__)


def main(argv=None):
    p = argparse.ArgumentParser(description="实时监听飞书事件（纯代码，不调用模型）")
    p.add_argument("--config", type=Path, default=Path("config.yaml"))
    p.add_argument("--status", action="store_true")
    args = p.parse_args(argv)
    from . import spaces
    if not args.status:
        spaces.migrate(spaces.base_of(args.config.resolve().parent))   # once: an older one-owner folder becomes spaces
    path = spaces.resolve_config(args.config)   # the space of the account signed in on this computer
    if args.status:
        state = State(path.parent / "state/state.db")
        try:
            print(js({"heartbeat": state.get("listen:heartbeat"), "events": state.get("listen:status")}))
        finally:
            state.close()
        return 0
    if sys.stdout is None:  # started without a console (pythonw on Windows): log to a file
        (path.parent / "logs").mkdir(parents=True, exist_ok=True)
        sys.stdout = sys.stderr = open(path.parent / "logs/listen.log", "a", buffering=1, encoding="utf-8")
    if not path.exists() and path.parent != spaces.base_of(path.parent):
        spaces._new_space(spaces.base_of(path.parent), path.parent)
    os.chdir(path.parent)   # what is opened by a relative path is this account's
    Listener(path).run()


if __name__ == "__main__":
    raise SystemExit(main())
