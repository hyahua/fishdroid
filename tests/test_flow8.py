import asyncio
import json
import time
import unittest
from unittest.mock import patch
import test_auto_shop as shop
import test_runtime as rt
from test_bag_pages import page
from app import ocr
from app.flow8 import controls, diagnostics as diag, dispatch
from app.flow8.offering_book import OfferingBook


class ConsoleControls(unittest.IsolatedAsyncioTestCase):
    setUp = rt.RuntimeTest.setUp

    async def asyncSetUp(self):
        from aiohttp import ClientSession
        p = self.p
        # Python 3.10 starts asyncSetUp in a context separate from sync setUp.
        p._UIN.set(rt.A)
        p._offering_book_obj = OfferingBook(self.root)
        p.conf.update(offering_min_stamina=0, offering_auto_reply=True, offering_record=True)
        self.addCleanup(controls.cancel_pause, p, rt.A)
        self.hub.status = lambda: dict(uin=rt.A, connected=True)
        p._state.update(phase="wait_bite", last_cast_ts=time.time()-40, last_cast_group=rt.G)
        p.conf.update(webui_host="127.0.0.1", webui_port=0, webui_enable=True, webui_token="")
        await p._start_webui()
        self.addAsyncCleanup(p._stop_webui)
        self.client = ClientSession()
        self.addAsyncCleanup(self.client.close)
        self.url = "http://127.0.0.1:"+str(p._web_runner.addresses[0][1])+"/api/"

    async def action(self, kind):
        async with self.client.post(self.url+"action",json=dict(action=kind,uin=rt.A)) as r:
            self.assertEqual(r.status,200)
            return await r.json()

    async def test_pause_waits_for_success(self):
        p = self.p
        self.assertTrue((await self.action("disable"))["pause_after_reel"])
        self.assertTrue(p.enabled)
        self.assertFalse(await p.cmd_cast(reason="manual.webui.cast"))
        with patch.object(p, "_send", rt.AsyncMock(side_effect=[False, True])):
            self.assertFalse(await p.cmd_reel("auto.bite"))
            self.assertTrue(p.enabled)
            self.assertNotIn("pause_wait", p._state)
            self.assertTrue(await p.cmd_reel("auto.bite"))
        self.assertTrue(p.enabled)
        wait = p._state["pause_wait"]
        self.assertEqual(wait["stage"], "grace")
        self.assertAlmostEqual(wait["until"] - time.time(), 5, delta=1)
        self.assertFalse(await p.cmd_cast(reason="manual.webui.cast"))
        await p._account_tick(rt.A)
        self.hub.send_group_msg.assert_not_awaited()
        wait["until"] = time.time()-1
        await p._account_tick(rt.A)
        self.assertFalse(p.enabled)
        self.assertFalse(p._state.get("pause_after_reel"))
        self.assertTrue(p._acc_get_for(rt.B, "enabled", False))
        self.assertNotEqual(p._state["phase"],"wait_bite")

    async def pause_and_reel(self):
        await self.action("disable")
        with patch.object(self.p, "_send", rt.AsyncMock(return_value=True)):
            self.assertTrue(await self.p.cmd_reel("auto.bite"))
        return self.p._state["pause_wait"]

    async def test_no_prompt_timer_and_cancel(self):
        p = self.p
        await self.pause_and_reel()
        timer = p._pause_timers[rt.A]
        await self.action("enable")
        self.assertTrue(timer.cancelled())
        self.assertNotIn("pause_wait", p._state)
        self.assertTrue(p.enabled)
        p._state["phase"] = "wait_bite"
        with patch.object(controls, "GRACE_SECONDS", 0.08):
            await self.pause_and_reel()
            await asyncio.sleep(0.16)
        self.assertFalse(p.enabled)
        self.assertNotIn(rt.A, p._pause_timers)

    async def test_pause_replies_once_then_waits_for_own_settlement(self):
        p = self.p
        grace = await self.pause_and_reel()
        await p.on_group_message(rt.event("献上贡品", owner="99999", mid=30))
        self.assertIs(p._state["pause_wait"], grace)
        await p.on_group_message(rt.event("献上贡品", mid=31))
        wait = p._state["pause_wait"]
        self.assertEqual(wait["stage"], "fire")
        self.assertAlmostEqual(wait["until"] - time.time(), 30, delta=1)
        await p.on_group_message(rt.event("献上贡品", mid=31))
        await self.action("disable")
        await p._account_tick(rt.A)
        self.hub.send_group_msg.assert_awaited_once()
        sent = self.hub.send_group_msg.await_args
        self.assertEqual(sent.kwargs["self_id"], rt.A)
        self.assertEqual(sent.args[1][0]["type"], "reply")
        self.assertEqual(str(sent.args[1][0]["data"]["id"]), "31")
        result = "精灵（恢复了30体力）"
        await p.on_group_message(rt.event(result, owner="99999", mid=32))
        await p.on_group_message(rt.event(result, group="20002", mid=33))
        await p.on_group_message(rt.event(result, bot="99999", mid=34))
        await p.on_group_message(rt.event("使用药剂（恢复了10体力）", mid=35))
        self.assertIs(p._state["pause_wait"], wait)
        self.assertTrue(p.enabled)
        self.assertFalse(await p.cmd_cast(reason="manual.webui.cast"))
        await p.on_group_message(rt.event(result, mid=36))
        self.assertFalse(p.enabled)
        self.assertNotIn(rt.A, p._pause_timers)
        self.hub.send_group_msg.assert_awaited_once()

    async def test_pause_skip_shade_only_ends_on_own_release(self):
        p = self.p
        p.conf.update(offering_skip_shade=True, offering_record=False)
        await self.pause_and_reel()
        await p.on_group_message(rt.event("献上你的贡品", mid=41))
        wait = p._state["pause_wait"]
        self.assertEqual(wait["stage"], "skip")
        self.assertAlmostEqual(wait["until"] - time.time(), 600, delta=1)
        await p.on_group_message(rt.event("精灵（恢复了30体力）", mid=42))
        await p.on_group_message(rt.event("什么也没有发生……精灵们似乎不再理你了", mid=45))
        await p.on_group_message(rt.event("幽影消散了", owner="99999", mid=43))
        await p._account_tick(rt.A)
        self.assertTrue(p.enabled)
        self.assertTrue(p._state["shade_hold"])
        await p.on_group_message(rt.event("什么也没有发生……幽影消散了", mid=44))
        self.assertFalse(p.enabled)
        self.assertFalse(p._state["shade_hold"])
        self.hub.send_group_msg.assert_not_awaited()

    async def test_pause_shade_reply_without_recording(self):
        p = self.p
        p.conf.update(offering_skip_shade=False, offering_record=False)
        await self.pause_and_reel()
        await p.on_group_message(rt.event("献上你的贡品", mid=51))
        self.assertEqual(p._state["pause_wait"]["stage"], "shade")
        self.hub.send_group_msg.assert_awaited_once()
        await p.on_group_message(rt.event("身体发生了不可知的变化（失去了80体力）", mid=52))
        self.assertFalse(p.enabled)

    async def test_auto_reply_disabled_and_game_timeout(self):
        p = self.p
        p.conf.update(offering_auto_reply=False)
        await self.pause_and_reel()
        await p.on_group_message(rt.event("献上贡品", mid=55))
        self.assertTrue(p.enabled)
        await p.on_group_message(rt.event("什么也没有发生……精灵们似乎不再理你了", mid=56))
        self.assertFalse(p.enabled)
        self.hub.send_group_msg.assert_not_awaited()

    async def test_pause_deadline_restored_and_edit_is_immediate(self):
        p = self.p
        await self.pause_and_reel()
        self.hub.send_group_msg.return_value = False
        await p.on_group_message(rt.event("献上贡品", mid=61))
        p._pause_timers.pop(rt.A).cancel()
        deadline = p._state["pause_wait"]["until"]
        await p._account_tick(rt.A)
        self.assertEqual(p._state["pause_wait"]["until"], deadline)
        timer = p._pause_timers[rt.A]
        async with self.client.post(self.url+"config", json={"accounts":{rt.A:{"enabled":False}}}) as r:
            self.assertTrue((await r.json())["ok"])
        self.assertTrue(timer.cancelled())
        self.assertFalse(p.enabled)
        self.assertNotIn("pause_wait", p._state)

    async def test_pause_prompt_during_reel_and_timeout(self):
        p = self.p
        await self.action("disable")
        async def send(*args, **kwargs):
            await p.on_group_message(rt.event("献上贡品", mid=71))
            return True
        with patch.object(p, "_send", send):
            self.assertTrue(await p.cmd_reel("auto.bite"))
        self.assertEqual(p._state["pause_wait"]["stage"], "fire")
        p._state["pause_wait"]["until"] = time.time()-1
        await p._account_tick(rt.A)
        self.assertFalse(p.enabled)
        self.hub.send_group_msg.assert_awaited_once()

    async def test_prompt_and_settlement_before_reel_ack(self):
        p = self.p
        await self.action("disable")
        async def send(*args, **kwargs):
            await p.on_group_message(rt.event("献上贡品", mid=81))
            await p.on_group_message(rt.event("精灵（恢复了30体力）", mid=82))
            self.assertTrue(p.enabled)
            return True
        with patch.object(p, "_send", send):
            await p._routed_bite(rt.event("浮漂沉了"), rt.A, rt.G, "浮漂沉了", "80", True, "")
        self.assertFalse(p.enabled)
        self.assertNotIn(rt.A, p._pause_timers)
        self.hub.send_group_msg.assert_awaited_once()

    async def test_pause_no_mention_only_when_unique(self):
        p = self.p
        await self.pause_and_reel()
        await p.on_group_message(rt.event("献上贡品", mid=91))
        await p.on_group_message(rt.event("献上贡品", owner="99999", mid=92))
        def broadcast(mid, text):
            event = rt.OneBotEvent(dict(self_id=rt.A, user_id=rt.BOT, group_id=rt.G,
                message_id=mid, message=[dict(type="text", data=dict(text=text))]))
            p._observe_offering(rt.G, rt.BOT, text, event)
        broadcast(93, "精灵（恢复了29体力）")
        self.assertTrue(p.enabled)
        await p.on_group_message(rt.event("精灵（恢复了30体力）", owner="99999", mid=94))
        broadcast(95, "精灵（恢复了28体力）")
        self.assertFalse(p.enabled)

    async def test_pause_cancel_edit_and_idle(self):
        p = self.p
        await self.action("disable")
        async with self.client.get(self.url+"status?tasks=1&light=1") as r:
            self.assertTrue((await r.json())["accounts"][0]["pause_after_reel"])
        await self.action("enable")
        self.assertTrue(p.enabled)
        self.assertFalse(p._state.get("pause_after_reel"))
        await self.action("disable")
        async with self.client.post(self.url+"config", json={"accounts":{rt.A:{"enabled":False}}}) as r:
            self.assertTrue((await r.json())["ok"])
        self.assertFalse(p.enabled)
        self.assertFalse(p._state.get("pause_after_reel"))
        await self.action("enable")
        p._state["phase"]="cooldown"
        await self.action("disable")
        self.assertFalse(p.enabled)

    async def test_busy_reel_and_missed_cast(self):
        p = self.p
        p._state["phase"] = "cooldown"
        p._bite_sending.add(rt.A)
        await self.action("disable")
        self.assertTrue(p.enabled)
        p._bite_sending.clear()
        await p._account_tick(rt.A)
        self.assertFalse(p.enabled)
        self.hub.send_group_msg.assert_not_awaited()

    async def test_online_is_not_connection(self):
        from app.flow8 import controls
        p = self.p
        p.anchor_entries={rt.A:dict(protocol="anchor",anchor_http_port=3000)}
        with patch.object(controls,"probe",side_effect=[False,None,True]):
            for value in (False,False,True):
                await controls.check_login(p,rt.A)
                async with self.client.get(self.url+"status?tasks=1&light=1") as resp:
                    row=(await resp.json())["accounts"][0]
                self.assertIs(row["hub_connected"],value)
                self.assertIs(row["qq_online"],value)
                if not value:
                    self.assertEqual(row["runtime"]["task"],"QQ 已掉线")
                    await p._account_tick(rt.A)
                    self.assertIn(rt.A,p._offline)
        self.hub.send_group_msg.assert_not_awaited()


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
