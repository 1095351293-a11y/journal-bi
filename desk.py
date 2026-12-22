"""工作台接口。所有账务写入使用主应用的连接、事务和写锁。"""
import base64
import contextlib
import io
import json
import re
import sqlite3
import subprocess
import sys
import tempfile
import zipfile
from collections import Counter
from datetime import date
from pathlib import Path
from flask import request, jsonify, send_file, g
import desk_audit as audit
import desk_patterns as patterns
import desk_subjects as subjects
import desk_learning as learning
import desk_recon as recon
from desk_plan import PLAN_COMPANIES
from desk_bank import cents, ledger, period, read_bank, reconcile

BASE=Path(__file__).resolve().parent


def plan(db,m,cid,export='',selected=''):
    period(m)
    if selected and (not re.fullmatch(r'[1-9]\d*(?:,[1-9]\d*)*',selected) or cid):
        raise ValueError('请核对所选公司')
    scripts=BASE.parent/'.workbuddy/skills/monthly-cashflow-plan/scripts'
    if not (scripts/'pipeline.py').exists():
        raise ValueError('未安装本机月度资金计划脚本和模板')
    with tempfile.TemporaryDirectory() as folder:
        tmp=Path(folder)
        if export!='catalog':
            with contextlib.closing(sqlite3.connect(tmp/'journal.db')) as snap:
                db.backup(snap)
        r=subprocess.run([sys.executable,'-B','-X','utf8',str(BASE/'desk_plan.py'),folder,
                          str(scripts),m,str(cid),export,selected],capture_output=True,encoding='utf8',timeout=120)
        if r.returncode:
            raise ValueError('制表失败，'+r.stderr.strip().splitlines()[-1][:200])
        data=json.loads((tmp/'result.json').read_text(encoding='utf8'))
        if not export or export=='catalog':
            return data
        if export=='generate':
            ready=[co for co in data['companies'] if co.get('workbook')]
            if len(ready)>1:
                buf=io.BytesIO()
                with zipfile.ZipFile(buf,'w',zipfile.ZIP_DEFLATED) as archive:
                    for co in ready:
                        archive.writestr(f"{co['name']}_{m}月度资金计划表.xlsx",base64.b64decode(co['workbook']))
                data['archive']=base64.b64encode(buf.getvalue()).decode('ascii')
            return data
        files=list(tmp.glob('*/完成/*.xlsx'))
        if len(files)!=len(data['companies']):
            raise ValueError('模板数量不符')
        if len(files)==1:
            return send_file(io.BytesIO(files[0].read_bytes()),download_name=m+'_'+files[0].name,as_attachment=True)
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,'w',zipfile.ZIP_DEFLATED) as z:
            for f in files:
                z.write(f,f.name)
        buf.seek(0)
        return send_file(buf,download_name=m+'资金计划.zip',as_attachment=True)


def checks(db,m,cid):
    start,end=period(m)
    accounts=db.execute('select * from accounts where ?=0 or company_id=?',(cid,cid)).fetchall()
    bank=dict(db.execute('select account_id,balance from desk_bank where month=?',(m,)))
    data=[]
    for a in accounts:
        stats=ledger(db,a,m)
        progress=recon.overview(db,a,m,stats)
        rows=stats.pop('rows')
        issues=[]
        dup=Counter((x['date'],x['value'],x['party']) for x in rows)
        for x in rows:
            reasons=[]
            if not x['proof'] and x['credit']:
                reasons.append('付款缺凭证')
            if dup[x['date'],x['value'],x['party']]>1:
                reasons.append('疑似重复')
            if x['transfer_peer'] and not db.execute('select 1 from entries where id=? and transfer_id=? and transfer_peer=? and debit*?+credit*?>0',
                    (x['transfer_peer'],x['transfer_id'],x['id'],x['credit'],x['debit'])).fetchone():
                reasons.append('调拨关联异常')
            if x['group_link'] and not db.execute('select 1 from entries where id=? and group_link=? and account_id=? and abs(debit+credit-?)<0.005',
                    (x['group_link'],x['id'],a['id'],abs(x['value'])/100)).fetchone():
                reasons.append('下拨关联异常')
            if reasons:
                issues.append(dict(id=x['id'],date=x['date'],text=x['description'],why='、'.join(reasons)))
        prev=cents(a['opening'])+cents(db.execute('select coalesce(sum(debit-credit),0) from entries where account_id=? and pending=0 and date<?',(a['id'],start)).fetchone()[0])
        data.append(dict(**stats,id=a['id'],currency=a['currency'],name=a['name'],cid=a['company_id'],
                         cash=a['kind']=='cash',bank=bank.get(a['id']),progress=progress,prev=prev,issues=issues))
    return dict(accounts=data,locks=[dict(x) for x in db.execute('select * from desk_lock')])


