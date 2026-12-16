"""隔离调用本机月度制表流程，不覆盖完成表。"""
import json
import base64
from datetime import date
import sqlite3
import sys
import re
from pathlib import Path

import desk_subjects as subjects
from desk_patterns import applicable
from desk_forecast import forecast, history_start, month_number


# BI 资金计划仅覆盖这四家公司。日记账、银行对账仍使用完整公司列表。
PLAN_COMPANIES = frozenset({2, 10, 11, 12})


# 这九个母项原为可直接填入的数值行，上级合计公式只引用母项。
# 有子项时将本级直接发生数与子项相加，明细和净额仍按原始流水核算一次。
PARENT_END = {62:64, 65:68, 87:89, 100:103, 104:109, 110:114, 117:122, 123:130, 131:133}


def with_parent_totals(values):
    result = dict(values)
    for parent, end in PARENT_END.items():
        children = [values.get(n) or 0 for n in range(parent+1,end+1)]
        if any(children):
            result[parent] = round((values.get(parent) or 0)+sum(children),2)
    return result


def format_bi_export(path, month, mode):
    """在写入公式缓存前裁剪临时成表，保留原模板和 D、E 列的公式位置。"""
    import openpyxl
    wb = openpyxl.load_workbook(path)
    ws = wb.active
    try:
        for merged in list(ws.merged_cells.ranges):
            if merged.max_col > 5:
                ws.unmerge_cells(str(merged))
        ws.delete_cols(6, ws.max_column - 5)
        for key, dim in list(ws.column_dimensions.items()):
            if dim.min > 5:
                del ws.column_dimensions[key]
            elif dim.max > 5:
                dim.max = 5
        for col in ('D','E'):
            direct = {n:ws[col+str(n)].value for n in range(62,134)}
            for parent, total in with_parent_totals(direct).items():
                if parent in PARENT_END and total != direct[parent]:
                    ws[col+str(parent)] = total
        ws.merge_cells('B3:E4')
        ws['B3'] = ws['B3'].value.strip()
        ws['D5'] = month[:4] + '年'
        if mode == 'actual':
            ws['D6'] = '本月实际发生数'
        ws.column_dimensions['D'].width = 18
        ws.column_dimensions['E'].width = 20
        ws.row_dimensions[6].height = ws.row_dimensions[7].height = 19
        ws.print_area = 'B3:E140'
        ws.page_setup.scale = None
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        wb.save(path)
    finally:
        wb.close()


