"""本地只读规划与复核；不执行模型代码，不存问题、金额、客户或工具参数。"""
import json
import math
import os
import re
import tempfile
import threading
from decimal import Decimal, InvalidOperation
from pathlib import Path


def enabled():
    return os.environ.get('JOURNAL_AGENT_LEGACY') != '1' and os.environ.get('JOURNAL_AGENT_COGNITION', '1') != '0'


# 原型共享维度，而非要求查询与记忆含相同的字。离线可用，不发送向量或原文。
# 只用于召回与建议候选只读工具，绝不作为记账、权限或执行参数的依据。
_SPACE = {
    'expense': '支出 付出去 花销 花费 开销 花了 付了 付款 付的钱 流出'.split(),
    'income': '收入 赚了 收到款 收进来 收进账 收了多少钱 进账 流入 收款'.split(),
    'balance': '余额 结余 可动用 还剩 账上还有 可用资金 可以用的钱'.split(),
    'travel': '差旅 出差 公干 报销车旅'.split(),
    'travel_fare': '交通费 打车费 出租车 的士费 网约车 搭车 路费'.split(),
    'supplies': '文具 办公用品 办公耗材 纸笔 墨盒'.split(),
    'food': '餐费 餐饮 吃饭 工作餐 用餐'.split(),
    'rent': '租金 房租 租赁费 租房支出'.split(),
    'utilities': '水电 水费 电费 用电 能源费'.split(),
    'deposit': '定期存款 定存 存单 定期存单 定期到期'.split(),
    'cash': '库存现金 实盘 现金盘点 点钞 清点现钞'.split(),
    'format': '字体 排版 行距 格式 样式'.split(),
}


def _vector(text):
    text = text.casefold()
    return {key: 1.0 for key, terms in _SPACE.items() if any(t in text for t in terms)}


def _cos(a, b):
    return len(a.keys() & b.keys()) / math.sqrt(len(a)*len(b)) if a and b else 0.


def _grams(s):
    return {part[i:i+2] for part in re.findall(r'[\w]+', s.casefold()) for i in range(len(part)-1)}



_ENCODER_LOCK = threading.Lock()
_ENCODER = None
_ENCODER_PATH = None


def _neural_scores(question, keys):
    """可选、只加载管理员显式放在本机的模型；禁止下载、远程代码、pickle 权重。"""
    global _ENCODER, _ENCODER_PATH
    model_dir = os.environ.get('JOURNAL_AGENT_ENCODER_DIR','')
    if not model_dir or not keys:
        return {}
    folder = Path(model_dir)
    if not folder.is_absolute() or not folder.is_dir():
        return {}
    try:
        with _ENCODER_LOCK:
            if _ENCODER_PATH != model_dir:
                from sentence_transformers import SentenceTransformer
                _ENCODER = SentenceTransformer(str(folder), device='cpu',local_files_only=True,
                                              trust_remote_code=False,model_kwargs={'use_safetensors':True})
                _ENCODER_PATH = model_dir
            vectors = _ENCODER.encode([question,*keys],normalize_embeddings=True,show_progress_bar=False)
        return {k:float(vectors[0] @ vec) for k,vec in zip(keys,vectors[1:])}
    except (OSError,ImportError,TypeError,ValueError,RuntimeError):
        return {}


def recall_habits(items, question, limit):
    # 明确口径、格式永远保留；常用记忆先精确命中，再概念余弦+字面邻近。
    q = question[:1600].casefold()
    qv, qg = _vector(q), _grams(q)
    if os.environ.get('JOURNAL_AGENT_WORKFLOW','1')!='0':
        import agent_vectors
        neural = agent_vectors.recall_scores(q, items)
    else:
        agent_vectors = None
        neural = _neural_scores(q,[str(x.get('key') or '')[:120].casefold() for x in items if x.get('cat')=='common'])
    ranked = []
    for item in items:
        k = str(item.get('key') or '')[:120].casefold()
        if not k:
            continue
        if k in q:
            score = 4.
        elif item.get('cat') in ('format','rule'):
            score = 3.
        else:
            if agent_vectors and not agent_vectors.can_fuzzy(q,k):
                continue
            kg = _grams(k)
            lexical = len(qg & kg) / max(1,len(kg))
            semantic = max(_cos(qv,_vector(k)), neural.get(k,0) if agent_vectors or neural.get(k,0)>=.65 else 0)
            if semantic < .44 and (not (kg & qg) or lexical < .5):
                continue
            score = semantic + .45*lexical
        ranked.append((score, str(item.get('updated_at') or ''), item))
    return [row[2] for row in sorted(ranked,key=lambda row:row[:2])[-limit:]]


