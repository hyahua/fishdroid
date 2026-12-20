import asyncio
import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from app import private_update as flow


class Reply:
    def __init__(self, status, body=b"", location=""):
        self.status = status
        self.headers = {"Location": location}
        self.content, self.body = self, body

    async def iter_chunked(self, _):
        yield self.body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass


def fake_package(extra=None):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as z:
        for n in ["lib.cjs", "onebot.cjs", "standalone.cjs"]:
            z.writestr(n, "mock")
        if extra:
            z.writestr(extra, "mock")
    data = output.getvalue()
    asset = dict(name="protocol-v1-pc.zip", size=len(data), sha256=hashlib.sha256(data).hexdigest())
    raw = json.dumps(dict(schema=1, repository=flow.REPO, tag="protocol-v1", min_core="6.2.2",
                          kind="protocol", assets={"pc":asset})).encode()
    return asset, data, raw


class TestPrivateUpdate(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.adapter = SimpleNamespace(ANCHOR_SRC=self.root / "native")
        self.c = flow.Channel(self.adapter, "6.2.2", self.root, "pc")
        self.u = SimpleNamespace(install_lock=asyncio.Lock(), task=None, draining=False,
                                 plugin=SimpleNamespace(), _drain=AsyncMock(return_value=True))
        self.secret = "X" * 30

    async def test_private_redirect_never_forwards_credentials(self):
        calls = []
        replies = [Reply(302, location="https://release-assets.githubusercontent.com/download"), Reply(200,b"A")]

        def get(url, **kw):
            calls.append((url, kw))
            return replies.pop(0)

        client = flow.Releases(SimpleNamespace(get=get), self.secret)
        client.assets["file"] = 42
        self.assertEqual(await client.asset("file", 10), b"A")
        self.assertEqual(calls[0][0], flow.API + "/assets/42")
        self.assertIn(self.secret, calls[0][1]["headers"]["Authorization"])
        self.assertNotIn("headers", calls[1][1])
        self.assertTrue(all(not kw["allow_redirects"] for _, kw in calls))

    async def test_redirect_and_denial(self):
        for r in [Reply(302, location="https://example.com/"), Reply(401), Reply(403), Reply(404)]:
            c = flow.Releases(SimpleNamespace(get=lambda *a,**kw:r), self.secret)
            c.assets["x"] = 1
            with self.assertRaises(flow.Notice):
                await c.asset("x", 11)

    async def test_no_remote_cleartext(self):
        req = SimpleNamespace(secure=False, headers={}, remote="127.0.0.1", url=SimpleNamespace(host="localhost"))
        self.assertTrue(flow.local_or_secure(req))
        req.headers["X-Forwarded-For"] = "127.0.0.1"
        self.assertFalse(flow.local_or_secure(req))
        req.headers.clear()
        req.remote = "192.0.2.1"
        self.assertFalse(flow.local_or_secure(req))

    async def test_signature_scope_and_archive(self):
        spec, data, raw = fake_package()
        with self.assertRaises(ValueError):
            flow.spec_for(raw, b"!", "protocol-v1", "pc", "6.2.2")
        with patch.object(flow, "verify_signature"):
            with self.assertRaises(flow.Notice):
                flow.spec_for(raw, b"", "protocol-v2", "pc", "6.2.2")
            with self.assertRaises(flow.Notice):
                flow.spec_for(raw, b"", "protocol-v1", "pc", "6.2.1")
        with self.assertRaises(flow.Notice):
            flow.unpack(data + b"x", spec)
        for name in ("../x.js", "config.json", "app/run.py", "plugins/../bad.js", "NUL.js", "/lib.cjs"):
            bad, blob, _ = fake_package(name)
            with self.assertRaises(flow.Notice):
                flow.unpack(blob, bad)

    async def test_install_wait_rollback_and_storage(self):
        asset, data, raw = fake_package()
        async def asset_get(name, *args):
            return {flow.MANIFEST:raw, "component.sig":b"test", asset["name"]:data}[name]
        client = SimpleNamespace(latest=AsyncMock(return_value="protocol-v1"), asset=asset_get)
        with patch.object(flow, "Releases", return_value=client), patch.object(flow, "verify_signature"):
            await self.c.run(self.u, "check", self.secret)
            self.assertEqual(self.c.state, "available")
            self.u._drain.return_value = False
            await self.c.run(self.u, "install", self.secret)
            self.assertEqual(self.c.state, "failed")
            self.assertFalse(self.c.index.exists())
            self.u._drain.return_value = True
            await self.c.run(self.u, "check", self.secret)
            await self.c.run(self.u, "install", self.secret)
            self.assertEqual(self.c.state, "installed")
            self.assertTrue((self.adapter.ANCHOR_SRC / "lib.cjs").is_file())
            self.assertNotIn(self.secret, json.dumps(self.c.status()))
            for file in self.root.rglob("*"):
                if file.is_file():
                    self.assertNotIn(self.secret.encode(), file.read_bytes())
            await self.c.run(self.u, "rollback", "")
            self.assertEqual(self.adapter.ANCHOR_SRC, self.root / "native")
            self.assertFalse(self.u.draining)

    async def test_api_auth_and_consent(self):
        app = web.Application()
        app["plugin"] = SimpleNamespace(cloud_updater=self.u, _get=lambda k,d=None:"console")
        app.router.add_route("*", "/api/update/private", self.c.handle)
        async with TestClient(TestServer(app)) as c:
            path = "/api/update/private"
            self.assertEqual((await c.get(path)).status, 403)
            headers = {"X-Token":"console"}
            status = await (await c.get(path, headers=headers)).json()
            self.assertTrue(status["secure"])
            body = dict(action="install", token=self.secret)
            self.assertEqual((await c.post(path, json=body, headers=headers)).status, 409)
            self.assertEqual((await c.post(path, json=body, headers={**headers,"Origin":"https://evil.example"})).status, 403)

    async def test_http_exceptions_do_not_disclose(self):
        with patch.object(flow, "Releases", side_effect=ValueError(self.secret)):
            await self.c.run(self.u, "check", self.secret)
        self.assertEqual(self.c.state, "failed")
        self.assertNotIn(self.secret, json.dumps(self.c.status()))
