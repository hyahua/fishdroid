"""Offline CD settlement against the shared PC, Android and Linux engine."""
import time
import unittest
from unittest.mock import AsyncMock, patch
import test_runtime as rt
from app import parser


class CastCooldown(unittest.IsolatedAsyncioTestCase):
    setUp = rt.RuntimeTest.setUp

    async def asyncSetUp(self):
        # Python 3.10 creates its isolated async task before synchronous setUp.
        self.p._UIN.set(rt.A)
        self.assertEqual(self.p._current_uin(), rt.A)

    def prepare(self, mode="rotate", **kwargs):
        p = self.p
        p._send = AsyncMock(return_value=True)
        p._start_refresh_chain = lambda *a, **kw: False
        p.conf.update(fishing_mode=mode, rotate_harvest_cd_minutes=60,
                      weave_harvest_cd_minutes=120, **kwargs)
        p._state.update(starhole_phase="rotate", item_uses={"32": 1, "90": 2},
                        active_effects=["静息", "潮汐沙漏"])
        return p

    async def test_last_use_and_reel_clock(self):
        p = self.prepare()
        self.assertTrue(await p.cmd_cast())
        start = p._state["last_cast_ts"]
        await p.on_group_message(rt.event("开始抛竿"))
        self.assertEqual(p._item_uses_remaining(32), 1)
        with patch("time.time", return_value=int(start)+8):
            await p.on_group_message(rt.event("丰收成功", mid=11))
        self.assertAlmostEqual(p._state["next_cast_at"], int(start)+8+3600/1.55)
        self.assertEqual(p._state["item_uses"], {"32":0,"90":1})
        self.assertEqual(p._cooldown_speed_pct(), 35)
        await p.on_group_message(rt.event("收竿成功", mid=12))
        self.assertEqual(p._item_uses_remaining(90), 1)

    async def test_plain_failed_then_success(self):
        p = self.prepare("invert")
        await p.cmd_cast()
        p._confirm_item_cast(rt.event("开始抛竿"))
        p._send.return_value = False
        self.assertFalse(await p.cmd_reel("auto.bite"))
        self.assertEqual(p._item_uses_remaining(32), 1)
        p._send.return_value = True
        self.assertTrue(await p.cmd_reel("auto.bite"))
        self.assertEqual(p._item_uses_remaining(32), 0)
        self.assertFalse(p._state.get("harvest_ready_until"))

    async def test_timeout_is_not_success(self):
        p = self.prepare("invert")
        await p.cmd_cast()
        await p.cmd_reel("auto.cast_ack")
        self.assertEqual(p._item_uses_remaining(32), 1)

    async def test_wrong_owner_group_age_and_query(self):
        p = self.prepare()
        await p.cmd_cast()
        for kw in (dict(owner=rt.B), dict(group="99999"), dict(age=60), dict(bot=rt.A)):
            p._settle_cast_cd(rt.event("丰收成功", **kw), "丰收成功", False)
        p._expect = "bag"
        p._settle_cast_cd(rt.event(""), "", True)
        self.assertEqual(p._item_uses_remaining(32), 1)
        p._expect = None
        p._settle_cast_cd(rt.event(""), "", True)
        self.assertEqual(p._item_uses_remaining(32), 0)

    async def test_starhole_early_result(self):
        p = self.prepare("starhole")
        async def send(*a, **kw):
            p._settle_cast_cd(rt.event("丰收成功"), "丰收成功", False)
            return True
        p._send = send
        await p.cmd_cast()
        self.assertEqual(p._item_uses_remaining(32), 0)
        self.assertAlmostEqual(p._state["next_cast_at"]-time.time(), 3600/1.55, delta=1)

    async def test_bag_after_cast(self):
        p = self.prepare()
        await p.cmd_cast()
        p._state["last_bag_ts"] = time.time()
        p._sync_effect_counts(["潮汐沙漏"], {"潮汐沙漏":1}, True)
        p._apply_bag_cds({"丰收":75})
        ready = p._state["next_cast_at"]
        self.assertAlmostEqual(ready, time.time()+77, delta=1)
        await p.on_group_message(rt.event("丰收成功"))
        self.assertEqual(p._state["next_cast_at"], ready)
        self.assertEqual(p._item_uses_remaining(90), 1)

    async def test_reject(self):
        p = self.prepare()
        await p.cmd_cast()
        await p.on_group_message(rt.event("【丰收】冷却中，剩余 320 秒"))
        self.assertAlmostEqual(p._state["next_cast_at"], time.time()+322, delta=1)
        self.assertNotIn("item_cast_pending", p._state)
        self.assertEqual(p._item_uses_remaining(32), 1)

    async def test_weave_fallback_and_calibration(self):
        p = self.prepare("weave")
        await p.cmd_cast()
        p._weave_stamina_ready_at = lambda now: now
        await p.on_group_message(rt.event("丰收成功"))
        self.assertAlmostEqual(p._weave_ready_at(), time.time()+7200/1.55, delta=1)
        p._apply_bag_cds({"丰收":50, "编织":100, "双生":350})
        self.assertAlmostEqual(p._weave_ready_at(), time.time()+352, delta=1)

    async def test_cast_send_failure(self):
        p = self.prepare()
        p._send.return_value = False
        self.assertFalse(await p.cmd_cast())
        self.assertNotIn("item_cast_pending", p._state)
        self.assertEqual(p._item_uses_remaining(32), 1)

    async def test_mixed_modifiers(self):
        p = self.prepare()
        p._state["items"] = [{"id":75, "name":"重铅", "held":1}]
        p._sync_effect_counts(*parser.active_snapshot("生效中 2项 潮汐沙漏 剩余 1/3 锈蚀 剩余 1/3 消耗品 3件"))
        self.assertEqual(p._cooldown_speed_pct(), 20)
        p._state["active_effects"].append("水囊")
        self.assertAlmostEqual(p._effective_cooldown_seconds(3600), 3600/1.12)
        await p.cmd_cast()
        await p.on_group_message(rt.event("丰收成功"))
        self.assertEqual(p._cooldown_speed_pct(), -8)

    async def test_early_rejection_does_not_overwrite_retry(self):
        p = self.prepare()
        async def send(*a, **kw):
            await p.on_group_message(rt.event("【丰收】冷却中，剩余 320 秒"))
            return True
        p._send = send
        self.assertFalse(await p.cmd_cast())
        self.assertAlmostEqual(p._state["next_cast_at"], time.time()+322, delta=1)
        self.assertEqual(p._item_uses_remaining(32), 1)

    async def test_skip_cannot_be_undone(self):
        p = self.prepare()
        await p.cmd_cast()
        p._apply_cooldown_skip(7200, credit_stamina=False)
        ready = p._state["harvest_ready_until"]
        await p.on_group_message(rt.event("丰收成功"))
        self.assertEqual(p._state["harvest_ready_until"], ready)

    async def test_no_new_bonus_mid_cast(self):
        p = self.prepare()
        p._state.update(item_uses={"32":1}, active_effects=["静息"])
        await p.cmd_cast()
        p._set_item_uses(90, 3)
        await p.on_group_message(rt.event("丰收成功"))
        self.assertAlmostEqual(p._state["next_cast_at"], time.time()+3000, delta=1)
        self.assertEqual(p._item_uses_remaining(90), 3)

    async def test_anonymous_result_fallback(self):
        p = self.prepare()
        await p.cmd_cast()
        ticket = p._state["item_cast_pending"]
        ticket["sent"] -= 11
        p._shade_hold_active = lambda *a, **kw: True
        p._state["hold_heartbeat_ts"] = time.time()
        await p._tick_one()
        await p._tick_one()
        self.assertEqual(p._item_uses_remaining(90), 1)
        self.assertAlmostEqual(p._state["next_cast_at"], ticket["sent"]+3600/1.55)
