"""倒转起抛、续抛及旧配置兼容。只使用模拟发送。"""
import json
import time
import unittest
from unittest.mock import AsyncMock, Mock

from aiohttp import ClientSession
import test_runtime as t

OLD = "invert_ignore_stamina_gate"
GATE = "invert_min_cast_stamina"


class InvertGate(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        t.RuntimeTest.setUp(self)
        p = self.p
        p.conf.update(fishing_mode="invert", stamina_cost=15, stamina_regen_seconds=360,
                      accounts_json=json.dumps({t.A: {GATE: 60, OLD: True}}),
                      **{GATE: 30, OLD: True})
        p._state.update(stamina=59, stamina_max=120, stamina_ts=time.time(),
                        next_cast_at=0, phase="cooldown", cast_pending=True)
        p._signin_times = lambda: []
        p._log_event = Mock()
        p.cmd_cast = AsyncMock(return_value=True)
        p._pond_upgrade_due = lambda: False
        for name in ("_maybe_auto_discard", "_maybe_decide_items", "_maybe_equip_bait",
                     "_send_rare_effect_cleanse", "_process_refresh_chain"):
            setattr(p, name, AsyncMock(return_value=False))

    async def asyncSetUp(self):
        # Python 3.10 creates the test task before running synchronous setUp.
        self.p._UIN.set(t.A)

    async def test_old_flags_and_recent_cast_cannot_bypass_start(self):
        p = self.p
        p._state["last_cast_ts"] = time.time() - 20
        await p._tick_one()
        p.cmd_cast.assert_not_awaited()
        self.assertFalse(p._state["invert_burst"])
        self.assertGreater(p._state["next_cast_at"], time.time() + 350)
        self.assertEqual(p.invert_min_cast_stamina, 60)
        token = p._UIN.set(t.B)
        try:
            self.assertEqual(p.invert_min_cast_stamina, 30)
        finally:
            p._UIN.reset(token)

    async def test_exact_threshold_and_resume(self):
        p = self.p
        p._state.update(stamina=60)
        await p._tick_one()
        self.assertTrue(p._state["invert_burst"])
        p._state.update(phase="cooldown", stamina=5, next_cast_at=0)
        await p._tick_one()
        self.assertEqual(p.cmd_cast.await_count, 2)

    async def test_shortage_ends_burst(self):
        p = self.p
        p._state.update(invert_burst=True, last_cast_ts=time.time()-3)
        p._start_refresh_chain = lambda *args, **kwargs: True
        await p._handle_shortage(dict(stamina=5, stamina_max=120))
        self.assertFalse(p._state["invert_burst"])
        p._schedule_next_cast({"stamina":5}, respect_stamina=True)
        self.assertGreater(p._state["next_cast_at"], time.time()+54*360-1)
        p._state.update(next_cast_at=0, stamina=30, phase="cooldown")
        await p._tick_one()
        p.cmd_cast.assert_not_awaited()

    async def test_zero_gate_requires_cost(self):
        p = self.p
        p.conf.update(accounts_json="{}", invert_min_cast_stamina=0)
        p._state.update(stamina=14)
        await p._tick_one()
        p.cmd_cast.assert_not_awaited()
        p._state.update(stamina=15, next_cast_at=0)
        await p._tick_one()
        p.cmd_cast.assert_awaited_once()

    async def test_missing_baseline_waits(self):
        p = self.p
        p._state.update(stamina=None)
        await p._tick_one()
        p.cmd_cast.assert_not_awaited()
        self.assertFalse(p._state["invert_burst"])

    async def test_free_cast_bypasses_gate(self):
        p = self.p
        p._state.update(stamina=1, free_cast=True, free_cast_item_id="25",
                        item_uses={"25":1}, next_cast_at=time.time()+3600)
        await p._tick_one()
        p.cmd_cast.assert_awaited_once()
        self.assertTrue(p._state["invert_burst"])

    async def test_send_failure_does_not_open_burst(self):
        p = self.p
        p._state.update(stamina=60)
        p.cmd_cast.return_value=False
        await p._tick_one()
        p.cmd_cast.assert_awaited_once()
        self.assertFalse(p._state["invert_burst"])

    async def test_early_shortage_wins(self):
        p = self.p
        p._state.update(stamina=60)
        async def rejected(**kwargs):
            p._state.update(last_shortage_ts=time.time(), phase="cooldown", stamina=1)
            return True
        p.cmd_cast.side_effect = rejected
        await p._tick_one()
        self.assertFalse(p._state["invert_burst"])
        self.assertEqual(p._state["phase"], "cooldown")

    async def test_settings_compatibility(self):
        p = self.p
        p.conf.update(webui_host="127.0.0.1", webui_port=0, webui_enable=True, webui_token="")
        p._all_uins = lambda:[t.A,t.B]
        await p._start_webui()
        self.addAsyncCleanup(p._stop_webui)
        url = "http://127.0.0.1:"+str(p._web_runner.addresses[0][1])
        async with ClientSession() as c:
            async with c.get(url+"/api/config") as resp:
                data = await resp.json()
                self.assertNotIn(OLD, json.dumps(data))
                self.assertEqual([a[GATE] for a in data["accounts"]], [60,30])
                self.assertIn(GATE,[x["key"] for x in data["account_fields"]])
            async with c.get(url+"/assets/update-check.js") as resp:
                src = await resp.text()
                self.assertIn(GATE,src)
                self.assertNotIn(OLD,src)
            async with c.post(url+"/api/config",json={"accounts":{t.A:{GATE:55,OLD:True}}}) as resp:
                self.assertEqual(resp.status,200)
                self.assertEqual(p.invert_min_cast_stamina,55)
