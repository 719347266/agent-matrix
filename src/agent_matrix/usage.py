"""Append-only product-only usage receipts. Missing usage/cost is unknown, never a fake zero bill."""
import json,time,hashlib,uuid
from pathlib import Path
from datetime import datetime,timedelta
from decimal import Decimal,InvalidOperation
from . import db as database
from .timeutil import TZ

FIELDS=('input','output','cache_read','cache_write','reasoning','embedding')
ALIASES={'input':('input_tokens','prompt_tokens'),'output':('output_tokens','completion_tokens'),'cache_read':('cache_read_input_tokens','cached_input_tokens','cached'),'cache_write':('cache_creation_input_tokens',),'reasoning':('reasoning_tokens',),'embedding':('embedding_tokens',)}

def owner(root):
    """The account this space belongs to (accounts/index.json); the old one-owner file before the move to spaces."""
    from .spaces import owner_of
    who=owner_of(root)
    if who:return who
    path=Path(root)/'state/workspace-owner.json'
    try:return json.loads(path.read_text())['owner']
    except (OSError,ValueError,KeyError):return None

def number(v):return v if type(v) is int and v>=0 else None

def normalize(raw):
    raw=raw if isinstance(raw,dict) else {};out={}
    for key,aliases in ALIASES.items():
        out[key]=next((number(raw[a]) for a in aliases if number(raw.get(a)) is not None),None)
    for section,key,target in [('prompt_tokens_details','cached_tokens','cache_read'),('input_tokens_details','cached_tokens','cache_read'),('completion_tokens_details','reasoning_tokens','reasoning'),('output_tokens_details','reasoning_tokens','reasoning')]:
        v=(raw.get(section) or {}).get(key)
        if number(v) is not None:out[target]=v
    return out

def write(root,request_id,data,event_key=None):
    who=data.get('owner') or owner(root)
    if not who:return False
    # Explicit allowlist: never retain prompt, full provider responses, URLs, keys or email addresses.
    allowed={'owner','feature','task','conversation','project','provider','model','account','plan','source','status','complete','started','ended','duration','tokens','money','models','note','timestamp_basis'}
    entry={k:v for k,v in data.items() if k in allowed};entry['owner']=who;entry['recorded_at']=time.time()
    raw=json.dumps(entry,ensure_ascii=False,sort_keys=True,separators=(',',':'))
    fingerprint=event_key or hashlib.sha256(raw.encode()).hexdigest()
    db=database.open(root,'usage')
    try:
        with db:
            db.execute('INSERT OR IGNORE INTO usage_events(owner,request_id,event_key,at,data) VALUES(?,?,?,?,?)',(who,str(request_id)[:160],fingerprint,float(entry.get('ended') or time.time()),raw))
    finally:db.close()
    return True

def attach(runner,root,feature,**context):
    runner.usage_context={'root':str(root),'feature':feature,**context};return runner

def context_for(runner):
    explicit=getattr(runner,'usage_context',None)
    if explicit:return explicit
    if getattr(runner,'guard',None):return {'root':str(runner.guard['root']),'feature':'事项执行','task':runner.guard.get('record_id')}
    folder=Path(runner.workdir)
    for p in [folder,*folder.parents]:
        marker=p/'.usage-context.json'
        if marker.is_file():
            try:return json.loads(marker.read_text())
            except (OSError,ValueError):pass
        if (p/'config.yaml').is_file():return {'root':str(p),'feature':'模型调用'}
    return None

