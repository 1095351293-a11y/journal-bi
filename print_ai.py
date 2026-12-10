# -*- coding: utf-8 -*-
"""票据打印的 AI 接线 —— 两个方向各一个入口

往：做账 → 打印
    POST /api/print/ai/pick
    给一条流水 + 全部模板，返回「该用哪套模板」和「每个字段填什么」。
    每条流水单独判断：支票走支票模板、电汇走汇款申请书，币种不同的自动避开。

回：打印 → 做账
    POST /api/print/ai/book
    给票面已填内容 + 账户清单，返回「记到哪个账户、收支方向、日期金额摘要」。
    票面上没印账户，这一步只能靠币种、收款人、用途去推。

两个接口都是「先规则、后模型」：模型没配、超时、返回不是 JSON，一律退回规
则结果并标明 by='rule'。规则是确定性的，同一张单每次填法一样；模型只负责
规则推不出的那部分（用途归类、摘要措辞、多个候选账户之间挑一个）。
"""
import json
import re

from flask import Blueprint, jsonify, request

bp = Blueprint('print_ai', __name__)

MAP_KEYS = ('date', 'party', 'amount', 'desc', 'checkno', 'project',
            'account', 'bank', 'ccy', 'words', 'figs', 'year', 'month', 'day')
# map='-' 是显式「这一栏不联动」。空字符串是「没标过，允许按名字猜」——
# 两者必须分开：中银单上「1 匯款金額」「2 賬號」这类分项栏，猜下去就会填错票。
NO_MAP = '-'

# 与前端 app.js 的 JBP_RULES、jb-bridge.js 的 RULES 同一套，改一处要三处一起改。
# 顺序即优先级：「收款人賬號」必须先命中 account，否则会被 /收款人/ 抢走；
# 地址、SWIFT、国家一律不填 —— 流水里没有这些信息，编出来就是错票。
RULES = [
    (r'^\s*(存根|支票|票據)?[·.\s]*(日期|date|日)\s*$', 'date'),
    (r'[年份]\s*$', 'year'),
    (r'月份?\s*$', 'month'),
    (r'^(支票|票據)?\s*[·.\s]*號碼|支票號|支票号|check\s*no|票號', 'checkno'),
    (r'收款人?賬號|收款人账号|收款賬號|account\s*no', 'account'),
    (r'賬號|账号|a/c', NO_MAP),
    (r'地址|address|城市|國家|国家|country|swift|清算|代理行', NO_MAP),
    (r'收款人姓名|收款單位|收款单位|收款人\s*$|收款人[^賬账]', 'party'),
    (r'收款銀行|收款银行|銀行名稱|银行名称|開戶行|开户行|bank\s*name|^bank$', 'bank'),
    (r'附言|用途|摘要|理由|事由|note|desc|memo|msg', 'desc'),
    (r'幣別|币别|貨幣|货币|ccy|currency', 'ccy'),
    (r'項目|项目|project|部門|部门', 'project'),
    (r'金額|金额|amount', 'amount'),
]


def _guess_map(f):
    """没标 map 的字段按名字猜；猜不准就返回 ''（宁可空着，也不要填错栏）。"""
    m = (f.get('map') or '').strip()
    if m == NO_MAP:
        return ''
    if m in MAP_KEYS:
        return m
    if f.get('auto') == 'words':
        return 'words'
    if f.get('auto') == 'figs':
        return 'figs'
    if f.get('kind') == 'check':
        return ''
    nm = str(f.get('name') or '')
    for pat, key in RULES:
        if re.search(pat, nm, re.I):
            return '' if key == NO_MAP else key
    return ''


def _money(v):
    s = re.sub(r'[^0-9.]', '', str(v or ''))
    try:
        return round(float(s), 2) if s else 0.0
    except ValueError:
        return 0.0


def _fmt_amt(n):
    return '{:,.2f}'.format(float(n or 0))


