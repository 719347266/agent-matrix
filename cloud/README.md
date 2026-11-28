# 超级清单云端服务（第一期）

独立的 Python 3.12+ / FastAPI / SQLAlchemy 2 / Alembic 服务。云端保存清单正本，电脑版和手机接入留给后续阶段；不依赖、不修改 `src/agent_matrix`。生产数据库使用 PostgreSQL，SQLite 用于本地开发和测试。

## 已有能力

- 国内钉钉/飞书/企业微信、本机号码认证；海外Google/Apple ID Token校验；账号绑定；电脑确认手机扫码登录。邮箱验证码默认关闭，不发短信。
- 电脑 / 手机登记、额度、改名、踢下线、最近在线时间。
- 三档会员、14 天高级试用、微信会话和每月会议额度、存储额度、Ed25519 离线权益凭证。
- 独立平台 AI 点数包、可叠加的余额和消费账本、按操作扣点、防重复发放/扣费、自带 AI 免费不限。保留可配置月度额度模式。
- 月付 / 年付 / 渠道、升级立即生效、降级和取消在周期结束生效；管理员开通，不收款。
- 五类清单记录、逐条版本冲突、用户级有序游标、分页增量、全量快照、软删除与恢复。
- 手机发电脑指令、离线排队、领取租约、进度/结果、取消/过期。
- 附件额度预留、开发磁盘存储、私有 S3/OSS 兼容适配器、手机推送登记。
- 全量 JSON + 附件 ZIP 导出、7 天注销冷静期、到期彻底清理。

登录配置、各平台流程和申请清单见 [LOGIN.md](LOGIN.md)。平台未配置时返回中文503；Google/Apple已实现服务端ID Token校验。正式可选邮箱发送和推送适配器默认禁用。未接收款、未注册外部账号。

## 本地运行（SQLite）

在仓库的 `cloud/` 目录执行：

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock.txt
.venv/bin/python -m pip install -e '.[test]'
.venv/bin/alembic upgrade head
.venv/bin/uvicorn superlist_cloud.main:create_app --factory --host 127.0.0.1 --port 8000
```

不建 `.env` 时使用开发默认配置，只监听本机，数据在 `cloud/data/`。本机想用邮箱测试时显式设置 CLOUD_EMAIL_LOGIN_ENABLED=true；开发邮箱验证码写入服务日志，HTTP不返回验证码。默认邮箱关闭，其它平台需要应用配置。不要把开发默认签名密钥带到部署环境。

- 健康检查：`http://localhost:8000/health`
- 交互接口说明：`http://localhost:8000/docs`
- OpenAPI：`http://localhost:8000/openapi.json`
- 中文完整契约：[API.md](API.md)

独立终端运行维护任务，或每十分钟执行一次 `superlist-cloud maintain`：

```bash
.venv/bin/python -m superlist_cloud.maintenance_runner
```

无需启动任何电脑版服务。数据库按 UTC 保存时间，接口输出带时区的 ISO 时间。

## 本地运行（Docker Compose + PostgreSQL）

需要 Docker Engine 和 Compose v2：

```bash
cp .env.example .env
```

填写 `.env` 的 `POSTGRES_PASSWORD` 和 `CLOUD_JWT_SECRET`。可直接写入随机值，不打印密钥：

```bash
python3 - <<'PY'
from pathlib import Path
import secrets
p = Path('.env')
s = p.read_text()
s = s.replace('POSTGRES_PASSWORD=\n', 'POSTGRES_PASSWORD=' + secrets.token_hex(24) + '\n')
s = s.replace('CLOUD_JWT_SECRET=\n', 'CLOUD_JWT_SECRET=' + secrets.token_hex(32) + '\n')
p.write_text(s)
p.chmod(0o600)
PY
docker compose up --build -d
docker compose logs -f api
```

Compose 启动数据库、一次性迁移、API 和维护进程；数据库与附件各有持久卷，API 只绑定宿主机 `127.0.0.1:8000`。数据库不对宿主机暴露端口。开发阶段仅显式开启邮箱登录后在日志查看邮箱验证码；`docker compose down` 不删数据，**不要误用 `down -v`**。

