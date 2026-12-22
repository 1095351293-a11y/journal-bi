"""定期存款。deposits 只保留当前期，旧期与收息凭据单独保存。"""
import hashlib
import json
import sqlite3
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

SCHEMA = """
CREATE TABLE IF NOT EXISTS deposit_terms(
 deposit_id INTEGER NOT NULL, term_no INTEGER NOT NULL,
 account_id INTEGER, account_name TEXT, entry_id INTEGER UNIQUE,
 posted_cents INTEGER, posted_at TEXT, issue TEXT DEFAULT '',
 snapshot TEXT, renewed_at TEXT,
 PRIMARY KEY(deposit_id,term_no));
CREATE UNIQUE INDEX IF NOT EXISTS ix_dep_current ON deposit_terms(deposit_id) WHERE snapshot IS NULL;
CREATE TRIGGER IF NOT EXISTS dep_clean AFTER DELETE ON deposits
BEGIN DELETE FROM deposit_terms WHERE deposit_id=OLD.id; END;
"""
FIELDS = ('bank','order_no','currency','principal','period','rate','start_date','end_date','note')
CURRENT = """SELECT d.*,coalesce(t.term_no,1) term_no,t.account_id interest_account_id,
 t.account_name,t.entry_id,t.posted_cents,t.posted_at,t.issue
 FROM deposits d LEFT JOIN deposit_terms t ON t.deposit_id=d.id AND t.snapshot IS NULL"""
DUE = """SELECT d.id FROM deposits d JOIN deposit_terms t ON t.deposit_id=d.id
 WHERE t.snapshot IS NULL AND t.account_id IS NOT NULL AND t.entry_id IS NULL
 AND d.end_date<>'' AND d.end_date<=?"""


def now():
    return datetime.now().isoformat(timespec='seconds',sep=' ')


def number(value, name):
    try:
        v = Decimal(str(value))
    except InvalidOperation:
        raise ValueError(name+'无效')
    if not v.is_finite() or v<0 or v>=10**14:
        raise ValueError(name+'超出范围')
    return v


def day(value):
    try:
        d = date.fromisoformat(value)
        if d.isoformat()==value:
            return d
    except (ValueError,TypeError):
        pass
    raise ValueError('请填写有效的开始日期和到期日')


def interest(d):
    days = (day(d['end_date'])-day(d['start_date'])).days
    if days<=0:
        raise ValueError('到期日必须晚于开始日期')
    p, r = number(d['principal'],'本金'), number(d['rate'],'年利率')
    if not p or p!=p.quantize(Decimal('0.01')):
        raise ValueError('本金须大于 0，最多两位小数')
    if r>1:
        raise ValueError('年利率请用小数，例如 2.4% 填 0.024')
    cents = int((p*r*days*100/365).quantize(Decimal('1'),rounding=ROUND_HALF_UP))
    if cents>2**53-1:
        raise ValueError('利息金额超出范围，请核对本金、年利率及期限')
    return cents


def account(db,d,aid):
    if not str(aid).isdigit() or not 0<int(aid)<2**63:
        raise ValueError('请指定收息账户')
    a = db.execute("SELECT * FROM accounts WHERE id=? AND company_id=? AND currency=? AND kind='bank'",
                   (int(aid),d['company_id'],d['currency'])).fetchone()
    if not a:
        raise ValueError('收息账户必须是同公司、同币种的银行账户，请重新选择')
    return a


def current(db,did):
    row = db.execute(CURRENT+' WHERE d.id=?',(did,)).fetchone()
    if not row:
        raise ValueError('存单已不存在，请刷新')
    return dict(row)


def version(d):
    fields = FIELDS+('id','company_id','term_no','interest_account_id','entry_id')
    return hashlib.sha256(json.dumps([d[k] for k in fields]).encode()).hexdigest()[:24]


