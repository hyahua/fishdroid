"""Offline bag pagination, using the layouts and stock limits of three real pages."""
import unittest
from unittest.mock import AsyncMock

import test_item_audit as fixture
import test_runtime as t
from app import item_catalog as catalog, parser

CONSUMABLE = [1,2,6,7,8,9,10,*range(13,39),48,49,52,*range(62,67),*range(88,94),97]
BAIT = [3,4,5,11,12,*range(39,47)]
CHARM = [47,51,68,70,71,72,74,76,77,78,79,80,81,94,95,96,99]
PAGES = [
    [("消耗品", 48, 1, CONSUMABLE[:30])],
    [("消耗品", 48, 31, CONSUMABLE[30:]), ("代币", 1, 1, [101]), ("鱼饵", 13, 1, BAIT[:11])],
    [("鱼饵", 13, 12, BAIT[11:]), ("护符", 17, 1, CHARM)],
]


def page(n, numbered=True):
    boxes = []
    def add(x, y, text):
        boxes.append(dict(x0=x, x1=x+50, y0=y, y1=y+16, text=text))
    if numbered:
        add(1100, 0, f"第 {n}/3 页")
    add(610, 60, "79")
    add(610, 90, "90")
    add(980, 60, "渎神 544/600")
    add(20, 200, "生效中3项")
    for i, name in enumerate(("星孔", "抄网", "拾荒者的罗网")):
        add(i*330+60, 250, name)
        add(i*330+210, 250, "护符位①")
    y = 330
    for section, count, start, ids in PAGES[n-1]:
        add(20, y, f"{section} 共{count}件·本页展示{start}-{start+len(ids)-1}")
        if section == "护符":
            y += 46
            for i, name in enumerate(("星孔", "抄网", "拾荒者的罗网")):
                add(60+330*i, y, f"护符位{i+1}{name}")
        for iid in ids:
            y += 85
            add(80, y, "动的书页" if iid==65 else catalog.name_of(iid))
            add(280, y, "1D65" if iid==65 else "ID"+str(iid))
            stock = {34:"持10/10", 65:"持5/5巴满", 89:"6/10", 3:"持2/10", 101:"持有172/9999"}
            add(990, y-9, stock.get(iid, f"持有1/{catalog.hold_limit(iid)}"))
        y += 70
    return boxes


