"""Offline scheduler checks. No live accounts or messages."""
import asyncio
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from app import ocr, snapshots
import test_runtime as t


class Refresh(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        t.RuntimeTest.setUp(self)
        p=self.p
        p._log_event=Mock()
        p._send=AsyncMock(return_value=True)
        p._decide=AsyncMock(return_value=False)
        p._schedule_next_cast=Mock()
        p._signin_times=lambda: []
        p._pond_upgrade_due=lambda: False
        p._maybe_auto_discard=AsyncMock(return_value=False)
        p._state.update(phase="cooldown",stamina=40,stamina_max=142,stamina_ts=time.time(),
                        next_cast_at=time.time()+900,casts_since_refresh=7,
                        rotate_harvests_since_record=3)

    async def picture(self, text, **options):
        f=self.root/"sample.jpg"
        f.write_bytes(b"sample")
        with (patch.object(ocr,"ensure_available",AsyncMock(return_value=True)),
              patch.object(ocr,"recognize",AsyncMock(return_value=(text,[]))),
              patch.object(snapshots,"save_snapshot"),patch("app.daily_stats.get_daily_stats")):
            await self.p._handle_image(SimpleNamespace(url="",file=str(f),path=""),"record",event=t.event("",**options))

    async def test_record_adoption(self):
        p=self.p
        await p.cmd_record("manual.record")
        p._state["casts_since_refresh"]+=1
        await self.picture("当前体力 40/142 业力 312 灵视 1000")
        self.assertEqual(p._state["casts_since_refresh"],1)
        self.assertEqual(p._state["rotate_harvests_since_record"],0)

    async def test_rejected_images(self):
        p=self.p
        await p.cmd_record()
        for opts in (dict(age=75),dict(owner=t.B)):
            await self.picture("当前体力 40/142 业力 312",**opts)
            self.assertEqual(p._state["casts_since_refresh"],7)
        await self.picture("无法识别")
        self.assertEqual(p._state["casts_since_refresh"],7)

    async def test_shared(self):
        p=self.p
        await asyncio.gather(*(p.cmd_record() for _ in range(20)))
        self.assertEqual(p._send.await_count,1)
        self.assertFalse(await p.cmd_bag())
        self.assertEqual(p._expect,"record")

    async def test_last_reply_still_processing(self):
        p=self.p
        p._state.update(refresh_stage="record",refresh_ts=time.time()-140,
                        refresh_attempts=3,refresh_reason="cast_cycle")
        await p.cmd_record()
        self.assertTrue(await p._process_refresh_chain())
        p._expect=None
        entered,release=asyncio.Event(),asyncio.Event()
        async def recognize(path):
            entered.set()
            await release.wait()
            return "当前体力 40/142 业力 312 灵视 1000",[]
        f=self.root/"last.jpg"
        f.write_bytes(b"sample")
        with (patch.object(ocr,"ensure_available",AsyncMock(return_value=True)),
              patch.object(ocr,"recognize",recognize),patch.object(snapshots,"save_snapshot"),
              patch("app.daily_stats.get_daily_stats")):
            task=asyncio.create_task(p._handle_image(SimpleNamespace(url="",file=str(f),path=""),"record",event=t.event("")))
            await asyncio.wait_for(entered.wait(),2)
            self.assertTrue(await p._process_refresh_chain())
            self.assertEqual(p._state["refresh_stage"],"record")
            release.set()
            await task
        self.assertEqual(p._state["refresh_stage"],"bag")
        await p._process_refresh_chain()
        self.assertEqual(p._send.await_args.args[1],"背包")
        self.assertEqual(p._send.await_count,2)

    async def test_mention_and_time_sources(self):
        from app.components import At
        p=self.p
        now=time.time()
        stamp=now-1
        p._state.update(record_ask_ts=now-5,accepted_record_ts=(now-60)*1000)
        def check(*extra):
            event=t.event("")
            event.get_messages().extend(extra)
            return p._record_rejection(event,stamp,now-5,now)
        self.assertEqual(check(At("227"),At(t.BOT)),"")
        self.assertEqual(check(At("999999")),"multiple_targets")
        self.assertEqual(check(At("999999",synthetic=True)),"")
        self.assertEqual(p._image_seconds(1700000000000),1700000000)
        p._state["accepted_record_ts"]=now+3600
        self.assertEqual(check(),"")
        p._state["accepted_record_ts"]=stamp
        self.assertEqual(check(),"duplicate")
        self.assertEqual(p._record_rejection(t.event(""),now+60,now-5,now),"future_time")

    async def test_rotate_four(self):
        p=self.p
        p.conf.update(fishing_mode="rotate",rotate_record_every=4,refresh_every_casts=1)
        for i in range(1,5):
            p._state.update(rotate_harvests_since_record=i,harvest_ready_until=time.time()+700)
            await p._tick_one()
            self.assertEqual(p._state.get("refresh_stage") or "", "record" if i==4 else "")
            self.assertEqual(p._state["rotate_harvests_since_record"],i)
        await p._account_tick(t.A,refresh_only=True)
        self.assertEqual(p._expect,"record")
        await self.picture("当前体力 40/142 业力 312 灵视 1000")
        await p._account_tick(t.A,refresh_only=True)
        self.assertEqual(p._expect,"bag")
        self.assertEqual(p._send.await_count,2)

    async def test_refresh_only_never_cast(self):
        self.p._tick_one=AsyncMock()
        await self.p._account_tick(t.A,refresh_only=True)
        self.p._tick_one.assert_not_awaited()

    async def test_items_reuse(self):
        p=self.p
        p._state.update(last_record_ts=time.time(),accepted_record_ts=time.time()-1)
        self.assertTrue(p._start_refresh_chain("items"))
        self.assertEqual(p._state["refresh_stage"],"bag")

    async def test_no_cd_side_query(self):
        p=self.p
        p.conf.update(fishing_mode="rotate",rotate_record_every=4)
        for reason in ("items","harvest_cd","bait"):
            self.assertFalse(p._start_refresh_chain(reason))
        self.assertTrue(p._start_refresh_chain("shortage"))

    async def test_starhole_harvest_chain(self):
        p=self.p
        p.conf.update(fishing_mode="starhole",rotate_record_every=4,refresh_every_casts=1)
        p._state.update(starhole_phase="rotate",rotate_harvests_since_record=0,
                        stamina=1,stamina_max=160)
        for i in range(1,5):
            self.assertTrue(await p.cmd_cast())
            self.assertEqual(p._state["rotate_harvests_since_record"],i)
            self.assertFalse(p._state["harvest_bag_pending"])
            await p._tick_one()
            self.assertEqual(p._send.await_count,i)
            self.assertEqual(p._state.get("refresh_stage") or "", "record" if i==4 else "")
        await p._account_tick(t.A,refresh_only=True)
        await self.picture("当前体力 40/160 业力 312 灵视 1000")
        self.assertEqual(p._state["rotate_harvests_since_record"],0)
        await p._account_tick(t.A,refresh_only=True)
        self.assertEqual([c.args[1] for c in p._send.await_args_list[-2:]],["钓鱼记录","背包"])
        self.assertEqual(p._send.await_count,6)

    async def test_notice(self):
        p=self.p
        p._state.update(phase="wait_bite",last_cast_ts=time.time()-2)
        p._expect="bag"
        p._state["bag_asked_ts"]=time.time()
        await p.on_group_message(t.event("开始抛竿 当前体力 38／148"))
        self.assertEqual(p._state["stamina_max"],148)
        self.assertEqual(p._state["stamina"],38)

    async def test_queue(self):
        seen=[]
        old=ocr._OCR_PARALLEL
        self.addCleanup(ocr.set_parallel,old)
        ocr.set_parallel(1)
        async def job(level):
            token=ocr.memory_gate.set(SimpleNamespace(priority=level))
            try:
                async with ocr._slot():
                    seen.append(level)
            finally:
                ocr.memory_gate.reset(token)
        async with ocr._slot():
            tasks=[asyncio.create_task(job(n)) for n in (4,2,1,3)]
            await asyncio.sleep(0)
            tasks[1].cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
        self.assertEqual(seen,[1,3,4])
        self.assertEqual(ocr._busy,0)


import test_api5 as api


class Request(unittest.IsolatedAsyncioTestCase):
    setUp=api.Flow.setUp
    asyncSetUp=api.Flow.asyncSetUp
    close_host=api.Flow.close_host
    install=api.Flow.install

    async def test_authorized_request(self):
        raw=api.plugin("return dict(request_snapshot='record')",
                       permissions=["query_record","read_resources","panel"],
                       requires_capabilities={"snapshot_scheduler":1})
        await self.install(raw)
        p=self.p
        p.cmd_record=AsyncMock(return_value=True)
        await self.h.prepare()
        await self.h.invoke("sample","on_panel",t.A,{},3)
        engine=self.h.engine
        self.assertTrue(await engine.dispatch_snapshot(t.A))
        p.cmd_record.assert_awaited_once()
        self.assertNotIn("items",engine.snapshot("sample",t.A))
        with self.assertRaises(ValueError):
            engine.submit("sample",t.A,{},dict(request_snapshot="bag"))
        engine.submit("sample",t.A,{},dict(request_snapshot="record"))
        self.h.config["sample"]["enabled"]=False
        self.assertFalse(await engine.dispatch_snapshot(t.A))