def _day(v):
    """票面日期 → YYYY-MM-DD。

    2026-12-10 修：先按分隔符切年月日，兼容 2026/10/9、2026年1月5日 这种
    个位数月/日；只按「去掉非数字是 8 位」判断会漏掉它们，后台反推日期就变空，
    前端只能退回今天。纯数字写法（20261009 / 261009）仍走原来的兜底。
    """
    raw = str(v or '').strip()
    ok = lambda y, m, d: 1980 <= int(y) <= 2100 and 1 <= int(m) <= 12 and 1 <= int(d) <= 31
    m3 = re.match(r'^(\d{4})\s*[/\-.\u5e74]\s*(\d{1,2})\s*[/\-.\u6708]\s*(\d{1,2})', raw)
    if m3 and ok(m3.group(1), m3.group(2), m3.group(3)):
        return '%s-%02d-%02d' % (m3.group(1), int(m3.group(2)), int(m3.group(3)))
    t = re.sub(r'[^0-9]', '', raw)
    if len(t) >= 8 and ok(t[:4], t[4:6], t[6:8]):
        return '%s-%s-%s' % (t[:4], t[4:6], t[6:8])
    if len(t) == 6 and ok('20' + t[:2], t[2:4], t[4:6]):
        return '20%s-%s-%s' % (t[:2], t[2:4], t[4:6])
    return ''


# ---------------------------------------------------------------- 规则版
def rule_values(tpl, entry):
    """把一条流水按字段 map 摊进票面。纯确定性，谁跑都一样。"""
    amt = _money(entry.get('amount'))
    ccy = str(entry.get('currency') or '')
    iso = str(entry.get('date') or '')
    day = iso.replace('-', '/')
    parts = iso.split('-') if re.match(r'^\d{4}-\d{2}-\d{2}$', iso) else []
    acc_no = str(entry.get('account_no') or '')
    bank = str(entry.get('bank') or '')
    out = {}
    for f in tpl.get('fields') or []:
        m = _guess_map(f)
        v = ''
        if m == 'date':
            v = day
        elif m in ('year', 'month', 'day'):
            if len(parts) == 3:
                v = {'year': parts[0], 'month': parts[1], 'day': parts[2]}[m]
                if m != 'year':
                    v = str(int(v))
        elif m == 'party':
            v = str(entry.get('party') or '')
        elif m == 'desc':
            v = str(entry.get('description') or '')
        elif m == 'checkno':
            v = str(entry.get('check_no') or '')
        elif m == 'project':
            v = str(entry.get('project') or '')
        elif m == 'account':
            v = acc_no
        elif m == 'bank':
            v = bank
        elif m == 'ccy':
            v = ccy
        elif m == 'amount':
            v = (ccy + ' ' + _fmt_amt(amt)) if (amt and ccy) else (_fmt_amt(amt) if amt else '')
        if v:
            out[f['id']] = v
    return out


# 票面名称里出现的「币种线索」。光看 HKD/MOP 这类代码不够：像「澳门支票」
# 名字里就没有代码，但它是 MOP 票 —— 拿它去打一张人民币的账就是错票。
_CCY_WORDS = (
    ('HKD', ('HKD', '港币', '港幣', '香港')),
    ('MOP', ('MOP', '澳门', '澳門', '葡币', '葡幣')),
    ('CNY', ('CNY', 'RMB', '人民币', '人民幣', '中银', '中銀', '国内', '國內')),
    ('USD', ('USD', '美元', '美金')),
)


def _tpl_ccy(name):
    """从模板名猜它属于哪个币种；猜不出返回 ''（= 币种中立，不扣分）。"""
    up = (name or '').upper()
    for code, words in _CCY_WORDS:
        if any(w.upper() in up for w in words):
            return code
    return ''


