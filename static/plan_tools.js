'use strict';
// 日记账与补充预测共用同一份资金计划科目表。
const PlanSubjects={
  fetch(company,rows){return jpost('/api/desk/subjects',{company,rows})},
  options(codes,dir,code){
    return '<option value="">请选择科目</option>'+codes.filter(x=>x.direction===dir).map(x=>
      `<option value="${x.id}" ${x.id==code?'selected':''}>${x.id} · ${esc(x.name)}</option>`).join('');
  },
  async ledger(acc){
    const table=$('#jrTable');
    if(!table||!acc||![2,10,11,12].includes(+acc.company_id))return;
    const entries=new Map(S.jr.entries.map(e=>[e.id,e]));
    const rows=$$('tr[data-id][data-sec]',table).map(tr=>[tr,entries.get(+tr.dataset.id)]).filter(([,e])=>e&&!e.transfer_id);
    if(!rows.length)return;
    const d=await this.fetch(acc.company_id,rows.map(([,e])=>({text:e.description,party:e.party,project:e.project,direction:e.debit?'in':'out'})));
    if(!table.isConnected)return;
    rows.forEach(([tr,e],i)=>{
      const item=d.items[i],code=d.codes.find(x=>x.id===item.code);
      if(item.reason==='已指定'||!$('.desc-cell',tr))return;
      $('.desc-cell',tr).insertAdjacentHTML('beforeend',`<div class="jrSubject" title="${esc(item.reason)}">资金计划 · ${esc(code?code.name:item.reason)}</div>`);
    });
  },
  entry(form,account){
    const fld=form.elements,project=fld.project;
    const panel=document.createElement('div');
    panel.className='field full entrySubject';panel.hidden=true;
    project.parentElement.after(panel);
    let seq=0,timer;
    const update=()=>{
      clearTimeout(timer);
      const id=++seq,company=accById(+fld.account_id?.value||account.id)?.company_id;
      panel.hidden=true;
      if(![2,10,11,12].includes(+company))return;
      const text=fld.description.value.trim(),party=fld.party.value.trim();
      if(!text)return;
      const dir=+fld.debit.value?'in':+fld.credit.value?'out':/^(收|入账|存入)/.test(text)?'in':'out';
      timer=setTimeout(async()=>{
        try{
          const {items:[item],codes}=await this.fetch(company,[{direction:dir,text,party}]);
          if(!form.isConnected||id!==seq)return;
          panel.innerHTML=`<div class="dbar"><span>计划科目 · ${dir==='in'?'收入':'支出'} · ${esc(item.reason)}</span>
            <select class="inp" aria-label="资金计划科目">${this.options(codes,dir,item.code)}</select>
            <button class="btn sm" type="button">填入项目</button></div>`;
          panel.hidden=false;
          $('button',panel).onclick=()=>{
            const choice=codes.find(x=>x.id===$('select',panel).value*1);
            if(!choice)return jfFlash('请先选择科目');
            if(project.value&&!project.value.startsWith('【计划')&&!confirm('覆盖已填写的资金计划项目？'))return;
            project.value='【计划'+choice.id+'】'+choice.name;
          };
        }catch(e){if(id===seq)panel.hidden=true}
      },220);
    };
    for(const key of ['account_id','party','description','debit','credit']){
      fld[key]?.addEventListener(key==='account_id'?'change':'input',update);
    }
    update();
  }
};

