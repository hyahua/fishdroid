"""Android 端每日空间维护：只清生成物，不碰配置/献祭/收益数据。

清理对象：
- `/fishdroid/logs/*.log`：超过阈值直接 truncate（运行中的 tee/Electron 仍持有 fd，
  rename 会让写入继续落到旧 inode，所以这里只截断）。
- `fish-new/data/images`：7 天前的回执图。
- `fish-new/data/exports/fishing_*`：30 天前的导出；`ocr/` 仍由 ocr_history_keep 管。
- `*.bak-*`：7 天前且同类只留最新一份。
- 每日把 offerings.jsonl / offering_daily.json / fishing_daily.json 打包到
  `data/exports/data-export-YYYYMMDD.zip`，原文件不删。

永不删除：config、state.json、offerings.jsonl、offering_daily.json、
fishing_daily.json、webui-passwd、hotfix.json、外部客户端会话。
"""
from __future__ import annotations

import asyncio
import os
import shutil
import time
import zipfile
from datetime import date
from pathlib import Path
from typing import Any

from .logutil import diag, logger
from .state import DATA_ROOT, ROOT as PACKAGE_ROOT

FISHDROID_ROOT = PACKAGE_ROOT.parent / "fishdroid"
FISHDROID_LOGS = FISHDROID_ROOT / "logs"
LOG_ROOT = PACKAGE_ROOT / "logs"
IMAGE_ROOT = DATA_ROOT / "images"
EXPORT_ROOT = DATA_ROOT / "exports"
ARCHIVE_ROOT = EXPORT_ROOT
MB = 1024 * 1024


def _cfg(plugin: Any, key: str, default: Any) -> Any:
    try:
        return plugin._get(key, default)
    except Exception:  # noqa: BLE001
        return default


def _as_int(value: Any, default: int, minimum: int = 0) -> int:
    try:
        return max(minimum, int(value))
    except (TypeError, ValueError):
        return default


def _free_mb() -> int:
    try:
        return int(shutil.disk_usage(DATA_ROOT).free) // MB
    except OSError:
        return 0


def _last_daily_path() -> Path:
    return DATA_ROOT / ".last_cleanup"


def _today() -> str:
    return date.today().isoformat()


def _daily_due() -> bool:
    if not DATA_ROOT.is_dir():
        return True
    try:
        return _last_daily_path().read_text(encoding="utf-8").strip() != _today()
    except OSError:
        return True


def _mark_daily() -> None:
    try:
        DATA_ROOT.mkdir(parents=True, exist_ok=True)
        tmp = _last_daily_path().with_suffix(".tmp")
        tmp.write_text(_today() + "\n", encoding="utf-8")
        tmp.replace(_last_daily_path())
    except OSError:
        pass


def _delete(path: Path, stats: dict[str, Any], dry_run: bool) -> None:
    try:
        size = path.stat().st_size
    except OSError:
        return
    stats["candidates"].append({"path": str(path), "size_mb": round(size / MB, 2)})
    stats["candidate_bytes"] += size
    if dry_run:
        return
    try:
        path.unlink()
        stats["deleted"] += 1
        stats["freed_bytes"] += size
    except OSError as exc:
        logger.warning(f"[维护] 删除失败 {path}: {exc}")


def _truncate(path: Path, stats: dict[str, Any], dry_run: bool) -> None:
    try:
        size = path.stat().st_size
    except OSError:
        return
    if size <= 0:
        return
    stats["candidates"].append({"path": str(path), "size_mb": round(size / MB, 2)})
    stats["candidate_bytes"] += size
    if dry_run:
        return
    try:
        os.truncate(path, 0)
        stats["truncated"] += 1
        stats["freed_bytes"] += size
    except OSError as exc:
        logger.warning(f"[维护] 截断失败 {path}: {exc}")


