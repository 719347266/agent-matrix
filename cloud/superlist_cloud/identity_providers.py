"""平台身份适配器。只返回经平台验证的身份，不持久化平台访问令牌。"""

from dataclasses import dataclass, asdict
from urllib.parse import urlencode
import hmac
import jwt
import httpx
from jwt import PyJWKClient
from .common import fail


@dataclass(frozen=True)
class VerifiedIdentity:
    provider: str
    tenant: str
    subject: str
    email: str | None = None
    email_private: bool = False

    def data(self):
        if (
            not self.subject
            or len(self.subject) > 254
            or not self.tenant
            or len(self.tenant) > 200
        ):
            fail(
                401,
                "IDENTITY_INVALID",
                "平台未返回有效的企业和用户身份，请换一种登录方式或联系管理员",
            )
        return asdict(self)


def configured(*values):
    if not all(values):
        fail(
            503,
            "LOGIN_NOT_CONFIGURED",
            "这个登录方式尚未配置，请选择其它登录方式，或请管理员配置应用及回调地址",
        )


def checked(response):
    response.raise_for_status()
    payload = response.json()
    if (
        payload.get("errcode", 0) != 0
        or payload.get("code", 0) not in {0, "0", None}
        or payload.get("error")
    ):
        fail(
            401,
            "PROVIDER_REJECTED",
            "平台未通过此次授权，请重新授权登录；若持续失败请联系管理员核对应用权限",
        )
    return payload


class EnterpriseOAuth:
    def __init__(self, settings, provider, transport=None):
        self.settings, self.provider, self.transport = settings, provider, transport

    @property
    def callback(self):
        return (
            self.settings.public_url.rstrip("/")
            + f"/v1/auth/oauth/{self.provider}/callback"
        )

    def ready(self):
        s = self.settings
        if self.provider == "dingtalk":
            configured(
                s.dingtalk_client_id, s.dingtalk_client_secret, s.dingtalk_corp_id
            )
        elif self.provider == "feishu":
            configured(s.feishu_client_id, s.feishu_client_secret,
                       "any" if s.feishu_any_tenant else s.feishu_tenant_key)
        else:
            configured(s.wecom_corp_id, s.wecom_agent_id, s.wecom_secret)

    def authorization_url(self, state, nonce):
        self.ready()
        s = self.settings
        if self.provider == "dingtalk":
            return "https://login.dingtalk.com/oauth2/auth?" + urlencode(
                {
                    "redirect_uri": self.callback,
                    "response_type": "code",
                    "client_id": s.dingtalk_client_id,
                    "scope": "openid",
                    "state": state,
                    "prompt": "consent",
                }
            )
        if self.provider == "feishu":
            return (
                "https://accounts.feishu.cn/open-apis/authen/v1/authorize?"
                + urlencode(
                    {
                        "client_id": s.feishu_client_id,
                        "redirect_uri": self.callback,
                        "response_type": "code",
                        "state": state,
                    }
                )
            )
        return "https://login.work.weixin.qq.com/wwlogin/sso/login?" + urlencode(
            {
                "login_type": "CorpApp",
                "appid": s.wecom_corp_id,
                "agentid": s.wecom_agent_id,
                "redirect_uri": self.callback,
                "state": state,
            }
        )

    def verify(self, *, code, nonce=None):
        self.ready()
        s = self.settings
        with httpx.Client(
            timeout=10, follow_redirects=False, transport=self.transport
        ) as client:
            if self.provider == "dingtalk":
                token = checked(
                    client.post(
                        "https://api.dingtalk.com/v1.0/oauth2/userAccessToken",
                        json={
                            "clientId": s.dingtalk_client_id,
                            "clientSecret": s.dingtalk_client_secret,
                            "code": code,
                            "grantType": "authorization_code",
                        },
                    )
                )
                info = checked(
                    client.get(
                        "https://api.dingtalk.com/v1.0/contact/users/me",
                        headers={"x-acs-dingtalk-access-token": token["accessToken"]},
                    )
                )
                # OAuth unionId 本身不证明属于配置企业；用该企业应用凭证映射成员 userid。
                app_token = checked(
                    client.get(
                        "https://oapi.dingtalk.com/gettoken",
                        params={
                            "appkey": s.dingtalk_client_id,
                            "appsecret": s.dingtalk_client_secret,
                        },
                    )
                )["access_token"]
                member = checked(
                    client.post(
                        "https://oapi.dingtalk.com/topapi/user/getbyunionid",
                        params={"access_token": app_token},
                        json={"unionid": info["unionId"]},
                    )
                )["result"]
                return VerifiedIdentity(
                    "dingtalk", s.dingtalk_corp_id, member["userid"]
                )
            if self.provider == "feishu":
                token = checked(
                    client.post(
                        "https://open.feishu.cn/open-apis/authen/v2/oauth/token",
                        json={
                            "grant_type": "authorization_code",
                            "client_id": s.feishu_client_id,
                            "client_secret": s.feishu_client_secret,
                            "code": code,
                            "redirect_uri": self.callback,
                        },
                    )
                )
                info = checked(
                    client.get(
                        "https://open.feishu.cn/open-apis/authen/v1/user_info",
                        headers={"Authorization": "Bearer " + token["access_token"]},
                    )
                )["data"]
                if not info.get("tenant_key") or not info.get("open_id"):
                    fail(502, "PROVIDER_FAILED", "飞书没有返回账号身份，请重试")
                if not s.feishu_any_tenant and info.get("tenant_key") != s.feishu_tenant_key:
                    fail(
                        403,
                        "TENANT_NOT_ALLOWED",
                        "此飞书账号不属于已开通的企业，请选择已开通企业的账号",
                    )
                return VerifiedIdentity("feishu", info["tenant_key"], info["open_id"])
            token = checked(
                client.get(
                    "https://qyapi.weixin.qq.com/cgi-bin/gettoken",
                    params={"corpid": s.wecom_corp_id, "corpsecret": s.wecom_secret},
                )
            )["access_token"]
            info = checked(
                client.get(
                    "https://qyapi.weixin.qq.com/cgi-bin/auth/getuserinfo",
                    params={"access_token": token, "code": code},
                )
            )
            subject = info.get("userid") or info.get("UserId")
            if not subject:
                fail(
                    403,
                    "TENANT_NOT_ALLOWED",
                    "请使用已开通企业的内部成员账号登录，不支持仅访客身份",
                )
            return VerifiedIdentity("wecom", s.wecom_corp_id, subject)


