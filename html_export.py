# -*- coding: utf-8 -*-
"""单文件 HTML 账页导出（阉割版：只看流水，可切公司 / 改日期 / 勾账户 / 打印）。

与 Excel 账页同构：月 | 日 | 摘要 + 每账户一组「收入 | 支出 | 余额」，
期初余额作首行、余额逐行累计、跨年插年份分隔、末尾本期合计。
全部数据内嵌在 HTML 里，不依赖网络与后端，双击即可打开、可直接转发。
"""
import json


def _esc(s):
    return (str(s or '').replace('&', '&amp;').replace('<', '&lt;')
            .replace('>', '&gt;').replace('"', '&quot;'))


TPL = r'''<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__</title>
<style>
*{box-sizing:border-box}
body{margin:0;background:#eef2f7;color:#1f2937;
     font-family:"Microsoft YaHei","PingFang SC",system-ui,sans-serif}
.bar{position:sticky;top:0;z-index:20;background:#fff;border-bottom:1px solid #d7e0ec;
     padding:10px 18px;display:flex;align-items:center;gap:14px;flex-wrap:wrap;
     box-shadow:0 2px 8px rgba(15,35,70,.06)}
.bar .ttl{font-size:16px;font-weight:700;color:#1f4e79}
.bar .ttl small{font-weight:400;color:#94a3b8;font-size:12px;margin-left:8px}
.bar .sp{flex:1}
.bar label{font-size:12px;color:#64748b;display:inline-flex;align-items:center;gap:5px}
select,input[type=date]{font:inherit;font-size:13px;padding:4px 6px;border:1px solid #cbd5e1;
     border-radius:6px;background:#fff;color:#1f2937;max-width:320px}
button{font:inherit;font-size:13px;padding:5px 13px;border:1px solid #1f4e79;border-radius:6px;
     background:#1f4e79;color:#fff;cursor:pointer}
button:hover{opacity:.9}
.chips{padding:10px 18px 0;display:flex;gap:8px;flex-wrap:wrap}
.chips label{display:inline-flex;align-items:center;gap:5px;font-size:12px;color:#334155;
     background:#fff;border:1px solid #d7e0ec;border-radius:999px;padding:3px 10px;cursor:pointer}
.chips label.on{border-color:#1f4e79;color:#1f4e79;background:#eaf1f8}
.meta{padding:8px 18px 10px;font-size:12px;color:#64748b}
.wrap{padding:0 18px 24px;overflow:auto}
table{border-collapse:collapse;background:#fff;font-size:12px;
      box-shadow:0 1px 3px rgba(15,35,70,.08)}
th,td{border:1px solid #c9d3e0;padding:4px 8px;white-space:nowrap}
thead th{background:#1f4e79;color:#fff;font-weight:700;text-align:center;vertical-align:middle}
thead th.acc{font-weight:600;font-size:11.5px;line-height:1.3}
td.c{text-align:center;color:#475569}
td.d{white-space:normal;min-width:220px;max-width:460px;line-height:1.45}
td.n{text-align:right;font-variant-numeric:tabular-nums}
td.mute{color:#cbd5e1}
.sub{color:#94a3b8;font-size:11px;display:block;margin-top:1px}
tr.open td{background:#fff8e1;color:#7f6000;font-weight:700}
tr.yr td{background:#f1f5f9;color:#475569;font-weight:700;letter-spacing:.5px}
tr.tot td{background:#eaf1f8;color:#1f4e79;font-weight:700}
.g{color:#0a7d5a}
.r{color:#c0392b}
.empty{padding:36px 18px;text-align:center;color:#94a3b8;font-size:13px}
.foot{padding:0 18px 26px;font-size:11px;color:#94a3b8}
@media print{
  @page{size:A3 landscape;margin:8mm}
  body{background:#fff}
  .bar,.chips,.foot,.empty{display:none!important}
  .wrap{padding:0;overflow:visible}
  table{box-shadow:none;font-size:8.5pt;width:100%}
  th,td{padding:2px 4px}
  thead th.acc{white-space:normal;word-break:break-all;max-width:92pt;line-height:1.2}
  td.d{min-width:0;max-width:none;width:32%}
  thead{display:table-header-group}
  tr{page-break-inside:avoid}
}
</style>
</head>
<body>
<div class="bar">
  <div class="ttl">__TITLE__<small>银行日记账 · 只读</small></div>
  <div class="sp"></div>
  <label>公司 <select id="co"></select></label>
  <label>从 <input type="date" id="frm"></label>
  <label>到 <input type="date" id="to"></label>
  <button id="pr">🖨 打印 / 存 PDF</button>
</div>
<div class="chips" id="chips"></div>
<div class="meta" id="meta"></div>
<div class="wrap"><table id="tbl"></table></div>
<div class="foot">由「银行日记账 BI 系统」导出 · __GEN__ · 口径：只含银行已入账流水（未兑现 / 未到账不显示），金额为原币</div>
<script>
const DATA = __DATA__;
const $ = s => document.querySelector(s);
const r2 = n => Math.round((n || 0) * 100) / 100;
const fmt = n => (n === null || n === undefined || n === '') ? ''
  : Number(n).toLocaleString('zh-CN', {minimumFractionDigits: 2, maximumFractionDigits: 2});
const esc = s => String(s == null ? '' : s)
  .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

const st = {
  cid: DATA.companies.length ? DATA.companies[0].id : null,
  frm: DATA.from || '',
  to: DATA.to || '',
  off: new Set()
};

const curComp = () => DATA.companies.find(c => c.id === st.cid) || {accounts: []};
const curAccs = () => (curComp().accounts || []).filter(a => !st.off.has(a.id));

function openOf(a) {
  let b = a.opening || 0;
  if (st.frm) for (const e of a.entries) {
    if (e.date < st.frm) b += (e.debit || 0) - (e.credit || 0);
  }
  return r2(b);
}

function render() {
  const co = $('#co');
  if (co.options.length !== DATA.companies.length) {
    co.innerHTML = DATA.companies.map(c =>
      `<option value="${c.id}">${esc(c.name)}</option>`).join('');
  }
  co.value = st.cid;

  const all = curComp().accounts || [];
  $('#chips').innerHTML = all.map(a =>
    `<label class="${st.off.has(a.id) ? '' : 'on'}">
       <input type="checkbox" data-aid="${a.id}" ${st.off.has(a.id) ? '' : 'checked'}>
       ${esc(a.name)}</label>`).join('');

  const list = curAccs();
  const tbl = $('#tbl');
  if (!list.length) {
    tbl.innerHTML = '';
    $('#meta').textContent = '请至少勾选一个账户';
    return;
  }

  const days = new Map();
  let n = 0;
  for (const a of list) {
    for (const e of a.entries) {
      if (st.frm && e.date < st.frm) continue;
      if (st.to && e.date > st.to) continue;
      if (!days.has(e.date)) days.set(e.date, []);
      days.get(e.date).push([a, e]);
      n++;
    }
  }
  const keys = [...days.keys()].sort();
  const from = st.frm || keys[0] || '';
  const to = st.to || keys[keys.length - 1] || '';
  const yr = (from && to && from.slice(0, 4) !== to.slice(0, 4))
    ? `${from.slice(0, 4)}-${to.slice(0, 4)}` : (from || to || '').slice(0, 4);
  $('#meta').textContent =
    `${list.length} 个账户 · 期间 ${from || '全部'} ~ ${to || '全部'} · 共 ${n} 笔`;

  let h = `<thead><tr><th colspan="2">${yr}</th><th rowspan="2">摘要</th>`;
  for (const a of list) {
    const lab = a.no ? `账号：${esc(a.no)}` : esc(a.name);
    const tail = (a.no && a.currency)
      ? `（${esc(a.currency)}${a.bank ? '·' + esc(a.bank) : ''}）` : '';
    h += `<th colspan="3" class="acc">${lab}${tail}</th>`;
  }
  h += '</tr><tr><th>月</th><th>日</th>';
  for (let i = 0; i < list.length; i++) h += '<th>收入</th><th>支出</th><th>余额</th>';
  h += '</tr></thead>';

  const bal = {}, tot = {};
  for (const a of list) { bal[a.id] = openOf(a); tot[a.id] = {din: 0, dout: 0}; }

  let b = '<tbody>';
  b += '<tr class="open"><td class="c"></td><td class="c"></td><td>期初余额</td>';
  for (const a of list) b += `<td></td><td></td><td class="n">${fmt(bal[a.id])}</td>`;
  b += '</tr>';

  let curY = null;
  for (const d of keys) {
    const y = d.slice(0, 4);
    if (curY && y !== curY) {
      b += `<tr class="yr"><td colspan="${3 + 3 * list.length}">${y} 年</td></tr>`;
    }
    curY = y;
    for (const [a, e] of days.get(d)) {
      const din = e.debit || 0, dout = e.credit || 0;
      bal[a.id] = r2(bal[a.id] + din - dout);
      tot[a.id].din += din;
      tot[a.id].dout += dout;

      let desc = esc(e.desc || '');
      if (e.party && desc.indexOf(esc(e.party)) < 0) {
        desc = desc ? desc + '｜' + esc(e.party) : esc(e.party);
      }
      const sub = [];
      if (e.check && desc.indexOf(esc(e.check)) < 0) sub.push('票号 ' + esc(e.check));
      if (e.note && desc.indexOf(esc(e.note)) < 0) sub.push(esc(e.note));

      b += `<tr><td class="c">${+d.slice(5, 7)}</td><td class="c">${+d.slice(8, 10)}</td>`;
      b += `<td class="d">${desc || '<span class="mute">—</span>'}`
        + (sub.length ? `<span class="sub">${sub.join('；')}</span>` : '') + '</td>';
      for (const a2 of list) {
        const self = a2.id === a.id;
        b += `<td class="n g">${self && din ? fmt(din) : ''}</td>`;
        b += `<td class="n r">${self && dout ? fmt(dout) : ''}</td>`;
        b += `<td class="n">${fmt(bal[a2.id])}</td>`;
      }
      b += '</tr>';
    }
  }

  if (keys.length) {
    b += '<tr class="tot"><td class="c"></td><td class="c"></td><td>本期合计</td>';
    for (const a of list) {
      b += `<td class="n">${fmt(tot[a.id].din)}</td>`
        + `<td class="n">${fmt(tot[a.id].dout)}</td>`
        + `<td class="n">${fmt(bal[a.id])}</td>`;
    }
    b += '</tr>';
  }
  b += '</tbody>';
  tbl.innerHTML = h + b;
}

$('#frm').value = st.frm;
$('#to').value = st.to;
$('#co').addEventListener('change', ev => {
  st.cid = +ev.target.value;
  st.off.clear();
  render();
});
$('#frm').addEventListener('change', ev => { st.frm = ev.target.value; render(); });
$('#to').addEventListener('change', ev => { st.to = ev.target.value; render(); });
$('#chips').addEventListener('change', ev => {
  const id = +ev.target.dataset.aid;
  if (!id) return;
  if (ev.target.checked) st.off.delete(id); else st.off.add(id);
  render();
});
$('#pr').addEventListener('click', () => window.print());
render();
</script>
</body>
</html>'''


def build_html(companies, title, frm='', to='', generated=''):
    """companies: [{id,name,accounts:[{id,name,no,bank,currency,opening,entries:[...]}]}]"""
    payload = json.dumps({
        'from': frm, 'to': to, 'companies': companies,
    }, ensure_ascii=False, separators=(',', ':'))
    # 防止数据里出现 </script> 截断脚本
    payload = payload.replace('</', '<\\/')
    return (TPL.replace('__TITLE__', _esc(title))
               .replace('__GEN__', _esc(generated))
               .replace('__DATA__', payload))
