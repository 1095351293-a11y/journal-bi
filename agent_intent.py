"""会话的操作边界与模型任务计划。计划不含可执行参数，也不授予直接写入权限。"""
import json
import re


_LIMIT = re.compile(
    r'只(?:查|看|读|核对|分析|解释|列|找|给.{0,4}建议)|'
    r'(?:不(?:要|用|许|必)?|别|禁止|暂缓|停止|取消)(?:再|直接|自动|帮我|实际|真的|进行|做任何)*'
    r'(?:动账|动这|操作|执行|保存|写|记|入账|改|调账|删|合并|导入|新增|提交|打标签|更新|打印|撤销|处理)|'
    r'不(?:想|需要|打算|允许).{0,8}(?:记|改|删|导入|写|操作)|不做任何|不要动|别动|不改了|不删了')
_GUIDE = re.compile(
    r'怎么(?:样)?(?:才能|可以|操作|用|把|记|改|删|导|做|撤|加|设|打印|开|入账|算)|如何|'
    r'什么是|是什么意思|有何区别|有什么区别|教我|操作步骤|举例|假设|如果|假如|要是|'
    r'会不会|会有什么|会影响|该不该|应不应该|能不能记|可以记吗|是否需要|需要.{0,8}吗')
_FORMAT = re.compile(
    r'(?:做|排|改|换|整理|转|写)成(?:一个|一份)?(?:表格|清单|列表|一段话|一句话|文字|报告|Markdown|表格形式)|'
    r'(?:回复|回答|结果|说法|措辞|格式|排版).{0,10}(?:改|换|调整|重写)|'
    r'换个说法|翻译|改写|润色|重新排版|说简单点|总结一下|精简一下', re.I)
_CHECK = re.compile(
    r'有没有|是否|是不是|哪几|哪些|(?<![这那上前后选])几笔|多少|为什么|为何|怎么回事|'
    r'(?:记[上好]?|入账|记账|录入|改好|修改|删除|导入|到账|兑现|打印|撤销|写入|执行|保存)'
    r'(?:过|成功|完成|好)?(?:了没|了吗|没有|没[？?。]*$|过吗)|'
    r'(?<!已)核对|核实|核一下|复核|再算|重算|算错|算得不对|对不上|重复了|查|看看|找出|列出|'
    r'(?:导入|删除|修改|录入|新增|合并|撤销|打印|入账|记账|更新)(?:过|了|成功)?的(?:记录|流水|账|那|这|款|单|明细|数据|凭证|交易)')
_COMMAND = re.compile(
    r'记一笔|做一笔|记一下|帮我记(?!住|得)|补记|记入|记账|录入|入账[吧！]|'
    r'新增|新建|创建|添加一笔|加一笔|加一条|登记|做账|全记|记下|记上|入一笔|帮我入账|开个户|'
    r'修改|改[成为到下]|改一下|改改|调整|更新|变成|换成|转为|设为|标为|标记|标上|'
    r'打上|加上|挂上|贴上|打标签|加标签|去掉|移除|清空|合并|并成|合成一笔|'
    r'删除|删掉|删了|作废|导入|撤销|撤回|取消上次|还原|恢复|备份|'
    r'制票|开票|打印|(?:做|填|开|出).{0,4}支票|执行|运行|调拨|重做|重记|重来|兑现一下|帮我兑现|'
    r'写入|填入|填写|生成.{0,8}(?:票据|支票|汇款单|草稿)|(?:帮我|全部|都)入账|入账$')
_FIELD = re.compile(r'[已未](?:经)?(?:记账|入账)|(?:记账|入账)(?:日期|时间|状态|日)|打印记录|备份记录')


def unquoted(text):
    return re.sub(r'“[^”]*”|「[^」]*」|"[^"]*"', '', text)


