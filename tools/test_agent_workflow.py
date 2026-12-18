"""只用合成库/模拟模型，验证完整预览→确认→执行与各拒绝路径。"""
import copy
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch
from test_agent_quality import seed


def main():
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(JOURNAL_DATA_DIR=tmp,NO_BROWSER='1',JOURNAL_PORT='8766',JOURNAL_AGENT_WORKFLOW='1')
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
        import app,agent,agent_core as core,agent_workflow as w,agent_planner as pl
        from agent_casebook import Casebook,RULES
        page={'view':'日记账','account':10}
        cfg={'model':'offline','max_rounds':5}
        with app.app.test_request_context('/'),patch('urllib.request.urlopen',side_effect=AssertionError('no network')):
            db=app.get_db();seed(db)
            now,prev=pl.dates('本月'),pl.dates('上月')
            def read(i,tool,args):return dict(id=i,op='read',tool=tool,args=args)
            def prog(nodes,outs):return dict(nodes=nodes,outputs=outs)
            a=read('now','query_entries',now); b=read('before','query_entries',prev)
            graph=prog([a,b,dict(id='delta',op='delta',inputs=['now','before'],field='out')],['delta'])
            def run(text,sid='u',p=page,script=(),history=()):
                steps=iter(script); calls=[]
                def model(cfg,messages,tools):
                    calls.append({t['function']['name'] for t in tools})
                    obj=next(steps)
                    yield 'tool',{'index':0,'id':'c','function':{'name':'propose_read_workflow','arguments':json.dumps(obj)}}
                es=list(core.run_agent_stream(cfg,sid,history,text,company_id=1,page=p,model_call=model))
                assert es[-1]['t']=='done',(text,es[-1])
                return ''.join(e['d'] for e in es if e['t']=='text'),[e for e in es if e['t']=='evidence'],calls
            t,cards,calls=run('请制定只读方案，比较本月和上月支出',script=[graph])
            assert not cards and calls==[{'propose_read_workflow'}] and '尚未查询' in t and '账户编号=10' in t,t
            token=re.search(r'确认只读方案 ([a-f0-9]{10})',t)[0]
            assert '有效' in run(token,'else')[0]
            answer,cards,calls=run(token)
            assert not calls and len(cards)==2 and 'MOP 1,410.00' in answer and 'HKD' not in answer,answer
            assert '有效' in run(token)[0]
            proposed,_,offered=run('这月设备支出合计多少',script=[graph])
            assert '尚未查询' in proposed and len(offered)==1 and 'propose_read_workflow' in offered[0]
            assert not offered[0]&agent.WRITE_NAMES
            # 不凭一条不相关的成功把无关错误提升为经验。
            assert not Casebook(tmp).hints('account',['query','compare'])
            invalid=prog([read('bad','set_exchange_rates',{})],['bad'])
            for k in range(2):
                t,_,calls=run('请制定只读方案，比较两期支出',script=[invalid,graph])
                assert len(calls)==2 and '尚未查询' in t
                token=re.search(r'确认只读方案 ([a-f0-9]{10})',t)[0]
                run(token)
            assert RULES['schema'][1] in Casebook(tmp).hints('account',['query','compare'])
            t,_,_=run('生成只读方案，比较两期',script=[graph]); token=re.search(r'确认只读方案 ([a-f0-9]{10})',t)[0]
            assert '范围变化' in run(token,p=dict(page,account=11))[0]
            assert '有效' in run(token)[0]
            caps=w.catalog(core.pick_tools(set(w.ACTIONS),False),agent.WRITE_NAMES)
            val=lambda g: w.validate(g,caps,page,1,lambda i:1 if i in (10,11) else 2)
            for bad in (prog([read('n','run_script',{})],['n']), prog([read('n','query_entries',dict(account_id=20))],['n']),
                        prog([read('n','query_entries',dict(__approved=True))],['n']), prog([dict(id='n',op='collect',inputs=['n'])],['n']),
                        prog([a,b],['now']), prog([dict(a,args=dict(now,currency='MOP')),b,graph['nodes'][2]],['delta']),
                        prog([a,dict(b,args=now),graph['nodes'][2]],['delta']),prog([read('n','query_entries',{'date_from':'2026-12-15'})],['n'])):
                try:val(bad)
                except (ValueError,TypeError):pass
                else:raise AssertionError(bad)
            g=val(graph); state={}; t=w.preview(state,g,'p',now=1)
            token=re.search(r'确认只读方案 ([a-f0-9]{10})',t)[0]
            assert w.take(state,token,'p',now=301)[1] is None
            rec=[]
            def transient(n,args):
                rec.append((n,dict(args)))
                return {'error':'database is locked'} if len(rec)==1 else agent.TOOL_IMPL[n](args)[0]
            answer,_,stat=w.execute(g,transient);assert stat['calls']==3 and stat['recovered'] and rec[0]==rec[1] and '1,410.00' in answer
            rec.clear()
            answer,_,stat=w.execute(g,transient,budget=1);assert stat['calls']==1 and '未得出结论' in answer and '1,410' not in answer
            cancelled=[]
            def stop():
                if cancelled:raise RuntimeError('cancelled')
            def ran(name,args):cancelled.append(1);return agent.TOOL_IMPL[name](args)[0]
            try:w.execute(g,ran,stop)
            except RuntimeError:pass
            else:raise AssertionError('cancellation ignored')
            assert len(cancelled)==1
            # 同一能力目录可根据定期存款是否存在，决定是否读取公司级盘点。
            other=prog([read('d','list_deposits',{}),dict(read('cash','list_cash_counts',{}),when={'node':'d','state':'empty'})],['d','cash'])
            v=w.validate(other,caps,{'view':'概览'},1,lambda x:1)
            t,ev,st=w.execute(v,lambda n,a:agent.TOOL_IMPL[n](a)[0]);assert st['calls']==2 and len(ev)==2
            # 条件为假不是执行失败，不记纠错案例，不输出部分合计。
            other['nodes'][1]['when']['state']='nonempty'
            other['nodes'].append(dict(id='result',op='collect',inputs=['d','cash']))
            other['outputs']=['result']
            v=w.validate(other,caps,{'view':'概览'},1,lambda x:1)
            t,ev,st=w.execute(v,lambda n,a:agent.TOOL_IMPL[n](a)[0])
            assert st['calls']==1 and st['errors']==0 and st['skipped']==1 and not st['issues'] and '跳过' in t
            state={}
            w.case_record(tmp,state,'p',page,1,['query'],'scope')
            assert '先' in w.case_command('确认采纳这条纠错建议',tmp,state,'p')
            assert '建议' in w.case_command('查看纠错经验',tmp,state,'p')
            assert '已采纳' in w.case_command('确认采纳这条纠错建议',tmp,state,'p')
            assert RULES['scope'][1] in Casebook(tmp).hints('account',['query'])
            assert '建议' in w.case_command('查看纠错经验',tmp,state,'p')
            assert '已撤回' in w.case_command('确认撤回这条纠错建议',tmp,state,'p')
            assert RULES['scope'][1] not in Casebook(tmp).hints('account',['query'])
    print('Workflow integration passed')


if __name__=='__main__':main()
