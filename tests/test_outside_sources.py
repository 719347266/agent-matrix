"""企业微信、钉钉、邮箱: what each reads, what is kept, and that nothing is filed twice. No real accounts: the
commands and the mail server are stand-ins."""
from datetime import datetime, timedelta
from email.message import EmailMessage
import imaplib
import json
from pathlib import Path
import tempfile
import unittest
import unittest.mock
from zoneinfo import ZoneInfo

from agent_matrix.meeting_review import speaker_of
from agent_matrix.models import Config, MatrixError
from agent_matrix.sources import dingtalk, mail, outside, wecom
from agent_matrix.state import State

TZ = ZoneInfo("Asia/Shanghai")
NOW = datetime(2026, 11, 28, 10, 0, tzinfo=TZ)
CONFIG = Config(owner_name="王小明", owner_aliases=["小王"])


def candidates(state):
    return state.db.execute("SELECT message_id, chat_name, chat_mode, sender_name, text, kind FROM chat_candidates ORDER BY message_id").fetchall()


class Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        (self.root / "state").mkdir()
        self.state = State(self.root / "state/state.db")

    def tearDown(self):
        self.state.close()


# ---- 邮箱 -------------------------------------------------------------------------------------------------

def letter(uid, sender, subject, body, *, to="me@qq.com", cc="", when=NOW - timedelta(hours=1), **headers):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = sender, to, subject
    if cc:
        m["Cc"] = cc
    m["Date"] = when.strftime("%a, %d %b %Y %H:%M:%S %z")
    m["Message-ID"] = f"<{uid}@x>"
    for k, v in headers.items():
        m[k.replace("_", "-")] = v
    m.set_content(body)
    return uid, m.as_bytes()


class FakeIMAP:
    """Just enough of an IMAP server: two folders, UIDs, SEARCH SINCE / UID n:*, FETCH BODY.PEEK[]."""
    boxes = {}
    password = "code"
    commands = []

    def __init__(self, host, port, timeout=None):
        self.host, self.capabilities, self.selected = host, ("IMAP4REV1", "ID"), None

    def login(self, user, password):
        if password != self.password:
            raise imaplib.IMAP4.error(b"[AUTHENTICATIONFAILED] Invalid credentials")
        return "OK", [b""]

    def _simple_command(self, name, *args):
        FakeIMAP.commands.append(name)
        return "OK", [b""]

    def list(self):
        return "OK", [b'(\\HasNoChildren) "/" "INBOX"', b'(\\HasNoChildren \\Sent) "/" "&XfJT0ZAB-"']

    def select(self, folder, readonly=False):
        assert readonly, "mail is only ever opened read-only"
        self.selected = "sent" if "XfJT0ZAB" in folder else "inbox"
        return "OK", [b"1"]

    def response(self, name):
        return name, [b"7"]

    def uid(self, command, *args):
        box = self.boxes.get(self.selected, [])
        if command == "SEARCH":
            query = args[-1]
            low = int(query.split()[1].split(":")[0]) if query.startswith("UID") else 1
            return "OK", [" ".join(str(u) for u, _ in box if u >= low).encode()]
        assert "PEEK" in args[1], "never marks mail as read"
        raw = next(r for u, r in box if u == int(args[0]))
        return "OK", [(b"1 (BODY[] {n}", raw), b")"]

    def logout(self):
        pass


