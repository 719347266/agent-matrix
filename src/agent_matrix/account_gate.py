"""Mandatory login. Each account has its own local space (spaces.py): whoever signs in sees and runs only their
own data, so there is nothing to claim and no other account's data to hide. Nothing here deletes data."""
import threading,time
from . import cloudaccount as ca
from . import spaces
from .models import MatrixError
_cache={};_lock=threading.RLock()

def owner_key(account):return spaces.key(account['server'],account['user_id'])

def status(root,verify=True):
 from pathlib import Path
 root=Path(root);acc=ca.account(root)
 # A previous listener may still be draining. It must never serve its old data or rotate its session.
 if spaces.current(spaces.base_of(root)).resolve()!=root.resolve():
  return {'allowed':False,'state':'switch','message':'正在打开你的资料','user':None}
 if not acc:return {'allowed':False,'state':'login','message':'请先登录超级清单','user':None}
 key=owner_key(acc);cache_key=str(root.resolve())
 with _lock:
  cached=_cache.get(cache_key)
  recent=bool(cached and cached['user']==key and cached['until']>time.monotonic())
  offline=bool(recent and cached.get('offline'))
  valid=bool(ca.entitlement(root,acc)) if offline else recent
  if verify and not recent:
   try:
    profile=ca.call(root,'GET','/v1/account')
    if profile.get('id')!=acc['user_id']:raise ca.CloudError(401,'ACCOUNT_MISMATCH','账号校验失败')
    _cache[cache_key]={'user':key,'until':time.monotonic()+30};valid=True
   except ca.Unreachable:
    _cache[cache_key]={'user':key,'until':time.monotonic()+10,'offline':True}
    offline=True;valid=bool(ca.entitlement(root,acc))
   except ca.CloudError as e:
    if e.status in (400,401,403):
     ca._signed_out(root,'登录已失效，请重新登录');_cache.pop(cache_key,None)
     return {'allowed':False,'state':'login','message':'登录已失效，请重新登录','user':None}
    offline=True;valid=bool(ca.entitlement(root,acc))
  elif not verify and not valid:valid=bool(ca.entitlement(root,acc))
  if not valid:return {'allowed':False,'state':'offline','message':'账号服务暂时无法连接，暂未取得可用的离线凭证。登录信息已保留，请重试。','user':key}
  owner=spaces.owner_of(root)
  if owner and owner!=key:
   # Another account's sign-in sitting in this space (left by an older version): it goes to that account's own
   # space and the program opens there. This space's data is not shown meanwhile.
   _cache.pop(cache_key,None);spaces.relocate(root,acc)
   return {'allowed':False,'state':'switch','message':'正在打开这个账号自己的资料…','user':key}
  return {'allowed':True,'state':'ready','offline':offline,'user':key}

def allowed(root):return status(root).get('allowed',False)
def require(root):
 result=status(root)
 if not result['allowed']:raise MatrixError(result['message'])
 return result
