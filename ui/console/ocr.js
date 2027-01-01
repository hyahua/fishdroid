/* One choice per host, shared by all accounts and control devices. */
(() => {
  if (!document.body.classList.contains("ui-12") || location.pathname.startsWith("/custom/")) return;
  const labels = {recommended:"推荐", extreme:"极限", stable:"稳定", auto:"自动"};
  const hints = {
    recommended:"按设备固定配置，兼顾速度和响应",
    extreme:"提高吞吐量，可能增加发热和耗电",
    stable:"串行识别，优先减少内存和 CPU 占用",
    auto:"按可用内存和 CPU 负载动态调整并发"
  };
  const style=document.createElement("style");
  style.textContent=`
    #ocr-choice {width:min(460px,94vw);max-height:90vh;max-height:90dvh;overflow:auto;box-sizing:border-box;
      padding:clamp(14px,4vw,24px);border:1px solid var(--line,#8886);border-radius:18px;
      color:var(--ink,#182632);background:var(--card,#fff);box-shadow:0 16px 72px #0003}
    #ocr-choice::backdrop {background:#0a172c80}
    #ocr-choice h2 {font-size:19px;margin:0 0 8px}
    #ocr-choice p,.ocr-launch small {font-size:13px;line-height:1.55;color:var(--sub,inherit);margin:6px 0}
    #ocr-choice label {display:grid;grid-template-columns:auto 1fr;column-gap:10px;padding:10px 12px;margin:8px 0;
      border:1px solid var(--line,#8886);border-radius:12px;cursor:pointer}
    #ocr-choice label.chosen {border-color:var(--accent,#28785e);box-shadow:inset 0 0 0 1px var(--accent,#28785e)}
    #ocr-choice input {width:16px;height:16px;align-self:center;grid-row:span 2;margin:0}
    #ocr-choice b {display:flex;justify-content:space-between;flex-wrap:wrap;font-size:15px;gap:4px}
    #ocr-choice span,#ocr-choice small {font-size:13px;line-height:1.6;font-weight:normal}
    #ocr-choice small {color:var(--sub,inherit)}
    #ocr-choice footer,.ocr-launch {display:flex;flex-wrap:wrap;align-items:center;gap:8px}
    #ocr-choice footer {justify-content:flex-end;margin-top:14px}
    #ocr-choice .btn,.ocr-launch button {min-height:40px;white-space:normal}
    .ocr-launch {grid-column:1/-1}
    .ocr-launch small {flex:1 1 160px}
  `;
  document.head.append(style);
  let state, loading=false, modal;
  const launch=document.createElement("div");
  launch.className="ocr-launch";
  launch.innerHTML='<small role="status"></small><button type="button" class="btn">调整 OCR 档位</button><button type="button" class="btn">恢复手动</button>';
  const [open,manual]=launch.querySelectorAll("button");
  const summary=launch.querySelector("small");
  function mount(){
    const fields=["ocr_threads","ocr_parallel"].map(k=>document.querySelector('[data-gkey="'+k+'"]'));
    const grid=fields.find(Boolean)?.closest(".fd-ggrid");
    if(!grid)return;
    if(launch.parentNode!==grid)grid.prepend(launch);
    const managed=!!labels[state?.mode];
    for(const el of fields)if(el)el.closest(".fd-field").hidden=managed;
    manual.hidden=!managed;
    if(state)summary.textContent="当前"+(labels[state.mode]||"手动")+" · "+state.parallel+" 路并发 · "+state.threads+" 线程"+(state.pending?" · 队列空闲后切换":"");
  }
  async function request(mode){
    const token=new URLSearchParams(location.search).get("token")||localStorage.getItem("fishing.token")||"";
    const res=await fetch("/api/ocr-profile",{method:mode?"POST":"GET",cache:"no-store",
      headers:{"X-Token":token,"Content-Type":"application/json"},
      body:mode?JSON.stringify({mode,revision:state.revision}):undefined});
    if(!res.ok)throw Error(res.status===403?"请重新登录控制台":(await res.text()).slice(0,100));
    state=await res.json();
    mount();
  }
  function show(){
    if(modal?.open)return;
    const box=modal=document.createElement("dialog");
    box.id="ocr-choice";
    box.setAttribute("aria-labelledby","ocr-question");
    box.innerHTML='<h2 id="ocr-question">是否自动配置 OCR？</h2><p></p><form></form>';
    const dev=state.device;
    box.querySelector("p").textContent=dev.platform+" · "+dev.cpu+" 核 · "+
      (dev.total?"内存 "+(dev.total/1024).toFixed(1)+" GiB，可用 "+dev.free+" MiB":"未能读取内存，使用保守配置");
    const form=box.querySelector("form");
    const selected=labels[state.mode]?state.mode:"auto";
    for(const [key,title] of Object.entries(labels)){
      const plan=state.plans[key];
      const row=document.createElement("label");
      row.innerHTML='<input type="radio" name="mode"><b></b><small></small>';
      const radio=row.firstChild;
      radio.value=key;
      radio.checked=key===selected;
      row.classList.toggle("chosen",radio.checked);
      row.querySelector("b").textContent=title;
      const limits=document.createElement("span");
      limits.textContent=(key==="auto"&&plan.parallel>1?"1–":"")+plan.parallel+" 路并发 · "+plan.threads+" 线程";
      row.querySelector("b").append(limits);
      row.lastChild.textContent=hints[key];
      form.append(row);
    }
    form.onchange=()=>form.querySelectorAll("label").forEach(l=>l.classList.toggle("chosen",l.firstChild.checked));
    const note=document.createElement("p");
    note.textContent=(state.plans.extreme.parallel===1&&state.plans.extreme.threads===1?"此设备四档均限制为单路单线程。":"")+
      "对所有账号的共享 OCR 生效。保留原设置后，本版本不再提醒。";
    const actions=document.createElement("footer");
    actions.innerHTML='<button type="button" class="btn">保留原设置</button><button type="submit" class="btn primary">应用档位</button>';
    form.append(note,actions);
    let saving=false;
    async function save(mode){
      if(saving)return;
      saving=true;
      for(const button of actions.children)button.disabled=true;
      try{
        await request(mode);
        box.close();
        window.FD?.toast?.(state.pending?"识别完成后切换 OCR 档位":"已保存 OCR 设置");
      }catch(err){
        note.textContent=err.message;
        note.setAttribute("role","alert");
      }finally{
        saving=false;
        for(const button of actions.children)button.disabled=false;
      }
    }
    actions.firstChild.onclick=()=>save("keep");
    form.onsubmit=e=>{e.preventDefault();save(form.elements.mode.value)};
    box.oncancel=e=>{if(saving)e.preventDefault()};
    box.onclose=()=>box.remove();
    document.body.append(box);
    box.showModal();
  }
  async function refresh(force=false){
    if(loading)return;
    loading=true;
    try{await request();if(force||state.prompt)show()}
    catch(err){summary.textContent="无法读取 OCR 配置，点击重试"}
    finally{loading=false}
  }
  open.onclick=()=>refresh(true);
  manual.onclick=async()=>{
    manual.disabled=true;
    try{await request("manual")}catch(err){summary.textContent=err.message}
    finally{manual.disabled=false}
  };
  const host=document.querySelector('[data-list="global_config"]');
  if(host)new MutationObserver(mount).observe(host,{childList:true});
  document.addEventListener("fish-report-installed",()=>refresh());
  document.addEventListener("click",e=>{
    if(e.target.closest('[data-settings-tab="system"]'))refresh();
  });
  mount();
  refresh();
})();
