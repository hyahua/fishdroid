import asyncio
import json
import time
import unittest
from unittest.mock import patch
import test_auto_shop as shop
import test_runtime as rt
from test_bag_pages import page
from app import ocr
from app.flow8 import diagnostics as diag, dispatch


class CheckOrder(unittest.IsolatedAsyncioTestCase):
    setUp = shop.ShopFlow.setUp
    asyncSetUp = shop.ShopFlow.asyncSetUp
    tick = shop.ShopFlow.tick
    picture = shop.ShopFlow.picture
    start = shop.ShopFlow.start
    sent = shop.ShopFlow.sent
    record = shop.ShopFlow.record

    async def pending(self):
        await self.start()
        self.s = self.p._shop = shop.a.Shop(self.p)
        await self.tick()
        self.assertEqual(self.sent()[-1], "背包")

    async def feed(self, n):
        boxes = page(n)
        self.p._state["last_send_ts"] = 0
        await self.picture(" ".join(x["text"] for x in boxes), boxes)

    async def test_pages(self):
        await self.pending()
        state = self.p._state
        before = state.get("items")
        await self.feed(1)
        await self.feed(1)
        await self.feed(2)
        await self.feed(3)
        self.assertEqual(self.sent()[-3:], ["背包", "背包2", "背包3"])
        self.assertEqual(before, state.get("items"))
        self.assertFalse(self.p._expect)
        self.assertTrue(self.s.private[rt.A]["recheck_bag"])
        self.assertEqual(self.s.book["accounts"][rt.A]["inventory"]["held"]["5"], 1)

    async def test_off_stops_payment(self):
        self.p.conf.update(bag_auto_page=False)
        await self.pending()
        await self.feed(1)
        self.assertNotIn("背包2", self.sent())
        self.assertTrue(self.s.book["accounts"][rt.A]["done"])

    async def test_cycle_change(self):
        await self.pending()
        await self.feed(1)
        self.p._state["cycle"] = 200
        await self.feed(2)
        self.assertNotIn("背包3", self.sent())
        self.assertTrue(self.s.book["accounts"][rt.A]["done"])


class Flow(unittest.IsolatedAsyncioTestCase):
    setUp = rt.RuntimeTest.setUp

    async def asyncSetUp(self):
        # Python 3.10 runs synchronous setUp outside the async test context.
        self.p._UIN.set(rt.A)
        self.assertIs(self.p._state, self.p._accounts[rt.A])

    async def test_timeline(self):
        p = self.p
        p._state.update(cycle=7, phase="wait_bite")
        for i in range(170):
            diag.record(p, rt.A, str(i))
        r = diag.report(p, rt.A)
        self.assertEqual((r["task"], len(r["events"])), ("等待咬钩", 160))
        self.assertEqual(r["events"][0]["cycle"], 7)
        self.assertFalse(diag.report(p, rt.B)["events"])
        self.assertEqual(p._current_uin(), rt.A)
        self.assertEqual(diag.summary(range(1,101))["p95"], 95)

    async def test_permissions(self):
        p = self.p
        ctx = {}
        meta = dict(permissions=[], requires_capabilities=dict(account_task=1, receipt_state=1))
        diag.extend(ctx, p, rt.A, meta)
        self.assertFalse(ctx)
        meta["permissions"] = ["read_stats","read_bag"]
        diag.extend(ctx, p, rt.A, meta)
        self.assertFalse(ctx["receipt"]["waiting"])
        self.assertNotIn("events", ctx["runtime"])

    async def test_dispatch(self):
        self.assertLess(dispatch.priority_for("reel.auto.bite", ""), dispatch.priority_for("cast", ""))
        self.assertEqual(dispatch.item_timeout(dict(reply_seconds=90)), 45)

    async def test_reel_exception_reopens_wait(self):
        from unittest.mock import AsyncMock
        p = self.p
        p.cmd_reel = AsyncMock(side_effect=ConnectionError())
        p._state.update(phase="wait_bite", last_cast_ts=time.time()-6)
        with self.assertRaises(ConnectionError):
            await p._routed_bite(rt.event("浮漂沉了"),rt.A,rt.G,"浮漂沉了","99",True,"")
        self.assertEqual(p._state["phase"],"wait_bite")
        self.assertFalse(p._bite_sending)

    async def test_flush(self):
        p = self.p
        del p._save_state
        file = self.root / "state.json"
        with patch("app.state.state_path",return_value=file):
            p._state["cycle"] = 1
            p._save_state()
            p._state["cycle"] = 2
            p._save_state()
            p._flush_state()
            self.assertEqual(json.loads(file.read_bytes())["accounts"][rt.A]["cycle"], 2)
            self.assertIsNone(p._writing)

    async def test_join_managed(self):
        path = self.root / "test.jpg"
        path.write_bytes(b"sample")
        def gate():
            async def g():
                await asyncio.sleep(0)
            g.validate = lambda: None
            return g
        async def read(g):
            token = ocr.memory_gate.set(g)
            try:
                return await ocr.recognize(path)
            finally:
                ocr.memory_gate.reset(token)
        for expire in (True, False):
            calls = []
            async def infer(*args):
                calls.append(1)
                await asyncio.sleep(.05)
                if expire and len(calls)==1:
                    raise ocr.DeferredImage
                return "ok", []
            with patch.object(ocr, "_infer", infer):
                results = await asyncio.gather(read(gate()), read(gate()), return_exceptions=True)
            self.assertEqual(len(calls), 1 + expire)
            self.assertEqual(results.count(("ok", [])), 2-int(expire))
