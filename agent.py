# -*- coding: utf-8 -*-
"""AI Agent —— 自然语言查账

设计要点
--------
* 只依赖标准库（urllib），不新增第三方包，保持「拷贝文件夹就能跑」。
* 兼容一切 OpenAI 格式的 /chat/completions 接口（DeepSeek / OpenAI / 通义 /
  智谱 / Kimi / 硅基流动 / Ollama / 任意自建网关）。
* Agent 循环：模型 → 工具调用 → 回填结果 → 再问模型，直到给出最终回答。
* 查询工具只读。记账和维护工具由 agent_core 与写入层按模式管理。
* 每个工具结果自动附带「链接」，前端渲染成可点击按钮；另提供 show_links
  让模型可以主动推送链接给用户。
"""
import json
import os
import re
import sqlite3
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
import urllib.error
import urllib.request
from datetime import date, datetime

from flask import Blueprint, jsonify, request

# ---------------------------------------------------------------- 路径 / 配置
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get('JOURNAL_DATA_DIR') or os.path.join(BASE_DIR, 'data')
DB_PATH = os.path.join(DATA_DIR, 'journal.db')
CONFIG_PATH = os.path.join(DATA_DIR, 'agent_config.json')

# 链接数量控制：宁可少给几条「对得上的」，也不要一次刷屏
LINK_PER_TOOL = 4   # 单个工具最多贡献几条链接
LINK_TOTAL = 6      # 一轮回答最多显示几条
LINK_MODEL_MAX = 5  # 模型用 show_links 主动推送时最多几条

DEFAULT_CONFIG = {
    'provider': 'deepseek',
    'base_url': 'https://api.deepseek.com/v1',
    'model': 'deepseek-chat',
    'api_key': '',
    'temperature': 0.2,
    'max_rounds': 6,
    'timeout': 90,
}

# 预设：用户选一个就自动填好 base_url + model，仍可手动改
PRESETS = [
    {'id': 'deepseek', 'name': 'DeepSeek（国内直连）',
     'base_url': 'https://api.deepseek.com/v1', 'model': 'deepseek-chat',
     'key_url': 'https://platform.deepseek.com/api_keys',
     'note': 'deepseek-chat 便宜够用；deepseek-reasoner 推理更强但更慢'},
    {'id': 'openai', 'name': 'OpenAI',
     'base_url': 'https://api.openai.com/v1', 'model': 'gpt-4o-mini',
     'key_url': 'https://platform.openai.com/api-keys',
     'note': '国内需自备代理；可换成 gpt-4o / gpt-4.1'},
    {'id': 'dashscope', 'name': '通义千问（阿里云百炼）',
     'base_url': 'https://dashscope.aliyuncs.com/compatible-mode/v1',
     'model': 'qwen-plus',
     'key_url': 'https://bailian.console.aliyun.com/',
     'note': '兼容模式，qwen-plus / qwen-max / qwen-turbo'},
    {'id': 'zhipu', 'name': '智谱 GLM',
     'base_url': 'https://open.bigmodel.cn/api/paas/v4',
     'model': 'glm-4-flash',
     'key_url': 'https://bigmodel.cn/usercenter/apikeys',
     'note': 'glm-4-flash 免费额度大'},
    {'id': 'moonshot', 'name': 'Kimi（月之暗面）',
     'base_url': 'https://api.moonshot.cn/v1', 'model': 'moonshot-v1-8k',
     'key_url': 'https://platform.moonshot.cn/console/api-keys',
     'note': '长上下文，适合整本账的宏观提问'},
    {'id': 'siliconflow', 'name': '硅基流动 SiliconFlow',
     'base_url': 'https://api.siliconflow.cn/v1',
     'model': 'Qwen/Qwen2.5-72B-Instruct',
     'key_url': 'https://cloud.siliconflow.cn/account/ak',
     'note': '聚合多家开源模型，便宜'},
    {'id': 'ollama', 'name': 'Ollama（本地，无需 Key）',
     'base_url': 'http://127.0.0.1:11434/v1', 'model': 'qwen2.5:7b',
     'key_url': 'https://ollama.com/download',
     'note': '本地跑，数据不出机器；需先 ollama pull 模型'},
    {'id': 'custom', 'name': '自定义 / 公司网关',
     'base_url': '', 'model': '', 'key_url': '', 'note': '填任意 OpenAI 兼容地址'},
]


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    try:
        with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
            cfg.update(json.load(f) or {})
    except (OSError, ValueError):
        pass
    return cfg


def save_config(cfg):
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = CONFIG_PATH + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, CONFIG_PATH)


def mask_key(k):
    if not k:
        return ''
    if len(k) <= 10:
        return k[:2] + '****'
    return k[:6] + '****' + k[-4:]


# ---------------------------------------------------------------- 数据库（只读）
def db():
    # 路径中的 #、? 不能被 SQLite 当成 URI 分隔符。
    con = sqlite3.connect(Path(DB_PATH).resolve().as_uri() + '?mode=ro', uri=True, timeout=10)
    con.row_factory = sqlite3.Row
    return con


_snapshot = ContextVar('agent_snapshot', default=None)


@contextmanager
def read_snapshot():
    """一次复合查询共享同一只读事务，不跨模型请求持锁。"""
    if _snapshot.get() is not None:
        yield
        return
    con = db()
    token = _snapshot.set(con)
    try:
        con.execute('BEGIN')
        yield
    finally:
        _snapshot.reset(token)
        con.close()


def rows(sql, params=()):
    current = _snapshot.get()
    if current is not None:
        return [dict(r) for r in current.execute(sql, params).fetchall()]
    con = db()
    try:
        return [dict(r) for r in con.execute(sql, params).fetchall()]
    finally:
        con.close()


def one(sql, params=()):
    r = rows(sql, params)
    return r[0] if r else None


def money(v):
    return round(float(v or 0), 2)


# ---------------------------------------------------------------- 工具实现
MAX_ROWS = 200


def _acct_balance(aid, as_of=None):
    """账户余额：期初 + Σ(收-支)；同时给出不含未兑现/未到账的实际余额"""
    a = one('SELECT * FROM accounts WHERE id=?', (aid,))
    if not a:
        return None
    cond, p = 'account_id=?', [aid]
    if as_of:
        cond += ' AND date<=?'
        p.append(as_of)
    s = one(f'SELECT SUM(debit) d, SUM(credit) c FROM entries WHERE {cond}', p)
    b = one(f'SELECT SUM(debit) d, SUM(credit) c FROM entries '
            f'WHERE {cond} AND pending=0', p)
    opening = float(a['opening'] or 0)
    return {
        'opening': money(opening),
        'balance': money(opening + (s['d'] or 0) - (s['c'] or 0)),
        'actual_balance': money(opening + (b['d'] or 0) - (b['c'] or 0)),
        'pending_net': money((s['d'] or 0) - (s['c'] or 0)
                             - (b['d'] or 0) + (b['c'] or 0)),
    }


def t_list_companies(args):
    data = rows('SELECT id, name FROM companies ORDER BY sort, id')
    return {'companies': data, 'count': len(data)}, []


def t_list_accounts(args):
    cid = args.get('company_id')
    sql = ('SELECT a.*, c.name company_name FROM accounts a '
           'JOIN companies c ON c.id=a.company_id')
    p = []
    if cid:
        sql += ' WHERE a.company_id=?'
        p.append(int(cid))
    sql += ' ORDER BY a.company_id, a.sort, a.id'
    out, links = [], []
    for a in rows(sql, p):
        bal = _acct_balance(a['id'], date.today().isoformat()) or {}
        out.append({
            'account_id': a['id'], 'company': a['company_name'],
            'name': a['name'], 'currency': a['currency'],
            'kind': a['kind'], 'bank': a['bank'],
            'account_no': a['account_no'],
            'opening': money(a['opening']), 'balance': bal.get('balance'),
            'actual_balance': bal.get('actual_balance'),
        })
        if len(links) < LINK_PER_TOOL:
            links.append({'label': f"{a['company_name']} · {a['name']}（{a['currency']}）",
                          'target': f"journal:{a['id']}"})
    return {'accounts': out, 'count': len(out)}, links


def _kw_terms(raw):
    """keyword 允许字符串或字符串数组；多个词之间是「同时满足」。"""
    if isinstance(raw, (list, tuple)):
        items = raw
    else:
        items = str(raw or '').replace('，', ',').replace('、', ',').split(',')
    out = []
    for x in items:
        s = str(x or '').strip()
        if s and s not in out:
            out.append(s)
    return out[:6]


