'use strict';

const Learning={
  methods:{check:'支票',remit:'汇款'},
  attach(form,entry,select){
    const f=form.elements,pay=f.pay_method,party=f.party;
    const note=document.createElement('div');
    note.className='learnNote';note.hidden=true;
    note.setAttribute('role','status');
    f.project.parentElement.append(note);
    const filled={},touched=new Set();
    const protect=name=>{touched.add(name);delete filled[name]};
    const canFillParty=()=>!touched.has('party')&&(!entry.id||f.description.value.trim()!==entry.description);
    party.addEventListener('input',()=>protect('party'));
    pay.addEventListener('change',()=>protect('pay_method'));
    f.print_tpl.addEventListener('change',()=>protect('pay_method'));
    const setMethod=v=>{
      pay.value=v;
      $('#entry-pay',form).classList.toggle('hasValue',!!v||!!f.print_tpl.value);
    };
    const clear=()=>{
      note.hidden=true;note.replaceChildren();
      if(filled.party && party.value===filled.party)party.value='';
      if(filled.pay_method && pay.value===filled.pay_method)setMethod('');
      delete filled.party;delete filled.pay_method;
    };
    const apply=(data,account)=>{
      const info=data.evidence, fields=data.fields||{}, chosen=[];
      const name=id=>data.codes.find(c=>c.id===id)?.name;
      const fresh=!entry.id||f.description.value.trim()!==entry.description;
      const add=(text,fn,title='')=>{
        const b=document.createElement('button');
        b.type='button';b.textContent=text;b.title=title||text;
        b.onclick=()=>{fn();b.remove();if(!note.querySelector('button')&&!chosen.length)note.hidden=true};
        note.append(b);return b;
      };
      if(fields.party && !party.value && !touched.has('party')){
        const x=fields.party;
        if(fresh&&x.auto){
          filled.party=party.value=x.value;chosen.push('对方单位');
        }else add('填入 '+x.value,()=>{party.value=x.value;party.dispatchEvent(new Event('input'))});
      }
      const pm=fields.pay_method;
      if(pm&&this.methods[pm.value]&&!touched.has('pay_method')&&!pay.value&&!f.print_tpl.value){
        if(fresh&&pm.auto){
          setMethod(pm.value);filled.pay_method=pm.value;chosen.push(this.methods[pm.value]);
        }else add('使用'+this.methods[pm.value],()=>{setMethod(pm.value);pay.dispatchEvent(new Event('change'))});
      }
      const project=fields.project;
      if(project&&!project.auto&&name(project.value)&&select.value!==String(project.value)&&!select.closest('[hidden]')){
        add('选用'+name(project.value),()=>{
          select.value=String(project.value);select.dispatchEvent(new Event('change'));
        }).className='learnProject';
      }
      const a=accById(+fields.account_id?.value);
      if(a&&a.id!==account.id&&a.company_id===account.company_id){
        const hint=document.createElement('span');hint.textContent='常用账户 '+a.name+' · '+a.currency;
        note.append(hint);
      }
      const tag=S.tags.find(t=>t.id===fields.tag_id?.value);
      if(tag&&!tmpTags.has(tag.id))add('添加标签 '+tag.name,()=>{
        $('#tagPicker [data-id="'+tag.id+'"]',form)?.click();
        $('#entry-notes',form).classList.add('hasValue');
      });
      if(chosen.length){
        const msg=document.createElement('span');msg.textContent='已填 '+chosen.join('、');note.prepend(msg);
        add('撤回',()=>{
          for(const k of Object.keys(filled))touched.add(k);
          clear();form.rematch();
        });
      }
      if(note.childNodes.length){
        const label=document.createElement('b');
        label.textContent=data.rule?'手工规则':info?.exact?'历史 '+info.count+' 笔':'相似摘要';
        label.title=data.rule||info?.text||'';
        note.prepend(label);note.hidden=false;
      }
    };
    const dismissProject=()=>{
      $('.learnProject',note)?.remove();
      if(note.children.length===1)note.hidden=true;
    };
    return {clear,apply,dismissProject,canFillParty,flags:()=>({party:!!filled.party,pay_method:!!filled.pay_method})};
  },
  async page(manual){
    const company=Reports.company;
    if(!company)return '<div class="panel">选择一家公司，查看该公司的学习记录。</div>'+manual;
    const data=await api('/api/desk/learning?company='+company);
    const old=this.state?.company===company?this.state:{};
    this.state={company,...data,query:old.query||'',tab:old.tab||'active'};
    return `<section class="panel learnPage">
      <div class="learnNav">
        <button data-learn-tab="active">历史学习</button>
        <button data-learn-tab="rules">手工规则</button>
        <button data-learn-tab="ignored">已忽略</button>
        <input class="inp" type="search" placeholder="搜索摘要、单位或项目" aria-label="搜索学习记录">
      </div>
      <div id="learnList"></div><div id="manualRules" hidden>${manual}</div>
    </section>`;
  },
  mount(){
    const area=$('.learnPage');
    if(!area)return;
    const s=this.state,input=$('input',area),list=$('#learnList',area);
    const render=()=>{
      const manual=s.tab==='rules';
      for(const b of $$('[data-learn-tab]',area))b.classList.toggle('active',b.dataset.learnTab===s.tab);
      $('#manualRules').hidden=!manual;
      list.hidden=input.hidden=manual;
      if(manual)return;
      const ignored=s.tab==='ignored';
      const rows=[];
      for(const [i,x] of s.items.entries()){
        if(x.ignored!==ignored)continue;
        const f=x.fields,co=s.codes.find(c=>c.id===f.project?.value);
        const account=accById(f.account_id?.value);
        const method=this.methods[f.pay_method?.value];
        if(![x.text,x.party,x.key,co?.name,method,account?.name].join(' ').toLowerCase().includes(s.query.trim().toLowerCase()))continue;
        const value=(field,label)=>{
          if(!field||!label)return '—';
          return `${esc(label)}<small>${field.fixed?'指定':field.auto?'自动填写':'建议'}${field.fixed?'':' · '+field.votes+'/'+field.total+' 笔'}</small>`;
        };
        const btn=(op,label)=>`<button type="button" class="btn sm" data-pref="${op}" data-i="${i}">${label}</button>`;
        rows.push([`<div class="learnText">${esc(x.text)}</div><small>${x.direction==='in'?'收入':'支出'} · ${x.count} 笔 · 最近 ${esc(x.last)}</small>`,
          value(f.party,x.party)+(x.ambiguous?'<small>需先指定对方</small>':''),value(f.project,co?.name),value(f.pay_method,method),
          esc(S.tags.find(t=>t.id===f.tag_id?.value)?.name||'—'),account?esc(account.name)+'<small>'+esc(account.currency)+' · 仅提示</small>':'—',
          ignored?btn('reset','恢复'):btn('correct','纠正')+((f.project?.fixed||f.pay_method?.fixed)?btn('reset','还原'):'')+btn('ignore','忽略')]);
      }
      list.innerHTML=`<p>${rows.length} 组 · ${ignored?'忽略后停止该组历史提示，手工规则仍生效。':'同类业务最近三次选择一致时自动填写。相似摘要仅提示，手工规则优先。'}</p>`+
        Reports.table('摘要|对方单位|资金计划项目|付款方式|建议标签|常用账户|操作',rows);
    };
    input.value=s.query;input.oninput=()=>{s.query=input.value;render()};
    for(const b of $$('[data-learn-tab]',area))b.onclick=()=>{s.tab=b.dataset.learnTab;render()};
    list.onclick=async ev=>{
      const b=ev.target.closest('[data-pref]');if(!b)return;
      const x=s.items[+b.dataset.i],op=b.dataset.pref;
      const save=async(values={})=>{
        await jpost('/api/desk/learning',{company:s.company,token:x.token,op,...values});
        if(area.isConnected&&s.company===Reports.company)await Reports.refresh();
      };
      if(op!=='correct'){
        if(op==='ignore'&&!confirm('停止这组业务的历史建议并清除指定值？原流水和手工规则会保留。'))return;
        b.disabled=true;
        try{await save()}catch(e){alert(e.message)}finally{b.disabled=false}
        return;
      }
      const codes=s.codes.filter(c=>c.direction===x.direction&&!c.hasChildren);
      const dlg=Desk.box('纠正学习结果',`<p>${esc(x.text)} · ${esc(x.party||'未填写单位')}</p>
        <form class="dform"><label ${codes.length?'':'hidden'}>资金计划项目<select class="inp" name="project"><option value="">按历史学习</option>
          ${codes.map(c=>`<option value="${c.id}">${esc([c.activity,c.parent,c.name].filter(Boolean).join(' / '))}</option>`).join('')}</select></label>
        <label>付款方式<select class="inp" name="pay_method"><option value="">按历史学习</option><option value="check">支票</option><option value="remit">汇款</option></select></label>
        <p>仅影响今后同类流水的填写，不修改旧账。手工规则优先。</p><button class="btn primary">保存纠正</button></form>`);
      const form=$('form',dlg);
      for(const k of ['project','pay_method'])if(x.fields[k]?.fixed)form.elements[k].value=x.fields[k].value;
      form.onsubmit=async e=>{
        e.preventDefault();const btn=$('button',form);btn.disabled=true;
        try{await save(Object.fromEntries(new FormData(form)));dlg.close()}catch(err){alert(err.message)}finally{btn.disabled=false}
      };
    };
    render();
  }
};
