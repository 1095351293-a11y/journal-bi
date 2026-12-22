import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
const puppeteer=createRequire(import.meta.url)('puppeteer-core');
assert.match(process.env.BASE||'',/^http:\/\/127\.0\.0\.1:\d+$/);
const b=await puppeteer.launch({executablePath:process.env.JB_EDGE||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',headless:true,pipe:true,userDataDir:process.env.DEP_PROFILE,defaultViewport:{width:1440,height:930}});
const p=await b.newPage(),errors=[];
p.setDefaultTimeout(5000);
p.on('pageerror',e=>errors.push(e.message));
p.on('dialog',async d=>{if(d.type()!=='confirm')errors.push(d.message());await d.accept()});
const click=async selector=>{await p.waitForSelector(selector,{visible:true});await p.click(selector)};
const set=async fields=>p.evaluate(fields=>{
  const form=document.querySelector('#depForm');
  for(const [name,val] of Object.entries(fields)){
    const el=form.elements[name];
    el.value=val;
    el.dispatchEvent(new Event('input',{bubbles:true}));
  }
},fields);
try{
  await p.goto(process.env.BASE+'/#deposits');
  await p.waitForSelector('.dep-table');
  await p.waitForSelector('#remList .note-remind-item');
  assert.equal(await p.$eval('[data-action=reminders] .nav-badge',e=>e.innerText),'1');
  assert.equal(await p.$eval('[data-view=deposits] .nav-badge.danger',e=>e.innerText),'1');
  assert.doesNotMatch(await p.$eval('#modalBox',e=>e.innerText),/定期存款|收息|续期/);
  await click('.modal-close');
  const warnings=await p.evaluate(()=>{
    const saved=S.depAlerts;
    const check=days=>{
      S.depAlerts={items:days.map(n=>({end_date:new Date(Date.parse(S.today)+n*86400000).toISOString().slice(0,10)}))};
      renderDepBadge();
      return document.querySelector('#nav [data-view=deposits] .nav-badge')?.textContent||null;
    };
    const result=[check([-1,0,11,30]),check([1,5,10]),check([-1,0,1,10,11])];
    S.depAlerts=saved;
    renderDepBadge();
    return result;
  });
  assert.deepEqual(warnings,[null,'3','2']);
  await p.reload({waitUntil:'networkidle0'});
  assert.ok(!await p.$('#remList'));
  assert.equal(await p.$eval('#companySelect',el=>el.value),'1');
  await click('[data-action="dep-add"]:not([disabled])');
  await p.waitForSelector('#depForm');
  const today=await p.evaluate(()=>S.today);
  await set({principal:'12345',rate:'0.025',order_no:'UI-TEST',start_date:'2025-01-01',end_date:today});
  assert.equal(await p.$$eval('#depAccount option',xs=>xs.length),2);
  await p.select('#depAccount','1');
  await click('#depForm [type=submit]');
  await p.waitForFunction(()=>[...document.querySelectorAll('.dep-table tr')].some(x=>x.innerText.includes('UI-TEST')&&x.innerText.includes('已入账')));
  const id=await p.evaluate(()=>[...document.querySelectorAll('.dep-table tr')].find(x=>x.innerText.includes('UI-TEST')).dataset.id);
  if(process.env.DEP_SHOTS)await p.screenshot({path:process.env.DEP_SHOTS+'/terms.png'});
  assert.equal(await p.$eval('[data-view=deposits] .nav-badge',e=>e.innerText),'1');
  await click('[data-action="dep-renew"][data-id="'+id+'"]');
  await p.waitForSelector('#depForm');
  assert.equal(await p.$eval('[name=start_date]',e=>e.value),today);
  await set({period:'3M',rate:'0.0125',order_no:'UI-NEXT'});
  assert.equal(await p.$eval('[name=end_date]',e=>e.value),await p.evaluate(()=>addMonths(S.today,3)));
  assert.equal(await p.$eval('#depAccount',e=>e.value),'1');
  await click('#depForm [type=submit]');
  await p.waitForSelector('.dep-timeline');
  assert.equal(await p.$$eval('.dep-timeline section',xs=>xs.length),2);
  assert.match(await p.$eval('.dep-timeline',e=>e.innerText),/UI-NEXT[\s\S]*UI-TEST/);
  if(process.env.DEP_SHOTS)await p.screenshot({path:process.env.DEP_SHOTS+'/history.png'});
  await click('.modal-close');
  await click('[data-action=reminders]');
  await p.waitForSelector('#remList');
  assert.equal(await p.$$eval('#remList .note-remind-item',xs=>xs.length),1);
  assert.ok(!await p.$('#remList [data-action^=dep-]'));
  await p.reload({waitUntil:'networkidle0'});
  await click('button[data-action="dep-history"][data-id="'+id+'"]');
  await click('[data-action="dep-entry"]');
  await p.waitForSelector('.journal-target');
  assert.match(await p.$eval('.journal-target',e=>e.innerText),/UI-TEST/);
  // 旧存单已手工收息，续期仅对下一期启用自动记账。
  await p.evaluate(async today=>{
    await jpost('/api/deposits',{bank:'测试',company_id:1,order_no:'OLD-UI',currency:'HKD',principal:10000,
      period:'6M',rate:0.03,start_date:'2025-01-01',end_date:today});
    await switchView('deposits');
  },today);
  const old=await p.evaluate(()=>[...document.querySelectorAll('.dep-table tr')].find(x=>x.innerText.includes('OLD-UI')).dataset.id);
  const count=()=>p.evaluate(async()=>(await api('/api/entries?account_id=1')).entries.length);
  const before=await count();
  await click('[data-action="dep-renew"][data-id="'+old+'"]');
  await p.waitForSelector('#depPrev');
  await p.select('#depPrev','manual');
  await p.select('#depAccount','1');
  await click('#depForm [type=submit]');
  await p.waitForSelector('.dep-timeline');
  assert.match(await p.$eval('.dep-timeline',e=>e.innerText),/到期自动入账[\s\S]*已另行处理/);
  assert.equal(before,await count());
  assert.deepEqual(errors,[]);
  console.log('Deposit UI passed');
}catch(e){
  console.error(errors,await p.evaluate(()=>document.body.innerText.slice(-800)));
  throw e;
}finally{await b.close()}
