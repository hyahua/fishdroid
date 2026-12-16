/* ============================================================
   app.js —— 启动、连接、四区底栏路由、数据加载
   约束：不后台轮询重建表单；保存后重新 GET；401/403 才回连接页
   ============================================================ */
(function (global) {
  'use strict';

  var UI = global.UI, API = global.API, Pages = global.Pages;
  var $ = UI.$;

  var VIEWS = {
    overview: ['总览', '运行状态与今日概览'],
    accounts: ['账号', '账号、模板、词库与全局配置'],
    template: ['账号模板', '未单独设置的账号将继承模板'],
    global: ['配置', '影响所有账号的通用行为'],
    reel: ['收竿词库', '收竿时随机抽取的句子'],
    commands: ['群指令', '关键词映射与自动回复'],
    api: ['接口调试', '请求、连接信息与自查'],
    message: ['发消息', '选择账号与目标群'],
    logs: ['日志', '后端日志 · 只影响显示'],
    offerings: ['献祭', '今日汇总 · 统计口径 · 供奉榜']
  };
  var TAB_OF = { message:'message', overview: 'overview', logs: 'logs', offerings: 'offerings' };
  var ACCOUNT_GROUP = ['accounts', 'global', 'template', 'reel', 'commands', 'api'];

  var current = 'overview';
  var rendered = {};
  var searchQuery = '';
  var lastLogLines = 200;

  /* ---------- 设置项搜索 ---------- */
  function filterFields() {
    var host = current === 'template' ? $('#tplHost') : (current === 'global' ? $('#globalHost') : null);
    if (!host) return;
    var q = searchQuery.trim().toLowerCase();
    var total = 0;
    UI.$$('.card', host).forEach(function (card) {
      var shown = 0;
      UI.$$('.fld', card).forEach(function (f) {
        var hit = (current !== 'template' || Pages.template.matches(f)) &&
          (!q || (f.dataset.key + ' ' + f.textContent).toLowerCase().indexOf(q) >= 0);
        f.style.display = hit ? '' : 'none';
        if (hit) shown++;
      });
      card.style.display = shown ? '' : 'none';
      total += shown;
      var chip = card.querySelector('.chip');
      if (chip) {
        if (!chip.dataset.full) chip.dataset.full = chip.textContent;
        chip.textContent = shown + ' 项';
      }
    });
    var tip = host.querySelector('.search-empty');
    if (!tip) {
      tip = UI.el('div', 'empty');
      tip.classList.add('search-empty');
      host.appendChild(tip);
    }
    tip.textContent = q ? '没有匹配「' + searchQuery.trim() + '」的设置项' : '';
    if (!q) tip.textContent = '该筛选下没有字段';
    tip.style.display = (!total) ? '' : 'none';
  }

  function setConn(text, cls) {
    var n = $('#connState');
    if (n) { n.textContent = text; n.className = 'dot' + (cls ? ' ' + cls : ''); }
    var chip = $('#chipMode'); if (chip) { chip.textContent = text; chip.className = 'chip'; }
    var env = $('#envMode'); if (env) env.textContent = text;
    var av = $('#avatarText');
    if (av) av.textContent = (API.state.base || API.state.token || 'F').replace(/^https?:/, '').replace(/[^\w]/g, '').slice(0, 1).toUpperCase() || 'F';
  }

  function pad2(n) { return (n < 10 ? '0' : '') + n; }
  function hhmm() {
    var d = new Date();
    return pad2(d.getHours()) + ':' + pad2(d.getMinutes());
  }
  function uptimeText(sec) {
    if (sec == null || isNaN(sec)) return '—';
    var d = Math.floor(sec / 86400), h = Math.floor(sec % 86400 / 3600), m = Math.floor(sec % 3600 / 60);
    return (d ? d + 'd' : '') + h + 'h' + m + 'm';
  }
  function updateBrand() {
    var t = $('#brandTime'); if (t) t.textContent = hhmm();
    var up = $('#brandUptime');
    var st = API.state.status;
    if (up) up.textContent = st && st.uptime != null ? uptimeText(st.uptime) : '—';
    var on = $('#brandOnline');
    if (on) {
      var total = 0, active = 0;
      if (st && st.accounts && st.accounts.length) {
        total = st.accounts.length;
        st.accounts.forEach(function (a) { if (a.hub_connected !== false) active++; });
      } else if (API.state.cfg) {
        total = API.state.cfg.accounts.length;
        API.state.cfg.accounts.forEach(function (a) { if (a.merged.enabled) active++; });
      }
      on.textContent = (st ? active + ' / ' + total + ' 个账号在线' : total + ' 个账号 · 等待运行态');
    }
  }

  function applyMeta(cfg) {
    var env = $('#envTarget');
    if (env) env.textContent = API.state.mode === 'online' ? (API.state.base || '同源 /api/config') : '内置示例数据';
    var badge = $('#badgeAccounts'); if (badge) badge.textContent = String(cfg.accounts.length);
    updateBrand();
  }

  /* ---------- 辅助数据（失败不阻塞） ---------- */
  var offerRequest = 0;
  function fetchToday() {
    var id = ++offerRequest;
    return API.getOfferings().then(function (data) {
      if (id === offerRequest) API.state.offerings = data;
    }).catch(function () {
      if (id === offerRequest) API.state.offerings = null;
    });
  }
  function refreshToday() {
    if (current !== 'offerings' || document.hidden || API.state.mode !== 'online') return;
    fetchToday().then(function () {
      if (current === 'offerings' && API.state.cfg) renderPage('offerings', API.state.cfg);
    });
  }
  function refreshAux() {
    var tasks = [
      API.getStatus().then(function (d) { API.state.status = d; }).catch(function () { API.state.status = null; }),
      API.getLiveAccounts().then(function (d) { API.state.liveAccounts = d; }).catch(function () { API.state.liveAccounts = null; }),
      fetchToday()
    ];
    return Promise.all(tasks).then(function () {
      updateBrand();
      if (API.state.cfg && current === 'overview') renderPage('overview', API.state.cfg);
      if (API.state.cfg && current === 'offerings') renderPage('offerings', API.state.cfg);
    });
  }

  var logRequest = 0;
  function refreshLogs(lines) {
    var requestId = ++logRequest;
    lastLogLines = lines || lastLogLines;
    var btn = $('#btnLogRefresh');
    if (btn) { btn.disabled = true; btn.textContent = '刷新中'; }
    return API.getLogs({ lines: lastLogLines, preset: /^(WARN|ERROR)$/.test($('#logLevel').value) ? 'all' : $('#logLevel').value }).then(function (d) {
      if (requestId !== logRequest) return;
      API.state.logs = d;
      if (API.state.cfg && current === 'logs') renderPage('logs', API.state.cfg);
      if (API.state.cfg && current === 'overview') renderPage('overview', API.state.cfg);
      return d;
    }).catch(function (e) {
      if (requestId !== logRequest) return;
      if (current === 'logs') {
        $('#logBox').textContent = '';
        $('#logBox').appendChild(UI.el('div', 'log-empty', '没能取到日志（' + e.message + '）。可到「调试」页直接请求 /api/logs 排查。'));
      }
    }).then(function () {
      if (requestId === logRequest && btn) { btn.disabled = false; btn.textContent = '刷新'; }
    });
  }
  function loadMoreLogs() {
    refreshLogs(Math.min(800, lastLogLines + 300));
  }

  /* ---------- 路由 ---------- */
  function renderPage(name, cfg) {
    var fn = Pages[name];
    if (!fn || !fn.render) return;
    fn.render(cfg);
    rendered[name] = true;
  }
  function invalidate() { rendered = {}; }

  function go(name, keepSearch) {
    if (!VIEWS[name]) name = 'overview';
    if (current === 'accounts' && name !== 'accounts') {
      UI.$$('.login-box:not([hidden])').forEach(function(box) {
        box.hidden = true;
        box.textContent = '';
        var button = box.parentNode.querySelector('.login-trigger');
        if (button) button.textContent = '登录';
      });
    }
    current = name;
    if (!keepSearch && searchQuery) {
      searchQuery = '';
      var box = $('#globalSearch'); if (box) box.value = '';
    }
    UI.$$('.page').forEach(function (p) { p.classList.toggle('active', p.dataset.page === name); });
    var tab = TAB_OF[name] || 'accounts';
    UI.$$('.tab').forEach(function (b) { b.classList.toggle('active', b.dataset.tab === tab); });
    var seg = $('#accSeg');
    if (seg) {
      seg.hidden = tab !== 'accounts';
      UI.$$('.seg-chip', seg).forEach(function (b) { b.classList.toggle('active', b.dataset.seg === name); });
    }
    var sw = $('#searchWrap');
    if (sw) sw.hidden = !(name === 'template' || name === 'global');
    $('#pageTitle').textContent = VIEWS[name][0];
    $('#pageSub').textContent = VIEWS[name][1];
    var cfg = API.state.cfg;
    if (cfg && (!rendered[name] || name === 'overview' || name === 'message' || name === 'offerings')) renderPage(name, cfg);
    if (name === 'offerings') refreshToday();
    if (name !== 'logs') $('#incomePanel').open = false;
    if (name === 'logs' && !API.state.logs) refreshLogs();
    filterFields();
    window.scrollTo(0, 0);
  }

  /* ---------- 加载 ---------- */
  function load(silent) {
    return API.getConfig().then(function (cfg) {
      cfg.rawSchema = true;
      API.state.cfg = cfg;
      invalidate();
      setConn('已连接', 'dot-on');
      applyMeta(cfg);
      renderPage(current, cfg);
      filterFields();
      refreshAux();
      if (!silent) UI.toast('配置已同步', 'ok', 1600);
      return cfg;
    });
  }
  function reload(silent) {
    return load(silent).catch(function (e) {
      setConn('同步失败', 'dot-off');
      UI.toast('重新拉取失败：' + e.message, 'err', 4200);
    });
  }

  function saveCurrent() {
    var map = {
      template: function () { $('#btnSaveTpl').click(); },
      global: function () { $('#btnSaveGlobal').click(); },
      reel: function () { $('#btnReelSave').click(); },
      commands: function () { $('#btnCmdSave').click(); }
    };
    var fn = map[current];
    if (fn) fn();
    else UI.toast('该页面无需保存（Ctrl/Cmd + S 可保存表单页）');
  }

  /* ---------- 连接 ---------- */
  function connect(base, token, remember, silent) {
    base = (base || '').trim().replace(/\/+$/, '');
    token = (token || '').trim();
    API.setMode(base ? 'online' : 'offline', base, token);
    $('#gateTip').textContent = '';
    var btn = $('#btnConnect');
    btn.disabled = true; btn.innerHTML = '<span class="spin"></span> 连接中';
    return API.getConfig().then(function (cfg) {
      cfg.rawSchema = true;
      API.state.cfg = cfg;
      invalidate();
      if (remember) API.saveCred(base, token); else API.clearCred();
      $('#gate').classList.add('hidden');
      $('#app').classList.remove('hidden');
      setConn('已连接', 'dot-on');
      applyMeta(cfg);
      go('overview');
      refreshAux();
      if (!silent) UI.toast('连接成功，共 ' + cfg.accounts.length + ' 个账号', 'ok');
    }).catch(function (e) {
      var hint = e.status === 401 || e.status === 403
        ? 'token 不正确或没有权限（' + e.status + '）'
        : (e.status === 0 || /Failed to fetch|NetworkError|abort/i.test(e.message)
          ? '连不上该地址：检查 IP/端口、插件是否开启 webui、手机是否同网段'
          : e.message);
      $('#gateTip').textContent = hint;
      if (silent) {
        if (!$('#inBase').value) $('#inBase').value = base;
        if (e.status === 401 || e.status === 403) $('#inToken').focus();
      } else {
        UI.toast('连接失败', 'err');
      }
    }).then(function () {
      btn.disabled = false; btn.textContent = '连接';
    });
  }

  function enterDemo() {
    API.setMode('demo', '', '');
    var cfg = API.normalizeConfig(global.DEMO_CONFIG);
    cfg.rawSchema = false;
    API.state.cfg = cfg;
    var d = global.DEMO_RICH || {};
    API.state.status = d.status || null;
    API.state.liveAccounts = d.accounts || null;
    API.state.offerings = d.offerings || null;
    API.state.logs = d.logs || null;
    invalidate();
    $('#gate').classList.add('hidden');
    $('#app').classList.remove('hidden');
    setConn('离线演示', 'dot-demo');
    applyMeta(cfg);
    go('overview');
    UI.toast('离线演示：所有改动只存在于本机，不会发请求', null, 3600);
  }

  function disconnect() {
    UI.confirm('断开连接', '将清除本机保存的地址与 token，回到连接页。', true).then(function (ok) {
      if (!ok) return;
      API.clearCred();
      API.setMode('offline', '', '');
      API.state.cfg = null; API.state.status = null;
      invalidate();
      $('#app').classList.add('hidden');
      $('#gate').classList.remove('hidden');
      $('#inToken').value = '';
      setConn('未连接', 'dot-off');
    });
  }

  /* ---------- 深浅 ---------- */
  function setTheme(mode) {
    var el = document.documentElement;
    if (mode === 'auto') el.removeAttribute('data-theme');
    else el.setAttribute('data-theme', mode);
    try { localStorage.setItem('fishdroid.theme', mode); } catch (e) {}
    var b = $('#btnTheme');
    if (b) b.textContent = mode === 'dark' ? '深色' : (mode === 'light' ? '浅色' : '深浅');
  }

  /* ---------- 启动 ---------- */
  function boot() {
    UI.initChrome();
    Pages.accounts.bind(); Pages.template.bind(); Pages.global.bind();
    Pages.reel.bind(); Pages.commands.bind(); Pages.api.bind();
    Pages.message.bind(); Pages.logs.bind(); Pages.offerings.bind();

    var savedTheme = 'auto';
    try { savedTheme = localStorage.getItem('fishdroid.theme') || 'auto'; } catch (e) {}
    setTheme(savedTheme);

    var themeBtn = $('#btnTheme');
    if (themeBtn) themeBtn.addEventListener('click', function () {
      var cur = document.documentElement.getAttribute('data-theme') || 'auto';
      var next = cur === 'auto' ? 'light' : (cur === 'light' ? 'dark' : 'auto');
      setTheme(next);
      UI.toast(next === 'auto' ? '已跟随系统深浅' : (next === 'light' ? '已切到浅色' : '已切到深色'), null, 1400);
    });

    UI.$$('.tab').forEach(function (b) {
      b.addEventListener('click', function () {
        var tab = b.dataset.tab;
        if (tab === 'accounts') go(ACCOUNT_GROUP.indexOf(current) >= 0 ? current : 'accounts');
        else go(tab);
      });
    });
    UI.$$('#accSeg .seg-chip').forEach(function (b) {
      b.addEventListener('click', function () { go(b.dataset.seg); });
    });

    /* 账号分段左右滑动切换 */
    var sx = 0, sy = 0, tracking = false;
    document.addEventListener('touchstart', function (e) {
      tracking = false;
      if (e.touches.length !== 1) return;
      var t = e.target;
      if (t && t.closest && t.closest('#accSeg, .acc-chips, .seg, .chip-actions, .mode-chips, .to-top, input, textarea, select, .switch')) return;
      if (ACCOUNT_GROUP.indexOf(current) < 0) return;
      sx = e.touches[0].clientX; sy = e.touches[0].clientY; tracking = true;
    }, { passive: true });
    document.addEventListener('touchend', function (e) {
      if (!tracking) return;
      tracking = false;
      var t = e.changedTouches && e.changedTouches[0];
      if (!t) return;
      var dx = t.clientX - sx, dy = t.clientY - sy;
      if (Math.abs(dx) < 70 || Math.abs(dx) < Math.abs(dy) * 1.6) return;
      var i = ACCOUNT_GROUP.indexOf(current);
      if (i < 0) return;
      var next = ACCOUNT_GROUP[i + (dx < 0 ? 1 : -1)];
      if (next) go(next);
    }, { passive: true });

    $('#btnConnect').addEventListener('click', function () {
      connect($('#inBase').value, $('#inToken').value, $('#inRemember').checked);
    });
    $('#inToken').addEventListener('keydown', function (e) { if (e.key === 'Enter') $('#btnConnect').click(); });
    $('#inBase').addEventListener('keydown', function (e) { if (e.key === 'Enter') $('#inToken').focus(); });
    $('#btnDemo').addEventListener('click', enterDemo);
    $('#globalSearch').addEventListener('input', UI.debounce(function (e) {
      searchQuery = e.target.value;
      if (searchQuery.trim() && current !== 'global' && current !== 'template') go('global', true);
      filterFields();
    }, 150));
    var avBtn = $('#btnAvatar'); if (avBtn) avBtn.addEventListener('click', disconnect);
    var dcBtn = $('#btnDisconnect'); if (dcBtn) dcBtn.addEventListener('click', disconnect);
    var rfBtn = $('#btnRefresh'); if (rfBtn) rfBtn.addEventListener('click', function () {
      if (API.state.mode === 'demo') { UI.toast('离线演示无需刷新'); return; }
      if (!API.state.cfg) return connect($('#inBase').value, $('#inToken').value, $('#inRemember').checked);
      UI.confirm('重新拉取配置', '本地未保存的修改会丢失，确定继续？').then(function (ok) {
        if (ok) reload();
      });
    });

    var toTop = $('#btnToTop');
    if (toTop) {
      var scroller = function () {
        var m = document.querySelector('.main');
        var b = document.body, d = document.documentElement;
        var mt = m ? m.scrollTop : 0, bt = b ? b.scrollTop : 0, dt = d ? d.scrollTop : 0, wy = window.scrollY || 0;
        if (mt > 0 && mt >= bt && mt >= dt && mt >= wy) return m;
        return bt > dt && bt > wy ? b : (dt >= wy ? d : b);
      };
      var topOf = function () {
        var m = document.querySelector('.main');
        return Math.max(window.scrollY || 0, document.body.scrollTop || 0, document.documentElement.scrollTop || 0, m ? m.scrollTop : 0);
      };
      var syncTop = function () { toTop.classList.toggle('on', topOf() > 300); };
      window.addEventListener('scroll', syncTop, { passive: true, capture: true });
      document.addEventListener('scroll', syncTop, { passive: true, capture: true });
      toTop.addEventListener('click', function () {
        var m = document.querySelector('.main');
        try { if (m) m.scrollTo({ top: 0, behavior: 'smooth' }); } catch (e) {}
        try { scroller().scrollTo({ top: 0, behavior: 'smooth' }); } catch (e) {}
        window.scrollTo({ top: 0, behavior: 'smooth' });
      });
      setInterval(syncTop, 500);
      syncTop();
    }
    setInterval(updateBrand, 30000);
    setInterval(function () {
      if (current === 'overview' && Pages.overview && Pages.overview.tick) Pages.overview.tick();
    }, 1000);

    /* 总览在线时每 5 秒拉一次 status，体力/收益/状态实时刷新 */
    setInterval(function () {
      if (document.hidden || current !== 'overview') return;
      if (API.state.mode !== 'online') return;
      API.getStatus().then(function (d) {
        if (!d) return;
        API.state.status = d;
        if (current === 'overview') Pages.overview.render(API.state.cfg);
      }).catch(function () {});
    }, 5000);

    setInterval(refreshToday, 30000);
    document.addEventListener('visibilitychange', function () {
      refreshToday();
      if (!document.hidden && API.state.mode === 'online') {
        var dot = $('#connState');
        if (dot && dot.classList.contains('dot-off')) setConn('已连接', 'dot-on');
      }
    });

    var params = new URLSearchParams(location.search);
    var urlToken = params.get('token') || '';
    var qBase = params.get('base') || '';
    var token = API.readToken();
    if (token) $('#inToken').value = token;

    if (params.get('demo') === '1' || location.protocol === 'file:') {
      enterDemo();
      return;
    }

    var saved = API.loadCred();
    if (qBase) {
      $('#inBase').value = qBase;
      $('#inToken').value = token;
      connect(qBase, token, true, true);
    } else if (location.protocol === 'http:' || location.protocol === 'https:') {
      if (urlToken || !saved || !saved.base) {
        $('#inBase').value = location.origin;
        connect(location.origin, token, true, true);
      } else {
        $('#inBase').value = saved.base;
        $('#inToken').value = saved.token || token;
        connect(saved.base, saved.token || token, true, true);
      }
    } else {
      $('#inBase').placeholder = '留空 = 当前页面同源';
    }
  }

  global.APP = {
    go: go, reload: reload, saveCurrent: saveCurrent, load: load,
    filterFields: filterFields, refreshAux: refreshAux, refreshLogs: refreshLogs, loadMoreLogs: loadMoreLogs
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})(window);
