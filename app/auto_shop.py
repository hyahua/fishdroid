"""A 群商店。主程序负责请求归属、发消息与恢复；插件只编排购买顺序。"""
from __future__ import annotations

import asyncio
import json
import os
import re
import tempfile
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import item_catalog, ocr, parser
from .components import Image
from .plugin_api5 import chain, receipt as exact_reply, integer, need
import uuid

NAME = "auto_shop"
CST = timezone(timedelta(hours=8))
NUM = r"(?:[1-9]\d{0,2}(?:,\d{3})+|0|[1-9]\d*)"
RECEIPT = re.compile(
    rf"购买了[「『“](.+?)[」』”][×xX*]({NUM})[,，]?花费({NUM})金币[。.]?"
    rf"当前持有[:]?({NUM})个剩余金币[:]?({NUM})今日剩余[:]?({NUM})(?:个)?[。.]?$"
)


def day(ts):
    return datetime.fromtimestamp(ts, CST).date().isoformat()


def clean(s):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(s)))


def number(s):
    return int(s.replace(",", ""))


def receipt(text):
    m = RECEIPT.search(clean(text))
    if m:
        return dict(zip(("name", "count", "cost", "held", "coins", "left"),
                        [m[1], *map(number, m.groups()[1:])]))


def shelf(boxes):
    """按列对齐四行。只接受完整的货架，各卡片 ID 和图鉴名称必须相符。"""
    cells = [(float(b["x0"]), float(b["y0"]), clean(b["text"])) for b in boxes]
    header = re.search(r"今日货架(?:共)?(\d+)件", "".join(t for _, _, t in cells))
    if not header:
        return []
    ids = sorted((x, y, int(t[2:])) for x, y, t in cells if re.fullmatch(r"ID\d+", t, re.I))
    prices = sorted((x, y, number(t[:-2])) for x, y, t in cells if re.fullmatch(NUM + "金币", t))
    def pairs(label):
        return sorted((x, y, int(m[1]), int(m[2])) for x, y, t in cells
                      if (m := re.fullmatch(label + r"(\d+)/(\d+)", t)))
    stocks, holds = pairs("存货"), pairs("持有")
    n = int(header[1])
    if not 1 <= n <= 12 or not all(len(v) == n for v in (ids, prices, stocks, holds)):
        return []
    if len({i for _, _, i in ids}) != n:
        return []
    result = []
    for k, ((ix, iy, iid), (px, py, price), (sx, sy, left, limit), (hx, hy, held, cap)) in enumerate(
            zip(ids, prices, stocks, holds)):
        name = item_catalog.CATALOG.get(iid, ("",))[0]
        width = ix - px
        if (not name or not price or width <= 0 or not iy < py < sy
                or abs(px-sx) > width*.3 or abs(hy-sy) > width*.25
                or not px < hx < ix + width*.3 or k+1 < n and ix >= prices[k+1][0]
                or not 0 <= left <= limit <= 9999 or not 0 <= held <= cap <= 99999
                or not limit or not cap):
            return []
        labels = [t for x, y, t in cells if abs(x-px) < width*.25 and iy < y < py
                  and re.fullmatch(re.escape(name) + r"(?:售.)?", t)]
        if len(labels) != 1 or (labels[0] != name and left):
            return []
        result.append(dict(id=iid, name=name, price=price, limit=limit, cap=cap,
                           left=left, held=held))
    return result


def bag_counts(boxes, rows):
    """缺行只有在分栏标注件数与实际解析数量一致时才能视为未持有。"""
    items = parser.parse_bag(boxes)
    result = {}
    for row in rows:
        hits = [i for i in items if i["id"] == row["id"]]
        if len(hits) == 1:
            item = hits[0]
            if item.get("total") == row["cap"] and type(item.get("held")) is int and 0 <= item["held"] <= row["cap"]:
                result[row["id"]] = item["held"]
        elif not hits:
            section = {"bait":"鱼饵", "consumable":"消耗品", "charm":"护符"}.get(
                item_catalog.CATALOG[row["id"]][1])
            if not section:
                continue
            sizes = [int(m[1]) for b in boxes if (m := re.fullmatch(
                section + r"(\d+)[件项个]", clean(b["text"])))]
            entries = [i for i in items if i.get("section") == section]
            if sizes == [len(entries)] and len({i["id"] for i in entries}) == len(entries):
                result[row["id"]] = 0
    return result


def whitelist(value):
    parts = re.split(r"[,，、;\s；]+", value.strip())
    if not all(re.fullmatch(r"[1-9]\d{0,5}", s) for s in parts):
        return set()
    return set(map(int, parts))


def shared(rows):
    return [{k:v for k,v in r.items() if k not in ("held", "left")} for r in rows]


def store(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        f.write(json.dumps(data, ensure_ascii=False).encode())
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)



