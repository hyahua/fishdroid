"""Signed report delivery with a fake QQ adapter."""
import os
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
import test_item_extensions as fixture

A,B=fixture.A,fixture.B
C="99887766"

class ReportDestination(unittest.IsolatedAsyncioTestCase):
    setUp=fixture.Items.setUp
    asyncSetUp=fixture.Items.asyncSetUp
    close_host=fixture.Items.close_host
    install=fixture.Items.install

    @unittest.skipUnless(os.getenv("DIGEST_TEST_ZIP"), "supply signed angler_digest package")
    async def test_signed_digest(self):
        host=self.h
        m=await self.install(Path(os.environ["DIGEST_TEST_ZIP"]).read_bytes(),[A,B],
            trusted=False, settings=dict(channel="群聊",group_id=C))
        self.assertTrue(m["signed"])
        await self.check_delivery(m["id"])

    async def test_local_approval_is_not_signature(self):
        await self.install(fixture.Items.raw(self),[A,B],trusted=False)
        host=self.h
        m=host.entries["sample"]
        m["permissions"]=["send_group"]
        host.config["sample"]["settings"].update(channel="群聊",group_id=C)
        self.assertEqual(host.report_destination("sample",A),"")
        self.assertFalse(m["trusted"])
        m["signed"]=True
        self.assertEqual(host.report_destination("sample",A),"")
        m["trusted"]=True
        await self.check_delivery("sample")

    async def check_delivery(self,n):
        h,p=self.h,self.p
        row=h.config[n]
        self.assertFalse(h.permitted(n,A,C))
        self.assertIn(C,h.profiles(n)[A]["cards"])
        row["groups"]={B:[]}
        self.assertNotIn(C,h.profiles(n)[B]["cards"])
        p.hubs[A]=object()
        p._plugin_send_group=AsyncMock(return_value=True)
        msg=dict(event="on_panel",uid="",data={})
        item=dict(to="group",uid=A,group=C,text="日报")
        with patch("app.plugins_530.asyncio.sleep",new=AsyncMock()):
            for event in ("on_panel","on_timer"):
                msg["event"]=event
                await h.deliver(n,h.generation,msg,item)
            self.assertEqual(p._plugin_send_group.await_count,2)
            check=p._plugin_send_group.call_args.args[-1]
            self.assertTrue(check())
            for changed in (dict(group="88776655"),dict(uid=B)):
                with self.assertRaises(ValueError):
                    await h.deliver(n,h.generation,msg,{**item,**changed})
            row["settings"]["channel"]="管理员私聊"
            self.assertFalse(check())
            row["settings"]["channel"]="群聊"
            row["enabled"]=False
            self.assertFalse(check())
