'use strict';
const Ledger={
  drafts:new Map(),
  mark(cell){
    const key=cell.parentElement.dataset.id+'.'+cell.dataset.col;
    cell.classList.toggle('hasDraft',this.drafts.has(key));
    if(this.drafts.has(key))cell.title='有未提交草稿，双击继续，Enter 保存，Esc 放弃';
    else if(cell.title.startsWith('有未提交草稿'))cell.removeAttribute('title');
  },
  columns(){return jrNarrow()?['','日期','摘要','收入','支出','余额','操作']:['','日期','单据号','摘要','收入','支出','余额','标签与备注','凭证','状态','操作']},
  selected(){return S.jr.entries.filter(x=>jrSelected.has(x.id))},
  mount(){
    const t=$('#jrTable');if(!t)return;
    const ids=new Set($$('tr[data-sec][data-id]',t).map(r=>+r.dataset.id));
    for(const id of jrSelected)if(!ids.has(id))jrSelected.delete(id);
    const b=Desk.btn;
    t.parentElement.insertAdjacentHTML('beforebegin',`<div class="dbar" id="ledgerBar">
      ${b('列与固定','l.layout')}${b('粘贴表格','l.paste')}${b('撤销','l.undo')}
      ${jrSelectMode?b('批量修改','l.bulk')+b('交给助手','l.ask')+b('批量制票','t.queue'):''}
      <span class="muted small" id="rangeSum">双击改值 · 拖选金额统计 · 右键更多</span></div>`);
    const pref=Desk.read('cols',{}), cols=this.columns(), widths=[];
    const rows=[...t.rows];
    cols.forEach((name,i)=>{
      const p=pref[name]||{};
      const hide=p.hide&&this.optional(name);
      widths.push(hide?0:+p.width||0);
      rows.filter(r=>r.cells.length===cols.length).forEach(r=>{
        const c=r.cells[i];c.hidden=!!hide;
        if(!hide&&p.width)c.style.minWidth=p.width+'px';
        if(r.dataset.id){c.dataset.col=name;this.mark(c)}
      });
    });
    for(const r of rows.filter(r=>r.cells.length!==cols.length)){
      let pos=0;
      for(const c of r.cells){
        const span=c.colSpan;
        const n=widths.slice(pos,pos+span).filter((_,i)=>!(pref[cols[pos+i]]?.hide&&this.optional(cols[pos+i]))).length;
        c.hidden=n===0;c.colSpan=n||1;pos+=span;
      }
    }
    let left=0;
    for(let i=0;i<=Number(pref.fixed||0)&&i<cols.length;i++){
      if(t.rows[0].cells[i].hidden)continue;
      for(const r of rows)if(r.cells.length===cols.length){
        const cell=r.cells[i];cell.classList.add('fixedCol');cell.style.left=left+'px';
      }
      left+=t.rows[0].cells[i].getBoundingClientRect().width;
    }
    Desk.track();
  },
  optional(name){return ['单据号','标签与备注','凭证','状态','余额'].includes(name)},
  layout(){
    const cols=this.columns(),cfg=Desk.read('cols',{});
    const dlg=Desk.box('日记账列设置',`<div class="dline">固定至<select class="inp">${cols.slice(0,cols.indexOf('摘要')+1).map((n,i)=>`<option value="${i}" ${i===cfg.fixed?'selected':''}>${n||'选择框'}</option>`).join('')}</select></div>
    ${cols.slice(1).map(n=>`<label class="dline"><input type="checkbox" ${cfg[n]?.hide?'':'checked'} ${this.optional(n)?'':'disabled'}>${n}<input class="inp" type="number" min="50" max="720" placeholder="自动宽度" value="${cfg[n]?.width||''}"> px</label>`).join('')}
    <button class="btn primary">保存布局</button>`);
    $('.primary',dlg).onclick=()=>{
      cfg.fixed=+$('select',dlg).value;
      $$('label',dlg).forEach((l,i)=>cfg[cols[i+1]]={hide:!$('input',l).checked,width:Math.min(720,Math.max(0,+$('input[type=number]',l).value))});
      Desk.save('cols',cfg);dlg.close();renderJournal();
    };
  },
  async update(ids,patch,was){
    const r=await jpost('/api/desk/batch',{ids,account:S.jr.accId,patch,was});
    this.last=r.batch;await refreshAfterWrite();jfFlash('已更新 '+r.count+' 笔');
  },
  async undo(batch){
    const key=batch||this.last;
    if(!key)return jfFlash('当前没有可撤销的快速编辑或批量入账',true);
    if(!confirm('撤销该次流水操作？已发生后续变更的记录会停止撤销。'))return;
    await jpost('/api/desk/undo',{batch:key});this.last=null;await refreshAfterWrite();jfFlash('已撤销');
  },
  bulk(){
    const ids=this.selected().map(e=>e.id);
    if(!ids.length)throw Error('请先勾选流水');
    const dlg=Desk.box('批量修改 · '+ids.length+' 笔',`<select class="inp"><option value="party">设置对方单位</option><option value="tag">追加标签</option><option value="pending">设置兑现状态</option></select><section></section><button class="btn primary">确认修改</button>`);
    const mode=$('select',dlg);
    (mode.onchange=()=>{$('section',dlg).innerHTML=mode.value==='party'?'<input class="inp" list="dlParties" placeholder="对方单位">':`<select class="inp">${mode.value==='tag'?S.tags.map(t=>`<option value="${t.id}">${esc(t.name)}</option>`).join(''):'<option value="0">已兑现 / 到账</option><option value="1">未兑现 / 未到账</option>'}</select>`})();
    $('.primary',dlg).onclick=async e=>{
      const v=$('section',dlg).firstElementChild.value;if(!v.trim())return;
      e.target.disabled=true;
      try{await this.update(ids,{[mode.value]:mode.value==='party'?v:+v});dlg.close()}catch(x){alert(x.message);e.target.disabled=false}
    };
  },
  ask(){if(!jrSelected.size)throw Error('请先勾选');agentAsk('请核对选中的流水并合计收支')},
  paste(){
    const dlg=Desk.box('粘贴 Excel 行 · '+S.jr.account.name,`<p>按列粘贴日期、摘要、收入、支出、对方单位、备注。首行可带表头。</p><textarea class="inp" rows="8" placeholder="2026-01-01　 摘要　 100.00"></textarea><button class="btn primary">预览并检查</button>`);
    $('.primary',dlg).onclick=()=>{
      try{
        const rows=$('textarea',dlg).value.trimEnd().split(/\r?\n/).filter(l=>l.trim()).map(l=>l.split('\t'));
        if(rows[0]?.[0].includes('日期'))rows.shift();
        const list=rows.map(([dt,description='',inc='',out='',party='',note=''],i)=>{
          const d=dt.trim().replace(/\//g,'-').split('-').map(x=>x.padStart(2,'0')).join('-');
          const debit=+inc.replaceAll(',',''),credit=+out.replaceAll(',','');
          if(!/^\d{4}-\d{2}-\d{2}$/.test(d)||isNaN(Date.parse(d))||new Date(d).toISOString().slice(0,10)!==d||
             !Number.isFinite(debit+credit)||debit<0||credit<0||!!debit===!!credit||r2(debit+credit)!==debit+credit)
             throw Error('第 '+(i+1)+' 行日期或收支金额不正确');
          return {account_id:S.jr.accId,date:d,description,debit,credit,party,note};
        });
        this.review(list,S.jr.entries);dlg.close();
      }catch(err){alert(err.message)}
    };
  },
  review(list,existing,onDone){
    if(!list.length||list.length>200)throw Error('每次请选择 1 至 200 笔');
    const seen=new Set(existing.map(e=>[e.date,e.debit,e.credit].join('/')));
    const dlg=Desk.box('核对入账 · '+accById(list[0].account_id).name,`<section>${list.map((e,i)=>{
      const k=[e.date,e.debit,e.credit].join('/'),dup=seen.has(k);seen.add(k);
      return `<label class="dline"><input type="checkbox" value="${i}" ${dup?'':'checked'}>${esc(e.date)} · ${esc(e.description)} ${esc(e.party)}<b class="${e.credit?'red':'green'}">${e.credit?'支':'收'} ${fmt(e.credit||e.debit)}</b>${dup?'疑似重复':''}</label>`;
    }).join('')}</section><p></p><button class="btn primary">确认写入所选</button>`);
    const picked=()=>$$('input:checked',dlg).map(x=>list[+x.value]);
    (dlg.onchange=()=>{const arr=picked();$('p',dlg).textContent=arr.length+' 笔 · 收入 '+fmt(arr.reduce((n,x)=>n+x.debit,0))+' · 支出 '+fmt(arr.reduce((n,x)=>n+x.credit,0))})();
    $('.primary',dlg).onclick=async ev=>{
      if(!picked().length)return;ev.target.disabled=true;
      try{const r=await jpost('/api/entries/batch',{entries:picked()});this.last=r.batch;dlg.close();invalidateCaches();if(onDone)await onDone();else await refreshAfterWrite()}
      catch(err){alert(err.message);ev.target.disabled=false}
    };
  },
  edit(cell){
    const id=+cell.parentElement.dataset.id,entry=S.jr.entries.find(x=>x.id===id);
    const k=({'摘要':'description','标签与备注':'note','收入':'debit','支出':'credit'})[cell.dataset.col];
    if(!k||!entry)return;
    if(['credit','debit'].includes(k)&&(!entry[k]||entry.transfer_id||entry.group_link||entry.items.length))return openEntryModal(id);
    const next=cell.parentElement.nextElementSibling?.dataset.id,col=cell.cellIndex;
    const input=document.createElement('input');input.className='inp quickCell';input.value=entry[k]??'';
    const key=id+'.'+cell.dataset.col,base=input.value,draft=this.drafts.get(key);
    if(draft&&draft.base!==base){this.drafts.delete(key);jfFlash('原值已变化，请按最新流水编辑',true)}
    else if(draft)input.value=draft.value;
    const prev=cell.innerHTML;cell.replaceChildren(input);input.focus();input.select();
    input.onblur=()=>{
      if(input.disabled)return;
      if(input.value!==base)this.drafts.set(key,{base,value:input.value});else this.drafts.delete(key);
      cell.innerHTML=prev;this.mark(cell);
    };
    input.onkeydown=async e=>{
      e.stopPropagation();
      if(e.key==='Escape'){input.value=base;input.blur()}
      if(e.key!=='Enter'||e.isComposing)return;
      e.preventDefault();input.disabled=true;
      try{
        if(input.value!==String(entry[k]??''))await this.update([id],{[k]:input.value},entry[k]);else cell.innerHTML=prev;
        this.drafts.delete(key);
        const current=$('#jrTable tr[data-sec][data-id="'+id+'"]')?.cells[col];if(current)this.mark(current);
        const n=next&&$('#jrTable tr[data-sec][data-id="'+next+'"]');if(n&&!n.hidden&&n.cells[col]?.dataset.col===cell.dataset.col&&(!['debit','credit'].includes(k)||n.cells[col].textContent))this.edit(n.cells[col]);
      }catch(err){alert(err.message);input.disabled=false;input.focus()}
    };
  },
  init(){
    let timer,start,moved;
    const cell=e=>e.target.closest('#jrTable tr[data-id][data-sec] td[data-col]');
    document.addEventListener('click',e=>{
      const c=cell(e);
      if(!c||jrSelectMode||e.target.closest('button,[data-action="entry-items"],input[type=checkbox]'))return;
      if(e.target.tagName==='INPUT'||moved){e.stopImmediatePropagation();moved=false;return}
      if(!['摘要','收入','支出','标签与备注'].includes(c.dataset.col))return;
      e.stopImmediatePropagation();clearTimeout(timer);
      if(e.detail===2)this.edit(c);
      else timer=setTimeout(()=>{if(c.isConnected)openEntryModal(+c.parentElement.dataset.id)},300);
    },true);
    document.addEventListener('contextmenu',e=>{
      const c=cell(e);if(!c||e.target.tagName==='INPUT')return;e.preventDefault();
      const id=+c.parentElement.dataset.id,row=S.jr.entries.find(x=>x.id===id);
      const dlg=Desk.box('流水 #'+id,`<div class="dbar"><button class="btn">复制新建</button><button class="btn">编辑与凭证</button><button class="btn">生成票据</button></div>`);
      const buttons=$$('.dbar button',dlg);[()=>openEntryModal(null,row),()=>openEntryModal(id),()=>Ticket.start([row])].forEach((fn,i)=>buttons[i].onclick=()=>{dlg.close();fn()});
    });
    document.addEventListener('mousedown',e=>{
      moved=false;const c=cell(e);if(e.button!==0||!c?.matches('.num')||e.target.tagName==='INPUT')return;
      start=c;$$('.amtPick').forEach(x=>x.classList.remove('amtPick'));
    });
    document.addEventListener('mouseover',e=>{
      const c=cell(e);if(!start||!c||c===start&&!moved)return;
      moved=true;clearTimeout(timer);
      const [a,b]=[start.parentElement.rowIndex,c.parentElement.rowIndex].sort((a,b)=>a-b);
      const [lo,hi]=[start.cellIndex,c.cellIndex].sort((a,b)=>a-b);let count=0,sum=0;
      for(const x of $$('#jrTable tr[data-id][data-sec] .num')){
        const r=x.parentElement.rowIndex,v=Number(x.textContent.replaceAll(',',''));
        const on=x.offsetWidth&&r>=a&&r<=b&&x.cellIndex>=lo&&x.cellIndex<=hi&&x.textContent&&Number.isFinite(v);
        x.classList.toggle('amtPick',!!on);if(on){count++;sum+=Math.round(v*100)}
      }
      $('#rangeSum').textContent=`${count} 格 · 合计 ${fmt(sum/100)} · 平均 ${fmt(sum/100/(count||1))}`;
    });
    document.addEventListener('mouseup',()=>start=null);
    document.addEventListener('paste',e=>{
      if(S.view!=='journal'||!overlay.classList.contains('hidden')||e.target.closest('input,textarea,[contenteditable]'))return;
      const txt=e.clipboardData.getData('text');if(!txt.includes('\t'))return;
      e.preventDefault();this.paste();$('dialog[open] textarea').value=txt;
    });
  }
};
