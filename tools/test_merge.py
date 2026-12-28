"""日记账与助手合并回归。所有写入均限临时目录。"""
from pathlib import Path
import io
import os
import sys
import tempfile

import openpyxl


def check(tmp):
    os.environ.update(JOURNAL_DATA_DIR=tmp, JOURNAL_PORT='8766', NO_BROWSER='1')
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    import app
    import agent_write
    assert Path(app.DATA_DIR).resolve()==Path(tmp).resolve()==Path(agent_write.DATA_DIR).resolve()
    app.app.testing=True
    c=app.app.test_client()

    def post(path,status=200,**data):
        r=c.post('/api/'+path,json=data)
        assert r.status_code==status,(path,r.data[:160])
        return r.json

    cid=post('companies',name='合并测试')['id']
    aid=post('accounts',company_id=cid,name='甲',opening=200)['id']
    other=post('accounts',company_id=cid,name='乙')['id']

    def add(text,amount,day=1,account=aid,dr='credit',items=None):
        return post('entries',account_id=account,description=text,date=f'2026-01-{day:02d}',
                    items=items or [],**{dr:amount})['id']

    def ledger():
        return c.get('/api/entries?account_id='+str(aid)).json['entries']

    a=add('办公支出',10.1,2,items=[dict(description='纸张',amount=10.01),dict(description='笔',amount=.09)])
    b=add('运费',5.27)
    x=add('收款',8,dr='debit')
    y=add('其他账户',3,account=other)
    original=ledger()
    for ids in ([a],[a,a],[a,x],[y,a],[a,999]):
        post('entries/merge',400,entry_ids=ids)
    assert ledger()==original
    draft,_=agent_write.w_propose_merge(dict(entry_ids=[a,b,a],__sid='merge-test'))
    assert draft['ok'] and draft['count']==2
    prop=agent_write.get_proposal(draft['pid'])
    assert prop['merge']['description']=='运费；办公支出' and prop['merge']['total']==15.37
    assert [r['amount'] for r in prop['items']]==[5.27,10.1]
    assert ledger()==original
    entry=post('entries/merge',entry_ids=[a,b,a])['entry']
    assert entry['date']=='2026-01-01' and entry['description']=='运费；办公支出'
    assert [r['amount'] for r in entry['items']]==[5.27,10.01,.09]
    assert entry['credit']==15.37 and not entry['debit']
    z=add('其他收入',.02,dr='debit')
    income=post('entries/merge',entry_ids=[z,x],description='自定义收入摘要')['entry']
    assert income['debit']==8.02 and not income['credit'] and income['description']=='自定义收入摘要'
    r=post('entries/merge',entry_ids=[entry['id'],add('车费',12.34,3)])['entry']
    assert r['description']=='运费；办公支出；车费' and r['credit']==27.71 and len(r['items'])==4
    checks=c.get(f'/api/desk/checks?month=2026-01&company={cid}').json['accounts']
    account=next(z for z in checks if z['opening']==20000)
    assert [account[k] for k in ('opening','income','expense','closing')]==[20000,802,2771,18031]
    res=c.get(f'/api/export/excel?type=journal&account_id={aid}&from=2025-12-01&to=2026-01-31')
    assert res.status_code==200
    wb=openpyxl.load_workbook(io.BytesIO(res.data))
    values=[row for ws in wb for row in ws.values]
    # 合并流水导出时仍是一笔：父摘要一行（小明细列在摘要括号里），不再拆成多行
    # 支出合并行 1 行（运费+办公支出+车费 27.71），收入合并行 1 行（收款+其他收入 8.02）
    spend=[row for row in values if '明细：' in str(row[2] if len(row)>2 else '') and 27.71 in row]
    earn=[row for row in values if '明细：' in str(row[2] if len(row)>2 else '') and 8.02 in row]
    assert len(spend)==1 and len(earn)==1,(spend,earn)
    assert '纸张 10.01' in str(spend[0][2]) and '车费 12.34' in str(spend[0][2])
    # 小明细不再单独成行（没有只含明细金额的行）
    assert not any(row and 10.01 in row and '纸张' in str(row[2] if len(row)>2 else '') for row in values)
    wb.close()
    print('PASS: journal, assistant draft, nested details, balances, Excel')


if __name__=='__main__':
    with tempfile.TemporaryDirectory() as tmp:
        check(tmp)
