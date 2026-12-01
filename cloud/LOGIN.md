# 登录方式、账号绑定与上线申请清单

此版本不提供短信验证码，旧通用 `/v1/auth/code`、`/v1/auth/login` 路径已移除。邮箱验证码独立开关默认关闭。登录身份只用于超级清单账号认证，和电脑上的微信读取钥匙、邮箱授权码等来源凭据完全分开。

## 部署启用项

`CLOUD_LOGIN_PROFILE=cn` 默认 Apple、钉钉、飞书、企业微信、本机号码、电脑扫码；`global` 默认 Google、Apple、电脑扫码。`CLOUD_ENABLED_LOGIN_METHODS` 可用 JSON 数组覆盖；`CLOUD_EMAIL_LOGIN_ENABLED=true` 才额外开启邮箱。区域隔离仍由 `CLOUD_REGION`、独立数据库、签名密钥和部署负责；登录 profile 不会打通国内外账号。

`GET /v1/auth/methods` 无需登录，返回启用方式和 `configured` 状态。未启用返回 503 LOGIN_DISABLED；已启用但缺少应用凭据返回 503 LOGIN_NOT_CONFIGURED。默认开发环境也没有假平台身份或固定登录码，不会在配置缺失时悄悄创建账号。测试用明确注入的协议替身，不连接真实平台。本机看界面可用 `superlist_cloud.dev_preview:create_app` 显式启动带登录替身的开发服务（只能在 development 运行，授权页为本服务自己的虚构身份页，见 README）。

## 统一授权流程

1. 未登录客户端 `POST /v1/auth/{provider}/start`，取得 `state、flow_token、nonce、expires_at`。state 是短期随机授权标识，flow_token 是发起端保存的领取秘密，不能传到第三方授权 URL、日志或二维码里。请求默认 5 分钟有效。
2. 钉钉/飞书/企微返回 `authorization_url`，在系统浏览器打开；授权后回到固定服务端回调 `GET /v1/auth/oauth/{provider}/callback?code=...&state=...`。服务端换身份，浏览器只显示“请回到超级清单”，不返回超级清单令牌，不向任意 URL 重定向。
3. 发起客户端 `POST /v1/auth/{provider}/complete`，提交 `state、flow_token`。若应用直接拿到平台授权码，也可把 `code` 一同提交；网页回调已经换号时无需再交 code。未完成授权返回 409 AUTHORIZATION_PENDING，客户端可适度退避查询；同一 flow 只成功领取一次。
4. Google 先用原生平台 SDK 请求 ID Token，并将 start 返回的 nonce 原样作为平台请求 nonce；complete 提交 `id_token`。不支持把客户端自己解析的 sub/email 当作身份证明。Apple 原生须提交 id_token 与 authorizationCode，并在 start 锁定 mode=native 和精确 client_id（详见 APPLE.md）。若 SDK 会自动对 nonce 做哈希，客户端须调整传入方式，使 ID Token 的 nonce 与服务端发出的值完全一致，不能在服务端关闭校验。
5. 本机号码先用已认证 App 的运营商认证 SDK 获取短期 token，再 complete 提交 `carrier_token`。服务端向配置的供应商换号，客户端不能直接提交手机号登录。
6. 成功返回访问/刷新凭证和 user_id。除扫码路径外，随后调用原设备登记/恢复接口。失败不返回第三方原始报错或令牌；同一个平台凭证不能跨 flow 重放。

complete 字段：`state` 32–64 字符、`flow_token` 32–128 字符；只提交该方式对应的凭据：`code` 最多4096、`id_token` 最多16384、`carrier_token` 最多8192。其它平台凭据字段会被拒绝。除 Apple 需要加密保存 refresh_token 用于撤销外，不保存平台令牌；身份库保存平台、企业、稳定用户身份、必要邮箱及隐藏邮箱标记。Apple grant 独立加密，详情见 APPLE.md。

## 国内企业平台

本实现支持各平台**企业自建应用**授权。应用需由对应企业管理员开通，用户必须在已授权企业/应用可见范围内；不是未经审核就可面向所有企业开放的第三方应用市场代授权。商用面向任意企业时，应申请各平台第三方应用并接入其安装/企业授权凭证生命周期，再替换 EnterpriseOAuth 适配器；账号模型已按三元组隔离，不用迁移清单。

