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
    # 与截图同型：同日同额两条银行手续费只对应一条账本；另测镜像及跨日。
    scope3 = dict(jan, month='2026-03')
    eid = entry('2026-03-22',4.5,'重复候选账本')
    first = '交易日期,支出,摘要\n2026-03-22,4.50,手续费\n2026-03-22,4.50,手续费\n'
    def saved3():
        return load(month='2026-03')
    def decide3(r, op, expected=200, **payload):
        rr = c.post('/api/desk/bank-review', json=dict(scope3, version=r['version'],stamp=r['stamp'],op=op,**payload))
        assert rr.status_code == expected or expected==400 and rr.status_code==409, (op,rr.status_code,rr.json)
    raw = upload(first, month='2026-03')
    orig = raw['groups'][0]
    bids = [x['id'] for x in orig['bank']]
    full = dict(book=[eid],bank=bids)
    assert orig['kind']=='疑似重复' and len(bids)==2
    for kw in [{}, {'bank':[], 'book':[]}, {'bank':bids,'book':[]},
               {'bank':[], 'book':[eid]}, {'bank':[999], 'book':[]},
               {'bank':[True], 'book':[]}, {'bank':[bids[0],bids[0]], 'book':[]}]:
        decide3(raw,'duplicate',400,**full,repeated=kw)
    decide3(raw,'separate',400,book=[eid],bank=[bids[0]])
    decide3(raw,'pair',400,book=[eid],bank=[bids[0]])
    decide3(raw,'checked',400,**full)
    assert saved3()==raw
    decide3(raw,'duplicate',**full,repeated={'bank':[bids[1]],'book':[]},note='原单核实')
    confirmed = saved3()
    assert confirmed['counts']=={'已确认重复':1} and confirmed['pending']==confirmed['invalidated']==0
    assert confirmed['groups'][0]['review']['repeated']['bank']==[bids[1]]
    assert (confirmed['banknet'],confirmed['booknet'])==(-900,-450)
    assert upload(first,month='2026-03')==confirmed
    decide3(raw,'separate',400,**full)
    decide3(confirmed,'undo',id=confirmed['groups'][0]['review']['id'])
    assert saved3()['counts']=={'疑似重复':1}
    decide3(saved3(),'separate',**full)
    separate = saved3()
    assert separate['counts']=={'仅账本':1,'仅银行':2} and separate['pending']==3
    assert separate['invalidated']==0 and all(g.get('splits') for g in separate['groups'])
    split_id = separate['groups'][0]['splits'][0]['id']
    assert all(g['splits'][0]['id']==split_id for g in separate['groups'])
    decide3(separate,'pair',book=[eid],bank=[bids[1]])
    chosen = saved3()
    assert chosen['counts']=={'人工匹配':1,'仅银行':1} and chosen['pending']==1 and chosen['invalidated']==0
    only = next(g for g in chosen['groups'] if g['kind']=='仅银行')
    assert only['bank'][0]['id']==bids[0] and not only.get('review')
    reviewed = next(g for g in chosen['groups'] if g['kind']=='人工匹配')['review']
    decide3(chosen,'undo',id=reviewed['id'])
    assert saved3()['counts']==separate['counts'] and saved3()['invalidated']==0
    decide3(saved3(),'undo',id=split_id)
    assert saved3()['counts']=={'疑似重复':1}
    decide3(saved3(),'separate',**full)
    decide3(saved3(),'pair',book=[eid],bank=[bids[1]])
    prechange=saved3()
    new_id=entry('2026-03-22',4.5,'新入账的另一笔手续费')
    fresh=saved3()
    assert fresh['counts']=={'人工匹配':1,'已匹配':1} and fresh['pending']==fresh['invalidated']==0
    assert fresh['banknet']==fresh['booknet']==-900
    assert next(g for g in fresh['groups'] if g['kind']=='已匹配')['book'][0]['id']==new_id
    decide3(prechange,'undo',400,id=reviewed['id'])
    assert c.delete(f'/api/entries/{eid}').status_code==200
    assert saved3()['invalidated']==2 and saved3()['counts']=={'疑似重复':1}
    # 没有账本对应项，不能从疑似组中无意排除全部银行流水。
    scope3['month']='2026-04'
    raw=upload(first.replace('2026-03','2026-04'),month='2026-04')
    onlybank=[x['id'] for x in raw['groups'][0]['bank']]
    decide3(raw,'duplicate',book=[],bank=onlybank,repeated={'bank':[onlybank[1]],'book':[]})
    r=load(month='2026-04')
    assert r['pending']==0 and (r['banknet'],r['booknet'])==(-900,0)
    # 镜像：同额两条账本对一条银行，含跨日候选。
    scope3['month']='2026-05'
    b1=entry('2026-05-21',4.5,'甲')
    b2=entry('2026-05-23',4.5,'乙')
    raw=upload('交易日期,支出,摘要\n2026-05-22,4.50,手续费\n',month='2026-05')
    g=raw['groups'][0]; assert g['kind']=='疑似重复'
    onebank=[x['id'] for x in g['bank']]
    decide3(raw,'duplicate',book=[b1,b2],bank=onebank,repeated={'bank':[],'book':[b2]})
    r=load(month='2026-05')
    assert r['counts']=={'已确认重复':1} and r['booknet']==-900 and r['banknet']==-450
    decide3(r,'undo',id=r['groups'][0]['review']['id'])
    decide3(load(month='2026-05'),'separate',book=[b1,b2],bank=onebank)
    assert load(month='2026-05')['counts']=={'仅账本':2,'仅银行':1}


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='journal-recon-synthetic-') as directory:
        check(directory)
    print('bank reconciliation persistence: passed')
