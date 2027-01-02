"""Account scheduling, receipt ownership and optional operating limits."""
from __future__ import annotations

import asyncio
import contextvars
import heapq
import itertools
import json
from functools import lru_cache
import re
import time
from collections import deque
from datetime import datetime, timedelta

from . import item_catalog, parser
from .daily_stats import get_daily_stats
from .logutil import logger
from .state import PHASE_WAIT_BITE, PHASE_COOLDOWN
from .receiver_527 import Receiver, INCOMING
from .flow8 import controls, diagnostics

DEFAULTS = dict(start="", end="", pause=0, resume=0, income=0, failures=0,
                notify=False, report="", items={})
LIMITS = dict(wave=20, energy=99999, reserve=99999, daily=99999, cooldown=86400, age=1440)
RECEIVED = contextvars.ContextVar("received_clock", default=None)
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


from .flow8.dispatch import Lane, priority_for, expires_after, item_timeout


def _cached_predicate(fn):
    cached = lru_cache(maxsize=256)(fn)
    def predicate(text):
        return cached(text) if isinstance(text, str) and len(text) <= 1024 else fn(text)
    predicate.cache_info = cached.cache_info
    return predicate


# Only pure text predicates are shared. Ownership, timestamps and effects stay per account.
for _name in ("is_bite_like", "is_cast_notice", "is_wait_notice"):
    _fn = getattr(parser, _name)
    if not hasattr(_fn, "cache_info"):
        setattr(parser, _name, _cached_predicate(_fn))


