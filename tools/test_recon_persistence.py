"""Persistent bank reconciliation regression. Writes only an isolated test DB."""
import io
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def check(tmp):
    os.environ.update(JOURNAL_DATA_DIR=tmp, JOURNAL_PORT='8766', NO_BROWSER='1')
    import app
    assert Path(app.DATA_DIR).resolve() == Path(tmp).resolve()
    c = app.app.test_client()

    def post(route, expected=200, **payload):
        r = c.post('/api/' + route, json=payload)
        assert r.status_code == expected, (route, r.status_code, r.json)
        return r.json

    co = post('companies', name='测试甲')['id']
    another = post('companies', name='测试乙')['id']
    aid = post('accounts', company_id=co, name='对账测试', opening=30)['id']
    other = post('accounts', company_id=another, name='隔离测试')['id']
    cash = post('accounts', company_id=co, name='现金测试', kind='cash')['id']
    jan = dict(account=aid, company=co, month='2026-01')

    def entry(day, out, name, account=aid):
        return post('entries', account_id=account, date=day, description=name, credit=out)['id']

    entry('2025-12-31', 1, '上月支出')
    automatic = entry('2026-01-03', 2.30, '自动匹配')
    a = entry('2026-01-05', 3.10, '合并工资一')
    b = entry('2026-01-05', 4.30, '合并工资二')
    paid = entry('2026-01-10', 3, '待确认付款')
    entry('2026-01-05', 5, '其他公司', other)

    text = ('交易日期,支出,摘要\n2025-12-31,1,上月支出\n'
            '2026-01-03,2.30,自动匹配\n2026-01-05,7.40,工资合计\n')
    def upload(s=text, expected=200, **override):
        fields = dict(jan, persist='1', **{'file':(io.BytesIO(s.encode('utf-8-sig')),'test.csv')})
        fields.update(override)
        r = c.post('/api/desk/bank', data=fields)
        assert r.status_code == expected, (r.status_code, r.json)
        return r.json

    def load(expected=200, **override):
        fields = dict(jan)
        fields.update(override)
        response = c.get('/api/desk/bank-saved', query_string=fields)
        assert response.status_code == expected, (response.status_code, response.json)
        return response.json

    def review(r, op, expected=200, **fields):
        res = c.post('/api/desk/bank-review', json=dict(jan, version=r['version'], stamp=r['stamp'], op=op, **fields))
        assert res.status_code == expected or expected == 400 and res.status_code == 409, (op, res.status_code, res.json)
        return res.json

    assert 'groups' not in load()
    upload('交易日期,支出,摘要\n', expected=400)
    upload(expected=400, account=cash)
    upload(expected=400, company=another)
    initial = upload()
    assert [initial[k] for k in ('opening','income','expense','closing','banknet','booknet','skipped')] == [2900,0,1270,1630,-970,-1270,1]
    assert initial['counts'] == {'已匹配':1,'组合待核':1,'仅账本':1}, initial['counts']
    assert load()['groups'] == initial['groups'] and load()['version'] == initial['version']
    assert 'groups' not in load(month='2025-12')
    assert 'groups' not in load(account=other, company=another)
    load(expected=400, company=another)
    candidate = upload(text.replace('7.40','7.41'))
    assert candidate['replaceVersion'] == initial['version']
    assert load() == initial  # Cancel: no second upload, no state changed.
    combo = next(g for g in initial['groups'] if g['kind']=='组合待核')['bank'][0]['id']
    review(initial, 'pair', expected=400, book=[automatic], bank=[combo])
    review(initial, 'pair', expected=400, book=[a], bank=[combo])
    review(initial, 'pair', expected=400, book=[a,b,a], bank=[combo])
    review(initial, 'pair', expected=400, book=[float(a),b], bank=[combo])
    review(initial, 'pair', book=[a,b], bank=[combo], note='已核工资回单')
    saved = load()
    assert saved['counts'] == {'人工匹配':1,'已匹配':1,'仅账本':1}
    assert saved['pending'] == 1 and saved['version'] != initial['version']
    review(initial, 'paid', expected=400, book=[paid])
    review(saved, 'paid', book=[paid], note='付款凭证已核')
    confirmed = load()
    assert confirmed['counts']['已确认付款'] == 1 and confirmed['pending'] == 0
    assert confirmed['banknet']-confirmed['booknet'] == 300
    g = next(g for g in confirmed['groups'] if g['kind']=='已确认付款')
    review(confirmed, 'undo', id=g['review']['id'])
    assert load()['counts']['仅账本'] == 1
    old = load()
    entry('2026-01-11', 1, '此后新增')
    review(old, 'paid', expected=400, book=[paid])
    current = load()
    assert current['counts']['人工匹配'] == 1
    assert c.delete(f'/api/entries/{a}').status_code == 200
    current = load()
    assert current['invalidated'] == 1 and '人工匹配' not in current['counts']
    december = upload(month='2025-12')
    assert december['counts'] == {'已匹配':1} and december['closing'] == 2900
    review(current, 'forget')
    assert 'groups' not in load() and load(month='2025-12')['counts'] == {'已匹配':1}

    feb = dict(account=aid, company=co, month='2026-02')
    debit_id = post('entries', account_id=aid, date='2026-02-04', description='收入', debit=9)['id']
    credit_id = entry('2026-02-04', 9, '支出')
    directions = ('交易日期,收入,支出,摘要\n'
                  '2026-02-09,1,,银行收入\n2026-02-09,,1,银行支出\n')
    result = upload(directions, month='2026-02')
    assert result['banknet'] == result['booknet'] == 0
    bankids = [r['id'] for g in result['groups'] for r in g['bank']]
    scope = dict(feb, version=result['version'], stamp=result['stamp'])
    post('desk/bank-review', expected=400, **scope, op='pair', book=[debit_id,credit_id], bank=bankids)
    assert load(month='2026-02') == result
    missing = dict(account=aid, month='2026-02', stamp=result['stamp'])
    rows = [dict(account_id=aid,date='2026-02-09',description='补录',debit=1)]
    post('entries/batch', expected=409, entries=rows, bank_check=missing)
    post('entries/batch', expected=409, entries=rows, bank_check=dict(missing,version='expired'))
    assert load(month='2026-02') == result


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='journal-recon-synthetic-') as directory:
        check(directory)
    print('bank reconciliation persistence: passed')
