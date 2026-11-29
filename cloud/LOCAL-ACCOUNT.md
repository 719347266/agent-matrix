# 本机账号服务（127.0.0.1:48020）部署说明

用户 Mac 上的真实账号服务由 LaunchAgent `com.superlist.account-local` 运行，**不依赖开发树**：

| 项 | 位置 |
|---|---|
| 解释器与依赖 | `~/Library/Application Support/Superlist/AccountService/venv`（由 `.worktrees/live/cloud/requirements.lock.txt` 安装，非可编辑安装） |
| 代码 | `PYTHONPATH=.worktrees/live/cloud`（与桌面版 live 同一个 commit） |
| 环境变量 | `~/Library/Application Support/Superlist/AccountService/local.env`（权限 600，含 Apple、SMTP、签名密钥；不入 git） |
| 数据库 | 同目录 `accounts.db`（SQLite） |
| 日志 | 同目录 `service.log` |
| plist | `~/Library/LaunchAgents/com.superlist.account-local.plist`（切换前备份在 AccountService 目录 `*.plist.bak-时间戳`） |

升级代码：先把 live 树切到新提交，再 `launchctl kickstart -k gui/$(id -u)/com.superlist.account-local`。
依赖变化时：`"$D/venv/bin/pip" install -r .worktrees/live/cloud/requirements.lock.txt` 后重启。
开发树里的任何改动、重启都不会影响这个服务。

读回：`curl 127.0.0.1:48020/health`、`curl 127.0.0.1:48020/v1/auth/methods`。

管理命令（见 cli.py）在同一环境下运行：

    D="$HOME/Library/Application Support/Superlist/AccountService"
    cd "$D" && set -a && . ./local.env && set +a
    PYTHONPATH=/path/to/.worktrees/live/cloud "$D/venv/bin/python" -m superlist_cloud.cli <命令>
