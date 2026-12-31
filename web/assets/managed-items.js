/* 道具管理：全局默认 + 当前账号覆盖。5 套 UI 共用。 */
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
    // 同一页面只允许一个道具管理弹层，避免连点/双入口叠出两层
    if (document.querySelector(".il-mask")) return;
    opts = opts || {};
    var token = opts.token || "";
    var uin = String(opts.uin || "");
    var scope = opts.scope === "default" ? "default" : "account";
    var sort = "id";
    var category = "all";
    var query = "";
    var rows = [], reserveActions = [];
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

var better = false;
    var modes = {weave_first:"编织·第一竿", weave_drain:"编织·倒转阶段", starhole_invert:"星孔倒转", starhole_rotate:"星孔轮转", invert:"倒转", rotate:"轮转", weave:"编织", starhole:"星孔", custom:"自定义"};
    if (!document.getElementById("better-items-style")) {
      var styleBetter = document.createElement("style");
      styleBetter.id = "better-items-style";
      styleBetter.textContent = [
        ".bi-picker .bi-sub[hidden]{display:none}",
        ".better-items .il-dialog{width:min(1280px,100%);max-height:94dvh}",
        ".better-items .il-table{min-width:940px}",
        ".better-items .il-table td{vertical-align:middle}",
        ".better-items .bi-twin{display:flex;align-items:center;gap:4px;font-size:12px;font-weight:500;margin-top:5px;cursor:pointer}",
        ".better-items .il-table tbody tr:hover{background:rgba(95,140,145,.07)}",
        ".better-items [data-bi]:not([type=checkbox]){box-sizing:border-box;min-height:32px;width:82px;font:inherit;color:inherit;background:transparent;border:1px solid var(--il-rule);border-radius:6px;padding:4px 6px}",
        ".better-items .bi-choose{white-space:normal;overflow-wrap:anywhere;min-width:78px;max-width:170px;line-height:1.45}",
        ".bi-picker{position:fixed;inset:0;margin:auto;width:min(360px,92vw);box-sizing:border-box;max-height:88vh;max-height:88dvh;overflow:auto;background:var(--fd-card,var(--ef-panel,#f7f7f4));color:inherit;border:1px solid var(--il-rule);border-radius:16px;padding:18px;z-index:10000}",
        ".bi-picker::backdrop{background:rgba(10,18,28,.46)}.bi-picker p{font-size:13px;line-height:1.5;opacity:.8;margin:6px 0 12px}",
        ".bi-picker label{display:flex;align-items:center;gap:8px;cursor:pointer;min-height:42px;font-size:15px}.bi-picker input[type=checkbox]{width:18px;height:18px;margin:0;accent-color:var(--il-accent)}",
        ".bi-picker .bi-sub:not([hidden]){display:flex;flex-wrap:wrap;gap:0 16px;padding-left:24px;background:rgba(100,130,145,.08);border-radius:8px}.bi-sub label{font-size:14px}",
        ".bi-actions{display:flex;gap:8px;border-top:1px solid var(--il-rule);padding-top:14px;margin-top:10px}.bi-actions button:first-child{margin-right:auto}",
        ".better-items [data-bi]:focus-visible{outline:2px solid var(--il-accent);outline-offset:2px}",
        ".better-items .bi-help{font-size:12px;line-height:1.6;padding:7px 16px;background:rgba(95,140,145,.09);border-bottom:1px solid var(--il-rule)}",
        ".better-items .bi-stock{font-variant-numeric:tabular-nums}.better-items .bi-low{color:#bd611b;font-weight:600}",
        `@media(max-width:760px) {
          .better-items.il-mask{padding:4px;box-sizing:border-box}
          .better-items .il-dialog{width:100%;min-width:0;max-height:98vh;max-height:98dvh;box-sizing:border-box}
          .better-items .il-toolbar,.better-items .il-scopebar,.better-items .il-head,.better-items .il-foot{padding:6px 9px;gap:5px}
          .better-items .il-master{gap:6px;order:2;flex-basis:100%}
          .better-items .il-tab,.better-items .il-btn{padding:6px 8px;min-height:34px}
          .better-items .il-search{min-width:96px}
          .better-items .bi-help{padding:5px 9px;font-size:11px}
          .better-items .il-rows{min-height:110px;overscroll-behavior:contain}
          .better-items .il-table,.better-items .il-table tbody{display:block;min-width:0;width:100%}
          .better-items .il-table thead,.better-items .il-type,.better-items .bi-na{display:none}
          .better-items .il-table tr{display:grid;grid-template-columns:auto minmax(0,1fr) auto;gap:5px 8px;padding:10px 12px;border-bottom:1px solid var(--il-rule);align-items:center}
          .better-items .il-table td{border:none;padding:0;min-width:0;width:auto;white-space:normal;overflow-wrap:anywhere}
          .better-items .il-table .il-id{grid-area:1/1}
          .better-items .il-table .il-name{grid-area:1/2;font-size:15px}
          .better-items .il-table .bi-stock{grid-area:1/3;text-align:right}
          .better-items .bi-stock:before{content:"库存 "}
          .better-items .il-table .il-check{display:flex;align-items:center;gap:4px;min-height:34px}
          .better-items .il-check input,.better-items .bi-twin input{width:20px;height:20px;margin:2px}
          .better-items .bi-disable{grid-area:2/1}
          .better-items .bi-discard{grid-area:2/2}
          .better-items .bi-overflow{grid-area:2/3;justify-content:flex-end}
          .better-items .bi-only{grid-area:3/1/4/3}
          .better-items .bi-reserve{grid-area:3/3}
          .better-items .bi-only,.better-items .bi-reserve{display:flex;flex-direction:column;gap:4px}
          .better-items [data-label]:before{content:attr(data-label);font-size:12px}
          .better-items [data-bi]:not([type=checkbox]){min-height:38px;font-size:16px;width:100%;min-width:0}
          .better-items .bi-reserve [data-bi]{width:92px}
          .better-items .il-table .il-effect,.better-items .il-empty{grid-column:1/-1;line-height:1.55;font-size:12px}
          .better-items .il-inherit{padding:6px;font-size:13px}
          .better-items .il-foot{padding-bottom:max(6px,env(safe-area-inset-bottom))}
          .better-items .il-foot button{flex:1}
        }
        @media(max-width:760px) and (max-height:520px){
          .better-items .il-dialog{overflow:auto}
          .better-items .bi-help{display:none}
          .better-items .il-rows{flex:none}
          .better-items .il-foot{position:sticky;bottom:0;background:var(--fd-card,var(--ef-panel,#f7f7f4))}
        }`
      ].join("");
      document.head.appendChild(styleBetter);
    }

    function attrs(r, key, label) {
      return ' data-id="'+r.id+'" data-bi="'+key+'" aria-label="'+esc(r.name+" "+label)+'"';
    }
    function number(r, key, label, max) {
      return '<input type="number" min="0" step="1" max="'+max+'" inputmode="numeric" value="'+r.better[key]+'"'+attrs(r,key,label)+'>';
    }
    function twinOption(r) {
      if (better && Number(r.id)===20) return '<label class="bi-twin" title="需授权群 B。体力不足且其他体力道具均不可用时，等双生就绪，临近抛竿才用忘机，追加编织和双生。开启自动渎神时须达到门槛。"><input type="checkbox"'+attrs(r,"wangji","忘机追加")+(r.better.wangji?' checked':'')+'>追加</label>';
      if (!better || Number(r.id)!==48) return "";
      return '<label class="bi-twin" title="需授权群 B。使用归元成功后，下一竿追加双生。遇双生冷却，等到期后补发一次。"><input type="checkbox"'+attrs(r,"twin","追加双生")+(r.better.twin?' checked':'')+'>追加双生</label>';
    }
    var groups = {weave:["weave_first","weave_drain"], starhole:["starhole_invert","starhole_rotate"]};
    var order = ["invert","rotate","weave","starhole","custom"];
    const legacyModes=modes, legacyGroups=groups, legacyOrder=order;
    function loadModes(options) {
      modes=legacyModes; groups=legacyGroups; order=legacyOrder;
      if(!Array.isArray(options))return;
      modes=Object.create(null); groups=Object.create(null); order=[];
      options.forEach(function(row){
        modes[row.id]=row.label;
        order.push(row.id);
        if(row.children)groups[row.id]=row.children.map(function(child){
          modes[child.id]=child.label;
          return child.id;
        });
      });
    }
    function selection(only) {
      return Array.isArray(only) ? only : only ? [only] : [];
    }
    function modeText(only) {
      return selection(only).map(function(k){return Object.hasOwn(modes,k)?modes[k]:"⚠ 已失效 "+k+"（禁用）";}).join("、") || "不限";
    }
    function chooseModes(row, button) {
      var dlg = document.createElement("dialog");
      dlg.className = "bi-picker";
      dlg.setAttribute("aria-label", row.name+" 模式限制");
      dlg.innerHTML = '<strong>'+esc(row.name)+' · 模式限制</strong><p>可多选，满足任一项即可。清空后不限模式。</p>';
      var boxes=Object.create(null), sections=Object.create(null), initial=selection(row.better.only);
      var missing=initial.filter(function(k){return !Object.hasOwn(modes,k);});
      function add(parent,key,label) {
        var el=document.createElement("label"), box=document.createElement("input");
        box.type="checkbox";
        box.value=key;
        box.checked=initial.includes(key);
        el.append(box, label);
        parent.appendChild(el);
        boxes[key]=box;
      }
      function summary(key) {
        var count=groups[key].filter(function(k){return boxes[k].checked;}).length;
        boxes[key].checked=count>0;
        boxes[key].indeterminate=count>0 && count<groups[key].length;
        sections[key].hidden=count===0;
      }
      order.forEach(function(key){
        add(dlg,key,modes[key]);
        if(!groups[key])return;
        var sub=document.createElement("div");
        sub.className="bi-sub";
        sections[key]=sub;
        dlg.appendChild(sub);
        groups[key].forEach(function(k){
          add(sub,k,modes[k]);
          if(boxes[key].checked)boxes[k].checked=true;
          boxes[k].onchange=function(){summary(key);};
        });
        boxes[key].onchange=function(){
          groups[key].forEach(function(k){boxes[k].checked=boxes[key].checked;});
          summary(key);
        };
        summary(key);
      });
      missing.forEach(function(k){add(dlg,k,"⚠ 已失效 "+k+"，取消勾选后可保存");});
      var foot=document.createElement("div");
      foot.className="bi-actions";
      dlg.appendChild(foot);
      function action(label,fn,primary) {
        var btn=document.createElement("button");
        btn.type="button";
        btn.className="il-btn"+(primary?" il-btn-primary":"");
        btn.textContent=label;
        btn.onclick=fn;
        foot.appendChild(btn);
      }
      function dismiss(){
        if(dlg.close)dlg.close();
        dlg.remove();
        button.focus();
      }
      action("清空",function(){
        Object.values(boxes).forEach(function(b){b.checked=b.indeterminate=false;});
        Object.keys(groups).forEach(summary);
      });
      action("取消",dismiss);
      action("确定",function(){
        if(missing.some(function(k){return boxes[k].checked;})){
          toast("请先取消失效选项，或取消编辑保留原设置");return;
        }
        var picked=[];
        order.forEach(function(key){
          if(boxes[key].checked && !boxes[key].indeterminate)picked.push(key);
          else if(groups[key])groups[key].forEach(function(k){if(boxes[k].checked)picked.push(k);});
        });
        var value=picked.length===0?"":picked.length===1 && order.includes(picked[0])?picked[0]:picked;
        updateRule(row,"only",value);
        button.textContent=button.title=modeText(value);
        dismiss();
      },true);
      dlg.oncancel=function(e){e.preventDefault();dismiss();};
      mask.querySelector(".il-dialog").appendChild(dlg);
      if(dlg.showModal)dlg.showModal();else dlg.setAttribute("open","");
    }
    function updateRule(r,key,value) {
      r.better[key]=value;
      var patch=changed[r.id] || {};
      if(patch.mode==="inherit")patch.mode=r.mode;
      patch.better=r.better;
      changed[r.id]=patch;
    }
    function columns(r) {
      if (!better) return "";
      var stock = scope === "account" && Number.isInteger(r.held) ? r.held : "—";
      var cap = Number.isInteger(r.total) ? r.total : "未知";
      var cells = '<td class="bi-stock'+(stock<=r.better.reserve?' bi-low':'')+'">'+
        (scope === "account" ? stock+'/'+cap : '上限 '+cap)+'</td>';
      if (r.category === "charm" && reserveActions.length)
        return cells+'<td class="bi-na">—</td><td class="bi-reserve" data-label="保留数量">'+number(r,"reserve","保留数量",1)+'</td><td class="bi-na">—</td>';
      if (r.category === "charm") return cells+'<td class="bi-na" colspan="3">—</td>';
      var label=esc(modeText(r.better.only));
      var overflow = r.action === "restore_stamina" ? '<input type="checkbox"'+attrs(r,"overflow","允许溢出")+(r.better.overflow?' checked':'')+'>' : "—";
      return cells+'<td class="bi-only" data-label="模式限制"><button type="button" class="il-btn bi-choose" data-modes="'+r.id+'" aria-haspopup="dialog" title="'+label+'">'+label+'</button></td><td class="bi-reserve" data-label="保留数量">'+number(r,"reserve","保留数量",99999)+'</td><td '+(overflow==="—"?'class="bi-na"':'class="il-check bi-overflow" data-label="允许溢出"')+'>'+overflow+'</td>';
    }
    mask.addEventListener("input", function(e){
      var t=e.target, key=t.dataset.bi;
      if(!key || !better) return;
      var id=t.dataset.id, r=rows.find(x=>String(x.id)===id);
      if (!r) return;
      var value=t.type==="checkbox"?t.checked:Number(t.value);
      if(t.type==="number" && (!t.validity.valid || !Number.isSafeInteger(value))){
        t.value=r.better[key]; toast("请输入 0 到 "+t.max+" 之间的整数"); return;
      }
      updateRule(r,key,value);
      var tr=t.closest("tr");
      if(key==="reserve")tr.querySelector(".bi-stock").classList.toggle("bi-low",Number.isInteger(r.held)&&r.held<=value);
    });
    mask.addEventListener("focusout",function(e){
      if(e.target.dataset.bi && e.target.type==="number" && !e.target.value)e.target.value="0";
    });

    function rowDefaultMode(row) {
      if (row.category === "bait") return "bait";
      if (row.hard_locked || row.manual_only || row.category === "charm") return "off";
      return "use";
    }

    function setMode(row, mode) {
      if (row.mode === mode) return;
      row.mode = mode;
      changed[String(row.id)] = Object.assign(changed[String(row.id)] || {}, {mode: mode});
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
        '<th>ID</th><th>名字</th><th class="il-type">类型</th><th class="il-check">禁用</th><th class="il-check">丢弃</th>' + (better ? '<th>库存</th><th>模式限制</th><th>保留数量</th><th>允许溢出</th>' : '') + '<th>使用效果</th>' +
        "</tr></thead><tbody>";
      if (!list.length) {
        html += '<tr><td colspan="10" class="il-empty">没有匹配道具</td></tr>';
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
        var inherit = scope === "account" && (r.source === "account" || r.ownBetter)
          ? '<small><button class="il-inherit" data-role="inherit" data-id="' + r.id + '">恢复继承</button></small>' : "";
        html += '<tr data-id="' + r.id + '">' +
          '<td class="il-id">' + r.id + "</td>" +
          '<td class="il-name">' + esc(r.name) + (!better ? '<small style="display:block;font-weight:400">' +
          (scope === "account" && Number.isInteger(r.held) ? '持有 '+r.held+'/' : '上限 ') +
          (Number.isInteger(r.total) ? r.total : '未知')+'</small>' : '') + twinOption(r) + '</td>' +
          '<td class="il-type">' + esc(r.category_label) + "</td>" +
          '<td class="il-check bi-disable" data-label="禁用"><input type="checkbox" aria-label="禁用" data-role="disable" data-id="' + r.id + '"' +
            (offChecked ? " checked" : "") + (disableDisabled ? " disabled" : "") + "></td>" +
          '<td class="il-check bi-discard" data-label="丢弃"><input type="checkbox" aria-label="丢弃" data-role="discard" data-id="' + r.id + '"' +
            (discardChecked ? " checked" : "") + (discardDisabled ? " disabled" : "") + "></td>" +
          columns(r) + '<td class="il-effect">' + esc(r.effect) +
            '<small>' + esc(source) + (r.ownBetter ? " · 账号限制" : "") + (r.mode === "bait" ? " · 自动装饵" : "") +
            (r.bait_slot > 0 && !r.bait_empty ? " · 已装备" : "") + "</small>" + inherit + "</td>" +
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
        '<div class="il-head"><span class="il-title">道具管理 · ' + (scope === "default" ? "全局默认" : esc(uin)) + "</span>" +
        '<button class="il-x" data-close="1" aria-label="关闭">✕</button></div>' +
        '<div class="il-scopebar">' + scopeTabs + master + "</div>" +
        '<div class="il-toolbar">' +
        '<button class="il-tab' + (category === "all" ? " on" : "") + '" data-cat="all">全部</button>' +
        '<button class="il-tab' + (category === "consumable" ? " on" : "") + '" data-cat="consumable">消耗品</button>' +
        '<button class="il-tab' + (category === "bait" ? " on" : "") + '" data-cat="bait">鱼饵</button>' +
        '<button class="il-tab' + (category === "charm" ? " on" : "") + '" data-cat="charm">护符</button>' +
        '<input class="il-search" data-search="1" placeholder="搜索 ID / 名字 / 效果" value="' + esc(query) + '">' +
        '<span style="display:flex;flex-wrap:wrap;gap:5px"><button class="il-btn" data-sort="1">排序：' + (sort === "id" ? "按 ID" : "按效果") + "</button>" +
        reserveActions.map(function(a){
          return '<button type="button" class="il-btn" data-reserve-action="'+esc(a.id)+'" title="批量填写全部匹配道具，保存后生效">'+esc(a.label)+'</button>';
        }).join("") + "</span>" +
        "</div><div class=\"il-rows\"></div>" +
        '<div class="il-foot"><button class="il-btn" data-close="1">取消</button>' +
        '<button class="il-btn il-btn-primary" data-save="1">保存</button></div></div>';
      if (better) {
        var hint = document.createElement("div");
        hint.className = "bi-help";
        hint.textContent = (reserveActions.length ? "自动使用和丢弃都保留指定数量。护符填 1 可防止自动分解。" : "库存高于保留数才用，限制不影响丢弃。") + "批量补药可在账号设置中开启，超过体力上限需允许溢出。追加双生需授权群 B。";
        mask.querySelector(".il-rows").before(hint);
      }
      render();
    }

    async function load() {
      try {
        var res = await fetch(apiUrl(token, uin, scope, sort), {cache: "no-store"});
        var data = await res.json();
        if (!data || !data.ok) throw new Error((data && data.error) || "加载失败");
        better = data.better_active === true;
        reserveActions = better && Array.isArray(data.reserve_actions) ? data.reserve_actions : [];
        loadModes(data.mode_options);
        mask.classList.toggle("better-items",better);
        rows = data.items || [];
        masterUse = data.master_use !== false;
        masterDiscard = data.master_discard !== false;
        changed = {};
        renderShell();
      } catch (e) {
        toast("加载道具管理失败：" + (e && e.message ? e.message : e));
        close();
      }
    }

    async function syncGlobal() {
      if (scope !== "account" || !uin) {
        toast("同步全局只适用于具体账号");
        return;
      }
      if (!confirm(
        `将 ${uin} 的道具管理同步为全局默认？\n\n` +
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
        toast("同步道具管理失败：" + (e && e.message ? e.message : e));
      }
    }

    async function save() {
      var charms = rows.filter(function (r) {
        return r.category === "charm" && changed[String(r.id)] && r.mode === "discard" && !(reserveActions.length && r.better.reserve === 1);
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
        if (res.status === 409) {
          toast("账号授权或接管状态已变化，已放弃未保存的修改，请按最新设置重新编辑。");
          await load();
          return;
        }
        if (!data || !data.ok) throw new Error((data && data.error) || "保存失败");
        toast("道具管理已保存");
        close();
        if (typeof opts.onSaved === "function") opts.onSaved();
      } catch (e) {
        toast("保存道具管理失败：" + (e && e.message ? e.message : e));
      }
    }

    mask.addEventListener("click", function (e) {
      var t = e.target;
      if (t.dataset.modes) {
        var chosen=rows.find(function(r){return String(r.id)===t.dataset.modes;});
        if(chosen)chooseModes(chosen,t);
        return;
      }
      if (t === mask || t.getAttribute("data-close")) { close(); return; }
      if (t.getAttribute("data-scope")) {
        var next = t.getAttribute("data-scope");
        if (next !== scope && (!Object.keys(changed).length || confirm("切换范围会放弃未保存的调整，继续吗？"))) { scope = next; changed = {}; load(); }
        return;
      }
      if (t.getAttribute("data-cat")) { category = t.getAttribute("data-cat"); renderShell(); return; }
      if (t.getAttribute("data-sort")) { sort = sort === "id" ? "effect" : "id";
        rows.sort((a,b)=>(sort==="effect" ? a.effect_order-b.effect_order : 0) || a.id-b.id);
        renderShell(); return; }
      if (t.hasAttribute("data-reserve-action")) {
        var action = reserveActions.find(function(a){return a.id === t.dataset.reserveAction;});
        if (!action || action.field !== "reserve") return;
        var count = 0, skipped = 0;
        rows.forEach(function(r){
          if (!action.categories.includes(r.category)) return;
          var limit = r.hold_limit;
          if (!Number.isInteger(limit) || limit < 1 ||
              selection(r.better.only).some(function(k){return !Object.hasOwn(modes,k);})) {
            skipped++; return;
          }
          var value = Math.min(limit, Math.max(action.minimum, limit + action.offset));
          if (r.better.reserve !== value) { updateRule(r,"reserve",value); count++; }
        });
        render();
        toast("已调整 "+count+" 种道具的保留数量"+(skipped?"，跳过 "+skipped+" 种上限未知或模式失效的道具":"")+"，保存后生效");
        return;
      }
      if (t.getAttribute("data-save")) { save(); return; }
      if (t.getAttribute("data-sync")) { syncGlobal(); return; }
      if (t.getAttribute("data-role") === "inherit") {
        var iid = t.getAttribute("data-id");
        changed[iid] = {mode: "inherit"};
        var row = rows.filter(function (r) { return String(r.id) === String(iid); })[0];
        if (row) { row.mode = row.inherited_mode || "off"; row.source = "global"; row.ownBetter = false; row.better = Object.assign({},row.baseBetter); }
        render();
        return;
      }
    });

    mask.addEventListener("change", function (e) {
      var t = e.target;
      if (t.dataset.bi) return;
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
