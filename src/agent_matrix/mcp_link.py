"""远程 MCP：这台电脑主动连到超级清单服务器的长连接。外部 AI 的只读查询经服务器转过来，在本机查完再回给服务器。

电脑不开任何入站端口；只有本人在「设置 → 数据接入」打开「允许 AI 访问」时才连。关掉开关立刻断开，并让服务器上
所有授权失效。查询内容只在内存里经过，不写日志。
"""
import base64
import hashlib
import json
import os
import select
import socket
import ssl
import struct
import threading
import time
from urllib import request as urlrequest
from urllib.parse import urlsplit

from . import account_gate, cloudaccount, mcp_tools, thread

SETTING = "mcp:remote"            # 本人打开了「允许 AI 访问」
PENDING_OFF = "mcp:remote_off"    # 关掉时服务器没连上：联网后再去撤销
GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"   # RFC 6455 固定值
_WAKE = threading.Event()
_LOCK = threading.Lock()
_STATE = {"connected": False, "since": None, "error": None, "calls": 0, "last_call": None}
_SOCKET = {"current": None}


class Refused(Exception):
    def __init__(self, status):
        super().__init__(status)
        self.status = status


def enabled(root):
    return bool(thread.setting(root, SETTING, False))


def state():
    with _LOCK:
        return dict(_STATE)


def _set(**values):
    with _LOCK:
        _STATE.update(values)


def _drop_socket():
    sock = _SOCKET.get("current")
    _SOCKET["current"] = None
    if sock is not None:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            sock.close()
        except OSError:
            pass


# ---- 开关（设置页调用） -----------------------------------------------------------------------------------

def access(root):
    """服务器上的开关、远程地址、在线情况和有效授权。"""
    return cloudaccount.call(root, "GET", "/v1/mcp/access")


def turn_on(root):
    data = cloudaccount.call(root, "PUT", "/v1/mcp/access", {"enabled": True})
    thread.set_settings(root, {SETTING: True, PENDING_OFF: False})
    _WAKE.set()
    return data


def disconnect():
    """Close this desktop connection while keeping the account's remote grants intact."""
    _drop_socket()
    _set(connected=False, since=None)
    _WAKE.set()


def turn_off(root):
    """先断开本机连接（立刻生效），再让服务器撤销所有授权；服务器连不上时记下来，联网后补上。"""
    thread.set_settings(root, {SETTING: False, PENDING_OFF: True})
    disconnect()
    data = cloudaccount.call(root, "PUT", "/v1/mcp/access", {"enabled": False})
    thread.set_setting(root, PENDING_OFF, False)
    return data


def revoke(root, grant_id):
    if not isinstance(grant_id, str) or not 1 <= len(grant_id) <= 64 or "/" in grant_id:
        raise ValueError("没有这个授权")
    return cloudaccount.call(root, "DELETE", "/v1/mcp/grants/" + grant_id)


def new_token(root, label):
    label = " ".join(str(label or "").split())[:60] or "个人访问令牌"
    return cloudaccount.call(root, "POST", "/v1/mcp/tokens", {"label": label})


def prompt(resource):
    """发给 AI 的连接提示词：只有公开地址，没有任何密钥；授权由本人在授权页登录完成。"""
    return (
        "请帮我把「超级清单（Hyper List）」连接为你的远程 MCP 工具（只读）。\n"
        f"地址：{resource}\n"
        "认证方式：OAuth。添加后会打开超级清单的授权页，我会用超级清单账号登录并点「允许」。\n"
        "如果你支持添加自定义连接器或远程 MCP 服务器，请一步步告诉我在你的界面里怎么添加（填上面的地址）；"
        "如果你不支持远程 MCP，请直接告诉我。\n"
        "连上以后，你可以查我的待办事项、项目、联系人和最近的会议，但不能修改任何内容。"
    )


def handle(root, body):
    """设置页「允许 AI 访问」的读取和操作。账号服务连不上时如实说，开关以服务器为准。"""
    action = str(body.get("action") or "status")
    out = {"ok": True, "enabled": enabled(root), "link": state()}
    try:
        if action == "on":
            data = turn_on(root)
        elif action == "off":
            data = turn_off(root)
        elif action == "revoke":
            revoke(root, str(body.get("id") or ""))
            data = access(root)
        elif action == "token":
            made = new_token(root, body.get("label"))
            out["token"] = made.get("token")
            data = access(root)
        elif action == "status":
            data = access(root) if cloudaccount.account(root) else None
        else:
            return {"ok": False, "reply": "不支持这个操作"}
    except cloudaccount.CloudError as exc:
        if exc.status == 404 and action in {"status", "on"}:   # 账号服务还没开放远程 MCP：设置页不显示这一块
            return {"ok": action == "status", "unavailable": True, "enabled": False, "link": state(),
                    **({} if action == "status" else {"reply": "服务器暂未开通这项功能"})}
        out.update(ok=action == "status", enabled=enabled(root), link=state(),
                   reply=("已断开这台电脑的连接；服务器上的授权会在联网后自动撤销。" if action == "off" else exc.message))
        return out
    except ValueError as exc:
        return {**out, "ok": False, "reply": str(exc)}
    if data:
        out["enabled"] = bool(data.get("enabled")) and enabled(root) if action != "on" else True
        out["server_enabled"] = bool(data.get("enabled"))
        out["online"] = bool(data.get("online"))
        out["resource"] = data.get("resource")
        out["grants"] = data.get("grants") or []
        out["prompt"] = prompt(data.get("resource")) if data.get("resource") else None
        if data.get("enabled") and not enabled(root) and action == "status":
            # 服务器上开着、本机关着（比如换了电脑）：以本机为准，提示一次
            out["hint"] = "这个账号在另一台电脑上打开了允许 AI 访问"
    out["link"] = state()
    return out