def _kw_sql(term):
    """一个关键词的匹配条件：摘要/票号/对方/项目/备注 + 组合分录的小明细（共 8 个占位符）。"""
    return ('(e.description LIKE ? OR e.check_no LIKE ? OR e.party LIKE ?'
            ' OR e.project LIKE ? OR e.note LIKE ? OR e.id IN ('
            'SELECT entry_id FROM entry_items WHERE description LIKE ?'
            ' OR party LIKE ? OR note LIKE ?))')


KW_SLOTS = 8      # _kw_sql 里的占位符个数，改 SQL 必须同步改这里


def _entry_filters(args):
    """明细和聚合共用筛选条件。即使零命中也保留记账日期。"""
    cond, p = [], []
    if args.get('account_id'):
        cond.append('e.account_id=?')
        p.append(int(args['account_id']))
    if args.get('company_id'):
        cond.append('a.company_id=?')
        p.append(int(args['company_id']))
    if args.get('currency'):
        cond.append('a.currency=?')
        p.append(str(args['currency']).upper())
    for key, op in [('date_from', '>='), ('date_to', '<=')]:
        if args.get(key):
            cond.append('e.date' + op + '?')
            p.append(date.fromisoformat(str(args[key])).isoformat())
    if args.get('date_from') and args.get('date_to') and args['date_from'] > args['date_to']:
        raise ValueError('开始日期不能晚于结束日期')
    terms = _kw_terms(args.get('keyword'))
    for t in terms:
        cond.append(_kw_sql(t))
        p += [f'%{t}%'] * KW_SLOTS
    if args.get('party'):
        cond.append('e.party LIKE ?')
        p.append(f"%{args['party']}%")
    if args.get('project'):
        cond.append('e.project LIKE ?')
        p.append(f"%{args['project']}%")
    if args.get('tag'):
        cond.append('e.id IN (SELECT et.entry_id FROM entry_tags et '
                    'JOIN tags t ON t.id=et.tag_id WHERE t.name LIKE ?)')
        p.append(f"%{args['tag']}%")
    direction = str(args.get('direction') or '').lower()
    if direction in ('in', 'income', '收', '收入'):
        cond.append('e.debit>0')
    elif direction in ('out', 'expense', '支', '支出'):
        cond.append('e.credit>0')
    elif direction not in ('', 'all'):
        raise ValueError('direction 只能是 in、out 或 all')
    if args.get('min_amount'):
        cond.append('(e.debit>=? OR e.credit>=?)')
        p += [float(args['min_amount'])] * 2
    if args.get('exact_amount'):
        cond.append('(ROUND(e.debit,2)=? OR ROUND(e.credit,2)=?)')
        p += [float(args['exact_amount'])] * 2
    status = str(args.get('status') or '').lower()
    if status in ('pending', 'uncleared', '未兑现', '未到账'):
        cond.append('e.pending=1')
    elif status in ('booked', 'cleared', '已入账', '已兑现'):
        cond.append('e.pending=0')
    elif status not in ('', 'all'):
        raise ValueError('status 只能是 booked、pending 或 all')
    where = ('WHERE ' + ' AND '.join(cond)) if cond else ''
    return ('FROM entries e JOIN accounts a ON a.id=e.account_id '
            'JOIN companies c ON c.id=a.company_id ' + where), p


def _flow_totals(base, params):
    currencies = rows('SELECT a.currency, COUNT(*) n, SUM(e.debit) d, SUM(e.credit) c, '
                      'SUM(e.pending) pending, MIN(e.date) mn, MAX(e.date) mx ' + base +
                      ' GROUP BY a.currency ORDER BY a.currency', params)
    by_cur = {}
    for r in currencies:
        income, expense = money(r['d']), money(r['c'])
        by_cur[r['currency']] = {'count': r['n'], 'net': money(income-expense),
                                 'in': income, 'out': expense}
    # 单币种保留原合计，多币种各自列示。
    total = {'count': sum(r['n'] for r in currencies),
             'in': None, 'out': None, 'net': None}
    if len(by_cur) == 1:
        total.update(next(iter(by_cur.values())))
    elif not by_cur:
        total.update({'in': 0, 'out': 0, 'net': 0})
    total['pending_count'] = sum(r['pending'] or 0 for r in currencies)
    first = min((r['mn'] for r in currencies), default=None)
    last = max((r['mx'] for r in currencies), default=None)
    return total, by_cur, first, last


def t_query_entries(args):
    base, params = _entry_filters(args)
    total, by_cur, first, last = _flow_totals(base, params)
    limit = max(1, min(int(args.get('limit') or 30), MAX_ROWS))
    offset = max(0, int(args.get('offset') or 0))
    order = 'ASC' if str(args.get('order') or '').lower() == 'asc' else 'DESC'
    sort_by = args.get('sort_by') or 'date'
    if sort_by not in ('amount', 'date'):
        return {'error': '明细仅支持按 date 或 amount 排序'}, []
    if sort_by == 'amount' and len(by_cur) > 1:
        return {'error': '不同币种不能直接按金额排名，请指定 currency 分别查询',
                'by_currency': by_cur}, []
    sort = f'MAX(e.debit,e.credit) {order}, ' if sort_by == 'amount' else ''
    rr = rows(f'SELECT e.*, a.name account_name, a.currency, a.company_id, '
              f'c.name company_name {base} '
              f'ORDER BY {sort}e.date {order}, e.id {order} LIMIT ? OFFSET ?',
              params + [limit, offset])

    links, out = [], []
    for r in rr:
        target = f"entry:{r['id']}:{r['account_id']}"
        row = {
            'entry_id': r['id'], 'date': r['date'],
            'account_id': r['account_id'], 'company_id': r['company_id'],
            'company': r['company_name'], 'account': r['account_name'],
            'currency': r['currency'], 'check_no': r['check_no'],
            'description': r['description'], 'party': r['party'],
            'project': r['project'], 'note': r['note'],
            'debit_in': money(r['debit']), 'credit_out': money(r['credit']),
            'pending': bool(r['pending']),
            'link': target,   # 供模型在 show_links 里原样引用，不要写进正文
        }
        out.append(row)
        kind = '未兑现' if r['pending'] else '已入账'
        amt = (f"收 {money(r['debit']):,.2f}" if r['debit']
               else f"支 {money(r['credit']):,.2f}")
        if len(links) < LINK_PER_TOOL:
            links.append({
                'label': f"{r['date']} {r['description'] or r['check_no'] or '流水'}"
                         f" · {amt} {r['currency']} · {kind}",
                'target': target,
            })
    res = {
        'total': total['count'], 'sum_in': total['in'], 'sum_out': total['out'],
        'net': total['net'], 'by_currency': by_cur, 'date_min': first, 'date_max': last,
        'pending_count': total['pending_count'], 'offset': offset, 'returned': len(out), 'entries': out,
    }
    if offset + len(out) < total['count']:
        res['next_offset'] = offset + len(out)
    if not total['count'] and (args.get('date_from') or args.get('date_to')):
        res['hint'] = '指定记账日期范围内未命中。若用户明确要查业务所属期，另按摘要查询，分开说明。'
    return res, links


def t_account_balance(args):
    aid = args.get('account_id')
    if not aid:
        return {'error': '缺少 account_id，可先调用 list_accounts'}, []
    a = one('SELECT a.*, c.name company_name FROM accounts a '
            'JOIN companies c ON c.id=a.company_id WHERE a.id=?', (int(aid),))
    if not a:
        return {'error': f'账户 {aid} 不存在'}, []
    as_of = date.fromisoformat(str(args.get('as_of') or date.today())).isoformat()
    bal = _acct_balance(int(aid), as_of)
    return {
        'company': a['company_name'], 'account': a['name'],
        'currency': a['currency'], 'kind': a['kind'],
        'account_no': a['account_no'], 'as_of': as_of,
        **bal,
        'note': ('实际可用余额 = 账面余额 − 待入账净额。未兑现支出要加回，未到账收入要扣除。'
                 f"本户 {bal['balance']:,.2f} − ({bal['pending_net']:,.2f}) = {bal['actual_balance']:,.2f}。"
                 '直接使用实际可用余额，不重复扣款。负数仅反映日记账数据，无法证明银行透支。'),
    }, [{'label': f"{a['company_name']} · {a['name']} 日记账",
         'target': f'journal:{aid}'}]


