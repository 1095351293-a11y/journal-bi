# -*- coding: utf-8 -*-
"""Agent 习惯记忆 —— 把用户反复交代的偏好记下来，下次不用再说

记什么
------
只记「稳定的、会反复用到的」三类，别的都不记：

* ``format`` 回答与导出格式（先给结论、金额带币种、表格不超过 10 行…）
* ``common`` 常用摘要 / 对方 / 标签 / 账户名（「工程款一律写『材料款』」）
* ``rule``   记账口径与默认账户（收入=借方、默认记在哪个账户）

一次性要求（「这次先这样」）、具体某笔流水的数据、临时筛选条件都不记。

冲突怎么办
----------
同一 ``cat + key`` 直接覆盖成新值；两条互相矛盾的旧习惯可以用 ``supersedes``
点掉（传 id 或 key）。原则：**记住新的，忘记旧的**，不要同时留两条打架的。

存放
----
``data/agent_habits.json``，整文件读写 + 临时文件替换，坏了就当空。
"""
import json
import os
import re
import threading
import time

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get('JOURNAL_DATA_DIR') or os.path.join(BASE_DIR, 'data')
HABIT_PATH = os.path.join(DATA_DIR, 'agent_habits.json')

CATS = {
    'format': '回答与导出格式',
    'common': '常用摘要/对方/标签',
    'rule': '记账口径与默认',
}
MAX_ITEMS = 60          # 再多就不是「关键习惯」了
MAX_VALUE = 400
MAX_IN_BLOCK = 40       # 注入系统提示的上限
_lock = threading.Lock()


# ---------------------------------------------------------------- 存取
def _load():
    try:
        with open(HABIT_PATH, encoding='utf-8') as f:
            d = json.load(f)
    except (OSError, ValueError):
        return []
    items = d.get('items') if isinstance(d, dict) else d
    return [x for x in (items or []) if isinstance(x, dict) and x.get('id')]


def _save(items):
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = HABIT_PATH + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump({'items': items, 'updated_at': _now()}, f,
                  ensure_ascii=False, indent=2)
    os.replace(tmp, HABIT_PATH)


def _now():
    return time.strftime('%Y-%m-%d %H:%M')


def _nid(items):
    used = {str(x.get('id')) for x in items}
    n = 1
    while str(n) in used:
        n += 1
    return str(n)


def _norm(s, limit=None):
    s = re.sub(r'\s+', ' ', str(s or '')).strip()
    return s[:limit] if limit else s


def _cat(c):
    c = _norm(c).lower()
    return c if c in CATS else 'common'


def list_items(cat=None):
    items = _load()
    if cat:
        items = [x for x in items if x.get('cat') == _cat(cat)]
    return items


def forget(ident):
    """按 id 或 key 删一条，返回删掉的条数。"""
    ident = _norm(ident)
    if not ident:
        return 0
    with _lock:
        items = _load()
        keep = [x for x in items
                if str(x.get('id')) != ident and x.get('key') != ident]
        gone = len(items) - len(keep)
        if gone:
            _save(keep)
        return gone


def remember(cat, key, value, supersedes=None):
    """按 (cat,key) 覆盖写入，返回 (条目, 是否新建)。"""
    key = _norm(key, 60)
    value = _norm(value, MAX_VALUE)
    if not key or not value:
        raise ValueError('key 和 value 都不能为空')
    cat = _cat(cat)
    sup = [str(x) for x in (supersedes or []) if str(x).strip()]

    with _lock:
        items = _load()
        if sup:
            items = [x for x in items
                     if str(x.get('id')) not in sup and x.get('key') not in sup]
        hit = None
        for x in items:
            if x.get('cat') == cat and x.get('key') == key:
                hit = x
                break
        now = _now()
        created = hit is None
        if hit:
            hit['value'] = value
            hit['source'] = 'chat'
            hit['updated_at'] = now
        else:
            hit = {'id': _nid(items), 'cat': cat, 'key': key, 'value': value,
                   'source': 'chat', 'created_at': now, 'updated_at': now}
            items.append(hit)
        if len(items) > MAX_ITEMS:                 # 老习惯先让位
            items = sorted(items, key=lambda x: x.get('updated_at') or '')[-MAX_ITEMS:]
        _save(items)
        return dict(hit), created


