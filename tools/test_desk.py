"""运行 python tools/test_desk.py。只使用临时空库和合成数据。"""
import io
import os
from pathlib import Path
import sys
import tempfile


def check(tmp):
    os.environ.update(JOURNAL_DATA_DIR=tmp, JOURNAL_PORT='8766', NO_BROWSER='1')
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import app
    from desk_bank import match
    from desk_context import describe

    assert Path(app.DATA_DIR).resolve() == Path(tmp).resolve()
    app.app.testing = True
    client = app.app.test_client()

    def post(path, **data):
        res = client.post('/api/' + path, json=data)
        assert res.status_code == 200, (path, res.data[:200])
        return res.json

    company = post('companies', name='测试公司')['id']
    aid = post('accounts', company_id=company, name='测试户', opening=20.15)['id']
    post('entries', account_id=aid, date='2025-12-31', description='上期', debit=3.21)
    post('entries', account_id=aid, date='2026-01-01', description='本期', credit=2.30)
    month = '2026-01'
    rows = client.get('/api/entries?account_id='+str(aid)).json['entries']
    eid = next(r['id'] for r in rows if r['date'].startswith(month))
    acc = client.get(f'/api/desk/checks?month={month}&company={company}').json['accounts'][0]
    assert [acc[k] for k in ('opening', 'income', 'expense', 'closing')] == [2336, 0, 230, 2106]

    statement = '交易日期,支出,摘要\n2026-01-01,2.30,测试\n'
    data = dict(account=aid, month=month, file=(io.BytesIO(statement.encode('utf-8-sig')), 'test.csv'))
    assert client.post('/api/desk/bank', data=data).json['counts'] == {'已匹配': 1}

    def items(values):
        return [dict(id=i, value=v, date='2026-01-01', party='') for i, v in enumerate(values)]

    for left, right, kind in [([1, 2], [3], '组合待核'), ([3], [1, 2], '组合待核'),
                               ([1, 1], [1], '疑似重复')]:
        assert match(items(left), items(right))[0]['kind'] == kind

    post('desk/rule', company=company, keyword='测试', direction='in', code='25')
    state = dict(account=aid, ids=[eid])
    context, card = describe(state, company, '测试')
    assert card['result']['sum_out'] == 2.30 and '命中关键词' in context
    assert describe(state, company+1)[1] is None
    assert client.post('/api/desk/budget', json=dict(company=company, month=month,
                       code='39', amount='10')).status_code == 400

    lock = dict(company=company, month=month)
    post('desk/lock', **lock, on=True)
    assert client.delete(f'/api/entries/{eid}').status_code == 409
    post('desk/lock', **lock, on=False)
    batch = post('desk/batch', ids=[eid], account=aid, patch={'credit': 4.50}, was=2.30)['batch']
    assert describe(state, company)[1]['result']['sum_out'] == 4.50
    post('desk/undo', batch=batch)
    assert describe(state, company)[1]['result']['sum_out'] == 2.30
    name = post('desk/backup')['file']
    assert client.get('/api/desk/verify?file='+name).json['count'] == 2
    print('PASS: balances, matching, scope, rules, period lock, audit undo, backup')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='desk-test-') as directory:
        check(directory)
