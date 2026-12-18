"""对真实账本只读备份；独立临时实例，按账户、月份、币种逐格校验。不输出账务明细。"""
import argparse
import calendar
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
from collections import defaultdict
from contextlib import closing
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path


def verify():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path)
    src=parser.parse_args().source.resolve(strict=True)
    root=Path(__file__).resolve().parents[1]
    sys.path.insert(0,str(root))
    with tempfile.TemporaryDirectory(prefix='journal-agent-ledger-') as d:
        dst=Path(d)/'journal.db'
        with closing(sqlite3.connect(src.as_uri()+'?mode=ro',uri=True)) as live, closing(sqlite3.connect(dst)) as copied:
            live.backup(copied)
        os.environ.update(JOURNAL_DATA_DIR=d,JOURNAL_PORT='8766',NO_BROWSER='1',PYTHONDONTWRITEBYTECODE='1')
        with socket.socket() as reserve:
            reserve.bind(('127.0.0.1',8766))  # 已占用则停止，不碰已有进程。
        process=subprocess.Popen([sys.executable,'app.py'],cwd=root,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            for _ in range(100):
                if process.poll() is not None:
                    raise RuntimeError('隔离实例启动失败')
                try:
                    with urllib.request.urlopen('http://127.0.0.1:8766/',timeout=.4) as response:
                        if response.status==200: break
                except OSError:
                    time.sleep(.15)
            else:
                raise RuntimeError('隔离实例未能就绪')
            import agent
            from agent_review import check_flow
            assert Path(agent.DB_PATH).resolve()==dst
            with closing(sqlite3.connect(dst.as_uri()+'?mode=ro',uri=True)) as raw:
                dec=lambda x:Decimal(str(x or 0))
                cell=lambda expected,actual: expected.quantize(Decimal('.01')) == dec(actual).quantize(Decimal('.01'))
                checked=0
                currencies=set()
                accounts = raw.execute('SELECT id,currency,opening FROM accounts ORDER BY id').fetchall()
                if not accounts:
                    raise ValueError('副本无账户，不能据此确认真实账务回归')
                for aid,cur,opening in accounts:
                    currencies.add(cur)
                    before=booked=dec(opening)
                    months=defaultdict(lambda:[Decimal(0),Decimal(0),Decimal(0),0])
                    for dt,debit,credit,pending in raw.execute('SELECT date,debit,credit,pending FROM entries WHERE account_id=? ORDER BY date,id',(aid,)):
                        record=months[dt[:7]]
                        record[0]+=dec(debit); record[1]+=dec(credit)
                        if not pending: record[2]+=dec(debit)-dec(credit)
                        record[3]+=1
                    if not months:
                        months[date.today().isoformat()[:7]]
                    for month,(debit,credit,cleared,count) in months.items():
                        start=date.fromisoformat(month+'-01')
                        end=start.replace(day=calendar.monthrange(start.year,start.month)[1])
                        prior=(start-timedelta(days=1)).isoformat()
                        a,_=agent.t_account_balance({'account_id':aid,'as_of':prior})
                        b,_=agent.t_account_balance({'account_id':aid,'as_of':end.isoformat()})
                        args=dict(account_id=aid,date_from=start.isoformat(),date_to=end.isoformat(),limit=1)
                        flow,_=agent.t_query_entries(args)
                        check_flow(args,flow)
                        after=before+debit-credit
                        booked+=cleared
                        checks=(cell(before,a['balance']),cell(debit,flow['sum_in']),cell(credit,flow['sum_out']),
                                cell(after,b['balance']),cell(debit-credit,flow['net']),flow['total']==count,
                                cell(booked,b['actual_balance']),cell(dec(opening),b['opening']))
                        if not all(checks):
                            raise AssertionError(f'核对未通过：已检查 {checked} 组，本组失败列 '+str([i+1 for i,x in enumerate(checks) if not x]))
                        checked+=1; before=after
                print(f'隔离端口 8766 正常；核对 {len(accounts)} 个账户、{len(currencies)} 种币种、{checked} 个账户月份、{checked*8} 项，全部一致。')
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill(); process.wait()


if __name__=='__main__':
    verify()
