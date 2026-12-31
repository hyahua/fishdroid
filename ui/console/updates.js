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