- **钉钉**：OAuth 授权码换 userAccessToken，读取本人 unionId，再使用配置企业的应用 access_token 把 unionId 换成该企业 userid。最终键为 dingtalk + corp_id + userid；不能只凭一个跨企业 unionId 认定企业成员。
- **飞书**：授权码通过 authen v2 OAuth token 换用户 token，user_info 返回 tenant_key/open_id；核对配置企业 tenant_key，再用 feishu + tenant_key + open_id 识别。
- **企业微信**：企业应用网页扫码登录，使用配置企业凭据取 access_token，再用授权码调 auth/getuserinfo。要求返回内部成员 userid，不接受只有 OpenId 的访客；键为 wecom + corp_id + userid。

只保存经供应商接口确认的身份；调用超时、网络/HTTP失败返回中文503，授权拒绝或身份字段缺失返回401/403。应用权限错误需管理员修正，不能降级成相信客户端字段。

## 海外 Google / Apple

Apple 原生 Mac/iOS 与网页完整流程已实现，配置、分组、签名、撤销和验收边界见 [APPLE.md](APPLE.md)。Mac ad-hoc 构建不具备原生能力；仅在有效签名/profile/entitlement 与服务端配置都满足时启用原生。网页使用服务端 p8 签名与 form_post。Google 正式网页授权仍未实现，开发替身不代表真实上线。

服务端从固定官方 HTTPS JWKS 地址获取公钥并短时缓存，校验 RS256、kid、签名、issuer、audience、iat、exp、nonce，配置多个 App client id 时也校验 azp。不会跟随 token 中的 jku/x5u 下载任意公钥。Google 的 issuer 接受官方两种形式，Apple 只接受 https://appleid.apple.com。

Google 以 google + global + sub 识别。Apple 以 apple + global + sub 识别；只保存验签 token 中 email_verified 为真的邮箱，支持私密转发邮箱和 is_private_email。Apple 后续不提供邮箱时保留首登邮箱。客户端首次拿到的 user 表单/显示名不作为可信身份；同邮箱不会与 Google 或其它账号自动合并。Apple 应用转移导致 sub 迁移属于后续运维迁移，不把旧 sub 和新 sub 猜测为同一人。

## 我的 → 绑定登录方式

已有账号使用 Bearer 调 `POST /v1/account/identities/{provider}/start`；其余授权步骤相同，仍通过 `/v1/auth/{provider}/complete` 结束。绑定流在库中固定最初账号和会话，完成前检查会话未退出、未吊销、未过期；完成只返回身份绑定结果，不创建另一个账号、不发给第三方新的登录凭证。

`GET /v1/account/identities` 仅列本人已绑定身份。首次邮箱/平台新登录创建账号，而**先登录主账号再绑定另一方式**会保持一个账号。身份已经属于另一个独立账号时返回409，不能用相同邮箱或相同昵称自动合并已有数据；本版不提供跨账号数据合并或身份解绑，避免误合并和把用户锁在账号外。

可选邮箱绑定：启用邮箱后先 `POST /v1/auth/email/code`，再在原账号 Bearer 下 `POST /v1/auth/email/bind`，提交 destination/code。邮箱登录用 `POST /v1/auth/email/login`。只有 email 通道，手机号会被 schema 拒绝；发信走部署方配置的 SMTP（见 README），没配齐时返回 503「邮箱登录暂未开通」。

迁移0002会保留旧清单、账号和订阅，把旧邮箱注册记录映射为 email 身份；历史号码注册记录映射为 carrier 身份，今后必须取得运营商证明才可使用该号码登录。清空旧未使用验证码；不会保留任何号码发码能力。

## 电脑申请二维码 → 手机扫描 → 电脑确认

1. 已登录且已登记的电脑 `POST /v1/auth/qr/create`，返回 id、状态、到期时间和 qr_payload。客户端把这个 JSON 编成二维码；默认3分钟。它包含类型、协议版本、区域、已配置服务器和 qr_token，**不包含账号访问/刷新凭证**。
2. 手机先核对 region/server 是否属于其可信部署，不得自动导航或向任意扫码域名发送凭证；调用 `POST /v1/auth/qr/scan`，正文 qr_token/device_name，返回只有手机保存的 scan_token 和6位确认码。每个二维码只接受一次扫描；扫描响应丢失请电脑取消重建。
3. 原电脑 `GET /v1/auth/qr/{id}` 查看待登录手机名称和确认码，用户核对两端相同后，`POST /v1/auth/qr/{id}/confirm` 交 confirmation_code。名称由手机自报，不能仅凭名称确认；界面必须提示不是本人操作就取消。其它电脑会话、手机或其他账号都不能代确认。
4. 手机 `POST /v1/auth/qr/redeem` 交 scan_token，电脑确认前返回409；确认后原子创建新的 mobile 设备和独立会话，返回访问/刷新凭证、device_id、device_token。并发领取只有一个成功。手机将恢复凭证放系统钥匙串。
5. 原电脑可 `POST /v1/auth/qr/{id}/cancel`。超时、取消、原电脑会话退出/被踢、账号注销均不能领取。已领取后要撤销手机登录，应从设备列表踢下线；不能再“取消二维码”回滚已经发出的手机会话。