def t_company_summary(args):
    cid = args.get('company_id')
    df, dt = args.get('date_from'), args.get('date_to')
    companies = rows('SELECT id, name FROM companies ORDER BY sort, id')
    if cid:
        companies = [c for c in companies if c['id'] == int(cid)]
    out, links = [], []
    for c in companies:
        accs = rows('SELECT * FROM accounts WHERE company_id=? '
                    'ORDER BY sort, id', (c['id'],))
        by_cur = {}
        for a in accs:
            bal = _acct_balance(a['id'], dt or date.today().isoformat()) or {}
            cur = a['currency']
            k = f"{cur}｜{'银行' if a['kind'] == 'bank' else '现金'}"
            if k not in by_cur:
                by_cur[k] = {'currency': cur, 'kind': a['kind'],
                             'balance': 0.0, 'actual_balance': 0.0,
                             'accounts': 0}
            by_cur[k]['balance'] += bal.get('balance') or 0
            by_cur[k]['actual_balance'] += bal.get('actual_balance') or 0
            by_cur[k]['accounts'] += 1
        base, params = _entry_filters(dict(args, company_id=c['id']))
        flow = rows(f'SELECT a.currency cur, SUM(e.debit) d, SUM(e.credit) c, '
                    f'COUNT(*) n {base} GROUP BY a.currency', params)
        out.append({
            'company_id': c['id'], 'company': c['name'],
            'balance_as_of': dt or date.today().isoformat(),
            'period': {'from': df or '(全部)', 'to': dt or '(全部)'},
            'balances': [{**v, 'balance': money(v['balance']),
                          'actual_balance': money(v['actual_balance'])}
                         for v in by_cur.values()],
            'flows': [{'currency': f['cur'], 'count': f['n'],
                       'in': money(f['d']), 'out': money(f['c']),
                       'net': money((f['d'] or 0) - (f['c'] or 0))}
                      for f in flow],
        })
        if len(links) < LINK_PER_TOOL:
            links.append({'label': f"{c['name']} 总览",
                          'target': f"dashboard:{c['id']}"})
    return {'summaries': out}, links


def t_list_deposits(args):
    from deposit_terms import interest as term_interest
    cond, p = [], []
    if args.get('company_id'):
        cond.append('d.company_id=?')
        p.append(int(args['company_id']))
    where = ('WHERE ' + ' AND '.join(cond)) if cond else ''
    rr = rows('SELECT d.*, c.name company_name,t.term_no,t.entry_id,t.account_id interest_account_id,t.issue,t.posted_cents '
              'FROM deposits d LEFT JOIN deposit_terms t ON t.deposit_id=d.id AND t.snapshot IS NULL '
              f'JOIN companies c ON c.id=d.company_id {where} '
              f'ORDER BY d.end_date, d.id', p)
    today = date.today()
    out, links = [], []
    for d in rr:
        left = None
        try:
            left = (datetime.strptime(d['end_date'], '%Y-%m-%d').date() - today).days
        except (ValueError, TypeError):
            pass
        days = None
        try:
            days = (datetime.strptime(d['end_date'], '%Y-%m-%d').date()
                    - datetime.strptime(d['start_date'], '%Y-%m-%d').date()).days
        except (ValueError, TypeError):
            pass
        try:
            interest = term_interest(d)/100
        except ValueError:
            interest = None
        out.append({
            'deposit_id':d['id'],'company_id':d['company_id'],'term_no':d['term_no'] or 1,
            'interest_account_id':d['interest_account_id'],'original_interest_entry_id':d['entry_id'],
            'original_interest_amount':d['posted_cents']/100 if d['entry_id'] else None,'issue':d['issue'],
            'company': d['company_name'], 'bank': d['bank'],
            'order_no': d['order_no'], 'currency': d['currency'],
            'principal': money(d['principal']), 'rate': d['rate'],
            'start_date': d['start_date'], 'end_date': d['end_date'],
            'days': days, 'interest_est': interest,
            'days_to_maturity': left,
            'matured': (left is not None and left <= 0),
        })
        target = f'deposits:{d["company_id"]}'
        if len(links) < LINK_PER_TOOL and all(x['target'] != target for x in links):
            links.append({'label': f"{d['company_name']} · {d['bank']} "
                                   f"{money(d['principal']):,.2f} {d['currency']}",
                          'target': target})
    return {'deposits': out, 'count': len(out)}, links


def t_list_tags(args):
    rr = rows('SELECT t.id, t.name, t.color, COUNT(et.entry_id) n FROM tags t '
              'LEFT JOIN entry_tags et ON et.tag_id=t.id GROUP BY t.id')
    return {'tags': rr}, []


def t_list_cash_counts(args):
    cond, p = [], []
    if args.get('company_id'):
        cond.append('cc.company_id=?')
        p.append(int(args['company_id']))
    where = ('WHERE ' + ' AND '.join(cond)) if cond else ''
    rr = rows(f'SELECT cc.*, c.name company_name FROM cash_counts cc '
              f'JOIN companies c ON c.id=cc.company_id {where} '
              f'ORDER BY cc.count_date DESC, cc.id DESC LIMIT 50', p)
    links = []
    for r in rr:
        target = f"cash:{r['company_id']}"
        if len(links) < LINK_PER_TOOL and all(x['target'] != target for x in links):
            links.append({'label': f"{r['company_name']} · {r['count_date']} 盘点单",
                          'target': target})
    return {'cash_counts': rr, 'count': len(rr)}, links


def t_data_overview(args):
    """一次调用拿全库概况：几家公司、几个账户、流水区间与规模 —— 替代
    list_companies + list_accounts 两步试探，省一轮往返。"""
    comps = rows('SELECT c.id, c.name, COUNT(a.id) accs '
                 'FROM companies c LEFT JOIN accounts a ON a.company_id=c.id '
                 'GROUP BY c.id ORDER BY c.sort, c.id')
    totals, by_cur, first, last = _flow_totals(*_entry_filters({}))
    curs = rows('SELECT currency, COUNT(*) n FROM accounts GROUP BY currency')
    tags = one('SELECT COUNT(*) n FROM tags') or {}
    deposits = rows('SELECT currency, SUM(principal) p, COUNT(*) n FROM deposits GROUP BY currency')
    principal = {d['currency']: money(d['p']) for d in deposits}
    return {
        'companies': comps, 'company_count': len(comps),
        'account_count': sum(int(c['accs'] or 0) for c in comps),
        'currencies': curs,
        'entries': {'count': totals['count'], 'date_min': first, 'date_max': last,
                    'sum_in': totals['in'], 'sum_out': totals['out'], 'by_currency': by_cur},
        'tag_count': tags.get('n') or 0,
        'deposit_count': sum(d['n'] for d in deposits),
        'deposit_by_currency': principal,
        'deposit_principal': next(iter(principal.values()), 0) if len(principal) <= 1 else None,
    }, []


_AGG_GROUP = {
    'month': "substr(e.date,1,7)",
    'party': "COALESCE(NULLIF(e.party,''),'(未填对方)')",
    'project': "COALESCE(NULLIF(e.project,''),'(未填项目)')",
    'account': "a.name",
    'company': "c.name",
    'currency': "a.currency",
    'day': "e.date",
}


def t_aggregate_entries(args):
    """按维度聚合：趋势、排名、占比一次算完，不用把几百条明细丢给模型。"""
    gb = str(args.get('group_by') or 'month').lower()
    expr = _AGG_GROUP.get(gb)
    if not expr:
        return {'error': f'group_by 只支持 {list(_AGG_GROUP)}'}, []
    base, params = _entry_filters(args)
    total, by_cur, _, _ = _flow_totals(base, params)
    direction = str(args.get('direction') or '').lower()
    default = ('out' if direction in ('out','expense','支','支出') else
               'in' if direction in ('in','income','收','收入') else 'net')
    metric = args.get('sort_by') or default
    sort = {'out':'SUM(e.credit)', 'in':'SUM(e.debit)', 'net':'SUM(e.debit)-SUM(e.credit)',
            'count':'COUNT(*)', 'key':expr}.get(metric)
    if not sort:
        return {'error':'不支持的排序指标'}, []
    limit = max(1, min(int(args.get('limit') or 20), 60))
    order = 'ASC' if str(args.get('order') or '').lower() == 'asc' else 'DESC'
    # 同名账户用主键区分，每个币种单独排名和计算占比。
    identity = {'account':'a.id', 'company':'c.id'}.get(gb, 'NULL')
    sql = (f'SELECT {expr} k, {identity} gid, a.currency, COUNT(*) n, '
           f'SUM(e.debit) d, SUM(e.credit) c, '
           f'ROW_NUMBER() OVER (PARTITION BY a.currency ORDER BY {sort} '
           f'{order}, {expr}, {identity}) pos {base} GROUP BY a.currency, k, gid')
    rr = rows(f'SELECT * FROM ({sql}) WHERE pos<=? ORDER BY currency, pos', params+[limit])
    out = []
    for r in rr:
        din, cout = money(r['d']), money(r['c'])
        cur = by_cur[r['currency']]
        item = {'key': r['k'], 'currency': r['currency'], 'count': r['n'],
                'in': din, 'out': cout, 'net': money(din - cout),
                'share_out': round(cout / cur['out'] * 100, 2) if cur['out'] else 0,
                'share_in': round(din / cur['in'] * 100, 2) if cur['in'] else 0}
        if r['gid'] is not None:
            item[gb + '_id'] = r['gid']
        out.append(item)
    return {'group_by': gb, 'sort_by': metric, 'rows': out, 'returned': len(out),
            'total': total, 'by_currency': by_cur}, []


