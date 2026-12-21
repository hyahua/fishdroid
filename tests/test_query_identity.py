"""API 4 text-only identity queries, using disposable state and a simulated hub."""
import asyncio
import time
import unittest
from unittest.mock import AsyncMock

import test_plugins as base
from app.event import OneBotEvent

A, B, G, BOT = base.A, base.B, base.t.G, base.t.BOT
QUERY = dict(api_version=4, scope="hybrid", mode="enhance", min_core_version="6.4.1",
             permissions=["panel","query_identity","write_settings"],
             requires_capabilities={"query_identity":1}, events=["on_action","on_query"],
             schema={"game_id":dict(type="string",default="")},
             actions={"identify":dict(label="查询昵称和 ID",query="identity",write=["game_id"])})
TEXT = "主人的昵称是「小鱼」，主人的ＩＤ是００１２"
SCRIPT = """if c["event"]=="on_action":return {"query":"identity"}
    assert c["data"]["boxes"]==[]
    if c["data"]["text"]!=%r:return {}
    return dict(accepted=True,settings_patch={"game_id":"0012"})""" % TEXT


class IdentityQuery(unittest.IsolatedAsyncioTestCase):
    setUp = base.PluginsTest.setUp
    asyncSetUp = base.PluginsTest.asyncSetUp
    install = base.PluginsTest.install

    async def test_manifest(self):
        self.assertTrue(self.host.inspect(base.pack(SCRIPT, **QUERY)))
        for change in (dict(permissions=["panel","write_settings"]),
                       dict(requires_capabilities={}),dict(requires_capabilities={"query_identity":2}),
                       dict(scope="account"),dict(events=["on_action"]),
                       dict(permissions=["panel","query_identity"]),
                       dict(permissions=["panel","query_record"],actions={"a":dict(label="查图",query="record")})):
            with self.subTest(change=change),self.assertRaises(ValueError):
                self.host.inspect(base.pack(SCRIPT, **dict(QUERY, **change)))

    async def enable(self):
        await self.install(SCRIPT,accounts=[A],**QUERY)
        h=self.host
        h.scan_timeout=1
        h.scan_idle=.2
        h.scan_gap=0
        self.p._state["phase"]="cooldown"
        self.p._image_bytes=AsyncMock(side_effect=AssertionError("unexpected image read"))
        self.assertNotIn("sample",h.image_subs())
        self.hub.send_group_msg.assert_not_awaited()
        return dict(id="sample",key="identify",action="action_start",accounts=[A],
                    confirm=h.entries["sample"]["sha256"])

    def reply(self,uid=A,room=G,sender=BOT,stamp=None,targets=(A,),text=TEXT,image=False):
        parts=[dict(type="at",data=dict(qq=t)) for t in targets]
        parts.append(dict(type="text",data=dict(text=text)))
        if image:
            parts.append(dict(type="image",data=dict(file="ignore")))
        return OneBotEvent(dict(self_id=uid,group_id=room,user_id=sender,post_type="message",
                           message_type="group",message_id=time.time_ns(),message=parts,
                           time=int(time.time()) if stamp is None else stamp))

    async def test_ownership_and_duplicate(self):
        args=await self.enable()
        h=self.host
        h.action_request(args)
        for _ in range(300):
            if h.scan_window:break
            await asyncio.sleep(.01)
        self.assertTrue(h.scan_window,h.action_status)
        now=int(time.time())
        for bad in (dict(uid=B),dict(room="90002"),dict(sender=B),dict(stamp=0),
                    dict(stamp=now-10),dict(stamp=now+60),dict(targets=(B,)),dict(targets=(A,A)),
                    dict(targets=(A,B)),dict(targets=(),text="@"+A+" "+TEXT),dict(image=True),
                    dict(text="昵称 ID "+"x"*512),dict(text="无关内容")):
            h.capture(self.reply(**bad))
            self.assertTrue(h.identity_inbox.empty(),bad)
        h.capture(self.reply(text="昵称 ID 未识别"))
        for _ in range(3):
            h.capture(self.reply())
        await h.scan_task
        self.assertEqual(h.options("sample",A)["game_id"],"0012")
        self.assertFalse(h.options("sample",B)["game_id"])
        self.assertEqual(h.stats["sample"]["calls"],3)
        self.assertIsNone(h.identity_inbox)
        self.hub.send_group_msg.assert_awaited_once_with(
            G,[dict(type="at",data=dict(qq=BOT)),dict(type="text",data=dict(text=" 我是谁"))],self_id=A)
        self.p._image_bytes.assert_not_awaited()

    async def test_failure_or_early_reply(self):
        args=await self.enable()
        async def fail(*a,**kw):
            self.host.capture(self.reply())
            return False
        self.hub.send_group_msg.side_effect=fail
        self.host.action_request(args)
        await self.host.scan_task
        self.assertIn("发送失败",self.host.action_status["rows"][0]["message"])
        self.assertFalse(self.host.options("sample",A)["game_id"])
        self.assertIsNone(self.host.identity_inbox)

    async def test_group_denied(self):
        args=await self.enable()
        self.host.config["sample"]["groups"]={A:[]}
        self.host.action_request(args)
        await self.host.scan_task
        self.hub.send_group_msg.assert_not_awaited()
        self.assertIsNone(self.host.scan_window)

    async def test_stopped_before_reply(self):
        args=await self.enable()
        self.host.scan_timeout=.12
        self.host.action_request(args)
        for _ in range(300):
            if self.host.scan_window:break
            await asyncio.sleep(.01)
        self.assertTrue(self.host.scan_window)
        self.host.action_request(dict(args,action="action_stop"))
        self.host.capture(self.reply())
        await self.host.scan_task
        self.assertFalse(self.host.options("sample",A)["game_id"])
        self.hub.send_group_msg.assert_awaited_once()
