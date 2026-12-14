# -*- coding: utf-8 -*-
"""汇款人 / 收款人档案库（往来单位）。

为什么要有这个：汇款单票面上「匯款人 / 匯款人地址 / 收款人 / 收款账号 / 收款銀行 /
銀行地址 / SWIFT」这些栏位，流水里一个字都没有，以前只能每笔手填。现在建成档案，
记账时下拉点一下就整组带出来；档案挂在流水上（entries.remitter_id / beneficiary_id），
所以以后重打同一笔，票面用的还是当时的资料，不会被后填的覆盖。

- 表：payees（kind = remitter 汇款人 / beneficiary 收款人）
- 汇款人按公司记（company_id），收款人默认集团通用（company_id=0），两者都允许按公司细分
- 路由：/api/payees  （GET 列表/搜索、POST 新建或按名字覆盖、PUT 改、DELETE 删）
- 纯函数：slots_for(fields) / values_from(fields, remitter, beneficiary)
  供 print_tpl.py 的 /api/print/payee-fill 与 tpl-fields 使用（那边是懒导入，避免循环）
"""
import os
import re
import sqlite3
import threading
from datetime import datetime

from flask import Blueprint, request, jsonify

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get('JOURNAL_DATA_DIR') or os.path.join(BASE_DIR, 'data')
DB_PATH = os.path.join(DATA_DIR, 'journal.db')

bp = Blueprint('payee', __name__)
_lock = threading.Lock()

SCHEMA = '''
CREATE TABLE IF NOT EXISTS payees(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT NOT NULL,                       -- remitter 汇款人 / beneficiary 收款人
  company_id INTEGER NOT NULL DEFAULT 0,    -- 0 = 集团通用
  name TEXT NOT NULL,
  address1 TEXT DEFAULT '', address2 TEXT DEFAULT '',
  account TEXT DEFAULT '', tel TEXT DEFAULT '',
  bank TEXT DEFAULT '', bank_address1 TEXT DEFAULT '', bank_address2 TEXT DEFAULT '',
  swift TEXT DEFAULT '',
  city TEXT DEFAULT '', country TEXT DEFAULT '', bank_country TEXT DEFAULT '',
  note TEXT DEFAULT '',
  created_at TEXT, updated_at TEXT);
CREATE INDEX IF NOT EXISTS ix_payees_kind ON payees(kind, name);
'''

KINDS = ('remitter', 'beneficiary')
COLS = ('name', 'address1', 'address2', 'account', 'tel', 'bank', 'bank_address1',
        'bank_address2', 'swift', 'city', 'country', 'bank_country', 'note')

# 票面上这些栏位不属于任何一方档案（手续费走哪个账户是每笔单独定的），继续按公司存
PROFILE_ONLY = re.compile(r'手續費|手续费|服務費|服务费|匯款費用|汇款费用')

# 顺序即优先级：先判「地址②」再判「地址」，先判「銀行地址」再判「銀行」。
# 匹配对象是模板里的字段名（繁体/简体混着，只能按关键词）。
REMITTER_RULES = [
    ('address2', r'(匯|汇)款人地址\s*[②2]'),
    ('address1', r'(匯|汇)款人地址'),
    ('tel',      r'(匯|汇)款人(電話|电话)|電話|电话|\btel\b'),
    ('account',  r'(請|请)扣除(賬|账)(戶|户)|付款(賬|账)号|扣款(賬|账)号|(匯|汇)款人(賬|账)(號|号)'),
    ('name',     r'^\s*\d*\s*(匯|汇)款人\s*$'),
]
BENEFICIARY_RULES = [
    ('account',       r'收款人?\s*(賬|账)(號|号)|收款(賬|账)(號|号)'),
    ('address2',      r'收款人\s*地址\s*[②2]'),
    ('address1',      r'收款人\s*地址'),
    ('bank_address2', r'(收款)?(銀行|银行)地址\s*[②2]'),
    ('bank_address1', r'(收款)?(銀行|银行)地址'),
    ('bank_country',  r'^\s*(收款)?(銀行|银行)?(所屬|所属)?(國家|国家)\s*$'),
    ('bank',          r'^\s*\d*\s*收款(銀行|银行)\s*$|^\s*(銀行|银行)名(稱|称)\s*$'),
    ('swift',         r'swift'),
    ('city',          r'收款人城市|城市|\bcity\b'),
    ('country',       r'收款人(所屬|所属)?(國家|国家|地區|地区)'),
    ('name',          r'^\s*\d*\s*收款人(姓名|名(稱|称))?\s*$'),
]


