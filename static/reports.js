'use strict';
const Reports={
  month:'',pages:{},offset:0,
  get company(){return +S.company||0},
  get scope(){return 'month='+this.month+'&company='+this.company},
  get area(){return $('#reportBody')},
  table(head,rows){
    return `<div class="dtwrap"><table class="tbl"><thead><tr>${head.split('|').map(s=>`<th>${esc(s)}</th>`).join('')}</tr></thead><tbody>${rows.map(r=>'<tr>'+r.map(c=>'<td>'+c+'</td>').join('')+'</tr>').join('')||'<tr><td colspan="15">当前范围暂无记录</td></tr>'}</tbody></table></div>`;
  },
  num(n){return n==null?'—':`<span class="num">${fmt(n/100)}</span>`},
  async show(v){
    this.month=this.pages[v+'.'+S.company]||S.today.slice(0,7);
    const dated=['bank','check','plan'].includes(v),seq=this.seq=(this.seq||0)+1;
    $('#content').innerHTML=`<div class="rhead"><div><span>${v==='plan'?'按公司独立出表':esc(compById(S.company)?.name||'全部公司')}</span><h2>${TITLES[v]}</h2></div><div class="dbar">${v==='plan'?'<label for="deskMonth">制表月份</label>':''}${dated?`<input type="month" class="inp" id="deskMonth" value="${this.month}">`:''}${v==='plan'?'':Desk.btn('刷新','r.refresh')}</div></div><div id="reportBody" class="report">正在读取…</div>`;
    if(dated)$('#deskMonth').onchange=e=>{
      const m=e.target.value;
      if(v==='plan'){
        this.month=this.pages[v+'.'+S.company]=m;
        Monthly.update();
      }else if(m){this.pages[v+'.'+S.company]=m;this.show(v);Assist.scope()}
    };
    try{
      const html=await this[v]();
      if(seq===this.seq&&this.area&&S.view===v){
        this.area.innerHTML=html;
        if(v==='bank')Bank.mount();
        if(v==='plan')Monthly.mount();
        if(v==='rules')Learning.mount();
      }
    }catch(e){if(this.area&&seq===this.seq)this.area.textContent=e.message}
  },
  refresh(){return this.show(S.view)},
  async entry(id){const d=await api('/api/agent/entry/'+id);return d},
  peek(id,b){b.closest('dialog')?.close();return agentPeekEntry(+id)},
  bank(){return Bank.page()},
  bankLegacy(){
    const accs=S.accounts.filter(a=>(!this.company||a.company_id===this.company)&&a.kind!=='cash');
    const picked=this.bankPick?.[S.company]||S.jr.accId;
    this.recon=this.matches?.get(picked+'.'+this.month);
    const reuse=this.recon&&this.recon.month===this.month&&accs.some(a=>a.id===picked);
    return `<div class="panel"><h3>核对银行流水</h3><div class="dbar">
      <select class="inp" id="bankAid">${accOptionsByCo(accs,picked)}</select>
      <select class="inp" id="bankSign"><option value="auto">识别收支列或标志</option><option value="signed">单金额列 · 正收负支</option><option value="out">单金额列 · 全部支出</option><option value="in">单金额列 · 全部收入</option></select>
      ${Assist.attachment?'已引用助手附件，可重新选文件':''}<input type="file" id="bankFile" accept=".xlsx,.xls,.csv,.tsv,.xml,.html,.htm,.pdf,application/pdf">
      ${Desk.btn('开始对账','r.compare','',true)}</div><p>支持 Excel、CSV、网银表格和带文字层的 PDF 对账单。扫描件请先做文字识别，加密文件请先解密。</p><p>核对所选月份的已入账记录。跨日、组合、同额多笔需要复核。请确认账户、币种、月份与文件一致。</p></div>
      <section id="bankResult">${reuse?this.bankResult():''}</section>`;
  },
  changeAccount(){return Bank.select()},
  changeAccountLegacy(){
    const aid=+$('#bankAid').value;
    (this.bankPick??={})[S.company]=aid;
    this.recon=this.matches?.get(aid+'.'+this.month);
    $('#bankResult').innerHTML=this.recon?this.bankResult():'';
  },
  async compare(){
    const f=$('#bankFile').files[0],fid=f?'':Assist.attachment;if(!f&&!fid)throw Error('请选择银行流水文件');
    const aid=+$('#bankAid').value,month=this.month,sign=$('#bankSign').value;
    if(!aid)throw Error('请先选择银行账户');
    this.matches?.delete(aid+'.'+month);
    this.changeAccount();
    return Assist.run('银行对账 · '+accById(aid).name+' '+month,async job=>{
      const form=new FormData();
      for(const [k,v] of Object.entries({...(fid?{fid}:{file:f}),account:aid,month,sign}))form.append(k,v);
      await job.step(15,'读取银行文件');
      const result=await api('/api/desk/bank',{method:'POST',body:form,signal:job.ctrl.signal});
      await job.step(85,'汇总差异');
      job.account=aid;job.month=month;job.company=accById(aid).company_id;
      this.accept(aid,month,result);
      if(fid)Assist.attachment=null;
      return 'bank';
    });
  },
  accept(aid,month,result){
    (this.matches??=new Map()).set(aid+'.'+month,{aid,month,result});
    if($('#bankResult')&&month===this.month&&+$('#bankAid').value===aid)this.changeAccount();
  },
  bankResult(){
    const {result:r,aid,month}=this.recon,b=Desk.btn,a=accById(aid);
    const records=r.groups.flatMap(g=>g.bank),pdf=records.some(x=>x.source);
    const total=k=>this.num(records.reduce((n,x)=>n+x[k],0));
    const cell=(xs,book)=>xs.map(x=>`<div>${book?b('#'+x.id,'r.peek',x.id):x.source?esc(x.source):'第 '+x.id+' 行'} ${esc(x.date)} ${esc(x.party)} ${esc(x.description)} <strong>${this.num(x.value)}</strong></div>`).join('');
    return `<div class="panel"><h3>${esc(a.name)} · ${month} · ${esc(a.currency)}</h3>
      <div class="kpis">${[['期初',r.opening],['银行净发生',r.banknet],['账本净发生',r.booknet],['净差额',r.banknet-r.booknet],['账本期末',r.closing]].map(([k,v])=>`<span>${k}<b>${this.num(v)}</b></span>`).join('')}</div>
      ${pdf?`<p>PDF 本月 ${records.length} 笔 · 原单收入 ${total('sourceIn')} · 原单支出 ${total('sourceOut')} · 冲账按原列负数计入，匹配金额按余额变动方向显示。</p>`:''}
      ${r.errors.length?`<details class="red"><summary>${r.errors.length} 行未解析，结果不完整</summary>${r.errors.map(esc).join('<br>')}</details>`:''}
      <p>范围外 ${r.skipped} 行 · 收入为正，支出为负。调节后余额＝网银期末－银行净发生＋账本净发生。</p>
      <div class="dbar"><input id="statementEnd" type="number" step="0.01" class="inp" placeholder="网银期末余额">${b('调节并记录余额','r.adjust')}<b id="adjusted"></b></div>
      <div class="dbar"><select id="matchFilter" class="inp" onchange="Reports.filter(this.value)"><option value="">全部结果</option>${Object.entries(r.counts).map(([k,v])=>`<option value="${k}">${k} · ${v}</option>`).join('')}</select>
      ${b('核对补录','r.supply','',true)}${b('导出调节表','r.bankCSV') }${b('助手分析差异','a.diff')}</div>
      ${this.table('状态|银行记录|日记账|差额',r.groups.map((g,i)=>[
        `<span class="pill ${g.kind==='已匹配'?'ok':''}">${g.kind}</span>${g.kind==='仅银行'?` <input aria-label="补录" type="checkbox" data-supply="${i}">`:''}`,
        cell(g.bank,false),cell(g.book,true),this.num(g.bank.reduce((n,x)=>n+x.value,0)-g.book.reduce((n,x)=>n+x.value,0))]))}</div>`;
  },
  filter(kind){$$('#bankResult tbody tr').forEach((r,i)=>r.hidden=!!kind&&this.recon.result.groups[i].kind!==kind)},
  async adjust(){
    const {aid,month,result:r}=this.recon,v=$('#statementEnd').value;
    if(!v)throw Error('请输入实际期末余额');
    await jpost('/api/desk/balance',{account:aid,month,value:v});
    r.end=Math.round(+v*100);r.adjusted=r.end-r.banknet+r.booknet;
    if(this.recon?.result===r&&$('#adjusted'))$('#adjusted').textContent='调节后 '+fmt(r.adjusted/100)+' · 剩余差额 '+fmt((r.adjusted-r.closing)/100);
  },
  bankCSV(){
    const r=this.recon.result;
    Desk.csv('银行调节表_'+this.recon.month,[[accById(this.recon.aid).name,this.recon.month,accById(this.recon.aid).currency],['账面期末','银行净发生','账本净发生','网银期末','调节后','余差'],
      [r.closing/100,r.banknet/100,r.booknet/100,r.end==null?'':r.end/100,r.adjusted==null?'':r.adjusted/100,r.adjusted==null?'':(r.adjusted-r.closing)/100],
      ['状态','来源','编号','日期','摘要','对方','发生额','重复判定'],...r.groups.flatMap(g=>['bank','book'].flatMap(k=>g[k].map(x=>[g.kind,k==='bank'?'银行':'账本',x.source||x.id,x.date,x.description,x.party,x.value/100,g.review?.repeated?.[k]?.includes(x.id)?'重复行':g.review?.kind==='已确认重复'?'未标记为重复':g.splits?.length?'非重复，已拆分':'']))),...r.errors.map(x=>['未解析',x])]);
  },
  async supply(){
    const {aid,month,result}=this.recon;
    const list=$$('[data-supply]:checked').map(c=>result.groups[+c.dataset.supply].bank[0]).map(x=>({account_id:aid,date:x.date,description:x.description,party:x.party,debit:Math.max(x.value,0)/100,credit:Math.max(-x.value,0)/100}));
    const res=await api('/api/entries?account_id='+aid);
    Ledger.review(list,res.entries,async()=>{
      const updated=await jpost('/api/desk/bank',{account:aid,month,rows:result.groups.flatMap(g=>g.bank),errors:result.errors});
      updated.skipped=result.skipped;this.accept(aid,month,updated);jfFlash('补录成功，已重新对账');
    });
  },
  async check(){
    const scope=this.scope,company=this.company,month=this.month;
    const [data,plan]=await Promise.all([api('/api/desk/checks?'+scope),api('/api/desk/plan?'+scope).catch(()=>null)]);
    const b=Desk.btn,rows=data.accounts;
    const problems=rows.flatMap(a=>a.issues.map(x=>[esc(a.name),esc(x.date),esc(x.text),esc(x.why),b('查看 #'+x.id,'r.peek',x.id)]));
    for(const c of plan?.companies||[])for(const x of c.rows)if(x.kind==='未命中')problems.push([esc(c.name),x.date,esc(x.text),'资金计划未分类',b('查看 #'+x.id,'r.peek',x.id)]);
    const locked=data.locks.filter(x=>x.company_id===company).map(x=>x.month).sort();
    return `<div class="panel"><div class="dbar"><h3>${month} · 已入账核验</h3>${company?b(locked.includes(month)?'解除本月保护':'结账保护至本月','r.lock',locked.includes(month)?'0':'1'):''}
    ${locked.length?'保护至 '+locked.at(-1):''}</div>
    <p>流水核对与网银期末余额分开检查。网银期末来自对账页手工确认。${plan?'':'本次未获取资金计划分类。'}</p>
    ${this.table('账户|币种|上月末|期初|借方|贷方|期末|网银差额|流水核对|账页与余额检查',rows.map(a=>[
      b(a.name,'r.journal',a.id),esc(a.currency),...[a.prev,a.opening,a.income,a.expense,a.closing].map(n=>this.num(n)),this.num(a.bank==null?null:a.bank-a.closing),
      a.cash?'—':a.progress==='流水已对账'?'<b class="green">流水已对账</b>':esc(a.progress||'未导入银行流水'),
      a.prev!==a.opening||a.opening+a.income-a.expense!==a.closing?'<b class="red">账页不平</b>':a.cash&&a.closing<0?'<b class="red">负现金</b>':!a.cash&&a.bank==null?'网银期末未登记':a.bank!=null&&a.bank!==a.closing?'<b class="red">余额有差异</b>':'<b class="green">通过</b>']))}</div>
    <div class="panel"><h3>待核事项 · ${problems.length}</h3>${this.table('账户 / 公司|日期|摘要|原因|流水',problems)}</div>`;
  },
  journal(id){return Desk.journal(id)},
  async lock(k){
    if(!confirm((k==='1'?'保护该公司截至 '+this.month+' 的已入账流水，修改前需解除保护。':'解除该月保护？其他月份的保护仍有效。')))return;
    await jpost('/api/desk/lock',{month:this.month,company:this.company,on:k==='1'});await this.refresh();
  },
  plan(){return Monthly.page()},
  async planLegacy(){
    const scope=this.scope,data=await api('/api/desk/plan?'+scope);
    if(scope!==this.scope||S.view!=='plan')return '';
    this.plans=data;
    const b=Desk.btn,actual=data.companies.reduce((n,c)=>n+c.items.reduce((a,x)=>a+x.actual*(x.income?1:-1),0)*data.rates[c.currency],0);
    const planned=data.companies.reduce((n,c)=>n+c.items.reduce((a,x)=>a+x.plan*(x.income?1:-1),0)*data.rates[c.currency],0);
    return `<div class="panel"><div class="dbar"><h3>${data.companies.length} 家 · 折 MOP</h3>${b('导出计划表','r.export','plan',true)}${b('导出实际表','r.export','actual') }${b('学习管理','r.open','rules')}</div>
    <div class="kpis"><span>计划净流入<b>${fmt(planned)}</b></span><span>实际净流入<b>${fmt(actual)}</b></span><span>差异<b>${fmt(actual-planned)}</b></span></div>
    <p>折算汇率 · ${esc(Object.entries(data.rates).map(([k,v])=>k+' '+v).join(' / '))}。建议值沿用原制表规则，点击金额核定预算。${data.excluded.length?'未配置模板：'+esc(data.excluded.join('、')):''}</p></div>
    ${data.companies.map(c=>{
      const gaps=c.rows.filter(r=>r.kind==='未命中').concat(c.previousGaps);
      const big=c.rows.filter(r=>r.converted<0&&['计入','一次性'].includes(r.kind)).sort((x,y)=>x.converted-y.converted).slice(0,10);
      return `<div class="panel"><h3>${esc(c.name)} · ${c.currency}</h3><div class="dbar">期初 ${fmt(c.opening)} · 实际期末 ${fmt(c.closing)} ${b('新增预算','r.budget',c.id)} ${b('新增规则','r.rule',c.id)}</div>
        ${gaps.length?`<p class="red">本月或上月待分类 ${gaps.length} 笔，分类后可出表 ${gaps.map(r=>b(r.date+' '+(r.text||'#'+r.id),'r.peek',r.id)).join('')}</p>`:''}
        ${this.table('项目|收付|计划|实际|实际－计划|依据',c.items.map(x=>[esc(x.code+' '+x.label),x.income?'收入':'支出',b(fmt(x.plan),'r.budget',c.id+'.'+x.code),fmt(x.actual),fmt(x.actual-x.plan),b(x.manual?'手工核定':'规则建议','r.details',c.id+'.'+x.code)]))}
        <details><summary>大额支出前十笔</summary>${this.detailTable(big)}</details></div>`;
    }).join('')}`;
  },
  open(v){switchView(v)},
  detailTable(rows){return this.table('日期|摘要|原币|折算|口径|依据',rows.map(x=>[x.date,esc(x.text),esc(x.cur)+' '+fmt(x.value),fmt(x.converted),esc(x.kind),Desk.btn('#'+x.id,'r.peek',x.id)]))},
  details(key){const [id,k]=key.split('.');const c=this.plans.companies.find(x=>x.id==id);Desk.box('本月流水与分类 · '+c.name,this.detailTable(c.rows.filter(r=>r.code==k)))},
  async export(mode){
    const scope=this.scope,m=this.month;
    await Assist.run('资金计划 · '+m,async job=>{
      await job.step(10,'归类并核对模板');
      const r=await fetch('/api/desk/plan?'+scope+'&export='+mode,{signal:job.ctrl.signal});
      if(!r.ok)throw Error((await r.json()).error);
      const file=await r.blob();await job.step(90,'生成文件');
      const a=document.createElement('a');a.href=URL.createObjectURL(file);
      a.download=m+(mode==='plan'?'资金计划':'资金实际')+(file.type.includes('zip')?'.zip':'.xlsx');a.click();setTimeout(()=>URL.revokeObjectURL(a.href),3000);
      return 'plan';
    });
  },
  async budget(key){
    if(S.view!=='plan')return this.budgetLegacy(key);
    const [id,k]=key.split('.'),c=this.plans.companies.find(x=>x.id==id);
    const dlg=Desk.box(c.name+' · '+this.month+' 核定预算',`<form class="dform budgetEditor">
      <label>计划科目<select class="inp"><option value="">请选择科目</option>${this.codes(k)}</select></label>
      <label>整月总额（${esc(c.currency)}）<input class="inp" type="number" min="0" step="0.01" placeholder="留空恢复建议"></label>
      <p>核定金额覆盖该科目的整月建议，包括补充预测。</p>
      <div class="dbar"><button type="submit" class="btn primary">保存并继续</button><button type="submit" value="done" class="btn">保存并关闭</button><span role="status"></span></div>
    </form>`);
    const f=$('form',dlg),select=$('select',f),amount=$('input',f),status=$('[role=status]',f);
    c.pendingBudgets??={};
    (select.onchange=()=>{
      const item=c.items.find(x=>x.code==select.value);
      amount.value=c.pendingBudgets[select.value]??item?.plan??'';
    })();
    f.onsubmit=async e=>{
      e.preventDefault();
      if(!select.value){select.focus();status.textContent='请先选择科目';return}
      const code=select.value,value=amount.value;
      const controls=[...f.elements];controls.forEach(el=>el.disabled=true);
      try{
        await jpost('/api/desk/budget',{company:+id,month:this.month,code,amount:value});
        c.pendingBudgets[code]=value;
        Monthly.changed('预算已保存');
        if(e.submitter?.value==='done')dlg.close();
        else{status.textContent='第 '+code+' 行已保存';select.value='';amount.value=''}
      }catch(err){status.textContent=err.message}
      finally{controls.forEach(el=>el.disabled=false);select.focus()}
    };
  },
  async budgetLegacy(key){
    const [id,k]=key.split('.'),c=this.plans.companies.find(x=>x.id==id);
    const dlg=Desk.box(c.name+' · '+this.month+' 核定预算',`<select class="inp">${this.codes(k)}</select><input type="number" class="inp" placeholder="留空恢复建议" value="${c.items.find(x=>x.code==k)?.plan??''}"><button class="btn primary">保存</button>`);
    $('select',dlg).onchange=e=>{$('input',dlg).value=c.items.find(x=>x.code==e.target.value)?.plan??''};
    $('.primary',dlg).onclick=async()=>{
      try{await jpost('/api/desk/budget',{company:+id,month:this.month,code:$('select',dlg).value,amount:$('input',dlg).value});dlg.close();jfFlash('预算已保存，请重新生成计划表');this.refresh()}catch(e){alert(e.message)}
    };
  },
  codes(k){return (this.plans?.codes||[]).map(x=>`<option data-dir="${x.direction}" value="${x.id}" ${x.id==k?'selected':''}>${x.id} · ${x.direction==='in'?'收':'支'} ${esc(x.name)}</option>`).join('')},
  async rules(){
    return Learning.page(await this.manualRules());
  },
  async manualRules(){
    const items=(await api('/api/desk/rules')).items.filter(r=>!this.company||r.company_id===this.company);
    return `<div class="panel"><div class="dbar">${Desk.btn('新增规则','r.rule',this.company,true)} 同向关键词命中时优先取最新规则。录入时可核对后应用。</div>
      ${this.table('公司|关键词|方向|计划行|标签|建议账户|付款方式|操作',items.map(x=>[esc(compById(x.company_id)?.name),esc(x.keyword),x.direction==='in'?'收入':'支出',esc(x.code),esc(S.tags.find(t=>t.id===x.tag_id)?.name),esc(accById(x.account_id)?.name),({check:'支票',remit:'汇款'})[x.method]||'',Desk.btn('修改','r.rule',x.company_id+'.'+x.id)+Desk.btn('移除','r.remove',x.id)]))}</div>`;
  },
  async remove(id){if(confirm('移除这条规则？')){await jpost('/api/desk/remove-rule',{id});this.refresh()}},
  async rule(key){
    const [cid,id]=key.split('.');if(!+cid)throw Error('请先在侧栏选择单家公司');
    if(S.view==='rules'||!this.plans?.codes)this.plans=await api('/api/desk/plan-options?codes=1');
    const dlg=Desk.box('关键词规则 · '+compById(+cid).name,`<form class="dform">
    <label>摘要或单位包含<input required name="keyword" class="inp"></label>
    <label>方向<select name="direction" class="inp"><option value="out">支出</option><option value="in">收入</option></select></label>
    <label>计划分类<select name="code" class="inp"><option value="">不覆盖</option>${this.codes()}</select></label>
    <label>标签<select name="tag" class="inp"><option value="">无</option>${S.tags.map(t=>`<option value="${t.id}">${esc(t.name)}</option>`).join('')}</select></label>
    <label>账户<select name="account" class="inp"><option value="">无</option>${accOptionsByCo(S.accounts.filter(a=>a.company_id==cid))}</select></label>
    <label>方式<select name="method" class="inp"><option value="">无</option><option value="check">支票</option><option value="remit">汇款</option></select></label>
    <button class="btn primary">保存规则</button></form>`);
    const form=$('form',dlg);
    if(id){
      const x=(await api('/api/desk/rules')).items.find(r=>r.id==id);
      for(const [k,v] of Object.entries({...x,account:x.account_id,tag:x.tag_id}))if(form.elements[k])form.elements[k].value=v||'';
    }
    const dir=form.elements.direction,code=form.elements.code;
    if(!this.plans.companies?.some(c=>c.id===+cid)){
      code.parentElement.hidden=true;code.disabled=true;
    }
    (dir.onchange=()=>{for(const o of code.options)o.hidden=!!o.value&&o.dataset.dir!==dir.value;if(code.selectedOptions[0]?.hidden)code.value=''})();
    form.onsubmit=async e=>{
      e.preventDefault();try{await jpost('/api/desk/rule',{...Object.fromEntries(new FormData(form)),company:+cid,id});dlg.close();if(S.view==='plan')Monthly.changed('规则已保存');else this.refresh()}catch(err){alert(err.message)}
    };
  },
  tasks(){return Assist.tasks()},
  async history(){
    const data=await api('/api/desk/history?offset='+this.offset),b=Desk.btn;
    return `<div class="panel"><div class="dbar"><h3>操作记录</h3>${b('上一页','r.page','-60')}${b('下一页','r.page','60')}${b('每日备份与校验','r.backups')}</div>
      ${this.table('时间|来源|操作入口|变更表|行数|详情',data.items.map(x=>[esc(x.at),esc(x.source),esc(x.path),esc(x.tables),x.n,b('查看变化','r.log',x.batch)]))}</div>`;
  },
  page(n){this.offset=Math.max(0,this.offset+Number(n));this.refresh()},
  async log(batch){
    const rows=(await api('/api/desk/history?batch='+batch)).items;
    const safe=rows.some(x=>['entries','entry_tags'].includes(x.entity))&&rows.every(x=>['entries','entry_tags'].includes(x.entity)||x.entity==='parties'&&x.op==='新增');
    const dlg=Desk.box('变更明细 · '+rows[0].at,this.table('操作|变更前|变更后|余额影响',rows.map(x=>{
      const old=JSON.parse(x.before_json)||{},now=JSON.parse(x.after_json)||{};
      const keys=[...new Set([...Object.keys(old),...Object.keys(now)])].filter(k=>old[k]!==now[k]||k==='id');
      const val=o=>keys.map(k=>esc(k)+' '+esc(o[k]??'—')).join('<br>');
      const money=o=>o.pending?0:(o.debit||0)-(o.credit||0);
      return [esc(x.op)+' '+esc(x.entity),val(old),val(now),x.entity==='entries'?[old,now].filter(o=>o.id).map(o=>esc(accById(o.account_id)?.name||o.account_id)+' '+fmt((o===old?-1:1)*money(o))).join('<br>'):'—'];
    }))+(safe?'<button class="btn">撤销此批流水</button>':'<p>含关联资料，请在原业务页核对处理。</p>'));
    if(safe)$('.btn',dlg).onclick=async()=>{try{await Ledger.undo(batch);dlg.close()}catch(e){alert(e.message)}};
  },
  async backups(){
    const {backups}=await api('/api/desk/history');
    Desk.box('本机备份 · 每天首次访问账本时生成',`<p>含日记账数据库与上传凭证。核验通过后可在设置页恢复。</p>${Desk.btn('立即备份','r.backup')}
      ${backups.map(f=>`<div class="dline"><a href="/api/desk/download?file=${encodeURIComponent(f)}">${esc(f)}</a>${Desk.btn('校验','r.verify',f)}</div>`).join('')}`);
  },
  async backup(_,b){await jpost('/api/desk/backup',{});b.closest('dialog').close();this.backups()},
  async verify(f){const x=await api('/api/desk/verify?file='+encodeURIComponent(f));alert('压缩包及数据库完整性检查通过，共 '+x.count+' 笔流水')}
};