API 不直接生成位图，不要求云端依赖图形库；二维码图像由客户端根据 qr_payload 生成。电脑版已实现：设置 → 账号 →「手机扫码登录」显示二维码，手机扫描后电脑显示手机名称和确认码，用户核对后确认或取消。

## 平台申请清单（不要把密钥发进聊天）

| 平台 | 用户/企业管理员需要申请或开通 | 服务端环境变量 | 回调/客户端要求 |
|---|---|---|---|
| 钉钉 | 企业开发者账号、企业自建应用、登录授权能力、用户基础信息及按unionId查成员的权限、成员可见范围 | CLOUD_DINGTALK_CLIENT_ID、CLIENT_SECRET、CORP_ID | HTTPS_PUBLIC_URL/v1/auth/oauth/dingtalk/callback；平台控制台登记精确地址 |
| 飞书 | 企业自建应用（只认一家企业：填 TENANT_KEY）或商店应用（任何企业：CLOUD_FEISHU_ANY_TENANT=true，需 ISV 资质并通过应用商店审核）；登录能力/用户身份权限 | CLOUD_FEISHU_CLIENT_ID、CLIENT_SECRET、TENANT_KEY 或 ANY_TENANT | HTTPS_PUBLIC_URL/v1/auth/oauth/feishu/callback；按控制台要求登记域名 |
| 企业微信 | 企业主体、自建应用、AgentId、Secret、网页授权/扫码登录配置、企业应用可见范围、可信域名/IP | CLOUD_WECOM_CORP_ID、AGENT_ID、SECRET | HTTPS_PUBLIC_URL/v1/auth/oauth/wecom/callback；域名校验文件按控制台要求部署 |
| 阿里云号码认证 | 开通号码认证、一键登录 App、iOS bundle id/Android包名及签名、客户端 SDK 凭据；最小权限RAM身份允许GetMobile | CLOUD_CARRIER_PROVIDER=aliyun；CLOUD_ALIYUN_ACCESS_KEY_ID、ACCESS_KEY_SECRET | App集成号码认证 SDK；服务端不需要短信模板/短信签名，不发送验证码 |
| 极光认证 | 开通一键登录、AppKey/MasterSecret、移动包名/签名；按控制台生成号码加密公钥并安全保留RSA私钥 | CLOUD_CARRIER_PROVIDER=jverification；CLOUD_JVERIFICATION_APP_KEY、MASTER_SECRET、PRIVATE_KEY | App SDK取得loginToken；服务端Basic认证调用换号，RSA私钥解密phone |
| Google | Google Cloud项目、OAuth同意屏幕、所需平台OAuth client id（Android/iOS/Web）、包名/SHA或bundle id、按需审核 | CLOUD_GOOGLE_CLIENT_IDS='["客户端ID"]' | 原生SDK取带nonce的ID Token；没有服务端授权码换token，因此此路径不需要client secret |
| Apple | Apple Developer成员资格、开启Sign in with Apple的App ID，按需Services ID和关联主App ID | CLOUD_APPLE_CLIENT_IDS='["bundle或Services ID"]' | 原生SDK请求nonce、email scope；服务端校验原生令牌及授权码，需 Team/Key ID、服务器 p8、grant 加密密钥，原生/网页分别固定受众（APPLE.md） |
| 邮箱（可选） | 邮件服务（如阿里云邮件推送）、发信域名验证、SMTP 账号密码 | CLOUD_EMAIL_LOGIN_ENABLED=true；CLOUD_SMTP_HOST、PORT（465 SSL / 587 STARTTLS）、USER、PASSWORD、FROM、FROM_NAME | 默认关闭；开了没配 SMTP 时显示暂未开通、不发码 |