def ensure_schema():
    con = sqlite3.connect(DB_PATH)
    con.executescript(SCHEMA)
    con.commit()
    con.close()


def _now():
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _con():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con


def _row(r):
    if r is None:
        return None
    d = {k: r[k] for k in r.keys()}
    d['id'] = int(d['id'])
    d['company_id'] = int(d.get('company_id') or 0)
    return d


def get_payee(pid, kind=None):
    """按 id 取一条档案；没有就回 None。传了 kind 就必须是那一方的，
    免得前端把汇款人 id 当收款人 id 用（两边 id 是同一张表里混着发的）。"""
    try:
        pid = int(pid or 0)
    except (TypeError, ValueError):
        return None
    if pid <= 0:
        return None
    con = _con()
    try:
        if kind in KINDS:
            return _row(con.execute('SELECT * FROM payees WHERE id=? AND kind=?',
                                    (pid, kind)).fetchone())
        return _row(con.execute('SELECT * FROM payees WHERE id=?', (pid,)).fetchone())
    finally:
        con.close()


# ------------------------------------------------------------------ 字段归位

def slot_of(field):
    """这个模板栏位属于哪一方档案的哪个槽位。

    返回 (kind, slot)：
      ('remitter', 'name'/'address1'/'address2'/'tel'/'account')
      ('beneficiary', 'name'/'account'/'address1'/'address2'/'bank'/'bank_address1'/
                      'bank_address2'/'swift'/'city'/'country'/'bank_country')
      ('', '')  → 不属于档案（手续费扣款账户这类，按公司存）
    """
    nm = str((field or {}).get('name') or '')
    if not nm or PROFILE_ONLY.search(nm):
        return '', ''
    for kind, rules in (('remitter', REMITTER_RULES), ('beneficiary', BENEFICIARY_RULES)):
        for slot, pat in rules:
            if re.search(pat, nm, re.I):
                return kind, slot
    return '', ''


def slots_for(fields):
    """给一批模板字段标上 (kind, slot, store)。store: 'payee' 归档案 / 'profile' 按公司存。"""
    out = []
    for f in fields or []:
        kind, slot = slot_of(f)
        out.append({'id': f.get('id'), 'name': f.get('name'),
                    'kind': kind, 'slot': slot,
                    'store': 'payee' if kind else 'profile'})
    return out


def values_from(fields, remitter, beneficiary):
    """把档案翻成 {模板字段 id: 值}。同名字段（客户联/银行联）会各自拿到一份。"""
    vals = {}
    for f in fields or []:
        kind, slot = slot_of(f)
        if not kind:
            continue
        src = remitter if kind == 'remitter' else beneficiary
        if not src:
            continue
        v = str(src.get(slot) or '').strip()
        if v:
            vals[f['id']] = v
    return vals


def payee_payload(data, kind=None):
    """从请求体里挑出档案字段，顺手做基本清洗。"""
    d = {}
    k = str(data.get('kind') or kind or '').strip()
    d['kind'] = k if k in KINDS else ''
    try:
        d['company_id'] = int(data.get('company_id') or 0)
    except (TypeError, ValueError):
        d['company_id'] = 0
    for c in COLS:
        d[c] = str(data.get(c) or '').strip()
    return d


# ------------------------------------------------------------------ 路由

@bp.get('/api/payees')
def list_payees():
    """列表/搜索。company_id 传了就带上集团通用（0）那批。"""
    kind = str(request.args.get('kind') or '').strip()
    q = str(request.args.get('q') or '').strip()
    try:
        cid = int(request.args.get('company_id') or 0)
    except (TypeError, ValueError):
        cid = 0
    sql = ("SELECT p.*, "
           "CASE WHEN p.kind='remitter' "
           "THEN (SELECT COUNT(*) FROM entries e WHERE e.remitter_id=p.id) "
           "ELSE (SELECT COUNT(*) FROM entries e WHERE e.beneficiary_id=p.id) "
           "END usage_count FROM payees p WHERE 1=1")
    args = []
    if kind in KINDS:
        sql += ' AND kind=?'
        args.append(kind)
    if cid:
        sql += ' AND company_id IN (0, ?)'
        args.append(cid)
    if q:
        sql += ' AND (name LIKE ? OR account LIKE ? OR bank LIKE ? OR address1 LIKE ?)'
        args += ['%%%s%%' % q] * 4
    sql += ' ORDER BY (company_id<>0), name COLLATE NOCASE, id'
    con = _con()
    try:
        rows = con.execute(sql, args).fetchall()
    finally:
        con.close()
    return jsonify({'ok': True, 'items': [_row(r) for r in rows]})


