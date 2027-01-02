"""Authenticated offline and single-file imports for the Linux supervisor."""
import asyncio
import hashlib
import json
import os
import re

import aiohttp
from aiohttp.helpers import ceil_timeout
from aiohttp import web

from . import cloud_update as cloud
from . import linux_ops

CORE = re.compile(r"fishauto-linux-core-(\d+\.\d+\.\d+)\.zip")
# The standalone script fix is already integrated. Never execute ZIP launchers.
UI_FIX = "6c1a089498047600bb39b0361ac2c80521c1332b4e6472dd50d834e3158dedab"


async def metadata(version):
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=18)) as session:
        try:
            data, sig = await cloud.signed_mirror(session, "linux.json", False)
            if json.loads(data)["version"] == version:
                return data, sig
        except cloud.MIRROR_ERRORS:
            pass
        root = f"https://github.com/{cloud.REPOSITORY}/releases/download/linux-v{version}/"
        async def read(name, limit):
            async with session.get(root + name) as response:
                response.raise_for_status()
                return await cloud.GitHubRelease._read(response, limit)
        return await read("linux.json", 32768), await read("linux.sig", 1024)


async def verify(parts, current):
    package = parts["file"]
    digest = hashlib.sha256(package).hexdigest()
    if digest == UI_FIX:
        raise ValueError("本机已包含 8.0.7-fix 的自定义 UI 修复，无需重复安装")
    version = parts["version"]
    if cloud.version_tuple(version) <= cloud.version_tuple(current):
        raise ValueError("只允许安装高于当前版本的 Linux 热更包")
    if "linux.json" in parts or "linux.sig" in parts:
        if not {"linux.json", "linux.sig"} <= parts.keys():
            raise ValueError("离线安装请同时选择 linux.json 和 linux.sig")
        data, sig = parts["linux.json"], parts["linux.sig"]
    else:
        try:
            data, sig = await metadata(version)
        except (aiohttp.ClientError, TimeoutError, OSError, ValueError, KeyError) as exc:
            raise ValueError("无法获取签名，请同时选择该版本的 linux.json 和 linux.sig") from exc
    cloud.verify_signature(data, sig)
    spec = cloud.select_package(data, "linux", current, "linux-v" + version)
    if not spec or len(package) != spec["size"] or digest != spec["sha256"]:
        raise ValueError("更新包和签名清单不匹配，请重新下载")
    return data, sig, package


async def install(updater, version, files):
    try:
        if not await updater._drain():
            updater.state, updater.detail = "deferred", "等待收竿超时，已恢复调度"
            return
        updater.state, updater.detail = "installing", version
        await asyncio.to_thread(cloud.backup_settings, updater.root, updater.folder, version)
        for name, content in zip(("linux.json", "linux.sig", "linux.zip"), files):
            dest = updater.folder / name
            tmp = dest.with_suffix(dest.suffix + ".incoming")
            tmp.write_bytes(content)
            tmp.replace(dest)
        linux_ops.switch()
        await asyncio.sleep(90)
        raise TimeoutError
    except Exception as exc:
        updater.state, updater.detail = "failed", f"安装未完成（{type(exc).__name__}）"
    finally:
        updater.draining = False


async def handle_import(request):
    # linux_access.secure authenticates /api/* before routing.
    from .webui.common import _check_token
    plugin = request.app["plugin"]
    if not _check_token(plugin, request) or not request.headers.get("X-Token"):
        raise web.HTTPForbidden()
    u = plugin.cloud_updater
    def error(text, status=400):
        return web.json_response(dict(ok=False, error=text), status=status)
    if not u or u.platform != "linux" or not os.getenv("FISH_GUARD_SOCKET"):
        return error("需要 Linux 守护程序运行", 409)
    if u.install_lock.locked() or (u.task and not u.task.done()) or getattr(plugin, "_restart_requested", False):
        return error("已有更新或重启任务，请稍后再试", 409)
    if request.content_type != "multipart/form-data":
        return error("请选择 Linux 更新包")
    async with u.install_lock:
        try:
            parts = {}
            async with ceil_timeout(90):
                reader = await request.multipart()
                async for part in reader:
                    name = part.filename or ""
                    match = CORE.fullmatch(name)
                    if match or name == "fishauto-linux-8.0.7-fix.zip":
                        key, limit = "file", cloud.MAX_PACKAGE
                        parts["version"] = match[1] if match else ""
                    elif name in ("linux.sig", "linux.json"):
                        key, limit = name, 1024 if name.endswith(".sig") else 32768
                    else:
                        return error("请使用原名 fishauto-linux-core-X.Y.Z.zip，不能导入其他平台或脚本包")
                    if key in parts:
                        return error("请只选择一个版本")
                    buf = bytearray()
                    while chunk := await part.read_chunk(65536):
                        if len(buf) + len(chunk) > limit:
                            return error("文件过大", 413)
                        buf.extend(chunk)
                    parts[key] = bytes(buf)
                files = await verify(parts, plugin.VERSION)
            version = parts["version"]
            u.folder.mkdir(parents=True, exist_ok=True)
            u.offer = None
            u.state, u.detail = "waiting", "已验签，等待各账号收竿"
            u.task = asyncio.create_task(install(u, version, files))
            return web.json_response(dict(ok=True, to=version))
        except ValueError as exc:
            return error(str(exc)[:140])
        except (KeyError, TypeError, AssertionError, OSError, TimeoutError, RuntimeError):
            return error("上传未完成，请确认文件完整并重试")