class MailTests(Base):
    def setUp(self):
        super().setUp()
        FakeIMAP.commands = []
        FakeIMAP.boxes = {
            "inbox": [letter(1, "李雷 <lilei@corp.com>", "合同", "小王，合同周五前帮忙确认一下。\n\n> 之前的邮件"),
                      letter(2, "Newsletter <news@shop.com>", "本周特价", "全场五折", List_Unsubscribe="<mailto:u@shop.com>"),
                      letter(3, "韩梅梅 <han@corp.com>", "周会", "大家周会改到周四", to="all@corp.com", cc="me@qq.com"),
                      letter(4, "韩梅梅 <han@corp.com>", "数据", "小王看下这份数据有没有问题", to="all@corp.com", cc="me@qq.com"),
                      letter(5, "老客户 <old@corp.com>", "旧事", "很久以前的事", when=NOW - timedelta(days=9)),
                      letter(6, "李雷 <lilei@corp.com>", "自动回复：不在办公室", "我在休假")],
            "sent": [letter(9, "me <me@qq.com>", "回复：合同", "好的，我周五前发你", to="李雷 <lilei@corp.com>")],
        }
        self.account = {"address": "me@qq.com", "password": "code", "provider": "qq"}
        self.config = Config(owner_name="王小明", owner_aliases=["小王"], mail_enabled=True, mail_accounts=[self.account])
        patch = unittest.mock.patch.object(mail.imaplib, "IMAP4_SSL", FakeIMAP)
        patch.start()
        self.addCleanup(patch.stop)

    def round(self):
        read = mail.collect(self.config, self.state, NOW)
        return mail.store(self.config, self.root, self.state, NOW, read)

    def test_keeps_mail_asking_the_owner_and_their_own_promises(self):
        self.round()
        rows = candidates(self.state)
        texts = [r[4] for r in rows]
        self.assertTrue(any("合同周五前帮忙确认一下" in t for t in texts), texts)
        self.assertTrue(any("我周五前发你" in t for t in texts), "the owner's own promise in 已发送")
        self.assertTrue(any("这份数据" in t for t in texts), "抄送 that names the owner")
        for gone in ("全场五折", "周会改到周四", "很久以前", "我在休假"):
            self.assertFalse(any(gone in t for t in texts), gone)
        self.assertFalse(any("之前的邮件" in t for t in texts), "the quoted earlier mail is cut off")
        names = {r[1] for r in rows}
        self.assertIn("邮箱 · 李雷", names)

    def test_the_next_round_files_nothing_twice(self):
        self.round()
        first = len(candidates(self.state))
        self.assertEqual(self.round()["candidates"], 0)
        self.assertEqual(len(candidates(self.state)), first)
        FakeIMAP.boxes["inbox"].append(letter(10, "李雷 <lilei@corp.com>", "新事", "小王，新需求今天能看吗"))
        self.assertEqual(self.round()["candidates"], 1)

    def test_a_request_and_the_owners_reply_are_one_conversation(self):
        """Their From says 「A. 示例」, the owner's To has only the address: still the same person, the same chat."""
        FakeIMAP.boxes = {
            "inbox": [letter(1, "A. 示例客户 <buyer@example.com>", "Re: 报价", "小王，请把合作流程、产品目录和参考价发我")],
            "sent": [letter(9, "me <me@qq.com>", "Re: 报价", "已附上合作流程、产品目录和参考价，请查收", to="buyer@example.com",
                            when=NOW - timedelta(minutes=30))]}
        self.round()
        rows = self.state.db.execute("SELECT chat_id, chat_name, sender_name, text FROM chat_candidates ORDER BY sent_at").fetchall()
        self.assertEqual({r[0] for r in rows}, {"me@qq.com|buyer@example.com"}, rows)
        self.assertEqual({r[1] for r in rows}, {"邮箱 · A. 示例客户"})
        self.assertEqual([r[2] for r in rows], ["A. 示例客户", "我"], "request, then the reply that settles it")

    def test_the_inbox_waits_while_the_sent_folder_catches_up(self):
        FakeIMAP.boxes = {
            "inbox": [letter(1, "示例客户 <buyer@example.com>", "报价", "小王，请把参考价发我")],
            "sent": [letter(8, "me <me@qq.com>", "外发", "你好，介绍一下我们的产品", to="other@example.com", when=NOW - timedelta(hours=2)),
                     letter(9, "me <me@qq.com>", "Re: 报价", "参考价已发你", to="buyer@example.com", when=NOW - timedelta(minutes=30))]}
        with unittest.mock.patch.object(mail, "SENT_PER_ROUND", 1):
            self.round()
            first = [r[3] for r in candidates(self.state)]
            self.assertNotIn("示例客户", first, "the request is not judged before the reply has been read")
            self.round()
        rows = self.state.db.execute("SELECT sender_name FROM chat_candidates WHERE chat_id='me@qq.com|buyer@example.com' ORDER BY sent_at").fetchall()
        self.assertEqual([r[0] for r in rows], ["示例客户", "我"])

    def test_163_is_told_who_is_asking(self):
        self.assertEqual(mail.host_of({"address": "a@126.com"}), "imap.126.com")
        self.assertEqual(mail.host_of({"address": "a@163.com"}), "imap.163.com")
        self.assertEqual(mail.host_of({"address": "a@gmail.com"}), "imap.gmail.com")
        self.assertEqual(mail.host_of({"address": "a@corp.com", "host": "imap.corp.com"}), "imap.corp.com")
        self.assertEqual(mail.preset_for("a@foxmail.com"), "qq")
        mail.check({"address": "a@163.com", "password": "code"})
        self.assertIn("ID", FakeIMAP.commands)

    def test_a_wrong_code_says_what_to_fill(self):
        got = mail.check({**self.account, "password": "login-password"})
        self.assertFalse(got["ok"])
        self.assertIn("授权码", got["error"])
        self.config.mail_accounts = [{**self.account, "password": "bad"}]
        self.round()
        status = self.state.get("mail:status")["me@qq.com"]
        self.assertFalse(status["ok"])

    def test_the_page_never_sees_the_password(self):
        self.assertNotIn("password", json.dumps(mail.public(self.account)))


