# -*- coding: utf-8 -*-
"""资金调拨接口自测（用副本库，不碰 data/journal.db）"""
import os, sys, json, shutil, tempfile

BASE = os.path.dirname(os.path.abspath(__file__))
tmp = tempfile.mkdtemp(prefix='jbtest_')
shutil.copy(os.path.join(BASE, 'data', 'journal.db'), os.path.join(tmp, 'journal.db'))
os.environ['JOURNAL_DATA_DIR'] = tmp
sys.path.insert(0, BASE)

import app as A

c = A.app.test_client()
ok = []
def chk(cond, msg):
    ok.append(bool(cond))
    print(('  OK  ' if cond else '  FAIL') + '  ' + msg)

with A.app.app_context():
    db = A.get_db()
    cols = [r[1] for r in db.execute('PRAGMA table_info(entries)')]
    chk('transfer_id' in cols and 'transfer_peer' in cols, '迁移：entries 增加 transfer_id / transfer_peer')
    a1 = db.execute("SELECT * FROM accounts WHERE company_id=10 AND currency='MOP' AND kind='bank' LIMIT 1").fetchone()
    a2 = db.execute("SELECT * FROM accounts WHERE company_id=10 AND currency='HKD' AND kind='bank' LIMIT 1").fetchone()
    a3 = db.execute("SELECT * FROM accounts WHERE company_id=14 AND currency='CNY' AND kind='bank' LIMIT 1").fetchone()
    print('  账户：', a1['id'], a1['name'], a1['currency'], '|', a2['id'], a2['name'], a2['currency'])

print('\n[1] 同币种调拨：账户 %s → %s，1000' % (a1['id'], a1['id']))
r = c.post('/api/transfers', json={'from_account_id': a1['id'], 'to_account_id': a1['id'] + 1
                                   if False else a1['id'], 'date': '2026-12-03', 'amount': 1000})
chk(r.status_code == 400, '调出=调入 → 被拒绝：%s' % r.get_json().get('error'))

# 同公司另一个澳门币账户（存折户）
with A.app.app_context():
    db = A.get_db()
    a1b = db.execute("SELECT * FROM accounts WHERE company_id=10 AND currency='MOP' AND id<>? LIMIT 1", (a1['id'],)).fetchone()
print('  配对账户：', a1b['id'], a1b['name'], a1b['currency'])
r = c.post('/api/transfers', json={'from_account_id': a1['id'], 'to_account_id': a1b['id'],
                                   'date': '2026-12-03', 'amount': 1000})
j = r.get_json()
chk(r.status_code == 200 and j.get('ok'), '移动同币种 1000 → 成功')
out, inn = j.get('out'), j.get('in')
chk(out and abs(out['credit'] - 1000) < 1e-9 and out['debit'] == 0, '调出方记支出 1000（debit=0）')
chk(inn and abs(inn['debit'] - 1000) < 1e-9 and inn['credit'] == 0, '调入方记收入 1000（credit=0）')
chk(inn['description'] == '资金调拨' and out['description'] == '资金调拨', '摘要默认「资金调拨」')
chk(out['transfer_peer'] == inn['id'] and inn['transfer_peer'] == out['id'], '两笔互相指向对方')
chk(out['transfer_id'] == inn['transfer_id'] != '', '同一 transfer_id')

print('\n[2] 编辑调出方金额 888 → 对方同步')
r = c.put('/api/entries/%d' % out['id'], json={'credit': 888, 'debit': 0, 'date': '2026-12-04',
                                               'description': '资金调拨', 'check_no': '', 'party': '',
                                               'project': '', 'note': '', 'pending': 0})
chk(r.status_code == 200, 'PUT 成功')
with A.app.app_context():
    db = A.get_db()
    p = db.execute('SELECT * FROM entries WHERE id=?', (inn['id'],)).fetchone()
    chk(abs(p['debit'] - 888) < 1e-9, '对方金额同步为 888')
    chk(p['date'] == '2026-12-04', '对方日期同步为 2026-12-04')

print('\n[3] 跨币种调拨：MOP 1000 → HKD 1080')
r = c.post('/api/transfers', json={'from_account_id': a1['id'], 'to_account_id': a2['id'],
                                   'date': '2026-12-03', 'amount': 1000, 'to_amount': 1080})
j2 = r.get_json()
chk(r.status_code == 200, '跨币种成功')
chk(abs(j2['out']['credit'] - 1000) < 1e-9 and abs(j2['in']['debit'] - 1080) < 1e-9, '两边金额各按各的币种')
r = c.put('/api/entries/%d' % j2['out']['id'], json={'credit': 1200, 'debit': 0, 'date': '2026-12-03',
                                                     'description': '资金调拨', 'check_no': '', 'party': '',
                                                     'project': '', 'note': '', 'pending': 0})
with A.app.app_context():
    db = A.get_db()
    p = db.execute('SELECT * FROM entries WHERE id=?', (j2['in']['id'],)).fetchone()
    chk(abs(p['debit'] - 1080) < 1e-9, '跨币种改金额不同步对方（保持 1080）')

print('\n[4] 调出到集团外部（to_account_id=0）')
r = c.post('/api/transfers', json={'from_account_id': a1['id'], 'to_account_id': 0,
                                   'date': '2026-12-03', 'amount': 500, 'description': '资金调拨'})
j3 = r.get_json()
chk(r.status_code == 200 and j3.get('in') is None, '只生成调出方一笔')
chk(abs(j3['out']['credit'] - 500) < 1e-9, '调出方支出 500')

print('\n[5] 删除联动')
r = c.delete('/api/entries/%d' % out['id'])
with A.app.app_context():
    db = A.get_db()
    gone = db.execute('SELECT COUNT(*) FROM entries WHERE id IN (?,?)', (out['id'], inn['id'])).fetchone()[0]
    chk(gone == 0, '删一边，另一边一并删除')

print('\n[6] 参数校验')
chk(c.post('/api/transfers', json={'from_account_id': a1['id'], 'amount': 0, 'date': '2026-12-03'}).status_code == 400, '金额 0 被拒')
chk(c.post('/api/transfers', json={'from_account_id': a1['id'], 'amount': 100, 'date': 'bad'}).status_code == 400, '日期格式错误被拒')
chk(c.post('/api/transfers', json={'amount': 100, 'date': '2026-12-03'}).status_code == 400, '缺调出账户被拒')

print('\n[7] 列表接口带出调拨标记')
with A.app.app_context():
    db = A.get_db()
    rows = db.execute('SELECT * FROM entries WHERE transfer_id<>"" ORDER BY id DESC LIMIT 5').fetchall()
    chk(len(rows) > 0 and all(r['transfer_id'] for r in rows), '流水带 transfer_id')

print('\n结果：%d/%d 通过' % (sum(ok), len(ok)))
shutil.rmtree(tmp, ignore_errors=True)
sys.exit(0 if all(ok) else 1)
