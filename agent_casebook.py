"""Read-only planner lessons. All persisted data is a closed finite vocabulary, never a prompt.

Trusted backend verifier records fresh event UUIDs and an independently checked
recovery. Model/tool/user text is never a lesson. Hints are advisory and cannot
change capabilities, data scope, parameters, or permission decisions.
"""
import argparse
import json
import os
import sqlite3
import uuid
from pathlib import Path

SCOPES = frozenset(('account', 'company', 'all', 'selected', 'unknown'))
CAPABILITIES = frozenset(('lookup','balance','query','aggregate','compare','deposit',
                         'cash','tag','attachment','report','other'))
RULES = {
    'scope': ('bind_scope', '逐项核对已授权账户、公司、时间及筛选口径；不可扩大或缩小口径。'),
    'dependency': ('check_dependency', '先取得并验证前置回执，再执行依赖步骤。'),
    'coverage': ('check_coverage', '逐项核对独立回执和目标，不能重复使用单项回执冒充全部完成。'),
    'field': ('verify_fields', '余额、借贷、币种、期间与各自的回执字段逐项核对。'),
    'number': ('verify_numbers', '只使用工具实际结果，分币种逐项计算，缺证据不报数。'),
    'missing': ('require_evidence', '缺少查询依据时询问最小必要信息，不用历史对话冒充证据。'),
    'tool': ('repair_read', '只在原来已允许的只读工具和范围内检查或重试；不得自动重试写入。'),
    'schema': ('validate_plan', '先修正无效的步骤结构、参数类型及依赖关系；不要猜测或丢弃条件。'),
}
CAP_MAX = 5
MAX_CASES = 96
MAX_EVENTS = 24
MAX_FILE = 1024 * 1024
MIN_VERIFIED = 2
MIN_SUCCESS_RATE = 0.8


def signature(scope, caps):
    if not isinstance(scope, str) or scope not in SCOPES:
        raise ValueError('unknown lesson scope')
    if not isinstance(caps,(tuple,list,set,frozenset)) or not 1 <= len(caps) <= CAP_MAX:
        raise ValueError('invalid lesson capability set')
    if any(not isinstance(c,str) or c not in CAPABILITIES for c in caps):
        raise ValueError('unknown capability')
    return scope + ':' + ','.join(sorted(set(caps)))


def _problem(error, guard):
    if type(error) is not str or error not in RULES or guard != RULES[error][0]:
        raise ValueError('unknown fixed lesson')
    return error


def new_event():
    return uuid.uuid4().hex


def _event(value):
    if type(value) is not str or len(value) != 32:
        raise ValueError('invalid backend event')
    try:
        token = uuid.UUID(hex=value)
    except ValueError:
        raise ValueError('invalid backend event') from None
    if token.hex!=value or token.version!=4:
        raise ValueError('invalid backend event')
    return value


