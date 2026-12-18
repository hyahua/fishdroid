"""Trusted extensions. The worker isolates stalls, not hostile Python code."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import logging
import math
import os
from pathlib import Path
import re
import sys
import tempfile
import time
import zipfile
from collections import deque
from copy import deepcopy

if __name__ != "__main__":
    from . import plugin_api4 as v4

LOG = logging.getLogger("fishing")
ROOT = Path(__file__).resolve().parents[1]
ID = re.compile(r"[a-z][a-z0-9_]{1,39}")
DECISIONS = {"before_cast", "before_item_plan", "before_item_use", "before_discard",
             "before_offering", "on_command"}
EVENTS = DECISIONS | set("""on_start on_stop on_timer on_message on_config on_online on_offline
after_cast on_cast_notice on_bite before_reel after_reel on_catch on_cast_timeout
on_stamina_low on_effect_change on_wave_change on_rare on_bag_update on_record_update
after_item_use on_item_failed on_offering on_settlement on_shade_start on_shade_end""".split())
PERMS = {"read_bag", "read_effects", "read_stats", "read_messages", "reply", "use_item",
         "control_cast", "control_discard", "control_offering"}
MAX = 384 * 1024


def require(ok, message="插件参数无效"):
    if not ok:
        raise ValueError(message)


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(data)
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(files):
    return b"FishPlugin/v1\n" + encode({k: digest(v) for k, v in sorted(files.items()) if k != "manifest.sig"})


def field(spec, value):
    kind = spec["type"]
    if kind == "boolean":
        require(type(value) is bool)
    elif kind in ("integer", "number"):
        require(type(value) in (int, float) and math.isfinite(value))
        require(kind != "integer" or type(value) is int)
        require(spec.get("min", -1e9) <= value <= spec.get("max", 1e9), "数值超出范围")
    else:
        require(kind in ("string", "select") and isinstance(value, str) and len(value) <= 300)
        if kind == "select":
            require(isinstance(spec["options"], list) and value in spec["options"]
                    and all(isinstance(o, str) for o in spec["options"]))
    return value


def version(v):
    require(isinstance(v, str) and re.fullmatch(r"\d{1,4}\.\d{1,4}\.\d{1,4}", v), "版本号格式应为 1.0.0")
    return tuple(map(int, v.split(".")))


def strings(values, allowed=None):
    require(isinstance(values, list) and all(isinstance(v, str) and len(v) <= 64 for v in values))
    require(len(values) == len(set(values)) and (allowed is None or set(values) <= allowed))
    return values


V2_EVENTS = {"on_image","on_panel","on_task_done","on_task_error","on_delivery"}
V2_PERMS = {"read_images","read_profile","background_task","panel","send_image","send_private"}
BUNDLE = 12*1024*1024


V3_EVENTS = {"on_event","on_trigger","on_schedule","on_bus","on_receipt","on_ocr",
             "on_state_change","before_bait_plan","on_reconnect"}
V3_PERMS = {"read_segments","read_history","shared_ocr","bus","wait_receipt",
            "custom_page","widget","send_forward","control_bait","send_group"}
MARKET = "https://raw.githubusercontent.com/hyahua/fishdroid-plugins/main/"


def check_v3(m, files):
    perms=set(m["permissions"])
    events=set(m["events"])
    if m["api_version"]<3:
        m.pop("aliases",None)
        return
    for evt,perm in (("on_event","read_segments"),("on_trigger","read_messages"),
                     ("on_receipt","wait_receipt"),("on_bus","bus"),("on_ocr","shared_ocr"),
                     ("before_bait_plan","control_bait")):
        require(evt not in events or perm in perms,evt+" 缺少 "+perm)
    require("on_ocr" not in events or "read_images" in perms and m["scope"]=="hybrid")
    require(("page.html" in files)==("custom_page" in perms))
    if "page.html" in files:
        require(len(files["page.html"])<=128*1024)
        files["page.html"].decode("utf8")
    for k in ("aliases","limits","schedules","triggers"):
        require(isinstance(m.setdefault(k,{}),dict) and len(m[k])<=20)
    for alias,target in m["aliases"].items():
        require(re.fullmatch(r"[\w-]{2,30}",alias) and target in m["commands"]
                and alias not in {"收益","祭品","献祭","切换","发送","切换模式"},"别名无效")
    for key,rule in m["schedules"].items():
        require(ID.fullmatch(key) and re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d(?:@[1-7]+)?",rule),
                "定时格式为 HH:MM 或 HH:MM@12345")
    for k,v in m["triggers"].items():
        require(ID.fullmatch(k) and isinstance(v,str) and 0<len(v)<=100)
        if v.startswith("re:"):
            re.compile(v[3:])
    limits={"seconds":120,"queue":32,"disk_mb":512,"memory_mb":1024,"cpu_seconds":120}
    for k,limit in limits.items():
        require(type(m["limits"].setdefault(k,limit)) is int and 1<=m["limits"][k]<=limit)
    modules=strings(m.setdefault("modules",[]))
    require(all(re.fullmatch(r"[A-Za-z_]\w*",n) for n in modules))
    import importlib.util
    m["missing_modules"]=[n for n in modules if importlib.util.find_spec(n) is None]


class PluginAPI3:
    def init_v3(self):
        self.market_transfers = {}
        self.market_lock = asyncio.Lock()
        self.market_expiry = 0
        self.history={}
        self.waits={}
        self.scheduled={}
        self.widgets={}
        self.phases={}
        self.independent={}
        self.bus_window={}
        self.needs_messages=False

    def permitted(self,n,uid,group):
        if not group:
            return True
        allowed=self.config[n].get("groups",{}).get(uid)
        return group in self.groups(uid) and (allowed is None or group in allowed)

    def context_v3(self,name,ctx):
        m=self.entries[name]
        uid=ctx["uid"]
        ctx["limits"]=m["limits"]
        ctx["platform"]=self.platform
        if m["api_version"]==4:
            ctx["capabilities"]=["custom_api","api_sharing","image_filter","threshold_fallback"]
        if "image_filter" in m:
            ctx["image_filter"]=m["image_filter"].get("window","always")
        if "read_history" in m["permissions"] and uid:
            ctx["history"]=[r for r in self.history.get((name,uid),()) if self.permitted(name,uid,r["group"])][-20:]
        if ctx["event"]=="on_trigger":
            ctx["patterns"]=m["triggers"]

    def record(self,uid,event,group,sender,mid,text):
        from .components import At,Reply,Image,Plain
        parts=[]
        for c in event.get_messages()[:40]:
            if isinstance(c,At):
                parts.append({"type":"at","qq":str(c.qq)})
            elif isinstance(c,Reply):
                parts.append({"type":"reply","id":str(c.id)})
            elif isinstance(c,Image):
                parts.append({"type":"image"})
            elif isinstance(c,Plain):
                parts.append({"type":"text","text":c.text[:500]})
        stamp=int(self.p._rare_time(event) or time.time())
        data=dict(group=group,sender=sender,message_id=mid,text=text,time=stamp)
        for n,m in self.entries.items():
            if m["api_version"]<3 or not self.live(n,self.generation) or not self.active(n,uid) or not self.permitted(n,uid,group):
                continue
            if "read_history" in m["permissions"]:
                self.history.setdefault((n,uid),deque(maxlen=50)).append(data)
            if "on_raw_message" in m["events"]:
                raw=getattr(event.message_obj,"raw_message",None)
                self.emit("on_raw_message",uid,n,raw=raw[:4000] if isinstance(raw,str) else text,**data)
            if "on_event" in m["events"]:
                self.emit("on_event",uid,n,segments=parts,**data)
            if "on_trigger" in m["events"]:
                self.emit("on_trigger",uid,n,**data)
            key=(n,uid,group)
            wait=self.waits.get(key)
            if wait and sender==str(self.p._acc_get_for(uid,"game_bot_qq","")) and wait[0]>=time.monotonic() and wait[1] in text:
                self.waits.pop(key,None)
                self.emit("on_receipt",uid,n,ok=True,key=wait[2],**data)

    def returned(self,name,uid,event,data,result):
        m=self.entries[name]
        perms=m["permissions"]
        if "panel" in result and "panel" in perms:
            self.cards[name]=str(result["panel"])[:1000]
        if "notify" in result and "notify" in perms and m["api_version"]>=4:
            self.notices[name]={"time":time.time(),"text":str(result["notify"])[:200]}
        if "widget" in result and "widget" in perms:
            self.widgets[name]=str(result["widget"])[:160]
        if "wait" in result:
            spec=result["wait"]
            group=data.get("group")
            require(uid and group and "on_receipt" in m["events"] and event!="on_receipt")
            require(isinstance(spec.get("contains"),str) and 1<=len(spec["contains"])<=80)
            delay=spec.get("seconds",10)
            require(type(delay) is int and 1<=delay<=300)
            self.waits[name,uid,group]=(time.monotonic()+delay,spec["contains"],str(spec.get("key",""))[:40])
        if "publish" in result:
            require("bus" in perms and uid and event!="on_bus")
            bus=result["publish"]
            require(isinstance(bus,dict) and ID.fullmatch(bus["topic"]) and len(encode(bus))<=4096)
            key=(name,uid)
            if time.monotonic()-self.bus_window.get(key,-1e6)<.5:
                return
            self.bus_window[key]=time.monotonic()
            for to in self.subs.get("on_bus",()):
                if name in self.entries[to]["requires"] and self.active(to,uid) and self.permitted(to,uid,data.get("group")):
                    self.emit("on_bus",uid,to,source=name,topic=bus["topic"],value=bus.get("value"))

    def tick3(self,now):
        for (n,uid,g),(end,_,key) in list(self.waits.items()):
            if now>=end:
                del self.waits[n,uid,g]
                self.emit("on_receipt",uid,n,ok=False,key=key,group=g)
        local=time.gmtime(time.time()+28800)
        for n in self.subs.get("on_schedule",()):
            for k,rule in self.entries[n]["schedules"].items():
                clock,_,days=rule.partition("@")
                if clock!=time.strftime("%H:%M",local) or days and str(local.tm_wday+1) not in days:
                    continue
                stamp=time.strftime("%Y%m%d%H%M",local)
                if self.scheduled.get((n,k))!=stamp:
                    self.scheduled[n,k]=stamp
                    for uid in self.lifecycle("on_schedule",n):
                        self.emit("on_schedule",uid,n,key=k,stamp=stamp)
        if "on_state_change" in self.subs:
            for uid in self.p._all_uins():
                phase=self.p._accounts.get(uid,{}).get("phase")
                if phase!=self.phases.get(uid):
                    self.emit("on_state_change",uid,previous=self.phases.get(uid),phase=phase)
                    self.phases[uid]=phase

    async def replay(self,n,uid,events):
        require(self.live(n,self.generation) and self.active(n,uid) and uid and isinstance(events,list) and 1<=len(events)<=20)
        m=self.entries[n]
        gen=self.generation
        proc=await self.new_worker()
        try:
            state={}
            shared={}
            out=[]
            for row in events:
                require(self.live(n,gen) and row["event"] in m["events"] and isinstance(row.get("data",{}),dict)
                        and len(encode(row))<8192)
                ctx=dict(event=row["event"],uid=uid,data=row.get("data",{}),account={},settings=self.options(n,uid),
                         time=time.time(),state=state,shared=shared,mode="observe",debug=True)
                if "read_profile" in m["permissions"]:
                    ctx["profiles"]=self.profiles(n)
                if m["api_version"]>=3:
                    self.context_v3(n,ctx)
                    ctx.pop("history",None)
                if "api_imports" in m:
                    ctx["imports"]={}
                if "custom_api" in m:
                    group=ctx["data"].get("group")
                    require(not group or self.permitted(n,uid,group))
                    ctx["api"]=v4.custom_results(self,n,row["event"],uid,ctx["data"],ctx["settings"],{})
                    if ctx["api"] is None:
                        out.append({"filtered":True})
                        continue
                msg=dict(instance=[n,uid],context=ctx,path=str(self.path(self.config[n])),sha256=m["sha256"])
                reply=await asyncio.wait_for(self.exchange(proc,msg),1)
                state,shared=reply.get("state",{}),reply.get("shared",{})
                out.append(reply.get("result",{"error":reply.get("error")}))
            return {"results":out}
        finally:
            if proc.returncode is None:
                proc.kill()
            await proc.wait()

    async def tracked_market(self, body):
        token = body.get("transfer")
        if token is None:
            return await self.extras(body)
        require(isinstance(token, str) and re.fullmatch("[a-f0-9]{32}", token))
        require(token not in self.market_transfers and len(self.market_transfers) < 32, "下载任务繁忙")
        status = {"stage":"connecting"}
        self.market_transfers[token] = (asyncio.current_task(), status)
        try:
            return await self.extras(body)
        finally:
            self.market_transfers.pop(token, None)

    def market_progress(self):
        current = asyncio.current_task()
        return next((status for task,status in self.market_transfers.values() if task is current), {})

    async def market_read(self, path, limit):
        import aiohttp
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=25)) as client:
                async with client.get(MARKET + path, allow_redirects=False) as response:
                    require(response.status == 200, "插件仓库暂不可用，请稍后刷新")
                    raw = bytearray()
                    progress = self.market_progress()
                    catalog = path == "catalog.json"
                    size = 0 if response.headers.get("Content-Encoding") else response.content_length
                    progress.update(stage="catalog" if catalog else "downloading",
                                    total=(size or 0) if catalog else limit, received=0)
                    async for chunk in response.content.iter_chunked(65536):
                        require(len(raw) + len(chunk) <= limit, "插件仓库文件过大")
                        raw.extend(chunk)
                        progress["received"] = len(raw)
                    return bytes(raw)
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise ValueError("无法连接插件仓库，请检查网络或使用本地安装") from exc

    async def market_index(self, refresh=False):
        async with self.market_lock:
            if not refresh and time.monotonic() < self.market_expiry:
                return self.market_items
            raw = await self.market_read("catalog.json", 512 * 1024)
            items = {}
            try:
                doc = json.loads(raw)
                require(doc["schema_version"] == 1 and isinstance(doc["plugins"], list)
                        and len(doc["plugins"]) <= 500)
                for entry in doc["plugins"]:
                    n = entry["id"]
                    require(ID.fullmatch(n) and n not in items)
                    require(entry["url"] == MARKET + "examples/plugins/" + n + ".zip")
                    require(type(entry["size"]) is int and 0 < entry["size"] <= BUNDLE)
                    require(re.fullmatch("[0-9a-f]{64}", entry["sha256"]))
                    require(isinstance(entry["name"], str) and 0 < len(entry["name"]) <= 80)
                    require(type(entry["api_version"]) is int and entry["api_version"] > 0)
                    version(entry["version"])
                    minimum = version(entry["min_core_version"])
                    items[n] = {key: entry[key] for key in
                                ("id","name","version","min_core_version","api_version","size","sha256")}
                    items[n]["compatible"] = minimum <= version(self.p.VERSION) and entry["api_version"] <= 4
            except (KeyError, TypeError, ValueError, RecursionError) as exc:
                raise ValueError("插件目录格式错误，请稍后刷新") from exc
            self.market_items = items
            self.market_expiry = time.monotonic() + 300
            return items

    async def catalog_package(self,n):
        entry = (await self.market_index()).get(n)
        require(entry and entry["compatible"], "插件不存在或需要升级主程序")
        old = self.entries.get(n)
        require(not old or version(old["version"]) <= version(entry["version"]), "本地插件版本更高")
        raw = await self.market_read("examples/plugins/" + n + ".zip", entry["size"])
        self.market_progress()["stage"] = "verifying"
        require(len(raw) == entry["size"] and digest(raw) == entry["sha256"],
                "插件包与目录不一致，请刷新目录后重试")
        m = await asyncio.to_thread(self.inspect, raw)
        require(m["signed"] and all(m[k] == entry[k] for k in ("id","name","version","api_version"))
                and m.get("min_core_version","5.30.0") == entry["min_core_version"],
                "插件签名或版本信息与目录不匹配")
        return raw, m


    async def extras(self,body):
        action=body["action"]
        n=body.get("id","")
        if action=="widgets":
            return {"pages":[dict(id=n,label=m["navigation"]) for n,m in self.entries.items()
                             if m["api_version"]==4 and m.get("navigation") and self.live(n,self.generation)],
                    "notices":[dict(id=n,**msg) for n,msg in self.notices.items()
                               if self.live(n,self.generation) and time.time()-msg["time"]<90],
                    "has_widgets":any("notify" in m["permissions"] and self.live(k,self.generation)
                                      for k,m in self.entries.items()) or any("widget" in m["permissions"] and self.live(k,self.generation) for k,m in self.entries.items()),
                    "widgets":[{"name":self.entries[n]["name"],"text":w} for n,w in self.widgets.items()
                               if w and self.live(n,self.generation)]}
        if action=="catalog":
            items = await self.market_index(body.get("refresh") is True)
            return {"entries":list(items), "plugins":list(items.values())}
        if action in ("download","rollback"):
            if action=="download":
                raw,m=await self.catalog_package(n)
            else:
                require(n in self.entries)
                raw=await asyncio.to_thread((self.root/(n+".previous")).read_bytes)
                m=await asyncio.to_thread(self.inspect,raw)
                require(m["id"]==n and m["trusted"])
            if "confirm" not in body:
                return {"manifest":m}
            require(m["sha256"]==body["confirm"])
            self.market_progress()["stage"] = "installing"
            return await self.change(dict(action="install",confirm=m["sha256"],zip=base64.b64encode(raw).decode()))
        require(n in self.entries)
        if action=="replay":
            return await self.replay(n,body["uid"],body["events"])
        if action=="page":
            m=self.entries[n]
            require(self.live(n,self.generation) and "custom_page" in m["permissions"])
            def page():
                raw=self.path(self.config[n]).read_bytes()
                require(digest(raw)==m["sha256"])
                with zipfile.ZipFile(io.BytesIO(raw)) as z:
                    return z.read("page.html").decode("utf8")
            return {"html":await asyncio.to_thread(page),"panel":self.cards.get(n,""),"widget":self.widgets.get(n,"")}
        if action=="history":
            uid=body["uid"]
            require(self.live(n,self.generation) and self.active(n,uid) and "read_history" in self.entries[n]["permissions"])
            return {"events":[r for r in self.history.get((n,uid),()) if self.permitted(n,uid,r["group"])]}
        raise ValueError("未知操作")

    async def new_worker(self):
        return await asyncio.create_subprocess_exec(
            sys.executable,"-I","-S","-B",str(Path(__file__).resolve()),
            stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,cwd=self.root,
            creationflags=getattr(__import__("subprocess"),"CREATE_NO_WINDOW",0))

    async def exchange(self,proc,msg):
        proc.stdin.write(encode(msg)+b"\n")
        await proc.stdin.drain()
        return json.loads(await proc.stdout.readline())

    async def drop_worker(self,n):
        proc=self.independent.pop(n,None)
        if proc:
            if proc.returncode is None:
                proc.kill()
            await proc.wait()



def unpack(raw, root, engine, platform):
    require(len(raw) <= BUNDLE,"插件包超过 12 MiB")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        names=z.namelist()
        require(len(names)<=1024 and len(set(n.casefold() for n in names))==len(names)
                and {"manifest.json","main.py"}<=set(names))
        require(z.getinfo("manifest.json").file_size<16384)
        api=json.loads(z.read("manifest.json")).get("api_version")
        v2=api in (2,3,4)
        basic={"manifest.json","main.py","config.schema.json","README.md","icon.png","manifest.sig"}
        if api>=3:basic.add("page.html")
        require(v2 or len(raw)<=MAX)
        for n in names:
            if n in basic:
                continue
            require(v2 and (n=="task.py" or (n.startswith("resources/") and len(n)<=190
                    and all(re.fullmatch(r"[\w.-]+",part) and not part.endswith(".") and not Path(part).is_reserved()
                            for part in n.split("/")))), "资源目录或文件名称无效")
        require(sum(z.getinfo(n).file_size for n in names if n in basic)<=MAX)
        require(sum(i.file_size for i in z.infolist()) <= (BUNDLE*2 if v2 else MAX)
                and all(not i.flag_bits & 1 and (i.external_attr>>28)!=10 for i in z.infolist()))
        files={n:z.read(n) for n in names}
    trusted = False
    if "manifest.sig" in files:
        from .cloud_update import verify_signature
        verify_signature(canonical(files), files["manifest.sig"], android=platform == "android")
        trusted = True
    else:
        allow = root / "trusted.sha256"
        trusted = allow.is_file() and digest(raw) in allow.read_text("ascii").split()
    require(len(files["manifest.json"]) < 16384 and len(files.get("config.schema.json", b"")) < 32768)
    m = json.loads(files["manifest.json"])
    require(isinstance(m, dict) and ID.fullmatch(m["id"]) and type(m["api_version"]) is int and m["api_version"] in (1,2,3,4), "插件 ID 或 API 版本无效")
    require(isinstance(m["name"], str) and 0 < len(m["name"]) <= 50)
    version(m["version"])
    require(version(m.get("min_core_version", "5.30.0")) <= version(engine), "请先升级核心")
    require(platform in strings(m.get("platforms", ["windows", "android"]), {"windows", "android"}), "平台不兼容")
    require(m["scope"] in ("global", "account", "hybrid"))
    require(m.setdefault("mode", "observe") in ("observe", "enhance", "takeover"))
    require(type(m.setdefault("priority", 500)) is int and 1 <= m["priority"] <= 1000)
    require(strings(m["events"], EVENTS | V2_EVENTS | V3_EVENTS | (v4.EVENTS if api==4 else set()) if api>=3 else EVENTS | V2_EVENTS if v2 else EVENTS), "未订阅事件")
    perms = strings(m.setdefault("permissions", []), PERMS | V2_PERMS | V3_PERMS | (v4.PERMS if api==4 else set()) if api>=3 else PERMS | V2_PERMS if v2 else PERMS)
    if v2:
        require(version(engine)>=version("5.31.0"))
        require(("task.py" in files)==("background_task" in perms))
        require("on_image" not in m["events"] or {"read_images","background_task"}<=set(perms))
        require("on_panel" not in m["events"] or "panel" in perms)
        require("on_image" not in m["events"] or m["scope"]=="hybrid","图片事件需要混合范围")
    strings(m.setdefault("commands", []))
    require(all(re.fullmatch(r"/[\w-]{1,30}", c) and c.lower() not in
                {"/收益", "/祭品", "/献祭", "/offer", "/offering", "/fish", "/切换", "/发送", "/切换模式"}
                for c in m["commands"]), "指令格式错误或与内置指令重名")
    require(not m["commands"] or "on_command" in m["events"])
    require("on_message" not in m["events"] or "read_messages" in m["permissions"])
    require(type(m.setdefault("interval", 60)) is int and 5 <= m["interval"] <= 86400)
    require(type(m.setdefault("hot_reload", True)) is bool)
    require(m.setdefault("storage", "memory") in ("memory", "persistent"))
    for k in ("requires", "conflicts"):
        require(all(ID.fullmatch(v) and v != m["id"] for v in strings(m.setdefault(k, []))))
    minimum = m.setdefault("min_versions", {})
    require(isinstance(minimum, dict) and set(minimum) <= set(m["requires"]))
    for v in minimum.values():
        version(v)
    schema = json.loads(files.get("config.schema.json", b"{}"))
    require(isinstance(schema, dict) and len(schema) <= 40)
    for k, spec in schema.items():
        require(ID.fullmatch(k) and isinstance(spec, dict))
        field(spec, spec["default"])
        require(spec.get("scope", "account") in ("global", "account"))
    if api>=3:require(version(engine)>=version("5.32.0"))
    check_v3(m,files)
    m["schema"] = schema
    if {"custom_api","api_imports","api_exports"}.intersection(m):
        require(version(m.get("min_core_version","5.30.0")) >= version("6.1.0"),
                "自定义接口需声明最低主程序版本 6.1.0，避免旧版忽略筛选")
    if "image_filter" in m:
        rule=m["image_filter"]
        require(api==4 and isinstance(rule,dict) and {"on_image","on_ocr"} & set(m["events"])
                and set(rule)<={"group","window","enabled_setting"}, "图片筛选配置无效")
        require(rule.get("group") in ("A","B") and rule.get("window","always") in ("always","reel_to_cast"))
        require(rule.get("window")!="reel_to_cast" or rule["group"]=="B")
        if "enabled_setting" in rule:
            key=rule["enabled_setting"]
            require(isinstance(key,str) and schema.get(key,{}).get("type")=="boolean")
    if api==4:require(version(engine)>=version("6.0.0"),"API 4 需要主程序 6.0.0")
    v4.validate_manifest(m)
    m["trusted"] = trusted
    m["signed"] = "manifest.sig" in files
    m["sha256"] = digest(raw)
    return m


def worker():
    # Only JSON crosses this boundary, including on failures.
    out = os.fdopen(os.dup(1), "wb", buffering=0)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    instances = {}
    for line in sys.stdin.buffer:
        try:
            msg = json.loads(line)
            if "evict" in msg:
                instances = {k:v for k,v in instances.items() if k[0] != msg["evict"]}
                out.write(b"{}\n")
                continue
            ctx = msg["context"]
            key = tuple(msg["instance"])
            if key not in instances:
                raw = Path(msg["path"]).read_bytes()
                require(digest(raw) == msg["sha256"])
                with zipfile.ZipFile(io.BytesIO(raw)) as z:
                    code = z.read("main.py")
                ns = {"__name__": key[0]}
                exec(compile(code, key[0]+"/main.py", "exec"), ns)
                instances[key] = ns["handle"]
            if ctx["event"]=="on_trigger":
                text=ctx["data"]["text"]
                hits=[k for k,v in ctx.pop("patterns").items() if
                      (re.search(v[3:],text) if v.startswith("re:") else v in text)]
                ctx["data"]["matches"]=hits
                result=instances[key](ctx) if hits else None
            else:
                result = instances[key](ctx)
            reply = encode(dict(result={} if result is None else result, state=ctx["state"],
                                shared=ctx.get("shared", {})))
            require(len(reply) < 48000)
        except BaseException as exc:
            reply = encode(dict(error=type(exc).__name__[:60]))
        out.write(reply+b"\n")


# API 2. A short-lived child owns imports, decoding and disk-heavy operations.
def background_main():
    import runpy
    msg = json.loads(sys.stdin.buffer.readline())
    limits=msg.get("limits")
    if limits and os.name=="nt":
        # Windows Job Object limits apply to this task and children it creates.
        import ctypes as ct
        from ctypes import wintypes as wt
        class Basic(ct.Structure):
            _fields_=[("process_time",ct.c_longlong),("job_time",ct.c_longlong),
                      ("flags",wt.DWORD),("minimum",ct.c_size_t),("maximum",ct.c_size_t),
                      ("active",wt.DWORD),("affinity",ct.c_size_t),("priority",wt.DWORD),("schedule",wt.DWORD)]
        class Extended(ct.Structure):
            _fields_=[("basic",Basic),("io",ct.c_ulonglong*6),("process_memory",ct.c_size_t),
                      ("job_memory",ct.c_size_t),("peak_process",ct.c_size_t),("peak_job",ct.c_size_t)]
        kernel=ct.WinDLL("kernel32",use_last_error=True)
        kernel.CreateJobObjectW.restype=wt.HANDLE
        job=kernel.CreateJobObjectW(None,None)
        info=Extended()
        info.basic.flags=0x200|0x4
        info.basic.job_time=limits["cpu_seconds"]*10000000
        info.job_memory=limits["memory_mb"]*1024**2
        if not job or not kernel.SetInformationJobObject(wt.HANDLE(job),9,ct.byref(info),ct.sizeof(info)) or not kernel.AssignProcessToJobObject(wt.HANDLE(job),wt.HANDLE(-1)):
            raise ct.WinError(ct.get_last_error())
    if limits and os.name=="posix":
        import resource
        cpu=limits["cpu_seconds"]
        resource.setrlimit(resource.RLIMIT_CPU,(cpu,cpu))
        mem=limits["memory_mb"]*1024**2
        resource.setrlimit(resource.RLIMIT_AS,(mem,mem))
    raw = Path(msg["path"]).read_bytes()
    require(digest(raw) == msg["sha256"])
    with tempfile.TemporaryDirectory(dir=msg["storage"]) as tmp:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            for f in archive.namelist():
                if f.startswith("resources/") or f == "task.py":
                    archive.extract(f, tmp)
        resources = Path(tmp)/"resources"
        sys.path.insert(0, str(resources))
        for d in [Path(sys.executable).resolve().parents[1]/"site-packages", ROOT/"runtime"/"site-packages"]:
            if d.is_dir():
                sys.path.append(str(d))
        msg["resources"] = str(resources)
        original = sys.stdout
        sys.stdout = sys.stderr
        try:
            result = runpy.run_path(str(Path(tmp)/"task.py"))["run"](msg)
        except Exception as exc:
            result = {"error": type(exc).__name__ + (" "+str(exc.name) if isinstance(exc, ImportError) else "")}
        out = encode(result or {})
        require(len(out) < 48000)
        original.buffer.write(out)


class PluginJobs:
    def refresh_media(self):
        selected={uid for n in self.image_subs() for uid in self.config[n]["accounts"]}
        for uid in (selected | self.media_users) & set(getattr(self.p,"anchor_entries",{})):
            try:
                from . import anchor
                get=lambda k:self.p._acc_get_for(uid,k,"")
                if uid in selected:
                    cfg=anchor.read_config(uid)
                    if not cfg or str(get("group_b")) in (cfg.get("imageGroups") or []):
                        continue
                anchor.refresh_groups(uid,str(get("group_a")),str(get("group_b")),str(get("game_bot_qq")),
                    bool(uid in selected or get("forward_rare_catch_images")),self.p._get("custom_sentence_map",""))
            except Exception as exc:
                self.note("core","刷新图片范围失败 "+type(exc).__name__)
        self.media_users=selected

    def init_jobs(self):
        self.media_users=set()
        self.next_media_check=0
        self.inflight=set()
        self.image_notes={}
        self.outgoing=set()
        self.runners = {}
        self.queues = {}
        self.cards = {}
        self.media_seen = {}
        self.pictures = set()
        self.media_slots = asyncio.Semaphore(2)
        self.job_slots = asyncio.Semaphore(1)

    def image_note(self,name,stage,detail=""):
        key=(name,stage)
        now=time.monotonic()
        if now-self.image_notes.get(key,-100)<30:
            return
        self.image_notes[key]=now
        self.note(name,"图片 · "+stage+" "+detail)

    def options(self, name, uid):
        row = self.config[name]
        values = {k: v["default"] for k,v in self.entries[name]["schema"].items()}
        values.update(row["settings"])
        values.update(row["overrides"].get(uid, {}))
        return values

    def profiles(self, name):
        result = {}
        for uid in self.config[name]["accounts"]:
            if self.active(name, uid):
                s = self.p._accounts.get(uid, {})
                result[uid] = dict(nickname=str(s.get("nickname") or "")[:100],
                    cards={g:str((s.get("group_cards") or {}).get(g,""))[:100] for g in self.groups(uid) if self.permitted(name,uid,g)},
                    settings=self.options(name,uid))
        return result

    def groups(self, uid):
        return {str(self.p._acc_get_for(uid,k,"") or "") for k in ("group_a","group_b")} - {""}

    def live(self, name, generation):
        return (generation == self.generation and self.started and name in self.entries
                and self.config[name]["enabled"] and any(name in v for v in self.subs.values()))

    def image_subs(self):
        return set(self.subs.get("on_image",()))|set(self.subs.get("on_ocr",()))|set(self.subs.get("on_query",()))

    def image_eligible(self,name,account,group,stamp):
        rule=self.entries[name]["image_filter"]
        if group!=str(self.p._acc_get_for(account,"group_"+rule["group"].lower(),"")):
            return False
        key=rule.get("enabled_setting")
        if key and not self.options(name,account)[key]:
            return False
        if rule.get("window")!="reel_to_cast":
            return True
        state=self.p._accounts.get(account) or {}
        return v4.reel_window(state,group,stamp)

    def capture(self, event):
        if not self.started or not self.p.enabled or self.p.dry_run or len(self.pictures) >= 32:
            return
        from .components import Image, At
        uid, group, sender = map(str, (event.get_self_id(),event.get_group_id(),event.get_sender_id()))
        if group not in self.groups(uid) or sender != str(self.p._acc_get_for(uid,"game_bot_qq","")):
            return
        parts = event.get_messages()
        targets = {str(c.qq) for c in parts if isinstance(c, At)}
        stamp = self.p._rare_time(event)
        ts = stamp or time.time()
        for part in [c for c in parts if isinstance(c,Image)][:8]:
            for name in self.image_subs():
                if name not in self.subs.get("on_image",()) and name not in self.subs.get("on_ocr",()) and not (self.scan_window and name==self.scan_window[0]):
                    continue
                if not self.active(name,uid) or not self.permitted(name,uid,group):
                    continue
                candidates = [a for a in self.config[name]["accounts"] if self.active(name,a)
                    and (not targets or a in targets) and self.permitted(name,a,group)
                    and str(self.p._acc_get_for(a,"game_bot_qq","")) == sender]
                if not candidates or len(self.pictures)>=32:
                    continue
                window = self.scan_window
                if window and (window[0]!=name or targets!={window[1]} or window[1] not in candidates
                               or window[2]!=group or stamp<window[3]):
                    window=None
                # An explicit query is a separate operation, never a passive sample.
                m=self.entries[name]
                rule=m.get("image_filter")
                custom=any(r["event"]=="before_image" for r in m.get("custom_api",{}).values())
                target_api={}
                if not window:
                    if not v4.IMAGE_EVENTS.intersection(m["events"]):
                        continue
                    if rule:
                        candidates=[a for a in candidates if self.image_eligible(name,a,group,stamp)]
                    if custom:
                        facts=dict(group=group,timestamp=stamp or None,mentioned=bool(targets))
                        for a in candidates:
                            result=v4.custom_results(self,name,"before_image",a,facts,self.options(name,a))
                            if result is not None:
                                target_api[a]=result
                        candidates=list(target_api)
                    if not candidates:
                        self.image_note(name,"订阅条件未命中")
                        continue
                    if rule or custom:
                        self.image_note(name,"订阅命中",f"候选 {len(candidates)}")
                source=part.path or part.url or part.file or ""
                ident=(name,group,source,tuple(sorted(candidates)))
                if (rule or custom) and window:
                    ident+=("query",window[3])
                if ident in self.inflight:
                    continue
                self.inflight.add(ident)
                task = asyncio.create_task(self.fetch_image(name,self.generation,part,group,ts,candidates,window,target_api))
                task.add_done_callback(lambda _,key=ident:self.inflight.discard(key))
                self.pictures.add(task)
                task.add_done_callback(self.pictures.discard)

    async def fetch_image(self,name,generation,part,group,ts,candidates,window=None,target_api=None):
        try:
            async with self.media_slots:
                for attempt in range(2):
                    try:
                        raw = await asyncio.wait_for(self.p._image_bytes(part),16)
                        if raw:
                            break
                    except (OSError,asyncio.TimeoutError):
                        raw = None
                require(raw and len(raw)<=8*1024*1024)
                sha = await asyncio.to_thread(digest, raw)
            if not self.live(name,generation):
                return
            key = (name,group,sha,tuple(sorted(candidates)))
            now = time.monotonic()
            m=self.entries[name]
            rule=m.get("image_filter")
            isolated=bool(rule or any(r["event"]=="before_image" for r in m.get("custom_api",{}).values()))
            if window and (isolated or sha in self.profile_hashes):
                key += ("profile",window[3])
            if now-self.media_seen.get(key,-1e9)<300:
                if isolated:
                    self.image_note(name,"跳过重复图片")
                return
            if len(self.media_seen)>=512:
                self.media_seen.pop(next(iter(self.media_seen)))
            self.media_seen[key]=now
            data = dict(group=group,sha256=sha,timestamp=ts,targets=candidates)
            if target_api:
                data["target_api"]=target_api
            if rule and not window:
                data["image_filter"]=rule.get("window","always")
            if not window and name in self.subs.get("on_image",()):
                await self.dispatch("on_image",candidates[0],data,only=name,media=raw)
            try:
                if window or name in self.subs.get("on_ocr",()):
                    from . import ocr
                    with tempfile.TemporaryDirectory() as tmp:
                        path=Path(tmp)/"source.png"
                        region=self.entries[name].get("ocr_region") if self.entries[name]["api_version"]==4 else None
                        image=await asyncio.to_thread(self.region_image,raw,region) if region else raw
                        await asyncio.to_thread(path.write_bytes,image)
                        text,boxes=await asyncio.wait_for(ocr.recognize(path),45)
                        if window and window is self.scan_window and not window[4].done():
                            if await self.query_reply(window,text,boxes):
                                self.profile_hashes.append(sha)
                                return
                        if not (window and isolated) and name in self.subs.get("on_ocr",()) and self.live(name,generation):
                            await self.dispatch("on_ocr",candidates[0],dict(data,text=text[:6000],boxes=boxes[:150]),only=name)
            except Exception as exc:
                self.note(name,"图片识别失败 "+type(exc).__name__)
            if window and not isolated and name in self.subs.get("on_image",()) and self.live(name,generation):
                await self.dispatch("on_image",candidates[0],data,only=name,media=raw)
        except Exception as exc:
            self.note(name,"图片读取失败 "+type(exc).__name__)

    async def stop_jobs(self):
        tasks = list(self.runners.values()) + list(self.pictures) + list(self.outgoing)
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
        self.outgoing.clear()
        self.runners.clear()
        self.queues.clear()
        self.media_seen.clear()
        self.inflight.clear()
        self.image_notes.clear()
        self.api_values.clear()

    def enqueue(self,name,event,uid,payload,job,media):
        m=self.entries[name]
        require(m["api_version"]>=2 and "background_task" in m["permissions"])
        require(isinstance(job,dict) and len(encode(job))<=4096)
        queue=self.queues.setdefault(name,deque())
        if len(queue)>=m.get("limits",{}).get("queue",32) or sum(len(x[-1] or b"") for x in queue)+len(media or b"")>24*1024*1024:
            self.note(name,"后台队列已满，任务未接收")
            return False
        if event=="on_timer" and any(x[:2]==(event,uid) for x in queue):
            return True
        queue.append((event,uid,payload,job,time.monotonic(),media))
        if name not in self.runners or self.runners[name].done():
            self.runners[name]=asyncio.create_task(self.run_queue(name,self.generation))
        return True

    def job_error(self,name,uid,event,reason):
        self.note(name,"后台任务失败 "+reason)
        if "panel" in self.entries[name]["permissions"]:
            self.cards[name]="任务失败 · "+reason
        self.emit("on_task_error",uid,name,source=event,error=reason)

    async def run_queue(self,name,generation):
        queue=self.queues[name]
        while queue and self.live(name,generation):
            # Let images already downloading at query time enter this queue first.
            if queue[0][0] in ("on_command","on_panel","on_timer") and self.pictures:
                await asyncio.wait(list(self.pictures),timeout=8)
                ready=[x for x in queue if x[0]=="on_image"]
                rest=[x for x in queue if x[0]!="on_image"]
                queue.clear()
                queue.extend(ready+rest)
            event,uid,data,job,enqueued,media=queue.popleft()
            try:
                if not self.active(name,uid):
                    continue
                row=self.config[name]
                perms=self.entries[name]["permissions"]
                home=(self.data/name/"files").resolve()
                msg=dict(path=str(self.path(row)),sha256=row["sha256"],storage=str(home),
                    uid=uid,event=event,data=data,job=job,settings=self.options(name,uid),
                    platform=self.platform,time=time.time())
                if "read_profile" in perms:
                    msg["profiles"]=self.profiles(name)
                msg["limits"]=self.entries[name].get("limits",{})
                async with self.job_slots:
                    started=time.monotonic()
                    answer=await self.child(home,msg,media)
                    if event in v4.IMAGE_EVENTS:
                        self.image_note(name,"后台任务",f"排队 {int((started-enqueued)*1000)} ms · 耗时 {int((time.monotonic()-started)*1000)} ms")
                if not self.live(name,generation):
                    return
                if "error" in answer:
                    self.job_error(name,uid,event,str(answer["error"])[:100])
                    continue
                if answer.get("log"):
                    self.note(name,answer["log"])
                if "panel" in perms and "panel" in answer:
                    self.cards[name]=str(answer["panel"])[:1000]
                deliveries=answer.get("deliver",[])
                if deliveries:
                    require(isinstance(deliveries,list) and len(deliveries)<=64 and len(self.outgoing)<16,
                            "发送队列已满")
                    t=asyncio.create_task(self.send_results(name,generation,msg,deliveries))
                    self.outgoing.add(t)
                    t.add_done_callback(self.outgoing.discard)
                if name in self.subs.get("on_task_done",()):
                    self.emit("on_task_done",uid,name,result=answer.get("result"),source=event)
            except Exception as exc:
                self.job_error(name,uid,event,type(exc).__name__)

    async def child(self,home,msg,media):
        home.mkdir(exist_ok=True,parents=True)
        limits=msg.get("limits",{})
        if limits:
            size=await asyncio.to_thread(lambda:sum(p.stat().st_size for p in home.rglob("*") if p.is_file()))
            require(size<limits["disk_mb"]*1024**2,"插件空间已满")
        with tempfile.TemporaryDirectory(dir=home) as tmp:
            if media:
                image=Path(tmp)/"image.bin"
                await asyncio.to_thread(image.write_bytes,media)
                msg["image"]=str(image)
            proc=await asyncio.create_subprocess_exec(sys.executable,"-I","-B",str(Path(__file__).resolve()),"--job",
                cwd=tmp,stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL,
                creationflags=getattr(__import__("subprocess"),"CREATE_NO_WINDOW",0))
            try:
                out,_=await asyncio.wait_for(proc.communicate(encode(msg)+b"\n"),limits.get("seconds",120))
            finally:
                if proc.returncode is None:
                    proc.kill()
                    await proc.wait()
            require(proc.returncode==0 and len(out)<48000)
            ans=json.loads(out)
            require(isinstance(ans,dict))
            return ans

    def output_path(self,name,file):
        require(isinstance(file,str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,100}\.png",file))
        root=self.data/name/"files"/"reports"
        path=root/file
        require(path.is_file() and not path.is_symlink() and path.stat().st_size<=8*1024*1024)
        return path

    async def send_results(self,name,generation,msg,deliveries):
        for item in deliveries:
            try:
                await self.deliver(name,generation,msg,item)
            except Exception as exc:
                self.note(name,"发送结果被拒绝或失败 "+type(exc).__name__)

    async def deliver(self,name,generation,msg,item):
        p=self.p
        uid=msg["uid"]
        perms=self.entries[name]["permissions"]
        if not self.live(name,generation) or self.config[name]["mode"]=="observe":
            return
        private=item.get("to")=="admins"
        group=msg["data"].get("group","")
        if private:
            require("send_private" in perms and msg["event"] in ("on_timer","on_panel","on_command","on_schedule"))
            uid=uid or str(item["uid"])
        elif item.get("to")=="group":
            require("send_group" in perms and msg["event"] in ("on_action","on_query","on_panel","on_timer","on_schedule","on_trigger","on_command"))
            uid=uid or str(item["uid"])
            group=str(item.get("group",group))
            require(group and self.permitted(name,uid,group))
        else:
            require(item.get("to")=="reply" and msg["event"]=="on_command" and "reply" in perms
                    and group in self.groups(uid))
        require(self.active(name,uid) and uid)
        if item.get("forward"):
            require(not private and "send_forward" in perms)
            lines=strings(item["forward"])
            require(0<len(lines)<=10)
            content=[dict(type="node",data=dict(name="插件",uin=uid,content=[dict(type="text",data=dict(text=x))])) for x in lines]
        elif "image" in item:
            require("send_image" in perms)
            raw=await asyncio.to_thread(self.output_path(name,item["image"]).read_bytes)
            require(raw.startswith(b"\x89PNG\r\n\x1a\n"))
            content=[{"type":"image","data":{"file":"base64://"+base64.b64encode(raw).decode()}}]
        else:
            text=item["text"]
            require(isinstance(text,str) and 0<len(text.strip())<=500)
            content=[{"type":"text","data":{"text":text}}]
        if item.get("quote"):
            require(not item.get("forward"))
            require(not private and msg["event"]=="on_command" and group==msg["data"].get("group")
                    and msg["data"].get("message_id"))
            content.insert(0,dict(type="reply",data=dict(id=msg["data"]["message_id"])))
        mark=p._UIN.set(uid)
        try:
            recipients=sorted(p._global_admin_ids() | p._admin_qq_for(uid)) if private else [group]
            if not recipients:
                self.note(name,"未配置管理员，跳过推送")
            for dest in recipients:
                for attempt in range(300):
                    if not self.live(name,generation) or p.dry_run or not p.enabled or not self.active(name,uid):
                        return
                    if private and dest not in p._global_admin_ids() | p._admin_qq_for(uid):
                        break
                    if not private and dest not in self.groups(uid):
                        break
                    if uid not in p._receipts and not p._pending_charm() and (private or p._profit_ready(group)):
                        hub=p.hubs.get(uid)
                        if private:
                            ok=hub and await hub.send_private_msg(dest,content,self_id=uid)
                        else:
                            ok=hub and await p._plugin_send_group(uid,dest,content,
                                lambda:self.live(name,generation) and self.active(name,uid) and dest in self.groups(uid))
                        self.note(name,"消息已提交" if ok else "消息发送失败")
                        self.emit("on_delivery",uid,name,source=msg["event"],to=item["to"],
                                  status="submitted" if ok else "failed")
                        await asyncio.sleep(1)
                        break
                    await asyncio.sleep(1)
                else:
                    self.note(name,"等待发送超时")
                    self.emit("on_delivery",uid,name,source=msg["event"],to=item["to"],status="timeout")
        finally:
            p._UIN.reset(mark)




if __name__ == "__main__":
    background_main() if "--job" in sys.argv else worker()
    sys.exit(0)


class Plugins(v4.Extensions,PluginAPI3,PluginJobs):
    def __init__(self, owner, root=ROOT):
        self.profile_hashes=deque(maxlen=128)
        self.init_v3()
        self.init_jobs()
        self.p = owner
        self.root = root / "plugins"
        self.data = root / "plugin-data"
        self.index = self.root / "installed.json"
        self.platform = "android" if os.environ.get("FISH_ANDROID_APP_CODE") or sys.platform.startswith("linux") else "windows"
        self.entries = {}
        self.config = {}
        self.stats = {}
        self.logs = deque(maxlen=200)
        self.state = {}
        self.lock = asyncio.Lock()
        self.changes = asyncio.Lock()
        self.proc = self.timer = None
        self.jobs = set()
        self.subs = {}
        self.pending_restart = set()
        self.online = {}
        self.timers = {}
        self.deferred = {}
        self.seen = {}
        self.generation = 0
        self.started = False
        self.init_extensions()
        if self.index.is_file():
            try:
                self.config = json.loads(self.index.read_bytes())
                require(isinstance(self.config, dict))
                for name, row in self.config.items():
                    try:
                        require(ID.fullmatch(name) and re.fullmatch("[0-9a-f]{64}", row["sha256"]))
                        m = self.inspect(self.path(row).read_bytes())
                        require(m["id"] == name and m["sha256"] == row["sha256"])
                        if not m["trusted"]:
                            row["enabled"] = False
                        self.validate(m, row, False)
                        self.entries[name] = m
                        self.load_state(name)
                    except Exception as e:
                        self.note(name, "加载失败 "+type(e).__name__)
                self.config = {k:self.config[k] for k in self.entries}
                self.reindex()
            except Exception:
                LOG.exception("插件索引不可用，继续运行核心")
                self.config, self.entries, self.subs = {}, {}, {}

    async def store_config(self,updated):
        await asyncio.to_thread(save,self.index,encode(updated))

    def inspect(self, raw):
        return unpack(raw, self.root, self.p.VERSION, self.platform)

    def path(self, row):
        return (self.root / (row["sha256"] + ".zip")).resolve()

    def note(self, name, text):
        self.logs.append([time.strftime("%m-%d %H:%M:%S"), name, str(text)[:200]])

    def load_state(self, name):
        self.state[name] = {}
        path = self.data / name / "state.json"
        if self.entries[name]["storage"] == "persistent" and path.is_file():
            try:
                stored = json.loads(path.read_bytes())
                if stored["scope"] == self.entries[name]["scope"] and isinstance(stored["data"], dict):
                    self.state[name] = stored["data"]
            except Exception:
                self.note(name, "未能读取插件数据")

    def validate(self, m, row, editing=True):
        require(type(row["enabled"]) is bool and type(row["priority"]) is int
                and 1 <= row["priority"] <= 1000 and type(row["order"]) is int)
        require(row["mode"] in ("observe", "enhance", "takeover"))
        modes = ["observe", "enhance", "takeover"]
        require(modes.index(row["mode"]) <= modes.index(m["mode"]))
        accounts = strings(row["accounts"])
        require(all(a.isascii() and a.isdigit() for a in accounts))
        if editing:
            require(set(accounts) <= set(self.p._all_uins()), "请选择当前控制台账号")
        groups=row.get("groups",{})
        require(isinstance(groups,dict) and set(groups)<=set(accounts))
        for a,vals in groups.items():
            require(all(g.isdecimal() for g in strings(vals)))
            if editing:require(set(vals)<=self.groups(a),"群不在账号当前范围内")
        if row["enabled"]:
            require(not m.get("missing_modules"),"运行环境缺少依赖")
            require(m["trusted"], "未签名插件需要在设备上核准 SHA-256")
            require(accounts or m["scope"] == "global", "请先选择生效账号")
        require(isinstance(row["overrides"], dict) and set(row["overrides"]) <= set(accounts))
        require(not row["overrides"] or m["scope"] != "global")
        for uid, values in [("", row["settings"]), *row["overrides"].items()]:
            require(isinstance(values, dict))
            for k, v in values.items():
                spec = m["schema"][k]
                require(not uid or spec.get("scope") != "global")
                field(spec, v)

    def reindex(self):
        self.api_values.clear()
        active = {k for k in self.entries if self.config[k]["enabled"] and k not in self.pending_restart}
        for _ in range(len(active)):
            for k in list(active):
                if (not set(self.entries[k]["requires"]) <= active
                        or any(version(self.entries[d]["version"]) < version(v)
                               for d,v in self.entries[k]["min_versions"].items())):
                    active.discard(k)
        self.subs = {}
        self.needs_messages=any("on_raw_message" in self.entries[k]["events"] or "read_history" in self.entries[k]["permissions"] for k in active)
        for k in sorted(active, key=lambda i: (-self.config[i]["priority"], self.config[i]["order"], i)):
            for evt in self.entries[k]["events"]:
                self.subs.setdefault(evt, []).append(k)
            for hook,feature in v4.HOOKS.items():
                if any(x["feature"]==feature for x in self.entries[k].get("providers",{}).values()):
                    self.subs.setdefault(hook,[])

    async def kill(self):
        proc, self.proc = self.proc, None
        if proc:
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
            await proc.wait()

    async def rpc(self, msg):
        n=msg.get("instance",[""])[0]
        if n and self.entries[n]["api_version"]>=3:
            proc=self.independent.get(n)
            if proc is None or proc.returncode is not None:
                proc=self.independent[n]=await self.new_worker()
            return await self.exchange(proc,msg)
        if not self.proc or self.proc.returncode is not None:
            self.proc = await asyncio.create_subprocess_exec(
                sys.executable, "-I", "-S", "-B", str(Path(__file__).resolve()),
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL, cwd=self.root,
                creationflags=getattr(__import__("subprocess"), "CREATE_NO_WINDOW", 0))
        self.proc.stdin.write(encode(msg)+b"\n")
        await self.proc.stdin.drain()
        return json.loads(await self.proc.stdout.readline())

    def active(self, name, uid):
        if uid:
            return uid in self.config[name]["accounts"] and uid in self.p._all_uins()
        return self.entries[name]["scope"] != "account"

    async def invoke(self, name, event, uid, payload, limit, media=None):
        row, m = self.config[name], self.entries[name]
        perms = m["permissions"]
        scope = m["scope"]
        key = uid if scope != "global" else "*"
        state = self.state[name]
        settings = {k: v["default"] for k, v in m["schema"].items()}
        settings.update(row["settings"])
        settings.update(row["overrides"].get(uid, {}))
        ctx = dict(event=event, uid=uid, settings=settings, state=state.get(key, {}),
                   data=payload, mode=row["mode"], time=time.time(), account={})
        if m["api_version"]>=3:self.context_v3(name,ctx)
        if "read_profile" in perms:
            ctx["profiles"]=self.profiles(name)
        if event=="on_command" and m["api_version"]==1:
            ctx["data"]={k:v for k,v in payload.items() if k not in ("group","message_id")}
        if not uid and event == "on_timer" and "read_stats" in perms:
            from .daily_stats import get_daily_stats
            stats_book = get_daily_stats()
            ctx["data"] = {"income":{a:int(stats_book.today(a).get("income") or 0)
                                     for a in row["accounts"] if a in self.p._all_uins()}}
        if scope == "hybrid":
            ctx["shared"] = state.get("*", {})
        if uid:
            s = self.p._accounts.get(uid, {})
            account = ctx["account"]
            account.update({k:s.get(k) for k in ("phase", "cycle", "casts", "stamina", "last_cast_ts", "last_reel_ts")})
            if "read_policy" in perms:
                account["policy"]={k:self.p._acc_get_for(uid,k,None) for k in v4.POLICIES}
            if "read_bag" in perms and isinstance(s.get("items"),list):
                account["items"] = [{k:it.get(k) for k in ("id","name","held")} for it in (s.get("items") or [])[:300] if isinstance(it,dict)]
            if "read_effects" in perms:
                account["wave"] = s.get("rare_effect_layers", 0)
            if "read_stats" in perms:
                from .daily_stats import get_daily_stats
                account["today"] = get_daily_stats().today(uid)
        if "api_imports" in m:
            ctx["imports"]=self.api_inputs(name,uid,ctx["data"])
        if "custom_api" in m:
            ctx["api"]=v4.custom_results(self,name,event,uid,ctx["data"],settings,ctx.get("imports",{}))
            if ctx["api"] is None:
                return {}
        started = time.monotonic()
        stats = self.stats.setdefault(name, dict(calls=0, errors=0, streak=0, ms=0))
        stats["calls"] += 1
        received = False
        try:
            msg = dict(instance=[name, uid if scope == "account" else "*"],
                       path=str(self.path(row)), sha256=row["sha256"], context=ctx)
            answer = await asyncio.wait_for(self.rpc(msg), timeout=limit)
            received = True
            require("error" not in answer, answer.get("error", "执行异常"))
            result = answer["result"]
            require(isinstance(result, dict))
            action = result.get("action", "PASS")
            require(action in ("PASS","MODIFY","HANDLED","BLOCK","DEFER"), "返回值无效")
            if event=="on_decide":
                v4.validate_decision(payload,result)
                require("job" not in result and "publish" not in result and "wait" not in result)
            if action == "MODIFY" or (action == "HANDLED" and event in ("before_item_plan","before_bait_plan","before_offering")):
                if event in ("before_item_plan","before_bait_plan"):
                    strings(result["items"], set(payload["items"]))
                elif event == "before_offering":
                    require(re.fullmatch(r"[\w ]{1,40}", result["answer"]) and result["answer"].strip())
                else:
                    raise ValueError("此事件不支持修改")
            if event == "before_cast" and action != "PASS":
                require(type(result.get("seconds",5)) is int and 1 <= result.get("seconds",5) <= 300)
            exports=result.get("api_values") if "api_exports" in m else None
            if exports is not None:
                require(isinstance(exports,dict) and set(exports)<=m["api_exports"].keys()
                        and len(encode(exports))<=4096 and uid and payload.get("group")
                        and self.permitted(name,uid,payload["group"]),"共享结果无效或未授权")
            if m["api_version"]>=3:self.returned(name,uid,event,payload,result)
            require(isinstance(answer["state"], dict) and isinstance(answer["shared"], dict))
            next_state = dict(state)
            next_state[key] = answer["state"]
            if scope == "hybrid":
                next_state["*"] = answer["shared"]
            require(len(encode(next_state)) <= 512*1024)
            if state != next_state:
                if m["storage"] == "persistent":
                    await asyncio.to_thread(save, self.data/name/"state.json", encode(dict(scope=scope, data=next_state)))
                self.state[name] = next_state
            if m["api_version"]>=2 and "job" in result and event not in ("on_stop","on_task_done","on_task_error","on_delivery"):
                require(event not in (DECISIONS|{"before_bait_plan"}) or (event=="on_command" and "reply" in perms and row["mode"]!="observe"))
                if not self.enqueue(name,event,uid,payload,result["job"],media):
                    return {}
            if exports:
                self.publish_values(name,uid,payload,exports)
            stats["streak"] = 0
            if result.get("log"):
                self.note(name, result["log"])
            return result
        except asyncio.CancelledError:
            if m["api_version"]>=3:
                await self.drop_worker(name)
            else:
                await self.kill()
            raise
        except Exception as e:
            if m["api_version"]>=3:
                if not received:
                    await self.drop_worker(name)
            elif not isinstance(e, (ValueError, KeyError, TypeError)) or isinstance(e, json.JSONDecodeError):
                await self.kill()
                if self.started and self.subs:
                    job = asyncio.create_task(self.prepare())
                    self.jobs.add(job)
                    job.add_done_callback(self.jobs.discard)
            stats["errors"] += 1
            stats["streak"] += 1
            self.note(name, event+" "+(str(e)[:60] if type(e) is ValueError else type(e).__name__))
            if stats["streak"] >= 5:
                row["enabled"] = False
                self.reindex()
                for stale in list(self.independent):
                    if not self.live(stale,self.generation):await self.drop_worker(stale)
                self.refresh_media()
                self.note(name, "连续异常 5 次，已停用")
                await asyncio.to_thread(save, self.index, encode(self.config))
                if not self.subs:
                    if self.timer:
                        self.timer.cancel()
                        self.timer = None
                    await self.kill()
            return {}
        finally:
            stats["ms"] = round(1000*(time.monotonic()-started), 1)


    async def dispatch(self, event, uid, payload=None, only=None, media=None):
        if event in v4.HOOKS and self.routes:
            choice=await self.hook(event,uid,payload or {})
            if choice is not None:
                return choice
        if event not in self.subs:
            return {}
        decision = event in DECISIONS or event in ("before_bait_plan","on_decide")
        end = time.monotonic() + (.15 if event=="on_decide" and (payload or {}).get("feature") in ("bite","reel") else .2 if decision else 2)
        generation = self.generation
        data = dict(payload or {})
        result = {}
        try:
            await asyncio.wait_for(self.lock.acquire(), .04 if decision else 1)
        except asyncio.TimeoutError:
            return {}
        try:
            if generation != self.generation:
                return {}
            for name in self.subs.get(event, ()):
                if name not in self.subs.get(event, ()):
                    continue
                if only and name != only or not self.active(name, uid):
                    continue
                m, row = self.entries[name], self.config[name]
                if uid and data.get("group") and not self.permitted(name,uid,data["group"]):
                    continue
                if uid and event in DECISIONS and not data.get("group") and self.config[name].get("groups",{}).get(uid) is not None:
                    target=str(self.p._acc_get_for(uid,"group_b" if event=="before_cast" else "group_a",""))
                    if not target or not self.permitted(name,uid,target):
                        continue
                if event == "on_command" and data["command"] not in m["commands"]:
                    continue
                left = end - time.monotonic()
                if left < .01:
                    break
                if event=="on_command" and m["api_version"]>=2 and (row["mode"]=="observe" or "reply" not in m["permissions"]):
                    continue
                response = await self.invoke(name, event, uid, data, min(.2 if decision else .6, left),media)
                if event in v4.EVENTS and only:
                    return response
                if event=="on_command" and m["api_version"]>=2 and "job" in response and not response.get("reply"):
                    return {"name":name,"queued":True}
                if not decision or row["mode"] == "observe" or not row["enabled"]:
                    continue
                permission = {"before_cast":"control_cast", "before_item_plan":"use_item","before_bait_plan":"control_bait",
                              "before_item_use":"use_item", "before_discard":"control_discard",
                              "before_offering":"control_offering", "on_command":"reply"}[event]
                if permission not in m["permissions"]:
                    continue
                action = response.get("action", "PASS")
                if action == "PASS":
                    continue
                if event == "on_command":
                    reply = response.get("reply")
                    if action == "HANDLED" and isinstance(reply, str) and 0 < len(reply.strip()) <= 500:
                        return {"reply":reply, "name":name}
                    continue
                if row["mode"] != "takeover" and not (action == "MODIFY" and event in ("before_item_plan","before_bait_plan","before_offering")):
                    continue
                if event == "before_cast" and action in ("DEFER", "BLOCK", "HANDLED"):
                    sec = response.get("seconds", 5)
                    require(type(sec) is int and 1 <= sec <= 300)
                    return {"delay":sec,"name":name}
                if event in ("before_discard","before_item_use") and action in ("BLOCK","HANDLED"):
                    return {"block":True, "name":name}
                if event in ("before_item_plan","before_bait_plan"):
                    if action == "BLOCK":
                        return {"items":[]}
                    if action in ("MODIFY","HANDLED"):
                        items = strings(response["items"], set(data["items"]))
                        data["items"] = items
                        result = {"items":items}
                        if action == "HANDLED":
                            return result
                if event == "before_offering" and action in ("MODIFY","HANDLED"):
                    answer = response["answer"]
                    require(isinstance(answer, str) and re.fullmatch(r"[\w \u4e00-\u9fff]{1,40}", answer)
                            and answer.strip(), "供奉词无效")
                    data["answer"] = answer
                    result = {"answer":answer}
                    if action == "HANDLED":
                        return result
            return result
        except Exception as exc:
            self.note("core", event + " 已回退 " + type(exc).__name__)
            return {}
        finally:
            self.lock.release()

    def emit(self, event, uid, only=None, **payload):
        if event not in self.subs or len(self.jobs) >= 64:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        t = loop.create_task(self.dispatch(event, str(uid), payload, only))
        self.jobs.add(t)
        t.add_done_callback(self.jobs.discard)

    def lifecycle(self, event, name):
        if self.entries[name]["scope"] == "account":
            return self.config[name]["accounts"]
        return [""]

    async def periodic(self):
        while self.subs:
            now = time.monotonic()
            self.tick3(now)
            if ("on_image" in self.subs or "on_ocr" in self.subs) and now>=self.next_media_check:
                self.next_media_check=now+30
                self.refresh_media()
            for name in self.subs.get("on_timer", ()):
                if now >= self.timers.get(name, 0):
                    self.timers[name] = now + self.entries[name]["interval"]
                    for uid in self.lifecycle("on_timer", name):
                        self.emit("on_timer", uid, name)
            if "on_online" in self.subs or "on_offline" in self.subs or "on_reconnect" in self.subs:
                for uid, hub in list(self.p.hubs.items()):
                    online = uid in getattr(hub, "_connections", {})
                    if self.online.get(uid) != online:
                        if online and self.online.get(uid) is False:
                            self.emit("on_reconnect",uid)
                        self.online[uid] = online
                        self.emit("on_online" if online else "on_offline", uid)
            await asyncio.sleep(2)

    async def warm(self):
        for n in {n for v in self.subs.values() for n in v}:
            if self.entries[n]["api_version"]>=3 and n not in self.independent:
                try:
                    proc=self.independent[n]=await self.new_worker()
                    await asyncio.wait_for(self.exchange(proc,{"evict":""}),5)
                except Exception:
                    await self.drop_worker(n)
                    self.note(n,"独立工作进程预热失败")
        if any(self.entries[n]["api_version"]<3 for v in self.subs.values() for n in v) and not self.proc:
            try:
                await asyncio.wait_for(self.rpc({"evict":""}), 5)
            except Exception as e:
                await self.kill()
                self.note("core", "工作进程预启动失败 "+type(e).__name__)

    async def prepare(self):
        async with self.lock:
            await self.warm()

    def start(self):
        self.started = True
        if self.subs:
            self.refresh_media()
            job = asyncio.create_task(self.prepare())
            self.jobs.add(job)
            job.add_done_callback(self.jobs.discard)
        for name in self.subs.get("on_start", ()):
            for uid in self.lifecycle("on_start", name):
                self.emit("on_start", uid, name)
        if any(k in self.subs for k in ("on_online","on_offline","on_timer","on_image","on_trigger","on_ocr","on_schedule","on_state_change","on_receipt","on_reconnect")):
            self.timer = asyncio.create_task(self.periodic())

    async def close(self):
        self.started = False
        if self.scan_task and not self.scan_task.done():
            self.scan_window=None
            await asyncio.gather(self.scan_task,return_exceptions=True)
        await self.stop_jobs()
        if not (self.subs or self.proc or self.jobs or self.timer or self.independent):
            return
        self.generation += 1
        if self.timer:
            self.timer.cancel()
            await asyncio.gather(self.timer, return_exceptions=True)
            self.timer = None
        tasks = list(self.jobs)
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        try:
            async def finish():
                for name in self.subs.get("on_stop", ()):
                    for uid in self.lifecycle("on_stop", name):
                        await self.dispatch("on_stop", uid, only=name)
            await asyncio.wait_for(finish(), 1.5)
        except asyncio.TimeoutError:
            pass
        async with self.lock:
            await self.kill()
        for n in list(self.independent):
            await self.drop_worker(n)
        self.history.clear()
        self.waits.clear()
        self.timers.clear()
        self.online.clear()
        self.deferred.clear()

    def view(self):
        active = {n for names in self.subs.values() for n in names}
        return dict(features=v4.FEATURES,providers=self.choices(),routes=self.routes,accounts=[u for u in self.p._all_uins() if u.isdigit()],
                    groups={u:sorted(self.groups(u)) for u in self.p._all_uins() if u.isdigit()},
                    plugins=[dict(manifest=m,widget=self.widgets.get(k,"") if k in active else "",previous=(self.root/(k+".previous")).is_file(),panel=self.cards.get(k,""), queued=len(self.queues.get(k,())),
                                  busy=bool(k in self.runners and not self.runners[k].done()), config=self.config[k], stats=self.stats.get(k, {}),
                                  active=k in active, pending=k in self.pending_restart)
                             for k,m in self.entries.items()],
                    logs=list(self.logs), worker=bool(self.independent or self.proc and self.proc.returncode is None))

    async def change(self, body):
        async with self.changes:
            return await self._change(body)

    async def _change(self, body):
        action = body["action"]
        name = body.get("id")
        config = deepcopy(self.config)
        entries = self.entries.copy()
        pending = self.pending_restart.copy()
        old = None
        if action in ("inspect","install"):
            raw = base64.b64decode(body["zip"], validate=True)
            m = await asyncio.to_thread(self.inspect, raw)
            name = m["id"]
            if action == "inspect":
                return {"manifest":m, "exists":name in entries}
            require(body.get("confirm") == m["sha256"], "请确认安装包摘要")
            require(len(entries) < 40 or name in entries, "最多安装 40 个插件")
            prev = config.get(name, {})
            if prev:
                old = self.path(prev)
            row = dict(enabled=False, priority=m["priority"], order=prev.get("order",len(entries)),
                       accounts=[], settings={}, overrides={}, mode=m["mode"], sha256=m["sha256"])
            if name in entries and entries[name]["scope"] == m["scope"]:
                for k in ("accounts", "priority", "settings", "overrides"):
                    row[k] = prev[k]
                try:
                    self.validate(m, row, False)
                except (KeyError, TypeError, ValueError):
                    row.update(settings={}, overrides={})
            if prev:
                row["groups"]={a:gs for a,gs in prev.get("groups",{}).items() if a in row["accounts"]}
                if old!=self.path(row) and old.is_file():
                    await asyncio.to_thread(save,self.root/(name+".previous"),old.read_bytes())
            entries[name], config[name] = m, row
            await asyncio.to_thread(save, self.path(row), raw)
            if not m["hot_reload"]:
                pending.add(name)
            else:
                pending.discard(name)
        elif action == "disable_all":
            for row in config.values():
                row["enabled"] = False
        elif action == "order":
            ids = strings(body["ids"])
            require(set(ids) == set(entries))
            for i,k in enumerate(ids):
                config[k]["order"] = i
        else:
            require(name in entries, "插件不存在")
            m, row = entries[name], config[name]
            if action == "remove":
                old = self.path(config.pop(name))
                del entries[name]
                pending.discard(name)
            elif action == "reload":
                require(m["hot_reload"], "该插件需要重启主程序")
                fresh = await asyncio.to_thread(self.inspect, self.path(row).read_bytes())
                require(fresh["sha256"] == row["sha256"] and fresh["id"] == name)
                if not fresh["trusted"]:
                    row["enabled"] = False
                entries[name] = fresh
            elif action == "save":
                options = body["config"]
                require(set(options) <= {"enabled","priority","accounts","settings","overrides","mode","groups"})
                row.update(options)
                if row["enabled"]:
                    require(body.get("confirm") == row["sha256"], "请确认授权")
                    fresh = await asyncio.to_thread(self.inspect, self.path(row).read_bytes())
                    require(fresh["sha256"] == row["sha256"])
                    entries[name] = m = fresh
                self.validate(m, row)
            else:
                raise ValueError("操作无效")
        active = {k for k in entries if config[k]["enabled"]}
        for k in active:
            meta = entries[k]
            missing = set(meta["requires"]) - active
            require(not missing, "缺少已启用依赖 "+",".join(sorted(missing)))
            for dep, v in meta["min_versions"].items():
                require(version(entries[dep]["version"]) >= version(v), "请先升级依赖 "+dep+" 至 "+v)
            for other in active - {k}:
                if set(config[k]["accounts"]) & set(config[other]["accounts"]):
                    require(not (set(meta["commands"])|set(meta.get("aliases",{}))) & (set(entries[other]["commands"])|set(entries[other].get("aliases",{}))), "指令冲突 "+other)
            conflicts = set(meta["conflicts"]) & active
            require(not conflicts, "与已启用插件冲突 "+",".join(sorted(conflicts)))
        checked = set()
        while checked != active:
            ready = {k for k in active - checked if set(entries[k]["requires"]) <= checked}
            require(ready, "插件依赖形成循环")
            checked.update(ready)
        require(len(encode(config)) <= 1024*1024)
        running = self.started
        was = set(n for names in self.subs.values() for n in names)
        changed = was if action == "disable_all" else ({name} if action != "order" else set())
        if running:
            for n in changed & set(self.subs.get("on_stop", ())):
                for uid in self.lifecycle("on_stop", n):
                    await self.dispatch("on_stop", uid, only=n)
        async with self.lock:
            self.generation += 1
            await self.stop_jobs()
            self.cards.pop(name,None)
            self.history.clear()
            self.waits.clear()
            for n in changed:
                self.widgets.pop(n,None)
                self.notices.pop(n,None)
                await self.drop_worker(n)
            if action=="remove":
                (self.root/(name+".previous")).unlink(missing_ok=True)
            if action != "order":
                self.deferred.clear()
            for n in set(self.independent)-active:
                await self.drop_worker(n)
            if self.proc and changed:
                if not active:
                    await self.kill()
                else:
                    try:
                        await asyncio.wait_for(self.rpc({"evict":name}), .3)
                    except Exception:
                        await self.kill()
            await asyncio.to_thread(save, self.index, encode(config))
            self.config, self.entries, self.pending_restart = config, entries, pending
            if action in ("install","reload"):
                self.stats.pop(name, None)
                if action == "install":
                    self.load_state(name)
            if action == "remove":
                self.state.pop(name, None)
                self.stats.pop(name, None)
                if body.get("purge") is True:
                    try:
                        import shutil
                        if (self.data/name).is_dir():
                            await asyncio.to_thread(shutil.rmtree,self.data/name)
                    except OSError:
                        self.note(name, "数据清理失败")
            if old and (name not in config or self.path(config[name]) != old):
                try:
                    old.unlink(missing_ok=True)
                except OSError:
                    self.note(name, "旧插件包清理失败")
            self.note(name or "core", action)
            self.reindex()
            if running:
                self.refresh_media()
                await self.warm()
                for n in self.subs.get("on_start", ()):
                    if n in changed or n not in was:
                        for uid in self.lifecycle("on_start", n):
                            self.emit("on_start", uid, n)
                periodic = any(k in self.subs for k in ("on_online","on_offline","on_timer","on_image","on_trigger","on_ocr","on_schedule","on_state_change","on_receipt","on_reconnect"))
                if not periodic and self.timer:
                    self.timer.cancel()
                    self.timer = None
                if periodic and (not self.timer or self.timer.done()):
                    self.timer = asyncio.create_task(self.periodic())
        return self.view()

    async def api(self, request):
        from aiohttp import web
        from .webui.common import _check_token
        if not _check_token(self.p, request):
            raise web.HTTPForbidden()
        if request.method == "GET":
            if "file" in request.query:
                n=request.query.get("id")
                if n not in self.entries or "panel" not in self.entries[n]["permissions"]:
                    raise web.HTTPForbidden()
                try:
                    path=self.output_path(n,request.query["file"])
                    return web.Response(body=await asyncio.to_thread(path.read_bytes),content_type="image/png",
                                        headers={"Cache-Control":"no-store","X-Content-Type-Options":"nosniff"})
                except (OSError,ValueError):
                    raise web.HTTPNotFound()
            return web.json_response(self.view(), headers={"Cache-Control":"no-store"})
        origin = request.headers.get("Origin")
        if origin and origin != f"{request.scheme}://{request.host}":
            raise web.HTTPForbidden()
        if request.content_type != "application/json":
            raise web.HTTPUnsupportedMediaType()
        try:
            buf=bytearray()
            async for chunk in request.content.iter_chunked(65536):
                require(len(buf)+len(chunk)<=BUNDLE*4//3+4096)
                buf.extend(chunk)
            data=json.loads(buf)
            require(isinstance(data, dict))
            if data.get("action") in ("action_start","action_stop","action_status"):
                return web.json_response(self.action_request(data))
            if data.get("action")=="provider":
                return web.json_response(await self.select_provider(data,save,encode))
            if data.get("action") == "transfer_status":
                job = self.market_transfers.get(data.get("transfer"))
                return web.json_response(job[1] if job else {},headers={"Cache-Control":"no-store"})
            if data.get("action") in ("catalog","download","rollback"):
                return web.json_response(await self.tracked_market(data))
            if data.get("action") in ("page","history","replay","widgets"):
                return web.json_response(await self.extras(data))
            if data.get("action") in ("panel","files"):
                n=data["id"]
                require(n in self.entries and "panel" in self.entries[n]["permissions"])
                if data["action"]=="files":
                    folder=self.data/n/"files"/"reports"
                    files=await asyncio.to_thread(lambda: sorted(folder.glob("*.png"),key=lambda p:p.stat().st_mtime, reverse=True))
                    return web.json_response({"files":[p.name for p in files[:40]]})
                uid=str(data.get("uid",""))
                require(uid and n in self.subs.get("on_panel",()) and self.active(n,uid))
                await self.dispatch("on_panel",uid,{},only=n)
                return web.json_response(self.view())
            return web.json_response(await self.change(data))
        except Exception as exc:
            text = str(exc)[:160] if type(exc) is ValueError else "插件包或配置无效，请检查格式、签名和权限"
            return web.json_response({"error": text}, status=400)



OBSERVED = {"record.snapshot":"on_record_update", "wave.change":"on_wave_change",
            "rare.queued":"on_rare", "hold.on":"on_shade_start", "hold.off":"on_shade_end",
            "cast.ack_timeout":"on_cast_timeout", "cast.timeout_reel":"on_cast_timeout"}


class PluginMixin(v4.StrategyMixin):
    def _log_event(self, text, evt=None, **fields):
        result = super()._log_event(text, evt, **fields)
        p = getattr(self, "plugins", None)
        if p and evt in OBSERVED and OBSERVED[evt] in p.subs:
            p.emit(OBSERVED[evt], str(fields.get("uin") or self._current_uin()))
        return result

    def _plugin_message(self, uid, event):
        token = self._UIN.set(uid)
        try:
            group = str(event.get_group_id() or "")
            if not group or group not in (self.group_a, self.group_b):
                return
            sender = str(event.get_sender_id() or "")
            text = str(event.message_str or "")[:1000]
            p = self.plugins
            mid = str(getattr(getattr(event, "message_obj", None), "message_id", "") or "")
            key = (uid, group, sender, mid, text)
            now = time.monotonic()
            if now - p.seen.get(key, -10) < 5:
                return
            if len(p.seen) >= 256:
                p.seen.pop(next(iter(p.seen)))
            p.seen[key] = now
            p.record(uid,event,group,sender,mid,text)
            p.emit("on_message", uid, text=text, group=group, sender=sender)
            if (sender == self.game_bot and group == self.group_b and "on_catch" in p.subs
                    and self._all_mentioned(event) == [uid] and re.search(r"成功钓到|钓到了|本次收获", text)):
                p.emit("on_catch", uid)
        except Exception:
            pass
        finally:
            self._UIN.reset(token)

    async def _plugin_command(self, uid, event, group, raw):
        p = self.plugins
        parts = raw.split(maxsplit=1)
        if not parts:return False
        for n in p.subs.get("on_command",()):
            if p.active(n,uid) and p.permitted(n,uid,str(group)):
                parts[0]=p.entries[n].get("aliases",{}).get(parts[0],parts[0])
        if not any(parts[0] in p.entries[n]["commands"] and p.active(n, uid) and p.permitted(n,uid,str(group))
                   for n in p.subs.get("on_command", ())):
            return False
        if not self.enabled or self.dry_run or not self._console_allowed(event):
            return False
        if len(p.jobs) >= 64:
            return False
        if not self._command_seen(event, group, raw):
            return True
        job = self._background(self._plugin_reply(p.generation, uid, group, event, parts))
        p.jobs.add(job)
        job.add_done_callback(p.jobs.discard)
        return True

    async def _plugin_reply(self, generation, uid, group, event, parts):
        p = self.plugins
        if generation != p.generation:
            return
        result = await p.dispatch("on_command", uid, {"command":parts[0], "args":parts[1][:300] if len(parts)>1 else "", "group":str(group), "message_id":str(event.message_obj.message_id or "")})
        if result.get("reply") and self.enabled and not self.dry_run and self._console_allowed(event):
            reply = " ".join(result["reply"].split()).replace("[", "［")
            end = time.monotonic()+300
            name = result["name"]
            while generation == p.generation and name in p.subs.get("on_command", ()):
                if (not self.enabled or self.dry_run or not self._console_allowed(event)
                        or not p.active(name, uid) or group not in (self.group_a, self.group_b)):
                    return False
                if self._profit_ready(group) and not self._pending_charm() and uid not in self._receipts:
                    ok = await self._send(group, "[插件] "+reply, with_at=False, reason="plugin.reply")
                    if not ok:
                        p.note(name, "指令回复未发出")
                    break
                if time.monotonic() >= end:
                    p.note(name, "指令回复过期")
                    break
                await asyncio.sleep(1)
            return True
        return False

    async def _plugin_delay(self, action):
        p, uid = self.plugins, self._current_uin()
        if uid in p.deferred:
            if time.monotonic() < p.deferred[uid]:
                return True
            del p.deferred[uid]
            return False
        def protected():
            return (self._pending_charm() or self._rare_cleanse_blocks_cast() or uid in self._using
                    or uid in self._receipts or self._pause_reason() or not self.enabled
                    or (self.cloud_updater and self.cloud_updater.draining))
        if protected():
            return False
        before = tuple(self._state.get(k) for k in ("phase","last_cast_ts","next_cast_at"))
        choice = await p.dispatch("before_cast", uid, {"action":action})
        if protected() or before != tuple(self._state.get(k) for k in ("phase","last_cast_ts","next_cast_at")):
            return True
        if choice.get("delay"):
            p.deferred[uid] = time.monotonic()+choice["delay"]
            p.note(choice["name"], "推迟抛竿 %d 秒" % choice["delay"])
            return True
        return False

    async def cmd_cast(self, reason="cast", action=None):
        ok = await super().cmd_cast(reason, action)
        if self.plugins.subs:
            self.plugins.emit("after_cast", self._current_uin(), ok=bool(ok), dry_run=self.dry_run)
        return ok

    async def cmd_reel(self, reason="reel"):
        if self.plugins.subs:
            if reason.startswith("auto.bite"):
                self.plugins.emit("on_bite", self._current_uin())
            self.plugins.emit("before_reel", self._current_uin())
        if reason.startswith("auto.") and not self.dry_run and self.plugins.provider("reel",self._current_uin(),self.group_b):
            ok=await self.run_reel(reason,super().cmd_reel)
        else:
            ok = await super().cmd_reel(reason)
        if self.plugins.subs:
            self.plugins.emit("after_reel", self._current_uin(), ok=bool(ok), dry_run=self.dry_run)
        return ok

    async def cmd_use(self, item_id):
        ok = await super().cmd_use(item_id)
        if self.plugins.subs:
            self.plugins.emit("after_item_use" if ok else "on_item_failed", self._current_uin(),
                              item=str(item_id), dry_run=self.dry_run)
        return ok

    async def cmd_discard(self, item_id, count=1):
        if "before_discard" in self.plugins.subs and not self.dry_run:
            decision = await self.plugins.dispatch("before_discard", self._current_uin(),
                                                   {"item":str(item_id),"count":count})
            if decision.get("block"):
                return False
        return await super().cmd_discard(item_id, count)

    async def _handle_shortage(self, info):
        if self.plugins.subs:
            self.plugins.emit("on_stamina_low", self._current_uin())
        return await super()._handle_shortage(info)