# ---- WebSocket（标准库实现，只用文本帧） -------------------------------------------------------------------

def _link_url(server):
    parts = urlsplit(server.rstrip("/"))
    scheme = "wss" if parts.scheme == "https" else "ws"
    return f"{scheme}://{parts.netloc}{parts.path}/v1/mcp/link"


def _open(url, timeout=20):
    parts = urlsplit(url)
    secure = parts.scheme == "wss"
    host, port = parts.hostname, parts.port or (443 if secure else 80)
    proxy = None if host in {"127.0.0.1", "localhost", "::1"} or urlrequest.proxy_bypass(host) else \
        urlrequest.getproxies().get("https" if secure else "http")
    if proxy:   # 系统设了代理：用 CONNECT 穿过去，和账号服务的其它请求走同一条路
        p = urlsplit(proxy if "://" in proxy else "http://" + proxy)
        raw = socket.create_connection((p.hostname, p.port or 80), timeout=timeout)
        raw.sendall(f"CONNECT {host}:{port} HTTP/1.1\r\nHost: {host}:{port}\r\n\r\n".encode())
        reply = b""
        while b"\r\n\r\n" not in reply:
            chunk = raw.recv(4096)
            if not chunk:
                raise ConnectionError("代理没有回应")
            reply += chunk
        if b" 200 " not in reply.split(b"\r\n", 1)[0]:
            raise ConnectionError("代理拒绝了连接")
    else:
        raw = socket.create_connection((host, port), timeout=timeout)
    return ssl.create_default_context().wrap_socket(raw, server_hostname=host) if secure else raw


class Conn:
    """一条 WebSocket 连接：自己管读缓冲，读写都在同一个线程里做（不并发读写同一条 TLS 连接）。"""

    def __init__(self, sock):
        self.sock, self.buf = sock, bytearray()

    def ready(self, timeout):
        if self.buf or (getattr(self.sock, "pending", None) and self.sock.pending()):
            return True
        return bool(select.select([self.sock], [], [], timeout)[0])

    def read(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("连接已断开")
            self.buf += chunk
        out = bytes(self.buf[:n])
        del self.buf[:n]
        return out

    def line(self):
        while b"\r\n" not in self.buf:
            if len(self.buf) > 16384:
                raise ConnectionError("握手内容过长")
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("连接已断开")
            self.buf += chunk
        end = self.buf.index(b"\r\n") + 2
        out = bytes(self.buf[:end])
        del self.buf[:end]
        return out

    def send(self, data, op=1):
        payload = data.encode() if isinstance(data, str) else data
        mask, n = os.urandom(4), len(payload)
        if n < 126:
            head = bytes([0x80 | op, 0x80 | n])
        elif n < 65536:
            head = bytes([0x80 | op, 0x80 | 126]) + struct.pack(">H", n)
        else:
            head = bytes([0x80 | op, 0x80 | 127]) + struct.pack(">Q", n)
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def receive(self):
        """下一条完整文本消息；服务器关闭时返回 ("close", 关闭码)。ping 自动回 pong。"""
        parts = []
        while True:
            b1, b2 = self.read(2)
            op, n = b1 & 0x0F, b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self.read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self.read(8))[0]
            if n > 1_000_000:
                raise ConnectionError("消息过大")
            mask = self.read(4) if b2 & 0x80 else None
            data = self.read(n)
            if mask:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            if op == 8:
                return ("close", struct.unpack(">H", data[:2])[0] if len(data) >= 2 else 1005)
            if op == 9:
                self.send(data, op=10)
                continue
            if op in (0, 1):
                parts.append(data)
                if b1 & 0x80:
                    return b"".join(parts).decode("utf-8", errors="replace")


