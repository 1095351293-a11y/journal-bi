"""单笔记账的会话状态、字段约束及本地核验。不会将聊天记录写入账本。"""
import re
from datetime import date
from decimal import Decimal

import agent
import desk_context


# 仅续接连续的单笔记账补充。助手回复可以终止任务，不能提供金额或写入授权。
_AMOUNT = re.compile(r'(?:金额(?:是|为)?\s*)?(\d{1,3}(?:,\d{3})+|\d{1,13})(?:\.(\d{1,2}))?\s*(?:元|块)?')
_DATE = re.compile(r'(?:就(?:是)?|日期是|记账日期是)?(今天|今日|昨天)[，, ]*(已到账|到账|收到|收款|收入|支出|付款|支付|入账)?(?:了|的)?')
_STATUS = re.compile(r'(?:刚才)?(?:这笔|那笔)?(?:记账|入账|记上|记好|写入)(?:成功)?(?:了吗|了没|没有|了没有|没|吗)[？?。]*')
_START = re.compile(r'^(?:请)?(?:帮我)?(?:记一笔|记一下|补记|记账|记(?!住|忆|录|得|着|号|事|错|下我的))')


def has_amount(subject):
    return bool(re.search(r'\d|[一二三四五六七八九十百千万]+元',
                          re.sub(r'\d+\s*[年月日座栋号]', '', subject)))


def booking_context(question, history):
    q = question.strip()
    status = bool(_STATUS.fullmatch(q))
    fields = [] if status else [q]
    previous = [] if _START.match(q) and not status else (history or [])[-12:]
    for msg in reversed(previous):
        text = str(msg.get('content') or '').strip()
        if msg.get('role') == 'assistant':
            if not status and (msg.get('closed') or re.search(
                    r'历史回执|已(?:经)?(?:记账|写入|入账|保存|取消)|草稿待确认|引用的历史回答', text)):
                return None
        elif msg.get('role') == 'user':
            if msg.get('boundary'):
                return None
            fields.append(text)
            if _START.match(text):
                break
    info = {'status':status}
    for raw in fields:
        part = raw.strip(' 。！!')
        amount = _AMOUNT.fullmatch(part)
        day = _DATE.fullmatch(part)
        if amount:
            value = Decimal(amount[1].replace(',','')+'.'+(amount[2] or '0'))
            if not value or ('amount' in info and value != info['amount']):
                return None
            info['amount'] = value
        elif day:
            info.setdefault('date', desk_context._period(day[1])['date_from'])
            if day[2] in ('到账','已到账','收到','收款','收入','支出','付款','支付'):
                info.setdefault('direction','out' if day[2] in ('支出','付款','支付') else 'in')
        elif part in ('收入','收款','支出','付款'):
            info.setdefault('direction','in' if part in ('收入','收款') else 'out')
        elif re.fullmatch(r'(?:就用|用|账户是)?[\w（）()]{1,28}户', part):
            info.setdefault('account',re.sub(r'^(?:就用|用|账户是)','',part))
        elif _START.match(part):
            if (len(part)>100 or re.search(r'[?？吗呢\n]|怎么|如何|是否|有没有|查|不要|不记|别记|只读|取消|以后|默认|'
                                           r'多少|几笔|只看|别写|不写|先不|不用|还没|了吗|了没|记不|记错|偏好|习惯|'
                                           r'记账日期|记账状态|记账成功|记账了|修改|删除|撤销|多笔|批量|然后|顺便|再查',part)):
                return None
            if len(part)<3 or not re.search(r'费|款|租金|押金|工资|奖金|收|付|支出|一笔|记一下|帮我记|补记',part):
                return None
            if len(fields)==1 and has_amount(part) and re.match(r'^(?:请)?(?:帮我记|记一笔|记一下|补记|记账)',part):
                return None  # 完整的显式指令仍走原有多工具规划
            info['parts'] = list(reversed(fields))
            return info
        else:
            return None
    return None


_STOP = re.compile(r'算了|取消|不用了|不记了|别记|先不记|不要记|停止记账|放弃')
_QUERY = re.compile(r'[?？]|吗[。！!]*$|只读|只看|不写|别写|不要|怎么|如何|查一下|查账|核对|有没有|余额|为什么|统计|汇总|多少')
_MISSING = ('金额','收支方向','记账日期','账户','摘要')
BEGIN = {'type':'function','function':{
    'name':'begin_booking',
    'description':'仅当用户明确要新增一笔流水但缺信息时，保存本次用户的要求，询问缺项。'
                  '不能执行写入、修改、查询或确认。普通聊天或咨询不得调用。',
    'parameters':{'type':'object','additionalProperties':False,
                  'properties':{'missing':{'type':'array','items':{'type':'string','enum':list(_MISSING)}}},
                  'required':['missing']}}}


