/* 从桌面版《打印模板.html》的 localStorage 导出全部模板 + 底图。
 *
 * 为什么不能直接读主 profile：Edge 开着的时候 Local Storage 被锁，
 * 而且 puppeteer 抢同一个 user-data-dir 会互相打架。所以先把
 *   User Data/{Local State} 与 Default/{Local Storage, Preferences}
 * 拷到临时目录，再用那个副本启动浏览器。
 *
 * 2026-12-04 踩过的坑：老版本写死 `.tpl/edgeprof4`（早期测试用的空 profile），
 * 读出来的是旧快照（默认支票/请款单那 6 套），导进日记账后就跟用户屏幕上的
 * 澳门支票/广发提款单对不上。导出前务必确认 idx 里的模板名是眼熟的那几个。
 *
 * 用法（在项目根目录）：
 *   node tools/dump_desk_tpl.mjs                     # 默认写到 tools/_desk_tpl
 *   node tools/dump_desk_tpl.mjs --out tools/_desk_tpl2
 *   node tools/dump_desk_tpl.mjs --profile "C:/Users/x/AppData/Local/Microsoft/Edge/User Data"
 *
 * 产出：<out>/<id>.json（bg 抽走，留 _bgFile/_bgBytes）+ <out>/<id>.jpeg + _meta.json
 * 导入：python tools/import_desk_tpl.py --src tools/_desk_tpl2
 */
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import puppeteer from 'puppeteer-core';

const EDGE = 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe';
const PAGE = 'file:///C:/Users/Lenovo/Desktop/%E6%89%93%E5%8D%B0%E6%A8%A1%E6%9D%BF/%E6%89%93%E5%8D%B0%E6%A8%A1%E6%9D%BF.html';

const argv = process.argv.slice(2);
const opt = (flag, def) => {
  const i = argv.indexOf(flag);
  return i >= 0 && argv[i + 1] ? argv[i + 1] : def;
};
const OUT = path.resolve(opt('--out', 'tools/_desk_tpl'));
const PROFILE = opt('--profile', 'C:/Users/Lenovo/AppData/Local/Microsoft/Edge/User Data');
const TEMP = path.join(os.tmpdir(), 'edgeprof_dump');

function copyProfile() {
  const ls = path.join(PROFILE, 'Default', 'Local Storage');
  if (!fs.existsSync(ls)) throw new Error('找不到浏览器 Local Storage：' + ls);
  fs.rmSync(TEMP, { recursive: true, force: true });
  fs.mkdirSync(path.join(TEMP, 'Default'), { recursive: true });
  for (const f of ['Local State']) {
    try { fs.copyFileSync(path.join(PROFILE, f), path.join(TEMP, f)); } catch (e) { /* 可缺 */ }
  }
  for (const f of ['Local Storage', 'Preferences', 'Session Storage']) {
    try {
      fs.cpSync(path.join(PROFILE, 'Default', f), path.join(TEMP, 'Default', f), { recursive: true });
    } catch (e) { /* LOCK 之类复制不了，跳过 */ }
  }
  return TEMP;
}

function saveDataUrl(v, name) {
  if (typeof v !== 'string' || !v.startsWith('data:image')) return '';
  const m = v.match(/^data:image\/(\w+);base64,(.*)$/);
  if (!m) return '';
  const ext = m[1] === 'jpeg' ? 'jpeg' : m[1];
  const fn = name + '.' + ext;
  fs.writeFileSync(path.join(OUT, fn), Buffer.from(m[2], 'base64'));
  return fn;
}

const profile = copyProfile();
const browser = await puppeteer.launch({
  executablePath: EDGE,
  headless: 'new',
  userDataDir: profile,
  args: ['--no-first-run', '--allow-file-access-from-files'],
});
const page = await browser.newPage();
await page.goto(PAGE, { waitUntil: 'domcontentloaded' }).catch(() => {});
await new Promise(r => setTimeout(r, 1500));

const items = await page.evaluate(() => {
  const idx = JSON.parse(localStorage.getItem('checkPrintTemplate_index_v2') || '[]');
  return idx.map(m => ({ id: m.id, name: m.name, raw: localStorage.getItem('checkPrintTemplate_tpl_' + m.id) }));
});

if (!items.length) {
  console.error('localStorage 里没有模板（换错 profile 了？）');
  await browser.close();
  process.exit(2);
}

fs.rmSync(OUT, { recursive: true, force: true });
fs.mkdirSync(OUT, { recursive: true });

const meta = [];
for (const it of items) {
  if (!it.raw) { console.warn('跳过空模板', it.id, it.name); continue; }
  const t = JSON.parse(it.raw);
  const bgLen = typeof t.bg === 'string' ? t.bg.length : 0;
  const bg = saveDataUrl(t.bg, t.id);
  t.bg = '';
  if (bg) t._bgFile = bg;
  /* 多页模板（汇款申请书等）第 2 页起也有底图，一并抽出来 */
  (t.extraPages || []).forEach((pg, i) => {
    const f = saveDataUrl(pg.bg, t.id + '_p' + (i + 1));
    pg.bg = '';
    if (f) pg._bgFile = f;
  });
  fs.writeFileSync(path.join(OUT, t.id + '.json'), JSON.stringify(t), 'utf8');
  meta.push({ id: t.id, name: t.name, fields: (t.fields || []).length,
              recs: (t.records || []).length, pages: (t.extraPages || []).length,
              bg, bgLen });
  console.log(`${t.id} | ${(t.name || '').padEnd(18)} | 字段 ${String((t.fields || []).length).padStart(2)} | 记录 ${String((t.records || []).length).padStart(2)} | 附加页 ${(t.extraPages || []).length} | 底图 ${bg || '(无)'}`);
}
fs.writeFileSync(path.join(OUT, '_meta.json'), JSON.stringify(meta, null, 1), 'utf8');
console.log(`\n共 ${meta.length} 套 → ${OUT}`);
console.log('下一步：python tools/import_desk_tpl.py --src ' + path.relative(process.cwd(), OUT).replace(/\\/g, '/'));

await browser.close();
