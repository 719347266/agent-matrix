"""Apple code exchange for native apps and Services IDs. No email-based identity merge."""
from pathlib import Path
from datetime import datetime, UTC
from urllib.parse import urlencode, urlparse
from ipaddress import ip_address
import hmac
import json
import httpx
import jwt
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.serialization import load_pem_private_key
from cryptography.hazmat.primitives.asymmetric.ec import EllipticCurvePrivateKey, SECP256R1
from fastapi import HTTPException
from sqlalchemy import select
from .common import fail
from .identity_providers import OIDCVerifier, configured
from .models import AppleGrant, LoginIdentity


class AppleOAuth(OIDCVerifier):
    pinned_flows = True

    def __init__(self, settings, key_client=None, transport=None):
        super().__init__(settings, "apple", key_client)
        self.transport = transport

    @property
    def browser_flow(self):
        return bool(self.settings.apple_service_id)

    @property
    def callback(self):
        return self.settings.public_url.rstrip('/') + '/v1/auth/oauth/apple/callback'

    def signing_key(self):
        s = self.settings
        configured(s.apple_team_id, s.apple_key_id, s.apple_private_key_path, s.apple_token_encryption_key)
        try:
            path = Path(s.apple_private_key_path)
            if path.stat().st_mode & 0o077:
                raise ValueError('key permissions')
            key = load_pem_private_key(path.read_bytes(), password=None)
            if not isinstance(key, EllipticCurvePrivateKey) or not isinstance(key.curve, SECP256R1):
                raise ValueError('key type')
            return key
        except (OSError, ValueError, TypeError):
            fail(503, 'LOGIN_NOT_CONFIGURED', 'Apple 登录签名配置未就绪，请联系管理员或使用邮箱验证码')

    def ready(self):
        configured(self.settings.apple_client_ids or self.settings.apple_service_id)
        self.signing_key()

    def flow_client(self, mode, client_id=None):
        self.ready()
        if mode == 'browser':
            configured(self.settings.apple_service_id)
            parsed = urlparse(self.callback)
            try:
                ip_address(parsed.hostname or '')
                ip = True
            except ValueError:
                ip = False
            if parsed.scheme != 'https' or not parsed.hostname or parsed.hostname == 'localhost' or ip or parsed.fragment or parsed.query or parsed.username or parsed.password:
                fail(503,'LOGIN_NOT_CONFIGURED','Apple 网页登录需要已登记的 HTTPS 回调地址，请使用原生登录或邮箱验证码')
            if client_id and client_id != self.settings.apple_service_id:
                fail(422,'APPLE_CLIENT_INVALID','Apple 登录客户端不匹配')
            return self.settings.apple_service_id
        if mode != 'native' or client_id not in self.settings.apple_client_ids:
            fail(422,'APPLE_CLIENT_INVALID','此 Apple App 尚未配置，请使用邮箱验证码')
        return client_id

    def client_secret(self, client_id):
        t = int(datetime.now(UTC).timestamp())
        return jwt.encode({'iss':self.settings.apple_team_id,'sub':client_id,'aud':'https://appleid.apple.com','iat':t,'exp':t+300}, self.signing_key(), algorithm='ES256', headers={'kid':self.settings.apple_key_id})

    def authorization_url(self, state, nonce):
        client_id = self.flow_client('browser')
        return 'https://appleid.apple.com/auth/authorize?' + urlencode({'client_id':client_id,'redirect_uri':self.callback,'response_type':'code','response_mode':'form_post','scope':'name email','state':state,'nonce':nonce})

    def seal(self, data):
        return Fernet(self.settings.apple_token_encryption_key.encode()).encrypt(json.dumps(data).encode()).decode()

    def unseal(self, token):
        try:
            return json.loads(Fernet(self.settings.apple_token_encryption_key.encode()).decrypt(token.encode()))
        except (InvalidToken, ValueError, KeyError, TypeError):
            fail(503,'APPLE_CREDENTIAL_UNAVAILABLE','Apple 授权凭据暂不可用，请联系管理员后重试')

    def exchange(self, code, nonce, client_id, mode, id_token=None):
        if client_id != self.flow_client(mode, client_id):
            fail(401,'APPLE_CLIENT_INVALID','Apple 登录客户端不匹配')
        native = None
        if mode == 'native':
            if not id_token:
                fail(422,'APPLE_CREDENTIAL_REQUIRED','请提交 Apple 返回的身份令牌和授权码')
            native = super().verify(id_token=id_token, nonce=nonce, audience=client_id)
        body = {'grant_type':'authorization_code','client_id':client_id,'client_secret':self.client_secret(client_id),'code':code}
        if mode == 'browser':
            body['redirect_uri'] = self.callback
        with httpx.Client(timeout=10,follow_redirects=False,transport=self.transport) as client:
            response = client.post('https://appleid.apple.com/auth/token',data=body)
        if response.status_code == 400:
            fail(401,'APPLE_AUTH_REJECTED','Apple 授权已失效，请重新登录')
        response.raise_for_status()
        data = response.json()
        if data.get('error'):
            fail(401,'APPLE_AUTH_REJECTED','Apple 未通过此次授权，请重新登录')
        verified = super().verify(id_token=data['id_token'],nonce=nonce,audience=client_id)
        if native and not hmac.compare_digest(native.subject,verified.subject):
            fail(401,'APPLE_SUBJECT_MISMATCH','Apple 授权与当前身份不一致，请重新登录')
        refresh = data.get('refresh_token')
        if not isinstance(refresh,str) or not refresh or len(refresh)>16384:
            fail(401,'APPLE_GRANT_MISSING','Apple 未返回完整授权，请重新登录')
        return verified, self.seal({'refresh_token':refresh,'client_id':client_id,'subject':verified.subject})

    def revoke(self, sealed):
        data = self.unseal(sealed)
        body = {'client_id':data['client_id'],'client_secret':self.client_secret(data['client_id']),'token':data['refresh_token'],'token_type_hint':'refresh_token'}
        try:
            with httpx.Client(timeout=10,follow_redirects=False,transport=self.transport) as client:
                response = client.post('https://appleid.apple.com/auth/revoke',data=body)
            response.raise_for_status()
            if response.content and response.json().get('error'):
                raise ValueError('revocation rejected')
        except (httpx.HTTPError,ValueError):
            fail(503,'APPLE_REVOKE_UNAVAILABLE','暂时无法撤销 Apple 授权，注销尚未提交，请稍后重试')


def save_grant(db, user_id, flow):
    if not flow.apple_grant:
        return
    db.add(AppleGrant(user_id=user_id,client_id=flow.client_id,token=flow.apple_grant))
    flow.apple_grant = None


def revoke_for_deletion(request, db, user_id):
    apple = db.scalar(select(LoginIdentity).where(LoginIdentity.user_id==user_id,LoginIdentity.provider=='apple'))
    if not apple:
        return
    grants = list(db.scalars(select(AppleGrant).where(AppleGrant.user_id==user_id)))
    if not grants:
        return 'manual'
    service = request.app.state.identity_providers['apple']
    if not hasattr(service,'revoke'):
        return 'manual'
    try:
        for grant in grants:
            service.revoke(grant.token)
    except HTTPException:
        # TN3194: missing credentials/provider outage must not block account deletion.
        # Keep ciphertext until the account is purged; tell the user how to revoke manually.
        return 'manual'
    for grant in grants:
        db.delete(grant)
    return 'revoked' 
