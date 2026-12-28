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


def _boc_label(value):
    # HISXLS 中的中文字段后带有方括号包围的英文译名。
    return re.sub(r'\s+', '', re.split(r'[\[［【]', str(value or ''), 1)[0]).rstrip('：:')


def _boc_header(table):
    required = {'交易类型', '业务类型', '交易日期', '交易货币', '交易金额', '交易后余额'}
    for pos, row in enumerate(table[:30]):
        labels = [_boc_label(v) for v in row]
        if required.issubset(labels) and ('交易流水号' in labels or '起息日期' in labels):
            if any(labels.count(k) > 1 for k in required):
                raise ValueError('中银流水的关键列重复，请核对表头')
            return pos, {name: i for i, name in enumerate(labels) if name}


def _read_boc(table, header, account, sign, detect):
    pos, fields = header
    summary = {_boc_label(r[0]): r[1] for r in table[:pos] if len(r) >= 2}

    def text(v):
        if isinstance(v, float) and v.is_integer():
            return str(int(v))
        return '' if v is None else str(v).strip()

    # 只有查询账号可标识本方。付款方、收款方可能是对手，也可能已脱敏。
    number = re.sub(r'[\s-]', '', text(summary.get('查询账号')))
    if not re.fullmatch(r'[0-9]{8,}', number):
        number = ''
    if sign in ('in', 'out'):
        raise ValueError('中银流水按金额正负号区分收支，请选择「自动识别收支」或「正收负支」')

    rows = []
    for n, row in enumerate(table[pos+1:], pos+2):
        if not any(text(v) for v in row):
            continue

        def get(label):
            i = fields.get(label, len(row))
            return text(row[i]) if i < len(row) else ''

        currency = get('交易货币').upper()
        currency = {'人民币': 'CNY', 'RMB': 'CNY', '港币': 'HKD', '澳门币': 'MOP', '美元': 'USD'}.get(currency, currency)
        if not rows:
            if number and detect:
                account = detect(number, currency)
            target = re.sub(r'\D', '', account['account_no'] or '')
            if number and target and number != target:
                raise ValueError('中银查询账号与所选账户不符，请切换账户')
        if not currency or currency != account['currency']:
            raise ValueError(f'中银流水第 {n} 行交易货币缺失或与所选账户币种不符，请核对账户')
        try:
            day = _parse_date(get('交易日期'))
            if not day:
                raise ValueError('交易日期无法识别')
            value = cents(get('交易金额'))
            if not value:
                raise ValueError('交易金额为零')
            balance = cents(get('交易后余额')) if get('交易后余额') else None
        except ValueError as exc:
            raise ValueError(f'中银流水第 {n} 行 · {exc}') from exc
        party = get('付款人名称' if value > 0 else '收款人名称')
        # 附言可能含税号、户名等，不自动拼入摘要。
        desc = list(dict.fromkeys(filter(None, (get('业务类型'), get('用途') or get('摘要')))))
        rows.append(dict(id=n, date=day, value=value, balance=balance, party=party,
                         description=' · '.join(desc) or get('交易类型'),
                         template='boc', accountVerified=bool(number and target)))

    # 按月筛选前先核对全表，防止缺行、错列的流水生成补录卡片。
    income = [r['value'] for r in rows if r['value'] > 0]
    expense = [-r['value'] for r in rows if r['value'] < 0]
    for key, expected in [('总笔数', len(rows)), ('借方发生总笔数', len(expense)),
                          ('贷方发生总笔数', len(income)), ('借方发生总额', sum(expense)),
                          ('贷方发生总额', sum(income))]:
        raw = text(summary.get(key))
        if raw and cents(raw) != (expected * 100 if key.endswith('笔数') else expected):
            raise ValueError(f'中银流水{key}与明细不符，请检查是否遗漏或修改了交易')

    _check_balances(rows, '中银')
    return rows, []


def _check_balances(rows, bank):
    def consistent(seq):
        return all(a['balance'] is None or b['balance'] is None or
                   a['balance'] + b['value'] == b['balance'] for a, b in zip(seq, seq[1:]))
    if not consistent(rows) and not consistent(rows[::-1]):
        raise ValueError(bank+'流水逐笔余额与交易金额不衔接，请检查明细和排序')


