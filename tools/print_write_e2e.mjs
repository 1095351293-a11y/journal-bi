/* 写入账「确认层」回归（真浏览器，只打隔离实例 8766）
   验四件事：
     1. 点「写入流水」不会立刻写库，先弹确认层
     2. 确认层里的字段是可改的（账户/日期/方向/金额/收款人/摘要/票号）
     3. 改完点确认，写进库的是**改后**的值
     4. 有疑似重复时，候选会被摆出来

   用法：
     JOURNAL_DATA_DIR=<临时副本> JOURNAL_PORT=8766 NO_BROWSER=1 python app.py
     cd tools && node print_write_e2e.mjs       # 默认连 8766
*/
import puppeteer from 'puppeteer-core';
import { fileURLToPath } from 'node:url';

const BASE = process.env.JB_BASE || 'http://127.0.0.1:8766';
const EDGE = process.env.JB_EDGE || 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe';
const SHOT = fileURLToPath(new URL('./_write_shot.png', import.meta.url));

/* 硬闸门：这个脚本会真的往库里写流水（金额 987654.32、摘要带「确认层」）。
   默认端口就是正式库，一旦有人把 JB_BASE 指过去就会污染真账。
   所以只要目标不是隔离端口，就必须显式带 JB_ALLOW_REAL=1 才肯跑。 */
const _port = (() => { try { return new URL(BASE).port || '80'; } catch { return ''; } })();
const SAFE_PORTS = ['8766', '8767', '8768', '8769'];
if (!SAFE_PORTS.includes(_port) && process.env.JB_ALLOW_REAL !== '1') {
  console.error(`\n拒绝执行：目标 ${BASE} 看起来不是隔离实例。`);
  console.error(`本脚本会写入真实流水（987654.32 / 确认层测试），不能打正式库。`);
  console.error(`  · 正常用法：JOURNAL_DATA_DIR=<副本> JOURNAL_PORT=8766 NO_BROWSER=1 python app.py`);
  console.error(`  · 确实要打这个地址，加 JB_ALLOW_REAL=1\n`);
  process.exit(2);
}

const dbFile = process.env.JB_DB || '';
let pass = true;
const say = (ok, msg) => { console.log(`${ok ? '  ✓' : '  ✗'} ${msg}`); if (!ok) pass = false; };

const browser = await puppeteer.launch({
  executablePath: EDGE, headless: 'new',
  args: ['--no-sandbox', '--window-size=1500,950'],
  defaultViewport: { width: 1500, height: 950 },
});
const page = await browser.newPage();
const errs = [];
page.on('pageerror', e => errs.push(e.message));

