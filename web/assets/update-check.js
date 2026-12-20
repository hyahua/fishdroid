/* Transfer indicators are shared by the standalone updater and the default console. */
(() => {
  if(window.fishTransfers)return;
  const style=document.createElement("style");
  style.textContent=[
    ".fish-transfers{position:fixed;z-index:2147483646;inset:auto 0 max(14px,env(safe-area-inset-bottom));margin:auto;width:min(360px,calc(100vw - 32px));display:grid;gap:8px;pointer-events:none}",
    ".fish-transfer{padding:13px 16px;border-radius:14px;background:#15253b;color:#f8fbff;box-shadow:0 6px 28px #07193440;font:14px/1.5 system-ui;letter-spacing:normal;text-align:left;min-width:0}",
    ".fish-transfer>div{display:flex;gap:12px;align-items:center;justify-content:space-between}.fish-transfer b{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}",
    ".fish-transfer span{font-variant-numeric:tabular-nums;color:#8fe9dc;white-space:nowrap}.fish-transfer footer{color:#c3d4e8;font:12px/1.5 system-ui;overflow-wrap:anywhere}",
    ".fish-transfer progress{display:block;accent-color:#53d8c5;height:8px;width:100%;border:0;border-radius:8px;overflow:hidden;margin:9px 0;background:#364960}",
    ".fish-transfer progress::-webkit-progress-bar{background:#364960}.fish-transfer progress::-webkit-progress-value{background:#53d8c5;border-radius:8px}",
    ".fish-transfer progress:indeterminate{background:linear-gradient(90deg,#364960 25%,#53d8c5 50%,#364960 75%) 0 0/200% 100%;animation:fishScan 1.4s linear infinite}",
    ".fish-transfer progress:indeterminate::-webkit-progress-bar{background:transparent}@keyframes fishScan{to{background-position:-200% 0}}@media(prefers-reduced-motion:reduce){.fish-transfer progress{animation:none!important}}"
  ].join("\n");
  document.head.append(style);
  const size=n=>n>=1048576?(n/1048576).toFixed(2)+" MiB":n>=1024?(n/1024).toFixed(1)+" KiB":n+" B";
  function start(title,initial="正在连接…"){
    const node=document.createElement("div");
    node.className="fish-transfer";
    node.innerHTML="<div><b></b><span></span></div><progress></progress><footer></footer>";
    node.querySelector("b").textContent=title;
    const bar=node.querySelector("progress"),label=node.querySelector("span"),detail=node.querySelector("footer");
    bar.setAttribute("aria-label",title);
    let closed=false;
    function mount(){
      const parent=document.querySelector("dialog[open]")||document.body;
      let stack=parent.querySelector(":scope > .fish-transfers");
      if(!stack){stack=document.createElement("div");stack.className="fish-transfers";parent.append(stack)}
      if(node.parentNode!==stack){
        const old=node.parentNode;stack.append(node);
        if(old&&!old.children.length)old.remove();
      }
    }
    function update(stage,{received=0,total=0,attempt=1}={}){
      if(closed)return;
      mount();
      if(total>0){
        bar.max=total;bar.value=Math.min(received,total);
        label.textContent=Math.floor(bar.value/total*100)+"%";
      }else{
        bar.removeAttribute("value");label.textContent="";
      }
      detail.textContent=stage+(attempt>1?" · 第 "+attempt+" 次尝试":"")+
        (total||received?"  ·  "+size(received)+(total?" / "+size(total):""):"");
    }
    update(initial);
    function close(message){
      if(closed)return;
      if(message){
        update(message);bar.max=1;bar.value=1;label.textContent="完成";
      }
      closed=true;
      const remove=()=>{const stack=node.parentNode;node.remove();if(stack&&!stack.children.length)stack.remove()};
      if(message)setTimeout(remove,1100);else remove();
    }
    return {update,close};
  }
  async function read(url,title,saving=false){
    const view=start(title);
    try{
      const token=new URLSearchParams(location.search).get("token")||localStorage.getItem("fishing.token")||"";
      const res=await fetch(url,{headers:{"X-Token":token},cache:"no-store"});
      if(!res.ok)throw Error(title+"失败（HTTP "+res.status+"）");
      const total=res.headers.get("Content-Encoding")?0:Number(res.headers.get("Content-Length"))||0;
      const reader=res.body?.getReader?.();
      let blob;
      if(reader){
        let received=0;
        const chunks=[];
        for(;;){
          const {done,value}=await reader.read();
          if(done)break;
          received+=value.byteLength;chunks.push(value);
          view.update("正在下载",{received,total});
        }
        blob=new Blob(chunks,{type:res.headers.get("Content-Type")||"application/octet-stream"});
      }else blob=await res.blob();
      const name=/filename="([^"]+)"/i.exec(res.headers.get("Content-Disposition")||"")?.[1];
      if(!saving)view.close("已接收 "+size(blob.size));
      return {blob,name};
    }finally{view.close()}
  }
  function save(blob,name){
    const view=start(name,"准备导出…");
    try{
      const a=document.createElement("a");
      a.href=URL.createObjectURL(blob);a.download=name;a.click();
      setTimeout(()=>URL.revokeObjectURL(a.href),30000);
      view.close("已交给浏览器保存 · "+size(blob.size));
    }finally{view.close()}
  }
  window.fishTransfers={start,read,save};
})();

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
  const stages={checking:"正在核对版本…",downloading:"正在下载更新包",verifying:"正在校验更新包…",waiting:"下载已校验，等待各账号收竿…",installing:"正在安装，完成后自动重启…"};
  async function follow(target){
    const view=window.fishTransfers.start("版本更新 "+target,stages.checking);
    const end=Date.now()+960000;
    let delay=150;
    try{
      while(Date.now()<end){
        await new Promise(resolve=>setTimeout(resolve,delay));
        let s;
        try{s=await api()}catch{view.update("服务连接中断，正在重连…");delay=2000;continue}
        if(s.current===target){location.reload();return}
        if(["failed","deferred","current","idle"].includes(s.state))throw Error(s.detail||"更新未生效，当前版本 "+s.current);
        view.update(stages[s.state]||"正在更新…",s.state==="downloading"||s.state==="verifying"?s.progress:undefined);
        delay=s.state==="downloading"?400:s.state==="waiting"?2000:900;
      }
      throw Error("等待超时，请刷新查看版本。");
    }finally{view.close()}
  }
  let busy = false;
  async function run(manual) {
    if (busy) return;
    busy = true;
    let visible = manual;
    if (button) { button.disabled=true; button.textContent='检测中…'; }
    try {
      const checking=manual?window.fishTransfers.start("检测版本","正在获取版本信息并校验签名…"):null;
      let d;
      try{d=await api(manual?"check":"refresh")}finally{checking?.close()}
      if(d.skipped){
        const s=d.state?await api():null;
        if(s&&((s.state==="checking"&&s.target)||["downloading","verifying","waiting","installing"].includes(s.state))){
          visible=true;await follow(s.target||s.detail);
        }else if(manual)await ask("正在更新","请稍后再试。");
        return;
      }
      if (status) status.textContent = '当前版本 ' + d.current;
      if (d.state !== 'available') {
        if (manual) await ask(d.state==='current'?'已是最新版本':'检测未完成', d.state==='current'?d.current:d.detail);
        return;
      }
      visible = true;
      if (!await ask('发现新版本 ' + d.detail,'当前版本 ' + d.current + '。是否下载更新？各账号收竿后将自动安装并重启服务。',true)) return;
      await api('install',d.detail);
      await follow(d.detail);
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
    ["钓鱼模式与体力","fishing_mode stamina_cost stamina_regen_seconds stamina_max invert_min_cast_stamina custom_cast_command custom_trigger_stamina custom_cast_cost custom_interval_seconds custom_wait_bite rotate_record_every rotate_harvest_cd_minutes weave_stamina_cost weave_harvest_cd_minutes starhole_charm_rotate starhole_charm_invert starhole_return_stamina"],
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
    for(const [toggle,dependent] of [["qq_media_cleanup_delete_nt_data","qq_media_cleanup_keep_hours qq_media_cleanup_pic qq_media_cleanup_emoji qq_media_cleanup_video qq_media_cleanup_ptt qq_media_cleanup_log"]]){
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
      const managed=data.managed_items||[];
      rows.closest("details").hidden=target==="*"?managed.length>0:managed.includes(target);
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
      e.preventDefault();e.stopPropagation();
      if(select.value==="full"){
        download.disabled=true;
        try{
          const {blob,name}=await window.fishTransfers.read("/api/export","完整日志",true);
          window.fishTransfers.save(blob,name||"logs.txt");
        }catch(err){alert(err.message)}finally{download.disabled=false}
        return;
      }
      if(!data)await load();
      if(!data)return;
      const routes=Object.entries(data.accounts).filter(([id])=>!user.value||user.value===id)
        .map(([id,acc])=>id+" "+JSON.stringify(acc.receiver)).join("\n");
      window.fishTransfers.save(new Blob([events(),"\n\n群消息接收与延迟\n",routes],{type:"text/plain;charset=utf-8"}),"diagnostics.txt");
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
  modeButton.type="button";modeButton.className="btn";modeButton.textContent="道具管理";
  modeButton.onclick=()=>{
    const token=new URLSearchParams(location.search).get("token")||localStorage.getItem("fishing.token")||"";
    window.ItemListUI?.open({token,uin:scope.value==="*"?(window.FD?.S?.uin||Object.keys(data.accounts)[0]||""):scope.value,scope:scope.value==="*"?"default":"account",
      toast:msg=>note.textContent=msg,onSaved:()=>window.FD?.refreshStatus()});
  };
  rows.closest("details").before(modeButton);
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

/* Default console: reuse the platform's account actions and status polling. */
(() => {
  if (location.pathname?.startsWith("/custom/") || !document.body.classList?.contains("ui-12")) return;
  const q=(s,r=document)=>r.querySelector(s);
  const view=q('[data-view="overview"]'), head=q(".main > .pagehead"), nav=q("aside.nav");
  if (!view || !head || !nav || !window.FD || q("#lake529")) return;
  const tabs=q('[data-list="account_tabs"]',view), events=q('[data-list="events"]',view);
  const send=q('details.wide',view), dry=q('[data-dry-toggle]',view), run=q('[data-run-toggle]',view);
  if(!tabs || !events || !send || !dry || !run) return;
  const icons={
    bag:'M5 9h14l2 12H3L5 9ZM8 11V7a4 4 0 0 1 8 0v4M9 15h6',
    record:'M7 4H5a1 1 0 0 0-1 1v15a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1V5a1 1 0 0 0-1-1h-2M8 3h8v4H8zM8 12h8m-8 4h5',
    signin:'M4 5h16v16H4zM8 3v4m8-4v4M4 10h16M9 15l2 2 4-4',
    cast:'M3 21 17 4l4 12M4 16l4 3M21 16a2 2 0 1 1-4 0',
    reel:'M13 7v8a5 5 0 1 1-10 0v-3l3 3M16 4a3 3 0 1 1-6 0 3 3 0 1 1 6 0M17 21h5m-5-5h5',
    edit_account:'M4 6h10m4 0h2M4 12h2m4 0h10M4 18h9m4 0h3M14 4h4v4h-4zM6 10h4v4H6zM13 16h4v4h-4z',
    refresh:'M21 4v6h-6M3 20v-6h6M20 9A8 8 0 0 0 6 6m-2 9a8 8 0 0 0 14 3',
    moon:'M21 14A9 9 0 0 1 10 3a9 9 0 1 0 11 11Z',
    fish:'M3 12Q10 1 18 10l4-3v10l-4-3Q10 23 3 12ZM8 11h.4M13 7l-2-3 5 2'
  };
  const icon=k=>'<svg viewBox="0 0 24 24" aria-hidden="true"><path d="'+icons[k]+'"/></svg>';
  const scene='<svg class="lake-scene" viewBox="0 0 480 190" preserveAspectRatio="xMaxYMax slice" aria-hidden="true">'+
    '<defs><linearGradient id="lake-water" x2="0" y2="1"><stop stop-color="#86cfc6"/><stop offset="1" stop-color="#439ba8"/></linearGradient><g id="lake-fir"><path d="M0 0l-5 12h2l-5 10h3l-6 11h22L5 22h3L3 12h2Z"/></g></defs>'+
    '<circle cx="358" cy="64" r="32" fill="#ffd48d"/><path fill="#a8d7d3" d="M0 120V72L105 43 207 93 288 54 386 107 480 38V130Z"/>'+
    '<path fill="#76b9bb" d="M0 120V53L114 64 207 88 239 86 324 118 416 64 480 45V130Z"/>'+
    '<path fill="#418e98" d="M0 98l150-17 110 25 52 14H0zm346 22 92-41 42-9v52z"/>'+
    '<g fill="#246977">'+[401,418,425,441,452,471,479].map((x,i)=>'<use href="#lake-fir" transform="translate('+x+' '+(90-i*6-(i%2)*9)+') scale('+(1+i*.14)+')"/>').join('')+'</g>'+
    '<path fill="#246977" d="M365 120q84-35 115-31v34Z"/><path fill="url(#lake-water)" d="M0 118h480v72H0z"/>'+
    '<path stroke="#f3f7dc" stroke-width="2" stroke-linecap="round" opacity=".75" d="M319 121h58m-38 5h22m-38 7h52m-18 6h35m-151-9h31m128 24h45m-30 13h19m-202 7h44"/>'+
    '<g fill="none" stroke="#205966" stroke-width="2" stroke-linecap="round"><path d="M272 39q7-2 10 4 3-7 11-7m8-13q4-1 7 3 2-5 7-5"/></g>'+
    '<g fill="none" stroke="#dcfff7" stroke-width="1.7"><ellipse cx="330" cy="158" rx="35" ry="5" opacity=".6"/><ellipse cx="330" cy="157" rx="21" ry="3"/></g>'+
    '<g transform="rotate(13 330 153)"><path stroke="#183e53" stroke-width="3" d="M330 154v-29"/><rect x="323" y="137" width="14" height="21" rx="7" fill="#ff7044"/><path stroke="white" stroke-width="5" d="M323 148h14"/></g></svg>';
  const css=document.createElement('style');
  css.textContent=`body.lake-ui{--mica:#f2f6fa;--ink:#162e44;--sub:#576e81;--accent:#007a75;--accent-fill:#dbf3ef;--accent-light:#026f6c;--line:#dfe8ef;--layer:#f5f8fb;--r:15px;--shadow:0 3px 9px #122e4905;--bay:#e0f5f1;--nav:#102b41;--fd-accent-ink:white;display:flex;min-width:0;background:var(--mica);font-family:"Segoe UI","Microsoft YaHei UI","Microsoft YaHei",sans-serif}
:root[data-theme=dark] .lake-ui{--mica:#0f1c29;--card:#192d3d;--ink:#ecf5fb;--sub:#aac1d2;--line:#2e4657;--layer:#203748;--accent:#65dfd4;--accent-fill:#174b4d;--accent-light:#02756e;--bay:#153d46;--nav:#0c202f}
.lake-ui .main{flex:1 1 0;width:auto;max-width:none;min-width:0;padding:22px clamp(18px,2.4vw,48px) 30px}
.lake-ui .main>.pagehead{margin-bottom:20px;flex-wrap:nowrap}
.lake-ui .pagehead .lake-title{font-weight:700;line-height:1.4;font-size:25px;white-space:nowrap;letter-spacing:.02em;margin-right:auto}
.lake-ui .view>.pagehead>h1:first-child{display:none}
.lake-ui .view>.pagehead:has(>h1:only-child){display:none}
.lake-ui .main>.pagehead .meta{font-size:12px;line-height:1.55}
.lake-ui .nav{width:clamp(172px,15vw,228px);padding:22px 14px;gap:7px;background:var(--nav);border:0;overflow:auto}
.lake-ui .nav .brand{color:#fff;font:bold 19px/1.3 "Segoe UI",sans-serif;letter-spacing:.02em;padding:4px 10px 24px}
.lake-ui .nav .brand svg,.lake-ui .togglebtn svg,.lake-tool svg{fill:none;stroke:currentColor;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round;width:19px;height:19px}
.lake-ui .nav .brand svg{width:33px;height:33px;padding:4px;border-radius:11px;background:#44d5bd;color:#10364b;transform:rotate(-9deg)}
.lake-ui .nav a{color:#c1d1de;padding:12px 16px;border-radius:10px;gap:15px;font-size:15px}
.lake-ui .nav a:hover{background:#ffffff0c}
.lake-ui .nav a.active{background:#204759;color:#7ce7d3}
.lake-ui .nav a.active:before{background:#51d2bf;height:21px;border-radius:2px;left:0}
.lake-ui .nav .foot{color:#9bb4c8}
.lake-ui .togglebtn{display:grid;place-items:center;border-radius:10px;padding:9px}
.lake-ui .btn{border-radius:9px;min-height:36px;font-weight:600;font-size:13px;line-height:1.4;padding:8px 14px}
.lake-ui .btn.primary{background:var(--accent-light);color:white;border-color:transparent}
.lake-ui .btn:disabled,.lake-ui button:disabled{cursor:not-allowed;opacity:.52}
.lake-ui :is(button,a,summary,select):focus-visible{outline:3px solid #2bada8;outline-offset:2px}
.lake-ui .view,.lake-ui .grid,.lake-ui .card,.lake-ui .fd-field,.lake-ui [data-settings-panel]{min-width:0;max-width:100%}
.lake-ui [data-view=accounts] .grid[data-list=accounts]{grid-template-columns:repeat(auto-fit,minmax(min(395px,100%),1fr));align-items:stretch}
.lake-ui .fd-account-title,.lake-ui .pagehead,.lake-ui .li{overflow-wrap:anywhere}
.lake-ui .view:not([data-view=overview]) .card{border-radius:13px}
#lake529{--gap:clamp(12px,1.3vw,24px);--pad:clamp(16px,1.55vw,28px);font-variant-numeric:tabular-nums}
.lake-deck{display:grid;gap:var(--gap);grid-template-columns:minmax(0,1.25fr) minmax(0,1fr);align-items:stretch}
#lake529 :is(article,details),.lake-steps li,.lake-load{background:var(--card);border:1px solid var(--line);border-radius:var(--r);box-shadow:var(--shadow);min-width:0;padding:var(--pad);margin:0}
#lake529 .lake-focus{display:flex;flex-direction:column;overflow:hidden;padding:0}
.lake-bay,#lake529 .lake-welcome{position:relative;isolation:isolate;padding:var(--pad);background:var(--bay);overflow:hidden}
.lake-bay{flex:auto}
.lake-art{position:absolute;inset:0;z-index:-1;pointer-events:none}
.lake-art:after{content:"";position:absolute;inset:0;background:linear-gradient(90deg,var(--bay) 0%,var(--bay) 37%,transparent 79%)}
.lake-scene{width:100%;height:100%;display:block}
:root[data-theme=dark] .lake-art svg{opacity:.64}
.lake-identity,.lake-row,.lake-who{display:flex;align-items:center;gap:10px;min-width:0}
.lake-identity strong{font-size:23px;line-height:1.4;max-width:56%;overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
.lake-mode{font-size:12px;color:var(--sub);margin-top:3px}
.lake-pill,.lake-state{display:inline-flex;align-items:center;gap:6px;font-weight:600;font-size:12px;color:var(--signal,var(--accent))}
.lake-pill{border-radius:18px;padding:4px 10px;background:var(--card)}
.lake-pill:before,.lake-state:before{content:"";width:7px;height:7px;background:currentColor;border-radius:50%}
.lake-ui [data-tone=off]{--signal:#b65635}
.lake-ui [data-tone=pause]{--signal:var(--sub)}
.lake-ui [data-tone=bite]{--signal:#2766b9}
.lake-ui [data-tone=sim]{--signal:#7951bc}
:root[data-theme=dark] .lake-ui [data-tone=off]{--signal:#ffae89}
:root[data-theme=dark] .lake-ui [data-tone=bite]{--signal:#93c3ff}
:root[data-theme=dark] .lake-ui [data-tone=sim]{--signal:#d3b0ff}
#lakeHint{font-size:14px;line-height:1.65;margin:14px 0;max-width:64%;text-wrap:pretty}
.lake-power{width:47%;max-width:340px;font-size:13px;color:var(--sub)}
.lake-power b{color:var(--ink);font-size:17px;margin-left:6px}
.lake-bar{margin-top:5px;background:color-mix(in srgb,var(--ink) 11%,transparent);height:7px;border-radius:10px;overflow:hidden}
.lake-bar i{display:block;height:100%;background:linear-gradient(90deg,#07857f,#22b7a3);border-radius:10px}
.lake-metrics{display:grid;grid-template-columns:1.1fr 1fr 1fr;padding:16px 0;color:var(--sub);font-size:13px}
.lake-metrics div{padding:0 var(--pad);min-width:0}
.lake-metrics div+div{border-left:1px solid var(--line)}
.lake-metrics b{display:block;color:var(--ink);font-size:clamp(18px,1.5vw,26px);line-height:1.5;overflow-wrap:anywhere}
.lake-metrics div:last-child b{color:var(--accent)}
.lake-row{margin-bottom:14px;flex-wrap:wrap}
#lake529 h2{margin:0 auto 0 0;font-size:17px}
.lake-row small{font-size:12px;color:var(--sub);font-weight:400;margin-left:7px}
.lake-actions{display:flex;flex-direction:column}
.lake-tools{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;flex:auto}
.lake-tool,.lake-link,.lake-person{appearance:none;color:var(--ink);border:0;cursor:pointer;background:none;font:inherit}
.lake-tool{display:flex;align-items:center;flex-direction:column;justify-content:center;gap:7px;background:var(--layer);padding:12px 3px;border-radius:11px;font-size:13px;font-weight:600;min-height:70px}
.lake-tool svg{color:var(--accent);width:22px;height:22px}
.lake-tool:nth-child(n+4) svg{color:#457dba}
.lake-tool:not(:disabled):hover,.lake-person:hover{background:var(--accent-fill)}
.lake-footnote,.lake-quiet{font-size:12px;color:var(--sub);margin-top:14px;overflow-wrap:anywhere}
.lake-link{font-size:13px;color:var(--accent);font-weight:600;padding:4px 0}
.lake-link:hover{text-decoration:underline}
.lake-columns,.lake-person{display:grid;grid-template-columns:1.35fr 1fr 1fr 1fr;gap:6px;align-items:center;padding:9px 11px;font-size:13px;width:100%;text-align:left}
.lake-columns{font-size:12px;color:var(--sub);background:var(--layer);border-radius:8px}
.lake-person{border-radius:9px;min-height:49px;margin-top:3px}
.lake-person[aria-pressed=true]{background:var(--accent-fill);box-shadow:inset 3px 0 var(--accent)}
.lake-person b{font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.lake-columns span:last-child,.lake-profit{text-align:right;overflow-wrap:anywhere}
.lake-who i{display:grid;place-items:center;font-size:12px;background:var(--layer);color:var(--signal,var(--accent));border:1px solid var(--line);width:28px;height:28px;flex:none;font-style:normal;border-radius:50%}
.lake-ui #lake529 [data-list=account_tabs]{display:block;max-height:340px;overflow:auto}
.lake-ui #lake529 [data-list=events]{max-height:360px;overflow:auto}
.lake-ui #lake529 [data-list=events] .li{display:grid;grid-template-columns:auto 1fr;align-items:baseline;padding:12px 0;gap:12px;line-height:1.6}
.lake-ui #lake529 [data-list=events] .k{font-size:12px;color:var(--sub)}
.lake-ui #lake529 [data-list=events] .v{font-size:13px;text-align:left;margin:0;color:var(--ink);white-space:normal;overflow-wrap:anywhere}
#lake529 details{align-self:start;padding:10px var(--pad)}
#lake529 summary{cursor:pointer;font-weight:600;font-size:14px}
.lake-more .acts{margin:8px 0 14px}
.lake-help{grid-column:1/-1;background:var(--accent-fill);padding:12px 16px;border-radius:10px;line-height:1.7}
#lake529 .lake-welcome{padding:clamp(22px,4vw,68px)}
.lake-welcome>span{font-weight:600;color:var(--accent)}
#lake529 .lake-welcome h2{font-size:clamp(22px,2.4vw,36px);margin:10px 0}
.lake-welcome p{max-width:58%;margin:0 0 22px}
.lake-steps{list-style:none;counter-reset:step;display:grid;grid-template-columns:repeat(3,1fr);margin:var(--gap) 0;padding:0;gap:var(--gap)}
.lake-steps li{counter-increment:step;font-size:14px;color:var(--sub);line-height:1.7}
.lake-steps li:before{content:counter(step);display:grid;place-items:center;color:var(--accent);background:var(--accent-fill);border-radius:50%;font-weight:700;width:30px;height:30px}
.lake-steps b{display:block;color:var(--ink);margin:12px 0 4px;font-size:16px}
@media(min-width:981px) and (max-width:1140px){
.lake-ui .nav{width:140px;padding-inline:10px}.lake-ui .nav .brand{font-size:15px;padding-inline:4px}
.lake-who i{display:none}.lake-columns,.lake-person{padding-inline:6px}
}
@media(max-width:980px){
body.lake-ui{flex-direction:column}
.lake-ui .nav{position:sticky;top:0;z-index:10;display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:4px;width:100%;min-height:0;height:auto;padding:7px;flex-shrink:0}
.lake-ui .nav .brand,.lake-ui .nav .foot,.lake-ui .nav a.active:before{display:none}
.lake-ui .nav a{justify-content:center;padding:8px 2px;font-size:14px;flex-direction:row;gap:6px}
.lake-ui .main{flex:auto;width:100%;padding:15px 14px 24px}
.lake-ui .main>.pagehead{margin-bottom:14px}
.lake-ui .pagehead .lake-title{font-size:21px}
}
@media(max-width:840px){
.lake-deck,.lake-steps{grid-template-columns:minmax(0,1fr)}
.lake-tools{grid-template-columns:repeat(6,minmax(0,1fr))}
.lake-steps li:before{float:left;margin-right:12px}
.lake-steps b{margin:0 0 4px}
}
@media(max-width:600px){
.lake-ui .main{padding:12px 10px 26px}
.lake-ui .nav a{font-size:13px}
.lake-ui .main>.pagehead{gap:7px}
.lake-ui .main>.pagehead .meta{font-size:11px}
.lake-ui .togglebtn{padding:7px}
.lake-tools{grid-template-columns:repeat(3,minmax(0,1fr));gap:7px}
.lake-tool{min-height:48px;flex-direction:row;padding:9px 2px;gap:5px}
.lake-tool svg{width:17px;height:17px}
#lake529{--pad:14px;--gap:10px}
.lake-identity strong{font-size:21px}
.lake-metrics div{padding:0 10px}
.lake-metrics b{font-size:16px}
.lake-metrics{font-size:12px;padding:12px 0}
#lakeHint{max-width:68%;font-size:13px;margin:10px 0}
.lake-art:after{background:linear-gradient(90deg,var(--bay) 0%,var(--bay) 44%,transparent 85%)}
.lake-scene{width:125%;margin-left:-25%}
.lake-columns,.lake-person{padding:7px;grid-template-columns:1.25fr 1fr 1fr .9fr;font-size:12px}
.lake-who i{display:none}
.lake-row{margin-bottom:10px}
#lake529 .lake-welcome h2{max-width:68%}
.lake-ui .main>.pagehead .meta br{display:block}
}
@media(max-width:380px){
.lake-columns,.lake-person{grid-template-columns:1.3fr 1fr 1fr}
.lake-columns span:last-child,.lake-profit{display:none}
.lake-tool{font-size:12px;gap:2px}.lake-tool svg{width:15px;height:15px}
.lake-ui .main>.pagehead .meta{display:none}
.lake-metrics b{font-size:14px}
}

.lake-ui .lake-picker{display:none}
.lake-ui .lake-deck>.lake-send:not([open]){grid-column:auto}
#lake529 .lake-guide{padding:0;border:0;box-shadow:none}
#lake529 .lake-guide summary{color:var(--accent);font-size:13px}
.lake-guide ol{padding-left:20px;color:var(--sub)}
.lake-guide li{margin-bottom:6px}
.lake-ui .lake-deck>.lake-more[open],.lake-ui .lake-deck>.lake-send[open]{grid-column:1/-1}
.lake-ui .lake-deck:has(>.lake-more[open])>.lake-send{grid-column:1/-1}
.lake-ui .lake-deck:has(>.lake-send[open])>.lake-more{grid-column:1/-1}
.lake-ui .lake-deck .lake-send summary small{font-weight:400;color:var(--sub);margin-left:6px}
.lake-ui .lake-identity,.lake-ui .lake-row,.lake-ui .lake-tools{min-width:0}
.lake-ui .lake-level{white-space:nowrap}
.lake-ui .lake-welcome .lake-art{left:10%}
.lake-ui .lake-bay .lake-art{left:7%}
.lake-ui .nav a.active:before{top:50%}
.lake-ui .lake-fleet,.lake-ui .lake-log{overflow:hidden}
.lake-ui #lake529 :is([data-list=account_tabs],[data-list=events]){scrollbar-width:thin;scrollbar-color:var(--line) transparent}
.lake-ui #lake529 :is([data-list=account_tabs],[data-list=events])::-webkit-scrollbar{display:block;width:6px}
.lake-ui #lake529 :is([data-list=account_tabs],[data-list=events])::-webkit-scrollbar-thumb{background:var(--line);border-radius:8px}
@media(min-width:841px){
  .lake-ui .lake-small .lake-log{grid-column:2;grid-row:2/5}
  .lake-ui .lake-small .lake-fleet,.lake-ui .lake-small>.lake-more,.lake-ui .lake-small>.lake-send{grid-column:1!important;align-self:start}
  .lake-ui .lake-small [data-list=events]{max-height:248px!important}
  .lake-ui .lake-small .lake-log.lake-idle{align-self:start}
  .lake-ui .lake-small:has(.lake-more[open],.lake-send[open]) .lake-log{grid-row:2/3;align-self:start}
  .lake-ui .lake-small:has(.lake-more[open],.lake-send[open])>details{grid-column:1/-1!important}
}
@media(max-width:840px){
 .lake-ui .lake-picker:not([hidden]){display:block;min-width:0;max-width:37%;margin-left:auto;border:1px solid var(--line);border-radius:8px;background:var(--card);color:var(--ink);font:inherit;font-size:12px;padding:7px}
 .lake-ui .lake-identity strong{max-width:38%}
 .lake-ui .lake-picker:not([hidden]){width:92px}
 .lake-identity{gap:6px}
 .lake-ui .lake-level{white-space:normal}
}
@media(max-width:600px){
 .lake-ui .lake-bay .lake-art,.lake-ui .lake-welcome .lake-art{left:0}
 .lake-ui .lake-scene{margin-left:0;width:100%}
 .lake-ui .lake-art:after{background:linear-gradient(90deg,var(--bay) 0%,var(--bay) 45%,transparent 83%)}
 .lake-ui .lake-welcome .lake-art:after{background:linear-gradient(90deg,var(--bay) 0%,var(--bay) 48%,transparent 105%)}
 .lake-ui .lake-welcome .lake-scene{position:absolute;right:-22%;width:123%;bottom:0}
 .lake-ui .lake-bay .lake-scene{position:absolute;right:-4%;bottom:0}
}

.lake-ui .lake-send .fd-account-form{grid-template-columns:repeat(auto-fit,minmax(min(170px,100%),1fr))!important}
.lake-ui .lake-send :is(.fd-field,[data-send],label,.acts){min-width:0;max-width:100%;overflow-wrap:anywhere}
.lake-ui .lake-send [data-send=uins] label span{max-width:100%;white-space:normal;overflow-wrap:anywhere}
.lake-ui .lake-send [data-send=uins] label{flex-wrap:wrap}
.lake-ui .fd-modal .lake-help{font-size:13px}
.lake-ui .fd-modal .fd-hint{grid-column:1/-1}
@media(max-width:380px){.lake-ui .lake-send .fd-account-form{display:flex;flex-direction:column}.lake-ui .lake-send [data-send=uins] label{white-space:normal!important}}
`;
  document.head.append(css);
  document.body.classList.add("lake-ui");
  const brand=q(".brand",nav);
  if(brand)brand.innerHTML=icon('fish')+'<span>FishMeow</span>';
  const theme=q('[data-theme-toggle]',head);
  if(theme){
    theme.innerHTML=icon("moon");theme.title="切换浅色 / 深色";theme.setAttribute("aria-label",theme.title);
  }
  const title=q("h1",head);
  title.className="lake-title";
  const refresh=document.createElement('button');
  refresh.type="button";refresh.innerHTML=icon("refresh");refresh.className="togglebtn";
  refresh.title="刷新账号状态";refresh.setAttribute("aria-label",refresh.title);
  refresh.onclick=async()=>{refresh.disabled=true;try{await FD.refreshStatus(true);}finally{refresh.disabled=false;}};
  theme?.before(refresh);
  const routes=[...nav.querySelectorAll("[data-view-link]")];
  function showTitle(){
    const active=routes.find(a=>a.classList.contains('active')||a.classList.contains('on'));
    title.textContent=active?.dataset.viewLink==="overview"?"钓鱼总览":active?.textContent.trim()||"钓鱼总览";
  }
  new MutationObserver(showTitle).observe(nav,{subtree:true,attributes:true,attributeFilter:['class']});
  showTitle();
  const root=document.createElement("div");
  root.id="lake529";
  root.innerHTML='<article class="lake-welcome" hidden><div class="lake-art">'+scene.replaceAll("lake-water","welcome-water").replaceAll("lake-fir","welcome-fir")+'</div><span>快速开始</span><h2>连接你的第一个账号</h2><p>准备好 QQ 号、钓鱼群号和游戏机器人的 QQ 号。</p><button class="btn primary" type="button" data-act="add_account">＋ 添加账号</button></article>'+
    '<ol class="lake-steps" hidden><li><b>添加 QQ 号</b>首次使用可保留默认登录方式。</li><li><b>登录并确认在线</b>在「账号」中打开登录页面，用手机 QQ 扫码确认。</li><li><b>检查钓鱼设置</b>确认群号和机器人 QQ，检查模拟运行开关，再开启自动钓鱼。</li></ol>'+
    '<div class="lake-load" role="status">正在读取账号…</div>'+
    '<div class="lake-deck" hidden><article class="lake-focus"><div class="lake-bay"><div class="lake-art">'+scene+'</div>'+
    '<div class="lake-identity"><strong></strong><span class="lake-pill"></span></div><div class="lake-mode"><span data-bind="selectedUin"></span> · <span data-bind="modeText"></span></div>'+
    '<p id="lakeHint"></p><div class="lake-power"><div>体力 <b data-bind="stamina"></b> / <span data-bind="staminaMax"></span></div><div class="lake-bar"><i></i></div></div></div>'+
    '<div class="lake-metrics"><div>下次抛竿<b id="lakeNext"></b></div><div>今日抛竿<b data-bind="todayCasts"></b></div><div>今日收益<b data-bind="todayIncome"></b></div></div></article>'+
    '<article class="lake-actions"><div class="lake-row"><h2>快捷操作</h2></div><div class="lake-tools"></div><div class="lake-footnote"></div></article>'+
    '<article class="lake-fleet"><div class="lake-row"><h2>我的账号 <small></small></h2><button class="lake-link" data-act="add_account" type="button">＋ 添加账号</button></div>'+
    '<div class="lake-columns"><span>点击切换账号</span><span>状态</span><span>体力</span><span>今日收益</span></div></article>'+
    '<article class="lake-log"><div class="lake-row"><h2>最近动态</h2><button class="lake-link" type="button">全部日志 →</button></div><p class="lake-quiet">暂时没有动态。开始钓鱼后，这里会显示当前账号的记录。</p></article>'+
    '<details class="card lake-more"><summary>更多操作与账号详情</summary><div class="acts"></div><div class="li">模拟运行<span class="v" data-bind="dryText"></span></div><div class="li">总抛竿数<span class="v" data-bind="recordCasts"></span></div><div class="li">丰收冷却<span class="v" data-bind="harvestCd"></span></div><div class="li">今日献祭<span class="v"><span data-bind="offeringToday"></span> 次 · <span data-bind="offeringGroups"></span> 群</span></div><div class="li">持续道具<span class="v" data-bind="persistent"></span></div></details></div>';
  const find=s=>q(s,root);
  const deck=find(".lake-deck"), fleet=find(".lake-fleet"), actions=find(".lake-actions"), tools=find(".lake-tools");
  const action=(key,label)=>{
    const btn=q('[data-act="'+key+'"]',view)||document.createElement('button');
    btn.type='button';btn.dataset.act=key;btn.textContent=label;
    return btn;
  };
  const manual=[];
  for(const [k,label] of [['bag','查背包'],['record','查记录'],['signin','签到'],['cast','抛竿'],['reel','收竿'],['edit_account','账号设置']]){
    const b=action(k,label);
    b.className="lake-tool";b.innerHTML=icon(k)+'<span>'+label+'</span>';tools.append(b);
    if(k!=="edit_account")manual.push(b);
  }
  const login=action("login_account","去登录");
  login.className='btn primary';
  find('.lake-actions .lake-row').append(run,login);
  const items=action('item_list','道具设置');items.className="btn";
  find('.lake-more .acts').append(items,dry,action('offering','发送祭品统计'));
  find('.lake-log .lake-link').onclick=()=>q('[data-view-link="logs"]',nav)?.click();
  tabs.removeAttribute('style');
  fleet.append(tabs);
  find('.lake-log').append(events);
  send.classList.add('lake-send');
  deck.append(send);
  const picker=document.createElement("select");
  picker.className="lake-picker";picker.setAttribute("aria-label","切换当前账号");
  picker.onchange=()=>{
    const btn=[...tabs.querySelectorAll("[data-item-rendered]")].find(b=>b.dataset.uin===picker.value);
    btn?.click();
    picker.value="";
  };
  find(".lake-identity").append(picker);
  const help=document.createElement("details");
  help.className="lake-guide";
  help.innerHTML='<summary>第一次使用？查看操作说明</summary><ol><li>在「账号」中添加 QQ 号并登录，确认显示在线。</li><li>打开「账号设置」，核对群号和游戏机器人 QQ。群 A 需要 @ 机器人，群 B 不需要。</li><li>想先试运行，可在「更多操作」开启模拟运行。准备好后关闭模拟，再开启钓鱼。</li><li>自动钓鱼时无需手动抛竿或收竿。切换账号后，快捷操作也会跟着切换。</li></ol>';
  const more=find('.lake-more');
  more.append(help);
  const field=q('[data-bind="selectedUin"]',root);
  const log=find('.lake-log');
  let lastOptions="";
  const update=(el,text)=>{if(el.textContent!==text)el.textContent=text;};
  view.replaceChildren(root);
  const state=a=>!a.hub_connected?'未连接':!a.enabled?'已暂停':a.dry_run?'模拟运行':
    a.shade_hold?.until>FD.S.status.now?'等幽影':a.phase==='wait_bite'?'等咬钩':a.phase==='cooldown'?'等待抛竿':a.phase==='stopped'?'已暂停':'已开启';
  const tone=a=>!a.hub_connected?'off':!a.enabled||a.phase==='stopped'?'pause':a.dry_run?'sim':a.phase==='wait_bite'?'bite':'on';
  const label=a=>String(a.display_name||a.nickname||a.uin);
  const num=v=>v==null?'—':Number(v).toLocaleString("zh-CN");
  const power=a=>a.stamina_now??a.stamina;
  const next=find('#lakeNext');
  let expiry=0;
  function clock(){
    const sec=Math.max(0,Math.ceil((expiry-Date.now())/1000));
    if(expiry)next.textContent=sec?[Math.floor(sec/3600),Math.floor(sec/60)%60,sec%60].map(n=>String(n).padStart(2,"0")).join(":"):"等待调度";
  }
  setInterval(()=>{if(!document.hidden&&!view.hidden&&expiry)clock();},1000);
  function paint(){
    const s=FD.S.status;
    const people=s?.accounts||[], a=people.find(x=>String(x.uin)===String(FD.S.uin))||people[0];
    const ready=!!s&&FD.S.online;
    const empty=ready&&!a;
    find('.lake-welcome').hidden=find('.lake-steps').hidden=!empty;
    find('.lake-load').hidden=ready;
    find('.lake-load').textContent=q('#fd-offline-banner')&&!FD.S.online?'无法连接控制台，正在重试。请确认程序已启动。':'正在读取账号…';
    deck.hidden=!a||!ready;
    if(deck.hidden){expiry=0;return;}
    const status=state(a), current=String(a.uin);
    deck.classList.toggle("lake-small",people.length<=2);
    const options=JSON.stringify(people.map(x=>[label(x),String(x.uin)]));
    if(options!==lastOptions){
      const hint=new Option("切换账号","");
      hint.disabled=true;
      picker.replaceChildren(hint,...people.map(x=>new Option(label(x)+" · "+x.uin,String(x.uin))));
      picker.value="";
      lastOptions=options;
    }
    picker.hidden=people.length<2;
    picker.title="当前账号 "+label(a);
    update(find('.lake-columns span'),people.length>1?"点击切换账号":"当前账号");
    update(field,current);
    run.dataset.act=a.enabled?"disable":"enable";
    dry.dataset.act=a.dry_run?"dry_off":"dry_on";
    update(dry,a.dry_run?"关闭模拟运行":"开启模拟运行");
    const cfg=FD.S.config?.accounts?.find?.(x=>String(x.uin)===current);
    const missing=(a.group_a!==undefined&&!a.group_a&&!a.group_b&&!cfg?.group_a&&!cfg?.group_b)||
      (a.game_bot!==undefined&&!a.game_bot&&!cfg?.game_bot_qq);
    const waiting=a.phase==='wait_bite';
    const stopPhase=a.phase==='stopped';
    const message=!a.hub_connected?'请先登录，确认账号已连接。':missing?'打开「账号设置」，补全钓鱼群和机器人 QQ。':
      !a.enabled?'已暂停自动钓鱼，点击「开启钓鱼」继续。':a.dry_run?'模拟运行中，不发送真实指令。可在更多操作中关闭。':
      stopPhase?'当前任务已停止，请查看最近动态或检查账号设置。':status==='等幽影'?'正在等待幽影结算，暂时不发指令。':waiting?'已抛竿，咬钩后会自动收竿。':
      a.phase==='cooldown'?'正在等下一竿，满足条件后会自动抛竿。':'自动钓鱼已开启，请留意最近动态。';
    find('.lake-identity strong').textContent=label(a);
    const pill=find('.lake-pill');pill.textContent=status;pill.dataset.tone=tone(a);
    find('#lakeHint').textContent=message;
    find('.lake-bar i').style.width=Math.max(0,Math.min(100,100*(power(a)||0)/(a.stamina_max||Infinity)))+'%';
    expiry=0;
    if(stopPhase||!a.enabled||!a.hub_connected||waiting||!a.next_cast_at)next.textContent=waiting&&a.enabled&&a.hub_connected?'收竿后':'—';
    else {expiry=Date.now()+1000*(a.next_cast_at-s.now);clock();}
    run.hidden=!a.hub_connected&&!a.enabled;
    run.disabled=false;
    run.title=missing?"请先核对钓鱼群和机器人 QQ":"";
    run.textContent=a.enabled?'暂停钓鱼':'开启钓鱼';
    run.classList.toggle('primary',!a.enabled);
    login.hidden=!!a.hub_connected;
    for(const b of [...manual,items,login,run,dry,find('[data-act="edit_account"]')])b.dataset.uin=current;
    for(const b of manual)b.disabled=!a.hub_connected;
    find('.lake-footnote').textContent=!a.hub_connected?'登录后即可使用手动指令。':a.dry_run?'当前为模拟运行，不会发到群里。':'操作对象为 '+label(a)+'，手动指令会发到群里。';
    find('.lake-fleet small').textContent=people.filter(x=>x.hub_connected).length+' / '+people.length+' 在线';
    find('.lake-quiet').hidden=!!a.history?.length;
    log.classList.toggle('lake-idle',!a.history?.length);
    root.dataset.current=current;
    for(const row of tabs.querySelectorAll('[data-item-rendered]')){
      const x=people[Number(row.dataset.index)];
      if(!x||row.dataset.uin!==String(x.uin))continue;
      if(!row.classList.contains('lake-person')){
        row.className='lake-person';
        row.innerHTML='<span class="lake-who"><i></i><b></b></span><span class="lake-state"></span><span class="lake-level"></span><span class="lake-profit"></span>';
      }
      row.setAttribute('aria-pressed',String(current===String(x.uin)));
      row.dataset.tone=tone(x);
      q("b",row).textContent=label(x);q("i",row).textContent=Array.from(label(x))[0];
      q('.lake-state',row).textContent=state(x);
      q('.lake-level',row).textContent=power(x)==null?'—':Math.floor(power(x))+' / '+(x.stamina_max||'—');
      q('.lake-profit',row).textContent=num(x.daily?.income);
    }
  }
  // Keep actions tied to the visible selection even during a status refresh.
  actions.addEventListener("click",e=>{
    const b=e.target.closest("button[data-act]");
    if(!b)return;
    if(!FD.S.online||String(FD.S.uin)!==root.dataset.current){
      e.stopPropagation();FD.toast("账号状态已变化，请确认后再操作");return;
    }
    if(b.dataset.act==="cast" && FD.S.status.accounts.some(x=>String(x.uin)===root.dataset.current&&x.phase==="wait_bite")){
      if(!confirm("当前账号正在等咬钩，再次抛竿可能打断本轮。仍要发送吗？"))e.stopPropagation();
    }
  });
  const watcher=new MutationObserver(paint);
  watcher.observe(tabs,{childList:true});
  const count=q('[data-bind="accountCount"]',head);
  if(count)watcher.observe(count,{childList:true});
  watcher.observe(view,{attributes:true,attributeFilter:['hidden']});
  // Legacy phone shells read absent desktop fields when opening the add dialog.
  // Keep their login dialog and use the phone server's default connection type.
  const tpl=q('template[data-item="accounts"]');
  if(tpl && !q('[data-act="switch_protocol"]',tpl.content) && q('[data-act="login_account"]',tpl.content)){
    document.addEventListener('click',event=>{
      const source=event.target.closest('[data-act="add_account"]');
      if(!source||!source.closest('[data-view="overview"],[data-view="accounts"]'))return;
      event.preventDefault();event.stopPropagation();
      const form=document.createElement("div");
      form.className="fd-account-form";
      form.innerHTML='<label class="fd-field"><span class="fd-field-label">QQ 号</span><input data-add="uin" maxlength="12" placeholder="输入要登录的 QQ 号"></label>'+
        '<label class="fd-field"><span class="fd-field-label">登录方式</span><select data-add="login_mode"><option value="qr">扫码登录</option><option value="password">密码登录</option></select></label>'+
        '<label class="fd-field" data-add-row="password" hidden><span class="fd-field-label">QQ 密码</span><input type="password" autocomplete="new-password" data-add="password"></label>'+
        '<label class="fd-field"><span class="fd-field-label">群 A</span><input data-add="group_a" placeholder="留空使用默认群号"></label>'+
        '<label class="fd-field"><span class="fd-field-label">群 B</span><input data-add="group_b" placeholder="留空使用默认群号"></label>'+
        '<p class="fd-hint" role="status">使用扫码登录时，请在手机 QQ 上确认。</p>';
      const field=k=>q('[data-add="'+k+'"]',form);
      const hint=q('[role=status]',form);
      field("login_mode").onchange=()=>{
        const pw=field("login_mode").value==="password";
        q('[data-add-row=password]',form).hidden=!pw;
        if(!pw)field("password").value="";
        hint.textContent=pw?"如果需要短信或设备验证，请按登录页提示操作。":"使用扫码登录时，请在手机 QQ 上确认。";
      };
      const close=()=>q(".fd-x",mask)?.click();
      async function submit(){
        const uin=field('uin').value.trim(), mode=field('login_mode').value;
        if(!/^\d{5,12}$/.test(uin)){hint.textContent="请输入 5 至 12 位数字 QQ 号。";return;}
        const body={op:"add",uin,login_mode:mode,configure:true,qr_fallback:true};
        if(mode==="password"){
          if(!field("password").value){hint.textContent="请填写 QQ 密码或改用扫码登录。";return;}
          body.password=field("password").value;
        }
        const override={};
        for(const key of ['group_a','group_b']){
          const id=field(key).value.trim();
          if(id&&!/^\d+$/.test(id)){hint.textContent="群号只需填写数字。";field(key).focus();return;}
          if(id)override[key]=id;
        }
        if(Object.keys(override).length)body.override=override;
        const save=q(".fd-btn-primary",mask);
        if(save.disabled)return;
        save.disabled=true;hint.textContent="正在添加账号…";
        try{
          const result=await FD.api("/api/accounts",{body});
          if(!result||result.ok===false){hint.textContent=result?.error||"添加失败，请检查填写内容。";return;}
          field("password").value="";
          if(!mask.isConnected){FD.refreshStatus(true);return;}
          close();FD.toast(result.warning||"账号已添加，请完成登录。");
          FD.S.uin=uin;localStorage.setItem("fishing.uin",uin);
          await FD.refreshStatus(true);
          if(String(FD.S.uin)===uin&&!q('#fd-modal-mask')){
            const b=document.createElement("button");
            b.type="button";b.dataset.act="login_account";b.dataset.uin=uin;b.hidden=true;
            root.append(b);b.click();b.remove();
          }
        }catch(err){hint.textContent="网络异常，请先核对账号列表再重试。";}
        finally{save.disabled=false;}
      }
      const {mask}=FD.modal({title:"添加账号",body:form,buttons:[{text:"取消",onClick:close},{text:"添加",kind:"primary",onClick:submit}]});
    },true);
  }

  const modalWatcher=new MutationObserver(records=>{
    if(!records.some(r=>[...r.addedNodes].some(n=>n.id==="fd-modal-mask"||n.id==="fd-host")))return;
    const add=q('#fd-modal-mask [data-add="uin"]')?.closest('.fd-account-form');
    if(!add||add.dataset.lake)return;
    add.dataset.lake='1';
    const intro=document.createElement('div');
    intro.className='lake-help';
    const rename=(key,name)=>{
      const t=q('[data-add="'+key+'"]',add)?.closest('label')?.querySelector('.fd-field-label');
      if(t)t.textContent=name;
    };
    rename('uin','要登录的 QQ 号');rename('protocol','连接方式（可保留默认）');
    rename('group_a','群 A · 需要 @ 机器人');rename('group_b','群 B · 直接发指令');
    intro.textContent='填写要钓鱼的 QQ 号。群 A 需要 @ 机器人，群 B 不需要。已设默认群号时可留空。';
    add.prepend(intro);
    for(const key of ['uin','group_a','group_b'])q('[data-add="'+key+'"]',add)?.setAttribute('inputmode','numeric');
    const dir=q('[data-add-row="qqdir"]',add);
    if(dir?.querySelector('.fd-field-label'))dir.querySelector('.fd-field-label').textContent="QQ 安装目录（通常留空）";
  });
  modalWatcher.observe(document.body,{childList:true,subtree:true});
  const offline=new MutationObserver(()=>{
    const banner=q('#fd-offline-banner');
    if(banner && !banner.dataset.lake){
      banner.dataset.lake='1';
      watcher.observe(banner,{attributes:true,attributeFilter:['style']});
      paint();
    }
  });
  offline.observe(document.body,{childList:true});
  paint();
})();

;(()=>{
  const link=document.querySelector(".ui-12 .nav [data-view-link=settings]");
  if(!link)return;
  const el=(parent,tag,text,cls)=>{
    const node=document.createElement(tag);
    if(text!=null)node.textContent=text;
    if(cls)node.className=cls;
    parent.append(node);return node;
  };
  const nav=el(link.parentNode,"a","插件");
  nav.href="#plugins";nav.id="plugins530";link.after(nav);
  el(document.head,"style",[
    "@media(max-width:980px){body.ui-12 .nav{grid-template-columns:repeat(6,minmax(0,1fr))}}",
    "@media(max-width:520px){body.ui-12 .nav a{font-size:12px;gap:0}body.ui-12 .nav a svg{display:none}}",
    "#plug530{width:min(760px,96vw);max-height:90dvh;margin:auto;padding:0;border:1px solid var(--line);border-radius:18px;color:var(--ink);background:var(--mica);overflow:auto;overflow-wrap:anywhere;font-size:14px}",
    "#plug530::backdrop{background:#102b4177}#plug530 :is(section,details){margin:12px;padding:14px;border-radius:13px;background:var(--layer);border:1px solid var(--line)}",
    "#plug530 .quick601:empty,#plug530 .quick601 p:empty{display:none}",
    "#plug530 .quick601>div{margin:10px 12px;padding:12px 14px;border-radius:13px;background:var(--layer);border:1px solid var(--line)}",
    "#plug530 .quick601 .pr{margin:8px 0 0}#plug530 .quick601 button{flex:1;min-height:44px;font-weight:650}#plug530 .quick601 .pr select{max-width:48%}",
    "#plug530 .quick601 .results601{max-height:24vh;overflow:auto}#plug530 .quick601 .results601 p{margin:4px 0}",
    "#plug530 summary{font-weight:700;cursor:pointer}#plug530 p{color:var(--sub);margin:10px 0;line-height:1.6;white-space:pre-wrap}",
    "#plug530 .pr,#plug530 label{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:9px 0}",
    "#plug530 .pr b{margin-right:auto;font-size:16px}#plug530 .pt{position:sticky;top:0;background:var(--mica);padding:7px 14px;z-index:1;margin:0}",
    "#plug530 :is(input,select,button){width:auto;max-width:100%;min-width:0;color:inherit;border:1px solid var(--line);border-radius:8px;background:var(--layer);padding:8px;font:inherit}",
    "#plug530 input[type=checkbox]{width:17px;height:17px;accent-color:var(--accent)}#plug530 button{cursor:pointer}#plug530 button.primary{background:var(--accent);color:var(--fd-accent-ink)}",
    "#plug530 button:disabled{opacity:.45}#plug530 a{color:var(--accent)}#plug530 small{color:var(--sub)}"
  ].join("\n"));
  const dlg=el(document.body,"dialog");dlg.id="plug530";
  const row=p=>el(p,"div",null,"pr");
  const button=(p,label,fn,primary=false)=>{
    const b=el(p,"button",label,primary?"primary":"");b.type="button";
    b.onclick=async()=>{b.disabled=true;try{await fn()}catch(e){alert(e.message)}finally{b.disabled=false}};
    return b;
  };
  const scopes={global:"全局",account:"按账号",hybrid:"混合"};
  const modes={observe:"观察",enhance:"增强",takeover:"接管"};
  const perms={read_policy:"读取账号策略",write_policy:"修改账号策略",control_shade:"调整幽影等待",control_stamina:"选择体力药",notify:"控制台通知",control_account:"账号调度",control_mode:"钓鱼模式",control_reel:"收竿策略",control_bite:"咬钩识别",control_recovery:"超时恢复",control_command:"接管指令",read_raw:"消息正文",query_record:"查钓鱼记录",query_bag:"查背包",write_settings:"写入插件设置",read_segments:"结构化消息",read_history:"近期群消息",shared_ocr:"共享 OCR",bus:"插件通信",wait_receipt:"等待游戏回复",custom_page:"独立页面",widget:"总览卡片",send_forward:"合并转发",control_bait:"调整鱼饵",send_group:"授权群主动发送",read_images:"游戏机器人图片",read_profile:"授权账号资料",background_task:"后台任务与文件",panel:"插件面板",send_image:"发送图片",send_private:"私聊管理员",read_bag:"背包",read_effects:"效果",read_stats:"收益",read_messages:"群消息",reply:"回复指令",use_item:"调整用道具",control_cast:"推迟抛竿",control_discard:"阻止丢弃",control_offering:"调整献祭词"};
  const summary=m=>[m.name+"  v"+m.version+" · "+scopes[m.scope]+" · "+modes[m.mode],
    "权限  "+(m.permissions.map(k=>perms[k]).join("、")||"无额外权限"),
    m.missing_modules?.length?"缺少模块 "+m.missing_modules.join("、"):"",
    m.aliases?Object.keys(m.aliases).join(" · "):"",
    m.commands.length?"指令  "+m.commands.join(" "):"",
    m.image_filter?"图片订阅  群 "+m.image_filter.group+" · "+(m.image_filter.window==="reel_to_cast"?"收竿后至下次抛竿前":"不限时间"):"",
    m.custom_api?"自定义条件  "+Object.keys(m.custom_api).join(" · "):"",
    m.api_imports?"读取插件结果  "+Object.values(m.api_imports).map(x=>x.plugin+"."+x.key).join(" · "):"",
    m.api_exports?"共享结果  "+Object.entries(m.api_exports).map(([k,v])=>k+" → "+v.to.join("、")+"（"+v.ttl+" 秒）").join(" · "):"",
    m.requires.length?"需要  "+m.requires.join(" "):"",
    m.conflicts.length?"冲突  "+m.conflicts.join(" "):"",
    m.signed?"项目签名已验证":m.trusted?"已在设备核准":"未签名，需在设备核准后才能启用"].filter(Boolean).join("\n");
  async function api(body){
    const token=new URLSearchParams(location.search).get("token")||localStorage.getItem("fishing.token")||"";
    const res=await fetch("/api/plugins",{method:body?"POST":"GET",headers:{"X-Token":token,"Content-Type":"application/json"},cache:"no-store",body:body?JSON.stringify(body):undefined});
    if(res.status===403)throw Error("请使用控制台管理口令重新登录");
    const data=await res.json();
    if(!res.ok)throw Error(data.error||"操作失败");
    return data;
  }
  const choose=(ext,fn)=>{
    const input=document.createElement("input");input.type="file";input.accept=ext;
    input.onchange=async()=>{try{const f=input.files[0];if(f)await fn(f)}catch(e){alert(e.message)}};
    input.click();
  };
  const usesPatch=m=>m.signed&&m.api_version===4&&m.install_patch===true&&m.permissions.includes("background_task");
  const patchNotice=m=>m.memory_binding?"\n本体已支持此插件。授权启用后刷新页面即可，无需重启。":usesPatch(m)?"\n本次安装将运行签名补丁，修改主程序文件。若有改动，控制台将在收竿后自动重启。插件仍需单独授权启用。":"";
  async function installed(data,m){
    if(!usesPatch(m)||!data.console_start){render(data);return}
    let result;
    try{
      result=await api({action:"install_patch",id:m.id,confirm:m.sha256});
    }catch(e){render(data);throw e}
    render(result);
    if(!result.restart_pending)return;
    const banner=document.createElement("div");
    banner.setAttribute("role","status");
    banner.style.cssText="position:fixed;inset:12px 12px auto;z-index:2147483647;background:#173c35;color:#fff;padding:14px;border-radius:10px;text-align:center";
    banner.textContent="补丁已安装，等待收竿并重启控制台。重启完成后本页将自动刷新。";
    (document.querySelector("dialog[open]")||document.body).append(banner);
    const until=Date.now()+660000;
    while(Date.now()<until){
      await new Promise(resolve=>setTimeout(resolve,1500));
      try{
        const current=await api();
        if(current.console_start&&current.console_start!==result.console_start){
          location.reload();return
        }
        if(!current.restart_pending){banner.remove();render(current);return}
      }catch{/* 服务切换时连接会暂时断开。 */}
    }
    banner.remove();
    alert("未确认控制台重启，请检查服务状态和插件日志。");
  }
  async function install(f){
    if(f.size>12582912)throw Error("插件包最大 12 MiB，API 1 最大 384 KiB");
    const bytes=new Uint8Array(await f.arrayBuffer());
    let binary="";
    for(let i=0;i<bytes.length;i+=8192)binary+=String.fromCharCode(...bytes.subarray(i,i+8192));
    const zip=btoa(binary), {manifest:m,exists}=await api({action:"inspect",zip});
    if(confirm(summary(m)+patchNotice(m)+"\nSHA-256\n"+m.sha256+"\n"+(exists?"覆盖并停用当前插件？":"安装后默认停用，继续吗？")))
      await installed(await api({action:"install",zip,confirm:m.sha256}),m);
  }
  function field(parent,label,spec,v,change){
    const wrap=el(parent,"label",label);
    const select=spec.type==="select", bool=spec.type==="boolean",num=["number","integer"].includes(spec.type);
    const input=el(wrap,select?"select":"input");
    if(select)for(const val of spec.options)el(input,"option",val).value=val;
    else input.type=bool?"checkbox":num?"number":"text";
    if(bool)input.checked=v;
    else input.value=v;
    if(num){input.min=spec.min??-1e9;input.max=spec.max??1e9;input.step=spec.type==="integer"?1:"any"}
    input.oninput=()=>change(bool?input.checked:num?input.valueAsNumber:input.value);
    return input;
  }
  const compact=window.matchMedia("(max-width:760px)");
  const placeActions=[];
  const reposition=()=>placeActions.forEach(place=>place());
  if(compact.addEventListener)compact.addEventListener("change",reposition);
  else compact.addListener(reposition);
  function render(data){
    placeActions.length=0;
    dlg.replaceChildren();
    const top=row(dlg);top.classList.add("pt");
    el(top,"b","插件管理");button(top,"刷新",async()=>render(await api()));
    button(top,"关闭",()=>dlg.close());
    const quick=el(dlg,"div",null,"quick601");
    const box=el(dlg,"section"), tools=row(box);
    button(tools,"＋ 安装 ZIP",()=>choose(".zip",install),true);
    button(tools,"全部停用",async()=>{if(confirm("停用全部插件并退出插件进程？"))render(await api({action:"disable_all"}))}).disabled=!data.plugins.length;
    const doc=el(tools,"a","开发指南与示例");doc.href="https://github.com/hyahua/fishdroid/blob/main/docs/插件开发指南.md";doc.target="_blank";doc.rel="noopener";
    el(box,"p",data.plugins.length?"已启用 "+data.plugins.filter(x=>x.active).length+" / "+data.plugins.length+" · 工作进程"+(data.worker?"运行中":"未启动")+"。数字越大越先执行，同分按列表顺序。":"还没有安装插件。自动钓鱼照常运行，无需设置。");
    el(box,"small","插件能以主程序的系统权限运行 Python 代码。只安装来源可信的插件。");
    if(data.features){
      const section=el(box,"details");
      el(section,"summary","功能接管 · 模式与策略");
      el(section,"p","先启用接管模式的插件，再为授权账号选择策略。插件停用、版本变化或响应超时时恢复内置逻辑。");
      const owner=el(row(section),"select");
      owner.add(new Option("全局默认","*"));
      for(const u of data.accounts)owner.add(new Option(u,u));
      const routes=el(section,"div");
      function drawRoutes(){
        routes.replaceChildren();
        const uid=owner.value;
        const labels={invert:"倒转",rotate:"轮转",weave:"编织",starhole:"星孔",custom:"自定义"};
        for(const [feature,label] of Object.entries(data.features)){
          const line=row(routes);
          el(line,"b",label);
          const select=el(line,"select");
          select.setAttribute("aria-label",label);
          const choices=(data.providers||[]).filter(x=>x.feature===feature&&(uid==="*"||x.accounts.includes(uid)));
          const inherited=choices.find(x=>x.key===data.routes?.["*"]?.[feature]);
          if(uid!=="*")select.add(new Option("继承 · "+(inherited?.label||"系统内置"),"inherit"));
          select.add(new Option("系统内置",""));
          for(const choice of choices)select.add(new Option(choice.label+(choice.replaces?"（替换"+labels[choice.replaces]+"）":""),choice.key));
          const current=data.routes?.[uid]?.[feature]??(uid==="*"?"":"inherit");
          if(current&&current!=="inherit"&&!choices.some(x=>x.key===current))select.add(new Option("已回退内置 · 原选择不可用",current));
          select.value=current;
          const apply=button(line,"应用",async()=>{
            const key=select.value==="inherit"?null:select.value;
            if(!confirm((uid==="*"?"全局默认":uid)+" · "+label+" → "+select.selectedOptions[0].text+"，确认应用？"))return;
            const updated=await api({action:"provider",uid,feature,key});
            data.routes=updated.routes;
            drawRoutes();
          });
          apply.disabled=true;
          select.onchange=()=>apply.disabled=select.value===current;
        }
      }
      owner.onchange=drawRoutes;drawRoutes();
    }

    const market=el(box,"details");el(market,"summary","插件市场 · 官方签名包");
    const versions=el(market,"div");
    async function marketRequest(body,title){
      const transfer=Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,"0")).join("");
      const view=window.fishTransfers.start(title,body.action==="rollback"?"正在读取本地备份…":"正在连接插件仓库…");
      const labels={connecting:"正在连接插件仓库…",catalog:"正在下载目录",downloading:"正在下载插件包",verifying:"正在核验签名和版本…",installing:"正在安装插件…"};
      let stopped=false;
      async function poll(){
        try{
          const p=await api({action:"transfer_status",transfer});
          if(!stopped&&labels[p.stage])view.update(labels[p.stage],p.stage==="catalog"||p.stage==="downloading"?p:undefined);
        }catch{/* The original request owns the success or error message. */}
        if(!stopped)timer=setTimeout(poll,400);
      }
      let timer=setTimeout(poll,180);
      try{
        const result=await api({...body,transfer});
        view.close(body.confirm?"安装完成":body.action==="catalog"?"目录已加载":"插件已校验");
        return result;
      }finally{stopped=true;clearTimeout(timer);view.close()}
    }
    async function retrieve(id,action,name=id){
      const {manifest:m}=await marketRequest({id,action},name);
      const old=data.plugins.find(x=>x.manifest.id===id);
      if(old?.manifest.sha256===m.sha256){alert("已安装相同版本");return}
      if(confirm(summary(m)+patchNotice(m)+"\n"+(old?"本地版本 "+old.manifest.version+"。覆盖后需重新授权。":"安装后默认停用。")+"\nSHA-256 "+m.sha256+"\n继续？"))
        await installed(await marketRequest({id,action,confirm:m.sha256},"安装 "+m.name),m);
    }
    const controls=row(market);
    market.insertBefore(controls,versions);
    const refresh=button(controls,"刷新目录",()=>loadMarket(true));
    const link=el(controls,"a","查看插件仓库");
    link.href="https://github.com/hyahua/fishdroid-plugins";
    link.target="_blank";link.rel="noopener noreferrer";
    const ver=v=>v.split(".").reduce((a,b)=>a*10000+Number(b),0);
    async function loadMarket(force){
      refresh.disabled=true;
      versions.textContent="正在读取插件目录…";
      try{
        const result=await marketRequest({action:"catalog",refresh:force},"插件市场");
        versions.replaceChildren();
        const items=result.plugins||result.entries.map(id=>({id,name:id}));
        if(!items.length)el(versions,"p","暂无可用插件");
        for(const m of items){
          const old=data.plugins.find(x=>x.manifest.id===m.id)?.manifest;
          const line=row(versions);
          el(line,"b",m.name+(m.version?"  v"+m.version:""));
          if(old)el(line,"small","本地 v"+old.version);
          if(m.compatible===false)el(line,"small","请升级主程序，最低 v"+m.min_core_version);
          else if(old&&m.sha256===old.sha256)el(line,"small","已是最新");
          else if(old&&m.version&&ver(old.version)>ver(m.version))el(line,"small","本地版本更高");
          else button(line,!old?"查看并安装":old.version===m.version?"查看同版本变更":"检查更新",()=>retrieve(m.id,"download",m.name),!!old);
        }
      }catch(e){versions.textContent=e.message}
      finally{refresh.disabled=false}
    }
    market.ontoggle=()=>{
      if(market.open&&!versions.textContent)loadMarket(false);
    };
    const list=data.plugins.sort((a,b)=>b.config.priority-a.config.priority||a.config.order-b.config.order);
    const ids=list.map(x=>x.manifest.id);
    let drag=-1;
    async function move(i,j){
      if(i<0||j<0||j>=list.length||i===j)return;
      if(list[i].config.priority!==list[j].config.priority)throw Error("先将两个插件设为相同优先级");
      const next=ids.slice();next.splice(j,0,...next.splice(i,1));
      render(await api({action:"order",ids:next}));
    }
    list.forEach(({manifest:m,config,stats,active,pending,panel,queued,busy,previous,item_status},i)=>{
      const id=m.id, card=el(dlg,"details");card.dataset.plugin=id;
      const title=el(card,"summary",(active?"运行中":pending?"待重启":"已停用")+" · "+m.name+"  /  "+scopes[m.scope]+"  /  "+config.priority);
      title.draggable=true;title.ondragstart=()=>{drag=i};title.ondragover=e=>e.preventDefault();
      title.ondrop=e=>{e.preventDefault();move(drag,i).catch(e=>alert(e.message));drag=-1};
      el(card,"p",summary(m));
      if(item_status)el(card,"p",item_status+(active&&m.memory_binding?" · 启停后刷新页面，进入道具管理查看设置":""));
      el(card,"small",id+" · 调用 "+(stats.calls||0)+" 次 · 异常 "+(stats.errors||0)+" 次 · 上次 "+(stats.ms||0)+" ms");
      if(previous)button(row(card),"查看并回滚上一版",()=>retrieve(id,"rollback"));
      if(active && m.permissions.includes("custom_page")){
        const frame=el(card,"div");
        button(row(card),"打开插件页面",async()=>{
          const content=await api({action:"page",id});
          frame.replaceChildren();
          const page=el(frame,"iframe");
          page.title=m.name;page.sandbox="allow-scripts";
          page.style.cssText="border:0;width:100%;height:350px;border-radius:12px;background:white";
          const ctx=JSON.stringify({panel:content.panel,widget:content.widget}).replaceAll("<","\\u003c");
          page.srcdoc='<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; img-src data:; style-src \'unsafe-inline\'; script-src \'unsafe-inline\'; base-uri \'none\'; form-action \'none\'"><script>window.pluginData='+ctx+';<\/script>'+content.html;
        });
      }
      const debug=el(card,"details");el(debug,"summary","调试与日志");
      const tools=row(debug),log=el(debug,"pre");
      log.style.cssText="white-space:pre-wrap;max-height:260px;overflow:auto";
      const lines=()=>data.logs.filter(x=>x[1]===id).map(x=>x.join("  ")).reverse().join("\n");
      log.textContent=lines()||"尚无记录";
      button(tools,"导出日志",()=>{
        window.fishTransfers.save(new Blob([lines()],{type:"text/plain"}),id+".log");
      });
      if(active && config.accounts.length){
        const uid=el(tools,"select");config.accounts.forEach(u=>el(uid,"option",u).value=u);
        if(m.permissions.includes("read_history"))button(tools,"最近消息",async()=>{
          log.textContent=JSON.stringify((await api({action:"history",id,uid:uid.value})).events,null,2)
        });
        const input=el(debug,"textarea");
        input.style.cssText="width:100%;min-height:78px";input.setAttribute("aria-label","模拟事件 JSON");
        input.value=JSON.stringify([{event:m.events[0],data:{}}],null,2);
        el(debug,"p","独立进程回放，不执行核心发送或后台任务。仅限可信插件。");
        button(row(debug),"回放事件",async()=>{
          const events=JSON.parse(input.value);
          log.textContent=JSON.stringify((await api({action:"replay",id,uid:uid.value,events})).results,null,2);
        });
      }
      if(m.api_version>=2 && m.permissions.includes("panel")){
        const view=el(card,"section");
        el(view,"b","插件面板 · "+(busy?"处理中":"空闲")+" · 排队 "+(queued||0));
        el(view,"p",panel||"暂无任务结果");
        const actions=row(view), preview=el(view,"div");
        if(active && m.events.includes("on_panel") && config.accounts.length){
          const choose=el(actions,"select");
          config.accounts.forEach(u=>{el(choose,"option",u).value=u});
          button(actions,"执行查询",async()=>{
            await api({action:"panel",id,uid:choose.value});
            el(view,"p","已提交查询，处理后请刷新结果。");
          },true);
        }
        button(actions,"刷新结果",async()=>{
          const info=(await api()).plugins.find(x=>x.manifest.id===id);
          preview.replaceChildren();
          el(preview,"p",(info.busy?"正在处理 · ":"")+(info.panel||"暂无结果"));
          for(const file of (await api({action:"files",id})).files){
            button(row(preview),file,async()=>{
              const {blob}=await window.fishTransfers.read("/api/plugins?"+new URLSearchParams({id,file}),file);
              const img=el(preview,"img");img.style.maxWidth="100%";img.alt=file;
              const url=URL.createObjectURL(blob);
              img.onload=img.onerror=()=>URL.revokeObjectURL(url);
              img.src=url;img.scrollIntoView({block:"nearest"});
            });
          }
        });
      }
      if(!m.signed)el(card,"p","设备核准文件 plugins/trusted.sha256，每行一个摘要。核准后重载。\n"+m.sha256);
      const editor=el(card,"div");
      let draft;
      function edit(src){
        editor.replaceChildren();
        const {enabled,accounts,settings,overrides,priority,mode}=src;
        draft=JSON.parse(JSON.stringify({enabled,accounts,settings,overrides,priority,mode,groups:src.groups||{}}));
        const opts=row(editor);
        field(opts,"启用",{type:"boolean"},enabled,v=>draft.enabled=v);
        field(opts,"优先级",{type:"integer",min:1,max:1000},priority,v=>draft.priority=v);
        const keys=Object.keys(modes);
        field(opts,"模式",{type:"select",options:keys.slice(0,keys.indexOf(m.mode)+1).map(k=>modes[k])},modes[mode],v=>draft.mode=keys.find(k=>modes[k]===v));
        for(const [k,s] of Object.entries(m.schema))field(editor,s.label||k,s,settings[k]??s.default,v=>draft.settings[k]=v);
        el(editor,"p",m.scope==="global"?"允许汇总以下账号的事件。留空时仅运行全局任务。":"勾选生效账号。未单独设置的选项继承上方配置。");
        const batch=row(editor), selections=[];
        for(const uid of data.accounts){
          const group=el(editor,"div"), sub=el(group,"div");
          function toggle(on){
            draft.accounts=draft.accounts.filter(a=>a!==uid);
            sub.replaceChildren();
            if(!on){delete draft.overrides[uid];delete draft.groups[uid];return}
            draft.accounts.push(uid);
            if(m.api_version>=3){
              const allowed=data.groups[uid]||[];
              const sel=el(sub,"details");el(sel,"summary","群授权 · "+uid);
              const pick=el(sel,"div");
              const draw=()=>{
                pick.replaceChildren();
                if(!draft.groups[uid])return;
                draft.groups[uid]=draft.groups[uid].filter(g=>allowed.includes(g));
                for(const gid of allowed)field(row(pick),gid,{type:"boolean"},draft.groups[uid].includes(gid),v=>{
                  const ids=new Set(draft.groups[uid]);if(v)ids.add(gid);else ids.delete(gid);draft.groups[uid]=[...ids];
                });
              };
              field(row(sel),"仅下列群（不勾选则继承账号群范围）",{type:"boolean"},!!draft.groups[uid],v=>{
                if(v)draft.groups[uid]=allowed.slice();else delete draft.groups[uid];draw()
              });draw();
            }
            if(m.scope==="global")return;
            const specs=Object.entries(m.schema).filter(([,s])=>s.scope!=="global");
            if(!specs.length)return;
            const panel=el(sub,"details");el(panel,"summary","单独设置 "+uid);
            for(const [k,s] of specs){
              const line=row(panel);
              const input=field(line,s.label||k,s,draft.overrides[uid]?.[k]??draft.settings[k]??s.default,v=>(draft.overrides[uid]??={})[k]=v);
              input.disabled=!Object.hasOwn(draft.overrides[uid]||{},k);
              field(line,"继承",{type:"boolean"},input.disabled,v=>{
                input.disabled=v;
                if(v){if(draft.overrides[uid])delete draft.overrides[uid][k]}
                else input.oninput();
              });
            }
          }
          const check=field(group,uid,{type:"boolean"},accounts.includes(uid),toggle);
          group.append(sub);toggle(check.checked);selections.push(check);
        }
        for(const all of [true,false])button(batch,all?"全选":"清空",()=>selections.forEach(c=>{c.checked=all;c.oninput()}));
        draft.accounts=draft.accounts.filter(a=>data.accounts.includes(a));
        for(const k in draft.groups)if(!draft.accounts.includes(k))delete draft.groups[k];
        for(const k in draft.overrides)if(!draft.accounts.includes(k))delete draft.overrides[k];
      }
      edit(config);
      if(m.api_version>=4 && Object.keys(m.actions||{}).length){
        const box=el(card,"div");
        const heading=el(box,"b",m.name);
        const controls=el(box,"div"), progress=el(box,"p"), details=el(box,"div",null,"results601");
        const place=()=>{
          heading.hidden=!compact.matches;
          if(compact.matches)quick.append(box);
          else card.insertBefore(box,editor);
        };
        placeActions.push(place);
        place();
        const available=active && config.accounts.length && config.mode!=="observe";
        let timer,dirty=false;
        editor.addEventListener("input",()=>dirty=true);
        for(const [key,spec] of Object.entries(m.actions)){
          const bar=row(controls);
          const choose=spec.scope==="account"?el(bar,"select"):null;
          if(choose)for(const uid of config.accounts)choose.add(new Option(uid,uid));
          const start=button(bar,spec.label,async()=>{
            if(dirty)throw Error("请先保存修改，再执行操作");
            const accounts=choose?[choose.value]:config.accounts;
            const query={record:"钓鱼记录",bag:"背包"}[spec.query];
            const prompt=[spec.label+" · "+accounts.length+" 个账号",spec.hint,
              query?"优先查询未抛竿的空闲账号，依次在授权群 A 中 @ 游戏机器人发送「"+query+"」":"",
              spec.policy?"可修改本账号策略 "+spec.policy:"",
              spec.write?.length?"可修改本插件设置 "+spec.write.map(k=>m.schema[k].label||k).join("、"):"",
              "确认执行？"].filter(Boolean).join("\n");
            if(!confirm(prompt))return;
            show(await api({action:"action_start",key,id,accounts,uid:choose?.value,confirm:m.sha256}));
          },true);
          start.disabled=!available;
        }
        const stop=button(box,"停止任务",async()=>show(await api({action:"action_stop",id})));
        stop.hidden=true;
        if(!available)progress.textContent="请先选择账号，保存并启用增强或接管模式。";
        async function poll(){
          if(!box.isConnected||!dlg.open)return;
          try{show(await api({action:"action_status",id}))}
          catch(e){progress.textContent=e.message;controls.inert=actions.inert=editor.inert=false;stop.hidden=true}
        }
        function show(info){
          clearTimeout(timer);
          stop.hidden=!info.running;
          controls.inert=actions.inert=editor.inert=!!info.running;
          if(!info.total)return;
          progress.textContent=info.stage+" · "+info.rows.length+"/"+info.total+(info.current?" · "+info.current:"");
          details.replaceChildren();
          let changed=false;
          for(const r of info.rows){
            el(details,"p",r.uid+" · "+r.message);
            if(!dirty && r.patch && draft.accounts.includes(r.uid)){
              for(const [k,v] of Object.entries(r.patch)){
                if(draft.overrides[r.uid]?.[k]!==v){
                  (draft.overrides[r.uid]??={})[k]=v;
                  changed=true;
                }
              }
            }
          }
          if(changed)edit(draft);
          if(info.running)timer=setTimeout(poll,1200);
        }
        if(available)setTimeout(poll,0);
      }

      const actions=row(card);
      button(actions,"保存",async()=>{
        if(draft.enabled&&!confirm(summary(m)+"\n授权账号  "+draft.accounts.join("、")+"\n确认启用并保存？"))return;
        render(await api({action:"save",id,config:draft,confirm:m.sha256}));
      },true);
      button(actions,"恢复默认",()=>edit({enabled:false,priority:m.priority,mode:m.mode,settings:{},accounts:[],overrides:{}}));
      button(actions,"上移",()=>move(i,i-1));button(actions,"下移",()=>move(i,i+1));
      button(actions,"重载",async()=>render(await api({action:"reload",id}))).disabled=!m.hot_reload;
      button(actions,"导出",()=>{
        window.fishTransfers.save(new Blob([JSON.stringify({id,config:draft})],{type:"application/json"}),id+".json");
      });
      button(actions,"导入",()=>choose(".json",async f=>{
        if(f.size>1048576)throw Error("配置过大");
        const obj=JSON.parse(await f.text());if(obj.id!==id)throw Error("插件 ID 不一致");
        edit({...obj.config,enabled:false});
      }));
      button(actions,"卸载",async()=>{
        if(confirm("卸载 "+m.name+"？"))render(await api({action:"remove",id,purge:confirm("同时删除运行数据？取消则保留数据。")}));
      });
    });
    const logs=el(dlg,"details");el(logs,"summary","最近日志 · "+data.logs.length);
    el(logs,"p",data.logs.slice().reverse().map(v=>v.join("  ")).join("\n")||"暂无记录");
  }
  const overview=document.querySelector('[data-view="overview"]');
  if(overview){
    const widgets=el(overview,"div");
    let timer;
    const update=async()=>{
      clearTimeout(timer);
      if(document.hidden)return;
      try{
        const data=await api({action:"widgets"});
        widgets.replaceChildren();
        document.querySelectorAll("[data-plugin-nav]").forEach(n=>n.remove());
        for(const page of data.pages||[]){
          const entry=el(nav.parentNode,"a",page.label);
          entry.dataset.pluginNav=page.id;entry.href="#plugins";
          entry.onclick=async e=>{
            e.preventDefault();
            try{
              render(await api());
              const card=Array.from(dlg.querySelectorAll("[data-plugin]")).find(x=>x.dataset.plugin===page.id);
              dlg.showModal();
              if(card){
                card.open=true;
                Array.from(card.querySelectorAll("button")).find(x=>x.textContent==="打开插件页面")?.click();
                card.scrollIntoView({block:"start"});
              }
            }catch(err){alert(err.message)}
          };
        }
        for(const n of data.notices||[]){
          const note=el(widgets,"p",n.id+" · "+n.text);note.setAttribute("role","status");
        }
        for(const w of data.widgets){
          const block=el(widgets,"section",null,"card");
          el(block,"b",w.name);el(block,"p",w.text);
        }
        if(data.has_widgets || data.widgets.length)timer=setTimeout(update,60000);
      }catch{}
    };
    update();
    dlg.addEventListener("close",update);
    document.addEventListener("visibilitychange",update);
  }
  nav.onclick=async e=>{e.preventDefault();try{render(await api());dlg.showModal();dlg.scrollTop=0}catch(err){alert(err.message)}};
})();

/* Separate, opt-in component updates. Never store or echo GitHub credentials. */
(() => {
  const base=document.querySelector('[data-fish-update]');
  if(!base||document.querySelector('[data-private-update]'))return;
  const open=document.createElement("button");
  open.type="button";open.className="btn";open.dataset.privateUpdate="";open.textContent="锚更新";
  const card=base.closest('.card');
  if(card){
    const row=document.createElement('div'), label=document.createElement('span');
    row.className='li';label.textContent='私有协议组件';row.append(label,open);card.append(row);
  }else{base.after(open);open.style.margin="8px";}
  const sleep=n=>new Promise(resolve=>setTimeout(resolve,n));
  async function api(body){
    const key=new URLSearchParams(location.search).get("token")||localStorage.getItem("fishing.token")||"";
    const r=await fetch("/api/update/private",{method:body?"POST":"GET",redirect:"error",cache:"no-store",
      headers:{"Content-Type":"application/json","X-Token":key},body:body?JSON.stringify(body):undefined});
    const data=await r.json().catch(()=>({}));
    if(!r.ok)throw Error(data.error||(r.status===403?"请使用本机控制台或 HTTPS，并检查控制台登录状态。":"当前程序未提供私仓更新，请先升级主程序。"));
    return data;
  }
  open.addEventListener("click",async()=>{
    if(open.disabled)return;
    open.disabled=true;
    const dlg=document.createElement("dialog");
    dlg.style.cssText="border:0;border-radius:16px;padding:22px;box-sizing:border-box;width:min(92vw,420px);max-height:90dvh;overflow:auto;background:#fff;color:#19314d;font:15px/1.55 system-ui;box-shadow:0 14px 80px #12293e40";
    dlg.innerHTML='<strong style="font-size:20px">锚云更新</strong><p data-current></p><div data-auth hidden><label>GitHub 访问令牌<input type="password" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="仅本次使用" style="display:block;width:100%;box-sizing:border-box;padding:10px;border:1px solid #aac2d3;border-radius:8px;margin:6px 0;font-size:16px"></label><small>需要 fishdroid-anchor 私仓访问权。建议使用仅该仓库 Contents 只读的细粒度令牌。关闭弹窗后需重新输入。</small></div><p role="status" style="white-space:pre-line"></p><progress style="width:100%;accent-color:#1464cb" hidden></progress><div data-buttons style="display:flex;gap:8px;flex-wrap:wrap;justify-content:flex-end"><button type="button">关闭</button><button type="button" hidden>回退</button><button type="button" hidden>授权并检测</button></div>';
    const q=s=>dlg.querySelector(s),input=q('input'),auth=q('[data-auth]'),msg=q('[role=status]'),bar=q('progress');
    const [close,undo,submit]=dlg.querySelectorAll('button');
    for(const button of [close,undo,submit])button.style.cssText='padding:10px 14px;border:0;border-radius:9px;background:#ecf2f9;color:#173b61;font:inherit;cursor:pointer';
    submit.style.background='#1464cb';submit.style.color='white';
    document.body.append(dlg);dlg.showModal();
    let secret='',state,confirming=false;
    const dispose=()=>{forget();dlg.remove();open.disabled=false;};
    const forget=()=>{secret='';input.value='';};
    close.onclick=()=>{dlg.close();dispose();};
    dlg.addEventListener('close',dispose,{once:true});
    const labels={checking:"正在核验私仓版本…",downloading:"下载中",verifying:"正在验签并检查文件…",waiting:"等待收竿和道具回执…",installing:"正在切换组件…"};
    function show(s){
      state=s;
      q('[data-current]').textContent="当前组件 · "+(s.current||"内置版");
      const local=['127.0.0.1','localhost','[::1]'].includes(location.hostname);
      if(!s.secure||(!local&&location.protocol!=="https:")){
        msg.textContent="为保护令牌，请在本机打开控制台。远程连接请使用安全隧道转到本机端口。";return;
      }
      if(labels[s.state]){
        const p=s.progress||{};
        bar.hidden=false;bar.removeAttribute('value');
        msg.textContent=labels[s.state];
        if(s.state==="downloading"&&p.total){bar.max=p.total;bar.value=p.received||0;msg.textContent+=" "+Math.floor(100*bar.value/p.total)+"%";}
        return;
      }
      bar.hidden=true;
      confirming=!!(s.state==="available"&&secret&&s.target);
      auth.hidden=confirming;submit.hidden=false;undo.hidden=!s.rollback||confirming;
      submit.textContent=confirming?"确认下载并安装":"授权并检测";
      msg.textContent=confirming?"发现 "+s.target.tag+"（"+Math.ceil(s.target.size/1024)+" KB）。\n收竿后切换，在线账号下次重启实例生效。":s.detail||"";
    }
    async function sync(body){
      submit.hidden=auth.hidden=undo.hidden=true;
      msg.textContent="正在连接…";
      try{
        let s=await api(body);
        const end=Date.now()+840000;
        while(dlg.open&&labels[s.state]){
          show({...s,secure:true});
          await sleep(s.state==="waiting"?1500:500);
          if(Date.now()>end)throw Error("等待超时，请重新打开查看状态。");
          s=await api();
        }
        if(!dlg.open)return;
        if(s.state!=="available")forget();
        show(s);
      }catch(e){
        forget();confirming=false;bar.hidden=true;msg.textContent=e.message;
        if(state?.secure){auth.hidden=false;submit.hidden=false;submit.textContent="重新检测";}
      }
    }
    submit.onclick=()=>{
      if(confirming){
        const body={action:"install",confirmed:true,digest:state.target.sha256,token:secret};
        forget();confirming=false;sync(body);body.token='';return;
      }
      secret=input.value.trim();input.value='';
      if(!/^[a-zA-Z0-9_]{20,255}$/.test(secret)){forget();msg.textContent="请填写有效的 GitHub 令牌。";return;}
      sync({action:"check",token:secret});
    };
    undo.onclick=()=>{
      if(confirm("回退到"+(state.previous||"内置版")+"？在线账号下次重启实例生效。")){
        forget();sync({action:"rollback",confirmed:true,current:state.current});
      }
    };
    sync();
  });
})();
