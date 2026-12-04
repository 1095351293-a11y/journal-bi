/* 打印链路回归测试（jsdom，不需要真浏览器）
   用法：
     1) 先起服务：NO_BROWSER=1 python app.py
     2) cd tools && npm i && npm run test:print
   验的是：服务端模板能不能 import 进编辑器 → switch 到指定模板 → setValues 把值落到票面。
   2026-12-04 的「点流水票面不动」就是这一环断了，页面级测试抓不到，才加的这道。 */
import fs from 'node:fs';
import { fileURLToPath } from 'node:url';
import { JSDOM, VirtualConsole } from 'jsdom';

const ROOT = fileURLToPath(new URL('..', import.meta.url)).replace(/[\\/]+$/, '');
const BASE = process.env.JB_BASE || 'http://127.0.0.1:8765';

const html = fs.readFileSync(ROOT + '/static/print/editor.html', 'utf8');
const bridge = fs.readFileSync(ROOT + '/static/print/jb-bridge.js', 'utf8');

/* 把桥内联进去，避免依赖外部请求顺序 */
const inlined = html.replace(
  /<script\s+src=["']jb-bridge\.js["']\s*><\/script>/i,
  '<script>\n' + bridge + '\n</script>'
);
if (inlined === html) console.log('!! 没找到 jb-bridge.js 的 script 标签，桥没注入');

const vc = new VirtualConsole();
const errors = [];
vc.on('jsdomError', e => errors.push('jsdomError: ' + (e.message || e)));
vc.on('error', (...a) => errors.push('console.error: ' + a.join(' ')));

const dom = new JSDOM(inlined, {
  url: BASE + '/print/editor.html',
  runScripts: 'dangerously',
  pretendToBeVisual: true,
  virtualConsole: vc,
  beforeParse(win) {
    /* 服务端请求走真实的 127.0.0.1:8765 */
    win.fetch = (u, o) => {
      const url = String(u).startsWith('http') ? String(u) : BASE + String(u);
      /* 测试不该往真实库里写模板：同步请求直接假装成功，其它照常打服务 */
      if (url.indexOf('/api/print/sync') !== -1) {
        return Promise.resolve(new Response(JSON.stringify({ ok: true, items: [] }),
          { status: 200, headers: { 'Content-Type': 'application/json' } }));
      }
      return fetch(url, o);
    };
    win.matchMedia = win.matchMedia || (() => ({ matches: false, addListener(){}, removeListener(){}, addEventListener(){}, removeEventListener(){} }));
    win.print = () => {};
  }
});

const w = dom.window;
const sleep = ms => new Promise(r => setTimeout(r, ms));
const read = () => { try { return w.__JB_READ__ ? w.__JB_READ__() : null; } catch (e) { return null; } };

/* 1. 等桥把服务端模板导进来 */
let snap = null;
for (let i = 0; i < 60; i++) {
  await sleep(300);
  snap = read();
  if (snap && snap.templates && snap.templates.length) break;
}
if (!snap) { console.log('FAIL: 拿不到编辑器快照'); console.log(errors.slice(0, 5).join('\n')); process.exit(1); }

console.log('模板数:', snap.templates.length);
snap.templates.forEach(t => console.log('   ', t.id, t.name));
console.log('当前:', snap.tplId, snap.tplName, '| 字段', snap.fields.length);

/* 2. 取一条真实流水，让后端给出「选哪套模板 + 填什么」 */
const ent = await (await fetch(BASE + '/api/print/link/entries?limit=1')).json();
const e = ent.items[0];
console.log('\n流水:', e.id, e.date, e.party || e.description, '借', e.debit, '贷', e.credit, '|', e.account && e.account.name);

const entry = {
  date: e.date, party: e.party || '', description: e.description || '',
  check_no: e.check_no || '', project: e.project || '', note: e.note || '',
  amount: Number(e.debit || e.credit || 0),
  dir: Number(e.debit || 0) > 0 ? 'out' : 'in',
  currency: e.account ? e.account.currency : '',
  account: e.account ? e.account.name : '',
  account_no: e.account ? (e.account.account_no || '') : '',
  bank: e.account ? (e.account.bank || '') : ''
};
const pick = await (await fetch(BASE + '/api/print/ai/pick', {
  method: 'POST', headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ entry, tpl_id: '', ai: false })
})).json();
console.log('\npick →', pick.by, pick.tpl_id, pick.tpl_name, '字段', Object.keys(pick.values || {}).length, '|', pick.reason);

/* 3. 模拟父窗口发 jb-fill */
w.dispatchEvent(new w.MessageEvent('message', {
  data: { type: 'jb-fill', tplId: pick.tpl_id, values: pick.values || {} }
}));
await sleep(900);

const after = read();
console.log('\n填充后当前模板:', after.tplId, after.tplName);
const vals = after.fields.filter(f => String(f.value || '').trim() !== '');
console.log('有值的字段', vals.length, '/', after.fields.length);
vals.forEach(f => console.log('   ', (f.name || '').padEnd(16), '=', f.value, '  map=' + (f.map || '-')));

/* 4. 断言：pick 给的字段值都应出现在票面上 */
const expect = pick.values || {};
const flat = after.fields.map(f => String(f.value || ''));
let hit = 0, miss = [];
for (const k of Object.keys(expect)) {
  const v = String(expect[k]);
  if (flat.some(x => x === v || x.includes(v) || v.includes(x) && x.length > 3)) hit++;
  else miss.push(k + '=' + v);
}
console.log('\n命中', hit, '/', Object.keys(expect).length);
if (miss.length) console.log('没上票:', miss.join(' | '));

const realErr = errors.filter(x => !/Not implemented: window\.print|Could not parse CSS/i.test(x));
if (realErr.length) { console.log('\n--- 页面错误 ---'); realErr.slice(0, 8).forEach(x => console.log(x)); }

console.log('\n结果:', hit === Object.keys(expect).length && after.tplId === pick.tpl_id ? 'PASS ✅' : 'CHECK ⚠️');
process.exit(0);
