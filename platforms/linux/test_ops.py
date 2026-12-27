"""Run with Python 3.10+ from the Linux build directory."""
from pathlib import Path
import os
import tempfile
import time
import unittest
from unittest.mock import patch

import linux_ops as ops


class LinuxOps(unittest.IsolatedAsyncioTestCase):
    def test_pressure_hysteresis(self):
        self.assertTrue(ops.policy(180, False, 120))
        self.assertTrue(ops.policy(270, True, 120))
        self.assertFalse(ops.policy(270, False, 120))
        self.assertFalse(ops.policy(400, True, 120))

    def test_log_retention(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(ops, "ROOT", Path(tmp)):
            folder = Path(tmp)/"logs"
            folder.mkdir()
            keep = {"backend.log", "profit.log.1", "offering.log.2026-12-01", "state.json"}
            for name in keep | {"backend.log.3", "backend.log.2026-01-03.gz"}:
                f = folder/name
                f.touch()
                os.utime(f, (1, 1))
            (folder/"backend.log.2").touch()
            self.assertEqual(ops.cleanup(), 2)
            self.assertEqual({f.name for f in folder.iterdir()}, keep | {"backend.log.2"})

    async def test_send_latency(self):
        async def send(ok):
            return ok
        ops.latencies.clear()
        with patch.object(ops, "_failures", 0):
            self.assertTrue(await ops.timed(send(True)))
            self.assertFalse(await ops.timed(send(False)))
            self.assertEqual(len(ops.latencies), 1)
            self.assertEqual(ops._failures, 1)

    def test_no_supervisor(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ValueError):
                ops.switch()


if __name__ == "__main__":
    unittest.main()
