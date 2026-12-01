"""The AI employee: up to ten concurrent jobs, one conversation per item, results come back by themselves.

    python -m agent_matrix.worker run        # work until nothing is left (started by the listener)
    python -m agent_matrix.worker kick       # start `run` in the background unless it is already running
    python -m agent_matrix.worker status     # what it is doing right now (JSON, for the panel)

Each available lane picks new items, meetings, chat batches and AI work through the shared driver protocol.
Each AI item gets its own folder under state/work/<record_id>/ and its own GPT conversation (codex
exec); later feedback from the owner resumes the same conversation instead of starting over.

The model only reads (Feishu, read-only) and writes files in its folder: 交付.md and 结果.json.
Code does everything else: claim, background pack, checks, creating the Feishu document, writing the
table, and sending the card. Nothing here holds the project lock while the model is thinking.
"""
import argparse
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

from . import activity
from .models import MatrixBusy, MatrixError
from .workenv import (now, status_path, read_status, _STATUS_LOCK, write_status, _alive, is_running, _version_key, codex_binary, owner_codex_home, worker_codex_home, _env, work_base, scratch, provider_overrides, project, _cli, _check, claude_binary, kick)  # noqa: F401
from .engines import (CodexRun, MCP_CACHE_SECONDS, MCP_DENY, mcp_servers, ClaudeRun, ENGINES, engine, item_engine, test_engine)  # noqa: F401
from .itemwork import (_plain, _section_names, check_result, workdir_for, record_copy, _changes, _remember, first_prompt, resume_prompt, TRIAGE_LABEL, _pending_new, pick_next, Item)  # noqa: F401
from .state import State, exclusive_lock
from .timeutil import TZ

MAX_FIX_ROUNDS = 2
ITEM_FIX_ROUNDS = 3   # an item gets one more: one of its rounds may be the review (specs.review_request)
IDLE_POLL_SECONDS = 15  # a free lane looks for new work this often while other lanes are busy


# ---- small helpers ------------------------------------------------------------------------------------





































# ---- running the model ----------------------------------------------------------------------------------





# Whatever MCP is loaded, the AI only reads: it never sends, publishes, merges, deletes or edits shared workspaces
# (Notion pages, comments, calendars…) on its own. Deliverables go in its own folder, as before.












# ---- checking what came back ----------------------------------------------------------------------------







# ---- one AI item ---------------------------------------------------------------------------------------















# ---- new items: the AI decides whether it can do them (owner's switch in 小清) -----------------------------





# ---- the queue ------------------------------------------------------------------------------------------



def _tick(root, config, job, item, seen):
    """Mirror step.txt to the panel and to the job (and, once a minute, to the table's 进度); answer the AI's mail lookups."""
    from . import mailtool
    mailtool.serve(root, config, mailtool.relay_dir(item.workdir))
    try:
        text = (item.workdir / "step.txt").read_text(encoding="utf-8").strip().splitlines()[0][:15]
    except (OSError, IndexError):
        return
    if text != seen.get("step"):
        seen["step"] = text
        from . import drive
        drive.step(root, config, job["id"], text)
        item.show("在做", text)