try {
  await page.goto(BASE + '/', { waitUntil: 'networkidle2', timeout: 30000 });
  await page.evaluate(() => document.querySelector('#modalOverlay [data-action="modal-close"]')?.click());
  await new Promise(r => setTimeout(r, 300));
  await page.click('button[data-view="print"]');
  await page.waitForSelector('.jbp-item', { timeout: 20000 });
  await page.waitForFunction(() => /已连接/.test(document.querySelector('#jbpConn')?.textContent || ''),
    { timeout: 20000, polling: 300 });

  /* 回到「新增」：先点一笔流水让它带上草稿，再重置清掉来源 */
  await (await page.$('.jbp-item')).click();
  await new Promise(r => setTimeout(r, 800));
  await page.click('[data-act="jbp-reset"]');
  await new Promise(r => setTimeout(r, 600));

  /* 手填一笔唯一金额，便于事后在库里认出来 */
  const uniq = 987654.32;
  await page.evaluate((amt) => {
    const set = (k, v) => {
      const el = document.querySelector(`[data-jbp="${k}"]`);
      if (!el) return;
      el.value = v;
      el.dispatchEvent(new Event('change', { bubbles: true }));
    };
    set('date', '2026-12-04');
    set('dir', 'out');
    set('amount', String(amt));
    set('party', '确认层测试收款人');
    set('description', '确认层测试：这行只该以改后的金额入账');
    set('check_no', '');
  }, uniq);
  await new Promise(r => setTimeout(r, 300));

  const wrote = [];
  page.on('request', req => { if (req.method() === 'POST' && /\/api\/entries$/.test(req.url())) wrote.push(req.url()); });

  await page.click('#jbpWriteBtn');
  /* 1. 必须先出确认层，且此刻还没发出写库请求 */
  await page.waitForSelector('#modalBox .jbc-form', { timeout: 8000 });
  say(true, '点「写入流水」先弹确认层');
  say(wrote.length === 0, '确认之前没有发出写库请求');

  /* 2. 字段可改 */
  const fields = await page.evaluate(() => {
    const g = k => document.querySelector(`#modalBox [data-jbf="${k}"]`);
    return ['account_id', 'date', 'dir', 'amount', 'party', 'description', 'check_no']
      .map(k => ({ k, ok: !!g(k), v: g(k) ? g(k).value : '' }));
  });
  const missing = fields.filter(f => !f.ok).map(f => f.k);
  say(missing.length === 0, '确认层里 7 个字段都可改' + (missing.length ? '（缺 ' + missing.join(',') + '）' : ''));

  /* 3. 在确认层里改金额和摘要，确认后库里应是改后的值 */
  const newAmt = 123456.78;
  await page.evaluate((amt) => {
    const a = document.querySelector('#modalBox [data-jbf="amount"]');
    a.value = String(amt);
    a.dispatchEvent(new Event('input', { bubbles: true }));
    const d = document.querySelector('#modalBox [data-jbf="description"]');
    d.value = '确认层里改过的摘要';
    d.dispatchEvent(new Event('input', { bubbles: true }));
  }, newAmt);
  await page.screenshot({ path: SHOT });
  await page.click('#modalBox [data-jbc="ok"]');

  /* 等写库请求 */
  for (let i = 0; i < 40 && wrote.length === 0; i++) await new Promise(r => setTimeout(r, 250));
  say(wrote.length > 0, '确认后才发出写库请求');

  /* 4. 库里核对：GET /api/entries 必须给 account_id，用刚写入那笔的账户 */
  await new Promise(r => setTimeout(r, 1200));
  const got = await page.evaluate(async (amt) => {
    const rd = await fetch('/api/print/link/entries?limit=60');
    const list = (await rd.json()).items || [];
    const hit = list.find(x => Math.abs((+x.debit || +x.credit || 0) - amt) < 0.01
      && /确认层/.test((x.description || '') + (x.party || '')));
    if (!hit) return { hit: null, all: [] };
    const re = await fetch('/api/entries?account_id=' + hit.account_id);
    const full = (await re.json()).entries || [];
    return { hit: full.find(x => x.id === hit.id) || hit, all: full.slice(-5) };
  }, newAmt);
  const hit = got.hit;
  say(!!hit, `库里有改后金额 ${newAmt} 的那笔` + (hit ? `（#${hit.id}）` : ''));
  if (hit) {
    say(/改过的摘要/.test(hit.description || ''), '摘要也是确认层里改过的那句');
    say((+hit.credit || 0) > 0, '方向仍记在贷方（支出）');
  }
  const old = (got.all || []).find(x => Math.abs((+x.debit || +x.credit || 0) - uniq) < 0.01);
  say(!old, '没把确认前的旧金额也写进去');

  /* 5. 疑似重复：同样的内容再写一次，确认层必须先报警再让人决定 */
  await page.click('[data-act="jbp-reset"]');
  await new Promise(r => setTimeout(r, 600));
  await page.evaluate((amt) => {
    const set = (k, v) => {
      const el = document.querySelector(`[data-jbp="${k}"]`);
      if (!el) return;
      el.value = v;
      el.dispatchEvent(new Event('change', { bubbles: true }));
    };
    set('date', '2026-12-04');
    set('dir', 'out');
    set('amount', String(amt));
    set('party', '确认层测试收款人');
    set('description', '确认层里改过的摘要');
  }, newAmt);
  await new Promise(r => setTimeout(r, 300));
  await page.click('#jbpWriteBtn');
  await page.waitForSelector('#modalBox .jbc-form', { timeout: 8000 });
  const dup = await page.evaluate(() => ({
    n: document.querySelectorAll('#modalBox .jbc-hit').length,
    t: (document.querySelector('#modalBox .jbc-dup-t') || {}).textContent || '',
    extra: !!document.querySelector('#modalBox [data-jbc="extra"]'),
  }));
  say(dup.n > 0, '重复内容会提示疑似' + (dup.n ? `（${dup.n} 条：${dup.t.trim()}）` : ''));
  say(dup.extra, '给了「改为更新那条已有的」这条路');
  await page.click('#modalBox [data-jbc="cancel"]');
} catch (e) {
  say(false, '异常：' + (e.message || e));
} finally {
  await browser.close();
}
if (errs.length) { console.log('页面报错:', errs.slice(0, 3)); pass = false; }
console.log('\n结果: ' + (pass ? 'PASS ✅' : 'FAIL ❌'));
process.exit(pass ? 0 : 1);
