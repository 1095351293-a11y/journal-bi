'use strict';

// 在原表单中移动现有字段，保留上传、调拨、标签和小明细的事件及保存流程。
const EntryEditor={
  mount(form,account,entry){
    form.classList.add('compactEntry');
    const grid=$('#nfGroup',form),fields=form.elements;
    const field=id=>$(id,form).closest('.field');
    const toggle=(name,title,icon,children,active=false)=>{
      const part=document.createElement('details');
      part.className='entryPanel';part.id='entry-'+name;
      part.innerHTML=`<summary><svg viewBox="0 0 24 24" aria-hidden="true"><path d="${icon}"/></svg>${title}<i></i></summary><div class="form-grid"></div>`;
      $('.form-grid',part).append(...children);
      part.classList.toggle('hasValue',active);
      return part;
    };
    const segment=$('#entModeSeg',form);
    if(segment){
      $('[data-emode="normal"]',segment).textContent='普通流水';
      $('[data-emode="transfer"]',segment).textContent='资金调拨';
      $('#tfGroup',form).prepend($('#entModeTip',form));
      $('#entModeTip',form).classList.add('full');
    }
    const pay=toggle('pay','支付与打印','M5 9V3h14v6M5 17H2V9h20v8h-3M5 14h14v7H5z',
      [field('#entPayMethod'),field('#entPrintTpl'),$('#entPayBox',form)],!!entry.pay_method||!!entry.print_tpl);
    const split=toggle('split','小明细','M4 5h16M4 12h16M4 19h16',
      [field('#itemEditor')],!!entry.items?.length);
    const notes=toggle('notes','标签与备注','M3 3h9l10 10-9 9L3 12zM8 8h.01',
      [field('#tagPicker'),$('#entNoteField',form)],!!entry.tags?.length||!!entry.note);
    const files=toggle('files','电子凭证','M19 12l-8 8a6 6 0 0 1-8-8l9-9a4 4 0 0 1 6 6l-9 9a2 2 0 0 1-3-3l8-8',
      [field('#attZone')],!!entry.attachments?.length);
    const extras=document.createElement('div');
    extras.className='entryPanels full';extras.append(pay,split,notes,files);
    for(const section of extras.children){
      section.addEventListener('toggle',()=>{
        if(section.open)for(const other of extras.children)if(other!==section)other.open=false;
      });
    }
    if($('#aiDrop',form)){
      const ai=toggle('receipt','AI 识别单据','M4 3h16v18H4zM8 8h8M8 12h8M8 16h4',[field('#aiDrop')]);
      ai.classList.add('full');
      grid.prepend(ai);
      const trigger=document.createElement('button');
      trigger.type='button';trigger.className='receiptToggle';
      trigger.innerHTML=$('summary',ai).innerHTML;
      trigger.setAttribute('aria-controls',ai.id);
      segment.append(trigger);
      trigger.onclick=()=>ai.open=!ai.open;
      ai.ontoggle=()=>trigger.setAttribute('aria-expanded',String(ai.open));
    }
    const acc=fields.account_id?.closest('.field')||document.createElement('div');
    acc.className='field entryAccount';
    if(!fields.account_id){
      acc.innerHTML=`<label>账户</label><div class="entryAccountName">${esc(account.name)} · ${esc(account.currency)}</div>`;
    }else{
      const label=$('label',acc);
      label.title=label.textContent;label.textContent='账户';
    }
    const flags=document.createElement('div');flags.className='entryFlags full';
    flags.append(field('#pendChk'),field('#grpInChk'));
    for(const [label,text] of [[$('#pendChk',flags),'未兑现 / 未到账'],[$('#grpInChk',flags),'集团下拨']]){
      const wrap=label.parentElement;
      wrap.title=wrap.textContent.trim();wrap.replaceChildren(label,text);
    }
    const project=fields.project.parentElement;
    project.classList.add('full','entryProject');
    const amounts=document.createElement('div');
    amounts.className='entryAmounts full';
    amounts.append(fields.debit.parentElement,fields.credit.parentElement);
    grid.append(acc,field('#entDate'),fields.description.parentElement,fields.party.parentElement,
      fields.check_no.parentElement,amounts,project,flags,extras);
    const submit=$('[type=submit]',form);
    if(!entry.id)submit.textContent='保存流水';
    form.addEventListener('invalid',ev=>{
      const details=ev.target.closest('details');
      if(details)details.open=true;
    },true);
    this.partyChoices(form);
    if(!entry.transfer_id)this.project(form,account,entry);
  },
  partyChoices(form){
    // S.parties 来自 /api/parties，启动及保存后更新。使用完整档案做包含匹配。
    const selector='input[name="party"],input[data-k="party"]';
    const list=document.createElement('div');
    list.id='entryPartyChoices';list.className='partyChoices';list.role='listbox';
    list.setAttribute('aria-label','对方单位候选');
    let input,choices=[],index=-1,picking=false;
    const normalize=s=>s.normalize('NFKC').replace(/\s+/g,'').toLowerCase();
    const hide=()=>{
      list.remove();
      input?.setAttribute('aria-expanded','false');
      input?.removeAttribute('aria-activedescendant');
      index=-1;
    };
    const pick=i=>{
      if(!choices[i])return;
      hide();input.value=choices[i].name;
      picking=true;
      try{input.dispatchEvent(new Event('input',{bubbles:true}))}finally{picking=false}
    };
    const search=()=>{
      hide();
      const q=normalize(input.value);
      if(!q||document.activeElement!==input)return;
      choices=S.parties.map(p=>({...p,key:normalize(p.name)})).filter(p=>p.key.includes(q))
        .sort((a,b)=>Number(b.key===q)-Number(a.key===q)||Number(b.key.startsWith(q))-Number(a.key.startsWith(q))||
          b.usage_count-a.usage_count||a.name.localeCompare(b.name,'zh'));
      if(!choices.length)return;
      list.replaceChildren();
      for(const [i,p] of choices.entries()){
        const option=document.createElement('div');
        option.id='partyChoice'+i;option.role='option';option.textContent=p.name;
        option.onclick=()=>pick(i);
        list.append(option);
      }
      const parent=input.parentElement;
      parent.classList.add('partyField');
      const rect=input.getBoundingClientRect(),box=form.closest('#modalBox').getBoundingClientRect();
      const up=box.bottom-rect.bottom<225&&rect.top-box.top>200;
      list.style.top=up?'auto':(input.offsetTop+input.offsetHeight+4)+'px';
      list.style.bottom=up?(parent.clientHeight-input.offsetTop+4)+'px':'auto';
      parent.append(list);list.scrollTop=0;
      input.setAttribute('aria-expanded','true');
    };
    list.onmousedown=e=>e.preventDefault();
    form.elements.party.removeAttribute('list');
    form.elements.party.placeholder='输入一个字查找对方单位';
    form.addEventListener('focusin',e=>{
      if(!e.target.matches(selector))return;
      input=e.target;
      input.autocomplete='off';input.role='combobox';
      input.setAttribute('aria-label','对方单位');
      input.setAttribute('aria-autocomplete','list');
      input.setAttribute('aria-controls',list.id);
      search();
    });
    form.addEventListener('focusout',e=>{if(e.target===input)hide()});
    form.addEventListener('input',e=>{
      if(e.target!==input||picking)return;
      if(e.isComposing)hide();else search();
    });
    form.addEventListener('compositionend',e=>{if(e.target===input)search()});
    form.addEventListener('keydown',e=>{
      if(e.target!==input||e.isComposing||e.keyCode===229)return;
      if(!list.isConnected&&e.key==='ArrowDown')search();
      if(!list.isConnected||!['ArrowDown','ArrowUp','Enter','Escape'].includes(e.key))return;
      e.preventDefault();e.stopPropagation();
      if(e.key==='Escape')return hide();
      if(e.key==='Enter')return index<0?hide():pick(index);
      list.children[index]?.setAttribute('aria-selected','false');
      index=e.key==='ArrowDown'?(index+1)%choices.length:(index<=0?choices.length:index)-1;
      const current=list.children[index];
      current.setAttribute('aria-selected','true');
      input.setAttribute('aria-activedescendant',current.id);
      current.scrollIntoView({block:'nearest'});
    });
  },
  project(form,account,entry){
    const fields=form.elements,raw=fields.project,wrap=raw.parentElement;
    const label=$('label',wrap);
    label.htmlFor='entryProjectSelect';
    label.insertAdjacentHTML('beforeend','<span class="projectStatus" role="status"></span>');
    const status=$('.projectStatus',wrap);
    const controls=document.createElement('div');controls.className='projectControls';
    controls.innerHTML=`<select id="entryProjectSelect" class="inp" aria-label="资金计划项目"></select>
      <button type="button" class="btn aiProject" title="仅将摘要、收支方向和候选项目发送给已配置的 AI 模型">AI 识别</button>`;
    raw.before(controls);
    const select=$('select',controls),ai=$('button',controls);
    let revision=0,timer,latest='',catalog=[],mode=raw.value?'saved':'auto',direction='',cid=0,loading;
    const saved=raw.value;
    // 复制新建时先保留来源项目。首次改动业务字段后解除继承，手选项目仍受保护。
    let inherited=!entry.id&&!!saved;
    raw.addEventListener('input',()=>{inherited=false});
    const learner=form.learning=Learning.attach(form,entry,select);
    form.learningFlags=()=>({...learner.flags(),project:mode==='auto'||mode==='ai'});
    let previousText=fields.description.value.trim(),both=false;
    form.finishProject=async()=>{
      while(form.isConnected&&(timer||loading)){
        const pending=timer?start():loading;
        await pending;
        if(pending===loading)loading=null;
      }
    };
    let start;
    let emptyLabel='请选择项目';
    const emptyState=label=>{
      emptyLabel=label;
      if(select.options[0])select.options[0].textContent=label;
    };
    const options=()=>{
      const groups=new Map();
      for(const c of catalog.filter(c=>(both||c.direction===direction)&&!c.hasChildren)){
        const title=(both?(c.direction==='in'?'收入 · ':'支出 · '):'')+c.activity+' · '+(c.parent||'其他项目');
        if(!groups.has(title))groups.set(title,[]);
        groups.get(title).push(c);
      }
      select.innerHTML='<option value="">'+esc(emptyLabel)+'</option>'+
        [...groups].map(([title,choices])=>`<optgroup label="${esc(title)}">${choices.map(c=>
          `<option value="${c.id}">${esc(c.name)}</option>`).join('')}</optgroup>`).join('')+
        '<option value="free">手动填写其他项目…</option>';
    };
    const show=(code,source)=>{
      const choice=catalog.find(c=>c.id===+code&&c.direction===direction&&!c.hasChildren);
      if(mode==='saved'){
        const found=raw.value.match(/^【计划(\d+)】/);
        if(found&&catalog.some(c=>c.id===+found[1]&&c.direction===direction&&!c.hasChildren)){
          select.value=found[1];raw.hidden=true;status.textContent=inherited?'沿用原流水':'已保存';return;
        }
        mode='free';
      }
      raw.hidden=mode!=='free';
      if(mode==='free'){select.value='free';status.textContent=inherited?'沿用原流水':'手动填写';return}
      select.value=choice?String(choice.id):'';
      raw.value=choice?'【计划'+choice.id+'】'+choice.name:'';
      if(choice){
        emptyState('重新按摘要匹配');status.textContent=source;
      }else if(!fields.description.value.trim()){
        emptyState('请选择项目');status.textContent='';
      }else if(source==='不计入计划'){
        emptyState('不计入计划');status.textContent='按公司规则不计入计划';
      }else{
        emptyState('未识别，请手动选择');status.textContent='未识别到资金计划项目';
      }
    };
    const refresh=event=>{
      if(inherited&&event){
        inherited=false;mode='auto';latest='';
      }
      const text=fields.description.value.trim(),party=learner.flags().party?'':fields.party.value.trim();
      const company=accById(+fields.account_id?.value||account.id)?.company_id;
      const noAmount=!+fields.debit.value&&!+fields.credit.value;
      const picked=(mode==='manual'||mode==='ai'&&text===previousText)&&catalog.find(c=>c.id===+select.value);
      const dir=+fields.debit.value?'in':+fields.credit.value?'out':picked?picked.direction:/^(收(?!费)|入账|存入|退回)|收入$/.test(text)?'in':'out';
      const sig=JSON.stringify([company,dir,text,party]);
      if(sig===latest){
        if(both!==noAmount){
          both=noAmount;
          const current=select.value;
          options();select.value=current;
        }
        return;
      }
      learner.clear();
      const switched=cid&&(cid!==company||direction!==dir);
      const changed=!!latest;
      const rebuild=both!==noAmount||switched;
      both=noAmount;
      latest=sig;cid=company;direction=dir;
      const id=++revision;
      clearTimeout(timer);timer=null;loading=null;
      if((switched&&mode!=='free')||(mode==='ai'&&text!==previousText)||(mode==='saved'&&text!==previousText&&saved.startsWith('【计划')))mode='auto';
      previousText=text;
      const available=!!company;
      if(mode==='auto'&&(available||switched))raw.value='';
      if(!available)mode='free';
      else if(switched&&mode==='free'&&!raw.value)mode='auto';
      raw.hidden=available&&mode!=='free';controls.hidden=!available;status.textContent='';
      ai.disabled=!text||!catalog.length;ai.textContent='AI 识别';
      if(!available&&!text)return;
      if(!catalog.length||rebuild){
        const current=select.value;
        options();
        if(mode!=='auto')select.value=current;
      }
      if(mode!=='auto'&&catalog.length&&!switched)status.textContent=mode==='manual'?'手动选择':mode==='saved'?'已保存':mode==='ai'?'AI 识别':'手动填写';
      if(mode==='auto'){select.value='';emptyState(text?'正在匹配…':'请选择项目');status.textContent=text?'匹配中…':''}
      const query=async()=>{
        try{
          const data=await jpost('/api/desk/learn-match',{company,text,party,direction:dir,entry:entry.id||0,fillParty:learner.canFillParty(),preserve:!!entry.id&&text===entry.description});
          if(id!==revision||!form.isConnected)return;
          if(available){
            if(!data.codes.length)throw Error('缺少项目目录');
            const current=select.value;
            catalog=data.codes;options();ai.disabled=!text||ai.textContent==='识别中…';
            const item=data.items[0];
            if(mode==='manual'||mode==='ai')select.value=current;
            else show(text?item.code:null,text?(item.code?item.reason+' · 自动匹配':item.reason):'');
          }
          if(text)learner.apply(data,accById(+fields.account_id?.value||account.id)||account);
        }catch(e){
          if(id!==revision||!available||mode==='manual'||mode==='ai')return;
          status.textContent='匹配不可用，可手动填写';
          raw.hidden=false;controls.hidden=true;mode='free';ai.textContent='AI 识别';
        }
      };
      start=()=>{clearTimeout(timer);timer=null;return loading=query()};
      if(changed&&(catalog.length||!available))timer=setTimeout(start,200);else start();
    };
    form.rematch=()=>{latest='';refresh()};
    select.onchange=()=>{
      inherited=false;
      clearTimeout(timer);timer=null;loading=null;++revision;
      ai.disabled=!fields.description.value.trim();ai.textContent='AI 识别';
      if(!select.value){mode='auto';latest='';refresh();return}
      mode=select.value==='free'?'free':'manual';
      if(mode==='manual'&&both){
        const chosen=catalog.find(c=>c.id===+select.value).direction;
        if(direction!==chosen){
          direction=chosen;
          latest='';
          refresh();
        }
      }
      if(mode==='free')raw.value=saved&&!saved.startsWith('【计划')?saved:'';
      show(select.value,'手动选择');
      learner.dismissProject();
      if(mode==='free')raw.focus();
    };
    ai.onclick=async()=>{
      const text=fields.description.value.trim();
      if(!text||form.dataset.matching)return;
      const before=revision;
      ai.disabled=true;ai.textContent='识别中…';
      if(mode==='auto')await form.finishProject();
      if(before!==revision||!form.isConnected||controls.hidden)return;
      const id=++revision;
      ai.disabled=true;
      status.textContent='正在识别';
      try{
        const result=await jpost('/api/desk/subject-ai',{company:cid,text,direction});
        if(!form.isConnected||id!==revision)return;
        inherited=false;mode='ai';show(result.code,'AI 识别');learner.dismissProject();
      }catch(e){
        if(id===revision)status.textContent=e.message;
      }finally{
        if(id===revision){ai.disabled=false;ai.textContent='AI 识别'}
      }
    };
    for(const k of ['account_id','description','party','debit','credit']){
      fields[k]?.addEventListener(k==='account_id'?'change':'input',refresh);
    }
    refresh();
  }
};
