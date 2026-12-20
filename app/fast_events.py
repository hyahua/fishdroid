"""Priority dispatch for existing OneBot transports, including retained local adapters."""
from __future__ import annotations

import asyncio
import logging
import os
import time
import uuid

from .components import Image
from .event import OneBotEvent
from .logutil import logger
from .onebot import OneBotHub
from .receiver_527 import Receiver


class _DropFilter(logging.Filter):
    """msg.recv already includes whitelisted=0 and the original message ID."""

    def filter(self, record):
        return not (record.levelno == logging.DEBUG and isinstance(record.args, tuple)
                    and record.msg == "[fishing] evt=%s%s" and len(record.args) == 2
                    and record.args[0] == "msg.drop"
                    and "reason=not_whitelisted" in str(record.args[1]).split())


def compact_debug():
    for handler in logger.handlers:
        if (isinstance(handler, logging.FileHandler)
                and os.path.basename(handler.baseFilename) == "backend.log"
                and not any(isinstance(f, _DropFilter) for f in handler.filters)):
            handler.addFilter(_DropFilter())


class EventQueue(asyncio.Queue):
    """Keep game signals ordered while a normal handler waits for I/O."""

    def __init__(self, plugin, hub, capacity):
        super().__init__(maxsize=capacity)
        self.plugin = plugin
        self.hub = hub
        self.signals = asyncio.Queue(maxsize=64)
        self.overflow = False

    def is_signal(self, payload):
        if payload.get("message_type") != "group":
            return False
        uid = self.hub.uin
        if not uid or str(payload.get("self_id") or uid) != uid:
            return False
        sender = str(payload.get("user_id") or (payload.get("sender") or {}).get("user_id") or "")
        if not sender or sender != str(self.plugin._acc_get_for(uid, "game_bot_qq", "")).strip():
            return False
        event = OneBotEvent(payload)
        if any(isinstance(part, Image) for part in event.get_messages()):
            return False
        return Receiver.kind(event.message_str) in ("start", "bite", "state")

    def put_nowait(self, payload):
        try:
            priority = self.is_signal(payload)
        except (ValueError, TypeError, AttributeError, KeyError, IndexError):
            priority = False
        if priority and not self.overflow:
            try:
                self.signals.put_nowait((time.monotonic(), payload))
                return
            except asyncio.QueueFull:
                self.overflow = True
                logger.warning("[onebot] evt=signal.full fallback=normal")
        super().put_nowait(payload)

    async def get(self):
        if not self.signals.empty():
            await asyncio.sleep(0)
        payload = await super().get()
        if self.overflow:
            await self.signals.join()
            if self.empty():
                self.overflow = False
        return payload

    async def process(self):
        while True:
            queued, payload = await self.signals.get()
            try:
                delay = time.monotonic() - queued
                if delay > 1:
                    logger.warning("[onebot] evt=signal.delay seconds=%.3f depth=%d",
                                   delay, self.signals.qsize())
                # Original callback still validates the owner, group, round and deduplication.
                if self.hub.on_event is not None:
                    await self.hub.on_event(payload)
            except Exception as exc:
                logger.error("[onebot] evt=signal.error type=%s", type(exc).__name__)
            finally:
                self.signals.task_done()


async def _consume(worker, conn):
    task = asyncio.create_task(conn.queue.process())
    try:
        await worker(conn)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


class Actions:
    LOOKUPS = {"get_group_list", "get_group_info", "get_group_member_list", "get_group_member_info"}

    def __init__(self, plugin, hub):
        self.plugin = plugin
        self.hub = hub
        self.original = hub.send_action
        self.retry = {}
        self.refresh_at = time.monotonic() + 21600

    def busy(self):
        p, uid = self.plugin, self.hub.uin
        st = p._accounts.get(uid, {})
        return (st.get("phase") == "wait_bite" or st.get("cast_pending")
                or uid in p._bite_sending or uid in p._reeling or uid in p._receipts)

    def group_cache(self):
        uid = self.hub.uin
        st = self.plugin._accounts.get(uid, {})
        names = st.get("group_names") or {}
        groups = {str(self.plugin._acc_get_for(uid, key, "") or "") for key in ("group_a", "group_b")}
        groups.update(str(g) for g in st.get("fishing_groups") or [])
        groups.discard("")
        if groups and all(names.get(g) for g in groups):
            return {"status": "ok", "retcode": 0, "data": [
                {"group_id": g, "group_name": names[g]} for g in groups]}

    async def __call__(self, action, params, *, self_id=None, timeout=15.0, wait_ack=True):
        lookup = action in self.LOOKUPS and not params.get("no_cache")
        if lookup:
            if action == "get_group_list" and not params and timeout == 5 and time.monotonic() < self.refresh_at:
                result = self.group_cache()
                if result:
                    return result
            if self.busy() or self.retry.get(action, 0) > time.monotonic():
                return None
        conn = self.hub._pick(self_id)
        if not wait_ack or conn is None:
            result = await self.original(action, params, self_id=self_id, timeout=timeout, wait_ack=wait_ack)
        else:
            # A fast local ACK can arrive before send_json returns.
            echo = uuid.uuid4().hex
            fut = asyncio.get_running_loop().create_future()
            conn.pending[echo] = fut
            try:
                await conn.ws.send_json(dict(action=action, params=params, echo=echo))
                result = await asyncio.wait_for(fut, timeout)
            except asyncio.TimeoutError:
                logger.warning("[onebot] action %s 超时（%.1fs）", action, timeout)
                result = None
            except Exception as exc:
                logger.warning("[onebot] action %s 失败 %s", action, type(exc).__name__)
                result = None
            finally:
                conn.pending.pop(echo, None)
                if not fut.done():
                    fut.cancel()
        if lookup:
            if not result or result.get("status") != "ok":
                self.retry[action] = time.monotonic() + 120
            elif action == "get_group_list" and result.get("data"):
                self.refresh_at = time.monotonic() + 21600
        return result


def bind(plugin, hub):
    if not isinstance(hub, OneBotHub) or getattr(hub, "_fast_events", False):
        return
    if callable(getattr(hub, "_fishing_signal", None)):
        # Already has its own priority worker.
        hub.fishing = plugin
        return
    original = hub._event_worker

    def worker(conn):
        # Called synchronously when the socket is accepted, before the first frame.
        if not conn.queue.empty():
            return original(conn)
        conn.queue = EventQueue(plugin, hub, conn.queue.maxsize)
        return _consume(original, conn)

    hub._event_worker = worker
    if getattr(hub.send_action, "__func__", None) is OneBotHub.send_action:
        hub.send_action = Actions(plugin, hub)
    hub._fast_events = True


class Hubs(dict):
    """The same adapter is used for initial accounts and accounts added from the UI."""

    def __init__(self, plugin, initial):
        super().__init__()
        self.plugin = plugin
        compact_debug()
        for uid, hub in initial.items():
            self[uid] = hub

    def __setitem__(self, key, hub):
        bind(self.plugin, hub)
        super().__setitem__(key, hub)
