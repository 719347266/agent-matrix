"""Loopback-only, fictional Apple + email end-to-end preview. No production service/database.
PYTHONPATH=src:cloud cloud/.venv/bin/python tests/serve_apple_preview.py
"""
import json, threading, tempfile, time, secrets
from pathlib import Path
from datetime import datetime,UTC,timedelta
from types import SimpleNamespace
from urllib.parse import urlencode,parse_qs
import httpx,jwt,uvicorn
from cryptography.hazmat.primitives.asymmetric import ec,rsa
from cryptography.hazmat.primitives import serialization
from cryptography.fernet import Fernet
from fastapi import Request
from fastapi.responses import HTMLResponse
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from superlist_cloud.config import Settings
from superlist_cloud.main import create_app
from superlist_cloud.apple_auth import AppleOAuth
from superlist_cloud.models import Base,AuthFlow
from agent_matrix import cloudaccount as ca

ROOT=Path(__file__).resolve().parents[1]
TEMP=tempfile.TemporaryDirectory(prefix='superlist-apple-fictional-');root=Path(TEMP.name)
key=ec.generate_private_key(ec.SECP256R1());rsa_key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
p8=root/'fictional.p8';p8.write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()));p8.chmod(0o600)
s=Settings(environment='test',database_url='sqlite:///'+str(root/'cloud.db'),public_url='https://auth.example.invalid',email_login_enabled=True,apple_client_ids=['com.agent-matrix.monitor'],apple_service_id='com.example.fictional.web',apple_team_id='FAKETEAM00',apple_key_id='FAKEKEY000',apple_private_key_path=str(p8),apple_token_encryption_key=Fernet.generate_key().decode(),auth_ip_minute_limit=1000,enabled_login_methods=['apple'])
codes={};mail={}
class Mail:
    def send(self,destination,code):
        if destination != 'fictional-login@example.com':raise ValueError('fictional addresses only')
        mail[destination]=code

def apple_http(request):
    body={k:v[0] for k,v in parse_qs(request.content.decode()).items()}
    jwt.decode(body['client_secret'],key.public_key(),algorithms=['ES256'],issuer=s.apple_team_id,audience='https://appleid.apple.com')
    if request.url.path=='/auth/revoke':return httpx.Response(200)
    claims=codes.pop(body.get('code'),None)
    if not claims:return httpx.Response(400,json={'error':'invalid_grant'})
    token=jwt.encode(claims,rsa_key,algorithm='RS256',headers={'kid':'fake'})
    return httpx.Response(200,json={'id_token':token,'refresh_token':'fake-refresh-'+secrets.token_urlsafe(16)})
class PreviewApple(AppleOAuth):
    def authorization_url(self,state,nonce):return 'http://127.0.0.1:48010/preview/apple?'+urlencode({'state':state})
provider=PreviewApple(s,key_client=SimpleNamespace(get_signing_key_from_jwt=lambda _:SimpleNamespace(key=rsa_key.public_key())),transport=httpx.MockTransport(apple_http))
app=create_app(s,code_sender=Mail(),identity_providers={'apple':provider});Base.metadata.create_all(app.state.engine)
@app.get('/preview/apple')
def authorize(state:str):
    with app.state.sessions() as db:
        flow=db.get(AuthFlow,state)
        if not flow:return HTMLResponse('虚构授权已过期',status_code=400)
        code=secrets.token_urlsafe(24)
        codes[code]={'iss':'https://appleid.apple.com','aud':flow.client_id,'sub':'fictional-shared-apple-user','iat':datetime.now(UTC),'exp':datetime.now(UTC)+timedelta(minutes=5),'nonce':flow.nonce,'email':'fictional@privaterelay.appleid.com','email_verified':True,'is_private_email':True}
    return HTMLResponse('<!doctype html><meta charset="utf-8"><title>Apple 授权·虚构验收</title><h1>Apple 登录 · 本机虚构授权</h1><p>不会连接 Apple，不使用真实账号。接下来执行真实签名校验、授权码交换和一次性领取。</p><form method="post" action="/v1/auth/oauth/apple/callback"><input type="hidden" name="state" value="'+state+'"><input type="hidden" name="code" value="'+code+'"><button>以虚构 Apple 隐藏邮箱授权</button></form><form method="post" action="/v1/auth/oauth/apple/callback"><input type="hidden" name="state" value="'+state+'"><input type="hidden" name="error" value="user_cancelled_authorize"><button>取消授权</button></form>')