def connect(url, token, timeout=20):
    sock = _open(url, timeout)
    conn = Conn(sock)
    parts = urlsplit(url)
    key = base64.b64encode(os.urandom(16)).decode()
    host = parts.hostname + (f":{parts.port}" if parts.port else "")
    sock.sendall((f"GET {parts.path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                  f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\nAuthorization: Bearer {token}\r\n"
                  "User-Agent: HyperList-Desktop\r\n\r\n").encode())
    status = conn.line().decode("latin-1").split()
    headers = {}
    while True:
        line = conn.line()
        if line == b"\r\n":
            break
        name, _, value = line.decode("latin-1").partition(":")
        headers[name.strip().lower()] = value.strip()
    code = int(status[1]) if len(status) > 1 and status[1].isdigit() else 0
    if code != 101:
        sock.close()
        raise Refused(code)
    expected = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
    if headers.get("sec-websocket-accept") != expected:
        sock.close()
        raise ConnectionError("握手校验失败")
    return conn


# ---- 后台线程 -------------------------------------------------------------------------------------------

def _token(root):
    acc = cloudaccount.account(root)
    if not acc:
        return None, None
    if acc.get("access_until", 0) <= time.time():
        acc = cloudaccount._refresh(root, acc.get("access_token"))
    return acc["server"], acc["access_token"]


def _answer(root, conn, message):
    ok, content = mcp_tools.run(root, str(message.get("tool") or ""), message.get("arguments") or {})
    reply = {"type": "result", "id": message.get("id"), "ok": ok}
    reply["content" if ok else "error"] = content
    conn.send(json.dumps(reply, ensure_ascii=False))
    _set(calls=state()["calls"] + 1, last_call=time.strftime("%Y-%m-%d %H:%M"))


def _session(root, stop):
    """连一次，直到断开。返回多久后再连（秒）。"""
    server, token = _token(root)
    if not server:
        _set(connected=False, error="请先登录超级清单账号")
        return 30
    gate = account_gate.status(root)
    if not gate.get("allowed"):   # 本机资料还没确认归属当前账号、或属于别的账号：和页面一样不给任何内容
        _set(connected=False, error=gate.get("message"))
        return 60
    try:
        conn = connect(_link_url(server), token)
    except Refused as exc:
        if exc.status == 401:
            cloudaccount._refresh(root, token)   # 凭证过期：换一个再连
            return 1
        _set(connected=False, error="服务器上没有打开允许 AI 访问" if exc.status == 403 else "暂时连不上超级清单服务器")
        return 60 if exc.status == 403 else 20
    _SOCKET["current"] = conn.sock
    conn.sock.settimeout(30)   # 一帧读到一半卡住时不会永远等
    _set(connected=True, since=time.strftime("%Y-%m-%d %H:%M"), error=None)
    quiet = checked = time.monotonic()
    try:
        while not stop.is_set() and enabled(root):
            if time.monotonic() - checked > 60:   # 退出登录、换了账号：断开
                checked = time.monotonic()
                if not account_gate.allowed(root):
                    _set(connected=False, error="账号状态已变，已断开")
                    return 60
            if not conn.ready(5):
                if time.monotonic() - quiet > 25:   # 保活
                    conn.send(b"", op=9)
                    quiet = time.monotonic()
                continue
            message = conn.receive()
            quiet = time.monotonic()
            if isinstance(message, tuple):
                off = message[1] == 4003
                _set(connected=False, error="服务器上已关闭允许 AI 访问" if off else None)
                return 60 if off else 2
            try:
                data = json.loads(message)
            except ValueError:
                continue
            if isinstance(data, dict) and data.get("type") == "call":
                if stop.is_set() or not account_gate.allowed(root):
                    return 0
                _answer(root, conn, data)   # 只读查询都很快，按顺序在这个线程里答
        return 0
    except (OSError, ConnectionError, ValueError):
        return 3
    finally:
        _drop_socket()
        _set(connected=False, since=None)


def loop(root, stop):
    """listen 里的后台线程：开关打开就保持连接，断了按退避重连；关掉就不连。"""
    backoff = 2
    while not stop.is_set():
        try:
            if not enabled(root):
                if thread.setting(root, PENDING_OFF, False):
                    try:
                        cloudaccount.call(root, "PUT", "/v1/mcp/access", {"enabled": False})
                        thread.set_setting(root, PENDING_OFF, False)
                    except cloudaccount.CloudError:
                        pass
                _set(connected=False, error=None)
                _WAKE.wait(60)
                _WAKE.clear()
                continue
            wait = _session(root, stop)
        except cloudaccount.CloudError as exc:
            _set(connected=False, error=exc.message)
            wait = 20
        except Exception:
            _set(connected=False, error="连接出错，稍后自动重试")
            wait = 20
        if wait == 0:
            backoff = 2
            continue
        pause = wait if wait >= 20 else backoff
        backoff = min(backoff * 2, 120)
        _WAKE.wait(pause)
        _WAKE.clear()
