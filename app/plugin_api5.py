"""Versioned host capabilities. Worker replies are data, never host source code."""
from __future__ import annotations

import asyncio
import contextvars
import hashlib
import json
import os
import re
import time
import uuid
from collections import deque
from copy import deepcopy
from datetime import datetime, timezone, timedelta

from .components import At

CAPS = dict(rich_delivery=2, file_delivery=2, admin_mentions=2, delivery_receipt=2,
            delivery_queue=1, file_manager=1, game_events=1, service_discovery=1,
            workflows=1, service_calls=1, command_templates=1, resource_snapshot=1,
            shop_funding=1, task_checkpoint=1, game_domains=1, ledger=1,
            plugin_tools=1, extension_slots=1, web_requests=1)
EVENTS = {"on_cast_success","on_reel_success","on_inventory_update","on_item_result",
          "on_stamina_change","on_account_online","on_account_offline","on_account_added",
          "on_ocr_result","on_rare_confirmed","on_daily_reset","on_flow","on_service","on_result","on_signal","on_clock","on_transaction"}
PERMS = {"manage_files","group_files","recall_own","send_file","mention_admins","workflow","replace_flow","command_template","automatic_confirmation","transfer_coins",
         "coordinate","provide_service","call_service","network","read_resources","consume_resources"}
SLOTS = {"overview","account","items","stats","settings","navigation","tasks","notice"}
KEY = re.compile(r"[a-z][a-z0-9_]{0,39}")
POINT = re.compile(r"[a-z][a-z0-9_.-]{0,79}")
CST = timezone(timedelta(hours=8))
PRIORITY = contextvars.ContextVar("flow_priority", default=None)


def need(ok, text="API 5 声明或操作不符合授权"):
    if not ok:
        raise ValueError(text)


def integer(value, low=0, high=10**12):
    need(type(value) is int and low <= value <= high, "整数超出允许范围")
    return value


def day(now):
    return datetime.fromtimestamp(now, CST).date().isoformat()


def compact(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",",":"))


def validate(m):
    names = {"flows","services","calls","templates","endpoints","clocks","slots","resources"}
    if m["api_version"] != 5:
        return
    need(tuple(map(int,m.get("min_core_version","0").split("."))) >= (7,0,0), "API 5 最低版本 7.0.0")
    perms, events = set(m["permissions"]), set(m["events"])
    needs = m.get("requires_capabilities",{})
    if "on_ocr_result" in events:
        need({"shared_ocr","read_images"}<=perms,"复用 OCR 需要共享识别与图片读取权限")
    if "on_inventory_update" in events:
        need("read_bag" in perms,"库存事件需要读取背包权限")
    if "on_stamina_change" in events:
        need("read_resources" in perms,"资源事件需要读取资源权限")
    if "group_files" in perms:
        need({"send_group","send_file"}<=perms,"群文件管理需要群发送和文件权限")
    if "send_file" in perms:
        need("background_task" in perms and perms.intersection({"send_private","send_group"}),"发送文件需要后台任务和发送权限")
    if "mention_admins" in perms:
        need({"send_group","background_task"} <= perms,"提醒管理员需要后台任务和群发送权限")
    for k in names:
        x = m.setdefault(k,{})
        need(isinstance(x,dict) and len(x)<=40 and all(KEY.fullmatch(key) for key in x))
    for field, right, event in (("flows","workflow","on_flow"),("services","provide_service","on_service"),
                                ("calls","call_service","on_result"),("templates","command_template","on_result"),
                                ("endpoints","network","on_result"),("clocks","workflow","on_clock")):
        need(not m[field] or right in perms and event in events,field+" 缺少权限或回调")
    need("on_signal" not in events or "bus" in perms)
    for k, spec in m["flows"].items():
        need(isinstance(spec,dict) and not set(spec)-{"point","stage","timeout_ms","fallback","label"})
        point, stage = spec["point"], spec["stage"]
        need(POINT.fullmatch(point) and stage in ("before","after","replace"))
        if stage=="replace":
            need("replace_flow" in perms and m["mode"]=="takeover")
        if point.startswith("send."):
            need("read_messages" in perms)
        integer(spec.get("timeout_ms",150),10,2000)
        need(spec.get("fallback","builtin") in ("builtin","skip","pause"))
    for key, spec in m["services"].items():
        need(isinstance(spec,dict) and set(spec) <= {"version","label","inputs","outputs"})
        integer(spec["version"],1,999)
        for part in ("inputs","outputs"):
            fields=spec.get(part,{})
            need(isinstance(fields,dict) and len(fields)<=32 and all(KEY.fullmatch(k) and v in TYPES for k,v in fields.items()))
        m["bindings"]["service."+key]=spec["version"]
    for spec in m["calls"].values():
        need(set(spec)=={"plugin","service","version"} and spec["plugin"]!=m["id"] and
             KEY.fullmatch(spec["plugin"]) and KEY.fullmatch(spec["service"]))
        integer(spec["version"],1,999)
    for spec in m["templates"].values():
        need({"text","effect"}<=set(spec)<= {"text","effect","confirm","success","reject","timeout","retries","group","priority"})
        need(spec["effect"] in ("query","consume","confirm") and spec.get("group","a") in ("a","b"))
        need({"send_group","read_messages","wait_receipt"}<=perms)
        if spec["effect"]!="query":
            need("consume_resources" in perms)
        for key in ("text","success","reject","confirm"):
            if key in spec:
                t=spec[key]
                need(isinstance(t,str) and 0<len(t)<=300 and not re.search(r"[\r\n\x00]|\[CQ:",t,re.I))
                need(not re.search(r"[{}]",re.sub(r"\{[a-z][a-z0-9_]*\}","",t)))
        need(re.match(r"[^{}\s]",spec["text"]) and not forbidden(spec["text"]))
        need(("confirm" in spec)==(spec["effect"]=="confirm"))
        if "confirm" in spec:
            need("automatic_confirmation" in perms and "success" in spec and spec["success"]!=spec["confirm"])
        if spec["effect"]!="query":
            need("success" in spec)
        integer(spec.get("timeout",15),2,300)
        integer(spec.get("retries",0),0,3 if spec["effect"]=="query" else 0)
        integer(spec.get("priority",5),0 if "replace_flow" in perms else 5,9)
    for url in m["endpoints"].values():
        if isinstance(url,dict):
            need(set(url)=={"url","method"} and url["method"] in ("GET","POST","WS"))
            url=url["url"]
        need(isinstance(url,str) and re.fullmatch(r"https://[a-zA-Z0-9.-]+/[a-zA-Z0-9_./-]*",url))
    for spec in m["clocks"].values():
        if isinstance(spec,dict):
            need(set(spec)=={"expr","catch_up"})
            integer(spec["catch_up"],0,1440)
            spec=spec["expr"]
        cron(spec,time.time())
    for k, slot in m["slots"].items():
        need(slot in SLOTS and (k in m.get("actions",{}) or "custom_page" in perms))
    for spec in m["resources"].values():
        need(isinstance(spec,str) and 0<len(spec)<=40)
    if "shop_funding" in needs or "transfer_coins" in perms:
        need(needs.get("shop_funding")==needs.get("shop_plan")==needs.get("query_identity")==1
             and {"transfer_coins","automatic_confirmation","coordinate","query_identity","send_group",
                  "read_images","read_bag","read_stats","read_messages"}<=perms
             and m["scope"]=="hybrid" and m["mode"]=="enhance" and "on_action" in events,
             "金币调配需要明确的查询、转账和确认权限")
        for k,t in (("funding_member","boolean"),("funding_enabled","boolean"),("funding_mode","string"),("whitelist","string")):
            spec=m["schema"].get(k,{})
            need(spec.get("type")==t and (t!="boolean" or spec["default"] is False))
            need(spec.get("scope","account")==("global" if k in ("funding_enabled","funding_mode") else "account"))


