import asyncio
import time
import unittest
from unittest.mock import patch
from types import SimpleNamespace

import test_runtime as t
from app import ocr
from app.runtime_524 import RECEIVED, INCOMING


class Timing(unittest.IsolatedAsyncioTestCase):
    setUp = t.RuntimeTest.setUp

    async def asyncSetUp(self):
        self.p._UIN.set(t.A)
        self.p.conf.update(global_send_interval=2)
        self.p._state.update(phase=t.PHASE_WAIT_BITE, last_cast_ts=time.time()-5)

    async def reel(self, reason="reel.auto.bite"):
        return await self.p._send(t.G, "收竿", True, reason=reason)

    async def test_global_lock_and_clock(self):
        p = self.p
        p._global_send_lock = asyncio.Lock()
        before = p._global_last_send_ts = time.time()
        async with p._global_send_lock:
            normal = asyncio.create_task(self.reel("reel.auto.timeout"))
            await asyncio.sleep(.03)
            self.assertFalse(normal.done())
            normal.cancel()
            await asyncio.gather(normal, return_exceptions=True)
        RECEIVED.set((time.time(), time.monotonic()))
        INCOMING.set(t.event("咬钩", age=3))
        async with p._global_send_lock:
            self.assertTrue(await asyncio.wait_for(self.reel(), .8))
        self.assertEqual(p._global_last_send_ts, before)
        trace = p._state["bite_trace"]
        self.assertGreaterEqual(trace["source_age_ms"], 2900)
        self.assertEqual(trace["outcome"], "sent")
        from app.state import StateMixin
        with patch.object(StateMixin,"_log_event") as log:
            p._log_event("[空竿] 测试")
            self.assertEqual(log.call_args.kwargs["signal"], "late_event")

    async def test_same_account_and_stale(self):
        self.p.conf.update(min_interval=1)
        self.p._state["last_send_ts"] = time.time()-.8
        start = time.monotonic()
        self.assertTrue(await self.reel())
        self.assertGreater(time.monotonic()-start,.12)
        self.p._state.update(last_reel_ts=time.time(), last_send_ts=0)
        self.assertFalse(await self.reel())
        self.hub.send_group_msg.assert_awaited_once()

    async def test_failure(self):
        self.hub.send_group_msg.return_value = False
        self.assertFalse(await self.reel())
        self.assertEqual(self.p._state["bite_trace"]["outcome"], "send_failed")

    async def test_warm_once(self):
        with patch.dict("sys.modules", {"app.cloud_guard":SimpleNamespace(available_mb=lambda:500)}), \
             patch.object(ocr,"_ENGINE",None), patch.object(ocr,"_INIT_ERROR",None), \
             patch.object(ocr,"commit_free_mb",return_value=800), patch.object(ocr,"_get_engine") as get:
            ocr.prewarm()
            ocr.prewarm()
            await ocr._WARM
            get.assert_called_once()
            with patch.object(ocr,"commit_free_mb",return_value=100):
                ocr.prewarm()
                await ocr._WARM
                get.assert_called_once()

    def test_exact_cache(self):
        import numpy as np

        class Reader:
            rec_batch_num = 2
            rec_image_shape = (3,48,320)
            sizes = []

            def __call__(self, images, word_box):
                self.sizes.append(len(images))
                return [(str(im.sum()), .99) for im in images], .1

        cache = ocr._TextCache(Reader())
        images = [np.zeros((8,i,3),dtype=np.uint8) for i in (30,10,80)]
        cache(images)
        images[0][0,0,0] = 1
        self.assertEqual(cache(images)[0], [("1",.99),("0",.99),("0",.99)])
        self.assertEqual(cache.sizes, [2,1,1])
        cache(images,True)
        self.assertEqual(cache.sizes[-1], 3)
