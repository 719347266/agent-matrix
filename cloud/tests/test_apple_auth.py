"""No Apple network/account used: actual RS256/ES256 crypto and fake HTTPS transport."""
import json
from datetime import datetime,UTC,timedelta
from urllib.parse import parse_qs,urlparse
from types import SimpleNamespace
from concurrent.futures import ThreadPoolExecutor
import pytest
import jwt
import httpx
from cryptography.hazmat.primitives.asymmetric import rsa,ec
from cryptography.hazmat.primitives import serialization
from cryptography.fernet import Fernet
from sqlalchemy import select,func
from superlist_cloud.apple_auth import AppleOAuth
from superlist_cloud.models import AuthFlow,AppleGrant,LoginIdentity,User,OTP,RateBucket,now
from superlist_cloud.config import Settings
from conftest import Account

@pytest.fixture
def apple(app,tmp_path):
    key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    private=ec.generate_private_key(ec.SECP256R1())
    path=tmp_path/'fake-test-key.p8'
    path.write_bytes(private.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()));path.chmod(0o600)
    s=app.state.settings
    s.apple_client_ids=['com.agent-matrix.monitor','com.example.fictional.ios']
    s.apple_service_id='com.example.fictional.web';s.apple_team_id='FAKETEAM00';s.apple_key_id='FAKEKEY000'
    s.apple_private_key_path=str(path);s.apple_token_encryption_key=Fernet.generate_key().decode()
    s.public_url='https://auth.example.invalid';s.auth_ip_minute_limit=1000
    codes={};calls=[];revoke={'fail':False}
    def token(flow,**overrides):
        return jwt.encode({'iss':'https://appleid.apple.com','aud':flow['client_id'],'sub':'fictional-subject','iat':datetime.now(UTC),'exp':datetime.now(UTC)+timedelta(minutes=5),'nonce':flow['nonce'],**overrides},key,algorithm='RS256',headers={'kid':'fake-apple-key'})
    def handler(request):
        form={k:v[0] for k,v in parse_qs(request.content.decode()).items()};calls.append((request.url.path,form))
        assert request.url.host=='appleid.apple.com' and request.url.scheme=='https'
        secret=jwt.decode(form['client_secret'],private.public_key(),algorithms=['ES256'],audience='https://appleid.apple.com',issuer='FAKETEAM00')
        assert jwt.get_unverified_header(form['client_secret'])['kid']=='FAKEKEY000'
        assert secret['sub']==form['client_id'] and secret['exp']-secret['iat']==300
        if request.url.path=='/auth/revoke':return httpx.Response(503 if revoke['fail'] else 200)
        if form.get('code') not in codes:return httpx.Response(400,json={'error':'invalid_grant','raw_secret':'NEVER_ECHO'})
        data=codes.pop(form['code']);assert data['client_id']==form['client_id']
        if data['mode']=='browser':assert form['redirect_uri']=='https://auth.example.invalid/v1/auth/oauth/apple/callback'
        else:assert 'redirect_uri' not in form
        return httpx.Response(200,json={'id_token':data['token'],'refresh_token':'fake-refresh-'+form['code']})
    service=AppleOAuth(s,key_client=SimpleNamespace(get_signing_key_from_jwt=lambda _:SimpleNamespace(key=key.public_key())),transport=httpx.MockTransport(handler))
    app.state.identity_providers['apple']=service
    return SimpleNamespace(key=key,token=token,codes=codes,calls=calls,service=service,revoke=revoke)

def start(client,mode='native',client_id='com.agent-matrix.monitor',actor=None):
    result=(actor or client).post(('/v1/account/identities' if actor else '/v1/auth')+'/apple/start',json={'mode':mode,**({'client_id':client_id} if mode=='native' else {})})
    assert result.status_code==200,result.text
    return result.json()

def prepare(a,flow,code,**claims):
    token=a.token(flow,**claims);a.codes[code]={**flow,'token':token};return token

def complete(client,flow,token=None,code=None):
    return client.post('/v1/auth/apple/complete',json={'state':flow['state'],'flow_token':flow['flow_token'],**({'id_token':token} if token else {}),**({'code':code} if code else {})})

