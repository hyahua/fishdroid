"""Offline integration tests. All sends terminate at test_runtime's simulated OneBot hub."""
import base64
import hashlib
import os
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch, Mock

import test_runtime as t
from app import ocr, parser
from app.main import ShopMixin
import sys

a = sys.modules[ShopMixin.__module__]
from app.main import ConsolePlugins
from app.event import OneBotEvent
from app.components import Image

A,B,BOT,G = t.A,t.B,t.BOT,t.G
PACKAGE = Path(os.environ.get("SHOP_ZIP", Path(__file__).resolve().parents[2]/"fishdroid-plugins/examples/plugins/auto_shop.zip"))
RECORD = "当前体力 50/100 持有金币 1,700"
REPLY = "购买了「引潮饵」×3，花费 1950 金币。\n当前持有：3 个\n剩余金币：132986\n今日剩余 0"


def box(x,y,t):
    return dict(x0=x,y0=y,x1=x+24,y1=y+15,text=t)


def bag(iid=None,held=0):
    boxes = [box(1,1,"鱼饵 0 件"),box(1,55,f"消耗品 {int(bool(iid))} 件")]
    if iid:
        boxes.extend([box(150,100,f"ID {iid}"),box(310,100,f"持有 {held}/10")])
    return boxes


def fixture():
    boxes = [box(61,354,"今日货架共5件")]
    for k,(iid,name,price,left,cap) in enumerate([
            (5,"引潮饵","650","3/3",30),(13,"温石售馨","600","0/3",10),
            (33,"微光","520","2/2",10),(45,"脱壳饵","370","3/3",30),
            (88,"寻宝罗盘","2,600","1/1",10)]):
        x = 64+222*k
        boxes.extend([box(x+150,412,"ID "+str(iid)),box(x,445,name),box(x,596,price+"金币"),
                      box(x,625,"存货"+left),box(x+125,626,f"持有0/{cap}")])
    return boxes


def event(uid=A, text=None, age=0, sender=BOT, group=G, target=None):
    part = dict(type="image",data=dict(file="base64://dGVzdA==")) if text is None else dict(type="text",data=dict(text=text))
    return OneBotEvent(dict(self_id=uid,group_id=group,user_id=sender,time=int(time.time())-age,
                            message_id=100,message=[dict(type="at",data=dict(qq=target or uid)),part]))


class Recognition(unittest.TestCase):
    def test_cards(self):
        cards = a.shelf(fixture())
        self.assertEqual([r["id"] for r in cards],[5,13,33,45,88])
        self.assertEqual([r["price"] for r in cards],[650,600,520,370,2600])
        self.assertEqual(cards[1]["left"],0)
        self.assertNotIn("held",a.shared(cards)[0])
        self.assertNotIn("left",a.shared(cards)[0])

    def test_bad_data(self):
        for i,text in [(1,'ID33'),(2,'温石'),(3,'0金币'),(3,'2,60金币'),(4,'存货5/3'),(5,'持有31/30')]:
            cells=fixture()
            cells[i]["text"]=text
            self.assertFalse(a.shelf(cells),text)
        self.assertFalse(a.shelf(fixture()[:-1]))
        self.assertEqual(a.whitelist("5、33 45，88"),{5,33,45,88})
        self.assertFalse(a.whitelist("5,z"))

    def test_receipt(self):
        self.assertEqual(a.receipt(REPLY),dict(name="引潮饵",count=3,cost=1950,held=3,coins=132986,left=0))
        self.assertFalse(a.receipt(REPLY[:-1]))

    def test_purchase_window_boundaries_and_split_header(self):
        for ts,expected in [(57599,False),(57600,True),(58199,True),(58200,False)]:
            self.assertEqual(a.midnight_window(ts),expected)
        boxes=[box(25,318,"一消耗品"),box(123,322,"1件"),box(150,408,"ID 16"),box(310,408,"持有2/5")]
        self.assertEqual(a.bag_counts(boxes,[dict(id=17,cap=10)]),{17:0})
        boxes.append(box(725,5,"第1/2页"))
        self.assertEqual(a.bag_counts(boxes,[dict(id=17,cap=10),dict(id=16,cap=5)]),{16:2})

    def test_rollover(self):
        self.assertEqual(a.day(57599),"1970-01-01")
        self.assertEqual(a.day(57600),"1970-01-02")

    @unittest.skipUnless(os.getenv("SHOP_IMAGE"), "set SHOP_IMAGE to replay original")
    def test_original(self):
        ocr.set_threads(2)
        self.assertTrue(ocr.available())
        _,boxes=ocr._run(os.environ["SHOP_IMAGE"])
        self.assertEqual(a.shelf(boxes),a.shelf(fixture()))


