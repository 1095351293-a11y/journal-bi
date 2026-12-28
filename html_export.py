# -*- coding: utf-8 -*-
"""单文件 HTML 账页导出（阉割版：只看流水，可切公司 / 改日期 / 勾账户 / 打印）。

版式与系统「日记账」网页一致（简化版）：一条流水一行，列为 日期 / 单据号 / 摘要 /
收入 / 支出 / 实际余额 / 标签备注 / 状态；合并过的流水下挂小明细（可展开）；
只含已入账流水（未兑现 / 未到账不显示）；支持切公司 / 账户、月份筛选与搜索框。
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
*{box-sizing:border-box;margin:0;padding:0}
:root{
  --bg:#f1f5f9; --card:#ffffff; --line:#e2e8f0; --txt:#0f172a; --muted:#64748b;
  --blue:#2563eb; --blue-soft:#eff6ff; --green:#059669; --red:#dc2626;
  --amber:#b45309; --amber-bg:#fef3c7;
}
body{background:var(--bg);color:var(--txt);font-size:14px;
  font-family:"Microsoft YaHei","PingFang SC","Segoe UI",system-ui,sans-serif}
.top{background:#fff;border-bottom:1px solid var(--line);padding:14px 22px;
  display:flex;align-items:center;gap:14px;flex-wrap:wrap}
.top .ttl{font-size:17px;font-weight:700}
.top .ttl small{font-weight:400;color:var(--muted);font-size:12px;margin-left:8px}
.sp{flex:1}
.inp{height:34px;padding:6px 10px;border:1px solid var(--line);border-radius:8px;
  background:#fff;color:var(--txt);font:inherit;font-size:13px}
.inp:focus{outline:none;border-color:var(--blue)}
.muted{color:var(--muted)}
.hint{font-size:12px;color:var(--muted)}
.main{padding:16px 22px 28px;max-width:1680px;margin:0 auto}
.jr-bar{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:10px}
.jr-pick{position:relative}
.jr-pick summary{list-style:none;cursor:pointer;display:flex;align-items:center;gap:6px;
  background:#fff;border:1px solid var(--line);border-radius:8px;padding:7px 12px;font-size:13px}
.jr-pick summary::-webkit-details-marker{display:none}
.jr-pick .panel{position:absolute;z-index:30;top:40px;left:0;min-width:280px;max-height:340px;
  overflow:auto;background:#fff;border:1px solid var(--line);border-radius:10px;
  box-shadow:0 8px 24px rgba(15,23,42,.12);padding:6px}
.jr-pick .opt{display:flex;align-items:center;gap:8px;padding:7px 9px;border-radius:7px;
  cursor:pointer;font-size:13px;white-space:nowrap}
.jr-pick .opt:hover{background:#f8fafc}
.jr-pick .opt.on{background:var(--blue-soft);color:#1d4ed8;font-weight:600}
.jr-pick .opt .cur{margin-left:auto;color:var(--muted);font-size:11px}
.jr-pick .co{font-size:11px;color:var(--muted);padding:6px 9px 2px;font-weight:600}
.jr-pick .opt input{accent-color:var(--blue)}
.co-pick{display:inline-flex;align-items:center;gap:6px;font-size:13px}
.co-pick .inp{max-width:320px}
.chips{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px}
.chips label{display:inline-flex;align-items:center;gap:5px;font-size:12px;color:#334155;
  background:#fff;border:1px solid var(--line);border-radius:999px;padding:3px 10px;cursor:pointer}
.chips label.on{border-color:var(--blue);color:#1d4ed8;background:var(--blue-soft)}
.accbar{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:8px;font-size:13px}
.accbar .kind{font-size:11px;padding:2px 8px;border-radius:999px;background:#e0e7ff;color:#3730a3;font-weight:600}
.accbar .co{color:var(--muted)}
.accbar .aname{font-weight:700}
.accbar .chip{font-size:11px;padding:2px 7px;border-radius:6px;background:#eef2f7;color:#475569}
.meta{font-size:12px;color:var(--muted);margin:0 0 8px}
.tbl-wrap{background:var(--card);border:1px solid var(--line);border-radius:12px;overflow:auto;max-height:calc(100vh - 230px)}
.ops-col,.chk-col{width:56px}
.tbl{width:100%;table-layout:auto;border-collapse:collapse;font-size:12.5px}
.tbl th{position:sticky;top:0;background:#f8fafc;text-align:left;font-weight:600;color:#475569;
  padding:8px 6px;border-bottom:1px solid var(--line);white-space:nowrap;z-index:1;font-size:12px}
.tbl td{padding:6px 6px;border-bottom:1px solid #f1f5f9;vertical-align:middle}
.tbl th:nth-child(1),.tbl td:nth-child(1){width:22px;padding-left:4px;padding-right:0}
.tbl-wrap{overflow-x:auto}
.tbl th:nth-child(2),.tbl td:nth-child(2){width:78px;white-space:nowrap}
.tbl th:nth-child(3),.tbl td:nth-child(3){width:62px;white-space:nowrap}
.tbl th:nth-child(n+5),.tbl td:nth-child(n+5){white-space:nowrap}
.tbl th:nth-child(5),.tbl td:nth-child(5),.tbl th:nth-child(6),.tbl td:nth-child(6),
.tbl th:nth-child(7),.tbl td:nth-child(7){padding-left:4px;padding-right:4px;font-size:12px}
.tbl th:nth-child(8),.tbl td:nth-child(8){white-space:normal;word-break:break-all;font-size:11px;padding-left:2px;padding-right:2px}
.tbl th:nth-child(8){word-break:keep-all}
.tbl th:nth-child(8),.tbl td:nth-child(8){max-width:110px;white-space:normal}
.tbl th:nth-child(9),.tbl td:nth-child(9){width:58px;font-size:12px}
.tbl tbody tr:hover{background:#f8fafc}
.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.tbl th.num{text-align:right}
.green{color:var(--green)} .red{color:var(--red)}
.ctr{text-align:center}
.ops{width:64px;text-align:right}
.chk-cell{width:34px;padding:0 0 0 10px !important}
.tbl .open-row td{background:#f8fafc;color:#64748b;font-style:italic}
.tbl .group-row td{background:#f1f5f9;color:#334155;font-weight:700;font-size:12px;
  padding:7px 10px;border-top:1px solid var(--line);border-bottom:1px solid var(--line)}
.tbl .group-row .hint{margin-left:10px;font-weight:400}
.tbl .group-row[data-sec="booked"] td{background:#d3e3ff;color:#1d4ed8;
  border-top:1px solid #b0cbf7;border-bottom:1px solid #b0cbf7}
.tbl .group-row[data-sec="booked"] td:first-child{box-shadow:inset 3px 0 0 #2563eb}
.tbl .group-row[data-sec="pend"] td{background:#ffeccf;color:#9a3412;
  border-top:3px solid #f59e0b;border-bottom:1px solid #f5c987}
.tbl .group-row[data-sec="pend"] td:first-child{box-shadow:inset 3px 0 0 #f59e0b}
.tbl .sum-row td{background:#eff6ff;border-top:2px solid var(--blue);font-weight:700}
.tbl .sum-row.mid td{background:#f8fafc;border-top:1px solid var(--line)}
.tbl .sum-row .end-amt{font-size:15px;color:#0f172a}
.tbl .sum-row.pend-sum td{background:#fff9ef;border-top:2px solid #f59e0b}
.tbl .sum-row.pend-sum .end-amt{color:#b45309}
.tbl tbody tr.pendrow td:first-child{box-shadow:inset 3px 0 0 #f59e0b}
.desc-cell{min-width:150px;max-width:380px;white-space:normal;word-break:break-word;line-height:1.4}
.desc-cell .party{font-size:11px;color:var(--muted);margin-top:2px}
.badge{display:inline-block;font-size:11px;padding:2px 8px;border-radius:99px;white-space:nowrap;
  background:#e2e8f0;color:#475569}
.badge.warn{background:#fef3c7;color:#92400e}
.badge.done{background:#dcfce7;color:#166534}
.item-badge{display:inline-block;margin-left:6px;font-size:11px;font-weight:600;cursor:pointer;
  border:1px solid #c7d7f7;background:#eef4ff;color:#1d4ed8;border-radius:6px;padding:1px 6px;
  user-select:none}
.item-badge:hover{background:#dbe7fb;border-color:#a9c4f4}
.tbl tbody tr.item-row td{background:#f7faff;font-size:12px;padding:5px 10px;border-bottom:1px dashed #e3ecfa}
.tbl tbody tr.item-row .desc-cell{padding-left:26px;color:#334155}
.item-seq{display:inline-block;min-width:15px;margin-right:5px;color:#6b8fc7;font-weight:700}
.tbl tbody tr.combo-row td:nth-child(5){font-weight:600}
.tbl tbody tr.pendrow .ops{visibility:hidden}
.empty-hint{padding:14px 10px !important;color:#94a3b8;font-size:12px}
.empty{padding:36px 18px;text-align:center;color:#94a3b8;font-size:13px}
.foot{padding:14px 22px 26px;font-size:11px;color:#94a3b8;max-width:1680px;margin:0 auto}
@media print{
  @page{size:A3 landscape;margin:8mm}
  body{background:#fff}
  .top{display:none}
  .main{padding:0;max-width:none}
  .tbl-wrap{max-height:none;overflow:visible;border:none}
  .tbl{font-size:8.5pt}
  .tbl th,.tbl td{padding:3px 5px}
  .tbl th{position:static}
  .ops{display:none}
  thead{display:table-header-group}
  tr{page-break-inside:avoid}
}
</style>
</head>
<body>
<div class="top">
  <div class="ttl"><span id="ttlText">__TITLE__</span><small>银行日记账 · 只读</small></div>
  <div class="sp"></div>
  <label class="hint">从 <input type="date" id="frm" class="inp"></label>
  <label class="hint">到 <input type="date" id="to" class="inp"></label>
  <button class="inp" id="pr" style="cursor:pointer">🖨 打印 / 存 PDF</button>
</div>
<div class="main">
  <div class="jr-bar">
    <label class="co-pick"><span class="hint">公司</span>
      <select class="inp" id="coSel" aria-label="公司"></select></label>
    <details class="jr-pick" id="pick">
      <summary>
        <span id="pickTxt">选择账户</span><span class="muted">▾</span>
      </summary>
      <div class="panel" id="pickPanel"></div>
    </details>
    <select class="inp" id="monthSel" aria-label="月份"></select>
    <input class="inp" id="q" placeholder="筛选：摘要/单据号…" style="width:200px">
  </div>
  <div class="chips" id="chips"></div>
  <div class="accbar" id="accbar"></div>
  <div class="meta" id="meta"></div>
  <div class="tbl-wrap"><table class="tbl" id="tbl"></table></div>
</div>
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
  aid: null,
  month: null,      // null = 尚未初始化；'' = 全部；否则 'YYYY-MM'
  q: '',
  open: new Set(),  // 展开小明细的流水 id
  monthTouched: false,  // 用户手动改过月份后，'' 表示「全部月份」而不是未初始化
  off: new Set(),   // 不显示的账户（简化版默认全显示）
  // 已经按 to 取过数的账户：避免 date 控件默认值吞掉用户设的「到」日期
  loaded: new Set()
};

const curComp = () => DATA.companies.find(c => c.id === st.cid) || {accounts: []};
const curAccs = () => (curComp().accounts || []).filter(a => !st.off.has(a.id));
const curAcc = () => curAccs().find(a => a.id === st.aid) || curAccs()[0] || null;

function ensureAcc() {
  const list = curAccs();
  if (!list.length) { st.aid = null; return; }
  if (!list.some(a => a.id === st.aid)) st.aid = list[0].id;
}

function accBook(a) {
  const out = [];
  let bal = a.opening || 0;
  a.entries.forEach((e, i) => {
    if (e.pending) return;          // 未兑现 / 未到账不显示
    bal = r2(bal + (e.debit || 0) - (e.credit || 0));
    out.push({ ...e, _k: e.id != null ? String(e.id) : ('i' + i), _bbal: bal });
  });
  return out;
}

/* 某账户在期间内的余额序列（供期初 / 期末展示） */
function openOf(a) {
  let b = a.opening || 0;
  if (st.frm) for (const e of a.entries) {
    if (!e.pending && e.date < st.frm) b += (e.debit || 0) - (e.credit || 0);
  }
  return r2(b);
}

function renderCoSel() {
  const sel = $('#coSel');
  sel.innerHTML = DATA.companies.map(c => `<option value="${c.id}">${esc(c.name)}</option>`).join('');
  if (DATA.companies.some(c => c.id === st.cid)) sel.value = st.cid;
  const cp = DATA.companies.find(c => c.id === st.cid);
  const t = $('#ttlText');
  if (t && cp) t.textContent = DATA.companies.length > 1 ? cp.name : (DATA.title || cp.name);
}

function renderPick() {
  const list = curAccs();
  $('#pickTxt').textContent = (curAcc() ? curAcc().name : '选择账户');
  $('#pickPanel').innerHTML = curComp().accounts.map(a => {
    const on = a.id === st.aid;
    return `<div class="opt${on ? ' on' : ''}" data-aid="${a.id}">` +
      `<span>${a.kind === 'cash' ? '💵' : '🏦'}</span>` +
      `<span>${esc(a.name)}</span>` +
      `<span class="cur">${esc(a.currency || '')}</span></div>`;
  }).join('') || '<div class="hint" style="padding:8px">还没有账户</div>';
}

function renderChips() {
  $('#chips').innerHTML = curComp().accounts.map(a =>
    `<label class="${st.off.has(a.id) ? '' : 'on'}">` +
    `<input type="checkbox" data-aid="${a.id}" ${st.off.has(a.id) ? '' : 'checked'}>` +
    `${esc(a.name)}</label>`).join('');
}

/* 账户流水取不全时（导出时只按 to 取了数）在浏览器本地补取一次 */
async function ensureEntries(a) {
  if (!a) return;
  if (st.loaded.has(a.id) || !a.hasMore) return;
  st.loaded.add(a.id);
  try {
    const r = await fetch('/api/entries?account_id=' + a.id);
    if (!r.ok) return;
    const d = await r.json();
    if (d && Array.isArray(d.entries)) {
      a.entries = d.entries;
      a.hasMore = false;
    }
  } catch (e) { /* 离线打开时保持导出时的数据 */ }
  if (curAcc() && curAcc().id === a.id) render();
}

function renderMonths(a, book) {
  const set = new Set(a.entries.map(e => (e.date || '').slice(0, 7)));
  const months = [...set].sort().reverse();
  const sel = $('#monthSel');
  sel.innerHTML = `<option value="">全部月份</option>` +
    months.map(m => `<option value="${m}">${m.slice(0, 4)} 年 ${+m.slice(5, 7)} 月</option>`).join('');
  // 默认月份：有「到」日期就看它所在月份（单月导出＝那一月）；否则看该账户最新一笔的月份。
  // 用户手动改过月份后不再自动改
  if (st.month === null) {
    st.month = st.to ? st.to.slice(0, 7)
      : (a.entries.reduce((mx, e) => (e.date || '') > mx ? (e.date || '') : mx, '').slice(0, 7));
  }
  if (st.month && months.includes(st.month)) sel.value = st.month;
  else { st.month = ''; sel.value = ''; }
}

const ITEM_MARK = '①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳';

function render() {
  const a = curAcc();
  renderCoSel();
  $('#chips').innerHTML = curComp().accounts.map(x =>
    `<label class="${st.off.has(x.id) ? '' : 'on'}">` +
    `<input type="checkbox" data-aid="${x.id}" ${st.off.has(x.id) ? '' : 'checked'}>` +
    `${esc(x.name)}</label>`).join('');
  renderPick();
  if (!a) {
    $('#accbar').innerHTML = '';
    $('#meta').textContent = '';
    $('#tbl').innerHTML = '<tbody><tr><td class="empty">还没有可显示的账户</td></tr></tbody>';
    return;
  }
  $('#monthSel').style.display = '';
  const book = accBook(a);
  renderMonths(a, book);
  $('#accbar').innerHTML =
    `<span class="kind">${a.kind === 'cash' ? '现金' : '银行'}</span>` +
    `<b class="aname">${esc(a.name)}</b>` +
    `<span class="chip">${esc(a.currency || '')}</span>` +
    (a.no ? `<span class="hint">账号 ${esc(a.no)}</span>` : '') +
    (a.bank ? `<span class="hint">${esc(a.bank)}</span>` : '');

  const q = (st.q || '').trim().toLowerCase();
  const hit = e => {
    if (st.month && (e.date || '').slice(0, 7) !== st.month) return false;
    if (q) {
      const hay = ((e.desc || '') + (e.party || '') + (e.check || '') + (e.note || '')).toLowerCase();
      if (hay.indexOf(q) < 0) return false;
    }
    return true;
  };
  // 只显示已入账；未兑现 / 未到账不列出也不计入（与 Excel 导出口径一致）
  // 起止日期同时影响列表与合计（与导出时选择的期间一致）
  const inRange = book.filter(e => {
    if (st.frm && e.date < st.frm) return false;
    if (st.to && e.date > st.to) return false;
    return true;
  });
  const rows = inRange.filter(hit);
  const booked = rows.filter(e => !e.pending);
  const bookedInRange = inRange.filter(e => !e.pending);
  // 注意：bookedInRange 只用于汇总栏，列表仍按筛选后显示全部命中行
  const openBal = st.frm ? openOf(a) : null;
  const endBal = bookedInRange.length ? bookedInRange[bookedInRange.length - 1]._bbal : (openBal ?? r2(a.opening || 0));
  const rangeIn = bookedInRange.reduce((s, e) => s + (e.debit || 0), 0);
  const rangeOut = bookedInRange.reduce((s, e) => s + (e.credit || 0), 0);

  $('#meta').textContent =
    `日期 ${st.frm || '全部'} ~ ${st.to || '全部'} · 已入账 ${booked.length} 笔` +
    (st.month ? ` · 只看 ${st.month}` : '') + (q ? ` · 筛选「${st.q}」` : '');

  const nh = '数据行';
  let b = '<thead><tr>' +
    '<th class="chk-cell"></th><th>日期</th><th>单据号</th><th>摘要</th>' +
    '<th class="num">收入（借方）</th><th class="num">支出（贷方）</th><th class="num">实际余额</th>' +
    '<th>标签</th><th class="ctr">状态</th></tr></thead><tbody>';

  if (openBal !== null) {
    b += `<tr class="open-row"><td></td><td colspan="2">期初实际余额（${esc(st.frm)} 前结转）</td>` +
      `<td></td><td></td><td></td><td class="num" style="font-weight:700">${fmt(openBal)}</td>` +
      `<td colspan="3"></td></tr>`;
  }

  b += `<tr class="group-row" data-sec="booked"><td></td>` +
    `<td colspan="8">✅ 已入账（${booked.length} 笔）<span class="hint">余额＝银行账户实际余额</span></td></tr>`;

  const rowHtml = (e) => {
    const tags = (e.tags || []).map(t => `<span class="badge" style="margin-right:3px">${esc(t.name)}</span>`).join('');
    const nItem = (e.items || []).length;
    const combo = nItem > 1;
    const isOpen = combo && st.open.has(e._k);
    const note = e.note ? `<div class="party">📝 ${esc(e.note)}</div>` : '';
    const party = e.party ? `<div class="party">对方：${esc(e.party)}</div>` : '';
    const badge = combo ? `<span class="item-badge" data-toggle="${e._k}" title="多笔合记，点开看小明细">${isOpen ? '▾' : '▸'} 🧩 ${nItem} 笔</span>` : '';
    let r = `<tr class="${combo ? 'combo-row' : ''}" data-id="${e._k}">` +
      `<td class="chk-cell"></td>` +
      `<td style="white-space:nowrap">${esc(e.date)}</td>` +
      `<td style="white-space:nowrap">${esc((e.check || '')) || '<span class="hint">—</span>'}</td>` +
      `<td class="desc-cell">${esc(e.desc || '')}${badge}${party}${note}</td>` +
      `<td class="num green">${e.debit ? fmt(e.debit) : ''}</td>` +
      `<td class="num red">${e.credit ? fmt(e.credit) : ''}</td>` +
      `<td class="num">${fmt(e._bbal)}</td>` +
      `<td>${tags}</td>` +
      `<td class="ctr"><span class="badge done">已入账</span></td></tr>`;
    if (isOpen) {
      (e.items || []).forEach((it, i) => {
        const mark = ITEM_MARK[i] || ('(' + (i + 1) + ')');
        r += `<tr class="item-row" data-id="${e._k}">` +
          `<td class="chk-cell"></td><td></td><td></td>` +
          `<td class="desc-cell"><span class="item-seq">${mark}</span>${esc(it.description || '(无摘要)')}` +
          `${it.party ? `<div class="party">对方：${esc(it.party)}</div>` : ''}</td>` +
          `<td class="num green">${e.debit ? fmt(it.amount) : ''}</td>` +
          `<td class="num red">${e.credit ? fmt(it.amount) : ''}</td>` +
          `<td class="num hint">·</td><td colspan="2"></td></tr>`;
      });
    }
    return r;
  };

  b += booked.map(rowHtml).join('') ||
    `<tr><td></td><td colspan="8" class="empty-hint">${rows.length ? '当前筛选下没有已入账流水' : '暂无流水'}</td></tr>`;
  b += `<tr class="sum-row mid"><td></td><td colspan="3">已入账合计<span class="hint" style="margin-left:10px">共 ${booked.length} 笔（当前筛选）</span></td>` +
    `<td class="num green">收 ${fmt(rangeIn)}</td><td class="num red">支 ${fmt(rangeOut)}</td>` +
    `<td class="num end-amt">余额 ${fmt(endBal)}</td><td colspan="2"></td></tr>`;

  if (!booked.length) {
    b += `<tr><td></td><td colspan="8" class="empty-hint">当前筛选下没有流水</td></tr>`;
  }
  b += '</tbody>';
  $('#tbl').innerHTML = b;
}

$('#frm').value = st.frm;
$('#to').value = st.to;
$('#frm').addEventListener('change', ev => { st.frm = ev.target.value; render(); });
$('#to').addEventListener('change', ev => { st.to = ev.target.value; render(); });
$('#monthSel').addEventListener('change', ev => { st.month = ev.target.value || ''; st.monthTouched = true; render(); });
let _qt = null;
$('#q').addEventListener('input', ev => {
  clearTimeout(_qt);
  _qt = setTimeout(() => { st.q = ev.target.value; render(); }, 250);
});
$('#coSel').addEventListener('change', ev => {
  st.cid = +ev.target.value;
  st.aid = null;
  st.off.clear();
  st.open.clear();
  st.month = null;
  st.monthTouched = false;
  ensureAcc();
  render();
  if (/^https?:/.test(location.protocol)) ensureEntries(curAcc());
});
$('#pickPanel').addEventListener('click', ev => {
  const d = ev.target.closest('.opt'); if (!d) return;
  st.aid = +d.dataset.aid;
  st.month = null;            // 换账户时重新按「到」日期落在当月
  st.monthTouched = false;
  $('#pick').open = false;
  render();
  if (/^https?:/.test(location.protocol)) ensureEntries(curAcc());
});
$('#chips').addEventListener('change', ev => {
  const id = +ev.target.dataset.aid; if (!id) return;
  if (ev.target.checked) st.off.delete(id); else st.off.add(id);
  ensureAcc(); render();
});
$('#tbl').addEventListener('click', ev => {
  const b = ev.target.closest('[data-toggle]'); if (!b) return;
  const id = String(b.dataset.toggle);
  if (st.open.has(id)) st.open.delete(id); else st.open.add(id);
  render();
});

$('#pr').addEventListener('click', () => window.print());
ensureAcc();
render();
if (/^https?:/.test(location.protocol)) ensureEntries(curAcc());
</script>
</body>
</html>'''


def build_html(companies, title, frm='', to='', generated=''):
    """companies: [{id,name,accounts:[{id,name,no,bank,currency,opening,entries:[...]}]}]"""
    payload = json.dumps({
        'from': frm, 'to': to, 'title': title, 'companies': companies,
    }, ensure_ascii=False, separators=(',', ':'))
    # 防止数据里出现 </script> 截断脚本
    payload = payload.replace('</', '<\\/')
    return (TPL.replace('__TITLE__', _esc(title))
               .replace('__GEN__', _esc(generated))
               .replace('__DATA__', payload))