def rule_pick(tpls, entry):
    """挑模板：币种对不对得上、票种对不对得上，都是硬约束，其余看字段能填多少。"""
    ccy = str(entry.get('currency') or '').upper()
    text = ' '.join(str(entry.get(k) or '') for k in ('party', 'description', 'note', 'project'))
    best, best_score = None, -999
    for t in tpls:
        name = t.get('name') or ''
        score = 0.0
        tccy = _tpl_ccy(name)
        if tccy and ccy:
            score += 3.0 if tccy == ccy else -5.0      # 币种不合就别选了，宁可挑中立的
        if '支票' in name:
            score += 2.0 if entry.get('check_no') else 0.5
        if '汇款' in name or '匯款' in name:
            score += 2 if re.search(r'汇|匯|电汇|電滙|货款|貨款|咨询费|咨詢費|付款|租金', text) else 0
        if '请款' in name or '請款' in name:
            score += 1 if re.search(r'请款|請款|报销|報銷|费用|費用', text) else 0
        if '本票' in name:
            score -= 1
        fields = t.get('fields') or []
        filled = len(rule_values(t, entry))
        # 归一化：字段多的模板不该因为「能填 20 栏」就赢过专门的支票模板
        score += (filled / float(max(1, len(fields)))) * 2.0
        if score > best_score:
            best, best_score = t, score
    return best


def rule_pick_why(tpls, entry, picked):
    """把「为什么挑中这套」写成人话，界面上要显示给人看（2026-12-07）。"""
    if not picked:
        return ''
    name = picked.get('name') or ''
    ccy = str(entry.get('currency') or '').upper()
    text = ' '.join(str(entry.get(k) or '') for k in ('party', 'description', 'note', 'project'))
    why = []
    tccy = _tpl_ccy(name)
    if tccy and ccy and tccy == ccy:
        why.append('币种 %s 对得上' % ccy)
    if '支票' in name and entry.get('check_no'):
        why.append('流水里有票号')
    if '汇款' in name or '匯款' in name:
        m = re.search(r'汇|匯|电汇|電滙|货款|貨款|咨询费|咨詢費|付款|租金', text)
        if m:
            why.append('摘要里有「%s」' % m.group(0))
    if '请款' in name or '請款' in name:
        m = re.search(r'请款|請款|报销|報銷|费用|費用', text)
        if m:
            why.append('摘要里有「%s」' % m.group(0))
    if not why:
        why.append('这套能填上的栏位最多')
    return '；'.join(why)


def rule_book(ticket, accounts):
    """从票面推账户与方向。规则只做能确定的：金额、日期、收款人、票号。"""
    vals = {}
    for f in ticket.get('fields') or []:
        m = _guess_map(f)
        if m and str(f.get('value') or '').strip():
            vals.setdefault(m, str(f.get('value')).strip())
    amount = _money(vals.get('amount'))
    day = _day(vals.get('date'))
    ccy = ''
    raw = vals.get('amount') or ''
    mm = re.search(r'\b(HKD|MOP|CNY|RMB|USD|EUR|GBP|JPY)\b', raw, re.I)
    if mm:
        ccy = mm.group(1).upper()
        if ccy == 'RMB':
            ccy = 'CNY'
    if not ccy:
        c2 = vals.get('ccy') or ''
        mm2 = re.search(r'(HKD|MOP|CNY|RMB|USD|EUR|GBP|JPY)', c2, re.I)
        if mm2:
            ccy = mm2.group(1).upper()
            if ccy == 'RMB':
                ccy = 'CNY'
    acc = None
    if ccy:
        cands = [a for a in accounts if str(a.get('currency') or '').upper() == ccy]
        banks = [a for a in cands if (a.get('kind') or 'bank') == 'bank']
        acc = (banks or cands or [None])[0]
    return {
        'account_id': (acc or {}).get('id') or (accounts[0].get('id') if accounts else 0),
        'dir': 'out',
        'date': day,
        'amount': amount,
        'party': vals.get('party') or '',
        'description': vals.get('desc') or '',
        'check_no': vals.get('checkno') or '',
        'project': vals.get('project') or '',
        'ccy': ccy,
        'confidence': 0.35 if acc else 0.15,
        'reason': '按币种%s匹配到账户，方向按付款处理' % (ccy or '未知'),
        'by': 'rule',
    }


