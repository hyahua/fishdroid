"""Account scheduling, receipt ownership and optional operating limits."""
from __future__ import annotations

import asyncio
import contextvars
import heapq
import itertools
import re
import time
from collections import deque
from datetime import datetime

from . import item_catalog, parser
from .daily_stats import get_daily_stats
from .logutil import logger
from .state import PHASE_WAIT_BITE

DEFAULTS = dict(start="", end="", pause=0, resume=0, income=0, failures=0,
                notify=False, report="", items={})
LIMITS = dict(wave=20, energy=99999, reserve=99999, daily=99999, cooldown=86400, age=1440)
TICKET = contextvars.ContextVar("outbound", default=None)
RELEASE = contextvars.ContextVar("receipt_release", default=None)


def validate(value):
    if not isinstance(value, dict) or value.keys() - DEFAULTS.keys():
        raise ValueError("未知策略字段")
    for key, field in value.items():
        if key in ("start", "end", "report"):
            if not isinstance(field, str) or (field and not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", field)):
                raise ValueError("时间格式应为 HH:MM")
        elif key == "notify":
            if type(field) is not bool:
                raise ValueError("通知设置应为布尔值")
        elif key == "items":
            if not isinstance(field, dict) or len(field) > 128:
                raise ValueError("道具规则过多")
            for iid, rule in field.items():
                if (not re.fullmatch("[1-9][0-9]{0,5}", iid) or not item_catalog.get(iid)
                        or not isinstance(rule, dict) or rule.keys() - LIMITS.keys()):
                    raise ValueError("请检查道具 ID 和规则")
                for k, v in rule.items():
                    if type(v) is not int or not 0 <= v <= LIMITS[k]:
                        raise ValueError("道具限制超出范围")
        elif type(field) is not int or not 0 <= field <= 10**12:
            raise ValueError("阈值应为非负整数")
    if bool(value.get("start")) != bool(value.get("end")) or (
            value.get("start") and value["start"] == value["end"]):
        raise ValueError("请填写不同的开始和结束时间")
    lo, hi = value.get("pause", 0), value.get("resume", 0)
    if (lo or hi) and not 0 < lo < hi:
        raise ValueError("恢复体力应高于暂停体力，且均大于零")
    return value


class Lane:
    """Order pending sends. Wake the next waiter on cancellation as well."""
    def __init__(self):
        self.waiting = []
        self.serial = itertools.count()
        self.busy = False
        self.change = asyncio.Event()

    async def run(self, priority, ttl, send):
        entry = (priority, next(self.serial))
        heapq.heappush(self.waiting, entry)
        end = time.monotonic() + ttl
        try:
            while self.busy or self.waiting[0] != entry:
                self.change.clear()
                try:
                    await asyncio.wait_for(self.change.wait(), end - time.monotonic())
                except asyncio.TimeoutError:
                    return False
            if time.monotonic() >= end:
                return False
            self.busy = True
            try:
                return await send()
            finally:
                self.busy = False
        finally:
            self.waiting.remove(entry)
            heapq.heapify(self.waiting)
            self.change.set()


class RuntimeMixin:
    def _init_runtime(self):
        self._lanes = {}
        self._receipts = {}
        self._using = set()
        self._jobs = set()
        self._events = deque(maxlen=500)
        self._tick_jobs = {}
        self._last_cleanup = 0
        self._offline = set()
        self._retrying_admins = set()
        self._recent_events = {}
        self._rare_cache = {}
        self._rare_locks = {}
        self._rare_downloads = asyncio.Semaphore(3)
        self._receipt_ids = deque(maxlen=256)

    def _background(self, coro):
        task = asyncio.create_task(coro)
        self._jobs.add(task)
        def done(t):
            self._jobs.discard(t)
            if not t.cancelled() and t.exception():
                logger.error("[调度] 后台任务失败 %s", type(t.exception()).__name__)
        task.add_done_callback(done)
        return task

    def _event(self, category, code, **numbers):
        now = time.time()
        uid = self._current_uin()
        key = (uid, category, code)
        last = self._recent_events.get(key)
        if last and last["values"] == numbers and now - last["ts"] < 60:
            last.update(ts=now, count=last["count"] + 1)
            return
        if len(self._events) == self._events.maxlen:
            old = self._events[0]
            old_key = (old["uin"], old["category"], old["code"])
            if self._recent_events.get(old_key) is old:
                del self._recent_events[old_key]
        self._events.append(dict(ts=now, uin=uid, category=category, code=code,
                                 count=1, values=numbers))
        self._recent_events[key] = self._events[-1]

    def _pick_unattributed_bite_owner(self, group_id):
        # Never take the oldest line when several accounts could own this bite.
        owners = [u for u in self._local_uins()
                  if self._accounts.get(u, {}).get("phase") == PHASE_WAIT_BITE
                  and str(self._accounts[u].get("last_cast_group")
                          or self._acc_get_for(u, "group_b", "")) == str(group_id)]
        if len(owners) > 1:
            self._event("debug", "无明确归属的多人咬钩")
        return owners[0] if len(owners) == 1 else ""

    def _policy(self, uid=None):
        cfg = self._get("automation_524", {})
        return DEFAULTS | cfg.get("*", {}) | cfg.get(uid or self._current_uin(), {})

    def _pause_reason(self, now=None):
        p = self._policy()
        s = self._state
        clock = (now or datetime.now()).strftime("%H:%M")
        start, end = p["start"], p["end"]
        if start and not (start <= clock < end if start < end else clock >= start or clock < end):
            return "计划外"
        if p["failures"] and s.get("fault_streak", 0) >= p["failures"]:
            return "连续异常"
        if p["income"]:
            bucket = get_daily_stats().today(self._current_uin())
            if bucket["records"] and bucket["income"] >= p["income"]:
                return "达到收益目标"
        if p["pause"]:
            energy = self._estimated_stamina()
            if energy is not None:
                if energy <= p["pause"]:
                    s["resting"] = True
                elif energy >= p["resume"]:
                    s["resting"] = False
            if s.get("resting"):
                return "等待恢复体力"
        return ""

    def _fault(self, code):
        s = self._state
        s["fault_streak"] = s.get("fault_streak", 0) + 1
        self._event("error", code)
        self._save_state()

    async def _private_text(self, text):
        uid = self._current_uin()
        for admin in sorted(self._global_admin_ids() | self._admin_qq_for(uid)):
            if not self.enabled or self.dry_run or uid not in self.hubs:
                return
            if str(admin).isdigit():
                # Private notices wait until higher priority sends have started.
                async def grant():
                    return True
                if not await self._lanes.setdefault(uid, Lane()).run(5, 60, grant):
                    continue
                if (self.dry_run or not self.enabled or uid not in self.hubs
                        or admin not in self._global_admin_ids() | self._admin_qq_for(uid)):
                    continue
                try:
                    ok = await self.hubs[uid].send_private_msg(
                        admin, [{"type": "text", "data": {"text": text}}], self_id=uid)
                except Exception:
                    ok = False
                self._event("run" if ok else "error", "私聊已送达" if ok else "私聊失败")

    def _managed_pause(self):
        s, uid, p = self._state, self._current_uin(), self._policy()
        now = datetime.now()
        day = now.strftime("%Y-%m-%d")
        if (p["report"] and now.strftime("%H:%M") >= p["report"]
                and s.get("reported_day") != day and self.enabled and not self.dry_run
                and uid in self.hubs and (self._global_admin_ids() | self._admin_qq_for(uid))):
            s["reported_day"] = day
            self._save_state(force=True)
            self._background(self._private_text(self._profit_text(uid, day)))
        reason = self._pause_reason(now)
        if reason != s.get("pause_reason", ""):
            s["pause_reason"] = reason
            self._event("run", reason or "恢复托管")
            self._log_event("[托管] " + (reason or "恢复"))
            self._save_state()
            if p["notify"] and reason == "连续异常":
                self._background(self._private_text(f"账号 {uid} 连续异常，已暂停，请检查运行日志"))
        return bool(reason and s.get("phase") != PHASE_WAIT_BITE)

    def _item_allowed(self, iid):
        s = self._state
        rule = self._policy()["items"].get(str(iid))
        usage = s.get("usage_524", {}).get(str(iid), {})
        now = time.time()
        if now < usage.get("blocked_until", 0):
            return False
        if rule is None:
            return True
        if rule.get("wave") and (s.get("rare_effect_layers") or 0) < rule["wave"]:
            return False
        if rule.get("energy"):
            energy = self._estimated_stamina()
            if energy is None or energy > rule["energy"]:
                return False
        item = self._find_item(str(iid))
        if (not item or int(item.get("held") or 0) <= rule.get("reserve", 0)
                or not 0 <= now - (s.get("last_bag_ts") or 0) <= (rule.get("age") or 60)*60
                or now - usage.get("last", 0) < rule.get("cooldown", 0)):
            return False
        return not (rule.get("daily") and usage.get("day") == time.strftime("%Y-%m-%d")
                    and usage.get("count", 0) >= rule["daily"])

    def _mark_usage(self, iid, success):
        usage = self._state.setdefault("usage_524", {}).setdefault(str(iid), {})
        if success:
            day = time.strftime("%Y-%m-%d")
            count = usage.get("count", 0) if usage.get("day") == day else 0
            usage.update(day=day, count=count+1, last=time.time(), blocked_until=0)
            self._state["fault_streak"] = 0
        else:
            usage["blocked_until"] = time.time() + 120
        self._save_state()

    def _receipt_delay(self, start):
        elapsed = time.time() - start
        if not 0 < elapsed <= 60:
            return
        s = self._state
        s["reply_seconds"] = round(0.75 * s.get("reply_seconds", elapsed) + 0.25 * elapsed, 3)

    @property
    def min_interval(self):
        minimum = super().min_interval
        ticket = TICKET.get()
        if not ticket or ticket[1] < 2:
            return minimum
        # Never slow a reel or confirmation, nor bypass the configured minimum.
        return max(minimum, min(5, self._state.get("reply_seconds", 0) / 2))

    async def _send(self, group_id, text, with_at, label=None, reason=""):
        uid = self._current_uin()
        priority = (0 if reason.startswith("reel") else 1 if reason == "item.discard_confirm"
                    else 2 if reason in ("item.use", "auto.giant_wave_cleanse")
                    else 3 if reason.startswith("cast") or text.startswith("抛竿") else 4)
        if (priority >= 2 and (reason.startswith("auto.") or reason.startswith("item."))
                and self._pause_reason()):
            return False
        if priority >= 2 and (uid in self._receipts or self._state.get("giant_wave_cleanse_inflight")
                              and reason != "auto.giant_wave_cleanse"):
            return False
        expiry = time.monotonic() + (10, 20, 30, 15, 45)[priority]
        async def send():
            token = TICKET.set((uid, priority, expiry, reason, text))
            try:
                return await super(RuntimeMixin, self)._send(group_id, text, with_at, label, reason)
            finally:
                TICKET.reset(token)
        return await self._lanes.setdefault(uid, Lane()).run(priority, expiry-time.monotonic(), send)

    async def _send_chain(self, group_id, chain, *args, **kwargs):
        ticket = TICKET.get()
        if not ticket and isinstance(chain, (list, tuple)) and any(type(c).__name__ == "Reply" for c in chain):
            # Offering replies bypass normal command throttling, but share queue priority.
            owner = str(kwargs.get("uin") or self._current_uin())
            lane = self._lanes.setdefault(owner, Lane())
            async def reply():
                return await super(RuntimeMixin, self)._send_chain(group_id, chain, *args, **kwargs)
            return await lane.run(1, 15, reply)
        if ticket:
            uid, priority, expiry, reason, text = ticket
            if (uid != self._current_uin() or time.monotonic() > expiry or not self.enabled
                    or self.dry_run or (priority >= 2 and uid in self._receipts)
                    or (priority == 3 and (self._pause_reason() or self._rare_cleanse_blocks_cast()
                                           or self._offering_hold_active(self.group_b)
                                           or self._offering_hold_active(self.group_a)))
                    or (priority >= 2 and group_id == self.group_b
                        and self._state.get("phase") == PHASE_WAIT_BITE)
                    or ("渎神" in text and priority == 3 and not self._can_pay_blasphemy())):
                self._event("debug", "已拦截过期或失效指令", priority=priority)
                return False
            if priority >= 2 and (self._pending_charm() and reason != "item.discard_charm"
                                  or self._state.get("giant_wave_cleanse_inflight")
                                  and reason != "auto.giant_wave_cleanse"):
                return False
            if reason in ("reel.auto.timeout", "reel.auto.cast_ack", "reel.auto.bite"):
                s = self._state
                if ((reason != "reel.auto.bite" and s.get("phase") != PHASE_WAIT_BITE) or
                        (s.get("last_reel_ts") or 0) >= (s.get("last_cast_ts") or 0) > 0 or
                        (reason == "reel.auto.cast_ack" and
                         (s.get("cast_started_ts") or 0) >= (s.get("last_cast_ts") or 0) > 0)):
                    self._event("debug", "取消过期收竿")
                    return False
            if reason == "auto.giant_wave_cleanse" and (
                    not self._state.get("giant_wave_cleanse_inflight")
                    or (self._state.get("rare_effect_layers") or 0) <= 3
                    or not parser.item_held_count(self._state.get("items"), 104)
                    or not self._item_allowed("104")):
                return False
            if reason == "item.use":
                iid = text.split()[-1]
                if self.group_a != group_id or not self._item_allowed(iid):
                    return False
                self._receipts[uid] = (iid, group_id, self.game_bot, time.time(),
                                       asyncio.get_running_loop().create_future())
        return await super()._send_chain(group_id, chain, *args, **kwargs)

    def _receive_item(self, event):
        uid = str(event.get_self_id() or "")
        pending = self._receipts.get(uid)
        if not pending:
            return
        iid, group, bot, start, future = pending
        stamp = self._rare_time(event)
        if (future.done() or not stamp or stamp < int(start) or stamp > time.time()+5
                or str(event.get_group_id()) != group or str(event.get_sender_id()) != bot
                or self._all_mentioned(event) != [uid] or self.group_a != group or self.game_bot != bot):
            return
        name = item_catalog.name_of(iid)
        text = event.message_str or ""
        if not name or name not in text:
            return
        failed = parser.item_use_failed(text) or parser.item_missing(text, name)
        if not failed and not re.search(r'使用(?:了|成功)?\s*[「『“"]?'+re.escape(name)+r'(?![\w])', text):
            return
        mid = str(getattr(event.message_obj, "message_id", "") or "")
        if mid and mid not in ("0", "-1"):
            key = (uid, group, mid)
            if key in self._receipt_ids:
                return
            self._receipt_ids.append(key)
        self._receipt_delay(start)
        self._event("error" if failed else "run", "道具被拒绝" if failed else "道具已确认", item=int(iid))
        future.set_result(not failed)

    async def cmd_use(self, item_id):
        uid = self._current_uin()
        if (uid in self._using or uid in self._receipts or not self._item_allowed(item_id)
                or self._pause_reason() or self._rare_cleanse_blocks_cast()):
            self._event("debug", "道具受限或等待回执")
            return False
        self._using.add(uid)
        try:
            if not await super().cmd_use(item_id):
                return False
            pending = self._receipts.get(uid)
            if self.dry_run or not pending:
                return self.dry_run
            release = RELEASE.get()
            if release:
                release.set()
            try:
                ok = await asyncio.wait_for(pending[-1], max(20, min(45, self._state.get("reply_seconds", 0)*3)))
            except asyncio.TimeoutError:
                self._fault("道具回执超时")
                ok = False
            self._last_use_failed = not ok
            self._mark_usage(item_id, ok)
            if not ok:
                self._log_event(f"[道具] {item_id} 未确认成功，保留库存并暂停重试 120 秒")
            return ok
        finally:
            self._receipts.pop(uid, None)
            self._using.discard(uid)

    async def on_group_message(self, event):
        # The protocol consumes events serially. Only release the worker when a
        # command actually starts waiting for a later game reply.
        uid = str(event.get_self_id() or "")
        if uid in self._receipts:
            token = self._UIN.set(uid)
            try:
                self._receive_item(event)
            finally:
                self._UIN.reset(token)
        if str(event.get_sender_id()) != str(self._acc_get_for(uid, "game_bot_qq", "")).strip():
            return await super().on_group_message(event)
        release = asyncio.Event()
        token = RELEASE.set(release)
        try:
            job = self._background(super().on_group_message(event))
        finally:
            RELEASE.reset(token)
        waiter = asyncio.create_task(release.wait())
        try:
            await asyncio.wait((job, waiter), return_when=asyncio.FIRST_COMPLETED)
            if job.done():
                return job.result()
        finally:
            waiter.cancel()


    async def _account_tick(self, uid):
        token = self._UIN.set(uid)
        try:
            hub = self.hubs.get(uid)
            if hub and hasattr(hub, "status"):
                if not hub.status().get("connected"):
                    if uid not in self._offline:
                        self._offline.add(uid)
                        self._event("error", "协议断开，等待重连")
                    return
                if uid in self._offline:
                    self._offline.remove(uid)
                    self._event("run", "协议已重连，恢复调度")
            if not self.enabled or self._managed_pause() or (uid in self._using and self._state.get("phase") != PHASE_WAIT_BITE):
                return
            if self._state.get("giant_wave_cleanse_inflight") and self._state.get("phase") != PHASE_WAIT_BITE:
                await self._send_rare_effect_cleanse()
                return
            if self._state.get("phase") != PHASE_WAIT_BITE:
                await self._retry_pending_queries()
            await self._tick_one()
        except Exception:
            self._fault("账号调度异常")
            logger.exception("账号调度异常")
        finally:
            self._UIN.reset(token)

    def _log_event(self, text, evt=None, **fields):
        if evt in ("cast.ack_timeout", "send.fail", "offer.send_fail"):
            self._fault("抛竿回执超时" if evt == "cast.ack_timeout" else "发送失败")
        elif evt == "wave.change":
            self._event("run", "巨浪层数变化", layers=fields["layers"])
        elif evt == "rare.sent":
            self._event("run", "管理员私聊发送成功", images=fields.get("images", 0))
        elif evt == "send.ok":
            self._event("run", "指令已发出", action=str(fields.get("caller", "")).split(".")[0]
                        if str(fields.get("caller", "")).split(".")[0] in
                        {"reel","cast","item","auto","manual"} else "other")
        elif evt == "rare.queued":
            self._event("run", "出红条件命中", images=fields.get("images", 0))
            s = self._state
            day = time.strftime("%Y-%m-%d")
            s["rare_total"] = 1 + (s.get("rare_total", 0) if s.get("rare_day") == day else 0)
            s["rare_day"] = day
            self._save_state()
        elif text.startswith("[献祭]"):
            self._event("offer", "献祭结算" if "结算" in text else "献祭事件")
        elif "超时" in text or "失败" in text:
            self._event("error", "等待超时" if "超时" in text else "操作失败")
        return super()._log_event(text, evt, **fields)

    def _runtime_status(self):
        result = {}
        for uid in self._all_uins():
            if not uid.isdigit():
                continue
            s = self._accounts.get(uid, {})
            lane = self._lanes.get(uid)
            bucket = get_daily_stats().today(uid)
            result[uid] = dict(paused=s.get("pause_reason", ""), errors=s.get("fault_streak", 0),
                               queue=len(lane.waiting) if lane else 0,
                               waiting=("104" if s.get("giant_wave_cleanse_inflight") else
                                        self._receipts[uid][0] if uid in self._receipts else
                                        "护符" if uid in self._charm_requests else ""),
                               rare=s.get("rare_total", 0) if s.get("rare_day") == time.strftime("%Y-%m-%d") else 0,
                               wave=s.get("rare_effect_layers"),
                               reply_ms=round(s.get("reply_seconds", 0)*1000),
                               pending_admins=sum(len(b["pending"]) for b in self._rare_cache.get(uid, [])),
                               income=bucket["income"] if bucket["records"] else None,
                               casts=bucket["casts"] if bucket["records"] else None)
        return result

    async def _retry_admins(self, uid, batch):
        token = self._UIN.set(uid)
        try:
            await self._notify_rare_admins(uid, (), (), "手动补发", retry=batch)
        finally:
            self._retrying_admins.discard(uid)
            self._UIN.reset(token)

    async def _runtime_api(self, request):
        from aiohttp import web
        from .webui.common import _check_token
        if not _check_token(self, request):
            raise web.HTTPForbidden()
        accounts = self._runtime_status()
        rules = dict(self._get("automation_524", {}))
        if request.method == "POST":
            origin = request.headers.get("Origin")
            if (origin and origin != f"{request.scheme}://{request.host}"):
                raise web.HTTPForbidden()
            if request.content_type != "application/json":
                raise web.HTTPUnsupportedMediaType()
            try:
                body = await request.json()
                uid = body["uin"]
                if uid != "*" and uid not in accounts:
                    raise ValueError("请选择活动账号")
                if body.get("action") == "resume" and uid in accounts:
                    self._accounts[uid].update(fault_streak=0, pause_reason="")
                    self._save_state(force=True)
                elif body.get("action") == "retry_images" and uid in accounts:
                    self._prune_rare()
                    batch = next((b for b in self._rare_cache.get(uid, ()) if b["pending"]), None)
                    if not batch or uid in self._retrying_admins or self._rare_locks[uid].locked():
                        raise ValueError("暂无可补发的通知，或正在处理")
                    self._retrying_admins.add(uid)
                    self._background(self._retry_admins(uid, batch))
                elif body.get("action") == "save":
                    value = validate(body["rules"])
                    merged = dict(rules)
                    if value:
                        merged[uid] = value
                    else:
                        merged.pop(uid, None)
                    for key in set(merged) | {"*"}:
                        validate(DEFAULTS | merged.get("*", {}) | merged.get(key, {}))
                    self.conf["automation_524"] = merged
                    try:
                        self.conf.save_config()
                    except Exception:
                        self.conf["automation_524"] = rules
                        raise
                    rules = merged
                else:
                    raise ValueError("未知操作")
            except (KeyError, ValueError, TypeError) as exc:
                raise web.HTTPBadRequest(text=str(exc))
        from . import ocr
        current = self._runtime_status()
        totals = {key: sum(row[key] or 0 for row in current.values())
                  for key in ("casts", "income", "rare", "pending_admins")}
        totals["measured"] = sum(row["income"] is not None for row in current.values())
        resources = dict(jobs=len(self._jobs), ocr_tasks=len(ocr._INFLIGHT), ocr_cache=len(ocr._CACHE),
                         image_bytes=sum(len(f) for batches in self._rare_cache.values()
                                         for b in batches for f in b["files"]))
        return web.json_response(dict(defaults=DEFAULTS, accounts=current, totals=totals, resources=resources,
                                      catalog={str(i): row[0] for i, row in item_catalog.CATALOG.items()},
                                      rules={k:v for k,v in rules.items() if k in accounts or k=="*"},
                                      events=sorted(self._events, key=lambda e: e["ts"])), headers={"Cache-Control":"no-store"})

    def _bind_runtime(self, app):
        app.router.add_get("/api/automation", self._runtime_api)
        app.router.add_post("/api/automation", self._runtime_api)
