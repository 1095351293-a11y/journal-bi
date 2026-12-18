"""工具执行前后独立检查。纠错只允许重新查数，不重新发起写入。"""
import json
import re
from decimal import Decimal, InvalidOperation


class InconsistentResult(ValueError):
    pass


def cents(value):
    return int(round(Decimal(str(value))*100))


def check_flow(args, data):
    """校验分页边界、借贷、币种、账户与状态。只有全量页才逐行与统计核对。"""
    def require(condition):
        if not condition:
            raise InconsistentResult('流水明细与筛选范围或合计不符，请重新查询。')

    rows = data['entries']
    groups = data['by_currency']
    require(data['total'] == sum(v['count'] for v in groups.values()))
    require(data['returned'] == len(rows) <= data['total'])
    for group in groups.values():
        require(cents(group['in'])-cents(group['out']) == cents(group['net']))
    for key, col in (('sum_in','in'),('sum_out','out'),('net','net')):
        if len(groups)>1:
            require(data[key] is None)
        else:
            require(cents(data[key]) == sum(cents(g[col]) for g in groups.values()))
    sums = {}
    for row in rows:
        for key in ('account_id','company_id'):
            if args.get(key):
                require(int(args[key]) == row[key])
        require(row['currency'] in groups)
        if args.get('currency'):
            require(row['currency'] == args['currency'].upper())
        require((args.get('date_from') or '') <= row['date'] <= (args.get('date_to') or '9999-12-31'))
        if args.get('status') in ('booked','pending'):
            require(row['pending'] == (args['status']=='pending'))
        if args.get('direction') in ('in','out'):
            require(row['debit_in' if args['direction']=='in' else 'credit_out']>0)
        total = sums.setdefault(row['currency'],[0,0,0])
        total[0] += 1
        total[1] += cents(row['debit_in'])
        total[2] += cents(row['credit_out'])
    if data['total']==len(rows):
        require(sums == {cur:[g['count'],cents(g['in']),cents(g['out'])] for cur,g in groups.items()})


def check_args(name, args, schema):
    if not isinstance(args,dict):
        raise ValueError('参数必须是对象')
    if name.startswith('mcp__'):
        return
    if name=='compare_periods' and not all(args.get(k) for k in ('a_from','a_to','b_from','b_to')):
        raise ValueError('两期比较需提供完整的四个日期')
    for k in ('account_id','company_id','entry_id'):
        if k in args and (type(args[k]) not in (int,str) or not str(args[k]).isdigit() or not 0<int(args[k])<=2**63-1):
            raise ValueError(k+' 必须是有效的正整数')
    if 'entry_ids' in args and 'entry_ids' in schema.get('properties',{}):
        ids = args['entry_ids']
        if not isinstance(ids,list) or not ids or not all(type(x)==int and x>0 for x in ids):
            raise ValueError('请提供有效的流水编号列表')
        if len(ids)!=len(set(ids)):
            raise ValueError('流水编号重复，请核对目标后重试')
    if name in ('query_entries','aggregate_entries','analyze_flows','company_summary','compare_periods'):
        unknown = set(args)-set(schema.get('properties',{}))
        if unknown:
            raise ValueError('不支持的筛选条件 '+ '、'.join(sorted(unknown))+'，请改用支持的参数，不能忽略用户限定')


def operation_key(name, args):
    """内部标记不属于模型参数。同一操作的 12、12.0 和字符串金额视为相同。"""
    args = {k:v for k,v in args.items() if not k.startswith('__')}
    if name.startswith('propose_') and 'amount' in args:
        try:
            args['amount'] = str(Decimal(str(args['amount']).replace(',','')).normalize())
        except InvalidOperation:
            pass
    if name.startswith('propose_'):
        for k in ('entry_id','account_id','company_id'):
            if k in args:
                args[k] = str(args[k])
        if isinstance(args.get('entry_ids'),list):
            args['entry_ids'] = sorted(args['entry_ids'],key=str)
    return name+'|'+json.dumps(args,sort_keys=True,ensure_ascii=False)


# 只校验能从返回字段直接对照的金额，不把日期、账号、百分比和派生指标当成原始金额。
_CURRENCY = r'MOP|CNY|HKD|USD|EUR|GBP|JPY|RMB'
_NUMBER = r'[+-]?\d+(?:,\d{3})*(?:\.\d+)?'
_MONEY = re.compile(r'(?:(合计|总计|余额|收入|支出|净额|共计)\s*(?:是|为|[:：])?\s*)?'
                    rf'(?<![a-z])({_CURRENCY})?\s*({_NUMBER})\s*({_CURRENCY}|元|块)?'
                    r'(?!\s*(?:[\d%％年月日笔个万亿倍/:-]|\.\d))',re.I)
_CLAIM = re.compile(r'(?:已(?:经)?|成功)(?:为你|帮你|为您|帮您)?(?:生成草稿|起草|改好|修改|调整|删除|'
                    r'更新|写入|记好|记账|添加|新增|导入|撤销|撤回|合并)|记好了|完成记账|(?:操作|记账|写入|删除|修改)成功')
FLOW_TOOLS = {'query_entries','account_balance','company_summary','aggregate_entries','compare_periods','analyze_flows'}
_READ = FLOW_TOOLS | {'data_overview','system_info','read_attachment'}