# ---------------------------------------------------------------- 模型版
def _cfg():
    try:
        from agent import load_config
        return load_config() or {}
    except Exception:
        return {}


def _usable(cfg):
    base = (cfg.get('base_url') or '').strip()
    if not base or not (cfg.get('model') or '').strip():
        return False
    if not (cfg.get('api_key') or '').strip() and 'localhost' not in base and '127.0.0.1' not in base:
        return False
    return True


def _ask_json(cfg, prompt, timeout=60):
    from agent import llm_chat, _msg_of
    c = dict(cfg)
    c['timeout'] = max(30, timeout)
    resp = llm_chat(c, [{'role': 'user', 'content': prompt}], None)
    text = (_msg_of(resp).get('content') or '').strip()
    m = re.search(r'\{[\s\S]*\}', text)
    if not m:
        raise ValueError('模型没有返回 JSON')
    return json.loads(m.group(0))


# ---------------------------------------------------------------- 接口
@bp.post('/ai/pick')
def ai_pick():
    """做账 → 打印：选模板 + 填字段。模板由人指定时只填字段（tpl_id 传了就不换）。"""
    data = request.get_json(force=True, silent=True) or {}
    entry = data.get('entry') or {}
    want_tpl = str(data.get('tpl_id') or '')
    use_ai = data.get('ai') is not False

    import print_tpl as PT
    tpls = PT.load_all()
    if not tpls:
        return jsonify({'ok': False, 'error': '还没有任何模板'}), 200

    tpl = next((t for t in tpls if t['id'] == want_tpl), None) or rule_pick(tpls, entry)
    values = rule_values(tpl, entry)
    by, note = 'rule', ''

    if use_ai:
        cfg = _cfg()
        if _usable(cfg):
            # 只把「能装流水信息」的字段发给模型：45 栏的汇款单里真正有用的就 5 栏，
            # 全发一遍 prompt 又长又慢（实测能把一次挑选拖到 90 秒）。
            brief = []
            for t in tpls:
                fs = []
                for f in t['fields']:
                    mp = _guess_map(f)
                    if not mp or mp == '-':
                        continue
                    fs.append({'id': f['id'], 'name': f['name'], 'map': mp})
                brief.append({'id': t['id'], 'name': t['name'],
                              'fields': fs,
                              'auto': [f['name'] for f in t['fields'] if f.get('auto') in ('words', 'figs')]})
            prompt = (
                '你是银行票据填单助手。下面是一条日记账流水和全部可用的打印模板。\n'
                '任务：挑一套最合适的模板（币种、票种、能填的字段都要对得上），'
                '并把流水信息摊到该模板的字段上。\n\n'
                '流水：%s\n\n模板：%s\n\n'
                '只输出 JSON，形如：{"tpl_id":"...","values":{"字段id":"值"},"reason":"一句话"}\n'
                '要求：\n'
                '1) values 的键必须是所选模板里的字段 id；不要把值塞进 kind=check 以外的勾选框；\n'
                '2) 金额字段保留币种前缀（如 "MOP 12,345.00"）；日期用 YYYY/MM/DD；\n'
                '3) 大写金额字段（auto=words）不要填，程序会自己算；\n'
                '4) 流水里没有的信息宁可留空，不要编造收款行、地址、SWIFT；\n'
                '5) 如果人已经指定了模板（%s），就不要换模板，只填这套的字段。'
                % (json.dumps(entry, ensure_ascii=False), json.dumps(brief, ensure_ascii=False),
                   want_tpl or '未指定')
            )
            try:
                obj = _ask_json(cfg, prompt, 55)
                tid = str(obj.get('tpl_id') or '')
                picked = next((t for t in tpls if t['id'] == tid), None)
                if picked and (not want_tpl or picked['id'] == want_tpl):
                    tpl = picked
                got = obj.get('values') or {}
                clean = {}
                for f in tpl['fields']:
                    v = got.get(f['id'])
                    if v is None:
                        continue
                    if f.get('auto') in ('words', 'figs'):
                        continue
                    clean[f['id']] = str(v)
                if clean:
                    values.update(clean)
                by, note = 'ai', str(obj.get('reason') or '')
            except Exception as exc:
                note = '模型没给出结果，用规则填的（%s）' % str(exc)[:80]

    return jsonify({'ok': True, 'tpl_id': tpl['id'], 'tpl_name': tpl['name'],
                    'values': values, 'by': by,
                    'reason': note or (rule_pick_why(tpls, entry, tpl) if by == 'rule' else ''),
                    'amount': _money(entry.get('amount'))})


