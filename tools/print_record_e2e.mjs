/* 票据打印 · 「点流水 = 新建票据（按摘要命名）+ 点保存才落盘」页面级回归
   ------------------------------------------------------------
   2026-12-04 用户反馈：选了澳门支票的「记录 12」，点一条流水就把记录 12 覆盖了，
   而且一填就自动存，找不回来；另外要求候选流水只看支出、还能选日期范围。

   覆盖的断言（真浏览器，本机 Edge headless）：
     1) 候选列表默认只有支出（贷方）流水
     2) 日期范围能收窄列表
     3) 点流水 → iframe 里多出一条记录，名字 = 那笔流水的摘要，原来的记录一字没动
     4) 此时服务端上的模板还没这条记录（没点保存 = 没存）
     5) 点「保存这张票据」→ 服务端多出这条记录，名字与票面对得上
     6) 再点另一条流水（不保存）→ 记录数不涨（草稿被替换，而不是越点越多）

   用法：先起一个**隔离**实例（别拿真库试）：
     JOURNAL_DATA_DIR=<临时目录>/data JOURNAL_PORT=8766 NO_BROWSER=1 python app.py
     cd tools && JB_BASE=http://127.0.0.1:8766 npm run test:record
*/
import { fileURLToPath } from 'node:url';
import puppeteer from 'puppeteer-core';

const BASE = process.env.JB_BASE || 'http://127.0.0.1:8766';
const EDGE = process.env.JB_EDGE || 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe';
const SHOT = fileURLToPath(new URL('./_record_shot.png', import.meta.url));
const TPL_NAME = process.env.JB_TPL || '澳门支票';

let pass = true;
const fails = [];
const log = (...a) => console.log(...a);
function ok(cond, msg) {
  if (!cond) { pass = false; fails.push(msg); log('  ✗ ' + msg); }
  else log('  ✓ ' + msg);
}

const browser = await puppeteer.launch({
  executablePath: EDGE, headless: 'new',
  args: ['--no-sandbox', '--disable-dev-shm-usage', '--window-size=1500,950'],
  defaultViewport: { width: 1500, height: 950 },
});
const page = await browser.newPage();
const pageErrors = [];
page.on('pageerror', e => pageErrors.push(String(e.message)));
page.on('console', m => { if (m.type() === 'error') pageErrors.push('[console] ' + m.text()); });

/* 服务端那份模板（判断「到底存没存」） */
async function serverTpl(id) {
  return page.evaluate(async (tid) => {
    const r = await fetch('/api/print/templates/' + encodeURIComponent(tid));
    return r.ok ? r.json() : null;
  }, id);
}
/* iframe 里的只读快照 */
async function snap() {
  return page.evaluate(() => {
    const f = document.querySelector('#jbpFrame');
    const w = f && f.contentWindow;
    if (!w || !w.__JB_READ__) return null;
    const s = w.__JB_READ__();
    const vals = {};
    for (const fd of (s.fields || [])) if (String(fd.value || '').trim()) vals[fd.name] = String(fd.value).trim();
    return { tplId: s.tplId, tplName: s.tplName, recName: s.recName, recIdx: s.recIdx,
             records: (s.records || []).map(x => x.name), vals };
  });
}
const sleep = ms => new Promise(r => setTimeout(r, ms));

