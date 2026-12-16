"""共用资金计划科目建议、补充预测与已生成工作表的读取。"""
from functools import lru_cache
from pathlib import Path
import re
import runpy
from types import SimpleNamespace

from desk_forecast import subject


@lru_cache(maxsize=1)
def catalog():
    import openpyxl
    config = Path(__file__).resolve().parent.parent/'.workbuddy/skills/monthly-cashflow-plan/scripts/config.py'
    if not config.is_file():
        raise ValueError('未安装月度资金计划配置')
    c = SimpleNamespace(**runpy.run_path(str(config)))
    wb = openpyxl.load_workbook(c.SEED, read_only=True, data_only=True)
    try:
        codes = {n:dict(id=n, name=str(row[1]).strip(), number=row[0],
                        direction='in' if n in c.IN_ROWS else 'out')
                 for n,row in enumerate(wb.active.iter_rows(min_col=2,max_col=3,max_row=140,values_only=True),1)
                 if row[1] and n in c.IN_ROWS|c.OUT_ROWS and n not in c.FORMULAS}
    finally:
        wb.close()
    return c, codes


def explicit(project, direction, codes):
    match = re.match(r'^【计划(\d{1,3})】',project or '')
    code = int(match[1]) if match else None
    return code if codes.get(code,{}).get('direction')==direction else None


def fallback(text, direction):
    # 公司正则未命中时才使用通用业务词，收付分开。
    choices = ([(r'退税|税费返还',20),(r'投标保证金',23),(r'补贴|专项资金',24),
                (r'租金|物业费|房租',15),(r'利息|结息',25)] if direction=='in' else
               [(r'工资|薪金|薪酬|奖金|绩效',40),(r'社保|公积金|年金|五险一金',41),
                (r'福利|工作餐|体检',42),(r'增值税',45),(r'城建税|教育附加',46),
                (r'所得税',47),(r'房租|租金|物业费|物业管理',50),(r'水电|水费|电费',51),
                (r'办公|快递|文具|打印纸|宽带|话费|网费',52),(r'接待|招待',53),
                (r'出差|差旅|交通费|机票|高铁票',54),(r'汽车|车险|汽油费',55),
                (r'中介|审计|律师|评估|咨询',56),(r'银行手续费',58)])
    hits = {n for pattern,n in choices if re.search(pattern,text)}
    return next(iter(hits)) if len(hits)==1 else None


def suggest(db, cid, rows):
    c,codes = catalog()
    rules = list(db.execute("select direction,keyword,code from desk_rule where company_id=? and code!='' order by id desc",(cid,)))
    result = []
    for row in rows:
        direction = row.get('direction')
        if direction not in ('in','out'):
            raise ValueError('请确认收支方向')
        text = str(row.get('text','')).strip()
        full = text+' '+str(row.get('party') or '')
        code = explicit(row.get('project'),direction,codes)
        reason = '已指定'
        if not code:
            code = next((int(n) for dr,kw,n in rules if dr==direction and kw in full),None)
            reason = '记账规则'
        if not code:
            key = 'rules_in' if direction=='in' else 'rules_out'
            code = next((n for regex,n in c.COMPANIES[cid][key] if re.search(regex,full)),None)
            reason = '公司规则'
        if not code:
            code = fallback(text,direction)
            reason = '摘要关键词' if code else '待确认'
        if code == c.EXCL or any(k in full for k in c.EXCL_DEC.get(cid,())):
            code,reason = None,'不计入计划'
        result.append(dict(code=code,reason=reason))
    return dict(items=result,codes=list(codes.values()),currency=c.COMPANIES[cid]['cur'])


def extras(db, cid, month):
    if not db.execute("select 1 from sqlite_master where name='desk_extra'").fetchone():
        return []
    return [dict(r) for r in db.execute('select * from desk_extra where company_id=? and month=? order by id',(cid,month))]


