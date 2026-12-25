"""Offline verification of the host's signed auto_pond collection path."""
import asyncio
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app import plugins_530 as core


class PondScan(unittest.IsolatedAsyncioTestCase):
    async def test_continuous_dispatch_and_one_retry(self):
        a, b = "123456", "654321"
        groups = [str(20000 + i) for i in range(37)]
        clock = Mock(wraps=time)
        now = [100.0]
        clock.monotonic.side_effect = lambda: now[0]
        clock.sleep.side_effect = lambda seconds: now.__setitem__(0, now[0]+seconds)
        clock.time.return_value = 1704067200
        sent, ocr_at, progress, attempts = [], [], [], []
        sent_at = {}
        bots = {a:"99991",b:"99992"}

        def client(uid):
            def call(action, **params):
                if action == "get_login_info":
                    return dict(user_id=uid)
                g = str(params["group_id"])
                if action == "send_group_msg":
                    self.assertEqual(params["message"], "查看鱼塘")
                    sent.append((uid,g,now[0]))
                    sent_at[g] = now[0]
                    return dict(message_id=len(sent))
                self.assertEqual(action,"get_group_msg_history")
                return dict(messages=[])
            return call

        def reply(rows,mid,uid,bot,g,*args):
            self.assertEqual(bot,bots[uid])
            if uid==a and g==groups[1]:
                return None
            # Delayed image at the old batch boundary, and one across accounts.
            if g in (groups[5],groups[-2]) and now[0]-sent_at[g]<9:
                return None
            return Mock()

        async def child(home,msg,media):
            uid, job = msg["uid"], msg["job"]
            if job["kind"] == "list":
                return dict(groups=(groups[:-1] if uid==a else groups)+["30000","45678"])
            if job["kind"] == "members":
                self.assertFalse({"45678","56789"} & set(job["groups"]))
                return dict(verified=[g for g in job["groups"] if g!="30000"])
            if job["kind"] == "ocr":
                ocr_at.append(len(sent))
                g, = job["groups"]
                attempts.append((g,job["attempt"]))
                if (g==groups[3] and job["attempt"]==1) or (g==groups[2] and len(sent)==len(groups)):
                    return {}
                chosen = [g]
                return dict(scores={g:["宝涡",25] for g in chosen},effects={g:"金币提升+25%" for g in chosen})
            task = dict(client=client,account_port=lambda c:c["uid"],find_reply=reply)
            answer = core.pond_query(task,json.loads(json.dumps(msg)))
            return json.loads(json.dumps(answer))

        with tempfile.TemporaryDirectory() as tmp:
            host = SimpleNamespace(data=Path(tmp),live=lambda *_:True,child=child,
                pond_sources=lambda:bots,pond_status=lambda _:progress.append(host.panel_data.get("auto_pond",{}).get("progress",0)),note=Mock(),panel_data={},
                entries={"auto_pond":dict(api_version=4,permissions=["panel"])},
                switch_idle=lambda uid:True,job_slots=asyncio.Semaphore(1))
            msg = dict(job=dict(day="20240101",manual=False,not_before=0),
                       settings=dict(extra_groups="56789",pond_blacklist="45678，56789 45678"),storage=tmp)
            with patch.object(core,"time",clock), patch.object(core.v4,"switch_clock",return_value=("20240101",28800)):
                result = (await core.Plugins.pond_collect(host,1,msg))["result"]
        host.note.assert_not_called()
        self.assertEqual(progress,sorted(progress))
        self.assertEqual([g for _,g,_ in sent[:37]],groups)
        self.assertEqual([t for _,_,t in sent[:37]],[100+4*i for i in range(37)])
        self.assertEqual(min(ocr_at),37)
        self.assertEqual([(u,g) for u,g,_ in sent[37:]],[(b,groups[1]),(b,groups[2])])
        self.assertEqual(set(result["scores"]),set(groups))
        self.assertIn("补查 2 群，成功 37 群，失败 0 群",result["stats"])
        self.assertEqual(result["details"],[])
        self.assertIn("黑名单跳过 2 群，原图复识 2 张，复识成功 1 张",result["stats"])
        self.assertEqual([n for g,n in attempts if g==groups[2]],[1,2,1])
        self.assertEqual([n for g,n in attempts if g==groups[3]],[1,2])
        self.assertEqual([n for g,n in attempts if g==groups[0]],[1])

    async def test_all_blacklisted(self):
        calls = []
        async def child(home,msg,media):
            calls.append(msg["job"]["kind"])
            return dict(groups=["12345","23456"])

        with tempfile.TemporaryDirectory() as tmp:
            host = SimpleNamespace(data=Path(tmp),live=lambda *_:True,child=child,
                pond_sources=lambda:{"10001":"99991"},pond_status=Mock(),note=Mock(),panel_data={},
                entries={"auto_pond":dict(api_version=4,permissions=["panel"])},
                job_slots=asyncio.Semaphore(1))
            for manual in (True,False):
                calls.clear()
                msg = dict(job=dict(day="20240101",manual=manual,not_before=0),
                           settings=dict(extra_groups="12345",pond_blacklist="12345、23456"))
                with patch.object(core.v4,"switch_clock",return_value=("20240101",28800)):
                    result = (await core.Plugins.pond_collect(host,1,msg))["result"]
                self.assertEqual(calls,["list","list"])
                self.assertEqual(result["scores"],{})
                self.assertIn("黑名单跳过 2 群",result["stats"])
                self.assertFalse((Path(tmp)/"auto_pond/pond-sent.json").exists())

    async def test_no_send_after_window_or_login_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            msg = dict(uid="123456",storage=tmp,job=dict(day="20240101",not_before=0,
                       bots={"123456":"99991"},pending={},groups=["20000"],next_send=0))
            for wall, user in [(1704123900,"123456"),(1704067200,"654321")]:
                calls = []
                def client(action,**params):
                    calls.append(action)
                    return dict(user_id=user,messages=[])
                task = dict(client=lambda _:client,account_port=lambda _:3000)
                with patch.object(core.time,"time",return_value=wall):
                    result = core.pond_collect_step(task,msg)
                self.assertNotIn("send_group_msg",calls)
                self.assertIn("20000",result["failures"])
