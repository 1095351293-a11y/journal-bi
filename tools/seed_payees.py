# -*- coding: utf-8 -*-
"""把「已知的」汇款人 / 收款人资料建成档案。

数据来源（都是系统里已经存在的真实资料，不用人再敲一遍）：
  1. 票据模板里的记录（data/print/templates/*.json 的 records）—— 之前手填过的票面，
     汇款人/收款人/地址/账号/银行/SWIFT 都在里面
  2. 华人本票的「抬頭人」也算收款人
  3. 加 --with-parties 才把流水里的收款方（entries.party）也建成「只有名字」的档案 ——
     流水里的 party 混着「员工报销 / 员工（工资）/ 个人名」这类非汇款对象，
     默认不灌，免得下拉里一堆用不上的名字

规则：
  - 同一 kind + 名字 只建一条；多个来源合并，先到先得，冲突的打印出来给你看
  - 勾选框的值（✔ ✓ √ ■）不算资料，跳过
  - 汇款人按公司记：名字跟 companies.name 对得上就挂到那家公司，对不上挂「集团通用」
  - 收款人一律挂集团通用（company_id=0）
  - 已存在的档案不覆盖（只补空栏位），要改用界面或 PUT

用法：
  python tools/seed_payees.py --dry-run     # 先看要建什么
  python tools/seed_payees.py               # 真建
  JOURNAL_DATA_DIR=<临时目录> python tools/seed_payees.py   # 在副本上试
"""
import glob
import json
import os
import re
import sqlite3
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import payee  # noqa: E402

TPL_DIR = os.path.join(payee.DATA_DIR, 'print', 'templates')
DRY = '--dry-run' in sys.argv
WITH_PARTIES = '--with-parties' in sys.argv
CHECKS = set('✔✓√■☑☐✓×xX')


def is_junk(v):
    s = str(v or '').strip()
    if not s:
        return True
    if all(ch in CHECKS for ch in s):
        return True
    return len(s) <= 1


def from_templates():
    """返回 {kind: {name: {slot: 值}}}，外加冲突清单。"""
    out = {'remitter': {}, 'beneficiary': {}}
    conflicts = []
    for p in sorted(glob.glob(os.path.join(TPL_DIR, '*.json'))):
        t = json.load(open(p, encoding='utf-8'))
        by_id = {f['id']: f for f in t['fields']}
        for rec in t.get('records') or []:
            for fid, val in (rec.get('values') or {}).items():
                f = by_id.get(fid)
                if not f or is_junk(val):
                    continue
                kind, slot = payee.slot_of(f)
                if not kind or slot == 'name':
                    continue
                nm = ''
                # 名字从同一条记录里找
                for fid2, val2 in (rec.get('values') or {}).items():
                    f2 = by_id.get(fid2)
                    if not f2 or is_junk(val2):
                        continue
                    k2, s2 = payee.slot_of(f2)
                    if k2 == kind and s2 == 'name':
                        nm = str(val2).strip()
                        break
                if not nm:
                    continue
                v = str(val).strip()
                cur = out[kind].setdefault(nm, {})
                if cur.get(slot) and cur[slot] != v:
                    conflicts.append((t['name'], rec.get('name'), kind, nm, slot, cur[slot], v))
                    continue
                cur.setdefault(slot, v)
    return out, conflicts


def from_entries(con):
    """流水里的收款方名字。"""
    names = {}
    try:
        rows = con.execute("SELECT DISTINCT party FROM entries "
                           "WHERE TRIM(COALESCE(party,''))<>''").fetchall()
    except sqlite3.OperationalError:
        return names
    for (p,) in rows:
        p = str(p).strip()
        if p and not is_junk(p):
            names[p] = True
    return names


def from_extra_fields():
    """本票「抬頭人」这类直接是收款人名字的栏位。"""
    names = {}
    for p in sorted(glob.glob(os.path.join(TPL_DIR, '*.json'))):
        t = json.load(open(p, encoding='utf-8'))
        by_id = {f['id']: f for f in t['fields']}
        for rec in t.get('records') or []:
            for fid, val in (rec.get('values') or {}).items():
                f = by_id.get(fid)
                if not f or is_junk(val):
                    continue
                nm = str(f.get('name') or '')
                if re.search(r'抬頭人|抬头人', nm):
                    names[str(val).strip()] = True
    return names


