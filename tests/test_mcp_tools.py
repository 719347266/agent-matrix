"""远程 MCP 电脑端：只读工具只给数据（不写、不带本机路径），结果控制在大小上限内；长连接按开关连断。数据全部虚构。"""
import base64
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
import socket
import struct
import tempfile
import threading
import unittest
from unittest import mock

from agent_matrix import account_gate, cloudaccount, contacts, itemstore, mcp_link, mcp_tools, projects, thread
from agent_matrix.config import save as save_config
from agent_matrix.models import Config
from agent_matrix.timeutil import TZ
from agent_matrix.workflow import FIELDS


def row(n, title, status="未开始", **extra):
    out = {f: None for f in FIELDS}
    out.update({"record_id": f"rec{n:04d}", "编号": str(n), "标题": title, "状态": [status], "执行方": ["我"],
                "创建时间": "2026-11-20T10:00:00+08:00", "更新时间": f"2026-11-2{n % 10}T10:00:00+08:00", **extra})
    return out


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "state").mkdir()
        save_config(self.root / "config.yaml", Config(owner_open_id="ou_fictional", owner_name="虚构本人", base_token="base",
                                                      item_store="local", tables={"事项表": "tblItems"}))
        today = datetime.now(TZ).date()
        itemstore.import_rows(self.root, [
            row(1, "汇总纸月书展的布场清单", "进行中", 截止日=(today + timedelta(days=2)).isoformat(), 负责人=[{"name": "林岚"}],
                下一步动作="按负责人分组", 原话引用="林岚：周五前把布场清单汇总给我", 来源="会议",
                来源链接="https://meetings.example/fictional", 交付物链接="/Users/fictional/秘密/清单.xlsx"),
            row(2, "整理读书会报名邮件", "待验收", 预做结果摘要="共 18 人报名，3 人待确认"),
            row(3, "提醒志愿者领取桌牌", "未开始", 截止日=(today - timedelta(days=1)).isoformat()),
            row(4, "核对摊位图", "完成"),
        ], FIELDS)
        projects.assign(self.root, ["rec0001", "rec0002"], projects.create(self.root, "纸月书展"))
        thread.add(self.root, "rec0001", "ai", "say", "已经整理出三张表，正在合并")
        thread.add(self.root, "rec0001", "ai", "step", "读取第 2 张表")
        thread.add(self.root, "rec0001", "ai", "ask", "要不要把志愿者也列进去？")
        thread.add(self.root, "rec0001", "me", "say", "要，单独一列")
        contacts.set_note(self.root, "林岚", "纸月书展的主办方联系人，喜欢表格")

    def tearDown(self):
        self.tmp.cleanup()

    def call(self, tool, **args):
        ok, data = mcp_tools.run(self.root, tool, args)
        self.assertTrue(ok, data)
        return data


