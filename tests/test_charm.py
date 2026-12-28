import asyncio,json,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch,AsyncMock
from app.main import Main
from app.config import JsonConfig,load_json
from app.event import OneBotEvent
from app.item_policy import ItemPolicyStore
from app import item_catalog

A,B,G,BOT="10001","10002","20001","30001"
prompt="将丢弃「星孔」分解为 3 个鲛珠，确定吗？（回复「是」确认）"
done="丢弃了「星孔」×1，分解为「鲛珠」×3，当前持有 12 个。背包已用12/30 格。"

def event(text=prompt,account=A,at=A,group=G,sender=BOT,age=0):
    return OneBotEvent(dict(self_id=account,group_id=group,user_id=sender,time=int(time.time())-age,
        message=[{"type":"at","data":{"qq":at}},{"type":"text","data":{"text":text}}]))

class CharmTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file=Path(tmp.name)/"plugin.json"
        cfg=JsonConfig(self.file,dict(enabled=True,dry_run=False,game_bot_qq=BOT,group_a=G,offering_min_stamina=42))
        cfg.save_config()
        with patch.object(Main,"_load_accounts",return_value={}):
            self.p=p=Main({},cfg)
        self.addCleanup(p._UIN.reset,p._UIN.set(A))
        p._save_state=lambda *a,**kw: None
        p._log_event=lambda *a,**kw: None
        p._send=AsyncMock(return_value=True)
        self.item={"id":51,"name":"星孔","held":1}
        p._state["items"]=[self.item]
        p._state.update(last_bag_ts=time.time(), discard_bag_verified=True)
        self.store=p._item_policy

    async def asyncSetUp(self):
        # On Python 3.10 the test task predates the synchronous setUp.
        self.p._UIN.set(A)

    def mode(self,mode="discard",uin=A):
        self.store.set_items(uin,{"51":{"mode":mode}})

    def test_threshold(self):
        self.assertEqual(load_json(self.file)["offering_min_stamina"],29)
        self.p.apply_config({"offering_min_stamina":0})
        self.p._init_config(load_json(self.file))
        self.assertEqual(self.p.conf["offering_min_stamina"],0)

    def test_policy(self):
        for iid in item_catalog.list_item_ids():
            if item_catalog.is_charm(iid):
                self.assertEqual(self.store.mode(A,iid),"off")
        self.mode("use")
        self.assertEqual(self.store.mode(A,51),"off")
        self.mode("inherit")
        self.mode(uin="*")
        self.assertEqual(self.store.mode(A,51),"discard")
        self.mode("off")
        self.assertEqual(self.store.mode(A,51),"off")
        self.assertEqual(self.store.mode(B,51),"discard")
        self.mode("inherit")
        self.assertEqual(ItemPolicyStore(self.p).mode(A,51),"discard")
        self.p.conf["item_policies"]=json.dumps({"version":2,"default":{"items":{"51":{"mode":"discard"}}}})
        self.assertEqual(ItemPolicyStore(self.p).mode(A,51),"off")

    async def test_confirm(self):
        p=self.p
        self.mode()
        await asyncio.gather(p._auto_discard_items(),p._auto_discard_items(True))
        self.assertEqual(p._send.await_count,1)
        self.assertEqual(p._send.await_args.args,(G,"丢弃 51"))
        self.assertFalse(await p.cmd_cast())
        for e in [event(done),event(at=B),event(account=B),event(group=B),event(sender=B),event(age=125),
                  event(prompt.replace("星孔","重铅")),event(prompt.replace("是","否"))]:
            await p.on_group_message(e)
        self.assertEqual(p._send.await_count,1)
        await asyncio.gather(p.on_group_message(event()),p.on_group_message(event()))
        self.assertEqual(p._send.await_count,2)
        self.assertEqual(p._send.await_args.args,(G,"是"))
        self.assertEqual(self.item["held"],1)
        await p.on_group_message(event(done,at=B))
        self.assertEqual(self.item["held"],1)
        await p.on_group_message(event(done))
        await p.on_group_message(event(done))
        self.assertEqual(self.item["held"],0)
        self.assertFalse(p._pending_charm())

    async def test_disabled(self):
        p=self.p
        await p._auto_discard_items()
        self.mode()
        for k,v in (("dry_run",True),("enabled",False),("item_discard_enabled",False)):
            p.conf[k]=v
            await p._auto_discard_items(True)
            p.conf[k]=not v
        p._state["active_effects"]=["星孔"]
        await p._auto_discard_items(True)
        p._send.assert_not_awaited()
        p._state["active_effects"]=[]
        await p._auto_discard_items()
        self.mode("off")
        await p.on_group_message(event())
        self.assertEqual(p._send.await_count,1)
        p._pending_charm()["started"]-=61
        await p.on_group_message(event())
        self.assertIsNone(p._pending_charm())
        self.assertEqual(self.item["held"],1)

    async def test_failure(self):
        self.mode()
        self.p._send.return_value=False
        await self.p._auto_discard_items(True)
        await self.p.on_group_message(event())
        self.assertEqual(self.p._send.await_count,1)
        self.assertFalse(self.p._pending_charm())
        self.assertEqual(self.item["held"],1)


    async def test_web_and_wire(self):
        from aiohttp.test_utils import TestClient, TestServer
        from app.webui import build_app
        p=self.p
        async with TestClient(TestServer(build_app(p))) as c:
            res=await c.post('/api/items',json=dict(scope='account',uin=A,items={'51':{'mode':'discard'}}))
            self.assertEqual((await res.json())['changed'],['51'])
            data=await (await c.get('/api/items?uin='+A)).json()
            row=next(x for x in data['items'] if x['id']==51)
            self.assertFalse(row['hard_locked'])
            self.assertEqual(row['mode'],'discard')
            ui=await (await c.get('/assets/item-list.js')).text()
            self.assertIn('自动确认分解为鲛珠',ui)
        del p._send
        from types import SimpleNamespace
        hub=SimpleNamespace(send_group_msg=AsyncMock(return_value=True))
        p.hubs[A]=hub
        p.conf["min_interval"]=0
        await p._auto_discard_items()
        p._state["last_send_ts"]=0
        await p.on_group_message(event())
        calls=hub.send_group_msg.await_args_list
        self.assertEqual(len(calls),2)
        for c,text in zip(calls,["丢弃 51","是"]):
            self.assertEqual(c.args[0],G)
            self.assertEqual(c.args[1][0]["data"]["qq"],BOT)
            self.assertEqual(c.args[1][1]["data"]["text"].strip(),text)
            self.assertEqual(c.kwargs["self_id"],A)
        await p.on_group_message(event(done))
        self.assertEqual(self.item['held'],0)

    async def test_two_charms(self):
        p=self.p
        self.mode()
        self.store.set_items(A,{"75":{"mode":"discard"}})
        p._state["items"].append({"id":75,"name":"重铅","held":1})
        await p._auto_discard_items()
        await p._auto_discard_items(True)
        self.assertEqual(p._send.await_count,1)
        await p.on_group_message(event())
        await p.on_group_message(event(done))
        await p._auto_discard_items()
        self.assertEqual(p._send.await_args.args,(G,"丢弃 75"))
        await p.on_group_message(event())
        self.assertEqual(p._send.await_count,3)
