# 开发者账号（专用密码账号）

给产品开发和验收用的「全能」账号：Mac、Windows、源码版共用，Pro 全部功能（微信来源、不限来源种类和件数、远程 MCP）。

- 登录名固定为 `dev@hyperlist.top`（`superlist_cloud/dedicated.py` 的 `LOGIN_NAME`）。这个地址不收信，也不能用邮箱验证码登录，只能用专用密码。
- 只有一个专用账号位。密码只在开通或轮换时从标准输入给一次；数据库只存带随机盐的 scrypt 校验值，服务器上不留明文。
- 桌面端登录页在服务器开通了专用账号时显示「使用专用账号登录」；远程 MCP 授权页同样多出这一项。两处共用每小时 20 次的失败限频，授权页另受每 IP 每分钟的登录限频。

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
