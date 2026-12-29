"""Group command replays, with no live protocol or real accounts."""
import asyncio
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

import test_runtime as fixture
from app.event import OneBotEvent
from app import commands

A, B, G = fixture.A, fixture.B, fixture.G
ADMIN = "40001"


def at(qq, field="qq"):
    return dict(type="at", data={field: qq, "name": "同名"})


def event(*parts, uid=A, sender=ADMIN, group=G, mid=1, raw=""):
    return OneBotEvent(dict(self_id=uid, user_id=sender, group_id=group, message_id=mid,
                            post_type="message_sent" if uid == sender else "message",
                            time=int(time.time()), raw_message=raw,
                            message=[dict(type="text", data=dict(text=x)) if isinstance(x, str)
                                     else x for x in parts]))


class CommandMentions(unittest.IsolatedAsyncioTestCase):
    setUp = fixture.RuntimeTest.setUp

    async def asyncSetUp(self):
        p = self.p
        p._UIN.set(A)
        p.conf.update(admin_ids=ADMIN, admin_qq="", accounts_json="{}")
        p.hubs[B] = self.hub
        p._all_uins = lambda: [A, B]
        from app.state import new_account_state
        p._accounts[B] = new_account_state()
        p._send_profit_text = AsyncMock(return_value=True)
        p._profit_text = lambda target, day: target
        p._profit_ready = lambda group: True
        p._reply_as = AsyncMock(return_value=True)
        p._reply = AsyncMock()
        p.switch_mode = AsyncMock()
        p._set_account_override = Mock()

    def render(self, *parts, **kwargs):
        e = event(*parts, **kwargs)
        return self.p._command_input(e, e.message_str)

    async def test_profit_target_and_duplicates(self):
        for i, uid in enumerate([A, B, A]):
            await self.p.on_group_message(event(at(A), "/收益", at(int(B)), "y", uid=uid, mid=i+1))
        self.p._send_profit_text.assert_awaited_once_with(G, B)

    async def test_self_and_non_admin(self):
        p = self.p
        await p.on_group_message(event("/收益 ", at(B), sender=A, uid=B))
        await p.on_group_message(event("/切换 ", at(B), " 关", sender="50000"))
        p._send_profit_text.assert_not_awaited()
        p._set_account_override.assert_not_called()
        await p.on_group_message(event("/收益 ", at(A), sender=A, mid=2))
        p._send_profit_text.assert_awaited_once_with(G, A)

    async def test_multiple_and_aliases(self):
        await self.p.on_group_message(event("／收益 ", at(B), " ", at(A), " 昨天"))
        self.p._send_profit_text.assert_awaited_once_with(G, A+"\n\n"+B)
        self.assertEqual(self.render("/切换 ", at(B), "， ", at(A), " 倒转"), "/切换 "+B+","+A+" 倒转")
        for key in ("@s", "@a", "＠自己", "@all"):
            self.assertEqual(self.render("/收益 "+key), "/收益 "+key)

    async def test_switch_claim_includes_target(self):
        p = self.p
        await p.on_group_message(event("/切换", at(B), "倒转"))
        await p.on_group_message(event("/切换 [CQ:at,qq=10002] 倒转", uid=B, mid=2))
        await p.on_group_message(event("/切换 ", at(A), " 倒转", uid=B, mid=3))
        self.assertEqual([a.args for a in p.switch_mode.await_args_list], [(B,"invert"),(A,"invert")])
        await p.on_group_message(event("/切换", at(B), "关", group="90000", mid=4))
        p._set_account_override.assert_not_called()

    async def test_send_keeps_game_prefix_and_text(self):
        with patch.object(commands, "send_text_multi", AsyncMock(return_value={"sent": True})) as send:
            await self.p.on_group_message(event("/发送 ", at(B), " @背包  多个空格 群A"))
            self.assertEqual(send.await_args.args[1:], ([B], "背包  多个空格", "群A", True))
            await self.p.on_group_message(event("/发送 ", at("all"), " 文本", mid=2))
            await self.p.on_group_message(event("/发送 ", at("227"), " 文本", mid=3))
            self.assertEqual(send.await_count, 1)

    async def test_literal_custom_trigger(self):
        p = self.p
        p._accounts[B]["nickname"] = "花花"
        p.conf["custom_sentence_map"] = "测试 @花花=/切换 @s 倒转\n测试 "+B+"=/切换 @s 轮转"
        await p.on_group_message(event("测试 @花花"))
        p.switch_mode.assert_awaited_once_with(A, "invert")

    async def test_send_multiple(self):
        with patch.object(commands, "send_text_multi", AsyncMock(return_value={"sent": True})) as send:
            await self.p.on_group_message(event("/发送 ", at(A), "， ", at(B), " @背包  确认 群B"))
            self.assertEqual(send.await_args.args[1:], ([A, B], "背包  确认", "群B", True))

    async def test_plugin_args_and_alias(self):
        p, h = self.p, self.p.plugins
        h.subs["on_command"] = ["example"]
        h.entries["example"] = dict(commands=["/鱼获"], aliases={"今日鱼获":"/鱼获"})
        h.active = h.command_permitted = lambda *args: True
        h.dispatch = AsyncMock(return_value={})
        await p.on_group_message(event("今日鱼获 ", at(B), " 3"))
        await asyncio.sleep(0)
        commands_seen = [a.args[2] for a in h.dispatch.await_args_list if a.args[0]=="on_command"]
        self.assertEqual([(r["command"], r["args"]) for r in commands_seen],[("/鱼获", B+" 3")])

    async def test_command_provider(self):
        p, h = self.p, self.p.plugins
        h.routes = {"command":True}
        h.provider = lambda feature, *args: feature == "command"
        h.decide = AsyncMock(return_value=None)
        await p.on_group_message(event("/收益 ", at(B)))
        self.assertEqual(h.decide.await_args.kwargs, dict(command="/收益", args=B))

    def test_formats_and_fallback(self):
        for part in (at(B,"user_id"), at(B,"uin"), "[CQ:at,qq=10002,name=甲]",
                     "[At:10002]", "<@!10002>", "[@10002]", "＠10002",
                     "[@同名](mqqapi://profile?at_tinyid=10002)", "@同名（10002）"):
            with self.subTest(part=part):
                self.assertEqual(self.render("/收益 ", part), "/收益 "+B)
        self.assertEqual(self.render("/收益", raw="/收益 [CQ:at,qq=10002]"), "/收益 "+B)
        self.assertEqual(self.render("/收益", raw="/切换 [CQ:at,qq=10002]"), "/收益")
        self.assertEqual(self.render("/收益 ", at(A), raw="/收益 [CQ:at,qq=10002]"), "/收益 "+A)
        self.assertEqual(self.render(dict(type="reply",data={"id":123}),at(A),"/收益"), "/收益")

    async def test_nickname_ambiguity(self):
        p = self.p
        p._accounts[B]["nickname"] = "花花"
        self.assertEqual(self.render("/收益 @花花"), "/收益 "+B)
        p._accounts[A]["nickname"] = "花花"
        await p.on_group_message(event("/切换 @花花 关"))
        p._set_account_override.assert_not_called()
        self.assertEqual(self.render("/收益 ", at(B)), "/收益 "+B)
        p._group_rosters = {G:{"花花":""}}
        self.assertEqual(self.render("/收益 @花花"), "/收益 @花花")

    def test_message_is_unchanged(self):
        e = event("鱼上钩了", at(B), sender=fixture.BOT)
        original = e.message_str, e.get_messages()[:], self.p._normalize_event_text(e)
        self.p._command_input(e, e.message_str)
        self.assertEqual((e.message_str,e.get_messages(),self.p._normalize_event_text(e)),original)
        self.assertEqual(self.p._all_mentioned(e), [B])


