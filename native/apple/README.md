# Apple 原生认证接入

本目录不是完整的 iOS App。AppleSignIn.swift 是 macOS/iOS 共用的 AuthenticationServices 授权协调器；AppleLoginExample.swift 是可编译的 iOS SwiftUI 登录界面样例，包含 Apple 和邮箱验证码入口、服务端 complete 和钥匙串保存。

## macOS

现有产品 Bundle ID 是 com.agent-matrix.monitor，保持不变。macapp/AppleLoginBridge.swift 安装到现有 WKWebView，只接受与本机客户端完全同源的主 frame；使用 WKScriptMessageHandlerWithReply 返回短期 Apple 凭据。超级清单自己的访问/刷新令牌继续由 Python 保存在本机受保护目录，不回传页面。UI 从服务器 methods 和原生壳能力共同决定入口。

原生 Apple 登录的准备条件：

1. 用户确认的 Apple Developer 团队注册/持有该 App ID，开启 Sign in with Apple。
2. 使用该团队支持此能力的正式签名（开发调试用 Apple Development，分发按渠道使用 Developer ID / App Store 签名），并嵌入匹配的 provisioning profile 和带 com.apple.developer.applesignin=[Default] 的 entitlement；还需按分发渠道完成公证/审核。
3. 后端配置该 Bundle ID、同一主 App 分组的 p8 签名参数、独立 token 加密密钥。

build.sh 默认仍为 ad-hoc；原生桥会返回 unavailable，不会伪装具备 Apple 登录能力。可选 APPLE_SIGN_IDENTITY / APPLE_PROVISION_PROFILE / APPLE_ENTITLEMENTS 只由部署者提供，不猜值。先通过 SUPERLIST_BUILD_OUTPUT 输出到隔离目录；该模式在安装/杀进程/launchctl 之前退出。

    SUPERLIST_PYTHON=/绝对路径/.venv/bin/python SUPERLIST_BUILD_OUTPUT=/不存在的输出目录/超级清单.app zsh macapp/build.sh

不要把真实 p8、profile、证书、令牌放进仓库。服务器签名 p8 不属于 App bundle，不得作为客户端资源。

## iOS

在自己的 iOS 工程加入上述两个 Swift 文件，显示 AppleLoginExample；Info.plist 的 SuperlistServerURL 是本次选择区域的固定 HTTPS 服务地址。Bundle Identifier 必须是后台 apple_client_ids 中已登记的 iOS App ID，开启 Sign in with Apple capability。iOS App ID 与 Mac 主 App/Services ID 在同一团队分组，才能以同一 Apple sub 进入同一超级清单账户；不使用邮箱合并身份。

样例把账号会话作为一个 JSON 原子写入钥匙串，以服务器 URL 分隔国内/海外，使用 ThisDeviceOnly。不展示、不打印令牌。生产接入还需继续实现设备登记/配对、串行刷新和凭据轮换、退出/账号注销界面、App 生命周期的 getCredentialState 检查，以及完整的清单/离线/同步 UI。这些既有服务端接口见 cloud/API.md；本期未创建完整手机项目、未签名上机、未发布 App Store。样例包含授权撤销通知清理本机钥匙串；服务器签名通知会撤销会话，实际 App 应处理后续 401 并同步清理本地凭据。

## 原生协议

POST /v1/auth/apple/start

    {"mode":"native","client_id":"实际的 Bundle ID"}

响应：state、flow_token、nonce、expires_at、client_id、mode、nonce_mode=raw。nonce 原样赋给 ASAuthorizationAppleIDRequest.nonce，state 原样赋给 request.state。flow_token 只存在发起端，绝不发给 Apple。

POST /v1/auth/apple/complete

    {"state":"…","flow_token":"…","id_token":"Apple 返回值","code":"Apple authorizationCode"}

服务器校验原生 ID token 的 RS256 / 固定官方 JWKS / iss / exp / iat / 精确 aud / nonce，再使用同一个 client_id 服务端交换 code 并核对第二枚 token 与 subject。只接受代码和令牌都完整的流程。同一 state/proof 只可领取一次。只收到 user/email 不足以登录；隐藏邮箱与后续无邮箱都正常。

POST /v1/auth/apple/cancel 提交 state、flow_token。取消后再次完成被拒。用户取消原生系统弹窗不弹“登录成功”。

邮箱：/v1/auth/email/code → /v1/auth/email/login，仅收验证码。独立身份默认不与同邮箱 Apple 身份合并。绑定必须先登录主账号，再走 /v1/account/identities/apple/start 或 /v1/auth/email/bind，服务端核验所有权并拒绝已有账号冲突。
