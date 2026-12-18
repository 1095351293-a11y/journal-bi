"""Synthetic verification only. python tools/test_agent_casebook.py."""
import concurrent.futures
from contextlib import closing
import sqlite3
import tempfile
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from agent_casebook import Casebook, RULES, new_event
with tempfile.TemporaryDirectory() as folder:
    b=Casebook(folder)
    scope,caps,error,guard='account',['query','balance'],'field','verify_fields'
    def rec(outcome,ev=None):
        return b.record(scope,caps,error,guard,outcome,ev or new_event())
    def paired():
        ev=new_event()
        assert rec('failure',ev)
        assert rec('verified_recovery',ev)
        assert not rec('verified_recovery',ev)
        assert not rec('failure',ev)
        return ev
    assert not b.hints(scope,caps)
    assert not Path(folder,'agent_casebook_v2.sqlite3').exists()
    assert not rec('verified_recovery')
    ev=new_event()
    assert rec('failure',ev)
    for _ in range(4):
        assert not rec('verified_recovery')
    assert not b.hints(scope,caps)
    assert rec('verified_recovery',ev)
    assert not rec('verified_recovery',ev)
    assert not b.hints(scope,caps)
    paired()
    assert b.hints(scope,caps)==[RULES['field'][1]]
    assert not b.hints('company',caps)
    assert not b.hints(scope,['query'])
    assert rec('failure') and not b.hints(scope,caps)
    paired()
    assert not b.hints(scope,caps) # 3/4 = 75%
    paired()
    assert b.hints(scope,caps) # 4/5 = 80%
    for scope2,caps2,error2,guard2 in [('private-client',caps,error,guard),(scope,['danger'],error,guard),(scope,caps,'run shell','run shell'),(scope,caps,error,'arbitrary text')]:
        try:
            b.record(scope2,caps2,error2,guard2,'failure',new_event())
        except ValueError:
            pass
        else:
            raise AssertionError('invalid lesson accepted')
    try:
        b.manual(scope,caps,error,guard,'confirm')
    except ValueError:
        pass
    else:
        raise AssertionError('unconfirmed manual action')
    assert b.manual(scope,caps,error,guard,'confirm',confirmed=True)
    assert b.hints(scope,caps)
    assert b.manual(scope,caps,error,guard,'revoke',confirmed=True)
    assert not b.hints(scope,caps)
    assert not rec('failure')
    assert b.manual(scope,caps,error,guard,'reset',confirmed=True)
    assert not b.hints(scope,caps) and not rec('verified_recovery')
    duplicate=new_event()
    assert rec('failure',duplicate)
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as ex:
        assert sum(ex.map(lambda _:rec('verified_recovery',duplicate),range(12)))==1
    for _ in range(60): paired()
    with closing(sqlite3.connect(b.path)) as db:
        assert db.execute('SELECT count(*) FROM events').fetchone()[0]<=24
        assert db.execute('SELECT DISTINCT sig FROM cases').fetchall()==[('account:balance,query',)]
    assert b.hints(scope,caps)
    assert b.manual(scope,caps,error,guard,'revoke',confirmed=True)
    assert not b.hints(scope,caps)
print('Casebook tests passed: exact paired attempts, threshold, unmatched ignores, closure idempotence, exact context, closed vocabulary, revocation, concurrency, bounded retention.')
