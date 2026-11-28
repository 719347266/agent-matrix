"""配对设备使用的线协议参考实现；云端服务不会导入此模块。"""

import base64
import hashlib
import os
import struct
from uuid import UUID

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.hkdf import HKDF


def fingerprint(public_bytes):
    if len(public_bytes) != 32:
        raise ValueError("X25519 公钥必须为 32 字节")
    return hashlib.sha256(public_bytes).hexdigest()


def direction_key(private_key, scanned_public_bytes, pair_id, sender_id, recipient_id):
    """对端公钥来自扫码并在本机固定；为发送和返回方向分别派生密钥。"""
    shared = private_key.exchange(
        X25519PublicKey.from_public_bytes(scanned_public_bytes)
    )
    context = b"superlist-relay-v1" + UUID(sender_id).bytes + UUID(recipient_id).bytes
    return HKDF(
        algorithm=hashes.SHA256(), length=32, salt=UUID(pair_id).bytes, info=context
    ).derive(shared)


def associated_data(pair_id, sender_id, recipient_id, message_id, sent_at):
    return (
        b"SLR1"
        + b"".join(
            UUID(v).bytes for v in (pair_id, sender_id, recipient_id, message_id)
        )
        + struct.pack(">Q", sent_at)
    )


def seal(key, plaintext, aad):
    nonce = os.urandom(12)
    return base64.b64encode(
        nonce + ChaCha20Poly1305(key).encrypt(nonce, plaintext, aad)
    ).decode("ascii")


def unseal(key, encoded, aad):
    blob = base64.b64decode(encoded, validate=True)
    return ChaCha20Poly1305(key).decrypt(blob[:12], blob[12:], aad)


def open_message(
    key, pair_id, sender_id, recipient_id, envelope, remember_once, current_time
):
    """检查扫码固定的路由和时间，验签后才在端侧可靠存储中登记消息号。"""
    route = (pair_id, sender_id, recipient_id)
    if route != tuple(envelope[k] for k in ("pair_id", "sender_id", "recipient_id")):
        raise ValueError("密文路由与本机配对不匹配")
    sent_at = envelope["sent_at"]
    if not current_time - 86400 <= sent_at <= current_time + 300:
        raise ValueError("密文已过期或设备时间不一致")
    message_id = envelope["message_id"]
    aad = associated_data(*route, message_id, sent_at)
    plaintext = unseal(key, envelope["ciphertext"], aad)
    # 客户端应在本地事务内以 (pair_id,sender_id,message_id) 唯一插入，并和待处理操作一起提交。
    if not remember_once(pair_id, sender_id, message_id):
        raise ValueError("此消息已处理")
    return plaintext
