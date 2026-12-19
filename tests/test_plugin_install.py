import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.plugin_install import InstallHooks


class FakeHost:
    def __init__(self, root):
        self.data = root / "plugin-data"
        self.root = root / "plugins"
        self.platform = "windows"
        self.job_slots = asyncio.Semaphore(1)
        self.config = {"example": dict(sha256="abc", enabled=False)}
        self.entries = {"example": dict(id="example", api_version=4, install_patch=True,
                                        permissions=["background_task"], sha256="abc", signed=True)}
        self.updater = SimpleNamespace(install_lock=asyncio.Lock(), draining=False, task=None,
                                       _drain=AsyncMock(return_value=True))
        self.p = SimpleNamespace(cloud_updater=self.updater)
        self.cards = {}
        self.child = AsyncMock(return_value={"ok": True, "changed": True})

    def path(self, row):
        return self.root / "abc.zip"

    def inspect(self, raw):
        return self.entries["example"]

    def note(self, *args):
        pass

    def view(self):
        return {}

    async def _change(self, body):
        return self.view()


class Manager(InstallHooks, FakeHost):
    pass


class TestPluginInstall(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.h = Manager(Path(folder.name))
        self.h.root.mkdir()
        (self.h.root / "abc.zip").write_bytes(b"fixture")
        self.body = dict(action="install_patch", id="example", confirm="abc")
        await self.h._change(dict(action="install", confirm="abc"))

    async def test_consent_and_signature(self):
        h = self.h
        h.child.assert_not_awaited()
        with self.assertRaises(ValueError):
            await h._change(dict(self.body, confirm="other"))
        h.entries["example"]["signed"] = False
        with self.assertRaises(ValueError):
            await h._change(self.body)
        h.child.assert_not_awaited()

    async def test_no_change_or_replay(self):
        h = self.h
        h.child.return_value = dict(ok=True, changed=False)
        self.assertFalse((await h._change(self.body))["restart_pending"])
        with self.assertRaises(ValueError):
            await h._change(self.body)
        self.assertIsNone(h.patch_restart)

    async def test_failed_task(self):
        self.h.child.return_value = dict(ok=False, changed=True)
        with self.assertRaises(ValueError):
            await self.h._change(self.body)
        self.assertIsNone(self.h.patch_restart)

    async def test_wait_then_restart(self):
        h = self.h
        with patch("app.plugin_install.asyncio.sleep", new_callable=AsyncMock), \
                patch("app.restart.schedule_restart", return_value=True) as restart:
            self.assertTrue((await h._change(self.body))["restart_pending"])
            self.assertEqual(h.child.await_args.args[1]["uid"], "")
            self.assertFalse(h.config["example"]["enabled"])
            await h.patch_restart
            h.updater._drain.assert_awaited_once()
            restart.assert_called_once_with(h.p)

    async def test_drain_timeout(self):
        h = self.h
        h.updater._drain.return_value = False
        with patch("app.plugin_install.asyncio.sleep", new_callable=AsyncMock), \
                patch("app.restart.schedule_restart") as restart, self.assertLogs("fishing", "ERROR"):
            await h._change(self.body)
            await h.patch_restart
            self.assertFalse(h.updater.draining)
            restart.assert_not_called()
            self.assertIn("手动重启", h.cards["example"])