def describe(db,d):
    d['version'] = version(d)
    d['matured'] = bool(d['end_date'] and d['end_date']<=date.today().isoformat())
    try:
        d['interest'] = interest(d)/100
    except ValueError:
        d['interest'] = None
    d['status'] = '未启用'
    if d['entry_id']:
        e = db.execute('SELECT * FROM entries WHERE id=?',(d['entry_id'],)).fetchone()
        d['status'] = '已入账'
        if not e:
            d['status'] = '原流水已删除'
        else:
            d['entry'] = {k:e[k] for k in ('id','account_id','date','debit','credit','pending')}
            if (e['date']!=d['end_date'] or e['account_id']!=d['interest_account_id']
                    or e['pending'] or e['credit'] or e['debit']!=d['posted_cents']/100):
                d['status'] = '原流水已调整'
    elif d.get('renewed_at'):
        d['status'] = '已另行处理'
    elif d['interest_account_id']:
        d['status'] = '到期自动入账'
        try:
            d['account_name'] = account(db,d,d['interest_account_id'])['name']
        except ValueError as exc:
            d['issue'] = str(exc)
        if d['issue']:
            d['status'] = '待核对'
    return d


def history(db,did):
    result = [describe(db,current(db,did))]
    for r in db.execute('SELECT * FROM deposit_terms WHERE deposit_id=? AND snapshot IS NOT NULL ORDER BY term_no DESC',(did,)):
        old = json.loads(r['snapshot'])
        old['renewed_at'] = r['renewed_at']
        result.append(describe(db,old))
    return result


def post(db,d):
    """调用方持有写事务。流水和期次标记一起提交，删除或调整流水不会触发补记。"""
    if d['entry_id'] or not d['interest_account_id'] or d['end_date']>date.today().isoformat():
        return
    a = account(db,d,d['interest_account_id'])
    cents = interest(d)
    if cents<=0:
        raise ValueError('利息不足一分，无法自动入账')
    # 同账同日同额的非系统收入，或附近几天同定单号的利息，需先排除手工重记。
    hit = db.execute("""SELECT e.id FROM entries e WHERE e.account_id=? AND e.debit>0
        AND e.date BETWEEN date(?,'-3 days') AND date(?,'+3 days')
        AND NOT EXISTS(SELECT 1 FROM deposit_terms t WHERE t.entry_id=e.id)
        AND ((abs(e.debit-?)<0.005 AND (e.date=? OR e.description LIKE '%息%'))
          OR (?<>'' AND (e.check_no=? OR instr(e.description,?)>0) AND e.description LIKE '%息%')) LIMIT 1""",
        (a['id'],d['end_date'],d['end_date'],cents/100,d['end_date'],d['order_no'],d['order_no'],d['order_no'])).fetchone()
    if hit:
        raise ValueError(f"疑似已记账，请核对流水 #{hit['id']}，本期未自动入账")
    stamp = now()
    title = ('定期存款到期利息 · '+(d['bank'] or '存单')+' '+(d['order_no'] or '')).strip()
    # note 会触发待办提醒，收息来源留在摘要与存单历史中。
    title += f"（存单 #{d['id']} 第 {d['term_no']} 期）"
    eid = db.execute("""INSERT INTO entries(account_id,date,description,debit,credit,pending,created_at)
                        VALUES(?,?,?,?,0,0,?)""",(a['id'],d['end_date'],title,cents/100,stamp)).lastrowid
    changed = db.execute("""UPDATE deposit_terms SET entry_id=?,posted_cents=?,posted_at=?,account_name=?,issue=''
        WHERE deposit_id=? AND term_no=? AND entry_id IS NULL AND snapshot IS NULL""",
        (eid,cents,stamp,a['name'],d['id'],d['term_no']))
    if not changed.rowcount:
        raise ValueError('本期已处理，请刷新重试')


def settle_due(db):
    today = date.today().isoformat()
    if not db.execute(DUE,(today,)).fetchone():
        return
    with db:
        db.execute('BEGIN IMMEDIATE')
        for row in db.execute(DUE,(today,)).fetchall():
            d = current(db,row['id'])
            db.execute('SAVEPOINT dep_post')
            try:
                post(db,d)
            except (ValueError,sqlite3.IntegrityError) as exc:
                db.execute('ROLLBACK TO dep_post')
                db.execute('UPDATE deposit_terms SET issue=? WHERE deposit_id=? AND term_no=?',
                           (str(exc),d['id'],d['term_no']))
            finally:
                db.execute('RELEASE dep_post')


