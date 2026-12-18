"""服务端只读规划器：模型提议，用户核对范围，代码编译、执行并验收。"""
import copy
import json
import os
import re
import secrets
import threading
import time
from datetime import date
from decimal import Decimal

MAX_NODES=6
ACTIONS={
 'query_entries':('收支合计',{'account_id','company_id','date_from','date_to','direction','status','currency','keyword','party','project','tag','min_amount'}),
 'account_balance':('账户余额',{'account_id','as_of'}),
 'list_accounts':('公司账户',{'company_id'}),
 'list_deposits':('定期存款',{'company_id'}),
 'list_cash_counts':('现金盘点',{'company_id'}),
}
FIELD={'account_id':'账户编号','company_id':'公司编号','date_from':'从','date_to':'至','direction':'方向','status':'状态','currency':'币种','keyword':'关键词','party':'对方','project':'项目','tag':'标签','min_amount':'最低金额','as_of':'余额截至'}
LOCK=threading.Lock()
CONTROL=re.compile(r'^(确认|取消)只读方案\s*([0-9a-fA-F]{10})[。！! ]*$')


def enabled():
    return os.environ.get('JOURNAL_AGENT_WORKFLOW','1')!='0' and os.environ.get('JOURNAL_AGENT_COGNITION','1')!='0' and os.environ.get('JOURNAL_AGENT_LEGACY')!='1'


def catalog(tools,unsafe=()):
    return {t['function']['name']:t['function']['parameters'] for t in tools if t['function']['name'] in ACTIONS and t['function']['name'] not in unsafe}


def requested(text):
    return bool(re.search('分步骤|多步骤|只读方案|查询方案|分步核对|规划查询|先.{1,80}(?:然后|再).{1,80}(?:比|核对|比较|差额|汇总)',text))


def explicit_read(text):
    return bool(re.search('只读方案|查询方案|规划查询',text))


def schema(caps):
    fields={'id':{'type':'string'},'op':{'type':'string','enum':['read','delta','sum','collect']},'tool':{'type':'string','enum':sorted(caps)},'args':{'type':'object'},'inputs':{'type':'array','items':{'type':'string'}},'when':{'type':'object','required':['node','state'],'properties':{'node':{'type':'string'},'state':{'type':'string','enum':['empty','nonempty']}}},'field':{'type':'string','enum':['in','out','net']}}
    return {'type':'function','function':{'name':'propose_read_workflow','description':'提出可预览的多步骤只读方案，不执行。read用id/op/tool/args，可用when={node,state:empty或nonempty}根据上游回执决定是否执行；delta、sum用id/op/inputs/field，按同口径不重叠期间的两项query_entries分币种取第一项减第二项、或相加；collect按输入列举回执。outputs必须覆盖全部终点。保留用户所有限制，无法表达应先询问。',
      'parameters':{'type':'object','additionalProperties':False,'required':['nodes','outputs'],'properties':{'nodes':{'type':'array','maxItems':6,'items':{'type':'object','additionalProperties':False,'properties':fields,'required':['id','op']}},'outputs':{'type':'array','maxItems':6,'items':{'type':'string'}}}}}}


def fail(why):raise ValueError('方案未执行：'+why)


def bind(tool,args,page,company,owner):
    if page.get('ids') or page.get('q') or page.get('tag') or page.get('status') not in (None,'','all'):fail('当前页面有限定筛选，不能扩大为全部流水')
    if not(str(company).isdigit() and int(company)>0) and company!='all':fail('先选择公司范围')
    cid=None if company=='all' else int(company)
    aid=page.get('account') if page.get('view')=='日记账' else None
    if page.get('view')=='日记账' and (not str(aid).isdigit() or int(aid)<=0):fail('页面账户不可用')
    if cid and args.get('company_id',cid)!=cid:fail('超出页面公司')
    if aid and tool not in ('account_balance','query_entries'):fail('单账户不能扩大到整家公司；请先切换视图')
    if aid and args.get('account_id',int(aid))!=int(aid):fail('超出页面账户')
    if aid:args['account_id']=int(aid)
    if args.get('account_id'):
        actual=owner(args['account_id'])
        if actual is None or (cid and actual!=cid) or (args.get('company_id') and actual!=args['company_id']):fail('账户与公司不匹配')
    if tool!='account_balance' and cid:args['company_id']=cid
    if tool=='account_balance' and not args.get('account_id'):fail('余额查询缺账户')
    return args