def begin(session, key, question, args):
    """模型可以标记缺项，不能提供授权、历史原文、账户编号或写入字段。"""
    missing = args.get('missing') if isinstance(args,dict) else None
    if (not isinstance(missing,list) or not missing or len(missing)>len(_MISSING)
            or any(x not in _MISSING for x in missing) or set(args)!={'missing'}):
        raise ValueError('缺项无效')
    session['booking'] = dict(key=key,parts=[question],semantic=True,status=False)
    return '这笔还需要确认'+'、'.join(dict.fromkeys(missing))+'。可以直接补充，尚未写入。'


def scope(company_id, page):
    page = page if isinstance(page,dict) else {}
    return (str(company_id),str(page.get('account')),date.today().isoformat())


def may_begin(question):
    return (0<len(question)<=180 and not _STOP.search(question) and not _QUERY.search(question)
            and not re.search(r'记住|偏好|默认|删除|撤销|怎么|修改|批量|导入|只查|禁止',question))


def advance(session, key, question, history, route):
    """以会话为单位接续。已结束、跨账户或与前端不一致的任务不能复用。"""
    q = question.strip()
    prior = session.pop('booking',None)
    status = bool(_STATUS.fullmatch(q))
    if prior and prior['key'] != key and not _START.match(q):
        return None
    if prior and history:
        for msg in reversed(history):
            if msg.get('boundary') or (not status and (msg.get('closed') or '历史回执' in str(msg.get('content','')))):
                return None
            if msg.get('role')=='user':
                if msg.get('content','').strip()!=prior['parts'][-1]:
                    prior=None
                break
    if _STOP.search(q):
        if prior and re.fullmatch(r'(?:算了|取消|不用了|不记了|先不记了?|停止记账|放弃)[。！!]*',q):
            route.update(mode='direct',tools=[],write=False,reply='已取消这笔待记事项，没有新增流水。')
        return None
    if not status and (route.get('read_only') or _QUERY.search(q) or route.get('mode')=='direct'):
        return None
    # “还有一笔给某人的车费报销，金额，记某行”是独立的新增任务。
    # 绑定用户原话和金额，后续单发日期仍是补字段，不能退回月度统计。
    extra = re.search(r'^(?:还有|另外|再加|再来)(?:一[个笔条]|个).{1,100}?(?:报销|费|款|收|付)',q)
    account = re.search(r'(?:^|[，,。 ])(?:记入|记到|记在|记|走|用)(?!今天|昨天|今日|账)([^，,。\s]{2,24})',q)
    if extra and account and not re.search('别|不要|不记|是否|查|核对|修改|删除',q):
        amounts = re.findall(r'(?<![\d.])(\d+(?:\.\d{1,2})?)(?![\d.]|\s*[年月日栋座号])',q)
        if len(amounts)==1 and Decimal(amounts[0])>0:
            info = dict(key=key,parts=[q],semantic=True,status=False,amount=Decimal(amounts[0]),account=account[1])
            when = re.search('今天|昨天|今日',q)
            if when:
                info['date']=desk_context._period(when[0])['date_from']
            if re.search('报销|支出|付款',q):
                info['direction']='out'
            session['booking']=info
            return info
    context = history
    if prior and (status or not _START.match(q)):
        context = [dict(role='user',content=s) for s in prior['parts']]
    info = booking_context(q,context)
    if info and prior and prior.get('semantic') and not _START.match(q):
        info['semantic'] = True
    if not info and prior and status:
        info = dict(prior,status=True)
    if not info and prior and not status and may_begin(q) and not _START.match(q):
        # 自由表达由模型结合原话理解。此路径只允许生成待确认草稿。
        if len(prior['parts']) < 12 and not re.search(r'另[一外]|再来一笔|新的一笔|换个话题',q):
            info = dict(prior,parts=prior['parts']+[q],semantic=True)
            day = _DATE.fullmatch(q.strip(' 。！!'))
            if day:
                info['date']=desk_context._period(day[1])['date_from']
                if day[2] in ('到账','已到账','收到','收款','收入','支出','付款','支付'):
                    info['direction']='out' if day[2] in ('支出','付款','支付') else 'in'
            match = _AMOUNT.fullmatch(q)
            if match:
                info['amount'] = Decimal(match[1].replace(',','')+'.'+(match[2] or '0'))
            else:
                # 允许在自然补充中更正旧金额。多个候选保留给用户确认。
                candidates = re.findall(r'(?<![\d.])(\d+(?:\.\d{1,2})?)\s*(?:元|块)',q)
                if len(candidates)==1:
                    info['amount']=Decimal(candidates[0])
    if info and not status:
        info['key'] = key
        session['booking'] = info
    return info


