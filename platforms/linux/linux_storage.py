"""Read-only Linux storage metrics. Cleanup policy stays in storage_maintenance."""
import math
import os
import shutil
import threading
import time

MIB = 1024 ** 2
_lock = threading.Lock()
_ttl = 300


def disk_metrics(data):
    """Report the data filesystem. Match df's Use% including reserved blocks."""
    try:
        total, used, free = shutil.disk_usage(data)
    except OSError:
        total = used = free = 0
    usable = used + free
    return {
        "total_mb": round(total / MIB, 1) if total else None,
        "used_mb": round(used / MIB, 1) if total else None,
        "free_mb": round(free / MIB, 1) if total else None,
        "disk_free_mb": round(free / MIB, 1) if total else None,
        "reserved_mb": round(max(0, total - usable) / MIB, 1) if total else None,
        "percent": math.ceil(100 * used / usable) if usable > 0 else None,
    }


def _size(root, skip=()):
    # The launcher symlinks known top-level directories into each version.
    # Follow those roots only. Never descend into nested symlinks.
    stack = [root]
    total = 0
    while stack:
        folder = stack.pop()
        try:
            with os.scandir(folder) as entries:
                for item in entries:
                    if folder == root and item.name in skip:
                        continue
                    try:
                        if item.is_dir(follow_symlinks=False):
                            stack.append(item.path)
                        elif item.is_file(follow_symlinks=False):
                            total += item.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


def directory_metrics(root):
    data = root / "data"
    snapshots = data / "snapshots"
    snap = 0 if snapshots.is_symlink() else _size(snapshots)
    # linux-releases holds multiple copies of app/web, including the active one.
    other = _size(data, ("linux-releases", "snapshots"))
    runtime = sum(_size(root / d) for d in ("app", "web", "venv", "qq", "anchor-runtime"))
    homes = root / "anchor-homes"
    media = sum(_size(p) for p in homes.glob("*/media")
                if not p.parent.is_symlink() and not p.is_symlink())
    return {
        "runtime_mb": round(runtime / MIB, 1),
        "data_mb": round((other + snap) / MIB, 1),
        "logs_mb": round(_size(root / "logs") / MIB, 1),
        "snapshots_mb": round(snap / MIB, 1),
        "protocol_media_mb": round(media / MIB, 1),
    }


def storage_status(plugin, scan=True):
    from .storage_maintenance import PACKAGE_ROOT, DATA_ROOT, _cfg, _as_int, _last_daily_path
    from .retention import qq_cache_usage

    # Full status and maintenance requests may arrive together. Never double-scan.
    with _lock:
        cached = getattr(plugin, "_linux_storage_cache", None)
        if not cached or time.monotonic() - cached[0] >= (5 if scan else _ttl):
            sizes = directory_metrics(PACKAGE_ROOT)
            sizes.update(qq_cache_usage(plugin=plugin, force=scan))
            cached = (time.monotonic(), sizes)
            plugin._linux_storage_cache = cached
    try:
        last_daily = _last_daily_path().read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        last_daily = ""
    return {
        **cached[1], **disk_metrics(DATA_ROOT), "ok": True,
        "limit_mb": _as_int(_cfg(plugin, "disk_cleanup_max_total_mb", 5120), 5120),
        "trigger_mb": _as_int(_cfg(plugin, "disk_cleanup_free_mb", 512), 512, 64),
        "enabled": bool(_cfg(plugin, "disk_cleanup_enable", True)),
        "keep_days": _as_int(_cfg(plugin, "disk_cleanup_keep_days", 7), 7, 1),
        "export_keep_days": _as_int(_cfg(plugin, "disk_cleanup_export_keep_days", 30), 30, 1),
        "last_cleanup_ts": float(getattr(plugin, "_last_storage_ts", 0) or 0),
        "last_daily": last_daily,
    }
