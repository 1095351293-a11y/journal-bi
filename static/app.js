'use strict';
/* ============ 工具 ============ */
const $  = (s, el=document) => el.querySelector(s);
const $$ = (s, el=document) => [...el.querySelectorAll(s)];
const esc = s => String(s ?? '').replace(/[&<>"']/g, c =>
  ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt = n => (Number(n)||0).toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:2});
const fmtI = n => (Number(n)||0).toLocaleString('en-US',{maximumFractionDigits:0});
/* 金额一律归到 2 位再进输入框/接口，避免 16718.060000002 这种浮点尾巴 */
const r2 = n => Math.round((Number(n)||0)*100)/100;

/* 复制到剪贴板：http 内网环境也能用（clipboard API 失效时退回 execCommand） */
async function copyText(t){
  const s = String(t ?? '');
  try{ await navigator.clipboard.writeText(s); return true; }catch(e){}
  try{
    const ta = document.createElement('textarea');
    ta.value = s; ta.setAttribute('readonly','');
    ta.style.cssText = 'position:fixed;left:-9999px;top:0';
    document.body.appendChild(ta); ta.select();
    const ok = document.execCommand('copy');
    ta.remove(); return ok;
  }catch(e){ return false; }
}

async function api(path, opts={}){
  const r = await fetch(path, opts);
  if(!r.ok){
    let m='请求失败（HTTP '+r.status+'）';
    if(path.startsWith('/api/deposits/')&&[404,405].includes(r.status)){
      m='服务未提供此存单接口，请关闭旧的日记账服务，重新运行 start.bat 后刷新页面。';
    }
    try{ m=(await r.json()).error||m }catch{}
    throw new Error(m);
  }
  return r.json();
}
const jsonInit = (method, body) =>
  ({method, headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)});
const jpost = (p,b)=>api(p, jsonInit('POST', b));
const jput  = (p,b)=>api(p, jsonInit('PUT',  b));
const jdel  = p=>api(p, {method:'DELETE'});

/* 全局浮动提示（不阻塞、2.6 秒自己消失）：批量入账这类"操作完弹窗已关"的场景用 */
function jfFlash(msg, bad){
  let el = document.getElementById('jfFlash');
  if(!el){
    el = document.createElement('div');
    el.id = 'jfFlash'; el.className = 'jf-flash';
    document.body.appendChild(el);
  }
  el.textContent = msg || '';
  el.classList.toggle('bad', !!bad);
  el.classList.add('on');
  clearTimeout(jfFlash._t);
  jfFlash._t = setTimeout(()=>el.classList.remove('on'), 2600);
}

/* ============ 状态 ============ */
const S = {
  companies:[], accounts:[], tags:[], parties:[], rates:{}, today:'', depAlerts:{due:0,soon:0},
  range:null, mxAcc:{}, depCounts:{}, mxOff:[], mxDepOff:[],
  reminders:[], company:null, view:'dashboard',
  jr:{ accId:null, account:null, entries:[], loaded:false,
       from:'', to:'', preset:'thisMonth', q:'', status:'', tagId:'' },
};
const accById  = id => S.accounts.find(a=>a.id===id);
let jrGroupMonth = false;
/* 日记账两段（已入账 / 未兑现）的收起状态：收起只藏明细，段头与小计仍可见 */
let jrFold = { booked:false, pend:false };
/* 组合分录：哪些父行的明细已在表格里展开 */
let jrOpenItems = new Set();
/* 多选合并：选择模式 + 已勾选的流水 id */
let jrSelectMode = false;
let jrSelected = new Set();
/* 「全部公司」：S.company 为字符串 'all'，其余情况仍是公司 id 数字 */
const isAllCo  = () => S.company === 'all';
const coAccs   = () => isAllCo() ? S.accounts : S.accounts.filter(a=>a.company_id===S.company);
const coName   = () => isAllCo() ? '全部公司' : (compById(S.company)?.name || '');
const coParam  = () => isAllCo() ? '' : ('company_id=' + S.company);
/* 日记账账户选择器：面板开合 + 按公司收起的分组 */
let jrPickOpen = false;
/* 悬浮展开账户选择器：鼠标移入按钮/面板就展开，移出延时收起；点击仍是固定开合 */
let jrPickHoverT = 0;
let jrPickPinned = false;   // 点击「钉住」：面板保持打开，直到再点或点外面
let jrPickLastXY = null;    // 最近一次鼠标位置：防止面板盖住刚点过的元素导致 repeated hover 抖动
let jrCollapsedCo = new Set();
/* 「银行 / 现金」分段的收起状态（key = 公司或单公司前缀 + :bank/:cash） */
let jrCollapsedKind = new Set();
let dashCollapsedKind = new Set();
/* 现金 / 定期 页「全部公司」下按公司收起的分组 */
let cashFoldCo = new Set();
let depFoldCo  = new Set();
const compById = id => S.companies.find(c=>c.id===id);
const rateOf   = cur => S.rates[cur] ?? 1;
const accRate  = a  => rateOf(a.currency);

/* ============ 弹窗 ============ */
const overlay = $('#modalOverlay'), modalBox = $('#modalBox');
var _jbcResolve = null;            /* 确认弹层的挂起 Promise（Esc/点遮罩要能取消） */
function openModal(html){ modalBox.innerHTML = html; overlay.classList.remove('hidden'); document.body.classList.add('modal-open'); }
function closeModal(){
  if(typeof window.__jbpUpClose === 'function'){
    const f = window.__jbpUpClose; window.__jbpUpClose = null;
    try{ f(); }catch(e){}
  }
  if(typeof _jbcResolve === 'function'){ const r = _jbcResolve; _jbcResolve = null; r(false); }
  /* 记账弹窗里填了一半的打印资料：关之前先落盘，别让人白填 */
  if(typeof window.__entPayFlush === 'function'){
    const f = window.__entPayFlush; window.__entPayFlush = null;
    try{ f(); }catch(e){}
  }
  overlay.classList.add('hidden'); modalBox.innerHTML=''; modalBox.style.width='';
  document.body.classList.remove('modal-open');
  overlay.style.zIndex = '';                       /* 临时抬高过，关掉要还原 */
  if(pendingRefresh){ pendingRefresh = false; setTimeout(()=>{ refreshAfterWrite(); }, 0); }
}
overlay.addEventListener('mousedown', e=>{ if(e.target===overlay) closeModal(); });

/* 通用确认层：返回 Promise<{act:'ok'|'extra'|'cancel', data}>
   - opt.html     正文（可以直接放输入框，人能在确认前改）
   - opt.collect  点确认时先跑它，把表单值取出来（此时 DOM 还在）
   写账这类不可逆动作一律走它——不许再出现「点一下就进库」的地方。 */
function jbConfirm(opt){
  opt = opt || {};
  return new Promise(resolve=>{
    let settled = false;
    const done = v => {
      if(settled) return;
      settled = true;
      _jbcResolve = null;
      resolve(v);
    };
    _jbcResolve = () => done({ act: 'cancel', data: null });
    openModal(`
      <div class="modal-title">${esc(opt.title || '确认')}
        <button class="modal-close" data-jbc="cancel">✕</button></div>
      <div class="jbc-body">${opt.html || ''}</div>
      <div class="jbc-ft">
        ${opt.extra ? `<button class="btn jbc-extra" data-jbc="extra">${esc(opt.extra)}</button>` : ''}
        <button class="btn" data-jbc="cancel">${esc(opt.cancelText || '取消')}</button>
        <button class="btn ${opt.danger ? 'danger' : 'primary'}" data-jbc="ok">${esc(opt.okText || '确认')}</button>
      </div>`);
    /* AI 识别那个批量弹层是 z-index:1200 的独立浮层，确认层得压得住它 */
    overlay.style.zIndex = '1300';
    const h = e => {
      const b = e.target.closest('[data-jbc]');
      if(!b) return;
      modalBox.removeEventListener('click', h);
      const act = b.dataset.jbc === 'extra' ? 'extra' : (b.dataset.jbc === 'ok' ? 'ok' : 'cancel');
      let data = null;
      if(act !== 'cancel' && typeof opt.collect === 'function'){
        try{ data = opt.collect(modalBox); }catch(err){ console.warn('collect 失败', err); }
      }
      _jbcResolve = null;      /* 先摘掉，免得 closeModal 把它当成取消 */
      closeModal();
      done({ act: act, data: data });
    };
    modalBox.addEventListener('click', h);
  });
}

/* 疑似重复的候选，渲染成一张小表（两处都用） */
function jbcDupList(hits){
  if(!hits || !hits.length) return '';
  return `<div class="jbc-dup">
    <div class="jbc-dup-t">⚠ 可能已经记过（${hits.length} 条）</div>
    ${hits.map(h => `<div class="jbc-hit">
      <div class="jbc-hit1">
        <span class="jbc-hit-d">${esc(h.date)}</span>
        <b class="jbc-hit-a ${h.dir === 'in' ? 'in' : 'out'}">${esc(h.dir === 'in' ? '收' : '支')} ${fmt(h.amount)}</b>
        <span class="jbc-hit-s">${Math.round((h.score || 0) * 100)}%</span>
      </div>
      <div class="jbc-hit2">${esc(h.description || h.party || '—')}</div>
      <div class="jbc-hit3">#${h.id} · ${esc(h.account_name || '')}${h.why && h.why.length ? ' · ' + esc(h.why.join('、')) : ''}</div>
    </div>`).join('')}
    <div class="jbc-dup-f">确认不是同一笔再写；如果确实是同一笔，用下面的按钮改成更新那一条。</div>
  </div>`;
}

/* 金额或方向变了 = 这笔账的实质变了，不是「改个摘要」那种小修 */
const jbpHardDiff = (snap, nd) => !!snap && (String(snap.dir) !== String(nd.dir)
  || Math.abs((+snap.amount || 0) - (+nd.amount || 0)) > 0.005);

/* 更新模式：把「原记录」和「这次要写的」并排摆出来，只列有差异的行。
   只写一句「会覆盖 #N 原来的内容」等于没说 —— 人根本不知道那几个数字要变成什么。
   财务凭证覆盖不可逆，必须让他看见：原 15,891.39 收入 → 现在要写成 6,471 支出。 */
function jbcOverwrite(snap, nd){
  if(!snap) return '';
  const accName = id => { const a = accById(+id); return a ? a.name : ('账户' + id); };
  const amt = (dir, v) => (dir === 'in' ? '收入 ' : '支出 ') + fmt(+v || 0);
  const rows = [
    ['账户',   accName(snap.account_id), accName(nd.account_id)],
    ['日期',   snap.date,               nd.date],
    ['方向金额', amt(snap.dir, snap.amount), amt(nd.dir, nd.amount)],
    ['收款人', snap.party,              nd.party],
    ['摘要',   snap.description,        nd.description],
    ['票号',   snap.check_no,           nd.check_no],
  ];
  const diff = rows.filter(r => String(r[1] || '').trim() !== String(r[2] || '').trim());
  const hard = jbpHardDiff(snap, nd);
  if(!diff.length){
    return '<div class="jbc-note">内容跟原记录完全一样，保存等于按原样再存一遍，不会新增。</div>';
  }
  return `<div class="jbc-ow${hard ? ' hard' : ''}">
    <div class="jbc-ow-t">${hard ? '⚠ 这是另一笔账了，不是改摘要' : '会改动下面这些栏位'}</div>
    <table class="jbc-ow-tb">
      <thead><tr><th>栏位</th><th>原记录 #${snap.id}</th><th>这次要写成</th></tr></thead>
      <tbody>${diff.map(r => `<tr><td class="k">${esc(r[0])}</td>
        <td class="old">${esc(r[1] || '—')}</td>
        <td class="new">${esc(r[2] || '—')}</td></tr>`).join('')}</tbody>
    </table>
    <div class="jbc-ow-f">点「确认」会覆盖 #${snap.id}，账上还是这一笔、不会新增；
      如果你其实想记一笔新的，点「取消」，再点左边「重置」。</div>
  </div>`;
}
document.addEventListener('keydown', e=>{
  if(e.altKey && !e.ctrlKey && (e.key === 'a' || e.key === 'A')){
    e.preventDefault(); agentToggle(); return;
  }
  if(e.key === 'Escape'){
    if(typeof jrPickOpen !== 'undefined' && jrPickOpen){
      jrPickOpen = false; jrPickPinned = false;
      jrPickHover.blockedAt = Date.now();
      if(typeof paintJrPick === 'function') paintJrPick();
      return;
    }
    if(!overlay.classList.contains('hidden')){ closeModal(); return; }
    if(SL && SL.open){ slashHide(); return; }
    try{ if(agentCapIsOpen()){ agentCapClose(); return; } }catch(_){}
    if($('#agentDock')?.classList.contains('open')){
      if($('#agentDock').classList.contains('history-only')) agentSideToggle(false);
      else if($('#agentPrompts').open) $('#agentPrompts').open=false;
      else agentClose();
    }
  }
});
const modalHead = t => `<div class="modal-title">${t}<button class="modal-close" data-action="modal-close">✕</button></div>`;

/* ============ 导航 ============ */
const TITLES = {dashboard:'总览看板', journal:'日记账', cash:'现金管理',
                deposits:'定期存款', print:'票据打印', tags:'标签管理',
                files:'档案库', orgs:'公司与账户', settings:'设置'};
const VIEW_KEY = 'jb.view', CO_KEY = 'jb.company', JR_KEY = 'jb.jr';
const JRACC_KEY = 'jb.jrAcc';   // 每家公司上次看的账户，切公司回来还停在那个账户
const REM_POP_KEY = 'jb.remPopped';   // 本次会话是否已自动弹过提醒
const CASH_KEY = 'jb.cashDate';
/* 刷新后停在原页面：视图 + 公司 + 日记账筛选条件 */
function viewStateSave(){
  try{ localStorage.setItem(CO_KEY, String(S.company ?? '')); }catch(e){}
  try{
    const j = S.jr;
    sessionStorage.setItem(JR_KEY, JSON.stringify({
      accId:j.accId, from:j.from, to:j.to, preset:j.preset,
      q:j.q, status:j.status, tagId:j.tagId}));
  }catch(e){}
  try{ sessionStorage.setItem(CASH_KEY, cashDate || ''); }catch(e){}
}
/* 每家公司记住上次打开的日记账账户：换公司回来不再从现金账重新开始 */
function jrAccRemember(accId){
  const a = accById(accId);
  if(!a) return;
  try{
    const m = JSON.parse(localStorage.getItem(JRACC_KEY) || '{}') || {};
    m[String(a.company_id)] = a.id;
    if(isAllCo()) m.all = a.id;
    localStorage.setItem(JRACC_KEY, JSON.stringify(m));
  }catch(e){}
}
function jrAccLast(){
  try{
    const m = JSON.parse(localStorage.getItem(JRACC_KEY) || '{}') || {};
    return +(m[isAllCo() ? 'all' : String(S.company)] || 0) || 0;
  }catch(e){ return 0; }
}
/* 侧栏「当前公司」下拉：第一项是全部公司 */
function paintCompanySelect(){
  const sel = $('#companySelect');
  if(!sel) return;
  sel.innerHTML = `<option value="all" ${isAllCo()?'selected':''}>🌐 全部公司（${S.companies.length}）</option>`
    + (S.companies.map(c=>`<option value="${c.id}" ${c.id===S.company?'selected':''}>${esc(c.name)}</option>`).join('')
       || '<option value="">（请先在"公司与账户"新建公司）</option>');
}
function viewStateRestore(){
  try{
    const raw = localStorage.getItem(CO_KEY);
    if(raw === 'all') S.company = 'all';
    else if(raw){ const cid = +raw; if(cid && S.companies.some(c=>c.id===cid)) S.company = cid; }
    paintCompanySelect();     // bootstrap 已先把下拉画成默认公司，这里按记忆改回来
  }catch(e){}
  try{
    const j = JSON.parse(sessionStorage.getItem(JR_KEY) || 'null');
    if(j && typeof j === 'object' && (!j.accId || accById(j.accId))) Object.assign(S.jr, j, {loaded:false});
  }catch(e){}
  try{
    const d = sessionStorage.getItem(CASH_KEY);
    if(d) cashDate = d;
  }catch(e){}
}
function switchView(v, opt){
  /* 票据打印里的「未保存票据」只活在 iframe 内存里，换个视图 iframe 就重载了 ——
     走之前问一句，别让人填完一张票回来发现没了 */
  if(S.view === 'print' && v !== 'print' && typeof JBP !== 'undefined' && JBP.unsaved){
    Ticket.snapshot();
    if(!confirm(`票据「${JBP.draftName || '未命名'}」还没保存，离开这个页面就没了。\n\n确定要走？（想保留就点「保存这张票据」）`)) return;
    JBP.unsaved = false; JBP.draftName = '';
  }
  Desk.depart(v);
  opt?.prepare?.();
  if(S.view!==v)window.scrollTo(0,0);
  S.view = v;
  $('#content').dataset.view=v;
  $$('#nav .nav-btn').forEach(b=>b.classList.toggle('active', b.dataset.view===v));
  $('#viewTitle').textContent = TITLES[v]||v;
  try{ localStorage.setItem(VIEW_KEY, v); }catch(e){}
  if(!(opt && opt.nohash) && location.hash !== '#'+v){
    try{ history.replaceState(null, '', '#'+v); }catch(e){ location.hash = v; }
  }
  viewStateSave();
  Desk.track();
  const draw = {dashboard:renderDashboard, journal:renderJournal, cash:renderCash,
    deposits:renderDeposits, print:renderPrint, tags:renderTags, files:renderFiles,
    orgs:renderOrgs, settings:renderSettings}[v];
  return Promise.resolve(draw ? draw() : Reports.show(v)).then(()=>Desk.track());
}
/* 账本被改过：把带缓存的数据丢掉再重画当前页 */
function invalidateCaches(){ S.jr.loaded = false; S.loadedAt = 0; }
/* 重画当前页但不打扰人：页面不变、筛选条件不变、表格滚动位置不变；
   有弹窗开着就先记下来，等弹窗关了再画（否则会把人正在填的表单冲掉） */
let pendingRefresh = false;
async function refreshAfterWrite(){
  if(!overlay.classList.contains('hidden')){ pendingRefresh = true; return; }
  pendingRefresh = false;
  const wrap0 = $('#content .tbl-wrap');
  const scTop = wrap0 ? wrap0.scrollTop : 0;
  const winTop = window.scrollY || document.documentElement.scrollTop || 0;
  await refreshBootstrap();
  loadPartyOptions();       // 刚记的对方单位要能立刻出现在下拉里
  invalidateCaches();
  try{ await switchView(S.view, {nohash:true}); }catch(e){}
  const restore = ()=>{
    const wrap1 = $('#content .tbl-wrap');
    if(wrap1 && scTop) wrap1.scrollTop = scTop;
    if(winTop) window.scrollTo(0, winTop);
  };
  restore();
  requestAnimationFrame(()=>{ if(pendingRefresh===false) restore(); });
}

/* ============ 启动 ============ */
async function boot(){
  await refreshBootstrap();
  await loadPartyOptions();
  Desk.init();
  renderDepBadge(); // 初始化导航图标会重新创建按钮内容
  bindStatic();
  pBindPrint();
  agentBindMode();
  await agentLoadMode();
  viewStateRestore();
  S.agent.msgs = agentLoadMsgs();
  await initAgentDock();
  if(location.search.includes('agentWindow')){
    agentOpen();agentSetSize('full');return;
  }
  // #journal / #cash 这类锚点可直接打开对应页面；否则回到上次停留的页面
  // #print/<模板id>/<票据序号> 这种带参数的，取第一段判断页面
  const hash = (location.hash || '').replace('#', '');
  const hashKey = hash.split('/')[0];
  const last = (()=>{ try{ return localStorage.getItem(VIEW_KEY) || ''; }catch(e){ return ''; } })();
  const init = TITLES[hashKey] ? hashKey : (TITLES[last] ? last : 'dashboard');
  // 长时间开着页面，跨日后更新到期状态。弹窗和其他工作页不被重绘。
  const dayClock=new Intl.DateTimeFormat('sv-SE',{year:'numeric',month:'2-digit',day:'2-digit'});
  let lastDay=dayClock.format(new Date());
  setInterval(async()=>{
    const day=dayClock.format(new Date());
    if(day===lastDay||document.hidden||!overlay.classList.contains('hidden'))return;
    try{
      await refreshBootstrap();
      if(S.view==='deposits'&&overlay.classList.contains('hidden'))await renderDeposits();
      lastDay=day;
    }catch{ /* 断线时稍后重试 */ }
  },60000);
  const restoredTab=Desk.restoreTabs(init);
  await switchView(init, {nohash: !!jbpTarget(location.hash)});
  Desk.restoreScroll(restoredTab);
  await loadReminders();
  // 待办提醒只在本次会话第一次打开时自动弹一次；之后按 F5 / 自动刷新都不再弹，
  // 要看就点侧栏的提醒按钮（角标上仍有数量）
  let popped = '';
  try{ popped = sessionStorage.getItem(REM_POP_KEY) || ''; }catch(e){}
  if(activeReminders().length && !popped && overlay.classList.contains('hidden')){
    try{ sessionStorage.setItem(REM_POP_KEY, '1'); }catch(e){}
    openReminderModal();
  }
}

/* ============ 标签/备注 待办提醒（侧栏按钮 + 弹窗） ============ */
async function loadReminders(){
  try{ S.reminders = await api('/api/notes/reminders'); }
  catch(e){ S.reminders = []; }
  renderRemBadge();
}
function activeReminders(){ return S.reminders||[]; }
function renderRemBadge(){
  const btn = $('[data-action="reminders"]');
  if(!btn) return;
  const n = activeReminders().length;
  let b = btn.querySelector('.nav-badge');
  if(!n){ if(b) b.remove(); return; }
  if(!b){ b=document.createElement('span'); btn.appendChild(b); }
  b.className='nav-badge';
  b.textContent=n;
  b.title = `${n} 笔待跟进（标签/备注）`;
}
function reminderGroups(list){
  const cMap = new Map();
  for(const r of list){
    const cid = r.company_id;
    if(!cMap.has(cid)) cMap.set(cid, {cid, company:r.company_name, items:[]});
    cMap.get(cid).items.push(r);
  }
  return [...cMap.values()].map(c=>{
    const tMap = new Map();
    for(const r of c.items){
      const tag = (r.tags||[])[0];
      const key = tag ? 't'+tag.id : 'note';
      if(!tMap.has(key)) tMap.set(key, {key, tag, items:[]});
      tMap.get(key).items.push(r);
    }
    return {cid:c.cid, company:c.company, items:c.items,
      groups:[...tMap.values()].sort((a,b)=>
        b.items.length-a.items.length ||
        (a.tag?.name||'').localeCompare(b.tag?.name||'', 'zh'))};
  }).sort((a,b)=>
    b.items.length-a.items.length ||
    (a.company||'').localeCompare(b.company||'', 'zh'));
}
/* 收起状态：公司级 coSet、标签组级 grpSet，本次会话内记住 */
const remFold = { co:new Set(), grp:new Set() };
const remCoKey  = c => 'c'+c.cid;
const remGrpKey = (c, g) => 'g'+c.cid+'|'+g.key;
function remGroupAmt(items){
  // 收起时也能看到这一组的大概金额（同币种合并展示，多币种只显示笔数）
  const byCur = new Map();
  for(const r of items){
    const cur = r.currency || '';
    byCur.set(cur, (byCur.get(cur)||0) + (+(r.debit || r.credit) || 0));
  }
  if(byCur.size === 1){
    const [cur, v] = [...byCur.entries()][0];
    return `${cur} ${fmt(v)}`;
  }
  return '';
}
function reminderModalHTML(list){
  const total=list.length;
  if(!total){
    return modalHead('🔔 待办提醒')+`
      <div class="hint" style="padding:18px 0;text-align:center">暂无待跟进流水。</div>
      <div class="modal-actions"><button class="btn" data-action="modal-close">关闭</button></div>`;
  }
  return modalHead(`🔔 待办提醒（${total} 笔）`)+`
    <div id="remListTip" class="rem-tip" style="display:none"></div>
    <div id="remList" style="max-height:62vh;overflow:auto">
    <div class="rem-topline">
      <b>流水跟进 · ${list.length} 笔</b>
      <div class="rem-topbtns">
        <button class="btn sm" data-action="rem-fold-all" data-fold="1">收起流水</button>
        <button class="btn sm" data-action="rem-fold-all" data-fold="0">展开流水</button>
      </div>
    </div>
    ${reminderGroups(list).map(c=>{
      const ck = remCoKey(c), cf = remFold.co.has(ck);
      const sums = remGroupAmt(c.items);
      return `
      <div class="rem-company${cf?' folded':''}">
        <div class="rem-company-head${cf?' folded':''}" data-action="rem-fold-co" data-key="${ck}"
             title="${cf?'点击展开这家公司':'点击收起这家公司'}">
          <span class="fold-caret">${cf?'▸':'▾'}</span>
          <span class="rem-co-name">🏢 ${esc(c.company)}</span>
          <span class="muted small">${c.items.length} 笔</span>
          ${sums?`<span class="muted small">· ${sums}</span>`:''}
          <span class="muted small">· ${c.groups.length} 类</span>
          <span class="rem-fold-tip">${cf?'展开':'收起'}</span>
        </div>
        <div class="rem-co-body" style="${cf?'display:none':''}">
        ${c.groups.map(g=>{
          const gk = remGrpKey(c, g), gf = remFold.grp.has(gk);
          const gsum = remGroupAmt(g.items);
          return `
          <div class="rem-group${gf?' folded':''}">
            <div class="rem-group-head${gf?' folded':''}" data-action="rem-fold-grp" data-key="${gk}"
                 title="${gf?'点击展开这一组':'点击收起这一组'}">
              <span class="fold-caret">${gf?'▸':'▾'}</span>
              ${g.tag?`<span class="tagchip" style="background:${g.tag.color}">${esc(g.tag.name)}</span>`
                     :'<span class="tagchip" style="background:#f59e0b">📝 备注提醒</span>'}
              <span class="muted small">${g.items.length} 笔</span>
              ${gsum?`<span class="muted small">· ${gsum}</span>`:''}
              <span class="rem-fold-tip">${gf?'展开':'收起'}</span>
            </div>
            <div class="rem-grp-body" style="${gf?'display:none':''}">
            ${g.items.map(r=>`
              <div class="note-remind-item" data-rid="${r.id}">
                <div class="nr-info" data-action="note-detail" data-id="${r.id}"
                     title="点击任意文字查看详情">
                  <div class="nr-line">
                    <b>${esc(r.date)}</b>　<span class="muted">${esc(r.account_name)}</span>
                    ${r.pending ? '<span class="nr-pend on">未兑现</span>'
                                : '<span class="nr-pend">已兑现</span>'}
                  </div>
                  <div class="nr-line">${esc(r.description)}
                    ${(r.debit||r.credit) ? `<b class="${r.debit?'green':'red'}" style="margin-left:6px">${fmt(r.debit||r.credit)}</b>` : ''}</div>
                  <div class="nr-line nr-note">${tagChips(r.tags)}${r.note?`<span>📝 ${esc(r.note)}</span>`:''}</div>
                </div>
                <button class="btn sm primary" data-action="note-detail" data-id="${r.id}">详情</button>
                <label class="small" title="确认后将清空该笔的备注和标签" style="display:flex;align-items:center;gap:5px;cursor:pointer;white-space:nowrap">
                  <input type="checkbox" data-change="note-dismiss" data-id="${r.id}" style="width:15px;height:15px">不再提示</label>
              </div>`).join('')}
            </div>
          </div>`;
        }).join('')}
        </div>
      </div>`;
    }).join('')}
    </div>
    <div class="modal-actions"><button class="btn" data-action="modal-close">关闭</button></div>`;
}
/* 不重绘、就地切换一组的收起状态（保住滚动位置） */
function applyRemFold(head, folded){
  head.classList.toggle('folded', folded);
  const caret = head.querySelector('.fold-caret');
  if(caret) caret.textContent = folded ? '▸' : '▾';
  const tip = head.querySelector('.rem-fold-tip');
  if(tip) tip.textContent = folded ? '展开' : '收起';
  const body = head.nextElementSibling;
  if(body) body.style.display = folded ? 'none' : '';
  const wrap = head.closest('.rem-group') || head.closest('.rem-company');
  if(wrap) wrap.classList.toggle('folded', folded);
  head.title = folded ? '点击展开' : '点击收起';
}
/* 详情弹窗里的标签选择器（点一下切换选中） */
function remTagChipsHTML(sel){
  const tags = S.tags || [];
  if(!tags.length) return '<span class="muted small">还没有标签，可到「公司与账户」页新建</span>';
  return tags.map(t=>{
    const on = sel.has(t.id);
    return `<span class="tagchip rem-tag${on?' on':''}" data-action="rem-tag-toggle"
      data-id="${t.id}" data-name="${esc(t.name)}" style="background:${t.color}"
      >${on?'✓ ':''}${esc(t.name)}</span>`;
  }).join('');
}
/* 当前详情页的编辑草稿：{id, note, tagIds:Set, baseNote, baseTags}
   base* 是"服务端已知值"，用来判断有没有未保存改动 */
let remDraft = null;
function remDraftOf(r){
  if(!remDraft || remDraft.id !== r.id){
    const tags = (r.tags||[]).map(t=>t.id);
    remDraft = {id: r.id, note: r.note || '', tagIds: new Set(tags),
                baseNote: r.note || '', baseTags: tags.slice()};
  }
  return remDraft;
}
function remIsDirty(){
  if(!remDraft) return false;
  const a = (remDraft.baseTags||[]).slice().sort().join(',');
  const b = [...remDraft.tagIds].sort().join(',');
  return a !== b || (remDraft.note||'') !== (remDraft.baseNote||'');
}
function syncRemSaveBtn(){
  const btn = $('#remSaveBtn');
  if(!btn) return;
  const dirty = remIsDirty();
  btn.className = 'btn' + (dirty ? ' primary' : '');
  btn.textContent = dirty ? '立即保存' : '保存';
  btn.disabled = !dirty;
}
/* 点「立即保存」才落库；存完关掉详情、回到提醒列表 */
async function doRemSave(r){
  if(!remDraft || remDraft.id !== r.id) return false;
  const payload = {note: remDraft.note || '', tag_ids: [...remDraft.tagIds]};
  try{
    await jput('/api/entries/'+r.id, payload);
  }catch(err){
    alert('保存失败：'+err.message);
    return false;
  }
  const cleared = !(payload.note||'').trim() && payload.tag_ids.length === 0;
  remDraft = null;
  invalidateCaches();     // 未兑现的日期会被后端同步成今天，日记账缓存要作废
  await loadReminders();
  const still = (S.reminders||[]).some(x=>x.id === r.id);
  renderReminderModal();
  if(!still && cleared){
    remListTip('已保存。这笔已无标签和备注，所以从提醒列表移除了。');
  }
  return true;
}
function remListTip(msg){
  const box = $('#remListTip');
  if(!box) return;
  box.textContent = msg;
  box.style.display = 'block';
  clearTimeout(remListTip._t);
  remListTip._t = setTimeout(()=>{ box.style.display = 'none'; }, 3200);
}
function bindRemNote(r){
  const ta = $('#remNote');
  if(!ta) return;
  ta.addEventListener('input', ()=>{
    remDraftOf(r).note = ta.value;
    syncRemSaveBtn();
  });
}
/* 单笔详情弹窗：就地看全部字段 + 改兑现状态 + 改标签备注，不跳日记账 */
function reminderDetailHTML(r){
  const isIn = !!(r.debit);
  const amt = r.debit || r.credit || 0;
  const d = remDraftOf(r);
  const line = (k, v) => (v === '' || v === null || v === undefined)
    ? '' : `<div class="rd-row"><span class="rd-k">${k}</span><span class="rd-v">${esc(String(v))}</span></div>`;
  const acct = (r.account_name || '') + (r.currency ? `（${r.currency}）` : '');
  return modalHead('📄 流水详情') + `
    <div class="rd">
      <div class="rd-top">
        <div class="rd-amt ${isIn?'green':'red'}">${isIn?'＋':'－'} ${r.currency||''} ${fmt(amt)}</div>
        <div class="rd-sub">${esc(r.date||'')}　${esc(r.company_name||'')}</div>
      </div>
      ${line('摘要', r.description)}
      ${line('对方', r.party)}
      ${line('项目', r.project)}
      ${line('账户', acct)}
      ${line('支票号', r.check_no)}
      <div class="rd-row edit"><span class="rd-k">标签</span>
        <span class="rd-v">
          <div class="rem-tagbox" id="remTagBox">${remTagChipsHTML(d.tagIds)}</div>
          <div class="muted small mt4" style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
            点标签即增删，改完点「立即保存」
            <button class="btn sm" data-action="rem-tag-new">＋ 新标签</button>
          </div>
        </span>
      </div>
      <div class="rd-row edit"><span class="rd-k">备注</span>
        <span class="rd-v">
          <textarea class="inp" id="remNote" rows="2"
            placeholder="例如：待客户确认、下月跟进、款项用途…">${esc(d.note)}</textarea>
        </span>
      </div>
      <div class="rd-row"><span class="rd-k">兑现状态</span>
        <span class="rd-v">
          <span class="nr-pend ${r.pending?'on':''}">${r.pending?'未兑现 / 未到账':'已兑现'}</span>
          <button class="btn sm" data-action="note-toggle-pending" data-id="${r.id}"
            data-pending="${r.pending?1:0}">${r.pending?'标记为已兑现':'标记为未兑现'}</button>
        </span>
      </div>
      <div class="rd-row"><span class="rd-k">流水号</span><span class="rd-v muted">#${r.id}</span></div>
    </div>
    <div class="modal-actions">
      <button class="btn" data-action="note-back">← 返回提醒列表</button>
      <button class="btn" data-action="rem-save" data-id="${r.id}" id="remSaveBtn"
        ${remIsDirty()?'':'disabled'}>${remIsDirty()?'立即保存':'保存'}</button>
      <button class="btn" data-action="note-close">关闭</button>
    </div>`;
}
/* 记住提醒列表的滚动位置，重绘后回到原处 */
let remScrollTop = 0;
function renderReminderModal(resetScroll){
  const list = activeReminders();
  if(resetScroll){
    remScrollTop = 0;
  }else{
    const old = $('#remList');
    if(old) remScrollTop = old.scrollTop;
  }
  modalBox.innerHTML = reminderModalHTML(list);
  renderRemBadge();
  const box = $('#remList');
  if(!box) return;
  box.scrollTop = remScrollTop;
  requestAnimationFrame(()=>{ if(box.isConnected) box.scrollTop = remScrollTop; });
  box.addEventListener('scroll', ()=>{ remScrollTop = box.scrollTop; });
  box.addEventListener('change', async ev=>{
    const cb = ev.target.closest('[data-change="note-dismiss"]');
    if(!cb) return;
    if(!cb.checked) return;
    const r = list.find(x=>x.id===+cb.dataset.id);
    if(!r) return;
    if(!confirm('勾选“不再提示”将同时清空该笔流水的备注和标签，且无法撤销。\n\n确定清除并移除提醒？')){
      cb.checked = false; return;
    }
    try{
      await jpost('/api/entries/'+r.id+'/clear-marks', {});
    }catch(err){
      cb.checked = false; alert('清除失败：'+err.message); return;
    }
    await loadReminders();
    renderReminderModal();
  });
}
function openReminderModal(){
  overlay.classList.remove('hidden');
  renderReminderModal(true);
  modalBox.scrollTop=0;
  try{
    if(activeReminders().length)sessionStorage.setItem(REM_POP_KEY,'1');
  }catch{}
}
async function refreshBootstrap(){
  const b = await api('/api/bootstrap');
  S.companies=b.companies; S.accounts=b.accounts; S.tags=b.tags;
  S.rates=b.rates; S.today=b.today; S.range=b.entry_range||null;
  S.depCounts=b.dep_counts||{};
  S.depAlerts = b.dep_alerts || {due:0, soon:0};
  if(S.company !== 'all' && !S.companies.find(c=>c.id===S.company)) S.company=S.companies[0]?.id ?? null;
  paintCompanySelect();
  renderDepBadge();
  renderRemBadge();
}
/* 对方单位档案：给记账表单的 datalist 做候选，也留着给档案库页用 */
async function loadPartyOptions(){
  try{ S.parties = (await api('/api/parties')) || []; }
  catch(e){ S.parties = []; }
  const dl = $('#dlParties');
  if(dl) dl.innerHTML = S.parties
    .map(p=>`<option value="${esc(p.name)}"></option>`).join('');
}
/* 只有未来 1–10 天内到期的存单触发侧栏警告，列表仍按原来的 30 天显示状态。 */
function renderDepBadge(){
  const btn = $('#nav [data-view="deposits"]');
  if(!btn) return;
  const count = (S.depAlerts.items||[]).filter(d=>{
    const days = dayDiff(d.end_date,S.today);
    return days>=1 && days<=10;
  }).length;
  let badge = btn.querySelector('.nav-badge');
  if(!count){ badge?.remove(); return; }
  if(!badge){ badge=document.createElement('span'); btn.appendChild(badge); }
  badge.className='nav-badge danger';
  badge.textContent=count;
  badge.title=`${count} 笔定期存款将在未来 10 天内到期`;
  badge.setAttribute('aria-label',badge.title);
}
function bindStatic(){
  $('#companySelect').addEventListener('change', e=>{
    const v = e.target.value;
    const all = (v === 'all');
    Desk.depart(S.view);
    S.company = all ? 'all' : (Number(v)||null);
    jrPickOpen = false;
    jrPickPinned = false;
    // 切到具体公司且当前账户不属于它 → 清空，账户在 renderJournal 里按
    // 「这家公司上次看的账户」恢复（没记录才退回第一个银行账户）
    if(!all && S.view==='journal' && accById(S.jr.accId)?.company_id !== S.company){
      S.jr = {accId:null,account:null,entries:[],loaded:false,from:'',to:'',preset:'thisMonth',q:'',status:'',tagId:''};
    }
    switchView(S.view);
  });
  // 点面板外收起账户选择器
  document.addEventListener('click', e=>{
    if(!jrPickOpen) return;
    if(!document.contains(e.target)) return;   // 面板刚被重绘，忽略这次冒泡
    if(e.target.closest('#jrAccPick')) return;
    jrPickOpen = false;
    jrPickPinned = false;
    paintJrPick();
  });
  $('#globalSearch').addEventListener('keydown', e=>{
    if(e.key==='Enter' && e.target.value.trim()) globalSearch(e.target.value.trim());
  });
  /* 档案库搜索：停手再查，别每敲一个字就重画一遍表格 */
  $('#content').addEventListener('input', e=>{
    if(S.view !== 'files' || e.target.id !== 'filesQ') return;
    filesQ = e.target.value.trim();
    clearTimeout(bindStatic._fqT);
    bindStatic._fqT = setTimeout(()=>{ filesPaint(); }, 260);
  });
}

/* ============ 通用小部件 ============ */
function tagChips(tags, sel=false){
  return (tags||[]).map(t=>
    `<span class="tagchip ${sel?'sel':''}" style="background:${t.color}" title="${esc(t.name)}">${esc(t.name)}</span>`).join('');
}
function curChip(cur){ return `<span class="cur-chip">${esc(cur)}</span>`; }
function badge(entry){
  const gi = entry.group_in ? '<span class="badge grp">集团下拨</span> ' : '';
  return gi + (entry.pending ? '<span class="badge pend">未兑现/未到账</span>'
                             : '<span class="badge ok">已入账</span>');
}

/* ================================================================
   总览看板
================================================================ */
async function renderDashboard(){
  const c = $('#content');
  if(!S.company){ c.innerHTML = '<div class="card empty-hint">请先在"公司与账户"中新建公司</div>'; return; }
  const d = await api('/api/dashboard' + (isAllCo() ? '' : '?company_id=' + S.company));
  const comp = compById(S.company);
  const rate = a => accRate(a);

  const accCard = a => {
    const isCash = (a.kind||'bank')==='cash';
    return `
      <div class="card">
        <div class="row spread">
          <b>${esc(a.name)}</b><span class="cur-chip">${esc(a.currency)}</span>
        </div>
        ${a.account_no?`<div class="small muted acct-no" style="margin:3px 0 8px" title="账号">${esc(a.account_no)}</div>`:'<div style="height:8px"></div>'}
        <div style="font-size:21px;font-weight:700" class="num ${isCash?'':'green'}">${fmt(a.bank_bal)}</div>
        <div class="small muted num">${isCash?'账面余额':'银行余额（实际）'}</div>
        <div class="small mt">
          ${a.pending_credit>0?`未兑现支票<b class="num amber" style="float:right">－${fmt(a.pending_credit)}</b><br>`:''}
          ${a.pending_debit>0?`未到账收入<b class="num green" style="float:right">＋${fmt(a.pending_debit)}</b><br>`:''}
          ${(a.pending_credit>0||a.pending_debit>0)?`预计余额（本币）<b class="num" style="float:right">${fmt(a.book)}</b><br>`:''}
          折 MOP<b class="num" style="float:right">${fmtI(a.book*rate(a))}</b>
        </div>
        <div class="row mt" style="gap:8px">
          <button class="btn sm" data-action="goto-journal" data-id="${a.id}">查看流水</button>
          ${isCash
            ? `<button class="btn sm" data-action="cash-add" data-cur="${esc(a.currency)}"${isAllCo()?' disabled title="请先选择具体公司"':''}>盘点</button>`
            : `<button class="btn sm" data-action="planner" data-id="${a.id}">资金规划</button>`}
        </div>
      </div>`;
  };
  const kindBlock = (list, coId) => kindGroups(list).map(g=>{
    const ck = 'co:' + coId + ':' + g.k;
    const col = dashCollapsedKind.has(ck);
    return `
        <button type="button" class="acc-kind-head${col?' col':''}" data-action="dash-kind" data-key="${ck}">
          <span class="apick-chv">${col?'▸':'▾'}</span>${g.icon} ${g.label}<span class="hint">${g.items.length} 个</span>
        </button>
        ${col ? '' : `<div class="grid-cards">${g.items.map(accCard).join('')}</div>`}`;
  }).join('');
  const cardsHTML = isAllCo()
    ? (S.companies.map(cp=>{
        const list = d.accounts.filter(a=>a.company_id===cp.id);
        if(!list.length) return '';
        const sub = list.reduce((s,a)=>s+a.book*rate(a),0);
        return `<div class="co-group-head">🏢 ${esc(cp.name)}
            <span class="hint">${list.length} 个账户　折 MOP ${fmtI(sub)}</span></div>
          ${kindBlock(list, cp.id)}`;
      }).join('') || '<div class="card empty-hint">还没有账户</div>')
    : (kindBlock(d.accounts, S.company) || '<div class="card empty-hint">该公司还没有账户，去"公司与账户"添加</div>');

  // 看板只留「账户余额」卡片；顶部 KPI 概览、提醒条与收支柱状图已按要求去掉
  c.innerHTML = `
  <div class="section-title">${esc(isAllCo()?'全部公司':(comp?.name||''))} · 账户余额</div>
  ${cardsHTML}

  <div class="section-title">定期存款概览</div>
  <div class="card" style="padding:0">
    <table class="tbl"><thead><tr>
      <th>银行</th><th>定单号</th><th>币别</th><th class="num">本金</th><th>存期</th>
      <th class="num">年利率</th><th>到期日</th><th class="num">到期利息</th><th>状态</th>
    </tr></thead><tbody>
    ${d.deposits.map(x=>{
      const it = depInterestOf(x);
      const st = depStatus(x);
      return `<tr class="${st.row}"><td>${esc(x.bank)}</td><td>${esc(x.order_no)}</td><td>${esc(x.currency)}</td>
        <td class="num">${fmt(x.principal)}</td><td>${esc(x.period)}</td>
        <td class="num">${(x.rate*100).toFixed(2)}%</td><td>${esc(x.end_date)}</td>
        <td class="num">${fmt(it)}</td>
        <td>${st.label}</td></tr>`;
    }).join('') || '<tr><td colspan="9" class="empty-hint">无定期存款记录</td></tr>'}
    </tbody></table>
  </div>`;
}

/* ================================================================
   现金管理（库存现金 + 盘点表）
================================================================ */
const CASH_DENOMS = [1000,500,100,50,20,10,5,2,1,0.5,0.2,0.1];
const CUR_LABEL = {MOP:'澳门币 MOP', HKD:'港币 HKD', CNY:'人民币 CNY'};
let cashDate = '';            // 余额／新建盘点的默认日期
const ccNum = v => { const n = parseFloat(v); return isFinite(n) ? n : 0; };

/* 按公司分组：表格行按 data-co 隐藏 / 卡片区隐藏后一块 */
/* 日记账分段收起：只切明细行的 display，不重绘（滚动位置不丢） */
function toggleJrSec(sec){
  const folded = !!jrFold[sec];
  // 段头由下面的 group-row 分支单独处理，这里只藏明细（含按月分组头、空态行）
  $$(`#jrTable tr[data-sec="${sec}"]:not(.group-row)`).forEach(tr=>{ tr.style.display = folded ? 'none' : ''; });
  $$(`#jrTable tr.group-row[data-sec="${sec}"]`).forEach(head=>{
    head.classList.toggle('folded', folded);
    const caret = head.querySelector('.fold-caret');
    if(caret) caret.textContent = folded ? '▸' : '▾';
    const tip = head.querySelector('.co-fold-tip');
    if(tip) tip.textContent = folded ? '展开' : '收起';
  });
}

function toggleCoFold(head, folded, coId){
  head.classList.toggle('folded', folded);
  const caret = head.querySelector('.fold-caret');
  if(caret) caret.textContent = folded ? '▸' : '▾';
  const tip = head.querySelector('.co-fold-tip');
  if(tip) tip.textContent = folded ? '展开' : '收起';
  if(head.tagName === 'TR'){
    document.querySelectorAll(`tr[data-co="${coId}"]`).forEach(tr=>{
      tr.style.display = folded ? 'none' : '';
    });
  }else if(head.nextElementSibling){
    head.nextElementSibling.style.display = folded ? 'none' : '';
  }
}

async function renderCash(){
  const c = $('#content');
  if(!S.company){ c.innerHTML = '<div class="card empty-hint">请先在"公司与账户"中新建公司</div>'; return; }
  if(!cashDate) cashDate = S.today;
  const allCo = isAllCo();
  const cashAccs = coAccs().filter(a=>a.kind==='cash');
  const [book, counts] = await Promise.all([
    api(`/api/cash/book?${coParam()}&date=${cashDate}`),
    api(`/api/cash/counts?${coParam()}`),
  ]);
  const books = book.accounts || [];
  const totalMop = books.reduce((s,a)=>s + a.book*rateOf(a.currency), 0);
  const last = counts[0] || null;
  const todayCount = counts.find(x=>x.count_date === cashDate);

  c.innerHTML = `
  <div class="toolbar">
    <label class="hint" style="display:flex;align-items:center;gap:6px">余额截至
      <input type="date" id="cashDate" class="inp" data-change="cash-date" value="${esc(cashDate)}" style="width:140px"></label>
    <span class="sep"></span>
    <button class="btn primary" data-action="cash-add"${allCo?' disabled title="盘点单要归属到某个公司，请先选择具体公司"':''}>＋ 新建盘点</button>
    ${allCo
      ? `<span class="btn" style="opacity:.45;cursor:not-allowed" title="导出盘点表需要指定公司">导出 Excel</span>`
      : `<button class="btn" data-action="cash-export">导出 Excel</button>`}
    <button class="btn" data-action="cash-goto-journal">现金流水</button>
    <span class="hint">按面额录入张数后，自动计算实有金额和差额。</span>
  </div>

  ${!cashAccs.length ? `<div class="card empty-hint">${allCo?'':'该公司'}还没有库存现金账户。去「公司与账户」新增账户，类型选<b>现金</b>（建议按币种各建一个）。</div>` : ''}

  <div class="kpis">
    <div class="kpi"><div class="k-label">库存现金（折 MOP）</div>
      <div class="k-value">MOP ${fmtI(totalMop)}</div>
      <div class="k-sub">${books.length?books.map(a=>`${esc(a.currency)} ${fmt(a.book)}`).join('　'):'暂无现金账户'}</div></div>
    <div class="kpi"><div class="k-label">最近盘点</div>
      <div class="k-value" style="font-size:20px">${last?esc(last.count_date):'—'}</div>
      <div class="k-sub">${last?`差异 <b class="${Math.abs(last.diff_total)>0.005?'red':'green'}">${fmt(last.diff_total)}</b> 折 MOP　${esc(last.person||'')}`:'还没有盘点记录'}</div></div>
    <div class="kpi"><div class="k-label">账面 vs 实有（最近）</div>
      <div class="k-value" style="font-size:20px">${last?fmtI(last.actual_total):'—'}</div>
      <div class="k-sub">${last?`账面 ${fmtI(last.book_total)}　${last.diff_total>0.005?'盘盈':(last.diff_total<-0.005?'盘亏':'账实相符')}`:'—'}</div></div>
  </div>

  <div class="section-title">现金账户余额（截至 ${esc(cashDate||'—')}）</div>
  ${allCo
    ? (S.companies.map(cp=>{
        const list = books.filter(a=>a.company_id===cp.id);
        if(!list.length) return '';
        const folded = cashFoldCo.has(cp.id);
        const sub = list.reduce((s,a)=>s+a.book*rateOf(a.currency),0);
        return `<div class="co-group-head foldable${folded?' folded':''}" data-action="cash-fold-co" data-key="${cp.id}">
            <span class="fold-caret">${folded?'▸':'▾'}</span>
            <span>🏢 ${esc(cp.name)}</span>
            <span class="hint">${list.length} 个现金账户　折 MOP ${fmtI(sub)}</span>
            <span class="co-fold-tip">${folded?'展开':'收起'}</span>
          </div>
          <div class="grid-cards co-body" style="${folded?'display:none':''}">${list.map(cashCard).join('')}</div>`;
      }).join('') || '<div class="card empty-hint">暂无现金账户</div>')
    : `<div class="grid-cards">${books.map(cashCard).join('') || '<div class="card empty-hint">暂无现金账户</div>'}</div>`}

  <div class="section-title">现金盘点记录（${counts.length} 张）</div>
  <div class="card" style="padding:0">
    <table class="tbl"><thead><tr>
      <th>盘点日期</th><th>币种</th><th class="num">账面应有</th><th class="num">盘点实有</th>
      <th class="num">差异</th><th class="num">白条抵库</th><th>盘点人</th><th>监盘人</th><th></th>
    </tr></thead><tbody>
    ${(allCo
      ? (S.companies.map(cp=>{
          const list = counts.filter(x=>x.company_id===cp.id);
          if(!list.length) return '';
          const folded = cashFoldCo.has(cp.id);
          const curs = [...new Set(list.flatMap(x=>x.items.map(i=>i.currency)))];
          const diffN = list.filter(x=>Math.abs(x.diff_total)>0.005).length;
          return `<tr class="group-row foldable${folded?' folded':''}" data-action="cash-fold-co" data-key="${cp.id}" style="cursor:pointer">
              <td colspan="9"><span class="fold-caret">${folded?'▸':'▾'}</span>🏢 ${esc(cp.name)}
                <span class="hint">${list.length} 张　${curs.map(c=>esc(c)).join(' · ')}${diffN?`　${diffN} 张有差异`:''}</span>
                <span class="co-fold-tip">${folded?'展开':'收起'}</span></td></tr>`
            + list.map(x=>ccRow(x, cp.id)).join('');
        }).join('') || `<tr><td colspan="9" class="empty-hint">还没有盘点记录，点右上角「＋ 新建盘点」按面额录入</td></tr>`)
      : (counts.map(ccRow).join('') || `<tr><td colspan="9" class="empty-hint">还没有盘点记录，点右上角「＋ 新建盘点」按面额录入</td></tr>`))}
    </tbody></table>
  </div>
  <div class="hint mt">盘点口径：账面应有 = 上一日账面库存 ＋ 未记账传票收入 － 未记账传票付出；盘点实有 = 各面额张数合计；差异 = 实有 － 账面应有（另列白条抵库）。金额为折 MOP 汇总。${allCo?'　按公司分组，点公司行可收起。':''}</div>`;
}

/* 现金账户卡片 */
function cashCard(a){
  return `
  <div class="card">
    <div class="row spread"><b>${esc(a.name)}</b><span class="cur-chip">${esc(a.currency)}</span></div>
    <div class="small muted" style="margin:3px 0 8px">现金库　　期初 ${esc(a.opening_date||'—')} ${fmt(a.opening)}</div>
    <div style="font-size:21px;font-weight:700" class="num">${fmt(a.book)}</div>
    <div class="small muted num">账面余额　流水 ${a.entry_count} 笔</div>
    <div class="small mt">折 MOP<b class="num" style="float:right">${fmtI(a.book*rateOf(a.currency))}</b></div>
    <div class="row mt" style="gap:8px">
      <button class="btn sm" data-action="cash-acc-journal" data-id="${a.id}">查看流水</button>
      <button class="btn sm" data-action="cash-add" data-cur="${esc(a.currency)}"${isAllCo()?' disabled title="请先选择具体公司"':''}>盘点</button>
    </div>
  </div>`;
}

/* 盘点记录一行 */
function ccRow(x, coId){
  const d = x.diff_total;
  const coTip = '';
  return `<tr data-action="cash-edit" data-id="${x.id}" style="cursor:pointer"${coId?` data-co="${coId}"`:''}>
    <td style="white-space:nowrap"><b>${esc(x.count_date)}</b>${x.count_date===cashDate?' <span class="cur-chip">当日在看</span>':''}${coTip}</td>
    <td>${x.items.map(i=>`<span class="cur-chip">${esc(i.currency)}</span>`).join(' ')}</td>
    <td class="num">${fmt(x.book_total)}</td>
    <td class="num">${fmt(x.actual_total)}</td>
    <td class="num ${Math.abs(d)>0.005?(d>0?'green':'red'):''}" style="font-weight:${Math.abs(d)>0.005?700:400}">${d>0.005?'+':''}${fmt(d)}</td>
    <td class="num">${x.white_total?fmt(x.white_total):'—'}</td>
    <td>${esc(x.person||'—')}</td>
    <td>${esc(x.supervisor||'—')}</td>
    <td style="white-space:nowrap">
      <button class="btn sm" data-action="cash-edit" data-id="${x.id}">查看/编辑</button>
      <button class="btn sm" data-action="cash-copy" data-id="${x.id}" title="按这张单的币种、面额张数、人员新建一张">复制</button>
      <button class="btn sm danger" data-action="cash-del" data-id="${x.id}">删除</button>
    </td></tr>`;
}

function cashBlockHTML(it){
  const cur = it.currency;
  const qmap = {};
  (it.denoms||[]).forEach(d=>{ qmap[+d.denom] = +d.qty; });
  return `
  <div class="cc-block" data-cur="${esc(cur)}" data-actual="${it.actual||0}">
    <div class="cc-head"><b>${esc(CUR_LABEL[cur]||cur)}</b>
      <span class="cc-badge" data-role="diff">差异 0.00</span></div>
    <div class="cc-fields">
      <label>上一日账面<input class="inp mini cc-f" data-f="prev_book" type="number" step="0.01" value="${it.prev_book||''}"></label>
      <label>未记账收入<input class="inp mini cc-f" data-f="unposted_in" type="number" step="0.01" value="${it.unposted_in||''}"></label>
      <label>未记账付出<input class="inp mini cc-f" data-f="unposted_out" type="number" step="0.01" value="${it.unposted_out||''}"></label>
      <label>白条抵库<input class="inp mini cc-f" data-f="white" type="number" step="0.01" value="${it.white||''}"></label>
      <span class="cc-calc">账面应有<b data-role="book">0.00</b></span>
      <span class="cc-calc">盘点实有<b data-role="actual">0.00</b></span>
    </div>
    <div class="cc-denoms">
      ${CASH_DENOMS.map(d=>`<label class="cc-den"><span>${d}</span>
        <input class="inp mini cc-qty" type="number" min="0" step="1" data-denom="${d}" value="${qmap[d]||''}" placeholder="0">
        <em data-role="amt">0.00</em></label>`).join('')}
    </div>
    <label class="cc-reason">差异原因<input class="inp" data-f="reason" value="${esc(it.reason||'')}" placeholder="如：白条抵库、找零备用金未入账…"></label>
  </div>`;
}

async function openCashCount(id, copyId){
  let head = {count_date:cashDate||S.today, person:'', supervisor:'', note:''};
  let items = [];
  let src = null;                       // 复制来源单
  // 「全部公司」下也有把手的单据：一律用单据自己的公司，绝不能写成 'all'
  let coId = isAllCo() ? null : S.company;
  if(id){
    const d = await api('/api/cash/counts/'+id);
    head = d.count; items = d.items || [];
    coId = d.count.company_id ?? coId;
  }else if(copyId){
    // 复制以新增：带上原单的币种、面额张数、差异原因、人员；日期改今天，账面数按新日期重算
    const d = await api('/api/cash/counts/'+copyId);
    src = d.count;
    coId = d.count.company_id ?? coId;
    head = {count_date:S.today, person:d.count.person || '',
            supervisor:d.count.supervisor || '', note:''};
    items = (d.items || []).map(it=>({...it}));
    const b = await api(`/api/cash/book?company_id=${coId}&date=${head.count_date}`);
    const bookMap = {};
    (b.accounts||[]).forEach(a=>{ bookMap[a.currency] = a.book; });
    items.forEach(it=>{
      if(bookMap[it.currency] !== undefined) it.prev_book = bookMap[it.currency];
    });
  }else{
    const b = await api(`/api/cash/book?company_id=${coId}&date=${head.count_date}`);
    items = (b.accounts||[]).map(a=>({currency:a.currency, prev_book:a.book,
      unposted_in:0, unposted_out:0, white:0, reason:'', denoms:[]}));
  }
  if(!items.length){
    alert('该公司还没有库存现金账户，请先在「公司与账户」里新增类型为"现金"的账户。');
    return;
  }
  items.sort((a,b)=>['MOP','HKD','CNY'].indexOf(a.currency)-['MOP','HKD','CNY'].indexOf(b.currency));
  const title = id ? '编辑盘点单'
    : (src ? `复制新建盘点（来源 ${esc(src.count_date)}）` : '新建现金盘点');
  openModal(modalHead(title)+`
    ${src ? `<div class="hint" style="margin:-4px 0 10px">已带上原单的币种、面额张数与人员；账面数按新盘点日期重算，日期和张数请按实际改。改了日期会自动刷新账面。</div>` : ''}
    <form id="ccForm" data-id="${id||''}">
      <div class="form-grid">
        <div class="field"><label>盘点日期 *</label>
          <input class="inp" type="date" name="count_date" value="${esc(head.count_date)}" required></div>
        <div class="field"><label>盘点人</label><input class="inp" name="person" value="${esc(head.person||'')}"></div>
        <div class="field"><label>监盘人</label><input class="inp" name="supervisor" value="${esc(head.supervisor||'')}"></div>
        <div class="field full"><label>备注</label><input class="inp" name="note" value="${esc(head.note||'')}"></div>
      </div>
      <div class="cc-list">${items.map(cashBlockHTML).join('')}</div>
      <div class="cc-total">
        <span>账面应有 <b id="ccBookT">0.00</b></span>
        <span>盘点实有 <b id="ccActT">0.00</b></span>
        <span>差异 <b id="ccDiffT">0.00</b></span>
        <span class="muted small">（折 MOP，按设置里的汇率）</span>
      </div>
      <div class="modal-actions">
        ${id ? `<button type="button" class="btn" data-action="cash-export" data-id="${id}">导出这张</button>
                <button type="button" class="btn" data-action="cash-copy" data-id="${id}">复制为新单</button>` : ''}
        <button type="button" class="btn" data-action="modal-close">取消</button>
        <button type="submit" class="btn primary">保存盘点单</button>
      </div>
    </form>`);
  ccRecalc();
  modalBox.style.width = 'min(1040px, 96vw)';
  $('#ccForm').addEventListener('input', e=>{
    if(e.target.classList.contains('cc-qty') || e.target.classList.contains('cc-f')) ccRecalc();
  });
  // 复制模式下改日期：自动把「上一日账面」刷成新日期的账面余额
  if(src){
    const dateInp = $('#ccForm [name="count_date"]');
    if(dateInp) dateInp.addEventListener('change', async ()=>{
      const d = dateInp.value;
      if(!d) return;
      try{
        const b = await api(`/api/cash/book?company_id=${coId}&date=${d}`);
        const bookMap = {};
        (b.accounts||[]).forEach(a=>{ bookMap[a.currency] = a.book; });
        $$('#ccForm .cc-block').forEach(blk=>{
          const cur = blk.dataset.cur;
          if(bookMap[cur] === undefined) return;
          const inp = blk.querySelector('[data-f="prev_book"]');
          if(inp) inp.value = bookMap[cur];
        });
        ccRecalc();
      }catch(err){ /* 取不到就保留原值 */ }
    });
  }
  $('#ccForm').addEventListener('submit', async ev=>{
    ev.preventDefault();
    const f = new FormData(ev.target);
    const body = {
      company_id: coId,
      count_date: f.get('count_date'),
      person: f.get('person') || '',
      supervisor: f.get('supervisor') || '',
      note: f.get('note') || '',
      items: $$('#ccForm .cc-block').map(b=>({
        currency: b.dataset.cur,
        prev_book: ccNum(b.querySelector('[data-f="prev_book"]')?.value),
        unposted_in: ccNum(b.querySelector('[data-f="unposted_in"]')?.value),
        unposted_out: ccNum(b.querySelector('[data-f="unposted_out"]')?.value),
        white: ccNum(b.querySelector('[data-f="white"]')?.value),
        actual: ccNum(b.querySelector('[data-role="actual"]')?.textContent.replace(/,/g,'')),
        reason: b.querySelector('[data-f="reason"]')?.value || '',
        denoms: $$('.cc-qty', b).filter(x=>ccNum(x.value)>0)
                  .map(x=>({denom:+x.dataset.denom, qty:ccNum(x.value)})),
      })),
    };
    try{
      if(id) await jput('/api/cash/counts/'+id, body);
      else await jpost('/api/cash/counts', body);
      closeModal(); renderCash();
    }catch(err){ alert(err.message); }
  });
}

/* 盘点表导出：可选期间，默认全部；后端出三个工作表 */
function openCashExport(){
  const cn = compById(S.company)?.name || '';
  openModal(modalHead('📥 导出盘点表')+`
    <form id="ceForm">
      <div class="hint" style="margin:0 0 10px;line-height:1.8">
        导出 <b>${esc(cn)}</b> 的现金盘点表（Excel），含三个工作表：<br>
        <b>盘点汇总</b>（一张单一行，金额折 MOP，含合计）· <b>盘点明细</b>（原币逐币种）·
        <b>面额明细</b>（张数 × 面额）
      </div>
      <div class="form-grid">
        <div class="field"><label>开始日期</label><input class="inp" type="date" name="from"></div>
        <div class="field"><label>结束日期</label><input class="inp" type="date" name="to"></div>
      </div>
      <div class="hint mt">留空＝导出全部盘点记录。</div>
      <div class="modal-actions">
        <button type="button" class="btn" data-action="modal-close">取消</button>
        <button type="submit" class="btn primary">开始导出</button>
      </div>
    </form>`);
  modalBox.style.width = 'min(560px, 92vw)';
  $('#ceForm').addEventListener('submit', ev=>{
    ev.preventDefault();
    const f = new FormData(ev.target);
    const q = new URLSearchParams({company_id:String(S.company)});
    if(f.get('from')) q.set('from', f.get('from'));
    if(f.get('to')) q.set('to', f.get('to'));
    location.href = '/api/export/cash-counts?' + q.toString();
    closeModal();
  });
}

function ccRecalc(){
  const fx = cur => rateOf(cur);
  let tBook = 0, tAct = 0;
  $$('#ccForm .cc-block').forEach(b=>{
    const val = f => ccNum(b.querySelector(`[data-f="${f}"]`)?.value);
    const prev = val('prev_book'), unIn = val('unposted_in'),
          unOut = val('unposted_out');
    let actual = 0;
    $$('.cc-qty', b).forEach(inp=>{
      const d = +inp.dataset.denom, q = ccNum(inp.value);
      const amt = d * q;
      actual += amt;
      const em = inp.parentElement.querySelector('[data-role="amt"]');
      if(em) em.textContent = fmt(amt);
    });
    // 没有任何面额张数时，退回已存的实有金额（老数据/直接填金额）
    if(!actual) actual = ccNum(b.dataset.actual);
    const book = prev + unIn - unOut;
    const diff = actual - book;
    b.querySelector('[data-role="book"]').textContent = fmt(book);
    b.querySelector('[data-role="actual"]').textContent = fmt(actual);
    const badge = b.querySelector('[data-role="diff"]');
    badge.textContent = `差异 ${diff>0?'+':''}${fmt(diff)}`;
    badge.className = 'cc-badge' + (Math.abs(diff)>0.005 ? (diff>0?' up':' down') : '');
    tBook += book*fx(b.dataset.cur); tAct += actual*fx(b.dataset.cur);
  });
  const d = tAct - tBook;
  $('#ccBookT').textContent = fmt(tBook);
  $('#ccActT').textContent = fmt(tAct);
  const el = $('#ccDiffT');
  el.textContent = (d>0?'+':'') + fmt(d);
  el.className = Math.abs(d)>0.005 ? (d>0?'green':'red') : '';
}

/* ================================================================
   日记账
================================================================ */
/* 日记账顶部的账户选择器：全部公司时按公司分组、可逐组收起 */
function apickItem(a){
  const on = a.id === S.jr.accId;
  return `<button type="button" class="apick-it${on?' on':''}" data-action="apick-pick" data-id="${a.id}">
      <span class="apick-it-ico">${a.kind==='cash'?'💵':'🏦'}</span>
      <span class="apick-it-nm">${esc(a.name)}</span>
      <span class="apick-it-cur">${esc(a.currency)}</span>
      ${on?'<span class="apick-tick">✓</span>':''}
    </button>`;
}
/* 账户统一按「银行 / 现金」分两段：银行在前、现金在后（账户选择器、看板、下拉共用） */
function kindGroups(list){
  return [
    {k:'bank', label:'银行账户', icon:'🏦', items:list.filter(a=>(a.kind||'bank')!=='cash')},
    {k:'cash', label:'库存现金', icon:'💵', items:list.filter(a=>(a.kind||'bank')==='cash')},
  ].filter(g=>g.items.length);
}
/* 公司内部再按「银行账户 / 库存现金」分两段，银行在上、现金在下；点小标题可收起 */
function apickGroups(list, key){
  return kindGroups(list).map(g=>{
    const ck = key + ':' + g.k;
    const col = jrCollapsedKind.has(ck);
    return `<div class="apick-sg">
      <button type="button" class="apick-sg-h${col?' col':''}" data-action="apick-kind" data-key="${ck}">
        <span class="apick-chv">${col?'▸':'▾'}</span>${g.icon} ${g.label}<span class="apick-cnt">${g.items.length}</span>
      </button>
      ${col ? '' : g.items.map(apickItem).join('')}
    </div>`;
  }).join('');
}
function jrPickHTML(){
  const accs = coAccs();
  const cur = accById(S.jr.accId);
  const curCo = cur ? (compById(cur.company_id)?.name || '') : '';
  const head = `<button type="button" class="apick-btn" data-action="apick-toggle"
      title="${cur?esc((isAllCo()?curCo+' · ':'')+cur.name+'（'+cur.currency+'）'):'选择账户'}">
      <span class="apick-ico">${cur && cur.kind==='cash' ? '💵' : '🏦'}</span>
      <span class="apick-txt">
        ${isAllCo() && curCo ? `<span class="apick-co">${esc(curCo)}</span>` : ''}
        <span class="apick-nm">${cur ? esc(cur.name)+'（'+esc(cur.currency)+'）' : '选择账户'}</span>
      </span>
      <span class="apick-arw">▾</span>
    </button>`;
  let body;
  if(!isAllCo()){
    body = apickGroups(accs, 'co:' + S.company) || '<div class="apick-empty">该公司还没有账户</div>';
  }else{
    body = S.companies.map(cp=>{
      const list = S.accounts.filter(a=>a.company_id===cp.id);
      if(!list.length) return '';
      const col = jrCollapsedCo.has(cp.id);
      return `<div class="apick-grp" data-co="${cp.id}">
        <button type="button" class="apick-gh${col?' col':''}" data-action="apick-co" data-co="${cp.id}">
          <span class="apick-chv">${col?'▸':'▾'}</span>
          <span class="apick-gname">${esc(cp.name)}</span>
          <span class="apick-cnt">${list.length}</span>
        </button>
        ${col ? '' : `<div class="apick-items">${apickGroups(list, 'co:' + cp.id)}</div>`}
      </div>`;
    }).join('') || '<div class="apick-empty">还没有账户</div>';
  }
  return `<div class="apick${jrPickOpen?' open':''}" id="jrAccPick">
    ${head}
    <div class="apick-panel${jrPickOpen?'':' hidden'}">${body}</div>
  </div>`;
}
function paintJrPick(){
  const box = $('#jrAccPick');
  if(box) box.outerHTML = jrPickHTML();
}
/* 悬浮账户选择器：鼠标进入按钮/面板 → 展开；离开延时 160ms 收起；点击钉住时不会自动收起 */
function jrPickHover(open){
  clearTimeout(jrPickHoverT);
  if(open){
    if(jrPickOpen) return;
    if(Date.now() - (jrPickHover.blockedAt || 0) < 400) return;   // Esc 刚关掉，别被鼠标立刻重开
    jrPickOpen = true;
    paintJrPick();
    return;
  }
  if(jrPickPinned) return;      // 点开的面板由点击/点外面负责收起
  jrPickHoverT = setTimeout(()=>{
    if(jrPickPinned || !jrPickOpen) return;
    jrPickOpen = false;
    paintJrPick();
  }, 160);
}
document.addEventListener('mouseover', e=>{
  if(S.view !== 'journal') return;
  const box = e.target.closest && e.target.closest('#jrAccPick');
  if(!box) return;
  if(jrPickLastXY && e.clientX === jrPickLastXY[0] && e.clientY === jrPickLastXY[1]) return;
  jrPickHover(true);
});
document.addEventListener('mouseout', e=>{
  if(S.view !== 'journal') return;
  const box = e.target.closest && e.target.closest('#jrAccPick');
  if(!box) return;
  const to = e.relatedTarget;
  if(to && box.contains(to)) return;   // 还在选择器内部（面板→按钮）不收起
  jrPickLastXY = [e.clientX, e.clientY];
  jrPickHover(false);
});

/* 日记账顶部的「当前账户」条：公司 · 账户名 · 币别 · 账号（可一键复制） */
function jrAccBar(a){
  if(!a) return '';
  const co = compById(a.company_id);
  const isCash = (a.kind||'bank')==='cash';
  const no = String(a.account_no||'').trim();
  return `
  <div class="jr-acc-bar">
    <span class="jab-kind">${isCash?'现金':'银行'}</span>
    ${co?`<span class="jab-co">${esc(co.name)}</span><span class="jab-dot">·</span>`:''}
    <b class="jab-name">${esc(a.name)}</b>
    <span class="cur-chip">${esc(a.currency)}</span>
    ${no
      ? `<span class="jab-lbl">账号</span><span class="jab-no" title="点击复制账号" data-action="copy-acct" data-no="${esc(no)}">${esc(no)}</span>
         <button class="btn sm jab-copy" data-action="copy-acct" data-no="${esc(no)}" title="复制账号">复制账号</button>`
      : `<span class="jab-lbl">${isCash?'现金账户（无账号）':'未填账号'}</span>
         ${isCash?'':`<button class="btn sm jab-copy" data-action="acc-edit" data-id="${a.id}" title="在「公司与账户」里补充账号">补账号</button>`}`}
    ${a.bank?`<span class="jab-bank">${esc(a.bank)}</span>`:''}
  </div>`;
}

async function renderJournal(){
  const c = $('#content');
  if(!S.company){ c.innerHTML='<div class="card empty-hint">请先新建公司</div>'; return; }
  // 默认打开＝本月（preset 为 thisMonth 且从未算过范围时补算）
  if(S.jr.preset==='thisMonth' && !S.jr.from && !S.jr.to){
    [S.jr.from, S.jr.to] = presetRange('thisMonth');
  }
  const accs = coAccs();
  if(!S.jr.accId || !accs.find(a=>a.id===S.jr.accId)){
    if(!accs.length){ c.innerHTML='<div class="card empty-hint">该公司还没有账户，去"公司与账户"添加</div>'; return; }
    // 先恢复这家公司上次看的账户；第一次打开则优先银行账户，别默认落在现金账
    const last = jrAccLast();
    S.jr.accId = (last && accs.find(a=>a.id===last))
      ? last : (accs.find(a=>(a.kind||'bank')!=='cash') || accs[0]).id;
    S.jr.loaded = false;
  }
  jrAccRemember(S.jr.accId);
  if(!S.jr.loaded){
    const loading=S.jr, requested=loading.accId;
    const d = await api('/api/entries?account_id='+S.jr.accId);
    if(loading!==S.jr || requested!==S.jr.accId || S.view!=='journal') return;
    S.jr.account = d.account;
    let bal = d.account.opening, bbal = d.account.opening;
    for(const e of d.entries){
      bal += e.debit - e.credit; e._bal = bal;
      if(!e.pending) bbal += e.debit - e.credit;
      e._bbal = bbal;
    }
    S.jr.entries = d.entries;
    S.jr.loaded = true;
  }
  const acc = S.jr.account;

  const q = S.jr.q.toLowerCase();
  const inDate = e => (!S.jr.from || e.date >= S.jr.from) && (!S.jr.to || e.date <= S.jr.to);
  const rows = S.jr.entries.filter(e=>{
    if(!inDate(e)) return false;
    if(S.jr.tagId && !e.tags.find(t=>t.id===+S.jr.tagId)) return false;
    if(q && !((e.description||'')+(e.check_no||'')+(e.party||'')+(e.project||'')).toLowerCase().includes(q)) return false;
    return true;
  });
  const bookedRows = rows.filter(e=>!e.pending);
  // 未兑现/未到账：不看日期范围，该账户所有月份的待兑付都要露出来
  // （标签、搜索仍然生效，方便定位某一类）
  const pendRows = S.jr.entries.filter(e=>{
    if(!e.pending) return false;
    if(S.jr.tagId && !e.tags.find(t=>t.id===+S.jr.tagId)) return false;
    if(q && !((e.description||'')+(e.check_no||'')+(e.party||'')+(e.project||'')).toLowerCase().includes(q)) return false;
    return true;
  });
  const pendOutRange = pendRows.filter(e=>!inDate(e)).length;
  const sumNet = list => list.reduce((s,e)=>s+e.debit-e.credit,0);

  // 期初＝开始日前结转余额；期末＝日期范围末笔后余额（只按日期算，不受筛选影响）
  const openBal = S.jr.from
    ? acc.opening + S.jr.entries.filter(e=>e.date<S.jr.from).reduce((s,e)=>s+e.debit-e.credit,0)
    : null;
  const inRange = S.jr.entries.filter(inDate);
  const endBal = inRange.length ? inRange[inRange.length-1]._bal : (openBal ?? acc.opening);
  const endLabel = S.jr.to || (inRange.length ? inRange[inRange.length-1].date : '');

  // 已入账口径：期初/期末都不含未兑现、未到账的款项（＝银行实际余额）
  const bookedInRange = inRange.filter(e=>!e.pending);
  const openBalBooked = S.jr.from
    ? acc.opening + sumNet(S.jr.entries.filter(e=>!e.pending && e.date<S.jr.from))
    : null;
  const endBalBooked = (openBalBooked ?? acc.opening) + sumNet(bookedInRange);
  const rangeIn = bookedInRange.reduce((s,e)=>s+e.debit,0);
  const rangeOut = bookedInRange.reduce((s,e)=>s+e.credit,0);

  // 按月分组：日期跨度跨月时，可按月插入分组行（月末余额取该月最后一笔已入账流水）
  const canGroup = new Set(inRange.map(e=>e.date.slice(0,7))).size > 1;
  const groupMode = jrGroupMonth && canGroup;
  const byMonth = list => {
    const m = new Map();
    list.forEach(e=>{ const k=e.date.slice(0,7); if(!m.has(k)) m.set(k,[]); m.get(k).push(e); });
    return [...m.entries()];
  };
  const nar = jrNarrow();
  jrNarState = nar;
  const bookedHTML = groupMode
    ? byMonth(bookedRows).map(([mo,list])=>{
        const mIn = list.reduce((s,e)=>s+e.debit,0);
        const mOut = list.reduce((s,e)=>s+e.credit,0);
        const last = list[list.length-1];
        return `<tr class="group-row month-row" data-sec="booked"><td></td><td colspan="${nar?'6':'10'}">📅 ${mo}　共 ${list.length} 笔<span class="hint">收 ${fmt(mIn)}　支 ${fmt(mOut)}</span><span style="float:right">月末实际余额 ${fmt(last._bbal)}</span></td></tr>`
          + list.map(e=>journalRow(e,'booked')).join('');
      }).join('')
    : bookedRows.map(e=>journalRow(e,'booked')).join('');

  c.innerHTML = `
  <div class="toolbar journal-filters">
    ${jrPickHTML()}
    <select id="jrPreset" class="inp" data-change="jr-preset" style="width:auto">
      <option value="all" ${S.jr.preset==='all'?'selected':''}>全部日期</option>
      <option value="thisMonth" ${S.jr.preset==='thisMonth'?'selected':''}>本月</option>
      <option value="lastMonth" ${S.jr.preset==='lastMonth'?'selected':''}>上月</option>
      <option value="thisQuarter" ${S.jr.preset==='thisQuarter'?'selected':''}>本季</option>
      <option value="lastQuarter" ${S.jr.preset==='lastQuarter'?'selected':''}>上季</option>
      <option value="thisYear" ${S.jr.preset==='thisYear'?'selected':''}>今年</option>
      <option value="lastYear" ${S.jr.preset==='lastYear'?'selected':''}>去年</option>
      <option value="custom" ${S.jr.preset==='custom'?'selected':''}>自定义</option>
    </select>
    <input type="date" id="jrFrom" class="inp" data-change="jr-from" value="${S.jr.from}" style="width:135px" title="开始日期（点图标弹日历）">
    <span class="muted">~</span>
    <input type="date" id="jrTo" class="inp" data-change="jr-to" value="${S.jr.to}" style="width:135px" title="结束日期（点图标弹日历）">
    ${canGroup?`<button class="btn${jrGroupMonth?' primary':''}" data-action="jr-month-toggle" title="${jrGroupMonth?'恢复逐笔流水显示':'按月份分组显示'}">${jrGroupMonth?'📄 按流水':'📅 按月分类'}</button>`:''}
    <select id="jrTag" class="inp" data-change="jr-tag" style="width:auto">
      <option value="">全部标签</option>
      ${S.tags.map(t=>`<option value="${t.id}" ${+S.jr.tagId===t.id?'selected':''}>${esc(t.name)}</option>`).join('')}
    </select>
    <input id="jrQ" class="inp" style="width:200px" placeholder="筛选：摘要/单据号…" value="${esc(S.jr.q)}">
    <div class="journal-actions">
    <a class="btn" href="/api/export/excel?type=journal&account_id=${S.jr.accId}&from=${S.jr.from}&to=${S.jr.to}&tag_id=${S.jr.tagId||''}&q=${encodeURIComponent(S.jr.q)}&group=${jrGroupMonth&&canGroup?1:0}">导出 Excel</a>
    <button class="btn" data-action="planner" data-id="${S.jr.accId}">资金规划</button>
    ${jrSelectMode
      ? `<button class="btn primary" data-action="jr-merge"${jrSelected.size<2?' disabled':''}>合并选中${jrSelected.size?`（${jrSelected.size} 笔）`:''}</button>
         <button class="btn" data-action="jr-select" data-on="0">取消多选</button>`
      : `<button class="btn" data-action="jr-select" data-on="1" title="勾选几笔合成一笔：合计记一笔，每笔变成小明细">多选操作</button>`}
    <button class="btn primary" data-action="entry-add">＋ 新增流水</button>
    </div>
  </div>
  ${jrSelectMode?`<div class="hint mb pick-bar">请选择同一账户的收入或支出。已选 <b>${jrSelected.size}</b> 笔${jrSelTip()}</div>`:''}
  ${jrAccBar(acc)}
  <div class="hint mb jr-scroll-tip" id="jrScrollTip" hidden>横向滚动查看其余列，可按住 Shift 滚动鼠标滚轮。</div>
  <div class="tbl-wrap">
    <table class="tbl" id="jrTable">
      <thead><tr>
        <th class="chk-cell"></th>
        <th>日期</th>${nar?'':'<th class="jr-no">单据号</th>'}<th>摘要</th>
        <th class="num"${nar?' title="收入（借方）"':''}>${nar?'收入':'收入（借方）'}</th><th class="num"${nar?' title="支出（贷方）"':''}>${nar?'支出':'支出（贷方）'}</th><th class="num"${nar?' title="实际余额"':''}>${nar?'余额':'实际余额'}</th>${nar?'':'<th class="jr-opt">标签</th><th class="jr-opt">凭证</th><th class="jr-opt">状态</th>'}<th class="jr-ops">操作</th>
      </tr></thead>
      <tbody>
      ${openBalBooked!==null?`
        <tr class="open-row">
          <td></td>
          <td colspan="${nar?'2':'3'}">期初实际余额（${esc(S.jr.from)} 前结转）</td>
          <td></td><td></td><td class="num" style="font-weight:700">${fmt(openBalBooked)}</td>
          <td colspan="${nar?'1':'4'}"></td>
        </tr>`:''}
      <tr class="group-row foldable${jrFold.booked?' folded':''}" data-action="jr-fold" data-sec="booked"${bookedRows.length?' style="cursor:pointer"':' style="cursor:default"'}>
        <td></td><td colspan="${nar?'6':'10'}"><span class="fold-caret">${jrFold.booked?'▸':'▾'}</span>✅ 已入账（${bookedRows.length} 笔）${bookedRows.length?`<span class="co-fold-tip">${jrFold.booked?'展开':'收起'}</span>`:''}</td></tr>
      ${bookedHTML || `<tr data-sec="booked"><td></td><td colspan="${nar?'6':'10'}" class="empty-hint">${rows.length?'当前筛选下没有已入账流水':'暂无流水，点右上角"新增流水"开始记账'}</td></tr>`}
      <tr class="sum-row mid">
        <td></td>
        <td colspan="${nar?'2':'3'}">已入账合计<span class="muted small" style="margin-left:10px">共 ${bookedRows.length} 笔（当前筛选）</span></td>
        <td class="num green">收 ${fmt(rangeIn)}</td>
        <td class="num red">支 ${fmt(rangeOut)}</td>
        <td class="num end-amt" id="jrBookedBal">余额 ${fmt(endBalBooked)}</td>
        <td colspan="${nar?'1':'4'}"></td>
      </tr>
      <tr class="group-row foldable${jrFold.pend?' folded':''}" data-action="jr-fold" data-sec="pend"${pendRows.length?' style="cursor:pointer"':' style="cursor:default"'}>
        <td></td><td colspan="${nar?'6':'10'}"><span class="fold-caret">${jrFold.pend?'▸':'▾'}</span>未兑现 / 未到账（${pendRows.length} 笔）${pendOutRange?`<span class="hint">其中 ${pendOutRange} 笔不在所选期间</span>`:''}${pendRows.length?`<span class="co-fold-tip">${jrFold.pend?'展开':'收起'}</span>`:''}</td></tr>
      ${pendRows.map(e=>journalRow(e,'pend')).join('') || `<tr data-sec="pend"><td></td><td colspan="${nar?'6':'10'}" class="empty-hint">没有未兑现/未到账的款项</td></tr>`}
      <tr class="sum-row pend-sum">
        <td></td>
        <td colspan="${nar?'2':'3'}">未兑现 / 未到账合计（已勾选 <b id="jrPendN">0</b> / ${pendRows.length} 笔）</td>
        <td class="num green">收 <span id="jrPendIn">0.00</span></td>
        <td class="num red">支 <span id="jrPendOut">0.00</span></td>
        <td class="num end-amt" id="jrPendBal" data-base="${endBalBooked}">余额 <span id="jrPendBalNum">${fmt(endBalBooked)}</span></td>
        <td colspan="${nar?'1':'4'}"></td>
      </tr>
      </tbody>
    </table>
  </div>`;
  // 重绘后把折叠状态回放到明细行（段头 caret 已由模板生成，这里补 display）
  Object.keys(jrFold).forEach(sec=>{ if(jrFold[sec]) toggleJrSec(sec); });

  $('#jrQ').addEventListener('input', debounce(e=>{
    if(!e.target.isConnected) return;
    S.jr.q = e.target.value; viewStateSave(); renderJournalKeepFocus();
  }, 300));

  const wrap = document.querySelector('.tbl-wrap');
  if(wrap){
    wrap.addEventListener('scroll', ()=>jrScrollHint(wrap), { passive:true });
    Ledger.mount();
    $('#ledgerBar').append($('.journal-actions'));
    jrFitWrap(wrap);
    jrScrollHint(wrap);
  }
}

/* 表格还能往右滚时给右边缘打一道内阴影（纯提示，不挡内容、不改变列宽）。
   一列都不收：标签/备注/凭证/状态在对账时要看，收掉反而像数据丢了。 */
function jrScrollHint(wrap){
  if(!wrap) return;
  /* 只差几像素（表格边框/取整）不算溢出，别为 5px 弹一行提示 */
  const more = wrap.scrollWidth - wrap.clientWidth - wrap.scrollLeft > 12;
  wrap.classList.toggle('overflow-r', more);
  /* 现代 Edge 用悬浮滚动条，不动就不显示 → 放一行明示，省得以为列丢了 */
  const tip = document.querySelector('#jrScrollTip');
  if(tip) tip.hidden = !more;
}
/* 表格高度夹到窗口内：横向滚动条钉在表格底部，别滚到屏幕外看不见。
   CSS 里是 calc(100vh - 235px)，这里只往下夹、不往上撑。 */
function jrFitWrap(wrap){
  if(!wrap) return;
  const avail = window.innerHeight - wrap.getBoundingClientRect().top - 16;
  const base = window.innerHeight - 235;
  wrap.style.maxHeight = (avail > 240 ? Math.min(base, avail) : 240) + 'px';
}

/* 抽屉打开 = 表格进「窄屏模式」：标签/备注/凭证/状态/单据号不再单独占列，
   而是折进摘要格下方（jrInlineMeta）。这样 6 列就能在 600px 里放完，不用左右拖。
   关掉抽屉回到 11 列宽屏结构。两套结构分开渲染，colspan 才不会错位。 */
let jrNarState = null;   /* 当前渲染用的是不是窄屏折叠结构，窗口跨过断点时好重绘 */
function jrNarrow(){
  /* 按账表实际可用空间折叠，包含两侧栏及拖动后的宽度变化。 */
  return document.body.classList.contains('agent-open') && $('#main').clientWidth < 1030;
}
function jrInlineMeta(e){
  const bits = [];
  if(e.check_no) bits.push(`<span class="jri-no" title="单据号">🧾 ${esc(e.check_no)}</span>`);
  const tags = tagChips(e.tags);
  if(tags) bits.push(`<span class="jri-tags">${tags}</span>`);
  if(e.pending) bits.push(badge(e));   /* 「已入账」是默认状态，窄屏不必占位；只标未兑现/未到账 */
  if(e.attachments.length)
    bits.push(`<button class="attach-btn" data-action="entry-att" data-id="${e.id}" title="电子凭证">📎${e.attachments.length}</button>`);
  if(e.note) bits.push(`<div class="jri-note">📝 ${esc(e.note)}</div>`);
  return bits.join(' ');
}

function journalRow(e, sec){
  const outOfRange = e.pending && ((S.jr.from && e.date < S.jr.from) || (S.jr.to && e.date > S.jr.to));
  const nItem = (e.items||[]).length;
  const combo = nItem > 1;
  const open = combo && jrOpenItems.has(e.id);
  const picked = jrSelected.has(e.id);
  const nar = jrNarrow();
  const meta = nar ? jrInlineMeta(e) : '';
  const chkCell = jrSelectMode
    ? `<input type="checkbox" data-change="jr-pick" data-id="${e.id}" ${picked?'checked':''} onclick="event.stopPropagation()">`
    : (e.pending?`<input type="checkbox" data-change="jr-pend-check" data-id="${e.id}" onclick="event.stopPropagation()">`:'');
  return `
    <tr class="${e.pending?'pendrow':''}${combo?' combo-row':''}${picked?' picked-row':''}" data-sec="${sec||(e.pending?'pend':'booked')}" data-action="${jrSelectMode?'jr-pick':'entry-edit'}" data-id="${e.id}">
      <td class="chk-cell">${chkCell}</td>
      <td style="white-space:nowrap">${esc(e.date)}${outOfRange?'<span class="cur-chip" title="不在上方所选日期范围内">非本期</span>':''}</td>
      ${nar?'':`<td class="jr-no" style="white-space:nowrap">${esc(e.check_no)}</td>`}
      <td class="desc-cell">${esc(e.description)}${e.transfer_id?`<span class="item-badge tr-badge" title="资金调拨${e.transfer_peer?'，与流水 #'+e.transfer_peer+' 成对记账':'（调出到集团外部）'}">🔄 调拨</span>`:''}${combo?`<span class="item-badge" data-action="entry-items" data-id="${e.id}" title="这笔是多笔合记，点开看小明细">${open?'▾':'▸'} 🧩 ${nItem} 笔</span>`:''}${e.party?`<div class="party">对方：${esc(e.party)}</div>`:''}${meta?`<div class="jr-inline">${meta}</div>`:''}</td>
      <td class="num green">${e.debit?fmt(e.debit):''}</td>
      <td class="num red">${e.credit?fmt(e.credit):''}</td>
      <td class="num">${e.pending?'<span class="muted">—</span>':fmt(e._bbal)}</td>
      ${nar?'':`<td class="jr-opt" style="max-width:220px">${tagChips(e.tags)}${e.note?`<div class="party" style="margin-top:3px">📝 ${esc(e.note)}</div>`:''}</td>
      <td class="jr-opt">${e.attachments.length?`<button class="attach-btn" data-action="entry-att" data-id="${e.id}">📎${e.attachments.length}</button>`:''}</td>
      <td class="jr-opt">${badge(e)}</td>`}
      <td class="jr-ops" style="white-space:nowrap">
        <button class="btn sm ghost" data-action="agent-ask" title="将这笔流水带入账务助手"
                data-ctx="${esc(`看看流水 #${e.id}：${e.date} ${e.description || ''}${e.party ? '，对方 ' + e.party : ''}，${e.debit ? '收入 ' + fmt(e.debit) : '支出 ' + fmt(e.credit)}`)}">问助手</button>
        <button class="btn sm danger" data-action="entry-del" data-id="${e.id}"${e.transfer_id?' data-tr="1"':''}>删除</button></td>
    </tr>` + (open ? itemRows(e, sec) : '');
}

/* 组合分录的小明细行：金额随父行方向落列，余额列不重复计算（父行才是账上的那一笔）
   序号用 ①②③ 与导出 Excel 里的标号保持一致 */
const ITEM_MARK = '①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳';
function itemRows(e, sec){
  const nar = jrNarrow();
  return (e.items||[]).map((it,i)=>`
    <tr class="item-row" data-sec="${sec||(e.pending?'pend':'booked')}" data-action="entry-edit" data-id="${e.id}">
      <td></td>
      <td></td>
      ${nar?'':'<td></td>'}
      <td class="desc-cell"><span class="item-seq">${ITEM_MARK[i] || ('('+(i+1)+')')}</span>${esc(it.description||'(无摘要)')}${it.party?`<div class="party">对方：${esc(it.party)}</div>`:''}</td>
      <td class="num green">${e.debit?fmt(it.amount):''}</td>
      <td class="num red">${e.credit?fmt(it.amount):''}</td>
      <td class="num muted">·</td>
      <td colspan="${nar?1:4}"></td>
    </tr>`).join('');
}

/* 多选合并：已选笔数的合计与方向校验提示 */
function jrSelTip(){
  const sel = (S.jr.entries||[]).filter(e=>jrSelected.has(e.id));
  if(!sel.length) return '';
  const {total}=jrMergePreview(sel);
  const mixed = new Set(sel.map(e=>(e.debit?'in':'out'))).size > 1;
  return `　合计 <b>${fmt(total)}</b>`
    + (mixed?'　<span class="warn-txt">⚠️ 里面既有收入又有支出，不能合成一笔</span>':'');
}

/* 合并确认弹窗：合计金额 + 可改的日期/摘要，并列出将要变成明细的每一笔 */
function jrMergePreview(entries){
  const rows=[...entries].sort((a,b)=>a.date.localeCompare(b.date)||a.id-b.id);
  const description=rows.map(e=>(e.description||'').trim()).filter(Boolean).join('；')||'合并 '+rows.length+' 笔';
  const details=rows.flatMap(e=>(e.items?.length?e.items:[{description:e.description,party:e.party,amount:e.debit||e.credit}])
    .map(it=>({...it,date:e.date,cents:Math.round(Math.abs(Number(it.amount)||0)*100)}))).filter(it=>it.cents);
  const total=details.reduce((sum,it)=>sum+it.cents,0)/100;
  return {rows,description,details,total};
}
function openMergeModal(){
  const {rows,description,details,total}=jrMergePreview(Ledger.selected());
  if(rows.length<2){alert('请至少选择两笔流水');return}
  if(new Set(rows.map(e=>!!e.debit)).size>1){alert('请分别合并收入和支出');return}
  const acc=accById(rows[0].account_id)||S.jr.account;
  const income=!!rows[0].debit;
  openModal(modalHead('合并流水')+`
    <div class="merge-preview">
      <div class="merge-summary"><div><b>${rows.length} 笔流水合为 1 笔</b><small>${esc(acc.name)} · ${details.length} 条明细</small></div>
        <div><small>${income?'收入':'支出'}合计 · ${esc(acc.currency)}</small><strong class="num ${income?'green':'red'}">${fmt(total)}</strong></div>
      </div>
      <div class="field"><label for="mgDate">记账日期</label><input class="inp" type="date" id="mgDate" value="${rows[0].date}"></div>
      <div class="field"><label for="mgDesc">合并摘要</label><textarea class="inp" rows="2" id="mgDesc">${esc(description)}</textarea></div>
      <div class="merge-list">${details.map((it,i)=>`<div class="merge-line">
        <span class="muted">${i+1}</span><span class="merge-desc">${esc(it.description||'无摘要')}${it.party?`<small>${esc(it.party)}</small>`:''}</span>
        <span class="muted small">${esc(it.date)}</span><b class="num">${fmt(it.cents/100)}</b></div>`).join('')}</div>
      <p class="hint">确认后，合并流水将替代原记录。凭证一并保留，导出时仍合并为一笔，小明细列在摘要括号里。</p>
    </div>
    <div class="modal-actions"><button class="btn" data-action="modal-close">取消</button>
      <button class="btn primary" data-action="mg-ok">确认合并</button></div>`);
}

function openMergeModalLegacy(){
  const sel = (S.jr.entries||[]).filter(e=>jrSelected.has(e.id));
  if(sel.length < 2){ alert('至少要选 2 笔才能合并。'); return; }
  if(new Set(sel.map(e=>(e.debit?'in':'out'))).size > 1){
    alert('已选的流水里既有收入又有支出，不能合成一笔，请分两次合并。'); return;
  }
  const isIn = (sel[0].debit||0) > 0;
  const total = sel.reduce((s,e)=>s+(e.debit||e.credit||0),0);
  const earliest = sel.map(e=>e.date).sort()[0];
  const acc = accById(sel[0].account_id) || S.jr.account;
  openModal(modalHead('🔗 合并为一笔') + `
    <div class="form-grid">
      <div class="field"><label>日期</label><input class="inp" type="date" id="mgDate" value="${earliest}"></div>
      <div class="field"><label>合计金额（${isIn?'收入':'支出'}）</label>
        <input class="inp" value="${fmt(total)}${acc?' '+esc(acc.currency):''}" readonly style="background:#f8fafc;color:#475569"></div>
      <div class="field full"><label>合并后的摘要</label>
        <input class="inp" id="mgDesc" value="${esc(sel[0].description || ('合并 '+sel.length+' 笔'))}"></div>
    </div>
    <div class="hint" style="margin:12px 0 6px">将合并以下 <b>${sel.length}</b> 笔，每笔原样成为小明细：</div>
    <div class="merge-list">${sel.map((e,i)=>`
      <div class="merge-line"><span class="item-seq">${ITEM_MARK[i]||('('+(i+1)+')')}</span>
        <span class="merge-desc">${esc(e.description||'(无摘要)')}</span>
        <span class="muted small">${esc(e.date)}</span>
        <b>${fmt(e.debit||e.credit)}</b></div>`).join('')}</div>
    <div class="hint" style="margin-top:10px">原几笔会被删除，它们上传的凭证改挂到合并后的这一笔；导出 Excel 时仍合并为一笔，这 ${sel.length} 笔明细列在摘要括号里，合计金额与合并前一致。</div>
    <div class="modal-actions">
      <button class="btn" data-action="modal-close">取消</button>
      <button class="btn primary" data-action="mg-ok">确认合并</button>
    </div>`);
}

function recalcJournalPend(){  const cell = $('#jrPendBal'); if(!cell) return;
  const base = parseFloat(cell.dataset.base) || 0;
  let inSum = 0, outSum = 0, n = 0;
  $$('#jrTable [data-change="jr-pend-check"]').forEach(cb=>{
    if(!cb.checked) return;
    const e = S.jr.entries.find(x=>x.id===+cb.dataset.id);
    if(e){ inSum += e.debit; outSum += e.credit; n++; }
  });
  $('#jrPendN').textContent = n;
  $('#jrPendIn').textContent = fmt(inSum);
  $('#jrPendOut').textContent = fmt(outSum);
  const after = base + inSum - outSum;
  const out = $('#jrPendBalNum');
  out.textContent = fmt(after);
  out.style.color = after < base ? 'var(--red,#c0392b)' : (after > base ? 'var(--green,#059669)' : '');
}

function renderJournalKeepFocus(){
  const pos = $('#jrQ')?.selectionStart;
  renderJournal();
  const inp = $('#jrQ');
  if(inp){ inp.focus(); try{ inp.setSelectionRange(pos,pos);}catch(e){} }
}
function debounce(fn, ms){ let t; return (...a)=>{ clearTimeout(t); t=setTimeout(()=>fn(...a), ms); }; }
function presetRange(p){
  const t = S.today || new Date().toISOString().slice(0,10);
  const y=+t.slice(0,4), m=+t.slice(5,7), pad=n=>String(n).padStart(2,'0');
  const ld=(yy,mm)=>new Date(yy,mm,0).getDate();
  if(p==='thisMonth') return [`${y}-${pad(m)}-01`, `${y}-${pad(m)}-${pad(ld(y,m))}`];
  if(p==='lastMonth'){ const pm=m===1?12:m-1, py=m===1?y-1:y;
    return [`${py}-${pad(pm)}-01`, `${py}-${pad(pm)}-${pad(ld(py,pm))}`]; }
  if(p==='thisYear') return [`${y}-01-01`, `${y}-12-31`];
  if(p==='lastYear') return [`${y-1}-01-01`, `${y-1}-12-31`];
  if(p==='thisQuarter' || p==='lastQuarter'){
    let q = Math.floor((m-1)/3)+1, yy = y;
    if(p==='lastQuarter'){ q--; if(q===0){ q=4; yy=y-1; } }
    const sm = (q-1)*3+1, em = sm+2;
    return [`${yy}-${pad(sm)}-01`, `${yy}-${pad(em)}-${pad(ld(yy,em))}`];
  }
  if(p==='all') return ['', ''];
  return ['',''];
}
function monthEndStr(ym){
  const [y,m]=ym.split('-').map(Number);
  return `${y}-${String(m).padStart(2,'0')}-${String(new Date(y,m,0).getDate()).padStart(2,'0')}`;
}
/* ---------- 定期存款通用计算 ---------- */
function parsePeriodMonths(p){
  const m = String(p||'').trim().toUpperCase().match(/^(\d+)\s*([MY])$/);
  return m ? (m[2]==='Y' ? +m[1]*12 : +m[1]) : 0;
}
function addMonths(dateStr, months){
  if(!dateStr || !months) return '';
  const [y,m,d] = dateStr.split('-').map(Number);
  const t = new Date(y, m-1+months, d);
  if(t.getDate() !== d) t.setDate(0);   // 月末溢出时回退到目标月最后一天
  const p = n => String(n).padStart(2,'0');
  return `${t.getFullYear()}-${p(t.getMonth()+1)}-${p(t.getDate())}`;
}
const dayDiff = (a,b) => a && b ? Math.round((new Date(a)-new Date(b))/864e5) : 0;
function depDays(d){ return dayDiff(d.end_date, d.start_date); }
function depInterestOf(d){ const n = depDays(d); return n>0 ? d.principal*d.rate*n/365 : 0; }
/* 到期状态：level 2=已到期/今天 1=30天内 0=存续 */
function depStatus(d){
  if(!d.end_date) return {level:0, left:null, row:'', label:'<span class="badge ok">未设到期日</span>'};
  const left = dayDiff(d.end_date, S.today);
  if(left < 0)    return {level:2, left, row:'due-row',  label:`<span class="badge due">已到期 ${-left} 天</span>`};
  if(left === 0)  return {level:2, left, row:'due-row',  label:'<span class="badge due">今天到期</span>'};
  if(left <= 30)  return {level:1, left, row:'soon-row', label:`<span class="badge soon">${left} 天后到期</span>`};
  return {level:0, left, row:'', label:'<span class="badge ok">存续中</span>'};
}

/* ---------- 新增 / 编辑流水 ---------- */
const tmpTags = new Set();
function openEntryModal(entryId, copy, receiptEntry=null){
  const isNew = !entryId;
  const e = isNew
    ? {id:null, account_id:S.jr.accId, date:S.today, check_no:'', description:'',
       party:'', project:'', debit:'', credit:'', pending:0, note:'', tags:[], attachments:[]}
    : receiptEntry || S.jr.entries.find(x=>x.id===entryId);
  if(copy && isNew) Object.assign(e,copy,{id:null,date:S.today,attachments:[],check_no:'',pending:0,group_in:0,group_link:0,transfer_id:'',transfer_peer:0});
  if(!e) return;
  tmpTags.clear(); e.tags.forEach(t=>tmpTags.add(t.id));
  // 组合分录的小明细（编辑已有流水时带出来；新增时为空）
  let items = (e.items||[]).map(it=>({
    description: it.description||'', party: it.party||'', amount: it.amount||''
  }));
  const acc = accById(e.account_id) || S.jr.account;
  // 资金调拨：同一公司账户之间搬钱，保存时同时记「调出方支出 + 调入方收入」
  const isTrEntry = !!e.transfer_id;
  let trFromAcc = acc;
  const trOptsHTML = (excludeId)=> {
    const same = S.accounts.filter(a=>a.id!==excludeId && a.company_id===trFromAcc.company_id);
    const byCo = {};
    S.accounts.filter(a=>a.company_id!==trFromAcc.company_id).forEach(a=>{
      (byCo[a.company_id] = byCo[a.company_id] || []).push(a);
    });
    // 同一组内也按「银行 → 现金」排，选项前带图标（optgroup 不能嵌套，只能靠顺序+图标）
    const optHTML = arr => kindGroups(arr).flatMap(g=>g.items).map(a=>
      `<option value="${a.id}">${(a.kind||'bank')==='cash'?'💵':'🏦'} ${esc(a.name)}（${esc(a.currency)}）</option>`).join('');
    let h = '<option value="0">🏦 集团（外部）— 只记调出这一笔支出</option>';
    if(same.length) h += `<optgroup label="本公司其他账户">${optHTML(same)}</optgroup>`;
    Object.keys(byCo).forEach(cid=>{
      const co = compById(+cid);
      h += `<optgroup label="${esc(co?co.name:'其他公司')}">${optHTML(byCo[cid])}</optgroup>`;
    });
    return h;
  };
  const trOpts = trOptsHTML(acc.id);
  /* 卖出账户也能换：全部账户按公司分组、组内银行优先带图标 */
  const trFromOpts = (()=>{
    const order = [acc.company_id, ...S.companies.map(c=>c.id).filter(id=>id!==acc.company_id)];
    return order.map(cid=>{
      const list = S.accounts.filter(a=>a.company_id===cid);
      if(!list.length) return '';
      const co = compById(cid);
      return `<optgroup label="${esc(co?co.name:'其他公司')}">` + kindGroups(list).flatMap(g=>g.items).map(a=>
        `<option value="${a.id}"${a.id===acc.id?' selected':''}>${(a.kind||'bank')==='cash'?'💵':'🏦'} ${esc(a.name)}（${esc(a.currency)}）</option>`).join('') + `</optgroup>`;
    }).join('');
  })();
  const modeSeg = !isTrEntry ? `
    <div class="ent-mode" id="entModeSeg">
      <button type="button" class="ent-mode-btn on" data-emode="normal">📝 普通流水</button>
      <button type="button" class="ent-mode-btn" data-emode="transfer">🔄 资金调拨</button>
      <span class="hint" id="entModeTip">${isNew
        ? '同一公司的两个账户之间搬钱（含港币⇄人民币），保存时两笔同时入账'
        : `把这笔改成调拨：本笔${(parseFloat(e.debit)||0)>0?'原为收入，会改成':'记为'}调出（支出），另生成对方账户的收入，两笔配对`}</span>
    </div>` : `
    <div class="ent-mode"><span class="badge tr-badge">🔄 资金调拨 · 与对方账户成对记账（改这里两条一起改）</span></div>`;
  const aiBlock = isNew ? '<div class="field full">'
    + '<label style="display:flex;align-items:center;justify-content:space-between;gap:8px">'
    + '<span>🤖 上传单据，AI 帮你填</span>'
    + '<span class="hint" style="font-weight:400">图片 / PDF，可多选，也能直接 Ctrl+V 粘贴截图</span></label>'
    + '<div id="aiDrop" class="ai-drop"><span class="ai-drop-ico">📄</span>'
    + '<span>点击选择、拖进来，或在这里按 <b>Ctrl+V</b> 粘贴截图</span></div>'
    + '<input type="file" id="aiFile" accept="image/*,.pdf" multiple hidden>'
    + '<textarea class="inp ai-note" id="aiNote" rows="2" '
    + 'placeholder="补充一句，AI 会照做。例如：这是付给XX公司的9月租金（HKD）；这张回单里有两笔，分开记；只记一笔"></textarea>'
    + '<div id="aiQueue" class="ai-queue" style="display:none"></div>'
    + '<div class="ai-send">'
    + '<button type="button" class="btn primary" id="aiSendBtn" disabled>发送给 AI 识别</button>'
    + '<button type="button" class="btn sm" id="aiQueueClear" style="display:none">清空文件</button>'
    + '<span class="hint" id="aiSendHint">选好文件、写好备注，再点左边按钮发送</span>'
    + '</div>'
    + '<div id="aiState" class="ai-state" style="display:none"></div>'
    + '</div>' : '';
  /* 编辑流水可换账户：任意公司、任意账户。换公司＝把这笔挪过去，两边余额各变一次 */
  const accPickHTML = (!isNew && !isTrEntry) ? (()=>{
    const order = [acc.company_id, ...S.companies.map(c=>c.id).filter(id=>id!==acc.company_id)];
    const opts = order.map(cid=>{
      const list = S.accounts.filter(a=>a.company_id===cid);
      if(!list.length) return '';
      const co = compById(cid);
      const body = kindGroups(list).flatMap(g=>g.items).map(a=>
        `<option value="${a.id}"${a.id===e.account_id?' selected':''}>${(a.kind||'bank')==='cash'?'💵':'🏦'} ${esc(a.name)}（${esc(a.currency)}）</option>`).join('');
      return `<optgroup label="${esc(co?co.name:'其他公司')}">${body}</optgroup>`;
    }).join('');
    return `<div class="field full">
        <label>账户<span class="hint" style="font-weight:400">　换账户＝把这笔挪过去，两个账户余额同步变；也能换到别的公司</span></label>
        <select class="inp" name="account_id" id="entAcc">${opts}</select>
        <div class="hint" id="entAccTip" style="margin-top:6px"></div>
      </div>`;
  })() : '';
  openModal(modalHead(isNew?'新增流水':`编辑流水 #${e.id}`) + `
    <form id="entryForm" data-eid="${e.id||''}">
      ${modeSeg}
      <div class="form-grid" id="nfGroup">
        ${accPickHTML}
        ${aiBlock}
        <div class="field"><label>日期 *<span class="hint" id="entDateTip" style="font-weight:400"></span></label><input class="inp" type="date" name="date" id="entDate" value="${e.date}" required></div>
        <div class="field"><label>单据号 / 支票号码</label><input class="inp" name="check_no" value="${esc(e.check_no)}" placeholder="支票号、银行单据号…"></div>
        <div class="field"><label>支付方式<span class="hint" style="font-weight:400">　选汇款要补打印资料</span></label>
          <select class="inp" name="pay_method" id="entPayMethod">
            <option value="" ${!e.pay_method?'selected':''}>（不指定）</option>
            <option value="check" ${e.pay_method==='check'?'selected':''}>支票</option>
            <option value="remit" ${e.pay_method==='remit'?'selected':''}>汇款</option>
          </select>
        </div>
        <div class="field"><label>打印模板<span class="hint" style="font-weight:400">　打印时直接用它</span></label>
          <select class="inp" name="print_tpl" id="entPrintTpl">
            <option value="">（不指定，打印时再挑）</option>
          </select>
        </div>
        <div class="field full" id="entPayBox" style="display:none">
          <label style="display:flex;align-items:center;justify-content:space-between;gap:8px">
            <span>🖨 打印资料<span class="muted small" style="font-weight:400">　选过的名字会带出地址账号；改了只对这笔有效</span></span>
            <span class="hint" id="entPayState" style="font-weight:400"></span>
          </label>
          <div class="pay-pick">
            <div class="pay-pick-col">
              <label>汇款人 <span class="muted small">输入或下拉选</span></label>
              <div class="pay-pick-row">
                <input class="inp" id="entRemitter" list="dlRemitter" autocomplete="off" placeholder="选或输入汇款人">
              </div>
              <datalist id="dlRemitter"></datalist>
              <input type="hidden" id="entRemitterId" value="${e.remitter_id||0}">
            </div>
            <div class="pay-pick-col">
              <label>收款人 <span class="muted small">选中会顺手填「对方单位」</span></label>
              <div class="pay-pick-row">
                <input class="inp" id="entBeneficiary" list="dlBeneficiary" autocomplete="off" placeholder="选或输入收款人">
              </div>
              <datalist id="dlBeneficiary"></datalist>
              <input type="hidden" id="entBeneficiaryId" value="${e.beneficiary_id||0}">
            </div>
          </div>
          <div id="entPayFields" class="pay-fields"></div>
        </div>
        <div class="field full"><label>摘要 *</label><input class="inp" name="description" value="${esc(e.description)}" required placeholder="例如：付 2026年9月员工工资（梁烈）"></div>
        <div class="field"><label>对方单位</label><input class="inp" name="party" list="dlParties" value="${esc(e.party)}"></div>
        <div class="field"><label>资金计划项目</label><input class="inp" name="project" value="${esc(e.project)}"></div>
        <div class="field full">
          <label style="display:flex;align-items:center;gap:8px;cursor:pointer;font-size:13px;color:var(--txt)">
            <input type="checkbox" name="group_in" id="grpInChk" ${(e.group_in||e.group_link)?'checked':''} style="width:16px;height:16px">
            <span>⬇️ 集团下拨</span>
          </label>
        </div>
        <div class="field"><label>收入（借方）<span id="entDebitCur">${esc(acc.currency)}</span></label><input class="inp" type="number" step="0.01" min="0" name="debit" value="${e.debit?r2(e.debit):''}" placeholder="0.00"></div>
        <div class="field"><label>支出（贷方）<span id="entCreditCur">${esc(acc.currency)}</span></label><input class="inp" type="number" step="0.01" min="0" name="credit" value="${e.credit?r2(e.credit):''}" placeholder="0.00"></div>
        <div class="field full">
          <label style="display:flex;align-items:center;justify-content:space-between">
            <span>🧩 多笔合记 / 小明细<span class="muted small" style="font-weight:400">　多笔钱记成一笔时用，导出仍合并为一笔，明细写在摘要括号里</span></span>
            <button type="button" class="btn sm" id="itemAddBtn">＋ 添加小明细</button>
          </label>
          <div id="itemEditor" class="item-editor"></div>
          <div id="itemSumTip" class="hint" style="margin-top:6px"></div>
        </div>
        <div class="field full">
          <label style="display:flex;align-items:center;gap:8px;cursor:pointer;font-size:13px;color:var(--txt)">
            <input type="checkbox" name="pending" id="pendChk" ${e.pending?'checked':''} style="width:16px;height:16px">
            未兑现 / 未到账（款项尚未经过银行，不计入银行余额，可在"资金规划"中模拟扣除）
          </label>
        </div>
        <div class="field full"><label style="display:flex;align-items:center;justify-content:space-between">标签（点击选择，可多选）
            <button type="button" class="btn sm" id="tagNewBtn">＋ 新建标签</button></label>
          <div id="tagPicker">${S.tags.map(t=>
            `<span class="tagchip" data-action="tag-toggle" data-id="${t.id}" style="background:${t.color};opacity:${tmpTags.has(t.id)?1:.35};${tmpTags.has(t.id)?'outline:2px solid #0f172a':''}">${esc(t.name)}</span>`).join('') || '<span class="hint">暂无标签，可点右上角"新建标签"创建</span>'}</div>
          <div id="tagNewForm" style="display:none;margin-top:8px;gap:8px;align-items:center">
            <input class="inp" id="tagNewName" placeholder="标签名称" style="width:160px">
            <input type="color" id="tagNewColor" value="#3b82f6" title="标签颜色">
            <button type="button" class="btn sm primary" id="tagNewOk">确定</button>
            <button type="button" class="btn sm" id="tagNewCancel">取消</button>
          </div>
        </div>
        <div class="field full" id="entNoteField"><label>标签备注（针对本条流水的补充说明，会显示在摘要下方）</label>
          <textarea class="inp" name="note" rows="2" placeholder="例如：款项用途、到期提醒、跟进事项…">${esc(e.note||'')}</textarea></div>
        <div class="field full"><label>电子凭证存档（收据 / 支票影像 / 回单，可拖拽上传）</label>
          <div id="attZone">${attZoneHTML(e)}</div>
        </div>
      </div>
      <div class="form-grid" id="tfGroup" style="display:none">
        <div class="field"><label>日期 *</label><input class="inp" type="date" name="tr_date" id="trDate" value="${e.date}"></div>
        <div class="field"><label>摘要</label><input class="inp" name="tr_desc" id="trDesc" value="${isTrEntry?esc(e.description||'资金调拨'):'资金调拨'}"></div>
        <div class="field full">
          <label>账户对调：卖出账户 → 买入账户</label>
          <div class="tr-route">
            <select class="inp" id="trFromSel" name="tr_from">${trFromOpts}</select>
            <span class="tr-arrow">→</span>
            <select class="inp" name="tr_to" id="trTo">${trOpts}</select>
          </div>
          <div class="hint" id="trRouteTip" style="margin-top:6px"></div>
        </div>
        <div class="field" id="trOutAmtWrap"><label>卖出金额 * <span class="cur-chip" id="trOutCur">${esc(trFromAcc.currency)}</span></label>
          <input class="inp" type="number" step="0.01" min="0" name="tr_amount" id="trAmount" placeholder="0.00" value="${(!isNew && !isTrEntry) ? (parseFloat(e.credit)||parseFloat(e.debit)||'') : ''}"></div>
        <div class="field"><label>买入金额 <span class="cur-chip" id="trInCur"></span></label>
          <input class="inp" type="number" step="0.01" min="0" name="tr_to_amount" id="trToAmount" placeholder="0.00"></div>
        <div class="field full">
          <label style="display:flex;align-items:center;justify-content:space-between">
            <span>🧩 多笔合记 / 小明细<span class="muted small" style="font-weight:400">　这笔调拨由几笔组成时用，导出仍合并为一笔，明细写在摘要括号里</span></span>
            <button type="button" class="btn sm" id="trItemAddBtn">＋ 添加小明细</button>
          </label>
          <div id="trItemEditor" class="item-editor"></div>
          <div id="trItemSumTip" class="hint" style="margin-top:6px"></div>
        </div>
        <div class="field full"><label>备注（可选）</label>
          <textarea class="inp" name="tr_note" id="trNote" rows="2" placeholder="例如：港币换人民币、提取备用金、上缴集团资金池…"></textarea></div>
        <div class="field full">
          <div class="hint">${isTrEntry
            ? '保存后：两条流水一起更新；把买入账户换成「集团（外部）」会删掉对方那条，只剩本账户这一笔支出。'
            : '保存后：卖出账户记 <b>支出</b>，买入账户记 <b>收入</b>，两笔同时入账并自动配对；删掉任一笔，另一笔会跟着删。'}</div>
        </div>
      </div>
      <div class="modal-actions">
        ${!isNew?'<button type="button" class="btn danger left" data-action="entry-del" data-id="'+e.id+'"'+(e.transfer_id?' data-tr="1"':'')+'>删除此流水</button>':''}
        <button type="button" class="btn" data-action="modal-close">取消</button>
        <button type="submit" class="btn primary">${isNew ? '上传流水' : '保存修改'}</button>
      </div>
    </form>`);

  const form = $('#entryForm');
  if(receiptEntry){
    form.dataset.fromReceipt='1';
    form.refreshReceiptFiles = async ()=>{
      const {entry} = await agReadReceipt(e.id);
      if(!form.isConnected)return;
      e.attachments=entry.attachments;
      $('#attZone',form).innerHTML=attZoneHTML(e);
      bindZone();
      agMarkReceipt(e.id,{edited:true});
      agScheduleRefresh();
    };
  }
  if(typeof EntryEditor!=='undefined')EntryEditor.mount(form,acc,e);
  else PlanSubjects.entry(form,acc);

  /* ---------- 集团下拨：勾上只是加个标记，支出照常填；保存时后端补一笔等额收入；该模式不要标签备注 ---------- */
  (function groupIn(){
    const chk = $('#grpInChk'); if(!chk) return;
    const noteField = $('#entNoteField');
    const apply = ()=>{
      if(noteField) noteField.style.display = chk.checked ? 'none' : '';
    };
    chk.addEventListener('change', apply);
    apply();
  })();

  /* 换账户时币种跟着变：金额数字不折算，只把提示说清楚 */
  (function accSwitch(){
    const sel = $('#entAcc'); if(!sel) return;
    const tip = $('#entAccTip');
    const sync = ()=>{
      const a = accById(+sel.value) || acc;
      const dc = $('#entDebitCur'), cc = $('#entCreditCur');
      if(dc) dc.textContent = a.currency;
      if(cc) cc.textContent = a.currency;
      if(!tip) return;
      if(a.currency !== acc.currency){
        tip.textContent = `⚠️ 币种从 ${acc.currency} 换成 ${a.currency}：金额不会自动折算，保存前按新账户币种核对`;
        tip.style.color = 'var(--red)';
      }else if(a.company_id !== acc.company_id){
        tip.textContent = `换到「${esc((compById(a.company_id)||{}).name||'其他公司')}」的账户，保存后两家公司余额各变一次`;
        tip.style.color = '';
      }else{
        tip.textContent = '';
      }
    };
    sel.addEventListener('change', sync);
    sync();
  })();

  /* ---------- 支付方式 / 打印模板 / 汇款人·收款人档案 / 打印资料 ----------
     汇款单票面上一大半栏位流水里根本没有（汇款人地址、收款账号、收款银行、SWIFT…）。
     这里把它们分成两类：
       · 归档案的（汇款人 / 收款人）—— 下拉点一下整组带出来，存 payees 表，
         并把档案 id 记到这笔流水上（entries.remitter_id / beneficiary_id），
         以后重打这一笔还是当时的资料，不会被后填的覆盖
       · 归公司的（手续费扣款账号这类每笔单独定的）—— 按「公司 + 模板」存一份，
         下次新增流水选到同一个模板自动带出。存 data/print/pay_profiles.json */
  (function payBlock(){
    const pm = $('#entPayMethod'), tp = $('#entPrintTpl'), box = $('#entPayBox'),
          fieldsBox = $('#entPayFields'), stateEl = $('#entPayState');
    if(!pm || !tp || !box || !fieldsBox) return;
    const coId = (accById(e.account_id) || {}).company_id || (isAllCo() ? 0 : S.company) || 0;
    const remIn = $('#entRemitter'), remId = $('#entRemitterId'),
          benIn = $('#entBeneficiary'), benId = $('#entBeneficiaryId'),
          dlRem = $('#dlRemitter'), dlBen = $('#dlBeneficiary');
    let tpls = null, timer = null, curTpl = '', manual = [];
    const arch = { remitter: [], beneficiary: [] };

    const say = (t, cls)=>{
      if(!stateEl) return;
      stateEl.textContent = t || '';
      stateEl.style.color = cls === 'bad' ? 'var(--red)' : (cls === 'ok' ? 'var(--green)' : '');
    };
    const KW = {
      check: ['支票', '本票', '提款'],
      remit: ['汇款', '匯款', '电汇', '電滙', '匯款單', '汇款单']
    };
    const like = t => (KW[pm.value] || []).some(k => (t.name || '').includes(k));

    async function loadTpls(){
      if(tpls) return tpls;
      try{ tpls = (await api('/api/print/templates')).items || []; }
      catch(err){ tpls = []; say('取模板列表失败：' + err.message, 'bad'); }
      return tpls;
    }
    function paintTpl(){
      const cur = tp.value;
      const list = (tpls || []).slice().sort((a, b) => (like(b) ? 1 : 0) - (like(a) ? 1 : 0));
      tp.innerHTML = '<option value="">（不指定，打印时再挑）</option>'
        + list.map(t => `<option value="${t.id}">${esc(t.name)}</option>`).join('');
      if(cur && list.some(t => t.id === cur)) tp.value = cur;
    }
    /* 选了支付方式就替人挑一个名字对得上的模板；人已经挑了匹配的就别动 */
    function autoPick(){
      if(!pm.value || !(tpls || []).length) return;
      const cur = tpls.find(t => t.id === tp.value);
      if(cur && like(cur)) return;
      const first = tpls.find(like);
      if(first) tp.value = first.id;
    }

    /* ---------- 档案下拉 ---------- */
    async function loadArch(kind){
      try{
        const r = await api('/api/payees?kind=' + kind + '&company_id=' + coId);
        arch[kind] = r.items || [];
      }catch(_){ arch[kind] = []; }
      const dl = kind === 'remitter' ? dlRem : dlBen;
      if(dl) dl.innerHTML = arch[kind].map(a =>
        `<option value="${esc(a.name)}">${esc([a.bank, a.account].filter(Boolean).join(' · '))}</option>`).join('');
    }
    const findArch = (kind, name) => arch[kind].find(a => a.name === String(name || '').trim()) || null;

    /* 档案 → 表单：按 (kind, slot) 找输入框，整组灌进去 */
    function applyArch(kind){
      const inEl = kind === 'remitter' ? remIn : benIn;
      const a = findArch(kind, inEl.value);
      const idEl = kind === 'remitter' ? remId : benId;
      if(idEl) idEl.value = a ? a.id : 0;
      if(kind === 'beneficiary'){
        /* 收款人名字直接同步到「对方单位」：选档案、或者手打一个新名字都同步 */
        const pf = $('#entryForm [name="party"]');
        const nm = String(inEl.value || '').trim();
        if(pf && nm && pf.value!==nm){pf.value=nm;pf.dispatchEvent(new Event('input'))}
      }
      if(!a) return;
      $$('[data-paykind="' + kind + '"]', fieldsBox).forEach(el => {
        const v = a[el.dataset.payslot];
        if(v !== undefined && v !== null && String(v) !== '') el.value = String(v);
      });
      say('已带出「' + a.name + '」的地址账号', 'ok');
    }

    /* ---------- 表单渲染 ---------- */
    const GROUP = { remitter: '汇款方', beneficiary: '收款方', '': '其它（按公司记住）' };
    async function loadManual(){
      curTpl = tp.value;
      if(!curTpl){
        box.style.display = 'none'; fieldsBox.innerHTML = ''; say('');
        return;
      }
      let r;
      try{ r = await api('/api/print/tpl-fields/' + encodeURIComponent(curTpl)); }
      catch(err){ say('取模板栏位失败：' + err.message, 'bad'); return; }
      manual = r.manual || [];
      if(!manual.length){
        box.style.display = 'none'; fieldsBox.innerHTML = '';
        say('这套模板的栏位都能从流水带出来，不用补填');
        return;
      }
      let saved = {};
      try{
        saved = (await api('/api/print/pay-profile?company_id=' + coId
                           + '&tpl_id=' + encodeURIComponent(curTpl))).values || {};
      }catch(_){ /* 带不出来不挡事，照样给空表单 */ }
      box.style.display = '';
      const groups = [['remitter'], ['beneficiary'], ['']];
      let h = '';
      groups.forEach(g => {
        const items = manual.filter(f => (f.kind || '') === g[0]);
        if(!items.length) return;
        h += `<div class="pay-grp">${GROUP[g[0]]}</div>`;
        h += items.map(f => {
          const ids = (f.ids && f.ids.length) ? f.ids : [f.id];
          const val = ids.map(i => saved[i]).find(v => v) || '';
          return `<div class="pay-f">
            <label title="${esc(f.name)}">${esc(f.label || f.name)}</label>
            <input class="inp" data-payf="${esc(ids.join(','))}"
                   ${f.kind ? `data-paykind="${f.kind}" data-payslot="${esc(f.slot)}"` : ''}
                   value="${esc(val)}" placeholder="${esc(f.label || f.name)}">
          </div>`;
        }).join('');
      });
      fieldsBox.innerHTML = h;
      /* 已有档案 id（编辑旧流水）→ 把档案里的资料铺进表单 */
      [['remitter', remId, remIn], ['beneficiary', benId, benIn]].forEach(([kind, idEl, inEl]) => {
        const a = arch[kind].find(x => String(x.id) === String(idEl.value || 0));
        if(a){ if(inEl) inEl.value = a.name; applyArch(kind); }
        else if(inEl && !inEl.value && idEl.value) idEl.value = 0;
      });
      const n = Object.keys(saved).length;
      say(n ? `已带出上次填的 ${n} 栏` : '');
    }

    function collect(){
      const out = {};
      $$('[data-payf]', fieldsBox).forEach(el => {
        const v = el.value.trim();
        if(!v || el.dataset.paykind) return;      /* 归档案的栏位不进公司资料 */
        el.dataset.payf.split(',').forEach(id => { out[id] = v; });
      });
      return out;
    }
    async function saveNow(){
      if(!curTpl) return;
      const values = collect();
      if(!Object.keys(values).length) return;      /* 全空就不碰服务端，别把上次存的清掉 */
      try{
        await jput('/api/print/pay-profile', { company_id: coId, tpl_id: curTpl, values });
      }catch(err){
        say('按公司记住失败：' + err.message, 'bad');
      }
    }
    const touch = ()=>{ clearTimeout(timer); timer = setTimeout(saveNow, 900); };

    fieldsBox.addEventListener('input', touch);
    pm.addEventListener('change', async ()=>{
      await loadTpls(); paintTpl(); autoPick(); await loadManual();
    });
    tp.addEventListener('change', ()=>{ loadManual(); });
    [[remIn, 'remitter'], [benIn, 'beneficiary']].forEach(([el, kind]) => {
      if(!el) return;
      el.addEventListener('change', ()=>applyArch(kind));
      el.addEventListener('input', ()=>{
        const idEl = kind === 'remitter' ? remId : benId;
        if(idEl && !findArch(kind, el.value) && idEl.value) idEl.value = 0;
      });
    });
    /* 弹窗关掉前把没发出去的改动落盘（防抖还没到点就关了） */
    window.__entPayFlush = ()=>{ clearTimeout(timer); saveNow(); };

    /* 提交前只做一件事：把「按公司记住」的栏位落盘。
       汇款人/收款人档案是只读的 —— 选了带出，改了只对当前这笔有效，不回写档案。 */
    window.__entPaySync = async ()=>{
      clearTimeout(timer);
      await saveNow();
    };

    (async ()=>{
      await Promise.all([loadTpls(), loadArch('remitter'), loadArch('beneficiary')]);
      paintTpl();
      if(e.print_tpl) tp.value = e.print_tpl;
      else autoPick();
      if(tp.value) await loadManual();
    })();
  })();

  /* ---------- 资金调拨模式（新增时可切换） ---------- */
  let entMode = 'normal';
  const syncTrTo = ()=>{
    const to = +($('#trTo')?.value || 0);
    const toAcc = to ? accById(to) : null;
    const inCur = $('#trInCur'), toAmt = $('#trToAmount'), amt = $('#trAmount'), tip = $('#trRouteTip');
    if(!inCur || !toAmt || !amt) return;
    inCur.textContent = toAcc ? toAcc.currency : '';
    if(!toAcc){
      toAmt.value = ''; toAmt.disabled = true;
      if(tip) tip.innerHTML = '调入方在集团外部：只记本账户这一笔支出，不生成对方流水。';
      return;
    }
    toAmt.disabled = false;
    const same = toAcc.currency === trFromAcc.currency;
    if(tip) tip.innerHTML = same
      ? '同币种，买入金额自动等于卖出金额（也可手改）。'
      : `跨币种（${esc(trFromAcc.currency)} → ${esc(toAcc.currency)}）：先填卖出金额，再填买入金额，两边按各自币种同时入账。`;
    if(same) toAmt.value = amt.value;
  };
  const setEntMode = m=>{
    entMode = m;
    const g1 = $('#nfGroup'), g2 = $('#tfGroup');
    if(g1) g1.style.display = (m==='normal') ? '' : 'none';
    if(g2) g2.style.display = (m==='transfer') ? '' : 'none';
    $$('.ent-mode-btn').forEach(b=>b.classList.toggle('on', b.dataset.emode===m));
    // 隐藏的普通表单不应该参与必填校验（否则调拨模式提交被拦下且无法聚焦）
    if(form.description) form.description.required = (m==='normal');
    if(form.date) form.date.required = (m==='normal');
    if(form.tr_amount) form.tr_amount.required = (m==='transfer');
    if(m==='transfer') syncTrTo();
  };
  const seg = $('#entModeSeg');
  if(seg) seg.addEventListener('click', ev=>{
    const b = ev.target.closest('[data-emode]'); if(!b) return;
    setEntMode(b.dataset.emode);
  });
  if($('#trTo')){
    $('#trTo').addEventListener('change', syncTrTo);
    $('#trAmount').addEventListener('input', ()=>{
      const to = +($('#trTo').value || 0), toAcc = to ? accById(to) : null;
      if(toAcc && toAcc.currency === trFromAcc.currency) $('#trToAmount').value = $('#trAmount').value;
    });
    syncTrTo();
  }
  /* 卖出账户也能换：换完重建买入选项（排除同一个账户），币种跟着变 */
  const trFromSel = $('#trFromSel');
  if(trFromSel){
    trFromSel.addEventListener('change', ()=>{
      trFromAcc = accById(+trFromSel.value) || trFromAcc;
      const toSel = $('#trTo'), cur = $('#trOutCur');
      if(cur) cur.textContent = trFromAcc.currency;
      if(toSel){
        toSel.innerHTML = trOptsHTML(trFromAcc.id);
        toSel.value = '0';
      }
      syncTrTo();
    });
  }

  /* ---------- 调拨的小明细：挂在调出那条流水上 ---------- */
  let trItems = ((isTrEntry && e.items) || []).map(it=>({
    description: it.description || '', party: it.party || '', amount: it.amount || ''}));
  const trItemBox = $('#trItemEditor'), trItemTip = $('#trItemSumTip');
  const trItemsTotal = ()=> trItems.reduce((s,it)=>s+(parseFloat(it.amount)||0), 0);
  function paintTrItemTip(){
    if(!trItemTip) return;
    trItemTip.innerHTML = trItems.length
      ? `已加 ${trItems.length} 行，合计 <b>${fmt(trItemsTotal())}</b>。金额以「卖出金额」为准，明细只用于导出展开。`
      : '';
  }
  function renderTrItems(){
    if(!trItemBox) return;
    trItemBox.innerHTML = trItems.length
      ? `<div class="item-line item-head"><span>#</span><span>小明细摘要</span><span>对方单位</span><span>金额</span><span></span></div>`
        + trItems.map((it,i)=>`
          <div class="item-line" data-i="${i}">
            <span class="muted small ctr">${i+1}</span>
            <input class="inp" data-k="description" value="${esc(it.description)}" placeholder="例如：11 月租金">
            <input class="inp" data-k="party" value="${esc(it.party)}" placeholder="对方（可空）">
            <input class="inp" type="number" step="0.01" min="0" data-k="amount" value="${esc(it.amount)}" placeholder="0.00">
            <button type="button" class="btn sm danger" data-tri-del="${i}" title="删除这行明细">✕</button>
          </div>`).join('')
      : '<div class="hint">还没有小明细。点右上「＋ 添加小明细」，把这次调拨拆成几笔（导出按小笔展开）。</div>';
    paintTrItemTip();
  }
  if($('#trItemAddBtn')){
    $('#trItemAddBtn').addEventListener('click', ()=>{
      const last = trItems[trItems.length-1];
      trItems.push({description:'', party:last?last.party:'', amount:''});
      renderTrItems();
      const lines = $$('.item-line[data-i]', trItemBox);
      lines[lines.length-1]?.querySelector('input')?.focus();
    });
    trItemBox.addEventListener('input', ev=>{
      const line = ev.target.closest('.item-line'); if(!line) return;
      const i = +line.dataset.i, k = ev.target.dataset.k; if(!k) return;
      trItems[i][k] = ev.target.value;
      paintTrItemTip();        // 只刷新合计，不重建 DOM（重建会把正在输入的框换掉）
    });
    trItemBox.addEventListener('click', ev=>{
      const b = ev.target.closest('[data-tri-del]'); if(!b) return;
      ev.preventDefault(); ev.stopPropagation();
      trItems.splice(+b.dataset.triDel, 1);
      renderTrItems();
    });
    renderTrItems();
  }

  /* ---------- 编辑已有的调拨：拉两边原值填进来，直接开在调拨模式 ----------
     调拨是一组两条流水，所以无论从「支出那条」还是「收入那条」点编辑进来，
     表单显示的都是整组：卖出=调出腿账户，买入=调入腿账户。 */
  if(isTrEntry){
    setEntMode('transfer');
    api(`/api/transfers/${encodeURIComponent(e.transfer_id)}`).then(g=>{
      const o = g.out, i = g.in;
      if(!o) return;
      trFromAcc = accById(o.account_id) || trFromAcc;
      const fromSel = $('#trFromSel'), cur = $('#trOutCur'), toSel = $('#trTo');
      if(fromSel) fromSel.value = String(trFromAcc.id);
      if(cur) cur.textContent = trFromAcc.currency;
      if(toSel){
        toSel.innerHTML = trOptsHTML(trFromAcc.id);
        toSel.value = i ? String(i.account_id) : '0';
      }
      $('#trDate').value = o.date || e.date;
      $('#trDesc').value = o.description || '资金调拨';
      $('#trNote').value = o.note || '';
      $('#trAmount').value = o.credit || '';
      const toAmt = $('#trToAmount');
      if(toAmt) toAmt.value = i ? (i.debit || '') : '';
      trItems = (o.items || []).map(it=>({description: it.description || '', party: it.party || '',
                                           amount: it.amount || ''}));
      renderTrItems();
      syncTrTo();
    }).catch(err=>jfFlash('读取调拨信息失败：' + err.message, true));
  }

  /* ---------- 未兑现 ⇒ 日期强制同步今天 ----------
     勾上「未兑现 / 未到账」，日期立即锁成今天且不可改（后端同样会强制写今天，
     防止只改备注时日期又飘回旧值）；取消勾选则恢复原来填的日期。 */
  (function pendLockDate(){
    const chk = $('#pendChk'), di = $('#entDate'), tip = $('#entDateTip');
    if(!chk || !di) return;
    const today = S.today || new Date().toISOString().slice(0,10);
    let saved = di.value;                     // 勾选前的日期，取消勾选时还原
    const apply = ()=>{
      if(chk.checked){
        if(!di.readOnly) saved = di.value;
        di.value = today;
        di.readOnly = true;
        di.classList.add('locked');
        if(tip){ tip.textContent = '　未兑现/未到账，自动用今天'; }
      }else{
        di.readOnly = false;
        di.classList.remove('locked');
        if(tip) tip.textContent = '';
        if(saved) di.value = saved;
      }
    };
    di.addEventListener('input', ()=>{ if(!chk.checked) saved = di.value; });
    chk.addEventListener('change', apply);
    apply();                                  // 编辑本来就未兑现的流水时，打开即显示今天
  })();

  /* ---------- 多笔合记：小明细编辑 ---------- */
  const itemBox = $('#itemEditor'), itemTip = $('#itemSumTip');
  const validItems = () => items.filter(it=>(parseFloat(it.amount)||0)>0);
  const itemsTotal = () => validItems().reduce((s,it)=>s+(parseFloat(it.amount)||0),0);
  const comboActive = () => validItems().length >= 2;   // 至少 2 笔才算组合分录
  const itemDir = () => {                               // 方向跟随上方金额框
    const d = parseFloat(form.debit.value)||0, c = parseFloat(form.credit.value)||0;
    if(d>0 && c<=0) return 'debit';
    if(c>0 && d<=0) return 'credit';
    return '';
  };
  function paintItemSum(){
    const total = itemsTotal(), dir = itemDir();
    if(comboActive()){
      const dirTxt = dir ? (dir==='debit'?'收入':'支出') : '（⚠️ 请先填上方“收入/支出”金额确定方向）';
      itemTip.innerHTML = `明细合计 <b>${fmt(total)}</b>　·　保存时以明细合计作为本笔金额，方向：${dirTxt}；导出仍合并为一笔，这 ${validItems().length} 笔小明细列在摘要括号里。`;
    } else if(items.length){
      itemTip.innerHTML = `已加 ${items.length} 行，合计 <b>${fmt(total)}</b>。至少 2 笔有金额才会按明细合计记账，否则仍是普通一笔。`;
    } else {
      itemTip.innerHTML = '';
    }
  }
  function renderItems(){
    if(!items.length){
      itemBox.innerHTML = '<div class="hint">还没有小明细。点右上「＋ 添加小明细」，把这一笔拆成多笔（例如：一笔付工资 5 万，拆成每人一行）。</div>';
    } else {
      itemBox.innerHTML =
        `<div class="item-line item-head"><span>#</span><span>小明细摘要</span><span>对方单位</span><span>金额</span><span></span></div>`
        + items.map((it,i)=>`
          <div class="item-line" data-i="${i}">
            <span class="muted small ctr">${i+1}</span>
            <input class="inp" data-k="description" value="${esc(it.description)}" placeholder="例如：梁烈 10 月工资">
            <input class="inp" data-k="party" value="${esc(it.party)}" placeholder="对方（可空）">
            <input class="inp" type="number" step="0.01" min="0" data-k="amount" value="${esc(it.amount)}" placeholder="0.00">
            <button type="button" class="btn sm danger" data-item-del="${i}" title="删除这行明细">✕</button>
          </div>`).join('');
    }
    paintItemSum();
  }
  $('#itemAddBtn').addEventListener('click', ()=>{
    const last = items[items.length-1];
    items.push({description:'', party:last?last.party:'', amount:''});
    renderItems();
    const lines = $$('.item-line[data-i]', itemBox);
    lines[lines.length-1]?.querySelector('input')?.focus();
  });
  itemBox.addEventListener('input', ev=>{
    const line = ev.target.closest('.item-line'); if(!line) return;
    const i = +line.dataset.i, k = ev.target.dataset.k; if(!k) return;
    items[i][k] = ev.target.value;
    // 改的是明细金额，且已经够 2 笔 → 顺手把上方金额框同步成合计（不在用户编辑金额框时抢值）
    if(k==='amount' && comboActive()){
      const dir = itemDir(), total = itemsTotal();
      if(dir==='debit') form.debit.value = total.toFixed(2);
      else if(dir==='credit') form.credit.value = total.toFixed(2);
    }
    paintItemSum();
  });
  itemBox.addEventListener('click', ev=>{
    const b = ev.target.closest('[data-item-del]'); if(!b) return;
    ev.preventDefault(); ev.stopPropagation();
    items.splice(+b.dataset.itemDel, 1);
    renderItems();
  });
  ['debit','credit'].forEach(k=>form[k].addEventListener('input', paintItemSum));
  renderItems();
  // 未兑现智能默认：新增时填了支出+单据号 → 自动勾选
  if(isNew){
    const chk=$('#pendChk'); let touched=false;
    chk.addEventListener('change', ()=>touched=true);
    const auto=()=>{
      if(touched) return;
      chk.checked = (parseFloat(form.credit.value)||0)>0 && form.check_no.value.trim().length>0;
    };
    form.credit.addEventListener('input', auto);
    form.check_no.addEventListener('input', auto);
  }
  // 弹窗内直接新建标签
  const renderPicker = () => {
    $('#tagPicker').innerHTML = S.tags.map(t=>
      `<span class="tagchip" data-action="tag-toggle" data-id="${t.id}" style="background:${t.color};opacity:${tmpTags.has(t.id)?1:.35};${tmpTags.has(t.id)?'outline:2px solid #0f172a':''}">${esc(t.name)}</span>`).join('') || '<span class="hint">暂无标签，可点右上角"新建标签"创建</span>';
  };
  const tagForm = $('#tagNewForm');
  $('#tagNewBtn').addEventListener('click', ()=>{
    tagForm.style.display = tagForm.style.display==='none' ? 'flex' : 'none';
    if(tagForm.style.display==='flex') $('#tagNewName').focus();
  });
  $('#tagNewCancel').addEventListener('click', ()=>{
    tagForm.style.display='none'; $('#tagNewName').value='';
  });
  $('#tagNewOk').addEventListener('click', async ()=>{
    const name = $('#tagNewName').value.trim();
    if(!name){ alert('请输入标签名称'); return; }
    try{
      const t = await jpost('/api/tags', {name, color:$('#tagNewColor').value});
      S.tags.push(t); tmpTags.add(t.id); renderPicker();
      tagForm.style.display='none'; $('#tagNewName').value='';
    }catch(err){ alert(err.message); }
  });
  // 附件：编辑态直接上传；新增态先暂存
  let stagedFiles = [];

  /* ---------- 上传单据，AI 识别后自动填表（只填不写库，保存仍由人点） ----------
     2026-12-04 增强：
       · 一次可以传多张（最多 8 个），也能直接 Ctrl+V 粘贴截图；
       · 可以写一句人话备注跟单据一起交给模型（"这是9月租金""分开记两笔"）；
       · 认出多笔时不硬塞进表单，而是进「汇总确认」弹窗：可翻页、逐格改、
         勾选要入账的，确认后一次性写库（走 /api/entries/batch，全成或全不成）。 */
  (function aiParseEntry(){
    const drop = $('#aiDrop'), picker = $('#aiFile'), state = $('#aiState'),
          noteEl = $('#aiNote');
    if(!drop || !picker || !state) return;

    let rows = [];             // 候选流水：{date,description,party,check_no,note,dir,amount,src,on,dup}
    const say = (html, cls)=>{
      state.style.display = html ? 'block' : 'none';
      state.className = 'ai-state' + (cls ? ' ' + cls : '');
      state.innerHTML = html || '';
    };
    const r2n = v => Math.round((parseFloat(v) || 0) * 100) / 100;

    /* ---- 待发送队列：选文件/拖进来/粘贴都只是排队，点「发送」才真的调模型 ---- */
    let queue = [];
    function paintQueue(){
      const q = $('#aiQueue'), btn = $('#aiSendBtn'), clr = $('#aiQueueClear'), hint = $('#aiSendHint');
      if(!q) return;
      if(!queue.length){
        q.style.display = 'none'; q.innerHTML = '';
        if(btn){ btn.disabled = true; btn.textContent = '发送给 AI 识别'; }
        if(clr) clr.style.display = 'none';
        if(hint) hint.textContent = '选好文件、写好备注，再点左边按钮发送';
        return;
      }
      q.style.display = 'block';
      q.innerHTML = queue.map((f, i) => `<div class="ai-q-item">
          <span class="ai-q-name">📄 ${esc(f.name)}</span>
          <span class="muted small">${(f.size/1024).toFixed(0)} KB</span>
          <button type="button" class="btn sm danger" data-aiq="${i}">移除</button>
        </div>`).join('');
      if(btn){ btn.disabled = false; btn.textContent = `发送给 AI 识别（${queue.length} 个文件）`; }
      if(clr) clr.style.display = '';
      if(hint) hint.textContent = '还没发出去 —— 点左边按钮才会开始识别';
    }
    function queueFiles(list){
      const add = [...(list || [])].filter(f => f && f.size);
      if(!add.length) return;
      if(queue.length + add.length > 8){
        say(`一次最多 8 个文件，现在已选 ${queue.length} 个，先发一批再添。`, 'err');
        return;
      }
      queue.push(...add);
      paintQueue();
      say(`已选 <b>${queue.length}</b> 个文件，还没发送。写好备注后点「发送给 AI 识别」。`, 'info');
    }
    async function sendQueue(){
      if(!queue.length){ say('先选文件，再点发送。', 'warn'); return; }
      const btn = $('#aiSendBtn');
      if(btn) btn.disabled = true;
      const list = queue.slice();
      queue = [];
      paintQueue();
      if(btn) btn.disabled = true;              /* paintQueue 会因队列空而置灰，这里保持发送中不可点 */
      await runFiles(list);
      paintQueue();
    }

    async function runFiles(fileList){
      const list = [...(fileList || [])].filter(f => f && f.size);
      if(!list.length) return;
      if(list.length > 8){ say('一次最多 8 个文件，先分两批传。', 'err'); return; }
      const big = list.find(f => f.size > 25 * 1024 * 1024);
      if(big){ say(`「${esc(big.name)}」超过 25MB，请压缩后再传。`, 'err'); return; }

      drop.classList.add('busy');
      say('<span class="spin"></span> 正在识别 ' + list.length + ' 张单据…（PDF 会慢一点）', 'info');
      try{
        const fd = new FormData();
        list.forEach(f => fd.append('file', f, f.name || 'receipt.png'));
        fd.append('account_id', String(e.account_id || ''));
        fd.append('note', (noteEl && noteEl.value || '').trim());
        const r = await fetch('/api/agent/parse-entries', {method:'POST', body: fd});
        const d = await r.json();
        if(!d.ok) throw new Error(d.error || '识别失败');

        const got = (d.items || []).map(x => ({
          date: x.date || '', description: x.description || '', party: x.party || '',
          check_no: x.check_no || '', note: x.note || '', src: x.src || '',
          dir: (+x.debit > 0) ? 'in' : 'out',
          amount: r2n(+x.debit || +x.credit || 0),
          on: true
        }));
        /* 重新识别 = 整批重来，不在旧结果上叠加（改过一次再让 AI 重认，不会记成两套） */
        rows = got;

        const bad = d.errors || [];
        if(!got.length){
          say('没认出有效内容。换张更清晰的单据，或在备注里写一句这是什么。', 'warn');
          return;
        }
        /* 单据留作这笔流水的凭证 */
        list.forEach(f => stagedFiles.push(f));
        const sl = $('#stagedList'); if(sl) sl.innerHTML = stagedListHTML();
        say(`认出 <b>${got.length}</b> 笔，正在打开核对表…`
            + (bad.length ? `<br><span class="ai-warn">${bad.length} 张没认出来：${esc(bad[0])}</span>` : ''),
            'ok');
        openBatch();
      }catch(err){
        say('识别失败：' + esc(err.message) + '<br>可以直接手填，不影响保存。', 'err');
      }finally{
        drop.classList.remove('busy');
      }
    }

    /* ---- 粘贴截图：剪贴板里有图片就接住，纯文字照常进输入框 ---- */
    function onPaste(ev){
      if(overlay.classList.contains('hidden')) return;
      const cd = ev.clipboardData;
      if(!cd || !cd.items) return;
      const got = [];
      for(const it of cd.items){
        if(it.kind === 'file' && /^image\//i.test(it.type)){
          const f = it.getAsFile();
          if(f){
            const stamp = new Date().toISOString().replace(/[-:T.Z]/g, '').slice(0, 14);
            got.push(new File([f], `pasted-${stamp}-${got.length + 1}.png`, {type: f.type || 'image/png'}));
          }
        }
      }
      if(got.length){ ev.preventDefault(); const panel=drop.closest('details');if(panel)panel.open=true;queueFiles(got); }
    }
    if(window.__aiPaste) document.removeEventListener('paste', window.__aiPaste);
    window.__aiPaste = onPaste;
    document.addEventListener('paste', onPaste);

    /* ---- 审核弹层：AI 判断的结果全摆在这一张表上 ----
       一条线：上传单据 → AI 判断 → 这里逐格改 → 选收支/支付方式 → 上传流水。
       只有这一层窗：打开时后台查重，命中就在行上标黄，不拦人；
       按钮始终只有一个名字：上传流水。点它直接写库，不再弹二次确认。 */
    function openBatch(){
      if(!rows.length) return;
      document.querySelectorAll('.aib-overlay').forEach(x => x.remove());   /* 重识别时只留最新一层 */
      const acc = accById(e.account_id);
      const cur = acc ? acc.currency : '';
      const PM_KEY = 'jbPayMethod:' + (e.account_id || 0);
      let payMethod = localStorage.getItem(PM_KEY) || '';
      let tpl = '';
      const wrap = document.createElement('div');
      wrap.className = 'aib-overlay';
      document.body.appendChild(wrap);

      const cnt  = () => rows.filter(r => r.on).length;
      const dupN = () => rows.filter(r => r.on && r.dup).length;
      const sum  = () => rows.reduce((s, r) => s + (r.on ? (+r.amount || 0) : 0), 0);
      /* 按钮只有一个名字：上传流水。改笔数、重识别都不换词 */
      const okText = () => '上传流水' + (cnt() ? `（${cnt()} 笔）` : '');
      const bodyOf = (list) => (list || []).map(r => ({
        account_id: e.account_id, date: r.date,
        description: r.description || r.party || 'AI 识别流水',
        party: r.party || '', check_no: r.check_no || '',
        project: '', note: r.note || '', pending: 0,
        debit:  r.dir === 'in'  ? r2n(r.amount) : 0,
        credit: r.dir === 'out' ? r2n(r.amount) : 0
      }));

      /* 模板按支付方式自动配一套名字对得上的（支票 → 支票模板，汇款 → 汇款单） */
      const KW = { check: ['支票', '本票', '提款'],
                   remit: ['汇款', '匯款', '电汇', '電滙', '匯款單', '汇款单'] };
      let tpls = [];
      function pickTpl(){
        tpl = '';
        if(!payMethod || !tpls.length) return;
        const kws = KW[payMethod] || [];
        const t = tpls.find(x => kws.some(k => String(x.name || '').includes(k)));
        if(t) tpl = t.id;
      }

      function sync(){
        const s = wrap.querySelector('.aib-sum');
        if(s){
          s.innerHTML = `合计 <b>${fmt(sum())}</b> ${esc(cur)}`
            + (dupN() ? ` · <i class="aib-dupn">其中 ${dupN()} 笔疑似已记过</i>` : '');
        }
        const ok = wrap.querySelector('[data-aib="ok"]');
        if(ok){ ok.textContent = okText(); ok.disabled = !cnt(); }
        const all = wrap.querySelector('[data-aib="all"]');
        if(all) all.checked = cnt() === rows.length && rows.length > 0;
      }

      /* 查重结果只贴标，不重建整张表（否则滚动位置会跳回顶部） */
      function markDup(){
        rows.forEach((r, i) => {
          const rowEl = wrap.querySelector(`[data-row="${i}"]`);
          if(!rowEl) return;
          const hits = (r.on && r.dup && r.dup.length) ? r.dup : null;
          rowEl.classList.toggle('dup', !!hits);
          const cell = rowEl.querySelector('[data-dupcell]');
          if(cell){
            cell.innerHTML = hits
              ? `<i class="aib-dup" title="${esc(hits.map(h => '#' + h.id + ' ' + h.date + ' ' + (h.description || h.party || '')).join('\n'))}">像 #${hits[0].id}，可能已记过</i>`
              : '';
          }
        });
        sync();
      }

      function paint(){
        wrap.innerHTML = `
        <div class="aib">
          <div class="aib-hd">
            <b>AI 判断出 ${rows.length} 笔，核对后上传</b>
            <span class="aib-sub">入账账户：${esc(acc ? acc.name : '—')}${cur ? ' · ' + esc(cur) : ''}</span>
            <button type="button" class="aib-x" data-aib="close" title="关闭">✕</button>
          </div>
          <div class="aib-bar">
            <label class="aib-chk"><input type="checkbox" data-aib="all"> 全选</label>
            <span class="aib-sum"></span>
            <label class="aib-pm">支付方式
              <select class="inp" data-aib="pm">
                <option value="">不指定</option>
                <option value="check">支票</option>
                <option value="remit">汇款</option>
              </select>
            </label>
          </div>
          <div class="aib-body">
            <div class="aib-tr aib-th">
              <span></span><span>日期</span><span>摘要</span><span>对方单位</span>
              <span>收支</span><span>金额（${esc(cur)}）</span><span>单据号</span>
            </div>
            ${rows.map((r, i) => `<div class="aib-tr${r.on ? '' : ' off'}" data-row="${i}">
                <span><input type="checkbox" data-aib="on" data-i="${i}" ${r.on ? 'checked' : ''}></span>
                <span><input class="inp aib-i" type="date" data-i="${i}" data-k="date" value="${esc(r.date || '')}"></span>
                <span><input class="inp aib-i" data-i="${i}" data-k="description" value="${esc(r.description || '')}" placeholder="摘要"><span data-dupcell></span></span>
                <span><input class="inp aib-i" data-i="${i}" data-k="party" value="${esc(r.party || '')}" placeholder="对方"></span>
                <span><select class="inp aib-i" data-i="${i}" data-k="dir">
                  <option value="out" ${r.dir === 'out' ? 'selected' : ''}>支出</option>
                  <option value="in" ${r.dir === 'in' ? 'selected' : ''}>收入</option></select></span>
                <span><input class="inp aib-i aib-amt" type="number" step="0.01" min="0" data-i="${i}" data-k="amount" value="${r.amount || ''}"></span>
                <span><input class="inp aib-i" data-i="${i}" data-k="check_no" value="${esc(r.check_no || '')}" placeholder="—"></span>
              </div>`).join('')}
          </div>
          <div class="aib-ft">
            <span class="aib-tip">格子直接改；收支下拉换方向；不勾的不上传。</span>
            <button type="button" class="btn" data-aib="close">取消</button>
            <button type="button" class="btn primary" data-aib="ok">${okText()}</button>
          </div>
        </div>`;
        const pm = wrap.querySelector('[data-aib="pm"]');
        if(pm) pm.value = payMethod;
        sync();
        markDup();
      }

      /* 打开就静默查一遍：像已有的流水只在行上标黄，不挡上传 */
      async function checkDup(){
        try{
          const chk = await jpost('/api/entries/dup-check', { items: bodyOf(rows) });
          (chk.items || []).forEach(it => {
            if(it && it.hits && it.hits.length) rows[it.index].dup = it.hits;
          });
          markDup();
        }catch(err){ console.warn('查重失败', err); }
      }

      async function doSave(){
        const picked = rows.filter(r => r.on && r.amount > 0);
        if(!picked.length){ tipFlash('勾上的流水金额都要大于 0', true); return; }
        const bad = picked.find(r => !/^\d{4}-\d{2}-\d{2}$/.test(r.date));
        if(bad){ tipFlash(`「${bad.description || '有一笔'}」日期不对，先补上`, true); return; }
        const ok = wrap.querySelector('[data-aib="ok"]');
        if(ok){ ok.disabled = true; ok.textContent = '上传中…'; }
        try{
          const d = await jpost('/api/entries/batch', {
            entries: bodyOf(picked), pay_method: payMethod, print_tpl: tpl,
          });
          localStorage.setItem(PM_KEY, payMethod);
          wrap.remove();
          rows = [];
          closeModal();
          await refreshAfterWrite();
          const dups = picked.filter(r => r.dup && r.dup.length).length;
          jfFlash(`已上传 ${d.count || picked.length} 笔`
                  + (dups ? `，其中 ${dups} 笔和已有流水很像，留意一下` : ''));
        }catch(err){
          if(ok){ ok.disabled = false; ok.textContent = okText(); }
          tipFlash('上传失败：' + err.message, true);
        }
      }

      function tipFlash(msg, bad){
        const t = wrap.querySelector('.aib-tip');
        if(t){ t.textContent = msg; t.classList.toggle('err', !!bad); }
      }

      wrap.addEventListener('click', ev=>{
        if(ev.target === wrap){ wrap.remove(); return; }
        const b = ev.target.closest('[data-aib]');
        if(!b) return;
        if(b.dataset.aib === 'close'){ wrap.remove(); return; }
        if(b.dataset.aib === 'ok'){ doSave(); }
      });
      wrap.addEventListener('change', ev=>{
        const t = ev.target;
        if(t.dataset.aib === 'all'){
          rows.forEach(r => { r.on = t.checked; });
          wrap.querySelectorAll('[data-aib="on"]').forEach(x => { x.checked = t.checked; });
          wrap.querySelectorAll('[data-row]').forEach((el, i) => el.classList.toggle('off', !rows[i].on));
          markDup();
          return;
        }
        if(t.dataset.aib === 'on'){
          const i = +t.dataset.i;
          rows[i].on = t.checked;
          const rowEl = wrap.querySelector(`[data-row="${i}"]`);
          if(rowEl) rowEl.classList.toggle('off', !t.checked);
          markDup();
          return;
        }
        if(t.dataset.aib === 'pm'){
          payMethod = t.value;
          pickTpl();
          return;
        }
        if(t.dataset.k){
          const i = +t.dataset.i, k = t.dataset.k;
          if(k === 'amount') rows[i].amount = r2n(t.value);
          else if(k === 'dir') rows[i].dir = t.value;
          else rows[i][k] = t.value;
          sync();
        }
      });

      paint();
      (async()=>{
        try{ tpls = (await api('/api/print/templates')).items || []; }catch(_){ /* 没模板就只记支付方式 */ }
        pickTpl();
      })();
      checkDup();
    }

    drop.addEventListener('click', ()=>picker.click());
    drop.addEventListener('dragover', ev=>{ ev.preventDefault(); drop.classList.add('drag'); });
    drop.addEventListener('dragleave', ()=>drop.classList.remove('drag'));
    drop.addEventListener('drop', ev=>{
      ev.preventDefault(); drop.classList.remove('drag');
      queueFiles(ev.dataTransfer ? ev.dataTransfer.files : null);
    });
    picker.addEventListener('change', ()=>{ queueFiles(picker.files); picker.value = ''; });
    const sendBtn = $('#aiSendBtn'), clrBtn = $('#aiQueueClear'), qBox = $('#aiQueue');
    if(sendBtn) sendBtn.addEventListener('click', ()=>{ sendQueue(); });
    if(clrBtn) clrBtn.addEventListener('click', ()=>{ queue = []; paintQueue(); say('已清空待发送的文件。', ''); });
    if(qBox) qBox.addEventListener('click', ev=>{
      const b = ev.target.closest('[data-aiq]');
      if(!b) return;
      queue.splice(+b.dataset.aiq, 1);
      paintQueue();
      if(!queue.length) say('', '');
    });
    paintQueue();
  })();
  bindZone();
  function bindZone(){
    const dz = $('#dropzone',form);
    if(!dz)return;
    dz.addEventListener('click', ()=>$('#attInput').click());
    dz.addEventListener('dragover', ev=>{ev.preventDefault();dz.classList.add('drag');});
    dz.addEventListener('dragleave', ()=>dz.classList.remove('drag'));
    dz.addEventListener('drop', ev=>{ev.preventDefault();dz.classList.remove('drag');
      handleFiles([...ev.dataTransfer.files]);});
    $('#attInput').addEventListener('change', ev=>handleFiles([...ev.target.files]));
  }
  async function handleFiles(files){
    if(!files.length) return;
    if(e.id){
      await uploadFiles(e.id, files);
      if(receiptEntry)return form.refreshReceiptFiles();
      const idx = S.jr.entries.findIndex(x=>x.id===e.id);
      if(idx>=0){ S.jr.entries[idx] = (await api('/api/entries?account_id='+e.account_id)).entries.find(x=>x.id===e.id); }
      $('#attZone').innerHTML = attZoneHTML(S.jr.entries[idx]||e);
      bindZone();
    } else {
      stagedFiles.push(...files);
      $('#stagedList').innerHTML = stagedListHTML();
    }
  }
  function stagedListHTML(){
    return stagedFiles.map((f,i)=>`<div class="att-row"><span>📄 ${esc(f.name)}</span>
      <span class="muted small">${(f.size/1024).toFixed(0)} KB</span>
      <button type="button" class="btn sm danger" data-stage-del="${i}">移除</button></div>`).join('');
  }
  modalBox.addEventListener('click', function onStage(ev){
    const b = ev.target.closest('[data-stage-del]');
    if(b){ stagedFiles.splice(+b.dataset.stageDel,1); $('#stagedList').innerHTML = stagedListHTML(); }
  });
  form.addEventListener('submit', async ev=>{
    ev.preventDefault();
    if(entMode==='transfer'){
      const ta = +($('#trTo').value || 0);
      const amt = parseFloat($('#trAmount').value) || 0;
      if(!(amt>0)){ alert('请填写调拨金额'); return; }
      const toAmt = ta ? (parseFloat($('#trToAmount').value) || amt) : 0;
      const body = {
        from_account_id: trFromAcc.id,
        to_account_id: ta,
        date: $('#trDate').value,
        amount: amt,
        to_amount: toAmt,
        description: ($('#trDesc').value || '').trim() || '资金调拨',
        note: ($('#trNote').value || '').trim(),
        items: trItems.filter(it=>(parseFloat(it.amount)||0)>0).map(it=>({
          description: (it.description||'').trim(),
          party: (it.party||'').trim(),
          amount: parseFloat(it.amount)||0,
        })),
      };
      try{
        if(isTrEntry)        await jput(`/api/transfers/${encodeURIComponent(e.transfer_id)}`, body);
        else if(isNew)       await jpost('/api/transfers', body);
        else                 await jpost(`/api/transfers/convert/${e.id}`, body);   // 普通流水转调拨
        closeModal();
        if(receiptEntry)await agReceiptSaved(e.id);
        else await reloadJournal();
        loadReminders();
      }catch(err){ alert(err.message); }
      return;
    }
    if(form.querySelector('.aiProject')?.textContent==='识别中…'){jfFlash('请等待项目识别完成');return}
    if(form.finishProject){
      if(form.dataset.matching)return;
      form.dataset.matching='1';
      try{await form.finishProject()}finally{delete form.dataset.matching}
      if(!form.isConnected||entMode!=='normal')return;
    }
    const fd = new FormData(form);
    let debit = parseFloat(fd.get('debit'))||0, credit = parseFloat(fd.get('credit'))||0;
    if(debit>0 && credit>0){ alert('收入与支出只能填一项'); return; }
    // 多笔合记：≥2 笔有效明细 → 本笔金额取明细合计，方向沿用上方填的收入/支出
    const itms = validItems();
    const combo = itms.length >= 2;
    if(combo){
      const total = +itms.reduce((s,it)=>s+(parseFloat(it.amount)||0),0).toFixed(2);
      if(!(debit>0) && !(credit>0)){
        alert('这笔要按多笔明细记账，请先在上方「收入（借方）」或「支出（贷方）」填一个金额来确定方向。');
        return;
      }
      if(debit>0) debit = total; else credit = total;
    }
    /* 汇款人 / 收款人：填了资料就先落档案（新建或更新），拿回 id 记到这笔流水上。
       不落的话这些栏位只在弹窗里存在，一关就没了，打印时票面会空着。 */
    if(typeof window.__entPaySync === 'function'){
      try{ await window.__entPaySync(); }catch(_){ /* 存档案失败不挡记账 */ }
    }
    const body = {
      account_id: +($('#entAcc')?.value || e.account_id),
      // 未兑现 / 未到账的款项，日期一律记今天（与后端 pend_date 口径一致）
      date: form.pending.checked ? (S.today || fd.get('date')) : fd.get('date'), check_no: fd.get('check_no').trim(),
      description: fd.get('description').trim(), party: fd.get('party').trim(),
      project: fd.get('project').trim(), note: (fd.get('note')||'').trim(),
      learning: form.learningFlags?.(),
      debit, credit, pending: form.pending.checked,
      group_in: $('#grpInChk')?.checked ? 1 : 0,
      pay_method: fd.get('pay_method') || '',
      print_tpl: fd.get('print_tpl') || '',
      remitter_id: +($('#entRemitterId')?.value || 0),
      beneficiary_id: +($('#entBeneficiaryId')?.value || 0),
      tag_ids: [...tmpTags],
      items: combo ? itms.map(it=>({
        description: (it.description||'').trim(),
        party: (it.party||'').trim(),
        amount: parseFloat(it.amount)||0,
      })) : [],
    };
    try{
      let saved;
      if(e.id){ saved = await jput('/api/entries/'+e.id, body); }
      else{
        saved = await jpost('/api/entries', body);
        if(stagedFiles.length) await uploadFiles(saved.id, stagedFiles);
      }
      closeModal();
      if(receiptEntry)await agReceiptSaved(e.id);
      else await reloadJournal(saved && saved.id ? saved.id : (e.id || null));
      loadReminders();
    }catch(err){ alert(err.message); }
  });
}
function attZoneHTML(e){
  const imgs = (e.attachments||[]).filter(a=>(a.mime||'').startsWith('image/'));
  const others = (e.attachments||[]).filter(a=>!(a.mime||'').startsWith('image/'));
  return `
    ${(e.attachments||[]).map(a=>`
      <div class="att-row">
        ${(a.mime||'').startsWith('image/')?`<img class="att-thumb" src="/api/attachments/${a.id}/file" data-action="att-open" data-id="${a.id}">`:'<span>📄</span>'}
        <span class="name">${esc(a.orig_name)}</span>
        <span class="muted small">${(a.size/1024).toFixed(0)} KB</span>
        <a class="btn sm" href="/api/attachments/${a.id}/file?download=1">下载</a>
        <button type="button" class="btn sm danger" data-action="att-del" data-id="${a.id}">删除</button>
      </div>`).join('')}
    <div id="stagedList"></div>
    <div id="dropzone" class="dropzone">点击选择 或 拖拽文件到此处上传凭证（支持多选）</div>
    <input type="file" id="attInput" multiple style="display:none">`;
}
async function uploadFiles(eid, files){
  const fd = new FormData();
  files.forEach(f=>fd.append('files', f));
  await api(`/api/entries/${eid}/attachments`, {method:'POST', body:fd});
}

/* 保存/删除后重画日记账：保住表格滚动位置，改最后一笔不会弹回第一行；
   传 focusId 时把刚改的那一行拉进视野（block:'nearest' —— 本来就在视野里就不动） */
async function reloadJournal(focusId){
  const wrap = $('#content .tbl-wrap');
  const scTop = wrap ? wrap.scrollTop : 0;
  const winTop = window.scrollY || document.documentElement.scrollTop || 0;
  S.jr.loaded = false;
  await Promise.all([refreshBootstrap(),loadPartyOptions()]);
  if(S.view==='journal'){
    await renderJournal();
    const restore = ()=>{
      const w = $('#content .tbl-wrap');
      if(w && scTop) w.scrollTop = scTop;
      if(winTop) window.scrollTo(0, winTop);
    };
    restore();
    requestAnimationFrame(()=>{               // 行高在下一帧才稳定，补一次
      restore();
      if(!focusId) return;
      const tr = document.querySelector(`#jrTable tr[data-id="${focusId}"]`);
      if(tr) tr.scrollIntoView({block:'nearest'});
    });
  }
}

/* ---------- 资金规划 ---------- */
async function openPlanner(accId){
  if(S.jr.accId!==accId || !S.jr.loaded){
    const d = await api('/api/entries?account_id='+accId);
    S.jr.account = d.account; S.jr.accId = accId;
    let bal=d.account.opening; for(const e of d.entries){ bal+=e.debit-e.credit; e._bal=bal; }
    S.jr.entries = d.entries; S.jr.loaded = true;
  }
  const acc = accById(accId);
  const pend = S.jr.entries.filter(e=>e.pending);
  const book = S.jr.entries.length ? S.jr.entries[S.jr.entries.length-1]._bal : acc.opening;
  const bank = book + pend.reduce((s,e)=>s+e.credit-e.debit,0);

  openModal(modalHead(`资金规划 — ${esc(acc.name)}（${esc(acc.currency)}）`)+`
    <div class="plan-sum" style="margin:0 0 12px">
      <div class="plan-row"><span>银行余额（扣除未兑现支票前）</span><span class="big green">${fmt(bank)}</span></div>
      <div class="plan-row"><span>账面余额（全部流水已记，即全部兑现后的余额）</span><span class="big">${fmt(book)}</span></div>
    </div>
    <div class="hint mb">勾选预计近期将兑现/到账的款项，实时模拟扣除后的余额：</div>
    <div>
    ${pend.map(e=>`
      <label class="plan-item">
        <input type="checkbox" data-change="plan-check" data-id="${e.id}">
        <span style="white-space:nowrap">${esc(e.date)}</span>
        <span style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(e.description)}${e.check_no?` <span class="muted">(${esc(e.check_no)})</span>`:''}</span>
        <b class="num ${e.credit?'red':'green'}">${e.credit?'－':'＋'}${fmt(e.credit||e.debit)}</b>
      </label>`).join('') || '<div class="empty-hint">当前没有未兑现/未到账的款项</div>'}
    </div>
    <div class="plan-sum">
      <div class="plan-row"><span>已勾选 <b id="planN">0</b> 笔，合计影响 <b id="planAmt">0.00</b></span></div>
      <div class="plan-row"><span>模拟兑现后余额（全部勾选后 = 账面余额）</span><span class="big" id="planBal">${fmt(bank)}</span></div>
    </div>
    <div class="modal-actions">
      <button class="btn left sm" data-action="plan-sel" data-v="all">全选</button>
      <button class="btn left sm" data-action="plan-sel" data-v="none">全不选</button>
      <button class="btn primary" data-action="modal-close">完成</button>
    </div>`);

  recalcPlan(bank);
}
function recalcPlan(bank){
  let amt=0, n=0;
  $$('#modalBox [data-change="plan-check"]').forEach(cb=>{
    if(cb.checked){
      const e = S.jr.entries.find(x=>x.id===+cb.dataset.id);
      if(e){ amt += e.credit - e.debit; n++; }
    }
  });
  const impact = -amt; // 勾选=模拟兑现：支出(credit)使余额减少，收入(debit)使余额增加
  $('#planN').textContent = n;
  $('#planAmt').textContent = (impact>=0?'＋':'－')+fmt(Math.abs(impact));
  $('#planAmt').style.color = impact>=0 ? '' : 'var(--red,#c0392b)';
  $('#planBal').textContent = fmt(bank - amt);
}

/* ================================================================
   定期存款
================================================================ */
async function renderDeposits(){
  const c = $('#content');
  if(!S.company){ c.innerHTML='<div class="card empty-hint">请先新建公司</div>'; return; }
  const withCo = isAllCo();
  const list = await api('/api/deposits' + (withCo ? '' : '?company_id=' + S.company));
  const totals = {};
  list.forEach(d=>totals[d.currency]=(totals[d.currency]||0)+d.principal);
  const dueN = list.filter(d=>depStatus(d).level===2).length;
  const soonN = list.filter(d=>depStatus(d).level===1).length;
  c.innerHTML = `
  <div class="toolbar">
    <span class="hint">指定收息账户后，到期自动记收入。利息 = 本金 × 年利率 × 天数 ÷ 365</span>
    <span class="sep"></span>
    ${withCo
      ? `<span class="btn" style="opacity:.45;cursor:not-allowed" title="导出定期表需要指定公司">导出 Excel</span>`
      : `<a class="btn" href="/api/export/excel?type=deposits&company_id=${S.company}">导出 Excel</a>`}
    <button class="btn primary" data-action="dep-add"${withCo?' disabled title="新增定期要归属到某个公司，请先在左上角选择具体公司"':''}>＋ 新增定期</button>
  </div>
  ${(dueN||soonN)?`<div class="alert-bar">
    <span>⏰ ${dueN?`<b class="red">${dueN} 笔已到期</b>`:''}${dueN&&soonN?'　':''}${soonN?`<b class="amber">${soonN} 笔 30 天内到期</b>`:''}</span>
    <span class="hint">到期后可续期，历史可查看各期利息和流水</span>
  </div>`:''}
  <div class="tbl-wrap" style="max-height:calc(100vh - 210px)">
    <table class="tbl dep-table"><thead><tr>
      <th>银行</th><th>定单号</th><th>币别</th><th class="num">本金</th><th>定存期</th>
      <th class="num">年利率</th><th>开始日期</th><th>到期日</th><th class="num">总天数</th>
      <th class="num">到期利息</th><th>状态</th><th>收息账户</th><th>备注</th><th>操作</th>
    </tr></thead><tbody>
    ${(withCo
      ? (S.companies.map(cp=>{
          const items = list.filter(d=>d.company_id===cp.id);
          if(!items.length) return '';
          const folded = depFoldCo.has(cp.id);
          const byCur = {};
          items.forEach(d=>byCur[d.currency]=(byCur[d.currency]||0)+d.principal);
          const mop = items.reduce((s,d)=>s+d.principal*rateOf(d.currency),0);
          const dueN2 = items.filter(d=>depStatus(d).level===2).length;
          const soonN2 = items.filter(d=>depStatus(d).level===1).length;
          return `<tr class="group-row foldable${folded?' folded':''}" data-action="dep-fold-co" data-key="${cp.id}" style="cursor:pointer">
              <td colspan="14"><span class="fold-caret">${folded?'▸':'▾'}</span> 🏢 ${esc(cp.name)}
                <span class="hint">${items.length} 笔　${Object.entries(byCur).map(([k,v])=>`${esc(k)} ${fmt(v)}`).join('　·　')}　折 MOP ${fmtI(mop)}</span>
                ${dueN2?`<b class="red" style="margin-left:8px">${dueN2} 笔已到期</b>`:''}${soonN2?`<b class="amber" style="margin-left:8px">${soonN2} 笔将到期</b>`:''}
                <span class="co-fold-tip">${folded?'展开':'收起'}</span></td></tr>`
            + items.map(d=>depRow(d, cp.id)).join('');
        }).join('') || `<tr><td colspan="14" class="empty-hint">暂无定期记录</td></tr>`)
      : (list.map(d=>depRow(d)).join('') || `<tr><td colspan="14" class="empty-hint">暂无定期记录</td></tr>`))}
    </tbody>
    <tfoot><tr><td colspan="3">合计</td>
      <td class="num" colspan="11">${Object.entries(totals).map(([k,v])=>`${esc(k)} ${fmt(v)}`).join('　·　')||''}</td></tr></tfoot>
    </table>
  </div>`;
}

/* 定期存款一行 */
function depRow(d,coId){
  const st=depStatus(d), recorded=!!d.entry_id;
  const label=d.issue?'待核对':recorded?d.status:d.interest_account_id?'自动收息':'设置收息';
  const hint=d.issue||d.account_name||'未启用自动记账';
  return `<tr class="${st.row}" data-action="${recorded?'dep-history':'dep-edit'}" data-id="${d.id}"${coId?` data-co="${coId}"`:''}>
    <td>${esc(d.bank)}<small>第 ${d.term_no} 期</small></td><td>${esc(d.order_no)}</td><td>${esc(d.currency)}</td>
    <td class="num">${fmt(d.principal)}</td><td>${esc(d.period)}</td>
    <td class="num">${depRate(d.rate)}</td><td>${esc(d.start_date)}</td><td>${esc(d.end_date)}</td>
    <td class="num">${depDays(d)||''}</td><td class="num">${d.interest==null?'—':fmt(d.interest)}</td>
    <td>${st.label}</td>
    <td><button class="dep-state ${d.issue||recorded&&d.status!=='已入账'?'warn':recorded?'posted':''}" data-action="${recorded?'dep-history':'dep-edit'}" data-id="${d.id}">${esc(label)}</button>
    <small title="${esc(hint)}">${esc(hint)}</small></td>
    <td class="dep-note">${esc(d.note)}</td>
    <td class="dep-actions">${d.matured?`<button class="btn sm primary" data-action="dep-renew" data-id="${d.id}">续期</button>`:''}
    <button class="btn sm" data-action="dep-history" data-id="${d.id}">历史${d.term_no>1?' · '+(d.term_no-1):''}</button>
    <button class="btn sm danger" data-action="dep-del" data-id="${d.id}" data-version="${d.version}">删除</button></td></tr>`;
}

function depRate(rate){
  return (rate*100).toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:7})+'%';
}

function depOptions(company,currency,selected){
  return S.accounts.filter(a=>a.company_id===company&&a.currency===currency&&a.kind==='bank')
    .map(a=>`<option value="${a.id}" ${a.id===selected?'selected':''}>${esc(a.name)}${a.account_no?' · 尾号 '+esc(a.account_no.slice(-4)):''} · #${a.id}</option>`).join('');
}

async function depHistory(id){
  const rows=await api('/api/deposits/'+id+'/history');
  const d=rows[0];
  openModal(modalHead('存单历史 · '+esc(compById(d.company_id)?.name))+
    `<div class="dep-summary">存单 #${id}　已续期 ${d.term_no-1} 次　·　仅当前期计入本金合计</div>
    <div class="dep-timeline">${rows.map((x,i)=>`<section>
    <header><b>第 ${x.term_no} 期${i?'':' · 当前'}</b><span>${esc(x.start_date||'未设')} 至 ${esc(x.end_date||'未设')}</span></header>
    <div>${esc(x.bank)}　${esc(x.order_no)}　${esc(x.period)}　年利率 ${depRate(x.rate)}</div>
    <div>本金 <b>${esc(x.currency)} ${fmt(x.principal)}</b>　${x.entry_id?'入账时利息':'预计利息'} <b>${x.interest==null?'—':fmt(x.entry_id?x.posted_cents/100:x.interest)}</b></div>
    <div class="dep-detail"><b>${esc(x.status)}</b> ${esc(x.account_name||'')} ${esc(x.posted_at||'')}
    ${x.entry?`<button class="btn sm" data-action="dep-entry" data-aid="${x.entry.account_id}" data-id="${x.entry.id}" data-day="${esc(x.entry.date)}">查看流水 #${x.entry.id}</button>`:''}</div>
    ${x.issue?`<div class="red">${esc(x.issue)}</div>`:''}
    ${x.note?`<div>${esc(x.note)}</div>`:''}
    ${x.renewed_at?`<div class="hint">续期时间　${esc(x.renewed_at)}</div>`:''}
    </section>`).join('')}</div>
    <div class="modal-actions">${!d.entry_id?`<button class="btn" data-action="dep-edit" data-id="${id}">编辑本期</button>`:''}
    ${d.matured?`<button class="btn primary" data-action="dep-renew" data-id="${id}">续期</button>`:''}
    <button class="btn" data-action="modal-close">关闭</button></div>`);
}
function depInterest(){
  const f = $('#depForm'); if(!f) return 0;
  const days = dayDiff(f.end_date.value, f.start_date.value);
  return days>0 ? (parseFloat(f.principal.value)||0)*(parseFloat(f.rate.value)||0)*days/365 : 0;
}
async function openDepModal(id,renew=false){
  if(!Array.isArray(S.depAlerts.items))throw Error('后台版本过旧，请重启日记账服务并刷新后再操作存单。');
  const old=id?(await api('/api/deposits/'+id+'/history'))[0]:null;
  if(old?.entry_id&&!renew)return depHistory(id);
  if(renew&&!old?.matured)throw Error('该存单尚未到期，请刷新确认');
  const cid=old?.company_id||S.company;
  const v=renew?{...old,start_date:old.end_date,end_date:'',order_no:''}:old||
    {bank:'华人银行',order_no:'',currency:'HKD',principal:'',period:'6M',rate:'',start_date:S.today,end_date:'',note:''};
  const previous=renew&&!old.entry_id;
  const title=renew?'续期 · 第 '+(old.term_no+1)+' 期':old?'编辑定期存款':'新增定期存款';
  openModal(modalHead(title)+`
    <form id="depForm" data-did="${id||''}">
      ${renew?`<div class="dep-summary"><b>第 ${old.term_no} 期</b>　${esc(old.bank)} ${esc(old.order_no)}　${esc(old.end_date)} 到期
        <div>本金 ${esc(old.currency)} ${fmt(old.principal)}　预计利息 ${old.interest==null?'—':fmt(old.interest)}　${old.entry_id?esc(old.status)+' #'+old.entry_id:'尚未自动入账'}</div>
        ${previous?`<div class="field"><label for="depPrev">上期利息处理方式</label>
        <select class="inp" name="previous" id="depPrev" required>
        <option value="">请选择，已手工记账请勿重复入账</option>
        <option value="manual">已另行处理，不再生成流水</option>
        ${depOptions(cid,old.currency,old.interest_account_id)}</select>
        <small>选择银行账户后，保存时按原到期日记一笔利息收入。</small></div>`:''}
        ${old.issue?`<div class="red">${esc(old.issue)}</div>`:''}</div>`:''}
      <div class="form-grid">
        <div class="field"><label>银行</label><input class="inp" name="bank" value="${esc(v.bank)}"></div>
        <div class="field"><label>定单号</label><input class="inp" name="order_no" value="${esc(v.order_no)}" placeholder="${renew?'填写续期后的单号':'选填'}"></div>
        <div class="field"><label>币别</label><input class="inp" required name="currency" value="${esc(v.currency)}"  ${renew||old?.term_no>1?'readonly':''}></div>
        <div class="field"><label>${renew?'新一期本金（默认原本金）':'本金'}</label><input class="inp" required type="number" min="0.01" step="0.01" name="principal" value="${esc(v.principal)}"></div>
        <div class="field"><label>定存期（如 6M / 3M / 12M / 1Y）</label><input class="inp" name="period" value="${esc(v.period)}"></div>
        <div class="field"><label>年利率（小数，如 0.024 = 2.4%）</label><input class="inp" type="number" min="0" max="1" step="any" name="rate" value="${esc(v.rate)}" ${renew?'required':''}></div>
        <div class="field"><label>开始日期</label><input class="inp" type="date" name="start_date" value="${esc(v.start_date)}" ${renew?`min="${esc(old.end_date)}" required`:''}></div>
        <div class="field"><label>到期日（按存期推算，可改）</label><input class="inp" type="date" name="end_date" value="${esc(v.end_date)}" ${renew?'required':''}></div>
        <div class="field full"><label for="depAccount">${renew?'新一期':''}到期自动记账 · 收息账户</label>
          <select class="inp" id="depAccount" name="interest_account_id"></select>
          <small id="depHint"></small></div>
        <div class="field full"><label>备注</label><input class="inp" name="note" value="${esc(v.note)}"></div>
      </div>
      <div class="plan-sum mt">总天数 <b id="depDays">0</b> 天　·　预计到期利息 <b id="depIt" class="big">0.00</b></div>
      <div class="modal-actions">
        <button type="button" class="btn" data-action="modal-close">取消</button>
        <button type="submit" class="btn primary"></button>
      </div>
    </form>`);
  const f=$('#depForm'),select=f.interest_account_id,btn=$('button[type=submit]',f);
  let autoDate=renew||!v.end_date;
  const options=()=>{
    const choices=depOptions(cid,f.currency.value.trim().toUpperCase(),v.interest_account_id);
    select.innerHTML='<option value="">不自动记账</option>'+choices;
  };
  const calc=()=>{
    if(autoDate)f.end_date.value=addMonths(f.start_date.value,parsePeriodMonths(f.period.value));
    const days=dayDiff(f.end_date.value,f.start_date.value);
    $('#depDays').textContent=Math.max(days,0);
    $('#depIt').textContent=fmt(depInterest());
    const immediate=select.value&&f.end_date.value&&f.end_date.value<=S.today;
    const prevPost=previous&&f.previous.value&&f.previous.value!=='manual';
    $('#depHint').textContent=immediate?'已到期，保存时将按到期日补记利息。请先核对是否已手工入账。':
      select.value?'到期日自动记一笔利息收入。系统关闭期间到期的，下次启动补记。':
      select.options.length===1?'没有同公司、同币种的银行账户，请先在账户管理中添加。':'选择同公司、同币种的银行账户即可启用。';
    $('#depHint').classList.toggle('red',!!immediate);
    btn.textContent=(renew?'确认续期':'保存')+(immediate||prevPost?'并入账':'');
  };
  if(previous&&!old.interest_account_id){
    let chosen=false;
    select.addEventListener('change',()=>{chosen=true});
    f.previous.addEventListener('change',()=>{
      if(!chosen)select.value=f.previous.value==='manual'?'':f.previous.value;
    });
  }
  f.currency.addEventListener('input',options);
  f.end_date.addEventListener('input',()=>{autoDate=false});
  f.addEventListener('input',calc);
  f.addEventListener('change',calc);
  options();calc();
  f.addEventListener('submit',async ev=>{
    ev.preventDefault();
    if(btn.disabled)return;
    const body=Object.fromEntries(new FormData(f));
    body.company_id=cid;
    body.version=old?.version;
    body.interest_account_id=+select.value||null;
    if(previous){
      body.previous_handled=body.previous==='manual';
      body.previous_account_id=+body.previous||null;
      delete body.previous;
    }
    const lines=[];
    if(previous&&!body.previous_handled)lines.push(`上期 ${old.end_date}　${f.previous.selectedOptions[0].text}　${old.currency} ${fmt(old.interest)}`);
    if(select.value&&body.end_date<=S.today)lines.push(`${renew?'新一期':'本期'} ${body.end_date}　${select.selectedOptions[0].text}　${body.currency} ${fmt(depInterest())}`);
    if(lines.length&&!confirm('将立即生成利息收入，请确认未重复记账。\n'+lines.join('\n')))return;
    btn.disabled=true;
    try{
      const saved=id&&!renew?await jput('/api/deposits/'+id,body):await jpost(renew?'/api/deposits/'+id+'/renew':'/api/deposits',body);
      closeModal();
      jfFlash((renew?'续期成功，已保存上期历史':'存单已保存')+(lines.length?'，利息已入账':''));
      await refreshAfterWrite();
      if(renew)await depHistory(saved.id);
    }catch(err){btn.disabled=false;alert(err.message)}
  });
}

/* ================================================================
   标签管理
================================================================ */
async function renderTags(){
  const c = $('#content');
  const list = await api('/api/tags');
  S.tags = list.map(t=>({id:t.id,name:t.name,color:t.color}));
  c.innerHTML = `
  <div class="toolbar">
    <span class="hint">标签用颜色+文字标注特殊状态（如：未收收据、未签字），可给多笔流水打标，看板会统计提醒</span>
    <span class="sep"></span>
  </div>
  <div class="card mb">
    <div class="row">
      <input class="inp" id="newTagName" placeholder="标签名称，如：未收收据" style="width:220px">
      <input type="color" id="newTagColor" value="#f59e0b">
      <button class="btn primary" data-action="tag-add">＋ 新建标签</button>
    </div>
  </div>
  <div class="tag-list">
    ${list.map(t=>`
      <div class="tag-card" data-tid="${t.id}">
        <span class="tag-dot" style="background:${t.color}"></span>
        <input class="inp tag-name" value="${esc(t.name)}" data-role="name">
        <input type="color" value="${t.color}" data-role="color">
        <span class="muted small tag-usage">已标记 ${t.usage_count} 笔</span>
        <span class="tag-spacer"></span>
        <button class="btn sm" data-action="tag-view" data-id="${t.id}">查看流水</button>
        <button class="btn sm" data-action="tag-save" data-id="${t.id}">保存</button>
        <button class="btn sm danger" data-action="tag-del" data-id="${t.id}">删除</button>
      </div>`).join('') || '<div class="card empty-hint">还没有标签，先在上面新建一个</div>'}
  </div>`;
}

/* ================================================================
   档案库（对方单位 / 汇款人 / 收款人）
   这三个都是「填过一次、以后一直用」的资料：集中在这儿维护，
   记账和打票时下拉直接挑，改一处全局生效
================================================================ */
let filesTab = 'party';
let filesQ = '';
const FILES_TABS = [['party', '📇 对方单位'], ['remitter', '💸 汇款人'],
                    ['beneficiary', '💰 收款人']];

async function renderFiles(){
  const c = $('#content');
  c.innerHTML = `
  <div class="toolbar">
    <span class="hint">这里改就是全局改：记账的「对方单位」、打票的「汇款人 / 收款人」都从这份档案里取</span>
    <span class="sep"></span>
    <button class="btn sm" data-action="nav" data-view="tags">🏷️ 标签管理</button>
    <button class="btn sm" data-action="nav" data-view="orgs">🏢 公司与账户</button>
  </div>
  <div class="row mb" style="gap:8px;flex-wrap:wrap">
    ${FILES_TABS.map(([k, label]) =>
      `<button class="btn ${filesTab===k?'primary':''}" data-action="files-tab" data-tab="${k}">${label}</button>`
    ).join('')}
    <span class="sep"></span>
    <input id="filesQ" class="inp" style="width:240px" placeholder="搜索名称 / 账号 / 银行…" value="${esc(filesQ)}">
  </div>
  <div id="filesBody"><div class="card empty-hint">读取中…</div></div>`;
  await filesPaint();
}
async function filesPaint(){
  const box = $('#filesBody');
  if(!box) return;
  box.innerHTML = filesTab === 'party'
    ? await filesPartyHTML() : await filesPayeeHTML(filesTab);
}
function filesCoName(id){
  if(!+id) return '<span class="muted">集团通用</span>';
  return esc(compById(+id)?.name || ('公司 #' + id));
}

/* ---------- 对方单位 ---------- */
async function filesPartyHTML(){
  let list = [];
  try{
    list = await api('/api/parties' + (filesQ ? '?q=' + encodeURIComponent(filesQ) : ''));
  }catch(e){ return `<div class="card empty-hint">读取失败：${esc(e.message)}</div>`; }
  return `
  <div class="card mb">
    <div class="row">
      <input class="inp" id="newPartyName" placeholder="对方单位名称，如：XX贸易有限公司" style="width:300px">
      <input class="inp" id="newPartyNote" placeholder="备注（可空）" style="width:260px">
      <button class="btn primary" data-action="party-add">＋ 新增</button>
      <span class="hint">记账时新填的名字会自动收进来，这里只是补录 / 纠错</span>
    </div>
  </div>
  <div class="card">
    <table class="tbl"><thead><tr>
      <th>对方单位</th><th>备注</th><th class="num">已用于</th><th></th>
    </tr></thead><tbody>
    ${list.map(p=>`<tr data-pid="${p.id}">
      <td><input class="inp" data-role="pname" value="${esc(p.name)}" style="width:100%"></td>
      <td><input class="inp" data-role="pnote" value="${esc(p.note||'')}" placeholder="—" style="width:100%"></td>
      <td class="num">${p.usage_count||0} 笔</td>
      <td style="white-space:nowrap">
        <button class="btn sm" data-action="party-save" data-id="${p.id}">保存</button>
        <button class="btn sm danger" data-action="party-del" data-id="${p.id}">删除</button>
      </td></tr>`).join('') ||
      '<tr><td colspan="4" class="empty-hint">还没有对方单位档案</td></tr>'}
    </tbody></table>
  </div>`;
}

/* ---------- 汇款人 / 收款人 ---------- */
async function filesPayeeHTML(kind){
  const label = kind === 'remitter' ? '汇款人' : '收款人';
  let items = [];
  try{
    items = (await api('/api/payees?kind=' + kind
      + (filesQ ? '&q=' + encodeURIComponent(filesQ) : ''))).items || [];
  }catch(e){ return `<div class="card empty-hint">读取失败：${esc(e.message)}</div>`; }
  return `
  <div class="card mb">
    <div class="row">
      <span class="hint">${kind === 'remitter'
        ? '汇款人一般按公司记：同一家公司常从同一个账户打款'
        : '收款人默认「集团通用」，各家公司共用一份；个别公司专属的也可选具体公司'}</span>
      <span class="sep"></span>
      <button class="btn primary" data-action="payee-add" data-kind="${kind}">＋ 新增${label}</button>
    </div>
  </div>
  <div class="card">
    <table class="tbl"><thead><tr>
      <th>${label}名称</th><th>归属</th><th>银行</th><th>账号</th>
      <th class="num">已用于</th><th></th>
    </tr></thead><tbody>
    ${items.map(p=>`<tr>
      <td>${esc(p.name)}${p.note ? `<div class="small muted">${esc(p.note)}</div>` : ''}</td>
      <td>${filesCoName(p.company_id)}</td>
      <td>${esc(p.bank) || '<span class="muted">—</span>'}</td>
      <td class="mono-no">${esc(p.account) || '<span class="muted">—</span>'}</td>
      <td class="num">${p.usage_count||0} 笔</td>
      <td style="white-space:nowrap">
        <button class="btn sm" data-action="payee-edit" data-kind="${kind}" data-id="${p.id}">编辑</button>
        <button class="btn sm danger" data-action="payee-del" data-id="${p.id}">删除</button>
      </td></tr>`).join('') ||
      `<tr><td colspan="6" class="empty-hint">还没有${label}档案</td></tr>`}
    </tbody></table>
  </div>`;
}

/* 汇款人 / 收款人编辑弹窗：票面上那一整组栏位都在这里维护 */
async function openPayeeModal(kind, pid){
  const blank = {kind, company_id:0, name:'', address1:'', address2:'', account:'', tel:'',
    bank:'', bank_address1:'', bank_address2:'', swift:'', city:'', country:'',
    bank_country:'', note:''};
  let p = blank;
  if(pid){
    try{
      const r = await api('/api/payees?kind=' + kind);
      p = (r.items || []).find(x => x.id === pid) || blank;
    }catch(e){ alert(e.message); return; }
  }
  const label = kind === 'remitter' ? '汇款人' : '收款人';
  openModal(modalHead((pid ? '编辑' : '新增') + label + '档案') + `
    <form id="payeeForm">
      <div class="form-grid">
        <div class="field"><label>名称 *</label>
          <input class="inp" name="name" value="${esc(p.name)}" required></div>
        <div class="field"><label>归属</label>
          <select class="inp" name="company_id">
            <option value="0" ${!p.company_id?'selected':''}>集团通用</option>
            ${S.companies.map(cp=>`<option value="${cp.id}" ${cp.id===p.company_id?'selected':''}>${esc(cp.name)}</option>`).join('')}
          </select></div>
        <div class="field"><label>银行名称</label>
          <input class="inp" name="bank" value="${esc(p.bank||'')}"></div>
        <div class="field"><label>银行账号</label>
          <input class="inp" name="account" value="${esc(p.account||'')}"></div>
        <div class="field"><label>SWIFT</label>
          <input class="inp" name="swift" value="${esc(p.swift||'')}"></div>
        <div class="field"><label>电话</label>
          <input class="inp" name="tel" value="${esc(p.tel||'')}"></div>
        <div class="field full"><label>地址 ①</label>
          <input class="inp" name="address1" value="${esc(p.address1||'')}"></div>
        <div class="field full"><label>地址 ②</label>
          <input class="inp" name="address2" value="${esc(p.address2||'')}"></div>
        <div class="field full"><label>银行地址 ①</label>
          <input class="inp" name="bank_address1" value="${esc(p.bank_address1||'')}"></div>
        <div class="field full"><label>银行地址 ②</label>
          <input class="inp" name="bank_address2" value="${esc(p.bank_address2||'')}"></div>
        <div class="field"><label>城市</label>
          <input class="inp" name="city" value="${esc(p.city||'')}"></div>
        <div class="field"><label>国家 / 地区</label>
          <input class="inp" name="country" value="${esc(p.country||'')}"></div>
        <div class="field"><label>银行所属国家</label>
          <input class="inp" name="bank_country" value="${esc(p.bank_country||'')}"></div>
        <div class="field full"><label>备注</label>
          <input class="inp" name="note" value="${esc(p.note||'')}"></div>
      </div>
      <div class="modal-actions">
        <button type="button" class="btn" data-action="modal-close">取消</button>
        <button type="submit" class="btn primary">保存</button>
      </div>
    </form>`);
  $('#payeeForm').addEventListener('submit', async ev=>{
    ev.preventDefault();
    const body = Object.fromEntries(new FormData(ev.target).entries());
    body.kind = p.kind || kind;
    body.company_id = +body.company_id || 0;
    try{
      if(pid) await jput('/api/payees/' + pid, body);
      else await jpost('/api/payees', body);
      closeModal(); await filesPaint();
    }catch(err){ alert(err.message); }
  });
}

/* ================================================================
   公司与账户
================================================================ */
async function renderOrgs(){
  const c = $('#content');
  // 最新余额（独立接口，进页面就取一次，公司/账户再多也只查一次）
  let bal = {};
  try{ bal = (await api('/api/account_balances')).balances || {}; }catch(e){ bal = {}; }
  c.innerHTML = `
  <div class="toolbar">
    <span class="hint">每个公司可建多个不同币种的账户；删除公司会连带删除其账户、流水与凭证附件，请谨慎操作</span>
    <span class="sep"></span>
    <button class="btn primary" data-action="comp-add">＋ 新建公司</button>
  </div>
  ${S.companies.map(cp=>{
    const accs = S.accounts.filter(a=>a.company_id===cp.id);
    return `<div class="card mb">
      <div class="org-head">
        <span class="org-name">🏢 ${esc(cp.name)}</span>
        <span class="row">
          <button class="btn sm" data-action="comp-rename" data-id="${cp.id}">重命名</button>
          <button class="btn sm danger" data-action="comp-del" data-id="${cp.id}">删除公司</button>
          <button class="btn sm primary" data-action="acc-add" data-id="${cp.id}">＋ 添加账户</button>
        </span>
      </div>
      <table class="tbl"><thead><tr>
        <th>类型</th><th>账户名称</th><th>币别</th><th>银行</th><th>账号</th>
        <th class="num">当前余额（实际）</th>
        <th class="num">流水数</th><th></th></tr></thead><tbody>
        ${accs.map(a=>{
          const b = bal[a.id] || {};
          const n = b.entry_count ?? (S.jr.accId===a.id && S.jr.loaded ? S.jr.entries.length : 0);
          const isCash = a.kind==='cash';
          const actual = b.actual;
          return `<tr data-action="goto-journal" data-id="${a.id}">
            <td style="white-space:nowrap">${isCash?'💵 现金':'🏦 银行'}</td>
            <td>${esc(a.name)}</td>
            <td>${esc(a.currency)}</td><td>${esc(a.bank)}</td><td class="mono-no">${esc(a.account_no)||'<span class="muted">—</span>'}</td>
            <td class="num" style="font-weight:700${typeof actual==='number'&&actual<0?';color:#dc2626':''}">${typeof actual==='number'?fmt(actual):'—'}</td>
            <td class="num">${n}</td>
            <td><button class="btn sm" data-action="acc-edit" data-id="${a.id}">编辑</button>
                <button class="btn sm danger" data-action="acc-del" data-id="${a.id}">删除</button></td></tr>`;
        }).join('') || '<tr><td colspan="8" class="empty-hint">暂无账户</td></tr>'}
      </tbody></table>
    </div>`;
  }).join('') || '<div class="card empty-hint">还没有公司，点右上角"新建公司"</div>'}`;
}
function promptName(title, def=''){
  return new Promise(res=>{
    openModal(modalHead(title)+`
      <input class="inp" id="pnInp" style="width:100%" value="${esc(def)}">
      <div class="modal-actions"><button class="btn" data-action="modal-close">取消</button>
      <button class="btn primary" id="pnOk">确定</button></div>`);
    const inp=$('#pnInp'); inp.focus(); inp.select();
    $('#pnOk').onclick=()=>{ const v=inp.value.trim(); if(v){closeModal();res(v);} };
    inp.addEventListener('keydown',e=>{ if(e.key==='Enter') $('#pnOk').click(); });
  });
}
async function openAccModal(companyId, accId){
  const a = accId ? accById(accId) :
    {company_id:companyId, name:'', currency:'MOP', bank:'', account_no:'',
     opening:'', kind:'bank', opening_date:''};
  openModal(modalHead(accId?'编辑账户':'添加账户')+`
    <form id="accForm">
      <div class="form-grid">
        <div class="field full"><label>账户名称 *</label><input class="inp" name="name" value="${esc(a.name)}" placeholder="如：澳门华人银行葡币支票户" required></div>
        <div class="field"><label>账户类型</label>
          <select class="inp" name="kind" id="accKind">
            <option value="bank" ${a.kind!=='cash'?'selected':''}>🏦 银行账户</option>
            <option value="cash" ${a.kind==='cash'?'selected':''}>💵 库存现金</option>
          </select></div>
        <div class="field"><label>币别 *</label><input class="inp" name="currency" value="${esc(a.currency)}" placeholder="MOP / HKD / CNY / USD…"></div>
        <div class="field"><label>期初余额</label><input class="inp" type="number" step="0.01" name="opening" value="${a.opening===''||a.opening==null?'':r2(a.opening)}"></div>
        <div class="field"><label>期初日期</label><input class="inp" type="date" name="opening_date" value="${esc(a.opening_date||'')}"></div>
        <div class="field"><label>银行</label><input class="inp" name="bank" value="${esc(a.bank)}" placeholder="澳门华人银行 / 现金库"></div>
        <div class="field"><label>账号</label><input class="inp" name="account_no" value="${esc(a.account_no)}"></div>
      </div>
      <div class="modal-actions">
        <button type="button" class="btn" data-action="modal-close">取消</button>
        <button type="submit" class="btn primary">保存</button>
      </div>
    </form>`);
  $('#accForm').addEventListener('submit', async ev=>{
    ev.preventDefault();
    const body = Object.fromEntries(new FormData(ev.target).entries());
    try{
      if(accId) await jput('/api/accounts/'+accId, body);
      else await jpost('/api/accounts', {...body, company_id:companyId});
      closeModal(); await refreshBootstrap(); renderOrgs();
    }catch(err){ alert(err.message); }
  });
}

/* ================================================================
   设置
================================================================ */
function renderSettings(){
  const c = $('#content');
  c.innerHTML = `
  <div class="card mb"><div id="agentCfgMount"><span class="muted small">正在读取模型配置…</span></div></div>

  <div class="card mb"><div id="habitMount"><span class="muted small">正在读取 Agent 记忆…</span></div></div>

  <div class="card mb">
    <b>汇率设置（折澳门币 MOP）</b>
    <div class="hint" style="margin:4px 0 12px">看板与导出按此汇率折算 MOP；留空的币种不计入 MOP 汇总</div>
    <div class="row" id="rateRows">
      ${Object.entries(S.rates).map(([cur,rate])=>`
        <span class="row" style="gap:6px">
          <input class="inp" style="width:80px" value="${esc(cur)}" data-role="rcur" readonly>
          <input class="inp" style="width:100px" type="number" step="0.0001" value="${rate}" data-role="rval">
          <span class="muted small">: 1 MOP</span>
        </span>`).join('')}
      <span class="row" style="gap:6px">
        <input class="inp" id="newCur" placeholder="新币种" style="width:80px">
        <input class="inp" id="newRate" type="number" step="0.0001" placeholder="汇率" style="width:100px">
        <button class="btn sm" data-action="rate-add">添加</button>
      </span>
    </div>
    <div class="mt"><button class="btn primary" data-action="rate-save">保存汇率</button></div>
  </div>

  <div class="card mb">
    <b>数据管理</b>
    <div class="row mt">
      <button class="btn primary" data-action="master-export">📤 导出（Excel / 网页版）</button>
      <button class="btn" data-action="bip-export" title="导出 BIP 资金付款/收款单导入模板（zip）">🏦 BIP 导出</button>
      <a class="btn" href="/api/backup">📦 备份（下载 zip）</a>
      ${Desk.btn('每日备份与校验','r.backups')}
      <button class="btn" data-action="restore-pick">♻️ 恢复备份</button>
      <input type="file" id="restoreFile" accept=".zip" style="display:none">
    </div>
    <div class="hint mt">
      · 全量导出：<b>只选一家公司时</b>＝一个 Excel（公司名_日期_日记账.xlsx）：「目录」是各账户余额（点账户名跳到该账户所在列），「日记账」把勾选的账户横向并排一页；<b>选多家公司时也合并成同一个 Excel</b>：首页是集团总目录（每家公司一行，点「打开 →」跳到对应公司），随后每家公司各一页「目录·公司名」和「公司名」账页，最后是《定期存款》汇总页；<b>想导出哪几个账户就勾哪些</b>；<b>日期可整体选年月/季度</b><br>
      · <b>导出网页版</b>＝一个 .html 文件（约几百 KB），版式与系统「日记账」一致（简化版：切公司/账户、月份、搜索、合并明细可展开），双击就能看，不用装 Excel、不用连系统；打开后能改日期、勾账户、直接打印或存 PDF，适合发给同事 / 存档
    </div>
    <div class="hint mt" style="line-height:1.9">
      · 数据全部保存在本机系统文件夹内：data/journal.db（数据库）与 data/uploads/（凭证附件）<br>
      · 换电脑：拷贝整个系统文件夹，或"备份→恢复"<br>
      · 建议每周用"备份"下载一份 zip 存到网盘或U盘
    </div>
  </div>

  <div class="card">
    <b>使用说明</b>
    <div class="hint mt" style="line-height:2">
      · <b>记账</b>：日记账页选账户 → 新增流水，按日期自动排序；填了"单据号+支出"会自动勾选"未兑现"<br>
      · <b>资金规划</b>：勾选未兑现支票模拟扣除，直观看到"扣除前银行余额 / 扣几笔后 / 全扣完（=账面余额）"<br>
      · <b>标签</b>：颜色+文字标注特殊状态（未收收据、未签字…），日记账可按标签筛选，看板自动提醒<br>
      · <b>凭证</b>：每笔流水可上传多份电子存档（收据/回单/影像），编辑流水时拖拽上传，随时下载查看
    </div>
  </div>`;
  mountAgentCfg();
  mountHabits();
}

/* ---------- 全量导出（单公司：目录 + 公司账页；多公司：合并成同一个 Excel，总目录 + 各公司目录/账页 + 定期汇总） ---------- */
/* 期间选项：整年 / 四个季度 / 12 个月，选一下就定死整段，不用填起止 */
const MX_PERIODS = [
  ['Y', '全年（1–12 月）'],
  ['Q1', '第 1 季度（1–3 月）'], ['Q2', '第 2 季度（4–6 月）'],
  ['Q3', '第 3 季度（7–9 月）'], ['Q4', '第 4 季度（10–12 月）'],
  ...Array.from({length:12}, (_,i)=>[`M${String(i+1).padStart(2,'0')}`, `${i+1} 月`]),
];
const pad2 = n => String(n).padStart(2,'0');
function mxYearList(){
  const cy = +(S.today||'').slice(0,4) || new Date().getFullYear();
  const lo = Math.min(+(S.range?.min||'').slice(0,4) || cy, cy - 2);
  const hi = Math.max(cy, +(S.range?.max||'').slice(0,4) || cy);
  const out = [];
  for(let y=hi; y>=lo; y--) out.push(y);
  return out;
}
function mxRangeOf(year, period){
  if(String(year)==='ALL') return ['', ''];
  const yy = +year, lastDay = (y,m)=>new Date(y,m,0).getDate();
  if(period==='Y') return [`${yy}-01-01`, `${yy}-12-31`];
  if(period[0]==='Q'){
    const q = +period[1], sm = (q-1)*3+1, em = sm+2;
    return [`${yy}-${pad2(sm)}-01`, `${yy}-${pad2(em)}-${pad2(lastDay(yy,em))}`];
  }
  const mm = +period.slice(1);
  return [`${yy}-${pad2(mm)}-01`, `${yy}-${pad2(mm)}-${pad2(lastDay(yy,mm))}`];
}
function openMasterModal(){
  const today = S.today || '';
  const cy = today.slice(0,4) || String(new Date().getFullYear());
  const cm = today.slice(5,7) || '01';
  const years = mxYearList();
  const sel = (S.mxComps && S.mxComps.length) ? S.mxComps : S.companies.map(c=>c.id);
  const isCustom = !!S.mxCustom;
  let year = S.mxYear ?? cy;
  if(year!=='ALL' && !years.includes(+year)) year = String(years[0] ?? cy);
  const period = S.mxPeriod ?? `M${cm}`;
  const [rf, rt] = isCustom ? [S.mxFrom||'', S.mxTo||'']
                            : mxRangeOf(year, period);
  openModal(modalHead('📤 全量导出')+`
    <div class="hint mb" style="line-height:1.8">
      <b>只选一家公司</b>：一个 Excel ＝ 公司名_开始日期至结束日期_日记账.xlsx；首页「目录」+「日记账」页（勾选的账户横向并排，单独设了期间的账户才另起一页）+ 定期存款。<br>
      选中<b>多家公司</b>时同样只下载<b>一个 Excel</b>：首页「目录」是集团总目录（每家公司一行，点「打开 →」跳到该公司），随后每家公司各一页<b>「目录·公司名」</b>和<b>「公司名」</b>账页，最后是<b>《定期存款》汇总页</b>（一个 sheet 按公司列明细）。<br>
      目录会自动跟着勾选调整（只列已导出的账户）。<br>
      <b>导出网页版</b>：单个 .html 文件，版式与系统「日记账」一致（简化版：切公司/账户、月份、搜索、小明细可展开），打开后可改日期、勾账户、打印存 PDF，不需要 Excel。
    </div>
    <div class="form-grid">
      <div class="field full"><label>导出期间（整体选）</label>
        <div class="row" style="gap:8px;flex-wrap:wrap;align-items:center">
          <select class="inp" id="mxYear" style="width:110px" ${isCustom?'disabled':''}>
            <option value="ALL" ${year==='ALL'?'selected':''}>全部历史</option>
            ${years.map(y=>`<option value="${y}" ${String(y)===String(year)?'selected':''}>${y} 年</option>`).join('')}
          </select>
          <select class="inp" id="mxPeriod" style="width:190px" ${isCustom?'disabled':''}>
            ${MX_PERIODS.map(([v,t])=>`<option value="${v}" ${v===period?'selected':''}>${t}</option>`).join('')}
          </select>
          <span class="badge" id="mxSpan"></span>
          <button class="btn sm" data-action="mx-custom" id="mxCustomBtn" style="${isCustom?'display:none':''}">✏️ 自定义起止日期</button>
        </div>
        <div id="mxCustomBox" style="${isCustom?'':'display:none'};margin-top:8px">
          <div class="row" style="gap:8px;align-items:center;flex-wrap:wrap">
            <input class="inp" type="date" id="mxFrom" value="${esc(rf)}" style="width:140px">
            <span class="muted">~</span>
            <input class="inp" type="date" id="mxTo" value="${esc(rt)}" style="width:140px">
            <button class="btn sm" data-action="mx-period-reset">↩ 回到期间选择</button>
            <span class="hint">留空表示不限</span>
          </div>
        </div>
        <div class="hint" style="margin-top:6px" id="mxQuickBox">
          <span style="margin-right:6px">快捷：</span>
          <a href="#" data-action="mx-quick" data-y="${cy}" data-p="M${cm}">本月</a>
          <a href="#" data-action="mx-quick" data-y="${cy}" data-p="Q${Math.floor((+cm-1)/3)+1}">本季</a>
          <a href="#" data-action="mx-quick" data-y="${cy}" data-p="Y">本年</a>
          <a href="#" data-action="mx-quick" data-y="ALL" data-p="Y">全部历史</a>
        </div>
      </div>
      <div class="field full"><label>选择要导出的工作表（勾选哪页就出哪页；每页还可单独设日期）</label>
        <div class="mx-comps">
          ${S.companies.map(cp=>{
            const accs = S.accounts.filter(a=>a.company_id===cp.id);
            return `<div class="mx-cmp-block">
              <label class="mx-cmp">
                <input type="checkbox" class="mx-cb" value="${cp.id}" ${sel.includes(cp.id)?'checked':''}>
                <span style="flex:1;min-width:0">${esc(cp.name)}</span>
                <span class="muted small mx-cmp-n">${accs.length} 个账户</span>
              </label>
              ${(accs.length || depN(cp.id))?`<div class="mx-accs">${accs.map(a=>mxAccRow(a)).join('')}${depN(cp.id)?mxDepRow(cp, depN(cp.id)):''}</div>`:''}
            </div>`;
          }).join('') || '<div class="hint">还没有公司</div>'}
        </div>
        <div class="row" style="gap:6px;margin-top:8px">
          <button class="btn sm" data-action="mx-all">全选</button>
          <button class="btn sm" data-action="mx-none">全不选</button>
          <span class="hint" id="mxCount"></span>
        </div>      </div>
    </div>
    <div class="modal-actions">
      <button class="btn" data-action="modal-close">取消</button>
      <button class="btn" data-action="mx-go-html" title="单文件 HTML，双击即可看流水，可切公司/改日期/勾账户/打印">🌐 导出网页版</button>
      <button class="btn primary" data-action="mx-go">📥 导出 Excel</button>
    </div>`);
  $$('.mx-cb').forEach(cb=>cb.addEventListener('change', ()=>mxToggleCompany(+cb.value, cb.checked)));
  $$('.mx-scb').forEach(cb=>cb.addEventListener('change', ()=>{
    if(cb.dataset.sheet) mxToggleSheet('acc', +cb.dataset.sheet, cb.checked);
    else mxToggleSheet('dep', +cb.dataset.dep, cb.checked);
  }));
  $$('[data-acc-mode]').forEach(selSel=>selSel.addEventListener('change', ()=>{
    const id = +selSel.dataset.accMode;
    if(selSel.value==='custom'){
      S.mxAcc = S.mxAcc || {};
      S.mxAcc[id] = [$('#mxFrom').value, $('#mxTo').value];
    }else{
      if(S.mxAcc) delete S.mxAcc[id];
    }
    mxRenderAcc(id);
  }));
  $$('[data-acc-from],[data-acc-to]').forEach(inp=>inp.addEventListener('change', ()=>{
    const id = +(inp.dataset.accFrom || inp.dataset.accTo);
    S.mxAcc = S.mxAcc || {};
    S.mxAcc[id] = [ $(`[data-acc-from="${id}"]`).value,
                    $(`[data-acc-to="${id}"]`).value ];
    mxRenderAcc(id);
  }));
  mxRefreshAccLabels();
  mxPaint();
  $('#mxYear').addEventListener('change', mxSyncFromSelect);
  $('#mxPeriod').addEventListener('change', mxSyncFromSelect);
  $('#mxFrom').addEventListener('change', mxSpanLabel);
  $('#mxTo').addEventListener('change', mxSpanLabel);
  if(!isCustom) mxSyncFromSelect(); else mxSpanLabel();
}
/* 账户行：默认「跟随整体」，可单独改成自己的起止日期 */
function mxFmt(f, t){
  if(!f && !t) return '全部历史';
  if(!f) return `～${t}`;
  if(!t) return `${f}～`;
  return f.slice(0,4)===t.slice(0,4) ? `${f.slice(5)}～${t.slice(5)}` : `${f}～${t}`;
}
function mxAccRow(a){
  const ov = S.mxAcc?.[a.id];
  const off = (S.mxOff || []).includes(a.id);
  return `<div class="mx-acc ${off?'off':''}" data-acc="${a.id}">
    <label class="mx-sheet">
      <input type="checkbox" class="mx-scb" data-sheet="${a.id}" ${off?'':'checked'}>
      <span class="mx-acc-name" title="${esc(a.name)}">${a.kind==='cash'?'💵 ':''}${esc(a.name)}</span>
    </label>
    <span class="muted small">${esc(a.currency)}</span>
    <select class="inp mini" data-acc-mode="${a.id}">
      <option value="inherit" ${ov?'':'selected'}>跟随整体</option>
      <option value="custom" ${ov?'selected':''}>自定义</option>
    </select>
    <span class="acc-range ${ov?'amber':'muted'}"></span>
    <span class="acc-dates" style="${ov?'':'display:none'}">
      <input class="inp mini" type="date" data-acc-from="${a.id}" value="${ov?esc(ov[0]||''):''}">
      <span class="muted">~</span>
      <input class="inp mini" type="date" data-acc-to="${a.id}" value="${ov?esc(ov[1]||''):''}">
    </span>
  </div>`;
}
/* 定期存款页（每家公司一张）：有存单才显示这一行 */
function mxDepRow(cp, n){
  const off = (S.mxDepOff || []).includes(cp.id);
  const multi = (S.companies || []).length > 1;
  return `<div class="mx-acc mx-dep ${off?'off':''}" data-dep="${cp.id}">
    <label class="mx-sheet">
      <input type="checkbox" class="mx-scb" data-dep="${cp.id}" ${off?'':'checked'}>
      <span class="mx-acc-name" title="${multi?'多公司导出时并入《定期存款汇总》一个 sheet':'定期存款明细页'}">💰 定期存款${multi?'（并入汇总）':'（明细页）'}</span>
    </label>
    <span class="muted small">${n} 张存单</span>
    <span class="acc-range muted">不受日期范围筛选</span>
  </div>`;
}
function mxRenderAcc(id){
  const row = $(`.mx-acc[data-acc="${id}"]`);
  if(!row) return;
  const ov = S.mxAcc?.[id];
  const dates = row.querySelector('.acc-dates');
  const label = row.querySelector('.acc-range');
  if(ov){
    dates.style.display = '';
    dates.querySelector('[data-acc-from]').value = ov[0] || '';
    dates.querySelector('[data-acc-to]').value = ov[1] || '';
    label.textContent = mxFmt(ov[0], ov[1]);
    label.className = 'acc-range amber';
  }else{
    dates.style.display = 'none';
    label.textContent = '跟随整体 ' + mxFmt($('#mxFrom').value, $('#mxTo').value);
    label.className = 'acc-range muted';
  }
}
function mxRefreshAccLabels(){
  $$('[data-acc-mode]').forEach(s=>mxRenderAcc(+s.dataset.accMode));
}
function mxSyncFromSelect(){
  const cust = $('#mxCustomBox').style.display !== 'none';
  const allYear = $('#mxYear').value === 'ALL';
  $('#mxPeriod').disabled = cust || allYear;
  const [f, t] = mxRangeOf($('#mxYear').value, $('#mxPeriod').value);
  $('#mxFrom').value = f;
  $('#mxTo').value = t;
  mxSpanLabel();
  mxRefreshAccLabels();
}
function mxSpanLabel(){
  const el = $('#mxSpan');
  if(!el) return;
  const f = $('#mxFrom')?.value || '', t = $('#mxTo')?.value || '';
  if(!f && !t){ el.textContent = '全部历史（不限日期）'; return; }
  const n = dayDiff(t, f) + 1;
  el.textContent = `${f} ~ ${t}${n>0?`　共 ${n} 天`:''}`;
}
function mxSetCustom(on){
  S.mxCustom = on;
  $('#mxCustomBox').style.display = on ? '' : 'none';
  $('#mxYear').disabled = on;
  $('#mxPeriod').disabled = on;
  const b = $('#mxCustomBtn');
  if(b) b.style.display = on ? 'none' : '';
  if(!on){
    S.mxYear = $('#mxYear').value;
    S.mxPeriod = $('#mxPeriod').value;
    mxSyncFromSelect();
  } else {
    S.mxFrom = $('#mxFrom').value;
    S.mxTo = $('#mxTo').value;
    mxSpanLabel();
    $('#mxFrom').focus();
  }
}
function mxQuick(y, p){
  if($('#mxCustomBox').style.display !== 'none') mxSetCustom(false);
  $('#mxYear').value = y;
  $('#mxPeriod').value = p;
  S.mxYear = y; S.mxPeriod = p;
  mxSyncFromSelect();
}
/* 该公司有几张存单（0＝不显示「定期存款」页勾选行） */
function depN(cid){
  return +((S.depCounts || {})[cid] || 0);
}
/* 勾选状态只在 DOM 上，S.mxOff / S.mxDepOff 记「被取消」的项，默认全选 */
function mxPaint(){
  S.mxOff = S.mxOff || [];
  S.mxDepOff = S.mxDepOff || [];
  let nAcc = 0, nDep = 0, nComp = 0;
  S.companies.forEach(cp=>{
    const accs = S.accounts.filter(a=>a.company_id===cp.id);
    let any = false;
    accs.forEach(a=>{
      const off = S.mxOff.includes(a.id);
      const cb = $(`.mx-scb[data-sheet="${a.id}"]`);
      if(cb) cb.checked = !off;
      const row = $(`.mx-acc[data-acc="${a.id}"]`);
      if(row) row.classList.toggle('off', off);
      if(!off){ any = true; nAcc++; }
    });
    if(depN(cp.id)){
      const off = S.mxDepOff.includes(cp.id);
      const cb = $(`.mx-scb[data-dep="${cp.id}"]`);
      if(cb) cb.checked = !off;
      const row = $(`.mx-acc[data-dep="${cp.id}"]`);
      if(row) row.classList.toggle('off', off);
      if(!off){ any = true; nDep++; }
    }
    const ccb = $(`.mx-cb[value="${cp.id}"]`);
    if(ccb) ccb.checked = any;
    const blk = ccb ? ccb.closest('.mx-cmp-block') : null;
    const nOn = accs.filter(a=>!S.mxOff.includes(a.id)).length;
    const hint = blk?.querySelector('.mx-cmp-n');
    if(hint) hint.textContent = nOn === accs.length
      ? `${accs.length} 个账户` : `${nOn} / ${accs.length} 个账户`;
    if(any) nComp++;
  });
  const el = $('#mxCount');
  if(el){
    el.textContent = nComp
      ? `已选 ${nComp} 家公司 · ${nAcc} 个账户`
        + (nDep ? (nComp > 1 ? ` · 定期汇总（${nDep} 家）` : ' · 定期存款页') : '')
        + '（直接下载 xlsx）'
      : '请至少勾选一个工作表';
  }
}
/* 勾/取消一家公司＝勾/取消它的全部工作表 */
function mxToggleCompany(cid, on){
  S.mxOff = S.mxOff || [];
  S.mxDepOff = S.mxDepOff || [];
  const ids = S.accounts.filter(a=>a.company_id===cid).map(a=>a.id);
  if(on){
    S.mxOff = S.mxOff.filter(x=>!ids.includes(x));
    S.mxDepOff = S.mxDepOff.filter(x=>x!==cid);
  }else{
    S.mxOff = [...new Set([...S.mxOff, ...ids])];
    S.mxDepOff = [...new Set([...S.mxDepOff, cid])];
  }
  mxPaint();
}
function mxToggleSheet(kind, id, on){
  if(kind==='dep'){
    S.mxDepOff = S.mxDepOff || [];
    S.mxDepOff = on ? S.mxDepOff.filter(x=>x!==id) : [...new Set([...S.mxDepOff, id])];
  }else{
    S.mxOff = S.mxOff || [];
    S.mxOff = on ? S.mxOff.filter(x=>x!==id) : [...new Set([...S.mxOff, id])];
  }
  mxPaint();
}
function doMasterExport(kind){
  kind = kind || 'excel';
  const from = $('#mxFrom').value, to = $('#mxTo').value;
  if(from && to && from > to){ alert('整体期间：开始日期不能晚于结束日期'); return; }
  const ids = $$('.mx-cb').filter(cb=>cb.checked).map(cb=>+cb.value);
  if(!ids.length){ alert('请至少勾选一家公司（或它下面的某个工作表）'); return; }
  // 网页版：只要公司和期间，账户在 HTML 里自己勾
  if(kind === 'html'){
    const q2 = new URLSearchParams({companies: ids.join(',')});
    if(from) q2.set('from', from);
    if(to) q2.set('to', to);
    S.mxFrom = from; S.mxTo = to; S.mxComps = ids;
    closeModal();
    location.href = '/api/export/html?' + q2.toString();
    return;
  }
  // 只导出勾选的工作表
  const off = S.mxOff || [], depOff = S.mxDepOff || [];
  const sheets = S.accounts
    .filter(a=>ids.includes(a.company_id) && !off.includes(a.id))
    .map(a=>a.id);
  const deps = ids.filter(id=>depN(id) && !depOff.includes(id));
  if(!sheets.length && !deps.length){ alert('请至少勾选一个工作表（账户页或定期存款页）'); return; }
  // 账户单独日期：只提交真正会导出的账户
  const accPairs = [];
  for(const [id, v] of Object.entries(S.mxAcc || {})){
    const aid = +id;
    const acc = S.accounts.find(a=>a.id===aid);
    if(!acc || !ids.includes(acc.company_id) || !sheets.includes(aid)) continue;
    if(!v || (!v[0] && !v[1])) continue;
    if(v[0] && v[1] && v[0] > v[1]){
      alert(`「${acc.name}」的开始日期不能晚于结束日期`); return;
    }
    accPairs.push(`${aid}:${v[0]||''}:${v[1]||''}`);
  }
  S.mxFrom = from; S.mxTo = to;
  S.mxComps = ids;
  S.mxOff = off; S.mxDepOff = depOff;
  if($('#mxCustomBox').style.display !== 'none'){
    S.mxCustom = true;
  } else {
    S.mxCustom = false;
    S.mxYear = $('#mxYear').value;
    S.mxPeriod = $('#mxPeriod').value;
  }
  const q = new URLSearchParams({type:'master', companies: ids.join(',')});
  q.set('sheets', sheets.join(',') || '0');
  q.set('dep', deps.join(',') || '0');
  if(from) q.set('from', from);
  if(to) q.set('to', to);
  if(!from && !to) q.set('all', '1');   // 明确表示「全部历史」，否则后端会默认本月
  if(accPairs.length) q.set('acc', accPairs.join(';'));
  closeModal();
  location.href = '/api/export/excel?' + q.toString();
}

/* ---------- BIP 导出：资金付款单 / 资金收款单导入模板（一个 zip 两个 xlsx） ---------- */
function openBipModal(){
  const today = S.today || '';
  const cy = today.slice(0,4) || String(new Date().getFullYear());
  const cm = today.slice(5,7) || '01';
  const years = mxYearList();
  let year = S.bipYear ?? cy;
  if(year!=='ALL' && !years.includes(+year)) year = String(years[0] ?? cy);
  const period = S.bipPeriod ?? `M${cm}`;
  const sel = (S.bipComps && S.bipComps.length) ? S.bipComps : S.companies.map(c=>c.id);
  openModal(modalHead('🏦 导出 BIP 导入表')+`
    <div class="hint mb" style="line-height:1.8">
      导出 <b>资金付款单</b> 和 <b>资金收款单</b> 两个 Excel（打成一个 zip），表头与列序同 BIP 导入模板，可直接在 BIP 里导入。<br>
      · <b>付款</b>＝贷方支出，<b>收款</b>＝借方收入；<b>未兑现 / 未到账不导出</b>；摘要或对方含「下拨」的<b>集团下拨不导出</b>。<br>
      · <b>资金计划项目</b>：流水已填的直接用；没填的按公司资金计划规则自动匹配；仍未命中的，付款兜底「【计划58】其他经营支出」、收款兜底「【计划25】其他经营流入」。<br>
      · <b>组织本币汇率</b>：澳门公司本位币 MOP、内地公司 CNY，按系统汇率设置自动折算（MOP 1.0 / HKD 1.03 / CNY 1.2237）；本币金额＝原币×汇率。
    </div>
    <div class="form-grid">
      <div class="field full"><label>公司（财务组织）</label>
        <div class="row" style="gap:8px;flex-wrap:wrap">
          ${S.companies.map(cp=>`<label class="mx-cmp" style="flex:0 0 auto"><input type="checkbox" class="bip-cb" value="${cp.id}" ${sel.includes(cp.id)?'checked':''}><span>${esc(cp.name)}</span></label>`).join('') || '<span class="hint">还没有公司</span>'}
        </div>
        <div class="row" style="gap:6px;margin-top:8px">
          <button class="btn sm" type="button" data-action="bip-all">全选</button>
          <button class="btn sm" type="button" data-action="bip-none">全不选</button>
        </div>
      </div>
      <div class="field full"><label>导出期间</label>
        <div class="row" style="gap:8px;flex-wrap:wrap;align-items:center">
          <select class="inp" id="bipYear" style="width:110px">
            <option value="ALL" ${year==='ALL'?'selected':''}>全部历史</option>
            ${years.map(y=>`<option value="${y}" ${String(y)===String(year)?'selected':''}>${y} 年</option>`).join('')}
          </select>
          <select class="inp" id="bipPeriod" style="width:190px">
            ${MX_PERIODS.map(([v,t])=>`<option value="${v}" ${v===period?'selected':''}>${t}</option>`).join('')}
          </select>
          <span class="badge" id="bipSpan"></span>
        </div>
      </div>
    </div>
    <div class="modal-actions">
      <button class="btn" data-action="modal-close">取消</button>
      <button class="btn primary" data-action="bip-go">📥 导出 BIP（zip）</button>
    </div>`);
  const paint = ()=>{
    const [f,t] = mxRangeOf($('#bipYear').value, $('#bipPeriod').value);
    const el = $('#bipSpan');
    if(el) el.textContent = (f||t) ? `${f||'不限'} ~ ${t||'不限'}` : '全部历史';
  };
  $('#bipYear').addEventListener('change', paint);
  $('#bipPeriod').addEventListener('change', paint);
  paint();
}
function doBipExport(){
  const ids = $$('.bip-cb').filter(cb=>cb.checked).map(cb=>+cb.value);
  if(!ids.length){ alert('请至少勾选一家公司'); return; }
  const year = $('#bipYear').value, period = $('#bipPeriod').value;
  const [from, to] = mxRangeOf(year, period);
  S.bipComps = ids; S.bipYear = year; S.bipPeriod = period;
  const q = new URLSearchParams({companies: ids.join(',')});
  if(from) q.set('from', from);
  if(to) q.set('to', to);
  closeModal();
  location.href = '/api/export/bip?' + q.toString();
}

/* ---------- 全局搜索 ---------- */
async function globalSearch(q){
  const list = await api('/api/search?q='+encodeURIComponent(q));
  openModal(modalHead(`🔍 “${esc(q)}” 的搜索结果（${list.length} 笔）`)+`
    <div style="max-height:60vh;overflow:auto">
    <table class="tbl"><thead><tr>
      <th>日期</th><th>公司</th><th>账户</th><th>单据号</th><th>摘要</th>
      <th class="num">收入</th><th class="num">支出</th><th>状态</th><th>标签</th></tr></thead><tbody>
    ${list.map(e=>`
      <tr data-action="goto-entry" data-acc="${e.account_id}" data-month="${e.date.slice(0,7)}" data-eid="${e.id}">
        <td style="white-space:nowrap">${esc(e.date)}</td>
        <td>${esc(e.company_name||'')}</td><td>${esc(e.account_name||'')}</td>
        <td>${esc(e.check_no)}</td>
        <td class="desc-cell">${esc(e.description)}</td>
        <td class="num green">${e.debit?fmt(e.debit):''}</td>
        <td class="num red">${e.credit?fmt(e.credit):''}</td>
        <td>${badge(e)}</td><td>${tagChips(e.tags)}</td></tr>`).join('')
      || '<tr><td colspan="9" class="empty-hint">无匹配结果</td></tr>'}
    </tbody></table></div>`);
}

/* ================================================================
   AI 助手（自然语言查账 + 链接弹出）
================================================================ */
S.agent = { msgs: [], cfg: null, presets: [], busy: false, atts: [], abort: null };

const AG_SESS_KEY = 'journal_agent_sessions';
const AG_ACTIVE_KEY = 'journal_agent_active';
const AG_SIDE_KEY = 'journal_agent_side';

function agNewId(){
  return 'c' + Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
}
function agTime(ts){
  if(!ts) return '';
  const d = new Date(ts), n = new Date();
  const p2 = x => String(x).padStart(2, '0');
  const sameDay = d.toDateString() === n.toDateString();
  return sameDay ? `${p2(d.getHours())}:${p2(d.getMinutes())}`
                 : `${d.getMonth() + 1}-${p2(d.getDate())}`;
}
function agTitle(msgs){
  const u = (msgs || []).find(m => m.role === 'user' && m.content);
  if(!u) return '新对话';
  return u.content.replace(/\s+/g, ' ').trim().slice(0, 26) || '新对话';
}
function agSlimMsgs(msgs){
  return (msgs || []).slice(-60).map(m => ({
    role: m.role, content: m.content || '', error: m.error || false,
    evidence: (m.evidence || []).slice(-3),
    links: (m.links || []).slice(0, 20),
    steps: (m.steps || []).slice(0, 10).map(s => ({label:s.label, name:s.name,
      ms:s.ms, summary:(s.summary||'').slice(0,300), ok:s.ok, state:s.state})),
    pushed: !!m.pushed, wrote: !!m.wrote, quote: m.quote,
    proposals: (m.proposals || []).map(p => ({
      pid: p.pid, kind: p.kind, title: p.title, status: p.status, receipt: p.receipt, impact: p.impact,
      danger: p.danger, warnings: (p.warnings || []).slice(0, 6),
      items: (p.items || []).slice(0, 200), result: p.result,
      ack: p.ack, at: p.at, replaced: p.replaced || false,
      superseded: p.superseded || [],
    })),
    route: m.route, plan: m.plan, turns: m.turns, ms: m.ms, atts: m.atts,
    model: m.model, ts: m.ts, bookingScope: m.bookingScope,
  }));
}
function agentLoadSessions(){
  let arr = null;
  try{ arr = JSON.parse(localStorage.getItem(AG_SESS_KEY) || 'null'); }catch(e){}
  if(!Array.isArray(arr) || !arr.length){
    // 老版本只存了一个扁平数组，迁移成第一个会话
    let old = [];
    try{ old = JSON.parse(localStorage.getItem('journal_agent_chat') || '[]'); }catch(e){}
    arr = [];
    if(Array.isArray(old) && old.length){
      arr.push({id: agNewId(), title: agTitle(old), ts: Date.now(), msgs: old});
    }
  }
  return arr.slice(0, 50);
}
function agentLoadMsgs(){
  S.agent.sessions = agentLoadSessions();
  let sid = null;
  try{ sid = localStorage.getItem(AG_ACTIVE_KEY); }catch(e){}
  if(!sid || !S.agent.sessions.find(s => s.id === sid)){
    sid = S.agent.sessions.length ? S.agent.sessions[0].id : agNewId();
    if(!S.agent.sessions.length){
      S.agent.sessions.push({id: sid, title: '新对话', ts: Date.now(), msgs: []});
    }
  }
  S.agent.sid = sid;
  const cur = S.agent.sessions.find(s => s.id === sid);
  return cur ? (cur.msgs || []).slice(-80) : [];
}
function agentSaveMsgs(){
  try{
    const ss = S.agent.sessions || [];
    let cur = ss.find(s => s.id === S.agent.sid);
    if(!cur){
      cur = {id: S.agent.sid || agNewId(), title: '新对话', ts: Date.now(), msgs: []};
      S.agent.sid = cur.id;
      ss.unshift(cur);
    }
    cur.msgs = agSlimMsgs(S.agent.msgs);
    cur.ts = Date.now();
    if(!cur.title || cur.title === '新对话') cur.title = agTitle(cur.msgs);
    localStorage.setItem(AG_SESS_KEY, JSON.stringify(ss.slice(0, 50)));
    localStorage.setItem(AG_ACTIVE_KEY, S.agent.sid);
  }catch(e){}
}

/* ---- 极简 Markdown 渲染（表格 / 列表 / 粗体 / 代码块） ---- */
function mdInline(t){
  return String(t)
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>')
    // 兼容工具返回的 #print/模板/序号 与历史 print:模板:序号。
    .replace(/\[([^\]]+)\]\(#(print\/[^)\s]+)\)/g,
             '<span class="ag-il" data-action="agent-link" data-target="$2" title="打开票据">$1</span>')
    // 行内记录链接：模型写成 [文字](#entry:2091:4)，文字本身可点，不另起按钮
    .replace(/\[([^\]]+)\]\(#([A-Za-z]+:[^)\s]+)\)/g,
             '<span class="ag-il" data-action="agent-link" data-target="$2" ' +
             'title="点击打开">$1</span>')
    .replace(/\[([^\]]+)\]\((https?:[^)\s]+)\)/g,
             '<a href="$2" target="_blank" rel="noopener">$1</a>')
    // AI 生成的导出文件：/api/export/agent/xxx.xlsx，直接点就下载
    .replace(/\[([^\]]+)\]\((\/api\/[^)\s]+)\)/g,
             '<a href="$2" target="_blank" rel="noopener">$1</a>');
}
/* 表格里的纯金额/百分比单元格右对齐 */
const mdIsNum = t => {
  const s = String(t).replace(/<[^>]+>/g, '').trim();
  return !!s && /\d/.test(s) &&
    /^[-+]?\d[\d,]*(\.\d+)?\s*(%|[A-Z]{3}|元|万元|亿)?$/.test(s);
};
function mdToHtml(src){
  const blocks = [];
  let s = String(src || '').replace(/\r/g, '');
  s = s.replace(/```[a-zA-Z]*\n?([\s\S]*?)```/g, (m, body) => {
    blocks.push('<pre><code>' + esc(body.replace(/\s+$/, '')) + '</code></pre>');
    return '\n\u0000' + (blocks.length - 1) + '\u0000\n';
  });
  s = esc(s);
  const lines = s.split('\n'), out = [];
  const cells = r => r.replace(/^\s*\|/, '').replace(/\|\s*$/, '').split('|').map(x => x.trim());
  let i = 0;
  while(i < lines.length){
    const L = lines[i];
    if(!L.trim()){ i++; continue; }
    const ph = L.trim().match(/^\u0000(\d+)\u0000$/);
    if(ph){ out.push(blocks[+ph[1]]); i++; continue; }
    if(L.includes('|') && i + 1 < lines.length &&
       /^\s*\|?[\s:\-|]+\|[\s:\-|]*$/.test(lines[i + 1])){
      const head = cells(L); i += 2; const rows = [];
      while(i < lines.length && lines[i].includes('|') && lines[i].trim()){
        rows.push(cells(lines[i])); i++;
      }
      out.push('<div class="md-tbl"><table><thead><tr>' +
        head.map(h => `<th>${mdInline(h)}</th>`).join('') +
        '</tr></thead><tbody>' +
        rows.map(r => '<tr>' + r.map(c =>
          `<td class="${mdIsNum(c) ? 'num' : ''}">${mdInline(c)}</td>`).join('') + '</tr>').join('') +
        '</tbody></table></div>');
      continue;
    }
    const h = L.match(/^(#{1,4})\s+(.*)$/);
    if(h){ out.push(`<div class="md-h">${mdInline(h[2])}</div>`); i++; continue; }
    if(/^\s*([-*_])\1{2,}\s*$/.test(L)){ out.push('<hr>'); i++; continue; }
    if(/^\s*&gt;\s?/.test(L)){
      const items = [];
      while(i < lines.length && /^\s*&gt;\s?/.test(lines[i])){
        items.push(lines[i].replace(/^\s*&gt;\s?/, '')); i++;
      }
      out.push('<blockquote>' + items.map(mdInline).join('<br>') + '</blockquote>');
      continue;
    }
    if(/^\s*[-*+]\s+/.test(L)){
      const items = [];
      while(i < lines.length && /^\s*[-*+]\s+/.test(lines[i])){
        items.push(lines[i].replace(/^\s*[-*+]\s+/, '')); i++;
      }
      out.push('<ul>' + items.map(x => `<li>${mdInline(x)}</li>`).join('') + '</ul>');
      continue;
    }
    if(/^\s*\d+[.)]\s+/.test(L)){
      const items = [];
      while(i < lines.length && /^\s*\d+[.)]\s+/.test(lines[i])){
        items.push(lines[i].replace(/^\s*\d+[.)]\s+/, '')); i++;
      }
      out.push('<ol>' + items.map(x => `<li>${mdInline(x)}</li>`).join('') + '</ol>');
      continue;
    }
    const buf = [];
    while(i < lines.length && lines[i].trim() && !/^\u0000\d+\u0000$/.test(lines[i].trim())
          && !/^\s*[-*+]\s+/.test(lines[i]) && !/^\s*\d+[.)]\s+/.test(lines[i])
          && !/^#{1,4}\s/.test(lines[i])){ buf.push(lines[i]); i++; }
    out.push('<p>' + buf.map(mdInline).join('<br>') + '</p>');
  }
  return out.join('') || '<p class="muted">（空）</p>';
}

/* ---- 链接：target 形如 journal:3 / entry:12:3 / dashboard:1 / url:https://… ---- */
function agentLinkHTML(l){
  const t = String(l.target || '');
  const icon = t.startsWith('entry:') ? '📄' : t.startsWith('url:') ? '🌐'
             : t.startsWith('dashboard:') ? '📊' : t.startsWith('deposits:') ? '💰'
             : jbpTarget(t) ? '🖨️'
             : t.startsWith('cash:') ? '💵' : '📖';
  return `<button class="agent-link" data-action="agent-link" data-target="${esc(t)}"
    title="点击打开：${esc(t)}">${icon} ${esc(l.label)}</button>`;
}
/* 链接只露前几条，其余折叠——一轮回答挂三十个按钮没人看得下去 */
const AGENT_LINKS_SHOWN = 3;
function agentLinksHTML(m){
  const ls = m.links || [];
  if(!ls.length) return '';
  const head = ls.slice(0, AGENT_LINKS_SHOWN);
  const rest = ls.slice(AGENT_LINKS_SHOWN);
  return `
    <div class="ag-links">
      <div class="ag-links-t">${m.pushed ? '🔗 点开对应记录' : '🔗 相关记录（点开查看）'}</div>
      ${head.map(agentLinkHTML).join('')}
      ${rest.length ? `<details class="ag-more"><summary>还有 ${rest.length} 条</summary>
        <div class="ag-more-box">${rest.map(agentLinkHTML).join('')}</div></details>` : ''}
    </div>`;
}
/* Agent 回答里的链接：一律在弹窗里预览，不关 Agent 面板、不动你正在看的页面 */
async function agentOpenLink(target){
  if(jbpTarget(target)) return jbpOpenRecord(target);
  const parts = String(target || '').split(':');
  const type = parts[0];
  if(type === 'url'){
    window.open(String(target).slice(4), '_blank', 'noopener');
    return;
  }
  if(type === 'attachment'){
    window.open('/api/attachments/' + parts[1] + '/file', '_blank', 'noopener');
    return;
  }
  if(type === 'entry'){
    const eid = +parts[1];
    if(eid) return agentPeekEntry(eid);
  }
  if(type === 'journal' || type === 'account'){
    const aid = +parts[1];
    if(aid) return agentPeekAccount(aid);
  }
  if(type === 'print'){
    jfFlash('票据链接缺少模板或记录序号',true);
    return;
  }
  if(type === 'dashboard' || type === 'deposits' || type === 'cash'){
    const cid = +parts[1];
    if(cid && cid !== S.company){
      S.company = cid;
      await refreshBootstrap();
      const sel = $('#companySelect'); if(sel) sel.value = cid;
    }
    switchView(type);
    return;                     // 只换主区域页面，Agent 保持打开
  }
  alert('无法识别的链接：' + target);
}

/* 流水预览弹窗（只读，改数据请去日记账） */
async function agentPeekEntry(eid){
  let d;
  try{ d = await api('/api/agent/peek/entry/' + eid); }
  catch(err){
    openModal(modalHead('流水预览') + `<div class="hint">${esc(err.message)}</div>
      <div class="modal-actions"><button class="btn" data-action="modal-close">关闭</button></div>`);
    return;
  }
  const e = d.entry || {};
  const isIn = (e.debit || 0) > 0;
  const amt = e.debit || e.credit || 0;
  const tags = (e.tags || []).map(t => `<span class="peek-tag">${esc(t)}</span>`).join('');
  const atts = (e.attachments || []).map(a =>
    `<a class="peek-att" href="/api/attachments/${a.id}/file" target="_blank"
       rel="noopener">📎 ${esc(a.orig_name || '附件')}</a>`).join('');
  openModal(modalHead(`流水 #${e.id}`) + `
    <div class="peek">
      <div class="peek-top">
        <div class="peek-amt ${isIn ? 'in' : 'out'}">${isIn ? '+' : '−'} ${fmt(amt)}
          <span class="peek-cur">${esc(e.currency || '')}</span></div>
        <div class="peek-date">${esc(e.date || '')}</div>
      </div>
      <div class="peek-desc">${esc(e.description || '')}</div>
      <div class="peek-kv">
        <span><i>公司</i>${esc(e.company_name || '')}</span>
        <span><i>账户</i>${esc(e.account_name || '')}</span>
        ${e.party ? `<span><i>对方</i>${esc(e.party)}</span>` : ''}
        ${e.project && S.view!=='journal' && !/^【计划\d+】/.test(e.project) ? `<span><i>项目</i>${esc(e.project)}</span>` : ''}
        ${e.check_no ? `<span><i>单据号</i>${esc(e.check_no)}</span>` : ''}
        ${e.pending ? `<span><i>状态</i>未兑现 / 未到账</span>` : ''}
      </div>
      ${e.note ? `<div class="peek-note"><i>备注</i>${esc(e.note)}</div>` : ''}
      ${tags ? `<div class="peek-tags">${tags}</div>` : ''}
      ${atts ? `<div class="peek-atts">${atts}</div>` : ''}
    </div>
    <div class="modal-actions">
      <button class="btn" data-action="peek-journal" data-acc="${e.account_id}" data-eid="${e.id}" data-date="${esc(e.date)}">在日记账中打开</button>
      <button class="btn primary" data-action="modal-close">关闭</button>
    </div>`);
}

/* 账户预览弹窗：最近 60 笔 + 合计 */
async function agentPeekAccount(aid){
  let d;
  try{ d = await api('/api/agent/peek/account/' + aid); }
  catch(err){
    openModal(modalHead('账户预览') + `<div class="hint">${esc(err.message)}</div>
      <div class="modal-actions"><button class="btn" data-action="modal-close">关闭</button></div>`);
    return;
  }
  const a = d.account || {}, es = d.entries || [], sm = d.summary || {};
  const rows = es.map(x => `<tr>
      <td class="nowrap"><button class="btn sm ghost" data-action="peek-journal" data-acc="${a.id}" data-eid="${x.id}" data-date="${esc(x.date)}" title="在日记账中定位这笔流水">${esc(x.date)}</button></td>
      <td>${esc(x.description || '')}</td>
      <td>${esc(x.party || '')}</td>
      <td class="num in">${x.debit ? fmt(x.debit) : ''}</td>
      <td class="num out">${x.credit ? fmt(x.credit) : ''}</td>
    </tr>`).join('');
  openModal(modalHead(`账户 · ${esc(a.name || '')}`) + `
    <div class="peek-kv">
      <span><i>公司</i>${esc(a.company_name || '')}</span>
      <span><i>币种</i>${esc(a.currency || '')}</span>
      <span><i>期初</i>${fmt(a.opening)}</span>
      <span><i>共</i>${fmtI(sm.count)} 笔</span>
      <span><i>收入合计</i>${fmt(sm.debit)}</span>
      <span><i>支出合计</i>${fmt(sm.credit)}</span>
    </div>
    <div class="peek-tbl-wrap"><table class="peek-tbl">
      <thead><tr><th>日期</th><th>摘要</th><th>对方</th>
        <th class="num">收入</th><th class="num">支出</th></tr></thead>
      <tbody>${rows || '<tr><td colspan="5" class="muted">这个账户还没有流水</td></tr>'}</tbody>
    </table></div>
    <div class="hint" style="margin-top:8px">只列最近 ${es.length} 笔。点日期定位单笔，点「在日记账中打开」查看最近流水所在月份。</div>
    <div class="modal-actions">
      <button class="btn" data-action="peek-journal" data-acc="${a.id}" data-date="${esc(es[0]?.date)}">在日记账中打开</button>
      <button class="btn primary" data-action="modal-close">关闭</button>
    </div>`);
}

/* ---- 模型配置 ---- */
async function loadAgentCfg(){
  if(S.agent.cfg) return S.agent.cfg;
  const d = await api('/api/agent/config');
  S.agent.cfg = d.config; S.agent.presets = d.presets || [];
  return S.agent.cfg;
}
function agentCfgCardHTML(cfg){
  const ps = S.agent.presets;
  const cur = ps.find(p => p.id === cfg.provider) || ps[ps.length-1] || {};
  return `
  <b>助手模型</b>
  <div class="hint" style="margin:4px 0 12px;line-height:1.8">
    支持任何 <b>OpenAI 兼容</b>接口（DeepSeek / OpenAI / 通义 / 智谱 / Kimi / 硅基流动 / Ollama / 自建网关）。
    选一个预设会自动填好地址和模型名，也可手动改。配置只存在本机 <code>data/agent_config.json</code>。
  </div>
  <div class="row" style="gap:10px;flex-wrap:wrap">
    <select id="agProvider" class="inp" style="width:230px">
      ${ps.map(p => `<option value="${p.id}" ${p.id===cfg.provider?'selected':''}>${esc(p.name)}</option>`).join('')}
    </select>
    <span class="muted small" id="agNote">${esc(cur.note || '')}</span>
    ${cur.key_url ? `<a class="small" href="${esc(cur.key_url)}" target="_blank" rel="noopener">去申请 Key ↗</a>` : ''}
  </div>
  <div class="row mt" style="gap:10px;flex-wrap:wrap">
    <label class="ag-lab">Base URL</label>
    <input id="agBase" class="inp" style="flex:1;min-width:300px"
      value="${esc(cfg.base_url)}" placeholder="https://api.deepseek.com/v1">
  </div>
  <div class="row mt" style="gap:10px;flex-wrap:wrap">
    <label class="ag-lab">模型名</label>
    <input id="agModel" class="inp" style="width:280px" value="${esc(cfg.model)}" placeholder="deepseek-chat">
    <label class="ag-lab">API Key</label>
    <input id="agKey" class="inp" style="width:280px" type="password"
      value="${esc(cfg.api_key || '')}" placeholder="${cfg.has_key ? '已保存，留空或保持 **** 不变' : 'sk-…'}">
  </div>
  <div class="row mt" style="gap:10px;flex-wrap:wrap">
    <label class="ag-lab">温度</label>
    <input id="agTemp" class="inp" style="width:80px" type="number" step="0.1" min="0" max="2" value="${cfg.temperature}">
    <label class="ag-lab">最多工具轮次</label>
    <input id="agRounds" class="inp" style="width:80px" type="number" step="1" min="1" max="12" value="${cfg.max_rounds}">
    <label class="ag-lab">超时(秒)</label>
    <input id="agTimeout" class="inp" style="width:90px" type="number" step="5" min="10" max="300" value="${cfg.timeout}">
  </div>
  <div class="row mt" style="gap:10px;flex-wrap:wrap;align-items:center">
    <label class="small" style="display:flex;align-items:center;gap:6px;cursor:pointer">
      <input type="checkbox" id="agVision" ${cfg.vision?'checked':''}>
      该模型支持读图（视觉，可直接看回单/截图）
    </label>
    <span class="muted small">${cfg.vision === cfg.vision_guess
      ? '（按模型名自动判定）' : '（已手动指定，覆盖自动判定）'}</span>
    <button class="btn sm" data-action="agent-vision-test">实测读图</button>
    <span class="small" id="agVisionMsg"></span>
  </div>
  <div class="row mt" style="gap:10px;flex-wrap:wrap">
    <button class="btn primary" data-action="agent-save">保存</button>
    <button class="btn" data-action="agent-test">测试连接</button>
    <span class="small" id="agTestMsg"></span>
  </div>`;
}
async function mountAgentCfg(){
  const box = $('#agentCfgMount');
  if(!box) return;
  try{
    const cfg = await loadAgentCfg();
    box.innerHTML = agentCfgCardHTML(cfg);
    const sel = $('#agProvider');
    if(sel) sel.addEventListener('change', () => {
      const p = (S.agent.presets || []).find(x => x.id === sel.value);
      if(!p) return;
      if(p.base_url) $('#agBase').value = p.base_url;
      if(p.model) $('#agModel').value = p.model;
      const n = $('#agNote'); if(n) n.textContent = p.note || '';
    });
  }catch(e){
    box.innerHTML = `<div class="hint">模型配置读取失败：${esc(e.message)}</div>`;
  }
}
/* ---- Agent 记忆（长期习惯） ---- */
async function mountHabits(){
  const box = $('#habitMount');
  if(!box) return;
  try{
    const d = await api('/api/agent/habits');
    const items = d.items || [];
    box.innerHTML = `
    <b>助手记忆</b>
    <div class="hint" style="margin:4px 0 12px;line-height:1.8">
      对话里说「以后都……」「默认用……」「别再……」时，Agent 会把这类<b>长期偏好</b>记下来，之后自动照做。
      只记三类：回答与导出格式、常用摘要/对方/标签、记账口径与默认账户；<b>一次性要求不记</b>。
      前后冲突时以最新一次为准（记住新的、忘掉旧的）。都存在本机 <code>data/agent_habits.json</code>。
    </div>
    ${items.length ? `
      <div style="display:flex;flex-direction:column;gap:8px">
        ${items.map(x => `
          <div class="row" style="gap:8px;align-items:flex-start;flex-wrap:wrap">
            <span class="badge">${esc(x.cat_label || x.cat || '')}</span>
            <span class="small" style="flex:1;min-width:220px"><b>${esc(x.key || '')}</b>：${esc(x.value || '')}</span>
            <button class="btn sm" data-action="habit-del" data-id="${esc(String(x.id))}">忘掉</button>
          </div>`).join('')}
      </div>` : `
      <div class="muted small">还没有记住任何习惯。在对话里说一句「以后导出都先给汇总表，再给明细」，它就会记住。</div>`}`;
  }catch(e){
    box.innerHTML = `<div class="hint">Agent 记忆读取失败：${esc(e.message)}</div>`;
  }
}
function agentCfgForm(){
  return {
    provider: $('#agProvider')?.value || '',
    base_url: ($('#agBase')?.value || '').trim(),
    model: ($('#agModel')?.value || '').trim(),
    api_key: $('#agKey')?.value || '',
    temperature: +($('#agTemp')?.value || 0),
    max_rounds: +($('#agRounds')?.value || 6),
    timeout: +($('#agTimeout')?.value || 90),
    vision: !!$('#agVision')?.checked,
  };
}

/* ---- 聊天界面 ---- */
const AGENT_QUICK = [
  '本月各账户收支合计多少？',
  '现在各币种实际可用余额是多少？',
  '有哪些未兑现 / 未到账的款项？',
  '最近 10 笔流水',
  '列出最大的 10 笔支出',
  '定期存款哪几笔快到期了？',
];

/* 阶段徽章：告诉用户这次为什么查库 / 为什么没查 */
/* 工具调用卡片 */
function agPlanHTML(m){
  if(!Array.isArray(m.plan?.steps))return '';
  const done=new Set(m.plan.checked);
  return '<ol class="ag-plan" aria-label="任务进度">'+m.plan.steps.map((label,i)=>
    '<li class="'+(done.has(i)?'checked':'')+'"><span aria-label="'+(done.has(i)?'已完成':'未完成')+'">'+
    (done.has(i)?'✓':i+1)+'</span>'+esc(label)+'</li>').join('')+'</ol>';
}
function agStepsHTML(m){
  const ss = m.steps || [];
  if(!ss.length) return '';
  const steps = `<div class="ag-tools">${ss.map(s=>{
    const run = s.state === 'run';
    const cls = run ? 'running' : (s.ok === false ? 'bad' : 'done');
    const ico = run ? '<span class="spin"></span>' : (s.ok === false ? '⚠️' : '✓');
    const ms = (!run && s.ms != null) ? `<span class="ag-tool-ms">${s.ms}ms</span>` : '';
    const sum = (!run && s.summary) ? `<div class="ag-tool-sum">${esc(s.summary)}</div>` : '';
    return `<div class="ag-tool ${cls}"><span class="ag-tool-ico">${ico}</span>
      <span class="ag-tool-n">${esc(s.label || s.name || '工具')}</span>${ms}${sum}</div>`;
  }).join('')}</div>`;
  return steps;
}
function agAttsHTML(list){
  if(!list || !list.length) return '';
  return list.map(a => {
    const ico = a.kind === 'image'
      ? `<img src="${esc(a.url)}" alt="">`
      : `<span class="ag-att-ico">${a.kind === 'sheet' ? '📊' : (a.ext === 'pdf' ? '📕' : '📄')}</span>`;
    const kb = a.size ? `${Math.round(a.size/1024)}KB` : '';
    return `<span class="ag-att">${ico}<span class="ag-att-n">${esc(a.name)}</span>
      <span class="ag-att-s">${kb}</span></span>`;
  }).join('');
}
const agReplyPaths={
  spark:'M10 3c.7 6 2.4 8 8 9-5.6 1-7.3 3-8 9-.7-6-2.4-8-8-9 5.6-1 7.3-3 8-9ZM19 2v6m-3-3h6',
  copy:'M9 9h12v12H9zM5 15H3V3h12v2',
  follow:'M9 4 2 11l7 7v-4c6 0 10 1 13 6-1-9-5-12-13-12Z',
  retry:'M3 11a9 9 0 1 1 2 7M3 4v7h7',
  down:'m6 9 6 6 6-6', close:'m6 6 12 12M6 18 18 6'
};
function agReplyIcon(key){
  return `<svg class="ag-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="${agReplyPaths[key]}"/></svg>`;
}
function agReplyText(m){
  const lines=(m.proposals||[]).filter(p=>p.receipt).flatMap(p=>p.items.map(it=>{
    const state=p.status==='undone'?'已撤销':it.deleted?'已删除':it.stale?'待刷新':it.pending?'未结算':'已入账';
    return [it.date,it.company,it.account_name,it.description,it.party,
      (it.direction==='in'?'收入 ':'支出 ')+it.currency+' '+fmt(it.amount),state,'#'+it.id].filter(Boolean).join(' · ');
  }));
  return [m.content,...lines].filter(Boolean).join('\n');
}
let agQuotedMessage=null;
function agQuoteMessage(m){
  agQuotedMessage=m;
  const box=$('#agQuote');
  box.hidden=!m;
  box.innerHTML=m?`${agReplyIcon('follow')}<span>${esc(agReplyText(m).slice(0,150))}</span>
    <button type="button" data-action="agent-unquote" aria-label="取消引用">${agReplyIcon('close')}</button>`:'';
}
function agentMsgHTML(m, idx){
  if(m.role === 'user'){
    const atts = (m.atts && m.atts.length)
      ? `<div class="ag-atts" style="padding:6px 0 0">${agAttsHTML(m.atts)}</div>` : '';
    return `<div class="ag-msg user"><div class="ag-bubble">${m.quote?`<span class="ag-quoted">${esc(m.quote)}</span>`:''}${esc(m.content).replace(/\n/g,'<br>')}${atts}</div></div>`;
  }
  const text = m.content || '', ps = m.proposals || [];
  const failed = (m.steps||[]).filter(s=>s.ok===false).length;
  let body = m.error ? `<div class="ag-err">${esc(text)}</div>` : mdToHtml(text.replace(/\b(MOP|CNY|HKD|USD|EUR|GBP|JPY) +(?=[+-]?\d)/g,'$1\u00a0'));
  const total = !m.error && m.evidence?.length && text.match(/^([^。\n]+? [0-9]+ 笔)，合计 ([A-Z]{3}) ([\d,]+\.\d{2})。(.*)$/);
  if(total){
    body=`<div class="ag-total-caption">${esc(total[1])}</div><div class="ag-total-value"><small>${esc(total[2])}</small> ${esc(total[3])}</div>${total[4]?`<div class="ag-total-note">${esc(total[4])}</div>`:''}`;
  }
  if(ps.length && ps.every(p=>p.receipt) && /^已(?:记账|修改|写入|合并|导入) \d+ 笔。?$/.test(text))body='';
  const links = agentLinksHTML(m);
  const showLinks = m.pushed || (m.links||[]).some(x=>/^url:/.test(x.target)||jbpTarget(x.target));
  const proof = agPlanHTML(m) + Assist.cards(m,idx) + (showLinks?'':links) + agStepsHTML(m);
  const label = m.evidence?.length?'查看依据':'执行记录';
  const meta = [m.turns && m.model, m.ms && (m.ms/1000).toFixed(1)+' 秒'].filter(Boolean).join(' · ');
  const prev=S.agent.msgs[idx-1];
  const retry = idx===S.agent.msgs.length-1 && !ps.length && !m.wrote && !prev?.atts?.length && !prev?.quote;
  const heading=m.error?'回复中断':ps.some(p=>p.receipt)?'记账回执':ps.some(p=>p.status==='pending')?'待确认':m.evidence?.length?'查询结果':'账务助手';
  const stamp=m.ts?new Date(m.ts).toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit',hour12:false}):'';
  const action=(name,icon,title)=>`<button type="button" class="ag-op" data-action="agent-${name}" data-idx="${idx}" title="${title}" aria-label="${title}">${agReplyIcon(icon)}<span>${title}</span></button>`;
  return `<div class="ag-msg ai"><div class="ag-bubble ag-answer">
      ${!body && ps.length===1 && ps[0].receipt?'':`<div class="ag-byline">${agReplyIcon('spark')}${heading}<time>${esc(stamp)}</time></div>`}
      ${body?`<div class="ag-prose">${body}</div>`:''}${agPropsHTML(m,idx)}${showLinks?links:''}
      <div class="ag-toolbar">
        <div class="ag-ops">
          ${action('copy','copy','复制')}${action('follow','follow','追问')}
          ${retry?action('retry','retry','重新生成'):''}
        </div>
        ${proof?`<details class="ag-audit"><summary>${failed?failed+' 步失败':label}${agReplyIcon('down')}</summary>
          ${proof}<span class="muted small">${esc(meta)}</span></details>`:''}
      </div></div></div>`;
}
/* ---- 写入草稿卡片 ---- */
const AG_PROP_KIND = {create:'新增流水', import:'批量导入', update:'修改流水',
                      delete:'删除流水', merge:'合并流水', admin:'待确认操作'};
function agPropDir(it){
  if(it.debit || it.credit)return it.debit?'in':'out';
  return it.direction==='in'?'in':'out';
}
function agPropMoney(it){
  return it.debit || it.credit || (it._dirty ? 0 : it.amount) || 0;
}
function agPropItemsHTML(p, mi, pi){
  const items = p.items || [];
  // 合并卡里的行是「原件」，不允许在卡片上改（要改去日记账里编辑原流水）
  const ed = !!p.editing && p.kind !== 'merge';
  const cell = (k, it, i, cls, type) => {
    const v = k === 'amount' ? agPropMoney(it).toFixed(2) : (it[k] ?? '');
    return `<input class="ag-pe ${cls||''}" type="${type||'text'}"
      data-mi="${mi}" data-pi="${pi}" data-i="${i}" data-k="${k}"
      value="${esc(String(v))}">`;
  };
  const ex = !!p.expanded;              // 展开后显示不截断的完整字段
  const detailOf = (it) => {
    const parts = [];
    const add = (k, v) => {
      if(v === undefined || v === null) return;
      const s = String(v).trim();
      if(s) parts.push(`<span class="ag-dt"><i>${k}</i>${esc(s)}</span>`);
    };
    if(!it.description) add('摘要', it.summary);   // 删除卡的摘要只在详情里
    add('对方', it.party);
    add('账户', it.account_name);
    add('币种', it.currency);
    add('项目', it.project);
    add('备注', it.note);
    add('支票号', it.check_no);
    add('标签', (it.tag_names || []).join('、'));
    if(it.entry_id) add('流水号', '#' + it.entry_id);
    if(it.pending) add('状态', '未兑现 / 未到账');
    return parts.length ? `<div class="ag-dt-box">${parts.join('')}</div>` : '';
  };
  if(p.kind === 'update'){
    // 批量修改：一套值套到多笔，按行列出；单笔微调请去日记账（这里不做行内编辑）
    if(items.length > 1){
      const cut2 = s => { const v = '' + (s || ''); return ex ? v : v.slice(0, 36); };
      return `<div class="ag-bulk">
        <div class="ag-bulk-tip">批量修改 ${items.length} 笔，每笔改成同一套值；要单独调整某一笔请到日记账里改。</div>
        <table class="ag-bulk-tbl"><thead><tr>
          <th>日期</th><th>账户</th><th>摘要</th><th>改动</th>
        </tr></thead><tbody>
        ${items.map(it => `<tr>
          <td class="nowrap">${esc(it.date || '')}</td>
          <td class="nowrap">${esc(it.account_name || '')}</td>
          <td>${esc(cut2(it.summary || it.description || ''))}</td>
          <td class="ag-bulk-chg">${(it.changes || []).map(c =>
            `<span class="ag-chg-i">${esc(c.label)}：<s>${esc(cut2(c.from) || '空')}</s> → <b>${esc(cut2(c.to) || '空')}</b></span>`).join('')}</td>
        </tr>`).join('')}
        </tbody></table></div>`;
    }
    const it = items[0] || {};
    // 老卡片没有整行字段：从 changes 里补一份，保证「改字段」能编辑
    if(it.description === undefined){
      const to = k => ((it.changes || []).find(c => c.field === k) || {}).to;
      it.description = to('description') ?? it.summary ?? '';
      it.party = to('party') ?? '';
      if(!it.date) it.date = to('date') ?? '';
      const amt = it.amount || 0;
      it.debit = it.direction === 'in' ? amt : 0;
      it.credit = it.direction === 'in' ? 0 : amt;
    }
    if(ed && it.after && !it._dirty){
      for(const k of ['date','description','party','debit','credit']){
        if(k in it.after) it[k]=it.after[k];
      }
      it.direction=agPropDir(it);
    }
    const dir = agPropDir(it);
    if(ed){
      return `<div class="ag-prop-tbl"><table><thead><tr>
          <th>日期</th><th>收支</th><th class="num">金额</th><th>摘要 / 对方</th>
        </tr></thead><tbody><tr>
          <td>${cell('date', it, 0, 'dt')}</td>
          <td><select class="ag-pe sel" data-mi="${mi}" data-pi="${pi}" data-i="0" data-k="direction">
            <option value="out"${dir==='out'?' selected':''}>支</option>
            <option value="in"${dir==='in'?' selected':''}>收</option></select></td>
          <td>${cell('amount', it, 0, 'num', 'number')}</td>
          <td class="ag-prop-desc">
            ${cell('description', it, 0, '', 'text')}
            ${cell('party', it, 0, 'sm2', 'text')}
          </td>
        </tr></tbody></table></div>
        <div class="ag-chg-meta">${esc(it.account_name||'')} · ${esc(it.currency||'')} · #${it.entry_id}
          · 改完直接点「确认写入」</div>`;
    }
    const cut = s => {
      const v = '' + (s || '');
      return ex ? v : v.slice(0, 60);
    };
    return `<div class="ag-prop-chg">${(it.changes || []).map(c => `
      <div class="ag-chg">
        <span class="ag-chg-l">${esc(c.label)}</span>
        <span class="ag-chg-f">${esc(cut(c.from) || '—')}</span>
        <span class="ag-chg-a">→</span>
        <span class="ag-chg-t">${esc(cut(c.to))}</span>
      </div>`).join('')}
      <div class="ag-chg-meta">${esc(it.account_name||'')} · ${esc(it.currency||'')}
        · ${esc(it.date||'')} · #${it.entry_id}</div>
      ${ex ? detailOf(it) : ''}</div>`;
  }
  const rows = items.map((it, i) => {
    const dir = agPropDir(it);
    if(ed){
      return `<tr>
        <td><input class="ag-pe dt" data-mi="${mi}" data-pi="${pi}" data-i="${i}" data-k="date" value="${esc(it.date||'')}"></td>
        <td><select class="ag-pe sel" data-mi="${mi}" data-pi="${pi}" data-i="${i}" data-k="direction">
          <option value="out"${dir==='out'?' selected':''}>支</option>
          <option value="in"${dir==='in'?' selected':''}>收</option></select></td>
        <td><input class="ag-pe num" data-mi="${mi}" data-pi="${pi}" data-i="${i}" data-k="amount" value="${agPropMoney(it).toFixed(2)}"></td>
        <td class="ag-prop-desc">
          <input class="ag-pe" data-mi="${mi}" data-pi="${pi}" data-i="${i}" data-k="description" value="${esc(it.description||'')}" placeholder="摘要">
          <input class="ag-pe sm2" data-mi="${mi}" data-pi="${pi}" data-i="${i}" data-k="party" value="${esc(it.party||'')}" placeholder="对方">
        </td>
      </tr>`;
    }
    const desc = it.description || '';
    const main = `<tr>
      <td class="nowrap">${esc(it.date||'')}</td>
      <td class="${dir==='in'?'green':'red'}">${dir==='in'?'收':'支'}</td>
      <td class="num ${dir==='in'?'green':'red'}">${fmt(agPropMoney(it))}</td>
      <td class="ag-prop-desc">
        <div class="ag-prop-d1">${esc(ex ? (desc || '—') : (desc.slice(0,40) || '—'))}</div>
        ${it.party?`<div class="ag-prop-d2">${esc(ex ? it.party : it.party.slice(0,24))}</div>`:''}
      </td>
    </tr>`;
    return main + (ex ? `<tr class="ag-prop-x"><td colspan="4">${detailOf(it)}</td></tr>` : '');
  }).join('');
  const head = '<th>日期</th><th>收支</th><th class="num">金额</th><th>摘要 / 对方</th>';
  const sumIn = items.reduce((s, it) => s + (it.debit || (it.direction==='in' ? it.amount||0 : 0)), 0);
  const sumOut = items.reduce((s, it) => s + (it.credit || (it.direction==='out' ? it.amount||0 : 0)), 0);
  const total = p.kind === 'delete' ? '' : `<div class="ag-prop-sum">
      共 <b>${items.length}</b> 笔 · 收入 <b class="green">${fmt(sumIn)}</b>
      · 支出 <b class="red">${fmt(sumOut)}</b></div>`;
  return `${p.kind==='merge'&&p.impact?`<div class="ag-merge-description">${esc(p.impact)}</div>`:''}<div class="ag-prop-tbl"><table>
      <thead><tr>${head}</tr></thead><tbody>${rows}</tbody></table></div>${total}`;
}
function agAdminCardHTML(p, mi, pi){
  // 管理类高危操作（删公司/账户/标签/定期/盘点单/附件、改期初）
  // 只有用户点这里才真正执行；模型没有别的通路。
  const st = p.status || 'pending';
  const stTxt = ({pending:'待确认', done:'已执行', cancelled:'已取消',
                  failed:'未执行'}[st] || st);
  const head = `<div class="ag-prop-h">
      <span class="ag-prop-ico">${st === 'pending' ? '⚠️' : (st === 'done' ? '✓' : '·')}</span>
      <span class="ag-prop-t">${esc(p.title || AG_PROP_KIND[p.kind] || '待确认操作')}</span>
      <span class="ag-prop-st ${st}">${esc(stTxt)}</span>
    </div>`;
  if(st !== 'pending'){
    const r = p.result || {};
    const line = st === 'done' ? (r.message || '已执行')
      : (st === 'cancelled' ? '已取消，数据没有变化'
        : (r.message || (r.fails || [])[0] || '没有执行'));
    return `<div class="ag-prop ${st} danger">${head}
      <div class="ag-prop-res">${esc(line)}</div></div>`;
  }
  return `<div class="ag-prop danger open">${head}
    <div class="ag-prop-warn">${esc(p.impact || '这是一步会改动系统结构的操作')}</div>
    <label class="ag-prop-ack">
      <input type="checkbox" class="ag-ack" data-mi="${mi}" data-pi="${pi}" ${p.ack?'checked':''}>
      我已核对上面的影响，确认执行</label>
    <div class="ag-prop-f">
      <button class="btn sm danger" data-action="prop-confirm" data-mi="${mi}" data-pi="${pi}"
        ${p.ack ? '' : 'disabled'}>确认执行</button>
      <button class="btn sm" data-action="prop-cancel" data-mi="${mi}" data-pi="${pi}">取消</button>
      <span class="muted small">确认前不会改动数据</span>
    </div></div>`;
}
function agReadReceipt(id){
  return api('/api/agent/peek/entry/'+Number(id)+'?edit=1');
}
// 完整编辑器使用独立加载的流水，保留助手会话和用户原有的日记账筛选。
function agMarkReceipt(id, changes){
  let changed=false;
  for(const m of S.agent.msgs){
    for(const p of m.proposals||[]){
      if(!p.receipt || p.status!=='done')continue;
      const item=p.items.find(it=>it.id===id);
      if(!item)continue;
      Object.assign(item,changes);
      changed=true;
    }
  }
  if(changed){agentSaveMsgs();agentPaint()}
}
async function agReceiptSaved(id){
  try{
    const {item}=await agReadReceipt(id);
    agMarkReceipt(id,{...item,edited:true});
  }catch{
    agMarkReceipt(id,{edited:true,stale:true});
    jfFlash('已保存，卡片未能更新，请查看日记账。',true);
  }
  await agRefreshJournal();
}
function agReceiptHTML(p, mi, pi){
  const rows=p.items||[], r=p.result||{}, undone=p.status==='undone';
  const title=({create:'已记账',import:'已导入',update:'已修改',merge:'已合并'})[p.kind]||'已写入';
  const totals=new Map();
  const items=rows.map(it=>{
    if(it.deleted)return `<div class="ag-receipt-item">#${esc(it.id)} 已删除 · ${esc(it.description||'流水')}</div>`;
    const income=it.direction==='in', cur=it.currency||'';
    const sum=totals.get(cur)||[0,0];
    sum[income?0:1]+=Math.round(it.amount*100);
    totals.set(cur,sum);
    const account=[it.company,it.account_name,it.account_tail&&'尾号 '+it.account_tail].filter(Boolean).join(' · ');
    const detail=[it.description,it.party,it.check_no&&'单据 '+it.check_no].filter(Boolean).join(' · ')||'未填摘要';
    const status=it.pending?(income?'未到账':'未兑现'):'已入账';
    return `<div class="ag-receipt-item">
      <div class="ag-receipt-info">${esc(account)}${it.stale?' · 待刷新':it.edited?' · 已编辑':''}</div>
      <div class="ag-receipt-line"><strong>${esc(detail)}</strong>
        <b class="${income?'green':'red'}">${income?'收入':'支出'} ${esc(cur)} ${fmt(it.amount)}</b></div>
      <div class="ag-receipt-line"><span>${esc(it.date)} · <span class="${it.pending?'ag-unsettled':''}">${status}</span> · #${esc(it.id)}</span>
      </div>
      ${undone?'':`<div class="ag-receipt-ops">
        <button type="button" data-action="receipt-open" data-id="${Number(it.id)}">查看日记账 →</button>
        <button type="button" data-action="receipt-edit" data-id="${Number(it.id)}">编辑流水</button>
      </div>`}
    </div>`;
  }).join('');
  const changed=rows.some(it=>it.edited||it.deleted);
  const subtotal=rows.length>1&&!rows.some(it=>it.stale)?[...totals].map(([cur,[inc,out]])=>
    `<div class="ag-receipt-total">${esc(cur)} · 收入 ${fmt(inc/100)} · 支出 ${fmt(out/100)}</div>`).join(''):'';
  return `<section class="ag-receipt${undone?' undone':''}">
    <header><b>${undone?'已撤销':changed?'流水记录':title} · ${rows.filter(it=>!it.deleted).length} 笔</b><span>${esc(p.at)}</span></header>
    ${undone?'<div class="ag-receipt-total">以下为撤销前的写入记录</div>':''}
    <div class="ag-receipt-list">${items}</div>${subtotal}
    ${!undone&&p.warnings?.length?`<div class="ag-prop-warn">${esc(p.warnings.join('；'))}</div>`:''}
    ${r.failed?`<div class="ag-prop-warn">${r.failed} 笔未写入 · ${esc((r.fails||[]).join('；'))}</div>`:''}
    ${!undone&&!changed&&r.wid?`<footer><button type="button" data-action="prop-undo" data-mi="${mi}" data-pi="${pi}">撤销这次写入</button></footer>`:''}
  </section>`;
}
function agProposalHTML(p, mi, pi){
  if(p.receipt)return agReceiptHTML(p,mi,pi);
  if(p.kind === 'admin') return agAdminCardHTML(p, mi, pi);
  const st = p.status || 'pending';
  const stTxt = (p.replaced && st === 'cancelled') ? '已作废'
    : ({pending:'待确认', done:'已写入', undone:'已撤销',
        cancelled:'已取消', failed:'未写入'}[st] || st);
  const head = `<div class="ag-prop-h" data-action="prop-expand" data-mi="${mi}" data-pi="${pi}"
      title="点击展开完整信息">
      <span class="ag-prop-ico">${st === 'pending' ? (p.danger ? '⚠️' : '📝') : (st === 'done' ? '✓' : '·')}</span>
      <span class="ag-prop-t">${esc(p.title || AG_PROP_KIND[p.kind] || '写入草稿')}</span>
      <span class="ag-prop-x">${p.expanded ? '收起 ⌃' : '详情 ⌄'}</span>
      <span class="ag-prop-st ${st}">${esc(stTxt)}</span>
    </div>`;
  if(st !== 'pending'){
    const r = p.result || {};
    const line = st === 'done'
      ? `已写入 ${r.done || 0} 笔${r.failed ? `，${r.failed} 笔失败` : ''}`
      : st === 'undone' ? '已撤销，数据回到这次写入之前'
      : st === 'failed' ? '没有写入任何记录'
      : (p.replaced ? '已被新的草稿替代，以下面那张卡片为准' : '已取消，账本没有变化');
    return `<div class="ag-prop ${st} ${p.danger?'danger':''}${p.expanded?' open':''}">${head}
      <div class="ag-prop-res">${esc(line)}
        ${(r.fails||[]).length ? `<div class="muted small">${esc((r.fails||[]).slice(0,3).join('；'))}</div>`:''}
      </div>
      ${p.expanded ? agPropItemsHTML(p, mi, pi) : ''}
      ${st === 'done' && r.wid ? `<div class="ag-prop-f">
        <button class="btn sm" data-action="prop-undo" data-mi="${mi}" data-pi="${pi}">撤销这次写入</button>
      </div>` : ''}</div>`;
  }
  const warns = (p.warnings || []).filter(Boolean);
  const warnHTML = warns.length ? `<div class="ag-prop-warn">
      ${warns.slice(0, 5).map(w => `<div>· ${esc(w)}</div>`).join('')}
      ${warns.length > 5 ? `<div class="muted small">还有 ${warns.length - 5} 条提醒</div>` : ''}
    </div>` : '';
  const ack = p.danger ? `<label class="ag-prop-ack">
      <input type="checkbox" class="ag-ack" data-mi="${mi}" data-pi="${pi}" ${p.ack?'checked':''}>
      我已核对，确认删除这几笔</label>` : '';
  const okTxt = p.danger ? `确认删除 ${(p.items||[]).length} 笔` : '确认写入';
  return `<div class="ag-prop ${p.danger?'danger':''}${p.expanded?' open':''}">${head}
    ${warnHTML}
    ${agPropItemsHTML(p, mi, pi)}
    ${ack}
    <div class="ag-prop-f">
      <button class="btn sm primary" data-action="prop-confirm" data-mi="${mi}" data-pi="${pi}"
        ${p.danger && !p.ack ? 'disabled' : ''}>${okTxt}</button>
      ${(p.kind === 'create' || p.kind === 'import' || p.kind === 'update')
        && !(p.kind === 'update' && (p.items || []).length > 1)
        ? `<button class="btn sm" data-action="prop-edit" data-mi="${mi}" data-pi="${pi}">${p.editing?'完成修改':'改字段'}</button>` : ''}
      <button class="btn sm" data-action="prop-cancel" data-mi="${mi}" data-pi="${pi}">取消</button>
      <span class="muted small">确认前不会改动账本</span>
    </div></div>`;
}
function agPropsHTML(m, idx){
  const ps = m.proposals || [];
  if(!ps.length) return '';
  return ps.map((p, pi) => agProposalHTML(p, idx, pi)).join('');
}
/* 流式中的那条消息：局部刷新，不走全量重绘 */
function agentLiveHTML(m){
  const phase = m.steps?.find(s=>s.state==='run')?.label || m.phase || '处理中';
  const body = m.content ? mdToHtml(m.content) : `<div class="ag-progress"><span class="spin"></span>${esc(phase)}…</div>`;
  return `<div class="ag-bubble">${agPlanHTML(m)}${body}${agPropsHTML(m, S.agent.msgs.indexOf(m))}</div>`;
}
function agentPaint(){
  if(agQuotedMessage && !S.agent.msgs?.includes(agQuotedMessage))agQuoteMessage(null);
  const box = $('#agentChat');
  if(!box) return;
  if(!S.agent.msgs.length){
    box.innerHTML = `<div class="ag-empty">
      <div class="ag-empty-ico">${$('#agentFab').innerHTML}</div>
      <div class="ag-empty-t">想查哪笔账？</div>
      <div class="muted">查余额、核对收支，或上传银行流水。</div>
      <div class="ag-examples">${$('#agentQuick').innerHTML}</div></div>`;
  }else{
    box.innerHTML = S.agent.msgs.map((m, i) => m.streaming
      ? `<div class="ag-msg ai" id="agLive">${agentLiveHTML(m)}</div>`
      : agentMsgHTML(m, i)).join('');
  }
  box.scrollTop = box.scrollHeight;
}
function agentSetBusy(v){
  S.agent.busy = v;
  const b = $('#agentSend');
  if(b){
    b.textContent = v ? '■ 停止' : '发送';
    b.classList.toggle('stop', v);
    b.disabled = false;
  }
  const f = $('#agentFile');
  if(f) f.disabled = v;
}
/* ---- 会话 id：服务端靠它记住「已经查过什么」 ---- */
function agentSid(){
  if(!S.agent.sid){
    S.agent.sid = (S.agent.sessions && S.agent.sessions.length)
      ? S.agent.sessions[0].id : agNewId();
  }
  return S.agent.sid;
}
/* ---- 会话历史侧栏 ---- */
function agentPaintSessions(){
  const box = $('#agentSide');
  if(!box) return;
  const ss = S.agent.sessions || [];
  const items = ss.length ? ss.map(s => `
    <div class="ag-side-item ${s.id === S.agent.sid ? 'on' : ''}"
         data-action="agent-switch" data-id="${esc(s.id)}" title="${esc(s.title || '新对话')}">
      <span class="ag-side-t">${esc(s.title || '新对话')}</span>
      <span class="ag-side-time">${agTime(s.ts)}</span>
      <button class="ag-side-x" data-action="agent-del-chat" data-id="${esc(s.id)}"
        title="删除这个对话">✕</button>
    </div>`).join('') : `<div class="ag-side-empty">还没有历史对话。<br>问一句，它就会出现在这里。</div>`;
  box.innerHTML = `
    <div class="ag-side-head">
      <b>历史对话</b>
      <button class="ag-action" data-action="agent-side" title="收起历史对话" aria-label="收起历史对话"><svg class="ag-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="m14 6-6 6 6 6"/></svg><span>返回对话</span></button>
    </div>
    <div class="ag-side-actions">
      <button class="btn sm" data-action="agent-new">＋ 新建对话</button>
      <button class="ag-action" data-action="agent-clear-all" title="清空全部历史对话" aria-label="清空全部历史对话"><svg class="ag-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7"/></svg></button>
    </div>
    <div class="ag-side-list">${items}</div>`;
}
function agentSideToggle(force){
  const dock = $('#agentDock');
  if(!dock) return;
  const open = force === undefined ? !dock.classList.contains('side-open') : !!force;
  dock.classList.toggle('side-open', open);
  $('.agent-head [data-action="agent-side"]').setAttribute('aria-expanded',String(open));
  agentApplyWidth(agentWidth());
  if(dock.classList.contains('open')) agentRelayout();
  try{ localStorage.setItem(AG_SIDE_KEY, open ? '1' : '0'); }catch(e){}
  if(open) agentPaintSessions();
}
function agentNewChat(){
  if(S.agent.busy) agentStop();
  agentSaveMsgs();
  const id = agNewId();
  S.agent.sessions = S.agent.sessions || [];
  S.agent.sessions.unshift({id, title: '新对话', ts: Date.now(), msgs: []});
  S.agent.sid = id;
  S.agent.msgs = [];
  S.agent.atts = [];
  try{ localStorage.setItem(AG_ACTIVE_KEY, id); }catch(e){}
  agentSaveMsgs(); agentPaint(); agentPaintAtts(); agentPaintSessions();
  const ta = $('#agentInput');
  if($('#agentDock').classList.contains('history-only')) agentSideToggle(false);
  if(ta && !agentIsNarrow()) ta.focus();
}
function agentSwitchChat(id){
  // 恢复可见区域后再绘制长对话，才能滚到最新回复。
  if($('#agentDock').classList.contains('history-only')) agentSideToggle(false);
  if(!id || id === S.agent.sid) return;
  if(S.agent.busy) agentStop();
  agentSaveMsgs();
  S.agent.sid = id;
  const cur = (S.agent.sessions || []).find(s => s.id === id);
  S.agent.msgs = cur ? (cur.msgs || []) : [];
  S.agent.atts = [];
  try{ localStorage.setItem(AG_ACTIVE_KEY, id); }catch(e){}
  agentPaint(); agentPaintAtts(); agentPaintSessions();
}
function agentDelChat(id){
  const cur = (S.agent.sessions || []).find(s => s.id === id);
  if(!cur) return;
  if(!confirm(`删除对话「${cur.title || '新对话'}」？只删本地记录，不动账本数据。`)) return;
  if(S.agent.busy && S.agent.sid === id) agentStop();
  S.agent.sessions = (S.agent.sessions || []).filter(s => s.id !== id);
  if(S.agent.sid === id){
    const next = S.agent.sessions[0];
    S.agent.sid = next ? next.id : agNewId();
    if(!next){
      S.agent.sessions.unshift({id: S.agent.sid, title: '新对话', ts: Date.now(), msgs: []});
    }
    S.agent.msgs = (next && next.msgs) ? next.msgs : [];
  }
  agentSaveMsgs(); agentPaint(); agentPaintSessions();
}
function agentClearAll(){
  if(!(S.agent.sessions || []).length) return;
  if(!confirm(`清空全部 ${S.agent.sessions.length} 个历史对话？只删本地记录，不动账本数据。`)) return;
  if(S.agent.busy) agentStop();
  S.agent.sessions = [];
  S.agent.sid = agNewId();
  S.agent.msgs = [];
  agentSaveMsgs(); agentPaint(); agentPaintSessions();
}
function agentRenameChat(id){
  const cur = (S.agent.sessions || []).find(s => s.id === id);
  if(!cur) return;
  const t = prompt('给这个对话起个名字：', cur.title || '新对话');
  if(t === null) return;
  const v = String(t).trim().slice(0, 40);
  if(!v) return;
  cur.title = v;
  try{ localStorage.setItem(AG_SESS_KEY, JSON.stringify(S.agent.sessions)); }catch(e){}
  agentPaintSessions();
}

let agRaf = 0;
/* 流式刷新：每帧最多重绘一次，别让逐字增量把 DOM 打爆 */
function agSchedulePaint(m){
  if(agRaf) return;
  agRaf = requestAnimationFrame(()=>{
    agRaf = 0;
    const box = $('#agLive'), sc = $('#agentChat');
    if(!box || !sc) return;
    const atBottom = sc.scrollHeight - sc.scrollTop - sc.clientHeight < 90;
    box.innerHTML = agentLiveHTML(m);
    if(atBottom) sc.scrollTop = sc.scrollHeight;
  });
}
/* 账本被 AI 改过：稍等一下再重画当前页（一轮里可能连改多笔，别每笔都重画） */
let agRefreshTimer = 0;
async function agRefreshJournal(){
  const host = Assist.parent() || window;
  try{ await host.refreshAfterWrite(); }
  catch{ jfFlash('操作已完成，账页暂未刷新',true); }
}
function agScheduleRefresh(){
  clearTimeout(agRefreshTimer);
  agRefreshTimer = setTimeout(()=>{
    agRefreshTimer = 0;
    if(!S.agent.msgs) return;
    agRefreshJournal();
  }, 500);
}
function agOpenCreatedTicket(m,link){
  if(!jbpTarget(link.target))return;
  clearTimeout(agRefreshTimer);
  m.links=[link,...(m.links||[]).filter(l=>l.target!==link.target)];
  jbpOpenRecord(link.target).catch(()=>jfFlash('票据已创建，请从回答中的链接重新打开',true));
}
function agentOnEvent(m, ev){
  switch(ev.t){
    case 'start': m.model = ev.model; m.vision = !!ev.vision; break;
    case 'route':
      m.route = {mode: ev.mode, label: ev.label, tools: ev.tools || []};
      m.phase = ''; break;
    case 'phase': m.phase = ev.name || ''; break;
    case 'plan': m.plan = {steps:ev.steps, checked:ev.checked}; break;
    case 'text': m.content = (m.content || '') + (ev.d || ''); break;
    case 'flush_think': m.content = ''; break;
    case 'tool': {
      const id = ev.id || ev.name;
      if(ev.state === 'start'){
        m.steps.push({id, name: ev.name, label: ev.label, state: 'run'});
      }else{
        let s = m.steps.find(x => x.id === id && x.state==='run');
        if(!s){ s = {id, name: ev.name, label: ev.label}; m.steps.push(s); }
        s.state = 'end'; s.ms = ev.ms; s.summary = ev.summary; s.ok = ev.ok;
      }
      break;
    }
    case 'evidence': (m.evidence ||= []).push(ev.card); break;
    case 'links': m.links = ev.links || []; m.pushed = !!ev.pushed; break;
    case 'undone':
      for(const msg of S.agent.msgs)for(const p of msg.proposals||[]){
        if(ev.wid&&p.result?.wid===ev.wid)p.status='undone';
      }
      agentSaveMsgs();
      break;
    case 'receipt':
    case 'proposal':
      if(ev.t==='receipt')ev={...ev,proposal:ev.card};
      if(ev.proposal){
        if(m.proposals?.some(p=>p.pid===ev.proposal.pid))break;
        // 新草稿替代了旧的（同一笔再改一次）：把旧卡片标成已作废，免得点错
        const sup = ev.proposal.superseded || [];
        if(sup.length){
          (S.agent.msgs || []).forEach(mm => (mm.proposals || []).forEach(q => {
            if(sup.indexOf(q.pid) >= 0 && q.status === 'pending'){
              q.status = 'cancelled'; q.replaced = true;
            }
          }));
        }
        (m.proposals = m.proposals || []).push(
          Object.assign({status:'pending'}, ev.proposal));
        if(ev.t==='receipt')agentSaveMsgs();
      }
      break;
    case 'usage': m.usage = ev.usage || null; break;
    case 'refresh':
      m.wrote = true;
      if(ev.print_record){
        // 先读完本轮流，再启动编辑器，避免加载请求与尚未结束的响应争用连接。
        m.createdTicket=ev.print_record;
      }else agScheduleRefresh();
      break;
    case 'done':
      m.ms = ev.ms; m.turns = ev.turns; m.model = ev.model || m.model; break;
    case 'error':
      m.error = true;
      m.content = (m.content || '') + (m.content ? '\n\n' : '') + '⚠️ ' + ev.msg;
      break;
  }
  agSchedulePaint(m);
}
/* ---- 写入草稿：确认 / 取消 / 撤销 ---- */
function agProp(mi, pi){
  const m = S.agent.msgs[+mi];
  return m ? (m.proposals || [])[+pi] : null;
}
function agPropEdits(p){
  if(p.kind === 'update'){
    const it = (p.items || [])[0];
    if(!it || !it._dirty) return {};
    const values={date:it.date,amount:agPropMoney(it),direction:agPropDir(it),
                  description:it.description||'',party:it.party||''};
    const fields=it._fields||Object.keys(values);
    return {0:Object.fromEntries(fields.map(k=>[k,values[k]]))};
  }
  if(p.kind !== 'create' && p.kind !== 'import') return {};
  const out = {};
  (p.items || []).forEach((it, i)=>{
    if(!it._dirty) return;
    out[i] = {date: it.date, amount: agPropMoney(it),
              direction: agPropDir(it), party: it.party || '',
              description: it.description || ''};
  });
  return out;
}
async function agPropConfirm(mi, pi){
  const p = agProp(mi, pi);
  if(!p || p.status !== 'pending' || p.busy) return;
  const m=S.agent.msgs[mi];
  if(p.danger && !p.ack){ alert('请先勾选「我已核对」'); return; }
  p.busy = true; agentPaint();
  try{
    const r = await jpost(`/api/agent/proposal/${p.pid}/confirm`,
                          {edits: agPropEdits(p), ack: !!p.ack});
    p.status = r.done ? 'done' : 'failed';
    p.result = {done: r.done, failed: r.failed, fails: r.fails, wid: r.wid,
                message: r.message, print_record:r.print_record};
    if(r.receipt)Object.assign(p,r.receipt);
    if(m.content==='请核对下方草稿后确认。' && !m.proposals.some(x=>x.status==='pending')){
      m.content=r.message;
    }
    p.editing = false;
  }catch(err){
    alert('写入失败：' + err.message);
  }
  p.busy = false;
  if(p.status==='done' && p.result.print_record)agOpenCreatedTicket(m,p.result.print_record);
  agentSaveMsgs(); agentPaint();
  if(p.status==='done' && !p.result.print_record)await agRefreshJournal();
}
async function agPropCancel(mi, pi){
  const p = agProp(mi, pi);
  if(!p || p.status !== 'pending') return;
  try{ await jpost(`/api/agent/proposal/${p.pid}/cancel`, {}); }catch(e){alert(e.message);return}
  p.status = 'cancelled';
  const m=S.agent.msgs[mi];
  if(m.content==='请核对下方草稿后确认。' && !m.proposals.some(x=>x.status==='pending'))m.content='已取消。';
  agentSaveMsgs(); agentPaint();
}
async function agPropUndo(mi, pi){
  const p = agProp(mi, pi);
  if(!p || !p.result || !p.result.wid) return;
  if(!confirm('撤销这次写入？数据会回到写入之前。')) return;
  try{
    await jpost(`/api/agent/undo/${p.result.wid}`, {});
    p.status = 'undone';
    await agRefreshJournal();
  }catch(err){
    alert('撤销失败：' + err.message);
  }
  agentSaveMsgs(); agentPaint();
}
/* 卡片内联编辑：写回模型，不重绘（重绘会打断输入） */
document.addEventListener('input', e=>{
  const el = e.target.closest && e.target.closest('.ag-pe');
  if(!el) return;
  const p = agProp(el.dataset.mi, el.dataset.pi);
  const it = p && (p.items || [])[+el.dataset.i];
  if(!it) return;
  const k = el.dataset.k;
  if(k === 'amount'){
    const amt = Math.abs(parseFloat(String(el.value).replace(/,/g, '')) || 0);
    it.direction=agPropDir(it);
    if(it.direction === 'in'){ it.debit = amt; it.credit = 0; }
    else { it.debit = 0; it.credit = amt; }
  }else if(k === 'direction'){
    const amt = agPropMoney(it);
    it.direction=el.value;
    if(el.value === 'in'){ it.debit = amt; it.credit = 0; }
    else { it.debit = 0; it.credit = amt; }
  }else{
    it[k] = el.value;
  }
  it._dirty = true;
  const fields=it._fields ||= [];
  for(const field of (k==='direction'||k==='amount'?['direction','amount']:[k])){
    if(!fields.includes(field))fields.push(field);
  }
});
document.addEventListener('change', e=>{
  const el = e.target.closest && e.target.closest('.ag-ack');
  if(!el) return;
  const p = agProp(el.dataset.mi, el.dataset.pi);
  if(p) p.ack = el.checked;
  const card = el.closest('.ag-prop');
  const btn = card && card.querySelector('[data-action="prop-confirm"]');
  if(btn) btn.disabled = !el.checked;
});
function agentStop(){
  if(S.agent.abort){
    Assist.stop();
    try{ S.agent.abort.abort(); }catch(e){}
  }
}
function agHistoryText(m){
  if(m.role!=='assistant')return m.content;
  const cards=(m.proposals||[]).filter(p=>p.receipt);
  if(!cards.length)return m.content;
  const records=cards.slice(-10).map(p=>({
    status:p.status, count:p.items.length, wid:p.result?.wid,
    entries:p.items.slice(-12).map(({id,account_id,date,direction,amount,currency,description,pending,edited,deleted,stale})=>
      ({id,account_id,date,direction,amount,currency,description,pending,edited,deleted,stale}))
  }));
  return (m.error?'':m.content)+'\n历史回执（仅作定位，修改前必须重新核实）'+JSON.stringify(records);
}
async function agentSend(text){
  if(S.agent.busy){ agentStop(); return; }
  const input = $('#agentInput');
  const msg = (text !== undefined ? text : (input?.value || '')).trim();
  const atts = (S.agent.atts || []).slice();
  if(!msg && !atts.length) return;
  const quoted=text===undefined && agQuotedMessage && S.agent.msgs.includes(agQuotedMessage) ? agQuotedMessage : null;
  const quote=quoted?agReplyText(quoted).slice(0,1000):'';
  if(!quoted && await Assist.local(msg,atts)) return;
  agQuoteMessage(null);
  if(input) input.value = '';
  slashHide();
  S.agent.atts = []; agentPaintAtts();
  const page = Assist.context();
  const bookingScope = JSON.stringify([page.company,page.account,new Date().toDateString()]);
  const history = S.agent.msgs
    .filter(m => !m.streaming && ((!m.error && m.content) || m.proposals?.some(p=>p.receipt)))
    .slice(-20).map(m => ({role: m.role, content: agHistoryText(m),
      closed: !!(m.wrote || m.proposals?.length),
      boundary: !!(m.atts?.length || m.quote || (m.bookingScope && m.bookingScope!==bookingScope) ||
        (m.ts && new Date(m.ts).toDateString()!==new Date().toDateString()))}));
  // 被引用的内容只放在助手历史中，避免把旧的写入请求当作本轮指令。
  if(quoted && quoted!==S.agent.msgs.at(-1)){
    const ref='引用的历史回答（仅供定位，金额和状态需重新核实）\n'+quote;
    if(history.at(-1)?.role==='assistant')history.at(-1).content=ref+'\n上一条回复\n'+history.at(-1).content;
    else history.push({role:'assistant',content:ref});
  }
  // 本会话传过的附件汇总：历史消息里只有文字，附件正文不会跟着 history 走，
  // 不单独送的话服务端下一轮就不知道有这些文件（用户反馈的「过几轮就忘了附件」）。
  const sessFids = [];
  (S.agent.msgs || []).forEach(m => (m.atts || []).forEach(a => {
    if(a && a.fid && String(a.fid).indexOf('tmp') !== 0) sessFids.push(a.fid);
  }));
  atts.forEach(a => { if(a.fid) sessFids.push(a.fid); });
  const sessionAtts = Array.from(new Set(sessFids)).slice(-20);
  S.agent.msgs.push({role:'user', quote, bookingScope, content: msg || '（见附件）',
                     atts: atts.length ? atts : undefined, ts: Date.now()});
  const live = {role:'assistant', content:'', steps:[], route:null,
                proposals:[], phase:'正在理解问题…', streaming:true, ts: Date.now()};
  S.agent.msgs.push(live);
  const curSess = (S.agent.sessions || []).find(s => s.id === S.agent.sid);
  if(curSess && (!curSess.title || curSess.title === '新对话')){
    curSess.title = agTitle([{role:'user', content: msg || '附件分析'}]);
  }
  agentSaveMsgs(); agentPaint(); agentPaintSessions(); agentSetBusy(true);
  const ctrl = new AbortController();
  S.agent.abort = ctrl;
  const job=Assist.begin(msg,ctrl,atts);
  const t0 = performance.now();
  try{
    const res = await fetch('/api/agent/chat/stream', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        message: msg || '请看我上传的附件，说明关键内容',
        page, history, sid: agentSid(),
        company_id: page.company,
        attachments: atts.map(a => a.fid),
        session_atts: sessionAtts,
      }),
      signal: ctrl.signal,
    });
    if(!res.ok){
      let e = {};
      try{ e = await res.json(); }catch(_){}
      throw new Error(e.error || ('HTTP ' + res.status));
    }
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = '';
    while(true){
      const {value, done} = await reader.read();
      if(done) break;
      buf += dec.decode(value, {stream:true});
      let i;
      while((i = buf.indexOf('\n\n')) >= 0){
        const chunk = buf.slice(0, i);
        buf = buf.slice(i + 2);
        for(const line of chunk.split('\n')){
          if(line.indexOf('data:') !== 0) continue;
          const p = line.slice(5).trim();
          if(!p || p === '[DONE]') continue;
          try{ const ev=JSON.parse(p);agentOnEvent(live,ev);Assist.event(job,ev); }catch(err){}
        }
      }
    }
  }catch(err){
    if(err.name !== 'AbortError'){
      live.error = true;
      live.content = err.message || '请求失败';
    }else{
      live.content = (live.content || '') + '\n\n_（已停止生成）_';
    }
  }
  live.streaming = false;
  live.phase = '';
  if(!live.ms) live.ms = Math.round(performance.now() - t0);
  if(!live.error && !live.content && !live.steps.length){
    live.content = '（没有拿到内容，可以点重新生成或换个模型试试）';
  }
  S.agent.abort = null;
  Assist.end(job,live);
  agentSetBusy(false);
  if(live.createdTicket && S.agent.msgs.includes(live))agOpenCreatedTicket(live,live.createdTicket);
  agentSaveMsgs(); agentPaint(); agentPaintSessions();
}
/* ---- 附件上传 ---- */
function agFileIcon(a){
  if(a.kind === 'image') return `<img src="${esc(a.url || '')}" alt="">`;
  const ico = a.kind === 'sheet' ? '📊' : (a.ext === 'pdf' ? '📕' : '📄');
  return `<span class="ag-att-ico">${ico}</span>`;
}
function agentPaintAtts(){
  const box = $('#agentAtts');
  if(!box) return;
  const list = S.agent.atts || [];
  if(!list.length){ box.innerHTML = ''; box.style.display = 'none'; return; }
  box.style.display = 'flex';
  box.innerHTML = list.map((a, i) => `
    <span class="ag-att ${a.busy ? 'busy' : ''}" title="${esc(a.name || '')}">
      ${agFileIcon(a)}
      <span class="ag-att-n">${esc(a.name || '上传中…')}</span>
      <span class="ag-att-s">${a.busy ? '…' : (a.size ? Math.round(a.size / 1024) + 'KB' : '')}</span>
      <button class="ag-att-x" data-action="agent-att-del" data-i="${i}" title="移除">✕</button>
    </span>`).join('');
}
const AG_ACCEPT = '.png,.jpg,.jpeg,.webp,.gif,.bmp,.csv,.tsv,.txt,.md,.json,' +
                  '.xlsx,.xls,.pdf,.docx';
async function agentUploadFiles(files){
  const arr = Array.from(files || []);
  const room = 6 - (S.agent.atts || []).length;
  if(room <= 0){ alert('一次最多带 6 个附件'); return; }
  for(const f of arr.slice(0, room)){
    if(f.size > 25 * 1024 * 1024){ alert(`${f.name} 超过 25MB，请压缩后再传`); continue; }
    const isImg = (f.type || '').startsWith('image/');
    const tmp = {
      fid: 'tmp' + Date.now() + Math.random().toString(36).slice(2, 6),
      name: f.name || (isImg ? '截图.png' : '文件'),
      size: f.size, kind: isImg ? 'image' : 'doc',
      ext: (f.name || '').split('.').pop().toLowerCase(),
      url: isImg ? URL.createObjectURL(f) : '', busy: true,
    };
    S.agent.atts.push(tmp); agentPaintAtts();
    try{
      const fd = new FormData();
      fd.append('file', f, tmp.name);
      const r = await fetch('/api/agent/upload', {method:'POST', body: fd});
      const d = await r.json();
      if(!d.ok) throw new Error(d.error || '上传失败');
      const keep = tmp.url;
      Object.assign(tmp, d.file, {busy: false});
      if(tmp.kind === 'image') tmp.url = d.file.url || keep;
    }catch(e){
      S.agent.atts = S.agent.atts.filter(x => x !== tmp);
      alert('上传失败：' + e.message);
    }
    agentPaintAtts();
  }
}
function agentBindDrop(){
  const dock = $('#agentDock');
  if(dock){
    let depth = 0;
    const hasFiles = e => !!(e.dataTransfer && Array.from(e.dataTransfer.types || []).includes('Files'));
    dock.addEventListener('dragenter', e => {
      if(!hasFiles(e)) return;
      e.preventDefault(); depth++; dock.classList.add('ag-drop');
    });
    dock.addEventListener('dragover', e => { if(hasFiles(e)) e.preventDefault(); });
    dock.addEventListener('dragleave', () => {
      depth = Math.max(0, depth - 1);
      if(!depth) dock.classList.remove('ag-drop');
    });
    dock.addEventListener('drop', e => {
      e.preventDefault(); depth = 0; dock.classList.remove('ag-drop');
      if(e.dataTransfer && e.dataTransfer.files.length) agentUploadFiles(e.dataTransfer.files);
    });
  }
  const ta = $('#agentInput');
  if(ta){
    ta.addEventListener('paste', e => {
      const items = (e.clipboardData && e.clipboardData.items) || [];
      const files = [];
      for(const it of items){
        if(it.kind === 'file'){
          const f = it.getAsFile();
          if(f) files.push(f);
        }
      }
      if(files.length){
        e.preventDefault();
        agentUploadFiles(files.map((f, i) => {
          if((f.type || '').startsWith('image/') && !/\.[a-z]+$/i.test(f.name || '')){
            try{ return new File([f], `截图-${Date.now()}-${i}.png`, {type: f.type}); }catch(_){ }
          }
          return f;
        }));
      }
    });
  }
  const inp = $('#agentFile');
  if(inp) inp.addEventListener('change', () => {
    if(inp.files && inp.files.length) agentUploadFiles(inp.files);
    inp.value = '';
  });
}
/* ---- 右侧抽屉 ---- */
const AGENT_W_KEY = 'journal_agent_width';
const AGENT_SIZE_KEY = 'journal_agent_size';   /* narrow | wide | full；拖动后变成 custom */
const AGENT_SIZES = { narrow: 380, wide: 560 };
let agentSizeMode = (()=>{ try{ return localStorage.getItem(AGENT_SIZE_KEY) || 'narrow'; }catch(e){ return 'narrow'; } })();
const agentIsNarrow = () => window.innerWidth <= 900;
function agentWidth(){
  const saved = +(localStorage.getItem(AGENT_W_KEY) || 0);
  const vw = window.innerWidth;
  /* 点了「窄/宽」就按档位走；只有自己拖过（custom）才用拖出来的宽度 */
  if(agentSizeMode === 'narrow' || agentSizeMode === 'wide'){
    const maxW = Math.max(300, vw - 420);
    return Math.max(300, Math.min(AGENT_SIZES[agentSizeMode], maxW));
  }
  // 默认宽度随窗口收缩：宽屏 400，中等 360，较窄 320
  const base = (saved >= 300 && saved <= 900) ? saved
             : (vw <= 1180 ? 320 : vw <= 1440 ? 360 : 400);
  // 无论如何给左侧内容留出至少 420px，避免主区被压成细条
  const maxW = Math.max(300, vw - 420);
  return Math.max(300, Math.min(base, maxW));
}
function agentApplyWidth(w){
  const dock=$('#agentDock'), root=document.documentElement;
  const vw=root.clientWidth, standalone=agentIsNarrow() || agentSizeMode==='full' || document.body.classList.contains('soloAgent');
  const history=dock.classList.contains('side-open');
  const reserved=$('#sidebar').offsetWidth+664;
  const single=history && vw < (standalone?680:reserved+550);
  const extra=history&&!single?210:0;
  // 对话和历史共用同一个总宽度，表格、弹窗也按这个数预留空间。
  const chat=Math.max(340,Math.min(Math.round(w),vw-reserved-extra));
  root.style.setProperty('--agent-w', chat+'px');
  root.style.setProperty('--agent-panel', (standalone?vw:chat+extra)+'px');
  dock.classList.toggle('history-only',single);
  $('#agentSide').inert=!history;
  $('.agent-main',dock).inert=single;
}
/* 三档：窄 / 宽 / 整屏。整屏时抽屉盖满窗口，主区不参与挤压 */
function agentSetSize(mode){
  if(mode !== 'narrow' && mode !== 'wide' && mode !== 'full') mode = 'narrow';
  agentSizeMode = mode;
  try{ if(!location.search.includes('agentWindow'))localStorage.setItem(AGENT_SIZE_KEY, mode); }catch(e){}
  document.body.classList.toggle('agent-full', mode === 'full');
  agentApplyWidth(agentWidth());
  agentPaintSize();
  agentRelayout();
}
function agentPaintSize(){
  $$('#agentSize [data-size]').forEach(b => {
    const active=b.dataset.size===agentSizeMode;
    b.classList.toggle('on',active);
    b.setAttribute('aria-pressed',String(active));
  });
}
function agentOpen(){
  Assist.scope();
  const dock = $('#agentDock');
  if(!dock) return;
  document.body.classList.toggle('agent-full', agentSizeMode === 'full');
  agentApplyWidth(agentIsNarrow() ? window.innerWidth : agentWidth());
  agentPaintSize();
  if(dock.classList.contains('history-only')) agentSideToggle(false);
  dock.inert=false;
  dock.classList.add('open');
  dock.setAttribute('aria-hidden', 'false');
  document.body.classList.add('agent-open');
  jrRelayoutForAgent();
  $('#navAgent')?.classList.add('active');
  try{ localStorage.setItem('journal_agent_open', '1'); }catch(e){}
  agentPaint();
  agentPaintSessions();
  setTimeout(()=>{ if(!agentIsNarrow()) $('#agentInput')?.focus(); }, 240);
  agentRelayout();
}
/* 抽屉宽度变化后让主区域重算：图表按新宽度重画，表格列不再被挤住 */
/* 抽屉开合会改日记账的列结构（窄屏把标签/备注折进摘要、宽屏再展开），重绘一次并保住滚动位置 */
function jrRelayoutForAgent(){
  if(S.view !== 'journal') return;
  const w = document.querySelector('.tbl-wrap');
  const st = w ? w.scrollTop : 0, sl = w ? w.scrollLeft : 0;
  try{
    renderJournal().then(()=>{
      const w2 = document.querySelector('.tbl-wrap');
      if(w2){ w2.scrollTop = st; w2.scrollLeft = sl; }
    });
  }catch(e){}
}
function agentRelayout(){
  setTimeout(()=>{ try{ window.dispatchEvent(new Event('resize')); }catch(e){} }, 260);
}
function agentClose(){
  const dock = $('#agentDock');
  if(!dock) return;
  dock.classList.remove('open');
  try{ agentCapClose(); }catch(e){}
  try{ slashHide(); }catch(e){}
  agentRelayout();
  dock.inert=true;
  dock.setAttribute('aria-hidden', 'true');
  document.body.classList.remove('agent-open','agent-full');
  jrRelayoutForAgent();
  $('#navAgent')?.classList.remove('active');
  try{ localStorage.setItem('journal_agent_open', '0'); }catch(e){}
}
/* 页内「问 AI」：把当前这条对象带进对话，人按发送才算数 */
function agentAsk(ctx){
  agentOpen();
  const ta = $('#agentInput');
  if(!ta) return;
  ta.value = ctx || '';
  try{ ta.dispatchEvent(new Event('input')); }catch(e){}
  setTimeout(()=>{ try{ ta.focus(); }catch(e){} }, 260);
}
function agentToggle(){
  const dock = $('#agentDock');
  if(dock && dock.classList.contains('open')) agentClose(); else agentOpen();
}

/* ---------------------------------------------------------------- 能力面板
   🧩 按钮：看已有技能（AI 存下来的流程）+ 管理 MCP 服务器。 */
let AG_CAP = {tab: 'skills', skills: [], mcp: null, loading: false};

async function agentCapOpen(tab){
  AG_CAP.tab = tab || 'skills';
  if(!($('#agentDock') || {}).classList?.contains('open')) agentOpen();
  const box = $('#agentCap');
  if(box){ box.classList.add('show'); box.setAttribute('aria-hidden', 'false'); }
  const body = $('#capBody');
  if(body){ body.classList.add('cap-empty'); body.textContent = '加载中…'; }
  await agentCapRefresh();
}

function agentCapClose(){
  const box = $('#agentCap');
  if(box){ box.classList.remove('show'); box.setAttribute('aria-hidden', 'true'); }
  setTimeout(()=>{ if(!agentIsNarrow()) $('#agentInput')?.focus(); }, 200);
}

function agentCapIsOpen(){
  const box = $('#agentCap');
  return !!(box && box.classList.contains('show'));
}

async function agentCapRefresh(){
  const body = $('#capBody');
  if(!body) return;
  try{
    const [sk, mc] = await Promise.all([
      api('/api/agent/skills').catch(() => ({items: []})),
      api('/api/agent/mcp').catch(() => ({servers: []})),
    ]);
    AG_CAP.skills = sk.items || [];
    AG_CAP.mcp = mc;
  }catch(e){}
  const tab = AG_CAP.tab;
  const ns = AG_CAP.skills.length;
  const nm = (AG_CAP.mcp && AG_CAP.mcp.servers || []).length;
  let html = `<div class="cap-tabs">
    <button class="cap-tab ${tab==='skills'?'on':''}" data-action="cap-tab" data-tab="skills">技能${ns?` · ${ns}`:''}</button>
    <button class="cap-tab ${tab==='mcp'?'on':''}" data-action="cap-tab" data-tab="mcp">MCP${nm?` · ${nm}`:''}</button>
  </div>`;
  html += tab === 'skills' ? capSkillsHTML() : capMcpHTML();
  body.classList.remove('cap-empty');
  body.innerHTML = html;
}

function capSkillsHTML(){
  const items = AG_CAP.skills || [];
  if(!items.length){
    return `<div class="cap-empty">还没有技能。<br>
      在对话里说「以后月末都这样做：先查未兑现、再列待跟进」，<br>
      AI 会把这几步存成技能；也可以直接在输入框打 <b>/</b> 调用。</div>`;
  }
  return items.map(s => {
    const isGuide = s.kind === 'guide';
    const tag = isGuide ? '<span class="ag-kind guide">说明型</span>'
                        : '<span class="ag-kind">流程型</span>';
    const chain = isGuide
      ? (s.scripts || []).map(x => `<span class="cap-step">${esc(x)}</span>`).join('')
      : (s.steps || []).map((st, i) =>
          `<span class="cap-step">${i + 1}. ${esc(st.label || st.tool)}</span>`).join('');
    const del = s.builtin ? ''
      : `<button class="btn sm danger" data-action="cap-skill-del" data-id="${esc(s.id)}">删除</button>`;
    return `<div class="cap-item">
      <div class="cap-h">
        <div style="min-width:0">
          <div class="cap-name">${esc(s.name || s.id)} ${tag}</div>
          <div class="cap-when">/${esc(s.id)} · ${esc(s.when || s.desc || '（没写触发场景）')}</div>
        </div>
        <div class="row" style="gap:6px;flex-wrap:nowrap">
          <button class="btn sm" data-action="cap-skill-use" data-id="${esc(s.id)}">用一下</button>
          ${del}
        </div>
      </div>
      ${chain ? `<div class="cap-steps">${chain}</div>` : ''}
    </div>`;
  }).join('') + `<div class="hint" style="margin-top:6px">
    流程型技能只能按顺序调用已有工具；说明型的脚本只能跑技能目录里自带的文件。
    在输入框打 <b>/</b> 可以直接调用。</div>`;
}

function capMcpHTML(){
  const d = AG_CAP.mcp || {servers: []};
  const list = (d.servers || []).map(s => {
    const ok = s.connected;
    const st = ok ? `<span class="cap-ok">已连接 · ${s.tools.length} 个工具</span>`
      : (s.error ? `<span class="cap-err">未连接：${esc(s.error)}</span>`
        : '<span class="muted small">未连接</span>');
    const tools = ok && s.tools.length
      ? `<div class="cap-steps">${s.tools.map(t =>
          `<span class="cap-step" title="${esc(t.desc || '')}">${esc(t.name)}</span>`).join('')}</div>`
      : '';
    return `<div class="cap-item">
      <div class="cap-h">
        <div>
          <div class="cap-name">${esc(s.name)} ${s.enabled ? '' : '<span class="muted small">（已停用）</span>'}</div>
          <div class="cap-when">${esc(s.command)} ${esc((s.args || []).join(' '))}</div>
        </div>
        <div class="row" style="gap:6px;flex-wrap:nowrap">
          <button class="btn sm" data-action="cap-mcp-connect" data-id="${esc(s.name)}">${ok ? '重连' : '连接'}</button>
          <button class="btn sm danger" data-action="cap-mcp-del" data-id="${esc(s.name)}">删除</button>
        </div>
      </div>
      <div style="margin-top:6px">${st}</div>
      ${tools}
    </div>`;
  }).join('');

  return (list || `<div class="cap-empty">还没配置 MCP 服务器。<br>
      在下面填一个命令就行，例如 <code>npx -y @modelcontextprotocol/server-filesystem C:\\data</code>。</div>`)
    + `<div class="hint" style="margin-top:10px;line-height:1.8">
      MCP 工具会直接作用在外部系统上，本系统无法撤销，也不受「撤销这次」保护。<br>
      只读模式下不会下发给 AI。</div>
    <div class="cap-form">
      <label>名称</label><input class="inp" id="mcpName" placeholder="filesystem">
      <label>命令</label><input class="inp" id="mcpCmd" placeholder="npx">
      <label>参数</label><input class="inp" id="mcpArgs" placeholder="-y @modelcontextprotocol/server-filesystem C:\\data">
      <label>环境变量</label><input class="inp" id="mcpEnv" placeholder="KEY=VALUE，多个用 ; 分隔">
    </div>
    <div class="row" style="margin-top:10px">
      <button class="btn primary" data-action="cap-mcp-save">添加并连接</button>
    </div>`;
}

function capSplitArgs(s){
  const out = [];
  const re = /"([^"]*)"|'([^']*)'|(\S+)/g;
  let m;
  while((m = re.exec(String(s || '')))){
    out.push(m[1] ?? m[2] ?? m[3]);
  }
  return out;
}

/* ---------------------------------------------------------------- 斜杠命令
   输入框打 / 就列出技能，选中后填成「/技能id 」，后面可以接着写一句话。
   后端把 /id 改写成明确指令再交给模型，不维护「当前激活技能」这种隐藏状态。 */
let SL = {open: false, items: [], idx: 0};

async function slashLoad(force){
  if((AG_CAP.skills || []).length && !force) return AG_CAP.skills;
  try{
    const d = await api('/api/agent/skills');
    AG_CAP.skills = d.items || [];
  }catch(e){ AG_CAP.skills = AG_CAP.skills || []; }
  return AG_CAP.skills;
}

function slashQuery(){
  const ta = $('#agentInput');
  const v = ta ? ta.value : '';
  const m = /^\/([A-Za-z0-9_.-]*)$/.exec(v);
  return m ? m[1].toLowerCase() : null;
}

async function slashMaybe(){
  const q = slashQuery();
  const box = $('#agentSlash');
  if(!box) return;
  if(q === null){ slashHide(); return; }
  await slashLoad();
  const items = (AG_CAP.skills || []).filter(s =>
    !q || String(s.id).toLowerCase().includes(q) ||
    String(s.name || '').toLowerCase().includes(q) ||
    String(s.when || '').toLowerCase().includes(q));
  SL.items = items; SL.idx = 0;
  if(!items.length){
    box.innerHTML = `<div class="sl-none">没有匹配的技能。<br>点 🧩 看现有技能，或在对话里让 AI 存一个。</div>`;
    box.hidden = false; SL.open = true; return;
  }
  box.innerHTML = `<div class="sl-h">技能（↑↓ 选择 · Enter 填入 · Esc 收起）</div>` +
    items.slice(0, 20).map((s, i) => `<div class="sl-item${i === 0 ? ' on' : ''}"
        data-action="slash-pick" data-id="${esc(s.id)}">
      <div class="sl-ico">${s.kind === 'guide' ? '📘' : '⚡'}</div>
      <div class="sl-txt">
        <div class="sl-nm">${esc(s.name || s.id)}<span class="sl-id">/${esc(s.id)}</span></div>
        <div class="sl-when">${esc(s.when || s.desc || '')}</div>
      </div>
    </div>`).join('');
  box.hidden = false; SL.open = true;
}

function slashHide(){
  const box = $('#agentSlash');
  if(box){ box.hidden = true; box.innerHTML = ''; }
  SL.open = false; SL.items = []; SL.idx = 0;
}

function slashPick(id){
  const ta = $('#agentInput');
  if(!ta || !id) return;
  ta.value = '/' + id + ' ';
  slashHide();
  ta.focus();
  try{ ta.selectionStart = ta.selectionEnd = ta.value.length; }catch(e){}
}

function slashMove(delta){
  if(!SL.open || !SL.items.length) return;
  SL.idx = (SL.idx + delta + SL.items.length) % SL.items.length;
  const box = $('#agentSlash');
  if(!box) return;
  box.querySelectorAll('.sl-item').forEach((el, i) => el.classList.toggle('on', i === SL.idx));
  const cur = box.querySelectorAll('.sl-item')[SL.idx];
  if(cur && cur.scrollIntoView) cur.scrollIntoView({block: 'nearest'});
}

function btnBusy(el, text){
  if(!el) return;
  el.disabled = true;
  if(text) el.textContent = text;
}

async function agentCapMcpSave(){
  const g = id => ($(id) || {}).value || '';
  const name = g('#mcpName').trim();
  const cmd = g('#mcpCmd').trim();
  if(!name || !cmd){ alert('名称和命令都要填'); return; }
  const args = capSplitArgs(g('#mcpArgs'));
  const env = {};
  g('#mcpEnv').split(/[;\n]/).forEach(line => {
    const i = line.indexOf('=');
    if(i > 0) env[line.slice(0, i).trim()] = line.slice(i + 1).trim();
  });
  const btn = $('[data-action="cap-mcp-save"]');
  if(btn){ btn.disabled = true; btn.textContent = '连接中…'; }
  let d;
  try{
    d = await jpost('/api/agent/mcp', {name, command: cmd, args, env, enabled: true});
  }catch(e){
    d = {ok: false, error: e.message};
  }
  if(!d.ok){
    alert('保存了，但连接失败：\n' + (d.error || '未知错误'));
  }
  await agentCapRefresh();
}


/* ---------------------------------------------------------------- 访问模式
   四档：只读 / 逐条确认 / 自动写入 / 完全访问。
   只有「完全访问」下 AI 才能不经过用户就执行任何操作。
   状态存在服务端 data/agent_perm.json，换浏览器也一致。 */
let AG_MODE = null;
async function agentLoadMode(){
  const sel = $('#agentModeSel');
  if(!sel) return;
  try{
    const r = await fetch('/api/agent/mode');
    const d = await r.json();
    if(d.error) return;
    AG_MODE = d;
    sel.innerHTML = (d.modes || []).map(m =>
      `<option value="${m.id}">${esc(m.label)}</option>`).join('');
    sel.value = d.mode || 'ask';
    agentPaintMode();
  }catch(e){ /* 拉不到就保持默认文案，不打断使用 */ }
}
function agentPaintMode(){
  const sel = $('#agentModeSel');
  if(!sel || !AG_MODE) return;
  const cur = (AG_MODE.modes || []).find(x => x.id === sel.value) || {};
  sel.dataset.mode = sel.value;
  sel.title = 'AI 访问模式：' + (cur.desc || '')
    + '（点这里切换；只有「完全访问」才会不询问你直接执行任何操作）';
}
async function agentSetMode(mode, prev){
  try{
    const r = await fetch('/api/agent/mode', {method:'POST',
      headers:{'Content-Type':'application/json'},
      body: JSON.stringify({mode})});
    const d = await r.json();
    if(d.error){ alert(d.error); if(prev) $('#agentModeSel').value = prev; return; }
    AG_MODE = d;
    agentPaintMode();
  }catch(e){
    alert('切换模式失败：' + e.message);
    if(prev) $('#agentModeSel').value = prev;
    agentPaintMode();
  }
}
function agentBindMode(){
  const sel = $('#agentModeSel');
  if(!sel || sel._bound) return;
  sel._bound = true;
  sel.addEventListener('change', async () => {
    const prev = (AG_MODE && AG_MODE.mode) || 'ask';
    const next = sel.value;
    if(next === 'full' && !confirm(
      '「完全访问」模式下，AI 记账、改账、删除流水、删公司或账户都不会再问你，直接执行。\n\n'
      + '流水类写入还能说「撤销这次」还原，但删公司 / 删账户删掉就没了。\n\n'
      + '确定要开启吗？')){ sel.value = prev; return; }
    await agentSetMode(next, prev);
  });
}

async function initAgentDock(){
  agentBindDrop();
  agentPaintAtts();
  agentPaintSessions();
  try{
    if(localStorage.getItem(AG_SIDE_KEY) === '1') agentSideToggle(true);
  }catch(e){}
  const side = $('#agentSide');
  if(side) side.addEventListener('dblclick', ev => {
    const it = ev.target.closest('.ag-side-item');
    if(it && it.dataset.id) agentRenameChat(it.dataset.id);
  });
  const q = $('#agentQuick');
  const labels=['本月收支合计','各币种可用余额','未兑现与未到账','最近 10 笔流水','最大的 10 笔支出','即将到期的定存'];
  if(q) q.innerHTML = AGENT_QUICK
    .map((t,i)=>`<button class="ag-chip" data-action="agent-chip" data-q="${esc(t)}" title="${esc(t)}">${esc(labels[i]||t)}</button>`).join('');

  const ta = $('#agentInput');
  if(ta){
    ta.addEventListener('keydown', e=>{
      if(SL.open){
        if(e.key === 'ArrowDown'){ e.preventDefault(); slashMove(1); return; }
        if(e.key === 'ArrowUp'){ e.preventDefault(); slashMove(-1); return; }
        if(e.key === 'Tab'){ e.preventDefault();
          if(SL.items[SL.idx]) slashPick(SL.items[SL.idx].id); return; }
        if(e.key === 'Escape'){ e.preventDefault(); slashHide(); return; }
        if(e.key === 'Enter' && !e.shiftKey){
          e.preventDefault();
          if(SL.items[SL.idx]) slashPick(SL.items[SL.idx].id);
          else { slashHide(); agentSend(); }
          return;
        }
      }
      if(e.key==='Enter' && !e.shiftKey){ e.preventDefault(); agentSend(); }
    });
    ta.addEventListener('input', ()=>{
      ta.style.height = 'auto';
      ta.style.height = Math.min(120, ta.scrollHeight) + 'px';
      slashMaybe();
    });
    ta.addEventListener('blur', ()=>{ setTimeout(slashHide, 120); });
  }

  try{
    const cfg = await loadAgentCfg();
    const h = $('#agentModelHint');
    if(h) h.textContent = cfg.model || '未配置模型';
  }catch(e){}

  // 拖动左边缘调整宽度
  const grip = $('#agentGrip'), dock = $('#agentDock');
  if(grip && dock){
    /* 2026-12-07 踩过：用 mousedown/mousemove/mouseup + 监听 window，
       鼠标移到右侧 iframe（票面预览）上松手时，父窗口收不到 mouseup，
       拖动状态一直挂着 —— 表现就是「松了手还在拖，得再点一下左键才停」。
       改成 pointer 事件 + 在 grip 上 setPointerCapture：手指/鼠标被捕获到 grip，
       跨 iframe、出窗口都还能收到 pointerup / pointercancel。 */
    let dragging = false, startX = 0, startW = 0;
    const chatW = () => parseFloat(document.documentElement.style.getPropertyValue('--agent-w'));
    const stopDrag = ()=>{
      if(!dragging) return;
      dragging = false;
      document.body.classList.remove('agent-resizing');
      try{ localStorage.setItem(AGENT_W_KEY, String(Math.round(chatW()))); }catch(e){}
      if(agentSizeMode !== 'custom'){
        agentSizeMode = 'custom';
        try{ localStorage.setItem(AGENT_SIZE_KEY, 'custom'); }catch(e){}
        agentPaintSize();
      }
      agentRelayout();
    };
    grip.addEventListener('pointerdown', ev=>{
      if(agentIsNarrow() || ev.button !== 0) return;
      dragging = true; startX = ev.clientX; startW = chatW();
      document.body.classList.add('agent-resizing');
      try{ grip.setPointerCapture(ev.pointerId); }catch(e){}
      ev.preventDefault();
    });
    grip.addEventListener('pointermove', ev=>{
      if(!dragging) return;
      ev.preventDefault();
      agentApplyWidth(Math.max(340, Math.min(900, startW + (startX - ev.clientX))));
    });
    grip.addEventListener('pointerup', stopDrag);
    grip.addEventListener('pointercancel', stopDrag);
    /* 兜底：指针没被捕获到、或窗口失焦时也要收尾，绝不留一个「还在拖」的状态 */
    window.addEventListener('pointerup', stopDrag);
    window.addEventListener('blur', stopDrag);
    document.addEventListener('visibilitychange', ()=>{ if(document.hidden) stopDrag(); });
  }

  $('.logo button')?.addEventListener('click',()=>{
    if(document.body.classList.contains('agent-open')){
      agentApplyWidth(agentWidth());
      agentRelayout();
    }
  });
  window.addEventListener('resize', ()=>{
    if(document.body.classList.contains('agent-resizing')) return;
    if(agentIsNarrow()) agentApplyWidth(window.innerWidth);
    else if($('#agentDock')?.classList.contains('open')) agentApplyWidth(agentWidth());
    try{
      const w = document.querySelector('.tbl-wrap');
      jrFitWrap(w); jrScrollHint(w);
      /* 主区跨过折叠断点时切换列结构。 */
      if(S.view === 'journal' && jrNarState !== null && jrNarState !== jrNarrow()) jrRelayoutForAgent();
    }catch(e){}
  });

  agentPaint();
  /* 2026-12-07：不再记住「上次开着」。一进来就弹半屏会把主区挤成细条，
     要用就按 Alt+A / 点右下角 / 点页面里的「问 AI」。#agent 深链接仍然直接打开。 */
  try{ localStorage.setItem('journal_agent_open', '0'); }catch(e){}
}

/* ================================================================
   事件委托
================================================================ */
document.addEventListener('click', async e=>{
  const el = e.target.closest('[data-action]');
  if(!el) return;
  const act = el.dataset.action, id = Number(el.dataset.id)||el.dataset.id;
  try{
    switch(act){
      case 'nav': switchView(el.dataset.view); break;
      case 'cash-add':
        if(isAllCo()){ alert('盘点单要归属到某个公司，请先在左上角「当前公司」选择具体公司。'); break; }
        openCashCount(null); break;
      case 'cash-edit': openCashCount(+el.dataset.id); break;
      case 'cash-copy': {
        e.stopPropagation();                     // 别同时触发整行的“查看/编辑”
        await openCashCount(null, +el.dataset.id);
        break;
      }
      case 'cash-export': {
        const id = el.dataset.id;
        if(id){
          location.href = `/api/export/cash-counts?company_id=${S.company}&id=${id}`;
        }else{
          openCashExport();
        }
        break;
      }
      case 'cash-del': {
        e.stopPropagation();
        if(!confirm('确定删除这张盘点单？')) break;
        await jdel('/api/cash/counts/'+el.dataset.id);
        renderCash(); break;
      }
      case 'cash-goto-journal': {
        const a = coAccs().find(x=>x.kind==='cash');
        if(!a){ alert('还没有现金账户'); break; }
        S.jr={accId:a.id,account:null,entries:[],loaded:false,from:'',to:'',preset:'all',q:'',status:'',tagId:''};
        switchView('journal'); break;
      }
      case 'cash-acc-journal': {
        S.jr={accId:+el.dataset.id,account:null,entries:[],loaded:false,from:'',to:'',preset:'all',q:'',status:'',tagId:''};
        switchView('journal'); break;
      }
      case 'master-export': openMasterModal(); break;
      case 'bip-export': openBipModal(); break;
      case 'bip-all': $$('.bip-cb').forEach(cb=>cb.checked=true); break;
      case 'bip-none': $$('.bip-cb').forEach(cb=>cb.checked=false); break;
      case 'bip-go': doBipExport(); break;
      case 'mx-custom': mxSetCustom(true); break;
      case 'mx-period-reset': mxSetCustom(false); break;
      case 'mx-quick': e.preventDefault(); mxQuick(el.dataset.y, el.dataset.p); break;
      case 'mx-all': S.mxOff=[]; S.mxDepOff=[]; mxPaint(); break;
      case 'mx-none': S.mxOff=S.accounts.map(a=>a.id); S.mxDepOff=S.companies.map(c=>c.id); mxPaint(); break;
      case 'mx-go': doMasterExport('excel'); break;
      case 'mx-go-html': doMasterExport('html'); break;
      case 'goto': switchView(el.dataset.view); break;
      case 'modal-close': closeModal(); break;
      case 'peek-journal': {
        const {acc,eid,date}=el.dataset;
        closeModal();
        await Assist.openJournal({account_id:+acc,id:+eid||null,date});
        break;
      }
      case 'agent-toggle': agentToggle(); break;
      case 'agent-size': agentSetSize(el.dataset.size); break;
      case 'agent-ask': agentAsk(el.dataset.ctx || ''); break;
      case 'agent-close': agentClose(); break;
      case 'agent-send': await agentSend(); break;
      case 'agent-chip': $('#agentPrompts').open=false; await agentSend(el.dataset.q); break;
      case 'agent-stop': agentStop(); break;
      case 'agent-pick': { const f = $('#agentFile'); if(f) f.click(); break; }
      case 'agent-side': agentSideToggle(); break;
      case 'agent-new': agentNewChat(); break;
      case 'agent-switch': agentSwitchChat(el.dataset.id); break;
      case 'agent-del-chat':
        e.stopPropagation();
        agentDelChat(el.dataset.id);
        break;
      case 'agent-clear-all': agentClearAll(); break;
      case 'agent-rename': agentRenameChat(el.dataset.id); break;
      case 'agent-att-del': {
        const i = +el.dataset.i;
        S.agent.atts = (S.agent.atts || []).filter((_, k) => k !== i);
        agentPaintAtts(); break;
      }
      case 'agent-link': await agentOpenLink(el.dataset.target); break;
      case 'agent-clear': {
        if(!S.agent.msgs.length) break;
        if(!confirm('清空当前对话记录？（不影响账本数据）')) break;
        S.agent.msgs = [];
        S.agent.atts = [];
        agentSaveMsgs(); agentPaintAtts(); agentPaint(); break;
      }
      case 'agent-settings': agentClose(); switchView('settings'); break;
      case 'agent-capabilities': agentCapOpen(AG_CAP.tab || 'skills'); break;
      case 'cap-close': agentCapClose(); break;
      case 'slash-pick': slashPick(el.dataset.id); break;
      case 'cap-tab':
        AG_CAP.tab = el.dataset.tab || 'skills';
        agentCapRefresh();
        break;
      case 'cap-skill-use': {
        const s = (AG_CAP.skills || []).find(x => x.id === el.dataset.id);
        agentCapClose();
        const inp = $('#agentInput');
        if(inp && s){
          inp.value = '/' + s.id + ' ';
          inp.focus();
          try{ inp.selectionStart = inp.selectionEnd = inp.value.length; }catch(e){}
        }
        break;
      }
      case 'cap-skill-del': {
        const id = el.dataset.id;
        if(!confirm('删除技能「' + id + '」？只删这个流程，不影响账本数据。')) break;
        await jpost(`/api/agent/skills/${encodeURIComponent(id)}/delete`, {});
        await agentCapRefresh();
        break;
      }
      case 'cap-mcp-connect': {
        const nm = el.dataset.id;
        btnBusy(el, '连接中…');
        let d;
        try{ d = await jpost(`/api/agent/mcp/${encodeURIComponent(nm)}/connect`, {}); }
        catch(err){ d = {ok: false, error: err.message}; }
        if(!d.ok) alert('连接失败：\n' + (d.error || '未知错误'));
        await agentCapRefresh();
        break;
      }
      case 'cap-mcp-del': {
        const nm = el.dataset.id;
        if(!confirm(`删除 MCP 服务器「${nm}」？只是不再挂载，不会卸载它本身。`)) break;
        await jdel(`/api/agent/mcp/${encodeURIComponent(nm)}`);
        await agentCapRefresh();
        break;
      }
      case 'cap-mcp-save': agentCapMcpSave(); break;
      case 'prop-expand': {
        const p = agProp(el.dataset.mi, el.dataset.pi);
        if(!p) break;
        p.expanded = !p.expanded;
        // agentPaint 会强制滚到底，这里记住原位置：在底部就跟着到底，翻历史就留在原处
        const box = $('#agentChat');
        const prevTop = box ? box.scrollTop : 0;
        const nearBottom = box && (box.scrollHeight - box.scrollTop - box.clientHeight < 120);
        agentPaint();
        if(box) box.scrollTop = nearBottom ? box.scrollHeight : prevTop;
        break;
      }
      case 'receipt-edit': {
        const {entry}=await agReadReceipt(el.dataset.id);
        if(!accById(entry.account_id))await refreshBootstrap();
        openEntryModal(entry.id,null,entry);
        break;
      }
      case 'receipt-open': {
        if(agRefreshTimer){
          clearTimeout(agRefreshTimer);
          agRefreshTimer=0;
          await agRefreshJournal();
        }
        const {entry}=await api('/api/agent/peek/entry/'+Number(el.dataset.id));
        await Assist.openJournal(entry);
        break;
      }
      case 'prop-confirm': await agPropConfirm(el.dataset.mi, el.dataset.pi); break;
      case 'prop-cancel': await agPropCancel(el.dataset.mi, el.dataset.pi); break;
      case 'prop-undo': await agPropUndo(el.dataset.mi, el.dataset.pi); break;
      case 'prop-edit': {
        const p = agProp(el.dataset.mi, el.dataset.pi);
        if(p){ p.editing = !p.editing; agentPaint(); }
        break;
      }
      case 'agent-follow':
      case 'agent-unquote': {
        agQuoteMessage(act==='agent-follow'?S.agent.msgs[+el.dataset.idx]:null);
        $('#agentInput').focus();
        break;
      }
      case 'agent-copy': {
        const m=S.agent.msgs[+el.dataset.idx];
        if(!m)break;
        try{
          await navigator.clipboard.writeText(agReplyText(m));
          const label=$('span',el);
          label.textContent='已复制';
          el.classList.add('copied');
          setTimeout(()=>{label.textContent='复制';el.classList.remove('copied')},1500);
        }catch{
          const range=document.createRange();
          range.selectNodeContents(el.closest('.ag-answer'));
          const selection=window.getSelection();
          selection.removeAllRanges();selection.addRange(range);
          jfFlash('无法自动复制，已选中回答，请手动复制。',true);
        }
        break;
      }
      case 'agent-retry': {
        const idx = +el.dataset.idx;
        let q = '';
        for(let i = idx - 1; i >= 0; i--){
          if(S.agent.msgs[i]?.role === 'user'){ q = S.agent.msgs[i].content; break; }
        }
        if(!q) break;
        if(idx!==S.agent.msgs.length-1 || S.agent.busy || S.agent.msgs[idx].wrote || S.agent.msgs[idx].proposals?.length)break;
        S.agent.msgs = S.agent.msgs.slice(0, idx-1);
        agentSaveMsgs(); agentPaint();
        await agentSend(q);
        break;
      }
      case 'agent-save': {
        const msg = $('#agTestMsg'); if(msg) msg.textContent = '保存中…';
        try{
          const r = await jpost('/api/agent/config', agentCfgForm());
          S.agent.cfg = null; await loadAgentCfg();
          const m2 = $('#agTestMsg');
          if(m2){ m2.style.color = 'var(--green)'; m2.textContent = '✅ 已保存'; }
        }catch(err){
          const m2 = $('#agTestMsg');
          if(m2){ m2.style.color = 'var(--red)'; m2.textContent = '❌ ' + err.message; }
        }
        break;
      }
      case 'agent-test': {
        const msg = $('#agTestMsg');
        if(msg){ msg.style.color = 'var(--muted)'; msg.textContent = '测试中…'; }
        try{
          const r = await jpost('/api/agent/test', agentCfgForm());
          if(msg){
            msg.style.color = r.ok ? 'var(--green)' : 'var(--red)';
            msg.textContent = r.ok ? `✅ 连接成功（${r.model}）：${r.reply || 'ok'}` : '❌ ' + r.error;
          }
        }catch(err){
          if(msg){ msg.style.color = 'var(--red)'; msg.textContent = '❌ ' + err.message; }
        }
        break;
      }
      case 'habit-del': {
        try{
          await jdel('/api/agent/habits/' + encodeURIComponent(el.dataset.id));
          await mountHabits();
        }catch(err){ alert('忘掉失败：' + err.message); }
        break;
      }
      case 'agent-vision-test': {
        const msg = $('#agVisionMsg');
        if(msg){ msg.style.color = 'var(--muted)'; msg.textContent = '正在发一张测试图…'; }
        const form = agentCfgForm();
        try{
          const r = await jpost('/api/agent/vision-test', form);
          if(msg){
            msg.style.color = r.ok ? 'var(--green)' : 'var(--red)';
            msg.textContent = r.ok
              ? `✅ 能读图（读到 ${r.reply}），已自动开启`
              : `❌ 读图失败：${r.error || ('回的是「' + (r.reply || '空') + '」')}`;
          }
          if(r.ok && $('#agVision')) $('#agVision').checked = true;
        }catch(err){
          if(msg){ msg.style.color = 'var(--red)'; msg.textContent = '❌ ' + err.message; }
        }
        break;
      }
      case 'goto-journal': {
        S.company = accById(+el.dataset.id)?.company_id ?? S.company;
        await refreshBootstrap(); $('#companySelect').value = S.company;
        S.jr={accId:+el.dataset.id,account:null,entries:[],loaded:false,from:'',to:'',preset:'thisMonth',q:'',status:'',tagId:''};
        switchView('journal'); break;
      }
      case 'copy-acct': {
        const no = el.dataset.no || '';
        if(!no) break;
        const ok = await copyText(no);
        const btn = el.classList.contains('jab-copy') ? el : $('#content .jab-copy');
        if(btn){
          const old = btn.textContent;
          btn.textContent = ok ? '✓ 已复制' : '✗ 复制失败，请手动选中';
          setTimeout(()=>{ btn.textContent = old; }, 1400);
        }
        break;
      }
      case 'goto-entry': {
        const accId=+el.dataset.acc;
        S.company = accById(accId)?.company_id ?? S.company;
        await refreshBootstrap(); $('#companySelect').value=S.company;
        S.jr={accId,account:null,entries:[],loaded:false,from:el.dataset.month+'-01',to:monthEndStr(el.dataset.month),preset:'custom',q:'',status:'',tagId:''};
        closeModal(); switchView('journal'); break;
      }
      case 'rem-fold-co': {
        const k = el.dataset.key;
        const nowFold = !remFold.co.has(k);
        if(nowFold) remFold.co.add(k); else remFold.co.delete(k);
        applyRemFold(el, nowFold);
        break;
      }
      case 'rem-fold-grp': {
        const k = el.dataset.key;
        const nowFold = !remFold.grp.has(k);
        if(nowFold) remFold.grp.add(k); else remFold.grp.delete(k);
        applyRemFold(el, nowFold);
        break;
      }
      case 'rem-fold-all': {
        const fold = el.dataset.fold === '1';
        remFold.co.clear(); remFold.grp.clear();
        if(fold){
          for(const c of reminderGroups(activeReminders())){
            remFold.co.add(remCoKey(c));
            for(const g of c.groups) remFold.grp.add(remGrpKey(c, g));
          }
        }
        // 整块重绘；收起后总高度变小，回到顶部更合理
        remScrollTop = 0;
        renderReminderModal(true);
        break;
      }
      case 'note-detail': {
        const r = (S.reminders||[]).find(x=>x.id === +el.dataset.id);
        if(!r) break;
        // 详情会替换掉列表 DOM，先把滚动位置存下来
        const lb = $('#remList');
        if(lb) remScrollTop = lb.scrollTop;
        remDraft = null;
        modalBox.innerHTML = reminderDetailHTML(r);
        bindRemNote(r);
        break;
      }
      case 'rem-tag-toggle': {
        if(!remDraft) break;
        const tid = +el.dataset.id;
        const name = el.dataset.name || el.textContent.replace(/^✓\s*/, '').trim();
        const on = !remDraft.tagIds.has(tid);
        if(on) remDraft.tagIds.add(tid); else remDraft.tagIds.delete(tid);
        // 只改这一个 chip，不重建整块——否则连续点击会点到已被替换的旧节点
        el.classList.toggle('on', on);
        el.textContent = (on ? '✓ ' : '') + name;
        el.dataset.name = name;
        syncRemSaveBtn();
        break;
      }
      case 'rem-tag-new': {
        if(!remDraft) break;
        const name = (prompt('新标签名称（例如：待补发票）') || '').trim();
        if(!name) break;
        if((S.tags||[]).some(t=>t.name === name)){
          const exist = S.tags.find(t=>t.name === name);
          remDraft.tagIds.add(exist.id);
          const box = $('#remTagBox');
          const chip = box && box.querySelector(`.rem-tag[data-id="${exist.id}"]`);
          if(chip && !chip.classList.contains('on')){
            chip.classList.add('on');
            chip.textContent = '✓ ' + exist.name;
          }
          syncRemSaveBtn();
          break;
        }
        try{
          const t = await jpost('/api/tags', {name, color: '#3b82f6'});
          S.tags.push(t);
          remDraft.tagIds.add(t.id);
          const box = $('#remTagBox');
          if(box){
            const empty = box.querySelector('.muted');
            if(empty) empty.remove();
            box.insertAdjacentHTML('beforeend',
              `<span class="tagchip rem-tag on" data-action="rem-tag-toggle"
                data-id="${t.id}" data-name="${esc(t.name)}" style="background:${t.color}"
                >✓ ${esc(t.name)}</span>`);
          }
          syncRemSaveBtn();
        }catch(err){ alert('新建标签失败：'+err.message); }
        break;
      }
      case 'rem-save': {
        const r = (S.reminders||[]).find(x=>x.id === +el.dataset.id);
        if(!r || !remDraft) break;
        el.disabled = true;
        await doRemSave(r);
        break;
      }
      case 'note-close': {
        if(remDraft && remIsDirty() &&
           !confirm('标签或备注的改动还没保存，关闭就丢弃了。\n\n确定关闭？')) break;
        remDraft = null;
        closeModal();
        break;
      }
      case 'note-back': {
        // 有未保存改动时先问一句，避免"改了标签点返回就悄悄丢了"
        if(remDraft && remIsDirty() &&
           !confirm('标签或备注的改动还没保存，返回就丢弃了。\n\n确定不保存就返回？')) break;
        remDraft = null;
        renderReminderModal();
        break;
      }
      case 'note-toggle-pending': {
        const id = +el.dataset.id;
        const next = el.dataset.pending === '1' ? 0 : 1;
        el.disabled = true;
        try{ await jput('/api/entries/'+id+'/pending', {pending: next}); }
        catch(err){ el.disabled = false; alert('修改失败：'+err.message); break; }
        invalidateCaches();     // 待兑付的日期会被后端同步成今天，日记账缓存要作废
        await loadReminders();
        const r = (S.reminders||[]).find(x=>x.id === id);
        if(r){ modalBox.innerHTML = reminderDetailHTML(r); bindRemNote(r); }
        else renderReminderModal();
        break;
      }
      case 'note-goto': {
        const accId = +el.dataset.acc, entryId = +el.dataset.id;
        S.company = (+el.dataset.company) || accById(accId)?.company_id || S.company;
        await refreshBootstrap(); $('#companySelect').value = S.company;
        // 用全部日期确保目标流水可见，然后直接打开编辑弹窗
        S.jr={accId,account:null,entries:[],loaded:false,from:'',to:'',preset:'all',q:'',status:'',tagId:''};
        closeModal(); switchView('journal');
        await renderJournal();
        openEntryModal(entryId);
        break;
      }
      case 'planner': await openPlanner(+el.dataset.id||S.jr.accId); break;
      case 'jr-month-toggle': jrGroupMonth = !jrGroupMonth; renderJournal(); break;
      case 'jr-fold': {
        const sec = el.dataset.sec;
        if(!sec) break;
        jrFold[sec] = !jrFold[sec];
        toggleJrSec(sec);
        break;
      }
      case 'apick-toggle': jrPickOpen = true; jrPickPinned = true; clearTimeout(jrPickHoverT); paintJrPick(); break;
      case 'apick-co': {
        const co = +el.dataset.co;
        if(jrCollapsedCo.has(co)) jrCollapsedCo.delete(co); else jrCollapsedCo.add(co);
        paintJrPick();
        break;
      }
      case 'apick-kind': {
        const ck = el.dataset.key;
        if(jrCollapsedKind.has(ck)) jrCollapsedKind.delete(ck); else jrCollapsedKind.add(ck);
        paintJrPick();
        break;
      }
      case 'dash-kind': {
        const ck = el.dataset.key;
        if(dashCollapsedKind.has(ck)) dashCollapsedKind.delete(ck); else dashCollapsedKind.add(ck);
        renderDashboard();
        break;
      }
      case 'apick-pick': {
        const aid = +el.dataset.id;
        if(!aid) break;
        Desk.depart('journal');
        S.jr.accId = aid;
        S.jr.account = null;
        S.jr.entries = [];
        S.jr.loaded = false;
        jrPickOpen = false;
        jrPickPinned = false;
        renderJournal();
        break;
      }
      case 'plan-sel': {
        const v = el.dataset.v==='all';
        $$('#modalBox [data-change="plan-check"]').forEach(cb=>cb.checked=v);
        const acc=accById(S.jr.accId);
        const pend=S.jr.entries.filter(x=>x.pending);
        const book=S.jr.entries.length?S.jr.entries[S.jr.entries.length-1]._bal:acc.opening;
        recalcPlan(book+pend.reduce((s,x)=>s+x.credit-x.debit,0));
        break;
      }
      case 'entry-add': tmpTags.clear(); openEntryModal(null); break;
      case 'jr-select': {
        jrSelectMode = el.dataset.on === '1';
        jrSelected.clear();
        renderJournal();
        break;
      }
      case 'jr-pick': {
        const sid = +el.dataset.id;
        if(jrSelected.has(sid)) jrSelected.delete(sid); else jrSelected.add(sid);
        renderJournal();
        break;
      }
      case 'jr-merge': openMergeModal(); break;
      case 'mg-ok': {
        const ids = [...jrSelected];
        try{
          await jpost('/api/entries/merge', {
            entry_ids: ids,
            date: $('#mgDate').value,
            description: ($('#mgDesc').value||'').trim(),
          });
          closeModal();
          jrSelectMode = false; jrSelected.clear();
          await reloadJournal();
          loadReminders();
        }catch(err){ alert(err.message); }
        break;
      }
      case 'entry-edit': if(e.target.closest('[data-action]').dataset.action==='entry-edit') openEntryModal(+el.dataset.id); break;
      case 'entry-att': e.stopPropagation(); openEntryModal(+el.dataset.id); break;
      case 'entry-items': {
        e.stopPropagation();
        const eid2 = +el.dataset.id;
        if(jrOpenItems.has(eid2)) jrOpenItems.delete(eid2); else jrOpenItems.add(eid2);
        renderJournal();
        break;
      }
      case 'entry-del': {
        e.stopPropagation();
        const msg = el.dataset.tr
          ? '这是资金调拨流水，删除后另一账户配对的流水也会一起删除。确定继续？'
          : '确定删除这笔流水？其附件也会一并删除。';
        if(!confirm(msg)) break;
        await jdel('/api/entries/'+el.dataset.id);
        const fromReceipt = !!$('#entryForm')?.refreshReceiptFiles;
        closeModal();
        if(fromReceipt){
          agMarkReceipt(+el.dataset.id,{deleted:true});
          await agRefreshJournal();
        }else await reloadJournal();
        loadReminders();
        break;
      }
      case 'tag-toggle': {
        const tid=+el.dataset.id;
        if(tmpTags.has(tid)) tmpTags.delete(tid); else tmpTags.add(tid);
        el.style.opacity = tmpTags.has(tid)?1:.35;
        el.style.outline = tmpTags.has(tid)?'2px solid #0f172a':'';
        break;
      }
      case 'att-del': {
        if(!confirm('删除该附件？')) break;
        await jdel('/api/attachments/'+el.dataset.id);
        if($('#entryForm')?.refreshReceiptFiles){
          await $('#entryForm').refreshReceiptFiles();
          break;
        }
        const eid = Number($('#entryForm')?.dataset.eid);
        const idx = S.jr.entries.findIndex(x=>x.id===eid);
        if(idx>=0){
          S.jr.entries[idx].attachments = S.jr.entries[idx].attachments.filter(a=>a.id!==+el.dataset.id);
          $('#attZone').innerHTML = attZoneHTML(S.jr.entries[idx]);
        }
        break;
      }
      case 'att-open': window.open(`/api/attachments/${el.dataset.id}/file`); break;
      case 'cash-fold-co':
      case 'dep-fold-co': {
        const isCash = act === 'cash-fold-co';
        const set = isCash ? cashFoldCo : depFoldCo;
        const key = +el.dataset.key;
        const folded = !set.has(key);
        if(folded) set.add(key); else set.delete(key);
        toggleCoFold(el, folded, key);
        break;
      }
      case 'dep-add':
        if(isAllCo()){ alert('新增定期存款要归属到某个公司，请先在左上角「当前公司」选择具体公司。'); break; }
        await openDepModal(null); break;
      case 'dep-edit': await openDepModal(+el.dataset.id); break;
      case 'dep-renew': await openDepModal(+el.dataset.id,true); break;
      case 'dep-history': await depHistory(+el.dataset.id); break;
      case 'dep-entry':
        closeModal();
        await Desk.journal(+el.dataset.aid,{id:+el.dataset.id,date:el.dataset.day});
        break;
      case 'dep-del': {
        if(!confirm('删除这笔存单和全部续期历史？已生成的利息流水将保留。')) break;
        await jdel('/api/deposits/'+el.dataset.id+'?version='+el.dataset.version);
        await refreshAfterWrite(); break;
      }
      case 'tag-add': {
        const name=$('#newTagName').value.trim();
        if(!name){ alert('请输入标签名称'); break; }
        await jpost('/api/tags', {name, color:$('#newTagColor').value});
        await refreshBootstrap(); renderTags(); break;
      }
      case 'tag-save': {
        const card = el.closest('.tag-card');
        await jput('/api/tags/'+el.dataset.id, {
          name: $('[data-role="name"]', card).value.trim(),
          color: $('[data-role="color"]', card).value });
        await refreshBootstrap(); renderTags(); break;
      }
      case 'tag-del': {
        if(!confirm('删除标签将同时从所有流水上移除该标记，确定？')) break;
        await jdel('/api/tags/'+el.dataset.id);
        await refreshBootstrap(); renderTags(); loadReminders(); break;
      }
      case 'tag-view': globalSearchByTag(+el.dataset.id); break;
      case 'tag-alert': globalSearchByTag(+el.dataset.id); break;
      case 'files-tab': {
        filesTab = el.dataset.tab || 'party';
        filesQ = '';
        await renderFiles();
        break;
      }
      case 'party-add': {
        const name = $('#newPartyName').value.trim();
        const note = $('#newPartyNote').value.trim();
        if(!name){ alert('请输入对方单位名称'); break; }
        await jpost('/api/parties', {name, note});
        await filesPaint();
        await loadPartyOptions();
        break;
      }
      case 'party-save': {
        const tr = el.closest('tr[data-pid]');
        await jput('/api/parties/'+el.dataset.id, {
          name: $('[data-role="pname"]', tr).value.trim(),
          note: $('[data-role="pnote"]', tr).value.trim() });
        await filesPaint();
        await loadPartyOptions();
        break;
      }
      case 'party-del': {
        if(!confirm('删除这条对方单位档案？流水里已经填过的名字不受影响。')) break;
        await jdel('/api/parties/'+el.dataset.id);
        await filesPaint();
        await loadPartyOptions();
        break;
      }
      case 'payee-add': await openPayeeModal(el.dataset.kind, null); break;
      case 'payee-edit': await openPayeeModal(el.dataset.kind, +el.dataset.id); break;
      case 'payee-del': {
        if(!confirm('删除这条档案？选过它的流水会丢掉档案关联（票面已填的内容仍在模板里）。')) break;
        await jdel('/api/payees/'+el.dataset.id);
        await filesPaint();
        break;
      }
      case 'reminders':
        await loadReminders();
        if(overlay.classList.contains('hidden'))openReminderModal();
        break;
      case 'comp-add': {
        const name = await promptName('新公司名称');
        if(!name) break;
        const created = await jpost('/api/companies', {name});
        await refreshBootstrap();
        S.company = created.id;
        $('#companySelect').value = S.company;
        switchView('orgs'); break;
      }
      case 'comp-rename': {
        const cur = compById(+el.dataset.id);
        const name = await promptName('重命名公司', cur?.name||'');
        if(!name) break;
        await jput('/api/companies/'+el.dataset.id, {name});
        await refreshBootstrap(); renderOrgs(); break;
      }
      case 'comp-del': {
        if(!confirm('删除公司将连同其所有账户、流水、凭证附件一起删除，且不可恢复！确定？')) break;
        await jdel('/api/companies/'+el.dataset.id);
        S.company=null; await refreshBootstrap(); switchView('orgs'); break;
      }
      case 'acc-add': openAccModal(+el.dataset.id, null); break;
      case 'acc-edit': e.stopPropagation(); openAccModal(accById(+el.dataset.id)?.company_id, +el.dataset.id); break;
      case 'acc-del': {
        e.stopPropagation();
        if(!confirm('删除账户将连同其全部流水与附件一起删除，确定？')) break;
        await jdel('/api/accounts/'+el.dataset.id);
        if(S.jr.accId===+el.dataset.id) S.jr={accId:null,account:null,entries:[],loaded:false,from:'',to:'',preset:'thisMonth',q:'',status:'',tagId:''};
        await refreshBootstrap(); renderOrgs(); break;
      }
      case 'rate-add': {
        const cur=$('#newCur').value.trim().toUpperCase(), r=parseFloat($('#newRate').value);
        if(!cur||!(r>0)){ alert('请输入币种和汇率'); break; }
        S.rates[cur]=r;
        await jput('/api/rates', S.rates);
        await refreshBootstrap(); renderSettings(); break;
      }
      case 'rate-save': {
        const out={};
        $$('#rateRows [data-role="rcur"]').forEach((inp,i)=>{
          const cur=inp.value.trim().toUpperCase();
          const v=parseFloat($$('#rateRows [data-role="rval"]')[i].value);
          if(cur&&v>0) out[cur]=v;
        });
        S.rates=out;
        await jput('/api/rates', out);
        alert('汇率已保存'); await refreshBootstrap(); break;
      }
      case 'restore-pick': $('#restoreFile').click(); break;
    }
  }catch(err){ alert(err.message||err); }
});

async function globalSearchByTag(tagId){
  const t = S.tags.find(x=>x.id===tagId);
  const list = await api('/api/search?tag_id='+tagId);
  openModal(modalHead(`🏷️ 标签「${esc(t?.name||'')}」的流水（${list.length} 笔）`)+`
    <div style="max-height:60vh;overflow:auto">
    <table class="tbl"><thead><tr>
      <th>日期</th><th>公司</th><th>账户</th><th>摘要</th>
      <th class="num">收入</th><th class="num">支出</th><th>状态</th></tr></thead><tbody>
    ${list.map(e=>`
      <tr data-action="goto-entry" data-acc="${e.account_id}" data-month="${e.date.slice(0,7)}">
        <td style="white-space:nowrap">${esc(e.date)}</td>
        <td>${esc(e.company_name||'')}</td><td>${esc(e.account_name||'')}</td>
        <td class="desc-cell">${esc(e.description)}</td>
        <td class="num green">${e.debit?fmt(e.debit):''}</td>
        <td class="num red">${e.credit?fmt(e.credit):''}</td>
        <td>${badge(e)}</td></tr>`).join('')
      || '<tr><td colspan="7" class="empty-hint">无</td></tr>'}
    </tbody></table></div>`);
}

document.addEventListener('change', async e=>{
  const el = e.target.closest('[data-change]');
  if(!el) return;
  const act = el.dataset.change;
  if(act==='jr-acc'){
    S.jr={accId:+el.value,account:null,entries:[],loaded:false,from:'',to:'',preset:'thisMonth',q:'',status:'',tagId:''};
    viewStateSave(); renderJournal();
  }
  else if(act==='jr-preset'){
    S.jr.preset=el.value;
    if(el.value!=='custom') [S.jr.from,S.jr.to]=presetRange(el.value);
    viewStateSave(); renderJournal();
  }
  else if(act==='jr-from'){ S.jr.from=el.value; S.jr.preset='custom'; viewStateSave(); renderJournal(); }
  else if(act==='jr-to'){ S.jr.to=el.value; S.jr.preset='custom'; viewStateSave(); renderJournal(); }
  else if(act==='jr-tag'){ S.jr.tagId=el.value; viewStateSave(); renderJournal(); }
  else if(act==='cash-date'){ cashDate = el.value; viewStateSave(); renderCash(); }
  else if(act==='jr-pend-check'){ recalcJournalPend(); }
  else if(act==='jr-pick'){
    const sid = +el.dataset.id;
    if(el.checked) jrSelected.add(sid); else jrSelected.delete(sid);
    renderJournal();
  }
  else if(act==='plan-check'){
    const acc=accById(S.jr.accId);
    const pend=S.jr.entries.filter(x=>x.pending);
    const book=S.jr.entries.length?S.jr.entries[S.jr.entries.length-1]._bal:acc.opening;
    recalcPlan(book+pend.reduce((s,x)=>s+x.credit-x.debit,0));
  }
});

document.addEventListener('change', async e=>{
  if(e.target.id==='restoreFile' && e.target.files.length){
    const f = e.target.files[0];
    if(!confirm('恢复备份将覆盖当前全部数据，确定继续？')) return;
    const fd = new FormData(); fd.append('file', f);
    const r = await fetch('/api/restore', {method:'POST', body:fd});
    if(r.ok){ alert('恢复成功，页面即将刷新'); location.reload(); }
    else{ let m='恢复失败'; try{ m=(await r.json()).error||m }catch(x){} alert(m); }
  }
});

/* ==================== 票据打印 ====================
   原桌面《打印模板.html》并入。模板 / 票据记录 / 字段坐标存服务端（print_tpl.py），
   这里只管画和改。坐标口径与源工具一致：x/y 单位 mm，**y 是文字基线**，
   top = y - 0.78*size。改成上边界会让所有已校准的位置整体下移。
   金额大写算法必须与 print_tpl.py 的 to_chinese_amount 逐字一致。 */
const P_CN = ['零','壹','贰','叁','肆','伍','陆','柒','捌','玖'];
const P_U1 = ['','拾','佰','仟'];
const P_U2 = ['','万','亿','万亿'];

function pIntCn(num){
  if(num === 0) return '零';
  const groups = []; let n = num;
  while(n > 0){ groups.push(n % 10000); n = Math.floor(n/10000); }
  let result = '';
  for(let i = groups.length - 1; i >= 0; i--){
    const g = groups[i];
    if(g === 0) continue;
    const s = String(g); let gs = ''; let zero = false;
    for(let j = 0; j < s.length; j++){
      const d = +s[j], pos = s.length - 1 - j;
      if(d === 0){ zero = true; }
      else { if(zero && gs) gs += '零'; zero = false; gs += P_CN[d] + P_U1[pos]; }
    }
    if(result && g < 1000) gs = '零' + gs;
    result += gs + (P_U2[i] || '');
  }
  return result;
}
function pWords(v){
  const s = String(v ?? '').replace(/[^0-9.]/g, '');
  if(!s) return '';
  const n = parseFloat(s); if(isNaN(n)) return '';
  const total = Math.round(n * 100);
  const yuan = Math.floor(total / 100), jiao = Math.floor(total / 10) % 10, fen = total % 10;
  let out = '';
  if(yuan > 0 || (jiao === 0 && fen === 0)) out += pIntCn(yuan) + '元';
  if(jiao === 0 && fen === 0) out += '整';
  else{
    if(jiao > 0) out += P_CN[jiao] + '角';
    else if(yuan > 0 && fen > 0) out += '零';
    if(fen > 0) out += P_CN[fen] + '分';
    if(fen === 0) out += '整';
  }
  return out;
}
function pFigs(v){
  const s = String(v ?? '').replace(/[^0-9.]/g, '');
  if(!s) return '';
  const n = parseFloat(s); if(isNaN(n)) return '';
  return n.toLocaleString('en-US', {minimumFractionDigits:2, maximumFractionDigits:2});
}
function pDigits(v){
  return String(v ?? '').replace(/[^0-9]/g, '').split('')
    .map(d => P_CN[+d]).join('');
}

const PRINT = { list:[], tpl:null, rec:0, sel:-1, scale:1,
                zoom:'w',           // 'w' 适应宽度（默认）| 'p' 整页 | 数字=固定倍数
                kw:1, kp:1,
                timer:null, saving:false, drag:null, loaded:false };
const P_PXMM = 96 / 25.4;      // 1mm 在 96dpi 下的 CSS 像素数 ≈ 3.7795（别写成 25.4/96，那是 mm/px）

function pAmtSrc(t){
  let fb = null;
  for(const f of (t.fields || [])){
    if(f.autoSrc && !f.auto) return f;
    if(f.autoSrc && !fb) fb = f;
  }
  return fb;
}
/* 实际会印出来的值：派生字段现算，不读库里的旧值 */
function pValues(t, recIdx){
  const rec = t.records[recIdx ?? t.active] || {values:{}};
  const raw = rec.values || {};
  const src = pAmtSrc(t);
  const srcVal = src ? (raw[src.id] ?? src.def ?? '') : '';
  const out = {};
  for(const f of t.fields){
    let v = raw[f.id];
    if(v === undefined || v === null) v = f.def || '';
    if(f.auto === 'words') v = pWords(src ? srcVal : v);
    else if(f.auto === 'figs') v = pFigs(src ? srcVal : v);
    else if(f.auto === 'wordsin') v = pDigits(v);
    out[f.id] = v;
  }
  return out;
}
function pStatus(msg, bad){
  const el = $('#printStatus'); if(!el) return;
  el.textContent = msg || '';
  el.style.color = bad ? 'var(--red)' : 'var(--muted)';
}
function pQueueSave(now){
  clearTimeout(PRINT.timer);
  const run = async () => {
    if(!PRINT.tpl || PRINT.saving) return;
    PRINT.saving = true; pStatus('保存中…');
    try{
      PRINT.tpl.active = PRINT.rec;
      const t = await api('/api/print/templates/' + PRINT.tpl.id, jsonInit('PUT', PRINT.tpl));
      PRINT.tpl = t;
      const d = new Date();
      pStatus('已保存 ' + String(d.getHours()).padStart(2,'0') + ':' + String(d.getMinutes()).padStart(2,'0'));
    }catch(e){ pStatus('保存失败：' + e.message, true); }
    PRINT.saving = false;
  };
  if(now) return run();
  PRINT.timer = setTimeout(run, 600);
}

function pPageSize(t){
  const st = t.settings, rot = st.rot;
  return rot === '0' || rot === '180' ? {pw:st.w, ph:st.h} : {pw:st.h, ph:st.w};
}

/* ---- 画布 ---- */
function pPaintStage(){
  const t = PRINT.tpl; if(!t) return;
  const st = t.settings, rot = st.rot;
  const {pw, ph} = pPageSize(t);
  const page = $('#printPage'), sheet = $('#printSheet');
  if(!page) return;
  page.style.width = pw + 'mm';
  page.style.height = ph + 'mm';
  sheet.style.width = st.w + 'mm';
  sheet.style.height = st.h + 'mm';
  sheet.style.transform = rot === '0' ? 'none'
    : rot === '180' ? `translate(${st.w}mm,${st.h}mm) rotate(180deg)`
    : rot === '90cw' ? `translate(${st.h}mm,0) rotate(90deg)`
    : `translate(0,${st.w}mm) rotate(-90deg)`;

  const bg = $('#printBg');
  if(t.bg){
    const url = '/api/print/bg/' + t.bg.split('/').map(encodeURIComponent).join('/');
    if(bg.getAttribute('data-src') !== url){ bg.src = url; bg.setAttribute('data-src', url); }
    bg.style.display = st.showbg ? '' : 'none';
  }else{
    bg.removeAttribute('src'); bg.style.display = 'none';
  }

  const vals = pValues(t, PRINT.rec);
  const old = [...sheet.querySelectorAll('.pf')];
  old.forEach(n => n.remove());
  t.fields.forEach((f, i) => {
    if(!f.on) return;
    const el = document.createElement('div');
    el.className = 'pf' + (i === PRINT.sel ? ' sel' : '');
    el.dataset.i = i;
    el.textContent = f.kind === 'check' ? (vals[f.id] || '') : (vals[f.id] || '');
    pPlace(el, f, st);
    sheet.appendChild(el);
  });
  const stl = $('#printPageStyle');
  if(stl){ stl.textContent = `@page{size:${pw}mm ${ph}mm;margin:0}`; }
  else{
    // 打印纸张尺寸必须靠 @page 声明，缺了它浏览器按 Letter/A4 出纸，票据必然错位
    const s = document.createElement('style');
    s.id = 'printPageStyle';
    s.textContent = `@page{size:${pw}mm ${ph}mm;margin:0}`;
    document.head.appendChild(s);
  }
  pFit();
}
function pPlace(el, f, st){
  el.style.left = (f.x + (st.offx || 0)) + 'mm';
  el.style.top = ((f.y + (st.offy || 0)) - 0.78 * f.size) + 'mm';
  el.style.fontSize = f.size + 'mm';
}
/* 预览缩放：'w' 适应宽度 / 'p' 整页 / 数字=固定倍数（1 = 实物大小 1:1） */
const P_ZOOM_MIN = 0.15, P_ZOOM_MAX = 4;
function pFit(){
  const wrap = $('.print-stage-wrap'); if(!wrap || !PRINT.tpl) return;
  const {pw, ph} = pPageSize(PRINT.tpl);
  const availW = Math.max(260, wrap.clientWidth - 44);
  const availH = Math.max(280, Math.min(760, (window.innerHeight || 800) - 300));
  PRINT.kw = availW / (pw * P_PXMM);
  PRINT.kp = Math.min(PRINT.kw, availH / (ph * P_PXMM), 1.15);
  let k = typeof PRINT.zoom === 'number' ? PRINT.zoom
        : PRINT.zoom === 'p' ? PRINT.kp
        : Math.min(PRINT.kw, 1.6);                  // 默认适应宽度，最多放大到 1.6 倍免得模糊
  k = Math.max(P_ZOOM_MIN, Math.min(P_ZOOM_MAX, k));
  PRINT.scale = k;
  const stage = $('#printStage'), box = $('#printStageWrap');
  if(stage) stage.style.transform = 'scale(' + k + ')';
  if(box){ box.style.width = (pw * P_PXMM * k) + 'px'; box.style.height = (ph * P_PXMM * k) + 'px'; }
  const pct = $('#printZoomPct');
  if(pct){
    const label = typeof PRINT.zoom === 'number' ? Math.round(k * 100) + '%'
      : (PRINT.zoom === 'p' ? '整页 ' : '适宽 ') + Math.round(k * 100) + '%';
    pct.textContent = label;
    pct.title = '点击回到适应宽度';
  }
  $$('#printZoomBar button[data-d]').forEach(b => {
    const d = b.dataset.d;
    b.classList.toggle('primary', d === PRINT.zoom);
  });
}
function pZoom(d){
  if(!PRINT.tpl) return;
  if(d === 'w' || d === 'p') PRINT.zoom = d;
  else if(d === '100') PRINT.zoom = 1;
  else PRINT.zoom = Math.max(P_ZOOM_MIN, Math.min(P_ZOOM_MAX, (PRINT.scale || 1) * (d === 'in' ? 1.2 : 1 / 1.2)));
  pFit();
}

/* ---- 左侧面板 ---- */
function pPaintSide(){
  const t = PRINT.tpl; if(!t) return;
  const sel = $('#printTplSel');
  if(sel){
    sel.innerHTML = PRINT.list.map(x =>
      `<option value="${x.id}" ${x.id === t.id ? 'selected' : ''}>${esc(x.name)}</option>`).join('');
  }
  const nm = $('#printTplName'); if(nm && document.activeElement !== nm) nm.value = t.name;
  const amtId = (pAmtSrc(t) || {}).id;
  const rs = $('#printRecSel');
  if(rs){
    rs.innerHTML = t.records.map((r, i) => {
      const v = amtId ? String((r.values || {})[amtId] || '').replace(/[^0-9.,]/g, '') : '';
      return `<option value="${i}" ${i === PRINT.rec ? 'selected' : ''}>${esc(r.name)}${v ? '  ·  ' + esc(v) : ''}</option>`;
    }).join('');
  }
  const rn = $('#printRecName');
  if(rn && document.activeElement !== rn) rn.value = t.records[PRINT.rec]?.name || '';
  const st = t.settings;
  const setV = (id, v) => { const el = $('#' + id); if(el && document.activeElement !== el) el.value = v; };
  setV('printW', st.w); setV('printH', st.h); setV('printOffX', st.offx); setV('printOffY', st.offy);
  const rot = $('#printRot'); if(rot) rot.value = st.rot;
  const bgc = $('#printShowBg'); if(bgc) bgc.checked = st.showbg;

  const vals = pValues(t, PRINT.rec);
  const box = $('#printFields');
  if(!box) return;
  box.innerHTML = t.fields.map((f, i) => {
    const typeVal = f.kind === 'check' ? 'check' : f.autoSrc ? 'src'
      : (f.auto === 'words' ? 'words' : f.auto === 'figs' ? 'figs'
      : f.auto === 'wordsin' ? 'wordsin' : 'text');
    const auto = (f.auto === 'words' || f.auto === 'figs');
    const ro = auto ? ' readonly' : '';
    let valCtl;
    if(f.kind === 'check'){
      valCtl = `<label class="plf-chk"><input type="checkbox" data-k="val" data-i="${i}"
        ${vals[f.id] ? 'checked' : ''}> 打勾</label>`;
    }else{
      const shown = f.auto === 'wordsin'
        ? ((t.records[PRINT.rec]?.values || {})[f.id] ?? '')
        : (vals[f.id] || '');
      valCtl = `<input class="inp" data-k="val" data-i="${i}" value="${esc(shown)}"${ro}
        placeholder="${auto ? '自动生成' : '内容'}">`;
    }
    return `<div class="plf${i === PRINT.sel ? ' sel' : ''}" data-i="${i}">
      <div class="plf-top">
        <input type="checkbox" data-k="on" data-i="${i}" ${f.on ? 'checked' : ''} title="显示/隐藏">
        <input class="plf-name" data-k="name" data-i="${i}" value="${esc(f.name)}">
        <button class="btn sm" data-k="fx" data-i="${i}" title="只在画布上选中">◎</button>
      </div>
      <div class="plf-mid">${valCtl}
        <select class="plf-type" data-k="type" data-i="${i}">
          <option value="text">文本</option>
          <option value="check">勾选</option>
          <option value="src">金额来源</option>
          <option value="words">大写(自动)</option>
          <option value="figs">小写(自动)</option>
          <option value="wordsin">数字→大写</option>
        </select>
      </div>
      <div class="plf-xy">
        <label>X<input type="number" step="0.5" data-k="x" data-i="${i}" value="${f.x}"></label>
        <label>Y<input type="number" step="0.5" data-k="y" data-i="${i}" value="${f.y}"></label>
        <label>字号<input type="number" step="0.1" data-k="size" data-i="${i}" value="${f.size}"></label>
        <button class="btn sm danger" data-k="del" data-i="${i}" title="删除字段">×</button>
      </div>
    </div>`;
  }).join('') || '<div class="muted small" style="padding:10px 4px">这套模板还没有字段，点下面「+ 字段」添加。</div>';
}

/* ============================================================
   票据打印（2026-12-04 并入桌面版《打印模板》最新版）
   ------------------------------------------------------------
   编辑器整页嵌在 static/print/editor.html：拖拽定位、双击建框、
   多页模板、底图对齐、导出 300dpi PDF 全都在，一行没删。
   外面这层只做「接线」：
     做账 → 打印：选一条流水 → 按字段 map 填进票面
     打印 → 做账：把票面已填内容读回来 → 落成 / 更新一笔流水
   两边用 postMessage 说话（协议见 editor.html 里的 jb-bridge.js）。
   ============================================================ */
const JBP = {
  ready:false, state:null, target:null, entries:[], q:'', accId:'',
  tpls:[], tplId:'',   /* 模板清单与「当前票面正在用哪套」（自动挑的也会写进来，只用于显示） */
  tplPin:(()=>{ try{ return localStorage.getItem('jbPrintTplPin') || ''; }catch(_){ return ''; } })(),
                        /* 人在「② 选模板」下拉里明确指定的模板；空 = 每笔流水各自自动挑。
                          2026-12-07 踩过：自动挑的结果写回 tplId 又被当成「人指定」，
                          结果第一笔挑了香港支票，后面点 MOP 流水也全在 HKD 上出票。 */
  useAI:true,          /* 填字段/判账户都让模型参与；关掉就是纯规则 */
  dir:'out',           /* 候选流水方向：out=只看支出（默认，票据都是付款）/ in / all */
  from:'', to:'',      /* 候选流水日期范围（yyyy-mm-dd，空=不限） */
  src:null,            /* 当前票据是从哪条流水带过来的（有值就是「更新」，无值就是「新建」） */
  draft:null,          /* 写回区正在编辑的草稿 */
  unsaved:false,       /* 刚建的那条票据记录还没点「保存」（只活在 iframe 内存里） */
  draftName:'',        /* 未保存记录的名字，用于提示与重名判断 */
  savedAt:'',          /* 上一次保存成功的时间 HH:MM */
  fold:false, busy:false, jobs:0, why:'',
  /* 左侧页签：print=打印票据（选流水→选模板→出票），book=上传流水（票面→AI 判断→上传）。
     两件事不塞在同一页里，2026-12-07 用户要求拆开。 */
  tab: (()=>{ try{ return localStorage.getItem('jbPrintTab') === 'book' ? 'book' : 'print'; }catch(_){ return 'print'; } })(),
  uploads:[],           /* 从票面上传过的流水记录（服务端 print_uploads） */
  upTok:0,              /* 上传记录列表的请求令牌，避免慢请求盖掉新结果 */
  blanked:false,        /* 本次会话是否已经把票面清成空白（没选流水时底图应为空） */
  blanking:false,       /* 正在自动开空白票，回执不写过程记录 */
  log:[]               /* 过程记录：点了什么、AI 挑了哪套、填了几栏、哪里失败——都留在面板上 */
};

/* 字段没标 map 时按名字猜（和服务端 print_ai.py、编辑器 jb-bridge.js 同一套，改要三处一起改）。
   顺序即优先级；'-' 是显式「这栏不联动」，空串才是「没标过、可以猜」。 */
const JBP_RULES = [
  [/^\s*(存根|支票|票據)?[·.\s]*(日期|date|日)\s*$/i, 'date'],
  [/[年份]\s*$/, 'year'],
  [/月份?\s*$/, 'month'],
  [/^(支票|票據)?\s*[·.\s]*號碼|支票號|支票号|check\s*no|票號/i, 'checkno'],
  [/收款人?賬號|收款人账号|收款賬號|account\s*no/i, 'account'],
  [/賬號|账号|a\/c/i, '-'],
  [/地址|address|城市|國家|国家|country|swift|清算|代理行/i, '-'],
  [/收款人姓名|收款單位|收款单位|收款人\s*$|收款人[^賬账]/, 'party'],
  [/收款銀行|收款银行|銀行名稱|银行名称|開戶行|开户行|bank\s*name|^bank$/i, 'bank'],
  [/附言|用途|摘要|理由|事由|note|desc|memo|msg/i, 'desc'],
  [/幣別|币别|貨幣|货币|ccy|currency/i, 'ccy'],
  [/項目|项目|project|部門|部门/i, 'project'],
  [/金額|金额|amount/i, 'amount']
];
function jbpMapOf(f){
  if(f.map === '-') return '';
  if(f.map) return f.map;
  if(f.auto === 'words') return 'words';
  if(f.auto === 'figs') return 'figs';
  if(f.kind === 'check') return '';
  const nm = String(f.name || '');
  for(const [re, m] of JBP_RULES) if(re.test(nm)) return m === '-' ? '' : m;
  return '';
}
/* "2026/11/11" / "2026年11月11日" / "2026/1/5" / "20261111" → 2026-11-11
   2026-12-10 修：以前只按「去掉非数字后是 8 位」判断，票面写 2026/10/9
   （个位数月/日，7 位）会解析失败，草稿默默退回今天，上传的日期就不是票面日期。
   这里先按分隔符切年月日，再退回纯数字兜底。 */
function jbpDate(v){
  const raw = String(v ?? '').trim();
  const ok = (y, m, d) => (+y >= 1980 && +y <= 2100 && +m >= 1 && +m <= 12 && +d >= 1 && +d <= 31);
  const pad = n => String(n).padStart(2, '0');
  const m3 = raw.match(/^(\d{4})\s*[\/\-\.年]\s*(\d{1,2})\s*[\/\-\.月]\s*(\d{1,2})/);
  if(m3 && ok(m3[1], m3[2], m3[3]))
    return `${m3[1]}-${pad(m3[2])}-${pad(m3[3])}`;
  const t = raw.replace(/[^0-9]/g, '');
  if(t.length >= 8 && ok(t.slice(0, 4), t.slice(4, 6), t.slice(6, 8)))
    return `${t.slice(0,4)}-${t.slice(4,6)}-${t.slice(6,8)}`;
  if(t.length === 6 && ok('20' + t.slice(0,2), t.slice(2,4), t.slice(4,6)))
    return `20${t.slice(0,2)}-${t.slice(2,4)}-${t.slice(4,6)}`;
  return '';
}
function jbpAmt(v){
  const s = String(v ?? '').replace(/[^0-9.]/g, '');
  const n = parseFloat(s);
  return isNaN(n) ? 0 : Math.round(n * 100) / 100;
}
function jbpTarget(value){
  const m=String(value||'').match(/^#?print[:/]([\w.-]+)[:/](\d+)(?:[:/]([\w-]+))?$/);
  if(!m||!Number.isSafeInteger(+m[2]))return null;
  return {tpl:m[1],rec:+m[2],rid:m[3]||''};
}
async function jbpOpenRecord(value){
  const target=jbpTarget(value);
  if(!target)return;
  const host=Assist.parent();
  if(host){host.focus();return host.jbpOpenRecord(value)}
  if(S.view==='print' && JBP.unsaved){
    Ticket.snapshot();
    if(!confirm('当前票据尚未保存。切换到指定记录？可从「恢复草稿」找回当前票据。'))return;
  }
  if(document.body.classList.contains('soloAgent')){
    document.body.classList.remove('soloAgent');
    history.replaceState(null,'',location.pathname);
  }
  if(document.body.classList.contains('agent-open')&&(agentIsNarrow()||agentSizeMode==='full'))agentClose();
  const hash='#print/'+target.tpl+'/'+target.rec+(target.rid?'/'+target.rid:'');
  history.replaceState(null,'',hash);
  await switchView('print',{nohash:true});
}
function jbpEditorUrl(reload=false){
  const params=new URLSearchParams({v:'3.9.2',...JBP.target});
  if(reload)params.set('t',Date.now());
  return '/print/editor.html?'+params;
}
function jbpSend(msg){
  const f = $('#jbpFrame');
  if(f && f.contentWindow) f.contentWindow.postMessage(msg, '*');
}
/* 面板里的状态条：进度整行显示、错误一直留着直到下次操作（以前挤在标题栏 150px 里被截掉，
   用户根本看不见，表现成「点了没反应」） */
function jbpToast(msg, bad, reload){
  const el = $('#jbpMsg'); if(!el) return;
  clearTimeout(jbpToast._t);
  if(!msg){ el.className = 'jbp-msgbar'; el.innerHTML = ''; return; }
  el.className = 'jbp-msgbar on' + (bad ? ' bad' : '');
  el.innerHTML = `<span>${esc(msg)}</span>` + (reload
    ? '<button class="btn sm" data-act="jbp-reload">重新加载编辑器</button>' : '');
  jbpToast._t = setTimeout(()=>{ if(el) el.className = 'jbp-msgbar'; }, bad ? 25000 : 6000);
}
/* 过程记录：AI 走到哪一步、成功还是失败，都留一行在面板上，
   不用靠一闪而过的提示去猜（用户反馈「点了看不到 AI 过程」就是这个问题） */
function jbpLog(msg, kind){
  const t = new Date();
  const hh = String(t.getHours()).padStart(2, '0');
  const mm = String(t.getMinutes()).padStart(2, '0');
  const ss = String(t.getSeconds()).padStart(2, '0');
  JBP.log.push({ t: `${hh}:${mm}:${ss}`, msg: String(msg || ''), kind: kind || '' });
  if(JBP.log.length > 12) JBP.log.shift();
  jbpPaintLog();
}
function jbpPaintLog(){
  const box = $('#jbpLog'); if(!box) return;
  if(!JBP.log.length){
    box.innerHTML = '<div class="jbp-log-empty">还没有操作。选一条流水，这里会一行行记下 AI 的每一步。</div>';
    return;
  }
  box.innerHTML = JBP.log.map(x =>
    `<div class="jbp-log-l${x.kind ? ' ' + x.kind : ''}"><i>${x.t}</i><span>${esc(x.msg)}</span></div>`
  ).join('');
  box.scrollTop = box.scrollHeight;
}

/* iframe 重载：带时间戳绕开缓存，重载后重新握手 */
function jbpReloadFrame(){
  const f = $('#jbpFrame');
  if(!f) return;
  JBP.ready = false;
  JBP.state = null;
  jbpDot(false);
  const c = $('#jbpConn'); if(c) c.textContent = '重载中…';
  if(JBP.target)f.style.visibility='hidden';
  f.src = jbpEditorUrl(true);
  jbpWatchdog();
}
/* 看门狗：8 秒还没握手，就把「没连上」摆到明面上，并给一键重载 */
function jbpWatchdog(){
  clearTimeout(jbpWatchdog._t);
  jbpWatchdog._t = setTimeout(()=>{
    if(JBP.ready || S.view !== 'print') return;
    jbpDot(false);
    const c = $('#jbpConn'); if(c) c.textContent = '未连接';
    jbpToast('打印编辑器没连上（右侧票面空白）。点「重新加载编辑器」；'
      + '若一直空白，按 F12 看 Console 里的红字发我。', true, true);
  }, 8000);
}

/* 全局只绑一次：编辑器发回来的消息 */
function jbpBindOnce(){
  if(window.__jbpBound) return;
  window.__jbpBound = 1;
  window.addEventListener('message', e => {
    const d = e.data;
    if(!d || typeof d.type !== 'string' || !d.type.startsWith('jb-')) return;
    const f = $('#jbpFrame');
    if(!f || e.source !== f.contentWindow) return;   /* 只认自己那一个 iframe */
    if(JBP.target && (d.type==='jb-open-error'||(d.type==='jb-ready' && d.builtin))){
      clearTimeout(jbpWatchdog._t);
      JBP.ready=false; JBP.state=null;
      const msg=d.message||'指定的票据或模板不存在';
      $('#jbpConn').textContent='未打开票据';
      jbpToast(msg,true,true);
      jbpPaint();
      return;
    }
    if(d.type === 'jb-ready'){
      JBP.ready = true;
      clearTimeout(jbpWatchdog._t);
      jbpDot(true);
      const c = $('#jbpConn');
      if(c) c.textContent = '已连接 · ' + (d.count || 0) + ' 套模板';
      jbpToast('');
      jbpLog(`编辑器就绪 · ${d.count || 0} 套模板` + (d.builtin ? '（用的编辑器内置那几套）' : '，已同步服务端'));
      jbpPaint();
      return;
    }
    if(d.type === 'jb-boot') return;
    if(d.type === 'jb-state'){
      if(JBP.target && !JBP.ready)return;
      if(JBP.target && !JBP.state){
        const {tpl,rec,rid}=JBP.target;
        if(d.state.tplId!==tpl || (rid ? d.state.recId!==rid : d.state.recIdx!==rec)){
          JBP.ready=false;
          jbpToast('打开的票据与指定记录不符，请重新加载',true,true);
          return;
        }
        JBP.tpls=d.state.templates;
        jbpPaintTplSel();
        f.style.visibility='';
      }
      JBP.state = d.state;
      if(S.view === 'print') jbpPaint();
      jbpMaybeBlank();
      return;
    }
    if(d.type === 'jb-filled'){
      if(JBP.blanking){ JBP.blanking = false; return; }   /* 自动开空白票的回执，不打扰人 */
      if(d.ok){
        jbpLog(`票面已填 ${d.applied} 栏` + (d.tplName ? `（${d.tplName}）` : '')
          + (d.missed && d.missed.length ? `，这套模板没有：${d.missed.length} 栏` : ''), 'ok');
        jbpToast(d.ok ? `已填入 ${d.applied} 个字段，看右边票面` : '');
      }else{
        const why = (d.errors || []).join('；') || '没填进去';
        jbpLog('填票失败：' + why, 'bad');
        jbpToast('填票失败：' + why, true);
      }
      return;
    }
    if(d.type === 'jb-draft'){
      /* 草稿状态：新建了一条还没保存的记录 / 被下一次点击丢弃 / 刚保存成功。
         自动开的「空白票据」不算需要提醒的草稿，丢弃时也不写红字。 */
      const blank = (d.name || '') === JBP_BLANK;
      JBP.unsaved = !!d.unsaved && !blank;
      if(d.unsaved && !blank) JBP.draftName = d.name || '';
      if(d.dropped && !blank) jbpLog(`「${d.name || '上一张'}」没保存就丢了（点流水会换新票，记得点保存）`, 'bad');
      if(!d.unsaved && !d.dropped) JBP.draftName = '';
      jbpPaint();
      return;
    }
    if(d.type === 'jb-saved'){
      const b = $('#jbpSaveBtn');
      if(b){ b.disabled = false; b.classList.remove('busy'); }
      if(d.ok){
        if(JBP.unsaved) return;      /* 草稿期在途的旧快照回来了，别把「未保存」说成已保存 */
        JBP.savedAt = d.at || new Date().toTimeString().slice(0,5);
        jbpPaintSave();
        jbpToast('模板已存到服务器 ' + (d.at||''));
      }else{
        jbpToast('模板保存失败：' + (d.error||''), true);
      }
      return;
    }
    if(d.type === 'jb-printing'){ Ticket.begin(d.state);return; }
    if(d.type === 'jb-printed'){
      Ticket.confirmPrint();
      return;
    }
    if(d.type === 'jb-error'){
      jbpLog('编辑器报错：' + (d.message || '未知错误'), 'bad');
      jbpToast(d.message || '编辑器报错', true, true);
    }
  });
}
function jbpDot(on){
  const el = $('#jbpDot');
  if(el){ el.classList.toggle('on', !!on); el.title = on ? '编辑器已连接' : '编辑器未就绪'; }
}

/* ---------- 页面 ---------- */
async function renderPrint(){
  const renderHash=location.hash, target=jbpTarget(renderHash);
  // 定位票据时以编辑器实际导入的清单为准，无需父窗口先串行请求一遍。
  if(!target && !JBP.tpls.length) await jbpLoadTpls();
  if(S.view!=='print'||location.hash!==renderHash)return;
  if(!target && !JBP.src && JBP.tplPin){
    /* 刷新后 tplPin 已从 localStorage 恢复，也要同步到下拉框实际使用的 tplId。 */
    JBP.tplId=JBP.tplPin;
    JBP.why='';
  }
  JBP.ready=false; JBP.state=null; JBP.target=target;
  if(target){
    JBP.aiCtl?.abort();
    JBP.fillTok=(JBP.fillTok||0)+1;
    Object.assign(JBP,{tab:'print',tplId:target.tpl,src:null,srcSnap:null,draft:null,
                       busy:false,blanking:false,why:'打开已保存的票据'});
  }
  /* 进这个视图会重建 iframe（编辑器整页重载），内存里的未保存草稿随之作废，
     状态跟着归零，别让提示条一直挂着「未保存」 */
  JBP.unsaved = false; JBP.draftName = ''; JBP.savedAt = '';
  /* 换了公司之后，原来选中的账户可能已不在范围内，留着会一条都筛不出来 */
  if(JBP.accId && !isAllCo() && accById(+JBP.accId)?.company_id !== S.company) JBP.accId = '';
  $('#content').innerHTML = `
  <div class="jbprint${JBP.fold ? ' fold' : ''}" id="jbprint">
    <aside class="jbp-side" id="jbpSide">
      <div class="jbp-hd">
        <b>票据打印</b>
        <span class="jbp-dot" id="jbpDot" title="编辑器连接状态"></span>
        <span class="jbp-conn" id="jbpConn">连接中…</span>
        <button class="btn sm ghost" data-act="jbp-fold" title="收起侧栏，只看票面">⟨</button>
      </div>
      <div class="jbp-msgbar" id="jbpMsg"></div>

      <div class="jbp-tabs">
        <button type="button" class="jbp-tab${JBP.tab === 'book' ? '' : ' on'}" data-act="jbp-tab" data-tab="print">🖨 打印票据</button>
        <button type="button" class="jbp-tab${JBP.tab === 'book' ? ' on' : ''}" data-act="jbp-tab" data-tab="book">📥 上传流水</button>
      </div>

      <div class="jbp-pane" data-pane="print"${JBP.tab === 'book' ? ' hidden' : ''}>
        <div class="jbp-sec list">
          <div class="jbp-t" title="点一条流水 = 新建一张票据（按摘要命名），原来选中的记录不动；点下面的「保存这张票据」才存进模板">① 选要打印的流水 <span class="muted small" id="jbpCnt"></span></div>
          <div class="jbp-search">
            <input id="jbpQ" class="inp" placeholder="搜收款人 / 摘要 / 支票号" value="${esc(JBP.q)}">
            <div class="jbp-2sel">
              <select id="jbpDir" class="inp" title="候选流水的方向：支票/汇款单都是往外付钱，默认只看支出">
                <option value="out" ${JBP.dir==='out'?'selected':''}>支出（贷方）</option>
                <option value="in" ${JBP.dir==='in'?'selected':''}>收入（借方）</option>
                <option value="all" ${JBP.dir==='all'?'selected':''}>全部方向</option>
              </select>
              <select id="jbpAcc" class="inp">${jbpAccOptions()}</select>
            </div>
            <div class="jbp-daterow">
              <input type="date" id="jbpFrom" class="inp" value="${esc(JBP.from)}" title="起始日期（空=不限）">
              <span class="jbp-dash">~</span>
              <input type="date" id="jbpTo" class="inp" value="${esc(JBP.to)}" title="截止日期（空=不限）">
              <button class="btn sm ghost" data-act="jbp-month" title="只看本月">本月</button>
            </div>
          </div>
          <div class="jbp-list" id="jbpList"><div class="jbp-empty">载入中…</div></div>
        </div>

        <div class="jbp-sec tplsec">
          <div class="jbp-t">② 选模板</div>
          <div class="jbp-tplrow">
            <select id="jbpTpl" class="inp">
              <option value="">（每笔流水各自自动挑）</option>
              ${JBP.tpls.map(t => `<option value="${t.id}" ${t.id===JBP.tplId?'selected':''}>${esc(t.name)}</option>`).join('')}
            </select>
            <label class="jbp-chk" title="关掉就只按字段用途做确定性填充，不调用模型">
              <input type="checkbox" id="jbpAI" ${JBP.useAI?'checked':''}> AI
            </label>
          </div>
          <div class="jbp-why" id="jbpTplWhy"></div>
          <div class="jbp-tplbtns">
            <button type="button" class="btn sm" data-act="jbp-ai-tpl"
                    title="不认系统挑的这套？让 AI 重新挑（会重填一张新票）">🤖 让 AI 重新挑</button>
          </div>
        </div>

        <div class="jbp-sec cursec">
          <div class="jbp-t">③ 当前票据 <span class="muted small" id="jbpWhy"></span></div>
          <div id="jbpCur" class="jbp-cur"></div>
          <button class="btn primary jbp-save" data-act="jbp-save" id="jbpSaveBtn"
                  title="把当前这张票据存进模板（不点保存，刷新就没了）">💾 <span id="jbpSaveTxt">保存这张票据</span></button>
          <div class="jbp-savehint" id="jbpSaveHint"></div>
        </div>
      </div>

      <div class="jbp-pane" data-pane="book"${JBP.tab === 'book' ? '' : ' hidden'}>
        <div class="jbp-sec">
          <div class="jbp-t">上传流水</div>
          <div class="jbp-tip">先在右边把票面填好，再点下面按钮。系统会按<b>历史流水</b>和票面内容匹配账户、收支、摘要，弹窗里确认无误再上传。</div>
          <div id="jbpUpHint" class="jbp-up-hint"></div>
          <button class="btn primary jbp-up-open" data-act="jbp-up-open" id="jbpWriteBtn">📥 上传流水</button>
        </div>
        <div class="jbp-sec upsec">
          <div class="jbp-t">上传记录 <span class="muted small" id="jbpUpCnt"></span>
            <button class="btn sm ghost jbp-up-clearall" data-act="jbp-up-clearall"
                    title="把下面的记录全部清掉（只是不再显示，不动流水）">清除全部</button>
          </div>
          <div id="jbpUpList" class="jbp-uplist"><div class="jbp-empty">载入中…</div></div>
        </div>
      </div>

      <div class="jbp-sec logw">
        <div class="jbp-t">过程记录</div>
        <div id="jbpLog" class="jbp-log"></div>
      </div>
    </aside>

    <div class="jbp-main">
      <iframe id="jbpFrame" class="jbp-frame" src="${esc(jbpEditorUrl())}" ${target?'style="visibility:hidden"':''} title="票据打印编辑器"></iframe>
    </div>
  </div>`;

  jbpBindOnce();
  jbpBindOnce2();
  const f = $('#jbpFrame');
  if(f){
    f.addEventListener('load', () => { setTimeout(() => jbpSend({type:'jb-ask'}), 400); });
  }
  jbpDot(JBP.ready);
  const conn = $('#jbpConn');
  if(conn) conn.textContent = JBP.ready ? '已连接' : '连接中…';
  if(JBP.ready) jbpSend({type:'jb-ask'});
  else jbpWatchdog();
  jbpPaint();
  jbpLoadUploads();
  await jbpLoadList();
  Ticket.mount();
}

/* ---------- 候选流水 ---------- */
/* 账户下拉统一按公司分组：
   - 只看单个公司时平铺（本来就只有一家，再分组是噪音）
   - 全部公司时用 optgroup 分堆，顺序跟侧栏公司列表一致
   - withAll=true 时补一个「全部账户」空项（筛选场景用，记账场景不用） */
function accOptionsByCo(list, curId, withAll){
  const accs = list || (isAllCo() ? S.accounts : S.accounts.filter(a => a.company_id === S.company));
  const cur = String(curId == null ? '' : curId);
  const one = a => `<option value="${a.id}"${String(a.id)===cur?' selected':''}>${esc(a.name)}${a.currency?' · '+esc(a.currency):''}</option>`;
  let h = withAll ? '<option value="">全部账户</option>' : '';
  if(!isAllCo()) return h + accs.map(one).join('');
  const byCo = {};
  accs.forEach(a => { (byCo[a.company_id] = byCo[a.company_id] || []).push(a); });
  Object.keys(byCo).sort((x, y) => coOrder(x) - coOrder(y)).forEach(cid => {
    const co = compById(+cid);
    h += `<optgroup label="${esc(co ? co.name : '其他公司')}（${byCo[cid].length}）">`
      + byCo[cid].map(one).join('') + '</optgroup>';
  });
  return h;
}
/* 公司排序位次：按侧栏公司下拉的顺序，找不到的垫后 */
function coOrder(cid){
  const i = S.companies.findIndex(c => c.id === +cid);
  return i < 0 ? 999 : i;
}
function jbpAccOptions(){
  return accOptionsByCo(null, JBP.accId, true);
}

async function jbpLoadList(){
  const box = $('#jbpList'); if(!box) return;
  /* 请求令牌：改方向/日期/搜索会连发两三个请求，先发的后回来就会把新结果盖掉
     （实测点「本月」后列表里混着区间外的流水）。只认最后一次。 */
  const tok = (JBP.listTok = (JBP.listTok || 0) + 1);
  box.innerHTML = '<div class="jbp-empty">载入中…</div>';
  const qs = new URLSearchParams();
  if(JBP.q) qs.set('q', JBP.q);
  if(JBP.accId) qs.set('account_id', JBP.accId);
  if(!isAllCo()) qs.set('company_id', S.company);
  qs.set('dir', JBP.dir || 'out');
  if(JBP.from) qs.set('from', JBP.from);
  if(JBP.to) qs.set('to', JBP.to);
  qs.set('limit', '120');
  let items = [];
  try{
    const d = await api('/api/print/link/entries?' + qs.toString());
    items = d.items || [];
  }catch(e){
    if(tok !== JBP.listTok) return;
    box.innerHTML = `<div class="jbp-empty">取流水失败：${esc(e.message)}</div>`;
    return;
  }
  if(tok !== JBP.listTok) return;            /* 已经有人发了更新的查询，这份作废 */
  JBP.entries = items;
  const cnt = $('#jbpCnt'); if(cnt) cnt.textContent = items.length + ' 笔';
  if(!items.length){
    box.innerHTML = '<div class="jbp-empty">这个范围里没有流水。<br>换个账户、方向或清空搜索、日期试试。</div>';
    return;
  }
  box.innerHTML = jbpGroupByCo(items).map(g => {
    const head = g.multi
      ? `<div class="jbp-grp"><b>${esc(g.name)}</b><span>${g.items.length} 笔</span></div>`
      : '';
    return head + g.items.map(e => {
      const amt = +e.debit || +e.credit || 0;
      const dir = (+e.debit > 0) ? 'in' : 'out';   /* 借方=收入→in(绿)，贷方=支出→out(红)，与流水表一致 */
      const acc = e.account ? e.account.name : ('账户' + e.account_id);
      const ccy = e.account ? e.account.currency : '';
      const on = JBP.src === e.id ? ' on' : '';
      return `<div class="jbp-item${on}" data-act="jbp-fill" data-id="${e.id}" title="按这条流水填票面">
        <div class="jbp-it1">
          <span class="jbp-date">${esc(e.date)}</span>
          <b class="jbp-amt ${dir}">${esc(ccy)} ${fmt(amt)}</b>
        </div>
        <div class="jbp-it2">${esc(e.party || e.description || '—')}</div>
        <div class="jbp-it3">
          <span>${esc(acc)}</span>
          ${e.check_no ? `<span>· 票号 ${esc(e.check_no)}</span>` : ''}
          ${e.print_job ? `<span class="jbp-tag" title="${esc(e.print_job.tpl_name)} ${esc(e.print_job.printed_at||'')}">已打过</span>` : ''}
          <button class="btn sm ghost jbp-ask" data-act="jbp-ask" title="将这笔流水带入账务助手"
                  data-ctx="${esc(`看看流水 #${e.id}：${e.date} ${e.party || e.description || ''}，${ccy} ${fmt(amt)}`)}">🤖</button>
        </div>
      </div>`;
    }).join('');
  }).join('');
}

/* 流水按公司归堆：一家公司一段，段内保持接口给的日期倒序 */
function jbpGroupByCo(items){
  const all = isAllCo();
  if(!all){
    return [{ cid: S.company, name: coName(), multi: false, items: items }];
  }
  const out = [], at = {};
  items.forEach(e => {
    const cid = e.account ? e.account.company_id : 0;
    if(!(cid in at)){
      at[cid] = out.length;
      const co = compById(cid);
      out.push({ cid: cid, name: co ? co.name : '未归公司', multi: false, items: [] });
    }
    out[at[cid]].items.push(e);
  });
  out.forEach(g => { g.multi = out.length > 1; });
  /* 公司顺序跟侧栏下拉一致，别让当天哪家最新谁就排最前 */
  out.sort((a, b) => coOrder(a.cid) - coOrder(b.cid));
  return out;
}

/* ---------- 上传记录（2026-12-10）----------
   用户要求：能看到从票面上传过哪些流水、传错了能撤回、没问题的能清除。
   列表来自服务端 print_uploads，刷新/换机器都还在。 */
async function jbpLoadUploads(){
  const box = $('#jbpUpList'); if(!box) return;
  const tok = (JBP.upTok = (JBP.upTok || 0) + 1);
  try{
    const d = await api('/api/print/link/uploads?limit=40');
    if(tok !== JBP.upTok) return;
    JBP.uploads = d.items || [];
  }catch(e){
    if(tok !== JBP.upTok) return;
    box.innerHTML = `<div class="jbp-empty">取上传记录失败：${esc(e.message)}</div>`;
    return;
  }
  jbpPaintUploads();
}
function jbpPaintUploads(){
  const box = $('#jbpUpList'); if(!box) return;
  const cnt = $('#jbpUpCnt');
  const items = JBP.uploads || [];
  if(cnt) cnt.textContent = items.length ? items.length + ' 条' : '';
  if(!items.length){
    box.innerHTML = '<div class="jbp-empty">还没有上传记录。<br>在票面上填好、点「上传流水」后，这里会留一条，可撤回或清除。</div>';
    return;
  }
  box.innerHTML = items.map(it => {
    const a = it.after || {};
    const amt = +a.debit || +a.credit || 0;
    const dir = (+a.debit > 0) ? 'in' : 'out';
    const ccy = it.currency || '';
    const t = String(it.created_at || '');
    const when = t.length >= 16 ? t.slice(5, 16) : t;
    const act = it.action === 'update'
      ? '<span class="jbp-up-act up">覆盖</span>'
      : '<span class="jbp-up-act new">新增</span>';
    const state = it.undone
      ? '<span class="jbp-up-done">已撤回</span>'
      : (it.exists ? '' : '<span class="jbp-up-done">流水已不存在</span>');
    const canUndo = !it.undone && it.exists;
    const desc = a.description || a.party || '';
    return `<div class="jbp-up${it.undone ? ' undone' : ''}" data-id="${it.id}">
      <div class="jbp-up1">
        <span class="jbp-up-time">${esc(when)}</span>${act}
        <b class="jbp-amt ${dir}">${esc(ccy)} ${fmt(amt)}</b>
      </div>
      <div class="jbp-up2">${esc(a.date || '')}${desc ? ' · ' + esc(desc) : ''}</div>
      <div class="jbp-up3" title="${esc(it.company_name || '')}">
        ${esc(it.account_name || '')}${a.party && a.description ? ' · ' + esc(a.party) : ''}
        ${it.tpl_name ? ' · ' + esc(it.tpl_name) : ''} ${state}
      </div>
      <div class="jbp-up4">
        ${canUndo ? `<button class="btn sm ghost" data-act="jbp-up-undo" data-id="${it.id}" title="新增的删掉；覆盖的还原成上传前">↩ 撤回</button>` : ''}
        <button class="btn sm ghost" data-act="jbp-up-clear" data-id="${it.id}" title="只是不再显示这条记录，不动流水">清除</button>
      </div>
    </div>`;
  }).join('');
}
async function jbpUpUndo(id){
  const it = (JBP.uploads || []).find(x => x.id === id);
  if(!it) return;
  const what = it.action === 'update'
    ? `把流水 #${it.entry_id} 还原成上传前的样子`
    : `删掉这次上传的流水 #${it.entry_id}`;
  const r = await jbConfirm({
    title: '撤回这次上传',
    html: `<div class="jbc-note">撤回会${esc(what)}。流水删掉后不能恢复，确定吗？</div>`,
    okText: '撤回', danger: true
  });
  if(r.act !== 'ok') return;
  try{
    const d = await jpost(`/api/print/link/uploads/${id}/undo`, {});
    jbpLog(d.deleted ? `已撤回：流水 #${d.entry_id} 已删除`
          : (d.restored ? `已撤回：流水 #${d.entry_id} 已还原` : `已撤回记录 #${id}`), 'ok');
    /* 撤回的正好是当前草稿绑的那一笔：解绑，免得下一次上传又去改一条不存在的流水 */
    if(JBP.src && +JBP.src === +d.entry_id){
      JBP.src = null; JBP.draft = null; JBP.srcSnap = null;
    }
    await refreshAfterWrite();
    if(S.view === 'print'){ await jbpLoadList(); jbpPaint(); }
    jbpLoadUploads();
  }catch(e){
    jbpToast('撤回失败：' + e.message, true);
  }
}
async function jbpUpClear(id){
  try{
    await jdel('/api/print/link/uploads/' + id);
    JBP.uploads = (JBP.uploads || []).filter(x => x.id !== id);
    jbpPaintUploads();
    jbpToast('已清除这条上传记录');
  }catch(e){
    jbpToast('清除失败：' + e.message, true);
  }
}
async function jbpUpClearAll(){
  if(!(JBP.uploads || []).length) return;
  const r = await jbConfirm({
    title: '清除全部上传记录',
    html: '<div class="jbc-note">只是把这边的记录清掉，不动已经上传的流水。确定吗？</div>',
    okText: '清除全部'
  });
  if(r.act !== 'ok') return;
  try{
    await jpost('/api/print/link/uploads/clear', {});
    JBP.uploads = [];
    jbpPaintUploads();
    jbpToast('上传记录已全部清除');
  }catch(e){
    jbpToast('清除失败：' + e.message, true);
  }
}

/* ---------- 上传流水弹窗（2026-12-10 用户要求）----------
   上传页只留一个按钮：点开 = 和日记账「编辑流水」差不多的表单，
   先显示系统按历史匹配出来的值（匹配过程写在上面的状态条），
   人可以逐项改，也可以点「AI 重新匹配」让模型重填。 */
const JBP_BLANK = '空白票据';
/* 没选流水时底图应该是空的：进视图先把当前模板开成一张空白草稿，
   原记录一个字段都不动（草稿期不推服务端），选流水时这张空白草稿会被静默替换。 */
function jbpBlankTicket(){
  const st = JBP.state;
  if(!st || !(st.fields || []).length) return;
  const vals = {};
  st.fields.forEach(f => { vals[f.id] = ''; });
  JBP.blanking = true;
  clearTimeout(jbpBlankTicket._t);
  jbpBlankTicket._t = setTimeout(() => { JBP.blanking = false; }, 4000);
  jbpSend({ type: 'jb-fill', tplId: st.tplId || '', newRecord: JBP_BLANK, values: vals });
}
function jbpMaybeBlank(){
  if(JBP.target || JBP.blanked || JBP.src || !JBP.ready || !JBP.state) return;
  if(!(JBP.state.fields || []).length) return;
  JBP.blanked = true;
  jbpBlankTicket();
}
function jbpTicketPayload(){
  return { fields: (JBP.state && JBP.state.fields ? JBP.state.fields : []).map(f => ({
    name: f.name, map: f.map || jbpMapOf(f), kind: f.kind || '',
    auto: f.auto || '', value: f.value || ''
  })) };
}
function jbpAccBrief(){
  return S.accounts.map(a => ({
    id: a.id, name: a.name,
    company_name: (compById(a.company_id) || {}).name || '',
    currency: a.currency, bank: a.bank || '', kind: a.kind || 'bank'
  }));
}
function jbpUpOpen(){
  if(JBP.busy) return;
  const t = jbpFromTicket();
  if(!t || (!t.amount && !t.party && !t.date)){
    jbpToast('票面还是空的：先在右边把票面填好，再点「上传流水」', true);
    return;
  }
  const accs = coAccs();
  JBP.up = {
    account_id: (accs[0] || S.accounts[0] || {}).id || '', dir: 'out',
    date: t.date || S.today, amount: t.amount || '', party: t.party || '',
    description: t.description || '', check_no: t.check_no || '',
    project: t.project || '', pay_method: '', pending: 0, note: '', tag_ids: [],
    by: '', reason: '', evidence: [], hits: [], ack: false, tok: 0
  };
  jbpUpPaint();
  jbpUpMatch(false);
}
function jbpUpPaint(){
  const u = JBP.up; if(!u) return;
  const accs = coAccs().length ? coAccs() : S.accounts;
  const accHtml = kindGroups(accs).map(g =>
    `<optgroup label="${g.icon} ${g.label}">${g.items.map(a =>
      `<option value="${a.id}" ${+a.id === +u.account_id ? 'selected' : ''}>${esc(a.name)}${a.currency ? ' · ' + esc(a.currency) : ''}</option>`).join('')}</optgroup>`).join('');
  openModal(modalHead('📥 上传流水（从票面）') + `
    <div class="upm">
      <div class="upm-match" id="upMatch"><span class="upm-spin"></span>正在读取票面…</div>
      <div class="form-grid">
        <div class="field full"><label>账户 *<span class="hint" style="font-weight:400">　系统匹配出来的，可以改</span></label>
          <select class="inp" data-up="account_id">${accHtml}</select></div>
        <div class="field"><label>日期 *</label>
          <input class="inp${u.pending ? ' locked' : ''}" type="date" data-up="date"
                 value="${esc(u.pending ? S.today : u.date)}" ${u.pending ? 'disabled' : ''}></div>
        <div class="field"><label>方向 *</label>
          <select class="inp" data-up="dir">
            <option value="out" ${u.dir === 'out' ? 'selected' : ''}>支出（贷方）</option>
            <option value="in" ${u.dir === 'in' ? 'selected' : ''}>收入（借方）</option>
          </select></div>
        <div class="field"><label>金额 *</label>
          <input class="inp" type="number" step="0.01" min="0" data-up="amount" value="${u.amount || ''}"></div>
        <div class="field"><label>支付方式</label>
          <select class="inp" data-up="pay_method">
            <option value="" ${!u.pay_method ? 'selected' : ''}>（不指定）</option>
            <option value="check" ${u.pay_method === 'check' ? 'selected' : ''}>支票</option>
            <option value="remit" ${u.pay_method === 'remit' ? 'selected' : ''}>汇款</option>
          </select></div>
        <div class="field full"><label>摘要 *</label>
          <input class="inp" data-up="description" value="${esc(u.description || '')}" placeholder="这笔钱的用途"></div>
        <div class="field"><label>对方单位</label>
          <input class="inp" data-up="party" value="${esc(u.party || '')}"></div>
        <div class="field"><label>单据号 / 支票号</label>
          <input class="inp" data-up="check_no" value="${esc(u.check_no || '')}"></div>
        <div class="field"><label>资金计划项目</label>
          <input class="inp" data-up="project" value="${esc(u.project || '')}"></div>
        <div class="field full"><label style="display:flex;align-items:center;gap:8px;cursor:pointer">
          <input type="checkbox" data-up="pending" ${u.pending ? 'checked' : ''} style="width:16px;height:16px">
          <span>未兑现 / 未到账<span class="muted small">　日期按今天，不进银行余额</span></span></label></div>
        <div class="field full"><label>备注</label>
          <textarea class="inp" data-up="note" rows="2">${esc(u.note || '')}</textarea></div>
        <div class="field full"><label>标签（可多选）</label>
          <div class="upm-tags">${S.tags.length ? S.tags.map(t =>
            `<span class="tagchip" data-up-tag="${t.id}" style="background:${t.color};opacity:${(u.tag_ids || []).includes(t.id) ? 1 : .35};${(u.tag_ids || []).includes(t.id) ? 'outline:2px solid #0f172a' : ''}">${esc(t.name)}</span>`).join('')
            : '<span class="hint">还没有标签，可在「标签管理」里新建</span>'}</div></div>
      </div>
      <div id="upDup"></div>
      <div class="modal-actions">
        <button type="button" class="btn left" data-up-act="ai">🤖 AI 重新匹配</button>
        <button type="button" class="btn" data-action="modal-close">取消</button>
        <button type="button" class="btn primary" data-up-act="submit" id="upSubmit">上传流水</button>
      </div>
    </div>`);
  jbpUpBind();
}
function jbpUpBind(){
  const box = modalBox;
  const onEdit = e => {
    const k = e.target && e.target.dataset ? e.target.dataset.up : '';
    if(!k || !JBP.up) return;
    const u = JBP.up;
    if(e.target.type === 'checkbox') u[k] = e.target.checked ? 1 : 0;
    else if(k === 'account_id') u[k] = +e.target.value || 0;
    else u[k] = e.target.value;
    if(k === 'pending'){
      /* 勾了未兑现：日期锁今天，界面显示和入库口径一致 */
      u.date = u.pending ? S.today : u.date;
      jbpUpValues();
    }
    jbpUpAck(false);
  };
  const onClick = e => {
    const tg = e.target.closest('[data-up-tag]');
    if(tg && JBP.up){
      const id = +tg.dataset.upTag || 0;
      const ids = JBP.up.tag_ids || (JBP.up.tag_ids = []);
      const i = ids.indexOf(id);
      if(i >= 0) ids.splice(i, 1); else ids.push(id);
      const on = ids.includes(id);
      tg.style.opacity = on ? 1 : .35;
      tg.style.outline = on ? '2px solid #0f172a' : '';
      return;
    }
    const b = e.target.closest('[data-up-act]');
    if(!b) return;
    if(b.dataset.upAct === 'ai') jbpUpMatch(true);
    else if(b.dataset.upAct === 'submit') jbpUpSubmit();
  };
  box.addEventListener('input', onEdit);
  box.addEventListener('change', onEdit);
  box.addEventListener('click', onClick);
  window.__jbpUpClose = () => {
    box.removeEventListener('input', onEdit);
    box.removeEventListener('change', onEdit);
    box.removeEventListener('click', onClick);
    JBP.up = null;
  };
}
function jbpUpValues(){
  const u = JBP.up; if(!u) return;
  $$('[data-up]', modalBox).forEach(el => {
    const k = el.dataset.up;
    if(el.type === 'checkbox'){ el.checked = !!u[k]; return; }
    if(k === 'date'){
      el.value = u.pending ? S.today : (u.date || '');
      el.disabled = !!u.pending;
      el.classList.toggle('locked', !!u.pending);
      return;
    }
    el.value = (u[k] === undefined || u[k] === null) ? '' : u[k];
  });
  const ds = modalBox.querySelector('[data-up="dir"]'); if(ds) ds.value = u.dir;
  const ps = modalBox.querySelector('[data-up="pay_method"]'); if(ps) ps.value = u.pay_method || '';
  const as = modalBox.querySelector('[data-up="account_id"]'); if(as && u.account_id) as.value = u.account_id;
}
function jbpUpMatchText(html, bad){
  const el = $('#upMatch'); if(!el) return;
  el.className = 'upm-match' + (bad ? ' bad' : '');
  el.innerHTML = (bad ? '' : '<span class="upm-spin"></span>') + html;
}
function jbpUpShowMatch(){
  const u = JBP.up; if(!u) return;
  const el = $('#upMatch'); if(!el) return;
  const by = u.by === 'history' ? '按历史流水匹配' : (u.by === 'ai' ? 'AI 匹配' : '按规则匹配');
  const pct = Math.round((u.confidence || 0) * 100);
  const ev = (u.evidence || []).length
    ? '<div class="upm-ev">' + u.evidence.slice(0, 3).map(x =>
        `<div>· ${esc(x.date || '')} ${esc(x.description || x.party || '')} ${fmt(x.amount || 0)}`
        + ` <span class="muted">${esc(x.account_name || '')}</span></div>`).join('') + '</div>'
    : '';
  el.className = 'upm-match ' + ((u.confidence || 0) < 0.5 ? 'warn' : 'ok');
  el.innerHTML = `<b>✓ ${by}</b> · 把握 ${pct}%`
    + (u.reason ? `<div class="upm-why">${esc(u.reason)}</div>` : '') + ev;
}
async function jbpUpMatch(useAI){
  const u = JBP.up; if(!u) return;
  const tok = (u.tok = (u.tok || 0) + 1);
  if(useAI){
    jbpUpMatchText('AI 正在重新读票面、判断账户和收支…');
  }else{
    jbpUpMatchText('① 读取票面字段…');
    await new Promise(r => setTimeout(r, 200));
    if(!JBP.up || u.tok !== tok) return;
    jbpUpMatchText('② 查历史相似流水、归堆账户与收支…');
  }
  let r = null, err = '';
  try{
    if(useAI){
      r = await jpost('/api/print/ai/book', { ticket: jbpTicketPayload(), accounts: jbpAccBrief(), ai: true });
      if(!r || !r.ok) throw new Error((r && r.error) || 'AI 没有返回');
      r.by = 'ai';
      if(!r.reason) r.reason = 'AI 按票面内容判断';
    }else{
      r = await jpost('/api/print/link/match',
        { ticket: jbpTicketPayload(), company_id: isAllCo() ? 'all' : S.company,
          tpl_name: (JBP.state && JBP.state.tplName) || '' });
      if(!r || !r.ok) throw new Error((r && r.error) || '匹配失败');
    }
  }catch(e){ err = e.message; }
  if(!JBP.up || u.tok !== tok) return;
  if(err){
    jbpUpMatchText('匹配没跑成：' + esc(err) + '。下面保留票面原值，可以手动改。', true);
    return;
  }
  const keep = (v, old) => (v === undefined || v === null || v === '') ? old : v;
  u.account_id = +r.account_id || u.account_id;
  u.dir = r.dir || u.dir;
  u.date = r.date || u.date;
  u.amount = (+r.amount > 0) ? +r.amount : u.amount;
  u.party = keep(r.party, u.party);
  u.description = keep(r.description, u.description);
  u.check_no = keep(r.check_no, u.check_no);
  u.project = keep(r.project, u.project);
  u.pay_method = r.pay_method || u.pay_method;
  u.by = r.by || (useAI ? 'ai' : 'rule');
  u.confidence = r.confidence || 0.3;
  u.reason = r.reason || '';
  u.evidence = r.evidence || [];
  jbpUpValues();
  jbpUpShowMatch();
  jbpUpDup();
}
function jbpUpBody(){
  const u = JBP.up; if(!u) return null;
  const amt = r2(+u.amount || 0);
  return {
    account_id: +u.account_id || 0,
    date: u.pending ? S.today : (u.date || ''),
    party: u.party || '', description: u.description || '',
    check_no: u.check_no || '', project: u.project || '', note: u.note || '',
    debit: u.dir === 'in' ? amt : 0, credit: u.dir === 'out' ? amt : 0,
    pending: u.pending ? 1 : 0, pay_method: u.pay_method || ''
  };
}
async function jbpUpDup(){
  const u = JBP.up; if(!u) return;
  const box = $('#upDup'); if(!box) return;
  const body = jbpUpBody();
  if(!body || !body.account_id || !(body.debit + body.credit > 0)){ box.innerHTML = ''; u.hits = []; return; }
  const tok = u.tok;
  try{
    const r = await jpost('/api/entries/dup-check', { items: [body] });
    if(!JBP.up || u.tok !== tok) return;
    u.hits = ((r.items || [])[0] || {}).hits || [];
    box.innerHTML = u.hits.length ? jbcDupList(u.hits) : '';
    jbpUpAck(false);
  }catch(e){ if(JBP.up && u.tok === tok){ u.hits = []; box.innerHTML = ''; } }
}
function jbpUpAck(on){
  const u = JBP.up; if(!u) return;
  u.ack = !!on;
  const b = $('#upSubmit'); if(!b) return;
  b.textContent = on ? '仍然上传（确认不是重复）' : '上传流水';
  b.classList.toggle('danger', !!on);
  b.classList.toggle('primary', !on);
}
async function jbpUpSubmit(){
  const u = JBP.up; if(!u || JBP.busy) return;
  const body = jbpUpBody();
  if(!body.account_id) return jbpToast('先选账户', true);
  if(!/^\d{4}-\d{2}-\d{2}$/.test(body.date || '')) return jbpToast('日期不对：' + (body.date || ''), true);
  if(!(body.debit + body.credit > 0)) return jbpToast('金额要大于 0', true);
  if(!String(body.description || '').trim()) return jbpToast('摘要不能为空', true);
  if((u.hits || []).length && !u.ack){
    jbpUpAck(true);
    jbpToast('可能已经记过（见弹窗提醒）。确认不是同一笔，再点一次', true);
    return;
  }
  JBP.busy = true;
  const btn = $('#upSubmit'); if(btn){ btn.disabled = true; btn.textContent = '上传中…'; }
  const by = u.by;
  const payload = Object.assign({}, body, {
    tag_ids: (u.tag_ids || []).slice(),
    from_print: 1,
    print_tpl: (JBP.state && JBP.state.tplId) || '',
    print_tpl_name: (JBP.state && JBP.state.tplName) || '',
    print_rec_name: (JBP.state && JBP.state.recName) || ''
  });
  try{
    const saved = await jpost('/api/entries', payload);
    closeModal();
    jbpToast('已上传流水 #' + saved.id);
    jbpLog(`已上传流水 #${saved.id}（${by === 'history' ? '历史匹配' : (by === 'ai' ? 'AI 匹配' : '规则匹配')}）`, 'ok');
    await refreshAfterWrite();
    if(S.view === 'print'){ await jbpLoadList(); jbpPaint(); }
    jbpLoadUploads();
  }catch(e){
    jbpToast('上传失败：' + e.message, true);
    JBP.busy = false;
    const b2 = $('#upSubmit'); if(b2){ b2.disabled = false; b2.textContent = '上传流水'; }
  }
}
function jbpPaintUpHint(){
  const el = $('#jbpUpHint'); if(!el) return;
  const t = jbpFromTicket();
  if(!t || (!t.amount && !t.party && !t.date)){
    el.className = 'jbp-up-hint warn';
    el.textContent = '票面还是空的：先在右边填好票面，再来点上传。';
    return;
  }
  el.className = 'jbp-up-hint';
  el.textContent = `票面已读：${t.date || '无日期'} · ${t.party || '无收款人'} · ${t.amount ? fmt(t.amount) : '无金额'}`;
}

/* ---------- 做账 → 打印 ---------- */
function jbpValuesFor(e, fields){
  const amt = +e.debit || +e.credit || 0;
  const acc = e.account || {};
  const ccy = acc.currency || '';
  const day = e.date ? e.date.replace(/-/g, '/') : '';
  const out = {};
  for(const f of fields){
    const m = jbpMapOf(f);
    let v = '';
    if(m === 'date') v = day;
    else if(m === 'party') v = e.party || '';
    else if(m === 'desc') v = e.description || '';
    else if(m === 'checkno') v = e.check_no || '';
    else if(m === 'project') v = e.project || '';
    else if(m === 'account') v = acc.account_no || '';
    else if(m === 'bank') v = acc.bank || '';
    else if(m === 'ccy') v = ccy;
    else if(m === 'amount') v = amt ? (ccy ? ccy + ' ' + fmt(amt) : fmt(amt)) : '';
    if(v !== '') out[f.id] = v;
  }
  return out;
}

/* 模板名 → 币种；猜不出返回 ''（币种中立）。关键词与 print_ai._CCY_WORDS 保持一致 */
function jbpTplCcy(name){
  const up = String(name || '').toUpperCase();
  const W = [['HKD', ['HKD', '港币', '港幣', '香港']],
             ['MOP', ['MOP', '澳门', '澳門', '葡币', '葡幣']],
             ['CNY', ['CNY', 'RMB', '人民币', '人民幣', '中银', '中銀', '国内', '國內']],
             ['USD', ['USD', '美元', '美金']]];
  for(const [code, words] of W) if(words.some(w => up.includes(w.toUpperCase()))) return code;
  return '';
}

async function jbpLoadTpls(){
  try{
    const d = await api('/api/print/templates');
    JBP.tpls = d.items || [];
  }catch(e){ JBP.tpls = []; }
  /* 记住的模板可能已经被删掉了：留着会让下拉空着、票面也用不上 */
  if(JBP.tplPin && !JBP.tpls.some(t => t.id === JBP.tplPin)){
    JBP.tplPin = '';
    try{ localStorage.removeItem('jbPrintTplPin'); }catch(_){}
  }
}

/* 新建票据记录的默认名字：摘要 → 收款人 → 票号 → 日期。
   用户自己的记录就是这么命名的（水网费 / 工程款 / 网费 / 招待费 …），
   按摘要起名最省事；撞名了才补 (2)(3)。 */
function jbpRecName(e){
  let base = String(e.description || '').replace(/\s+/g, ' ').trim();
  if(!base) base = String(e.party || '').replace(/\s+/g, ' ').trim();
  if(!base) base = e.check_no ? ('票号 ' + e.check_no) : (e.date || '新票据');
  if(base.length > 24) base = base.slice(0, 24) + '…';
  const used = new Set(((JBP.state && JBP.state.records) || []).map(r => String(r.name || '')));
  /* 上一张还没保存的草稿名字不算占位：它马上会被替换掉，否则点两次就多出个「(2)」 */
  if(JBP.unsaved && JBP.draftName) used.delete(JBP.draftName);
  if(!used.has(base)) return base;
  let k = 2;
  while(used.has(base + ' (' + k + ')')) k++;
  return base + ' (' + k + ')';
}

/* 做账 → 打印：模板由人指定（没指定就让 AI 挑），字段交给 AI/规则摊进去 */
async function jbpFill(id, opts){
  opts = opts || {};
  const e = JBP.entries.find(x => x.id === id);
  if(!e) return;
  if(JBP.busy) return;
  Ticket.snapshot();

  const amt = +e.debit || +e.credit || 0;
  /* 本系统的记账口径：借方=收入，贷方=支出（见流水表「收入（借方）」）。
     这里 dir 必须跟后端 /api/print/ai/book 同一套语义：in=收到，out=付出。
     2026-12-04 曾写成 debit>0?'out'，方向整个反了（支出显示成收入）。 */
  const dir = (+e.debit > 0) ? 'in' : 'out';

  /* 先把「从哪笔带过来」和写回草稿落定，面板立刻有反馈，不用等模型 */
  JBP.src = e.id;
  /* 原记录快照：AI 判断 / 手改草稿之后，要靠它比对「这一笔到底被改成什么了」。
     2026-12-04 踩过：草稿被 AI 按票面重写成另一笔账，src 还挂着旧 id，
     点「更新」会把一笔 15,891.39 的收入盖成 6,471 的支出。快照就是用来挡这个的。 */
  JBP.srcSnap = {
    id: e.id, account_id: e.account_id, date: e.date, dir, amount: amt,
    party: e.party || '', description: e.description || '', check_no: e.check_no || ''
  };
  JBP.draft = {
    entry_id: e.id,
    account_id: e.account_id,
    dir,
    date: e.date,
    amount: amt,
    party: e.party || '',
    description: e.description || '',
    check_no: e.check_no || '',
    project: e.project || '',
    note: e.note || '',
    pay_method: e.pay_method || '',
    pending: e.pending ? 1 : 0
  };
  jbpPaint();
  jbpPaintLog();

  if(!JBP.ready){
    /* 编辑器还没握手也别闷着：先把值发过去（桥一旦就绪就吃得到），同时提示原因 */
    jbpLog('编辑器还没就绪，数据先排进队列', 'bad');
    jbpToast('编辑器还没就绪，已先把数据排进队列；如果票面一直空白，点右边「重新加载编辑器」。', true, true);
    jbpWatchdog();
  }

  const entry = {
    date: e.date || '', party: e.party || '', description: e.description || '',
    check_no: e.check_no || '', project: e.project || '', note: e.note || '',
    amount: amt, dir,
    currency: e.account ? e.account.currency : '',
    account: e.account ? e.account.name : '',
    account_no: e.account ? (e.account.account_no || '') : '',
    bank: e.account ? (e.account.bank || '') : ''
  };

  JBP.busy = true;
  const tok = (JBP.fillTok = (JBP.fillTok || 0) + 1);
  /* 模板优先级：人在下拉里指定的 > 这笔流水记账时选的 > 让 AI 挑 */
  const tplFromEntry = e.print_tpl || '';
  /* 锁定优先级：人在下拉里明确指定的 > 这笔流水记账时选的 > 按流水自动挑。
     注意只认 tplPin：tplId 是「当前票面用的」，自动挑的也会写进去，不能当锁定用。
     forceAI：人不认系统/流水带来的模板，点「让 AI 重新挑」——这次谁指定的都不算。 */
  const tplPin = opts.forceAI ? '' : (JBP.tplPin || tplFromEntry || '');
  if(tplFromEntry && !JBP.tplPin && !opts.forceAI){ JBP.tplId = tplFromEntry; jbpPaintTplSel(); }
  if(opts.forceAI){ jbpLog('按你的要求，让 AI 重新挑模板'); }
  /* 模板币种与这笔流水账户币种对不上就明说 —— 票面会印成另一个币种，是硬错 */
  if(tplPin){
    const pinName = (JBP.tpls.find(t => t.id === tplPin) || {}).name || '';
    const eCcy = String((e.account && e.account.currency) || '').toUpperCase();
    const tCcy = jbpTplCcy(pinName);
    if(tCcy && eCcy && tCcy !== eCcy){
      jbpLog(`注意：模板「${pinName}」是 ${tCcy}，这笔流水的账户是 ${eCcy}，票面币种会对不上`,
             'bad');
      jbpToast(`模板「${pinName}」是 ${tCcy}，这笔流水是 ${eCcy} —— 要换模板就在下面「② 选模板」里改`, true, true);
    }
  }
  const nOf = r => Object.keys((r && r.values) || {}).length;
  /* 这套模板里流水带不出来的栏位（手续费扣款账号这类），用公司存的那份补上 */
  const fillProfile = async tplId => {
    if(!tplId) return;
    try{
      const cid = e.account ? e.account.company_id : 0;
      const pr = await api('/api/print/pay-profile?company_id=' + cid
                           + '&tpl_id=' + encodeURIComponent(tplId));
      const vals = pr.values || {};
      if(Object.keys(vals).length){
        jbpSend({ type:'jb-fill', tplId: tplId, values: vals });
        jbpLog(`补上公司存的打印资料 ${Object.keys(vals).length} 栏`, 'ok');
      }
    }catch(_){ /* 没有资料就算了，不挡打印 */ }
  };
  /* 这笔流水记账时选过汇款人 / 收款人档案 → 按档案把地址账号银行铺到票面上。
     放在公司资料之后：档案是「这一笔」的，比公司级最后一次填的更准。 */
  const fillPayees = async tplId => {
    if(!tplId) return;
    const rid = +(e.remitter_id || 0), bid = +(e.beneficiary_id || 0);
    if(!rid && !bid) return;
    try{
      const pr = await api('/api/print/payee-fill?tpl_id=' + encodeURIComponent(tplId)
                           + '&remitter_id=' + rid + '&beneficiary_id=' + bid);
      const vals = pr.values || {};
      if(Object.keys(vals).length){
        jbpSend({ type:'jb-fill', tplId: tplId, values: vals });
        const who = [pr.remitter && '汇款人「' + pr.remitter.name + '」',
                     pr.beneficiary && '收款人「' + pr.beneficiary.name + '」']
                    .filter(Boolean).join('、');
        jbpLog(`按档案补上 ${Object.keys(vals).length} 栏（${who}）`, 'ok');
      }
    }catch(_){ /* 档案取不到不挡打印 */ }
  };
  /* 点一条流水 = 新建一张票据记录（名字取摘要），而不是往当前选中的记录里灌。
     同一次点击里 AI 复核会重填一遍，那时不能再新建，否则一次点击出两条记录。 */
  const recName = jbpRecName(e);
  let recTplId = '';                       /* 已经为哪套模板建过记录了（空 = 还没建） */
  const sendFill = (tplId, values) => {
    const needNew = !recTplId || recTplId !== tplId;
    jbpSend({ type:'jb-fill', tplId: tplId, values: values || {},
              newRecord: needNew ? recName : '' });
    if(needNew){ recTplId = tplId; jbpLog(`新建票据记录「${recName}」` + (JBP.unsaved ? '（上一张未保存的已丢弃）' : '')); }
  };
  const apply = r => {
    if(!r || !r.ok) return;
    if(!tplPin && r.tpl_id){ JBP.tplId = r.tpl_id; jbpPaintTplSel(); }
    JBP.why = (r.by === 'ai' ? 'AI：' : '规则：') + (r.reason || r.tpl_name || '');
    sendFill(r.tpl_id, r.values);
    fillProfile(r.tpl_id).then(()=>fillPayees(r.tpl_id));
  };

  jbpLog(`选中流水 #${e.id} · ${e.date} · ${e.party || e.description || '—'} · ${fmt(amt)}`);

  /* 第一步：规则先填。毫秒级，票面立刻见字 —— 以前是先等模型（实测 90 秒+），
     界面上只有一行「正在…」，人以为坏了。 */
  jbpToast('① 先按字段用途填…');
  let r0 = null;
  try{
    r0 = await jpost('/api/print/ai/pick', { entry, tpl_id: tplPin, ai: false });
  }catch(err){
    jbpLog('选模板接口失败：' + err.message, 'bad');
    jbpToast('选模板接口失败：' + err.message, true);
  }
  JBP.busy = false;

  if(r0 && r0.ok){
    apply(r0);
    jbpLog(`规则填好：模板「${r0.tpl_name}」，${nOf(r0)} 栏`, 'ok');
    jbpToast(`② 已按规则填好「${r0.tpl_name}」${nOf(r0)} 栏` + (JBP.useAI ? '，AI 还在复核…' : ''));
  }else if(JBP.state){
    const vals = jbpValuesFor(e, JBP.state.fields || []);
    if(Object.keys(vals).length){
      sendFill(JBP.state.tplId, vals);
      jbpLog(`接口没通，按本地规则填了 ${Object.keys(vals).length} 栏`, 'bad');
    }else{
      jbpLog('这套模板没有可联动的栏位，票面填不进去', 'bad');
    }
    fillProfile(JBP.state.tplId).then(()=>fillPayees(JBP.state.tplId));
  }else{
    jbpLog('没拿到任何模板信息，填不了票', 'bad');
  }

  /* 第二步：AI 复核。不挡路，最多等 60 秒（实测这个模型要 40 秒上下）；这期间可以继续点别的流水，
     点新的就把上一次还没回来的 AI 请求掐掉，免得排队堆积 */
  if(!JBP.useAI && !opts.forceAI) return;
  jbpLog(opts.forceAI ? 'AI 正在挑模板（票面先按规则填着，不必等它）…'
                      : 'AI 正在复核模板与字段（票面已可用，不必等它）…');
  if(JBP.aiCtl){ try{ JBP.aiCtl.abort(); }catch(e){} }
  const ctl = (JBP.aiCtl = new AbortController());
  const tm = setTimeout(() => ctl.abort(), 60000);
  try{
    const r1 = await api('/api/print/ai/pick',
      /* 模板已经定了（记录都建在这套里了）就锁死，别让 AI 复核时换模板 ——
         换了等于把刚建的那张票据丢在一个没人看的模板里 */
      Object.assign(jsonInit('POST', { entry, tpl_id: opts.forceAI ? '' : (recTplId || tplPin), ai: true }),
                    { signal: ctl.signal }));
    clearTimeout(tm);
    if(tok !== JBP.fillTok) return;                 /* 人已经点了别的流水，别覆盖 */
    if(!r1 || !r1.ok) { jbpLog('AI 没给出结果，保留规则填写', 'bad'); return; }
    const same = r1.tpl_id === (r0 && r0.tpl_id)
      && JSON.stringify(r1.values || {}) === JSON.stringify((r0 && r0.values) || {});
    if(r1.by !== 'ai'){ jbpLog('AI 没接手，保留规则填写'); return; }
    if(same){ jbpLog('AI 认同规则的判断，票面保持不变', 'ok'); return; }
    apply(r1);
    jbpLog(`AI 改用「${r1.tpl_name}」重填 ${nOf(r1)} 栏` + (r1.reason ? `：${r1.reason}` : ''), 'ok');
    jbpToast(`② AI 选了「${r1.tpl_name}」，填 ${nOf(r1)} 栏`);
  }catch(err){
    clearTimeout(tm);
    if(tok !== JBP.fillTok) return;
    if(err && err.name === 'AbortError'){
      jbpLog('AI 超时或已被下一次点击打断，票面保留规则结果（嫌慢可以关掉 AI 开关）', 'bad');
    }else{
      jbpLog('AI 出错：' + err.message, 'bad');
    }
  }
}
function jbpPaintWhy(){
  const el = $('#jbpWhy');
  if(el) el.textContent = JBP.why || '';
  const t = $('#jbpTplWhy');
  if(t){
    const cur = JBP.tpls.find(x => x.id === JBP.tplId);
    const how = JBP.target && !JBP.src && JBP.tplId===JBP.target.tpl ? '指定票据' : JBP.tplPin ? '你指定的' : '自动挑的';
    t.innerHTML = JBP.why
      ? `当前：<b>${esc(cur ? cur.name : '—')}</b>（${how}）　${esc(JBP.why)}`
      : '还没选流水。点上面一条流水，系统会按币种、票种、票号自动挑模板。';
  }
}

/* 改模板下拉（AI 选完模板要同步回下拉，否则下次又回到"让 AI 挑"） */
function jbpPaintTplSel(){
  const sel = $('#jbpTpl');
  if(!sel) return;
  sel.innerHTML = `<option value="">（每笔流水各自自动挑）</option>` +
    JBP.tpls.map(t => `<option value="${t.id}" ${t.id === JBP.tplId ? 'selected' : ''}>${esc(t.name)}</option>`).join('');
}

/* ---------- 打印 → 做账 ---------- */
function jbpFromTicket(){
  const st = JBP.state;
  if(!st) return null;
  const pick = m => {
    const f = (st.fields || []).find(x => jbpMapOf(x) === m && String(x.value || '').trim() !== '');
    return f ? String(f.value).trim() : '';
  };
  const amount = jbpAmt(pick('amount'));
  const date = jbpDate(pick('date'));
  if(!amount && !pick('party') && !date) return null;
  return {
    amount,
    date,
    dateRaw: pick('date'),
    party: pick('party'),
    description: pick('desc'),
    check_no: pick('checkno'),
    project: pick('project')
  };
}

function jbpPaintDraft(){
  const box = $('#jbpDraft'); if(!box) return;
  const d = JBP.draft;
  if(!d){
    /* 没带入流水时，也可以直接拿票面内容建一笔新流水 */
    const t = jbpFromTicket();
    if(!t || (!t.amount && !t.party && !t.date)){
      box.innerHTML = `<div class="jbp-empty">票面还是空的。<br>左边选一条流水带入，或在右侧票面上直接填，然后回到这里点「上传流水」。</div>`;
      return;
    }
    if(t.date) JBP.dateWarn = '';
    else if(t.dateRaw && JBP.dateWarn !== t.dateRaw){
      /* 认不出的日期不再默默换成今天：留一行日志，人能在草稿里改 */
      JBP.dateWarn = t.dateRaw;
      jbpLog(`票面日期「${t.dateRaw}」认不出来，先按今天 ${S.today} 填；请在草稿里改成正确日期`, 'bad');
    }
    box.innerHTML = jbpDraftForm({
      account_id: coAccs()[0]?.id || S.accounts[0]?.id || '',
      dir: 'out', date: t.date || S.today, amount: t.amount,
      party: t.party, description: t.description || t.party,
      check_no: t.check_no, project: t.project
    });
    return;
  }
  box.innerHTML = jbpDraftForm(d);
}
function jbpDraftForm(d){
  const accs = S.accounts.filter(a => !isAllCo() ? a.company_id === S.company : true);
  const list = accs.length ? accs : S.accounts;
  return `
    <div class="jbp-f">
      <label>账户</label>
      <select class="inp" data-jbp="account_id">${accOptionsByCo(list, d.account_id, false)}</select>
    </div>
    <div class="jbp-f2">
      <div class="jbp-f"><label>日期${d.pending ? ' <span class="muted small">未兑现=今天</span>' : ''}</label>
        <input class="inp${d.pending ? ' locked' : ''}" type="date" data-jbp="date"
               value="${esc(d.pending ? S.today : d.date)}" ${d.pending ? 'disabled' : ''}></div>
      <div class="jbp-f"><label>方向</label>
        <select class="inp" data-jbp="dir">
          <option value="out" ${d.dir==='out'?'selected':''}>支出</option>
          <option value="in" ${d.dir==='in'?'selected':''}>收入</option>
        </select>
      </div>
    </div>
    <div class="jbp-f"><label>金额</label>
      <input class="inp" type="number" step="0.01" data-jbp="amount" value="${d.amount || ''}"></div>
    <div class="jbp-f"><label>收款人</label>
      <input class="inp" data-jbp="party" list="dlParties" value="${esc(d.party || '')}"></div>
    <div class="jbp-f"><label>摘要</label>
      <input class="inp" data-jbp="description" value="${esc(d.description || '')}"></div>
    <div class="jbp-f2">
      <div class="jbp-f"><label>票号 <span class="muted small">手填</span></label>
        <input class="inp" data-jbp="check_no" value="${esc(d.check_no || '')}" placeholder="支票号 / 单据号"></div>
      <div class="jbp-f"><label>项目</label><input class="inp" data-jbp="project" value="${esc(d.project || '')}"></div>
    </div>
    <div class="jbp-f2">
      <div class="jbp-f"><label>支付方式</label>
        <select class="inp" data-jbp="pay_method">
          <option value="" ${!d.pay_method ? 'selected' : ''}>（不指定）</option>
          <option value="check" ${d.pay_method === 'check' ? 'selected' : ''}>支票</option>
          <option value="remit" ${d.pay_method === 'remit' ? 'selected' : ''}>汇款</option>
        </select>
      </div>
      <div class="jbp-f"><label>&nbsp;</label>
        <label class="jbp-chk" style="height:32px;display:flex;align-items:center;gap:6px">
          <input type="checkbox" data-jbp="pending" ${d.pending ? 'checked' : ''}> 未兑现 / 未到账
        </label>
      </div>
    </div>
    <div class="jbp-f"><label>备注</label>
      <textarea class="inp" rows="2" data-jbp="note" placeholder="款项用途、跟进事项…">${esc(d.note || '')}</textarea></div>
    `;
}
function jbpReadDraft(){
  const box = $('#jbpDraft'); if(!box) return null;
  const out = {};
  $$('[data-jbp]', box).forEach(el => {
    const k = el.dataset.jbp;
    if(el.type === 'checkbox'){ out[k] = el.checked ? 1 : 0; return; }
    out[k] = (k === 'amount' || k === 'account_id') ? (+el.value || 0) : el.value;
  });
  return out;
}

async function jbpWrite(){
  if(JBP.busy) return;
  const d = jbpReadDraft();
  if(!d) { jbpToast('没有可写的内容', true); return; }
  if(!d.account_id){ jbpToast('先选账户', true); return; }
  if(!d.date || !/^\d{4}-\d{2}-\d{2}$/.test(d.date)){ jbpToast('日期不对：' + (d.date||''), true); return; }
  if(!(d.amount > 0)){ jbpToast('金额要大于 0', true); return; }
  const body = {
    account_id: +d.account_id, date: d.date,
    party: d.party || '', description: d.description || '',
    check_no: d.check_no || '', project: d.project || '', note: d.note || '',
    debit: d.dir === 'in' ? r2(d.amount) : 0,
    credit: d.dir === 'out' ? r2(d.amount) : 0,
    pending: d.pending ? 1 : 0,
    pay_method: d.pay_method || '',
    /* 来源标记：服务端据此写「上传记录」，之后可撤回 / 清除（2026-12-10） */
    from_print: 1,
    print_tpl: (JBP.state && JBP.state.tplId) || '',
    print_tpl_name: (JBP.state && JBP.state.tplName) || '',
    print_rec_name: (JBP.state && JBP.state.recName) || ''
  };

  /* ① 先查重：只提示不拦。查重接口自己挂了也不许挡住记账，记一行日志就行 */
  let hits = [];
  try{
    const r = await jpost('/api/entries/dup-check',
      { items: [Object.assign({ exclude_id: JBP.src || 0 }, body)] });
    hits = ((r.items || [])[0] || {}).hits || [];
  }catch(e){
    jbpLog('查重没跑成（不影响写入）：' + e.message, 'bad');
  }

  /* ② 必须人确认：账户/日期/方向/金额都能在确认层里直接改，改完再写 */
  const acc = accById(+d.account_id) || {};
  const accs = S.accounts.filter(a => !isAllCo() ? a.company_id === S.company : true);
  const accList = accs.length ? accs : S.accounts;
  const form = `<div class="jbc-form">
      <div class="jbc-f"><label>账户</label>
        <select class="inp" data-jbf="account_id">
          ${kindGroups(accList).map(g => `<optgroup label="${g.icon} ${g.label}">${g.items.map(a => `<option value="${a.id}" ${+a.id === +d.account_id ? 'selected' : ''}>${esc(a.name)}${a.currency ? ' · ' + esc(a.currency) : ''}</option>`).join('')}</optgroup>`).join('')}
        </select></div>
      <div class="jbc-f2">
        <div class="jbc-f"><label>日期</label><input class="inp" type="date" data-jbf="date" value="${esc(d.date)}"></div>
        <div class="jbc-f"><label>方向</label>
          <select class="inp" data-jbf="dir">
            <option value="out" ${d.dir === 'out' ? 'selected' : ''}>支出（贷方）</option>
            <option value="in" ${d.dir === 'in' ? 'selected' : ''}>收入（借方）</option>
          </select></div>
      </div>
      <div class="jbc-f"><label>金额</label>
        <input class="inp" type="number" step="0.01" min="0" data-jbf="amount" value="${d.amount || ''}"></div>
      <div class="jbc-f"><label>收款人</label>
        <input class="inp" data-jbf="party" value="${esc(d.party || '')}"></div>
      <div class="jbc-f"><label>摘要</label>
        <input class="inp" data-jbf="description" value="${esc(d.description || '')}"></div>
      <div class="jbc-f"><label>票号</label>
        <input class="inp" data-jbf="check_no" value="${esc(d.check_no || '')}"></div>
    </div>`;
  const snap = JBP.src ? JBP.srcSnap : null;
  const confirmP = jbConfirm({
    title: '上传流水',
    html: form + jbcDupList(hits)
      + (snap ? `<div id="jbcOwWrap">${jbcOverwrite(snap, d)}</div>`
              : (JBP.src ? '<div class="jbc-note">这张票面之前传过，再传会覆盖 #' + JBP.src + ' 原来的内容，不会新增一笔。</div>' : '')),
    okText: '上传流水',
    danger: jbpHardDiff(snap, d),
    extra: hits.length && !JBP.src ? '就用已有那条，别新增' : '',
    collect: box => {
      const g = k => {
        const el = box.querySelector(`[data-jbf="${k}"]`);
        return el ? el.value : '';
      };
      return { account_id: +g('account_id') || 0, date: g('date'), dir: g('dir'),
               amount: +g('amount') || 0, party: g('party').trim(),
               description: g('description').trim(), check_no: g('check_no').trim() };
    },
  });
  /* 确认层里能直接改金额/方向，上面的对照表得跟着变 —— 别让人看着旧值点确认 */
  let sync = null;
  if(snap){
    const wrap = $('#jbcOwWrap');
    const okBtn = modalBox.querySelector('[data-jbc="ok"]');
    sync = () => {
      const g = k => { const el = modalBox.querySelector(`[data-jbf="${k}"]`); return el ? el.value : ''; };
      const cur = { account_id: +g('account_id') || 0, date: g('date'), dir: g('dir'),
                    amount: +g('amount') || 0, party: g('party').trim(),
                    description: g('description').trim(), check_no: g('check_no').trim() };
      if(wrap) wrap.innerHTML = jbcOverwrite(snap, cur);
      if(okBtn){
        const h = jbpHardDiff(snap, cur);
        okBtn.textContent = '上传流水';
        okBtn.classList.toggle('danger', h);
        okBtn.classList.toggle('primary', !h);
      }
    };
    modalBox.addEventListener('input', sync);
    modalBox.addEventListener('change', sync);
    sync();
  }
  const r = await confirmP;
  if(sync){
    modalBox.removeEventListener('input', sync);
    modalBox.removeEventListener('change', sync);
  }
  return jbpFinishWrite(r, d, body, hits);
}

/* 确认之后真正落库：更新就 PUT，新增就 POST，新建成功的当场绑上 id */
async function jbpFinishWrite(r, d, body, hits){
  if(r.act === 'cancel') return;
  const nd = r.data || d;
  if(!nd.account_id){ jbpToast('账户没选', true); return; }
  if(!/^\d{4}-\d{2}-\d{2}$/.test(nd.date || '')){ jbpToast('日期不对：' + (nd.date || ''), true); return; }
  if(!(nd.amount > 0)){ jbpToast('金额要大于 0', true); return; }
  /* 确认层里改过的值回写到左侧草稿，下次打开还是人改过的样子 */
  Object.assign(d, { account_id: nd.account_id, date: nd.date, dir: nd.dir,
                     amount: nd.amount, party: nd.party, description: nd.description,
                     check_no: nd.check_no });
  body.account_id = nd.account_id; body.date = nd.date;
  body.party = nd.party; body.description = nd.description;
  body.check_no = nd.check_no;
  body.debit = nd.dir === 'in' ? r2(nd.amount) : 0;
  body.credit = nd.dir === 'out' ? r2(nd.amount) : 0;

  if(r.act === 'extra'){
    /* 人判定「就是同一笔」：改成更新那条，不留第二份 */
    JBP.src = hits[0].id;
    jbpLog(`按你的选择，上传到已有流水 #${JBP.src}`);
  }

  JBP.busy = true;
  const btn = $('#jbpWriteBtn'); if(btn){ btn.disabled = true; btn.textContent = '上传中…'; }
  try{
    let saved;
    if(JBP.src){
      saved = await jput('/api/entries/' + JBP.src, body);
      jbpToast('已上传流水 #' + JBP.src);
    }else{
      saved = await jpost('/api/entries', body);
      JBP.src = saved.id;              /* 存完就绑上，后面再改是更新而不是又添一笔 */
      jbpToast('已上传流水 #' + saved.id);
    }
    JBP.draft = Object.assign({}, d, {entry_id: saved.id});
    /* 快照跟着更新成刚写进去的值：否则再点一次「更新」，对照表还在拿旧值比 */
    JBP.srcSnap = { id: saved.id, account_id: body.account_id, date: body.date,
                    dir: nd.dir, amount: nd.amount, party: body.party,
                    description: body.description, check_no: body.check_no };
    await refreshAfterWrite();
    if(S.view === 'print'){ await jbpLoadList(); jbpPaint(); }
    jbpLoadUploads();
  }catch(e){
    jbpToast('写入失败：' + e.message, true);
  }finally{
    JBP.busy = false;
    const b2 = $('#jbpWriteBtn'); if(b2) b2.disabled = false;
    jbpPaintDraft();
  }
}

/* 保存当前这张票据：交给桥 finalize（编辑器落 localStorage + 推服务端） */
function jbpSave(){
  if(!JBP.ready){ jbpToast('编辑器还没连上，稍等再点（右上角显示「已连接」才行）', true); return; }
  const btn = $('#jbpSaveBtn');
  if(btn){ btn.disabled = true; btn.classList.add('busy'); }
  jbpToast(JBP.unsaved ? `正在保存「${JBP.draftName || '这张票据'}」…` : '正在保存…');
  jbpSend({ type:'jb-save' });
  clearTimeout(jbpSave._t);
  jbpSave._t = setTimeout(()=>{
    const b = $('#jbpSaveBtn');
    if(b){ b.disabled = false; b.classList.remove('busy'); }
    if(JBP.unsaved) jbpToast('没收到保存成功的回音。看一眼右上角连接状态，再点一次；还不行点「重新加载编辑器」。', true, true);
  }, 10000);
}

/* 打印 → 做账：让 AI 从票面反推「记到哪个账户、收入还是支出、摘要怎么写」 */
async function jbpBook(){
  if(JBP.busy) return;
  const t = jbpFromTicket();
  if(!t && !JBP.src){ jbpToast('票面还没有内容，先在右边填或在左边选一条流水', true); return; }
  const accs = S.accounts.map(a => ({
    id: a.id, name: a.name,
    company_name: (compById(a.company_id) || {}).name || '',
    currency: a.currency, bank: a.bank || '', kind: a.kind || 'bank'
  }));
  const ticket = {
    fields: (JBP.state ? JBP.state.fields : []).map(f => ({
      name: f.name, map: f.map || jbpMapOf(f), kind: f.kind || '',
      auto: f.auto || '', value: f.value || ''
    }))
  };
  JBP.busy = true;
  jbpToast(JBP.useAI ? '正在判断记到哪个账户…' : '正在按规则匹配账户…');
  try{
    const r = await jpost('/api/print/ai/book', { ticket, accounts: accs, ai: JBP.useAI });
    if(!r || !r.ok){ jbpToast((r && r.error) || '判断失败', true); return; }
    const prev = JBP.draft || {};
    JBP.draft = Object.assign({}, prev, {
      account_id: r.account_id, dir: r.dir, date: r.date || S.today,
      amount: r.amount, party: r.party, description: r.description,
      /* 票号是手填的：模板上没有票号栏（底图自带号码），模型必然返回空，
         直接赋值会把人刚敲进去的号抹掉 —— 只在识别出东西时才覆盖。 */
      check_no: r.check_no || prev.check_no || '',
      project: r.project || prev.project || '',
      note: prev.note || '', pay_method: prev.pay_method || '', pending: prev.pending || 0
    });
    jbpPaint();
    /* AI 是按当前票面反推的，很可能跟原来绑着的那笔完全不是一回事。
       不提醒的话人会以为还在「更新同一笔」，照着点确认就把原记录盖了。 */
    if(JBP.srcSnap && jbpHardDiff(JBP.srcSnap, { dir: r.dir, amount: r.amount })){
      const dirTx = x => (x === 'in' ? '收入 ' : '支出 ');
      jbpLog(`票面跟原记录 #${JBP.srcSnap.id} 不是同一笔：原 ${dirTx(JBP.srcSnap.dir)}${fmt(JBP.srcSnap.amount)}，`
        + `票面是 ${dirTx(r.dir)}${fmt(r.amount)}。现在保存会覆盖原记录，要新增请先点「重置」`, 'bad');
    }
    const acc = accById(r.account_id);
    jbpToast(`建议记到「${acc ? acc.name : r.account_id}」· ${r.dir === 'in' ? '收入' : '支出'} `
      + `${fmt(r.amount)}（${Math.round((r.confidence || 0) * 100)}% 把握${r.reason ? '，' + r.reason : ''}）`);
  }catch(e){
    jbpToast('判断失败：' + e.message, true);
  }finally{
    JBP.busy = false;
  }
}

/* 浏览器真的把纸打出来之后：给这笔流水记一条打印记录 */
async function jbpAfterPrint(){
  if(!JBP.src) return;
  const st = JBP.state || {};
  try{
    await jpost('/api/print/link/jobs', {
      entry_id: JBP.src, tpl_id: st.tplId || '', tpl_name: st.tplName || '',
      record_name: st.recName || ''
    });
    JBP.jobs++;
    jbpToast('已记录打印完成：' + (st.tplName || '') + ' / ' + (st.recName || ''));
    await jbpLoadList();
  }catch(e){ jbpToast('打印记录保存失败：' + e.message, true); }
}

/* ---------- 当前票据 ---------- */
/* 「保存这张票据」的状态：未保存 = 绿底呼吸 + 黄色提示条，已保存 = 一句时间戳。
   以前记录是随点随存（点流水就把选中的记录改写掉），人根本不知道该按什么才安全。 */
function jbpPaintSave(){
  const btn = $('#jbpSaveBtn'), hint = $('#jbpSaveHint'), txt = $('#jbpSaveTxt');
  if(!btn) return;
  const name = JBP.draftName || (JBP.state && JBP.state.recName) || '';
  btn.classList.toggle('dirty', !!JBP.unsaved);
  btn.disabled = !JBP.ready;
  if(txt) txt.textContent = JBP.unsaved ? '保存这张票据' : '保存当前票据';
  if(hint){
    hint.className = 'jbp-savehint' + (JBP.unsaved ? ' warn' : '');
    hint.innerHTML = !JBP.ready
      ? '编辑器还没连上，连上后才能保存。'
      : JBP.unsaved
        ? `⚠ 未保存：新记录「${esc(name)}」只在编辑器里，点上面按钮才存进模板`
        : (JBP.savedAt ? `✓ 已保存 ${esc(JBP.savedAt)}` : '改完点按钮保存；不保存就刷新会丢。');
  }
}

function jbpPaint(){
  const cur = $('#jbpCur');
  if(cur){
    const st = JBP.state;
    if(!st){
      cur.innerHTML = `<div class="jbp-empty">编辑器未就绪…</div>`;
    }else{
      const t = jbpFromTicket();
      cur.innerHTML = `
        <div class="jbp-cur-t">${esc(st.tplName || '—')}${JBP.unsaved ? '<span class="jbp-unsaved">未保存</span>' : ''}</div>
        <div class="jbp-cur-r">记录：${esc(st.recName || '—')}</div>
        <div class="jbp-cur-v">
          <span>${t && t.date ? esc(t.date) : '<i class="muted">无日期</i>'}</span>
          <b>${t && t.amount ? fmt(t.amount) : '<i class="muted">无金额</i>'}</b>
        </div>
        <div class="jbp-cur-p">${t && t.party ? esc(t.party) : '<i class="muted">无收款人</i>'}</div>`;
    }
  }
  const btn = $('#jbpWriteBtn');
  if(btn){
    btn.textContent = '📥 上传流水';
    btn.title = '按票面匹配后弹窗确认，再上传';
  }
  jbpPaintUpHint();
  jbpPaintSave();
  jbpPaintDraft();
  jbpPaintWhy();
  jbpPaintLog();
  jbpDot(JBP.ready);
}

/* 事件：侧栏（绑在 #content 上，只处理本视图） */
function jbpBindOnce2(){
  if(window.__jbpBound2) return;
  window.__jbpBound2 = 1;
  const content = $('#content');
  if(!content) return;
  content.addEventListener('input', e => {
    if(S.view !== 'print') return;
    if(e.target.id === 'jbpQ'){
      JBP.q = e.target.value;
      clearTimeout(jbpBindOnce2._t);
      jbpBindOnce2._t = setTimeout(()=>jbpLoadList(), 300);
      return;
    }
    if(e.target.dataset.jbp){
      if(!JBP.draft) JBP.draft = {};
      const k = e.target.dataset.jbp;
      JBP.draft[k] = (k === 'amount' || k === 'account_id') ? (+e.target.value || 0) : e.target.value;
      /* 勾/取消「未兑现」：日期要跟着锁今天 / 放开，不能显示的和入库的不一致 */
      if(k === 'pending') jbpPaintDraft();
    }
  });
  content.addEventListener('change', e => {
    if(S.view !== 'print') return;
    if(e.target.id === 'jbpAcc'){ JBP.accId = e.target.value; jbpLoadList(); return; }
    if(e.target.id === 'jbpDir'){ JBP.dir = e.target.value || 'out'; jbpLoadList(); return; }
    if(e.target.id === 'jbpFrom'){ JBP.from = e.target.value; jbpLoadList(); return; }
    if(e.target.id === 'jbpTo'){ JBP.to = e.target.value; jbpLoadList(); return; }
    if(e.target.id === 'jbpTpl'){
      JBP.tplPin = e.target.value;      /* 只有这里选了才算「人指定」 */
      JBP.tplId = e.target.value;
      try{ localStorage.setItem('jbPrintTplPin', JBP.tplPin); }catch(_){}
      jbpPaint();
      /* 顺序是「先选流水、再选模板」：流水已经选中了才重填，没选就只是记下模板 */
      if(JBP.src && !JBP.busy) jbpFill(JBP.src);
      return;
    }
    if(e.target.id === 'jbpAI'){ JBP.useAI = e.target.checked; jbpPaint(); return; }
    if(e.target.dataset.jbp && e.target.tagName === 'SELECT'){
      if(!JBP.draft) JBP.draft = {};
      const k = e.target.dataset.jbp;
      JBP.draft[k] = (k === 'account_id') ? (+e.target.value || 0) : e.target.value;
    }
  });
  content.addEventListener('click', e => {
    if(S.view !== 'print') return;
    const b = e.target.closest('[data-act]');
    if(!b) return;
    const act = b.dataset.act;
    if(act === 'jbp-fold'){
      JBP.fold = !JBP.fold;
      $('#jbprint')?.classList.toggle('fold', JBP.fold);
      b.textContent = JBP.fold ? '⟩' : '⟨';
      return;
    }
    if(act === 'jbp-fill'){ jbpFill(+b.dataset.id); return; }
    if(act === 'jbp-ask'){ agentAsk(b.dataset.ctx || ''); return; }
    if(act === 'jbp-ai-tpl'){
      if(!JBP.src){ jbpToast('先在上面点一条要打印的流水', true); return; }
      JBP.useAI = true;
      const c = $('#jbpAI'); if(c) c.checked = true;
      jbpFill(JBP.src, { forceAI: true });
      return;
    }
    if(act === 'jbp-tab'){
      JBP.tab = b.dataset.tab === 'book' ? 'book' : 'print';
      try{ localStorage.setItem('jbPrintTab', JBP.tab); }catch(_){}
      document.querySelectorAll('.jbp-tab').forEach(x => x.classList.toggle('on', x.dataset.tab === JBP.tab));
      document.querySelectorAll('[data-pane]').forEach(x => { x.hidden = (x.dataset.pane !== JBP.tab); });
      if(JBP.tab === 'book') jbpLoadUploads();
      return;
    }
    if(act === 'jbp-up-open'){ jbpUpOpen(); return; }
    if(act === 'jbp-up-undo'){ jbpUpUndo(+b.dataset.id); return; }
    if(act === 'jbp-up-clear'){ jbpUpClear(+b.dataset.id); return; }
    if(act === 'jbp-up-clearall'){ jbpUpClearAll(); return; }
    if(act === 'jbp-reload'){ jbpReloadFrame(); return; }
    if(act === 'jbp-write'){ jbpWrite(); return; }
    if(act === 'jbp-book'){ jbpBook(); return; }
    if(act === 'jbp-save'){ jbpSave(); return; }
    if(act === 'jbp-month'){
      const [f, t] = presetRange('thisMonth');
      JBP.from = f; JBP.to = t;
      const fi = $('#jbpFrom'), ti = $('#jbpTo');
      if(fi) fi.value = f; if(ti) ti.value = t;
      jbpLoadList();
      return;
    }
    if(act === 'jbp-reset'){
      JBP.src = null; JBP.draft = null; JBP.srcSnap = null;
      jbpPaint(); jbpLoadList();
      return;
    }
  });
}

/* 旧版「左侧表单式」打印视图（2026-11-19 版）。2026-12-04 起由下面的
   JBP 新版（整页嵌入桌面版编辑器）接管，这里保留以便回退，不删。
   #print 视图已不再渲染这套 DOM。 */
async function renderPrintLegacy(){
  $('#content').innerHTML = `
  <div class="print-wrap">
    <div class="print-side">
      <div class="pc-head">
        <select id="printTplSel" class="inp"></select>
        <button class="btn sm" data-act="ptpl-new" title="新建模板">＋</button>
        <button class="btn sm danger" data-act="ptpl-del" title="删除模板">✕</button>
      </div>
      <input id="printTplName" class="inp pc-name" placeholder="模板名称" data-act="ptpl-rename">
      <div class="pc-head">
        <select id="printRecSel" class="inp"></select>
        <button class="btn sm" data-act="prec-new" title="新建票据">＋</button>
        <button class="btn sm" data-act="prec-dup" title="复制当前票据">⧉</button>
        <button class="btn sm danger" data-act="prec-del" title="删除票据">✕</button>
      </div>
      <input id="printRecName" class="inp pc-name" placeholder="当前票据名称" data-act="prec-rename">
      <div class="pc-tools">
        <button class="btn sm" data-act="pbg">上传底图</button>
        <button class="btn sm" data-act="pexport">导出</button>
        <button class="btn sm" data-act="pimport">导入</button>
        <button class="btn sm primary" data-act="pprint">🖨 打印</button>
      </div>
      <div class="pc-geo">
        <label>纸宽<input id="printW" type="number" step="0.5" data-geo="w"></label>
        <label>纸高<input id="printH" type="number" step="0.5" data-geo="h"></label>
        <label>上下<input id="printOffY" type="number" step="0.5" data-geo="offy"></label>
        <label>左右<input id="printOffX" type="number" step="0.5" data-geo="offx"></label>
      </div>
      <div class="pc-geo">
        <label style="flex:1">进纸
          <select id="printRot" data-geo="rot">
            <option value="90cw">横放·顺时针 90°</option>
            <option value="180">旋转 180°</option>
            <option value="90ccw">横放·逆时针 90°</option>
            <option value="0">竖放·不旋转</option>
          </select>
        </label>
        <label class="pc-chk"><input type="checkbox" id="printShowBg" data-geo="showbg"> 显示底图</label>
      </div>
      <div class="pc-fields-head">
        <b>字段</b><span class="muted small" id="printStatus"></span>
      </div>
      <div id="printFields" class="pc-fields"></div>
      <div class="pc-foot">
        <button class="btn sm" data-act="pfield-add">+ 字段</button>
        <button class="btn sm" data-act="pfield-check">+ 勾选 ✔</button>
        <span class="muted small" style="margin-left:auto">拖动画布上的文字可调位置</span>
      </div>
      <input type="file" id="printBgFile" accept="image/*" hidden>
      <input type="file" id="printImpFile" accept=".json,application/json" hidden>
    </div>
    <div class="print-main">
      <div class="print-bar">
        <span class="muted small">先普通纸试打，对着灯叠齐看，微调后再放正式单据。打印时纸张选「自定义」、页边距「无」、缩放「100%」。</span>
        <div id="printZoomBar" class="pz">
          <button class="btn sm" data-act="pzoom" data-d="out" title="缩小（Ctrl+滚轮）">−</button>
          <span id="printZoomPct" class="pz-pct" data-act="pzoom" data-d="w" title="点击回到适应宽度">适宽</span>
          <button class="btn sm" data-act="pzoom" data-d="in" title="放大（Ctrl+滚轮）">＋</button>
          <span class="pz-sep"></span>
          <button class="btn sm" data-act="pzoom" data-d="p">整页</button>
          <button class="btn sm" data-act="pzoom" data-d="100" title="按实际尺寸显示">1:1</button>
        </div>
      </div>
      <div class="print-stage-wrap">
        <div id="printStageWrap"><div id="printStage">
          <div id="printPage"><div id="printSheet">
            <img id="printBg" alt="">
          </div></div>
        </div></div>
      </div>
      <div class="print-hint" id="printSelBar"></div>
    </div>
  </div>`;

  if(!PRINT.loaded) await pLoad();
  else { pPaintSide(); pPaintStage(); }
  pBindStage();
}

async function pLoad(tid, recIdx){
  let data;
  try{ data = await api('/api/print/templates'); }
  catch(e){ $('#content').innerHTML = `<div class="card">模板接口不可用：${esc(e.message)}</div>`; return; }
  PRINT.list = data.items || [];
  const hash = (location.hash || '').replace('#', '');
  let want = tid || '';
  if(!want && hash.startsWith('print/')){
    const p = hash.split('/');
    want = p[1] || '';
    if(p[2] !== undefined && p[2] !== '') recIdx = +p[2];
  }
  if(!want){ try{ want = localStorage.getItem('jb.printTpl') || ''; }catch(e){} }
  if(!want || !PRINT.list.some(x => x.id === want)) want = (PRINT.list[0] || {}).id;
  if(!want){
    $('#content').innerHTML = '<div class="card">还没有任何模板。点左侧「＋」新建一套，或从旧版工具「导出」后在这里「导入」。</div>';
    return;
  }
  PRINT.tpl = await api('/api/print/templates/' + want);
  PRINT.rec = (typeof recIdx === 'number' && recIdx >= 0 && recIdx < PRINT.tpl.records.length)
    ? recIdx : PRINT.tpl.active;
  PRINT.sel = -1;
  PRINT.loaded = true;
  try{ localStorage.setItem('jb.printTpl', PRINT.tpl.id); }catch(e){}
  pPaintSide(); pPaintStage();
}

/* 切换模板 / 记录 */
async function pSwitchTpl(id){
  if(!id || (PRINT.tpl && id === PRINT.tpl.id)) return;
  await pQueueSave(true);
  PRINT.sel = -1;
  PRINT.tpl = await api('/api/print/templates/' + id);
  PRINT.rec = PRINT.tpl.active;
  try{ localStorage.setItem('jb.printTpl', id); }catch(e){}
  try{ history.replaceState(null, '', '#print/' + id + '/' + PRINT.rec); }catch(e){}
  pPaintSide(); pPaintStage();
}
async function pSwitchRec(i){
  if(!PRINT.tpl || i < 0 || i >= PRINT.tpl.records.length || i === PRINT.rec) return;
  await pQueueSave(true);
  PRINT.rec = i;
  PRINT.tpl.active = i;
  try{ history.replaceState(null, '', '#print/' + PRINT.tpl.id + '/' + i); }catch(e){}
  pPaintSide(); pPaintStage();
}

function pSel(i){
  PRINT.sel = i;
  $$('#printSheet .pf').forEach(n => n.classList.toggle('sel', +n.dataset.i === i));
  $$('#printFields .plf').forEach(n => n.classList.toggle('sel', +n.dataset.i === i));
  const bar = $('#printSelBar');
  if(!bar) return;
  const f = PRINT.tpl && PRINT.tpl.fields[i];
  if(!f){ bar.innerHTML = ''; return; }
  const auto = (f.auto === 'words' || f.auto === 'figs');
  bar.innerHTML = `已选中 <b>${esc(f.name)}</b>
    <span class="muted">（X ${f.x} / Y ${f.y} / 字号 ${f.size}mm）</span>
    ${auto ? '<span class="muted">自动生成，位置仍可拖</span>' : ''}
    <button class="btn sm" data-act="psize" data-d="-0.2">A−</button>
    <button class="btn sm" data-act="psize" data-d="0.2">A＋</button>`;
}

/* ---- 画布指针交互：拖拽定位 + 双击勾选 ---- */
function pBindStage(){
  const stageWrap = $('.print-stage-wrap');
  if(stageWrap && !stageWrap.dataset.zbound){
    stageWrap.dataset.zbound = '1';
    // Ctrl/⌘ + 滚轮缩放：鼠标在手边，不用去点按钮
    stageWrap.addEventListener('wheel', e => {
      if(S.view !== 'print' || !(e.ctrlKey || e.metaKey)) return;
      e.preventDefault();
      pZoom(e.deltaY < 0 ? 'in' : 'out');
    }, {passive: false});
  }
  const sheet = $('#printSheet');
  if(!sheet || sheet.dataset.bound) return;
  sheet.dataset.bound = '1';
  sheet.addEventListener('pointerdown', e => {
    const el = e.target.closest('.pf');
    if(!el){ pSel(-1); return; }
    if(!PRINT.tpl) return;
    e.preventDefault();
    const i = +el.dataset.i, f = PRINT.tpl.fields[i];
    if(!f) return;
    pSel(i);
    PRINT.drag = {i, sx:e.clientX, sy:e.clientY, x0:f.x, y0:f.y};
    el.classList.add('drag');
    try{ el.setPointerCapture(e.pointerId); }catch(_){}
  });
  sheet.addEventListener('pointermove', e => {
    const d = PRINT.drag; if(!d) return;
    const f = PRINT.tpl.fields[d.i]; if(!f) return;
    const mm = pPxToMm(e.clientX - d.sx, e.clientY - d.sy);
    f.x = Math.round((d.x0 + mm.dx) * 10) / 10;
    f.y = Math.round((d.y0 + mm.dy) * 10) / 10;
    const el = sheet.querySelector(`.pf[data-i="${d.i}"]`);
    if(el) pPlace(el, f, PRINT.tpl.settings);
    const xi = $(`#printFields [data-k="x"][data-i="${d.i}"]`);
    const yi = $(`#printFields [data-k="y"][data-i="${d.i}"]`);
    if(xi) xi.value = f.x;
    if(yi) yi.value = f.y;
    pQueueSave();
  });
  const end = () => {
    if(!PRINT.drag) return;
    const d = PRINT.drag; PRINT.drag = null;
    const el = sheet.querySelector(`.pf[data-i="${d.i}"]`);
    if(el) el.classList.remove('drag');
    pQueueSave(true);
  };
  sheet.addEventListener('pointerup', end);
  sheet.addEventListener('pointercancel', end);
  sheet.addEventListener('dblclick', e => {
    const el = e.target.closest('.pf'); if(!el || !PRINT.tpl) return;
    const f = PRINT.tpl.fields[+el.dataset.i];
    if(!f || f.kind !== 'check') return;
    const rec = PRINT.tpl.records[PRINT.rec];
    rec.values[f.id] = rec.values[f.id] ? '' : '✔';
    pQueueSave(); pPaintStage(); pPaintSide();
  });
}
/* 窗口尺寸变化后重新算适应比例；固定倍数的不动 */
let pResizeTimer = null;
window.addEventListener('resize', () => {
  if(S.view !== 'print' || !PRINT.tpl) return;
  clearTimeout(pResizeTimer);
  pResizeTimer = setTimeout(pFit, 120);
});

/* 屏幕像素位移 → 页面 mm 位移（考虑旋转与预览缩放） */
function pPxToMm(dxPx, dyPx){  const k = PRINT.scale || 1;
  const mmPerPx = 25.4 / 96 / k;
  const rot = PRINT.tpl ? PRINT.tpl.settings.rot : '0';
  const px = dxPx, py = dyPx;
  if(rot === '0') return {dx:px * mmPerPx, dy:py * mmPerPx};
  if(rot === '180') return {dx:-px * mmPerPx, dy:-py * mmPerPx};
  if(rot === '90cw') return {dx:py * mmPerPx, dy:-px * mmPerPx};
  return {dx:-py * mmPerPx, dy:px * mmPerPx};
}

/* ---- 事件 ---- */
async function pAction(act, el){
  const t = PRINT.tpl;
  if(act === 'ptpl-new'){
    const nt = await jpost('/api/print/templates', {
      name: '模板 ' + (PRINT.list.length + 1),
      settings: {w:275, h:90, offx:0, offy:0, rot:'90cw', showbg:true}
    });
    PRINT.loaded = false; await pLoad(nt.id); return;
  }
  if(act === 'ptpl-del'){
    if(!t) return;
    if(PRINT.list.length <= 1){ alert('至少保留一套模板。'); return; }
    if(!confirm(`删除模板「${t.name}」？底图、布局和它的所有票据记录都会一起删掉。`)) return;
    await jdel('/api/print/templates/' + t.id);
    PRINT.loaded = false; await pLoad(); return;
  }
  if(act === 'prec-new'){
    if(!t) return;
    await pQueueSave(true);
    const r = await jpost(`/api/print/templates/${t.id}/records`, {name:'票据 ' + (t.records.length + 1), values:{}});
    PRINT.tpl = await api('/api/print/templates/' + t.id);
    PRINT.rec = r.index; pPaintSide(); pPaintStage(); return;
  }
  if(act === 'prec-dup'){
    if(!t) return;
    await pQueueSave(true);
    const cur = PRINT.tpl.records[PRINT.rec];
    const r = await jpost(`/api/print/templates/${t.id}/records`,
      {name: (cur.name || '票据') + '(副本)', values: cur.values || {}});
    PRINT.tpl = await api('/api/print/templates/' + t.id);
    PRINT.rec = r.index; pPaintSide(); pPaintStage(); return;
  }
  if(act === 'prec-del'){
    if(!t) return;
    if(t.records.length <= 1){ alert('至少保留一条票据。'); return; }
    if(!confirm(`删除「${t.records[PRINT.rec].name}」？`)) return;
    await jdel(`/api/print/templates/${t.id}/records/${PRINT.rec}`);
    PRINT.tpl = await api('/api/print/templates/' + t.id);
    PRINT.rec = PRINT.tpl.active; pPaintSide(); pPaintStage(); return;
  }
  if(act === 'pbg'){ $('#printBgFile').click(); return; }
  if(act === 'pexport'){
    const all = [];
    for(const x of PRINT.list) all.push(await api('/api/print/templates/' + x.id));
    const blob = new Blob([JSON.stringify({v:2, templates:all}, null, 1)], {type:'application/json'});
    const a = document.createElement('a');
    const d = new Date();
    a.href = URL.createObjectURL(blob);
    a.download = `票据模板_${d.getFullYear()}${String(d.getMonth()+1).padStart(2,'0')}${String(d.getDate()).padStart(2,'0')}.json`;
    document.body.appendChild(a); a.click();
    setTimeout(()=>{ URL.revokeObjectURL(a.href); a.remove(); }, 800);
    return;
  }
  if(act === 'pimport'){ $('#printImpFile').click(); return; }
  if(act === 'pprint'){ pPrintNow(); return; }
  if(act === 'pfield-add' || act === 'pfield-check'){
    if(!t) return;
    const isCheck = act === 'pfield-check';
    await pQueueSave(true);
    await jpost(`/api/print/templates/${t.id}/fields`, {
      name: isCheck ? '勾选' : '新字段', x:20, y:20, size: isCheck ? 3.6 : 3.2,
      kind: isCheck ? 'check' : null, def: isCheck ? '✔' : ''
    });
    PRINT.tpl = await api('/api/print/templates/' + t.id);
    pPaintSide(); pPaintStage(); return;
  }
  if(act === 'pzoom'){ pZoom(el.dataset.d); return; }
  if(act === 'psize'){
    const f = PRINT.tpl && PRINT.tpl.fields[PRINT.sel];
    if(!f) return;
    const d = parseFloat(el.dataset.d) || 0;
    f.size = Math.min(30, Math.max(1, Math.round((f.size + d) * 10) / 10));
    pQueueSave(); pPaintStage(); pPaintSide(); return;
  }
}

function pPrintNow(){
  const t = PRINT.tpl; if(!t) return;
  pQueueSave(true);
  const {pw, ph} = pPageSize(t);
  let stl = $('#printPageStyle');
  if(!stl){ stl = document.createElement('style'); stl.id = 'printPageStyle'; document.head.appendChild(stl); }
  stl.textContent = `@page{size:${pw}mm ${ph}mm;margin:0}`;
  setTimeout(() => window.print(), 150);
}

function pOnFieldEdit(e){
  const el = e.target.closest('[data-k]');
  if(!el || !PRINT.tpl) return;
  const k = el.dataset.k, i = +el.dataset.i;
  const t = PRINT.tpl, f = t.fields[i];
  if(!f) return;
  const rec = t.records[PRINT.rec] || (t.records[PRINT.rec] = {name:'票据', values:{}});
  if(!rec.values) rec.values = {};
  if(k === 'on'){ f.on = el.checked; pQueueSave(); pPaintStage(); pPaintSide(); }
  else if(k === 'name'){ f.name = el.value; pQueueSave(); pPaintStage(); }
  else if(k === 'val'){
    if(f.kind === 'check') rec.values[f.id] = el.checked ? '✔' : '';
    else rec.values[f.id] = el.value;
    pQueueSave(); pPaintStage();
  }
  else if(k === 'x'){ f.x = parseFloat(el.value) || 0; pQueueSave(); pPaintStage(); }
  else if(k === 'y'){ f.y = parseFloat(el.value) || 0; pQueueSave(); pPaintStage(); }
  else if(k === 'size'){ f.size = parseFloat(el.value) || 3; pQueueSave(); pPaintStage(); }
  else if(k === 'fx'){ pSel(i); }
  else if(k === 'type'){
    const v = el.value;
    f.kind = v === 'check' ? 'check' : null;
    f.auto = null; f.autoSrc = false;
    if(v === 'src') f.autoSrc = true;
    else if(v === 'words') f.auto = 'words';
    else if(v === 'figs') f.auto = 'figs';
    else if(v === 'wordsin') f.auto = 'wordsin';
    if(v === 'check' && !rec.values[f.id]) rec.values[f.id] = '✔';
    if(f.autoSrc) t.fields.forEach(o => { if(o !== f) o.autoSrc = false; });
    pQueueSave(true); pPaintSide(); pPaintStage();
  }
  else if(k === 'del'){
    if(!confirm(`删除字段「${f.name}」？`)) return;
    (async () => {
      await pQueueSave(true);
      await jdel(`/api/print/templates/${t.id}/fields/${f.id}`);
      PRINT.tpl = await api('/api/print/templates/' + t.id);
      PRINT.sel = -1; pPaintSide(); pPaintStage();
    })();
  }
}

function pBindPrint(){
  const content = $('#content');
  if(!content || content.dataset.pbound) return;
  content.dataset.pbound = '1';
  content.addEventListener('input', e => {
    if(S.view !== 'print') return;
    if(e.target.closest('#printFields')) return pOnFieldEdit(e);
    if(e.target.id === 'printTplName'){
      if(PRINT.tpl){ PRINT.tpl.name = e.target.value; pQueueSave(); pPaintSide(); }
      return;
    }
    if(e.target.id === 'printRecName'){
      if(PRINT.tpl){
        const r = PRINT.tpl.records[PRINT.rec];
        if(r){ r.name = e.target.value; pQueueSave(); pPaintSide(); }
      }
      return;
    }
    const geo = e.target.dataset.geo;
    if(geo && PRINT.tpl){
      const st = PRINT.tpl.settings;
      if(geo === 'rot') st.rot = e.target.value;
      else if(geo === 'showbg') st.showbg = e.target.checked;
      else st[geo] = parseFloat(e.target.value) || 0;
      pQueueSave(); pPaintStage();
    }
  });
  content.addEventListener('change', async e => {
    if(S.view !== 'print') return;
    if(e.target.id === 'printTplSel') return void pSwitchTpl(e.target.value);
    if(e.target.id === 'printRecSel') return void pSwitchRec(+e.target.value);
    if(e.target.id === 'printRot'){
      if(PRINT.tpl){ PRINT.tpl.settings.rot = e.target.value; pQueueSave(); pPaintStage(); }
      return;
    }
    if(e.target.id === 'printShowBg'){
      if(PRINT.tpl){ PRINT.tpl.settings.showbg = e.target.checked; pQueueSave(); pPaintStage(); }
      return;
    }
    if(e.target.id === 'printBgFile' && e.target.files.length){
      const fd = new FormData();
      fd.append('file', e.target.files[0]);
      try{
        const r = await fetch('/api/print/bg', {method:'POST', body:fd});
        if(!r.ok) throw new Error('上传失败');
        const d = await r.json();
        PRINT.tpl.bg = d.bg;
        pQueueSave(true); pPaintStage();
      }catch(err){ alert('底图上传失败：' + err.message); }
      e.target.value = '';
      return;
    }
    if(e.target.id === 'printImpFile' && e.target.files.length){
      try{
        const txt = await e.target.files[0].text();
        const d = JSON.parse(txt);
        const r = await jpost('/api/print/import', {templates: d.templates || d, mode:'merge'});
        alert(`已导入 ${r.count} 套模板（同名覆盖）。`);
        PRINT.loaded = false; await pLoad();
      }catch(err){ alert('导入失败：' + err.message); }
      e.target.value = '';
      return;
    }
    if(e.target.closest('#printFields')) return pOnFieldEdit(e);
    const geo = e.target.dataset.geo;
    if(geo === 'rot' && PRINT.tpl){
      PRINT.tpl.settings.rot = e.target.value; pQueueSave(); pPaintStage();
    }
  });
  content.addEventListener('click', e => {
    if(S.view !== 'print') return;
    const b = e.target.closest('[data-act]');
    if(b) pAction(b.dataset.act, b);
  });
}

boot();
