# -*- coding: utf-8 -*-
"""日记账 BI 系统 —— 本地 Web 应用
启动：  python app.py   （自动打开浏览器 http://127.0.0.1:8765）
数据：  data/journal.db (SQLite) + data/uploads/ (凭证附件)
备份：  界面"设置"页可一键备份/恢复，或直接复制整个系统文件夹
"""
import io
import os
import re
import sys
import desk_audit
import deposit_terms
import desk
import desk_learning
if __name__ == "__main__":
    sys.modules.setdefault("app", sys.modules[__name__])
import json
import uuid
import difflib
import shutil
import socket
import zipfile
import tempfile
import threading
import mimetypes
import webbrowser
import sqlite3
from datetime import date, datetime, timedelta
from urllib.parse import quote

from flask import (Flask, g, request, jsonify, abort,
                   send_from_directory, send_file, Response)

sys.stdout.reconfigure(encoding='utf-8')

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get('JOURNAL_DATA_DIR') or os.path.join(BASE_DIR, 'data')
UPLOAD_DIR = os.path.join(DATA_DIR, 'uploads')
DB_PATH = os.path.join(DATA_DIR, 'journal.db')
os.makedirs(UPLOAD_DIR, exist_ok=True)

PORT = int(os.environ.get('JOURNAL_PORT') or 8765)
app = Flask(__name__, static_folder=os.path.join(BASE_DIR, 'static'), static_url_path='')
app.config['MAX_CONTENT_LENGTH'] = 200 * 1024 * 1024  # 200MB

# AI Agent（自然语言查账）：路由在 agent.py
from agent import bp as agent_bp  # noqa: E402
app.register_blueprint(agent_bp)
from html_export import build_html  # noqa: E402

# AI 写入（草稿确认 / 撤销）
from agent_write import bp as agent_write_bp  # noqa: E402
app.register_blueprint(agent_write_bp)

# Agent 内核：流式对话（思考过程 + 工具调用 + 正文）、附件上传
from agent_core import bp as agent_core_bp  # noqa: E402
app.register_blueprint(agent_core_bp)

# 票据打印模板（原「打印模板.html」独立工具并入）：模板/记录/底图的增删改查
from print_tpl import bp as print_bp  # noqa: E402
app.register_blueprint(print_bp, url_prefix='/api/print')

# 打印的 AI 接线：做账→打印（选模板+填字段）、打印→做账（判断账户与方向）
from print_ai import bp as print_ai_bp  # noqa: E402
app.register_blueprint(print_ai_bp, url_prefix='/api/print')

# 汇款人 / 收款人档案库：记账时下拉点一下，票面那堆地址账号银行全带出来
from payee import bp as payee_bp, ensure_schema as _payee_schema  # noqa: E402
app.register_blueprint(payee_bp)
_payee_schema()

SCHEMA = '''
CREATE TABLE IF NOT EXISTS companies(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, sort INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS accounts(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  company_id INTEGER NOT NULL, name TEXT NOT NULL,
  currency TEXT NOT NULL DEFAULT 'MOP', bank TEXT DEFAULT '',
  account_no TEXT DEFAULT '', opening REAL NOT NULL DEFAULT 0,
  sort INTEGER DEFAULT 0,
  kind TEXT NOT NULL DEFAULT 'bank',      -- bank 银行 / cash 库存现金
  opening_date TEXT DEFAULT '');          -- 期初余额所属日期（现金账户用）
CREATE TABLE IF NOT EXISTS entries(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  account_id INTEGER NOT NULL, date TEXT NOT NULL,
  check_no TEXT DEFAULT '', description TEXT DEFAULT '', party TEXT DEFAULT '',
  debit REAL NOT NULL DEFAULT 0, credit REAL NOT NULL DEFAULT 0,
  pending INTEGER NOT NULL DEFAULT 0, project TEXT DEFAULT '',
  created_at TEXT,
  transfer_id TEXT DEFAULT '',      -- 资金调拨组标记：同一次调拨的两条流水共用
  transfer_peer INTEGER DEFAULT 0); -- 资金调拨的对方流水 id（0 = 无，或对方在集团外部）
-- 组合分录明细：一笔流水可拆成多笔小明细（父记录金额＝明细合计）
-- 明细金额为绝对值，方向（收/支）继承父记录的 debit/credit；导出时按小笔展开成多行
CREATE TABLE IF NOT EXISTS entry_items(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  entry_id INTEGER NOT NULL,
  seq INTEGER NOT NULL DEFAULT 0,
  description TEXT DEFAULT '',
  party TEXT DEFAULT '',
  amount REAL NOT NULL DEFAULT 0,
  note TEXT DEFAULT '');
CREATE INDEX IF NOT EXISTS ix_ei_entry ON entry_items(entry_id);
CREATE TABLE IF NOT EXISTS entry_tags(
  entry_id INTEGER NOT NULL, tag_id INTEGER NOT NULL, PRIMARY KEY(entry_id, tag_id));
CREATE TABLE IF NOT EXISTS tags(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
  color TEXT NOT NULL DEFAULT '#3b82f6');
CREATE TABLE IF NOT EXISTS attachments(
  id INTEGER PRIMARY KEY AUTOINCREMENT, entry_id INTEGER NOT NULL,
  orig_name TEXT, stored TEXT, size INTEGER, mime TEXT, uploaded_at TEXT);
CREATE TABLE IF NOT EXISTS deposits(
  id INTEGER PRIMARY KEY AUTOINCREMENT, company_id INTEGER NOT NULL,
  bank TEXT DEFAULT '', order_no TEXT DEFAULT '', currency TEXT DEFAULT 'HKD',
  principal REAL DEFAULT 0, period TEXT DEFAULT '', rate REAL DEFAULT 0,
  start_date TEXT DEFAULT '', end_date TEXT DEFAULT '', note TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS rates(currency TEXT PRIMARY KEY, rate REAL NOT NULL);

-- 现金盘点单（一张单 = 某天对某个公司库存现金的盘点）
CREATE TABLE IF NOT EXISTS cash_counts(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  company_id INTEGER NOT NULL,
  count_date TEXT NOT NULL,
  person TEXT DEFAULT '', supervisor TEXT DEFAULT '',
  note TEXT DEFAULT '', created_at TEXT);
-- 每个币种一行：账面应有 / 实有 / 差异
CREATE TABLE IF NOT EXISTS cash_count_items(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  count_id INTEGER NOT NULL, currency TEXT NOT NULL,
  prev_book REAL DEFAULT 0,      -- 上一日账面库存金额
  unposted_in REAL DEFAULT 0,    -- 盘点日未记账传票收入
  unposted_out REAL DEFAULT 0,   -- 盘点日未记账传票付出
  actual REAL DEFAULT 0,         -- 盘点实有现金（= 面额明细合计）
  white REAL DEFAULT 0,          -- 白条抵库
  reason TEXT DEFAULT '',        -- 差异原因分析
  adj_paid REAL DEFAULT 0,       -- 报表日至盘点日现金付出总额（+）
  report_book REAL DEFAULT 0);   -- 报表日库存现金应有余额
CREATE TABLE IF NOT EXISTS cash_count_denoms(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  item_id INTEGER NOT NULL, denom REAL NOT NULL, qty REAL DEFAULT 0);
CREATE INDEX IF NOT EXISTS ix_cc_company ON cash_counts(company_id, count_date);
CREATE INDEX IF NOT EXISTS ix_cci_count ON cash_count_items(count_id);
CREATE INDEX IF NOT EXISTS ix_ccd_item ON cash_count_denoms(item_id);

-- 票据打印台账：哪笔流水打过什么票（防重打，也让「打印→做账」有据可查）
CREATE TABLE IF NOT EXISTS print_jobs(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  entry_id INTEGER NOT NULL,
  tpl_id TEXT DEFAULT '', tpl_name TEXT DEFAULT '', record_name TEXT DEFAULT '',
  printed_at TEXT);
CREATE INDEX IF NOT EXISTS ix_pj_entry ON print_jobs(entry_id);
-- 票据「上传流水」记录：每次从票面上传都留一条，可撤回 / 清除。
-- before_json 只对 action=update 有值：撤回时用它把原流水还原。
CREATE TABLE IF NOT EXISTS print_uploads(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  entry_id INTEGER NOT NULL,
  action TEXT NOT NULL DEFAULT 'create',   -- create 新增 / update 覆盖
  before_json TEXT DEFAULT '',
  after_json TEXT DEFAULT '',
  tpl_name TEXT DEFAULT '', record_name TEXT DEFAULT '',
  created_at TEXT,
  undone INTEGER NOT NULL DEFAULT 0,
  cleared INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS ix_pu_entry ON print_uploads(entry_id);

-- 对方单位档案（往来单位）：记账时对方单位这一格随手填的，容易写错写重。
-- 这里集中维护一份，录入时下拉可选；流水里仍然存名字文本，所以老数据不用动。
CREATE TABLE IF NOT EXISTS parties(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL UNIQUE,
  note TEXT DEFAULT '',
  created_at TEXT, updated_at TEXT);
-- 记账时新填的对方单位自动进档案：录入过的名字不该再手抄一遍
CREATE TRIGGER IF NOT EXISTS trg_parties_entry_ins AFTER INSERT ON entries
WHEN TRIM(COALESCE(NEW.party,'')) <> ''
BEGIN
  INSERT OR IGNORE INTO parties(name, created_at, updated_at)
  VALUES(TRIM(NEW.party), datetime('now','localtime'), datetime('now','localtime'));
  UPDATE parties SET updated_at=datetime('now','localtime') WHERE name=TRIM(NEW.party);
END;
CREATE TRIGGER IF NOT EXISTS trg_parties_entry_upd AFTER UPDATE OF party ON entries
WHEN TRIM(COALESCE(NEW.party,'')) <> ''
BEGIN
  INSERT OR IGNORE INTO parties(name, created_at, updated_at)
  VALUES(TRIM(NEW.party), datetime('now','localtime'), datetime('now','localtime'));
  UPDATE parties SET updated_at=datetime('now','localtime') WHERE name=TRIM(NEW.party);
END;
CREATE TRIGGER IF NOT EXISTS trg_parties_item_ins AFTER INSERT ON entry_items
WHEN TRIM(COALESCE(NEW.party,'')) <> ''
BEGIN
  INSERT OR IGNORE INTO parties(name, created_at, updated_at)
  VALUES(TRIM(NEW.party), datetime('now','localtime'), datetime('now','localtime'));
  UPDATE parties SET updated_at=datetime('now','localtime') WHERE name=TRIM(NEW.party);
END;
CREATE TRIGGER IF NOT EXISTS trg_parties_item_upd AFTER UPDATE OF party ON entry_items
WHEN TRIM(COALESCE(NEW.party,'')) <> ''
BEGIN
  INSERT OR IGNORE INTO parties(name, created_at, updated_at)
  VALUES(TRIM(NEW.party), datetime('now','localtime'), datetime('now','localtime'));
  UPDATE parties SET updated_at=datetime('now','localtime') WHERE name=TRIM(NEW.party);
END;
'''

CASH_DENOMS = [1000, 500, 100, 50, 20, 10, 5, 2, 1, 0.5, 0.2, 0.1]


def init_db():
    con = sqlite3.connect(DB_PATH)
    # 对方单位档案是后加的：第一次建表时把流水里已有的单位名收进来，
    # 免得升级完档案库是空的、还得自己一条条补录
    seeded = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='parties'"
                         ).fetchone()
    con.executescript(SCHEMA)
    if not seeded:
        ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        try:
            con.execute(
                "INSERT OR IGNORE INTO parties(name, created_at, updated_at) "
                "SELECT nm, ?, ? FROM ("
                "  SELECT DISTINCT TRIM(party) nm FROM entries WHERE TRIM(COALESCE(party,''))<>'' "
                "  UNION SELECT DISTINCT TRIM(party) FROM entry_items "
                "  WHERE TRIM(COALESCE(party,''))<>''"
                ") ORDER BY nm", (ts, ts))
        except sqlite3.Error as e:
            print('[提示] 对方单位档案初始化失败：', e)
    con.commit()
    # 空库提示：直接 python app.py 不会生成演示数据，别让人以为是程序坏了
    try:
        if not con.execute('SELECT 1 FROM companies LIMIT 1').fetchone():
            print('[提示] 账本是空的。想先看界面效果，先运行：'
                  'python tools/gen_demo_data.py（或用 start.bat / start.sh 启动）')
    except Exception:
        pass
    con.close()


init_db()


def _migrate():
    con = sqlite3.connect(DB_PATH)
    con.executescript(deposit_terms.SCHEMA)
    cols = [r[1] for r in con.execute('PRAGMA table_info(entries)')]
    if 'note' not in cols:
        con.execute("ALTER TABLE entries ADD COLUMN note TEXT DEFAULT ''")
    acols = [r[1] for r in con.execute('PRAGMA table_info(accounts)')]
    if 'kind' not in acols:
        con.execute("ALTER TABLE accounts ADD COLUMN kind TEXT NOT NULL DEFAULT 'bank'")
    if 'opening_date' not in acols:
        con.execute("ALTER TABLE accounts ADD COLUMN opening_date TEXT DEFAULT ''")
    # 资金调拨：同一次调拨的两条流水用 transfer_id 关联，transfer_peer 存对方流水 id
    if 'transfer_id' not in cols:
        con.execute("ALTER TABLE entries ADD COLUMN transfer_id TEXT DEFAULT ''")
    if 'transfer_peer' not in cols:
        con.execute("ALTER TABLE entries ADD COLUMN transfer_peer INTEGER DEFAULT 0")
    # 支付方式（''/check/remit）与指定的打印模板 id：新增流水时选好，打印时直接挑对模板。
    # 刻意不在流水表/编辑页展示，只给票据打印用。
    if 'pay_method' not in cols:
        con.execute("ALTER TABLE entries ADD COLUMN pay_method TEXT DEFAULT ''")
    if 'print_tpl' not in cols:
        con.execute("ALTER TABLE entries ADD COLUMN print_tpl TEXT DEFAULT ''")
    # 汇款人 / 收款人档案：记到流水上，重打同一笔时票面还是当时的资料，
    # 不会被后来给别家填的档案覆盖（0 = 没选档案）
    if 'remitter_id' not in cols:
        con.execute("ALTER TABLE entries ADD COLUMN remitter_id INTEGER DEFAULT 0")
    if 'beneficiary_id' not in cols:
        con.execute("ALTER TABLE entries ADD COLUMN beneficiary_id INTEGER DEFAULT 0")
    # 集团下拨：普通流水里勾一下，标记这笔是「集团拨款进本账户」的收入
    if 'group_in' not in cols:
        con.execute("ALTER TABLE entries ADD COLUMN group_in INTEGER DEFAULT 0")
    # group_link：勾了「集团下拨」的支出 → 指向自动补的那笔收入（收入侧指回支出）
    if 'group_link' not in cols:
        con.execute("ALTER TABLE entries ADD COLUMN group_link INTEGER DEFAULT 0")
    con.commit()
    con.close()


_migrate()

_write_lock = threading.Lock()
DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')

# 账页排序（界面日记账与两个导出共用，保证看到的和导出的顺序一致）：
# 同一天里，「集团下拨」自动补的那笔收入排在它对应的那笔支出之前——先下拨、再支付，
# 余额从 0 往上加，不会先蹦出一个负数。group_in 只挂在自动收入上，
# 所以拿它当这对流水的锚点（group_link 指回支出），收入用支出的位置、并抢在它前面。
ENTRY_ORDER = ('date, '
               'CASE WHEN group_in=1 AND group_link>0 THEN group_link ELSE id END, '
               'CASE WHEN group_in=1 THEN 0 ELSE 1 END, id')


# ---------------------------------------------------------------- helpers
def get_db():
    if 'db' not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        desk_audit.prepare(g.db, DATA_DIR)
    return g.db


@app.teardown_appcontext
def close_db(exc):
    db = g.pop('db', None)
    if db is not None:
        db.close()


def now_iso():
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def bad(msg, code=400):
    resp = jsonify({'error': msg})
    resp.status_code = code
    return resp


def rowdict(r):
    return {k: r[k] for k in r.keys()}


def entry_tags_map(db, entry_ids):
    out = {}
    if not entry_ids:
        return out
    ph = ','.join('?' * len(entry_ids))
    rows = db.execute(
        f'SELECT et.entry_id, t.id, t.name, t.color FROM entry_tags et '
        f'JOIN tags t ON t.id = et.tag_id WHERE et.entry_id IN ({ph}) '
        f'ORDER BY t.id', entry_ids).fetchall()
    for r in rows:
        out.setdefault(r['entry_id'], []).append(
            {'id': r['id'], 'name': r['name'], 'color': r['color']})
    return out


def entry_att_map(db, entry_ids):
    out = {}
    if not entry_ids:
        return out
    ph = ','.join('?' * len(entry_ids))
    rows = db.execute(
        f'SELECT * FROM attachments WHERE entry_id IN ({ph}) ORDER BY id',
        entry_ids).fetchall()
    for r in rows:
        out.setdefault(r['entry_id'], []).append(rowdict(r))
    return out


def entry_items_map(db, entry_ids):
    """entry_id -> [明细行]（按 seq, id 排序）"""
    out = {}
    if not entry_ids:
        return out
    ph = ','.join('?' * len(entry_ids))
    rows = db.execute(
        f'SELECT * FROM entry_items WHERE entry_id IN ({ph}) ORDER BY seq, id',
        entry_ids).fetchall()
    for r in rows:
        out.setdefault(r['entry_id'], []).append(rowdict(r))
    return out


def sync_entry_items(db, entry_id, items):
    """整体替换某笔流水的明细。items 为空 → 清空（该笔退回普通流水）。
    返回明细合计，供调用方覆盖父记录的 debit/credit。"""
    db.execute('DELETE FROM entry_items WHERE entry_id=?', (entry_id,))
    total = 0.0
    seq = 0
    for it in items or []:
        amt = abs(float(it.get('amount') or 0))
        if amt <= 0:
            continue
        seq += 1
        db.execute(
            'INSERT INTO entry_items(entry_id,seq,description,party,amount,note) '
            'VALUES(?,?,?,?,?,?)',
            (entry_id, seq,
             str(it.get('description') or '').strip(),
             str(it.get('party') or '').strip(),
             round(amt, 2), str(it.get('note') or '').strip()))
        total += amt
    return round(total, 2)


def serialize_entries(db, rows):
    ids = [r['id'] for r in rows]
    tm = entry_tags_map(db, ids)
    am = entry_att_map(db, ids)
    im = entry_items_map(db, ids)
    out = []
    for r in rows:
        d = rowdict(r)
        d['tags'] = tm.get(r['id'], [])
        d['attachments'] = am.get(r['id'], [])
        d['items'] = im.get(r['id'], [])
        out.append(d)
    return out


def set_entry_tags(db, entry_id, tag_ids):
    db.execute('DELETE FROM entry_tags WHERE entry_id=?', (entry_id,))
    for tid in tag_ids or []:
        db.execute('INSERT OR IGNORE INTO entry_tags(entry_id, tag_id) VALUES(?,?)',
                   (entry_id, int(tid)))


PAY_METHODS = ('', 'check', 'remit')


def _pay_method(v):
    """支付方式只认三种：''(不指定) / check 支票 / remit 汇款。别的一律当没指定，
    免得前端传错值把打印模板带偏。"""
    v = str(v or '').strip().lower()
    return v if v in PAY_METHODS else ''


def _payee_id(v):
    """档案 id：非数字/负数一律当 0（没选档案）。"""
    try:
        n = int(v or 0)
    except (TypeError, ValueError):
        return 0
    return n if n > 0 else 0


def validate_entry_payload(data, partial=False):
    """返回 (错误信息, 规范化字段)"""
    f = {}
    if not partial or 'date' in data:
        if not DATE_RE.match(str(data.get('date') or '')):
            return '日期格式应为 YYYY-MM-DD', None
        f['date'] = data['date']
    if not partial or 'account_id' in data:
        if not data.get('account_id'):
            return '缺少账户', None
        f['account_id'] = int(data['account_id'])
    for k in ('check_no', 'description', 'party', 'project', 'note'):
        if not partial or k in data:
            f[k] = str(data.get(k) or '').strip()
    debit = float(data.get('debit') or 0)
    credit = float(data.get('credit') or 0)
    if debit < 0 or credit < 0:
        return '金额不能为负', None
    if debit > 0 and credit > 0:
        return '收入与支出只能填一项', None
    if not partial or 'debit' in data:
        f['debit'] = debit
    if not partial or 'credit' in data:
        f['credit'] = credit
    if not partial or 'pending' in data:
        f['pending'] = 1 if data.get('pending') else 0
    if not partial or 'group_in' in data:
        f['group_in'] = 1 if data.get('group_in') else 0
    return None, f


def pend_date(pending, d):
    """未兑现 / 未到账的款项，日期强制同步为今天。
    这类款项挂在「待兑付」里等银行过账，日期跟着开票日走会越拖越旧，
    所以只要处于待兑付状态，账上日期一律写今天（改备注、改金额都按此口径）。"""
    return date.today().isoformat() if pending else d


_pend_sync_day = None


def sync_pending_dates(db):
    """每天第一次被调用时，把全部待兑付的日期统一刷成今天。
    跨天不重启也能自动跟上（bootstrap 是前端每次打开必调的入口）。"""
    global _pend_sync_day
    today = date.today().isoformat()
    if _pend_sync_day == today:
        return 0
    with _write_lock:
        cur = db.execute('UPDATE entries SET date=? WHERE pending=1 AND date<>?',
                         (today, today))
        db.commit()
    _pend_sync_day = today
    if cur.rowcount:
        print(f'[pend] {cur.rowcount} 笔未兑现/未到账的日期已同步为 {today}')
    return cur.rowcount


# ---------------------------------------------------------------- static
@app.get('/')
def index():
    """首页 HTML 不缓存：index.html 里带 ?v=x.y.z 的版本号，
    只有每次都拿到最新 HTML，改完 js/css 刷新一下就能生效。
    （踩过的坑：HTML 被浏览器缓存，版本号永远停在旧的，改了代码像没改）"""
    resp = send_from_directory(app.static_folder, 'index.html')
    resp.headers['Cache-Control'] = 'no-store, must-revalidate'
    resp.headers['Pragma'] = 'no-cache'
    resp.headers['Expires'] = '0'
    return resp


# ---------------------------------------------------------------- bootstrap
@app.get('/api/bootstrap')
def bootstrap():
    db = get_db()
    sync_pending_dates(db)      # 待兑付的日期每天归一到今天
    with _write_lock:
        deposit_terms.settle_due(db)
    companies = [rowdict(r) for r in db.execute(
        'SELECT * FROM companies ORDER BY sort, id')]
    accounts = [rowdict(r) for r in db.execute(
        'SELECT * FROM accounts ORDER BY company_id, sort, id')]
    tags = [rowdict(r) for r in db.execute('SELECT * FROM tags ORDER BY id')]
    rates = {r['currency']: r['rate'] for r in
             db.execute('SELECT * FROM rates')}
    counts = {'companies': len(companies), 'accounts': len(accounts),
              'entries': db.execute('SELECT COUNT(*) c FROM entries').fetchone()['c'],
              'attachments': db.execute('SELECT COUNT(*) c FROM attachments').fetchone()['c']}
    # 定期到期提醒（全部公司）：已到期 / 30天内到期
    today = date.today()
    # 与历史和定期页共用同一期次、同一收息状态。待办列表不混入历史存单。
    reminders = []
    cutoff = (today+timedelta(days=30)).isoformat()
    for row in db.execute(deposit_terms.CURRENT+
            " WHERE d.end_date<>'' AND d.end_date<=? ORDER BY d.end_date,d.company_id,d.id",(cutoff,)):
        try:
            deposit_terms.day(row['end_date'])
        except ValueError:
            continue
        d = deposit_terms.describe(db,dict(row))
        reminders.append({k:d[k] for k in ('id','company_id','bank','order_no','term_no','end_date',
            'matured','currency','principal','interest','interest_account_id','account_name','entry_id','status','issue')})
    due = sum(d['matured'] for d in reminders)
    soon = len(reminders)-due
    rng = db.execute("SELECT MIN(date) mn, MAX(date) mx FROM entries "
                     "WHERE date IS NOT NULL AND date<>''").fetchone()
    # 每家公司的存单数（导出弹窗据此决定是否显示「定期存款」页的勾选）
    dep_counts = {str(r['company_id']): r['n'] for r in db.execute(
        'SELECT company_id, COUNT(*) n FROM deposits GROUP BY company_id')}
    # 每家公司的现金盘点单数（现金页/导出弹窗用）
    cash_count_n = {str(r['company_id']): r['n'] for r in db.execute(
        'SELECT company_id, COUNT(*) n FROM cash_counts GROUP BY company_id')}
    return jsonify({'companies': companies, 'accounts': accounts,
                    'tags': tags, 'rates': rates, 'counts': counts,
                    'dep_alerts': {'due': due, 'soon': soon, 'items': reminders},
                    'dep_counts': dep_counts,
                    'cash_counts': cash_count_n,
                    'entry_range': {'min': rng['mn'] if rng else None,
                                    'max': rng['mx'] if rng else None},
                    'today': today.isoformat()})


# ---------------------------------------------------------------- companies
@app.post('/api/companies')
def add_company():
    data = request.get_json(force=True)
    name = str(data.get('name') or '').strip()
    if not name:
        return bad('公司名称不能为空')
    db = get_db()
    cur = db.execute('INSERT INTO companies(name) VALUES(?)', (name,))
    db.commit()
    return jsonify({'id': cur.lastrowid, 'name': name})


@app.put('/api/companies/<int:cid>')
def upd_company(cid):
    data = request.get_json(force=True)
    name = str(data.get('name') or '').strip()
    if not name:
        return bad('公司名称不能为空')
    db = get_db()
    db.execute('UPDATE companies SET name=? WHERE id=?', (name, cid))
    db.commit()
    return jsonify({'ok': True})


@app.delete('/api/companies/<int:cid>')
def del_company(cid):
    db = get_db()
    with _write_lock:
        acc_ids = [r['id'] for r in db.execute(
            'SELECT id FROM accounts WHERE company_id=?', (cid,))]
        for aid in acc_ids:
            _delete_account_db(db, aid)
        db.execute('DELETE FROM deposits WHERE company_id=?', (cid,))
        db.execute('DELETE FROM cash_count_denoms WHERE item_id IN '
                   '(SELECT id FROM cash_count_items WHERE count_id IN '
                   '(SELECT id FROM cash_counts WHERE company_id=?))', (cid,))
        db.execute('DELETE FROM cash_count_items WHERE count_id IN '
                   '(SELECT id FROM cash_counts WHERE company_id=?)', (cid,))
        db.execute('DELETE FROM cash_counts WHERE company_id=?', (cid,))
        db.execute('DELETE FROM companies WHERE id=?', (cid,))
        db.commit()
    return jsonify({'ok': True})