def _cib_header(table):
    # 兴业企业网银借贷分列。不能用“对方账号”代替脱敏的本方账号。
    required = {'记账日期', '币种', '借方金额(支出)', '贷方金额(收入)', '账户余额', '摘要'}
    for pos, row in enumerate(table[:30]):
        labels = [re.sub(r'\s+', '', str(v or '')).replace('（','(').replace('）',')') for v in row]
        if not required.issubset(labels):
            continue
        if '唯一流水编号' not in labels and not {'银行流水号','现/转'}.issubset(labels):
            continue
        if any(labels.count(k)>1 for k in required | {'账号','对方户名','用途'}):
            raise ValueError('兴业银行流水的关键列重复，请核对表头')
        return pos, {name:i for i,name in enumerate(labels) if name}


def _read_cib(table, header, account, detect):
    pos, fields = header
    rows, numbers, currencies = [], set(), set()
    for n, row in enumerate(table[pos+1:],pos+2):
        def cell(label):
            i = fields.get(label,len(row))
            return row[i] if i<len(row) and row[i] is not None else ''

        def text(label):
            return str(cell(label)).strip()

        if not any(v is not None and str(v).strip() for v in row):
            continue
        try:
            day = _parse_date(cell('记账日期'))
            if not day:
                raise ValueError('记账日期无法识别')
            currency = text('币种').upper()
            if not currency:
                raise ValueError('缺少币种')
            currencies.add({'人民币':'CNY','RMB':'CNY','港币':'HKD','港元':'HKD',
                            '美元':'USD','澳门币':'MOP'}.get(currency,currency))
            number = re.sub(r'[\s-]','',text('账号'))
            # Excel 数值型长账号可能已被截断，不据此切换账户。
            if isinstance(cell('账号'),str) and re.fullmatch(r'[0-9]{8,}',number):
                numbers.add(number)
            elif number.isdigit() and 8<=len(number)<=15:
                numbers.add(number)
            else:
                number = ''
            inc,exp = (cents(v) if v not in ('','-','—','--') else 0
                       for v in (text('贷方金额(收入)'), text('借方金额(支出)')))
            if bool(inc)==bool(exp):
                raise ValueError('借方支出、贷方收入应只有一列有非零金额')
            balance = cents(cell('账户余额'))
        except ValueError as exc:
            raise ValueError(f'兴业银行第 {n} 行 · {exc}') from exc
        desc, purpose = text('摘要'), text('用途')
        if purpose and purpose not in desc and not re.fullmatch(r'[\d\s-]+',purpose):
            desc = ' · '.join(filter(None,(desc,purpose)))
        if inc<0 or exp<0:
            desc = ('收入冲账' if inc<0 else '支出冲账')+' · '+desc
        rows.append(dict(id=n,date=day[:10],value=inc-exp,balance=balance,party=text('对方户名'),
                         description=desc,sourceIn=inc,sourceOut=exp,template='cib',
                         accountVerified=bool(number)))
    if not rows:
        raise ValueError('兴业银行表内没有交易明细')
    if len(numbers)>1 or len(currencies)>1:
        raise ValueError('兴业银行流水包含多个本方账号或币种，请分开对账')
    number = next(iter(numbers),'')
    currency = currencies.pop()
    if detect and number:
        account = detect(number,currency)
    target = re.sub(r'\D','',account['account_no'] or '')
    if number and target and number!=target:
        raise ValueError('兴业银行本方账号与所选账户不符，请切换账户')
    if currency!=account['currency']:
        raise ValueError('兴业银行流水币种与所选账户不符，请切换账户')
    if not target or not all(r['accountVerified'] for r in rows):
        for r in rows:
            r['accountVerified'] = False
    _check_balances(rows,'兴业银行')
    return rows, []


def _cgb_header(table):
    # 广发网银流水：前几行是「标签：值」汇总块（合并单元格），表头单行、15 列。
    # 只有账户户名/账号，没有本方账号明细列，故本方账号始终视为未核实。
    required = {'交易时间', '收入', '支出', '余额', '币种', '摘要'}
    for pos, row in enumerate(table[:30]):
        labels = [re.sub(r'\s+', '', str(v or '')) for v in row]
        if not required.issubset(labels):
            continue
        if '流水号' not in labels or '对方户名' not in labels:
            continue
        if any(labels.count(k) > 1 for k in required | {'流水号', '对方账号', '备注', '附言'}):
            raise ValueError('广发银行流水的关键列重复，请核对表头')
        return pos, {name: i for i, name in enumerate(labels) if name}


