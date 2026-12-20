"""Opt-in, signed component releases. No saved credentials or user-supplied URLs."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import ipaddress
import json
import os
import re
import shutil
import stat
import tempfile
import zipfile
from pathlib import Path

import aiohttp
from aiohttp import web

from .cloud_update import GitHubRelease, atomic_json, read_json, verify_signature, version_tuple

REPO = "hyahua/fishdroid-anchor"
API = f"https://api.github.com/repos/{REPO}/releases"
LIMIT = 8 * 1024 * 1024
MANIFEST = "component.json"


class Notice(Exception):
    """Only fixed messages may be returned to the console."""


def local_or_secure(request):
    if request.secure:
        return True
    if any(key in request.headers for key in ("Forwarded", "X-Forwarded-For", "X-Real-IP", "X-Forwarded-Proto")):
        return False
    try:
        return (ipaddress.ip_address(request.remote).is_loopback and
                request.url.host in ("127.0.0.1", "localhost", "::1"))
    except (TypeError, ValueError):
        return False


def _http(status):
    if status in (401, 403, 404):
        raise Notice("未获得私仓访问权限或请求受限，请检查账号授权、令牌有效期和 Contents 读取权限。")
    if status != 200:
        raise Notice("GitHub 暂时无法提供更新，请稍后重试。")


async def _read(response, limit, progress=None):
    _http(response.status)
    out = bytearray()
    async for block in response.content.iter_chunked(65536):
        if len(out) + len(block) > limit:
            raise Notice("附件大小超出限制。")
        out.extend(block)
        if progress is not None:
            progress["received"] = len(out)
    return bytes(out)


class Releases:
    def __init__(self, session, token):
        self.session = session
        self.token = token
        self.assets = {}

    async def latest(self):
        headers = {"Authorization": "Bearer " + self.token, "Accept": "application/vnd.github+json"}
        async with self.session.get(API + "/latest", headers=headers, allow_redirects=False) as resp:
            data = json.loads(await _read(resp, 1024 * 1024))
        if data.get("draft") or data.get("prerelease"):
            raise Notice("私仓暂无正式更新。")
        for asset in data["assets"]:
            name = asset["name"]
            if name in self.assets or type(asset["id"]) is not int or asset["id"] <= 0:
                raise Notice("发布附件信息异常。")
            self.assets[name] = asset["id"]
        return data["tag_name"]

    async def asset(self, name, limit, progress=None):
        if name not in self.assets:
            raise Notice("私仓版本缺少所需附件，请稍后再试。")
        headers = {"Authorization": "Bearer " + self.token, "Accept": "application/octet-stream"}
        url = API + "/assets/" + str(self.assets[name])
        async with self.session.get(url, headers=headers, allow_redirects=False) as resp:
            if resp.status != 302:
                return await _read(resp, limit, progress)
            dest = resp.headers.get("Location", "")
            if not GitHubRelease.cdn_allowed(dest):
                raise Notice("下载地址不受信任。")
        # A separate request without API credentials or cookies. No further redirects.
        async with self.session.get(dest, allow_redirects=False) as resp:
            return await _read(resp, limit, progress)


def spec_for(raw, signature, tag, platform, current):
    verify_signature(raw, signature, android=platform == "android")
    data = json.loads(raw)
    if (data["schema"] != 1 or data["repository"] != REPO or data["kind"] != "protocol"
            or data["tag"] != tag or not re.fullmatch(r"protocol-v[1-9]\d{0,8}", tag)):
        raise Notice("签名清单与发布版本不对应。")
    if version_tuple(current) < version_tuple(data["min_core"]):
        raise Notice("请先更新主程序，再更新协议组件。")
    spec = data["assets"][platform]
    if (spec["name"] != f"{tag}-{platform}.zip" or not re.fullmatch("[0-9a-f]{64}", spec["sha256"])
            or type(spec["size"]) is not int or not 0 < spec["size"] <= LIMIT):
        raise Notice("更新包清单无效。")
    return dict(tag=tag, number=int(tag.split("-v")[1]), name=spec["name"],
                sha256=spec["sha256"], size=spec["size"])


def unpack(data, spec):
    if len(data) != spec["size"] or hashlib.sha256(data).hexdigest() != spec["sha256"]:
        raise Notice("文件摘要不匹配，已保留原版。")
    entries = {}
    total = 0
    seen = set()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for info in z.infolist():
            name = info.filename
            total += info.file_size
            parts = name.split("/")
            kind = stat.S_IFMT(info.external_attr >> 16)
            if (len(seen) >= 256 or total > 16*1024*1024 or info.file_size > LIMIT
                    or kind not in (0, stat.S_IFREG) or name.lower() in seen
                    or (len(parts) > 1 and parts[0] not in ("plugins", "filters", "vendor"))
                    or any(not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}", part)
                           or part.endswith(".") or part.split(".")[0].upper() in
                           {"NUL","CON","PRN","AUX",*(f"COM{i}" for i in range(10)),*(f"LPT{i}" for i in range(10))}
                           for part in parts)
                    or (not name.endswith((".cjs",".mjs",".js",".sh",".wasm"))
                        and name not in ("config.example.json","appid.json","version.json","versions.json")
                        and parts[-1] != "LICENSE")):
                raise Notice("组件清单包含非法文件。")
            seen.add(name.lower())
            entries[name] = z.read(info)
    if not all(entries.get(n) for n in ("lib.cjs", "onebot.cjs", "standalone.cjs")):
        raise Notice("组件文件不完整。")
    return entries


class Channel:
    def __init__(self, adapter, version, root, platform):
        self.adapter = adapter
        self.native = adapter.ANCHOR_SRC
        self.platform, self.version = platform, version
        self.home = Path(root) / "data" / "component-updates"
        self.index = self.home / "active.json"
        self.active = self.offer = None
        self.state, self.detail, self.progress = "idle", "", {}
        self.record = read_json(self.index)
        if self.index.exists():
            try:
                if not self.record:
                    raise ValueError
                if self.record.get("active"):
                    self.active, self.adapter.ANCHOR_SRC = self.restore(self.record["active"])
            except Exception:
                self.state, self.detail = "failed", "本地组件校验失败，已恢复内置版本。"

    def restore(self, record):
        raw = base64.b64decode(record["manifest"], validate=True)
        sig = record["sig"].encode("ascii")
        spec = spec_for(raw, sig, record["tag"], self.platform, self.version)
        parent = self.home / spec["sha256"]
        archive = parent / "package.zip"
        if parent.is_symlink() or archive.is_symlink() or archive.stat().st_size != spec["size"]:
            raise ValueError
        entries = unpack(archive.read_bytes(), spec)
        target = parent / "files"
        if target.is_symlink():
            raise ValueError
        if target.exists():
            seen = set()
            for p in target.rglob("*"):
                if p.is_symlink() or not p.resolve().is_relative_to(target.resolve()):
                    raise ValueError
                if not p.is_dir():
                    name = p.relative_to(target).as_posix()
                    if p.stat().st_size != len(entries[name]) or p.read_bytes() != entries[name]:
                        raise ValueError
                    seen.add(name)
            if seen != set(entries):
                raise ValueError
        else:
            temp = Path(tempfile.mkdtemp(dir=parent))
            try:
                for n, b in entries.items():
                    p = temp / n
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_bytes(b)
                temp.replace(target)
            finally:
                if temp.exists():
                    shutil.rmtree(temp)
        return spec, target

    def save(self, spec, raw, sig, data):
        unpack(data, spec)
        folder = self.home / spec["sha256"]
        folder.mkdir(parents=True, exist_ok=True)
        if folder.is_symlink() or self.home.is_symlink():
            raise ValueError
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as f:
            f.write(data)
        Path(f.name).replace(folder / "package.zip")
        record = dict(manifest=base64.b64encode(raw).decode(), sig=sig.decode("ascii"), tag=spec["tag"])
        return record, self.restore(record)

    def switch(self, record, prepared):
        spec, src = prepared
        index = {"active": record, "previous": self.record.get("active") if self.active else None,
                 "highest": max(int(self.record.get("highest", 0)), (spec or {}).get("number", 0))}
        atomic_json(self.index, index)
        self.adapter.ANCHOR_SRC = src
        self.record, self.active, self.offer = index, spec, None

    def status(self):
        return dict(state=self.state, current=(self.active or {}).get("tag", ""),
                    detail=self.detail, target=self.offer, progress=self.progress,
                    rollback=bool(self.active), previous=(self.record.get("previous") or {}).get("tag",""))

    async def run(self, updater, action, token):
        async with updater.install_lock:
            try:
                await self._run(updater, action, token)
            except Notice as exc:
                self.state, self.detail = "failed", str(exc)
            except Exception:
                # HTTP errors can contain CDN URLs. Never log or return exception text.
                self.state, self.detail = "failed", "更新失败，请检查网络、发布签名和设备存储。当前版本未变。"
            finally:
                updater.draining = False
                if self.state != "available":
                    self.offer = None

    async def _run(self, updater, action, token):
        if action == "rollback":
            record = self.record.get("previous")
            prepared = await asyncio.to_thread(self.restore, record) if record else (None, self.native)
        else:
            timeout = aiohttp.ClientTimeout(total=90, connect=15, sock_read=25)
            async with aiohttp.ClientSession(timeout=timeout, cookie_jar=aiohttp.DummyCookieJar()) as session:
                client = Releases(session, token)
                tag = await client.latest()
                raw = await client.asset(MANIFEST, 32768)
                sig = await client.asset("component.sig", 1024)
                spec = await asyncio.to_thread(spec_for, raw, sig, tag, self.platform, self.version)
                if spec["number"] < self.record.get("highest", 0):
                    raise Notice("检测到更旧的发布，已阻止自动降级。")
                if self.active and spec["number"] == self.active["number"]:
                    if spec != self.active:
                        raise Notice("同版本附件已变化，请等待下一版本。")
                    self.state, self.detail = "current", "已是当前版本。"
                    return
                if action == "check":
                    self.offer, self.state, self.detail = spec, "available", "检测到新组件。"
                    return
                if spec != self.offer:
                    raise Notice("更新内容已变化，请重新确认。")
                self.progress = dict(received=0, total=spec["size"], attempt=1)
                self.state = "downloading"
                data = await client.asset(spec["name"], spec["size"], self.progress)
                client.token = ""
            self.state = "verifying"
            record, prepared = await asyncio.to_thread(self.save, spec, raw, sig, data)
        self.state = "waiting"
        if not await updater._drain() or getattr(updater.plugin, "_restart_requested", False):
            raise Notice("未等到空闲窗口，未切换版本，请稍后重试。")
        self.state = "installing"
        self.switch(record, prepared)
        self.state = "installed"
        self.detail = "已切换组件。在线账号保持连接，下次重启实例时加载。"

    async def handle(self, request):
        from .webui.common import _check_token
        plugin = request.app["plugin"]
        if not _check_token(plugin, request):
            raise web.HTTPForbidden()
        updater = plugin.cloud_updater
        if request.method == "GET":
            return web.json_response(dict(**self.status(), secure=local_or_secure(request)),
                                     headers={"Cache-Control": "no-store"})
        if (request.method != "POST" or request.content_type != "application/json"
                or not local_or_secure(request) or request.headers.get("Origin") not in
                (None, f"{request.scheme}://{request.host}")):
            raise web.HTTPForbidden()
        try:
            body = await request.json()
            action = body["action"]
            if action not in ("check", "install", "rollback"):
                raise ValueError
            token = body.get("token", "")
            if action != "rollback" and (not isinstance(token, str) or not re.fullmatch(r"[a-zA-Z0-9_]{20,255}", token)):
                raise ValueError
        except (ValueError, TypeError, KeyError):
            raise web.HTTPBadRequest()
        if (not updater or updater.install_lock.locked() or getattr(plugin, "_restart_requested", False)
                or (updater.task and not updater.task.done())):
            return web.json_response({"error":"另一个更新任务正在进行，请稍后再试。"}, status=409)
        if (action != "check" and (body.get("confirmed") is not True or
                (action == "install" and (not self.offer or self.state != "available"
                        or body.get("digest") != self.offer["sha256"])) or
                (action == "rollback" and (not self.active or body.get("current") != self.active["tag"])))):
            return web.json_response({"error":"版本已变化，请重新核对。"}, status=409)
        self.progress, self.detail, self.state = {}, "", "checking"
        updater.task = asyncio.create_task(self.run(updater, action, token))
        return web.json_response(self.status(), headers={"Cache-Control": "no-store"})
