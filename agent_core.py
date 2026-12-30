# -*- coding: utf-8 -*-
"""Agent 内核 —— 会思考、会调工具、边干边说的查账助手

与 agent.py 的分工
------------------
* agent.py：数据工具（只读 SQLite）+ 旧的非流式端点，保持兼容。
* 本模块：真正的 Agent 循环。意图路由（先判断要不要查库）、会话事实缓存
  （保留会话范围、筛选及摘要）、计划执行和结果校验，
  以及文件/图片附件的接入。

对外只暴露 SSE 端点 /api/agent/chat/stream，前端按事件渲染。
"""
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import date, datetime

from flask import Blueprint, Response, jsonify, request, stream_with_context

from agent import (TOOLS, TOOL_IMPL, TOOL_LABEL, WRITE_NAMES, db, load_config,
                   mask_key, money, one, rows, PRESETS, open_model, settlement_question)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get('JOURNAL_DATA_DIR') or os.path.join(BASE_DIR, 'data')

# 会话事实缓存：sid -> {'facts': {key: {...}}, 'ts': 时间戳}
SESS = {}
SESS_TTL = 30 * 60          # 30 分钟内查过的数据可以直接复用
SESS_MAX = 200
FACTS_IN_PROMPT = 8          # 最多注入 8 条已知事实
TOOL_LABEL.setdefault('analyze_flows','核对收支与排名')
LINK_TOTAL = 6
# 这些工具只出草稿，真正落库要等用户点确认；没 auto 就不算「账本被改过」
DRAFT_ONLY = {'propose_entry', 'propose_update_entry', 'propose_update_entries',
              'propose_delete_entries',
              'propose_merge_entries', 'propose_import', 'import_file'}


# ---------------------------------------------------------------- 意图路由
_RE_GREET = re.compile(
    r'^(你好|您好|hi|hello|嗨|哈喽|在吗|在不在|谢谢|多谢|感谢|好的|好|ok|嗯+|收到|'
    r'明白|拜拜|再见|早|晚上好|下午好)[\s!！。,.，~？?]*$', re.I)
_RE_CAP = re.compile(
    r'^(?:(?:请问|请介绍一下)?(?:你|您)(?:都|到底|现在)?(?:能|会|可以|支持|有)'
    r'(?:帮我|为我)?(?:做什么|干什么|做些什么|做哪些事|什么功能|哪些功能|哪些操作|什么用)'
    r'|帮助|help|使用说明|怎么用|你是谁)[\s!！。?？]*$', re.I)
# 查询优先识别具体业务问题。“你能告诉我余额吗”不能被能力问答拦截。
_RE_QUERY = re.compile(
    r'查询|查一下|帮我查|看看|找出|列出|多少|几笔|有没有|是否|哪些|哪几|哪家|'
    r'最大|最小|最高|最低|最多|最少|排名|余额|合计|汇总|统计|趋势|对比|同比|环比|明细|最近')
_RE_ACTION = re.compile(
    r'修改|改为|改成|更新|调整|新增|新建|删除|删掉|作废|合并|导入|补记|记账|记一笔|'
    r'帮我记|记入|录入|登记|入账[吧！]|设为|标为|标记|标上|加上|加标签|打标签|去掉|'
    r'撤销|撤回|恢复|备份|打印|制票|开票|模板|技能|脚本|执行|换成|重做|重记|重来|'
    r'兑现一下|帮我兑现|变成|转为|清空|改一下|写入|填入|填写|调拨|创建|生成|MCP', re.I)
_RE_REFER = re.compile(
    r'(刚才|刚刚|上面|上一条|上一轮|前面|之前|这个结果|这条|这笔|这些|那份|它|'
    r'其中|继续|接着|展开|详细说|整理成|做成|转成|换成|改成|翻译|总结一下|'
    r'汇总一下|导出|复制|美化|排一下序|加一列)')
_RE_DATA = re.compile(
    r'(余额|多少钱|结余|支出|收入|流水|明细|笔数|几笔|账户|公司|定期|存款|到期|'
    r'利息|盘点|库存现金|标签|收据|趋势|对比|排名|最多|最少|占比|比例|对账|'
    r'银行|支票|转账|汇率|折算|本月|这个月|上个?月|下个?月|今年|去年|季度|'
    r'上旬|中旬|下旬|\d{4}\s*[-/年]\s*\d{1,2}|\d{1,2}\s*月|\d{4}\s*年)')
_RE_AGG = re.compile(r'(按|分别|分组|各个|每个|排名|排序|占比|趋势|同比|环比|top\d*)')
# 写入意图：出现这些说法才挂写工具，避免纯查询时模型乱起草
_RE_WRITE = re.compile(
    r'(记一笔|记一下|帮我记|帮我加|补记|记入|入账|录入|新增一笔|加一笔|添加一笔|'
    r'录一笔|做一笔|开一笔|这笔补|登记一下|'
    r'改成|改为|修改|调整成|更新一下这|把.{0,12}(摘要|备注|对方|项目|金额|日期|标签)'
    r'.{0,6}(改|换|调)|打标签|加标签|标记为|标一下|'
    # 标签类动作：加/挂/贴/打/去/删/清 —— 「也加上『已核对』」这种说法必须挂写工具
    r'(加|挂|贴|打|标|设)(个|上|一个|一下)?(标签|标记)|标签.{0,8}(加|挂|贴|打|去|删|清|换)|'
    r'(去掉|删掉|清除|清空|取消).{0,8}(标签|标记)|'
    r'(也|再|都|全部|另外).{0,6}(加上|加个|挂上|贴上|标上|打上|去掉|删掉)|'
    r'合并|合成一笔|并成一笔|加起来记|归成一笔|'
    r'删掉|删除|删了|删一|去掉这|移除这|作废这|重复了|'
    r'导入|批量加|批量录|把.{0,10}(对账单|账单|表).{0,6}(导入|录|记)|'
    # 对着上一张草稿提意见、要求重来：这些说法同样要挂写工具
    r'重新(改|写|来|做|生成|起)|重记|重新记|再记一遍|再做一遍|再改|改一下|改改|'
    r'换个(说法|金额|日期|账户|摘要)|'
    r'换一个|不对|不满意|不准确|写错|填错|弄错|刚才那(个|笔)|重新起草)')
_RE_NO_WRITE = re.compile(r'(导出|下载|打印|怎么记|如何记|能不能记|可以记)')
_RE_CANCEL = re.compile(r'(算了|不用了|先不用|取消|不要了|不改了|别改|撤销掉?)')
# 纯答应/催促类短句：上下轮已经说清了要做什么，用户只回一句「确认」「开始吧」。
# 这种句子既没有写入动词、也没有数据关键词，以前会被判成「基于已有结果」，
# 写工具整层被摘掉，模型只能回「我没有写入通道」——见 docs/ISSUES.md 2026-11-23。
_RE_AFFIRM = re.compile(
    r'(确认|确定|同意|没问题|开始|执行|照做|就这样|这么办|按这个|照这个|照这个来|'
    r'按你说的|照你说的|动手|干吧|办吧|继续|来吧|可以的|行吧|对|可以)', re.I)
# 出现这些词，说明问题本身定义了新的数据范围，不能只靠已有事实回答
_RE_SCOPE = re.compile(
    r'(\d{4}\s*[-/年]\s*\d{1,2}|\d{1,2}\s*月|本月|这个月|上个?月|今年|去年|'
    r'全部|所有|各家|所有公司|\d[\d,]{2,})')
# 习惯类："记住""以后都""默认用""别再"——这些不是查数据，是交代长期偏好
_RE_HABIT = re.compile(
    r'(记住|记牢|记一下我的|以后.{0,10}(都|一律|就|别|不要|不用|按)|'
    r'往后.{0,6}(都|就)|默认(用|走|记|按)|别再|不要再|不用再|'
    r'每次都|一律用|照着我的习惯)')

_TOOLSET_RULES = [
    (r'(定期|存款|到期|利息|理财)', ['list_deposits']),
    (r'(盘点|库存现金|实盘|现钞)', ['list_cash_counts', 'list_accounts']),
    (r'(标签|收据|待办|未签字|跟进)', ['list_tags']),
    (r'(余额|多少钱|结余|可用|资金|账上)', ['list_accounts', 'account_balance',
                                            'company_summary']),
    (r'(趋势|对比|排名|占比|最多|最少|按月|每个月|同比|环比|分类|分组|top)',
     ['aggregate_entries', 'compare_periods', 'query_entries']),
    (r'(流水|明细|支出|收入|付款|收款|交易|支票|转账|笔)', ['query_entries']),
]


def route_intent(text, has_facts=False, has_atts=False, has_pending=False):
    if os.environ.get('JOURNAL_AGENT_LEGACY') == '1':
        return _legacy_route(text, has_facts, has_atts, has_pending)
    from agent_intent import classify
    t = (text or '').strip()
    if not t or (not has_atts and (_RE_CAP.fullmatch(t) or _RE_GREET.fullmatch(t))):
        return _legacy_route(t)
    route = classify(t, has_facts or has_pending, has_atts)
    if not route.get('read_only'):
        question = settlement_question(t)
        if question:
            return dict(mode='direct', reply=question, tools=[])
    return route


def _legacy_route(text, has_facts=False, has_atts=False, has_pending=False):
    """决定这次要不要查库、给模型看哪些工具。

    返回 {'mode': 'direct'|'context'|'agent', 'reply': 直答文案, 'tools': 工具名列表或 None}

    has_pending：这个会话里还有没处理完的草稿。有草稿时，用户对草稿提意见
    （「不行，重新改一下」这种没带具体字段的短句）也必须挂上写工具，否则模型
    只能嘴上说「改好了」，界面不会再出卡片。
    """
    t = (text or '').strip()
    if not t:
        return {'mode': 'direct', 'reply': '说说你想了解什么？', 'tools': []}
    if re.search(r'只查|只看|不要改|别改|不要写入|不要动账|只读|不要记账|别记账', t):
        return {'mode': 'agent', 'tools': None, 'read_only': True, 'label': '只读查询'}
    question = settlement_question(t)
    if question:
        return {'mode': 'direct', 'reply': question, 'tools': []}
    if has_atts:
        # 带了附件就是要干活：读图 + 核账（可能还要顺手记一笔），工具全开
        return {'mode': 'agent', 'tools': None, 'write': True}
    if _RE_CAP.match(t):
        return {'mode': 'direct', 'tools': [],
                'reply': '我可以查余额、收支和流水，做排名、期间对比和对账，也能按权限记账或改账。'
                         '例如「查这个账户本月已入账支出最多的五笔」。'}
    if (_RE_QUERY.search(t) and not _RE_ACTION.search(t)
            and not _RE_HABIT.search(t) and not has_pending
            and not (_RE_WRITE.search(t) and '入账' not in t)):
        return {'mode': 'agent', 'tools': None, 'read_only': True, 'label': '查询账本'}
    if _RE_WRITE.search(t) and not _RE_NO_WRITE.search(t):
        # 写入意图：先让它查清账户/流水，再起草，工具全开
        return {'mode': 'agent', 'tools': None, 'write': True}
    if _RE_HABIT.search(t) and not _RE_GREET.match(t):
        # 「以后导出都按这个格式」「默认记现金户」——要落成长期习惯，
        # 必须给记忆工具；不一定查库，所以不挂写工具。
        return {'mode': 'agent', 'tools': None, 'label': '记住你的偏好'}
    if (has_pending and not _RE_CANCEL.search(t) and not _RE_CAP.search(t)
            and not _RE_GREET.match(t)):
        # 还有草稿没处理：用户大概率是在提修改意见，写工具继续挂着
        return {'mode': 'agent', 'tools': None, 'write': True}
    if (len(t) <= 16 and _RE_AFFIRM.search(t) and (has_pending or has_facts)
            and not _RE_CANCEL.search(t) and not _RE_CAP.search(t)
            and not _RE_GREET.match(t)):
        # 「确认」「那就开始吧」「照这个执行」——上一轮已经说清了要做什么，
        # 这轮只是答应执行。不能当聊天短句处理，否则写工具被摘掉，
        # 模型只能承认自己干不了（见 docs/ISSUES.md 2026-11-23）。
        return {'mode': 'agent', 'tools': None, 'write': True}
    if (has_facts and len(t) <= 14 and not _RE_CANCEL.search(t)
            and not _RE_CAP.search(t) and not _RE_GREET.match(t)):
        # 短句在长对话里几乎都是在接着上一轮干活：「做账」「是的」「记录」
        # 「写入」「6 笔全记」。靠动词白名单认不出来就降级成只读轮次，
        # 写工具整层消失、模型只能反问 —— 2026-11-23 连着踩了两次，
        # 所以这里不再猜动词，短句有上下文就按 agent 轮给全工具。
        return {'mode': 'agent', 'tools': None, 'write': True}
    if _RE_GREET.match(t):
        return {'mode': 'direct', 'tools': [],
                'reply': '不客气。' if re.search('谢', t) else '在，请说。'}
    need_data = bool(_RE_DATA.search(t) or _RE_AGG.search(t))
    scope = bool(_RE_SCOPE.search(t))
    refer = bool(_RE_REFER.search(t))

    if _RE_ACTION.search(t):
        return {'mode': 'agent', 'tools': None}
    if refer and not scope and not need_data:
        # 「把刚才那个做成表格」——纯加工，手上的结果够用，别再打库
        return {'mode': 'context', 'tools': []}
    if not need_data and not scope and len(t) <= 30 and not refer:
        # 短问题且没有任何数据信号：交给模型自己判断，但先不给工具
        return {'mode': 'context', 'tools': []}

    names = []
    for pat, tools in _TOOLSET_RULES:
        if re.search(pat, t, re.I):
            for x in tools:
                if x not in names:
                    names.append(x)
    if not names:
        return {'mode': 'agent', 'tools': None}      # 全部工具，模型自选
    for base in ('data_overview',):
        if base not in names:
            names.insert(0, base)
    return {'mode': 'agent', 'tools': names}


