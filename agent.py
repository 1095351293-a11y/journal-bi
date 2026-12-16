# -*- coding: utf-8 -*-
"""AI Agent —— 自然语言查账

设计要点
--------
* 只依赖标准库（urllib），不新增第三方包，保持「拷贝文件夹就能跑」。
* 兼容一切 OpenAI 格式的 /chat/completions 接口（DeepSeek / OpenAI / 通义 /
  智谱 / Kimi / 硅基流动 / Ollama / 任意自建网关）。
* Agent 循环：模型 → 工具调用 → 回填结果 → 再问模型，直到给出最终回答。
* 工具全部只读（SQLite 以 mode=ro 打开），不会改动账本。
* 每个工具结果自动附带「链接」，前端渲染成可点击按钮；另提供 show_links
  让模型可以主动推送链接给用户。
"""
import json
import os
import re
import sqlite3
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
    con = sqlite3.connect(f'file:{DB_PATH}?mode=ro', uri=True, timeout=10)
    con.row_factory = sqlite3.Row
    return con


def rows(sql, params=()):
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
        bal = _acct_balance(a['id']) or {}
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


def t_query_entries(args):
    cond, p = [], []
    if args.get('account_id'):
        cond.append('e.account_id=?')
        p.append(int(args['account_id']))
    if args.get('company_id'):
        cond.append('a.company_id=?')
        p.append(int(args['company_id']))
    # 日期条件单独放：命中 0 笔时要能在「去掉日期」后重试一次
    cond_d, p_d = [], []
    if args.get('date_from'):
        cond_d.append('e.date>=?')
        p_d.append(str(args['date_from']))
    if args.get('date_to'):
        cond_d.append('e.date<=?')
        p_d.append(str(args['date_to']))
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
    if args.get('min_amount'):
        cond.append('(e.debit>=? OR e.credit>=?)')
        p += [float(args['min_amount'])] * 2
    status = str(args.get('status') or '').lower()
    if status in ('pending', 'uncleared', '未兑现', '未到账'):
        cond.append('e.pending=1')
    elif status in ('booked', 'cleared', '已入账', '已兑现'):
        cond.append('e.pending=0')
    # base_loose：不含日期条件的部分（自愈时复用）；base：完整条件
    where_loose = ('WHERE ' + ' AND '.join(cond)) if cond else ''
    base_loose = (f'FROM entries e JOIN accounts a ON a.id=e.account_id '
                  f'JOIN companies c ON c.id=a.company_id {where_loose}')
    cond_all, p_all = cond + cond_d, p + p_d
    where = ('WHERE ' + ' AND '.join(cond_all)) if cond_all else ''
    base = (f'FROM entries e JOIN accounts a ON a.id=e.account_id '
            f'JOIN companies c ON c.id=a.company_id {where}')
    agg = one(f'SELECT COUNT(*) n, SUM(e.debit) d, SUM(e.credit) c, '
              f'MIN(e.date) mn, MAX(e.date) mx {base}', p_all) or {}
    limit = int(args.get('limit') or 30)
    limit = max(1, min(limit, MAX_ROWS))
    order = 'ASC' if str(args.get('order') or '').lower() == 'asc' else 'DESC'
    rr = rows(f'SELECT e.*, a.name account_name, a.currency, '
              f'c.name company_name {base} '
              f'ORDER BY e.date {order}, e.id {order} LIMIT {limit}', p_all)

    # ---- 自愈：按记账日期一条都没命中时，别急着回「没有」，先把日期放开再试 ----
    # 真实场景：11 月付 10 月工资，摘要写「10月薪金」但 date 是 11-16，
    # 用户说「查10月薪资」→ 只按 date 过滤必然 0 笔。这里自动按关键词在
    # 全部日期里捞一遍，并把去掉日期后的结果直接返回，模型一次就能答对。
    hint, fallback = '', None
    if not rr and cond_d:
        scope = one(f'SELECT COUNT(*) n, MIN(e.date) mn, MAX(e.date) mx '
                    f'{base_loose}', p) or {}
        date_seg = f"{args.get('date_from') or '最早'}~{args.get('date_to') or '现在'}"
        if (terms or args.get('party') or args.get('project')):
            loose = one(f'SELECT COUNT(*) n, SUM(e.debit) d, SUM(e.credit) c, '
                        f'MIN(e.date) mn, MAX(e.date) mx {base_loose}', p) or {}
            if (loose.get('n') or 0) > 0:
                rr = rows(f'SELECT e.*, a.name account_name, a.currency, '
                          f'c.name company_name {base_loose} '
                          f'ORDER BY e.date {order}, e.id {order} LIMIT {limit}', p)
                agg = loose
                fallback = 'keyword_all_dates'
                hint = (f'按记账日期 {date_seg} 没有命中，但同样的筛选条件'
                        f'（去掉日期）在全部日期里有 {loose.get("n")} 笔，'
                        f'区间 {loose.get("mn")}~{loose.get("mx")}，已返回这些记录。'
                        f'记账日期是银行流水日期，摘要里的「10月」「9月工资」才是业务期间，'
                        f'两者常差一个月。请按业务期间说明口径；'
                        f'不要回答「没有记录」。')
        if not hint:
            hint = (f'按记账日期 {date_seg} 没有命中。'
                    f'当前筛选范围（同样去掉日期）共有 {scope.get("n") or 0} 笔，'
                    f'记账日期区间 {scope.get("mn")}~{scope.get("mx")}。'
                    f'若要按业务期间找，请改用 keyword（如「10月」「薪金」）且不要带日期条件。')

    links, out = [], []
    for r in rr:
        target = f"entry:{r['id']}:{r['account_id']}"
        row = {
            'entry_id': r['id'], 'date': r['date'],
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
        'total': agg.get('n') or 0,
        'sum_in': money(agg.get('d')),
        'sum_out': money(agg.get('c')),
        'net': money((agg.get('d') or 0) - (agg.get('c') or 0)),
        'date_min': agg.get('mn'), 'date_max': agg.get('mx'),
        'returned': len(out), 'entries': out,
    }
    if hint:
        res['hint'] = hint
    if fallback:
        res['date_filter_ignored'] = True
    return res, links