TYPES = {"string":str,"integer":int,"boolean":bool,"list":list,"object":dict}


def schema(fields,data):
    need(isinstance(data,dict) and len(compact(data))<=8192)
    if fields is not None:
        need(fields.keys()==data.keys() and all(type(data[k]) is TYPES[v] for k,v in fields.items()))
    return data


def cron(expr,now):
    # Five Beijing time fields. Ranges, lists, wildcards and step values.
    t=datetime.fromtimestamp(now,CST)
    parts=expr.split()
    need(len(parts)==5 and len(expr)<=100,"定时表达式无效")
    hit=True
    for text,val,lo,hi in zip(parts,[t.minute,t.hour,t.day,t.month,t.isoweekday()%7],[0,0,1,1,0],[59,23,31,12,6]):
        allowed=set()
        for atom in text.split(","):
            body,sep,stride=atom.partition("/")
            step=integer(int(stride) if sep else 1,1,hi+1)
            if body=="*":
                start,end=lo,hi
            else:
                a,_,b=body.partition("-")
                start,end=int(a),int(b or a)
                need(lo<=start<=end<=hi)
            allowed.update(range(start,end+1,step))
        hit &= val in allowed
    return hit


def forbidden(text):
    flat=re.sub(r"\s+","",text)
    return flat.startswith(("赠送金币","赠送道具","商店购买")) or flat in ("是","确认","确定") or "[CQ:" in flat.upper()


def render(pattern,values):
    def expand(match):
        value=values[match[1]]
        need(type(value) in (str,int) and re.fullmatch(r"[\w.-]{1,60}",str(value)))
        return str(value)
    return re.sub(r"\{([a-z][a-z0-9_]*)\}",expand,pattern)


def inherit(old,new):
    if not (old and old["signed"] and new["signed"] and old["trusted"] and new["trusted"]
            and old["id"]==new["id"] and old["scope"]==new["scope"] and old["mode"]==new["mode"]
            and new["hot_reload"] and not new.get("integrated") and not new.get("compat_error")):
        return False
    if any(not set(new.get(k,()))<=set(old.get(k,())) for k in ("permissions","commands","events","requires")):
        return False
    # A package digest identifies one release. The project verification key identifies the signer.
    # A validated v2 choice list adds no operations. Predicate changes to existing
    # options still need approval, as do new permissions or an expanded context.
    if (old.get("bindings", {}).get("item_rules") == new.get("bindings", {}).get("item_rules") == 2
            and ("mode_options" in new.get("item_rules", {}) or "reserve_actions" in new.get("item_rules", {}))):
        if "reserve_actions" in old["item_rules"] and "reserve_actions" not in new["item_rules"]:
            return False
        from .managed_items import compile_options, DEFAULT_OPTIONS
        previous = compile_options(old["item_rules"].get("mode_options", DEFAULT_OPTIONS))
        updated = compile_options(new["item_rules"]["mode_options"])
        if any(updated.get(k) != v for k, v in previous.items()):
            return False
        def stripped(m):
            return dict(m, item_rules={k:v for k,v in m["item_rules"].items() if k not in ("mode_options","reserve_actions")},
                        requires_capabilities={k:v for k,v in m["requires_capabilities"].items()
                                               if k not in ("item_mode_options","item_reserve")})
        old, new = stripped(old), stripped(new)
    if any(new.get("requires_capabilities",{}).get(k,0)>old.get("requires_capabilities",{}).get(k,0)
           for k in new.get("requires_capabilities",{})):
        return False
    return all(old.get(k)==new.get(k) for k in ("templates","calls","endpoints","providers","flows","services",
        "group_reply_setting","supersedes","actions","item_rules","api_imports","api_exports","clocks","aliases","schema","memory_binding","pond_bridge"))


