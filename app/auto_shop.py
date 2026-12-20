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


class Shop:
    def __init__(self, host):
        self.p = host
        self.path = host.plugins.data / NAME / "orders.json"
        self.book = json.loads(self.path.read_bytes()) if self.path.exists() else {}
        self.wait = None
        self.owner = None
        self.observed = {}
        self.delay = {}
        self.last = 0
        self.private = {}
        self.recent = {}
        self.seen = set()

    def log(self, uid, msg):
        text = f"尾号 {uid[-4:]} · {msg}"
        self.p.plugins.note(NAME, text)
        self.p.plugins.cards[NAME] = text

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
            self.seen.clear()
        return self.book["accounts"].setdefault(uid, {})

    def enabled(self, uid):
        p, h = self.p, self.p.plugins
        cfg = h.config.get(NAME, {})
        m = h.entries.get(NAME, {})
        return (cfg.get("mode") == "enhance" and h.live(NAME, h.generation)
                and m.get("trusted") and {"send_group","read_images","read_messages","read_stats","read_bag"}
                <= set(m.get("permissions", [])) and h.active(NAME, uid)
                and p.group_a.isdecimal() and p.game_bot.isdecimal()
                and h.permitted(NAME, uid, p.group_a) and p.enabled and not p.dry_run)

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
                    and group == p.group_a and bot == p.game_bot and self.ready(uid)
                    and (not order or order["id"] in whitelist(p.plugins.options(NAME, uid)["whitelist"])))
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
            self.release(uid)
            self.observed.pop(uid, None)
            return False
        previous = self.observed.get(uid, 0)
        self.observed[uid] = now
        row = self.current(uid, now)
        if not previous or now-previous > 90:
            row["uncertain"] = True
            if not self.wait or self.wait["uid"] != uid:
                self.release(uid)
        if uid in getattr(p, "_offline", ()):
            row["uncertain"] = True
            self.release(uid)
            return False
        if self.wait and (self.wait["day"] != day(now) or now-self.wait["time"] > 55):
            old, self.wait = self.wait, None
            who = old["uid"]
            if old["day"] == day(now):
                self.retry(who, self.current(who, now), now, "回执超时或发送未确认")
            else:
                self.release(who)
        if self.owner and (now-self.last > 90 or self.owner not in h.config[NAME]["accounts"]):
            self.release(self.owner)
        post = self.book["posts"].get(uid)
        if post and not p._state.get("refresh_stage") and self.ready(uid):
            key = f"shop:{uid}:{post}"
            if p._state.get("refresh_key") == key or p._start_refresh_chain(NAME, key=key):
                p._save_state(force=True)
                del self.book["posts"][uid]
                self.save()
                self.log(uid, "已交给查记录 → 背包 → 道具流程")
                return False
        if row.get("done") or post or self.delay.get(uid, 0)>now:
            return False
        if self.owner and self.owner != uid:
            return False
        if p._state.get("phase") not in ("idle","cooldown") or p._state.get("refresh_stage") or p._expect:
            return False
        if self.wait:
            return True
        ids = whitelist(h.options(NAME, uid)["whitelist"])
        if not ids and not row.get("pending"):
            if row.get("bought"):
                self.close(uid, row, "白名单已清空")
            return False
        if not self.ready(uid) or now-self.last < max(2, p.min_interval):
            return self.owner == uid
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
        if "coins" not in data:
            return await self.send(uid, "coins", "钓鱼记录", now)
        candidates = [r for r in data["rows"] if r["id"] in {s["id"] for s in selected}]
        answer = await h.dispatch("on_action", uid, dict(key="shop_plan", group=p.group_a,
                                  cards=candidates, coins=data["coins"]), only=NAME)
        if (day(time.time()) != self.book["day"] or self.owner != uid or not self.enabled(uid)
                or self.private.get(uid) is not data):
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
                not 0 < count <= min(card["left"], card["cap"]-card["held"], data["coins"]//card["price"])):
            self.close(uid, row, "已拦截无效购买计划")
            return False
        order = dict(card, count=count, before=data["coins"], sent=now)
        row["pending"] = order
        self.save()
        return await self.send(uid, "buy", f"商店 {iid} {count}", now, order)

    def confirmed(self, uid, row, pending, coins, left):
        row.pop("pending", None)
        row.setdefault("handled", {})[str(pending["id"])] = left
        row["bought"] = row.get("bought", 0)+pending["count"]
        self.private.setdefault(uid, {})["coins"] = coins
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
            row["uncertain"] = False
            data["rows"] = rows
            self.log(uid, "货架 "+ "、".join(f'{r["name"]}({r["id"]}) {r["price"]}' for r in rows))
            self.save()
        elif kind == "bag":
            if not parser.section_headers(boxes):
                return False
            ids = whitelist(self.p.plugins.options(NAME, uid)["whitelist"])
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
            data["coins"] = number(amounts[0])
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
        now = time.time()
        request = self.wait
        ts = p._rare_time(event)
        active = (request and request["uid"] == uid and request["day"] == day(now)
                  and request["group"] == p.group_a and request["bot"] == p.game_bot
                  and 0 < int(request["time"]) <= ts <= now+5 and now-request["time"] <= 55)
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

    async def _tick_one(self):
        h = self.plugins
        if (getattr(self.cloud_updater, "draining", False) or getattr(self, "_restart_requested", False)
                or self._state.get("phase") == "wait_bite"):
            return await super()._tick_one()
        if NAME in h.subs.get("on_action", ()) and not self._shop_failed:
            uid = self._current_uin()
            try:
                if self._shop is None:
                    self._shop = Shop(self)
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