Object.assign(Monthly,{
  changed(note){
    if(S.view!=='plan'||!Reports.plans?.companies||!$('#planCompany'))return;
    this.dirty=true;
    $('#planSelected').textContent='已有更改，更新后可复制或下载。';
    $('#planDirty').hidden=false;
    $('[data-desk="p.generate"]').textContent='更新计划表';
    $$('[data-desk="p.download"],[data-desk="p.copySheet"],[data-desk="p.audit"]').forEach(b=>b.disabled=true);
    jfFlash(note+'，可继续操作');
  },
  regenerate(){
    $('[data-desk="p.generate"]').click();
  },
  sheet(c){
    const s=c.sheet;
    if(!s)return '';
    return `<div class="dline sheetBar"><b>计划表预览 · ${esc(c.currency)}</b>
      <div class="dbar"><span class="muted small">复制 D8:E140，粘贴到 D8</span>
      ${Desk.btn('复制两列金额','p.copySheet','',true)}</div></div>
      <div class="sheetWrap"><table class="planSheet"><colgroup><col><col><col><col></colgroup>
        <thead><tr><th colspan="4">${esc(s.title)}</th></tr>
        <tr><th colspan="2">${esc(s.meta[0])}</th><th>${esc(s.meta[1])}</th><th>${esc(s.meta[2])}</th></tr>
        <tr>${s.headers.map(h=>`<th>${esc(h)}</th>`).join('')}</tr></thead>
        <tbody>${s.rows.map((r,i)=>`<tr data-row="${i+8}">${r.values.map((v,j)=>
          `<td style="background-color:#${r.colors[j]}">${j<2?esc(v):v==null?'':fmt(v)}</td>`).join('')}</tr>`).join('')}</tbody>
      </table></div>`;
  },
  async copySheet(){
    if(this.dirty||!this.company?.sheet)throw Error('请先更新计划表');
    const text=this.company.sheet.rows.map(r=>r.values.slice(2).map(v=>v==null?'':Number(v).toFixed(2)).join('\t')).join('\r\n');
    if(await copyText(text))jfFlash('已复制 133 行 × 2 列，请从 D8 粘贴为值');
    else{
      const dlg=Desk.box('浏览器未允许复制，按 Ctrl+C 复制',`<textarea readonly>${esc(text)}</textarea>`);
      $('textarea',dlg).select();
    }
  },
  async extras(){
    const month=Reports.month,companies=this.options.companies.filter(c=>this.selected.has(c.id));
    if(!companies.length||!month||month<this.options.current)throw Error('请勾选公司并选择本月或未来月份');
    const dlg=Desk.box('补充预测',`<form class="extraForm">
      <div class="dbar"><select aria-label="预测公司" class="inp" name="company">${companies.map(c=>`<option value="${c.id}" ${c.id===this.current?'selected':''}>${esc(c.name)}</option>`).join('')}</select>
        <b>${month}</b><span class="extraCurrency"></span></div>
      <p>只加入这个月的资金计划，不写入日记账。可连续添加多笔，完成后点击生成。</p>
      <div class="extraFields"><label>摘要<input required maxlength="300" class="inp" name="text" placeholder="例如，办公室租金"></label>
        <label>方向<select class="inp" name="direction"><option value="out">支出</option><option value="in">收入</option></select></label>
        <label>金额<input required name="amount" class="inp" type="number" min="0.01" step="0.01" placeholder="0.00"></label></div>
      <div class="dbar"><select required name="code" class="inp" aria-label="预测科目"></select><span class="extraReason"></span></div>
      <p><label><input name="additional" type="checkbox"> 额外新增，允许与同摘要流水或预测并存</label></p>
      <p>默认匹配同科目、同摘要的一笔。已有实际或未兑付时不再追加，否则替换同名自动预测。科目核定总额优先。</p>
      <div class="dbar"><button class="btn primary">加入预测</button><button type="reset" class="btn">清空输入</button><span class="red" role="alert"></span></div>
      <div class="extraList"></div></form>`);
    const form=$('form',dlg),el=form.elements,list=$('.extraList',dlg),reason=$('.extraReason',dlg),err=$('[role=alert]',dlg),save=$('.primary',form);
    let editing=0,codes=[],seq=0,timer,manualDir=false;
    const reset=()=>{
      ++seq;editing=0;manualDir=false;el.direction.value='out';err.textContent=reason.textContent='';save.textContent='加入预测';
      el.text.value=el.amount.value='';el.additional.checked=false;
      el.code.innerHTML=PlanSubjects.options(codes,el.direction.value);
      el.text.focus();
    };
    const refresh=async()=>{
      const company=+el.company.value;
      list.onclick=null;
      list.textContent='读取中…';
      const [cat,{items}]=await Promise.all([PlanSubjects.fetch(company,[]),api('/api/desk/extras?company='+company+'&month='+month)]);
      if(+el.company.value!==company)return;
      codes=cat.codes;
      $('.extraCurrency',dlg).textContent=cat.currency;
      reset();
      list.innerHTML=items.length?Reports.table('摘要|方向|科目|金额|操作',items.map(x=>[
        esc(x.text),x.direction==='in'?'收入':'支出',esc(codes.find(c=>c.id===x.code)?.name),fmt(x.amount/100),
        `<button class="btn sm" type="button" data-edit="${x.id}">修改</button> <button class="btn sm" type="button" data-remove="${x.id}">删除</button>`])):'<p>还没有补充预测。</p>';
      list.onclick=async e=>{
        const x=items.find(x=>x.id===(+(e.target.dataset.edit||e.target.dataset.remove)));
        if(!x)return;
        if(e.target.dataset.edit){
          ++seq;manualDir=true;editing=x.id;save.textContent='保存修改';reason.textContent='已选科目';
          el.text.value=x.text;el.amount.value=x.amount/100;el.direction.value=x.direction;
          el.code.innerHTML=PlanSubjects.options(codes,x.direction,x.code);el.additional.checked=x.additional;el.text.focus();
        }else if(confirm('删除这笔补充预测？')){
          try{await jpost('/api/desk/extras',{company,month,id:x.id,remove:true});this.changed('预测已删除');await refresh()}catch(e){err.textContent=e.message}
        }
      };
    };
    const suggest=()=>{
      const n=++seq,dir=el.direction.value,text=el.text.value.trim();
      el.code.innerHTML=PlanSubjects.options(codes,dir);
      clearTimeout(timer);reason.textContent=text?'正在匹配…':'';
      if(!text)return;
      timer=setTimeout(async()=>{
        try{
          const {items:[item]}=await PlanSubjects.fetch(+el.company.value,[{text,direction:dir}]);
          if(n!==seq)return;
          el.code.value=item.code||'';reason.textContent=item.reason;
        }catch(e){if(n===seq)reason.textContent='请手动选择'}
      },180);
    };
    el.text.oninput=()=>{
      if(!manualDir)el.direction.value=/^(收(?!费)|入账|存入|退回)|收入$/.test(el.text.value.trim())?'in':'out';
      suggest();
    };
    el.direction.onchange=()=>{manualDir=true;suggest()};
    el.code.onchange=()=>{++seq;reason.textContent='手工选择'};
    el.company.onchange=()=>{reset();refresh().catch(e=>err.textContent=e.message)};
    form.onreset=e=>{e.preventDefault();reset()};
    form.onsubmit=async e=>{
      e.preventDefault();save.disabled=true;
      try{
        await jpost('/api/desk/extras',{...Object.fromEntries(new FormData(form)),month,id:editing,additional:el.additional.checked});
        this.changed('预测已保存');await refresh();
      }catch(e){err.textContent=e.message}finally{save.disabled=false}
    };
    await refresh();
  }
});
