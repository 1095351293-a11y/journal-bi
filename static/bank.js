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
      <p>支持网银 Excel、CSV、网页表格和文本 PDF。扫描件请先做文字识别。按本方账号匹配，未识别时使用所选账户。跨月文件可切换月份。</p>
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
    const saved=this.files.get(aid);
    $('#bankSign').value=saved?.sign||'auto';
    return this.load(saved);
  },
  retry(){return this.load(this.files.get(+$('#bankAid').value))},
  async load(source,detect=false){
    const result=$('#bankResult'),status=$('#bankStatus'),seq=++this.seq;
    const aid=+$('#bankAid').value,month=Reports.month,sign=$('#bankSign').value;
    const current=()=>result.isConnected&&this.seq===seq;
    Reports.recon=null;
    result.replaceChildren();status.className='muted';
    $('#bankName').textContent=source?.name||'选择文件后自动对账';
    status.textContent=source?'正在读取流水并核对账本…':'正在读取日记账…';
    try{
      if(!source){
        const book=await api('/api/desk/book?account='+aid+'&month='+month);
        if(!current())return;
        status.textContent='';
        result.innerHTML=this.grid(book.rows.map(x=>({kind:'待对账',bank:[],book:[x]})),false);
        Assist.scope();return;
      }
      const form=new FormData();
      form.append(source.file?'file':'fid',source.file||source.fid);
      for(const [k,v] of Object.entries({account:aid,company:Reports.company,month,sign,detect:detect?1:0}))form.append(k,v);
      const r=await api('/api/desk/bank',{method:'POST',body:form});
      if(!current())return;
      const id=r.account;
      if(!this.files.has(id)||this.files.get(id)!==source)source.confirmed=new Set();
      source.sign=sign;
      this.files.set(id,source);
      (Reports.bankPick??={})[S.company]=id;
      $('#bankAid').value=id;
      Reports.month=Reports.pages['bank.'+S.company]=r.month;$('#deskMonth').value=r.month;
      Reports.recon={aid:id,month:r.month,result:r};
      status.textContent=(id!==aid||month!==r.month?'已自动切换到账单对应范围 · ':'')+
        compById(accById(id).company_id).name+' · '+accById(id).name+' · '+r.month+' · 文件月份 '+r.months.join(' / ');
      this.drafts=r.groups.filter(g=>g.kind==='仅银行').map(g=>g.bank[0]).filter(x=>!source.confirmed.has(x.id));
      result.innerHTML=this.summary(r)+this.grid(r.groups,true)+this.cards();
      $('#matchFilter').onchange=e=>$$('.bankRow',result).forEach(row=>row.hidden=!!e.target.value&&e.target.value!==row.dataset.kind);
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
      if(source&&detect){source.sign=sign;source.confirmed=new Set();this.files.set(aid,source)}
    }
  },
  summary(r){
    const records=r.groups.flatMap(g=>g.bank),pdf=records.some(x=>x.source),num=Reports.num,b=Desk.btn;
    const total=k=>num(records.reduce((n,x)=>n+x[k],0));
    return `<div class="panel bankHead"><div class="dline"><h3>核对结果 · ${esc(accById(r.account).currency)}</h3>
      <div class="dbar"><select class="inp" id="matchFilter" aria-label="匹配结果"><option value="">全部 ${r.groups.length} 组</option>${Object.entries(r.counts).map(([k,v])=>`<option value="${k}">${k} · ${v}</option>`).join('')}</select>
      ${this.drafts.length?b('核对补录卡片 · '+this.drafts.length,'b.focus','',true):''}${b('导出调节表','r.bankCSV') }${b('助手分析差异','a.diff')}</div></div>
      <div class="kpis">${[['账本期初',r.opening],['账本净发生',r.booknet],['银行净发生',r.banknet],['净差额',r.banknet-r.booknet],['账本期末',r.closing]].map(([k,v])=>`<span>${k}<b>${num(v)}</b></span>`).join('')}</div>
      ${r.errors.length?`<details class="red" open><summary>${r.errors.length} 行未解析，结果不完整</summary>${r.errors.map(esc).join('<br>')}</details>`:''}
      <p>${pdf?`PDF 本月 ${records.length} 笔 · 原单收入 ${total('sourceIn')} · 原单支出 ${total('sourceOut')} · 冲账按原列负数计入。`:''} 共跳过其他月份 ${r.skipped} 笔。同额、跨日、冲账及多笔小明细合并的交易请人工核实。</p>
      <details><summary>网银期末余额调节</summary><div class="dbar"><input id="statementEnd" type="number" step="0.01" class="inp" placeholder="网银期末余额">${b('调节并记录余额','r.adjust')}<b id="adjusted"></b></div></details></div>`;
  },
  grid(groups,paired){
    const count=k=>groups.reduce((n,g)=>n+g[k].length,0);
    const cell=(xs,book)=>xs.map(x=>`<div class="bankItem"><span>${esc(x.date.slice(5))}<small>${book?Desk.btn('#'+x.id,'r.peek',x.id):esc(x.source||'第 '+x.id+' 行')}</small></span>
      <span>${esc(x.description||'无摘要')}<small>${esc(x.party)}</small></span>
      <strong class="${x.value<0?'red':'green'}">${Reports.num(x.value)}</strong></div>`).join('')||'<span class="muted">—</span>';
    const day=g=>(g.book[0]||g.bank[0]).date;
    return `<div class="pairScroll"><div class="pairTable"><div class="bankRow pairTitles"><b>我的日记账 · ${count('book')} 笔</b><b>状态</b><b>银行流水 · ${count('bank')} 笔</b></div>
    ${!paired?'<div class="bankEmpty">上传银行流水后，在这里查看银行明细</div>':''}
    ${[...groups].sort((a,b)=>day(a).localeCompare(day(b))).map(g=>{
      const diff=g.bank.reduce((n,x)=>n+x.value,0)-g.book.reduce((n,x)=>n+x.value,0);
      return `<div class="bankRow" data-kind="${g.kind}"><section class="bookSide">${cell(g.book,true)}</section><aside><span>${g.kind}</span>${paired&&diff?`<small>${Reports.num(diff)}</small>`:''}
      ${g.kind==='仅银行'&&this.drafts.includes(g.bank[0])?Desk.btn('看卡片','b.focus',g.bank[0].id):''}</aside><section>${paired?cell(g.bank,false):''}</section></div>`;
    }).join('')}</div></div>`;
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
    const response=await jpost('/api/entries/batch',{entries,bank_check:{account:aid,month,stamp:result.stamp}});
    picks.forEach(x=>source.confirmed.add(+x.value));
    Ledger.last=response.batch;invalidateCaches();
    if(Reports.recon?.result===result&&$('#bankResult'))await this.load(source);
    jfFlash('已补录 '+entries.length+' 笔');
  }
};
