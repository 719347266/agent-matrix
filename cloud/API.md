# 超级清单云端接口 v0.3

HTTP 使用 JSON 和 HTTPS，WebSocket 使用 WSS。账号级接口用 `Authorization: Bearer <access_token>`，中转和额度还校验设备。请求正文拒绝未声明字段。分页默认 100，最多 500。错误返回 `{"error":{"code":"…","message":"中文处理建议"}}`。401 请刷新或重新登录，403 检查设备权限，404 检查归属，409 按业务状态重试，422 检查格式，429 等待限频或临时封禁结束，503 检查平台配置。限频使用实际来源 IP，仅信任明确配置的反代。

## 登录与身份绑定

详细流程、安全约束、平台申请资料和每个供应商的配置见 [LOGIN.md](LOGIN.md)。短信已删除，旧 /v1/auth/code、/v1/auth/login 和 OAuth 501 占位接口不存在。邮箱默认关闭。登录部署配置可分别启用 cn / global 的方式，关闭或缺配置时503，不会假登录。

| 方法与路径 | 参数 | 返回 | 额外错误/规则 |
|---|---|---|---|
| GET /v1/auth/methods | 无 | profile, region, methods:[{provider,configured}] | 默认国内 dingtalk/feishu/wecom/carrier/qr；海外 google/apple/qr；邮箱须开独立开关 |
| POST /v1/auth/{provider}/start | 无 | state,flow_token,nonce,expires_at,purpose；企业平台另有authorization_url（Google/Apple 适配器支持网页授权时也返回），OIDC另有client_ids，本机号码另有carrier_provider | provider=dingtalk/feishu/wecom/google/apple/carrier；503未启用/缺配置，429启动限频；默认5分钟有效 |
| GET /v1/auth/oauth/{provider}/callback | 查询 code,state | 中文HTML完成页面，不含登录令牌 | 仅企业平台；服务端换身份；无效/过期state返回400，重复回调409，平台失败401/403/503 |
| POST /v1/auth/{provider}/complete | JSON state,flow_token；按平台选 code / id_token / carrier_token，已收到网页回调时不需code | access_token,refresh_token,token_type,expires_in,device_id,user_id,deletion_at；绑定时改为message,identity | 401证明不匹配/签名受众过期nonce错误/凭证重放；400流过期已用；409授权尚未完成/身份已绑另一账号 |
| POST /v1/account/identities/{provider}/start | 原账号Bearer，无正文 | 与登录启动相同，purpose=bind | 完成仍走auth complete，绑定固定在发起账号，不接收目标user_id；会话被撤销则401 |
| GET /v1/account/identities | 原账号Bearer | identities:[{id,provider,tenant,subject,email,email_private,created_at}] | 只看本人；不返回平台token；不按相同邮箱自动合并 |
| POST /v1/auth/email/code | JSON destination，可选channel固定email | message,expires_in | 默认503关闭；开启后仍有限频/发送失败503；不返回验证码 |
| POST /v1/auth/email/login | JSON destination,code（六位），可选channel=email | 访问/刷新凭证及user_id | 400验证码错误/超次数/过期；新账号14天premium试用 |
| POST /v1/auth/email/bind | 原账号Bearer；JSON destination,code，可选channel=email | message,identity | 必须重新验证邮箱；409已绑定其他账号；邮箱关闭503 |
| POST /v1/auth/refresh | JSON refresh_token | 新访问/刷新凭证、expires_in,device_id | 旧刷新凭证重放撤销该会话；客户端原子替换、串行刷新 |
| POST /v1/auth/logout | Bearer，无 | message | 立即撤销本次会话 |
| POST /v1/auth/logout-all | Bearer，无 | message | 撤销全部会话，不移除设备记录 |

ID Token只信任官方固定JWKS，校验RS256、issuer、audience、iat、exp、nonce及必要azp；Apple只信任验签后的邮箱，后续无邮箱时保留首登私密转发邮箱。每个身份按平台+企业+用户唯一，跨企业同userid不是同账号。绑定必须先登录主账号，再走授权证明；不支持自动合并两个已有数据账号。

访问令牌默认 1 小时。刷新令牌默认 90 天，成功刷新时重新起算并轮换两枚令牌。登录会话默认无绝对上限，可通过 `CLOUD_SESSION_MAX_DAYS` 指定；配置后返回的 `expires_in` 和刷新期限均不会超过该上限。使用上一枚刷新令牌会撤销该会话。客户端应串行刷新并用新 Bearer 重连长连接。电脑离线权益凭证最长 7 天。