## 测试

```bash
# SQLite，独立虚构测试账号，不读桌面数据
.venv/bin/python -m pytest -q

# PostgreSQL：使用专门测试数据库，每个测试创建随机 schema，结束时只删除该 schema
CLOUD_TEST_DATABASE_URL='postgresql+psycopg://test_user:TEST_PASSWORD@127.0.0.1:5432/test_database' \
  .venv/bin/python -m pytest -q

# 原电脑版测试，在仓库根目录运行
.venv/bin/python -m unittest discover -s tests
```

测试数据库账号需要创建 schema 的权限，不应指向生产库。覆盖可选邮箱验证码限频限次、平台身份校验与扫码单次领取、登录撤销、A/B 账号读写隔离、并发版本冲突、存储预留并发、并发指令领取、点数并发、跨月不结转、降级、附件、导出与清除。迁移做 upgrade / check / downgrade / upgrade 往返测试。S3 使用协议替身，不调用真实存储服务。

## 会员和点数配置

默认功能全开，设备数和其它来源不限，用户自带 AI 不扣点。当前默认值：

| 档位 | 微信可读取会话 | 月度会议 | 存储 | 云端运行资格 | 参考月价/年价 |
|---|---:|---:|---:|---|---|
| free | 5 | 10 | 1 GB | 否 | 免费 |
| basic | 50 | 60 | 20 GB | 否 | ¥9.9 / ¥99 |
| premium | 不限 | 不限 | 100 GB | 是（服务后续实现） | ¥29 / ¥299 |

微信按账号维护会话 id 集合，电脑版读取前申请许可；降档超额不自动删除集合，也不替用户挑，返回 selection_required，让用户自行移除不保留的会话。会议按自然月计数，整理前申请场次，同 meeting_id 重试不重复计数；未整理的会议保留在客户端，下月恢复后再申请。

唯一档位配置是 `superlist_cloud/plans.json`，可用 `CLOUD_PLANS_FILE` 指向部署时挂载的配置。修改配置后重启 API；维护进程每轮重新读取。

- `_billing.mode`：`tiered`（按功能分档）或 `credits`（点数为主要差别）。模式是说明字段，实际规则始终来自每档配置，**不在代码内按模式写死行为**。
- `features`：`hosted_ai`、`sync`、`attachments`、`commands`、`push`。各档配成相同开关即实现“功能一样，点数不同”。`cloud_execution` 为后续云端运行预留，第一期不启动云端任务。
- `mobile_operations`：允许的手机操作列表；`["*"]` 表示全开。
- `monthly_credits`：默认三档均为 0，平台 AI 不捆绑会员；此字段仍保留，以后赠送月度点数或按点数分档只需改配置。
- `_billing.operation_costs`：`chat=30`、`morning_brief=30`、`useful_email_sync=3`。这是固定点数，不是货币，也不按模型 token 计价。
- `price_cny_monthly/yearly` 保存明确的参考价；年价优先于备用的 `_billing.annual_price_multiplier=0.8`，第一期不收款。
- 存储、电脑数、手机数、来源数、点数可设 `null` 表示不限；`history_days=null` 表示不清理未删除记录的历史。误删恢复天数须为正整数。
- `rank` 确定升降级顺序，免费 0 / 基础 1 / 高级 2。

点数按 `CLOUD_BILLING_TIMEZONE` 的自然月核算，默认 `UTC`，国内建议 `Asia/Shanghai`。没有“余额清零”定时任务：账本按月份归属，月初自然使用新月份额度，旧账完整保留。年付和试用的月度赠送额度也按月重置。独立点数包按有效期单独计算；默认本月月底到期（沿用先前“不结转”要求），管理员可显式发长期包或指定到期时间，后续确认购买规则后改 `_billing.package_default_expiry`。不把客户端上报的“已完成”当成可信扣点事件。