def check_booking(info, args, already_handled, company_id, page):
    """在自动写入前核对用户逐轮补齐的字段，避免模型覆盖或重复新增。"""
    import agent_write
    if already_handled:
        raise ValueError('这笔已处理，不能再次新增。')
    item, _, error = agent_write._build_item(args)
    if error:
        raise ValueError(error)
    if str(company_id).isdigit() and int(company_id) and item['company_id'] != int(company_id):
        raise ValueError('账户不属于当前公司，请核对。')
    if info.get('account'):
        target, error = agent_write.resolve_account({'account':info['account'],'company_id':company_id if str(company_id).isdigit() else None})
        if error or target['id'] != item['account_id']:
            raise ValueError(error or '账户与用户补充的不一致。')
    elif len(info['parts'])>1 and isinstance(page,dict) and page.get('view')=='日记账' and page.get('account'):
        if str(item['account_id']) != str(page['account']):
            raise ValueError('与当前日记账账户不符，请先确认记入哪个账户。')
    amount = item['debit'] or item['credit']
    if info.get('semantic'):
        # 只承认用户原文中的数值，排除标注的业务月份、楼号等。
        numbers = re.findall(r'(?<![\d.])\d+(?:\.\d{1,2})?(?![\d.]|\s*[年月日栋座号])',
                             '\n'.join(info['parts']).replace(',',''))
        if Decimal(str(amount)) not in {Decimal(x) for x in numbers}:
            raise ValueError('缺少可核对的金额，请先询问用户。')
    if info.get('amount') and Decimal(str(amount)) != info['amount']:
        raise ValueError('金额与用户补充的不一致。')
    if info.get('date') and item['date'] != info['date']:
        raise ValueError('请采用用户补充的记账日，费用所属月份只写入摘要。')
    if info.get('direction') and info['direction'] != ('in' if item['debit'] else 'out'):
        raise ValueError('收支方向与用户补充的不一致。')
    if item['pending'] and any('到账' in s for s in info['parts'][1:]):
        raise ValueError('用户已说明到账，不能标为待到账。')
    hits = agent_write.dup_hits(item['account_id'],item['date'],item['debit'],item['credit'])
    if any(row['date']==item['date'] for row in hits):
        raise ValueError('该账户当天已有同方向同金额流水，请先核对，避免重复记账。')


def booking_status(info, page, company_id):
    args = desk_context.bind_scope('query_entries', {'exact_amount':float(info['amount']), 'limit':5},
                                   page,company_id,'')
    if info.get('account'):
        import agent_write
        target, error = agent_write.resolve_account({'account':info['account'],'company_id':args.get('company_id')})
        if error:
            return '请先确认账户。'+error, []
        args['account_id'] = target['id']
    if 'date' in info:
        args.update(date_from=info['date'],date_to=info['date'])
    if 'direction' in info:
        args['direction'] = info['direction']
    result, _ = agent.t_query_entries(args)
    scope = info.get('account') or ('当前账户' if args.get('account_id') else '当前公司' if args.get('company_id') else '全部公司')
    way = {'in':'收入','out':'支出'}.get(info.get('direction'),'')
    criteria = f"{scope} {info.get('date','全部日期')} {way} {info['amount']:,.2f}"
    rows = result['entries']
    if not rows:
        answer = f'{criteria}，未查到匹配流水。本次只核对，没有新增记录。'
    else:
        answer = f"{criteria}，查到 {result['total']} 笔同金额流水。请核对摘要，避免重复记账。"
        for row in rows:
            state = '未兑现/未到账' if row['pending'] else '已入账'
            answer += f"\n- {row['date']} {row['account']} {row['currency']} · {row['description']} · {state}"
        if result['total'] > len(rows):
            answer += '\n仅显示最近 5 笔。'
    return answer, [('query_entries',args,result)]
