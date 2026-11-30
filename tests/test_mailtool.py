"""做事的 AI 查邮件：用超级清单接好的邮箱（授权码 / 一键授权），只读，输出不含任何凭证；邮件来的事项，背景里带上
和这个人的往来（来信和本人的回信）。所有邮件都是虚构的。"""
from email.message import EmailMessage
import io
import json
from pathlib import Path
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from agent_matrix import background, chat_review, drive, mailtool, thread
from agent_matrix.models import Config, MatrixError
from agent_matrix.state import State


def _mail(frm, to, subject, body, date, attach=None):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"], m["Date"] = frm, to, subject, date
    m["Message-ID"] = f"<{abs(hash(subject + date))}@fiction.invalid>"
    m.set_content(body)
    if attach:
        m.add_attachment(b"fictional", maintype="application", subtype="pdf", filename=attach)
    return m.as_bytes()


ME = "me@fiction.invalid"
FOLDERS = {
    "INBOX": {1: _mail("李四（虚构） <lisi@client.invalid>", ME, "报价单", "王小明你好，报价单的税率需要改成 6%，周五前回我。",
                       "Mon, 23 Nov 2026 10:00:00 +0800", attach="报价单.pdf"),
              2: _mail("通知 <news@shop.invalid>", ME, "本周优惠", "全场八折", "Tue, 24 Nov 2026 09:00:00 +0800")},
    '"Sent Messages"': {7: _mail(ME, "李四（虚构） <lisi@client.invalid>", "Re: 报价单", "好的，税率我改一下，周四发你。",
                                 "Mon, 23 Nov 2026 11:30:00 +0800")},
}


class FakeImap:
    capabilities = ()

    def __init__(self):
        self.selected, self.calls = None, []

    def list(self):
        return "OK", [b'(\\HasNoChildren) "/" INBOX', b'(\\HasNoChildren \\Sent) "/" "Sent Messages"']

    def select(self, folder, readonly=False):
        self.calls.append(("select", folder, readonly))
        assert readonly, "mail is only ever opened read-only"
        self.selected = folder
        return "OK", [b"1"]

    def uid(self, command, *args):
        self.calls.append((command,) + args)
        box = FOLDERS[self.selected]
        if command == "SEARCH":
            crit = [a for a in args if a]
            if "FROM" in crit:
                who = crit[crit.index("FROM") + 1]
                return "OK", [" ".join(str(u) for u, raw in box.items() if who.encode() in raw.split(b"\nTo:")[0]).encode()]
            if "TO" in crit:
                who = crit[crit.index("TO") + 1]
                return "OK", [" ".join(str(u) for u, raw in box.items() if who.encode() in raw).encode()]
            return "OK", [" ".join(str(u) for u in box).encode()]
        assert command == "FETCH" and args[1] == "(BODY.PEEK[])", "never marks anything read"
        return "OK", [(b"1 (BODY[] {1}", box[int(args[0])])]

    def logout(self):
        pass


class MailToolTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "state").mkdir()
        self.config = Config(mail_enabled=True, mail_accounts=[
            {"address": ME, "password": "fictional-app-code", "provider": "other", "host": "imap.fiction.invalid"},
            {"address": "oauth@fiction.invalid", "auth": "oauth", "provider": "gmail", "enabled": False}])
        self.imap = FakeImap()
        self.connected = []
        p = patch("agent_matrix.sources.mail.connect", lambda account: self.connected.append(account) or self.imap)
        p.start()
        self.addCleanup(p.stop)

    def test_search_finds_by_words_in_both_folders_and_shows_no_secret(self):
        out = mailtool.search(self.root, self.config, "税率")
        self.assertEqual([m["subject"] for m in out["messages"]], ["Re: 报价单", "报价单"], "newest first, sent mail too")
        self.assertEqual(out["messages"][1]["folder"], "收件箱")
        self.assertIn("6%", out["messages"][1]["text"])
        self.assertNotIn("fictional-app-code", json.dumps(out, ensure_ascii=False))
        self.assertEqual([a["address"] for a in self.connected], [ME], "an account switched off is not used")
        self.assertEqual(mailtool.search(self.root, self.config, "不存在的词")["messages"], [])
        with self.assertRaises(MatrixError):
            mailtool.search(self.root, self.config, "")

    def test_thread_is_their_mail_and_the_owners_replies_oldest_first(self):
        out = mailtool.thread(self.root, self.config, "lisi@client.invalid")
        self.assertEqual([(m["folder"], m["subject"]) for m in out["messages"]], [("收件箱", "报价单"), ("已发送", "Re: 报价单")])
        searched = [c for c in self.imap.calls if c[0] == "SEARCH"]
        self.assertIn("FROM", searched[0])
        self.assertIn("TO", searched[1])
        with self.assertRaises(MatrixError):
            mailtool.thread(self.root, self.config, "not-an-address")

    def test_read_gives_the_full_text_and_attachment_names(self):
        first = mailtool.search(self.root, self.config, "报价单", limit=5)["messages"][-1]
        full = mailtool.read(self.root, self.config, first["id"])
        self.assertEqual(full["attachments"], ["报价单.pdf"])
        self.assertIn("周五前回我", full["text"])
        with self.assertRaises(MatrixError):
            mailtool.read(self.root, self.config, "nonsense")

    def test_an_authorized_mailbox_uses_its_token_without_showing_it(self):
        config = Config(mail_enabled=True, mail_accounts=[{"address": "oauth@fiction.invalid", "auth": "oauth", "provider": "gmail"}])
        with patch("agent_matrix.sources.mailoauth.access_token", lambda root, config, address: "fictional-access-token"):
            out = mailtool.search(self.root, config, "税率")
        self.assertEqual(self.connected[-1]["_token"], "fictional-access-token")
        self.assertNotIn("fictional-access-token", json.dumps(out, ensure_ascii=False))

    def test_no_mailbox_says_where_to_connect_one(self):
        with self.assertRaises(MatrixError) as said:
            mailtool.search(self.root, Config(), "x")
        self.assertIn("接入", str(said.exception))

    def test_the_command_the_ai_calls(self):
        (self.root / "config.yaml").write_text("mail_enabled: true\nmail_accounts:\n- address: " + ME
                                               + "\n  password: fictional-app-code\n  host: imap.fiction.invalid\n")
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = mailtool.main(["--config", str(self.root / "config.yaml"), "search", "税率"])
        self.assertEqual(code, 0)
        out = json.loads(buf.getvalue())
        self.assertTrue(out["ok"])
        self.assertNotIn("fictional-app-code", buf.getvalue())
        with patch("agent_matrix.mailtool.main", lambda argv: argv):
            self.assertEqual(drive.main(["mail", "thread", "lisi@client.invalid"]), ["thread", "lisi@client.invalid"],
                             "xinxiang mail … goes to the mail tool")

    def test_the_prompts_tell_the_ai_to_use_this_and_nothing_else(self):
        prompts = Path(drive.__file__).parent / "prompts"
        text = (prompts / "worker.md").read_text()   # the shared core every kind of work reads
        text = text.format(xinxiang="xinxiang", item="", n=1)   # still a valid template
        self.assertIn("xinxiang mail search", text)
        self.assertIn("不要用别的邮件", text)


class MailBackgroundTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "state").mkdir()
        state = State(self.root / "state/state.db")
        rows = [("mail:a1", f"{ME}|lisi@client.invalid", "李四（虚构）", "2026-11-23 10:00", "李四（虚构）", "【报价单】税率需要改成 6%，周五前回我。"),
                ("mail:a2", f"{ME}|lisi@client.invalid", "李四（虚构）", "2026-11-23 11:30", "我", "【Re: 报价单】好的，税率我改一下，周四发你。"),
                ("mail:b1", f"{ME}|other@client.invalid", "王五（虚构）", "2026-11-23 12:00", "王五（虚构）", "无关的另一封")]
        for mid, cid, name, at, who, text in rows:
            state.db.execute("INSERT INTO chat_candidates VALUES (?,?,?,?,?,?,?,?,?,?,?,NULL)",
                             (mid, cid, name, "p2p", "", who, at, text, "", "找你的", "done"))
        state.db.commit()
        state.close()

    def test_an_item_from_mail_carries_the_exchange_with_that_person(self):
        m = {"message_id": "mail:a1", "chat_id": f"{ME}|lisi@client.invalid", "chat_name": "李四（虚构）"}
        chat_review.remember_mail_source(self.root, "recM", m)
        chat_review.remember_mail_source(self.root, "recM", {**m, "chat_id": f"{ME}|other@client.invalid"})
        lines = background.mail_exchange(self.root, {"record_id": "recM"})
        text = "\n".join(lines)
        self.assertIn("李四（虚构）：【报价单】税率需要改成 6%", text)
        self.assertIn("本人：【Re: 报价单】好的", text, "the owner's reply sits with the request")
        self.assertLess(text.index("税率需要改成"), text.index("好的，税率我改一下"))
        self.assertNotIn("无关的另一封", text, "the first exchange it came from is kept")
        from agent_matrix.instance_command import argument, command
        self.assertIn(command(self.root) + " mail thread " + argument("lisi@client.invalid"), text)
        self.assertIsNone(background.mail_exchange(self.root, {"record_id": "recChat"}), "an item from a chat: nothing here")
        chat_review.remember_mail_source(self.root, "recW", {"message_id": "wechat:x", "chat_id": "c|d"})
        self.assertIsNone(thread.setting(self.root, "mail-source:recW", None))


