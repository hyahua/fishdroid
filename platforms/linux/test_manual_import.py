"""Replay the real Linux ZIP through an isolated server, never switch a running release."""
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
import zipfile

from aiohttp import FormData, web
from aiohttp.test_utils import TestServer, TestClient


async def exercise(release, legacy):
    from app import linux_access, linux_import
    from app.cloud_update import CloudUpdater

    app = web.Application()
    plugin = SimpleNamespace(VERSION="8.0.5", _get=lambda k,d: "test-only")
    app["plugin"] = plugin
    u = plugin.cloud_updater = CloudUpdater(plugin, Path.cwd())
    event = asyncio.Event()
    u._drain = event.wait
    with patch("ssl.SSLContext.load_cert_chain"):
        linux_access.secure(app)
    package = next(release.glob("fishauto-linux-core-*.zip"))
    payload = package.read_bytes()
    manifest = {name:(release/name).read_bytes() for name in ("linux.json","linux.sig")}
    os.environ["FISH_GUARD_SOCKET"] = "simulation"
    async with TestClient(TestServer(app)) as client:
        async def send(items, auth=True):
            form = FormData()
            for n, content in items.items():
                form.add_field("file", content, filename=n)
            return await client.post("/api/update/import", data=form,
                                     headers={"X-Token":plugin._get("", "")} if auth else {})
        valid = {package.name:payload, **manifest}
        assert (await send(valid,False)).status == 403
        for bad in ({"fish-meow-core-8.0.7.zip":payload}, {**valid, package.name:payload[:-1]},
                    {**valid,"linux.sig":b"bad"}, {package.name:payload,"linux.sig":manifest["linux.sig"]},
                    {legacy.name:legacy.read_bytes()}):
            response = await send(bad)
            assert response.status == 400, await response.text()
        assert not u.task
        plugin.VERSION = json.loads(manifest["linux.json"])["version"]
        assert (await send(valid)).status == 400
        plugin.VERSION = "8.0.5"
        with patch.object(linux_import.linux_ops,"switch") as handoff:
            with patch.object(linux_import, "metadata", AsyncMock(return_value=tuple(manifest.values()))):
                assert (await send({package.name:payload})).status == 200
                assert (await send(valid)).status == 409
                handoff.assert_not_called()
                await u.close()
            r = await send(valid)
            assert r.status == 200, await r.text()
            assert u.state == "waiting"
            handoff.assert_not_called()
            event.set()
            for _ in range(100):
                if handoff.called:
                    break
                await asyncio.sleep(.02)
            handoff.assert_called_once()
            assert (u.folder/"linux.zip").read_bytes() == payload
            for name, data in manifest.items():
                assert (u.folder/name).read_bytes() == data
            await u.close()
    print("Linux manual import OK")


if __name__ == "__main__":
    original = Path.cwd()
    release = Path(sys.argv[2]).resolve()
    legacy = Path(sys.argv[3]).resolve()
    with tempfile.TemporaryDirectory() as tmp:
        with zipfile.ZipFile(sys.argv[1]) as archive:
            archive.extractall(tmp)
        sys.path.insert(0,tmp)
        try:
            os.chdir(tmp)
            asyncio.run(exercise(release,legacy))
        finally:
            os.chdir(original)