def pick_tools(names, allow_write=False):
    """装配这一轮的工具清单。

    只读模式下无论调用方怎么要求，都不下发写工具——这是模式闸门，不是建议。
    可写模式下把已连接的 MCP 工具一并挂上（命名 mcp__服务器__工具）。
    """
    try:
        from agent_perm import allow_write_tools
        if not allow_write_tools():
            allow_write = False
    except Exception:
        allow_write = False
    base = TOOLS
    if allow_write and names is None:
        try:
            from agent_mcp import tools as _mcp_tools
            extra = _mcp_tools()
            if extra:
                base = TOOLS + extra
        except Exception:
            base = TOOLS
    pool = base if allow_write else [
        t for t in base if t['function']['name'] not in WRITE_NAMES]
    if names is None:
        return pool
    # read_attachment 常驻：裁剪轮次里用户追问「刚才那个文件里的某笔」时，
    # 模型至少要能回去读附件全文，不然只能凭记忆编。
    # 习惯记忆也常驻：任何一轮用户都可能补一句「以后都这样」，
    # 那时模型手上没有 remember_habit 就只能口头答应。
    keep = set(names) | {'show_links', 'read_attachment',
                         'remember_habit', 'list_habits', 'forget_habit'}
    return [t for t in pool if t['function']['name'] in keep]


# ---------------------------------------------------------------- 会话事实
_lock = threading.Lock()


def _db_version():
    # 兼顾用户在页面手工改账、其他会话写入以及从备份恢复。
    from agent import DB_PATH
    def stamp(path):
        try:
            st = os.stat(path)
            return st.st_mtime_ns, st.st_size
        except OSError:
            return None
    return stamp(DB_PATH), stamp(DB_PATH + '-wal')


def sess_get(sid):
    now = time.time()
    version = _db_version()
    with _lock:
        d = SESS.get(sid)
        if d and now - d.get('ts', 0) < SESS_TTL:
            if d.get('version') != version:
                d['facts'].clear()
                d.update(version=version, dirty=now)
            d['ts'] = now
            return d
        if len(SESS) > SESS_MAX:          # 简单清理，别无限长
            for k in sorted(SESS, key=lambda k: SESS[k].get('ts', 0))[:50]:
                SESS.pop(k, None)
        d = {'facts': {}, 'ts': now, 'version': version}
        SESS[sid] = d
        return d


def sess_add_fact(sid, key, label, digest, payload=None):
    d = sess_get(sid)
    d['facts'].pop(key, None)
    d['facts'][key] = {'label': label, 'digest': digest,
                       'payload': (payload or '')[:6000],
                       'abs': time.time(),
                       'ts': datetime.now().strftime('%H:%M')}
    if len(d['facts']) > 30:
        for k in list(d['facts'])[:-30]:
            d['facts'].pop(k, None)


def sess_mark_dirty(sid):
    """账本被改过：之前查到的数据可能过期，提示模型需要时重查。"""
    d = sess_get(sid)
    d['facts'].clear()
    d['dirty'] = time.time()
# ---------------------------------------------------------------- 模型能力
_VISION_HINT = re.compile(
    r'(vl\b|vl-|vision|4o\b|4\.1|omni|claude|gemini|internvl|llava|minicpm-v|'
    r'glm-4v|qwen.*vl|step-1v|moonshot-v1.*vision|flash)', re.I)


def vision_capable(model_or_cfg):
    """是否能把图片直接喂给模型。

    优先级：配置里显式写的 vision（设置页可勾选/实测）> 模型名猜测。
    模型名换代太快，猜错了用户可以在设置里手动勾上，不用改代码。
    """
    if isinstance(model_or_cfg, dict):
        cfg = model_or_cfg
        if cfg.get('vision') is not None:
            return bool(cfg['vision'])
        model = cfg.get('model')
    else:
        model = model_or_cfg
    return bool(_VISION_HINT.search(str(model or '')))


def _endpoint(base_url):
    u = (base_url or '').strip().rstrip('/')
    if not u:
        raise ValueError('未配置 API 地址（Base URL）')
    if u.endswith('/chat/completions'):
        return u
    return u + '/chat/completions'


def _headers(cfg):
    h = {'Content-Type': 'application/json', 'Accept': 'text/event-stream'}
    key = (cfg.get('api_key') or '').strip()
    if key:
        h['Authorization'] = 'Bearer ' + key
    return h


def _http_error(e, cfg):
    detail = ''
    try:
        detail = e.read().decode('utf-8', 'replace')[:600]
    except Exception:
        pass
    msg = f'接口返回 HTTP {e.code}'
    try:
        j = json.loads(detail)
        em = (j.get('error') or {}).get('message') or j.get('message')
        if em:
            msg += f'：{em}'
    except ValueError:
        if detail:
            msg += f'：{detail}'
    if e.code in (401, 403):
        msg += '（API Key 可能无效或无权限）'
    elif e.code == 404:
        msg += '（Base URL 或模型名可能不对，有的服务要带 /v1）'
    elif e.code == 429:
        msg += '（限流或余额不足）'
    return RuntimeError(msg)


def llm_stream(cfg, messages, tools=None):
    """OpenAI 兼容的流式调用。yield (kind, data)：
    think / text / tool / finish / usage
    """
    payload = {'model': cfg['model'], 'messages': messages,
               'temperature': float(cfg.get('temperature') or 0), 'stream': True}
    if tools:
        payload['tools'] = tools
        payload['tool_choice'] = 'auto'
    req = urllib.request.Request(
        _endpoint(cfg.get('base_url')),
        data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
        headers=_headers(cfg), method='POST')
    timeout = max(10, int(cfg.get('timeout') or 90))
    try:
        resp = open_model(req, timeout)
    except urllib.error.HTTPError as e:
        raise _http_error(e, cfg)
    except urllib.error.URLError as e:
        raise RuntimeError(f'连不上模型服务：{e.reason}。检查 Base URL、网络/代理；'
                           f'本地 Ollama 需先启动。')
    except TimeoutError:
        raise RuntimeError(f'模型响应超时（>{timeout}s）。')
    finished = False
    with resp:
        for raw in resp:
            line = raw.decode('utf-8', 'replace').strip()
            if not line or line.startswith(':') or not line.startswith('data:'):
                continue
            body = line[5:].strip()
            if body in ('[DONE]', 'DONE'):
                finished = True
                break
            try:
                j = json.loads(body)
            except ValueError as exc:
                raise RuntimeError('模型响应片段不完整，已停止本轮工具操作。') from exc
            if isinstance(j, dict) and j.get('error'):
                err = j['error']
                raise RuntimeError(str(err.get('message') if isinstance(err, dict)
                                       else err))
            if j.get('usage'):
                yield ('usage', j['usage'])
            for ch in j.get('choices') or []:
                d = ch.get('delta') or {}
                think = d.get('reasoning_content') or d.get('reasoning') or ''
                if think:
                    yield ('think', think)
                if d.get('content'):
                    yield ('text', d['content'])
                for tc in d.get('tool_calls') or []:
                    yield ('tool', tc)
                if ch.get('finish_reason'):
                    if ch['finish_reason'] in ('length', 'content_filter'):
                        raise RuntimeError('模型输出未完成，未执行本轮工具请求。')
                    finished = True
                    yield ('finish', ch['finish_reason'])
    if not finished:
        raise RuntimeError('模型响应意外中断，未执行本轮未完成的工具请求。')
# ---------------------------------------------------------------- 提示词组装
def load_system_template():
    p = os.path.join(BASE_DIR, 'prompts', 'agent_system.md')
    try:
        with open(p, 'r', encoding='utf-8') as f:
            return f.read()
    except OSError:
        return ('你是日记账 BI 系统的 AI 助手。所有金额、笔数必须来自工具，'
                '不得编造。今天是 {today}，默认公司 {company}。{extra}')


def facts_block(sid):
    d = sess_get(sid)
    facts = list(d['facts'].items())[-FACTS_IN_PROMPT:]
    lines = []
    if d.get('dirty'):
        lines.append('\n账本或页面范围已经变化。此前对话中的金额和笔数不可沿用，缺少最新依据时重新查询。')
    if facts:
        lines.append('\n## 本次会话的查询摘要（范围完全一致才可引用）')
        for _k, f in facts:
            lines.append(f"- [{f['ts']}] {f['digest']}")
        lines.append('这是摘要，不是完整清单。缺少流水编号、换公司、换期间或状态时必须重查。')
    return '\n'.join(lines)


def pending_block(sid):
    """把界面上待确认的草稿写进系统提示，模型才知道用户在对哪张卡片提意见。"""
    try:
        from agent_write import pending_list
        ps = pending_list(sid)
    except Exception:
        return ''
    if not ps:
        return ''
    lines = []
    for p in ps:
        items = p.get('items') or []
        it = items[0] if items else {}
        if p.get('kind') == 'update':
            chg = '；'.join(f"{c.get('label')} {c.get('from') or '空'}→{c.get('to')}"
                            for c in (it.get('changes') or [])[:4])
            lines.append(f"- 待确认修改 流水#{it.get('entry_id')}（{it.get('date')} "
                         f"{it.get('account_name')}）：{chg}")
        elif p.get('kind') == 'create':
            lines.append(f"- 待确认新增：{it.get('date')} {it.get('description') or ''} "
                         f"{it.get('debit') or it.get('credit') or 0:,.2f} "
                         f"{it.get('currency') or ''}")
        elif p.get('kind') in ('admin', 'merge'):
            lines.append(f"- 待确认：{p.get('title')} {p.get('impact') or ''}")
        elif p.get('kind') == 'delete':
            lines.append(f"- 待确认删除：{len(items)} 笔")
        else:
            lines.append(f"- 待确认批量导入：{len(items)} 行")
    return ('\n\n## 当前界面上还没确认的草稿\n' + '\n'.join(lines) +
            '\n用户对这些草稿不满意时会用「不对」「重新改」「换个说法」这类短句提意见。'
            '这种时候必须重新调用对应的 propose_* 工具生成新草稿（旧草稿会自动作废），'
            '不能只回复「已修改」。')