def t_compare_periods(args):
    """两期对比：本期 vs 上期，按币种拆开，直接给变动率。"""
    def span(a, b):
        base, params = _entry_filters(dict(args, date_from=a, date_to=b))
        return rows('SELECT a.currency cur, COUNT(*) n, SUM(e.debit) d, SUM(e.credit) c '
                    + base + ' GROUP BY a.currency', params)

    def pack(rs):
        return {r['cur']: {'count': r['n'], 'in': money(r['d']),
                           'out': money(r['c']),
                           'net': money((r['d'] or 0) - (r['c'] or 0))} for r in rs}

    pa = span(args.get('a_from'), args.get('a_to'))
    pb = span(args.get('b_from'), args.get('b_to'))
    A, B = pack(pa), pack(pb)
    out = []
    for cur in sorted(set(A) | set(B)):
        a = A.get(cur, {'count': 0, 'in': 0, 'out': 0, 'net': 0})
        b = B.get(cur, {'count': 0, 'in': 0, 'out': 0, 'net': 0})
        out.append({
            'currency': cur,
            'period_a': a, 'period_b': b,
            'delta_in': money(a['in'] - b['in']),
            'delta_out': money(a['out'] - b['out']),
            'delta_net': money(a['net'] - b['net']),
            'pct_out': (round((a['out'] - b['out']) / b['out'] * 100, 1)
                        if b['out'] else None),
            'pct_in': (round((a['in'] - b['in']) / b['in'] * 100, 1)
                       if b['in'] else None),
        })
    return {'period_a': [args.get('a_from'), args.get('a_to')],
            'period_b': [args.get('b_from'), args.get('b_to')],
            'compare': out,
            'note': 'period_a 为对比期（如本月），period_b 为基准期（如上月）；'
                    'pct_* 是 period_a 相对 period_b 的变化百分比'}, []


def t_show_links(args):
    out = []
    for l in (args.get('links') or [])[:LINK_MODEL_MAX]:
        if not isinstance(l, dict):
            continue
        target = str(l.get('target') or '').strip()
        label = str(l.get('label') or target).strip()
        if not target:
            continue
        out.append({'label': label[:120], 'target': target})
    return {'ok': True, 'pushed': len(out)}, out


TOOLS = [
    {'type': 'function', 'function': {
        'name': 'list_companies',
        'description': '列出所有公司及其 id。仅在公司不明确时使用。',
        'parameters': {'type': 'object', 'properties': {}, 'required': []}}},
    {'type': 'function', 'function': {
        'name': 'list_accounts',
        'description': '列出账户（含 id、所属公司、币种、银行、期初与当前余额）。'
                       '查流水、查余额前先拿 account_id。',
        'parameters': {'type': 'object', 'properties': {
            'company_id': {'type': 'integer', 'description': '只列该公司的账户，可省'}},
            'required': []}}},
    {'type': 'function', 'function': {
        'name': 'query_entries',
        'description': '查询日记账流水。支持按公司/账户/日期区间/关键词/对方单位/'
                       '项目/标签/收支方向/金额下限/兑现状态过滤，自动排序并返回合计。'
                       '这是最常用的工具。注意 date_from/date_to 过滤的是**记账日期**'
                       '（银行流水日期），不是「业务所属月份」：11 月付的 10 月工资，'
                       'date 是 11 月某天、摘要里写「10月薪金」。用户说「10月薪资」这类'
                       '按业务期间的说法时，优先用 keyword 搜摘要，别硬套日期区间；'
                       '日期严格过滤。按单笔金额排名请用 sort_by=amount。',
        'parameters': {'type': 'object', 'properties': {
            'company_id': {'type': 'integer'},
            'account_id': {'type': 'integer'},
            'date_from': {'type': 'string',
                          'description': 'YYYY-MM-DD，按记账日期（流水日期）过滤'},
            'date_to': {'type': 'string',
                        'description': 'YYYY-MM-DD，按记账日期（流水日期）过滤'},
            'keyword': {'type': 'string',
                        'description': '摘要/票号/对方/项目/备注/小明细 模糊匹配。'
                                       '多个词用逗号分隔表示同时满足，'
                                       '如「10月,薪」'},
            'party': {'type': 'string', 'description': '对方单位模糊匹配'},
            'project': {'type': 'string', 'description': '项目模糊匹配'},
            'tag': {'type': 'string', 'description': '标签名模糊匹配'},
            'direction': {'type': 'string', 'enum': ['in', 'out'],
                          'description': 'in=只看收入，out=只看支出'},
            'min_amount': {'type': 'number', 'description': '只看金额≥此值的流水'},
            'status': {'type': 'string', 'enum': ['all', 'booked', 'pending'],
                       'description': 'booked=已入账，pending=未兑现/未到账'},
            'limit': {'type': 'integer', 'description': '返回条数，默认30，最大200'},
            'offset': {'type': 'integer', 'minimum': 0, 'description': '续查时传上次的 next_offset'},
            'sort_by': {'type': 'string', 'enum': ['date', 'amount'], 'description': '默认日期，最大几笔支出用 amount'},
            'currency': {'type':'string'},
            'order': {'type': 'string', 'enum': ['desc', 'asc'], 'description': '默认 desc（最新在前）'}},
            'required': []}}},
    {'type': 'function', 'function': {
        'name': 'account_balance',
        'description': '查单个账户在某个日期的余额（账面余额 + 剔除未兑现/未到账后的实际余额）。',
        'parameters': {'type': 'object', 'properties': {
            'account_id': {'type': 'integer'},
            'as_of': {'type': 'string', 'description': 'YYYY-MM-DD，省略=今天'}},
            'required': ['account_id']}}},
    {'type': 'function', 'function': {
        'name': 'company_summary',
        'description': '按公司汇总：各币种/银行现金的余额，以及期间内的收支合计与笔数。'
                       '适合「这个月收支多少」「各公司现在有多少钱」这类问题。',
        'parameters': {'type': 'object', 'properties': {
            'company_id': {'type': 'integer', 'description': '省略使用当前公司，跨公司用 scope=all'},
            'status': {'type': 'string', 'enum': ['all','booked','pending'], 'description':'仅筛选收支'},
            'date_from': {'type': 'string', 'description': 'YYYY-MM-DD'},
            'date_to': {'type': 'string', 'description': 'YYYY-MM-DD'}},
            'required': []}}},
    {'type': 'function', 'function': {
        'name': 'list_deposits',
        'description': '查定期存款：本金、利率、起止日、到期天数、估算利息、是否已到期。',
        'parameters': {'type': 'object', 'properties': {
            'company_id': {'type': 'integer'}}, 'required': []}}},
    {'type': 'function', 'function': {
        'name': 'list_tags',
        'description': '列出全部标签及每个标签下的流水笔数（未收收据、未签字等跟进事项）。',
        'parameters': {'type': 'object', 'properties': {}, 'required': []}}},
    {'type': 'function', 'function': {
        'name': 'list_cash_counts',
        'description': '查库存现金盘点单记录。',
        'parameters': {'type': 'object', 'properties': {
            'company_id': {'type': 'integer'}}, 'required': []}}},
    {'type': 'function', 'function': {
        'name': 'data_overview',
        'description': '数据总览：有哪些公司（含 id）、账户总数、币种、流水笔数与日期区间、'
                       '标签数、定期笔数。想知道「库里有什么 / 有几家公司 / 数据到什么时候」'
                       '时第一个调它，能替掉 list_companies + list_accounts 两步。',
        'parameters': {'type': 'object', 'properties': {}, 'required': []}}},
    {'type': 'function', 'function': {
        'name': 'aggregate_entries',
        'description': '按维度聚合流水，一次算完趋势/排名/占比，不必取明细回来自己加。'
                       '适合：「每月收支趋势」「哪个对方单位支出最多」「各项目占比」'
                       '「哪些账户流水最多」。按币种分别排名。单笔排名用 query_entries。',
        'parameters': {'type': 'object', 'properties': {
            'group_by': {'type': 'string',
                         'enum': ['month', 'day', 'party', 'project',
                                  'account', 'company', 'currency'],
                         'description': 'month=按月，party=按对方单位，project=按项目，'
                                        'account=按账户，company=按公司，currency=按币种'},
            'company_id': {'type': 'integer'},
            'account_id': {'type': 'integer'},
            'currency': {'type': 'string'},
            'date_from': {'type': 'string', 'description': 'YYYY-MM-DD'},
            'date_to': {'type': 'string', 'description': 'YYYY-MM-DD'},
            'keyword': {'type': 'string'},
            'direction': {'type': 'string', 'enum': ['in', 'out'],
                          'description': 'out=只看支出排名，in=只看收入排名'},
            'status': {'type': 'string', 'enum': ['all', 'booked', 'pending']},
            'limit': {'type': 'integer', 'description': '每个币种前 N 组，默认 20，最大 60'},
            'sort_by': {'type':'string', 'enum':['in','out','net','count','key'],
                        'description':'支出排名选 out，收入选 in，笔数选 count，时间趋势选 key 和 asc'},
            'order': {'type': 'string', 'enum': ['desc', 'asc'],
                      'description': '默认降序，指定 direction 时默认按该方向金额排名'}},
            'required': ['group_by']}}},
    {'type': 'function', 'function': {
        'name': 'compare_periods',
        'description': '两期对比：本期(a_*) 与基准期(b_*) 的收入/支出/净额差异及变动百分比，'
                       '按币种分列。适合「这个月比上个月花得多了多少」「同比怎么样」。',
        'parameters': {'type': 'object', 'properties': {
            'a_from': {'type': 'string', 'description': '本期起 YYYY-MM-DD'},
            'a_to': {'type': 'string', 'description': '本期止 YYYY-MM-DD'},
            'b_from': {'type': 'string', 'description': '基准期起 YYYY-MM-DD'},
            'b_to': {'type': 'string', 'description': '基准期止 YYYY-MM-DD'},
            'account_id': {'type': 'integer'},
            'currency': {'type':'string'},
            'status': {'type':'string','enum':['all','booked','pending']},
            'company_id': {'type': 'integer'}},
            'required': ['a_from', 'a_to', 'b_from', 'b_to']}}},
    {'type': 'function', 'function': {
        'name': 'show_links',
        'description': '把链接作为独立按钮推给用户。仅在用户明确要「给我链接清单 / 列个链接」时使用；'
                       '正常情况下应把链接写在回答文字里（[文字](#entry:流水id:账户id)），不必调用本工具。'
                       'target 格式：journal:账户id、entry:流水id:账户id、'
                       'dashboard:公司id、deposits:公司id、cash:公司id、url:https://...；'
                       'query_entries 返回的每一行带 link 字段，可直接粘到 target。',
        'parameters': {'type': 'object', 'properties': {
            'links': {'type': 'array', 'items': {
                'type': 'object',
                'properties': {'label': {'type': 'string'},
                               'target': {'type': 'string'}},
                'required': ['label', 'target']}}},
            'required': ['links']}}},
]

