'use strict';
const Bank={
  files:new Map(),seq:0,
  page(){
    const accounts=S.accounts.filter(a=>a.kind!=='cash'&&(!Reports.company||a.company_id===Reports.company));
    if(!accounts.length)return '<div class="panel">当前公司没有银行账户，请先选择银行账户所属公司。</div>';
    const aid=Reports.bankPick?.[S.company]||S.jr.accId;
    return `<section class="panel bankTop">
      <div class="dbar"><label class="btn primary filePick">上传银行流水<input id="bankFile" type="file" accept=".pdf,application/pdf,.xlsx,.xls,.csv,.tsv,.xml,.html,.htm"></label>
      <span id="bankName">选择文件后自动对账</span>
      <select class="inp" aria-label="对账账户" id="bankAid">${accOptionsByCo(accounts,aid)}</select>
      <select class="inp" aria-label="收支方向" id="bankSign"><option value="auto">自动识别收支</option><option value="signed">正收负支</option><option value="out">全部支出</option><option value="in">全部收入</option></select>
      ${Desk.btn('重新对账','b.retry')}</div>
      <p>支持网银 Excel、CSV、网页表格和文本 PDF。中银 HISXLS、兴业银行、广发银行交易明细可直接上传，账号隐去时请先选好对账账户。扫描件请先做文字识别。按账户和月份在本机保存已查看月份的明细，不另存原文件。</p>
      <div id="bankStatus" role="status"></div></section><section id="bankResult"></section>`;
  },
  mount(){
    if(!$('#bankAid'))return;
    const input=$('#bankFile');
    input.onchange=()=>{const file=input.files[0];if(file){input.value='';this.load({file,name:file.name},true)}};
    $('#bankSign').onchange=()=>this.retry();
    if(Assist.attachment){
      const fid=Assist.attachment;Assist.attachment=null;
      this.load({fid,name:'助手上传的银行流水'},true);
    }else this.select();
  },
  select(){
    const aid=+$('#bankAid').value;
    (Reports.bankPick??={})[S.company]=aid;
    Desk.saveTabs();
    return this.load();
  },
  retry(){
    const source=this.files.get(+$('#bankAid').value);
    return this.load(source&&(source.months?.includes(Reports.month)||source.attemptedMonth===Reports.month)&&(source.file||source.fid)?source:null);
  },
  async uploadName(file){
    // 部分网银下载的是旧式工作簿。只调整本次上传名称，保留本地文件和界面原名。
    if(!/\.xlsx?$/i.test(file.name))return file.name;
    const bytes=new Uint8Array(await file.slice(0,8).arrayBuffer());
    const starts=prefix=>prefix.every((v,i)=>bytes[i]===v);
    if(starts([0xd0,0xcf,0x11,0xe0,0xa1,0xb1,0x1a,0xe1]))return file.name.replace(/\.xlsx?$/i,'.xls');
    if(starts([0x50,0x4b,0x03,0x04]))return file.name.replace(/\.xlsx?$/i,'.xlsx');
    return file.name;
  },
  async load(source,detect=false){
    const result=$('#bankResult'),status=$('#bankStatus'),seq=++this.seq;
    const aid=+$('#bankAid').value,month=Reports.month,sign=$('#bankSign').value;
    const current=()=>result.isConnected&&this.seq===seq;
    Reports.recon=null;
    result.replaceChildren();status.className='muted';
    $('#bankName').textContent=source?.name||'选择文件后自动对账';
    $('#bankSign').disabled=false;
    status.textContent=source?'正在读取流水并核对账本…':'正在读取本月对账记录…';
    try{
      let r;
      if(!source){
        r=await api('/api/desk/bank-saved?account='+aid+'&month='+month+'&company='+Reports.company);
        if(!current())return;
        const last=this.files.get(aid);
        if(!r.groups){
          if(last?.months?.includes(month)&&(last.file||last.fid)){
            $('#bankSign').value=last.sign;
            return this.load({...last,edits:null,confirmed:null});
          }
          $('#bankSign').value='auto';
          status.textContent='本月还没有银行流水';
          result.innerHTML=this.grid(r.rows.map(x=>({kind:'待对账',bank:[],book:[x]})),false);
          Assist.scope();return;
        }
        source=last?.month===month&&last?.version===r.version?last:{};
        $('#bankName').textContent=source.name||'本机已保存的银行流水';
        $('#bankSign').value=r.sign;
        $('#bankSign').disabled=!source.file&&!source.fid;
      }else{
        const form=new FormData();
        if(source.file){
          const uploadName=await this.uploadName(source.file);
          if(!current())return;
          form.append('file',source.file,uploadName);
        }else form.append('fid',source.fid);
        for(const [k,v] of Object.entries({account:aid,company:Reports.company,month,sign,detect:detect?1:0,persist:1}))form.append(k,v);
        const upload=()=>api('/api/desk/bank',{method:'POST',body:form});
        r=await upload();
        if(!current())return;
        if(r.replaceVersion){
          const a=accById(r.account);
          if(!confirm(a.name+' · '+r.month+' 已保存另一份流水。替换后只保留仍对应相同明细的人工核对记录，不改变日记账。确认替换？'))return this.load();
          form.set('replace',r.replaceVersion);
          r=await upload();
          if(r.replaceVersion)throw Error('其他窗口已更新对账记录，请刷新');
        }
      }
      if(!current())return;
      const id=r.account;
      if(source.version!==r.version){source.confirmed=new Set();source.edits=new Map()}
      Object.assign(source,{sign:r.sign,months:r.months,month:r.month,version:r.version});
      this.files.set(id,source);
      (Reports.bankPick??={})[S.company]=id;
      $('#bankAid').value=id;
      Reports.month=Reports.pages['bank.'+S.company]=r.month;$('#deskMonth').value=r.month;
      Desk.saveTabs();
      Reports.recon={aid:id,month:r.month,result:r};
      status.textContent=(id!==aid||month!==r.month?'已自动切换到账单对应范围 · ':'')+
        compById(accById(id).company_id).name+' · '+accById(id).name+' · '+r.month+' · 流水已保存于本机 '+r.savedAt+
        (r.months.length>1?' · 文件月份 '+r.months.join(' / '):'');
      const openAmounts=new Set(r.groups.filter(g=>!g.review&&g.kind!=='已匹配').flatMap(g=>g.book.map(x=>x.value)));
      this.drafts=r.groups.filter(g=>g.kind==='仅银行'&&(!g.splits||!openAmounts.has(g.bank[0].value))).map(g=>g.bank[0]).filter(x=>!source.confirmed.has(x.id));
      result.innerHTML=this.summary(r)+this.grid(r.groups,true)+this.cards();
      $('#matchFilter').onchange=e=>$$('.bankRow[data-kind]',result).forEach(row=>{
        const v=e.target.value;
        row.hidden=v==='pending'?row.dataset.pending!=='true':!!v&&v!==row.dataset.kind;
      });
      if(this.drafts.length){
        source.edits??=new Map();
        for(const card of $$('.bankDraft',result)){
          const draft=source.edits.get(card.id);
          if(draft)for(const field of $$('[name]',card))field.value=draft[field.name];
        }
        $('#bankCards').oninput=e=>{
          const card=e.target.closest('article');
          if(card)source.edits.set(card.id,Object.fromEntries($$('[name]',card).map(el=>[el.name,el.value])));
          this.count();
        };
      }
      Assist.scope();
    }catch(e){
      if(!current())return;
      status.className='red';status.textContent=e.message;
      if(source&&detect){source.sign=sign;source.attemptedMonth=month;this.files.set(aid,source)}
    }
  },
  groupLabel(g){
    return g.kind==='已匹配'?'已对账':g.splits&&g.kind==='仅银行'?'银行待配对':g.splits&&g.kind==='仅账本'?'账本待配对':g.kind;
  },
  summary(r){
    const records=r.groups.flatMap(g=>g.bank),pdf=records.some(x=>x.source),num=Reports.num,b=Desk.btn;
    const statement=records.find(x=>x.template==='boc'||x.template==='cib'||x.template==='cgb');
    const cib=statement?.template==='cib';
    const bankName={boc:'中银网银',cib:'兴业银行',cgb:'广发银行'}[statement?.template];
    const sumSide=direction=>{
      const amounts=records.map(x=>cib?x[direction>0?'sourceIn':'sourceOut']:Math.max(x.value*direction,0)).filter(Boolean);
      return amounts.length+' 笔，'+num(amounts.reduce((sum,x)=>sum+x,0));
    };
    const total=k=>num(records.reduce((n,x)=>n+x[k],0));
    const done=r.groups.filter(g=>g.kind==='已匹配'||g.kind==='人工匹配').length;
    const other=r.groups.length-done-r.pending;
    return `<div class="panel bankHead"><div class="dline"><h3>核对结果 · ${esc(accById(r.account).currency)}</h3><div class="reviewCounts"><b>已对账 ${done} 组</b><span>待核 ${r.pending} 组</span>${other?`<span>已核未配对 ${other} 组</span>`:''}</div>
      <div class="dbar"><select class="inp" id="matchFilter" aria-label="匹配结果"><option value="">全部 ${r.groups.length} 组</option><option value="pending">所有待核 · ${r.pending}</option>${Object.entries(r.counts).map(([k,v])=>`<option value="${k}">${k==='已匹配'?'已对账（自动）':[...new Set(r.groups.filter(g=>g.kind===k).map(g=>this.groupLabel(g)))].join(' / ')} · ${v}</option>`).join('')}</select>
      ${this.drafts.length?b('核对补录卡片 · '+this.drafts.length,'b.focus','',true):''}${b('导出调节表','r.bankCSV') }${b('助手分析差异','a.diff')}</div></div>
      <div class="kpis">${[['账本期初',r.opening],['账本净发生',r.booknet],['银行净发生',r.banknet],['净差额',r.banknet-r.booknet],['账本期末',r.closing]].map(([k,v])=>`<span>${k}<b>${num(v)}</b></span>`).join('')}</div>
      ${r.invalidated?'<p class="red">原明细已变化，'+r.invalidated+' 组人工确认已失效，请按当前明细核对。</p>':''}
      ${r.errors.length?`<details class="red" open><summary>${r.errors.length} 行未解析，结果不完整</summary>${r.errors.map(esc).join('<br>')}</details>`:''}
      <p>${pdf?`PDF 本月 ${records.length} 笔 · 原单收入 ${total('sourceIn')} · 原单支出 ${total('sourceOut')} · 冲账按原列负数计入。`:''} 共跳过其他月份 ${r.skipped} 笔。同额、跨日、冲账及多笔小明细合并的交易请人工核实。</p>
      ${statement?`<p><b>${bankName} · 本月 ${records.length} 笔</b>　收入 ${sumSide(1)}　支出 ${sumSide(-1)}　${statement.accountVerified?'本方账号已核对。':'<strong class="red">未核实本方账号，请确认所选账户。</strong>'}${(cib||statement.template==='cgb')&&records.some(x=>x.sourceIn<0||x.sourceOut<0)?' 冲账按原列负数计入。':''}</p>`:''}
      <div class="bankFoot"><details><summary>网银期末余额调节</summary><div class="dbar"><input id="statementEnd" value="${r.end==null?'':r.end/100}" type="number" step="0.01" class="inp" placeholder="网银期末余额">${b('调节并记录余额','r.adjust')}<b id="adjusted">${r.adjusted==null?'':'调节后 '+fmt(r.adjusted/100)+' · 剩余差额 '+fmt((r.adjusted-r.closing)/100)}</b></div></details>${b('清除本月对账记录','b.forget')}</div></div>`;
  },
  grid(groups,paired){
    const count=k=>groups.reduce((n,g)=>n+g[k].length,0);
    const title=(side,name,icon)=>`<div class="${side}Side"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="${icon}"/></svg>${name}<span>${count(side)} 笔</span></div>`;
    const cell=(xs,book,g)=>xs.map(x=>`<div class="bankItem"><span>${esc(x.date.slice(5))}<small>${book?Desk.btn('#'+x.id,'r.peek',x.id):esc(x.source||'第 '+x.id+' 行')}</small></span>
      <span>${esc(x.description||'无摘要')}<small>${esc(x.party)}</small></span>
      <strong class="${x.value<0?'red':'green'}">${Reports.num(x.value)}${g.review?.repeated?.[book?'book':'bank']?.includes(x.id)?'<small>已标记重复</small>':''}</strong></div>`).join('')||`<span class="muted">${!paired?'等待上传流水':book?'暂无对应账目':'暂无对应流水'}</span>`;
    const day=g=>(g.book[0]||g.bank[0]).date;
    const b=Desk.btn;
    return `<div class="pairScroll"><div class="pairTable"><div class="bankRow pairTitles">
      ${title('book','我的日记账','M5 3h14v18H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2ZM3 19a2 2 0 0 1 2-2h14M8 8h7M8 12h4')}
      <b>核对状态</b>
      ${title('bank','银行流水','M2 9l10-6 10 6H2ZM5 12v5m5-5v5m4-5v5m5-5v5M2 21h20')}</div>
    ${groups.map((g,i)=>({g,i})).sort((a,b)=>day(a.g).localeCompare(day(b.g))).map(({g,i})=>{
      const diff=g.bank.reduce((n,x)=>n+x.value,0)-g.book.reduce((n,x)=>n+x.value,0);
      const matched=['已匹配','人工匹配'].includes(g.kind);
      const pending=paired&&!matched&&!g.review;
      return `<div class="bankRow" data-kind="${g.kind}" data-pending="${pending}">
        <section class="bookSide">${cell(g.book,true,g)}</section>
        <aside><span class="bankBadge ${matched?'done':g.review?'checked':pending?'todo':''}">${this.groupLabel(g)}</span>
        ${paired&&diff?`<small>差额 ${Reports.num(diff)}</small>`:''}
        ${g.review?`<small>${esc(g.review.at)}${g.review.note?'<br>'+esc(g.review.note):''}</small>${b('撤销确认','b.undoReview',i)}`:''}
        ${g.splits?.map(mark=>`<small>非重复 · 已拆分</small>${b('撤销拆分','b.undoSplit',mark.id)}`).join('')||''}
        ${pending?(g.kind==='疑似重复'?b('确认重复','b.duplicate',i)+b('不是重复，拆分','b.separate',i):b('人工核对','b.review',i)):''}
        ${g.kind==='仅账本'?b(g.book[0].value<0?'确认已付':'确认已收','b.confirmPayment',i):''}
        ${g.kind==='仅银行'&&this.drafts.includes(g.bank[0])?b('查看补录','b.focus',g.bank[0].id):''}</aside>
        <section class="bankSide">${cell(g.bank,false,g)}</section></div>`;
    }).join('')||'<p class="bankEmpty">本月没有可显示的流水</p>'}</div></div>`;
  },
  async decide(state,action){
    if(!state||state!==Reports.recon)throw Error('对账页面已更新，请重新选择');
    const {aid,month,result:r}=state;
    await jpost('/api/desk/bank-review',{account:aid,month,company:Reports.company,version:r.version,stamp:r.stamp,...action});
    if(action.op==='forget')this.files.delete(aid);
    if(state!==Reports.recon||!$('#bankResult'))return;
    const top=$('.pairScroll')?.scrollTop,filter=$('#matchFilter')?.value;
    await this.load();
    const picker=$('#matchFilter');
    if(picker&&Array.from(picker.options).some(x=>x.value===filter)){
      picker.value=filter;picker.onchange({target:picker});
    }
    if($('.pairScroll'))$('.pairScroll').scrollTop=top||0;
  },
  async forget(){
    const state=Reports.recon;
    if(confirm('清除 '+accById(state.aid).name+' '+state.month+' 的本机对账明细和人工核对记录？日记账、已补录的流水和手工登记的期末余额会保留。')){
      await this.decide(state,{op:'forget'});
    }
  },
  async undoReview(i){
    const state=Reports.recon,g=state.result.groups[i];
    if(confirm('撤销这组人工确认并恢复系统匹配？不会修改日记账。'))await this.decide(state,{op:'undo',id:g.review.id});
  },
  async separate(i){
    const state=Reports.recon,g=state.result.groups[i];
    if(!confirm('这组流水不是重复，要逐笔分开核对吗？不会自动决定哪笔与哪笔相配，也不会更改账本或银行金额。'))return;
    await this.decide(state,{op:'separate',bank:g.bank.map(x=>x.id),book:g.book.map(x=>x.id)});
  },
  async undoSplit(id){
    const state=Reports.recon;
    if(confirm('撤销“不是重复”的判定，恢复系统分组？已独立确认的配对不会被撤销，账本金额不变。'))await this.decide(state,{op:'undo',id});
  },
  duplicate(i){
    const state=Reports.recon,g=state.result.groups[i];
    const side=(k,name)=>`<div class="${k}Side"><h4>${name}</h4>
      ${g[k].map(x=>`<label><input type="checkbox" data-side="${k}" value="${x.id}" ${g[k].length<2?'disabled':''}>
      <span>${esc(x.date)} · ${esc(k==='book'?'#'+x.id:x.source||'第 '+x.id+' 行')}<br>${esc(x.description)} <small>${esc(x.party)}</small></span><b>${Reports.num(x.value)}</b></label>`).join('')||'<p>无</p>'}</div>`;
    const dlg=Desk.box('确认重复',`<form class="bankReview"><p>只勾选多出来的重复行；每一侧至少留一条未勾选的原记录。仅作标记，不删除流水，不扣减发生额或差额。</p><section>${side('book','我的日记账')}${side('bank','银行流水')}</section><input class="inp" name="note" maxlength="200" aria-label="判定说明" placeholder="判定说明（选填）"><footer><button class="btn primary" type="submit" disabled>保存重复判定</button></footer></form>`);
    const form=$('form',dlg),button=$('button[type=submit]',form);
    const ids=k=>$$('input[data-side="'+k+'"]:checked',form).map(el=>+el.value);
    form.onchange=()=>{const a=ids('book'),b=ids('bank');button.disabled=!(a.length||b.length)||(a.length>0&&a.length===g.book.length)||(b.length>0&&b.length===g.bank.length)};
    form.onsubmit=async e=>{
      e.preventDefault();if(form.dataset.busy||button.disabled)return;
      form.dataset.busy='1';
      try{
        await this.decide(state,{op:'duplicate',bank:g.bank.map(x=>x.id),book:g.book.map(x=>x.id),repeated:{bank:ids('bank'),book:ids('book')},note:form.elements.note.value});
        dlg.close();
      }catch(err){alert(err.message)}finally{delete form.dataset.busy}
    };
  },
  confirmPayment(i){this.review(i,null,true)},
  review(i,button,payment=false){
    const state=Reports.recon,r=state.result,g=r.groups[i];
    const pending=r.groups.filter(x=>!x.review&&!['已匹配','疑似重复'].includes(x.kind));
    const label=payment?(g.book[0].value<0?'确认已付':'确认已收'):'人工核对';
    const side=(k,name)=>`<div class="${k}Side"><h4>${name}</h4>
      ${[g,...(payment?[]:pending.filter(x=>x!==g))].flatMap(x=>x[k]).map(x=>
        `<label><input type="checkbox" data-side="${k}" value="${x.id}" data-value="${x.value}" ${g[k].includes(x)?'checked':''} ${payment?'disabled':''}>
        <span>${esc(x.date)} · ${esc(k==='book'?'#'+x.id:x.source||'第 '+x.id+' 行')}<br>${esc(x.description)} <small>${esc(x.party)}</small></span><b>${Reports.num(x.value)}</b></label>`).join('')||'<p>没有其他待核明细</p>'}</div>`;
    const dlg=Desk.box(label,`<form class="bankReview">
      <p>${esc(accById(state.aid).name)} · ${state.month} · ${esc(accById(state.aid).currency)}</p>
      <p>${payment?'仅记录你已核实这笔收付。银行侧仍然缺少对应流水，差额会保留，不会更改入账或兑现状态。':'勾选两侧对应明细，可多选。两边的收入、支出各自相同才能配对，不能用收支抵销。仅核实差异时保留原分组和金额，不会补录或修改账本。'}</p>
      <section>${side('book','我的日记账')}${payment?'':side('bank','银行流水')}</section>
      <div class="reviewSum" role="status"></div>
      <input class="inp" name="note" aria-label="核对说明" maxlength="200" placeholder="核对说明（选填，例如付款回单号）">
      <footer>${payment?'':'<button type="submit" class="btn" value="checked">仅确认本组差异</button>'}
      <button type="submit" class="btn primary" value="${payment?'paid':'pair'}">${payment?label:'确认匹配'}</button></footer>
    </form>`);
    const form=$('form',dlg);
    const selected=k=>$$('input[data-side="'+k+'"]:checked',form);
    const ids=k=>selected(k).map(x=>+x.value);
    const update=()=>{
      if(payment)return;
      const sums=k=>selected(k).reduce(([income,expense],x)=>{
        const amount=Number(x.dataset.value);
        return [income+Math.max(amount,0),expense+Math.max(-amount,0)];
      },[0,0]);
      const a=sums('book'),b=sums('bank'),display=n=>fmt(n/100);
      $('.reviewSum',form).textContent='收入：账本 '+display(a[0])+' / 银行 '+display(b[0])+'；支出：账本 '+display(a[1])+' / 银行 '+display(b[1]);
      $('button[value=pair]',form).disabled=a.some((n,i)=>n!==b[i])||!ids('bank').length||!ids('book').length;
      $('button[value=checked]',form).disabled=!['bank','book'].every(k=>ids(k).join()===g[k].map(x=>x.id).join());
    };
    form.onchange=update;update();
    form.onsubmit=async e=>{
      e.preventDefault();
      if(!e.submitter||form.dataset.busy)return;
      form.dataset.busy='1';
      try{
        await this.decide(state,{op:e.submitter.value,book:ids('book'),bank:ids('bank'),note:form.elements.note.value});
        dlg.close();
      }catch(err){alert(err.message)}finally{delete form.dataset.busy}
    };
  },
  cards(){
    if(!this.drafts.length)return '';
    return `<section class="panel" id="bankCards"><div class="dline"><h3>待补录 · ${this.drafts.length} 笔</h3>${Desk.btn('全选 / 取消','b.toggle')}</div>
      <p>仅为银行有、日记账没有的流水生成草稿。请核对后勾选，确认前不会写入。</p>
      ${this.drafts.map(x=>`<article class="bankDraft" id="draft${x.id}"><label><input type="checkbox" value="${x.id}"> ${esc(x.source||'第 '+x.id+' 行')} · ${esc(x.date)} · ${esc(x.description)} · ${Reports.num(x.value)}</label>
      <div>${[['date','日期',x.date],['description','摘要',x.description],['party','对方单位',x.party],['check_no','单据号',''],['note','备注','']].map(([k,n,v])=>`<label>${n}<input class="inp" type="${k==='date'?'date':'text'}" name="${k}" value="${esc(v)}"></label>`).join('')}
      <label>收支<select class="inp" name="dir"><option value="in">收入</option><option value="out" ${x.value<0?'selected':''}>支出</option></select></label>
      <label>金额<input class="inp" type="number" name="amount" min="0.01" step="0.01" value="${(Math.abs(x.value)/100).toFixed(2)}"></label></div></article>`).join('')}
      <footer class="dline"><b id="draftCount">已选 0 笔</b>${Desk.btn('确认入账','b.commit','',true)}</footer></section>`;
  },
  focus(id){$(id?'#draft'+id:'#bankCards')?.scrollIntoView({block:'center'})},
  toggle(){
    const inputs=$$('#bankCards [type=checkbox]'),on=inputs.some(x=>!x.checked);
    inputs.forEach(x=>x.checked=on);this.count();
  },
  count(){$('#draftCount').textContent='已选 '+$$('#bankCards :checked[type=checkbox]').length+' 笔'},
  async commit(){
    const {aid,month,result}=Reports.recon,source=this.files.get(aid);
    const picks=$$('#bankCards [type=checkbox]:checked');
    if(!picks.length||picks.length>200)throw Error('请先勾选 1 至 200 张卡片');
    const entries=picks.map(box=>{
      const row=Object.fromEntries($$('[name]',box.closest('article')).map(el=>[el.name,el.value.trim()]));
      const {amount,dir,...fields}=row;
      if(!/^\d+(\.\d{1,2})?$/.test(amount)||+amount<=0||!row.date.startsWith(month+'-')||!row.description)
        throw Error('请核对所选卡片的月份、摘要和正数金额，金额最多两位小数');
      return {...fields,account_id:aid,debit:dir==='in'?+amount:0,credit:dir==='out'?+amount:0};
    });
    const total=k=>fmt(entries.reduce((n,x)=>n+Math.round(x[k]*100),0)/100);
    const a=accById(aid);
    if(!confirm(compById(a.company_id).name+' · '+a.name+' · '+month+' · '+a.currency+'\n确认入账 '+entries.length+' 笔？收入 '+total('debit')+'，支出 '+total('credit')))return;
    const response=await jpost('/api/entries/batch',{entries,bank_check:{account:aid,month,stamp:result.stamp,version:result.version}});
    picks.forEach(x=>source.confirmed.add(+x.value));
    Ledger.last=response.batch;invalidateCaches();
    if(Reports.recon?.result===result&&$('#bankResult'))await this.load();
    jfFlash('已补录 '+entries.length+' 笔');
  }
};
