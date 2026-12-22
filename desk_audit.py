"""按请求记录账本改动；结账只保护已入账流水。"""
import contextlib
import json
import sqlite3
import tempfile
import threading
import uuid
import zipfile
from datetime import date
from pathlib import Path

from flask import g, has_request_context, request

maintenance = threading.Lock()
SCHEMA = """
CREATE TABLE IF NOT EXISTS desk_log(
 id INTEGER PRIMARY KEY, batch TEXT, at TEXT DEFAULT (datetime('now','localtime')),
 source TEXT, path TEXT, entity TEXT, op TEXT, before_json TEXT, after_json TEXT);
CREATE INDEX IF NOT EXISTS ix_desk_batch ON desk_log(batch);
CREATE TABLE IF NOT EXISTS desk_lock(company_id INTEGER, month TEXT, PRIMARY KEY(company_id,month));
CREATE TABLE IF NOT EXISTS desk_rule(id INTEGER PRIMARY KEY AUTOINCREMENT, company_id INTEGER,
 keyword TEXT, direction TEXT, code TEXT, tag_id INTEGER, account_id INTEGER, method TEXT);
CREATE TABLE IF NOT EXISTS desk_budget(company_id INTEGER,month TEXT,code TEXT,amount INTEGER,
 PRIMARY KEY(company_id,month,code));
CREATE TABLE IF NOT EXISTS desk_bank(account_id INTEGER,month TEXT,balance INTEGER,PRIMARY KEY(account_id,month));
CREATE TABLE IF NOT EXISTS desk_print(job_id INTEGER PRIMARY KEY,reason TEXT,void TEXT DEFAULT '');
"""
TABLES = ('entries entry_items entry_tags attachments companies accounts deposits deposit_terms rates tags '
          'cash_counts cash_count_items cash_count_denoms parties print_jobs desk_print desk_lock '
          'desk_budget desk_rule desk_bank').split()


