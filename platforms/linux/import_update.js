  const importer=document.querySelector('[data-linux-import]');
  if(importer) importer.addEventListener('click',()=>{
    if(busy)return;
    const input=document.createElement('input');
    input.type='file'; input.multiple=true; input.accept='.zip,.json,.sig';
    input.onchange=async()=>{
      const files=Array.from(input.files);
      if(!files.length||busy)return;
      const zip=files.filter(f=>f.name.endsWith('.zip'));
      if(zip.length!==1)return ask('请选择一个 Linux 热更 ZIP','离线时可同时选择同一版本的 linux.json 和 linux.sig。');
      if(!await ask('导入 Linux 更新',zip[0].name+'\n验签通过后等待各账号收竿，随后自动安装并重启控制台。',true))return;
      busy=true;
      importer.disabled=true;
      const view=window.fishTransfers.start('导入更新','正在上传…');
      try{
        const body=new FormData();
        files.forEach(f=>body.append('file',f));
        const result=await new Promise((resolve,reject)=>{
          const xhr=new XMLHttpRequest();
          xhr.open('POST','/api/update/import');
          xhr.setRequestHeader('X-Token',new URLSearchParams(location.search).get('token')||localStorage.getItem('fishing.token')||'');
          xhr.responseType='json';xhr.timeout=110000;
          xhr.upload.onprogress=e=>view.update('正在上传…',{received:e.loaded,total:e.total});
          xhr.upload.onload=()=>view.update('正在核对 Linux 版本和签名…');
          xhr.onload=()=>xhr.response?.ok?resolve(xhr.response):reject(Error(xhr.response?.error||'导入失败 HTTP '+xhr.status));
          xhr.onerror=xhr.ontimeout=()=>reject(Error('连接中断，请刷新确认更新状态。'));
          xhr.send(body);
        });
        view.close();
        await follow(result.to);
      }catch(e){view.close();await ask('导入未完成',e.message)}
      finally{view.close();busy=false;importer.disabled=false}
    };
    input.click();
  });