for _tool in TOOLS:
    _fn = _tool['function']
    if _fn['name'] in ('list_accounts','company_summary','list_deposits','list_cash_counts',
                       'query_entries','aggregate_entries','compare_periods'):
        _fn['parameters']['properties']['scope'] = {
            'type': 'string', 'enum': ['page','company','all'],
            'description': '默认当前页面。company 查全公司，all 跨公司，不传账号或公司编号。'}


TOOL_IMPL = {
    'list_companies': t_list_companies,
    'list_accounts': t_list_accounts,
    'query_entries': t_query_entries,
    'account_balance': t_account_balance,
    'company_summary': t_company_summary,
    'list_deposits': t_list_deposits,
    'list_tags': t_list_tags,
    'list_cash_counts': t_list_cash_counts,
    'data_overview': t_data_overview,
    'aggregate_entries': t_aggregate_entries,
    'compare_periods': t_compare_periods,
    'show_links': t_show_links,
}

TOOL_LABEL = {
    'list_companies': '读取公司列表', 'list_accounts': '读取账户列表',
    'query_entries': '检索流水', 'account_balance': '计算账户余额',
    'company_summary': '汇总公司收支', 'list_deposits': '读取定期存款',
    'list_tags': '读取标签', 'list_cash_counts': '读取现金盘点',
    'data_overview': '读取数据总览', 'aggregate_entries': '聚合统计',
    'compare_periods': '两期对比', 'show_links': '推送链接',
}

# 写入工具（流水新增/修改/删除/导入/撤销）——单独一层，可按策略决定直写还是确认
try:
    from agent_write import WRITE_IMPL, WRITE_LABELS, WRITE_TOOLS
    TOOLS.extend(WRITE_TOOLS)
    TOOL_IMPL.update(WRITE_IMPL)
    TOOL_LABEL.update(WRITE_LABELS)
except Exception as _e:      # 写入层坏了不影响查账
    print('[agent] 写入工具未加载:', _e)

# 管理工具（公司/账户/标签/定期/汇率/盘点/备份）——系统维护面
try:
    from agent_admin import (IMPL as ADMIN_IMPL, LABELS as ADMIN_LABELS,
                             TOOLS as ADMIN_TOOLS)
    TOOLS.extend(ADMIN_TOOLS)
    TOOL_IMPL.update(ADMIN_IMPL)
    TOOL_LABEL.update(ADMIN_LABELS)
except Exception as _e:
    print('[agent] 管理工具未加载:', _e)

# 页面能点、AI 原来够不着的出口：Excel 导出 + 待跟进清单
try:
    from agent_extra import IMPL as EXTRA_IMPL, LABELS as EXTRA_LABELS, TOOLS as EXTRA_TOOLS
    TOOLS.extend(EXTRA_TOOLS)
    TOOL_IMPL.update(EXTRA_IMPL)
    TOOL_LABEL.update(EXTRA_LABELS)
except Exception as _e:
    print('[agent] 导出/待跟进工具未加载:', _e)

# 技能：把一串固定动作存下来，以后一句话重跑（只能编排工具，不能写代码）
try:
    from agent_skill import IMPL as SKILL_IMPL, LABELS as SKILL_LABELS, TOOLS as SKILL_TOOLS
    TOOLS.extend(SKILL_TOOLS)
    TOOL_IMPL.update(SKILL_IMPL)
    TOOL_LABEL.update(SKILL_LABELS)
except Exception as _e:
    print('[agent] 技能工具未加载:', _e)

# 说明型技能的脚本执行器：只跑 skills/<id>/scripts/ 里已有的文件，AI 造不出脚本
try:
    from agent_script import (IMPL as SCRIPT_IMPL, LABELS as SCRIPT_LABELS,
                              TOOLS as SCRIPT_TOOLS)
    TOOLS.extend(SCRIPT_TOOLS)
    TOOL_IMPL.update(SCRIPT_IMPL)
    TOOL_LABEL.update(SCRIPT_LABELS)
except Exception as _e:
    print('[agent] 脚本执行工具未加载:', _e)

# 票据打印：查模板 / 填票据 / 微调坐标（导出 PDF 不做，打印必须人点）
try:
    from agent_print import (IMPL as PRINT_IMPL, LABELS as PRINT_LABELS,
                             TOOLS as PRINT_TOOLS)
    TOOLS.extend(PRINT_TOOLS)
    TOOL_IMPL.update(PRINT_IMPL)
    TOOL_LABEL.update(PRINT_LABELS)
except Exception as _e:
    print('[agent] 票据打印工具未加载:', _e)

# 习惯记忆：长期有效的偏好（不改账本，所以不算写工具，只读轮次也挂着）
try:
    from agent_memory import (IMPL as HABIT_IMPL, LABELS as HABIT_LABELS,
                              TOOLS as HABIT_TOOLS)
    TOOLS.extend(HABIT_TOOLS)
    TOOL_IMPL.update(HABIT_IMPL)
    TOOL_LABEL.update(HABIT_LABELS)
except Exception as _e:
    print('[agent] 习惯记忆工具未加载:', _e)