@unittest.skipUnless(PACKAGE.is_file(), "set SHOP_ZIP to the signed auto_shop plugin")
class ShopFlow(unittest.IsolatedAsyncioTestCase):
    setUp = t.RuntimeTest.setUp

    async def asyncSetUp(self):
        if self._testMethodName == "test_recheck":
            # Its 75-second replay must remain within one game day, even near midnight.
            clock = patch.object(time, "time", return_value=1767240000.0)
            clock.start()
            self.addCleanup(clock.stop)
        window=patch.object(a,"midnight_window",return_value=True)
        window.start()
        self.addCleanup(window.stop)
        p=self.p
        p._all_uins=lambda:[A,B]
        p.hubs[B]=self.hub
        self.hub._connections[B]=1
        self.hub.status=lambda:dict(connected=True)
        self.h=p.plugins=ConsolePlugins(p,self.root)
        self.h.start()
        self.addAsyncCleanup(self.h.close)
        pkg=PACKAGE.read_bytes()
        self.sha=hashlib.sha256(pkg).hexdigest()
        await self.h.change(dict(action="install",confirm=self.sha,zip=base64.b64encode(pkg).decode()))
        await self.h.change(dict(action="save",id=a.NAME,confirm=self.sha,config=dict(
            accounts=[A,B],enabled=True,groups={A:[G],B:[G]},settings={"whitelist":"5,33"},
            overrides={B:{"whitelist":"13"}})))
        p._shop=self.s=a.Shop(p)
        self.now=time.time()
        self.row=self.s.current(A,self.now)
        for uid in (B, A):
            self.record(uid, RECORD)

    def record(self, uid, text):
        self.p._UIN.set(uid)
        coins = int(text.split("持有金币 ")[1].replace(",", ""))
        now = time.time()
        self.p._state.update(coins=coins, stats_last_coins=coins, stats_last_ts=now, last_record_ts=now)
        self.p._remember_shop_record(event(uid), text, now-1, now)

    async def tick(self,uid=A):
        self.p._UIN.set(uid)
        self.p._state["last_send_ts"]=0
        self.s.last=time.time()-6
        return await self.s.step(uid,time.time())

    async def picture(self, text, boxes):
        with patch.object(ocr,"recognize",AsyncMock(return_value=(text,boxes))):
            self.assertTrue(await self.s.consume(event(self.p._current_uin())),str(self.h.logs))

    async def start(self, coins=RECORD):
        self.record(A, coins)
        self.assertTrue(await self.tick())
        self.assertEqual(self.s.wait["kind"],"shop")
        await self.picture("今日货架",fixture())
        await self.tick()

    def sent(self):
        calls=self.hub.send_group_msg.await_args_list
        for c in calls:
            self.assertEqual(c.args[0],G)
            self.assertEqual(c.args[1][0],{"type":"at","data":{"qq":BOT}})
        return [c.args[1][1]["data"]["text"].strip() for c in calls]

    async def test_budget_and_refresh(self):
        await self.start()
        self.assertEqual(self.sent(),["商店","商店 33 2"],str(self.h.logs))
        msg=event(text="购买了「微光」×2，花费 1040 金币。当前持有：2 个 剩余金币：660 今日剩余 0")
        await self.s.consume(msg)
        await self.s.consume(msg)
        await self.tick()
        self.assertEqual(self.sent()[-1],"商店 5 1")
        await self.s.consume(event(text="购买了「引潮饵」×1，花费 650 金币。当前持有：1 个 剩余金币：10 今日剩余 2"))
        await self.tick()
        await self.tick()
        self.assertEqual(self.row["bought"],3)
        self.assertEqual(self.p._state["refresh_stage"],"record")
        self.assertEqual(self.p._state["refresh_reason"],a.NAME)
        self.assertFalse(self.s.book["posts"])
        self.s=a.Shop(self.p)
        await self.tick()
        self.assertEqual(self.sent(), ["商店", "商店 33 2", "商店 5 1"])

    async def test_quantity(self):
        card=a.shelf(fixture())[0]
        for coins,held,want in [(649,0,0),(650,0,1),(1400,0,2),(1950,0,3),(2000,29,1),(2000,30,0)]:
            r=await self.h.dispatch("on_action",A,dict(key="shop_plan",group=G,
                coins=coins,cards=[dict(card,held=held)]),only=a.NAME)
            self.assertEqual(r.get("orders"),[[5,want]] if want else [],str(self.h.logs))

    async def test_sharing(self):
        # B was already connected when the day's store refreshed.
        self.s.observed[B] = time.time() - 4
        await self.tick()
        await self.tick(B)
        self.assertEqual(self.sent(),["商店"])
        self.p._UIN.set(A)
        await self.picture("今日货架",fixture())
        self.s.close(A,self.row,"无购买")
        self.s.observed[B]=time.time()
        await self.tick(B)
        self.assertEqual(self.sent(),["商店","商店 13 2"])
        self.assertTrue(await self.s.consume(event(B,"购买了「温石」×2，花费1200金币。当前持有：7个剩余金币：500今日剩余1")))
        self.assertEqual(self.hub.send_group_msg.await_args_list[-1].kwargs["self_id"],B)

    async def test_claim_survives_timeout_restart_and_bad_ocr(self):
        await self.tick()
        self.s.wait["time"]-=65
        await self.tick(B)
        self.s=a.Shop(self.p)
        for uid in (A,B,A,B):
            await self.tick(uid)
        self.assertEqual(self.sent(),["商店"])
        self.s.book["day"]="2000-01-01"
        await self.tick(B)
        await self.picture("今日货架",fixture()[:-1])
        await self.tick(A)
        self.assertEqual(self.sent(),["商店","商店"])

    async def test_after_window_reuses_normal_bag_without_extra_ocr(self):
        await self.tick()
        await self.picture("今日货架",fixture())
        with patch.object(a,"midnight_window",return_value=False):
            self.assertFalse(await self.tick(B))
            self.assertEqual(self.sent(),["商店"])
            self.p._state["bag_asked_ts"]=time.time()-1
            self.s.remember_bag(event(B,target=A),bag(13,9))
            await self.tick(B)
            self.assertEqual(self.sent(),["商店"])
            self.s.remember_bag(event(B),bag(13,9))
            await self.tick(B)
            self.assertEqual(self.sent(),["商店"])
            self.p._state.update(refresh_stage="record",refresh_reason="shortage",refresh_attempts=0,refresh_ts=time.time())
            await self.tick(B)
            self.assertEqual(self.sent(),["商店","商店 13 1"])
            with patch.object(ocr,"recognize",AsyncMock()) as recognize:
                self.assertFalse(await self.s.consume(event(B)))
                recognize.assert_not_awaited()

    async def test_shortage_merges_pending_chain(self):
        await self.tick()
        await self.picture("今日货架",fixture())
        self.p._state.update(refresh_stage="record",refresh_reason="shortage",
                             refresh_attempts=0,refresh_ts=time.time(),record_ask_ts=0)
        with patch.object(a,"midnight_window",return_value=False):
            await self.tick()
            self.assertEqual(self.sent(),["商店","商店 33 2"])
            self.assertTrue(await self.s.consume(event(text="购买了「微光」×2，花费1040金币。当前持有：2个剩余金币：660今日剩余0")))
            await self.tick()
            self.assertEqual(self.sent()[-1],"商店 5 1")
            self.assertTrue(await self.s.consume(event(text="购买了「引潮饵」×1，花费650金币。当前持有：1个剩余金币：10今日剩余2")))
            await self.tick()
            self.assertFalse(await self.tick())
            self.assertFalse(self.s.book["posts"])
            self.assertEqual(self.p._state["refresh_reason"],"shortage")
            self.assertEqual(self.p._state["refresh_stage"],"record")

    async def test_five_accounts_one_shelf_ocr(self):
        users=[A,B,"10003","10004","10005"]
        self.p._all_uins=lambda:users
        for u in users:
            self.p.hubs[u]=self.hub
            self.hub._connections[u]=1
            self.record(u,"持有金币 1950")
            self.p._state.update(phase="cooldown")
        await self.h.change(dict(action="save",id=a.NAME,confirm=self.sha,config=dict(
            accounts=users,enabled=True,groups={u:[G] for u in users},settings={"whitelist":"5"},overrides={})))
        with patch.object(ocr,"recognize",AsyncMock(return_value=("今日货架",fixture()))) as recognize:
            await self.tick()
            self.assertTrue(await self.s.consume(event(A)))
            for u in users:
                self.p._UIN.set(u)
                if u!=A:
                    self.p._state["bag_asked_ts"]=time.time()-1
                    self.s.remember_bag(event(u),bag())
                await self.tick(u)
                self.assertEqual(self.sent()[-1],"商店 5 3")
                self.assertTrue(await self.s.consume(event(u,REPLY.replace("132986","0"))))
                await self.tick(u)
                self.assertFalse(await self.s.consume(event(u)))
            self.assertEqual(recognize.await_count,1)
        self.assertEqual(self.sent(),["商店"]+["商店 5 3"]*5)
        self.assertEqual(set(self.s.book["posts"]),set(users))

    async def test_recheck(self):
        await self.tick()
        await self.picture("今日货架",fixture())
        self.s.close(A,self.row,"本轮结束")
        await self.tick(B)
        self.assertEqual(self.sent(),["商店","商店 13 2"])
        self.assertTrue(await self.s.consume(event(B,"背包已满")))
        await self.tick(B)
        self.assertNotIn(B,self.s.book["posts"])
        self.assertEqual(self.sent().count("商店 13 2"),1)
        self.s=a.Shop(self.p)
        for _ in range(3):
            await self.tick(B)
        self.assertEqual(self.sent(),["商店","商店 13 2"])
        # Windows can return the same clock tick for three back-to-back fixtures.
        # Keep the replay protection: an older snapshot must not unlock a retry.
        base=time.time()
        self.p._state["bag_asked_ts"]=self.s.book["accounts"][B]["deferred"]["13"]["time"]
        self.s.remember_bag(event(B),bag(13,9))
        self.assertTrue(self.s.book["accounts"][B]["waiting_space"])
        for index,boxes in enumerate([bag(13,10),[box(1,1,"消耗品 4件")],bag(13,9)],1):
            with patch.object(time,"time",return_value=base+index*25):
                self.p._state["bag_asked_ts"]=time.time()-1
                self.s.remember_bag(event(B),boxes)
                await self.tick(B)
                if index<3:
                    self.assertTrue(self.s.book["accounts"][B]["waiting_space"])
                    self.assertEqual(self.sent(),["商店","商店 13 2"])
        self.assertEqual(self.sent(),["商店","商店 13 2","商店 13 1"])

    async def test_unknown_order(self):
        await self.start()
        self.s=a.Shop(self.p)
        await self.tick()
        await self.picture("背包",bag())
        await self.tick()
        await self.picture(RECORD,[])
        await self.tick()
        self.assertEqual(self.sent().count("商店 33 2"),1)
        self.assertTrue(self.s.book["accounts"][A]["done"])
        self.assertFalse(self.s.book["posts"])

    async def test_lost_receipt_reconciled(self):
        await self.start()
        self.s.wait["time"]-=70
        await self.tick()
        self.s.delay.clear()
        await self.tick()
        await self.picture("背包",bag(33,2))
        await self.tick()
        await self.picture("当前体力 99/100 持有金币 660",[])
        self.assertEqual(self.row["bought"],2)
        await self.tick()
        self.assertEqual(self.sent()[-1],"商店 5 1")

    async def test_isolation(self):
        await self.start()
        for kw in [dict(sender=B),dict(target=B),dict(group=B),dict(age=100)]:
            self.assertFalse(await self.s.consume(event(text=REPLY,**kw)))
        self.assertIn("pending",self.row)
        self.assertNotIn("bought",self.row)
        self.assertEqual(self.p._state["items"][0]["id"],104)

    async def test_disabled(self):
        self.h.config[a.NAME]["groups"][A]=[]
        await self.tick()
        self.h.config[a.NAME]["groups"][A]=[G]
        self.p.conf.update(dry_run=True)
        await self.tick()
        self.p.conf.update(dry_run=False)
        self.h.config[a.NAME]["mode"]="observe"
        await self.tick()
        self.h.config[a.NAME]["mode"]="enhance"
        self.h.config[a.NAME]["settings"]["whitelist"]=""
        await self.tick()
        self.assertEqual(self.sent(),[])

    async def test_install_reload_remove(self):
        self.assertTrue(self.h.entries[a.NAME]["signed"])
        await self.h.change(dict(action="reload",id=a.NAME))
        self.assertEqual(self.h.options(a.NAME,B)["whitelist"],"13")
        await self.h.change(dict(action="remove",id=a.NAME))
        await self.tick()
        self.hub.send_group_msg.assert_not_awaited()

    async def test_no_shop_during_update_or_restart(self):
        from types import SimpleNamespace
        self.p.cloud_updater = SimpleNamespace(draining=True)
        self.assertFalse(self.s.ready(A))
        self.assertFalse(await self.tick())
        self.p.cloud_updater.draining = False
        self.p._restart_requested = True
        self.assertFalse(await self.tick())
        self.hub.send_group_msg.assert_not_awaited()

    async def test_actual_hook_and_image_route(self):
        with patch.object(ocr, "recognize", AsyncMock(return_value=("今日货架",fixture()))):
            await self.p._tick_one()
            self.assertEqual(self.sent(), ["商店"])
            await self.p.on_group_message(event())
            self.assertIsNone(self.s.wait)
            self.assertEqual(self.s.book["cards"], a.shared(a.shelf(fixture())))
        self.assertEqual(self.p._state["items"][0]["id"],104)

    async def test_partial_purchase_and_refresh_chain(self):
        await self.start()
        await self.s.consume(event(text="购买了「微光」×2，花费 1040 金币。当前持有：2 个 剩余金币：660 今日剩余 0"))
        await self.tick()
        await self.s.consume(event(text="「引潮饵」已售罄"))
        await self.tick()
        await self.tick()
        p=self.p
        self.assertEqual(p._state["refresh_stage"], "record")
        p._decide=AsyncMock(return_value=False)
        p._auto_discard_items=AsyncMock()
        p._schedule_next_cast=Mock()
        p._state["last_bag_ts"]=time.time()
        record="当前体力 80/100 持有金币 660"
        boxes=[box(1,10,"消耗品 1 件"),box(1,120,"微光"),box(65,120,"ID 33"),box(360,120,"持有 2/10")]
        path=self.root/"sample.jpg"
        path.write_bytes(b"mock")
        with (patch.object(ocr,"ensure_available",AsyncMock(return_value=True)),
              patch.object(ocr,"recognize",AsyncMock(side_effect=[(record,[]),("消耗品 1 件 微光 ID 33 持有 2/10",boxes)])),
              patch("app.snapshots.save_snapshot"),patch("app.daily_stats.get_daily_stats"),
              patch.object(p,"cmd_record",AsyncMock(return_value=True)) as cr,
              patch.object(p,"cmd_bag",AsyncMock(return_value=True)) as cb):
            await p._process_refresh_chain()
            cr.assert_awaited_once()
            await p._handle_image(Image(path=str(path)),"record",event=event())
            self.assertEqual(p._state["refresh_stage"],"bag")
            p._decide.assert_not_awaited()
            await p._process_refresh_chain()
            cb.assert_awaited_once()
            await p._handle_image(Image(path=str(path)),"bag",event=event())
            p._decide.assert_awaited_once()
            self.assertEqual(p._items[0]["id"],33)
            self.assertEqual(p._items[0]["held"],2)
            self.assertIsNone(p._state["refresh_stage"])

    async def test_offline_and_next_day(self):
        self.hub.status=lambda:dict(connected=False)
        await self.tick()
        self.assertEqual(self.sent(),[])
        self.hub.status=lambda:dict(connected=True)
        await self.tick()
        self.assertEqual(self.sent(),["商店"])
        self.s.current(A,time.time()+86400)
        self.assertIsNone(self.s.wait)
        self.assertFalse(self.s.book.get("cards"))
        self.assertFalse(await self.s.consume(event(text=REPLY,age=100)))

    async def test_all_skipped(self):
        await self.start("当前体力 30/50 持有金币 200")
        self.assertEqual(self.sent(),["商店"])
        self.assertTrue(self.row["done"])
        self.assertFalse(self.s.book["posts"])

    async def test_reduced_order_after_explicit_rejection(self):
        await self.start()
        self.assertTrue(await self.s.consume(event(text="金币不足")))
        self.s.delay.clear()
        await self.tick()
        await self.picture("背包",bag())
        await self.tick()
        await self.picture("当前体力 90/100 持有金币 650",[])
        await self.tick()
        self.assertEqual(self.sent()[-1],"商店 33 1")

    async def test_independent_limits(self):
        await self.tick()
        await self.picture("今日货架",fixture())
        self.s.close(A,self.row,"测试")
        self.s.cache_bag(B,bag(13,9),time.time())
        await self.tick(B)
        self.assertEqual(self.sent()[-1],"商店 13 1")
        self.assertNotIn("left",self.s.book["cards"][1])

    async def test_only_purchase_in_two_windows(self):
        with patch.object(a,"midnight_window",return_value=False):
            await self.tick()
            await self.picture("今日货架",fixture())
            for reason,stage,attempts in [("cast_cycle","record",0),("shortage","bag",0),("shortage","record",1),("",None,0)]:
                self.p._state.update(refresh_reason=reason,refresh_stage=stage,refresh_attempts=attempts,refresh_ts=time.time())
                self.assertFalse(await self.tick())
            self.assertEqual(self.sent(),["商店"])
            self.p._state.update(refresh_reason="shortage",refresh_stage="record",refresh_attempts=0,
                                 refresh_ts=time.time(),last_reel_ts=time.time())
            await self.tick()
            self.assertEqual(self.sent(),["商店","商店 33 2"])

    async def test_recent_balance_only_for_own_shortage_purchase(self):
        await self.tick()
        await self.picture("今日货架",fixture())
        st=self.p._state
        st.update(refresh_reason="shortage",refresh_stage="record",refresh_attempts=0,
                  refresh_ts=time.time(),last_reel_ts=time.time())
        now=time.time()
        self.assertIsNone(self.s.record_balance(A,now))
        self.assertEqual(self.s.record_balance(A,now,shopping=True),1700)
        self.assertIsNone(self.s.record_balance(A,now+901,shopping=True))
        with patch.dict(st,pond_upgrade_sent_ts=now):
            self.assertIsNone(self.s.record_balance(A,now,shopping=True))
        await self.tick()
        self.assertTrue(await self.s.consume(event(text="购买了「微光」×2，花费1040金币。当前持有：2个剩余金币：2660今日剩余0")))
        await self.tick()
        self.assertEqual(self.sent()[-1],"商店 5 1")

    async def test_limit_does_not_reopen_on_new_bag(self):
        await self.tick()
        await self.picture("今日货架",fixture())
        await self.tick(B)
        await self.s.consume(event(B,"今日限购已达到上限"))
        await self.tick(B)
        self.p._state["bag_asked_ts"]=time.time()
        self.s.remember_bag(event(B),bag())
        await self.tick(B)
        self.assertEqual(self.sent(),["商店","商店 13 2"])

    async def test_unknown_inventory(self):
        self.assertFalse(a.bag_counts([box(3,4,"鱼饵 2 件")],a.shelf(fixture())))
        self.assertEqual(a.bag_counts([box(3,4,"鱼饵 0 件")],a.shelf(fixture())),{5:0,45:0})

    async def test_no_replay_after_restart_before_refresh(self):
        await self.start("当前体力 50/100 持有金币 1040")
        await self.s.consume(event(text="购买了「微光」×2，花费 1040 金币。当前持有：2 个 剩余金币：0 今日剩余 0"))
        await self.tick()
        self.assertIn(A,self.s.book["posts"])
        self.s=a.Shop(self.p)
        await self.tick()
        self.assertEqual(self.p._state["refresh_reason"],a.NAME)
        self.assertEqual(self.sent(), ["商店", "商店 33 2"])