def test_native_mac_ios_same_group_subject_hidden_email_and_encryption(app,client,apple):
    one=start(client);token=prepare(apple,one,'code1',email='hidden@privaterelay.appleid.com',email_verified='true',is_private_email='true')
    r=complete(client,one,token,'code1');assert r.status_code==200,r.text
    first=r.json()
    two=start(client,client_id='com.example.fictional.ios');r=complete(client,two,prepare(apple,two,'code2'),'code2')
    assert r.status_code==200 and r.json()['user_id']==first['user_id']
    actor=Account(client,r.json(),'fake');identity=actor.get('/v1/account/identities').json()['identities'][0]
    assert identity['email']=='hidden@privaterelay.appleid.com' and identity['email_private']
    with app.state.sessions() as db:
        grants=list(db.scalars(select(AppleGrant)));assert len(grants)==2
        assert all('fake-refresh' not in g.token for g in grants)
        assert apple.service.unseal(grants[0].token)['subject']=='fictional-subject'
    assert 'fake-refresh' not in r.text and 'private_key' not in r.text
    assert complete(client,one,token,'code1').status_code==400

@pytest.mark.parametrize('override',[{'aud':'com.example.fictional.ios'},{'aud':'com.example.fictional.web'},{'iss':'https://attacker.invalid'},{'nonce':'wrong'},{'exp':1},{'iat':4102444800},{'azp':'attacker'}])
def test_native_flow_pins_audience_issuer_nonce_expiry(app,client,apple,override):
    flow=start(client);token=prepare(apple,flow,'bad',**override)
    r=complete(client,flow,token,'bad');assert r.status_code==401,r.text
    with app.state.sessions() as db:assert db.scalar(select(func.count()).select_from(User))==0

def test_browser_form_post_single_use_proof_and_no_trust_in_user(app,client,apple):
    f=start(client,'browser');params=parse_qs(urlparse(f['authorization_url']).query)
    assert params['response_mode']==['form_post'] and params['nonce']==[f['nonce']]
    assert params['scope']==['name email'] and 'flow_token' not in params
    assert complete(client,f).status_code==409
    prepare(apple,f,'web',email='signed@privaterelay.appleid.com',email_verified=True,is_private_email=True)
    bad=client.post('/v1/auth/oauth/apple/callback',data={'state':'x'*32,'code':'web'});assert bad.status_code==400
    assert client.get('/v1/auth/oauth/apple/callback',params={'state':f['state'],'code':'web'}).status_code==405
    r=client.post('/v1/auth/oauth/apple/callback',data={'state':f['state'],'code':'web','user':json.dumps({'email':'forged@example.com','name':{'firstName':'<script>evil</script>'}})})
    assert r.status_code==200 and 'access_token' not in r.text and '<script>' not in r.text
    assert client.post('/v1/auth/oauth/apple/callback',data={'state':f['state'],'code':'web'}).status_code==409
    assert complete(client,{**f,'flow_token':'wrong'*10}).status_code==401
    r=complete(client,f);assert r.status_code==200
    actor=Account(client,r.json(),'fake');assert actor.get('/v1/account/identities').json()['identities'][0]['email']=='signed@privaterelay.appleid.com'
    replay=start(client,'browser');assert client.post('/v1/auth/oauth/apple/callback',data={'state':replay['state'],'code':'web'}).status_code==401

def test_cancel_expiry_cross_modes_and_duplicate_form(app,client,apple):
    f=start(client,'browser')
    assert client.post('/v1/auth/oauth/apple/callback',data={'state':f['state'],'error':'user_cancelled_authorize'}).status_code==200
    assert complete(client,f).json()['error']['code']=='APPLE_CANCELLED'
    f=start(client)
    assert client.post('/v1/auth/apple/cancel',json={'state':f['state'],'flow_token':f['flow_token']}).status_code==200
    assert complete(client,f,apple.token(f),'anything').status_code==400
    f=start(client);prepare(apple,f,'native')
    assert client.post('/v1/auth/oauth/apple/callback',data={'state':f['state'],'code':'native'}).status_code==400
    with app.state.sessions.begin() as db:db.get(AuthFlow,f['state']).expires_at=now()-timedelta(seconds=1)
    assert complete(client,f,apple.token(f),'native').status_code==400
    f=start(client,'browser')
    r=client.post('/v1/auth/oauth/apple/callback',content='state='+f['state']+'&state='+f['state']+'&code=x',headers={'content-type':'application/x-www-form-urlencoded'})
    assert r.status_code==422
    assert complete(client,f,apple.token(f),'code').status_code==422

