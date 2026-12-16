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
      <div class="dbar">${b('补充预测','p.extras')}${b('预测规律','p.patterns')}${b('全选','p.all')}${b('生成计划表','p.generate','',true)}</div></div>
      <div class="planChoices">${companies.map(c=>`<label><input type="checkbox" value="${c.id}" ${this.selected.has(c.id)?'checked':''}>${esc(c.name)}</label>`).join('')}</div>
      <div id="planSelected" role="status"></div>
      <div id="planResults"></div></section><div id="planDirty" hidden>已保存更改，当前仍显示上次生成的结果。可继续确认或录入。 ${b('更新计划表','p.regenerate','',true)}</div><section id="planCompany"></section>`;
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
    this.dirty=false;
    $('#planDirty').hidden=true;
    $('[data-desk="p.generate"]').textContent='生成计划表';
    Reports.plans=null;
    this.selected=new Set($$('.planChoices input:checked').map(el=>+el.value));
    $('#planResults').innerHTML=$('#planCompany').innerHTML='';
    const m=Reports.month,now=this.options.current,n=this.selected.size;
    $('#planMode').textContent=!m?'请选择制表月份':m+(m<now?' · 按实际发生数填表':m===now?' · 本月资金计划':' · 未来月份资金计划');
    $('#planHint').textContent=!m?'':m<now?'只计入已入账流水，不含未兑付支票和预算调整。第二列为上月实际数。':
      m===now?'逐笔核对本月已发生和未兑付流水，只补计尚未发生的预计收支。':'按所选月份之前的历史流水测算，上月数据不完整时请核对预算。';
    $('#planSelected').textContent=n?'已选 '+n+' 家，点击「生成计划表」后可预览和下载。':'请至少选择一家公司。';
    $('[data-desk="p.all"]').textContent=n===this.options.companies.length?'取消全选':'全选';
    $('[data-desk="p.extras"]').hidden=!m||m<now;
    $('[data-desk="p.extras"]').disabled=!n||this.busy;
    $('[data-desk="p.generate"]').disabled=!m||!n||this.busy;
    Assist.scope();
  },
  async generate(_,btn){
    const month=Reports.month,companies=[...this.selected].join(','),b=Desk.btn;
    if(this.busy||!month||!companies)return;
    this.busy=true;
    this.update();
    const picker=$('#deskMonth'),all=$('[data-desk="p.all"]'),inputs=[picker,all,$('[data-desk="p.extras"]'),$('[data-desk="p.patterns"]'),...$$('.planChoices input')];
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
          b(x.label,'p.details',x.code),this.source(f),value(f.amount),esc(f.reason),f.matched?b('#'+f.matched,'r.peek',f.matched)+' '+fmt(f.replacement):'—',fmt(f.estimate),b(f.rule?'编辑规律':'确认规律','p.confirmPattern',[x.code,f.id,f.rule].join('.'))+b('核定科目','r.budget',c.id+'.'+x.code)]))}
      </details>`:''}
      ${c.additions?.length?`<details><summary>补充预测 · ${c.additions.length} 笔</summary>
        ${Reports.table('摘要|计划科目|输入金额|处理|计入建议',c.additions.map(a=>[esc(a.text),esc(d.codes.find(x=>x.id===a.code)?.name),fmt(a.amount/100),esc(a.reason),fmt(a.estimate)]))}</details>`:''}
      ${this.sheet(c)}
      <details class="planBasis" ${c.sheet?'':'open'}><summary>预测依据与科目核定</summary><div class="planRows">${items}</div></details>
      <details><summary>本月大额支出 · 前十笔</summary>${Reports.detailTable(top)}</details>
      <details><summary>${actual?'已计入的一次性项目及换汇剔除项':'一次性项目、未兑付与剔除项'} · ${excluded.length} 笔</summary>${Reports.detailTable(excluded)}</details>
      <details><summary>公司规律档案及折算汇率</summary>
      <p>折澳门币汇率 · ${esc(Object.entries(d.rates).map(([k,r])=>k+' '+r).join(' / '))}。人民币出表时再除以人民币汇率。上月期末按已入账余额校验，换汇与内部划转差额计入第 136 行。</p>
      <pre>${esc(c.profile||'暂无公司档案')}</pre></details></section>`;
    if(this.dirty)$$('#planCompany [data-desk="p.copySheet"],#planCompany [data-desk="p.download"]').forEach(el=>el.disabled=true);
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
  patternLabel(r){
    return ({0:'一次性',1:'每月',3:'每季度',6:'每半年',12:'每年'})[r.step]||'每 '+r.step+' 个月';
  },
  patternAmount(r){
    return !r.step?'不延续':r.fixed?fmt(r.fixed/100)+' '+r.currency:'随历史更新';
  },
  async patterns(key){
    const companies=this.options.companies;
    const cid=+key||this.company?.id||companies.find(c=>this.selected.has(c.id))?.id||companies[0]?.id;
    if(!cid)return;
    const dlg=Desk.box('预测规律',`<div class="dbar"><select class="inp" aria-label="规律所属公司">${companies.map(c=>`<option value="${c.id}" ${c.id===cid?'selected':''}>${esc(c.name)}</option>`).join('')}</select></div>
      <p>从「建议核对」或科目明细确认规律。单月设置优先于长期规律，停用后恢复自动预测。</p>
      <div class="patternList"></div>`);
    const select=$('select',dlg),list=$('.patternList',dlg);
    const render=async()=>{
      const id=+select.value;
      list.textContent='正在读取…';
      const {items}=await api('/api/desk/patterns?company='+id);
      if(+select.value!==id||!dlg.open)return;
      this.savedPatterns=items;
      list.innerHTML=items.length?Reports.table('科目及来源|周期|首次到期|预计金额|适用范围|状态|操作',items.map(r=>[
        `<div class="planSource"><b>${esc(r.label)}</b> · ${esc(r.cur)}<br>${esc(r.party)} ${esc(r.text)}</div>`,
        this.patternLabel(r),r.step?r.anchor:'—',this.patternAmount(r),r.scope?'仅 '+r.scope:r.start+' 起',
        r.active?'<span class="green">使用中</span>':'已停用',
        Desk.btn('编辑','p.editPattern',r.id)+Desk.btn(r.active?'停用':'启用','p.togglePattern',r.id)+
        Desk.btn('记录','p.patternLog',r.id)+Desk.btn('删除','p.removePattern',r.id)])):'<p>这家公司还没有确认过预测规律。</p>';
    };
    this.reloadPatterns=render;
    select.onchange=()=>render().catch(e=>list.textContent=e.message);
    await render();
  },
  async patternLog(id){
    const r=this.savedPatterns.find(x=>x.id==id);
    const {items}=await api('/api/desk/patterns?company='+r.company+'&id='+id);
    Desk.box('确认记录 · '+r.label,Reports.table('时间|操作|周期|首次到期|预计金额|适用范围|状态',items.map(({at,op,item:x})=>[
      esc(at),esc(op),this.patternLabel(x),x.step?x.anchor:'—',this.patternAmount(x),x.scope?'仅 '+x.scope:x.start+' 起',x.active?'启用':'停用'])));
  },
  togglePattern(id){return this.modifyPattern(id,'toggle')},
  removePattern(id){return this.modifyPattern(id,'delete')},
  async modifyPattern(id,op){
    const r=this.savedPatterns.find(x=>x.id==id);
    if(op==='delete'&&!confirm('删除「'+r.text+'」的预测规律？原始流水不受影响。'))return;
    await jpost('/api/desk/patterns',{company:r.company,id:r.id,version:r.version,op});
    this.changed('规律已更新');
    await this.reloadPatterns();
  },
  editPattern(id){
    this.patternForm(this.savedPatterns.find(x=>x.id==id),true);
  },
  async confirmPattern(key){
    const [code,eid,rule]=key.split('.').map(Number),c=this.company;
    if(rule){
      const {items}=await api('/api/desk/patterns?company='+c.id);
      const r=items.find(x=>x.id===rule);
      if(!r)throw Error('规律已变化，请重新生成');
      this.patternForm(r,false);
      return;
    }
    const x=c.items.find(z=>z.code===code);
    const f=x.forecast.find(z=>z.id===eid);
    const row=c.audit.find(z=>z.id===eid);
    this.patternForm({company:c.id,label:x.label,code,entry:eid,date:f?.date||row.date,
      text:f?.text??row.text,party:f?.name??row.party,currency:c.currency,
      reference:Math.round(Math.abs(f?.amount??row.converted)*100),start:Reports.month,step:0,
      reason:f?.reason||'本月已发生，确认以后月份的规律'},false);
  },
  patternForm(r,manage){
    const company=this.options.companies.find(c=>c.id===r.company),steps=[0,1,3,6,12];
    const dlg=Desk.box(r.id?'编辑预测规律':'确认预测规律',`<form class="patternForm">
      <div class="patternInfo"><b>${esc(company.name)} · ${esc(r.label)}</b>
        <p>${esc(r.date)}　${esc(r.party)}　${esc(r.text)}</p>
        <strong>${fmt(r.reference/100)} ${esc(r.currency)}</strong>　${esc(r.reason||'来源流水 #'+r.entry)}</div>
      <div class="patternSteps">${[...steps,-1].map(n=>`<label><input type="radio" name="step" value="${n}" ${(steps.includes(r.step)?r.step:-1)===n?'checked':''}>${n<0?'自定义':this.patternLabel({step:n})}</label>`).join('')}</div>
      <div class="dform">
        <label>间隔月数<input type="number" class="inp" name="interval" min="1" max="120" value="${r.step||2}" required></label>
        <label>首次到期<input type="month" class="inp" name="anchor" value="${r.anchor||r.date.slice(0,7)}" required></label>
        <label>预计金额（${esc(r.currency)}）<input class="inp" name="amount" type="number" min="0.01" step="0.01" placeholder="留空，取最近三次的中位数" value="${r.fixed?r.fixed/100:''}"></label>
      </div>
      <label><input type="checkbox" name="remember" ${r.scope?'':'checked'}> 记住本次判断，应用于以后月份</label>
      <p class="patternHint"></p>
      <p>按同公司、科目、方向、币种、对方及去除账期的摘要识别，每月对应一笔。已发生及未兑付金额照常计入，核定预算优先。</p>
      <div role="alert" class="red"></div><button class="btn primary">保存规律</button></form>`);
    const form=$('form',dlg),el=form.elements;
    if(r.id&&manage)el.remember.disabled=true;
    const exception=()=>r.id&&!manage&&!r.scope&&!el.remember.checked;
    const refresh=()=>{
      const n=+el.step.value;
      for(const input of [el.interval,el.anchor,el.amount]){
        input.disabled=input===el.interval?n!==-1:!n;
        input.parentElement.hidden=input.disabled;
      }
      const step=n===-1?+el.interval.value:n;
      const index=m=>+m.slice(0,4)*12+Number(m.slice(5,7))-1;
      const month=manage?r.start:Reports.month;
      const gap=index(month)-index(el.anchor.value);
      const due=step&&gap>=0&&gap%step===0;
      $('.patternHint',dlg).textContent=(el.remember.checked?r.start+' 起生效':exception()?'仅用于 '+month+'，保留长期规律':'仅用于 '+r.start)+'，'+(due?'所选月到期，若已匹配则不再预测。':'所选月不追加预测。')+(r.active===false?' 该规律处于停用状态。':'');
    };
    form.oninput=refresh;refresh();
    form.onsubmit=async e=>{
      e.preventDefault();
      const btn=$('.primary',dlg);
      btn.disabled=true;
      try{
        const saved=await jpost('/api/desk/patterns',{...r,reference:r.reference/100,month:exception()?Reports.month:r.start,
          op:exception()?'exception':'save',
          step:+el.step.value===-1?+el.interval.value:+el.step.value,anchor:el.anchor.value,
          amount:el.amount.value,remember:el.remember.checked});
        dlg.close();
        if(manage)await this.reloadPatterns();
        else for(const button of $$('[data-desk="p.confirmPattern"]')){
          const [code,eid,rid]=button.dataset.key.split('.');
          if(+code===r.code&&(+eid===r.entry||r.id&&+rid===r.id)){
            button.dataset.key=[code,eid,saved.item.id].join('.');
            button.textContent='已确认 · 编辑';
          }
        }
        this.changed('规律已保存');
      }catch(err){$('[role="alert"]',dlg).textContent=err.message}
      finally{btn.disabled=false}
    };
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
      (x.forecast.length?Reports.table('历史流水|历史金额|判断依据|本月匹配流水|剩余预测|规律',x.forecast.map(f=>[
        this.source(f),fmt(f.amount),esc(f.reason),f.matched?Desk.btn('#'+f.matched,'r.peek',f.matched)+' '+fmt(f.replacement):'—',fmt(f.estimate),
        Desk.btn(f.rule?'编辑规律':'确认规律','p.confirmPattern',[x.code,f.id,f.rule].join('.'))])):''));
    const rows=c.audit.filter(r=>r.code==k);
    const extras=c.additions?.filter(a=>a.code==k)||[];
    const extraTable=extras.length?Reports.table('补充预测|金额|处理|计入建议',extras.map(a=>[esc(a.text),fmt(a.amount/100),esc(a.reason),fmt(a.estimate)])):'';
    const dlg=Desk.box(c.name+' · '+x.label,explanation+extraTable+'<h4>本月及上月流水</h4>'+Reports.detailTable(rows));
    dlg.classList.add('patternDetails');
    if(!actual&&!funded)for(const row of rows){
      const peek=$$('.dtwrap',dlg).at(-1).querySelector('[data-key="'+row.id+'"]');
      const f=x.forecast.find(z=>z.id===row.id||z.matched===row.id);
      peek?.insertAdjacentHTML('afterend',Desk.btn(f?.rule?'编辑规律':'确认规律','p.confirmPattern',[x.code,row.id,f?.rule].join('.')));
    }
  },
  audit(){
    const d=Reports.plans;
    Desk.csv(d.month+'_资金计划公司分类明细',[['公司','币种','日期','流水ID','摘要','对手方','原币金额','折算金额','方向','科目行号','科目名称','处理','说明'],
      ...d.companies.flatMap(c=>c.audit.map(x=>[c.name,x.cur,x.date,x.id,x.text,x.party,x.value,x.converted,x.value>=0?'流入':'流出',x.code,x.label,x.kind,x.note]))]);
  },
};