# ---- 企业微信 ----------------------------------------------------------------------------------------------

class WecomTests(Base):
    def fake(self, answers):
        def run(argv, timeout=60, what=""):
            key = " ".join(argv[1:4])
            for k, v in answers.items():
                if key.startswith(k):
                    return v(argv) if callable(v) else v
            return {"errcode": 0}
        return unittest.mock.patch.object(outside, "run", run)

    def test_closed_chat_is_said_and_meetings_are_queued_once(self):
        ended = {"meeting_id": "m1", "subject": "周会", "begin_time": "2026-11-28 08:00:00", "end_time": "2026-11-28 09:00:00",
                 "attendees": [{"name": "李雷"}]}
        answers = {"meeting list": lambda argv: {"errcode": 0, "created_meetings": [ended] if "2026-11-25" in argv[-1] else []},
                   "meeting original get": {"errcode": 0, "original_data": json.dumps([{"speaker_name": "李雷", "text": "小王周五前把方案发我"}])},
                   "calendar schedules list": {"errcode": 0, "schedule_list": []},
                   "chat groups list": {"errcode": 853006, "errmsg": "not available"}}
        with self.fake(answers), unittest.mock.patch.object(wecom, "binary", lambda c: "wecom-cli"), \
                unittest.mock.patch.object(wecom, "signed_in", lambda cli: True), unittest.mock.patch.object(wecom, "who", lambda cli: "王小明"):
            read = wecom.collect(CONFIG, self.state, NOW)
            self.assertEqual(read["closed"], ["聊天"])
            out = wecom.store(CONFIG, self.root, self.state, NOW, read)
            self.assertEqual(out["meetings"], 1)
            again = wecom.collect(CONFIG, self.state, NOW)
            self.assertEqual(again["meetings"], [], "a meeting already in the queue is not read again")
        row = self.state.db.execute("SELECT meeting_id, status, transcript_path FROM meeting_queue").fetchone()
        self.assertEqual(row[1], "prepared")
        text = (self.root / row[2]).read_text(encoding="utf-8")
        self.assertIn("李雷：小王周五前把方案发我", text)
        self.assertEqual(speaker_of(text, "小王周五前把方案发我"), "李雷")

    def test_error_codes(self):
        with unittest.mock.patch.object(outside, "run", lambda *a, **k: {"errcode": 853006}):
            with self.assertRaises(MatrixError) as got:
                wecom.call("wecom-cli", "chat", "groups", "list", body={})
        self.assertEqual(got.exception.code, "closed")


# ---- 钉钉 -------------------------------------------------------------------------------------------------

class DingtalkTests(Base):
    def test_rows_and_times(self):
        self.assertEqual(dingtalk.rows({"result": {"itemList": [1, 2]}}), [1, 2])
        self.assertEqual(dingtalk.rows([3]), [3])
        self.assertEqual(dingtalk._time(1764295200000, TZ), datetime.fromtimestamp(1764295200, TZ))
        self.assertEqual(dingtalk._time("2026-11-28T10:00:00+08:00", TZ).hour, 10)

    def test_at_me_lines_are_filed_by_chat(self):
        since = NOW - timedelta(hours=2)
        msgs = {"messages": [{"messageId": "a1", "conversationId": "c1", "conversationName": "产品群", "sender": "李雷",
                              "messageType": "text", "text": "@王小明 新版本今天能验收吗", "createTime": int((NOW - timedelta(minutes=30)).timestamp() * 1000)},
                             {"messageId": "a0", "conversationId": "c1", "conversationName": "产品群", "sender": "李雷",
                              "messageType": "text", "text": "旧消息", "createTime": int((NOW - timedelta(hours=5)).timestamp() * 1000)}]}
        with unittest.mock.patch.object(dingtalk, "call", lambda *a, **k: msgs):
            chats = dingtalk._at_me("dws", since, TZ, "王小明")
        self.assertEqual(len(chats), 1)
        self.assertEqual([ln["text"] for ln in chats[0]["lines"]], ["@王小明 新版本今天能验收吗"])
        out = outside.file_lines(CONFIG, self.root, self.state, NOW, "dingtalk", chats)
        self.assertEqual(out["candidates"], 1)
        self.assertEqual(candidates(self.state)[0][5], "@你")
        self.assertEqual(outside.file_lines(CONFIG, self.root, self.state, NOW, "dingtalk", chats)["candidates"], 0)

    def test_group_lines_not_for_the_owner_are_dropped(self):
        chats = [{"id": "g", "name": "全员群", "group": True, "lines": [
            {"id": "1", "at": "2026-11-28 09:00", "sender": "行政", "text": "@所有人 明天团建记得带水杯", "mine": False},
            {"id": "2", "at": "2026-11-28 09:01", "sender": "李雷", "text": "这个接口谁来改一下", "mine": False}]}]
        self.assertEqual(outside.file_lines(CONFIG, self.root, self.state, NOW, "dingtalk", chats)["candidates"], 0)

    def test_transcript_follows_every_page(self):
        pages = iter([{"result": {"paragraphs": [{"speakerName": "李雷", "text": "第一页"}], "nextToken": "t2"}},
                      {"result": {"paragraphs": [{"speakerName": "韩梅梅", "text": "第二页"}]}}])
        with unittest.mock.patch.object(dingtalk, "call", lambda *a, **k: next(pages)):
            self.assertEqual(dingtalk.transcript("dws", "u1"), "李雷：第一页\n韩梅梅：第二页")

    def test_not_signed_in_says_how_to_connect(self):
        with unittest.mock.patch.object(dingtalk, "binary", lambda c: "dws"), \
                unittest.mock.patch.object(dingtalk, "status", lambda cli: {"signed_in": False, "me": ""}):
            with self.assertRaises(MatrixError) as got:
                dingtalk.collect(CONFIG, self.state, NOW)
        self.assertIn("连接钉钉", str(got.exception))