def test_flow_lock_refreshes_consumption_from_another_transaction(app, client, apple):
    from fastapi import HTTPException
    from superlist_cloud.federated_routes import get_flow

    state = start(client)["state"]
    with app.state.sessions() as reader:
        cached = get_flow(reader, state, "apple")
        reader.commit()
        with app.state.sessions.begin() as writer:
            writer.get(AuthFlow, state).consumed = True
        assert not cached.consumed
        with pytest.raises(HTTPException) as expired:
            get_flow(reader, state, "apple")
        assert expired.value.status_code == 400


def test_native_tokens_must_agree_and_code_one_use(app,client,apple):
    f=start(client);token=prepare(apple,f,'mismatch',sub='another-subject')
    assert complete(client,f,apple.token(f),'mismatch').status_code==401
    f=start(client);token=prepare(apple,f,'parallel')
    with ThreadPoolExecutor(max_workers=2) as pool:rs=list(pool.map(lambda _:complete(client,f,token,'parallel'),range(2)))
    assert sorted(r.status_code for r in rs)==[200,400]

def test_binding_no_email_merge_and_conflict(app,client,account,apple):
    original=account();f=start(client);r=complete(client,f,prepare(apple,f,'independent',email=original.destination,email_verified=True),'independent')
    assert r.json()['user_id']!=original.user_id
    f=start(client,actor=original);r=complete(client,f,prepare(apple,f,'conflict'),'conflict');assert r.status_code==409
    f=start(client,actor=original);r=complete(client,f,prepare(apple,f,'bind',sub='fresh-apple'),'bind')
    assert r.status_code==200 and 'access_token' not in r.text
    assert len(original.get('/v1/account/identities').json()['identities'])==2

def test_deletion_revokes_token_and_missing_old_token_still_allows_deletion(app,client,apple):
    f=start(client);r=complete(client,f,prepare(apple,f,'delete'),'delete');actor=Account(client,r.json(),'fake')
    r=actor.post('/v1/account/deletion',json={'confirmation':'确认注销超级清单账号'})
    assert r.status_code==200,r.text
    assert r.json()['apple_revocation']=='revoked'
    assert apple.calls[-1][0]=='/auth/revoke' and apple.calls[-1][1]['token']=='fake-refresh-delete'
    with app.state.sessions() as db:assert not list(db.scalars(select(AppleGrant)))
    actor.delete('/v1/account/deletion')
    r=actor.post('/v1/account/deletion',json={'confirmation':'确认注销超级清单账号'})
    assert r.status_code==200 and r.json()['apple_revocation']=='manual'

def test_error_redaction_and_methods_fail_closed(app,client,apple):
    f=start(client,'browser');r=client.post('/v1/auth/oauth/apple/callback',data={'state':f['state'],'code':'not-issued'})
    assert r.status_code==401 and 'NEVER_ECHO' not in r.text
    assert complete(client,f).json()['error']['code']=='AUTHORIZATION_FAILED'
    app.state.settings.apple_private_key_path='/missing/fake-p8'
    method=next(m for m in client.get('/v1/auth/methods').json()['methods'] if m['provider']=='apple')
    assert not method['configured'] and not method['native']
    r=client.post('/v1/auth/apple/start',json={'mode':'native','client_id':'com.agent-matrix.monitor'})
    assert r.status_code==503 and '/missing' not in r.text

def test_email_defaults_and_production_guard():
    assert Settings().otp_interval==60 and Settings().otp_hour_limit==5
    with pytest.raises(ValueError,match='60 秒'):
        Settings(environment='production',otp_interval=0)
    with pytest.raises(ValueError,match='10 次'):
        Settings(environment='production',otp_hour_limit=None)

@pytest.mark.parametrize('event_type',['consent-revoked','account-deleted','email-disabled','email-enabled'])
def test_signed_notifications_and_replay(app,client,apple,event_type):
    f=start(client);r=complete(client,f,prepare(apple,f,'notification-login'),'notification-login');actor=Account(client,r.json(),'fake')
    claims={'iss':'https://appleid.apple.com','aud':'com.agent-matrix.monitor','iat':datetime.now(UTC),'jti':'fake-event-'+event_type,'events':{'type':event_type,'sub':'fictional-subject','event_time':int(datetime.now(UTC).timestamp())}}
    sign=lambda c:jwt.encode(c,apple.key,algorithm='RS256',headers={'kid':'fake-apple-key'})
    for bad in ({**claims,'aud':'not-our-app'},{**claims,'iss':'https://evil.invalid'},{**claims,'iat':datetime.now(UTC)-timedelta(days=9)}):
        assert client.post('/v1/auth/apple/notifications',json={'payload':sign(bad)}).status_code==401
    payload=sign(claims)
    for _ in range(2):assert client.post('/v1/auth/apple/notifications',json={'payload':payload}).status_code==200
    if event_type in ('consent-revoked','account-deleted'):
        assert actor.get('/v1/account').status_code==401
        with app.state.sessions() as db:assert not list(db.scalars(select(AppleGrant)))
    else:
        assert actor.get('/v1/account/identities').json()['identities'][0]['email_forwarding']==(event_type=='email-enabled')

