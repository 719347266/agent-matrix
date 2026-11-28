"""本机号码认证服务商边界。没有短信发送能力。"""

import base64
import hashlib
import hmac
import re
import secrets
from datetime import datetime, UTC
from urllib.parse import quote, urlencode
from typing import Protocol
import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import padding
from .identity_providers import configured, VerifiedIdentity
from .common import fail


class CarrierVerifier(Protocol):
    def ready(self): ...
    def verify(self, *, carrier_token: str) -> VerifiedIdentity: ...


def identity(phone):
    phone = str(phone)
    if re.fullmatch(r"1[3-9]\d{9}", phone):
        phone = "+86" + phone
    if not re.fullmatch(r"\+861[3-9]\d{9}", phone):
        fail(
            401,
            "CARRIER_INVALID",
            "号码认证没有返回有效的本机号码，请重新获取运营商认证令牌",
        )
    return VerifiedIdentity("carrier", "cn", phone)


class AliyunCarrier:
    """阿里云号码认证 GetMobile（RPC 2017-05-25），服务端签名换号。"""

    def __init__(self, settings, transport=None):
        self.settings, self.transport = settings, transport

    def ready(self):
        configured(
            self.settings.aliyun_access_key_id, self.settings.aliyun_access_key_secret
        )

    def verify(self, *, carrier_token):
        self.ready()
        params = {
            "Action": "GetMobile",
            "Version": "2017-05-25",
            "Format": "JSON",
            "AccessKeyId": self.settings.aliyun_access_key_id,
            "SignatureMethod": "HMAC-SHA1",
            "SignatureVersion": "1.0",
            "SignatureNonce": secrets.token_urlsafe(24),
            "Timestamp": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "AccessToken": carrier_token,
        }
        canonical = urlencode(sorted(params.items()), quote_via=quote, safe="~")
        string = "POST&%2F&" + quote(canonical, safe="~")
        params["Signature"] = base64.b64encode(
            hmac.new(
                (self.settings.aliyun_access_key_secret + "&").encode(),
                string.encode(),
                hashlib.sha1,
            ).digest()
        ).decode()
        with httpx.Client(
            timeout=10, follow_redirects=False, transport=self.transport
        ) as client:
            response = client.post("https://dypnsapi.aliyuncs.com/", data=params)
            response.raise_for_status()
            data = response.json()
        if data.get("Code") != "OK":
            fail(
                401,
                "CARRIER_REJECTED",
                "本机号码认证未通过，请在手机上重新获取认证令牌后再试",
            )
        return identity(data["GetMobileResultDTO"]["Mobile"])


class JVerificationCarrier:
    """极光一键登录服务端换号接口，RSA 私钥解密号码。"""

    def __init__(self, settings, transport=None):
        self.settings, self.transport = settings, transport

    def ready(self):
        configured(
            self.settings.jverification_app_key,
            self.settings.jverification_master_secret,
            self.settings.jverification_private_key,
        )

    def verify(self, *, carrier_token):
        self.ready()
        with httpx.Client(
            timeout=10, follow_redirects=False, transport=self.transport
        ) as client:
            response = client.post(
                "https://api.verification.jpush.cn/v1/web/loginTokenVerify",
                auth=(
                    self.settings.jverification_app_key,
                    self.settings.jverification_master_secret,
                ),
                json={"loginToken": carrier_token},
            )
            response.raise_for_status()
            data = response.json()
        if data.get("code") != 8000:
            fail(
                401,
                "CARRIER_REJECTED",
                "本机号码认证未通过，请在手机上重新获取认证令牌后再试",
            )
        key = serialization.load_pem_private_key(
            self.settings.jverification_private_key.replace("\\n", "\n").encode(),
            password=None,
        )
        phone = key.decrypt(
            base64.b64decode(data["phone"], validate=True), padding.PKCS1v15()
        ).decode()
        return identity(phone)
