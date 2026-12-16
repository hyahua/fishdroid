/* ============================================================
   pages.js —— 总览 / 全局配置 / 账号模板 / 账号 / 词库 / 群指令 / 调试
   所有表单都挂在一次性渲染的容器上；保存后才重新 GET /api/config，
   避免后台轮询把用户输入冲掉（见文档第 8 节第 6 条）。
   ============================================================ */
(function (global) {
  'use strict';

  var UI = global.UI, API = global.API;
  var $ = UI.$, $$ = UI.$$, el = UI.el;

  var Pages = {};

  /* 记忆：账号模板页的分组筛选 */
  var tplFilter = 'all';
  var TPL_VIEWS = {
    run: ['enabled', 'dry_run', 'fishing_mode', 'display_name'],
    stamina: ['stamina_cost', 'stamina_max', 'stamina_regen_seconds', 'invert_min_cast_stamina', 'invert_ignore_stamina_gate', 'stamina_overflow_enable', 'stamina_overflow_max', 'custom_trigger_stamina', 'custom_cast_cost'],
    rare: ['auto_cleanse_giant_wave', 'forward_rare_catch_images'],
    mode: ['fishing_mode', 'rotate_record_every', 'rotate_harvest_cd_minutes', 'weave_stamina_cost', 'weave_harvest_cd_minutes', 'custom_cast_command', 'custom_interval_seconds', 'custom_wait_bite', 'starhole_charm_rotate', 'starhole_charm_invert', 'starhole_return_stamina']
  };

  function isDefault(cfg, key, val) {
    var d = cfg.schema[key] ? cfg.schema[key].default : undefined;
    if (typeof d === 'boolean') return !!val === !!d;
    if (typeof d === 'number') return Number(val) === Number(d);
    return String(val == null ? '' : val) === String(d == null ? '' : d);
  }
  function markDirty(fld, dirty) { fld.classList.toggle('dirty', !!dirty); }

  /* 账号名称：优先配置名，其次运行态里的 QQ 昵称/群名片 */
  function accName(a, l) {
    var m = (a && a.merged) || {};
    var cand = [m.display_name,
      l && (l.display_name || l.nickname || l.nick || l.qq_name || l.qq_nick || l.card || l.group_card_a || l.name)];
    for (var i = 0; i < cand.length; i++) {
      var v = cand[i];
      if (v != null && String(v).trim()) return String(v).trim();
    }
    return a && a.uin ? String(a.uin) : '（未命名）';
  }
  /* ========== 小工具 ========== */
  var MODE_LABEL = { invert: '倒转', rotate: '轮转', weave: '编织', starhole: '星孔', custom: '自定义' };
  var PHASE_LABEL = { fishing: '钓鱼中', cooldown: '冷却中', idle: '空闲', waiting: '等待中',
    wait: '等待中', waiting_bite: '等咬钩', wait_bite: '等咬钩', bite: '等咬钩',
    bite_wait: '等咬钩', hunting: '等咬钩', casting: '抛竿中', cast: '抛竿中',
    reeling: '收竿中', reel: '收竿中', harvest: '收获中', harvesting: '收获中',
    offering: '献祭中', sleeping: '休眠中', sleep: '休眠中',
    paused: '已暂停', stopped: '已停止', offline: '离线', error: '异常' };
  function phaseText(p, enabled) {
    if (!p) return enabled === false ? '已暂停' : '运行中';
    var raw = String(p).trim();
    if (!raw) return enabled === false ? '已暂停' : '运行中';
    if (/[\u4e00-\u9fa5]/.test(raw)) return raw;           // 上游已给中文就直接用
    var key = raw.toLowerCase().replace(/\s+/g, '_');
    if (PHASE_LABEL[key]) return PHASE_LABEL[key];
    // 复合状态：取最后一个可识别的片段（"cooldown:wait_bite" → 等咬钩）
    var toks = key.split(/[:/|,>+\-–—()]+/).filter(Boolean);
    for (var i = toks.length - 1; i >= 0; i--) {
      if (PHASE_LABEL[toks[i]]) return PHASE_LABEL[toks[i]];
    }
    return raw;
  }
  /* 账号真实阶段：主阶段 + 子阶段（stage / subphase / phase_detail）合并判断 */
  /* 状态：只取一个最具体的英文状态，不拼接原始串 */
  var PHASE_EN = {
    wait_bite: 'wait_bite', waiting_bite: 'wait_bite', bite_wait: 'wait_bite', bite: 'wait_bite',
    wait_stamina: 'wait_stamina', waiting_stamina: 'wait_stamina', need_stamina: 'wait_stamina',
    cooldown: 'cooldown', cooling: 'cooldown', cd: 'cooldown',
    fishing: 'fishing', cast: 'casting', casting: 'casting',
    reel: 'reeling', reeling: 'reeling',
    harvest: 'harvesting', harvesting: 'harvesting',
    offering: 'offering', sleep: 'sleeping', sleeping: 'sleeping',
    idle: 'idle', waiting: 'waiting', wait: 'waiting',
    paused: 'paused', stop: 'stopped', stopped: 'stopped',
    offline: 'offline', error: 'error'
  };
  function phaseShort(v) {
    if (v == null) return '';
    var raw = String(v).trim();
    if (!raw) return '';
    if (/[\u4e00-\u9fa5]/.test(raw)) return raw;
    var toks = raw.toLowerCase().replace(/\s+/g, '_').split(/[:/|,>+\-–—()]+/).filter(Boolean);
    for (var i = toks.length - 1; i >= 0; i--) {
      if (PHASE_EN[toks[i]]) return PHASE_EN[toks[i]];
    }
    return '';
  }
  function accPhaseText(l, enabled) {
    if (!l) return enabled === false ? '已暂停' : '运行中';
    var short = phaseShort(l.phase) || phaseShort(l.stage || l.subphase || l.phase_detail || l.stage_text);
    if (short) return short;
    return enabled === false ? 'paused' : 'idle';
  }

  /* 下次抛竿展示：等咬钩/等体力时没有排程，显示 — */
  function castSec(l) {
    if (!l || l.next_cast_at == null) return '—';
    var left = Number(l.next_cast_at) - Date.now() / 1000;
    return left > 0.5 ? String(Math.round(left)) : '0';
  }
  function castCountdown(l) {
    var ts = l && l.next_cast_at;
    if (!ts) return '—';
    return Number(ts) - Date.now() / 1000 > 0 ? countdown(Number(ts)) : '—';
  }
  var MODES = ['invert', 'rotate', 'weave', 'starhole', 'custom'];
  function modeLabel(m) { return MODE_LABEL[m] || m || '—'; }
  function pad2(n) { return (n < 10 ? '0' : '') + n; }
  function hhmmss(ts) {
    if (ts == null || ts === '') return '—';
    var n = Number(ts);
    var d = n > 1e12 ? new Date(n) : new Date(n * 1000);
    return pad2(d.getHours()) + ':' + pad2(d.getMinutes()) + ':' + pad2(d.getSeconds());
  }
  function clock(ts) {
    if (!ts) return '—';
    var d = new Date(ts * 1000);
    return pad2(d.getHours()) + ':' + pad2(d.getMinutes());
  }
  function countdown(ts) {
    if (!ts) return '00:00';
    var s = Math.max(0, Math.floor(ts - Date.now() / 1000));
    var m = Math.floor(s / 60), sec = s % 60;
    return pad2(m) + ':' + pad2(sec);
  }
  /* 时间字段兜底：秒/毫秒时间戳、剩余秒数、"47m1s"/"65:14" 文本 */
  function harvestSeconds(v) {
    if (v == null || v === '' || v === 0 || v === '0') return null;
    if (typeof v === 'number') {
      if (v > 1e12) return v / 1000;
      if (v > 1e9) return v;
      return Date.now() / 1000 + v;
    }
    var str = String(v).trim();
    if (/^\d+(\.\d+)?$/.test(str)) return harvestSeconds(Number(str));
    var m = str.match(/^(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?$/i);
    if (m) {
      var sec = (+m[1] || 0) * 3600 + (+m[2] || 0) * 60 + (+m[3] || 0);
      return Date.now() / 1000 + sec;
    }
    var c = str.match(/^(\d+):(\d{2})(?::(\d{2}))?$/);
    if (c) return Date.now() / 1000 + (+c[1]) * 60 + (+c[2]);
    var d = Date.parse(str);
    if (!isNaN(d)) return d / 1000;
    return null;
  }
  function scanTime(obj, re, depth) {
    if (!obj || typeof obj !== 'object') return null;
    for (var k in obj) {
      if (!Object.prototype.hasOwnProperty.call(obj, k)) continue;
      var v = obj[k];
      if (re.test(k)) {
        var sec = harvestSeconds(v);
        if (sec != null) return sec;
      }
      if (depth > 0 && v && typeof v === 'object' && !Array.isArray(v)) {
        var nested = scanTime(v, re, depth - 1);
        if (nested != null) return nested;
      }
    }
    return null;
  }
  /* 丰收 CD：任意含 harvest 的字段，支持嵌套 bag/storage/daily */
  function pickHarvest(l) {
    if (!l || typeof l !== 'object') return null;
    return scanTime(l, /harvest/i, 2);
  }
  /* 持续道具：兼容字符串 / 数组 / 对象三种结构 */
  function pickBuff(l) {
    if (!l || typeof l !== 'object') return null;
    function badName(t) {
      t = String(t || '').trim();
      if (!t || t.length > 14) return true;
      return /检测到|免消耗|文本|已开始|已结束|开始抛竿|收竿成功|获得|使用|触发|失败|成功|提示/.test(t);
    }
    function norm(v) {
      if (v == null) return null;
      if (typeof v === 'string') return (v.trim() && !badName(v)) ? { name: v.trim(), left: '' } : null;
      if (typeof v === 'number') return null;
      if (Array.isArray(v)) {
        for (var i = 0; i < v.length; i++) { var n1 = norm(v[i]); if (n1) return n1; }
        return null;
      }
      var nm = v.name || v.title || v.label || v.item || v.buff;
      if (!nm || badName(nm)) return null;
      var rest = v.left || v.remain || v.remaining || v.duration || v.time || v.cd || '';
      return { name: String(nm), left: rest === '' ? '' : String(rest) };
    }
    function finish(r) {
      if (!r) return null;
      if (l.history && l.history.length) {
        var h = l.history.some(function (x) { return x && x.text && String(x.text).indexOf(r.name) >= 0; });
        if (h) return null;
      }
      return r;
    }
    var keys = ['buff', 'buffs', 'buff_list', 'active_item', 'active_items', 'item_buff',
      'persistent_item', 'persistent_items', 'effects', 'props'];
    for (var i = 0; i < keys.length; i++) {
      var r = finish(norm(l[keys[i]]));
      if (r) return r;
    }
    var found = null;
    (function scan(o, d) {
      if (found || !o || typeof o !== 'object' || d < 0) return;
      for (var k in o) {
        if (!Object.prototype.hasOwnProperty.call(o, k)) continue;
        if (/(_text|_tip|_msg|_log|_desc|_note|_hint|_tip_text)$/i.test(k)) continue;
        if (/buff|persist|active_item/i.test(k)) {
          var r2 = norm(o[k]);
          if (r2) { found = r2; return; }
        }
        if (d > 0 && o[k] && typeof o[k] === 'object' && !Array.isArray(o[k])) scan(o[k], d - 1);
      }
    })(l, 1);
    return finish(found);
  }
  function duration(sec) {
    if (sec == null || isNaN(sec)) return '—';
    var d = Math.floor(sec / 86400), h = Math.floor(sec % 86400 / 3600), m = Math.floor(sec % 3600 / 60);
    return (d ? d + 'd' : '') + h + 'h' + m + 'm';
  }
  function liveMap() {
    var st = API.state.status;
    var map = {};
    if (st && st.accounts) st.accounts.forEach(function (a) { map[String(a.uin)] = a; });
    return map;
  }
  function selectedUin() {
    var st = API.state.status;
    return String(API.state.selected || (st && st.selected) || (st && st.accounts && st.accounts[0] && st.accounts[0].uin) || '');
  }
  function ringset(pct) {
    var fill = $('#stamBarFill'); if (!fill) return;
    fill.style.width = (Math.max(0, Math.min(1, pct)) * 100) + '%';
  }

  /* ========== 总览 ========== */
  Pages.overview = {
    tick: function () {
      UI.$$('[data-cd]').forEach(function (n) {
        if (!n.closest('[data-page="overview"]')) return;
        var left = Number(n.dataset.cd) - Date.now() / 1000;
        if (n.classList.contains('harvest-cd') && left <= 1) { n.textContent = '已就绪'; return; }
        if (n.dataset.cdFmt === 'sec') { n.textContent = '下次抛竿 ' + (left > 0.5 ? String(Math.round(left)) : '0') + ' 秒'; return; }
        if (n.dataset.cdFmt === 'left') { n.textContent = left > 0.5 ? ('还剩 ' + countdown(Number(n.dataset.cd))) : '已到点'; return; }
        if (n.dataset.cdFmt === 'cd') {
          if (left <= 0.5) { n.textContent = '已到点'; return; }
          var t = Math.floor(left);
          n.textContent = t >= 3600 ? (Math.floor(t / 3600) + ':' + pad2(Math.floor(t % 3600 / 60)) + ':' + pad2(t % 60)) : countdown(Number(n.dataset.cd));
          return;
        }
        n.textContent = countdown(Number(n.dataset.cd));
      });
    },
    render: function (cfg) {
      var st = API.state.status;
      var live = liveMap();
      var sel = selectedUin();
      if (!sel || !cfg.accounts.some(function (a) { return a.uin === sel; })) {
        sel = cfg.accounts[0] ? cfg.accounts[0].uin : '';
      }
      API.state.selected = sel;

      /* 账号胶囊 */
      var chips = $('#ovChips'); chips.textContent = '';
      cfg.accounts.forEach(function (a) {
        var b = el('button', 'chip-acc' + (a.uin === sel ? ' active' : ''), accName(a, live[a.uin]));
        b.dataset.uin = a.uin;
        b.addEventListener('click', function () {
          API.state.selected = a.uin;
          Pages.overview.render(API.state.cfg);
        });
        chips.appendChild(b);
      });

      var acc = null; cfg.accounts.forEach(function (a) { if (a.uin === sel) acc = a; });
      var m = Object.assign({},acc ? acc.merged : {});
      var l = live[sel] || null;
      if (l && l.enabled != null) m.enabled = l.enabled;
      if (l && l.dry_run != null) m.dry_run = l.dry_run;

      /* 账号头卡：头像 / 昵称 / UIN / 模式 */
      var modeNow0 = modeLabel(m.fishing_mode || (l && l.fishing_mode));
      var avBox = $('#stamAvatar');
      if (avBox) {
        avBox.textContent = '';
        var ini = accName(acc, l).slice(0, 1);
        var avUrl = l && (l.avatar || l.avatar_url || l.head || l.headimg || l.head_img || l.qq_avatar || l.portrait);
        if (!avUrl && /^\d{5,}$/.test(String(sel))) avUrl = 'https://q1.qlogo.cn/g?b=sdk&nk=' + sel + '&s=100';
        if (avUrl) {
          var img = el('img'); img.src = avUrl; img.loading = 'lazy'; img.alt = '';
          img.onerror = function () { avBox.textContent = ini; };
          avBox.appendChild(img);
        } else {
          avBox.textContent = ini;
        }
      }
      if ($('#stamName')) $('#stamName').textContent = acc ? accName(acc, l) : '—';
      if ($('#stamUin')) $('#stamUin').textContent = acc ? 'UIN ' + acc.uin : '';
      var subEl = $('#stamSub');
      if (subEl) subEl.textContent = '模式 ' + modeNow0 + ' · 群 ' + ((l && l.group_a) || m.group_a || '—');

      /* 状态胶囊 */
      var chipBox = $('#stamChips');
      if (chipBox) {
        chipBox.textContent = '';
        var onLine = !!(l && l.hub_connected);
        chipBox.appendChild(el('span', 'ah-chip ' + (onLine ? 'ok' : 'off'), (onLine ? '协议在线' : '协议离线')));
        var dry = l && l.dry_run != null ? l.dry_run : m.dry_run;
        chipBox.appendChild(el('span', 'ah-chip blue', dry ? '演习' : '实发'));
        chipBox.appendChild(el('span', 'ah-chip blue', !m.enabled ? '未启用' : (l ? accPhaseText(l, m.enabled) : '已启用')));
      }

      /* 体力卡 */
      var phaseNow = accPhaseText(l, m.enabled);
      var now = l ? (l.stamina_now != null ? l.stamina_now : l.stamina) : null;
      var max = l ? (l.stamina_max || 0) : (m.stamina_max || 0);
      $('#staminaNow').textContent = now == null ? '—' : String(now);
      $('#staminaMax').textContent = '/ ' + (max || '—');
      var staminaOrb = $('#staminaOrb');
      if (staminaOrb) {
        var liquid = now != null && max > 0 ? Math.max(0, Math.min(100, now * 100 / max)) : 0;
        staminaOrb.style.setProperty('--liquid', liquid + '%');
      }
      var modeNow = modeLabel(m.fishing_mode || (l && l.fishing_mode));
      var ph = $('#staminaPhase');
      if (ph) ph.textContent = l
        ? ((modeNow && modeNow !== '—' ? modeNow + ' · ' : '') + phaseNow)
        : (m.enabled ? '已启用' : '未运行');
      ringset(max && now != null ? now / max : 0);

      var gv = cfg.values || {};
      var cost = [l && l.stamina_cost, m.stamina_cost, gv.stamina_cost]
        .filter(function (x) { return x != null && x !== '' && isFinite(Number(x)); })[0];
      var regen = [l && l.stamina_regen_seconds, m.stamina_regen_seconds, gv.stamina_regen_seconds]
        .filter(function (x) { return x != null && x !== '' && isFinite(Number(x)); })[0];
      var regenText = regen == null ? '—' : (Number(regen) >= 60 ? ('回 1 点 / ' + (Math.round(Number(regen) / 6) / 10) + ' 分') : ('回 1 点 / ' + regen + ' 秒'));
      var rc = $('#stamRecover');
      if (rc) rc.textContent = (cost == null ? '每竿 −?' : '每竿 −' + Number(cost)) + ' · ' + regenText;
      var nc = $('#stamNextCast');
      if (nc) {
        nc.textContent = '下次抛竿 ' + castSec(l) + ' 秒';
        if (l && l.next_cast_at) { nc.dataset.cd = String(l.next_cast_at); nc.dataset.cdFmt = 'sec'; }
        else { delete nc.dataset.cd; delete nc.dataset.cdFmt; }
      }

      var rows = $('#staminaRows'); if (rows) rows.textContent = '';
      function miniTile(label, value, sub, small) {
        if (!rows) return;
        var d = el('div', 'stat-tile mini');
        d.appendChild(el('div', 'st-label', label));
        var v = el('div', 'st-value' + (small ? ' small' : ''), String(value));
        d.appendChild(v);
        if (sub) d.appendChild(el('div', 'st-sub', sub));
        rows.appendChild(d);
      }
      miniTile('总抛竿数', l && l.record_casts != null ? l.record_casts : '—', '累计');
      var buf = pickBuff(l);
      miniTile('持续道具', buf ? buf.name : '—', buf ? (buf.left ? '剩余 ' + buf.left : '生效中') : '未生效', true);

      /* 运行状态 2×2 */
      var run = $('#ovStatGrid'); if (run) run.textContent = '';
      var on = 0, total = 0;
      if (st && st.accounts) {
        total = st.accounts.length;
        st.accounts.forEach(function (a) { if (a.hub_connected) on++; });
      } else {
        total = cfg.accounts.length;
        cfg.accounts.forEach(function (a) { if (a.merged.enabled) on++; });
      }
      var of = (st && st.offerings) || (API.state.offerings && API.state.offerings.summary) || null;
      var castsToday = l && l.daily && l.daily.casts != null ? Number(l.daily.casts) : null;
      var inc = l && l.daily && l.daily.income != null ? l.daily.income : null;
      var ncTs = l && Number(l.next_cast_at)>0 ? Number(l.next_cast_at) : null;
      function tile(label, value, sub) {
        var d = el('div', 'stat-tile');
        d.appendChild(el('div', 'st-label', label));
        d.appendChild(el('div', 'st-value', String(value)));
        var s2 = el('div', 'st-sub', sub || '');
        d.appendChild(s2);
        if (run) run.appendChild(d);
        return d;
      }
      var connected = st && st.ok !== false && Array.isArray(st.accounts);
      tile('账号在线', (connected ? on : '—') + ' / ' + total,
        !connected ? '等待同步' : !total ? '暂无账号' : !on ? '协议端离线' : on === total ? '全部在线' : '部分在线');
      tile('今日抛竿', castsToday == null ? '—' : castsToday + ' 竿', '当前账号');
      var clockVal = '—', clockSub = '未排程';
      if (ncTs != null) {
        var dd = new Date(ncTs * 1000);
        var pad = function (n) { return n < 10 ? '0' + n : '' + n; };
        var clockText = pad(dd.getHours()) + ':' + pad(dd.getMinutes()) + ':' + pad(dd.getSeconds());
        var leftNow = ncTs - Date.now() / 1000;
        clockVal = leftNow > 0.5 ? clockText : '已到点';
        clockSub = (leftNow > 0.5 ? '预计 ' : '') + clockText;
        if (leftNow > 0.5) {
          var lf = Math.floor(leftNow);
          clockVal = (lf >= 3600 ? (Math.floor(lf / 3600) + ':' + pad(Math.floor(lf % 3600 / 60)) + ':' + pad(lf % 60)) : countdown(ncTs));
        }
      }
      var tile3 = tile('下次抛竿', clockVal, clockSub);
      if (ncTs != null && ncTs - Date.now() / 1000 > 0.5) {
        var sv = tile3.querySelector('.st-value');
        if (sv) { sv.dataset.cd = String(ncTs); sv.dataset.cdFmt = 'cd'; }
      }
      tile('今日收益', inc == null ? '—' : (inc >= 0 ? '+' : '') + Number(inc).toLocaleString('en-US'), '今日累计');
      $('#runChip').textContent = st ? '实时' : '未获取';

      /* 献祭速览 */
      var sum = $('#ovOfferSum');
      if (sum) sum.textContent = '';
      var cells = of ? [['次数', of.total], ['火精灵', (of.variant && of.variant.fire && of.variant.fire.n) || 0], ['幽影', (of.variant && of.variant.shade && of.variant.shade.n) || 0]] : [['次数', '—'], ['火精灵', '—'], ['幽影', '—']];
      if (sum) cells.forEach(function (c) {
        var d = el('div', 'sum-cell'); d.appendChild(el('b', null, String(c[1] == null ? '—' : c[1]))); d.appendChild(el('span', null, c[0]));
        sum.appendChild(d);
      });

      /* 快捷操作 */
      var uinLab = $('#ovActUin'); if (uinLab) uinLab.textContent = sel || '';
      var clear = $('#clearShade');
      clear.hidden = !(l && l.shade_hold && l.shade_hold.active !== false);
      clear.onclick = async function () {
        if (!await UI.confirm('解除幽影等待？','账号 '+sel+' 将恢复正常调度。')) return;
        try { await API.act({action:'clear_hold',uin:sel}); await global.APP.refreshAux(); }
        catch (e) { UI.toast(e.message,'err'); }
      };
      var grid = $('#ovActGrid'); grid.textContent = '';
      var more = $('#moreAct');
      more.onclick = function () {
        var open = more.getAttribute('aria-expanded') !== 'true';
        more.setAttribute('aria-expanded',String(open));
        more.textContent = open ? '收起' : '更多';
        grid.classList.toggle('expanded',open);
      };
      var acts = [
        ['cast', '抛竿', 'hot'], ['reel', '收竿'], ['bag', '查背包'], ['record', '查记录'],
        [acc && m.enabled === false ? 'enable' : 'disable', acc && m.enabled === false ? '恢复' : '暂停'],
        [m.dry_run ? 'dry_off' : 'dry_on', m.dry_run ? '关干跑' : '开干跑'],
        ['signin', '签到'], ['offering', '祭品统计']
      ];
      acts.forEach(function (it) {
        var b = el('button', 'btn act-btn' + (it[2] === 'hot' ? ' btn-primary' : ' btn-ghost'), it[1]);
        b.type = 'button';
        b.addEventListener('click', function () {
          if (!sel) return UI.toast('请先添加账号', 'err');
          b.disabled = true;
          API.act({ action: it[0], uin: sel }).then(function (r) {
            if (r && r.ok === false) { UI.toast(r.error || '操作失败', 'err'); return; }
            UI.toast('已下发：' + it[1], 'ok', 1500);
            if (it[0] === 'cast' || it[0] === 'reel') {
              document.dispatchEvent(new CustomEvent('storm:action', { detail: it[0] }));
            }
            return global.APP && global.APP.refreshAux ? global.APP.refreshAux() : null;
          }).catch(function (e) {
            UI.toast('下发失败：' + (e.message || '接口不可用'), 'err', 3200);
          }).then(function () { b.disabled = false; });
        });
        grid.appendChild(b);
      });

      /* 最近事件（当前账号） */
      var evtBox = $('#ovEvents');
      if (evtBox) evtBox.textContent = '';
      var hist = (l && l.history) ? l.history.slice().sort(function (a, b) {
        return Number((b && (b.ts || b.time || b.at)) || 0) - Number((a && (a.ts || a.time || a.at)) || 0);
      }).slice(0, 8) : [];
      if (evtBox && hist.length) {
        hist.forEach(function (h) {
          var row = el('div', 'evt-row');
          row.appendChild(el('span', 'evt-time', hhmmss(h.ts || h.time || h.at)));
          row.appendChild(el('span', 'evt-text', String(h.text || h.msg || h.message || '')));
          evtBox.appendChild(row);
        });
      } else if (evtBox) {
        evtBox.appendChild(el('div', 'evt-empty', '暂无事件回执 · 需 /api/status 返回 history'));
      }

      /* 账号列表已移除（总览不再重复展示账号） */
    }
  };

  /* ========== 通用分组渲染（全局配置 / 账号模板） ========== */
  function renderGroups(host, cfg, scope, filterFn) {
    host.textContent = '';
    var groups = cfg.groups.filter(function (g) {
      if (scope === 'account_template') return g.id === 'account_template';
      return g.id !== 'account_template';
    });
    var total = 0;
    groups.forEach(function (g) {
      var keys = g.keys.filter(function (k) { return cfg.schema[k] && filterFn(k); });
      if (!keys.length) return;
      total += keys.length;
      var card = el('section', 'card');
      var head = el('div', 'card-head');
      head.appendChild(el('h3', null, g.label));
      head.appendChild(el('span', 'chip', keys.length + ' 项'));
      card.appendChild(head);
      var grid = el('div', 'field-grid');
      keys.forEach(function (key) {
        var meta = cfg.schema[key];
        var val = cfg.values[key];
        var ctl = UI.makeControl(key, meta, val);
        if (isDefault(cfg, key, val)) {
          ctl.label.appendChild(el('span', 'tag tag-def', '默认'));
        } else {
          ctl.label.appendChild(el('span', 'tag tag-over', '已改'));
        }
        ctl.input.addEventListener('input', function () {

          var isDef = isDefault(cfg, key, API.coerce(meta.type, ctl.read()));
          var tag = ctl.label.querySelector('.tag');
          tag.className = 'tag ' + (isDef ? 'tag-def' : 'tag-over');
          tag.textContent = isDef ? '默认' : '已改';
          markDirty(ctl.root, API.coerce(meta.type, ctl.read()) !== val);
          if (scope === 'account_template') Pages.template.dirtyMark();
          else Pages.global.dirtyMark();
        });
        ctl.input.dataset.scope = scope;
        grid.appendChild(ctl.root);
      });
      var box = el('div', 'group');
      box.appendChild(grid);
      card.appendChild(box);
      host.appendChild(card);
    });
    return total;
  }

  function preview(keys) { return keys.slice(0, 3).join('、') + (keys.length > 3 ? '…' : ''); }
  function collectFromHost(host, cfg, scope) {
    var readValue = function (key) {
      var f = host.querySelector('.fld[data-key="' + key + '"]');
      if (!f) return undefined;
      var i = f.querySelector('input,select,textarea');
      if (!i) return undefined;
      return i.type === 'checkbox' ? i.checked : i.value;
    };
    return API.collectTopLevel(cfg, scope, readValue);
  }

  /* ========== 账号模板 ========== */
  Pages.template = {
    dirty: false,
    dirtyMark: function () { Pages.template.dirty = true; },
    matches: function (field) {
      var view = TPL_VIEWS[tplFilter];
      if (tplFilter === 'changed') return !!field.querySelector('.tag-over');
      return !view || view.indexOf(field.dataset.key) >= 0;
    },
    render: function (cfg) {
      renderGroups($('#tplHost'), cfg, 'account_template', function () { return true; });
      global.APP.filterFields();
      Pages.template.dirty = false;
      $('#btnSaveTpl').disabled = false;
    },
    bind: function () {
      $$('#tplFilter .seg-btn').forEach(function (b) {
        b.addEventListener('click', function () {
          $$('#tplFilter .seg-btn').forEach(function (x) { x.classList.remove('active'); });
          b.classList.add('active');
          tplFilter = b.dataset.f;
          global.APP.filterFields();
        });
      });
      $('#btnResetTpl').addEventListener('click', function () {
        Pages.template.render(API.state.cfg);
        UI.toast('已还原为服务端当前值');
      });
      $('#btnSaveTpl').addEventListener('click', function () {
        var cfg = API.state.cfg;
        var body = collectFromHost($('#tplHost'), cfg, 'account_template');
        var keys = Object.keys(body);
        if (!keys.length) { UI.toast('没有可保存的改动', 'err'); return; }
        UI.confirm('保存账号模板', '将提交 ' + keys.length + ' 个顶层字段（' + preview(keys) + '等）；未覆盖这些字段的账号会立即继承新值。').then(function (ok) {
          if (!ok) return;
          var btn = $('#btnSaveTpl'); btn.disabled = true;
          API.saveTopLevel(body).then(function (res) {
            UI.toast('模板已保存，变更：' + ((res && res.changed) || []).join(', ') || 'ok', 'ok');
            return global.APP.reload();
          }).catch(function (e) {
            UI.toast('保存失败：' + e.message, 'err', 4200);
            btn.disabled = false;
          });
        });
      });
    }
  };

  /* ========== 全局配置 ========== */
  Pages.global = {
    dirty: false,
    dirtyMark: function () { Pages.global.dirty = true; },
    render: function (cfg) {
      var n = renderGroups($('#globalHost'), cfg, 'global', function () { return true; });
      $('#globalCount').textContent = '共 ' + n + ' 个字段（不含账号模板）';
      Pages.global.dirty = false;
    },
    bind: function () {
      $('#btnResetGlobal').addEventListener('click', function () {
        Pages.global.render(API.state.cfg);
        UI.toast('已还原为服务端当前值');
      });
      $('#btnSaveGlobal').addEventListener('click', function () {
        var cfg = API.state.cfg;
        var body = collectFromHost($('#globalHost'), cfg, 'global');
        var keys = Object.keys(body);
        if (!keys.length) { UI.toast('没有可保存的改动', 'err'); return; }
        UI.confirm('保存全局配置', '将提交 ' + keys.length + ' 个全局字段（' + preview(keys) + '等）。').then(function (ok) {
          if (!ok) return;
          var btn = $('#btnSaveGlobal'); btn.disabled = true;
          API.saveTopLevel(body).then(function (res) {
            UI.toast('全局配置已保存：' + (((res && res.changed) || []).join(', ') || 'ok'), 'ok');
            return global.APP.reload();
          }).catch(function (e) {
            UI.toast('保存失败：' + e.message, 'err', 4200);
            btn.disabled = false;
          });
        });
      });
    }
  };

  /* ========== 账号列表 ========== */
  var accSearch = '', accFilter = 'all';
  Pages.accounts = {
    render: function (cfg) {
      var host = $('#accList'); host.textContent = '';
      var live = liveMap();
      var list = cfg.accounts.filter(function (a) {
        var q = accSearch.trim().toLowerCase();
        var hay = (accName(a, live[a.uin]) + ' ' + a.uin).toLowerCase();
        if (q && hay.indexOf(q) < 0) return false;
        if (accFilter === 'enabled') return !!a.merged.enabled;
        if (accFilter === 'disabled') return !a.merged.enabled;
        if (accFilter === 'dry') return !!a.merged.dry_run;
        if (accFilter === 'overridden') return Object.keys(a.overrides || {}).length > 0;
        return true;
      });
      var badge = $('#badgeAccounts'); if (badge) badge.textContent = String(cfg.accounts.length);
      var raws = {};
      ((API.state.liveAccounts && API.state.liveAccounts.accounts) || []).forEach(function (x) { raws[String(x.uin)] = x; });

      host.onclick = function (e) {
        var card = e.target.closest ? e.target.closest('.acc') : null;
        if (card && host.contains(card)) Pages.accounts.openEditor(card.dataset.uin);
      };
      if (!list.length) {
        host.appendChild(el('div', 'empty', cfg.accounts.length ? '没有匹配的账号' : '还没有账号，点右上角「新建账号」'));
        return;
      }

      list.forEach(function (a) {
        var m = a.merged, l = live[a.uin] || {}, r = raws[a.uin] || {};
        var card = el('article', 'acc');
        card.dataset.uin = a.uin;

        var top = el('div', 'acc-top');
        var av = el('div', 'acc-ava' + (m.enabled ? '' : ' off'));
        var ini = accName(a, l).slice(0, 1);
        var avUrl = l.avatar || l.avatar_url || l.head || l.headimg || l.head_img || l.qq_avatar || l.portrait || r.avatar || r.avatar_url;
        if (!avUrl && /^\d{5,}$/.test(String(a.uin))) avUrl = 'https://q1.qlogo.cn/g?b=sdk&nk=' + a.uin + '&s=100';
        if (avUrl) {
          var img = el('img');
          img.src = avUrl;
          img.loading = 'lazy';
          img.alt = '';
          img.onerror = function () { av.textContent = ini; };
          av.appendChild(img);
        } else {
          av.textContent = ini;
        }
        top.appendChild(av);
        var id = el('div', 'acc-id');
        id.appendChild(el('b', null, accName(a, l) + ' '));
        var meta = el('span', null, 'UIN ' + a.uin + ' · ' + (l.hub_connected === false ? '离线' : (m.enabled ? '在线' : '未启用')));
        id.appendChild(meta);
        top.appendChild(id);
        var sw = el('label', 'switch');
        sw.addEventListener('click', function (e) { e.stopPropagation(); });
        var cbx = el('input'); cbx.type = 'checkbox'; cbx.checked = !!m.enabled;
        cbx.addEventListener('change', function (e) {
          e.stopPropagation();
          API.saveAccounts({ [a.uin]: { enabled: cbx.checked } }).then(function () {
            UI.toast((cbx.checked ? '已启用 ' : '已停用 ') + accName(a, l), 'ok');
            return global.APP.reload(true);
          }).catch(function (err) {
            UI.toast('操作失败：' + err.message, 'err', 3200);
            Pages.accounts.render(API.state.cfg);
          });
        });
        sw.appendChild(cbx); sw.appendChild(el('i'));
        top.appendChild(sw);
        card.appendChild(top);

        /* 五种模式胶囊 */
        var chips = el('div', 'mode-chips');
        var curMode = m.fishing_mode || 'invert';
        MODES.forEach(function (mode) {
          var b = el('button', 'mode-chip' + (mode === curMode ? ' active' : ''), MODE_LABEL[mode]);
          b.addEventListener('click', function (e) {
            e.stopPropagation();
            if (mode === curMode) return;
            Pages.accounts.setMode(a.uin, mode);
          });
          chips.appendChild(b);
        });
        card.appendChild(chips);

        /* 运行态行 */
        var rows = el('div', 'acc-kv');
        var pairs = [];
        var sta = (l.stamina_now != null ? l.stamina_now : l.stamina);
        var max = l.stamina_max != null ? l.stamina_max : m.stamina_max;
        pairs.push(['体力', (sta == null ? (max ? max + ' 上限' : '学习') : sta + ' / ' + (max || '?')) +
          (l.record_casts != null ? ' · 总抛竿 ' + l.record_casts : '')]);
        pairs.push(['下次抛竿', countdown(l.next_cast_at)]);
        pairs.push(['端口', r.port != null ? String(r.port) : '—']);
        var ga = l.group_name_a ? l.group_name_a + ' (' + (l.group_a || m.group_a) + ')' : (m.group_a || '—');
        var gb = l.group_name_b ? l.group_name_b + ' (' + (l.group_b || m.group_b) + ')' : (m.group_b || '—');
        pairs.push(['群 A / 群 B', ga + ' / ' + gb]);
        pairs.push(['钓鱼机器人', m.game_bot_qq || l.game_bot_qq || '—']);
        pairs.forEach(function (p) {
          var row = el('div', 'kv-row');
          row.appendChild(el('span', null, p[0]));
          row.appendChild(el('b', null, String(p[1])));
          rows.appendChild(row);
        });
        card.appendChild(rows);

        var acts = el('div', 'row-actions acc-acts');
        var bEdit = el('button', 'btn btn-ghost btn-sm', '编辑');
        bEdit.addEventListener('click', function (e) { e.stopPropagation(); Pages.accounts.openEditor(a.uin); });
        var bGlob = el('button', 'btn btn-ghost btn-sm', '全局配置');
        bGlob.addEventListener('click', function (e) { e.stopPropagation(); global.APP.go('global'); });
        var items = el('button','btn btn-ghost btn-sm','道具');
        items.onclick = function (event) {
          event.stopPropagation();
          if (API.state.mode !== 'online' || API.state.base !== location.origin)
            return UI.toast('请在安卓本机控制台中打开道具列表');
          global.ItemListUI.open({uin:a.uin,scope:'account',token:API.state.token,
            toast:UI.toast,onSaved:function(){global.APP.reload(true);}});
        };
        acts.appendChild(bEdit); acts.appendChild(items); acts.appendChild(bGlob);
        card.appendChild(acts);

        host.appendChild(card);
      });
    },
    setMode: function (uin, mode) {
      var acc = null;
      (API.state.cfg.accounts || []).forEach(function (a) { if (a.uin === String(uin)) acc = a; });
      if (!acc) return;
      var prev = acc.merged.fishing_mode;
      acc.merged.fishing_mode = mode;
      Pages.accounts.render(API.state.cfg);
      API.saveAccounts({ [uin]: { fishing_mode: mode } }).then(function () {
        UI.toast('已切换到「' + modeLabel(mode) + '」', 'ok', 1600);
        return global.APP.reload(true);
      }).catch(function (e) {
        acc.merged.fishing_mode = prev;
        Pages.accounts.render(API.state.cfg);
        UI.toast('切换失败：' + e.message, 'err', 3200);
      });
    },
    openEditor: function (uin) {
      var cfg = API.state.cfg;
      var acc = null;
      cfg.accounts.forEach(function (a) { if (a.uin === String(uin)) acc = a; });
      if (!acc) return;
      $('#sheetTitle').textContent = acc.merged.display_name || '编辑账号';
      $('#sheetUin').textContent = 'UIN ' + acc.uin;
      var body = $('#sheetBody'); body.textContent = '';
      var ctls = {};

      var keys = API.templateKeys(cfg);
      var groups = cfg.groups.filter(function (g) { return g.id === 'account_template'; })[0];
      var byId = {};
      cfg.groups.forEach(function (g) { byId[g.id] = g.keys; });

      function block(title, list) {
        var ks = list.filter(function (k) { return keys.indexOf(k) >= 0 && cfg.schema[k]; });
        if (!ks.length) return;
        body.appendChild(el('div', 'blk-title', title));
        var grid = el('div', 'field-grid');
        ks.forEach(function (k) { grid.appendChild(rowFor(k)); });
        body.appendChild(grid);
      }
      function rowFor(key) {
        var meta = cfg.schema[key];
        var source = (acc.sources || {})[key] || 'global';
        var ctl = UI.makeControl(key, meta, acc.merged[key]);
        ctls[key] = ctl;
        var inherited = source === 'global';
        if (inherited) ctl.root.classList.add('locked');
        ctl.input.disabled = inherited;
        var tag = el('span', 'tag ' + (inherited ? 'tag-inherit' : 'tag-over'), inherited ? '按全局' : '本账号');
        ctl.label.appendChild(tag);

        var line = el('label', 'inherit-line');
        var ck = el('input'); ck.type = 'checkbox'; ck.checked = inherited;
        ck.dataset.inherit = key;
        line.appendChild(ck);
        line.appendChild(el('span', null, '按全局（' + UI.fmt(cfg.values[key]) + '）'));
        ck.addEventListener('change', function () {
          inherited = ck.checked;
          ctl.input.disabled = inherited;
          ctl.root.classList.toggle('locked', inherited);
          tag.textContent = inherited ? '按全局' : '本账号';
          tag.className = 'tag ' + (inherited ? 'tag-inherit' : 'tag-over');
          if (inherited) {
            if (meta.type === 'bool') ctl.input.checked = !!cfg.values[key];
            else ctl.input.value = cfg.values[key] == null ? '' : cfg.values[key];
          }
          if (!inherited) ctl.input.focus();
        });
        ctl.root.appendChild(line);
        return ctl.root;
      }

      block('基础', ['display_name', 'enabled', 'dry_run', 'fishing_mode', 'group_a', 'group_b', 'game_bot_qq', 'admin_qq']);
      block('出红与净化', TPL_VIEWS.rare);
      block('体力', ['stamina_cost', 'stamina_max', 'stamina_regen_seconds', 'invert_min_cast_stamina', 'invert_ignore_stamina_gate', 'stamina_overflow_enable', 'stamina_overflow_max']);
      block('道具与鱼饵', ['item_use_enabled', 'item_discard_enabled', 'bait_dual_enabled', 'refresh_every_casts']);
      block('业力 / 渎神', ['karma_cap', 'spirit_cap', 'blasphemy_enable', 'blasphemy_threshold', 'blasphemy_discount']);
      block('模式参数', ['rotate_record_every', 'rotate_harvest_cd_minutes', 'weave_stamina_cost', 'weave_harvest_cd_minutes', 'custom_cast_command', 'custom_trigger_stamina', 'custom_cast_cost', 'custom_interval_seconds', 'custom_wait_bite']);
      block('星孔', ['starhole_charm_rotate', 'starhole_charm_invert', 'starhole_return_stamina']);
      block('鱼塘 / 献祭 / 收竿', ['pond_upgrade_enable', 'pond_upgrade_amount', 'offering_stats_enabled', 'offering_skip_shade', 'offering_custom_word', 'reel_use_library', 'reel_use_random']);

      // 其余未归类的模板键兜底展示
      var shown = {};
      body.querySelectorAll('.fld[data-key]').forEach(function (n) { shown[n.dataset.key] = 1; });
      var rest = keys.filter(function (k) { return !shown[k]; });
      block('其他', rest);
      // 常用快速开关：放在字段构建之后，才能读到对应控件
      var quick = el('div', 'quick');
      [['enabled', '启用'], ['dry_run', '干跑'], ['blasphemy_enable', '渎神'], ['bait_dual_enabled', '双鱼饵'], ['pond_upgrade_enable', '升鱼塘']].forEach(function (pair) {
        var b = el('button', null, pair[1]);
        b.type = 'button';
        var c = ctls[pair[0]];
        if (!c) return;
        function sync() { b.classList.toggle('on', !!c.input.checked); }
        sync();
        c.root.addEventListener('change', sync);
        b.addEventListener('click', function () {
          var ctl = ctls[pair[0]];
          if (!ctl) return;
          var line = ctl.root.querySelector('[data-inherit]');
          if (line && line.checked) { line.checked = false; line.dispatchEvent(new Event('change')); }
          ctl.input.checked = !ctl.input.checked;
          b.classList.toggle('on', ctl.input.checked);
        });
        quick.appendChild(b);
      });
      body.insertBefore(quick, body.firstChild);



      UI.openSheet();
    },
    save: function () {
      var cfg = API.state.cfg;
      var uin = $('#sheetUin').textContent.replace(/^UIN\s*/, '');
      var acc = cfg.accounts.find(function (a) { return a.uin === uin; });
      if (!acc) return;
      var override = {}, reset = [];
      API.templateKeys(cfg).forEach(function (key) {
        var ctl = null;
        $$('#sheetBody .fld[data-key]').forEach(function (n) { if (n.dataset.key === key) ctl = n; });
        if (!ctl) return;
        var inherit = ctl.querySelector('[data-inherit]');
        var input = ctl.querySelector('input:not([data-inherit]),select,textarea');
        var had = Object.prototype.hasOwnProperty.call(acc.overrides || {}, key);
        if (inherit && inherit.checked) { if (had) reset.push(key); return; }
        var meta = cfg.schema[key];
        if (meta.type === 'bool') {
          if (!had || input.checked !== acc.merged[key]) override[key] = input.checked;
          return;
        }
        var v = API.coerce(meta.type, input.value);
        if (v === undefined) { UI.toast('字段「' + meta.description + '」数值为空，已跳过', 'err', 3000); return; }
        if (!had || v !== acc.merged[key]) override[key] = v;
      });
      if (!reset.length && !Object.keys(override).length) { UI.toast('没有可保存的改动'); return; }
      var patch = {}; patch[uin] = override;
      var resetMap = null;
      if (reset.length) { resetMap = {}; resetMap[uin] = reset; }
      API.saveAccounts(patch, resetMap).then(function (res) {
        UI.toast('账号已保存（覆盖 ' + Object.keys(override).length + ' 项，取消覆盖 ' + reset.length + ' 项）', 'ok');
        UI.closeSheet();
        return global.APP.reload();
      }).catch(function (e) {
        UI.toast('保存失败：' + e.message, 'err', 4500);
      });
    },
    bind: function () {
      $('#btnSaveAccount').addEventListener('click', function () { Pages.accounts.save(); });
      $('#accSearch').addEventListener('input', UI.debounce(function (e) {
        accSearch = e.target.value; Pages.accounts.render(API.state.cfg);
      }, 180));
      $('#accFilter').addEventListener('change', function (e) {
        accFilter = e.target.value; Pages.accounts.render(API.state.cfg);
      });
      $('#btnAddAccount').addEventListener('click', function () {
        if (API.state.mode === 'demo') { UI.toast(API.DEMO_HINT, 'err', 4200); return; }
        UI.confirm('新建账号', '请输入账号 QQ 号（下一步在编辑面板里补全群号与名称）').then(function (ok) {
          if (!ok) return;
          var uin = prompt('账号 QQ 号（数字）');
          if (!uin) return;
          uin = String(uin).trim();
          if (!/^\d{5,15}$/.test(uin)) { UI.toast('QQ 号格式不对', 'err'); return; }
          API.request('/api/accounts',{method:'POST',body:{op:'add',uin:uin,protocol:'external',override:{enabled:false,dry_run:true}}}).then(function (r) {
            UI.toast(r.warning || '已创建，请连接外部 OneBot', r.warning ? 'err' : 'ok');
            return global.APP.reload();
          }).then(function () {
            Pages.accounts.openEditor(uin);
          }).catch(function (e) { UI.toast('创建失败：' + e.message, 'err'); });
        });
      });
    }
  };

  /* ========== 收竿词库 ========== */
  function splitWords(txt) {
    return String(txt == null ? '' : txt).split(/\r?\n/).map(function (t) { return t.trim(); }).filter(Boolean);
  }
  function saveReelList(list, msg) {
    return API.saveTopLevel({ reel_library: list.join('\n') }).then(function () {
      if (msg) UI.toast(msg, 'ok', 1600);
      return global.APP.reload(true);
    }).catch(function (e) { UI.toast('保存失败：' + e.message, 'err', 3200); });
  }

  Pages.reel = {
    draftTouched: false,
    lib: function () { return splitWords(API.state.cfg && API.state.cfg.values.reel_library); },
    render: function (cfg) {
      var list = splitWords(cfg.values.reel_library);
      $('#reelCount').textContent = list.length + ' 条';
      $('#reelListTitle').textContent = '当前词库 ' + list.length + ' 条（可删除单条）';
      var host = $('#reelList'); host.textContent = '';
      if (!list.length) {
        host.appendChild(el('div', 'empty', '词库为空，收竿时发默认「收竿」'));
      } else {
        list.forEach(function (t, i) {
          var row = el('div', 'item-row');
          row.appendChild(el('span', 'item-text', t));
          var del = el('button', 'btn btn-ghost btn-sm danger-text', '删除');
          del.type = 'button';
          del.addEventListener('click', function () {
            UI.confirm('删除这条词？', '「' + t + '」将从词库移除。', true).then(function (ok) {
              if (!ok) return;
              var next = splitWords(API.state.cfg.values.reel_library);
              next.splice(i, 1);
              saveReelList(next, '已删除 1 条，剩 ' + next.length + ' 条');
            });
          });
          row.appendChild(del);
          host.appendChild(row);
        });
      }
      var tgl = $('#reelToggles'); tgl.textContent = '';
      ['reel_use_library', 'reel_use_random'].forEach(function (key) {
        var meta = cfg.schema[key];
        var ctl = UI.makeControl(key, meta, cfg.values[key]);
        tgl.appendChild(ctl.root);
      });
    },
    bind: function () {
      function appendLines(lines, tip) {
        if (!lines.length) { UI.toast('请先在输入框写词，一行一个', 'err'); return; }
        var next = this_lib().concat(lines);
        $('#reelText').value = '';
        saveReelList(next, tip + '：新增 ' + lines.length + ' 条，共 ' + next.length + ' 条');
      }
      function this_lib() { return splitWords(API.state.cfg && API.state.cfg.values.reel_library); }

      $('#btnReelAdd').addEventListener('click', function () {
        var raw = $('#reelText').value.trim();
        if (!raw) { UI.toast('请先输入一个词', 'err'); $('#reelText').focus(); return; }
        var first = raw.split(/\r?\n/)[0].trim();
        appendLines([first], '已添加');
      });
      $('#btnReelBulk').addEventListener('click', function () {
        appendLines(splitWords($('#reelText').value), '已批量添加');
      });
      $('#btnReelImport').addEventListener('click', function () { $('#reelFile').click(); });
      $('#reelFile').addEventListener('change', function (e) {
        var f = e.target.files && e.target.files[0];
        if (!f) return;
        var rd = new FileReader();
        rd.onload = function () {
          var txt = String(rd.result || '');
          var lines = [];
          try {
            var j = JSON.parse(txt);
            var arr = Array.isArray(j) ? j : (j && (j.reel_library || j.words || j.list)) || [];
            if (Array.isArray(arr)) lines = arr.map(function (x) { return String(x).trim(); }).filter(Boolean);
            else throw new Error('no array');
          } catch (err) {
            lines = splitWords(txt);
          }
          $('#reelFile').value = '';
          appendLines(lines, '已导入');
        };
        rd.readAsText(f);
      });
      $('#btnReelClear').addEventListener('click', function () {
        UI.confirm('清空词库？', '当前所有自定义收竿词都会被移除，之后收竿只发默认词。', true).then(function (ok) {
          if (!ok) return;
          saveReelList([], '词库已清空');
        });
      });
      $('#btnReelReset').addEventListener('click', function () {
        $('#reelText').value = '';
        Pages.reel.render(API.state.cfg);
        UI.toast('已还原为已保存的词库', 'ok', 1500);
      });
      $('#btnReelSave').addEventListener('click', function () {
        UI.toast('词条改动即时保存，输入框内容请用「添加」写入', 'ok', 2200);
      });
      $('#reelText').addEventListener('input', UI.debounce(function () {
        var n = splitWords($('#reelText').value).length;
        $('#reelCount').textContent = (Pages.reel.lib().length) + ' 条 · 待添加 ' + n;
      }, 150));
    }
  };

  /* ========== 群指令 ========== */
  function parseCmdMap(txt) {
    return splitWords(txt).filter(function (l) { return l.charAt(0) !== '#'; }).map(function (line) {
      var i = line.indexOf('=');
      if (i < 0) return { key: line, reply: '' };
      return { key: line.slice(0, i).trim(), reply: line.slice(i + 1).trim() };
    });
  }
  function cmdToText(list) {
    return list.map(function (r) { return r.key + '=' + r.reply; }).join('\n');
  }
  function saveCmdList(list, msg) {
    return API.saveTopLevel({ custom_sentence_map: cmdToText(list) }).then(function () {
      if (msg) UI.toast(msg, 'ok', 1600);
      return global.APP.reload(true);
    }).catch(function (e) { UI.toast('保存失败：' + e.message, 'err', 3200); });
  }

  Pages.commands = {
    editing: -1,
    render: function (cfg) {
      var list = parseCmdMap(cfg.values.custom_sentence_map);
      $('#cmdCount').textContent = list.length + ' 条';
      var host = $('#cmdList'); host.textContent = '';
      if (!list.length) {
        host.appendChild(el('div', 'empty', '还没有指令，先在上方添加一条'));
        return;
      }
      list.forEach(function (r, i) {
        var row = el('div', 'item-row cmd-row');
        var txt = el('div', 'item-main');
        txt.appendChild(el('div', 'item-text', '记录' + (i + 1) + ' → ' + r.key));
        txt.appendChild(el('div', 'item-sub', r.reply ? r.reply : '（不额外回复）'));
        row.appendChild(txt);
        var ops = el('div', 'item-ops');
        var ed = el('button', 'btn btn-ghost btn-sm', '编辑');
        ed.type = 'button';
        ed.addEventListener('click', function () {
          $('#cmdKey').value = r.key;
          $('#cmdCmd').value = splitReply(r.reply)[0] || '';
          $('#cmdReply').value = splitReply(r.reply)[1] || '';
          Pages.commands.editing = i;
          $('#btnCmdAdd').textContent = '保存修改';
          $('#cmdKey').focus();
        });
        var del = el('button', 'btn btn-ghost btn-sm danger-text', '删除');
        del.type = 'button';
        del.addEventListener('click', function () {
          UI.confirm('删除这条指令？', '「' + r.key + '」将不再触发。', true).then(function (ok) {
            if (!ok) return;
            var next = parseCmdMap(API.state.cfg.values.custom_sentence_map);
            next.splice(i, 1);
            Pages.commands.resetForm();
            saveCmdList(next, '已删除，剩 ' + next.length + ' 条');
          });
        });
        ops.appendChild(ed); ops.appendChild(del);
        row.appendChild(ops);
        host.appendChild(row);
      });
    },
    resetForm: function () {
      $('#cmdKey').value = ''; $('#cmdCmd').value = ''; $('#cmdReply').value = '';
      Pages.commands.editing = -1;
      $('#btnCmdAdd').textContent = '添加指令';
    },
    bind: function () {
      $('#btnCmdAdd').addEventListener('click', function () {
        var key = $('#cmdKey').value.trim();
        if (!key) { UI.toast('指令词不能为空', 'err'); $('#cmdKey').focus(); return; }
        var reply = [$('#cmdCmd').value.trim(), $('#cmdReply').value.trim()].filter(Boolean).join(' ');
        var list = parseCmdMap(API.state.cfg.values.custom_sentence_map);
        if (Pages.commands.editing >= 0) {
          list[Pages.commands.editing] = { key: key, reply: reply };
          var idx = Pages.commands.editing;
          Pages.commands.resetForm();
          saveCmdList(list, '已更新记录' + (idx + 1));
        } else {
          list.push({ key: key, reply: reply });
          Pages.commands.resetForm();
          saveCmdList(list, '已添加，共 ' + list.length + ' 条');
        }
      });
      $('#cmdKey').addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); $('#btnCmdAdd').click(); } });
      $('#cmdCmd').addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); $('#btnCmdAdd').click(); } });
      $('#cmdReply').addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); $('#btnCmdAdd').click(); } });
      $('#btnCmdReset').addEventListener('click', function () {
        Pages.commands.resetForm();
        Pages.commands.render(API.state.cfg);
        UI.toast('已还原为已保存的指令', 'ok', 1500);
      });
    }
  };

  /* 回复里若含「指令 + 空格 + 额外文案」，编辑时拆成两段填回 */
  function splitReply(reply) {
    var s = String(reply || '').trim();
    if (!s) return ['', ''];
    var m = s.match(/^((?:\/|切换|fish|收益|祭品)[^\s]*)\s+(.*)$/i);
    return m ? [m[1], m[2]] : [s, ''];
  }

  /* ========== 接口调试 ========== */
  Pages.api = {
    render: function (cfg) {
      if (!$('#apiOut').dataset.dirty || $('#apiOut').dataset.dirty !== '1') {
        var t = API.state;
        var info = $('#connInfo'); info.textContent = '';
        var tplKeys = API.templateKeys(cfg);
        [
          ['模式', t.mode === 'demo' ? '离线演示（不联网）' : (t.mode === 'online' ? '在线 · ' + (t.base || '同源') : '未连接')],
          ['接口', '/api/config'],
          ['鉴权', t.token ? 'token 已设置（三处均带）' : '无 token'],
          ['schema 来源', (cfg.rawSchema ? '服务端' : '内置兜底')],
          ['账号模板键数', String(tplKeys.length)]
        ].forEach(function (p) { info.appendChild(el('div', null, p[0])); info.appendChild(el('div', null, p[1])); });

        var g = 0, ac = 0;
        cfg.accounts.forEach(function (a) {
          tplKeys.forEach(function (k) { if ((a.sources || {})[k] === 'account') ac++; else g++; });
        });
        var total = g + ac || 1;
        var bar = $('#sourceBar'); bar.textContent = '';
        var b1 = el('i', 'sb-global'); b1.style.width = (g / total * 100) + '%';
        var b2 = el('i', 'sb-account'); b2.style.width = (ac / total * 100) + '%';
        bar.appendChild(b1); bar.appendChild(b2);
        var old = bar.parentNode.querySelector('.source-note');
        if (old) old.parentNode.removeChild(old);
        var note = el('p', 'muted sm source-note', '走全局模板 ' + g + ' 项 · 账号覆盖 ' + ac + ' 项（按 ' + tplKeys.length + ' 个模板字段 × ' + cfg.accounts.length + ' 个账号统计）');
        note.style.marginTop = '10px';
        bar.parentNode.appendChild(note);
      }
    },
    bind: function () {
      $('#btnApiSend').addEventListener('click', function () {
        var method = $('#apiMethod').value;
        var path = $('#apiPath').value.trim() || '/api/config';
        var out = $('#apiOut');
        out.textContent = '请求中… ' + method + ' ' + path;
        var opts = { method: method };
        if (method === 'POST') {
          var raw = $('#apiBody').value.trim();
          if (!raw) { out.textContent = 'POST 请求体为空'; return; }
          try { opts.body = JSON.parse(raw); }
          catch (e) { out.textContent = 'JSON 解析失败：' + e.message; return; }
        }
        API.request(path, opts).then(function (data) {
          out.textContent = JSON.stringify(data, null, 2);
          out.dataset.dirty = '1';
          UI.toast('请求完成', 'ok');
          if (path.indexOf('/api/config') >= 0) global.APP.reload(true);
        }).catch(function (e) {
          out.textContent = (e.status ? 'HTTP ' + e.status + ' ' : '') + e.message +
            (e.raw ? '\n\n--- 响应原文 ---\n' + e.raw : '');
          out.dataset.dirty = '1';
          UI.toast('请求失败：' + e.message, 'err', 4000);
        });
      });
      $('#btnApiCopy').addEventListener('click', function () {
        UI.copy($('#apiOut').textContent).then(function () { UI.toast('已复制'); });
      });
      $('#apiOut').addEventListener('input', function () { $('#apiOut').dataset.dirty = '1'; });
    }
  };


  /* ========== 日志 ========== */
  var logFilter = '', logLevel = 'key';
  function logLines() {
    var d = API.state.logs;
    if (!d) return [];
    if (Array.isArray(d)) return d;
    return d.lines || [];
  }
  function logMatch(line) {
    var lv = (line.match(/\[(DEBUG|INFO|WARNING|WARN|ERROR|CRITICAL|TRACE)\]/) || [])[1] || '';
    if (logLevel === 'key' && lv === 'DEBUG') return false;
    if (logLevel === 'WARN' && !(lv === 'WARN' || lv === 'WARNING' || lv === 'ERROR' || lv === 'CRITICAL')) return false;
    if (logLevel === 'ERROR' && lv !== 'ERROR' && lv !== 'CRITICAL') return false;
    var q = logFilter.trim().toLowerCase();
    if (q && line.toLowerCase().indexOf(q) < 0) return false;
    return true;
  }
  Pages.logs = {
    render: function () {
      var host = $('#logBox'); host.textContent = '';
      var raw = logLines();
      if (!raw.length) {
        var tip = API.state.mode === 'demo'
          ? '离线演示：这里会显示后端最近 800 行日志'
          : '还没取到日志。点「刷新」重试；若插件未开放 /api/logs，可到「账号 → 调试」直接请求接口。';
        host.appendChild(el('div', 'log-empty', tip));
      } else {
        raw.filter(logMatch).forEach(function (line) {
          var row = el('div', 'log-row');
          var m = line.match(/^(\d{4}-\d{2}-\d{2} )?(\d{2}:\d{2}:\d{2})/);
          var time = m ? m[2] : '';
          row.appendChild(el('div', 'log-time', time));
          var txt = el('div', 'log-text');
          var body = line.replace(/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d+ /, '').replace(/^\d{2}:\d{2}:\d{2} /, '');
          var lv = (body.match(/\[(DEBUG|INFO|WARNING|WARN|ERROR|CRITICAL|TRACE)\]/) || [])[1];
          if (lv) {
            txt.appendChild(el('span', 'lv-' + lv, '[' + lv + '] '));
            body = body.replace('[' + lv + '] ', '');
          }
          txt.appendChild(document.createTextNode(body));
          row.appendChild(txt);
          host.appendChild(row);
        });
        if (!host.children.length) host.appendChild(el('div', 'log-empty', '当前过滤条件下没有日志'));
      }
      $('#btnLogMore').style.display = raw.length ? '' : 'none';
    },
    bind: function () {
      $('#incomePanel').ontoggle = function () {
        if (!this.open) return;
        var host = $('#incomeRows'), uin = selectedUin();
        $('#incomeUin').textContent = uin || '无账号';
        if (!uin || API.state.mode !== 'online') {host.textContent = '请选择在线控制台的账号';return;}
        host.textContent = '正在读取…';
        API.request('/api/stats/daily?days=90&uin='+encodeURIComponent(uin)).then(function(data) {
          if ($('#incomeUin').textContent !== uin) return;
          host.textContent = '';
          (data.days || []).forEach(function(d) {
            var row = el('div','kv-row');
            row.appendChild(el('span',null,d.date));
            row.appendChild(el('b',null,d.casts+' 竿 · 收益 '+(d.income>0?'+':'')+d.income));
            host.appendChild(row);
          });
          if (!host.children.length) host.textContent = '暂无收益记录';
        }).catch(function(e){host.textContent=e.message;});
      };
      $('#logFilter').addEventListener('input', UI.debounce(function (e) {
        logFilter = e.target.value; Pages.logs.render();
      }, 160));
      $('#logLevel').addEventListener('change', function (e) {
        logLevel = e.target.value; global.APP.refreshLogs();
      });
      $('#btnLogRefresh').addEventListener('click', function () { global.APP.refreshLogs(); });
      $('#btnLogMore').addEventListener('click', function () { global.APP.loadMoreLogs(); });
      $('#btnLogDownload').addEventListener('click', function () {
        var text = logLines().join('\n');
        if (!text) { UI.toast('还没有日志可下载', 'err'); return; }
        var blob = new Blob([text], { type: 'text/plain;charset=utf-8' });
        var a = document.createElement('a');
        a.href = URL.createObjectURL(blob);
        a.download = 'fishdroid-logs.txt';
        a.click();
        setTimeout(function () { URL.revokeObjectURL(a.href); }, 4000);
        UI.toast('已导出当前日志', 'ok');
      });
    }
  };

  function rowAnswer(r) {
    if (!r || typeof r !== 'object') return null;
    var keys = ['answer', 'ans', 'word', 'text', 'content', 'offering', 'offer_word', '供词'];
    for (var i = 0; i < keys.length; i++) {
      var v = r[keys[i]];
      if (v != null && String(v).trim() !== '' && String(v) !== 'null') return v;
    }
    return null;
  }
  function rowStamina(r) {
    if (!r || typeof r !== 'object') return null;
    var keys = ['value', 'stamina', 'stamina_gain', 'gain', 'reply_stamina', 'reply',
      'reward', 'score', 'power', 'amount', 'add_stamina', 'stamina_value', 'stamina_add', '体力'];
    for (var i = 0; i < keys.length; i++) {
      var v = r[keys[i]];
      if (typeof v === 'number' && isFinite(v)) return v;
      if (typeof v === 'string' && /^-?\d+(\.\d+)?$/.test(v.trim())) return Number(v);
    }
    return null;
  }
  function rowTs(r) {
    return r && (r.ts != null ? r.ts : (r.time != null ? r.time : (r.at != null ? r.at : r.created_at)));
  }
  function rowGroup(r) {
    if (!r) return null;
    var g = r.group != null ? r.group : (r.group_id != null ? r.group_id : (r.gid != null ? r.gid : r.chat_id));
    return g == null || String(g) === 'null' ? null : g;
  }
  function rowManual(r) {
    return !!(r && (r.manual === true || r.source === 'manual' || r.via === 'manual'));
  }
  function kindText(r) {
    if (!r) return '';
    var raw = r.variant != null ? r.variant : (r.kind != null ? r.kind : (r.type != null ? r.type : (r.category != null ? r.category : (r.offering_type != null ? r.offering_type : r.spirit_type))));
    if (raw == null && r.is_shade != null) raw = r.is_shade ? 'shade' : 'fire';
    if (raw == null || typeof raw !== 'string') return '';
    var v = raw.trim().toLowerCase();
    if (!v) return '';
    if (v === 'fire' || v === 'flame' || v === 'fire_spirit' || v === '火' || v === '火精灵') return '火精灵';
    if (v === 'shade' || v === 'shadow' || v === 'spirit' || v === '幽灵' || v === '幽影' || v === '影') return '幽影';
    return raw.trim();
  }

  /* 手动消息。选择与献祭表单互相独立，切换页面时保留草稿。 */
  var chosen = new Set(), lastSender = null, destination = 'a', sending = false;
  function groupFor(a) {
    if (destination === 'custom') return $('#msgNumber').value.trim();
    return (liveMap()[a.uin] || {})['group_' + destination] || a.merged['group_' + destination] || '';
  }
  function showResults(data) {
    $('#msgResult').hidden = false;
    var host = $('#msgResults');
    host.textContent = '';
    $('#msgSent').textContent = data.sent + ' / ' + data.total + ' 成功';
    data.results.forEach(function (r) {
      var row = el('div', 'kv-row');
      row.appendChild(el('span', null, r.uin));
      var result = el('b', null, (r.group ? '群 ' + r.group + ' · ' : '') + (r.ok ? '已发送' : (r.error || '未发送')));
      result.dataset.ok = String(!!r.ok);
      row.appendChild(result);
      host.appendChild(row);
    });
    if (data.sent === data.total) {
      $('#msgText').value = '';
      $('#msgLength').textContent = '0 / 1000';
    } else if (data.sent > 0) {
      chosen = new Set(data.results.filter(function (r) { return !r.ok; }).map(function (r) { return String(r.uin); }));
      UI.toast('仅保留失败账号，方便重试');
    }
    $('#msgResult').scrollIntoView({block:'nearest'});
  }
  Pages.message = {
    render: function (cfg) {
      var list = cfg.accounts, live = liveMap(), curr = selectedUin();
      if (lastSender !== curr || Pages.message.cfg !== cfg) {
        Pages.message.cfg = cfg;
        chosen = new Set([curr]); lastSender = curr;
        $('#msgResult').hidden = true;
      }
      chosen = new Set(list.filter(function(a){return chosen.has(a.uin);}).map(function(a){return a.uin;}));
      var host = $('#msgAccounts');
      host.textContent = '';
      if (!list.length) host.appendChild(el('div', 'empty', '暂无可用账号'));
      list.forEach(function (a) {
        var l = live[a.uin] || {}, name = accName(a, l), id = a.uin;
        var b = el('button','msg-account');
        b.setAttribute('aria-pressed',String(chosen.has(id)));
        var label = el('span',null,name && name !== id ? name + ' · ' + id : id);
        var state = l.enabled === false || (l.enabled == null && !a.merged.enabled) ? '已暂停' :
          (l.dry_run == null ? a.merged.dry_run : l.dry_run) ? '干跑' : l.hub_connected === false ? '离线' : '实发';
        label.appendChild(el('small',null,state + (destination === 'custom' ? ' · 指定群号' : ' · 群 ' + destination.toUpperCase() + '  ' + (groupFor(a) || '未配置'))));
        b.appendChild(label);
        b.disabled = sending;
        b.onclick = function () {
          if (chosen.has(id)) chosen.delete(id); else chosen.add(id);
          Pages.message.render(cfg);
        };
        host.appendChild(b);
      });
      $('#msgCount').textContent = '已选 ' + chosen.size + ' 个账号';
      $('#msgAll').textContent = chosen.size && chosen.size === list.length ? '取消全选' : '全选';
      $('#msgSubmit').disabled = sending || !chosen.size;
      $('#msgSubmit').textContent = sending ? '发送中…' : '发送消息';
    },
    bind: function () {
      function draw() { if (API.state.cfg) Pages.message.render(API.state.cfg); }
      $('#msgAll').onclick = function () {
        var list = API.state.cfg.accounts;
        chosen = chosen.size === list.length ? new Set() : new Set(list.map(function(a){return a.uin;}));
        draw();
      };
      UI.$$('#msgGroups button').forEach(function (b) {
        b.onclick = function () {
          destination = b.dataset.group;
          UI.$$('#msgGroups button').forEach(function (x) { x.classList.toggle('active', x === b); });
          $('#msgNumber').hidden = destination !== 'custom';
          draw();
        };
      });
      $('#msgText').oninput = function () {
        $('#msgLength').textContent = Array.from(this.value).length + ' / 1000';
      };
      $('#msgSubmit').onclick = async function () {
        if (sending || !chosen.size) return;
        var text = $('#msgText').value.trim(), at = $('#msgAt').checked;
        var group = destination === 'custom' ? $('#msgNumber').value.trim() : destination;
        if (!text || Array.from(text).length > 1000) return UI.toast('请输入 1 至 1000 字消息','err');
        if (destination === 'custom' && !/^\d{5,15}$/.test(group)) return UI.toast('请输入 5 至 15 位群号','err');
        var list = API.state.cfg.accounts.filter(function(a){return chosen.has(a.uin);});
        if (!list.length || list.some(function(a){return !groupFor(a);})) return UI.toast('所选账号未配置目标群，请改选或填写群号','err');
        if (API.state.mode !== 'online') return UI.toast('演示模式不会发送消息');
        var body = {action:'send_message',uins:list.map(function(a){return a.uin;}),group:group,text:text,with_at:at};
        var preview = list.map(function(a){return a.uin+' → 群 '+groupFor(a);}).join('\n');
        if (!await UI.confirm('确认发送给 ' + list.length + ' 个目标？',preview+'\n\n'+(at?'@游戏机器人 ':'')+text)) return;
        sending = true;
        var controls = UI.$$('[data-page="message"] input, [data-page="message"] textarea, [data-page="message"] button');
        controls.forEach(function(c){c.disabled=true;});
        $('#msgResult').hidden = true;
        draw();
        try {
          var data = await API.act(body);
          if (!data || !Array.isArray(data.results)) throw new Error('未收到回执，请检查日志后再决定是否重试');
          showResults(data);
        } catch(e) {
          if (e.data && Array.isArray(e.data.results)) showResults(e.data);
          else UI.toast(e.status ? e.message : '发送状态未知，请先检查日志，避免重复发送','err',4000);
        } finally {
          sending = false;
          controls.forEach(function(c){c.disabled=false;});
          draw();
        }
      };
    }
  };

  function dateKey(t) {
    var d = new Date(t);
    return isNaN(d.getTime()) ? '' : d.getFullYear() + '-' + pad2(d.getMonth()+1) + '-' + pad2(d.getDate());
  }
  function offerTime(row) {
    var ts = rowTs(row);
    if (ts == null || ts === '') return 0;
    if (!isFinite(Number(ts))) return Date.parse(ts) || 0;
    return Number(ts) > 1e12 ? Number(ts) : Number(ts)*1000;
  }
  var offerLimit = 10, previousDay = '';
  function renderToday(o, sum) {
    var day = (sum && sum.date) || dateKey(Date.now());
    if (previousDay !== day) { previousDay = day; offerLimit = 10; }
    var rows = ((o && o.rows) || []).filter(function(r) {
      if (!r) return false;
      var key = String(r.date || '').slice(0,10);
      if (!key && offerTime(r)) key = dateKey(offerTime(r));
      return key === day;
    }).sort(function(a,b){return offerTime(b)-offerTime(a);});
    var bh = $('#offerBoard');
    bh.textContent = '';
    var boards = o && o.leaderboard && o.leaderboard.boards || [];
    var count = 0;
    ['fire','shade'].forEach(function(variant) {
      var board = boards.find(function(b) {
        return b && (b.key === 'today_'+variant || (!b.key && b.id === variant && /今日/.test(b.title)));
      });
      if (!board) return;
      var shade = variant === 'shade';
      (board.rows || []).slice(0,shade?1:3).forEach(function(r,i) {
        var item = el('div','rank-row');
        item.appendChild(el('span','rank-no',String(i+1)));
        item.appendChild(el('span','rank-ans', (shade?'幽影 · ':'火精灵 · ') + (rowAnswer(r) || '—')));
        var value = r.max != null ? r.max : (shade ? (r.spirit != null ? r.spirit : r.value) : rowStamina(r));
        var meta = value == null ? '' : value + (shade?' 灵视':' 体力');
        if (r.max_count != null) meta += ' · 达峰 ' + r.max_count + ' 次';
        else if (r.n != null) meta += ' · 共 ' + r.n + ' 次';
        item.appendChild(el('span','rank-meta',meta));
        bh.appendChild(item); count++;
      });
    });
    $('#offerBoardChip').textContent = count ? '火精灵前三 · 幽影第一' : '—';
    if (!count) bh.appendChild(el('div','empty',o?'今日暂无上榜供词':'榜单暂不可用'));
    var host = $('#offerRows');
    host.textContent = '';
    if (!rows.length) host.appendChild(el('div','empty',!o ? '明细暂不可用，请刷新' : sum && sum.total ? '接口未返回当日明细' : '今天还没有献祭记录'));
    rows.slice(0,offerLimit).forEach(function(r) {
      var kind = kindText(r), ts = offerTime(r), row = el('div','kv-row');
      row.appendChild(el('span',null,(ts ? clock(ts/1000) : '—') + (kind ? ' · '+kind : '')));
      var tail = rowAnswer(r) == null ? '缺供词' : '供词 '+ rowAnswer(r);
      var shade = kind === '幽影';
      var gain = shade ? (r.spirit != null ? r.spirit : r.value) : rowStamina(r);
      if (gain != null) tail += ' · '+ gain + (shade?' 灵视':' 体力');
      tail += rowManual(r) ? ' · 手动补录' : ' · 群 '+ (rowGroup(r)||'—');
      row.appendChild(el('b',null,tail));host.appendChild(row);
    });
    var total = Number(sum && sum.total);
    $('#offerRowCount').textContent = total > rows.length ? '可查 '+rows.length+' / '+total+' 条' : rows.length+' 条';
    var more = $('#offerMore');
    more.hidden = rows.length <= 10;
    more.textContent = rows.length > offerLimit ? '查看更多 · 还剩 '+(rows.length-offerLimit)+' 条' : '收起';
    more.onclick = function() {
      offerLimit = offerLimit >= rows.length ? 10 : offerLimit + 20;
      renderToday(o,sum);
    };
  }

  /* ========== 献祭 ========== */
  Pages.offerings = {
    render: function (cfg) {
      var o = API.state.offerings || null;
      var sum = (o && o.summary) || (API.state.status && API.state.status.offerings) || null;

      var grid = $('#offerSum'); grid.textContent = '';
      var cells = sum
        ? [['次数', sum.total], ['火精灵', (sum.variant && sum.variant.fire && sum.variant.fire.n) || 0], ['幽影', (sum.variant && sum.variant.shade && sum.variant.shade.n) || 0], ['群数', sum.groups], ['手动录入', sum.manual || 0], ['供词', (sum.answers || []).length]]
        : [['次数', '—'], ['火精灵', '—'], ['幽影', '—'], ['群数', '—'], ['手动录入', '—'], ['供词', '—']];
      if (sum) cells.forEach(function (c) {
        var d = el('div', 'sum-cell');
        d.appendChild(el('b', null, String(c[1] == null ? '—' : c[1])));
        d.appendChild(el('span', null, c[0]));
        grid.appendChild(d);
      });
      $('#offerDate').textContent = sum && sum.date ? sum.date : '—';

      var v = cfg.values || {};
      var scope = $('#offerScope'); scope.textContent = '';
      [
        ['类型分布', '真 @ / 纯文字 / 无 @ 分列统计'],
        ['统计范围', '所有采集群 + 手动录入'],
        ['自动选词', '仅已知类型参与，旧记录只统计'],
        ['第二名保险', '榜首波动时自动启用'],
        ['记录明细', v.offering_record ? '开' : '关'],
        ['保留天数', (v.offering_keep_days == null ? '—' : v.offering_keep_days) + ' 天'],
        ['最低体力', v.offering_min_stamina == null ? '—' : v.offering_min_stamina],
        ['优先最优词', v.offering_use_best ? '开' : '关'],
        ['跳过幽影', v.offering_skip_shade ? '开' : '关']
      ].forEach(function (p) {
        var row = el('div', 'kv-row');
        row.appendChild(el('span', null, p[0]));
        row.appendChild(el('b', null, String(p[1])));
        scope.appendChild(row);
      });

      renderToday(o, sum);
    },
    bind: function () {
      var variant = 'fire';
      UI.$$('[data-variant]').forEach(function (b) {
        b.addEventListener('click', function () {
          variant = b.dataset.variant;
          UI.$$('[data-variant]').forEach(function (x) { x.classList.toggle('active', x === b); });
        });
      });
      $('#btnManualOffer').addEventListener('click', function () {
        var answer = ($('#mnAnswer').value || '').trim();
        if (!answer) { UI.toast('献祭词不能为空', 'err'); $('#mnAnswer').focus(); return; }
        var body = { answer: answer, variant: variant };
        var st = $('#mnStamina').value.trim(), sp = $('#mnSpirit').value.trim();
        if (st !== '') body.stamina = Number(st);
        if (sp !== '') body.spirit = Number(sp);

        function done(data) {
          $('#mnAnswer').value = ''; $('#mnStamina').value = ''; $('#mnSpirit').value = '';
          UI.toast('已补录献祭词「' + answer + '」', 'ok', 2200);
          if (global.APP && API.state.mode === 'online') global.APP.refreshAux();
          if (API.state.cfg) Pages.offerings.render(API.state.cfg);
        }

        if (API.state.mode === 'demo') {
          var o = API.state.offerings || {};
          var sum = o.summary || {};
          var row = { date: dateKey(Date.now()), ts: Math.floor(Date.now() / 1000), group: '', uin: '', answer: answer,
            kind: variant, value: (variant === 'shade' ? Number(sp || 0) : Number(st || 0)), manual: true };
          o.rows = [row].concat(o.rows || []);
          sum.total = (sum.total || 0) + 1;
          sum.manual = (sum.manual || 0) + 1;
          sum.variant = sum.variant || { fire: { n: 0 }, shade: { n: 0 } };
          sum.variant[variant] = { n: ((sum.variant[variant] && sum.variant[variant].n) || 0) + 1 };
          sum.answers = (sum.answers || []).concat([answer]);
          o.summary = sum;
          API.state.offerings = o;
          done();
          return;
        }

        var btn = $('#btnManualOffer');
        btn.disabled = true; btn.textContent = '提交中…';
        API.manualOffering(body).then(function () { done(); })
          .catch(function (e) { UI.toast('补录失败：' + e.message, 'err', 3600); })
          .then(function () { btn.disabled = false; btn.textContent = '补录今日献祭'; });
      });
    }
  };

  global.Pages = Pages;
})(window);