class RunMeter:
    def __init__(self,runner):
        self.runner=runner;self.context=context_for(runner);self.root=self.context.get('root') if self.context else None
        self.started=time.time();self.request_id=str(uuid.uuid4());self.fragments={};self.final=False;self.models={};self.money=[];self.last_at=self.started;self.turn=0
        cfg=runner.config;kind=next((n for c,n in [('ApiRun','api'),('ApiOpenAIRun','api'),('ClaudeRun','claude'),('GeminiRun','gemini'),('CodexRun','codex')] if any(x.__name__==c for x in type(runner).__mro__)),'external')
        self.kind=kind
        self.provider=getattr(cfg,'worker_api_provider','') if kind=='api' else kind
        self.model=getattr(cfg,{'api':'worker_api_model','claude':'worker_claude_model','gemini':'worker_gemini_model','codex':'worker_model'}.get(kind,'worker_model'),'') or '账号默认'
        self.account=getattr(cfg,'worker_api_profile','') if kind=='api' else '默认账号'
        self.account=getattr(runner,'usage_account',None) or self.account
        self.plan='API' if kind=='api' else '订阅/本机CLI'
        if kind=='api':
            profiles=getattr(cfg,'worker_api_profiles',[]) or []
            profile=profiles.get(self.account,{}) if isinstance(profiles,dict) else next((p for p in profiles if isinstance(p,dict) and p.get('id')==self.account),{})
            if profile.get('plan') not in (None,'metered'):self.plan='订阅套餐'
        self.who=owner(self.root) if self.root else None
        self.emit('running')
    def event(self,event):
        if not self.root or not isinstance(event,dict):return
        k=event.get('type');self.last_at=time.time()
        if k=='turn.started':self.turn+=1
        if k=='turn.completed':
            counts = normalize(event.get('usage'))
            key = 'session' if self.kind == 'codex' else 'turn:' + str(event.get('turn_id') or self.turn)
            self.fragments[key] = counts
            self.final = all(counts.get(k) is not None for k in ('input', 'output'))
        elif self.kind in ('claude','api') and k=='assistant':
            message=event.get('message') or {};u=message.get('usage')
            if u and message.get('id'):self.fragments[message['id']]=normalize(u);self.model=message.get('model') or self.model
        elif k=='result':
            raw=event.get('usage') or event.get('stats')
            if isinstance(raw,dict):self.fragments={'final':normalize(raw)};self.final=all(normalize(raw).get(k) is not None for k in ('input','output'))
            cost=event.get('total_cost_usd')
            if cost is not None:
                try:
                    value=Decimal(str(cost))
                    if value.is_finite() and value>=0:self.money=[{'amount':str(value),'currency':'USD','kind':'model_reference' if self.kind=='claude' or self.plan!='API' else 'provider_reported','source':'CLI result.total_cost_usd'}]
                except InvalidOperation:pass
            if len(event.get('modelUsage') or {})==1:self.model=next(iter(event['modelUsage']))
            for model,data in (event.get('modelUsage') or {}).items():
                if isinstance(data,dict):self.models[model]={'input':number(data.get('inputTokens')),'output':number(data.get('outputTokens')),'cache_read':number(data.get('cacheReadInputTokens')),'cache_write':number(data.get('cacheCreationInputTokens'))}
        if k in ('assistant','result','turn.completed') and self.fragments:self.emit('running')
    def emit(self,status):
        if not self.root or not self.who:return
        tokens={k:sum(v[k] for v in self.fragments.values() if v.get(k) is not None) if any(v.get(k) is not None for v in self.fragments.values()) else None for k in FIELDS}
        c=self.context or {}
        write(self.root,self.request_id,{'owner':self.who,'feature':c.get('feature','模型调用'),'task':c.get('task'),'conversation':c.get('conversation') or getattr(self.runner,'thread',None),'project':c.get('project'),'provider':self.provider,'model':self.model,'account':self.account or '默认账号','plan':self.plan,'source':'codex_cli' if self.kind=='codex' else 'anthropic_cli' if self.kind=='claude' else 'product_cli','status':status,'complete':self.final,'started':self.started,'ended':self.last_at,'duration':time.time()-self.started,'tokens':tokens,'money':self.money,'models':self.models,'timestamp_basis':'供应商事件到达本机的时间；长请求归入回执时段','note':None if self.final else '尚未收到完整用量回执；已观测字段仍计入，不等于零消耗'})
    def finish(self):
        r=self.runner;self.last_at=max(self.last_at,time.time() if not self.fragments else self.last_at)
        self.emit('cancelled' if r.stopped else 'timeout' if r.timed_out else 'failed' if r.returncode else 'done')


def unknown(root,feature,*,provider='external',model='未知',task=None):
    req=str(uuid.uuid4());started=time.time()
    write(root,req,{'feature':feature,'provider':provider,'model':model,'task':task,'started':started,'ended':started,'tokens':{k:None for k in FIELDS},'complete':False,'status':'unknown','source':'operation_without_provider_receipt','money':[],'note':'该操作可能包含模型或向量请求，供应商SDK没有提供可核验回执；不能按0计费'})
    return req


def latest(root,who):
    db=database.open(root,'usage')
    try:return [(rid,json.loads(data)) for rid,data in db.execute('SELECT e.request_id,e.data FROM usage_events e JOIN (SELECT request_id,MAX(id) id FROM usage_events WHERE owner=? GROUP BY request_id) x ON e.id=x.id ORDER BY e.at DESC',(who,))]
    finally:db.close()

def _request_usage(rows):
    """Codex CLI reports the session total again after each resumed run."""
    previous = {}
    out = []
    for rid, entry in reversed(rows):  # latest() returns newest first
        session = entry.get('conversation')
        if session and entry.get('source') == 'codex_cli':
            baseline = previous.setdefault((entry.get('account'), session), {})
            counts = dict(entry.get('tokens') or {})
            for field, value in counts.items():
                if number(value) is None:
                    continue
                prior = baseline.get(field, 0)
                counts[field] = value - prior if value >= prior else value
                baseline[field] = value
            entry = {**entry, 'tokens': counts}
        out.append((rid, entry))
    return list(reversed(out))


