# 发版检查清单

打包只用一条命令：`python3 tools/package.py`（测试 → Mac 签名 dmg + Windows 虚拟机构建，放进「下载/超级清单-<版本>」）。对外发加 `--notarize --publish`。用法见脚本开头。

每次对外发版前逐条确认（`python tools/mac_release.py doctor` 会检查其中的签名与公钥项）。

1. **会员公钥**：`src/agent_matrix/trust.py` 的 `BUILT_IN` 必须含生产账号服务的 Ed25519 公钥（`curl https://<生产服务>/.well-known/entitlement-key`，取 `public_key_pem` 转十六进制）。只有开发钥时，生产凭证会被判为不受信，所有用户降级为免费版。换签名私钥时：先把新公钥加进 `BUILT_IN` 发版，再让服务器换钥，两把并存一段时间。
2. **测试全绿**：`PYTHONPATH=src python -m unittest discover -s tests`、`node tests/test_client.cjs`、`test_client_live.cjs`、`test_client_navigation.cjs`、`cd cloud && pytest`。
3. **安装包保护（Mac 和 Windows 都要）**：包里不能有 `agent_matrix` 的 `.py` 源码和明文 `prompts/**/*.md`。构建后用包里自带的 Python 运行 `python tools/protect.py build <…/agent_matrix>`（Windows 的 `windows/build.ps1` 已内置），再 `python tools/protect.py check <包>`。`tools/mac_release.py sign` 遇到没保护的包会拒绝签名（内部测试包才可加 `--allow-unprotected`，不能公开分发）；`mac_release.py doctor --app <包>` 会检查。选字节码而不是 Nuitka 的理由见 `tools/protect.py` 开头；第二期再用 Nuitka 编 membership / cloudaccount / trust 三个关键模块。
4. **Mac 包**：Developer ID 签名 + Apple 公证 + 钉票（`tools/mac_release.py all`），`spctl` 通过；描述文件是 Developer ID 类型。
5. **Windows 包**：tag `v*` 触发 CI 构建；包内不出现会员页、价格、升级入口、「微信仅 Pro」文案。
6. **发布渠道**：安装包只传到公开仓库 `MILESMAKMAK/hyperlist-releases`（`tools/publish_release.py` / `tools/mac_release.py upload`）；代码只在私有仓库 `MILESMAKMAK/hyperlist`。
7. **仓库里没有密钥**：p8、SMTP 密码、账号库、`state/`、`logs/` 不入库；Release 说明不含内部信息。
8. **云端**：`CLOUD_ENTITLEMENT_PRIVATE_KEY` 只在服务器环境变量；`plans.json` 的价格与额度和界面一致。
