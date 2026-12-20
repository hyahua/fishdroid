"""Offline queue and acknowledgement tests against the installed transport."""
import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.main import Hubs
from app.onebot import OneBotHub, _Connection
from test_runtime import A, B, BOT, G


def packet(text, **fields):
    return dict(post_type="message", message_type="group", user_id=BOT, self_id=A,
                group_id=G, message=text) | fields


class PriorityTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.state = {"phase": "wait_bite"}
        self.p = SimpleNamespace(
            _accounts={A: self.state}, _bite_sending=set(), _receipts={}, _reeling=set(),
            _acc_get_for=lambda uid, k, default: {"game_bot_qq": BOT, "group_a": G}.get(k, default))
        self.hub = OneBotHub(uin=A, host="127.0.0.1", port=0, path="/")
        self.hubs = Hubs(self.p, {A: self.hub})
        self.ws = SimpleNamespace(send_json=AsyncMock())
        self.conn = _Connection(self.ws, A)
        self.hub._connections[A] = self.conn
        self.hub.on_event = AsyncMock()
        self.worker = asyncio.create_task(self.hub._event_worker(self.conn))
        self.addAsyncCleanup(self.stop)

    async def stop(self):
        self.worker.cancel()
        await asyncio.gather(self.worker, return_exceptions=True)

    async def deliver(self, payload):
        await self.hub._on_text(self.conn, json.dumps(payload))

    async def test_signal_during_slow_image(self):
        blocked, release = asyncio.Event(), asyncio.Event()
        seen = []

        async def handle(payload):
            if payload["message"] == "slow":
                blocked.set()
                await release.wait()
            seen.append(payload["message"])

        self.hub.on_event = handle
        await self.deliver(packet("slow"))
        await asyncio.wait_for(blocked.wait(), 1)
        for i in range(250):
            await self.deliver(packet(str(i), user_id=B))
        for word in ["开始抛竿...", "上货了，快发力！"]:
            await self.deliver(packet(word))
        await asyncio.wait_for(self.conn.queue.signals.join(), 1)
        self.assertEqual(seen, ["开始抛竿...", "上货了，快发力！"])
        release.set()
        await asyncio.wait_for(self.conn.queue.join(), 2)
        self.assertEqual(seen[2:], ["slow"] + list(map(str, range(250))))

    async def test_no_priority_for_unrelated_events(self):
        q = self.conn.queue
        for word in ("上货了，快发力！", "线绷直了，发力！", "竿身大弯，稳住！", "浮漂沉了，速来！"):
            self.assertTrue(q.is_signal(packet(word)), word)
            for change in (dict(user_id=B), dict(self_id=B), dict(message_type="private")):
                self.assertFalse(q.is_signal(packet(word, **change)))
        self.assertFalse(q.is_signal(packet("使用道具成功")))
        self.assertFalse(q.is_signal(packet([{"type":"image","data":{"file":"example.png"}}])))

    async def test_fast_ack_and_metadata(self):
        sent = []

        async def reply(frame):
            sent.append(frame["action"])
            await self.deliver(dict(status="ok", echo=frame["echo"]))

        self.ws.send_json.side_effect = reply
        self.assertIsNone(await self.hub.send_action("get_group_list", {}))
        result = await self.hub.send_action("send_group_msg", {}, timeout=.1)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(sent, ["send_group_msg"])
        self.assertFalse(self.conn.pending)
        self.state.update(phase="cooldown", group_names={G:"group"})
        res = await self.hub.send_action("get_group_list", {}, timeout=5)
        self.assertEqual(res["data"][0]["group_id"], G)
        self.assertEqual(sent, ["send_group_msg"])
        await self.hub.send_action("get_group_list", {"no_cache": True}, timeout=5)
        self.assertEqual(sent[-1], "get_group_list")

    async def test_timeout_cleanup_and_backoff(self):
        self.state["phase"] = "cooldown"
        for _ in range(2):
            await self.hub.send_action("get_group_info", {}, timeout=.01)
        self.assertFalse(self.conn.pending)
        self.ws.send_json.assert_awaited_once()
        await self.hub.send_action("send_group_msg", {}, wait_ack=False)
        self.assertEqual(self.ws.send_json.await_count, 2)

    async def test_disconnect_and_fresh_connection(self):
        seen = asyncio.Event()
        stopped = asyncio.Event()

        async def slow(payload):
            seen.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        self.hub.on_event = slow
        await self.deliver(packet("鱼上钩了，快来！"))
        await asyncio.wait_for(seen.wait(), 1)
        await self.stop()
        self.assertTrue(stopped.is_set())
        new = _Connection(self.ws, A)
        self.hub.on_event = AsyncMock()
        self.worker = asyncio.create_task(self.hub._event_worker(new))
        await self.hub._on_text(new, json.dumps(packet("浮漂沉了，速来！")))
        await asyncio.wait_for(new.queue.signals.join(), 1)
        self.hub.on_event.assert_awaited_once()

    async def test_hot_add_and_native_queue(self):
        added = OneBotHub(uin=B, host="127.0.0.1", port=0, path="/")
        self.hubs[B] = added
        worker = added._event_worker
        self.hubs[B] = added
        self.assertIs(added._event_worker, worker)
        self.assertTrue(added._fast_events)
        existing = OneBotHub(uin=B, host="127.0.0.1", port=0, path="/")
        existing._fishing_signal = lambda p: True
        worker = existing._event_worker
        self.hubs[B] = existing
        self.assertEqual(worker, existing._event_worker)
        self.assertIs(existing.fishing, self.p)


    async def test_real_socket_ack_while_blocked(self):
        from aiohttp import ClientSession
        h = OneBotHub(uin=B, host="127.0.0.1", port=0, path="/test")
        self.hubs[B] = h
        blocked, release, handled = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def handle(payload):
            if payload["message"] == "slow":
                blocked.set()
                await release.wait()
            else:
                handled.set()

        h.on_event = handle
        await h.start()
        try:
            port = h._runner.addresses[0][1]
            async with ClientSession() as client:
                async with client.ws_connect(f"http://127.0.0.1:{port}/test") as ws:
                    await ws.send_json(packet("slow", self_id=B))
                    await asyncio.wait_for(blocked.wait(), 2)
                    await ws.send_json(packet("浮漂沉了，速来！", self_id=B))
                    await asyncio.wait_for(handled.wait(), 2)
                    pending = asyncio.create_task(h.send_action("get_status", {}, timeout=2))
                    frame = await ws.receive_json(timeout=2)
                    await ws.send_json(dict(echo=frame["echo"],status="ok"))
                    self.assertEqual((await pending)["status"], "ok")
                    release.set()
        finally:
            release.set()
            await h.stop()

    async def test_log_filter_keeps_original_and_other_drops(self):
        import logging
        import sys
        import tempfile
        from pathlib import Path
        mod = sys.modules[Hubs.__module__]
        with tempfile.TemporaryDirectory() as folder:
            with self.assertLogs("test_priority", level="DEBUG") as logs:
                other = logging.getLogger("test_priority")
                for event, field in [("msg.recv", " whitelisted=0"),
                                     ("msg.drop", " reason=not_whitelisted"),
                                     ("msg.drop", " reason=other")]:
                    other.debug("[fishing] evt=%s%s", event, field)
                other.info("[fishing] evt=%s%s", "msg.drop", " reason=not_whitelisted")
            handler = logging.FileHandler(Path(folder) / "backend.log")
            mod.logger.addHandler(handler)
            try:
                mod.compact_debug()
                mod.compact_debug()
                self.assertEqual(len(handler.filters),1)
                self.assertEqual([bool(handler.filter(record)) for record in logs.records],
                                 [True, False, True, True])
            finally:
                mod.logger.removeHandler(handler)
                handler.close()