class Review:
    def __init__(self, needs_data=False, selection=None):
        self.needs_data = needs_data
        self.checked = bool(selection)
        self.amounts = {}
        self.totals = {}
        self.has_flows = False
        self.counts = set()
        self.verified = ''
        self.queries = 0
        self.corrected = False
        self.last_error = ''
        self.write_errors = []
        self.no_change = ''
        self.flow_plan = None
        if selection:
            self.observe('query_entries', selection['result'])

    def observe(self, name, data):
        if (name not in _READ and not name.startswith('list_')) or not isinstance(data,dict):
            return
        self.checked = True
        if name=='data_overview':
            data = data['entries']
        if name not in (FLOW_TOOLS | {'data_overview','list_accounts','list_deposits'}) or name=='analyze_flows':
            return
        self.has_flows |= name in FLOW_TOOLS or name=='data_overview'
        if name=='query_entries':
            for key in ('total','returned','pending_count'):
                if key in data:
                    self.counts.add(data[key])
            self.counts.update(g['count'] for g in data.get('by_currency',{}).values())
        if name=='list_deposits':
            for row in data.get('deposits',[]):
                self._index(row.get('currency'),row)
        if name=='list_accounts':
            for row in data['accounts']:
                self._index(row['currency'],row)
        if name=='query_entries' and 'by_currency' not in data and data.get('entries'):
            self._index(data['entries'][0]['currency'],{'in':data['sum_in'],'out':data['sum_out']})
        for cur, group in data.get('by_currency',{}).items():
            self._index(cur,group)
        for key in ('entries','rows','compare'):
            for row in data.get(key,[]):
                self._index(row.get('currency'),row)
                if key=='compare':
                    for part in ('period_a','period_b'):
                        self._index(row['currency'],row[part])
        if name=='account_balance':
            self._index(data['currency'],data)
        if name=='company_summary':
            for company in data['summaries']:
                for row in company['flows']+company['balances']:
                    self._index(row['currency'],row)

    def _index(self, currency, obj):
        if currency:
            amounts = self.amounts.setdefault(currency,set())
            for k in ('in','out','net','debit_in','credit_out','balance','actual_balance',
                      'pending_net','opening','principal','interest_est','delta_in','delta_out','delta_net'):
                if obj.get(k) is not None:
                    value = cents(obj[k])
                    amounts.add(value)
                    if k not in ('debit_in','credit_out'):
                        self.totals.setdefault(currency,set()).add(value)
                    if k.startswith('delta_'):
                        amounts.add(abs(value))

    def check_answer(self, text):
        if not self.needs_data:
            return ''
        plain = text.replace('**','').strip()
        if not self.checked:
            if not plain or re.search(r'\d|查无|没有|未查到|未找到|零笔|无记录|没有记录|暂无|无流水',plain):
                return '尚未取得本轮查询依据，请调用匹配的只读工具核实，不能猜测或用旧金额。'
            if not re.search(r'[?？]|请(?:先|提供|确认|指定|补充)|无法|不能|缺少|不确定',plain):
                return '未执行必要的账本查询，请先查询或询问缺少的条件。'
        if self.counts and self.queries==1:
            for number in re.findall(r'(?:合计|总计|共计|共|查到|找到)\s*(\d+)\s*笔',plain):
                if int(number) not in self.counts:
                    return '答复的笔数与查询结果不符，请核对完整合计和当前页笔数。'
        for label, prefix, raw, suffix in _MONEY.findall(plain):
            if not (label or prefix or suffix):
                continue
            key = (prefix or suffix).upper().replace('RMB','CNY')
            pool = self.totals if label in ('合计','总计','共计') else self.amounts
            matches = pool.get(key,()) if key and key not in ('元','块') else set().union(*pool.values())
            value = cents(raw.replace(',',''))
            if not self.has_flows and not self.amounts:
                return '尚未查询到可用于核对的金额，请先查账核实。'
            if not self.amounts and value==0:
                continue
            if value not in matches:
                return '答复中的金额与本轮工具数据不符，请逐币种核对原始金额和合计，不能相加不同币种。'
        return ''

    def finish(self, text, wrote, proposal, receipt_count):
        if self.write_errors and (wrote or proposal):
            done = f'已写入 {receipt_count} 笔。' if receipt_count else '部分操作已执行。' if wrote else ''
            pending = '还有草稿待确认。' if proposal else ''
            return done+pending+'有操作未完成，请核对执行记录。'+self.write_errors[-1][:140]
        if self.write_errors and not wrote and not proposal:
            return '本轮未写入。'+self.write_errors[-1][:160]
        if not wrote and not proposal and self.no_change:
            return self.no_change
        # 已核对的历史状态（如“昨天已记账 2 笔”）不是本轮写入承诺。
        claim = text
        if self.needs_data and self.has_flows and not proposal:
            claim = re.sub(r'(昨天|今天|本月|上月|该笔|这笔|这条|此笔|该流水|这笔流水|\d{1,2}日)已记账|已记账的', '', text)
        if not wrote and (_CLAIM.search(claim) or (proposal and re.search(r'已经?入账|已保存',text))):
            if proposal:
                return '请核对下方草稿后确认。'
            return '本轮未写入。'+(self.last_error[:160] or '请核对所需操作。')
        return text
