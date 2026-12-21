import asyncio
import hashlib
import json
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch, AsyncMock

import test_auto_shop as shop
import test_item_extensions as fx
from test_plugins import pack
from app.main import ConsolePlugins, Plugins

v5=sys.modules[Plugins.__module__].v5
A,B,G=fx.A,fx.B,fx.G
SRC=(Path(__file__).resolve().parents[1]/"sdk/funding_plan.py").read_text("utf8")
ns={}
exec(SRC,ns)


def plugin(code="return {}",name="sample",**kw):
    opts=dict(api_version=5,min_core_version="7.0.0",permissions=["panel"],events=["on_panel"],
              mode="enhance")
    opts.update(kw)
    return pack(code,name=name,**opts)


def market():
    schema={k:dict(type="boolean",scope=scope,default=False) for k,scope in
            (("funding_member","account"),("funding_enabled","global"))}
    schema.update(whitelist=dict(type="string",default="5"),funding_mode=dict(type="string",default="topup",scope="global"))
    return plugin("""if c["data"]["key"]=="shop_funding_plan":return allocate(c["data"])
    return {"orders":[]}
"""+SRC,name="new_market",events=["on_action","on_transaction"],scope="hybrid",schema=schema,
        permissions=["query_identity","coordinate","automatic_confirmation","transfer_coins","send_group",
                     "read_messages","read_images","read_bag","read_stats"],
        requires_capabilities=dict(shop_funding=1,shop_plan=1,query_identity=1))