登录接口共用每 IP 每分钟 60 次的窗口。能够识别账号的请求还共用每账号每小时 300 次的窗口，跨登录方式、设备及 IP 计数。平台授权启动阶段只有 IP；服务端验明身份后计入账号。扫码登录及密钥配对还共用每设备每分钟 30 次的窗口。匿名手机扫描或领取已签发的登录码时归于签发电脑；未知码按来源 IP 限制。已认证的密钥配对按设备单独计频，同一 IP 上的其他配对设备有各自额度。客户端轮询扫码状态时建议间隔至少 3 秒。

连续验证失败 30 次临时封禁 5 分钟，返回 429。登录按来源 IP、已识别设备的配对按设备执行；成功验证清零该计数。限频、窗口内配额和期限配置见 README。可选邮箱验证码有效 5 分钟，每枚最多验证 5 次；部署方可单独设置邮件供应商的发码间隔和小时发送量，默认沿用账号小时额度。平台访问 token 不持久化，回调授权码不进应用访问日志。

## 电脑确认手机扫码登录

| 方法与路径 | 参数 | 返回 | 额外错误/规则 |
|---|---|---|---|
| POST /v1/auth/qr/create | 已登录已登记电脑Bearer，无正文 | id,status,expires_at,qr_payload:{type,version,region,server,qr_token} | 默认3分钟，客户端把payload编码为二维码，不含访问/刷新凭证 |
| POST /v1/auth/qr/scan | JSON qr_token,device_name | scan_token,confirmation_code,expires_at,message | 无Bearer；每二维码一次扫描；409过期/重复/取消，401原电脑已退出 |
| GET /v1/auth/qr/{qr_id} | 原电脑Bearer | id,status,device_name,confirmation_code,expires_at | 仅生成它的电脑会话可查；其他账号404，同账号其他会话403；不返回scan_token |
| POST /v1/auth/qr/{qr_id}/confirm | 原电脑Bearer；JSON confirmation_code（6位） | 状态对象 | 两端核对后才确认；409确认码/状态不匹配 |
| POST /v1/auth/qr/{qr_id}/cancel | 原电脑Bearer，无正文 | 状态对象 | 已领取后409，须踢手机设备撤销登录 |
| POST /v1/auth/qr/redeem | JSON scan_token | 手机自己的访问/刷新凭证、user_id,device_id,device_token | 409等待电脑确认/超时/已用/手机额度不够；401原电脑退出或被吊销；并发仅一份成功 |

状态pending→scanned→confirmed→consumed；取消为cancelled，到期查询显示expired。手机先核对二维码服务器/区域属于其可信部署，再提交scan；不能自动信任任意二维码域名。扫描响应或领取响应丢失时重新生成二维码，不用已消费的二维码重发令牌。恢复凭证保存在手机系统钥匙串；手机会话与电脑相互独立。

## 设备与会员

设备对象：`id, kind, name, last_seen, online, revoked_at, read_only`。`kind=desktop/mobile`；在线定义为最近 120 秒有认证访问，不表示电脑一定能执行任务。

| 方法与路径 | 参数 | 返回 | 额外错误/规则 |
|---|---|---|---|
| POST `/v1/devices` | JSON `kind`、`name`（1–80 字符） | `device, device_token, usage, limits, warnings` | 首次返回有效期 30 天的 device_token，请保存在系统钥匙串；重复登记不再返回；409 设备数量超额；同会话同类设备重复登记返回原设备 |
| POST `/v1/devices/{device_id}/bind` | JSON `device_token`；新登录的 Bearer | `device,usage,limits,warnings` | 403 恢复凭证无效/设备已撤销；409 会话已绑另一设备；返回轮换后的 device_token，保留原设备 id 与配对 |
| POST `/v1/devices/proof` | 已绑定的 Bearer | `device_token, expires_at` | 主动轮换当前设备恢复凭证，旧值立即失效，有效期 30 天 |
| GET `/v1/devices` | 无 | `devices, usage, limits, warnings` | 只列本人设备，包括已撤销记录 |
| PATCH `/v1/devices/{device_id}` | JSON `name` | 设备对象 | 404 非本人设备 |
| DELETE `/v1/devices/{device_id}` | 无 | `message` | 撤销该设备会话/推送令牌，并删除该设备的配对及待取密文 |
| POST `/v1/devices/heartbeat` | 无 | 当前设备对象 | 建议电脑每 60 秒调用；服务端记录最近在线 |
| GET `/v1/membership` | 无 | `plan, subscription, limits, usage, warnings, credits, billing` | 自动应用已到期的降级或取消 |
| GET `/.well-known/entitlement-key` | 无，公开 | `kid, algorithm=EdDSA, region, public_key_pem` | 只公开公钥 |
| POST `/v1/membership/entitlement` | 无 | `credential, expires_at` | 只发给额度内已登记电脑；有效期最长 7 天，并受订阅/预定降级时间限制 |