def generate(tmp, scripts, month, company, export, selected=''):
    sys.path.insert(0,str(scripts))
    import pipeline as p
    c=p.C
    labels=p.row_labels()
    category_options=[dict(id=k,name=labels.get(k,''),direction='in' if k in c.IN_ROWS else 'out')
                      for k in sorted(c.IN_ROWS|c.OUT_ROWS) if k not in c.FORMULAS]
    if export=='catalog':
        (tmp/'result.json').write_text(json.dumps(dict(codes=category_options)),encoding='utf8')
        return
    # 生成按钮一次性返回预览和已校验的文件，下载时不再读取变化中的账本。
    manual=export=='generate'
    historical=month<date.today().strftime('%Y-%m')
    mode='actual' if historical else 'plan'
    if manual or export:
        export=mode
    c.BASE=str(tmp)
    c.DB=(tmp/'journal.db').as_posix()
    db=sqlite3.connect(c.DB)
    db.row_factory=sqlite3.Row
    c.RATE.update(dict(db.execute('select currency,rate from rates')))
    c.MOP_TO_CNY=round(1/c.RATE['CNY'],4)
    companies=dict(db.execute('select id,name from companies'))
    scope=PLAN_COMPANIES
    ids=[k for k,v in c.COMPANIES.items()
         if k in scope and companies.get(k)==v['name'] and (not company or company==k)]
    if selected:
        wanted={int(n) for n in selected.split(',')}
        if not wanted.issubset(ids):
            raise ValueError('所选公司不在月度资金计划范围内或缺少模板')
        ids=[i for i in ids if i in wanted]
    if not ids:
        raise ValueError('当前公司不在月度资金计划范围内或缺少模板')
    for r in db.execute("select * from desk_rule where code!='' order by id"):
        if r['company_id'] in ids:
            key='rules_in' if r['direction']=='in' else 'rules_out'
            c.COMPANIES[r['company_id']][key].insert(0,(re.escape(r['keyword']),int(r['code'])))
    pm=p.prev_month(month)
    if historical:
        # 临时代付等仅在预测时剔除，历史月份保留已入账的真实收支。
        c.EXCL_DEC={}
    since=pm if historical else history_start(month)
    original=p.classify
    def classify(cid,desc,party,amt):
        return original(cid,desc,party,amt) or subjects.fallback(desc or '', 'in' if amt>=0 else 'out')
    p.classify=classify
    agg,pend,spec,bal,_,detail=p.load(ids,since)
    subjects.apply_projects(db,c,labels,agg,pend,spec,detail,since)
    if historical:
        pending={r[0] for r in db.execute('select id from entries where pending=1 and date>=?',(pm,))}
        detail=[x for x in detail if x[4] not in pending]
        pend={}
    result=dict(month=month,previous=pm,mode=mode,rates=c.RATE,companies=[],codes=category_options,
                excluded=[name for i,name in companies.items() if i in scope and i not in ids and not company and not selected])
    month_index=month_number(month)
    for i in ids:
        cfg=c.COMPANIES[i]
        budget={} if historical else {int(k):v/100 for k,v in db.execute('select code,amount from desk_budget where company_id=? and month=?',(i,month))}
        history=[dict(id=x[4],date=x[3],text=x[5],party=x[6],value=x[7],cur=x[2],
                      converted=x[8],code=x[10],label=x[11],kind=x[12],note=x[13])
                 for x in detail if x[0]==i and x[3][:7]<=month]
        rows=[x for x in history if x['date'][:7] in (month,pm)]
        coverage=len({x['date'][:7] for x in history if 0<month_index-month_number(x['date'])<=12
                      and x['kind'] in ('计入','一次性')})
        learned=[] if historical else applicable(db,i,month)
        lines={} if historical else forecast(history,month,c.OUT_ROWS,coverage,learned)
        additions=[] if historical else subjects.extras(db,i,month)
        subjects.supplement(lines,additions,rows,month)
        codes={k for cid,m,k in set(agg)|set(pend) if cid==i and m in (month,pm)}|set(budget)|set(lines)
        if not historical and i in c.DEMAND_FUNDED:
            codes.add(22)
        for k in codes:
            agg.setdefault((i,month,k),0)
        remaining={k:round(sum(x['estimate'] for x in lines.get(k,())),2) for k in codes}
        for extra in additions:
            k=extra['code']
            remaining[k]=round(remaining[k]+extra['estimate'],2)
        # 原 p.plan_value 保留在制表脚本中。BI 按实际、未兑付和未匹配预测分别计入。
        suggested={k:round(round(agg[i,month,k],2)+round(pend.get((i,month,k),0),2)+remaining[k],2)
                   for k in codes}
        plan={**suggested,**budget}
        gap=None
        if not historical and i in c.DEMAND_FUNDED:
            gap=round(agg.get((i,pm,22),0)-sum(agg.get((i,pm,k),0) for k in c.OUT_ROWS if k!=139),2)
            need=gap+sum(plan.get(k,0) for k in c.OUT_ROWS if k!=139)
            suggested[22]=round(max(agg[i,month,22]+pend.get((i,month,22),0),need),2)
            plan[22]=budget.get(22,suggested[22])
            lines.pop(22,None)
            remaining[22]=round(suggested[22]-round(agg[i,month,22],2)-round(pend.get((i,month,22),0),2),2)
        items=[dict(code=k,label=labels.get(k,''),income=k in c.IN_ROWS,plan=plan[k],
                    previous=round(agg.get((i,pm,k),0),2),once=round(spec.get((i,pm,k),0),2),
                    pending=round(pend.get((i,month,k),0),2),suggested=suggested[k],
                    remaining=remaining[k],forecast=lines.get(k,[]),
                    base=round(agg.get((i,pm,k),0)-spec.get((i,pm,k),0),2),
                    actual=round(agg[i,month,k],2),manual=k in budget) for k in sorted(codes)]
        profile=scripts.parent/'references'/'companies'/cfg['profile']
        # 预览与工作簿共用模板公式，受限资金第 139 行不计作本期流出。
        displayed=with_parent_totals(plan)
        preview={'D'+str(k):v for k,v in displayed.items()}
        preview['D8']=bal(i,p.month_end(pm))
        preview['D136']=0
        if historical:
            net=sum(plan.get(k,0) for k in c.IN_ROWS)-sum(plan.get(k,0) for k in c.OUT_ROWS)
            preview['D136']=round(bal(i,p.month_end(month))-preview['D8']-net,2)
        for _ in range(6):
            for k,formula in c.FORMULAS.items():
                preview['D'+str(k)]=p._ev(formula,preview)
        result['companies'].append(dict(id=i,name=cfg['name'],currency=cfg['cur'],items=items,additions=additions,
            rows=[x for x in rows if x['date'][:7]==month],audit=rows,gap=gap,
            profile=profile.read_text(encoding='utf-8-sig') if profile.is_file() else '',
            preview={k:preview['D'+str(k)] for k in (60,98,135,136,137,138,140)},
            previousGaps=[dict(id=x[4],date=x[3],text=x[5]) for x in detail
                          if x[0]==i and x[3][:7]==pm and x[12]=='未命中'],
            opening=bal(i,p.month_end(pm)),closing=bal(i,p.month_end(month))))
        if export:
            if any(x['kind']=='未命中' for x in rows):
                if manual:
                    continue
                raise ValueError('本月或上月有未分类流水，请补充规则后再出表')
            patch={month:{str(k):v for k,v in plan.items()}}
            if 22 in plan:
                patch[month][22]=plan[22]
            # 136 行与表内收支使用相同的逐科目分位精度，避免换汇尾数累加。
            shown={key:round(v,2) for key,v in agg.items() if key[1] in (month,pm)}
            path=p.build(i,month,export,shown,pend,spec,bal,overrides=patch if export=='plan' else None)
            format_bi_export(path,month,export)
            vals=p.inject(path)
            if not p.check(path,vals,bal,i,month):
                raise ValueError('模板勾稽检查未通过')
            if export=='plan' and any(abs(vals.get('D'+str(k),0)-v)>.005 for k,v in displayed.items()):
                raise ValueError('导出金额与核定计划不符')
            if any(abs(vals.get(k,0)-v)>.005 for k,v in preview.items()):
                raise ValueError('计划预览与模板公式不一致')
            if abs(vals.get('D140',0)-vals.get('D138',0)+vals.get('D139',0))>.005:
                raise ValueError('可用资金勾稽未通过')
            if abs(vals.get('E138',0)-bal(i,p.month_end(pm)))>.005:
                raise ValueError('导出上月期末与账本不符')
            if export=='actual' and abs(vals.get('D138',0)-bal(i,p.month_end(month)))>.005:
                raise ValueError('导出期末与账本不符')
            if manual:
                result['companies'][-1]['sheet']=subjects.sheet_data(path)
                result['companies'][-1]['workbook']=base64.b64encode(Path(path).read_bytes()).decode('ascii')
    (tmp/'result.json').write_text(json.dumps(result,ensure_ascii=False),encoding='utf8')


if __name__=='__main__':
    generate(Path(sys.argv[1]),Path(sys.argv[2]),sys.argv[3],int(sys.argv[4]),sys.argv[5],*sys.argv[6:])