def _clean_logs(stats: dict[str, Any], dry_run: bool, max_mb: int) -> None:
    limit = max_mb * MB
    for folder in (FISHDROID_LOGS, LOG_ROOT):
        if not folder.is_dir():
            continue
        for p in folder.glob("*.log"):
            try:
                if p.is_file() and p.stat().st_size > limit:
                    _truncate(p, stats, dry_run)
            except OSError:
                continue
        # backend.log.1..5 由 logutil 自己轮转；只清 7 天前的旧轮转。
        for p in folder.glob("backend.log.*"):
            try:
                if p.is_file() and time.time() - p.stat().st_mtime > 7 * 86400:
                    _delete(p, stats, dry_run)
            except OSError:
                continue


def _clean_images(stats: dict[str, Any], dry_run: bool, keep_days: int) -> None:
    if not IMAGE_ROOT.is_dir():
        return
    cutoff = time.time() - keep_days * 86400
    for p in IMAGE_ROOT.iterdir():
        try:
            if p.is_file() and p.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"} \
                    and p.stat().st_mtime < cutoff:
                _delete(p, stats, dry_run)
        except OSError:
            continue


def _clean_exports(stats: dict[str, Any], dry_run: bool, keep_days: int) -> None:
    if not EXPORT_ROOT.is_dir():
        return
    cutoff = time.time() - keep_days * 86400
    for p in EXPORT_ROOT.iterdir():
        try:
            if p.is_file() and p.name.startswith("fishing_") \
                    and p.suffix.lower() in {".log", ".zip"} \
                    and p.stat().st_mtime < cutoff:
                _delete(p, stats, dry_run)
        except OSError:
            continue


def _clean_baks(stats: dict[str, Any], dry_run: bool, keep_days: int) -> None:
    cutoff = time.time() - keep_days * 86400
    newest: dict[str, float] = {}
    candidates: list[Path] = []
    for folder in (PACKAGE_ROOT / "config", PACKAGE_ROOT / "data"):
        if not folder.is_dir():
            continue
        for p in folder.rglob("*.bak-*"):
            try:
                if not p.is_file():
                    continue
                base = p.name.split(".bak-", 1)[0]
                mtime = p.stat().st_mtime
                newest[base] = max(newest.get(base, 0), mtime)
                candidates.append(p)
            except OSError:
                continue
    for p in candidates:
        try:
            base = p.name.split(".bak-", 1)[0]
            if p.stat().st_mtime < cutoff and newest.get(base, 0) != p.stat().st_mtime:
                _delete(p, stats, dry_run)
        except OSError:
            continue


def _archive_data(stats: dict[str, Any], dry_run: bool, keep_days: int) -> None:
    out = ARCHIVE_ROOT / f"data-export-{_today()}.zip"
    if out.exists():
        return
    files = [
        DATA_ROOT / "offerings.jsonl",
        DATA_ROOT / "offering_daily.json",
        DATA_ROOT / "fishing_daily.json",
    ]
    existing = [p for p in files if p.is_file()]
    if not existing:
        return
    stats["candidates"].append({"path": str(out), "size_mb": 0})
    if dry_run:
        return
    try:
        ARCHIVE_ROOT.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".tmp")
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
            for p in existing:
                zf.write(p, p.name)
        tmp.replace(out)
        stats["archived"] = stats.get("archived", 0) + 1
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[维护] 数据归档失败: {type(exc).__name__}: {exc}")
        return
    cutoff = time.time() - keep_days * 86400
    for p in ARCHIVE_ROOT.glob("data-export-*.zip"):
        try:
            if p != out and p.stat().st_mtime < cutoff:
                _delete(p, stats, dry_run)
        except OSError:
            continue


def _tree_mb(root: Path) -> int:
    """统计目录占用（MB）；大目录每天只算一次，不在每个 tick 扫。"""
    total = 0
    try:
        stack = [root]
        while stack:
            cur = stack.pop()
            with os.scandir(cur) as it:
                for entry in it:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
    except OSError:
        return 0
    return total // MB


_USED_CACHE: tuple[float, int] = (0.0, 0)


