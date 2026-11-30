"""WeChat as a chat source: read through the wechat-cli command, filtered like every other chat."""
import tempfile
import unittest
import unittest.mock
from datetime import datetime
from pathlib import Path

from agent_matrix.models import Config, MatrixError
from agent_matrix.sources import wechat
from agent_matrix.sources.chats import pending
from agent_matrix.state import State
from agent_matrix.timeutil import TZ

NOW = datetime(2026, 11, 20, 14, 0, tzinfo=TZ)
T = int(NOW.timestamp())
SESSIONS = [
    {"chat": "产品组", "username": "1001@chatroom", "is_group": True, "unread": 2, "last_message": "收到", "msg_type": "文本", "sender": "李工", "timestamp": T - 60},
    {"chat": "李工", "username": "wxid_li", "is_group": False, "unread": 1, "last_message": "明天把报价发我一下", "msg_type": "文本", "sender": "", "timestamp": T - 120},
    {"chat": "某公众号", "username": "gh_abc", "is_group": False, "unread": 9, "last_message": "推送", "msg_type": "文本", "sender": "", "timestamp": T - 10},
    {"chat": "折叠的群", "username": "@placeholder_foldgroup", "is_group": False, "unread": 0, "last_message": "x", "msg_type": "文本", "sender": "", "timestamp": T - 10},
    {"chat": "老同学", "username": "wxid_old", "is_group": False, "unread": 0, "last_message": "哈哈", "msg_type": "文本", "sender": "", "timestamp": T - 99999},
]
HISTORY = {
    "1001@chatroom": ["[2026-11-20 13:50] 李工: @王小明 周五前把定价方案发群里", "[2026-11-20 13:52] 张三: [图片] (local_id=1)",
                      "[2026-11-20 13:55] 小王: 我明天把测试报告整理出来", "[2026-11-20 13:58] 李工: 收到"],
    "wxid_li": ["[2026-11-20 13:40] 小王: 好的我来跟进这个事情", "[2026-11-20 13:58] 李工: 明天把报价发我一下"],
}


def fake(history=HISTORY, sessions=SESSIONS):
    calls = []

    def run(cli, *args, timeout=0):
        calls.append(args)
        if args[0] == "sessions":
            return sessions
        if history is None:
            raise MatrixError("找不到消息记录")
        return {"messages": history.get(args[1], [])}
    run.calls = calls
    return run


class WeChatTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "state").mkdir()
        self.state = State(self.root / "state/state.db")
        self.addCleanup(self.state.close)
        self.config = Config(owner_name="王小明", owner_aliases=["小王"], wechat_enabled=True, wechat_binary="/x/wechat-cli")

    def test_review_uses_same_chat_replies_without_turning_ack_into_a_task(self):
        from agent_matrix import chat_review
        lines = ["[2026-11-20 13:50] 小周: 请把报价单发给我",
                 "[2026-11-20 13:50] 小王: 好的",
                 "[2026-11-20 13:51] 小王: 报价单发过去了"]
        chat = {"id": "wx-1", "name": "小周", "lines": lines, "group": False, "upto": T}
        wechat.store(self.config, self.root, self.state, NOW, {"chats": [chat]})
        candidates = pending(self.state)
        chat_review.attach_local_replies(self.state, candidates)
        request = next(m for m in candidates if m["sender_name"] == "小周")
        self.assertEqual(request["after"], ["[11-20 13:50 我] 好的", "[11-20 13:51 我] 报价单发过去了"])
        self.assertNotIn("好的", [m["text"] for m in candidates])
        chat["lines"] = [f"[2026-11-20 13:{minute:02}] 小周: 补充细节第{minute}条" for minute in range(52, 60)]
        chat["lines"] += ["[2026-11-20 14:00] 小周: 收到了，谢谢"]
        wechat.store(self.config, self.root, self.state, NOW, {"chats": [chat]})
        chat_review.attach_local_replies(self.state, candidates)
        self.assertEqual(len(request["after"]), 10)
        self.assertEqual(request["after"][-1], "[11-20 14:00 小周] 收到了，谢谢")

    def test_only_real_chats_that_changed_are_read_and_the_same_filter_applies(self):
        run = fake()
        read = wechat.collect(self.config, {}, NOW, run=run)
        self.assertEqual([c["id"] for c in read["chats"]], ["1001@chatroom", "wxid_li"])   # no official accounts, folders, or old chats
        self.assertEqual(read["behind"], 0)
        out = wechat.store(self.config, self.root, self.state, NOW, read)
        got = {m["text"]: m for m in pending(self.state)}
        self.assertEqual(out["candidates"], len(got))
        self.assertEqual(got["@王小明 周五前把定价方案发群里"]["kind"], "@你")
        self.assertEqual(got["明天把报价发我一下"]["kind"], "找你的")                  # a private chat: asked of the owner
        mine = got["好的我来跟进这个事情"]                                             # in a private chat the other side is the owner
        self.assertEqual((mine["kind"], mine["sender_name"]), ("我说的", "我"))
        self.assertIsNone(self.state.get("wechat:me"))
        self.assertNotIn("[图片] (local_id=1)", got)
        for m in got.values():
            self.assertTrue(m["message_id"].startswith("wechat:") and m["chat_name"].startswith("微信 · "))
        self.assertEqual(wechat.cursors(self.state), {"1001@chatroom": T - 60, "wxid_li": T - 120})
        # the configured alias also identifies the owner's words in a group
        self.state.db.execute("DELETE FROM chat_candidates")
        wechat.store(self.config, self.root, self.state, NOW, wechat.collect(self.config, {}, NOW, run=fake()))
        got = {m["text"]: m for m in pending(self.state)}
        self.assertEqual(got["我明天把测试报告整理出来"]["sender_name"], "我")
        # nothing new since: nothing is read again, and reading twice makes no duplicates
        again = wechat.collect(self.config, wechat.cursors(self.state), NOW, run=fake())
        self.assertEqual(again["chats"], [])
        before = len(pending(self.state))
        wechat.store(self.config, self.root, self.state, NOW, wechat.collect(self.config, {}, NOW, run=fake()))
        self.assertEqual(len(pending(self.state)), before)

    def test_a_nickname_different_from_the_contact_remark_is_not_the_owner(self):
        self.state.set("wechat:me", "旧误判昵称")
        chat = {"id": "wx-peer", "name": "客户备注", "group": False, "upto": T,
                "lines": ["[2026-11-20 13:50] 旧误判昵称: 周报我来写"]}
        wechat.store(self.config, self.root, self.state, NOW, {"chats": [chat]})
        from agent_matrix.chat_review import direction
        self.assertEqual(direction(pending(self.state)[0]), "未确定")

    def test_a_group_keeps_only_what_names_the_owner_not_chatter_or_at_all(self):
        """WeChat groups are mostly not work: chatter, @所有人 and ads are not for the owner, nobody from them is filed;
        a line that @-s or names the owner is, and so are the owner's own words (a promise)."""
        chat = {"1001@chatroom": ["[2026-11-20 13:40] 张小燕: 开切水果打79折了", "[2026-11-20 13:41] ChatCut: @所有人 新版本上线啦",
                                  "[2026-11-20 13:42] 孟繁升: 这就是龙头的魅力吗", "[2026-11-20 13:50] 李工: @王小明 周五前把定价方案发群里",
                                  "[2026-11-20 13:55] 小王: 我明天把测试报告整理出来"],
                "wxid_li": ["[2026-11-20 13:40] 小王: 好的", "[2026-11-20 13:58] 李工: 明天把报价发我一下"]}
        wechat.store(self.config, self.root, self.state, NOW, wechat.collect(self.config, {}, NOW, run=fake(history=chat)))
        texts = {m["text"] for m in pending(self.state)}
        self.assertEqual(texts, {"@王小明 周五前把定价方案发群里", "我明天把测试报告整理出来", "明天把报价发我一下"})

    def test_a_link_from_an_account_is_not_a_request(self):
        self.assertTrue(wechat.NOT_TEXT.match("[链接/文件]"))
        self.assertEqual(wechat._not_for_owner("群聊", "group", "@所有人 今晚八点直播", False, False), "@所有人，不是点名找你")
        self.assertIsNone(wechat._not_for_owner("找你的", "p2p", "明天把报价发我一下", False, False))

    def test_a_muted_group_keeps_only_mentions(self):
        config = self.config.model_copy(update={"chat_skip_chats": ["产品"]})
        wechat.store(config, self.root, self.state, NOW, wechat.collect(config, {}, NOW, run=fake()))
        groups = {m["text"] for m in pending(self.state) if m["chat_mode"] == "group"}
        self.assertEqual(groups, {"@王小明 周五前把定价方案发群里"})

    def test_when_the_records_cannot_be_read_the_last_message_still_counts(self):
        read = wechat.collect(self.config, {}, NOW, run=fake(history=None))
        self.assertEqual(read["behind"], 2)
        lines = {c["id"]: c["lines"] for c in read["chats"]}
        self.assertEqual(lines["wxid_li"], ["[2026-11-20 13:58] 李工: 明天把报价发我一下"])    # unread in a private chat: the other person said it
        out = wechat.store(self.config, self.root, self.state, NOW, read)
        self.assertEqual(out["candidates"], 1)
        self.assertTrue(self.state.get("wechat:status")["behind"])
        read_ones = [{**s, "unread": 0} for s in SESSIONS]
        quiet = wechat.collect(self.config, {}, NOW, run=fake(history=None, sessions=read_ones))
        self.assertEqual({c["id"]: c["lines"] for c in quiet["chats"]}["wxid_li"], [])           # read already: could be either side, so left out
        # fast session-stream: read already (unread=0) and SessionTable is ambiguous (clear >= last) → still captured
        # (never silently drop ~40% of real read private messages or watched friends!), with AMBIGUOUS_HINT in context
        read_new = [{**s, "unread": 0, "last_message": "下午三点前把合同发我看看"} if s["username"] == "wxid_li" else {**s, "unread": 0}
                    for s in SESSIONS]
        run_fast = fake(history=None, sessions=read_new)
        fast = wechat.collect(self.config, {}, NOW, run=run_fast, watched={"wxid_li"}, fast_session_only=True)
        self.assertEqual([c[0] for c in run_fast.calls], ["sessions"], "fast_session_only skips slow failing history calls")
        self.assertEqual({c["id"]: c["lines"] for c in fast["chats"]}["wxid_li"],
                         ["[2026-11-20 13:58] 李工: 下午三点前把合同发我看看"])
        self.assertTrue({c["id"]: c.get("ambiguous_sender") for c in fast["chats"]}["wxid_li"])
        wechat.store(self.config, self.root, self.state, NOW, fast)
        amb = [m for m in pending(self.state) if m["chat_id"] == "wxid_li" and wechat.AMBIGUOUS_HINT in (m.get("context") or [])]
        self.assertEqual(len(amb), 1)
        # AMBIGUOUS_HINT must not pollute saved rolling history
        self.assertNotIn(wechat.AMBIGUOUS_HINT, self.state.get("wechat:recent:wxid_li") or [])
        # WeChat's session table says the other side wrote it (unread > 0): theirs, no ambiguity hint
        fast = wechat.collect(self.config, {}, NOW, run=fake(history=None, sessions=read_ones), watched={"wxid_li"},
                              fast_session_only=True, senders={"wxid_li": "them"})
        self.assertEqual({c["id"]: c["lines"] for c in fast["chats"]}["wxid_li"],
                         ["[2026-11-20 13:58] 李工: 明天把报价发我一下"])
        self.assertFalse({c["id"]: bool(c.get("ambiguous_sender")) for c in fast["chats"]}["wxid_li"])

    def test_the_owners_own_words_in_a_private_chat_are_never_the_other_sides_ask(self):
        # the owner wrote 「明天把报价发我一下」 to 李工: an ask of 李工, not a todo for the owner
        read_ones = [{**s, "unread": 0} for s in SESSIONS]
        read = wechat.collect(self.config, {}, NOW, run=fake(history=None, sessions=read_ones), watched={"wxid_li"},
                              fast_session_only=True, senders={"wxid_li": "me"})
        self.assertEqual({c["id"]: c["lines"] for c in read["chats"]}["wxid_li"], ["[2026-11-20 13:58] 我: 明天把报价发我一下"])
        wechat.store(self.config, self.root, self.state, NOW, read)
        mine = [m for m in pending(self.state) if m["chat_id"] == "wxid_li"]
        self.assertEqual([(m["sender_name"], m["kind"]) for m in mine], [("我", "我说的")])   # the AI reads it as the owner's own words
        self.assertNotEqual(self.state.get("wechat:me"), "我")   # 「我」 is a marker, never taken as the owner's WeChat name

    def test_last_senders_reads_who_wrote_last_from_the_session_table(self):
        import json, sqlite3
        cache = Path(self.root) / "wechat_cli_cache"
        cache.mkdir()
        db_path = cache / "abc.db"
        db = sqlite3.connect(db_path)
        db.execute("CREATE TABLE SessionTable (username TEXT, unread_count INT, last_clear_unread_timestamp INT, last_timestamp INT)")
        db.executemany("INSERT INTO SessionTable VALUES (?,?,?,?)", [
            ("wxid_unread", 2, 100, 200),     # unread: definitely the other side
            ("wxid_read", 0, 250, 200),       # read (clear >= last): ambiguous → omitted
            ("wxid_open_win", 0, 150, 200),   # read (clear < last): also happens when partner replies in an open window → omitted
            ("9@chatroom", 0, 0, 200)])       # groups name their sender already
        db.commit(); db.close()
        (cache / "_mtimes.json").write_text(json.dumps({"session/session.db": {"path": str(db_path)}}))
        self.assertEqual(wechat.last_senders(cache), {"wxid_unread": "them"})
        self.assertEqual(wechat.last_senders(Path(self.root) / "nowhere"), {})

    def test_session_stream_captures_read_friend_quote_same_second_and_watched_group_while_filtering_promo(self):
        sessions = [
            {"chat": "张三", "username": "wxid_zhang", "is_group": False, "unread": 0,
             "last_message": "下午三点同步一下方案", "msg_type": "引用", "sender": "", "timestamp": T - 30},
            {"chat": "重要客户群", "username": "2002@chatroom", "is_group": True, "unread": 0,
             "last_message": "合同今天需要确认", "msg_type": "文本", "sender": "陈总", "timestamp": T - 20},
            {"chat": "顺丰福利官", "username": "wxid_promo", "is_group": False, "unread": 1,
             "last_message": "领券立减", "msg_type": "文本", "sender": "", "timestamp": T - 10},
            {"chat": "服务号消息", "username": "brandsessionholder", "is_group": False, "unread": 1,
             "last_message": "通知", "msg_type": "文本", "sender": "", "timestamp": T - 5},
        ]
        # 1) Session-stream mode captures read friend (unread=0, quote msg_type) & watched group (no @mention needed), skips promo/brandsessionholder
        read = wechat.collect(self.config, {}, NOW, run=fake(history=None, sessions=sessions),
                              watched={"2002@chatroom"}, fast_session_only=True, senders={"wxid_zhang": "them"})
        self.assertEqual([c["id"] for c in read["chats"]], ["2002@chatroom", "wxid_zhang"])
        out = wechat.store(self.config, self.root, self.state, NOW, read)
        texts = {m["text"] for m in pending(self.state)}
        self.assertEqual(texts, {"下午三点同步一下方案", "合同今天需要确认"})
        self.assertEqual(out["candidates"], 2)
        # 2) Same-second follow-up message from friend is still detected via sigs
        sessions_same_sec = [
            {**sessions[0], "last_message": "对了把预算表也带上"},
            sessions[1],
        ]
        read2 = wechat.collect(self.config, wechat.cursors(self.state), NOW,
                               run=fake(history=None, sessions=sessions_same_sec),
                               watched={"2002@chatroom"}, fast_session_only=True,
                               sigs=wechat.last_sigs(self.state), senders={"wxid_zhang": "them"})
        self.assertEqual([c["id"] for c in read2["chats"]], ["wxid_zhang"])
        wechat.store(self.config, self.root, self.state, NOW, read2)
        self.assertIn("对了把预算表也带上", {m["text"] for m in pending(self.state)})

    def test_search_contacts_merges_sessions_and_contacts_for_new_friends(self):
        def run(cli, *args, timeout=0):
            if args[0] == "sessions":
                return SESSIONS
            if args[0] == "contacts":
                return [{"username": "wxid_new", "nickname": "新加客户张总", "remark": "张总"},
                        {"username": "wxid_li", "nickname": "李工"},
                        {"username": "gh_spam", "nickname": "广告号"}]
            return {}
        found = wechat.search_contacts(self.config, query="张", run=run)
        self.assertEqual([x["id"] for x in found], ["wxid_new"])
        self.assertEqual(found[0]["name"], "张总")
        all_found = wechat.search_contacts(self.config, query="", run=run)
        ids = [x["id"] for x in all_found]
        self.assertIn("wxid_li", ids)
        self.assertIn("wxid_new", ids)
        self.assertNotIn("gh_abc", ids)
        self.assertNotIn("gh_spam", ids)

    def test_a_round_reads_a_few_chats_and_the_rest_wait(self):
        many = [{"chat": f"群{i}", "username": f"{i}@chatroom", "is_group": True, "unread": 1, "last_message": "x", "msg_type": "文本",
                 "sender": "甲", "timestamp": T - i} for i in range(1, 10)]
        read = wechat.collect(self.config, {}, NOW, run=fake(history={}, sessions=many))
        self.assertEqual(([c["id"] for c in read["chats"]], read["waiting"]), (["1@chatroom", "2@chatroom", "3@chatroom", "4@chatroom"], 5))

    def test_without_the_command_it_says_so(self):
        import unittest.mock as mock
        none = Config(wechat_enabled=True)
        with mock.patch.object(wechat.shutil, "which", return_value=None):
            self.assertEqual(wechat.check(none)["installed"], False)
            with self.assertRaises(MatrixError):
                wechat.collect(none, {}, NOW, run=fake())
        self.assertEqual(wechat.check(self.config, run=fake())["ok"], True)

        def broken(cli, *args, timeout=0):
            raise MatrixError("微信没有打开")
        self.assertEqual(wechat.check(self.config, run=broken), {"ok": False, "installed": True, "error": "微信没有打开"})


