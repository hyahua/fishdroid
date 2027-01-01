import asyncio
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app import cloud_update as cloud


class Response:
    def __init__(self, status, body=b"", headers=None):
        self.status = status
        self.body = body
        self.headers = headers or {}
        self.content = self
        self.content_length = len(body)

    async def iter_chunked(self, n):
        yield self.body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass


class Mirror(unittest.IsolatedAsyncioTestCase):
    async def test_pin_and_quota(self):
        def get(url, **opts):
            self.assertEqual(opts["ssl"].fingerprint, cloud.MIRROR_CERT)
            self.assertFalse(opts["allow_redirects"])
            self.assertEqual(url, cloud.MIRROR + "update.json")
            return Response(429)
        with self.assertRaises(ConnectionError):
            await cloud.mirror_read(SimpleNamespace(get=get), "update.json", 99)
        with self.assertRaises(ValueError):
            await cloud.mirror_read(None, "../app/state.json", 99)

    async def test_resume_and_bad_digest(self):
        with tempfile.TemporaryDirectory() as tmp:
            part = Path(tmp) / "item.part"
            part.write_bytes(b"a")
            def get(url, **opts):
                self.assertEqual(opts["headers"]["Range"], "bytes=1-")
                return Response(206, b"bc", {"Content-Range":"bytes 1-2/3"})
            args = SimpleNamespace(get=get), "test.zip", 3, {}, part
            self.assertEqual(await cloud.mirror_read(*args, hashlib.sha256(b"abc").hexdigest()), b"abc")
            with self.assertRaises(ValueError):
                await cloud.mirror_read(*args, "0" * 64)
            self.assertFalse(part.exists())

    async def test_signature_required(self):
        with patch.object(cloud, "mirror_read", AsyncMock(side_effect=[b"{}", b"bad!"])):
            with self.assertRaises(ValueError):
                await cloud.signed_mirror(None, "catalog.json", False)

    async def test_update_fallback_on_mirror_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            updater = cloud.CloudUpdater(SimpleNamespace(VERSION="8.0.3"), Path(tmp))
            spec = dict(version="8.0.4", name="pkg.zip", size=3, sha256=hashlib.sha256(b"abc").hexdigest())
            updater.offer = spec
            updater._drain = AsyncMock(return_value=False)
            with patch.object(cloud,"signed_mirror",AsyncMock(return_value=(b'{"version":"8.0.4"}',b"test"))), \
                 patch.object(cloud,"select_package",return_value=spec), \
                 patch.object(cloud,"mirror_read",AsyncMock(side_effect=ConnectionError)), \
                 patch.object(cloud.GitHubRelease,"asset",AsyncMock(return_value=b"abc")) as github:
                await updater._update(True)
                self.assertEqual(updater.state, "deferred")
                github.assert_awaited_once()
                self.assertEqual(github.await_args.args[1]["tag_name"],"v8.0.4")
