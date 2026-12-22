"""只保存选中月份的银行明细和复核决定。账本金额始终取实时值。"""
import json
from collections import Counter
from datetime import datetime
from uuid import uuid4

from desk_bank import ledger, match, period, signature


def _account_key(account):
    return signature([account[k] for k in ('company_id', 'currency', 'account_no')])


def _get(db, account, month):
    period(month)
    if not db.execute("select 1 from sqlite_master where name='desk_recon'").fetchone():
        return None
    row = db.execute('select payload from desk_recon where account_id=? and month=?',
                     (account['id'], month)).fetchone()
    if row:
        data = json.loads(row[0])
        if data['identity'] == _account_key(account):
            return data


def _write(db, account, month, data):
    db.execute("""create table if not exists desk_recon(
        account_id integer not null references accounts(id) on delete cascade,
        month text not null, payload text not null, primary key(account_id,month))""")
    data['version'] = uuid4().hex
    db.execute('insert or replace into desk_recon values(?,?,?)',
               (account['id'], month, json.dumps(data, ensure_ascii=False)))


def _key(row):
    return signature({k:row.get(k) for k in ('id','date','value','party','description',
                                            'balance','parts','check_no','sourceIn','sourceOut')})


def _sides(rows):
    # 收、支分开比较；净额相同不能抵消方向错误。
    return (sum(x['value'] for x in rows if x['value'] > 0),
            -sum(x['value'] for x in rows if x['value'] < 0))


def _groups(rows, entries, reviews):
    # 人工配对按两边逐条校验，其他流水新增或修改不影响已核对的组。
    pools = {side:{_key(x):x for x in items} for side,items in [('bank',rows),('book',entries)]}
    paired, marks = [], {}
    for review in reviews:
        keys = review['keys']
        if not all(set(keys[s]) <= pools[s].keys() for s in pools):
            continue
        if review['kind'] == '人工匹配':
            pair = {s:[pools[s][k] for k in keys[s]] for s in pools}
            if _sides(pair['bank']) != _sides(pair['book']):
                continue
            for s in pools:
                for k in keys[s]:
                    pools[s].pop(k)
            paired.append(dict(**pair, kind=review['kind'], review=review))
        else:
            marks[signature(keys)] = review
    rest = match(list(pools['bank'].values()), list(pools['book'].values()))
    # 仅账本的确认不能挡住后续的新银行证据。
    for g in rest:
        keys = {s:sorted(_key(x) for x in g[s]) for s in pools}
        mark = marks.get(signature(keys))
        if mark and g['kind'] == mark['original']:
            g.update(kind=mark['kind'], review=mark)
    return paired + rest


def _result(db, account, month, data, book=None):
    obj = dict(book if book is not None else ledger(db, account, month))
    stamp = signature(obj)
    groups = _groups(data['rows'], obj.pop('rows'), data['reviews'])
    end = db.execute('select balance from desk_bank where account_id=? and month=?',
                     (account['id'],month)).fetchone()
    net = sum(x['value'] for x in data['rows'])
    booknet = obj['income']-obj['expense']
    pending = sum(g['kind']!='已匹配' and 'review' not in g for g in groups)
    return dict(obj, account=account['id'], month=month, months=data['months'],
                stamp=stamp, groups=groups, errors=data['errors'], skipped=data['skipped'],
                counts=dict(Counter(g['kind'] for g in groups)), pending=pending,
                banknet=net, booknet=booknet, end=end[0] if end else None,
                adjusted=end[0]-net+booknet if end else None,
                version=data['version'], savedAt=data['savedAt'], sign=data['sign'],
                invalidated=len(data['reviews'])-sum('review' in g for g in groups))


def restore(db, account, month):
    data = _get(db, account, month)
    if not data:
        return dict(rows=ledger(db,account,month)['rows'])
    return _result(db, account, month, data)


def overview(db, account, month, book):
    data = _get(db, account, month)
    if not data:
        return ''
    result = _result(db, account, month, data, book)
    if result['errors']:
        return '流水不完整'
    if result['pending']:
        return f"待核 {result['pending']} 组"
    if any(g['kind'] not in ('已匹配','人工匹配') for g in result['groups']):
        return '已核，仍有未配对项'
    return '流水已对账'


def save(db, account, month, rows, errors, sign, replace):
    current = [x for x in rows if x['date'][:7]==month]
    if not current:
        raise ValueError('所选月份没有可对账的流水。'+'；'.join(errors[:5]))
    old = _get(db, account, month)
    months = sorted({x['date'][:7] for x in rows})
    skipped = len(rows)-len(current)
    if old:
        same = old['rows']==current and old['errors']==errors
        if not same and replace!=old['version']:
            return dict(replaceVersion=old['version'], account=account['id'], month=month)
        if same and old['months']==months and old['skipped']==skipped and old['sign']==(sign or 'auto'):
            return _result(db, account, month, old)
    data = dict(identity=_account_key(account), rows=current, errors=errors,
                months=months, skipped=skipped,
                sign=sign or 'auto', savedAt=datetime.now().strftime('%Y-%m-%d %H:%M'),
                reviews=old['reviews'] if old else [])
    _write(db,account,month,data)
    return _result(db,account,month,data)


def review(db, account, month, d):
    data = _get(db,account,month)
    if not data or data['version']!=d.get('version'):
        raise ValueError('对账记录已更新，请刷新后重试')
    current = _result(db, account, month, data)
    if current['stamp']!=d.get('stamp'):
        raise ValueError('账本已变更，请刷新后重新核对')
    op = d.get('op')
    if op=='forget':
        db.execute('delete from desk_recon where account_id=? and month=?',(account['id'],month))
        return
    groups = current['groups']
    reviews = [g['review'] for g in groups if 'review' in g]
    if op=='undo':
        reviews = [r for r in reviews if r['id']!=d.get('id')]
        if len(reviews)==len(data['reviews'])-current['invalidated']:
            raise ValueError('找不到这条人工确认')
    else:
        pending = [g for g in groups if 'review' not in g and g['kind']!='已匹配']
        picks = {}
        keys = {}
        for s in ('bank','book'):
            ids = d.get(s, [])
            if not isinstance(ids,list) or any(type(i)!=int for i in ids) or len(set(ids))!=len(ids):
                raise ValueError('请选择不同的流水')
            pool = {x['id']:x for g in pending for x in g[s]}
            if not set(ids)<=pool.keys():
                raise ValueError('流水已处理或不属于当前对账范围')
            picks[s] = [pool[i] for i in ids]
            keys[s] = sorted(_key(x) for x in picks[s])
        original = next((g['kind'] for g in pending if all(
            sorted(_key(x) for x in g[s])==keys[s] for s in keys)), None)
        if op=='pair':
            if not all(picks.values()) or _sides(picks['bank'])!=_sides(picks['book']):
                raise ValueError('人工匹配需要同时选择两侧流水，且收入、支出须分别一致')
            kind = '人工匹配'
        elif op=='paid' and original=='仅账本' and len(picks['book'])==1:
            kind = '已确认付款' if picks['book'][0]['value']<0 else '已确认收款'
        elif op=='checked' and original:
            kind = '已核差异'
        else:
            raise ValueError('请重新选择待核对的流水')
        note = str(d.get('note') or '').strip()
        if len(note)>200:
            raise ValueError('核对说明不能超过 200 字')
        reviews.append(dict(id=uuid4().hex, keys=keys, kind=kind, original=original,
                            note=note, at=datetime.now().strftime('%Y-%m-%d %H:%M')))
    data['reviews'] = reviews
    _write(db,account,month,data)
