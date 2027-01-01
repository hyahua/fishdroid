"""Exercise the actual distribution in a temporary console, without protocol delivery."""
import base64
import hashlib
import json
import os
import sys
from pathlib import Path
import unittest
from unittest.mock import patch

import test_item_extensions as fixture
from app.main import ConsolePlugins

A, B, G = fixture.A, fixture.B, fixture.G
folder = Path(os.getenv("MARKET_CURRENT_DIR", "not-supplied"))


class Registrations(unittest.IsolatedAsyncioTestCase):
    setUp = fixture.Items.setUp
    asyncSetUp = fixture.Items.asyncSetUp
    close_host = fixture.Items.close_host
    raw = fixture.Items.raw
    install = fixture.Items.install
    restart = fixture.Items.restart

    def status(self, name):
        return next(r["registration"] for r in self.h.view()["plugins"] if r["manifest"]["id"] == name)

    async def test_registration_survives_host_upgrade(self):
        m = await self.install(self.raw(min_core_version="6.5.0", requires_capabilities={"host_bindings":1},
                             host_bindings={"item_rules":1,"event.on_panel":1}), [A,B],
                             overrides={A:{"keep":4}})
        self.assertEqual(self.status("sample")["takeover"], [A,B])
        await self.restart()
        self.assertEqual(self.h.item_source(A)["2"]["reserve"], 4)
        self.assertEqual(self.status("sample")["state"], "bound")
        await self.install(self.raw("collision"), [A])
        self.assertEqual(self.status("sample")["state"], "partial")
        self.assertEqual(self.status("sample")["takeover"], [B])
        self.assertEqual(self.status("collision")["state"], "fallback")
        await self.h.change(dict(action="remove", id="collision"))
        self.assertEqual(self.status("sample")["state"], "bound")
        await self.h.change(dict(action="save",id="sample",confirm=m["sha256"],config={"groups":{A:[]}}))
        self.assertEqual(self.status("sample")["takeover"], [B])
        self.h.child.assert_not_called()

    def native(self, **kw):
        opts = dict(api_version=5, min_core_version="7.0.1",
                    permissions=["panel","read_bag","use_item","control_bait","control_cast","control_stamina"],
                    requires_capabilities={"host_bindings":1,"item_rules":2,"plugin_ui":1},
                    host_bindings={"item_rules":2,"event.on_panel":1}, schema={},
                    item_rules=dict(version=2, source="item_policy", restore="smallest_first",
                                    followups=["guiyuan_twin","wangji_weave_twin"]))
        return self.raw(**(opts | kw))

    async def arm_native_twin(self):
        from app import managed_items
        from app.item_policy import get_item_policy
        from unittest.mock import AsyncMock
        await self.install(self.native(), [A])
        p = self.p
        self.assertIsNone(self.h.legacy)
        store = get_item_policy(p)
        rule = dict(managed_items.rule(store, A, 48), twin=True)
        store.set_items(A, {"48":dict(better=rule)})
        p._state.update(phase="cooldown", karma=680, casts=9, casts_since_refresh=2)
        p._apply_cooldown_skip = lambda *args: None
        p._item_hook("arm_twin")
        p.cast_command = lambda act: "抛竿 渎神"
        p._send = AsyncMock(return_value=True)
        self.assertTrue(await p.cmd_cast(reason="auto.cast"))
        self.assertEqual(p._send.await_args.args[1], "抛竿 渎神 双生")
        p._state.update(phase="wait_bite", casts=10, casts_since_refresh=3)
        p._item_hook("twin_counted")
        return "鱼竿发出震颤，似乎没有满足某种条件：\n\n**【双生】CD中**(346秒)"

    async def test_native_twin_rejection(self):
        import time
        from app.managed_items import TWIN_KEY
        msg = await self.arm_native_twin()
        p, s = self.p, self.p._state
        now = time.time()
        await p._process_received(fixture.t.event(msg))
        self.assertEqual(s["phase"], "cooldown")
        self.assertTrue(p._item_hook("twin_wait"))
        self.assertAlmostEqual(s["next_cast_at"], now+348, delta=2)
        self.assertEqual((s["karma"], s["casts"], s["casts_since_refresh"]), (680,9,2))
        self.assertNotIn("item_cast_pending", s)
        self.assertFalse(await p.cmd_cast(reason="auto.cast"))
        self.assertEqual(p._send.await_count, 1)
        s[TWIN_KEY]["ready"] = time.time()-1
        self.assertTrue(await p.cmd_cast(reason="auto.cast"))
        self.assertEqual(p._send.await_args.args[1], "抛竿 渎神 双生")
        await p._process_received(fixture.t.event(msg, mid=11))
        self.assertNotIn(TWIN_KEY, s)
        self.assertEqual(p._send.await_count, 2)
        self.assertEqual(s["karma"], 680)

    async def test_native_twin_scheduler_and_early_second_refusal(self):
        import time
        from unittest.mock import AsyncMock
        from app.managed_items import TWIN_KEY
        msg = await self.arm_native_twin()
        p, s = self.p, self.p._state
        p._signin_times = lambda: []
        p._pond_upgrade_due = lambda: False
        for name in ("_maybe_auto_discard", "_maybe_decide_items", "_maybe_equip_bait",
                     "_send_rare_effect_cleanse"):
            setattr(p, name, AsyncMock(return_value=False))
        s.update(stamina=23, stamina_max=174, stamina_ts=time.time(), invert_burst=True)
        ev = fixture.t.event(msg)
        await p._process_received(ev)
        deadline = s["next_cast_at"]
        await p._process_received(ev)
        self.assertEqual(s["next_cast_at"], deadline)
        self.assertFalse(s.get("refresh_stage"))
        await p._tick_one()
        self.assertEqual(p._send.await_count, 1)
        s[TWIN_KEY]["ready"] = s["next_cast_at"] = time.time()-1
        async def rejected(group, cmd, **kwargs):
            self.assertEqual(cmd, "抛竿 渎神 双生")
            await p._process_received(fixture.t.event(msg, mid=99))
            return True
        p._send.side_effect = rejected
        with patch("time.time", return_value=s["last_twin_reject_ts"]):
            await p._tick_one()
        self.assertEqual(p._send.await_count, 2)
        self.assertEqual(s["phase"], "cooldown")
        self.assertNotIn(TWIN_KEY, s)
        self.assertEqual((s["karma"], s["casts"], s["casts_since_refresh"]), (680,9,2))
        await p._tick_one()
        self.assertEqual(p._send.await_count, 2)

    async def test_native_twin_ignores_unrelated_receipts(self):
        import time
        from app.managed_items import TWIN_KEY
        msg = await self.arm_native_twin()
        p, s = self.p, self.p._state
        for i, kwargs in enumerate([dict(owner=B), dict(age=90), dict(group="90000"), dict(bot=B)]):
            await p._process_received(fixture.t.event(msg, mid=i+20, **kwargs))
            self.assertEqual(s[TWIN_KEY]["stage"], "sent")
            self.assertEqual(s["phase"], "wait_bite")
        s["cast_started_ts"] = time.time()
        await p._process_received(fixture.t.event(msg, mid=25))
        self.assertEqual(s[TWIN_KEY]["stage"], "sent")
        self.assertEqual(s["phase"], "wait_bite")

    async def test_native_twin_wangji_cross_account(self):
        import time
        from app import managed_items as rules
        from app.item_policy import get_item_policy
        from unittest.mock import AsyncMock
        await self.install(self.native(), [A])
        p, s = self.p, self.p._state
        store = get_item_policy(p)
        store.set_items(A, {"20":dict(better=dict(rules.rule(store, A, 20), wangji=True))})
        s[rules.TWIN_KEY] = dict(stage="armed", wangji=True, uid=A, group=G, mode="invert")
        s.update(phase="cooldown", karma=680)
        p.cast_command = lambda act: "抛竿"
        p._send = AsyncMock(return_value=True)
        self.assertTrue(await p.cmd_cast(reason="auto.cast"))
        cmd = p._send.await_args.args[1]
        self.assertTrue(cmd.startswith("抛竿 编织 双生"))
        token = p._UIN.set(B)
        try:
            await p._process_received(fixture.t.event("【双生】CD中(32秒)", owner=A))
            self.assertEqual(p._current_uin(), B)
            self.assertNotIn(rules.TWIN_KEY, p._state)
        finally:
            p._UIN.reset(token)
        self.assertEqual(s[rules.TWIN_KEY]["stage"], "retry")
        self.assertAlmostEqual(s["next_cast_at"], time.time()+34, delta=2)
        s[rules.TWIN_KEY]["ready"] = time.time()-1
        self.assertTrue(await p.cmd_cast(reason="auto.cast"))
        self.assertEqual(p._send.await_args.args[1], cmd)
        self.assertEqual(p._send.await_count, 2)

    async def test_batch_potion_stops_at_five(self):
        import time
        from app import managed_items
        from app.item_policy import get_item_policy
        from unittest.mock import AsyncMock
        await self.install(self.native(),[A])
        p = self.p
        p.conf.update(item_use_enabled=True)
        p._item_mode = lambda _: "use"
        p._estimated_stamina = lambda: 9
        p._effective_stamina_max = lambda: 161
        p._cast_cost = lambda: 10
        p._state.update(items=[],phase="cooldown",last_bag_ts=time.time())
        store = get_item_policy(p)
        row = fixture.Items.add(self,15,6)
        rule = dict(managed_items.rule(store,A,15),reserve=5)
        store.set_items(A,{"15":dict(better=rule)})
        p.cmd_use = AsyncMock(return_value=True)
        self.assertTrue(await p._decide(dict(stamina=9, stamina_max=161),allow_refresh=False))
        self.assertEqual(row["held"],5)
        p._state.update(stamina_shortage_ts=time.time(), last_cast_ts=time.time())
        self.assertFalse(await p._decide(dict(stamina=9, stamina_max=161),allow_refresh=False))
        p.cmd_use.assert_awaited_once_with("15")

    async def test_potion_refresh_during_receipt(self):
        import time
        from app import managed_items
        from app.item_policy import get_item_policy
        await self.install(self.native(), [A])
        p = self.p
        p.conf.update(item_use_enabled=True)
        p._item_mode = lambda _: "use"
        p._estimated_stamina = lambda: 3
        p._effective_stamina_max = lambda: 118
        p._cast_cost = lambda: 10
        p._bag_is_stale = lambda: False
        p._state.update(items=[],phase="cooldown",last_bag_ts=time.time())
        store = get_item_policy(p)
        row = fixture.Items.add(self,14,6)
        rule = dict(managed_items.rule(store,A,14),reserve=5)
        store.set_items(A,{"14":dict(better=rule)})
        async def refresh(iid):
            self.assertEqual(iid,"14")
            p._state["items"] = [dict(row,held=4)]
            return True
        p.cmd_use = refresh
        self.assertTrue(await p._try_stamina_potion())
        self.assertEqual(p._find_item("14")["held"],4)
        self.assertFalse(p._item_allowed("14"))

    async def test_managed_potion_reserve_and_duplicate(self):
        import asyncio
        import time
        from app import managed_items
        from app.item_policy import get_item_policy
        await self.install(self.native(), [A,B])
        p = self.p
        p._item_mode = lambda _: "use"
        p._is_active_now = lambda _: False
        store = get_item_policy(p)
        items = p._state["items"] = []
        for iid in (1,6,13,14,15,16):
            item = fixture.Items.add(self, iid, 5)
            item["total"] = 10
            rule = managed_items.rule(store, A, iid)
            store.set_items("*", {str(iid):dict(better=dict(rule,reserve=5))},scope="default")
            for held in (0,1,4,5,6,10,11,None):
                item["held"] = held
                self.assertEqual(p._item_allowed(iid), held in (6,10))
                self.assertEqual(bool(p._best_stamina_item([item],3,300,10)), held in (6,10))
            item["held"] = 5
        self.assertFalse(await p.cmd_use("15"))
        self.hub.send_group_msg.assert_not_awaited()
        items[-2]["held"] = 6
        p._state["last_cast_ts"] = time.time()-10
        task = asyncio.create_task(p.cmd_use("15"))
        for _ in range(80):
            if A in p._receipts:
                break
            await asyncio.sleep(.01)
        self.assertIn(A,p._receipts)
        p._receive_item(fixture.t.event("使用了「沉眠盐」，恢复了 120 点体力。"))
        self.assertTrue(await asyncio.wait_for(task,1))
        self.assertTrue(p._state["potion_receipt_ts"])
        items[-3]["held"] = 7
        self.assertFalse(await p.cmd_use("15"))
        self.assertFalse(await p.cmd_use("14"))
        self.hub.send_group_msg.assert_awaited_once()
        p._state["last_cast_ts"] = time.time()
        items[-2]["held"] = 5
        self.assertFalse(p._item_allowed(15))
        self.assertTrue(p._item_allowed(14))
        items.append(dict(items[-3]))
        self.assertFalse(p._item_allowed(14))

    async def test_native_rules_without_package_identity(self):
        from app import managed_items
        for invalid in [dict(permissions=["panel","read_bag","use_item"]),
                        dict(mode="enhance"), dict(host_bindings=[]),
                        dict(item_rules={"version":2,"source":"custom"})]:
            with self.assertRaises(ValueError):
                self.h.inspect(self.native(**invalid))
        await self.install(self.native(), [A,B])
        self.assertIs(self.h.item_source(A),managed_items)
        self.assertIsNone(self.h.legacy)
        v2 = self.native(version="1.0.1")
        # The fixture is locally trusted, not signed. Each new hash requires consent.
        await self.install(v2,[A,B])
        self.assertEqual(self.status("sample")["takeover"],[A,B])
        await self.install(self.raw("collision"),[A])
        self.assertIsNone(self.h.item_source(A))
        self.assertIs(self.h.item_source(B),managed_items)
        await self.restart()
        self.assertEqual(self.status("sample")["takeover"],[B])
        self.h.child.assert_not_called()

    @unittest.skipUnless(fixture.ORIGINAL.is_file() and os.getenv("ITEMS_V2_ZIP"), "signed upgrade pair")
    async def test_signed_rules_upgrade(self):
        from app.item_policy import get_item_policy
        from app import managed_items
        name="better_items"
        m=await self.install(fixture.ORIGINAL.read_bytes(), [A,B], trusted=False)
        store=get_item_policy(self.p)
        rule=self.h.legacy.rule(store,A,2)
        rule.update(reserve=8)
        store.set_items(A,{"2":dict(better=rule)})
        await self.h.change(dict(action="save",id=name,confirm=m["sha256"],config=dict(
            settings={"restore_patch":True,"watch":"2,20"},overrides={A:{"show_stock":False}})))
        raw=Path(os.environ["ITEMS_V2_ZIP"]).read_bytes()
        sha=hashlib.sha256(raw).hexdigest()
        await self.h.change(dict(action="install",zip=base64.b64encode(raw).decode(),confirm=sha))
        row=self.h.config[name]
        self.assertFalse(row["enabled"])
        self.assertEqual(row["settings"],{"paused":True,"watch":"2,20"})
        self.assertEqual(row["overrides"],{A:{"show_stock":False}})
        await self.h.change(dict(action="save",id=name,confirm=sha,config=dict(enabled=True)))
        self.assertFalse(self.h.item_source(A))
        await self.h.change(dict(action="save",id=name,confirm=sha,config=dict(settings={"paused":False})))
        self.assertEqual(self.status(name)["takeover"],[A,B])
        self.assertIs(self.h.item_source(A),managed_items)
        self.assertEqual(managed_items.rule(store,A,2)["reserve"],8)
        self.assertIsNone(self.h.legacy)
        self.h.child.assert_not_called()

    async def test_invalid_bindings(self):
        for value in ({"item_rules":True},{"provider.reel":1},{"item_rules":2},{"event.on_image":1},{}):
            with self.assertRaises(ValueError):
                self.h.inspect(self.raw(requires_capabilities={"host_bindings":1},host_bindings=value))
        m = self.h.inspect(self.raw(bindings={"admin":1},pond_ui=True, memory_binding=True))
        self.assertFalse(m["pond_ui"] or m.get("memory_binding") or "admin" in m["bindings"])

    async def test_bad_archive_survives_unrelated_save(self):
        await self.install(self.raw())
        path = self.h.path(self.h.config["sample"])
        raw = path.read_bytes()
        path.write_bytes(b"damaged")
        await self.restart()
        self.assertIn("sample", self.h.view()["load_errors"])
        self.assertFalse(self.h.item_source(A))
        await self.install(self.raw("other"), [B])
        self.assertIn("sample", json.loads(self.h.index.read_bytes()))
        path.write_bytes(raw)
        await self.restart()
        self.assertEqual(self.status("sample")["takeover"], [A])

    async def test_unsupported_patch_cannot_replace_active_plugin(self):
        await self.install(self.raw())
        data = self.raw(install_patch=True)
        with self.assertRaises(ValueError):
            await self.h.change(dict(action="install",zip=base64.b64encode(data).decode(),
                                     confirm=hashlib.sha256(data).hexdigest()))
        self.assertEqual(self.status("sample")["state"], "bound")
        self.h.child.assert_not_called()