def batch(db,d,api):
    ids=list(dict.fromkeys(int(x) for x in d['ids']))
    if not 1<=len(ids)<=200:
        raise ValueError('请选择 1 至 200 笔')
    patch=d['patch']
    if not patch or set(patch)-{'description','party','note','pending','tag','debit','credit'}:
        raise ValueError('请选择可编辑字段')
    for i in ids:
        e=db.execute('select * from entries where id=?',(i,)).fetchone()
        if not e or e['account_id']!=d['account']:
            raise ValueError('账户或流水已变更')
        values={}
        for k,v in patch.items():
            if k=='tag':
                if not db.execute('select 1 from tags where id=?',(v,)).fetchone():
                    raise ValueError('标签不存在')
                db.execute('insert or ignore into entry_tags(entry_id,tag_id) values(?,?)',(i,v))
                continue
            if k in ('debit','credit','pending') and (e['transfer_id'] or e['group_link']):
                raise ValueError('调拨、下拨请打开原流水成对修改')
            if k in ('debit','credit'):
                if len(ids)!=1 or cents(v)<=0 or db.execute('select 1 from entry_items where entry_id=?',(i,)).fetchone():
                    raise ValueError('金额必须为正，组合流水请编辑小明细')
                if e[k]<=0:
                    raise ValueError('收支方向请通过编辑窗口修改')
                v=cents(v)/100
            if k=='pending':
                v=int(bool(v))
                values['date']=api.pend_date(v,e['date'])
            if 'was' in d and e[k]!=d['was']:
                raise ValueError('该字段已被修改，请刷新后再试')
            values[k]=v
        if values:
            db.execute('update entries set '+','.join(k+'=?' for k in values)+' where id=?',list(values.values())+[i])
    return dict(count=len(ids))


