"""远程 MCP 的转发：本人的电脑主动连上来（WebSocket 长连接，电脑不开入站端口），服务器把 AI 的工具调用转给它，再把结果回给 AI。

内容只在内存里过一下就转走：不落盘、不写日志。日志只记客户端名称、工具名、耗时和大小。
单进程部署（uvicorn 不开多 worker），连接表放在内存里。
"""

import asyncio

import anyio
import json
import logging
import time
import uuid
from collections import deque

from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket
from pydantic import Field
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool
from starlette.websockets import WebSocketDisconnect

from .common import fail, iso
from .db import get_db
from .models import McpAccess, McpGrant, now
from .schemas import Strict
from .security import bound, token_auth

router = APIRouter(prefix="/v1/mcp", tags=["远程 MCP"])
log = logging.getLogger("superlist.mcp")
CHECK_SECONDS = 60

OFFLINE = ("超级清单电脑端未运行或没有联网，暂时查不到数据。请打开装有超级清单的电脑，"
           "确认已登录并在「设置 → 数据接入」里打开了「允许 AI 访问」，然后再试。")


class McpCallError(Exception):
    def __init__(self, outcome, message):
        super().__init__(message)
        self.outcome, self.message = outcome, message


class Link:
    def __init__(self, ws, user_id, device_id):
        self.ws, self.user_id, self.device_id = ws, user_id, device_id
        self.connected_at = time.monotonic()
        self.pending = {}
        self.send_lock = asyncio.Lock()


class Hub:
    def __init__(self):
        self.links = {}      # user_id -> [Link]，最新连上的在最后
        self.recent = {}     # grant_id -> deque[调用时刻]
        self.inflight = {}   # user_id -> 进行中的调用数

    def online(self, user_id):
        return bool(self.links.get(user_id))

    def add(self, link):
        self.links.setdefault(link.user_id, []).append(link)

    def remove(self, link):
        group = self.links.get(link.user_id) or []
        if link in group:
            group.remove(link)
        if not group:
            self.links.pop(link.user_id, None)
        for future in link.pending.values():
            if not future.done():
                future.set_exception(McpCallError("offline", OFFLINE))
        link.pending.clear()

    async def close_user(self, user_id, reason="已关闭允许 AI 访问"):
        for link in list(self.links.get(user_id) or []):
            self.remove(link)
            try:
                await link.ws.close(code=4003, reason=reason)
            except Exception:
                pass

    def allow(self, grant_id, user_id, settings):
        current = time.monotonic()
        window = self.recent.setdefault(grant_id, deque())
        while window and current - window[0] > 60:
            window.popleft()
        if len(window) >= settings.mcp_calls_per_minute:
            raise McpCallError("rate", "调用太频繁，请一分钟后再试。")
        if self.inflight.get(user_id, 0) >= settings.mcp_inflight:
            raise McpCallError("busy", "同时进行的查询太多，请稍后再试。")
        window.append(current)

    async def call(self, user_id, grant_id, tool, arguments, settings):
        self.allow(grant_id, user_id, settings)
        group = self.links.get(user_id)
        if not group:
            raise McpCallError("offline", OFFLINE)
        link = group[-1]
        call_id = uuid.uuid4().hex
        future = asyncio.get_running_loop().create_future()
        link.pending[call_id] = future
        self.inflight[user_id] = self.inflight.get(user_id, 0) + 1
        try:
            async with link.send_lock:
                await link.ws.send_text(json.dumps({"type": "call", "id": call_id, "tool": tool, "arguments": arguments},
                                                   ensure_ascii=False))
            return await asyncio.wait_for(future, settings.mcp_call_seconds)
        except TimeoutError:
            raise McpCallError("timeout", "超级清单电脑端没有及时回应，请稍后再试。") from None
        except McpCallError:
            raise
        except Exception:
            raise McpCallError("offline", OFFLINE) from None
        finally:
            link.pending.pop(call_id, None)
            self.inflight[user_id] = max(0, self.inflight.get(user_id, 1) - 1)


def hub_of(app):
    if not hasattr(app.state, "mcp_hub"):
        app.state.mcp_hub = Hub()
    return app.state.mcp_hub


# ---- 电脑端：长连接 -------------------------------------------------------------------------------------------

def link_check(state, token):
    """连接和每分钟复查：登录仍有效、是电脑、本人仍开着「允许 AI 访问」。"""
    with state.sessions.begin() as db:
        auth = token_auth(db, state, token)
        if not auth.device or auth.device.kind != "desktop":
            fail(403, "DESKTOP_REQUIRED", "只有登录的电脑可以连接")
        access = db.get(McpAccess, auth.user.id)
        if not access or not access.enabled or auth.user.deletion_at:
            fail(403, "MCP_OFF", "还没有打开允许 AI 访问")
        return auth.user.id, auth.device.id