@unittest.skipUnless(os.getenv("MARKET_CURRENT_DIR"), "run tools/market_check.py with the live catalog")
class SignedMarket(unittest.IsolatedAsyncioTestCase):
    setUp = fixture.Items.setUp
    asyncSetUp = fixture.Items.asyncSetUp
    close_host = fixture.Items.close_host
    install = fixture.Items.install
    restart = fixture.Items.restart
    status = Registrations.status

    async def test_original_market_packages(self):
        from app.main import VERSION
        self.p.VERSION = self.restart_version = VERSION
        enqueue = ConsolePlugins.enqueue
        def no_backfill(host, name, event, uid, payload, job, *args, **kwargs):
            # The two report editions schedule a read-only digest refresh
            # on their first idle timer. Keep actual install jobs observable.
            if (name in ("fish_report", "today_catch") and event == "on_timer"
                    and uid == "" and job == {"kind": "digest_sync"}):
                return True
            if (name=="fish_report" and event=="on_start" and job.get("kind")=="backfill"
                    and set(job) <= {"kind","encounters","invalid_groups"}):
                return True
            return enqueue(host,name,event,uid,payload,job,*args,**kwargs)
        background = patch.object(ConsolePlugins,"enqueue",no_backfill)
        background.start()
        self.addCleanup(background.stop)
        automatic = patch.object(ConsolePlugins,"pond_start")
        automatic.start()
        self.addCleanup(automatic.stop)
        rows = json.loads((folder/"catalog.json").read_bytes())["plugins"]
        self.assertGreater(len(rows), 0)
        for row in rows:
            name = row["id"]
            with self.subTest(plugin=name, version=row["version"]):
                raw = (folder/(name+".zip")).read_bytes()
                self.assertEqual(hashlib.sha256(raw).hexdigest(), row["sha256"])
                self.assertEqual(len(raw), row["size"])
                platform = self.h.platform
                for target in ("windows", "android"):
                    self.h.platform = target
                    m = self.h.inspect(raw)
                    self.assertTrue(m["signed"] and m["trusted"])
                    self.assertEqual((m["id"],m["version"]), (name,row["version"]))
                    self.assertFalse(m.get("install_patch") or m.get("compat_error"))
                self.h.platform = platform
                if m["integrated"]:
                    self.assertEqual(name,"pond_fix630")
                    with self.assertRaisesRegex(ValueError,"已集成"):
                        await self.install(raw, trusted=False)
                    self.assertEqual(self.status(name)["state"],"integrated")
                else:
                    await self.install(raw, trusted=False)
                    self.assertTrue(self.status(name)["registered"])
                    await self.exercise(m)
                    self.h.child.assert_not_called()
                    await self.restart()
                    self.assertTrue(self.status(name)["registered"])
                    self.assertEqual(self.h.config[name]["accounts"], [A])
                    await self.exercise(m)
                    await self.h.change(dict(action="save", id=name, config={"enabled":False}))
                    self.assertEqual(self.status(name)["state"], "disabled")
                    self.assertFalse(self.h.live(name,self.h.generation))
                self.h.child.assert_not_called()
                await self.h.change(dict(action="remove",id=name))

    async def exercise(self, m):
        name = m["id"]
        h = self.h
        if name == "auto_pond":
            self.assertTrue(h.pond_enabled())
            with patch.object(h,"pond_start") as start:
                h.action_request(dict(action="action_start",id=name,accounts=[A],key="pond_query",confirm=m["sha256"]))
                start.assert_called_once_with(manual=True)
            return
        if name == "better_items":
            self.assertTrue(h.managed_source(A) and not h.managed_source(B))
            self.assertEqual(self.status(name)["takeover"],[A])
        if name == "strategy_demo":
            if not h.routes:
                self.assertEqual(self.status(name)["state"],"unbound")
                key = next(r["key"] for r in h.choices() if r["feature"]=="reel")
                from app.main import Plugins
                module = sys.modules[Plugins.__module__]
                await h.select_provider(dict(uid=A,feature="reel",key=key),module.save,module.encode)
            self.assertEqual(self.status(name)["takeover"],[A])
            self.assertEqual(h.provider("reel", A, G)[0],name)
            self.assertIsNone(h.provider("reel", B, G))
        event, data = {
            "strategy_demo":("on_decide",dict(provider="fast",feature="reel",reason="auto.bite")),
            "hello_fish":("on_command",dict(command="/问好")),
            "income_sum":("on_timer",dict(income={A:2})),
            "item_preview":("before_item_plan",dict(items=["25"])),
            "poetry_offering":("before_offering",dict(group=G,threshold_fallback=True))
        }.get(name,("on_panel",{}))
        if event not in m["events"]:
            event = m["events"][0]
        async with h.lock:
            # Exercise the real worker; stop at the boundary of poster rendering.
            with patch.object(h,"enqueue",return_value=True) as queued:
                result = await h.invoke(name,event,"" if m["scope"]=="global" else A,data,6)
            for args, _ in queued.call_args_list:
                self.assertEqual(args[1], "on_panel")
                self.assertNotIn("install_patch",args[4])
        self.assertEqual(h.stats[name]["errors"],0,list(h.logs)[-2:])
        if name == "strategy_demo":
            self.assertEqual(result["text"],"收竿")
        if name == "poetry_offering":
            self.assertTrue(result.get("answer"))