def write(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(".tmp")
    with tmp.open("w",encoding="utf8") as f:
        f.write(compact(data))
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)


def receipt(event, uid, group, bot, sent):
    parts=[x for x in event.get_messages() if isinstance(x,At)]
    stamp=getattr(event.message_obj,"time",None)
    if type(stamp) not in (int,float):
        return False
    return (str(event.get_self_id())==uid and str(event.get_group_id())==group
            and str(event.get_sender_id())==bot and len(parts)==1 and not getattr(parts[0],"synthetic",False)
            and str(parts[0].qq)==uid and stamp and int(sent)<=float(stamp)<=time.time()+2)


class Runtime:
    def __init__(self,h):
        self.h=h
        self.file=h.root/"execution-v5.json"
        self.trace=deque(maxlen=120)
        self.tasks={}
        self.busy=set()
        self.hooks={}
        self.v5=set()
        self.clock=[]
        self.last={}
        self.strikes={}
        self.next_update=time.monotonic()+60
        self.broken=False
        try:
            self.doc=json.loads(self.file.read_bytes()) if self.file.exists() else {}
            for key in ("routes","groups","limits","pending","jobs","resources","transactions","rounds","spent"):
                need(isinstance(self.doc.setdefault(key,{}),dict))
            for row in self.doc["pending"].values():
                row["stage"]="review"
            for key,row in self.doc["jobs"].items():
                if row.get("state")=="executing":
                    row["state"]="interrupted"
            for row in self.doc["transactions"].values():
                if row["stage"] not in ("complete","rejected","resolved"):
                    row["stage"]="review"
        except Exception:
            self.broken=True
            self.doc={k:{} for k in ("routes","groups","limits","pending","jobs","resources","transactions","rounds","spent")}
            h.note("core","执行记录损坏，停止自动交易，请核对备份")

    def save(self):
        need(not self.broken,"执行记录异常")
        try:
            write(self.file,self.doc)
        except Exception:
            self.broken=True
            raise

    def index(self):
        self.hooks={}
        self.clock=[]
        self.v5=set()
        h=self.h
        for n in sorted({n for names in h.subs.values() for n in names},
                        key=lambda n:(-h.config[n]["priority"],h.config[n]["order"],n)):
            m=h.entries[n]
            if m["api_version"]!=5:
                continue
            self.v5.add(n)
            for k,s in m["flows"].items():
                self.hooks.setdefault(s["point"],[]).append((n,k,s))
            for k,expr in m["clocks"].items():
                self.clock.append((n,k,expr))

    def target(self,u):
        token=self.h.p._UIN.set(u)
        try:
            return [self.h.p.group_a,self.h.p.game_bot]
        finally:
            self.h.p._UIN.reset(token)

    def updatable(self,name):
        h=self.h
        if (not self.doc.get("updates",{}).get(name) or name not in h.entries or not h.live(name,h.generation)
                or h.scan_window or getattr(h.p.cloud_updater,"draining",False) or self.doc["pending"]
                or self.doc["jobs"] or any(self.locked(u) for u in h.p._all_uins())):
            return False
        return not getattr(h.p, "_potion_batches", {}) and not h.p._receipts and not h.p._reeling and not h.p._bite_sending and not h.runners and not h.jobs and all(
            s.get("phase") in ("idle","cooldown") and not s.get("refresh_stage")
            and not s.get("pond_upgrade_pending") for s in h.p._accounts.values())

    async def update_plugins(self):
        import base64
        h=self.h
        catalog=await h.market_index(True)
        for name in list(self.doc.get("updates",{})):
            if not self.updatable(name) or name not in catalog:
                continue
            current=h.entries[name]
            version=lambda s:tuple(map(int,s.split(".")))
            if not catalog[name]["compatible"] or version(catalog[name]["version"])<=version(current["version"]):
                continue
            raw,m=await h.catalog_package(name)
            if not inherit(current,m):
                h.note(name,"插件新版需手动核准，继续运行当前版本")
                continue
            if self.updatable(name):
                await h.change(dict(action="install",zip=base64.b64encode(raw).decode(),confirm=m["sha256"],
                                    automatic=True,previous=current["sha256"]))
                h.note(name,"已自动更新到 "+m["version"])
                return

    def domain(self,uid):
        return self.doc["groups"].get(uid) or "bot."+str(self.h.p._acc_get_for(uid,"game_bot_qq",""))

    def authorized(self,n,u,g,gen=None):
        h=self.h
        return (bool(g) and n in self.v5 and h.live(n,h.generation if gen is None else gen)
                and h.active(n,u) and h.permitted(n,u,g) and h.config[n]["mode"]!="observe"
                and h.action_enabled(u) and not self.broken)

    def report(self):
        current=time.time()
        rows=list(self.doc["transactions"].items())
        hidden={k for k,r in rows[:-100] if r["stage"] in ("complete","resolved","rejected")}
        amounts={}
        for u in self.h.p._all_uins():
            mark=self.h.p._UIN.set(u)
            try:
                amounts[u]=dict(reserve=self.h.p.pond_upgrade_amount(),outgoing=0,incoming=0)
            finally:
                self.h.p._UIN.reset(mark)
        for _,r in rows:
            if r["stage"]=="complete" and day(r["time"])==day(current):
                for key,who in (("outgoing","payer"),("incoming","recipient")):
                    if r[who] in amounts:
                        amounts[r[who]][key]+=r["amount"]
        return dict(version=5,amounts=amounts,updates=self.doc.get("updates",{}),targets={u:self.target(u) for u in self.h.p._all_uins()},trace=list(self.trace),groups=self.doc["groups"],limits=self.doc["limits"],
                    routes=self.doc["routes"],broken=self.broken,
                    jobs=[dict(id=k,**{a:x.get(a) for a in ("plugin","uid","due","state")})
                          for k,x in self.doc["jobs"].items()],
                    pending=[dict(id=k,**{a:x.get(a) for a in ("stage","plugin","uid","token")})
                             for k,x in self.doc["pending"].items()],
                    transactions=[dict(id=k,**{f:r.get(f) for f in ("payer","recipient","amount","stage","reason","time","round_id")})
                                  for k,r in rows if k not in hidden],
                    dependencies={n:{key:bool(ref["plugin"] in self.v5 and
                        self.h.entries[ref["plugin"]]["services"].get(ref["service"],{}).get("version",0)>=ref["version"])
                        for key,ref in self.h.entries[n]["calls"].items()} for n in self.v5},
                    services={n:self.h.entries[n]["services"] for n in self.v5})

    def configure(self,b):
        h=self.h
        uid=b["uid"]
        need(uid in h.p._all_uins() and b.get("confirmed") is True)
        kind=b["kind"]
        if kind=="updates":
            n=b["plugin"]
            need(type(b["value"]) is bool and h.entries[n]["signed"] and h.entries[n]["trusted"])
            updates=self.doc.setdefault("updates",{})
            if b["value"]:
                updates[n]=True
                self.next_update=time.monotonic()+5
                if h.started and h.subs and (not h.timer or h.timer.done()):
                    h.timer=asyncio.create_task(h.periodic())
            else:
                updates.pop(n,None)
        elif kind=="domain":
            value=b["value"]
            need(isinstance(value,str) and re.fullmatch(r"[\w-]{0,30}",value))
            if value:
                self.doc["groups"][uid]="custom."+value
            else:
                self.doc["groups"].pop(uid,None)
        elif kind=="limit":
            value=b["value"]
            need(set(value)<= {"once","daily","count"})
            self.doc["limits"][uid]={k:integer(v) for k,v in value.items()}
        elif kind=="route":
            point,key=b["point"],b["key"]
            rows=self.doc["routes"].setdefault(uid,{})
            if key:
                need(any(s["stage"]=="replace" and key==n+":"+k+":"+h.entries[n]["sha256"]
                         and h.active(n,uid) and h.config[n]["mode"]=="takeover" for n,k,s in self.hooks.get(point,())))
                rows[point]=key
            else:
                rows.pop(point,None)
        elif kind=="resolve":
            ident=b["id"]
            if ident in self.doc["transactions"]:
                t=self.doc["transactions"][ident]
                need(uid==t["payer"] and t["stage"]=="review")
                t.update(stage="resolved",reason="手动核对")
            else:
                t=self.doc["pending"][uid]
                need(ident==t["token"] and t["stage"]=="review")
                del self.doc["pending"][uid]
                self.doc["jobs"].pop(ident,None)
        elif kind in ("pause","resume","cancel"):
            row=self.doc["jobs"][b["id"]]
            need(row["uid"]==uid)
            pending=self.doc["pending"].get(uid)
            if pending and pending["token"]==b["id"]:
                need(kind!="resume")
                pending["stage"]="review"
            if kind=="resume":
                need(row["state"]=="paused" and row["steps"])
            if kind=="cancel":
                del self.doc["jobs"][b["id"]]
            else:
                row["state"]="paused" if kind=="pause" else "ready"
        else:
            raise ValueError("未知操作")
        self.save()

    def locked(self,uid):
        return (uid in self.doc["pending"] or any(uid in (t["payer"],t["recipient"])
                and t["stage"] not in ("complete","rejected","resolved") for t in self.doc["transactions"].values()))

    def supervise(self,job,key,coro):
        if len(self.tasks)>=64 or key in self.tasks:
            coro.close()
            return
        async def run():
            try:
                await coro
            except Exception as exc:
                self.h.note(job,"任务中止 "+type(exc).__name__)
            finally:
                self.tasks.pop(key,None)
        t=self.tasks[key]=asyncio.create_task(run())
        t.add_done_callback(lambda f:coro.close() if f.cancelled() else None)

    async def stop(self):
        jobs=list(self.tasks.values())
        for task in jobs:
            task.cancel()
        await asyncio.gather(*jobs,return_exceptions=True)
        self.tasks.clear()

    def snapshot(self,n,u):
        state=self.h.p._accounts.get(u,{})
        keys=("phase","cycle","stamina","stamina_max","karma","last_bag_ts","last_cast_ts","last_reel_ts",
              "rare_effect_layers","last_record_ts","refresh_stage","casts_since_refresh",
              "rotate_harvests_since_record","expect","values_ts")
        if "read_bag" in self.h.entries[n]["permissions"]:
            keys+=("items",)
        extra = {}
        from .flow8.diagnostics import extend
        extend(extra, self.h.p, u, self.h.entries[n])
        if "items" in keys and self.h.entries[n].get("requires_capabilities",{}).get("item_inventory"):
            from .managed_items import inventory
            extra["inventory"] = inventory(state)
        return dict(**{k:state.get(k) for k in keys}, **extra, domain=self.domain(u),
                    custom=self.doc["resources"].get(n,{}).get(u,{}),locked=self.locked(u))

    async def ask(self,n,u,event,data,timeout=.6,debug=False):
        h=self.h
        gen=h.generation
        if not h.live(n,gen) or not h.active(n,u):
            return {}
        try:
            async with asyncio.timeout(timeout):
                async with h.lock:
                    if not h.live(n,gen):
                        return {}
                    m=h.entries[n]
                    ctx=dict(event=event,uid=u,settings=h.options(n,u),data=data,state={},shared={},
                             debug=debug,mode=h.config[n]["mode"],time=time.time(),account={})
                    h.context_v3(n,ctx)
                    if "read_resources" in m["permissions"]:
                        ctx["resources"]=self.snapshot(n,u)
                    try:
                        result=await h.rpc(dict(instance=[n,u],path=str(h.path(h.config[n])),
                                                sha256=m["sha256"],context=ctx))
                    except asyncio.CancelledError:
                        await h.drop_worker(n)
                        raise
                    need("error" not in result and isinstance(result.get("result"),dict))
                    self.strikes[n]=0
                    return result["result"]
        except Exception as exc:
            h.note(n,event+" 回退 "+type(exc).__name__)
            self.strikes[n]=self.strikes.get(n,0)+1
            if self.strikes[n]>=5 and h.live(n,gen):
                self.supervise(n,("disable",n),h.change(dict(action="save",id=n,config={"enabled":False})))
            return {}

    async def service(self,n,u,g,alias,args):
        h=self.h
        spec=h.entries[n]["calls"][alias]
        target=spec["plugin"]
        need(self.authorized(n,u,g) and target in self.v5 and h.active(target,u)
             and h.permitted(target,u,g) and h.live(target,h.generation))
        api=h.entries[target]["services"][spec["service"]]
        need(api["version"]>=spec["version"])
        result=await self.ask(target,u,"on_service",dict(service=spec["service"],caller=n,
                              args=schema(api.get("inputs"),args),group=g))
        need(set(result)=={"value"})
        return schema(api.get("outputs"),result["value"])

    async def flow(self,point,u,g,data,phase="before",debug=False):
        h=self.h
        outcome={}
        gen=h.generation
        deadline=time.monotonic()+(.16 if point.startswith("send.reel") else .6)
        prior={}
        for n,k,s in sorted(self.hooks.get(point,()),key=lambda row:row[2]["stage"]=="replace"):
            remaining=deadline-time.monotonic()
            if remaining<.005:
                break
            stage=s["stage"]
            if (stage=="after")!=(phase=="after") or not self.authorized(n,u,g,gen):
                continue
            if stage=="replace" and (h.config[n]["mode"]!="takeover" or
                    self.doc["routes"].get(u,{}).get(point)!=n+":"+k+":"+h.entries[n]["sha256"]):
                continue
            start=time.monotonic()
            ans=await self.ask(n,u,"on_flow",dict(point=point,stage=stage,key=k,group=g,
                               input=data,previous=prior),min(remaining,s.get("timeout_ms",150)/1000),debug)
            if "output" in ans:
                prior=schema(None,ans["output"])
            if not self.authorized(n,u,g,gen):
                return {}
            if stage=="replace" and self.doc["routes"].get(u,{}).get(point)!=n+":"+k+":"+h.entries[n]["sha256"]:
                return {}
            action=ans.get("flow","pass" if ans else s.get("fallback","builtin"))
            self.trace.append(dict(time=int(time.time()),plugin=n,point=point,uid=u,action=str(action)[:20],
                                   ms=round((time.monotonic()-start)*1000,2)))
            if debug:
                continue
            if stage!="replace":
                if "steps" in ans:
                    self.schedule(n,u,g,ans["steps"],gen)
                continue
            if action in ("skip","cancel","pause","replace","redirect"):
                outcome={"flow":action}
                if action=="pause":
                    outcome["seconds"]=integer(ans.get("seconds",5),1,3600)
                if action=="replace":
                    if "text" in ans:
                        text=ans["text"]
                        need(isinstance(text,str) and 0<len(text)<=200 and not forbidden(text) and "\n" not in text)
                        if text!=data.get("text"):
                            need("send_group" in h.entries[n]["permissions"])
                            need(not re.search(r"[\r\n\x00]",text))
                            if re.match(r"^(?:使用|丢弃|购买|商店\s*\d|升级|献祭)",text.strip()):
                                need("consume_resources" in h.entries[n]["permissions"])
                        outcome["text"]=text
                    if "priority" in ans:
                        outcome["priority"]=integer(ans["priority"],0,9)
                if action=="redirect":
                    self.schedule(n,u,g,ans["steps"],gen)
        return outcome

    def schedule(self,n,u,g,steps,gen,delay=0,depth=0):
        need(self.authorized(n,u,g,gen) and depth<=6 and len(self.doc["jobs"])<96)
        need("workflow" in self.h.entries[n]["permissions"] and isinstance(steps,list)
             and 1<=len(steps)<=48 and len(compact(steps))<=16384)
        key=uuid.uuid4().hex
        self.doc["jobs"][key]=dict(plugin=n,uid=u,group=g,sha=self.h.entries[n]["sha256"],
            steps=deepcopy(steps),due=time.time()+delay,depth=depth,state="ready",expires=time.time()+86400)
        self.save()
        return key

    async def dispatch_snapshot(self,u):
        p=self.h.p
        state=p._accounts[u]
        now=time.time()
        q=self.__dict__.get("snapshots",{})
        for key,(group,gen,expiry) in list(q.items()):
            uid,kind,name=key
            if uid!=u:
                continue
            if (expiry<now or not self.authorized(name,u,group,gen)
                    or group!=str(p.group_a) or now-float(state.get("last_"+kind+"_ts") or 0)<60):
                q.pop(key,None)
                continue
            if state.get("refresh_stage") or state.get("expect") or p._pause_reason() or p.dry_run:
                continue
            field="bag_asked_ts" if kind=="bag" else "record_ask_ts"
            if now-float(state.get(field) or 0)<60:
                continue
            q.pop(key,None)
            return await getattr(p,"cmd_"+kind)(reason="plugin.snapshot."+kind)
        return False

    def submit(self,n,u,payload,result):
        g=payload.get("group") or str(self.h.p._acc_get_for(u,"group_a",""))
        if "request_snapshot" in result:
            kind=result["request_snapshot"]
            need(kind in ("record","bag") and "query_"+kind in self.h.entries[n]["permissions"])
            g1=str(self.h.p._acc_get_for(u,"group_a",""))
            need(self.authorized(n,u,g1))
            q=self.__dict__.setdefault("snapshots",{})
            q.setdefault((u,kind,n),(g1,self.h.generation,time.time()+120))
        if "steps" in result:
            self.schedule(n,u,g,result["steps"],self.h.generation)
        if "resources" in result:
            m=self.h.entries[n]
            values=result["resources"]
            need(self.authorized(n,u,g) and isinstance(values,dict) and values.keys()<=m["resources"].keys())
            self.doc["resources"].setdefault(n,{}).setdefault(u,{}).update({k:integer(v) for k,v in values.items()})
            self.save()

    def result(self,n,u,g,token,status,**data):
        if self.authorized(n,u,g):
            self.h.emit("on_result",u,n,group=g,token=token,status=status,**data)

    async def run(self,key,row):
        h=self.h
        u,n,g=row["uid"],row["plugin"],row["group"]
        p=h.p
        gen=h.generation
        token=p._UIN.set(u)
        changed=False
        try:
            if not self.authorized(n,u,g,gen) or h.entries[n]["sha256"]!=row["sha"]:
                changed=True
                row["state"]="paused"
                return
            if not row["steps"] or row["state"]!="ready":
                return
            if self.locked(u) or u in self.busy or p._state.get("phase")=="wait_bite":
                return
            op=row["steps"][0]
            changed=True
            if not isinstance(op,dict) or not isinstance(op.get("op"),str):
                row["state"]="failed"
                return
            kind=op["op"]
            if kind=="command" and not self.ready(u,g):
                changed=False
                return
            row["steps"].pop(0)
            row["state"]="executing"
            row["executed"]=row.get("executed",0)+1
            need(row["executed"]<=256)
            row["due"]=time.time()
            self.save()
            try:
                if kind=="wait":
                    row["due"]+=integer(op["seconds"],1,86400)
                elif kind=="pause":
                    row["state"]="paused"
                elif kind=="cancel":
                    row["steps"].clear()
                elif kind=="await_signal":
                    source=op["plugin"]
                    need("bus" in h.entries[n]["permissions"] and source in h.entries[n]["requires"]
                         and KEY.fullmatch(op["key"]))
                    row.update(state="waiting",source=source,signal=op["key"],due=time.time()+integer(op["timeout"],1,86400))
                elif kind=="branch":
                    snap=self.snapshot(n,u)
                    need("read_resources" in h.entries[n]["permissions"] and op["key"] in snap)
                    row["steps"][0:0]=op["then"] if snap[op["key"]]==op["equals"] else op.get("else",[])
                elif kind=="parallel":
                    need(1<=len(op["tasks"])<=8)
                    for task in op["tasks"]:
                        self.schedule(n,u,g,task,gen,depth=row["depth"]+1)
                elif kind=="point":
                    point=n+"."+op["name"]
                    need(POINT.fullmatch(point))
                    out=await self.flow(point,u,g,op.get("input",{}))
                    self.result(n,u,g,key,"point",value=out)
                    await self.flow(point,u,g,out,"after")
                elif kind in ("call","request"):
                    if kind=="call":
                        value=await self.service(n,u,g,op["key"],op.get("args",{}))
                    else:
                        url=h.entries[n]["endpoints"][op["key"]]
                        value=await request(url,op)
                    if self.authorized(n,u,g,gen):
                        self.result(n,u,g,key,kind,value=value,key=op["key"])
                elif kind=="signal":
                    need("bus" in h.entries[n]["permissions"] and KEY.fullmatch(op["key"]))
                    for other in list(self.doc["jobs"].values()):
                        if (other["state"]=="waiting" and other.get("signal")==op["key"] and other.get("source")==n
                            and other["uid"]==u and other["group"]==g and time.time()<other["due"]
                            and self.authorized(other["plugin"],u,g)):
                            other.update(state="ready",due=time.time())
                    for dst in h.subs.get("on_signal",()):
                        if n in h.entries[dst]["requires"] and h.active(dst,u) and h.permitted(dst,u,g):
                            h.emit("on_signal",u,dst,sender=n,key=op["key"],group=g,value=op.get("value"))
                elif kind=="command":
                    await self.send(n,u,g,op["key"],op.get("args",{}),key,gen,op.get("retry",0))
                elif kind!="checkpoint":
                    raise ValueError("任务步骤不支持")
            except Exception:
                row["state"]="failed"
                raise
            if row["state"]=="executing":
                row["state"]="ready"
            if not row["steps"] and row["state"]=="ready" and self.doc["pending"].get(u,{}).get("token")!=key:
                self.doc["jobs"].pop(key,None)
        finally:
            p._UIN.reset(token)
            if changed and not self.broken:
                self.save()

    def ready(self,u,g):
        p=self.h.p
        hub=p.hubs.get(u)
        shop=getattr(p,"_shop",None)
        if shop and (shop.owner==u or shop.wait and shop.wait["uid"]==u):
            return False
        return (u==p._current_uin() and p.enabled and not p.dry_run and hub and
                (not hasattr(hub,"_connections") or u in hub._connections)
                and not getattr(p.cloud_updater,"draining",False) and not getattr(p,"_restart_requested",False)
                and not p._state.get("pond_upgrade_pending") and p._state.get("phase") in ("idle","cooldown")
                and not p._pause_reason() and not p._offering_hold_active(g)
                and self.h.query_ready(u,g))

    async def send(self,n,u,g,k,values,key,gen,retry=0):
        h=self.h
        p=h.p
        spec=h.entries[n]["templates"][k]
        bot=p.game_bot
        need(g==(p.group_a if spec.get("group","a")=="a" else p.group_b))
        need(not self.locked(u) and self.ready(u,g))
        text=render(spec["text"],values)
        need(not forbidden(text))
        need(not re.match(r"^(?:商店\s*\d|升级鱼塘|赠送)",text.strip()))
        now=time.time()
        rec=dict(uid=u,group=g,bot=bot,token=key,plugin=n,stage="sent",sent=now,
                 key=k,retry=integer(retry,0,3),sha=h.entries[n]["sha256"],args=values,deadline=now+spec.get("timeout",15))
        for label in ("confirm","success","reject"):
            if label in spec:
                rec[label]=render(spec[label],values)
        def valid():
            return (self.authorized(n,u,g,gen) and p.game_bot==bot and self.ready(u,g)
                    and time.time()<rec["deadline"]
                    and self.doc["pending"].get(u) is rec and rec["stage"]=="sent")
        self.doc["pending"][u]=rec
        self.save()
        marker=PRIORITY.set(spec.get("priority",5))
        try:
            ok=await p._plugin_send_group(u,g,chain(bot,text),valid)
        finally:
            PRIORITY.reset(marker)
        if self.doc["pending"].get(u) is rec and rec["stage"]=="sent":
            if not ok and spec["effect"]!="query":
                rec["stage"]="review"
            elif "success" not in spec:
                self.finish(rec,"sent" if ok else "failed")
            self.save()

    def finish(self,r,status):
        self.doc["pending"].pop(r["uid"],None)
        job=self.doc["jobs"].get(r["token"])
        if job and status not in ("success","sent"):
            job["state"]="failed"
        elif job and not job["steps"]:
            self.doc["jobs"].pop(r["token"],None)
        self.save()
        self.result(r["plugin"],r["uid"],r["group"],r["token"],status,key=r["key"])

    def receive(self,event):
        u=str(event.get_self_id())
        r=self.doc["pending"].get(u)
        if not r or r["stage"] not in ("sent","confirmed") or time.time()>r["deadline"]:
            return False
        h=self.h
        n,g,bot=r["plugin"],r["group"],r["bot"]
        if (not self.authorized(n,u,g) or h.p._acc_get_for(u,"game_bot_qq","")!=bot or r["sha"]!=h.entries[n]["sha256"] or
                not receipt(event,u,g,bot,r["sent"])):
            return False
        text=event.message_str.strip()
        if text==r.get("reject"):
            self.finish(r,"rejected")
        elif text==r.get("success") and ("confirm" not in r or r["stage"]=="confirmed"):
            self.finish(r,"success")
        elif text==r.get("confirm") and r["stage"]=="sent":
            r["stage"]="confirming"
            self.save()
            self.supervise(n,("confirm",u),self.confirm(r,h.generation))
        else:
            return False
        return True

    async def confirm(self,r,gen):
        p=self.h.p
        u,g,n=r["uid"],r["group"],r["plugin"]
        token=p._UIN.set(u)
        try:
            def valid():
                return (self.doc["pending"].get(u) is r and self.authorized(n,u,g,gen)
                        and time.time()<r["deadline"] and p.game_bot==r["bot"]
                        and r["stage"]=="confirmed" and self.ready(u,g))
            while time.time()<r["deadline"] and not self.ready(u,g):
                await asyncio.sleep(.2)
            if r["stage"]!="confirming":
                return
            r.update(stage="confirmed",sent=time.time())
            self.save()
            if not valid() or not await p._plugin_send_group(u,g,chain(p.game_bot,"是"),valid):
                r["stage"]="review"
                self.save()
        finally:
            p._UIN.reset(token)

    def pump(self):
        if not self.h.started or self.broken:
            return
        now=time.time()
        h=self.h
        for t in self.doc["transactions"].values():
            if t["stage"] in ("complete","resolved","review","rejected"):
                continue
            if now-t["time"]>180 or day(t["time"])!=day(now) or t["gen"]!=h.generation:
                t.update(stage="review",reason="等待超时、跨日或授权变更")
                self.save()
        if self.doc.get("updates") and time.monotonic()>=self.next_update:
            self.next_update=time.monotonic()+3600
            self.supervise("core",("updates",),self.update_plugins())
        for n,k,expr in self.clock:
            for u in h.config[n]["accounts"]:
                g=str(h.p._acc_get_for(u,"group_a",""))
                if not self.authorized(n,u,g):
                    continue
                slot=":".join([n,k,u])
                minute=int(now//60)
                ticks=self.doc.setdefault("ticks",{})
                if self.last.get(slot)==minute or ticks.get(slot)==minute:
                    continue
                window=expr.get("catch_up",0) if isinstance(expr,dict) else 0
                expression=expr["expr"] if isinstance(expr,dict) else expr
                seen=self.doc.setdefault("clock_seen",{})
                earliest=max(seen.get(slot,minute-1)+1,minute-window)
                self.last[slot]=seen[slot]=minute
                for at in range(minute,earliest-1,-1):
                    if at>ticks.get(slot,-1) and cron(expression,at*60):
                        ticks[slot]=at
                        h.emit("on_clock",u,n,group=g,key=k,minute=at,missed=minute-at)
                        break
                self.save()
        for u,r in list(self.doc["pending"].items()):
            if now<=r["deadline"] or r["stage"]=="review":
                continue
            n=r["plugin"]
            spec=h.entries.get(n,{}).get("templates",{}).get(r["key"],{})
            if spec.get("effect")=="query" and r["sha"]==h.entries[n]["sha256"]:
                job=self.doc["jobs"].get(r["token"])
                if job and r.get("retry",0)<spec.get("retries",0):
                    job["steps"].insert(0,dict(op="command",key=r["key"],args=r["args"],retry=r.get("retry",0)+1))
                    del self.doc["pending"][u]
                    self.save()
                else:
                    self.finish(r,"timeout")
            else:
                r["stage"]="review"
                self.save()
        for key,row in list(self.doc["jobs"].items()):
            if row["state"]=="waiting" and row["due"]<=now:
                row["state"]="failed"
                self.save()
                self.result(row["plugin"],row["uid"],row["group"],key,"timeout")
            if row["expires"]<now or (not row["steps"] and row["state"]=="ready"
                    and self.doc["pending"].get(row["uid"],{}).get("token")!=key):
                self.doc["jobs"].pop(key,None)
                self.save()
            elif (row["state"]=="ready" and row["due"]<=now and row["steps"] and not self.locked(row["uid"])
                  and row["uid"] not in self.busy):
                self.supervise(row["plugin"],("job",row["uid"]),self.run(key,row))


async def request(spec,op):
    import aiohttp, ipaddress
    from urllib.parse import urlsplit
    class PublicOnly(aiohttp.resolver.ThreadedResolver):
        async def resolve(self,host,port=0,family=0):
            rows=await super().resolve(host,port,family)
            need(rows and all(ipaddress.ip_address(a["host"]).is_global for a in rows))
            return rows
    url=spec if isinstance(spec,str) else spec["url"]
    method="GET" if isinstance(spec,str) else spec["method"]
    host=urlsplit(url).hostname
    need(host and "." in host and not re.fullmatch(r"[0-9.]+",host))
    data=schema(None,op.get("args",{}))
    # Resolve each socket through a checked resolver and do not forward redirects or cookies.
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8),
            connector=aiohttp.TCPConnector(resolver=PublicOnly()),cookie_jar=aiohttp.DummyCookieJar()) as session:
        async with asyncio.timeout(9):
            if method=="WS":
                # Abort redirects during handshake.
                trace=aiohttp.TraceConfig()
                async def reject(*args):
                    raise ValueError("禁止跳转")
                trace.on_request_redirect.append(reject)
                trace.freeze()
                session.trace_configs.append(trace)
                async with session.ws_connect(url,max_msg_size=16384) as ws:
                    await ws.send_json(data)
                    return json.loads(await ws.receive_str())
            async with session.request(method,url,allow_redirects=False,json=data if method=="POST" else None) as response:
                need(200<=response.status<300)
                raw=bytearray()
                async for chunk in response.content.iter_chunked(4096):
                    raw.extend(chunk)
                    need(len(raw)<=16384)
                return json.loads(raw)


