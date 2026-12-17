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
    "@media(max-width:760px){.ui-12 .nav{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:1px}.ui-12 .nav a{padding:8px 1px;font-size:12px;justify-content:center}.ui-12 .nav a svg{display:none}}"
  ].join("\n");
  document.head.append(style);
  link.lastChild.textContent = "统计";
  one("h1",stats).textContent = "数据统计";
  const nav = link.cloneNode(false);
  nav.href="#automation"; nav.dataset.viewLink="automation"; nav.className="";
  nav.innerHTML='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 6h16M4 12h16M4 18h16"/><path stroke-width="5" d="M8 4v4m8 2v4m-6 2v4"/></svg>策略';
  link.before(nav);
  const panel=document.createElement("section");
  panel.className="view"; panel.id="auto524"; panel.dataset.view="automation"; panel.hidden=true;
  stats.before(panel);
  panel.innerHTML='<div class="pagehead"><h1>自动策略</h1></div>'+
    '<form class="card"><div class="acts"><select aria-label="策略范围" id="scope524"></select></div>'+
    '<p class="foot" id="inherit524"></p><h2>账号托管</h2><div class="a-grid"></div><details id="limits526"><summary>收益、异常和定时报表</summary><div class="a-grid"></div></details>'+
    '<p class="foot">使用运行设备的本地时间，可跨午夜。留空或填 0 关闭对应限制。暂停时仍处理已抛出的竿。收益取自现有记录。</p>'+
    '<details><summary>道具使用限制</summary><p class="foot">仅限制已允许使用的道具，不会额外查询背包。各项限制同时满足才使用。填 0 关闭对应限制，快照有效期填 0 则为 60 分钟。</p><div id="rows524"></div><button type="button" class="btn" id="add524">＋ 添加道具</button></details>'+
    '<div class="acts" style="margin-top:18px"><button class="btn primary">保存策略</button><button type="button" class="btn" id="reset524">恢复继承</button><button type="button" class="btn" id="resume524">清除连续异常</button></div><p role="status"></p></form>';
  const defaults=one('[data-settings-panel="defaults"]');
  if(defaults){
    defaults.removeAttribute("data-settings-panel");defaults.hidden=false;
    const details=document.createElement("details");details.className="card";
    details.innerHTML="<summary>钓鱼默认值与自动操作</summary>";
    details.append(defaults);panel.append(details);
    one('[data-settings-tab="defaults"]')?.remove();
    one('[data-settings-tab="messages"]')?.classList.add("on");
  }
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
  diag.innerHTML='<summary>运行诊断 · 本次启动</summary><div class="acts" style="margin-top:12px"><select aria-label="诊断账号"></select><select aria-label="事件类型"><option value="">全部事件</option><option value="run">运行</option><option value="offer">献祭</option><option value="error">异常</option><option value="debug">调试</option></select><input type="datetime-local" aria-label="起始时间"><button class="btn" type="button">刷新</button><button class="btn" type="button">导出脱敏诊断</button></div><pre></pre>';
  const receiver=document.createElement("details");
  receiver.className="card diag524";
  receiver.innerHTML='<summary>群消息接收与延迟</summary><p class="foot">按群分配公共消息处理账号。延迟为最近一条游戏消息的时间差，受设备时钟影响。隔离时仍保留本号回执。</p><div></div>';
  one(".pagehead",logs).after(diag,receiver);
  const [user,kind]=diag.querySelectorAll("select"), since=one("input",diag);
  let data;
  function render(){
    if(!data)return;
    const id=scope.value, actual={...data.defaults,...data.rules["*"],...data.rules[id]};
    one("#inherit524").textContent=id==="*"?"全局默认值。单账号可独立覆盖。":data.rules[id]?"已覆盖全局策略。":"继承全局策略，保存后独立生效。";
    one("#resume524").hidden=id==="*";
    one("#reset524").textContent=id==="*"?"清空全局策略":"恢复继承";
    for (const [k,el] of Object.entries(inps)) el.value=k==="notify"?Number(actual[k]):actual[k];
    rows.replaceChildren();for(const [key,v] of Object.entries(actual.items))addItem(key,v);
  }
  function events(exporting=false){
    if(!data)return "";
    const aliases=Array.from(new Set(data.events.map(e=>e.uin)));
    return data.events.filter(e=>(!user.value||user.value===e.uin)&&(!kind.value||kind.value===e.category)&&(!since.value||e.ts*1000>=Date.parse(since.value))).reverse().map(e=>
      new Date(e.ts*1000).toLocaleString()+"  "+(exporting?"账号"+(aliases.indexOf(e.uin)+1):e.uin)+"  "+e.code+" ×"+e.count+" "+Object.entries(e.values).map(([k,v])=>k+"="+v).join(" ")).join("\n")||"暂无符合条件的事件";
  }
  function paint(){one("pre",diag).textContent=events();}
  diag.onchange=paint;
  let sequence=0;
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
      if(edit)render();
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
      paint();note.textContent=body?"已保存，下一轮调度生效。":"";
    }catch(err){if(requestId!==sequence)return;feedback.textContent=note.textContent=one("pre",diag).textContent="操作失败 "+err.message;}
  }
  form.onsubmit=e=>{
    e.preventDefault();if(!data)return;const rules={items:{}};
    for(const [k,el] of Object.entries(inps))rules[k]=k==="notify"?el.value==="1":el.type==="number"?Number(el.value):el.value;
    for(const line of rows.children){
      const {id,...limits}=Object.fromEntries(Array.from(line.querySelectorAll("input,select"),el=>[el.name,Number(el.value)]));
      if(rules.items[id]){note.textContent="同一个道具请只填写一次";return;}
      rules.items[id]=limits;
    }
    if(scope.value)load({action:"save",uin:scope.value,rules},true);
  };
  scope.onchange=()=>{render();note.textContent="";};
  one("#reset524").onclick=()=>{if(confirm("确认清除当前范围的策略覆盖？"))load({action:"save",uin:scope.value,rules:{}},true);};
  one("#resume524").onclick=()=>load({action:"resume",uin:scope.value},false);
  const [refresh,download]=diag.querySelectorAll("button");
  refresh.onclick=()=>load();download.onclick=()=>{
    const a=document.createElement("a");a.href=URL.createObjectURL(new Blob([events(true)],{type:"text/plain;charset=utf-8"}));
    a.download="diagnostics.txt";a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);
  };
  document.addEventListener("click",e=>{
    const view=e.target.closest("[data-view-link]")?.dataset.viewLink;
    if(["automation","offering","logs"].includes(view))load(null,view==="automation");
  });
  if(location.hash==="#automation")nav.click();
  else if(["#offering","#logs"].includes(location.hash))load();
})();