def report(root,start=None,end=None,group='feature'):
    who=owner(root)
    if not who:return {'rows':[],'totals':{},'incomplete':True,'message':'登录后开始统计'}
    end=float(end or time.time());start=float(start if start is not None else end-3600)
    if end<start or end-start>366*86400:raise ValueError('日期范围须在一年内')
    rows=_request_usage(latest(root,who));measured_tasks={str(d.get('task')) for _,d in rows if d.get('source')!='external_driver' and d.get('task') is not None};rows=[(rid,d) for rid,d in rows if d.get('source')!='external_driver' or str(d.get('task')) not in measured_tasks];selected=[(rid,d) for rid,d in rows if start<=float(d.get('ended',0))<=end]
    fields={k:0 for k in FIELDS};known={k:0 for k in FIELDS};groups={};costs={};incomplete=0
    group_costs={}
    for rid,d in selected:
        token=d.get('tokens') or {};full=bool(d.get('complete'));incomplete+=not full
        label=str(d.get(group) or '未标明') if group in ('feature','task','conversation','project','provider','model','account') else '全部'
        g=groups.setdefault(label,{'label':label,'requests':0,'input':None,'output':None,'unknown':0});g['requests']+=1;g['unknown']+=not full
        for k in FIELDS:
            if number(token.get(k)) is not None:fields[k]+=token[k];known[k]+=1

        for key in ('input','output'):
            if token.get(key) is not None:g[key]=(g[key] or 0)+token[key]
        for money in (d.get('money') or [])+estimate(root,d):
            key=(money['currency'],money['kind']);costs[key]=costs.get(key,Decimal(0))+Decimal(money['amount'])
            subtotal=group_costs.setdefault(label,{})
            subtotal[key]=subtotal.get(key,Decimal(0))+Decimal(money['amount'])
    for label,group_data in groups.items():
        group_data['costs']=[{'currency':c,'kind':k,'amount':str(v)} for (c,k),v in group_costs.get(label,{}).items()]
    return {'start':start,'end':end,'window_seconds':end-start,'started_at':min((d.get('recorded_at',Path(root).joinpath('state/ai-usage.db').stat().st_ctime) for _,d in rows),default=None),'requests':len(selected),'complete_requests':len(selected)-incomplete,'incomplete_requests':incomplete,'totals':{k:fields[k] if known[k] else None for k in FIELDS},'exact_totals':{k:str(fields[k]) if known[k] else None for k in FIELDS},'field_coverage':known,'costs':[{'currency':c,'kind':k,'amount':str(v)} for (c,k),v in costs.items()],'groups':list(groups.values()),'rows':[{'request_id':rid,**d} for rid,d in selected[:200]],'history_note':'仅统计明确属于本产品的回执；历史与无回执请求可能不完整。订阅参考价不代表实际扣费；当前未接供应商账单。','time_basis':'滚动60分钟按用量事件到达时间归属，不折算成一小时预测'}

def set_price(root,body):
    from .models import MatrixError
    who=owner(root)
    if not who:raise MatrixError('请先登录')
    provider=str(body.get('provider') or '').strip()[:80];model=str(body.get('model') or '').strip()[:160]
    currency=str(body.get('currency') or '').upper();effective=str(body.get('effective') or '')
    if not provider or not model or currency not in ('USD','CNY','EUR','JPY'):raise MatrixError('请填写供应商、模型和币种')
    try:datetime.strptime(effective,'%Y-%m-%d')
    except ValueError:raise MatrixError('请选择价格生效日期') from None
    rates={}
    for k in ('input','output','cache_read','cache_write'):
        value=body.get(k)
        if value in (None,''):rates[k]=None;continue
        try:
            d=Decimal(str(value))
            if not d.is_finite() or d<0:raise ValueError()
            rates[k]=str(d)
        except (InvalidOperation,ValueError):raise MatrixError('单价必须为非负数字（每百万Token）') from None
    data={'rates':rates,'source':'用户确认的自定义单价','effective':effective}
    db=database.open(root,'usage')
    try:
        with db:db.execute('INSERT INTO usage_prices VALUES(?,?,?,?,?,?) ON CONFLICT(owner,provider,model,currency,effective) DO UPDATE SET data=excluded.data',(who,provider,model,currency,effective,json.dumps(data)))
    finally:db.close()
    return data

