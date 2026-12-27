(()=>{
 const mount=()=>{
  const target=document.querySelector('.ui-12 [data-view="overview"]');
  if(!target || document.getElementById("linuxHealth"))return;
  const panel=document.createElement("details"),head=document.createElement("summary"),info=document.createElement("div");
  panel.id="linuxHealth";
  panel.style.cssText="grid-column:1/-1;margin:10px 0;padding:12px 16px;border:1px solid #8899aa50;border-radius:14px;line-height:1.8;font-size:14px";
  head.style.cursor="pointer";
  head.textContent="Linux 运行状态";
  panel.append(head,info);target.append(panel);
  let busy=false;
  async function refresh(){
   if(document.hidden||busy||!panel.getClientRects().length)return;
   busy=true;
   try{
    const token=new URLSearchParams(location.search).get("token")||localStorage.getItem("fishing.token")||"";
    const r=await fetch("/api/linux/metrics",{headers:{"X-Token":token},cache:"no-store",signal:AbortSignal.timeout(6000)});
    if(!r.ok)throw Error();
    const s=await r.json();
    if(!s.total)return;
    head.textContent="Linux · CPU "+(s.cpu==null?"采样中":s.cpu+"%")+" · 可用内存 "+s.free+" MiB";
    info.replaceChildren();
    for(const line of ["Swap 已用 "+s.swap+" / "+s.swapTotal+" MiB",
     "OCR "+(s.pressure?"低内存保护":"正常")+" · "+s.busy+"/"+s.parallel+" 运行 · "+s.queued+" 排队",
     s.samples?"咬钩收竿发送耗时 · 中位 "+s.median+" ms · P95 "+s.p95+" ms · 最近 "+s.samples+" 次":"等待咬钩收竿样本",
     "本次启动以来收竿发送未成功 "+s.failures+" 次（含本地拦截）"]){
      const row=document.createElement("div");row.textContent=line;info.append(row);
    }
   }catch{head.textContent="Linux · 运行状态暂不可用"}finally{busy=false}
  }
  refresh();setInterval(refresh,15000);
 };
 if(document.readyState==="loading")document.addEventListener("DOMContentLoaded",mount);else mount();
})();