def perm_block(has_write=True):
    """把当前权限策略告诉模型，它才知道自己能不能直接落库。

    ``has_write`` 为 False 时说明这一轮没挂写工具（查询/加工轮次），
    要明确告诉模型这是「这一轮」的事，别升级成「我没有写权限」。
    """
    try:
        from agent_perm import allow_write_tools, describe
        txt = '\n\n## 你当前的权限\n' + describe()
        if allow_write_tools() and not has_write:
            txt += ('\n\n**本轮工具面**：这一轮按查询 / 加工处理，工具清单里只有读工具，'
                    '写入工具（propose_*、manage_* 等）这一轮没挂上——是轮次裁剪，'
                    '不是权限关闭。用户这时要求改账，就把要做的事复述一遍，'
                    '请他补一句带动作的话（如「删掉这两笔」「新增这两笔」）再执行；'
                    '**绝不要说「我没有写入通道 / 我永远改不了」**。')
        return txt
    except Exception:
        return ''


def skill_block():
    """已有技能只报 id / 名称 / 触发场景，步骤留在文件里，不占上下文。"""
    try:
        from agent_skill import block
        return block()
    except Exception:
        return ''


_RE_SLASH = re.compile(r'^\s*/([A-Za-z][A-Za-z0-9_.-]*)\s*([\s\S]*)$')


def expand_slash(text):
    """输入框里打 ``/技能id 后面跟一句话`` → 变成一句明确的指令。

    不发明新协议，只是把话说明白，让模型照常调 run_skill。这样斜杠命令和自然
    语言走同一条路，不引入第二套隐藏状态（也就不用维护「当前激活技能」）。
    返回 (改写后的文本, 命中的技能或 None)。
    """
    m = _RE_SLASH.match(text or '')
    if not m:
        return text, None
    key, rest = m.group(1), (m.group(2) or '').strip()
    try:
        import agent_skill as SK
        sk = SK.find(key)
    except Exception:
        sk = None
    if not sk:
        return text, None
    kind = sk.get('kind') or 'steps'
    tail = (f'用户后面还说：{rest}' if rest
            else '用户没附加说明，按技能默认方式执行；需要参数就先问。')
    new = (f'[用户用 /{sk["id"]} 调用了技能「{sk.get("name") or sk["id"]}」'
           f'（{"说明型" if kind == "guide" else "流程型"}）。'
           f'现在先调用 run_skill(id="{sk["id"]}")：'
           f'流程型直接汇报每步结果，说明型读完手册照做、需要跑脚本用 run_script。'
           f'{tail}]')
    return new, {'id': sk['id'], 'name': sk.get('name'), 'kind': kind}


def mcp_block():
    """已连接的 MCP 工具清单。只报名字，schema 走工具定义本身。"""
    try:
        from agent_mcp import status
        rows = [s for s in status()['servers'] if s.get('connected') and s.get('tools')]
    except Exception:
        return ''
    if not rows:
        return ''
    lines = ['', '## 外部 MCP 工具（名字以 mcp__ 开头）']
    for s in rows:
        names = '、'.join(t['name'] for t in s['tools'][:15])
        lines.append(f"- `{s['name']}`：{names}")
    lines.append('这些工具直接作用在外部系统上，本系统无法撤销，也不受「撤销这次」保护。'
                 '调用前先说你打算做什么；结果很长时只摘要点，不要把原文整段贴出来。')
    return '\n'.join(lines)


def habits_block(question=None):
    """用户交代过的长期偏好。放在 extra 最前面：优先级高于会话里的临时数据。"""
    try:
        from agent_memory import block as _b
        return _b(question) if question else _b()
    except Exception:
        return ''


def build_system(sid, company, att_block='', has_write=True, question=None, enabled=None):
    try:
        tmpl = load_system_template()
    except Exception:
        tmpl = ''
    if enabled is not None:
        from agent_planner import focused_prompt
        tmpl = focused_prompt(tmpl,enabled)
    extra = (habits_block(question) + (att_block or '') + perm_block(has_write)
             + facts_block(sid) + pending_block(sid)
             + (skill_block() if enabled is None or 'run_skill' in enabled else '')
             + (mcp_block() if enabled is None or any(k.startswith('mcp__') for k in enabled) else ''))
    out = tmpl.replace('{today}', date.today().isoformat())
    out = out.replace('{company}', company or '（未设置）')
    out = out.replace('{extra}', extra)
    return out


def compact_history(hist, keep=12, max_summary=8):
    """把超出窗口的老对话压成几行要点，而不是直接砍掉。

    原来只有 ``history[-12:]``：第 13 轮之前说的话全部蒸发，用户说「就按昨天
    那个口径」时模型一脸茫然。这里保留最近 keep 条原文，更早的每轮各压一行，
    脉络还在，token 不炸。
    """
    hs = [h for h in (hist or [])
          if h.get('role') in ('user', 'assistant') and h.get('content')]
    if len(hs) <= keep:
        return [{'role': h['role'], 'content': str(h['content'])[:4000]}
                for h in hs]
    head, tail = hs[:-keep], hs[-keep:]
    picked = head[-max_summary:]
    lines = []
    if len(head) > max_summary:
        lines.append(f'（更早还有 {len(head) - max_summary} 轮，已省略）')
    for h in picked:
        txt = re.sub(r'\s+', ' ', str(h['content'])).strip()
        txt = re.sub(r'!\[[^\]]*\]\([^)]*\)', '', txt)      # 去掉图片占位
        if h['role'] == 'user':
            lines.append('· 用户：' + txt[:70])
        else:
            lines.append('· 你答：' + txt[:90])
    out = [{'role': 'assistant',
            'content': '【前面聊过的要点】\n' + '\n'.join(lines) +
                       '\n（以上是摘要，具体数字一律以重新查询为准）'}]
    out += [{'role': h['role'], 'content': str(h['content'])[:4000]}
            for h in tail]
    return out


def build_user_content(text, atts, cfg, carried=None):
    """无附件返回 str；有附件返回多模态 parts。

    ``carried``：本轮没有重新上传、但从会话附件里补回来的图片 fid，
    提示词里要标清楚，别让模型误以为用户刚发了一张新图。
    """
    atts = atts or []
    if not atts:
        return text
    carried = set(carried or ())
    vision = vision_capable(cfg)
    parts = [{'type': 'text', 'text': text or '请看我上传的文件'}]
    for a in atts:
        kind = a.get('kind')
        name = a.get('name') or '附件'
        old = a.get('fid') in carried
        if kind == 'image':
            if vision and a.get('data_url'):
                parts.append({'type': 'image_url',
                              'image_url': {'url': a['data_url']}})
                tip = ('（这是用户此前上传的图片，本轮为他重新附上，'
                       '不是新文件）' if old else '')
                parts.append({'type': 'text',
                              'text': f"【图片：{name}】{tip}请先看清图里的关键字段再回答。"})
            else:
                parts.append({'type': 'text', 'text':
                              f"【图片：{name}】当前模型（{cfg.get('model')}）被判定为不支持读图，"
                              f"你只能看到文件名。请提醒用户：设置页勾选「模型支持读图」后重试，"
                              f"或换成 qwen-vl-max / gpt-4o / glm-4v 这类视觉模型。"})
        else:
            body = a.get('extract') or ''
            tip = ''
            if kind == 'sheet':
                tip = (f"\n（表格文件，fid={a.get('fid')}。要导进账本就直接调 "
                       f"import_file(fid=\"{a.get('fid')}\", account=...) ，"
                       f"不要凭预览逐条编，预览可能被截断）")
            parts.append({'type': 'text',
                          'text': f"【附件：{name}】fid={a.get('fid')}{tip}\n{body[:14000]}"})
    return parts


_ATT_KIND = {'image': '图片', 'sheet': '表格', 'doc': '文档'}
# 用户问「图 / 截图 / 那张回单」时，把最近一张图片补回本轮，别让模型只记得文件名
_RE_IMG_REF = re.compile(r'(图|截图|照片|图片|回单|票面|扫描|拍的|这张|那张|附件)')


def atts_block(session_atts, cur_atts=None):
    """把「本会话上传过的附件」写进系统提示。

    没有这块时：附件全文只在用户发它的那一轮出现在 user 消息里，
    下一轮历史里只剩一句「请看我上传的附件」，模型就开始装失忆
    （2026-12-09 用户反馈「过几轮就忘了附件」）。这里只放清单和摘要，
    全文仍靠 read_attachment 现读，避免每轮把几万字塞进上下文。
    """
    items = [a for a in (session_atts or []) if a.get('fid')]
    if not items:
        return ''
    cur = {a.get('fid') for a in (cur_atts or []) if a.get('fid')}
    lines = ['', '## 本会话上传过的附件（跨轮次有效）']
    for a in items[-12:]:
        kind = _ATT_KIND.get(a.get('kind'), '文件')
        try:
            size = f"{max(1, round((a.get('size') or 0) / 1024))}KB"
        except (TypeError, ValueError):
            size = ''
        meta = '、'.join(x for x in (kind, size) if x)
        tag = '（本轮上传）' if a.get('fid') in cur else ''
        pv = ''
        if a.get('kind') != 'image':
            pv = re.sub(r'\s+', ' ', str(a.get('preview') or a.get('extract') or ''))[:120]
        ts = str(a.get('ts') or '')[11:16]
        lines.append(f"- {ts + ' ' if ts else ''}{a.get('name') or '附件'}"
                     f"（{meta}，fid={a['fid']}）{tag}"
                     + (f"：{pv}…" if pv else ''))
    lines.append('这些文件用户已经给过你了，后续轮次仍然有效：**不要回答「你没上传过」'
                 '或让用户重新上传**。')
    lines.append('- 问文件里的具体行 / 金额 / 日期 / 某家公司：用 '
                 'read_attachment(fid="...", keyword="...") 读原文，别凭摘要和记忆编。')
    lines.append('- 表格要入账：用 import_file(fid="...", account=...)，预览可能被截断。')
    lines.append('- 图片只能看到「本轮上传」的那几张；早先的图片凭你当时的观察回答，'
                 '看不清细节再请用户补发。')
    return '\n'.join(lines)


def carry_images(text, atts, session_atts, cfg):
    """本轮没带图、但用户在说「图/截图/那张回单」：把最近一张图片补进本轮。

    图片没法通过工具回传，只能重新放进 user 消息里，所以限定「最近一张 + 有明确指代 + 视觉模型」。
    """
    atts = atts or []
    if any(a.get('kind') == 'image' for a in atts):
        return []
    if not vision_capable(cfg) or not _RE_IMG_REF.search(text or ''):
        return []
    for a in reversed(session_atts or []):
        if a.get('fid') in {x.get('fid') for x in atts}:
            continue
        if a.get('kind') != 'image':
            continue
        try:
            from agent_files import load_att
            full = load_att(a.get('fid'))
        except Exception:
            full = None
        return [full] if full and full.get('data_url') else []
    return []
# ---------------------------------------------------------------- 工具执行与摘要
def _fmt(v):
    try:
        return f'{float(v or 0):,.2f}'
    except (TypeError, ValueError):
        return str(v)


