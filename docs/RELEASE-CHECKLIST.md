# 发版检查清单

每次对外发版前逐条确认（`python tools/mac_release.py doctor` 会检查其中的签名与公钥项）。

1. **会员公钥**：`src/agent_matrix/trust.py` 的 `BUILT_IN` 必须含生产账号服务的 Ed25519 公钥（`curl https://<生产服务>/.well-known/entitlement-key`，取 `public_key_pem` 转十六进制）。只有开发钥时，生产凭证会被判为不受信，所有用户降级为免费版。换签名私钥时：先把新公钥加进 `BUILT_IN` 发版，再让服务器换钥，两把并存一段时间。
2. **测试全绿**：`PYTHONPATH=src python -m unittest discover -s tests`、`node tests/test_client.cjs`、`test_client_live.cjs`、`test_client_navigation.cjs`、`cd cloud && pytest`。
3. **Mac 包**：Developer ID 签名 + Apple 公证 + 钉票（`tools/mac_release.py all`），`spctl` 通过；描述文件是 Developer ID 类型。
4. **Windows 包**：tag `v*` 触发 CI 构建；包内不出现会员页、价格、升级入口、「微信仅 Pro」文案。
5. **发布渠道**：安装包只传到公开仓库 `MILESMAKMAK/hyperlist-releases`（`tools/publish_release.py` / `tools/mac_release.py upload`）；代码只在私有仓库 `MILESMAKMAK/hyperlist`。
6. **仓库里没有密钥**：p8、SMTP 密码、账号库、`state/`、`logs/` 不入库；Release 说明不含内部信息。
7. **云端**：`CLOUD_ENTITLEMENT_PRIVATE_KEY` 只在服务器环境变量；`plans.json` 的价格与额度和界面一致。
