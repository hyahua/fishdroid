(() => {
  if (window.fishCheckLoaded || window.top !== window) return;
  window.fishCheckLoaded = true;
  const button = document.querySelector('[data-fish-update]');
  const standalone = !!document.querySelector('[data-update-page]');
  const status = document.querySelector('[data-update-status]');
  const dialog = document.createElement('dialog');
  dialog.style.cssText = 'border:0;border-radius:16px;padding:24px;max-width:min(86vw,360px);box-sizing:border-box;color:#182336;background:white;font:16px/1.65 system-ui;box-shadow:0 16px 64px #0005';
  dialog.innerHTML = '<strong style="font-size:20px"></strong><p style="white-space:pre-wrap"></p><form method="dialog" style="display:flex;justify-content:flex-end;gap:12px"><button value="no">稍后</button><button value="yes">立即更新</button></form>';
  document.body.append(dialog);
  const [no, yes] = dialog.querySelectorAll('button');
  for (const b of [no,yes]) b.style.cssText = 'padding:9px 16px;border:0;border-radius:8px;cursor:pointer;font:inherit;background:#edf1f7;color:#243246';
  yes.style.background = '#1464cb'; yes.style.color = 'white';
  function ask(title, text, confirm=false) {
    dialog.querySelector('strong').textContent = title;
    dialog.querySelector('p').textContent = text;
    no.textContent = confirm ? '稍后' : '知道了';
    yes.style.display = confirm ? '' : 'none';
    dialog.returnValue = 'no';
    dialog.showModal();
    return new Promise(resolve => dialog.addEventListener('close', () => resolve(dialog.returnValue === 'yes'), {once:true}));
  }
  async function api(action, version) {
    const token = new URLSearchParams(location.search).get('token') || localStorage.getItem('fishing.token') || '';
    const r = await fetch('/api/update/cloud', {method:action?'POST':'GET',cache:'no-store',
      headers:{'Content-Type':'application/json','X-Token':token},
      body: action ? JSON.stringify({action,version,confirmed:action==='install'}) : undefined});
    const data = await r.json().catch(()=>({}));
    if (!r.ok) throw Error(data.error || '更新接口返回 HTTP ' + r.status);
    return data;
  }
  let busy = false;
  async function run(manual) {
    if (busy) return;
    busy = true;
    let visible = manual;
    if (button) { button.disabled=true; button.textContent='检测中…'; }
    try {
      const d = await api(manual?'check':'refresh');
      if (d.skipped) { if (manual) await ask('正在更新','请稍后再试。'); return; }
      if (status) status.textContent = '当前版本 ' + d.current;
      if (d.state !== 'available') {
        if (manual) await ask(d.state==='current'?'已是最新版本':'检测未完成', d.state==='current'?d.current:d.detail);
        return;
      }
      visible = true;
      if (!await ask('发现新版本 ' + d.detail,'当前版本 ' + d.current + '。是否下载更新？各账号收竿后将自动安装并重启服务。',true)) return;
      await api('install',d.detail);
      const note = document.createElement('div');
      note.style.cssText = 'position:fixed;bottom:16px;left:50%;transform:translateX(-50%);padding:12px 20px;background:#182336;color:white;border-radius:10px;z-index:2147483647';
      note.textContent = '正在核对更新…';
      document.body.append(note);
      try {
        for (let i=0;i<480;i++) {
          await new Promise(resolve=>setTimeout(resolve,2000));
          let s;
          try { s=await api(); } catch { note.textContent='等待服务重启…'; continue; }
          if (s.current===d.detail) { location.reload(); return; }
          if (['failed','deferred','current','idle'].includes(s.state)) throw Error(s.detail || '更新未生效，当前版本 '+s.current);
          note.textContent = ({checking:'正在核对版本…',downloading:'正在下载…',waiting:'等待收竿…',installing:'正在安装…'})[s.state] || '正在更新…';
        }
        throw Error('等待超时，请刷新查看版本。');
      } finally { note.remove(); }
    } catch(e) { if (visible) await ask('更新未完成',e.message); }
    finally { busy=false; if(button){button.disabled=false;button.textContent='检测更新';} }
  }
  button?.addEventListener('click',()=>run(true));
  if (standalone) api().then(s=>{status.textContent='当前版本 '+s.current;}).catch(()=>{});
  run(false);
})();

