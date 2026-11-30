"""会员凭证的签名公钥：内置在程序里，不从本机文件或账号服务地址「学」来。

电脑端只认这里列出的 Ed25519 公钥签的会员凭证。改 state/cloud/pinned.json、改 config.yaml 里的账号服务地址
指向自己搭的服务，都换不来别的公钥。账号服务换签名私钥时，先把新公钥加进来发版，再让服务器换钥（两把并存一段时间）。

开发与测试可用环境变量 SUPERLIST_TRUSTED_KEYS（逗号分隔的十六进制公钥）临时多认几把；这不是防线，见
docs/MEMBERSHIP-SECURITY.md 的威胁模型。
"""
import os
import re

BUILT_IN = {
    "55193417b44ceef3bc1a04abb6947a36d4b25fb17de63d20cbcb3f8402d5f709": "global",  # 腾讯云新加坡账号服务
    # 京东云正式账号服务（kid 5a0358e052375af5）和原本机开发服务
    "45a997a61491f5d5103a2410d367a74f962fffddfe59c968f087518ecea10951": "cn",
    "832403724eda572dbfe3a77d18be70aba72ac069940a92a6b62ad48b6ce3514f": "cn",
}
ENV = "SUPERLIST_TRUSTED_KEYS"
# 发版检查：生产账号服务的公钥必须在 BUILT_IN 里，且不能只有开发钥。开发钥的标记在这里，tools/mac_release.py doctor 会查
DEV_KEYS = {"832403724eda572dbfe3a77d18be70aba72ac069940a92a6b62ad48b6ce3514f"}   # 本机开发账号服务（127.0.0.1:48020）


def production_ready():
    """True once a key that is not a development key is built in."""
    return any(k not in DEV_KEYS for k in BUILT_IN)


def extra():
    return {k.lower() for k in re.split(r"[,\s]+", os.environ.get(ENV, "")) if re.fullmatch(r"[0-9a-fA-F]{64}", k)}


def trusted(key_hex, server=None):
    key = str(key_hex or "").lower()
    if server:
        from urllib.parse import urlsplit
        if urlsplit(server).hostname not in {"127.0.0.1", "::1", "localhost"} and key in DEV_KEYS:
            return False
    return key in BUILT_IN or key in extra()