# ---------------------------------------------------------------- accounts
@app.post('/api/accounts')
def add_account():
    data = request.get_json(force=True)
    name = str(data.get('name') or '').strip()
    if not name:
        return bad('账户名称不能为空')
    db = get_db()
    if not db.execute('SELECT 1 FROM companies WHERE id=?',
                      (data.get('company_id'),)).fetchone():
        return bad('公司不存在')
    kind = 'cash' if str(data.get('kind') or 'bank') == 'cash' else 'bank'
    cur = db.execute(
        'INSERT INTO accounts(company_id,name,currency,bank,account_no,opening,'
        'kind,opening_date) VALUES(?,?,?,?,?,?,?,?)',
        (data.get('company_id'), name, str(data.get('currency') or 'MOP'),
         str(data.get('bank') or ''), str(data.get('account_no') or ''),
         float(data.get('opening') or 0), kind,
         str(data.get('opening_date') or '')))
    db.commit()
    return jsonify({'id': cur.lastrowid})


@app.put('/api/accounts/<int:aid>')
def upd_account(aid):
    data = request.get_json(force=True)
    db = get_db()
    row = db.execute('SELECT * FROM accounts WHERE id=?', (aid,)).fetchone()
    if not row:
        return bad('账户不存在', 404)
    name = str(data.get('name') or row['name']).strip() or row['name']
    kind = str(data.get('kind') or row['kind'] or 'bank')
    if kind not in ('bank', 'cash'):
        kind = 'bank'
    db.execute(
        'UPDATE accounts SET name=?, currency=?, bank=?, account_no=?, opening=?, '
        'kind=?, opening_date=? WHERE id=?',
        (name, str(data.get('currency') or row['currency']),
         str(data.get('bank') if data.get('bank') is not None else row['bank']),
         str(data.get('account_no') if data.get('account_no') is not None else row['account_no']),
         float(data.get('opening') if data.get('opening') is not None else row['opening']),
         kind,
         str(data.get('opening_date') if data.get('opening_date') is not None
             else (row['opening_date'] or '')),
         aid))
    db.commit()
    return jsonify({'ok': True})


def _delete_account_db(db, aid):
    """级联删除账户（附件文件、标签关联、流水）"""
    if db.execute("select 1 from accounts a join desk_lock l on l.company_id=a.company_id where a.id=?", (aid,)).fetchone():
        raise sqlite3.IntegrityError("该公司有已结账月份")
    for r in db.execute('SELECT * FROM attachments WHERE entry_id IN '
                        '(SELECT id FROM entries WHERE account_id=?)', (aid,)):
        p = os.path.join(UPLOAD_DIR, r['stored'])
        if os.path.exists(p):
            try:
                os.remove(p)
            except OSError:
                pass
    db.execute('DELETE FROM entry_tags WHERE entry_id IN '
               '(SELECT id FROM entries WHERE account_id=?)', (aid,))
    db.execute('DELETE FROM entry_items WHERE entry_id IN '
               '(SELECT id FROM entries WHERE account_id=?)', (aid,))
    db.execute('DELETE FROM attachments WHERE entry_id IN '
               '(SELECT id FROM entries WHERE account_id=?)', (aid,))
    db.execute('DELETE FROM entries WHERE account_id=?', (aid,))
    db.execute('DELETE FROM accounts WHERE id=?', (aid,))


@app.delete('/api/accounts/<int:aid>')
def del_account(aid):
    db = get_db()
    with _write_lock:
        _delete_account_db(db, aid)
        db.commit()
    return jsonify({'ok': True})


# ---------------------------------------------------------------- entries
@app.get('/api/entries')
def list_entries():
    aid = request.args.get('account_id', type=int)
    if not aid:
        return bad('缺少 account_id')
    db = get_db()
    acc = db.execute('SELECT * FROM accounts WHERE id=?', (aid,)).fetchone()
    if not acc:
        return bad('账户不存在', 404)
    rows = db.execute(f'SELECT * FROM entries WHERE account_id=? '
                      f'ORDER BY {ENTRY_ORDER}', (aid,)).fetchall()
    return jsonify({'account': rowdict(acc), 'entries': serialize_entries(db, rows)})


@app.post('/api/entries')
def add_entry():
    data = request.get_json(force=True)
    err, f = validate_entry_payload(data)
    if err:
        return bad(err)
    db = get_db()
    items = data.get('items') or []
    f['date'] = pend_date(f['pending'], f['date'])   # 未兑现 ⇒ 日期绑定今天
    items_total = round(sum(abs(float(it.get('amount') or 0)) for it in items), 2)
    if items_total > 0 and not f['debit'] and not f['credit']:
        return bad('这笔有多笔明细，请先填收入或支出金额来确定方向')
    with _write_lock:
        cur = db.execute(
            'INSERT INTO entries(account_id,date,check_no,description,party,'
            'debit,credit,pending,project,note,pay_method,print_tpl,'
            'remitter_id,beneficiary_id,group_in,created_at) '
            'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            (f['account_id'], f['date'], f['check_no'], f['description'],
             f['party'], f['debit'], f['credit'], f['pending'], f['project'],
             f['note'], _pay_method(data.get('pay_method')),
             str(data.get('print_tpl') or ''),
             _payee_id(data.get('remitter_id')),
             _payee_id(data.get('beneficiary_id')), 0, now_iso()))
        eid = cur.lastrowid
        if items:
            total = sync_entry_items(db, eid, items)
            if total > 0:
                # 有明细时以明细合计为准，方向沿用该笔填的收入/支出
                db.execute('UPDATE entries SET debit=?, credit=? WHERE id=?',
                           (total if f['debit'] else 0,
                            total if f['credit'] else 0, eid))
        # 勾了「集团下拨」：这笔支出照记，另在同一账户补一笔等额收入
        if f['group_in']:
            _sync_group_income(db, eid, want=True)
        set_entry_tags(db, eid, data.get('tag_ids'))
        desk_learning.remember(db,eid,data)
        if data.get('from_print'):
            # 从票面上传：留一条上传记录，撤回时直接把这一笔删掉
            _log_print_upload(db, eid, 'create', {},
                              _entry_snap(db.execute(
                                  'SELECT * FROM entries WHERE id=?', (eid,)).fetchone()),
                              data)
        db.commit()
    row = db.execute('SELECT * FROM entries WHERE id=?', (eid,)).fetchone()
    return jsonify(serialize_entries(db, [row])[0])


# ============ 写入前查重（疑似重复记账） ============
# 只提示、不拦：写不写由人拍板。前端拿 hits 弹确认，命中就把候选摆出来。
# 这里的判断要「宁可多提醒，也不静默放过」——账上多一笔比多问一句贵得多。

def _sim(a, b):
    """两个字符串的相似度 0~1。中文用 difflib 对字粒度已经够用。"""
    a = re.sub(r'\s+', '', str(a or ''))
    b = re.sub(r'\s+', '', str(b or ''))
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if a in b or b in a:
        return 0.9
    return difflib.SequenceMatcher(None, a, b).ratio()


def _score_dup(f, row, same_acc, day_gap):
    """给一条候选打分。金额相等是主干，其余按语义加分，方向相反要扣。"""
    s = 0.0
    why = []
    if same_acc:
        s += 0.25
        why.append('同一账户')
    if f.get('check_no') and row['check_no'] and f['check_no'] == row['check_no']:
        s += 0.35
        why.append('票号相同')
    if day_gap == 0:
        s += 0.2
        why.append('同一天')
    elif day_gap <= 3:
        s += 0.1
        why.append('相隔 %d 天' % day_gap)
    sim = max(_sim(f.get('description'), row['description']),
              _sim(f.get('party'), row['party']))
    if sim >= 0.75:
        s += 0.2
        why.append('摘要/收款人很像')
    elif sim >= 0.5:
        s += 0.1
        why.append('摘要/收款人相近')
    if (float(f.get('debit') or 0) > 0 and float(row['credit'] or 0) > 0) or \
       (float(f.get('credit') or 0) > 0 and float(row['debit'] or 0) > 0):
        s -= 0.15
        why.append('方向相反')
    return max(0.0, min(1.0, s)), why


def _dup_hits(db, f, exclude_id=None):
    """返回可能重复的已有流水（最多 5 条，按可疑度降序）。"""
    amt = round(float(f.get('debit') or 0) + float(f.get('credit') or 0), 2)
    if amt <= 0:
        return []
    try:
        d0 = date.fromisoformat(str(f.get('date')))
    except Exception:
        return []
    acc = db.execute('SELECT id,name,company_id,currency FROM accounts WHERE id=?',
                     (f.get('account_id'),)).fetchone()
    if not acc:
        return []
    ex = int(exclude_id or 0)

    rows = db.execute(
        'SELECT * FROM entries WHERE account_id=? AND id<>? '
        'AND date BETWEEN ? AND ? '
        'AND ROUND(ABS(COALESCE(debit,0))+ABS(COALESCE(credit,0)),2)=? '
        'ORDER BY date DESC LIMIT 30',
        (acc['id'], ex,
         (d0 - timedelta(days=7)).isoformat(), (d0 + timedelta(days=7)).isoformat(),
         amt)).fetchall()

    # 同公司其它账户：钱可能从另一个户走了，金额+近日期同样算疑点
    rows = list(rows) + db.execute(
        'SELECT * FROM entries WHERE account_id<>? AND id<>? '
        'AND account_id IN (SELECT id FROM accounts WHERE company_id=?) '
        'AND date BETWEEN ? AND ? '
        'AND ROUND(ABS(COALESCE(debit,0))+ABS(COALESCE(credit,0)),2)=? '
        'ORDER BY date DESC LIMIT 20',
        (acc['id'], ex, acc['company_id'],
         (d0 - timedelta(days=3)).isoformat(), (d0 + timedelta(days=3)).isoformat(),
         amt)).fetchall()

    # 票号撞了也要看，即使金额不同（改过金额的同一张票）
    if f.get('check_no'):
        rows = list(rows) + db.execute(
            'SELECT * FROM entries WHERE check_no=? AND id<>? '
            'AND account_id IN (SELECT id FROM accounts WHERE company_id=?) LIMIT 10',
            (f['check_no'], ex, acc['company_id'])).fetchall()

    acc_names = {r['id']: r['name'] for r in
                 db.execute('SELECT id,name FROM accounts WHERE company_id=?',
                            (acc['company_id'],)).fetchall()}
    seen, hits = set(), []
    for r in rows:
        if r['id'] in seen:
            continue
        seen.add(r['id'])
        gap = abs((date.fromisoformat(r['date']) - d0).days)
        sc, why = _score_dup(f, r, r['account_id'] == acc['id'], gap)
        # 金额相等是硬前提（票号撞的除外），不相等又不同票号的不该报
        same_amt = round(abs(float(r['debit'] or 0)) + abs(float(r['credit'] or 0)), 2) == amt
        same_no = bool(f.get('check_no')) and f['check_no'] == r['check_no']
        if not same_amt and not same_no:
            continue
        if sc < 0.45:
            continue
        hits.append({
            'id': r['id'], 'date': r['date'],
            'party': r['party'] or '', 'description': r['description'] or '',
            'check_no': r['check_no'] or '',
            'amount': round(float(r['debit'] or 0) + float(r['credit'] or 0), 2),
            'dir': 'in' if float(r['debit'] or 0) > 0 else 'out',
            'account_id': r['account_id'],
            'account_name': acc_names.get(r['account_id'], '账户%d' % r['account_id']),
            'score': round(sc, 2), 'why': why,
        })
    hits.sort(key=lambda x: -x['score'])
    return hits[:5]


@app.post('/api/entries/dup-check')
def entries_dup_check():
    """入账前查重。传单笔（顶层字段）或一批（items 数组）。"""
    data = request.get_json(force=True, silent=True) or {}
    items = data.get('items')
    if items is None:
        items = [data]
    if not isinstance(items, list) or not items:
        return bad('要检查的流水不对')
    if len(items) > 200:
        return bad('一次最多检查 200 笔')
    db = get_db()
    out = []
    for i, one in enumerate(items):
        err, f = validate_entry_payload(one or {})
        if err:
            out.append({'index': i, 'error': err, 'hits': []})
            continue
        f['date'] = pend_date(f['pending'], f['date'])
        out.append({'index': i, 'hits': _dup_hits(db, f, (one or {}).get('exclude_id'))})
    return jsonify({'ok': True, 'items': out,
                    'suspects': sum(1 for x in out if x.get('hits'))})


@app.post('/api/entries/batch')
def add_entries_batch():
    """批量入账（AI 识图一次识别出多笔时用）。

    要么全成功、要么全不写：先逐条校验，任一条不合格就整批拒掉并告诉人是第几条，
    免得人以为都记上了、实际只进了一半。
    """
    data = request.get_json(force=True, silent=True) or {}
    rows = data.get('entries') or []
    if not isinstance(rows, list) or not rows:
        return bad('没有要入账的流水')
    if len(rows) > 200:
        return bad('一次最多 200 笔')

    prepared = []
    for i, one_row in enumerate(rows, 1):
        err, f = validate_entry_payload(one_row or {})
        if err:
            return bad('第 %d 笔：%s' % (i, err))
        f['date'] = pend_date(f['pending'], f['date'])
        prepared.append((f, one_row))

    db = get_db()
    ids = []
    # 支付方式与打印模板：整批一个值（审核弹层顶部选），行内给了就以行内为准
    pm_default = _pay_method(data.get('pay_method'))
    tpl_default = str(data.get('print_tpl') or '')
    with _write_lock:
        try:
            if data.get('bank_check') is not None:
                from desk_bank import check_snapshot
                db.execute('begin immediate')
                try:
                    check_snapshot(db,data['bank_check'],prepared)
                except (ValueError,KeyError,TypeError) as exc:
                    db.rollback()
                    return bad(str(exc),409)
            for f, one_row in prepared:
                cur = db.execute(
                    'INSERT INTO entries(account_id,date,check_no,description,party,'
                    'debit,credit,pending,project,note,pay_method,print_tpl,created_at) '
                    'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (f['account_id'], f['date'], f['check_no'], f['description'],
                     f['party'], f['debit'], f['credit'], f['pending'], f['project'],
                     f['note'],
                     _pay_method(one_row.get('pay_method') or pm_default),
                     str(one_row.get('print_tpl') or tpl_default), now_iso()))
                eid = cur.lastrowid
                ids.append(eid)
                items = one_row.get('items') or []
                if items:
                    total = sync_entry_items(db, eid, items)
                    if total > 0:
                        db.execute('UPDATE entries SET debit=?, credit=? WHERE id=?',
                                   (total if f['debit'] else 0,
                                    total if f['credit'] else 0, eid))
                set_entry_tags(db, eid, one_row.get('tag_ids'))
            db.commit()
        except Exception:
            db.rollback()
            raise
    return jsonify({'ok': True, 'ids': ids, 'count': len(ids), 'batch': g.desk_batch})


# ============ 票据打印 ↔ 日记账 联动 ============
# 「做账 → 打印」在这里取候选流水；「打印 → 做账」直接用 POST /api/entries，
# 不另开头（校验、审计、附件逻辑全复用同一处，才不会两个口子两种口径）。

def _print_acc_map(db):
    return {a['id']: {'id': a['id'], 'name': a['name'], 'currency': a['currency'],
                      'bank': a['bank'], 'account_no': a['account_no'],
                      'company_id': a['company_id'], 'kind': a['kind']}
            for a in db.execute('SELECT id,name,currency,bank,account_no,company_id,kind FROM accounts')}


@app.get('/api/print/link/entries')
def print_link_entries():
    """待打印候选流水：按公司/账户/关键字/方向筛最近的，附账户信息和已打印状态。

    dir: out=只看支出（贷方，默认，票据基本都是付款）/ in=只看收入（借方）/ all=全部。
    以前不分方向，收款流水混在待开票列表里，用户翻半天找不到要开的那张。
    """
    q = (request.args.get('q') or '').strip()
    try:
        limit = max(1, min(300, int(request.args.get('limit') or 60)))
    except (TypeError, ValueError):
        limit = 60
    aid = request.args.get('account_id') or ''
    cid = request.args.get('company_id') or ''
    done = request.args.get('done') or ''      # '1' 只看已打印 / '0' 只看未打印
    d = (request.args.get('dir') or 'out').lower()
    db = get_db()
    where, args = [], []
    try:
        if aid:
            where.append('e.account_id=?')
            args.append(int(aid))
        if cid:
            where.append('a.company_id=?')
            args.append(int(cid))
    except (TypeError, ValueError):
        return bad('账户/公司参数不正确')
    if d == 'out':
        where.append('e.credit > 0')           # 贷方=支出
    elif d == 'in':
        where.append('e.debit > 0')            # 借方=收入
    dfr = (request.args.get('from') or '').strip()
    dto = (request.args.get('to') or '').strip()
    if dfr:
        where.append('e.date >= ?')
        args.append(dfr)
    if dto:
        where.append('e.date <= ?')
        args.append(dto)
    if q:
        like = '%' + q + '%'
        where.append('(e.party LIKE ? OR e.description LIKE ? OR e.check_no=? '
                     'OR e.project LIKE ? OR e.note LIKE ?)')
        args += [like, like, q, like, like]
    sql = ('SELECT e.* FROM entries e JOIN accounts a ON a.id=e.account_id'
           + (' WHERE ' + ' AND '.join(where) if where else '')
           + ' ORDER BY e.date DESC, e.id DESC LIMIT ?')
    args.append(limit)
    rows = db.execute(sql, args).fetchall()
    items = serialize_entries(db, rows)
    amap = _print_acc_map(db)
    jobs = {}
    for j in db.execute('SELECT entry_id,tpl_name,record_name,printed_at '
                        "FROM print_jobs WHERE id NOT IN (SELECT job_id FROM desk_print WHERE void!='') ORDER BY id DESC"):
        if j['entry_id'] not in jobs:
            jobs[j['entry_id']] = {'tpl_name': j['tpl_name'],
                                   'record_name': j['record_name'],
                                   'printed_at': j['printed_at']}
    out = []
    for it in items:
        it['account'] = amap.get(it['account_id'])
        it['print_job'] = jobs.get(it['id'])
        if done == '1' and not it['print_job']:
            continue
        if done == '0' and it['print_job']:
            continue
        out.append(it)
    return jsonify({'items': out})


@app.post('/api/print/link/jobs')
def print_link_job_add():
    """记一笔「这张票打过了」，指给某条流水。重复打同一笔允许，但会留下多条记录。"""
    data = request.get_json(force=True, silent=True) or {}
    try:
        eid = int(data.get('entry_id') or 0)
    except (TypeError, ValueError):
        return bad('流水 id 不正确')
    if not eid:
        return bad('缺少流水 id')
    db = get_db()
    if not db.execute('SELECT 1 FROM entries WHERE id=?', (eid,)).fetchone():
        return bad('流水不存在', 404)
    with _write_lock:
        db.execute('INSERT INTO print_jobs(entry_id,tpl_id,tpl_name,record_name,printed_at) '
                   'VALUES(?,?,?,?,?)',
                   (eid, str(data.get('tpl_id') or ''), str(data.get('tpl_name') or ''),
                    str(data.get('record_name') or ''), now_iso()))
        db.execute("INSERT INTO desk_print(job_id,reason) VALUES(last_insert_rowid(),?)",
                   (str(data.get('reason') or ''),))
        db.commit()
    return jsonify({'ok': True})


# ============ 票据「上传流水」记录（2026-12-10） ============
# 用户要求：能看到从票面上传过哪些流水、传错了能撤回、没问题的能清除记录。
# 记录只在「打印→做账」这条路上写（前端带 from_print=1），不影响别的新增/编辑口子。

UPLOAD_SNAP_COLS = ('account_id', 'date', 'check_no', 'description', 'party',
                    'debit', 'credit', 'pending', 'project', 'note', 'pay_method',
                    'print_tpl', 'remitter_id', 'beneficiary_id')

_TPL_CCY = [('HKD', ('HKD', '港币', '港幣', '香港')),
            ('MOP', ('MOP', '澳门', '澳門', '葡币', '葡幣')),
            ('CNY', ('CNY', 'RMB', '人民币', '人民幣', '中银', '中銀', '国内', '國內')),
            ('USD', ('USD', '美元', '美金'))]


def _tpl_ccy(name):
    """模板名 → 币种（与前端 jbpTplCcy 同一套关键词）。"""
    up = str(name or '').upper()
    for code, words in _TPL_CCY:
        if any(w.upper() in up for w in words):
            return code
    return ''


def _entry_snap(row):
    """取流水里可还原的那些栏位（撤回覆盖时用）。"""
    if not row:
        return {}
    return {k: row[k] for k in UPLOAD_SNAP_COLS if k in row.keys()}


def _json_obj(s):
    try:
        v = json.loads(s or '{}')
        return v if isinstance(v, dict) else {}
    except (TypeError, ValueError):
        return {}


def _log_print_upload(db, eid, action, before, after, data):
    """记一条票面上传（不 commit）。before 仅 update 时有值。"""
    db.execute(
        'INSERT INTO print_uploads(entry_id,action,before_json,after_json,'
        'tpl_name,record_name,created_at,undone,cleared) VALUES(?,?,?,?,?,?,?,0,0)',
        (int(eid), action,
         json.dumps(before or {}, ensure_ascii=False) if before else '',
         json.dumps(after or {}, ensure_ascii=False),
         str(data.get('print_tpl_name') or data.get('print_tpl') or ''),
         str(data.get('print_rec_name') or ''),
         now_iso()))


@app.get('/api/print/link/uploads')
def print_upload_list():
    """最近的上传记录（未清除的），带上传时的值和流水当前状态。"""
    try:
        limit = max(1, min(100, int(request.args.get('limit') or 40)))
    except (TypeError, ValueError):
        limit = 40
    db = get_db()
    rows = db.execute('SELECT * FROM print_uploads WHERE cleared=0 '
                      'ORDER BY id DESC LIMIT ?', (limit,)).fetchall()
    accs = {a['id']: {'name': a['name'], 'currency': a['currency'],
                      'company_id': a['company_id']}
            for a in db.execute('SELECT id,name,currency,company_id FROM accounts')}
    comps = {c['id']: c['name'] for c in db.execute('SELECT id,name FROM companies')}
    out = []
    for r in rows:
        after = _json_obj(r['after_json'])
        before = _json_obj(r['before_json'])
        ent = db.execute('SELECT id,account_id,date,description,party,debit,credit,pending '
                         'FROM entries WHERE id=?', (r['entry_id'],)).fetchone()
        aid = after.get('account_id') or (ent['account_id'] if ent else 0)
        acc = accs.get(aid) or {}
        out.append({
            'id': r['id'],
            'entry_id': r['entry_id'],
            'action': r['action'],
            'created_at': r['created_at'] or '',
            'undone': bool(r['undone']),
            'tpl_name': r['tpl_name'] or '',
            'record_name': r['record_name'] or '',
            'exists': bool(ent),
            'after': after,
            'before': before if r['action'] == 'update' else {},
            'entry': rowdict(ent) if ent else None,
            'account_name': acc.get('name') or '',
            'currency': acc.get('currency') or '',
            'company_name': comps.get(acc.get('company_id')) or '',
        })
    return jsonify({'items': out})


@app.post('/api/print/link/uploads/<int:uid>/undo')
def print_upload_undo(uid):
    """撤回一次票面上传：新增的删掉，覆盖的把原值还原。"""
    db = get_db()
    r = db.execute('SELECT * FROM print_uploads WHERE id=?', (uid,)).fetchone()
    if not r:
        return bad('上传记录不存在', 404)
    if r['undone']:
        return bad('这条上传已经撤回过了')
    eid = int(r['entry_id'] or 0)
    deleted = restored = False
    with _write_lock:
        ent = (db.execute('SELECT * FROM entries WHERE id=?', (eid,)).fetchone()
               if eid else None)
        if r['action'] == 'update':
            b = _json_obj(r['before_json'])
            if ent and b:
                db.execute(
                    'UPDATE entries SET account_id=?, date=?, check_no=?, description=?, '
                    'party=?, debit=?, credit=?, pending=?, project=?, note=?, '
                    'pay_method=?, print_tpl=?, remitter_id=?, beneficiary_id=? WHERE id=?',
                    (int(b.get('account_id') or ent['account_id']), str(b.get('date') or ent['date']),
                     str(b.get('check_no') or ''), str(b.get('description') or ''),
                     str(b.get('party') or ''), float(b.get('debit') or 0),
                     float(b.get('credit') or 0), 1 if b.get('pending') else 0,
                     str(b.get('project') or ''), str(b.get('note') or ''),
                     str(b.get('pay_method') or ''), str(b.get('print_tpl') or ''),
                     int(b.get('remitter_id') or 0), int(b.get('beneficiary_id') or 0),
                     eid))
                restored = True
        elif ent:
            _delete_entry_full(db, eid)
            deleted = True
        db.execute('UPDATE print_uploads SET undone=1 WHERE id=?', (uid,))
        db.commit()
    return jsonify({'ok': True, 'entry_id': eid, 'deleted': deleted, 'restored': restored})


@app.delete('/api/print/link/uploads/<int:uid>')
def print_upload_clear(uid):
    """清除一条上传记录（只是不再显示，不动流水）。"""
    db = get_db()
    if not db.execute('SELECT 1 FROM print_uploads WHERE id=?', (uid,)).fetchone():
        return bad('上传记录不存在', 404)
    with _write_lock:
        db.execute('UPDATE print_uploads SET cleared=1 WHERE id=?', (uid,))
        db.commit()
    return jsonify({'ok': True})


@app.post('/api/print/link/uploads/clear')
def print_upload_clear_all():
    """清除全部当前可见的上传记录（不动流水）。"""
    db = get_db()
    with _write_lock:
        cur = db.execute('UPDATE print_uploads SET cleared=1 WHERE cleared=0')
        db.commit()
    return jsonify({'ok': True, 'cleared': cur.rowcount})


