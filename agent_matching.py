"""按前月或用户给出的摘要格式核对已有流水。只生成可逐笔复核的修改草稿。"""
from collections import defaultdict
import json
import re

import agent
import agent_perm
import agent_write
import desk_context


_PATTERN = re.compile(r'^(?:就是|把|将)?[「“"]?([^，。；\n]{2,20}?)[」”"]?(?:那里|那些|的流水|的摘要)?'
                      r'(?:全部|统一|都)(?:改成|改为|写成)[「“"]?([^，。；\n]{0,18}?)(?:xx+|某某|\{对方\})'
                      r'([^，。；\n」”"]{0,30})[」”"]?[。！!]*$',re.I)


def _matches(current, previous):
    """区分唯一交易和共同摘要。不能为了套用同一写法而虚构逐笔对应关系。"""
    def grouped(rows):
        out = defaultdict(list)
        for row in rows:
            party = (row['party'] or '').strip()
            if party:
                out[(party, bool(row['debit_in']), row['currency'])].append(row)
        return out
    before = grouped(previous)
    for key, group in grouped(current).items():
        old = before.get(key, [])
        if not old:
            continue
        templates = {_description(r) for r in old}
        if len(templates)==1 and '' not in templates:
            for row in group:
                yield row, next(iter(templates)), len(old)!=1 or len(group)!=1
            continue
        def amount(row):
            return row['credit_out'] or row['debit_in']
        for row in group:
            peers = [r for r in old if amount(r)==amount(row)]
            if len(peers)==1 and sum(amount(r)==amount(row) for r in group)==1:
                desc = _description(peers[0])
                if desc:
                    yield row, desc, False


def _description(previous):
    s = (previous['description'] or '').strip()
    if not s or re.search(r'\d{4}|[日号]|\d+[-/.]\d+|[一二三四五六七八九十]+月',s):
        return ''
    months = re.findall(r'(\d+)月',s)
    if not months:
        return s
    if len(months)!=1 or not 1<=int(months[0])<=12:
        return ''
    return s.replace(months[0]+'月',str(int(months[0])%12+1)+'月')


def _import_ids(sid):
    if not sid or sid=='default':
        return set()
    ids = set()
    try:
        with open(agent_write.WRITE_LOG,encoding='utf8') as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if r.get('sid')==sid and r.get('kind')=='import' and not r.get('undone'):
                    ids = {i['id'] for i in r['items']}
    except FileNotFoundError:
        pass
    return ids


def _draft(sid,changes):
    if not changes or not agent_perm.allow_write_tools():
        return None
    if len(changes)>agent_write.MAX_BULK:
        raise ValueError('待改流水过多，请缩小范围后分批核对。')
    items = []
    for original, description in changes:
        row = agent_write._entry_row(original['entry_id'])
        if not row or any(row[k]!=original[v] for k,v in (
                ('account_id','account_id'),('date','date'),('description','description'),
                ('party','party'),('debit','debit_in'),('credit','credit_out'))):
            raise ValueError('流水已变化，请重新核对。')
        after, diff, _, _ = agent_write._update_changes(row,{'description':description})
        if diff:
            items.append(agent_write._update_item(row,diff,after))
    if items:
        return agent_write._ui(agent_write.add_proposal(sid,'update',f'逐笔修改 {len(items)} 条摘要',items,
            ['仅调整摘要，请核对业务所属月份、姓名和用途。金额、日期和收支方向不变。']))


def run(text,sid,page,company_id,previous_account,checkpoint):
    """每轮重新读取，不将“上月有、本月无”当成漏记的证据。"""
    pattern = _PATTERN.fullmatch(text.strip())
    page = page or {}
    if page.get('ids') or page.get('tag') or page.get('q') or page.get('status') not in (None,'','all'):
        raise ValueError('当前有筛选或勾选，请确认是仅处理这些流水，还是处理整个账户？')
    accounts = agent.rows('SELECT id,name,company_id FROM accounts')
    scope = [r for r in accounts if str(company_id) in ('all',str(r['company_id']))]
    named = [r for r in scope if r['name'] and r['name'] in text]
    aid = previous_account or page.get('account')
    if named:
        longest = max(len(r['name']) for r in named)
        named = [r for r in named if len(r['name'])==longest]
        if len(named)!=1:
            raise ValueError('有多个同名账户，请先指定公司和账户。')
        aid = named[0]['id']
    elif not pattern and not previous_account and re.search('银行|户|账号',text) and not re.search('当前账户|这个账户',text):
        raise ValueError('没有唯一匹配到你点名的账户，请提供完整户名。')
    account = next((r for r in scope if str(r['id'])==str(aid)),None)
    if not account:
        raise ValueError('请指定要核对的账户。')
    aid = account['id']
    proof = []
    def read(label):
        if checkpoint:
            checkpoint()
        args = dict(desk_context._period(label),account_id=aid,limit=agent.MAX_ROWS)
        data,_ = agent.t_query_entries(args)
        if data['total']!=len(data['entries']):
            raise ValueError('整月流水超过单次核对上限，请分批指定范围。')
        proof.append(('query_entries',args,data))
        return data['entries']
    with agent.read_snapshot():
        current = read('本月')
        if pattern:
            source, prefix, suffix = pattern.groups()
            imported = _import_ids(sid)
            hits = [r for r in current if r['description']==source and (not imported or r['entry_id'] in imported)]
            changes = [(r,prefix+r['party'].strip()+suffix) for r in hits if (r['party'] or '').strip()]
            msg = f"{account['name']}本月"+('最近一次导入中' if imported else '')+f'摘要为“{source}”的有 {len(hits)} 笔，按各自对方名称填写，跳过 {len(hits)-len(changes)} 笔缺少对方的流水。'
        else:
            previous = read('上月')
            matches = list(_matches(current,previous))
            shared = sum(common for _,_,common in matches)
            changes = [(row,s) for row,s,_ in matches if s!=row['description']]
            msg = (f"{account['name']}本月 {len(current)} 笔，上月 {len(previous)} 笔。"
                   f'按对方、收支方向和币种找到 {len(matches)} 笔可参考的摘要，其中 {shared} 笔沿用同类写法。'
                   f'建议调整 {len(changes)} 笔，本月未匹配 {len(current)-len(matches)} 笔。'
                   '未匹配项保留原状，没有补记。')
            if any(re.search(r'\d+月',s) for _,s in changes):
                msg += '摘要里的月份暂按上月写法顺延一个月，请核对实际所属期。'
    draft = None
    if changes and (pattern or re.search('修改|改一下|记账|处理|调整|其他的改',text)):
        if checkpoint:
            checkpoint()
        draft = _draft(sid,changes)
        msg += '请核对下方摘要草稿，确认后才会修改。' if draft else '本次仅核对，未修改。'
    return msg,proof,draft,aid
