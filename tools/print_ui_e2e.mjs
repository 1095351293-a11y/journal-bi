/* 页面级回归：真浏览器（本机 Edge headless）点一遍「票据打印 → 点流水」，
   看 过程记录 有没有出字、右侧 iframe 票面有没有值。
   2026-12-04 用户反馈「点流水不显示 AI 过程，也没有可打印效果」，桥层测试抓不到这一层，故加。

   用法：先起服务（NO_BROWSER=1 python app.py），然后
     cd tools && npm i && npm run test:ui
*/
import fs from 'node:fs';
import { fileURLToPath } from 'node:url';
import puppeteer from 'puppeteer-core';

const BASE = process.env.JB_BASE || 'http://127.0.0.1:8765';
const EDGE = process.env.JB_EDGE || 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe';
const SHOT_FS = fileURLToPath(new URL('./_ui_shot.png', import.meta.url));

const browser = await puppeteer.launch({
  executablePath: EDGE,
  headless: 'new',
  args: ['--no-sandbox', '--disable-dev-shm-usage', '--window-size=1500,950'],
  defaultViewport: { width: 1500, height: 950 },
});
const page = await browser.newPage();
const logs = [];
page.on('console', m => logs.push(`[${m.type()}] ${m.text()}`));
page.on('pageerror', e => logs.push(`[pageerror] ${e.message}`));
page.on('requestfailed', r => logs.push(`[reqfail] ${r.url()} ${r.failure()?.errorText}`));

const fatal = [];
let pass = true;

try {
  await page.goto(BASE + '/', { waitUntil: 'networkidle2', timeout: 30000 });

  /* 首页可能自动弹「待办提醒」，先关掉，否则遮罩挡住所有点击 */
  await page.evaluate(() => {
    const x = document.querySelector('#modalOverlay [data-action="modal-close"]');
    if (x) x.click();
  });
  await new Promise(r => setTimeout(r, 300));

  /* 进票据打印 */
  await page.waitForSelector('button[data-view="print"]', { timeout: 15000 });
  await page.click('button[data-view="print"]');

  /* 候选流水列表出来 */
  await page.waitForSelector('.jbp-item', { timeout: 20000 });

  /* 等编辑器握手 */
  const conn = await page.waitForFunction(
    () => {
      const c = document.querySelector('#jbpConn');
      return c && c.textContent.includes('已连接') ? c.textContent : false;
    },
    { timeout: 20000, polling: 300 }
  ).then(h => h.jsonValue()).catch(() => null);
  console.log('连接状态:', conn || '（未握手）');
  if (!conn) pass = false;

  /* 点第一笔流水 */
  const first = await page.$('.jbp-item');
  const t0 = Date.now();
  await first.click();

  /* 过程记录第一行应立刻出现（选中流水…） */
  const firstLine = await page.waitForFunction(
    () => {
      const l = document.querySelector('#jbpLog');
      return l && l.textContent.trim().length > 0 ? l.textContent.trim().split('\n')[0] : false;
    },
    { timeout: 5000, polling: 100 }
  ).then(h => h.jsonValue()).catch(() => null);
  console.log(`过程记录 ${Date.now() - t0}ms:`, firstLine ? '有输出' : '空 ❌');
  if (!firstLine) pass = false;

  /* 等桥把值真正落到票面（过程记录会写「票面已填 N 栏」或「填票失败」） */
  await page.waitForFunction(
    () => /票面已填|填票失败/.test(document.querySelector('#jbpLog')?.textContent || ''),
    { timeout: 30000, polling: 100 }
  ).catch(() => console.log('!! 没等到「票面已填」'));

  /* 票面是否被写入：读 iframe 里的字段值 */
  const filled = await page.evaluate(async () => {
    const f = document.querySelector('#jbpFrame');
    if (!f || !f.contentWindow) return { err: '没拿到 iframe' };
    const w = f.contentWindow;
    try {
      const snap = w.__JB_READ__ ? w.__JB_READ__() : null;
      if (!snap) return { err: '编辑器的 __JB_READ__ 不存在' };
      const vals = {};
      for (const fd of (snap.fields || [])) {
        const v = String(fd.value == null ? '' : fd.value).trim();
        if (v) vals[fd.name || fd.id] = v;
      }
      /* 票面可视区里真显示出来的文字，防止「值有、画布没画」 */
      const vis = (f.contentDocument.body.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 300);
      return { tplId: snap.tplId, tplName: snap.tplName, vals, n: Object.keys(vals).length, vis };
    } catch (e) { return { err: String(e && e.message || e) }; }
  }, {});
  console.log('票面:', JSON.stringify(filled, null, 0));
  if (!filled || !filled.n) pass = false;

  /* 左侧草稿：方向必须跟流水一致（借方=收入，贷方=支出），按钮必须看得见 */
  const draft = await page.evaluate(() => {
    const g = k => document.querySelector(`[data-jbp="${k}"]`)?.value;
    const btn = document.querySelector('#jbpWriteBtn');
    const r = btn ? btn.getBoundingClientRect() : null;
    const inView = r ? (r.top >= 0 && r.bottom <= innerHeight + 1 && r.width > 0) : false;
    return { dir: g('dir'), amount: g('amount'), party: g('party'),
             date: g('date'), writeBtn可见: inView, btnText: btn ? btn.textContent.trim() : null };
  }, {});
  console.log('草稿:', JSON.stringify(draft));
  /* #2876 是「付电费」（贷方），方向应为 out=支出 */
  if (draft.dir !== 'out') { pass = false; console.log('!! 方向反了：付出应显示「支出」'); }
  if (!draft.writeBtn可见) { pass = false; console.log('!! 「写入流水」按钮不在可视区'); }

  /* 等 AI 复核那行（最多 70 秒，不阻塞判断结果） */
  const aiLine = await page.waitForFunction(
    () => {
      const t = document.querySelector('#jbpLog')?.textContent || '';
      return /AI\s*(改用|认同|没给出结果|超时|出错)/.test(t) ? t : false;
    },
    { timeout: 70000, polling: 500 }
  ).then(h => h.jsonValue()).catch(() => null);
  console.log('过程记录全文:\n' + (aiLine || '(没等到 AI 结论行)').split(/(?=\d{2}:\d{2}:\d{2})/).filter(Boolean).map(s => '  ' + s.trim()).join('\n'));

  await page.screenshot({ path: SHOT_FS, fullPage: false });
  console.log('截图:', SHOT_FS);
} catch (e) {
  pass = false;
  fatal.push(String(e && e.stack || e));
} finally {
  await browser.close();
}

const bad = logs.filter(l => /pageerror|reqfail|\[error\]/.test(l));
if (bad.length) { pass = false; console.log('\n页面报错:\n' + bad.join('\n')); }
if (fatal.length) console.log('\n异常:\n' + fatal.join('\n'));

/* 服务端若把编辑器当 404，这里也能看出来 */
try {
  const r = await fetch(BASE + '/print/editor.html');
  if (!r.ok) { pass = false; console.log('editor.html', r.status); }
} catch (e) { pass = false; console.log('取 editor.html 失败', e.message); }

console.log('\n结果: ' + (pass ? 'PASS ✅' : 'FAIL ❌'));
process.exit(pass ? 0 : 1);