@app.post('/api/print/link/match')
def print_link_match():
    """票面 → 流水字段的「历史匹配」（2026-12-10 用户要求）。

    先按票面取出金额/日期/对方/摘要，再在历史流水里找相似的：
    对方单位相同、摘要相近的越多，越信得过；账户、收支方向、支付方式取多数。
    找不到相似历史才退回按币种匹配账户。AI 复核由前端另调 /api/print/ai/book。
    """
    data = request.get_json(force=True, silent=True) or {}
    ticket = data.get('ticket') or {}
    cid = str(data.get('company_id') or '')
    db = get_db()
    where, args = '', []
    if cid and cid != 'all':
        try:
            where, args = ' WHERE a.company_id=?', [int(cid)]
        except (TypeError, ValueError):
            where, args = '', []
    accs = db.execute(
        'SELECT a.id,a.name,a.currency,a.bank,a.account_no,a.company_id,a.kind,'
        'c.name company_name FROM accounts a LEFT JOIN companies c ON c.id=a.company_id'
        + where + ' ORDER BY a.company_id, CASE WHEN a.kind=\'cash\' THEN 1 ELSE 0 END, a.id', args).fetchall()
    acc_list = [rowdict(a) for a in accs]
    if not acc_list:
        return jsonify({'ok': False, 'error': '没有可用账户'})

    from print_ai import rule_book, _guess_map
    base = rule_book(ticket, acc_list)
    party = str(base.get('party') or '').strip()
    desc = str(base.get('description') or '').strip()
    amt = float(base.get('amount') or 0)
    ccy = str(base.get('ccy') or '')
    # 票面金额常只写「476」，没有币种前缀；模板名（澳门支票/香港支票/中银汇款…）
    # 就是最可靠的币种来源。不认这个时只能落到「第一个账户」，之前正好落到库存现金。
    tpl_ccy = _tpl_ccy(data.get('tpl_name') or '')
    if not ccy and tpl_ccy:
        ccy = tpl_ccy
        cands = [a for a in acc_list if str(a.get('currency') or '').upper() == ccy]
        banks = [a for a in cands if (a.get('kind') or 'bank') != 'cash']
        pick = (banks or cands or [None])[0]
        if pick:
            base['account_id'] = pick['id']
            base['reason'] = '按票面模板「%s」判定币种 %s，匹配到「%s」' % (
                data.get('tpl_name') or '', ccy, pick.get('name') or '')

    # 历史候选：同一公司（或全部）最近的流水，逐条打分，不做数据库模糊匹配，
    # 避免 LIKE 把「相似但不相干」的整批捞进来。
    hwhere, hargs = '', []
    if where:
        hwhere, hargs = where, list(args)
    hist = db.execute(
        'SELECT e.id,e.date,e.description,e.party,e.debit,e.credit,e.pay_method,'
        'e.account_id, a.name acc_name, a.currency, a.company_id, a.kind '
        'FROM entries e JOIN accounts a ON a.id=e.account_id'
        + hwhere + ' ORDER BY e.date DESC, e.id DESC LIMIT 600', hargs).fetchall()

    scored = []
    for r in hist:
        ps = _sim(party, r['party']) if party and r['party'] else 0.0
        ds = _sim(desc, r['description']) if desc and r['description'] else 0.0
        if ps < 0.6 and ds < 0.55:
            continue
        same_amt = amt > 0 and abs(amt - (+r['debit'] or +r['credit'] or 0)) < 0.005
        same_ccy = ccy and str(r['currency'] or '').upper() == ccy.upper()
        sc = 0.55 * ps + 0.3 * ds + 0.1 * (1 if same_amt else 0) + 0.05 * (1 if same_ccy else 0)
        if sc < 0.35:
            continue
        d = rowdict(r)
        d['_score'] = round(sc, 3)
        d['dir'] = 'in' if (+r['debit'] or 0) > 0 else 'out'
        scored.append(d)
    scored.sort(key=lambda x: x['_score'], reverse=True)
    top = scored[:6]

    out = {
        'account_id': base.get('account_id') or 0,
        'dir': base.get('dir') or 'out',
        'date': base.get('date') or '',
        'amount': base.get('amount') or 0,
        'party': party,
        'description': desc,
        'check_no': base.get('check_no') or '',
        'project': base.get('project') or '',
        'pay_method': '',
        'confidence': base.get('confidence') or 0.15,
        'by': 'rule',
        'reason': base.get('reason') or '',
        'evidence': [],
    }
    if not top and ccy:
        # 没有相似历史：同币种里挑最近最常用的「银行账户」，现金只是最后兜底
        freq = {}
        for r in hist:
            if (r['kind'] or 'bank') == 'cash':
                continue
            if str(r['currency'] or '').upper() != ccy:
                continue
            freq[r['account_id']] = freq.get(r['account_id'], 0) + 1
        if freq:
            out['account_id'] = max(freq.items(), key=lambda kv: kv[1])[0]
            nm = next((a['name'] for a in acc_list
                       if int(a['id'] or 0) == int(out['account_id'] or 0)), '')
            out['reason'] = '按模板「%s」判定币种 %s，取最近常用的「%s」' % (
                data.get('tpl_name') or '', ccy, nm)
    if not ccy and not top:
        # 币种认不出又没历史：宁可先给银行账户，也不能默认落在库存现金
        banks = [a for a in acc_list if (a.get('kind') or 'bank') != 'cash']
        if banks:
            out['account_id'] = banks[0]['id']
    if top:
        def majority(key):
            cnt = {}
            for x in top:
                v = x.get(key)
                if v in (None, ''):
                    continue
                cnt[v] = cnt.get(v, 0) + 1
            return max(cnt.items(), key=lambda kv: kv[1])[0] if cnt else None
        aid = majority('account_id')
        if aid:
            out['account_id'] = int(aid)
        out['dir'] = majority('dir') or out['dir']
        out['pay_method'] = majority('pay_method') or ''
        if not out['description']:
            out['description'] = majority('description') or ''
        if not out['party']:
            out['party'] = majority('party') or ''
        out['by'] = 'history'
        out['confidence'] = round(min(0.95, 0.45 + 0.08 * len(top) + top[0]['_score'] * 0.3), 2)
        near = top[0]
        out['reason'] = '按 %d 笔历史相似流水匹配（最近：%s %s）' % (
            len(top), near['date'], near['description'] or near['party'] or '')
        out['evidence'] = [{
            'id': x['id'], 'date': x['date'], 'description': x['description'],
            'party': x['party'], 'account_name': x['acc_name'],
            'amount': round(+x['credit'] or +x['debit'] or 0, 2), 'dir': x['dir'],
            'score': x['_score'],
        } for x in top]
    out['account_name'] = next(
        (a['name'] for a in acc_list if int(a.get('id') or 0) == int(out['account_id'] or 0)), '')
    return jsonify(dict(out, ok=True))


@app.post('/api/transfers')
def add_transfer():
    """资金调拨：一次操作同时记两条流水（调出方支出 + 调入方收入）。

    - 同一公司内账户之间搬钱（银行→现金、币种兑换、提取备用金、上缴集团资金池）
    - to_account_id = 0 表示钱调出到集团外部，只记调出方一笔支出
    - 跨币种时 to_amount 可与 amount 不同（如付葡币换港币）
    """
    data = request.get_json(force=True) or {}
    try:
        faid = int(data.get('from_account_id') or 0)
        taid = int(data.get('to_account_id') or 0)
    except (TypeError, ValueError):
        return bad('账户参数不正确')
    if not faid and not taid:
        return bad('请选择调出或调入账户')
    try:
        amount = round(float(data.get('amount') or 0), 2)
    except (TypeError, ValueError):
        return bad('调拨金额格式不正确')
    if amount <= 0:
        return bad('调拨金额必须大于 0')
    d = str(data.get('date') or '')
    if not DATE_RE.match(d):
        return bad('日期格式应为 YYYY-MM-DD')
    if taid and taid == faid:
        return bad('调出账户与调入账户不能相同')
    db = get_db()
    facc = None
    if faid:
        facc = db.execute('SELECT * FROM accounts WHERE id=?', (faid,)).fetchone()
        if not facc:
            return bad('调出账户不存在', 404)
    tacc = None
    if taid:
        tacc = db.execute('SELECT * FROM accounts WHERE id=?', (taid,)).fetchone()
        if not tacc:
            return bad('调入账户不存在', 404)
    raw_to = data.get('to_amount')
    try:
        to_amount = round(float(amount if raw_to in (None, '') else raw_to), 2)
    except (TypeError, ValueError):
        return bad('调入金额格式不正确')
    if taid and to_amount <= 0:
        return bad('调入金额必须大于 0')
    desc = str(data.get('description') or '').strip() or '资金调拨'
    note = str(data.get('note') or '').strip()
    party = str(data.get('party') or '').strip()
    pending = 1 if data.get('pending') else 0
    d = pend_date(pending, d)
    tid = 'T' + datetime.now().strftime('%Y%m%d%H%M%S') + uuid.uuid4().hex[:6]

    def ins(account_id, debit, credit):
        cur = db.execute(
            'INSERT INTO entries(account_id,date,check_no,description,party,'
            'debit,credit,pending,project,note,created_at,transfer_id,transfer_peer) '
            'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
            (account_id, d, '', desc, party, debit, credit, pending, '', note,
             now_iso(), tid, 0))
        return cur.lastrowid

    with _write_lock:
        out_id = ins(faid, 0, amount) if faid else 0   # 调出方：支出（集团给时没有这条）
        in_id = 0
        if taid:
            in_id = ins(taid, to_amount, 0)            # 调入方：收入
        if out_id and in_id:
            db.execute('UPDATE entries SET transfer_peer=? WHERE id=?', (in_id, out_id))
            db.execute('UPDATE entries SET transfer_peer=? WHERE id=?', (out_id, in_id))
        elif out_id:
            db.execute('UPDATE entries SET transfer_peer=0 WHERE id=?', (out_id,))
        elif in_id:
            db.execute('UPDATE entries SET transfer_peer=0 WHERE id=?', (in_id,))
        items = data.get('items') or []
        if items:
            # 调拨的小明细挂「有调出腿就挂调出腿，否则挂调入腿」
            sync_entry_items(db, out_id or in_id, items)
        db.commit()
    rows = db.execute('SELECT * FROM entries WHERE id IN (?,?)', (out_id, in_id)).fetchall()
    got = {r['id']: serialize_entries(db, [r])[0] for r in rows}
    return jsonify({'ok': True, 'transfer_id': tid,
                    'out': got.get(out_id), 'in': got.get(in_id) or None})


def _transfer_legs(db, tid):
    """按 transfer_id 找出调出腿（支出）与调入腿（收入）；集团外部只有调出腿。"""
    rows = db.execute('SELECT * FROM entries WHERE transfer_id=? ORDER BY id',
                      (tid,)).fetchall()
    out = next((r for r in rows if (r['credit'] or 0) > 0), None)
    inn = next((r for r in rows if (r['debit'] or 0) > 0), None)
    return out, inn


def _transfer_fields(data, db, from_id=None):
    """校验调拨表单，返回 (错误, 字段)。新增、改调拨、普通转调拨共用一套口径。"""
    try:
        faid = int(from_id or data.get('from_account_id') or 0)
        taid = int(data.get('to_account_id') or 0)
    except (TypeError, ValueError):
        return '账户参数不正确', None
    if not faid and not taid:
        return '请选择调出或调入账户', None
    try:
        amount = round(float(data.get('amount') or 0), 2)
    except (TypeError, ValueError):
        return '调拨金额格式不正确', None
    if amount <= 0:
        return '调拨金额必须大于 0', None
    d = str(data.get('date') or '')
    if not DATE_RE.match(d):
        return '日期格式应为 YYYY-MM-DD', None
    if taid and taid == faid:
        return '调出账户与调入账户不能相同', None
    if faid and not db.execute('SELECT id FROM accounts WHERE id=?', (faid,)).fetchone():
        return '调出账户不存在', None
    if taid and not db.execute('SELECT id FROM accounts WHERE id=?', (taid,)).fetchone():
        return '调入账户不存在', None
    raw_to = data.get('to_amount')
    try:
        to_amount = round(float(amount if raw_to in (None, '') else raw_to), 2)
    except (TypeError, ValueError):
        return '调入金额格式不正确', None
    if taid and to_amount <= 0:
        return '调入金额必须大于 0', None
    return '', {
        'faid': faid, 'taid': taid, 'amount': amount, 'to_amount': to_amount,
        'date': d,
        'description': str(data.get('description') or '').strip() or '资金调拨',
        'note': str(data.get('note') or '').strip(),
    }


@app.get('/api/transfers/<tid>')
def get_transfer(tid):
    """编辑调拨弹窗要用的两边原值：调出账户/金额、调入账户/金额。"""
    db = get_db()
    out, inn = _transfer_legs(db, tid)
    if not out and not inn:
        return bad('这笔调拨不存在', 404)
    so = serialize_entries(db, [out])[0] if out else None
    si = serialize_entries(db, [inn])[0] if inn else None
    return jsonify({'ok': True, 'transfer_id': tid, 'out': so, 'in': si})


@app.put('/api/transfers/<tid>')
def upd_transfer(tid):
    """整组改调拨：换账户、改两边金额、改日期摘要备注，两条流水一起更新。

    调入账户改成「集团（外部）」时，对方那条会删掉，只留调出这一笔。
    """
    db = get_db()
    out, inn = _transfer_legs(db, tid)
    if not out and not inn:
        return bad('这笔调拨不存在', 404)
    data = request.get_json(force=True) or {}
    err, f = _transfer_fields(data, db)
    if err:
        return bad(err)
    with _write_lock:
        # 调出腿：faid=0 表示集团给（没有调出腿，要是有旧的调出腿就删掉）
        if f['faid']:
            if out:
                db.execute('UPDATE entries SET account_id=?, date=?, description=?, note=?, '
                           'debit=0, credit=? WHERE id=?',
                           (f['faid'], f['date'], f['description'], f['note'],
                            f['amount'], out['id']))
                out_id = out['id']
            else:
                cur = db.execute(
                    'INSERT INTO entries(account_id,date,check_no,description,party,'
                    'debit,credit,pending,project,note,created_at,transfer_id,transfer_peer) '
                    'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (f['faid'], f['date'], '', f['description'], '',
                     0, f['amount'], 0, '', f['note'], now_iso(), tid, inn['id'] if inn else 0))
                out_id = cur.lastrowid
        else:
            if out:
                _purge_entry(db, out['id'])
            out_id = 0
        # 调入腿：taid=0 表示调到集团外部（只留调出腿）
        if f['taid']:
            if inn:
                db.execute('UPDATE entries SET account_id=?, date=?, description=?, '
                           'note=?, debit=?, credit=0 WHERE id=?',
                           (f['taid'], f['date'], f['description'], f['note'],
                            f['to_amount'], inn['id']))
                in_id = inn['id']
            else:
                cur = db.execute(
                    'INSERT INTO entries(account_id,date,check_no,description,party,'
                    'debit,credit,pending,project,note,created_at,transfer_id,transfer_peer) '
                    'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (f['taid'], f['date'], '', f['description'], '',
                     f['to_amount'], 0, 0, '', f['note'], now_iso(), tid, out_id))
                in_id = cur.lastrowid
        else:
            if inn:
                _purge_entry(db, inn['id'])
            in_id = 0
        if out_id and in_id:
            db.execute('UPDATE entries SET transfer_peer=? WHERE id=?', (in_id, out_id))
            db.execute('UPDATE entries SET transfer_peer=? WHERE id=?', (out_id, in_id))
        elif out_id:
            db.execute('UPDATE entries SET transfer_peer=0 WHERE id=?', (out_id,))
        elif in_id:
            db.execute('UPDATE entries SET transfer_peer=0 WHERE id=?', (in_id,))
        if 'items' in data:
            sync_entry_items(db, out_id or in_id, data.get('items'))
        db.commit()
    out2, inn2 = _transfer_legs(db, tid)
    return jsonify({'ok': True, 'transfer_id': tid,
                    'out': serialize_entries(db, [out2])[0] if out2 else None,
                    'in': serialize_entries(db, [inn2])[0] if inn2 else None})


@app.post('/api/transfers/convert/<int:eid>')
def entry_to_transfer(eid):
    """把一条普通流水改成调拨：本笔变成调出（支出），再生成对方账户的收入那笔。"""
    data = request.get_json(force=True) or {}
    db = get_db()
    row = db.execute('SELECT * FROM entries WHERE id=?', (eid,)).fetchone()
    if not row:
        return bad('流水不存在', 404)
    if row['transfer_id']:
        return bad('这笔已经是资金调拨，直接在调拨表单里改就行', 409)
    n_items = db.execute('SELECT COUNT(*) c FROM entry_items WHERE entry_id=?',
                         (eid,)).fetchone()['c']
    if n_items:
        return bad(f'这笔带着 {n_items} 条多笔明细，转成调拨会让明细对不上合计；'
                   '请先删掉明细，或把明细单独记成普通流水')
    err, f = _transfer_fields(data, db, from_id=row['account_id'])
    if err:
        return bad(err)
    tid = 'T' + datetime.now().strftime('%Y%m%d%H%M%S') + uuid.uuid4().hex[:6]
    with _write_lock:
        db.execute('UPDATE entries SET date=?, description=?, note=?, debit=0, '
                   'credit=?, transfer_id=?, transfer_peer=0 WHERE id=?',
                   (f['date'], f['description'], f['note'], f['amount'], tid, eid))
        in_id = 0
        if f['taid']:
            cur = db.execute(
                'INSERT INTO entries(account_id,date,check_no,description,party,'
                'debit,credit,pending,project,note,created_at,transfer_id,transfer_peer) '
                'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (f['taid'], f['date'], '', f['description'], '',
                 f['to_amount'], 0, row['pending'] or 0, '', f['note'],
                 now_iso(), tid, eid))
            in_id = cur.lastrowid
            db.execute('UPDATE entries SET transfer_peer=? WHERE id=?', (in_id, eid))
            db.execute('UPDATE entries SET transfer_peer=? WHERE id=?', (eid, in_id))
        db.commit()
    rows = db.execute('SELECT * FROM entries WHERE id IN (?,?)', (eid, in_id)).fetchall()
    got = {r['id']: serialize_entries(db, [r])[0] for r in rows}
    return jsonify({'ok': True, 'transfer_id': tid,
                    'out': got.get(eid), 'in': got.get(in_id) or None})


@app.put('/api/entries/<int:eid>')
def upd_entry(eid):
    data = request.get_json(force=True)
    db = get_db()
    row = db.execute('SELECT * FROM entries WHERE id=?', (eid,)).fetchone()
    if not row:
        return bad('流水不存在', 404)
    err, f = validate_entry_payload(data, partial=True)
    if err:
        return bad(err)
    merged = dict(row)
    merged.update(f)
    before_snap = _entry_snap(row)
    merged['date'] = pend_date(merged['pending'], merged['date'])   # 未兑现 ⇒ 日期绑定今天
    if 'items' in data:
        items_total = round(sum(abs(float(it.get('amount') or 0))
                                for it in (data.get('items') or [])), 2)
        if items_total > 0 and not merged['debit'] and not merged['credit']:
            return bad('这笔有多笔明细，请先填收入或支出金额来确定方向')
    if 'account_id' in data:
        if row['transfer_id']:
            return bad('调拨流水不能直接换账户，请在「资金调拨」里改卖出 / 买入账户')
        if not db.execute('SELECT 1 FROM accounts WHERE id=?',
                          (merged['account_id'],)).fetchone():
            return bad('账户不存在', 404)
    with _write_lock:
        db.execute(
            'UPDATE entries SET account_id=?, date=?, check_no=?, description=?, party=?, '
            'debit=?, credit=?, pending=?, project=?, note=?, group_in=?, '
            'pay_method=?, print_tpl=?, remitter_id=?, beneficiary_id=? WHERE id=?',
            (merged['account_id'], merged['date'], merged['check_no'], merged['description'],
             merged['party'], merged['debit'], merged['credit'],
             merged['pending'], merged['project'], merged['note'], merged['group_in'],
             (_pay_method(data['pay_method']) if 'pay_method' in data
              else (row['pay_method'] if 'pay_method' in row.keys() else '')),
             (str(data.get('print_tpl') or '') if 'print_tpl' in data
              else (row['print_tpl'] if 'print_tpl' in row.keys() else '')),
             (_payee_id(data['remitter_id']) if 'remitter_id' in data
              else (row['remitter_id'] if 'remitter_id' in row.keys() else 0)),
             (_payee_id(data['beneficiary_id']) if 'beneficiary_id' in data
              else (row['beneficiary_id'] if 'beneficiary_id' in row.keys() else 0)),
             eid))
        if 'items' in data:
            total = sync_entry_items(db, eid, data.get('items'))
            if total > 0:
                db.execute('UPDATE entries SET debit=?, credit=? WHERE id=?',
                           (total if merged['debit'] else 0,
                            total if merged['credit'] else 0, eid))
        # 勾/取消「集团下拨」：自动补的那笔收入跟着新建、改额或删掉
        if 'group_in' in data:
            _sync_group_income(db, eid)
        if 'tag_ids' in data:
            set_entry_tags(db, eid, data.get('tag_ids'))
        desk_learning.remember(db,eid,data,row)
        # 资金调拨：日期始终跟随；两边原本同额时金额也同步（跨币种两边不同额则只同步日期）
        tpeer = row['transfer_peer'] if 'transfer_peer' in row.keys() else 0
        if row['transfer_id'] and tpeer:
            peer = db.execute('SELECT * FROM entries WHERE id=?', (tpeer,)).fetchone()
            if peer:
                if abs((peer['debit'] or 0) - (row['credit'] or 0)) < 0.005:
                    db.execute('UPDATE entries SET date=?, debit=?, credit=? WHERE id=?',
                               (merged['date'], merged['credit'], merged['debit'], tpeer))
                else:
                    db.execute('UPDATE entries SET date=? WHERE id=?',
                               (merged['date'], tpeer))
        if data.get('from_print'):
            # 从票面覆盖已有流水：留下覆盖前的快照，撤回时原样还原
            _log_print_upload(db, eid, 'update', before_snap,
                              _entry_snap(db.execute(
                                  'SELECT * FROM entries WHERE id=?', (eid,)).fetchone()),
                              data)
        db.commit()
    row = db.execute('SELECT * FROM entries WHERE id=?', (eid,)).fetchone()
    return jsonify(serialize_entries(db, [row])[0])


@app.post('/api/entries/<int:eid>/clear-marks')
def clear_entry_marks(eid):
    """清空该笔流水的备注与标签（提醒弹窗中确认“不再提示”时调用）"""
    db = get_db()
    if not db.execute('SELECT 1 FROM entries WHERE id=?', (eid,)).fetchone():
        return bad('流水不存在')
    with _write_lock:
        db.execute("UPDATE entries SET note='' WHERE id=?", (eid,))
        db.execute('DELETE FROM entry_tags WHERE entry_id=?', (eid,))
        db.commit()
    return jsonify({'ok': True})


def merge_details(rows, sub):
    """界面和助手按日期、流水号排序，父记录只贡献摘要，有明细时只累计明细。"""
    from desk_bank import cents
    items = []
    subtotals = {}
    for r in rows:
        begin = len(items)
        its = sub.get(r['id']) or []
        if its:
            for it in its:
                items.append({'description': it['description'], 'party': it['party'],
                              'amount': it['amount'], 'note': it['note']})
        else:
            amt = r['debit'] or r['credit']
            if amt:
                items.append({'description': r['description'], 'party': r['party'],
                              'amount': amt, 'note': r['note']})
        subtotal = 0
        for it in items[begin:]:
            value = abs(cents(it['amount']))
            it['amount'] = value / 100
            subtotal += value
        subtotals[r['id']] = subtotal / 100
    if len(items) < 2:
        raise ValueError('这些流水金额都是 0，没有可合并的内容')
    desc = '；'.join((r['description'] or '').strip() for r in rows if (r['description'] or '').strip())
    return items, subtotals, sum(cents(it['amount']) for it in items)/100, desc or f'合并 {len(rows)} 笔'

def merge_entries_db(db, ids, date_v='', desc_v=''):
    """把 ids 里的几笔合成一笔（供界面和 AI 共用）。

    返回 (新分录 id, 被合并的原始快照列表)；出错抛 ValueError。
    快照用于撤销：恢复原几笔、删掉新这一笔。
    """
    clean = []
    for x in ids:
        try:
            clean.append(int(x))
        except (TypeError, ValueError):
            pass
    ids = list(dict.fromkeys(clean))
    if len(ids) < 2:
        raise ValueError('至少要选 2 笔才能合并')
    ph = ','.join('?' * len(ids))
    rows = db.execute(f'SELECT * FROM entries WHERE id IN ({ph}) ORDER BY date, id',
                      ids).fetchall()
    if len(rows) != len(ids):
        raise ValueError('有流水已不存在，请刷新后再试')
    if len({r['account_id'] for r in rows}) > 1:
        raise ValueError('跨账户的流水不能合并，请只选同一账户的')
    if len({1 if r['debit'] else 0 for r in rows}) > 1:
        raise ValueError('收入与支出不能合成一笔，请分两次合并')
    is_in = bool(rows[0]['debit'])

    # 明细：原有明细的流水先展开，避免层级被压掉
    sub = entry_items_map(db, ids)
    items, _, total, combined = merge_details(rows, sub)

    date_v = (date_v or '').strip()
    if date_v and not DATE_RE.match(date_v):
        raise ValueError('日期格式应为 YYYY-MM-DD')
    date_v = date_v or rows[0]['date']
    pend_v = 1 if all(r['pending'] for r in rows) else 0
    date_v = pend_date(pend_v, date_v)   # 合并后仍是待兑付 ⇒ 日期绑定今天
    desc_v = (desc_v or '').strip() or combined
    same = lambda k: rows[0][k] if len({(r[k] or '') for r in rows}) == 1 else ''
    tag_ids = {r['tag_id'] for r in db.execute(
        f'SELECT tag_id FROM entry_tags WHERE entry_id IN ({ph})', ids).fetchall()}
    tags_map = entry_tags_map(db, ids)

    # 撤销快照：原几笔的整行 + 标签 + 明细
    snapshot = []
    for r in rows:
        snapshot.append({'row': rowdict(r),
                         'tags': [t['id'] for t in tags_map.get(r['id'], [])],
                         'items': sub.get(r['id'], [])})

    cur = db.execute(
        'INSERT INTO entries(account_id,date,check_no,description,party,'
        'debit,credit,pending,project,note,created_at) '
        'VALUES(?,?,?,?,?,?,?,?,?,?,?)',
        (rows[0]['account_id'], date_v, same('check_no'), desc_v, '',
         total if is_in else 0, 0 if is_in else total,
         pend_v,
         same('project'), '', now_iso()))
    nid = cur.lastrowid
    sync_entry_items(db, nid, items)
    set_entry_tags(db, nid, tag_ids)
    # 原流水的附件改挂到合并后的这一笔，凭证不丢
    db.execute(f'UPDATE attachments SET entry_id=? WHERE entry_id IN ({ph})',
               [nid] + ids)
    db.execute(f'DELETE FROM entry_items WHERE entry_id IN ({ph})', ids)
    db.execute(f'DELETE FROM entry_tags WHERE entry_id IN ({ph})', ids)
    db.execute(f'DELETE FROM entries WHERE id IN ({ph})', ids)
    return nid, snapshot