真实扣点只允许可信 AI 服务使用 `X-Service-Key` 调 `/internal/credits/debit`，或管理员 CLI；`CLOUD_INTERNAL_API_KEY` 不配即关闭。此密钥只留在服务端，不能打进电脑或手机安装包；生产反向代理应禁止公网访问 `/internal/`。执行服务在运行自营 AI 前扣点，`request_id` 使用该 AI 调用的稳定唯一编号，网络重试重复使用。自带订阅/Key 由可信执行服务确认后填 `provider=byo`，只记 0 点审计。本期不运行 AI，因此没有接入实际调用收费。

自营 AI 执行失败后的退款政策尚待确认，本期无自动退款；不得重复生成扣点编号来重试同一次执行。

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

## 同步、额度和删除约定

1. 先完成已启用平台登录，再登记当前设备（电脑确认的手机扫码登录会自动登记）。会话在服务端绑定设备，不信任正文里的设备身份。首次登记返回 device_token，客户端保存在系统钥匙串；重新登录后用原 device_id 和 device_token 调 /v1/devices/{device_id}/bind，保留设备身份和排队指令，不重复占名额。凭证遗失或设备被撤销时才重新登记。
2. `id`、`mutation_id` 由客户端生成，建议 UUID。离线保留操作队列；首次上传 `base_version=0`，修改带最近云端版本。冲突不自动合并，返回云端版本，由第二期客户端处理。
3. 同账号写事务锁用户行，顺序发放游标，不同账号独立。SQLite 用 `BEGIN IMMEDIATE` 供开发使用，生产必须 PostgreSQL。
4. 初次/游标过期：从 `/sync/snapshot` 第一页取得基准游标，按 id 翻完后，从**第一页**游标拉增量，按版本号应用；不能用最后一页游标。页间新增/修改/删除由增量补齐；若再次遇到 410，重新开始快照。本地未同步修改必须保留。
5. 额度是业务逻辑字节：当前记录 JSON、保留历史快照 JSON、附件字节（含未过期预留和回收站），不等同数据库磁盘大小。80% 返回 `warnings`；超额拒绝新增或增加用量，已有数据可读、可导出，用户主动删除仍可进行。
6. 降级设备按登记时间排序，额度外设备只读。来源按来源标识排序，超出来源只读。存储超额先扣除附件和历史占用，再按记录创建游标决定额度内记录；不删除未被用户删除的当前记录。调整后自动解锁。
7. 软删内容在恢复期内计费。期满维护任务删除附件正文、清除已删记录及历史正文，保留最小墓碑/版本/游标，防止旧设备复活记录。免费 90 天增量历史过期后需全量同步；付费未删除记录历史不限。历史查看只返回恢复天数内的版本。
8. 来源凭据只留电脑：业务内容严格白名单，拒绝未知字段和明显凭据文本。附件是用户选择的业务文件，不是配置备份；第二期不得上传来源配置、密钥库或原始数据库。无法把任意自然语言/二进制文件当作可靠的秘密识别器。
9. 手机指令“至少一次”交付。电脑须按 `command.id` 持久化去重，在外部副作用前检查指令；租约防旧结果覆盖，不承诺外部动作恰好一次。进度回报续租 5 分钟；取消需电脑配合停止，不强制终止进程。
10. 离线权益最长 7 天，受试用/订阅/预定降级结束时间限制。客户端固定可信公钥/轮换列表，校验区域、用户、设备、用途和到期时间。权益凭证不能登录 API 或离线扣平台点数；离线撤销最迟在凭证到期生效。

## 国内 / 海外分开部署

同镜像，两地运行，**独立数据库、对象桶、签名和服务密钥、备份、发送供应商**。不共享登录，不跨区复制业务数据；区域值参与 JWT issuer 检查。

在两台对应地区主机分别准备 `.env.cn` / `.env.global`（不进 Git）：

