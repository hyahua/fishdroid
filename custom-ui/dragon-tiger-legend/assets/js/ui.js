/* ============================================================
   ui.js —— 通用构件：toast、confirm、字段控件、抽屉、导航
   ============================================================ */
(function (global) {
  'use strict';

  var $ = function (sel, root) { return (root || document).querySelector(sel); };
  var $$ = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined) n.textContent = text;
    return n;
  }
  function svgIcon(path, size) {
    var ns = 'http://www.w3.org/2000/svg';
    var s = document.createElementNS(ns, 'svg');
    s.setAttribute('viewBox', '0 0 24 24');
    s.setAttribute('width', size || 16); s.setAttribute('height', size || 16);
    s.setAttribute('fill', 'currentColor');
    var p = document.createElementNS(ns, 'path');
    p.setAttribute('d', path);
    s.appendChild(p);
    return s;
  }
  function esc(s) { return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) { return ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]; }); }
  function fmt(v) {
    if (v === '' || v === null || v === undefined) return '空';
    if (typeof v === 'boolean') return v ? '开' : '关';
    return String(v);
  }
  function debounce(fn, ms) {
    var t; return function () {
      var self = this, args = arguments;
      clearTimeout(t); t = setTimeout(function () { fn.apply(self, args); }, ms || 200);
    };
  }
  function copy(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(text);
    }
    return new Promise(function (resolve) {
      var ta = el('textarea'); ta.value = text; document.body.appendChild(ta);
      ta.select(); try { document.execCommand('copy'); } catch (e) {}
      document.body.removeChild(ta); resolve();
    });
  }

  /* ---------- toast ---------- */
  function toast(msg, kind, ms) {
    var host = $('#toasts');
    var t = el('div', 'toast' + (kind ? ' ' + kind : ''), msg);
    host.appendChild(t);
    setTimeout(function () {
      t.style.transition = 'opacity .25s, transform .25s';
      t.style.opacity = '0'; t.style.transform = 'translateY(-10px)';
      setTimeout(function () { if (t.parentNode) t.parentNode.removeChild(t); }, 260);
    }, ms || 2400);
  }

  /* ---------- confirm ---------- */
  var confirmState = { onYes: null };
  function confirmBox(title, text, danger) {
    var d = $('#confirm');
    $('#cfTitle').textContent = title || '确认';
    $('#cfText').textContent = text || '';
    var yes = $('#cfYes');
    yes.className = 'btn ' + (danger ? 'btn-danger' : 'btn-primary');
    d.classList.add('open'); d.setAttribute('aria-hidden', 'false');
    return new Promise(function (resolve) {
      confirmState.onYes = function () { resolve(true); };
      confirmState.onNo = function () { resolve(false); };
    });
  }
  function closeConfirm(result) {
    var d = $('#confirm');
    d.classList.remove('open'); d.setAttribute('aria-hidden', 'true');
    var cb = result ? confirmState.onYes : confirmState.onNo;
    confirmState.onYes = null; confirmState.onNo = null;
    if (cb) cb();
  }

  /* ---------- 字段控件 ---------- */
  var ENUMS = {
    fishing_mode: [['invert', '倒转 invert'], ['rotate', '轮转 rotate'], ['weave', '编织 weave'], ['starhole', '星孔 starhole'], ['custom', '自定义 custom']],
    log_level: [['DEBUG', 'DEBUG'], ['INFO', 'INFO'], ['WARNING', 'WARNING'], ['ERROR', 'ERROR']],
    log_file_level: [['DEBUG', 'DEBUG'], ['INFO', 'INFO'], ['WARNING', 'WARNING'], ['ERROR', 'ERROR']],
    export_format: [['json', 'JSON'], ['csv', 'CSV']]
  };

  // 生成单个控件；返回 {root, input, read(), write(v), type}
  var controlId = 0;
  function makeControl(key, meta, value) {
    if (key === 'auto_cleanse_giant_wave') {
      meta = Object.assign({}, meta, { description: '自动使用罐装净潮',
        hint: '抛竿确认手感火热且巨浪 ≥ 4 层，最近背包中有 104 时，下一竿前尝试使用一次。' });
    } else if (key === 'forward_rare_catch_images') {
      meta = Object.assign({}, meta, { description: '出红时私聊管理员',
        hint: '手感火热且巨浪 ≥ 4 层时，每轮通知一次。账号和全局管理员都会收到本轮游戏机器人图片，无图时只发文字。' });
    }
    var type = (meta && meta.type) || 'string';
    var wrap = el('div', 'fld');
    wrap.dataset.key = key;
    wrap.dataset.type = type;
    if (meta && meta.input) wrap.dataset.input = meta.input;
    var head = el('label', 'fld-head');
    var label = el('span', 'fld-label', (meta && meta.description) || key);
    head.appendChild(label);
    var input;

    if (type === 'bool') {
      input = el('input'); input.type = 'checkbox';
      input.checked = !!value;
      var sw = el('span', 'switch');
      sw.appendChild(input); sw.appendChild(el('i'));
      head.appendChild(sw);
      wrap.appendChild(head);
    } else {
      var opts = ENUMS[key] || (global.API && global.API.state.cfg && global.API.state.cfg.enums && global.API.state.cfg.enums[key]) || null;
      if (opts && opts.length) {
        input = el('select', 'input select');
        opts.forEach(function (o) {
          var oVal = Array.isArray(o) ? o[0] : o.value;
          var oLab = Array.isArray(o) ? o[1] : o.label;
          var op = el('option', null, oLab == null ? String(oVal) : oLab);
          op.value = oVal;
          if (String(value) === String(oVal)) op.selected = true;
          input.appendChild(op);
        });
      } else if (meta && meta.input === 'textarea') {
        input = el('textarea', 'input textarea mono');
        input.rows = 3; input.value = value == null ? '' : String(value);
        wrap.classList.add('wide');
      } else {
        input = el('input', 'input');
        input.type = (meta && meta.input === 'secret') ? 'password' : (type === 'int' || type === 'float' ? 'number' : 'text');
        if (type === 'int') input.step = '1';
        if (type === 'float') input.step = 'any';
        input.value = value == null ? '' : String(value);
        input.autocomplete = 'off'; input.spellcheck = false;
        if (meta && meta.input === 'secret') {
          var eye = el('button', 'icon-btn', svgIcon('M12 4.5C6.5 4.5 2.7 8.9 1.5 12c1.2 3.1 5 7.5 10.5 7.5S21.3 15.1 22.5 12C21.3 8.9 17.5 4.5 12 4.5Zm0 12a4.5 4.5 0 1 1 0-9 4.5 4.5 0 0 1 0 9Zm0-2.2a2.3 2.3 0 1 0 0-4.6 2.3 2.3 0 0 0 0 4.6Z', 17));
          eye.type = 'button';
          eye.addEventListener('click', function () { input.type = input.type === 'password' ? 'text' : 'password'; });
          input.style.paddingRight = '40px';
          head.appendChild(eye);
        }
      }
      wrap.appendChild(head);
      input.id = 'config-field-' + (++controlId);
      head.htmlFor = input.id;
      wrap.appendChild(input);
    }

    if (meta && meta.hint) wrap.appendChild(el('em', 'fld-hint', meta.hint));

    function read() { return type === 'bool' ? input.checked : input.value; }
    function write(v) { if (type === 'bool') input.checked = !!v; else input.value = v == null ? '' : String(v); }
    return { root: wrap, input: input, label: label, read: read, write: write, type: type };
  }

  /* ---------- 抽屉 ---------- */
  function openSheet() {
    var s = $('#accSheet');
    s.classList.add('open'); s.setAttribute('aria-hidden', 'false');
    document.body.style.overflow = 'hidden';
  }
  function closeSheet() {
    var s = $('#accSheet');
    s.classList.remove('open'); s.setAttribute('aria-hidden', 'true');
    document.body.style.overflow = '';
  }

  global.UI = {
    $: $, $$: $$, el: el, svgIcon: svgIcon, esc: esc, fmt: fmt,
    debounce: debounce, copy: copy, toast: toast, confirm: confirmBox,
    makeControl: makeControl, openSheet: openSheet, closeSheet: closeSheet,
    initChrome: function () {
      var menu = $('#btnMenu'), side = $('#sidebar'), scrim = $('#scrim');
      function closeNav() { if (side) side.classList.remove('open'); if (scrim) scrim.classList.remove('on'); }
      if (menu && side && scrim) {
        menu.addEventListener('click', function () { side.classList.add('open'); scrim.classList.add('on'); });
        scrim.addEventListener('click', closeNav);
      }
      $$('.nav-item').forEach(function (b) {
        b.addEventListener('click', function () {
          if (global.APP) global.APP.go(b.dataset.page);
          closeNav();
        });
      });
      $$('[data-goto]').forEach(function (b) {
        b.addEventListener('click', function () { global.APP.go(b.dataset.goto); });
      });
      $('#cfNo').addEventListener('click', function () { closeConfirm(false); });
      $('#cfYes').addEventListener('click', function () { closeConfirm(true); });
      $('#confirm .dialog-mask').addEventListener('click', function () { closeConfirm(false); });
      $$('#accSheet [data-close]').forEach(function (b) { b.addEventListener('click', closeSheet); });
      document.addEventListener('keydown', function (e) {
        if (e.key === 'Escape') {
          if ($('#confirm').classList.contains('open')) closeConfirm(false);
          else if ($('#accSheet').classList.contains('open')) closeSheet();
        }
        if ((e.ctrlKey || e.metaKey) && e.key === 's') {
          e.preventDefault();
          if (global.APP) global.APP.saveCurrent();
        }
      });
    }
  };
})(window);
