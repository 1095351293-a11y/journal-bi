// node tools/navigation_e2e.mjs  使用独立浏览器和模拟数据，不访问实际账本。
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {createServer} from 'node:http';
import puppeteer from 'puppeteer-core';

const companies=[{id:1,name:'甲公司'},{id:2,name:'乙公司'}];
const accounts=companies.map(c=>({id:c.id*10,name:c.name+'银行',company_id:c.id,kind:'bank',opening:0,currency:'CNY'}));
const entries=Array.from({length:42},(_,i)=>({
  id:i+1,account_id:i===0?10:20,date:i<2?'2025-11-12':'2026-12-15',
  pending:i===41,description:'测试流水'+i,debit:10,credit:0,tags:[],attachments:[]
}));
const server=createServer((req,res)=>{
  const u=new URL(req.url,'http://localhost'),path=u.pathname;
  if(!path.startsWith('/api/')){
    const file=path==='/'?'index.html':path.slice(1);
    if(!/^[\w.]+\.(html|js|css)$/.test(file)){res.writeHead(404).end();return}
    res.setHeader('Content-Type',({'html':'text/html','js':'text/javascript','css':'text/css'})[file.split('.').pop()]+'; charset=utf-8');
    res.end(readFileSync(new URL('../static/'+file,import.meta.url)));return;
  }
  const id=Number(path.split('/').pop());
  const aid=Number(u.searchParams.get('account_id'))||id;
  const book={account:accounts.find(a=>a.id===aid),entries:entries.filter(e=>e.account_id===aid)};
  let data=[];
  if(path==='/api/bootstrap')data={companies,accounts,today:'2026-12-16',rates:{},tags:[]};
  if(path==='/api/entries')data=book;
  if(path==='/api/desk/book')data={rows:[]};
  if(path.startsWith('/api/agent/peek/entry/'))data={entry:entries.find(e=>e.id===id)};
  if(path.startsWith('/api/agent/peek/account/'))data={...book,entries:book.entries.reverse()};
  res.setHeader('Content-Type','application/json');
  res.end(JSON.stringify(data));
});
const browser=await puppeteer.launch({
  executablePath:process.env.JB_EDGE||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  headless:true,defaultViewport:{width:1480,height:900}
});
try{
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  const page=await browser.newPage(),errors=[];
  function monitor(p){
    p.setDefaultTimeout(5500);
    p.on('pageerror',err=>{errors.push(err.message);console.error(err)});
    p.on('dialog',async d=>{errors.push(d.message());await d.dismiss()});
  }
  monitor(page);
  await page.goto('http://127.0.0.1:'+server.address().port+'/#journal');
  await page.waitForSelector('#jrTable');
  const filters=()=>page.evaluate(()=>[S.company,S.jr.accId,jrFrom.value,jrTo.value,jrQ.value]);
  const tabs=()=>page.evaluate(()=>[Desk.active,...Array.from(document.querySelectorAll('[data-tab]'),b=>b.dataset.tab)]);
  const target=id=>page.waitForSelector('.journal-target[data-id="'+id+'"]',{visible:true});
  await page.select('#jrPreset','lastYear');
  await page.type('#jrQ','测试');
  await page.waitForFunction(()=>S.jr.q==='测试');
  await page.click('#nav [data-view="tags"]');
  await page.waitForSelector('#newTagName');
  await page.click('#agentFab');
  await page.evaluate(()=>agentOpenLink('entry:36:20'));
  await page.click('[data-action="peek-journal"]');
  await target(36);
  assert.deepEqual(await filters(),[2,20,'2026-12-15','2026-12-15','']);
  assert.ok(await page.evaluate(()=>{
    const r=document.querySelector('.journal-target').getBoundingClientRect();
    const w=document.querySelector('.tbl-wrap').getBoundingClientRect();
    return r.top>w.top && r.bottom<=w.bottom && r.bottom<=innerHeight;
  }));
  await page.evaluate(()=>agentClose());
  await page.evaluate(()=>{document.querySelector('.tbl-wrap').scrollTop=300});
  const expected=['journal.2.20','journal.1.10','tags.1.','journal.2.20'];
  assert.deepEqual(await tabs(),expected);
  await page.reload();
  await page.waitForSelector('#jrTable');
  assert.deepEqual(await tabs(),expected);
  assert.deepEqual(await filters(),[2,20,'2026-12-15','2026-12-15','']);
  assert.equal(await page.$eval('.tbl-wrap',w=>w.scrollTop),300);
  await page.click('[data-tab="journal.1.10"]');
  await page.waitForFunction(()=>Desk.active==='journal.1.10');
  assert.deepEqual(await filters(),[1,10,'2025-01-01','2025-12-31','测试']);
  await page.click('[data-close="tags.1."]');
  await page.reload();
  await page.waitForSelector('#jrTable');
  assert.deepEqual(await tabs(),['journal.1.10','journal.1.10','journal.2.20']);
  await page.evaluate(()=>agentOpenLink('journal:20'));
  await page.click('.peek-tbl [data-eid="2"]');
  await target(2);
  assert.deepEqual(await filters(),[2,20,'2025-11-12','2025-11-12','']);
  await page.evaluate(()=>agentOpenLink('journal:20'));
  await page.click('.modal-actions [data-action="peek-journal"]');
  await page.waitForFunction(()=>S.jr.loaded&&S.jr.from==='2026-12-01');
  assert.deepEqual(await filters(),[2,20,'2026-12-01','2026-12-31','']);
  await page.click('[data-action="jr-fold"][data-sec="pend"]');
  const popupPromise=new Promise(resolve=>page.once('popup',resolve));
  await page.evaluate(()=>Assist.pop());
  const popup=await popupPromise;
  monitor(popup);
  await popup.waitForSelector('body.soloAgent.agent-open');
  await popup.evaluate(()=>agentOpenLink('entry:42:20'));
  await popup.click('[data-action="peek-journal"]');
  await target(42);
  assert.deepEqual(await filters(),[2,20,'2026-12-15','2026-12-15','']);
  await popup.evaluate(()=>{
    S.agent.msgs=[{evidence:[{result:{entries:[{entry_id:2,account_id:20}]}}]}];
    return Assist.edit('0.0.2');
  });
  await page.waitForSelector('#entryForm[data-eid="2"]');
  assert.deepEqual(await filters(),[2,20,'2025-11-12','2025-11-12','']);
  await page.evaluate(()=>closeModal());
  await popup.close();
  await page.click('#nav [data-view="bank"]');
  await page.waitForSelector('#bankAid');
  await page.$eval('#deskMonth',e=>{e.value='2026-08';e.dispatchEvent(new Event('change'))});
  await page.waitForSelector('#bankAid');
  await page.reload();
  await page.waitForSelector('#bankAid');
  assert.deepEqual(await tabs(),['bank.2.','journal.1.10','journal.2.20','bank.2.']);
  assert.equal(await page.$eval('#deskMonth',e=>e.value),'2026-08');
  await page.click('[data-tab="journal.2.20"]');
  await page.waitForSelector('#jrTable');
  accounts.pop();
  await page.reload();
  await page.waitForSelector('#jrTable');
  assert.deepEqual(await tabs(),['journal.1.10','journal.1.10','bank.2.']);
  assert.deepEqual(await filters(),[1,10,'2025-01-01','2025-12-31','测试']);
  await page.evaluate(()=>{agentOpen();agentSetSize('full');return agentOpenLink('entry:1:10')});
  await page.click('[data-action="peek-journal"]');
  await target(1);
  assert.equal(await page.$('body.agent-open'),null);
  assert.deepEqual(await filters(),[1,10,'2025-11-12','2025-11-12','']);
  assert.deepEqual(errors,[]);
  console.log('PASS: entry, account, popup, edit, pending, reload, scroll, filters, tab closure, bank month, deleted account and full screen');
}finally{
  await browser.close();
  server.close();
}
