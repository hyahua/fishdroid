import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from app import ocr
from app.config import JsonConfig
from app.flow8 import ocr_profile as profile


class ProfileTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        fields = ("_ENGINE", "_INIT_ERROR", "_OCR_THREADS", "_OCR_PARALLEL",
                  "_pressure", "_managed_parallel", "_pending_profile")
        for key in fields:
            self.addCleanup(setattr, ocr, key, getattr(ocr, key))
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_devices(self):
        for kind in ("Android", "Windows", "Linux"):
            for cores, ram in [(2,1736), (8,0), (1,8192)]:
                for plan in profile.plans(kind,cores,ram).values():
                    self.assertEqual(plan,dict(parallel=1,threads=1))
            for cores in (4,6,8,12,16):
                for plan in profile.plans(kind,cores,16384).values():
                    self.assertLessEqual(plan["parallel"]*plan["threads"],cores)
                    if kind!="Windows":
                        self.assertLessEqual(plan["parallel"],2)
        self.assertEqual(profile.plans("Android",8,6000)["recommended"],dict(parallel=1,threads=2))
        self.assertEqual(profile.plans("Windows",16,16000)["extreme"],dict(parallel=3,threads=4))

    def test_cgroup_quota_and_free(self):
        root = Path(self.tmp.name)
        for n, v in [("cpu.max","200000 100000"),("memory.max",2048*profile.MB),("memory.current",1400*profile.MB)]:
            (root/n).write_text(str(v))
        self.assertEqual(profile._limits(16,16000,7200,root),(2,2048,648))

    def test_auto_backoff_and_recovery(self):
        with patch.object(profile,"probe",return_value={"free":3000}) as device, \
             patch.object(profile,"_ticks",side_effect=[(0,0),(70,100),(72,200),(110,300),(180,400),(210,500)]), \
             patch.object(profile.time,"monotonic",side_effect=[0,3,6,9,12]):
            pressure=profile.Pressure()
            self.assertEqual(pressure.limit(2),2)
            self.assertEqual(pressure.limit(2),1)
            device.return_value["free"]=1000
            self.assertEqual(pressure.limit(2),1)
            device.return_value["free"]=3000
            self.assertEqual(pressure.limit(2),2)
            device.return_value["free"]=200
            self.assertEqual(pressure.limit(2),1)

    async def test_wait_for_idle(self):
        ocr._ENGINE=engine=object()
        ocr.set_threads(2)
        async with ocr._slot():
            ocr.configure_profile(1,1,False,True)
            self.assertIs(ocr._ENGINE,engine)
            self.assertEqual(ocr.concurrency(),1)
            self.assertEqual(ocr._OCR_THREADS,2)
        self.assertIsNone(ocr._ENGINE)
        self.assertEqual(ocr._OCR_THREADS,1)
        self.assertIsNone(ocr._pending_profile)

    async def test_endpoint(self):
        config=JsonConfig(Path(self.tmp.name)/"plugin.json",
            dict(webui_token="test",ocr_threads=3,ocr_parallel=1))
        p=SimpleNamespace(VERSION="8.0.3",plugins=SimpleNamespace(entries={}),conf=config,_get=config.get)
        async def handler(request):
            return await profile.endpoint(p,request)
        app=web.Application()
        path="/api/ocr-profile"
        app.router.add_get(path,handler)
        app.router.add_post(path,handler)
        async with TestClient(TestServer(app)) as c:
            self.assertEqual((await c.get(path)).status,403)
            c.session.headers.update({"X-Token":"test"})
            async def get():
                return await (await c.get(path)).json()
            async def save(mode, **opts):
                return await c.post(path,json=dict(mode=mode,revision=profile.revision(p)),**opts)
            self.assertTrue((await get())["prompt"])
            self.assertEqual((await save("bad")).status,400)
            self.assertEqual((await save("stable",headers={"Origin":"https://example.org"})).status,403)
            self.assertEqual((await save("keep")).status,200)
            self.assertNotIn("ocr_profile",config)
            self.assertFalse((await get())["prompt"])
            p.plugins.entries["fish_report"]={"version":"1.4.0"}
            self.assertTrue((await get())["prompt"])
            self.assertEqual((await c.post(path,json={"mode":"stable","revision":"old"})).status,409)
            for mode in profile.MODES:
                self.assertEqual((await save(mode)).status,200)
                self.assertFalse((await get())["prompt"])
                self.assertEqual(json.loads(config.path.read_text())["ocr_profile"],mode)
            p.VERSION="8.0.4"
            self.assertTrue((await get())["prompt"])
            with patch.object(config,"save_config",side_effect=OSError):
                self.assertEqual((await save("stable")).status,500)
            self.assertEqual(config["ocr_profile"],"auto")
            self.assertTrue((await get())["prompt"])
            self.assertEqual((await save("manual")).status,200)
            self.assertEqual(ocr._OCR_THREADS,3)
            self.assertEqual(ocr._OCR_PARALLEL,1)
            self.assertIsNone(ocr._managed_parallel)
