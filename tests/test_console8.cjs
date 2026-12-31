const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {JSDOM} = require("jsdom");
const html = readFileSync("web/ui-12.html", "utf8");
const source = readFileSync("web/assets/console-pc.js", "utf8");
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
    w.fetch=async path=>{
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
    console.log(count+" accounts · unchanged 0 · changed 1 · focus retained · diagnostics OK");
    // No resources or periodic timers are active. Leave teardown to the VM so
    // a simulated document removal does not notify the page observer after close.
  }
})().catch(e=>{console.error(e);process.exitCode=1;});
