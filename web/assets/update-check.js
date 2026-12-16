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
