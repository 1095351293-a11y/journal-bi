"""离线集成回归。由 python tools/test_agent_cognition.py 运行，临时库、模拟模型。"""
import json
import os
import sys
import tempfile
from pathlib import Path
from threading import Thread
from unittest.mock import patch

from test_agent_quality import seed


def main():
    with tempfile.TemporaryDirectory(prefix='cog-test-') as td:
        os.environ.update(JOURNAL_DATA_DIR=td,JOURNAL_PORT='8766',NO_BROWSER='1',JOURNAL_AGENT_LEGACY='0',JOURNAL_AGENT_COGNITION='1')
        os.environ.pop('JOURNAL_AGENT_ENCODER_DIR',None)
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
        import app, agent, agent_core as core, agent_cognition as cog, agent_memory as mem, agent_perm
        assert all(Path(m.DB_PATH).parent==Path(td) for m in (agent,app))
        cfg = dict(model='mock',max_rounds=4)
        page = dict(view='日记账',account=10,company=1)
        with app.app.test_request_context('/'), patch.object(agent_perm,'current_mode',return_value='full'), \
                patch('urllib.request.urlopen',side_effect=AssertionError('禁止外部模型联网')):
            db=app.get_db()
            seed(db)

            def run(q,script=()):
                seen=[]
                def model(cfg,messages,tools):
                    seen.append({t['function']['name'] for t in tools})
                    step=script[len(seen)-1]
                    if isinstance(step,str):
                        yield 'text',step
                    else:
                        name,args=step
                        yield 'tool',dict(id=str(len(seen)),index=0,function=dict(name=name,arguments=json.dumps(args)))
                events=list(core.run_agent_stream(cfg,'cog',[],q,page=page,company_id=1,model_call=model))
                assert events[-1]['t']=='done',(q,events[-1])
                assert all(not (t & agent.WRITE_NAMES) for t in seen)
                return ''.join(e['d'] for e in events if e['t']=='text'), [e['card'] for e in events if e['t']=='evidence'], seen

            q='本月支出多少；上月收入多少'
            text,cards,seen=run(q)
            assert not seen and len(cards)==2 and '1,410.00' in text and '上月' in text
            assert agent.run_agent(cfg,[],q,'compat',1,page)['reply']==text
            assert not cog.compile_batch('本月支出多少；然后删除它',page,1,[],False,False)
            assert not cog.compile_batch(q,dict(page,ids=[12]),1,[],False,False)
            assert not cog.compile_batch(q,page,2,[],False,False)
            assert not cog.compile_batch('全公司本月支出多少；这个账户上月收入多少',page,1,[],False,False)
            assert not cog.compile_batch('；'.join(['本月收入多少']*5),page,1,[],False,False)
            assert not cog.compile_batch(q,page,1,['附件'],False,False)
            assert not cog.compile_batch(q,page,1,[],True,False)
            assert not cog.compile_batch(q,page,1,[],False,True)

            mem.remember('common','差旅','按项目列示')
            mem.remember('common','租金','仅物业费用')
            mem.remember('format','回答','先给结论')
            out=mem.block('上次公干的支出呢')
            assert '按项目列示' in out and '仅物业费用' not in out and '先给结论' in out
            with patch.dict(os.environ,JOURNAL_AGENT_COGNITION='0'):
                assert '按项目列示' not in mem.block('上次公干的支出呢')
                assert cog.enabled() is False
                result,_,seen=run(q,['请补充范围？'])
                assert len(seen)==1

            # 分期数据具有真实同值风险：数字出现在查询结果中，不代表字段正确。
            q='请核对这个账户的三种余额'
            call=('account_balance',{'account_id':10})
            result,_=agent.t_account_balance({'account_id':10})
            cur=result['currency']
            assert result['opening'] != result['balance'] != result['actual_balance']
            fake=f"期初余额 {cur} {result['balance']:.2f}。"
            right=f"期初余额 {cur} {result['opening']:.2f}。"
            text,_,seen=run(q,[call,fake,right])
            assert text==right and len(seen)==3,(q,text)
            text,_,seen=run(q,[call,fake,fake])
            assert '不能给出完整结论' in text and fake not in text
            assert '区分期初' in cog.learned_hints(td)

            # 不把“查了流水”当做“已查了定存与现金盘点”。
            c=cog.Coverage('查定期存款；再查现金盘点')
            assert set(c.goals)=={'cash','deposit'}
            c.observe('list_deposits',{}, {'error':'failed'})
            assert not c.done
            c.observe('list_deposits',{}, {'deposits':[]})
            assert c.check('均为零。')[0]=='coverage' and '现金盘点' in c.check('都查了。')[1]
            c.observe('list_cash_counts',{}, {'cash_counts':[]})
            assert c.check('均为零。')==('','')
            text,_,seen = run('查定期存款；另外查现金盘点',[('list_deposits',{}),'均已核实。','均已核实。'])
            assert '现金盘点' in text and '均已核实' not in text
            with patch.dict(os.environ,JOURNAL_AGENT_COGNITION='0'):
                assert run(q,[call,fake])[0]==fake
            import agent_planner as planner
            current, previous = planner.dates('本月'),planner.dates('上月')
            c=cog.Coverage('本月设备支出；上月材料收入')
            c.observe('query_entries',dict(current,keyword='设备',direction='all'),{'entries':[], 'total':0,'by_currency':{}})
            assert not c.done
            c.observe('query_entries',dict(current,keyword='设备',direction='out'),{'entries':[], 'total':0,'by_currency':{}})
            assert c.done=={0} and c.check('已核实')[0]=='coverage'
            c.observe('query_entries',dict(previous,keyword='材料',direction='in'),{'entries':[], 'total':0,'by_currency':{}})
            assert c.done=={0,1} and not c.check('已核实')[0]
            c=cog.Coverage('本月支出；上月支出')
            c.observe('query_entries',dict(current,direction='out'),{'entries':[], 'total':0,'by_currency':{}})
            assert c.done=={0} and c.check('已核实')[0]=='coverage'
            c.observe('account_balance',{'account_id':10},result)
            for label in ('可用余额','实际可用','实际可用余额','实际余额'):
                assert c.check(f"{label} {cur} {result['balance']:.2f}")[0]=='field'
            for tool,data in [('list_accounts',{'accounts':[dict(result,account_id=10)]}),
                              ('company_summary',{'summaries':[{'company_id':1,'balances':[result]}]})]:
                c=cog.Coverage('')
                c.observe(tool,{},data)
                assert c.check(f"可用余额 {cur} {result['balance']:.2f}")[0]=='field'
                assert c.check(f"可用余额 {cur} {result['actual_balance']:.2f}")[0]==''
            q2='本月设备支出；上月材料收入'
            cq=('query_entries',dict(current,keyword='设备',direction='out'))
            pq=('query_entries',dict(previous,keyword='材料',direction='in'))
            malicious='本月设备支出 MOP 1,000.00，上月材料收入 MOP 1,000.00。'
            corrected,cards,seen=run(q2,[cq,pq,malicious])
            assert corrected.count('1,000.00')==1 and '无匹配流水' in corrected and len(cards)==2
            c=cog.Coverage(q2,page,1)
            for narrow in (dict(status='booked'),dict(company_id=2),dict(account_id=20)):
                a=dict(current,keyword='设备',direction='out',account_id=10,company_id=1)
                c.observe('query_entries',dict(a,**narrow),{'by_currency':{},'total':0})
                assert not c.done
            cnt = Path(td)/'agent_quality_counts.json'
            assert json.loads(cnt.read_text())['field']==2
            private = '不能保存客户、金额或这句话'
            cog.note_failure(td,private)
            ts=[Thread(target=cog.note_failure,args=(td,'missing')) for _ in range(5)]
            for t in ts: t.start()
            for t in ts: t.join()
            obj=json.loads(cnt.read_text())
            assert obj['missing']==5 and not set(obj)-{'missing','number','field','coverage'}
            assert private not in cnt.read_text() and not list(Path(td).glob('.quality-*'))
            assert core.route_intent('只查余额，不要记账')['read_only']
    print('Cognition offline integration passed')


if __name__=='__main__':
    main()
