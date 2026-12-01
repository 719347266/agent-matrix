# 远程 MCP

外部 AI（ChatGPT、Claude、豆包等）用一个网址只读查本人的超级清单。数据仍只在本人电脑上：AI 的每次查询经账号服务转给本人在线的电脑，电脑查完再回给 AI。服务器只在内存里转交，不落盘、不记录内容。

## 组成

| 部分 | 位置 | 说明 |
| --- | --- | --- |
| 授权服务器 | `superlist_cloud/mcp_oauth.py` | OAuth 2.1 + PKCE（S256），动态注册（RFC 7591），受保护资源元数据（RFC 9728），授权服务器元数据（RFC 8414），撤销（RFC 7009）。授权页用超级清单账号登录（邮箱验证码；服务器配了网页 Apple 登录时也显示 Apple），只认已有账号 |
| MCP 端点 | `superlist_cloud/mcp_server.py` | Streamable HTTP，无会话：`POST /mcp` 收 JSON-RPC，`GET`/`DELETE` 返回 405。工具清单固定在服务器上，全部 `readOnlyHint` |
| 转发 | `superlist_cloud/mcp_hub.py` | 电脑用设备登录凭证连 `WS /v1/mcp/link`；服务器把 `tools/call` 转给该账号最近连上的电脑。另有电脑端用的 `GET/PUT /v1/mcp/access`、`POST /v1/mcp/tokens`、`DELETE /v1/mcp/grants/{id}` |
| 电脑端 | `src/agent_matrix/mcp_tools.py`、`mcp_link.py` | 只读工具；长连接只在「允许 AI 访问」打开且账号门禁放行时才连 |

## 保存什么

`mcp_access`（开关）、`mcp_clients`（注册的客户端，密钥只存摘要）、`mcp_requests`（10 分钟内的授权页）、`mcp_grants`（每个客户端或个人令牌一份授权）、`mcp_codes`（5 分钟授权码）、`mcp_tokens`（令牌摘要：访问 60 分钟、刷新 30 天轮换、个人令牌 365 天）。维护任务删除过期记录、撤销满 30 天的授权和 30 天没被用上的客户端。

日志只有 `MCP 调用 client=… tool=… ms=… bytes=… result=…`，不含参数和返回内容。

## 限制

- 每份授权每分钟 60 次调用，每个账号同时最多 4 个查询，每次 25 秒超时。
- 参数最多 8KB；电脑端把结果压到 75KB 以内（uvicorn `--ws-max-size 90000`）。
- 客户端注册每 IP 每小时 30 次；授权页的邮箱验证码与登录共用每邮箱每小时的发送上限。
- 连接表在进程内存里：只能单进程运行（现在的 systemd 配置就是单进程）。

## 开关与撤销

电脑端关掉「允许 AI 访问」：本机立刻断开，服务器把开关置为关、撤销该账号所有授权和令牌、断开所有电脑连接。服务器连不上时电脑端记下来，联网后自动补撤。单个授权可以在电脑端逐个撤销。

## 部署

1. 阿里云 DNS 只新增一条 A 记录：`mcp.hyperlist.top → 43.163.92.46`。
2. `/etc/superlist/sg.env` 加 `CLOUD_MCP_PUBLIC_URL=https://mcp.hyperlist.top`（不设则所有 MCP 路由返回 404，电脑端设置页也不显示这一块）。
3. 新版本启动时 `alembic upgrade head` 建 `0008` 的六张表。
4. nginx 新增站点（证书用 Let's Encrypt webroot，与官网相同做法）：

```nginx
server {
    listen 80;
    server_name mcp.hyperlist.top;
    access_log off;
    location ^~ /.well-known/acme-challenge/ { root /var/lib/superlist-acme; }
    location / { return 301 https://mcp.hyperlist.top$request_uri; }
}
server {
    listen 443 ssl;
    server_name mcp.hyperlist.top;
    ssl_certificate /etc/letsencrypt/live/mcp.hyperlist.top/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/mcp.hyperlist.top/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;
    access_log off;
    client_max_body_size 64k;
    location ~ ^/(mcp|oauth/[a-z/]+|\.well-known/(oauth-protected-resource|oauth-authorization-server)(/mcp)?|\.well-known/openid-configuration)$ {
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto https;
        proxy_buffering off;
        proxy_read_timeout 60s;
        proxy_pass http://127.0.0.1:8000;
    }
    location / { return 404; }
}
```

电脑的长连接走已有的 `sg.hyperlist.top/v1/`（已支持 WebSocket 升级；uvicorn 每 20 秒 ping，不会触发 90 秒读超时）。