订阅对象：`plan, channel, trial, expires_at, billing_interval, period_started_at, period_ends_at, scheduled_plan, scheduled_at, pending_channel, pending_interval, cancel_at_period_end`。`billing_interval=monthly/yearly`。只有管理员 CLI 改订阅，没有公开付费或改档接口。等级由配置 rank 决定；升级立即生效，降级/取消周期末生效；没有自动续费。

只有 free 和 pro 两档（旧 basic / premium 按 pro 处理）。free：接入来源 2 种（`max_sources`）、微信仅 Pro（`wechat_allowed`）、每月自动收进 30 件（`monthly_auto_items`）；pro 不限。默认设备不限，手机功能全开。首次登录赠 14 天 pro 试用；点数包独立发放。价格见 plans.json（`GET /v1/membership` 的 `prices` 返回给客户端展示）。桌面端联网时用 `POST /v1/membership/usage` 补报本月计数（只有 `month`、`sources`、`auto_items` 三个数字，自动收进只增不减）。

## 微信与会议额度

客户端为每个账号在电脑钥匙串生成独立随机 32 字节密钥 K。使用 HMAC-SHA256(K, 域前缀 || 原始稳定 ID 的 UTF-8 字节)，编码为 64 个小写十六进制字符。微信域前缀是 ASCII `wechat` 加单个零字节，会议是 `meeting` 加单个零字节。名称、标题、原始 ID、密钥及映射保留在电脑；列表中的 HMAC 由电脑在本地映射到可读名称。需要跨电脑去重时，由用户在可信电脑间离线转移同一账号的 K。换 K 前先处理授权集合及已申领会议的本地映射，换钥会产生不同标识。服务器只验证格式，无法替客户端判断一个 64 位十六进制串是如何生成的。

| 方法与路径 | 参数 | 返回 | 额外错误/规则 |
|---|---|---|---|
| GET `/v1/quotas/wechat` | 查询 `after_id, limit` | `used, limit, selection_required, message, conversations, has_more, next_after_id, warnings` | 每项 `conversation_hmac, allowed_to_read`；超额后所有读取资格暂停，待用户自行选择保留哪些 |
| POST `/v1/quotas/wechat` | JSON `conversation_hmac`，64 个小写十六进制字符 | `conversation_hmac, allowed_to_read, used, limit, selection_required, message, warnings` | 只允许电脑调用；409 `WECHAT_LIMIT`；已存在不重复占额度 |
| DELETE `/v1/quotas/wechat/{conversation_hmac}` | 无 | `message, used, limit, selection_required` | 手机/电脑都可移除；404 不属于当前集合。只移除读取授权，不删除已有事项/对话 |
| GET `/v1/quotas/meetings` | 无 | `month, used, limit, remaining, warnings` | 不限时剩余额度为 null |
| POST `/v1/quotas/meetings/claim` | JSON `meeting_hmac`，64 个小写十六进制字符 | `claim_id, meeting_hmac, claimed_month, replayed, quota` | 只允许电脑调用；409 `MEETING_LIMIT`；同场会议稳定 id 重试不重复计数，跨月重试仍复用原申请 |

电脑版每次开始读微信前核对会话集合/资格；降级超额不会擅自删除任何授权记录，由用户挑选后 DELETE 移除。会议在整理前先申请场次；申请失败时保留本机未整理队列，下月 1 日重置后重试。整理执行失败也应复用同一个 meeting_hmac，已申请场次不会因重试再扣。这里不是 AI 扣点，自带 AI 免费但仍受微信/会议产品额度约束。

## 点数与点数包

客户端能查询，不能决定扣点。平台 AI 执行服务在运行前扣点；自带 AI 填 `byo` 记零点，默认三档自带 AI 不限。点数包由管理员 CLI 发放，任意档位可拥有多个包、余额叠加。默认发放有效至本月月底（沿用“不结转”要求），管理员可显式设有效期或永久；最终商业有效期可改配置。