def classify(text, has_context=False, atts=False):
    """识别明确限制与明确指令。含糊的表达留给模型结合会话和页面判断。"""
    q = text.strip()
    limited = bool(_LIMIT.search(q))
    guide = bool(_GUIDE.search(q))
    formatting = bool(_FORMAT.search(q))
    # 引号中的摘要、标签值不是操作动词。
    main = _FIELD.sub('', unquoted(q))
    check = bool(_CHECK.search(main))
    command = _COMMAND.search(main)
    if guide or limited:
        kind = 'guide' if guide else 'read'
    elif formatting and not re.search('(?:摘要|备注|对方|项目|标签)改成', q):
        kind = 'format'
    elif check and not (command and re.search(r'然后|再把|再帮我|并将|顺便|再改|再记',main[:command.start()+1])
                        and not re.search('是否|有没有|是不是|为什么', q)):
        kind = 'read'
    elif command and not re.search(r'吗[？?。]*$|[?？]|建议|不对|记错|重复(?!的删)|已经|曾经|上次的|之前的', q):
        kind = 'action'
    elif atts or re.search(r'对账|对帐|账上还有|还剩|几多|几条|明细|排名|合计|汇总|统计|趋势|对比|同比|环比|'
                           r'余额|[上本这下]个?周|[上本这下]个?月|[今去]年|[定存]单|定存|(?:支出|收入)呢',q):
        kind = 'read'
    else:
        kind = 'open'
    label = {'guide':'解释操作与口径','format':'整理结果','read':'查询并核对账本',
             'action':'核对操作对象','open':'结合上下文理解请求' if has_context else '理解请求'}[kind]
    route = dict(mode='context' if kind in ('guide','format','open') else 'agent',
                 tools=None, intent=kind, label=label, limited=limited)
    if kind in ('guide','read','format'):
        route['read_only'] = True
    if kind=='action':
        route['write'] = True
    return route


_TICKET = re.compile(r'汇款单|汇款申请书|转账单|票据打印|支票模板|票据模板')
_ADD = re.compile(r'新建|创建|增加|新增|建一|建个|开一|填一|做一|再加|再来|生成')
_LIKE_LAST = re.compile(r'(?:按|参照|参考|照|沿用|跟).{0,10}(?:上个?月|前一个月).{0,10}(?:习惯|传统|做法|样式|格式|记账|摘要|惯例|一样)')
_COUNT = re.compile(r'(?:补记|记|录入|新增|添加)\s*([两二三四五六七八九十]|\d{1,3})\s*笔')


def specialize(route, text, history, atts, match_active):
    """先识别业务对象，再决定是否接续上一笔。历史消息只能定位，不能授权写账。"""
    if route.get('mode')=='direct' or route.get('intent') in ('guide','format'):
        return
    q = text.strip()
    prior = next((str(m.get('content','')) for m in reversed(history or []) if m.get('role')=='user'),'')
    ticket = _TICKET.search(q) or (atts and re.fullmatch(r'再(?:加|来|建|做)(?:一个|一张|个)(?:这个|这个的)?[。！!]*',q)
                                      and _TICKET.search(prior))
    ticket_request = re.sub('(?:不要|别|不用)记账','',q)
    if route.get('limited') and not (ticket and not _LIMIT.search(ticket_request)):
        return
    if ticket and _ADD.search(q) and not re.search('是否|有没有|怎么|为什么|不要建|别建|不用建|能否介绍|建过|建好了|新建的|建了|支持|能不能|别再|不要再|不创建|不建|取消|不要.{0,4}建',ticket_request):
        route.update(intent='ticket', mode='agent', label='按模板新建票据', write=True, read_only=False)
        return
    if match_active and re.fullmatch(r'(?:先不管|先跳过|那笔先不管|那笔先不记了?)[。！!]*',q):
        route.update(mode='direct',tools=[],keep_match=True,reply='已跳过未匹配项。其余流水的匹配范围已保留，没有新增或修改。')
        return
    from agent_matching import _PATTERN
    resume = bool(match_active and re.fullmatch(
        r'(?:自己匹配|自动匹配|你自己匹配|(?:其他|其余|剩下|匹配上)的?(?:都|继续)?(?:改一下|改|修改|处理)(?:啊|吧)?)[。！!]*',q))
    pattern = _PATTERN.fullmatch(q)
    if not atts and (resume or pattern or (_LIKE_LAST.search(q) and not _CHECK.search(q)
                                           and not re.search('上上月|[0-9]月|[?？]|吗$|删除|合并|新增|漏记|补记|生成|导出|对比|统计',q))):
        route.update(intent='match', mode='agent', label='按对方逐笔核对摘要' if pattern else '逐笔比对本月与上月',
                     write=False,read_only=True,resume_match=resume)
        return
    count = _COUNT.search(q)
    if count and not _CHECK.search(q) and not re.search(r'[?？]|吗$|能不能|刚才|已经|上次',q):
        n = int(count[1]) if count[1].isdigit() else '零一二三四五六七八九十'.index(count[1].replace('两','二'))
        if n>1:
            route.update(intent='batch',mode='agent',label=f'逐笔核对 {n} 笔流水',expected=n,write=True,read_only=False)
            return
    if (atts and not _CHECK.search(q) and re.search('按(?:照)?这[个种样]|照着|按照.{0,8}去写',q)
            and (re.search('习惯|摘要|写法|去写',q) or '习惯' in prior)):
        route.update(intent='example',mode='agent',label='按示例核对已有流水',write=True,read_only=False)


