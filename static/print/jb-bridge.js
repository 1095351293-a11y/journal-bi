/* ============================================================
   票据打印编辑器 ↔ 日记账 的桥
   ------------------------------------------------------------
   编辑器本身仍是那个单文件工具的完整版（拖拽、多页、底图对齐、
   导出 PDF 全都在），这层只做三件事：

   1) 模板存储从 localStorage 搬到服务端：编辑器每次存盘，顺手
      POST /api/print/sync 一份，换机器/换浏览器都还在。
   2) 进来先用服务端模板覆盖本地，保证看到的是最新校准版。
   3) 和父窗口（日记账 #print 视图）用 postMessage 交换数据：
      做账 → 打印：父窗口发 jb-fill，把流水金额/日期/收款人填进当前票据
      打印 → 做账：父窗口发 jb-ask 取回已填内容，再决定写成流水
   ============================================================ */
(function(){
  var API = '/api/print';
  var mute = false;            /* import 期间不往回写，避免自己覆盖自己 */
  var booting = true;          /* 首次载入完成前不收脏数据（见 dirty） */
  var pending = {};            /* id -> 模板（待同步） */
  var timer = null;
  var lastSync = '';
  var ready = false;

  /* ---- 票据草稿 ----
     点一条流水 = 在模板里新建一条记录（名字取摘要），但**不往服务端落盘**，
     等人在左边点「保存这张票据」才存。以前 jb-fill 直接 setValues 当前记录，
     用户选中的「记录 12」当场被覆盖 —— 这才是真正的投诉点。
     holdSync 只拦服务端同步；localStorage 照旧写（编辑器自己的自动保存不能瞎，
     桥接层也靠它兜住拖动字段这类改动）。刷新页面时 jb-bridge 会用服务端覆盖本地，
     所以「没保存的草稿刷新就没了」这件事是自洽的。 */
  var holdSync = false;
  var draft = { idx:-1, name:'', tplId:'' };
  var heldIds = {};               /* 草稿期被拦下的模板 id（保存时一并补推，别丢改过的别的模板） */

  function parent(){ try{ return window.parent !== window ? window.parent : null; }catch(e){ return null; } }
  function toParent(msg){ var p = parent(); if(p){ try{ p.postMessage(msg, '*'); }catch(e){} } }
  function toast(msg){ if(window.TPLAgent && TPLAgent.toast) {} }

  /* ---- bg 路径：服务端只认 assets/ 与 file/ 前缀，编辑器要能直接当 URL 用 ---- */
  function bgToServer(v){
    if(typeof v !== 'string' || !v) return v;
    var m = v.match(/^\/api\/print\/bg\/(.+)$/);
    if(m) return m[1];
    return v;                       /* dataURL / 外链原样发，服务端会把 dataURL 落盘 */
  }
  function bgToEditor(v){
    if(typeof v !== 'string' || !v) return v;
    if(/^(assets|file)\//.test(v)) return API + '/bg/' + v;
    return v;
  }

  /* ---- 编辑器模板 → 服务端模板 ---- */
  function pack(t){
    var o = JSON.parse(JSON.stringify(t));
    o.bg = bgToServer(o.bg);
    (o.extraPages || []).forEach(function(p){ p.bg = bgToServer(p.bg); });
    /* value 是运行期值，服务端只存 records.values，别把屏幕值写进字段定义 */
    delete o.__v;
    return o;
  }
  function unpack(t){
    var o = JSON.parse(JSON.stringify(t));
    o.bg = bgToEditor(o.bg);
    (o.extraPages || []).forEach(function(p){ p.bg = bgToEditor(p.bg); });
    (o.fields || []).forEach(function(f){ delete f.value; });   /* 记录值只在 records 里 */
    return o;
  }

  /* ---- 字段联动语义：服务端没标 map 时按名字推断，省得每套模板手点一遍 ----
     与 print_ai.py 的 RULES、app.js 的 JBP_RULES 同一套；'-' = 显式不联动。 */
  var RULES = [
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
  function guessMap(f){
    if(f.map === '-') return '-';
    if(f.map) return f.map;
    if(f.auto === 'words') return 'words';
    if(f.auto === 'figs') return 'figs';
    if(f.kind === 'check') return '';
    var nm = String(f.name || '');
    for(var i = 0; i < RULES.length; i++){ if(RULES[i][0].test(nm)) return RULES[i][1]; }
    return '';
  }
  function ensureMaps(list){
    (list || []).forEach(function(t){
      (t.fields || []).forEach(function(f){ f.map = guessMap(f); });
    });
    return list;
  }

  /* ---- 同步到服务端 ---- */
  function flush(){
    var list = Object.keys(pending).map(function(k){ return pending[k]; });
    pending = {};
    if(!list.length) return;
    var payload = { templates: list.map(pack) };
    var sig = JSON.stringify(payload).length + ':' + list.map(function(t){ return t.id; }).join(',');
    fetch(API + '/sync', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    }).then(function(r){ return r.json(); }).then(function(d){
      lastSync = new Date().toLocaleTimeString('zh-CN', {hour12:false});
      toParent({ type:'jb-saved', at:lastSync, ok:true, count:(d.items||[]).length, ids:(d.items||[]).map(function(x){return x.id;}) });
    }).catch(function(e){
      toParent({ type:'jb-saved', ok:false, error:String(e && e.message || e) });
    });
  }
  function dirty(t){
    /* 首次载入完成前一律不上报：编辑器 initTemplates 会先给内置种子模板
       （makeCheckTemplate 之类）随机 id 存盘，那批不是用户数据。以前它们
       赶在 fetch 返回前进了 pending，flush 之后就成了服务端上第二份「默认支票」。
       同名去重只能遮住界面，文件却越堆越多。 */
    if(booting || mute || !t || !t.id) return;
    if(holdSync){ heldIds[t.id] = 1; return; }   /* 草稿期一律不推服务端，等「保存票据」再一并推 */
    pending[t.id] = JSON.parse(JSON.stringify(t));
    clearTimeout(timer);
    timer = setTimeout(flush, 700);
  }

  /* ---- 编辑器里删模板 = 本地删 + 服务端删 ----
     编辑器只清 localStorage（桌面版遗留行为），服务端那份 JSON 还在，
     刷新时 loadFromServer 全量读回来 —— 这就是「删了模板刷新又回来」。
     editor.html 在 UI 删除和 op:'delete' 两处都调这里。 */
  function deleted(id){
    if(!id) return;
    delete pending[id];
    fetch(API + '/templates/' + encodeURIComponent(id), { method:'DELETE' })
      .then(function(r){ return r.json(); })
      .then(function(d){
        toParent({ type:'jb-deleted', ok:true, id:id, name:(d && d.name) || '' });
        lastSync = new Date().toLocaleTimeString('zh-CN', {hour12:false});
        state();
      })
      .catch(function(e){
        toParent({ type:'jb-deleted', ok:false, id:id, error:String(e && e.message || e) });
      });
  }

  /* ---- 状态广播 ---- */
  function state(){
    var s = null;
    try{ s = window.__JB_READ__ ? window.__JB_READ__() : null; }catch(e){}
    if(s) toParent({ type:'jb-state', state:s });
  }

  window.__JB__ = { dirty: dirty, deleted: deleted, state: state, mute: function(v){ mute = !!v; }, flush: flush,
                    save: saveNow, dropDraft: dropDraft,
                    holding: function(){ return holdSync; } };

  /* ---- 载入服务端模板（服务端为空就沿用编辑器自带的 6 套内置模板） ----
     注意：失败必须往外抛，不能在这里吞掉 —— 以前 catch 里直接 return -1，
     外层以为没事，永远不发 jb-ready，日记账那边就表现成「点流水没反应」。 */
  function loadFromServer(){
    return fetch(API + '/templates').then(function(r){
      if(!r.ok) throw new Error('HTTP ' + r.status);
      return r.json();
    }).then(function(d){
      var items = (d.items || []);
      if(!items.length) return 0;
      return Promise.all(items.map(function(it){
        return fetch(API + '/templates/' + encodeURIComponent(it.id)).then(function(r){
          if(!r.ok) throw new Error(it.id + ' HTTP ' + r.status);
          return r.json();
        });
      })).then(function(full){
        /* 服务端为准，本地不再往回灌。
           以前这里会把「本地独有、服务端没有」的模板按名称追加进来 —— 编辑器
           localStorage 里的残留因此被重新塞回服务端，删掉的模板刷新后又活过来。
           真要迁移本地数据，URL 加 ?fromlocal=1 手动开一次。 */
        var list = full.slice();
        if(/[?&]fromlocal=1/.test(location.search)){
          var have = {};
          full.forEach(function(t){ have[t.name] = 1; });
          try{
            var idx = JSON.parse(localStorage.getItem('checkPrintTemplate_index_v2') || '[]');
            idx.forEach(function(m){
              if(!m || have[m.name]) return;
              var raw = localStorage.getItem('checkPrintTemplate_tpl_' + m.id);
              if(raw){ try{ list.push(JSON.parse(raw)); }catch(e){} }
            });
          }catch(e){}
        }
        return importAll(list, new URLSearchParams(location.search));
      });
    });
  }

  function importAll(list, params){
    var clean = ensureMaps(list.map(unpack));
    // 在第一次渲染前选中服务端已保存的记录，不经过 jb-fill（会生成草稿）。
    var openIndex = 0;
    if(params && params.has('tpl')){
      openIndex = clean.findIndex(function(t){ return t.id === params.get('tpl'); });
      if(openIndex < 0) throw new Error('指定模板不存在');
      var t = clean[openIndex], rid = params.get('rid');
      var index = rid ? t.records.findIndex(function(r){ return r.rid === rid; }) : Number(params.get('rec'));
      if(!Number.isInteger(index) || !t.records[index]) throw new Error('指定票据不存在');
      t.active = index;
    }
    /* 载入直接替换全部模板，之前在途的脏数据（种子模板、旧本地模板）一律作废 */
    pending = {};
    clearTimeout(timer);
    /* 编辑器的 import 只认 {json:字符串} 或 {data:{templates:[...]}}，
       传 {templates:[...]} 它会抛「需要 {json} 字符串…」，一套模板都进不去，
       于是后面 switch 到服务端 id 必然报「模板不存在」——票面永远空白。 */
    var r = window.TPLAgent.exec([{ op:'import', openIndex:openIndex, json: JSON.stringify(clean) }]);
    var one = r && r[0] || {};
    if(!one.ok){
      r = window.TPLAgent.exec([{ op:'import', openIndex:openIndex, data:{ templates: clean } }]);
      one = r && r[0] || {};
    }
    if(!one.ok){
      mute = false;
      booting = false;
      toParent({ type:'jb-error', message:'模板载入失败：' + (one.error || '未知原因') });
      return -1;
    }
    mute = true;
    booting = false;
    setTimeout(function(){ mute = false; }, 900);
    /* 导入完成后再回报最终选中的模板和记录。 */
    ready = true;
    toParent({ type:'jb-ready', count: clean.length, ids: clean.map(function(t){ return t.id; }) });
    state();
    return clean.length;
  }

  /* ---- 父窗口指令 ---- */
  function idToNameMap(){
    /* 编辑器内部的 setValues 只认「字段名」；外层按 id 传更稳，这里转一道 */
    var snap = window.__JB_READ__ ? window.__JB_READ__() : null;
    var m = {};
    if(snap) snap.fields.forEach(function(f){ m[f.id] = f.name; });
    return m;
  }
  /* ---- 草稿：建一条、丢一条 ---- */
  function markDirty(on){
    try{
      var b = document.getElementById('recSave');
      if(b){
        b.classList.toggle('dirty', !!on);
        b.textContent = on ? '保存票据 •' : '保存票据';
        b.title = on ? '这张票据还没保存，点这里存到服务器' : '把当前这张票据存到服务器（不点保存，刷新就没了）';
      }
    }catch(e){}
  }
  /* 丢掉上一条没保存的草稿记录。只删「名字还对得上」的那条 ——
     用户中途改过名或手动删过记录时，宁可留着也不误删正经票据。 */
  function dropDraft(){
    if(draft.idx < 0){ return; }
    var idx = draft.idx, nm = draft.name, tid = draft.tplId;
    draft.idx = -1; draft.name = ''; draft.tplId = '';
    try{
      var snap = window.__JB_READ__ ? window.__JB_READ__() : null;
      if(!snap || !snap.records || snap.records.length <= 1) return;
      if(tid && snap.tplId && tid !== snap.tplId) return;     /* 已经切到别的模板了，别乱删 */
      var r = snap.records[idx];
      if(!r || String(r.name) !== String(nm)) return;
      window.TPLAgent.exec([{ op:'deleteRecord', tpl: snap.tplId, record: idx }]);
      toParent({ type:'jb-draft', unsaved:false, dropped:true, name:nm });
    }catch(e){}
  }
  /* 人点「保存票据」：把内存里这份模板（含刚建的记录）推一次服务端。
     注意 TPLAgent.exec 返回的是 [{i,op,ok,result|error}] 包装，真值在 .result 里 */
  function saveNow(){
    if(!window.TPLAgent){ toParent({ type:'jb-saved', ok:false, error:'编辑器还没就绪（TPLAgent 未加载）' }); return; }
    var name = draft.name || '';
    var err = '';
    try{
      var r = window.TPLAgent.exec([{ op:'save' }]);
      var one = (r && r[0]) || {};
      if(!one.ok) err = one.error || '编辑器拒绝保存';
      var rr = one.result || {};
      if(rr.name) name = rr.name;
    }catch(e){ err = String(e && e.message || e); }
    var t = null;
    try{
      var g = window.TPLAgent.exec([{ op:'get' }]);
      t = (g && g[0] && g[0].ok && g[0].result) || null;
    }catch(e){}
    holdSync = false;
    draft.idx = -1; draft.name = ''; draft.tplId = '';
    markDirty(false);
    /* 草稿期间改过的别的模板（拖过坐标之类）也一起补推，不让人白改 */
    try{
      Object.keys(heldIds).forEach(function(id){
        if(t && id === t.id) return;
        var o = window.TPLAgent.exec([{ op:'get', tpl:id }]);
        var ot = (o && o[0] && o[0].ok && o[0].result) || null;
        if(ot && ot.id) pending[ot.id] = ot;
      });
    }catch(e){}
    heldIds = {};
    if(t && t.id){
      pending[t.id] = t;
      flush();                       /* flush 成功会自己回 jb-saved */
    }else{
      toParent({ type:'jb-saved', ok:false, error: err || '取不到当前模板' });
    }
    toParent({ type:'jb-draft', unsaved:false, saved:true, name:name });
    state();
  }

  function applyFill(d){
    /* d: {tplId?, values:{字段id 或 字段名: 值}, newRecord?: 记录名} */
    if(!window.TPLAgent){
      toParent({ type:'jb-error', message:'编辑器还没就绪（TPLAgent 未加载），票面填不了' });
      return;
    }
    var tpl = d.tplId || '';
    var isNew = !!d.newRecord;
    /* 先收走上一张没保存的草稿 —— 必须在 switch 之前做，切换后已经不在那个模板上了 */
    if(isNew) dropDraft();
    if(tpl){
      var sw = window.TPLAgent.exec([{ op:'switch', tpl: tpl }]);
      if(!sw[0] || !sw[0].ok){
        toParent({ type:'jb-error', message:'切不到模板 ' + tpl + '：' + ((sw[0] && sw[0].error) || '模板不存在') });
        return;
      }
    }
    /* 点一条流水 = 新建一张票据，名字取摘要。以前是往当前记录里 setValues，
       用户正选中的「记录 12」当场被改写，等于把别人的票删了。 */
    if(isNew){
      var nm = String((typeof d.newRecord === 'string' ? d.newRecord : ((d.newRecord && d.newRecord.name) || '')) || '').trim();
      holdSync = true;                               /* 从现在起不推服务端，等「保存票据」 */
      /* 在途的旧快照要扔掉：700ms 防抖的 flush 还在排队的话，会把「未保存」又写成「已保存」 */
      clearTimeout(timer);
      pending = {};
      var cur0 = null;
      try{ cur0 = window.__JB_READ__ ? window.__JB_READ__() : null; }catch(e){}
      var ar = window.TPLAgent.exec([{ op:'addRecord', tpl: tpl || (cur0 && cur0.tplId) || '',
                                       name: nm || ('票据 ' + new Date().toLocaleString('zh-CN', {hour12:false})) }]);
      var one = (ar && ar[0]) || {};
      if(!one.ok){
        holdSync = false;
        toParent({ type:'jb-error', message:'新建记录失败：' + (one.error || '未知原因') });
        return;
      }
      var nr = one.result || {};
      draft.idx = (typeof nr.index === 'number' && nr.index >= 0) ? nr.index : -1;
      draft.name = String(nr.name || nm || '');
      draft.tplId = tpl || (cur0 && cur0.tplId) || '';
      markDirty(true);
      toParent({ type:'jb-draft', unsaved:true, idx:draft.idx, name:draft.name });
      state();                                       /* 让外层「当前票据」立刻显示新记录名 */
    }
    /* setValues 内部是 name2id(字段名→id)，按 id 传会被整批无声丢掉，
       所以先按「目标模板自己的字段表」把 id 翻成名字。
       同名字段（客户联/银行联两处同名栏）走 setValuesById 按 id 逐个填。 */
    var cur = null;
    try{ cur = window.__JB_READ__ ? window.__JB_READ__() : null; }catch(e){}
    var fs = (cur && cur.fields) || [];
    var byId = {}, byName = {}, miss = [], byIdVals = {};
    fs.forEach(function(f){ byId[f.id] = f.name; });
    Object.keys(d.values || {}).forEach(function(k){
      var v = d.values[k];
      v = (v === null || v === undefined) ? '' : String(v);
      if(byId[k]){ byIdVals[k] = v; byName[byId[k]] = v; }
      else if(fs.some(function(f){ return f.name === k; })) byName[k] = v;
      else miss.push(k);
    });
    var n = Object.keys(byName).length;
    if(!n){
      toParent({ type:'jb-filled', ok:false, applied:0,
                 errors:['这套模板里没有可对应的栏位' + (miss.length ? '（' + miss.join('、') + '）' : '')] });
      return;
    }
    var res = window.TPLAgent.exec([{ op:'setValues', values: byName }]);
    var ok = !!(res[0] && res[0].ok);
    /* 再按 id 补一遍：同名的第二处只有这条路填得上。旧版编辑器没这个 op 就跳过 */
    if(ok && Object.keys(byIdVals).length){
      try{
        var r2 = window.TPLAgent.exec([{ op:'setValuesById', values: byIdVals }]);
        if(r2 && r2[0] && !r2[0].ok) ok = false;
      }catch(e){ /* 没有这个 op：老编辑器，同名第二处留空，不算失败 */ }
    }
    toParent({ type:'jb-filled', ok:ok, applied:n, tplName:(cur && cur.tplName) || '',
               missed:miss, errors: ok ? [] : [String((res[0] && res[0].error) || 'setValues 失败')] });
    state();
  }

  function applyNewRecord(d){
    var res = window.TPLAgent.exec([{ op:'addRecord', name:d.name || '新记录', values:d.values || {} }]);
    toParent({ type:'jb-newrecord', ok: !!(res[0] && res[0].ok), result: res[0] });
    state();
  }

  function applyValuesByName(d){
    var res = window.TPLAgent.exec([{ op:'setValues', values:d.values || {} }]);
    toParent({ type:'jb-filled', ok: !!(res[0] && res[0].ok), errors: res[0] && !res[0].ok ? [res[0].error] : [] });
    state();
  }

  window.addEventListener('message', function(e){
    var d = e.data;
    if(!d || !d.type) return;
    try{
      switch(d.type){
        case 'jb-ask':        state(); break;
        case 'jb-fill':       applyFill(d); break;
        case 'jb-save':       saveNow(); break;
        case 'jb-dropdraft':  dropDraft(); state(); break;
        case 'jb-fillByName': applyValuesByName(d); break;
        case 'jb-newrecord':  applyNewRecord(d); break;
        case 'jb-switch':     window.TPLAgent.exec([{ op:'switch', tpl:d.tplId }]); state(); break;
        case 'jb-import':     importAll(d.templates || []); break;
        case 'jb-reload':     loadFromServer(); break;
        case 'jb-print':      window.TPLAgent.exec([{ op:'print' }]); break;
      }
    }catch(err){
      toParent({ type:'jb-error', message:String(err && err.message || err) });
    }
  });

  /* 浏览器只通知打印窗口关闭，是否成功出纸由用户确认。 */
  window.addEventListener('beforeprint',function(){toParent({type:'jb-printing',state:window.__JB_READ__()})});
  window.addEventListener('afterprint', function(){
    setTimeout(function(){ toParent({ type:'jb-printed' }); state(); }, 400);
  });

  /* 编辑器内切换模板/记录、改值都会走到 renderRecordUI → __JB__.state()，这里再兜一层
     定时器：万一某些改动没触发 UI 重绘，也不至于丢同步 */
  setInterval(function(){ if(ready) state(); }, 2500);

  /* 用 Promise.resolve().then(...) 起链：loadFromServer 里第一句就是 fetch()，
     万一环境里没有 fetch（或同步抛错），普通 .catch 接不住，桥会「静默死掉」，
     外层永远等不到握手。这样包一层，任何同步异常都会走到 catch 里报出来。 */
  Promise.resolve().then(loadFromServer).then(function(n){
    if(n > 0) return;                    /* importAll 里已经发过 jb-ready */
    /* 服务端没有模板 = 用编辑器自带的那些；照样算就绪，否则外层永远等不到握手 */
    ready = true;
    booting = false;                      /* 之后的操作是该存盘的，别再拦 */
    toParent({ type:'jb-ready', count: 0, builtin: true });
    state();
  }).catch(function(e){
    if(new URLSearchParams(location.search).has('tpl')){
      toParent({ type:'jb-open-error', message:String(e && e.message || e) });
      return;
    }
    /* 取模板失败也别卡死：内置模板能填能打印，只是没同步到服务端 */
    ready = true;
    booting = false;
    toParent({ type:'jb-ready', count: 0, builtin: true });
    toParent({ type:'jb-error', message:'服务端模板没取到，先用编辑器自带的：「'
      + String(e && e.message || e) + '」' });
    state();
  });
  toParent({ type:'jb-boot' });
})();
