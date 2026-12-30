'use strict';
const Assist={
  jobs:[],localSeq:0,
  context(){
    if(window.opener&&!window.opener.closed&&location.search.includes('agentWindow')) {
      try{return window.opener.deskScope()}catch{}
    }
    const c={view:TITLES[S.view]};
    if(S.view==='journal'){
      const j=S.jr;
      Object.assign(c,{account:j.accId,from:j.from,to:j.to,q:j.q,status:j.status,tag:j.tagId,ids:[...jrSelected]});
    }else if(S.view==='print'){
      c.account=JBP.draft?.account_id||JBP.accId;c.template=JBP.state?.tplName;c.ids=JBP.src?[JBP.src]:[];
    }else if(['plan','bank','check'].includes(S.view)){
      c.month=Reports.month;c.account=+$('#bankAid')?.value||null;
    }
    c.company=S.view==='plan'&&Monthly.company?.id||S.company;return c;
  },
  scope(){
    const x=this.context(),a=accById(+x.account);
    const info=[a?.name,x.template,x.month,[x.from,x.to].filter(Boolean).join(' 至 '),x.q,x.tag&&'标签 '+x.tag,x.status,x.ids?.length?'选中 '+x.ids.length+' 笔':''].filter(Boolean);
    $('#agentScope').innerHTML=`<div class="ag-context"><b>${esc(compById(x.company)?.name||'全部公司')}</b><span>${esc(x.view||'')}</span></div>
    ${info.length?`<div class="ag-range">${info.map(t=>`<span>${esc(t)}</span>`).join('')}</div>`:''}
    <div class="dbar">${x.ids?.length?Desk.btn('合计与查重','a.sum'):''}${Desk.btn('对账','a.bank') }${!location.search.includes('agentWindow')?Desk.btn('独立窗口','a.pop'):''}</div>`;
  },
  pop(){window.open('/?agentWindow=1#agent','jbAssistant','popup,width=720,height=860')},
  init(){
    window.deskScope=()=>this.context();
    window.deskAction=async(action,data)=>{
      window.focus();
      if(action==='entry')return this.openJournal(data,true);
      if(action==='journal')return this.openJournal(data);
      if(action==='tickets')return Ticket.start(data);
      if(action==='bank'){this.attachment=data;return this.bank()}
    };
    if(location.search.includes('agentWindow')){
      document.body.classList.add('soloAgent');
      setInterval(()=>this.scope(),1800);
    }
    document.addEventListener('change',e=>{if(e.target.id==='bankAid'){Reports.changeAccount();this.scope()}});
    document.addEventListener('input',debounce(e=>{if(e.target.closest('#entryForm'))this.hint()},240));
    if(Desk.views.tasks)for(const j of Desk.read('jobs',[]))this.jobs.push({...j,status:['执行中','暂停中'].includes(j.status)?'中断，需重新选择文件或范围':j.status});
  },
  async hint(){
    const f=$('#entryForm');if(!f||f.dataset.eid||f.learning)return;
    const d=Object.fromEntries(new FormData(f)),text=[d.description,d.party].join(' ');
    const dir=+d.debit?'in':'out';
    const aid=+d.account_id||S.jr.accId,cid=accById(aid)?.company_id;
    const {items}=await api('/api/desk/rules');if(!f.isConnected)return;
    $('#ruleHint',f)?.remove();
    const rule=items.find(x=>x.company_id===cid&&x.direction===dir&&text.includes(x.keyword));
    const prev=d.party&&[...S.jr.entries].reverse().find(x=>x.party===d.party&&x.pay_method&&!!x.debit===(dir==='in'));
    const r=rule||(prev&&{keyword:'历史流水 #'+prev.id,method:prev.pay_method,account_id:prev.account_id});
    if(!r)return;
    const tag=S.tags.find(t=>t.id===r.tag_id),method=({check:'支票',remit:'汇款'})[r.method];
    const a=accById(r.account_id);
    f.insertAdjacentHTML('afterbegin',`<div id="ruleHint" class="dbar">匹配「${esc(r.keyword)}」· ${esc([a?.name,tag?.name,method,r.code&&'计划行 '+r.code].filter(Boolean).join(' / '))}<button type="button" class="btn sm">应用建议</button></div>`);
    $('#ruleHint button',f).onclick=()=>{
      if(tag&&!tmpTags.has(tag.id))$('#tagPicker [data-id="'+tag.id+'"]')?.click();
      if(a&&$('#entAcc')&&a.company_id===cid){$('#entAcc').value=a.id;$('#entAcc').dispatchEvent(new Event('change'))}
      if(method){$('#entPayMethod').value=r.method;$('#entPayMethod').dispatchEvent(new Event('change'))}
      $('#ruleHint',f)?.remove();
    };
  },
  async sum(){
    const x=this.context();if(!x.ids?.length)throw Error('请先选中流水');
    const a=accById(+x.account),d=await api('/api/entries?account_id='+a.id);
    const rows=d.entries.filter(e=>x.ids.includes(e.id));
    if(rows.length!==x.ids.length)throw Error('选中记录已变化，请刷新');
    const amounts=k=>rows.reduce((n,e)=>n+Math.round(e[k]*100),0)/100;
    const dup=rows.filter(e=>d.entries.some(r=>r.id!==e.id&&r.date===e.date&&r.debit===e.debit&&r.credit===e.credit));
    this.message('合计与查重',`${rows.length} 笔 · ${a.currency}，收入 ${fmt(amounts('debit'))}，支出 ${fmt(amounts('credit'))}，净额 ${fmt(amounts('debit')-amounts('credit'))}。同账户同日同收支金额的候选 ${dup.length} 笔。${dup.map(e=>'#'+e.id).join(' ')}`,
      [{name:'选中流水',at:new Date().toLocaleString(),args:x,rates:S.rates,result:{total:rows.length,entries:rows.map(e=>({entry_id:e.id,account_id:a.id,currency:a.currency,date:e.date,description:e.description,party:e.party,debit_in:e.debit,credit_out:e.credit,pending:!!e.pending}))}}]);
  },
  message(q,content,evidence=[]){
    S.agent.msgs.push({role:'user',content:q,ts:Date.now()},{role:'assistant',content,evidence,steps:[],ts:Date.now()});
    agentSaveMsgs();agentOpen();
  },
  async local(msg,atts){
    if(!atts.length&&this.context().ids?.length&&/^(合计与查重|请核对选中的流水并合计收支|合计选中流水)$/.test(msg)){
      $('#agentInput').value='';try{await this.sum()}catch(e){alert(e.message)}return true;
    }
    const reconcile=/^(?:请)?(?:帮我)?(?:用这个文件|用这个表|自动|开始|进行)?(?:银行)?(?:对[账帐]|對[賬帳]|核对银行流水)(?:一下|吧)?[。！!]*$/.test(msg);
    if(atts.length===1&&reconcile&&/\.(xlsx?|csv|tsv|xml|html?|pdf)$/i.test(atts[0].name||'')){
      this.attachment=atts[0].fid;S.agent.atts=[];agentPaintAtts();this.bank();$('#agentInput').value='';
      jfFlash('已接收助手附件，正在自动对账');return true;
    }
    return false;
  },
  bank(){
    if(this.parent())return this.parent().deskAction('bank',this.attachment);
    const x=this.context();agentClose();if(x.from)Reports.pages['bank.'+S.company]=x.from.slice(0,7);
    switchView('bank');
  },
  diff(){
    const {aid,month,result:r}=Reports.recon;
    const gaps=r.groups.filter(g=>!['已匹配','人工匹配'].includes(g.kind));
    const format=xs=>xs.map(x=>x.date+' #'+x.id+' '+fmt(x.value/100)).join('、');
    agentAsk(`请分析 ${month} 账户 #${aid} 的对账差异，银行净发生 ${fmt(r.banknet/100)}，已入账净发生 ${fmt(r.booknet/100)}，共 ${gaps.length} 组，未解析 ${r.errors.length} 行。以下为前 60 组。只给核对建议，先不写入。\n`+gaps.slice(0,60).map(g=>g.kind+' 银行 '+format(g.bank)+' 账本 '+format(g.book)).join('\n'));
  },
  cards(m,i){
    return (m.evidence||[]).map((x,j)=>{
      const r=x.result||{},rows=Array.isArray(r.entries)?r.entries:[],key=i+'.'+j,b=Desk.btn;
      const totals=new Map();
      for(const y of rows){
        const cur=y.currency||'未标币种',v=totals.get(cur)||[0,0];
        v[0]+=Math.round(y.debit_in*100);v[1]+=Math.round(y.credit_out*100);totals.set(cur,v);
      }
      const subtotal=[...totals].map(([cur,[inc,out]])=>esc(cur)+' 收入 '+fmt(inc/100)+' · 支出 '+fmt(out/100)+' · 净额 '+fmt((inc-out)/100)).join('<br>');
      const labels={account_balance:'余额',company_summary:'公司汇总',query_entries:'流水查询',aggregate_entries:'分类统计',compare_periods:'期间对比',data_overview:'账本概况'};
      const detail=Object.fromEntries(Object.entries(r).filter(([k])=>k!=='entries'||!Array.isArray(r.entries)));
      return `<details class="evidence" ${m.evidence.length===1?'open':''}><summary>${esc(labels[x.name]||x.name)} · 数据依据 ${rows.length?' · '+rows.length+' / '+r.total+' 笔':''}</summary>
      <p>${esc(x.at)} · 净额＝收入－支出。实际余额剔除未兑现，合计以查询范围为准。</p>
      ${subtotal?'<p>卡片所列流水小计（含所列未兑现）<br>'+subtotal+'</p>':''}
      ${r.date_filter_ignored?'<b class="red">原日期无结果，已扩展日期范围</b>':''}
      ${rows.length?Reports.table('选|流水|金额|操作',rows.map(y=>[`<input type="checkbox" data-pick="${y.entry_id}">`,
      esc(y.date)+' '+esc(y.party||y.description)+' '+(y.pending?'未兑现':'已入账'),esc(y.currency)+' '+fmt(y.debit_in-y.credit_out),
      b('查看','r.peek',y.entry_id)+b('编辑','a.edit',key+'.'+y.entry_id)]))+
      b('导出','a.export',key)+b('制票','a.tickets',key):''}
      <details><summary>筛选、汇率与计算结果</summary><pre>${esc(JSON.stringify({条件:x.args,参考汇率:x.rates,结果:detail},null,2))}</pre></details></details>`;
    }).join('');
  },
  picked(k,b){
    const [i,j]=k.split('.'),ids=$$('[data-pick]:checked',b.closest('.evidence')).map(e=>+e.dataset.pick);
    return S.agent.msgs[i].evidence[j].result.entries.filter(y=>!ids.length||ids.includes(y.entry_id));
  },
  async full(row){
    const aid=row.account_id||row.link?.split(':')[2],r=await api('/api/entries?account_id='+aid);
    const e=r.entries.find(x=>x.id===row.entry_id);if(!e)throw Error('该笔已变更，请重新查询');return e;
  },
  parent(){return location.search.includes('agentWindow')&&window.opener&&!window.opener.closed?window.opener:null},
  openJournal({account_id,id,date},edit=false){
    const parent=this.parent();
    if(parent)return parent.deskAction(edit?'entry':'journal',{account_id,id,date});
    if(document.body.classList.contains('soloAgent')){
      document.body.classList.remove('soloAgent');
      history.replaceState(null,'',location.pathname);
    }
    if(document.body.classList.contains('agent-open')&&(edit||agentIsNarrow()||agentSizeMode==='full'))agentClose();
    return Desk.journal(account_id,{id,date,edit});
  },
  async edit(k){
    const [i,j,id]=k.split('.'),row=S.agent.msgs[i].evidence[j].result.entries.find(x=>x.entry_id==id),e=await this.full(row);
    return this.openJournal(e,true);
  },
  async tickets(k,b){const rows=this.picked(k,b);if(!rows.length||!$('[data-pick]:checked',b.closest('.evidence')))throw Error('请先勾选制票流水');const entries=await Promise.all(rows.map(r=>this.full(r)));if(this.parent())return this.parent().deskAction('tickets',entries);agentClose();return Ticket.start(entries)},
  export(k,b){Desk.csv('助手流水',[['编号','日期','公司','账户','币种','摘要','对方单位','收入','支出','状态'],...this.picked(k,b).map(x=>[x.entry_id,x.date,x.company,x.account||x.account_id,x.currency,x.description,x.party,x.debit_in,x.credit_out,x.pending?'待兑付':'已入账'])])},
  begin(msg,ctrl,atts){
    const j={id:Date.now(),title:'助手 · '+(msg||'附件').slice(0,18),ctrl,status:'执行中',stepName:'正在连接',progress:2,view:'assistant',sid:agentSid(),msg,atts};
    this.current=j;this.jobs.unshift(j);this.sync();return j;
  },
  event(j,e){
    if(e.job)j.key=e.job;
    if(e.t==='tool'||e.t==='phase'){
      j.stepName=e.label||e.name;j.progress=Math.min(j.progress+5,95);this.sync();
    }
  },
  stop(){
    const j=this.current;
    if(j?.key)jpost('/api/agent/task/'+j.key+'/cancel',{}).catch(()=>{});
  },
  end(j,m){
    if(!Desk.views.tasks)this.jobs=this.jobs.filter(x=>x!==j);
    this.current=null;j.status=j.ctrl.signal.aborted?'已取消':m.error?'失败':'已完成';
    j.progress=100;j.stepName=m.error?m.content.slice(0,100):'查看会话和操作记录核实结果';this.sync();
  },
  sync(){
    if(!Desk.views.tasks)return;
    Desk.save('jobs',this.jobs.slice(0,30).map(({id,title,status,progress,stepName,view,company,month,account,sid})=>({id,title,status,progress,stepName,view,company,month,account,sid})));
    if(S.view==='tasks'&&Reports.area)Reports.area.innerHTML=this.tasks();
    if($('#jobList'))$('#jobList').innerHTML=this.tasks();
  },
  async run(title,fn){
    const j={id:Date.now(),title,fn,status:'执行中',ctrl:new AbortController(),progress:0,company:S.company,month:Reports.month};
    j.step=async(n,s)=>{j.progress=n;j.stepName=s;this.sync();while(j.status==='暂停中')await new Promise(r=>setTimeout(r,200));j.ctrl.signal.throwIfAborted()};
    this.jobs.unshift(j);this.sync();
    try{j.view=await fn(j);j.status='已完成';j.progress=100;jfFlash(title+' 已完成')}
    catch(e){j.status=j.ctrl.signal.aborted?'已取消':'失败';if(j.status==='失败'){j.stepName=e.message;alert(e.message)}}
    this.sync();
  },
  jobsBox(){Desk.box('任务中心','<div id="jobList">'+this.tasks()+'</div>')},
  tasks(){
    const b=Desk.btn;
    return `<div class="panel"><p>对账与制表可离开页面执行，暂停将在下一步生效。刷新后保留历史，文件不会保存。</p>
      ${this.jobs.map(j=>`<div class="job"><b>${esc(j.title)} · ${esc(j.status)}</b><progress value="${j.progress}" max="100"></progress>
        <div>${esc(j.stepName)}</div>${['执行中','暂停中'].includes(j.status)?b(j.status==='执行中'?'暂停':'继续','a.pause',j.id)+b('取消','a.cancel',j.id):j.status==='已完成'?b('查看','a.result',j.id):j.fn||j.msg?b('重试','a.retry',j.id):''}</div>`).join('')||'暂无任务'}</div>`;
  },
  job(id){return this.jobs.find(j=>j.id==id)},
  async pause(id){const j=this.job(id);
    if(j.view==='assistant'){
      if(!j.key)throw Error('正在连接，请稍后重试');
      await jpost('/api/agent/task/'+j.key+'/'+(j.status==='暂停中'?'resume':'pause'),{});
    }
    j.status=j.status==='暂停中'?'执行中':'暂停中';this.sync()},
  cancel(id){const j=this.job(id);if(j.view==='assistant')this.stop();j.status='已取消';j.ctrl.abort();this.sync()},
  retry(id,b){const j=this.job(id);
    if(j.view==='assistant'){
      b.closest('dialog')?.close();
      if(j.sid!==agentSid())agentSwitchChat(j.sid);
      S.agent.atts=j.atts||[];agentPaintAtts();agentAsk(j.msg);jfFlash('请先核实已执行的操作，再发送重试');return;
    }
    return this.run(j.title,j.fn)},
  result(id,b){b.closest('dialog')?.close();const j=this.job(id);if(j.view==='assistant'){if(j.sid!==agentSid())agentSwitchChat(j.sid);agentOpen();return}if(j.company){S.company=j.company;paintCompanySelect();Reports.pages[j.view+'.'+S.company]=j.month}
    if(j.view==='bank'){
      (Reports.bankPick??={})[S.company]=j.account;
      if(!Reports.matches?.has(j.account+'.'+j.month))jfFlash('刷新后请重新选择原文件对账');
    }
    switchView(j.view)}
};
