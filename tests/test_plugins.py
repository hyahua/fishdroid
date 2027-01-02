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
    schema=kw.pop("schema",None)
    manifest.update(kw)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        if schema: z.writestr("config.schema.json",json.dumps(schema))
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

    async def install(self, code, name="sample", accounts=None, **kw):
        data = pack(code, name=name, **kw)
        sha = hashlib.sha256(data).hexdigest()
        body = dict(zip=base64.b64encode(data).decode())
        self.assertEqual((await self.host.change(dict(action="inspect", **body)))["manifest"]["sha256"], sha)
        await self.host.change(dict(action="install", confirm=sha, **body))
        await self.host.change(dict(action="save", id=name, confirm=sha,
                                    config=dict(enabled=True, accounts=accounts or [A, B])))

    async def test_empty(self):
        self.host.emit("on_message", A)
        self.assertFalse(self.host.jobs or self.host.proc or self.host.timer or self.host.root.exists())

    async def test_supersedes_requires_project_signature(self):
        with self.assertRaisesRegex(ValueError, "项目签名"):
            await self.install("return {}", api_version=4, supersedes=["lite"])
        self.assertFalse(self.host.entries)

    async def test_plugin_disk_limit_diagnostic(self):
        h = self.host
        home = h.data / "sample" / "files"
        home.mkdir(parents=True, exist_ok=True)
        (home / "data.bin").write_bytes(bytes(1024**2))
        with self.assertRaisesRegex(ValueError, "插件空间已满"):
            await h.child(home, {"limits": {"disk_mb":1}}, None)

    async def test_local_unsigned_lifecycle(self):
        h=self.host
        raw=pack('c["state"]["ran"]=True')
        sha=hashlib.sha256(raw).hexdigest()
        await h.change(dict(action="install",confirm=sha,zip=base64.b64encode(raw).decode()))
        self.assertFalse(h.entries["sample"]["signed"] or h.config["sample"]["enabled"] or h.subs)
        await h.change(dict(action="save",id="sample",confirm=sha,config=dict(enabled=True,accounts=[A])))
        await h.change(dict(action="reload",id="sample"))
        await h.dispatch("before_cast",A)
        self.assertTrue(h.state["sample"][A]["ran"])
        self.assertFalse((h.root/"trusted.sha256").exists())
        await h.close()
        restored=Plugins(self.p,self.root)
        self.addAsyncCleanup(restored.close)
        self.assertTrue(restored.config["sample"]["enabled"])
        original=restored.path(restored.config["sample"])
        original.write_bytes(pack("return {}"))
        with self.assertRaises(ValueError):
            await restored.change(dict(action="reload",id="sample"))

    async def test_unsigned_update_requires_enable(self):
        await self.install("return {}")
        h=self.host
        raw=pack("return dict()",version="1.0.1")
        await h.change(dict(action="install",confirm=hashlib.sha256(raw).hexdigest(),zip=base64.b64encode(raw).decode()))
        self.assertFalse(h.config["sample"]["enabled"])
        self.assertFalse(h.entries["sample"]["signed"])

        previous=await h.extras(dict(action="rollback",id="sample"))
        await h.extras(dict(action="rollback",id="sample",confirm=previous["manifest"]["sha256"]))
        self.assertEqual(h.entries["sample"]["version"],"1.0.0")
        self.assertFalse(h.config["sample"]["enabled"])

    async def test_local_bad_signature(self):
        buf=io.BytesIO(pack("return {}"))
        with zipfile.ZipFile(buf,"a") as archive:
            archive.writestr("manifest.sig",b"invalid-signature")
        with self.assertRaises(ValueError):
            self.host.inspect(buf.getvalue())

    async def test_reserved_command_local(self):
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
        sha=hashlib.sha256(raw).hexdigest()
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

    async def test_custom_api_real_threshold(self):
        from unittest.mock import Mock
        await self.install("return dict(action='MODIFY',answer='替代') if c['data']['threshold_fallback'] is True else None",
                           api_version=4,events=["before_offering"],permissions=["control_offering"],mode="enhance")
        await self.host.prepare()
        p=self.p
        p.conf.update(offering_min_stamina=29,offering_custom_word="")
        book=Mock()
        book.has_skipped_pending_for.return_value=False
        p._offering_book=lambda:book
        p._offering_fallback_word=lambda:"相同候选"
        p._send_chain=AsyncMock(return_value=True)
        p._reel_side_effect=Mock()
        p._shade_targets_for=lambda *a,**kw:[A]
        p._shade_identity=lambda *a,**kw:([A],"mock")
        text="火精灵 献上贡品"
        for mid,source,value,expected in [(1,"today_below_threshold",20,"替代"),(2,"today",30,"相同候选"),
                                          (3,"history",30,"相同候选")]:
            book.recommend_info.return_value=dict(answer="相同候选",answer_kind="none",source=source,today_best=value,
                                                  n=1,max=value,days=1,avg=value)
            await p._send_offering(t.G,t.event(text,mid=mid),text)
            self.assertEqual(p._send_chain.await_args.args[1][-1].text,expected)
            book.record_answer.assert_called_with(t.G,A,expected,"none")

    async def test_image_filter_scoped_query(self):
        from unittest.mock import patch
        import time
        h=self.host
        group_a="20002"
        self.p.conf.update(group_a=group_a,group_b=t.G)
        await self.install("c['state']['window']=c['image_filter'];c['state']['event']=c['event']",
            api_version=4,scope="hybrid",mode="enhance",min_core_version="6.1.0",
            events=["on_ocr","on_action","on_query"],permissions=["shared_ocr","read_images","query_record","panel"],
            actions={"sync":{"label":"test","query":"record"}},
            schema={"enabled_pic":{"type":"boolean","default":True}},
            image_filter={"group":"B","window":"reel_to_cast","enabled_setting":"enabled_pic"})
        now=int(time.time())
        self.p._image_bytes=AsyncMock(return_value=b"demo")
        async def send(group,stamp,mention=None):
            parts=[dict(type="image",data={"file":"img.png"})]
            if mention:
                parts.insert(0,dict(type="at",data={"qq":mention}))
            h.capture(t.OneBotEvent(dict(self_id=A,user_id=t.BOT,group_id=group,time=stamp,message=parts)))
            await asyncio.gather(*h.pictures)
        self.p._state.update(last_reel_ts=now-1,last_reel_group=t.G)
        with patch.object(t.ocr,"recognize",AsyncMock(return_value=("ok",[]))) as ocr:
            await send(group_a,now)
            await send(t.G,now-5)
            await send(t.G,now,B)
            h.config["sample"]["overrides"][A]={"enabled_pic":False}
            await send(t.G,now)
            self.p._image_bytes.assert_not_awaited()
            h.config["sample"]["overrides"][A]={}
            await send(t.G,now)
            await send(t.G,now)
            ocr.assert_awaited_once()
            self.assertEqual(h.state["sample"][A],dict(window="reel_to_cast",event="on_ocr"))
            h.action_status={"key":"sync"}
            h.scan_window=("sample",A,group_a,now,asyncio.get_running_loop().create_future())
            await send(group_a,now,A)
            self.assertEqual(h.state["sample"][A]["event"],"on_query")
            h.scan_window=None

    async def test_custom_api_offering(self):
        rules={"low":{"event":"before_offering","filter":True,
                      "all":[["data.threshold_fallback","eq",True],["meta.group_a","eq",True]]}}
        await self.install("return dict(action='MODIFY',answer='新词' if c['api']['low'] else '错误')",
            api_version=4,min_core_version="6.1.0",events=["before_offering"],
            permissions=["control_offering"],custom_api=rules)
        h=self.host
        await h.prepare()
        for flag in [False,1,None,"true"]:
            self.assertFalse(await h.dispatch("before_offering",A,dict(group=t.G,answer="原词",threshold_fallback=flag)))
        self.assertFalse(await h.dispatch("before_offering",A,dict(group=t.G,answer="原词")))
        got=await h.dispatch("before_offering",A,dict(group=t.G,answer="原词",threshold_fallback=True))
        self.assertEqual(got["answer"],"新词")
        self.assertEqual(h.stats["sample"]["calls"],1)
        replay=await h.replay("sample",A,[dict(event="before_offering",data=dict(group=t.G,threshold_fallback=False))])
        self.assertEqual(replay["results"],[{"filtered":True}])

    async def test_custom_api_invalid(self):
        rule=dict(event="before_cast",all=[["account.phase","eq","idle"]])
        for wrong in [dict(event="on_message"),dict(all=[]),dict(filter=1),
                      dict(all=[["account.secret","eq",True]]),dict(all=[["settings.invalid","eq",0]]),
                      dict(all=[["account.phase","run","x"]]),dict(any=[["data.text","eq",True]])]:
            with self.assertRaises(ValueError):
                self.host.inspect(pack("pass",api_version=4,min_core_version="6.1.0",custom_api={"ok":dict(rule,**wrong)}))
        for kw in [dict(custom_api={"ok":rule},min_core_version="6.0.1"),
                   dict(api_exports={"ready":{"ttl":20,"to":["bb"]}}),
                   dict(permissions=["bus"],api_imports={"val":{"plugin":"aa","key":"ready"}}),
                   dict(permissions=["bus"],api_exports={"ready":{"ttl":0,"to":["bb"]}}),
                   dict(image_filter={"group":"B"})]:
            with self.assertRaises(ValueError):
                self.host.inspect(pack("pass",api_version=4,**dict({"min_core_version":"6.1.0"},**kw)))

    async def test_custom_api_share_isolation(self):
        common=dict(api_version=4,min_core_version="6.1.0",events=["on_message"],permissions=["bus","read_messages"])
        await self.install("return dict(api_values={'score':c['data']['score']})",name="aa",**common,
            api_exports={"score":{"ttl":120,"to":["bb"]}})
        for name in ("bb","cc"):
            await self.install("c['state']['score']=c['imports']['value']",name=name,**common,requires=["aa"],
                api_imports={"value":{"plugin":"aa","key":"score"}},
                custom_api={"enough":{"event":"on_message","filter":True,
                                      "any":[["imports.value","ge",{"ref":"settings.min_score"}]]}},
                schema={"min_score":{"type":"integer","default":5}})
        h=self.host
        await h.dispatch("on_message",A,dict(group=t.G,score=6),only="aa")
        for uid,name in [(A,"cc"),(B,"bb"),(A,"bb")]:
            await h.dispatch("on_message",uid,dict(group=t.G),only=name)
        self.assertEqual(h.state["bb"][A]["score"],6)
        self.assertNotIn(B,h.state["bb"])
        self.assertNotIn(A,h.state["cc"])
        self.assertEqual(h.api_inputs("bb",A,{"group":"99999"}),{})
        h.config["aa"]["groups"]={A:[]}
        self.assertEqual(h.api_inputs("bb",A,{"group":t.G}),{})
        h.config["aa"]["groups"]={}
        h.api_values["aa",A,t.G,"score"]=(0,6)
        self.assertEqual(h.api_inputs("bb",A,{"group":t.G}),{})
        await h.dispatch("on_message",A,dict(group=t.G,score=7),only="aa")
        self.assertTrue(h.api_values)
        h.reindex()
        self.assertFalse(h.api_values)

    async def test_custom_api_before_image(self):
        import time
        from unittest.mock import patch
        await self.install("c['state'].update(c['data'])",api_version=4,scope="hybrid",
            min_core_version="6.1.0",events=["on_ocr"],permissions=["shared_ocr","read_images"],
            custom_api={"fresh":{"event":"before_image","filter":True,
                                 "all":[["meta.group_b","eq",True],["meta.reel_to_cast","eq",True],
                                        ["data.mentioned","eq",False]]}})
        h=self.host
        now=int(time.time())
        self.p._image_bytes=AsyncMock(return_value=b"image")
        def image(stamp):
            return t.OneBotEvent(dict(self_id=A,user_id=t.BOT,group_id=t.G,time=stamp,
                message=[dict(type="image",data=dict(file="demo.png"))]))
        self.p._accounts.setdefault(B,{}).update(last_reel_ts=now-1,last_reel_group=t.G)
        h.capture(image(now-3))
        self.assertFalse(h.pictures)
        with patch.object(t.ocr,"recognize",AsyncMock(return_value=("ok",[]))):
            h.capture(image(now))
            self.p._accounts[B]["last_cast_ts"]=now+1
            await asyncio.gather(*h.pictures)
        self.p._image_bytes.assert_awaited_once()
        self.assertEqual(h.state["sample"][B]["target_api"],{B:{"fresh":True}})
        self.assertEqual(h.state["sample"][B]["targets"],[B])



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

    async def test_market_progress_concurrent_cleanup(self):
        import asyncio
        from unittest.mock import patch
        h = self.host
        async def fake(body):
            status = h.market_progress()
            status.update(received=body["size"])
            await asyncio.sleep(0)
            self.assertEqual(status["received"],body["size"])
            if body["size"]==2:
                raise ValueError("failed")
            return True
        with patch.object(h,"extras",fake):
            results = await asyncio.gather(*(h.tracked_market(dict(transfer=str(n)*32,size=n))
                                             for n in (1,2)),return_exceptions=True)
        self.assertIs(results[0],True)
        self.assertIsInstance(results[1],ValueError)
        self.assertFalse(h.market_transfers)

    async def test_market_progress_stream(self):
        from unittest.mock import patch, MagicMock
        from types import SimpleNamespace
        h = self.host
        key = "a"*32
        async def stream(_):
            yield b"ab"
            self.assertEqual(h.market_transfers[key][1],dict(stage="downloading",total=4,received=2))
            yield b"cd"
        client = MagicMock()
        client.__aenter__.return_value = MagicMock()
        client.__aenter__.return_value.get.return_value.__aenter__.return_value = SimpleNamespace(
            status=200,headers={},content_length=None,content=SimpleNamespace(iter_chunked=stream))
        async def fake(body):
            return await h.market_read("example.zip",4)
        with patch("aiohttp.ClientSession",return_value=client), patch.object(h,"extras",fake):
            self.assertEqual(await h.tracked_market(dict(transfer=key)),b"abcd")
        self.assertFalse(h.market_transfers)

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
        self.market_fixture(min_core_version=f"{int(self.p.VERSION.split('.')[0])+1}.0.0")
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

    async def setup_action(self):
        await self.install("return {'query':'record'} if c['event']=='on_action' else {'accepted':True,'settings_patch':{} if c['settings']['value'] else {'value':c['data']['boxes'][0]['text']}}",
                           name="sample",api_version=4,scope="hybrid",mode="enhance",
                           schema={"value":{"type":"string","default":""}},
                           actions={"sync":{"label":"同步","query":"record","write":["value"]}},
                           events=["on_action","on_query"],permissions=["panel","read_images","shared_ocr","query_record","write_settings"])
        h=self.host
        h.scan_timeout=.05
        h.scan_idle=.01
        h.scan_gap=0
        self.p.hubs[B]=self.hub
        self.hub._connections[B]=1
        for uid in (A,B):
            self.p._accounts.setdefault(uid,{})["phase"]="cooldown"
        return dict(id="sample",key="sync",action="action_start",accounts=[A,B],confirm=h.entries["sample"]["sha256"])

    async def strategy(self,feature,code,permission=None,**spec):
        await self.install(code,api_version=4,events=["on_decide"],
                           permissions=permission or ["control_"+feature],
                           providers={"sample_mode":dict(label="测试",feature=feature,**spec)})
        await self.host.prepare()
        choice=self.host.choices()[0]["key"]
        await self.route(feature,choice)
        return choice

    async def route(self,feature,key,uid="*"):
        import sys
        module=sys.modules[Plugins.__module__]
        return await self.host.select_provider(dict(uid=uid,feature=feature,key=key),module.save,module.encode)

    async def test_provider_override_reload_disable(self):
        key=await self.strategy("reel","return dict(action='HANDLED',text='测试收竿')")
        await self.route("reel","",A)
        self.assertIsNone(self.host.provider("reel",A,t.G))
        self.assertEqual(self.host.provider("reel",B,t.G)[0],"sample")
        await self.route("reel",None,A)
        self.assertEqual((await self.host.decide("reel",A,t.G))["text"],"测试收竿")
        self.assertEqual(Plugins(self.p,self.root).routes["*"]["reel"],key)
        await self.host.change(dict(action="disable_all"))
        self.assertIsNone(self.host.provider("reel",A,t.G))

    async def test_reel_one_send(self):
        import time
        await self.strategy("reel","return dict(action='HANDLED',text='测试收竿',delay_ms=30)")
        self.p._state.update(last_cast_ts=time.time()-10,phase="cooldown")
        self.p._send_chain=AsyncMock(return_value=True)
        first,second=await asyncio.gather(self.p.cmd_reel("auto.bite"),self.p.cmd_reel("auto.bite"))
        self.assertEqual((first,second),(True,False))
        self.assertFalse(await self.p.cmd_reel("auto.bite"))
        self.p._send_chain.assert_awaited_once()
        self.assertTrue(any(getattr(c,"text","")=="测试收竿" for c in self.p._send_chain.await_args.args[1]))

    async def test_provider_timeout_fallback(self):
        import time
        await self.strategy("reel","import time; time.sleep(2); return dict(action='HANDLED',text='late')")
        self.p._state.update(last_cast_ts=time.time()-10,phase="cooldown")
        self.p._send_chain=AsyncMock(return_value=True)
        self.assertTrue(await asyncio.wait_for(self.p.cmd_reel("auto.bite"),1.2))
        self.p._send_chain.assert_awaited_once()
        self.assertFalse(any(getattr(c,"text","")=="late" for c in self.p._send_chain.await_args.args[1]))

    async def test_provider_mode_scope(self):
        from unittest.mock import patch
        from app.loop import LoopMixin
        await self.strategy("mode","return dict(action='HANDLED',command='抛竿 测试',cost=7,wait_bite=False,interval=20)",replaces="invert")
        p=self.p
        p._state.update(phase="cooldown",next_cast_at=0)
        observed=[]
        async def tick(obj):
            observed.append((obj.fishing_mode(),obj.cast_command(),obj.custom_cast_cost(),obj.custom_wait_bite()))
        with patch.object(LoopMixin,"_tick_one",tick):
            await p._tick_one()
        self.assertEqual(observed,[("custom","抛竿 测试",7,False)])
        self.assertEqual(p.fishing_mode(),"invert")
        p.conf.update(fishing_mode="rotate")
        self.assertIsNone(self.host.provider("mode",A,t.G))

    async def test_provider_invalid_mode(self):
        await self.strategy("mode","return dict(action='HANDLED',command='丢弃 1')")
        self.assertFalse(await self.host.decide("mode",A,t.G))

    async def test_provider_hook(self):
        await self.strategy("item","return dict(action='HANDLED',items=['42'])",["use_item"])
        self.assertEqual((await self.host.dispatch("before_item_plan",A,{"items":["25","42"]}))["items"],["42"])
        self.assertFalse(await self.host.dispatch("before_item_plan",A,{"items":["25"]}))

    async def test_provider_denied(self):
        with self.assertRaises(ValueError):
            await self.strategy("reel","pass",["read_profile"])
        with self.assertRaises(ValueError):
            await self.install("pass",api_version=4,events=["on_action"],permissions=["panel"],
                               actions={"sync":{"label":"test","query":"record"}})

    async def test_provider_changed_cycle(self):
        import time
        await self.strategy("reel","return dict(action='HANDLED',delay_ms=180)")
        self.p._state.update(last_cast_ts=time.time()-10,phase="cooldown")
        self.p._send_chain=AsyncMock(return_value=True)
        task=asyncio.create_task(self.p.cmd_reel("auto.bite"))
        await asyncio.sleep(.04)
        self.p._state["last_cast_ts"]=time.time()
        self.assertFalse(await task)
        self.p._send_chain.assert_not_awaited()


    async def test_match_ownership(self):
        from unittest.mock import patch
        import time
        args=await self.setup_action()
        h=self.host
        h.scan_timeout=2
        h.config["sample"]["overrides"][B]={"value":"保留昵称"}
        boxes=[dict(text=s,x0=x,y0=y,y1=y+24) for s,x,y in
               [("测试角色",200,400),("ID:1234",680,400),("Level 18",200,447),("当前体力",670,495)]]
        def card(uid,age=0):
            return t.OneBotEvent(dict(self_id=A,group_id=t.G,user_id=t.BOT,time=int(time.time())-age,
               message=[dict(type="at",data=dict(qq=uid)),dict(type="image",data=dict(file=uid+str(age)))]))
        self.p._image_bytes=AsyncMock(side_effect=[b"late",b"other",b"ok",b"ok2"])
        with patch.object(t.ocr,"recognize",AsyncMock(return_value=("record",boxes))):
            h.action_request(args)
            with self.assertRaises(ValueError):
                h.action_request(args)
            for j,uid in enumerate((A,B)):
                for _ in range(100):
                    if h.scan_window and h.scan_window[1]==uid:
                        break
                    await asyncio.sleep(.01)
                self.assertEqual(self.hub.send_group_msg.await_count,j+1)
                self.assertEqual(self.hub.send_group_msg.await_args.kwargs["self_id"],uid)
                if not j:
                    for ev in (card(A,60),card(B,1)):
                        h.capture(ev)
                        await asyncio.gather(*h.pictures)
                    self.assertFalse(h.scan_window[4].done())
                h.capture(card(uid))
                await asyncio.gather(*h.pictures)
            await h.scan_task
        self.assertEqual(h.options("sample",A)["value"],"测试角色")
        self.assertEqual(h.options("sample",B)["value"],"保留昵称")
        self.assertEqual(json.loads(h.index.read_bytes())["sample"]["overrides"][A]["value"],"测试角色")

    async def test_query_idle_first_then_recheck(self):
        args=await self.setup_action()
        h=self.host
        self.p._accounts[A]["phase"]="wait_bite"
        order=[]
        async def submit(*a,**kw):
            order.append(kw["self_id"])
            self.p._accounts[A]["phase"]="cooldown"
            return True
        self.hub.send_group_msg.side_effect=submit
        h.action_request(args)
        await h.scan_task
        self.assertEqual(order,[B,A])
        self.assertEqual([r["uid"] for r in h.action_status["rows"]],[B,A])
        self.assertEqual(h.config["sample"]["accounts"],[A,B])

    async def test_query_first_reel_wins(self):
        args=await self.setup_action()
        h=self.host
        h.scan_idle=1.5
        for uid in (A,B):
            self.p._accounts[uid]["phase"]="wait_bite"
        h.action_request(args)
        for _ in range(100):
            if h.action_status["stage"]=="等待空闲账号":
                break
            await asyncio.sleep(.01)
        self.hub.send_group_msg.assert_not_awaited()
        self.p._accounts[B]["phase"]="cooldown"
        for _ in range(200):
            if self.hub.send_group_msg.await_count:
                break
            await asyncio.sleep(.01)
        h.action_request(dict(args,action="action_stop"))
        await h.scan_task
        self.hub.send_group_msg.assert_awaited_once()
        self.assertEqual(self.hub.send_group_msg.await_args.kwargs["self_id"], B)
        self.assertIsNone(h.scan_window)

    async def test_query_waiting_receipt_last(self):
        args=await self.setup_action()
        self.p._receipts[A]=object()
        try:
            self.host.action_request(args)
            await self.host.scan_task
            self.hub.send_group_msg.assert_awaited_once()
            self.assertEqual(self.hub.send_group_msg.await_args.kwargs["self_id"],B)
        finally:
            self.p._receipts.pop(A,None)

    async def test_match_busy_and_timeout(self):
        args=await self.setup_action()
        self.p._accounts[A]["phase"]="wait_bite"
        self.host.action_request(args)
        await self.host.scan_task
        self.hub.send_group_msg.assert_awaited_once()
        self.assertEqual(self.hub.send_group_msg.await_args.kwargs["self_id"],B)
        self.assertFalse(self.host.config["sample"]["overrides"])

    async def test_match_permissions_and_stop(self):
        args=await self.setup_action()
        h=self.host
        with self.assertRaises(ValueError):
            h.action_request(dict(args,accounts=[B]))
        self.p.conf.update(dry_run=True)
        with self.assertRaises(ValueError):
            h.action_request(args)
        self.p.conf.update(dry_run=False)
        h.action_request(args)
        h.action_request(dict(args,action="action_stop"))
        await h.scan_task
        self.hub.send_group_msg.assert_not_awaited()

    async def test_v4_no_partial_write(self):
        from unittest.mock import patch
        await self.install("return dict(settings_patch={'flag':True},policy_value=True)",api_version=4,mode="enhance",
                           schema={"flag":{"type":"boolean","default":False}},permissions=["write_policy","write_settings","panel"],
                           events=["on_action"],actions={"run":{"label":"运行","scope":"account","policy":"item_use_enabled","write":["flag"]}})
        h=self.host
        with patch.object(self.p,"_set_account_override") as setter:
            h.action_request(dict(id="sample",action="action_start",key="run",uid=A,accounts=[A],
                                  confirm=h.entries["sample"]["sha256"]))
            await h.scan_task
            setter.assert_not_called()
        self.assertFalse(h.config["sample"]["overrides"])
        self.assertIn("失败",h.action_status["rows"][0]["message"])

    async def test_v4_no_unlisted_write(self):
        await self.install("return dict(settings_patch={'flag':True})",api_version=4,mode="enhance",
                           schema={"flag":{"type":"boolean","default":False}},permissions=["write_settings","panel"],
                           events=["on_action"],actions={"run":{"label":"运行"}})
        h=self.host
        h.scan_gap=0
        h.action_request(dict(id="sample",action="action_start",key="run",accounts=[A,B],
                              confirm=h.entries["sample"]["sha256"]))
        await h.scan_task
        self.assertFalse(h.config["sample"]["overrides"])
        self.assertTrue(all("失败" in row["message"] for row in h.action_status["rows"]))

    async def test_v4_recovery_deadline(self):
        import time
        from unittest.mock import AsyncMock
        await self.strategy("recovery","return dict(action='HANDLED',ack_timeout=20,bite_timeout=40)")
        self.p._state.update(phase="wait_bite",last_cast_ts=time.time()-60,cast_started_ts=time.time()-59)
        self.p._handle_bite_timeout=AsyncMock()
        await self.p._tick_one()
        self.p._handle_bite_timeout.assert_awaited_once()

    async def test_v4_bite_custom(self):
        import time
        await self.strategy("bite","return dict(action='HANDLED',bite=c['data']['text'].endswith('test'))",
                            ["control_bite","read_messages"])
        self.p._state.update(phase="wait_bite",last_cast_ts=time.time()-15)
        self.p._send_chain=AsyncMock(return_value=True)
        await self.p._dispatch_received(t.event("test"))
        self.p._send_chain.assert_awaited_once()
        self.assertEqual(self.p._state["phase"],"cooldown")

    async def test_v4_provider_group_limit(self):
        await self.strategy("reel","return dict(action='HANDLED',text='ok')")
        self.host.config["sample"]["groups"]={A:[]}
        self.assertIsNone(self.host.provider("reel",A,t.G))
        self.assertTrue(self.host.provider("reel",B,t.G))

    async def test_v4_account_pause(self):
        from unittest.mock import patch
        from app.loop import LoopMixin
        await self.strategy("account","return dict(action='HANDLED',pause=True)")
        self.p._state.update(phase="cooldown")
        with patch.object(LoopMixin,"_tick_one",AsyncMock()) as tick:
            await self.p._tick_one()
            tick.assert_not_awaited()
            self.p._state.update(phase="wait_bite")
            await self.p._tick_one()
            tick.assert_awaited_once()

    async def test_v4_command_override(self):
        await self.strategy("command","return dict(action='HANDLED',reply='claimed')",
                            ["control_command","read_messages","reply"],commands=["/收益"])
        self.assertFalse(await self.host.decide("command",A,t.G,command="/发送"))
        self.assertEqual((await self.host.decide("command",A,t.G,command="/收益"))["reply"],"claimed")

    async def test_v4_no_cross_feature_override(self):
        await self.strategy("recovery","return dict(action='HANDLED',mode='custom',command='抛竿')")
        self.assertFalse(await self.host.decide("recovery",A,t.G))

    async def test_v4_stamina_eligibility(self):
        await self.strategy("stamina","return dict(action='HANDLED',item='123')")
        self.assertFalse(await self.host.decide("stamina",A,t.G,candidates={"24":10}))
        self.assertEqual((await self.host.decide("stamina",A,t.G,candidates={"123":1}))["item"],"123")
