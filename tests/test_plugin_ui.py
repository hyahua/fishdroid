"""6.4 declarative UI and compatibility checks, no external traffic."""
import os
from pathlib import Path
import sys
import unittest

import test_plugins as base
import test_item_extensions as items
from app.main import Plugins
from app.item_policy import get_item_policy

v4 = sys.modules[Plugins.__module__].v4
market = Path(os.environ.get("MARKET_TEST_DIR", "not-supplied"))
SCHEMA = {
    "daily": dict(type="boolean", default=False),
    "clock": dict(type="string", default="08:00"),
    "owner": dict(type="string", default=""),
    "ids": dict(type="string", default=""),
    "theme": dict(type="select", options=["a","b"], default="a"),
}
UI = dict(version=1, quick=["$panel"], fields={
    "clock":dict(control="time", when={"key":"daily","equals":True}),
    "owner":dict(control="account"), "ids":dict(control="items"), "theme":dict(control="style")
}, groups=[dict(title="Schedule",fields=["daily","clock"])])


class Layout(unittest.IsolatedAsyncioTestCase):
    setUp = base.PluginsTest.setUp
    asyncSetUp = base.PluginsTest.asyncSetUp
    install = base.PluginsTest.install

    def manifest(self, ui=UI):
        return self.host.inspect(base.pack("return {}", api_version=4, min_core_version="6.4.0",
            events=["on_panel"], permissions=["panel"], schema=SCHEMA, ui=ui,
            requires_capabilities={"plugin_ui":1}))

    async def test_contract(self):
        self.assertEqual(self.manifest()["ui"], UI)
        self.assertNotIn("ui", self.host.inspect(base.pack("return {}")))
        self.assertIn("20", self.host.view()["items"])
        self.assertEqual(set(self.host.view()["nicknames"]), {base.A,base.B})

    async def test_invalid_layout(self):
        for patch in ({"version":True}, {"quick":["$page"]}, {"quick":["erase"]},
                      {"html":"<script>"}, {"fields":{"clock":{"control":"items2"}}},
                      {"fields":{"daily":{"control":"style"}}},
                      {"fields":{"clock":{"when":{"key":"unknown","equals":True}}}},
                      {"groups":[{"title":"bad","fields":["daily","daily"]}]}):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                self.manifest(dict(UI,**patch))

    async def test_panel_lifecycle(self):
        payload = dict(progress=35,stats=[dict(label="catch",value=4)],chart=[dict(label="day",value=3)])
        await self.install('return {"ui":'+repr(payload)+'}', api_version=4,min_core_version="6.4.0",
                           events=["on_panel"],permissions=["panel"],schema=SCHEMA,ui=UI)
        await self.host.prepare()
        await self.host.dispatch("on_panel",base.A,{},only="sample")
        self.assertEqual(self.host.view()["plugins"][0]["ui"],payload)
        await self.host.change(dict(action="disable_all"))
        self.assertEqual(self.host.view()["plugins"][0]["ui"],{})
        self.assertFalse(self.host.panel_data)

    async def test_reject_external_and_invalid_data(self):
        m=self.manifest()
        for value in ({"url":"https://example.invalid"}, {"stats":[{}]}, {"progress":-1},
                      {"progress":float("nan")},{"chart":[dict(label="x",value="text")]}):
            with self.assertRaises(ValueError):
                v4.panel_ui(m,value)
        with self.assertRaises(ValueError):
            v4.panel_ui(dict(m,permissions=[]),{"progress":1})


@unittest.skipUnless((market/"pond_fix630.zip").exists(),"optional signed packages")
class Reviewed(unittest.IsolatedAsyncioTestCase):
    setUp = items.Items.setUp
    asyncSetUp = items.Items.asyncSetUp
    close_host = items.Items.close_host
    install = items.Items.install
    add = items.Items.add

    async def test_retired_patch(self):
        raw=(market/"pond_fix630.zip").read_bytes()
        m=self.h.inspect(raw)
        self.assertTrue(m["integrated"] and not m["install_patch"])
        with self.assertRaisesRegex(ValueError,"已集成"):
            await self.install(raw,trusted=False)
        self.h.child.assert_not_called()

    async def test_item_optional_extension(self):
        await self.install((market/"better_items.zip").read_bytes(),trusted=False)
        store=get_item_policy(self.p)
        self.assertIn("wangji", self.h.item_script)
        rule=self.h.legacy.rule(store,items.A,20)
        rule.update(wangji=True)
        store.set_items(items.A, {"20":dict(better=rule)})
        self.assertTrue(self.p._item_hook("wangji_on"))
        self.assertFalse(self.p._can_auto_use(self.add(20,1)))
        self.assertFalse(self.h.legacy_active(items.B))
        self.h.child.assert_not_called()