def save(db,data,did=None,renew=False):
    """在 BEGIN IMMEDIATE 内校验旧版本，结清、归档及新一期保存不可拆分。"""
    old = current(db,did) if did else None
    if old and (renew or data.get('version') or old['term_no']>1 or old['interest_account_id']):
        if data.get('version')!=version(old):
            raise ValueError('存单已变更，请刷新后重新核对')
    cid = old['company_id'] if old else data.get('company_id')
    if not str(cid).isdigit() or not 0<int(cid)<2**63 or not db.execute('SELECT 1 FROM companies WHERE id=?',(cid,)).fetchone():
        raise ValueError('请先选择公司')
    d = {k:str(data.get(k) or '').strip() for k in FIELDS}
    d['company_id'] = int(cid)
    d['currency'] = d['currency'].upper() or 'HKD'
    for k,label in [('principal','本金'),('rate','年利率')]:
        value = number(data.get(k) or 0,label)
        d[k] = float(value)
        if Decimal(str(d[k]))!=value:
            raise ValueError(label+'精度超出范围')
    aid = data.get('interest_account_id',old and old['interest_account_id'])
    if d['start_date']:
        day(d['start_date'])
    if d['end_date']:
        day(d['end_date'])
    if aid or renew or (d['start_date'] and d['end_date']):
        cents = interest(d)
        if aid and cents<=0:
            raise ValueError('启用自动入账需要有效的本金、利率和至少一分的利息')
    a = account(db,d,aid) if aid else None
    term = old['term_no'] if old else 1
    if renew:
        if day(old['end_date'])>date.today():
            raise ValueError('尚未到期，暂不能续期')
        if d['currency']!=old['currency'] or d['start_date']<old['end_date']:
            raise ValueError('续期币种必须一致，起息日不能早于原到期日')
        if not old['entry_id']:
            if data.get('previous_handled') is True:
                old.update(interest_account_id=None,account_name=None,issue='')
            else:
                prev = account(db,old,data.get('previous_account_id') or old['interest_account_id'])
                configure(db,did,term,prev)
                post(db,current(db,did))
                old = current(db,did)
        db.execute("""INSERT INTO deposit_terms(deposit_id,term_no,snapshot,renewed_at)
            VALUES(?,?,?,?) ON CONFLICT(deposit_id,term_no) DO UPDATE SET
            snapshot=excluded.snapshot,renewed_at=excluded.renewed_at,issue=''""",
            (did,term,json.dumps(old,ensure_ascii=False),now()))
        term += 1
    elif old and old['entry_id']:
        raise ValueError('本期利息已入账，请通过续期建立下一期')
    elif term>1:
        previous = db.execute('SELECT snapshot FROM deposit_terms WHERE deposit_id=? AND term_no=?',
                              (did,term-1)).fetchone()
        if not previous or d['currency']!=old['currency'] or d['start_date']<json.loads(previous[0])['end_date']:
            raise ValueError('续期币种必须一致，起息日不能早于上期到期日')
        interest(d)
    values = [d[k] for k in FIELDS]
    if old:
        db.execute('UPDATE deposits SET '+','.join(k+'=?' for k in FIELDS)+' WHERE id=?',values+[did])
    else:
        did = db.execute('INSERT INTO deposits(company_id,'+','.join(FIELDS)+') VALUES(?,?,?,?,?,?,?,?,?,?)',
                         [int(cid)]+values).lastrowid
    configure(db,did,term,a)
    post(db,current(db,did))
    return describe(db,current(db,did))


def configure(db,did,term,a):
    db.execute("""INSERT INTO deposit_terms(deposit_id,term_no,account_id,account_name) VALUES(?,?,?,?)
        ON CONFLICT(deposit_id,term_no) DO UPDATE SET account_id=excluded.account_id,
        account_name=excluded.account_name,issue=''""",(did,term,a and a['id'],a and a['name']))