# 这些工具会改账本或系统结构：查询轮次不给它们，写成功才标脏
# propose_merge_entries 之前漏在这里，导致合并后不触发 sess_mark_dirty、
# 纯查询轮次也会把它挂上来。合并是写操作，必须归位。
WRITE_NAMES = {'propose_entry', 'propose_update_entry', 'propose_update_entries',
               'propose_delete_entries', 'propose_merge_entries',
               'import_file', 'propose_import',
               'undo_write', 'manage_company', 'manage_account', 'manage_tag',
               'manage_deposit', 'set_exchange_rates', 'manage_cash_count',
               'delete_attachment', 'backup_now',
               # 跑脚本 = 这台机器上真的起进程，只读模式一定不能下发
               'run_script', 'check_script',
               # 技能：run_skill 会把步骤里的写工具一起跑掉，建/删技能落盘也算写
               'run_skill', 'create_skill', 'delete_skill',
               # 票据打印：填单、删单、挪坐标都算写
               'create_print_record', 'update_print_record', 'delete_print_record',
               'update_print_field', 'create_print_template', 'delete_print_template'}


# ---------------------------------------------------------------- LLM 调用
def _endpoint(base_url):
    u = (base_url or '').strip().rstrip('/')
    if not u:
        raise ValueError('未配置 API 地址（Base URL）')
    if u.endswith('/chat/completions'):
        return u
    return u + '/chat/completions'


def open_model(req, timeout):
    """只重试尚未收到响应的模型连接，不重跑工具或已开始的输出。"""
    import ssl
    import time
    for attempt in range(3):
        try:
            return urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.HTTPError:
            raise
        except OSError as exc:
            reason = getattr(exc, 'reason', exc) if isinstance(exc, urllib.error.URLError) else exc
            transient = (isinstance(reason, (ssl.SSLEOFError, ConnectionResetError,
                                             ConnectionAbortedError, TimeoutError))
                         or getattr(reason, 'winerror', None) == 10060
                         or 'UNEXPECTED_EOF_WHILE_READING' in str(reason))
            if not transient:
                raise
            if attempt == 2:
                raise RuntimeError('模型连接中断或超时，已重试 2 次。请检查网络后再试。') from exc
            time.sleep(0.5 * (attempt + 1))


def settlement_question(text):
    """状态和换汇容易混淆，先澄清，明确指定摘要或换汇币种的请求照常处理。"""
    if (re.search(r'(改成|改为|变成|标为|设为|转为)\s*[「“"]?兑换(?!为|成|人民币|港币|美元|澳门币)', text)
            and re.search(r'工资|薪金|薪酬|支票|流水|状态|日期|未兑现', text)
            and not re.search(r'摘要|备注|项目|对方|标签|汇率|换汇|兑换外币', text)):
        return ('你说的“兑换”是指把流水标为“已兑现（已入账）”吗？'
                '本次没有改账。若要调整状态和日期，请把原指令中的“兑换”改为“已兑现”再发送，原摘要会保留。')
    return ''


def llm_chat(cfg, messages, tools=None):
    payload = {
        'model': cfg['model'],
        'messages': messages,
        'temperature': float(cfg.get('temperature') or 0),
        'stream': False,
    }
    if tools:
        payload['tools'] = tools
        payload['tool_choice'] = 'auto'
    headers = {'Content-Type': 'application/json'}
    key = (cfg.get('api_key') or '').strip()
    if key:
        headers['Authorization'] = 'Bearer ' + key
    body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
    req = urllib.request.Request(_endpoint(cfg.get('base_url')),
                                 data=body, headers=headers, method='POST')
    timeout = max(10, int(cfg.get('timeout') or 90))
    try:
        with open_model(req, timeout) as resp:
            raw = resp.read().decode('utf-8', 'replace')
    except urllib.error.HTTPError as e:
        detail = ''
        try:
            detail = e.read().decode('utf-8', 'replace')[:600]
        except Exception:
            pass
        msg = f'接口返回 HTTP {e.code}'
        try:
            j = json.loads(detail)
            em = (j.get('error') or {}).get('message')
            if em:
                msg += f'：{em}'
        except ValueError:
            if detail:
                msg += f'：{detail}'
        if e.code in (401, 403):
            msg += '（API Key 可能无效或无权限）'
        elif e.code == 404:
            msg += '（Base URL 或模型名可能不对，注意有的服务要带 /v1）'
        elif e.code == 429:
            msg += '（限流或余额不足）'
        raise RuntimeError(msg)
    except urllib.error.URLError as e:
        raise RuntimeError(f'连不上模型服务：{e.reason}。检查 Base URL、网络/代理，'
                           f'本地 Ollama 需先启动。')
    except TimeoutError:
        raise RuntimeError(f'模型响应超时（>{timeout}s），可换更快的模型或调大超时。')
    try:
        data = json.loads(raw)
    except ValueError:
        raise RuntimeError('接口返回的不是 JSON，可能 Base URL 指向了网页而不是 API。')
    if isinstance(data, dict) and data.get('error'):
        raise RuntimeError(str(data['error'].get('message') or data['error']))
    return data


def _msg_of(data):
    choices = data.get('choices') or []
    if not choices:
        raise RuntimeError('模型没有返回任何内容（choices 为空）')
    return choices[0].get('message') or {}


# ---------------------------------------------------------------- Agent 循环
def run_agent(cfg, history, user_text, sid='', company_id=None, page=None):
    """兼容非流式调用，和网页共用范围、权限、去重及工具回执。"""
    import uuid
    from agent_core import run_agent_stream

    arguments = []
    def complete(cfg, messages, tools):
        data = llm_chat(cfg, messages, tools)
        msg = _msg_of(data)
        if data['choices'][0].get('finish_reason') in ('length', 'content_filter'):
            raise RuntimeError('模型输出未完成，未执行本轮工具请求。')
        yield 'usage', data.get('usage') or {}
        if msg.get('content'):
            yield 'text', msg['content']
        for i, call in enumerate(msg.get('tool_calls') or []):
            fn = dict(call.get('function') or {})
            raw = fn.get('arguments') or '{}'
            if not isinstance(raw, str):
                raw = json.dumps(raw, ensure_ascii=False)
            fn['arguments'] = raw
            try:
                arguments.append(json.loads(raw))
            except ValueError:
                arguments.append({})
            yield 'tool', dict(call, index=i, function=fn)

    out = {'links': [], 'steps': [], 'usage': {}, 'pushed': False}
    reply = ''
    for ev in run_agent_stream(cfg, sid or uuid.uuid4().hex, history, user_text,
                               company_id=company_id, page=page, model_call=complete):
        kind = ev['t']
        if kind == 'text':
            reply += ev['d']
        elif kind == 'flush_think':
            reply = ''
        elif kind == 'plan' and not out.get('plan'):
            out['plan'] = ev['steps']
            if arguments:
                arguments.pop(0)  # 首轮单独提交的计划没有对应的业务工具回执
        elif kind == 'links':
            out['links'], out['pushed'] = ev['links'], ev['pushed']
        elif kind == 'tool' and ev['state'] == 'end':
            out['steps'].append({'tool': ev['name'], 'args': arguments[len(out['steps'])],
                                 'ms': ev['ms'], 'summary': ev['summary']})
        elif kind == 'evidence':
            out.setdefault('evidence', []).append(ev['card'])
        elif kind == 'proposal':
            out.setdefault('proposals', []).append(ev['proposal'])
        elif kind == 'receipt':
            out.setdefault('receipts', []).append(ev['card'])
        elif kind == 'undone':
            out.setdefault('undone', []).append(ev['wid'])
        elif kind == 'done':
            out['usage'] = ev['usage']
        elif kind == 'error':
            if not (out.get('receipts') or out.get('proposals') or out.get('undone')):
                raise RuntimeError(ev['msg'])
            out['error'] = ev['msg']
    out.update(reply=reply, inline=bool(re.search(r'\]\(#[A-Za-z]+:', reply)))
    return out


# ---------------------------------------------------------------- 路由
bp = Blueprint('agent', __name__)


def _cfg_out(cfg):
    """对外返回的配置：密钥脱敏 + 读图能力的实际结论。"""
    from agent_core import vision_capable      # 延迟导入，避免循环依赖
    safe = dict(cfg)
    safe['api_key'] = mask_key(cfg.get('api_key') or '')
    safe['has_key'] = bool((cfg.get('api_key') or '').strip())
    safe['vision'] = vision_capable(cfg)
    safe['vision_guess'] = vision_capable({'model': cfg.get('model')})
    return safe


@bp.get('/api/agent/config')
def get_agent_config():
    cfg = load_config()
    return jsonify({'config': _cfg_out(cfg), 'presets': PRESETS})