| 环境项 | 国内 | 海外 |
|---|---|---|
| `CLOUD_ENVIRONMENT` | `production` | `production` |
| `CLOUD_REGION` | `cn` | `global` |
| `CLOUD_PUBLIC_URL` | 国内 HTTPS 域名 | 海外 HTTPS 域名 |
| `CLOUD_BILLING_TIMEZONE` | `Asia/Shanghai` | `UTC` 或已公布时区 |
| `CLOUD_STORAGE_BACKEND` | `s3` / 受保护磁盘 | `s3` / 受保护磁盘 |
| `CLOUD_S3_ENDPOINT/BUCKET` | 国内 OSS 的 S3 兼容地址和私有桶 | 海外 S3 地址和私有桶 |

签名私钥：

```bash
umask 077
.venv/bin/superlist-cloud generate-entitlement-key > entitlement-private.pem
```

经密钥管理系统注入 `CLOUD_ENTITLEMENT_PRIVATE_KEY`；需保存在 `.env` 时使用带单引号的 PEM 字符串，字面量 `\n` 表示换行，文件权限 0600。生产缺少随机 JWT 密钥、Ed25519 私钥、HTTPS 地址或 PostgreSQL 时拒绝启动。

```bash
# 各自在国内/海外主机执行；项目名前缀也隔离数据卷
CLOUD_ENV_FILE=.env.cn docker compose --env-file .env.cn -p superlist-cn up --build -d
CLOUD_ENV_FILE=.env.global docker compose --env-file .env.global -p superlist-global up --build -d
```

同机测试演练两份时，第二份设置不同 `CLOUD_PORT`；生产不要把国内数据库放到境外。

部署前配置：

- 反向代理终结 TLS，只向回环 API 转发。默认不信任转发 IP；经代理部署时，需在固定可信代理范围启用 Uvicorn 代理头处理，否则会按代理 IP 合并验证码限频。不得信任任意来源 `*`；代理覆盖客户端伪造的 IP 头。
- JSON 正文 4 MB，附件默认 50 MB；配置上传超时、连接限制，避免慢上传长期持有账号锁。导出需足够临时磁盘（至少账号附件总量）和较长超时；大账号后续可扩展异步导出。
- 禁止公网访问 `/internal/`，内部仍需服务密钥。生产访问日志不记录验证码、正文、Authorization、服务密钥。
- 数据库/磁盘/对象存储启用静态加密和最小权限。S3 桶不得公开；`pending/` 前缀设 1 天清理兜底，正式对象不擅自过期。开启桶版本保留时，云端生命周期还须清除已注销数据的旧版本。
- 正式可选邮箱发码/推送实现 `adapters.py` 接口，用自定义工厂给 `create_app(code_sender=..., push_sender=...)` 注入；生产默认 503。注册账号和购买供应商不在第一期范围。
- 数据库与附件备份同区域存放、加密、定期演练恢复；备份/注销最终删除期限写进隐私政策。维护失败需运维告警。
- 多副本先将附件切 S3 或共享存储；实例共享数据库、档位配置、签名密钥，单机磁盘不能直接扩容。
- 迁移先备份，升级 `alembic upgrade head`；`downgrade base` 会删除服务表，仅用于测试。

## 待拍板

参考价格是否定稿、独立点数包的价格/点数/有效期、执行失败退款政策；平台应用、号码认证/可选邮件/推送与存储供应商；结算时区、备份/注销保留期。功能全开、自带 AI 免费不限、微信/会议/存储默认额度已按最新要求落地。

## 部署到单台云服务器（京东云，文档方案）

这部分只说明以后如何部署，没有连接任何服务器。目标是用户自己的单台京东云 Linux 云主机，数据库和附件都在该主机；PostgreSQL 运行在 Compose 容器里，数据卷在本机磁盘，不使用外部云数据库。国内/海外仍须分开地区部署，不能把“同一台服务器”理解为国内外数据混存。

### 1. 服务器和域名

准备 Ubuntu 24.04 LTS 等受支持 Linux、足够磁盘、固定公网IP、SSH管理账号、已解析到服务器的域名。中国大陆提供公网服务的备案和域名要求由用户确认。京东云安全组只开放80/443，SSH只允许管理员IP；5432和8000不开放公网。安装官方 Docker Engine + Compose v2，以及 Nginx、Certbot（免费 Let's Encrypt 证书）。本节的域名都是示例，执行前换成自己的值。