class RuntimeMixin:
    def _save_state(self, force=False):
        from .state import state_path
        now = time.time()
        pending = getattr(self, "_writing", None)
        if not force and (0 <= now-self._last_save_ts < 2 or (pending and not pending.done())):
            self._state_dirty = True
            return
        try:
            from .flow8.persistence import checkpoint
            from .flow8.diagnostics import observe
            start = time.monotonic()
            payload = json.dumps({"version":2,"accounts":self._accounts},
                                 ensure_ascii=False, separators=(",", ":")).encode()
            observe("state_encode", round((time.monotonic()-start)*1000, 2))
            checkpoint(self, state_path(), payload, force)
            self._state_dirty = False
            self._last_save_ts = now
        except (OSError, TypeError, ValueError) as exc:
            self._state_dirty = True
            logger.warning("[状态] 保存失败，稍后重试 %s", type(exc).__name__)

    def _flush_state(self):
        if self._state_dirty or getattr(self, "_writing", None):
            self._save_state(force=True)

    def _bite_deadline(self, minimum):
        s = self._state
        samples = s.get("bite_samples", [])
        if len(samples) < 3:
            return minimum
        return max(minimum, min(minimum+60, max(samples)+10+2*s.get("reply_seconds",0)))

    @staticmethod
    def _report(uid, days):
        today = datetime.now().date()
        labels = [(today-timedelta(days=n)).isoformat() for n in reversed(range(days))]
        rows = {r["date"]:r for r in get_daily_stats().rows(uid, days) if r.get("records")}
        daily = [rows.get(day) for day in labels]
        return dict(days=sum(bool(r) for r in daily), casts=sum(r["casts"] for r in daily if r),
                    income=sum(r["income"] for r in daily if r),
                    trend=[r["income"] if r else None for r in daily])


    def _init_runtime(self):
        self._local_block = contextvars.ContextVar("send_block",default=False)
        self._router = Receiver(self)
        self._traces = {}
        self._last_receipt = {}
        self._written = None
        self._reeling = set()
        self._tick_errors = {}
        self._processing_images = set()
        self._lanes = {}
        self._receipts = {}
        self._use_prompts = {}
        self._cleanse_prompts = {}
        self._using = set()
        self._jobs = set()
        self._events = deque(maxlen=500)
        self._tick_jobs = {}
        self._last_cleanup = 0
        self._offline = set()
        self._qq_online = {}
        self._pause_timers = {}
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
        if category in ("run", "error", "offer"):
            diagnostics.record(self, uid, code)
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

    def _potion_stock(self, iid):
        """Return (held, reserve) for a managed stamina potion, or None for other policies."""
        if item_catalog.action(iid) != "restore_stamina":
            return None
        uid = self._current_uin()
        host = getattr(self, "plugins", None)
        source = host.managed_source(uid) if host and hasattr(host, "managed_source") else None
        if not source:
            return None
        from .item_policy import get_item_policy
        rows = [i for i in self._state.get("items") or [] if str(i.get("id")) == str(iid)]
        if len(rows) != 1:
            return (0, 0)
        row = rows[0]
        held, total = row.get("held"), row.get("total")
        if type(held) is not int or (total is not None and (type(total) is not int or held > total)):
            return (0, 0)
        try:
            reserve = source.rule(get_item_policy(self), uid, iid)["reserve"]
        except (TypeError, KeyError, ValueError, AttributeError):
            return (0, 0)
        if type(reserve) is not int or reserve < 0:
            return (0, 0)
        return held, reserve

    def _item_allowed(self, iid, *, confirming=False):
        s = self._state
        rule = self._policy()["items"].get(str(iid))
        usage = s.get("usage_524", {}).get(str(iid), {})
        now = time.time()
        if now < usage.get("blocked_until", 0) or self._missing_item_mode(iid):
            return False
        stock = self._potion_stock(iid)
        if item_catalog.action(iid) == "restore_stamina":
            run = self._potion_batches.get(self._current_uin())
            if run and (run["task"] is not asyncio.current_task() or
                        run["pending"] and str(iid) != run["pending"]):
                return False
            if not confirming and (stock is not None or self.stamina_batch_enable or run) and (
                    s.get("potion_sent_cast") == (s.get("last_cast_ts") or 0)
                    and not (run and run["count"] and self._batch_live(run))):
                return False
        if stock is not None:
            held, reserve = stock
            if held <= reserve:
                return False
        decision = self._extension_allowed(iid, usage, now)
        if stock is not None and decision is None:
            return False
        if decision is not None:
            return decision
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

    def _followup_ready(self, uid, group, text, reason):
        pending = self._receipts.get(uid)
        if reason == "item.cleanse_confirm":
            stamp = self._state.get("giant_wave_cleanse_sent_ts") or 0
            return (pending is None and text == "是" and group == self.group_a
                    and self._cleanse_prompts.get(uid) == (group, self.game_bot, stamp, True)
                    and self._state.get("giant_wave_cleanse_inflight") and 0 <= time.time() - stamp < 20
                    and self.enabled and self.auto_cleanse_giant_wave and self.item_use_enabled
                    and not self.dry_run and not self._pause_reason()
                    and self._state.get("phase") != PHASE_WAIT_BITE
                    and (self._state.get("rare_effect_layers") or 0) > 3
                    and parser.item_held_count(self._state.get("items"), 104)
                    and self._item_allowed("104"))
        if reason == "item.use_confirm":
            prompt = self._use_prompts.get(uid)
            if not prompt or not prompt.done() or prompt.cancelled() or text != "是":
                return False
            if not pending or time.time() - pending[3] >= item_timeout(self._state):
                return False
            iid = pending[0]
            run = self._potion_batches.get(uid)
            if run and not self._batch_send_ready(iid, run):
                return False
        elif reason == "item.retry25":
            prompt = self._use_prompts.get(uid)
            if text != "使用 25" or (prompt and prompt.done()):
                return False
            iid = "25"
        else:
            return pending is None
        return (pending is not None and pending[:3] == (iid, group, self.game_bot)
                and uid in self._using and not pending[-1].done()
                and self.group_a == group and self.enabled and self.item_use_enabled and not self.dry_run
                and self._state.get("phase") != PHASE_WAIT_BITE
                and self._item_mode(iid) not in ("blocked", "discard")
                and self._item_allowed(iid, confirming=reason == "item.use_confirm") and not self._pause_reason()
                and not self._rare_cleanse_blocks_cast())

    async def _send(self, group_id, text, with_at, label=None, reason=""):
        uid = self._current_uin()
        priority = priority_for(reason, text)
        if (priority >= 2 and (reason.startswith("auto.") or reason.startswith("item."))
                and self._pause_reason()):
            return False
        if priority >= 2 and not self._followup_ready(uid, group_id, text, reason):
            return False
        if priority >= 2 and (self._state.get("giant_wave_cleanse_inflight")
                              and reason not in ("auto.giant_wave_cleanse", "item.cleanse_confirm")):
            return False
        started = time.monotonic()
        cycle = self._state.get("cycle", 0)
        expiry = started + expires_after(priority, self.min_interval)
        entered = None
        async def send():
            nonlocal entered
            entered = time.monotonic()
            if priority in (0,3) and cycle != self._state.get("cycle", 0):
                self._event("debug", "旧轮次排队指令已取消", cycle=cycle)
                return False
            block = self._local_block.set(False)
            token = TICKET.set((uid, priority, expiry, reason, text))
            try:
                return await super(RuntimeMixin, self)._send(group_id, text, with_at, label, reason)
            finally:
                TICKET.reset(token)
                self._local_block.reset(block)
        urgent = reason == "reel.auto.bite"
        if urgent:
            self._state["bite_outcome"] = "queue"
        ok = await self._lanes.setdefault(uid, Lane()).run(getattr(self,"_flow_priority",lambda x:x)(priority), expiry-time.monotonic(), send)
        if urgent:
            now = time.monotonic()
            clock = RECEIVED.get()
            stamp = self._rare_time(INCOMING.get())
            fields = dict(queue_ms=round(((entered or now)-started)*1000), send_ms=round((now-started)*1000), cycle=cycle)
            if clock:
                fields["local_ms"] = round((now-clock[1])*1000)
                if stamp and 0 <= clock[0]-stamp <= 600:
                    fields["source_age_ms"] = round((clock[0]-stamp)*1000)
                    fields["total_est_ms"] = fields["source_age_ms"]+fields["local_ms"]
            outcome = "sent" if ok else self._state.get("bite_outcome","queue")
            if outcome == "queue":
                outcome = "blocked" if entered else "queue_timeout"
            if cycle == self._state.get("cycle",0):
                self._state["bite_trace"] = dict(fields, outcome=outcome)
            if "local_ms" in fields:
                diagnostics.observe("reel", fields["local_ms"])
            self._log_event("[收竿] 咬钩发送计时",evt="reel.timing",outcome=outcome,**fields)
        elif ok and text in ("钓鱼记录","背包") and self._get("cloud_mode",False):
            from . import ocr
            ocr.prewarm()
        if not ok and time.monotonic() >= expiry:
            self._event("error", "发送队列超时", priority=priority, cycle=cycle)
        return ok

    async def _plugin_send_group(self,uid,group,content,allowed):
        async def submit():
            if (not allowed() or not self.enabled or self.dry_run or not self._profit_ready(group)
                    or uid in self._receipts or uid in self._bite_sending or uid in self._reeling
                    or self._pending_charm()):
                return False
            hub=self.hubs.get(uid)
            if not hub or (getattr(hub,"_connections",{}) and uid not in hub._connections):
                return False
            if content and content[0].get("type")=="node":
                resp=await hub.send_action("send_group_forward_msg",{"group_id":int(group),"messages":content},self_id=uid,wait_ack=False)
                ok=bool(resp and resp.get("status")=="ok")
            else:
                ok=await hub.send_group_msg(group,content,self_id=uid)
            if ok:
                self._state["last_send_ts"]=time.time()
            return ok
        return await self._lanes.setdefault(uid,Lane()).run(getattr(self,"_flow_priority",lambda x:x)(5),10,submit)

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
            self._local_block.set(True)
            if self._qq_online.get(uid) is False:
                return False
            if self._state.get("pause_after_reel") and (reason.startswith("cast.") or text.startswith("抛竿")):
                return False
            host = getattr(self,"plugins",None)
            if (reason in ("cast.auto.cast","pond") and host and hasattr(host,"hold_cast")
                    and (str(group_id) != str(self.group_b) or host.hold_cast(uid))):
                return False
            manual = priority == 3 and self._console_cast(reason, text)
            if priority == 3 and (uid in self._potion_batches or uid in self._using
                                  or self._shade_hold_active(uid, group_id=None if manual else group_id)):
                return False
            if (uid != self._current_uin() or time.monotonic() > expiry or not self.enabled
                    or (reason == "query.bag.page" and not self.bag_auto_page)
                    or self.dry_run or (priority >= 2 and not self._followup_ready(uid, group_id, text, reason))
                    or (reason == "plugin.reply" and not self._profit_ready(group_id))
                    or (priority == 3 and self._rare_cleanse_blocks_cast())
                    or (priority == 3 and not manual and (
                        self._pause_reason() or self._offering_hold_active(self.group_b)
                        or self._offering_hold_active(self.group_a)))
                    or (priority >= 2 and not manual and group_id == self.group_b
                        and self._state.get("phase") == PHASE_WAIT_BITE)
                    or ("渎神" in text and priority == 3 and not self._can_pay_blasphemy())):
                self._event("debug", "已拦截过期或失效指令", priority=priority)
                return False
            if priority >= 2 and (uid in self._bite_sending or uid in self._reeling):
                self._event("debug", "收竿优先，取消低优先级发送")
                return False
            if priority >= 2 and (self._pending_charm() and reason not in ("item.discard_charm", "item.discard")
                                  or self._state.get("giant_wave_cleanse_inflight")
                                  and reason not in ("auto.giant_wave_cleanse", "item.cleanse_confirm")):
                return False
            if reason in ("reel.auto.timeout", "reel.auto.cast_ack", "reel.auto.bite"):
                s = self._state
                if ((reason != "reel.auto.bite" and s.get("phase") != PHASE_WAIT_BITE) or
                        (s.get("last_reel_ts") or 0) >= (s.get("last_cast_ts") or 0) > 0 or
                        (reason == "reel.auto.cast_ack" and
                         (s.get("cast_started_ts") or 0) >= (s.get("last_cast_ts") or 0) > 0)):
                    self._event("debug", "取消过期收竿")
                    return False
            if reason == "auto.wave_check" and not self._wave_before_send(uid):
                return False
            if reason == "auto.giant_wave_cleanse" and (
                    not self._state.get("giant_wave_cleanse_inflight")
                    or (self._state.get("rare_effect_layers") or 0) <= 3
                    or not parser.item_held_count(self._state.get("items"), 104)
                    or not self._item_allowed("104")):
                return False
            if reason == "auto.giant_wave_cleanse":
                self._cleanse_prompts[uid] = (group_id, self.game_bot, self._state.get("giant_wave_cleanse_sent_ts"), False)
            if reason == "item.bait" and any(self._missing_item_mode(k) for k in text.split()[1:]):
                return False
            if reason == "item.bait" and self._item_extension() is not None:
                if any(not self._item_allowed(key) for key in text.split()[1:]):
                    return False
            if reason == "item.use":
                iid = text.split()[-1]
                run = self._potion_batches.get(uid)
                if run and not self._batch_send_ready(iid, run):
                    return False
                if self.group_a != group_id or not self._item_allowed(iid):
                    return False
                stock = self._potion_stock(iid)
                if stock is not None:
                    self._log_event(f"[体力药] 发送前 ID{iid} 库存 {stock[0]}，保留 {stock[1]}")
                self._receipts[uid] = (iid, group_id, self.game_bot, time.time(),
                                       asyncio.get_running_loop().create_future())
                self._use_prompts[uid] = asyncio.get_running_loop().create_future()
            self._local_block.set(False)
        return await super()._send_chain(group_id, chain, *args, **kwargs)

    def _use_prompt(self, event, uid, group, name):
        if not re.fullmatch(
                r"(?:\[@[^\]\r\n]*\]\(mqqapi://markdown/mention\?[^)\s]+\)\s*|@" + re.escape(uid) + r"\s+)?"
                r"确认使用「" + re.escape(name) + r"」吗[？?]\s*[（(]回复「是」确认[）)]",
                (event.message_str or "").strip()):
            return False
        mid = str(getattr(event.message_obj, "message_id", "") or "")
        key = (uid, group, mid)
        if mid in ("", "0", "-1") or key in self._receipt_ids:
            return False
        self._receipt_ids.append(key)
        return True

    async def _confirm_cleanse(self, event, uid):
        group, bot, sent, answered = self._cleanse_prompts[uid]
        stamp = self._rare_time(event)
        if (answered or not sent or not stamp or stamp < int(sent) or stamp > time.time() + 5
                or str(event.get_group_id()) != group or str(event.get_sender_id()) != bot
                or str(event.get_self_id()) != uid or self._all_mentioned(event) != [uid]
                or not self._state.get("giant_wave_cleanse_inflight")
                or not self._use_prompt(event, uid, group, item_catalog.name_of(104))):
            return
        self._cleanse_prompts[uid] = (group, bot, sent, True)
        await self._send(group, "是", True, reason="item.cleanse_confirm")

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
        if not name:
            return
        prompt = self._use_prompts.get(uid)
        if prompt is not None and self._use_prompt(event, uid, group, name):
            if not prompt.done():
                prompt.set_result(True)
            return
        missing = parser.item_missing(text, name)
        generic = re.fullmatch(r"(?:正在钓鱼中?[,，。 ]*)?(?:暂时)?(?:无法|不能|不可)使用道具[。！!~ ]*", text.strip())
        if name not in text and not generic:
            return
        failed = bool(generic or missing or parser.item_use_failed(text)
                      or re.search(r"请.*再使用|收竿后.*使用|请勿|禁止使用|未使用|未成功|并没有使用", text))
        if failed:
            self._log_event(f"[道具] ID{iid} " + ("背包缺货" if missing else "游戏拒绝使用"))
        if not failed and not re.search(r'(?:成功使用了?|使用了|使用成功)\s*[「『“"]?'+re.escape(name)+r'(?![\w])', text):
            return
        mid = str(getattr(event.message_obj, "message_id", "") or "")
        if mid and mid not in ("0", "-1"):
            key = (uid, group, mid)
            if key in self._receipt_ids:
                return
            self._receipt_ids.append(key)
        elif uid in self._potion_batches:
            self._potion_batches[uid]["ambiguous_receipt"] = True
        self._receipt_delay(start)
        self._event("error" if failed else "run", "道具被拒绝" if failed else "道具已确认", item=int(iid))
        if not failed and item_catalog.action(iid) == "restore_stamina":
            self._state["potion_receipt_ts"] = max(stamp, self._state.get("potion_receipt_ts", 0))
        future.set_result(not failed)

    async def cmd_use(self, item_id):
        uid = self._current_uin()
        if (uid in self._using or uid in self._receipts or not self._item_allowed(item_id)
                or self._pause_reason() or self._rare_cleanse_blocks_cast()):
            self._event("debug", "道具受限或等待回执")
            return False
        self._using.add(uid)
        try:
            snapshot = self._potion_context() if str(item_id) == "48" else None
            if not await super().cmd_use(item_id):
                return False
            pending = self._receipts.get(uid)
            if self.dry_run or not pending:
                return self.dry_run
            if (uid in self._potion_batches or self._potion_stock(item_id) is not None
                    or self.stamina_batch_enable and item_catalog.action(item_id) == "restore_stamina"):
                # 指令已发，回执迟到或超时时也不能在同一竿补发另一瓶。
                self._state["potion_sent_cast"] = self._state.get("last_cast_ts") or 0
                self._save_state()
            release = RELEASE.get()
            if release:
                release.set()
            timed_out = False
            try:
                timeout = item_timeout(self._state)
                future = pending[-1]
                prompt = self._use_prompts[uid]
                deadline = time.monotonic() + timeout
                if pending[0] == "25":
                    # A confirmation prompt also proves the first command arrived.
                    await asyncio.wait({future, prompt}, timeout=7, return_when=asyncio.FIRST_COMPLETED)
                    if self._followup_ready(uid, pending[1], "使用 25", "item.retry25"):
                        self._event("run", "残页等待 7 秒未确认，准备补发一次", item=25)
                        if await self._send(pending[1], "使用 25", True, reason="item.retry25"):
                            self._event("run", "残页已补发，继续等待回执", item=25)
                if not future.done() and not prompt.done():
                    await asyncio.wait({future, prompt}, timeout=deadline - time.monotonic(),
                                       return_when=asyncio.FIRST_COMPLETED)
                if prompt.done() and not future.done():
                    # Stay in the original batch task. Only the final receipt consumes stock.
                    await self._send(pending[1], "是", True, reason="item.use_confirm")
                ok = await asyncio.wait_for(future, deadline - time.monotonic())
            except asyncio.TimeoutError:
                timed_out = True
                self._fault("道具回执超时")
                ok = False
            self.__dict__.setdefault('_last_receipt', {})[uid] = dict(item=str(item_id), ts=time.time(),
                                           result="ok" if ok else "timeout" if timed_out else "rejected")
            diagnostics.record(self, uid, "道具回执超时" if timed_out else
                               "道具确认成功" if ok else "道具被拒绝", item=str(item_id))
            self._last_use_failed = not ok
            self._mark_usage(item_id, ok)
            if "on_item_result" in getattr(getattr(self,"plugins",None),"subs",{}):
                self.plugins.emit("on_item_result",uid,action="use",item=str(item_id),ok=bool(ok),
                                  result=self._last_receipt[uid]["result"])
            self._item_history(item_id, "使用成功" if ok else "使用未确认" if timed_out else "使用被拒绝")
            if ok:
                self._state["inventory_event_ts"] = time.time()
            self._save_state()
            if ok and str(item_id) == "48" and not self.dry_run:
                if self._potion_context()[:4] == snapshot[:4]:
                    if self._potion_context() == snapshot:
                        self._item_hook("arm_twin")
                    else:
                        from . import managed_items
                        if self._item_extension() is managed_items:
                            self._item_hook("arm_twin", False)
            if not ok:
                self._log_event(f"[道具] {item_id} 未确认成功，保留库存并暂停重试 120 秒")
            return ok
        finally:
            self._receipts.pop(uid, None)
            self._use_prompts.pop(uid, None)
            self._using.discard(uid)

    def _get(self, key, default):
        if key == "cloud_mode":
            # Legacy records adapters check free memory between ensure_available
            # and recognize. Only the calling task delegates that check to OCR.
            from .ocr import memory_gate
            gate = memory_gate.get()
            if (gate and hasattr(gate, "options") and not gate.started
                    and gate.owner is asyncio.current_task()):
                return False
        return super()._get(key, default)

    async def _handle_image(self, comp, expect=None, event=None):
        # MessagesMixin clears expect before it hands us the image. Hold the
        # refresh stage until the download and OCR finish on desktop too.
        uid = self._current_uin()
        active = self.__dict__.setdefault("_reading_snapshots", set())
        if uid in active:
            return
        active.add(uid)
        try:
            return await self._read_snapshot(comp, expect, event)
        finally:
            active.discard(uid)

    async def _process_refresh_chain(self):
        state = self._state
        stage = state.get("refresh_stage")
        if stage and time.time() - float(state.get("refresh_ts") or 0) <= 600:
            if self._current_uin() in getattr(self, "_reading_snapshots", ()):
                return True
            if self._expect == stage and int(state.get("refresh_attempts") or 0) >= 3:
                field = "record_ask_ts" if stage == "record" else "bag_asked_ts"
                if time.time() - float(state.get(field) or 0) < 300:
                    return True
        return await super()._process_refresh_chain()

    async def _read_snapshot(self, comp, expect, event):
        # The platform adapter has already saved the file when it enters the OCR gate.
        from . import ocr
        release = RELEASE.get()
        if not self._get("cloud_mode", False):
            return await super()._handle_image(comp, expect, event=event)
        try:
            from .cloud_guard import available_mb
            limit = max(32, int(self._get("cloud_min_free_mb",120) or 120))
        except (ImportError, TypeError, ValueError):
            return await super()._handle_image(comp, expect, event=event)
        uid = self._current_uin()
        if uid in self._processing_images:
            self._event("debug", "同账号图片处理中")
            return
        self._processing_images.add(uid)
        if release:
            release.set()
        state = self._state
        request_key = "bag_asked_ts" if expect == "bag" else "record_ask_ts"
        stamp = state.get(request_key)
        deadline = time.monotonic()+90
        waited = False

        def validate():
            if (state.get(request_key) != stamp or not self.enabled
                    or time.monotonic() >= deadline):
                raise ocr.DeferredImage

        async def gate():
            nonlocal waited
            while True:
                validate()
                free = available_mb()
                commit = ocr.commit_free_mb()
                if commit is None or commit >= 512:
                    if free >= limit:
                        return
                    if (waited and limit == 120 and 64 <= free < limit
                            and commit is not None and commit >= 1024
                            and ocr._OCR_THREADS == ocr._OCR_PARALLEL == 1):
                        self._event("run", f"OCR 单线程低内存识别，可用 {free} MiB")
                        return
                if not waited:
                    self._event("run", "低内存，保留原图等待")
                    waited = True
                await asyncio.sleep(3)

        gate.priority = 1 if state.get("refresh_reason") in ("shortage","starhole_items","stamina_item") else 2 if expect == "bag" else 3
        gate.timing = {}
        host = getattr(self, "plugins", None)
        # Only scheduled image requests can use the compact field selection.
        if (self._get("ocr_record_compact", True) and expect == "record"
                and state.get("refresh_stage") == expect
                and state.get("refresh_reason") in ("shortage","starhole_items","items","stamina_item",
                                                    "cast_cycle","rotate_cycle","harvest","bait")
                and not (host and ("on_ocr" in host.subs or getattr(host,"scan_window",False)))):
            gate.snapshot = expect
        gate.validate = validate
        gate.started = False
        gate.owner = asyncio.current_task()
        token = ocr.memory_gate.set(gate)
        try:
            await super()._handle_image(comp, expect, event=event)
        except ocr.DeferredImage:
            self._event("error", "图片等待超时或请求已过期")
        finally:
            diagnostics.record(self, uid, "识别结束" if gate.started else "图片处理结束",
                               **{k:v for k,v in gate.timing.items() if k in ("queue_ms","model_ms","infer_ms")})
            ocr.memory_gate.reset(token)
            self._processing_images.discard(uid)

    def _start_refresh_chain(self, reason, key=""):
        if self.rotate_like() and reason in ("harvest_cd","items","bait"):
            # 周期补充不能抢在已配置的丰收周期之前。
            return False
        ok = super()._start_refresh_chain(reason, key)
        if ok and reason in ("items", "stamina_item", "bait"):
            s = self._state
            age = time.time()-float(s.get("last_record_ts") or 0)
            if (0 <= age <= 90 and s.get("stamina") is not None and
                    float(s.get("last_cast_ts") or 0) < float(s.get("accepted_record_ts") or 0)
                    and not self._expect):
                s["refresh_stage"] = "bag"
                self._save_state()
                self._log_event("[刷新链] 复用近期记录，只查背包", evt="refresh.reuse")
        return ok

    def _claim_event(self, key, ttl=5.0, self_id="", mid=""):
        event = INCOMING.get()
        if event and key.startswith(("msg:", "bite:", "broadcast_bite:")):
            text = event.message_str or ""
            if str(event.get_sender_id()) == self.game_bot and self._router.kind(text):
                target = self._current_uin()
                if not self._router.valid_cycle(event, target):
                    self._event("debug", "忽略过期钓鱼消息")
                    return False
                if not key.startswith("broadcast_bite:"):
                    key += f":cycle={self._state.get('cycle',0)}"
        accepted = super()._claim_event(key,ttl=ttl,self_id=self_id,mid=mid)
        if accepted and event and key.startswith("msg:") and str(event.get_sender_id()) == self.game_bot:
            from . import parser
            text = event.message_str or ""
            if (parser.is_cast_notice(text) and str(event.get_group_id()) in (self.group_a,self.group_b)
                    and set(self._all_mentioned(event)) == {self._current_uin()}
                    and self._state.get("phase") == PHASE_WAIT_BITE
                    and self._rare_time(event)+1 >= float(self._state.get("last_cast_ts") or 0)):
                import re
                pair = re.search(r"(?:当前|剩余)?体力[^0-9]{0,6}([0-9]+)\s*[/／]\s*([0-9]+)", text)
                cap = re.search(r"(?:体力上限|最大体力)\s*[:：]?\s*([0-9]+)", text)
                if pair and (self._expect == "bag" or "／" in pair[0]):
                    self._mark_stamina(int(pair[1]), int(pair[2]), source="chat")
                elif not pair and cap and 10 <= int(cap[1]) <= 999:
                    self._state["stamina_max"] = int(cap[1])
                    self._save_state()
        return accepted

    async def on_group_message(self, event):
        token = self._UIN.set(str(event.get_self_id() or ""))
        try:
            plugins=getattr(self,"plugins",None)
            if plugins and ("on_image" in plugins.subs or "on_ocr" in plugins.subs or plugins.scan_window):
                try:
                    plugins.capture(event)
                except Exception as exc:
                    plugins.note("core","图片事件跳过 "+type(exc).__name__)
            if self._router.admit(event):
                return await self._dispatch_received(event)
        finally:
            self._UIN.reset(token)

    async def _dispatch_received(self, event):
        clock = RECEIVED.set((time.time(), time.monotonic()))
        mark = INCOMING.set(event)
        try:
            return await self._process_received(event)
        finally:
            INCOMING.reset(mark)
            RECEIVED.reset(clock)

    async def _process_received(self, event):
        # Release serial adapters while processing images or waiting for game receipts.
        uid = str(event.get_self_id() or "")
        plugins = getattr(self, "plugins", None)
        if plugins and (getattr(plugins,"needs_messages",False) or plugins.subs.keys() & {"on_message","on_catch","on_event","on_trigger","on_receipt"}):
            self._plugin_message(uid, event)
        # 归元和忘机的原生规则与旧插件共用回执，按被 @ 账号的接管权限分发。
        if "双生" in (event.message_str or "") and getattr(plugins, "item_sources", None):
            targets = self._all_mentioned(event)
            if len(targets) == 1 and targets[0] in self._all_uins():
                token = self._UIN.set(targets[0])
                try:
                    if self._item_hook("twin_reply", event, str(event.get_group_id()),
                                       str(event.get_sender_id()), self._message_full_text(event) or event.message_str):
                        return
                finally:
                    self._UIN.reset(token)
        if uid in self._cleanse_prompts and "确认使用" in (event.message_str or ""):
            token = self._UIN.set(uid)
            try:
                await self._confirm_cleanse(event, uid)
            finally:
                self._UIN.reset(token)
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


    def _recover_closed_cycle(self, uid):
        s = self._state
        cast = float(s.get("last_cast_ts") or 0)
        reel = float(s.get("last_reel_ts") or 0)
        now = time.time()
        if (s.get("phase") != PHASE_WAIT_BITE or not 0 < cast < reel <= now
                or now-cast <= self._bite_deadline(300) or now-reel < 5
                or not self.group_b or s.get("last_cast_group") != self.group_b
                or s.get("last_reel_group") != self.group_b or uid in self._reeling
                or uid in self._bite_sending or s.get("giant_wave_cleanse_inflight")):
            return False
        s.update(phase=PHASE_COOLDOWN, cast_pending=True,
                 next_cast_at=max(now+self.cast_interval, s.get("next_cast_at") or 0))
        s.pop("reel_retry_at", None)
        self._event("run","已收竿，解除过期等待",cycle=s.get("cycle",0))
        self._save_state(force=True)
        return True

    async def _account_tick(self, uid, refresh_only=False):
        token = self._UIN.set(uid)
        try:
            if controls.finish_pause(self, uid):
                return
            hub = self.hubs.get(uid)
            if hub and hasattr(hub, "status"):
                if self._qq_online.get(uid) is False or not hub.status().get("connected"):
                    if uid not in self._offline:
                        self._offline.add(uid)
                        self._event("error", "协议断开，等待重连")
                    return
                if uid in self._offline:
                    self._offline.remove(uid)
                    self._event("run", "协议已重连，恢复调度")
            if (uid in self._processing_images and self._state.get("phase") != PHASE_WAIT_BITE
                    and not self._state.get("giant_wave_cleanse_inflight")):
                return
            if self.enabled and not self.dry_run and self._recover_closed_cycle(uid):
                return
            _, retry = self._tick_errors.get(uid, (0, 0))
            if (retry > time.monotonic() and self._state.get("phase") != PHASE_WAIT_BITE
                    and not self._state.get("giant_wave_cleanse_inflight")):
                return
            if not self.enabled or self._managed_pause() or (
                    (uid in self._using or uid in self._potion_batches) and self._state.get("phase") != PHASE_WAIT_BITE):
                return
            if refresh_only:
                updater = getattr(self, "cloud_updater", None)
                if (updater and updater.draining) or uid in self._receipts:
                    return
                if (self._state.get("refresh_stage") and not self._expect and not self.dry_run
                        and self._state.get("phase") != PHASE_WAIT_BITE and not self._pause_reason()
                        and not self._state.get("giant_wave_cleanse_inflight")
                        and not self._shade_hold_active(group_id=self.group_a)):
                    await self._process_refresh_chain()
                return
            if self._state.get("giant_wave_cleanse_inflight") and self._state.get("phase") != PHASE_WAIT_BITE:
                await self._send_rare_effect_cleanse()
                return
            if self._state.get("phase") != PHASE_WAIT_BITE:
                await self._retry_pending_queries()
                engine = getattr(getattr(self, "plugins", None), "engine", None)
                if (engine and getattr(engine, "snapshots", None) and not self._shade_hold_active(group_id=self.group_a)
                        and await engine.dispatch_snapshot(uid)):
                    return
            await self._tick_one()
            if self._tick_errors.pop(uid, None):
                self._event("run", "账号调度恢复")
        except Exception:
            count = min(7, self._tick_errors.get(uid, (0,0))[0]+1)
            delay = min(300, 5*2**(count-1))
            self._tick_errors[uid] = (count, time.monotonic()+delay)
            self._fault("账号调度异常")
            logger.exception("账号调度异常")
        finally:
            self._UIN.reset(token)

    def _log_event(self, text, evt=None, **fields):
        if evt=="send.ok" and str(fields.get("content","")).startswith("抛竿"):
            self._state.pop("bite_trace",None)
            self._state.pop("bite_outcome",None)
        if evt in ("send.block","send.fail","send.dry") and fields.get("caller")=="reel.auto.bite":
            self._state["bite_outcome"]="blocked" if evt!="send.fail" or self._local_block.get() else "send_failed"
        if isinstance(text,str) and text.startswith("[空竿]") and not evt:
            trace=self._state.get("bite_trace") or {}
            event=INCOMING.get()
            content=str(getattr(getattr(event,"message_obj",None),"raw_message","") or "")
            evt="reel.miss"
            signal = trace.get("outcome","not_observed")
            if signal == "sent":
                if trace.get("source_age_ms",0) >= 2000:
                    signal = "late_event"
                elif trace.get("queue_ms",0) >= 500:
                    signal = "queued"
                elif trace.get("send_ms",0) >= 500:
                    signal = "slow_send"
            fields.update(signal=signal, queue_ms=trace.get("queue_ms"),send_ms=trace.get("send_ms"),
                          local_ms=trace.get("local_ms"),source_age_ms=trace.get("source_age_ms"),
                          cycle=self._state.get("cycle",0),
                          game_hint="脱钩" if "脱钩" in content else "空竿" if "空竿" in content else "未明确")
        if evt == "send.fail" and self._local_block.get():
            self._event("debug", "本地校验取消发送")
            return super()._log_event("[拦截] 指令失效，未交给协议端", "send.block",
                                      caller=fields.get("caller",""), reason="local_guard")
        if evt in ("cast.ack_timeout", "send.fail", "offer.send_fail"):
            self._fault("抛竿回执超时" if evt == "cast.ack_timeout" else "发送失败")
        elif evt == "wave.change":
            self._event("run", "巨浪层数变化", layers=fields["layers"])
        elif evt == "rare.sent":
            self._event("run", "管理员私聊发送成功", images=fields.get("images", 0))
        elif evt == "send.ok":
            if str(fields.get("content","")).startswith("抛竿"):
                self._state["cycle"] = self._state.get("cycle",0)+1
            self._event("run", "指令已发出", cycle=self._state.get("cycle",0), action=str(fields.get("caller", "")).split(".")[0]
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
        if evt:
            details = {k: v for k,v in fields.items() if k in
                       ("queue_ms","send_ms","local_ms","cost","gate","required","stamina")
                       and type(v) in (int,float)}
            label = str(evt)[:48]
            if evt == "item.discard_skip":
                label = text[:100]
            if evt.startswith("send."):
                action = str(fields.get("caller", "")).split(".")[0]
                if action in ("cast","reel","query","item","auto","manual"):
                    label += "."+action
            diagnostics.record(self, self._current_uin(), label, **details)
        elif text.startswith(("[背包]", "[体力药]", "[丢弃]", "[收竿]", "[抛竿]", "[决策]", "[钓鱼记录]")):
            diagnostics.record(self, self._current_uin(), text[:100])
        return super()._log_event(text, evt, **fields)

    def _runtime_status(self):
        result = {}
        for uid in self._all_uins():
            if not uid.isdigit():
                continue
            s = self._accounts.get(uid, {})
            lane = self._lanes.get(uid)
            bucket = get_daily_stats().today(uid)
            token = self._UIN.set(uid)
            try:
                rotation = self.rotate_like() and self.rotate_record_every > 0
                every = self.rotate_record_every if rotation else self.refresh_every_casts
                count = int(s.get("rotate_harvests_since_record" if rotation else "casts_since_refresh") or 0)
            finally:
                self._UIN.reset(token)
            result[uid] = dict(refresh=dict(unit="丰收" if rotation else "竿", count=count, every=every,
                                             reason=s.get("refresh_reason"), stage=s.get("refresh_stage")),
                               receiver=self._router.status(uid), paused=s.get("pause_reason", ""), errors=s.get("fault_streak", 0),
                               queue=len(lane.waiting) if lane else 0,
                               waiting=("104" if s.get("giant_wave_cleanse_inflight") else
                                        self._receipts[uid][0] if uid in self._receipts else
                                        "护符" if uid in self._charm_requests else ""),
                               rare=s.get("rare_total", 0) if s.get("rare_day") == time.strftime("%Y-%m-%d") else 0,
                               wave=s.get("rare_effect_layers"),
                               cycle=s.get("cycle", 0), samples=len(s.get("bite_samples", [])),
                               retry_seconds=max(0,round(self._tick_errors.get(uid,(0,0))[1]-time.monotonic())),
                               deliveries=[dict(ts=b["ts"], missing=b.get("missing",0),
                                                pending=sorted(b["pending"]), delivered=sorted(b.get("delivered",())))
                                           for b in self._rare_cache.get(uid, ())],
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
        period = request.query.get("days","1")
        if period not in ("1","7","30"):
            raise web.HTTPBadRequest(text="支持 1、7、30 天")
        accounts = {uid for uid in self._all_uins() if uid.isdigit()}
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
                    self._tick_errors.pop(uid, None)
                    self._accounts[uid].update(fault_streak=0, pause_reason="")
                    self._save_state(force=True)
                elif body.get("action") == "retry_images" and uid in accounts:
                    self._prune_rare()
                    admins = self._global_admin_ids() | self._admin_qq_for(uid)
                    batch = next((b for b in self._rare_cache.get(uid, ()) if b["pending"] & admins), None)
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
        reports = {uid:self._report(uid,int(period)) for uid in current} if period!="1" else {}
        totals = {key: sum(row[key] or 0 for row in current.values())
                  for key in ("casts", "income", "rare", "pending_admins")}
        totals["measured"] = sum(row["income"] is not None for row in current.values())
        resources = dict(ocr_stats=dict(ocr.metrics), joined=sum(int(v.get("queries_joined") or 0) for v in self._accounts.values()), image_handlers=len(self._processing_images), jobs=len(self._jobs), ocr_tasks=len(ocr._INFLIGHT), ocr_cache=len(ocr._CACHE),
                         image_bytes=sum(len(f) for batches in self._rare_cache.values()
                                         for b in batches for f in b["files"]))
        return web.json_response(dict(discard_batch_max=self._get("item_discard_batch_max",20), defaults=DEFAULTS, accounts=current, totals=totals, resources=resources, reports=reports,
                                      managed_items=[u for u in accounts if self.plugins.managed_source(u)],
                                      catalog={str(i): row[0] for i, row in item_catalog.CATALOG.items()},
                                      rules={k:v for k,v in rules.items() if k in accounts or k=="*"},
                                      events=sorted(self._events, key=lambda e: e["ts"])), headers={"Cache-Control":"no-store"})

    def _bind_runtime(self, app):
        async def diagnose(request):
            return await diagnostics.endpoint(self, request)
        async def profile(request):
            from .flow8 import ocr_profile
            return await ocr_profile.endpoint(self, request)
        app.router.add_get("/api/ocr-profile", profile)
        app.router.add_post("/api/ocr-profile", profile)
        app.router.add_get("/api/diagnostics", diagnose)
        app.router.add_get("/api/automation", self._runtime_api)
        app.router.add_get("/api/plugins", self.plugins.api)
        app.router.add_post("/api/plugins", self.plugins.api)
        app.router.add_post("/api/automation", self._runtime_api)
