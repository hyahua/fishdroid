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
  const perms={send_file:"发送附件",group_files:"管理授权群文件",manage_files:"管理插件文件",recall_own:"撤回本插件消息",mention_admins:"提醒管理员",read_policy:"读取账号策略",write_policy:"修改账号策略",control_shade:"调整幽影等待",control_stamina:"选择体力药",notify:"控制台通知",control_account:"账号调度",control_mode:"钓鱼模式",control_reel:"收竿策略",control_bite:"咬钩识别",control_recovery:"超时恢复",control_command:"接管指令",read_raw:"消息正文",query_identity:"查游戏昵称和 ID",query_record:"查钓鱼记录",query_bag:"查背包",write_settings:"写入插件设置",read_segments:"结构化消息",read_history:"近期群消息",shared_ocr:"共享 OCR",bus:"插件通信",wait_receipt:"等待游戏回复",custom_page:"独立页面",widget:"总览卡片",send_forward:"合并转发",control_bait:"调整鱼饵",send_group:"授权群主动发送",read_images:"游戏机器人图片",read_profile:"授权账号资料",background_task:"后台任务与文件",panel:"插件面板",send_image:"发送图片",send_private:"私聊管理员",read_bag:"背包",read_effects:"效果",read_stats:"收益",read_messages:"群消息",reply:"回复指令",use_item:"调整用道具",control_cast:"推迟抛竿",control_discard:"阻止丢弃",control_offering:"调整献祭词"};
  Object.assign(perms,{workflow:"安排任务",replace_flow:"完全接管流程（含收竿）",command_template:"发送游戏指令",automatic_confirmation:"自动确认",transfer_coins:"赠送游戏金币",coordinate:"跨账号协调",provide_service:"提供接口",call_service:"调用其他插件",network:"外部服务",read_resources:"读取资源",consume_resources:"消耗资源"});
  const summary=m=>[m.name+"  v"+m.version+" · "+scopes[m.scope]+" · "+modes[m.mode],
    "权限  "+(m.permissions.map(k=>perms[k]||k).join("、")||"无额外权限"),
    m.api_version===5?Object.values(m.templates||{}).map(s=>"游戏指令 "+s.text+" · "+s.effect).join("\n"):"",
    m.permissions.includes("transfer_coins")?"允许在参与调配的账号之间赠送游戏金币、查询身份并代答确认。可在协作与任务中设置额度。":"",
    m.missing_modules?.length?"缺少模块 "+m.missing_modules.join("、"):"",
    m.aliases?Object.keys(m.aliases).join(" · "):"",
    m.commands.length?"指令  "+m.commands.join(" "):"",
    m.image_filter?"图片订阅  群 "+m.image_filter.group+" · "+(m.image_filter.window==="reel_to_cast"?"收竿后至下次抛竿前":"不限时间"):"",
    m.custom_api?"自定义条件  "+Object.keys(m.custom_api).join(" · "):"",
    m.api_imports?"读取插件结果  "+Object.values(m.api_imports).map(x=>x.plugin+"."+x.key).join(" · "):"",
    m.api_exports?"共享结果  "+Object.entries(m.api_exports).map(([k,v])=>k+" → "+v.to.join("、")+"（"+v.ttl+" 秒）").join(" · "):"",
    m.requires.length?"需要  "+m.requires.join(" "):"",
    m.conflicts.length?"不能同时启用（不代表已安装）  "+m.conflicts.join(" "):"",
    m.supersedes?.length?"启用时自动停用已开启的互斥插件  "+m.supersedes.join(" "):"",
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
  const patchNotice=m=>m.integrated?"\n已集成，无需再安装。":m.compat_error?"\n"+m.compat_error:m.memory_binding?"\n授权后通过本体道具接口生效。":"";
  function installed(data,m){
    render(data);
    if(m?.id==="fish_report")document.dispatchEvent(new Event("fish-report-installed"));
  }
  async function install(f){
    if(f.size>12582912)throw Error("插件包最大 12 MiB，API 1 最大 384 KiB");
    const bytes=new Uint8Array(await f.arrayBuffer());
    let binary="";
    for(let i=0;i<bytes.length;i+=8192)binary+=String.fromCharCode(...bytes.subarray(i,i+8192));
    const zip=btoa(binary), {manifest:m,exists,inherits}=await api({action:"inspect",zip});
    if(m.integrated){alert("主程序已包含此修复，无需安装");return}
    if(confirm(summary(m)+patchNotice(m)+"\nSHA-256\n"+m.sha256+"\n"+(inherits?"将保留原授权、启停状态和兼容设置，继续？":exists?"覆盖并停用当前插件？":"安装后默认停用，继续吗？")))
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
  const compact=matchMedia("(max-width:760px)");
  const fold=(p,title)=>{const d=el(p,"details");el(d,"summary",title);return d};
  const copy=x=>JSON.parse(JSON.stringify(x));
  const part=(p,cls)=>el(p,"div",null,cls);
  const dev=()=>localStorage.getItem("fish.plugin.dev")==="1";
  let selected="",discard=()=>true;
  dlg.oncancel=e=>{if(!discard())e.preventDefault()};
  dlg.addEventListener("close",()=>{discard=()=>true;selected=""});
  el(document.head,"style","#plug530{width:min(1080px,96vw);background:var(--mica,#f5f8fa);max-height:92dvh;scroll-padding-top:64px}\n#plug530 *{box-sizing:border-box;min-width:0}\n#plug530 [hidden],#plug530 .back640{display:none!important}\n#plug530 .pt{padding:12px 18px;border-bottom:1px solid var(--line);z-index:3;background:var(--layer)}\n#plug530 .pt>b{font-size:19px}\n#plug530 .hub640{padding:0 16px 5px}\n#plug530 .hub640>.pr>details{margin:0;padding:9px 12px}\n#plug530 .hub640>.pr>details[open]{flex:1 0 100%}\n#plug530 details{padding:12px;margin:10px 0}\n#plug530 details details{border:0;padding:7px 0}\n#plug530 .grid640{display:grid;grid-template-columns:minmax(310px,36%) minmax(0,1fr);gap:14px;margin:0 16px 16px}\n#plug530 .list640,#plug530 .detail640{max-height:calc(92dvh - 150px);overflow:auto;scrollbar-width:thin}\n#plug530 .list640{padding-right:4px}\n#plug530 .card640,#plug530 .detail640{padding:16px;background:var(--layer);border:1px solid var(--line);border-radius:14px}\n#plug530 .card640{margin:0 0 10px;padding:13px 14px}\n#plug530 .card640.current{border-color:var(--accent);box-shadow:inset 3px 0 var(--accent)}\n#plug530 .card640>.pr,#plug530 .detail640>.pr:first-child{margin:0}\n#plug530 .card640>.pr>b{font-size:15px;flex:1}\n#plug530 .card640 small{display:block;margin:4px 0 10px}\n#plug530 small.on640{color:var(--accent)}\n#plug530 .card640 .pr:last-child{margin-bottom:0}\n#plug530 .pr:empty,#plug530 .progress640:empty,#plug530 .quick640:empty{display:none}\n#plug530 .card640 button{font-size:13px;padding:7px 10px}\n#plug530 button.switch640{padding:3px;width:42px;height:24px;border-radius:20px;background:#84909c;border:none}\n#plug530 button.switch640::after{content:\"\";display:block;border-radius:50%;height:18px;width:18px;background:white}\n#plug530 button.switch640[aria-checked=true]{background:var(--accent)}\n#plug530 button.switch640[aria-checked=true]::after{margin-left:18px}\n#plug530 button:hover{border-color:var(--accent)}\n#plug530 .quick640{display:flex;align-items:center;gap:6px;flex-wrap:wrap}\n#plug530 .quick640 .pr{margin:0;gap:5px}\n#plug530 .quick640 select{max-width:140px}\n#plug530 .quick640 .settings640{margin-left:auto}\n#plug530 .detail640 h3{font-size:14px;margin:17px 0 7px}\n#plug530 .detail640 label{justify-content:space-between;margin:7px 0}\n#plug530 .detail640 label>input:not([type=checkbox]),#plug530 .detail640 label>select{width:min(220px,100%)}\n#plug530 .chips640{display:flex;gap:6px;flex-wrap:wrap}\n#plug530 .chips640 label,#plug530 .chips640 button{padding:8px 10px;border:1px solid var(--line);border-radius:10px;margin:0;font-size:13px}\n#plug530 .chips640 label:has(:checked),#plug530 [aria-pressed=true]{border-color:var(--accent);color:var(--accent)}\n#plug530 .sticky640{position:sticky;bottom:-16px;margin:14px -16px -16px;padding:12px 16px;background:var(--layer);border-top:1px solid var(--line);z-index:2}\n#plug530 .sticky640 button.primary{margin-left:auto;min-width:100px}\n#plug530 progress{width:100%;height:10px;accent-color:var(--accent);display:block}\n#plug530 .results601{max-height:23vh;overflow:auto}\n#plug530 .results601 p{margin:2px 0}\n#plug530 .stats640{display:grid;grid-template-columns:repeat(auto-fit,minmax(105px,1fr));gap:8px}\n#plug530 .stats640 div{background:var(--mica);border-radius:10px;padding:10px}\n#plug530 .stats640 b{font-size:19px;display:block}\n#plug530 .panel640{padding:12px 0;border-bottom:1px solid var(--line)}\n#plug530 .gallery640 img{display:block;max-width:100%;max-height:56vh;object-fit:contain;margin:auto}\n#plug530 .items640{max-height:230px;overflow:auto;margin:6px 0}\n#plug530 .items640 label{justify-content:flex-start}\n#plug530 .list640 input{max-width:100%}\n@media(max-width:760px){\n#plug530{width:100vw;max-width:100vw;max-height:96dvh;border-radius:16px}\n#plug530 .grid640{display:block;margin:0 10px 12px}\n#plug530 .list640,#plug530 .detail640{max-height:none;overflow:visible;padding-right:0}\n#plug530 .card640{padding:13px}\n#plug530 .detail640{padding:14px}\n#plug530 .detail640,#plug530.editing .list640,#plug530.editing .hub640{display:none}\n#plug530.editing .detail640:not([hidden]),#plug530.editing .back640{display:block!important}\n#plug530 .pt{padding:8px 12px}\n#plug530 .hub640{padding:0 10px}\n#plug530 .hub640>.pr b{font-size:14px}\n#plug530 .sticky640{bottom:-1px;margin:14px -14px -14px;padding:10px}\n#plug530 .card640:not(.current){border-color:var(--line)}\n#plug530 .card640.current{box-shadow:none}\n#plug530 button:not(.switch640){min-height:39px}\n#plug530 .detail640 label>input:not([type=checkbox]),#plug530 .detail640 label>select{flex:1 0 100%;width:100%}\n#plug530 .pr select{max-width:100%}\n}\n");
  function render(data,focus=selected){
    dlg.replaceChildren();dlg.classList.remove("editing");
    const nick=u=>(data.nicknames?.[u]||"账号")+" · "+u.slice(-4);
    const dirty=new Set();
    discard=()=>!dirty.size||confirm("放弃尚未保存的修改？");
    const top=row(dlg);top.classList.add("pt");
    const back=button(top,"‹ 返回",()=>{if(dirty.size){if(discard())render(data);return}dlg.classList.remove("editing");dlg.scrollTop=0});back.className="back640";
    el(top,"b","插件中心");
    const close=button(top,"关闭",()=>{if(discard())dlg.close()});
    const box=part(dlg,"hub640"),tools=row(box);
    el(tools,"b","已安装 "+data.plugins.length+"  ·  已注册 "+data.plugins.filter(x=>x.registration?.registered??x.active).length);
    for(const [id,why] of Object.entries(data.load_errors||{}))el(box,"p",id+" 兼容检查失败，已保留配置 · "+why);
    const browse=button(tools,"插件市场",()=>{market.open=!market.open;market.hidden=!market.open;if(market.open)market.scrollIntoView({block:"nearest"})},true);
    const menu=fold(box,"管理");
    tools.append(menu);
    const menuRow=row(menu);
    button(menuRow,"安装 ZIP",()=>{if(discard())choose(".zip",install)});
    button(menuRow,"刷新",async()=>{if(discard())render(await api())});
    button(menuRow,"全部停用",async()=>{if(discard()&&confirm("停用全部插件并退出插件进程？"))render(await api({action:"disable_all"}))}).disabled=!data.plugins.length;
    const doc=el(menuRow,"a","开发指南");doc.href="https://github.com/hyahua/fishdroid/blob/main/docs/插件开发指南.md";doc.target="_blank";doc.rel="noopener";
    const develop=field(menuRow,"开发者模式",{type:"boolean"},dev(),v=>{
      if(!discard()){develop.checked=!v;return}
      localStorage.setItem("fish.plugin.dev",v?"1":"0");render(data);
    });
    const ex=data.execution;
    if(ex){
      const command=async(uid,kind,extra={})=>{
        if(!discard())return;
        const value=await api({action:"execution",kind,uid,confirmed:true,...extra});
        render(value);
        const result=dlg.querySelector(".flow700");if(result)result.open=true;
      };
      const review=ex.transactions.filter(t=>t.stage==="review").length+ex.pending.filter(t=>t.stage==="review").length;
      const work=fold(box,review?"有 "+review+" 笔操作待核对":"协作与任务");
      work.classList.add("flow700");work.open=review>0;
      work.style.cssText="max-width:100%;overflow-wrap:anywhere";
      const line=(p)=>{const r=row(p);r.style.cssText="flex-wrap:wrap;gap:6px;max-width:100%";return r};
      el(work,"small","按游戏机器人自动分组。手动分组请为协作账号填写同一名称。限额留空表示未设置，填 0 表示禁止。");
      if(ex.broken)el(work,"p","执行记录异常。已暂停相关操作，请从可信备份恢复。");
      const input=(p,key,v,type="text")=>{
        const a=el(p,"label",key+" ");const i=el(a,"input");i.type=type;i.value=v??"";
        i.style.cssText="width:112px;max-width:100%";i.oninput=()=>dirty.add("execution");return i;
      };
      for(const u of data.accounts){
        const d=fold(work,nick(u)+" · "+(ex.groups[u]?.slice(7)||"自动分组"));
        const amt=ex.amounts?.[u];
        if(amt)el(d,"small","升级预留 "+amt.reserve+" · 今日已核实收入 "+amt.incoming+" · 已赠送 "+amt.outgoing);
        const r=line(d),g=input(r,"协作组",ex.groups[u]?.slice(7));
        button(r,"保存分组",async()=>{
          if(!confirm("修改 "+nick(u)+" 的协作范围？请先核对游戏区服和已授权的转账账号。"))return;
          dirty.delete("execution");await command(u,"domain",{value:g.value.trim()});
        });
        const cap=line(d),fields={};
        for(const [k,label] of Object.entries({once:"单笔金币",daily:"每日金币",count:"每日赠送次数"})){
          fields[k]=input(cap,label,ex.limits[u]?.[k],"number");fields[k].min=0;
        }
        button(cap,"保存限额",async()=>{
          const value={};
          for(const [k,v] of Object.entries(fields))if(v.value!=="")value[k]=Number(v.value);
          if(!confirm("确认更改 "+nick(u)+" 的赠送限额？"))return;
          dirty.delete("execution");await command(u,"limit",{value});
        });
        const points={};
        for(const x of data.plugins.filter(x=>x.active&&x.config.mode==="takeover"&&x.config.accounts.includes(u))){
          const m=x.manifest;
          if(m.api_version!==5)continue;
          for(const [k,t] of Object.entries(m.flows||{})){
            if(t.stage==="replace")(points[t.point]??=[]).push([m.id+":"+k+":"+m.sha256,m.name+" · "+(t.label||k)]);
          }
        }
        for(const [point,choices] of Object.entries(points)){
          const lineEl=line(d);el(lineEl,"b",point);
          const select=el(lineEl,"select");
          for(const [id,t] of [["","本体默认"],...choices])el(select,"option",t).value=id;
          select.value=ex.routes[u]?.[point]||"";
          button(lineEl,"应用接管",async()=>{if(confirm("允许所选策略替换 "+point+"？可能改变收竿及发送行为。"))await command(u,"route",{point,key:select.value})});
        }
      }
      if(data.accounts.length){
        const auto=fold(work,"插件自动更新");
        el(auto,"small","默认关闭。空闲时每小时检查一次，同一签名且授权范围未扩大时自动更新。");
        for(const x of data.plugins.filter(x=>x.manifest.signed&&x.manifest.trusted&&!x.manifest.integrated)){
          const id=x.manifest.id,on=!!ex.updates?.[id],r=line(auto);
          el(r,"span",x.manifest.name);
          button(r,on?"关闭自动更新":"启用自动更新",async()=>{
            if(on||confirm("仅对 "+x.manifest.name+" 启用兼容版本自动更新？"))
              await command(data.accounts[0],"updates",{plugin:id,value:!on});
          });
        }
      }
      const stages={waiting:"等待信号",interrupted:"执行中断，需核对",queued:"待执行",executing:"执行中",review:"待核对",confirmed:"已提交确认",confirm_ready:"等待确认",confirm_sent:"已提交确认",sent:"已发送",verify:"核对余额",complete:"已完成",resolved:"人工核对完成",planned:"已计划",rejected:"已拒绝",ready:"等待执行",failed:"失败",paused:"暂停"};
      for(const x of [...ex.transactions,...ex.pending].reverse()){
        const r=line(work),u=x.payer||x.uid;
        el(r,"span",nick(u)+(x.recipient?" → "+nick(x.recipient)+" · "+x.amount+" 金币":" · "+x.plugin)+" · "+(stages[x.stage]||x.stage)+" "+(x.reason||""));
        if(x.stage==="review")button(r,"人工核对",async()=>{
          if(confirm("已在游戏中核实双方余额与记录？解除冻结不会补发该笔操作。"))await command(u,"resolve",{id:x.token||x.id});
        });
      }
      for(const task of ex.jobs){
        const r=line(work);el(r,"span",nick(task.uid)+" · "+task.plugin+" · "+(stages[task.state]||task.state));
        for(const [kind,title] of [...(task.state==="ready"?[["pause","暂停"]]:task.state==="paused"?[["resume","继续"]]:[]),["cancel","取消任务"]])
          button(r,title,()=>command(task.uid,kind,{id:task.id}));
      }
      button(line(work),"刷新状态",async()=>{if(discard()){render(await api());dlg.querySelector(".flow700").open=true}});
      if(dev()){
        const apiList=fold(work,"API 浏览器 · v5");
        el(apiList,"p",Object.entries(data.capabilities||{}).map(([k,v])=>k+" v"+v).join(" · "));
        for(const [n,specs] of Object.entries(ex.services))for(const [k,s] of Object.entries(specs))
          el(apiList,"p",n+"."+k+" v"+s.version+" "+JSON.stringify(s));
        const trace=fold(work,"流程调试");
        for(const t of [...ex.trace].reverse())el(trace,"p",nick(t.uid)+" · "+t.plugin+" / "+t.point+" · "+t.action+" · "+t.ms+"ms");
      }
    }

    const sorted=fold(menu,"执行顺序");
    el(sorted,"small","优先级高的先执行。同优先级可上下移动。");
    const logs=fold(menu,"运行诊断");
    el(logs,"p","工作进程"+(data.worker?"运行中":"未启动")+"\n"+(data.logs.slice().reverse().map(v=>v.join("  ")).join("\n")||"暂无日志"));
    el(menu,"small","插件可运行 Python 代码。请只安装可信来源的插件。");

    if(data.features){
      const section=el(box,"details");
      section.className="routes640";el(section,"summary","功能接管");
      if(!data.providers?.length&&!Object.keys(data.routes||{}).length)menu.append(section);
      el(section,"p","先启用接管模式的插件，再为授权账号选择策略。插件停用、版本变化或响应超时时恢复内置逻辑。");
      const owner=el(row(section),"select");
      owner.add(new Option("全局默认","*"));
      for(const u of data.accounts)owner.add(new Option(nick(u),u));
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
            if(dirty.size)throw Error("请先保存设置");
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

    const market=el(box,"details");market.hidden=true;el(market,"summary","插件市场 · 官方签名包");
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
      if(!discard())return;
      const {manifest:m,inherits}=await marketRequest({id,action},name);
      if(m.integrated){alert("此修复已集成");return}
      const old=data.plugins.find(x=>x.manifest.id===id);
      if(old?.manifest.sha256===m.sha256){alert("已安装相同版本");return}
      if(confirm(summary(m)+patchNotice(m)+"\n"+(inherits?"同一签名且授权兼容，保留原启用状态。":old?"本地版本 "+old.manifest.version+"。覆盖后需重新授权。":"安装后默认停用。")+"\nSHA-256 "+m.sha256+"\n继续？"))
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
          if(m.integrated)el(line,"small","已集成，无需安装");
          else if(m.compatible===false)el(line,"small","请升级主程序，最低 v"+m.min_core_version);
          else if(old&&m.sha256===old.sha256)el(line,"small","已是最新");
          else if(old&&m.version&&ver(old.version)>ver(m.version))el(line,"small","本地版本更高");
          else button(line,!old?"查看并安装":old.version===m.version?"查看同版本变更":"检查更新",()=>retrieve(m.id,"download",m.name),!!old);
        }
      }catch(e){versions.textContent=e.message}
      finally{refresh.disabled=false}
    }
    market.ontoggle=()=>{
      market.hidden=!market.open;if(market.open&&!versions.textContent)loadMarket(false);
    };
    const list=data.plugins.sort((a,b)=>b.config.priority-a.config.priority||a.config.order-b.config.order);
    const ids=list.map(x=>x.manifest.id);

    async function move(i,j){
      if(i<0||j<0||j>=list.length||i===j)return;
      if(list[i].config.priority!==list[j].config.priority)throw Error("先将两个插件设为相同优先级");
      const next=ids.slice();next.splice(j,0,...next.splice(i,1));
      if(discard())render(await api({action:"order",ids:next}));
    }
    const grid=part(dlg,"grid640"),rail=part(grid,"list640");
    const screens=new Map();
    function openCard(id,show=true){
      if(!screens.has(id))return;
      if(id!==selected&&dirty.size&&!dirty.has(id)){
        alert("请先保存或撤销当前插件的修改");return false;
      }
      selected=id;
      for(const [key,pair] of screens){
        pair.card.hidden=key!==id;pair.tile.classList.toggle("current",key===id);
      }
      if(show){dlg.classList.add("editing");dlg.scrollTop=0;screens.get(id).card.scrollTop=0}
      return true;
    }
    if(!list.length){
      el(rail,"h3","还没有安装插件");el(rail,"p","从插件市场选择需要的功能。");
      button(rail,"浏览插件",()=>browse.click(),true);
    }
    list.forEach(({manifest:m,config,stats,active,pending,panel,delivery,queued,busy,previous,item_status,ui,registration:reg},i)=>{
      const id=m.id,tile=part(rail,"card640"),card=part(grid,"detail640");
      card.dataset.plugin=id;tile.dataset.entry=id;card.hidden=true;
      screens.set(id,{tile,card});
      const head=row(tile),name=el(head,"b",m.name);name.style.cursor="pointer";name.onclick=()=>openCard(id);
      const detail=row(card),title=el(detail,"b",m.name);
      el(detail,"small","v"+m.version);
      const enabled=!!config.enabled;
      const label=reg?reg.reason+(reg.state==="registered"&&config.accounts.length?" · "+reg.accounts.length+"/"+config.accounts.length+" 个账号":""):(active?"已注册":pending?"待重启":enabled?"等待依赖":"未启用");
      const state=el(tile,"small",label,reg?["bound","registered"].includes(reg.state)?"on640":"":active?"on640":"");
      if(reg&&["partial","unbound","waiting","fallback","incompatible","bound"].includes(reg.state)){
        el(card,"p",reg.reason);
        for(const uid of config.accounts){
          const bound=reg.features[uid]||[];
          el(card,"small",(data.nicknames?.[uid]||"尾号 "+uid.slice(-4))+" · "+(bound.map(k=>k==="item_rules"?"道具规则":data.features?.[k]||k).join("、")||(reg.accounts.includes(uid)?"未接管":"待授权")));
        }
      }
      const quick=part(tile,"quick640"),task=part(tile,"progress640");
      const prefs=button(quick,"设置",()=>openCard(id));prefs.className="settings640";
      const line=row(sorted);el(line,"span",config.priority+" · "+m.name);
      for(const [n,text] of [[-1,"上移"],[1,"下移"]]){
        button(line,text,()=>move(i,i+n)).disabled=list[i+n]?.config.priority!==config.priority;
      }
      const switcher=button(head,"",async()=>{
        if(togglePond)return togglePond();
        if(dirty.size)throw Error("请先保存设置");
        if(!enabled&&!config.accounts.length&&!config.auto_accounts&&m.scope!=="global"){
          openCard(id);want.checked=draft.enabled=true;mark();hint.textContent="选择生效账号后，保存并启用。";return;
        }
        draft.enabled=!enabled;want.checked=draft.enabled;
        try{await saveDraft()}finally{want.checked=draft.enabled=enabled}
      });
      switcher.className="switch640";switcher.setAttribute("role","switch");
      switcher.setAttribute("aria-label","启用"+m.name);
      switcher.setAttribute("aria-checked",String(enabled));
      switcher.disabled=!!(m.integrated||m.compat_error);
      let togglePond=null;
      if(m.ui?.description)el(card,"p",m.ui.description);
      if(m.compat_error){
        button(card,"卸载插件",async()=>{if(discard()&&confirm("卸载 "+m.name+"？"))render(await api({action:"remove",id,purge:false}))});
        return;
      }
      if(m.integrated){
        el(card,"p","主程序已包含此修复，可直接卸载旧补丁。");
        button(card,"卸载补丁",async()=>{if(discard()&&confirm("卸载 "+m.name+"？"))render(await api({action:"remove",id,purge:false}))});
        return;
      }

      function pondExclusions(saveList){
        const label=el(card,"label","鱼塘群黑名单");
        label.style.display="block";
        const box=el(label,"textarea");
        box.rows=3;box.maxLength=4096;
        box.style.cssText="display:block;width:100%;box-sizing:border-box;resize:vertical;margin:6px 0";
        box.placeholder="每行一个群号，也可用空格或逗号分隔";
        box.value=config.settings.pond_blacklist||"";
        const original=box.value;
        el(card,"small","定时、主动和补查均跳过这些群。留空并保存即可清除。");
        const saveListButton=button(row(card),"保存黑名单",saveList);
        const changed=()=>box.value!==original;
        box.oninput=()=>{if(changed())dirty.add(id);else dirty.delete(id)};
        return {box,changed,lock:on=>{box.disabled=saveListButton.disabled=on}};
      }
      if(m.pond_ui && m.pond_bridge){
        const key="pond_query", spec=m.actions[key], request={id,confirm:m.sha256};
        const targets=config.accounts.filter(u=>data.accounts.includes(u));
        const names=ids=>ids.map(nick).join("、")||"无可用账号";
        const ready=active&&enabled&&config.mode==="enhance"&&targets.length>0;
        const label=el(row(card),"label","每日查询时间（北京时间） ");
        const clock=el(label,"input");clock.type="time";clock.max="23:44";clock.min="00:00";
        const saved=config.settings.pond_time||"00:00";clock.value=saved;
        el(card,"small",m.ui.fields.pond_time.hint);
        const exclusions=pondExclusions(()=>save(enabled));
        const report=el(card,"p");report.style.whiteSpace="pre-wrap";report.setAttribute("role","status");
        const cells=part(card,"stats640");
        const compact=el(task,"small");compact.setAttribute("aria-live","polite");
        const meter=el(task,"progress");meter.max=100;
        const run=el(quick,"button",spec.label,"primary");run.type="button";run.dataset.key=key;
        const stop=el(quick,"button","停止查询");stop.type="button";stop.hidden=true;
        quick.append(prefs);
        let running=busy, sending=false, timer, stoppable=false;
        function lock(){
          run.disabled=!ready||sending||running;
          clock.disabled=running||sending;
          exclusions.lock(running||sending);
          stop.disabled=sending;
          stop.hidden=!stoppable;
          switcher.disabled=sending;
          remove.disabled=sending||running;
        }
        function paint(info){
          running=!!info.running;stoppable=running&&info.stoppable;
          const text=info.stage||"";
          report.textContent=text||(!enabled?"启用后自动选择在线账号。":"等待查询");
          compact.textContent=text.split("\n")[0]||"";
          meter.hidden=!running;
          if(info.ui?.progress!=null)meter.value=info.ui.progress;else meter.removeAttribute("value");
          cells.replaceChildren();
          for(const r of info.ui?.stats||[]){
            const cell=part(cells,"");el(cell,"small",r.label);el(cell,"b",r.value);
          }
          state.textContent=running?"查询中":reg&&enabled&&!reg.registered?reg.reason:!enabled?"未启用":ready?"自动选号 · "+targets.length+" 个授权账号":"请检查账号授权";
          lock();clearTimeout(timer);
          if(running)timer=setTimeout(poll,1800);
        }
        async function poll(){
          if(!card.isConnected||!dlg.open)return;
          try{
            const info=await api({action:"action_status",id});
            if(!info.running){
              const entry=(await api()).plugins.find(x=>x.manifest.id===id);
              if(entry)paint({running:entry.busy,stage:entry.panel,ui:entry.ui});
            }else paint(info);
          }catch(e){compact.textContent=e.message;timer=setTimeout(poll,3500)}
        }
        async function act(action){
          if(sending||dirty.size){alert("请先保存修改");return}
          if(action==="action_start"&&!confirm(spec.label+" · 自动选择可用账号\n授权范围："+names(targets)+"\n"+spec.hint+"\n确认执行？"))return;
          sending=true;lock();
          try{
            const options=action==="action_start"?{...request,key,accounts:config.accounts}:{id};
            paint(await api({...options,action}));
          }catch(e){alert(e.message);await poll()}
          finally{sending=false;lock()}
        }
        run.onclick=()=>act("action_start");
        stop.onclick=()=>act("action_stop");
        async function save(next){
          if([...dirty].some(k=>k!==id))throw Error("请先保存其他设置");
          if(!clock.value||!clock.checkValidity())throw Error("时间范围为 00:00 至 23:44");
          const accounts=enabled?targets:data.accounts;
          if(next&&!enabled){
            if(!accounts.length)throw Error("请先在主程序配置账号");
            if(!confirm("启用自动查鱼塘 · 增强模式\n授权账号："+names(accounts)+"\n"+spec.hint+"\n每天按北京时间查询，已过设定时间可能立即补查。确认启用？"))return;
          }
          if(!next&&running&&!confirm("停用并中断当前任务？已经发出的消息无法撤回。"))return;
          sending=true;lock();
          try{
            const editing=dlg.classList.contains("editing");
            render(await api({...request,action:"pond_save",time:clock.value,enabled:next,accounts,pond_blacklist:exclusions.box.value}),id);
            if(editing)dlg.classList.add("editing");
          }
          finally{sending=false;lock()}
        }
        togglePond=()=>save(!enabled);
        clock.onchange=async()=>{try{await save(enabled)}catch(e){clock.value=saved;alert(e.message)}};
        const remove=button(row(card),"卸载",async()=>{
          if(discard()&&confirm("卸载 "+m.name+"？"))render(await api({action:"remove",id,purge:false}));
        });
        paint({running:busy,stage:panel,ui});
        if(busy)setTimeout(poll,0);
        return;
      }
      if(m.pond_bridge && m.schema.pond_time){
        const ready=config.settings.pond_time!==undefined;
        title.textContent=m.name+" · "+(active&&ready?"已启用":active?"待确认新设置":"已停用");
        const line=row(card), label=el(line,"label");
        const toggle=el(label,"input");toggle.type="checkbox";toggle.checked=!!config.enabled;
        label.append(" 启用自动查鱼塘");
        const clockLabel=el(line,"label","查询时间（北京时间） ");
        const clock=el(clockLabel,"input");clock.type="time";clock.value=config.settings.pond_time||"00:00";
        const status=el(card,"p",panel||"");status.style.whiteSpace="pre-wrap";
        el(card,"small","23:45 起继承全局 B 群的账号收竿后暂停，查完后恢复。默认零点过 5 秒查询。跳过黑名单群，收齐后逐张识别，缺图或同图两次识别失败时补查一次。主动查询换群后会按各账号的升塘金额重新升级。");
        const request={id,confirm:m.sha256};
        let saved=clock.value, enabled=toggle.checked, confirmed=ready;
        const exclusions=pondExclusions(save);
        exclusions.lock(busy);
        const run=el(row(card),"button","主动查鱼塘","primary");run.type="button";
        run.onclick=async()=>{
          run.disabled=true;
          try{
          if(exclusions.changed())throw Error("请先保存黑名单");
          const data=await api({...request,action:"pond_manual"});
          show(data);
          }catch(e){alert(e.message);run.disabled=false}
        };
        run.disabled=!enabled||!ready||busy;
        function show(data){
          const item=data.plugins.find(x=>x.manifest.id===id);
          if(!item||!card.isConnected)return;
          status.textContent=item.panel||(item.busy?"正在等待收竿":"已保存");
          exclusions.lock(item.busy);
          run.disabled=!item.active||item.busy;
          if(item.busy)setTimeout(async()=>{if(card.isConnected&&dlg.open)try{show(await api())}catch(e){status.textContent=e.message}},2500);
        }
        async function save(){
          toggle.disabled=clock.disabled=run.disabled=true;
          try{
            if([...dirty].some(k=>k!==id))throw Error("请先保存设置");if(!clock.value)throw Error("请选择查询时间");
            if(toggle.checked&&(!confirmed||!enabled)&&!confirm("允许合并本机已配置、启用且非干跑的在线账号群列表，向含钓鱼机器人的群去重发送「查看鱼塘」，漏查或识别异常时补查一次，修改全局 B 群，并由非管理员账号私信管理员排行？主动查询换群会按账号升塘金额执行升级，即使日常升塘关闭。"))return;
            const next=await api({...request,action:"pond_save",enabled:toggle.checked,time:clock.value,pond_blacklist:exclusions.box.value});
            saved=clock.value;enabled=toggle.checked;confirmed=true;
            title.textContent=m.name+" · "+(enabled?"已启用":"已停用");
            render(next,id);
          }catch(e){alert(e.message)}
          finally{
            toggle.checked=enabled;clock.value=saved;
            toggle.disabled=clock.disabled=false;run.disabled=!enabled||!confirmed;
          }
        }
        toggle.onchange=clock.onchange=save;
        if(!ready&&enabled)status.textContent="旧版设置仍在运行，请关闭后重新启用以确认新设置。";
        togglePond=async()=>{if(dirty.size)throw Error("请先保存设置");toggle.checked=!enabled;await save();switcher.setAttribute("aria-checked",String(enabled));state.textContent=enabled?"运行中 · 自动协调":"未启用";openCard(id)};
        if(enabled&&ready)button(quick,"主动查鱼塘",()=>{if(openCard(id))run.click()});
        button(row(card),"卸载",async()=>{if(discard()&&confirm("卸载 "+m.name+"？"))render(await api({action:"remove",id,purge:false}))});
        quick.append(prefs);if(busy)show(data);
        return;
      }
      const activeIds=config.accounts.filter(u=>data.accounts.includes(u));
      const hasPanel=m.permissions.includes("panel"),hasPage=m.permissions.includes("custom_page");
      const quickKeys=m.ui?.quick??[...Object.keys(m.actions||{}),...(hasPage?["$page"]:hasPanel&&!m.memory_binding?["$panel"]:[])];
      const primary=row(card);
      const panelBox=part(card,"panel640");panelBox.hidden=true;
      const host=(key)=>quickKeys.includes(key)?quick:primary;
      const accountPicker=p=>{
        const select=el(p,"select");select.setAttribute("aria-label","选择账号");
        for(const u of activeIds)select.add(new Option(nick(u),u));
        select.hidden=activeIds.length<=1;return select;
      };
      if(item_status)el(card,"p",item_status);
      if((m.bindings?.item_rules===2||m.memory_binding)&&active&&activeIds.length){
        const showItems=()=>{if(!openCard(id))return;panelBox.hidden=false};
        button(quick,"道具管理",showItems);
        const line=row(panelBox),sel=accountPicker(line);
        button(line,"打开道具管理",()=>{
          if(!window.ItemListUI)throw Error("请先刷新控制台");
          if(!discard())return;
          const token=new URLSearchParams(location.search).get("token")||localStorage.getItem("fishing.token")||"";
          dlg.close();window.ItemListUI.open({token,uin:sel.value,scope:"account",toast:msg=>window.FD?.toast?.(msg),onSaved:()=>window.FD?.refreshStatus?.()});
        },true);
        el(panelBox,"small","刚启用或停用后，请刷新控制台加载最新道具规则。");
      }
      if(m.schema.whitelist?.type==="string")button(quick,"购买清单",()=>{
        openCard(id);card.querySelector('[data-field="whitelist"] input')?.focus();
      });
      if(active&&hasPage){
        button(host("$page"),"打开插件页面",async()=>{
          if(!openCard(id))return;panelBox.hidden=false;
          const content=await api({action:"page",id});
          frame.replaceChildren();
          const page=el(frame,"iframe");
          page.title=m.name;page.sandbox="allow-scripts";
          page.style.cssText="border:0;width:100%;height:350px;border-radius:12px;background:white";
          const ctx=JSON.stringify({panel:content.panel,widget:content.widget}).replaceAll("<","\\u003c");
          page.srcdoc='<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; img-src data:; style-src \'unsafe-inline\'; script-src \'unsafe-inline\'; base-uri \'none\'; form-action \'none\'"><script>window.pluginData='+ctx+';<\/script>'+content.html;
        }).dataset.pluginPage=id;host("$page").lastChild.dataset.key="$page";
      }
      const frame=part(panelBox,"frame640");
      if(hasPanel&&active){
        if(delivery)el(panelBox,"p",delivery);
        const statsBox=part(panelBox,"statsBox640"),msg=el(panelBox,"p",panel||""),line=row(panelBox);
        msg.style.whiteSpace="pre-wrap";msg.style.overflowWrap="anywhere";
        function paint(v={}){
          statsBox.replaceChildren();
          if(v.stats?.length){
            const cards=part(statsBox,"stats640");
            for(const r of v.stats){const cell=part(cards,"");el(cell,"small",r.label);el(cell,"b",r.value)}
          }
          if(v.chart?.length){
            const max=Math.max(1,...v.chart.map(r=>Math.abs(r.value)));
            for(const r of v.chart){el(statsBox,"small",r.label+"  "+r.value);const bar=el(statsBox,"progress");bar.max=max;bar.value=Math.abs(r.value)}
          }
          if(v.progress!=null){el(statsBox,"small",v.progress+"%");const bar=el(statsBox,"progress");bar.max=100;bar.value=v.progress}
        }
        paint(ui);
        const gallery=part(panelBox,"gallery640");
        let revision=0;
        async function refreshPanel(query){
          const seq=++revision;
          if(query)await api({action:"panel",id,uid:query});
          for(let j=0;j<40&&seq===revision&&dlg.open&&card.isConnected;j++){
            const info=(await api()).plugins.find(x=>x.manifest.id===id);
            if(!info?.active||seq!==revision)return;
            paint(info.ui);
            msg.textContent=(info.busy||info.queued?"处理中… ":"")+(info.panel||"");
            if(!info.busy&&!info.queued)break;
            await new Promise(r=>setTimeout(r,1200));
          }
          const files=(await api({action:"files",id})).files.filter(n=>/^[\w-]{1,100}\.png$/.test(n));
          if(seq!==revision)return;
          gallery.replaceChildren();
          if(!files.length)return;
          const bar=row(gallery),pick=el(bar,"select"),image=el(gallery,"img");pick.setAttribute("aria-label","预览文件");
          for(const f of files)pick.add(new Option(f,f));
          let order=0;
          async function show(index){
            pick.selectedIndex=(index+files.length)%files.length;
            const file=pick.value,key=++order;
            const {blob}=await window.fishTransfers.read("/api/plugins?"+new URLSearchParams({id,file}),file);
            if(key!==order||!gallery.isConnected||seq!==revision)return;
            const link=URL.createObjectURL(blob);
            image.onload=image.onerror=()=>URL.revokeObjectURL(link);image.alt=file;image.src=link;
          }
          pick.onchange=()=>show(pick.selectedIndex).catch(e=>alert(e.message));
          if(files.length>1){button(bar,"上一张",()=>show(pick.selectedIndex-1));button(bar,"下一张",()=>show(pick.selectedIndex+1))}
          await show(0);
        }
        if(m.events.includes("on_panel")&&activeIds.length){
          const sel=accountPicker(line);
          button(line,"执行查询",()=>refreshPanel(sel.value),true);
        }
        button(line,"刷新结果",()=>refreshPanel());
        button(host("$panel"),m.schema.style?"查看鱼获":"查看结果",async()=>{
          if(!openCard(id))return;panelBox.hidden=false;await refreshPanel();
        }).dataset.key="$panel";
        if(ui&&Object.keys(ui).length)panelBox.hidden=false;
      }

      const editor=el(card,"form",null,"edit640");editor.onsubmit=e=>{e.preventDefault();saveBtn.click()};
      const reviewed=m.signed&&m.trusted;
      const autoEligible=reviewed&&["better_items","angler_digest"].includes(id);
      const reportAddress=reviewed&&m.permissions.includes("send_group")&&m.schema.channel&&m.schema.group_id;
      let draft,want,hint,saveBtn;
      function mark(){
        dirty.add(id);
        if(hint)hint.textContent="有未保存的修改";
        if(saveBtn)saveBtn.textContent=draft.enabled&&!enabled?"保存并启用":"保存";
      }
      function clean(src){
        const accounts=[...new Set((src.accounts||[]).filter(u=>data.accounts.includes(u)))];
        const keep=obj=>Object.fromEntries(Object.entries(obj||{}).filter(([uid])=>accounts.includes(uid)));
        return copy({enabled:!!src.enabled,accounts,mode:src.mode||m.mode,priority:src.priority??m.priority,
          settings:src.settings||{},overrides:keep(src.overrides),groups:keep(src.groups),
          ...(autoEligible?{auto_accounts:!!src.auto_accounts}:{})});
      }
      async function saveDraft(){
        if([...dirty].some(x=>x!==id))throw Error("请撤销其他插件未保存的修改");
        const next=clean(draft);
        if(reportAddress&&next.enabled&&next.settings.channel==="群聊"){
          const address=String(next.settings.group_id||"").trim();
          if(!/^[1-9][0-9]{4,11}$/.test(address))throw Error("请填写正确的接收群号");
          next.settings.group_id=address;
        }
        if(next.enabled&&!next.accounts.length&&!next.auto_accounts&&m.scope!=="global")throw Error("请选择生效账号");
        if(!editor.checkValidity()){
          openCard(id);
          for(const node of editor.querySelectorAll(":invalid")){
            for(let d=node.closest("details");d;d=d.parentElement.closest("details"))d.open=true;
          }
          editor.reportValidity();throw Error("请检查设置中的数字和范围");
        }
        const before=clean(config);
        const scope=x=>JSON.stringify([x.accounts.slice().sort(),x.groups,x.mode,
          ...[m.group_reply_setting,m.report_bridge?"host_compat":null].filter(Boolean).map(k=>x.settings[k]??specs[k]?.default)]);
        const publicReply=!!(m.report_bridge&&(next.settings.host_compat??specs.host_compat?.default)==="安装并允许全群回复")||
          !!(m.group_reply_setting&&next.settings[m.group_reply_setting]);
        if(next.enabled&&(!enabled||scope(before)!==scope(next)||m.permissions.includes("transfer_coins")&&JSON.stringify([before.settings,before.overrides])!==JSON.stringify([next.settings,next.overrides]))){
          const targets=next.accounts.map(u=>nick(u)+(m.permissions.includes("transfer_coins")?" · A群 "+(ex?.targets?.[u]?.[0]||"未配置"):"")+(next.groups[u]?"（"+(next.groups[u].join("、")||"无群")+"）":"")).join("、");
          const off=list.filter(x=>x.config.enabled&&m.supersedes?.includes(x.manifest.id)).map(x=>x.manifest.name);
          const notice=off.length?"\n将同时停用「"+off.join("」「")+"」，保留设置和数据。":"";
          if(!reviewed){
            if(!confirm(summary(m)+notice+"\n生效账号  "+(targets||"仅全局")+(publicReply?"\n允许在授权群范围以外的原群回复查询，请检查黑名单。":"")+"\n"+modes[next.mode]+"模式，确认授权？"))return;
          }else if(off.length&&!confirm("启用「"+m.name+"」"+notice+"继续吗？"))return;
        }
        const updated=await api({action:"save",id,config:next,confirm:m.sha256});
        dirty.delete(id);render(updated,id);
        if(next.enabled&&next.mode==="takeover"&&updated.providers?.some(v=>v.plugin===id)){
          const route=dlg.querySelector(".routes640");
          if(route&&(reviewed||confirm("插件已启用。现在选择要接管的功能和账号？"))){
            route.open=true;route.scrollIntoView({block:"start"});
          }
        }
      }
      const specs=m.schema,layout=m.ui||{};
      const defaultGroups=[
        {title:"日报",fields:["daily","hour","push"]},
        {title:"常用设置",fields:["style","nickname","reply_image","whitelist"]},
        {title:"更多选项",advanced:true,fields:["keep_days","host_compat","blacklist_groups","result_group_b","panel_period","aliases","auto_ocr",...(m.memory_binding?["install_patch","restore_patch"]:[])]}
      ];
      const groups=layout.groups||defaultGroups;
      const rest=Object.keys(specs).filter(k=>!groups.some(g=>g.fields.includes(k)));
      const sections=[...groups,{title:"其他设置",fields:rest}];
      const control=(k,s)=>layout.fields?.[k]?.control||(
        k==="style"&&s.type==="select"?"style":k==="hour"&&s.type==="integer"&&s.max===23?"hour":
        k==="whitelist"&&s.type==="string"?"items":"");
      const display=(k,s)=>reportAddress&&k==="group_id"?"接收群号":layout.fields?.[k]?.label||({style:"海报样式",nickname:"游戏昵称",whitelist:"购买清单",hour:"日报时间（北京时间）"})[k]||s.label||k;
      function edit(src){
        editor.replaceChildren();draft=clean(src);
        const batch=row(editor);
        want=field(batch,"启用",{type:"boolean"},draft.enabled,v=>{draft.enabled=v;mark()});
        if(autoEligible)field(batch,"自动授权新账号",{type:"boolean"},!!draft.auto_accounts,v=>{draft.auto_accounts=v;mark()});
        el(batch,"b","生效账号");
        if(reviewed)el(editor,"small","启用即允许插件在所选账号使用全部声明权限。停用后停止执行。");
        const accounts=part(editor,"chips640");
        if(!data.accounts.length)el(accounts,"small","还没有可选账号");
        const checks=[];
        for(const u of data.accounts){
          const input=field(accounts,nick(u),{type:"boolean"},draft.accounts.includes(u),on=>{
            draft.accounts=draft.accounts.filter(a=>a!==u);if(on)draft.accounts.push(u);mark();refreshAccounts();individual();
          });
          input.title=u;checks.push(input);
        }
        for(const v of [true,false])button(batch,v?"全选":"清空",()=>{
          checks.forEach(c=>c.checked=v);draft.accounts=v?data.accounts.slice():[];mark();refreshAccounts();individual();
        });
        const common=part(editor,"common640");
        const advanced=fold(editor,"高级设置");
        const expert=row(advanced),keys=Object.keys(modes);
        field(expert,"优先级",{type:"integer",min:1,max:1000},draft.priority,v=>{draft.priority=v;mark()});
        if(!reviewed||draft.mode!==m.mode)field(expert,"模式",{type:"select",options:keys.slice(0,keys.indexOf(m.mode)+1).map(k=>modes[k])},modes[draft.mode],v=>{draft.mode=keys.find(k=>modes[k]===v);mark()});
        const extra=part(advanced,"extra640"),single=part(advanced,"single640");
        function refreshAccounts(){
          for(const sel of common.parentNode.querySelectorAll("select[data-account]")){
            const v=sel.value;
            sel.replaceChildren(new Option("未选择",""));
            for(const uid of draft.accounts)sel.add(new Option(nick(uid),uid));
            if(v&&!draft.accounts.includes(v))sel.add(new Option("未授权 · "+v.slice(-4),v));
            sel.value=v;
          }
        }
        const inherited=[];
        const value=(k,u)=>draft.overrides[u]?.[k]??draft.settings[k]??specs[k].default;
        function widget(holder,k,u){
          const s=specs[k],meta=layout.fields?.[k]||{},type=control(k,s);
          const group=part(holder,"option640");group.dataset.field=k;
          const local=!!u;
          const when=meta.when||(["hour","push"].includes(k)&&specs.daily?.type==="boolean"?{key:"daily",equals:true}:null);
          const refresh=()=>group.hidden=!!when&&value(when.key,u)!==when.equals;
          inherited.push(refresh);refresh();
          const area=part(group,"");
          const draw=()=>{
            area.replaceChildren();
            const own=local&&Object.hasOwn(draft.overrides[u]||{},k);
            if(local)field(area,display(k,s)+" · 单独设置",{type:"boolean"},own,v=>{
              if(v)(draft.overrides[u]??={})[k]=value(k,"");else delete draft.overrides[u][k];
              mark();draw();inherited.forEach(fn=>fn());
            });
            if(local&&!own){el(area,"small","继承 · "+String(value(k,"")));return}
            const label=local?"此账号":display(k,s);
            if(reportAddress&&k==="group_id")el(area,"small","可填写 A/B 以外的群。请确保发送账号已入群，群成员将看到报告。");
            const set=v=>{
              if(local)(draft.overrides[u]??={})[k]=v;else draft.settings[k]=v;
              mark();inherited.forEach(fn=>fn());
              if(!local)individual();
            };
            const v=value(k,u);
            if(m.report_bridge&&k==="host_compat"){
              field(area,"允许全群查询后在原群回复",{type:"boolean"},v==="安装并允许全群回复",on=>set(on?"安装并允许全群回复":"保持现状"));
            }else if(type==="style"){
              el(area,"small",label);const choices=part(area,"chips640");
              for(const opt of s.options){
                const pick=button(choices,opt,()=>{set(opt);draw()});pick.setAttribute("aria-pressed",String(opt===v));
              }
            }else if(type==="hour"||type==="account"){
              const sel=el(el(area,"label",label),"select");
              if(type==="hour")for(let h=0;h<24;h++)sel.add(new Option(String(h).padStart(2,"0")+":00",h));
              else{
                sel.dataset.account="1";sel.add(new Option("未选择",""));
                for(const uid of draft.accounts)sel.add(new Option(nick(uid),uid));
                if(v&&!draft.accounts.includes(v))sel.add(new Option("未授权 · "+String(v).slice(-4),v));
              }
              sel.value=v;sel.onchange=()=>set(type==="hour"?Number(sel.value):sel.value);
            }else{
              const input=field(area,label,s,v,set);
              if(type==="time")input.type="time";
              if(s.type==="string")input.maxLength=300;
              if(["integer","number"].includes(s.type))input.required=true;
              if(type==="items"){
                input.placeholder="道具编号，用逗号分隔";
                const picker=fold(area,"按名称选择道具"),search=el(picker,"input");
                search.type="search";search.placeholder="查找名称或编号";
                const options=part(picker,"items640");
                function populate(){
                  options.replaceChildren();
                  const ids=new Set(input.value.split(/[,，\s]+/).filter(Boolean));
                  for(const [iid,name] of Object.entries(data.items||{})){
                    if(!(iid+" "+name).includes(search.value.trim()))continue;
                    field(options,iid+"  "+name,{type:"boolean"},ids.has(iid),checked=>{
                      if(checked)ids.add(iid);else ids.delete(iid);
                      input.value=[...ids].join(",");set(input.value);
                    });
                  }
                }
                picker.ontoggle=()=>{if(picker.open)populate()};search.oninput=populate;
                input.addEventListener("input",()=>{if(picker.open)populate()});
              }
            }
            const help=meta.hint||s.hint;
            if(help)el(area,"small",help);
          };
          draw();
        }
        for(const g of sections){
          const fields=g.fields.filter(k=>Object.hasOwn(specs,k)&&!(m.report_bridge&&k==="result_group_b"));if(!fields.length)continue;
          const where=g.advanced?extra:common;
          el(where,"h3",g.title);
          for(const k of fields)widget(where,k,"");
        }
        const count=inherited.length;
        function individual(){
          const opened=Array.from(single.querySelectorAll("details[open]"),x=>x.dataset.uid);
          inherited.length=count;single.replaceChildren();
          if(!draft.accounts.length)return;
          const legacy=draft.accounts.some(u=>draft.groups[u]);
          if(reviewed&&!legacy&&!Object.values(specs).some(s=>s.scope!=="global"&&m.scope!=="global"))return;
          el(single,"h3",reviewed?"账号单独设置":"账号覆盖与群授权");
          if(!reviewed)el(single,"small","默认继承账号群范围。仅在需要限制时指定群。");
          else if(legacy)el(single,"small","已保留旧版限群设置，取消限制后可向其他指定群投递。");
          for(const u of draft.accounts){
            const sub=fold(single,nick(u)+(draft.groups[u]?" · 已限群":""));sub.dataset.uid=u;
            sub.open=opened.includes(u);
            if(m.api_version>=3&&(!reviewed||draft.groups[u])){
              const allowed=data.groups[u]||[];
              field(sub,"仅允许指定的群",{type:"boolean"},!!draft.groups[u],on=>{
                if(on)draft.groups[u]=allowed.slice();else delete draft.groups[u];mark();refreshAccounts();individual();
              });
              if(draft.groups[u]){
                const p=part(sub,"chips640");
                for(const gid of allowed)field(p,gid,{type:"boolean"},draft.groups[u].includes(gid),on=>{
                  const values=new Set(draft.groups[u]);if(on)values.add(gid);else values.delete(gid);draft.groups[u]=[...values];mark();
                });
              }
            }
            if(m.scope!=="global")for(const [k,s] of Object.entries(specs))if(s.scope!=="global")widget(sub,k,u);
          }
        }
        individual();
      }
      edit(config);


      const more=fold(card,"更多");
      const desc=fold(more,"权限和版本");el(desc,"p",summary(m)+"\nSHA-256 "+m.sha256);
      if(!m.signed)el(desc,"p","请在设备本地核准摘要后重载。");
      const debugInfo=fold(more,"运行诊断");el(debugInfo,"p","调用 "+(stats.calls||0)+" 次 · 异常 "+(stats.errors||0)+" 次 · 上次 "+(stats.ms||0)+" ms\n"+(data.logs.filter(x=>x[1]===id).reverse().map(v=>v.join("  ")).join("\n")||"暂无日志"));
      if(dev()){
      const debug=el(more,"details");el(debug,"summary","调试与日志");
      const tools=row(debug),log=el(debug,"pre");
      log.style.cssText="white-space:pre-wrap;max-height:260px;overflow:auto";
      const lines=()=>data.logs.filter(x=>x[1]===id).map(x=>x.join("  ")).reverse().join("\n");
      log.textContent=lines()||"尚无记录";
      button(tools,"导出日志",()=>{
        window.fishTransfers.save(new Blob([lines()],{type:"text/plain"}),id+".log");
      });
      if(active && config.accounts.length){
        const uid=el(tools,"select");config.accounts.forEach(u=>el(uid,"option",nick(u)).value=u);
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
      }
      const actions=row(more);
      if(previous)button(actions,"回滚上一版",()=>retrieve(id,"rollback"));
      button(actions,"恢复默认",()=>{edit({enabled:false,priority:m.priority,mode:m.mode});mark()});

      button(actions,"重载",async()=>{if(discard())render(await api({action:"reload",id}))}).disabled=!m.hot_reload;
      button(actions,"导出",()=>{
        window.fishTransfers.save(new Blob([JSON.stringify({id,config:clean(draft)})],{type:"application/json"}),id+".json");
      });
      button(actions,"导入",()=>choose(".json",async f=>{
        if(f.size>1048576)throw Error("配置过大");
        const obj=JSON.parse(await f.text());if(obj.id!==id)throw Error("插件 ID 不一致");
        edit({...obj.config,enabled:false});mark();
      }));
      button(actions,"卸载",async()=>{
        if(discard()&&confirm("卸载 "+m.name+"？"))render(await api({action:"remove",id,purge:confirm("同时删除运行数据？取消则保留数据。")}));
      });
      const bar=row(card);bar.classList.add("sticky640");
      hint=el(bar,"small",pending?"重启后生效":"");
      saveBtn=button(bar,"保存",saveDraft,true);
      button(bar,"撤销",()=>{edit(config);dirty.delete(id);hint.textContent="";saveBtn.textContent="保存"});
      const taskBox=part(card,"task640");
      primary.after(taskBox);
      if(m.api_version>=4 && Object.keys(m.actions||{}).length){
        const box=taskBox;
        const controls=part(card,"quick640"),progress=el(box,"p"),details=part(box,"results601"),meter=el(box,"progress");
        primary.after(controls);meter.hidden=true;
        const copies=[];
        const available=active && config.accounts.length && config.mode!=="observe";
        let timer,started=false,inFlight=false;
        for(const [key,spec] of Object.entries(m.actions)){
          const bar=row(controls);
          const choose=spec.scope==="account"?el(bar,"select"):null;
          if(choose)for(const uid of config.accounts)choose.add(new Option(nick(uid),uid));
          const start=button(bar,spec.label,async()=>{
            if(dirty.size)throw Error("请先保存修改，再执行操作");
            const accounts=choose?[choose.value]:config.accounts;
            const query={identity:"我是谁",record:"钓鱼记录",bag:"背包"}[spec.query];
            const prompt=[spec.label+" · "+accounts.length+" 个账号",spec.hint,
              query?"优先查询未抛竿的空闲账号，依次在授权群 A 中 @ 游戏机器人发送「"+query+"」":"",
              spec.policy?"可修改本账号策略 "+spec.policy:"",
              spec.write?.length?"可修改本插件设置 "+spec.write.map(k=>m.schema[k].label||k).join("、"):"",
              "确认执行？"].filter(Boolean).join("\n");
            if(!confirm(prompt))return;
            if(inFlight)return;openCard(id);started=true;inFlight=true;try{
            show(await api({action:"action_start",key,id,accounts,uid:choose?.value,confirm:m.sha256}));}finally{inFlight=false}
          },true);
          start.disabled=!available;
          if(quickKeys.includes(key)){
            const shortcut=button(quick,spec.label,()=>{if(!openCard(id))return;if(available&&!choose)start.click();else if(choose)choose.focus()},available);shortcut.dataset.slotAction=key;
            shortcut.dataset.key=key;copies.push(shortcut);
          }
        }
        const stop=button(box,"停止任务",async()=>show(await api({action:"action_stop",id})));
        stop.hidden=true;
        if(!available)progress.textContent="请先选择账号，保存并启用增强或接管模式。";
        async function poll(){
          if(!box.isConnected||!dlg.open||inFlight)return;
          try{show(await api({action:"action_status",id}))}
          catch(e){progress.textContent=e.message;controls.inert=actions.inert=editor.inert=bar.inert=false;stop.hidden=true}
        }
        function show(info){
          clearTimeout(timer);
          stop.hidden=!info.running;
          controls.inert=actions.inert=editor.inert=bar.inert=!!info.running;
          switcher.disabled=!!info.running;
          for(const c of copies)c.disabled=!!info.running;
          task.textContent=info.running?info.stage+" · "+info.rows.length+"/"+info.total:"";
          if(!info.total)return;if(info.running)started=true;
          meter.hidden=false;meter.max=info.total;meter.value=info.rows.length;
          progress.textContent=info.stage+" · "+info.rows.length+"/"+info.total+(info.current?" · "+nick(info.current):"");
          details.replaceChildren();
          let changed=false;
          for(const r of info.rows){
            el(details,"p",nick(r.uid)+" · "+r.message);
            if(started && !dirty.has(id) && r.patch && draft.accounts.includes(r.uid)){
              for(const [k,v] of Object.entries(r.patch)){
                if(draft.overrides[r.uid]?.[k]!==v){
                  (draft.overrides[r.uid]??={})[k]=v;
                  changed=true;
                }
              }
            }
          }
          if(changed){config.overrides=copy(draft.overrides);edit(draft)}
          if(!info.running&&started){
            started=false;
            api().then(all=>{
              const fresh=all.plugins.find(x=>x.manifest.id===id);
              if(fresh&&!dirty.has(id)&&card.isConnected){Object.assign(config,fresh.config);edit(config)}
            }).catch(e=>progress.textContent=e.message);
          }
          if(info.running)timer=setTimeout(poll,1200);
        }
        if(available)setTimeout(poll,0);
      }

      quick.append(prefs);
      for(const key of quickKeys){
        const node=Array.from(quick.children).find(b=>b.dataset.key===key);
        if(node)quick.insertBefore(node,prefs);
      }
    });
    if(list.length)openCard(screens.has(focus)?focus:ids[0],false);
    dlg.scrollTop=0;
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
        for(const item of data.slots||[]){
          const dest={account:"accounts",overview:"overview",navigation:"overview",items:"items",stats:"stats",settings:"settings",tasks:"overview",notice:"overview"}[item.slot];
          const parent=document.querySelector('[data-view="'+dest+'"]')||widgets;
          const entry=button(parent,item.label,async()=>{
            render(await api(),item.id);dlg.showModal();
            const tile=dlg.querySelector('[data-entry="'+item.id+'"]');
            tile?.querySelector(".settings640")?.click();
            const a=Array.from(tile?.querySelectorAll("[data-slot-action]")||[]).find(x=>x.dataset.slotAction===item.key);
            if(a)a.click();else dlg.querySelector('[data-plugin-page="'+item.id+'"]')?.click();
          });
          entry.dataset.pluginNav=item.id;
        }
        for(const page of data.pages||[]){
          const entry=el(nav.parentNode,"a",page.label);
          entry.dataset.pluginNav=page.id;entry.href="#plugins";
          entry.onclick=async e=>{
            e.preventDefault();
            try{
              render(await api());
              dlg.showModal();
              Array.from(dlg.querySelectorAll("[data-plugin-page]")).find(x=>x.dataset.pluginPage===page.id)?.click();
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
