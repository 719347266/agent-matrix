# Apple 登录：部署与验证边界

本期实现原生 Apple 授权 + 服务端授权码交换，以及完整网页 form_post 回调。没有真实 Apple 端到端上线：当前公网后端不可用，备案暂停；没有注册/修改应用、DNS 或服务器，没有安装新的 Mac App。

## 准备与分组

- 现有 Mac Bundle ID：com.agent-matrix.monitor。尚未核实该标识在用户团队中的归属，不覆盖其它产品。
- 用户已表示有付费开发者账号。2026-11-29 只读看到 App Store Connect 已登录、显示 YUHAO LIN 及多个已有应用；Apple Developer 的 Certificates, Identifiers & Profiles 入口仍要求单独登录。App Store Connect 的数字提供方 ID不是 Team ID，不能拿它填 CLOUD_APPLE_TEAM_ID。
- 需要团队实际的主 App ID、Mac 和 iOS App ID（同一团队、Sign in with Apple 分组）、网页 Services ID、Key ID 与 p8、有效 HTTPS return URL。官方网页配置要求关联已支持 Apple 登录的 App Store App；不能为图方便把超级清单绑到不相关已有 App。
- 本期未选定或新建 iOS Bundle ID。样例读取真实工程 Bundle.main.bundleIdentifier，后端拒绝未登记 ID。Apple sub 是账号键；同一分组同一 sub 会映射同一账号，同邮箱不会合并。
- 国内/海外仍是各自部署、数据库、会话、密钥。国内也可提供 Apple；UI 只按服务器方法声明与当前客户端能力选择，不暗中跨区。

## 配置（秘密不得进入聊天或 git）

CLOUD_APPLE_CLIENT_IDS：JSON 原生 Bundle ID 列表，不放 Services ID。
CLOUD_APPLE_SERVICE_ID：网页 Services ID，与原生 ID 分开。
CLOUD_APPLE_TEAM_ID、CLOUD_APPLE_KEY_ID：从已确认开发者团队读取，不能推测。
CLOUD_APPLE_PRIVATE_KEY_PATH：仅服务器可读的 P-256 PKCS8 p8 文件，权限 0600。
CLOUD_APPLE_TOKEN_ENCRYPTION_KEY：独立 Fernet 密钥；安全保留并随加密授权备份，不能用 JWT 密钥代替。
CLOUD_PUBLIC_URL：固定 HTTPS 域名，不接受 IP、localhost、userinfo、query、fragment。
CLOUD_EMAIL_LOGIN_ENABLED=true 与原 SMTP 配置：保留邮箱验证码入口，用户无需交邮箱密码或读信权限。

通过迁移 0005 增加 flow 的 mode/client_id/error/加密grant，apple_grants 表和邮箱转发标记。只在隔离数据库迁移验证，正式库尚未执行迁移。

## 流程

原生：start(mode=native,client_id) → AuthenticationServices 携带 nonce/state → complete(id_token,code,state,flow_token)。服务器先严格验签原生 token，再用服务端 ES256 client_secret 交换 code，核对交换所得 token 的 aud/nonce/sub。p8 不到客户端。

网页：start(mode=browser) → 官方 authorize，response_type=code、scope=name email、response_mode=form_post → POST /v1/auth/oauth/apple/callback → 服务器交换/验证/加密暂存 → 发起端持 flow_token complete 一次领取。Apple GET callback 被拒。user 字段和浏览器提交的 email/name/id_token 不能冒充身份。

网页回调出错会记录固定错误码，发起端收到明确错误；取消持 proof 后生效，不能只凭 state 从另一台设备取消。所有请求均适用认证限频，无令牌/授权码查询日志。重复 state、授权码、错误 nonce、其它 App 或 Services ID 的 token 全部拒绝。

## 撤销与注销

每次完整授权取得的 refresh token 单独加密保留，不仅保留最后一个设备的授权。完成身份绑定后移入用户 grant；未完成/冲突的授权以加密 escrow 暂存，维护任务重试撤销过期授权后再清理 flow。

POST /v1/account/deletion 会撤销保存的全部 Apple refresh token，再进入现有注销冷静期。符合 TN3194：历史账号缺令牌或 Apple 服务暂不可达时，仍允许注销，回执说明 manual 并提供 https://account.apple.com/ 手动撤销入口；不得强迫重新登录才让用户注销。冷静期结束后现有维护任务删除云端账号及级联的凭据；本机业务事项不会被账号接口删除。用户须按回执完成未自动成功的 Apple 撤销。本期没有独立后台重试“已提交账号注销但 Apple 撤销失败”的任务队列，依赖手动指引；过期未完成授权的 escrow 重试由 maintain 提供。

