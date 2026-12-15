'use strict';
const Monthly={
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
  get company(){return Reports.plans?.companies?.find(c=>c.id===this.current)},
  choose(id){
    this.current=+id;
    Assist.scope();
    $$('.companyPlans article').forEach(el=>el.classList.toggle('chosen',+el.dataset.company===this.current));
    const c=this.company,b=Desk.btn,d=Reports.plans,gaps=this.missing(c),v=c.preview;
    const gapBlock=gaps.length?`<div class="planGaps"><b>请先归类以下 ${gaps.length} 笔流水</b>
      ${Reports.table('日期|摘要|对方|原币金额|操作',gaps.map(x=>[esc(x.date),esc(x.text),esc(x.party),esc(x.cur)+' '+fmt(x.value),b('原流水','r.peek',x.id)+b('补充规则','p.classify',x.id)]))}</div>`:'';
    const value=n=>n?`<span class="num">${fmt(n)}</span>`:'—';
    const items=Reports.table('科目 · 点击查看依据|上月实际|一次性扣减|上月基准|本月已发生|未兑付|建议计划|核定计划',c.items.map(x=>[
      b(x.code+' '+x.label,'p.details',x.code)+' '+(x.code===139?'受限':x.income?'收':'支'),
      value(x.previous),value(x.once),x.code===22&&c.gap!=null?'按需下拨':value(x.base),value(x.actual),value(x.pending),value(x.suggested),
      b((x.manual?'已核定 ':'')+fmt(x.plan),'r.budget',c.id+'.'+x.code)]));
    const excluded=c.audit.filter(x=>['一次性','整组剔除','换汇剔除','未兑付支票'].includes(x.kind));
    const top=c.rows.filter(x=>x.converted<0&&['一次性','计入'].includes(x.kind)).sort((x,y)=>x.converted-y.converted).slice(0,10);
    $('#planCompany').innerHTML=`<section class="panel planBook">
      <div class="dline"><div><h3>${esc(c.name)} · ${esc(c.currency)}</h3><p>${d.previous} 实际与 ${d.month} 计划 · 标准 140 行模板</p></div>
      <div class="dbar">${b('新增预算','r.budget',c.id)}${b('新增规则','r.rule',c.id)}${b('管理规则','p.rules')}
      ${gaps.length?'':b('实际表','p.download','actual')+b('生成本公司计划表','p.download','single',true)}</div></div>
      ${gapBlock}
      <div class="kpis">${[['期初余额',c.opening],['经营净额',v[60]],['投资净额',v[98]],['筹资净额',v[135]],['计划净增',v[137]],['预计期末',v[138]],['可用资金',v[140]]].map(([k,n],i)=>`<span>${k}<b>${gaps.length&&i?'待分类':fmt(n)}</b></span>`).join('')}</div>
      <p>逐科目比较「上月实际扣除一次性项目」与「本月已发生加未兑付」，取较大值。点击核定金额可调整，清空可恢复建议值。
      ${c.gap!=null?'本公司第 22 行按需下拨，按计划流出加上月差额 '+fmt(c.gap)+' 计算，至少覆盖已发生及未兑付金额。':''}</p>
      <div class="planRows">${items}</div>
      <details><summary>本月大额支出 · 前十笔</summary>${Reports.detailTable(top)}</details>
      <details><summary>一次性项目、未兑付与剔除项 · ${excluded.length} 笔</summary>${Reports.detailTable(excluded)}</details>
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
  details(k){
    const c=this.company,x=c.items.find(x=>x.code==k);
    Desk.box(c.name+' · '+x.label,`<p>上月基准 ${fmt(x.base)} · 本月已发生加未兑付 ${fmt(x.actual+x.pending)} · 建议 ${fmt(x.suggested)} · 核定 ${fmt(x.plan)}</p>`+
      Reports.detailTable(c.audit.filter(r=>r.code==k)));
  },
  audit(){
    const d=Reports.plans;
    Desk.csv(d.month+'_资金计划公司分类明细',[['公司','币种','日期','流水ID','摘要','对手方','原币金额','折算金额','方向','科目行号','科目名称','处理','说明'],
      ...d.companies.flatMap(c=>c.audit.map(x=>[c.name,x.cur,x.date,x.id,x.text,x.party,x.value,x.converted,x.value>=0?'流入':'流出',x.code,x.label,x.kind,x.note]))]);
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
