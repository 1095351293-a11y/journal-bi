"""按公司从已保存的普通流水提取偏好。查询只读，学习不改历史账。"""
from collections import defaultdict
from difflib import SequenceMatcher
import hashlib
import re

import desk_subjects as subjects
from desk_forecast import clean, subject
from desk_plan import PLAN_COMPANIES

FIELDS = ('project','pay_method','party')
METHODS = ('check','remit')


def remember(db, eid, data, previous=None):
    """与正常保存共用事务。记录字段来源和纠错先后，不复制金额或摘要。"""
    flags = data.get('learning')
    if not isinstance(flags,dict):
        return
    row = db.execute('select * from entries where id=?',(eid,)).fetchone()
    if not row or row['transfer_id'] or row['group_in'] or row['group_link']:
        return
    for name in FIELDS:
        if previous and previous[name]==row[name]:
            continue
        if not row[name] and not previous:
            continue
        db.execute("""create table if not exists desk_learn_input(
            seq integer primary key autoincrement, entry_id integer, field text, value text, automatic integer,
            unique(entry_id,field), foreign key(entry_id) references entries(id) on delete cascade)""")
        db.execute("""insert or replace into desk_learn_input(entry_id,field,value,automatic)
                      values(?,?,?,?)""",(eid,name,row[name],int(bool(flags.get(name)))))


def exists(db, name):
    return db.execute("select 1 from sqlite_master where type='table' and name=?",(name,)).fetchone()


def normalize(text):
    # 不抹掉房号、合同编号等业务标识。
    text = re.sub(r'(?<!\d)\d{1,3}(?:,\d{3})+(?:\.\d+)?元', '', text or '')
    return subject(text).replace('物业管理服务费','物业管理费')


def groups(db, cid, direction='', skip=0):
    if not cid or not db.execute('select 1 from companies where id=?',(cid,)).fetchone():
        raise ValueError('请先选择一家公司')
    codes = subjects.catalog()[1] if cid in PLAN_COMPANIES else {}
    marks = {}
    if exists(db,'desk_learn_input'):
        marks = {(r['entry_id'],r['field']):r for r in db.execute("""
            select m.* from desk_learn_input m join entries e on e.id=m.entry_id
            join accounts a on a.id=e.account_id where a.company_id=?""",(cid,))}
    prefs = {}
    if exists(db,'desk_learn_pref'):
        prefs = {r['token']:r for r in db.execute('select * from desk_learn_pref where company_id=?',(cid,))}
    tags = defaultdict(set)
    for eid, tid in db.execute("""select t.entry_id,t.tag_id from entry_tags t join entries e on e.id=t.entry_id
                                 join accounts a on e.account_id=a.id where a.company_id=?""",(cid,)):
        tags[eid].add(tid)
    buckets = defaultdict(list)
    for r in db.execute("""select e.id,e.description,e.party,e.date,e.project,e.pay_method,e.account_id,
                case when e.debit>0 then 'in' else 'out' end as dir
            from entries e join accounts a on a.id=e.account_id
            where a.company_id=? and e.id<>? and coalesce(e.transfer_id,'')=''
              and not coalesce(e.group_in,0) and not coalesce(e.group_link,0)
              and ((e.debit>0 and e.credit=0) or (e.credit>0 and e.debit=0))
              and not exists(select 1 from entry_items i where i.entry_id=e.id)
            order by e.date desc,e.id desc""",(cid,skip)):
        if direction and direction!=r['dir']:
            continue
        key = normalize(r['description'])
        if len(key)<2 or key in ('其他','转账','无摘要','内部调拨','往来款','汇款','支票') or key.isdigit():
            continue
        buckets[(r['dir'],key,clean(r['party'] or ''))].append(r)
    parties = defaultdict(set)
    for dr,key,party in buckets:
        parties[dr,key].add(party)
    result = []
    for (dr,key,party), rows in buckets.items():
        token = hashlib.sha256(('\0'.join((str(cid),dr,key,party))).encode()).hexdigest()
        pref = prefs.get(token)
        first = rows[0]
        g = dict(token=token,key=key,direction=dr,party=first['party'] or '',text=first['description'],
                 count=len(rows),last=first['date'],ignored=bool(pref and pref['ignored']),fields={})
        g['ambiguous'] = len(parties[dr,key])>1
        if len(rows)>=3:
            common = set.intersection(*(tags[r['id']] for r in rows[:3]))
            if len(common)==1:
                g['fields']['tag_id'] = dict(value=common.pop(),auto=False)
        for field in (*FIELDS,'account_id'):
            samples = []
            for row in rows:
                val = row[field]
                marker = marks.get((row['id'],field))
                seq = 0
                if marker and marker['value']==val:
                    if marker['automatic']:
                        continue
                    seq = marker['seq']
                if field=='project':
                    val = subjects.explicit(val,dr,codes)
                    if codes.get(val,{}).get('hasChildren'):
                        val = None
                if field=='pay_method' and val not in METHODS:
                    val = None
                if val or seq:
                    samples.append((seq,row['date'],row['id'],val))
            samples.sort(reverse=True)
            override = pref[field] if pref and field in ('project','pay_method') else None
            if override and field=='project' and codes.get(override,{}).get('direction')!=dr:
                override = None
            val = override or (samples[0][3] if samples else None)
            if field=='account_id' and samples:
                accounts = [s[3] for s in samples]
                val = max(dict.fromkeys(accounts),key=accounts.count)
            if not val:
                continue
            # 最近三次独立选择一致才自动填。一次纠错立即打破旧的一致性。
            stable = field!='account_id' and len(samples)>=3 and all(x[3]==val for x in samples[:3])
            g['fields'][field] = dict(value=val,auto=bool(stable or override),fixed=bool(override),
                                      votes=sum(x[3]==val for x in samples),total=len(samples))
        if len(rows)>1 or pref or any(k in g['fields'] for k in ('project','pay_method')):
            result.append(g)
    return result, list(codes.values())


