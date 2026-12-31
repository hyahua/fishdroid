/* fish-az-new · 共享控制台逻辑（与主题无关）
 *
 * 契约：
 *   [data-bind="k"]           文本槽（input 用 data-bind-val 取值）
 *   [data-list="accounts"]    内含 <template data-item="account">，克隆填充后放入
 *   [data-act="x"]            统一动作派发（可带 data-uin / data-mode / data-ui / data-key）
 *   [data-view="overview|accounts|logs|offering|settings"]  视图切换（主题页自己控制显示）
 *   #fd-host                  弹层/提示的挂载点（console.js 注入基础样式）
 *
 * 主题页只需给槽位与模板；数据、轮询、动作、弹层全部在这里。
 */
(function () {
  "use strict";

  const TOKEN_KEY = "fishing.token";
  const UIN_KEY = "fishing.uin";
  const SL_DIR_KEY = "fishing.snowlumaDir";
  const UI_KEY = "fishing.ui";
  const LOG_PRESET_KEY = "fishing.logPreset";

  const UI_NAMES = { "05": "Apple 浅色", "07": "Material You", "09": "Bento", "12": "Fluent", "02": "终末地·冷库（当前）" };

  const MODE_TEXT = { invert: "倒转", rotate: "轮转", weave: "编织", custom: "自定义", starhole: "星孔" };
  const PHASE_TEXT = {
    idle: "空闲", wait_bite: "等咬钩", cooldown: "等体力", stopped: "已暂停",
  };
  const KIND_TEXT = { at: "真@", text: "纯文字", none: "无@", unknown: "旧记录" };

  // 账号卡片字段不在这里硬编码：后端 /api/config 会返回 account_fields
  // （key/标签/类型/可见模式，唯一来源是 app/_conf_schema.json）。
  function accountFieldList() {
    const meta = (S.config && S.config.account_fields) || [];
    return meta.map(function (m) { return [m.key, m.label, m.type]; });
  }
  function accountModeMap() {
    const out = {};
    ((S.config && S.config.account_fields) || []).forEach(function (m) {
      if (m.modes && m.modes.length) out[m.key] = m.modes.slice();
    });
    return out;
  }


  const S = {
    token: "",
    uin: "",
    status: null,
    config: null,
    accountEntries: null,
    snowluma: null,
    offerings: null,
    logs: null,
    dailyStats: null,
    dailyVisible: false,
    logFilter: "",
    logPreset: localStorage.getItem(LOG_PRESET_KEY) || "key",
    logSource: "backend",
    globalDirty: false,
    configDirty: false,
    templateDirty: false,
    online: false,
    ui: "12",
    busy: false,
  };
  let sendUins = new Set();
  let sendUinsReady = false;

  // ---------------------------------------------------------------- 基础

  function $(sel, root) { return (root || document).querySelector(sel); }
  function $$(sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); }

  function token() {
    if (!S.token) {
      const u = new URL(location.href);
      const t = u.searchParams.get("token");
      S.token = t || localStorage.getItem(TOKEN_KEY) || "";
      if (t) localStorage.setItem(TOKEN_KEY, t);
    }
    return S.token;
  }

  function api(path, opts) {
    const o = opts || {};
    let url = path + (path.indexOf("?") >= 0 ? "&" : "?") + "token=" + encodeURIComponent(token());
    const init = { method: o.method || "GET", headers: { "X-Token": token() } };
    if (o.body !== undefined) {
      init.method = o.method || "POST";
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(o.body);
    }
    return fetch(url, init).then(function (r) {
      return r.json().catch(function () { return { ok: false, error: "HTTP " + r.status }; });
    });
  }

  function fmtDuration(sec) {
    sec = Math.max(0, Math.round(sec || 0));
    if (sec < 60) return sec + "s";
    if (sec < 3600) return Math.floor(sec / 60) + "m" + (sec % 60 ? (sec % 60) + "s" : "");
    const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60);
    return h + "h" + (m ? m + "m" : "");
  }

  function fmtClock(sec) {
    sec = Math.max(0, Math.round(sec || 0));
    const mm = Math.floor(sec / 60), ss = sec % 60;
    return (mm < 10 ? "0" : "") + mm + ":" + (ss < 10 ? "0" : "") + ss;
  }

  function mbText(v) {
    if (v === null || v === undefined) return "—";
    const n = Number(v);
    if (!Number.isFinite(n)) return "—";
    return n >= 1024 ? (n / 1024).toFixed(1) + " GB" : Math.round(n) + " MB";
  }

  function formatSigned(n) {
    const v = Number(n || 0);
    return (v > 0 ? "+" : "") + v.toLocaleString("zh-CN");
  }

  function persistentText(items) {
    if (!Array.isArray(items) || !items.length) return "无";
    const seen = {};
    const parts = [];
    items.forEach(function (it) {
      const name = String((it && it.name) || "").trim();
      if (!name || seen[name]) return;
      seen[name] = true;
      const left = Number((it && it.remaining) || 0);
      const idTxt = it.id ? "ID" + it.id + " " : "";
      if (it.kind === "bait") {
        parts.push("鱼饵·槽" + (it.slot || "?") + " " + idTxt + name + (left ? "×" + left : ""));
      } else if (it.kind === "free") {
        parts.push("免消耗 · " + idTxt + name + (left ? "（剩 " + left + " 次）" : ""));
      } else if (it.kind === "buff") {
        parts.push(idTxt + name + (left ? "（剩 " + left + " 次）" : ""));
      } else {
        parts.push("生效中 · " + idTxt + name);
      }
    });
    return parts.length ? parts.join("\n") : "无";
  }

  function fmtTs(ts) {
    if (!ts) return "—";
    const d = new Date(ts * 1000);
    const p = function (n) { return (n < 10 ? "0" : "") + n; };
    return p(d.getHours()) + ":" + p(d.getMinutes()) + ":" + p(d.getSeconds());
  }

  function ageText(ts) {
    if (!ts) return "—";
    const s = Date.now() / 1000 - ts;
    if (s < 60) return "刚刚";
    if (s < 3600) return Math.floor(s / 60) + " 分钟前";
    return Math.floor(s / 3600) + " 小时前";
  }

  function toast(msg, ms) {
    let el = $("#fd-toast");
    if (!el) {
      el = document.createElement("div");
      el.id = "fd-toast";
      document.body.appendChild(el);
    }
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(el._t);
    el._t = setTimeout(function () { el.classList.remove("show"); }, ms || 2600);
  }

  // ---------------------------------------------------------------- 弹层

  function ensureHost() {
    if ($("#fd-host")) return $("#fd-host");
    const host = document.createElement("div");
    host.id = "fd-host";
    document.body.appendChild(host);
    return host;
  }

  function closeModal() {
    const m = $("#fd-modal-mask");
    if (m) m.remove();
  }

  function modal(opts) {
    const host = ensureHost();
    closeModal();
    const mask = document.createElement("div");
    mask.id = "fd-modal-mask";
    mask.className = "fd-mask";
    mask.innerHTML =
      '<div class="fd-modal" role="dialog">' +
        '<div class="fd-modal-head"><strong>' + (opts.title || "") + "</strong>" +
        '<button class="fd-x" type="button" aria-label="关闭">✕</button></div>' +
        '<div class="fd-modal-body"></div>' +
        (opts.footer === false ? "" : '<div class="fd-modal-foot"></div>') +
      "</div>";
    host.appendChild(mask);
    const body = $(".fd-modal-body", mask);
    if (typeof opts.body === "string") body.innerHTML = opts.body;
    else if (opts.body) body.appendChild(opts.body);
    if (opts.headExtra && opts.headExtra.nodeType === 1) {
      const close = $(".fd-x", mask);
      close.parentNode.insertBefore(opts.headExtra, close);
    }
    $(".fd-x", mask).addEventListener("click", closeModal);
    mask.addEventListener("click", function (e) { if (e.target === mask) closeModal(); });
    if (opts.footer !== false) {
      const foot = $(".fd-modal-foot", mask);
      (opts.buttons || []).forEach(function (b) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "fd-btn" + (b.kind ? " fd-btn-" + b.kind : "");
        btn.textContent = b.text;
        btn.addEventListener("click", function () { b.onClick && b.onClick(); });
        foot.appendChild(btn);
      });
    }
    return { mask: mask, body: body };
  }

  // ---------------------------------------------------------------- 渲染

  function bindText(root, key, value) {
    $$('[data-bind="' + key + '"]', root).forEach(function (el) {
      if (el.dataset.bindVal !== undefined || el.tagName === "INPUT" || el.tagName === "SELECT") {
        if (el.type === "checkbox") el.checked = !!value;
        else el.value = value === undefined || value === null ? "" : value;
      } else {
        el.textContent = value === undefined || value === null ? "—" : value;
      }
    });
  }

  function fillTemplate(root, item, data) {
    $$("[data-bind]", root).forEach(function (el) {
      const k = el.dataset.bind;
      let v = data[k];
      if (v === undefined || v === null) v = "";
      if (el.type === "checkbox") el.checked = !!data[k];
      else if (el.tagName === "INPUT" || el.tagName === "SELECT") el.value = v;
      else el.textContent = v;
    });
    $$("[data-uin]", root).forEach(function (el) { el.dataset.uin = data.uin; });
    if (data.uin) {
      $$("[data-act]", root).forEach(function (el) {
        if (!el.dataset.uin) el.dataset.uin = data.uin;
      });
    }
    return root;
  }

  function renderList(name, rows, fill) {
    $$('[data-list="' + name + '"]').forEach(function (host) {
      const tpl = $('template[data-item="' + name + '"]', host) || $('template[data-item]', host);
      if (!tpl) return;
      const old = $$("[data-item-rendered]", host);
      const keyed = name === "accounts" || name === "account_tabs";
      if (!keyed) old.forEach(function (n) { n.remove(); });
      const prior = new Map(keyed ? old.map(n => [n.dataset.rowKey, n]) : []);
      let last = null;
      (rows || []).forEach(function (row, i) {
        const key = keyed ? String(row.uin) : "";
        let node = prior.get(key);
        const stamp = keyed ? JSON.stringify([S.uin === key, row.nickname, row.display_name,
          name === "accounts" && [row.enabled, row.hub_connected, row.mode, row.phase, row.casts, row.record_casts,
            row.daily, Math.floor(row.stamina_now ?? row.stamina ?? -1), row.stamina_max, row.max_casts,
            row.group_a, row.group_b, row.group_name_a, row.group_name_b, row.group_card_a, row.group_card_b,
            row.next_cast_at, row.pause_after_reel, row.qq_online, configAccOf(key), entryOf(key)]]) : "";
        if (node && node._stamp === stamp && !node.querySelector("[data-account-mode]:disabled")) {
          const clock = node.querySelector('[data-bind="nextCast"]');
          if (clock) clock.textContent = row.next_cast_at ? fmtClock(row.next_cast_at - S.status.now) : "—";
        } else {
          const fresh = tpl.content.firstElementChild.cloneNode(true);
          fresh.setAttribute("data-item-rendered", "1");
          fresh.dataset.index = i;
          if (keyed) { fresh.dataset.rowKey = key; fresh._stamp = stamp; }
          fill ? fill(fresh, row, i) : fillTemplate(fresh, "item", row);
          if (node) node.replaceWith(fresh);
          node = fresh;
        }
        node.dataset.index = i;
        if (!node.parentNode) host.appendChild(node);
        if (last && node.previousElementSibling !== last) last.after(node);
        last = node;
        prior.delete(key);
      });
      prior.forEach(node => node.remove());
    });
  }

  function escText(s) {
    return String(s || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  }

  // 账号卡片里直接显示当前未在线账号的二维码；不再打开系统图片查看器
  function paintAccountQr(node, acc) {
    const box = $("[data-acc-qr]", node);
    if (!box) return;
    const uin = String(acc.uin || "");
    const online = !!acc.hub_connected || String(acc.stateText || "").indexOf("在线") >= 0;
    if (!uin || online || uin !== String(S.uin)) {
      box.hidden = true;
      box.innerHTML = "";
      return;
    }
    api("/api/accounts/" + encodeURIComponent(uin) + "/login").then(function (st) {
      if (!st || st.ok === false || !st.qr || !st.qr.path) {
        box.hidden = true;
        box.innerHTML = "";
        return;
      }
      const src = "/api/accounts/" + encodeURIComponent(uin) + "/qr?token=" +
        encodeURIComponent(token()) + "&rev=" + encodeURIComponent(st.qr.rev || Math.floor((st.qr.age || 0) / 10));
      box.innerHTML =
        '<div style="font-size:12px;opacity:.75;margin-bottom:6px">' +
        "当前账号二维码（手机 QQ 扫码后点「确认登录」，不会打开系统看图）</div>" +
        '<img alt="二维码" style="max-width:200px;border-radius:8px;background:#fff" src="' +
        src + '">' +
        (st.qr.link
          ? '<div style="word-break:break-all;font-size:12px;margin-top:6px">' +
            escText(st.qr.link) + "</div>"
          : "");
      box.hidden = false;
    }).catch(function () {
      box.hidden = true;
      box.innerHTML = "";
    });
  }

  // ---------------------------------------------------------------- 状态派生

  function accounts() {
    return (S.status && S.status.accounts) || [];
  }

  function accOf(uin) {
    return accounts().filter(function (a) { return String(a.uin) === String(uin); })[0] || null;
  }

  function currentAcc() {
    return accOf(S.uin) || accounts()[0] || null;
  }

  function entryOf(uin) {
    const list = S.accountEntries || [];
    return list.filter(function (a) { return String(a.uin) === String(uin); })[0] || null;
  }

  function configAccounts() {
    return (S.config && S.config.accounts) || [];
  }

  function configAccOf(uin) {
    return configAccounts().filter(function (a) {
      return String(a.uin) === String(uin);
    })[0] || null;
  }

  function stateText(acc) {
    if (!acc) return "—";
    if (acc.qq_online === false) return "QQ 已掉线";
    if (acc.pause_after_reel) return "收竿后暂停";
    if (acc.hub_connected) return "在线";
    if (acc.enabled === false) return "已暂停";
    return "离线";
  }

  function accountLabel(acc) {
    if (!acc) return "—";
    return String(acc.display_name || acc.nickname || acc.uin || "—");
  }

  function groupLabel(id, name) {
    const gid = String(id || "").trim();
    if (!gid) return "—";
    const gname = String(name || "").trim();
    return gname ? gname + "（" + gid + "）" : gid;
  }

  function syncSendCustomRow() {
    const mode = $('[data-send="group"]');
    const row = $('[data-send-row="custom"]');
    if (mode && row) row.hidden = mode.value !== "custom";
  }

  function updateSendCount() {
    const el = $('[data-send="count"]');
    if (el) el.textContent = "已选 " + sendUins.size + " 个";
  }

  function renderSendForm() {
    const host = $('[data-send="uins"]');
    if (!host) return;
    const list = accounts();
    const valid = {};
    list.forEach(function (a) { valid[String(a.uin)] = true; });
    sendUins = new Set(Array.from(sendUins).filter(function (u) { return valid[u]; }));
    if (!sendUinsReady && list.length) {
      sendUins.add(String(S.uin || list[0].uin));
      sendUinsReady = true;
    }

    const key = list.map(function (a) {
      return String(a.uin) + ":" + accountLabel(a) + ":" + (a.enabled === false ? 0 : 1);
    }).join("|");
    if (host.dataset.key !== key) {
      host.textContent = "";
      if (!list.length) {
        const empty = document.createElement("span");
        empty.className = "foot";
        empty.textContent = "没有账号";
        host.appendChild(empty);
      }
      list.forEach(function (a) {
        const label = document.createElement("label");
        label.style.cssText = "display:flex;align-items:center;gap:5px;white-space:nowrap";
        const cb = document.createElement("input");
        cb.type = "checkbox";
        cb.value = String(a.uin);
        cb.checked = sendUins.has(String(a.uin));
        cb.addEventListener("change", function () {
          if (cb.checked) sendUins.add(cb.value);
          else sendUins.delete(cb.value);
          updateSendCount();
        });
        const name = document.createElement("span");
        name.textContent = accountLabel(a) + (a.enabled === false ? "（已停用）" : "");
        label.appendChild(cb);
        label.appendChild(name);
        host.appendChild(label);
      });
      host.dataset.key = key;
    } else {
      $$('input[type="checkbox"]', host).forEach(function (cb) {
        cb.checked = sendUins.has(cb.value);
      });
    }
    updateSendCount();
    syncSendCustomRow();
  }

  function staminaPct(acc) {
    if (!acc || !acc.stamina_max) return 0;
    const v = acc.stamina_now !== null && acc.stamina_now !== undefined ? acc.stamina_now : acc.stamina;
    if (v === null || v === undefined) return 0;
    return Math.max(0, Math.min(100, Math.round((v / acc.stamina_max) * 100)));
  }

  function renderAll() {
    const s = S.status;
    if (!s) return;
    bindDailyStatsButtons();
    const acc = currentAcc();
    const base = {
      stamina: acc && (acc.stamina_now ?? acc.stamina) != null ? Math.floor(acc.stamina_now ?? acc.stamina) : "—",
      staminaMax: acc && acc.stamina_max ? acc.stamina_max : "—",
      staminaPct: acc ? staminaPct(acc) : 0,
      casts: acc ? (acc.casts ?? 0) : "—",
      recordCasts: acc && acc.record_casts != null ? acc.record_casts : "—",
      todayCasts: acc && acc.daily ? (acc.daily.casts ?? 0) : 0,
      todayIncome: formatSigned(acc && acc.daily ? (acc.daily.income ?? 0) : 0),
      maxCasts: acc && acc.max_casts ? acc.max_casts : "∞",
      nextCast: acc && acc.next_cast_at ? fmtClock(acc.next_cast_at - s.now) : "—",
      nextCastAt: acc && acc.next_cast_at ? fmtTs(acc.next_cast_at) : "—",
      phase: acc ? (acc.phase || "") : "",
      phaseText: acc ? (PHASE_TEXT[acc.phase] || acc.phase || "—") : "—",
      mode: acc ? (acc.mode || "invert") : "—",
      modeText: acc
        ? (MODE_TEXT[acc.mode] || acc.mode || "—")
          + (acc.mode === "starhole" ? "·" + (acc.starhole_phase === "rotate" ? "轮转" : "倒转") : "")
          + (acc.mode === "weave" ? "·" + ({ weave: "编织", drain: "耗体力", rest: "等CD" }[acc.weave_phase] || "") : "")
        : "—",
      castCommand: acc ? (acc.cast_command || "—") : "—",
      harvestCd: acc && acc.mode === "weave"
        ? (acc.weave_ready_until > s.now
          ? fmtDuration(acc.weave_ready_until - s.now)
          : (acc.next_weave_at > s.now ? "等体力 " + fmtDuration(acc.next_weave_at - s.now) : "就绪"))
        : (acc && acc.harvest_ready_until > s.now ? fmtDuration(acc.harvest_ready_until - s.now) : "就绪"),
      hub: acc ? (acc.hub_connected ? "在线" : "离线") : "—",
      hubText: acc ? stateText(acc) : "—",
      uptime: fmtDuration(s.uptime || 0),
      accountCount: accounts().length,
      onlineCount: accounts().filter(function (a) { return a.hub_connected; }).length,
      offeringToday: s.offerings ? (s.offerings.total || 0) : 0,
      offeringGroups: s.offerings ? (s.offerings.groups || 0) : 0,
      karma: s.karma != null ? s.karma : "—",
      spirit: s.spirit != null ? s.spirit : "—",
      spiritCap: acc && acc.spirit_cap ? acc.spirit_cap : "—",
      karmaCap: acc && acc.karma_cap ? acc.karma_cap : "—",
      dryText: acc ? (acc.dry_run ? "开" : "关") : "—",
      clock: fmtTs(Date.now() / 1000).slice(0, 5),
      castsPct: acc && acc.max_casts
        ? Math.max(0, Math.min(100, Math.round(((acc.casts || 0) / acc.max_casts) * 100))) : 0,
      nextCastPct: (function () {
        if (!acc || !acc.next_cast_at) return 0;
        const last = acc.last_cast_ts || 0;
        const span = acc.next_cast_at - last;
        if (span <= 0) return 100;
        return Math.max(0, Math.min(100, Math.round(((s.now - last) / span) * 100)));
      })(),
      selectedUin: S.uin || "—",
      storageUsed: mbText(s.storage && s.storage.used_mb),
      storageTotal: mbText(s.storage && s.storage.total_mb),
      storageFree: mbText(s.storage && s.storage.free_mb),
      storagePercent: s.storage && s.storage.percent != null
        ? Number(s.storage.percent).toFixed(1) + "%" : "—",
      storageFm: s.storage
        ? mbText((Number(s.storage.data_mb) || 0) + (Number(s.storage.logs_mb) || 0))
        : "—",
      storageSnapshots: mbText(s.storage && s.storage.snapshots_mb),
      storageQq: mbText(s.storage && s.storage.qq_mb),
      appVersion: "v" + ((S.status && S.status.version) || "?"),
      uiName: UI_NAMES[S.ui] || S.ui,
      persistent: persistentText(acc && acc.persistent_items),
    };
    Object.keys(base).forEach(function (k) { bindText(document, k, base[k]); });
    // 进度条类
    $$("[data-bind-width]").forEach(function (el) {
      const k = el.dataset.bindWidth;
      let v = base[k];
      if (k === "staminaPct") v = base.staminaPct;
      el.style.width = (typeof v === "number" ? v : 0) + "%";
    });
    // 环形进度（value = staminaPct）
    $$("[data-ring]").forEach(function (el) {
      const dash = parseFloat(el.getAttribute("stroke-dasharray") || "0");
      if (!dash) return;
      const pct = Math.max(0, Math.min(100, base.staminaPct || 0));
      el.setAttribute("stroke-dashoffset", String(dash * (1 - pct / 100)));
    });

    const run = $("[data-run-toggle]");
    const dry = $("[data-dry-toggle]");
    if (run && acc) {
      run.dataset.act = acc.enabled && !acc.pause_after_reel ? "disable" : "enable";
      run.textContent = acc.pause_after_reel ? "取消暂停" : acc.enabled ? "暂停" : "恢复";
    }
    if (dry && acc) {
      dry.dataset.act = acc.dry_run ? "dry_off" : "dry_on";
      dry.textContent = acc.dry_run ? "关闭模拟运行" : "开启模拟运行";
    }
    // 轮询时按账号保留详情展开状态，选择模式期间不替换原生下拉框。
    const expanded = new Set($$("[data-account-details][open]").map(el => el.dataset.uin));
    if (!document.activeElement.matches("[data-account-mode]")) renderList("accounts", accounts(), function (node, acc) {
      const cfg = configAccOf(acc.uin) || {};
      fillTemplate(node, "item", {
        uin: acc.uin,
        name: accountLabel(acc),
        stateText: stateText(acc),
        state: acc.hub_connected ? "在线" : (acc.enabled === false ? "已暂停" : "离线"),
        stamina: (acc.stamina_now ?? acc.stamina) != null ? Math.floor(acc.stamina_now ?? acc.stamina) : "—",
        staminaMax: acc.stamina_max || "—",
        staminaPct: staminaPct(acc),
        casts: acc.casts ?? 0,
        recordCasts: acc.record_casts != null ? acc.record_casts : "—",
        todayCasts: acc.daily ? (acc.daily.casts ?? 0) : 0,
        todayIncome: formatSigned(acc.daily ? (acc.daily.income ?? 0) : 0),
        maxCasts: acc.max_casts || "∞",
        modeText: MODE_TEXT[acc.mode] || acc.mode || "—",
        mode: acc.mode || "invert",
        nextCast: acc.next_cast_at ? fmtClock(acc.next_cast_at - s.now) : "—",
        phaseText: PHASE_TEXT[acc.phase] || acc.phase || "—",
        hubText: stateText(acc),
        groupA: groupLabel(acc.group_a || cfg.group_a, acc.group_name_a),
        groupB: groupLabel(acc.group_b || cfg.group_b, acc.group_name_b),
        groupCardA: acc.group_card_a || "—",
        groupCardB: acc.group_card_b || "—",
        gameBot: cfg.game_bot_qq || "—",
        dryText: cfg.dry_run ? "开" : "关",
        skipShade: cfg.offering_skip_shade ? "开" : "关",
        overflowText: cfg.stamina_overflow_enable
          ? "开≤" + (cfg.stamina_overflow_max || 0)
          : "关",
        port: entryOf(acc.uin) ? entryOf(acc.uin).port : "—",
        protocolText: (entryOf(acc.uin) && entryOf(acc.uin).protocol === "anchor") ? "fishauto协议端" : "SnowLuma",
        switchText: (entryOf(acc.uin) && entryOf(acc.uin).protocol === "anchor")
          ? "切到 SnowLuma" : "切回fishauto协议端",
        loginText: (function () {
          const e = entryOf(acc.uin) || {};
          const mode = e.login_mode === "password" ? "密码登录" : "扫码登录";
          return mode + (e.has_password ? "（已存密码）" : "");
        })(),
        anchorPort: (entryOf(acc.uin) && entryOf(acc.uin).anchor_http_port)
          ? entryOf(acc.uin).anchor_http_port : "—",
        selected: String(acc.uin) === String(S.uin) ? " selected" : "",
      });
      $$("[data-bind-width]", node).forEach(function (el) {
        if (el.dataset.bindWidth === "staminaPct") el.style.width = staminaPct(acc) + "%";
      });
      $$("[data-mode-opt]", node).forEach(function (el) {
        el.classList.toggle("on", el.dataset.modeOpt === (acc.mode || "invert"));
      });
      // 卡片上的模式/编辑/查背包/移除/SnowLuma 都针对卡片自己的号
      $$("[data-act]", node).forEach(function (b) {
        b.dataset.uin = acc.uin;
      });
      const details = $("[data-account-details]", node);
      if (details) {
        details.dataset.uin = String(acc.uin);
        details.open = expanded.has(String(acc.uin));
      }
      const select = $("[data-account-mode]", node);
      if (select) {
        select.value = acc.mode || "invert";
        select.addEventListener("change", function () {
          select.disabled = true;
          select.blur();
          postAction("set_mode", { mode: select.value, uin: acc.uin });
        });
      }
      paintAccountQr(node, acc);
    });

    // 账号切换 chips
    renderList("account_tabs", accounts(), function (node, acc) {
      fillTemplate(node, "item", { uin: acc.uin, name: accountLabel(acc) });
      node.title = "UIN " + acc.uin + (acc.nickname ? " · " + acc.nickname : "");
      node.classList.toggle("on", String(acc.uin) === String(S.uin));
      node.setAttribute("data-act", "select_uin");
      node.setAttribute("data-uin", acc.uin);
    });
    renderSendForm();

    // 事件流（当前账号）
    const events = (acc && acc.history) || [];
    renderList("events", events.slice().reverse(), function (node, ev) {
      fillTemplate(node, "item", { ts: fmtTs(ev.ts), text: ev.text || "" });
    });

    // 日志（后端已按 preset 过滤；这里只叠加关键字）
    if (S.logs) {
      let lines = S.logs;
      const q = (S.logFilter || "").trim().toLowerCase();
      if (q) {
        lines = lines.filter(function (line) {
          return line.toLowerCase().indexOf(q) >= 0;
        });
      }
      renderList("logs", lines, function (node, line) {
        const m = /^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})[,.]\d+/.exec(line);
        const scope = /(?:^|\s)scope=(local|remote|unknown)(?=\s|$)/.exec(line);
        const label = scope ? { local: "本地", remote: "其他玩家", unknown: "归属未知" }[scope[1]] : "";
        fillTemplate(node, "item", {
          ts: m ? m[1].slice(11) : "",
          text: label ? "【" + label + "】" + line : line,
        });
      });
    }
    renderDailyStats();

    // 献祭
    const off = S.offerings || (s.offerings ? { summary: s.offerings, rows: [] } : null);
    if (off) {
      const sm = off.summary || s.offerings || {};
      const fire = (sm.variant && sm.variant.fire) || {};
      const shade = (sm.variant && sm.variant.shade) || {};
      bindText(document, "offTotal", sm.total || 0);
      bindText(document, "offGroups", sm.groups || 0);
      bindText(document, "offManual", sm.manual || 0);
      bindText(document, "offFire", fire.n || 0);
      bindText(document, "offShade", shade.n || 0);
      renderList("offeringRank", (function () {
        const out = [];
        const boards = (off.leaderboard && off.leaderboard.boards) || [];
        boards.forEach(function (b) {
          (b.rows || []).forEach(function (r, i) {
            out.push({
              board: b.label || "",
              rank: i + 1,
              answer: (r.answer || "—") +
                (r.kind && KIND_TEXT[r.kind] ? " · " + KIND_TEXT[r.kind] : ""),
              value: r.max == null ? "—" : ((r.max > 0 ? "+" : "") + r.max + " " + (b.unit || "")),
              n: r.n == null ? "—" : r.n,
            });
          });
        });
        return out.length ? out : [{ board: "—", rank: "—", answer: "暂无献祭记录", value: "—", n: "—" }];
      })(), function (node, r) {
        fillTemplate(node, "item", r);
      });
      const rows = (off.rows || []).slice(0, 50).map(function (r) {
        const ts = Number(r.ts || 0);
        const d = ts ? new Date(ts * 1000) : null;
        const value = [];
        if (r.stamina != null) value.push("体力 " + r.stamina);
        if (r.spirit != null) value.push("灵视 " + r.spirit);
        if (r.karma != null) value.push("业力 " + r.karma);
        return {
          time: d ? d.toLocaleString() : "—",
          group: r.group || "—",
          uin: r.uin || "—",
          variant: r.variant === "shade" ? "幽影" : r.variant === "fire" ? "火精灵" : (r.variant || "—"),
          answer: r.answer || "（缺答案）",
          kind: KIND_TEXT[r.answer_kind] || r.answer_kind || "—",
          value: value.join(" / ") || "—",
          tier: r.tier || "—",
        };
      });
      renderList("offeringRows", rows.length ? rows : [{
        time: "—", group: "—", uin: "—", variant: "—",
        answer: "暂无献祭记录", kind: "—", value: "—", tier: "—",
      }], function (node, r) {
        fillTemplate(node, "item", r);
      });
    }

    // 全局配置表单不在这里重建：renderAll 会被 2.5s 的 /api/status 轮询调用，
    // 每次重建会把用户正在编辑的输入清空。只由 refreshConfig(force) 显式重建。
  }

  // ---------------------------------------------------------------- 全局配置

  function globalField(key, meta, value, scope) {
    const wrap = document.createElement("label");
    wrap.className = "fd-field";
    wrap.dataset.key = key;
    const label = document.createElement("span");
    label.className = "fd-field-label";
    label.textContent = meta.description || key;
    wrap.appendChild(label);
    let input;
    if (meta.type === "bool") {
      input = document.createElement("input");
      input.type = "checkbox";
      input.className = "fd-switch";
    } else if (meta.type === "int" || meta.type === "float") {
      input = document.createElement("input");
      input.type = "number";
      input.step = meta.type === "int" ? "1" : "any";
    } else if (meta.input === "textarea") {
      input = document.createElement("textarea");
      input.rows = 5;
    } else {
      input = document.createElement("input");
      input.type = "text";
    }
    input.dataset.gkey = key;
    input.dataset.gtype = meta.type || "string";
    input.dataset.gscope = scope || "config";
    if (meta.type === "bool") input.checked = !!value;
    else input.value = value === undefined || value === null ? "" : value;
    wrap.appendChild(input);
    if (meta.hint) {
      const hint = document.createElement("em");
      hint.className = "fd-hint";
      hint.textContent = meta.hint;
      wrap.appendChild(hint);
    }
    return wrap;
  }

  function splitCommandReply(rhs) {
    const m = /\s*(?:[;；]\s*回复\s*[:：]|\|\s*回复\s*[:：])\s*/.exec(rhs);
    if (!m) return [rhs.trim(), ""];
    return [
      rhs.slice(0, m.index).trim(),
      rhs.slice(m.index + m[0].length).trim(),
    ];
  }

  function parseCommandLines(raw) {
    return String(raw || "").split("\n").map(function (line) {
      const value = line.trim();
      if (!value || value.charAt(0) === "#") {
        return { kind: "raw", text: line };
      }
      let idx = value.indexOf("=");
      if (idx < 0) idx = value.indexOf("＝");
      if (idx < 0) return { kind: "raw", text: line };
      const trigger = value.slice(0, idx).trim();
      const rhs = value.slice(idx + 1).trim();
      if (!trigger || !rhs) return { kind: "raw", text: line };
      const pair = splitCommandReply(rhs);
      if (!pair[0]) return { kind: "raw", text: line };
      return {
        kind: "entry", trigger: trigger,
        command: pair[0], reply: pair[1],
      };
    });
  }

  function serializeCommandLines(items) {
    return (items || []).map(function (item) {
      if (item.kind !== "entry") return item.text;
      return item.trigger + "=" + item.command +
        (item.reply ? ";回复:" + item.reply : "");
    }).join("\n");
  }

  function buildCommandEditor(cfg) {
    let items = parseCommandLines((cfg.values || {}).custom_sentence_map || "");
    let editIndex = null;
    let saving = false;

    const wrap = document.createElement("div");
    wrap.style.gridColumn = "1 / -1";
    const hint = document.createElement("p");
    hint.className = "fd-hint";
    hint.textContent =
      "一行一个指令：指令词是群里要发的话，对应指令支持 发送/切换/fish/收益/祭品；" +
      "回复内容可留空（默认不额外回复）。回复由触发这条消息的账号发出。";
    wrap.appendChild(hint);

    const form = document.createElement("div");
    form.className = "fd-account-form";
    form.style.gridTemplateColumns = "repeat(auto-fill,minmax(210px,1fr))";

    function makeField(labelText, placeholder) {
      const label = document.createElement("label");
      label.className = "fd-field";
      const span = document.createElement("span");
      span.className = "fd-field-label";
      span.textContent = labelText;
      const input = document.createElement("input");
      input.type = "text";
      input.placeholder = placeholder;
      label.appendChild(span);
      label.appendChild(input);
      form.appendChild(label);
      return input;
    }

    const triggerInput = makeField("指令词", "例如：沉睡吧，我期待与你的再见");
    const commandInput = makeField(
      "对应指令", "例如：切换 @s 倒转 关、切换 @a 轮转、/发送 111,222 @你好"
    );
    const replyInput = makeField("回复内容", "可留空；留空默认不额外回复");

    const acts = document.createElement("div");
    acts.className = "acts";
    acts.style.marginTop = "8px";
    const saveBtn = document.createElement("button");
    saveBtn.type = "button";
    saveBtn.className = "btn primary";
    saveBtn.textContent = "添加指令";
    const cancelBtn = document.createElement("button");
    cancelBtn.type = "button";
    cancelBtn.className = "btn";
    cancelBtn.textContent = "取消修改";
    cancelBtn.hidden = true;
    acts.appendChild(saveBtn);
    acts.appendChild(cancelBtn);
    wrap.appendChild(form);
    wrap.appendChild(acts);

    const list = document.createElement("div");
    list.style.marginTop = "10px";
    wrap.appendChild(list);

    function resetForm() {
      editIndex = null;
      triggerInput.value = "";
      commandInput.value = "";
      replyInput.value = "";
      saveBtn.textContent = "添加指令";
      cancelBtn.hidden = true;
    }

    function renderList() {
      list.textContent = "";
      const entries = items
        .map(function (item, index) { return { item: item, index: index }; })
        .filter(function (row) { return row.item.kind === "entry"; });
      if (!entries.length) {
        const empty = document.createElement("p");
        empty.className = "fd-hint";
        empty.textContent = "还没有自定义指令。填三个字段后点「添加指令」。";
        list.appendChild(empty);
        return;
      }
      entries.forEach(function (row) {
        const item = row.item;
        const line = document.createElement("div");
        line.className = "li";
        const text = document.createElement("span");
        text.style.whiteSpace = "pre-wrap";
        text.textContent = item.trigger + "  →  " + item.command +
          (item.reply ? "  /  回复：" + item.reply : "");
        const buttons = document.createElement("span");
        const edit = document.createElement("button");
        edit.type = "button";
        edit.className = "fd-btn";
        edit.textContent = "编辑";
        edit.addEventListener("click", function () {
          editIndex = row.index;
          triggerInput.value = item.trigger;
          commandInput.value = item.command;
          replyInput.value = item.reply || "";
          saveBtn.textContent = "保存修改";
          cancelBtn.hidden = false;
          triggerInput.focus();
        });
        const del = document.createElement("button");
        del.type = "button";
        del.className = "fd-btn fd-btn-danger";
        del.textContent = "删除";
        del.addEventListener("click", function () {
          if (!confirm("删除指令：" + item.trigger + "？")) return;
          const next = items.slice();
          next.splice(row.index, 1);
          if (editIndex === row.index) resetForm();
          else if (editIndex !== null && editIndex > row.index) editIndex -= 1;
          persist(next, "已删除指令");
        });
        buttons.appendChild(edit);
        buttons.appendChild(del);
        line.appendChild(text);
        line.appendChild(buttons);
        list.appendChild(line);
      });
    }

    function persist(nextItems, okMessage) {
      if (saving) return Promise.resolve(false);
      saving = true;
      const text = serializeCommandLines(nextItems);
      return api("/api/config", {
        body: { custom_sentence_map: text },
      }).then(function (res) {
        if (!res || res.ok === false) {
          toast((res && res.error) || "保存指令失败");
          return false;
        }
        items = nextItems;
        if (S.config && S.config.values) {
          S.config.values.custom_sentence_map = text;
        }
        resetForm();
        renderList();
        toast(okMessage || "指令已保存");
        return true;
      }).catch(function () {
        toast("网络错误，指令未保存");
        return false;
      }).then(function (result) {
        saving = false;
        return result;
      });
    }

    saveBtn.addEventListener("click", function () {
      const trigger = triggerInput.value.trim();
      const command = commandInput.value.trim();
      const reply = replyInput.value.trim();
      if (!trigger || !command) {
        toast("指令词和对应指令都不能为空");
        if (!trigger) triggerInput.focus();
        else commandInput.focus();
        return;
      }
      if (trigger.indexOf("=") >= 0 || trigger.indexOf("＝") >= 0) {
        toast("指令词里不能包含 =");
        triggerInput.focus();
        return;
      }
      if (trigger.charAt(0) === "#") {
        toast("指令词不能以 # 开头");
        triggerInput.focus();
        return;
      }
      const duplicate = items.some(function (item, index) {
        return item.kind === "entry" && item.trigger === trigger &&
          index !== editIndex;
      });
      if (duplicate) {
        toast("已存在相同的指令词");
        triggerInput.focus();
        return;
      }
      const entry = {
        kind: "entry", trigger: trigger, command: command, reply: reply,
      };
      const next = items.slice();
      if (editIndex === null) next.push(entry);
      else next[editIndex] = entry;
      persist(next, editIndex === null ? "已添加指令" : "已保存指令");
    });

    cancelBtn.addEventListener("click", resetForm);
    renderList();
    return wrap;
  }

  function buildGlobalGroup(g, cfg, scope) {
    const sec = document.createElement("section");
    sec.className = "fd-gsection";
    const h = document.createElement("h4");
    h.textContent = g.label;
    sec.appendChild(h);
    const grid = document.createElement("div");
    grid.className = "fd-ggrid";
    if (g.id === "items") {
      const hint = document.createElement("p");
      hint.className = "fd-hint";
      hint.style.gridColumn = "1 / -1";
      hint.textContent = "旧的禁用清单 / 丢弃 ID / 自动装饵已迁移到道具列表；这里维护全局默认，账号可在编辑账号里覆盖。";
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "fd-btn";
      btn.textContent = "打开道具列表（全局默认）";
      btn.addEventListener("click", function () {
        if (!window.ItemListUI) { toast("道具列表脚本未加载，请刷新页面"); return; }
        window.ItemListUI.open({
          token: token(),
          uin: S.uin || "",
          scope: "default",
          toast: toast,
          onSaved: function () { refreshConfig(true); refreshStatus(); },
        });
      });
      grid.append(hint, btn);
    } else {
      (g.keys || []).forEach(function (k) {
        const meta = cfg.schema[k];
        if (!meta) return;
        grid.appendChild(globalField(k, meta, (cfg.values || {})[k], scope));
      });
    }
    sec.appendChild(grid);
    return sec;
  }

  function fillGlobalForm(force) {
    const cfg = S.config;
    if (!cfg || !cfg.schema) return;
    // 只有显式刷新/首次加载/保存成功才重建；轮询绝不碰表单
    if (!force) return;
    if (S.configDirty || S.templateDirty) return;
    const active = document.activeElement;
    if (active && active.closest && active.closest(
      '[data-list="global_config"], [data-list="account_template"], [data-list="commands_config"]'
    )) {
      return; // 正在输入，别抢焦点
    }
    const groups = cfg.groups || [];
    // 通用配置：不把账号模板、收竿随机词、群指令混进来
    const configGroups = groups.filter(function (g) {
      return g.id !== "account_template" && g.id !== "commands" && g.id !== "reel";
    });
    $$('[data-list="global_config"]').forEach(function (host) {
      // 每次刷新整体重建，避免 refreshConfig(true) 后重复追加一份全局表单
      host.replaceChildren();
      configGroups.forEach(function (g) {
        host.appendChild(buildGlobalGroup(g, cfg, "config"));
      });
    });
    // 账号模板：独立卡片，保存时只提交模板字段
    const templateGroup = groups.find(function (g) { return g.id === "account_template"; });
    $$('[data-list="account_template"]').forEach(function (host) {
      host.replaceChildren();
      if (templateGroup) host.appendChild(buildGlobalGroup(templateGroup, cfg, "template"));
    });
    // 群指令：独立卡片，编辑器仍按原有方式即时保存
    const commandsGroup = groups.find(function (g) { return g.id === "commands"; });
    $$('[data-list="commands_config"]').forEach(function (host) {
      host.replaceChildren();
      if (commandsGroup) host.appendChild(buildCommandEditor(cfg));
    });
  }

  function collectGlobal(scope) {
    const out = {};
    $$("[data-gkey]").forEach(function (el) {
      if (scope && el.dataset.gscope !== scope) return;
      const type = el.dataset.gtype;
      if (type === "bool") {
        out[el.dataset.gkey] = !!el.checked;
        return;
      }
      if (type === "int" || type === "float") {
        // 空输入视为“不修改”，不能变成 0
        if (String(el.value || "").trim() === "") return;
        const num = type === "int" ? parseInt(el.value, 10) : parseFloat(el.value);
        if (Number.isFinite(num)) out[el.dataset.gkey] = num;
        return;
      }
      out[el.dataset.gkey] = el.value;
    });
    return out;
  }

  // ---------------------------------------------------------------- 账号编辑

  function editAccount(uin) {
    // 35 项字段一律以 /api/config 的生效值为准（/api/status 只有运行时子集，
    // 直接拿它预填会清空其余字段、fishing_mode 强制成 invert）。
    refreshConfig(true).then(function () {
      const acc = configAccOf(uin);
      if (!acc) { toast("找不到该账号的配置，请刷新后重试"); return; }
      openAccountEditor(uin, acc);
    }).catch(function (e) { toast(String(e.message || e), 3200); });
  }

  function openItemList(uin) {
    if (!window.ItemListUI) { toast("道具列表脚本未加载，请刷新页面"); return; }
    window.ItemListUI.open({
      token: token(),
      uin: String(uin || S.uin || ""),
      scope: "account",
      toast: toast,
      onSaved: function () { refreshConfig(true); refreshStatus(); },
    });
  }

  function accountGlobalValue(key, type) {
    const meta = (S.config && S.config.schema && S.config.schema[key]) || {};
    const values = (S.config && S.config.values) || {};
    const value = values[key] !== undefined ? values[key] : meta.default;
    if (type === "bool") return value ? "开" : "关";
    if (type === "select") return MODE_TEXT[value] || String(value || "（空）");
    if (value === undefined || value === null || String(value).trim() === "") return "（空）";
    return String(value);
  }

  function globalConfigButton() {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "fd-btn";
    btn.textContent = "钓鱼默认值";
    btn.title = "查看 / 修改账号模板（未单独覆盖的字段都会继承这里）";
    btn.addEventListener("click", function () { openGlobalConfig(); });
    return btn;
  }

  function openGlobalConfig() {
    closeModal();
    switchView("settings");
    switchSettingsTab("defaults");
    window.scrollTo(0, 0);
  }

  function openAccountEditor(uin, acc) {
    if (!S.config || !S.config.account_fields || !S.config.account_fields.length) {
      refreshConfig(true).then(function () {
        const list = ((S.config && S.config.accounts) || []);
        const fresh = list.filter(function (x) { return x.uin === uin; })[0];
        if (fresh) openAccountEditor(uin, fresh);
      });
      return;
    }
    const fields = accountFieldList();
    const modeOnly = accountModeMap();
    const form = document.createElement("div");
    form.className = "fd-account-form";
    const inputs = {};
    const inheritBoxes = {};
    const itemBox = document.createElement("div");
    itemBox.className = "fd-item-switches";
    const itemTitle = document.createElement("h4");
    itemTitle.textContent = "道具列表";
    const itemHint = document.createElement("p");
    itemHint.className = "fd-hint";
    itemHint.textContent = "使用 / 丢弃 / 禁用明细在道具列表里设置；这里的总开关可单独覆盖全局模板。";
    const itemGrid = document.createElement("div");
    itemGrid.className = "fd-item-switch-grid";
    const itemBtn = document.createElement("button");
    itemBtn.type = "button";
    itemBtn.className = "fd-btn";
    itemBtn.textContent = "打开道具列表";
    itemBtn.addEventListener("click", function () {
      if (!window.ItemListUI) { toast("道具列表脚本未加载，请刷新页面"); return; }
      window.ItemListUI.open({
        token: token(),
        uin: uin,
        scope: "account",
        toast: toast,
        onSaved: function () { refreshConfig(true); refreshStatus(); },
      });
    });
    itemBox.append(itemTitle, itemHint, itemGrid);
    form.appendChild(itemBox);
    fields.forEach(function (f) {
      const key = f[0], labelText = f[1], type = f[2];
      const source = acc.sources && acc.sources[key] === "account" ? "account" : "global";
      const wrap = document.createElement("div");
      wrap.className = "fd-field";
      wrap.dataset.akey = key;

      const head = document.createElement("div");
      head.className = "fd-field-head";
      const span = document.createElement("span");
      span.className = "fd-field-label";
      span.textContent = labelText;
      const inheritLabel = document.createElement("label");
      inheritLabel.className = "fd-inherit";
      const inherit = document.createElement("input");
      inherit.type = "checkbox";
      inherit.checked = source !== "account";
      inheritLabel.append(inherit, document.createTextNode(" 按全局"));
      head.append(span, inheritLabel);
      wrap.appendChild(head);

      let input;
      if (type === "select") {
        input = document.createElement("select");
        [["invert", "倒转"], ["rotate", "轮转"], ["weave", "编织"], ["custom", "自定义"], ["starhole", "星孔"]].forEach(function (o) {
          const opt = document.createElement("option");
          opt.value = o[0];
          opt.textContent = o[1];
          input.appendChild(opt);
        });
        input.value = acc.fishing_mode || "invert";
      } else if (type === "bool") {
        input = document.createElement("input");
        input.type = "checkbox";
        input.className = "fd-switch";
        input.checked = !!acc[key];
      } else if (type === "int") {
        input = document.createElement("input");
        input.type = "number";
        input.step = "1";
        input.value = acc[key] == null ? "" : acc[key];
      } else {
        input = document.createElement("input");
        input.type = "text";
        input.value = acc[key] == null ? "" : acc[key];
      }
      input.dataset.akey = key;
      wrap.appendChild(input);

      const hint = document.createElement("p");
      hint.className = "fd-hint fd-global-hint";
      hint.textContent = "全局值：" + accountGlobalValue(key, type);
      wrap.appendChild(hint);

      const syncInherit = function () {
        const on = inherit.checked;
        input.disabled = on;
        wrap.classList.toggle("fd-inherited", on);
        hint.textContent = "全局值：" + accountGlobalValue(key, type);
      };
      inherit.addEventListener("change", syncInherit);
      syncInherit();

      inputs[key] = input;
      inheritBoxes[key] = inherit;
      (key === "bait_dual_enabled" ? itemGrid : form).appendChild(wrap);
    });
    const itemActs = document.createElement("div");
    itemActs.style.display = "flex";
    itemActs.style.flexWrap = "wrap";
    itemActs.style.gap = "8px";
    itemActs.append(itemBtn);
    itemBox.appendChild(itemActs);
    function applyMode(mode) {
      fields.forEach(function (f) {
        const only = modeOnly[f[0]];
        const wrap = $('[data-akey="' + f[0] + '"]', form);
        if (!wrap) return;
        const show = !only || only.indexOf(mode) >= 0;
        wrap.style.display = show ? "" : "none";
      });
    }
    if (inputs.fishing_mode) {
      inputs.fishing_mode.addEventListener("change", function () { applyMode(inputs.fishing_mode.value); });
    }
    applyMode(acc.fishing_mode || "invert");

    modal({
      title: "编辑账号 " + uin,
      headExtra: globalConfigButton(),
      body: form,
      buttons: [
        { text: "取消", onClick: closeModal },
        {
          text: "保存",
          kind: "primary",
          onClick: function () {
            const changed = {};
            const reset = [];
            fields.forEach(function (f) {
              const key = f[0], type = f[2];
              const el = inputs[key];
              const inherit = inheritBoxes[key];
              if (!el || !inherit) return;
              const source = acc.sources && acc.sources[key] === "account" ? "account" : "global";
              if (inherit.checked) {
                if (source === "account") reset.push(key);
                return;
              }
              let v;
              if (type === "bool") v = !!el.checked;
              else if (type === "int") {
                const raw = String(el.value == null ? "" : el.value).trim();
                if (raw === "") return; // 空数字=未改，不写 0/NaN
                v = parseInt(raw, 10);
                if (!Number.isFinite(v)) return;
              } else v = el.value;
              if (type === "text" && String(v).trim() === "") {
                // 空文本从来不会覆盖全局（后端也按空值回落），直接恢复继承
                if (source === "account") reset.push(key);
                return;
              }
              let cur;
              if (type === "bool") cur = !!acc[key];
              else if (type === "int") cur = parseInt(acc[key] == null ? 0 : acc[key], 10);
              else cur = acc[key] == null ? "" : String(acc[key]);
              // 从「按全局」切到「账号」时，即使值相同也写入覆盖
              if (source !== "account" || String(v) !== String(cur)) changed[key] = v;
            });
            const resetKeys = Array.from(new Set(reset));
            const changedKeys = Object.keys(changed);
            if (!changedKeys.length && !resetKeys.length) {
              closeModal();
              toast("没有变化");
              return;
            }
            const body = {};
            if (changedKeys.length) {
              body.accounts = {};
              body.accounts[uin] = changed;
            }
            if (resetKeys.length) {
              body.account_reset = {};
              body.account_reset[uin] = resetKeys;
            }
            api("/api/config", { body: body })
              .then(function (res) {
                if (!res || res.ok === false) { toast((res && res.error) || "保存失败"); return; }
                const parts = [];
                if (changedKeys.length) parts.push("已保存 " + changedKeys.length + " 项");
                if (resetKeys.length) parts.push("恢复全局 " + resetKeys.length + " 项");
                toast(parts.join("，"));
                closeModal();
                refreshConfig(true);
                refreshStatus();
              })
              .catch(function () { toast("网络错误，未保存"); });
          },
        },
      ],
    });
  }

  function addAccountModal() {
    const form = document.createElement("div");
    form.className = "fd-account-form";
    form.innerHTML =
      '<label class="fd-field"><span class="fd-field-label">QQ 号（UIN）</span><input type="text" data-add="uin" placeholder="例如 100001"></label>' +
      '<label class="fd-field"><span class="fd-field-label">协议端</span><select data-add="protocol"><option value="anchor">fishauto协议端（内置，推荐）</option><option value="snowluma">SnowLuma（外置）</option></select></label>' +
      '<label class="fd-field" data-add-row="login"><span class="fd-field-label">登录方式</span><select data-add="login_mode"><option value="qr">扫码登录</option><option value="password">密码登录</option></select></label>' +
      '<label class="fd-field" data-add-row="password" hidden><span class="fd-field-label">QQ 密码（只存 MD5）</span><input type="password" data-add="password" autocomplete="new-password" placeholder="密码只以 md5 写进实例配置"></label>' +
      '<label class="fd-field" data-add-row="qqdir"><span class="fd-field-label">QQ 安装目录（可留空自动找）</span><input type="text" data-add="qq_dir" placeholder="例如 C:\\Program Files\\Tencent\\QQNT"></label>' +
      '<label class="fd-field"><span class="fd-field-label">群 A（需 @，可留空用全局）</span><input type="text" data-add="group_a" placeholder="留空用全局"></label>' +
      '<label class="fd-field"><span class="fd-field-label">群 B（不需 @，可留空用全局）</span><input type="text" data-add="group_b" placeholder="留空用全局"></label>' +
      '<p class="fd-hint">fishauto协议端会为这个号起一个独立实例（约 200MB 内存）。密码登录失败不会自动弹二维码；需要短信/设备验证时会显示验证链接，也可以手动「改为扫码登录」。</p>';
    const q = function (k) { return ($('[data-add="' + k + '"]', form).value || "").trim(); };
    const syncRows = function () {
      const proto = q("protocol");
      const mode = q("login_mode");
      const show = function (name, on) {
        const row = $('[data-add-row="' + name + '"]', form);
        if (!row) return;
        // 必须摘 hidden 属性：base.css 里有 `[hidden]{display:none!important}`，
        // 光设 style.display 会被它压住，密码框就永远出不来。
        row.hidden = !on;
        row.style.display = on ? "grid" : "none";
      };
      show("login", proto === "anchor");
      show("password", proto === "anchor" && mode === "password");
      show("qqdir", proto === "anchor");
    };
    modal({ title: "添加账号", body: form, buttons: [
      { text: "取消", onClick: closeModal },
      { text: "添加", kind: "primary", onClick: function () {
          const uin = q("uin");
          if (!/^\d{5,12}$/.test(uin)) { toast("请输入 5 位以上数字 QQ 号"); return; }
          const protocol = q("protocol") || "anchor";
          const loginMode = protocol === "anchor" ? (q("login_mode") || "qr") : "qr";
          const password = q("password");
          if (loginMode === "password" && !password) { toast("密码登录要填密码"); return; }
          const override = {};
          if (q("group_a")) override.group_a = q("group_a");
          if (q("group_b")) override.group_b = q("group_b");
          const body = { op: "add", uin: uin, protocol: protocol, login_mode: loginMode,
                         qr_fallback: true, configure: true };
          if (password) body.password = password;
          if (q("qq_dir")) body.qq_dir = q("qq_dir");
          if (Object.keys(override).length) body.override = override;
          toast("正在装实例…");
          api("/api/accounts", { body: body }).then(function (res) {
            if (!res || res.ok === false) { toast((res && res.error) || "添加失败"); return; }
            closeModal();
            S.uin = uin;
            localStorage.setItem(UIN_KEY, uin);
            toast(res.warning || ("已添加 " + uin));
            refreshConfig(true); refreshStatus(); refreshAccountEntries(true);
            if (protocol === "anchor") openLogin(uin);
          });
        } },
    ] });
    $$("[data-add]", form).forEach(function (el) {
      el.addEventListener("change", syncRows);
    });
    syncRows();
  }

  // 登录 / 二维码
  function openLogin(uin) {
    const body = document.createElement("div");
    body.innerHTML =
      '<div class="li"><span>状态</span><span class="v" data-login="state">查询中…</span></div>' +
      '<div class="li"><span>实例</span><span class="v" data-login="pid">—</span></div>' +
      '<div data-login="verify"></div>' +
      '<div data-login="qrwrap" style="text-align:center;margin:12px 0"></div>' +
      '<p class="fd-hint">二维码约两分钟过期，过期会自动换一张。手机 QQ 扫码后要在手机上点「确认登录」。</p>';
    const wrap = $('[data-login="qrwrap"]', body);
    let timer = null;
    const stop = function () { if (timer) { clearInterval(timer); timer = null; } };
    const vBox = $('[data-login="verify"]', body);
    const qBox = $('[data-login="qrwrap"]', body);
    let lastVerifySig = null;
    let lastQrSrc = "";
    const escAttr = function (s) {
      return String(s || "").replace(/&/g, "&amp;").replace(/"/g, "%22").replace(/</g, "%3C").replace(/>/g, "%3E");
    };
    const paint = function (st) {
      $('[data-login="state"]', body).textContent = LOGIN_TEXT[st.state] || st.state || "未知";
      const sig = st.signals || {};
      $('[data-login="pid"]', body).textContent =
        (sig.running ? "运行中" : "未运行") + " · 端口 " + (st.http_port || "—") +
        (sig.hub_connected ? " · 已反连" : "");

      // 安全验证：直接嵌在控制台里，不另开网页（腾讯这页没有 X-Frame-Options）
      const v = st.verify || null;
      const vUrl = v && /^https:\/\//i.test(v.url) ? v.url : "";
      const vSig = v ? (v.kind + "|" + vUrl + "|" + (v.text || "") + "|" + (st.note || "")) : "";
      if (vSig !== lastVerifySig) {
        lastVerifySig = vSig;
        if (!v) {
          vBox.innerHTML = "";
        } else {
          vBox.innerHTML =
            '<div style="margin:10px 0;padding:10px;border:1px solid #d9a400;border-radius:8px;background:#fff8e6">' +
            "<div><b>" + escText(v.text) + "</b></div>" +
            (vUrl && v.kind === "sms"
              ? '<div style="margin-top:8px;font-size:13px;line-height:1.6">' +
                "注意：这是 QQ <b>客户端</b>的验证页，票据只回传给 QQ 客户端；在浏览器/嵌入页里验证完也拿不到票据，" +
                "进不了「发送/输入短信验证码」那一步。<br>" +
                "请点下面的「<b>改为扫码登录</b>」——扫一次码之后这个号也能快登；" +
                "或者先用桌面 QQ 登录一次这个号（完成设备验证），再回来点「重启实例」试密码登录。" +
                "</div>"
              : (vUrl
                ? '<div style="margin-top:8px">' +
                  '<button type="button" class="fd-btn fd-btn-primary" data-verify-open="1">在同一页打开验证页</button>' +
                  '<span style="font-size:12px;margin-left:8px">验证完用浏览器「后退」回来，再点「重启实例」</span></div>' +
                  '<iframe title="QQ 安全验证" src="' + escAttr(vUrl) + '" referrerpolicy="no-referrer" ' +
                  'style="width:100%;height:520px;border:1px solid #e3e3e6;border-radius:8px;background:#fff;margin-top:8px"></iframe>' +
                  '<div style="margin-top:6px;font-size:12px">如果点不动或验证后不跳转，用上面那个按钮在同一页打开。' +
                  '<a href="' + escAttr(vUrl) + '" target="_blank" rel="noreferrer">新窗口打开</a></div>'
                : "")) +
            (st.note ? '<div style="margin-top:6px;font-size:12px">' + escText(st.note) + "</div>" : "") +
            "</div>";
          const openBtn = vBox.querySelector("[data-verify-open]");
          if (openBtn && vUrl) {
            openBtn.addEventListener("click", function () { window.location.href = vUrl; });
          }
        }
      }

      const qrSrc = (st.qr && st.qr.path)
        ? ("/api/accounts/" + encodeURIComponent(st.uin || uin) + "/qr?token=" +
           encodeURIComponent(token()) + "&rev=" + encodeURIComponent(st.qr.rev || Math.floor((st.qr.age || 0) / 10)))
        : "";
      if (qrSrc !== lastQrSrc || (qrSrc && qBox.querySelector("img")?.complete && !qBox.querySelector("img").naturalWidth)) {
        lastQrSrc = qrSrc;
        qBox.innerHTML = qrSrc
          ? '<img alt="二维码" style="max-width:240px;border-radius:8px" src="' + qrSrc + '">' +
            (st.qr.link ? '<div style="word-break:break-all;font-size:12px;margin-top:6px">' + escText(st.qr.link) + "</div>" : "")
          : "";
      }
    };
    let loading = false;
    const poll = function () {
      if (!body.isConnected) { stop(); return; }
      if (loading) return;
      loading = true;
      api("/api/accounts/" + encodeURIComponent(uin) + "/login").then(function (st) {
        if (!body.isConnected) { stop(); return; }
        if (st && st.ok !== false) paint(st);
        else $('[data-login="state"]', body).textContent = st?.error || "无法读取登录状态";
        if (st && st.state === "online") { stop(); refreshAccountEntries(true); }
      }).catch(function () {
        $('[data-login="state"]', body).textContent = "无法查询，请检查连接";
      }).finally(function () { loading = false; });
    };
    const resumePoll = function () {
      if (!body.isConnected) return;
      stop();
      timer = setInterval(poll, 2500);
      poll();
    };
    modal({ title: "登录 " + uin, body: body, footer: true, buttons: [
      { text: "重新出码", onClick: function () {
          api("/api/accounts/" + encodeURIComponent(uin) + "/force_qr", { body: {} })
            .then(function (r) { toast(!r || r.ok === false ? (r?.error || "失败") : "已重启，等新码"); resumePoll(); });
        } },
      { text: "改为扫码登录", onClick: function () {
          api("/api/accounts/" + encodeURIComponent(uin) + "/password",
              { body: { password: "", login_mode: "qr" } })
            .then(function (r) {
              if (!r || r.ok === false) { toast((r && r.error) || "切换失败"); return; }
              toast("已改为扫码登录，正在出码"); resumePoll();
            });
        } },
      { text: "重启实例", onClick: function () {
          api("/api/accounts/" + encodeURIComponent(uin) + "/restart", { body: {} })
            .then(function (r) { toast(!r || r.ok === false ? (r?.error || "失败") : "已重启"); resumePoll(); });
        } },
      { text: "关闭", kind: "primary", onClick: function () { stop(); closeModal(); } },
    ] });
    resumePoll();
  }

  const LOGIN_TEXT = {
    online: "在线", online_no_hub: "已登录（等待反连）", waiting_qr: "等待扫码",
    scanned: "已扫码，请在手机 QQ 确认", connecting: "已确认，等待协议连接",
    qr_retry: "旧码已失效，等待新码", retrying: "协议异常退出，守护正在重试",
    account_mismatch: "扫码账号不匹配，请用本账号重新扫码",
    starting: "启动中", failed: "登录失败", stopped: "未运行", duplicate_wait: "号在别处在线，等待中",
    need_verify: "需要验证", offline: "离线",
  };

  function openPassword(uin) {
    const body = document.createElement("div");
    body.innerHTML =
      '<label class="fd-field"><span class="fd-field-label">新密码（只存 MD5；留空则改为扫码登录）</span><input type="password" data-pw="password" autocomplete="new-password"></label>' +
      '<label class="fd-field"><span class="fd-field-label">登录方式</span><select data-pw="mode"><option value="password">密码登录</option><option value="qr">扫码登录</option></select></label>' +
      '<label class="fd-field"><span class="fd-field-label">失败时允许扫码</span><select data-pw="fallback"><option value="1">允许（推荐）</option><option value="0">不允许</option></select></label>' +
      '<p class="fd-hint">保存后会重启这个号的实例。密码不会出现在日志和接口回包里。</p>';
    modal({ title: "改密码 " + uin, body: body, buttons: [
      { text: "取消", onClick: closeModal },
      { text: "保存并重启", kind: "primary", onClick: function () {
          const pw = ($('[data-pw="password"]', body).value || "");
          const mode = $('[data-pw="mode"]', body).value;
          if (mode === "password" && !pw) { toast("密码登录要填密码"); return; }
          api("/api/accounts/" + encodeURIComponent(uin) + "/password", { body: {
            password: pw, login_mode: mode,
            qr_fallback: $('[data-pw="fallback"]', body).value === "1",
          } }).then(function (r) {
            if (!r || r.ok === false) { toast((r && r.error) || "保存失败"); return; }
            closeModal(); toast("已保存并重启"); openLogin(uin);
          });
        } },
    ] });
  }

  // 导入已有fishauto协议端实例
  function openImportHomes() {
    const body = document.createElement("div");
    body.innerHTML = '<p class="fd-hint">扫描本机已有的协议端实例，接管会将实例目录和登录状态复制到程序目录。</p><div data-list-homes></div>';
    const host = $("[data-list-homes]", body);
    const paint = function (items) {
      host.innerHTML = "";
      if (!items.length) { host.textContent = "没扫到可接管的实例"; return; }
      items.forEach(function (it) {
        const row = document.createElement("div");
        row.className = "li";
        row.innerHTML = "<span>" + it.uin + " · " + (it.managed ? "包内" : it.home) +
          (it.configured ? "（已在列表）" : "") + "</span>";
        const b = document.createElement("button");
        b.className = "fd-btn";
        b.type = "button";
        b.textContent = "接管";
        b.disabled = !!it.configured;
        b.addEventListener("click", function () {
          api("/api/anchor/adopt", { body: { uin: it.uin, src: it.home } }).then(function (r) {
            if (!r || r.ok === false) { toast((r && r.error) || "接管失败"); return; }
            toast("已接管，重启程序后按新端口重连");
            closeModal();
            refreshConfig(true); refreshAccountEntries(true);
          });
        });
        row.appendChild(b);
        host.appendChild(row);
      });
    };
    api("/api/anchor/scan").then(function (r) {
      paint((r && r.homes) || []);
    });
    modal({ title: "导入已有fishauto协议端实例", body: body, buttons: [{ text: "关闭", onClick: closeModal }] });
  }

  // 自定义 UI
  function uiTokenQuery() {
    return token() ? "?token=" + encodeURIComponent(token()) : "";
  }

  function customUiUrl(id) {
    return "/custom/" + encodeURIComponent(id) + "/" + uiTokenQuery();
  }

  function refreshUiList() {
    api("/api/ui/list").then(function (r) {
      const host = $('[data-list="custom_uis"]');
      if (!host) return;
      const items = (r && r.items) || [];
      const active = (r && r.active) || "";
      host.innerHTML = "";

      const summary = document.createElement("div");
      summary.className = "li";
      const summaryLabel = document.createElement("span");
      summaryLabel.textContent = "当前界面";
      const summaryValue = document.createElement("b");
      summaryValue.textContent = active ? "自定义 · " + active : "Fluent 12（内置）";
      summary.appendChild(summaryLabel);
      summary.appendChild(summaryValue);
      host.appendChild(summary);

      const builtin = document.createElement("div");
      builtin.className = "li";
      const builtinName = document.createElement("span");
      builtinName.textContent = "Fluent 12（内置）";
      const bb = document.createElement("button");
      bb.className = "fd-btn"; bb.type = "button";
      bb.textContent = active ? "启用并打开" : "当前";
      bb.disabled = !active;
      bb.addEventListener("click", function () { setActiveUi("", true); });
      builtin.appendChild(builtinName);
      builtin.appendChild(bb);
      host.appendChild(builtin);

      items.forEach(function (it) {
        const row = document.createElement("div");
        row.className = "li";
        const info = document.createElement("span");
        info.textContent = it.id + " · " + Math.round(it.size / 1024) + " KB" +
          (it.active ? " · 当前" : "");
        const acts = document.createElement("span");

        const preview = document.createElement("button");
        preview.className = "fd-btn"; preview.type = "button"; preview.textContent = "预览";
        preview.addEventListener("click", function () {
          window.open(customUiUrl(it.id), "_blank", "noopener");
        });

        const on = document.createElement("button");
        on.className = "fd-btn"; on.type = "button";
        on.textContent = it.active ? "打开" : "启用并打开";
        on.addEventListener("click", function () {
          if (it.active) location.href = customUiUrl(it.id);
          else setActiveUi(it.id, true);
        });

        const del = document.createElement("button");
        del.className = "fd-btn fd-btn-danger"; del.type = "button"; del.textContent = "删除";
        del.addEventListener("click", function () {
          if (!confirm("删除 UI " + it.id + "？")) return;
          api("/api/ui/" + encodeURIComponent(it.id), { method: "DELETE" }).then(function (x) {
            toast(x && x.ok === false ? (x.error || "删除失败") : "已删除");
            refreshUiList();
          });
        });

        acts.appendChild(preview);
        acts.appendChild(on);
        acts.appendChild(del);
        row.appendChild(info);
        row.appendChild(acts);
        host.appendChild(row);
      });
    });
  }

  function setActiveUi(id, open) {
    return api("/api/ui/activate", { body: { id: id } }).then(function (r) {
      if (!r || r.ok === false) {
        toast((r && r.error) || "切换失败");
        return false;
      }
      refreshUiList();
      if (open) {
        location.href = id
          ? customUiUrl(id)
          : "/ui-12.html" + uiTokenQuery();
      } else {
        toast(id ? "已启用，刷新页面生效" : "已恢复内置界面");
      }
      return true;
    }).catch(function () {
      toast("网络错误，切换失败");
      return false;
    });
  }

  function importUi() {
    const f = document.getElementById("ui-zip");
    if (!f || !f.files || !f.files[0]) { toast("先选一个 zip"); return; }
    const fd = new FormData();
    fd.append("file", f.files[0]);
    const idEl = document.getElementById("ui-id");
    if (idEl && idEl.value.trim()) fd.append("id", idEl.value.trim());
    toast("正在导入…");
    fetch("/api/ui/import?token=" + encodeURIComponent(token()), { method: "POST", body: fd })
      .then(function (r) { return r.json().catch(function () { return { ok: false, error: "HTTP " + r.status }; }); })
      .then(function (res) {
        if (!res || res.ok === false) { toast((res && res.error) || "导入失败"); return; }
        f.value = "";
        refreshUiList();
        const body = document.createElement("div");
        body.style.lineHeight = "1.9";
        const msg = document.createElement("p");
        msg.style.margin = "0 0 8px";
        msg.textContent =
          "已导入自定义 UI「" + res.id + "」。可以预览，或立即启用并打开。" +
          "如果页面有问题，可随时用下面的链接恢复内置界面。";
        const recover = document.createElement("a");
        recover.href = "/ui-12.html" + uiTokenQuery();
        recover.textContent = "打开内置界面（恢复用）";
        body.appendChild(msg);
        body.appendChild(recover);
        modal({
          title: "导入成功",
          body: body,
          buttons: [
            { text: "稍后", onClick: closeModal },
            {
              text: "预览",
              onClick: function () {
                window.open(customUiUrl(res.id), "_blank", "noopener");
              },
            },
            {
              text: "立即启用并打开",
              kind: "primary",
              onClick: function () { closeModal(); setActiveUi(res.id, true); },
            },
          ],
        });
      })
      .catch(function () { toast("上传失败"); });
  }


  function importUpdate() {
    const inp = document.createElement("input");
    inp.type = "file";
    inp.accept = ".zip";
    inp.addEventListener("change", function () {
      const f = inp.files && inp.files[0];
      if (!f) return;
      const fd = new FormData();
      fd.append("file", f);
      toast("正在导入更新…", 4000);
      fetch("/api/update/import?token=" + encodeURIComponent(token()), { method: "POST", body: fd })
        .then(function (r) { return r.json().catch(function () { return { ok: false, error: "HTTP " + r.status }; }); })
        .then(function (res) {
          if (!res || res.ok === false) { toast((res && res.error) || "更新失败", 6000); return; }
          if (res.restarting) {
            modal({
              title: "更新完成，正在重启主程序",
              body: '<div style="line-height:1.9">' +
                "版本：<b>" + res.from + " → " + res.to + "</b><br>" +
                "写入 " + res.written + " 个文件，清理 " + res.removed + " 个旧文件<br>" +
                (res.backup ? "备份：<code>" + res.backup + "</code><br>" : "") +
                (res.skipped && res.skipped.length
                  ? "跳过（文件被占用）：" + res.skipped.join("、") + "<br>" : "") +
                "<br>主程序正在自动重启。" +
                "<br>页面会在新进程起来后自动刷新。" +
                "</div>",
              buttons: [{ text: "知道了", kind: "primary", onClick: closeModal }],
            });
            const target = String(res.to || "");
            const started = Date.now();
            const timer = setInterval(function () {
              api("/api/status").then(function (st) {
                if (st && st.ok !== false && (!target || String(st.version || "") === target)) {
                  clearInterval(timer);
                  location.reload();
                }
              }).catch(function () {});
              if (Date.now() - started > 60000) {
                clearInterval(timer);
                toast("主程序还没回来；可双击 start.bat 兜底（不要运行 stop.bat）", 8000);
              }
            }, 2000);
            return;
          }
          // 旧版 updater（首次 5.3.x → 5.4.0）没有自重启代码
          modal({
            title: "更新完成，首次升级需重启一次",
            body: '<div style="line-height:1.9">' +
              "版本：<b>" + res.from + " → " + res.to + "</b><br>" +
              "写入 " + res.written + " 个文件，清理 " + res.removed + " 个旧文件<br>" +
              (res.backup ? "备份：<code>" + res.backup + "</code><br>" : "") +
              "<br><b>首次从旧版升级需要手动重启一次</b>（旧版 updater 没有自重启代码）。<br>" +
              "请关闭旧进程，再双击 <code>start.bat</code>。" +
              "从这以后，后续更新都会自动重启。" +
              (res.restart_error ? "<br><span style=\"color:#b00\">" + res.restart_error + "</span>" : "") +
              "</div>",
            buttons: [{ text: "知道了", kind: "primary", onClick: closeModal }],
          });
        })
        .catch(function () { toast("上传失败", 5000); });
    });
    inp.click();
  }


  function removeAccount(uin) {
    modal({
      title: "移除账号 " + uin,
      body: "移除该账号的本机监听和调度。",
      buttons: [
        { text: "取消", onClick: closeModal },
        {
          text: "移除", kind: "danger",
          onClick: function () {
            api("/api/accounts", { body: { op: "remove", uin: uin } }).then(function (res) {
              if (!res || res.ok === false) { toast((res && res.error) || "移除失败"); return; }
              closeModal();
              toast("已移除 " + uin);
              refreshConfig(true);
              refreshStatus();
              refreshAccountEntries(true);
            });
          },
        },
      ],
    });
  }

  // ---------------------------------------------------------------- 数据刷新

  function mergeLightStatus(full, light) {
    if (!full || !full.accounts) return light;
    const byUin = {};
    (full.accounts || []).forEach(function (a) { byUin[String(a.uin)] = a; });
    const accounts = (light.accounts || []).map(function (la) {
      const base = byUin[String(la.uin)] || {};
      return Object.assign({}, base, la);
    });
    const out = Object.assign({}, full, light);
    out.accounts = accounts;
    out.offerings = full.offerings;
    out.storage = full.storage;
    out.log_tail = full.log_tail;
    return out;
  }

  let statusRequest, pendingFull = false;
  function refreshStatus(forceFull) {
    if (statusRequest) {
      if (forceFull === true) pendingFull = true;
      return statusRequest;
    }
    statusRequest = fetchStatus(forceFull).finally(function () {
      statusRequest = null;
      if (pendingFull) { pendingFull = false; return refreshStatus(true); }
    });
    return statusRequest;
  }

  function fetchStatus(forceFull) {
    // 2.5s 轮询走轻量（light=1）；每 30s（或手动刷新）拉一次全量补物品/献祭/存储/历史。
    const nowMs = Date.now();
    const needFull = forceFull === true || !S.status || !S._fullStatusAt || (nowMs - S._fullStatusAt > 30000);
    const baseQ = S.uin ? "?uin=" + encodeURIComponent(S.uin) : "";
    const q = needFull ? baseQ : (baseQ ? baseQ + "&light=1" : "?light=1");
    return api("/api/status" + q + (q ? "&" : "?") + "tasks=1").then(function (s) {
      if (!s || s.ok === false) { S.online = false; renderOffline(); return; }
      S.online = true;
      renderOnline();
      if (needFull) {
        S._fullStatusAt = nowMs;
        S.status = s;
      } else {
        S.status = mergeLightStatus(S.status, s);
      }
      if (!S.uin || !accOf(S.uin)) {
        const first = (S.status.accounts || [])[0];
        if (first) { S.uin = String(first.uin); localStorage.setItem(UIN_KEY, S.uin); }
      }
      renderAll();
      document.dispatchEvent(new Event("fish-status"));
    }).catch(function () {
      S.online = false;
      renderOffline();
    });
  }

  function renderOffline() {
    let b = $("#fd-offline-banner");
    if (!b) {
      b = document.createElement("div");
      b.id = "fd-offline-banner";
      b.textContent = "控制台断开：服务未启动或网络异常（正在自动重试）";
      document.body.appendChild(b);
    }
    b.style.display = "";
    $$('[data-online="1"]').forEach(function (el) { el.style.display = "none"; });
    $$('[data-online="0"]').forEach(function (el) { el.style.display = ""; });
  }
  function renderOnline() {
    const b = $("#fd-offline-banner");
    if (b) b.style.display = "none";
  }

  function refreshConfig(force) {
    if (S.config && !force) return Promise.resolve();
    return api("/api/config").then(function (c) {
      if (c && c.ok !== false) {
        S.config = c;
        fillGlobalForm(true);
        renderReelLibrary();
      }
    }).catch(function () {});
  }

  // ---------------------------------------------------------------- 收竿词库

  function reelLibrary() {
    const raw = S.config && S.config.values ? S.config.values.reel_library : "";
    if (Array.isArray(raw)) return raw.filter(function (x) { return String(x || "").trim(); });
    return String(raw || "").split(/\r?\n/).map(function (x) { return x.trim(); }).filter(Boolean);
  }

  function setReelLibrary(list) {
    if (!S.config) S.config = { values: {} };
    if (!S.config.values) S.config.values = {};
    S.config.values.reel_library = list.join("\n");
    renderReelLibrary();
  }

  function saveReelLibrary(list) {
    api("/api/config", { body: { reel_library: list.join("\n") } }).then(function (res) {
      if (!res || res.ok === false) { toast((res && res.error) || "保存失败"); return; }
      toast("词库已保存（" + list.length + " 条）");
      S.globalDirty = false;
      refreshConfig(true);
    }).catch(function () { toast("网络错误，词库未保存"); });
  }

  function renderReelLibrary() {
    const host = document.getElementById("reel-library-list");
    if (!host) return;
    const list = reelLibrary();
    host.textContent = "";
    if (!list.length) {
      host.textContent = "词库为空：收竿仍发默认「收竿」。";
      return;
    }
    const head = document.createElement("div");
    head.textContent = "当前词库 " + list.length + " 条（可删除单条）：";
    host.appendChild(head);
    list.forEach(function (word, idx) {
      const row = document.createElement("div");
      row.style.display = "flex";
      row.style.justifyContent = "space-between";
      row.style.alignItems = "center";
      row.style.gap = "8px";
      row.style.padding = "4px 0";
      const text = document.createElement("span");
      text.textContent = word;
      const del = document.createElement("button");
      del.className = "btn danger";
      del.type = "button";
      del.textContent = "删除";
      del.addEventListener("click", function () {
        const next = reelLibrary();
        next.splice(idx, 1);
        setReelLibrary(next);
        saveReelLibrary(next);
      });
      row.append(text, del);
      host.appendChild(row);
    });
  }

  function reelAdd(fromBatch) {
    const el = document.getElementById("reel-library-input");
    if (!el) return;
    const raw = el.value || "";
    const parts = fromBatch
      ? raw.split(/\r?\n/).map(function (x) { return x.trim(); }).filter(Boolean)
      : [raw.trim()].filter(Boolean);
    if (!parts.length) { toast("先输入要添加的词"); return; }
    const list = reelLibrary().concat(parts);
    setReelLibrary(list);
    saveReelLibrary(list);
    el.value = "";
  }

  function reelImportFile(file) {
    const reader = new FileReader();
    reader.onload = function () {
      try {
        const text = String(reader.result || "");
        let parts = [];
        try {
          const data = JSON.parse(text);
          if (Array.isArray(data)) parts = data.map(function (x) { return String(x || "").trim(); }).filter(Boolean);
          else if (Array.isArray(data.words)) parts = data.words.map(function (x) { return String(x || "").trim(); }).filter(Boolean);
        } catch (e) {
          parts = text.split(/\r?\n/).map(function (x) { return x.trim(); }).filter(Boolean);
        }
        if (!parts.length) { toast("文件里没有可导入的词"); return; }
        const list = reelLibrary().concat(parts);
        setReelLibrary(list);
        saveReelLibrary(list);
      } catch (err) {
        toast("导入失败：" + err);
      }
    };
    reader.readAsText(file, "utf-8");
  }

  function refreshOfferings(force) {
    if (S.offerings && !force) return Promise.resolve();
    return api("/api/offerings").then(function (o) {
      if (o && o.ok !== false) {
        S.offerings = {
          summary: o.summary,
          rows: o.rows || [],
          leaderboard: o.leaderboard || { boards: [] },
        };
        renderAll();
      }
    }).catch(function () {});
  }

  function refreshAccountEntries(force) {
    if (S.accountEntries && !force) return Promise.resolve();
    return api("/api/accounts").then(function (r) {
      if (r && r.ok !== false) { S.accountEntries = r.accounts || []; renderAll(); }
    }).catch(function () {});
  }

  function snowlumaSavedDir() {
    try { return localStorage.getItem(SL_DIR_KEY) || ""; } catch (e) { return ""; }
  }

  function setSnowlumaSavedDir(dir) {
    try {
      if (dir) localStorage.setItem(SL_DIR_KEY, dir);
      else localStorage.removeItem(SL_DIR_KEY);
    } catch (e) {}
  }

  function refreshSnowluma(force, dir) {
    if (S.snowluma && !force) return Promise.resolve(S.snowluma);
    const path = dir === undefined ? snowlumaSavedDir() : String(dir || "").trim();
    const q = path ? "?dir=" + encodeURIComponent(path) : "";
    return api("/api/snowluma/scan" + q).then(function (r) {
      if (r && r.ok !== false) { S.snowluma = r; return r; }
      if (path) {
        // 保存的目录失效时回到自动探测，避免页面永远空白
        setSnowlumaSavedDir("");
        return api("/api/snowluma/scan").then(function (r2) {
          if (r2 && r2.ok !== false) { S.snowluma = r2; return r2; }
          return null;
        });
      }
      return null;
    }).catch(function () { return null; });
  }

  function scanSnowlumaDir(dir) {
    dir = String(dir || "").trim();
    const q = dir ? "?dir=" + encodeURIComponent(dir) : "";
    return api("/api/snowluma/scan" + q).then(function (r) {
      if (!r || r.ok === false) {
        throw new Error((r && r.error) || "扫描失败");
      }
      setSnowlumaSavedDir(dir);
      S.snowluma = r;
      return r;
    });
  }

  function refreshLogs() {
    const preset = encodeURIComponent(S.logPreset || "key");
    const source = encodeURIComponent(S.logSource || "backend");
    const key = (S.logPreset || "key") + "|" + (S.logSource || "backend");
    let after = "";
    if (S.logs && S.logs.length && S.logsSource === key) {
      const last = S.logs[S.logs.length - 1] || "";
      const m = /^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}[,.]\d{3})/.exec(last);
      if (m) after = m[1].replace(".", ",");
    }
    const afterCount = after ? S.logs.filter(line => line.slice(0, 23).replace(".", ",") === after).length : 0;
    const url = "/api/logs?lines=" + (after ? "300" : "800") +
      "&preset=" + preset + "&source=" + source +
      (after ? "&after=" + encodeURIComponent(after) + "&after_count=" + afterCount : "");
    return api(url).then(function (r) {
      if (key !== (S.logPreset || "key") + "|" + (S.logSource || "backend")) return;
      if (r && r.ok !== false) {
        const incoming = r.lines || [];
        if (after && S.logsSource === key) {
          S.logs = (S.logs.concat(incoming)).slice(-800);
        } else {
          S.logs = incoming;
          S.logsSource = key;
        }
        renderAll();
      }
    }).catch(function () {});
  }

  function refreshDailyStats(force) {
    if (S.dailyStats && !force) return Promise.resolve();
    const uin = encodeURIComponent(S.uin || "");
    return api("/api/stats/daily?days=90&uin=" + uin).then(function (r) {
      if (r && r.ok !== false) {
        S.dailyStats = r;
        renderDailyStats();
      }
    }).catch(function () {});
  }

  function renderDailyStats() {
    const data = S.dailyStats || { days: [] };
    const rows = data.days || [];
    $$('[data-list="daily_stats"]').forEach(function (host) {
      host.hidden = !S.dailyVisible;
      host.replaceChildren();
      if (!S.dailyVisible) return;
      const table = document.createElement("table");
      table.className = "fd-daily-table";
      const head = document.createElement("tr");
      ["日期", "今日抛竿", "今日收益", "总抛竿", "金币余额", "记录数", "状态"].forEach(function (t) {
        const th = document.createElement("th");
        th.textContent = t;
        head.appendChild(th);
      });
      table.appendChild(head);
      if (!rows.length) {
        const tr = document.createElement("tr");
        const td = document.createElement("td");
        td.colSpan = 7;
        td.textContent = "还没有记录页数据，先点一次「查记录」。";
        tr.appendChild(td);
        table.appendChild(tr);
      }
      rows.forEach(function (row) {
        const tr = document.createElement("tr");
        const income = Number(row.income || 0);
        const status = row.archived ? "已归档" : (row.partial ? "部分统计" : "统计中");
        [row.date || "—", row.casts ?? 0, formatSigned(income),
         row.record_casts ?? "—", row.coins ?? "—", row.records ?? 0, status].forEach(function (v, idx) {
          const td = document.createElement("td");
          td.textContent = String(v);
          if (idx === 2) td.style.color = income < 0 ? "var(--bad, #c42b1c)" : "var(--good, #1a7f37)";
          tr.appendChild(td);
        });
        table.appendChild(tr);
      });
      host.appendChild(table);
    });
  }

  function toggleDailyStats() {
    S.dailyVisible = !S.dailyVisible;
    if (S.dailyVisible) refreshDailyStats(true);
    else renderDailyStats();
  }

  function bindDailyStatsButtons() {
    $$('[data-act="daily_stats"]').forEach(function (btn) {
      if (btn.dataset.statsBound) return;
      btn.dataset.statsBound = "1";
      btn.addEventListener("click", function (e) {
        e.preventDefault();
        toggleDailyStats();
      });
    });
  }

  // ---------------------------------------------------------------- 动作

  function postAction(action, extra) {
    const body = Object.assign({ action: action, uin: S.uin }, extra || {});
    return api("/api/action", { body: body }).then(function (res) {
      if (!res || res.ok === false) toast((res && res.error) || "操作失败");
      else toast(res.message || "已发送：" + action);
      if (action === "set_mode" || action === "enable" || action.indexOf("dry_") === 0 || action === "disable") {
        refreshConfig(true);
      }
      return refreshStatus(true);
    }).catch(function () { toast("网络错误"); refreshStatus(true); });
  }

  function snowlumaAccount(uin) {
    const list = (S.snowluma && S.snowluma.accounts) || [];
    return list.filter(function (a) { return String(a.uin) === String(uin); })[0] || null;
  }

  function snowlumaDirs() {
    return (S.snowluma && S.snowluma.dirs) || [];
  }

  function addAccountFromSnowluma(uin, dir) {
    return api("/api/accounts", { body: { op: "add", uin: uin, configure: true } })
      .then(function (res) {
        if (!res || res.ok === false) { toast((res && res.error) || "添加失败"); return; }
        const e = res.entry || {};
        S.uin = uin;
        localStorage.setItem(UIN_KEY, uin);
        toast("已添加 " + uin + "：端口 " + (e.port || "?") + "，token " +
              (e.token || "?") + "；重启 SnowLuma 生效");
        refreshAccountEntries(true);
        refreshConfig(true);
        refreshStatus();
      })
      .catch(function (e) { toast(String(e.message || e), 3200); });
  }

  function configureSnowluma(uin, dir) {
    return api("/api/snowluma/configure", { body: { uin: uin, dir: dir || undefined } })
      .then(function (res) {
        if (!res || res.ok === false) { toast((res && res.error) || "写入配置失败"); return; }
        toast("已写入 " + (res.file || "SnowLuma 反连配置") + "；重启 SnowLuma 生效");
        refreshSnowluma(true);
      })
      .catch(function (e) { toast(String(e.message || e), 3200); });
  }

  function restartSnowluma(dir) {
    if (!confirm("确定重启 SnowLuma？（会短暂断开所有账号）")) return;
    api("/api/snowluma/restart", { body: { dir: dir || undefined } })
      .then(function (res) {
        if (!res || res.ok === false) { toast((res && res.error) || "重启失败"); return; }
        toast("SnowLuma 重启中");
      })
      .catch(function (e) { toast(String(e.message || e), 3200); });
  }

  function snowlumaRow(a, body) {
    const row = document.createElement("div");
    row.className = "li";
    row.style.display = "flex";
    row.style.alignItems = "center";
    row.style.gap = "8px";
    row.style.flexWrap = "wrap";
    const info = document.createElement("span");
    info.className = "v";
    info.style.flex = "1";
    info.textContent = a.uin + " · " + (a.configured ? "已接入" : "未接入") +
      (a.snowluma_dir ? " · " + a.snowluma_dir : "");
    row.appendChild(info);
    if (!a.configured) {
      const add = document.createElement("button");
      add.type = "button";
      add.className = "fd-btn";
      add.textContent = "添加账号";
      add.addEventListener("click", function () { addAccountFromSnowluma(a.uin, a.snowluma_dir); });
      row.appendChild(add);
    }
    if (a.configured) {
      const cfg = document.createElement("button");
      cfg.type = "button";
      cfg.className = "fd-btn";
      cfg.textContent = "写入配置";
      cfg.addEventListener("click", function () { configureSnowluma(a.uin, a.snowluma_dir); });
      row.appendChild(cfg);
    }
    body.appendChild(row);
  }

  function openSnowluma(uin) {
    Promise.all([refreshSnowluma(true), refreshAccountEntries(true)]).then(function () {
      const body = document.createElement("div");
      body.className = "fd-accounts-form";
      body.style.display = "grid";
      body.style.gap = "8px";
      const dirs = snowlumaDirs();
      const manual = document.createElement("div");
      manual.style.display = "flex";
      manual.style.gap = "8px";
      manual.style.flexWrap = "wrap";
      const dirInput = document.createElement("input");
      dirInput.type = "text";
      dirInput.style.flex = "1";
      dirInput.style.minWidth = "220px";
      dirInput.placeholder = "手动指定 SnowLuma 目录，例如 D:\\SnowLuma-v2.2.1-win-x64-lite";
      dirInput.value = snowlumaSavedDir() || dirs[0] || "";
      const scanDirBtn = document.createElement("button");
      scanDirBtn.type = "button";
      scanDirBtn.className = "fd-btn";
      scanDirBtn.textContent = "扫描此目录";
      scanDirBtn.addEventListener("click", function () {
        scanSnowlumaDir(dirInput.value).then(function (r) {
          toast("已扫描：" + ((r.dirs || []).join("；") || "未找到目录"));
          closeModal();
          openSnowluma(uin);
        }).catch(function (e) { toast(String(e.message || e), 3200); });
      });
      manual.append(dirInput, scanDirBtn);
      body.appendChild(manual);
      const hint = document.createElement("p");
      hint.className = "fd-hint";
      hint.textContent = dirs.length
        ? ("SnowLuma 目录：" + dirs.join("；"))
        : "未找到 SnowLuma 目录";
      body.appendChild(hint);
      if (uin) {
        const entry = entryOf(uin);
        const a = snowlumaAccount(uin);
        const info = document.createElement("p");
        info.className = "fd-hint";
        info.textContent = entry
          ? ("反连地址：ws://" + (entry.host || "127.0.0.1") + ":" + entry.port +
             (entry.path || "/ws") + (entry.has_token ? "（token 已配置）" : "（无 token）"))
          : "该账号还没加入本控制台";
        body.appendChild(info);
        const status = document.createElement("p");
        status.className = "fd-hint";
        status.textContent = a
          ? ("SnowLuma：" + (a.configured ? "已接入" : "未接入") +
             (a.snowluma_dir ? " · " + a.snowluma_dir : ""))
          : "未在 SnowLuma 扫描列表中找到（请确认 SnowLuma 已登录/注入）";
        body.appendChild(status);
        if (entry) {
          const cfg = document.createElement("button");
          cfg.type = "button";
          cfg.className = "fd-btn fd-btn-primary";
          cfg.textContent = "写入/合并 SnowLuma 反连配置";
          cfg.addEventListener("click", function () {
            configureSnowluma(uin, (a && a.snowluma_dir) || dirs[0]);
          });
          body.appendChild(cfg);
          const restart = document.createElement("button");
          restart.type = "button";
          restart.className = "fd-btn";
          restart.textContent = "重启 SnowLuma";
          restart.addEventListener("click", function () {
            restartSnowluma((a && a.snowluma_dir) || dirs[0]);
          });
          body.appendChild(restart);
        }
      } else {
        const accounts = (S.snowluma && S.snowluma.accounts) || [];
        if (!accounts.length) {
          const p = document.createElement("p");
          p.className = "fd-hint";
          p.textContent = "没有扫到 SnowLuma 账号；确认 SnowLuma 已登录并注入 onebot_*.json。";
          body.appendChild(p);
        } else {
          accounts.forEach(function (a) { snowlumaRow(a, body); });
        }
        const restart = document.createElement("button");
        restart.type = "button";
        restart.className = "fd-btn";
        restart.textContent = "重启 SnowLuma";
        restart.addEventListener("click", function () { restartSnowluma(dirs[0]); });
        body.appendChild(restart);
      }
      modal({
        title: uin ? ("SnowLuma · " + uin) : "SnowLuma 扫描/配置",
        body: body,
        buttons: [
          {
            text: "重新扫描",
            onClick: function () {
              refreshSnowluma(true).then(function () { closeModal(); openSnowluma(uin); });
            },
          },
          { text: "关闭", onClick: closeModal },
        ],
      });
    });
  }

  function downloadLogs() {
    location.href = "/api/export?token=" + encodeURIComponent(token());
  }

  function switchUI(ui) {
    localStorage.setItem(UI_KEY, ui);
    const u = new URL(location.href);
    u.searchParams.set("ui", ui);
    location.href = "ui-" + ui + ".html" + u.search;
  }

  function selectUin(uin) {
    S.uin = String(uin);
    localStorage.setItem(UIN_KEY, S.uin);
    S.logs = null;
    S.dailyStats = null;
    renderAll();
    if (S.dailyVisible) refreshDailyStats(true);
    refreshStatus(true);
  }

  // ---------------------------------------------------------------- 事件派发

  const ACTIONS = {
    cast: function () { postAction("cast"); },
    reel: function () { postAction("reel"); },
    bag: function (el) { postAction("bag", { uin: (el && el.dataset.uin) || S.uin }); },
    record: function () { postAction("record"); },
    signin: function () { postAction("signin"); },
    offering: function () { postAction("offering"); },
    send_manual: function (el) {
      const textEl = $('[data-send="text"]');
      const groupEl = $('[data-send="group"]');
      const customEl = $('[data-send="custom_group"]');
      const withAtEl = $('[data-send="with_at"]');
      const resultEl = $('[data-send="result"]');
      const uins = $$('[data-send="uins"] input[type="checkbox"]').filter(function (cb) {
        return cb.checked;
      }).map(function (cb) { return cb.value; });
      if (!uins.length) {
        toast("请至少勾选一个账号");
        return;
      }
      const text = textEl ? String(textEl.value || "").trim() : "";
      if (!text) {
        toast("请输入要发送的内容");
        if (textEl) textEl.focus();
        return;
      }
      let group = groupEl ? groupEl.value : "a";
      if (group === "custom") {
        group = customEl ? String(customEl.value || "").trim() : "";
        if (!/^\d{5,15}$/.test(group)) {
          toast("自定义群号要填 5–15 位数字");
          if (customEl) customEl.focus();
          return;
        }
      }
      if (resultEl) resultEl.textContent = "发送中… " + uins.length + " 个账号";
      if (el) el.disabled = true;
      api("/api/action", {
        body: {
          action: "send_message",
          uins: uins,
          text: text,
          group: group,
          with_at: !!(withAtEl && withAtEl.checked),
        },
      }).then(function (res) {
        const results = (res && res.results) || [];
        if (resultEl) {
          resultEl.textContent = results.length
            ? results.map(function (row) {
                const acc = accOf(row.uin);
                const name = acc ? accountLabel(acc) : row.uin;
                return name + "：" + (row.ok
                  ? "已发送" + (row.group ? " → " + row.group : "")
                  : (row.error || "失败"));
              }).join(" / ")
            : ((res && res.error) || "没有返回结果");
        }
        if (!res || res.ok === false) {
          toast((res && res.error) || "发送失败，看日志", 5000);
          return;
        }
        const sent = Number(res.sent || 0);
        const total = Number(res.total || results.length || uins.length);
        toast(sent === total ? "已发送 " + sent + " 个账号" : "已发送 " + sent + "/" + total + " 个账号");
        if (sent === total && textEl) textEl.value = "";
      }).catch(function (err) {
        const msg = (err && err.message) || "网络错误，消息未发送";
        if (resultEl) resultEl.textContent = msg;
        toast(msg, 5000);
      }).then(function () {
        if (el) el.disabled = false;
      });
    },
    send_all: function () {
      $$('[data-send="uins"] input[type="checkbox"]').forEach(function (cb) {
        cb.checked = true;
        sendUins.add(cb.value);
      });
      updateSendCount();
    },
    send_none: function () {
      $$('[data-send="uins"] input[type="checkbox"]').forEach(function (cb) {
        cb.checked = false;
      });
      sendUins.clear();
      updateSendCount();
    },
    add_offering_manual: function () {
      const answerEl = document.querySelector('[data-off="answer"]');
      const staminaEl = document.querySelector('[data-off="stamina"]');
      const spiritEl = document.querySelector('[data-off="spirit"]');
      const variantEl = document.querySelector('[data-off="variant"]');
      const answer = answerEl ? String(answerEl.value || "").trim() : "";
      if (!answer) {
        toast("请先填写献祭词");
        if (answerEl) answerEl.focus();
        return;
      }
      const stamina = staminaEl ? parseInt(staminaEl.value || "0", 10) : 0;
      const spirit = spiritEl ? parseInt(spiritEl.value || "0", 10) : 0;
      api("/api/offerings/manual", {
        body: {
          answer: answer,
          stamina: Number.isFinite(stamina) ? stamina : 0,
          spirit: Number.isFinite(spirit) ? spirit : 0,
          variant: variantEl ? variantEl.value : "fire",
        },
      }).then(function (res) {
        if (!res || res.ok === false) {
          toast((res && res.error) || "添加失败");
          return;
        }
        toast("已添加今日献祭词");
        if (answerEl) answerEl.value = "";
        if (staminaEl) staminaEl.value = "0";
        if (spiritEl) spiritEl.value = "0";
        refreshOfferings(true);
        refreshStatus();
      }).catch(function () { toast("网络错误，未添加"); });
    },
    enable: function () { postAction("enable"); },
    disable: function () { postAction("disable"); },
    dry_on: function () { postAction("dry_on"); },
    dry_off: function () { postAction("dry_off"); },
    set_mode: function (el) { postAction("set_mode", { mode: el.dataset.mode, uin: el.dataset.uin || S.uin }); },
    refresh: function () { refreshStatus(true); refreshConfig(true); refreshAccountEntries(true); refreshOfferings(true); refreshLogs(); toast("已刷新"); },
    edit_account: function (el) { editAccount(el.dataset.uin || S.uin); },
    global_config: openGlobalConfig,
    item_list: function (el) { openItemList(el.dataset.uin || S.uin); },
    add_account: addAccountModal,
    login_account: function (el) { openLogin(el.dataset.uin || S.uin); },
    restart_account: function (el) {
      const uin = el.dataset.uin || S.uin;
      api("/api/accounts/" + encodeURIComponent(uin) + "/restart", { body: {} })
        .then(function (r) { toast(!r || r.ok === false ? (r?.error || "重启失败") : "已重启"); });
    },
    switch_protocol: function (el) {
      const uin = el.dataset.uin || S.uin;
      const entry = entryOf(uin) || {};
      const target = entry.protocol === "anchor" ? "snowluma" : "anchor";
      const label = target === "snowluma" ? "SnowLuma" : "fishauto协议端";
      if (!confirm("把账号 " + uin + " 切到 " + label +
                   "？会先停止当前协议端实例并断开旧连接，账号配置保留。")) return;
      api("/api/accounts", { body: { op: "switch", uin: uin, target: target } })
        .then(function (r) {
          if (!r || r.ok === false) {
            toast((r && r.error) || "切换失败");
            return;
          }
          const result = r.result || {};
          const warnings = Array.isArray(result.warnings) ? result.warnings : [];
          toast("已切到 " + label + (warnings.length ? "（" + warnings[0] + "）" : ""));
          refreshStatus();
          refreshAccountEntries(true);
        }).catch(function () { toast("网络错误，切换未执行"); });
    },
    password_account: function (el) { openPassword(el.dataset.uin || S.uin); },
    import_homes: openImportHomes,
    import_ui: importUi,
    import_update: importUpdate,
    cloud_update: function () {
      location.href = "/update" + (token() ? "?token=" + encodeURIComponent(token()) : "");
    },
    reset_ui: function () { setActiveUi("", true); },
    remove_account: function (el) { removeAccount(el.dataset.uin || S.uin); },
    snowluma: function (el) { openSnowluma(el.dataset.uin || ""); },
    download_logs: downloadLogs,
    local_cleanup: function () {
      if (!confirm("清理 fish-meow 本地缓存（旧图片/导出/1小时外日志）？不会动 QQ 聊天数据库。")) return;
      api("/api/maintenance/local-cleanup", { body: { dry_run: false } })
        .then(function (r) {
          if (!r || r.ok === false) { toast((r && r.error) || "清理失败"); return; }
          toast("已清理：图片 " + (r.images || 0) + "，日志 " + (r.logs || 0) + "，导出 " + (r.exports || 0));
          refreshStatus();
        }).catch(function () { toast("网络错误，清理未执行"); });
    },
    qq_media_cleanup: function () {
      api("/api/maintenance/qq-media", { body: { dry_run: true } })
        .then(function (preview) {
          if (!preview || preview.ok === false) {
            toast((preview && preview.error) || "扫描失败");
            return;
          }
          var files = Number(preview.files) || 0;
          var mb = (Number(preview.freed_bytes) || 0) / 1048576;
          if (!files) {
            toast("没有超过保留天数的 QQ 缓存");
            return;
          }
          if (!confirm("可清理 QQ 缓存 " + files +
                       " 个文件，约 " + mb.toFixed(1) +
                       " MB。\n会直接清空每个账号的 nt_qq/nt_data（图片/表情/视频/语音/日志等缓存），" +
                       "不会动 nt_db/聊天数据库、登录态和配置，继续？")) return;
          api("/api/maintenance/qq-media", { body: { dry_run: false } })
            .then(function (r) {
              if (!r || r.ok === false) { toast((r && r.error) || "清理失败"); return; }
              toast("已清理 QQ 缓存：文件 " + (r.files || 0) + "，释放 " +
                    ((Number(r.freed_bytes) || 0) / 1048576).toFixed(1) + " MB");
              refreshStatus();
            }).catch(function () { toast("网络错误，清理未执行"); });
        }).catch(function () { toast("网络错误，扫描未执行"); });
    },
    deep_cleanup: function () {
      if (!confirm("深度清理会停止 QQ/SnowLuma 并清空 QQ 本地聊天数据库（不影响登录/设置），确定继续？")) return;
      api("/api/maintenance/deep", { body: { dry_run: false } })
        .then(function (r) {
          if (!r || r.ok === false) { toast((r && r.error) || "深度清理失败"); return; }
          toast("深度清理已执行，QQ 可能需要手动重新登录");
          refreshStatus();
        }).catch(function () { toast("网络错误，清理未执行"); });
    },
    reel_add_one: function () { reelAdd(false); },
    reel_add_many: function () { reelAdd(true); },
    reel_import: function () {
      const el = document.getElementById("reel-import-file");
      if (el) el.click();
    },
    reel_clear: function () {
      if (!confirm("确定清空收竿词库吗？")) return;
      setReelLibrary([]);
      saveReelLibrary([]);
    },
    save_global: function () {
      const body = collectGlobal("config");
      api("/api/config", { body: body }).then(function (res) {
        if (!res || res.ok === false) {
          toast((res && res.error) || "保存失败");
          return;
        }
        const changed = Array.isArray(res.changed) ? res.changed : [];
        toast(changed.length ? "已保存 " + changed.length + " 项" : "没有检测到改动");
        if (Object.prototype.hasOwnProperty.call(body, "webui_token")) {
          const newToken = String(body.webui_token || "");
          S.token = newToken;
          try { localStorage.setItem(TOKEN_KEY, newToken); } catch (e) {}
          try {
            const u = new URL(location.href);
            if (newToken) u.searchParams.set("token", newToken);
            else u.searchParams.delete("token");
            history.replaceState(null, "", u.toString());
          } catch (e) {}
        }
        S.configDirty = false;
        S.globalDirty = S.templateDirty;
        refreshConfig(true);
      }).catch(function () { toast("网络错误，配置未保存"); });
    },
    save_account_template: function () {
      const body = collectGlobal("template");
      api("/api/config", { body: body }).then(function (res) {
        if (!res || res.ok === false) {
          toast((res && res.error) || "保存模板失败");
          return;
        }
        const changed = Array.isArray(res.changed) ? res.changed : [];
        toast(changed.length ? "账号模板已保存 " + changed.length + " 项" : "模板没有改动");
        S.templateDirty = false;
        S.globalDirty = S.configDirty;
        refreshConfig(true);
      }).catch(function () { toast("网络错误，模板未保存"); });
    },
    switch_ui: function (el) { switchUI(el.dataset.ui); },
    ui_menu: function () {
      const body = document.createElement("div");
      body.className = "fd-accounts-form";
      body.style.display = "grid";
      body.style.gap = "8px";
      body.innerHTML = '<p class="fd-hint">内置只有 Fluent 12；自定义 UI 在设置的「维护与界面」中导入。</p>';
      const add = function (label, onClick) {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "fd-btn fd-btn-primary";
        b.textContent = label;
        b.style.textAlign = "left";
        b.addEventListener("click", onClick);
        body.appendChild(b);
      };
      add("Fluent 12（内置）", function () { closeModal(); setActiveUi("", true); });
      api("/api/ui/list").then(function (r) {
        ((r && r.items) || []).forEach(function (it) {
          add(it.id + (it.active ? "（当前）" : "（自定义）"), function () {
            closeModal();
            setActiveUi(it.id, true);
          });
        });
      });
      modal({ title: "切换界面风格", body: body, buttons: [{ text: "关闭", onClick: closeModal }] });
    },
    select_uin: function (el) { selectUin(el.dataset.uin); },
  };

  document.addEventListener("click", function (e) {
    const el = e.target.closest("[data-act]");
    if (!el) return;
    const fn = ACTIONS[el.dataset.act];
    if (!fn) return;
    e.preventDefault();
    fn(el);
  });

  document.addEventListener("change", function (e) {
    const el = e.target.closest("#reel-import-file");
    if (!el || !el.files || !el.files[0]) return;
    reelImportFile(el.files[0]);
    el.value = "";
  });

  function switchSettingsTab(name) {
    $$("[data-settings-tab]").forEach(function (btn) {
      const selected = btn.dataset.settingsTab === name;
      btn.classList.toggle("on", selected);
      btn.setAttribute("aria-pressed", String(selected));
    });
    $$("[data-settings-panel]").forEach(function (panel) {
      panel.hidden = panel.dataset.settingsPanel !== name;
    });
    if (name === "maintenance") refreshUiList();
  }

  // 视图切换（主题页用 [data-view-link] 触发）
  function switchView(view) {
    $$("[data-view]").forEach(function (v) { v.hidden = v.dataset.view !== view; });
    $$("[data-view-link]").forEach(function (l) {
      const on = l.dataset.viewLink === view;
      l.classList.toggle("on", on);
      l.classList.toggle("active", on);
    });
    if (view === "logs") { refreshLogs(); }
    if (view === "offering") { refreshOfferings(true); }
    if (view === "accounts") { refreshConfig(); refreshAccountEntries(); }
    if (view === "settings") {
      refreshConfig();
      const active = $("[data-settings-tab].on");
      switchSettingsTab(active ? active.dataset.settingsTab : "defaults");
    }
    history.replaceState(null, "", "#" + view);
  }
  document.addEventListener("click", function (e) {
    const el = e.target.closest("[data-view-link]");
    if (!el) return;
    e.preventDefault();
    switchView(el.dataset.viewLink);
  });
  document.addEventListener("click", function (e) {
    const el = e.target.closest("[data-settings-tab]");
    if (!el) return;
    e.preventDefault();
    switchSettingsTab(el.dataset.settingsTab);
  });

  document.addEventListener("input", function (e) {
    const el = e.target.closest("[data-log-filter]");
    if (!el) return;
    S.logFilter = el.value || "";
    renderAll();
  });

  document.addEventListener("change", function (e) {
    const el = e.target.closest("[data-log-preset]");
    if (!el) return;
    S.logPreset = el.value || "key";
    localStorage.setItem(LOG_PRESET_KEY, S.logPreset);
    S.logs = null;
    S.logsSource = "";
    refreshLogs();
  });

  document.addEventListener("change", function (e) {
    const el = e.target.closest("[data-log-source]");
    if (!el) return;
    S.logSource = el.value || "backend";
    S.logs = null;
    S.logsSource = "";
    refreshLogs();
  });

  // 全局配置 / 账号模板分别标记 dirty，任何后台 render/refresh 都不能重建表单
  function markGlobalDirty(target) {
    const el = target && target.closest && target.closest(
      '[data-list="global_config"], [data-list="account_template"]'
    );
    if (!el) return;
    if (el.closest('[data-list="global_config"]')) S.configDirty = true;
    if (el.closest('[data-list="account_template"]')) S.templateDirty = true;
    S.globalDirty = S.configDirty || S.templateDirty;
  }
  document.addEventListener("input", function (e) { markGlobalDirty(e.target); });
  document.addEventListener("change", function (e) { markGlobalDirty(e.target); });

  // ---------------------------------------------------------------- 启动

  function boot() {
    const m = /ui-(\d\d)/.exec(location.pathname);
    S.ui = m ? m[1] : (localStorage.getItem(UI_KEY) || "12");
    localStorage.setItem(UI_KEY, S.ui);
    S.uin = localStorage.getItem(UIN_KEY) || "";
    if (["all", "key", "local", "remote", "unknown", "identity", "offer", "send", "error"].indexOf(S.logPreset) < 0) S.logPreset = "key";
    $$("[data-log-preset]").forEach(function (el) { el.value = S.logPreset; });
    $$("[data-log-source]").forEach(function (el) { el.value = S.logSource; });
    token();
    ensureHost();
    bindText(document, "uiName", UI_NAMES[S.ui] || S.ui);
    const sendGroup = $('[data-send="group"]');
    if (sendGroup) sendGroup.addEventListener("change", syncSendCustomRow);
    syncSendCustomRow();
    refreshConfig(true);
    refreshAccountEntries(true);
    refreshStatus();
    refreshOfferings();
    const view = (location.hash || "#overview").slice(1);
    switchView(["accounts", "logs", "offering", "overview", "settings"].indexOf(view) >= 0 ? view : "overview");
    let polling = false;
    function pollVisibleStatus() {
      if (document.hidden || polling) return;
      polling = true;
      refreshStatus().finally(function () { polling = false; });
    }
    document.addEventListener("visibilitychange", pollVisibleStatus);
    setInterval(pollVisibleStatus, 2500);
    setInterval(function () { if (!document.hidden) refreshAccountEntries(); }, 15000);
    setInterval(function () {
      const v = $("[data-view]:not([hidden])");
      if (!document.hidden && v && v.dataset.view === "logs") refreshLogs();
    }, 10000);
    // 首次进入账号/日志视图时补拉
    document.addEventListener("click", function (e) {
      const el = e.target.closest("[data-view-link]");
      if (el && el.dataset.viewLink === "logs" && !S.logs) refreshLogs();
    });
  }

  window.FD = { S: S, api: api, toast: toast, modal: modal, switchView: switchView, refreshStatus: refreshStatus };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