def chain(bot,text):
    return [{"type":"at","data":{"qq":bot}},{"type":"text","data":{"text":" "+text}}]


class Pipeline:
    async def _maybe_upgrade_pond(self):
        e=getattr(self.plugins,"engine",None)
        if e and (e.broken or e.locked(self._current_uin())):
            return False
        return await super()._maybe_upgrade_pond()

    async def _tick_one(self):
        h=self.plugins
        engine=getattr(h,"engine",None)
        uid=self._current_uin()
        if not engine or "tick" not in engine.hooks:
            return await super()._tick_one()
        state=self._state
        cycle=state.get("cycle")
        args=dict(phase=state.get("phase"),cycle=cycle)
        try:
            out=await engine.flow("tick",uid,self.group_b,args)
        except Exception:
            out={}
        if cycle!=state.get("cycle") or state.get("phase")!=args["phase"]:
            return
        if out.get("flow")=="pause":
            engine.last[("pause",uid)]=time.time()+out["seconds"]
        if (not out or out.get("flow")=="replace") and engine.last.get(("pause",uid),0)<time.time():
            await super()._tick_one()
        if "tick" in engine.hooks:
            engine.supervise("core",("after",uid),engine.flow("tick",uid,self.group_b,args,"after"))

    async def _send(self,group_id,text,with_at,label=None,reason=""):
        h=self.plugins
        uid=self._current_uin()
        engine=getattr(h,"engine",None)
        point="send."+str(reason or "other")
        if engine and not point.startswith("send.reel") and engine.locked(uid):
            if forbidden(text) or re.match(r"^(升级鱼塘|商店\s*\d)",text):
                return False
        if not engine or point not in engine.hooks:
            return await super()._send(group_id,text,with_at,label,reason)
        cycle=self._state.get("cycle")
        args=dict(text=text,reason=reason,cycle=cycle)
        try:
            out=await engine.flow(point,uid,str(group_id),args)
        except Exception:
            out={}
        if out.get("flow") in ("skip","pause","cancel","redirect") or self._state.get("cycle")!=cycle:
            return False
        token=PRIORITY.set(out.get("priority"))
        try:
            replacement=out.get("text",text)
            if engine.locked(uid) and replacement!=text:
                replacement=text
            ok=await super()._send(group_id,replacement,with_at,label,reason)
        finally:
            PRIORITY.reset(token)
        engine.supervise("core",("after",uid,point),engine.flow(point,uid,str(group_id),dict(args,ok=ok),"after"))
        return ok

    def _flow_priority(self,default):
        return default if PRIORITY.get() is None else PRIORITY.get()

    async def _dispatch_received(self,event):
        engine=getattr(self.plugins,"engine",None)
        if engine and engine.doc["pending"] and engine.receive(event):
            return
        return await super()._dispatch_received(event)


def available_services(host,name,uid):
    result={}
    for alias,spec in host.entries[name].get("calls",{}).items():
        target=spec["plugin"]
        api=host.entries.get(target,{}).get("services",{}).get(spec["service"])
        if api and uid and host.live(target,host.generation) and host.active(target,uid):
            result[alias]=dict(version=api["version"],compatible=api["version"]>=spec["version"])
    return result