| 方法与路径 | 参数 | 返回 | 额外错误/规则 |
|---|---|---|---|
| GET `/v1/credits` | 无 | `month, timezone, used, limit, remaining, monthly_limit, monthly_used, monthly_remaining, package_remaining, active_used, resets, operation_costs, warnings` | `used` 是当月实际消费；`active_used` 是当前有效额度内已使用点数，用于 80% 提醒 |
| GET `/v1/credits/packages` | 查询 `after_id, limit` | `packages, has_more, next_after_id` | 只列本人包；每项 `id, request_id, credits, remaining, channel, created_at, expires_at`，也包含已过期记录 |
| GET `/v1/credits/ledger` | 查询 `month=YYYY-MM`（默认本月）、`after_id, limit` | `month, entries, has_more, next_after_id` | 每项见下方账本格式 |
| POST `/internal/credits/debit` | 仅可信服务头 `X-Service-Time, X-Service-Signature`；JSON `user_id, request_id, operation, provider, quantity` | `entry, balance, replayed, warnings` | 401 非服务调用/未配置；409 点数不足/重复编号内容不同；422 未配置操作 |

内部扣点签名使用 HMAC-SHA256，密钥为 CLOUD_INTERNAL_API_KEY，输出小写十六进制。签名输入为 ASCII `v1`、换行、`POST /internal/credits/debit`、换行、10 位 UTC 秒时间戳、换行、原始 JSON 请求字节。时间戳与服务器相差最多 60 秒。每次调用重新签名；相同请求编号幂等扣点。内部密钥不随请求传输。

`operation` 取配置表，目前 `chat` 30 点、`morning_brief` 30 点、`useful_email_sync` 3 点。`provider=hosted/byo`；`quantity` 默认 1，1–1,000,000。只有可信服务决定 provider；普通用户 Bearer 凭证不能调用内部扣点，也不能通过上报 provider 绕过真实收费。

账本项：`id, request_id, month, operation, provider, quantity, unit_price, credits, monthly_credits, created_at`。`monthly_credits` 表示本次扣在档位月度额度的部分，其余记录到具体点数包分摊表。先用月度额度，再按到期先后扣独立包。幂等编号在整个账号生命周期内唯一，跨月重放不会再扣。功能开关可全开，点数不足只暂停平台 AI，不影响数据读写和自带 AI。

档位月度点数仍保留为配置能力，默认三档均为 0；如果以后按月给点，月初自然重新使用新月份上限，旧月不结转，年付也按月。点数包按明确有效期独立生效，升降会员不会清空包。当前不开通真实购买、加量支付或自动退款。

## 推送

| 方法与路径 | 参数 | 返回 | 额外错误/规则 |
|---|---|---|---|
| PUT `/v1/push/token` | 手机 JSON `provider,token` | `message,provider` | provider=apns/fcm/huawei/xiaomi/oppo/vivo/honor；token 8–512字符；每设备一个登记 |
| DELETE `/v1/push/token` | 无 | `message` | 只删除当前设备的令牌 |
| POST `/v1/push/test` | 无 | `message,delivery_mode` | 404未登记；503正式适配器未配；开发模式只写事件日志，不真实发送 |

推送令牌是云服务自身必要凭据，只放专表，不作为同步记录返回，也不写到日志。业务事件发送能力保留在 PushSender 接口，本期没有接任何实际推送厂商。

## 账号、注销与运维

| 方法与路径 | 参数 | 返回 | 额外错误/规则 |
|---|---|---|---|
| GET `/v1/account` | 无 | `id,identity,channel,created_at,deletion_at` | 不返回任何令牌摘要 |
| POST `/v1/account/deletion` | JSON `confirmation:"确认注销超级清单账号"` | `deletion_at,message` | 默认7天冷静期；重复申请不延长；期间可查看账号及撤销申请 |
| DELETE `/v1/account/deletion` | 无 | `message` | 冷静期内撤销；到期后403，不能借撤销复活已清理账号 |
| GET `/health` | 无，公开 | `status:"ok",region` | 检查数据库连接 |

冷静期内可以查看账号状态并撤销注销，中转暂停。期限届满后，维护进程级联删除身份、设备、订阅、额度及账本、推送登记、配对与中转残留。用户电脑及用户自己的备份由本人管理。

## 双向扫码配对

先完成账号登录与设备登记。配对动作须在三分钟内完成。服务端仅保存两个 SHA-256 公钥指纹、设备关联和配对状态。X25519 公钥各 32 字节，每次配对重新生成密钥。私钥保存在设备钥匙串。两端按以下顺序使用外带的二维码。

