# 超级清单账号、权益与端到端加密中转

Python 3.12+、FastAPI、SQLAlchemy 2、Alembic、PostgreSQL。SQLite 可用于开发。用户电脑保存事项、联系人、会议、附件和来源凭据，已有的飞书多维表格 / Notion 备份仍由用户自己的电脑管理。云端保存账号及登录身份、设备和推送登记、会员订阅、AI 点数、额度 HMAC、配对指纹及短时间待领取的密文。

[接口与线协议](API.md) · [登录与平台申请清单](LOGIN.md) · [验证结果](VERIFICATION.md)

## 本地运行

从仓库根目录执行，使用独立开发数据库：

```bash
cd cloud
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.lock.txt
.venv/bin/pip install --no-deps -e .
export CLOUD_DATABASE_URL=sqlite:///./data/dev.db
.venv/bin/alembic upgrade head
.venv/bin/uvicorn superlist_cloud.main:create_app --factory --host 127.0.0.1 --port 8000 --no-proxy-headers --no-access-log --ws-max-size 90000
```

健康检查 `curl --fail http://127.0.0.1:8000/health`。

本机看电脑版界面时，可改用带平台登录替身的工厂 `superlist_cloud.dev_preview:create_app`（同样加 `--factory`）。它只能在 `CLOUD_ENVIRONMENT=development` 下启动，钉钉、飞书、企业微信、Google、Apple 的授权页由本服务自己出，只能以虚构身份授权，之后走与正式平台相同的回调和领取流程。正式部署不要使用。电脑版在 config.yaml 中用 `cloud_cn_url` / `cloud_global_url` 指向国内、海外服务，只接受 HTTPS 或本机地址。另开终端在同一目录用相同的数据库配置启动 `.venv/bin/python -m superlist_cloud.maintenance_runner`。维护进程每 30 秒清除过期数据。开机、恢复备份或维护进程中断后应先执行一次 `superlist-cloud maintain`，监控维护进程存活与积压到期行数。

国内默认钉钉、飞书、企业微信、本机号码和扫码，海外默认 Google、Apple 和扫码。邮箱验证码登录由 `CLOUD_EMAIL_LOGIN_ENABLED=true` 打开，发信走 SMTP：`CLOUD_SMTP_HOST`、`CLOUD_SMTP_PORT`（默认 465，465 用 SSL，其它端口用 STARTTLS，不支持明文 25）、`CLOUD_SMTP_USER`、`CLOUD_SMTP_PASSWORD`、`CLOUD_SMTP_FROM`（如 noreply@mail.hyperlist.replog.top）、`CLOUD_SMTP_FROM_NAME`（默认「超级清单」）。阿里云邮件推送用 smtpdm.aliyun.com:465。开关开着但 SMTP 没配齐时，`/v1/auth/methods` 里 email 的 configured 为 false，发码和登录返回 503「邮箱登录暂未开通」；正式环境不会落到只写日志的开发发信器，开发环境没配 SMTP 时验证码只写开发日志。发信失败只记打码后的邮箱和错误类型，不记验证码，客户端统一收到「验证码发送失败，请稍后再试」。未配置的平台返回中文 503。推送仍须部署方注入适配器。

```bash
.venv/bin/pip install -e '.[test]'
.venv/bin/python -m pytest -q
# 本机临时 PostgreSQL，用户须有创建 schema 的权限；每个用例只在自己的临时 schema 内操作。
CLOUD_TEST_DATABASE_URL='postgresql+psycopg://tester@127.0.0.1:55439/postgres' .venv/bin/python -m pytest -q
```

## 登录期限与限频