/* Default console extension. Custom themes use the JSON endpoint directly. */
(() => {
  if (location.pathname?.startsWith("/custom/") || !document.body.classList?.contains("ui-12") || document.querySelector("#auto524")) return;
  const one = (sel, root=document) => root.querySelector(sel);
  const stats = one('[data-view="offering"]'), logs = one('[data-view="logs"]');
  const link = one('[data-view-link="offering"]');
  if (!stats || !logs || !link) return;
  const style = document.createElement("style");
  style.textContent = [
    "#auto524 .a-grid,.diag524 .acts{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(160px,100%),1fr));gap:12px}",
    "#auto524 label{display:grid;gap:6px;font-size:13px;color:var(--sub)}",
    "#auto524 :is(input,select),.diag524 :is(input,select){min-width:0;width:100%;border:1px solid var(--line);border-radius:9px;background:var(--card);color:var(--ink);font:inherit;padding:9px}",
    "#auto524 .card,.diag524,.stats524{margin-bottom:14px} #auto524 summary,.diag524 summary{cursor:pointer;font-weight:600}",
    "#auto524 .rule{display:grid;grid-template-columns:repeat(auto-fit,minmax(88px,1fr));gap:8px;align-items:end;margin:12px 0}",
    ".diag524 pre{max-height:300px;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere;font:13px/1.8 monospace}",
    ".stats524 .li{flex-wrap:wrap}.stats524 .v{overflow-wrap:anywhere}",
    "@media(max-width:760px){.ui-12 .nav{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:1px}.ui-12 .nav a{padding:8px 1px;font-size:12px;justify-content:center}.ui-12 .nav a svg{display:none}}"
  ].join("\n");
  document.head.append(style);
  link.lastChild.textContent = "统计";
  one("h1",stats).textContent = "数据统计";
  // Keep the platform editor and its save/reset handlers. Only rearrange existing controls.
  let data;
  const defaults=one('[data-settings-panel="defaults"]');
  if(!defaults)return;
  const panel=document.createElement("section");
  panel.id="auto524";
  defaults.append(panel);
  function section(title,open=false){
    const box=document.createElement("details");
    box.className="group528";box.open=open;
    const head=document.createElement("summary");head.textContent=title;
    const grid=document.createElement("div");grid.className="fd-ggrid";
    box.append(head,grid);return box;
  }
  style.textContent+=
    ".group528,#auto524,.fd-item-switches{grid-column:1/-1;min-width:0;width:100%}"+
    ".group528{border-top:1px solid var(--line);padding:12px 0}.group528 summary{cursor:pointer;font-weight:600;padding:5px 0}"+
    ".group528>.fd-ggrid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(225px,100%),1fr));gap:14px;margin-top:12px}"+
    ".group528 [hidden],#auto524 [hidden]{display:none!important}.group528 .fd-field{min-width:0}"+
    ".group528 .fd-field select{max-width:100%}.group528>summary:focus-visible{outline:2px solid var(--accent)}"+
    ".fd-modal-body #auto524 .card{padding:12px}.diag524 details{margin:12px 0}.diag524 p{overflow-wrap:anywhere}"+
    "[data-list=accounts] [data-act=bag]{display:none!important}";
  const all=(s,node)=>Array.from(node.querySelectorAll(s));
  const accountGroups=[
    ["基础信息与管理员","display_name enabled dry_run group_a group_b game_bot_qq admin_qq"],
    ["钓鱼模式与体力","fishing_mode stamina_cost stamina_regen_seconds stamina_max invert_ignore_stamina_gate invert_min_cast_stamina custom_cast_command custom_trigger_stamina custom_cast_cost custom_interval_seconds custom_wait_bite rotate_record_every rotate_harvest_cd_minutes weave_stamina_cost weave_harvest_cd_minutes starhole_charm_rotate starhole_charm_invert starhole_return_stamina"],
    ["收竿方式","reel_use_library reel_use_random"],
    ["自动渎神","blasphemy_enable blasphemy_threshold blasphemy_discount karma_cap"],
    ["出红处理 · 巨浪 ≥ 4 层","auto_cleanse_giant_wave forward_rare_catch_images"],
    ["献祭与鱼塘","offering_stats_enabled offering_skip_shade offering_custom_word spirit_cap pond_upgrade_enable pond_upgrade_amount"],
    ["道具与鱼饵","item_use_enabled item_discard_enabled bait_dual_enabled stamina_overflow_enable stamina_overflow_max"],
    ["高级设置","refresh_every_casts"]
  ];
  function groupFields(root,groups,account=false){
    const fields=new Map(all(".fd-field[data-key],.fd-field[data-akey]",root).map(w=>[w.dataset.akey||w.dataset.key,w]));
    const get=k=>fields.get(k)?.querySelector("[data-gkey],input[data-akey],select[data-akey]");
    const inherit=k=>one(".fd-inherit input",fields.get(k));
    function bindPair(k1,k2,label,choices,read,write){
      const a=get(k1),b=get(k2);
      if(!a||!b)return;
      const w=fields.get(k1),v=fields.get(k2);
      const first=account&&inherit(k1),second=account&&inherit(k2);
      // Mixed overrides need independent reset controls.
      if(first&&second&&first.checked!==second.checked)return;
      const el=document.createElement(choices?"select":"input");
      if(choices)choices.forEach((name,i)=>el.add(new Option(name,i)));
      else{el.type="number";el.min=0;el.step=1;}
      el.setAttribute("aria-label",label);
      el.value=read(a,b);el.disabled=a.disabled;
      const title=one(".fd-field-label",w);title.textContent=label;
      a.hidden=true;v.hidden=true;a.after(el);
      // Do not let a click on the parent label toggle the invisible legacy checkbox.
      if(w.tagName==="LABEL"){w.htmlFor="control528-"+k1;el.id=w.htmlFor;}
      all(".fd-hint",w).forEach(t=>t.hidden=true);
      if(first&&second){
        first.addEventListener("change",()=>{
          second.checked=first.checked;second.dispatchEvent(new Event("change",{bubbles:true}));
          el.disabled=first.checked;
        });
      }
      el.onchange=()=>{
        const n=Number(el.value);
        if(!Number.isSafeInteger(n)||n<0||el.value===""){el.value=read(a,b);return;}
        write(a,b,n);
        for(const target of [a,b])target.dispatchEvent(new Event("change",{bubbles:true}));
      };
    }
    bindPair("reel_use_library","reel_use_random","收竿方式",["默认收竿","自定义词库","随机钓鱼词","词库与随机各 50%"],
      (a,b)=>Number(a.checked)+2*Number(b.checked),(a,b,n)=>{a.checked=!!(n&1);b.checked=!!(n&2);});
    bindPair("stamina_overflow_enable","stamina_overflow_max","体力药最大溢出点数（0 禁止）",null,
      (a,b)=>a.checked?b.value:0,(a,b,n)=>{a.checked=n>0;b.value=n;});
    for(const [toggle,dependent] of [["invert_ignore_stamina_gate","invert_min_cast_stamina"],["qq_media_cleanup_delete_nt_data","qq_media_cleanup_keep_hours qq_media_cleanup_pic qq_media_cleanup_emoji qq_media_cleanup_video qq_media_cleanup_ptt qq_media_cleanup_log"]]){
      const el=get(toggle);if(!el)continue;
      const apply=()=>dependent.split(" ").forEach(key=>{if(fields.has(key))fields.get(key).hidden=el.checked;});
      el.addEventListener("change",apply);apply();
    }
    const oldItems=account&&one(".fd-item-switches",root);
    const used=new Set();
    for(const [label,keys] of [...groups,["其他设置",Array.from(fields.keys()).join(" ")]]){
      const box=section(label,label.startsWith("基础")||label.startsWith("钓鱼模式")||label==="运行与管理员");
      const grid=box.lastChild;
      for(const key of keys.split(" ")){
        if(!fields.has(key)||used.has(key))continue;
        used.add(key);grid.append(fields.get(key));
      }
      if(grid.children.length)root.append(box);

    }
    if(oldItems)oldItems.remove();
    const admin=fields.get("admin_qq");
    if(admin){
      const desc=document.createElement("small");
      desc.className="fd-hint";desc.textContent="全局额外管理员始终生效。账号管理员可覆盖钓鱼默认值。";
      admin.append(desc);
    }
  }
  function regroup(host){
    if(!host.firstElementChild||host.firstElementChild.dataset.regrouped)return;
    const template=host.dataset.list==="account_template";
    if(template){
      const sec=host.firstElementChild;
      groupFields(sec,accountGroups);
      one(".fd-ggrid",sec)?.remove();
      one("h4",sec)?.remove();
    }else{
      const items=all(".fd-gsection",host).find(s=>one("button",s));
      for(const k of ["disk_cleanup_target_mb","export_format","ocr_pip_index","game_bot_name"]){
        one('[data-key="'+k+'"]',host)?.remove();
      }
      if(one('[data-act="deep_cleanup"]'))one('[data-key="disk_cleanup_log_max_mb"]',host)?.remove();
      const max=one('[data-gkey="max_casts"]',host);
      if(max&&Number(max.value)===0)max.closest(".fd-field").remove();
      const old=Array.from(host.children);
      if(!one('[data-gkey="item_discard_batch_max"]',host)){
        const label=document.createElement("label");label.className="fd-field";label.dataset.key="item_discard_batch_max";
        label.innerHTML='<span class="fd-field-label">每轮自动丢弃上限</span><input type="number" min="1" data-gtype="int" data-gscope="config">';
        const input=one("input",label);input.disabled=true;
        if(data){input.value=window.FD?.S?.config?.values?.item_discard_batch_max??data.discard_batch_max??20;input.dataset.ready="1";input.dataset.gkey=label.dataset.key;input.disabled=false;}
        host.append(label);
      }
      groupFields(host,[
        ["运行与管理员","admin_ids signin_times cloud_mode"],
        ["献祭采集与自动上供","offering_record offering_auto_reply offering_use_best offering_min_stamina offering_keep_days"],
        ["多账号调度与发送","stagger_accounts_per_tick boot_stagger_seconds global_send_interval min_send_interval cast_interval_seconds max_casts"],
        ["背包与鱼饵","bag_refresh_seconds bait_retry_seconds bait_cast_timeout item_discard_batch_max"],
        ["性能与 OCR","ocr_threads ocr_parallel cloud_min_free_mb auto_install_ocr ocr_history_keep debug_save_bag"],
        ["自动清理","disk_cleanup_enable disk_cleanup_free_mb disk_cleanup_interval_minutes disk_cleanup_keep_days local_cleanup_enable local_cleanup_keep_hours auto_cleanup_after_shortage qq_media_cleanup_enable qq_media_cleanup_interval_hours qq_media_cleanup_keep_hours"],
        ["分类清理与保留","qq_media_cleanup_pic qq_media_cleanup_emoji qq_media_cleanup_video qq_media_cleanup_ptt qq_media_cleanup_log disk_cleanup_export_keep_days disk_cleanup_log_max_mb disk_cleanup_max_total_mb"],
        ["高级维护 · 清空操作不可撤销","qq_media_cleanup_delete_nt_data purge_qq_history qq_history_keep_days qq_restart_cmd qq_data_root"],
        ["控制台与日志","webui_enable webui_host webui_port webui_token log_level log_file_level log_max_mb log_backup_count"]
      ]);
      old.forEach(n=>{if(n!==items)n.remove();});
      items?.remove();
      for(const key of ["qq_media_cleanup_delete_nt_data","purge_qq_history"]){
        const el=one('[data-gkey="'+key+'"]',host);
        if(el)el.addEventListener("change",()=>{
          if(el.checked&&!confirm(key==="purge_qq_history"?"启用后，维护时会清空 QQ 本地聊天记录。确认启用？":"整目录清理会忽略分类和保留时间，清空所有账号的 nt_data 缓存。确认启用？")){
            el.checked=false;el.dispatchEvent(new Event("change",{bubbles:true}));
          }
        });
      }
    }
    if(host.firstElementChild)host.firstElementChild.dataset.regrouped="1";
  }
  for(const host of all('[data-list="global_config"],[data-list="account_template"]',document)){
    new MutationObserver(()=>regroup(host)).observe(host,{childList:true});regroup(host);
  }


  panel.innerHTML=''+
    '<form class="card"><div class="acts"><select aria-label="策略范围" id="scope524"></select></div>'+
    '<p class="foot" id="inherit524"></p><div class="a-grid"></div><details id="limits526"><summary>收益与异常保护</summary><div class="a-grid"></div></details>'+
    '<p class="foot">使用运行设备的本地时间，可跨午夜。留空或填 0 关闭对应限制。暂停时仍处理已抛出的竿。收益取自现有记录。</p>'+
    '<details><summary>道具管理与使用限制</summary><p class="foot">仅限制已允许使用的道具，不会额外查询背包。各项限制同时满足才使用。填 0 关闭对应限制，快照有效期填 0 则为 60 分钟。</p><div id="rows524"></div><button type="button" class="btn" id="add524">＋ 添加道具</button></details>'+
    '<div class="acts" style="margin-top:18px"><button class="btn primary">单独保存托管策略</button><button type="button" class="btn" id="reset524">恢复继承</button><button type="button" class="btn" id="resume524">清除连续异常</button></div><p role="status"></p></form>';
  const form=one("form",panel), scope=one("#scope524"), rows=one("#rows524"), note=one('[role="status"]',form);
  const fields={start:"开始时间",end:"停止时间",pause:"暂停体力 ≤",resume:"恢复体力 ≥",income:"当日收益目标",failures:"连续异常暂停次数",report:"每日私聊收益时间",notify:"异常暂停通知"};
  const itemFields={id:"道具",wave:"巨浪至少（层）",energy:"体力不高于",reserve:"保留数量",daily:"每日上限",cooldown:"冷却（秒）",age:"快照（分）"};
  function field(parent,key,label,value,type) {
    const wrap=document.createElement("label");
    wrap.textContent=label;
    const el=document.createElement(type==="bool"?"select":"input");
    if(type==="bool") { el.add(new Option("关闭","0")); el.add(new Option("开启","1")); el.value=value?"1":"0"; }
    else { el.type=type; el.value=value; if(type==="number") {el.min=key==="id"?1:0;el.required=true;} }
    el.name=key;wrap.append(el);parent.append(wrap);return el;
  }
  const inps={};
  for(const [k,v] of Object.entries(fields)) inps[k]=field(one(["income","failures","report","notify"].includes(k)?"#limits526 .a-grid":".a-grid",form),k,v,"",k==="notify"?"bool":["start","end","report"].includes(k)?"time":"number");
  function addItem(id="",val={}) {
    const line=document.createElement("div");line.className="rule";rows.append(line);
    const wrap=document.createElement("label"), pick=document.createElement("select");
    wrap.textContent="道具";pick.name="id";pick.required=true;pick.add(new Option("选择道具",""));
    for(const [num,name] of Object.entries(data.catalog))pick.add(new Option(num+" · "+name,num));
    pick.value=id;wrap.append(pick);line.append(wrap);
    for (const [key,label] of Object.entries(itemFields)) if(key!=="id")field(line,key,label,val[key]||0,"number");
    const del=document.createElement("button");del.type="button";del.className="btn";del.textContent="移除";del.onclick=()=>line.remove();line.append(del);
  }
  one("#add524").onclick=()=>{if(data)addItem();};
  const summary=document.createElement("div");summary.className="card stats524";
  summary.innerHTML='<div class="acts"><h2>运行战报</h2><select aria-label="战报周期"><option value="1">今天</option><option value="7">近 7 天</option><option value="30">近 30 天</option></select><button type="button" class="btn">刷新战报</button></div><p role="status"></p><div id="totals524"></div>';
  const period=one("select",summary), feedback=one("[role=status]",summary);
  period.onchange=()=>load();one("button",summary).onclick=()=>load();
  one(".pagehead",stats).after(summary);
  const history=one('[data-act="daily_stats"]',logs), list=one('[data-list="daily_stats"]',logs);
  if(history&&list)summary.append(history,list);
  const diag=document.createElement("details");diag.className="card diag524";
  diag.innerHTML='<summary>运行诊断 · 本次启动</summary><div class="acts" style="margin-top:12px"><select aria-label="诊断账号"></select><select aria-label="事件类型"><option value="">全部事件</option><option value="run">运行</option><option value="offer">献祭</option><option value="error">异常</option><option value="debug">调试</option></select><input type="datetime-local" aria-label="起始时间"><button class="btn" type="button">刷新</button></div><pre></pre>';
  const receiver=document.createElement("details");
  receiver.className="card diag524";
  receiver.innerHTML='<summary>群消息接收与延迟</summary><p class="foot">按群分配公共消息处理账号。延迟为最近一条游戏消息的时间差，受设备时钟影响。隔离时仍保留本号回执。</p><div></div>';
  one(".pagehead",logs).after(diag);diag.append(receiver);
  const [user,kind]=diag.querySelectorAll("select"), since=one("input",diag);

  function render(){
    if(!data)return;
    scope.value=target;
    if(scope.value!==target){note.textContent="该账号未加载，暂不能保存托管策略";return;}
    dirty=false;
    for(const el of form.elements)el.disabled=false;
    const id=scope.value, actual={...data.defaults,...data.rules["*"],...data.rules[id]};
    one("#inherit524").textContent=id==="*"?"全局默认值。单账号可独立覆盖。":data.rules[id]?"已覆盖全局策略。":"继承全局策略，保存后独立生效。";
    one("#resume524").hidden=id==="*";
    one("#reset524").textContent=id==="*"?"清空全局策略":"恢复继承";
    for (const [k,el] of Object.entries(inps)) el.value=k==="notify"?Number(actual[k]):actual[k];
    inps.report.parentElement.hidden=!actual.report;
    rows.replaceChildren();for(const [key,v] of Object.entries(actual.items))addItem(key,v);
  }
  function events(){
    if(!data)return "";
    return data.events.filter(e=>(!user.value||user.value===e.uin)&&(!kind.value||kind.value===e.category)&&(!since.value||e.ts*1000>=Date.parse(since.value))).reverse().map(e=>
      new Date(e.ts*1000).toLocaleString()+"."+String(Math.round(e.ts*1000)%1000).padStart(3,"0")+"  "+e.uin+"  "+e.code+" ×"+e.count+" "+Object.entries(e.values).map(([k,v])=>k+"="+v).join(" ")).join("\n")||"暂无符合条件的事件";
  }
  function paint(){one("pre",diag).textContent=events();}
  diag.onchange=paint;
  let sequence=0,dirty=false,saving=false;
  form.addEventListener("input",()=>dirty=true);
  form.addEventListener("change",()=>dirty=true);
  form.addEventListener("click",e=>{
    if(e.target.closest("#add524,#rows524 button"))dirty=true;
  });
  async function load(body=null,edit=false){
    const requestId=++sequence;
    try {
      const token=new URLSearchParams(location.search).get("token")||localStorage.getItem("fishing.token")||"";
      const res=await fetch("/api/automation?days="+period.value,{method:body?"POST":"GET",cache:"no-store",headers:{"X-Token":token,"Content-Type":"application/json"},body:body?JSON.stringify(body):undefined});
      if(!res.ok)throw Error((await res.text()).slice(0,150));
      const result=await res.json();if(requestId!==sequence)return;data=result;
      for(const select of [scope,user]){
        const prev=select.value; select.replaceChildren(new Option(select===scope?"全局默认":"全部账号",select===scope?"*":""));
        for(const id of Object.keys(data.accounts))select.add(new Option(id,id));
        if(prev&&data.accounts[prev])select.value=prev;
      }
      const batch=one('[data-key="item_discard_batch_max"] input');
      if(batch&&!batch.dataset.ready){batch.value=data.discard_batch_max??20;batch.dataset.ready="1";batch.dataset.gkey="item_discard_batch_max";batch.disabled=false;}
      if(edit||scope.disabled)render();
      const routes=one("div",receiver);routes.replaceChildren();
      for(const [uid,a] of Object.entries(data.accounts)){
        const m=a.receiver;if(!m)continue;
        const line=document.createElement("p");
        line.textContent=uid+" · 主收 "+m.primary+" 群 · 备用 "+m.backup+" 群 · 延迟 "+
          (m.lag_ms==null?"暂无样本":(m.lag_ms/1000).toFixed(1)+" 秒")+" · 排队 "+m.backlog+
          " · 过期 "+m.stale+" · 跳过 "+m.skipped+(m.isolated?" · 已暂停跨号接收":"");
        routes.append(line);
      }
      const root=one("#totals524");root.replaceChildren();
      const t=data.totals,r=data.resources, total=document.createElement("p");
      total.textContent="合计 "+Object.keys(data.accounts).length+" 号 · 有记录 "+t.measured+" 号 · 抛竿 "+t.casts+" · 收益 "+t.income+" · 出红通知 "+t.rare+" · 待送达 "+t.pending_admins;
      if(period.value!=="1"){
        const values=Object.values(data.reports);
        total.textContent="近 "+period.value+" 天 · 有记录 "+values.filter(a=>a.days).length+" 号 · 抛竿 "+values.reduce((n,a)=>n+a.casts,0)+" · 收益 "+values.reduce((n,a)=>n+a.income,0);
      }
      root.append(total);
      one("summary",diag).textContent="运行诊断 · 后台任务 "+r.jobs+" · OCR 在途 "+r.ocr_tasks+" / 缓存 "+r.ocr_cache+" · 图片 "+(r.image_bytes/1048576).toFixed(1)+" MB";
      for(const [uid,a] of Object.entries(data.accounts)){
        const row=document.createElement("div"), value=document.createElement("span");row.className="li";value.className="v";
        row.textContent=uid;value.textContent="抛竿 "+(a.casts??"—")+" · 收益 "+(a.income??"—")+" · 巨浪 "+(a.wave??"—")+" · 出红通知 "+a.rare+" · 回执 "+(a.reply_ms?a.reply_ms+" ms":"—")+" · 排队 "+a.queue+(a.waiting?" · 等待 "+a.waiting:"")+(a.paused?" · "+a.paused:"");
        if(a.retry_seconds)value.textContent+=" · 调度重试 "+a.retry_seconds+" 秒";
        const report=data.reports[uid];
        if(report){
          const max=Math.max(1,...report.trend.map(v=>Math.abs(v||0)));
          const graph=report.trend.map(v=>v==null?"·":v<0?"−":v===0?"_":"▁▂▃▄▅▆▇█"[Math.ceil(v/max*8)-1]).join("");
          value.textContent=report.days?report.days+" 天有记录 · 抛竿 "+report.casts+" · 收益 "+report.income+"  "+graph:"暂无记录";
          value.title=report.trend.map(v=>v??"无记录").join(" / ");
        }
        row.append(value);
        if(!report&&a.deliveries.length){
          const detail=document.createElement("details"), title=document.createElement("summary");
          title.textContent="通知送达记录";detail.append(title);
          for(const b of a.deliveries){
            const line=document.createElement("p");
            line.textContent=new Date(b.ts*1000).toLocaleString()+" 已确认 "+(b.delivered.join("、")||"无")+" · 未确认 "+(b.pending.join("、")||"无")+" · 缺图 "+b.missing;
            detail.append(line);
          }
          row.append(detail);
        }
        if(!report&&a.pending_admins){
          const retry=document.createElement("button");retry.type="button";retry.className="btn";
          retry.textContent="补发未确认通知";
          retry.onclick=()=>{if(confirm("仅向本账号最早一批未确认的管理员补发。若上次回执丢失，可能重复收到。继续吗？")){
            retry.disabled=true;load({action:"retry_images",uin:uid}).finally(()=>retry.disabled=false);
          }};
          row.append(retry);
        }
        root.append(row);
      }
      feedback.textContent=body?.action==="retry_images"?"已安排补发，稍后刷新战报。":"";
      paint();
      if(scope.value===target&&(body||edit))note.textContent=body?"已保存，下一轮调度生效。":"";
      return true;
    }catch(err){if(requestId!==sequence)return;feedback.textContent=note.textContent=one("pre",diag).textContent="操作失败 "+err.message;}
  }
  async function saveRules(){
    if(!data||saving||scope.disabled||scope.value!==target||!form.reportValidity())return false;
    const rules={items:{}};
    for(const [k,el] of Object.entries(inps))rules[k]=k==="notify"?el.value==="1":el.type==="number"?Number(el.value):el.value;
    for(const line of rows.children){
      const {id,...limits}=Object.fromEntries(Array.from(line.querySelectorAll("input,select"),el=>[el.name,Number(el.value)]));
      if(rules.items[id]){note.textContent="同一个道具请只填写一次";return;}
      rules.items[id]=limits;
    }
    saving=true;
    try{return await load({action:"save",uin:target,rules},true);}
    finally{saving=false;}
  }
  form.onsubmit=e=>{e.preventDefault();saveRules();};
  // Wait for successful policy validation before forwarding the original shell's save.
  function saveTogether(button){
    if(!button)return;
    button.addEventListener("click",async e=>{
      if(!dirty&&!saving)return;
      e.preventDefault();e.stopImmediatePropagation();
      if(saving)return;
      const uid=target;
      button.disabled=true;
      const ok=await saveRules();
      button.disabled=false;
      if(ok&&button.isConnected&&target===uid&&!dirty)button.click();
      else if(!ok&&target===uid)note.scrollIntoView?.({block:"center"});
    },true);
  }
  const templateSave=one('[data-act="save_account_template"]',defaults);
  saveTogether(templateSave);
  if(templateSave)defaults.append(templateSave.parentElement);

  scope.onchange=()=>{render();note.textContent="";};
  one("#reset524").onclick=()=>{if(confirm("确认清除当前范围的策略覆盖？"))load({action:"save",uin:scope.value,rules:{}},true);};
  one("#resume524").onclick=()=>load({action:"resume",uin:scope.value},false);
  const refresh=one("button",diag);
  refresh.onclick=()=>load();
  const download=one('[data-act="download_logs"]',logs);
  if(download){
    const select=document.createElement("select");
    select.setAttribute("aria-label","导出内容");
    select.add(new Option("完整日志 ZIP","full"));select.add(new Option("当前筛选诊断 TXT","events"));
    download.before(select);download.textContent="导出";
    download.title="保留真实账号和消息，请妥善保管文件";
    download.addEventListener("click",async e=>{
      if(select.value==="full")return;
      e.preventDefault();e.stopPropagation();
      if(!data)await load();
      if(!data)return;
      const a=document.createElement("a");
      const routes=Object.entries(data.accounts).filter(([id])=>!user.value||user.value===id)
        .map(([id,acc])=>id+" "+JSON.stringify(acc.receiver)).join("\n");
      a.href=URL.createObjectURL(new Blob([events(),"\n\n群消息接收与延迟\n",routes],{type:"text/plain;charset=utf-8"}));
      a.download="diagnostics.txt";a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);
    });
  }
  const storeCard=one('[data-bind="storageFree"]')?.closest(".card");
  if(storeCard){
    const options=document.createElement("button");
    options.type="button";options.className="btn";options.textContent="自动清理设置";
    options.onclick=()=>{
      one('[data-settings-tab="system"]')?.click();
      const box=one('[data-key="disk_cleanup_enable"]')?.closest("details");
      if(box){box.open=true;box.scrollIntoView?.({block:"center"});}
    };
    one(".acts",storeCard)?.append(options);
  }
  const deep=one('[data-act="deep_cleanup"]');
  if(deep){
    const box=section("危险操作 · 深度维护");
    deep.parentElement.after(box);box.lastChild.append(deep);
  }
  const scopeTitle=document.createElement("h2");
  scope.hidden=true;scope.before(scopeTitle);
  const modeButton=document.createElement("button");
  modeButton.type="button";modeButton.className="btn";modeButton.textContent="设置道具模式";
  modeButton.onclick=()=>{
    const token=new URLSearchParams(location.search).get("token")||localStorage.getItem("fishing.token")||"";
    window.ItemListUI?.open({token,uin:scope.value==="*"?(window.FD?.S?.uin||Object.keys(data.accounts)[0]||""):scope.value,scope:scope.value==="*"?"default":"account",
      toast:msg=>note.textContent=msg,onSaved:()=>window.FD?.refreshStatus()});
  };
  rows.before(modeButton);
  // Use the preview result for the confirmation, even on older platform shells.
  const danger=one('[data-act="qq_media_cleanup"]');
  if(danger){
    danger.textContent="预览并清理 QQ 缓存";
    danger.addEventListener("click",async e=>{
      const fd=window.FD;
      if(!fd?.api)return;
      e.preventDefault();e.stopPropagation();danger.disabled=true;
      const run=body=>fd.api("/api/maintenance/qq-media",{body});
      try{
        const preview=await run({dry_run:true});
        if(!preview?.ok)throw Error(preview?.error||"预览失败");
        if(preview.skipped){fd.toast("当前没有可清理的 QQ 缓存");return;}
        if(typeof preview.whole!=="boolean")throw Error("无法确认清理范围");
        if(!preview.files){fd.toast("没有符合条件的缓存");return;}
        const range=preview.whole?"清空全部账号的 nt_data，忽略保留时间和分类":"仅清理已选分类中超过保留时间的文件";
        if(!confirm(range+"，预计 "+preview.files+" 个文件，约 "+((preview.freed_bytes||0)/1048576).toFixed(1)+" MB。确认继续？"))return;
        const r=await run({dry_run:false,whole:preview.whole});
        if(!r?.ok)throw Error(r?.error||"清理失败");
        fd.toast("已清理 "+r.files+" 个文件");fd.refreshStatus();
      }catch(err){fd.toast(err.message);}
      finally{danger.disabled=false;}
    });
  }
  let target="*";
  function mount(root,uid){
    dirty=false;target=uid;if(panel.parentElement!==root)root.append(panel);
    scopeTitle.textContent=uid==="*"?"全局托管策略":"账号托管 · "+uid;
    note.textContent="正在读取策略…";
    for(const el of form.elements)el.disabled=true;
    load(null,true);
  }
  function editorChanged(){
    const editor=one("#fd-modal-mask .fd-account-form");
    const uid=one("#fd-modal-mask .fd-modal-head strong")?.textContent.match(/\d+$/)?.[0];
    if(editor&&uid&&one(".fd-field[data-akey]",editor)){
      if(!editor.dataset.arranged){
        editor.dataset.arranged="1";
        groupFields(editor,accountGroups,true);
        mount(editor,uid);
        saveTogether(one("#fd-modal-mask .fd-modal-foot .fd-btn-primary"));
      }
    }else if(!panel.isConnected||target!=="*"){
      mount(defaults,"*");
    }
  }
  const accountWatcher=new MutationObserver(records=>{
    if(records.some(r=>[...r.addedNodes,...r.removedNodes].some(n=>n.id==="fd-modal-mask")))editorChanged();
  });
  accountWatcher.observe(document.body,{childList:true,subtree:true});
  document.addEventListener("click",e=>{
    const view=e.target.closest("[data-view-link]")?.dataset.viewLink;
    if(["offering","logs"].includes(view))load();
    if(view==="settings"&&!dirty&&target==="*"&&!scope.disabled)mount(defaults,"*");
  });
  if(location.hash==="#automation"){
    one('[data-view-link="settings"]')?.click();one('[data-settings-tab="defaults"]')?.click();
  }
  mount(defaults,"*");
})();
