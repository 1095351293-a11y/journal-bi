'use strict';
// 保留原自动预览和按需导出流程，供回退使用。
const MonthlyLegacy={
  async page(){
    const month=Reports.month,seq=Reports.seq;
    const data=await api('/api/desk/plan?month='+month+'&company=0');
    if(seq!==Reports.seq||S.view!=='plan')return '';
    Reports.plans=data;
    const b=Desk.btn,companies=data.companies;
    if(this.scope!==month+'.'+S.company){
      this.scope=month+'.'+S.company;
      this.selected=null;
      this.current=companies.find(c=>c.id===+S.company)?.id||companies[0].id;
    }
    const ready=companies.filter(c=>!this.missing(c).length);
    const ids=ready.map(c=>c.id);
    this.selected=new Set(this.selected?[...this.selected].filter(i=>ids.includes(i)):ready.filter(c=>c.audit.length||c.items.length).map(c=>c.id));
    return `<section class="panel planOverview">
      <div class="dline"><div><h3>${month} · 选择出表公司</h3>
      <p>共 ${companies.length} 家 · ${ready.length} 家可出表 · ${companies.length-ready.length} 家待分类</p></div>
      <div class="dbar">${b('全选可出表公司','p.all') }${b('下载分类明细','p.audit') }${b('生成所选计划表','p.download','plan',true)}</div></div>
      <div class="companyPlans">${companies.map(c=>{
        const n=this.missing(c).length;
        return `<article data-company="${c.id}">
          <div><input type="checkbox" aria-label="选择${esc(c.name)}" value="${c.id}" ${n?'disabled':this.selected.has(c.id)?'checked':''}>
          <button data-desk="p.choose" data-key="${c.id}" title="${esc(c.name)}">${esc(c.name)}</button></div>
          <button data-desk="p.choose" data-key="${c.id}"><span class="${n?'red':'green'}">${n?'待分类 '+n+' 笔':!c.audit.length?'暂无流水':'可生成'}</span><span>${esc(c.currency)}</span></button>
          <button data-desk="p.choose" data-key="${c.id}">${n?'核对未分类流水':'预计期末'} <b>${n?'→':fmt(c.preview[138])}</b></button>
        </article>`;
      }).join('')}</div>
      <div class="dline"><span id="planSelected"></span><span class="muted small">${data.excluded.length?'未配置模板 · '+esc(data.excluded.join('、')):''}</span></div></section>
      <section id="planCompany"></section>`;
  },
  missing(c){return c.audit.filter(x=>x.kind==='未命中')},
  mount(){
    $('.companyPlans').onchange=e=>{
      const id=+e.target.value;
      if(e.target.checked)this.selected.add(id);else this.selected.delete(id);
      this.update();
    };
    this.update();this.choose(this.current);
  },
  all(){
    const choices=$$('.companyPlans input:enabled'),on=choices.some(x=>!x.checked);
    for(const el of choices)el.checked=on;
    this.selected=new Set(on?choices.map(el=>+el.value):[]);
    this.update();
  },
  update(){
    const n=this.selected.size;
    $('#planSelected').textContent='已勾选 '+n+' 家 · 单家下载 Excel，多家打包为 ZIP';
    const btn=$('.planOverview [data-desk="p.download"]');
    btn.disabled=!n;btn.textContent='生成所选计划表（'+n+'）';
  },
  async download(mode,btn){
    const ids=mode==='plan'?[...this.selected]:[this.current],m=Reports.month;
    if(!ids.length)throw Error('请先勾选公司');
    const type=mode==='actual'?'actual':'plan',label=btn.textContent;
    btn.textContent='生成并校验中…';
    try{
      const res=await fetch('/api/desk/plan?month='+m+'&companies='+ids.join(',')+'&export='+type);
      if(!res.ok)throw Error((await res.json()).error);
      const a=document.createElement('a');a.href=URL.createObjectURL(await res.blob());
      a.download=(ids.length===1?compById(ids[0]).name+'_':'')+m+(type==='plan'?'月度资金计划表':'实际表')+(ids.length===1?'.xlsx':'.zip');
      a.click();setTimeout(()=>URL.revokeObjectURL(a.href),5000);
      jfFlash('已校验并生成 '+ids.length+' 家公司的报表');
    }finally{btn.textContent=label}
  }
};