def validate_db(path):
    with contextlib.closing(sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro', uri=True)) as db:
        if db.execute('pragma integrity_check').fetchone()[0] != 'ok':
            raise ValueError('数据库完整性检查未通过')
        for t, fields in [('entries', 'id,date,debit,credit,account_id,pending'),
                          ('accounts', 'id,company_id,currency,opening'), ('companies', 'id,name')]:
            db.execute('select '+fields+' from '+t+' limit 0')
        return db.execute('select count(*) from entries').fetchone()[0]


def backup(db, root, manual=False):
    root = Path(root)
    folder = root / 'backups'
    name = date.today().isoformat() + ('-'+uuid.uuid4().hex[:8] if manual else '') + '.zip'
    dest = folder / name
    if dest.exists():
        return dest
    with maintenance:
        if dest.exists():
            return dest
        folder.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            snap = Path(tmp) / 'journal.db'
            with contextlib.closing(sqlite3.connect(snap)) as target:
                db.backup(target)
            validate_db(snap)
            archive = Path(tmp) / 'backup.zip'
            with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as z:
                z.write(snap, 'journal.db')
                for f in (root/'uploads').iterdir():
                    if f.is_file() and not f.is_symlink():
                        z.write(f, 'uploads/'+f.name)
            archive.replace(dest)
    return dest


def prepare(db, root):
    # 延迟至实际访问账本时执行，不在导入模块或访问静态文件时改账。
    if not has_request_context():
        return
    backup(db, root)
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='desk_log'").fetchone():
        with maintenance:
            db.executescript(SCHEMA)
    if request.method == 'GET' and request.path != '/api/bootstrap':
        return
    if not hasattr(g, 'desk_batch'):
        g.desk_batch = uuid.uuid4().hex
    source = '助手' if request.path.startswith('/api/agent/') else '页面'
    if request.path == '/api/bootstrap':
        source = '系统'
    db.create_function('desk_batch', 0, lambda: g.desk_batch)
    db.create_function('desk_source', 0, lambda: source)
    db.create_function('desk_path', 0, lambda: request.path)
    for table in TABLES:
        cols = [r[1] for r in db.execute('pragma table_info('+table+')')]
        if not cols:
            continue
        def snap(prefix):
            return 'json_object('+','.join(f"'{c}',{prefix}.{c}" for c in cols)+')'
        for op, label in (('insert', '新增'), ('delete','删除'), ('update','修改')):
            old = 'NULL' if op == 'insert' else snap('old')
            new = 'NULL' if op == 'delete' else snap('new')
            db.execute(f"""CREATE TEMP TRIGGER log_{table}_{op} AFTER {op} ON main.{table}
                WHEN {old} IS NOT {new}
                BEGIN INSERT INTO desk_log(batch,source,path,entity,op,before_json,after_json)
                VALUES(desk_batch(),desk_source(),desk_path(),'{table}','{label}',{old},{new}); END""")
    for table in ('entries','entry_tags','entry_items','attachments','accounts'):
        for op, parts in [('insert',['new']),('delete',['old']),('update',['old','new'])]:
            clauses = []
            for p in parts:
                if table == 'accounts':
                    if op == 'insert':
                        continue
                    clauses.append(f'EXISTS(SELECT 1 FROM desk_lock WHERE company_id={p}.company_id)')
                    continue
                if table == 'entries':
                    clause = f"SELECT 1 FROM accounts a JOIN desk_lock l ON a.company_id=l.company_id WHERE a.id={p}.account_id AND {p}.pending=0 AND substr({p}.date,1,7)<=l.month"
                else:
                    clause = f"SELECT 1 FROM entries e JOIN accounts a ON a.id=e.account_id JOIN desk_lock l ON a.company_id=l.company_id WHERE e.id={p}.entry_id AND e.pending=0 AND substr(e.date,1,7)<=l.month"
                clauses.append('EXISTS('+clause+')')
            if clauses:
                when = '('+' OR '.join(clauses)+')'
                if table == 'accounts' and op == 'update':
                    when += ' AND (new.opening!=old.opening OR new.company_id!=old.company_id OR new.currency!=old.currency)'
                db.execute(f"""CREATE TEMP TRIGGER lock_{table}_{op} BEFORE {op} ON main.{table}
                    WHEN {when} BEGIN SELECT RAISE(ABORT,'该期间已结账，请先解除保护'); END""")


def guard_files(db, ids):
    for eid in ids:
        if db.execute("""select 1 from entries e join accounts a on a.id=e.account_id
            join desk_lock l on l.company_id=a.company_id where e.id=? and e.pending=0
            and substr(e.date,1,7)<=l.month""", (eid,)).fetchone():
            raise sqlite3.IntegrityError('该期间已结账，请先解除保护')


def undo(db, batch):
    logs = db.execute('select * from desk_log where batch=? order by id desc', (batch,)).fetchall()
    # 保留录入流水时自动补充的往来单位字典，避免影响后续引用。
    logs=[r for r in logs if not (r['entity']=='parties' and r['op']=='新增')]
    if not logs or any(r['entity'] not in ('entries','entry_tags') for r in logs):
        raise ValueError('含关联资料的操作请用原业务入口处理')
    for r in logs:
        old,new = [json.loads(r[k] or 'null') for k in ('before_json','after_json')]
        row = new or old
        if r['entity']=='entry_tags':
            keys = row['entry_id'],row['tag_id']
            if old:
                if not db.execute('select 1 from tags where id=?',(keys[1],)).fetchone():
                    raise ValueError('原标签已删除')
                db.execute('insert into entry_tags values(?,?)', keys)
            elif not db.execute('delete from entry_tags where entry_id=? and tag_id=?', keys).rowcount:
                raise ValueError('标签已变更')
            continue
        eid = row['id']
        if any(x and (x.get('transfer_id') or x.get('group_link')) for x in (old,new)):
            raise ValueError('关联调拨或下拨需在原入口复核')
        cur = db.execute('select * from entries where id=?',(eid,)).fetchone()
        if (dict(cur) if cur else None) != new:
            raise ValueError('流水已变更，无法直接撤销')
        if not old:
            if any(db.execute('select 1 from '+t+' where entry_id=?',(eid,)).fetchone()
                   for t in ('attachments','entry_items','entry_tags','print_jobs','print_uploads')):
                raise ValueError('流水已有其他关联记录')
            db.execute('delete from entries where id=?',(eid,))
        else:
            if not db.execute('select 1 from accounts where id=?',(old['account_id'],)).fetchone():
                raise ValueError('原账户已删除')
            cols = [x[1] for x in db.execute('pragma table_info(entries)')]
            vals = [old[c] for c in cols]
            if new:
                db.execute('update entries set '+','.join(c+'=?' for c in cols)+' where id=?', vals+[eid])
            else:
                db.execute('insert into entries values('+','.join('?' for c in cols)+')', vals)
