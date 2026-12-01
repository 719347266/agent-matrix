"""和小清说话：本人问，小清带着手上的事回答；本人明确要它办的，它去办，办了什么写在回复下面；同一天接着聊。"""
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from agent_matrix import xiaobo, xiaobo_chat
from agent_matrix.engines import ClaudeRun
from agent_matrix.models import Config

ROWS = [{"record_id": "r118", "编号": 118, "标题": "人生模拟器开脑洞", "状态": "待验收", "执行方": "AI", "截止日": "2026-11-28"},
        {"record_id": "r52", "编号": 52, "标题": "发送新的招聘JD", "状态": "未开始", "执行方": "我"}]


class FakeRun:
    """Stands in for a local AI: says its words the way Claude streams them, and writes what it was asked to do."""
    THREAD_FILE = ".fake-session"
    seen = []
    say = "好。"
    actions = None
    old_reply = None   # a conversation begun the old way: 回复.json
    steps = ()
    hold = None        # a threading.Event: wait for it mid-turn (to look at the turn, or stop it)
    mail = None        # a lookup to make with 「xinxiang mail」 from inside the turn (the answer lands in mail_answer)
    mail_answer = None

    def __init__(self, config, folder, thread=None, timeout_minutes=None, **k):
        self.folder, self.thread, self.stopped, self.timed_out = Path(folder), thread, False, False

    @staticmethod
    def live(event):
        return ClaudeRun.live(event)

    def _event(self, line, on_event):
        if on_event:
            on_event(json.loads(line))

    def run(self, prompt, on_event=None, on_tick=None, should_stop=None):
        FakeRun.seen.append((self.thread, prompt))
        if FakeRun.mail is not None:   # what the sandboxed AI does: ask through the folder in its env, wait while the program ticks
            from agent_matrix import mailtool
            env = getattr(self, "extra_env", {})
            got = {}
            t = threading.Thread(target=lambda: got.update(mailtool.ask(env[mailtool.RELAY_ENV], *FakeRun.mail, wait=5)))
            t.start()
            while t.is_alive():
                on_tick()
                time.sleep(0.05)
            FakeRun.mail_answer = got
        (self.folder / self.THREAD_FILE).write_text("session-1", encoding="utf-8")
        send = lambda e: self._event(json.dumps(e, ensure_ascii=False), on_event)
        for name, args in FakeRun.steps:
            send({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": name, "input": args}]}})
        if FakeRun.actions is not None:
            (self.folder / "动作.json").write_text(json.dumps(FakeRun.actions, ensure_ascii=False), encoding="utf-8")
        if FakeRun.old_reply is not None:
            (self.folder / "回复.json").write_text(json.dumps(FakeRun.old_reply, ensure_ascii=False), encoding="utf-8")
        half = len(FakeRun.say) // 2
        for piece in (FakeRun.say[:half], FakeRun.say[half:]):
            send({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": piece}}})
            if FakeRun.hold is not None:
                for _ in range(100):
                    if FakeRun.hold.is_set() or (should_stop and should_stop()):
                        break
                    time.sleep(0.02)
                if should_stop and should_stop():
                    self.stopped = True
                    return self
        send({"type": "assistant", "message": {"content": [{"type": "text", "text": FakeRun.say}]}})
        (self.folder / ".last.txt").write_text(FakeRun.say, encoding="utf-8")
        return self


def wait(cond, rounds=100):
    for _ in range(rounds):
        if cond():
            return True
        time.sleep(0.03)
    return False


class ChatTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for p in (patch("agent_matrix.snapshot._snapshot", lambda root: {"rows": ROWS}),
                  patch("agent_matrix.workenv.scratch", lambda root, *parts: self._dir(*parts))):
            p.start()
            self.addCleanup(p.stop)
        FakeRun.seen, FakeRun.say, FakeRun.actions, FakeRun.old_reply, FakeRun.steps, FakeRun.hold = [], "好。", None, None, (), None

    def _dir(self, *parts):
        d = self.root / "scratch" / Path(*parts)
        d.mkdir(parents=True, exist_ok=True)
        return d

    def test_several_conversations_each_with_its_own_words_and_thread(self):
        xiaobo_chat.ask(self.root, Config(), "早上那件", run=FakeRun)
        self.assertTrue(wait(lambda: len(xiaobo_chat.messages(self.root, cid="")) == 2))
        first_thread = (self.root / "scratch" / "xiaobo" / "对话" / FakeRun.THREAD_FILE).is_file()
        new = xiaobo_chat.new(self.root)
        self.assertTrue(xiaobo_chat.CID.match(new["id"]))
        self.assertEqual(xiaobo_chat.new(self.root)["id"], new["id"], "an empty new one is reused, not piled up")
        self.assertEqual(xiaobo_chat.messages(self.root), [], "the new one starts clean")
        xiaobo_chat.ask(self.root, Config(), "#118 开脑洞怎么样", run=FakeRun)
        self.assertTrue(wait(lambda: len(xiaobo_chat.messages(self.root)) == 2))
        self.assertTrue(first_thread)
        self.assertIsNone(FakeRun.seen[-1][0], "its own AI conversation, not the morning one")
        self.assertTrue((self.root / "scratch" / "xiaobo" / f"对话-{new['id']}" / FakeRun.THREAD_FILE).is_file())
        titles = [c["title"] for c in xiaobo_chat.conversations(self.root)]
        self.assertEqual(sorted(titles), sorted(["#118 开脑洞怎么样", "早上那件"]))
        xiaobo_chat.switch(self.root, "")
        self.assertEqual([m["text"] for m in xiaobo_chat.messages(self.root)][0], "早上那件")
        with self.assertRaises(ValueError):
            xiaobo_chat.switch(self.root, "../../etc")

    def test_thinking_is_shown_the_moment_a_message_is_sent(self):
        # the reply to `say` must already say 「思考中」, set before the answer thread runs — otherwise the spinner
        # flashes and vanishes and it looks like the message was not sent
        started = []

        class NoThread:
            def __init__(self, *a, **k):
                pass

            def start(self):
                started.append(True)   # do not actually answer: prove the status was set synchronously

        with patch("agent_matrix.xiaobo_chat.threading.Thread", NoThread):
            xiaobo_chat.ask(self.root, Config(), "写个长回答", run=FakeRun)
        self.assertTrue(started, "the answer thread was scheduled")
        self.assertTrue((xiaobo_chat.thinking(self.root, cid="") or {}).get("thinking"),
                        "thinking is on at once, so the say response does not clear the spinner")

    def test_each_conversation_picks_its_ai_and_model(self):
        from agent_matrix.engines import ClaudeRun as Claude
        cid = xiaobo_chat.new(self.root)["id"]
        with patch("agent_matrix.xiaobo_chat.available", lambda config, root=None: {"claude": {"name": "Claude", "default": "", "models": [["", "账号默认"], ["opus", "Opus"]]}}):
            with self.assertRaises(ValueError):
                xiaobo_chat.set_model(self.root, cid, "claude", "claude-made-up-9", config=Config())   # never answered here
            xiaobo_chat.set_model(self.root, cid, "claude", "opus", config=Config())
            Base, cfg = xiaobo_chat._run_for(self.root, Config(), cid)
            self.assertIs(Base, Claude)
            self.assertEqual(cfg.worker_claude_model, "opus")
            self.assertEqual(xiaobo_chat.model_label(self.root, Config(), cid)["label"], "Opus")
            xiaobo_chat.set_model(self.root, cid, "", "")
            self.assertEqual(xiaobo_chat._run_for(self.root, Config(), cid)[1].worker_claude_model, "", "back to what settings say")
        with self.assertRaises(ValueError):
            xiaobo_chat.set_model(self.root, cid, "made-up", "")

    def test_it_says_which_project_and_what_it_read_and_keeps_to_it(self):
        FakeRun.say = "按观己 App 来，看了它的档案。"
        FakeRun.actions = [{"type": "focus", "project": "观己 App", "sources": ["~/观己/AGENTS.md", "~/.claude/projects/x/memory/m.md"]}]
        msg = xiaobo_chat.answer(self.root, Config(), [{"id": "a", "text": "帮我想想 #118"}], run=FakeRun)
        self.assertEqual(msg["actions"][0], {"ok": True, "text": "按「观己 App」来，参考了 2 份资料", "focus": True})
        self.assertEqual(xiaobo_chat.meta(self.root)["project"], "观己 App")
        text = xiaobo_chat.context(self.root, [{"text": "接着说"}], xiaobo_chat.meta(self.root))
        self.assertIn("## 找背景的地方", text)
        self.assertIn("这段对话一直在说：「观己 App」", text)
        talk = (Path(xiaobo_chat.__file__).parent / "prompts" / "talk.md").read_text(encoding="utf-8")
        self.assertIn("捞背景", talk)
        self.assertIn("也不要写进回话", talk, "no 「memory：…」 line at the end of a reply")
        self.assertIn("自然叫昵称", talk)
        ctx_nick = xiaobo_chat.context(self.root, [{"text": "早"}], config=Config(owner_name="王明", owner_aliases=["老王", "明哥"]))
        self.assertIn("优先叫「老王」", ctx_nick)
        self.assertIn("平常同事常叫：老王、明哥，本名 王明", ctx_nick)

    def test_it_knows_which_item_is_meant(self):
        self.assertEqual(xiaobo_chat.mentioned(ROWS, [{"text": "#118 现在怎样了？52 也看看，预算 300 元"}]), [118, 52])
        self.assertEqual(xiaobo_chat.mentioned(ROWS, [{"text": "这件呢", "n": 118}]), [118], "asked from the item's own page")
        text = xiaobo_chat.context(self.root, [{"text": "#118 怎样了"}])
        for part in ("本人主要做", "## 等本人的", "#118 人生模拟器开脑洞 · 待验收", "## #118 的详情"):
            self.assertIn(part, text)
        # the item's own conversation (the same one in 小清's list): words without a number are about that item
        about = xiaobo_chat.context(self.root, [{"text": "这个文档呢？"}], {"item": "rec118", "n": 118})
        self.assertIn("## 这段对话专门在说 #118", about)
        self.assertIn("## #118 的详情", about, "its plan and brief come along, without the owner naming it")

    def test_an_answer_does_what_the_owner_asked_and_says_so(self):
        sent = []
        FakeRun.say = "好，#118 只写玩法说明，我按这个重写计划。"
        FakeRun.actions = [{"type": "command", "text": "118 + 不做原型，只写玩法说明"}, {"type": "command", "text": "随便做点什么"}]
        FakeRun.steps = [("Read", {"file_path": "/x/计划/r118.json"})]
        msg = xiaobo_chat.answer(self.root, Config(), [{"id": "a", "text": "#118 先别做原型"}], submit=sent.append, run=FakeRun)
        self.assertEqual(msg["text"], FakeRun.say, "what it said last is the reply")
        self.assertEqual(msg["steps"], ["读 r118.json"], "what it did on the way is kept with the reply")
        self.assertEqual(msg["answers"], ["a"])
        self.assertEqual(sent, [{"kind": "cmd", "text": "118 + 不做原型，只写玩法说明"}])
        self.assertEqual([a["ok"] for a in msg["actions"]], [True, False], "a command without an item number is not run")
        self.assertIn("小清", FakeRun.seen[0][1], "the first turn carries who 小清 is and how to answer")
        self.assertIsNone(FakeRun.seen[0][0])
        FakeRun.actions = None
        xiaobo_chat.answer(self.root, Config(), [{"text": "那 52 呢"}], submit=sent.append, run=FakeRun)
        self.assertEqual(FakeRun.seen[1][0], "session-1", "the same day the conversation goes on")
        self.assertIn("本人刚说", FakeRun.seen[1][1])
        self.assertEqual(len(sent), 1, "an earlier turn's actions are not done again")

    def test_a_conversation_begun_the_old_way_still_answers(self):
        FakeRun.say, FakeRun.old_reply = "", {"say": "旧的回法。", "actions": [{"type": "command", "text": "52 不做"}]}
        sent = []
        msg = xiaobo_chat.answer(self.root, Config(), [{"text": "52 不做了"}], submit=sent.append, run=FakeRun)
        self.assertEqual(msg["text"], "旧的回法。")
        self.assertEqual(sent, [{"kind": "cmd", "text": "52 不做"}])

    def test_no_words_back_says_why(self):
        FakeRun.say = ""
        msg = xiaobo_chat.answer(self.root, Config(), [{"text": "在吗"}], run=FakeRun)
        self.assertTrue(msg["failed"])
        self.assertIn("这次没回上来", msg["text"])

    def test_a_plan_can_be_agreed_from_the_conversation(self):
        plan, _ = xiaobo.validate({"project": {"name": "人生模拟器", "kind": "项目", "sure": "高"}, "tier": "先给你看", "goal": "定玩法",
                                   "reader": "本人", "done_when": ["写清为什么做"], "steps": ["读资料"]})
        xiaobo.save(self.root, "r118", "v1", plan)
        with patch("agent_matrix.workenv.kick"):
            guarded = xiaobo_chat.apply(self.root, [{"type": "approve_plan", "n": 118}], said="交给 AI 做")
            self.assertFalse(guarded[0]["ok"])
            self.assertEqual(xiaobo.status(self.root, "r118", "v1"), "waiting")
            from agent_matrix.thread import set_setting
            set_setting(self.root, "task_execution_mode", "direct")
            done = xiaobo_chat.apply(self.root, [{"type": "approve_plan", "n": 118}, {"type": "approve_plan", "n": 52}])
        self.assertEqual([d["ok"] for d in done], [True, False])
        self.assertEqual(xiaobo.status(self.root, "r118", "v1"), "ok")

    def test_asking_runs_in_the_background_and_the_answer_arrives(self):
        FakeRun.say = "今天有 1 件等你：#118 待验收。"
        xiaobo_chat.ask(self.root, Config(), "今天有什么要我处理的？", run=FakeRun)
        self.assertTrue(wait(lambda: not xiaobo_chat.thinking(self.root) and any(m["from"] == "xiaobo" for m in xiaobo_chat.messages(self.root))))
        said = xiaobo_chat.messages(self.root)
        self.assertEqual([m["from"] for m in said], ["me", "xiaobo"])
        self.assertIn("#118 待验收", said[-1]["text"])
        self.assertEqual(xiaobo_chat.unanswered(self.root), [])
        with self.assertRaises(ValueError):
            xiaobo_chat.ask(self.root, Config(), "   ")

    def test_the_words_come_as_they_are_said_and_later_words_wait_their_turn(self):
        FakeRun.say, FakeRun.hold = "先说一半，再说完。", threading.Event()
        FakeRun.steps = [("Bash", {"command": "lark-cli docs +fetch abc"})]
        first = xiaobo_chat.ask(self.root, Config(), "#118 怎样了", run=FakeRun)
        self.assertTrue(wait(lambda: (xiaobo_chat.live(self.root) or {}).get("blocks")))
        turn = xiaobo_chat.live(self.root)
        self.assertEqual(turn["answers"], [first["id"]])
        self.assertEqual(turn["blocks"], [{"k": "step", "t": "执行一步操作"}, {"k": "text", "t": "先说一半"}])
        second = xiaobo_chat.ask(self.root, Config(), "52 呢", run=FakeRun)
        third = xiaobo_chat.ask(self.root, Config(), "算了这句不要", run=FakeRun)
        self.assertFalse(xiaobo_chat.withdraw(self.root, first["id"]), "the words being answered cannot be taken back")
        self.assertTrue(xiaobo_chat.withdraw(self.root, third["id"]))
        self.assertEqual([m["id"] for m in xiaobo_chat.unanswered(self.root)], [first["id"], second["id"]])
        FakeRun.hold.set()
        self.assertTrue(wait(lambda: not xiaobo_chat.thinking(self.root) and len(xiaobo_chat.messages(self.root)) == 4))
        said = xiaobo_chat.messages(self.root)
        self.assertEqual([m["from"] for m in said], ["me", "me", "xiaobo", "xiaobo"])
        self.assertEqual([m.get("answers") for m in said[2:]], [[first["id"]], [second["id"]]], "each turn answers its own words")
        self.assertIn("52 呢", FakeRun.seen[1][1])
        self.assertNotIn("算了这句不要", FakeRun.seen[1][1])

    def test_stopping_keeps_what_was_said_and_does_nothing_it_planned(self):
        FakeRun.say, FakeRun.hold = "我去把 52 标成不做", threading.Event()
        FakeRun.actions = [{"type": "command", "text": "52 不做"}]
        sent = []
        xiaobo_chat.ask(self.root, Config(), "52 怎么办", run=FakeRun, submit=sent.append)
        self.assertTrue(wait(lambda: (xiaobo_chat.live(self.root) or {}).get("blocks")))
        self.assertTrue(xiaobo_chat.stop(self.root))
        self.assertTrue(wait(lambda: not xiaobo_chat.thinking(self.root) and len(xiaobo_chat.messages(self.root)) == 2))
        reply = xiaobo_chat.messages(self.root)[-1]
        self.assertTrue(reply["stopped"])
        self.assertEqual(reply["text"], "我去把 5", "what it had said when stopped")
        self.assertEqual(sent, [], "stopped: what it wrote down to do is not done")
        self.assertFalse(xiaobo_chat.stop(self.root), "nothing left to stop")

    def test_files_the_owner_adds_go_with_the_words(self):
        pic = xiaobo_chat.save_file(self.root, "../截图 1.png", b"\x89PNG")
        self.assertTrue(pic["image"])
        self.assertEqual(Path(pic["path"]).parent.parent, (xiaobo.home(self.root) / "附件").resolve(), "kept under 小清's own 附件, the name made safe")
        outside = self.root / "secret.txt"
        outside.write_text("x")
        with self.assertRaises(ValueError):
            xiaobo_chat.save_file(self.root, "a.txt", b"")
        msg = xiaobo_chat.ask(self.root, Config(), "", files=[pic["path"], str(outside)], run=FakeRun)
        self.assertEqual([f["name"] for f in msg["files"]], ["截图 1.png"], "only files 小清 keeps itself; a picture alone is enough")
        self.assertTrue(wait(lambda: FakeRun.seen))
        self.assertIn(f"附图：截图 1.png　`{pic['path']}`", FakeRun.seen[0][1])
        self.assertTrue(wait(lambda: not xiaobo_chat.thinking(self.root)))

    def test_a_stop_holds_the_waiting_words_until_the_owner_goes_on(self):
        FakeRun.say, FakeRun.hold = "说到一半", threading.Event()
        xiaobo_chat.ask(self.root, Config(), "第一句", run=FakeRun)
        self.assertTrue(wait(lambda: (xiaobo_chat.live(self.root) or {}).get("blocks")))
        waiting = xiaobo_chat.ask(self.root, Config(), "第二句", run=FakeRun)
        self.assertTrue(xiaobo_chat.edit(self.root, waiting["id"], "第二句改过"))
        xiaobo_chat.stop(self.root)
        self.assertTrue(wait(lambda: not xiaobo_chat.thinking(self.root)))
        time.sleep(0.1)
        self.assertTrue(xiaobo_chat.paused(self.root))
        self.assertEqual(len(FakeRun.seen), 1, "held: not sent on its own")
        FakeRun.hold = None
        xiaobo_chat.resume(self.root, Config(), run=FakeRun)
        self.assertTrue(wait(lambda: len(FakeRun.seen) == 2 and not xiaobo_chat.thinking(self.root)))
        self.assertIn("第二句改过", FakeRun.seen[1][1])
        self.assertFalse(xiaobo_chat.paused(self.root))

    def test_item_chat_api_round_trip(self):
        from urllib.request import Request, urlopen
        from agent_matrix import app, thread

        server = app.make_server(self.root, 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        target = {"item": "rec118", "n": 118, "title": "验收页面"}
        def post(**body):
            req = Request(f"http://127.0.0.1:{server.server_port}/api/xiaobo",
                          data=json.dumps(body).encode(), headers={"X-Xinxiang-Token": server.token,
                                                                   "Content-Type": "application/json"})
            with urlopen(req, timeout=5) as response:
                return json.load(response)

        plan = {"tier": "先给你看", "goal": "检查入口", "steps": ["打开页面"], "done_when": ["看见计划"]}
        xiaobo.save(self.root, "rec118", "1", plan)
        thread.add(self.root, "rec118", "ai", "say", xiaobo.plan_said(plan, True), driver=xiaobo.NAME)
        thread.add(self.root, "rec118", "ai", "ask", "需要加附件吗？", driver="执行 AI")
        with patch.object(xiaobo_chat, "available", return_value={}), patch.object(xiaobo_chat, "model_label", return_value={}), patch.object(xiaobo_chat, "_start"):
            preview = post(op="messages", **target)
            self.assertIsNone(preview["cid"])
            self.assertEqual(preview["convs"], [])
            self.assertTrue(preview["messages"][0]["current_plan"])
            chosen = post(op="model", engine="plan", **target)
            self.assertEqual(chosen["convs"], [])
            first = post(op="say", text="在事项里发送", **target)
            cid = first["cid"]
            self.assertEqual(cid, chosen["cid"])
            self.assertEqual([c["title"] for c in first["convs"]], ["#118 验收页面"])
            self.assertEqual(post(op="switch", cid=cid)["messages"], first["messages"])
            post(op="say", cid=cid, text="在小清里继续")
            reopened = post(op="messages", **target)
            self.assertEqual(reopened["cid"], cid)
            self.assertEqual([m["text"] for m in reopened["messages"] if m["from"] == "me"], ["在事项里发送", "在小清里继续"])
            self.assertTrue(any(m.get("ask") for m in reopened["messages"]))

    def test_a_file_goes_up_and_only_the_page_with_the_key_sees_it(self):
        import http.client
        from urllib.parse import quote
        from agent_matrix import app
        server = app.make_server(self.root, 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        port = server.server_address[1]

        def call(method, path, body=b"", headers=None):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            conn.request(method, path, body, {"Host": f"127.0.0.1:{port}", **(headers or {})})
            r = conn.getresponse()
            return r.status, r.read()

        status, body = call("POST", "/api/xiaobo/file", b"\x89PNG-data",
                            {"X-Xinxiang-Token": server.token, "X-Name": quote("草图.png")})
        self.assertEqual(status, 200)
        saved = json.loads(body)["file"]
        self.assertEqual((saved["name"], saved["size"], saved["image"]), ("草图.png", 9, True))
        self.assertEqual(call("POST", "/api/xiaobo/file", b"x", {"X-Name": "a.txt"})[0], 403, "no key, no upload")
        status, data = call("GET", f"/api/xiaobo/file?p={quote(saved['path'])}&t={quote(server.token)}")
        self.assertEqual((status, data), (200, b"\x89PNG-data"))
        self.assertEqual(call("GET", f"/api/xiaobo/file?p={quote(saved['path'])}&t=wrong")[0], 403)
        secret = self.root / "config.yaml"
        secret.write_text("key: x")
        self.assertEqual(call("GET", f"/api/xiaobo/file?p={quote(str(secret))}&t={quote(server.token)}")[0], 404,
                         "only 小清's own 附件, nothing else on the computer")
        status, face = call("GET", "/xiaobo/thinking.svg")
        self.assertEqual(status, 200)
        self.assertNotIn(b"prefers-reduced-motion", face, "小清 moves even when the system asks for less motion")
        self.assertEqual(call("GET", "/xiaobo/idle.png")[0], 200)
        self.assertEqual(call("GET", "/xiaobo/../app.py")[0], 404)

    def test_its_own_notes_read_plainly(self):
        turn = {"blocks": []}
        xiaobo_chat.feed(turn, "step", "改 动作.json")
        self.assertEqual(turn["blocks"], [{"k": "step", "t": "记下要办的事"}])

    def test_older_replies_answer_everything_before_them(self):
        log = self.root / "state" / "xiaobo" / "对话.jsonl"
        xiaobo.home(self.root)
        log.write_text("\n".join(json.dumps(m, ensure_ascii=False) for m in [
            {"id": "1", "from": "me", "text": "a"}, {"id": "2", "from": "xiaobo", "text": "b"},
            {"id": "3", "from": "me", "text": "c"}, {"id": "4", "from": "me", "text": "d"},
            {"id": "5", "from": "xiaobo", "text": "e", "answers": ["3"]}]) + "\n", encoding="utf-8")
        self.assertEqual([m["id"] for m in xiaobo_chat.unanswered(self.root)], ["4"])



class ItemConversationTests(unittest.TestCase):
    """Each item has its own conversation with 小清 (its detail's 「进展」 tab), listed with the others."""

    def test_one_conversation_per_item_found_again(self):
        import tempfile
        from pathlib import Path
        from agent_matrix import xiaobo_chat
        root = Path(tempfile.mkdtemp())
        self.assertIsNone(xiaobo_chat.for_item(root, "rec156", create=False))
        self.assertEqual(xiaobo_chat.conversations(root), [])
        a = xiaobo_chat.for_item(root, "rec156", 156, "回复 陈总")
        self.assertEqual(xiaobo_chat.for_item(root, "rec156", 156, "改过的标题"), a)
        self.assertNotEqual(xiaobo_chat.for_item(root, "rec157", 157, "别的事"), a)
        self.assertNotEqual(xiaobo_chat.current(root), a, "opening an item does not switch the 小清 page")
        self.assertEqual(xiaobo_chat.meta(root, a)["title"], "#156 回复 陈总")
        self.assertEqual(xiaobo_chat.conversations(root), [], "an old empty chat or a model choice is hidden")
        xiaobo_chat._append(root, {"from": "me", "text": "看一下"}, a)
        self.assertEqual([c["id"] for c in xiaobo_chat.conversations(root)], [a])
        self.assertEqual(xiaobo_chat.for_item(root, "rec156", create=False), a)
        with self.assertRaises(ValueError):
            xiaobo_chat.for_item(root, "../x", 1, "")

if __name__ == "__main__":
    unittest.main()


class ModelCheckTests(unittest.TestCase):
    """Only models that answered on this computer are offered, under their real names."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_only_what_answers_is_kept_and_named_for_people(self):
        from agent_matrix import modelcheck
        answers = {"": "claude-opus-5-5", "opus": "claude-opus-5-5", "sonnet": "claude-sonnet-5-5", "haiku": None}
        fake = lambda root, config, name, model: ({"ok": True, "real": answers[model], "error": "", "seconds": 1} if answers.get(model)
                                                  else {"ok": False, "real": "", "error": "model not found", "seconds": 1})
        with patch("agent_matrix.modelcheck.probe", fake), patch("agent_matrix.modelcheck.candidates", lambda c, n: list(answers)):
            out = modelcheck.check(self.root, Config(), "claude")
        self.assertEqual([(m["value"], m["label"]) for m in out["models"]],
                         [("", "账号默认（Opus 5.5）"), ("opus", "Opus 5.5"), ("sonnet", "Sonnet 5.5")])
        self.assertEqual(out["failed"], {"haiku": "model not found"})
        with patch("agent_matrix.workenv.claude_binary", lambda c: "/x/claude"), patch("agent_matrix.workenv.codex_binary", lambda c: ""), \
                patch("agent_matrix.workenv.gemini_binary", lambda c: ""):
            menu = xiaobo_chat.available(Config(), self.root)
        # the chat's menu: each model by its name, no 「账号默认」 (it is one of them under another name); each with its levels
        self.assertEqual(menu["claude"]["models"], [["opus", "Opus 5.5"], ["sonnet", "Sonnet 5.5"]])
        self.assertEqual(menu["claude"]["efforts"]["opus"], ["low", "medium", "high", "xhigh", "max"])

    def test_codex_tries_what_the_owners_own_codex_uses(self):
        from agent_matrix import modelcheck
        home = self.root / "codex"
        home.mkdir()
        (home / "config.toml").write_text('model = "gpt-own"\n', encoding="utf-8")
        with patch("agent_matrix.workenv.owner_codex_home", lambda: home):
            names = modelcheck.candidates(Config(worker_model="gpt-set"), "codex")
        self.assertEqual(names[:2], ["gpt-set", "gpt-own"])
        self.assertNotIn("", names, "GPT needs a model name")

    def test_an_ai_where_nothing_answered_is_not_offered(self):
        from agent_matrix import modelcheck, thread
        thread.set_setting(self.root, "models:gemini", {"at": "11-27 18:00", "models": [], "failed": {"": "not signed in"}})
        with patch("agent_matrix.workenv.claude_binary", lambda c: ""), patch("agent_matrix.workenv.codex_binary", lambda c: ""), \
                patch("agent_matrix.workenv.gemini_binary", lambda c: "/x/gemini"):
            self.assertEqual(xiaobo_chat.available(Config(), self.root), {})
        self.assertEqual(modelcheck.label("codex", "gpt-5.5"), "GPT-5.5")   # the maker's name, not the id
        self.assertEqual(modelcheck.label("codex", "gpt-6.1-sol"), "GPT-6.1 Sol")


class ModelAndEffortTests(unittest.TestCase):
    """What the owner picks in a conversation is what it uses: the model and how hard it thinks."""

    def test_pick_is_kept_and_the_level_follows_what_the_model_offers(self):
        import tempfile
        from pathlib import Path
        from agent_matrix import xiaobo_chat
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "state").mkdir()
            xiaobo_chat.set_model(root, None, "claude", "opus", effort="max")
            self.assertEqual(xiaobo_chat.meta(root)["effort"], "max")
            xiaobo_chat.set_model(root, None, "codex", "gpt-5.5")   # GPT-5.5 has no 「max」: the usual level
            self.assertEqual(xiaobo_chat.meta(root)["effort"], "medium")
            xiaobo_chat.set_model(root, None, "codex", "gpt-5.5", effort="xhigh")
            self.assertEqual(xiaobo_chat.meta(root)["effort"], "xhigh")
            xiaobo_chat.set_model(root, None, "gemini", "")   # Gemini has no levels to choose
            self.assertEqual(xiaobo_chat.meta(root)["effort"], "")

    def test_a_new_conversation_starts_with_the_last_pick(self):
        import tempfile
        from pathlib import Path
        from agent_matrix import xiaobo_chat
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "state").mkdir()
            xiaobo_chat.set_model(root, None, "claude", "sonnet", effort="high")
            xiaobo_chat._append(root, {"from": "me", "text": "hi"})
            new = xiaobo_chat.new(root)
            self.assertEqual((new["engine"], new["model"], new["effort"]), ("claude", "sonnet", "high"))


class XiaoboMailTests(unittest.TestCase):
    """小清对话（总对话和每件事自己的那段）也能查邮件：在沙箱里写进对话文件夹，沙箱外代查，用完即删。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "state").mkdir()
        p = patch("agent_matrix.xiaobo_chat.context", lambda *a, **k: "（现在的情况）")
        p.start()
        self.addCleanup(p.stop)
        FakeRun.seen, FakeRun.say, FakeRun.actions, FakeRun.old_reply, FakeRun.steps = [], "查到了。", None, None, ()
        self.addCleanup(lambda: setattr(FakeRun, "mail", None))

    def test_both_conversations_look_up_mail_through_their_folder(self):
        import sys
        sys.path.insert(0, str(Path(__file__).parent))
        from test_mailtool import FakeImap, ME
        from agent_matrix import mailtool
        config = Config(mail_enabled=True, mail_accounts=[{"address": ME, "password": "fictional-app-code", "host": "imap.fiction.invalid"}])
        FakeRun.mail = ("search", {"query": "税率"})
        for cid in ("", xiaobo_chat.for_item(self.root, "r118", 118, "人生模拟器开脑洞")):
            FakeRun.mail_answer = None
            with patch("agent_matrix.sources.mail.connect", lambda account: FakeImap()):
                xiaobo_chat.answer(self.root, config, [{"id": "a", "text": "李四的报价邮件说了什么"}], run=FakeRun, cid=cid)
            self.assertTrue(FakeRun.mail_answer["ok"], FakeRun.mail_answer)
            self.assertEqual([m["subject"] for m in FakeRun.mail_answer["messages"]], ["Re: 报价单", "报价单"])
            self.assertNotIn("fictional-app-code", json.dumps(FakeRun.mail_answer, ensure_ascii=False))
            relay = mailtool.relay_dir(xiaobo_chat._folder(self.root, cid))
            self.assertEqual(list(relay.iterdir()), [], "used and gone")
        FakeRun.mail = ("search", {"query": "x"})
        xiaobo_chat.answer(self.root, Config(), [{"id": "b", "text": "查下邮件"}], run=FakeRun)
        self.assertFalse(FakeRun.mail_answer["ok"])
        self.assertTrue(FakeRun.mail_answer["error"].startswith("查不到邮件："), "no mailbox connected: one sentence")

    def test_the_conversation_is_told_to_use_this_command_for_mail(self):
        from agent_matrix.instance_command import command
        from agent_matrix import promptfile
        talk = promptfile.read(self.root, "talk.md")
        self.assertIn(command(self.root) + " mail search", talk)
        self.assertIn("不要用别的邮件", talk)


# These business-unit tests use a verified owner; authentication boundaries are tested in test_account_gate.py.
def setUpModule():
    from unittest.mock import patch
    global _auth_allowed, _auth_status
    _auth_allowed=patch("agent_matrix.account_gate.allowed",return_value=True)
    _auth_status=patch("agent_matrix.account_gate.status",return_value={"allowed":True,"state":"ready","user":"test-owner"})
    _auth_allowed.start();_auth_status.start()

def tearDownModule():
    _auth_allowed.stop();_auth_status.stop()


class ItemThreadWovenIn(unittest.TestCase):
    """An item's conversation shows what was said on the item itself (the working AI's question, the owner's answer)
    in time order; steps stay out, and the owner's answers there are not words for 小清 to answer."""

    def test_item_turn_steps_and_plan_versions_survive_reopening(self):
        from agent_matrix import jobstore, thread
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan = {"tier": "先给你看", "goal": "核对需求", "steps": ["甲" * 4200]}
            for v in (1, 2):
                saved = xiaobo.save(root, "r1", str(v), plan)
                thread.add(root, "r1", "ai", "say", xiaobo.plan_said(plan, True), driver=xiaobo.NAME,
                           dedupe=f"plan:{v}:{xiaobo.plan_revision(saved)}")
            xiaobo.approve(root, "r1")
            job = {"id": "work-1", "kind": "item", "ref": {"record_id": "r1"}, "driver": "本机 Claude",
                   "status": "open", "created": "2026-11-27T15:00:00+08:00"}
            for step in ("读资料", "读资料", "整理正文"):
                jobstore._save(root, job, reported_step=step)
            self.assertEqual(jobstore.get(root, job["id"])["ref"]["steps"], ["读资料", "整理正文"])
            with patch.object(jobstore, "now", return_value=jobstore.now().fromisoformat("2026-11-27T15:01:24+08:00")):
                jobstore._save(root, dict(job, status="done"))
            shown = xiaobo_chat.with_thread(root, [], rid="r1")
            turn, = [m for m in shown if m["kind"] == "item_run"]
            self.assertEqual((turn["seconds"], turn["steps"], turn["model"]), (84, ["读资料", "整理正文"], "本机 Claude"))
            versions = [m for m in shown if "plan_round" in m]
            self.assertEqual([m["plan_round"] for m in versions], [1, 2])
            self.assertFalse(versions[0].get("current_plan"))
            self.assertTrue(versions[1]["current_plan"])
            self.assertTrue(all("甲" * 4200 in m["text"] for m in versions))
            self.assertEqual(xiaobo_chat.with_thread(root, [], rid="different"), [])

    def test_woven_in_by_time(self):
        from agent_matrix import thread
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            cid = xiaobo_chat.for_item(root, "r118", 118, "人生模拟器")
            xiaobo_chat._append(root, {"from": "me", "text": "怎么样了", "at": "2026-11-30T15:00:00+08:00"}, cid=cid)
            thread.add(root, "r118", "ai", "step", "1/4 读资料", at="2026-11-30T15:01:00+08:00")
            thread.add(root, "r118", "ai", "ask", "能改测试店数据吗？", driver="本机 Claude", at="2026-11-30T15:02:00+08:00")
            thread.add(root, "r118", "me", "feedback", "可以，测完恢复", at="2026-11-30T15:03:00+08:00")
            shown = xiaobo_chat.with_thread(root, xiaobo_chat.messages(root, cid=cid), cid)
            self.assertEqual([m["text"] for m in shown], ["怎么样了", "等你答复：能改测试店数据吗？", "可以，测完恢复"])
            self.assertEqual(shown[1]["model"], "本机 Claude")
            self.assertEqual([m["text"] for m in xiaobo_chat.unanswered(root, cid)], ["怎么样了"])
            preview = xiaobo_chat.with_thread(root, [], rid="r118")
            self.assertEqual(preview, shown[1:])
            thread.add_deliverable(root, "r118", summary="四种情况都通过", url="http://x/doc/1", at="2026-11-30T15:04:00+08:00")
            thread.add(root, "r118", "ai", "deliver", "四种情况都通过", url="http://x/doc/1", driver="本机 Claude", at="2026-11-30T15:04:00+08:00")   # the AI's 「已交付 v1」 note
            shown = xiaobo_chat.with_thread(root, xiaobo_chat.messages(root, cid=cid), cid)
            dv = [m for m in shown if m.get("v")]
            self.assertEqual((dv[0]["text"], dv[0]["url"]), ("交付 v1：四种情况都通过", "http://x/doc/1"))
            self.assertEqual(shown[-1], dv[0], "a delivery sits in time order, with its link")
            self.assertEqual(xiaobo_chat.with_thread(root, [], rid="r118"), shown[1:], "the preview shows the delivery too")
            self.assertEqual(xiaobo_chat.with_thread(root, [], None), [])   # 小清's own conversation: nothing woven in