def digest_of(name, args, result):
    """把工具结果压成一句人类可读的摘要，存进会话事实供后续轮次复用。"""
    if not isinstance(result, dict) or result.get('error'):
        return ''
    try:
        if name == 'analyze_flows':
            return result['answer'].splitlines()[0][:200]
        if name in ('query_entries', 'aggregate_entries'):
            totals = '；'.join(
                f"{cur} 收 {_fmt(v['in'])} / 支 {_fmt(v['out'])}"
                for cur, v in (result.get('by_currency') or {}).items())
            where = ' '.join(f'{k}={v}' for k, v in args.items() if not k.startswith('__'))
            count = result['total'] if name == 'query_entries' else result['total']['count']
            return f"{TOOL_LABEL[name]}（{where[:240]}）：共 {count} 笔 {totals}"
        if name == 'compare_periods':
            seg = '；'.join(
                f"{c['currency']} 收入变动 {_fmt(c['delta_in'])}、支出变动 "
                f"{_fmt(c['delta_out'])}、净额变动 {_fmt(c['delta_net'])}"
                for c in (result.get('compare') or [])[:4])
            return f"两期对比（{result.get('period_a')} 对比 {result.get('period_b')}）：{seg}"
        if name == 'account_balance':
            return (f"{result.get('company')} · {result.get('account')}"
                    f"（{result.get('currency')}）截至 {result.get('as_of')}："
                    f"账面 {_fmt(result.get('balance'))}，"
                    f"实际可用 {_fmt(result.get('actual_balance'))}")
        if name == 'data_overview':
            e = result.get('entries') or {}
            names = '、'.join(c['name'] for c in (result.get('companies') or [])[:6])
            return (f"数据总览：{result.get('company_count')} 家公司（{names}），"
                    f"{result.get('account_count')} 个账户，{e.get('count')} 笔流水，"
                    f"区间 {e.get('date_min')}~{e.get('date_max')}，"
                    f"定期 {result.get('deposit_count')} 笔")
        if name == 'list_accounts':
            accs = result.get('accounts') or []
            seg = '；'.join(f"{a['company']}·{a['name']} #{a['account_id']} ({a['currency']}) {_fmt(a.get('actual_balance'))}"
                            for a in accs[:8])
            return f"账户 {len(accs)} 个，实际余额：{seg}"
        if name == 'company_summary':
            return f"公司汇总 {len(result.get('summaries') or [])} 家（仅记录查询次数，金额需重新获取）"
        if name == 'list_deposits':
            ds = result.get('deposits') or []
            seg = '；'.join(f"{d['company']} {_fmt(d['principal'])} {d['currency']} "
                            f"{d['end_date']} 剩 {d['days_to_maturity']} 天"
                            for d in ds[:5])
            return f"定期 {len(ds)} 笔：{seg}"
        if name == 'list_tags':
            ts = result.get('tags') or []
            return '标签：' + '、'.join(f"{t['name']}({t['n']})" for t in ts[:10])
        if name == 'list_cash_counts':
            return f"现金盘点 {result.get('count')} 张"
        if name in WRITE_NAMES:
            if result.get('error'):
                return ''
            if name=='create_print_record' and result.get('ok') and result.get('link'):
                return f"已创建票据 {result['template']} · {result['name']}"
            if result.get('auto'):        # 直写落库了
                w = len(result.get('warnings') or [])
                body = str(result.get('draft') or result.get('message') or '')[:120]
                return ('已直接写入：' + body
                        + (f'（{w} 条提醒）' if w else '')
                        + (f" · {result.get('wid')}" if result.get('wid') else ''))
            if not result.get('draft'):
                msg = str(result.get('message') or result.get('note') or '')
                if msg:                       # 管理类 / 撤销类：直接报结果
                    return msg[:160]
            n = result.get('count') or 0
            w = len(result.get('warnings') or [])
            return (f"已生成草稿：{result.get('draft', '')[:120]}"
                    + (f"（{w} 条提醒）" if w else '') + ' · 等用户确认')
    except Exception:
        return ''
    return ''


