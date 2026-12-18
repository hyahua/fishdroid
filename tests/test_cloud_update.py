from __future__ import annotations

import asyncio
import hashlib
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app import cloud_install, cloud_update


class FakeContent:
    def __init__(self, data):
        self.data = data

    async def iter_chunked(self, _):
        yield self.data


class FakeReply:
    def __init__(self, status, data=b"", headers=None):
        self.status = status
        self.headers = headers or {}
        self.content = FakeContent(data)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


class ReleaseTests(unittest.IsolatedAsyncioTestCase):
    async def test_download_progress_resume_and_restart(self):
        for status,expected in [(206, 4), (200, 2)]:
            with tempfile.TemporaryDirectory() as tmp:
                part = Path(tmp)/"file.part"
                part.write_bytes(b"ab")
                client = cloud_update.GitHubRelease()
                client.progress = {}
                reply = FakeReply(status, headers={"Content-Range":"bytes 2-5/6"})
                async def stream(_):
                    self.assertEqual(client.progress["received"], expected-2)
                    yield b"cd" if status == 206 else b"ab"
                    self.assertEqual(client.progress["received"], expected)
                    yield b"ef" if status == 206 else b"cdef"
                reply.content.iter_chunked = stream
                payload = await client.asset(SimpleNamespace(get=lambda *a,**kw:reply),
                                             {"tag_name":"v6.0.0"},"app.zip",6,part)
                self.assertEqual(payload,b"abcdef")
                self.assertEqual(client.progress,dict(total=6,received=6,attempt=1))

    async def test_progress_retry(self):
        github = cloud_update.GitHubRelease()
        github.progress = {}
        reply = FakeReply(200)
        async def stream(_):
            yield b"ab"
            raise ConnectionError("broken")
        reply.content.iter_chunked = stream
        resume = FakeReply(206,b"cd",{"Content-Range":"bytes 2-3/4"})
        responses = iter([reply,resume])
        session = SimpleNamespace(get=lambda *a,**kw:next(responses))
        with patch.object(github,"_metadata",AsyncMock(return_value={"tag_name":"v6.0.0","assets":[{"id":1,"name":"file.zip"}]})), patch("app.cloud_update.asyncio.sleep",AsyncMock()):
            self.assertEqual(await github.asset(session,{"tag_name":"v6.0.0"},"file.zip",4),b"abcd")
        self.assertEqual(github.progress,dict(total=4,received=4,attempt=2))

    async def test_public_release_redirect(self):
        calls = []
        release = {"tag_name": "v5.23.7"}
        target = "https://release-assets.githubusercontent.com/test-download"

        def get(url, **kwargs):
            calls.append((url, kwargs))
            if len(calls) == 1:
                return FakeReply(302, headers={"Location": target})
            return FakeReply(200, b"archive")

        github = cloud_update.GitHubRelease()
        self.assertEqual(await github.asset(SimpleNamespace(get=get), release, "asset", 7), b"archive")
        self.assertNotIn("headers", calls[0][1])
        self.assertTrue(calls[0][0].endswith("/download/v5.23.7/asset"))
        self.assertNotIn("headers", calls[1][1])
        self.assertFalse(github.cdn_allowed("https://release-assets.githubusercontent.com.evil.test/package"))

    async def test_latest_and_refresh_cooldown(self):
        github = cloud_update.GitHubRelease()
        def session(location):
            return SimpleNamespace(get=lambda *a, **kw: FakeReply(302, headers={"Location": location}))
        self.assertEqual(await github.latest(session(github.base + "/tag/v5.23.7")), {"tag_name": "v5.23.7"})
        for invalid in ("https://example.org/tag/v1.0.0", github.base + "/tag/v1/other"):
            with self.assertRaises(ValueError):
                await github.latest(session(invalid))
        from app.webui.cloud_update_api import handle_cloud_update
        with tempfile.TemporaryDirectory() as temp:
            plugin = SimpleNamespace(VERSION="5.23.7")
            updater = plugin.cloud_updater = cloud_update.CloudUpdater(plugin, Path(temp))
            updater._update = AsyncMock()
            req = SimpleNamespace(app={"plugin": plugin}, method="POST", content_type="application/json",
                                  headers={}, json=AsyncMock(return_value={"action": "refresh"}))
            with patch("app.webui.cloud_update_api._check_token", return_value=True):
                for elapsed, count in [(3599, 0), (3600, 1)]:
                    updater.folder.mkdir(parents=True, exist_ok=True)
                    cloud_update.atomic_json(updater.folder / "last-check.json", {"time": 5000 - elapsed})
                    with patch("time.time", return_value=5000):
                        await handle_cloud_update(req)
                    self.assertEqual(updater._update.await_count, count)
                req.json.return_value = {"action": "check"}
                await handle_cloud_update(req)
                self.assertEqual(updater._update.await_count, 2)

    async def test_invalid_manifest_platform_downgrade_and_size(self):
        version = "5.23.6"
        pc = {"name": f"fish-meow-core-{version}.zip", "size": 8, "sha256": "0" * 64}
        android = {"name": f"fishnew-hotfix-{version}-android-external.1.zip", "size": 9,
                   "sha256": "1" * 64, "environment": "fishdroid-v38", "minAppVersionCode": 38}
        release = {"schema": 1, "version": version, "assets": {"pc": pc, "android": android}}
        data = json.dumps(release).encode()
        self.assertEqual(cloud_update.select_package(data, "pc", "5.23.5", "v5.23.6")["size"], 8)
        self.assertEqual(cloud_update.select_package(data, "android", "5.23.5", "v5.23.6", 38)["size"], 9)
        self.assertIsNone(cloud_update.select_package(data, "pc", "5.23.6", "v5.23.6"))
        with self.assertRaises(ValueError):
            cloud_update.select_package(data, "android", "5.23.5", "v5.23.6", 37)
        with self.assertRaises(ValueError):
            cloud_update.select_package(data, "pc", "5.23.5", "v5.23.7")
        with self.assertRaises(ValueError):
            await cloud_update.GitHubRelease._read(FakeReply(200, b"too large"), 3)

    async def test_drain_waits_for_current_cast_and_inflight_reel(self):
        state = {"phase": "wait_bite"}
        plugin = SimpleNamespace(_all_uins=lambda: ["a"], _accounts={"a": state}, _bite_sending={"a"})
        updater = cloud_update.CloudUpdater(plugin)

        async def resolve_once(_):
            if state["phase"] == "wait_bite":
                state["phase"] = "cooldown"
            else:
                plugin._bite_sending.clear()

        with patch("app.cloud_update.asyncio.sleep", AsyncMock(side_effect=resolve_once)) as delay:
            self.assertTrue(await updater._drain())
            self.assertEqual(delay.await_count, 2)
        self.assertTrue(updater.draining)

    async def test_drain_timeout_and_disabled_settings(self):
        plugin = SimpleNamespace(VERSION="5.23.5", _all_uins=lambda: ["a"],
                                 _accounts={"a": {"phase": "wait_bite"}}, _bite_sending=set())
        with tempfile.TemporaryDirectory() as root:
            updater = cloud_update.CloudUpdater(plugin, Path(root))
            self.assertEqual(updater.status()["state"], "idle")
            clock = iter((0, 0, 601))
            with patch("app.cloud_update.time.monotonic", side_effect=lambda: next(clock)), \
                    patch("app.cloud_update.asyncio.sleep", AsyncMock()):
                self.assertFalse(await updater._drain())


