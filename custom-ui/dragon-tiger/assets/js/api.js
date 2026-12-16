/* ============================================================
   api.js —— 连接管理、请求封装、配置归一化、保存体构造
   与后端约定：Authorization: Bearer <token>；同源时用相对路径 /api/config
   ============================================================ */
(function (global) {
  'use strict';

  var LS_KEY = 'fishdroid.ui.v1';
  var SHARED_TOKEN_KEY = 'fishing.token';   // 与启动器 / 其他 UI 共用

  var state = {
    mode: 'offline',      // offline | online | demo
    base: '',             // 例：http://10.0.0.12:8760
    token: '',
    cfg: null,            // 归一化后的配置
    dirty: {}             // 页面级未保存标记
  };

  /* ---------- 本地记忆 ---------- */
  function loadCred() {
    try {
      var raw = localStorage.getItem(LS_KEY);
      if (!raw) return null;
      var o = JSON.parse(raw);
      return { base: o.base || '', token: o.token || '' };
    } catch (e) { return null; }
  }
  function saveCred(base, token) {
    try { localStorage.setItem(LS_KEY, JSON.stringify({ base: base, token: token })); } catch (e) {}
  }
  function clearCred() { try { localStorage.removeItem(LS_KEY); } catch (e) {} }
  function persistToken(t) { try { if (t) localStorage.setItem(SHARED_TOKEN_KEY, t); } catch (e) {} }
  /* 启动器的「网页」入口会把 token 放在 ?token=，其次读共享键，最后读本 UI 自己保存的凭据 */
  function readToken() {
    var t = '';
    try { t = new URLSearchParams(location.search).get('token') || ''; } catch (e) {}
    if (t) { persistToken(t); return t; }
    try { t = localStorage.getItem(SHARED_TOKEN_KEY) || ''; } catch (e) {}
    if (t) return t;
    var c = loadCred();
    return (c && c.token) || '';
  }

  function originOf(base) {
    if (!base) return '';
    return base.replace(/\/+$/, '');
  }
  function urlOf(path) {
    var p = path.charAt(0) === '/' ? path : '/' + path;
    var url = (state.mode === 'online' && state.base) ? originOf(state.base) + p : p;
    // 与插件 / 其他 UI 一致：token 既放 query，也放 X-Token 头
    if (state.token) url += (url.indexOf('?') >= 0 ? '&' : '?') + 'token=' + encodeURIComponent(state.token);
    return url;
  }

  /* ---------- 请求 ---------- */
  var DEMO_HINT = '离线演示模式不发送任何请求；请点顶栏头像或侧栏「断开连接」后输入插件地址再试。';
  function request(path, opts) {
    opts = opts || {};
    if (state.mode === 'demo') {
      // 文档第 8 节：演示态只允许看，不允许假装保存成功
      return Promise.reject(Object.assign(new Error(DEMO_HINT), { demo: true }));
    }
    var headers = { 'Accept': 'application/json' };
    if (state.token) {
      headers['Authorization'] = 'Bearer ' + state.token;   // 旧接口
      headers['X-Token'] = state.token;                     // 启动器 / 6190 接口
    }
    var init = { method: opts.method || 'GET', headers: headers };
    if (opts.body !== undefined) {
      headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(opts.body);
    }
    var ctrl = null;
    if (global.AbortController) { ctrl = new AbortController(); init.signal = ctrl.signal; }
    var timer = null;
    var p = fetch(urlOf(path), init).then(function (res) {
      return res.text().then(function (txt) {
        var data = null;
        try { data = txt ? JSON.parse(txt) : null; } catch (e) { data = null; }
        if (!res.ok) {
          var msg = (data && (data.error || data.message)) || ('HTTP ' + res.status + ' ' + res.statusText);
          var err = new Error(msg);
          err.status = res.status; err.data = data; err.raw = txt;
          throw err;
        }
        if (data && typeof data === 'object' && data.ok === false) {
          var e2 = new Error(data.error || data.message || '接口返回 ok=false');
          e2.data = data; throw e2;
        }
        return data;
      });
    });
    if (ctrl) {
      timer = setTimeout(function () { try { ctrl.abort(); } catch (e) {} }, 20000);
      p.then(function () { clearTimeout(timer); }, function () { clearTimeout(timer); });
    }
    return p;
  }

  /* ---------- 归一化 ---------- */
  // 后端 schema 缺失时用内置兜底补齐；groups 为空时按兜底顺序生成
  function normalizeConfig(raw) {
    var fb = global.SCHEMA_FALLBACK || { schema: {}, groups: [], enums: {} };
    var src = raw || {};
    var schema = {};
    Object.keys(fb.schema).forEach(function (k) { schema[k] = fb.schema[k]; });
    Object.keys(src.schema || {}).forEach(function (k) {
      var m = src.schema[k] || {};
      schema[k] = {
        description: m.description || (fb.schema[k] && fb.schema[k].description) || k,
        hint: m.hint || (fb.schema[k] && fb.schema[k].hint) || '',
        type: m.type || (fb.schema[k] && fb.schema[k].type) || 'string',
        input: m.input || (fb.schema[k] && fb.schema[k].input) || '',
        default: m.default !== undefined ? m.default : (fb.schema[k] && fb.schema[k].default)
      };
    });

    var groups = (src.groups && src.groups.length) ? src.groups : fb.groups;
    groups = groups.map(function (g) {
      return { id: g.id, label: g.label || g.id, keys: (g.keys || []).slice() };
    });

    var values = {};
    Object.keys(schema).forEach(function (k) {
      values[k] = schema[k].default;
    });
    Object.keys(src.values || {}).forEach(function (k) { values[k] = src.values[k]; });

    var accounts = (src.accounts || []).map(function (a) {
      var merged = {};
      Object.keys(a).forEach(function (k) {
        if (k === 'overrides' || k === 'sources' || k === 'uin') return;
        merged[k] = a[k];
      });
      return {
        uin: String(a.uin),
        merged: merged,
        overrides: a.overrides || {},
        sources: a.sources || {}
      };
    });

    return {
      ok: src.ok !== false,
      schema: schema,
      groups: groups,
      values: values,
      accounts: accounts,
      enums: src.enums || {},
      selected: src.selected != null ? String(src.selected) : ''
    };
  }

  function groupById(cfg, id) {
    for (var i = 0; i < cfg.groups.length; i++) if (cfg.groups[i].id === id) return cfg.groups[i];
    return null;
  }
  function templateKeys(cfg) {
    var g = groupById(cfg, 'account_template');
    return g ? g.keys.slice() : [];
  }
  function isTemplateKey(cfg, key) { return templateKeys(cfg).indexOf(key) >= 0; }

  /* ---------- 读取 ---------- */
  function getConfig() {
    return request('/api/config').then(function (raw) {
      state.cfg = normalizeConfig(raw);
      return state.cfg;
    });
  }


  /* ---------- 运行态 / 日志 / 献祭（可用才用，失败不阻塞主界面） ---------- */
  function demoOr(path, key) {
    if (state.mode === 'demo') {
      var d = global.DEMO_RICH || {};
      return Promise.resolve(d[key] ? JSON.parse(JSON.stringify(d[key])) : null);
    }
    return request(path);
  }
  function getStatus() { return demoOr('/api/status', 'status'); }
  function getLiveAccounts() { return demoOr('/api/accounts', 'accounts'); }
  function getOfferings() { return demoOr('/api/offerings', 'offerings'); }
  function getStats() { return demoOr('/api/stats/daily?days=90', 'stats'); }
  function getLogs(opts) {
    opts = opts || {};
    var q = '/api/logs?lines=' + (opts.lines || 200);
    if (opts.preset) q += '&preset=' + encodeURIComponent(opts.preset);
    if (opts.q) q += '&q=' + encodeURIComponent(opts.q);
    return demoOr(q, 'logs');
  }
  function manualOffering(body) {
    return request('/api/offerings/manual', { method: 'POST', body: body });
  }

  /* 快捷操作：POST /api/action {action, uin} */
  var ACT_LABEL = { cast: '抛竿', reel: '收竿', bag: '查背包', record: '查记录',
    signin: '签到', offering: '祭品统计', disable: '暂停', enable: '恢复',
    dry_on: '开干跑', dry_off: '关干跑' };
  function act(body) {
    if (state.mode === 'demo') {
      var d = global.DEMO_RICH || {};
      var st = d.status;
      var a = st && st.accounts ? st.accounts.filter(function (x) { return String(x.uin) === String(body.uin); })[0] : null;
      var now = Math.floor(Date.now() / 1000);
      if (a) {
        a.history = (a.history || []).slice(0, 9);
        if (body.action === 'cast') {
          a.stamina_now = Math.max(0, (a.stamina_now || 0) - 15);
          a.daily = a.daily || { casts: 0, income: 0 };
          a.daily.casts = (a.daily.casts || 0) + 1;
          a.record_casts = (a.record_casts || 0) + 1;
          a.next_cast_at = now + 10; a.phase = 'fishing';
          a.history.unshift({ ts: now, text: '抛竿成功 · 体力 ' + a.stamina_now + '/' + (a.stamina_max || '?') });
        } else if (body.action === 'disable') {
          a.enabled = false; a.phase = 'idle';
          a.history.unshift({ ts: now, text: '已暂停调度' });
        } else if (body.action === 'enable') {
          a.enabled = true;
          a.history.unshift({ ts: now, text: '已恢复调度' });
        } else if (body.action === 'dry_on') {
          a.dry_run = true; a.history.unshift({ ts: now, text: '已开启干跑' });
        } else if (body.action === 'dry_off') {
          a.dry_run = false; a.history.unshift({ ts: now, text: '已关闭干跑' });
        } else {
          a.history.unshift({ ts: now, text: '已下发：' + (ACT_LABEL[body.action] || body.action) });
        }
      }
      return Promise.resolve({ ok: true, action: body.action, uin: body.uin });
    }
    return request('/api/action', { method: 'POST', body: body });
  }

  /* ---------- 保存体构造 ---------- */
  // 按 schema 类型转换表单值；空数字跳过；bool 传布尔；string 空串视为有效覆盖
  function coerce(type, raw) {
    if (type === 'bool') return !!raw;
    if (type === 'int' || type === 'float') {
      if (raw === '' || raw === null || raw === undefined) return undefined;
      var n = Number(raw);
      if (isNaN(n)) return undefined;
      return type === 'int' ? Math.trunc(n) : n;
    }
    if (raw === null || raw === undefined) return '';
    return String(raw);
  }

  // scope: 'global' | 'account_template' → 顶层键
  function collectTopLevel(cfg, scope, readValue) {
    var out = {};
    var keys = [];
    if (scope === 'account_template') {
      keys = templateKeys(cfg);
    } else {
      cfg.groups.forEach(function (g) {
        if (g.id === 'account_template') return;
        g.keys.forEach(function (k) { keys.push(k); });
      });
    }
    keys.forEach(function (key) {
      var meta = cfg.schema[key];
      if (!meta) return;
      var v = coerce(meta.type, readValue(key));
      if (v === undefined) return;           // 空数字：不提交
      out[key] = v;
    });
    return out;
  }

  function saveTopLevel(body) {
    return request('/api/config', { method: 'POST', body: body });
  }
  // accounts: {uin: {k:v}}；reset: {uin:[k...]} → 删除账号覆盖
  function saveAccounts(accounts, reset) {
    var body = {};
    if (accounts && Object.keys(accounts).length) body.accounts = accounts;
    if (reset && Object.keys(reset).length) body.account_reset = reset;
    return request('/api/config', { method: 'POST', body: body });
  }

  global.API = {
    DEMO_HINT: DEMO_HINT,
    LS_KEY: LS_KEY,
    state: state,
    loadCred: loadCred,
    saveCred: saveCred,
    clearCred: clearCred,
    readToken: readToken,
    persistToken: persistToken,
    request: request,
    getConfig: getConfig,
    normalizeConfig: normalizeConfig,
    groupById: groupById,
    templateKeys: templateKeys,
    isTemplateKey: isTemplateKey,
    coerce: coerce,
    collectTopLevel: collectTopLevel,
    saveTopLevel: saveTopLevel,
    saveAccounts: saveAccounts,
    getStatus: getStatus,
    getLiveAccounts: getLiveAccounts,
    getOfferings: getOfferings,
    getStats: getStats,
    getLogs: getLogs,
    manualOffering: manualOffering,
    act: act,
    setMode: function (m, base, token) {
      state.mode = m; state.base = base || ''; state.token = token || '';
      if (token) persistToken(token);
    }
  };
})(window);