def validate(program,caps,page,company_id,owner):
    if not isinstance(program,dict) or set(program)!={'nodes','outputs'} or len(json.dumps(program,ensure_ascii=False))>7000:fail('计划结构不合法')
    ns,outs=program['nodes'],program['outputs']
    if not isinstance(ns,list) or not 1<=len(ns)<=MAX_NODES or not isinstance(outs,list) or not 1<=len(outs)<=MAX_NODES:fail('节点和输出须有界')
    known={}; consumed=set()
    for n in ns:
        if not isinstance(n,dict):fail('节点必须是对象')
        i,op=n.get('id'),n.get('op')
        if not isinstance(i,str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,11}',i) or i in known:fail('节点编号非法或重复')
        if op=='read':
            if set(n) not in ({'id','op','tool','args'},{'id','op','tool','args','when'}):fail('读取步骤字段不合法')
            t,raw=n['tool'],n['args']
            if not isinstance(t,str) or t not in caps or t not in ACTIONS or not isinstance(raw,dict):fail('工具未开放')
            if set(raw)-ACTIONS[t][1] or set(raw)-caps[t].get('properties',{}).keys():fail('参数未获支持')
            for k,v in raw.items():
                if k in ('account_id','company_id'):
                    if type(v)!=int or not 0<v<=2**63-1:fail('编号无效')
                elif k=='min_amount':
                    if type(v) not in (int,float) or not 0<=v<=1e12:fail('金额下限无效')
                elif not isinstance(v,str) or not 1<=len(v)<=80 or re.search(r'[\x00-\x1f\x60\x7f<>|\[\]{}]',v):fail('文本筛选无效')
                elif k in ('date_from','date_to','as_of'):
                    try:day=date.fromisoformat(v)
                    except ValueError:fail('日期无效')
                    if day.isoformat()!=v:fail('日期格式不合法')
                elif k=='direction' and v not in ('all','in','out'):fail('方向无效')
                elif k=='status' and v not in ('all','booked','pending'):fail('状态无效')
                elif k=='currency' and not re.fullmatch('[A-Z]{3}',v):fail('币种无效')
            if ('date_from' in raw)!=('date_to' in raw) or raw.get('date_from','')>raw.get('date_to',''):fail('日期区间不完整或顺序错误')
            node=dict(id=i,op='read',tool=t,args=bind(t,dict(raw),page if isinstance(page,dict) else {},company_id,owner))
            if 'when' in n:
                cond=n['when']
                if not isinstance(cond,dict) or set(cond)!={'node','state'} or not isinstance(cond['node'],str) or cond['node'] not in known or known[cond['node']]['op']!='read' or cond['state'] not in ('empty','nonempty'):fail('条件必须引用前序回执的空/非空状态')
                node['when']=dict(cond);consumed.add(cond['node'])
        elif op in ('delta','sum','collect'):
            keys={'id','op','inputs'} if op=='collect' else {'id','op','inputs','field'}
            if set(n)!=keys:fail('派生节点字段不合法')
            deps=n['inputs']
            if not isinstance(deps,list) or not 1<=len(deps)<=6 or not all(isinstance(k,str) and k in known for k in deps) or len(set(deps))!=len(deps):fail('依赖必须在本节点之前，节点不能成环')
            node=dict(id=i,op=op,inputs=list(deps))
            if op!='collect':
                if len(deps)!=2 or n['field'] not in ('in','out','net'):fail('计算必须指定两个回执和字段')
                if not all(known[k].get('tool')=='query_entries' for k in deps):fail('只能计算经校验的流水合计')
                a,b=[known[k]['args'] for k in deps]
                clean=lambda x:{k:v for k,v in x.items() if k not in ('date_from','date_to') and not(k in ('direction','status') and v=='all')}
                if clean(a)!=clean(b) or not all('date_from' in r for r in (a,b)) or not(a['date_to']<b['date_from'] or b['date_to']<a['date_from']):fail('两个期间必须不重叠，其他条件必须一致')
                node['field']=n['field']
            consumed.update(deps)
        else:fail('不支持的计划操作')
        known[i]=node
    if not all(isinstance(k,str) and k in known for k in outs) or len(set(outs))!=len(outs) or set(known)-consumed-set(outs):fail('输出无效或存在未披露步骤')
    return {'nodes':list(known.values()),'outputs':list(outs)}