def register(api):
    app=api.app
    @app.errorhandler(sqlite3.IntegrityError)
    def conflict(error):
        return api.bad(str(error),409)

    @app.route('/api/desk/<action>',methods=['GET','POST'])
    def desk(action):
        db=api.get_db()
        post=request.method=='POST'
        d=(request.get_json(silent=True) or request.form) if post else request.args
        try:
            m=d.get('month','')
            cid=int(d.get('company') or 0)
            aid=int(d.get('account') or 0)
            if action=='plan-options':
                options=[dict(x) for x in db.execute('select id,name from companies order by id') if x['id'] in PLAN_COMPANIES]
                data=dict(companies=options,current=date.today().strftime('%Y-%m'))
                if d.get('codes'):
                    data.update(plan(db,data['current'],0,'catalog'))
                return data
            if action=='plan':
                if post and d.get('generate'):
                    if not d.get('companies'):
                        raise ValueError('请勾选出表公司')
                    return plan(db,m,0,'generate',d['companies'])
                export=d.get('export','')
                if export not in ('','plan','actual'):
                    raise ValueError('未知报表')
                return plan(db,m,cid,export,d.get('companies',''))
            if action=='checks':
                return checks(db,m,cid)
            if action=='book':
                account=db.execute('select * from accounts where id=?',(aid,)).fetchone()
                if not account:
                    raise ValueError('请选择账户')
                return ledger(db,account,m)
            if action=='bank-saved' and not post:
                db.execute('begin')
                acc=db.execute("select * from accounts where id=? and kind!='cash'",(aid,)).fetchone()
                if not acc or cid and acc['company_id']!=cid:
                    raise ValueError('请选择当前公司的银行账户')
                return recon.restore(db,acc,m)
            if action=='bank' and post:
                acc=db.execute("select * from accounts where id=? and kind!='cash'",(aid,)).fetchone()
                if not acc or cid and acc['company_id']!=cid:
                    raise ValueError('请选择当前公司的银行账户')
                def identify(number,currency):
                    nonlocal acc
                    key=re.sub(r'\D','',number)
                    matches=[x for x in db.execute("select * from accounts where kind!='cash'")
                             if key and re.sub(r'\D','',x['account_no'] or '')==key
                             and (not currency or currency==x['currency'])]
                    if len(matches)==1:
                        if cid and matches[0]['company_id']!=cid:
                            raise ValueError('本方账号属于其他公司，请切换公司或选择全部公司再上传')
                        acc=matches[0]
                    return acc
                detect=identify if d.get('detect')=='1' else None
                f=request.files.get('file')
                if d.get('fid'):
                    from agent_files import load_meta
                    meta=load_meta(d['fid'])
                    if not meta or meta['ext'] not in ('xlsx','xls','csv','tsv','html','htm','xml','pdf'):
                        raise ValueError('助手附件不可用')
                    rows,errors=read_bank(Path(meta['path']),acc,m,d.get('sign'),detect)
                elif f:
                    ext=Path(f.filename).suffix.lower()
                    if ext not in ('.csv','.tsv','.xlsx','.xls','.xml','.html','.htm','.pdf'):
                        raise ValueError('请选择网银表格或文本 PDF')
                    with tempfile.TemporaryDirectory() as tmp:
                        path=Path(tmp)/('bank'+ext)
                        f.save(path)
                        rows,errors=read_bank(path,acc,m,d.get('sign'),detect)
                else:
                    rows,errors=d['rows'],d.get('errors',[])
                months=sorted({r['date'][:7] for r in rows})
                if detect and months and m not in months:
                    m=months[-1]
                if (f or d.get('fid')) and d.get('persist')=='1' and m in months:
                    with api._write_lock:
                        db.execute('begin immediate')
                        latest=db.execute("select * from accounts where id=? and kind!='cash'",(acc['id'],)).fetchone()
                        if not latest or dict(latest)!=dict(acc) or cid and latest['company_id']!=cid:
                            raise ValueError('账户已变更，请重新选择银行账户')
                        result=recon.save(db,latest,m,rows,errors,d.get('sign'),d.get('replace'))
                        db.commit()
                        return result
                return dict(reconcile(db,acc,m,rows,errors),account=acc['id'],month=m,months=months)
            if action in ('subjects','subject-ai','extras'):
                if action=='subject-ai':
                    if not post:
                        return api.bad('请点击 AI 识别',405)
                    if not db.execute('select 1 from companies where id=?',(cid,)).fetchone():
                        raise ValueError('请选择有效的流水所属公司')
                    return subjects.recognize(db,cid,d)
                if cid not in PLAN_COMPANIES:
                    raise ValueError('该公司不在资金计划范围内')
                if action=='subjects':
                    return subjects.suggest(db,cid,d.get('rows',[]))
                period(m)
                if not post:
                    return dict(items=subjects.extras(db,cid,m))
                if m<date.today().strftime('%Y-%m'):
                    raise ValueError('历史月份按实际发生金额填写')
            if action=='patterns':
                if cid not in PLAN_COMPANIES:
                    raise ValueError('请选择资金计划范围内的公司')
                if not post:
                    if d.get('id'):
                        return dict(items=patterns.revisions(db,cid,int(d['id'])))
                    return dict(items=patterns.rules(db,cid))
            if action=='learn-match' and post:
                return learning.match(db,cid,d)
            if action=='learning' and not post:
                rows,codes=learning.groups(db,cid)
                return dict(items=rows,codes=codes)
            if action=='rules':
                return dict(items=[dict(r) for r in db.execute('select * from desk_rule order by id desc')])
            if action=='jobs':
                if d.get('active'):
                    return dict(ids=[r[0] for r in db.execute("""select distinct entry_id from print_jobs j
                        left join desk_print p on p.job_id=j.id where coalesce(p.void,'')=''""")])
                return dict(items=[dict(r) for r in db.execute("""select j.*,p.reason,p.void
                   from print_jobs j left join desk_print p on p.job_id=j.id order by j.id desc limit 500""")])
            folder=Path(api.DATA_DIR)/'backups'
            if action=='history':
                batch_id=d.get('batch')
                if batch_id:
                    return dict(items=[dict(r) for r in db.execute('select * from desk_log where batch=? order by id',(batch_id,))])
                return dict(items=[dict(r) for r in db.execute("""select batch,at,source,path,group_concat(distinct entity) as tables,
                     count(*) as n,max(id) as last from desk_log group by batch order by last desc limit 60 offset ?""",(max(0,int(d.get('offset',0))),))],
                     backups=sorted([f.name for f in folder.glob('*.zip')],reverse=True))
            if action in ('verify','download'):
                path=folder/Path(d['file']).name
                if path.suffix!='.zip' or not path.is_file() or path.is_symlink():
                    raise ValueError('备份不存在')
                if action=='download':
                    return send_file(path,as_attachment=True)
                with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(path) as z:
                    if z.testzip():
                        raise ValueError('压缩包校验失败')
                    return dict(count=audit.validate_db(z.extract('journal.db',tmp)))
            if not post:
                return api.bad('未知入口',404)
            with api._write_lock:
                if action=='backup':
                    return dict(file=audit.backup(db,api.DATA_DIR,True).name)
                db.execute('begin immediate')
                result={}
                if action=='bank-review':
                    acc=db.execute("select * from accounts where id=? and kind!='cash'",(aid,)).fetchone()
                    if not acc or cid and acc['company_id']!=cid:
                        raise ValueError('请选择当前公司的银行账户')
                    recon.review(db,acc,m,d)
                elif action=='learning':
                    learning.manage(db,cid,d)
                elif action=='extras':
                    subjects.save_extra(db,cid,m,d,cents)
                elif action=='batch':
                    result=batch(db,d,api)
                elif action=='undo':
                    audit.undo(db,d['batch'])
                elif action=='lock':
                    period(m)
                    if not cid:
                        raise ValueError('请先选择单家公司')
                    db.execute('insert or ignore into desk_lock values(?,?)' if d['on'] else
                               'delete from desk_lock where company_id=? and month=?',(cid,m))
                elif action=='balance':
                    period(m)
                    db.execute('insert or replace into desk_bank values(?,?,?)',(aid,m,cents(d['value'])))
                elif action=='void':
                    if not d['reason'].strip():
                        raise ValueError('请填作废原因')
                    job=int(d['id'])
                    if not db.execute('select 1 from print_jobs where id=?',(job,)).fetchone():
                        raise ValueError('打印记录不存在')
                    if not db.execute("""insert into desk_print(job_id,void) values(?,?) on conflict(job_id)
                        do update set void=excluded.void where coalesce(desk_print.void,'')=''""",(job,d['reason'])).rowcount:
                        raise ValueError('该次打印已作废')
                elif action=='remove-rule':
                    db.execute('delete from desk_rule where id=?',(int(d['id']),))
                elif action in ('rule','budget','patterns'):
                    code=str(d.get('code') or '')
                    if not cid:
                        raise ValueError('请选择公司')
                    if code:
                        if cid not in PLAN_COMPANIES:
                            raise ValueError('该公司不在月度资金计划范围内')
                        incoming={*range(11,26),*range(62,79),*range(100,116)}-{21,71}
                        outgoing={*range(29,59),*range(80,97),*range(117,134),139}-{39,44,49,80,91}
                        code=str(int(code))
                        if int(code) not in incoming|outgoing:
                            raise ValueError('计划行号无效')
                        if action=='rule' and (int(code) in incoming)!=(d.get('direction')=='in'):
                            raise ValueError('科目与收支方向不符')
                    if action=='patterns':
                        if not code and not d.get('id'):
                            raise ValueError('请选择计划科目')
                        result=patterns.change(db,cid,d,g.desk_batch,cents)
                    elif action=='budget':
                        period(m)
                        if not code:
                            raise ValueError('请选择计划科目')
                        db.execute('delete from desk_budget where company_id=? and month=? and code=?',(cid,m,code))
                        if d['amount']!='':
                            amount=cents(d['amount'])
                            if amount<0:
                                raise ValueError('预算不能为负')
                            db.execute('insert into desk_budget values(?,?,?,?)',(cid,m,code,amount))
                    else:
                        if not d['keyword'].strip() or d['direction'] not in ('in','out'):
                            raise ValueError('请填写关键词和方向')
                        if d.get('id'):
                            db.execute('delete from desk_rule where id=? and company_id=?',(int(d['id']),cid))
                        db.execute('insert into desk_rule(company_id,keyword,direction,code,tag_id,account_id,method) values(?,?,?,?,?,?,?)',
                            (cid,d['keyword'].strip(),d['direction'],code,int(d.get('tag') or 0),aid,d.get('method','')))
                else:
                    raise ValueError('未知操作')
                db.commit()
                return dict(ok=True,batch=g.desk_batch,**result)
        except (ValueError,KeyError,TypeError,zipfile.BadZipFile,sqlite3.DatabaseError,subprocess.TimeoutExpired) as exc:
            db.rollback()
            return api.bad(str(exc) or '参数错误')
