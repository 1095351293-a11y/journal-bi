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


def check_cib(client, aid, other):
    def upload(number='', second=None, balance='1,008.50', currency='人民币', debit='0',
               account=aid, reverse=True, persist=0, credit='1'):
        lines = [
            f'2026-01-05,10:00,{number},{currency},2.50,0,"1,007.50",网上汇款,123456789012,甲,租金,101',
            f'2026-01-06,11:00,{number if second is None else second},{currency},{debit},{credit},"{balance}",存款利息,123456789012,乙,123456789,102',
        ]
        if reverse:
            lines.reverse()
        text = '\n记账日期,交易时间,账号,币种,借方金额（支出）,贷方金额(收入),账户余额,摘要,对方账号,对方户名,用途,唯一流水编号\n'+'\n'.join(lines)
        return client.post('/api/desk/bank',data=dict(account=account,month='2026-01',detect=1,
            persist=persist,file=(io.BytesIO(text.encode('utf-8-sig')),'renamed.csv')))

    for number in ('', '****9012'):
        r = upload(number,persist=1).json
        assert r['account']==aid and r['banknet']==-150 and not r['errors']
        records = sorted([x for g in r['groups'] for x in g['bank']],key=lambda x:x['date'])
        assert [x['value'] for x in records]==[-250,100]
        assert all(x['template']=='cib' and not x['accountVerified'] for x in records)
        assert records[0]['description']=='网上汇款 · 租金' and records[0]['party']=='甲'
        assert records[1]['description']=='存款利息' and records[1]['id']==3
        assert client.get(f'/api/desk/bank-saved?account={aid}&month=2026-01').json['groups']==r['groups']
    r = upload('123456789012',reverse=False).json
    assert r['account']==other and r['groups'][0]['bank'][0]['accountVerified']
    for params, msg in [({'number':'123456789012','second':'123456789013'},'多个'),
                        ({'balance':'1,008.51'},'余额'),({'currency':'USD'},'币种'),
                        ({'debit':'3'},'借方'),({'account':other,'number':'123456789013'},'账号')]:
        res=upload(**params)
        assert res.status_code==400 and msg in res.json['error'],res.data
    reversal=upload(debit='-1',credit='0').json
    x=next(g for g in reversal['groups'] if g['kind']=='冲账待核')['bank'][0]
    assert x['value']==100 and x['sourceOut']==-100