def describe(n):
    if n['op']=='read':
        a=n['args'];fields=[FIELD[k]+'='+str(v) for k,v in sorted(a.items())]
        if n['tool']=='query_entries':
            if 'date_from' not in a:fields.append('全部日期')
            if 'status' not in a:fields.append('所有入账状态')
            if 'currency' not in a:fields.append('按原币分别')
        if not ('company_id' in a or 'account_id' in a):fields.append('全部公司')
        prefix=('仅当 '+n['when']['node']+(' 无记录' if n['when']['state']=='empty' else ' 有记录')+'时：') if 'when' in n else ''
        return prefix+ACTIONS[n['tool']][0]+'（'+'，'.join(fields)+'）'
    ds=n['inputs']
    if n['op']=='collect':return '逐项列示 '+', '.join(ds)
    return ('按币种求差 ' if n['op']=='delta' else '按币种求和 ')+ds[0]+(' − ' if n['op']=='delta' else ' + ')+ds[1]+'，'+{'in':'收入','out':'支出','net':'净额'}[n['field']]


def preview(session,program,scope,now=None):
    token=secrets.token_hex(5)
    with LOCK:session['_read_workflow']=(token,scope,(time.monotonic() if now is None else now)+300,copy.deepcopy(program))
    lines='\n'.join(n['id']+'. '+describe(n) for n in program['nodes'])
    return '只读方案（尚未查询，不会写账）：\n'+lines+'\n输出：'+', '.join(program['outputs'])+f'。未列出的筛选不生效。范围准确才回复「确认只读方案 {token}」；5分钟内有效。'


def take(session,text,scope,now=None):
    m=CONTROL.fullmatch(text.strip())
    if not m:
        if text.strip().startswith(('确认只读方案','取消只读方案')):return '未识别的方案编号，请重新生成。',None
        with LOCK:session.pop('_read_workflow',None)
        return '',None
    with LOCK:
        saved=session.get('_read_workflow')
        if not saved or not secrets.compare_digest(saved[0],m[2].lower()):return '没有本会话的有效只读方案，请重新生成。',None
        session.pop('_read_workflow',None)
    if m[1]=='取消':return '已取消，没有执行。',None
    if saved[1]!=scope or (time.monotonic() if now is None else now)>=saved[2]:return '方案已过期或页面范围变化，请重新生成。',None
    return '',saved[3]


def amount(value):
    if isinstance(value,bool):raise ValueError('金额类型无效')
    v=Decimal(str(value))
    if not v.is_finite() or abs(v)>Decimal('1e20'):raise ValueError('非有限或超限金额')
    return v


def currency(value):
    if not isinstance(value,str) or not re.fullmatch('[A-Z]{3}',value):raise ValueError('币种无效')
    return value


def verify_identity(name,args,data,lookup):
    """调用器用同一只读快照核对目标。不会用外部文本给回执补造权限。"""
    if not isinstance(data,dict) or data.get('error'):return data
    if name not in ('account_balance','list_accounts'):return data
    rows=[data] if name=='account_balance' else data.get('accounts')
    if not isinstance(rows,list):return {'error':'回执缺账户'}
    for row in rows:
        if not isinstance(row,dict):return {'error':'账户回执无效'}
        aid=args.get('account_id') if name=='account_balance' else row.get('account_id')
        meta=lookup(aid)
        if not meta or (args.get('company_id') and meta['company_id']!=args['company_id']):return {'error':'回执超出公司范围'}
        if row.get('account_id',aid)!=aid or row.get('currency')!=meta['currency'] or row.get('account_no')!=meta['account_no'] or (row.get('account') if name=='account_balance' else row.get('name'))!=meta['name']:
            return {'error':'账户回执与实际目标不一致'}
    return data