# ---------------------------------------------------------------- 注入
def block(question=None):
    """拼进系统提示的「记住的习惯」段落；没有习惯时返回空串。"""
    items = _load()
    if not items:
        return ''
    items = sorted(items, key=lambda x: x.get('updated_at') or '')
    from agent_cognition import enabled, recall_habits
    if question and enabled():
        items = recall_habits(items, question, MAX_IN_BLOCK)
    elif question:
        # 格式、记账规则优先，常用词条按本轮内容召回，防止无关客户挤占上下文。
        def relevance(item):
            key = str(item.get('key') or '')
            if key and key in question:
                return 3
            if item.get('cat') in ('format', 'rule'):
                return 2
            tokens = re.findall(r'[A-Za-z0-9]{2,}|[\u4e00-\u9fff]{2,}',key)
            return int(any(t[i:i+2] in question for t in tokens for i in range(len(t)-1)))
        items = sorted((x for x in items if relevance(x)), key=relevance)[-MAX_IN_BLOCK:]
    else:
        items = items[-MAX_IN_BLOCK:]
    if not items:
        return ''
    by_cat = {}
    for x in items:
        by_cat.setdefault(x.get('cat') or 'common', []).append(x)
    lines = ['', '## 用户记住的习惯（长期有效）',
             '下面这些是用户以前明确交代过的偏好，默认照做，不用再问：']
    for cat, name in CATS.items():
        xs = by_cat.get(cat) or []
        if not xs:
            continue
        lines.append(f'**{name}**')
        for x in xs:
            lines.append(f"- {x['key']}：{x['value']}")
    lines.append('与本轮指令冲突时以本轮为准。仅在明确要求长期变更时更新偏好。偏好不代表写入授权。')
    return '\n'.join(lines)


# ---------------------------------------------------------------- 工具
def t_remember_habit(args):
    key = args.get('key')
    value = args.get('value')
    cat = args.get('cat') or 'common'
    if not key or not value:
        return {'error': '要同时给 key（习惯主题，如「摘要写法」）和 value（具体怎么做）'}, []
    try:
        item, _ = remember(cat, key, value, args.get('supersedes'))
    except ValueError as e:
        return {'error': str(e)}, []
    label = CATS.get(item['cat'], item['cat'])
    return {'ok': True, 'item': item, 'cat_label': label,
            'message': f'已记住（{label}）：{item["key"]} → {item["value"]}',
            'note': '这个习惯已长期生效，以后每轮对话都会带上；'
                    '用户改主意时按同一个 key 再调一次覆盖即可。'}, []


def t_list_habits(args):
    items = list_items(args.get('cat'))
    return {'total': len(items),
            'items': [{**x, 'cat_label': CATS.get(x.get('cat'), x.get('cat'))}
                      for x in items],
            'cats': CATS}, []


def t_forget_habit(args):
    ident = args.get('id') or args.get('key')
    if not ident:
        return {'error': '要给 id 或 key；不确定就先 list_habits'}, []
    n = forget(ident)
    if not n:
        return {'error': f'没有匹配的习惯：{ident}'}, []
    return {'ok': True, 'removed': n, 'message': f'已忘掉 {n} 条习惯'}, []


TOOLS = [
    {'type': 'function', 'function': {
        'name': 'remember_habit',
        'description': '记住用户长期有效的偏好（下次对话自动生效）。只记稳定的三类：'
                       '回答/导出格式、常用摘要·对方·标签、记账口径与默认账户。'
                       '一次性要求（「这次先这样」）、具体某笔数据不要记。'
                       '同一个 key 再调一次就是覆盖旧习惯（记住新的、忘掉旧的）。',
        'parameters': {'type': 'object', 'properties': {
            'cat': {'type': 'string',
                    'enum': list(CATS),
                    'description': 'format=回答与导出格式，common=常用摘要/对方/标签，'
                                   'rule=记账口径与默认账户'},
            'key': {'type': 'string',
                    'description': '习惯主题，稳定短语，例如「导出格式」「工程款摘要」「默认账户」'},
            'value': {'type': 'string',
                      'description': '具体怎么做，一句话，能直接执行'},
            'supersedes': {'type': 'array', 'items': {'type': 'string'},
                           'description': '要一并忘掉的旧习惯 id 或 key（互相矛盾时必须点掉）'}},
            'required': ['key', 'value']}}},
    {'type': 'function', 'function': {
        'name': 'list_habits',
        'description': '列出已记住的习惯。用户问「你记住了我什么」「我的偏好有哪些」时用。',
        'parameters': {'type': 'object', 'properties': {
            'cat': {'type': 'string', 'enum': list(CATS),
                    'description': '只看某一类，可省'}},
            'required': []}}},
    {'type': 'function', 'function': {
        'name': 'forget_habit',
        'description': '忘掉一条习惯（用户说「别再这样了」「忘掉刚才那条」）。',
        'parameters': {'type': 'object', 'properties': {
            'id': {'type': 'string', 'description': '习惯 id，list_habits 里能拿到'},
            'key': {'type': 'string', 'description': '或者直接给习惯主题 key'}},
            'required': []}}},
]

IMPL = {'remember_habit': t_remember_habit, 'list_habits': t_list_habits,
        'forget_habit': t_forget_habit}
LABELS = {'remember_habit': '记住习惯', 'list_habits': '读取习惯',
          'forget_habit': '忘掉习惯'}
