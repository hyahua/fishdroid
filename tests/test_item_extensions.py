"""Only mock accounts, local disposable config, optional original signed distribution."""
import asyncio
import base64
import hashlib
import json
import os
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import AsyncMock, patch

from aiohttp import ClientSession
from app import item_catalog
from app.main import ConsolePlugins
from app.item_policy import get_item_policy
import test_runtime as t
from test_plugins import pack

A, B, G = t.A, t.B, t.G
adapter = sys.modules[ConsolePlugins.__bases__[0].__module__]
ORIGINAL = Path(os.environ.get("ITEMS_ZIP", "no-package"))


class Items(unittest.IsolatedAsyncioTestCase):
    setUp = t.RuntimeTest.setUp

    async def asyncSetUp(self):
        p = self.p
        # Python 3.10 的异步测试上下文不会继承同步 setUp 中设置的账号。
        p._UIN.set(A)
        p._all_uins = lambda: [A, B]
        p.plugins = self.h = ConsolePlugins(p, self.root)
        p._state.update(last_bag_ts=time.time(), stamina_shortage_ts=time.time())
        p.fishing_mode = lambda: "invert"
        self.addAsyncCleanup(self.close_host)
        self.h.start()
        self.h.child = AsyncMock(side_effect=AssertionError("unexpected install task"))

    async def close_host(self):
        await self.h.close()

    def add(self, key, held):
        info = item_catalog.get(key)
        row = dict(id=key, held=held, name=info[0], effect=info[3])
        self.p._state["items"].append(row)
        return row

    def raw(self, name="sample", **options):
        spec = dict(api_version=4, min_core_version="6.2.0", events=["on_panel"],
                    permissions=["read_bag", "use_item", "panel", "control_stamina"],
                    item_rules={"2":{"reserve":"$keep", "only":"invert"}, "16":{"overflow":True}},
                    schema={"keep":dict(type="integer", default=3)})
        spec.update(options)
        return pack("return {}", name=name, **spec)

    async def install(self, raw, accounts=None, trusted=True, **opts):
        sha = hashlib.sha256(raw).hexdigest()
        if trusted:
            self.h.root.mkdir(exist_ok=True)
            with (self.h.root/"trusted.sha256").open("a") as f:
                f.write(sha+"\n")
        data = dict(zip=base64.b64encode(raw).decode())
        m = (await self.h.change(dict(action="inspect", **data)))["manifest"]
        await self.h.change(dict(action="install", confirm=sha, **data))
        self.assertFalse(self.h.config[m["id"]]["enabled"])
        await self.h.change(dict(action="save", id=m["id"], confirm=sha,
                                 config=dict(enabled=True, accounts=accounts or [A], **opts)))
        return m

    async def restart(self):
        await self.h.close()
        self.p.VERSION = getattr(self, "restart_version", "7.10.42")
        self.p.plugins = self.h = ConsolePlugins(self.p, self.root)
        self.h.child = AsyncMock(side_effect=AssertionError("install task during restore"))
        self.h.start()

    async def test_limits_and_restore(self):
        x = self.add(2, 3)
        self.assertTrue(self.p._can_auto_use(x))
        await self.install(self.raw(), [A, B], overrides={B:{"keep":0}})
        self.assertFalse(self.p._can_auto_use(x))
        self.assertEqual(self.h.item_source(B)["2"]["reserve"], 0)
        x["held"] = 4
        self.assertTrue(self.p._can_auto_use(x))
        self.p.fishing_mode = lambda:"rotate"
        self.assertFalse(self.p._can_auto_use(x))
        await self.restart()
        self.assertFalse(self.p._can_auto_use(x))
        await self.h.change(dict(action="disable_all"))
        self.assertTrue(self.p._can_auto_use(x))

    async def test_permissions(self):
        for k in ({"item_rules":{"104":{"reserve":1}}}, {"item_rules":{"2":{"overflow":True}}},
                  {"item_rules":{"2":{"reserve":-1}}}, {"item_rules":{"2":{"reserve":True}}},
                  {"item_rules":{"2":{"reserve":"$no"}}}, {"min_core_version":"6.1.1"},
                  {"permissions":["panel","read_bag","use_item"]}):
            with self.subTest(k=k), self.assertRaises(ValueError):
                self.h.inspect(self.raw(**k))
        m = await self.install(self.raw(), groups={A:[]})
        self.assertIsNone(self.h.item_source(A))
        with self.assertRaises(ValueError):
            await self.h.change(dict(action="save", id=m["id"], confirm=m["sha256"],
                                     config={"settings":{"keep":100000}}))

    async def test_context_permissions(self):
        for need in ({"future":1}, {"item_rules":2}, {"item_context":True}):
            with self.assertRaises(ValueError):
                self.h.inspect(self.raw(requires_capabilities=need))
        self.assertEqual(self.h.view()["capabilities"]["item_context"], 2)
        self.p._state["usage_524"] = {"2":{"count":3,"secret":"ignored"}}
        await self.install(self.raw(events=["before_item_use"], requires_capabilities={"item_context":1}))
        with patch.object(self.h,"rpc",new_callable=AsyncMock) as rpc:
            rpc.return_value={"result":{}, "state":{}}
            await self.h.dispatch("before_item_use", A, {"item":"2"})
            ctx=rpc.await_args.args[0]["context"]["data"]["item_context"]
            self.assertEqual(ctx["usage"]["2"]["count"],3)
            self.assertNotIn("secret",ctx["usage"]["2"])
            self.assertEqual(ctx["mode"],"invert")

    async def test_late_account_registration(self):
        await self.install(self.raw())
        await self.h.close()
        self.p._all_uins = lambda:[]
        self.p.plugins = self.h = ConsolePlugins(self.p, self.root)
        self.assertFalse(self.h.item_sources)
        self.p._all_uins = lambda:[A]
        self.h.start()
        self.assertIsNotNone(self.h.item_source(A))

    async def test_conflict_per_account(self):
        await self.install(self.raw(), [A, B])
        await self.install(self.raw("other"))
        self.assertIsNone(self.h.item_source(A))
        self.assertTrue(self.h.item_source(B))
        self.assertIn("冲突", self.h.item_status["other"])
        await self.h.change(dict(action="remove", id="other"))
        self.assertTrue(self.h.item_source(A))

    async def test_overflow_and_cooldown(self):
        await self.install(self.raw())
        x = self.add(16, 3)
        def choose():
            return self.p._best_stamina_item([x], 0, 100, 15, allow_without_shortage=True)
        self.assertTrue(choose())
        self.p._state["stamina_overflow_used"] = True
        self.assertIsNone(choose())
        self.p._state["usage_524"] = {"16":dict(blocked_until=time.time()+120)}
        self.assertFalse(self.p._item_allowed("16"))

    async def test_unreviewed_package_not_loaded(self):
        m = await self.install(self.raw("better_items", memory_binding=True))
        self.assertNotIn("memory_binding", m)
        self.assertIsNone(self.h.legacy)

    @unittest.skipUnless(ORIGINAL.is_file(), "set ITEMS_ZIP to the reviewed release")
    async def test_unmodified_legacy(self):
        m = await self.install(ORIGINAL.read_bytes(), trusted=False)
        self.assertTrue(m["memory_binding"] and m["signed"])
        self.assertTrue(self.h.legacy_active(A), self.h.item_status)
        self.assertFalse(self.h.legacy_active(B))
        self.assertIn("twinOption", self.h.item_script)
        self.assertFalse(self.h.patch_pending)
        store = get_item_policy(self.p)
        x = self.add(2, 8)
        r = self.h.legacy.rule(store, A, 2)
        r.update(reserve=8)
        self.assertEqual(store.set_items(A, {"2":dict(better=r)}), ["2"])
        self.assertFalse(self.p._can_auto_use(x))
        await self.h.dispatch("on_panel", A, only=m["id"])
        self.assertIn("已接管", self.h.cards[m["id"]])
        self.h.child.assert_not_called()
        await self.restart()
        self.assertTrue(self.h.legacy_active(A), self.h.item_status)
        self.assertFalse(self.p._can_auto_use(x))
        self.h.child.assert_not_called()
        await self.h.change(dict(action="remove", id=m["id"]))
        self.assertTrue(self.p._can_auto_use(x))
        self.assertIsNone(self.h.item_script)

    @unittest.skipUnless(ORIGINAL.is_file(), "set ITEMS_ZIP to the reviewed release")
    async def test_restore_smallest_first(self):
        await self.install(ORIGINAL.read_bytes(), trusted=False)
        p = self.p
        p._item_mode = lambda _: "use"
        p.conf.update(spirit_cap=1000, karma_cap=1000)
        p._state.update(items=[], phase="cooldown", values_ts=time.time(), spirit=910, karma=921)
        store = get_item_policy(p)
        keep = self.h.legacy.rule(store, A, 63)
        keep.update(reserve=2)
        store.set_items(A, {"63":dict(mode="use",better=keep)})
        self.add(64, 3)
        self.add(62, 1)
        small = self.add(63, 4)
        self.add(49, 5)
        sent = []
        async def confirmed(iid):
            sent.append(iid)
            if iid == "63":
                p._state["spirit"] += 10  # 回执已入账
            return True
        p.cmd_use = confirmed
        await p._decide(dict(spirit=910, karma=921), allow_refresh=False)
        self.assertEqual(sent, ["49", "49", "63", "63", "62", "64"])
        self.assertEqual(small["held"], 2)
        self.assertEqual((p._state["spirit"], p._state["karma"]), (1000, 981))

    @unittest.skipUnless(ORIGINAL.is_file(), "set ITEMS_ZIP to the reviewed release")
    async def test_repeated_restore_receipts(self):
        await self.install(ORIGINAL.read_bytes(), trusted=False)
        p = self.p
        p._item_mode = lambda _: "use"
        p.conf.update(spirit_cap=1000, karma_cap=1000)
        for resource, iid, initial, expected in (
                ("spirit", 63, 940, 6), ("karma", 49, 800, 6)):
            for fail in (False, True):
                with self.subTest(resource=resource, fail=fail):
                    p._state.update(items=[], phase="cooldown", values_ts=time.time(),
                                    spirit=1000, karma=1000)
                    p._state[resource] = initial
                    large = self.add(64, 3)
                    small = self.add(iid, 10)
                    p.cmd_use = AsyncMock(side_effect=[True, False]) if fail else AsyncMock(return_value=True)
                    await p._decide(dict(spirit=p._state["spirit"], karma=p._state["karma"]),
                                    allow_refresh=False)
                    self.assertEqual([a.args[0] for a in p.cmd_use.await_args_list],
                                     [str(iid)] * (2 if fail else expected))
                    used = 1 if fail else expected
                    self.assertEqual(small["held"], 10 - used)
                    self.assertEqual(large["held"], 3)
                    self.assertEqual(p._state[resource], initial + used * (10 if iid == 63 else 30))

    @unittest.skipUnless(ORIGINAL.is_file(), "set ITEMS_ZIP to the reviewed release")
    async def test_legacy_api_and_twin(self):
        await self.install(ORIGINAL.read_bytes(), trusted=False)
        p = self.p
        p.conf.update(webui_host="127.0.0.1", webui_port=0, webui_enable=True, webui_token="")
        await p._start_webui()
        self.addAsyncCleanup(p._stop_webui)
        url = "http://127.0.0.1:"+str(p._web_runner.addresses[0][1])
        async with ClientSession() as c:
            async with c.get(url+"/assets/item-list.js") as res:
                self.assertIn("twinOption", await res.text())
            async with c.get(url+"/api/items?uin="+A) as res:
                data = await res.json()
                self.assertTrue(data["better_active"])
                rule = next(r["better"] for r in data["items"] if r["id"]==48)
            rule["twin"] = True
            for user, status in [(A,200),(B,409)]:
                async with c.post(url+"/api/items", json=dict(uin=user, items={"48":{"better":rule}})) as res:
                    self.assertEqual(res.status, status, await res.text())
            rule["reserve"] = -5
            async with c.post(url+"/api/items", json=dict(uin=A,items={"48":{"better":rule}})) as res:
                self.assertEqual(res.status,400)
        self.assertTrue(p._item_hook("twin_on"))
        p._apply_cooldown_skip = lambda *a:None
        p._item_hook("arm_twin")
        p._send = AsyncMock(return_value=True)
        p.cast_command = lambda act:"抛竿"
        self.assertTrue(await p.cmd_cast(reason="auto.cast",action="normal"))
        self.assertEqual(p._send.await_args.args[1], "抛竿 双生")
        await p._process_received(t.event("双生冷却剩余30秒"))
        self.assertTrue(p._item_hook("twin_wait"))

    @unittest.skipUnless(ORIGINAL.is_file(), "set ITEMS_ZIP to the reviewed release")
    async def test_conflicting_layout_and_tamper(self):
        with patch.object(adapter,"legacy_ui",side_effect=ValueError("layout")):
            m = await self.install(ORIGINAL.read_bytes(), trusted=False)
            self.assertIsNone(self.h.item_source(A))
            self.assertIn("回退", self.h.item_status[m["id"]])
        self.h.path(m).write_bytes(b"broken")
        await self.restart()
        self.assertIsNone(self.h.item_source(A))
        self.h.child.assert_not_called()