def _memories_used(root, workdir):
    """The memories the AI says it used (结果.json "used"), counted once per run: what is never used drops to the index."""
    import json
    from . import briefing
    try:
        result = json.loads((Path(workdir) / "结果.json").read_text(encoding="utf-8"))
        manifest = json.loads((Path(workdir) / briefing.MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if manifest.get("counted"):
        return []
    hit = briefing.used(root, workdir, result)
    (Path(workdir) / briefing.MANIFEST).write_text(json.dumps({**manifest, "counted": True, "used": hit}, ensure_ascii=False, indent=1),
                                                    encoding="utf-8")
    return hit


ITEM_DIR_ENV = "XINXIANG_ITEM_DIR"   # the item's own folder (its brief, result, deliverable), for an AI running elsewhere


def folder_changes(root, rid, folder, before, start=None):
    """After a run in the owner's folder: the files it added, changed or removed there, said on the item (once per
    change), as the owner would see them had they run it themselves. The AI may change them; the owner looks. In a git
    folder (start: ownerdir.git_state before the run) the notice carries 撤销这一轮的改动."""
    from . import ownerdir, thread
    after = ownerdir.snapshot(folder) if folder and before else {}
    touched = ownerdir.changed(before, folder, after, limit=10 ** 6)
    if touched:
        round_id = ownerdir.keep_round(root, rid, folder, before, after, start, touched)
        thread.add(root, rid, "system", "say", f"这一轮在项目文件夹（{folder}）里改了这些文件："
                   + "、".join(touched[:12]) + (f"等 {len(touched)} 个" if len(touched) > 12 else ""),
                   url=f"{ownerdir.UNDO}{rid}:{round_id}" if round_id else None,
                   dedupe="ownerdir:" + "|".join(touched)[:200])
    return touched


def run_item_job(root, config, job):
    """The built-in driver on one item: resume its own GPT conversation when it has one."""
    from . import drive
    item = drive._item(root, config, job)
    write_status(root, kind="item", record_id=item.rid, n=job.get("n"), title=(job.get("title") or "")[:26],
                 stage="找背景", step="读任务单和背景", item_started=now().isoformat(timespec="seconds"),
                 stage_at=now().isoformat(timespec="seconds"))
    from . import taskmodels
    try:
        Run, config = taskmodels.resolve(root, config, "execute", item_engine(root, item.rid), item.rid)
    except ValueError as exc:
        raise MatrixError(str(exc)) from exc
    if isinstance(getattr(Run, "PROFILE_ID", None), str) and Run.PROFILE_ID:
        from . import aistatus
        down = aistatus.down(root, "api:" + Run.PROFILE_ID)
        if down:
            raise MatrixError(down["text"])
    from . import approvals
    mode = approvals.mode(root)
    if mode != "off" and Run is not ClaudeRun:
        # codex exec cannot stop mid-turn to ask, so in 开发模式 GPT does not touch items at all
        return item.defer("开发模式开着：只有Claude 能每步等你批准。到「设置 → AI 执行」把做事换成Claude，或关掉开发模式", 0)
    guard = {"root": Path(root), "mode": mode, "record_id": item.rid} if mode != "off" else None
    thread_file, timed = item.workdir / Run.THREAD_FILE, item.workdir / ".timed_out"
    thread = thread_file.read_text().strip() if thread_file.is_file() else None
    from .engines import run_info
    from .jobstore import record_run, actor
    profile = getattr(Run, "PROFILE_ID", None)
    if isinstance(profile, str) and profile:
        from .api_profiles import profile_config
        from .engines import ApiRun
        config, Run = profile_config(config, profile), ApiRun
    info = run_info(Run, config)
    if info["engine"]:
        import json
        route = json.dumps([info["engine"], info["account"], info["model"]])
        marker = item.workdir / ".task-model"
        if not marker.is_file() or marker.read_text() != route:
            thread = None
            thread_file.unlink(missing_ok=True)
            marker.write_text(route)
    record_run(root, job, info)
    label = actor(job, info) if info["engine"] else "执行 AI"
    item.run_label = label
    if info["engine"]:
        from .prework import add_note
        add_note(root, item.rid, f"{label} 开始处理")
    prompt, seen, result = (job["builtin_prompt"] if thread else job["instructions"]), {}, {}
    stop = lambda: drive.get(root, job["id"])["status"] != "open"
    from .sessions import bind, ENGINES
    session_engine = ENGINES.get(info["engine"])
    def remember(event):
        nonlocal label
        from .engines import reported_model
        from .modelnames import display
        actual = reported_model(event)
        if actual and actual != info["model"]:
            info.update(model=actual, label=display(actual))
            record_run(root, job, info)
            label = item.run_label = actor(job, info)
        kind = event.get("type")
        if kind == "thread.started":
            sid = event.get("thread_id")
        elif kind == "init" or (kind == "system" and event.get("subtype") == "init"):
            sid = event.get("session_id")
        else:
            return
        if sid and session_engine:
            bind(root, job["id"], sid, engine=session_engine)
    if thread and session_engine:   # going on in the item's own conversation: known before the first word, not guessed after
        bind(root, job["id"], thread, engine=session_engine)

    from . import mailtool, ownerdir
    relay = mailtool.relay_dir(item.workdir)
    folder = ownerdir.work_folder(root, item.rid)   # the owner's own folder for this work, as they would open it
    before, start = ownerdir.snapshot(folder), ownerdir.git_state(folder)

    def relayed(r):   # the AI's 「xinxiang mail …」 goes through its own folder: it cannot reach the mailbox from its sandbox
        r.usage_context={"root":str(root),"feature":"事项执行","task":job.get("n") or job.get("id")}
        r.extra_env = {mailtool.RELAY_ENV: str(relay), "XINXIANG_DRIVER": label, ITEM_DIR_ENV: str(item.workdir)}
        r.cwd, r.native = folder, True   # in their folder with their own setup; the item's files in item.workdir
        return r

    for _ in range(ITEM_FIX_ROUNDS + 1):
        run = relayed(Run(config, item.workdir, thread=thread, guard=guard)).run(prompt, on_event=remember, on_tick=lambda: _tick(root, config, job, item, seen), should_stop=stop)
        folder_changes(root, item.rid, folder, before, start)
        before, start = ownerdir.snapshot(folder), ownerdir.git_state(folder)
        _memories_used(root, item.workdir)
        if not run.stopped and not stop() and thread and not run.messages and not run.timed_out and run.returncode:
            # the old conversation cannot be resumed: start a new one, the history comes with the instructions
            thread_file.unlink(missing_ok=True)
            thread = None
            run = relayed(Run(config, item.workdir, guard=guard)).run(job["instructions"], on_event=remember, on_tick=lambda: _tick(root, config, job, item, seen), should_stop=stop)
        if run.stopped or stop():
            item.release()
            from .prework import add_note
            add_note(root, item.rid, f"本轮已停止，{Run.NAME}停下了")
            return {"status": "cancelled"}
        _check_ai(root, Run, run)
        thread = run.thread or thread
        if thread:
            bind(root, job["id"], thread, engine=session_engine)
        item.mirror_reply(session_engine if thread else None)   # its words stay in its own conversation, when it keeps one
        if run.timed_out or not thread:
            if run.timed_out:
                timed.write_text(now().isoformat())
            reason = (f"执行模型在 {config.worker_timeout_minutes} 分钟内未完成，本轮超时" if run.timed_out
                      else f"{Run.NAME}没有回应：{_why(Run, run)}")
            return item.defer(reason, 0, retry_minutes=2)
        timed.unlink(missing_ok=True)
        item.show("自检", "程序检查交付")
        result = drive.submit(root, config, job["id"])
        if result.get("status") != "fix":
            return result
        prompt = f"程序检查没通过：{result['problem']}\n改好 交付.md / 结果.json 再结束。"
    return result


def _diag(Run, run):
    from .engines import diagnose, engine_name
    error = getattr(run, "error", "")
    return diagnose(engine_name(Run), getattr(run, "tail", None) or ([error] if error else []), getattr(run, "timed_out", False), "")


def _why(Run, run):
    """Why the AI gave nothing, in plain words (額度用完、没登录、超时 …), not 「状态码 1」."""
    return _diag(Run, run)["text"]


def _check_ai(root, Run, run):
    """After a run: an answer clears what was kept about this AI; a limit used up, a sign-in expired or a wrong key is
    kept and stops this round (aistatus.Down), so nothing more is sent to it until it is over."""
    from . import aistatus
    from .engines import engine_name
    name = engine_name(Run)
    profile = getattr(Run, "PROFILE_ID", "")
    profile = profile if isinstance(profile, str) else ""
    if profile:
        name = "api:" + profile
    elif hasattr(getattr(run, "config", None), "task_account"):
        from .taskmodels import status_key
        account = run.config.task_account
        if isinstance(account, str):
            name = status_key(name, account)
    if name == "api" and getattr(getattr(run, "config", None), "worker_api_profile", ""):
        name = "api:" + run.config.worker_api_profile
    error, messages = getattr(run, "error", ""), getattr(run, "messages", 0)
    if not (getattr(run, "returncode", 0) or getattr(run, "timed_out", False) or (error and not messages)):   # Codex says 「Reconnecting…」 and goes on
        aistatus.clear(root, name)
        return
    entry = aistatus.mark(root, name, _diag(Run, run))
    if entry:
        if profile or ":" in name:
            raise MatrixError(entry["text"])  # one supplier's credentials must not stop the other suppliers
        raise aistatus.Down(entry["text"])


def run_job(root, config, job):
    """The built-in driver on any job; extraction and triage run once, plus one round of fixes."""
    from . import drive
    if job["kind"] == "item":
        return run_item_job(root, config, job)
    write_status(root, kind=job["kind"], stage=job.get("title") or job["kind"], step="", n=None, title=(job.get("title") or "")[:26],
                 stage_at=now().isoformat(timespec="seconds"))
    folder = Path(job["folder"])
    Run = engine(root, "sort")
    from .usage import attach
    feature = job["kind"]
    if feature == "plan":
        from . import taskmodels
        try:
            Run, config = taskmodels.resolve(root, config, "plan", Run)
        except ValueError as exc:
            raise MatrixError("规划模型暂不可用，请在设置中重新选择。") from exc
        feature = "事项规划"
    task = job.get("n") or job["id"]
    from .engines import run_info
    from .jobstore import record_run
    runner = Run(config, folder, effort=config.extract_effort, timeout_minutes=15)
    info = run_info(Run, getattr(runner, "config", config), config.extract_effort)
    record_run(root, job, info)
    rid = (job.get("ref") or {}).get("record_id") if job["kind"] == "plan" else None
    if rid:   # planning looks around the owner's own folder with their own setup, as the work after it will
        from . import ownerdir
        runner.cwd, runner.native = ownerdir.work_folder(root, rid), True
        runner.extra_env = {**getattr(runner, "extra_env", {}), ITEM_DIR_ENV: str(folder)}
        before, start = ownerdir.snapshot(runner.cwd), ownerdir.git_state(runner.cwd)
    run = attach(runner, root, feature, task=task).run(job["instructions"])
    if rid:
        folder_changes(root, rid, runner.cwd, before, start)
    if run.thread:
        from .sessions import ENGINES as AI_OF, bind
        bind(root, job["id"], run.thread, engine=AI_OF.get(info["engine"]))
    _check_ai(root, Run, run)
    if job["kind"] in {"chat", "meeting"}:
        drive._recover_review(folder, job)
    if job["kind"] == "chat" and run.returncode and not (folder / "review.json").is_file():
        return drive.fail(root, job, f"{_why(Run, run)}（没有提取出结果）")
    result = drive.submit(root, config, job["id"])
    if result.get("status") == "fix" and job["kind"] == "learn" and (run.returncode or run.timed_out):
        return drive.fail(root, job, _why(Run, run))
    if result.get("status") == "fix" and (run.thread or job["kind"] in {"learn", "chat", "meeting"}):
        prompt = f"程序检查没通过：{result['problem']}\n改好 {'、'.join(job.get('output') or [])} 再结束。"
        if job["kind"] in {"learn", "chat", "meeting"}:
            if not run.thread:
                prompt = job["instructions"] + "\n" + prompt
            prompt += "\n也可以直接在最终回复中返回完整 JSON。"
        review = folder / "review.json"
        extraction = job["kind"] in {"chat", "meeting"}
        rejected = review.stat().st_mtime_ns if extraction and review.is_file() else None
        if extraction:
            (folder / ".last.txt").unlink(missing_ok=True)
        attach(Run(config, folder, thread=run.thread, effort=config.extract_effort, timeout_minutes=10),root,feature,task=task).run(prompt)
        if extraction:
            drive._recover_review(folder, job, rejected_mtime=rejected)
        result = drive.submit(root, config, job["id"])
    if result.get("status") == "fix":
        return drive.fail(root, drive.get(root, job["id"]), result.get("problem") or "改了一轮还是没通过检查")
    return result


def run_loop(root, config, *, max_jobs=200):
    """The built-in driver (Codex): up to `worker_concurrency` jobs at the same time (default 10).

    Taking a job is serialised (so no job is taken twice); the work itself runs in parallel. A lane that
    finds nothing keeps looking while other lanes are busy, so new work never waits for the whole batch."""
    from . import activity, drive, thread as conversation
    root = Path(root)
    from .config import external_drivers_enabled as external_enabled
    if external_enabled() and not conversation.setting(root, "builtin_driver", True):
        return {"ok": True, "jobs": 0, "builtin": "off"}
    if os.name != "nt":
        signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(SystemExit(143)))
    name = engine(root).KEY
    os.environ["XINXIANG_DRIVER"] = name
    from . import aistatus
    from .engines import engine_name
    from . import worktime
    from . import tidytime
    run = worktime.state(root)
    evening = not run["on"] and drive._evening(root)   # the day's round of sorting (tidytime) runs after hours too
    if not run["on"] and not run.get("urgent") and not evening:   # outside the hours the owner chose: wait, quietly
        activity.beat(root, "AI 员工", run["text"])
        return {"ok": True, "jobs": 0, "paused": run["text"]}
    # after hours: 下班后只盯急事 — only the chat extraction (it runs for urgent lines only then); the day's round of sorting
    after = None if run["on"] else {*(("chat",) if run.get("urgent") else ()), *(tidytime.QUIET if evening else ())}
    used = {engine_name(engine(root)), engine_name(engine(root, "sort"))} - {""}
    used.update("api:" + pid for pid in (conversation.setting(root, "provider:for", {}) or {}).values()
                if pid in config.worker_api_profiles)
    from . import taskmodels
    for pick in [*(conversation.setting(root, "task_model:" + role, None) for role in taskmodels.ROLES),
                 *taskmodels.overrides(root).values()]:
        if pick:
            used.add(taskmodels.status_key(pick["engine"], pick["account"]))
    downs = [aistatus.down(root, n) for n in used]
    if used and all(downs):   # every AI it would use is out (limit used up …): wait for it, quietly; it goes on by itself
        activity.beat(root, "AI 员工", f"暂停：{downs[0]['text']}")
        return {"ok": True, "jobs": 0, "paused": downs[0]["text"]}
    width = max(1, min(20, int(getattr(config, "worker_concurrency", 10) or 1)))
    take, active, failed, counter, stop_all = threading.Lock(), {}, set(), {"n": 0}, threading.Event()

    def lane():
        while True:
            with take:
                if counter["n"] >= max_jobs or stop_all.is_set():
                    return
                try:
                    # items go to Cindy when the owner chose it (设置 → AI 执行); this driver then only sorts
                    kinds = drive.local_kinds(root)   # what was handed to Cindy is Cindy's
                    if after is not None:
                        kinds = [k for k in kinds if k in after]
                    job = drive.next_job(root, config, name, skip=set(failed), kinds=kinds, builtin=True) if kinds else None
                except (MatrixError, MatrixBusy, OSError) as exc:
                    activity.log(root, "error", f"{name}领活出错", detail=str(exc)[:300], status="failed")
                    job = None
                if job:
                    active[job["id"]], counter["n"] = job, counter["n"] + 1
                elif not active:
                    return  # nothing to do and nobody busy: done
            if not job:
                time.sleep(IDLE_POLL_SECONDS)  # others are still working; new work may arrive meanwhile
                continue
            try:
                activity.beat(root, "AI 员工", f"在做 {len(active)} 件")
                run_job(root, config, job)
            except aistatus.Down as exc:   # the AI cannot be used now: the work goes back, nothing more is sent to it
                stop_all.set()
                activity.beat(root, "AI 员工", f"暂停：{exc}")
                try:
                    drive.release(root, config, job["id"], reason=str(exc))
                except Exception as err:
                    activity.swallowed(root, "worker.run_loop", err)
            except (MatrixError, MatrixBusy, OSError) as exc:
                if job.get("ref", {}).get("record_id"):
                    with take:
                        failed.add(job["ref"]["record_id"])
                if job["kind"] != "learn":
                    activity.log(root, "error", f"{name}处理「{str(job.get('title'))[:16]}」出错", detail=str(exc)[:300], status="failed")
                try:
                    if job["kind"] in {"chat", "learn"}:
                        drive.fail(root, job, str(exc))
                    else:
                        drive.release(root, config, job["id"])
                except Exception as exc:
                    activity.swallowed(root, "worker.run_loop", exc)
            finally:
                with take:
                    active.pop(job["id"], None)

    with exclusive_lock(root / "state/worker", wait=0):
        from .procs import started
        write_status(root, running=True, pid=os.getpid(), process_stamp=started(os.getpid()), started_at=now().isoformat(timespec="seconds"), stage="开始",
                     step="", record_id=None, n=None, title="", lanes=width)
        lanes = [threading.Thread(target=lane, daemon=True, name=f"lane-{k}") for k in range(width)]
        try:
            for t in lanes:
                t.start()
            for t in lanes:
                while t.is_alive():
                    t.join(timeout=1)
        finally:
            stop_all.set()
            from .engines import stop_active_runs
            stop_active_runs()
            for job in list(active.values()):  # interrupted: give unfinished work back at once
                try:
                    drive.release(root, config, job["id"])
                except Exception as exc:
                    activity.swallowed(root, "worker.run_loop", exc)
            write_status(root, running=False, stage="空闲", step="", record_id=None, n=None, title="", queue=[])
            activity.beat(root, "AI 员工", "空闲")
    return {"ok": True, "jobs": counter["n"]}




def main(argv=None):
    from .config import load
    parser = argparse.ArgumentParser(description="AI 员工：最多并发十件，每件一个对话")
    parser.add_argument("command", choices=["run", "kick", "status"])
    parser.add_argument("--config", type=Path, default=Path("config.yaml"))
    args = parser.parse_args(argv)
    from .spaces import command_config
    path = command_config(parser, args.config)
    config = load(path)
    if args.command == "status":
        print(json.dumps({**read_status(path.parent), "alive": is_running(path.parent)}, ensure_ascii=False))
        return 0
    if args.command == "kick":
        print(json.dumps({"ok": True, "worker": kick(path.parent, config)}))
        return 0
    if not config.worker_enabled:
        print(json.dumps({"ok": True, "worker": "off"}))
        return 0
    try:
        print(json.dumps(run_loop(path.parent, config), ensure_ascii=False))
        return 0
    except MatrixBusy:
        print(json.dumps({"ok": True, "worker": "already_running"}))
        return 0
    except Exception as exc:  # the panel must see why the employee stopped
        from . import activity
        activity.log(path.parent, "error", "AI 员工停下了", detail=f"{type(exc).__name__}: {exc}"[:300], status="failed")
        write_status(path.parent, running=False, stage="出错", step=str(exc)[:40])
        raise


if __name__ == "__main__":
    raise SystemExit(main())
