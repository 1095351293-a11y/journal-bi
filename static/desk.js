'use strict';
const Desk = {
  views:{bank:'银行对账',plan:'月度资金计划',rules:'学习管理'},
  read(k,d){try{return JSON.parse(localStorage.getItem('desk.'+k))??d}catch{return d}},
  save(k,v){try{localStorage.setItem('desk.'+k,JSON.stringify(v))}catch{jfFlash('本机存储空间不足，请先保存草稿',true)}},
  btn(text,key,id='',primary=false){return `<button type="button" class="btn sm ${primary?'primary':''}" data-desk="${key}" data-key="${esc(id)}">${esc(text)}</button>`},
  box(title,html){
    const dlg=document.createElement('dialog');dlg.className='deskBox';
    dlg.innerHTML=`<header><b>${esc(title)}</b><button type="button" aria-label="关闭">×</button></header>${html}`;
    document.body.append(dlg);$('header button',dlg).onclick=()=>dlg.close();
    dlg.onclose=()=>dlg.remove();dlg.showModal();return dlg;
  },
  csv(name,rows){
    const txt=rows.map(r=>r.map(v=>'"'+(typeof v==='string'&&/^\s*[=+@-]/.test(v)?"'":'')+String(v??'').replaceAll('"','""')+'"').join(',')).join('\r\n');
    const a=document.createElement('a');a.href=URL.createObjectURL(new Blob(['\ufeff',txt],{type:'text/csv'}));
    a.download=name+'.csv';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);
  },
  tabs:new Map(),
  rememberCurrent(){
    const tab=this.tabs.get(this.active);
    if(tab){
      tab.top=window.scrollY;tab.scroll=$('#content .tbl-wrap')?.scrollTop||0;
      if(tab.v==='journal' && tab.acc===S.jr.accId)this.capture(tab);
    }
  },
  depart(v){
    this.rememberCurrent();
    if(S.view==='print')Ticket.snapshot();
    if(v!=='journal')jrSelected.clear();
  },
  capture(t){
    const {account,entries,loaded,...filter}=S.jr;
    Object.assign(t,{filter,fold:{...jrFold},group:jrGroupMonth,chosen:[...jrSelected],multi:jrSelectMode});
  },
  folded:new Set(),
  tabKey(v,co,acc){
    return [v,v==='plan'?'plan':acc?accById(acc)?.company_id||co:co,acc].join('.');
  },
  saveTabs(){
    if(!this.active||location.search.includes('agentWindow'))return;
    // 只保存当前窗口的导航状态，刷新时重新请求账务数据。
    try{
      const tabs=[...this.tabs.values()].map(({title,...tab})=>tab);
      sessionStorage.setItem('desk.tabs',JSON.stringify({
        tabs,active:this.active,folded:[...this.folded],months:Reports.pages,bankPick:Reports.bankPick
      }));
    }catch{}
  },
  restoreTabs(view){
    try{
      const state=JSON.parse(sessionStorage.getItem('desk.tabs'));
      if(!Array.isArray(state?.tabs))return;
      for(const t of state.tabs){
        if(!t||!Object.hasOwn(TITLES,t.v)||(t.co!=='all'&&!compById(t.co)))continue;
        const a=accById(t.acc);
        if(t.v==='journal'){
          if(!a||(t.co!=='all'&&a.company_id!==t.co)||t.filter?.accId!==t.acc)continue;
        }else if(t.acc!=null)continue;
        t.title=a?.name||TITLES[t.v];
        this.tabs.set(this.tabKey(t.v,t.co,t.acc),t);
      }
      this.folded=new Set(state.folded||[]);
      Reports.pages=state.months||{};
      Reports.bankPick=state.bankPick||{};
      const current=this.tabs.get(state.active);
      if(current?.v===view){
        this.applyTab(current);
        return current;
      }
      if(view==='journal'&&!current){
        // 原账户已删除时，避免把它的日期、搜索条件套到另一个账户上。
        const fallback=[...this.tabs.values()].find(t=>t.acc&&t.co===S.company)
          ||[...this.tabs.values()].find(t=>t.acc);
        if(fallback){this.applyTab(fallback);return fallback}
        this.renderTabs();
      }
    }catch{}
  },
  applyTab(t){
    S.company=t.co;paintCompanySelect();
    if(t.acc){
      S.jr={...t.filter,loaded:false,entries:[],account:null};
      jrFold={...t.fold};jrGroupMonth=t.group;jrSelectMode=t.multi;jrSelected=new Set(t.chosen);
    }
  },
  restoreScroll(t){
    if(!t||this.tabs.get(this.active)!==t)return;
    const wrap=$('#content .tbl-wrap');if(wrap)wrap.scrollTop=t.scroll||0;
    window.scrollTo(0,t.top||0);
  },
  groupOf(t){return t.v==='plan'?'plan':String((t.acc&&accById(t.acc)?.company_id)||t.co||'all')},
  renderTabs(focusGroup){
    this.saveTabs();
    const groups=new Map(),bar=$('#deskTabs');
    for(const [id,t] of this.tabs){
      const co=this.groupOf(t);
      if(!groups.has(co))groups.set(co,[]);
      groups.get(co).push([id,t]);
    }
    bar.innerHTML=[...groups].map(([co,tabs])=>{
      const name=co==='plan'?'跨公司':compById(+co)?.name||'全部公司',closed=this.folded.has(co);
      const active=tabs.find(([id])=>id===this.active);
      const title=name+(closed&&active?' · '+active[1].title:'');
      const label=name.replace(/(?:股份)?有限公司/,'')||name;
      const items=tabs.map(([id,t])=>`<div class="${id===this.active?'here':''}"><button data-tab="${id}" title="${esc(name)} · ${esc(t.title)}">${esc(t.title)}</button><button aria-label="关闭标签" data-close="${id}">×</button></div>`).join('');
      return `<section class="tabGroup${active?' current':''}"><button class="tabCompany" data-group="${co}" aria-expanded="${!closed}" aria-controls="tabs-${co}" title="${esc(title)}" aria-label="${esc(name)}，${tabs.length} 个标签"><span>${esc(label)}</span><small>${tabs.length}</small></button><section id="tabs-${co}" class="groupItems" ${closed?'hidden':''}>${items}</section></section>`;
    }).join('');
    const target=focusGroup?bar.querySelector('[data-group="'+focusGroup+'"]'):bar.querySelector('.current .groupItems:not([hidden]) .here, .current [aria-expanded="false"]');
    if(focusGroup)target?.focus({preventScroll:true});
    if(target){
      const r=target.getBoundingClientRect(),b=bar.getBoundingClientRect();
      if(r.left<b.left)bar.scrollLeft+=r.left-b.left-12;
      else if(r.right>b.right)bar.scrollLeft+=r.right-b.right+12;
    }
  },
  track(){
    this.syncCompany();
    if(!S.today)return;
    const v=S.view, acc=v==='journal'?S.jr.accId:null;
    if(v==='journal'&&(!acc||!S.jr.loaded||!$('#jrTable')))return;
    const k=this.tabKey(v,S.company,acc);
    const t=this.tabs.get(k)||{v,acc};
    t.co=S.company;
    if(this.active&&k!==this.active)this.folded.delete(this.groupOf(t));
    if(acc)this.capture(t);
    t.title=acc?(accById(acc)?.name||'日记账'):TITLES[v];
    this.tabs.set(k,t);this.active=k;
    this.renderTabs();
    Assist.scope();
  },
  async jump(id){
    const t=this.tabs.get(id);if(!t||id===this.active)return;
    if(S.view==='print'&&JBP.unsaved){
      Ticket.snapshot();
      if(!confirm('离开当前票面？已填写的字段可从恢复草稿中取回。'))return;
      JBP.unsaved=false;
    }
    await switchView(t.v,{prepare:()=>this.applyTab(t)});
    this.restoreScroll(t);
  },
  async journal(aid,{id,date,edit=false}={}){
    const a=accById(+aid);if(!a)throw Error('找不到该账户，可能已被删除');
    const day=/^\d{4}-\d{2}-\d{2}$/.test(date)?date:'';
    const j={accId:a.id,entries:[],loaded:false,q:'',status:'',tagId:'',
      from:day,to:day,preset:day?'custom':date===undefined?'all':'thisMonth'};
    if(day&&!id){
      const month=day.slice(0,7);
      j.from=month+'-01';j.to=monthEndStr(month);
    }
    await switchView('journal',{prepare:()=>{
      S.company=a.company_id;paintCompanySelect();
      S.jr=j;jrSelected.clear();jrSelectMode=false;jrPickOpen=false;
      jrFold={booked:false,pend:false};
    }});
    if(S.jr!==j||S.view!=='journal'||!id)return;
    const row=$('#jrTable tr[data-sec][data-id="'+Number(id)+'"]');
    if(!row){jfFlash('该笔流水已变更，请重新查询',true);return}
    row.scrollIntoView({block:'center',inline:'nearest'});
    row.classList.add('journal-target');
    if(edit)openEntryModal(+id);
  },
  companies(){
    const pins=this.read('pins',[]),dlg=this.box('切换公司',`<input class="inp" placeholder="搜索公司" autofocus><section></section>`);
    function show(){
      const q=$('input',dlg).value.trim();
      $('section',dlg).innerHTML=[{id:'all',name:'全部公司'},...S.companies].filter(c=>c.name.includes(q)).sort((a,b)=>pins.includes(b.id)-pins.includes(a.id)).map(c=>
        `<div class="dline"><button data-co="${c.id}">${esc(c.name)}</button><button title="置顶" data-pin="${c.id}">${pins.includes(c.id)?'★':'☆'}</button></div>`).join('');
    }
    show();$('input',dlg).oninput=show;
    dlg.onclick=e=>{
      const {pin,co}=e.target.dataset;
      if(pin){const i=pin==='all'?pin:+pin;pins.includes(i)?pins.splice(pins.indexOf(i),1):pins.push(i);Desk.save('pins',pins);show()}
      if(co){dlg.close();const el=$('#companySelect');el.value=co;el.dispatchEvent(new Event('change'))}
    };
  },
  syncCompany(){
    const field=$('#companySearch');
    if(!field||field===document.activeElement)return;
    field.title=field.value=compById(+S.company)?.name||(S.company==='all'?'全部公司':'');
  },
  searchCompany(){
    const field=$('#companySearch'),menu=$('#companyOptions'),sel=$('#companySelect');
    let active=0;
    const show=()=>{
      const pins=this.read('pins',[]),q=field.value.trim().toLowerCase();
      const choices=[{id:'all',name:'全部公司'},...S.companies].filter(c=>c.name.toLowerCase().includes(q)).sort((a,b)=>pins.includes(b.id)-pins.includes(a.id));
      menu.innerHTML=choices.map((c,i)=>`<div role="option" id="coOpt${i}" aria-selected="${i===active}"><button tabindex="-1" data-co="${c.id}">${esc(c.name)}</button><button tabindex="-1" title="置顶或取消" data-pin="${c.id}">${pins.includes(c.id)?'★':'☆'}</button></div>`).join('')||'<p>没有匹配的公司</p>';
      menu.hidden=false;field.setAttribute('aria-expanded','true');
      field.setAttribute('aria-activedescendant','coOpt'+active);
      menu.querySelector('[aria-selected=true]')?.scrollIntoView({block:'nearest'});
    };
    field.onfocus=()=>{field.value='';active=0;show()};
    field.oninput=()=>{active=0;show()};
    field.onblur=()=>{menu.hidden=true;field.setAttribute('aria-expanded','false');field.removeAttribute('aria-activedescendant');this.syncCompany()};
    menu.onmousedown=e=>e.preventDefault();
    menu.onclick=e=>{
      const {pin,co}=e.target.dataset;
      if(pin){
        const id=pin==='all'?pin:+pin,pins=this.read('pins',[]);
        this.save('pins',pins.includes(id)?pins.filter(x=>x!==id):[id,...pins]);active=0;show();
      }
      if(co){field.blur();sel.value=co;sel.dispatchEvent(new Event('change'));this.syncCompany()}
    };
    field.onkeydown=e=>{
      if(e.isComposing)return;
      if(e.key==='Escape')field.blur();
      if(e.key==='Enter'){e.preventDefault();menu.querySelector('[aria-selected=true] [data-co]')?.click()}
      if(['ArrowUp','ArrowDown'].includes(e.key)){
        e.preventDefault();const n=menu.querySelectorAll('[data-co]').length;
        if(n){active=(active+(e.key==='ArrowUp'?-1:1)+n)%n;show()}
      }
    };
    this.syncCompany();
  },
  init(){
    Object.assign(TITLES,this.views);
    window.addEventListener('pagehide',()=>{this.rememberCurrent();this.saveTabs()});
    const paths={dashboard:'M3 3h7v8H3zM14 3h7v5h-7zM3 15h7v6H3zM14 12h7v9h-7z',journal:'M5 3h15v18H5zM3 8h4M3 16h4M10 8h6M10 13h5',bank:'M2 8l10-6 10 6H2M5 11v7M12 11v7M19 11v7M2 21h20',print:'M6 8V3h12v5M6 17H3V8h18v9h-3M6 13h12v8H6z',plan:'M4 3v18h17M8 16l4-6 4 3 5-8',check:'M4 4h16v16H4zM7 12l4 4 6-8',cash:'M2 5h20v14H2zM9 12a3 3 0 1 0 6 0 3 3 0 1 0-6 0',files:'M2 5h7l3 3h10v12H2z',tasks:'M4 6h2m4 0h10M4 12h2m4 0h10M4 18h2m4 0h10',settings:'M4 7h7m4 0h5M4 17h3m4 0h9M11 4v6M7 14v6',history:'M3 12a9 9 0 1 1 4 7M3 5v7h6M12 7v6l4 2',tags:'M3 3h10l9 9-10 10-9-9zM8 8h1',rules:'M4 4h6v6H4zM14 14h6v6h-6zM7 10v7h7',deposits:'M4 6h16v15H4zM4 10h16M8 3v5M16 3v5',orgs:'M4 21V3h11v18M15 10h5v11H2M8 8h3M8 13h3'};
    for(const [k,name] of Object.entries(this.views)){
      $('#nav [data-view="'+(['bank','check','plan'].includes(k)?'tags':'settings')+'"]').insertAdjacentHTML('beforebegin',`<button class="nav-btn" data-action="nav" data-view="${k}">${name}</button>`)
    }
    for(const b of $$('#nav button')){
      const k=b.dataset.view;
      b.title=TITLES[k]||'待办提醒';
      b.innerHTML=`<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${paths[k]||'M4 17h16l-2-4V9a6 6 0 0 0-12 0v4zM10 21h4'}"/></svg><span>${b.title}</span>`;
    }
    $('.logo').innerHTML='<button type="button" title="展开或收起导航">☰</button><b>日记账 BI</b>';
    document.body.classList.toggle('compactSide',this.read('compact',false));
    $('.logo button').onclick=()=>this.save('compact',document.body.classList.toggle('compactSide'));
    this.searchCompany();
    $('#deskTabs').onclick=async e=>{
      const {tab,close,group}=e.target.closest('button')?.dataset||{};
      if(group){
        if(this.folded.has(group))this.folded.delete(group);else this.folded.add(group);
        this.renderTabs(group);return;
      }
      if(tab)return this.jump(tab);
      if(!close)return;
      if(close===this.active){
        const other=[...this.tabs.keys()].filter(k=>k!==close);
        const current=this.tabs.get(close);
        const siblings=other.filter(k=>this.groupOf(this.tabs.get(k))===this.groupOf(current));
        const next=siblings.find(k=>this.tabs.get(k).v===current.v)||siblings[0]||other[0];
        if(next)await this.jump(next);else if(S.view!=='dashboard')await switchView('dashboard');
        if(this.active===close)return;
      }
      this.tabs.delete(close);this.track();
    };
    document.addEventListener('click',async e=>{
      const b=e.target.closest('[data-desk]');if(!b)return;
      e.preventDefault();
      const [mod,fn]=b.dataset.desk.split('.');
      try{b.disabled=true;await ({l:Ledger,r:Reports,a:Assist,t:Ticket,b:Bank,p:Monthly})[mod][fn](b.dataset.key,b)}
      catch(err){if(err.name!=='AbortError')alert(err.message)}
      finally{b.disabled=false}
    });
    Ledger.init();Assist.init();Ticket.init();
  }
};
