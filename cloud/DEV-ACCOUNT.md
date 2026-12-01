# 开发者账号（专用密码账号）

给产品开发和验收用的「全能」账号：Mac、Windows、源码版共用，Pro 全部功能（微信来源、不限来源种类和件数、远程 MCP）。

- 登录名固定为 `dev@hyperlist.top`（`superlist_cloud/dedicated.py` 的 `LOGIN_NAME`）。这个地址不收信，只能用专用密码登录；对它要验证码时，服务器和普通地址一样回「已发送」，但不生成也不发出验证码，也不说明原因。
- 只有一个专用账号位。密码只在开通或轮换时从标准输入给一次；数据库只存带随机盐的 scrypt 校验值，服务器上不留明文。
- 这个入口不对外公开：正式安装包、公开登录方式列表（`/v1/auth/methods`）和公开授权页上都没有它，任何页面也不链接它。两处入口共用每小时 20 次的失败限频，授权页另受每 IP 每分钟的登录限频。

## 在哪里登录

**桌面端（只在开发版）。** 密码登录的代码只在源码里（`src/agent_matrix/devlogin.py`、`app/ui/devlogin.js`），打包时
`tools/protect.py` 删掉这两个文件，并检查包里没有「专用账号」字样和 `password_login`、`/v1/auth/password` 调用，有就不让打包
（`tools/package.py` 挂载 dmg 后再查一遍）。从源码运行时还要打开开关，登录页才出现「使用专用账号登录」：

- 启动前设环境变量 `SUPERLIST_DEV_LOGIN=1`；或者
- 在这份源码版的数据目录（`XINXIANG_HOME`）里放一个空文件 `dev-login`，用完删掉。

**外部 AI 的授权页（不公开的地址）。** 公开授权页 `/oauth/authorize` 只有 Apple 和邮箱验证码（Apple 开通时）。开发者账号测外部 AI 授权时：

1. 照常在外部 AI（Claude、ChatGPT 等）里添加超级清单的远程 MCP，浏览器会打开 `https://mcp.hyperlist.top/oauth/authorize?…`；
2. 在地址栏里把路径 `/oauth/authorize?` 改成 `/oauth/authorize/developer?`，问号后面的参数原样保留，回车；
3. 页面下方多出「专用账号 / 密码」，输入 `dev@hyperlist.top` 和密码，进入同意页后点允许。

这个地址和公开授权页走同一个授权请求，只是多显示密码登录；服务器没开通专用账号时它也不显示。不要把这个地址写进任何公开页面、帮助文档或回复里。

## 生产服务器上的命令（root，`superlist-sg`）

先定义一个运行函数：以服务账号身份、读同一份环境变量，在当前发布目录里执行，不在命令行上出现密码。

```bash
R=$(dirname "$(systemctl show -p WorkingDirectory --value superlist-sg-api)")
dev() { systemd-run --quiet --wait --pipe --collect --uid=superlist --gid=superlist \
          -p EnvironmentFile=/etc/superlist/sg.env -p WorkingDirectory="$R/cloud" \
          --setenv=PYTHONPATH="$R/cloud" "$R/venv/bin/python" -m superlist_cloud.dedicated "$@"; }
```

一键吊销（立刻生效：所有登录被踢下线、Pro 关闭、它授权给外部 AI 的访问全部作废、「允许 AI 访问」关闭）：

```bash
dev revoke
```

开通（Pro 10 年）。随机密码只在屏幕上显示这一次，不写文件：

```bash
python3 -c 'import secrets; print(secrets.token_urlsafe(32))' | tee /dev/tty | dev provision --years 10
```

换密码（现有登录全部失效，外部 AI 授权作废，Pro 不变）：

```bash
python3 -c 'import secrets; print(secrets.token_urlsafe(32))' | tee /dev/tty | dev rotate
```

吊销后想重新启用：`dev provision --years 10`（会给一个新密码）。查看会员状态：把上面函数里的 `-m superlist_cloud.dedicated` 换成 `-m superlist_cloud.cli show <账号 ID>`（账号 ID 是开通命令最后打印的那一串）。