def check_cgb(tmp, client, aid, other):
    # 合成一份与广发网银导出同构的 .xls：第 1 行标题、2-7 行汇总块（标签在 A 列）、第 8 行表头、降序数据。
    import xlwt
    HEADER = header = ['流水号', '交易时间', '收入', '支出', '余额', '币种', '对方账号', '对方户名',
              '交易行所', '对方开户行联行号', '对方开户行', '凭证号', '摘要', '备注', '附言']

    def book(rows, header=None, currency=None, block=True):
        wb = xlwt.Workbook(encoding='utf-8')
        ws = wb.add_sheet('Sheet1')
        ws.merge(0, 0, 0, 11)
        income = sum(amount(x[2]) for x in rows if x[2] != '-')
        spend = sum(amount(x[3]) for x in rows if x[3] != '-')
        lines = [
            [], ['    户名：'], ['    账号：'], ['    起止日期：'],
            ['    支出总金额：', '', spend, '', '    支出总笔数：', '', sum(1 for x in rows if x[3] != '-'),
             '', '', '', '', '记录数：', len(rows)],
            ['    收入总金额：', '', income, '', '    收入总笔数：', '', sum(1 for x in rows if x[2] != '-')],
            ['    账户当前余额：', '', rows[0][4], '', '', '', '', '', '', '', '', '币种：', currency],
        ]
        if not block:
            lines = []
        if currency:
            for x in rows:
                x[5] = currency
        for r, values in enumerate(lines):
            for c, v in enumerate(values):
                ws.write(r, c, v)
        for c, v in enumerate(header or HEADER):
            ws.write(7, c, v)
        for r, row in enumerate(rows, 8):
            for c, v in enumerate(row):
                ws.write(r, c, v)
        path = os.path.join(tmp, 'cgb.xls')
        wb.save(path)
        return path

    def amount(v):
        return v if isinstance(v, (int, float)) else (0 if v == '-' else float(v.replace(',', '')))

    def upload(path, account=aid, sign='auto', month='2026-02', name='广发.xls'):
        with open(path, 'rb') as fh:
            data = io.BytesIO(fh.read())
        return client.post('/api/desk/bank', data=dict(account=account, month=month, sign=sign,
                            file=(data, name)))

    def row(no, day, inc, out, bal, desc='网银入账', party='甲', note='', memo=''):
        return [no, day, inc, out, bal, '人民币', '', party, '', '', '', '', desc, note, memo]

    # 降序：最新一笔在最上，余额按交易时间倒推。未使用一侧写字符串 '-'。
    rows = [
        row('804799794727', '2026-02-28 11:43:31', '-', 2.7, '1,018.40', '汇款费'),
        row('804799794727', '2026-02-28 11:43:31', '-', 25.0, '1,021.10', '普通汇兑', '乙', '体检费'),
        row('807372667111', '2026-02-01 09:00:00', '10.00', '-', '1,046.10', '网银入账', '丙', '', '丙11月社保'),
        row('800000000002', '2026-02-01 08:00:00', '10.00', '-', '1,036.10', '网银入账', '丁'),
        row('800000000001', '2026-01-15 10:00:00', '100.00', '-', '1,026.10', '网银入账', '戊'),
    ]
    for x in rows:
        x[2], x[3], x[4] = amount(x[2]), amount(x[3]), amount(x[4])
    path = book(rows)
    res = upload(path)
    assert res.status_code == 200, res.data
    r = res.json
    assert r['account'] == aid and not r['errors'] and r['skipped'] == 1
    assert r['banknet'] == -770, r['banknet']
    assert r['counts'] == {'仅银行': 2, '疑似重复': 1}, r['counts']
    bank = sorted([x for g in r['groups'] for x in g['bank']], key=lambda x: x['id'])
    assert [x['template'] for x in bank] == ['cgb'] * 4
    assert sorted(x['value'] for x in bank) == [-2500, -270, 1000, 1000], sorted(x['value'] for x in bank)
    assert all(not x['accountVerified'] and x['sourceIn'] == max(x['value'], 0) for x in bank)
    assert bank[1]['party'] == '乙' and bank[1]['description'] == '普通汇兑 · 体检费'
    assert bank[0]['description'] == '汇款费'
    assert bank[1]['date'] == '2026-02-28' and bank[1]['balance'] == 102110
    # 没有本方账号列，不能切换账户。
    assert upload(path, account=other, month='2026-02').json['account'] == other
    for params, msg in [({'sign': 'out'}, '分列'), ({'month': '2026-03'}, '没有')]:
        res = upload(path, **params)
        assert res.status_code == 400 and msg in res.json['error'], res.data
    # 余额不衔接、币种不符要拦。
    bad = [list(x) for x in rows]
    bad[1][4] = 1021.11
    res = upload(book(bad))
    assert res.status_code == 400 and '余额' in res.json['error'], res.data
    res = upload(book(rows, currency='美元'))
    assert res.status_code == 400 and '币种' in res.json['error'], res.data
    # 收入、支出只可用一侧：两列都有金额要拦（通用模板也能走到，两处都该报方向错误）。
    both = book([row('1', '2026-02-28 11:43:31', 5.0, 5.0, '1,008.50')], block=False)
    res = upload(both)
    assert res.status_code == 400, res.data
    # 没有广发汇总块、表头改成非广发列名：不认成广发，走通用规则也能按列名解析。
    generic = ['业务编号', '交易日期', '收入金额', '支出金额', '账户余额', '币别', '对方账号', '对方户名',
               '交易行所', '对方开户行联行号', '对方开户行', '凭证号', '摘要', '备注', '附言']
    plain = [row('X1', '2026-02-28 11:43:31', '-', 2.7, '1,018.40', '汇款费'),
             row('X2', '2026-02-01 09:00:00', '10.00', '-', '1,021.10', '网银入账', '丙')]
    for x in plain:
        x[2], x[3], x[4] = amount(x[2]), amount(x[3]), amount(x[4])
    res = upload(book(plain, header=generic, block=False))
    assert res.status_code == 200, res.data
    assert res.json['banknet'] == 730 and not res.json['errors']
    assert 'template' not in res.json['groups'][0]['bank'][0]


def check_excel_formats(tmp):
    from unittest.mock import patch, MagicMock
    from agent_files import sniff_table, parse_file
    from agent_write import _read_table
    # 只用合成文件头，测试后缀与实际内容不一致时预览和对账都选对读取器。
    for suffix, signature, kind, reader in [
        ('xlsx', bytes.fromhex('D0CF11E0A1B11AE1'), 'xls', 'xlrd.open_workbook'),
        ('xls', bytes.fromhex('504B0304'), 'xlsx', 'openpyxl.load_workbook'),
    ]:
        path=Path(tmp)/('format.'+suffix)
        path.write_bytes(signature)
        assert sniff_table(path)==kind
        with patch(reader) as load:
            book=MagicMock()
            load.return_value=book
            book.__enter__.return_value=book
            _read_table(str(path),suffix)
            parse_file(str(path),suffix)
            assert load.call_count==2
            if kind=='xlsx':
                assert book.close.call_count==2
                assert all(call.args[0].closed for call in load.call_args_list)


def check(tmp):
    os.environ.update(JOURNAL_DATA_DIR=tmp, JOURNAL_PORT='8766', NO_BROWSER='1')
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import app
    from desk_bank import match
    from desk_context import describe

    assert Path(app.DATA_DIR).resolve() == Path(tmp).resolve()
    check_excel_formats(tmp)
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
    check_cib(client, boc, other)
    check_cgb(tmp, client, boc, other)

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