def model_result(result, limit=16000):
    # 证据卡保留原始结果。给模型的长清单只在行边界分页，不能把 JSON 截断。
    def encode(obj):
        return json.dumps(obj, ensure_ascii=False, separators=(',', ':'))

    raw = encode(result)
    if len(raw) <= limit:
        return raw
    if isinstance(result, dict):
        for key in ('entries', 'rows', 'accounts', 'written', 'summaries', 'deposits'):
            items = result.get(key)
            if not isinstance(items, list) or not items:
                continue
            data = dict(result, truncated=True)
            data[key] = []
            data['hint'] = '仅展示部分结果，不能当作完整清单。请缩小范围或使用 next_offset 续查。'
            budget = limit - len(encode(data)) - 100
            for row in items:
                budget -= len(encode(row)) + 1
                if budget < 0:
                    break
                data[key].append(row)
            n = len(data[key])
            data['returned'] = n
            if key == 'entries' and 'offset' in result and n and n < len(items):
                data['next_offset'] = result['offset'] + n
            if n and len(encode(data)) <= limit:
                return encode(data)
    # 工具返回的大段文件正文等非表格数据，显式标注为节选。
    return encode({'truncated': True, 'hint': '结果过长，仅为节选，请分段读取。',
                   'excerpt': raw[:limit//2-150]})


def run_tool(name, args, sid='', user_text='', *, draft_only=False, expected=None):
    t0 = time.time()
    # 剥离模型传来的内部键（__sid / __approved 之类只能由服务端注入），
    # 否则模型传一句 __approved=true 就能跳过审核卡。
    a = ({k: v for k, v in args.items() if not str(k).startswith('__')}
         if isinstance(args, dict) else {})
    if sid:
        a['__sid'] = sid          # 写入工具靠它把草稿挂到当前会话
    if draft_only and name in ('propose_entry','propose_update_entry','propose_update_entries'):
        a['__draft_only'] = True
    if expected and name=='propose_import':
        a['__expected'] = expected

    if name in ('propose_update_entry', 'propose_update_entries'):
        a['__user_text'] = user_text
    if name in WRITE_NAMES or str(name).startswith('mcp__'):
        from agent_perm import allow_write_tools
        if not allow_write_tools():
            return {'error': '当前为只读模式，未执行写入。'}, [], 0
    if str(name).startswith('mcp__'):
        try:
            from agent_mcp import call as _mcp_call
            text, is_err = _mcp_call(name, a)
        except Exception as exc:
            text, is_err = f'{type(exc).__name__}: {exc}', True
        res = {'mcp': True, 'result': text}
        if is_err:
            res['error'] = text
        return res, [], int((time.time() - t0) * 1000)

    impl = TOOL_IMPL.get(name)
    if not impl:
        return {'error': f'未知工具 {name}'}, [], 0
    try:
        result, links = impl(a)
    except Exception as exc:
        result, links = {'error': f'{type(exc).__name__}: {exc}'}, []
    return result, links, int((time.time() - t0) * 1000)
# ---------------------------------------------------------------- Agent 主循环
def _company_name():
    try:
        r = one('SELECT name FROM companies ORDER BY sort, id LIMIT 1')
        return r['name'] if r else ''
    except Exception:
        return ''


def _company_block(company_id=None):
    """系统提示词里的「公司与范围」段：用户当前选的公司 + 全部公司清单 + 跨公司规则。

    company_id 由前端随对话一起送上来（'all' 或数字），保证 agent 和界面看到的是同一家。
    """
    try:
        cs = rows('SELECT c.id, c.name, '
                  '(SELECT COUNT(*) FROM accounts a WHERE a.company_id=c.id) n '
                  'FROM companies c ORDER BY c.sort, c.id')
    except Exception:
        cs = []
    if not cs:
        return '账本里还没有公司。新增公司、账户请用 manage_company / manage_account。'
    raw = str(company_id if company_id is not None else '').strip()
    picked = None
    if raw and raw.lower() not in ('all', '全部', 'none', 'null', '0', 'undefined'):
        try:
            k = int(float(raw))
            picked = next((c for c in cs if c['id'] == k), None)
        except Exception:
            picked = next((c for c in cs if raw and raw in (c['name'] or '')), None)
        picked = picked or None
    lines = []
    if raw.lower() in ('all', '全部'):
        lines.append(f'用户当前在界面选的是「全部公司」（共 {len(cs)} 家）。'
                     '没提公司的问题按全部公司回答，可以做跨公司汇总和对比。')
    elif picked:
        lines.append(f'用户当前在界面选的是「{picked["name"]}」'
                     f'（company_id={picked["id"]}，{picked["n"]} 个账户）。'
                     '没提公司时，默认就是这家。')
    else:
        lines.append('用户没说明当前公司：任何涉及具体公司的操作，先问清是哪一家。')
    lines.append(f'账本共 {len(cs)} 家公司：')
    for i, c in enumerate(cs, 1):
        lines.append(f'{i}. {c["name"]}（company_id={c["id"]}，{c["n"]} 个账户）')
    lines.append('跨公司规则（重要）：')
    lines.append('- 查询默认当前公司；日记账页未指定时按当前账户。查整家公司传 scope=company，跨公司传 scope=all。用户点名别家公司就直接查那家，'
                 '不需要用户先切换界面，也不要说「请先切换到某公司」。')
    lines.append('- 跨公司比较/汇总：用 data_overview 或 aggregate_entries（scope=all，不传 company_id 和 account_id）'
                 '一次算完，不要拆成多次单公司查询再加总。')
    lines.append('- 写入（记一笔、改流水、建定期、盘点、改账户）：必须落到具体账户。'
                 '用户没说公司时按当前公司；当前是「全部公司」、或同名账户在多家公司都有时，'
                 '必须先问清楚是哪一家，绝不能猜一个写进去。')
    lines.append('- 写入前说清「公司 + 账户 + 金额 + 日期」，让用户一眼能核对。')
    return '\n'.join(lines)


def _typewriter(s):
    step = 14
    for i in range(0, len(s), step):
        yield s[i:i + step]
        time.sleep(0.008)


def run_agent_stream(cfg, sid, history, text, atts=None, company_id=None,
                     force_agent=False, session_atts=None, page=None, task=None, model_call=None):
    """yield 事件 dict；由 SSE 层序列化。"""
    t0 = time.time()
    atts = atts or []
    session_atts = session_atts or []
    user_text = text
    # 仅此开关回退到原有路由、工具池、生成循环，继续使用同一权限/审核层。
    planned = os.environ.get('JOURNAL_AGENT_LEGACY') != '1'
    coverage = cognition = None
    batch = []
    receipts = []
    created_tickets = []
    settlements = []
    wrote = False
    try:
        if planned:
            import agent_planner as planner
            import agent_booking as booking
            import agent_intent as intent
            import agent_review as review
        d = sess_get(sid)
        scope = json.dumps([company_id, page, date.today().isoformat()], sort_keys=True, ensure_ascii=False)
        if 'scope' in d and d['scope'] != scope:
            sess_mark_dirty(sid)
            d.pop('match_account',None)
            d.pop('flow_plans',None)
            d.pop('last_flow',None)
        d['scope'] = scope
        try:
            from agent_write import has_pending as _has_pending
            pending = _has_pending(sid)
        except Exception:
            pending = False
        # 会话事实缓存只在内存里，重启服务就没了；但前端会把历史一起带上来，
        # 有历史就算「有上下文」，不然重启后用户再说一句「确认」又被判成
        # 「基于已有结果」，写工具照样摘掉（2026-11-23 就是这么踩到的）。
        # 显式控制消息在任何工具/模型之前消费；历史、附件或共享默认会话不能确认。
        wf_on = planned and os.environ.get('JOURNAL_AGENT_WORKFLOW','1')!='0' and os.environ.get('JOURNAL_AGENT_COGNITION','1')!='0'
        if wf_on:
            import agent_workflow as wf
        valid_session = bool(sid and sid!='default')
        if planned:
            booking_key = booking.scope(company_id,page)
            booking_enabled = valid_session and not (atts or pending or force_agent)
            if not booking_enabled:
                d.pop('booking',None)
        chosen = None
        control = text.strip().startswith(('确认只读方案','取消只读方案'))
        if wf_on and valid_session:
            message, chosen = wf.take(d,text,scope)
        else:
            message = '只读工作流已停用或缺少独立会话，请在当前会话重新生成。' if control else ''
        if control and (atts or force_agent or pending):
            message,chosen='本轮包含附件、草稿或技能指令，没有执行只读方案。',None
        if wf_on and valid_session and not control and not (atts or force_agent or pending):
            feedback=wf.case_command(user_text,DATA_DIR,d,scope)
            if feedback is not None:message=feedback
        if message or chosen:
            yield {'t':'route','mode':'agent','label':'复核只读方案','tools':[]}
            if chosen:
                import agent as ledger
                import desk_context
                # 每次执行重新校验工具目录、当下权限和账户归属，不信任历史/旧授权。
                caps=wf.catalog(pick_tools(set(wf.ACTIONS),False),WRITE_NAMES)
                def owner(aid):
                    row=one('SELECT company_id FROM accounts WHERE id=?',(aid,))
                    return row['company_id'] if row else None
                with ledger.read_snapshot():
                    chosen=wf.validate(chosen,caps,page,company_id,owner)
                    def read_node(name,args):
                        result=run_tool(name,args,sid,user_text)[0]
                        return wf.verify_identity(name,args,result,lambda aid: one(
                            'SELECT id,company_id,name,currency,account_no FROM accounts WHERE id=?',(aid,)))
                    message, proof, metrics=wf.execute(chosen,read_node,
                        task.checkpoint if task else None)
                caps_used=wf.case_caps(chosen)
                schema_attempt=d.pop('_wf_schema_attempt',None)
                if schema_attempt and schema_attempt[0]==user_text.strip().lower().removeprefix('确认只读方案').strip(' 。!！') and not metrics['errors']:
                    wf.case_record(DATA_DIR,d,scope,page,company_id,caps_used,'schema',True,schema_attempt[1])
                for problem in metrics['issues']:
                    ev=wf.case_record(DATA_DIR,d,scope,page,company_id,caps_used,problem)
                    if problem=='tool' and metrics['recovered'] and not metrics['errors']:
                        wf.case_record(DATA_DIR,d,scope,page,company_id,caps_used,'tool',True,ev)
                for name,args,result in proof:
                    yield {'t':'evidence','card':desk_context.evidence(name,args,result)}
            yield {'t':'text','d':message}
            yield {'t':'done','ms':int((time.time()-t0)*1000),'turns':0,'usage':{'total_tokens':0}}
            return
        has_ctx = bool(d['facts']) or bool(history)
        route = route_intent(text, has_ctx, bool(atts), pending)
        # 斜杠调用技能时直接用 agent 模式：要跑脚本、要读说明，
        # 被意图正则判成「基于已有结果」就只剩几个只读工具，等于没调起来。
        if force_agent and not route.get('limited') and route.get('label') != '只读查询':
            route = {'mode': 'agent', 'tools': [], 'slash': True}
        plan = tools = None
        if planned:
            prior = planner.recall(d, history)
            previous_account = d.pop('match_account',None) if valid_session else None
            if not force_agent:
                intent.specialize(route,user_text,history,atts,previous_account)
            if previous_account and route.get('keep_match'):
                d['match_account'] = previous_account
            if route.get('intent') in ('ticket','batch','example','match'):
                booking_enabled = False
                d.pop('booking',None)
            if route.get('intent')=='match' and route['mode']!='direct':
                import agent_matching
                import desk_context
                yield {'t':'route','mode':'agent','label':route['label'],'tools':['核对流水']}
                yield {'t':'phase','name':route['label']}
                try:
                    answer, proof, draft, aid = agent_matching.run(user_text,sid,page,company_id,
                        previous_account if route.get('resume_match') else None,task.checkpoint if task else None)
                    if valid_session and not agent_matching._PATTERN.fullmatch(user_text.strip()):
                        d['match_account'] = aid
                    for name,args,result in proof:
                        yield {'t':'evidence','card':desk_context.evidence(name,args,result)}
                    if draft:
                        yield {'t':'proposal','proposal':draft}
                except ValueError as exc:
                    answer = str(exc)
                yield {'t':'text','d':answer}
                yield {'t':'done','ms':int((time.time()-t0)*1000),'turns':0,'usage':{'total_tokens':0}}
                return
            active = booking.advance(d,booking_key,user_text,history,route) if booking_enabled else None
            plan = planner.prepare(user_text,route,page,company_id,prior,atts,pending,history,force_agent,active)
            d.pop('last_flow',None)
            from agent_cognition import enabled
            if enabled() and route['mode']!='direct':
                import agent_cognition as cognition
                batch = cognition.compile_batch(user_text,page,company_id,atts,pending,force_agent)
                coverage = cognition.augment(user_text,plan,route,atts,pending,force_agent,page,company_id)
                if batch:
                    route.update(mode='agent',label=f'分项核对 {len(batch)} 个查询',read_only=True,write=False)
                    plan.can_write = False
                    plan.names = {'query_entries'}
            if route['mode']!='direct':
                tools = pick_tools(plan.names, plan.can_write)
                if plan.names is not None:
                    tools = [t for t in tools if t['function']['name'] in plan.names]
                    if 'analyze_flows' in plan.names:
                        tools.append(planner.model_tool())
                    route['tools'] = [t['function']['name'] for t in tools]
        generic = (wf_on and plan and (not plan.can_write or wf.explicit_read(user_text)) and not atts and not pending and not force_agent
                   and route['mode']!='direct' and not plan.local and not batch and
                   wf.explicit_read(user_text))
        if generic:
            yield {'t':'route','mode':'agent','label':'编制并验证只读方案','tools':[]}
            if valid_session:
                cap=wf.catalog(pick_tools(set(wf.ACTIONS),False),WRITE_NAMES)
                def owner(aid):
                    row=one('SELECT company_id FROM accounts WHERE id=?',(aid,))
                    return row['company_id'] if row else None
                msg,usage,turns,repaired=wf.propose(cfg,user_text,cap,d,scope,page,company_id,owner,
                        model_call or llm_stream, task.checkpoint if task else None)
                saved=d.get('_read_workflow')
                if saved:
                    from agent_casebook import Casebook
                    caps_used=wf.case_caps(saved[3])
                    d.pop('_wf_schema_attempt',None)
                    if repaired:
                        event=wf.case_record(DATA_DIR,d,scope,page,company_id,caps_used,'schema')
                        d['_wf_schema_attempt']=(saved[0],event)
                    hints=Casebook(DATA_DIR).hints(wf.case_scope(page,company_id),caps_used)
                    if hints:msg+='\n已验证或手工采纳的复核重点：'+' '.join(hints)
                elif turns==2:
                    wf.case_record(DATA_DIR,d,scope,page,company_id,['report'],'schema')
            else:
                msg,usage,turns='请先打开独立会话，再创建可确认的只读方案。',{'total_tokens':0},0
            yield {'t':'text','d':msg}
            yield {'t':'done','ms':int((time.time()-t0)*1000),'turns':turns,'usage':usage}
            return
        yield {'t': 'route', 'mode': route['mode'],
               'label': (route.get('label') or
                         ('看图并核对账目' if atts else
                          {'direct': '直接回答', 'context': '基于已有结果',
                           'agent': '需要查数据'}.get(route['mode'], ''))),
               'tools': [TOOL_LABEL.get(x, x) for x in (route.get('tools') or [])
                         if x != 'show_links']}

        if route['mode'] == 'direct':
            for chunk in _typewriter(route['reply']):
                yield {'t': 'text', 'd': chunk}
            yield {'t': 'done', 'model': cfg.get('model'),
                   'ms': int((time.time() - t0) * 1000), 'turns': 0,
                   'usage': {'total_tokens': 0}}
            return

        import desk_context
        if task:
            task.checkpoint()
        local = []
        if batch:
            answer, local = cognition.execute_batch(batch, task.checkpoint if task else None)
        elif plan and plan.booking and plan.booking['status']:
            answer, local = booking.booking_status(plan.booking,page,company_id)
        elif plan and plan.local:
            answer, local = planner.execute(plan.local, task.checkpoint if task else None)
            if task:
                task.checkpoint()
            planner.remember(d, plan.local, answer)
        else:
            quick = None if atts or force_agent else desk_context.quick_read(user_text, page, company_id)
            if quick:
                name, args, result, answer = quick
                local = [(name,args,result)]
        if local or (plan and plan.booking and plan.booking['status']):
            for name,args,result in local:
                key = name + '|' + json.dumps(args, sort_keys=True)
                sess_add_fact(sid, key, TOOL_LABEL[name], digest_of(name, args, result) or answer,
                              model_result(result, limit=4000))
                yield {'t': 'evidence', 'card': desk_context.evidence(name, args, result)}
            yield {'t': 'text', 'd': answer}
            yield {'t': 'done', 'ms': int((time.time() - t0) * 1000), 'turns': 0,
                   'usage': {'total_tokens': 0}}
            return

        # 明确查询只下发查询工具，执行时再按本轮清单核对。
        can_write = route['mode'] == 'agent' and not route.get('read_only')
        if tools is None:
            tools = pick_tools(None, can_write)
        optional_caps={}
        if wf_on and valid_session and plan and plan.needs_data and not (plan.can_write or force_agent or pending or atts):
            optional_caps=wf.catalog(pick_tools(set(wf.ACTIONS),False),WRITE_NAMES)
            if optional_caps:
                tools=list(tools)+[wf.schema(optional_caps)]
        goals, observed = [], set()
        draft_allowed = False
        draft_only = route.get('intent')=='example'
        if (planned and not (plan.can_write or plan.booking or force_agent or _RE_HABIT.search(user_text))
                and route.get('intent') in ('read','open')):
            from agent_perm import allow_write_tools
            draft_allowed = bool(route['intent']=='open' and booking_enabled
                                 and booking.may_begin(user_text) and allow_write_tools()
                                 and not re.search(r'不对|记错|算错|错了|确认|继续|[？?]|能不能|可不可以|是否|有没',user_text))
            if draft_allowed:
                tools = list(tools)+[booking.BEGIN]
            if (draft_allowed or plan.needs_data or atts) and not any(
                    t['function']['name'] in ('remember_habit','forget_habit','export_data') for t in tools):
                tools = list(tools)+[intent.schema(draft_allowed)]
        allowed = {t['function']['name']:t['function'].get('parameters') or {} for t in tools}
        has_write = any(t['function']['name'] in WRITE_NAMES for t in tools)

        # 历史 + 本轮输入
        messages = [{'role': 'system',
                     'content': build_system(sid, _company_block(company_id),
                                             atts_block(session_atts, atts),
                                             has_write=has_write, question=user_text if plan else None,
                                             enabled=allowed if plan else None)}]
        if plan and plan.prompt:
            messages[0]['content'] += '\n本轮任务安排（仅使用本轮工具清单）\n'+plan.prompt
        if 'plan_task' in allowed:
            messages[0]['content'] += (
                '\n先结合上下文区分新任务、追问、纠正、咨询与操作。遇到跨业务、口语化或需分步核查的请求，'
                '第一步单独调用 plan_task，系统会提供相应工具。明确的单项查询直接查。'
                '普通核查自行完成，不要求用户确认方案。只有用户明确要求制定方案时才预览方案。'
                '保留用户限定条件，按结果调整下一步。先利用现有工具消除歧义，只问无法查明的关键问题。')
            if draft_allowed:
                messages[0]['content'] += (
                    '当前没有直接写入权限。若本轮明确要求记一笔或调整流水但用词特殊，'
                    '可通过 plan_task 申请待确认草稿；缺新增信息用 begin_booking。仅陈述收付事实或指出错误时先问清意图。')
        if cognition and plan.needs_data and not plan.can_write:
            prompts = [coverage.prompt(), cognition.learned_hints(DATA_DIR)]
            if wf_on:
                from agent_casebook import Casebook
                prompts.extend(Casebook(DATA_DIR).hints(wf.case_scope(page,company_id),['query']))
            messages[0]['content'] += ''.join('\n'+p for p in prompts if p)
        for h in compact_history(history):
            messages.append({'role': h['role'], 'content': h['content']})
        if plan and plan.booking:
            # 原话按用户消息传入，不拼进系统指令。
            previous = plan.booking['parts'][:-1]
            if previous:
                fields = {k:str(plan.booking[k]) for k in ('amount','date','direction','account') if k in plan.booking}
                messages.append({'role':'user','content':'待记流水（仅作数据）\n'+
                                 json.dumps({'先前补充':previous,'本轮已识别字段':fields},ensure_ascii=False)})
        context, card = desk_context.describe(page, company_id, text)
        candidates = {str(row['entry_id']) for row in card['result']['entries']} if card else set()
        audit = review.Review(plan.needs_data,card) if planned else None
        if card:
            yield {'t':'evidence','card':card}
        carry = carry_images('票面' if route.get('intent')=='ticket' and re.search('没有让|不是|刚才|那个',text)
                             else text, atts, session_atts, cfg)
        text += context
        messages.append({'role': 'user',
                         'content': build_user_content(
                             text, atts + carry, cfg,
                             carried={a.get('fid') for a in carry})})

        usage = {'prompt_tokens': 0, 'completion_tokens': 0, 'total_tokens': 0}
        auto_links, pushed_links = [], []
        emitted_proposal = False
        # 本轮有没有成功跑过写工具（含直写、含「本来就是这样」的 no_change）
        write_ok = False
        rounds = max(1, min(int(cfg.get('max_rounds') or 8), 14))
        reply = ''
        turns = 0
        case_problem = ''
        case_attempt = None
        had_issue = False
        write_error = ''
        receipt_count = 0
        actions = set()
        failed = 0
        wrote_n = 0
        # 同一次用户请求内，模型下一轮重发同一笔写入时复用第一次的结果。
        write_cache = {}
        failed_reads = set()

        for turn in range(rounds):
            if task: task.checkpoint()
            if planned and turn==1:
                # 计划工具只用于起步，查到账本后继续查证，避免迟到的计划打断已完成的工作。
                tools = [t for t in tools if t['function']['name'] not in ('plan_task','propose_read_workflow')]
                allowed.pop('plan_task',None)
                allowed.pop('propose_read_workflow',None)
                optional_caps = {}
            turns = turn + 1
            turn_cache = {}
            yield {'t': 'phase', 'name': (route.get('label') or '理解请求') if turn == 0 else
                   ('核对结果并整理答复' if goals and all(intent.GOALS[g][1] & observed for g in goals)
                    else '继续分析')}
            calls = {}
            turn_text = ''
            for kind, val in (model_call or llm_stream)(cfg, messages, tools):
                if task: task.checkpoint()
                # 只向前端发送最终答复，避免把工具调用前的承诺显示成结果。
                if kind == 'text':
                    turn_text += val
                elif kind == 'tool':
                    i = val.get('index', 0)
                    slot = calls.setdefault(i, {'id': '', 'name': '', 'args': ''})
                    if val.get('id'):
                        slot['id'] = val['id']
                    fn = val.get('function') or {}
                    if fn.get('name'):
                        slot['name'] += fn['name']
                    if fn.get('arguments'):
                        slot['args'] += fn['arguments']
                elif kind == 'usage':
                    for k in usage:
                        try:
                            usage[k] += int(val.get(k) or 0)
                        except (TypeError, ValueError, AttributeError):
                            pass
            if 'plan_task' in allowed and any(c['name']=='plan_task' for c in calls.values()):
                try:
                    if turn or len(calls)!=1:
                        raise ValueError
                    call = next(iter(calls.values()))
                    goals = intent.parse(call['args'], user_text, draft_allowed)
                except (ValueError, TypeError, RecursionError):
                    reply = '没有执行操作。请明确要核对的内容，或说明要新增还是修改流水。'
                    break
                labels = [intent.GOALS[g][0] for g in goals]
                draft_only = goals[-1] in intent.DRAFTS
                names = planner.READ | {'analyze_flows'} | set().union(*(intent.GOALS[g][1] for g in goals))
                tools = [t for t in pick_tools(names,draft_only) if t['function']['name'] in names]
                tools.append(planner.model_tool())
                allowed = {t['function']['name']:t['function']['parameters'] for t in tools}
                if draft_only and not allowed.keys() & WRITE_NAMES:
                    reply = '当前为只读模式，未起草或写入流水。'
                    break
                audit.needs_data = not draft_only
                # 保留同一次工具对话。任务目标只来自白名单，用户引文不提升为系统指令。
                cid = call['id'] or 'task_0'
                messages.append({'role':'assistant','content':'','tool_calls':[{
                    'id':cid,'type':'function','function':{'name':'plan_task','arguments':call['args']}}]})
                messages.append({'role':'tool','tool_call_id':cid,'content':
                    '计划已接收，尚未执行。请逐项核实：'+'、'.join(labels)+
                    ('。仅可出一张待确认草稿，必须核对原始指令、范围和对象。' if draft_only else '。只读。')})
                yield {'t':'plan','steps':labels,'checked':[]}
                continue
            if 'begin_booking' in allowed and any(c['name']=='begin_booking' for c in calls.values()):
                try:
                    if len(calls)!=1 or wrote or emitted_proposal or write_ok:
                        raise ValueError('不得混用')
                    reply=booking.begin(d,booking_key,user_text,json.loads(next(iter(calls.values()))['args']))
                except (ValueError,TypeError,RecursionError):
                    reply='没有启动新的记账任务，请说明要记录哪一笔。'
                break
            # 非预设自然语言也可以提出 DAG。不与普通工具混在同一轮，不能先查后伪称“尚未查询”。
            if optional_caps and any(c['name']=='propose_read_workflow' for c in calls.values()):
                if turn!=0 or len(calls)!=1:
                    reply='本轮没有执行所提方案。请单独提出只读方案，不要与已执行的工具混用。'
                else:
                    try:
                        c=next(iter(calls.values()))
                        def owner(aid):
                            row=one('SELECT company_id FROM accounts WHERE id=?',(aid,))
                            return row['company_id'] if row else None
                        spec=wf.validate(wf.parse(c['args']),optional_caps,page,company_id,owner)
                        reply=wf.preview(d,spec,scope)
                    except (ValueError,TypeError,OverflowError,RecursionError):
                        reply='方案结构、范围或依赖未通过核验，没有执行。可要求制定只读方案后重新核对。'
                yield {'t':'text','d':reply}
                yield {'t':'done','ms':int((time.time()-t0)*1000),'turns':turns,'usage':usage}
                return
            if not calls:
                reply = turn_text.strip()
                if (route.get('intent')=='ticket' and not (write_ok or emitted_proposal or had_issue)
                        and 'create_print_record' in allowed and not audit.corrected and turn+1<rounds
                        and not atts and not carry and re.fullmatch(
                            r'(?:请|帮我|请帮我|你能去)?(?:在)?(?:新?建一[个张])?[\w（）()]{0,12}汇款单的?(?:新?建一[个张])?记录吗?[？?。]*',user_text)):
                    audit.corrected = True
                    messages.extend([{'role':'assistant','content':reply or '尚未建单'},
                        {'role':'user','content':'系统核对：只要求新建一条空白记录，模板明确时直接调用 create_print_record。不要虚构收款信息。'}])
                    continue
                category, independent = coverage.check(reply) if coverage and plan.needs_data else ('','')
                missing = [intent.GOALS[g][0] for g in goals if not intent.GOALS[g][1] & observed]
                if missing and not draft_only and not re.search(r'[？?]|请(?:提供|指定|补充|确认)',reply):
                    category, independent = 'coverage', '还缺少以下步骤的依据：'+'、'.join(missing)+'。'
                proven = coverage.verified_answer() if coverage and plan.needs_data and not (wrote or emitted_proposal or had_issue) else ''
                if proven and not missing and not draft_only:
                    reply=proven
                elif audit and audit.verified and not independent and audit.queries==1 and len(goals)<=1 and not (wrote or emitted_proposal or had_issue):
                    reply = audit.verified
                elif audit:
                    reason = independent or audit.check_answer(reply)
                    if reason:
                        if wf_on and not plan.can_write and not audit.corrected:
                            case_problem=category or ('number' if audit.checked else 'missing')
                            case_attempt=wf.case_record(DATA_DIR,d,scope,page,company_id,['query'],case_problem)
                        if cognition and not audit.corrected and not plan.can_write:
                            cognition.note_failure(DATA_DIR,category or ('number' if audit.checked else 'missing'))
                        if not audit.corrected and not wrote and not emitted_proposal and turn+1 < rounds:
                            # 只读任务至多一次回到查证环节，纠错不能升级为写操作。
                            audit.corrected = True
                            yield {'t':'phase','name':'核对查询结果'}
                            messages.extend([{'role':'assistant','content':reply or '待核实'},
                                             {'role':'user','content':'系统校验提醒（没有新授权）：'+reason}])
                            reply = ''
                            continue
                        reply = (independent+'本轮不能给出完整结论。' if independent else
                                 '数字与查询依据不一致，暂不报数。请展开依据核对。'
                                 if audit.checked else '本轮没有取得可靠的账本数据，请核对查询范围。')
                if (wf_on and case_problem and audit and audit.checked and not independent and not audit.check_answer(reply)
                        and (proven or (turn_text.strip()==reply and '?' not in reply and '？' not in reply
                            and re.search(r'(?:MOP|CNY|HKD|USD|EUR|GBP|JPY|余额|合计|支出|收入)\s*[+-]?[\d,]+|\d+\s*笔',reply,re.I)))
                        and not (plan.can_write or wrote or had_issue)):
                    wf.case_record(DATA_DIR,d,scope,page,company_id,['query'],case_problem,True,case_attempt)
                yield {'t': 'phase', 'name': ''}
                break
            ordered = [calls[k] for k in sorted(calls)]
            for i, call in enumerate(ordered):
                call['id'] = call['id'] or f'call_{turn}_{i}'
            messages.append({
                'role': 'assistant', 'content': turn_text or '',
                'tool_calls': [{'id': c['id'], 'type': 'function',
                                'function': {'name': c['name'], 'arguments': c['args'] or '{}'}}
                               for i, c in enumerate(ordered)]})
            repeated_failure = False
            for i, c in enumerate(ordered):
                name = c['name']
                invalid = ''
                cargs = {}
                try:
                    parsed = json.loads(c['args'] or '{}')
                    if not isinstance(parsed, dict):
                        raise ValueError('参数必须是 JSON 对象')
                    if name not in allowed:
                        raise ValueError('本轮未开放此工具，请按用户要求使用本轮允许的工具')
                    if route.get('intent')=='ticket' and name=='create_print_record' and (write_ok or emitted_proposal):
                        raise ValueError('已处理新建票据请求，请勿重复创建。')
                    if draft_only and name in WRITE_NAMES:
                        if name in ('propose_update_entry','propose_update_entries'):
                            intent.check_edit(parsed,candidates)
                        if emitted_proposal or len(ordered)!=1:
                            raise ValueError('草稿必须单独提交，每次只能起草一张。')
                        if any(not intent.GOALS[g][1] & observed for g in goals[:-1]):
                            raise ValueError('请先完成计划中的核对。')
                    if route.get('expected') and name=='propose_import':
                        if emitted_proposal or len(ordered)!=1:
                            raise ValueError('整批只可提交一次，请先核对已有草稿。')
                        if not isinstance(parsed.get('entries'),list) or len(parsed['entries'])!=route['expected']:
                            raise ValueError(f"用户要求 {route['expected']} 笔，请重读附件，未识别的项目必须明确指出，不能凑数。")
                    if planned:
                        parsed = {k:v for k,v in parsed.items() if not k.startswith('__')}
                        review.check_args(name,parsed,allowed[name])
                        if name=='propose_entry' and plan.booking:
                            booking.check_booking(plan.booking,parsed,wrote or emitted_proposal,company_id,page)
                    binding = 'query_entries' if name=='analyze_flows' else name
                    cargs = desk_context.bind_scope(binding, parsed, page, company_id, user_text)
                    cargs = desk_context.query_defaults(binding, cargs, page, user_text)
                    if planned:
                        cargs = planner.constrain_period(binding, cargs, user_text)
                except (ValueError, TypeError) as exc:
                    invalid = f'未执行 {name}，请更正参数后重试：{exc}'
                cid = c['id']
                yield {'t': 'tool', 'state': 'start', 'id': cid, 'name': name,
                       'label': TOOL_LABEL.get(name, name)}
                ck = (review.operation_key(name,cargs) if planned else
                      name + '|' + json.dumps(cargs, sort_keys=True,ensure_ascii=False))
                cached = not invalid and (ck in write_cache or ck in turn_cache)
                if invalid:
                    result, links, ms, ui = {'error': invalid}, [], 0, None
                elif cached:
                    result, links, ms, ui = write_cache.get(ck) or turn_cache[ck]
                    if ck in write_cache:
                        result = dict(result, reused=True, note='本次请求已处理相同操作，复用原结果，未再次执行。')
                        ui = None
                else:
                    if task: task.checkpoint()
                    if name=='analyze_flows' and planned:
                        started = time.monotonic()
                        links,ui = [],None
                        try:
                            flow = planner.model_plan(cargs)
                            verified, sources = planner.execute(flow, task.checkpoint if task else None)
                            if task:
                                task.checkpoint()
                            for tool,args,data in sources:
                                audit.observe(tool,data)
                                yield {'t':'evidence','card':desk_context.evidence(tool,args,data)}
                            result = {'answer':verified,'note':'已按相同口径核对两期及排名，直接引用结果。'}
                            audit.flow_plan = flow
                            audit.verified = verified
                        except (ValueError,TypeError) as exc:
                            result = {'error':str(exc)}
                        ms = int((time.monotonic()-started)*1000)
                    else:
                        result, links, ms = run_tool(name, cargs, sid, user_text,
                            draft_only=draft_only or bool(plan and plan.booking and plan.booking.get('semantic')),
                            expected=route.get('expected'))
                        ui = result.pop('__ui', None) if isinstance(result, dict) else None
                        if name in WRITE_NAMES and isinstance(result,dict) and not result.get('error'):
                            d.pop('booking',None)
                        if planned and name=='query_entries' and not result.get('error'):
                            try:
                                review.check_flow(cargs,result)
                            except review.InconsistentResult as exc:
                                result,links = {'error':str(exc)},[]
                    if name in WRITE_NAMES:
                        if isinstance(result, dict) and not result.get('error'):
                            turn_cache.clear()
                            if (planned or result.get('pid') or result.get('wid') or result.get('auto')
                                    or (ui and ui.get('events'))):
                                write_cache[ck] = (result, links, ms, ui)
                    else:
                        turn_cache[ck] = (result, links, ms, ui)
                ok = not (isinstance(result, dict) and result.get('error'))
                if ok and name=='query_entries':
                    candidates.update(str(row['entry_id']) for row in result.get('entries',[]))
                if audit and not cached:
                    if ok:
                        audit.observe(name,result)
                        if coverage:
                            coverage.observe(name,cargs,result)
                        if name in review.FLOW_TOOLS:
                            audit.queries += 1
                        if name=='query_entries' and cargs.get('date_from') and cargs.get('date_to'):
                            try:
                                audit.flow_plan = planner.model_plan({k:v for k,v in cargs.items() if k in planner.FILTERS})
                            except (ValueError,TypeError):
                                pass  # 旧工具接受的别名不作为追问条件
                        if name in WRITE_NAMES and result.get('no_change'):
                            audit.no_change = result.get('message') or '已是目标状态，无需修改。'
                    else:
                        audit.last_error = str(result['error'])
                        if name in WRITE_NAMES:
                            audit.write_errors.append(audit.last_error)
                        elif plan.needs_data:
                            failure = (ck,invalid,c['args'] if invalid else '')
                            repeated_failure |= failure in failed_reads
                            failed_reads.add(failure)
                summary = digest_of(name, cargs, result) or (
                    '出错了：' + str(result.get('error'))[:120] if not ok else '完成')
                yield {'t': 'tool', 'state': 'end', 'id': cid, 'name': name,
                       'label': TOOL_LABEL.get(name, name), 'ms': ms,
                       'ok': ok, 'summary': summary[:300], 'cached': cached}
                if (goals and ok and not cached and name not in observed and not result.get('auto_error')
                        and any(name in intent.GOALS[g][1] for g in goals)):
                    observed.add(name)
                    yield {'t':'plan','steps':labels,
                           'checked':[i for i,g in enumerate(goals) if intent.GOALS[g][1] & observed]}
                if ok and name in ('query_entries','account_balance','company_summary','aggregate_entries','compare_periods',
                                   'data_overview','list_deposits','list_cash_counts','list_reminders'):
                    yield {'t':'evidence','card':desk_context.evidence(name,cargs,result)}
                if not ok or (isinstance(result, dict) and (
                        result.get('auto_error') or result.get('fails') or
                        (result.get('warnings') and not (ui and ui.get('receipt'))))):
                    had_issue = True
                if name in WRITE_NAMES and isinstance(result, dict):
                    write_error = str(result.get('auto_error') or result.get('error') or '')[:200]
                events = (ui or {}).get('events', [ui] if ui else [])
                for event in events:
                    if event.get('receipt'):
                        card = event['receipt']
                        receipt_count += len(card['items'])
                        failed += card['result'].get('failed', 0)
                        actions.add(card['kind'])
                        receipts.append(f"已写入 {len(card['items'])} 笔")
                        wrote = True
                        yield {'t': 'receipt', 'card': card}
                    if event.get('proposal'):
                        emitted_proposal = True
                        yield {'t': 'proposal', **event}
                if name == 'undo_write' and ok and not cached:
                    yield {'t': 'undone', 'wid': result['wid']}
                if name=='create_print_record' and ok and not cached and links:
                    created_tickets.extend(links)
                bucket = pushed_links if name == 'show_links' else auto_links
                for l in links:
                    if not isinstance(l, dict):
                        continue
                    tgt = str(l.get('target') or '').strip()
                    if not tgt or any(x['target'] == tgt for x in bucket):
                        continue
                    bucket.append({'label': str(l.get('label') or tgt)[:120],
                                   'target': tgt})
                if ok and name not in WRITE_NAMES and name != 'show_links':
                    key = name + '|' + json.dumps(cargs, sort_keys=True,
                                                  ensure_ascii=False)[:200]
                    sess_add_fact(sid, key, TOOL_LABEL.get(name, name), summary,
                                  json.dumps(result, ensure_ascii=False)[:4000])
                if ok and name in WRITE_NAMES and not cached:
                    write_ok = True
                    # 写成功了才刷新/标脏：只出草稿（等用户点确认）的先不算
                    if (not result.get('no_change') and not result.get('pending_approval')
                            and not (ui and ui.get('proposal'))
                            and (name not in DRAFT_ONLY or result.get('auto'))):
                        wrote = True
                        wrote_n += len(result.get('written') or []) or 1
                        if result.get('auto') and result.get('wid'):
                            if not ui:
                                receipts.append(summary)
                            if result.get('settlement'):
                                settlements.append(result['settlement'])
                        sess_mark_dirty(sid)
                messages.append({'role': 'tool', 'tool_call_id': cid,
                                 'content': model_result(result)})
            if repeated_failure and len(ordered)==1 and not audit.checked:
                reply = '未取得可靠结果。'+audit.last_error[:140]
                break
        else:
            had_issue = True
            reply = ('本轮未全部完成，请先核对已写入的记录。' if wrote else
                     '已生成草稿，请核对后确认。' if emitted_proposal else '本轮未完成，请缩小范围后重试。')

        # 普通记账直接使用提交结果。保留复合问题、失败原因和用户要求的明细。
        detailed = re.search(r'详细|解释|原因|分析|列出|明细|逐笔|为什么|对比|汇总|多少|余额|'
                             r'统计|报表|导出|打印|顺便|另外|并且|然后|再查|还是|是否|怎么|核对|对账', user_text)
        simple = not detailed and not re.search(r'[？?]|未能|失败|无法|尚未|还需|注意|重复|异常|未处理', reply)
        if (created_tickets and wrote_n == len(created_tickets) and not had_issue and not emitted_proposal
                and (not reply or re.fullmatch(r'(?:已记账[。！!\s]*)+', reply))):
            reply = f'已创建 {len(created_tickets)} 张票据。'
        elif receipt_count and failed:
            reply = f'已写入 {receipt_count} 笔，{failed} 笔失败。' + (reply if had_issue else '')
        elif receipt_count and simple and not had_issue and not emitted_proposal and len(actions) == 1 and wrote_n == receipt_count and not atts:
            verb = {'create': '已记账', 'update': '已修改', 'merge': '已合并', 'import': '已导入'}
            reply = '；'.join(settlements) + '。' if settlements and len(settlements) == len(receipts) else (
                f'{verb.get(next(iter(actions)), "已写入")} {receipt_count} 笔。')
        elif emitted_proposal and not wrote:
            if write_error:
                reply = f'未写入。{write_error}，请核对草稿。'
            elif simple or re.search('已(?:经)?(?:写入|记账|改好|修改|新增|删除|入账)', reply):
                reply = '请核对下方草稿后确认。'
        elif not reply:
            reply = f'已写入 {receipt_count} 笔。' if receipt_count else '未收到回答，请重试。'
        if not wrote and not emitted_proposal and not write_ok and route.get('write') and simple and re.search(
                r'已(?:经)?(?:生成|起草|改好|修改|调整|更新|写入|入账|记好|记账|记录|添加|新增)', reply):
            reply = '本轮未写入。' + (write_error or '请核对账户、日期和金额。')
        if audit:
            reply = audit.finish(reply,wrote,emitted_proposal,receipt_count)
            if route.get('expected'):
                expected = route['expected']
                if emitted_proposal:
                    reply = f'已核对 {expected} 笔，整批草稿待确认，尚未写入。'
                else:
                    reply = f'要求 {expected} 笔，未取得完整草稿，未写入。'+(
                        reply if re.search('缺|请补充|看不清|无法识别',reply) else '请核对附件中未识别的项目。')
            if audit.flow_plan and audit.queries==1 and not had_issue and not wrote and not emitted_proposal:
                planner.remember(d,audit.flow_plan,reply)
        yield {'t': 'text', 'd': reply}
        if wrote:
            # 直写（auto 权限）时前端没有草稿卡可点，靠这个事件重画账页
            yield {'t': 'refresh', 'scope': 'all',
                   **({'print_record': created_tickets[-1]} if created_tickets else {})}
        inline = bool(re.search(r'\]\(#[A-Za-z]+:', reply))
        shown = [] if inline else (pushed_links or auto_links)
        if created_tickets:
            # 即使正文另有链接，也保留实际创建的票据，避免模型给出的旧序号覆盖它。
            shown = created_tickets + [l for l in shown if not l['target'].startswith(('print:', '#print/', 'print/'))]
        if shown:
            yield {'t': 'links', 'links': shown[:LINK_TOTAL], 'pushed': bool(pushed_links)}
        yield {'t': 'done', 'model': cfg.get('model'),
               'ms': int((time.time() - t0) * 1000), 'turns': turns,
               'usage': usage}
    except Exception as exc:
        if wrote:
            yield {'t': 'refresh', 'scope': 'all',
                   **({'print_record': created_tickets[-1]} if created_tickets else {})}
        msg = str(exc)
        if receipts:
            msg += '\n' + ('，'.join(receipts)) + '，请勿重复提交。'
        elif wrote:
            msg += '\n\n已有操作执行，请先核对执行记录。'
        yield {'t': 'error', 'msg': msg}
# ---------------------------------------------------------------- HTTP 端点
bp = Blueprint('agent_core', __name__)


def sse(obj):
    return 'data: ' + json.dumps(obj, ensure_ascii=False) + '\n\n'


def _cfg_ready(cfg):
    if not cfg.get('base_url') or not cfg.get('model'):
        return '还没配置模型，请到「设置 → AI 模型」填写 Base URL 和模型名'
    url = cfg.get('base_url') or ''
    if not (cfg.get('api_key') or '').strip() and 'localhost' not in url \
            and '127.0.0.1' not in url:
        return '还没填 API Key，请到「设置 → AI 模型」填写'
    return ''


# 协作式暂停：只在模型输出和工具调用之间等待，不打断写入事务。
_stream_jobs = {}


class StreamJob:
    def __init__(self):
        self.gate = threading.Event()
        self.gate.set()
        self.cancelled = False

    def checkpoint(self):
        if not self.gate.wait(timeout=900) or self.cancelled:
            raise RuntimeError('任务已取消或暂停超时，请核对已执行步骤')


@bp.post('/api/agent/task/<key>/<action>')
def control_stream(key, action):
    task = _stream_jobs.get(key)
    if not task or action not in ('pause','resume','cancel'):
        return jsonify(error='任务已结束或不存在'), 404
    if action == 'cancel':
        task.cancelled = True
    if action == 'pause':
        task.gate.clear()
    else:
        task.gate.set()
    return jsonify(ok=True)


@bp.post('/api/agent/chat/stream')
def chat_stream():
    data = request.get_json(force=True) or {}
    text = str(data.get('message') or '').strip()
    if not text:
        return jsonify({'error': '请输入问题'}), 400
    # /技能id → 已改写成明确指令；_slash 非空时下面强制走 agent 模式
    text, _slash = expand_slash(text)
    cfg = load_config()
    err = _cfg_ready(cfg)
    if err:
        return jsonify({'error': err}), 400
    sid = str(data.get('sid') or 'default')[:64]
    atts, session_atts = [], []
    try:
        from agent_files import load_att, load_meta
        for fid in (data.get('attachments') or [])[:6]:
            a = load_att(str(fid))
            if a:
                atts.append(a)
        # 本会话此前上传过的附件（前端从历史消息里汇总上来）：
        # 只取元数据，图片不在这里转 base64，免得每轮都白算一遍。
        seen = {a.get('fid') for a in atts}
        for fid in (data.get('session_atts') or [])[-20:]:
            m = load_meta(str(fid))
            if m and m.get('fid') not in seen:
                seen.add(m.get('fid'))
                session_atts.append(m)
        session_atts += atts                      # 本轮的排最后，清单按时间顺序
    except Exception:
        atts, session_atts = [], []

    def gen():
        import uuid
        key = uuid.uuid4().hex
        task = _stream_jobs[key] = StreamJob()
        try:
            yield sse({'t': 'start', 'job': key, 'model': cfg.get('model'),
                       'vision': vision_capable(cfg)})
            for ev in run_agent_stream(cfg, sid, data.get('history') or [],
                                       text, atts, data.get('company_id'),
                                       bool(_slash), session_atts, data.get('page'), task):
                yield sse(ev)
        except GeneratorExit:
            return
        except Exception as exc:                       # 兜底，别让连接裸断
            yield sse({'t': 'error', 'msg': f'{type(exc).__name__}: {exc}'})
        finally:
            _stream_jobs.pop(key, None)
        yield 'data: [DONE]\n\n'

    resp = Response(stream_with_context(gen()), mimetype='text/event-stream')
    resp.headers['Cache-Control'] = 'no-cache, no-transform'
    resp.headers['X-Accel-Buffering'] = 'no'
    resp.headers['Connection'] = 'keep-alive'
    return resp


@bp.post('/api/agent/upload')
def upload():
    fs = request.files.get('file')
    if not fs or not fs.filename:
        return jsonify({'ok': False, 'error': '没有收到文件'}), 400
    try:
        from agent_files import save_upload
        meta = save_upload(fs)
    except Exception as exc:
        return jsonify({'ok': False,
                        'error': f'{type(exc).__name__}: {exc}'}), 200
    return jsonify({'ok': True, 'file': meta})


@bp.get('/api/agent/file/<fid>')
def get_file(fid):
    try:
        from agent_files import serve_file
        return serve_file(fid)
    except Exception as exc:
        return jsonify({'error': str(exc)}), 404


@bp.get('/api/agent/skills')
def api_skills():
    """技能清单：给前端展示，不占模型上下文。"""
    try:
        import agent_skill as SK
        out = []
        for s in SK.all_skills():
            out.append({
                'id': s.get('id'),
                'name': s.get('name') or s.get('id'),
                'kind': s.get('kind') or 'steps',
                'builtin': bool(s.get('_builtin') and not os.path.exists(
                    os.path.join(SK.SKILL_DIR, str(s.get('id')) + '.json'))),
                'when': s.get('when') or '',
                'desc': s.get('desc') or '',
                'params': s.get('params') or {},
                'scripts': SK.scripts_of(s),
                'refs': SK.refs_of(s),
                'steps': [{'tool': st.get('tool'),
                           'label': st.get('label') or st.get('tool')}
                          for st in (s.get('steps') or [])],
            })
        return jsonify({'ok': True, 'count': len(out), 'items': out})
    except Exception as exc:
        return jsonify({'ok': False,
                        'error': f'{type(exc).__name__}: {exc}'}), 500


@bp.post('/api/agent/skills/<path:sid>/delete')
def api_skill_delete(sid):
    try:
        import agent_skill as SK
        if SK.is_builtin(sid):
            return jsonify({'ok': False,
                            'error': f'{sid} 是随系统发布的技能，不能删；不想用就别调它'}), 400
        if not SK.remove(sid):
            return jsonify({'ok': False, 'error': f'没有叫 {sid} 的技能'}), 404
        return jsonify({'ok': True, 'removed': sid})
    except Exception as exc:
        return jsonify({'ok': False,
                        'error': f'{type(exc).__name__}: {exc}'}), 500


@bp.get('/api/agent/peek/entry/<int:eid>')
def api_peek_entry(eid):
    """只读预览一笔流水：点 Agent 回答里的链接时弹出来看，不动主页面。"""
    if request.args.get('edit') == '1':
        # 完整编辑器需要标签 ID、附件和组合分录，预览里的标签只有名字。
        import app
        from agent_write import _receipt_items
        conn = app.get_db()
        row = conn.execute('SELECT * FROM entries WHERE id=?', (eid,)).fetchone()
        if not row:
            return jsonify({'error': '这笔流水已不存在，请核对日记账。'}), 404
        return jsonify(entry=app.serialize_entries(conn, [row])[0],
                       item=_receipt_items(conn, [eid])[0])
    from agent import one, rows as _rows
    try:
        r = one('SELECT e.*, a.name AS account_name, a.currency, a.company_id, '
                'c.name AS company_name FROM entries e '
                'JOIN accounts a ON a.id = e.account_id '
                'JOIN companies c ON c.id = a.company_id WHERE e.id = ?', (eid,))
    except Exception as exc:
        return jsonify({'error': f'{type(exc).__name__}: {exc}'}), 500
    if not r:
        return jsonify({'error': '这笔流水不存在，可能已被删除'}), 404
    try:
        r['tags'] = [t['name'] for t in _rows(
            'SELECT t.name FROM tags t JOIN entry_tags et ON et.tag_id = t.id '
            'WHERE et.entry_id = ? ORDER BY t.name', (eid,))]
        r['attachments'] = _rows(
            'SELECT id, orig_name, size FROM attachments WHERE entry_id = ? '
            'ORDER BY id', (eid,))
    except Exception:
        r['tags'], r['attachments'] = [], []
    return jsonify({'ok': True, 'entry': r})


@bp.get('/api/agent/peek/account/<int:aid>')
def api_peek_account(aid):
    """只读预览一个账户：最近 60 笔 + 合计。"""
    from agent import one, rows as _rows
    try:
        acc = one('SELECT a.*, c.name AS company_name FROM accounts a '
                  'JOIN companies c ON c.id = a.company_id WHERE a.id = ?', (aid,))
        if not acc:
            return jsonify({'error': '这个账户不存在，可能已被删除'}), 404
        ents = _rows('SELECT id, date, description, party, debit, credit, pending '
                     'FROM entries WHERE account_id = ? '
                     'ORDER BY date DESC, id DESC LIMIT 60', (aid,))
        agg = one('SELECT COUNT(*) n, COALESCE(SUM(debit),0) d, '
                  'COALESCE(SUM(credit),0) c FROM entries WHERE account_id = ?',
                  (aid,)) or {}
    except Exception as exc:
        return jsonify({'error': f'{type(exc).__name__}: {exc}'}), 500
    return jsonify({'ok': True, 'account': acc, 'entries': ents,
                    'summary': {'count': agg.get('n') or 0,
                                'debit': round(float(agg.get('d') or 0), 2),
                                'credit': round(float(agg.get('c') or 0), 2)}})


@bp.get('/api/agent/mcp')
def api_mcp_list():
    try:
        import agent_mcp as M
        return jsonify(M.status())
    except Exception as exc:
        return jsonify({'servers': [], 'total_tools': 0,
                        'error': f'{type(exc).__name__}: {exc}'}), 500


@bp.post('/api/agent/mcp')
def api_mcp_save():
    """新增或修改一个 MCP 服务器。body: {name, command, args, env, enabled}"""
    data = request.get_json(silent=True) or {}
    try:
        import agent_mcp as M
        M.upsert_server(data.get('name'), data)
        name = str(data.get('name') or '').strip()
        try:
            M.connect(name, force=True)
        except Exception as exc:
            return jsonify({'ok': False, 'saved': True,
                            'error': f'{exc}',
                            'status': M.status()}), 200
        return jsonify({'ok': True, 'status': M.status()})
    except ValueError as exc:
        return jsonify({'ok': False, 'error': str(exc)}), 400
    except Exception as exc:
        return jsonify({'ok': False,
                        'error': f'{type(exc).__name__}: {exc}'}), 500


@bp.delete('/api/agent/mcp/<path:name>')
def api_mcp_delete(name):
    try:
        import agent_mcp as M
        if not M.remove_server(name):
            return jsonify({'ok': False, 'error': f'没有叫 {name} 的服务器'}), 404
        return jsonify({'ok': True, 'status': M.status()})
    except Exception as exc:
        return jsonify({'ok': False,
                        'error': f'{type(exc).__name__}: {exc}'}), 500


@bp.post('/api/agent/mcp/<path:name>/connect')
def api_mcp_connect(name):
    try:
        import agent_mcp as M
        tools = M.connect(name, force=True)
        return jsonify({'ok': True, 'count': len(tools), 'status': M.status()})
    except Exception as exc:
        return jsonify({'ok': False, 'error': str(exc)}), 200


@bp.get('/api/agent/mode')
def get_mode():
    """当前访问模式 + 四档说明，前端顶部选择器用。"""
    try:
        import agent_perm
        return jsonify(agent_perm.state())
    except Exception as exc:
        return jsonify({'error': f'{type(exc).__name__}: {exc}'}), 500


@bp.post('/api/agent/mode')
def set_mode():
    """切换访问模式。只认 readonly / ask / auto / full，写盘后即时生效。"""
    data = request.get_json(silent=True) or {}
    try:
        import agent_perm
        agent_perm.set_mode(data.get('mode'))
        return jsonify(agent_perm.state())
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400
    except Exception as exc:
        return jsonify({'error': f'{type(exc).__name__}: {exc}'}), 500


@bp.get('/api/agent/facts')
def get_facts():
    sid = str(request.args.get('sid') or 'default')[:64]
    d = sess_get(sid)
    return jsonify({'count': len(d['facts']),
                    'facts': [{'label': v['label'], 'digest': v['digest'],
                               'ts': v['ts']} for v in d['facts'].values()]})