class Flow(unittest.IsolatedAsyncioTestCase):
    setUp=fx.Items.setUp
    asyncSetUp=fx.Items.asyncSetUp
    close_host=fx.Items.close_host
    install=fx.Items.install
    restart=fx.Items.restart

    async def test_service_scope_and_schema(self):
        await self.install(plugin("return {'value':{'total':c['data']['args']['n']*2}}","price",
            events=["on_service"],permissions=["provide_service"],
            services={"double":dict(version=2,inputs={"n":"integer"},outputs={"total":"integer"})}))
        await self.install(plugin(name="auction",events=["on_result"],permissions=["call_service"],
             calls={"cost":dict(plugin="price",service="double",version=1)}),[A,B])
        e=self.h.engine
        self.assertEqual(await e.service("auction",A,G,"cost",{"n":5}),{"total":10})
        for uid,g,args in [(B,G,{"n":5}),(A,"90009",{"n":5}),(A,G,{"n":True})]:
            with self.assertRaises(ValueError):
                await e.service("auction",uid,g,"cost",args)

    async def test_flow_order_and_selection(self):
        for name,priority,stage in [("low",100,"before"),("high",900,"before"),("mode",200,"replace")]:
            await self.install(plugin("return dict(flow='replace',text='自定义抛竿',priority=1)",name,
                events=["on_flow"],permissions=["workflow","replace_flow","read_messages","send_group"],mode="takeover",
                priority=priority,flows={"fast":dict(stage=stage,point="send.cast")}))
        e=self.h.engine
        self.assertFalse(await e.flow("send.cast",A,G,{}))
        self.assertEqual([r["plugin"] for r in e.trace],["high","low"])
        e.configure(dict(confirmed=True,uid=A,kind="route",point="send.cast",
                         key="mode:fast:"+self.h.config["mode"]["sha256"]))
        self.assertEqual((await e.flow("send.cast",A,G,{}))["text"],"自定义抛竿")
        self.assertFalse(await e.flow("send.cast",B,G,{}))
        await self.restart()
        await self.h.prepare()
        self.assertEqual((await self.h.engine.flow("send.cast",A,G,{}))["priority"],1)

    async def test_fallback(self):
        m=await self.install(plugin("raise RuntimeError()",mode="takeover",events=["on_flow"],
            permissions=["workflow","replace_flow"],flows={"take":dict(point="tick",stage="replace")}))
        e=self.h.engine
        e.configure(dict(confirmed=True,uid=A,kind="route",point="tick",key="sample:take:"+m["sha256"]))
        self.assertEqual(await e.flow("tick",A,G,{}),{})
        self.assertEqual(e.trace[-1]["action"],"builtin")

    async def test_checkpoint_and_clock(self):
        await self.install(plugin(events=["on_clock"],permissions=["workflow","read_resources"],
                  clocks={"daily":"*/5 * * * *"},resources={"token":"活动积分"}))
        e=self.h.engine
        key=e.schedule("sample",A,G,[dict(op="wait",seconds=30),dict(op="checkpoint")],self.h.generation)
        await e.run(key,e.doc["jobs"][key])
        e.submit("sample",A,{},dict(resources={"token":3}))
        self.assertEqual(e.snapshot("sample",A)["custom"]["token"],3)
        self.assertEqual(e.snapshot("sample",B)["custom"],{})
        await self.restart()
        self.assertEqual(len(self.h.engine.doc["jobs"][key]["steps"]),1)
        self.assertTrue(v5.cron("0 8 * * *",0))
        with self.assertRaises(ValueError):
            v5.cron("*/0 0 * * *",0)

    async def test_templates(self):
        raw=plugin(events=["on_result"],permissions=["workflow","command_template","send_group","read_messages","wait_receipt"],
                   templates={"claim":dict(text="活动 {num}",effect="query",success="领取成功",timeout=8)})
        await self.install(raw)
        self.p._state.update(phase="cooldown",last_send_ts=0)
        e=self.h.engine
        await e.send("sample",A,G,"claim",{"num":2},"t",self.h.generation)
        self.assertEqual(self.hub.send_group_msg.await_args.args[1][1]["data"]["text"].strip(),"活动 2")
        self.assertFalse(e.receive(shop.event(text="领取成功",target=B)))
        self.assertTrue(e.receive(shop.event(text="领取成功")))
        self.assertFalse(e.receive(shop.event(text="领取成功")))
        for text in ["是","赠送金币 {id} 3","[CQ:at,qq=1]","{name}"]:
            with self.assertRaises(ValueError):
                self.h.inspect(plugin(events=["on_result"],permissions=["command_template","send_group","read_messages","wait_receipt"],
                               templates={"test":dict(text=text,effect="query")}))

    async def test_inheritance(self):
        doc=self.h.inspect(plugin())
        self.assertFalse(v5.inherit(doc,doc))
        m=dict(doc,trusted=True,signed=True)
        self.assertTrue(v5.inherit(m,dict(m,version="2.0.0")))
        for change in [dict(signed=False),dict(id="other"),dict(permissions=["transfer_coins"]),
                       dict(templates={"query":{}}),dict(flows={"order":{}})]:
            self.assertFalse(v5.inherit(m,dict(m,**change)))

    async def start_market(self):
        p=self.p
        p.hubs[B]=self.hub
        self.hub._connections[B]=1
        self.hub.status=lambda:dict(connected=True)
        await self.install(market(),[A,B],settings={"funding_enabled":True,"funding_member":True})
        p._shop=s=shop.a.Shop(p,"new_market")
        for uid in [A,B]:
            p._UIN.set(uid)
            p._state.update(phase="cooldown",last_send_ts=0)
        p._UIN.set(A)
        return s

    async def funded(self):
        s=await self.start_market()
        f=s.funding
        now=time.time()
        s.current(A,now)
        for uid,bal,nick,code,cost in [(A,8000,"甲","001",4000),(B,2000,"乙","002",1000)]:
            f.scans[uid]=dict(balance=bal,nick=nick,id=code,need=cost,settings=f.policy(uid),time=now)
        await f.step(A,now,s.current(A,now))
        self.assertTrue(f.transaction(A),list(self.h.logs))
        return s,f,f.transaction(A)

    async def test_transfer_roundtrip(self):
        s,f,t=await self.funded()
        self.assertEqual(t["stage"],"sent")
        self.assertEqual(self.hub.send_group_msg.await_args.args[1][-1]["data"]["text"].strip(),"赠送金币 002 1000")
        text="将为乙赠送1000金币哦，确定吗？"
        for change in (dict(target=B),dict(age=60),dict(group="90006"),dict(sender=B)):
            self.assertFalse(f.receive(shop.event(text=text,**change)))
        self.assertFalse(f.receive(shop.event(text=text.replace("1000","1"))))
        self.assertTrue(f.receive(shop.event(text=text)))
        self.assertFalse(f.receive(shop.event(text=text)))
        self.assertEqual(t["stage"],"confirm_ready")
        self.p._state["last_send_ts"]=0
        await asyncio.wait_for(self.h.engine.tasks[("confirm",A)],2)
        self.assertEqual(t["stage"],"confirm_sent")
        self.assertEqual(self.hub.send_group_msg.await_count,2)
        success=shop.event(text="赠送了1000金币喵~")
        success.message_obj.message_id="101"
        self.assertTrue(f.receive(success))
        f.verify(t,A,7000)
        f.verify(t,B,3000)
        self.assertEqual(t["stage"],"complete")

    async def test_pending_restart(self):
        s,f,t=await self.funded()
        await self.restart()
        self.assertTrue(self.h.engine.locked(A))
        self.assertEqual(self.h.engine.doc["transactions"][t["id"]]["stage"],"review")
        self.assertEqual(self.hub.send_group_msg.await_count,1)

    async def test_transfer_revoked(self):
        s,f,t=await self.funded()
        self.h.config["new_market"]["enabled"]=False
        await f.transmit(t,True)
        self.assertEqual(t["stage"],"review")
        self.assertEqual(self.hub.send_group_msg.await_count,1)

    async def test_funding_plan(self):
        s=await self.start_market()
        f=s.funding
        self.assertEqual(f.budget(A,8000),6000)
        def case(mode,values,late=None):
            inp=dict(mode=mode,revision=1,round_id="x",target_ref=late,accounts=[
                dict(ref=k,available=a,reserve_gap=g,shop_need=n) for k,a,g,n in values])
            return [t["amount"] for t in f.plan(inp,ns["allocate"](inp),late)]
        self.assertEqual(case("topup",[("a",6000,0,4000),("b",0,0,2000),("c",0,0,2000)]),[1000,1000])
        self.assertEqual(case("equal",[("a",8000,0,0),("b",0,2000,0)]),[5000])
        self.assertEqual(case("equal",[("a",1000,0,0),("b",0,1000,0),("c",0,2000,0)]),[])
        self.assertEqual(case("topup",[("a",2000,0,0),("b",0,500,800)],"b"),[1300])

    async def test_two_payments_are_not_recomputed(self):
        c="10003"
        self.p._all_uins=lambda:[A,B,c]
        s=await self.start_market()
        self.p.hubs[c]=self.hub
        self.hub._connections[c]=1
        n="new_market"
        h=self.h
        await h.change(dict(action="save",id=n,confirm=h.config[n]["sha256"],config={"accounts":[A,B,c]}))
        f=s.funding
        now=time.time()
        s.current(A,now)
        for index,u in enumerate([A,B,c]):
            self.p._UIN.set(u)
            self.p._state.update(phase="cooldown",last_send_ts=0)
            f.scans[u]=dict(balance=8000 if u==A else 2000,nick="abc"[index],id=str(index+1),need=4000 if u==A else 2000,
                            settings=f.policy(u),time=now)
        self.p._UIN.set(A)
        await f.step(A,now,s.current(A,now))
        t=f.transaction(A)
        self.assertEqual(t["amount"],1000)
        self.assertEqual(len(h.engine.doc["transactions"]),2)
        t["stage"]="verify"
        f.verify(t,A,7000)
        f.verify(t,t["recipient"],3000)
        self.assertEqual(t["stage"],"complete")
        t2=f.transaction(A)
        self.assertEqual(t2["snap"][A]["balance"],7000)
        self.assertNotEqual(t2["recipient"],t["recipient"])
        self.assertEqual(t2["amount"],1000)
        await f.step(A,now,s.current(A,now))
        self.assertEqual(t2["stage"],"planned")
        self.p._state["last_send_ts"]=0
        await f.step(A,now,s.current(A,now))
        self.assertEqual(t2["stage"],"sent")
        t2["stage"]="verify"
        f.verify(t2,A,6000)
        f.verify(t2,t2["recipient"],3000)
        self.assertFalse(await f.step(A,now,s.current(A,now)))
        self.assertEqual(len(h.engine.doc["transactions"]),2)

    async def test_command_last_step_retry_and_end(self):
        await self.install(plugin(events=["on_result"],permissions=["workflow","command_template","send_group","read_messages","wait_receipt"],
              templates={"read":dict(text="活动排名",effect="query",success="完成",timeout=2,retries=1)}))
        p=self.p
        e=self.h.engine
        p._state.update(phase="cooldown",last_send_ts=0)
        k=e.schedule("sample",A,G,[{"op":"command","key":"read"}],self.h.generation)
        job=e.doc["jobs"][k]
        await e.run(k,job)
        self.assertIn(k,e.doc["jobs"])
        e.doc["pending"][A]["deadline"]=0
        p._state["last_send_ts"]=0
        e.pump()
        await asyncio.sleep(.1)
        self.assertEqual(self.hub.send_group_msg.await_count,2)
        self.assertTrue(e.receive(shop.event(text="完成")))
        self.assertNotIn(k,e.doc["jobs"])
        self.assertFalse(e.locked(A))

    async def test_freeze_resolution_and_mismatch(self):
        s,f,t=await self.funded()
        t["stage"]="verify"
        f.verify(t,A,6900)
        f.verify(t,B,3000)
        self.assertEqual(t["stage"],"review")
        e=self.h.engine
        with self.assertRaises(ValueError):
            e.configure(dict(kind="resolve",uid=B,id=t["id"],confirmed=True))
        e.configure(dict(kind="resolve",uid=A,id=t["id"],confirmed=True))
        self.assertFalse(e.locked(A))
        self.assertFalse(await f.step(A,time.time(),s.current(A,time.time())))
        self.assertEqual(len(e.doc["transactions"]),1)

    async def test_lost_authorization_after_confirmation_prompt(self):
        s,f,t=await self.funded()
        self.assertTrue(f.receive(shop.event(text="将为乙赠送1000金币哦，确定吗？")))
        self.h.config["new_market"]["groups"]={A:[]}
        await asyncio.wait_for(self.h.engine.tasks[("confirm",A)],1)
        self.assertEqual(t["stage"],"review")
        self.assertEqual(self.hub.send_group_msg.await_count,1)

    async def test_invalid_transfers(self):
        s=await self.start_market()
        p=dict(accounts=[dict(ref=a,available=50,reserve_gap=0) for a in ("x","y")],revision=1,round_id="sample")
        for row in [{"from":"x","to":"y","amount":v} for v in (True,0,-1,51,"1")]+[
                {"from":"x","to":"x","amount":1},{"from":"x","to":"y","amount":1,"cmd":"x"},
                {"from":"other","to":"y","amount":2}]:
            with self.assertRaises(ValueError):
                s.funding.plan(p,dict(transfers=[row],revision=1,round_id="sample"),None)

    async def test_20_users(self):
        names=[str(10001+i) for i in range(20)]
        self.p._all_uins=lambda:names
        m=await self.install(plugin("return dict(flow='skip')", mode="takeover",events=["on_flow"],
                      permissions=["workflow","replace_flow"],flows={"run":dict(point="tick",stage="replace")}),names)
        e=self.h.engine
        for u in names[::2]:
            e.configure(dict(confirmed=True,uid=u,kind="route",point="tick",key="sample:run:"+m["sha256"]))
        await self.h.prepare()
        result=await asyncio.gather(*(e.flow("tick",u,G,{}) for u in names))
        self.assertEqual([bool(x) for x in result],[i%2==0 for i in range(20)])
        self.assertEqual(len(self.h.view()["plugins"][0]["registration"]["takeover"]),10)

    async def test_reject_legacy_permission_and_malformed_endpoint(self):
        for raw in [plugin(api_version=4,requires_capabilities=dict(shop_funding=1)),
                    plugin(events=["on_result"],permissions=["network"],endpoints={"api":"http://localhost/"}),
                    plugin(permissions=["transfer_coins"]),
                    plugin(events=["on_clock"],permissions=["workflow"],clocks={"a":{"expr":"* * * * *","catch_up":-1}})]:
            with self.assertRaises(ValueError):
                self.h.inspect(raw)
        with self.assertRaises(ValueError):
            await v5.request("https://127.0.0.1/test",{})

    async def test_interrupted(self):
        await self.install(plugin(events=["on_clock"],permissions=["workflow"],clocks={"weekly":"0 8 * * 3"}))
        e=self.h.engine
        k=e.schedule("sample",A,G,[dict(op="pause"),dict(op="checkpoint")],self.h.generation)
        row=e.doc["jobs"][k]
        await e.run(k,row)
        self.assertEqual(row["state"],"paused")
        e.configure(dict(kind="resume",uid=A,id=k,confirmed=True))
        row["state"]="executing"
        e.save()
        await self.restart()
        self.assertEqual(self.h.engine.doc["jobs"][k]["state"],"interrupted")
        self.h.engine.configure(dict(kind="cancel",uid=A,id=k,confirmed=True))
        self.assertNotIn(k,self.h.engine.doc["jobs"])
