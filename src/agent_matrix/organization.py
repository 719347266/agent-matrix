"""One durable home per item, distinct from factual person/source associations.

Legacy data is projected, never bulk rewritten. Explicit owner edits always win over AI guesses.
All writes are atomic, revision-checked and optionally idempotent. History retains prior facts.
"""
import json
from datetime import datetime
from . import db as database
from .models import MatrixError
from .timeutil import TZ

KINDS={'project','daily','client','personal'}
ROLES=('initiator','executor','feedback','related')


def stamp():return datetime.now(TZ).isoformat(timespec='seconds')
def dump(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'))
def names(value):
    if value is None:return []
    values=value if isinstance(value,list) else [value]
    out=[]
    for v in values:
        if isinstance(v,dict):v=v.get('name') or v.get('text') or ''
        if not isinstance(v,str):continue
        name=' '.join(v.split())[:80]
        if name and name not in out:out.append(name)
    return out[:30]


def stored(root):
    db=database.open(root,'xinxiang')
    try:
        return {rid:{'ownership':json.loads(home) if home else None,'participants':json.loads(people) if people else None,'revision':revision,'updated':at} for rid,home,people,revision,at in db.execute('SELECT record_id,ownership,participants,revision,updated FROM item_organization')}
    finally:db.close()


def clean_home(value, project_ids=None):
    if not isinstance(value,dict) or value.get('kind') not in KINDS:raise MatrixError('请选择项目工作、日常工作、客户或个人生活。')
    kind=value['kind'];out={'kind':kind,'project_id':None,'client':None}
    if kind=='project':
        pid=value.get('project_id')
        if isinstance(pid,bool) or not isinstance(pid,int) or pid<=0 or (project_ids is not None and pid not in project_ids):raise MatrixError('项目不存在或已删除，请重新选择。')
        out['project_id']=pid
    if kind=='client':
        client=value.get('client')
        if not isinstance(client,str) or not client.strip() or len(client)>80:raise MatrixError('请填写客户名称。')
        out['client']=' '.join(client.split())
    return out


def clean_people(value):
    if not isinstance(value,dict) or set(value)-set(ROLES):raise MatrixError('人物关系格式不正确。')
    out={}
    for role in ROLES:
        v=value.get(role,[] if role=='related' else None)
        if role=='related':
            if not isinstance(v,list) or len(v)>30 or any(not isinstance(x,str) or len(x)>80 for x in v):raise MatrixError('相关人请按姓名列表填写，最多 30 人。')
            out[role]=names(v)
        else:
            if v is not None and (not isinstance(v,str) or len(v)>80):raise MatrixError('每个角色只填写一位姓名，未知可留空。')
            out[role]=names(v)[0] if names(v) else None
    return out


def legacy_people(row):
    """Only role-specific fields; quote sender/title mentions never become initiator/executor."""
    result={role:None for role in ROLES};result['related']=names(row.get('相关人'))
    for role,field in [('initiator','发起人'),('executor','负责人'),('feedback','反馈对象')]:
        values=names(row.get(field));result[role]=values[0] if len(values)==1 else None
    return result


def resolve(row, explicit=None, *, chosen=None, projects=(), suggested=None):
    """Canonical precedence: explicit home > old manual project > structured fact > project guess > daily."""
    ids={p['id'] for p in projects};rid=row.get('record_id') or row.get('rid');record=explicit or {}
    home=record.get('ownership');by='本人' if home else '默认'
    if not home and chosen is not None and rid in chosen:
        home={'kind':'project' if chosen[rid] else 'daily','project_id':chosen[rid] or None,'client':None};by='本人'
    if not home:
        raw=row.get('归属')
        if isinstance(raw,dict) and raw.get('kind') in KINDS:
            try:home=clean_home(raw);by='来源事实'
            except MatrixError:pass
        if not home and row.get('归属类型')=='个人生活':home={'kind':'personal','project_id':None,'client':None};by='来源事实'
        client=names(row.get('客户'))
        if not home and len(client)==1:home={'kind':'client','project_id':None,'client':client[0]};by='来源事实'
    if not home and suggested and suggested[0] in ids:
        home={'kind':'project','project_id':suggested[0],'client':None};by=suggested[1]
    home=dict(home or {'kind':'daily','project_id':None,'client':None})
    missing=None
    if home['kind']=='project' and home.get('project_id') not in ids:
        missing=home.get('project_id');home={'kind':'daily','project_id':None,'client':None}
    return {**home,'by':by,'missing_project':missing}


def decorate(root, rows, items, projects, suggested):
    records=stored(root)
    db=database.open(root,'xinxiang')
    try:
        chosen=dict(db.execute('SELECT record_id,project_id FROM item_projects'))
        sources={rid:json.loads(fact) for rid,fact in db.execute('SELECT record_id,fact FROM item_requesters')}
    finally:db.close()
    raw={r.get('record_id'):r for r in rows}
    for item in items:
        rid=item['rid'];record=records.get(rid,{});row=raw.get(rid,{})
        item['ownership']=resolve(row,record,chosen=chosen,projects=projects,suggested=suggested.get(rid))
        item['participants']=record.get('participants') if record.get('participants') is not None else legacy_people(row)
        if record.get('participants') is None and not item['participants']['initiator'] and rid in sources:
            fact = sources[rid]
            item['participants']['initiator'] = ('本人' if fact.get('self') else fact.get('name')) or None
        item['organization_revision']=record.get('revision',0)
        # Legacy associations remain inspectable even when the exclusive home changed.
        item['association_evidence']={'source_person':(item.get('origin') or {}).get('person'),'legacy_project':chosen.get(rid),'suggested_project':(suggested.get(rid) or (None,))[0]}
        item['project']=item['ownership']['project_id']
        item['project_by']=item['ownership']['by'] if item['project'] else None
    return items


def edit(root, record_ids, *, ownership=None, participants=None, request_id=None, revisions=None):
    rids=list(dict.fromkeys(record_ids))
    if not rids or len(rids)>300 or any(not isinstance(r,str) or not r or len(r)>100 for r in rids):raise MatrixError('请选择有效事项（每次最多 300 项）。')
    if ownership is None and participants is None:raise MatrixError('没有要保存的修改。')
    if participants is not None and len(rids)!=1:raise MatrixError('人物关系请逐项修改。')
    if request_id is not None and (not isinstance(request_id,str) or not 8<=len(request_id)<=100):raise MatrixError('请求标识无效，请重新操作。')
    revisions=revisions or {}
    if not isinstance(revisions,dict):raise MatrixError('事项版本无效，请刷新后重试。')
    payload=dump({'ids':rids,'ownership':ownership,'participants':participants,'revisions':revisions})
    db=database.open(root,'xinxiang')
    try:
        with db:
            db.execute('BEGIN IMMEDIATE')
            if request_id:
                old=db.execute('SELECT payload,result FROM organization_receipts WHERE request_id=?',(request_id,)).fetchone()
                if old:
                    if old[0]!=payload:raise MatrixError('同一请求不能用于不同修改，请刷新后重试。')
                    return json.loads(old[1])
            ids={r[0] for r in db.execute('SELECT id FROM projects WHERE active=1')}
            home=clean_home(ownership,ids) if ownership is not None else None
            people=clean_people(participants) if participants is not None else None
            result={}
            for rid in rids:
                old=db.execute('SELECT ownership,participants,revision FROM item_organization WHERE record_id=?',(rid,)).fetchone()
                before={'ownership':json.loads(old[0]) if old and old[0] else None,'participants':json.loads(old[1]) if old and old[1] else None,'revision':old[2] if old else 0}
                if rid in revisions and revisions[rid]!=before['revision']:raise MatrixError('事项已在别处更新，请刷新后重试；本次没有覆盖。')
                after={'ownership':home if home is not None else before['ownership'],'participants':people if people is not None else before['participants'],'revision':before['revision']+1}
                at=stamp()
                db.execute('INSERT INTO item_organization VALUES (?,?,?,?,?) ON CONFLICT(record_id) DO UPDATE SET ownership=excluded.ownership,participants=excluded.participants,revision=excluded.revision,updated=excluded.updated',(rid,dump(after['ownership']) if after['ownership'] is not None else None,dump(after['participants']) if after['participants'] is not None else None,after['revision'],at))
                if home is not None and home['kind']=='client':
                    tag_row=db.execute("SELECT value FROM settings WHERE key='people:kind'").fetchone()
                    tags=json.loads(tag_row[0]) if tag_row else {}
                    if home['client'] not in tags:
                        tags[home['client']]='客户'
                        db.execute("INSERT INTO settings(key,value) VALUES('people:kind',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(dump(tags),))
                if home is not None:
                    db.execute('INSERT INTO item_projects(record_id,project_id,created) VALUES(?,?,?) ON CONFLICT(record_id) DO UPDATE SET project_id=excluded.project_id,created=excluded.created',(rid,home['project_id'] or 0,at))
                db.execute('INSERT INTO organization_history(request_id,record_id,previous,current,created) VALUES(?,?,?,?,?)',(request_id,rid,dump(before),dump(after),at))
                result[rid]=after
            if request_id:db.execute('INSERT INTO organization_receipts VALUES(?,?,?,?)',(request_id,payload,dump(result),stamp()))
            return result
    finally:db.close()