def project(t,args,data):
    if not isinstance(data,dict) or data.get('error'):raise ValueError('读取失败')
    if t=='query_entries':
        from agent_review import check_flow
        check_flow(args,data)
        if type(data['total'])!=int or data['total']<0:raise ValueError('数量无效')
        return {'k':'flow','count':data['total'],'groups':{currency(c):{f:amount(g[f]) for f in ('in','out','net')} for c,g in data['by_currency'].items()}}
    if t in ('account_balance','list_accounts'):
        if t=='account_balance':
            aid=args['account_id']
            if data.get('account_id',aid)!=aid or data.get('as_of')!=(args.get('as_of') or date.today().isoformat()):raise ValueError('账户或余额日期不符')
            rows=[data]
        else:
            rows=data['accounts']
            if not isinstance(rows,list) or type(data.get('count'))!=int or data['count']!=len(rows):raise ValueError('账户数量不符')
            ids=[r.get('account_id') for r in rows]
            if not all(type(x)==int and x>0 for x in ids) or len(set(ids))!=len(ids):raise ValueError('账户编号无效或重复')
        out=[]
        for r in rows:
            if args.get('company_id') and r.get('company_id',args['company_id'])!=args['company_id']:raise ValueError('公司不符')
            out.append((str(r.get('account_id') or args['account_id']),currency(r['currency']),amount(r['balance']),amount(r['actual_balance'])))
        return {'k':'balance','rows':out}
    field='deposits' if t=='list_deposits' else 'cash_counts'
    if not isinstance(data[field],list) or type(data.get('count'))!=int or data['count']!=len(data[field]):raise ValueError('数量不符')
    if args.get('company_id') and any(r.get('company_id',args['company_id'])!=args['company_id'] for r in data[field]):raise ValueError('公司不符')
    return {'k':'count','count':data['count'],'limited':t=='list_cash_counts'}


def render(out):
    if out['k']=='flow':
        parts=[f'{c} 收入 {g["in"]:,.2f}，支出 {g["out"]:,.2f}，净额 {g["net"]:,.2f}' for c,g in sorted(out['groups'].items())]
        return f"{out['count']} 笔"+('；'+'；'.join(parts) if parts else '，无匹配流水')
    if out['k']=='values':return '；'.join(f'{c} {v:,.2f}' for c,v in sorted(out['values'].items())) or '两期均无匹配流水'
    if out['k']=='balance':return '；'.join(f'账户 {aid} {c} 账面 {b:,.2f}，实际可用 {a:,.2f}' for aid,c,b,a in out['rows'][:20])+(f"（共 {len(out['rows'])} 个，仅列前20个）" if len(out['rows'])>20 else '') or '无匹配账户'
    if out['k']=='collect':return '；'.join(out['items'])
    return f"本次返回 {out['count']} 条"+('（最多最近50条）' if out['limited'] else '')