| 配置项 | 默认值 | 生效范围 |
|---|---:|---|
| `CLOUD_ACCESS_MINUTES` | 60 分钟 | API 和 WebSocket 访问令牌 |
| `CLOUD_REFRESH_DAYS` | 90 天 | 从每次成功登录或刷新重新起算 |
| `CLOUD_SESSION_MAX_DAYS` | 0（不限） | 正整数表示自登录起固定的最长期限，签发和刷新均受其约束 |
| `CLOUD_DEVICE_PROOF_DAYS` | 30 天 | 登记设备、扫码登记手机、恢复设备或主动轮换时签发 |
| `CLOUD_AUTH_IP_MINUTE_LIMIT` | 60 次/分钟 | 同一来源 IP 的登录请求合计 |
| `CLOUD_AUTH_ACCOUNT_HOUR_LIMIT` | 300 次/小时 | 能识别账号的登录请求跨 IP、设备和方式合计 |
| `CLOUD_PAIR_DEVICE_MINUTE_LIMIT` | 30 次/分钟 | 同一设备的扫码登录及密钥配对操作合计 |
| `CLOUD_FAILURE_LIMIT` / `CLOUD_BAN_MINUTES` | 30 次 / 5 分钟 | 登录按来源 IP、可识别设备的配对按设备累计连续失败 |

只要在 90 天窗口届满前刷新成功，就能继续使用同一会话。客户端应在访问令牌到期时串行刷新，并原子替换两枚令牌、用新令牌重连 WebSocket。上一枚刷新令牌被重复使用时该会话会撤销。电脑离线会员权益凭证另计，最长 7 天。匿名平台授权启动时只能判断 IP，服务端验明身份后才计入账号额度。

升级到 0004 时，仍有效的刷新凭证和设备证明从迁移时起进入新窗口；已经过期或撤销的凭证继续失效。若显式设置会话绝对上限，存量有效会话从迁移时起计算，新会话从登录时起计算。旧部署若显式设置过 `CLOUD_REFRESH_DAYS`，请核对其新含义为滑动刷新天数。

## 业务数据与权益

| 档位 | 接入来源 | 微信 | 每月自动收进 | 价格（plans.json 可配，界面从服务器读取） |
|---|---|---|---|---|
| free | 2 种 | 不可用 | 30 件 | 免费 |
| pro | 不限 | 可用 | 不限 | 月付 ¥29 / 年付 ¥199 |

AI 不限，不按 AI 计量；手机 App 开发中。来源按「种类」计（飞书聊天/任务/会议合起来算 1 个，邮箱、Jira、钉钉、企业微信、Slack、电报各算 1 个，同一来源接多个账号也只算 1 个）。自动收进只计 AI 从来源收进来的新事项（按自然月、所有来源合计），手动新建、并入已有事项、AI 判断已办完不建的都不计。旧的 basic / premium 订阅并入 Pro（到期日不变），迁移见 `migrations/versions/0006_two_plans_and_ledger.py`，每个被并入的账号会在 `membership_ledger` 里留一条 `migrate` 记录；迁移幂等。

## 人工开通（服务端命令，没有 HTTP 接口）

收款在线下完成（微信），在服务器上用命令开通。默认只演练，加 `--yes` 才落库；账号按「账号 ID / 登录邮箱 / Apple 隐藏邮箱」查找，匹配到多个会列出候选并拒绝。

    python -m superlist_cloud.cli show  <账号ID|邮箱>            # 档位、到期、来源数、本月计数、最近 10 条开通记录
    python -m superlist_cloud.cli grant <账号ID|邮箱> --months 1  --note "月付 ¥29 微信收款"  [--yes]   # 月付
    python -m superlist_cloud.cli grant <账号ID|邮箱> --months 12 --note "年付 ¥199 微信收款" [--yes]   # 年付（或 --days 365）
    python -m superlist_cloud.cli grant <账号ID|邮箱> --until 2027-12-31 --note "..." [--yes]
    python -m superlist_cloud.cli revoke <账号ID|邮箱> --note "退款" [--yes]                            # 立即降为免费
    python -m superlist_cloud.cli list [--limit 20]                                                 # 最近开通记录

已有未到期的 Pro 会在原到期日上顺延；`--until` 不会缩短现有到期日（要提前结束用 revoke）。每次落库追加一条 `membership_ledger` 记录（时间、账号、操作、档位、起止、备注、执行者），该表只追加，不可改、不可删（ORM 与数据库触发器双重拦截）。对方客户端下次同步会员即拿到新的签名权益：电脑在运行时约 5 分钟内生效（完整同步每 5 分钟一次）。

