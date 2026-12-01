"""远程 MCP 端点（Streamable HTTP，无会话）：外部 AI 只读查本人的超级清单。

每个请求都要带授权令牌；工具调用转给本人在线的电脑（mcp_hub），电脑查完再回给 AI。工具清单固定在服务器上，
电脑离线时 AI 也能看到有哪些工具，调用时会收到「电脑端未运行」的说明。
"""

import json
import logging
import time

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from .mcp_hub import McpCallError, hub_of
from .mcp_oauth import CORS, bearer, resource_metadata_url

router = APIRouter(tags=["远程 MCP"])
log = logging.getLogger("superlist.mcp")

VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
ARGUMENT_BYTES = 8192
INSTRUCTIONS = (
    "这是本人在超级清单（Hyper List）里的待办事项、项目、联系人和会议，只读。"
    "想知道最近要做什么先用 upcoming 或 search_items，再用 get_item 看一件事的详情和对话；"
    "问到某个人或客户用 search_contacts / get_contact；问到会议用 recent_meetings。"
    "数据实时从本人的电脑读取，电脑需要开着。不要声称做了任何修改，这些工具都不能修改数据。"
)

READ_ONLY = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}
STATUSES = ["待确认", "未开始", "进行中", "卡住", "待验收", "完成", "取消"]

TOOLS = [
    {
        "name": "upcoming",
        "title": "近期待办",
        "description": "近期要做的事：已过期和接下来几天到期的事项、正在等别人回复的事。适合回答「我最近要做什么」。",
        "inputSchema": {"type": "object", "properties": {
            "days": {"type": "integer", "minimum": 1, "maximum": 30, "default": 7, "description": "往后看几天"},
        }, "additionalProperties": False},
    },
    {
        "name": "search_items",
        "title": "查事项",
        "description": "按关键词、状态、项目、人、归属查事项。默认只看没结束的（不含完成和取消）。返回编号、标题、状态、执行方、项目或客户、截止日。",
        "inputSchema": {"type": "object", "properties": {
            "keyword": {"type": "string", "maxLength": 100, "description": "标题、下一步、原话里包含的词"},
            "status": {"type": "array", "items": {"type": "string", "enum": STATUSES}, "description": "只看这些状态；不填为所有未结束的"},
            "include_closed": {"type": "boolean", "default": False, "description": "是否包含已完成和已取消"},
            "project": {"type": "string", "maxLength": 80, "description": "项目名，部分匹配"},
            "person": {"type": "string", "maxLength": 80, "description": "相关的人或客户名"},
            "category": {"type": "string", "enum": ["project", "daily", "client", "personal"],
                         "description": "归属：项目工作、日常工作、客户、个人生活"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 20},
        }, "additionalProperties": False},
    },
    {
        "name": "get_item",
        "title": "看事项详情",
        "description": "一件事的详情：完成标准、进度、卡点、下一步、来源原话、交付摘要，以及这件事对话里最近的记录。",
        "inputSchema": {"type": "object", "properties": {
            "number": {"type": "integer", "minimum": 1, "description": "事项编号（search_items 返回的 number）"},
            "messages": {"type": "integer", "minimum": 0, "maximum": 40, "default": 15, "description": "带上最近几条对话"},
        }, "required": ["number"], "additionalProperties": False},
    },
    {
        "name": "list_projects",
        "title": "项目列表",
        "description": "所有项目，以及每个项目里没结束的事项数。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "search_contacts",
        "title": "查联系人",
        "description": "按名字或备注查联系人和客户。返回称呼、类型（客户/同事/好友）、最近往来时间和本人写的备注。",
        "inputSchema": {"type": "object", "properties": {
            "keyword": {"type": "string", "maxLength": 80},
            "kind": {"type": "string", "enum": ["客户", "同事", "好友"]},
            "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 20},
        }, "additionalProperties": False},
    },
    {
        "name": "get_contact",
        "title": "看联系人背景",
        "description": "一个人或客户的背景：小清对他的了解、本人备注、重要日子、和他有关的未结束事项、最近一起开的会。",
        "inputSchema": {"type": "object", "properties": {
            "name": {"type": "string", "minLength": 1, "maxLength": 80},
        }, "required": ["name"], "additionalProperties": False},
    },
    {
        "name": "recent_meetings",
        "title": "最近的会议",
        "description": "最近的会议：主题、时间、参会人，以及会上的决定和待办。",
        "inputSchema": {"type": "object", "properties": {
            "days": {"type": "integer", "minimum": 1, "maximum": 90, "default": 14},
            "keyword": {"type": "string", "maxLength": 80},
            "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 10},
        }, "additionalProperties": False},
    },
]
for tool in TOOLS:
    tool["annotations"] = {"title": tool["title"], **READ_ONLY}
NAMES = {t["name"] for t in TOOLS}


