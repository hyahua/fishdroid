import time
import unittest
from unittest.mock import AsyncMock, patch
import test_api5 as fx
import test_auto_shop as shop
from test_auto_shop import A, B, event


class RecordReuse(unittest.IsolatedAsyncioTestCase):
    setUp = fx.Flow.setUp
    async def asyncSetUp(self):
        window=patch.object(shop.a,"midnight_window",return_value=True)
        window.start()
        self.addCleanup(window.stop)
        await fx.Flow.asyncSetUp(self)
    close_host = fx.Flow.close_host
    install = fx.Flow.install
    restart = fx.Flow.restart
    start_market = fx.Flow.start_market
    picture = shop.ShopFlow.picture
    tick = shop.ShopFlow.tick
    sent = shop.ShopFlow.sent

    def snapshot(self, balance=3456, interval=10, **kw):
        now = time.time()
        st = self.p._state
        st.update(coins=balance, stats_last_coins=balance, stats_last_ts=now, last_record_ts=now)
        self.p._remember_shop_record(event(uid=self.p._current_uin(), **kw), "持有金币 "+str(balance), now-interval, now)

    async def test_wait_without_extra_query(self):
        self.s = await self.start_market()
        self.assertTrue(await self.tick())
        await self.picture("今日货架",shop.fixture())
        self.assertFalse(await self.tick())
        self.assertFalse(await self.tick(B))
        self.assertIsNone(self.s.owner)
        self.assertEqual(self.sent(), ["商店"])

    async def test_reuse_and_real_identity(self):
        self.s = await self.start_market()
        self.snapshot()
        await self.tick()
        await self.picture("今日货架", shop.fixture())
        await self.tick()
        self.assertEqual(self.sent(), ["商店", "我是谁"])
        text = "咱记得主人的昵称是“小鱼”呢，主人的ID是1234哦~"
        for change in (dict(target=B), dict(sender=B), dict(group=B), dict(age=100)):
            self.assertFalse(await self.s.consume(event(text=text, **change)))
        self.assertTrue(await self.s.consume(event(text=text)))
        await self.tick()
        self.assertEqual(self.s.funding.scans[A]["balance"], 3456)
        self.assertEqual(self.s.funding.scans[A]["id"], "1234")
        self.assertEqual(self.sent(), ["商店", "我是谁"])

    async def test_invalid_source(self):
        self.s = await self.start_market()
        now = time.time()
        for change in (dict(target=B), dict(sender=B), dict(group=B), dict(age=100)):
            self.snapshot(**change)
            self.assertIsNone(self.s.record_balance(A, now))
        self.snapshot(0)
        self.assertEqual(self.s.record_balance(A, now), 0)
        self.assertIsNone(self.s.record_balance(B, now))
        self.assertIsNone(self.s.record_balance(A, now+901))
        for key in ("last_reel_ts","pond_upgrade_sent_ts","last_record_ts","stats_last_ts"):
            with self.subTest(key=key), patch.dict(self.p._state, {key:now+1}):
                self.assertIsNone(self.s.record_balance(A, now))
        self.s.current(A, now)["transfer_ts"]=now
        self.assertIsNone(self.s.record_balance(A, now))

    async def test_identity_formats(self):
        self.s = await self.start_market()
        self.snapshot()
        await self.tick()
        await self.picture("今日货架", shop.fixture())
        await self.tick()
        req = self.s.wait
        for value in ("「甲”", "“乙」", "“甲”昵称是“乙”", "“甲”ID是2"):
            self.assertFalse(self.s.funding.receive(event(text="昵称是"+value+"，ID是1")))
        for value in ("「甲」", "『甲』", "【甲】", "“甲”"):
            self.s.wait = req
            self.assertTrue(self.s.funding.receive(event(text="昵称是"+value+"，ID是1")))
            self.assertEqual(self.s.private[A]["identity"], ("甲","1"))

    async def test_identity_timeout_does_not_repeat_shop(self):
        self.s = await self.start_market()
        self.snapshot()
        await self.tick()
        await self.picture("今日货架", shop.fixture())
        await self.tick()
        self.s.wait["time"] -= 65
        for _ in range(4):
            await self.tick()
        self.assertTrue(self.s.book["accounts"][A]["identity_failed"])
        self.assertEqual(self.sent(), ["商店","我是谁"])

    async def test_fixed_identity_across_restart_rollover_and_rename(self):
        self.s = await self.start_market()
        self.snapshot(7000)
        await self.tick()
        await self.picture("今日货架", shop.fixture())
        await self.tick()
        self.assertTrue(await self.s.consume(event(text="昵称是「初名」，ID是00123")))
        self.s = shop.a.Shop(self.p,"new_market")
        self.s.book["day"]="2000-01-01"
        self.h.config["new_market"]["overrides"].setdefault(A,{})["shop_nickname"]="新名"
        await self.tick()
        await self.picture("今日货架",shop.fixture())
        await self.tick()
        scan=self.s.funding.scans[A]
        self.assertEqual((scan["nick"],scan["id"]),("新名","00123"))
        self.assertEqual(self.sent(),["商店","我是谁","商店"])

    async def test_midnight_carry_requires_proof_and_no_intervening_cost(self):
        self.s=await self.start_market()
        now=57630
        self.s.current(A,57590)["purchase_ts"]=57561
        self.s.current(A,now)
        self.snapshot(3000)
        state=self.p._state
        state.update(last_reel_ts=0,last_record_ts=57565,stats_last_ts=57600)
        source=state["shop_record_source"]
        source.update(sent=57560,ts=57565)
        self.assertIsNone(self.s.record_balance(A,now,shopping=True))
        source.update(sent=57562)
        self.assertIsNone(self.s.record_balance(A,now))
        self.assertEqual(self.s.record_balance(A,now,shopping=True),3000)
        source.pop("coins")
        self.assertIsNone(self.s.record_balance(A,now,shopping=True))

    async def test_normal_record_path(self):
        from app.daily_stats import DailyStats
        from app import ocr
        self.s = await self.start_market()
        path = self.root/"sample.jpg"
        path.write_bytes(b"mock")
        stats = DailyStats(self.root/"stats.json")
        self.p._state.update(record_ask_ts=time.time()-3,refresh_stage="record")
        with (patch.object(ocr,"ensure_available",AsyncMock(return_value=True)),
              patch.object(ocr,"recognize",AsyncMock(return_value=("当前体力 80/100 持有金币 3660", []))),
              patch("app.snapshots.save_snapshot"), patch("app.daily_stats.get_daily_stats",return_value=stats)):
            await self.p._handle_image(shop.Image(path=str(path)),"record",event=event())
        self.assertEqual(stats.today(A)["coins"], 3660)
        self.assertEqual(self.s.record_balance(A,time.time()), 3660)
        self.assertEqual(self.sent(), [])

    async def test_ordinary_shop_waits_for_record(self):
        self.s = await self.start_market()
        self.h.config["new_market"]["settings"]["funding_enabled"] = False
        self.assertTrue(await self.tick())
        await self.picture("今日货架",shop.fixture())
        self.assertFalse(await self.tick())
        self.assertFalse(await self.tick(B))
        self.assertIsNone(self.s.owner)
        self.assertEqual(self.sent(), ["商店"])

    async def test_ordinary_shop_reuses_balance(self):
        self.s = await self.start_market()
        self.h.config["new_market"]["settings"]["funding_enabled"] = False
        self.snapshot()
        await self.tick()
        await self.picture("今日货架", shop.fixture())
        await self.tick()
        self.assertTrue(self.s.book["accounts"][A]["done"])
        self.assertEqual(self.sent(), ["商店"])

    async def test_stale_between_shop_and_identity(self):
        self.s = await self.start_market()
        self.snapshot()
        await self.tick()
        await self.picture("今日货架", shop.fixture())
        self.p._state["pond_upgrade_sent_ts"] = time.time()
        self.assertFalse(await self.tick())
        self.assertIsNone(self.s.owner)
        self.assertEqual(self.sent(), ["商店"])

    async def test_two_accounts_transfer_rechecks_only_after_confirmation(self):
        self.s = await self.start_market()
        for uid, coins, nick, player in [(A, 8000, "甲", "001"), (B, 2000, "乙", "002")]:
            self.p._UIN.set(uid)
            self.snapshot(coins)
            if uid==A:
                await self.tick(uid)
                await self.picture("今日货架", shop.fixture())
            else:
                self.s.cache_bag(uid,shop.bag(),time.time()-1)
            await self.tick(uid)
            self.assertTrue(await self.s.consume(event(uid, text=f"昵称是“{nick}”，ID是{player}")))
            await self.tick(uid)
        self.assertEqual(self.sent(), ["商店", "我是谁", "我是谁", "赠送金币 002 1950"])
        self.p._UIN.set(A)
        self.p._state["last_send_ts"] = 0
        self.assertTrue(await self.s.consume(event(A, text="将为乙赠送1950金币哦，确定吗？")))
        await self.h.engine.tasks[("confirm", A)]
        self.assertEqual(self.sent()[-1], "是")
        success = event(A, text="赠送了1950金币喵~")
        success.message_obj.message_id = "102"
        self.assertTrue(await self.s.consume(success))
        for uid, coins in [(A, 6050), (B, 3950)]:
            await self.tick(uid)
            self.assertEqual(self.sent()[-1], "钓鱼记录")
            await self.picture(f"当前体力 80/100 持有金币 {coins}", [])
            self.assertIsNone(self.s.record_balance(uid, time.time()))
        self.assertIsNone(self.s.funding.transaction(A))
        self.assertEqual(self.sent().count("钓鱼记录"), 2)