本机账号服务（`127.0.0.1:48020`）上运行同一套命令，见 [LOCAL-ACCOUNT.md](LOCAL-ACCOUNT.md)。

新用户 14 天高级试用。默认三档均不限设备，自带 AI 不扣点。平台 AI 点数包独立发放、可叠加，用尽只影响平台 AI。配置文件 `superlist_cloud/plans.json` 管理功能、设备、额度、价格和操作单价。月度赠额默认 0，按计费时区月初重置；点数包按各自到期日处理。默认读写端侧清单都由电脑执行。支付和自动续费尚未接入。

电脑用本账号专有的本地随机密钥对稳定的会话/会议 ID 做分域 HMAC-SHA256。云端凭 64 位小写十六进制摘要去重、计数、80% 提醒，降级后由用户挑选保留的会话。名称、标题、原始 ID 与密钥均保留在电脑。字段、域前缀和多电脑密钥转移约定见 API.md。

手机和电脑各自在设备生成 X25519 密钥，双向扫码认证对端公钥。云端只存指纹，之后按设备投递 ChaCha20-Poly1305 密文。在线使用 WSS，离线最多排队 24 小时，取走即删。查询、指令、回执的种类都放在密文内。服务端能看到路由、时间和大小，无法用数据库中的指纹解密。程序和反代均应关闭中转访问/帧日志；业务日志只记密文大小、时间。回执与断线恢复规则及端侧参考代码见 API.md。

离线权益凭证由 Ed25519 签名，最长 7 天，受订阅/预定降级到期时间限制。客户端固定可信公钥并验证区域、设备、账号、用途和到期时间。离线权益不用于登录或扣点。

## 管理员开通、改档、取消

账号须先注册。登录返回 `user_id`，也可本人调用 `/v1/account` 获取。管理员只在可信服务器终端运行：

```bash
# 默认月付，立即升级；各渠道目前只做记录
.venv/bin/superlist-cloud subscription --user-id USER_ID --plan basic --channel website

# 年付高级，按日历年而非固定 365 天计算周期
.venv/bin/superlist-cloud subscription --user-id USER_ID --plan premium --interval yearly --channel apple

# 降档在当前周期结束生效，不删超额数据
.venv/bin/superlist-cloud subscription --user-id USER_ID --plan basic --channel apple

# 取消在周期结束转免费
.venv/bin/superlist-cloud subscription --user-id USER_ID --plan free --cancel --channel apple

# 人工补偿、内测：支持指定天数、--permanent 长期、--trial 试用
.venv/bin/superlist-cloud subscription --user-id USER_ID --plan premium --days 14 --trial
# 强制提前降档须显式 --immediate；长期订阅无周期末，降档必须用此参数
.venv/bin/superlist-cloud subscription --user-id USER_ID --plan free --immediate

# 任意档位都可独立发点数包；不同发放编号可叠加，同编号不会重复发放
.venv/bin/superlist-cloud credits-grant --user-id USER_ID --request-id PACKAGE_ORDER_ID --credits 1000 --channel admin
# 有效期可指定；默认月底到期，也可 --permanent 永久
.venv/bin/superlist-cloud credits-grant --user-id USER_ID --request-id PACKAGE_ORDER_ID_2 --credits 1000 --expires-at '2027-01-01T00:00:00+08:00'

# 可信后台扣点；同编号、同操作和同数量只扣一次
.venv/bin/superlist-cloud credits-debit --user-id USER_ID --request-id AI_RUN_ID --operation chat --provider hosted
```

Compose 内运行：`docker compose exec api superlist-cloud ...`。本期不自动续费；到期回免费，或执行预定降级。新一轮人工开通从生效时间计算周期，不计算差价。已扣月度点数在升降档时保留，仅改变当月上限；独立包不因升降档而清空。优先扣月度赠送额度，再扣最先到期的包；没有“升降档刷新余额”漏洞。

## 部署到单台云服务器

以下是京东云单台 Linux 的部署说明。国内与海外各自使用一份独立部署，分别设置 `CLOUD_REGION`、`CLOUD_LOGIN_PROFILE`、计费时区、域名、数据库、应用凭据、签名密钥和备份目的地。两地不共享数据库及密钥。本阶段尚未连接部署服务器。