class ToolTests(Fixture):
    def test_search_defaults_to_open_items_and_filters(self):
        found = self.call("search_items")
        self.assertEqual({i["number"] for i in found["items"]}, {1, 2, 3})
        self.assertEqual(self.call("search_items", include_closed=True)["total"], 4)
        self.assertEqual([i["number"] for i in self.call("search_items", keyword="布场")["items"]], [1])
        self.assertEqual([i["number"] for i in self.call("search_items", status=["待验收"])["items"]], [2])
        self.assertEqual([i["number"] for i in self.call("search_items", person="林岚")["items"]], [1])
        self.assertIn("林岚", self.call("search_items", keyword="布场")["items"][0]["people"])
        self.assertEqual({i["number"] for i in self.call("search_items", project="书展")["items"]}, {1, 2})
        self.assertEqual(self.call("list_projects")["projects"], [{"name": "纸月书展", "open_items": 2}])

    def test_item_detail_has_conversation_without_steps_or_local_paths(self):
        item = self.call("get_item", number=1)
        self.assertEqual(item["title"], "汇总纸月书展的布场清单")
        self.assertEqual(item["source_link"], "https://meetings.example/fictional")
        said = [m["text"] for m in item["conversation"]]
        self.assertIn("等本人答复：要不要把志愿者也列进去？", said)
        self.assertIn("要，单独一列", said)
        self.assertNotIn("读取第 2 张表", said)   # 逐步进度不进对话
        text = json.dumps(item, ensure_ascii=False)
        self.assertNotIn("/Users/", text)
        self.assertNotIn("record_id", text)
        self.assertNotIn("rec0001", text)

    def test_errors_are_said_plainly(self):
        self.assertEqual(mcp_tools.run(self.root, "get_item", {"number": 99}), (False, "没有编号 99 的事项"))
        ok, said = mcp_tools.run(self.root, "get_item", {"number": "x"})
        self.assertFalse(ok)
        self.assertIn("编号", said)
        ok, said = mcp_tools.run(self.root, "drop_table", {})
        self.assertFalse(ok)
        self.assertIn("版本较旧", said)

    def test_upcoming_splits_overdue_and_soon(self):
        data = self.call("upcoming", days=7)
        self.assertEqual([i["number"] for i in data["overdue"]], [3])
        self.assertEqual([i["number"] for i in data["due_soon"]], [1])
        self.assertEqual([i["number"] for i in data["waiting_for_owner"]], [2])

    def test_contacts_and_background(self):
        found = self.call("search_contacts", keyword="主办方")
        self.assertEqual([c["name"] for c in found["contacts"]], ["林岚"])
        person = self.call("get_contact", name="林岚")
        self.assertEqual(person["owner_note"], "纸月书展的主办方联系人，喜欢表格")
        self.assertEqual([i["number"] for i in person["open_items"]], [1])
        ok, said = mcp_tools.run(self.root, "get_contact", {"name": "不存在的人"})
        self.assertFalse(ok)

    def test_meetings_with_review(self):
        folder = self.root / "state/meeting-transcripts/m-fictional"
        folder.mkdir(parents=True)
        (folder / "transcript.md").write_text("林岚 10:00\n周五前把布场清单汇总给我\n", encoding="utf-8")
        (folder / "review.json").write_text(json.dumps({"decisions": [{"text": "周六上午布场"}],
                                                        "actions": [{"title": "汇总布场清单", "owner_name": "虚构本人"}]},
                                                       ensure_ascii=False), encoding="utf-8")
        with mock.patch.object(contacts, "meetings", return_value=[{"id": "m-fictional", "topic": "书展周会",
                                                                      "at": datetime.now(TZ).strftime("%Y-%m-%d %H:%M"),
                                                                      "url": "", "people": ["林岚"]}]):
            data = self.call("recent_meetings", days=7)
        self.assertEqual(data["meetings"][0]["decisions"], ["周六上午布场"])
        self.assertEqual(data["meetings"][0]["actions"][0]["title"], "汇总布场清单")

    def test_tools_never_write(self):
        for name in mcp_tools.TOOLS:   # 先跑一遍：各表按需建好
            mcp_tools.run(self.root, name, {"number": 1, "name": "林岚"} if name in {"get_item", "get_contact"} else {})

        def digests():
            return {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((self.root / "state").rglob("*")) if p.is_file()}

        before = digests()
        for name in mcp_tools.TOOLS:
            mcp_tools.run(self.root, name, {"number": 1, "name": "林岚"} if name in {"get_item", "get_contact"} else {})
        self.assertEqual(before, digests())

    def test_results_fit_the_frame(self):
        big = {"items": [{"title": "字" * 500} for _ in range(400)]}
        fitted = mcp_tools._fit(big)
        self.assertLessEqual(len(json.dumps(fitted, ensure_ascii=False).encode()), mcp_tools.RESULT_BYTES)
        self.assertIn("note", fitted)


