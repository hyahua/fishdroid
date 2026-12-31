/* Separate, opt-in component updates. Never store or echo GitHub credentials. */
(() => {
  const base=document.querySelector('[data-fish-update]');
  if(!base||document.querySelector('[data-private-update]'))return;
  const open=document.createElement("button");
  open.type="button";open.className="btn";open.dataset.privateUpdate="";open.textContent="fishauto协议端更新";
  const card=base.closest('.card');
  if(card){
    const row=document.createElement('div'), label=document.createElement('span');
    row.className='li';label.textContent='协议组件';row.append(label,open);card.append(row);
  }else{base.after(open);open.style.margin="8px";}
  const sleep=n=>new Promise(resolve=>setTimeout(resolve,n));
  async function api(body){
    const key=new URLSearchParams(location.search).get("token")||localStorage.getItem("fishing.token")||"";
    const r=await fetch("/api/update/private",{method:body?"POST":"GET",redirect:"error",cache:"no-store",
      headers:{"Content-Type":"application/json","X-Token":key},body:body?JSON.stringify(body):undefined});
    const data=await r.json().catch(()=>({}));
    if(!r.ok)throw Error(data.error||(r.status===403?"请检查控制台登录状态。":"当前程序未提供协议组件更新，请先升级主程序。"));
    return data;
  }
  open.addEventListener("click",async()=>{
    if(open.disabled)return;
    open.disabled=true;
    const dlg=document.createElement("dialog");
    dlg.style.cssText="border:0;border-radius:16px;padding:22px;box-sizing:border-box;width:min(92vw,420px);max-height:90dvh;overflow:auto;background:#fff;color:#19314d;font:15px/1.55 system-ui;box-shadow:0 14px 80px #12293e40";
    dlg.innerHTML='<strong style="font-size:20px">fishauto协议端更新</strong><p data-current></p><p>从 GitHub 公开下载，安装前自动校验签名。</p><p role="status" style="white-space:pre-line"></p><progress style="width:100%;accent-color:#1464cb" hidden></progress><div data-buttons style="display:flex;gap:8px;flex-wrap:wrap;justify-content:flex-end"><button type="button">关闭</button><button type="button" hidden>回退</button><button type="button" hidden>检测更新</button></div>';
    const q=s=>dlg.querySelector(s),msg=q('[role=status]'),bar=q('progress');
    const [close,undo,submit]=dlg.querySelectorAll('button');
    for(const button of [close,undo,submit])button.style.cssText='padding:10px 14px;border:0;border-radius:9px;background:#ecf2f9;color:#173b61;font:inherit;cursor:pointer';
    submit.style.background='#1464cb';submit.style.color='white';
    document.body.append(dlg);dlg.showModal();
    let state,confirming=false;
    const dispose=()=>{dlg.remove();open.disabled=false;};
    close.onclick=()=>{dlg.close();dispose();};
    dlg.addEventListener('close',dispose,{once:true});
    const labels={checking:"正在核验协议版本…",downloading:"下载中",verifying:"正在验签并检查文件…",waiting:"等待收竿和道具回执…",installing:"正在切换组件…"};
    function show(s){
      state=s;
      q('[data-current]').textContent="当前组件 · "+(s.current||"内置版");
      if(!s.public){msg.textContent="请先升级主程序到 6.3.0 或以上版本。";return;}
      if(labels[s.state]){
        const p=s.progress||{};
        bar.hidden=false;bar.removeAttribute('value');
        msg.textContent=labels[s.state];
        if(s.state==="downloading"&&p.total){bar.max=p.total;bar.value=p.received||0;msg.textContent+=" "+Math.floor(100*bar.value/p.total)+"%";}
        return;
      }
      bar.hidden=true;
      confirming=!!(s.state==="available"&&s.target);
      submit.hidden=false;undo.hidden=!s.rollback||confirming;
      submit.textContent=confirming?"确认下载并安装":"检测更新";
      msg.textContent=confirming?"发现 "+s.target.tag+"（"+Math.ceil(s.target.size/1024)+" KB）。\n收竿后切换，在线账号下次重启实例生效。":s.detail||"";
    }
    async function sync(body){
      submit.hidden=undo.hidden=true;
      msg.textContent="正在连接…";
      try{
        let s=await api(body);
        const end=Date.now()+840000;
        while(dlg.open&&labels[s.state]){
          show(s);
          await sleep(s.state==="waiting"?1500:500);
          if(Date.now()>end)throw Error("等待超时，请重新打开查看状态。");
          s=await api();
        }
        if(!dlg.open)return;
        show(s);
      }catch(e){
        confirming=false;bar.hidden=true;msg.textContent=e.message;
        if(state?.public){submit.hidden=false;submit.textContent="重新检测";}
      }
    }
    submit.onclick=()=>{
      if(confirming){
        const body={action:"install",confirmed:true,digest:state.target.sha256};
        confirming=false;sync(body);return;
      }
      sync({action:"check"});
    };
    undo.onclick=()=>{
      if(confirm("回退到"+(state.previous||"内置版")+"？在线账号下次重启实例生效。")){
        sync({action:"rollback",confirmed:true,current:state.current});
      }
    };
    sync();
  });
})();
