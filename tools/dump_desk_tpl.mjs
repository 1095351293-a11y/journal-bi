import fs from 'node:fs';
import puppeteer from 'puppeteer-core';
const PROF = 'C:/Users/Lenovo/Desktop/打印模板/.tpl/edgeprof4';
const url = 'file:///C:/Users/Lenovo/Desktop/打印模板/打印模板.html';
const b = await puppeteer.launch({
  executablePath: 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  headless: 'new', args: ['--no-sandbox', '--user-data-dir=' + PROF, '--allow-file-access-from-files'],
});
const p = await b.newPage();
await p.goto(url, { waitUntil: 'domcontentloaded' }).catch(() => {});
const out = await p.evaluate(() => {
  const idx = JSON.parse(localStorage.getItem('checkPrintTemplate_index_v2') || '[]');
  return idx.map(it => {
    const raw = localStorage.getItem('checkPrintTemplate_tpl_' + it.id);
    return raw ? JSON.parse(raw) : null;
  }).filter(Boolean);
});
fs.mkdirSync('_desk_tpl', { recursive: true });
for (const t of out) {
  /* 底图 base64 抽出来落盘，JSON 里留占位，方便看结构 */
  const bg = t.bg || '';
  let bgFile = '';
  if (bg.startsWith('data:image')) {
    const m = bg.match(/^data:image\/(\w+);base64,(.*)$/);
    if (m) { bgFile = `_desk_tpl/${t.id}.${m[1]}`; fs.writeFileSync(bgFile, Buffer.from(m[2], 'base64')); }
  }
  const { bg: _b, ...rest } = t;
  fs.writeFileSync(`_desk_tpl/${t.id}.json`, JSON.stringify({ ...rest, _bgFile: bgFile, _bgBytes: bg.length }, null, 1), 'utf8');
  console.log(`${t.id} | ${t.name} | 字段 ${(t.fields || []).length} | 底图 ${bgFile}`);
}
const one = out[0];
console.log('\n=== 结构样例（默认支票）===');
const { bg, ...rest } = one;
console.log(JSON.stringify({ ...rest, fields: (rest.fields || []).slice(0, 3), bg: bg.slice(0, 40) + '…' }, null, 1).slice(0, 2500));
await b.close();