把仓库的 cloud/ 放到 /opt/superlist/cloud，按前文生成0600的.env、JWT随机密钥和Ed25519私钥。至少设置：

```dotenv
CLOUD_ENVIRONMENT=production
CLOUD_REGION=cn
CLOUD_LOGIN_PROFILE=cn
CLOUD_EMAIL_LOGIN_ENABLED=false
CLOUD_PUBLIC_URL=https://list.example.com
CLOUD_BILLING_TIMEZONE=Asia/Shanghai
CLOUD_STORAGE_BACKEND=local
CLOUD_STORAGE_PATH=/app/data/attachments
```

填写独立POSTGRES_PASSWORD、CLOUD_JWT_SECRET、CLOUD_ENTITLEMENT_PRIVATE_KEY；其它平台凭据见 [LOGIN.md](LOGIN.md)。没有平台凭据也可以启动，但对应登录明确返回503；不得把环境改成development绕过生产守卫。先执行 `docker compose up --build -d`，再 `curl --fail http://127.0.0.1:8000/health`。

### 2. Nginx反代和免费HTTPS

Nginx先安装HTTP站点，使用 Certbot nginx 插件签发并自动续期证书。新建 /etc/nginx/conf.d/superlist-log.conf，避免把OAuth授权码/状态记入URL日志：

```nginx
log_format superlist_safe '$remote_addr $request_method $uri $status $body_bytes_sent';
```

HTTP站点 /etc/nginx/sites-available/superlist（在sites-enabled创建链接后先 nginx -t）：

```nginx
server {
    listen 80;
    server_name list.example.com;
    access_log /var/log/nginx/superlist-access.log superlist_safe;
    error_log /var/log/nginx/superlist-error.log warn;
    client_max_body_size 51m;
    client_body_timeout 60s;

    location ^~ /internal/ { return 404; }
    # 私有接口说明不是必需公网资源；要给开发者使用时可在内网访问。
    location = /docs { return 404; }
    location = /redoc { return 404; }
    location = /openapi.json { return 404; }

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto $scheme;
        # 覆盖来路伪造的头，不追加任意客户端提供的地址。
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_connect_timeout 10s;
        proxy_read_timeout 300s;
        proxy_send_timeout 60s;
        proxy_request_buffering on;
    }
}
```

```bash
sudo nginx -t
sudo systemctl reload nginx
sudo certbot --nginx -d list.example.com --redirect
sudo certbot renew --dry-run
sudo systemctl status certbot.timer
```

Certbot自动建立443 TLS块并把80重定向到HTTPS；确认443块仍有 /internal/ 拒绝规则与安全日志格式。80需保留给证书续期。平台回调中包含一次性code，Nginx错误日志也可能带完整请求URI，排障日志须限制访问和保留期，不得公开上传。服务器校时必须正常（ID Token到期校验依赖时钟）。

### 3. 只信任固定代理地址

API默认不信任代理头。要正确按用户IP限频，给Compose使用不冲突的固定私有网段，然后只信任宿主机在该网段的网关地址。示例 docker-compose.override.yml（如果网段与现网冲突，管理员选择其它私有网段并同步修改两处）：

```yaml
services:
  api:
    command: ["uvicorn", "superlist_cloud.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "172.30.21.1", "--no-access-log"]
networks:
  default:
    ipam:
      config:
        - subnet: 172.30.21.0/24
          gateway: 172.30.21.1
```

重建应用容器后，从外部真实客户端验证IP识别；如果Docker实际源地址不是该网关，应填现场确认的固定代理IP，不能设置星号信任所有地址。保留回环8000绑定，让外部无法绕过Nginx；安全组不开放8000。服务本身会脱敏Uvicorn查询参数并抑制HTTP库的敏感请求日志，但反向代理仍必须独立配置。