def test_revoke_network_failure_preserves_deletion_right(app,client,apple):
    f=start(client);r=complete(client,f,prepare(apple,f,'outage'),'outage');actor=Account(client,r.json(),'fake')
    apple.revoke['fail']=True
    r=actor.post('/v1/account/deletion',json={'confirmation':'确认注销超级清单账号'})
    assert r.status_code==200 and r.json()['deletion_at'] and r.json()['apple_revocation']=='manual'
    assert r.json()['manual_revoke_url']=='https://account.apple.com/'
    assert 'fake-refresh' not in r.text

def test_email_rate_expiry_attempts_and_one_time_with_real_defaults(app,client):
    app.state.settings.otp_interval=60;app.state.settings.otp_hour_limit=5
    dest='fictional-rate@example.com'
    assert client.post('/v1/auth/email/code',json={'destination':dest}).status_code==200
    correct=app.state.code_sender.codes[dest]
    r=client.post('/v1/auth/email/code',json={'destination':dest});assert r.status_code==429 and correct not in r.text
    wrong='000000' if correct!='000000' else '111111'
    for _ in range(5):assert client.post('/v1/auth/email/login',json={'destination':dest,'code':wrong}).status_code==400
    assert client.post('/v1/auth/email/login',json={'destination':dest,'code':correct}).status_code==400
    from superlist_cloud.common import digest
    def wait():
        with app.state.sessions.begin() as db:db.get(RateBucket,'identity:'+digest(dest)).last_at=now()-timedelta(seconds=61)
    wait();assert client.post('/v1/auth/email/code',json={'destination':dest}).status_code==200
    with app.state.sessions.begin() as db:
        for otp in db.scalars(select(OTP)):otp.expires_at=now()-timedelta(seconds=1)
    assert client.post('/v1/auth/email/login',json={'destination':dest,'code':app.state.code_sender.codes[dest]}).status_code==400
    wait();assert client.post('/v1/auth/email/code',json={'destination':dest}).status_code==200
    body={'destination':dest,'code':app.state.code_sender.codes[dest]}
    assert client.post('/v1/auth/email/login',json=body).status_code==200
    assert client.post('/v1/auth/email/login',json=body).status_code==400
    for _ in range(2):
        wait();assert client.post('/v1/auth/email/code',json={'destination':dest}).status_code==200
    wait();assert client.post('/v1/auth/email/code',json={'destination':dest}).status_code==429

def test_abandoned_and_conflicting_grants_are_revoked_by_maintenance(app,client,account,apple):
    from superlist_cloud.maintenance import maintain
    original=account()
    f=start(client);complete(client,f,prepare(apple,f,'owner'),'owner')
    conflict=start(client,actor=original)
    assert complete(client,conflict,prepare(apple,conflict,'conflict-escrow'),'conflict-escrow').status_code==409
    with app.state.sessions.begin() as db:
        row=db.get(AuthFlow,conflict['state']);assert row.apple_grant and 'fake-refresh' not in row.apple_grant
        row.expires_at=now()-timedelta(seconds=1)
    maintain(app.state.sessions,apple=apple.service)
    with app.state.sessions() as db:assert db.get(AuthFlow,conflict['state']) is None
    assert any(path=='/auth/revoke' and form['token']=='fake-refresh-conflict-escrow' for path,form in apple.calls)

def test_tampered_signature_and_multi_audience_rejected(app,client,apple):
    f=start(client)
    attack=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    claims=jwt.decode(apple.token(f),options={'verify_signature':False})
    forged=jwt.encode(claims,attack,algorithm='RS256',headers={'kid':'fake-apple-key'})
    assert complete(client,f,forged,'forged').status_code==401
    f=start(client)
    token=prepare(apple,f,'multi',aud=[f['client_id'],'com.example.fictional.ios'],azp=f['client_id'])
    assert complete(client,f,token,'multi').status_code==401
