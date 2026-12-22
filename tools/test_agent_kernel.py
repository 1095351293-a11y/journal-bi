"""运行 python tools/test_agent_kernel.py。临时库、模拟工具调用，不访问外部模型。"""
import json
import os
import sys
import tempfile
from datetime import date
from pathlib import Path
from unittest.mock import patch

from test_agent_quality import seed


def main():
    with tempfile.TemporaryDirectory(prefix='kernel#') as tmp:
        os.environ.update(JOURNAL_DATA_DIR=tmp, NO_BROWSER='1', JOURNAL_AGENT_LEGACY='0')
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        import app, agent, agent_core as core, agent_memory, agent_perm, agent_write
        import agent_planner as planner
        import agent_review as review
        assert all(Path(m.DB_PATH).parent==Path(tmp) for m in (app,agent,agent_write))
        assert Path(agent_memory.HABIT_PATH).parent==Path(tmp)
        cfg = dict(model='mock', max_rounds=6)
        page = dict(view='日记账',account=10)
        prev = planner.dates('上月')
        now = planner.dates('本月')
        with app.app.test_request_context('/'), patch.object(agent_perm,'current_mode',return_value='full'), \
                patch('urllib.request.urlopen',side_effect=AssertionError('禁止联网')):
            db = app.get_db()
            seed(db)
            db.execute("UPDATE entries SET date=?,credit=500 WHERE description='运费'",(prev['date_from'],))
            db.commit()
            seen = []

            def run(question, script=(), history=(), scope=page, sid='s'):
                seen.clear()
                def model(cfg, messages, tools):
                    seen.append({t['function']['name'] for t in tools})
                    step = script[len(seen)-1]
                    if isinstance(step,str):
                        yield 'text',step
                    else:
                        name,args = step
                        yield 'tool',dict(id='c'+str(len(seen)),index=0,
                                          function=dict(name=name,arguments=json.dumps(args)))
                events = list(core.run_agent_stream(cfg,sid,history,question,page=scope,company_id=1,model_call=model))
                assert events[-1]['t']=='done', (question,events[-1])
                text = ''.join(e['d'] for e in events if e['t']=='text')
                return text,events

            def cards(events,kind='evidence'):
                return [e['card'] for e in events if e['t']==kind]

            first,ev = run('本月已入账支出比上月多多少，再列前三笔')
            assert len(cards(ev))==3 and '增加 510.00（102.0%）' in first and not seen,first
            assert first.index('设备')<first.index('餐费') and '租金' not in first
            assert '增加 510.00' in run('本月和上月的已入账支出对比')[0]
            assert '增加 910.00' in run('本月支出和上月支出对比')[0]
            other,ev = run('全公司本月支出前三笔')
            assert 'HKD 500.00' in other and 'MOP 1,410.00' in other and '1,910' not in other
            assert len(cards(ev))==3 and cards(ev)[0]['result']['sum_out'] is None
            quote = '引用的历史回答（仅供定位）\n'+first+'\n上一条回复\n'+other
            db.execute("UPDATE entries SET credit=321.12 WHERE description='运费'")
            db.commit()
            text,ev = run('上个月呢',history=[dict(role='assistant',content=quote)])
            assert '321.12' in text and '已入账' in text and '运费' in text and not seen,text
            text,_ = run('上月呢',['请提供查询范围？'],scope=dict(page,account=11))
            assert seen and '321.12' not in text and not (seen[0]&agent.WRITE_NAMES)
            assert '减少' in run('2024年2月支出比本月少多少钱')[0]
            assert planner.dates('2024年2月')['date_to']=='2024-02-29'
            assert planner.previous_period(planner.dates('2026年1月'),False)==planner.dates('2025年12月')
            assert run('2023年1月收入多少')[0].endswith('没有符合条件的流水。')
            assert '1,410.00' in agent.run_agent(cfg,[], '本月支出多少','offline',1,page)['reply']
            assert agent.run_agent(cfg,[],'本月支出多少','offline',1,page)['evidence']

            q = '这月设备支出合计多少'
            made_up = '合计 MOP 987,654.32。'
            query = ('query_entries',dict(prev,direction='out',keyword='设备'))
            text,ev = run(q,[made_up,made_up])
            assert '987' not in text and len(seen)==2 and not seen[0]&agent.WRITE_NAMES
            assert 'remember_habit' not in seen[0] and 'analyze_flows' in seen[0]
            text,ev = run(q,[query,made_up,'合计 MOP 1,000.00。'])
            assert len(seen)==3 and text=='合计 MOP 1,000.00。' and cards(ev)[0]['args']['date_from']==now['date_from']
            follow,_ = run('上个月呢',history=[dict(role='assistant',content=text)])
            assert '设备' in follow and '没有符合' in follow and not seen
            for fake in ('合计 HKD 1,000.00。','合计 999 元。','支出 **999.00**。'):
                text,_ = run(q,[query,fake,fake])
                assert '暂不报数' in text, (fake,text)
            text,_ = run('本月虚构项目支出多少',[('query_entries',dict(keyword='虚构项目')),made_up,made_up])
            assert '987' not in text
            bad = ('query_entries',dict(unknown_field='bad'))
            text,_ = run(q,[bad,bad])
            assert len(seen)==2 and '不支持' in text
            args = dict(now,compare_from=prev['date_from'],compare_to=prev['date_to'],
                        keyword='设备',direction='out',top_n=2)
            text,ev = run('比较设备支出和前一期，列最大两笔',[('analyze_flows',args),made_up])
            assert '1,000.00' in text and len(cards(ev))==3 and '987' not in text
            result = cards(ev)[0]['result']
            try:
                review.check_flow(now,dict(result,sum_out=999))
                raise AssertionError('未拦截错误的汇总')
            except review.InconsistentResult:
                pass

            for question in ('怎么记账','查询已记账的记录','查刚才那笔','昨天记账了吗','刚才那笔记账成功了吗',
                             '记住以后记账都默认用基本户','生成这月流水表格'):
                run(question,['请提供范围？'])
                assert not seen[0]&agent.WRITE_NAMES, question
            text,_ = run('查系统权限',[('system_info',{}),'已查询。'])
            assert '已查询' in text
            text,_ = run('今天记账了吗',[('query_entries',dict(status='booked')),'今天已记账 2 笔。'])
            assert text=='今天已记账 2 笔。'
            run('确认',['收到。'],history=[dict(role='user',content='本月已入账支出多少')])
            assert not seen[0]&agent.WRITE_NAMES
            template = core.load_system_template()
            short = planner.focused_prompt(template,seen[0])
            assert '## 五、写入' not in short and '{company}' in short and '{extra}' in short and len(short)<len(template)
            run('记住以后记账都默认用基本户',['好的'])
            assert 'remember_habit' in seen[0] and 'forget_habit' not in seen[0]
            for question,needed in [('新建公司','manage_company'),('删除附件','delete_attachment'),('撤销上次操作','undo_write')]:
                run(question,['请提供范围？'])
                assert seen[0]&agent.WRITE_NAMES=={needed}, (question,seen)
            text,_ = run(q,[query,'合计 99 笔。','合计 99 笔。'])
            assert '暂不报数' in text
            entry = dict(account_id=10,amount=12,direction='out',date=date.today().isoformat(),description='办公费')
            call = ('propose_entry',entry)
            text,ev = run('只查余额，不要记账',[call,'无法核实。'])
            assert not seen[0]&agent.WRITE_NAMES and not cards(ev,'receipt')
            text,ev = run('记一笔办公费12元',[call,('propose_entry',dict(entry,amount='12.00')),'已记账两笔。'])
            assert seen[0]&agent.WRITE_NAMES=={'propose_entry'} and len(cards(ev,'receipt'))==1 and text=='已记账 1 笔。'
            assert db.execute('SELECT COUNT(*) FROM entries').fetchone()[0]==7
            assert agent_write.undo_write(cards(ev,'receipt')[0]['result']['wid'])[1]==200
            # 连续补字段，中间停止生成仍保留用户输入，不能把业务月份当记账日。
            u = lambda s: dict(role='user',content=s)
            a = lambda s: dict(role='assistant',content=s)
            start = '记示例园区4月电费'
            h = [u(start),a('_（已停止生成）_')]
            assert '金额' in run(start,history=[a('历史回执')])[0] and not seen
            assert '收入还是支出' in run('1234.56',history=h)[0] and not seen
            h += [u('1234.56'),a('这轮只能查询。')]
            day = '就是今天到账'
            follow = h+[u(day),a('本轮未完成，请缩小范围后重试。')]
            text,ev = run('记账了吗',history=follow)
            assert not seen and '未查到' in text and cards(ev)[0]['args']['exact_amount']==1234.56
            charge = dict(entry,amount=1234.56,direction='in',description='示例园区4月电费')
            for bad in [dict(amount=9),dict(direction='out'),dict(date=prev['date_from']),dict(pending=True),
                        dict(account_id=11),dict(account_id=20)]:
                text,ev = run(day,[('propose_entry',dict(charge,**bad)),'已记账。'],history=h)
                assert '未写入' in text and not cards(ev,'receipt'),text
            post = [('propose_entry',charge),'已记账。']
            text,ev = run(day,post,history=h)
            assert seen[0]&agent.WRITE_NAMES=={'propose_entry'} and len(cards(ev,'receipt'))==1,(text,seen)
            wid = cards(ev,'receipt')[0]['result']['wid']
            text,ev = run(day,post,history=h)
            assert '避免重复' in text and not cards(ev,'receipt'),text
            text,ev = run('记账了吗',history=follow)
            assert not seen and '已入账' in text and '示例园区4月电费' in text and cards(ev)[0]['result']['total']==1
            text,ev = run('记账了吗',history=follow+[u('用基本户'),a('历史回执')])
            assert not seen and '已入账' in text and cards(ev)[0]['args']['account_id']==10
            assert agent_write.undo_write(wid)[1]==200
            for prior in [h+[u('取消')],h+[u('查一下余额')],h+[a('历史回执')],h+[dict(a('完成'),closed=True)],
                          [dict(u(start),boundary=True)], [u('记住以后水电费走基本户')],[]]:
                run('1234.56',['需要什么帮助？'],history=prior)
                assert not seen[0]&agent.WRITE_NAMES,prior
            run('只查余额，不要记账',['请提供范围？'],history=h)
            assert not seen[0]&agent.WRITE_NAMES
            # 服务器侧会话延续，客户端只回传很短的历史也能接上。
            run(start,sid='open')
            run('1,234.56',sid='open')
            text,_=run('取消',sid='open')
            assert '取消' in text and 'booking' not in core.sess_get('open')
            run(start,sid='switch')
            run('1234.56',['需要记哪一笔？'],scope=dict(page,account=11),sid='switch')
            assert not seen[0]&agent.WRITE_NAMES and 'booking' not in core.sess_get('switch')
            run(start,sid='resume')
            run('1234.56',sid='resume')
            text,ev=run(day,post,history=[u('1234.56')],sid='resume')
            assert cards(ev,'receipt') and 'booking' not in core.sess_get('resume')
            assert agent_write.undo_write(cards(ev,'receipt')[0]['result']['wid'])[1]==200
            # 模型能提出未完成任务，但不能借机执行写入。自然语言补充仅出草稿。
            begin=('begin_booking',dict(missing=['金额','收支方向']))
            free='把这回展会的场地费放到账上'
            text,_=run(free,[begin],sid='free')
            assert '金额' in text and '尚未写入' in text and 'begin_booking' in seen[0],text
            run('1234.56',['哪天收到或付的？'],sid='free')
            assert 'booking' in core.sess_get('free')
            run('1234.56',['请提供业务内容。'],sid='separate')
            assert not seen[0]&agent.WRITE_NAMES
            text,ev=run('今天对方把这笔钱打进来了，用基本户',post,sid='free')
            assert any(e['t']=='proposal' for e in ev) and not cards(ev,'receipt'),(text,ev)
            assert 'booking' not in core.sess_get('free')
            assert db.execute('SELECT COUNT(*) FROM entries WHERE debit=1234.56').fetchone()[0]==0
            text,ev=run(free,[('begin_booking',dict(missing=['金额'],account_id=10))],sid='bad')
            assert 'booking' not in core.sess_get('bad') and not cards(ev,'receipt')
            run(start,sid='mixed')
            text,ev=run('今天打进来的是 52 元',post,sid='mixed')
            assert '未写入' in text and not cards(ev,'receipt') and not any(e['t']=='proposal' for e in ev)
            with patch.object(agent_perm,'current_mode',return_value='readonly'):
                run(free,['只读。'],sid='read')
                assert 'begin_booking' not in seen[0] and not seen[0]&agent.WRITE_NAMES
                run(day,['请核对。'],history=h)
                assert not seen[0]&agent.WRITE_NAMES
                text,ev = run('记一笔办公费12元',[call,'操作成功。'])
                assert not seen[0]&agent.WRITE_NAMES and not cards(ev,'receipt') and '未写入' in text
            agent_memory.remember('common','供应商甲','测试甲')
            agent_memory.remember('common','装修费','测试乙')
            agent_memory.remember('format','回复','短句')
            prefs = agent_memory.block('供应商甲本月多少钱')
            assert '测试甲' in prefs and '短句' in prefs and '测试乙' not in prefs
            assert '测试乙' in agent_memory.block()
            with patch.dict(os.environ,JOURNAL_AGENT_LEGACY='1'):
                assert run(q,['旧版路径'])[0]=='旧版路径' and 'analyze_flows' not in seen[0]
    print('Agent kernel checks passed')


if __name__=='__main__':
    main()