class InstallTests(unittest.TestCase):
    def test_update_and_rollback_keep_user_files(self):
        for fail in (False, True):
            with self.subTest(fail=fail), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                work = root / "data/cloud-update"
                work.mkdir(parents=True)
                (root / "data/state.json").write_text("previous state")
                for name in cloud_install.DIRECTORIES:
                    folder = root / name
                    folder.mkdir()
                    (folder / "previous.txt").write_text(name)
                archive = work / "pc.zip"
                with zipfile.ZipFile(archive, "w") as out:
                    for name in cloud_install.REQUIRED:
                        out.writestr(name, b"new")
                version = "5.23.6"
                digest = hashlib.sha256(archive.read_bytes()).hexdigest()
                previous_boots = []

                def launch(_root, folder, nonce=""):
                    if not nonce:
                        previous_boots.append(True)
                    if not fail:
                        cloud_install._record(folder / "health.json", version=version, nonce=nonce, pid=42)
                    return SimpleNamespace(pid=42, poll=lambda: 1 if fail else None)

                with patch("app.cloud_install._launch", side_effect=launch):
                    self.assertEqual(cloud_install.install(root, work, version, digest), not fail)
                self.assertEqual((root / "app/previous.txt").exists(), fail)
                self.assertEqual(bool(previous_boots), fail)
                self.assertEqual((root / "data/state.json").read_text(), "previous state")

    def test_rejects_traversal_and_config_replacement(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            for name in ("app/../../escape.txt", "app/NUL.py", "config/plugin.json", "web/custom/test.html"):
                with self.subTest(name=name), zipfile.ZipFile(base / "invalid.zip", "w") as out:
                    out.writestr(name, b"bad")
                with self.assertRaises(ValueError):
                    cloud_install.unpack(base / "invalid.zip", base / "stage")


if __name__ == "__main__":
    unittest.main()