class FakeServer:
    """一个只会握手、发一次调用、收结果、再关掉的 WebSocket 服务器（标准库，本机回环）。"""

    def __init__(self, close_code=4003, status=101):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(1)
        self.port = self.sock.getsockname()[1]
        self.close_code, self.status = close_code, status
        self.reply, self.auth = None, None
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def frame(self, conn, text, op=1):
        data = text.encode() if isinstance(text, str) else text
        head = bytes([0x80 | op, len(data)]) if len(data) < 126 else bytes([0x80 | op, 126]) + struct.pack(">H", len(data))
        conn.sendall(head + data)

    def read(self, f):
        b1, b2 = f.read(2)
        n = b2 & 0x7F
        if n == 126:
            n = struct.unpack(">H", f.read(2))[0]
        elif n == 127:
            n = struct.unpack(">Q", f.read(8))[0]
        mask = f.read(4)
        return b1 & 0x0F, bytes(b ^ mask[i % 4] for i, b in enumerate(f.read(n)))

    def serve(self):
        conn, _ = self.sock.accept()
        f = conn.makefile("rb")
        headers = {}
        f.readline()
        while True:
            line = f.readline().decode()
            if line in ("\r\n", ""):
                break
            k, _, v = line.partition(":")
            headers[k.strip().lower()] = v.strip()
        self.auth = headers.get("authorization")
        if self.status != 101:
            conn.sendall(f"HTTP/1.1 {self.status} Forbidden\r\nContent-Length: 0\r\n\r\n".encode())
            conn.close()
            self.sock.close()
            return
        accept = base64.b64encode(hashlib.sha1((headers["sec-websocket-key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()   # RFC 6455
        conn.sendall(f"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                     f"Sec-WebSocket-Accept: {accept}\r\n\r\n".encode())
        self.frame(conn, json.dumps({"type": "ready"}))
        self.frame(conn, b"ping?", op=9)
        self.frame(conn, json.dumps({"type": "call", "id": "c1", "tool": "search_items", "arguments": {"keyword": "布场"}},
                                    ensure_ascii=False))
        while True:
            op, data = self.read(f)
            if op == 1:
                self.reply = json.loads(data)
                break
        self.frame(conn, struct.pack(">H", self.close_code), op=8)
        conn.close()
        self.sock.close()


class LinkTests(Fixture):
    def setUp(self):
        super().setUp()
        gate = mock.patch.object(account_gate, "status", return_value={"allowed": True, "state": "ready"})
        gate.start()
        self.addCleanup(gate.stop)

    def account(self, port):
        return {"server": f"http://127.0.0.1:{port}", "access_token": "fictional-access-token-0123456789",
                "refresh_token": "r", "access_until": 9e12}

    def test_session_answers_a_call_and_stops_when_server_turns_it_off(self):
        server = FakeServer()
        thread.set_setting(self.root, mcp_link.SETTING, True)
        with mock.patch.object(cloudaccount, "account", return_value=self.account(server.port)):
            wait = mcp_link._session(self.root, threading.Event())
        server.thread.join(5)
        self.assertEqual(server.auth, "Bearer fictional-access-token-0123456789")
        self.assertEqual(server.reply["id"], "c1")
        self.assertTrue(server.reply["ok"])
        self.assertEqual([i["number"] for i in server.reply["content"]["items"]], [1])
        self.assertEqual(wait, 60)   # 服务器说开关已关：一分钟后再看
        self.assertFalse(mcp_link.state()["connected"])

    def test_no_link_before_local_data_is_claimed(self):
        server = FakeServer()
        thread.set_setting(self.root, mcp_link.SETTING, True)
        claim = {"allowed": False, "state": "claim", "message": "这台电脑已有资料。请确认这些资料属于当前登录账号"}
        with mock.patch.object(cloudaccount, "account", return_value=self.account(server.port)), \
                mock.patch.object(account_gate, "status", return_value=claim):
            self.assertEqual(mcp_link._session(self.root, threading.Event()), 60)
        self.assertIsNone(server.auth)   # 根本没去连
        self.assertIn("确认", mcp_link.state()["error"])
        server.sock.close()

    def test_refused_handshake_waits(self):
        server = FakeServer(status=403)
        thread.set_setting(self.root, mcp_link.SETTING, True)
        with mock.patch.object(cloudaccount, "account", return_value=self.account(server.port)):
            self.assertEqual(mcp_link._session(self.root, threading.Event()), 60)
        self.assertIn("没有打开", mcp_link.state()["error"])

    def test_turning_off_offline_disconnects_now_and_revokes_later(self):
        thread.set_setting(self.root, mcp_link.SETTING, True)
        with mock.patch.object(cloudaccount, "call", side_effect=cloudaccount.Unreachable()):
            said = mcp_link.handle(self.root, {"action": "off"})
        self.assertFalse(said["enabled"])
        self.assertIn("联网后自动撤销", said["reply"])
        self.assertTrue(thread.setting(self.root, mcp_link.PENDING_OFF))
        calls = []
        stop = threading.Event()

        def fake_call(root, method, path, body=None):
            calls.append((method, path, body))
            stop.set()
            return {"enabled": False}

        with mock.patch.object(cloudaccount, "call", side_effect=fake_call), mock.patch.object(mcp_link._WAKE, "wait",
                                                                                               side_effect=lambda t: stop.set()):
            mcp_link.loop(self.root, stop)
        self.assertEqual(calls, [("PUT", "/v1/mcp/access", {"enabled": False})])
        self.assertFalse(thread.setting(self.root, mcp_link.PENDING_OFF))

    def test_status_and_prompt_have_no_secret(self):
        with mock.patch.object(cloudaccount, "account", return_value={"server": "https://sg.example"}), \
                mock.patch.object(cloudaccount, "call", return_value={"enabled": True, "online": True,
                                                                      "resource": "https://mcp.example/mcp",
                                                                      "grants": [{"id": "g1", "kind": "oauth", "label": "Claude"}]}):
            thread.set_setting(self.root, mcp_link.SETTING, True)
            said = mcp_link.handle(self.root, {"action": "status"})
        self.assertTrue(said["enabled"] and said["online"])
        self.assertIn("https://mcp.example/mcp", said["prompt"])
        self.assertNotIn("token", said["prompt"].lower())
        self.assertEqual(said["grants"][0]["label"], "Claude")

    def test_hidden_when_the_server_has_no_remote_mcp(self):
        with mock.patch.object(cloudaccount, "account", return_value={"server": "https://sg.example"}), \
                mock.patch.object(cloudaccount, "call", side_effect=cloudaccount.CloudError(404, "HTTP_ERROR", "接口不存在")):
            said = mcp_link.handle(self.root, {"action": "status"})
        self.assertTrue(said["ok"] and said["unavailable"])
        self.assertFalse(said["enabled"])

    def test_status_when_signed_out(self):
        with mock.patch.object(cloudaccount, "account", return_value=None):
            said = mcp_link.handle(self.root, {"action": "status"})
        self.assertTrue(said["ok"])
        self.assertFalse(said["enabled"])
        self.assertNotIn("grants", said)


if __name__ == "__main__":
    unittest.main()