class Funding:
    """Single writer for the shared game scope. Only the plugin chooses allocations."""
    def __init__(self,shop):
        self.s=shop
        self.h=shop.p.plugins
        self.e=self.h.engine
        self.name=shop.name
        self.waiting={}
        self.scans={}
        self.planning=set()
        self.blocked={}
        self.offline=set()

    def policy(self,u):
        h,p,n=self.h,self.s.p,self.name
        if not h.entries.get(n,{}).get("requires_capabilities",{}).get("shop_funding"):
            return None
        tok=p._UIN.set(u)
        try:
            if (not self.s.enabled(u) or not self.e.authorized(n,u,p.group_a) or
                    h.config[n].get("targets",{}).get(u)!=self.e.target(u)):
                return None
            opts=h.options(n,u)
            if not opts.get("funding_member") or not opts.get("funding_enabled"):
                return None
            return (self.e.domain(u),p.group_a,p.game_bot,p.pond_upgrade_amount(),opts.get("whitelist",""),
                    opts.get("funding_mode","topup"),h.config[n]["sha256"])
        finally:
            p._UIN.reset(tok)

    def budget(self,u,coins):
        setting=self.policy(u)
        return max(0,coins-setting[3]) if setting else coins

    def ready(self,u):
        p=self.s.p
        token=p._UIN.set(u)
        try:
            hub=p.hubs.get(u)
            return (hub and u in getattr(hub,"_connections",{}) and self.s.ready(u)
                    and not p._state.get("pond_upgrade_pending") and not p.plugins.scan_window
                    and p._state.get("phase") in ("idle","cooldown"))
        finally:
            p._UIN.reset(token)

    def members(self,scope):
        return {u:s for u in self.h.config[self.name]["accounts"]
                if (s:=self.policy(u)) and s[0]==scope}

    def limit(self,u,amount,now):
        bounds=self.e.doc["limits"].get(u,{})
        rows=[t for t in self.e.doc["transactions"].values()
              if t["payer"]==u and day(t["time"])==day(now) and t["stage"]!="rejected"]
        return (amount<=bounds.get("once",10**12) and len(rows)<bounds.get("count",10**9)
                and sum(t["amount"] for t in rows)+amount<=bounds.get("daily",10**12))

    def transaction(self,u):
        return next((t for t in self.e.doc["transactions"].values()
                     if u in (t["payer"],t["recipient"]) and t["stage"] not in ("complete","resolved","rejected")),None)

    def mark(self,t,stage,reason=""):
        t.update(stage=stage,reason=reason)
        self.e.save()
        if stage in ("complete","review","rejected"):
            self.h.note(self.name,"调配 "+t["id"][:8]+" · "+stage+" "+reason)
            self.h.emit("on_transaction",t["payer"],self.name,transfer_id=t["id"],round_id=t["round_id"],
                        status=stage,amount=t["amount"],reason=reason,payer=t["refs"][0],recipient=t["refs"][1],group=t["group"])

    def valid(self,t):
        u,v=t["payer"],t["recipient"]
        return (day(t["time"])==day(time.time()) and self.h.generation==t["gen"]
                and all(self.policy(w)==t["settings"][w] and self.scans.get(w)==t["snap"][w]
                        and time.time()-t["snap"][w]["time"]<240 for w in (u,v))
                and self.e.doc["limits"].get(u,{})==t["limits"]
                and self.budget(u,t["snap"][u]["balance"])>=t["amount"]
                and not self.e.broken)

    async def transmit(self,t,confirm=False):
        u=t["payer"]
        p=self.s.p
        token=p._UIN.set(u)
        try:
            if t["stage"] in ("complete","rejected","resolved","review"):
                return
            if not self.valid(t):
                self.mark(t,"review","授权、余额或设置变化")
                return
            if confirm:
                while t["stage"]=="confirm_ready" and time.time()-t["sent"]<32 and not self.ready(u):
                    await asyncio.sleep(.25)
                if t["stage"]!="confirm_ready":
                    return
                if time.time()-t["sent"]>=32:
                    self.mark(t,"review","确认窗口已关闭")
                    return
            elif t["stage"]!="planned":
                return
            if not self.valid(t):
                self.mark(t,"review","授权、余额或设置变化")
                return
            if any(snap.get("from_record") and self.s.record_balance(w,time.time()) != snap["balance"]
                   for w,snap in t["snap"].items()):
                self.mark(t,"review" if confirm else "rejected","余额记录已变化或过期")
                return
            if not self.ready(u) or not self.ready(t["recipient"]):
                return
            if self.s.wait or self.s.owner:
                return
            stage="confirm_sent" if confirm else "sent"
            command="是" if confirm else f'赠送金币 {t["snap"][t["recipient"]]["id"]} {t["amount"]}'
            t["sent"]=time.time()
            if confirm:
                for w in (t["payer"], t["recipient"]):
                    self.s.current(w, t["sent"])["transfer_ts"] = t["sent"]
                self.s.save()
            self.mark(t,stage)
            def valid():
                return (t["stage"]==stage and time.time()-t["sent"]<10 and self.valid(t) and self.ready(u)
                        and self.ready(t["recipient"]) and not self.s.wait)
            try:
                ok=await p._plugin_send_group(u,t["group"],chain(t["bot"],command),valid)
            except Exception:
                ok=False
            if not ok and t["stage"]==stage:
                self.mark(t,"review","发送结果不明")
        finally:
            p._UIN.reset(token)

    def receive(self,event):
        u=str(event.get_self_id())
        t=self.transaction(u)
        now=time.time()
        if t and t["payer"]==u and t["stage"] in ("sent","confirm_sent"):
            if not self.valid(t):
                self.mark(t,"review","授权或身份变化")
                return False
            if not exact_reply(event,u,t["group"],t["bot"],t["sent"]) or now-t["sent"]>35:
                return False
            text=event.message_str.strip()
            mid=str(event.message_obj.message_id)
            if not mid or mid in t["messages"]:
                return False
            if t["stage"]=="sent" and re.fullmatch(
                    r"将为"+re.escape(t["snap"][t["recipient"]]["nick"])+"赠送"+str(t["amount"])+r"金币哦，确定吗？",text):
                t["messages"].append(mid)
                self.mark(t,"confirm_ready")
                self.e.supervise(self.name,("confirm",u),self.transmit(t,True))
                return True
            if t["stage"]=="confirm_sent" and re.fullmatch(r"赠送了"+str(t["amount"])+r"金币喵[~～]?",text):
                t["messages"].append(mid)
                self.mark(t,"verify")
                for w in (u,t["recipient"]):
                    self.s.private.pop(w,None)
                return True
        request=self.s.wait
        if (request and request["kind"]=="identity" and request["uid"]==u
                and 0<request["time"]<=now<=request["time"]+40
                and exact_reply(event,u,request["group"],request["bot"],request["time"])):
            text=unicodedata.normalize("NFKC",event.message_str)
            pairs = {"「":"」", "『":"』", "【":"】", "“":"”"}
            matches = re.findall(r"昵称(?:是|为|[:：])\s*([「『【“])([^「」『』【】“”\r\n]{1,40})([」』】”])", text)
            if len(matches) != 1 or text.count("昵称") != 1 or pairs[matches[0][0]] != matches[0][2]:
                return False
            nick = matches[0][1].strip()
            ids=re.findall(r"(?i)ID(?:是|为|[:：])\s*(\d{1,24})(?!\d)",text)
            if len(ids)==1 and nick and self.policy(u):
                self.s.private.setdefault(u,{})["identity"]=(nick,ids[0])
                self.s.wait=None
                return True
        return False

    def verify(self,t,u,coins):
        if t["stage"]!="verify" or u not in t["snap"] or not self.valid(t):
            if t["stage"]=="verify":
                self.mark(t,"review","复核条件变化")
            return
        t.setdefault("verified",{})[u]=coins
        if len(t["verified"])<2:
            self.e.save()
            return
        a,b=t["payer"],t["recipient"]
        if (t["verified"][a]!=t["snap"][a]["balance"]-t["amount"]
                or t["verified"][b]!=t["snap"][b]["balance"]+t["amount"]):
            self.mark(t,"review","实际余额变化不符")
            return
        for w,value in t["verified"].items():
            self.scans[w].pop("from_record", None)
            self.scans[w]["balance"]=value
            self.scans[w]["time"]=time.time()
        # Bind each remaining recommendation to the new, verified balances.
        for later in self.e.doc["transactions"].values():
            if later["round_id"]==t["round_id"] and later["stage"]=="queued":
                for w in later["snap"].keys() & t["verified"].keys():
                    later["snap"][w]=dict(self.scans[w])
        self.mark(t,"complete")

    def plan(self,inputs,reply,late):
        need(set(reply)=={"revision","round_id","transfers"} and type(reply["revision"]) is int
             and reply["revision"]==inputs["revision"] and reply["round_id"]==inputs["round_id"])
        rows=reply["transfers"]
        need(isinstance(rows,list) and len(rows)<=128)
        known={x["ref"]:x for x in inputs["accounts"]}
        spent={}
        pairs=set()
        for row in rows:
            need(isinstance(row,dict) and set(row)=={"from","to","amount"})
            a,b=row["from"],row["to"]
            amount=integer(row["amount"],1)
            need(a!=b and a in known and b in known and (a,b) not in pairs and (not late or b==late))
            pairs.add((a,b))
            spent[a]=spent.get(a,0)+amount
            need(spent[a]<=known[a]["available"])
        need(not set(spent).intersection(b for _,b in pairs))
        if sum(x["available"] for x in known.values())<sum(x["reserve_gap"] for x in known.values()):
            need(not rows)
        return rows

    async def allocate(self,u,scope,members,round_,now):
        available={w:self.scans[w] for w in members if w in self.scans and self.scans[w]["settings"]==members[w]
                   and now-self.scans[w]["time"]<240 and not self.e.locked(w) and w not in self.offline
                   and (not self.scans[w].get("from_record") or
                        self.s.record_balance(w,now)==self.scans[w]["balance"])}
        if u not in available:
            return False
        if len(available)!=len(members) and now-self.waiting.setdefault(scope,now)<150:
            return False
        if any(self.transaction(w) for w in members) or self.s.wait or self.s.owner:
            return False
        if len(available)<2:
            round_["done"].append(u)
            self.e.save()
            return False
        if len({v["nick"] for v in available.values()})!=len(available) or len({v["id"] for v in available.values()})!=len(available):
            self.h.note(self.name,"身份冲突，跳过金币调配")
            round_["done"]=list(set(round_["done"])|set(available))
            self.e.save()
            return False
        if scope in self.planning:
            return False
        self.planning.add(scope)
        try:
            refs={uuid.uuid4().hex[:12]:w for w in available}
            late=next(k for k,w in refs.items() if w==u) if round_["done"] else None
            rr=round_["id"]
            round_["rev"]+=1
            data=dict(key="shop_funding_plan",round_id=rr,revision=round_["rev"],
                      reason="late" if late else "daily",mode=members[u][5],target_ref=late,accounts=[])
            for k,w in refs.items():
                info=available[w]
                reserve=members[w][3]
                balance=info["balance"]
                data["accounts"].append(dict(ref=k,available=max(0,balance-reserve),
                                      reserve_gap=max(0,reserve-balance),shop_need=info["need"]))
            gen=self.h.generation
            raw=await self.e.ask(self.name,u,"on_action",data,1)
            need(gen==self.h.generation and members==self.members(scope) and day(now)==day(time.time()))
            rows=self.plan(data,raw,late)
            if not rows:
                round_["done"]=sorted(set(round_["done"])|({u} if late else set(available)))
                self.e.save()
                return False
            need(round_["rev"]<=128 and not self.s.wait and self.s.owner is None)
            batch=uuid.uuid4().hex
            plan={}
            totals={}
            for idx,part in enumerate(rows):
                a,b=refs[part["from"]],refs[part["to"]]
                amount=part["amount"]
                count,total=totals.get(a,(0,0))
                totals[a]=count+1,total+amount
                prior=sum(1 for x in self.e.doc["transactions"].values() if x["payer"]==a
                          and day(x["time"])==day(now) and x["stage"]!="rejected")
                bounds=self.e.doc["limits"].get(a,{})
                need(self.limit(a,amount,now) and count+prior<bounds.get("count",10**9))
                need(not self.e.locked(a) and not self.e.locked(b))
                need(sum(x["amount"] for x in self.e.doc["transactions"].values() if x["payer"]==a
                        and day(x["time"])==day(now) and x["stage"]!="rejected")+total+amount<=bounds.get("daily",10**12))
                key=uuid.uuid4().hex
                plan[key]=dict(id=key,plugin=self.name,payer=a,recipient=b,amount=amount,group=members[a][1],
                       bot=members[a][2],round_id=rr,settings={w:members[w] for w in (a,b)},time=now,
                       messages=[],snap={w:dict(available[w]) for w in (a,b)},gen=gen,
                       limits=dict(bounds),refs=[part["from"],part["to"]],index=idx,batch=batch,
                       stage="queued" if idx else "planned")
            # One durable decision per daily group. Never recalculate after a partial payment.
            round_["done"]=sorted(set(round_["done"])|({u} if late else set(available)))
            self.e.doc["transactions"].update(plan)
            self.e.save()
            await self.transmit(next(iter(plan.values())))
        except Exception as exc:
            self.blocked[scope]=now+60
            self.h.note(self.name,"调配计划未通过，暂缓购物 "+type(exc).__name__)
        finally:
            self.planning.discard(scope)
        return True

    async def step(self,u,now,row):
        s=self.s
        t=self.transaction(u)
        if t:
            if t["stage"]=="review":
                return True
            if t["stage"]=="queued":
                earlier=[x for x in self.e.doc["transactions"].values() if x.get("batch")==t["batch"] and x["index"]<t["index"]]
                if any(x["stage"] in ("review","resolved","rejected") for x in earlier):
                    self.mark(t,"rejected","前序未完成，取消未发送计划")
                elif all(x["stage"]=="complete" for x in earlier):
                    self.mark(t,"planned")
                return True
            if (now-t["time"]>180 or t["gen"]!=self.h.generation or not self.policy(u)
                    or (t["stage"] in ("sent","confirm_sent") and now-t["sent"]>35)):
                self.mark(t,"review","超时、重启或授权变化")
            elif t["stage"]=="verify":
                if (not s.wait and not s.owner and self.ready(u) and u not in t.get("verified",{})):
                    s.owner=u
                    return await s.send(u,"coins","钓鱼记录",now)
            elif t["stage"] in ("planned","confirm_ready"):
                if t["stage"]=="confirm_ready" and now-t["sent"]>35:
                    self.mark(t,"review","确认超时")
                elif t["stage"]=="planned" or ("confirm",t["payer"]) not in self.e.tasks:
                    await self.transmit(t,t["stage"]=="confirm_ready")
            return True
        setting=self.policy(u)
        if not setting and "transfer_coins" in self.h.entries[self.name]["permissions"]:
            options=self.h.options(self.name,u)
            if options.get("funding_member") and options.get("funding_enabled"):
                return True
        if not setting or row.get("pending"):
            return False
        scope=setting[0]
        record=self.e.doc["rounds"].setdefault(self.name+"."+scope,{})
        if record.get("day")!=day(now):
            record.clear()
            record.update(day=day(now),id=uuid.uuid4().hex,done=[],rev=0)
            self.waiting.pop(scope,None)
        members=self.members(scope)
        if row.get("errors",0)>=3 or row.get("identity_failed"):
            return True
        if u in record["done"] and (not (set(members)-set(record["done"])) or
                not any(w in self.scans and now-self.scans[w]["time"]<240 for w in set(members)-set(record["done"]))):
            return False
        if now<self.blocked.get(scope,0):
            return True
        if s.delay.get(u,0)>now or s.wait or s.owner not in (None,u) or not self.ready(u):
            return True
        scan=self.scans.get(u)
        if scan and scan.get("from_record") and s.record_balance(u,now)!=scan["balance"]:
            self.scans.pop(u,None)
            s.private.pop(u,None)
            scan = None
        if (not scan or scan["settings"]!=setting or now-scan["time"]>=240 or day(scan["time"])!=day(now)):
            if now-s.last<max(2,s.p.min_interval):
                return True
            coins = s.record_balance(u, now)
            if coins is None:
                if s.owner == u:
                    s.release(u)
                return True  # No owner or wait: normal fishing may refresh the record.
            if s.owner!=u:
                s.private.pop(u,None)
            s.owner=u
            data=s.private.setdefault(u,{})
            if "rows" not in data:
                return await s.send(u,"shop","商店",now)
            data["coins"] = coins
            data["from_record"] = True
            if "identity" not in data:
                return await s.send(u,"identity","我是谁",now)
            ids=whitelist(setting[4])
            need_total=sum(r["price"]*max(0,min(r["left"],r["cap"]-r["held"]))
                           for r in data["rows"] if r["id"] in ids and not row.get("done"))
            nick,identity=data["identity"]
            self.scans[u]=dict(settings=setting,time=now,balance=data["coins"],nick=nick,id=identity,
                               need=need_total,from_record=True)
            s.owner=None
        if u in record["done"]:
            return False
        await self.allocate(u,scope,members,record,now)
        return True


