"""临时账本，不启动真实服务。python tools/test_deposit_terms.py [--ui]"""
import os
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))


def check():
    import app, agent, agent_admin, deposit_terms
    from unittest.mock import patch
    assert Path(app.DB_PATH).parent==Path(os.environ['JOURNAL_DATA_DIR'])
    app.app.testing=True
    c=app.app.test_client()
    today=date.today()
    def day(n):
        return (today+timedelta(days=n)).isoformat()
    def call(url,data=None,method='POST',status=200):
        res=c.open('/api/'+url,json=data,method=method)
        assert res.status_code==status,(url,res.status_code,res.data[:500])
        return res.json
    def get(path):
        return call(path,method='GET')
    cid=call('companies',dict(name='甲公司'))['id']
    other=call('companies',dict(name='乙公司'))['id']
    def create(co,cur,name):
        return call('accounts',dict(company_id=co,currency=cur,name=name))['id']
    aid=create(cid,'HKD','港币结算户')
    foreign=create(other,'HKD','乙公司结算户')
    mop=create(cid,'MOP','澳门元账户')
    data=dict(company_id=cid,currency='HKD',principal=10000,rate=0.0365,bank='测试银行',period='3M',
              start_date=day(-30),end_date=day(0),order_no='A',note='第一期')
    def ledger():
        return get('entries?account_id='+str(aid))['entries']
    def renewal(d,days,**kw):
        return dict(dict(data,start_date=d['end_date'],end_date=day(days),version=d['version'],
                         order_no='B',interest_account_id=aid),**kw)
    for f in [dict(interest_account_id=foreign),dict(interest_account_id=mop),dict(rate=2.5),
              dict(end_date=day(-31)),dict(rate='nan'),dict(start_date='2025-02-29')]:
        call('deposits',dict(data,**f),status=400)
    unbound=call('deposits',data)
    get('bootstrap')
    assert not ledger()
    alerts=get('bootstrap')['dep_alerts']
    assert alerts['due']==1 and alerts['soon']==0 and alerts['items'][0]['matured']
    url='deposits/'+str(unbound['id'])
    call(url+'/renew',renewal(unbound,30),status=400)
    d=call(url+'/renew',renewal(unbound,30,previous_handled=True))
    assert d['term_no']==2 and not ledger()
    alerts=get('bootstrap')['dep_alerts']
    assert alerts['due']==0 and alerts['soon']==1 and alerts['items'][0]['term_no']==2
    assert get(url+'/history')[1]['status']=='已另行处理'
    call(url+'/renew',renewal(unbound,30,previous_handled=True),status=400)
    call(url+'/renew',renewal(d,60),status=400)
    call(url,dict(d,start_date=day(-2)),method='PUT',status=400)
    modified=call(url,dict(d,note='本期备注'),method='PUT')
    assert modified['term_no']==2 and get(url+'/history')[1]['note']=='第一期'
    # 到期扫描在多个请求、进程重启和同日重复刷新下都不会重复写入。
    class Later(date):
        @classmethod
        def today(cls):
            return today+timedelta(days=31)
    with patch.object(deposit_terms,'date',Later):
        def run(_):
            with app.app.test_client() as client:
                assert client.get('/api/bootstrap').status_code==200
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(run,range(6)))
        app._migrate()
        get('bootstrap')
        assert len(ledger())==1 and ledger()[0]['debit']==30 and ledger()[0]['date']==day(30)
        saved=get(url+'/history')[0]
        assert saved['entry_id']==ledger()[0]['id']
        call(url,dict(data,version=saved['version']),method='PUT',status=400)
        newest=call(url+'/renew',renewal(saved,120,principal=11111,rate=0.012,order_no='C'))
        assert newest['term_no']==3
        hist=get(url+'/history')
        assert len(hist)==3 and [x['order_no'] for x in hist]==['C','B','A']
        assert hist[1]['entry']['debit']==30 and len(get('deposits'))==1
        assert agent.t_list_deposits({'company_id':cid})[0]['deposits'][0]['term_no']==3
        with app.app.test_request_context('/api/agent/chat',method='POST'):
            assert agent_admin.t_manage_deposit(dict(action='update',deposit_id=d['id'],principal=1))[0].get('error')
    # 结账保护、同批不互相影响、解锁补记。
    delayed=call('deposits',dict(data,order_no='D',end_date=day(1),interest_account_id=aid))
    url2='deposits/'+str(delayed['id'])
    with app.app.app_context():
        db=app.get_db()
        db.execute('INSERT INTO desk_lock VALUES(?,?)',(cid,day(1)[:7]))
        db.commit()
    with patch.object(deposit_terms,'date',Later):
        get('bootstrap')
        assert '结账' in get(url2+'/history')[0]['issue']
        assert len(ledger())==1
        with app.app.app_context():
            db=app.get_db()
            db.execute('DELETE FROM desk_lock')
            db.commit()
        get('bootstrap')
        item=get(url2+'/history')[0]
        assert item['status']=='已入账' and len(ledger())==2
        call('entries/'+str(item['entry_id']),method='DELETE')
        get('bootstrap')
        assert len(ledger())==1 and get(url2+'/history')[0]['status']=='原流水已删除'
    # 原地编辑到期存单，手工收息查重；自动利息和续期一起提交。
    call('entries',dict(account_id=aid,date=day(0),description='存款利息',debit=30))
    before=len(get('deposits'))
    assert '疑似' in call('deposits',dict(data,interest_account_id=aid),status=400)['error']
    assert len(get('deposits'))==before
    d=call('deposits',dict(data,principal=20000,order_no='E'))
    url3='deposits/'+str(d['id'])
    args=renewal(d,90,previous_account_id=aid)
    bad=dict(args,interest_account_id=foreign)
    call(url3+'/renew',bad,status=400)
    assert len(ledger())==2 and len(get(url3+'/history'))==1
    # 新一期也已经到期，若末步命中手工收入，前一步生成的上期收入必须回滚。
    partial=dict(args,end_date=day(0),start_date=day(-30),principal=10000)
    d4=call('deposits',dict(data,start_date=day(-60),end_date=day(-30),principal=25000,order_no='F'))
    partial['version']=d4['version']
    path4='deposits/'+str(d4['id'])
    assert '疑似' in call(path4+'/renew',partial,status=400)['error']
    assert len(ledger())==2 and len(get(path4+'/history'))==1
    call(url3+'/renew',args)
    call(url3+'/renew',args,status=400)
    assert len(ledger())==3 and get(url3+'/history')[1]['entry']['debit']==60
    assert deposit_terms.interest(dict(data,principal=5,start_date=day(-10)))==1
    print('Deposit terms passed')
    if '--ui' in sys.argv:
        call('entries',dict(account_id=aid,date=day(0),description='测试',note='测试跟进',debit=1))
        import threading,subprocess,logging
        logging.getLogger('werkzeug').setLevel(logging.ERROR)
        from werkzeug.serving import make_server
        server=make_server('127.0.0.1',0,app.app,threaded=True)
        t=threading.Thread(target=server.serve_forever,daemon=True)
        t.start()
        try:
            subprocess.run(['node',str(Path(__file__).with_name('deposit_ui.mjs'))],cwd=root,check=True,
                           env=dict(os.environ,DEP_PROFILE=str(Path(os.environ['JOURNAL_DATA_DIR'])/'browser'),BASE='http://127.0.0.1:'+str(server.server_port)))
        finally:
            server.shutdown()
            t.join()


if __name__=='__main__':
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(JOURNAL_DATA_DIR=tmp,NO_BROWSER='1')
        check()