@router.websocket("/link")
async def link(ws: WebSocket):
    settings = ws.app.state.settings
    header = ws.headers.get("authorization", "").split()
    token = header[1] if len(header) == 2 and header[0].lower() == "bearer" else ""
    if ws.query_params or not settings.mcp_public_url:
        await ws.close(code=1008, reason="请求方式不正确")
        return
    try:
        user_id, device_id = await run_in_threadpool(link_check, ws.app.state, token)
    except HTTPException as exc:
        await ws.close(code=4001 if exc.status_code == 401 else 4003, reason=exc.detail["code"])
        return
    await ws.accept()
    hub = hub_of(ws.app)
    current = Link(ws, user_id, device_id)
    hub.add(current)
    limit = settings.mcp_result_bytes + 4096
    checked = time.monotonic()
    try:
        await ws.send_text(json.dumps({"type": "ready"}))
        while True:
            try:
                frame = await asyncio.wait_for(ws.receive_text(), timeout=15)
            except TimeoutError:
                frame = None
            if time.monotonic() - checked > CHECK_SECONDS:
                checked = time.monotonic()
                try:
                    await run_in_threadpool(link_check, ws.app.state, token)
                except HTTPException as exc:
                    await ws.close(code=4001 if exc.status_code == 401 else 4003, reason=exc.detail["code"])
                    return
            if frame is None:
                continue
            if len(frame.encode()) > limit:
                await ws.close(code=1009, reason="结果过大")
                return
            try:
                message = json.loads(frame)
            except ValueError:
                continue
            if not isinstance(message, dict):
                continue
            if message.get("type") == "ping":
                async with current.send_lock:
                    await ws.send_text(json.dumps({"type": "pong"}))
                continue
            if message.get("type") != "result":
                continue
            future = current.pending.get(str(message.get("id") or ""))
            if future and not future.done():
                future.set_result((message, len(frame.encode())))
    except WebSocketDisconnect:
        pass
    except RuntimeError:
        pass   # 已被关闭（例如本人关掉了开关）
    finally:
        hub.remove(current)


# ---- 电脑端：开关、授权列表、个人访问令牌 ----------------------------------------------------------------------

class AccessChange(Strict):
    enabled: bool


class TokenRequest(Strict):
    label: str = Field(default="个人访问令牌", min_length=1, max_length=60)


def desktop(auth):
    if auth.device.kind != "desktop":
        fail(403, "DESKTOP_REQUIRED", "请在登录的电脑上设置")
    return auth


def view(request, db, user_id):
    from .mcp_oauth import resource
    access = db.get(McpAccess, user_id)
    grants = db.scalars(
        select(McpGrant).where(McpGrant.user_id == user_id, McpGrant.revoked_at.is_(None)).order_by(McpGrant.created_at)
    )
    return {
        "enabled": bool(access and access.enabled),
        "resource": resource(request.app.state.settings),
        "online": hub_of(request.app).online(user_id),
        "grants": [
            {"id": g.id, "kind": g.kind, "label": g.label, "created_at": iso(g.created_at), "last_used_at": iso(g.last_used_at)}
            for g in grants
        ],
    }


@router.get("/access")
def access(request: Request, auth=Depends(bound), db=Depends(get_db)):
    return view(request, db, desktop(auth).user.id)


@router.put("/access")
def change(body: AccessChange, request: Request, auth=Depends(bound), db=Depends(get_db)):
    from .mcp_oauth import revoke_all
    desktop(auth)
    user_id = auth.user.id
    if body.enabled and auth.user.deletion_at:
        fail(403, "ACCOUNT_CLOSING", "账号正在注销冷静期，不能打开允许 AI 访问")
    row = db.get(McpAccess, user_id)
    if not row:
        row = McpAccess(user_id=user_id, enabled=False)
        db.add(row)
    row.enabled, row.updated_at = body.enabled, now()
    if not body.enabled:
        revoke_all(db, user_id)   # 关闭即全部失效：以后要用得重新授权
    # 先提交再断开电脑的连接，免得电脑立刻重连时还读到旧的开关。
    db.commit()
    if not body.enabled:
        anyio.from_thread.run(hub_of(request.app).close_user, user_id)
    log.info("MCP 开关 enabled=%s", body.enabled)
    return view(request, db, user_id)


@router.post("/tokens")
def create_token(body: TokenRequest, request: Request, auth=Depends(bound), db=Depends(get_db)):
    from .mcp_oauth import issue_pat
    desktop(auth)
    access = db.get(McpAccess, auth.user.id)
    if not access or not access.enabled:
        fail(409, "MCP_OFF", "请先打开允许 AI 访问")
    count = db.scalar(
        select(McpGrant.id).where(McpGrant.user_id == auth.user.id, McpGrant.kind == "pat", McpGrant.revoked_at.is_(None)).limit(1).offset(19)
    )
    if count:
        fail(409, "TOKEN_LIMIT", "个人访问令牌最多 20 个，请先撤销不用的")
    token, grant = issue_pat(db, request.app.state.settings, auth.user.id, " ".join(body.label.split()))
    return {"token": token, "grant": {"id": grant.id, "kind": "pat", "label": grant.label, "created_at": iso(grant.created_at),
                                      "last_used_at": None}}


@router.delete("/grants/{grant_id}")
def revoke(grant_id: str, request: Request, auth=Depends(bound), db=Depends(get_db)):
    from .mcp_oauth import revoke_grant
    desktop(auth)
    grant = db.get(McpGrant, grant_id)
    if not grant or grant.user_id != auth.user.id:
        fail(404, "NOT_FOUND", "没有找到这个授权，请刷新后重试")
    revoke_grant(db, grant)
    return {"message": "已撤销"}

