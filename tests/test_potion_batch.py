"""Isolated per-account mode contracts and synthetic OneBot receipts."""
import asyncio
import time
import unittest
from unittest.mock import AsyncMock, patch

import test_item_extensions as fixture
import test_market_compat as market
from app import managed_items as rules, item_catalog
from app.item_policy import get_item_policy
from app.potion_batch import first_potion

A, B = fixture.A, fixture.B
COMBO = dict(id="first_or_rotate", label="编织第一竿或星孔轮转",
             any_of=["weave_first", "starhole_rotate"])


class Batch(unittest.IsolatedAsyncioTestCase):
    setUp = fixture.Items.setUp
    close_host = fixture.Items.close_host
    raw = fixture.Items.raw
    native = market.Registrations.native
    install = fixture.Items.install
    restart = fixture.Items.restart
    add = fixture.Items.add

    async def asyncSetUp(self):
        await fixture.Items.asyncSetUp(self)
        p = self.p
        p.conf.update(item_use_enabled=True, stamina_batch_enable=True, min_send_interval=0.5)
        p._item_mode = lambda _: "use"
        p._cast_cost = lambda: 15
        p._state.update(phase="cooldown", last_cast_ts=time.time()-30, items=[], stamina=10,
                        stamina_max=169, stamina_ts=time.time())

    def package(self, options):
        return self.native(requires_capabilities=dict(host_bindings=1, item_rules=2, item_mode_options=1),
                           item_rules=dict(version=2, source="item_policy", restore="smallest_first",
                                           followups=["guiyuan_twin","wangji_weave_twin"], mode_options=options))

    def set_rule(self, uid, iid, **flags):
        store = get_item_policy(self.p)
        value = dict(rules.rule(store, uid, iid), **flags)
        store.set_items(uid, {str(iid):dict(better=value)}, scope="default" if uid=="*" else "account")

    async def test_modes_restart_and_account_inheritance(self):
        for bad in ([], [COMBO,COMBO], [dict(COMBO, any_of=["anything"])],
                    [dict(COMBO,id="invert")], [dict(COMBO,script="bad")],
                    [dict(COMBO, label="")], [dict(COMBO, id="__proto__")]):
            with self.assertRaises(ValueError):
                self.h.inspect(self.package(bad))
        await self.install(self.package(rules.DEFAULT_OPTIONS + [COMBO]), [A,B])
        p = self.p
        self.add(6,2)
        self.set_rule("*",6,only=COMBO["id"])
        self.set_rule(B,6,only=["custom","invert","rotate"])
        store = get_item_policy(p)
        self.assertNotEqual(rules.rule(store,A,6), rules.rule(store,B,6))
        await self.restart()
        for mode, stage, allowed in (("weave","weave",True), ("weave","drain",False),
                                     ("starhole","rotate",True), ("starhole","invert",False),
                                     ("invert","invert",False)):
            p.fishing_mode = lambda: mode
            p.starhole_phase = p.weave_phase = lambda: stage
            self.assertEqual(p._item_allowed(6), allowed)
            self.assertEqual(rules.panel(p,A)["better_rules"]["6"]["mode_blocked"], not allowed)
        self.set_rule(A,6,only="")
        self.assertTrue(p._item_allowed(6))
        store.set_items(A,{"6":{"mode":"inherit"}})
        self.assertFalse(p._item_allowed(6))
        with self.assertRaises(ValueError):
            self.set_rule(A,6,only=["invert","removed"])
        self.h.entries["sample"]["item_rules"].pop("mode_options")
        self.assertTrue(rules.panel(p,A)["better_rules"]["6"]["mode_invalid"])
        self.assertFalse(p._item_allowed(6))
        self.assertEqual(rules.rule(store,A,6)["only"], COMBO["id"])
        await self.h.change(dict(action="disable_all"))
        self.assertFalse(p._item_allowed(6))

    async def test_context_v2(self):
        await self.install(self.raw(events=["before_item_use"], requires_capabilities={"item_context":2}))
        with patch.object(self.h, "rpc", new_callable=AsyncMock) as rpc:
            rpc.return_value = {"result":{}, "state":{}}
            await self.h.dispatch("before_item_use", A, {"item":"6"})
            ctx = rpc.await_args.args[0]["context"]["data"]["item_context"]
            self.assertEqual(ctx["version"], 2)
            self.assertIn("stage", ctx)
            self.assertEqual(ctx["batch"], dict(enabled=True, target=100, active=False, confirmed=0))

    async def receipt(self, iid, mid, previous=None):
        for _ in range(160):
            current = self.p._receipts.get(A)
            if current and current is not previous:
                break
            await asyncio.sleep(.01)
        self.assertIsNotNone(current)
        self.assertIsNot(previous, current)
        self.assertEqual(current[0], str(iid))
        event = fixture.t.event("成功使用了「"+item_catalog.name_of(iid)+"」。", mid=mid)
        if previous:
            self.p._receive_item(fixture.t.event(event.message_str, mid=mid-1))
            self.assertFalse(current[-1].done())
        self.p._receive_item(event)
        return current

    async def test_batch_confirmation_does_not_consume_twice(self):
        await self.install(self.native())
        self.add(6,6)
        self.set_rule(A,6,reserve=5)
        p = self.p
        task = asyncio.create_task(p._decide({},allow_refresh=False))
        try:
            await asyncio.sleep(.1)
            p._receive_item(fixture.t.event("确认使用「凝露」吗?(回复「是」确认)", mid=801))
            await asyncio.sleep(.65)
            self.assertEqual(self.hub.send_group_msg.await_count, 2)
            self.assertIn("是", str(self.hub.send_group_msg.await_args))
            self.assertEqual(p._state["stamina"], 10)
            await self.receipt(6,802)
            await asyncio.wait_for(task,2)
            self.assertEqual(self.hub.send_group_msg.await_count, 2)
            self.assertEqual(p._find_item("6")["held"], 5)
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)

    async def test_real_receipts_repeat_and_no_reentry(self):
        await self.install(self.native())
        p = self.p
        self.add(6,7)
        self.set_rule(A,6,reserve=5)
        self.add(13,2)
        self.add(1,2)
        self.add(14,2)
        task = asyncio.create_task(p._decide({},allow_refresh=False))
        try:
            last = await self.receipt(6,1)
            self.assertFalse(await p.cmd_use("1"))
            last = await self.receipt(6,2,last)
            await self.receipt(1,3,last)
            self.assertTrue(await asyncio.wait_for(task,2))
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)
        self.assertEqual(p._state["stamina"],100)
        self.assertEqual(p._find_item(6)["held"],5)
        self.assertEqual(p._state["usage_524"]["6"]["count"],2)
        self.assertIn("invert_potion_resume", p._state)
        self.assertEqual(self.hub.send_group_msg.await_count,3)
        self.assertFalse(p._item_allowed("13"))

    async def test_plain_batch_and_bounds(self):
        p = self.p
        self.add(6,2)
        self.add(13,1)
        self.add(1,1)
        p.cmd_use = AsyncMock(return_value=True)
        self.assertTrue(await p._try_stamina_potion())
        self.assertEqual([c.args[0] for c in p.cmd_use.await_args_list], ["6","6","1"])
        self.assertEqual(p._state["stamina"],100)
        self.assertFalse(p._potion_batches)
        self.assertTrue(p._state["cast_pending"])

    async def test_single_salt_outside_batch_target_and_starhole(self):
        await self.install(self.native())
        p = self.p
        p.fishing_mode = lambda: "starhole"
        p.starhole_phase = lambda: "invert"
        p._state.update(stamina=5, stamina_max=150)
        salt = self.add(15,1)
        self.set_rule(A,15,reserve=1)
        self.assertFalse(p._has_usable_stamina_items())
        salt["held"] = 2
        self.assertTrue(p._has_usable_stamina_items())
        self.assertTrue(p._item_work_available({}))
        task = asyncio.create_task(p._decide({},allow_refresh=False))
        try:
            await self.receipt(15, 1)
            self.assertFalse(p._potion_batches)
            self.assertTrue(await asyncio.wait_for(task,2))
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)
        self.assertEqual((p._state["stamina"],salt["held"]), (125,1))
        self.hub.send_group_msg.assert_awaited_once()

    async def test_single_marrow_respects_plugin_overflow_and_reserve(self):
        await self.install(self.native())
        p = self.p
        row = self.add(16,2)
        p.cmd_use = AsyncMock(return_value=True)
        self.set_rule(A,16,reserve=1,overflow=False)
        self.assertFalse(await p._try_stamina_potion())
        self.set_rule(A,16,reserve=1,overflow=True)
        with patch.dict(p._state,stamina_overflow_used=True):
            self.assertFalse(await p._try_stamina_potion())
        self.assertTrue(await p._try_stamina_potion())
        p.cmd_use.assert_awaited_once_with("16")
        self.assertEqual((p._state["stamina"],row["held"]), (250,1))
        self.assertTrue(p._state["stamina_overflow_used"])
        self.assertTrue(p._state["cast_pending"])

    async def test_large_target_never_batches_large_potions(self):
        p = self.p
        p.conf.update(stamina_batch_target=600)
        p._state["stamina_max"] = 620
        salt = self.add(15,3)
        self.add(16,2)
        p.cmd_use = AsyncMock(return_value=True)
        self.assertTrue(await p._try_stamina_potion())
        p.cmd_use.assert_awaited_once_with("15")
        self.assertEqual((p._state["stamina"],salt["held"]), (130,2))

    async def test_mixed_bag_only_batches_small_potions(self):
        p = self.p
        p.conf.update(stamina_batch_target=400)
        p._state["stamina_max"] = 500
        salt = self.add(15,2)
        self.add(16,1)
        self.add(6,2)
        self.add(14,1)
        p.cmd_use = AsyncMock(return_value=True)
        p.cmd_bag = AsyncMock()
        self.assertTrue(await p._decide({},allow_refresh=False))
        self.assertEqual([c.args[0] for c in p.cmd_use.await_args_list], ["6","6","14"])
        self.assertEqual((p._state["stamina"],salt["held"]), (110,2))
        p.cmd_bag.assert_not_awaited()

    async def test_small_reserve_does_not_block_single_large_potion(self):
        await self.install(self.native())
        p = self.p
        self.add(6,1)
        self.set_rule(A,6,reserve=1)
        self.add(15,2)
        p.cmd_use = AsyncMock(return_value=True)
        self.assertTrue(await p._try_stamina_potion())
        p.cmd_use.assert_awaited_once_with("15")

    async def test_no_fallback_after_veto_and_single_respects_hooks(self):
        p = self.p
        self.add(15,2)
        small = self.add(6,1)
        p.cmd_use = AsyncMock(return_value=True)
        self.h.subs.update(before_item_plan=["mock"], before_item_use=["mock"])
        self.h.dispatch = AsyncMock(side_effect=[dict(items=[]),dict(items=[]),{},dict(block=True)])
        self.assertFalse(await p._try_stamina_potion())
        small["held"] = 0
        self.assertFalse(await p._try_stamina_potion())
        self.assertFalse(await p._try_stamina_potion())
        self.assertEqual(self.h.dispatch.await_count,4)
        p.cmd_use.assert_not_awaited()

    async def test_single_stock_validation_and_game_cap(self):
        p = self.p
        salt = self.add(15,2)
        p.cmd_use = AsyncMock(return_value=True)
        with patch.dict(p._state,stamina_max=100):
            self.assertFalse(await p._try_stamina_potion())
        with patch.dict(salt,effect=item_catalog.get(6)[3]):
            self.assertFalse(await p._try_stamina_potion())
        p._state["items"].append(dict(salt))
        self.assertFalse(await p._try_stamina_potion())
        p.cmd_use.assert_not_awaited()

    async def test_single_timeout_blocks_another_potion_same_cast(self):
        p = self.p
        self.add(15,1)
        with patch("app.runtime_524.item_timeout", return_value=.03):
            self.assertFalse(await p._try_stamina_potion())
            self.add(6,2)
            self.assertFalse(await p._decide({},allow_refresh=False))
        self.assertEqual(p._state["stamina"],10)
        self.hub.send_group_msg.assert_awaited_once()

    async def test_reserve_cooldown_and_daily(self):
        await self.install(self.native())
        p = self.p
        for iid, flags in ((6,dict(reserve=5)),(13,dict(daily=1)),(1,dict(cooldown=3600))):
            self.add(iid,6)
            self.set_rule(A,iid,**flags)
        p.conf.update(stamina_batch_target=160)
        async def use(iid):
            p._mark_usage(iid,True)
            return True
        p.cmd_use = AsyncMock(side_effect=use)
        self.assertTrue(await p._try_stamina_potion())
        self.assertEqual(p._state["stamina"],110)
        self.assertEqual(p.cmd_use.await_count,3)
        self.assertFalse(p._item_allowed("6"))

    async def test_stops_on_failure(self):
        p = self.p
        self.add(6,5)
        p.cmd_use = AsyncMock(side_effect=[True,False])
        self.assertTrue(await p._try_stamina_potion())
        self.assertEqual(p.cmd_use.await_count,2)
        self.assertEqual(p._state["stamina"],30)
        self.assertEqual(p._find_item(6)["held"],4)
        self.assertFalse(p._potion_batches)

    async def test_shortage_and_guard_cases(self):
        p = self.p
        row = self.add(6,2)
        p.cmd_use = AsyncMock(return_value=True)
        for field,value in (("stamina_shortage_ts",0),("stamina",None),("stamina",16),
                            ("phase","wait_bite"), ("stamina_max",25)):
            with patch.dict(p._state,{field:value}):
                self.assertFalse(await p._try_stamina_potion(),field)
        for key,value in (("dry_run",True),("item_use_enabled",False),("stamina_batch_target",29),
                          ("stamina_batch_target",0),("stamina_batch_target",10000)):
            with patch.dict(p.conf,{key:value}):
                self.assertFalse(await p._try_stamina_potion(),key)
        with patch.object(p,"effective_mode",return_value="rotate"):
            self.assertFalse(await p._try_stamina_potion())
        for value in (None,0,False):
            row["held"] = value
            self.assertFalse(await p._try_stamina_potion())
        p.cmd_use.assert_not_awaited()

    async def test_stops_on_phase_or_bag_change(self):
        p = self.p
        self.add(6,5)
        p.fishing_mode = lambda:"weave"
        p.weave_phase = lambda:"drain"
        async def change(iid):
            p.weave_phase = lambda:"weave"
            p._state["items"] = []
            return True
        p.cmd_use = AsyncMock(side_effect=change)
        await p._try_stamina_potion()
        p.cmd_use.assert_awaited_once()
        self.assertEqual(p._state["stamina"],30)

    async def test_provider_filter_and_server_stamina(self):
        p = self.p
        self.add(6,4)
        self.add(1,2)
        self.h.subs.update(before_item_plan=["mock"], before_item_use=["mock"])
        self.h.dispatch = AsyncMock(side_effect=[dict(items=["1"]),{}])
        async def change(iid):
            p._mark_stamina(89,169,source="record")
            return True
        p.cmd_use = AsyncMock(side_effect=change)
        self.assertTrue(await p._try_stamina_potion())
        self.assertEqual(p._state["stamina"],89)
        p.cmd_use.assert_awaited_once_with("1")
        self.assertEqual(self.h.dispatch.await_count,2)

    async def test_config_and_modes_over_http(self):
        from aiohttp import ClientSession
        await self.install(self.package(rules.DEFAULT_OPTIONS + [COMBO]), [A,B])
        p = self.p
        p.conf.update(webui_host="127.0.0.1", webui_port=0, webui_enable=True, webui_token="",
                      stamina_batch_enable=False)
        await p._start_webui()
        self.addAsyncCleanup(p._stop_webui)
        base = "http://127.0.0.1:"+str(p._web_runner.addresses[0][1])
        async with ClientSession() as client:
            async def api(path, body=None):
                async with client.request("POST" if body else "GET", base+path, json=body) as resp:
                    self.assertEqual(resp.status, 200, await resp.text())
                    return await resp.json()
            cfg = await api("/api/config")
            self.assertTrue(cfg["values"]["bag_auto_page"])
            self.assertEqual(sum(k["key"]=="bag_auto_page" for k in cfg["account_fields"]),1)
            await api("/api/config", dict(bag_auto_page=False,accounts={A:dict(bag_auto_page=True)}))
            accounts = {r["uin"]:r for r in (await api("/api/config"))["accounts"]}
            self.assertTrue(accounts[A]["bag_auto_page"])
            self.assertFalse(accounts[B]["bag_auto_page"])
            self.assertTrue(p.bag_auto_page)
            await api("/api/config",dict(account_reset={A:["bag_auto_page"]}))
            self.assertFalse(p.bag_auto_page)
            self.assertFalse(cfg["values"]["stamina_batch_enable"])
            self.assertEqual(cfg["schema"]["stamina_batch_target"]["default"],100)
            self.assertEqual(sum(k["key"]=="stamina_batch_target" for k in cfg["account_fields"]),1)
            await api("/api/config", dict(stamina_batch_target=90,
                      accounts={A:dict(stamina_batch_enable=True, stamina_batch_target=80)}))
            cfg = {r["uin"]:r for r in (await api("/api/config"))["accounts"]}
            self.assertTrue(cfg[A]["stamina_batch_enable"])
            self.assertFalse(cfg[B]["stamina_batch_enable"])
            self.assertEqual([cfg[u]["stamina_batch_target"] for u in (A,B)], [80,90])
            await api("/api/config",dict(account_reset={A:["stamina_batch_enable","stamina_batch_target"]}))
            self.assertEqual((p.stamina_batch_enable,p.stamina_batch_target),(False,90))
            rows = await api("/api/items?uin="+A)
            self.assertIn(COMBO,rows["mode_options"])
            rule = next(r["better"] for r in rows["items"] if r["id"]==6)
            rule["only"] = COMBO["id"]
            await api("/api/items",dict(uin=A,items={"6":{"better":rule}}))
            self.assertEqual(rules.rule(get_item_policy(p),A,6)["only"],COMBO["id"])

    async def test_timeout_does_not_restart_same_cast(self):
        p = self.p
        self.add(6,4)
        self.add(13,4)
        self.add(15,2)
        with patch("app.runtime_524.item_timeout", return_value=.03):
            self.assertFalse(await p._try_stamina_potion())
        self.assertFalse(await p._decide({},allow_refresh=False))
        self.assertEqual(p._state["stamina"],10)
        self.assertFalse(p._potion_batches)
        self.hub.send_group_msg.assert_awaited_once()

    async def test_disable_in_queue_and_reject_duplicate_stock(self):
        p = self.p
        row = self.add(6,3)
        p._state["items"].append(dict(row))
        self.assertFalse(await p._try_stamina_potion())
        p._state["items"].pop()
        p._state["last_send_ts"] = time.time()
        task = asyncio.create_task(p._try_stamina_potion())
        await asyncio.sleep(.05)
        self.assertTrue(p._potion_batches)
        p.conf.update(stamina_batch_enable=False)
        self.assertFalse(await asyncio.wait_for(task,2))
        self.hub.send_group_msg.assert_not_awaited()

    async def test_exact_cap_and_overflow_lock(self):
        p = self.p
        self.add(6,7)
        p._state["stamina_max"]=50
        p.cmd_use=AsyncMock(return_value=True)
        self.assertTrue(await p._try_stamina_potion())
        self.assertEqual(p._state["stamina"],50)
        p._state.update(stamina=10,stamina_shortage_ts=time.time(),potion_try_ts=0,last_cast_ts=time.time())
        p.conf.update(stamina_overflow_enable=True,stamina_overflow_max=100,stamina_batch_target=85)
        self.assertTrue(await p._try_stamina_potion())
        self.assertEqual(p._state["stamina"],70)
        self.assertTrue(p._state["stamina_overflow_used"])

    async def test_planner_matches_exhaustive_oracle(self):
        from itertools import product
        from random import Random
        rnd=Random(7114)
        for _ in range(300):
            start=rnd.randrange(16)
            cap=rnd.randrange(30,200)
            target=rnd.randrange(20,280)
            choices={str(i):(g,rnd.randrange(4),cap if rnd.randrange(2) else 999)
                     for i,g in enumerate([20,30,50,60])}
            def value(qty):
                total=start
                for (gain,_,limit),count in zip(choices.values(),qty):
                    for _ in range(count):
                        if total>cap or total+gain>min(target,limit):
                            return (-1,())
                        total+=gain
                return total,qty
            _, best=max(value(qty) for qty in product(*(range(n+1) for _,n,_ in choices.values())))
            self.assertEqual(first_potion(choices,start,cap,target),
                             next((i for i,n in zip(choices,best) if n),None))
