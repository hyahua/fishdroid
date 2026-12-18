import asyncio
import base64
import hashlib
import io
import json
import unittest
import zipfile
from unittest.mock import AsyncMock
import test_runtime as t
from app.main import Plugins

A, B = t.A, t.B


def pack(code, name="sample", scope="account", **kw):
    manifest = dict(id=name, name=name, version="1.0.0", api_version=1, scope=scope,
                    events=["before_cast"], permissions=["control_cast"], mode="takeover")
    manifest.update(kw)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("manifest.json", json.dumps(manifest))
        z.writestr("main.py", "def handle(c):\n    "+code)
    return buf.getvalue()


class PluginsTest(unittest.IsolatedAsyncioTestCase):
    setUp = t.RuntimeTest.setUp

    async def asyncSetUp(self):
        self.p._all_uins = lambda: [A, B]
        self.p.plugins = self.host = Plugins(self.p, self.root)
        self.host.start()
        self.addAsyncCleanup(self.host.close)

    async def install(self, code, name="sample", trust=True, accounts=None, **kw):
        data = pack(code, name=name, **kw)
        sha = hashlib.sha256(data).hexdigest()
        if trust:
            self.host.root.mkdir(exist_ok=True)
            with (self.host.root/"trusted.sha256").open("a") as f:
                f.write(sha+"\n")
        body = dict(zip=base64.b64encode(data).decode())
        self.assertEqual((await self.host.change(dict(action="inspect", **body)))["manifest"]["sha256"], sha)
        await self.host.change(dict(action="install", confirm=sha, **body))
        await self.host.change(dict(action="save", id=name, confirm=sha,
                                    config=dict(enabled=True, accounts=accounts or [A, B])))

    async def test_empty(self):
        self.host.emit("on_message", A)
        self.assertFalse(self.host.jobs or self.host.proc or self.host.timer or self.host.root.exists())

    async def test_untrusted(self):
        with self.assertRaises(ValueError):
            await self.install("raise Exception()", trust=False)
        self.assertFalse(self.host.proc or self.host.subs)
        with self.assertRaises(ValueError):
            self.host.inspect(pack("pass", commands=["/收益"]))

    async def test_scopes(self):
        for scope in ("account","hybrid","global"):
            await self.install('s=c["state"]; s["n"]=s.get("n",0)+1; h=c.get("shared",{}); h["n"]=h.get("n",0)+1',
                               name=scope, scope=scope, storage="persistent")
        for uid in (A,B,A):
            await self.host.dispatch("before_cast", uid)
        state = self.host.state
        self.assertEqual(state["account"], {A:{"n":2}, B:{"n":1}})
        self.assertEqual(state["hybrid"], dict(state["account"], **{"*":{"n":3}}))
        self.assertEqual(state["global"], {"*":{"n":3}})
        self.assertEqual(Plugins(self.p, self.root).state, state)
        await self.host.change({"action":"disable_all"})
        self.assertFalse(self.host.proc or self.host.subs)

    async def test_order(self):
        for name, n in [("aa", 1),("bb", 2)]:
            await self.install("return dict(action='DEFER',seconds=%d)" % n, name, accounts=[A])
        call = self.host.dispatch
        self.assertEqual(await call("before_cast", B), {})
        self.assertEqual((await call("before_cast", A))["delay"], 1)
        pid = self.host.proc.pid
        await self.host.change(dict(action="order", ids=["bb","aa"]))
        self.assertEqual((await call("before_cast", A))["delay"], 2)
        self.assertEqual(pid, self.host.proc.pid)

    async def test_timeout_and_pause(self):
        await self.install("import time; time.sleep(3)")
        self.assertEqual(await asyncio.wait_for(self.host.dispatch("before_cast", A), 1), {})
        self.assertIsNone(self.host.proc)
        await self.install("raise RuntimeError()")
        for _ in range(5):
            self.assertFalse(await self.host.dispatch("before_cast", A))
        self.assertFalse(self.host.subs)
        self.assertFalse(Plugins(self.p, self.root).subs)

    async def test_plan(self):
        for code, expected in [('["25","25"]', {}), ('["104"]', {}), ('["25"]', {"items":["25"]})]:
            await self.install('return dict(action="MODIFY",items='+code+')',
                               permissions=["use_item"], events=["before_item_plan"], mode="enhance")
            self.assertEqual(await self.host.dispatch("before_item_plan", A, {"items":["11","25"]}), expected)

    async def test_admin(self):
        await self.install("return dict(action='HANDLED',reply='ok')", commands=["/demo"],
                           events=["on_command"], permissions=["reply"], mode="enhance")
        p = self.p
        p._send = AsyncMock(return_value=True)
        for sender in (t.BOT, A, A):
            await p.handle_text_command(t.event("/demo", bot=sender), "/demo", True)
        await asyncio.gather(*self.host.jobs)
        p._send.assert_awaited_once()

    async def test_bite_blocks_reply(self):
        await self.install("return dict(action='HANDLED',reply='ok')", commands=["/demo"],
                           events=["on_command"], permissions=["reply"], mode="enhance")
        p = self.p
        p._state["phase"] = "wait_bite"
        p._send = AsyncMock(return_value=True)
        await p.handle_text_command(t.event("/demo wait", bot=A, mid=98), "/demo wait", True)
        job, = self.host.jobs
        await asyncio.sleep(.1)
        self.assertFalse(job.done())
        self.assertTrue(self.host.jobs, self.host.logs)
        p._send.assert_not_awaited()
        p._state["phase"] = "cooldown"
        await asyncio.wait_for(asyncio.gather(*self.host.jobs), 2)
        p._send.assert_awaited_once()

    async def test_incompatible(self):
        await self.install("pass", name="first")
        with self.assertRaises(ValueError):
            await self.install("pass", requires=["first"], min_versions={"first":"2.0.0"})

    async def test_reel_is_nonblocking(self):
        await self.install("import time; time.sleep(2)", events=["before_reel","on_bite"])
        from unittest.mock import patch
        from app.casting import CastingMixin
        with patch.object(CastingMixin,"cmd_reel", AsyncMock(return_value=True)):
            self.assertTrue(await asyncio.wait_for(self.p.cmd_reel("auto.bite"), .1))