def _total_used_mb(force: bool = False) -> int:
    """App 私有目录总占用：proot rootfs 全量（跳过 /proc /sys /dev /tmp）。

    Android 上 Python 运行在 proot 内，`/` 就是 App 的 rootfs；Windows 开发机
    没有这个结构，退化为统计 fish-new/fishdroid 与 /opt/QQ。
    30 秒缓存：/api/status 每 2.5 秒轮询，不能每次都全盘扫描。
    """
    global _USED_CACHE
    now = time.time()
    cached_at, cached = _USED_CACHE
    if cached and not force and now - cached_at < 30:
        return cached
    root = Path("/")
    if root.joinpath("fish-new").is_dir():
        skip = {"/proc", "/sys", "/dev", "/tmp", "/run"}
        total = 0
        stack = [root]
        while stack:
            cur = stack.pop()
            if str(cur) in skip:
                continue
            try:
                with os.scandir(cur) as it:
                    for entry in it:
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                stack.append(Path(entry.path))
                            elif entry.is_file(follow_symlinks=False):
                                total += entry.stat(follow_symlinks=False).st_size
                        except OSError:
                            continue
            except OSError:
                continue
        return total // MB
    seen: set[Path] = set()
    total = 0
    for root in (PACKAGE_ROOT, FISHDROID_ROOT, Path("/opt/QQ")):
        try:
            key = root.resolve()
        except OSError:
            key = root
        if key in seen or not root.is_dir():
            continue
        seen.add(key)
        total += _tree_mb(root)
    return total


def run_cleanup(plugin: Any, dry_run: bool = False, force: bool = False) -> dict[str, Any]:
    enabled = bool(_cfg(plugin, "disk_cleanup_enable", True))
    stats: dict[str, Any] = {
        "dry_run": dry_run, "enabled": enabled, "force": force,
        "deleted": 0, "truncated": 0, "archived": 0,
        "freed_bytes": 0, "candidate_bytes": 0, "candidates": [],
    }
    if not enabled:
        stats["skipped"] = "disabled"
        return stats
    free_mb = _free_mb()
    trigger_mb = _as_int(_cfg(plugin, "disk_cleanup_free_mb", 512), 512, 64)
    max_total_mb = _as_int(_cfg(plugin, "disk_cleanup_max_total_mb", 5120), 5120, 0)
    used_mb = _total_used_mb()
    over_limit = bool(max_total_mb and used_mb >= max_total_mb)
    stats.update({"free_mb": free_mb, "used_mb": used_mb,
                  "limit_mb": max_total_mb, "over_limit": over_limit})
    if not force and free_mb >= trigger_mb and not over_limit:
        stats["skipped"] = "free_above_trigger"
        return stats

    keep_days = _as_int(_cfg(plugin, "disk_cleanup_keep_days", 7), 7, 1)
    log_max_mb = _as_int(_cfg(plugin, "disk_cleanup_log_max_mb", 16), 16, 1)
    export_keep = _as_int(_cfg(plugin, "disk_cleanup_export_keep_days", 30), 30, 1)
    archive_keep = _as_int(_cfg(plugin, "disk_cleanup_archive_keep_days", 30), 30, 1)
    archive_enable = bool(_cfg(plugin, "disk_cleanup_archive_enable", True))

    diag("storage.cleanup.start", "INFO", dry_run=dry_run, force=force,
         free_mb=free_mb, trigger_mb=trigger_mb,
         used_mb=used_mb, limit_mb=max_total_mb, over_limit=over_limit)
    for fn, args in (
        (_clean_logs, (log_max_mb,)),
        (_clean_images, (keep_days,)),
        (_clean_exports, (export_keep,)),
        (_clean_baks, (keep_days,)),
    ):
        try:
            fn(stats, dry_run, *args)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[维护] {fn.__name__} 失败: {type(exc).__name__}: {exc}")
    if archive_enable and (force or dry_run):
        try:
            _archive_data(stats, dry_run, archive_keep)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[维护] 归档失败: {type(exc).__name__}: {exc}")

    stats["used_mb_after"] = _total_used_mb()
    stats["free_mb_after"] = _free_mb()
    stats["freed_mb"] = round(stats["freed_bytes"] / MB, 2)
    stats["candidate_mb"] = round(stats["candidate_bytes"] / MB, 2)
    if max_total_mb and stats["used_mb_after"] >= max_total_mb:
        logger.warning(
            f"[维护] App 总占用 {stats['used_mb_after']}MB ≥ 上限 {max_total_mb}MB，"
            "安全清理后仍超限（未删除配置/献祭/收益/QQ 登录态）"
        )
    diag("storage.cleanup", "INFO", dry_run=dry_run, force=force,
         deleted=stats["deleted"], truncated=stats["truncated"],
         archived=stats["archived"], freed_mb=stats["freed_mb"],
         used_mb=stats.get("used_mb_after"), limit_mb=max_total_mb,
         candidates=len(stats["candidates"]))
    return stats