def check_edit(args, candidates):
    ids = args.get('entry_ids') or [args.get('entry_id')]
    if not isinstance(ids,list) or not ids or any(str(i) not in candidates for i in ids):
        raise ValueError('仅可修改本轮已核对的目标流水，请先查询并确认编号。')


# 只允许模型选择业务目标。具体工具及完成依据由服务端映射，不能传 SQL、工具名或授权。
GOALS = {
    'flows': ('核对流水', {'query_entries','analyze_flows','aggregate_entries','compare_periods','company_summary'}),
    'balance': ('核对余额', {'account_balance','list_accounts','company_summary'}),
    'deposits': ('检查定期存款', {'list_deposits'}),
    'cash': ('核对现金盘点', {'list_cash_counts'}),
    'reminders': ('检查待办与标签', {'list_reminders','list_tags'}),
    'files': ('核对附件', {'list_attachments','read_attachment'}),
    'tickets': ('检查票据', {'get_print_record','list_print_templates','get_print_template'}),
    'new_draft': ('起草新增流水', {'propose_entry'}),
    'edit_draft': ('起草流水修改', {'propose_update_entry','propose_update_entries'}),
}
DRAFTS = {'new_draft','edit_draft'}


def schema(drafts):
    goals = [k for k in GOALS if drafts or k not in DRAFTS]
    return {'type':'function','function':{
        'name':'plan_task',
        'description':'结合最新指令、历史与页面确定实际业务目标。复杂或口语化任务先单独调用一次，'
                      '再按计划查证。每类目标只列一次。'+ '、'.join(k+'='+GOALS[k][0] for k in goals)+
                      '。quote 必须逐字摘录当前用户要求的关键短语。查询、假设、举例、引用、纠错质疑绝不能起草。'
                      '缺少关键条件且无法自行查询时直接追问。',
        'parameters':{'type':'object','additionalProperties':False,'required':['goals','quote'],
                      'properties':{'goals':{'type':'array','items':{'type':'string','enum':goals},
                                              'minItems':1,'maxItems':5},
                                    'quote':{'type':'string','maxLength':120}}}}}


def parse(raw, text, drafts):
    obj = json.loads(raw)
    if not isinstance(obj,dict) or set(obj) != {'goals','quote'}:
        raise ValueError
    goals, quote = obj['goals'], obj['quote']
    if (not isinstance(goals,list) or not 1<=len(goals)<=5 or
            any(not isinstance(k,str) or k not in GOALS for k in goals) or len(set(goals))!=len(goals)
            or not isinstance(quote,str) or not 2<=len(quote.strip())<=120 or quote not in text):
        raise ValueError
    if set(goals) & DRAFTS and (not drafts or goals[-1] not in DRAFTS or set(goals[:-1]) & DRAFTS):
        raise ValueError
    return goals
