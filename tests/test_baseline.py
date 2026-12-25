"""6.3 API contracts. Optional integration uses exact signed market packages."""
import asyncio
import os
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import test_item_extensions as items
import test_plugins as base
from app.main import Plugins

A, B = base.A, base.B
v4 = sys.modules[Plugins.__module__].v4
market = Path(os.getenv("MARKET_TEST_DIR","not-supplied"))


class Contracts(unittest.IsolatedAsyncioTestCase):
    setUp = base.PluginsTest.setUp
    asyncSetUp = base.PluginsTest.asyncSetUp
    install = base.PluginsTest.install

    async def test_worker_definition(self):
        script = '''return {"action":"DEFER","seconds":c["api"]["bonus"]}
def provide_api(name,c):
    assert name=="bonus" and c["api_versions"]["capacity"]==2
    return c["api"]["capacity"] + 1'''
        await self.install(script,api_version=4,min_core_version="6.3.0",
            api_definitions={"count_items":dict(event="before_cast",version=1,op="count",args=[{"ref":"data.rows"}]),
                             "capacity":dict(event="before_cast",version=2,op="sum",args=[{"ref":"api.count_items"},2])},
            api_providers={"bonus":dict(event="before_cast",version=1)},
            requires_capabilities={"capacity":2,"bonus":1})
        await self.host.prepare()
        got = await self.host.dispatch("before_cast",A,{"rows":[1,2]})
        self.assertEqual(got.get("delay"),5, self.host.logs)

    async def test_reject_overrides_and_cycles(self):
        for name,ref in [("item_rules","data.x"),("custom","account.items.0.held"),
                         ("cycle","api.cycle"),("bad","config.secret"),("leak","account.today")]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.host.inspect(base.pack("return {}",api_version=4,min_core_version="6.3.0",
                    api_definitions={name:dict(event="before_cast",version=1,op="count",args=[dict(ref=ref)])}))
        with self.assertRaises(ValueError):
            self.host.inspect(base.pack("return {}",api_version=4,min_core_version="6.3.0",
                api_providers={"foo":dict(event="before_cast",version=1)},requires_capabilities={"foo":2}))

    async def test_null_fallback(self):
        self.assertEqual(v4._compute("coalesce",[None,0,3]),0)
        self.assertIsNone(v4._compute("div",[5,0]))
        self.assertIsNone(v4._compute("mul",[1e15,1e15]))
        self.assertIsNone(v4._compute("sum",[True,1]))
        self.assertEqual(v4._compute("choose",[False,1,2]),2)

    async def test_group_rank(self):
        self.assertEqual(v4.choose_group({"12345":["甲",8],"45678":["乙",8]},"45678"),"45678")
        self.assertEqual(v4.choose_group({"12345":["甲",8],"45678":["宝涡",2]},"12345"),"45678")
        self.assertIsNone(v4.choose_group({"12345":["甲",True],"x":["乙",8]},"12345"))