@bp.post('/ai/book')
def ai_book():
    """打印 → 做账：票面内容 → 记到哪个账户、什么方向。人是最终决定，这里只给建议。"""
    data = request.get_json(force=True, silent=True) or {}
    ticket = data.get('ticket') or {}
    accounts = data.get('accounts') or []
    use_ai = data.get('ai') is not False
    if not accounts:
        return jsonify({'ok': False, 'error': '没有可用账户'}), 200

    out = rule_book(ticket, accounts)
    if use_ai:
        cfg = _cfg()
        if _usable(cfg):
            brief = [{'id': a.get('id'), 'name': a.get('name'),
                      'company': a.get('company_name') or a.get('company') or '',
                      'currency': a.get('currency'), 'bank': a.get('bank') or '',
                      'kind': a.get('kind') or 'bank'} for a in accounts]
            fields = [{'name': f.get('name'), 'map': _guess_map(f), 'value': f.get('value')}
                      for f in (ticket.get('fields') or [])]
            prompt = (
                '你是记账助手。下面是一张已经打印的票据上填的内容，以及本公司的全部账户。\n'
                '任务：判断这笔业务应该记到哪个账户、是支出还是收入，并整理出流水字段。\n\n'
                '票面：%s\n\n账户：%s\n\n'
                '只输出 JSON：{"account_id":1,"dir":"out","date":"YYYY-MM-DD","amount":0,'
                '"party":"","description":"","check_no":"","project":"","confidence":0.8,"reason":"一句话"}\n'
                '要求：\n'
                '1) account_id 必须从上面账户里选，币种要和票面金额一致；\n'
                '2) dir 只能是 out（付出）或 in（收到）；支票、本票、汇款、请款单一律 out；\n'
                '3) description 用中文短语概括用途，不要照抄整段；\n'
                '4) 票面上没有的字段留空，不要编造；\n'
                '5) confidence 用 0~1，拿不准就给 0.4 以下。'
                % (json.dumps(fields, ensure_ascii=False), json.dumps(brief, ensure_ascii=False))
            )
            try:
                obj = _ask_json(cfg, prompt, 55)
                aid = obj.get('account_id')
                try:
                    aid = int(aid)
                except (TypeError, ValueError):
                    aid = 0
                if not any(int(a.get('id') or 0) == aid for a in accounts):
                    aid = out['account_id']
                dir_ = 'in' if str(obj.get('dir') or '').lower() == 'in' else 'out'
                amt = _money(obj.get('amount')) or out['amount']
                day = _day(obj.get('date')) or out['date']
                out.update({
                    'account_id': aid, 'dir': dir_, 'amount': amt, 'date': day,
                    'party': str(obj.get('party') or out['party'] or '')[:60],
                    'description': str(obj.get('description') or out['description'] or '')[:60],
                    'check_no': str(obj.get('check_no') or out['check_no'] or '')[:40],
                    'project': str(obj.get('project') or out['project'] or '')[:40],
                    'confidence': max(0.0, min(1.0, float(obj.get('confidence') or 0.6))),
                    'reason': str(obj.get('reason') or ''),
                    'by': 'ai',
                })
            except Exception as exc:
                out['reason'] = (out.get('reason') or '') + '（模型未返回，用规则：%s）' % str(exc)[:60]
    return jsonify(dict(out, ok=True))