class Shop:
    def __init__(self, host, name=NAME):
        self.p = host
        self.name = name
        self.funding = Funding(self)
        self.scope = None
        self.path = host.plugins.data / self.name / "orders.json"
        self.book = json.loads(self.path.read_bytes()) if self.path.exists() else {}
        self.wait = None
        self.owner = None
        self.observed = {}
        self.delay = {}
        self.last = 0
        self.private = {}
        self.recent = {}
        self.seen = set()

    def record_balance(self, uid, now):
        """A real post-reel record, never a midnight baseline or income delta."""
        p = self.p
        state = p._accounts.get(uid, {})
        source = state.get("shop_record_source") or {}
        if not isinstance(source, dict):
            return None
        sent = source.get("sent")
        coins = state.get("stats_last_coins")
        if (type(sent) not in (int, float) or not 0 <= now-sent < 900 or day(sent) != day(now)
                or type(coins) is not int or coins < 0 or coins != state.get("coins")
                or source.get("uid") != uid or source.get("group") != p.group_a or source.get("bot") != p.game_bot
                or type(source.get("ts")) not in (float, int)
                or source["ts"] != state.get("stats_last_ts") or source.get("ts") != state.get("last_record_ts")
                or any(sent <= self.book.get("accounts", {}).get(uid, {}).get(k, 0)
                       for k in ("transfer_ts", "purchase_ts"))
                or state.get("pond_upgrade_pending")
                or any(sent <= (state.get(k) or 0) for k in ("last_reel_ts", "pond_upgrade_sent_ts"))):
            return None
        return coins

    def log(self, uid, msg):
        text = f"尾号 {uid[-4:]} · {msg}"
        self.p.plugins.note(self.name, text)
        self.p.plugins.cards[self.name] = text

    def save(self):
        store(self.path, self.book)

    def current(self, uid, now):
        today = day(now)
        if self.book.get("day") != today:
            posts = self.book.get("posts", {})
            for who, old in self.book.get("accounts", {}).items():
                if old.get("bought") and not old.get("done"):
                    posts.setdefault(who, self.book["day"])
                if old.get("pending"):
                    self.log(who, "昨日订单未确认，不跨日重发，请核对群记录")
            self.book = dict(day=today, accounts={}, posts=posts)
            self.owner = self.wait = None
            self.delay.clear()
            self.private.clear()
            self.funding.scans.clear()
            self.seen.clear()
        return self.book["accounts"].setdefault(uid, {})

    def enabled(self, uid):
        p, h = self.p, self.p.plugins
        cfg = h.config.get(self.name, {})
        m = h.entries.get(self.name, {})
        return (cfg.get("mode") == "enhance" and h.live(self.name, h.generation)
                and m.get("trusted") and {"send_group","read_images","read_messages","read_stats","read_bag"}
                <= set(m.get("permissions", [])) and h.active(self.name, uid)
                and p.group_a.isdecimal() and p.game_bot.isdecimal()
                and h.permitted(self.name, uid, p.group_a) and p.enabled and not p.dry_run)

    def ready(self, uid):
        p = self.p
        hub = p.hubs.get(uid)
        return (self.enabled(uid) and not getattr(p.cloud_updater, "draining", False)
                and not getattr(p, "_restart_requested", False)
                and hub and hub.status().get("connected")
                and (not hasattr(hub, "_connections") or uid in hub._connections)
                and not p._pause_reason(datetime.now()) and not p._offering_hold_active(p.group_a)
                and p.plugins.query_ready(uid, p.group_a))

    def close(self, uid, row, reason):
        row["done"] = True
        row["reason"] = reason
        if row.get("bought"):
            self.book["posts"].setdefault(uid, self.book["day"])
        self.save()
        self.log(uid, reason)
        self.release(uid)

    def release(self, uid):
        if self.owner == uid:
            self.wait = self.owner = None
        self.private.pop(uid, None)

    def retry(self, uid, row, now, why):
        self.release(uid)
        row["errors"] = row.get("errors", 0)+1
        if row["errors"] >= 3:
            self.close(uid, row, why+"，本日停止，需核对")
        else:
            self.delay[uid] = now + 30
            self.save()
            self.log(uid, why+"，稍后重新核对")

    async def send(self, uid, kind, text, now, order=None):
        p = self.p
        group, bot = p.group_a, p.game_bot
        gen = p.plugins.generation
        request = dict(uid=uid, kind=kind, time=now, group=group, bot=bot, day=day(now))
        self.wait = request
        self.last = now
        self.recent[uid] = now
        def valid():
            return (self.wait is request and gen == p.plugins.generation and day(time.time()) == request["day"]
                    and group == p.group_a and bot == p.game_bot and self.ready(uid) and not p._state.get("pond_upgrade_pending")
                    and (not order or (not p.plugins.engine.locked(uid) and order["id"] in whitelist(p.plugins.options(self.name, uid)["whitelist"])
                    and order["count"]*order["price"]<=self.funding.budget(uid,order["before"]))))
        content = [{"type":"at","data":{"qq":bot}}, {"type":"text","data":{"text":" "+text}}]
        try:
            ok = await p._plugin_send_group(uid, group, content, valid)
        except (OSError, asyncio.TimeoutError, ConnectionError):
            ok = False
        if self.wait is request:
            if not ok:
                request["time"] = 0
            self.log(uid, ("已发送 " if ok else "未确认发送 ")+text)
        return True

    async def step(self, uid, now):
        p, h = self.p, self.p.plugins
        if not self.enabled(uid):
            self.funding.scans.pop(uid,None)
            self.release(uid)
            self.observed.pop(uid, None)
            return False
        previous = self.observed.get(uid, 0)
        self.observed[uid] = now
        row = self.current(uid, now)
        domain=h.engine.domain(uid)
        if self.scope!=domain and self.owner is None:
            self.scope=domain
            self.book["cards"]=self.book.get("shelves",{}).get(domain)
            if not self.book["cards"]:
                self.book.pop("cards")
        if not previous or now-previous > 90:
            self.funding.scans.pop(uid,None)
            row["uncertain"] = True
            if not self.wait or self.wait["uid"] != uid:
                self.release(uid)
        if uid in getattr(p, "_offline", ()) or (self.funding.policy(uid) and
                uid not in getattr(p.hubs.get(uid),"_connections",{})):
            self.funding.scans.pop(uid,None)
            self.funding.offline.add(uid)
            row["uncertain"] = True
            self.release(uid)
            return False
        self.funding.offline.discard(uid)
        if self.wait and (self.wait["day"] != day(now) or now-self.wait["time"] > 55):
            old, self.wait = self.wait, None
            who = old["uid"]
            if old["day"] == day(now) and old["kind"] == "identity":
                failed = self.current(who, now)
                failed["identity_failed"] = True
                self.close(who, failed, "身份未核实，今日不再重发，请核对我是谁回执")
            elif old["day"] == day(now):
                self.retry(who, self.current(who, now), now, "回执超时或发送未确认")
            else:
                self.release(who)
        if self.owner and (now-self.last > 90 or self.owner not in h.config[self.name]["accounts"]):
            self.release(self.owner)
        if self.owner is None and self.scope!=domain:
            return False
        post = self.book["posts"].get(uid)
        if post and not p._state.get("refresh_stage") and self.ready(uid):
            key = f"shop:{uid}:{post}"
            if p._state.get("refresh_key") == key or p._start_refresh_chain(self.name, key=key):
                p._save_state(force=True)
                del self.book["posts"][uid]
                self.save()
                self.log(uid, "已交给查记录 → 背包 → 道具流程")
                return False
        if h.engine.doc["pending"].get(uid) or h.engine.broken:
            return False
        if await self.funding.step(uid,now,row):
            transfer=self.funding.transaction(uid)
            if transfer and transfer["stage"]=="review":
                return False
            return bool(self.owner==uid or transfer or
                        (self.funding.policy(uid) and uid in self.funding.scans and now-self.funding.scans[uid]["time"]<150))
        if h.engine.locked(uid) or row.get("done") or post or self.delay.get(uid, 0)>now:
            return False
        if self.owner and self.owner != uid:
            return False
        if p._state.get("phase") not in ("idle","cooldown") or p._state.get("refresh_stage") or p._expect:
            return False
        if self.wait:
            return True
        ids = whitelist(h.options(self.name, uid)["whitelist"])
        if not ids and not row.get("pending"):
            if row.get("bought"):
                self.close(uid, row, "白名单已清空")
            return False
        if not self.ready(uid) or now-self.last < max(2, p.min_interval):
            return self.owner == uid
        previous_data = self.private.get(uid, {})
        if not row.get("pending") and (previous_data.get("from_record") or "coins" not in previous_data):
            balance = self.record_balance(uid, now)
            if balance is None:
                self.release(uid)
                return False
            self.private.setdefault(uid, {}).update(coins=balance, from_record=True)
        self.owner = uid
        data = self.private.setdefault(uid, {})
        cards = self.book.get("cards")
        if not cards:
            return await self.send(uid, "shop", "商店", now)
        selected = [c for c in cards if c["id"] in ids and str(c["id"]) not in row.get("handled", {})]
        if not selected and not row.get("pending"):
            self.close(uid, row, "本轮购买结束" if row.get("bought") else "没有可购的白名单商品")
            return bool(row.get("bought"))
        if "rows" not in data:
            if row.get("uncertain") or row.get("pending") or row.get("bought"):
                return await self.send(uid, "shop", "商店", now)
            return await self.send(uid, "bag", "背包", now)
        if row.get("pending"):
            # Only a fresh record can reconcile an ambiguous payment.
            return await self.send(uid, "coins", "钓鱼记录", now)
        candidates = [r for r in data["rows"] if r["id"] in {s["id"] for s in selected}]
        answer = await h.dispatch("on_action", uid, dict(key="shop_plan", group=p.group_a,
                                  cards=candidates, coins=self.funding.budget(uid,data["coins"])), only=self.name)
        if (day(time.time()) != self.book["day"] or self.owner != uid or not self.enabled(uid)
                or self.private.get(uid) is not data
                or (data.get("from_record") and self.record_balance(uid,time.time()) != data["coins"])):
            self.release(uid)
            return False
        orders = answer.get("orders")
        if not isinstance(orders, list):
            self.retry(uid, row, now, "插件未返回购买计划")
            return False
        if not orders:
            self.close(uid, row, "本轮结束，已购 "+str(row.get("bought", 0))+" 件")
            return bool(row.get("bought"))
        iid, count = orders[0]
        card = next((r for r in candidates if r["id"] == iid), None)
        if (not card or type(iid) is not int or type(count) is not int or
                not 0 < count <= min(card["left"], card["cap"]-card["held"], self.funding.budget(uid,data["coins"])//card["price"])):
            self.close(uid, row, "已拦截无效购买计划")
            return False
        order = dict(card, count=count, before=data["coins"], sent=now)
        row["purchase_ts"] = now
        row["pending"] = order
        self.save()
        return await self.send(uid, "buy", f"商店 {iid} {count}", now, order)

    def confirmed(self, uid, row, pending, coins, left):
        row.pop("pending", None)
        row.setdefault("handled", {})[str(pending["id"])] = left
        row["bought"] = row.get("bought", 0)+pending["count"]
        self.private.setdefault(uid, {}).update(coins=coins, from_record=False)
        self.funding.scans.pop(uid,None)
        self.save()
        self.log(uid, f'确认 {pending["name"]} ×{pending["count"]}，剩余 {coins} 金币')

    def apply_image(self, uid, request, text, boxes):
        row = self.current(uid, time.time())
        data = self.private.setdefault(uid, {})
        kind = request["kind"]
        if kind == "shop":
            rows = shelf(boxes)
            if not rows or self.book.get("cards", shared(rows)) != shared(rows):
                return False
            self.book["cards"] = shared(rows)
            self.book.setdefault("shelves",{})[self.p.plugins.engine.domain(uid)]=self.book["cards"]
            row["uncertain"] = False
            data["rows"] = rows
            self.log(uid, "货架 "+ "、".join(f'{r["name"]}({r["id"]}) {r["price"]}' for r in rows))
            self.save()
        elif kind == "bag":
            if not parser.section_headers(boxes):
                return False
            ids = whitelist(self.p.plugins.options(self.name, uid)["whitelist"])
            cards = [r for r in self.book["cards"] if r["id"] in ids]
            counts = bag_counts(boxes, cards)
            if len(counts) != len(cards):
                row["uncertain"] = True
            else:
                data["rows"] = [dict(c, held=counts[c["id"]], left=c["limit"]) for c in cards]
        elif kind == "coins":
            rec = parser.parse_record(text)
            amounts = re.findall(r"持有金币\s*:?\s*([\d,]+)", unicodedata.normalize("NFKC", text))
            if (len(amounts) != 1 or not re.fullmatch(NUM, amounts[0])
                    or rec.get("stamina") is None and rec.get("karma") is None):
                return False
            data.update(coins=number(amounts[0]), from_record=False)
            transfer=self.funding.transaction(uid)
            if transfer and transfer["stage"]=="verify":
                self.funding.verify(transfer,uid,data["coins"])
                self.owner=self.wait=None
                return True
            order = row.get("pending")
            if order:
                match = next((r for r in data["rows"] if r["id"] == order["id"]), None)
                n = order["count"]
                if (match and match["held"] == order["held"]+n and match["left"] == order["left"]-n
                        and data["coins"] == order["before"]-n*order["price"]):
                    self.confirmed(uid, row, order, data["coins"], match["left"])
                elif (order.get("declined") and match and match["left"] == order["left"]
                      and match["held"] == order["held"] and data["coins"] < order["before"]
                      and not row.get("repriced")):
                    # Only an explicit rejection plus unchanged inventory permits a smaller order.
                    del row["pending"]
                    row["repriced"] = True
                    self.save()
                else:
                    self.close(uid, row, "上笔结果不明确，停止扣款，请核对群记录")
        else:
            return False
        if self.wait is request:
            self.wait = None
        return True

    async def consume(self, event):
        p = self.p
        uid = str(event.get_self_id())
        if (uid != p._current_uin() or str(event.get_group_id()) != p.group_a
                or str(event.get_sender_id()) != p.game_bot or p._all_mentioned(event) != [uid]
                or not self.enabled(uid)):
            return False
        if self.funding.receive(event):
            return True
        now = time.time()
        request = self.wait
        ts = p._rare_time(event)
        active = (request and request["uid"] == uid and request["day"] == day(now)
                  and request["group"] == p.group_a and request["bot"] == p.game_bot
                  and 0 < int(request["time"]) <= ts <= now+5 and now-request["time"] <= 55)
        if active and (self.funding.policy(uid) or self.funding.transaction(uid)):
            if not exact_reply(event,uid,request["group"],request["bot"],request["time"]):
                return False
        text = event.message_str or ""
        reply = receipt(text)
        if reply:
            row = self.current(uid, now)
            token = (uid, ts, str(getattr(event.message_obj, "message_id", "")), clean(text))
            if token in self.seen:
                return True
            self.seen.add(token)
            order = row.get("pending")
            if (active and request["kind"] == "buy" and order and reply["name"] == order["name"]
                    and reply["count"] == order["count"] and reply["cost"] == order["price"]*order["count"]
                    and reply["coins"] == order["before"]-reply["cost"]
                    and reply["held"] == order["held"]+order["count"]
                    and reply["left"] == order["left"]-order["count"]):
                self.confirmed(uid, row, order, reply["coins"], reply["left"])
                self.wait = None
                return True
            row["uncertain"] = True
            if not order:
                self.private.pop(uid, None)
            return False
        if active and request["kind"] == "buy" and re.search("金币不足|售罄|达到.*上限|余额不足|今日限购", text):
            row = self.current(uid, now)
            order = row.get("pending")
            if order and order["name"] in text and re.search("售罄|达到.*上限",text):
                row.setdefault("handled", {})[str(order["id"])] = 0
                del row["pending"]
                self.wait = None
                self.save()
                self.log(uid, order["name"]+" 已售罄或达到上限")
                return True
            if order and re.search("金币不足|余额不足", text):
                order["declined"] = True
            # 先核实库存和余额，不能仅凭错误提示重发。
            self.retry(uid, row, now, "购买被拒绝，等待核对")
            return True
        image = next((c for c in event.get_messages() if isinstance(c, Image)), None)
        if not image or not (active or now-self.recent.get(uid, 0)<180):
            return False
        raw = await p._image_bytes(image)
        if not raw:
            return False
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"reply.jpg"
            path.write_bytes(raw)
            text, boxes = await ocr.recognize(path)
        is_shop = "今日货架" in clean(text) or ("商店" in text and "存货" in text)
        if (active and self.wait is request and day(time.time()) == request["day"]
                and self.enabled(uid) and request["kind"] != "buy"
                and (request["kind"] == "shop") == is_shop):
            if self.apply_image(uid, request, text, boxes):
                return True
            if is_shop:
                self.retry(uid, self.current(uid, now), now, "货架识别不完整或不一致")
        if active and self.wait is request and request["kind"] in ("bag","coins"):
            # Our isolated preflight must not trigger the stale-reply path in records.py.
            if not text or (request["kind"] == "coins" and "持有金币" in clean(text)):
                return True
        return is_shop or bool(active and not text)


class ShopMixin:
    """仅在安装、授权并启用 auto_shop 时接入正常调度。"""
    _shop = None
    _shop_failed = False

    def _remember_shop_record(self, event, text, sent, ts):
        state = self._state
        state.pop("shop_record_source", None)
        uid = self._current_uin()
        if (not event or not hasattr(event, "get_messages") or not 0 < sent <= ts <= sent+180
                or not exact_reply(event, uid, self.group_a, self.game_bot, sent)):
            return
        values = re.findall(r"持有金币\s*:?\s*([\d,]+)", unicodedata.normalize("NFKC", text))
        if (len(values) == 1 and len(values[0]) <= 32 and re.fullmatch(NUM, values[0])
                and number(values[0]) == state.get("stats_last_coins")):
            state["shop_record_source"] = dict(uid=uid, group=self.group_a, bot=self.game_bot,
                                              sent=sent, ts=ts)

    async def _tick_one(self):
        h = self.plugins
        if (getattr(self.cloud_updater, "draining", False) or getattr(self, "_restart_requested", False)
                or self._state.get("phase") == "wait_bite"):
            return await super()._tick_one()
        candidates=[n for n in h.subs.get("on_action",()) if n==NAME or
                    (h.entries[n]["api_version"]==5 and h.entries[n].get("requires_capabilities",{}).get("shop_plan")
                     and "whitelist" in h.entries[n]["schema"])]
        if len(candidates)==1 and not self._shop_failed:
            name=candidates[0]
            uid = self._current_uin()
            try:
                if self._shop is None or self._shop.name!=name:
                    self._shop = Shop(self,name)
                if await self._shop.step(uid, time.time()):
                    return
            except Exception as exc:
                self._shop_failed = True
                h.note(NAME, "自动购买已暂停，请检查订单和插件数据："+type(exc).__name__)
        elif self._shop is not None:
            self._shop = None
        return await super()._tick_one()

    async def _dispatch_received(self, event):
        if self._shop and not self._shop_failed:
            try:
                if await self._shop.consume(event):
                    return
            except Exception as exc:
                self.plugins.note(NAME, "回执未能确认："+type(exc).__name__)
        return await super()._dispatch_received(event)
