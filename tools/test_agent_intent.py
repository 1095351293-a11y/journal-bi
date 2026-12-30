"""脱敏的多轮意图回归。仅在临时账本中运行，不调用外部模型。"""
import json
import os
import sys
import tempfile
from datetime import date
from pathlib import Path
from unittest.mock import patch

from test_agent_quality import seed


def main():
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(JOURNAL_DATA_DIR=tmp,NO_BROWSER='1',JOURNAL_AGENT_LEGACY='0')
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
        import app, agent, agent_core as core, agent_perm, agent_planner, agent_write
        assert all(Path(m.DB_PATH).parent==Path(tmp) for m in (app,agent,agent_write))
        page = dict(view='日记账',account=10)
        cfg = dict(model='offline',max_rounds=8)
        today = date.today().isoformat()
        photo = [dict(kind='image',fid='sample',name='example.png')]
        with app.app.test_request_context('/'),patch.object(agent_perm,'current_mode',return_value='full'),\
                patch('urllib.request.urlopen',side_effect=AssertionError('禁止联网')):
            db = app.get_db()
            seed(db)
            def run(q,script=(),sid='test',history=(),atts=(),scope=page):
                seen = []
                steps = iter(script)
                def model(cfg,messages,tools):
                    seen.append({t['function']['name'] for t in tools})
                    step = next(steps,'请确认范围？')
                    if isinstance(step,str):
                        yield 'text',step
                    else:
                        name,args=step
                        yield 'tool',dict(id=str(len(seen)),index=0,function=dict(name=name,arguments=json.dumps(args)))
                events = list(core.run_agent_stream(cfg,sid,history,q,atts=atts,page=scope,company_id=1,model_call=model))
                assert events[-1]['t']=='done',(q,events[-1])
                reply = ''.join(e['d'] for e in events if e['t']=='text')
                return reply,events,seen
            def drafts(events):
                assert not any(e['t']=='receipt' for e in events)
                return [e['proposal'] for e in events if e['t']=='proposal']
            for q in ('如果删除这笔会影响余额吗','怎么把未兑现改成已兑现','昨天删除的流水',
                      '帮我查一下上月有没有重复导入的流水','上次汇款单建好了吗','昨天的款记上了吗',
                      '把刚才的结果改成表格','有没有打标签','为什么你没有按照习惯记账','别动账，检查一下重复项'):
                _,_,seen=run(q,history=[dict(role='user',content='删除上一笔')])
                assert seen and not any(s & agent.WRITE_NAMES for s in seen),(q,seen)
            for q in ('建一个中银汇款单的记录','你能去中银汇款单新建一个记录吗','不要记账，只在中银汇款单新建一个记录',
                      '没有让你记账，我让你在中银汇款单那个票据打印模板那里新建一个记录','再加一个这个'):
                _,_,seen=run(q,history=[dict(role='user',content='新建一张中银汇款单')],atts=photo)
                assert seen[0]&agent.WRITE_NAMES=={'create_print_record'},(q,seen)
            _,_,seen=run('按这个习惯记账',atts=photo)
            assert seen[0]&agent.WRITE_NAMES=={'propose_update_entry','propose_update_entries'}
            _,_,seen=run('给这几笔打上已核对标签')
            assert seen[0]&agent.WRITE_NAMES=={'propose_update_entry','propose_update_entries'}

            item = dict(date=today,description='交通费报销',amount=23.45,direction='out')
            batch = lambda entries: ('propose_import',dict(account_id=10,entries=entries))
            three = [dict(item,amount=n) for n in (10,20,30)]
            for rows in (three[:2],three[:2]+[dict(item,date='invalid')]):
                msg,events,seen=run('记三笔账',[batch(rows),'已写入。'],sid='incomplete',atts=photo)
                assert not drafts(events) and '未写入' in msg and seen[0]&agent.WRITE_NAMES=={'propose_import'},msg
            msg,events,_=run('记三笔账',[batch(three)],sid='three',atts=photo)
            assert len(drafts(events)[0]['items'])==3 and '待确认' in msg
            q = '还有一个给小王的车费及快递费报销，23.45，记基本户'
            run(q,['请确认记账日期？'],sid='extra')
            history = [dict(role='user',content=q),dict(role='assistant',content='请确认记账日期？')]
            call = ('propose_entry',dict(item,account_id=10))
            msg,events,seen=run('今天',[call,'已写入。'],sid='extra',history=history)
            assert seen[0]&agent.WRITE_NAMES=={'propose_entry'} and drafts(events)[0]['items'][0]['date']==today,(msg,seen)
            run(q,['请确认日期？'],sid='switch')
            _,_,seen=run('今天',sid='switch',scope=dict(page,account=11))
            assert not seen[0]&agent.WRITE_NAMES
            q='把设备这笔费用归到乙项目名下'
            plan=('plan_task',dict(goals=['edit_draft'],quote='归到乙项目名下'))
            query=('query_entries',dict(keyword='设备'))
            edit=('propose_update_entry',dict(entry_id=1,project='乙'))
            msg,events,seen=run(q,[plan,query,edit,'已改好。'],sid='draft')
            assert 'plan_task' in seen[0] and not seen[0]&agent.WRITE_NAMES
            assert len(drafts(events))==1 and '确认' in msg
            assert not drafts(run(q,[plan,edit],sid='missing-id')[1])
            assert not drafts(run('只查摘要',[plan,edit],sid='readonly')[1])
            _,events,_=run('帮我看看能动用多少，顺带查一下存单',[
                ('plan_task',dict(goals=['balance','deposits'],quote='能动用多少')),
                ('account_balance',dict(account_id=10)),'都查过了。',
                ('list_deposits',{}),'已核实。'])
            assert [e['checked'] for e in events if e['t']=='plan']==[[],[0],[0,1]]
            assert any(e.get('name')=='核对查询结果' for e in events)
            previous=agent_planner.dates('上月')
            db.executemany('INSERT INTO entries(account_id,date,party,description,debit) VALUES(?,?,?,?,?)',[
                (10,previous['date_from'],'甲','收甲物业费',18),(10,previous['date_from'],'乙','收乙物业费',10),
                (10,today,'甲','网银入账',20),(10,today,'丙','网银入账',50)])
            db.commit()
            q='基本户本月记账帮我按照上月传统记账'
            msg,events,seen=run(q,sid='align',scope=dict(page,account=11))
            assert not seen and len(drafts(events)[0]['items'])==1 and '没有补记' in msg,(msg,seen)
            assert drafts(events)[0]['items'][0]['after']==dict(description='收甲物业费')
            msg,events,seen=run('基本户按上月习惯匹配',sid='continue')
            assert not seen and not drafts(events)
            run('自己匹配',sid='continue')
            assert '跳过' in run('先不管',sid='continue')[0]
            assert len(drafts(run('其他的修改啊',sid='continue')[1])[0]['items'])==1
            msg,events,seen=run('就是网银入账那里都改成收xx社保公积金等',sid='pattern')
            assert {i['after']['description'] for i in drafts(events)[0]['items']}=={'收甲社保公积金等','收丙社保公积金等'}
            with patch.object(agent_perm,'current_mode',return_value='readonly'):
                assert not drafts(run(q,sid='blocked')[1])
            assert db.execute('select count(*) from entries').fetchone()[0]==10
            assert db.execute("select count(*) from entries where description='网银入账'").fetchone()[0]==2
            import agent_matching
            def row(amount,description):
                return dict(party='甲方',currency='MOP',debit_in=0,credit_out=amount,description=description)
            group=[row(30,'付款'),row(40,'付款')]
            assert len(list(agent_matching._matches(group,[row(10,'费用'),row(20,'费用')])))==2
            assert not list(agent_matching._matches(group,[row(10,'采购'),row(20,'运费')]))
            assert not list(agent_matching._matches(group,[dict(row(30,'费用'),party='乙方')]))
            print('Agent intent checks passed')


if __name__=='__main__':
    main()