class OIDCVerifier:
    URLS = {
        "google": "https://www.googleapis.com/oauth2/v3/certs",
        "apple": "https://appleid.apple.com/auth/keys",
    }
    ISSUERS = {
        "google": ["https://accounts.google.com", "accounts.google.com"],
        "apple": "https://appleid.apple.com",
    }

    def __init__(self, settings, provider, key_client=None):
        self.settings, self.provider = settings, provider
        self.keys = key_client or PyJWKClient(
            self.URLS[provider], cache_jwk_set=True, lifespan=300, timeout=10
        )

    def ready(self):
        configured(getattr(self.settings, self.provider + "_client_ids"))

    def verify(self, *, id_token, nonce, audience=None):
        self.ready()
        audiences = [audience] if audience else getattr(self.settings, self.provider + "_client_ids")
        header = jwt.get_unverified_header(id_token)
        if header.get("alg") != "RS256" or not header.get("kid"):
            fail(401, "ID_TOKEN_INVALID", "身份令牌签名格式无效，请重新登录")
        # 仅信任固定 HTTPS JWKS 地址，绝不读取令牌中的 jku/x5u URL。
        key = self.keys.get_signing_key_from_jwt(id_token).key
        claims = jwt.decode(
            id_token,
            key,
            algorithms=["RS256"],
            audience=audiences,
            issuer=self.ISSUERS[self.provider],
            options={"require": ["iss", "sub", "aud", "iat", "exp", "nonce"]},
        )
        if audience is not None and claims["aud"] != audience:
            fail(401, "ID_TOKEN_INVALID", "身份令牌不属于本次授权客户端，请重新登录")
        if not hmac.compare_digest(str(claims["nonce"]), nonce):
            fail(401, "NONCE_INVALID", "授权校验值不匹配，请重新开始登录")
        if (
            isinstance(claims["aud"], list)
            and len(claims["aud"]) > 1
            and not claims.get("azp")
        ):
            fail(401, "ID_TOKEN_INVALID", "身份令牌缺少授权客户端标识，请重新登录")
        if claims.get("azp") and claims["azp"] not in audiences:
            fail(401, "ID_TOKEN_INVALID", "身份令牌不属于当前应用，请重新登录")
        email = (
            claims.get("email")
            if claims.get("email_verified") in {True, "true"}
            else None
        )
        # Apple 后续授权可能没有邮箱，不覆盖已保存邮箱；隐藏邮箱同样来自已验签声明。
        return VerifiedIdentity(
            self.provider,
            "global",
            claims["sub"],
            email,
            claims.get("is_private_email") in {True, "true"},
        )