if __name__ == "__main__":
    unittest.main()


class SandboxRelayTests(unittest.TestCase):
    """本机 Claude / Codex 做事时在沙箱里：命令把请求写进做事文件夹，做事的程序（沙箱外）代查、写回结果。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "state").mkdir()
        self.work = self.root / "work"
        self.work.mkdir()
        self.config = Config(mail_enabled=True, mail_accounts=[{"address": ME, "password": "fictional-app-code", "host": "imap.fiction.invalid"}])
        p = patch("agent_matrix.sources.mail.connect", lambda account: FakeImap())
        p.start()
        self.addCleanup(p.stop)

    def test_the_sandboxed_command_is_answered_by_the_program_doing_the_job(self):
        import threading, time
        folder = mailtool.relay_dir(self.work)
        stop = threading.Event()

        def program():   # the job's tick, outside the sandbox
            while not stop.is_set():
                mailtool.serve(self.root, self.config, folder)
                time.sleep(0.05)
        threading.Thread(target=program, daemon=True).start()
        self.addCleanup(stop.set)
        buf = io.StringIO()
        with patch.dict("os.environ", {mailtool.RELAY_ENV: str(folder)}), redirect_stdout(buf):
            code = mailtool.main(["--config", str(self.root / "missing.yaml"), "search", "税率"])
        out = json.loads(buf.getvalue())
        self.assertEqual(code, 0, out)
        self.assertEqual([m["subject"] for m in out["messages"]], ["Re: 报价单", "报价单"])
        self.assertNotIn("fictional-app-code", buf.getvalue())
        self.assertEqual(list(folder.iterdir()), [], "nothing is left behind in the job's folder")

    def test_no_answer_and_any_failure_are_one_sentence_without_a_stack(self):
        out = mailtool.ask(self.work / "nobody-serves", "search", {"query": "x"}, wait=0.6)
        self.assertFalse(out["ok"])
        self.assertTrue(out["error"].startswith("查不到邮件："))
        self.assertIn("请在交付里注明这部分需要本人确认", out["error"])
        self.assertIn("不要改用别的邮件工具", out["error"])
        with patch("agent_matrix.sources.mail.connect", side_effect=PermissionError(1, "Operation not permitted")):
            out = mailtool.run(self.root, self.config, "search", {"query": "x"})
        self.assertEqual(out["ok"], False)
        self.assertNotIn("Traceback", out["error"])
        self.assertIn("PermissionError", out["error"])
        self.assertFalse(mailtool.run(self.root, Config(), "read", {"id": "x"})["ok"])

    def test_a_renewed_token_that_cannot_be_written_down_does_not_break_the_read(self):
        from agent_matrix.sources import mailoauth
        mailoauth._ACCESS.clear()
        config = Config()
        with patch.object(mailoauth, "_load", lambda root: {"o@fiction.invalid": {"provider": "microsoft", "refresh": "old-refresh"}}), \
                patch.object(mailoauth, "_ids", lambda config, provider: ("fictional-client", "")), \
                patch.object(mailoauth, "_post", lambda url, form: {"access_token": "new-access", "refresh_token": "new-refresh", "expires_in": 3600}), \
                patch.object(mailoauth, "_save", side_effect=PermissionError(1, "Operation not permitted")):
            self.assertEqual(mailoauth.access_token(self.root, config, "o@fiction.invalid"), "new-access")
        mailoauth._ACCESS.clear()

    def test_the_job_tick_answers_and_the_run_carries_the_folder(self):
        from types import SimpleNamespace
        from agent_matrix import worker
        folder = mailtool.relay_dir(self.work)
        folder.mkdir()
        (folder / "req-abc.json").write_text(json.dumps({"op": "thread", "args": {"peer": "lisi@client.invalid"}}))
        worker._tick(self.root, self.config, {"id": "j"}, SimpleNamespace(workdir=self.work), {})
        import time
        for _ in range(40):
            if (folder / "res-abc.json").is_file():
                break
            time.sleep(0.05)
        out = json.loads((folder / "res-abc.json").read_text())
        self.assertEqual([m["folder"] for m in out["messages"]], ["收件箱", "已发送"])
        from agent_matrix.engines import CodexRun
        seen = {}

        class Done(Exception):
            pass

        def popen(argv, **kw):
            seen.update(kw["env"])
            raise Done()
        run = CodexRun(Config(), self.work)
        run.extra_env = {mailtool.RELAY_ENV: str(folder)}
        with patch("agent_matrix.engines.subprocess.Popen", popen), patch.object(CodexRun, "argv", lambda self: ["x"]), \
                patch.object(CodexRun, "env", lambda self: {"PATH": "/bin"}):
            with self.assertRaises(Done):
                run.run("hi")
        self.assertEqual(seen[mailtool.RELAY_ENV], str(folder))