def save_extra(db, cid, month, d, cents):
    rid = int(d.get('id') or 0)
    if rid and not any(r['id']==rid for r in extras(db,cid,month)):
        raise ValueError('该预测项目已变化，请重新打开')
    if d.get('remove') and rid:
        db.execute('delete from desk_extra where id=? and company_id=? and month=?',(rid,cid,month))
        return
    _,codes = catalog()
    text = str(d.get('text') or '').strip()
    amount = cents(d.get('amount'))
    code = int(d.get('code') or 0)
    if not text or len(text)>300 or amount<=0:
        raise ValueError('请填写摘要和正数金额')
    if code not in codes or codes[code]['direction']!=d.get('direction'):
        raise ValueError('请选择对应收支方向的计划科目')
    if cid==10 and code==22:
        raise ValueError('本公司下拨收入按支出自动计算，请录入预计支出')
    db.execute("""create table if not exists desk_extra(id integer primary key autoincrement,
        company_id integer, month text, text text, direction text, code integer, amount integer, additional integer)""")
    values = (text,d['direction'],code,amount,int(d.get('additional') is True))
    if rid:
        db.execute('update desk_extra set text=?,direction=?,code=?,amount=?,additional=? where id=?',(*values,rid))
    else:
        db.execute('insert into desk_extra(text,direction,code,amount,additional,company_id,month) values(?,?,?,?,?,?,?)',
                   (*values,cid,month))


def supplement(lines, additions, rows, month):
    # 每条手工预测只替换一条同摘要的自动预测；已入账和未兑付永远不从账面扣除。
    used = set()
    for add in additions:
        k, text = add['code'], subject(add['text'])
        group = lines.setdefault(k,[])
        add['estimate'] = add['amount']/100
        add['reason'] = '额外新增' if add['additional'] else '新增预测'
        if add['additional'] or not text:
            continue
        paid = [r for r in rows if r['date'][:7]==month and r['code']==k and r['id'] not in used
                and subject(r['text'])==text]
        if paid:
            found = min(paid,key=lambda r:abs(abs(r['converted'])-add['estimate']))
            used.add(found['id'])
            add.update(estimate=0,reason='已发生或未兑付 #'+str(found['id']))
            continue
        auto = [r for r in group if not r.get('matched') and r['estimate'] and subject(r['text'])==text]
        if auto:
            found = min(auto,key=lambda r:abs(r['estimate']-add['estimate']))
            found.update(estimate=0,reason='已被手工预测替换')
            add['reason'] = '替换同摘要预测'


def sheet_data(path):
    import openpyxl
    wb = openpyxl.load_workbook(path,data_only=True)
    try:
        ws = wb.active
        return dict(title=ws['B3'].value,meta=[ws[k].value for k in ('B5','D5','E5')],
                    headers=[ws[k].value for k in ('B6','C6','D6','E6')],
                    rows=[dict(values=[cell.value for cell in row],
                               colors=[cell.fill.fgColor.rgb[-6:] if cell.fill.fgColor.type=='rgb'
                                       and cell.fill.patternType=='solid' else 'FFFFFF' for cell in row])
                          for row in ws.iter_rows(min_row=8,max_row=140,min_col=2,max_col=5)])
    finally:
        wb.close()


def apply_projects(db, c, labels, agg, pend, spec, detail, since):
    """只重分配已明确指定科目的流水，不改日记账或换汇、内部划转口径。"""
    projects = {r[0]:r[1:] for r in db.execute("""select id,project,pending,debit,credit from entries
        where date>=? and project like '【计划%】%'""",(since,))}
    if not projects:
        return
    _, codes = catalog()
    for r in detail:
        if r[4] not in projects or r[12] in ('整组剔除','换汇剔除'):
            continue
        project,pending,debit,credit = projects[r[4]]
        net = (debit or 0)-(credit or 0)
        code = explicit(project,'in' if net>=0 else 'out',codes)
        if not code or code==r[10]:
            continue
        cid,m = r[0],r[3][:7]
        converted = net*c.RATE[r[2]]/(c.RATE['CNY'] if c.COMPANIES[cid]['cur']=='CNY' else 1)
        target = pend if pending else agg
        one = not pending and any(word in r[5]+' '+r[6] for word in c.ONEOFF+c.ONEOFF_EXTRA.get(cid,()))
        for k,factor in [(r[10],-1),(code,1)]:
            if not isinstance(k,int):
                continue
            key = (cid,m,k)
            value = factor*(-converted if k in c.OUT_ROWS else converted)
            target[key] = target.get(key,0)+value
            if one:
                spec[key] = spec.get(key,0)+value
        r[10:14] = [code,labels.get(code,''),'未兑付支票' if pending else '一次性' if one else '计入','日记账指定项目']