@bp.post('/api/payees')
def save_payee():
    """新建；同 kind+company_id+name 已存在就整份覆盖（等于「更新档案」）。"""
    data = request.get_json(force=True, silent=True) or {}
    d = payee_payload(data)
    if not d['kind']:
        return jsonify({'ok': False, 'error': 'kind 必须是 remitter 或 beneficiary'}), 400
    if not d['name']:
        return jsonify({'ok': False, 'error': '名称不能为空'}), 400
    now = _now()
    with _lock:
        con = _con()
        try:
            old = con.execute(
                'SELECT id FROM payees WHERE kind=? AND company_id=? AND name=?',
                (d['kind'], d['company_id'], d['name'])).fetchone()
            if old:
                con.execute(
                    'UPDATE payees SET address1=?,address2=?,account=?,tel=?,bank=?,'
                    'bank_address1=?,bank_address2=?,swift=?,city=?,country=?,bank_country=?,note=?,'
                    'updated_at=? WHERE id=?',
                    (d['address1'], d['address2'], d['account'], d['tel'], d['bank'],
                     d['bank_address1'], d['bank_address2'], d['swift'], d['city'], d['country'],
                     d['bank_country'], d['note'], now, old['id']))
                pid = old['id']
            else:
                cur = con.execute(
                    'INSERT INTO payees(kind,company_id,name,address1,address2,account,tel,'
                    'bank,bank_address1,bank_address2,swift,city,country,bank_country,note,'
                    'created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (d['kind'], d['company_id'], d['name'], d['address1'], d['address2'],
                     d['account'], d['tel'], d['bank'], d['bank_address1'], d['bank_address2'],
                     d['swift'], d['city'], d['country'], d['bank_country'], d['note'], now, now))
                pid = cur.lastrowid
            con.commit()
            row = con.execute('SELECT * FROM payees WHERE id=?', (pid,)).fetchone()
        finally:
            con.close()
    return jsonify({'ok': True, 'item': _row(row), 'updated': bool(old)})


@bp.put('/api/payees/<int:pid>')
def upd_payee(pid):
    data = request.get_json(force=True, silent=True) or {}
    con = _con()
    try:
        row = con.execute('SELECT * FROM payees WHERE id=?', (pid,)).fetchone()
        if not row:
            return jsonify({'ok': False, 'error': '档案不存在'}), 404
        cur = _row(row)
        d = payee_payload(data, kind=cur['kind'])
        d['kind'] = cur['kind']
        d['company_id'] = cur['company_id']
        for c in COLS:
            if c in data:
                cur[c] = d[c]
        # 归属公司允许改：档案本来就在公司之间搬来搬去，不让改就只能删了重建
        if 'company_id' in data:
            cur['company_id'] = d['company_id']
        if not cur['name']:
            return jsonify({'ok': False, 'error': '名称不能为空'}), 400
        with _lock:
            con.execute(
                'UPDATE payees SET company_id=?,name=?,address1=?,address2=?,account=?,tel=?,bank=?,'
                'bank_address1=?,bank_address2=?,swift=?,city=?,country=?,bank_country=?,note=?,'
                'updated_at=? WHERE id=?',
                (cur['company_id'], cur['name'], cur['address1'], cur['address2'], cur['account'],
                 cur['tel'], cur['bank'], cur['bank_address1'], cur['bank_address2'], cur['swift'],
                 cur['city'], cur['country'], cur['bank_country'], cur['note'], _now(), pid))
            con.commit()
        row = con.execute('SELECT * FROM payees WHERE id=?', (pid,)).fetchone()
    finally:
        con.close()
    return jsonify({'ok': True, 'item': _row(row)})


@bp.delete('/api/payees/<int:pid>')
def del_payee(pid):
    with _lock:
        con = _con()
        try:
            cur = con.execute('DELETE FROM payees WHERE id=?', (pid,))
            con.execute('UPDATE entries SET remitter_id=0 WHERE remitter_id=?', (pid,))
            con.execute('UPDATE entries SET beneficiary_id=0 WHERE beneficiary_id=?', (pid,))
            con.commit()
            n = cur.rowcount
        finally:
            con.close()
    if not n:
        return jsonify({'ok': False, 'error': '档案不存在'}), 404
    return jsonify({'ok': True})