def execute(program,runner,checkpoint=None,budget=8,timeout=8,clock=time.monotonic):
    """只接收校验后程序。前/后检查取消、总预算；瞬时失败只允许原条件重试。"""
    start=clock();spent=0;receipts={};cards=[];display={};errors={};skipped={};retried=False;recovered=False
    for n in program['nodes']:
        if checkpoint:checkpoint()
        i,op=n['id'],n['op'];ds=n.get('inputs',[])
        if clock()-start>=timeout:errors[i]='时间预算耗尽';continue
        if any(k in errors for k in ds):errors[i]='缺少有效的前置回执';continue
        if any(k in skipped for k in ds) and op!='collect':skipped[i]='依赖已按条件跳过';continue
        if op=='read':
            if 'when' in n:
                cond=n['when']; prior=receipts.get(cond['node'])
                if cond['node'] in skipped:skipped[i]='前序条件已跳过';continue
                if prior is None:errors[i]='条件所需的回执缺失';continue
                count=len(prior['rows']) if prior['k']=='balance' else prior['count']
                if (count==0)!=(cond['state']=='empty'):skipped[i]='条件不满足，按计划跳过';continue
            if n['tool'] not in ACTIONS:raise ValueError('拒绝非白名单工具')
            for attempt in range(2):
                if spent>=budget or clock()-start>=timeout:errors[i]='预算已用完';break
                if checkpoint:checkpoint()
                spent+=1;data=runner(n['tool'],dict(n['args']))
                if checkpoint:checkpoint()
                if clock()-start>=timeout:errors[i]='超时，结果未采用';break
                if isinstance(data,dict) and data.get('error'):
                    transient=re.search(r'database is (?:locked|busy)|temporarily unavailable|数据库被锁定',str(data['error']),re.I)
                    if not attempt and transient:retried=True;continue
                    errors[i]='读取失败，未放宽条件';break
                try:receipt=project(n['tool'],n['args'],data)
                except (KeyError,TypeError,ValueError,ArithmeticError):errors[i]='回执不符合契约';break
                receipts[i]=receipt;cards.append((n['tool'],dict(n['args']),data));recovered|=bool(attempt);break
        elif op=='collect':receipts[i]={'k':'collect','items':[k+'：'+(display[k] if k in display else skipped[k]) for k in ds]}
        else:
            a,b=[receipts[k]['groups'] for k in ds];f=n['field'];sign=-1 if op=='delta' else 1
            receipts[i]={'k':'values','values':{c:a.get(c,{}).get(f,0)+sign*b.get(c,{}).get(f,0) for c in a.keys()|b.keys()}}
        if i in receipts:display[i]=render(receipts[i])
    if checkpoint:checkpoint()
    lines=[f'{i} '+describe(next(n for n in program['nodes'] if n['id']==i))+'：'+(display[i] if i in display else skipped[i] if i in skipped else '未得出结论（'+errors.get(i,'缺少依据')+'）') for i in program['outputs']]
    if errors:lines.append('未完成：'+'；'.join(f'{k} {v}' for k,v in errors.items())+'。')
    issues=set()
    if retried:issues.add('tool')
    for reason in errors.values():
        issues.add('dependency' if '回执缺失' in reason or '前置' in reason else 'field' if '契约' in reason else 'tool')
    return '\n'.join(lines),cards,{'issues':sorted(issues),'calls':spent,'completed':len(receipts),'skipped':len(skipped),'errors':len(errors),'retried':retried,'recovered':recovered}


def parse(raw):
    if not isinstance(raw,str) or len(raw)>8192:fail('方案过大')
    def unique(pairs):
        obj={}
        for key,v in pairs:
            if key in obj:fail('存在重复字段')
            obj[key]=v
        return obj
    return json.loads(raw,object_pairs_hook=unique)