async def maybe_cleanup(plugin: Any) -> None:
    """调度循环调用：每天 00:05 强制一次；空间不足时按间隔补跑。"""
    if not bool(_cfg(plugin, "disk_cleanup_enable", True)):
        return
    now = time.time()
    daily = _daily_due()
    last_check = float(getattr(plugin, "_last_storage_check", 0.0) or 0.0)
    interval = _as_int(_cfg(plugin, "disk_cleanup_interval_minutes", 10), 10, 1) * 60
    if not daily and last_check and now - last_check < interval:
        return
    plugin._last_storage_check = now
    if getattr(plugin, "_storage_busy", False):
        return
    plugin._storage_busy = True
    try:
        stats = await asyncio.to_thread(run_cleanup, plugin, False, daily)
        if daily and not stats.get("skipped"):
            _mark_daily()
        plugin._last_storage_ts = time.time()
    finally:
        plugin._storage_busy = False


def storage_status(plugin: Any, scan: bool = True) -> dict[str, Any]:
    if not scan:
        cached = getattr(plugin, "_last_storage_status", None)
        if isinstance(cached, dict):
            return dict(cached)
        limit = _as_int(_cfg(plugin, "disk_cleanup_max_total_mb", 5120), 5120, 0)
        return {"ok": True, "used_mb": 0, "total_mb": limit, "limit_mb": limit,
                "free_mb": limit, "percent": 0.0, "enabled": bool(_cfg(plugin, "disk_cleanup_enable", True)),
                "keep_days": _as_int(_cfg(plugin, "disk_cleanup_keep_days", 7), 7, 1)}
    free = _free_mb()
    used = _total_used_mb()
    limit = _as_int(_cfg(plugin, "disk_cleanup_max_total_mb", 5120), 5120, 0)
    extra: dict[str, Any] = {}
    try:
        from .retention import storage_usage
        extra = storage_usage(plugin=plugin)
    except Exception:  # noqa: BLE001
        extra = {}
    result = {
        "ok": True,
        "free_mb": max(limit - used, 0) if limit else free,
        "disk_free_mb": free,
        "used_mb": used,
        "total_mb": limit if limit else extra.get("total_mb", used + free),
        "percent": round(used * 100 / limit, 1) if limit else 0.0,
        "data_mb": extra.get("data_mb", 0),
        "logs_mb": extra.get("logs_mb", 0),
        "snapshots_mb": extra.get("snapshots_mb", 0),
        "qq_mb": extra.get("qq_mb", 0),
        "qq_pic_mb": extra.get("qq_pic_mb", 0),
        "qq_emoji_mb": extra.get("qq_emoji_mb", 0),
        "qq_video_mb": extra.get("qq_video_mb", 0),
        "qq_ptt_mb": extra.get("qq_ptt_mb", 0),
        "qq_log_mb": extra.get("qq_log_mb", 0),
        "limit_mb": limit,
        "trigger_mb": _as_int(_cfg(plugin, "disk_cleanup_free_mb", 512), 512, 64),
        "keep_days": _as_int(_cfg(plugin, "disk_cleanup_keep_days", 7), 7, 1),
        "export_keep_days": _as_int(_cfg(plugin, "disk_cleanup_export_keep_days", 30), 30, 1),
        "enabled": bool(_cfg(plugin, "disk_cleanup_enable", True)),
        "last_cleanup_ts": float(getattr(plugin, "_last_storage_ts", 0.0) or 0.0),
        "last_daily": _last_daily_path().read_text(encoding="utf-8").strip()
        if _last_daily_path().is_file() else "",
    }
    try:
        plugin._last_storage_status = dict(result)
    except Exception:  # noqa: BLE001
        pass
    return result
