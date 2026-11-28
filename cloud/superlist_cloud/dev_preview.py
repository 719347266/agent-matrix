"""本机预览专用：平台登录的开发替身。

只用于在本机看电脑版的登录、会员和设备界面。它不连接任何平台，也不接受真实平台凭证；
授权页由本服务自己出，用户点「以虚构身份授权」后回到原有的网页回调，后续流程与正式平台完全相同。
仅能通过显式的工厂启动，且只在 development 环境运行：

    CLOUD_ENVIRONMENT=development .venv/bin/uvicorn superlist_cloud.dev_preview:create_app --factory --port 8000

默认的 `superlist_cloud.main:create_app` 不含这些替身，缺配置时照常返回 503。
"""

import html
import secrets
from urllib.parse import urlencode

from fastapi import APIRouter, Query, Request
from fastapi.responses import HTMLResponse

from .common import fail
from .config import Settings
from .identity_providers import VerifiedIdentity
from .main import create_app as create_real_app

PLATFORMS = {
    "dingtalk": "钉钉",
    "feishu": "飞书",
    "wecom": "企业微信",
    "google": "Google",
    "apple": "Apple",
}
# 虚构身份：只在开发库里出现
PEOPLE = {"wangxiaoming": "王小明（虚构）", "lisi": "李四（虚构）"}


class DevelopmentIdentity:
    """一个平台的替身：网页授权，授权码以 dev- 开头，换出固定的虚构身份。"""

    browser_flow = True

    def __init__(self, settings, provider):
        self.settings, self.provider = settings, provider

    def ready(self):
        pass

    def authorization_url(self, state, nonce):
        return (
            self.settings.public_url.rstrip("/")
            + f"/dev/authorize/{self.provider}?"
            + urlencode({"state": state})
        )

    def verify(self, *, code=None, id_token=None, carrier_token=None, nonce=None):
        token = code or id_token or carrier_token or ""
        if not token.startswith("dev-"):
            raise ValueError("not a development credential")
        person = token[4:].split(".", 1)[0]
        if person not in PEOPLE:
            raise ValueError("unknown fictional person")
        tenant = "dev-corp" if self.provider in {"dingtalk", "feishu", "wecom"} else "global"
        return VerifiedIdentity(self.provider, tenant, person, None)


router = APIRouter(tags=["本机预览"], include_in_schema=False)


@router.get("/dev/authorize/{provider}")
def authorize(provider: str, request: Request, state: str = Query(min_length=32, max_length=64)):
    if provider not in PLATFORMS:
        fail(404, "PROVIDER_UNKNOWN", "不支持这个平台登录")
    base = request.app.state.settings.public_url.rstrip("/")
    links = "".join(
        f'<p><a href="{html.escape(base)}/v1/auth/oauth/{provider}/callback?'
        f'{html.escape(urlencode({"state": state, "code": f"dev-{key}.{secrets.token_urlsafe(8)}"}))}">'
        f"以 {html.escape(name)} 授权</a></p>"
        for key, name in PEOPLE.items()
    )
    return HTMLResponse(
        "<!doctype html><meta charset=utf-8><meta name=referrer content=no-referrer>"
        f"<title>{PLATFORMS[provider]}授权（开发替身）</title>"
        f"<h1>{PLATFORMS[provider]}授权 · 开发替身</h1>"
        "<p>这是本机预览用的替身页面，不连接真实平台。</p>" + links,
        headers={"Referrer-Policy": "no-referrer"},
    )


def create_app(settings=None):
    settings = settings or Settings()
    if settings.environment != "development":
        raise RuntimeError("登录替身只能在 development 环境运行")
    app = create_real_app(
        settings,
        identity_providers={p: DevelopmentIdentity(settings, p) for p in PLATFORMS},
    )
    app.include_router(router)
    return app