### 主机、SSH 和防火墙

以 Ubuntu LTS 为例，准备 Docker Engine / Compose v2、Nginx、Certbot 及 nginx 插件、fail2ban、unattended-upgrades、age。域名 A/AAAA 应指向该机。保留云控制台的应急登录方式。先创建有 sudo 权限的普通管理员并安装其 SSH 公钥，另开终端验证密钥可登录后再收紧 SSH。

在 `/etc/ssh/sshd_config.d/00-superlist.conf` 设置新的管理端口（例如 22222）、`PermitRootLogin no`、`PasswordAuthentication no`、`KbdInteractiveAuthentication no`、`PubkeyAuthentication yes`。在安全组与主机防火墙先仅向管理员 IP 放行新端口。用 `sshd -t` 和 `sshd -T` 检查生效值，重新加载 ssh 服务；使用 socket 激活的系统同时检查 socket 实际监听端口。验证独立的新端口登录后关闭原 SSH 端口。最后公网只开放 TCP 80/443 和限管理 IP 的新 SSH 端口，IPv4、IPv6 均检查。默认拒绝入站；不向公网开放 5432 或 8000。

打开自动安全更新（Ubuntu 可用 `dpkg-reconfigure -plow unattended-upgrades`），检查 apt 定时器及重启安排。启用 fail2ban 的 sshd jail，配置 `enabled=true`、`backend=systemd`、`port=22222`（换成实际端口），执行 `fail2ban-client status sshd` 确认。系统保持校时。

### Compose 与密钥

将 cloud/ 放入 /opt/superlist/cloud。用 `umask 077` 创建 .env，权限 0600，目录只向管理员开放。用密码管理器生成独立的随机数据库密码、JWT 密钥（各至少 32 字符，Compose 中数据库密码建议随机十六进制），并安全生成 Ed25519 权益签名钥：

```bash
umask 077
superlist-cloud generate-entitlement-key > entitlement.pem
chmod 600 entitlement.pem .env
```

签名私钥 PEM 通过 `CLOUD_ENTITLEMENT_PRIVATE_KEY` 注入，可用字面量 `\n` 表示换行。对签名钥做独立的加密离线备份。严禁将 .env、登录供应商密钥、备份解密密钥提交到仓库。生产必须配置 `CLOUD_ENVIRONMENT=production`、强 `CLOUD_JWT_SECRET`、Ed25519 私钥、HTTPS 公网地址和 PostgreSQL。缺少其中之一 API 拒绝启动。内部扣点服务密钥默认不配置，公网反代拒绝 /internal/。

国内环境示例还需 `CLOUD_REGION=cn`、`CLOUD_LOGIN_PROFILE=cn`、`CLOUD_BILLING_TIMEZONE=Asia/Shanghai`、`CLOUD_PUBLIC_URL=https://list.example.com`。海外分别换成独立区域、global、当地计费时区和域名。生产邮箱默认关闭。登录资料按 LOGIN.md 配置。

```bash
cd /opt/superlist/cloud
docker compose config --quiet
docker compose up --build -d
docker compose ps
curl --fail http://127.0.0.1:8000/health
```

Compose 启动 PostgreSQL、一次性迁移、API 和维护进程。PostgreSQL 禁止 TCP 监听，仅通过本机受限容器间共享的 Unix socket 访问。新数据库使用 SCRAM 本地认证。若复用旧卷，显式检查 pg_hba.conf 的 local 规则，初始化参数只对新卷生效。API 只绑定宿主机回环地址。数据库卷应位于加密磁盘，监控剩余空间、时钟和备份结果。

### Nginx、免费 HTTPS 和 WebSocket

在 Nginx 的 http 上下文加入下列 map。站点 HTTP server 使用实际域名，配置完成后执行 `nginx -t`、加载配置，再执行 `certbot --nginx -d list.example.com --redirect`，检查 `certbot renew --dry-run`、certbot.timer 以及生成的 HTTPS server 块。80 保留给续签和 HTTPS 跳转。

