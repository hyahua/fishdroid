"""Replay stale stamina holds and console casts without live messages."""
import asyncio
import time
import unittest
from unittest.mock import AsyncMock, patch

import test_invert_gate as gate
import test_runtime as t
from app import managed_items as rules
from app.send_text import send_text_multi


class CastOverride(unittest.IsolatedAsyncioTestCase):
    setUp = gate.InvertGate.setUp
    asyncSetUp = gate.InvertGate.asyncSetUp

    def reservation(self, energy=151, cd=-1478):
        p = self.p
        now = time.time()
        event = now - 9268
        job = dict(uid=t.A, group=p.group_b, mode="invert", event=event,
                   base=now+10307, due=now+10307)
        p.conf.update(item_use_enabled=True)
        p._item_mode = lambda _: "use"
        p._item_extension = lambda: rules
        for name, value in (("wangji_authorized", True), ("wangji_on", True),
                            ("wangji_available", True), ("other_stamina", False),
                            ("karma_ready", True)):
            mock = patch.object(rules, name, return_value=value)
            mock.start()
            self.addCleanup(mock.stop)
        p._state.update(stamina=energy, stamina_max=178, last_record_ts=now-1,
                        accepted_record_ts=now-2, stamina_ts=now-1, last_cast_ts=event-1,
                        stamina_shortage_ts=event, last_shortage_ts=event,
                        better_wangji_pending=job, better_wangji_cd=now+cd,
                        next_cast_at=job["due"])
        return job

    async def test_restored_record_unblocks_real_tick(self):
        p = self.p
        job = self.reservation()
        await p._tick_one()
        self.assertLessEqual(job["due"], time.time())
        p.cmd_cast.assert_awaited_once()
        self.assertEqual(p._state["phase"], "wait_bite")

    async def test_record_preserves_real_cd(self):
        p = self.p
        job = self.reservation(60, 200)
        p._mark_stamina(60, 178, source="record")
        p._schedule_next_cast(dict(stamina=60))
        await p._tick_one()
        p.cmd_cast.assert_not_awaited()
        self.assertEqual(job["due"], p._state[rules.WJ_CD])
        self.assertEqual(p._state["next_cast_at"], job["due"])
        rules.wangji_reschedule(p, skip=210)
        await p._tick_one()
        p.cmd_cast.assert_awaited_once()

    async def test_insufficient_or_late_record_does_not_unlock(self):
        p = self.p
        job = self.reservation(59)
        due = job["due"]
        for data in ({}, dict(stamina=151, stamina_ts=job["event"]),
                     dict(stamina_ts=time.time(), accepted_record_ts=job["event"]-1),
                     dict(accepted_record_ts=time.time(), last_cast_ts=time.time())):
            p._state.update(data, next_cast_at=0)
            self.assertTrue(rules.wangji_gate(p))
            self.assertEqual(job["base"], due)

    async def test_console_bypasses_wait_without_consuming_or_retrying(self):
        p = self.p
        del p.cmd_cast
        self.reservation(1, 500)
        p._pause_reason = lambda: "计划外"
        p._offering_hold_active = lambda _: True
        p._state.update(better_guiyuan_twin=dict(stage="retry", uid=t.A, group=p.group_b,
                                               mode="invert", ready=time.time()+300, wangji=True))
        p.cmd_use = AsyncMock()
        self.assertTrue(await p.cmd_cast("manual.webui.cast"))
        self.assertEqual(p._state["phase"], "wait_bite")
        self.assertTrue(await p.cmd_cast("manual.console.cast"))
        p.cmd_use.assert_not_awaited()
        self.assertEqual(self.hub.send_group_msg.await_count, 2)
        self.assertNotIn("双生", str(self.hub.send_group_msg.await_args))
        self.assertEqual(p._state[rules.TWIN_KEY]["stage"], "retry")

    async def test_text_override_is_console_only(self):
        p = self.p
        p._state.update(next_cast_at=time.time()+999)
        for reason in ("cast.auto.cast", "manual.group.send", "plugin.send"):
            self.assertFalse(await p._send(t.G, "抛竿", False, reason=reason))
        result = await send_text_multi(p, [t.A], "抛竿", "b", False, reason="manual.webui.send_message")
        self.assertTrue(result["ok"])
        self.hub.send_group_msg.assert_awaited_once()
        self.assertEqual(p._state["phase"], "wait_bite")
        await p.on_group_message(t.event("开始抛竿", mid=710))
        self.assertTrue(p._state["invert_burst"])

    async def test_shade_arrives_inside_global_queue(self):
        p = self.p
        del p.cmd_cast
        lock = p._global_send_lock = asyncio.Lock()
        async with lock:
            task = asyncio.create_task(p.cmd_cast("manual.webui.cast"))
            for _ in range(50):
                if lock._waiters:
                    break
                await asyncio.sleep(.01)
            self.assertTrue(lock._waiters)
            p._shade_hold_active = lambda *a, **k: True
        self.assertFalse(await task)
        self.hub.send_group_msg.assert_not_awaited()

    async def test_protected_or_failed_send_keeps_previous_ticket(self):
        p = self.p
        del p.cmd_cast
        old = p._state["item_cast_pending"] = {"ts":time.time()-30}
        p._state.update(next_cast_at=time.time()+600)
        for key in ("dry_run", "enabled"):
            with patch.dict(p.conf, {key:key=="dry_run"}):
                self.assertFalse(await p.cmd_cast("manual.webui.cast"))
        with patch.object(p, "_rare_cleanse_blocks_cast", return_value=True):
            self.assertFalse(await p.cmd_cast("manual.webui.cast"))
        self.hub.send_group_msg.assert_not_awaited()
        self.hub.send_group_msg.return_value = False
        self.assertFalse(await p.cmd_cast("manual.webui.cast"))
        self.assertIs(p._state["item_cast_pending"], old)
        self.assertEqual(p._state["phase"], "cooldown")

    async def test_manual_invert_full_cycle_and_shortage(self):
        p = self.p
        del p.cmd_cast
        p._state.update(stamina=77, next_cast_at=time.time()+4680, casts=0, casts_since_refresh=0)
        with patch.object(type(p), "invert_min_cast_stamina", 90):
            self.assertTrue(await p.cmd_cast("manual.webui.cast"))
            self.assertFalse(p._state["invert_burst"])
            await p.on_group_message(t.event("开始抛竿 当前体力 77/120", mid=301))
            await p.on_group_message(t.event("开始抛竿 当前体力 77/120", mid=302))
            self.assertTrue(p._state["invert_burst"])
            self.assertEqual(p._state["casts_since_refresh"], 1)
            await p.on_group_message(t.event("咬钩了，快来！", mid=303))
            self.assertEqual(p._state["phase"], "cooldown")
            self.assertTrue(p._state["cast_pending"])
            self.assertLess(p._state["next_cast_at"], time.time()+p.cast_interval+1)
            p._state["next_cast_at"] = 0
            await p._tick_one()
            self.assertEqual(self.hub.send_group_msg.await_count, 3)
            self.assertEqual(p._state["phase"], "wait_bite")
            self.assertEqual(p._state["casts"], 2)
            self.assertEqual(p._state["casts_since_refresh"], 2)
            p._start_refresh_chain = lambda *a, **kw: True
            await p._handle_shortage(dict(stamina=12, stamina_max=120))
            self.assertFalse(p._state["invert_burst"])
            p._state.update(next_cast_at=0, phase="cooldown")
            count = self.hub.send_group_msg.await_count
            await p._tick_one()
            self.assertEqual(self.hub.send_group_msg.await_count, count)
            self.assertGreater(p._state["next_cast_at"], time.time()+3600)

    async def test_rejected_or_stale_manual_never_opens_burst(self):
        p = self.p
        del p.cmd_cast
        self.assertTrue(await p.cmd_cast("manual.console.cast"))
        p._reject_item_cast()
        p._confirm_item_cast(t.event("开始抛竿", mid=313))
        self.assertFalse(p._state["invert_burst"])
        self.assertTrue(await p.cmd_cast("manual.console.cast"))
        p._state["last_shortage_ts"] = time.time()
        p._confirm_item_cast(t.event("开始抛竿", mid=314))
        self.assertFalse(p._state["invert_burst"])

    async def test_confirmed_bite_without_notice_starts_continuation(self):
        p = self.p
        del p.cmd_cast
        self.assertTrue(await p.cmd_cast("manual.webui.cast"))
        self.assertTrue(await p.cmd_reel("auto.bite"))
        self.assertTrue(p._state["invert_burst"])

    async def test_early_notice_preserved_on_manual_cast(self):
        p = self.p
        del p.cmd_cast
        async def sent(*a, **kw):
            await p.on_group_message(t.event("开始抛竿", mid=400))
            return True
        self.hub.send_group_msg.side_effect = sent
        self.assertTrue(await p.cmd_cast("manual.webui.cast"))
        self.assertTrue(p._state["invert_burst"])
        self.assertGreaterEqual(p._state["cast_started_ts"], p._state["last_cast_ts"])
        self.assertEqual(p._state["at_count"], 1)

    async def test_manual_rotate_keeps_harvest_cooldown(self):
        p = self.p
        del p.cmd_cast
        p.conf.update(fishing_mode="rotate")
        self.assertTrue(await p.cmd_cast("manual.webui.cast"))
        self.assertEqual(p._state["phase"], "cooldown")
        self.assertFalse(p._state["invert_burst"])
        self.assertGreater(p._state["next_cast_at"], time.time())
        self.assertEqual(p._state["casts_since_refresh"], 1)
