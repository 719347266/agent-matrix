"""正式安装包里的提示词不放明文：打包时（tools/protect.py）把 prompts/**/*.md 加密成 .md.enc，运行时只在内存里解开。

这是「提高拆解门槛」，不是密码学意义上的保密：密钥随包带着（拆成几段藏在 _pk 模块里），程序要读提示词就必须能解开。
开发树里没有 _pk，提示词保持明文，一切照旧。算法只用标准库：HMAC-SHA256 做的计数器流密码 + HMAC 校验，没有新依赖。
"""
import hashlib
import hmac
import os

MAGIC = b"SLP1"


def _stream(key, nonce, n):
    out, i = bytearray(), 0
    while len(out) < n:
        out += hmac.new(key, nonce + i.to_bytes(8, "big"), hashlib.sha256).digest()
        i += 1
    return bytes(out[:n])


def encrypt(key, data):
    nonce = os.urandom(16)
    body = bytes(a ^ b for a, b in zip(data, _stream(key, nonce, len(data))))
    tag = hmac.new(key, MAGIC + nonce + body, hashlib.sha256).digest()
    return MAGIC + nonce + body + tag


def decrypt(key, blob):
    if blob[:4] != MAGIC or len(blob) < 52:
        raise ValueError("提示词文件已损坏")
    nonce, body, tag = blob[4:20], blob[20:-32], blob[-32:]
    if not hmac.compare_digest(tag, hmac.new(key, MAGIC + nonce + body, hashlib.sha256).digest()):
        raise ValueError("提示词文件已损坏")
    return bytes(a ^ b for a, b in zip(body, _stream(key, nonce, len(body))))


def key():
    """The build's key, or None in a development checkout (prompts are plain files there)."""
    try:
        from . import _pk
    except ImportError:
        return None
    return _pk.key()
