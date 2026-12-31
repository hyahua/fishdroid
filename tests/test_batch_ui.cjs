// Run with Node and jsdom. Use the real grouping code against both editor variants.
const fs = require("node:fs");
const assert = require("node:assert/strict");
const {JSDOM} = require("jsdom");
const source = fs.readFileSync("web/assets/update-check.js", "utf8");
const section = source.slice(source.indexOf("  function section(title,"),source.indexOf("  style.textContent+=",source.indexOf("  function section(title,")));
const editor = source.slice(source.indexOf("  const accountGroups="), source.indexOf("  function regroup(host)"));
for(const width of [320,390,1280]){
  for(const account of [true,false]){
    const {window:w}=new JSDOM("<body><form></form>",{runScripts:"outside-only"});
    w.innerWidth=width;
    const root=w.document.querySelector("form");
    const keys=["stamina_batch_enable","stamina_batch_target","bag_auto_page"];
    root.innerHTML=keys.map((key,i)=>`<div class="fd-field" data-${account?"akey":"key"}="${key}">
      ${account?'<label class="fd-inherit"><input type="checkbox"></label>':""}
      <input type="${i===1?"number":"checkbox"}" value="100" data-${account?"akey":"gkey"}="${key}">
    </div>`).join("");
    w.eval("const one=(s,r)=>r.querySelector(s),all=(s,r)=>Array.from(r.querySelectorAll(s));"+
      section+editor+"groupFields(document.querySelector('form'),accountGroups,"+account+");");
    const box=[...root.querySelectorAll("details")].find(d=>d.querySelector("summary").textContent==="道具与鱼饵");
    assert(box);
    const toggle=box.querySelector('input[data-'+(account?"akey":"gkey")+'=stamina_batch_enable]');
    const page=box.querySelector('input[data-'+(account?"akey":"gkey")+'=bag_auto_page]');
    assert(page && !page.parentElement.hidden && page.type==="checkbox");
    page.click();
    assert(page.checked && !toggle.checked);
    const input=box.querySelector("input[type=number]");
    assert(input.parentElement.hidden);
    toggle.click();
    assert(!input.parentElement.hidden);
    assert.equal(input.value,"100");
    input.value="85";
    input.dispatchEvent(new w.Event("change",{bubbles:true}));
    toggle.click();
    assert(input.parentElement.hidden);
    toggle.click();
    assert.equal(input.value,"85");
    w.close();
  }
}
console.log("Batch settings in account and template forms OK at 320/390/1280");