class Casebook:
    def __init__(self, data_dir):
        self.path = Path(data_dir) / 'agent_casebook_v2.sqlite3'

    def _open(self):
        if self.path.exists() and self.path.stat().st_size > MAX_FILE:
            raise ValueError('lesson store full')
        db=sqlite3.connect(self.path, timeout=1.0)
        db.execute('PRAGMA journal_mode=DELETE')
        db.execute('PRAGMA secure_delete=ON')
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('CREATE TABLE IF NOT EXISTS cases (sig TEXT NOT NULL, error TEXT NOT NULL, manual INTEGER NOT NULL DEFAULT 0 CHECK(manual IN (-1,0,1)), PRIMARY KEY(sig,error))')
        db.execute('CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY, sig TEXT NOT NULL,error TEXT NOT NULL,event TEXT NOT NULL, success INTEGER NOT NULL CHECK(success IN (0,1)), UNIQUE(event,sig,error), FOREIGN KEY(sig,error) REFERENCES cases(sig,error) ON DELETE CASCADE)')
        return db

    def record(self, scope, capabilities, error, guard, outcome, event_id):
        """Trusted verifier only: record a checked failure, or separately verified recovery.
        A recovery requires its exact open attempt UUID. An unresolved attempt counts against confidence. Repeated calls are idempotent.
        No model call, HTTP endpoint, or tool should expose this method.
        """
        sig=signature(scope,capabilities); error=_problem(error,guard); ev=_event(event_id)
        if outcome not in ('failure','verified_recovery'):
            raise ValueError('unknown lesson outcome')
        success=int(outcome=='verified_recovery')
        db=None
        try:
            db=self._open()
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT manual FROM cases WHERE sig=? AND error=?',(sig,error)).fetchone()
            if row is not None and row[0]==-1:
                db.rollback(); return False
            if row is None:
                if success or db.execute('SELECT count(*) FROM cases').fetchone()[0]>=MAX_CASES:
                    db.rollback(); return False
                db.execute('INSERT INTO cases(sig,error) VALUES(?,?)',(sig,error))
            if success:
                cur=db.execute('UPDATE events SET success=1 WHERE sig=? AND error=? AND event=? AND success=0',(sig,error,ev))
            else:
                cur=db.execute('INSERT OR IGNORE INTO events(sig,error,event,success) VALUES(?,?,?,0)',(sig,error,ev))
            inserted=cur.rowcount==1
            db.execute('DELETE FROM events WHERE sig=? AND error=? AND seq NOT IN (SELECT seq FROM events WHERE sig=? AND error=? ORDER BY seq DESC LIMIT ?)',(sig,error,sig,error,MAX_EVENTS))
            db.commit(); return inserted
        except (sqlite3.Error,OSError,ValueError):
            if db: db.rollback()
            return False
        finally:
            if db: db.close()

    def hints(self, scope, capabilities):
        """Exact signature match only. Return fixed advisory wording, not learned free text."""
        sig=signature(scope,capabilities)
        if not self.path.is_file():
            return []
        db=None
        try:
            if self.path.stat().st_size>MAX_FILE:
                return []
            db=sqlite3.connect(self.path.resolve().as_uri()+'?mode=ro',uri=True,timeout=1)
            rows=db.execute('SELECT c.error,c.manual,COUNT(e.seq),COALESCE(SUM(e.success),0) FROM cases c LEFT JOIN events e ON e.sig=c.sig AND e.error=c.error WHERE c.sig=? GROUP BY c.error,c.manual',(sig,)).fetchall()
            out=[]
            for error,manual,n,good in rows:
                if error not in RULES or manual==-1:
                    continue
                if manual==1 or (manual==0 and n>=MIN_VERIFIED and good>=MIN_VERIFIED and good/n>=MIN_SUCCESS_RATE):
                    out.append(RULES[error][1])
            return out
        except (sqlite3.Error,OSError):
            return []
        finally:
            if db: db.close()

    def manual(self,scope,capabilities,error,guard,action,*,confirmed=False):
        """Owner's explicit local correction/revocation; never register as model tool."""
        if confirmed is not True or action not in ('confirm','revoke','reset'):
            raise ValueError('explicit owner confirmation required')
        sig=signature(scope,capabilities); error=_problem(error,guard)
        db=None
        try:
            db=self._open(); db.execute('BEGIN IMMEDIATE')
            existing=db.execute('SELECT 1 FROM cases WHERE sig=? AND error=?',(sig,error)).fetchone()
            if not existing:
                if db.execute('SELECT count(*) FROM cases').fetchone()[0]>=MAX_CASES:
                    db.rollback(); return False
                db.execute('INSERT INTO cases(sig,error) VALUES(?,?)',(sig,error))
            db.execute('UPDATE cases SET manual=? WHERE sig=? AND error=?',({'confirm':1,'revoke':-1,'reset':0}[action],sig,error))
            if action!='confirm':
                db.execute('DELETE FROM events WHERE sig=? AND error=?',(sig,error))
            db.commit(); return True
        except (sqlite3.Error,OSError,ValueError):
            if db: db.rollback()
            return False
        finally:
            if db: db.close()


def main():
    parser=argparse.ArgumentParser(description='本机只读计划纠错建议管理（不修改写权限）')
    parser.add_argument('action',choices=['confirm','revoke','reset'])
    parser.add_argument('--scope',choices=sorted(SCOPES),required=True)
    parser.add_argument('--capabilities',nargs='+',choices=sorted(CAPABILITIES),required=True)
    parser.add_argument('--error',choices=sorted(RULES),required=True)
    parser.add_argument('--confirmed',action='store_true',help='确认以上固定建议的变更（不会改变权限）')
    args=parser.parse_args()
    if not args.confirmed:
        parser.error('需要明确 --confirmed')
    data=Path(os.environ.get('JOURNAL_DATA_DIR') or Path(__file__).parent/'data')
    if not Casebook(data).manual(args.scope,args.capabilities,args.error,RULES[args.error][0],args.action,confirmed=True):
        parser.exit(1,'无法变更建议：请核对本机目录或空间。\n')
    print('已处理固定纠错建议。未改变写入权限。')


if __name__=='__main__':
    main()
