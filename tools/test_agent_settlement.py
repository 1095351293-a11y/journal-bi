"""助手改账回归。独立临时库和模拟模型响应，不访问外部网络。"""
import io
import json
import os
from pathlib import Path
import ssl
import sys
import tempfile
import urllib.error
from unittest.mock import patch


def main():
    with tempfile.TemporaryDirectory() as d:
        os.environ.update(JOURNAL_DATA_DIR=d, NO_BROWSER='1')
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        import app
        import agent
        import agent_core as core
        import agent_perm

        assert Path(app.DB_PATH).parent == Path(d)
        app.init_db()
        cfg = dict(model='test', base_url='http://127.0.0.1', max_rounds=3)
        ambiguous = '港币账户12月的工资全部变成兑换，日期改为12-14'
        request = ambiguous.replace('兑换', '已兑现')
        assert core.route_intent(ambiguous)['mode'] == 'direct'
        assert '本次没有改账' in agent.run_agent(cfg, [], ambiguous)['reply']
        assert not agent.settlement_question('把这笔流水的摘要改为兑换')
        assert not agent.settlement_question('港币兑换人民币，按当天汇率')
        args = dict(entry_ids=[1, 2], pending=False, date='12-14')
        call = dict(id='c1', function=dict(name='propose_update_entries', arguments=json.dumps(args)))
        stream = b'data: ' + json.dumps(dict(choices=[dict(delta=dict(tool_calls=[call]))])).encode() + b'\n'
        end = b'data: [DONE]\n'
        eof = urllib.error.URLError(ssl.SSLEOFError('UNEXPECTED_EOF_WHILE_READING'))
        with app.app.test_request_context('/api/agent/chat/stream'), \
                patch.object(agent_perm, 'current_mode', return_value='full'), \
                patch('time.sleep'), patch('urllib.request.urlopen') as send:
            db = app.get_db()
            db.execute("insert into companies(id,name) values(1,'测试')")
            db.execute("insert into accounts(id,company_id,name) values(1,1,'测试')")
            db.executemany("insert into entries(account_id,date,description,credit,pending) "
                           "values(1,'2025-12-16',?,?,1)", [('11月薪金', 1), ('工资', 2), ('租金', 3)])
            db.commit()

            def run():
                return list(core.run_agent_stream(cfg, 'test', [], request, company_id=1))

            def state():
                return [tuple(r) for r in db.execute(
                    'select date,pending,description,credit from entries order by id')]

            original = state()
            for bad in [dict(args, description='兑换'), dict(args, amount=9),
                        dict(args, pending='false'), dict(args, entry_ids=[1, 3]),
                        dict(args, date='12-13'), dict(entry_ids=[1, 2], pending=False)]:
                res = core.run_tool('propose_update_entries', bad, 'test', request)[0]
                assert res.get('error'), res
            single = dict(entry_id=1, date='12-14', description='兑换', __user_text='改摘要')
            assert core.run_tool('propose_update_entry', single, 'test', request)[0].get('error')
            assert core.run_tool('propose_update_entry', dict(entry_id=1, date='12-14'),
                                 'test', '日期改为12-14')[0].get('error')
            send.side_effect = [eof, TimeoutError(), io.BytesIO(b'{"choices":[]}')]
            assert agent.llm_chat(cfg, []) == {'choices': []} and send.call_count == 3
            send.side_effect = [urllib.error.HTTPError('local', 401, 'test', {}, io.BytesIO())]
            try:
                list(core.llm_stream(cfg, []))
                raise AssertionError('HTTP 401 should fail')
            except RuntimeError as exc:
                assert '401' in str(exc) and send.call_count == 4
            send.side_effect = [io.BytesIO(stream)]
            assert run()[-1]['t'] == 'error' and state() == original
            with patch.object(agent_perm, 'current_mode', return_value='confirm'):
                send.side_effect = [io.BytesIO(stream + end), eof, eof, eof]
                events = run()
                assert any(e['t'] == 'proposal' for e in events), events
                assert all(e['t'] != 'refresh' for e in events) and state() == original
            send.side_effect = [eof, io.BytesIO(stream + end), eof, eof, eof]
            events = run()
            assert events[-1]['t'] == 'error' and '已写入 2 笔' in events[-1]['msg'], events
            assert sum(e['t'] == 'refresh' for e in events) == 1
            assert state() == [('2025-12-14', 0, '11月薪金', 1), ('2025-12-14', 0, '工资', 2), original[2]]
            assert core.run_tool('propose_update_entries', args, 'test', request)[0]['no_change']
            assert len(Path(d, 'agent_writes.jsonl').read_text(encoding='utf8').splitlines()) == 1
            db.execute("update entries set pending=1, date='2025-12-16' where id in (1,2)")
            db.commit()
            response = b'data: {"choices":[{"delta":{"content":"OK"},"finish_reason":"stop"}]}\n'
            send.side_effect = [io.BytesIO(stream + end), io.BytesIO(response)]
            events = run()
            assert any('2025-12-14 已入账 2 笔' in e.get('d', '') for e in events)
            assert events[-1]['t'] == 'done'
        print('Agent settlement and connection checks passed')


if __name__ == '__main__':
    main()
