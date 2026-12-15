"""隔离调用本机月度制表流程，不覆盖完成表。"""
import json
import sqlite3
import sys
import re
from pathlib import Path


def generate(tmp, scripts, month, company, export):
    sys.path.insert(0,str(scripts))
    import pipeline as p
    c=p.C
    c.BASE=str(tmp)
    c.DB=(tmp/'journal.db').as_posix()
    db=sqlite3.connect(c.DB)
    db.row_factory=sqlite3.Row
    c.RATE.update(dict(db.execute('select currency,rate from rates')))
    c.MOP_TO_CNY=round(1/c.RATE['CNY'],4)
    companies=dict(db.execute('select id,name from companies'))
    ids=[k for k,v in c.COMPANIES.items() if companies.get(k)==v['name'] and (not company or company==k)]
    if not ids:
        raise ValueError('当前公司没有对应资金计划模板')
    for r in db.execute("select * from desk_rule where code!='' order by id"):
        if r['company_id'] in ids:
            key='rules_in' if r['direction']=='in' else 'rules_out'
            c.COMPANIES[r['company_id']][key].insert(0,(re.escape(r['keyword']),int(r['code'])))
    pm=p.prev_month(month)
    agg,pend,spec,bal,gaps,detail=p.load(ids,pm)
    labels=p.row_labels()
    result=dict(rates=c.RATE,companies=[],excluded=[name for i,name in companies.items() if i not in ids and not company],
                codes=[dict(id=k,name=labels.get(k,''),direction='in' if k in c.IN_ROWS else 'out')
                       for k in sorted(c.IN_ROWS|c.OUT_ROWS) if k not in c.FORMULAS])
    for i in ids:
        cfg=c.COMPANIES[i]
        budget={int(k):v/100 for k,v in db.execute('select code,amount from desk_budget where company_id=? and month=?',(i,month))}
        codes={k for cid,m,k in set(agg)|set(pend) if cid==i and m in (month,pm)}|set(budget)
        if i in c.DEMAND_FUNDED:
            codes.add(22)
        for k in codes:
            agg.setdefault((i,month,k),0)
        plan={k:budget.get(k,p.plan_value(agg,pend,spec,i,k,month)) for k in codes}
        if i in c.DEMAND_FUNDED and 22 not in budget:
            gap=agg.get((i,pm,22),0)-sum(agg.get((i,pm,k),0) for k in c.OUT_ROWS)
            plan[22]=round(max(plan[22],gap+sum(plan.get(k,0) for k in c.OUT_ROWS)),2)
        items=[dict(code=k,label=labels.get(k,''),income=k in c.IN_ROWS,plan=plan[k],
                    actual=round(agg[i,month,k],2),manual=k in budget) for k in sorted(codes)]
        rows=[dict(id=x[4],date=x[3],text=x[5],party=x[6],value=x[7],cur=x[2],
                   converted=x[8],code=x[10],label=x[11],kind=x[12]) for x in detail if x[0]==i and x[3][:7]==month]
        result['companies'].append(dict(id=i,name=cfg['name'],currency=cfg['cur'],items=items,rows=rows,
            previousGaps=[dict(id=x[4],date=x[3],text=x[5]) for x in detail
                          if x[0]==i and x[3][:7]==pm and x[12]=='未命中'],
            opening=bal(i,p.month_end(pm)),closing=bal(i,p.month_end(month))))
        if export:
            if any(x[0]==i and x[1][:7] in (month,pm) for x in gaps):
                raise ValueError('本月或上月有未分类流水，请补充规则后再出表')
            patch={month:{str(k):v for k,v in plan.items()}}
            if 22 in plan:
                patch[month][22]=plan[22]
            # 136 行与表内收支使用相同的逐科目分位精度，避免换汇尾数累加。
            shown={key:round(v,2) for key,v in agg.items()}
            path=p.build(i,month,export,shown,pend,spec,bal,overrides=patch if export=='plan' else None)
            vals=p.inject(path)
            if not p.check(path,vals,bal,i,month):
                raise ValueError('模板勾稽检查未通过')
            if export=='plan' and any(abs(vals.get('D'+str(k),0)-v)>.005 for k,v in plan.items()):
                raise ValueError('导出金额与核定计划不符')
            if abs(vals.get('E138',0)-bal(i,p.month_end(pm)))>.005:
                raise ValueError('导出上月期末与账本不符')
            if export=='actual' and abs(vals.get('D138',0)-bal(i,p.month_end(month)))>.005:
                raise ValueError('导出期末与账本不符')
    (tmp/'result.json').write_text(json.dumps(result,ensure_ascii=False),encoding='utf8')


if __name__=='__main__':
    generate(Path(sys.argv[1]),Path(sys.argv[2]),sys.argv[3],int(sys.argv[4]),sys.argv[5])