@app.post('/api/entries/merge')
def merge_entries():
    """把选中的几笔合成一笔：合计金额记在父记录，每笔原样变成一条小明细。
    要求同一账户、同一方向（全收或全支）—— 混方向请分两次合并。
    原流水删除，其附件改挂到合并后的这一笔；已有明细的流水会展开后一起并入。"""
    data = request.get_json(force=True)
    db = get_db()
    with _write_lock:
        try:
            nid, snap = merge_entries_db(db, data.get('entry_ids') or [],
                                         data.get('date'), data.get('description'))
        except ValueError as exc:
            db.rollback()
            return bad(str(exc))
        db.commit()
    row = db.execute('SELECT * FROM entries WHERE id=?', (nid,)).fetchone()
    return jsonify({'ok': True, 'merged': len(snap),
                    'entry': serialize_entries(db, [row])[0]})


def _purge_entry(db, eid):
    """删一笔流水及其标签 / 明细 / 附件文件（不 commit）"""
    desk_audit.guard_files(db,[eid])
    for r in db.execute('SELECT * FROM attachments WHERE entry_id=?', (eid,)):
        p = os.path.join(UPLOAD_DIR, r['stored'])
        if os.path.exists(p):
            try:
                os.remove(p)
            except OSError:
                pass
    db.execute('DELETE FROM entry_tags WHERE entry_id=?', (eid,))
    db.execute('DELETE FROM entry_items WHERE entry_id=?', (eid,))
    db.execute('DELETE FROM attachments WHERE entry_id=?', (eid,))
    db.execute('DELETE FROM entries WHERE id=?', (eid,))


GROUP_IN_DESC = '收集团资金下拨'
GROUP_IN_NOTE = '由「集团下拨」勾选自动生成'


def _sync_group_income(db, eid, want=None):
    """「集团下拨」勾选：支出照原样记账，另在同一账户补一笔等额收入（不 commit）。

    want 不传时按这笔自己的 group_in 判断；只对「纯支出」那笔生效，
    自动收入的 group_in=1（列表带标记）、group_link 指回支出；支出侧 group_link 指向收入。
    """
    row = db.execute('SELECT * FROM entries WHERE id=?', (eid,)).fetchone()
    if not row:
        return
    credit = round(float(row['credit'] or 0), 2)
    debit = round(float(row['debit'] or 0), 2)
    if not (credit > 0 and debit == 0):     # 不是纯支出（比如编辑的是那笔自动收入）就不动
        return
    if want is None:
        want = bool(row['group_in'])
    link = int(row['group_link'] or 0)
    if want:
        if link and db.execute('SELECT id FROM entries WHERE id=?', (link,)).fetchone():
            db.execute('UPDATE entries SET account_id=?, date=?, debit=?, credit=0, '
                       'description=?, group_in=1, group_link=? WHERE id=?',
                       (row['account_id'], row['date'], credit, GROUP_IN_DESC, eid, link))
        else:
            cur = db.execute(
                'INSERT INTO entries(account_id,date,check_no,description,party,debit,credit,'
                'pending,project,note,group_in,group_link,created_at) '
                'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (row['account_id'], row['date'], '', GROUP_IN_DESC, '',
                 credit, 0, 0, '', GROUP_IN_NOTE, 1, eid, now_iso()))
            link = cur.lastrowid
        db.execute('UPDATE entries SET group_link=? WHERE id=?', (link, eid))
        # 支出本身不带标记，标记只挂在自动收入上（否则列表两行都有「集团下拨」）
        db.execute('UPDATE entries SET group_in=0 WHERE id=?', (eid,))
    else:
        if link:
            p = db.execute('SELECT id, group_in FROM entries WHERE id=?', (link,)).fetchone()
            if p and p['group_in']:
                _purge_entry(db, p['id'])
        db.execute('UPDATE entries SET group_link=0 WHERE id=?', (eid,))


def _delete_entry_full(db, eid):
    """删一笔流水，连同资金调拨 / 集团下拨的对方腿一起处理（不 commit）。"""
    row = db.execute('SELECT * FROM entries WHERE id=?', (eid,)).fetchone()
    if not row:
        return False
    # 先校验整组，避免另一条腿被锁时已经移除附件。
    related=[eid,row['group_link']]
    if row['transfer_id']:
        related.extend(p[0] for p in db.execute('select id from entries where transfer_id=?',(row['transfer_id'],)))
    desk_audit.guard_files(db,related)
    # 资金调拨的两条流水是一体的：删一边，另一边跟着删
    if row['transfer_id']:
        for p in db.execute('SELECT id FROM entries WHERE transfer_id=? AND id<>?',
                            (row['transfer_id'], eid)).fetchall():
            _purge_entry(db, p['id'])
    # 「集团下拨」的支出与自动收入也是一对：删支出带着删收入，删收入就把支出的标记清掉
    link = int(row['group_link'] or 0) if 'group_link' in row.keys() else 0
    if link:
        p = db.execute('SELECT id, group_in FROM entries WHERE id=?', (link,)).fetchone()
        if p and p['group_in']:
            _purge_entry(db, p['id'])
        else:
            db.execute('UPDATE entries SET group_link=0 WHERE id=?', (link,))
    _purge_entry(db, eid)
    return True


@app.delete('/api/entries/<int:eid>')
def del_entry(eid):
    db = get_db()
    with _write_lock:
        _delete_entry_full(db, eid)
        db.commit()
    return jsonify({'ok': True})


@app.get('/api/notes/reminders')
def note_reminders():
    """全部带备注或标签（待跟进）的流水，供侧栏提醒弹窗使用"""
    db = get_db()
    rows = db.execute(
        "SELECT e.id, e.account_id, e.date, e.description, e.note, e.party, "
        "e.project, e.debit, e.credit, e.check_no, e.pending, "
        "a.name AS account_name, a.currency, c.id AS company_id, "
        "c.name AS company_name "
        "FROM entries e JOIN accounts a ON a.id = e.account_id "
        "JOIN companies c ON c.id = a.company_id "
        "WHERE TRIM(e.note) <> '' "
        "   OR e.id IN (SELECT entry_id FROM entry_tags) "
        "ORDER BY e.date, e.id").fetchall()
    tm = entry_tags_map(db, [r['id'] for r in rows])
    out = []
    for r in rows:
        d = rowdict(r)
        d['tags'] = tm.get(r['id'], [])
        out.append(d)
    return jsonify(out)


@app.put('/api/entries/<int:eid>/pending')
def toggle_pending(eid):
    data = request.get_json(force=True)
    db = get_db()
    on = 1 if data.get('pending') else 0
    with _write_lock:
        if on:
            # 标记为未兑现 / 未到账的同时把日期同步到今天
            db.execute('UPDATE entries SET pending=1, date=? WHERE id=?',
                       (date.today().isoformat(), eid))
        else:
            db.execute('UPDATE entries SET pending=0 WHERE id=?', (eid,))
        db.commit()
    return jsonify({'ok': True})


# ---------------------------------------------------------------- attachments
@app.post('/api/entries/<int:eid>/attachments')
def upload_attachments(eid):
    db = get_db()
    if not db.execute('SELECT 1 FROM entries WHERE id=?', (eid,)).fetchone():
        return bad('流水不存在', 404)
    files = request.files.getlist('files')
    if not files:
        return bad('未选择文件')
    saved = []
    with _write_lock:
        for f in files:
            orig = os.path.basename(f.filename or '未命名')
            ext = os.path.splitext(orig)[1][:16]
            stored = uuid.uuid4().hex + ext
            f.save(os.path.join(UPLOAD_DIR, stored))
            mime = mimetypes.guess_type(orig)[0] or 'application/octet-stream'
            cur = db.execute(
                'INSERT INTO attachments(entry_id,orig_name,stored,size,mime,uploaded_at) '
                'VALUES(?,?,?,?,?,?)',
                (eid, orig, stored, os.path.getsize(os.path.join(UPLOAD_DIR, stored)),
                 mime, now_iso()))
            saved.append(cur.lastrowid)
        db.commit()
    rows = db.execute(
        f'SELECT * FROM attachments WHERE id IN ({",".join("?"*len(saved))})',
        saved).fetchall()
    return jsonify([rowdict(r) for r in rows])


@app.get('/api/attachments/<int:attid>/file')
def attachment_file(attid):
    db = get_db()
    r = db.execute('SELECT * FROM attachments WHERE id=?', (attid,)).fetchone()
    if not r:
        abort(404)
    as_att = request.args.get('download') == '1'
    return send_from_directory(
        UPLOAD_DIR, r['stored'], as_attachment=as_att,
        download_name=r['orig_name'] if as_att else None,
        mimetype=r['mime'] or 'application/octet-stream')


@app.delete('/api/attachments/<int:attid>')
def del_attachment(attid):
    db = get_db()
    r = db.execute('SELECT * FROM attachments WHERE id=?', (attid,)).fetchone()
    if not r:
        return bad('附件不存在', 404)
    with _write_lock:
        desk_audit.guard_files(db,[r['entry_id']])
        p = os.path.join(UPLOAD_DIR, r['stored'])
        if os.path.exists(p):
            try:
                os.remove(p)
            except OSError:
                pass
        db.execute('DELETE FROM attachments WHERE id=?', (attid,))
        db.commit()
    return jsonify({'ok': True})


# ---------------------------------------------------------------- tags
@app.get('/api/tags')
def list_tags():
    db = get_db()
    rows = db.execute(
        'SELECT t.*, COUNT(et.entry_id) usage_count FROM tags t '
        'LEFT JOIN entry_tags et ON et.tag_id=t.id '
        'GROUP BY t.id ORDER BY t.id').fetchall()
    return jsonify([rowdict(r) for r in rows])


@app.post('/api/tags')
def add_tag():
    data = request.get_json(force=True)
    name = str(data.get('name') or '').strip()
    color = str(data.get('color') or '#3b82f6')
    if not re.match(r'^#[0-9a-fA-F]{6}$', color):
        return bad('颜色格式不正确')
    if not name:
        return bad('标签名称不能为空')
    db = get_db()
    cur = db.execute('INSERT INTO tags(name, color) VALUES(?,?)', (name, color))
    db.commit()
    return jsonify({'id': cur.lastrowid, 'name': name, 'color': color})


@app.put('/api/tags/<int:tid>')
def upd_tag(tid):
    data = request.get_json(force=True)
    name = str(data.get('name') or '').strip()
    color = str(data.get('color') or '')
    db = get_db()
    if name:
        db.execute('UPDATE tags SET name=? WHERE id=?', (name, tid))
    if re.match(r'^#[0-9a-fA-F]{6}$', color):
        db.execute('UPDATE tags SET color=? WHERE id=?', (color, tid))
    db.commit()
    return jsonify({'ok': True})


@app.delete('/api/tags/<int:tid>')
def del_tag(tid):
    db = get_db()
    with _write_lock:
        db.execute('DELETE FROM entry_tags WHERE tag_id=?', (tid,))
        db.execute('DELETE FROM tags WHERE id=?', (tid,))
        db.commit()
    return jsonify({'ok': True})


# ---------------------------------------------------------------- parties (对方单位)
@app.get('/api/parties')
def list_parties():
    q = str(request.args.get('q') or '').strip()
    db = get_db()
    sql = ('SELECT p.*, '
           '(SELECT COUNT(*) FROM entries e WHERE TRIM(e.party)=p.name) usage_count '
           'FROM parties p')
    args = []
    if q:
        sql += ' WHERE p.name LIKE ? OR p.note LIKE ?'
        args += ['%%%s%%' % q] * 2
    sql += ' ORDER BY p.name COLLATE NOCASE, p.id'
    rows = db.execute(sql, args).fetchall()
    return jsonify([rowdict(r) for r in rows])


@app.post('/api/parties')
def add_party():
    data = request.get_json(force=True, silent=True) or {}
    name = str(data.get('name') or '').strip()
    note = str(data.get('note') or '').strip()
    if not name:
        return bad('名称不能为空')
    db = get_db()
    if db.execute('SELECT 1 FROM parties WHERE name=?', (name,)).fetchone():
        return bad('「%s」已经在档案里了' % name, 409)
    ts = now_iso()
    cur = db.execute('INSERT INTO parties(name, note, created_at, updated_at) '
                     'VALUES(?,?,?,?)', (name, note, ts, ts))
    db.commit()
    row = db.execute('SELECT * FROM parties WHERE id=?', (cur.lastrowid,)).fetchone()
    d = rowdict(row)
    d['usage_count'] = 0
    return jsonify(d)


@app.put('/api/parties/<int:pid>')
def upd_party(pid):
    data = request.get_json(force=True, silent=True) or {}
    db = get_db()
    row = db.execute('SELECT * FROM parties WHERE id=?', (pid,)).fetchone()
    if not row:
        return bad('档案不存在', 404)
    old = row['name']
    name = str(data.get('name') or '').strip() if 'name' in data else old
    note = str(data.get('note') or '').strip() if 'note' in data else (row['note'] or '')
    if not name:
        return bad('名称不能为空')
    with _write_lock:
        if name != old:
            dup = db.execute('SELECT 1 FROM parties WHERE name=? AND id<>?',
                             (name, pid)).fetchone()
            if dup:
                return bad('「%s」已经在档案里了' % name, 409)
        # 先改档案、再改流水：反过来的话，改流水会触发「自动收进档案」的触发器，
        # 抢先把新名字插成另一条档案，接着这条就撞 UNIQUE 了
        db.execute('UPDATE parties SET name=?, note=?, updated_at=? WHERE id=?',
                   (name, note, now_iso(), pid))
        if name != old:
            # 流水里存的是名字文本：改名得一起改，不然档案和账就脱钩了
            db.execute('UPDATE entries SET party=? WHERE TRIM(party)=?', (name, old))
            db.execute('UPDATE entry_items SET party=? WHERE TRIM(party)=?', (name, old))
        db.commit()
    d = rowdict(db.execute('SELECT * FROM parties WHERE id=?', (pid,)).fetchone())
    d['usage_count'] = db.execute('SELECT COUNT(*) FROM entries WHERE TRIM(party)=?',
                                  (name,)).fetchone()[0]
    return jsonify(d)


@app.delete('/api/parties/<int:pid>')
def del_party(pid):
    db = get_db()
    row = db.execute('SELECT name FROM parties WHERE id=?', (pid,)).fetchone()
    if not row:
        return bad('档案不存在', 404)
    with _write_lock:
        # 只删档案，流水里的名字保留（账不能因为整理档案被改）
        db.execute('DELETE FROM parties WHERE id=?', (pid,))
        db.commit()
    return jsonify({'ok': True})


# ---------------------------------------------------------------- deposits (定期)
@app.get('/api/deposits')
def list_deposits():
    cid = request.args.get('company_id', type=int)   # 不传＝全部公司
    db = get_db()
    where = ' WHERE d.company_id=?' if cid else ''
    rows = db.execute(deposit_terms.CURRENT+where+' ORDER BY d.company_id,d.start_date,d.id',
                      (cid,) if cid else ())
    return jsonify([deposit_terms.describe(db,dict(r)) for r in rows])


@app.get('/api/deposits/<int:did>/history')
def deposit_history(did):
    db = get_db()
    try:
        db.execute('BEGIN')
        return jsonify(deposit_terms.history(db,did))
    except ValueError as exc:
        return bad(str(exc),404)


@app.post('/api/deposits')
@app.put('/api/deposits/<int:did>')
@app.post('/api/deposits/<int:did>/renew')
def save_deposit(did=None):
    data = request.get_json(force=True)
    if not isinstance(data,dict):
        return bad('请填写存单信息')
    db = get_db()
    try:
        with _write_lock, db:
            db.execute('BEGIN IMMEDIATE')
            record = deposit_terms.save(db,data,did,renew=bool(did and request.method=='POST'))
        return jsonify(ok=True,**record)
    except ValueError as exc:
        return bad(str(exc))


@app.delete('/api/deposits/<int:did>')
def del_deposit(did):
    db = get_db()
    with _write_lock, db:
        db.execute('BEGIN IMMEDIATE')
        d = deposit_terms.current(db,did) if db.execute('SELECT 1 FROM deposits WHERE id=?',(did,)).fetchone() else None
        if not d:
            return bad('存单已删除',404)
        if (d['term_no']>1 or d['interest_account_id'] or request.args.get('version')) and request.args.get('version')!=deposit_terms.version(d):
            return bad('存单已变更，请刷新后重新核对',409)
        db.execute('DELETE FROM deposits WHERE id=?', (did,))
    return jsonify({'ok': True})


# ---------------------------------------------------------------- rates
@app.put('/api/rates')
def set_rates():
    data = request.get_json(force=True)
    if not isinstance(data, dict):
        return bad('格式错误')
    db = get_db()
    with _write_lock:
        for cur, rate in data.items():
            try:
                r = float(rate)
            except (TypeError, ValueError):
                continue
            if r <= 0:
                continue
            db.execute('INSERT INTO rates(currency, rate) VALUES(?,?) '
                       'ON CONFLICT(currency) DO UPDATE SET rate=excluded.rate',
                       (str(cur).strip().upper(), r))
        db.commit()
    return jsonify({'ok': True})


# ---------------------------------------------------------------- 库存现金 / 盘点
def _cash_book_at(db, company_id, upto=''):
    """各现金账户截至 upto（含当日）的账面余额；company_id 为空＝全部公司"""
    if company_id:
        rows = db.execute(
            "SELECT * FROM accounts WHERE company_id=? AND kind='cash' "
            "ORDER BY sort, id", (company_id,)).fetchall()
    else:
        rows = db.execute(
            "SELECT * FROM accounts WHERE kind='cash' "
            "ORDER BY company_id, sort, id").fetchall()
    out = []
    for a in rows:
        sql = ('SELECT COALESCE(SUM(debit),0) d, COALESCE(SUM(credit),0) c, '
               'COUNT(*) n FROM entries WHERE account_id=? AND pending=0')
        params = [a['id']]
        if upto:
            sql += ' AND date<=?'
            params.append(upto)
        agg = db.execute(sql, params).fetchone()
        book = a['opening'] + agg['d'] - agg['c']
        out.append({**rowdict(a), 'book': book, 'entry_count': agg['n']})
    return out


def _denoms_of(db, item_id):
    return [dict(r) for r in db.execute(
        'SELECT denom, qty FROM cash_count_denoms WHERE item_id=? '
        'ORDER BY denom DESC', (item_id,))]


def _cash_item_calc(it, denoms):
    """统一口径：实有 = 面额合计（有明细时），账面应有 = 上一日 + 未记账收入 - 未记账付出"""
    amt = round(sum((d['denom'] or 0) * (d['qty'] or 0) for d in denoms), 2)
    actual = amt if denoms else round(float(it.get('actual') or 0), 2)
    book = round((it.get('prev_book') or 0) + (it.get('unposted_in') or 0)
                 - (it.get('unposted_out') or 0), 2)
    return {'actual': actual, 'book': book,
            'diff': round(actual - book, 2),
            'white': round(float(it.get('white') or 0), 2)}


def _cash_count_payload(db, cid):
    head = db.execute('SELECT * FROM cash_counts WHERE id=?', (cid,)).fetchone()
    if not head:
        return None
    items = []
    for it in db.execute('SELECT * FROM cash_count_items WHERE count_id=? '
                         'ORDER BY id', (cid,)):
        ds = _denoms_of(db, it['id'])
        calc = _cash_item_calc(rowdict(it), ds)
        items.append({**rowdict(it), **calc, 'denoms': ds})
    return {'count': rowdict(head), 'items': items}


@app.get('/api/cash/book')
def cash_book():
    cid = request.args.get('company_id', type=int)   # 不传＝全部公司
    d = (request.args.get('date') or '').strip()
    if d and not DATE_RE.match(d):
        return bad('日期格式应为 YYYY-MM-DD')
    db = get_db()
    accs = _cash_book_at(db, cid, d)
    return jsonify({'accounts': accs, 'date': d,
                    'total_local': sum(a['book'] for a in accs)})


@app.get('/api/cash/counts')
def list_cash_counts():
    cid = request.args.get('company_id', type=int)   # 不传＝全部公司
    db = get_db()
    rates = {r['currency']: r['rate'] for r in db.execute('SELECT * FROM rates')}
    out = []
    if cid:
        heads = db.execute('SELECT * FROM cash_counts WHERE company_id=? '
                           'ORDER BY count_date DESC, id DESC', (cid,))
    else:
        heads = db.execute('SELECT * FROM cash_counts '
                           'ORDER BY count_date DESC, id DESC')
    for h in heads:
        items = []
        for it in db.execute('SELECT * FROM cash_count_items WHERE count_id=? '
                             'ORDER BY id', (h['id'],)):
            calc = _cash_item_calc(rowdict(it), _denoms_of(db, it['id']))
            items.append({**rowdict(it), **calc})
        fx = lambda cur: rates.get(cur, 1) or 1
        out.append({**rowdict(h),
                    'items': items,
                    'currencies': '/'.join(i['currency'] for i in items),
                    'book_total': round(sum(i['book'] * fx(i['currency']) for i in items), 2),
                    'actual_total': round(sum(i['actual'] * fx(i['currency']) for i in items), 2),
                    'diff_total': round(sum(i['diff'] * fx(i['currency']) for i in items), 2),
                    'white_total': round(sum(i['white'] * fx(i['currency']) for i in items), 2)})
    return jsonify(out)


@app.get('/api/cash/counts/<int:cid>')
def get_cash_count(cid):
    data = _cash_count_payload(get_db(), cid)
    if not data:
        return bad('盘点单不存在', 404)
    return jsonify(data)


def _save_cash_items(db, cid, items):
    db.execute('DELETE FROM cash_count_denoms WHERE item_id IN '
               '(SELECT id FROM cash_count_items WHERE count_id=?)', (cid,))
    db.execute('DELETE FROM cash_count_items WHERE count_id=?', (cid,))
    for it in items:
        cur = str(it.get('currency') or '').upper().strip()
        if not cur:
            continue
        denoms = []
        for d in (it.get('denoms') or []):
            try:
                dv, qv = float(d.get('denom') or 0), float(d.get('qty') or 0)
            except (TypeError, ValueError):
                continue
            if dv and qv:
                denoms.append({'denom': dv, 'qty': qv})
        calc = _cash_item_calc(it, denoms)
        item_id = db.execute(
            'INSERT INTO cash_count_items(count_id,currency,prev_book,unposted_in,'
            'unposted_out,actual,white,reason,adj_paid,report_book) '
            'VALUES(?,?,?,?,?,?,?,?,?,?)',
            (cid, cur, float(it.get('prev_book') or 0),
             float(it.get('unposted_in') or 0), float(it.get('unposted_out') or 0),
             calc['actual'], float(it.get('white') or 0),
             str(it.get('reason') or ''), float(it.get('adj_paid') or 0),
             float(it.get('report_book') or 0))).lastrowid
        for d in denoms:
            db.execute('INSERT INTO cash_count_denoms(item_id,denom,qty) '
                       'VALUES(?,?,?)', (item_id, d['denom'], d['qty']))


@app.post('/api/cash/counts')
def add_cash_count():
    data = request.get_json(force=True)
    cid_company = data.get('company_id')
    day = str(data.get('count_date') or '').strip()
    if not cid_company:
        return bad('缺少 company_id')
    if not DATE_RE.match(day):
        return bad('盘点日期格式应为 YYYY-MM-DD')
    items = data.get('items') or []
    if not items:
        return bad('至少要有一个币种的盘点记录')
    db = get_db()
    try:
        with _write_lock:
            cid = db.execute(
                'INSERT INTO cash_counts(company_id,count_date,person,supervisor,'
                'note,created_at) VALUES(?,?,?,?,?,?)',
                (cid_company, day, str(data.get('person') or ''),
                 str(data.get('supervisor') or ''), str(data.get('note') or ''),
                 now_iso())).lastrowid
            _save_cash_items(db, cid, items)
            db.commit()
    except sqlite3.Error as e:
        db.rollback()
        return bad(f'保存失败：{e}', 500)
    return jsonify({'id': cid})


@app.put('/api/cash/counts/<int:cid>')
def upd_cash_count(cid):
    data = request.get_json(force=True)
    day = str(data.get('count_date') or '').strip()
    if day and not DATE_RE.match(day):
        return bad('盘点日期格式应为 YYYY-MM-DD')
    db = get_db()
    row = db.execute('SELECT * FROM cash_counts WHERE id=?', (cid,)).fetchone()
    if not row:
        return bad('盘点单不存在', 404)
    try:
        with _write_lock:
            db.execute(
                'UPDATE cash_counts SET count_date=?, person=?, supervisor=?, note=? '
                'WHERE id=?',
                (day or row['count_date'],
                 str(data.get('person') or ''), str(data.get('supervisor') or ''),
                 str(data.get('note') or ''), cid))
            if data.get('items') is not None:
                _save_cash_items(db, cid, data.get('items') or [])
            db.commit()
    except sqlite3.Error as e:
        db.rollback()
        return bad(f'保存失败：{e}', 500)
    return jsonify({'ok': True})


@app.delete('/api/cash/counts/<int:cid>')
def del_cash_count(cid):
    db = get_db()
    with _write_lock:
        db.execute('DELETE FROM cash_count_denoms WHERE item_id IN '
                   '(SELECT id FROM cash_count_items WHERE count_id=?)', (cid,))
        db.execute('DELETE FROM cash_count_items WHERE count_id=?', (cid,))
        db.execute('DELETE FROM cash_counts WHERE id=?', (cid,))
        db.commit()
    return jsonify({'ok': True})