const Monthly={
  missing(c){return MonthlyLegacy.missing(c)},
  async page(){
    const seq=Reports.seq;
    Reports.plans=null;
    const options=await api('/api/desk/plan-options');
    if(seq!==Reports.seq||S.view!=='plan')return '';
    this.options=options;
    const companies=options.companies,b=Desk.btn;
    this.selected=new Set(companies.filter(c=>!this.selected||this.selected.has(c.id)).map(c=>c.id));
    return `<section class="panel planOverview">
      <div class="dline"><div><h3 id="planMode"></h3><p id="planHint"></p></div>
      <div class="dbar">${b('全选','p.all')}${b('生成计划表','p.generate','',true)}</div></div>
      <div class="planChoices">${companies.map(c=>`<label><input type="checkbox" value="${c.id}" ${this.selected.has(c.id)?'checked':''}>${esc(c.name)}</label>`).join('')}</div>
      <div id="planSelected" role="status"></div>
      <div id="planResults"></div></section><section id="planCompany"></section>`;
  },
  mount(){
    $('.planChoices').onchange=()=>this.update();
    this.update();
  },
  all(){
    const choices=$$('.planChoices input'),on=choices.some(x=>!x.checked);
    for(const el of choices)el.checked=on;
    this.update();
  },
  update(){
    if(!$('#planResults'))return;
    Reports.plans=null;
    this.selected=new Set($$('.planChoices input:checked').map(el=>+el.value));
    $('#planResults').innerHTML=$('#planCompany').innerHTML='';
    const m=Reports.month,now=this.options.current,n=this.selected.size;
    $('#planMode').textContent=!m?'请选择制表月份':m+(m<now?' · 按实际发生数填表':m===now?' · 本月资金计划':' · 未来月份资金计划');
    $('#planHint').textContent=!m?'':m<now?'只计入已入账流水，不含未兑付支票和预算调整。第二列为上月实际数。':
      m===now?'逐笔核对本月已发生和未兑付流水，只补计尚未发生的预计收支。':'按所选月份之前的历史流水测算，上月数据不完整时请核对预算。';
    $('#planSelected').textContent=n?'已选 '+n+' 家，点击「生成计划表」后可预览和下载。':'请至少选择一家公司。';
    $('[data-desk="p.all"]').textContent=n===this.options.companies.length?'取消全选':'全选';
    $('[data-desk="p.generate"]').disabled=!m||!n||this.busy;
    Assist.scope();
  },
  async generate(_,btn){
    const month=Reports.month,companies=[...this.selected].join(','),b=Desk.btn;
    if(this.busy||!month||!companies)return;
    this.busy=true;
    this.update();
    const picker=$('#deskMonth'),all=$('[data-desk="p.all"]'),inputs=[picker,all,...$$('.planChoices input')];
    inputs.forEach(el=>el.disabled=true);
    btn.textContent='生成并校验中…';
    $('#planSelected').textContent='正在读取所选公司的日记账…';
    try{
      const data=await jpost('/api/desk/plan',{month,companies,generate:true});
      if(!btn.isConnected||S.view!=='plan')return;
      Reports.plans=data;
      const ready=data.companies.filter(c=>c.workbook),actual=data.mode==='actual';
      $('#planSelected').textContent='已生成 '+ready.length+' 家'+(ready.length< data.companies.length?'，另有 '+(data.companies.length-ready.length)+' 家需补充分类后重新生成。':'。');
      $('#planResults').innerHTML=`<div class="companyPlans">${data.companies.map(c=>{
        const n=this.missing(c).length;
        return `<article data-company="${c.id}">
          <div><button data-desk="p.choose" data-key="${c.id}">${esc(c.name)}</button></div>
          <button data-desk="p.choose" data-key="${c.id}"><span class="${n?'red':'green'}">${n?'待分类 '+n+' 笔':'已生成'}</span><span>${esc(c.currency)}</span></button>
          <button data-desk="p.choose" data-key="${c.id}">${n?'核对未分类流水':actual?'期末余额':'预计期末'} <b>${n?'→':fmt(c.preview[138])}</b></button>
        </article>`;
      }).join('')}</div>
      <div class="dbar">${b('下载分类明细','p.audit')}${data.archive?b('打包下载 '+ready.length+' 家（ZIP）','p.download','all',true):''}</div>`;
      this.choose(data.companies.find(c=>c.id===(this.current||+S.company))?.id||data.companies[0].id);
    }catch(e){
      if(btn.isConnected)$('#planSelected').textContent='生成失败，请检查后重试。'+e.message;
    }finally{
      this.busy=false;
      inputs.forEach(el=>el.disabled=false);
      btn.textContent='生成计划表';
      if(!btn.isConnected&&S.view==='plan')this.update();
    }
  },
  download(mode){
    const d=Reports.plans,c=this.company,zip=mode==='all';
    const bytes=Uint8Array.from(atob(zip?d.archive:c.workbook),ch=>ch.charCodeAt(0));
    const a=document.createElement('a');
    a.href=URL.createObjectURL(new Blob([bytes],{type:zip?'application/zip':'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}));
    a.download=(zip?'':c.name+'_')+d.month+'月度资金计划表'+(zip?'.zip':'.xlsx');
    a.click();setTimeout(()=>URL.revokeObjectURL(a.href),5000);
  },
  get company(){return Reports.plans?.companies?.find(c=>c.id===this.current)},
  choose(id){
    this.current=+id;
    Assist.scope();
    $$('.companyPlans article').forEach(el=>el.classList.toggle('chosen',+el.dataset.company===this.current));
    const c=this.company,b=Desk.btn,d=Reports.plans,gaps=this.missing(c),v=c.preview,actual=d.mode==='actual';
    const gapBlock=gaps.length?`<div class="planGaps"><b>请先归类以下 ${gaps.length} 笔流水</b>
      ${Reports.table('日期|摘要|对方|原币金额|操作',gaps.map(x=>[esc(x.date),esc(x.text),esc(x.party),esc(x.cur)+' '+fmt(x.value),b('原流水','r.peek',x.id)+b('补充规则','p.classify',x.id)]))}</div>`:'';
    const value=n=>n?`<span class="num">${fmt(n)}</span>`:'—';
    const items=actual?Reports.table('科目 · 点击查看依据|所选月实际|上月实际',c.items.map(x=>[
      b(x.code+' '+x.label,'p.details',x.code)+' '+(x.code===139?'受限':x.income?'收':'支'),value(x.actual),value(x.previous)])):
      Reports.table('科目 · 点击查看依据|上月实际|已匹配笔数|本月已发生|未兑付|剩余预测|建议计划|核定计划',c.items.map(x=>[
      b(x.code+' '+x.label,'p.details',x.code)+' '+(x.code===139?'受限':x.income?'收':'支'),
      value(x.previous),x.code===22&&c.gap!=null?'按需下拨':x.forecast.filter(f=>f.matched).length||'—',
      value(x.actual),value(x.pending),value(x.remaining),value(x.suggested),
      b((x.manual?'已核定 ':'')+fmt(x.plan),'r.budget',c.id+'.'+x.code)]));
    const checks=c.items.flatMap(x=>x.forecast.filter(f=>f.review).map(f=>({x,f})));
    const spikes=checks.filter(t=>t.f.spike);
    const matched=c.items.reduce((n,x)=>n+x.forecast.filter(f=>f.matched).length,0);
    const excluded=c.audit.filter(x=>['一次性','整组剔除','换汇剔除','未兑付支票'].includes(x.kind));
    const top=c.rows.filter(x=>x.converted<0&&['一次性','计入'].includes(x.kind)).sort((x,y)=>x.converted-y.converted).slice(0,10);
    $('#planCompany').innerHTML=`<section class="panel planBook">
      <div class="dline"><div><h3>${esc(c.name)} · ${esc(c.currency)}</h3><p>${d.month} ${actual?'实际':'计划'}与 ${d.previous} 实际 · 标准 140 行模板</p></div>
      <div class="dbar">${actual?'':b('新增预算','r.budget',c.id)}${b('新增规则','r.rule',c.id)}${b('管理规则','p.rules')}
      ${gaps.length?'':b('下载本公司 Excel','p.download','single',true)}</div></div>
      ${gapBlock}
      <div class="kpis">${[['期初余额',c.opening],['经营净额',v[60]],['投资净额',v[98]],['筹资净额',v[135]],...(actual?[['汇率及划转差额',v[136]]]:[]),[actual?'本月净增':'计划净增',v[137]],[actual?'期末余额':'预计期末',v[138]],['可用资金',v[140]]].map(([k,n],i)=>`<span>${k}<b>${gaps.length&&i?'待分类':fmt(n)}</b></span>`).join('')}</div>
      <p>${actual?'本月与上月均按已入账金额列示，点击科目可查看对应流水。':`建议计划 = 本月已发生 + 未兑付 + 剩余预测。已逐笔匹配 ${matched} 笔，相应历史金额不再计入。点击科目查看依据，核定金额优先。
      ${c.gap!=null?'本公司第 22 行按需下拨，按计划流出加上月差额 '+fmt(c.gap)+' 计算，至少覆盖已发生及未兑付金额。':''}`}</p>
      ${spikes.map(({x,f})=>`<p class="planAlert">${b('核对 #'+f.matched,'r.peek',f.matched)} ${esc(x.label)} · ${fmt(f.replacement)} ${esc(c.currency)}，${esc(f.reason)}，已按本月原金额计入。</p>`).join('')}
      ${checks.length?`<details class="planReview"><summary>建议核对 ${checks.length} 笔预测</summary>
        <p>疑似一次性项目默认不再预测。本月已有的实际金额照常计入。需要调整时可核定该科目的整月金额。</p>
        ${Reports.table('科目|历史流水|历史金额|判断依据|本月匹配|剩余预测|操作',checks.map(({x,f})=>[
          b(x.label,'p.details',x.code),this.source(f),value(f.amount),esc(f.reason),f.matched?b('#'+f.matched,'r.peek',f.matched)+' '+fmt(f.replacement):'—',fmt(f.estimate),b('核定科目','r.budget',c.id+'.'+x.code)]))}
      </details>`:''}
      <div class="planRows">${items}</div>
      <details><summary>本月大额支出 · 前十笔</summary>${Reports.detailTable(top)}</details>
      <details><summary>${actual?'已计入的一次性项目及换汇剔除项':'一次性项目、未兑付与剔除项'} · ${excluded.length} 笔</summary>${Reports.detailTable(excluded)}</details>
      <details><summary>公司规律档案及折算汇率</summary>
      <p>折澳门币汇率 · ${esc(Object.entries(d.rates).map(([k,r])=>k+' '+r).join(' / '))}。人民币出表时再除以人民币汇率。上月期末按已入账余额校验，换汇与内部划转差额计入第 136 行。</p>
      <pre>${esc(c.profile||'暂无公司档案')}</pre></details></section>`;
  },
  rules(){
    S.company=this.current;paintCompanySelect();
    return switchView('rules');
  },
  async classify(id){
    const c=this.company,x=this.missing(c).find(x=>x.id==id);
    await Reports.rule(String(c.id));
    const f=$('dialog[open] form.dform');if(!f)return;
    f.elements.keyword.value=x.text||x.party;
    f.elements.direction.value=x.value>0?'in':'out';f.elements.direction.onchange();
    f.elements.code.required=true;
    f.insertAdjacentHTML('afterbegin','<p>规则将应用到本公司同方向的所有匹配流水，保存前请核对关键词。</p>');
  },
  source(f){
    return `<div class="planSource">${Desk.btn(f.date+' #'+f.id,'r.peek',f.id)} ${esc(f.name)}<br>${esc(f.text)}</div>`;
  },
  details(k){
    const c=this.company,x=c.items.find(x=>x.code==k);
    const actual=Reports.plans.mode==='actual',funded=x.code===22&&c.gap!=null;
    const explanation=actual?`<p>所选月实际 ${fmt(x.actual)} · 上月实际 ${fmt(x.previous)}</p>`:
      `<p>本月已发生 ${fmt(x.actual)} + 未兑付 ${fmt(x.pending)} + 剩余预测 ${fmt(x.remaining)} = 建议 ${fmt(x.suggested)} · 核定 ${fmt(x.plan)}</p>`+
      (funded?`<p>按需下拨，按计划流出加上月差额 ${fmt(c.gap)} 计算，至少覆盖本月已发生及未兑付金额。</p>`:
      `<p>在同公司、科目、方向和币种内逐笔匹配。参考近 12 个月，年度及半年规律最多回看 24 个月。金额单位为 ${esc(c.currency)}。</p>`+
      (x.forecast.length?Reports.table('历史流水|历史金额|判断依据|本月匹配流水|剩余预测',x.forecast.map(f=>[
        this.source(f),fmt(f.amount),esc(f.reason),f.matched?Desk.btn('#'+f.matched,'r.peek',f.matched)+' '+fmt(f.replacement):'—',fmt(f.estimate)])):''));
    Desk.box(c.name+' · '+x.label,explanation+'<h4>本月及上月流水</h4>'+Reports.detailTable(c.audit.filter(r=>r.code==k)));
  },
  audit(){
    const d=Reports.plans;
    Desk.csv(d.month+'_资金计划公司分类明细',[['公司','币种','日期','流水ID','摘要','对手方','原币金额','折算金额','方向','科目行号','科目名称','处理','说明'],
      ...d.companies.flatMap(c=>c.audit.map(x=>[c.name,x.cur,x.date,x.id,x.text,x.party,x.value,x.converted,x.value>=0?'流入':'流出',x.code,x.label,x.kind,x.note]))]);
  },
};