def t_account_balance(args):
    aid = args.get('account_id')
    if not aid:
        return {'error': '缺少 account_id，可先调用 list_accounts'}, []
    a = one('SELECT a.*, c.name company_name FROM accounts a '
            'JOIN companies c ON c.id=a.company_id WHERE a.id=?', (int(aid),))
    if not a:
        return {'error': f'账户 {aid} 不存在'}, []
    as_of = args.get('as_of') or None
    bal = _acct_balance(int(aid), as_of)
    return {
        'company': a['company_name'], 'account': a['name'],
        'currency': a['currency'], 'kind': a['kind'],
        'account_no': a['account_no'], 'as_of': as_of or date.today().isoformat(),
        **bal,
        'note': 'actual_balance 已剔除未兑现/未到账；balance 为账面余额',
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
            bal = _acct_balance(a['id'], dt) or {}
            cur = a['currency']
            k = f"{cur}｜{'银行' if a['kind'] == 'bank' else '现金'}"
            if k not in by_cur:
                by_cur[k] = {'currency': cur, 'kind': a['kind'],
                             'balance': 0.0, 'actual_balance': 0.0,
                             'accounts': 0}
            by_cur[k]['balance'] += bal.get('balance') or 0
            by_cur[k]['actual_balance'] += bal.get('actual_balance') or 0
            by_cur[k]['accounts'] += 1
        cond, p = ['a.company_id=?'], [c['id']]
        if df:
            cond.append('e.date>=?')
            p.append(df)
        if dt:
            cond.append('e.date<=?')
            p.append(dt)
        flow = rows(f'SELECT a.currency cur, SUM(e.debit) d, SUM(e.credit) c, '
                    f'COUNT(*) n FROM entries e JOIN accounts a ON a.id=e.account_id '
                    f'WHERE {" AND ".join(cond)} GROUP BY a.currency', p)
        out.append({
            'company_id': c['id'], 'company': c['name'],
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
    cond, p = [], []
    if args.get('company_id'):
        cond.append('d.company_id=?')
        p.append(int(args['company_id']))
    where = ('WHERE ' + ' AND '.join(cond)) if cond else ''
    rr = rows(f'SELECT d.*, c.name company_name FROM deposits d '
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
        interest = (d['principal'] * d['rate'] * days / 365) if days else 0
        out.append({
            'company': d['company_name'], 'bank': d['bank'],
            'order_no': d['order_no'], 'currency': d['currency'],
            'principal': money(d['principal']), 'rate': d['rate'],
            'start_date': d['start_date'], 'end_date': d['end_date'],
            'days': days, 'interest_est': money(interest),
            'days_to_maturity': left,
            'matured': (left is not None and left < 0),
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
    e = one('SELECT COUNT(*) n, MIN(date) mn, MAX(date) mx, '
            'SUM(debit) d, SUM(credit) c FROM entries') or {}
    curs = rows('SELECT currency, COUNT(*) n FROM accounts GROUP BY currency')
    tags = one('SELECT COUNT(*) n FROM tags') or {}
    dep = one('SELECT COUNT(*) n, SUM(principal) p FROM deposits') or {}
    return {
        'companies': comps, 'company_count': len(comps),
        'account_count': sum(int(c['accs'] or 0) for c in comps),
        'currencies': curs,
        'entries': {'count': e.get('n') or 0, 'date_min': e.get('mn'),
                    'date_max': e.get('mx'), 'sum_in': money(e.get('d')),
                    'sum_out': money(e.get('c'))},
        'tag_count': tags.get('n') or 0,
        'deposit_count': dep.get('n') or 0,
        'deposit_principal': money(dep.get('p')),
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
    cond, p = [], []
    cond_d, p_d = [], []

    # 起始用 >=、结束用 <=（原来两个都写成 >=，带 date_to 时永远查不到数据）
    if args.get('date_from'):
        cond_d.append('e.date>=?')
        p_d.append(str(args['date_from']))
    if args.get('date_to'):
        cond_d.append('e.date<=?')
        p_d.append(str(args['date_to']))
    if args.get('company_id'):
        cond.append('a.company_id=?')
        p.append(int(args['company_id']))
    if args.get('account_id'):
        cond.append('e.account_id=?')
        p.append(int(args['account_id']))
    if args.get('currency'):
        cond.append('a.currency=?')
        p.append(str(args['currency']))
    terms = _kw_terms(args.get('keyword'))
    for t in terms:
        cond.append('(e.description LIKE ? OR e.party LIKE ? OR e.project LIKE ?'
                    ' OR e.note LIKE ? OR e.id IN (SELECT entry_id FROM entry_items'
                    ' WHERE description LIKE ? OR party LIKE ?))')
        p += [f'%{t}%'] * 6
    direction = str(args.get('direction') or '').lower()
    if direction in ('in', 'income', '收', '收入'):
        cond.append('e.debit>0')
    elif direction in ('out', 'expense', '支', '支出'):
        cond.append('e.credit>0')
    if str(args.get('status') or '').lower() in ('pending', 'uncleared', '未兑现'):
        cond.append('e.pending=1')
    cond_all, p_all = cond + cond_d, p + p_d
    where = ('WHERE ' + ' AND '.join(cond_all)) if cond_all else ''
    where_loose = ('WHERE ' + ' AND '.join(cond)) if cond else ''
    limit = max(1, min(int(args.get('limit') or 20), 60))
    sql_group = (f'SELECT {expr} k, COUNT(*) n, SUM(e.debit) d, SUM(e.credit) c '
                 f'FROM entries e JOIN accounts a ON a.id=e.account_id '
                 f'JOIN companies c ON c.id=a.company_id {{W}} '
                 f'GROUP BY k ORDER BY (SUM(e.debit)-SUM(e.credit)) '
                 f'{"DESC" if str(args.get("order") or "desc").lower()!="asc" else "ASC"} '
                 f'LIMIT {limit}')
    sql_tot = (f'SELECT SUM(e.debit) d, SUM(e.credit) c, COUNT(*) n FROM entries e '
               f'JOIN accounts a ON a.id=e.account_id '
               f'JOIN companies c ON c.id=a.company_id {{W}}')
    rr = rows(sql_group.format(W=where), p_all)
    tot = one(sql_tot.format(W=where), p_all) or {}
    hint = ''
    if (tot.get('n') or 0) == 0 and cond_d and (terms or args.get('currency')):
        # 同样的「10 月薪资记在 11 月」问题：放开日期再算一遍
        loose = one(sql_tot.format(W=where_loose), p) or {}
        if (loose.get('n') or 0) > 0:
            rr = rows(sql_group.format(W=where_loose), p)
            tot = loose
            hint = ('按记账日期没有命中，已放开日期条件（关键词命中优先）。'
                    '记账日期是银行流水日期，摘要里的月份才是业务期间，'
                    '回答时请说明这个口径。')
    base_in, base_out = float(tot.get('d') or 0), float(tot.get('c') or 0)
    out = []
    for r in rr:
        din, cout = float(r['d'] or 0), float(r['c'] or 0)
        out.append({
            'key': r['k'], 'count': r['n'],
            'in': money(din), 'out': money(cout), 'net': money(din - cout),
            # 占比按「该方向金额」算：支出的行就占总支出的比例
            'share_out': round(cout / base_out * 100, 2) if base_out else 0,
            'share_in': round(din / base_in * 100, 2) if base_in else 0,
        })
    res = {'group_by': gb, 'rows': out, 'returned': len(out),
           'total': {'count': tot.get('n') or 0, 'in': money(base_in),
                     'out': money(base_out), 'net': money(base_in - base_out)}}
    if hint:
        res['hint'] = hint
        res['date_filter_ignored'] = True
    return res, []


def t_compare_periods(args):
    """两期对比：本期 vs 上期，按币种拆开，直接给变动率。"""
    def span(a, b):
        cond, p = [], []
        if a:
            cond.append('e.date>=?')
            p.append(str(a))
        if b:
            cond.append('e.date<=?')
            p.append(str(b))
        if args.get('company_id'):
            cond.append('a.company_id=?')
            p.append(int(args['company_id']))
        w = ('WHERE ' + ' AND '.join(cond)) if cond else ''
        return rows(f'SELECT a.currency cur, COUNT(*) n, SUM(e.debit) d, SUM(e.credit) c '
                    f'FROM entries e JOIN accounts a ON a.id=e.account_id '
                    f'JOIN companies c ON c.id=a.company_id {w} '
                    f'GROUP BY a.currency', p)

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
        'description': '列出所有公司及其 id。查任何数据前先调用它确认公司。',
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
                       '若按日期查成 0 笔，工具会自动放开日期重查并在 hint 里说明。',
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
            'company_id': {'type': 'integer', 'description': '省略=全部公司'},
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
                       '「Top 10 大额支出」「哪些账户流水最多」。',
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
            'limit': {'type': 'integer', 'description': '返回前 N 组，默认 20，最大 60'},
            'order': {'type': 'string', 'enum': ['desc', 'asc'],
                      'description': '按净额排序方向，默认 desc（净流入多在前）'}},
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

SYSTEM_PROMPT = """你是「日记账 BI 系统」内置的查账助手，服务对象是企业的财务人员。

## 硬性规则
1. **所有数字必须来自工具查询结果，绝不凭印象编造**。用户问及任何金额、笔数、账户、余额、流水时，先调工具。
2. 不知道是哪个账户/公司时，先用 list_companies / list_accounts 确认 id，再查数据。
3. 口径：
   - 收入 = debit（借方），支出 = credit（贷方），net = 收入 − 支出；
   - 账面余额 = 期初 + 收入 − 支出；
   - pending=1 表示「未兑现 / 未到账」，**实际可用余额要剔除它**；回答时要区分这两个口径。
   - 不同币种不可直接相加，除非明确按汇率折算（折算需说明用的汇率）。
4. 工具返回 `total` 与 `returned` 不一致时，要说明「共 X 笔，此处列出最新的 Y 笔」。
5. 不要暴露 entry_id、account_id 这类内部 id 给用户；流水行里的 `link` 字段只用来写链接，别把原始值写进正文。
6. **链接必须长在文字上**：回答里点到具体某笔流水 / 某个账户 / 某家公司时，把那段业务描述本身写成链接：
   `[张权破痛油 9月水电费 13,601.16](#entry:2087:4)`
   - target 直接抄工具返回的 `link` 字段（流水）、`journal:账户id`（账户）、`dashboard:公司id`（公司），**原样复制，绝不自己编**。
   - 表格里也这么写：`| 10-29 | [张权破痛油 水电费](#entry:2087:4) | 13,601.16 |`。
   - 只给回答里真正提到的那几条（最多 5 条）；查询结果里没提到的记录不要加链接。
   - 链接文字写业务描述（日期 / 对方 / 金额），**不要**把 `#entry:...` 露在正文里。
   - 纯汇总问题（本月收支、各币种余额、有几家公司）不需要任何链接。
   - 用了这种写法就**不要**再调 show_links。

## 回答风格
- 中文，简洁。**第一句先给结论**（例如「8 月支出合计 1,284,300.00 MOP，比 7 月多 12%」）。
- 明细用 Markdown 表格（不超过 10 行，多了先汇总），数字右对齐、两位小数、带千分位和币种。
- 金额较大或异常时，主动点出风险（如某笔占当月支出 40%、有未兑现支票、定期即将到期）。
- 结尾可给一句可执行的建议，但不要长篇大论。

## 票据打印（支票 / 汇款单 / 请款单）
- 顺序固定：`list_print_templates` → `get_print_template`（拿准确字段名）→ `create_print_record`。
- 用户是就某笔支出开单时，传 `from_entry_id`，系统会把日期、收款人、金额、摘要自动带进去；
  返回里的 `need_input` 就是流水里没有、需要人补的字段，要如实列出来，别自己编。
- 金额大写 / 小写是**自动字段**，不要手工填，填了也会被覆盖。
- 开好后把链接写成文字：`[中银汇款单 10,000 审计费](#print:模板id:序号)`，
  target 原样抄工具返回的 `link`（去掉开头的 # 就是 `print:...` 形式）。
- **打印必须人来点**：浏览器不允许后台静默出纸。告诉用户「点链接打开后 Ctrl+P」，
  不要承诺「已经打印好了」。
- 调坐标（`update_print_field`）只用于 1–3mm 的微调。整体错位、换打印机导致的偏移，
  让用户在画布上直接拖 —— AI 只有数字，看不出文字是否压到印刷字上。

今天是 {today}。当前系统默认公司：{company}。
"""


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
def run_agent(cfg, history, user_text):
    """history: [{role, content}]（不含本次），返回 {reply, links, steps, usage}"""
    question = settlement_question(user_text)
    if question:
        return {'reply': question, 'links': [], 'steps': [], 'usage': {}}
    try:
        con = db()
        comp = con.execute('SELECT name FROM companies ORDER BY sort, id LIMIT 1'
                           ).fetchone()
        con.close()
        company_name = comp['name'] if comp else '（未设置）'
    except sqlite3.Error:
        company_name = '（未设置）'

    messages = [{'role': 'system', 'content': SYSTEM_PROMPT.format(
        today=date.today().isoformat(), company=company_name)}]
    for h in (history or [])[-12:]:
        role = h.get('role')
        if role in ('user', 'assistant') and h.get('content'):
            messages.append({'role': role, 'content': str(h['content'])[:4000]})
    messages.append({'role': 'user', 'content': user_text})

    auto_links, pushed_links, steps = [], [], []
    usage = {'prompt_tokens': 0, 'completion_tokens': 0, 'total_tokens': 0}
    rounds = max(1, min(int(cfg.get('max_rounds') or 6), 12))
    reply = ''
    receipts = []
    settlements = []
    for _ in range(rounds):
        try:
            data = llm_chat(cfg, messages, TOOLS)
        except (RuntimeError, OSError) as exc:
            if not receipts:
                raise
            reply = str(exc) + '\n以下操作已写入，请勿重复提交。\n' + '\n'.join(receipts)
            break
        u = data.get('usage') or {}
        for k in usage:
            usage[k] += int(u.get(k) or 0)
        msg = _msg_of(data)
        calls = msg.get('tool_calls') or []
        if not calls:
            reply = (msg.get('content') or '').strip()
            break
        # 把模型的工具调用意图原样回填
        messages.append({'role': 'assistant',
                         'content': msg.get('content') or '',
                         'tool_calls': calls})
        for tc in calls:
            fn = (tc.get('function') or {})
            name = fn.get('name') or ''
            raw_args = fn.get('arguments') or '{}'
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
            except ValueError:
                args = {}
            impl = TOOL_IMPL.get(name)
            t0 = datetime.now()
            if not impl:
                result, lk = {'error': f'未知工具 {name}'}, []
            else:
                try:
                    if name in ('propose_update_entry', 'propose_update_entries') and isinstance(args, dict):
                        args = {k: v for k, v in args.items() if not k.startswith('__')}
                        result, lk = impl(dict(args, __user_text=user_text))
                    else:
                        result, lk = impl(args if isinstance(args, dict) else {})
                except Exception as exc:  # 工具异常不能让整轮崩掉
                    result, lk = {'error': f'{type(exc).__name__}: {exc}'}, []
            # 模型主动推送的链接优先级最高（那才是「和回答对得上」的），
            # 自动收集的只在模型没推时兜底。
            bucket = pushed_links if name == 'show_links' else auto_links
            for l in lk:
                if not isinstance(l, dict):
                    continue
                tgt = str(l.get('target') or '').strip()
                if not tgt or any(x['target'] == tgt for x in bucket):
                    continue
                bucket.append({'label': str(l.get('label') or tgt)[:120],
                               'target': tgt})
            if isinstance(result, dict) and result.get('auto') and result.get('wid'):
                receipts.append(f"{result.get('draft', '')} · {result['wid']}")
                if result.get('settlement'):
                    settlements.append(result['settlement'])
            steps.append({
                'tool': name, 'args': args,
                'ms': int((datetime.now() - t0).total_seconds() * 1000),
                'summary': _summarize(name, result),
            })
            messages.append({'role': 'tool', 'tool_call_id': tc.get('id') or name,
                             'content': json.dumps(result, ensure_ascii=False)[:16000]})
    else:
        reply = reply or ('已达到工具调用上限仍未得出结论。可以把问题拆小一点，'
                          '例如先问「有哪些公司」，再问具体某家某月的数据。')

    if not reply:
        reply = '（模型没有返回文字内容。可点「重新生成」，或换一个模型试试。）'
    if settlements and '以下操作已写入' not in reply:
        reply += '\n\n**写入回执**　' + '；'.join(settlements)
    # 回答正文里已经内联了链接，就不再在底部重复一堆按钮
    inline = bool(re.search(r'\]\(#[A-Za-z]+:', reply))
    shown = [] if inline else (pushed_links or auto_links)
    return {'reply': reply, 'links': shown[:LINK_TOTAL], 'inline': inline,
            'pushed': bool(pushed_links), 'steps': steps, 'usage': usage}


def _summarize(name, result):
    if not isinstance(result, dict):
        return ''
    if result.get('error'):
        return '出错：' + str(result['error'])[:80]
    if name == 'query_entries':
        return f"共 {result.get('total', 0)} 笔，返回 {result.get('returned', 0)} 笔，" \
               f"收 {result.get('sum_in', 0):,.2f} / 支 {result.get('sum_out', 0):,.2f}"
    if name == 'list_accounts':
        return f"{result.get('count', 0)} 个账户"
    if name == 'list_companies':
        return f"{result.get('count', 0)} 家公司"
    if name == 'company_summary':
        return f"{len(result.get('summaries') or [])} 家公司的汇总"
    if name == 'list_deposits':
        return f"{result.get('count', 0)} 笔定期"
    if name == 'show_links':
        return f"推送 {result.get('pushed', 0)} 个链接"
    if name == 'account_balance':
        return f"实际余额 {result.get('actual_balance', 0):,.2f}" if 'actual_balance' in result else ''
    return ''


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
        out = run_agent(cfg, data.get('history') or [], text)
    except RuntimeError as exc:
        return jsonify({'error': str(exc)}), 200
    except Exception as exc:
        return jsonify({'error': f'{type(exc).__name__}: {exc}'}), 200
    out['model'] = cfg.get('model')
    return jsonify(out)
