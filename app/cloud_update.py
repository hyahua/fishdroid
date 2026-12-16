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
CHECK_INTERVAL = 6 * 3600
RETRY_INTERVAL = 30 * 60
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


class GitHubRelease:
    def __init__(self, token: str):
        self.headers = {"Authorization": f"Bearer {token}", "X-GitHub-Api-Version": "2022-11-28"}
        self.base = f"https://api.github.com/repos/{REPOSITORY}/releases"

    async def latest(self, session) -> dict:
        async with session.get(self.base + "/latest", headers=self.headers, allow_redirects=False) as resp:
            if resp.status != 200:
                raise ValueError(f"GitHub Release 查询失败（HTTP {resp.status}）")
            return json.loads(await self._read(resp, 1024 * 1024))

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

    async def asset(self, session, release: dict, name: str, limit: int) -> bytes:
        assets = [row["id"] for row in release["assets"] if row["name"] == name and row["state"] == "uploaded"]
        if len(assets) != 1 or type(assets[0]) is not int or assets[0] < 1:
            raise ValueError("Release 缺少唯一的更新附件")
        location = f"{self.base}/assets/{assets[0]}"
        headers = {**self.headers, "Accept": "application/octet-stream"}
        async with session.get(location, headers=headers, allow_redirects=False) as resp:
            if resp.status == 200:
                return await self._read(resp, limit)
            redirect = resp.headers.get("Location", "")
            if resp.status != 302 or not self.cdn_allowed(redirect):
                raise ValueError(f"GitHub 附件下载失败（HTTP {resp.status}）")
        async with session.get(redirect, allow_redirects=False) as resp:
            if resp.status != 200:
                raise ValueError(f"GitHub CDN 下载失败（HTTP {resp.status}）")
            return await self._read(resp, limit)


class CloudUpdater:
    def __init__(self, plugin, root: Path = ROOT):
        self.plugin = plugin
        self.root = root
        self.folder = root / "data" / "cloud-update"
        self.settings = self.folder / "settings.json"
        self.platform = "android" if os.getenv("FISH_CLOUD_ANDROID") else "pc"
        self.task = None
        self.worker = None
        self.state = "idle"
        self.detail = ""
        self.draining = False
        self.install_lock = asyncio.Lock()

    def token(self) -> str:
        return os.getenv("FISH_GITHUB_UPDATE_TOKEN", "") or read_json(self.settings).get("github_token", "")

    def status(self) -> dict:
        previous = read_json(self.folder / "result.json")
        return {"platform": self.platform, "enabled": bool(read_json(self.settings).get("enabled")),
                "configured": bool(self.token()), "state": self.state, "detail": self.detail,
                "current": self.plugin.VERSION, "last_result": previous}

    def save(self, enabled: bool, token: str | None) -> None:
        old = read_json(self.settings)
        if token is not None:
            old["github_token"] = token
        old["enabled"] = enabled
        self.folder.mkdir(parents=True, exist_ok=True)
        atomic_json(self.settings, old)
        if not enabled and self.task and not self.task.done() and self.state != "installing":
            self.task.cancel()

    def check(self, *, install: bool = False) -> bool:
        if self.task and not self.task.done():
            return False
        if getattr(self.plugin, "_restart_requested", False) or self.install_lock.locked():
            return False
        if not self.token():
            self.state, self.detail = "idle", "请先配置 GitHub 只读凭据"
            return False
        self.task = asyncio.create_task(self._update(install))
        return True

    async def periodic(self) -> None:
        last_check = None
        while True:
            wait = RETRY_INTERVAL if self.state in {"failed", "deferred"} else CHECK_INTERVAL
            due = last_check is None or time.monotonic() - last_check >= wait
            if due and self.status()["enabled"] and self.check(install=True):
                last_check = time.monotonic()
            await asyncio.sleep(10)

    async def close(self) -> None:
        for job in (self.worker, self.task):
            if job and job is not asyncio.current_task() and not job.done():
                job.cancel()
                await asyncio.gather(job, return_exceptions=True)

    async def _drain(self) -> bool:
        self.draining = True
        end = time.monotonic() + 600
        while time.monotonic() < end:
            states = [self.plugin._accounts.get(uin, {}) for uin in self.plugin._all_uins()]
            lock = getattr(self.plugin, "_global_send_lock", None)
            busy = self.plugin._bite_sending or (lock and lock.locked())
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
        self.state, self.detail = "checking", "正在检查 GitHub Releases"
        try:
            release_client = GitHubRelease(self.token())
            timeout = aiohttp.ClientTimeout(total=120, connect=15, sock_read=25)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                release = await release_client.latest(session)
                data = await release_client.asset(session, release, RELEASE_FILE, 32768)
                sig = await release_client.asset(session, release, RELEASE_SIGNATURE, 1024)
                await asyncio.to_thread(verify_signature, data, sig, android=self.platform == "android")
                spec = select_package(data, self.platform, self.plugin.VERSION, release["tag_name"],
                                      int(os.getenv("FISH_ANDROID_APP_CODE", "0")))
                if spec is None:
                    self.state, self.detail = "current", "当前已是最新版"
                    return
                if not install:
                    self.state, self.detail = "available", spec["version"]
                    return
                failed = read_json(self.folder / "result.json")
                if failed.get("state") == "failed" and failed.get("version") == spec["version"]:
                    self.state, self.detail = "deferred", "该版本曾回滚，请等待新版本或手动导入"
                    return
                self.state, self.detail = "downloading", spec["version"]
                package = await release_client.asset(session, release, spec["name"], spec["size"])
            if len(package) != spec["size"] or hashlib.sha256(package).hexdigest() != spec["sha256"]:
                raise ValueError("更新包 SHA-256 或大小不符")
            self.folder.mkdir(parents=True, exist_ok=True)
            self.state, self.detail = "waiting", "等待当前各账号收竿"
            if not await self._drain():
                self.state, self.detail = "deferred", "等待收竿超时，已恢复调度"
                return
            self.state, self.detail = "installing", spec["version"]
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
        except (aiohttp.ClientError, TimeoutError, ImportError, KeyError, OSError, TypeError, ValueError) as exc:
            # Do not log exceptions from the HTTP client, which can include signed CDN URLs.
            self.state = "failed"
            self.detail = str(exc) if isinstance(exc, ValueError) else f"更新未完成（{type(exc).__name__}）"
            logger.warning("[update] %s", self.detail)
        finally:
            self.draining = False