@app.get('/api/export/cash-counts')
def export_cash_counts():
    """盘点表导出（Excel）
    参数：company_id 必填；from / to 可选（按盘点日期过滤）；id 可选（只导这一张）
    三个工作表：盘点汇总（折 MOP）／盘点明细（原币）／面额明细（每张单一个块）
    """
    import io as _io
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.properties import PageSetupProperties

    cid = request.args.get('company_id', type=int)
    if not cid:
        return bad('缺少 company_id')
    frm = (request.args.get('from') or '').strip()
    to = (request.args.get('to') or '').strip()
    only_id = request.args.get('id', type=int)
    for d in (frm, to):
        if not d:
            continue
        try:
            datetime.strptime(d, '%Y-%m-%d')
        except ValueError:
            return bad('日期格式应为 YYYY-MM-DD（且必须是真实日期）')

    db = get_db()
    cp = db.execute('SELECT * FROM companies WHERE id=?', (cid,)).fetchone()
    if not cp:
        return bad('公司不存在', 404)
    rates = {r['currency']: r['rate'] for r in db.execute('SELECT * FROM rates')}
    fx = lambda cur: (rates.get(cur) or 1)
    company = cp['name']

    sql = 'SELECT * FROM cash_counts WHERE company_id=?'
    args = [cid]
    if only_id:
        sql += ' AND id=?'
        args.append(only_id)
    if frm:
        sql += ' AND count_date>=?'
        args.append(frm)
    if to:
        sql += ' AND count_date<=?'
        args.append(to)
    sql += ' ORDER BY count_date, id'
    heads = db.execute(sql, args).fetchall()

    blocks = []                      # [(head, [item+calc+denoms])]
    for h in heads:
        items = []
        for it in db.execute('SELECT * FROM cash_count_items WHERE count_id=? '
                             'ORDER BY id', (h['id'],)):
            ds = _denoms_of(db, it['id'])
            items.append({**rowdict(it), **_cash_item_calc(rowdict(it), ds),
                          'denoms': ds})
        if items:
            blocks.append((rowdict(h), items))

    # ---------- 样式
    FN = '微软雅黑'
    thin = Side(style='thin', color='BFBFBF')
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    base = Font(name=FN, size=10)
    bold = Font(name=FN, size=10, bold=True)
    right = Alignment(horizontal='right', vertical='center')
    ctr = Alignment(horizontal='center', vertical='center')
    wrap = Alignment(horizontal='left', vertical='center', wrap_text=True)
    money = '#,##0.00'

    def head_row(ws, r, cols, widths=None, fill='4472C4'):
        for i, t in enumerate(cols, 1):
            c = ws.cell(r, i, t)
            c.font = Font(name=FN, size=10, bold=True, color='FFFFFF')
            c.fill = PatternFill('solid', fgColor=fill)
            c.alignment = ctr
            c.border = box
        ws.row_dimensions[r].height = 26
        if widths:
            for i, w in enumerate(widths, 1):
                ws.column_dimensions[get_column_letter(i)].width = w

    def title_row(ws, r, text, ncols, size=14):
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=ncols)
        c = ws.cell(r, 1, text)
        c.font = Font(name=FN, size=size, bold=True, color='1F4E79')
        c.alignment = Alignment(horizontal='center', vertical='center')
        ws.row_dimensions[r].height = 28

    wb = Workbook()

    # ========== Sheet1 盘点汇总（一行一张单，折 MOP） ==========
    ws = wb.active
    ws.title = '盘点汇总'
    ws.sheet_view.showGridLines = False
    ncol = 10
    title_row(ws, 1, f'{company}　现金盘点表', ncol)
    title_row(ws, 2, f'期间：{frm or "不限"} ~ {to or "不限"}　　币种金额已按设置汇率折 MOP', ncol, 9)
    head_row(ws, 4, ['盘点日期', '币种', '账面应有(折MOP)', '盘点实有(折MOP)',
                     '差异(折MOP)', '白条抵库(折MOP)', '结果', '盘点人', '监盘人', '备注'],
             [13, 12, 17, 17, 15, 16, 10, 12, 12, 28])
    r = 5
    s_book = s_act = s_diff = s_white = 0.0
    for h, items in blocks:
        book = sum(i['book'] * fx(i['currency']) for i in items)
        act = sum(i['actual'] * fx(i['currency']) for i in items)
        white = sum(i['white'] * fx(i['currency']) for i in items)
        diff = act - book
        s_book += book
        s_act += act
        s_diff += diff
        s_white += white
        cur_txt = '/'.join(dict.fromkeys(i['currency'] for i in items))
        vals = [h['count_date'], cur_txt, book, act, diff, white,
                '盘盈' if diff > 0.005 else ('盘亏' if diff < -0.005 else '相符'),
                h['person'] or '', h['supervisor'] or '', h['note'] or '']
        for c, v in enumerate(vals, 1):
            cell = ws.cell(r, c, v)
            cell.border = box
            cell.font = base
            cell.alignment = wrap if c == 10 else (right if c in (3, 4, 5, 6) else ctr)
            if c in (3, 4, 5, 6):
                cell.number_format = money
            if c == 5 and abs(diff) > 0.005:
                cell.font = Font(name=FN, size=10, bold=True,
                                 color='C0392B' if diff < 0 else '19753C')
        r += 1
    if not blocks:
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=ncol)
        c = ws.cell(r, 1, '该期间没有盘点记录')
        c.font = base
        c.alignment = ctr
        r += 1
    # 合计
    ws.cell(r, 1, '合计（折 MOP）').font = bold
    ws.cell(r, 1).alignment = ctr
    ws.cell(r, 1).border = box
    for c in (2, 7, 8, 9, 10):
        ws.cell(r, c).border = box
    for c, v in ((3, s_book), (4, s_act), (5, s_diff), (6, s_white)):
        cell = ws.cell(r, c, round(v, 2))
        cell.font = bold
        cell.border = box
        cell.alignment = right
        cell.number_format = money
        cell.fill = PatternFill('solid', fgColor='F2F2F2')
    for c in (1, 2, 7, 8, 9, 10):
        ws.cell(r, c).fill = PatternFill('solid', fgColor='F2F2F2')
    ws.freeze_panes = 'A5'

    # ========== Sheet2 盘点明细（原币逐币种） ==========
    ws2 = wb.create_sheet('盘点明细')
    ws2.sheet_view.showGridLines = False
    cols2 = ['盘点日期', '币种', '上一日账面库存', '未记账收入', '未记账付出',
             '账面应有', '盘点实有', '差异', '白条抵库', '差异原因', '盘点人', '监盘人']
    title_row(ws2, 1, f'{company}　盘点明细（原币）', len(cols2))
    head_row(ws2, 3, cols2, [13, 8, 15, 13, 13, 14, 14, 13, 12, 30, 11, 11])
    r = 4
    for h, items in blocks:
        for it in items:
            vals = [h['count_date'], it['currency'], it['prev_book'],
                    it['unposted_in'], it['unposted_out'], it['book'],
                    it['actual'], it['diff'], it['white'], it['reason'] or '',
                    h['person'] or '', h['supervisor'] or '']
            for c, v in enumerate(vals, 1):
                cell = ws2.cell(r, c, v)
                cell.border = box
                cell.font = base
                cell.alignment = wrap if c == 10 else (right if 3 <= c <= 9 else ctr)
                if 3 <= c <= 9:
                    cell.number_format = money
                if c == 8 and abs(it['diff']) > 0.005:
                    cell.font = Font(name=FN, size=10, bold=True, color='C0392B')
            r += 1
    ws2.freeze_panes = 'A4'

    # ========== Sheet3 面额明细（每张单一个块） ==========
    ws3 = wb.create_sheet('面额明细')
    ws3.sheet_view.showGridLines = False
    ncol3 = len(CASH_DENOMS) + 3
    title_row(ws3, 1, f'{company}　面额明细（张数 × 面额）', ncol3)
    ws3.column_dimensions['A'].width = 13
    ws3.column_dimensions['B'].width = 8
    for i in range(3, 2 + len(CASH_DENOMS) + 1):
        ws3.column_dimensions[get_column_letter(i)].width = 8
    ws3.column_dimensions[get_column_letter(len(CASH_DENOMS) + 4)].width = 14
    r = 3
    for h, items in blocks:
        ws3.merge_cells(start_row=r, start_column=1, end_row=r, end_column=ncol3)
        tc = ws3.cell(r, 1, f'▍{h["count_date"]}　盘点人：{h["person"] or "—"}'
                            f'　监盘人：{h["supervisor"] or "—"}'
                            f'　实有合计（折 MOP）：'
                            f'{sum(i["actual"] * fx(i["currency"]) for i in items):,.2f}')
        tc.font = Font(name=FN, size=11, bold=True, color='1F4E79')
        tc.fill = PatternFill('solid', fgColor='DCE6F1')
        tc.alignment = Alignment(horizontal='left', vertical='center')
        ws3.row_dimensions[r].height = 22
        r += 1
        hd = ['币种'] + [f'{d:g}' for d in CASH_DENOMS] + ['张数合计', '金额合计']
        for c, v in enumerate(hd, 1):
            cell = ws3.cell(r, c, v)
            cell.font = Font(name=FN, size=10, bold=True, color='FFFFFF')
            cell.fill = PatternFill('solid', fgColor='4472C4')
            cell.alignment = ctr
            cell.border = box
        r += 1
        for it in items:
            qmap = {d['denom']: d['qty'] for d in it['denoms']}
            ws3.cell(r, 1, it['currency']).alignment = ctr
            ws3.cell(r, 1).border = box
            ws3.cell(r, 1).font = base
            tot = 0.0
            nq = 0
            for c, dv in enumerate(CASH_DENOMS, 2):
                q = qmap.get(dv, 0) or 0
                tot += dv * q
                nq += q
                cell = ws3.cell(r, c, q if q else None)
                cell.alignment = ctr
                cell.border = box
                cell.font = base
                cell.number_format = '0.####'
            c1 = ws3.cell(r, len(CASH_DENOMS) + 2, nq or None)
            c1.alignment = ctr
            c1.border = box
            c1.font = base
            c2 = ws3.cell(r, len(CASH_DENOMS) + 3, round(it['actual'], 2))
            c2.number_format = money
            c2.alignment = right
            c2.border = box
            c2.font = bold
            r += 1
        # 无面额明细（只填了金额的老单）也给一行，金额仍有意义
        r += 1

    for w in wb.worksheets:
        w.page_setup.orientation = 'landscape'
        w.page_setup.fitToWidth = 1
        w.page_setup.fitToHeight = 0
        w.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
        w.print_options.horizontalCentered = True

    buf = _io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    span = f'{frm or "全部"}~{to or "全部"}' if (frm or to) else '全部'
    safe = re.sub(r'[\\/:*?"<>|]', '_', company)
    fname = f'{safe}_现金盘点表_{span}_{date.today():%Y%m%d}.xlsx'
    return send_file(buf, as_attachment=True, download_name=fname,
                     mimetype='application/vnd.openxmlformats-officedocument'
                              '.spreadsheetml.sheet')



# ---------------------------------------------------------------- dashboard
@app.get('/api/dashboard')
def dashboard():
    cid = request.args.get('company_id', type=int)   # 不传＝全部公司
    db = get_db()
    accs_row = (db.execute('SELECT * FROM accounts WHERE company_id=? '
                           'ORDER BY sort, id', (cid,)) if cid else
                db.execute('SELECT * FROM accounts ORDER BY company_id, sort, id'))
    accounts = []
    for a in accs_row:
        agg = db.execute(
            'SELECT COALESCE(SUM(debit),0) d, COALESCE(SUM(credit),0) c, '
            'COALESCE(SUM(CASE WHEN pending=1 THEN debit END),0) pd, '
            'COALESCE(SUM(CASE WHEN pending=1 THEN credit END),0) pc, '
            'COUNT(*) n FROM entries WHERE account_id=?',
            (a['id'],)).fetchone()
        book = a['opening'] + agg['d'] - agg['c']
        bank = book + agg['pc'] - agg['pd']
        # 注意：'bank' 在 accounts 表里是「开户行名称」，计算出来的银行余额必须用
        # 另一个键（bank_bal），否则会把行名覆盖成浮点数，前端就显示出
        # 「310561.69999999995」这种位数过多的数字。
        accounts.append({**rowdict(a),
                         'book': round(book, 2), 'bank_bal': round(bank, 2),
                         'pending_debit': round(agg['pd'], 2),
                         'pending_credit': round(agg['pc'], 2),
                         'entry_count': agg['n']})
    if cid:
        monthly = [rowdict(r) for r in db.execute(
            'SELECT substr(e.date,1,7) month, e.account_id, '
            'COALESCE(SUM(e.debit),0) debit, COALESCE(SUM(e.credit),0) credit '
            'FROM entries e JOIN accounts a ON a.id=e.account_id '
            'WHERE a.company_id=? GROUP BY month, e.account_id ORDER BY month',
            (cid,))]
    else:
        monthly = [rowdict(r) for r in db.execute(
            'SELECT substr(e.date,1,7) month, e.account_id, '
            'COALESCE(SUM(e.debit),0) debit, COALESCE(SUM(e.credit),0) credit '
            'FROM entries e JOIN accounts a ON a.id=e.account_id '
            'GROUP BY month, e.account_id ORDER BY month')]
    if cid:
        tag_counts = {r['tag_id']: r['c'] for r in db.execute(
            'SELECT et.tag_id, COUNT(*) c FROM entry_tags et '
            'JOIN entries e ON e.id=et.entry_id '
            'JOIN accounts a ON a.id=e.account_id '
            'WHERE a.company_id=? GROUP BY et.tag_id', (cid,))}
    else:
        tag_counts = {r['tag_id']: r['c'] for r in db.execute(
            'SELECT et.tag_id, COUNT(*) c FROM entry_tags et '
            'JOIN entries e ON e.id=et.entry_id '
            'JOIN accounts a ON a.id=e.account_id GROUP BY et.tag_id')}
    if cid:
        deposits = [rowdict(r) for r in db.execute(
            'SELECT * FROM deposits WHERE company_id=? ORDER BY start_date, id',
            (cid,))]
    else:
        deposits = [rowdict(r) for r in db.execute(
            'SELECT * FROM deposits ORDER BY company_id, start_date, id')]
    # 库存现金：按币种汇总 + 最近一次盘点
    cash_accs = [a for a in accounts if (a.get('kind') or 'bank') == 'cash']
    cash_by_cur = {}
    for a in cash_accs:
        o = cash_by_cur.setdefault(a['currency'], {'book': 0.0, 'n': 0})
        o['book'] += a['book']
        o['n'] += 1
    if cid:
        last_count = db.execute(
            'SELECT * FROM cash_counts WHERE company_id=? '
            'ORDER BY count_date DESC, id DESC LIMIT 1', (cid,)).fetchone()
    else:
        last_count = db.execute(
            'SELECT * FROM cash_counts '
            'ORDER BY count_date DESC, id DESC LIMIT 1').fetchone()
    cash_last = None
    if last_count:
        pl = _cash_count_payload(db, last_count['id'])
        cash_last = {'count': pl['count'],
                     'items': [{k: v for k, v in i.items() if k != 'denoms'}
                               for i in pl['items']]}
    return jsonify({'accounts': accounts, 'monthly': monthly,
                    'tag_counts': tag_counts, 'deposits': deposits,
                    'cash': {'by_currency': cash_by_cur,
                             'account_count': len(cash_accs),
                             'last_count': cash_last}})


@app.get('/api/account_balances')
def account_balances():
    """每个账户的「当前余额」：book＝账面（含未兑现/未到账），
    actual＝实际余额（银行实际到账口径；现金账户两者相同）。
    公司与账户页用它显示最新余额，不必逐户打开流水。"""
    db = get_db()
    rows = db.execute(
        "SELECT a.id, a.opening, a.kind, "
        "COALESCE(SUM(e.debit),0) d, COALESCE(SUM(e.credit),0) c, "
        "COALESCE(SUM(CASE WHEN e.pending=1 THEN e.debit END),0) pd, "
        "COALESCE(SUM(CASE WHEN e.pending=1 THEN e.credit END),0) pc, "
        "COUNT(e.id) n "
        "FROM accounts a LEFT JOIN entries e ON e.account_id=a.id "
        "GROUP BY a.id").fetchall()
    out = {}
    for r in rows:
        book = round(float(r['opening'] or 0) + r['d'] - r['c'], 2)
        actual = round(book - r['pd'] + r['pc'], 2)
        is_cash = (r['kind'] or 'bank') == 'cash'
        out[r['id']] = {'book': book,
                        'bank_bal': actual,
                        'actual': book if is_cash else actual,
                        'pending': round(actual - book, 2),
                        'entry_count': r['n']}
    return jsonify({'balances': out})


# ---------------------------------------------------------------- search
@app.get('/api/search')
def search():
    q = str(request.args.get('q') or '').strip()
    tag_id = request.args.get('tag_id', type=int)
    company_id = request.args.get('company_id', type=int)
    conds, params = [], []
    if q:
        like = f'%{q}%'
        conds.append('(e.description LIKE ? OR e.check_no LIKE ? OR '
                     'e.party LIKE ? OR e.project LIKE ?)')
        params += [like, like, like, like]
    if tag_id:
        conds.append('e.id IN (SELECT entry_id FROM entry_tags WHERE tag_id=?)')
        params.append(tag_id)
    if company_id:
        conds.append('a.company_id=?')
        params.append(company_id)
    if not conds:
        return bad('请输入搜索内容')
    sql = ('SELECT e.*, a.name account_name, a.currency, c.name company_name '
           'FROM entries e JOIN accounts a ON a.id=e.account_id '
           'JOIN companies c ON c.id=a.company_id WHERE '
           + ' AND '.join(conds) +
           ' ORDER BY e.date DESC, e.id DESC LIMIT 200')
    db = get_db()
    rows = db.execute(sql, params).fetchall()
    return jsonify(serialize_entries(db, rows))


# ---------------------------------------------------------------- BIP 收付款单导入表
BIP_NOTICE = ('*导入须知:\n'
    '1.表格中不能增、删、改列及固有内容，可以适当修改行数\n'
    '2.所有内容必须为文本格式;表格中有多个档案名称字段是为了实现多语,如果没有多语只录第一个名称字段即可\n'
    '3.枚举项输入错误时，则按默认值处理;勾选框的导入需输入N、Y;日期类型填写示例：2022-05-17;时间类型填写示例：2022-05-17 00:00:00;参照档案支持按照编码或名称导入，名称有重复时则可按照编码导入。针对物料多版本字段，如果没有填写版本号字段取值则自动赋值为匹配到数据中的最新版本；比如同一物料版本1、2、3的名称分别为A、A、B，导入A则自动按照版本2赋值。\n'
    '4.导入带有子、孙表的档案时，主、子、孙区域之间必须有一空行，主、子表对应数据在第一列填写相同的行号，主子每一行每一列都需要增加行号，子、孙对应数据在子表末尾行号列、孙表第一列填写相同的行号')


def _bip_company_base(cid):
    """公司组织本币：沿用月度资金计划配置（澳门公司 MOP、内地公司 CNY）。"""
    try:
        import desk_subjects
        c, _codes = desk_subjects.catalog()
        return c.COMPANIES.get(cid, {}).get('cur', 'CNY')
    except Exception:
        return 'CNY'


def _bip_project(db, cid, text, party, direction):
    """按月度资金计划的同一套规则补项目；未命中兜底到其他经营流入/支出。"""
    import desk_subjects
    _c, codes = desk_subjects.catalog()
    code = None
    try:
        res = desk_subjects.suggest(db, cid, [dict(text=text or '', party=party or '',
                                                   direction=direction, project='')])
        item = res['items'][0]
        if item.get('reason') != '不计入计划':
            code = item.get('code')
    except KeyError:
        code = desk_subjects.fallback(text or '', direction)
    if not code or code not in codes or codes[code].get('direction') != direction:
        code = 25 if direction == 'in' else 58
    return f'【计划{code}】{codes[code]["name"]}'


def _bip_workbook(kind, bills):
    """按 BIP 模板原样出表：第1行须知、第2行主表字段、第4行子表字段；
    主表数据从第5行起，空一行后是子表数据，第一列手工码相同。"""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment
    wb = Workbook()
    ws = wb.active
    ws.title = 'Sheet1'
    pay = kind == 'pay'
    ws['A1'] = BIP_NOTICE
    ws['A1'].alignment = Alignment(wrap_text=True, vertical='top')
    if pay:
        ws['A2'] = '"cmp_paybill__$head,pk_org,bill_date"'
        ws['B2'] = '* 财务组织'
        ws['C2'] = '* 单据日期'
        ws['A4'] = '"items,pk_currtype,memo,local_rate,pay_primal,pay_local,bankroll_projet"'
        heads = ['* 币种', '* 摘要', '* 组织本币汇率',
                 '* 付款原币金额', '* 付款组织本币金额', '* 资金计划项目']
    else:
        ws['A2'] = '"cmp_recbill__$head,pk_org,bill_date"'
        ws['B2'] = '* 结算财务组织'
        ws['C2'] = '* 单据日期'
        ws['A4'] = '"items,bankroll_projet,pk_currtype,local_rate,rec_primal,rec_local"'
        heads = ['* 资金计划项目', '* 币种', '* 组织本币汇率',
                 '* 收款原币金额', '* 组织本币金额']
    for j, h in enumerate(heads, 2):
        ws.cell(4, j, h)
    ws.column_dimensions['A'].width = 200
    for col in ('B', 'C', 'D', 'E', 'F', 'G'):
        ws.column_dimensions[col].width = 10
    for i, b in enumerate(bills, 1):
        row = 4 + i
        ws.cell(row, 1, str(i))
        ws.cell(row, 2, b['org'])
        ws.cell(row, 3, b['date'])
    r = 5 + len(bills) + 1          # 主、子表之间必须有一空行
    for i, b in enumerate(bills, 1):
        for cur, memo, rate, primal, local, proj in b['items']:
            vals = ([str(i), cur, memo, rate, primal, local, proj] if pay
                    else [str(i), proj, cur, rate, primal, local])
            for j, v in enumerate(vals, 1):
                ws.cell(r, j, v)
            r += 1
    for row in ws.iter_rows(min_row=1, max_row=max(r - 1, 4), min_col=1, max_col=7):
        for cell in row:
            if cell.value is not None:
                cell.number_format = '@'
    return wb


@app.get('/api/export/bip')
def export_bip():
    """按 BIP 收付款单导入模板导出 zip：资金付款.xlsx / 资金收款.xlsx。
    口径：所选公司+期间、仅已入账（pending=0）；排除摘要/对方含「下拨」的集团下拨；
    借方→收款单，贷方→付款单；资金计划项目优先取流水已填，否则按公司规则自动补。"""
    from decimal import Decimal, ROUND_HALF_UP
    db = get_db()
    frm = (request.args.get('from') or '').strip()
    to = (request.args.get('to') or '').strip()
    if frm and not DATE_RE.match(frm):
        return bad('开始日期格式应为 YYYY-MM-DD')
    if to and not DATE_RE.match(to):
        return bad('结束日期格式应为 YYYY-MM-DD')
    if frm and to and frm > to:
        return bad('开始日期不能晚于结束日期')
    ids = []
    for x in (request.args.get('companies') or '').split(','):
        if x.strip().isdigit() and int(x) not in ids:
            ids.append(int(x))
    comps = {r['id']: r['name'] for r in db.execute('SELECT id, name FROM companies')}
    ids = [i for i in ids if i in comps]
    if not ids:
        return bad('请至少选择一家公司')
    rates = {r['currency']: float(r['rate']) for r in db.execute('SELECT currency, rate FROM rates')}
    where = ['e.pending=0', '(e.debit>0 OR e.credit>0)',
             f"a.company_id IN ({','.join('?' * len(ids))})"]
    args = list(ids)
    if frm:
        where.append('e.date>=?')
        args.append(frm)
    if to:
        where.append('e.date<=?')
        args.append(to)
    rows = db.execute(
        'SELECT e.id, e.date, e.description, e.party, e.debit, e.credit, e.project, '
        'a.currency, a.company_id cid FROM entries e '
        'JOIN accounts a ON a.id=e.account_id WHERE ' + ' AND '.join(where) +
        ' ORDER BY e.date, a.company_id, a.id, e.id', args).fetchall()
    eids = [r['id'] for r in rows]
    items_map = {}
    for k in range(0, len(eids), 800):
        chunk = eids[k:k + 800]
        for it in db.execute(
                'SELECT entry_id, description, amount FROM entry_items '
                f'WHERE entry_id IN ({",".join("?" * len(chunk))}) ORDER BY entry_id, seq, id',
                chunk):
            items_map.setdefault(it['entry_id'], []).append(it)
    pay_bills, rec_bills = [], []
    base_cache = {}
    for r in rows:
        desc = (r['description'] or '').strip()
        party = (r['party'] or '').strip()
        proj0 = (r['project'] or '').strip()
        if '下拨' in desc or '下拨' in party or '下拨' in proj0:
            continue                      # 集团下拨不上传 BIP
        cid = r['cid']
        direction = 'in' if (r['debit'] or 0) > 0 else 'out'
        cur = (r['currency'] or '').strip()
        base = base_cache.get(cid)
        if base is None:
            base = base_cache[cid] = _bip_company_base(cid)
        if cur not in rates or base not in rates:
            return bad(f'缺少币种汇率：{cur if cur not in rates else base}')
        if cur == base:
            rate = Decimal(1)
        else:
            rate = (Decimal(str(rates[cur])) / Decimal(str(rates[base]))).quantize(
                Decimal('0.0001'), rounding=ROUND_HALF_UP)
        rate_s = format(rate.normalize(), 'f')
        project = proj0 or _bip_project(db, cid, desc, party, direction)
        primal = Decimal(str(r['debit'] if direction == 'in' else r['credit']))
        local = (primal * rate).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        lines = []
        subs = [s for s in items_map.get(r['id'], []) if (s['amount'] or 0) > 0]
        if subs:
            for s in subs:
                amt = Decimal(str(s['amount']))
                sub_local = (amt * rate).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
                memo = (s['description'] or desc or '（无摘要）').strip()
                lines.append((cur, memo, rate_s, f'{amt:.2f}', f'{sub_local:.2f}', project))
        else:
            lines.append((cur, desc or '（无摘要）', rate_s, f'{primal:.2f}', f'{local:.2f}', project))
        bill = dict(org=comps[cid], date=r['date'], items=lines)
        (rec_bills if direction == 'in' else pay_bills).append(bill)
    files = []
    if pay_bills:
        files.append(('资金付款.xlsx', _bip_workbook('pay', pay_bills)))
    if rec_bills:
        files.append(('资金收款.xlsx', _bip_workbook('rec', rec_bills)))
    if not files:
        return bad('所选范围没有可导出的已入账流水（已排除未兑现/未到账及集团下拨）')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        for name, book in files:
            b = io.BytesIO()
            book.save(b)
            z.writestr(name, b.getvalue())
    buf.seek(0)
    span = f'{frm or "不限"}至{to or "最新"}'
    return send_file(buf, as_attachment=True, download_name=f'BIP导入_{span}.zip',
                     mimetype='application/zip')


