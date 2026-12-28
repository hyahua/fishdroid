"""Replay potion confirmations, delayed sends and new casting cycles."""
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import test_invert_gate as gate
import test_runtime as fixture
from app import item_catalog, ocr, parser, snapshots


class PotionResume(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = gate.InvertGate.asyncSetUp

    def setUp(self):
        gate.InvertGate.setUp(self)
        p = self.p
        p.conf.update(accounts_json="{}", invert_min_cast_stamina=90, item_use_enabled=True,
                      qq_media_cleanup_enable=False, auto_cleanup_after_shortage=False)
        now = time.time()
        p._state.update(stamina=5, stamina_max=167, stamina_ts=now, starhole_phase="invert",
                        stamina_shortage_ts=now, last_shortage_ts=now, last_cast_ts=now-90,
                        last_bag_ts=now, last_record_ts=now, invert_burst=False, cast_pending=False)
        p._item_mode = lambda k: "use"
        p._can_auto_use = lambda item: True
        p.cmd_use = AsyncMock(return_value=True)
        self.bag(13)

    def bag(self, *ids):
        rows = []
        for iid in ids:
            name, _, action, effect = item_catalog.get(iid)
            rows.append(dict(id=iid, name=name, effect=effect, held=3, catalog=dict(action=action)))
        self.p._state["items"] = self.p._items = rows
        return rows

    async def refresh(self):
        p = self.p
        p._state.update(refresh_stage="bag", refresh_ts=time.time()-5,
                        refresh_reason="starhole_items" if p.fishing_mode()=="starhole" else "shortage")
        image = self.root/"sample.jpg"
        image.write_bytes(b"fixture")
        with (patch.object(ocr, "ensure_available", AsyncMock(return_value=True)),
              patch.object(ocr, "recognize", AsyncMock(return_value=("背包 消耗品", []))),
              patch.object(parser, "parse_bag", return_value=p._state["items"]),
              patch.object(snapshots, "save_snapshot")):
            await p._handle_image(SimpleNamespace(url="", file=str(image), path=""), "bag",
                                  event=fixture.event(""))
        self.assertIsNone(p._state.get("refresh_stage"))

    async def test_confirmed_then_failed_buff(self):
        self.bag(13, 25)
        p = self.p
        async def use(iid):
            if iid == "25":
                self.assertEqual(p._state["stamina"], 35)
                await p._tick_one()
                p.cmd_cast.assert_not_awaited()
                return False
            return True
        p.cmd_use.side_effect = use
        await self.refresh()
        self.assertEqual([x.args[0] for x in p.cmd_use.await_args_list], ["13", "25"])
        self.assertEqual([i["held"] for i in p._state["items"]], [2, 3])
        self.assertFalse(p._stamina_shortage_seen())
        await p._tick_one()
        p.cmd_cast.assert_awaited_once()
        self.assertTrue(p._state["invert_burst"])
        self.assertNotIn("invert_potion_resume", p._state)

    async def test_starhole_then_failed_buff(self):
        p = self.p
        p.conf.update(fishing_mode="starhole")
        self.bag(13, 25)
        p.cmd_use.side_effect = [True, False]
        await self.refresh()
        self.assertEqual(p._state["stamina"], 35)
        await p._tick_one()
        p.cmd_cast.assert_awaited_once()
        self.assertEqual(p.starhole_phase(), "invert")

    async def test_failed_first(self):
        self.p.cmd_use.return_value = False
        await self.refresh()
        await self.p._tick_one()
        self.assertEqual(self.p._state["stamina"], 5)
        self.assertGreater(self.p._state["next_cast_at"], time.time()+3600)
        self.p.cmd_cast.assert_not_awaited()

    async def test_after_send_failure(self):
        p = self.p
        await self.refresh()
        p.cmd_cast.return_value = False
        await p._tick_one()
        self.assertFalse(p._state["invert_burst"])
        p.cmd_cast.return_value = True
        p._state["next_cast_at"] = 0
        await p._tick_one()
        self.assertEqual(p.cmd_cast.await_count, 2)
        self.assertTrue(p._state["invert_burst"])

    async def test_real_stamina_wins(self):
        p = self.p
        async def reply(iid):
            p._mark_stamina(36, 167, source="chat")
            return True
        p.cmd_use.side_effect = reply
        await self.refresh()
        self.assertEqual(p._state["stamina"], 36)
        await p._tick_one()
        p.cmd_cast.assert_awaited_once()

    async def test_throttled_direct_potion(self):
        p = self.p
        self.assertTrue(await p._try_stamina_potion(allow_without_shortage=True))
        p._state["next_cast_at"] = 0
        await p._tick_one()
        p.cmd_cast.assert_awaited_once()
        self.assertEqual(p._state["stamina"], 35)

    async def test_new_shortage_needs_new_confirmation(self):
        p = self.p
        await self.refresh()
        p._state.update(last_shortage_ts=time.time()+1, stamina_shortage_ts=time.time()+1,
                        next_cast_at=0, stamina=35)
        await p._tick_one()
        p.cmd_cast.assert_not_awaited()

    async def test_insufficient_even_with_potion(self):
        p = self.p
        p.conf.update(stamina_cost=40)
        await self.refresh()
        self.assertEqual(p._state["stamina"], 35)
        await p._tick_one()
        p.cmd_cast.assert_not_awaited()

    async def test_free_and_potion_only_one(self):
        self.bag(13, 17)
        await self.refresh()
        self.p.cmd_use.assert_awaited_once_with("17")
        await self.p._tick_one()
        self.p.cmd_cast.assert_awaited_once()

    async def test_starhole_fresh_bag_out(self):
        p = self.p
        p.conf.update(fishing_mode="starhole")
        self.bag(25)
        p.cmd_starhole_charm = AsyncMock(return_value=True)
        await self.refresh()
        p.cmd_starhole_charm.assert_awaited_once_with("rotate")
        self.assertEqual(p.starhole_phase(), "rotate")

    async def test_starhole_active_free(self):
        p = self.p
        p.conf.update(fishing_mode="starhole")
        p._state.update(free_cast=True, free_cast_item_id="17", item_uses={"17": 2},
                        next_cast_at=time.time()+5000)
        await p._tick_one()
        p.cmd_cast.assert_awaited_once()

    async def test_stale_receipt_new_cast(self):
        p = self.p
        async def reply(iid):
            p._state.update(last_cast_ts=time.time(), phase="wait_bite", next_cast_at=123)
            return True
        p.cmd_use.side_effect = reply
        await self.refresh()
        self.assertEqual(p._state["phase"], "wait_bite")
        self.assertEqual(p._state["next_cast_at"], 123)
        self.assertEqual(p._state["stamina"], 5)