Apple Developer 配置服务端通知 URL：HTTPS_PUBLIC_URL/v1/auth/apple/notifications。只接受 Apple RS256 签名、可信 aud/iss、最近 7 天 iat、jti 去重；consent-revoked/account-deleted 撤销超级清单会话与加密 Apple token，保留独立账户数据等待用户按产品注销流程处理，避免撤销某登录方式误删已绑定邮箱的数据；email-enabled/disabled 更新转发状态。需要在 Developer 后台登记端点后才能接收真实事件；本期没有启用真实通知、没有实现每日 Apple refresh_token 有效性巡检，因此未投递的 Apple 通知只能由原生 credentialState 检查/后续重新授权发现。Mac 原生壳监听凭据撤销并检查状态；页面退出对应 Apple 会话。

隐藏邮箱不要求补填真实邮箱。若需给隐藏邮箱发产品邮件，需在 Apple 注册发信来源并配置 SPF/DKIM；本期未登记发信域名。身份 email 字段不用于自动绑定；显式邮箱绑定仍需验证码所有权证明。

## 邮箱验证码

默认同邮箱 60 秒间隔、每小时 5 次。正式环境拒绝小于 60 秒或无限/大于每小时 10 次的发送配置；既有限频按 IP/账号继续累计。验证码默认 5 分钟、5 次尝试、成功一次消耗，重发使旧码失效，SMTP 失败也消耗发送额度。保留开发环境 Miles/8888 防护，正式环境禁止开启测试账号。未配置 SMTP 的正式服务不显示可用邮箱登录。

## 官方依据（2026-11-29 直接读取官方文档）

- https://developer.apple.com/documentation/signinwithapplerestapi/request-an-authorization-to-the-sign-in-with-apple-server.
- https://developer.apple.com/documentation/signinwithapplerestapi/generate-and-validate-tokens
- https://developer.apple.com/documentation/signinwithapplerestapi/revoke-tokens
- https://developer.apple.com/documentation/signinwithapple/configuring-your-environment-for-sign-in-with-apple
- https://developer.apple.com/help/account/configure-app-capabilities/group-apps-for-sign-in-with-apple
- https://developer.apple.com/documentation/signinwithapple/processing-changes-for-sign-in-with-apple-accounts
- https://developer.apple.com/documentation/technotes/tn3194-handling-account-deletions-and-revoking-tokens-for-sign-in-with-apple

## 隔离验收

PYTHONPATH=src:cloud cloud/.venv/bin/python tests/serve_apple_preview.py 启动 48011 电脑版和 48010 虚构 Apple/邮箱服务。临时独立 SQLite、自动生成虚构 RSA/EC key、固定本机 HTTP；Apple authorize 页面只接受虚构用户。完整真实签名/code exchange/form_post/领取/设备登记经真实路由执行，只有 Apple HTTPS 传输被替换。发码仅允许 fictional-login@example.com，永不发送真实邮件；/preview/mail 只显示本测试实例的虚构验证码。脚本在 tests 中，正式 create_app 不含这些路由。

## 真实本机认证进展（更新，取代上述“尚未配置”的早期记录）

用户已明确选定 YUHAO LIN / ZMN7Q8RTTG。已为本产品注册 Hyper List Superlist / com.agent-matrix.monitor，并开通 Sign in with Apple；专用Key 8665Z88BX5仅绑定本App。已注册当前Mac并生成匹配现有Apple Development证书的HyperList Mac Development profile（到期2027-11-29）。未改其它App、未创建Services ID、未改DNS或公网服务。

本机真实服务127.0.0.1:48020使用正式AppleOAuth、官方JWKS与Apple token接口，无Mock、无test_login、无开发发码替身。用户已在真正签名的WKWebView App内完成Apple授权。服务端读回：Apple身份已建立、隐藏邮箱、设备登记成功，真实库1个账号/2次完整原生授权及加密grant。未记录或展示真实token与私钥。

此前“登录成功但进不去”是引导错误等待listener心跳，与Apple授权无关；引导条件已经修正。既有本机资料归属须本人确认，不能自动绑定到新账号。此处成功仅表示真实本机原生认证，不表示公网网页版或手机完整产品已上线。邮箱验证码代码保留；当前真实本机认证服务未配SMTP，明确不可发送真实验证码，未伪造成功。

私钥/profile/密钥环境文件保存在用户Library/Application Support/Superlist下受保护目录，未进git。实际App安装前保留原包和业务SQLite备份，后台FDA helper不重签。
