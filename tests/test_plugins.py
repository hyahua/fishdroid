import asyncio
import base64
import hashlib
import io
import json
import unittest
import zipfile
from unittest.mock import AsyncMock
import test_runtime as t
from app.main import Plugins

A, B = t.A, t.B


def pack(code, name="sample", scope="account", **kw):
    manifest = dict(id=name, name=name, version="1.0.0", api_version=1, scope=scope,
                    events=["before_cast"], permissions=["control_cast"], mode="takeover")
    manifest.update(kw)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("manifest.json", json.dumps(manifest))
        z.writestr("main.py", "def handle(c):\n    "+code)
    return buf.getvalue()


class PluginsTest(unittest.IsolatedAsyncioTestCase):
    setUp = t.RuntimeTest.setUp

    async def asyncSetUp(self):
        self.p._all_uins = lambda: [A, B]
        self.p.plugins = self.host = Plugins(self.p, self.root)
        self.host.start()
        self.addAsyncCleanup(self.host.close)

    async def install(self, code, name="sample", trust=True, accounts=None, **kw):
        data = pack(code, name=name, **kw)
        sha = hashlib.sha256(data).hexdigest()
        if trust:
            self.host.root.mkdir(exist_ok=True)
            with (self.host.root/"trusted.sha256").open("a") as f:
                f.write(sha+"\n")
        body = dict(zip=base64.b64encode(data).decode())
        self.assertEqual((await self.host.change(dict(action="inspect", **body)))["manifest"]["sha256"], sha)
        await self.host.change(dict(action="install", confirm=sha, **body))
        await self.host.change(dict(action="save", id=name, confirm=sha,
                                    config=dict(enabled=True, accounts=accounts or [A, B])))

    async def test_empty(self):
        self.host.emit("on_message", A)
        self.assertFalse(self.host.jobs or self.host.proc or self.host.timer or self.host.root.exists())

    async def test_untrusted(self):
        with self.assertRaises(ValueError):
            await self.install("raise Exception()", trust=False)
        self.assertFalse(self.host.proc or self.host.subs)
        with self.assertRaises(ValueError):
            self.host.inspect(pack("pass", commands=["/收益"]))

    async def test_scopes(self):
        for scope in ("account","hybrid","global"):
            await self.install('s=c["state"]; s["n"]=s.get("n",0)+1; h=c.get("shared",{}); h["n"]=h.get("n",0)+1',
                               name=scope, scope=scope, storage="persistent")
        for uid in (A,B,A):
            await self.host.dispatch("before_cast", uid)
        state = self.host.state
        self.assertEqual(state["account"], {A:{"n":2}, B:{"n":1}})
        self.assertEqual(state["hybrid"], dict(state["account"], **{"*":{"n":3}}))
        self.assertEqual(state["global"], {"*":{"n":3}})
        self.assertEqual(Plugins(self.p, self.root).state, state)
        await self.host.change({"action":"disable_all"})
        self.assertFalse(self.host.proc or self.host.subs)

    async def test_order(self):
        for name, n in [("aa", 1),("bb", 2)]:
            await self.install("return dict(action='DEFER',seconds=%d)" % n, name, accounts=[A])
        call = self.host.dispatch
        self.assertEqual(await call("before_cast", B), {})
        self.assertEqual((await call("before_cast", A))["delay"], 1)
        pid = self.host.proc.pid
        await self.host.change(dict(action="order", ids=["bb","aa"]))
        self.assertEqual((await call("before_cast", A))["delay"], 2)
        self.assertEqual(pid, self.host.proc.pid)

    async def test_timeout_and_pause(self):
        await self.install("import time; time.sleep(3)")
        self.assertEqual(await asyncio.wait_for(self.host.dispatch("before_cast", A), 1), {})
        self.assertIsNone(self.host.proc)
        await self.install("raise RuntimeError()")
        for _ in range(5):
            self.assertFalse(await self.host.dispatch("before_cast", A))
        self.assertFalse(self.host.subs)
        self.assertFalse(Plugins(self.p, self.root).subs)

    async def test_plan(self):
        for code, expected in [('["25","25"]', {}), ('["104"]', {}), ('["25"]', {"items":["25"]})]:
            await self.install('return dict(action="MODIFY",items='+code+')',
                               permissions=["use_item"], events=["before_item_plan"], mode="enhance")
            self.assertEqual(await self.host.dispatch("before_item_plan", A, {"items":["11","25"]}), expected)

    async def test_admin(self):
        await self.install("return dict(action='HANDLED',reply='ok')", commands=["/demo"],
                           events=["on_command"], permissions=["reply"], mode="enhance")
        p = self.p
        p._send = AsyncMock(return_value=True)
        for sender in (t.BOT, A, A):
            await p.handle_text_command(t.event("/demo", bot=sender), "/demo", True)
        await asyncio.gather(*self.host.jobs)
        p._send.assert_awaited_once()

    async def test_bite_blocks_reply(self):
        await self.install("return dict(action='HANDLED',reply='ok')", commands=["/demo"],
                           events=["on_command"], permissions=["reply"], mode="enhance")
        p = self.p
        p._state["phase"] = "wait_bite"
        p._send = AsyncMock(return_value=True)
        await p.handle_text_command(t.event("/demo wait", bot=A, mid=98), "/demo wait", True)
        job, = self.host.jobs
        await asyncio.sleep(.1)
        self.assertFalse(job.done())
        self.assertTrue(self.host.jobs, self.host.logs)
        p._send.assert_not_awaited()
        p._state["phase"] = "cooldown"
        await asyncio.wait_for(asyncio.gather(*self.host.jobs), 2)
        p._send.assert_awaited_once()

    async def test_incompatible(self):
        await self.install("pass", name="first")
        with self.assertRaises(ValueError):
            await self.install("pass", requires=["first"], min_versions={"first":"2.0.0"})

    async def test_reel_is_nonblocking(self):
        await self.install("import time; time.sleep(2)", events=["before_reel","on_bite"])
        from unittest.mock import patch
        from app.casting import CastingMixin
        with patch.object(CastingMixin,"cmd_reel", AsyncMock(return_value=True)):
            self.assertTrue(await asyncio.wait_for(self.p.cmd_reel("auto.bite"), .1))

    async def api2(self, code, task, events=None, perms=None, **kw):
        name="background"
        data=pack(code,name,"hybrid",api_version=kw.pop("api_version",2),events=events or ["on_panel"],
                  permissions=perms or ["panel","background_task"],**kw)
        buf=io.BytesIO(data)
        with zipfile.ZipFile(buf,"a") as z:
            z.writestr("task.py","def run(c):\n    "+task)
            z.writestr("resources/payload.txt",b"x"*400000)
        raw=buf.getvalue()
        h=self.host
        h.root.mkdir(exist_ok=True)
        sha=hashlib.sha256(raw).hexdigest()
        (h.root/"trusted.sha256").write_text(sha)
        await h.change(dict(action="install",confirm=sha,zip=base64.b64encode(raw).decode()))
        await h.change(dict(action="save",id=name,confirm=sha,config=dict(enabled=True,accounts=[A,B])))
        return name

    async def test_api2_worker(self):
        n=await self.api2("return {'job':{}}","from pathlib import Path;return dict(panel=str((Path(c['resources'])/'payload.txt').stat().st_size))")
        await self.host.dispatch("on_panel",A)
        await self.host.runners[n]
        self.assertEqual(self.host.cards[n],"400000")
        self.hub.send_group_msg.assert_not_awaited()

    async def test_api2_permissions(self):
        for kw in [dict(events=["on_image"]),dict(permissions=["read_profile"]),dict(api_version=2,events=["on_image"])]:
            with self.assertRaises(ValueError):
                self.host.inspect(pack("pass",**kw))
        raw=io.BytesIO(pack("pass",api_version=2))
        with zipfile.ZipFile(raw,"a") as z:
            z.writestr("resources/../escape","no")
        with self.assertRaises(ValueError):
            self.host.inspect(raw.getvalue())

    async def test_api2_cancel(self):
        n=await self.api2("return {'job':{}}","import time;time.sleep(20);return dict(panel='late')")
        await self.host.dispatch("on_panel",A)
        await asyncio.sleep(.2)
        runner=self.host.runners[n]
        await asyncio.wait_for(self.host.change(dict(action="disable_all")),3)
        self.assertTrue(runner.done())
        self.assertFalse(self.host.runners or self.host.pictures or self.host.cards)

    async def test_api2_images(self):
        n=await self.api2("return dict(job={})",
            "return dict(panel=','.join(c['data']['targets']))",
            events=["on_image"],perms=["read_images","background_task","panel"])
        self.p._image_bytes=AsyncMock(return_value=b"fake")
        def event(sender):
            return t.OneBotEvent(dict(self_id=A,user_id=sender,group_id=t.G,message=[
                dict(type="at",data=dict(qq=B)),dict(type="image",data=dict(file="a.png"))]))
        self.host.capture(event(A))
        self.assertFalse(self.host.pictures)
        for _ in range(2):self.host.capture(event(t.BOT))
        await asyncio.gather(*self.host.pictures)
        await self.host.runners[n]
        self.assertEqual(self.host.cards[n],B)
        self.assertEqual(self.host.stats[n]["calls"],1)
        self.p.conf.update(dry_run=True)
        self.host.capture(event(t.BOT))
        self.assertFalse(self.host.pictures)

    async def test_api2_delivery(self):
        n=await self.api2("return dict(job={})","return dict(deliver=[dict(to='reply',text='hello')])",
                         events=["on_command"],commands=["/demo"],perms=["reply","background_task"])
        self.p._profit_ready=lambda group: True
        await self.host.dispatch("on_command",A,dict(command="/demo",group=t.G))
        await self.host.runners[n]
        await asyncio.gather(*self.host.outgoing)
        self.hub.send_group_msg.assert_awaited_once_with(t.G,[dict(type="text",data=dict(text="hello"))],self_id=A)
        self.p.conf.update(dry_run=True)
        await self.host.dispatch("on_command",A,dict(command="/demo",group=t.G))
        await self.host.runners[n]
        await asyncio.gather(*self.host.outgoing)
        self.assertEqual(self.hub.send_group_msg.await_count,1)

    async def test_api2_admin(self):
        n=await self.api2("return dict(job={})","return dict(deliver=[dict(to='admins',text='daily')])",
                         events=["on_panel"],perms=["panel","send_private","background_task"])
        await self.host.dispatch("on_panel",A)
        await self.host.runners[n]
        await asyncio.gather(*self.host.outgoing)
        self.assertEqual({c.args[0] for c in self.hub.send_private_msg.await_args_list},{A,B})
        self.assertEqual(self.hub.send_private_msg.await_count,2)

    async def test_api2_error_callback(self):
        n=await self.api2("return {'job':{}} if c['event']=='on_panel' else c['state'].update(c['data'])",
            "raise RuntimeError('private')",events=["on_panel","on_task_error"])
        await self.host.dispatch("on_panel",A)
        await self.host.runners[n]
        await asyncio.gather(*self.host.jobs)
        self.assertEqual(self.host.state[n][A],dict(source="on_panel",error="RuntimeError"))

    async def test_api2_delivery_callback(self):
        n=await self.api2("return {'job':{}} if c['event']=='on_command' else c['state'].update(c['data'])",
            "return dict(deliver=[dict(to='reply',text='done')])",
            events=["on_command","on_delivery"],commands=["/demo"],perms=["reply","background_task"])
        self.p._profit_ready=lambda group: True
        await self.host.dispatch("on_command",A,dict(command="/demo",group=t.G))
        await self.host.runners[n]
        await asyncio.gather(*self.host.outgoing)
        await asyncio.gather(*self.host.jobs)
        self.assertEqual(self.host.state[n][A]["status"],"submitted")

    async def test_v3_alias(self):
        await self.install("return dict(action='HANDLED',reply=c['data']['args'])",api_version=3,
            events=["on_command"],commands=["/test"],aliases={"测试回复":"/test"},permissions=["reply"])
        self.p._send=AsyncMock(return_value=True)
        await self.p.handle_text_command(t.event("测试回复 hello",bot=A),"测试回复 hello",True)
        await asyncio.gather(*self.host.jobs)
        self.p._send.assert_awaited_once()
        self.assertEqual(self.p._send.await_args.args[1],"[插件] hello")
        self.assertFalse(self.host.proc)

    async def test_v3_isolation_and_replay(self):
        for n in ("aa","bb"):
            await self.install("c['state']['n']=1;return dict(widget='ready')",name=n,
                api_version=3,events=["on_panel"],permissions=["panel","widget"])
        h=self.host
        self.assertNotEqual(h.independent["aa"].pid,h.independent["bb"].pid)
        result=await h.replay("aa",A,[dict(event="on_panel")])
        self.assertEqual(result["results"],[dict(widget="ready")])
        self.assertFalse(h.state["aa"] or h.widgets)
        await h.dispatch("on_panel",A)
        self.assertEqual(len((await h.extras({"action":"widgets"}))["widgets"]),2)
        await h.change(dict(action="disable_all"))
        self.assertFalse(h.independent or h.proc)

    async def test_v3_history_filter(self):
        await self.install("c['state']['parts']=c['data']['segments']",api_version=3,events=["on_event"],
            permissions=["read_segments","read_history"])
        h=self.host
        self.p._plugin_message(A,t.event("one"))
        await asyncio.gather(*h.jobs)
        self.assertEqual(h.state["sample"][A]["parts"][0]["type"],"at")
        self.assertEqual(len((await h.extras(dict(action="history",id="sample",uid=A)))["events"]),1)
        await h.change(dict(action="save",id="sample",confirm=h.entries["sample"]["sha256"],config=dict(groups={A:[]})))
        self.p._plugin_message(A,t.event("two",mid=11))
        await asyncio.gather(*h.jobs)
        self.assertFalse(h.history)
        self.assertEqual(h.stats["sample"]["calls"],1)

    async def test_v3_trigger_receipt(self):
        await self.install("return dict(wait={'contains':'ok','key':'test'}) if c['event']=='on_trigger' else c['state'].update(ok=c['data']['ok'])",
            api_version=3,events=["on_trigger","on_receipt"],permissions=["read_messages","wait_receipt"],
            triggers={"test":"re:^start$"})
        h=self.host
        self.p._plugin_message(A,t.event("start"))
        await asyncio.gather(*h.jobs)
        self.assertTrue(h.waits)
        self.p._plugin_message(A,t.event("ok",mid=11))
        await asyncio.gather(*h.jobs)
        self.assertTrue(h.state["sample"][A]["ok"])
        self.assertFalse(h.waits)

    async def test_v3_schedule(self):
        import time
        clock=time.strftime("%H:%M",time.gmtime(time.time()+28800))
        await self.install("c['state']['k']=c['data']['key']",api_version=3,
            events=["on_schedule"],permissions=[],schedules={"daily":clock})
        h=self.host
        for _ in range(2):h.tick3(time.monotonic())
        await asyncio.sleep(.2)
        self.assertEqual(h.stats["sample"]["calls"],2)
        self.assertEqual(h.state["sample"][A]["k"],"daily")

    async def test_v3_bus(self):
        await self.install("return dict(publish=dict(topic='done',value=42))",name="aa",
            api_version=3,events=["on_panel"],permissions=["panel","bus"])
        await self.install("c['state'].update(c['data'])",name="bb",api_version=3,
            events=["on_bus"],permissions=["bus"],requires=["aa"],accounts=[B])
        h=self.host
        for uid in (A,B):
            await h.dispatch("on_panel",uid)
            await asyncio.gather(*h.jobs)
        self.assertEqual(h.state["bb"][B]["value"],42)
        self.assertNotIn(A,h.state["bb"])

    async def test_v3_bait(self):
        await self.install("return dict(action='MODIFY',items=['3'])",api_version=3,
            events=["before_bait_plan"],permissions=["control_bait"],mode="enhance")
        self.assertEqual((await self.host.dispatch("before_bait_plan",A,dict(items=["1","3"])))["items"],["3"])
        self.assertFalse(await self.host.dispatch("before_bait_plan",A,dict(items=["2"])))

    async def test_v3_ocr(self):
        from unittest.mock import patch
        await self.install("c['state']['text']=c['data']['text']",api_version=3,scope="hybrid",
            events=["on_ocr"],permissions=["shared_ocr","read_images"])
        self.p._image_bytes=AsyncMock(return_value=b"sample")
        event=t.OneBotEvent(dict(self_id=A,user_id=t.BOT,group_id=t.G,
            message=[dict(type="image",data=dict(file="duplicate.png"))]))
        with patch.object(t.ocr,"recognize",AsyncMock(return_value=("found",[]))) as ocr:
            for _ in range(2):self.host.capture(event)
            await asyncio.gather(*self.host.pictures)
            ocr.assert_awaited_once()
        self.assertEqual(self.host.state["sample"][A]["text"],"found")

    async def test_v3_limits(self):
        for kwargs in [dict(limits={"seconds":0}),dict(schedules={"bad":"33:55"}),
                       dict(triggers={"bad":"re:("}),dict(aliases={"bad":"/other"})]:
            with self.assertRaises(Exception):self.host.inspect(pack("pass",api_version=3,**kwargs))
        with self.assertRaises(ValueError):
            await self.install("pass",api_version=3,modules=["module_not_installed_123456"])

    async def test_v3_background(self):
        n=await self.api2("return dict(job={})","return dict(panel='done')",api_version=3,limits={"seconds":5})
        await self.host.dispatch("on_panel",A)
        await self.host.runners[n]
        self.assertEqual(self.host.cards[n],"done",list(self.host.logs))

    async def test_v3_rollback(self):
        await self.install("pass",api_version=3)
        h=self.host
        sha=h.entries["sample"]["sha256"]
        await self.install("return {}",api_version=3)
        old=await h.extras(dict(action="rollback",id="sample"))
        self.assertEqual(old["manifest"]["sha256"],sha)
        await h.extras(dict(action="rollback",id="sample",confirm=sha))
        self.assertEqual(h.entries["sample"]["sha256"],sha)
        self.assertFalse(h.config["sample"]["enabled"])

    def market_fixture(self, **changes):
        raw = pack("pass")
        item = dict(id="sample", name="sample", version="1.0.0", api_version=1,
                    min_core_version="5.30.0", size=len(raw), sha256=hashlib.sha256(raw).hexdigest(),
                    url="https://raw.githubusercontent.com/hyahua/fishdroid-plugins/main/examples/plugins/sample.zip")
        item.update(changes)
        doc = json.dumps(dict(schema_version=1, plugins=[item])).encode()
        self.host.market_read = AsyncMock(side_effect=lambda path, limit: doc if path=="catalog.json" else raw)
        return item

    async def test_market_dynamic_cache(self):
        self.market_fixture()
        for force in (False, False, True):
            view = await self.host.extras(dict(action="catalog", refresh=force))
            self.assertEqual(view["entries"], ["sample"])
            self.assertTrue(view["plugins"][0]["compatible"])
        self.assertEqual(self.host.market_read.await_count, 2)

    async def test_market_invalid_source(self):
        self.market_fixture(url="https://example.org/sample.zip")
        with self.assertRaises(ValueError):
            await self.host.catalog_package("sample")
        self.assertEqual(self.host.market_read.await_count, 1)

    async def test_market_min_version(self):
        self.market_fixture(min_core_version="6.0.0")
        with self.assertRaises(ValueError):
            await self.host.catalog_package("sample")
        self.assertEqual(self.host.market_read.await_count, 1)

    async def test_market_hash_and_signature(self):
        for changes in (dict(sha256="0"*64), {}):
            self.market_fixture(**changes)
            await self.host.market_index(True)
            with self.assertRaises(ValueError):
                await self.host.catalog_package("sample")
            self.assertEqual(self.host.market_read.await_count, 2)

    async def test_market_no_downgrade(self):
        await self.install("pass", version="2.0.0")
        self.market_fixture()
        with self.assertRaises(ValueError):
            await self.host.catalog_package("sample")
        self.assertEqual(self.host.market_read.await_count, 1)
