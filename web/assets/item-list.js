/* 道具列表：全局默认 + 当前账号覆盖。5 套 UI 共用。 */
(function () {
  "use strict";

  var STYLE_ID = "il-style";
  function injectStyle() {
    if (document.getElementById(STYLE_ID)) return;
    var style = document.createElement("style");
    style.id = STYLE_ID;
    style.textContent = [
      ".il-mask{position:fixed;inset:0;z-index:9999;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;padding:14px}",
      ".il-dialog{width:min(1120px,100%);max-height:90vh;display:flex;flex-direction:column;background:var(--fd-card,var(--ef-panel,#f7f7f4));color:var(--fd-ink,var(--ef-ink,#1b1c20));--il-rule:var(--fd-line,var(--ef-rule,rgba(127,127,127,.3)));--il-accent:var(--fd-accent,var(--ef-signal,#1b1c20));--il-accent-ink:var(--fd-accent-ink,var(--ef-on-signal,#fff));border:1px solid var(--il-rule);border-radius:10px;box-shadow:0 24px 80px rgba(0,0,0,.35);overflow:hidden}",
      ".il-head{display:flex;align-items:center;gap:10px;padding:14px 16px;border-bottom:1px solid var(--il-rule)}",
      ".il-title{font-weight:700;font-size:16px;flex:1}",
      ".il-x{border:0;background:transparent;font-size:18px;cursor:pointer;color:inherit;padding:4px 8px}",
      ".il-scopebar,.il-toolbar{display:flex;gap:8px;flex-wrap:wrap;align-items:center;padding:10px 16px;border-bottom:1px solid var(--il-rule)}",
      ".il-tab,.il-btn{border:1px solid var(--il-rule);background:transparent;color:inherit;border-radius:6px;padding:6px 10px;cursor:pointer;font:inherit;font-size:13px}",
      ".il-tab.on{background:var(--il-accent);color:var(--il-accent-ink);border-color:transparent}",
      ".il-btn-primary{background:var(--il-accent);color:var(--il-accent-ink);border-color:transparent}",
      ".il-btn:disabled{opacity:.45;cursor:not-allowed}",
      ".il-master{display:flex;gap:16px;flex-wrap:wrap;align-items:center;font-size:13px}",
      ".il-master label{display:flex;gap:6px;align-items:center}",
      ".il-search{flex:1;min-width:150px;border:1px solid var(--il-rule);border-radius:6px;background:transparent;color:inherit;padding:7px 9px;font:inherit;font-size:13px}",
      ".il-rows{flex:1;min-height:0;overflow:auto}",
      ".il-scroll{overflow:visible;min-height:120px}",
      ".il-table{width:100%;border-collapse:collapse;font-size:13px}",
      ".il-table th{position:sticky;top:0;z-index:1;text-align:left;background:var(--fd-card,var(--ef-panel,#f7f7f4));border-bottom:1px solid var(--il-rule);padding:8px 9px;white-space:nowrap;font-weight:600}",
      ".il-table td{border-bottom:1px solid var(--il-rule);padding:8px 9px;vertical-align:top}",
      ".il-id{font-variant-numeric:tabular-nums;opacity:.62;white-space:nowrap}",
      ".il-name{font-weight:600;white-space:nowrap}",
      ".il-type,.il-source{white-space:nowrap;font-size:12px;opacity:.62}",
      ".il-effect{min-width:260px}",
      ".il-effect small{display:block;margin-top:3px;opacity:.6;font-size:12px}",
      ".il-check{width:42px;text-align:center}",
      ".il-check input{width:16px;height:16px;cursor:pointer;accent-color:var(--il-accent)}",
      ".il-inherit{border:0;background:transparent;color:inherit;text-decoration:underline;cursor:pointer;font-size:11px;padding:0;margin-top:3px;opacity:.7}",
      ".il-foot{display:flex;justify-content:flex-end;gap:8px;padding:12px 16px;border-top:1px solid var(--il-rule)}",
      ".il-empty{text-align:center;opacity:.55;padding:28px}",
      "@media(max-width:720px){.il-type,.il-source{display:none}.il-effect{min-width:160px}.il-dialog{max-height:94vh}.il-scopebar,.il-toolbar{padding:8px 10px}.il-table th,.il-table td{padding:7px 5px}}"
    ].join("");
    document.head.appendChild(style);
  }

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c];
    });
  }

  function apiUrl(token, uin, scope, sort) {
    return "/api/items?uin=" + encodeURIComponent(uin || "") +
      "&scope=" + encodeURIComponent(scope) +
      "&sort=" + encodeURIComponent(sort) +
      (token ? "&token=" + encodeURIComponent(token) : "");
  }

  function open(opts) {
    injectStyle();
    // 同一页面只允许一个道具列表弹层，避免连点/双入口叠出两层
    if (document.querySelector(".il-mask")) return;
    opts = opts || {};
    var token = opts.token || "";
    var uin = String(opts.uin || "");
    var scope = opts.scope === "default" ? "default" : "account";
    var sort = "id";
    var category = "all";
    var query = "";
    var rows = [];
    var masterUse = true;
    var masterDiscard = true;
    var changed = {};
    var mask = document.createElement("div");
    mask.className = "il-mask";
    document.body.appendChild(mask);

    function close() {
      if (mask.parentNode) mask.parentNode.removeChild(mask);
      if (typeof opts.onClose === "function") opts.onClose();
    }

    function toast(msg) {
      if (typeof opts.toast === "function") opts.toast(msg);
    }

    function rowDefaultMode(row) {
      if (row.category === "bait") return "bait";
      if (row.hard_locked || row.manual_only || row.category === "charm") return "off";
      return "use";
    }

    function setMode(row, mode) {
      if (row.mode === mode) return;
      row.mode = mode;
      changed[String(row.id)] = {mode: mode};
    }

    function filtered() {
      var q = query.trim().toLowerCase();
      return rows.filter(function (r) {
        if (category !== "all" && r.category !== category) return false;
        if (!q) return true;
        return (String(r.id) + " " + r.name + " " + r.effect + " " + r.effect_group).toLowerCase().indexOf(q) >= 0;
      });
    }

    function render() {
      var list = filtered();
      var html = '<div class="il-table-wrap il-scroll"><table class="il-table"><thead><tr>' +
        '<th>ID</th><th>名字</th><th class="il-type">类型</th><th class="il-check">禁用</th><th class="il-check">丢弃</th><th>使用效果</th>' +
        "</tr></thead><tbody>";
      if (!list.length) {
        html += '<tr><td colspan="6" class="il-empty">没有匹配道具</td></tr>';
      }
      list.forEach(function (r) {
        var isCharm = r.category === "charm";
        var hard = !!r.hard_locked;
        var discardChecked = r.mode === "discard";
        var offChecked = (isCharm && !discardChecked) || r.mode === "blocked" ||
          (r.mode === "off" && !hard);
        var disableDisabled = false;
        var discardDisabled = (r.bait_slot > 0 && !r.bait_empty);
        var source = isCharm ? ((discardChecked ? "自动确认分解为鲛珠" : "默认禁用，不自动使用") + (r.source === "account" ? " · 账号覆盖" : " · 全局")) :
          hard ? (r.mode === "blocked" ? "已禁用，手动也禁止" :
            r.mode === "discard" ? "仅丢弃，不自动使用" : "仅手动，自动永不使用") :
          r.source === "account" ? "账号覆盖" :
          r.source === "global" ? "全局" : r.source === "hard" ? "硬锁" : "默认";
        source += (scope === "account" && Number.isInteger(r.held) ? ' · 持有 '+r.held+'/' : ' · 持有上限 ') +
          (Number.isInteger(r.total) ? r.total : '未知');
        var inherit = scope === "account" && r.source === "account"
          ? '<small><button class="il-inherit" data-role="inherit" data-id="' + r.id + '">恢复继承</button></small>' : "";
        html += '<tr data-id="' + r.id + '">' +
          '<td class="il-id">' + r.id + "</td>" +
          '<td class="il-name">' + esc(r.name) + '</td>' +
          '<td class="il-type">' + esc(r.category_label) + "</td>" +
          '<td class="il-check"><input type="checkbox" data-role="disable" data-id="' + r.id + '"' +
            (offChecked ? " checked" : "") + (disableDisabled ? " disabled" : "") + "></td>" +
          '<td class="il-check"><input type="checkbox" data-role="discard" data-id="' + r.id + '"' +
            (discardChecked ? " checked" : "") + (discardDisabled ? " disabled" : "") + "></td>" +
          '<td class="il-effect">' + esc(r.effect) +
            '<small>' + esc(source) + (r.mode === "bait" ? " · 自动装饵" : "") +
            (r.bait_slot > 0 && !r.bait_empty ? " · 已装备" : "") + "</small>" +
            (scope !== "default" && r.discard_pause > Date.now()/1000 ?
              "<small>暂停丢弃至 " + esc(new Date(r.discard_pause*1000).toLocaleString()) + "</small>" : "") +
            (scope !== "default" && r.recent && r.recent.length ?
              "<details><summary>最近操作</summary>" + r.recent.map(function(e) {
                return "<small>" + esc(new Date(e.ts*1000).toLocaleString()) + " " + esc(e.result) + "</small>";
              }).join("") + "</details>" : "") + inherit + "</td>" +
          "</tr>";
      });
      html += "</tbody></table></div>";
      var body = mask.querySelector(".il-rows");
      if (body) body.innerHTML = html;
    }

    function renderShell() {
      var scopeTabs = '<button class="il-tab' + (scope === "default" ? " on" : "") + '" data-scope="default">全局默认</button>' +
        '<button class="il-tab' + (scope === "account" ? " on" : "") + '" data-scope="account">当前账号</button>';
      var master = scope === "account"
        ? '<span class="il-master"><label><input type="checkbox" data-master="use"' + (masterUse ? " checked" : "") + ">允许自动使用</label>" +
          '<label><input type="checkbox" data-master="discard"' + (masterDiscard ? " checked" : "") + ">允许自动丢弃</label></span>" +
          '<button class="il-btn" data-sync="1" title="清空本账号的道具覆盖，全部跟随全局默认">同步全局</button>'
        : '<span class="il-source">全局默认策略</span>';
      mask.innerHTML = '<div class="il-dialog" role="dialog" aria-modal="true">' +
        '<div class="il-head"><span class="il-title">道具列表 · ' + (scope === "default" ? "全局默认" : esc(uin)) + "</span>" +
        '<button class="il-x" data-close="1" aria-label="关闭">✕</button></div>' +
        '<div class="il-scopebar">' + scopeTabs + master + "</div>" +
        '<div class="il-toolbar">' +
        '<button class="il-tab' + (category === "all" ? " on" : "") + '" data-cat="all">全部</button>' +
        '<button class="il-tab' + (category === "consumable" ? " on" : "") + '" data-cat="consumable">消耗品</button>' +
        '<button class="il-tab' + (category === "bait" ? " on" : "") + '" data-cat="bait">鱼饵</button>' +
        '<button class="il-tab' + (category === "charm" ? " on" : "") + '" data-cat="charm">护符</button>' +
        '<input class="il-search" data-search="1" placeholder="搜索 ID / 名字 / 效果" value="' + esc(query) + '">' +
        '<button class="il-btn" data-sort="1">排序：' + (sort === "id" ? "按 ID" : "按效果") + "</button>" +
        "</div><div class=\"il-rows\"></div>" +
        '<div class="il-foot"><button class="il-btn" data-close="1">取消</button>' +
        '<button class="il-btn il-btn-primary" data-save="1">保存</button></div></div>';
      render();
    }

    async function load() {
      try {
        var res = await fetch(apiUrl(token, uin, scope, sort), {cache: "no-store"});
        var data = await res.json();
        if (!data || !data.ok) throw new Error((data && data.error) || "加载失败");
        rows = data.items || [];
        masterUse = data.master_use !== false;
        masterDiscard = data.master_discard !== false;
        changed = {};
        renderShell();
      } catch (e) {
        toast("加载道具列表失败：" + (e && e.message ? e.message : e));
        close();
      }
    }

    async function syncGlobal() {
      if (scope !== "account" || !uin) {
        toast("同步全局只适用于具体账号");
        return;
      }
      if (!confirm(
        `将 ${uin} 的道具列表同步为全局默认？\n\n` +
        "会清空本账号的全部道具覆盖（未保存的改动也会丢弃）；账号的其他配置不受影响。"
      )) return;
      try {
        var res = await fetch("/api/items" + (token ? "?token=" + encodeURIComponent(token) : ""), {
          method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({scope: "account", uin: uin, sync_global: true})
        });
        var data = await res.json();
        if (!data || !data.ok) throw new Error((data && data.error) || "同步失败");
        changed = {};
        toast(data.cleared ? "已同步全局（清除 " + data.cleared + " 项覆盖）" : "当前已是全局默认");
        await load();
        if (typeof opts.onSaved === "function") opts.onSaved();
      } catch (e) {
        toast("同步道具列表失败：" + (e && e.message ? e.message : e));
      }
    }

    async function save() {
      var charms = rows.filter(function (r) {
        return r.category === "charm" && changed[String(r.id)] && r.mode === "discard";
      });
      if (charms.length && !confirm((scope === "default" ? "所有继承全局设置的账号" : "当前账号") +
          "将自动丢弃并回复「是」分解以下护符，无法撤销。确认保存吗？\n" +
          charms.map(function (r) { return r.name; }).join("、"))) return;
      var payload = {
        scope: scope,
        uin: scope === "default" ? "*" : uin,
        items: changed
      };
      if (scope === "account") {
        payload.item_use_enabled = masterUse;
        payload.item_discard_enabled = masterDiscard;
      }
      if (!Object.keys(changed).length && scope === "default") {
        toast("没有变化");
        return;
      }
      try {
        var res = await fetch("/api/items" + (token ? "?token=" + encodeURIComponent(token) : ""), {
          method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify(payload)
        });
        var data = await res.json();
        if (!data || !data.ok) throw new Error((data && data.error) || "保存失败");
        toast("道具列表已保存");
        close();
        if (typeof opts.onSaved === "function") opts.onSaved();
      } catch (e) {
        toast("保存道具列表失败：" + (e && e.message ? e.message : e));
      }
    }

    mask.addEventListener("click", function (e) {
      var t = e.target;
      if (t === mask || t.getAttribute("data-close")) { close(); return; }
      if (t.getAttribute("data-scope")) {
        var next = t.getAttribute("data-scope");
        if (next !== scope) { scope = next; changed = {}; load(); }
        return;
      }
      if (t.getAttribute("data-cat")) { category = t.getAttribute("data-cat"); renderShell(); return; }
      if (t.getAttribute("data-sort")) { sort = sort === "id" ? "effect" : "id"; load(); return; }
      if (t.getAttribute("data-save")) { save(); return; }
      if (t.getAttribute("data-sync")) { syncGlobal(); return; }
      if (t.getAttribute("data-role") === "inherit") {
        var iid = t.getAttribute("data-id");
        changed[iid] = {mode: "inherit"};
        var row = rows.filter(function (r) { return String(r.id) === String(iid); })[0];
        if (row) { row.mode = row.inherited_mode || "off"; row.source = "global"; }
        render();
        return;
      }
    });

    mask.addEventListener("change", function (e) {
      var t = e.target;
      if (t.getAttribute("data-master")) {
        if (t.getAttribute("data-master") === "use") masterUse = t.checked;
        else masterDiscard = t.checked;
        return;
      }
      var id = t.getAttribute("data-id");
      if (!id) return;
      var row = rows.filter(function (r) { return String(r.id) === String(id); })[0];
      if (!row) return;
      if (t.getAttribute("data-role") === "disable") {
        if (row.category === "charm") {
          setMode(row, "off");
          render();
          return;
        }
        // 普通道具：勾=off（不自动用，手动仍可用）；手动项：勾=blocked（手动也禁）
        if (t.checked) setMode(row, row.hard_locked ? "blocked" : "off");
        else setMode(row, row.hard_locked ? "off" : rowDefaultMode(row));
        var discard = mask.querySelector('input[data-role="discard"][data-id="' + id + '"]');
        if (discard) discard.checked = false;
      } else if (t.getAttribute("data-role") === "discard") {
        if (row.bait_slot > 0 && !row.bait_empty) {
          t.checked = false;
          return;
        }
        if (t.checked) setMode(row, "discard");
        else setMode(row, rowDefaultMode(row));
        var disable = mask.querySelector('input[data-role="disable"][data-id="' + id + '"]');
        if (disable) disable.checked = false;
      }
      render();
    });

    mask.addEventListener("input", function (e) {
      if (e.target.getAttribute("data-search")) {
        query = e.target.value || "";
        render();
      }
    });

    load();
    return {close: close};
  }

  window.ItemListUI = {open: open};
})();