| 方法与路径 | 请求 | 返回和处理 |
|---|---|---|
| POST `/v1/relay/pairs` | 原电脑 Bearer，`desktop_fp` | `pair_id, offer_token, expires_at`。电脑把可信区域、服务地址、配对号、电脑设备号、一次性 offer_token 和自身原始公钥一起在本地编码成二维码。 |
| POST `/v1/relay/pairs/{pair_id}/accept` | 同账号手机 Bearer，`offer_token,desktop_fp,mobile_fp` | 手机扫描电脑，校验预设域名，计算所扫公钥指纹后申请。返回 `pair_id, desktop_id, mobile_id`。手机核对电脑号并在本地出示含配对号、两台设备号及手机原始公钥的回执二维码。 |
| POST `/v1/relay/pairs/{pair_id}/confirm` | 原电脑 Bearer，`mobile_fp` | 电脑扫描手机回执，核对本次配对号与本机号、固定手机公钥、计算指纹再提交。返回三个设备/配对编号，电脑核对手机设备号。重复配对成功后旧配对及其积压密文清除。 |
| DELETE `/v1/relay/pairs/{pair_id}` | 任一配对端 Bearer | `message`。取消待确认或解除有效配对并清理密文；两端应擦除本地旧密钥。 |

跨账号或无关设备 404，凭证或指纹不符 403，已消费或过期 409，超频或连续失败 429。手机的账号登录二维码和设备密钥配对是两个独立授权，可在客户端组合展示。信任的公钥只来自现场扫描；从服务器下载公钥无法建立此协议的信任关系。

## 加密信封与中转

| 方法与路径 | 请求 | 返回和处理 |
|---|---|---|
| POST `/v1/relay/send` | 配对一端 Bearer，`pair_id, message_id, sent_at, ciphertext` | `message_id, expires_at`。目标自动取配对另一端。重复编号或超时间窗 409；无效信封 422；队列或发送额度已满 429。 |
| POST `/v1/relay/take` | 已登记设备 Bearer，无正文 | `messages` 数组，每次最多 8 个；每个含原信封及 `sender_id, recipient_id`。返回前提交删除。 |
| WS `/v1/relay/ws` | 原生客户端在握手头发送 Bearer；禁止 URL 凭证 | 服务端自动发非空 `{"messages":[…]}`；客户端可在同一连接发单个发送信封，成功返回 `{"accepted":{"message_id":"…","expires_at":"…"}}`。凭证失效、被踢或账号注销关闭连接；刷新后用新 Bearer 重连。 |

1. 密文适用于两个方向的任意业务操作，包括读取清单、更新事项、进度和结果。外层只含路由及重放校验所需字段。配对号、消息号使用 UUIDv4；时间为 Unix UTC 整秒。
2. 设备用本地 X25519 私钥和扫码固定的对端公钥计算共享秘密。HKDF-SHA256 输出 32 字节；salt 为配对 UUID 的 16 个网络序字节；info 为 ASCII `superlist-relay-v1` 后接发送、接收设备 UUID 的原始 16 字节。两个方向使用不同密钥。
3. 每帧用随机 12 字节 nonce 和 ChaCha20-Poly1305 加密。AAD 顺序为 ASCII `SLR1`、配对/发送设备/接收设备/消息四个 UUID 的各 16 字节、8 字节大端无符号时间戳。服务器只校验信封格式与大小；加密必须在发送端完成。标准带填充 Base64 编码 `nonce || 加密输出（末尾 16 字节认证标签）`。解码后长度 29–65536 字节。大结果分帧，分片号和总数放进加密正文。端侧参考实现位于 `protocol/endpoint.py`。
4. 服务端按配对、发送设备和消息号原子去重。只接受与服务端相差至多 300 秒的新发送，不按入队时间倒推收件时间窗。接收端先核对固定的配对与设备号，再验标签；只接受未来最多 5 分钟、过去最多 24 小时的消息，并在本地至少 24 小时记录已处理的消息编号。设备需校时。静态配对密钥泄露后应解除配对、重新扫码；该协议不提供前向保密。
5. 每设备最多 128 个待取信封，发送最多每小时 720 个。服务端把队列有效期设为 23 小时 58 分钟，维护进程每 30 秒删除过期行，读取始终检查到期时间。入队后取走即删，去重编号独立保留至信封到期后 1 分钟。WebSocket 通过短数据库事务收取，同服务器多进程共享队列。
6. 发送成功仅表明进入中转。传输采用至多一次领取，断线、设备关机和超时都可能丢帧。需确认的业务操作应在密文内携带稳定操作号，由电脑持久化去重、执行、回执；手机超时用新消息号重新加密同一业务操作。客户端不能以入队成功显示「电脑已执行」。
