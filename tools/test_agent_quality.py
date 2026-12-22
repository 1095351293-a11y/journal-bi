"""临时账本 + 模拟模型，覆盖 Agent 查询、写入、审核、撤销与简短回复。"""
import json
import os
import sys
import tempfile
from datetime import date
from pathlib import Path
from unittest.mock import patch


def seed(db):
    today = date.today()
    day = today.isoformat()
    db.executemany('INSERT INTO companies(id,name) VALUES(?,?)', [(1,'甲公司'), (2,'乙公司')])
    db.executemany('INSERT INTO accounts(id,company_id,name,currency) VALUES(?,?,?,?)',
                   [(10,1,'基本户','MOP'), (11,1,'港币户','HKD'), (20,2,'基本户','MOP')])
    db.executemany('INSERT INTO entries(account_id,date,description,credit,pending) VALUES(?,?,?,?,?)',
                   [(10,day,'设备',1000,0), (10,day,'餐费',10,0), (10,day,'租金',400,1),
                    (10,f'{today.year-1}-12-05','运费',200,0),
                    (11,day,'设备',500,0), (20,day,'设备',25,0)])
    db.commit()


def main():
    with tempfile.TemporaryDirectory() as d:
        os.environ.update(JOURNAL_DATA_DIR=d, NO_BROWSER='1')
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        import app
        import agent
        import agent_core as core
        import agent_write as write
        import agent_perm
        import agent_skill
        import desk_context
        assert all(Path(x.DB_PATH).parent == Path(d) for x in (app, agent, write))
        app.init_db()
        cfg = dict(model='offline', base_url='http://127.0.0.1', max_rounds=5)
        page = dict(view='日记账', account=10, company=1)
        today = date.today().isoformat()
        month = desk_context._period('本月')
        scope = dict(month, account_id=10)
        entry = dict(account_id=10, amount=16.5, direction='out', date=today, description='文具')
        with app.app.test_request_context('/api/agent/chat/stream'), \
                patch.object(agent_perm, 'current_mode', return_value='full'), \
                patch('urllib.request.urlopen', side_effect=AssertionError('禁止联网')):
            db = app.get_db()
            seed(db)

            def run(q, calls=(), answer='查询完成。'):
                todo = iter(calls)
                def model(cfg, messages, tools):
                    yield 'think', '内部内容'
                    call = next(todo, None)
                    if not call:
                        yield 'text', answer
                        return
                    yield 'text', '过渡语'
                    name, args = call
                    raw = args if isinstance(args, str) else json.dumps(args)
                    yield 'tool', dict(id='t'+str(len(messages)), index=0,
                                       function=dict(name=name, arguments=raw))
                ev = list(core.run_agent_stream(cfg, 's', [], q, company_id=1, page=page, model_call=model))
                assert ev[-1]['t'] == 'done' and not any(e['t']=='think' for e in ev), ev
                msg = ''.join(e['d'] for e in ev if e['t']=='text')
                assert '过渡语' not in msg
                return msg, ev

            msg, ev = run('你能查一下本月支出吗？')
            assert ev[-1]['turns']==0 and '1,410.00' in msg and '含 1 笔' in msg, msg
            msg, ev = run('本月已入账支出多少')
            assert ev[-1]['turns']==0 and '1,010.00' in msg and '2 笔' in msg, msg
            assert '实际可用' in run('余额多少')[0]
            assert desk_context.quick_read('本月支出多少', dict(page,ids=[2]), 1) is None
            data, ls = agent.t_query_entries(dict(scope, keyword='运费'))
            assert not data['total'] and not ls and not data['entries']
            data, _ = agent.t_query_entries(dict(month,company_id=1))
            assert data['sum_out'] is None and data['by_currency']['HKD']['out']==500
            assert agent.t_query_entries(dict(month,sort_by='amount'))[0].get('error')
            args = dict(scope, status='booked',direction='out',sort_by='amount',limit=1)
            first = agent.t_query_entries(args)[0]
            assert first['entries'][0]['credit_out']==1000 and first['next_offset']==1
            assert agent.t_query_entries(dict(args,offset=1))[0]['entries'][0]['credit_out']==10
            agg = agent.t_aggregate_entries(dict(month,group_by='account',status='booked'))[0]
            assert {r['account_id']:r['out'] for r in agg['rows']} == {10:1010,11:500,20:25}
            flows = agent.t_company_summary(dict(month,company_id=1,status='booked'))[0]['summaries'][0]['flows']
            assert {r['currency']:r['out'] for r in flows}=={'MOP':1010,'HKD':500}
            more = json.loads(core.model_result(dict(entries=first['entries']*80,offset=5)))
            assert more['truncated'] and more['next_offset']==5+len(more['entries'])
            _, events = run('本月已入账支出最多的五笔是哪些？',
                            [('query_entries',dict(direction='out',sort_by='amount'))])
            proof = next(e['card'] for e in events if e['t']=='evidence')
            assert proof['args']['account_id']==10 and proof['result']['sum_out']==1010
            msg, ev = run('记一笔文具费',[('propose_entry',entry)])
            assert '金额' in msg and not any(e['t'] in ('receipt','proposal') for e in ev)
            for q, args in [('只查余额不要记账',entry),('记一笔文具费16.5元','{"amount":'),('新增一笔',dict(entry,direction=''))]:
                _, ev = run(q,[('propose_entry',args)])
                assert any(e.get('ok') is False for e in ev) and not any(e['t']=='receipt' for e in ev)
            assert not write.w_propose_entry(dict(entry,account_id=None,account='基本户'))[0].get('ok')
            assert not core.route_intent('只核对，不要记账',has_atts=True).get('write')
            msg, ev = run('记一笔文具费16.5元',[('propose_entry',entry)]*2, '已记账。' * 80)
            cards = [e['card'] for e in ev if e['t']=='receipt']
            assert len(cards)==1 and msg=='已记账 1 笔。', (ev,msg)
            assert db.execute('SELECT COUNT(*) FROM entries').fetchone()[0]==7
            card = cards[0]
            assert card['items'][0]['amount']==16.5 and card['items'][0]['date']==today
            db.execute("UPDATE entries SET note='后来修改' WHERE id=?", (card['items'][0]['id'],))
            db.commit()
            assert write.undo_write(card['result']['wid'])[1]==409
            with patch.object(agent_perm,'current_mode',return_value='ask'):
                res = core.run_tool('manage_tag',dict(action='create',name='模拟标签',__approved=True),'s')[0]
                assert res['pending_approval'] and not db.execute("SELECT id FROM tags WHERE name='模拟标签'").fetchone()
                assert write.apply_proposal(res['pid'],ack=True)[0]['ok']
                assert db.execute("SELECT id FROM tags WHERE name='模拟标签'").fetchone()
                msg, ev = run('记一笔停车费16.5元',[('propose_entry',dict(entry,description='停车费'))], '已写入')
                draft = next(e['proposal'] for e in ev if e['t']=='proposal')
                assert '已写入' not in msg and not any(e['t']=='receipt' for e in ev)
                payload, status = write.apply_proposal(draft['pid'],edits={'0':dict(amount=18,direction='out')})
                assert status==200 and payload['receipt']['items'][0]['amount']==18, payload
                assert write.undo_write(payload['wid'])[1]==200
            statement = [['日期','金额','收付标志'],[today,26,'Credit'],[today,30,'Debit'],
                         [today,34,'贷'],[today,35,'借'],[today,36,'未知']]
            with patch('agent_files.load_att',return_value={'ext':'csv'}), patch.object(write,'_read_table',return_value=statement):
                draft = write.w_import_file(dict(account_id=10,fid='demo'))[0]
                assert (draft.get('total_in'),draft.get('total_out')) == (60,65) and draft['bad'], draft
            with patch.object(agent_perm,'current_mode',return_value='readonly'):
                assert core.run_tool('propose_entry',entry,'s')[0].get('error')
            skill = dict(id='fake',steps=[dict(tool='propose_entry',args=dict(entry,description='水费'))])
            ui = agent_skill.run(skill,{},'s')[0]['__ui']
            assert ui['events'][0]['receipt']['items'][0]['description']=='水费'
            print('Agent quality checks passed')


if __name__ == '__main__':
    main()