def _parts(question):
    if len(question) > 1200:
        return []
    parts = [s.strip(' ，,。！？?!') for s in re.split(r'[;；，,]?\s*(?:然后再?|另外再?|并且再?|同时还要|再分别)|[;；\n]',question)]
    return parts if 1 < len(parts) <= 4 and all(parts) else []


def compile_batch(question, page, company_id, atts, pending, force):
    import agent_planner as planner
    if atts or pending or force:
        return []
    parts = _parts(question)
    if not parts:
        return []
    # 不把第一段的账户、公司、关键字当作第二段的默认范围；只接管每段都完整的任务。
    plans = [planner.local_plan(p, page, company_id, None) for p in parts]
    if not all(plans):
        return []
    scopes = {(p.filters.get('company_id'),p.filters.get('account_id')) for p in plans}
    return plans if len(scopes) == 1 else []


def execute_batch(plans, checkpoint=None):
    import agent
    import agent_planner as planner
    lines, evidence = [], []
    with agent.read_snapshot():  # 子计划共享同一账本快照；无收据前不交付部分结果。
        for i, plan in enumerate(plans,1):
            if checkpoint:
                checkpoint()
            text, sources = planner.execute(plan,checkpoint)
            if not sources:
                raise ValueError('子任务没有取得账本依据，本轮不报数。')
            lines.append(f'{i}. {text}')
            evidence.extend(sources)
    return '\n'.join(lines), evidence


# 只记录严格枚举类别，不持久化用户输入。只读证据要求与实际工具回执比对；
# 同类错误复现时提前启用已经验证的纠错提示，不通过历史学习扩大权限。
_HINTS = {
    'missing': '不能用历史对话替代本轮证据；缺少条件时先询问。',
    'field': '报告余额前区分期初、账面和实际余额，同币种的不同字段不可互换。',
    'number': '按币种、字段和完整记录核对合计，不使用单页小计。',
    'coverage': '逐项检查所需工具是否成功，不把一个子任务的依据用作另一个的结论。',
}
_LOCK = threading.Lock()


def _stats(path):
    try:
        obj = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(obj,dict):
            return {}
        return {k:min(999,max(0,v)) for k,v in obj.items() if k in _HINTS and type(v) is int}
    except (ValueError,OSError):
        return {}


def note_failure(data_dir, code):
    if code not in _HINTS:
        return
    path = Path(data_dir)/'agent_quality_counts.json'
    with _LOCK:
        temp = None
        try:
            stats = _stats(path)
            stats[code] = min(999,stats.get(code,0)+1)
            fd,temp = tempfile.mkstemp(prefix='.quality-',dir=path.parent)
            with os.fdopen(fd,'w',encoding='utf-8') as out:
                json.dump(stats,out)
            os.replace(temp,path)
        except OSError:
            pass  # 记忆不可用不阻断本次业务；复核仍生效。
        finally:
            if temp and os.path.exists(temp):
                try:
                    os.unlink(temp)
                except OSError:
                    pass


def learned_hints(data_dir):
    stats = _stats(Path(data_dir)/'agent_quality_counts.json')
    return ' '.join(_HINTS[k] for k in _HINTS if stats.get(k,0)>=2)


_REQUIRE = {
    'balance': ('账户余额', {'account_balance','list_accounts','company_summary'}),
    'deposit': ('定期存款', {'list_deposits'}),
    'cash': ('现金盘点', {'list_cash_counts'}),
    'income': ('资金流入', {'query_entries','analyze_flows','aggregate_entries','company_summary','compare_periods'}),
    'expense': ('资金流出', {'query_entries','analyze_flows','aggregate_entries','company_summary','compare_periods'}),
}


def augment(question, plan, route, atts, pending, force, page, company_id):
    """只补齐安全查询候选；未知、解释、偏好、否定、写入及上下文加工不走此路。"""
    goals = Coverage(question,page,company_id)
    if (plan.local or plan.names is None or plan.can_write or atts or pending or force
            or route.get('mode')=='direct' or route.get('intent') in ('guide','format')
            or re.search(r'为何|为什么|如何|怎么|什么是|解释|意思|假设|如果|格式|以后|记住|不用|不必|不要|别查|不是|整理|翻译|改写',question)):
        return Coverage('')
    keys = set(_vector(question)) & _REQUIRE.keys()
    if not (plan.needs_data or goals.goals or
            (keys and re.search(r'还剩|花了|流出多少|流入多少|可动用|收了多少|可以用的钱|[？?]',question))):
        return Coverage('')
    for k in keys:
        plan.names |= _REQUIRE[k][1]
    if keys:
        plan.needs_data = True
        route.update(mode='agent',read_only=True,write=False)
    return goals


