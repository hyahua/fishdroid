"""Offline tests. All OneBot actions terminate in Hub.send_action here."""
import asyncio
import contextvars
import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace

from app.main import Main
from app.plugins_530 import Plugins, unpack

UID = "10001"
NAME = "delivery_demo"
PERMS = ["background_task","send_image","send_group","send_private","send_forward","mention_admins","send_file"]
PNG = bytes.fromhex("89504e470d0a1a0a")
class Hub:
    def __init__(self):
        self.calls=[]
        self.answers=[]
    async def send_action(self,action,params,**kw):
        assert kw["self_id"]==UID and kw["wait_ack"]
        self.calls.append((action,params))
        return self.answers.pop(0) if self.answers else {"status":"ok","retcode":0}


class TestDelivery(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.hub=Hub()
        self.events=[]
        h=self.host=object.__new__(Plugins)
        h.p=SimpleNamespace(_UIN=contextvars.ContextVar("sender"),enabled=True,dry_run=False,
            _receipts={},_pending_charm=lambda:False,_profit_ready=lambda g:True,_state={},
            _all_uins=lambda:[UID],_acc_get_for=lambda u,k,d:{"group_a":"20001","group_b":"20002"}.get(k,d),
            _global_admin_ids=lambda:{"30001"},_admin_qq_for=lambda u:{"30001"},hubs={UID:self.hub})
        h.data=Path(self.tmp.name)
        h.entries={NAME:dict(api_version=5,permissions=PERMS.copy())}
        h.config={NAME:dict(enabled=True,mode="enhance",accounts=[UID])}
        h.generation=1
        h.started=True
        h.subs={"on_delivery":[NAME]}
        h.emit=lambda event,uid,n,**data:self.events.append((event,uid,data))
        h.note=lambda *a:None
        self.root=h.data/NAME/"files"
        for folder in ("reports","attachments"):
            (self.root/folder).mkdir(parents=True)
        (self.root/"attachments"/"样本.cbz").write_bytes(b"offline")
        for i in (1,2):
            (self.root/"reports"/f"p{i}.png").write_bytes(PNG+bytes([i]))
        self.msg=dict(event="on_rare",data={},uid=UID,job={})
    async def send(self,**kw):
        item=dict(to="admins",kind="message",delivery_id="abc"+str(len(self.events)))
        item.update(kw)
        return await self.host.deliver(NAME,1,self.msg,item)
    def test_manifest(self):
        with io.BytesIO() as b:
            with zipfile.ZipFile(b,"w") as z:
                z.writestr("main.py","def handle(ctx): return {}")
                z.writestr("task.py","def run(ctx): return {}")
                z.writestr("manifest.json",json.dumps(dict(id=NAME,name="测试",version="1.0.0",
                    min_core_version="8.0.0",api_version=5,scope="account",mode="enhance",
                    permissions=PERMS,events=["on_rare","on_delivery"],
                    requires_capabilities=dict(rich_delivery=1,admin_mentions=1,file_delivery=1,delivery_receipt=1))))
            for platform in ("windows","android"):
                self.assertEqual(unpack(b.getvalue(),self.host.data,Main.VERSION,platform)["id"],NAME)
    async def test_file(self):
        for to,action,key,dest in [("admins","upload_private_file","user_id",30001),("group_b","upload_group_file","group_id",20002)]:
            result=await self.send(kind="file",to=to,file="样本.cbz")
            self.assertEqual(result["status"],"submitted")
            op,args=self.hub.calls[-1]
            self.assertEqual((op,args[key]),(action,dest))
            self.assertEqual(Path(args["file"]),self.root/"attachments"/"样本.cbz")
    async def test_mention(self):
        await self.send(to="group_a",at="admins",text="完成")
        op,params=self.hub.calls[0]
        self.assertEqual((op,params["group_id"]),("send_group_msg",20001))
        self.assertEqual(params["message"][0],{"type":"at","data":{"qq":"30001"}})
        self.assertEqual(len(params["message"]),2)
    async def test_forward(self):
        for to in ("account_admins","group_a"):
            r=await self.send(kind="forward",to=to,text="书名：样本\n作者：测试",images=["p1.png","p2.png"])
            op,params=self.hub.calls[-1]
            self.assertEqual(op,"send_group_forward_msg" if to=="group_a" else "send_private_forward_msg")
            self.assertEqual([m["data"]["content"][0]["type"] for m in params["messages"]],["text","image","image"])
            self.assertEqual(self.events[-1][2]["delivery_id"],"abc"+str(len(self.events)-1))
    async def test_legacy(self):
        self.host.entries["rare_books"]=self.host.entries[NAME]
        self.host.config["rare_books"]=self.host.config[NAME]
        self.host.subs["on_delivery"].append("rare_books")
        (self.host.data/"rare_books"/"files"/"reports").mkdir(parents=True)
        (self.host.data/"rare_books"/"files"/"reports"/"p1.png").write_bytes(PNG)
        token=UID+"-"+"a"*32
        r=await self.host.deliver("rare_books",1,dict(self.msg,uid="",event="on_timer",job={"token":token}),
            dict(uid=UID,to="admins",images=["p1.png"],text="标题"))
        self.assertEqual(r["album_token"],token)
        self.assertEqual(r["status"],"submitted")
    async def test_refusals(self):
        for item in [dict(uid="10002",text="x"),dict(to="group",group="90000",text="x"),
                     dict(kind="file",file="../sample.pdf"),dict(kind="file",file="x.exe"),
                     dict(kind="file",file="C:/test.cbz"),dict(at="admins",text="x"),
                     dict(to="group_a",text="赠送金币123"),dict(kind="forward",images=["p1.png"]*41)]:
            self.assertEqual((await self.send(**item))["status"],"failed")
        self.host.config[NAME]["groups"]={UID:["20002"]}
        self.assertEqual((await self.send(to="group_a",text="x"))["reason"],"group_denied")
        self.host.entries[NAME]["permissions"].remove("send_file")
        self.assertEqual((await self.send(kind="file",file="样本.cbz"))["reason"],"permission")
        self.host.p.dry_run=True
        self.assertEqual((await self.send(text="x"))["reason"],"inactive")
        self.assertFalse(self.hub.calls)
    async def test_partial(self):
        self.host.p._admin_qq_for=lambda u:{"30001","30002"}
        self.hub.answers=[{"status":"ok"},None]
        r=await self.send(text="x")
        self.assertEqual((r["status"],r["submitted"],r["total"],r["reason"]),("partial",1,2,"unknown"))
    async def test_original(self):
        self.msg["event"]="on_timer"
        self.host.p.hubs[UID].send_private_msg=self.original
        await self.host.deliver(NAME,1,self.msg,dict(to="admins",text="old"))
        self.assertEqual(self.events[-1][2]["status"],"submitted")
    async def original(self,dest,content,self_id):
        self.assertEqual(content[0]["data"]["text"],"old")
        return True

    async def test_duplicate_and_collision(self):
        first=await self.send(delivery_id="shared",text="x")
        second=await self.send(delivery_id="shared",text="x")
        self.assertTrue(second["duplicate"])
        self.assertEqual(first["status"],"submitted")
        self.assertEqual((await self.send(delivery_id="shared",text="y"))["reason"],"id_conflict")
        self.assertEqual(len(self.hub.calls),1)

    async def test_nodes(self):
        r=await self.send(kind="forward",nodes=[dict(text="hello"),dict(images=["p1.png","p2.png"])])
        self.assertEqual(r["status"],"submitted")
        self.assertEqual([len(x["data"]["content"]) for x in self.hub.calls[0][1]["messages"]],[1,2])

    async def test_recovery(self):
        from app.flow8 import delivery as d
        h=self.host
        h.outgoing=set()
        h.engine=SimpleNamespace(v5={NAME})
        await self.send(delay=40,delivery_id="later",text="x")
        self.assertFalse(self.hub.calls)
        del h._delivery_log
        rows=await d.journal(h).read(NAME)
        rows[UID+":later"]["due"]=0
        await d.pump(h)
        await asyncio.gather(*h.outgoing)
        self.assertEqual(len(self.hub.calls),1)
        rows[UID+":later"]["status"]="sending"
        await d.journal(h).flush(NAME)
        del h._delivery_log
        await d.pump(h)
        self.assertEqual((await self.send(kind="delivery_status",ref="later"))["status"],"unknown")
        self.assertEqual(len(self.hub.calls),1)

    async def test_cancel(self):
        await self.send(delay=600,text="x",delivery_id="later")
        self.assertEqual((await self.send(kind="cancel_delivery",ref="later"))["status"],"cancelled")
        self.assertFalse(self.hub.calls)

    async def test_partial_retry(self):
        from app.flow8 import delivery as d
        self.host.p._admin_qq_for=lambda u:{"30001","30002"}
        self.hub.answers=[{"status":"ok"},{"status":"failed"},{"status":"ok"}]
        r=await self.send(text="x",retries=1)
        self.assertEqual(r["status"],"queued")
        await d.run(self.host,NAME,1,r)
        self.assertEqual([v["user_id"] for _,v in self.hub.calls],[30001,30002,30002])

    async def test_file_access(self):
        self.host.entries[NAME]["permissions"].append("manage_files")
        f=await self.send(kind="file_info",file="样本.cbz")
        self.assertEqual(f["size"],7)
        await self.send(kind="file",file="样本.cbz",delay=5,delivery_id="pending")
        self.assertEqual((await self.send(kind="file_delete",file="样本.cbz"))["reason"],"file_busy")
        self.assertFalse(self.hub.calls)

    async def test_disconnect_and_revoke(self):
        from app.flow8 import delivery as d
        row=await self.send(delay=1,text="x",to="group_a")
        self.host.config[NAME]["groups"]={UID:[]}
        self.assertEqual((await d.run(self.host,NAME,1,row))["reason"],"group_denied")
        self.assertFalse(self.hub.calls)

    async def test_changed_image_and_dependency(self):
        from app.flow8 import delivery as d
        row=await self.send(delivery_id="photo",image="p1.png",delay=5)
        (self.root/"reports"/"p1.png").write_bytes(PNG+b"changed")
        self.assertEqual((await d.run(self.host,NAME,1,row))["reason"],"changed")
        self.assertEqual((await self.send(text="done",after="photo"))["reason"],"dependency")
        self.assertFalse(self.hub.calls)

    async def test_recall_own_only(self):
        self.host.entries[NAME]["permissions"].append("recall_own")
        self.hub.answers=[dict(status="ok",data=dict(message_id=818))]
        await self.send(delivery_id="mine",text="x")
        await self.send(kind="recall_message",ref="mine")
        self.assertEqual(self.hub.calls[-1],("delete_msg",dict(message_id=818)))
        self.assertEqual((await self.send(kind="recall_message",ref="other"))["reason"],"not_owned")

    async def test_receipt_unknown_no_retry(self):
        self.hub.answers=[None]
        row=await self.send(delivery_id="uncertain",text="x",retries=3)
        self.assertEqual(row["status"],"unknown")
        self.assertEqual(len(self.hub.calls),1)

    async def test_group_files(self):
        self.host.entries[NAME]["permissions"].append("group_files")
        self.hub.answers=[dict(status="ok",data=dict(files=[dict(file_id="doc",file_name="demo",uploader="other")]))]
        r=await self.send(kind="group_file_list",to="group_b")
        self.assertEqual(r["files"][0]["file_id"],"doc")
        self.assertNotIn("uploader",r["files"][0])
        self.assertEqual((await self.send(to="group_b",kind="group_file_delete",ref="other"))["reason"],"not_owned")
        self.assertEqual(len(self.hub.calls),1)

if __name__=="__main__":
    unittest.main()