### 4. 本机磁盘附件与日后切京东云对象存储

当前Compose的 attachments 数据卷保存 /app/data/attachments，文件都位于 objects/{user_id}/{attachment_id}。配置磁盘容量告警，系统盘/数据盘开启云厂商支持的静态加密；备份别放同一份故障域。单机出故障时服务会离线，这是第一期单机方案的实际边界。

日后开通京东云支持S3兼容API的私有桶，获取对应区域的确切endpoint/region，创建只允许该桶的最小权限服务凭据。先用测试桶检查本服务预签名POST、HEAD、COPY、GET、DELETE是否全部兼容；不能只凭“兼容S3”字样就跳过联调。

正式切换前停止API与维护进程，保留数据库及磁盘备份，把本机附件按原相对对象键完整复制进新桶（必须保留 objects/ 前缀，不给账号或文件重新编号）；校验对象清单、数量、大小及内容摘要。再修改：

```dotenv
CLOUD_STORAGE_BACKEND=s3
CLOUD_S3_ENDPOINT=https://该区域控制台提供的S3兼容地址
CLOUD_S3_BUCKET=私有桶名称
CLOUD_S3_REGION=控制台要求的区域
CLOUD_S3_ACCESS_KEY=最小权限访问标识
CLOUD_S3_SECRET_KEY=通过安全方式注入
```

重启API/维护进程，在虚构测试账号验证上传、完成、下载、恢复、导出和注销；旧本机附件保留至验证完成和回退窗口结束。数据库 object_key 不改，避免产生孤儿记录。设置 pending/ 临时对象生命周期，正式对象不自动过期；对象版本保留与注销策略协调。浏览器直传如需CORS，只允许可信App/Web来源，不开放公共读写。

### 5. 每日备份与恢复演练

先准备root专用0600环境文件、0700的备份目录，备份应加密后复制到用户控制的另一块磁盘或同区域备份存储。下面是本地备份脚本示例，放到 /usr/local/sbin/superlist-backup，权限0700；不把真实密钥写进脚本。脚本有短暂维护窗口，以获取数据库与附件的一致副本：

```bash
#!/usr/bin/env bash
set -euo pipefail
exec 9>/var/lock/superlist-backup.lock
flock -n 9 || exit 0
cd /opt/superlist/cloud
umask 077
backup_dir="/var/backups/superlist/$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$backup_dir"
# 备份前进入维护窗口；如运维人工已停机，不应由此脚本擅自启动。
docker compose stop api maintenance
trap 'docker compose start api maintenance' EXIT
docker compose exec -T postgres pg_dump -U superlist -d superlist -Fc > "$backup_dir/database.dump"
docker compose run --rm --no-deps --user 0 --entrypoint tar api -C /app/data -czf - attachments > "$backup_dir/attachments.tar.gz"
docker compose exec -T postgres pg_restore --list < "$backup_dir/database.dump" > "$backup_dir/database.list"
tar -tzf "$backup_dir/attachments.tar.gz" > "$backup_dir/attachments.list"
sha256sum "$backup_dir/database.dump" "$backup_dir/attachments.tar.gz" > "$backup_dir/SHA256SUMS"
# 此后接上用户选定的加密和异机上传方式；上传成功并核验前不要删本机副本。
```

此示例假定API/维护进程平时均在运行。只在确认此运行策略后启用cron，例如 `0 3 * * * /usr/local/sbin/superlist-backup`。为失败配置告警；“有文件”不等于“可恢复”。配置保留周期并写入隐私政策，尤其注销数据在旧备份中的最终销毁时间；不能无限保留。

每月至少在隔离测试环境恢复一次：同版本空数据库用 pg_restore --no-owner，附件解压回对应卷并设置容器uid10001的读取权限，检查迁移版本、虚构账号登录、清单、附件下载/导出。绝不对运行中的生产库执行清空恢复。签名密钥和.env单独安全备份，不把未加密密钥夹在业务备份里。账号注销后的备份处置要遵守已向用户承诺的保留期。