# ---------------------------------------------------------------- export / backup
@app.get('/api/export/excel')
def export_excel():
    """?type=journal&account_id=N&from=YYYY-MM-DD&to=YYYY-MM-DD&tag_id=N&q=&group=1
       → 与界面一致的流水表：所选日期范围、只含已入账（未兑现/未到账不导出）、
         余额与合计均为公式
       ?type=deposits&company_id=N → 定期存款（天数/利息为公式）
       ?type=master&from=&to=&companies=1,2 → 全量导出：每个公司一个 Excel
                                 （目录页=账户余额目录 + 各账户余额跳转 + 每账户一页 + 定期存款）
                                 多公司时打包为 zip；默认本月、全部公司
                                 &sheets=4,5,8 只导出这些账户页（缺省＝全部）
                                 &dep=1,2 这些公司附带「定期存款」页（dep=0 表示都不带）
                                 &acc=4:起:止 给单个账户页单独指定期间
       无 type → 同 master"""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.properties import PageSetupProperties

    db = get_db()
    etype = request.args.get('type') or 'all'
    frm = (request.args.get('from') or '').strip()
    to = (request.args.get('to') or '').strip()
    if frm and not DATE_RE.match(frm):
        return bad('开始日期格式应为 YYYY-MM-DD')
    if to and not DATE_RE.match(to):
        return bad('结束日期格式应为 YYYY-MM-DD')
    tag_id = request.args.get('tag_id', type=int)
    q = (request.args.get('q') or '').strip()
    group = request.args.get('group') in ('1', 'true', 'yes')
    tag_name = ''
    if tag_id:
        tr = db.execute('SELECT name FROM tags WHERE id=?', (tag_id,)).fetchone()
        tag_name = tr['name'] if tr else ''

    # 每个工作表可单独指定日期：acc=4:2026-10-01:2026-10-31;5:2026-01-01:2026-12-31
    # 未出现在这里的账户沿用整体 from/to
    per_acc = {}
    for chunk in (request.args.get('acc') or '').split(';'):
        chunk = chunk.strip()
        if not chunk:
            continue
        parts = chunk.split(':')
        if len(parts) != 3 or not parts[0].strip().isdigit():
            continue
        _f, _t = parts[1].strip(), parts[2].strip()
        if (_f and not DATE_RE.match(_f)) or (_t and not DATE_RE.match(_t)):
            return bad('账户单独日期格式应为 YYYY-MM-DD')
        if _f or _t:
            per_acc[int(parts[0])] = (_f, _t)

    # 选择要导出哪些工作表：sheets=4,5,8（账户 id，决定每账户一页）
    #                       dep=1,2（这些公司额外导出「定期存款」页；0 表示都不导出）
    # 两者都不传＝全出（兼容旧调用）
    sel_sheets = None
    if request.args.get('sheets') is not None:
        sel_sheets = set()
        for chunk in (request.args.get('sheets') or '').split(';'):
            for x in chunk.split(','):
                x = x.strip()
                if x.isdigit():
                    sel_sheets.add(int(x))
    sel_dep = None
    if request.args.get('dep') is not None:
        sel_dep = {int(x) for x in (request.args.get('dep') or '').split(',')
                   if x.strip().isdigit()}

    wb = Workbook()
    thin = Side(style='thin', color='D9DEE7')
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    head_fill = PatternFill('solid', fgColor='1F4E79')
    group_fill = PatternFill('solid', fgColor='EAF1F8')
    month_fill = PatternFill('solid', fgColor='F1F5F9')
    sum_fill = PatternFill('solid', fgColor='EDF2F9')
    pending_fill = PatternFill('solid', fgColor='FDEDEC')
    open_fill = PatternFill('solid', fgColor='F8FAFC')
    head_font = Font(bold=True, color='FFFFFF', size=12)
    title_font = Font(bold=True, size=16, color='1F4E79')
    sub_font = Font(size=11, color='64748B')
    base_font = Font(size=12)
    bold = Font(bold=True, size=12)
    bold_blue = Font(bold=True, size=12, color='1F4E79')
    gray_it = Font(color='808080', size=12)
    FONT_NAME = '微软雅黑'
    green_font = Font(color='0A7D5A', size=12)
    red_font = Font(color='C0392B', size=12)
    hint_font = Font(color='94A3B8', size=12)
    gray_font = Font(color='64748B', size=12)
    pending_font = Font(color='C0392B', size=12)
    money_fmt = '#,##0.00;[Red](#,##0.00)'
    ctr = Alignment(horizontal='center', vertical='center')
    left_wrap = Alignment(horizontal='left', vertical='center', wrap_text=True)
    right = Alignment(horizontal='right', vertical='center')
    ncol = 9

    def style_header(ws, row, cols):
        for c in range(1, cols + 1):
            cell = ws.cell(row, c)
            cell.font = head_font
            cell.fill = head_fill
            cell.alignment = Alignment(horizontal='center', vertical='center')
            cell.border = border

    def block_row(ws, r, c1, c2, value=None, fill=None, font=None, align=None):
        if c2 > c1:
            ws.merge_cells(start_row=r, start_column=c1, end_row=r, end_column=c2)
        for c in range(c1, c2 + 1):
            cell = ws.cell(r, c)
            cell.border = border
            if fill is not None:
                cell.fill = fill
            if font is not None:
                cell.font = font
            if align is not None:
                cell.alignment = align
        if value is not None:
            ws.cell(r, c1, value)

    def fill_row(ws, r, c1, c2, fill):
        """只补底色和边框，不做合并 —— 用来把合并块与数值块之间的空列涂满，
        避免合计行中间出现白色缺口。"""
        for c in range(c1, c2 + 1):
            cell = ws.cell(r, c)
            cell.border = border
            cell.fill = fill

    def journal_accounts(where='', params=()):
        return db.execute(
            'SELECT a.*, c.name company_name FROM accounts a '
            'JOIN companies c ON c.id=a.company_id ' + where +
            ' ORDER BY c.sort, c.id, a.sort, a.id', params).fetchall()

    # ---------- 账页列定义（改列只需改这里） ----------
    C_DATE, C_NO, C_DESC, C_PARTY = 1, 2, 3, 4
    C_DEBIT, C_CREDIT, C_BAL, C_TAG, C_STATUS = 5, 6, 7, 8, 9
    L_DEBIT, L_CREDIT, L_BAL = 'E', 'F', 'G'

    # 账页默认期间（个别账户可覆盖）
    G_FROM, G_TO = frm, to

    def write_account_block(ws, r, acc, frm=G_FROM, to=G_TO):
        all_rows = db.execute(f'SELECT * FROM entries WHERE account_id=? '
                              f'ORDER BY {ENTRY_ORDER}', (acc['id'],)).fetchall()
        start_bal = acc['opening']
        if frm:
            start_bal += sum((e['debit'] - e['credit']) for e in all_rows
                             if e['date'] < frm and not e['pending'])

        # 真实实际余额：只算已入账，且包含被标签/关键词过滤掉的流水
        true_bal = {}
        run = start_bal
        for e in all_rows:
            if frm and e['date'] < frm:
                continue
            if to and e['date'] > to:
                break
            if not e['pending']:
                run += e['debit'] - e['credit']
            true_bal[e['id']] = run

        range_rows = [e for e in all_rows
                      if (not frm or e['date'] >= frm) and (not to or e['date'] <= to)]
        tag_all = entry_tags_map(db, [e['id'] for e in all_rows]) if tag_id else {}
        # 组合分录明细：合并过的流水（≥2 条小明细）导出时仍整笔一行，明细列在摘要括号里；
        # 不再按明细拆成多行（旧版逐行展开仍留在这个纵向账页函数里，可回退）
        items_map = entry_items_map(db, [e['id'] for e in all_rows])
        qq = q.lower()

        CIRC = '①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳'

        def expand(e):
            """返回 [(item 或 None)]：无明细（或只有 1 笔）＝原样一笔，
            多笔明细＝按明细逐笔展开（子行金额取明细，摘要取明细摘要）"""
            its = items_map.get(e['id']) or []
            if len(its) < 2:
                return [None]
            return its

        def item_mark(its, i):
            n = i + 1
            return CIRC[n - 1] if n <= len(CIRC) else f'({n})'

        def visible(e):
            if tag_id and tag_id not in [t['id'] for t in tag_all.get(e['id'], [])]:
                return False
            if qq:
                hay = ''.join(str(e[k] or '') for k in
                              ('description', 'check_no', 'party', 'project'))
                for it in (items_map.get(e['id']) or []):
                    hay += str(it['description'] or '') + str(it['party'] or '')
                if qq not in hay.lower():
                    return False
            return True

        rows = [e for e in range_rows if visible(e)]
        booked = [e for e in rows if not e['pending']]
        pend = [e for e in rows if e['pending']]
        all_booked = [e for e in range_rows if not e['pending']]
        end_true_all = true_bal.get(all_booked[-1]['id'], start_bal) if all_booked else start_bal
        tm = entry_tags_map(db, [e['id'] for e in rows])

        # 标题 / 筛选条件
        _is_cash = ('kind' in acc.keys() and acc['kind'] == 'cash')
        block_row(ws, r, 1, ncol,
                  f"{'现金日记账' if _is_cash else '日记账'} — "
                  f"{acc['company_name']} / {acc['name']}（{acc['currency']}）",
                  font=title_font, align=Alignment(horizontal='left', vertical='center'))
        ws.row_dimensions[r].height = 28
        r += 1
        info = (f"日期范围：{frm or '全部'} ~ {to or '全部'}　　"
                f"标签：{tag_name or '全部'}　　关键词：{q or '无'}　　"
                f"导出时间：{datetime.now():%Y-%m-%d %H:%M}")
        block_row(ws, r, 1, ncol, info, font=sub_font,
                  align=Alignment(horizontal='left', vertical='center'))
        ws.row_dimensions[r].height = 20
        r += 1

        # 期初实际余额（只有选了开始日期才显示，与界面一致）
        open_row = None
        if frm:
            hl_fill = PatternFill('solid', fgColor='BDD7EE')
            hl_label = Font(bold=True, size=12, color='1F4E79')
            hl_num = Font(bold=True, size=13, color='1F4E79')
            block_row(ws, r, 1, C_DESC, f"📌 期初实际余额（{frm} 前结转）",
                      fill=hl_fill, font=hl_label,
                      align=Alignment(horizontal='left', vertical='center'))
            for c in (C_PARTY, C_DEBIT, C_CREDIT):
                ws.cell(r, c).border = border
                ws.cell(r, c).fill = hl_fill
            cell = ws.cell(r, C_BAL, round(start_bal, 2))
            cell.number_format = money_fmt
            cell.font = hl_num
            cell.alignment = right
            cell.border = border
            cell.fill = hl_fill
            block_row(ws, r, C_TAG, C_STATUS, '', fill=hl_fill, font=hl_label)
            ws.row_dimensions[r].height = 32
            open_row = r
            r += 1

        headers = ['日期', '单据号', '摘要', '对方单位', '收入', '支出',
                   '实际余额', '标签 / 备注', '状态']
        for c, h in enumerate(headers, 1):
            ws.cell(r, c, h)
        style_header(ws, r, ncol)
        ws.row_dimensions[r].height = 24
        header_row = r
        r += 1

        def write_entry(rr, e, status, bal_formula=None, bal_value=None, is_pending=False,
                        item=None, item_marker=''):
            for c in range(1, ncol + 1):
                cell = ws.cell(rr, c)
                cell.font = base_font
                cell.border = border
            dc = ws.cell(rr, C_DATE, datetime.strptime(e['date'], '%Y-%m-%d').date())
            dc.number_format = 'yyyy-mm-dd'
            dc.alignment = ctr
            ws.cell(rr, C_NO, e['check_no'] or None).alignment = ctr
            merged_items = None
            if item is not None:
                # 组合分录的子行：摘要/对方/金额都取明细，父行的项目与备注不下沉
                desc = item['description'] or e['description'] or ''
                party = item['party'] or e['party'] or ''
                debit = item['amount'] if e['debit'] else 0
                credit = item['amount'] if not e['debit'] else 0
            else:
                desc = e['description'] or ''
                party = e['party'] or ''
                debit, credit = e['debit'], e['credit']
                merged_items = items_map.get(e['id']) or []
            if e['project']:
                desc += ('\n' if desc else '') + '项目：' + e['project']
            if item_marker:
                desc = f'{item_marker} {desc}'.strip()
            if merged_items and len(merged_items) >= 2:
                bits = []
                for it2 in merged_items:
                    nm = (it2['description'] or it2['party'] or '').strip()
                    bits.append(f'{nm} {it2["amount"]:,.2f}'.strip())
                desc += ('\n' if desc else '') + '（明细：' + '；'.join(bits) + '）'
            ws.cell(rr, C_DESC, desc or None).alignment = left_wrap
            ws.cell(rr, C_PARTY, party or None).alignment = left_wrap
            if debit:
                c4 = ws.cell(rr, C_DEBIT, debit)
                c4.number_format = money_fmt
                c4.font = green_font if item is None else Font(color='0A7D5A', size=11)
                c4.alignment = right
            if credit:
                c5 = ws.cell(rr, C_CREDIT, credit)
                c5.number_format = money_fmt
                c5.font = red_font if item is None else Font(color='C0392B', size=11)
                c5.alignment = right
            fc = ws.cell(rr, C_BAL)
            if bal_formula is not None:
                fc.value = bal_formula
                fc.number_format = money_fmt
                fc.alignment = right
            elif bal_value is not None:
                fc.value = bal_value
                fc.number_format = money_fmt
                fc.alignment = right
            else:
                fc.value = '—'
                fc.alignment = ctr
                fc.font = hint_font
            tags = '、'.join(t['name'] for t in tm.get(e['id'], []))
            if e['note']:
                tags += ('\n' if tags else '') + '📝 ' + e['note']
            ws.cell(rr, C_TAG, tags or None).alignment = left_wrap
            ws.cell(rr, C_STATUS, status).alignment = ctr
            # 摘要/标签折行时按估算行数加高行，避免文字被裁掉
            def _lines(text, col_w):
                n = 0
                cap = max(1, int(col_w * 0.88))
                for seg in str(text or '').split('\n'):
                    need = sum(2 if ord(ch) > 127 else 1 for ch in seg)
                    n += max(1, -(-need // cap))
                return n
            n_line = max(_lines(desc, 46), _lines(party, 24), _lines(tags, 26))
            if n_line > 1:
                ws.row_dimensions[rr].height = min(17.5 * n_line, 88)
            if is_pending:
                for c in (C_DATE, C_NO, C_DESC, C_PARTY, C_TAG, C_STATUS):
                    ws.cell(rr, c).font = pending_font
                if fc.value == '—':
                    fc.font = Font(color='E28B84', size=12)

        # 已入账
        block_row(ws, r, 1, ncol,
                  f"✅ 已入账（{len(booked)} 笔）　余额＝银行账户实际余额",
                  fill=group_fill, font=Font(bold=True, color='1F4E79', size=12),
                  align=left_wrap)
        ws.row_dimensions[r].height = 22
        r += 1

        prev_ref = f'${L_BAL}${open_row}' if open_row else None
        prev_true = start_bal
        booked_rows_written = []
        month_rows = []
        can_group = len({e['date'][:7] for e in range_rows}) > 1
        group_mode = group and can_group and booked

        def emit_booked(e):
            nonlocal r, prev_ref, prev_true
            parts = expand(e)
            n = len(parts)
            for i, it in enumerate(parts):
                last = (i == n - 1)
                base = prev_ref if prev_ref else f'{round(start_bal, 2)}'
                if last:
                    cur_true = true_bal[e['id']]
                    adj = round(cur_true - prev_true - (e['debit'] - e['credit']), 2)
                    formula = (f'={base}+{adj}+{L_DEBIT}{r}-{L_CREDIT}{r}'
                               if abs(adj) > 0.004 else f'={base}+{L_DEBIT}{r}-{L_CREDIT}{r}')
                else:
                    formula = f'={base}+{L_DEBIT}{r}-{L_CREDIT}{r}'
                write_entry(r, e, '已入账', bal_formula=formula, item=it,
                            item_marker=(item_mark(parts, i) if it is not None else ''))
                booked_rows_written.append(r)
                prev_ref = f'${L_BAL}${r}'
                if last:
                    prev_true = cur_true
                r += 1

        if group_mode:
            months = []
            for e in booked:
                mo = e['date'][:7]
                if not months or months[-1][0] != mo:
                    months.append([mo, []])
                months[-1][1].append(e)
            for mo, lst in months:
                mo_rows = sum(len(expand(e)) for e in lst)   # 组合分录展开后的实际行数
                block_row(ws, r, 1, C_DESC, f"📅 {mo}　共 {len(lst)} 笔",
                          fill=month_fill, font=Font(bold=True, color='475569', size=12),
                          align=left_wrap)
                fill_row(ws, r, C_PARTY, ncol, month_fill)
                for c, col in ((C_DEBIT, L_DEBIT), (C_CREDIT, L_CREDIT)):
                    cell = ws.cell(r, c, f'=SUM({col}{r+1}:{col}{r+mo_rows})')
                    cell.number_format = money_fmt
                    cell.font = bold
                    cell.alignment = right
                    cell.border = border
                    cell.fill = month_fill
                fcell = ws.cell(r, C_BAL, f'={L_BAL}{r+mo_rows}')
                fcell.number_format = money_fmt
                fcell.font = bold
                fcell.alignment = right
                fcell.border = border
                fcell.fill = month_fill
                block_row(ws, r, C_TAG, C_STATUS, '月末实际余额', fill=month_fill,
                          font=Font(bold=True, color='64748B', size=12), align=left_wrap)
                ws.row_dimensions[r].height = 22
                month_rows.append(r)
                r += 1
                for e in lst:
                    emit_booked(e)
        else:
            for e in booked:
                emit_booked(e)

        if not booked:
            block_row(ws, r, 1, ncol,
                      '当前筛选下没有已入账流水' if rows else '暂无流水',
                      font=hint_font, align=left_wrap)
            ws.row_dimensions[r].height = 22
            r += 1

        # 已入账合计
        if month_rows:
            dsum = '=SUM(' + ','.join(f'{L_DEBIT}{x}' for x in month_rows) + ')'
            esum = '=SUM(' + ','.join(f'{L_CREDIT}{x}' for x in month_rows) + ')'
        elif booked_rows_written:
            dsum = f'=SUM({L_DEBIT}{booked_rows_written[0]}:{L_DEBIT}{booked_rows_written[-1]})'
            esum = f'=SUM({L_CREDIT}{booked_rows_written[0]}:{L_CREDIT}{booked_rows_written[-1]})'
        else:
            dsum = esum = None

        # 合计余额始终等于日期范围末的真实实际余额
        if booked_rows_written:
            diff = round(end_true_all - prev_true, 2)
            ftotal = (f'={L_BAL}{booked_rows_written[-1]}+{diff}' if abs(diff) > 0.004
                      else f'={L_BAL}{booked_rows_written[-1]}')
        elif open_row:
            diff = round(end_true_all - start_bal, 2)
            ftotal = (f'={L_BAL}{open_row}+{diff}' if abs(diff) > 0.004
                      else f'={L_BAL}{open_row}')
        else:
            ftotal = round(end_true_all, 2)

        filter_note = '；已按标签/关键词筛选，实际余额含未显示流水' if (tag_id or qq) else ''
        combo_n = sum(1 for e in booked if len(expand(e)) > 1)
        combo_note = ''
        if combo_n:
            combo_note = (f'；其中 {combo_n} 笔为组合分录，已按 '
                          f'{len(booked_rows_written) - (len(booked) - combo_n)} 行明细展开')
        block_row(ws, r, 1, C_DESC,
                  f"已入账合计　共 {len(booked)} 笔（当前筛选）{combo_note}{filter_note}",
                  fill=sum_fill, font=bold_blue, align=left_wrap)
        fill_row(ws, r, C_PARTY, ncol, sum_fill)
        for c, fml, color in ((C_DEBIT, dsum, '0A7D5A'), (C_CREDIT, esum, 'C0392B')):
            cell = ws.cell(r, c, fml if fml else 0)
            cell.number_format = money_fmt
            cell.font = Font(bold=True, color=color, size=12)
            cell.alignment = right
            cell.border = border
            cell.fill = sum_fill
        fcell = ws.cell(r, C_BAL, ftotal)
        fcell.number_format = money_fmt
        fcell.font = bold_blue
        fcell.alignment = right
        fcell.border = border
        fcell.fill = sum_fill
        block_row(ws, r, C_TAG, C_STATUS, '实际余额', fill=sum_fill, font=gray_font,
                  align=left_wrap)
        ws.row_dimensions[r].height = 30
        total_row = r
        r += 1

        return r, header_row

    # ---------- 横向多账户并排账页（交接口径） ----------
    # 版式：标题 → 说明 → 四行表头（年度/摘要/账号 + 月·日 + 借贷余）→ 期初余额 → 流水 → 本期合计
    # 与旧「一账户一页纵向 9 列」并存：write_account_block 保留作回退
    ACC_MONEY = '#,##0.00_);[Red](#,##0.00)'
    _thin2 = Side(style='thin', color='C9D3E0')
    _grid2 = Border(left=_thin2, right=_thin2, top=_thin2, bottom=_thin2)
    _hdr_bg2 = PatternFill('solid', fgColor='1F4E79')
    _open_bg2 = PatternFill('solid', fgColor='FFF2CC')
    _tot_bg2 = PatternFill('solid', fgColor='EAF1F8')
    _yr_bg2 = PatternFill('solid', fgColor='F1F5F9')
    it_merged = object()   # 标记：合并流水导出时整笔保留（明细不再另起行）

    def write_multi_account_block(ws, start_row, accs, rng=None):
        """一页横向铺开多个账户：月|日|摘要 + n×(收入|支出|余额) [+ 备注]
        余额列逐行累计公式；期初余额作为第一条数据行。
        返回 (next_row, header_row, first_data_row, acc_col_map)
        """
        frm_, to_ = rng if rng is not None else (G_FROM, G_TO)
        qq = q.lower()
        cross_year = bool(frm_ and to_ and frm_[:4] != to_[:4])
        ws.sheet_view.showGridLines = False

        # 每个账户：期初、真实余额序列、全部流水
        per = {}
        all_ids = []
        for a in accs:
            rows = db.execute(f'SELECT * FROM entries WHERE account_id=? '
                              f'ORDER BY {ENTRY_ORDER}', (a['id'],)).fetchall()
            bal = a['opening']
            for e in rows:
                if frm_ and e['date'] < frm_ and not e['pending']:
                    bal += e['debit'] - e['credit']
            run = round(bal, 2)
            true_bal = {}
            for e in rows:
                if frm_ and e['date'] < frm_:
                    continue
                if to_ and e['date'] > to_:
                    continue
                if not e['pending']:
                    run += e['debit'] - e['credit']
                true_bal[e['id']] = round(run, 2)
            per[a['id']] = {'open': round(bal, 2), 'rows': rows, 'true': true_bal}
            all_ids += [e['id'] for e in rows]

        tag_all = entry_tags_map(db, all_ids) if tag_id else {}
        items_map = entry_items_map(db, all_ids)

        def _vis(e):
            if tag_id and tag_id not in [t['id'] for t in tag_all.get(e['id'], [])]:
                return False
            if qq:
                hay = ''.join(str(e[k] or '') for k in
                              ('description', 'check_no', 'party', 'project'))
                for it in (items_map.get(e['id']) or []):
                    hay += str(it['description'] or '') + str(it['party'] or '')
                if qq not in hay.lower():
                    return False
            return True

        def _expand(e):
            # 合并过的流水（带 ≥2 条小明细）导出时仍保持为一笔，不再按明细拆成多行
            return [it_merged if len(items_map.get(e['id']) or []) >= 2 else None]

        # 按日期聚合：date -> [(acc, entry)]，同一天内按账户顺序
        day = {}
        for a in accs:
            for e in per[a['id']]['rows']:
                if frm_ and e['date'] < frm_:
                    continue
                if to_ and e['date'] > to_:
                    continue
                if e['pending']:          # 未兑现 / 未到账不导出
                    continue
                if not _vis(e):
                    continue
                day.setdefault(e['date'], []).append((a, e))

        # 是否有票号 / 标签 / 备注需要单独成列
        has_extra = False
        for lst in day.values():
            for a, e in lst:
                if e['check_no'] or e['note'] or tag_all.get(e['id']):
                    has_extra = True
                    break
            if has_extra:
                break

        # 列位：A 月 / B 日 / C 摘要 | 每账户 借·贷·余 | 备注
        acc_col = {}
        _c = 4
        for a in accs:
            acc_col[a['id']] = (_c, _c + 1, _c + 2)
            _c += 3
        c_mon, c_day, c_desc = 1, 2, 3
        c_note = _c if has_extra else None
        ncol = _c if has_extra else _c - 1

        r = start_row
        comp = accs[0]['company_name']
        banks = []
        for a in accs:
            b = a['bank'] or ('现金库' if (a['kind'] or 'bank') == 'cash' else '')
            if b and b not in banks:
                banks.append(b)

        # ---------- 标题
        title = f'户名：{comp}'
        if banks:
            title += '　　开户银行：' + '、'.join(banks)
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=ncol)
        tc = ws.cell(r, 1, title)
        tc.font = Font(bold=True, size=16, color='1F4E79')
        tc.alignment = Alignment(horizontal='center', vertical='center',
                                 wrap_text=True)
        ws.row_dimensions[r].height = 38
        r += 1

        # ---------- 说明行
        info = (f'日期范围：{frm_ or "全部"} ~ {to_ or "全部"}　　'
                f'导出时间：{datetime.now():%Y-%m-%d %H:%M}　　'
                f'余额口径：只含银行已入账流水（未兑现 / 未到账不导出）')
        if tag_id or q:
            info += (f'　　※ 已按{"标签" if tag_id else "关键词"}筛选，'
                     f'余额含未显示流水')
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=ncol)
        ic = ws.cell(r, 1, info)
        ic.font = Font(size=9, color='64748B')
        ic.alignment = Alignment(horizontal='right', vertical='center')
        ws.row_dimensions[r].height = 18
        r += 1

        # ---------- 四行表头：年度 / 摘要+账号 / 月·日 / 借贷余
        hr = r
        yr = (frm_[:4] if frm_ else (to_[:4] if to_ else ''))
        if cross_year:
            yr = f'{frm_[:4]}-{to_[:4]}'
        elif not yr:
            yr = str(date.today().year)

        # 先合并（合并会重建单元格，样式必须放到合并之后刷，否则会丢填充和边框）
        ws.merge_cells(start_row=hr, start_column=1, end_row=hr, end_column=2)
        ws.merge_cells(start_row=hr, start_column=3, end_row=hr + 3, end_column=3)
        ws.merge_cells(start_row=hr + 1, start_column=1, end_row=hr + 3, end_column=1)
        ws.merge_cells(start_row=hr + 1, start_column=2, end_row=hr + 3, end_column=2)
        for a in accs:
            d_, e_, f_ = acc_col[a['id']]
            ws.merge_cells(start_row=hr, start_column=d_, end_row=hr + 1, end_column=f_)
            for cc in (d_, e_, f_):
                ws.merge_cells(start_row=hr + 2, start_column=cc,
                               end_row=hr + 3, end_column=cc)
        if c_note:
            ws.merge_cells(start_row=hr, start_column=c_note,
                           end_row=hr + 3, end_column=c_note)

        for rr in range(hr, hr + 4):
            for cc in range(1, ncol + 1):
                cell = ws.cell(rr, cc)
                cell.border = _grid2
                cell.fill = _hdr_bg2

        def _hcell(rr, cc, val):
            c = ws.cell(rr, cc, val)
            c.font = Font(bold=True, size=10, color='FFFFFF')
            c.alignment = Alignment(horizontal='center', vertical='center',
                                    wrap_text=True)
            return c

        _hcell(hr, 1, yr)
        _hcell(hr, 3, '摘要')
        _hcell(hr + 1, 1, '月')
        _hcell(hr + 1, 2, '日')
        for a in accs:
            d_, e_, f_ = acc_col[a['id']]
            lab = (f'账号：{a["account_no"]}' if a['account_no'] else a['name'])
            lab += f'（{a["currency"]}'
            if a['bank']:
                lab += '·' + a['bank']
            lab += '）'
            _hcell(hr, d_, lab)
            for cc, nm in ((d_, '收入'), (e_, '支出'), (f_, '余额')):
                _hcell(hr + 2, cc, nm)
        if c_note:
            _hcell(hr, c_note, '备注')
        ws.row_dimensions[hr].height = 26
        ws.row_dimensions[hr + 1].height = 16
        ws.row_dimensions[hr + 2].height = 16
        ws.row_dimensions[hr + 3].height = 8
        r = hr + 4

        # ---------- 期初余额行
        open_row = r
        for cc in range(1, ncol + 1):
            cell = ws.cell(r, cc)
            cell.border = _grid2
            cell.fill = _open_bg2
            cell.font = Font(bold=True, size=10, color='7F6000')
        oc = ws.cell(r, c_desc, '期初余额')
        oc.alignment = Alignment(horizontal='center', vertical='center')
        for a in accs:
            f_ = acc_col[a['id']][2]
            cell = ws.cell(r, f_, per[a['id']]['open'])
            cell.number_format = ACC_MONEY
            cell.font = Font(bold=True, size=10, color='7F6000')
            cell.alignment = right
        ws.row_dimensions[r].height = 20
        r += 1
        data_start = r

        # 余额游标：每个账户独立累计，指向上一行余额格
        st = {}
        for a in accs:
            f_ = acc_col[a['id']][2]
            st[a['id']] = {'ref': f'${get_column_letter(f_)}${open_row}',
                           'true': per[a['id']]['open']}

        def _desc_of(e, item=None):
            if item is not None:
                d = item['description'] or e['description'] or ''
                p = item['party'] or e['party'] or ''
            else:
                d = e['description'] or ''
                p = e['party'] or ''
            if p and p not in d:
                d = (d + '｜' + p) if d else p
            if e['project'] and e['project'] not in d:
                d = (d + '｜项目：' + e['project']) if d else '项目：' + e['project']
            return d

        def _note_of(e):
            bits = []
            if e['check_no']:
                bits.append('票号 ' + str(e['check_no']))
            tgs = '、'.join(t['name'] for t in tag_all.get(e['id'], []))
            if tgs:
                bits.append('标签 ' + tgs)
            if e['note']:
                bits.append(str(e['note']))
            return '；'.join(bits)

        cur_year = None
        for dkey in sorted(day.keys()):
            y = dkey[:4]
            if cross_year and cur_year is not None and y != cur_year:
                ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=ncol)
                yc = ws.cell(r, 1, f'{y} 年')
                yc.font = Font(bold=True, size=10, color='475569')
                yc.alignment = Alignment(horizontal='left', vertical='center')
                for cc in range(1, ncol + 1):
                    ws.cell(r, cc).border = _grid2
                    ws.cell(r, cc).fill = _yr_bg2
                ws.row_dimensions[r].height = 18
                r += 1
            cur_year = y
            mon = int(dkey[5:7])
            dayn = int(dkey[8:10])

            for a, e in day[dkey]:
                parts = _expand(e)
                for i, it in enumerate(parts):
                    last = (i == len(parts) - 1)
                    if it is not None and it is not it_merged:
                        debit = it['amount'] if e['debit'] else 0
                        credit = it['amount'] if not e['debit'] else 0
                    else:
                        debit, credit = e['debit'], e['credit']
                    desc = _desc_of(e, it if it is not it_merged else None)
                    if it is not None and it is not it_merged and len(parts) > 1:
                        mark = ('①②③④⑤⑥⑦⑧⑨⑩'[i] if i < 10 else f'({i + 1})')
                        desc = f'{mark} {desc}'
                    # 合并流水整笔一行：括号里列出小明细，供对账时看构成
                    if it is it_merged:
                        bits = []
                        for it2 in (items_map.get(e['id']) or []):
                            nm = (it2['description'] or it2['party'] or '').strip()
                            bits.append(f'{nm} {it2["amount"]:,.2f}'.strip())
                        if bits:
                            desc = (desc + '　') if desc else ''
                            desc += '（明细：' + '；'.join(bits) + '）'
                    note = _note_of(e) if last else ''

                    for cc in range(1, ncol + 1):
                        cell = ws.cell(r, cc)
                        cell.border = _grid2
                        cell.font = Font(size=10)
                    ws.cell(r, c_mon, mon).alignment = ctr
                    ws.cell(r, c_day, dayn).alignment = ctr
                    dc = ws.cell(r, c_desc, desc or None)
                    dc.alignment = Alignment(horizontal='left', vertical='center',
                                             wrap_text=True)

                    d_, e_, f_ = acc_col[a['id']]
                    Ld, Le = get_column_letter(d_), get_column_letter(e_)
                    if debit:
                        cd = ws.cell(r, d_, round(debit, 2))
                        cd.number_format = ACC_MONEY
                        cd.alignment = right
                    if credit:
                        ce = ws.cell(r, e_, round(credit, 2))
                        ce.number_format = ACC_MONEY
                        ce.alignment = right

                    s = st[a['id']]
                    if last:
                        cur = per[a['id']]['true'].get(e['id'], s['true'])
                        adj = round(cur - s['true'] - (e['debit'] - e['credit']), 2)
                        fml = (f'={s["ref"]}+{adj}+{Ld}{r}-{Le}{r}'
                               if abs(adj) > 0.004
                               else f'={s["ref"]}+{Ld}{r}-{Le}{r}')
                        s['true'] = cur
                    else:
                        fml = f'={s["ref"]}+{Ld}{r}-{Le}{r}'

                    # 所有账户余额列都要逐行推进：未发生＝上一行余额
                    for a2 in accs:
                        f2 = acc_col[a2['id']][2]
                        Lf2 = get_column_letter(f2)
                        s2 = st[a2['id']]
                        cell = ws.cell(r, f2,
                                       fml if a2['id'] == a['id']
                                       else f'={s2["ref"]}')
                        cell.number_format = ACC_MONEY
                        cell.alignment = right
                        s2['ref'] = f'${Lf2}${r}'

                    if c_note:
                        nc = ws.cell(r, c_note, note or None)
                        nc.alignment = Alignment(horizontal='left', vertical='center',
                                                 wrap_text=True)

                    need = sum(2 if ord(ch) > 127 else 1 for ch in str(desc or ''))
                    lines = max(1, -(-need // 40))
                    if it is it_merged:
                        lines = min(lines + (str(desc or '').count('；') + 1) // 2, 5)
                    ws.row_dimensions[r].height = 22 if lines <= 1 else min(15 * lines + 4, 95)
                    r += 1

        # ---------- 本期合计
        if r > data_start:
            tot = r
            for cc in range(1, ncol + 1):
                cell = ws.cell(tot, cc)
                cell.border = _grid2
                cell.fill = _tot_bg2
                cell.font = Font(bold=True, size=10, color='1F4E79')
            tc2 = ws.cell(tot, c_desc, '本期合计')
            tc2.alignment = Alignment(horizontal='center', vertical='center')
            for a in accs:
                d_, e_, f_ = acc_col[a['id']]
                Ld, Le, Lf = (get_column_letter(d_), get_column_letter(e_),
                              get_column_letter(f_))
                cd = ws.cell(tot, d_, f'=SUM({Ld}{data_start}:{Ld}{r - 1})')
                ce = ws.cell(tot, e_, f'=SUM({Le}{data_start}:{Le}{r - 1})')
                cf = ws.cell(tot, f_, f'={Lf}{r - 1}')
                for cell in (cd, ce, cf):
                    cell.number_format = ACC_MONEY
                    cell.alignment = right
            ws.row_dimensions[tot].height = 22
            r += 1

        # ---------- 列宽 / 冻结 / 打印
        ws.column_dimensions['A'].width = 5.5
        ws.column_dimensions['B'].width = 5.5
        ws.column_dimensions['C'].width = 44
        for a in accs:
            d_, e_, f_ = acc_col[a['id']]
            ws.column_dimensions[get_column_letter(d_)].width = 15
            ws.column_dimensions[get_column_letter(e_)].width = 15
            ws.column_dimensions[get_column_letter(f_)].width = 17
        if c_note:
            ws.column_dimensions[get_column_letter(c_note)].width = 26

        ws.freeze_panes = f'D{hr + 4}'
        ws.page_setup.orientation = 'landscape'
        ws.page_setup.paperSize = (ws.PAPERSIZE_A3 if ncol > 11
                                   else ws.PAPERSIZE_A4)
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
        try:
            ws.print_title_rows = f'{hr}:{hr + 3}'
        except Exception:
            pass

        return r, hr, data_start, acc_col

    def finish_journal_ws(ws, first_header):
        for i, w in enumerate([13, 20, 46, 24, 17, 17, 17, 26, 15], 1):
            ws.column_dimensions[get_column_letter(i)].width = w
        if first_header:
            ws.freeze_panes = f'A{first_header + 1}'
        ws.page_setup.orientation = 'landscape'
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)

    def write_journal_sheet(accs):
        ws = wb.active
        ws.title = '银行流水'
        write_multi_account_block(ws, 1, accs)

    def to_date(s):
        try:
            return datetime.strptime(s, '%Y-%m-%d').date() if s else None
        except (ValueError, TypeError):
            return None

    def write_deposits_sheet(company_id=None, target=None, summary=False,
                             span='', rates=None, company_ids=None):
        """定期存款明细页。
        company_id 指定 → 只列该公司；None → 全部公司（按公司排序）。
        summary=True → 加汇总标题、按公司分组小计、末尾总计（折 MOP）。
        target 指定时写到该工作簿，否则写进当前全量导出的 wb。
        """
        wb2 = target if target is not None else wb
        if wb2.active.title == 'Sheet' and wb2.active.max_row == 1:
            ws2 = wb2.active
            ws2.title = '定期存款'
        else:
            ws2 = wb2.create_sheet('定期存款')
        ws2.sheet_view.showGridLines = False
        h2 = ['序号', '公司', '银行', '定单号', '币别', '本金', '定存期', '年利率',
              '开始日期', '到期日', '总天数', '到期利息', '状态', '备注']
        ncol2 = len(h2)
        today = date.today()
        if company_id:
            dep_rows = db.execute(
                'SELECT d.*, c.name company_name FROM deposits d '
                'JOIN companies c ON c.id=d.company_id WHERE d.company_id=? '
                'ORDER BY d.start_date, d.id', (company_id,)).fetchall()
        else:
            dep_rows = db.execute(
                'SELECT d.*, c.name company_name FROM deposits d '
                'JOIN companies c ON c.id=d.company_id '
                'ORDER BY c.sort, c.id, d.start_date, d.id').fetchall()
            if company_ids:
                dep_rows = [d for d in dep_rows if d['company_id'] in company_ids]
        fx = lambda cur: ((rates or {}).get(cur, 1) or 1)

        r = 1
        if summary:
            ws2.merge_cells(start_row=1, start_column=1,
                            end_row=1, end_column=ncol2)
            t = ws2.cell(1, 1, '集团定期存款汇总')
            t.font = Font(bold=True, size=16, color='1F4E79')
            t.alignment = Alignment(horizontal='center', vertical='center')
            ws2.row_dimensions[1].height = 34
            nco = len({d['company_id'] for d in dep_rows})
            ws2.merge_cells(start_row=2, start_column=1,
                            end_row=2, end_column=ncol2)
            ic0 = ws2.cell(2, 1, f'日期范围：{span or "全部"}　　'
                                 f'生成时间：{datetime.now():%Y-%m-%d %H:%M}　　'
                                 f'共 {nco} 家公司 · {len(dep_rows)} 张存单　　'
                                 f'小计 / 合计按「设置 → 汇率」折 MOP')
            ic0.font = Font(size=9, color='64748B')
            ic0.alignment = Alignment(horizontal='right', vertical='center')
            ws2.row_dimensions[2].height = 18
            r = 3

        for c, v in enumerate(h2, 1):
            ws2.cell(r, c, v)
        style_header(ws2, r, ncol2)
        ws2.row_dimensions[r].height = 24
        ws2.freeze_panes = f'A{r + 1}'
        try:
            ws2.print_title_rows = f'{r}:{r}'
        except Exception:
            pass
        r += 1

        # 按公司切段（dep_rows 已按公司排序）
        groups, seg, last = [], [], None
        for d in dep_rows:
            if last is not None and d['company_name'] != last:
                groups.append((last, seg))
                seg = []
            seg.append(d)
            last = d['company_name']
        if seg:
            groups.append((last, seg))
        idx = 0
        tot_p = tot_i = 0.0
        for co_name, rows in groups:
            g_p = g_i = 0.0
            for d in rows:
                idx += 1
                sd, ed = to_date(d['start_date']), to_date(d['end_date'])
                if not ed:
                    status = '未设到期日'
                else:
                    left = (ed - today).days
                    status = (f'已到期 {-left} 天' if left < 0 else
                              '今天到期' if left == 0 else
                              f'{left} 天后到期' if left <= 30 else '存续中')
                vals = [idx, d['company_name'], d['bank'], d['order_no'],
                        d['currency'], d['principal'], d['period'], d['rate'],
                        sd, ed, None, None, status, d['note']]
                for c, v in enumerate(vals, 1):
                    cell = ws2.cell(r, c, v)
                    cell.border = border
                    cell.font = base_font
                    cell.alignment = left_wrap if c in (2, 3, 4, 14) else ctr
                    if c == 6:
                        cell.number_format = '#,##0.00'
                        cell.alignment = right
                    if c == 8:
                        cell.number_format = '0.00%'
                    if c in (9, 10):
                        cell.number_format = 'yyyy-mm-dd'
                if sd and ed:
                    dc = ws2.cell(r, 11, f'=J{r}-I{r}')
                    dc.number_format = '0'
                    dc.font = base_font
                    dc.alignment = ctr
                    ic2 = ws2.cell(r, 12, f'=ROUND(F{r}*H{r}*K{r}/365,2)')
                    ic2.number_format = '#,##0.00'
                    ic2.font = base_font
                    ic2.alignment = right
                    g_i += round((d['principal'] or 0) * (d['rate'] or 0)
                                 * (ed - sd).days / 365, 2) * fx(d['currency'])
                g_p += (d['principal'] or 0) * fx(d['currency'])
                ws2.row_dimensions[r].height = 22
                r += 1
            if summary and len(groups) > 1:
                # 每家公司小计（折 MOP），公司名单独成行更清楚
                ws2.merge_cells(start_row=r, start_column=1,
                                end_row=r, end_column=4)
                for c in range(1, ncol2 + 1):
                    cell = ws2.cell(r, c)
                    cell.border = border
                    cell.fill = _tot_bg2
                    cell.font = Font(bold=True, size=10, color='1F4E79')
                lc = ws2.cell(r, 1, f'{co_name}　小计（折 MOP）')
                lc.alignment = Alignment(horizontal='left', vertical='center')
                pc = ws2.cell(r, 6, round(g_p, 2))
                pc.number_format = '#,##0.00'
                pc.alignment = right
                cc2 = ws2.cell(r, 12, round(g_i, 2))
                cc2.number_format = '#,##0.00'
                cc2.alignment = right
                ws2.row_dimensions[r].height = 22
                r += 1
            tot_p += g_p
            tot_i += g_i

        if summary and dep_rows:
            ws2.merge_cells(start_row=r, start_column=1,
                            end_row=r, end_column=4)
            for c in range(1, ncol2 + 1):
                cell = ws2.cell(r, c)
                cell.border = border
                cell.fill = PatternFill('solid', fgColor='DCE6F1')
                cell.font = Font(bold=True, size=11, color='1F4E79')
            lc = ws2.cell(r, 1, '合计（折 MOP）')
            lc.alignment = Alignment(horizontal='left', vertical='center')
            pc = ws2.cell(r, 6, round(tot_p, 2))
            pc.number_format = '#,##0.00'
            pc.alignment = right
            cc2 = ws2.cell(r, 12, round(tot_i, 2))
            cc2.number_format = '#,##0.00'
            cc2.alignment = right
            ws2.row_dimensions[r].height = 24
            r += 1

        for i, w in enumerate([6, 26, 18, 22, 7, 17, 9, 9, 13, 13, 9, 15, 15, 26], 1):
            ws2.column_dimensions[get_column_letter(i)].width = w
        ws2.page_setup.orientation = 'landscape'
        ws2.page_setup.fitToWidth = 1
        ws2.page_setup.fitToHeight = 0
        ws2.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)

    # ---------------- 现金盘点工作表（主表 + 面额明细块）
    def write_cash_counts_sheet(company_id):
        if wb.active.title == 'Sheet' and wb.active.max_row == 1:
            ws3 = wb.active
            ws3.title = '现金盘点'
        else:
            ws3 = wb.create_sheet('现金盘点')
        heads = ['盘点日期', '币种', '上一日账面库存', '未记账收入', '未记账付出',
                 '盘点日账面应有', '盘点实有现金', '差异', '白条抵库',
                 '差异原因', '盘点人', '监盘人']
        ws3.append(heads)
        style_header(ws3, 1, len(heads))
        ws3.row_dimensions[1].height = 26
        money_cols = (3, 4, 5, 6, 7, 8, 9)
        r = 2
        counts = db.execute('SELECT * FROM cash_counts WHERE company_id=? '
                            'ORDER BY count_date, id', (company_id,)).fetchall()
        for h in counts:
            items = []
            for it in db.execute('SELECT * FROM cash_count_items WHERE count_id=? '
                                 'ORDER BY id', (h['id'],)):
                ds = _denoms_of(db, it['id'])
                items.append({**rowdict(it), **_cash_item_calc(rowdict(it), ds)})
            if not items:
                continue
            for it in items:
                vals = [h['count_date'], it['currency'], it['prev_book'],
                        it['unposted_in'], it['unposted_out'], it['book'],
                        it['actual'], it['diff'], it['white'],
                        it['reason'], h['person'], h['supervisor']]
                for c, v in enumerate(vals, 1):
                    cell = ws3.cell(r, c, v)
                    cell.border = border
                    cell.font = base_font
                    cell.alignment = left_wrap if c == 10 else ctr
                    if c in money_cols:
                        cell.number_format = '#,##0.00'
                        cell.alignment = right
                    if c == 8 and abs(it['diff']) > 0.005:
                        cell.font = Font(bold=True, size=11, color='C0392B')
                r += 1
        # ---------- 面额明细块
        if counts:
            r += 1
            for h in counts:
                items = []
                for it in db.execute('SELECT * FROM cash_count_items WHERE count_id=? '
                                     'ORDER BY id', (h['id'],)):
                    ds = _denoms_of(db, it['id'])
                    if ds:
                        items.append((rowdict(it), {d['denom']: d['qty'] for d in ds}))
                if not items:
                    continue
                title = (f'▍面额明细　{h["count_date"]}'
                         f'　盘点人：{h["person"] or "—"}'
                         f'　监盘人：{h["supervisor"] or "—"}')
                ws3.merge_cells(start_row=r, start_column=1,
                                end_row=r, end_column=len(CASH_DENOMS) + 2)
                tc = ws3.cell(r, 1, title)
                tc.font = Font(bold=True, size=12, color='1F4E79')
                tc.fill = PatternFill('solid', fgColor='DCE6F1')
                tc.alignment = Alignment(horizontal='left', vertical='center')
                ws3.row_dimensions[r].height = 22
                r += 1
                hd = ['币种'] + [f'{d:g}' for d in CASH_DENOMS] + ['合计金额']
                for c, v in enumerate(hd, 1):
                    cell = ws3.cell(r, c, v)
                    cell.font = Font(bold=True, size=10, color='FFFFFF')
                    cell.fill = PatternFill('solid', fgColor='4472C4')
                    cell.alignment = ctr
                    cell.border = border
                r += 1
                for it, qtys in items:
                    total = 0.0
                    ws3.cell(r, 1, it['currency']).alignment = ctr
                    ws3.cell(r, 1).border = border
                    ws3.cell(r, 1).font = base_font
                    for c, dv in enumerate(CASH_DENOMS, 2):
                        q = qtys.get(dv, 0) or 0
                        total += dv * q
                        cell = ws3.cell(r, c, q if q else None)
                        cell.alignment = ctr
                        cell.border = border
                        cell.font = base_font
                        cell.number_format = '0.####'
                    cell = ws3.cell(r, len(CASH_DENOMS) + 2, round(total, 2))
                    cell.number_format = '#,##0.00'
                    cell.alignment = right
                    cell.border = border
                    cell.font = Font(bold=True, size=11)
                    r += 1
                r += 1
        for i, w in enumerate([13, 8, 16, 13, 13, 15, 15, 13, 12, 32, 12, 12], 1):
            ws3.column_dimensions[get_column_letter(i)].width = w
        ws3.page_setup.orientation = 'landscape'
        ws3.page_setup.fitToWidth = 1
        ws3.page_setup.fitToHeight = 0
        ws3.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)

    # ---------------- 全量导出：单公司一个工作簿（目录 + 公司账页 + 定期）；多公司合并成一个工作簿 ----------------
    def _save_buf(book):
        """把工作簿存进内存流，返回可交给 send_file 的 BytesIO"""
        buf = io.BytesIO()
        book.save(buf)
        buf.seek(0)
        return buf

    def safe_lookup(book, want, names):
        """多公司合并时找某公司的日记账页：优先公司名，其次 日记账"""
        if want in names:
            return want
        for n in names:
            if n.startswith(want):
                return n
        return ''

    def safe_sheet_name(base, used):
        name = re.sub(r'[\[\]:*?/\\]', '_', str(base)).strip() or 'Sheet'
        name = name[:31]
        if name in used:
            i = 2
            while True:
                suffix = f'（{i}）'
                cand = name[:31 - len(suffix)] + suffix
                if cand not in used:
                    name = cand
                    break
                i += 1
        used.add(name)
        return name

    def build_company_book(cp, all_accs, deps, rates_map, dep_in_book=True,
                           target=None, used=None):
        """为一家公司生成一个独立工作簿：目录（含各账户余额与跳转）+ 账页 + 定期存款
        dep_in_book=False 时不在本公司工作簿里放定期页（多公司导出时统一走汇总页）
        target 指定时写进该工作簿并追加其工作表（多公司合并成一个 Excel 用），
        used 是已占用的工作表名集合，用来给公司页名去重"""
        nonlocal wb
        if target is not None:
            wb = target
            if used is None:
                used = {s.title for s in wb.worksheets}
            ws = wb.create_sheet(safe_sheet_name('目录·' + cp['name'], used))
            # 本公司记账页：放在目录页之前（目录页最后再建）
            _journal_name = safe_sheet_name(cp['name'], used)
        else:
            wb = Workbook()
            ws = wb.active
            ws.title = '目录'
            ws.sheet_view.showGridLines = False
            used = {'目录', '定期存款', '现金盘点'}
            _journal_name = '日记账'
        NC = 11

        accs = [a for a in all_accs if a['company_id'] == cp['id']]
        my_deps = [d for d in deps if d['company_id'] == cp['id']]
        all_my_accs = accs
        if sel_sheets is not None:
            accs = [a for a in accs if a['id'] in sel_sheets]
        incl_dep = (dep_in_book and bool(my_deps)
                    and (sel_dep is None or cp['id'] in sel_dep))
        if not accs and not incl_dep:
            return None            # 这家公司一个工作表都没选，直接跳过
        fx = lambda cur: (rates_map.get(cur, 1) or 1)

        def acc_rng(a):
            """该账户自己的工作表期间：单独指定过就用它，否则跟随整体"""
            return per_acc.get(a['id'], (frm, to))

        def acc_range_stats(acc, frm, to):
            """与单账户工作表完全一致的区间口径"""
            rows = db.execute('SELECT date, debit, credit, pending FROM entries '
                              'WHERE account_id=? ORDER BY date, id',
                              (acc['id'],)).fetchall()
            start = acc['opening']
            for e in rows:
                if frm and e['date'] < frm and not e['pending']:
                    start += e['debit'] - e['credit']
            r_in = r_out = p_in = p_out = 0.0
            n = 0
            for e in rows:
                if (frm and e['date'] < frm) or (to and e['date'] > to):
                    continue
                if e['pending']:
                    # 未兑现 / 未到账不导出（给会计看的是已入账流水），笔数也不计
                    p_in += e['debit']
                    p_out += e['credit']
                    continue
                n += 1
                r_in += e['debit']
                r_out += e['credit']
            end_true = start + r_in - r_out
            return {'start': start, 'in': r_in, 'out': r_out,
                    'pend_in': p_in, 'pend_out': p_out,
                    'end_true': end_true, 'end_book': end_true + p_out - p_in,
                    'n': n}

        stats = {a['id']: acc_range_stats(a, *acc_rng(a)) for a in accs}
        # 「定期户」＝名称含「定期」的流水账户：它的余额本身就是存单本金，
        # 若再把存单本金叠加一次就会重复计算资产。有定期户时以定期户余额为准。
        dep_accs = [a for a in accs if '定期' in (a['name'] or '')]
        dep_ids = {a['id'] for a in dep_accs}
        # 库存现金账户（kind='cash'）单独统计，与银行往来分开
        cash_kind_accs = [a for a in accs
                          if (a['kind'] or 'bank') == 'cash'
                          and a['id'] not in dep_ids]
        cash_kind_ids = {a['id'] for a in cash_kind_accs}

        def merge_text(rr, c1, c2, value, font=None, fill=None, align=None):
            if c2 > c1:
                ws.merge_cells(start_row=rr, start_column=c1,
                               end_row=rr, end_column=c2)
            cell = ws.cell(rr, c1, value)
            if font:
                cell.font = font
            if align:
                cell.alignment = align
            if fill is not None:
                for c in range(c1, c2 + 1):
                    ws.cell(rr, c).fill = fill

        def section(rr, text, span=None, fill=group_fill, color='1F4E79'):
            span = span or NC
            merge_text(rr, 1, span, text, fill=fill,
                       font=Font(bold=True, size=13, color=color),
                       align=Alignment(horizontal='left', vertical='center'))
            for c in range(span + 1, NC + 1):
                ws.cell(rr, c).fill = fill
            ws.row_dimensions[rr].height = 26
            return rr + 1

        def table_header(rr, groups):
            for c1, c2, label in groups:
                if c2 > c1:
                    ws.merge_cells(start_row=rr, start_column=c1,
                                   end_row=rr, end_column=c2)
                ws.cell(rr, c1, label)
            for c in range(1, NC + 1):
                cell = ws.cell(rr, c)
                cell.font = head_font
                cell.fill = head_fill
                cell.alignment = Alignment(horizontal='center',
                                           vertical='center', wrap_text=True)
                cell.border = border
            ws.row_dimensions[rr].height = 26
            return rr + 1

        def data_row(rr, cells, fill=None, font=None, height=22):
            """cells: [(c1, c2, value, kind)]，kind: text/money/int/date/center/link"""
            for c1, c2, val, kind in cells:
                if c2 > c1:
                    ws.merge_cells(start_row=rr, start_column=c1,
                                   end_row=rr, end_column=c2)
                cell = ws.cell(rr, c1, val)
                if kind == 'money':
                    cell.number_format = money_fmt
                    cell.alignment = right
                elif kind == 'int':
                    cell.number_format = '0'
                    cell.alignment = ctr
                elif kind == 'date':
                    cell.number_format = 'yyyy-mm-dd'
                    cell.alignment = ctr
                elif kind == 'center':
                    cell.alignment = ctr
                else:
                    cell.alignment = left_wrap
            for c in range(1, NC + 1):
                cell = ws.cell(rr, c)
                cell.border = border
                if fill is not None:
                    cell.fill = fill
                if font is not None:
                    cell.font = font
            ws.row_dimensions[rr].height = height
            return rr + 1

        link_font = Font(color='0563C1', size=12, underline='single')
        from openpyxl.worksheet.hyperlink import Hyperlink

        def set_internal_link(cell, sheet_name, anchor='A1'):
            """工作表内部跳转：用 location 而不是外部 rels，Excel / WPS 都认"""
            cell.hyperlink = Hyperlink(ref=cell.coordinate,
                                       location=f"'{sheet_name}'!{anchor}",
                                       display=str(cell.value or ''))
            cell.font = link_font

        # 分组：设了单独期间的账户各自一页，其余账户并排一页（横向）
        _custom_accs = [a for a in accs if acc_rng(a) != (frm, to)]
        _main_accs = [a for a in accs if acc_rng(a) == (frm, to)]
        groups = []
        if _main_accs:
            groups.append((_journal_name, _main_accs, (frm, to)))
        for _a in _custom_accs:
            groups.append((safe_sheet_name(_a['name'], used), [_a], acc_rng(_a)))
        # 每个账户落在哪一页的哪一列（目录跳转用）
        page_of = {}
        for _sn, _glist, _grng in groups:
            for _i, _a in enumerate(_glist):
                page_of[_a['id']] = (_sn, 4 + 3 * _i)

        # ---------- 抬头
        r = 1
        merge_text(r, 1, NC, f'{cp["name"]}　日记账',
                   font=Font(bold=True, size=18, color='1F4E79'),
                   align=Alignment(horizontal='left', vertical='center'))
        ws.row_dimensions[r].height = 34
        r += 1
        # 有账户单独设了期间时，抬头要说明（各页期间见账户余额目录的「期间」列）
        custom_rng = [a for a in accs if acc_rng(a) != (frm, to)]
        rng_note = ''
        if custom_rng:
            rng_note = (f'　　※ 其中 {len(custom_rng)} 个账户单独设定期间，'
                        f'详见「账户余额目录」的期间列')
        merge_text(r, 1, NC,
                   f'日期范围：{frm or "全部"} ~ {to or "全部"}{rng_note}　　'
                   f'生成时间：{datetime.now():%Y-%m-%d %H:%M}　　'
                   f'币种折算：按「设置 → 汇率」折 MOP　　'
                   f'余额口径：只含银行已入账流水（未兑现 / 未到账不导出）',
                   font=sub_font, align=Alignment(horizontal='left', vertical='center'))
        ws.row_dimensions[r].height = 20 if not custom_rng else 30
        ws.cell(r, 1).alignment = Alignment(horizontal='left', vertical='center',
                                            wrap_text=True)
        r += 2


        # ---------- 账户余额目录（带超链接，余额加粗突出）
        r = section(r, '📇 账户余额目录　（点账户名称或「打开明细」跳到该账户的工作表）')
        r = table_header(r, [
            (1, 1, '序号'), (2, 2, '账户名称'), (3, 3, '币别'), (4, 4, '银行'),
            (5, 5, '账号'), (6, 6, '期末余额'), (7, 7, '流水笔数'), (8, 8, '期间'),
            (9, 9, '明细'),
        ])
        bal_fill = PatternFill('solid', fgColor='EAF1F8')
        bal_font = Font(bold=True, size=13, color='1F4E79')
        custom_font = Font(bold=True, size=11, color='B45309')

        def rng_label(a):
            """目录里的期间简写：同年只写月-日，跨年写全年份"""
            f, t = acc_rng(a)
            if not f and not t:
                return '全部'
            if not f:
                return f'～{t}'
            if not t:
                return f'{f}～'
            if f[:4] == t[:4]:
                return f'{f[5:]}～{t[5:]}'
            return f'{f}～{t}'

        for i, a in enumerate(accs, 1):
            s = stats[a['id']]
            rr = r
            is_custom = acc_rng(a) != (frm, to)
            is_cash = a['id'] in cash_kind_ids
            r = data_row(r, [
                (1, 1, i, 'int'),
                (2, 2, ('💵 ' if is_cash else '') + a['name'], 'link'),
                (3, 3, a['currency'], 'center'),
                (4, 4, a['bank'] or ('现金库' if is_cash else ''), 'text'),
                (5, 5, a['account_no'] or '', 'text'),
                (6, 6, round(s['end_true'], 2), 'money'),
                (7, 7, s['n'], 'int'),
                (8, 8, rng_label(a), 'center'),
                (9, 9, '打开明细 →', 'link'),
            ], height=24)
            pc = ws.cell(rr, 8)
            if is_custom:
                pc.font = custom_font
                pc.fill = PatternFill('solid', fgColor='FEF3C7')
            _psn, _pcol = page_of[a['id']]
            for c in (2, 9):
                set_internal_link(ws.cell(rr, c), _psn,
                                  f'{get_column_letter(_pcol)}3')
            bc = ws.cell(rr, 6)
            bc.font = bal_font
            bc.fill = bal_fill
        if not accs:
            block_row(ws, r, 1, NC,
                      '本次未勾选任何账户页（只导出了定期存款页）' if all_my_accs
                      else '该公司还没有账户', font=hint_font,
                      align=left_wrap)
            r += 1
        r += 1

        # ---------- 现金盘点（有库存现金账户时才出现）
        incl_cash = bool(cash_kind_accs)
        if incl_cash:
            counts = db.execute(
                'SELECT * FROM cash_counts WHERE company_id=? '
                'ORDER BY count_date DESC, id DESC', (cp['id'],)).fetchall()
            r = section(r, '💵 现金盘点　（库存现金对账记录，不受日期范围筛选）', span=6)
            lk = ws.cell(r - 1, 7, '→ 面额明细' if counts else '（暂无盘点记录）')
            lk.alignment = Alignment(horizontal='left', vertical='center')
            if counts:
                set_internal_link(lk, '现金盘点')
            else:
                lk.font = Font(size=11, color='94A3B8')
            if counts:
                r = table_header(r, [(1, 1, '盘点日期'), (2, 2, '币种'),
                                     (3, 3, '账面应有'), (4, 4, '盘点实有'),
                                     (5, 5, '差异'), (6, 6, '盘点人'),
                                     (7, NC, '备注')])
                for h in counts:
                    items = []
                    for it in db.execute('SELECT * FROM cash_count_items '
                                         'WHERE count_id=? ORDER BY id', (h['id'],)):
                        ds = _denoms_of(db, it['id'])
                        items.append({**rowdict(it),
                                      **_cash_item_calc(rowdict(it), ds)})
                    book_mop = sum(i['book'] * fx(i['currency']) for i in items)
                    act_mop = sum(i['actual'] * fx(i['currency']) for i in items)
                    diff_mop = sum(i['diff'] * fx(i['currency']) for i in items)
                    r = data_row(r, [
                        (1, 1, h['count_date'], 'date'),
                        (2, 2, '/'.join(i['currency'] for i in items), 'center'),
                        (3, 3, round(book_mop, 2), 'money'),
                        (4, 4, round(act_mop, 2), 'money'),
                        (5, 5, round(diff_mop, 2), 'money'),
                        (6, 6, h['person'] or '', 'text'),
                        (7, NC, (f'监盘：{h["supervisor"]}　' if h['supervisor'] else '')
                         + (h['note'] or ''), 'text'),
                    ], height=22)
                    if abs(diff_mop) > 0.005:
                        dc = ws.cell(r - 1, 5)
                        dc.font = Font(bold=True, size=11, color='C0392B')
                r += 1

        for i, w in enumerate([6, 34, 8, 20, 24, 20, 15, 15, 10, 17, 16], 1):
            ws.column_dimensions[get_column_letter(i)].width = w
        ws.page_setup.orientation = 'landscape'
        ws.page_setup.paperSize = ws.PAPERSIZE_A3
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)

        # ---------- 账页：账户横向并排（单独期间的账户独立成页）
        for _sn, _glist, _grng in groups:
            sh = wb.create_sheet(_sn)
            write_multi_account_block(sh, 1, _glist, _grng)

        if incl_dep:
            if target is None:
                write_deposits_sheet(cp['id'])
        if incl_cash:
            if target is None:
                write_cash_counts_sheet(cp['id'])
        return wb

    if etype == 'journal':
        aid = request.args.get('account_id', type=int)
        accs = journal_accounts('WHERE a.id=?', (aid,))
        if not accs:
            return bad('账户不存在', 404)
        write_journal_sheet(accs)
        acc_name = re.sub(r'[\\/:*?"<>|]', '_', accs[0]['name'])
        parts = [acc_name]
        if frm or to:
            parts.append(f"{frm or '开始'}至{to or '至今'}")
        fname = f"日记账_{'_'.join(parts)}_{date.today():%Y%m%d}.xlsx"
    elif etype == 'deposits':
        write_deposits_sheet(request.args.get('company_id', type=int))
        fname = f'定期存款_{date.today():%Y%m%d}.xlsx'
    else:
        # 全量导出：默认本月；多公司合并成一个 Excel（总目录 → 各公司目录/账页 → 定期存款汇总）
        if not frm and not to and request.args.get('all') not in ('1', 'true', 'yes'):
            _t = date.today()
            frm = _t.replace(day=1).isoformat()
            to = (date(_t.year + _t.month // 12, _t.month % 12 + 1, 1)
                  - timedelta(days=1)).isoformat()
        all_accs = journal_accounts()
        comps_all = db.execute('SELECT * FROM companies ORDER BY sort, id').fetchall()
        rates_map = {x['currency']: x['rate'] for x in
                     db.execute('SELECT * FROM rates')}
        deps = db.execute(
            'SELECT d.*, c.name company_name FROM deposits d '
            'JOIN companies c ON c.id=d.company_id '
            'ORDER BY c.sort, c.id, d.start_date, d.id').fetchall()
        want = [int(x) for x in (request.args.get('companies') or '').split(',')
                if x.strip().isdigit()]
        targets = [c for c in comps_all if not want or c['id'] in want]
        if not targets:
            return bad('没有可导出的公司')
        if frm and to:
            span = f'{frm}至{to}'
        elif frm:
            span = f'{frm}起'
        elif to:
            span = f'截至{to}'
        else:
            span = '全部历史'
        files = []
        skipped = []
        # 一家公司：保持原来的单公司工作簿
        # 多家公司：合并成一个 Excel —— 总目录 + 每家公司（目录页 + 日记账页）+ 定期存款汇总
        multi = len(targets) > 1
        dep_targets = [c for c in targets
                       if (sel_dep is None or c['id'] in sel_dep)
                       and any(d['company_id'] == c['id'] for d in deps)]
        if multi:
            book = Workbook()
            book.remove(book.active)
            used_names = set()
            home_rows = []
            for cp in targets:
                sub = build_company_book(cp, all_accs, deps, rates_map,
                                         dep_in_book=False, target=book,
                                         used=used_names)
                if sub is None:
                    skipped.append(cp['name'])
                    continue
            # 总目录放最前面
            ws0 = book.create_sheet('目录', 0)
            ws0.sheet_view.showGridLines = False
            NC0 = 6
            ws0.merge_cells(start_row=1, start_column=1, end_row=1, end_column=NC0)
            tc = ws0.cell(1, 1, f'集团日记账　{span}')
            tc.font = Font(bold=True, size=18, color='1F4E79')
            tc.alignment = Alignment(horizontal='left', vertical='center')
            ws0.row_dimensions[1].height = 34
            ws0.merge_cells(start_row=2, start_column=1, end_row=2, end_column=NC0)
            ic = ws0.cell(2, 1,
                          f'生成时间：{datetime.now():%Y-%m-%d %H:%M}　　'
                          f'共 {len(targets)} 家公司　　'
                          f'币种折算：按「设置 → 汇率」折 MOP　　'
                          f'余额口径：只含银行已入账流水（未兑现 / 未到账不导出）')
            ic.font = Font(size=9, color='64748B')
            ic.alignment = Alignment(horizontal='left', vertical='center')
            ws0.row_dimensions[2].height = 18
            hd = ['序号', '公司', '账户数', '日记账页', '目录页', '币别']
            for c, v in enumerate(hd, 1):
                ws0.cell(4, c, v)
            style_header(ws0, 4, NC0)
            ws0.row_dimensions[4].height = 24
            from openpyxl.worksheet.hyperlink import Hyperlink
            rr = 5
            for i, cp in enumerate(targets, 1):
                if cp['name'] in skipped:
                    vals = [i, cp['name'], 0, '（未勾选工作表）', '（未勾选工作表）', '']
                    for c, v in enumerate(vals, 1):
                        cell = ws0.cell(rr, c, v)
                        cell.font = Font(size=11, color='94A3B8')
                        cell.border = border
                        cell.alignment = left_wrap if c in (2, 4, 5) else ctr
                    rr += 1
                    continue
                comp_accs = [a for a in all_accs if a['company_id'] == cp['id']]
                if sel_sheets is not None:
                    comp_accs = [a for a in comp_accs if a['id'] in sel_sheets]
                cur_names = [s.title for s in book.worksheets]
                j_name = cp['name'] if cp['name'] in cur_names else (
                    safe_lookup(book, cp['name'], cur_names))
                hdr_name = next((n for n in cur_names if n.startswith('目录·') and cp['name'] in n), '')
                curs = '、'.join(sorted({a['currency'] for a in comp_accs}))
                vals = [i, cp['name'], len(comp_accs), '打开 →', '打开 →', curs]
                for c, v in enumerate(vals, 1):
                    cell = ws0.cell(rr, c, v)
                    cell.border = border
                    cell.font = base_font
                    cell.alignment = left_wrap if c in (2, 4, 5) else ctr
                for c, target in ((4, j_name), (5, hdr_name)):
                    cell = ws0.cell(rr, c)
                    if target:
                        cell.hyperlink = Hyperlink(
                            ref=cell.coordinate,
                            location=f"'{target}'!A1", display=str(cell.value))
                        cell.font = Font(color='0563C1', size=11, underline='single')
                rr += 1
            if not [c for c in targets if c['name'] not in skipped]:
                return bad('没有可导出的工作表（选中的公司都没有勾选任何账户页或定期存款页）', 400)
            # 定期存款汇总放最后
            if dep_targets:
                write_deposits_sheet(None, target=book, summary=True, span=span,
                                     rates=rates_map,
                                     company_ids={c['id'] for c in dep_targets})
            for _ws in book.worksheets:
                for _row in _ws.iter_rows():
                    for _cell in _row:
                        _f = _cell.font
                        _cell.font = Font(name=FONT_NAME, size=_f.sz, bold=_f.b,
                                          italic=_f.i, underline=_f.u,
                                          color=_f.color)
            book.calculation.fullCalcOnLoad = True
            return send_file(_save_buf(book), as_attachment=True,
                             download_name=f'日记账_{span}_{date.today():%Y%m%d}.xlsx',
                             mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        for cp in targets:
            book = build_company_book(cp, all_accs, deps, rates_map,
                                      dep_in_book=not multi)
            if book is None:
                skipped.append(cp['name'])
                continue
            for _ws in book.worksheets:
                for _row in _ws.iter_rows():
                    for _cell in _row:
                        _f = _cell.font
                        _cell.font = Font(name=FONT_NAME, size=_f.sz, bold=_f.b,
                                          italic=_f.i, underline=_f.u,
                                          color=_f.color)
            book.calculation.fullCalcOnLoad = True
            safe_cp = re.sub(r'[\\/:*?"<>|]', '_', cp['name'])
            fn = f'{safe_cp}_{span}_日记账.xlsx'
            files.append((fn, book))
        if not files:
            return bad('没有可导出的工作表（选中的公司都没有勾选任何账户页或定期存款页）', 400)
        if len(files) == 1:
            return send_file(_save_buf(files[0][1]), as_attachment=True,
                             download_name=files[0][0])

    # 全表统一使用对中文友好的字体，并去掉所有斜体
    for _ws in wb.worksheets:
        for _row in _ws.iter_rows():
            for _cell in _row:
                _f = _cell.font
                _cell.font = Font(name=FONT_NAME, size=_f.sz, bold=_f.b,
                                  italic=_f.i, underline=_f.u,
                                  color=_f.color)

    wb.calculation.fullCalcOnLoad = True  # 打开 Excel 时立即重算所有公式
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix='.xlsx')
    wb.save(tmp.name)
    tmp.close()
    return send_file(tmp.name, as_attachment=True, download_name=fname)


@app.get('/api/export/html')
def export_html():
    """导出单文件 HTML 账页：只读，可切公司 / 改日期 / 勾账户 / 打印存 PDF。

    数据全部内嵌，不依赖后端与网络；口径与 Excel 账页一致（只含已入账流水）。
    """
    frm = (request.args.get('from') or '').strip()
    to = (request.args.get('to') or '').strip()
    if frm and not DATE_RE.match(frm):
        return bad('开始日期格式应为 YYYY-MM-DD')
    if to and not DATE_RE.match(to):
        return bad('结束日期格式应为 YYYY-MM-DD')
    db = get_db()
    want = [int(x) for x in (request.args.get('companies') or '').split(',')
            if x.strip().isdigit()]
    comps = db.execute('SELECT * FROM companies ORDER BY sort, id').fetchall()
    if want:
        comps = [c for c in comps if c['id'] in want]
    if not comps:
        return bad('没有可导出的公司')

    out = []
    for c in comps:
        accs = db.execute('SELECT * FROM accounts WHERE company_id=? '
                          'ORDER BY sort, id', (c['id'],)).fetchall()
        ac = []
        for a in accs:
            rows = db.execute(
                'SELECT date, description, party, debit, credit, check_no, note, '
                'pending, id FROM entries WHERE account_id=? ORDER BY date, id',
                (a['id'],)).fetchall()
            # 与系统日记账一致：保留未兑现/未到账（前端分段显示）、标签、组合分录小明细
            row_ids = [r['id'] for r in rows]
            tm = entry_tags_map(db, row_ids)
            im = entry_items_map(db, row_ids)
            ents = []
            for r in rows:
                if to and r['date'] > to:
                    continue          # 只把期间内的流水内嵌，之后可在浏览器里在线补取
                if r['pending']:
                    continue          # 未兑现 / 未到账不导出（与 Excel 账页口径一致）
                e = {'id': r['id'], 'date': r['date'], 'desc': r['description'] or '',
                     'party': r['party'] or '',
                     'debit': round(r['debit'] or 0, 2),
                     'credit': round(r['credit'] or 0, 2),
                     'check': r['check_no'] or '', 'note': r['note'] or '',
                     'pending': 0}
                tgs = tm.get(r['id']) or []
                if tgs:
                    e['tags'] = [{'name': x['name']} for x in tgs]
                its = im.get(r['id']) or []
                if len(its) >= 2:
                    e['items'] = [{'description': it['description'] or '',
                                   'party': it['party'] or '',
                                   'amount': round(it['amount'] or 0, 2)}
                                  for it in its]
                ents.append(e)
            ac.append({'id': a['id'], 'name': a['name'],
                       'no': a['account_no'] or '', 'bank': a['bank'] or '',
                       'kind': a['kind'] or 'bank',
                       'currency': a['currency'] or '',
                       'opening': round(a['opening'] or 0, 2),
                       'hasMore': 1 if (to and any(r['date'] > to and not r['pending'] for r in rows)) else 0,
                       'entries': ents})
        out.append({'id': c['id'], 'name': c['name'], 'accounts': ac})

    span = f'{frm or "全部"}至{to or "全部"}'
    title = (out[0]['name'] if len(out) == 1
             else f'集团日记账（{len(out)} 家公司）')
    page = build_html(out, title, frm, to,
                      datetime.now().strftime('%Y-%m-%d %H:%M'))
    fname = (f'{out[0]["name"]}_{span}_日记账.html' if len(out) == 1
             else f'日记账_{span}_{len(out)}家公司.html')
    fname = re.sub(r'[\\/:*?"<>|]', '_', fname)
    resp = Response(page)   # 默认 text/html; charset=utf-8
    resp.headers['Content-Disposition'] = (
        'attachment; filename="journal.html"; filename*=UTF-8\'\''
        + quote(fname))
    return resp


@app.get('/api/export/agent/<path:name>')
def export_agent_file(name):
    """AI 生成的导出文件下载口。只开放 data/exports 下的文件。"""
    d = os.path.join(DATA_DIR, 'exports')
    os.makedirs(d, exist_ok=True)
    # 文件名带时间戳前缀防覆盖，下载时还原成干净名字
    dl = re.sub(r'^\d{8}_\d{6}_', '', name)
    return send_from_directory(d, name, as_attachment=True, download_name=dl)


@app.get('/api/backup')
def backup():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        z.write(DB_PATH, 'journal.db')
        for fn in os.listdir(UPLOAD_DIR):
            z.write(os.path.join(UPLOAD_DIR, fn), f'uploads/{fn}')
    buf.seek(0)
    return send_file(buf, as_attachment=True,
                     download_name=f'日记账备份_{date.today():%Y%m%d}.zip',
                     mimetype='application/zip')


@app.post('/api/restore')
def restore():
    f = request.files.get('file')
    if not f:
        return bad('请选择备份 zip 文件')
    tmpdir = tempfile.mkdtemp()
    try:
        zf = zipfile.ZipFile(f)
        names = zf.namelist()
        if 'journal.db' not in names:
            return bad('备份文件缺少 journal.db，无法恢复')
        zf.extractall(tmpdir)
        try:
            desk_audit.validate_db(os.path.join(tmpdir, 'journal.db'))
        except (ValueError, sqlite3.Error) as exc:
            return bad('备份数据库校验失败：'+str(exc))
        desk_audit.backup(get_db(), DATA_DIR, True)
    except zipfile.BadZipFile:
        return bad('无法读取 zip 文件')
    with _write_lock:
        shutil.copyfile(os.path.join(tmpdir, 'journal.db'), DB_PATH)
        _migrate()
        for fn in os.listdir(UPLOAD_DIR):
            try:
                os.remove(os.path.join(UPLOAD_DIR, fn))
            except OSError:
                pass
        updir = os.path.join(tmpdir, 'uploads')
        if os.path.isdir(updir):
            for fn in os.listdir(updir):
                shutil.copyfile(os.path.join(updir, fn),
                                os.path.join(UPLOAD_DIR, fn))
    shutil.rmtree(tmpdir, ignore_errors=True)
    return jsonify({'ok': True})


desk.register(sys.modules[__name__])

# ---------------------------------------------------------------- main
def port_open():
    s = socket.socket()
    try:
        s.bind(('127.0.0.1', PORT))
        s.close()
        return False
    except OSError:
        return True


# 导出工具要在这里绑定：export_excel / export_cash_counts 都在上面定义完了，
# 放在注册蓝图那儿会因为函数还没定义而失败。
try:
    from agent_extra import bind_app as _bind_export
    _bind_export(app, {'excel': export_excel, 'cash_counts': export_cash_counts,
                       'del_attachment': del_attachment})
except Exception as _e:
    print('[agent] 导出工具绑定失败:', _e)

# MCP 服务器在后台预热：连不上的只是记下原因，不挡启动、不挡对话。
try:
    from agent_mcp import warm as _mcp_warm
    _mcp_warm()
except Exception as _e:
    print('[agent] MCP 预热跳过:', _e)


def deposit_clock():
    # 浏览器关闭时也处理到期。通过与启动相同的请求上下文保留备份、结账保护和操作日志。
    tick = threading.Event()
    while True:
        try:
            with _write_lock, app.test_request_context('/api/bootstrap'):
                deposit_terms.settle_due(get_db())
        except Exception:
            app.logger.exception('到期利息检查失败，将自动重试')
        tick.wait(60)


if __name__ == '__main__':
    if os.environ.get('NO_BROWSER') != '1':
        if port_open():
            webbrowser.open(f'http://127.0.0.1:{PORT}')
            print(f'已有实例在运行，已打开浏览器 http://127.0.0.1:{PORT}')
            sys.exit(0)
        threading.Timer(1.2, lambda: webbrowser.open(
            f'http://127.0.0.1:{PORT}')).start()
    print(f'日记账 BI 系统 已启动: http://127.0.0.1:{PORT}')
    threading.Thread(target=deposit_clock,daemon=True,name='deposit-clock').start()
    app.run(host='127.0.0.1', port=PORT, debug=False)
