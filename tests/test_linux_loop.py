"""Regression coverage for the task API available in Ubuntu 22.04."""
import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.main import Main


class LinuxLoop(unittest.IsolatedAsyncioTestCase):
    async def test_legacy_task_stays_running(self):
        task = SimpleNamespace(done=lambda: False, cancelled=lambda: False)
        plugin = SimpleNamespace(_task=task)
        with patch.object(asyncio, "create_task") as spawn:
            Main._ensure_loop(plugin)
            spawn.assert_not_called()
        self.assertIs(plugin._task, task)

    async def test_live_dispatch_does_not_duplicate_loop(self):
        plugin = SimpleNamespace(_task=asyncio.current_task())
        Main._ensure_loop(plugin)
        self.assertIs(plugin._task, asyncio.current_task())