@unittest.skipUnless((market/"fish_report.zip").exists(),"set MARKET_TEST_DIR for market integration")
class Market(unittest.IsolatedAsyncioTestCase):
    setUp = items.Items.setUp
    asyncSetUp = items.Items.asyncSetUp
    close_host = items.Items.close_host
    install = items.Items.install
    add = items.Items.add
    restart = items.Items.restart

    async def test_market_signatures(self):
        for file in market.glob("*.zip"):
            m = self.h.inspect(file.read_bytes())
            self.assertTrue(m["signed"] and m["trusted"],file.name)
            self.assertFalse(m.get("install_patch"),file.name)

    async def test_report(self):
        self.h.child=AsyncMock(return_value={})
        m=await self.install((market/"fish_report.zip").read_bytes(),[A,B],trusted=False)
        self.assertTrue(m["report_bridge"])
        await self.h.prepare()
        n=m["id"]
        group="123456"
        cmd="/今日鱼获"
        self.assertTrue(self.h.command_permitted(n,A,group,cmd,A))
        self.assertFalse(self.h.command_permitted(n,A,group,cmd,"404"))
        self.assertFalse(self.h.command_permitted(n,A,group,"/not",A))
        self.h.config[n]["settings"]["blacklist_groups"]=group
        self.assertFalse(self.h.command_permitted(n,A,group,cmd,A))
        self.h.config[n]["settings"]["blacklist_groups"]=""
        await self.h.dispatch("on_command",A,dict(group=group,command=cmd,args="@a",message_id="1"),command_sender=A)
        if n in self.h.runners:
            await self.h.runners[n]
        calls=[c.args[1] for c in self.h.child.await_args_list]
        self.assertTrue(all(x["job"].get("action")=="保持现状" for x in calls if x["event"]=="on_start"))
        rows=[x for x in calls if x["event"]=="on_command"]
        self.assertEqual([x.get("report_target") for x in rows],[A,B],self.h.logs)
        self.assertEqual([list(x["profiles"]) for x in rows],[[A],[B]])
        self.assertTrue(all("report_encounters" in x for x in rows))

    async def test_pond_safe(self):
        m=await self.install((market/"auto_pond.zip").read_bytes(),[A],trusted=False,
            settings={"auto_switch":True,"install_patch":True,"enabled_all":True})
        self.assertTrue(m["pond_bridge"])
        self.assertEqual(self.h.switch_owner(),(m["id"],A))
        with patch.object(v4,"switch_clock",return_value=("test",85600)):
            self.assertTrue(self.h.hold_cast(B))
            self.p._state["phase"]="wait_bite"
            self.assertFalse(self.h.switch_idle(A))
        with patch.object(v4,"switch_clock",return_value=("test",1400)):
            self.assertFalse(self.h.hold_cast(B))
        self.h.child.assert_not_called()


    async def test_pond_confirm_and_manual_edit(self):
        m=await self.install((market/"auto_pond.zip").read_bytes(),[A],trusted=False,
             settings={"auto_switch":True,"install_patch":True,"enabled_all":True})
        self.p._state["phase"]="cooldown"
        n=m["id"]
        msg=dict(uid=A,job=dict(day="test"))
        answer={"result":{"day":"test","scores":{"123450":["乙",7]}}}
        with patch.object(v4,"switch_clock",return_value=("test",20)):
            self.assertTrue(await self.h.prepare_switch(n,msg,self.h.generation))
            self.p.conf["group_b"]="876540"
            self.h.commit_switch(n,msg,answer)
            self.assertEqual(self.p.conf["group_b"],"876540")
            self.assertTrue(await self.h.prepare_switch(n,msg,self.h.generation))
            self.p._receipts[A]=object()
            self.h.commit_switch(n,msg,answer)
            self.assertEqual(self.p.conf["group_b"],"876540")
            self.p._receipts.clear()
            self.h.commit_switch(n,msg,answer)
            self.assertEqual(self.p.conf["group_b"],"123450")

    async def test_report_reply_rechecked(self):
        self.h.child=AsyncMock(return_value={})
        m=await self.install((market/"fish_report.zip").read_bytes(),[A,B],trusted=False)
        n=m["id"]
        group="123456"
        msg=dict(event="on_command",uid=A,command_sender=A,report_target=B,
                 data=dict(group=group,command="/今日鱼获",message_id="1"))
        self.p._plugin_send_group=AsyncMock(return_value=True)
        await self.h.deliver(n,self.h.generation,msg,dict(to="reply",text="test"))
        self.assertEqual(self.p._plugin_send_group.await_args.args[:2],(A,group))
        self.h.config[n]["accounts"].remove(B)
        with self.assertRaises(ValueError):
            await self.h.deliver(n,self.h.generation,msg,dict(to="reply",text="test"))
        self.p._plugin_send_group.assert_awaited_once()

    @unittest.skipUnless(os.environ.get("MARKET_ADAPTER_DIR"), "optional signed adapters")
    async def test_signed_upgrade_adapters(self):
        folder = Path(os.environ["MARKET_ADAPTER_DIR"])
        m = await self.install((folder/"better_items.zip").read_bytes(), [A,B], trusted=False)
        self.assertTrue(m["signed"] and m["memory_binding"] and not m["install_patch"])
        self.assertTrue(self.h.legacy_active(A) and self.h.legacy_active(B))
        self.assertEqual(self.h.item_status[m["id"]], "已接入本体道具接口")
        self.h.pond_done = v4.switch_clock()[0]
        m = await self.install((folder/"auto_pond.zip").read_bytes(), [A], trusted=False)
        self.assertTrue(m["signed"] and m["pond_ui"] and not m["install_patch"])
        self.assertEqual(set(next(x["manifest"]["schema"] for x in self.h.view()["plugins"]
                                  if x["manifest"]["id"]==m["id"])), {"pond_time","pond_blacklist"})
        req = dict(id=m["id"],action="pond_save",accounts=[A],enabled=True,time="00:02",confirm=m["sha256"])
        await self.h.change(dict(req,pond_blacklist="12345，12345 23456"))
        view = await self.h.change(req)
        cfg = next(x["config"] for x in view["plugins"] if x["manifest"]["id"]==m["id"])
        self.assertEqual(cfg["settings"]["pond_blacklist"],"12345\n23456")
        with self.assertRaises(ValueError):
            await self.h.change(dict(req,pond_blacklist="12345x"))
        with patch.object(self.h,"pond_start") as start:
            args=dict(id=m["id"],action="action_start",key="pond_query",confirm=m["sha256"])
            with self.assertRaises(ValueError):
                self.h.action_request(dict(args,accounts=[B]))
            start.assert_not_called()
            self.h.action_request(dict(args,accounts=[A]))
            start.assert_called_once_with(manual=True)
        self.h.child.assert_not_called()
