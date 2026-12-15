"""对账金额统一用分。对账只读，补录另走手工批量确认。"""
import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
from itertools import combinations
from agent_write import _read_table, _guess_header, _parse_date


def cents(value):
    try:
        v = Decimal(str(value).strip().replace(',', '').replace('，',''))
        if not v.is_finite() or abs(v) > 10**13:
            raise ValueError()
        return int((v*100).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
    except (InvalidOperation, ValueError):
        raise ValueError('请核实金额格式') from None


def period(m):
    start = date.fromisoformat(m+'-01')
    return start.isoformat(), ((start+timedelta(days=32)).replace(day=1)-timedelta(days=1)).isoformat()


def read_bank(path, account, month, sign='auto', detect=None):
    if path.suffix.lower()=='.pdf':
        from desk_pdf import read_pdf
        period(month)
        return read_pdf(path,account,month,sign,detect)
    table = _read_table(str(path),path.suffix[1:])
    if not table:
        raise ValueError('文件为空')
    fields, pos, _ = _guess_header(table)
    header = [str(c or '').strip() for c in table[pos]]
    for k,pat in [('currency','^(交易)?(币种|币别|货币|currency)$'),
                  ('account','^(本方账号|账户号码|账号|account no)$'),('party','^对方单位$'),
                  ('payer','付方账号|付款人账号|付款账号'),('recv','收方账号|收款人账号|收款账号')]:
        for i,v in enumerate(header):
            if re.search(pat,v,re.I):
                fields[k]=i
                break
    if 'date' not in fields or not {'income','expense','amount'}.intersection(fields):
        raise ValueError('未找到日期和金额列。支持交易日期、收入、支出，或金额与收付标志。')
    if detect and 'account' in fields:
        idx=fields['account']
        nums={str(row[idx]).strip() for row in table[pos+1:] if idx<len(row) and row[idx]}
        if len(nums)==1:
            account=detect(nums.pop(), '')
    out,errors = [],[]
    number = re.sub(r'\D','',account['account_no'] or '')
    for n,row in enumerate(table[pos+1:],pos+2):
        def cell(k):
            i=fields.get(k,len(row))
            return row[i] if i<len(row) and row[i] is not None else ''
        def digits(k):
            return re.sub(r'\D','',str(cell(k)))
        if not any(str(x or '').strip() for x in row):
            continue
        try:
            day = _parse_date(cell('date'),int(month[:4]))
            if day:
                day=day[:10]
            if not day:
                raise ValueError('日期无法识别')
            date.fromisoformat(day)
            currency = str(cell('currency')).strip().upper()
            currency = {'澳门币':'MOP','澳門元':'MOP','港币':'HKD','港元':'HKD','人民币':'CNY',
                        'RMB':'CNY','美元':'USD'}.get(currency,currency)
            if currency and currency!=account['currency']:
                raise ValueError('币种与账户不符')
            if number and digits('account') and digits('account')!=number:
                raise ValueError('本方账号不符')
            inc,exp = (cents(cell(k) or 0) for k in ('income','expense'))
            if inc*exp or min(inc,exp)<0:
                raise ValueError('请核实收支列')
            value = inc-exp
            if not value:
                v=cents(cell('amount') or 0)
                flag=str(cell('flag')).strip().lower()
                if not v:
                    raise ValueError('金额为空或零')
                if sign=='out':
                    value=-abs(v)
                elif sign=='in':
                    value=abs(v)
                elif sign=='signed':
                    value=v
                elif re.search('支|付|出|借|^(d|dr|debit|out)$',flag) or number and number==digits('payer'):
                    value=-abs(v)
                elif re.search('收|入|进|贷|^(c|cr|credit|in)$',flag) or number and number==digits('recv'):
                    value=abs(v)
                elif v<0:
                    value=v
                else:
                    raise ValueError('方向不明确，请指定正负号口径')
            out.append(dict(id=n,date=day,value=value,description=str(cell('description')).strip(),
                            party=str(cell('party')).strip(),balance=cents(cell('balance')) if cell('balance')!='' else None))
        except (ValueError,TypeError) as e:
            errors.append(f'第 {n} 行 · {e}')
    return out,errors


def match(rows, entries):
    groups=[]
    used=[set(),set()]
    def pair(kind, a, b):
        groups.append(dict(kind=kind,bank=a,book=b))
        for taken,items in zip(used,(a,b)):
            taken.update(x['id'] for x in items)
    def remaining(side):
        return [x for x in (rows,entries)[side] if x['id'] not in used[side]]
    def keyed(items):
        d=defaultdict(list)
        for x in items:
            d[x['date'],x['value']].append(x)
        return d
    # 先处理原列负数冲账，避免把被冲销的支出或冲账当成应补录的收入。
    for x in rows:
        if x['id'] in used[0] or min(x.get('sourceIn',0),x.get('sourceOut',0))>=0:
            continue
        candidates=[y for y in remaining(0) if y['date']==x['date'] and y['value']==-x['value']
                    and min(y.get('sourceIn',0),y.get('sourceOut',0))>=0]
        posted=[y for y in remaining(1) if y['date']==x['date'] and abs(y['value'])==abs(x['value'])]
        pair('冲账待核',[x]+candidates,posted)

    # 账本一笔可含整月多笔小明细。逐项核对金额和重复次数，不按总额猜测归属。
    for entry in entries:
        parts=entry.get('parts',[])
        if len(parts)<2 or entry['id'] in used[1] or sum(parts)!=entry['value']:
            continue
        need=Counter(parts)
        possible=[x for x in remaining(0) if x['value'] in need]
        same_day=[x for x in possible if x['date']==entry['date']]
        pool=same_day if not need-Counter(x['value'] for x in same_day) else possible
        if need-Counter(x['value'] for x in pool):
            continue
        hits=[]
        for x in pool:
            if need[x['value']]:
                hits.append(x)
                need[x['value']]-=1
        pair('明细待核',hits,[entry])
    bank,book=keyed(remaining(0)),keyed(remaining(1))
    for k in bank:
        if len(bank[k])>1 or len(book[k])>1:
            pair('疑似重复',bank[k],book[k])
        elif book[k]:
            x,y=bank[k][0],book[k][0]
            diff=x['party'] and y['party'] and x['party']!=y['party']
            pair('对方待核' if diff else '已匹配',[x],[y])
    def near(x,y):
        return abs((date.fromisoformat(x['date'])-date.fromisoformat(y['date'])).days)<=3
    for side in (0,1):
        singles,others = remaining(side),remaining(1-side)
        for x in singles:
            possible=[y for y in others if y['id'] not in used[1-side] and near(x,y)
                      and y['value']*x['value']>0 and abs(y['value'])<abs(x['value'])]
            if not 2<=len(possible)<=32:
                continue
            hits=[list(c) for k in (2,3) for c in combinations(possible,k)
                  if sum(y['value'] for y in c)==x['value']]
            if len(hits)==1:
                a,b=([x],hits[0]) if not side else (hits[0],[x])
                pair('组合待核',a,b)
    for x in remaining(0):
        same=[y for y in remaining(1) if y['value']==x['value'] and near(x,y)]
        if same:
            pair('跨日待核' if len(same)==1 else '疑似重复',[x],same)
        else:
            diff=[y for y in remaining(1) if y['date']==x['date'] and x['party'] and x['party']==y['party']]
            if len(diff)==1:
                pair('金额差异',[x],diff)
            else:
                pair('仅银行',[x],[])
    for y in remaining(1):
        pair('仅账本',[],[y])
    return groups


def ledger(db,account,month):
    start,end=period(month)
    rows=[dict(x) for x in db.execute("""select id,date,party,description,debit,credit,transfer_id,
             transfer_peer,group_link,check_no,project, note,
             exists(select 1 from attachments where entry_id=e.id) as proof
             from entries e where account_id=? and pending=0 and date<=? order by date,id""",
             (account['id'],end))]
    for x in rows:
        x['value']=cents(x['debit'])-cents(x['credit'])
    opening=cents(account['opening'])+sum(x['value'] for x in rows if x['date']<start)
    closing=cents(account['opening'])+sum(x['value'] for x in rows)
    curr=[x for x in rows if x['date']>=start]
    by_id={x['id']:x for x in curr}
    for eid,amount in db.execute("""select i.entry_id,i.amount from entry_items i
            join entries e on e.id=i.entry_id where e.account_id=? and e.pending=0
            and substr(e.date,1,7)=? order by i.entry_id,i.seq""",(account['id'],month)):
        entry=by_id.get(eid)
        if not entry:
            continue
        entry.setdefault('parts',[]).append(abs(cents(amount))*(1 if entry['value']>0 else -1))
    return dict(opening=opening,closing=closing,income=sum(cents(x['debit']) for x in curr),
                expense=sum(cents(x['credit']) for x in curr),rows=curr)


def signature(book):
    return hashlib.sha256(json.dumps(book,sort_keys=True).encode()).hexdigest()


def check_snapshot(db, data, prepared):
    aid, month = int(data['account']), data['month']
    account = db.execute('select * from accounts where id=?',(aid,)).fetchone()
    if not account or any(f['account_id']!=aid or f['date'][:7]!=month or f['pending'] for f,_ in prepared):
        raise ValueError('补录必须属于所选账户和月份')
    if signature(ledger(db,account,month))!=data.get('stamp'):
        raise ValueError('该月账本已变更，请重新对账后确认')


def reconcile(db,account,month,rows,errors):
    period(month)
    current=[x for x in rows if x['date'].startswith(month+'-')]
    if not current:
        if rows and rows[0].get('source'):
            raise ValueError('PDF 中没有所选月份的交易，请切换到 '+ '、'.join(sorted({x['date'][:7] for x in rows})))
        raise ValueError('所选月没有可用记录。'+ '；'.join(errors[:5]))
    obj=ledger(db,account,month)
    obj['stamp']=signature(obj)
    book=obj.pop('rows')
    groups=match(current,book)
    banknet=sum(x['value'] for x in current)
    obj.update(groups=groups, errors=errors, skipped=len(rows)-len(current),
               banknet=banknet, booknet=obj['income']-obj['expense'],
               counts=dict(Counter(x['kind'] for x in groups)))
    return obj