上表缩写的 CLIENT_ID/SECRET 等均带该行完整平台前缀。CLOUD_PUBLIC_URL 是最终 HTTPS 公网地址，必须与平台登记回调完全一致，不能用客户端提供的任意 redirect_uri。所有应用密钥由服务器秘密管理/0600环境文件注入；不提交仓库，不打进App。平台费用、主体资质和审核由用户选择，这次没有注册账号、购买服务或真实授权。

## 外部协议依据与验证边界

- Google 官方 ID Token 校验：https://developers.google.com/identity/gsi/web/guides/verify-google-id-token
- Apple 公钥与用户验证：https://developer.apple.com/documentation/signinwithapple/fetch-apple-s-public-key-for-verifying-token-signature
- 飞书开放平台：https://open.feishu.cn/document/authentication-management/access-token/obtain-user-access-token
- 钉钉开放平台：https://open.dingtalk.com/
- 企业微信扫码/网页授权：https://developer.work.weixin.qq.com/document/path/91019
- 阿里云号码认证 GetMobile：https://help.aliyun.com/zh/pnvs/developer-reference/api-dypnsapi-2017-05-25-getmobile
- 极光认证控制台与服务端文档入口：https://docs.jiguang.cn/jverification

这些是官方协议入口，不代表已完成实际租户配置。当前验证包括模拟HTTP协议、真正RSA签名ID Token校验和SQLite/PostgreSQL事务/并发测试；没有实际平台账号/运营商token，因此平台权限、主体类型、回调域名、SDK版本以及极光号码加密配置仍需上线前用用户申请的测试应用联调。号码适配器独立可替换，不把供应商差异扩散到账号或权益模型。

## 凭证轮换与扫码配对

访问令牌默认 1 小时。刷新令牌默认 90 天滑动续期，每次成功刷新同时替换两枚令牌并重新计算 90 天。会话默认没有绝对上限，可设置 CLOUD_SESSION_MAX_DAYS 为正整数指定天数。收到刷新响应后原子更新钥匙串；同一会话应串行刷新，并让中转 WebSocket 使用新的 Bearer 重连。再次使用上一枚刷新令牌会吊销该会话。设备恢复凭证有效 30 天，成功恢复时轮换；在线设备可用已绑定会话调用 `POST /v1/devices/proof` 提前更新。凭证丢失或过期后，先登录并移除失效设备，再登记和配对。Ed25519 离线权益只在已登记电脑使用，最迟 7 天过期，订阅提前到期或降级时进一步缩短。

登录类请求每 IP 每分钟 60 次、已识别的账号每小时 300 次。扫码登录和密钥配对共用每设备每分钟 30 次的窗口。登录按 IP、可识别的配对按设备累计验证失败，连续 30 次触发 5 分钟临时封禁。所有限额可配置。部署时配置准确的可信反代 IP，所有用户通过同一未识别代理登录会共享限频。

手机扫码登录成功后已取得自己的设备身份。要收发清单请求、操作和结果，还需进行密钥配对：电脑与手机各自生成 X25519 密钥，分别扫描对方二维码并固定公钥，服务端登记指纹、端点和配对编号。业务私钥只在两端，微信/会议的额度 HMAC 密钥只在电脑。完整交换顺序及二进制格式见 [API.md](API.md)。

### 专用内测账号

部署数据库升级至 0007 后，管理员可以单独开通一个普通产品账号用于跨平台验收。它的登录入口不对外公开：只在开发版桌面端（打开开发开关）和不公开的授权地址上出现，见 `DEV-ACCOUNT.md`。它拥有独立的用户 ID、长期 Pro 和标准设备会话。公众邮箱仍通过验证码登录。

开发者账号的开通、换密码和一键吊销见 `DEV-ACCOUNT.md`。在账号服务的工作目录、生产虚拟环境及相同的数据库环境下运行 `python -m superlist_cloud.dedicated provision`，将随机密码通过受保护的标准输入传入。轮换使用 `rotate`，立即停用使用 `revoke`。轮换和停用都会撤销该账号的现有服务端会话，停用同时关闭其 Pro；离线设备沿用原有签名凭证的有效期。命令不接受命令行密码。生产库只保存带独立随机盐的 scrypt 校验值。

桌面新安装默认连接 `https://hyperlist.replog.top`。显式配置的账号服务优先；老 Mac 内测包未登录且使用原本机地址时，升级会询问是否切换，已登录账号沿用原服务。
