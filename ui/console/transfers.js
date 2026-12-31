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
