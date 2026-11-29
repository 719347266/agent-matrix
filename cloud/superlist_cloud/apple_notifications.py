"""Signed Apple server notifications. No client-submitted subject is accepted."""
import json
from datetime import timedelta,datetime,UTC
import jwt
from fastapi import APIRouter,Request,Depends
from pydantic import Field
from sqlalchemy import select,update,delete
from .schemas import Strict
from .db import get_db
from .models import LoginIdentity,Session,AppleGrant,TokenReplay,now
from .security import lock_bucket
from .common import fail,digest

router=APIRouter(tags=['Apple 授权通知'])
class Notification(Strict):
    payload: str = Field(min_length=1,max_length=32768)

@router.post('/v1/auth/apple/notifications')
def receive(body: Notification,request: Request,db=Depends(get_db)):
    s=request.app.state.settings
    service=request.app.state.identity_providers['apple']
    clients=s.apple_client_ids+([s.apple_service_id] if s.apple_service_id else [])
    if not clients or not hasattr(service,'keys'):
        fail(503,'APPLE_NOT_CONFIGURED','Apple 通知尚未配置')
    try:
        header=jwt.get_unverified_header(body.payload)
        if header.get('alg')!='RS256' or not header.get('kid'):
            raise ValueError('signature format')
        key=service.keys.get_signing_key_from_jwt(body.payload).key
        claims=jwt.decode(body.payload,key,algorithms=['RS256'],audience=clients,issuer='https://appleid.apple.com',options={'require':['iss','aud','iat','jti','events']})
        if not isinstance(claims['aud'],str) or claims['aud'] not in clients or not isinstance(claims['jti'],str) or not 1<=len(claims['jti'])<=254:
            raise ValueError('audience or id')
        if claims['iat'] < datetime.now(UTC).timestamp()-7*86400:
            raise ValueError('too old')
        event=claims['events'];event=json.loads(event) if isinstance(event,str) else event
        kind=event['type'];subject=event['sub']
        if kind not in ('consent-revoked','account-deleted','email-enabled','email-disabled') or not isinstance(subject,str) or not 1<=len(subject)<=254:
            raise ValueError('event')
    except jwt.PyJWKClientConnectionError:
        fail(503,'APPLE_KEYS_UNAVAILABLE','Apple 验签服务暂不可用')
    except (jwt.PyJWTError,ValueError,KeyError,TypeError):
        fail(401,'APPLE_NOTIFICATION_INVALID','Apple 通知未通过验证')
    replay=digest('apple-notification:'+claims['jti'])
    lock_bucket(db,'apple-notification:'+replay)
    if db.get(TokenReplay,replay):return {'accepted':True}
    identity=db.scalar(select(LoginIdentity).where(LoginIdentity.provider=='apple',LoginIdentity.tenant=='global',LoginIdentity.subject==subject).with_for_update())
    if identity:
        if kind in ('consent-revoked','account-deleted'):
            db.execute(update(Session).where(Session.user_id==identity.user_id).values(revoked_at=now()))
            db.execute(delete(AppleGrant).where(AppleGrant.user_id==identity.user_id))
        else:
            identity.email_forwarding = kind=='email-enabled'
    db.add(TokenReplay(digest=replay,expires_at=now()+timedelta(days=8)))
    return {'accepted':True}