@app.get('/preview/mail')
def mailbox():return {'fictional_codes_only':mail}
config=SimpleNamespace(cloud_servers={'cn':'http://127.0.0.1:48010'},cloud_server_cn='http://127.0.0.1:48010',cloud_server_global='',cloud_entitlement_public_key='')
# Existing desktop transport/security/store methods, only server discovery is isolated.
ca.servers=lambda _: {'cn':'http://127.0.0.1:48010'}
base={'today':'2026-11-29','items':[],'threads':{},'deliverables':{},'inbox':[],'commands':[],'judgments':{},'worker':{},'system':{},'memory':{},'settings':{}}
def state():
    data=json.loads(json.dumps(base));data['settings']['cloud']=ca.view(root,config);return data
class Desktop(BaseHTTPRequestHandler):
    def log_message(self,*a):pass
    def send(self,status,data,kind='application/json'):
        raw=data.encode() if isinstance(data,str) else json.dumps(data,ensure_ascii=False).encode();self.send_response(status);self.send_header('Content-Type',kind+'; charset=utf-8');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
    def do_GET(self):
        if self.path=='/api/state':return self.send(200,state())
        if self.path=='/':
            html=(ROOT/'src/agent_matrix/app/xinxiang.html').read_text().replace('/*__DATA__*/null',json.dumps(state(),ensure_ascii=False)).replace('const LIVE = !D;','const LIVE = true;')
            html=html.replace('fitWindow();\nif(LIVE){','S.view="sys";S.setTab="account";S.ob=null;S.news=false;fitWindow();\nif(LIVE){')
            html=html.replace('const setupProblems = () => setupChecks().filter(x=>x.need&&x.state!=="ok"&&!x.out);','const setupProblems=()=>[];')
            html=html.replace('<title>超级清单</title>','<title>Apple 与邮箱登录 · 虚构验收</title>')
            return self.send(200,html,'text/html')
        if self.path.startswith(('/xiaobo/','/brands/')):
            file=ROOT/'src/agent_matrix/app'/self.path.lstrip('/')
            if file.is_file():
                raw=file.read_bytes();self.send_response(200);self.send_header('Content-Type','image/svg+xml' if file.suffix=='.svg' else 'image/png');self.end_headers();self.wfile.write(raw);return
        self.send(404,{})
    def do_POST(self):
        body=json.loads(self.rfile.read(int(self.headers.get('Content-Length',0))) or '{}')
        if self.path!='/api/cloud':return self.send(200,{})
        try:
            op=body.get('op');out={}
            if op=='methods':out={'methods':ca.methods(root,config,'cn')}
            elif op=='login':out=ca.start_login(root,config,'cn','apple')
            elif op=='poll':out=ca.poll_login(root)
            elif op=='cancel':ca.cancel_login(root)
            elif op=='logout':ca.logout(root)
            elif op=='email_code':out=ca.email_code(root,config,'cn',body.get('email'))
            elif op=='email_login':out=ca.email_login(root,config,'cn',body.get('email'),body.get('code'))
            elif op=='refresh':ca.sync(root)
            elif op=='account_deletion':out=ca.call(root,'POST','/v1/account/deletion',{'confirmation':'确认注销超级清单账号'})
            elif op=='cancel_deletion':out=ca.call(root,'DELETE','/v1/account/deletion')
            return self.send(200,{'ok':True,**out,'cloud':ca.view(root,config)})
        except ca.CloudError as e:self.send(400,{'ok':False,'reply':e.message})
        except Exception as e:self.send(500,{'ok':False,'reply':'虚构验收错误：'+type(e).__name__})
if __name__=='__main__':
    thread=threading.Thread(target=lambda:uvicorn.run(app,host='127.0.0.1',port=48010,log_level='warning',access_log=False),daemon=True);thread.start()
    print('Fictional desktop: http://127.0.0.1:48011/; fake Apple server: 48010',flush=True)
    ThreadingHTTPServer(('127.0.0.1',48011),Desktop).serve_forever()
