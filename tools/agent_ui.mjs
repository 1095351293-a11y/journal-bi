import puppeteer from 'puppeteer-core';
import assert from 'node:assert/strict';
assert.match(process.env.BASE||'',/^http:\/\/127\.0\.0\.1:\d+$/, '使用 python tools/test_agent_ui.py 启动隔离环境');
const b=await puppeteer.launch({executablePath:process.env.JB_EDGE||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',headless:true,defaultViewport:{width:1480,height:948}});
const p=await b.newPage(), errors=[];
p.setDefaultTimeout(5500);
p.on('pageerror',e=>{errors.push(e.message);console.error(e.message)});
p.on('dialog',async d=>{if(!d.message().startsWith('撤销'))errors.push(d.message());await d.accept()});
const send=q=>p.evaluate(q=>agentSend(q),q);
const open=async()=>{await p.waitForSelector('#jrTable'); if(!await p.$('body.agent-open'))await p.click('#agentFab');await p.waitForSelector('#agentChat',{visible:true})};
try {
  await p.goto(process.env.BASE+'/#journal');await open();
  assert.equal(await p.evaluate(()=>fetch('/_agent_test').then(r=>r.text())),'mock');
  assert.equal(await p.evaluate(()=>Assist.local('不用对账，只解释这份对账单',[{name:'example.xls'}])),false);
  await send('核对余额与存单');
  await p.waitForSelector('.ag-audit .ag-plan');
  assert.equal(await p.$$eval('.ag-plan li.checked',e=>e.length),2);
  await p.evaluate(()=>agentNewChat());
  await send('本月已入账支出多少');
  await p.waitForSelector('.ag-audit');
  assert.equal(await p.$$eval('.ag-audit[open]',e=>e.length),0);
  await p.click('.ag-audit>summary');
  await p.waitForSelector('.ag-audit .evidence',{visible:true});
  await p.click('.ag-audit>summary');
  await send('记一笔 1月16日 办公用品 128.60');
  await p.waitForSelector('.ag-receipt');
  assert.equal(await p.evaluate(()=>S.agent.msgs.at(-1).content),'已记账 1 笔。');
  await new Promise(resolve=>setTimeout(resolve,250));
  if(process.env.JB_REPLY_SHOT)await (await p.$('#agentChat')).screenshot({path:process.env.JB_REPLY_SHOT});
  assert.ok(!await p.$('.ag-answer:has(.ag-receipt) [data-action="agent-retry"]'));
  await p.evaluate(()=>Object.defineProperty(navigator,'clipboard',{value:{writeText:async text=>window.savedCopy=text}}));
  await p.click('.ag-answer:has(.ag-receipt) [data-action="agent-copy"]');
  await p.waitForSelector('.ag-op.copied');
  const copied=await p.evaluate(()=>window.savedCopy);
  assert.ok(copied.includes('办公用品') && copied.includes('128.60') && copied.includes('基本户'));
  await p.click('[data-action="agent-follow"]');
  assert.ok(await p.$eval('#agQuote',n=>!n.hidden && n.innerText.includes('1,010.00')));
  await p.click('[data-action="agent-unquote"]');
  assert.ok(await p.$eval('#agQuote',n=>n.hidden));
  const text=await p.$eval('#agentChat',e=>e.innerText);
  assert.ok(text.includes('1,010.00')&&text.includes('128.60')&&!text.includes('不该出现'),text);
  assert.equal(await p.$eval('#agentChat',e=>e.scrollWidth<=e.clientWidth),true);
  await p.click('[data-action="receipt-open"]');
  await p.waitForSelector('.journal-target');
  assert.deepEqual(await p.evaluate(()=>[+S.jr.accId,S.jr.from,S.jr.to]),[10,'2026-01-16','2026-01-16']);
  await p.reload();await open();
  await p.waitForSelector('.ag-receipt');
  await p.click('.ag-receipt [data-action="prop-undo"]');
  await p.waitForSelector('.ag-receipt.undone');
  assert.ok(!await p.$('.ag-receipt [data-action="receipt-open"]'));
  await p.evaluate(()=>jpost('/api/agent/mode',{mode:'ask'}));
  await send('记一笔回款 2689.30');
  await p.waitForSelector('[data-action="prop-confirm"]');
  await p.click('[data-action="prop-confirm"]');
  await p.waitForSelector('.ag-receipt:not(.undone)');
  const data=await p.$eval('.ag-receipt:not(.undone)',e=>e.innerText);
  assert.ok(data.includes('2,689.30')&&data.includes('2025-12-06')&&data.includes('收入'),data);
  const before=await p.evaluate(()=>[+S.jr.accId,S.jr.from,S.jr.to]);
  await p.click('[data-action="receipt-edit"]');
  await p.waitForSelector('#entryForm [name=description]',{visible:true});
  assert.equal(await p.$eval('#entryForm [name=description]',n=>n.value),'回款');
  assert.equal(await p.$eval('#entryForm [name=debit]',n=>+n.value),2689.3);
  assert.ok(await p.$('#entryForm #entAcc') && await p.$('#entryForm #attInput') && await p.$('#entryForm [name=party]'));
  await p.click('#entryForm [data-action="modal-close"]');
  await p.waitForSelector('#entryForm',{hidden:true});
  assert.equal(await p.$eval('.ag-receipt:not(.undone)',e=>e.innerText),data);
  await p.click('[data-action="receipt-edit"]');
  await p.waitForSelector('#entryForm [name=description]',{visible:true});
  await p.evaluate(()=>{
    const field=document.querySelector('#entAcc');field.value='11';field.dispatchEvent(new Event('change',{bubbles:true}));
    for (const [k,v] of Object.entries({description:'合同回款',date:'2026-05-18',debit:'2630.29'})){
      const el=document.querySelector('#entryForm [name="'+k+'"]');
      el.value=v;el.dispatchEvent(new Event('input',{bubbles:true}));el.dispatchEvent(new Event('change',{bubbles:true}));
    }
  });
  await p.click('#entryForm [type=submit]');
  await p.waitForFunction(()=>document.querySelector('.ag-receipt:not(.undone)')?.innerText.includes('已编辑'));
  const changed=await p.$eval('.ag-receipt:not(.undone)',e=>e.innerText);
  assert.ok(changed.includes('港币户')&&changed.includes('合同回款')&&changed.includes('2,630.29')&&changed.includes('2026-05-18'),changed);
  assert.ok(!await p.$('.ag-receipt:not(.undone) [data-action="prop-undo"]'));
  assert.deepEqual(await p.evaluate(()=>[+S.jr.accId,S.jr.from,S.jr.to]),before);
  await p.reload();await open();
  await p.waitForFunction(()=>document.querySelector('.ag-receipt:not(.undone)')?.innerText.includes('已编辑'));
  await p.click('[data-action="receipt-open"]');
  await p.waitForSelector('.journal-target');
  assert.deepEqual(await p.evaluate(()=>[+S.jr.accId,S.jr.from,S.jr.to]),[11,'2026-05-18','2026-05-18']);
  await p.evaluate(()=>agentSetSize('full'));
  await p.click('[data-action="receipt-edit"]');
  await p.waitForSelector('#entryForm [name=description]',{visible:true});
  assert.equal(await p.$eval('#entryForm [name=description]',n=>n.value),'合同回款');
  await p.click('#entryForm [data-action="modal-close"]');
  await send('长文测试');
  assert.equal(await p.$('.ag-long'),null);
  assert.equal(await p.$$eval('.ag-msg.ai .ag-prose',nodes=>nodes.at(-1).innerText.trim()),
    '结论在前面。'+'详细内容。'.repeat(80));
  await send('查账本概况');
  assert.ok(await p.evaluate(()=>S.agent.msgs.at(-1).evidence?.[0]?.name==='data_overview'));
  await p.click('[data-action="agent-follow"]');
  await p.type('#agentInput','长文测试');
  await p.click('[data-action="agent-send"]');
  await p.waitForSelector('.ag-quoted');
  await p.waitForFunction(()=>!S.agent.busy);
  assert.ok(await p.$eval('.ag-quoted',n=>n.innerText.includes('1,010.00')));
  assert.ok(await p.$eval('#agQuote',n=>n.hidden));
  // 模拟 Agent 直接创建和审核后创建。检查编辑器内实际选中的模板、记录及字段。
  const ticket=async(index,payee)=>{
    await p.waitForFunction((i,name)=>{
      const s=Ticket.win()?.__JB_READ__?.();
      return JBP.ready&&s?.tplId==='zz_target'&&s.recIdx===i&&s.fields[0].value===name&&
        JBP.state?.recName===s.recName&&JBP.state?.tplId===s.tplId&&JBP.state?.recIdx===i;
    },{timeout:14000},index,payee);
    assert.ok(await p.evaluate(i=>{
      const doc=Ticket.win().document;
      return getComputedStyle($('#jbpFrame')).visibility==='visible'&&doc.querySelector('#tplSel').selectedOptions[0].textContent.includes('定位汇款单')&&
        +doc.querySelector('#recSel').value===i&&$('#jbpTpl').value==='zz_target'&&
        !JBP.unsaved&&JBP.tab==='print'&&!JBP.src;
    },index));
  };
  await p.evaluate(()=>{JBP.tab='book';agentSetSize('narrow');agentOpen();return jpost('/api/agent/mode',{mode:'full'})});
  await send('在票据打印的定位汇款单模板增加一条记录，收款人甲公司');
  await p.waitForSelector('#jbpFrame',{timeout:12000});
  await ticket(1,'甲公司');
  const first=await p.evaluate(()=>S.agent.msgs.at(-1).links[0].target);
  await p.evaluate(()=>jpost('/api/agent/mode',{mode:'ask'}));
  await send('在票据打印的定位汇款单模板增加一条记录，收款人乙公司');
  await p.waitForSelector('.ag-prop.open .ag-ack');
  await ticket(1,'甲公司');
  await p.click('.ag-prop.open .ag-ack');
  await p.click('.ag-prop.open [data-action="prop-confirm"]');
  await ticket(2,'乙公司');
  await p.waitForSelector('.agent-link[data-target^="print:zz_target:2"]');
  await p.click('.agent-link[data-target="'+first+'"]');
  await ticket(1,'甲公司');
  await p.reload();
  await ticket(1,'甲公司');
  // 打开后能直接编辑并保存原记录，重开仍指向同一个编号。
  const saved=p.waitForResponse(r=>r.url().endsWith('/api/print/sync')&&r.ok());
  await p.evaluate(()=>{
    Ticket.win().TPLAgent.exec([{op:'setValues',values:{'收款人':'修改后甲公司'}}]);
    Ticket.win().__JB__.save();
  });
  await saved;
  await p.evaluate(()=>agentOpenLink('#print/zz_target/0'));
  await ticket(0,'旧收款人');
  await p.evaluate(()=>jdel('/api/print/templates/zz_target/records/0'));
  await p.evaluate(x=>agentOpenLink(x),first);
  await ticket(0,'修改后甲公司');
  await p.evaluate(()=>jdel('/api/print/templates/zz_target/records/0'));
  await p.evaluate(x=>agentOpenLink(x),first);
  await p.waitForFunction(()=>$('#jbpMsg')?.innerText.includes('不存在'));
  assert.equal(await p.evaluate(()=>JBP.state),null);
  assert.equal(await p.evaluate(async()=>(await api('/api/print/templates/zz_target')).records.length),1);
  assert.deepEqual(errors,[]);
  console.log('UI regression passed');
}catch(e){
  console.log(await p.evaluate(()=>document.querySelector('#agentChat')?.innerText.slice(-600)),errors);
  throw e;
}finally{await b.close()}