@bp.post('/api/agent/config')
def set_agent_config():
    data = request.get_json(force=True) or {}
    cfg = load_config()
    for k in ('provider', 'base_url', 'model'):
        if k in data:
            cfg[k] = str(data.get(k) or '').strip()
    if 'api_key' in data:
        k = str(data.get('api_key') or '')
        # 前端回传掩码值＝不修改
        if '****' not in k:
            cfg['api_key'] = k.strip()
    if 'vision' in data and data['vision'] is not None:
        cfg['vision'] = bool(data['vision'])
    for k, lo, hi in (('temperature', 0, 2), ('max_rounds', 1, 12),
                      ('timeout', 10, 300)):
        if k in data:
            try:
                cfg[k] = max(lo, min(hi, float(data[k])))
            except (TypeError, ValueError):
                pass
    if not cfg.get('base_url'):
        return jsonify({'error': 'Base URL 不能为空'}), 400
    if not cfg.get('model'):
        return jsonify({'error': '模型名不能为空'}), 400
    save_config(cfg)
    return jsonify({'ok': True, 'config': _cfg_out(cfg)})


@bp.get('/api/agent/habits')
def get_agent_habits():
    """设置页「Agent 记忆」：列出已记住的长期偏好。"""
    from agent_memory import CATS, list_items
    items = [{**x, 'cat_label': CATS.get(x.get('cat'), x.get('cat'))}
             for x in list_items()]
    return jsonify({'items': items, 'cats': CATS})


@bp.delete('/api/agent/habits/<hid>')
def del_agent_habit(hid):
    from agent_memory import forget
    n = forget(hid)
    if not n:
        return jsonify({'error': f'没有 id={hid} 的习惯'}), 404
    return jsonify({'ok': True, 'removed': n})


