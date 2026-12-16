"""公司级资金预测规律。首次明确保存时才建表，随本地账本备份。"""
from datetime import date
import json
import re

from desk_forecast import clean, subject


def rules(db, cid):
    if not db.execute("select 1 from sqlite_master where type='table' and name='desk_pattern'").fetchone():
        return []
    return [dict(json.loads(data), id=rid, version=version, active=bool(active))
            for rid, data, version, active in db.execute(
                'select id,data,version,active from desk_pattern where company_id=? order by id desc', (cid,))]


def applicable(db, cid, month):
    # 同一个业务有当月例外时，仅覆盖该月，不改变长期规律。
    selected = {}
    for rule in sorted(rules(db, cid), key=lambda r: bool(r['scope'])):
        if rule['active'] and rule['start'] <= month and rule['scope'] in ('', month):
            selected[signature(rule)] = rule
    return list(selected.values())


def signature(rule):
    return (rule['code'], rule['cur'], rule['income'], clean(rule['party']), rule['subject'])


def valid_month(value):
    if not isinstance(value, str) or not re.fullmatch(r'[1-9]\d{3}-(0[1-9]|1[0-2])', value):
        raise ValueError('请选择有效月份')
    return value


def change(db, cid, d, batch, cents):
    current = rules(db, cid)
    rid = int(d.get('id') or 0)
    old = next((r for r in current if r['id'] == rid), None)
    op = d.get('op', 'save')
    if (rid or op != 'save') and (not old or d.get('version') != old['version']):
        raise ValueError('规律已经变化，请重新打开规律管理')
    if op == 'delete':
        db.execute('delete from desk_pattern where company_id=? and id=?', (cid, rid))
    elif op == 'toggle':
        db.execute('update desk_pattern set active=1-active,version=version+1 where company_id=? and id=?', (cid, rid))
    elif op in ('save','exception'):
        step = int(str(d['step']))
        if not 0 <= step <= 120:
            raise ValueError('间隔应为 1 至 120 个月，一次性请选 0')
        start = valid_month(d['month'])
        if (not old or op=='exception') and start < date.today().strftime('%Y-%m'):
            raise ValueError('历史月份只按实际发生数填报')
        anchor = valid_month(d['anchor']) if step else start
        fixed = cents(d['amount']) if step and d.get('amount') not in ('', None) else None
        if fixed is not None and fixed <= 0:
            raise ValueError('预计金额应大于零，留空可按历史金额估算')
        if old:
            data = {k:v for k,v in old.items() if k not in ('id','version','active')}
        else:
            row = db.execute("""select e.id,e.description,e.party,e.date,e.debit,e.credit,a.currency
                from entries e join accounts a on a.id=e.account_id
                where e.id=? and a.company_id=?""", (int(d['entry']),cid)).fetchone()
            if not row or row['date'][:7] > start:
                raise ValueError('请核对公司和来源流水')
            text, party = row['description'] or '', row['party'] or ''
            if text != d['text'] or party != d['party'] or row['date'] != d['date']:
                raise ValueError('流水已变化，请重新生成后确认')
            if not subject(text) and not clean(party):
                raise ValueError('缺少可识别的摘要或对方，建议核定科目预算')
            code = int(d['code'])
            if cid == 10 and code == 22:
                raise ValueError('按需下拨项目无需设置周期')
            data = dict(company=cid, code=code, label=str(d['label'])[:120], entry=row['id'],
                        date=row['date'], text=text, party=party, subject=subject(text),
                        income=(row['debit'] or 0) >= (row['credit'] or 0), cur=row['currency'],
                        currency=d['currency'], reference=cents(d['reference']))
            if data['reference'] <= 0 or data['currency'] not in ('CNY','MOP'):
                raise ValueError('请核对来源金额及币种')
        if op == 'exception':
            if old['scope'] or d.get('remember') or start < old['start']:
                raise ValueError('请核对单月例外范围')
            rid, old = 0, None
        data.update(step=step, anchor=anchor, start=start, fixed=fixed,
                    scope='' if d.get('remember') is True else start)
        for r in current:
            if r['id'] != rid and signature(r) == signature(data) and r['scope'] == data['scope']:
                raise ValueError('相同业务已保存，请在预测规律中编辑或启用原记录')
        payload = json.dumps(data, ensure_ascii=False)
        if old:
            db.execute('update desk_pattern set data=?,version=version+1 where company_id=? and id=?',
                       (payload,cid,rid))
        else:
            db.execute("""create table if not exists desk_pattern(
                id integer primary key autoincrement, company_id integer not null,
                data text not null, active integer default 1, version integer default 1)""")
            rid = db.execute('insert into desk_pattern(company_id,data) values(?,?)',(cid,payload)).lastrowid
    else:
        raise ValueError('未知规律操作')
    new = next((r for r in rules(db,cid) if r['id'] == rid), None)
    db.execute("""insert into desk_log(batch,source,path,entity,op,before_json,after_json)
        values(?,'页面','/api/desk/patterns','desk_pattern',?,?,?)""",
        (batch, '删除' if not new else '修改' if old else '新增',
         json.dumps(old,ensure_ascii=False) if old else None, json.dumps(new,ensure_ascii=False) if new else None))
    return dict(item=new)


def revisions(db, cid, rid):
    result = []
    for at, op, payload in db.execute("""select at,op,coalesce(after_json,before_json)
            from desk_log where entity='desk_pattern' order by id desc"""):
        value = json.loads(payload)
        if value['company']==cid and value['id']==rid:
            result.append(dict(at=at,op=op,item=value))
    return result
