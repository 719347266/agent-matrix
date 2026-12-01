"""Mandatory login and one-owner local workspace protection. Never delete or silently reassign data."""
import hashlib,json,time,sqlite3,threading,shutil
from pathlib import Path
from datetime import datetime
from . import cloudaccount as ca
from . import db as database
from contextlib import closing
from .models import MatrixError
_cache={};_lock=threading.RLock()

def owner_key(account):return hashlib.sha256((account['server'].rstrip('/')+'\0'+account['user_id']).encode()).hexdigest()
def ownership_path(root):return Path(root)/'state/workspace-owner.json'
def read_owner(root):
 try:return json.loads(ownership_path(root).read_text())
 except (OSError,ValueError):return None

def has_business_data(root):
 root=Path(root)
 for file,table in [('items.db','items'),('xinxiang.db','messages'),('xinxiang.db','projects'),('xinxiang.db','settings'),('state.db','chat_candidates')]:
  path=root/'state'/file
  if not path.exists():continue
  try:
   with closing(database.read(path)) as db:
    if table=='settings':
     found=db.execute("SELECT 1 FROM settings WHERE key IN ('profile','profile:draft','me','people:kind') LIMIT 1").fetchone()
    else:found=db.execute('SELECT 1 FROM '+table+' LIMIT 1').fetchone()
    if found:return True
  except sqlite3.Error:continue
 for folder in ('notes','minutes','documents'):
  if (root/folder).exists() and any((root/folder).iterdir()):return True
 return False

def bind(root,account):
 p=ownership_path(root);p.parent.mkdir(parents=True,exist_ok=True)
 temp=p.with_suffix('.tmp');temp.write_text(json.dumps({'version':1,'owner':owner_key(account),'bound_at':datetime.now().isoformat()}));temp.chmod(0o600);temp.replace(p)

def status(root,verify=True):
 root=Path(root);acc=ca.account(root)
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
  owner=read_owner(root)
  if not owner:
   if has_business_data(root):return {'allowed':False,'state':'claim','message':'这台电脑已有资料。请确认这些资料属于当前登录账号；确认前不会显示内容或启动任务。','user':key}
   bind(root,acc);owner=read_owner(root)
  if owner.get('owner')!=key:return {'allowed':False,'state':'different_account','message':'这台电脑的资料属于另一账号，已停止显示和处理。请退出并登录原账号；资料未删除。','user':key}
  return {'allowed':True,'state':'ready','offline':offline,'user':key}

def allowed(root):return status(root).get('allowed',False)
def require(root):
 result=status(root)
 if not result['allowed']:raise MatrixError(result['message'])
 return result

def claim(root,confirm):
 if confirm!='确认这些本机资料属于当前账号':raise MatrixError('请明确确认本机资料归属。')
 with _lock:
  gate=status(root)
  if gate['state']!='claim':raise MatrixError('当前不能认领资料，请重新登录并核对账号。')
  root=Path(root);backup=root/'backups'/('before-account-binding-'+datetime.now().strftime('%Y%m%d-%H%M%S'));backup.mkdir(parents=True,exist_ok=False);backup.chmod(0o700)
  for source in (root/'state').glob('*.db'):
   database.backup(source,backup/source.name)
  if (root/'config.yaml').exists():shutil.copy2(root/'config.yaml',backup/'config.yaml')
  for p in backup.iterdir():p.chmod(0o600)
  bind(root,ca.account(root))
 return {'message':'本机资料归属已确认，原数据已备份；没有上传资料'}