def main():
    payee.ensure_schema()
    con = sqlite3.connect(payee.DB_PATH)
    con.row_factory = sqlite3.Row
    co_ids = {}
    try:
        for r in con.execute('SELECT id, name FROM companies'):
            co_ids[str(r['name']).strip()] = r['id']
    except sqlite3.OperationalError:
        pass

    tpl, conflicts = from_templates()
    party_names = from_entries(con)
    extra = from_extra_fields()
    con.close()

    # 收款人：模板里没建过的，用本票抬頭人（和可选的流水 party）补「只有名字」的
    for nm in list(extra) + (list(party_names) if WITH_PARTIES else []):
        tpl['beneficiary'].setdefault(nm, {})

    created, filled, skipped = [], [], []
    for kind in ('remitter', 'beneficiary'):
        for nm, slots in sorted(tpl[kind].items()):
            cid = co_ids.get(nm, 0) if kind == 'remitter' else 0
            row = None
            con = sqlite3.connect(payee.DB_PATH)
            con.row_factory = sqlite3.Row
            row = con.execute('SELECT * FROM payees WHERE kind=? AND company_id=? AND name=?',
                              (kind, cid, nm)).fetchone()
            con.close()
            if row:
                empty = [c for c in payee.COLS if c != 'name' and not str(row[c] or '').strip()
                         and slots.get(c)]
                if not empty:
                    skipped.append((kind, nm))
                    continue
                filled.append((kind, nm, empty))
                if not DRY:
                    con = sqlite3.connect(payee.DB_PATH)
                    con.execute('UPDATE payees SET %s, updated_at=? WHERE id=?'
                                % ', '.join('%s=?' % c for c in empty),
                                [slots[c] for c in empty] + [payee._now(), row['id']])
                    con.commit()
                    con.close()
                continue
            created.append((kind, nm, cid, slots))
            if not DRY:
                d = {'kind': kind, 'company_id': cid, 'note': '由模板记录/流水自动建档'}
                for c in payee.COLS:
                    d[c] = slots.get(c, '')
                d['name'] = nm
                _insert(d)

    print('=== 汇款人 %d 条 / 收款人 %d 条 ===' % (
        sum(1 for c in created if c[0] == 'remitter'),
        sum(1 for c in created if c[0] == 'beneficiary')))
    for kind, nm, cid, slots in created:
        tag = '（公司 %d）' % cid if cid else ''
        print('  + [%s] %s%s' % ('汇款人' if kind == 'remitter' else '收款人', nm, tag))
        for k, v in slots.items():
            print('        %-14s = %s' % (k, v))
    if filled:
        print('\n=== 补空栏位 %d 条 ===' % len(filled))
        for kind, nm, cols in filled:
            print('  ~ [%s] %s ← %s' % (kind, nm, '、'.join(cols)))
    if skipped:
        print('\n=== 已存在、跳过 %d 条 ===' % len(skipped))
        for kind, nm in skipped[:20]:
            print('  = [%s] %s' % (kind, nm))
        if len(skipped) > 20:
            print('  …… 另外 %d 条' % (len(skipped) - 20))
    if conflicts:
        print('\n=== 同名同栏位但值不一样（保留先到的）%d 处 ===' % len(conflicts))
        for tname, rname, kind, nm, slot, a, b in conflicts:
            print('  ! %s / %s · [%s] %s · %s\n      先到：%s\n      后到：%s'
                  % (tname, rname, kind, nm, slot, a, b))
    print('\n%s' % ('（dry-run，什么都没写）' if DRY else '已写入 %s' % payee.DB_PATH))
    return 0


def _insert(d):
    con = sqlite3.connect(payee.DB_PATH)
    now = payee._now()
    con.execute(
        'INSERT INTO payees(kind,company_id,name,address1,address2,account,tel,bank,'
        'bank_address1,bank_address2,swift,city,country,bank_country,note,created_at,updated_at) '
        'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
        (d['kind'], d['company_id'], d['name'], d['address1'], d['address2'], d['account'],
         d['tel'], d['bank'], d['bank_address1'], d['bank_address2'], d['swift'], d['city'],
         d['country'], d['bank_country'], d['note'], now, now))
    con.commit()
    con.close()


if __name__ == '__main__':
    sys.exit(main())