def estimate(root,receipt):
    if receipt.get('plan')!='API':return []
    who=owner(root);day=datetime.fromtimestamp(receipt.get('ended') or time.time(),TZ).date().isoformat()
    db=database.open(root,'usage')
    try:rows=list(db.execute('SELECT currency,effective,data FROM usage_prices WHERE owner=? AND provider=? AND model=? AND effective<=? ORDER BY effective DESC',(who,receipt.get('provider'),receipt.get('model'),day)))
    finally:db.close()
    if not rows:return []
    currency,effective,raw=rows[0];prices=json.loads(raw);tokens=receipt.get('tokens') or {};total=Decimal(0)
    # Explicit token semantics: cache is included in OpenAI input, separate in Anthropic input.
    input_count=tokens.get('input')
    if input_count is None or tokens.get('output') is None:return []
    if receipt.get('source') in ('openai_http','codex_cli'):
        if tokens.get('cache_read') is None:return []
        input_count=max(0,input_count-tokens['cache_read'])
    for k in ('input','output','cache_read','cache_write'):
        n=input_count if k=='input' else tokens.get(k)
        if n is None:
            if k in ('cache_read','cache_write'):return []
            continue
        if n and prices['rates'].get(k) is None:return []
        if n:total+=Decimal(n)*Decimal(prices['rates'][k])/Decimal(1000000)
    return [{'amount':str(total),'currency':currency,'kind':'estimate','source':prices['source'],'price_version':effective}]

def backfill(root):
    """Only exact product job session IDs. No scanning arbitrary unrelated AI conversations."""
    who=owner(root)
    if not who:return {'imported':0,'unknown':0}
    jobs_db=database.open(root,"xinxiang")
    try:jobs=[dict(zip(('id','kind','session','engine','created'),r)) for r in jobs_db.execute("SELECT id,kind,session,session_engine,created FROM jobs WHERE session IS NOT NULL")]
    finally:jobs_db.close()
    imported=unknown_count=0
    current=latest(root,who);metered={str(d.get('conversation')) for _,d in current if d.get('source') not in ('historical_claude','historical_codex')}
    for job in jobs:
        sid=str(job['session']);engine=job['engine']
        if not sid or sid in metered or not all(c.isalnum() or c in '-_' for c in sid):continue
        if engine=='claude':files=list((Path.home()/'.claude/projects').glob('*/'+sid+'.jsonl'))
        elif engine=='codex':files=list((Path.home()/'.codex/sessions').glob('*/*/*/rollout-*'+sid+'.jsonl'))
        else:files=[]
        if not files:
            try:at=datetime.fromisoformat(job['created']).timestamp()
            except (ValueError,TypeError):at=time.time()
            write(root,'history-job:'+job['id'],{'owner':who,'feature':job['kind'],'task':job['id'],'conversation':sid,'provider':engine or 'external','model':'未知','source':'historical_no_receipt','complete':False,'status':'unknown','tokens':{k:None for k in FIELDS},'money':[],'ended':at,'note':'已关联本产品会话，但没有可读取的供应商用量回执'},'missing');unknown_count+=1;continue
        file=max(files,key=lambda p:p.stat().st_mtime);previous={};found=0
        for line in file.read_text(encoding='utf-8',errors='replace').splitlines():
            try:event=json.loads(line)
            except ValueError:continue
            raw=None;key=None;model='未知'
            if engine=='claude' and event.get('type')=='assistant':
                msg=event.get('message') or {};raw=msg.get('usage');key=msg.get('id');model=msg.get('model') or '未知'
            elif engine=='codex' and event.get('type')=='event_msg' and (event.get('payload') or {}).get('type')=='token_count':
                info=(event['payload'].get('info') or {});total=info.get('total_token_usage') or {};raw={k:max(0,v-previous.get(k,0)) for k,v in total.items() if type(v) is int};previous=total;key=hashlib.sha256(json.dumps(total,sort_keys=True).encode()).hexdigest()
            if not isinstance(raw,dict) or not key:continue
            try:at=datetime.fromisoformat(str(event.get('timestamp')).replace('Z','+00:00')).timestamp()
            except ValueError:continue
            write(root,'history:'+sid+':'+key,{'owner':who,'feature':job['kind'],'task':job['id'],'conversation':sid,'provider':engine,'model':model,'account':'历史账号未记录','plan':'订阅/本机CLI','source':'historical_'+engine,'complete':True,'status':'historical','tokens':normalize(raw),'money':[],'ended':at,'timestamp_basis':'供应商日志时间；仅明确关联本产品job的会话'},'receipt');found+=1
        imported+=found
    return {'scanned_receipts':imported,'missing_sources':unknown_count,'note':'幂等回填；不重新执行任务，不推测历史实付金额'}
