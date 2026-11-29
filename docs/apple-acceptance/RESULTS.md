# Apple / 邮箱认证验收（2026-11-29）

- cloud 全套 pytest：130 passed，33.76 秒；包括真实 RS256 / ES256 签名和假 Apple HTTPS，原生精确 aud/nonce/iss/expiry、篡改签名、多受众、code/state 重放、form_post、取消、隐藏邮箱及后续授权、同一主体跨 Mac/iOS、绑定冲突、加密 grant、注销撤销/手动兜底、签名通知、邮箱限频/一次性/过期/尝试限制。
- 桌面 Python discover：974 tests，72.393 秒，OK。
- node tests/test_client.cjs、test_client_live.cjs、test_client_navigation.cjs：全部通过；新增原生桥成功/取消/错state/客户端不匹配/缺能力与邮箱共存检查。
- JS script 的 new Function 解析由导航测试执行；git diff --check 通过。
- xcrun swiftc 编译 macOS 原生桥及完整 AgentMatrixMonitor 壳通过；隔离 app 位于 build/apple-check/超级清单-final.app。
- codesign --verify --deep --strict 通过；签名实际为 adhoc、TeamIdentifier 未设置，所以该产物不会显示原生 Apple 能力。未安装/启动该 app，未改现有签名或 profile。
- iOS SDK 27.1、target arm64-apple-ios16.0 编译 AppleSignIn.swift 与 AppleLoginExample.swift 为 Swift module 通过。未上机、未生成完整 iOS 产品、未提交 App Store。
- Alembic 0005 的模型一致性与已有迁移回归包含在云端全套测试内，全部使用隔离 SQLite，没有迁移真实库。

## 真实浏览器、虚构账号

入口 http://127.0.0.1:48011/，假 Apple 平台服务 48010。启动方式见 cloud/APPLE.md。实际使用现有电脑版页面 + cloudaccount transport/受保护本地状态 + 真实云端路由；仅 Apple HTTPS 和邮件投递由测试替身承担。

实际点击通过 Apple 登录 → 虚构 Apple 页面授权 → POST form_post → code exchange / 验签 → 原发起端领取 → 设备登记 → 显示 fictional@privaterelay.appleid.com。没有要求补真实邮箱。

实际点击注销账号并确认，收到注销已申请；撤销注销后退出。随后使用 fictional-login@example.com 发送虚构邮件验证码，输入本测试实例生成的码，成功登录并显示邮箱 · 国内。此验证码仅来自本机测试，未发送真实邮件，未读取用户邮箱。

截图：apple-hidden-email.webp、email-login.webp。均不含真实业务数据。

## 本次配置检查与部署边界

按用户指定只读查看其 Chrome 的 App Store Connect：已登录，显示 YUHAO LIN 和几个现有应用。Developer 标识管理入口仍要求单独登录，因此没有猜 Team ID/Key ID，没有读取或操作朋友账号，没有注册/更改应用、Services ID、密钥、域名或回调。现有 Mac Bundle ID 保持 com.agent-matrix.monitor。

完整可配置代码不等于真实 Apple 登录已上线。外网服务不可达、备案暂停；真实签名/profile、p8、同团队主 App/Services ID 分组与 HTTPS 回调尚缺。正式邮件配置也未更改。未切 live、未重启生产或既有后台。既有开发 Miles/8888 保护继续测试通过。

注意：并行进行的侧栏提交 e454b50 已收进本次早期 Apple 前端入口代码；本提交补齐对应后端、原生桥、测试和文档。部署必须包含完整后续提交，不应单独取早期 UI 片段。