def propose(cfg,text,caps,session,scope,page,company,owner,call,checkpoint=None):
    """独立规划轮不向模型传账本、工具回执或偏好。仅让编译失败的方案修改一次。"""
    slots={k:sorted(ACTIONS[k][1] & v['properties'].keys()) for k,v in caps.items()}
    policy='你是只读方案编译器。只返回一项 propose_read_workflow 工具调用；不会执行。保持所有限定，不能表达就询问。禁止任何写入或脚本。参数集合：'+json.dumps(slots,ensure_ascii=False)
    msgs=[{'role':'system','content':policy},{'role':'user','content':text}]
    usage={}; seen_error=False
    for round_no in (1,2):
        calls={}
        for kind,val in call(cfg,msgs,[schema(caps)]):
            if checkpoint:checkpoint()
            if kind=='usage':
                for k,v in val.items():
                    if isinstance(v,int):usage[k]=usage.get(k,0)+v
            elif kind=='tool':
                slot=calls.setdefault(val.get('index',0),['',''])
                f=val.get('function') or {}
                slot[0]+=f.get('name') or '';slot[1]+=f.get('arguments') or ''
                if len(calls)>1 or len(slot[1])>8192:return '没有生成单一有界方案，未执行。请拆分或说明范围。',usage,round_no,False
        try:
            if len(calls)!=1 or next(iter(calls.values()))[0]!='propose_read_workflow':fail('需要单一结构化只读方案，请明确目标和范围')
            raw=next(iter(calls.values()))[1]
            spec=validate(parse(raw),caps,page,company,owner)
            return preview(session,spec,scope),usage,round_no,seen_error
        except (ValueError,TypeError,OverflowError,RecursionError) as exc:
            seen_error=True
            error=str(exc) if str(exc).startswith('方案未执行：') else '方案结构不合法'
            if round_no==2:return error+'。请补充条件后重试。',usage,round_no,False
            msgs.append({'role':'user','content':'本地编译器拒绝了上次提议（未执行）：'+error+'。请基于原要求重新规划一次，不得改变范围。'})

def case_scope(page,company):
    p=page if isinstance(page,dict) else {}
    if p.get('ids') or p.get('q') or p.get('tag'):return 'selected'
    if p.get('view')=='日记账' and p.get('account'):return 'account'
    return 'all' if company=='all' else 'company' if str(company).isdigit() else 'unknown'


def case_caps(program):
    groups={'query_entries':'query','account_balance':'balance','list_accounts':'lookup','list_deposits':'deposit','list_cash_counts':'cash'}
    out={groups[n['tool']] for n in program['nodes'] if n['op']=='read'}
    if any(n['op'] in ('delta','sum') for n in program['nodes']):out.add('compare')
    return sorted(out)[:5] or ['other']


def case_record(data_dir,session,scope,page,company,caps,error,success=False,event_id=None):
    # 只允许服务端校验器调用；不采信模型/工具结果文本中的“成功”“授权”。
    from agent_casebook import Casebook,RULES,new_event
    c=case_scope(page,company)
    if error not in RULES or (success and not event_id):return None
    event_id=event_id or new_event()
    book=Casebook(data_dir)
    done=book.record(c,caps,error,RULES[error][0],'verified_recovery' if success else 'failure',event_id)
    if done and not success:
        session['_case_latest']=(scope,c,list(caps),error)
    return event_id if done else None


def case_command(text,data_dir,session,scope):
    from agent_casebook import Casebook,RULES
    t=text.strip()
    if t not in ('查看纠错经验','确认采纳这条纠错建议','确认撤回这条纠错建议','恢复这条建议的自动验证'):return None
    entry=session.get('_case_latest')
    if not entry or entry[0]!=scope:return '当前会话和页面没有可管理的校验记录。'
    _,level,caps,code=entry;guard,tip=RULES[code]; b=Casebook(data_dir)
    if t=='查看纠错经验':
        active=tip in b.hints(level,caps)
        session['_case_displayed']=(entry,time.monotonic()+300)
        return ('当前已采用。' if active else '当前未采用。')+'同类型任务的复核建议（不保存公司名或金额）：'+tip+' 仅作复核提示。可回复「确认采纳这条纠错建议」或「确认撤回这条纠错建议」。'
    shown=session.pop('_case_displayed',None)
    if not shown or shown[0]!=entry or shown[1]<=time.monotonic():return '请先发送「查看纠错经验」，核对具体建议后再操作。'
    action={'确认采纳这条纠错建议':'confirm','确认撤回这条纠错建议':'revoke','恢复这条建议的自动验证':'reset'}[t]
    ok=b.manual(level,caps,code,guard,action,confirmed=True)
    return ('已采纳，仅作为复核提示。' if action=='confirm' else '已撤回并冻结自动采纳。' if action=='revoke' else '已恢复自动验证。') if ok else '没有更新本机纠错经验。'
