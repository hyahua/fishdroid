"""GitHub release verification and coordination around the active fishing cycle."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

import aiohttp

from .logutil import logger
from .state import PHASE_WAIT_BITE

ROOT = Path(__file__).resolve().parents[1]
PUBLIC_KEY = ROOT / "app" / "update-public.pub"
REPOSITORY = "hyahua/fishdroid"
MAX_PACKAGE = 80 * 1024 * 1024
CHECK_INTERVAL = 3600
RELEASE_FILE = "update.json"
RELEASE_SIGNATURE = "update.sig"
ANDROID_ENV = "fishdroid-v38"


def atomic_json(path: Path, value: dict) -> None:
    pending = path.with_suffix(".tmp")
    with os.fdopen(os.open(pending, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600), "w", encoding="utf-8") as out:
        json.dump(value, out, ensure_ascii=False)
    os.replace(pending, path)


def read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def version_tuple(value: str) -> tuple[int, int, int]:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5}", value):
        raise ValueError("无效的引擎版本")
    major, minor, patch = value.split(".")
    return int(major), int(minor), int(patch)


def verify_signature(data: bytes, signature: bytes, *, android: bool = False) -> None:
    raw = base64.b64decode(signature.strip(), validate=True)
    if android:
        # The existing Android rootfs provides OpenSSL, so no extra native wheel is needed.
        with TemporaryDirectory(prefix="fish-release-") as folder:
            sig = Path(folder) / "signature"
            sig.write_bytes(raw)
            proc = subprocess.run(
                ["openssl", "dgst", "-sha256", "-verify", str(PUBLIC_KEY), "-signature", str(sig)],
                input=data, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5,
            )
            if proc.returncode:
                raise ValueError("发布清单签名无效")
    else:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec

        key = serialization.load_pem_public_key(PUBLIC_KEY.read_bytes())
        try:
            key.verify(raw, data, ec.ECDSA(hashes.SHA256()))
        except InvalidSignature as exc:
            raise ValueError("发布清单签名无效") from exc


def select_package(data: bytes, platform: str, current: str, tag: str, android_api: int = 0) -> dict | None:
    manifest = json.loads(data)
    version = manifest["version"]
    target = version_tuple(version)
    if manifest["schema"] != 1 or tag != f"v{version}":
        raise ValueError("发布标签与签名清单不符")
    if target <= version_tuple(current):
        return None
    spec = manifest["assets"][platform]
    name = f"fish-meow-core-{version}.zip"
    if platform == "android":
        name = f"fishnew-hotfix-{version}-android-external.1.zip"
        if spec.get("environment") != ANDROID_ENV or not 1 <= spec["minAppVersionCode"] <= android_api:
            raise ValueError("热更包与当前安卓启动器不兼容")
    if (spec["name"] != name or not isinstance(spec["size"], int)
            or not 0 < spec["size"] <= MAX_PACKAGE or not re.fullmatch(r"[0-9a-f]{64}", spec["sha256"])):
        raise ValueError("更新包清单不完整")
    return {**spec, "version": version}


# Only public release assets go to this endpoint. Never send console cookies,
# access tokens, account IDs or private component requests to the mirror.
MIRROR = "https://8.136.124.223/"
MIRROR_CERT = bytes.fromhex("a3a34e269ff1e60529bfe41a647925b5b9a25f86b384b7abec071959573c324a")
MIRROR_ERRORS = (aiohttp.ClientError, TimeoutError, asyncio.TimeoutError,
                 OSError, KeyError, ValueError, TypeError, ImportError)


async def mirror_read(session, name, limit, progress=None, resume=None, sha=None):
    if not re.fullmatch(r"(?:update|linux|catalog)\.(?:json|sig)|(?:examples/plugins/)?[a-z0-9_.-]+\.zip", name):
        raise ValueError("无效的镜像文件名")
    partial = bytearray()
    if resume and resume.is_file() and not resume.is_symlink() and 0 < resume.stat().st_size < limit:
        partial.extend(resume.read_bytes())
    headers = {"Range": f"bytes={len(partial)}-"} if partial else {}
    timeout = aiohttp.ClientTimeout(total=90 if sha else 6, connect=3, sock_read=10)
    try:
        async with session.get(MIRROR + name, ssl=aiohttp.Fingerprint(MIRROR_CERT),
                               allow_redirects=False, timeout=timeout, headers=headers) as response:
            if response.status == 200:
                partial.clear()
            elif (response.status != 206 or not partial or
                  response.headers.get("Content-Range") != f"bytes {len(partial)}-{limit-1}/{limit}"):
                raise ConnectionError("镜像暂不可用")
            if progress is not None:
                progress.update(received=len(partial), total=limit if sha else response.content_length or 0)
            async for chunk in response.content.iter_chunked(65536):
                if len(partial) + len(chunk) > limit:
                    raise ValueError("镜像附件过大")
                partial.extend(chunk)
                if progress is not None:
                    progress["received"] = len(partial)
    except (aiohttp.ClientError, OSError, asyncio.TimeoutError):
        if resume and 0 < len(partial) < limit:
            tmp = resume.with_suffix(".tmp")
            tmp.write_bytes(partial)
            tmp.replace(resume)
        raise
    if sha and (len(partial) != limit or hashlib.sha256(partial).hexdigest() != sha):
        if resume:
            resume.unlink(missing_ok=True)
        raise ValueError("镜像附件校验失败")
    return bytes(partial)


async def signed_mirror(session, name, android):
    data = await mirror_read(session, name, 524288 if name == "catalog.json" else 32768)
    sig = await mirror_read(session, name[:-5] + ".sig", 1024)
    await asyncio.to_thread(verify_signature, data, sig, android=android)
    return data, sig


class GitHubRelease:
    base = f"https://github.com/{REPOSITORY}/releases"

    api = f"https://api.github.com/repos/{REPOSITORY}/releases"

    async def _metadata(self, session, suffix):
        async with session.get(self.api + suffix, allow_redirects=False) as resp:
            if resp.status != 200:
                raise ConnectionError(f"GitHub API 返回 HTTP {resp.status}")
            return json.loads(await self._read(resp, 1024*1024))

    async def latest(self, session) -> dict:
        for attempt in range(3):
            try:
                if attempt == 1:
                    release = await self._metadata(session, "/latest")
                    tag = release["tag_name"]
                    if not isinstance(tag, str) or not tag.startswith("v"):
                        raise ValueError("无效的发布标签")
                    version_tuple(tag[1:])
                    return {"tag_name": tag}
                return await self._latest(session)
            except (aiohttp.ClientError, TimeoutError, OSError, KeyError, json.JSONDecodeError):
                if attempt == 2:
                    raise
                await asyncio.sleep(attempt+1)

    async def _latest(self, session) -> dict:
        # The public release link works independently of the REST API quota.
        async with session.get(self.base + "/latest", allow_redirects=False) as resp:
            prefix = self.base + "/tag/v"
            location = resp.headers.get("Location", "")
            if resp.status == 302 and not location.startswith(prefix):
                raise ValueError("无效的更新跳转 HTTP 302")
            if resp.status != 302:
                raise ConnectionError(f"GitHub Release 查询失败（HTTP {resp.status}）")
            version = location[len(prefix):]
            if not re.fullmatch(r"[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5}", version):
                raise ValueError("无效的更新版本")
            return {"tag_name": "v" + version}

    @staticmethod
    async def _read(resp, limit: int) -> bytes:
        result = bytearray()
        async for chunk in resp.content.iter_chunked(65536):
            result.extend(chunk)
            if len(result) > limit:
                raise ValueError("更新下载超出签名或响应大小")
        return bytes(result)

    @staticmethod
    def cdn_allowed(url: str) -> bool:
        parsed = urlsplit(url)
        return (parsed.scheme == "https" and not parsed.username and not parsed.password
                and parsed.port in (None, 443) and parsed.hostname in {
                    "release-assets.githubusercontent.com", "objects.githubusercontent.com",
                    "github-releases.githubusercontent.com",
                })

    async def asset(self, session, release: dict, name: str, limit: int, resume: Path | None = None) -> bytes:
        tag = release["tag_name"]
        if not tag.startswith("v") or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name):
            raise ValueError("无效的更新地址")
        version_tuple(tag[1:])
        partial = bytearray()
        if resume and resume.is_file() and not resume.is_symlink() and 0 < resume.stat().st_size < limit:
            partial.extend(resume.read_bytes())
        progress = getattr(self, "progress", None) if name.endswith(".zip") else None
        for attempt in range(3):
            if progress is not None:
                progress.update(received=len(partial), total=limit, attempt=attempt+1)
            location = f"{self.base}/download/{tag}/{name}"
            options = {}
            try:
                if attempt == 1:
                    meta = await self._metadata(session, "/tags/" + tag)
                    aid = next((a.get("id") for a in meta["assets"] if a.get("name") == name), None)
                    if type(aid) is not int or meta["tag_name"] != tag:
                        raise ConnectionError("发布附件尚未同步")
                    location = f"{self.api}/assets/{aid}"
                    options["headers"] = {"Accept": "application/octet-stream"}
                if partial:
                    options.setdefault("headers", {})["Range"] = f"bytes={len(partial)}-"
                for hop in range(2):
                    async with session.get(location, allow_redirects=False, **options) as resp:
                        if resp.status == 302 and hop == 0:
                            location = resp.headers.get("Location", "")
                            if not self.cdn_allowed(location):
                                raise ValueError("非法附件跳转")
                            options = {"headers":{"Range":f"bytes={len(partial)}-"}} if partial else {}
                            continue
                        if resp.status == 206 and partial:
                            match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", resp.headers.get("Content-Range", ""))
                            if not match or int(match[1]) != len(partial) or int(match[3]) != limit:
                                partial.clear()
                                raise ConnectionError("下载范围不一致")
                        elif resp.status == 200:
                            partial.clear()
                        else:
                            if resp.status == 416:
                                partial.clear()
                            raise ConnectionError(f"附件下载 HTTP {resp.status}")
                        if progress is not None:
                            progress["received"] = len(partial)
                        async for chunk in resp.content.iter_chunked(65536):
                            if len(partial) + len(chunk) > limit:
                                raise ValueError("更新下载超出签名大小")
                            partial.extend(chunk)
                            if progress is not None:
                                progress["received"] = len(partial)
                        if name.endswith(".zip") and len(partial) != limit:
                            raise ConnectionError("下载不完整")
                        return bytes(partial)
            except (aiohttp.ClientError, TimeoutError, OSError, KeyError, json.JSONDecodeError):
                if attempt == 2:
                    if resume and 0 < len(partial) < limit:
                        temp = resume.with_suffix(".tmp")
                        temp.write_bytes(partial)
                        temp.replace(resume)
                    raise
                if not name.endswith(".zip"):
                    partial.clear()
                await asyncio.sleep(attempt + 1)


def backup_settings(root, folder, version):
    """One local pre-install snapshot. Never copied into release packages."""
    import zipfile
    dest = folder / "settings-before.zip"
    temp = dest.with_suffix(".tmp")
    with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED) as out:
        out.writestr("target.txt", version)
        for directory in ("config", "data"):
            for path in (root / directory).glob("*.json"):
                if path.is_symlink() or not path.is_file():
                    continue
                if directory == "data" and "policy" not in path.name:
                    continue
                out.write(path, path.relative_to(root).as_posix())
    temp.replace(dest)


class CloudUpdater:
    def __init__(self, plugin, root: Path = ROOT):
        self.plugin = plugin
        self.root = root
        self.folder = root / "data" / "cloud-update"
        self.platform = "android" if os.getenv("FISH_CLOUD_ANDROID") else "pc"
        self.task = None
        self.offer = None
        self.progress = {}
        self.state = "idle"
        self.detail = ""
        self.draining = False
        self.install_lock = asyncio.Lock()

    def status(self):
        return {"target":(self.offer or {}).get("version",""),"progress":dict(self.progress),"platform":self.platform,"current":self.plugin.VERSION,"state":self.state,
                "detail":self.detail,"last_result":read_json(self.folder / "result.json")}

    async def close(self) -> None:
        for job in (self.task,):
            if job and job is not asyncio.current_task() and not job.done():
                job.cancel()
                await asyncio.gather(job, return_exceptions=True)

    async def _drain(self) -> bool:
        self.draining = True
        end = time.monotonic() + 600
        while time.monotonic() < end:
            states = [self.plugin._accounts.get(uin, {}) for uin in self.plugin._all_uins()]
            lock = getattr(self.plugin, "_global_send_lock", None)
            busy = (self.plugin._bite_sending or (lock and lock.locked())
                    or getattr(self.plugin, "_receipts", {}) or getattr(self.plugin, "_using", set())
                    or getattr(self.plugin, "_rare_tasks", set())
                    or getattr(self.plugin, "_wave_checks", {})
                    or any(lane.waiting for lane in getattr(self.plugin, "_lanes", {}).values())
                    or any(time.monotonic()-v["started"] < 60 for v in
                           getattr(self.plugin, "_charm_requests", {}).values()))
            if not busy and not any(
                state.get("phase") == PHASE_WAIT_BITE or state.get("giant_wave_cleanse_inflight")
                or state.get("harvest_bag_pending") or state.get("refresh_stage")
                or (state.get("shade_hold") or {}).get("until", 0) > time.time()
                or time.time() - max(state.get("last_reel_ts") or 0, state.get("last_cast_ts") or 0) < 5
                for state in states
            ):
                return True
            await asyncio.sleep(1)
        return False

    async def _update(self, install: bool) -> None:
        self.progress = {}
        self.state, self.detail = "checking", "正在检查更新"
        try:
            release_client = GitHubRelease()
            timeout = aiohttp.ClientTimeout(total=120, connect=15, sock_read=25)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                api = int(os.getenv("FISH_ANDROID_APP_CODE", "0"))
                try:
                    data, sig = await signed_mirror(session, RELEASE_FILE, self.platform == "android")
                    tag = ("linux-v" if self.platform == "linux" else "v") + json.loads(data)["version"]
                    release = {"tag_name": tag}
                    spec = select_package(data, self.platform, self.plugin.VERSION, tag, api)
                    if install and spec != self.offer:
                        raise ValueError("镜像版本已变化")
                    mirrored = True
                except MIRROR_ERRORS:
                    mirrored = False
                    self.detail = "正在通过 GitHub 检查更新"
                    release = await release_client.latest(session)
                    data = await release_client.asset(session, release, RELEASE_FILE, 32768)
                    sig = await release_client.asset(session, release, RELEASE_SIGNATURE, 1024)
                    await asyncio.to_thread(verify_signature, data, sig, android=self.platform == "android")
                    spec = select_package(data, self.platform, self.plugin.VERSION, release["tag_name"], api)
                if spec is None:
                    self.state, self.detail = "current", "当前已是最新版"
                    return
                if install and spec != self.offer:
                    raise ValueError("发布内容已变化，请重新检测并确认")
                if not install:
                    self.offer = spec
                    self.state, self.detail = "available", spec["version"]
                    return
                failed = read_json(self.folder / "result.json")
                if failed.get("state") == "failed" and failed.get("version") == spec["version"]:
                    self.state, self.detail = "deferred", "该版本曾回滚，请等待新版本或手动导入"
                    return
                self.progress = dict(received=0, total=spec["size"], attempt=1)
                release_client.progress = self.progress
                self.state, self.detail = "downloading", spec["version"]
                self.folder.mkdir(parents=True, exist_ok=True)
                resume = self.folder / (self.platform + "-" + spec["sha256"] + ".part")
                for old in self.folder.glob(self.platform + "-*.part"):
                    if old != resume and re.fullmatch(self.platform + r"-[a-f0-9]{64}\.part", old.name):
                        old.unlink(missing_ok=True)
                if mirrored:
                    try:
                        package = await mirror_read(session, spec["name"], spec["size"], self.progress,
                                                    resume, spec["sha256"])
                    except MIRROR_ERRORS:
                        mirrored = False
                if not mirrored:
                    package = await release_client.asset(session, release, spec["name"], spec["size"], resume)
                resume.unlink(missing_ok=True)
            self.state = "verifying"
            if len(package) != spec["size"] or hashlib.sha256(package).hexdigest() != spec["sha256"]:
                raise ValueError("更新包 SHA-256 或大小不符")
            self.folder.mkdir(parents=True, exist_ok=True)
            self.state, self.detail = "waiting", "等待当前各账号收竿"
            if not await self._drain():
                self.state, self.detail = "deferred", "等待收竿超时，已恢复调度"
                return
            self.state, self.detail = "installing", spec["version"]
            await asyncio.to_thread(backup_settings, self.root, self.folder, spec["version"])
            archive = self.folder / f"{self.platform}.zip"
            archive.write_bytes(package)
            if self.platform == "pc":
                from .cloud_install import start_update

                if not start_update(self.plugin, self.root, self.folder, spec):
                    raise ValueError("无法启动 PC 更新助手")
                # The helper owns the drain from now until the old process exits.
                await asyncio.sleep(40)
                raise ValueError("PC 更新助手未完成交接")
            request = self.folder / "android-ready.json"
            atomic_json(request, spec)
            try:
                for _ in range(45):
                    if not request.is_file():
                        # The running Android launcher has claimed the package.
                        await asyncio.sleep(40)
                        raise ValueError("安卓启动器未完成交接")
                    await asyncio.sleep(1)
                raise ValueError("安卓启动器未接收更新")
            finally:
                request.unlink(missing_ok=True)
        except (aiohttp.ClientError, TimeoutError, ImportError, KeyError, OSError, TypeError, ValueError, AttributeError) as exc:
            # Do not log exceptions from the HTTP client, which can include signed CDN URLs.
            self.state = "failed"
            self.detail = str(exc) if isinstance(exc, ValueError) else f"更新未完成（{type(exc).__name__}）"
            logger.warning("[update] %s", self.detail)
        finally:
            self.draining = False
