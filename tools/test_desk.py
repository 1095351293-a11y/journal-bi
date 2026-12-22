"""运行 python tools/test_desk.py。只使用临时空库和合成数据。"""
import io
import os
from pathlib import Path
import sys
import tempfile


def check_pdf(client, aid):
    import pymupdf

    def pdf(count=4, closing='20.56', encrypted=False, scan=False):
        with pymupdf.open() as doc:
            for n, rows in enumerate([
                [('Date', 'Details', 'Debit', 'Credit', 'Balance'),
                 ('2025-12-31', 'Deposit', '-', '3.21', '23.36'),
                 ('2026-01-01', 'Payment', '2.30', '-', '21.06')],
                [('2026-01-02', 'Fee', '1.00', '-', '20.06'),
                 ('2026-01-03', 'Reversal', '-0.50', '-', closing)]
            ]):
                page = doc.new_page()
                if scan:
                    page.draw_rect((5, 5, 100, 100))
                    continue
                if n == 0:
                    page.insert_text((30, 40), '记录数：'+str(count), fontname='china-s')
                for y, row in enumerate(rows):
                    for x, value in enumerate(row):
                        a, b = 30+x*100, 80+y*25
                        page.draw_rect((a,b,a+100,b+25))
                        page.insert_text((a+4,b+16), value, fontsize=10)
            if encrypted:
                return doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw='test', user_pw='test')
            return doc.tobytes()

    def upload(content):
        return client.post('/api/desk/bank', data=dict(account=aid,month='2026-01',
                           file=(io.BytesIO(content),'bank.PDF')))

    response = upload(pdf())
    assert response.status_code == 200, response.data
    result = response.json
    assert result['skipped'] == 1 and result['banknet'] == -280
    assert result['counts'] == {'已匹配': 1, '仅银行': 1, '冲账待核': 1}
    reversal = next(x for group in result['groups'] for x in group['bank'] if x['sourceOut'] < 0)
    assert reversal['value'] == 50 and '第 2 页' in reversal['source']
    for options, msg in [({'count':3},'记录数'), ({'closing':'20.57'},'逐笔余额'),
                         ({'encrypted':True},'加密'), ({'scan':True},'文字层')]:
        response = upload(pdf(**options))
        assert response.status_code == 400 and msg in response.json['error'], response.data


def check_boc(client, aid, other):
    def upload(number='', count=2, closing='1,011.00', sign='auto', currency='CNY', account=aid, month='2026-01'):
        # 脱敏、双语、可变表头位置，付款账号不能用来推断本方。
        statement = f"""
查询账号[ Inquirer account number ],{number}
总笔数[ Total number ],{count}
借方发生总额,2.30
贷方发生总额,10.00
交易日期[ Transaction Date ],交易类型,业务类型,交易货币,交易金额[ Trade Amount ],交易后余额,起息日期,付款人名称,收款人名称,用途,交易附言,付款人账号
20260101,往账,转账支出,{currency},-2.30,"1,001.00",20251231,,乙,运费,不应带入,123456789012
20260201,来账,结息,{currency},10.00,"{closing}",20260131,甲,本方,,不应带入,
"""
        return client.post('/api/desk/bank', data=dict(account=account, month=month,
                           sign=sign, detect=1, file=(io.BytesIO(statement.encode('utf-8-sig')), 'test.csv')))

    for number in ('', '****9012'):
        result = upload(number).json
        assert result['account'] == aid and result['skipped'] == 1 and result['banknet'] == -230
        row = result['groups'][0]['bank'][0]
        assert row['template'] == 'boc' and not row['accountVerified'] and row['id'] == 7
        assert row['party'] == '乙' and row['description'] == '转账支出 · 运费'
    result = upload('123456789012').json
    assert result['account'] == other and result['groups'][0]['bank'][0]['accountVerified']
    row = upload(month='2026-02').json['groups'][0]['bank'][0]
    assert row['value'] == 1000 and row['party'] == '甲' and row['description'] == '结息'
    for kwargs, error in [({'count': 3}, '总笔数'), ({'closing': '11'}, '余额'),
                          ({'currency': 'HKD'}, '币种'), ({'sign': 'out'}, '正收负支'),
                          ({'account': other, 'number': '123456789011'}, '账号')]:
        res = upload(**kwargs)
        assert res.status_code == 400 and error in res.json['error'], res.data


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

    check_pdf(client, aid)
    boc = post('accounts', company_id=company, name='中银测试', currency='CNY')['id']
    other = post('accounts', company_id=company, name='另一户', currency='CNY', account_no='123456789012')['id']
    check_boc(client, boc, other)

    def items(values):
        return [dict(id=i, value=v, date='2026-01-01', party='') for i, v in enumerate(values)]

    for left, right, kind in [([1, 2], [3], '组合待核'), ([3], [1, 2], '组合待核'),
                               ([1, 1], [1], '疑似重复')]:
        assert match(items(left), items(right))[0]['kind'] == kind

    grouped = dict(id=10, value=6, date='2026-01-31', parts=[1, 2, 2, 1], party='')
    assert match(items([2, 1, 1, 2]), [grouped])[0]['kind'] == '明细待核'

    post('desk/rule', company=company, keyword='测试', direction='in', code='')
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
    stale = client.post('/api/desk/bank', data=dict(account=aid, month=month,
                        file=(io.BytesIO(statement.encode('utf-8-sig')), 'test.csv'))).json
    post('desk/undo', batch=batch)
    check = dict(account=aid, month=month, stamp=stale['stamp'])
    res = client.post('/api/entries/batch', json=dict(bank_check=check, entries=[
        dict(account_id=aid, date='2026-01-03', description='补录', debit=1)]))
    assert res.status_code == 409
    assert describe(state, company)[1]['result']['sum_out'] == 2.30
    name = post('desk/backup')['file']
    assert client.get('/api/desk/verify?file='+name).json['count'] == 2
    print('PASS: balances, PDF, matching, scope, rules, period lock, audit undo, backup')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='desk-test-') as directory:
        check(directory)