class AgendaTests(Base):
    def test_calendar_merges_every_source(self):
        from agent_matrix import proactive
        self.state.set("meeting_agenda_snapshot", {"events": [{"event_id": "f1", "summary": "飞书会"}]})
        outside.put_agenda(self.state, "wecom", [{"event_id": "w1", "summary": "企微会", "start_time": "2026-11-29T10:00:00+08:00",
                                                    "end_time": "2026-11-29T11:00:00+08:00"}], NOW)
        self.assertEqual({e["event_id"] for e in proactive._agenda(self.root)}, {"f1", "w1"})


class CannotReadTests(unittest.TestCase):
    """Said before the owner types a code or waits on a sign-in: why this one cannot be read."""

    def test_microsoft_mail_is_said_up_front(self):
        with unittest.mock.patch.object(mail, "reachable", lambda *a, **k: True):
            got = mail.probe("me@outlook.com")
            self.assertFalse(got["ok"])
            self.assertIn("微软", got["why"])
            with unittest.mock.patch.object(mail, "mx", lambda d: ["corp-com.mail.protection.outlook.com"]):
                self.assertFalse(mail.probe("me@corp.com")["ok"], "a company on Microsoft 365")

    def test_company_mail_found_by_where_its_mail_goes(self):
        with unittest.mock.patch.object(mail, "reachable", lambda *a, **k: True):
            for servers, kind in ((["aspmx.l.google.com"], "gmail"), (["mxbiz1.qq.com", "mx.exmail.qq.com"], "exmail"),
                                  (["mx1.qiye.aliyun.com", "mxw.mxhichina.com"], "aliyun"), (["qiye163mx01.mxmail.netease.com", "mx.qiye.163.com"], "qiye163")):
                with unittest.mock.patch.object(mail, "mx", lambda d, s=servers: s):
                    self.assertEqual(mail.probe("me@corp.com")["provider"], kind, servers)

    def test_a_server_that_does_not_answer(self):
        with unittest.mock.patch.object(mail, "reachable", lambda *a, **k: False), unittest.mock.patch.object(mail, "mx", lambda d: []):
            self.assertIn("代理", mail.probe("me@gmail.com")["why"])
            unknown = mail.probe("me@corp.com")
            self.assertIsNone(unknown["ok"], "not known: the owner can type the server")
            self.assertIn("服务器地址", unknown["why"])
            self.assertFalse(mail.probe("me@qq.com")["ok"])

    def test_dingtalk_org_not_opened_is_the_reason_given(self):
        from agent_matrix.sources import connect
        connect._JOBS["dingtalk"] = {"state": "doing", "blocked": "org"}
        self.assertIn("CLI 数据访问", connect._why_not("dingtalk"))
        connect._JOBS["dingtalk"] = {"state": "doing", "blocked": "rejected"}
        self.assertIn("没有同意", connect._why_not("dingtalk"))
        connect._JOBS["dingtalk"] = {"state": "doing"}
        self.assertIn("重新扫码", connect._why_not("dingtalk"))
        connect._JOBS.pop("dingtalk")


if __name__ == "__main__":
    unittest.main()