class Coverage:
    """仅给非写入、多目标查账增加必查项。没有足够信息时允许明确追问；不生成写计划。"""
    def __init__(self, question, page=None, company_id=None):
        self.goals = []
        self.result_fields = {}
        self.contexts = {}
        self.slots = []
        self.snippets = {}
        self.page = page if isinstance(page,dict) else {}
        self.done = set()
        self.receipts = set()
        for segment in _parts(question):
            goals = set(_vector(segment)) & _REQUIRE.keys()
            if len(goals)!=1:
                self.goals, self.slots = [], []
                break
            key = goals.pop()
            self.goals.append(key)
            required=self._filters(segment,key)
            if required is not None and (self.page.get('ids') or self.page.get('q') or self.page.get('tag')
                    or self.page.get('status') not in (None,'','all')):
                required=None
            if required is not None and str(company_id or '').isdigit():
                required['company_id']=int(company_id)
            if required is not None and key in ('expense','income','balance') and self.page.get('view')=='日记账':
                aid=self.page.get('account')
                if not str(aid).isdigit(): required=None
                else: required['account_id']=int(aid)
            self.slots.append(required)

    @staticmethod
    def _filters(segment, key):
        # 无法解释的限定，拒绝标记子任务完成，不能让模型丢弃关键词、方向或期间。
        import agent_planner as planner
        s = re.sub(r'^(?:(?:请问|请|然后|另外|再|分别|查一下|查询|查|看看|核对|统计|列出|帮我)\s*)+', '', segment)
        required = {}
        periods = re.findall(planner.PERIOD,s)
        if len(periods)>1:
            return None
        if periods:
            if key not in ('expense','income'):
                return None
            required.update(planner.dates(periods[0]))
            s=s.replace(periods[0],'',1)
        for word,status in planner.STATE.items():
            if word in s and key in ('income','expense'):
                required['status']=status
                s=s.replace(word,'',1)
                break
        s=re.sub(r'(?:合计|总计)?(?:有多少|多少钱|多少|几笔|情况)?(?:吗|呢)?[？?。]*$','',s)
        for term in sorted(_SPACE[key],key=len,reverse=True):
            if term in s:
                left,right=s.split(term,1)
                s=(left+right).strip(' 的')
                break
        if key in ('expense','income'):
            required['direction']='out' if key=='expense' else 'in'
            if s:
                if re.search(r'公司|账户|除外|不含|不包括|全部|所有|截至|从|到|之后|之前|汇率|折算|比较|明细|排名|最近|按|每|筛选|项目|标签|对方|摘要|入账|兑现|到账|[年月日季周]|(?i:MOP|HKD|USD|CNY|EUR)',s) or not re.fullmatch(r'[\w\u4e00-\u9fff]{1,24}',s):
                    return None
                required['keyword']=s
        elif s.strip():
            return None
        return required

    def observe(self,name,args,data):
        if not isinstance(data,dict) or data.get('error'):
            return
        signature = (name,json.dumps(args,sort_keys=True,default=str))
        if signature not in self.receipts:
            self.receipts.add(signature)
            for i,(k,required) in enumerate(zip(self.goals,self.slots)):
                if i in self.done or required is None or name not in _REQUIRE[k][1]:
                    continue
                if k in ('income','expense') and name!='query_entries':
                    continue  # 只接收有完整查询口径、经过明细复核的结果。
                if k=='balance' and name not in ('account_balance','list_accounts'):
                    continue
                bound=dict(args)
                if bound.get('account_id') and required.get('company_id') and not bound.get('company_id'):
                    import agent
                    info=agent.one('SELECT company_id FROM accounts WHERE id=?',(bound['account_id'],))
                    bound['company_id']=info['company_id'] if info else None
                if any(str(bound.get(f,'all' if f=='status' else ''))!=str(v) for f,v in required.items()):
                    continue
                limited=('date_from','date_to','as_of','account_id','company_id','keyword','project','party','tag','min_amount','currency','status')
                if any(bound.get(f) not in (None,'','all') and f not in required for f in limited):
                    continue
                if k in ('income','expense'):
                    groups=data.get('by_currency')
                    if not isinstance(groups,dict) or 'total' not in data:
                        continue
                    field='in' if k=='income' else 'out'
                    if not all(isinstance(g,dict) and g.get(field) is not None for g in groups.values()):
                        continue
                    value='；'.join(f"{cur} {g[field]:,.2f}" for cur,g in sorted(groups.items())) or '无匹配流水'
                    period=(required.get('date_from','')+' 至 '+required.get('date_to','')) if required.get('date_from') else '全部日期'
                    snippet=f"{period} {required.get('keyword','')} {_REQUIRE[k][0]}：{value}（{data['total']} 笔）。"
                elif k in ('cash','deposit'):
                    rows=data.get('deposits' if k=='deposit' else 'cash_counts')
                    if not isinstance(rows,list):
                        continue
                    snippet=f"{_REQUIRE[k][0]}：本次返回 {len(rows)} 条"+('（最多展示最近 50 条）' if k=='cash' else '')+'。'
                else:
                    rows=data.get('accounts') if name=='list_accounts' else [data]
                    if not isinstance(rows,list):
                        continue
                    if any(not row.get('currency') or row.get('balance') is None or row.get('actual_balance') is None for row in rows):
                        continue
                    snippet='；'.join(f"{str(row.get('name') or row.get('account') or '')[:45]} {row['currency']} 账面余额 {row['balance']:,.2f}，实际可用 {row['actual_balance']:,.2f}" for row in rows) or '无匹配账户'
                self.snippets[i]=snippet
                self.done.add(i)
                break   # 单张回执只能认领一项
        snapshots=[]
        if name=='account_balance':
            snapshots=[((args.get('account_id'),data.get('as_of')),data)]
        elif name=='list_accounts':
            snapshots=[((row.get('account_id'),None),row) for row in data.get('accounts',[])]
        elif name=='company_summary':
            snapshots=[((summary.get('company_id'),summary.get('balance_as_of'),row.get('kind')),row)
                       for summary in data.get('summaries',[]) for row in summary.get('balances',[])]
        for identity,row in snapshots:
            cur = str(row.get('currency') or '').upper()
            if not cur:
                continue
            self.contexts.setdefault(cur,set()).add(identity)
            fields = self.result_fields.setdefault(cur,{})
            for k in ('opening','balance','actual_balance'):
                if row.get(k) is not None:
                    try:
                        fields.setdefault(k,set()).add(Decimal(str(row[k])).quantize(Decimal('.01')))
                    except (ValueError,InvalidOperation):
                        continue

    def prompt(self):
        if not self.goals:
            return ''
        return '逐项取得本轮只读证据，再汇总：'+'；'.join(_REQUIRE[k][0] for k in self.goals)+'。'

    def verified_answer(self):
        if self.goals and len(self.snippets)==len(self.goals):
            return '\n'.join(f"{i+1}. {self.snippets[i]}" for i in range(len(self.goals)))
        return ''

    def check(self, text):
        # 字段不允许借用同一币种的另一个金额。只有绑定到单一账户结果才做此项断言。
        for label,pre,num,post in re.findall(r'(期初余额|账面余额|实际可用余额|实际余额|可用余额|实际可用)\s*(?:为|是|[:：])?\s*(MOP|HKD|CNY|RMB|USD|EUR|GBP|JPY)?\s*([+-]?\d+(?:,\d{3})*(?:\.\d+)?)\s*(MOP|HKD|CNY|RMB|USD|EUR|GBP|JPY)?',text.replace('**',''),re.I):
            code = (pre or post).upper().replace('RMB','CNY')
            if not code and len(self.result_fields)==1:
                code = next(iter(self.result_fields))
            key = {'期初余额':'opening','账面余额':'balance','实际余额':'actual_balance','实际可用余额':'actual_balance','实际可用':'actual_balance','可用余额':'actual_balance'}[label]
            values = self.result_fields.get(code,{}).get(key,set())
            if self.result_fields and (not values or (len(self.contexts.get(code,()))>1 and len(values)>1)
                    or len(num)>24 or Decimal(num.replace(',','')) not in values):
                return 'field',_HINTS['field']
        missing = [f'第{i+1}项'+_REQUIRE[k][0] for i,k in enumerate(self.goals) if i not in self.done]
        if missing and not re.fullmatch(r'(?:请(?:问|提供|确认|补充|指定)|需要你确认)[^。！？!\d]{1,100}[？?。]?',text.strip()):
            return 'coverage','尚无以下子任务的查询依据：'+'、'.join(missing)+'。'
        return '', ''
