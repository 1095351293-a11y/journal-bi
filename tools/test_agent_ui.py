"""用临时账本跑 Agent 界面测试。需 Node、puppeteer-core 和 Edge，可设置 JB_EDGE。"""
import json
import logging
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from werkzeug.serving import make_server
logging.getLogger('werkzeug').setLevel(logging.ERROR)
root=Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
from test_agent_quality import seed
with tempfile.TemporaryDirectory() as d:
    os.environ.update(JOURNAL_DATA_DIR=d,NO_BROWSER='1')
    import app, agent_core as core, agent_perm, print_tpl
    assert Path(app.DB_PATH).parent == Path(d)
    app.init_db()
    with app.app.app_context():
        seed(app.get_db())
    assert Path(print_tpl.TPL_DIR).resolve().is_relative_to(Path(d).resolve())
    print_tpl.save(dict(id='zz_target',name='定位汇款单',fields=[dict(id='payee',name='收款人')],
                        records=[dict(name='已有记录',values={'payee':'旧收款人'})]))
    agent_perm.set_mode('full')
    def fake(cfg, messages, tools):
        yield 'think','不该出现'
        if any('核对余额与存单' in str(m.get('content')) for m in messages if m['role']=='user') and (
                '核对余额与存单' in str(messages[-1]['content']) or messages[-1]['role']=='tool'):
            calls = [m for m in messages if m.get('tool_calls')]
            script = [('plan_task',dict(goals=['balance','deposits'],quote='核对余额与存单')),
                      ('account_balance',dict(account_id=10)),('list_deposits',{})]
            if len(calls)<len(script):
                name,args=script[len(calls)]
                yield 'tool',dict(id='task'+str(len(calls)),function=dict(name=name,arguments=json.dumps(args)))
            else:
                yield 'text','已核对余额与存单。'
        elif messages[-1]['role']=='tool':
            yield 'text','已记账。'*96
        elif '定位汇款单' in str(messages[-1]['content']):
            assert any(t['function']['name']=='create_print_record' for t in tools)
            payee='乙公司' if '乙公司' in str(messages[-1]['content']) else '甲公司'
            args=dict(template='定位汇款单',name='同名记录',values={'收款人':payee})
            yield 'tool',dict(id='print1',function=dict(name='create_print_record',arguments=json.dumps(args)))
        elif '长文测试' in str(messages[-1]['content']):
            yield 'text','结论在前面。'+'详细内容。'*80
        elif '概况' in str(messages[-1]['content']):
            yield 'tool',dict(id='call',function=dict(name='data_overview',arguments='{}'))
        else:
            args=dict(account_id=10,amount=128.6,direction='out',date='2026-01-16',description='办公用品',party='文具店')
            if '回款' in str(messages[-1]['content']):
                args.update(amount=2689.3,direction='in',date='2025-12-06',description='回款',party='甲方')
            yield 'text','不该出现'
            yield 'tool',dict(id='x',function=dict(name='propose_entry',arguments=json.dumps(args)))
    core.load_config=lambda:dict(model='offline',base_url='http://127.0.0.1',max_rounds=4)
    core.llm_stream=fake
    app.app.add_url_rule('/_agent_test', view_func=lambda: 'mock')
    server=make_server('127.0.0.1',0,app.app,threaded=True)
    t=threading.Thread(target=server.serve_forever,daemon=True)
    t.start()
    try:
        script = Path(__file__).with_name('agent_ui.mjs')
        subprocess.run(['node',str(script)], cwd=root, check=True,
                       env=dict(os.environ,BASE='http://127.0.0.1:'+str(server.server_port)))
    finally:
        server.shutdown()
        t.join()