@bp.post('/api/agent/vision-test')
def test_vision():
    """真打一次带图片的请求，判断模型到底能不能读图（不靠模型名猜）。"""
    import base64
    import io

    cfg = load_config()
    data = request.get_json(silent=True) or {}
    for k in ('base_url', 'model'):
        if data.get(k):
            cfg[k] = str(data[k]).strip()
    k = str(data.get('api_key') or '')
    if k and '****' not in k:
        cfg['api_key'] = k.strip()
    cfg['timeout'] = 40

    from agent_core import llm_stream
    try:                                       # 造一张写着已知金额的图
        from PIL import Image, ImageDraw
        im = Image.new('RGB', (460, 130), 'white')
        d = ImageDraw.Draw(im)
        d.rectangle([14, 14, 446, 116], outline='black', width=2)
        d.text((34, 30), 'VISION TEST', fill='black')
        d.text((34, 68), 'AMOUNT MOP 8,642.35', fill='black')
        buf = io.BytesIO()
        im.save(buf, 'PNG')
        b64 = base64.b64encode(buf.getvalue()).decode()
    except Exception:
        b64 = ('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8'
               'z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==')
    content = [
        {'type': 'text', 'text': '图里的 AMOUNT 是多少？只回数字，不要解释。'},
        {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,' + b64}},
    ]
    text, err = '', ''
    try:
        for kind, val in llm_stream(cfg, [{'role': 'user', 'content': content}], None):
            if kind == 'text':
                text += val or ''
    except Exception as exc:
        err = f'{type(exc).__name__}: {exc}'
    low = (text or '').lower()
    ok = bool(err == '' and ('8642' in low.replace(',', '').replace(' ', '')))
    if ok:                                     # 实测通过就直接写进配置
        clean = load_config()
        clean['vision'] = True
        save_config(clean)
    return jsonify({'ok': ok, 'reply': (text or '').strip()[:200],
                    'error': err[:300],
                    'model': cfg.get('model')})


@bp.post('/api/agent/test')
def test_agent():
    cfg = load_config()
    data = request.get_json(silent=True) or {}
    # 允许用未保存的表单值直接测试
    for k in ('base_url', 'model'):
        if data.get(k):
            cfg[k] = str(data[k]).strip()
    k = str(data.get('api_key') or '')
    if k and '****' not in k:
        cfg['api_key'] = k.strip()
    cfg['timeout'] = 25
    try:
        data = llm_chat(cfg, [
            {'role': 'user', 'content': '只回复两个字：可用'}], None)
        msg = _msg_of(data)
        text = (msg.get('content') or '').strip()[:40]
        return jsonify({'ok': True, 'model': cfg['model'], 'reply': text})
    except Exception as exc:
        return jsonify({'ok': False, 'error': str(exc)}), 200


# ---------------------------------------------------------------- 单据识别（新增流水用）
ENTRY_PARSE_PROMPT = """你是记账助手。用户上传了一张业务单据（发票 / 收据 / 付款回单 / 银行水单 / 报销单），
请把它整理成一笔银行日记账流水。

当前账户：{acc}
今天日期：{today}

只输出一个 JSON 对象，不要解释、不要 markdown 代码块：
{{"date":"YYYY-MM-DD","description":"摘要","party":"对方单位","check_no":"单据号","debit":0,"credit":0,"note":"备注"}}

规则：
1. date 用单据上的业务日期，看不出来就用今天；必须是 YYYY-MM-DD。
2. description 是这笔钱干什么，12 字以内，动词开头，例如「付XX公司货款」「收XX服务费」。
3. party 填对方单位全称，看不出来留空字符串。
4. check_no 填发票号 / 回单号 / 支票号，没有就留空。
5. 判断方向：钱从当前账户付出去 → credit 填金额、debit 填 0；钱收进当前账户 → debit 填金额、credit 填 0。
   两者只能有一个大于 0。金额只写数字，不带币种、千分位和多余符号。
6. note 写补充信息（如「含税」「月结」），没有就留空。
7. 单据看不清或不是财务单据时，字段全部留空，note 写「无法识别」。
"""


def _json_of(text):
    """从模型输出里抠出第一个 JSON 对象（容忍 ```json 包裹与前后废话）"""
    s = str(text or '').strip()
    s = re.sub(r'^```[a-zA-Z]*\s*', '', s)
    s = re.sub(r'```\s*$', '', s)
    m = re.search(r'\{[\s\S]*\}', s)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except ValueError:
        return None


@bp.post('/api/agent/parse-entry')
def parse_entry():
    """新增流水：上传单据 → 模型识别出流水字段。

    只负责「把单子读成表单」，不写库——写不写、怎么改，用户自己点保存决定。
    """
    fs = request.files.get('file')
    if not fs or not fs.filename:
        return jsonify({'ok': False, 'error': '没有收到文件'}), 400
    cfg = load_config()
    base = cfg.get('base_url') or ''
    if not base or not cfg.get('model'):
        return jsonify({'ok': False, 'error':
                        '还没配置 AI 模型，请到「设置 → AI 模型」填 Base URL 和模型名'}), 200
    if not (cfg.get('api_key') or '').strip() and 'localhost' not in base and '127.0.0.1' not in base:
        return jsonify({'ok': False, 'error': '还没填 API Key，请到「设置 → AI 模型」填写'}), 200
    try:
        aid = int(request.form.get('account_id') or 0)
    except (TypeError, ValueError):
        aid = 0
    acc = None
    if aid:
        acc = one('SELECT a.name, a.currency, c.name AS company_name FROM accounts a '
                  'JOIN companies c ON c.id = a.company_id WHERE a.id = ?', (aid,))
    acc_label = (f"{acc['company_name']} · {acc['name']}（{acc['currency']}）"
                 if acc else '（未指定，按单据自身判断）')

    try:
        from agent_files import save_upload, load_att
        meta = save_upload(fs)
    except Exception as exc:
        return jsonify({'ok': False, 'error': f'{type(exc).__name__}: {exc}'}), 200

    from agent_core import build_user_content, vision_capable
    if meta.get('kind') == 'image' and not vision_capable(cfg):
        return jsonify({'ok': False, 'fid': meta.get('fid'), 'error':
                        f"当前模型（{cfg.get('model')}）读不了图片。到「设置 → AI 模型」勾选"
                        f"「模型支持读图」，或换 qwen-vl-max / gpt-4o / glm-4v 这类视觉模型；"
                        f"也可以直接把 PDF 传上来。"}), 200

    att = load_att(meta['fid']) or meta
    prompt = ENTRY_PARSE_PROMPT.format(acc=acc_label, today=date.today().isoformat())
    content = build_user_content(prompt, [att], cfg)
    cfg['timeout'] = max(45, int(cfg.get('timeout') or 90))
    try:
        resp = llm_chat(cfg, [{'role': 'user', 'content': content}], None)
        text = (_msg_of(resp).get('content') or '').strip()
    except Exception as exc:
        return jsonify({'ok': False, 'fid': meta.get('fid'), 'error': str(exc)}), 200

    obj = _json_of(text) or {}

    def _s(k, n):
        return str(obj.get(k) or '').strip()[:n]

    def _n(k):
        try:
            return round(float(str(obj.get(k) or 0).replace(',', '').replace('，', '')), 2)
        except (TypeError, ValueError):
            return 0.0

    day = _s('date', 10)
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', day):
        day = date.today().isoformat()
    debit, credit = abs(_n('debit')), abs(_n('credit'))
    if debit > 0 and credit > 0:                 # 两个都给了：取金额大的那个方向
        if debit >= credit:
            credit = 0.0
        else:
            debit = 0.0
    fields = {'date': day, 'description': _s('description', 40), 'party': _s('party', 60),
              'check_no': _s('check_no', 40), 'debit': debit, 'credit': credit,
              'note': _s('note', 60)}
    return jsonify({'ok': True, 'fid': meta.get('fid'), 'name': meta.get('name'),
                    'kind': meta.get('kind'), 'url': meta.get('url'),
                    'fields': fields, 'raw': text[:600]})


# ---------------------------------------------------------------- 单据识别（批量 + 备注）
ENTRY_PARSE_BATCH_PROMPT = """你是记账助手。用户上传了业务单据（发票 / 收据 / 付款回单 / 银行水单 / 报销单 /
对账单 / 流水明细表），请把它整理成银行日记账流水。

当前账户：{acc}
今天日期：{today}
用户补充说明：{note}

只输出一个 JSON 对象，不要解释、不要 markdown 代码块：
{{"entries":[{{"date":"YYYY-MM-DD","description":"摘要","party":"对方单位","check_no":"单据号","debit":0,"credit":0,"note":"备注"}}]}}

规则：
1. 一张单据一般只对应一笔；但如果单据本身是多行明细（对账单、流水表、费用清单），
   每一行金额输出一笔，最多 30 笔。宁可少拆，也不要把合计行、小计行当成一笔。
2. date 用单据上的业务日期，看不出来就用今天；必须 YYYY-MM-DD。
3. description 是这笔钱干什么，20 字以内，动词开头，例如「付XX公司货款」「收XX服务费」。
4. party 填对方单位全称，看不出来留空字符串。
5. check_no 填发票号 / 回单号 / 支票号，没有就留空。
6. 方向：钱从当前账户付出去 → credit 填金额、debit 填 0；钱收进来 → debit 填金额、credit 填 0。
   两者只能有一个大于 0。金额只写数字，不带币种、千分位和多余符号。
7. note 写补充信息（如「含税」「月结」），没有就留空。
8. 用户的补充说明是权威信息：和单据冲突时以说明为准（例如说明里写「这笔是付给XX的租金」，
   就按这个写 party 和 description）。
9. 说明里提到的笔数、币种、付款账户、怎么分摊，都要照做；说明要求「只记一笔」时不要拆。
10. 单据看不清或不是财务单据时，entries 输出空数组，不要编数字。
"""


@bp.post('/api/agent/parse-entries')
def parse_entries():
    """新增流水：一次上传多张单据（可带一句人话备注）→ 识别成多笔待确认流水。

    只读不写：返回的是「候选流水」，人确认/改完才进库（走 /api/entries/batch）。
    多个文件并行识别，单张失败不影响其它张。
    """
    files = [f for f in request.files.getlist('file') if f and f.filename]
    if not files:
        return jsonify({'ok': False, 'error': '没有收到文件'}), 400
    if len(files) > 8:
        return jsonify({'ok': False, 'error': '一次最多 8 个文件，多了先分批'}), 200
    cfg = load_config()
    base = cfg.get('base_url') or ''
    if not base or not cfg.get('model'):
        return jsonify({'ok': False, 'error':
                        '还没配置 AI 模型，请到「设置 → AI 模型」填 Base URL 和模型名'}), 200
    if not (cfg.get('api_key') or '').strip() and 'localhost' not in base and '127.0.0.1' not in base:
        return jsonify({'ok': False, 'error': '还没填 API Key，请到「设置 → AI 模型」填写'}), 200

    note = str(request.form.get('note') or '').strip()[:500]
    try:
        aid = int(request.form.get('account_id') or 0)
    except (TypeError, ValueError):
        aid = 0
    acc = None
    if aid:
        acc = one('SELECT a.name, a.currency, c.name AS company_name FROM accounts a '
                  'JOIN companies c ON c.id = a.company_id WHERE a.id = ?', (aid,))
    acc_label = (f"{acc['company_name']} · {acc['name']}（{acc['currency']}）"
                 if acc else '（未指定，按单据自身判断）')

    from agent_files import save_upload, load_att
    from agent_core import build_user_content, vision_capable

    prompt = ENTRY_PARSE_BATCH_PROMPT.format(
        acc=acc_label, today=date.today().isoformat(), note=note or '（无）')

    def _one_file(fs):
        """识别一个文件，返回 (items, err)。"""
        try:
            meta = save_upload(fs)
        except Exception as exc:
            return [], f'{type(exc).__name__}: {exc}'
        if meta.get('kind') == 'image' and not vision_capable(cfg):
            return [], (f"{meta.get('name')}：当前模型（{cfg.get('model')}）读不了图片，"
                        f"请换成视觉模型或改传 PDF")
        att = load_att(meta['fid']) or meta
        content = build_user_content(prompt, [att], cfg)
        c = dict(cfg)
        c['timeout'] = max(45, int(cfg.get('timeout') or 90))
        try:
            resp = llm_chat(c, [{'role': 'user', 'content': content}], None)
            text = (_msg_of(resp).get('content') or '').strip()
        except Exception as exc:
            return [], f"{meta.get('name')}：{exc}"

        obj = _json_of(text) or {}
        rows = obj.get('entries')
        if not isinstance(rows, list):
            rows = [obj] if (obj.get('date') or obj.get('description')
                             or obj.get('debit') or obj.get('credit')) else []
        out = []
        for r in rows[:30]:
            if not isinstance(r, dict):
                continue

            def _s(k, n):
                return str(r.get(k) or '').strip()[:n]

            def _n(k):
                try:
                    return round(float(str(r.get(k) or 0).replace(',', '').replace('，', '')), 2)
                except (TypeError, ValueError):
                    return 0.0

            day = _s('date', 10)
            if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', day):
                day = date.today().isoformat()
            debit, credit = abs(_n('debit')), abs(_n('credit'))
            if debit > 0 and credit > 0:
                if debit >= credit:
                    credit = 0.0
                else:
                    debit = 0.0
            if not (debit or credit) and not _s('description', 40):
                continue                       # 空行/合计行丢了就丢了
            out.append({
                'date': day, 'description': _s('description', 60),
                'party': _s('party', 60), 'check_no': _s('check_no', 40),
                'debit': debit, 'credit': credit, 'note': _s('note', 80),
                'src': meta.get('name') or fs.filename,
                'fid': meta.get('fid'), 'url': meta.get('url'),
                'kind': meta.get('kind'),
            })
        return out, ''

    items, errors = [], []
    if len(files) == 1:
        got, err = _one_file(files[0])
        items += got
        if err:
            errors.append(err)
    else:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=min(3, len(files))) as ex:
            futs = [ex.submit(_one_file, f) for f in files]
            for fut in futs:
                got, err = fut.result()
                items += got
                if err:
                    errors.append(err)

    for i, it in enumerate(items, 1):
        it['idx'] = i
    return jsonify({'ok': bool(items), 'items': items, 'errors': errors,
                    'count': len(items), 'note': note,
                    'error': ('' if items else (errors[0] if errors else
                              '没认出有效内容，换张更清晰的单据，或在备注里说一句这是什么'))})


@bp.post('/api/agent/chat')
def agent_chat():
    data = request.get_json(force=True) or {}
    text = str(data.get('message') or '').strip()
    if not text:
        return jsonify({'error': '请输入问题'}), 400
    cfg = load_config()
    if not cfg.get('base_url') or not cfg.get('model'):
        return jsonify({'error': '还没配置模型，请到「设置 → AI 模型」填写 Base URL 和模型名'}), 400
    if not (cfg.get('api_key') or '').strip() and 'localhost' not in cfg['base_url'] \
            and '127.0.0.1' not in cfg['base_url']:
        return jsonify({'error': '还没填 API Key，请到「设置 → AI 模型」填写'}), 400
    try:
        out = run_agent(cfg, data.get('history') or [], text, str(data.get('sid') or '')[:64],
                        data.get('company_id'), data.get('page'))
    except RuntimeError as exc:
        return jsonify({'error': str(exc)}), 200
    except Exception as exc:
        return jsonify({'error': f'{type(exc).__name__}: {exc}'}), 200
    out['model'] = cfg.get('model')
    return jsonify(out)