class Shortcuts(unittest.IsolatedAsyncioTestCase):
    setUp = fixture.RuntimeTest.setUp

    async def asyncSetUp(self):
        await CommandMentions.asyncSetUp(self)
        self.p.conf["custom_sentence_map"] = (
            "昨日收益=收益 y\n暂停=切换 关;回复:已暂停\n倒转=切换 倒转 开\n"
            "查包=发送 @背包 群A\n像素鱼获=今日鱼获 3\n全部收益=收益 @a\n"
            "休息=切换 [QQ号] 关\n发话=发送 @s\n/别名=/收益 y\n"
            "昨日 收益=收益 y\n昨日=收益\n问候=问好\n")

    async def test_yesterday(self):
        p = self.p
        p._queue_profit = AsyncMock()
        for i, (msg, args) in enumerate([
            (["/昨日收益"], "y"), (["昨日收益"], "y"), (["／昨日收益 ", at(B)], B+" y"),
            (["/别名 "+A], A+" y"), (["/昨日 收益 ", at(A)], A+" y"),
            (["/昨日收益 @s"], "@s y"), (["/全部收益"], "@a"),
            (["/昨日收益",at(A),at(B)], A+","+B+" y")]):
            await p.on_group_message(event(*msg, mid=i+20))
            self.assertEqual(p._queue_profit.await_count, i+1)
            self.assertEqual(p._queue_profit.await_args.args[2], args)

    async def test_target_and_permissions(self):
        from app.profit import parse_profit_args
        p = self.p
        p._profit_text = lambda target, day: target+" "+day
        await p.on_group_message(event("/昨日收益 ", at(B), sender=A, uid=B))
        p._send_profit_text.assert_not_awaited()
        for uid in (A, B, B):
            await p.on_group_message(event("/昨日收益 ", at(B), uid=uid, mid=23))
        p._send_profit_text.assert_awaited_once_with(G, B+" "+parse_profit_args("y")["day"])

    async def test_partial_switch_and_dedup(self):
        p = self.p
        p._accounts[B]["nickname"] = "花花"
        await p.on_group_message(event("/暂停 ",at(B)))
        await p.on_group_message(event("/暂停 @花花",uid=B,mid=2))
        p._set_account_override.assert_called_once_with(B, "enabled", False)
        p._reply_as.assert_awaited_once_with(G, A, "已暂停")
        await p.on_group_message(event("/倒转 "+B,mid=3))
        p.switch_mode.assert_awaited_once_with(B,"invert")
        p._set_account_override.assert_called_with(B,"enabled",True)

    async def test_boundaries_and_legacy(self):
        p = self.p
        for msg in ["/暂停一下 "+B, "暂停 "+B, "/暂停", "/暂停 @未知", "/暂停 @全体成员"]:
            await p.on_group_message(event(msg))
        await p.on_group_message(event("/暂停 ",at(B),sender="50000"))
        p._set_account_override.assert_not_called()
        await p.on_group_message(event("休息"))
        p._set_account_override.assert_called_once_with(A,"enabled",False)

    async def test_send_body(self):
        p = self.p
        p._accounts[A]["nickname"] = "背包"
        with patch.object(commands,"send_text_multi",AsyncMock(return_value={"sent":True})) as send:
            await p.on_group_message(event("/查包"))
            await p.on_group_message(event("/查包 @未知"))
            send.assert_not_awaited()
            await p.on_group_message(event("/查包 ",at(B)))
            self.assertEqual(send.await_args.args[1:],([B],"背包","群A",True))
            await p.on_group_message(event("/查包 ",at(B),at(A)))
            self.assertEqual(send.await_args.args[1:],([B,A],"背包","群A",True))
            await p.on_group_message(event("/发话 @背包  保留空格 群B"))
            self.assertEqual(send.await_args.args[1:],([A],"背包  保留空格","群B",True))

    async def test_plugin_shortcut(self):
        p, h = self.p, self.p.plugins
        h.subs["on_command"] = ["example"]
        h.entries["example"] = dict(commands=["/今日鱼获","/问好"], aliases={})
        h.active = lambda *args: True
        h.command_permitted = lambda name,uid,group,cmd,sender: group==G
        h.dispatch = AsyncMock(return_value={})
        for i, (msg, group) in enumerate([(["/像素鱼获 ",at(B)],"90000"),
                                         (["/像素鱼获 ",at(B)],G),(["/问候"],G)]):
            await p.on_group_message(event(*msg,group=group,mid=i+20))
            await asyncio.sleep(0)
        seen = [a.args[2] for a in h.dispatch.await_args_list if a.args[0]=="on_command"]
        self.assertEqual([(r["command"],r["args"]) for r in seen], [("/今日鱼获",B+" 3"),("/问好","")])

    def test_filter_table(self):
        raw = "旧口令=收益\n/昨日收益=收益 y\n#忽略\n/昨日收益=收益 @a"
        self.assertEqual(commands.shortcut_heads(raw),sorted(["/旧口令","/昨日收益"]))
        mapping = commands.parse_sentence_map(raw)
        self.assertIn("旧口令",mapping)
        self.assertNotIn("昨日收益",mapping)
        self.assertEqual(mapping["／昨日收益"]["command"], "收益 y")