def _cgb_pairs(table, pos):
    # 汇总块：「标签：」在 A 列，数值在右侧第一个非空格（合并单元格把中间格留空）。
    pairs = {}
    for r in table[:pos]:
        cells = [str(v).strip() if v is not None else '' for v in r]
        if not cells or not cells[0].rstrip().endswith(('：', ':')):
            continue
        label = re.sub(r'[\s：:]+', '', cells[0])
        value = next((v for v in cells[1:] if v), '')
        if label:
            pairs[label] = value
    return pairs


def _read_cgb(table, header, account, detect):
    pos, fields = header
    rows = []
    for n, row in enumerate(table[pos+1:], pos+2):
        r = [str(v).strip() if v is not None else '' for v in row]
        if not any(r):
            continue
        table_i = {name: (r[i] if i < len(r) else '') for name, i in fields.items()}

        def amount(label):
            v = table_i.get(label, '')
            # 未使用的一侧银行写成字符串 `-`（或全角/破折号），视作空。
            return 0 if v in ('', '-', '—', '–', '--') else cents(v)

        try:
            raw_day = table_i.get('交易时间', '')
            day = _parse_date(raw_day)
            if not day:
                raise ValueError('交易时间无法识别')
            currency = table_i.get('币种', '').upper()
            if not currency:
                raise ValueError('缺少币种')
            currency = {'人民币': 'CNY', 'RMB': 'CNY', '港币': 'HKD', '港元': 'HKD',
                        '美元': 'USD', '澳门币': 'MOP', '澳門元': 'MOP'}.get(currency, currency)
            if currency != account['currency']:
                raise ValueError('币种与所选账户不符')
            inc, exp = amount('收入'), amount('支出')
            if inc * exp or min(inc, exp) < 0:
                raise ValueError('收入、支出应只有一列有正数金额')
            if not inc and not exp:
                raise ValueError('收入和支出均为空或零')
            balance = cents(table_i.get('余额', '')) if table_i.get('余额', '') else None
        except ValueError as exc:
            raise ValueError(f'广发银行第 {n} 行 · {exc}') from exc
        desc, note, memo = table_i.get('摘要', ''), table_i.get('备注', ''), table_i.get('附言', '')
        # 摘要为主；备注是银行业务补充（如「体检费」），附言与摘要重复时不拼接。
        parts = [desc]
        for extra in (note, memo):
            if extra and not re.fullmatch(r'[\d\s.\-/,]+', extra) and extra not in parts:
                parts.append(extra)
        rows.append(dict(id=n, date=day[:10], value=inc - exp, balance=balance,
                         party=table_i.get('对方户名', ''), description=' · '.join(p for p in parts if p),
                         sourceIn=inc, sourceOut=exp, template='cgb', accountVerified=False))
    if not rows:
        raise ValueError('广发银行表内没有交易明细')
    _check_balances(rows, '广发银行')
    return rows, []


def _is_cgb(table, header):
    # 防止其他银行恰好也有「收入/支出/余额」同名列时被广发规则截走：
    # 需同时带「流水号/交易时间」且原文有广发自有的汇总块（支出总金额 / 收入总金额 / 账户当前余额）。
    pos, fields = header
    if not {'流水号', '交易时间'}.issubset(fields):
        return False
    pairs = _cgb_pairs(table, pos)
    return any(k in pairs for k in ('支出总金额', '收入总金额', '账户当前余额', '支出总笔数'))


def read_bank(path, account, month, sign='auto', detect=None):
    if path.suffix.lower()=='.pdf':
        from desk_pdf import read_pdf
        period(month)
        return read_pdf(path,account,month,sign,detect)
    table = _read_table(str(path),path.suffix[1:])
    if not table:
        raise ValueError('文件为空')
    boc = _boc_header(table)
    if boc:
        return _read_boc(table, boc, account, sign, detect)
    cib = _cib_header(table)
    if cib:
        return _read_cib(table, cib, account, detect)
    cgb = _cgb_header(table)
    if cgb and _is_cgb(table, cgb):
        if sign != 'auto':
            raise ValueError('广发银行流水按收入、支出分列，只能选择「自动识别收支」')
        return _read_cgb(table, cgb, account, detect)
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
    from desk_recon import _get
    saved = _get(db,account,month)
    if (saved and saved['version']!=data.get('version')) or (not saved and data.get('version')):
        raise ValueError('银行流水或核对结果已变更，请刷新后再补录')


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