class BagPages(unittest.IsolatedAsyncioTestCase):
    setUp = fixture.ItemAudit.setUp
    feed_bag = fixture.ItemAudit.feed_bag
    sent = fixture.ItemAudit.sent

    async def asyncSetUp(self):
        await fixture.ItemAudit.asyncSetUp(self)
        self.p._send = AsyncMock(return_value=True)
        self.p._state.update(items=[dict(id=6, held=3)])

    async def feed(self, n, **kw):
        self.p._expect = None
        await self.feed_bag(page(n, **kw), t.event("",mid=100+n))

    def test_limits(self):
        inventory = {i for i,r in catalog.CATALOG.items()
                     if r[1] in ("consumable","bait","charm","currency")}
        self.assertEqual(set(catalog.HOLD_LIMITS), inventory)
        self.assertEqual([catalog.hold_limit(i) for i in (50,61,103)], [1,1,3])
        self.assertTrue(all(catalog.hold_limit(i)==1 for i in catalog.CATALOG if catalog.is_charm(i)))
        self.assertEqual([catalog.hold_limit(i) for i in (3,4,5,16,20,48,53,67,101,102,104)],
                         [10,15,30,5,2,3,3,15,9999,3,3])
        self.assertIsNone(catalog.hold_limit(60))
        rows = {r["id"]:r for r in self.p._item_policy.catalog_rows(t.A)}
        self.assertIsNone(rows[51]["held"])
        self.assertEqual(rows[51]["total"], 1)
        self.assertEqual(rows[6]["total"], 10)

    def test_stock_conflicts_not_used(self):
        rows = parser.parse_bag("消耗品 3件 忘机 ID20 持有1/10 换宿 ID53 持有4/3 复眼 ID61 持有2/7")
        self.assertEqual([(r["held"],r["total"]) for r in rows], [(None,2),(None,3),(None,1)])
        self.assertEqual(parser.parse_bag("未收录 ID105 持有2/7")[0]["total"], 7)
        for n,pages in [(30,1),(31,2),(60,2),(61,3),(79,3),(90,3)]:
            self.assertEqual(parser.bag_page(f"背包容量：{n}/90 渎神544/600")["total"],pages)

    def test_confirmed_consumable_limits(self):
        rows = parser.parse_bag("消耗品 3件 神迹图腾 ID50 持有1/1 复眼 ID61 持有1/1 谵妄图腾 ID103 持有3/3")
        self.assertEqual([(r["id"],r["held"],r["total"]) for r in rows],
                         [(50,1,1),(61,1,1),(103,3,3)])

    def test_header_ignores_effects_and_skill_chips(self):
        self.assertEqual(parser.bag_page("空的虚空行囊 Lv.17 79/90 丰收 渎神544/600")["used"],79)
        self.assertIsNone(parser.bag_page("渎神544/600 生效中1项 巨浪剩余5/12", [{"text":"5/12"}])["used"])

    async def test_single_page_never_queries_a_second_page(self):
        p = self.p
        await p.cmd_bag()
        boxes = page(1)
        boxes[0]["text"] = "第1/1页"
        boxes[1]["text"] = "30"
        next(b for b in boxes if "共48件" in b["text"])["text"]="消耗品 共30件·本页展示1-30"
        await self.feed_bag(boxes)
        self.assertEqual(p._send.await_count, 1)
        self.assertEqual(len(p._items), 30)
        self.assertFalse(p._state["bag_page"]["partial"])

    async def test_first_page_only(self):
        from app import managed_items
        from app.auto_shop import bag_counts
        p = self.p
        self.assertTrue(p.bag_auto_page)
        p.conf.update(bag_auto_page=False)
        p._state["items"] = [dict(id=104, held=2)]
        self.assertTrue(await p.send_bag_now(t.A))
        await self.feed(1)
        self.assertEqual([c.args[1] for c in p._send.await_args_list], ["背包"])
        self.assertNotIn(t.A, p._bag_scans)
        self.assertIsNone(p._expect)
        self.assertEqual(len(p._items), 30)
        self.assertIsNone(p._find_item("104"))
        self.assertIsNone(p._find_item("3"))
        info = p._state["bag_page"]
        self.assertEqual((info["current"],info["total"],info["used"]), (1,3,79))
        self.assertTrue(info["partial"])
        self.assertFalse(managed_items.inventory(p._state)["complete"])
        self.assertFalse(parser.whole_section(info,"消耗品",p._items))
        self.assertEqual(bag_counts(page(1), [dict(id=3,cap=10)]), {})
        p._decide.assert_awaited_once()
        await self.feed(2)
        self.assertEqual(len(p._items), 30)
        p._decide.assert_not_awaited()

    async def test_first_page_with_missing_header(self):
        p=self.p
        p.conf.update(bag_auto_page=False)
        await p.cmd_bag()
        boxes=page(1, numbered=False)
        await self.feed_bag([b for b in boxes if b["y0"] >= 200])
        info=p._state["bag_page"]
        self.assertTrue(info["partial"])
        self.assertIsNone(info["used"])
        self.assertIsNone(info["total"])
        self.assertEqual(len(p._items),30)
        self.assertEqual(p._send.await_count,1)

    async def test_disable_while_waiting_for_page_two(self):
        p = self.p
        await p.cmd_bag()
        await self.feed(1)
        p.conf.update(bag_auto_page=False)
        await self.feed(2)
        self.assertEqual([c.args[1] for c in p._send.await_args_list], ["背包","背包2"])
        self.assertEqual(len(p._items), 60)
        self.assertTrue(p._state["bag_page"]["partial"])
        self.assertFalse(p._state["discard_bag_verified"])
        self.assertNotIn(t.A,p._bag_scans)
        self.assertIsNone(p._expect)
        p._decide.assert_awaited_once()

    async def test_queue_rechecks_switch(self):
        p = self.p
        await p.cmd_bag()
        async def toggle(*args, **kwargs):
            p.conf.update(bag_auto_page=False)
            return await type(p)._send(p, *args, **kwargs)
        p._send.side_effect=toggle
        await self.feed(1)
        self.hub.send_group_msg.assert_not_awaited()
        self.assertNotIn(t.A,p._bag_scans)
        self.assertEqual(len(p._items), 30)
        self.assertIsNone(p._expect)

    async def test_three_pages_once(self):
        p = self.p
        await p.cmd_bag()
        await self.feed(1)
        self.assertEqual(p._items,[dict(id=6, held=3)])
        p._decide.assert_not_awaited()
        await self.feed(1)
        self.assertEqual(p._expect,"bag")
        await self.feed(2)
        self.assertEqual(p._items,[dict(id=6, held=3)])
        p._decide.assert_not_awaited()
        await self.feed(3)
        p._decide.assert_awaited_once()
        self.assertEqual([c.args[1] for c in p._send.await_args_list],["背包","背包2","背包3"])
        self.assertTrue(p._state["discard_bag_verified"])
        self.assertEqual(set(p._state["active_effects"]),{"星孔","抄网","拾荒者的罗网"})
        info = p._state["bag_page"]
        self.assertFalse(info["partial"])
        self.assertEqual((info["used"],info["capacity"],len(p._items)),(79,90,79))
        self.assertEqual([parser.item_held_count(p._items,i) for i in [34,65,89,3,101]], [10,5,6,2,172])
        for section in ("消耗品","鱼饵","护符","代币"):
            self.assertTrue(parser.whole_section(info,section,p._items))
        await self.feed(3)
        p._decide.assert_not_awaited()
        self.assertEqual(len(p._items),79)

    async def test_auto_page_with_section_ranges_only(self):
        p = self.p
        await p.cmd_bag()
        for i in range(1,4):
            await self.feed(i,numbered=False)
        self.assertEqual(len(p._items),79)
        self.assertEqual(p._send.await_count,3)

    async def test_ring_without_page_label(self):
        p = self.p
        await p.cmd_bag()
        for i in range(1,4):
            boxes=page(i, numbered=False)
            # 固定图像右边界，页码缺失时仍可通过标题中间的圆环判断总页数。
            boxes.append(dict(x0=1100,x1=1150,y0=90,y1=106,text="双生"))
            self.assertEqual(parser.bag_page("",boxes)["used"],79)
            await self.feed_bag(boxes,t.event("",mid=100+i))
        self.assertEqual(len(p._items),79)
        self.assertEqual(p._send.await_count,3)

    async def test_wrong_owner_or_new_cycle(self):
        p = self.p
        await p.cmd_bag()
        await self.feed(1)
        await self.feed_bag(page(2),t.event("",owner="66666"))
        self.assertEqual(p._send.await_count,2)
        p._state["cycle"]=77
        await self.feed(2)
        self.assertEqual(p._items,[dict(id=6, held=3)])
        self.assertNotIn(t.A,p._bag_scans)
        p._decide.assert_not_awaited()

    async def test_failure_keeps_last_bag(self):
        p = self.p
        await p.cmd_bag()
        p._send.return_value=False
        await self.feed(1)
        self.assertEqual(p._items,[dict(id=6, held=3)])
        self.assertIsNone(p._expect)
        p._decide.assert_not_awaited()

    async def test_duplicate_item_does_not_merge(self):
        p = self.p
        await p.cmd_bag()
        await self.feed(1)
        boxes = page(2)
        next(b for b in boxes if b["text"]=="ID36")["text"]="ID34"
        await self.feed_bag(boxes)
        self.assertEqual(p._items,[dict(id=6, held=3)])
        self.assertIsNone(p._expect)
        p._decide.assert_not_awaited()
