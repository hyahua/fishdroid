"""Device-wide OCR presets. Preserve manual values separately from the managed limits."""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

MODES = ("recommended", "extreme", "stable", "auto")
MB = 1024 ** 2


def _number(path):
    try:
        return int(path.read_text().strip())
    except (OSError, ValueError):
        return None


def _limits(cpu, total, free, root=Path("/sys/fs/cgroup")):
    """Respect parent quotas as well as a container's own limit."""
    try:
        entries = Path("/proc/self/cgroup").read_text().splitlines()
    except OSError:
        entries = []
    paths = {root, root / "memory", root / "cpu"}
    for entry in entries:
        _, _, rest = entry.partition(":")
        controllers, _, rel = rest.partition(":")
        if ".." in Path(rel).parts:
            continue
        for controller in controllers.split(","):
            if controller not in ("", "cpu", "memory"):
                continue
            base = root / controller
            path = base / rel.lstrip("/")
            while path != base and base in path.parents:
                paths.add(path)
                path = path.parent
    for path in paths:
        try:
            quota, period = map(int, (path / "cpu.max").read_text().split())
        except (ValueError, OSError):
            quota = _number(path / "cpu.cfs_quota_us")
            period = _number(path / "cpu.cfs_period_us")
        if quota and quota > 0 and period and period > 0:
            cpu = min(cpu, max(1, quota // period))
        for name, used in (("memory.max", "memory.current"),
                           ("memory.limit_in_bytes", "memory.usage_in_bytes")):
            cap = _number(path / name)
            if cap and 0 < cap < 2**60:
                total = min(total or cap // MB, cap // MB)
                current = _number(path / used)
                if current is not None:
                    free = min(free, max(0, (cap - current) // MB))
    return cpu, total, free


def probe():
    cpu = os.cpu_count() or 1
    total = free = 0
    if sys.platform == "win32":
        import ctypes
        kind = "Windows"
        kernel = ctypes.windll.kernel32
        mask, system = ctypes.c_size_t(), ctypes.c_size_t()
        try:
            if kernel.GetProcessAffinityMask(ctypes.c_void_p(-1), ctypes.byref(mask), ctypes.byref(system)):
                cpu = min(cpu, bin(mask.value).count("1") or 1)
        except OSError:
            pass
        info = (ctypes.c_uint64 * 8)()
        info[0] = ctypes.sizeof(info)
        if kernel.GlobalMemoryStatusEx(ctypes.byref(info)):
            total, free = info[1] // MB, info[2] // MB
    else:
        android = os.getenv("FISH_CLOUD_ANDROID") or os.getenv("FISH_ANDROID_APP_CODE") or sys.platform == "android"
        kind = "Android" if android else "Linux"
        try:
            cpu = min(cpu, len(os.sched_getaffinity(0)) or 1)
        except (AttributeError, OSError):
            pass
        try:
            mem = {s.split(":")[0]: int(s.split()[1]) // 1024
                   for s in Path("/proc/meminfo").read_text().splitlines()
                   if s.startswith(("MemTotal:", "MemAvailable:", "MemFree:"))}
            total = mem.get("MemTotal", 0)
            free = mem.get("MemAvailable", mem.get("MemFree", 0))
        except (OSError, ValueError, IndexError):
            pass
        cpu, total, free = _limits(cpu, total, free)
    return dict(platform=kind, cpu=cpu, total=total, free=free)


def plans(platform, cpu, total, **_):
    # Keep a core available for message handling on typical multi-core devices.
    mobile = platform == "Android"
    low = cpu <= 2 or total < (4096 if mobile else 3072)
    recommended = extreme = (1, 1)
    if not low:
        recommended = (1, 2) if cpu >= 4 else (1, 1)
        if cpu >= 6 and total >= (8192 if mobile else 6144):
            recommended = (2, 2)
        max_jobs = 2 if platform != "Windows" or total < 12288 else 3
        jobs = min(max_jobs, cpu // 2) if total >= 4096 else 1
        extreme = (jobs, min(2 if mobile else 4, cpu // jobs))
    auto = (extreme[0], recommended[1])
    return {key: dict(parallel=p, threads=t) for key, (p, t) in
            zip(MODES, (recommended, extreme, (1, 1), auto))}


def _ticks():
    try:
        if sys.platform == "win32":
            import ctypes
            values = [ctypes.c_uint64() for _ in range(3)]
            if ctypes.windll.kernel32.GetSystemTimes(*(ctypes.byref(v) for v in values)):
                idle, kernel, user = (v.value for v in values)
                return idle, kernel + user
        else:
            with open("/proc/stat") as f:
                v = list(map(int, f.readline().split()[1:9]))
            return v[3] + v[4], sum(v)
    except (OSError, ValueError, IndexError, AttributeError):
        pass
    return None


class Pressure:
    """Sample only on admission, no polling thread. Require headroom before scaling up."""
    def __init__(self):
        self.next_check = 0
        self.low = True
        self.last = _ticks()

    def limit(self, maximum):
        now = time.monotonic()
        if now >= self.next_check:
            self.next_check = now + 2
            ticks = _ticks()
            busy = 0
            if ticks and self.last and ticks[1] > self.last[1]:
                busy = 1 - (ticks[0] - self.last[0]) / (ticks[1] - self.last[1])
            self.last = ticks
            device = probe()
            free = device["free"]
            threshold = 384 + 256 * maximum
            if free < threshold or busy >= .90:
                self.low = True
            elif free >= threshold + 256 and busy <= .75:
                self.low = False
        return 1 if self.low else maximum


def revision(plugin):
    entries = getattr(getattr(plugin, "plugins", None), "entries", {})
    report = entries.get("fish_report", {}).get("version", "")
    return f"{plugin.VERSION}/{report}"


def configure(plugin, device=None):
    from .. import ocr
    mode = plugin._get("ocr_profile", "")
    if mode in MODES:
        policy = plans(**(device or probe()))[mode]
    else:
        policy = dict(parallel=int(plugin._get("ocr_parallel", 2) or 2),
                      threads=int(plugin._get("ocr_threads", 2)))
    if policy["threads"] == 1 and plugin._get("cloud_mode", False):
        ocr.limit_native_threads()
    ocr.configure_profile(**policy, automatic=mode == "auto", managed=mode in MODES)


async def endpoint(plugin, request):
    from aiohttp import web
    from ..webui.common import _check_token
    from .. import ocr
    if not _check_token(plugin, request):
        raise web.HTTPForbidden()
    device = probe()
    if request.method == "POST":
        origin = request.headers.get("Origin")
        if origin and origin != f"{request.scheme}://{request.host}":
            raise web.HTTPForbidden()
        if request.content_type != "application/json":
            raise web.HTTPUnsupportedMediaType()
        try:
            body = await request.json()
        except ValueError:
            raise web.HTTPBadRequest(text="配置格式错误")
        if not isinstance(body, dict) or body.get("mode") not in (*MODES, "keep", "manual"):
            raise web.HTTPBadRequest(text="请选择 OCR 档位")
        if body.get("revision") != revision(plugin):
            raise web.HTTPConflict(text="版本已变更，请刷新后重试")
        changes = {"ocr_prompt_seen": revision(plugin)}
        if body["mode"] != "keep":
            changes["ocr_profile"] = "" if body["mode"] == "manual" else body["mode"]
        config = plugin.conf
        old = dict(config)
        config.update(changes)
        try:
            config.save_config()
        except Exception:
            config.clear()
            config.update(old)
            raise web.HTTPInternalServerError(text="保存失败，请检查磁盘空间和权限")
        if body["mode"] != "keep":
            configure(plugin, device)
    return web.json_response(dict(device=device, plans=plans(**device),
        revision=revision(plugin), prompt=plugin._get("ocr_prompt_seen", "") != revision(plugin),
        mode=plugin._get("ocr_profile", ""), parallel=ocr.concurrency(),
        threads=ocr._OCR_THREADS, pending=ocr._pending_profile is not None),
        headers={"Cache-Control": "no-store"})
