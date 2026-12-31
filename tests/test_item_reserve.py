"""Account-scoped stock guards. Never connect to a game account."""
import unittest
from unittest.mock import AsyncMock
import test_potion_batch as t
from app import managed_items as rules, item_catalog
from app.item_policy import get_item_policy

ACTION = dict(id="stock", label="批量保留", categories=["consumable","charm","bait"],
              field="reserve", offset=-1, minimum=1)


class Reserve(unittest.IsolatedAsyncioTestCase):
    setUp = t.Batch.setUp
    asyncSetUp = t.Batch.asyncSetUp
    close_host = t.Batch.close_host
    raw = t.Batch.raw
    native = t.Batch.native
    install = t.Batch.install
    set_rule = t.Batch.set_rule
    add = t.Batch.add

    def package(self, actions=None):
        return self.native(requires_capabilities=dict(host_bindings=1, item_rules=2, item_reserve=1),
                           item_rules=dict(version=2, source="item_policy", restore="smallest_first",
                                           followups=["guiyuan_twin","wangji_weave_twin"],
                                           reserve_actions=[ACTION] if actions is None else actions))

    async def test_declarations(self):
        for bad in ([], [ACTION,ACTION], [dict(ACTION, field="mode")], [dict(ACTION, offset=True)],
                    [dict(ACTION, categories=["currency"])], [dict(ACTION, script="bad")]):
            with self.assertRaises(ValueError):
                self.h.inspect(self.package(bad))
        await self.install(self.package(),[t.A])
        self.assertEqual(rules.toolbar(self.h,t.A),[ACTION])
        self.assertEqual(rules.toolbar(self.h,t.B),[])
        self.assertEqual(rules.toolbar(self.h,"*"),[ACTION])

    async def test_limits(self):
        await self.install(self.package(),[t.A])
        ids=item_catalog.list_item_ids()
        self.assertEqual(len(ids),88)
        for iid in ids:
            self.set_rule("*",iid,reserve=max(1,item_catalog.hold_limit(iid)-1))
        for iid, count in [(51,1),(61,1),(50,1),(103,2),(34,9),(104,2),(20,1),(3,9)]:
            self.assertEqual(rules.discard_reserve(self.p,iid),count)
        for bad in (dict(reserve=2),dict(reserve=True),dict(only="invert"),dict(age=5)):
            with self.assertRaises(ValueError):
                self.set_rule(t.A,51,**bad)
        self.set_rule(t.A,51,reserve=0)
        self.assertEqual(rules.discard_reserve(self.p,51),0)
        get_item_policy(self.p).set_items(t.A,{"51":{"mode":"inherit"}})
        self.assertEqual(rules.discard_reserve(self.p,51),1)
        self.h.item_sources.clear()
        self.assertEqual(rules.discard_reserve(self.p,51),0)

    async def discard(self,iid,held):
        await self.install(self.package(),[t.A])
        p=self.p
        p.conf.update(enabled=True, dry_run=False, item_discard_enabled=True)
        p._state.update(discard_bag_verified=True)
        p._item_mode=lambda _: "discard"
        p._send=AsyncMock(return_value=True)
        return self.add(iid,held)

    async def test_discard_surplus(self):
        p=self.p
        await self.discard(34,10)
        self.set_rule(t.A,34,reserve=9)
        self.assertTrue(await p._auto_discard_items())
        req=p._pending_charm()
        self.assertEqual(req["count"],1)
        self.set_rule(t.A,34,reserve=10)
        self.assertFalse(p._discard_allowed(req))

    async def test_charm(self):
        p=self.p
        row=await self.discard(51,1)
        self.set_rule(t.A,51,reserve=1)
        self.assertFalse(await p._auto_discard_items())
        self.set_rule(t.A,51,reserve=0)
        row["equipped"]=True
        self.assertFalse(await p._auto_discard_items())
        row["equipped"]=False
        self.assertTrue(await p._auto_discard_items())
        self.set_rule(t.A,51,reserve=1)
        self.assertFalse(p._discard_allowed(p._pending_charm()))
        self.assertEqual(p._send.await_count,1)

    async def test_special_stock(self):
        await self.install(self.package(),[t.A])
        for iid,keep in ((104,2),(3,9),(20,1),(6,1)):
            self.set_rule(t.A,iid,reserve=keep)
            row=self.add(iid,keep)
            self.assertFalse(self.p._item_allowed(str(iid)),iid)
            row["held"]+=1
            self.assertTrue(self.p._item_allowed(str(iid)),iid)

    async def test_legacy(self):
        await self.install(self.native(),[t.A])
        self.set_rule(t.A,34,reserve=9)
        self.assertEqual(rules.discard_reserve(self.p,34),0)
        with self.assertRaises(ValueError):
            self.set_rule(t.A,51,reserve=1)

    def test_inventory(self):
        s=dict(items=[dict(id=34,held=2)],bag_page=dict(used=1,partial=False))
        self.assertTrue(rules.inventory(s)["complete"])
        self.assertEqual(rules.inventory(s)["limits"]["34"],10)
        s["bag_page"]["partial"]=True
        self.assertFalse(rules.inventory(s)["complete"])
