import asyncio
import json
import tempfile
import time
import unittest
import zipfile
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app import item_catalog, ocr
from app.cloud_update import GitHubRelease, backup_settings
from app.config import JsonConfig
from app.event import OneBotEvent
from app.main import Main
from app.runtime_524 import Lane, validate
from app.state import PHASE_WAIT_BITE

A, B, BOT, G = "10001", "10002", "30001", "20001"


def event(text, owner=A, bot=BOT, group=G, age=0, mid=10):
    return OneBotEvent(dict(self_id=A, user_id=bot, group_id=group, message_id=mid,
                            time=int(time.time())-age, message=[
                                dict(type="at", data=dict(qq=owner)),
                                dict(type="text", data=dict(text=text))]))


class RuntimeTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # Python 3.10 creates its async test task before synchronous setUp().
        self.p._UIN.set(A)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.hub = SimpleNamespace(send_group_msg=AsyncMock(return_value=True),
                                   send_private_msg=AsyncMock(return_value=True),
                                   _connections={A: 1}, host="local", port=0, path="/")
        cfg = JsonConfig(self.root/"plugin.json", dict(
            enabled=True, dry_run=False, min_interval=0, game_bot_qq=BOT,
            group_a=G, group_b=G, admin_ids=A+","+B, admin_qq=A,
            forward_rare_catch_images=True, offering_min_stamina=25, _offering_29_migrated=True))
        with patch.object(Main, "_load_accounts", return_value={}):
            self.p = p = Main({A: self.hub}, cfg)
        self.addCleanup(p._UIN.reset, p._UIN.set(A))
        p._save_state = lambda *a, **kw: None
        p._ensure_loop = lambda: None
        p._state["items"] = [{"id": 104, "held": 2, "name": "罐装净潮"}]

    async def test_self_profit_permissions_and_copies(self):
        p = self.p
        p.conf.update(admin_ids="", admin_qq="", custom_sentence_map="收益=/收益 @a\n查收入=/收益")
        p.hubs[B] = self.hub
        p._all_uins = lambda: [A, B]
        p._send_profit_text = AsyncMock(return_value=True)
        p._profit_text = lambda target, day: target

        async def query(text, mid, sender=A, receiver=A):
            await p.on_group_message(OneBotEvent(dict(
                post_type="message_sent" if sender == receiver else "message",
                message_type="group", time=int(time.time()), group_id="90000",
                self_id=receiver, user_id=sender, message_id=mid,
                message=[dict(type="text", data=dict(text=text))], raw_message=text)))

        await query("/收益", 1, receiver=B)
        await query("/收益", 2)
        p._send_profit_text.assert_awaited_once_with("90000", A)
        p._send_profit_text.reset_mock()
        await query("/收益", 3, sender="99999")
        await query("/收益 @a", 4)
        await query("收益", 5)
        await query("/收益 " + B, 6, receiver=B)
        p._send_profit_text.assert_not_awaited()
        await query("查收入", 7)
        p._send_profit_text.assert_awaited_once_with("90000", A)
        p._send_profit_text.reset_mock()
        p.conf["admin_qq"] = A
        await query("收益", 8)
        await query("收益", 9, receiver=B)
        p._send_profit_text.assert_awaited_once_with("90000", A + "\n\n" + B)

    async def test_policy_api(self):
        from aiohttp.test_utils import TestClient, TestServer
        from app.webui import build_app
        p = self.p
        p.conf["webui_token"] = "test-only"
        app = build_app(p)
        p._bind_runtime(app)
        path = "/api/automation"
        async with TestClient(TestServer(app)) as c:
            self.assertEqual((await c.get(path)).status, 403)
            c.session.headers.update({"X-Token":"test-only"})
            async def save(uid, rules):
                return await c.post(path, json=dict(uin=uid, action="save", rules=rules))
            self.assertEqual((await save(A, dict(pause=9, resume=8))).status, 400)
            self.assertEqual((await save("*", dict(income=100))).status, 200)
            self.assertEqual((await save(A, dict(income=200))).status, 200)
            self.assertEqual(p._policy()["income"], 200)
            self.assertEqual((await save(A, {})).status, 200)
            self.assertEqual(p._policy()["income"], 100)
            self.assertEqual(json.loads(p.conf.path.read_bytes())["offering_min_stamina"], 25)
            self.assertNotIn("test-only", await (await c.get(path)).text())

    async def test_schedule_and_recovery(self):
        p = self.p
        p.conf["automation_524"] = {A:validate(dict(start="21:00",end="02:00",pause=3,resume=20))}
        with patch.object(p, "_estimated_stamina", side_effect=[2, 15, 20]):
            self.assertEqual(p._pause_reason(datetime(2026,1,1,12)), "计划外")
            for expected in ("等待恢复体力", "等待恢复体力", ""):
                self.assertEqual(p._pause_reason(datetime(2026,1,1,1)), expected)
        p.conf["automation_524"] = {A:dict(failures=2)}
        p._fault("失败")
        p._fault("失败")
        self.assertTrue(p._managed_pause())
        p._state["phase"] = PHASE_WAIT_BITE
        self.assertFalse(p._managed_pause())
        self.assertFalse(await p.cmd_cast())

    async def test_item_limits(self):
        p = self.p
        rule = dict(reserve=1, daily=1, cooldown=60, age=1)
        p.conf["automation_524"] = {A:validate(dict(items={"104":rule}))}
        self.assertFalse(p._item_allowed(104))
        p._state["last_bag_ts"] = time.time()
        self.assertTrue(p._item_allowed(104))
        p._mark_usage(104, True)
        self.assertFalse(p._item_allowed(104))
        p._state["usage_524"]["104"]["last"] -= 120
        self.assertFalse(p._item_allowed(104))
        p._state["usage_524"].clear()
        p._state["items"][0]["held"] = 1
        self.assertFalse(p._item_allowed(104))

    async def test_scale_confirmation_once_and_wait_for_receipt(self):
        p = self.p
        p.conf["min_send_interval"] = .5
        p._item_mode = lambda _: "use"
        prompt = "确认使用「溺神之鳞」吗？（回复「是」确认）"
        task = asyncio.create_task(p.cmd_use("67"))
        try:
            await asyncio.sleep(.1)
            self.assertEqual(self.hub.send_group_msg.await_count, 1)
            for wrong in (event(prompt, B), event(prompt, bot=B), event(prompt, group=B),
                          event(prompt, age=60), event("确认丢弃「溺神之鳞」吗？（回复「是」确认）"),
                          event(prompt.replace("溺神之鳞", "残页"))):
                p._receive_item(wrong)
            self.assertFalse(p._use_prompts[A].done())
            p._receive_item(event("[@测试](mqqapi://markdown/mention?at_type=1&at_tinyid=10001) "+prompt))
            p._receive_item(event(prompt, mid=11))
            await asyncio.sleep(.65)
            self.assertEqual(self.hub.send_group_msg.await_count, 2)
            self.assertIn("是", str(self.hub.send_group_msg.await_args))
            self.assertFalse(task.done())
            p._receive_item(event("使用了「溺神之鳞」，接下来 1 次抛竿生效。", mid=12))
            self.assertTrue(await asyncio.wait_for(task, 1))
            self.assertEqual(p._state["usage_524"]["67"]["count"], 1)
            self.assertNotIn(A, p._use_prompts)
        finally:
            if not task.done():
                task.cancel()

    async def test_scale_late_prompt_cannot_confirm_after_success(self):
        p = self.p
        p._item_mode = lambda _: "use"
        task = asyncio.create_task(p.cmd_use("67"))
        await asyncio.sleep(.1)
        p._receive_item(event("确认使用「溺神之鳞」吗？（回复「是」确认）"))
        p._receive_item(event("使用了「溺神之鳞」", mid=11))
        self.assertTrue(await asyncio.wait_for(task, 1))
        self.assertEqual(self.hub.send_group_msg.await_count, 1)

    async def test_generic_item_prompt_suppresses_retry25(self):
        p = self.p
        p.conf["min_send_interval"] = .5
        p._item_mode = lambda _: "use"
        task = asyncio.create_task(p.cmd_use("25"))
        try:
            await asyncio.sleep(.1)
            p._receive_item(event("确认使用「残页」吗?(回复「是」确认)"))
            await asyncio.sleep(.65)
            self.assertEqual(self.hub.send_group_msg.await_count, 2)
            self.assertIn("是", str(self.hub.send_group_msg.await_args))
            p._receive_item(event("背包里没有「残页」", mid=11))
            self.assertFalse(await asyncio.wait_for(task, 1))
        finally:
            if not task.done():
                task.cancel()

    async def test_retry25_once_and_wait_for_ack(self):
        p = self.p
        p._item_mode = lambda _: "use"
        start=time.monotonic()
        task=asyncio.create_task(p.cmd_use("25"))
        try:
            await asyncio.sleep(0.1)
            self.assertFalse(await p.cmd_cast())
            while self.hub.send_group_msg.await_count<2 and time.monotonic()-start<12:
                await asyncio.sleep(0.05)
            self.assertGreaterEqual(time.monotonic()-start,7)
            self.assertEqual(self.hub.send_group_msg.await_count,2)
            self.assertFalse(await p.cmd_cast())
            p._receive_item(event("使用了「残页」",B))
            self.assertFalse(p._receipts[A][-1].done())
            p._receive_item(event("使用了「残页」"))
            self.assertTrue(await asyncio.wait_for(task,1))
        finally:
            if not task.done():
                task.cancel()
        self.assertEqual(p._state["usage_524"]["25"]["count"],1)
        self.assertEqual(self.hub.send_group_msg.await_count,2)

    async def test_retry25_late_reply_in_queue(self):
        p = self.p
        p._item_mode = lambda _: "use"
        send=p._send_chain
        async def delayed(*args,**kwargs):
            if self.hub.send_group_msg.await_count:
                p._receive_item(event("使用了「残页」"))
            return await send(*args,**kwargs)
        with patch("asyncio.wait",AsyncMock(return_value=(set(),set()))), patch.object(p,"_send_chain",delayed):
            self.assertTrue(await p.cmd_use("25"))
        self.hub.send_group_msg.assert_awaited_once()

    async def test_retry25_rejected_or_confirmed(self):
        p=self.p
        p._item_mode=lambda _: "use"
        for mid,reply,ok in [(101,"使用了「残页」",True),(102,"背包里没有「残页」",False)]:
            async def reply_before7(futures,timeout, **kwargs):
                p._receive_item(event(reply,mid=mid))
                return futures,set()
            with patch("asyncio.wait",reply_before7):
                self.assertEqual(await p.cmd_use("25"),ok)
            self.hub.send_group_msg.assert_awaited_once()
            self.hub.send_group_msg.reset_mock()

    async def test_retry25_no_reply_limit(self):
        p=self.p
        p._item_mode=lambda _: "use"
        with patch("asyncio.wait",AsyncMock(return_value=(set(),set()))), patch("asyncio.wait_for",side_effect=asyncio.TimeoutError):
            self.assertFalse(await p.cmd_use("25"))
        self.assertEqual(self.hub.send_group_msg.await_count,2)
        self.assertFalse(p._item_allowed("25"))
        self.assertFalse(p._receipts)

    async def test_use_only_matches_owner_and_item(self):
        p = self.p
        iid = str(item_catalog.id_by_name("寻宝罗盘"))
        p._item_mode = lambda _: "use"
        task = asyncio.create_task(p.cmd_use(iid))
        for _ in range(10):
            await asyncio.sleep(0)
            if A in p._receipts:
                break
        self.assertIn(A, p._receipts)
        self.assertFalse(await p.cmd_use(iid))
        self.assertFalse(await p.cmd_cast())
        self.assertTrue(await p.cmd_reel())
        good = "使用了「寻宝罗盘」，接下来 6 次抛竿生效"
        for wrong in (event(good,B),event(good,bot=B),event(good,group=B),
                      event(good,age=90),event("使用了「罐装净潮」")):
            p._receive_item(wrong)
            self.assertFalse(p._receipts[A][-1].done())
        p._receive_item(event(good))
        self.assertTrue(await asyncio.wait_for(task, 1))
        self.assertNotIn(A, p._receipts)

    async def test_cleanse_prompt_only_while_pending(self):
        p = self.p
        p.conf.update(auto_cleanse_giant_wave=True, min_send_interval=.5)
        p._state.update(giant_wave_cleanse_pending=True,rare_effect_hot=True,rare_effect_layers=4)
        self.assertFalse(await p.cmd_cast())
        prompt = "确认使用「罐装净潮」吗？（回复「是」确认）"
        await p.on_group_message(event(prompt, B))
        self.hub.send_group_msg.assert_awaited_once()
        await p.on_group_message(event(prompt, mid=30))
        await p.on_group_message(event(prompt, mid=31))
        self.assertEqual(self.hub.send_group_msg.await_count, 2)
        self.assertIn("是", str(self.hub.send_group_msg.await_args))
        self.assertTrue(p._state["giant_wave_cleanse_inflight"])
        self.assertEqual(p._state["items"][0]["held"], 2)
        text = "使用了「罐装净潮」"
        self.assertTrue(p._rare_receipt(text,event(text, mid=32)))
        self.assertEqual(p._state["items"][0]["held"], 1)

    async def test_cleanse_and_wrong_owner(self):
        p = self.p
        p.conf["auto_cleanse_giant_wave"] = True
        p._state.update(giant_wave_cleanse_pending=True,rare_effect_hot=True,rare_effect_layers=4)
        self.assertFalse(await p.cmd_cast())
        self.assertTrue(p._state["giant_wave_cleanse_inflight"])
        text = "使用了「罐装净潮」"
        self.assertFalse(p._rare_receipt(text,event(text, B)))
        self.assertFalse(await p.cmd_cast())
        self.assertEqual(self.hub.send_group_msg.await_count, 1)
        self.assertTrue(p._rare_receipt(text,event(text)))
        self.assertFalse(p._rare_cleanse_blocks_cast())
        self.assertEqual(p._state["items"][0]["held"], 1)

    async def test_rare_rotation_and_partial_delivery(self):
        p = self.p
        async def img(i):
            return bytes([i])
        async def send(i):
            await p._notify_rare_admins(A,[A,B],[img(i),img(i+1)],"抛竿")
        await send(1)
        p._rare_cache[A][0]["ts"] += 1  # wall clock may step back between sends
        self.hub.send_private_msg.side_effect = [True,False,True]
        with patch("app.rare_effects.asyncio.sleep", AsyncMock()):
            await send(3)
        calls = self.hub.send_private_msg.await_args_list
        self.assertEqual([c.args[0] for c in calls], [A,B,A,B,B])
        self.assertTrue(all(len(c.args[1])==3 for c in calls))
        self.assertEqual([b["files"] for b in p._rare_cache[A]], [[bytes([3]),bytes([4])]])
        self.hub.send_private_msg.side_effect = [True,False,False,False]
        with patch("app.rare_effects.asyncio.sleep", AsyncMock()):
            await send(5)
        self.assertEqual(len(p._rare_cache[A]), 2)
        self.assertEqual(p._rare_cache[A][-1]["pending"], {B})
        p._rare_cache[A][-1]["ts"] -= 90000
        p._prune_rare()
        self.assertEqual(len(p._rare_cache[A]), 1)

    async def test_priority_and_expiration(self):
        order, gate, lane = [], asyncio.Event(), Lane()
        async def send(n):
            order.append(n)
            if n == 4:
                await gate.wait()
        tasks = [asyncio.create_task(lane.run(n, 1, lambda i=n: send(i))) for n in (4,3,1,2,0)]
        await asyncio.sleep(0)
        self.assertFalse(await lane.run(3, .001, lambda: send(8)))
        gate.set()
        await asyncio.gather(*tasks)
        self.assertEqual(order,[4,0,1,2,3])

    async def test_isolated_ticks(self):
        p = self.p
        p._warn_hubs_down = lambda: None
        p._retry_pending_queries = AsyncMock()
        for n in (5,10,20):
            p._all_uins = lambda: [str(10001+i) for i in range(n)]
            seen = set()
            gate = asyncio.Event()
            async def tick():
                uid = p._current_uin()
                if uid == A:
                    await gate.wait()
                seen.add(uid)
            p._tick_one = tick
            await p._tick()
            self.assertEqual(len(seen), n-1)
            gate.set()
            await asyncio.gather(*p._tick_jobs.values())
            self.assertEqual(seen, set(p._all_uins()))

    async def test_ocr_shared(self):
        path = self.root/"sample"
        path.write_bytes(b"test input")
        with patch.object(ocr, "_run", return_value=("sample",[])) as run:
            ocr._CACHE.clear()
            result = await asyncio.gather(*(ocr.recognize(path) for _ in range(20)))
            self.assertEqual(run.call_count,1)
            self.assertEqual(result,[("sample",[])]*20)
            ocr._CACHE.clear()

    async def test_resume_and_backup(self):
        class FakeReply:
            def __init__(self, status, data, headers=None):
                self.status, self.data, self.headers = status, data, headers or {}
                self.content = self

            async def iter_chunked(self, _):
                yield self.data

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

        g = GitHubRelease()
        headers = []
        def get(url, **kw):
            headers.append(kw)
            if len(headers)==1:
                return FakeReply(200,b"abc")
            return FakeReply(206,b"def",{"Content-Range":"bytes 3-5/6"})
        with patch.object(g,"_metadata",AsyncMock(return_value=dict(
                tag_name="v5.24.0",assets=[dict(name="a.zip",id=42)]))), patch("asyncio.sleep",AsyncMock()):
            self.assertEqual(await g.asset(SimpleNamespace(get=get),dict(tag_name="v5.24.0"),"a.zip",6),b"abcdef")
        self.assertEqual(headers[1]["headers"]["Range"],"bytes=3-")
        resume = self.root/"cache.part"
        resume.write_bytes(b"abc")
        self.assertEqual(await GitHubRelease().asset(SimpleNamespace(get=get),dict(tag_name="v5.24.0"),
                                                    "a.zip",6,resume),b"abcdef")
        self.assertEqual(headers[-1]["headers"]["Range"],"bytes=3-")
        (self.root/"config").mkdir()
        (self.root/"config/plugin.json").write_bytes(b"{}")
        backup_settings(self.root,self.root,"5.24.0")
        with zipfile.ZipFile(self.root/"settings-before.zip") as z:
            self.assertEqual(z.read("config/plugin.json"), b"{}")


    async def test_unattributed_bite(self):
        self.p._state.update(phase=PHASE_WAIT_BITE, last_cast_group=G)
        self.assertEqual(self.p._pick_unattributed_bite_owner(G), A)
        self.p._accounts[B] = dict(phase=PHASE_WAIT_BITE,last_cast_group=G)
        self.assertEqual(self.p._pick_unattributed_bite_owner(G), "")
        self.assertFalse(self.p._offering_maybe_local(G,event("幽影","99999"),"幽影",[],"shade"))

    async def test_template_and_account(self):
        p = self.p
        p._set_account_override(A,"group_a","11111")
        self.assertEqual(p.group_a,"11111")
        p._reset_account_overrides(A,["group_a"])
        self.assertEqual(p.group_a,G)

    async def test_report_once_and_offline(self):
        p = self.p
        p.conf["automation_524"] = {A:dict(report="00:00")}
        self.hub.status = lambda: dict(connected=False)
        p._tick_one = AsyncMock()
        await p._account_tick(A)
        self.assertIn(A,p._offline)
        self.hub.status = lambda: dict(connected=True)
        await p._account_tick(A)
        await p._account_tick(A)
        await asyncio.gather(*p._jobs)
        self.assertNotIn(A,p._offline)
        self.assertEqual(self.hub.send_private_msg.await_count,2)
        self.assertEqual(p._tick_one.await_count,2)

    async def test_rare_forward_nodes(self):
        from app.onebot import OneBotHub
        hub=OneBotHub(uin=A,host="127.0.0.1",port=0,path="/")
        hub.send_action=AsyncMock(return_value={"status":"ok"})
        self.p.hubs[A]=hub
        async def image():return b"fake"
        await self.p._notify_rare_admins(A,[B],[image(),image()],"抛竿")
        action,payload=hub.send_action.await_args.args
        self.assertEqual(action,"send_private_forward_msg")
        self.assertEqual(len(payload["messages"]),3)
        self.assertEqual(payload["messages"][0]["data"]["content"][0]["data"]["text"],"出红啦出红啦")

    async def test_invalid_receipt_and_reel_priority(self):
        p=self.p
        p.conf["auto_cleanse_giant_wave"]=True
        p._state.update(giant_wave_cleanse_inflight=True,giant_wave_cleanse_sent_ts=time.time()-40)
        self.assertTrue(await p._send_rare_effect_cleanse())
        self.assertFalse(p._rare_receipt("道具使用失败",event("道具使用失败")))
        self.assertFalse(await p.cmd_cast())
        self.assertTrue(await p.cmd_reel())
        self.assertTrue(p._rare_receipt("罐装净潮使用失败",event("罐装净潮使用失败")))
        self.assertFalse(p._rare_cleanse_blocks_cast())

    async def test_receipt_worker_releases(self):
        from app.main import MessagesMixin
        p=self.p
        p._item_mode=lambda _: "use"
        iid=str(item_catalog.id_by_name("寻宝罗盘"))
        async def handle(plugin,ev):
            if ev.message_str=="test":
                await plugin.cmd_use(iid)
        with patch.object(MessagesMixin,"on_group_message",handle):
            await asyncio.wait_for(p.on_group_message(event("test")),2)
            self.assertIn(A,p._receipts)
            await p.on_group_message(event("使用了「寻宝罗盘」",mid=12))
            await asyncio.gather(*p._jobs)
            self.assertNotIn(A,p._receipts)
            self.assertEqual(p._state["usage_524"][iid]["count"],1)

    async def test_same_version_rollback_guard(self):
        from app.cloud_update import CloudUpdater,atomic_json
        updater=CloudUpdater(self.p,self.root)
        updater.folder.mkdir(parents=True)
        spec=dict(version="5.24.1",name="test.zip",size=1)
        updater.offer=spec
        atomic_json(updater.folder/"result.json",dict(state="failed",version=spec["version"]))
        with patch("app.cloud_update.signed_mirror", side_effect=ConnectionError), \
                patch.object(GitHubRelease,"latest",AsyncMock(return_value=dict(tag_name="v5.24.1"))), \
                patch.object(GitHubRelease,"asset",AsyncMock(return_value=b"mock")) as asset, \
                patch("app.cloud_update.verify_signature"), patch("app.cloud_update.select_package",return_value=spec):
            await updater._update(True)
            self.assertEqual(updater.state,"deferred")
            self.assertEqual(asset.await_count,2)

    async def test_wave_only_and_order(self):
        p=self.p
        p.conf["auto_cleanse_giant_wave"]=True
        now=int(time.time())
        def sample(layers,offset):
            p._rare_bag(["巨浪"], {"巨浪":layers}, snapshot_ts=now+offset)
        sample(3,-12)
        self.assertFalse(p._rare_cleanse_blocks_cast())
        sample(4,-11)
        self.assertTrue(p._rare_cleanse_blocks_cast())
        p._rare_hot_expired(event("手感火热已消失"))
        sample(4,-10)
        sample(7,-9)
        sample(5,-8)
        sample(None,-7)
        sample(5,-6)
        sample(8,-10)
        sample(6,-5)
        await asyncio.gather(*p._rare_tasks)
        self.assertEqual(self.hub.send_private_msg.await_count,6)
        self.assertEqual(p._state["rare_effect_layers"],6)
        self.assertFalse(await p.cmd_cast())
        self.assertFalse(await p.cmd_cast())
        self.assertEqual(self.hub.send_group_msg.await_count,1)
        self.assertTrue(p._rare_receipt("使用了「罐装净潮」",event("使用了「罐装净潮」")))
        self.assertEqual(p._state["rare_effect_layers"],0)
        sample(8,-1)
        sample(8,0)
        self.assertFalse(p._rare_cleanse_blocks_cast())
        sample(4,1)
        self.assertTrue(p._rare_cleanse_blocks_cast())
        await asyncio.gather(*p._rare_tasks)
        self.assertEqual(self.hub.send_private_msg.await_count,8)

    async def test_cast_wave_no_hot_and_manual_clear(self):
        p=self.p
        p._state["last_cast_ts"] = time.time()-3
        p.conf["group_a"] = "22001"
        p._rare_cast("巨浪 每层+5%，本次50%概率触发脱钩",event("",age=2))
        await asyncio.sleep(.05)
        self.assertEqual(self.hub.send_private_msg.await_count,0)
        self.assertFalse(p._rare_cleanse_blocks_cast())
        task = p._wave_checks[A]["task"]
        with patch.object(p, "_wave_ocr", AsyncMock(return_value=5)):
            await p.on_group_message(self.wave_image())
            await asyncio.wait_for(task, 1)
        await asyncio.gather(*p._rare_tasks)
        self.assertEqual(p._state["rare_effect_layers"],5)
        self.assertEqual(self.hub.send_private_msg.await_count,2)
        self.assertFalse(p._rare_cleanse_blocks_cast())
        msg="使用了「罐装净潮」"
        self.assertFalse(p._rare_receipt(msg,event(msg,B,group="22001")))
        self.assertTrue(p._rare_receipt(msg,event(msg,group="22001")))
        self.assertFalse(p._rare_receipt(msg,event(msg,group="22001")))
        self.assertEqual(p._state["items"][0]["held"],1)
        self.assertEqual(p._state["rare_effect_layers"],0)

    def wave_image(self, owner=A, group="22001", bot=BOT, age=0):
        return OneBotEvent(dict(self_id=A, user_id=bot, group_id=group, message_id=111,
            time=int(time.time())-age, message=[
                dict(type="at", data=dict(qq=owner)),
                dict(type="image", data=dict(file=str(self.root/"bag.png")))]))

    async def test_wave_dual_check(self):
        p = self.p
        p.conf.update(group_a="22001", auto_cleanse_giant_wave=True)
        p._state.update(last_cast_ts=time.time()-2, phase=PHASE_WAIT_BITE,
                        casts_since_refresh=9, bag_asked_ts=time.time()-70)
        before = dict(p._state)
        notice = "开始抛竿 巨浪 每层+5%，本次50%概率触发脱钩"
        p._notify_rare_admins = AsyncMock()
        image = asyncio.create_task(asyncio.sleep(0, b"fish"))
        p._rare_images[A] = {(int(time.time())-2,0,"old"):image}
        await p.on_group_message(event(notice))
        p._rare_cast(notice, event(notice, mid=15))
        await asyncio.sleep(.05)
        self.assertEqual(self.hub.send_group_msg.await_count, 1)
        job = p._wave_checks[A]
        self.assertTrue(job["sent"])
        for wrong in (dict(owner=B),dict(group=G),dict(age=60),dict(bot=B)):
            await p.on_group_message(self.wave_image(**wrong))
        self.assertFalse(job["result"].done())
        p._rare_images[A] = {}
        (self.root/"bag.png").write_bytes(b"mock")
        with patch.object(ocr, "recognize", AsyncMock(return_value=(
                "背包 第1/3页 生效中 1项 巨浪 剩余 5/12 消耗品 30件 ID104", []))) as read, \
                patch("app.parser.parse_bag", side_effect=AssertionError):
            await p.on_group_message(self.wave_image())
            await asyncio.wait_for(job["task"], 1)
            await p.on_group_message(self.wave_image())
            await asyncio.sleep(.01)
            read.assert_awaited_once()
        self.assertEqual(p._state["rare_effect_layers"],5)
        self.assertTrue(p._state["giant_wave_cleanse_pending"])
        self.assertEqual(self.hub.send_group_msg.await_count,1)
        p._notify_rare_admins.assert_awaited_once()
        self.assertEqual(p._notify_rare_admins.await_args.args[2], [image])
        self.assertIn(A,p._rare_images)
        for key in ("items","casts_since_refresh","bag_asked_ts","last_send_ts","phase"):
            self.assertEqual(p._state.get(key),before.get(key),key)

    async def test_wave_reject_foreign_and_uncertain(self):
        p = self.p
        p.conf.update(group_a="22001", auto_cleanse_giant_wave=True)
        p._state.update(last_cast_ts=time.time()-2, phase=PHASE_WAIT_BITE)
        notice = "开始抛竿 巨浪 每层+5%，本次50%概率触发脱钩"
        await p.on_group_message(event(notice, "91234567"))
        self.assertFalse(getattr(p, "_wave_checks", {}))
        for count in (None, 3, 0, 4):
            p._state["last_cast_ts"] = time.time()-1
            p._rare_cast(notice,event(notice))
            await asyncio.sleep(.02)
            job = p._wave_checks[A]
            if count == 4:
                p._state["last_cast_ts"] = time.time()
            job["result"].set_result((None, int(time.time())))
            with patch.object(p, "_wave_ocr", AsyncMock(return_value=count)):
                await asyncio.wait_for(job["task"],1)
            self.assertFalse(p._rare_cleanse_blocks_cast())
        self.hub.send_private_msg.assert_not_awaited()

    def test_wave_effect_section_only(self):
        from app.parser import wave_check_layers
        for text, expected in (("第1/3页 生效中 巨浪 剩余 4／12",4),
                               ("第2/3页 生效中 巨浪 剩余 4/12",None),
                               ("生效中 巨浪 剩余 14/12",None),
                               ("生效中 巨浪 剩余 5",None),
                               ("背包 消耗品 5件 巨浪 剩余 5/12",None),
                               ("生效中 0项 消耗品 5件 巨浪 剩余 5/12",0)):
            self.assertEqual(wave_check_layers(text, []), expected, text)

    async def test_wave_no_inventory_and_reuse(self):
        p = self.p
        p.conf.update(group_a="22001", auto_cleanse_giant_wave=True)
        p._state.update(last_cast_ts=time.time()-2, items=[], bag_asked_ts=time.time()-1)
        p._expect = "bag"
        p._rare_cast("巨浪 每层+5%，本次50%概率触发脱钩",event(""))
        await asyncio.sleep(0)
        job = p._wave_checks[A]
        self.assertTrue(job["reuse"])
        self.hub.send_group_msg.assert_not_awaited()
        with patch.object(p, "_ocr_snapshot", AsyncMock(return_value=(
                "背包 第1/3页 生效中 1项 巨浪 剩余4/12", [], "mock"))), \
                patch("app.parser.parse_bag", return_value=[]), \
                patch.object(p, "_record_ocr"), patch.object(p, "_collect_bag_page", AsyncMock(return_value=None)):
            await p._handle_image(None, "bag", event=self.wave_image())
            await asyncio.wait_for(job["task"],1)
        await asyncio.gather(*p._rare_tasks)
        self.assertEqual(self.hub.send_private_msg.await_count,2)
        self.assertFalse(p._rare_cleanse_blocks_cast())

    async def test_wave_skip_and_failure(self):
        p = self.p
        p.conf.update(group_a="22001", forward_rare_catch_images=False)
        notice = "巨浪 每层+5%，本次50%概率触发脱钩"
        for flags in ({},dict(auto_cleanse_giant_wave=True,dry_run=True),
                      dict(dry_run=False,item_use_enabled=False)):
            p.conf.update(flags)
            p._state["last_cast_ts"] = time.time()-2
            p._rare_cast(notice,event(""))
            await asyncio.sleep(.01)
        self.hub.send_group_msg.assert_not_awaited()
        p.conf.update(dry_run=False,auto_cleanse_giant_wave=True,item_use_enabled=True)
        p._state["last_cast_ts"] = time.time()-2
        with patch.object(p, "_send", AsyncMock(return_value=False)) as send:
            p._rare_cast(notice,event(""))
            await p._wave_checks[A]["task"]
            p._rare_cast(notice,event(""))
            send.assert_awaited_once()
        self.assertFalse(p._wave_checks)
        self.assertFalse(p._rare_cleanse_blocks_cast())

    async def test_reel_transition_and_late_ack(self):
        p=self.p
        now=time.time()
        p._state.update(phase="cooldown", last_cast_ts=now-30)
        self.assertTrue(await p.cmd_reel("auto.bite"))
        p._state.update(last_send_ts=0,phase=PHASE_WAIT_BITE,last_cast_ts=now+1,cast_started_ts=now+2)
        self.assertFalse(await p.cmd_reel("auto.cast_ack"))
        self.assertEqual(self.hub.send_group_msg.await_count,1)

    async def test_rules_and_retry(self):
        p=self.p
        p.conf["automation_524"]={A:validate(dict(items={"104":dict(wave=5,energy=30)}))}
        p._state.update(rare_effect_layers=4,last_bag_ts=time.time())
        p._estimated_stamina=lambda:30
        self.assertFalse(p._item_allowed("104"))
        p._state["rare_effect_layers"]=5
        self.assertTrue(p._item_allowed("104"))
        p._estimated_stamina=lambda:31
        self.assertFalse(p._item_allowed("104"))
        with self.assertRaises(ValueError):
            validate(dict(items={"104":dict(wave=21)}))
        self.hub.send_private_msg.side_effect=[True,False,False,False,True]
        with patch("app.rare_effects.asyncio.sleep",AsyncMock()):
            await p._notify_rare_admins(A,[A,B],[],"背包")
            batch=p._rare_cache[A][0]
            await p._retry_admins(A,batch)
            await p._retry_admins(A,batch)
        self.assertFalse(batch["pending"])
        self.assertEqual([x.args[0] for x in self.hub.send_private_msg.await_args_list],[A,B,B,B,B])

    async def test_history_recover_raw(self):
        book=type(self.p._offering_book())(self.root)
        rows=[dict(answer_kind="none",raw_answer="抛竿",cast_offering=True),
              dict(answer_kind="none",raw_answer="使用 104"),
              dict(answer_kind="none",raw_answer=" 祭  品 ")]
        book.records_path.write_text("\n".join(map(json.dumps,rows)),encoding="utf8")
        recovered=book._read_records()
        self.assertEqual(recovered[0]["answer"],"抛竿")
        self.assertNotIn("answer",recovered[1])
        self.assertEqual(book._sample_answer(recovered[2])[0]," 祭  品 ")

    async def test_restart_pending_by_recipient(self):
        p=self.p
        folder=self.root/"pending"
        p._restore_deliveries(folder)
        self.hub.send_private_msg.side_effect=[True,False,False,False,True]
        async def img():
            return b"image"
        with patch("app.rare_effects.asyncio.sleep",AsyncMock()):
            await p._notify_rare_admins(A,[A,B],[img()],"背包")
            self.assertEqual(len(list(folder.glob("*.zip"))),1)
            p._rare_cache.clear()
            p._rare_locks.clear()
            p._restore_deliveries(folder)
            item=p._rare_cache[A][0]
            self.assertEqual(item["files"],[b"image"])
            self.assertEqual(item["pending"],{B})
            self.assertEqual(item["delivered"],{A})
            with patch.object(p,"_global_admin_ids",return_value={A}):
                await p._retry_admins(A,item)
            self.assertEqual(self.hub.send_private_msg.await_count,4)
            await p._retry_admins(A,item)
            self.assertEqual(self.hub.send_private_msg.await_args.args[0],B)
            self.assertFalse(list(folder.glob("*.zip")))

    async def test_conservative_deadline_and_backoff(self):
        p=self.p
        p._state.update(bite_samples=[119,120,118])
        self.assertEqual(p._bite_deadline(300),300)
        p._state["bite_samples"].append(299)
        self.assertEqual(p._bite_deadline(300),309)
        p.cmd_bag=AsyncMock(side_effect=[False,False,True])
        for seconds in (60,120,0):
            p._state["bag_retry_at"]=1
            await p._retry_pending_queries()
            self.assertAlmostEqual(max(0,p._state["bag_retry_at"]-time.time()),seconds,delta=1)
        self.assertNotIn("bag_retry_at_failures",p._state)

    async def test_reports_and_atomic_state(self):
        p=self.p
        from app.daily_stats import get_daily_stats
        date=datetime.now().date().isoformat()
        with patch.object(get_daily_stats(),"rows",return_value=[dict(date=date,records=1,casts=4,income=50)]):
            report=p._report(A,7)
            self.assertEqual(report["trend"],[None]*6+[50])
            self.assertEqual(report["days"],1)
        path=self.root/"state.json"
        del p._save_state
        with patch("app.state.state_path",return_value=path):
            p._save_state(force=True)
            self.assertIn(A,json.loads(path.read_bytes())["accounts"])
            with patch.object(Path,"replace",side_effect=AssertionError):
                p._save_state(force=True)

    async def test_memory_gate_after_load(self):
        from app.records import RecordsMixin
        from types import ModuleType
        import sys
        p=self.p
        p.conf.update(cloud_mode=True,cloud_min_free_mb=120)
        mem=ModuleType("app.cloud_guard")
        samples=iter([180,48,53,135])
        mem.available_mb=lambda:next(samples)
        async def handle(plugin, comp, expect, event=None):
            self.assertIn(A,p._processing_images)
            await ocr.ensure_available(auto_install=False)
            await ocr.recognize(comp)
        path=self.root/"source.jpg"
        path.write_bytes(b"memory-gate-test")
        ocr._CACHE.clear()
        with patch.dict(sys.modules,{"app.cloud_guard":mem}), patch.object(RecordsMixin,"_handle_image",handle), \
             patch.object(ocr,"_ENGINE",None),patch.object(ocr,"_get_engine",return_value=object()), \
             patch.object(ocr,"_run",return_value=("ok",[])) as run,patch("asyncio.sleep",AsyncMock()) as sleep:
            await p._handle_image(path,"record")
            self.assertEqual(sleep.await_count,2)
            run.assert_called_once_with(str(path))
        self.assertFalse(p._processing_images)
        self.assertIsNone(ocr.memory_gate.get())
        self.hub.send_group_msg.assert_not_awaited()

    async def test_low_memory_expired_request(self):
        from app.records import RecordsMixin
        from types import ModuleType
        import sys
        p=self.p
        p.conf.update(cloud_mode=True,cloud_min_free_mb=120)
        mem=ModuleType("app.cloud_guard")
        mem.available_mb=lambda:38
        async def handle(plugin, comp, expect, event=None):
            await ocr.ensure_available(auto_install=False)
            await ocr.memory_gate.get()()
        with patch.dict(sys.modules,{"app.cloud_guard":mem}), patch.object(RecordsMixin,"_handle_image",handle), \
             patch.object(ocr,"_get_engine") as engine, patch("time.monotonic",side_effect=[0,91]):
            await p._handle_image(None,"record")
        engine.assert_not_called()
        self.assertEqual(p._events[-1]["category"],"error")
        self.assertFalse(p._processing_images)
        self.hub.send_group_msg.assert_not_awaited()

    async def test_constrained_ocr_cache_and_commit(self):
        from app.records import RecordsMixin
        from types import ModuleType
        import sys
        p=self.p
        p.conf.update(cloud_mode=True,cloud_min_free_mb=120)
        mem=ModuleType("app.cloud_guard")
        mem.available_mb=lambda:75
        path=self.root/"test-low.jpg"
        path.write_bytes(b"limited-memory")
        ocr._CACHE.clear()
        async def handle(plugin, comp, expect, event=None):
            await ocr.ensure_available(auto_install=False)
            self.assertFalse(plugin._get("cloud_mode",False))
            self.assertEqual(await ocr.recognize(comp),("yes",[]))
            self.assertTrue(plugin._get("cloud_mode",False))
        with patch.dict(sys.modules,{"app.cloud_guard":mem}), patch.object(RecordsMixin,"_handle_image",handle), \
             patch.object(ocr,"_OCR_THREADS",1),patch.object(ocr,"_OCR_PARALLEL",1), \
             patch.object(ocr,"commit_free_mb",side_effect=[300,400,1500,1500]), \
             patch.object(ocr,"_ENGINE",None),patch.object(ocr,"_get_engine",return_value=object()) as engine, \
             patch.object(ocr,"_run",return_value=("yes",[])) as run,patch("asyncio.sleep",AsyncMock()) as sleep:
            await p._handle_image(path,"record")
            await p._handle_image(path,"record")
            self.assertEqual(sleep.await_count,2)
            engine.assert_called_once()
            run.assert_called_once()
        self.assertFalse(p._processing_images)

    def route_fixture(self):
        p=self.p
        p._accounts[B]=dict(p._state)
        p.hubs[B]=SimpleNamespace(status=lambda:{"connected":True})
        p._state.update(last_cast_ts=time.time()-26,phase=PHASE_WAIT_BITE,
                        cast_started_ts=time.time()-24,last_cast_group=G,cycle=35)
        def message(text,receiver=A,age=0,mid=100,target=A):
            data=event(text,target,age=age,mid=mid).payload.copy()
            data["self_id"]=receiver
            return OneBotEvent(data)
        return p,message

    async def test_late_previous_cycle_copy(self):
        p,msg=self.route_fixture()
        await p.on_group_message(msg("爆竿了，快来！",B,53))
        self.hub.send_group_msg.assert_not_awaited()
        self.assertEqual(p._state["phase"],PHASE_WAIT_BITE)
        await p.on_group_message(msg("咬钩了，快来！",A,0,101))
        self.hub.send_group_msg.assert_awaited_once()
        await p.on_group_message(msg("开始抛竿 当前体力 1/180",B,27,102))
        await p.on_group_message(msg("开始抛竿 当前体力 1/180",A,0,103))
        self.assertNotEqual(p._state["phase"],PHASE_WAIT_BITE)
        self.assertNotEqual(p._state.get("stamina"),1)

    async def test_first_valid_copy_and_new_cycle(self):
        p,msg=self.route_fixture()
        for receiver in (B,A):
            await p.on_group_message(msg("咬钩了，快来！",receiver,0,101))
        self.hub.send_group_msg.assert_awaited_once()
        p._state.update(cycle=36,last_send_ts=0,last_reel_ts=time.time()-10,
                        phase=PHASE_WAIT_BITE,last_cast_ts=time.time()-4,cast_started_ts=time.time()-3)
        await p.on_group_message(msg("咬钩了，快来！",A,0,103))
        self.assertEqual(self.hub.send_group_msg.await_count,2)

    async def test_route_isolation_and_recovery(self):
        p,msg=self.route_fixture()
        p._router.admit(msg("咬钩了，快来！",B,53))
        self.assertTrue(p._router.status(B)["isolated"])
        self.assertFalse(p._router.admit(msg("咬钩了，快来！",B,0,200)))
        self.assertTrue(p._router.admit(msg("使用了「罐装净潮」",B,0,201,B)))
        for i in range(4):
            p._router.admit(msg("正常"+str(i),B,0,300+i,B))
        self.assertFalse(p._router.status(B)["isolated"])
        self.assertFalse(p._router.admit(msg("使用了「罐装净潮」",B,0,501,A)))
        self.assertTrue(p._router.admit(msg("使用了「罐装净潮」",A,0,502,A)))

    async def test_group_primary_and_takeover(self):
        from app.main import MessagesMixin
        p,msg=self.route_fixture()
        seen=[]
        async def handle(plugin,e):
            seen.append((e.get_self_id(),e.message_str))
        with patch.object(MessagesMixin,"on_group_message",handle):
            for i in range(2):
                await asyncio.gather(*(p.on_group_message(msg("公共消息"+str(i),u,0,500+i,"99999"))
                                       for u in (A,B)))
                await asyncio.sleep(.2)
            self.assertEqual(len(seen),2)
            primary=next(u for u in (A,B) if p._router.status(u)["primary"])
            other=A if primary==B else B
            p.hubs[primary]=SimpleNamespace(status=lambda:{"connected":False})
            await p.on_group_message(msg("接管",other,0,505,"99999"))
            self.assertEqual(seen[-1],(other,"接管"))
            self.assertTrue(p._router.status(other)["primary"])

    async def test_stuck_reel_recovery(self):
        p,msg=self.route_fixture()
        cast=time.time()-620
        p._state.update(last_cast_ts=cast,last_reel_ts=cast+12,cast_started_ts=cast+12.1,
                        last_reel_group="99999",next_cast_at=0)
        self.assertFalse(p._recover_closed_cycle(A))
        p._state["last_reel_group"]=G
        self.assertTrue(p._recover_closed_cycle(A))
        self.assertFalse(p._recover_closed_cycle(A))
        self.assertNotEqual(p._state["phase"],PHASE_WAIT_BITE)
        self.assertGreater(p._state["next_cast_at"],time.time())
        self.hub.send_group_msg.assert_not_awaited()

    async def test_rewritten_timestamp_foreign_repeat(self):
        p,msg=self.route_fixture()
        await p.on_group_message(msg("爆竿了，快来！",A,0,10))
        p._state.update(cycle=36,last_send_ts=0,last_reel_ts=time.time()-35,
                        phase=PHASE_WAIT_BITE,last_cast_ts=time.time()-25,cast_started_ts=time.time()-23)
        await p.on_group_message(msg("爆竿了，快来！",B,0,11))
        self.hub.send_group_msg.assert_awaited_once()
        await p.on_group_message(msg("咬钩了，快来！",B,0,12))
        self.assertEqual(self.hub.send_group_msg.await_count,2)

    async def test_cleanup_default_and_opt_in(self):
        from app.config import schema_defaults
        keys = ["qq_media_cleanup_delete_nt_data", "purge_qq_history"]
        old = self.root / "old.json"
        old.write_text(json.dumps({k: {"default": True} for k in keys}))
        self.assertEqual(schema_defaults(old), dict.fromkeys(keys, False))
        for key in keys:
            self.assertFalse(self.p._get(key, True))
            self.p.apply_config({key: True})
            self.assertTrue(self.p._get(key, False))
            self.p.apply_config({key: False})
            self.assertFalse(self.p._get(key, True))

    async def test_console_restricted_and_explicit_dry(self):
        p = self.p
        p.conf["webui_token"] = "sample-only"
        for sub in ["get webui_token", "set webui_token bad", "get accounts_json", "set dry_run 0"]:
            self.assertNotIn("sample-only", await p._run_console(sub))
        self.assertEqual(p.conf["webui_token"], "sample-only")
        await p._run_console("dry")
        self.assertFalse(p.dry_run)
        await p._run_console("dry on")
        await p._run_console("dry on")
        self.assertTrue(p.dry_run)
        await p._run_console("dry off")
        self.assertFalse(p.dry_run)
        await p._run_console("set max_casts 42")
        await p._run_console("set max_casts -1")
        self.assertEqual(p.conf["max_casts"], 42)
        self.assertNotIn("item_blacklist", await p._run_console("config"))

    async def test_export_identity_and_secret(self):
        p = self.p
        p._raw_messages.append(dict(ts=time.time(), uin=A, gid=G, sender=BOT, mid=1234,
                                    text="原始 文本 " + "甲"*310 + "尾字 token=sample-only"))
        with patch("app.console.ROOT", self.root):
            path = p._export_logs()
            with zipfile.ZipFile(path) as archive:
                data = archive.read(archive.namelist()[0]).decode()
        self.assertIn(f"uin={A} gid={G} sender={BOT} mid=1234", data)
        self.assertIn("尾字", data)
        self.assertNotIn("sample-only", data)

    async def test_stats_days_queue(self):
        p = self.p
        p.conf["offering_stats_enabled"] = True
        with patch.object(p, "_stats_ready", return_value=False):
            await p.on_group_message(event("/祭品 3", bot=B))
        self.assertEqual(p._stats_days[(A, G)], 3)
        with patch.object(p, "_stats_ready", return_value=True), patch.object(
                p, "_send", new_callable=AsyncMock) as send:
            await p._flush_stats()
        self.assertIn("近 3 天", send.await_args.args[1])
        self.assertFalse(p._stats_days)