```nginx
map $http_upgrade $superlist_connection {
    default upgrade;
    ''      close;
}
server {
    listen 80;
    server_name list.example.com;
    access_log off;
    error_log /var/log/nginx/superlist-error.log crit;
    client_max_body_size 256k;
    location ^~ /internal/ { return 404; }
    location = /docs { return 404; }
    location = /redoc { return 404; }
    location = /openapi.json { return 404; }
    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $superlist_connection;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_buffering off;
        proxy_read_timeout 90s;
    }
}
```

公网 Nginx 覆盖转发头。以 JSON 数组设置 `CLOUD_TRUSTED_PROXIES`，仅列 API 实际观测的上游固定 IP。宿主机反代进入 Docker 时通常是专用桥接网络的网关，部署时固定该网段并现场核对地址。默认空数组忽略转发头，拒绝星号及网段；Uvicorn 保持 `--no-proxy-headers`，由应用统一校验。维护状态和错误使用指标/状态码观测；禁止代理缓存、帧抓取、SQL 参数、请求正文或带查询串 URL 的日志。账号库逻辑备份需排除下面列出的临时表，不归档中转 WAL、数据盘快照或连接流量；这些介质含已经从业务队列删除的数据页。

### 账号库每日加密备份

在独立恢复机生成 age 密钥，备份机只保留接收方公钥（例如 /etc/superlist/backup-recipients.txt）。备份写入管理员专用目录，脚本和密钥文件权限 0600 或更严，脚本需执行时用 0700。安装下面脚本为 /usr/local/sbin/superlist-backup，每日 cron 触发，例如 `0 3 * * * /usr/local/sbin/superlist-backup`。脚本可在运行中生成事务一致的逻辑快照，明文不落地。

```bash
#!/usr/bin/env bash
set -euo pipefail
umask 077
exec 9>/var/lock/superlist-backup.lock
flock -n 9 || exit 1
cd /opt/superlist/cloud
dir=/var/backups/superlist
install -d -m 0700 "$dir"
out="$dir/account-$(date -u +%Y%m%dT%H%M%SZ).dump.age"
tmp=$(mktemp "$dir/.backup-XXXXXX")
trap 'rm -f "$tmp"' EXIT
docker compose exec -T postgres sh -ec 'export PGPASSWORD="$POSTGRES_PASSWORD"; exec pg_dump -U superlist -d superlist -Fc "$@"' sh \
  --exclude-table-data='public.relay_*' --exclude-table-data='public.sessions' \
  --exclude-table-data='public.auth_*' --exclude-table-data='public.qr_logins' \
  --exclude-table-data='public.otps' --exclude-table-data='public.rate_buckets' \
  | age -R /etc/superlist/backup-recipients.txt > "$tmp"
test -s "$tmp"
mv "$tmp" "$out"
sha256sum "$out" > "$out.sha256"
```

每日将密文和校验文件复制到用户控制、同区域的独立故障域，上传校验成功后再按公布的保留期限轮换。监控 cron 失败和最近成功日期。每月在隔离恢复机检查摘要，用 `age -d -i 私钥路径 备份文件 | pg_restore -d 空的演练库 --no-owner --exit-on-error` 恢复；在重新开放服务前，执行 `UPDATE devices SET binding_expires_at=NULL` 使备份中的设备恢复证明失效，处理备份时点后已注销账号、执行维护，再核对权益与账本。所有端需重新登录、配对。业务清单的恢复由用户在自己的电脑和飞书/Notion 备份中进行。

### 从旧版升级

0003 永久移除旧清单、历史、指令、附件元数据和旧额度原始 ID。账号身份、设备、会员和点数保留，原登录会话失效，现有设备恢复证明给一天轮换窗口。因云端没有电脑密钥，旧额度集合无法原地转换；升级后电脑重新上报 HMAC，旧会议仅按账号和月份保留累计场数；已在本机记录成功整理的旧会议不要重复申领，请在非活跃时段切换。升级前核实用户已在本机留存所需数据并完成自有备份，然后停止旧 API/维护进程，执行迁移和上线。旧磁盘附件卷、对象桶、快照和旧备份不在数据库迁移控制范围内，由原部署管理员核对归属后清理并落实删除保留期。此版本不提供回填业务数据的降级迁移。