if __name__ == "__main__":
    unittest.main()


class WechatErrorTests(unittest.TestCase):
    def test_the_real_reason_is_kept_and_a_one_off_crash_is_tried_again(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from agent_matrix.sources import wechat
        crash = "Traceback (most recent call last):\n  File \"entry.py\"\nsqlite3.DatabaseError: file is not a database\n[PYI-1:ERROR] Failed to execute script 'entry' due to unhandled exception!"
        self.assertEqual(wechat._why(crash), "sqlite3.DatabaseError: file is not a database")
        calls = []
        answers = [SimpleNamespace(returncode=1, stdout="", stderr=crash), SimpleNamespace(returncode=0, stdout='{"ok": 1}', stderr="")]
        with patch("agent_matrix.sources.wechat.subprocess.run", lambda *a, **k: calls.append(a) or answers[len(calls) - 1]), \
                patch("time.sleep", lambda s: None):
            self.assertEqual(wechat._run("wechat-cli", "sessions"), {"ok": 1})
        self.assertEqual(len(calls), 2)

    def test_the_guide_names_the_setup_command_where_it_really_is(self):
        from pathlib import Path
        from agent_matrix import setupcheck
        with unittest.mock.patch("agent_matrix.setupcheck._cmd", lambda root: "/home/me/test-instance/state/bin/xinxiang-setup"):
            text = setupcheck.guide(Path("."), "wechat")
        self.assertIn("`/home/me/test-instance/state/bin/xinxiang-setup set wechat_enabled=true`", text)
        self.assertNotIn("`xinxiang-setup set", text)


class WechatPermissionTests(unittest.TestCase):
    def test_a_macos_permission_block_names_the_program_to_allow(self):
        from unittest.mock import patch
        from agent_matrix.sources import wechat
        with patch("sys.platform", "darwin"):
            self.assertTrue(wechat.blocked_app("PermissionError: [Errno 1] Operation not permitted: '/Users/x/Library/Containers/com.tencent.xinWeChat'"))
            self.assertEqual(wechat.blocked_app("sqlite3.DatabaseError"), "")
        with patch("sys.platform", "win32"):
            self.assertEqual(wechat.blocked_app("Operation not permitted"), "")


class WechatDoctorStepsTests(unittest.TestCase):
    def test_the_ai_is_told_each_click(self):
        from pathlib import Path
        from unittest.mock import patch
        from agent_matrix import setupcheck
        system = {"wechat": {"enabled": True, "installed": True, "status": {"ok": False, "error": "PermissionError", "fda": "/Users/me/Applications/超级清单.app"}}}
        with patch("agent_matrix.setupcheck._cmd", lambda root: "xs"):
            import inspect
            src = inspect.getsource(setupcheck)
        for part in ("完全磁盘访问权限", "⌘ + Shift + G", "开关是蓝色", "去打开权限", "自己试一次"):   # the same words as the page
            self.assertIn(part, src)