def unauthorized(settings, error="invalid_token"):
    value = f'Bearer resource_metadata="{resource_metadata_url(settings)}", error="{error}", scope="superlist:read"'
    if error is None:
        value = f'Bearer resource_metadata="{resource_metadata_url(settings)}", scope="superlist:read"'
    return JSONResponse(
        {"jsonrpc": "2.0", "id": None, "error": {"code": -32001, "message": "需要超级清单授权"}},
        status_code=401,
        headers={**CORS, "WWW-Authenticate": value},
    )


def check(request, token):
    with request.app.state.sessions.begin() as db:
        return bearer(db, request.app.state.settings, token)


def rpc_error(msg_id, code, message):
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def tool_error(text):
    return {"content": [{"type": "text", "text": text}], "isError": True}


@router.post("/mcp", include_in_schema=False)
async def endpoint(request: Request):
    settings = request.app.state.settings
    if not settings.mcp_public_url:
        return JSONResponse({"error": {"code": "MCP_DISABLED", "message": "此部署没有开放远程 MCP"}}, status_code=404)
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return unauthorized(settings, None)
    grant = await run_in_threadpool(check, request, token.strip())
    if not grant:
        return unauthorized(settings)
    version = request.headers.get("mcp-protocol-version")
    if version and version not in VERSIONS:
        return JSONResponse(rpc_error(None, -32600, "不支持的 MCP 协议版本"), status_code=400, headers=CORS)
    try:
        payload = json.loads(await request.body())
    except (ValueError, UnicodeError):
        return JSONResponse(rpc_error(None, -32700, "请求不是有效的 JSON"), status_code=400, headers=CORS)
    batch = isinstance(payload, list)
    messages = payload if batch else [payload]
    if not messages or len(messages) > 20:
        return JSONResponse(rpc_error(None, -32600, "请求为空或条目过多"), status_code=400, headers=CORS)
    answers = []
    for message in messages:
        answer = await handle(request, grant, message, version)
        if answer is not None:
            answers.append(answer)
    if not answers:
        return Response(status_code=202, headers=CORS)
    return JSONResponse(answers if batch else answers[0], headers=CORS)


@router.get("/mcp", include_in_schema=False)
@router.delete("/mcp", include_in_schema=False)
def no_stream(request: Request):
    # 无会话、不推送：按规范用 405 说明不提供服务器推送流。
    return Response(status_code=405, headers={**CORS, "Allow": "POST"})


async def handle(request, grant, message, version):
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return rpc_error(None, -32600, "不是有效的 JSON-RPC 2.0 消息")
    method, msg_id = message.get("method"), message.get("id")
    if method is None:
        return None   # 客户端回给服务器的响应：本服务不发请求，忽略
    if "id" not in message:
        return None   # 通知（例如 notifications/initialized）
    params = message.get("params") if isinstance(message.get("params"), dict) else {}
    if method == "initialize":
        asked = params.get("protocolVersion")
        return {"jsonrpc": "2.0", "id": msg_id, "result": {
            "protocolVersion": asked if asked in VERSIONS else VERSIONS[0],
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "hyperlist", "title": "超级清单 Hyper List", "version": "1.0.0"},
            "instructions": INSTRUCTIONS,
        }}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}}
    if method in {"resources/list", "resources/templates/list", "prompts/list"}:
        key = {"resources/list": "resources", "resources/templates/list": "resourceTemplates", "prompts/list": "prompts"}[method]
        return {"jsonrpc": "2.0", "id": msg_id, "result": {key: []}}
    if method != "tools/call":
        return rpc_error(msg_id, -32601, "不支持这个方法")
    name, arguments = params.get("name"), params.get("arguments") or {}
    if name not in NAMES:
        return rpc_error(msg_id, -32602, "没有这个工具")
    if not isinstance(arguments, dict) or len(json.dumps(arguments, ensure_ascii=False).encode()) > ARGUMENT_BYTES:
        return rpc_error(msg_id, -32602, "参数格式不正确或过长")
    return {"jsonrpc": "2.0", "id": msg_id, "result": await call(request, grant, name, arguments, version)}


async def call(request, grant, name, arguments, version):
    settings = request.app.state.settings
    grant_id, user_id, label = grant
    started = time.monotonic()
    size, outcome = 0, "ok"
    try:
        reply, size = await hub_of(request.app).call(user_id, grant_id, name, arguments, settings)
        if not reply.get("ok"):
            outcome = "tool-error"
            return tool_error(str(reply.get("error") or "电脑端没能完成这次查询。")[:500])
        data = reply.get("content")
        text = json.dumps(data, ensure_ascii=False)
        result = {"content": [{"type": "text", "text": text}], "isError": False}
        if isinstance(data, dict) and (version or "") >= "2025-06-18":
            result["structuredContent"] = data
        return result
    except McpCallError as exc:
        outcome = exc.outcome
        return tool_error(exc.message)
    finally:
        # 只记客户端、工具、耗时、大小和结果类型；不记参数和返回内容。
        log.info("MCP 调用 client=%s tool=%s ms=%d bytes=%d result=%s", label, name,
                 int((time.monotonic() - started) * 1000), size, outcome)
