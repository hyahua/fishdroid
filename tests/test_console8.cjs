const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {JSDOM} = require("jsdom");
const html = readFileSync(process.argv[2] || "web/ui-12.html", "utf8");
const source = readFileSync(process.argv[3] || "web/assets/console-pc.js", "utf8");
const extension = readFileSync("web/assets/update-check.js", "utf8");
(async function() {
  for (const count of [1,7,15]) {
    const {window:w} = new JSDOM(html,{runScripts:"outside-only",url:"http://localhost/ui-12.html"});
    const d=w.document;
    w.innerWidth=count===1?320:count===7?390:1280;
    w.setInterval=()=>0;
    w.matchMedia=()=>({matches:false,addEventListener(){}});
    w.HTMLElement.prototype.scrollIntoView=()=>{};
    w.scrollTo=()=>{};
    const accounts=Array.from({length:count},(_,i)=>({uin:String(10001+i),nickname:"测试"+i,mode:"invert",casts:1,
      hub_connected:true,enabled:true,phase:"cooldown",stamina:80,stamina_max:100,group_a:"100",game_bot:"500",
      runtime:{task:"等待排期",next:"到时复核冷却与体力"}}));
    const data={version:"8.0.0",accounts,now:10000};
    let requests=0;
    const calls=[];
    w.fetch=async (path,opts)=>{
      calls.push([path.split("?")[0],opts.method]);
      if(path.includes("/login?"))return {ok:true,status:200,json:async()=>({ok:true,state:"waiting_qr",qr:{path:"test",rev:3}})};
      if(path.startsWith("/api/status")){requests++;assert.match(path,/tasks=1/);}
      return {ok:true,status:200,json:async()=>JSON.parse(JSON.stringify(path.startsWith("/api/status")?data:
        path.startsWith("/api/diagnostics")?{...accounts[0].runtime,cycle:7,ocr:{},events:[],plugins:{},conflicts:{},metrics:{}}:
        {ok:true,accounts:[],entries:[],schema:{},values:{},groups:[],config:{}}))};
    };
    await new Promise(r=>w.addEventListener("load",r,{once:true}));
    w.eval(source);
    w.eval(extension.slice(extension.indexOf("/* Default console: reuse"),extension.indexOf(";(()=>{",extension.indexOf("/* Default console: reuse"))));
    await w.FD.refreshStatus();
    assert(w.FD.S.online);
    const cards=()=>[...d.querySelectorAll('[data-list="accounts"] > [data-item-rendered]')];
    const before=cards();
    assert.equal(before.length,count);
    const n=requests;
    await Promise.all([w.FD.refreshStatus(),w.FD.refreshStatus()]);
    assert.equal(requests-n,1);
    assert(cards().every((el,i)=>el===before[i]));
    accounts[0].casts++;
    await w.FD.refreshStatus();
    assert.equal(cards().filter((el,i)=>el!==before[i]).length,1);
    const input=cards()[0].querySelector("select");
    input.focus();
    accounts[0].casts++;
    await w.FD.refreshStatus();
    assert.equal(cards()[0].querySelector("select"),input);
    assert.match(d.querySelector("#lakeHint").textContent,/等待排期/);
    const detail=[...d.querySelectorAll("details")].find(el=>el.querySelector("summary")?.textContent==="运行诊断与竿次记录");
    detail.open=true;
    await new Promise(r=>w.setTimeout(r,10));
    assert.match(detail.textContent,/第 7 竿/);
    const uid=accounts.at(-1).uin;
    const card=cards().at(-1);
    const click=act=>{
      const btn=card.querySelector('[data-act="'+act+'"]')||d.createElement("button");
      if(!btn.isConnected){btn.dataset.act=act;btn.dataset.uin=uid;card.append(btn);}
      btn.click();
    };
    click("login_account");
    await new Promise(r=>w.setTimeout(r,10));
    assert(d.querySelector("#fd-modal-mask [data-login=qrwrap] img").src.includes("/accounts/"+uid+"/qr?"));
    d.querySelector("#fd-modal-mask .fd-x").click();
    click("restart_account");
    assert.deepEqual(calls.filter(([url])=>url.endsWith("/restart")),[["/api/accounts/"+uid+"/restart","POST"]]);
    accounts[0].pause_after_reel=true;
    accounts[0].next_cast_at=data.now+20;
    accounts[0].runtime={task:"等待献祭结算",next:"结算或超时后暂停"};
    await w.FD.refreshStatus(true);
    assert.equal(d.querySelector("[data-run-toggle]").textContent,"取消暂停");
    assert.equal(d.querySelector(".lake-pill").textContent,"等待献祭结算");
    assert.equal(d.querySelector("#lakeNext").textContent,"—");
    accounts[0].qq_online=false;
    accounts[0].hub_connected=false;
    await w.FD.refreshStatus(true);
    assert.match(d.querySelector('[data-view="overview"]').textContent,/QQ 已掉线/);
    console.log(count+" accounts · unchanged 0 · changed 1 · focus retained · diagnostics OK");
    // No resources or periodic timers are active. Leave teardown to the VM so
    // a simulated document removal does not notify the page observer after close.
  }
})().catch(e=>{console.error(e);process.exitCode=1;});
