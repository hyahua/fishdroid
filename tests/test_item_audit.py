"""Signed core regressions using isolated accounts and a fake OneBot transport."""
import asyncio
import time
import unittest
from unittest.mock import AsyncMock

import test_runtime as rt
import test_charm as ch
from app import parser, item_catalog as catalog


class ItemAudit(unittest.IsolatedAsyncioTestCase):
    setUp = rt.RuntimeTest.setUp

    async def asyncSetUp(self):
        p = self.p
        p._UIN.set(rt.A)  # Python 3.10 creates the test task before setUp.
        p.conf.update(item_use_enabled=True, item_discard_enabled=True, fishing_mode="invert",
                      accounts_json="{}", invert_min_cast_stamina=90, min_interval=0)
        p._state.update(stamina=5, stamina_max=167, stamina_ts=time.time(), last_bag_ts=time.time(),
                        last_record_ts=time.time(), values_ts=time.time(), phase="cooldown",
                        active_effects=[], item_uses={}, discard_ts={}, stamina_shortage_ts=time.time(),
                        last_shortage_ts=time.time(), last_cast_ts=time.time()-90, invert_burst=False,
                        discard_bag_verified=True)
        p._log_event = lambda *a, **kw: None

    def bag(self, *ids, mode="use"):
        rows = [dict(id=i, name=catalog.name_of(i), ocr_name=catalog.name_of(i), effect=catalog.get(i)[3],
                     catalog=dict(category=catalog.category(i),action=catalog.action(i)), held=1,total=3)
                for i in ids]
        self.p._state["items"] = rows
        self.p._item_policy.set_items(rt.A, {str(i): {"mode":mode} for i in ids})
        return rows

    def sent(self):
        return [r.args[1][-1]["data"]["text"].strip() for r in self.hub.send_group_msg.await_args_list]

    def test_catalog(self):
        self.assertEqual(set(catalog.CATALOG),set(range(1,105)))
        self.assertEqual(catalog.id_by_name("灯罩"),77)
        self.assertEqual(catalog.id_by_name("透光镜"),91)
        self.assertTrue(catalog.is_negative_name("贤者时间"))

    def test_sections(self):
        for line in ("星孔 护符位① 拾荒者的罗网 护符位①", "渡鸦配饰 护符位① 重铅 护符位②",
                     "灯芯 剩余1/6 蚀月 剩余1/6 拾荒者的罗网 护符位① 狐狸尾巴毛 护符位①"):
            count = len(line.split())//2
            names, left, ok = parser.active_snapshot(f"生效中{count}项 {line} 消耗品 1 件 透光镜 ID91")
            self.assertTrue(ok, names)
            self.assertEqual(set(names),set(line.split()[::2]))
        self.assertFalse(parser.active_snapshot("生效中2项 星孔 护符位①")[2])
        self.assertFalse(parser.active_snapshot("护符 2件 重铅 ID75")[2])

    async def test_guard(self):
        p = self.p
        item, = self.bag(75,mode="discard")
        p._state["last_bag_ts"] -= 86400
        await p._auto_discard_items(True)
        p._state.update(last_bag_ts=time.time(),discard_bag_verified=False)
        await p._auto_discard_items()
        p._state.update(discard_bag_verified=True, active_effects=["重铅"])
        await p._auto_discard_items()
        p._state.update(active_effects=[])
        item["ocr_name"]="未知"
        await p._auto_discard_items()
        self.assertFalse(self.sent())

    async def test_early_confirm(self):
        p = self.p
        item, = self.bag(77,mode="discard")
        async def send(*a,**kw):
            msg = ch.prompt if "丢弃 77" in str(a) else ch.done
            await p.on_group_message(ch.event(msg.replace("星孔","灯罩")))
            return True
        self.hub.send_group_msg.side_effect = send
        await p._auto_discard_items()
        self.assertEqual(self.sent(),["丢弃 77","是"])
        self.assertEqual(item["held"],0)
        self.assertIsNone(p._pending_charm())

    async def test_serial_discard(self):
        p = self.p
        a,b = self.bag(34,36,mode="discard")
        await p._auto_discard_items()
        await p._auto_discard_items(True)
        self.assertEqual(self.sent(),["丢弃 34 1"])
        for e in [ch.event("丢弃了「引渡」×1",at=ch.B), ch.event("丢弃了「引渡」×3"),
                  ch.event("丢弃了「衔尾」×1"),ch.event("丢弃了「引渡」×1",age=125)]:
            await p.on_group_message(e)
        self.assertEqual(a["held"],1)
        await p.on_group_message(ch.event("丢弃了「引渡」×1"))
        await p.on_group_message(ch.event("丢弃了「引渡」×1"))
        self.assertEqual((a["held"],b["held"]),(0,1))
        await p._auto_discard_items()
        self.assertEqual(self.sent()[-1],"丢弃 36 1")

    async def test_discard_timeout(self):
        p = self.p
        self.bag(77,mode="discard")
        for _ in range(3):
            p._state["discard_ts"]={}
            await p._auto_discard_items()
            p._pending_charm()["started"]-=61
            self.assertIsNone(p._pending_charm())
        p._state["discard_ts"]={}
        await p._auto_discard_items()
        self.assertEqual(len(self.sent()),3)
        self.assertGreater(p._state["discard_failures"]["77"]["until"],time.time())

    async def test_receipts(self):
        p=self.p
        for n,(i,text,ok) in enumerate([(91,"使用了「透光镜」，接下来 2 次抛竿生效",True),
                (25,"使用了「残页」",True),(25,"请收竿后再使用「残页」",False),
                (25,"正在钓鱼中，无法使用道具",False),(25,"背包里没有「残页」了",False),
                (25,"使用了「灯芯」",None)]):
            future=asyncio.get_running_loop().create_future()
            p._receipts[rt.A]=(str(i),rt.G,rt.BOT,time.time(),future)
            p._receive_item(rt.event(text,mid=500+n))
            self.assertIs(future.result() if future.done() else None,ok)

    async def test_after_confirm_only(self):
        p=self.p
        self.bag(61,25)
        p._state.update(active_effects=["复眼","残页"],item_uses={"61":1,"25":2})
        self.assertTrue(await p.cmd_cast())
        self.assertEqual(p._state["item_uses"]["25"],2)
        event=rt.event("已抛竿")
        p._confirm_item_cast(event)
        p._confirm_item_cast(event)
        self.assertEqual(p._state["item_uses"],{"61":1,"25":1})
        p._consume_item_uses()
        self.assertEqual(p._state["active_effects"],["复眼"])
        p._sync_effect_counts([],{},True)
        self.assertEqual(p._item_uses_remaining(61),0)

    async def test_effect_refresh(self):
        p=self.p
        p._sync_effect_counts(*parser.active_snapshot("生效中 2项 残页 剩余 1/6 透光镜 剩余 2/2 消耗品 3件"))
        self.assertEqual(p._state["item_uses"],{"25":1,"91":2})
        p._consume_item_uses()
        self.assertFalse(p._is_active_now(dict(id=25,name="残页")))
        self.assertEqual(p._item_uses_remaining(91),1)

    async def test_restore_room(self):
        p=self.p
        self.bag(62,63)
        p._state["spirit"]=p.spirit_cap-20
        p.cmd_use=AsyncMock(return_value=True)
        await p._decide({"spirit":p.spirit_cap-20},allow_refresh=False)
        p.cmd_use.assert_awaited_once_with("62")
        self.assertEqual(p._state["spirit"],p.spirit_cap)

    async def test_guiyuan(self):
        p=self.p
        self.bag(48)
        p.cmd_use=AsyncMock(return_value=True)
        self.assertTrue(await p._decide({"stamina":5},allow_refresh=False))
        self.assertEqual(p._state["stamina"],25)
        self.assertTrue(p._state["invert_potion_resume"])
        self.assertFalse(p._stamina_shortage_seen())

    async def test_no_double_potion(self):
        p=self.p
        self.bag(48,13)
        p.cmd_use=AsyncMock(return_value=True)
        self.assertTrue(await p._decide({"stamina":5},allow_refresh=False))
        p.cmd_use.assert_awaited_once_with("13")

    async def test_rotate(self):
        p=self.p
        self.bag(48,13)
        p.conf["fishing_mode"]="rotate"
        p._state["harvest_ready_until"]=time.time()+3600
        p.cmd_use=AsyncMock(return_value=True)
        await p._decide({"stamina":5},allow_refresh=False)
        p.cmd_use.assert_awaited_once_with("48")

    async def test_guiyuan_authoritative(self):
        p=self.p
        self.bag(48)
        async def reply(iid):
            p._mark_stamina(27,167,source="chat")
            return True
        p.cmd_use=reply
        self.assertTrue(await p._decide({"stamina":5},allow_refresh=False))
        self.assertEqual(p._state["stamina"],27)

    async def test_wrong_count(self):
        p=self.p
        self.bag(77,mode="discard")
        await p._auto_discard_items()
        await p.on_group_message(ch.event(ch.prompt.replace("星孔」","灯罩」×2")))
        self.assertEqual(self.sent(),["丢弃 77"])
        self.assertIsNone(parser.parse_discard_done("丢弃了「灯罩」×0"))
