"""Installation is storage only. A legacy browser cannot trigger an installer."""
import base64
import hashlib
import unittest
from unittest.mock import AsyncMock

from app.plugin_install import InstallHooks
from test_plugins import pack
import test_item_extensions as fixture


class OldClient(unittest.IsolatedAsyncioTestCase):
    setUp = fixture.Items.setUp
    asyncSetUp = fixture.Items.asyncSetUp
    close_host = fixture.Items.close_host

    async def test_refuse_signed_install_action(self):
        self.assertIsInstance(self.h, InstallHooks)
        self.h.entries["sample"] = dict(api_version=4,install_patch=True,
                                       permissions=["background_task"],trusted=True,signed=True)
        self.h.config["sample"] = dict(enabled=False,sha256="abc")
        with self.assertRaisesRegex(ValueError,"停用源码补丁"):
            await self.h.change(dict(action="install_patch", id="sample", confirm="abc"))
        self.h.child.assert_not_called()

    async def test_inspect_and_refuse_patch_at_install(self):
        raw = pack("return {}", api_version=4, min_core_version="6.4.0",
                   install_patch=True, memory_binding=True,integrated=True)
        data = dict(zip=base64.b64encode(raw).decode())
        m = (await self.h.change(dict(action="inspect",**data)))["manifest"]
        self.assertFalse(m["integrated"] or m.get("memory_binding"))
        self.assertTrue(m["compat_error"])
        with self.assertRaisesRegex(ValueError, "源码补丁"):
            await self.h.change(dict(action="install",confirm=hashlib.sha256(raw).hexdigest(),**data))
        self.assertFalse(self.h.view()["restart_pending"])
        self.h.child.assert_not_called()

    async def test_enable_does_not_replay_install_job(self):
        host = self.h
        host.child = AsyncMock(side_effect=AssertionError("unexpected task"))
        await fixture.Items.install(self,pack("return {}"))
        await host.change(dict(action="reload",id="sample"))
        self.assertTrue(host.live("sample",host.generation))
        host.child.assert_not_called()