try {
  await page.goto(BASE + '/', { waitUntil: 'networkidle2', timeout: 30000 });
  await page.evaluate(() => { const x = document.querySelector('#modalOverlay [data-action="modal-close"]'); if (x) x.click(); });
  await sleep(300);

  await page.waitForSelector('button[data-view="print"]', { timeout: 15000 });
  await page.click('button[data-view="print"]');
  await page.waitForSelector('.jbp-item', { timeout: 20000 });

  const conn = await page.waitForFunction(
    () => (/已连接/.test(document.querySelector('#jbpConn')?.textContent || '') ? true : false),
    { timeout: 25000, polling: 300 }).then(() => true).catch(() => false);
  ok(conn, '编辑器握手成功（已连接）');

  /* 关掉 AI，测的是链路不是模型 */
  await page.evaluate(() => { const a = document.querySelector('#jbpAI'); if (a && a.checked) { a.checked = false; a.dispatchEvent(new Event('change', { bubbles: true })); } });
  await sleep(200);

  /* 1) 默认只列支出 */
  const dirState = await page.evaluate(() => {
    const items = [...document.querySelectorAll('.jbp-item')];
    return {
      dirSel: document.querySelector('#jbpDir')?.value,
      n: items.length,
      nonOut: items.filter(it => !it.querySelector('.jbp-amt.out')).length,
      firstDate: items[0]?.querySelector('.jbp-date')?.textContent.trim(),
    };
  });
  log('候选列表:', JSON.stringify(dirState));
  ok(dirState.dirSel === 'out', '方向筛选默认 = 支出（贷方）');
  ok(dirState.n > 0, `候选流水 ${dirState.n} 笔`);
  ok(dirState.nonOut === 0, '列表里没有收入（借方）流水');

  /* 2) 日期范围 */
  await page.evaluate(() => {
    const f = document.querySelector('#jbpFrom'), t = document.querySelector('#jbpTo');
    f.value = '2026-11-01'; f.dispatchEvent(new Event('change', { bubbles: true }));
    t.value = '2026-11-30'; t.dispatchEvent(new Event('change', { bubbles: true }));
  });
  await sleep(900);
  const ranged = await page.evaluate(() => {
    const ds = [...document.querySelectorAll('.jbp-item .jbp-date')].map(x => x.textContent.trim());
    return { n: ds.length, outOfRange: ds.filter(d => d < '2026-11-01' || d > '2026-11-30').length };
  });
  log('日期范围 2026-11-01~11-30:', JSON.stringify(ranged));
  ok(ranged.n > 0 && ranged.outOfRange === 0, '日期范围生效（列表全部落在区间内）');

  /* 选模板 */
  await page.evaluate((name) => {
    const sel = document.querySelector('#jbpTpl');
    const opt = [...sel.options].find(o => o.textContent.trim() === name);
    if (opt) { sel.value = opt.value; sel.dispatchEvent(new Event('change', { bubbles: true })); }
  }, TPL_NAME);
  await sleep(800);

  /* 用户手选的模板必须在刷新后仍保持，不应回到第一套模板。 */
  await page.reload({ waitUntil: 'networkidle2', timeout: 30000 });
  await page.waitForSelector('.jbp-item', { timeout: 20000 });
  await page.waitForFunction(
    () => /已连接/.test(document.querySelector('#jbpConn')?.textContent || ''),
    { timeout: 20000, polling: 300 }).catch(() => {});
  const afterReloadTpl = await page.$eval('#jbpTpl', el => el.selectedOptions[0]?.textContent.trim() || '');
  ok(afterReloadTpl === TPL_NAME, `刷新后仍保持模板 = ${TPL_NAME}（读到 ${afterReloadTpl}）`);

  const before = await snap();
  ok(!!before && before.tplName === TPL_NAME, `当前模板 = ${TPL_NAME}（读到 ${before && before.tplName}）`);
  log('改动前记录:', before.records.length, '当前:', before.recName);
  const beforeCount = before.records.length;
  const beforeNames = before.records.slice();

  /* 3) 点一条支出流水 */
  const first = await page.evaluate(() => {
    const it = document.querySelector('.jbp-item');
    return it ? { id: +it.dataset.id, text: it.querySelector('.jbp-it2').textContent.trim() } : null;
  });
  log(`点的流水 #${first.id} · 列表显示「${first.text}」`);

  await page.click('.jbp-item');
  await page.waitForFunction(() => document.querySelector('#jbpSaveBtn')?.classList.contains('dirty'), { timeout: 20000, polling: 200 })
    .catch(() => log('  !! 没等到「未保存」状态'));

  await sleep(500);
  const afterClick = await snap();
  log('点完:', JSON.stringify({ n: afterClick.records.length, cur: afterClick.recName, vals: afterClick.vals }));
  const memo = String(afterClick.vals['存根·摘要'] || '').trim();
  ok(afterClick.records.length === beforeCount + 1, `新建了一条记录（${beforeCount} → ${afterClick.records.length}）`);
  ok(!!memo && memo.startsWith(afterClick.recName.replace(/…$/, '')), `记录名取自摘要：「${afterClick.recName}」`);
  ok(beforeNames.every((n, i) => afterClick.records[i] === n), '原有记录（含记录 12）一条没被改名');
  ok(Object.keys(afterClick.vals).length > 0, '票面确实填上了值');

  const hint = await page.evaluate(() => document.querySelector('#jbpSaveHint')?.textContent.trim());
  log('保存提示:', hint);
  ok(/未保存/.test(hint || ''), '提示条明确说「未保存」');

  /* 4) 没点保存 → 服务端不该有这条 */
  const srv1 = await serverTpl(afterClick.tplId);
  ok(srv1 && srv1.records.length === beforeCount, `服务端模板仍是 ${beforeCount} 条（没点保存就不落盘）`);
  ok(srv1 && srv1.records[beforeCount - 1] && srv1.records[beforeCount - 1].name === beforeNames[beforeCount - 1],
     '服务端上「记录 12」内容没被改写');

  await page.screenshot({ path: SHOT });

  /* 5) 点保存 */
  await page.click('#jbpSaveBtn');
  await page.waitForFunction(() => !document.querySelector('#jbpSaveBtn')?.classList.contains('dirty'), { timeout: 20000, polling: 200 })
    .catch(() => log('  !! 保存后未保存状态没清掉'));
  await sleep(1200);
  const srv2 = await serverTpl(afterClick.tplId);
  log('保存后服务端:', srv2 && srv2.records.length, '条，最后一条:', srv2 && srv2.records[srv2.records.length - 1]?.name);
  ok(srv2 && srv2.records.length === beforeCount + 1, `服务端多出这条记录（${beforeCount} → ${srv2 && srv2.records.length}）`);
  ok(srv2 && srv2.records[srv2.records.length - 1].name === afterClick.recName, '服务端记录名与票面对得上');
  const lastVals = srv2 ? (srv2.records[srv2.records.length - 1].values || {}) : {};
  ok(Object.keys(lastVals).length > 0, '服务端这条记录带着填好的值');
  const hint2 = await page.evaluate(() => document.querySelector('#jbpSaveHint')?.textContent.trim());
  ok(/已保存/.test(hint2 || ''), `保存后提示「${hint2}」`);

  /* 6) 再点一条、不保存 → 只多一条草稿（已保存的那条保留） */
  const items = await page.$$('.jbp-item');
  if (items.length > 1) {
    await items[1].click();
    await page.waitForFunction(() => document.querySelector('#jbpSaveBtn')?.classList.contains('dirty'), { timeout: 20000, polling: 200 })
      .catch(() => {});
    await sleep(600);
    const after2 = await snap();
    const srv3 = await serverTpl(afterClick.tplId);
    log('第二次点击后:', JSON.stringify({ n: after2.records.length, cur: after2.recName }), '服务端', srv3 && srv3.records.length);
    ok(after2.records.length === beforeCount + 2, `只多一条草稿（${beforeCount + 1} → ${after2.records.length}）`);
    ok(srv3 && srv3.records.length === beforeCount + 1, '服务端仍是已保存的那份，没被新草稿污染');
    ok(after2.records[beforeCount] === afterClick.recName, '上一张已保存的票据还在原位');
    ok(after2.recName !== afterClick.recName, '当前票面换成了新那笔的摘要');

    /* 再点第三条：草稿必须被替换，不能越点越多 */
    if (items.length > 2) {
      await items[2].click();
      await sleep(800);
      const after3 = await snap();
      ok(after3.records.length === beforeCount + 2, `连点几条草稿只有一条（${after3.records.length} 条）`);
    }
  } else {
    log('  （列表只有一条，跳过替换检查）');
  }

} catch (e) {
  pass = false;
  fails.push(String(e && e.stack || e));
  log('异常:\n' + (e && e.stack || e));
} finally {
  await browser.close();
}

const bad = pageErrors.filter(s => !/favicon/i.test(s));
if (bad.length) { pass = false; log('\n页面报错:\n' + bad.join('\n')); }
log('\n结果: ' + (pass ? 'PASS ✅' : 'FAIL ❌ ' + fails.length + ' 项'));
process.exit(pass ? 0 : 1);