def match(db, cid, d):
    dr = d.get('direction')
    text,party = str(d.get('text') or '').strip(),str(d.get('party') or '').strip()
    if dr not in ('in','out') or len(text)>1000:
        raise ValueError('请核对摘要和收支方向')
    if cid in PLAN_COMPANIES:
        data = subjects.suggest(db,cid,[dict(text=text,party=party,direction=dr)])
    else:
        # 未纳入月度报表的公司只用通用摘要词，不套用其他公司的规则或历史。
        try:
            codes = subjects.catalog()[1]
        except (ValueError, FileNotFoundError):
            codes = {}
        code = subjects.fallback(text, dr)
        if codes.get(code, {}).get('direction') != dr or codes[code]['hasChildren']:
            code = None
        data = dict(codes=list(codes.values()), generic=True,
                    items=[dict(code=code, reason='通用关键词' if code else '待确认')])
    if not text:
        return data
    item = data['items'][0]
    key = normalize(text)
    matches = []
    if key and item['reason']!='不计入计划':
        for g in groups(db,cid,dr,int(d.get('entry') or 0))[0]:
            other = clean(g['party'])
            if party and other and other!=clean(party):
                continue
            if g['key']==key:
                score = 1
            elif min(len(key),len(g['key']))>=5 and re.findall(r'\d+',key)==re.findall(r'\d+',g['key']):
                score = SequenceMatcher(None,key,g['key'],autojunk=False).ratio()
            else:
                continue
            if score>=.82:
                matches.append((score,int(bool(party and other)),g))
    matches.sort(key=lambda x:x[:2],reverse=True)
    fields = {}
    if matches:
        score,_,best = matches[0]
        ambiguous = len(matches)>1 and matches[1][:2]==matches[0][:2]
        if not ambiguous and not best['ignored'] and (party or not best['ambiguous']):
            fields = best['fields']
            data['evidence'] = dict(count=best['count'],exact=score==1,text=best['text'])
            if score<1:
                for f in fields.values():
                    f['auto']=False
    if not party and fields.get('party',{}).get('auto') and d.get('fillParty'):
        party = fields['party']['value']
        if cid in PLAN_COMPANIES:
            item = subjects.suggest(db,cid,[dict(text=text,party=party,direction=dr)])['items'][0]
            data['items'][0] = item
    rule = next((r for r in db.execute("""select * from desk_rule where company_id=? and direction=?
                  order by id desc""",(cid,dr)) if r['keyword'] in text+' '+party),None)
    if rule:
        data['rule']=rule['keyword']
        for dst,src in (('pay_method','method'),('account_id','account_id'),('tag_id','tag_id')):
            if rule[src]:
                fields[dst]=dict(value=rule[src],auto=False,rule=True)
    if item['reason'] in ('记账规则','不计入计划'):
        fields.pop('project',None)
    learned = fields.get('project')
    if learned and d.get('preserve'):
        learned['auto'] = False
    if learned and learned['auto']:
        item.update(code=learned['value'],reason='人工纠正' if learned['fixed'] else '历史匹配')
    data['fields']=fields
    return data


def manage(db,cid,d):
    rows,codes = groups(db,cid)
    g = next((r for r in rows if r['token']==d.get('token')),None)
    if not g:
        raise ValueError('该记录已变化，请刷新后重试')
    op = d.get('op')
    if op not in ('ignore','reset','correct'):
        raise ValueError('未知操作')
    code = int(d.get('project') or 0)
    method = d.get('pay_method') or ''
    if code and not any(c['id']==code and c['direction']==g['direction'] and not c['hasChildren'] for c in codes):
        raise ValueError('请选择同方向的资金计划子项目')
    if method and method not in METHODS:
        raise ValueError('未知付款方式')
    if op=='correct' and not (code or method):
        raise ValueError('请指定项目或付款方式')
    db.execute("""create table if not exists desk_learn_pref(
        company_id integer,token text,project integer,pay_method text,ignored integer,
        primary key(company_id,token))""")
    db.execute('delete from desk_learn_pref where company_id=? and token=?',(cid,g['token']))
    if op!='reset':
        db.execute('insert into desk_learn_pref values(?,?,?,?,?)',
                   (cid,g['token'],code,method,int(op=='ignore')))
