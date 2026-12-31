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
  const inspector=document.createElement("details");
  inspector.className="lake-guide";
  inspector.innerHTML='<summary>运行诊断与竿次记录</summary><div style="white-space:pre-wrap;overflow-wrap:anywhere;max-height:320px;overflow:auto;line-height:1.8"></div><button type="button" class="btn">刷新诊断</button>';
  log.append(inspector);
  const panel=inspector.querySelector("div");
  let inspected="", seq=0;
  async function diagnose(){
    const id=++seq, uid=String(FD.S.uin);
    inspected=uid;
    panel.textContent="读取中…";
    try {
      const data=await FD.api("/api/diagnostics?uin="+encodeURIComponent(uid));
      if(id!==seq||uid!==String(FD.S.uin))return;
      const lines=["第 "+data.cycle+" 竿 · "+data.task+" · "+data.next,
        "用药　"+data.potion, "丢弃　"+data.discard,
        "OCR　运行 "+data.ocr.busy+" / "+data.ocr.parallel+"　排队 "+data.ocr.queued];
      for(const [k,label] of Object.entries({reel:"收竿",ocr:"识别",ocr_queue:"识别排队",state_encode:"状态编码",state_write:"状态写入"})){
        const v=data.metrics[k];
        if(v?.n)lines.push(label+" P95　"+v.p95+" ms · "+v.n+" 次");
      }
      for(const [name,x] of Object.entries(data.plugins))lines.push(name+"　"+x.calls+" 次 · 异常 "+x.errors+" 次 · P95 "+(x.p95??"—")+" ms");
      for(const [point,x] of Object.entries(data.conflicts))lines.push(point+" 存在多个接管候选，当前使用 "+(x.selected||"本体"));
      lines.push("","最近记录 · 新到旧");
      const names={"send.ok.cast":"抛竿已发送","send.ok.reel":"收竿已发送","send.ok.query":"查询已发送",
        "send.ok.item":"道具指令已发送","reel.timing":"咬钩到发出收竿","cast.gate":"起抛体力不足",
        "reel.miss":"空竿","cast.ack_timeout":"抛竿回执超时","item.use_receipt":"收到道具回执"};
      for(const row of data.events.reverse()){
        const ms=row.local_ms??row.infer_ms;
        lines.push(new Date(row.ts*1000).toLocaleTimeString()+"　#"+row.cycle+"　"+(names[row.event]||row.event)+(ms==null?"":" · "+ms+" ms"));
      }
      panel.textContent=lines.join("\n");
    }catch(e){if(id===seq)panel.textContent="暂时无法读取，请刷新重试。";}
  }
  inspector.ontoggle=()=>{if(inspector.open)diagnose();};
  inspector.querySelector("button").onclick=diagnose;
  let lastOptions="";
  const update=(el,text)=>{if(el.textContent!==text)el.textContent=text;};
  view.replaceChildren(root);
  const state=a=>a.qq_online===false?'QQ 已掉线':!a.hub_connected?'未连接':!a.enabled?'已暂停':a.pause_after_reel?(a.runtime?.task||'收竿后暂停'):a.dry_run?'模拟运行':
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
    run.dataset.act=a.enabled&&!a.pause_after_reel?"disable":"enable";
    dry.dataset.act=a.dry_run?"dry_off":"dry_on";
    update(dry,a.dry_run?"关闭模拟运行":"开启模拟运行");
    const cfg=FD.S.config?.accounts?.find?.(x=>String(x.uin)===current);
    const missing=(a.group_a!==undefined&&!a.group_a&&!a.group_b&&!cfg?.group_a&&!cfg?.group_b)||
      (a.game_bot!==undefined&&!a.game_bot&&!cfg?.game_bot_qq);
    const waiting=a.phase==='wait_bite';
    const stopPhase=a.phase==='stopped';
    const message=!a.hub_connected?'请先登录，确认账号已连接。':missing?'打开「账号设置」，补全钓鱼群和机器人 QQ。':
      !a.enabled?'已暂停自动钓鱼，点击「开启钓鱼」继续。':a.dry_run?'模拟运行中，不发送真实指令。可在更多操作中关闭。':
      a.pause_after_reel?'本竿处理完后暂停，不再抛竿。':stopPhase?'当前任务已停止，请查看最近动态或检查账号设置。':status==='等幽影'?'正在等待幽影结算，暂时不发指令。':waiting?'已抛竿，咬钩后会自动收竿。':
      a.phase==='cooldown'?'正在等下一竿，满足条件后会自动抛竿。':'自动钓鱼已开启，请留意最近动态。';
    find('.lake-identity strong').textContent=label(a);
    const pill=find('.lake-pill');pill.textContent=status;pill.dataset.tone=tone(a);
    const runtime=a.runtime;
    update(find('#lakeHint'),runtime&&a.hub_connected&&a.enabled&&!a.dry_run&&!missing&&!stopPhase
      ?runtime.task+" · "+runtime.next:message);
    if(inspector.open&&inspected!==String(a.uin))diagnose();
    find('.lake-bar i').style.width=Math.max(0,Math.min(100,100*(power(a)||0)/(a.stamina_max||Infinity)))+'%';
    expiry=0;
    if(a.pause_after_reel)next.textContent='—';
    else if(stopPhase||!a.enabled||!a.hub_connected||waiting||!a.next_cast_at)next.textContent=waiting&&a.enabled&&a.hub_connected?'收竿后':'—';
    else {expiry=Date.now()+1000*(a.next_cast_at-s.now);clock();}
    run.hidden=!a.hub_connected&&!a.enabled;
    run.disabled=false;
    run.title=missing?"请先核对钓鱼群和机器人 QQ":"";
    run.textContent=a.pause_after_reel?'取消暂停':a.enabled?'暂停钓鱼':'开启钓鱼';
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
  document.addEventListener("fish-status",paint);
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
