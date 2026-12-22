'use strict';
const Ticket={
  win(){return $('#jbpFrame')?.contentWindow},
  init(){
    window.addEventListener('pagehide',()=>this.snapshot());
    setInterval(()=>{if(S.view==='print'&&JBP.unsaved&&!JBP.busy)this.snapshot()},1800);
  },
  snapshot(){
    const w=this.win();if(!w?.__JB_READ__||!JBP.unsaved||JBP.busy)return;
    const s=w.__JB_READ__();if(!s.recName||s.recName===JBP_BLANK)return;
    const values=Object.fromEntries(s.fields.filter(f=>!f.auto).map(f=>[f.id,f.value]));
    const drafts=Desk.read('drafts',[]);
    const d={tplId:s.tplId,tplName:s.tplName,name:s.recName,values,entry:JBP.src||null,co:S.company};
    if(JSON.stringify(drafts[0])!==JSON.stringify(d))Desk.save('drafts',[d,...drafts.filter(x=>x.entry!==d.entry||x.tplId!==d.tplId||x.name!==d.name)].slice(0,12));
  },
  mount(){
    if(!this.win())return;
    const b=Desk.btn;
    $('.jbp-main').insertAdjacentHTML('afterbegin',`<div class="dbar" id="ticketBar">${b('恢复草稿','t.drafts')}${b('打印记录','t.jobs')}${b('从日记账多选制票','r.open','journal')}<span id="queueHint"></span></div>`);
  },
  drafts(){
    const ds=Desk.read('drafts',[]);
    const dlg=Desk.box('本机草稿 · 最近 12 份',ds.map((x,i)=>`<div class="dline">${esc(x.tplName)} · ${esc(x.name)}<button class="btn" data-restore="${i}">恢复为新票</button><button class="btn" data-drop="${i}">清除</button></div>`).join('')||'暂无草稿');
    dlg.onclick=e=>{
      const {restore,drop}=e.target.dataset;
      if(drop!==undefined){ds.splice(+drop,1);Desk.save('drafts',ds);dlg.close();this.drafts()}
      if(restore!==undefined){
        const d=ds[+restore];
        if(!JBP.ready||!JBP.tpls.some(t=>t.id===d.tplId))return alert('模板不可用');
        if(JBP.unsaved&&!confirm('将替换当前未保存票面，继续？'))return;
        this.snapshot();JBP.src=d.entry;JBP.srcSnap=null;JBP.draft=null;
        jbpSend({type:'jb-fill',tplId:d.tplId,newRecord:d.name,values:d.values});dlg.close();
      }
    };
  },
  begin(s){
    this.pending=JBP.src?{entry_id:JBP.src,tpl_id:s.tplId,tpl_name:s.tplName,record_name:s.recName}:null;
  },
  confirmPrint(){
    const x=this.pending;this.pending=null;
    if(x)this.record([x]).catch(err=>alert(err.message));
  },
  async record(list){
    const jobs=new Set((await api('/api/desk/jobs?active=1')).ids);
    const dlg=Desk.box('确认打印完成',`<p>只勾选已经成功出纸的票据。这里仅保存打印记录，不会新增或修改日记账。</p>
      ${list.map((x,i)=>`<label class="dline"><input type="checkbox" value="${i}">流水 #${x.entry_id} · ${esc(x.tpl_name)} · ${esc(x.record_name)}${jobs.has(x.entry_id)?'<input class="inp" type="text" placeholder="重复打印原因">':''}</label>`).join('')}
      <button class="btn primary">确认已打印</button> <button class="btn cancel">取消</button>`);
    $('.cancel',dlg).onclick=()=>dlg.close();
    $('.primary',dlg).onclick=async e=>{
      const selected=$$('input:checked',dlg);if(!selected.length)return alert('请勾选已成功打印的票据');
      e.target.disabled=true;
      try{
        for(const c of selected){
          const box=$('input[type=text]',c.parentNode);
          if(box&&!box.value.trim())throw Error('请填写重复打印原因');
          await jpost('/api/print/link/jobs',{...list[c.value],reason:box?.value.trim()||''});
          c.checked=false;c.disabled=true;JBP.jobs++;
        }
        dlg.close();await jbpLoadList();jfFlash('已记录 '+selected.length+' 张票据');
      }catch(err){alert(err.message)}finally{e.target.disabled=false}
    };
  },
  async jobs(){
    const {items}=await api('/api/desk/jobs');
    const dlg=Desk.box('打印记录 · 最近 500 条',Reports.table('打印时间|流水|模板|票据|重复打印原因|状态',items.map(x=>[esc(x.printed_at),Desk.btn('#'+x.entry_id,'r.peek',x.entry_id),esc(x.tpl_name),esc(x.record_name),esc(x.reason),x.void?'已作废 · '+esc(x.void):Desk.btn('作废','t.void',x.id)])));
  },
  async void(id,b){
    const reason=prompt('请填作废原因');if(!reason?.trim())return;
    await jpost('/api/desk/void',{id,reason});b.closest('dialog').close();await jbpLoadList();await this.jobs();
  },
  queue(){return this.start(Ledger.selected())},
  async start(rows){
    if(!rows.length)throw Error('请勾选要制票的流水');
    if(rows.length>1&&(rows.some(x=>!x.credit||x.account_id!==rows[0].account_id)))throw Error('批量支票请选择同一账户的支出');
    const list=rows.map(e=>({...e,account:accById(e.account_id)}));
    if(list.length>30)throw Error('请按每批最多 30 张分批核对');
    const a=list[0].account;
    S.company=a.company_id;paintCompanySelect();JBP.accId=String(a.id);JBP.dir=list[0].credit?'out':'in';
    await switchView('print');
    for(let i=0;i<80&&(!JBP.ready||JBP.blanking||!this.win()?.deskBatchPage);i++)await new Promise(r=>setTimeout(r,100));
    if(!JBP.ready||!this.win()?.deskBatchPage)throw Error('编辑器连接超时');
    if(list.length===1){
      if(!JBP.entries.some(e=>e.id===list[0].id))JBP.entries.push(list[0]);
      return jbpFill(list[0].id);
    }
    const options=JBP.tpls.filter(t=>!jbpTplCcy(t.name)||jbpTplCcy(t.name)===a.currency);
    const dlg=Desk.box('批量支票 · '+a.name,`<p>仅支持单页支票。使用所选模板已保存的方向、纸型、偏移和打印底图设置。</p>
    <select class="inp">${options.map(t=>`<option value="${esc(t.id)}">${esc(t.name)}</option>`).join('')}</select>
    <button class="btn primary">生成 ${list.length} 张预览</button><div class="batchPages"></div><button class="btn go" hidden>连续打印</button>`);
    const go=$('.go',dlg),select=$('select',dlg),container=$('.batchPages',dlg);
    select.onchange=()=>{go.hidden=true;container.replaceChildren()};
    $('.primary',dlg).onclick=async ev=>{
      ev.target.disabled=select.disabled=true;go.hidden=true;container.replaceChildren();
      const tid=select.value,pages=[],jobs=[];
      try{
        for(const e of list){
          const entry={...e,account:a.name,account_no:a.account_no,bank:a.bank,currency:a.currency,amount:e.credit,dir:'out'};
          const r=await jpost('/api/print/ai/pick',{entry,tpl_id:tid,ai:false});
          if(!r.ok||r.tpl_id!==tid)throw Error('请确认支票模板');
          const page=await this.win().deskBatchPage(tid,r.values);
          if(page.bgFailed)throw Error('底图读取失败');
          pages.push(page);const job={entry_id:e.id,tpl_id:tid,tpl_name:r.tpl_name,record_name:e.description};
          jobs.push(job);
          container.insertAdjacentHTML('beforeend',`<p>#${e.id} · ${esc(e.party)} · ${fmt(e.credit)} ${esc(a.currency)} · ${page.printbg?'含底图打印':'仅打印填写内容'}</p><img alt="票面" src="${page.preview}">`);
        }
        go.hidden=false;go.onclick=()=>this.printBatch(pages,jobs,dlg);
      }catch(err){alert(err.message)}finally{ev.target.disabled=select.disabled=false}
    };
  },
  async printBatch(pages,jobs,dlg){
    const frame=document.createElement('iframe');frame.style='position:fixed;width:1px;height:1px;opacity:0;pointer-events:none';dlg.append(frame);
    const w=frame.contentWindow,doc=w.document,{w:width,h}=pages[0];
    doc.head.innerHTML=`<style>@page{margin:0;size:${width}mm ${h}mm}body{margin:0}img{display:block;width:${width}mm;height:${h}mm}img+img{break-before:page}</style>`;
    await Promise.all(pages.map(p=>{const img=doc.createElement('img');img.src=p.url;doc.body.append(img);return img.decode()}));
    w.onafterprint=()=>setTimeout(()=>{dlg.close();this.record(jobs)},150);
    w.print();
  }
};
