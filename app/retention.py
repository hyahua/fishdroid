"""按内容/时间保留日志与本地聊天缓存。

策略（2026-11-28）：
  · logs/profit.log     收益日志，永久
  · logs/offering.log   献祭日志，保留 7 天
  · logs/backend.log    其余日志，只保留约 1 小时
  · data/images         原图；快照会复制到 data/snapshots 后清理旧图
  · data/exports        导出/OCR 临时文件，超过 keep_hours 删除

自动/手动清理只动 fish-meow 本地文件，绝不删除 QQ nt_msg.db。
"""
from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import Any

from .logutil import logger

PROJECT = Path(__file__).resolve().parents[1]
DATA_ROOT = PROJECT / "data"
LOG_ROOT = PROJECT / "logs"
IMAGE_ROOT = DATA_ROOT / "images"
EXPORT_ROOT = DATA_ROOT / "exports"
SNAPSHOT_ROOT = DATA_ROOT / "snapshots"
MB = 1024 * 1024

LOG_OTHER_KEEP_HOURS = 1
LOG_OFFERING_KEEP_DAYS = 7

# QQ NT 媒体缓存目录（相对 <QQ数据根>/<uin>/nt_qq/nt_data）。
# 只清缓存文件，不碰 nt_db/nt_msg.db、登录态和配置。
QQ_MEDIA_DIRS: dict[str, tuple[str, ...]] = {
    "pic": ("Pic",),
    "emoji": ("Emoji",),
    "video": ("Video",),
    "ptt": ("Ptt",),
    "log": ("log", "log-cache"),
}
QQ_MEDIA_DB_SUFFIXES = (
    ".db", ".db-wal", ".db-shm", ".db-journal",
    ".sqlite", ".sqlite-wal", ".sqlite-shm",
)


def _age_seconds(path: Path) -> float:
    try:
        return max(0.0, time.time() - path.stat().st_mtime)
    except OSError:
        return 0.0


def _delete(path: Path, dry_run: bool, stats: dict[str, Any], key: str) -> None:
    try:
        size = path.stat().st_size
    except OSError:
        return
    stats[key] = int(stats.get(key, 0)) + 1
    stats["freed_bytes"] = int(stats.get("freed_bytes", 0)) + size
    if dry_run:
        return
    try:
        path.unlink()
    except OSError as exc:
        stats[key] = max(0, int(stats.get(key, 0)) - 1)
        stats["freed_bytes"] = max(0, int(stats.get("freed_bytes", 0)) - size)
        logger.debug(f"[retention] 删除失败 {path}: {exc}")


def cleanup_logs(dry_run: bool = False) -> dict[str, Any]:
    """清理 logs/：收益永久、献祭 7 天、其余 1 小时。"""
    stats: dict[str, Any] = {
        "dry_run": bool(dry_run), "other": 0, "offering": 0, "freed_bytes": 0,
    }
    if not LOG_ROOT.is_dir():
        return stats
    now = time.time()
    other_cutoff = now - LOG_OTHER_KEEP_HOURS * 3600
    offering_cutoff = now - LOG_OFFERING_KEEP_DAYS * 86400
    protected = {"app.pid", "backend.log", "profit.log", "offering.log"}
    for path in LOG_ROOT.iterdir():
        if not path.is_file() or path.name in protected:
            continue
        name = path.name
        if name.startswith("profit.log"):
            continue
        if name.startswith("offering.log"):
            try:
                if path.stat().st_mtime < offering_cutoff:
                    _delete(path, dry_run, stats, "offering")
            except OSError:
                pass
            continue
        # backend 的按小时旋转文件、test/run/maintenance/update-backup 等
        try:
            if path.stat().st_mtime < other_cutoff:
                _delete(path, dry_run, stats, "other")
        except OSError:
            pass
    return stats


def cleanup_images(keep_hours: float = 1.0, uin: str | None = None,
                   all_images: bool = False, dry_run: bool = False) -> dict[str, Any]:
    """清理 data/images；快照已复制到 data/snapshots。"""
    stats: dict[str, Any] = {
        "dry_run": bool(dry_run), "images": 0, "freed_bytes": 0,
    }
    if not IMAGE_ROOT.is_dir():
        return stats
    cutoff = time.time() - max(0.0, float(keep_hours)) * 3600
    for path in IMAGE_ROOT.iterdir():
        if not path.is_file():
            continue
        if uin and not path.name.startswith(f"{uin}_"):
            continue
        try:
            if all_images or path.stat().st_mtime < cutoff:
                _delete(path, dry_run, stats, "images")
        except OSError:
            pass
    return stats


def cleanup_exports(keep_hours: float = 1.0, dry_run: bool = False) -> dict[str, Any]:
    """清理 data/exports 的临时导出/OCR 文件。"""
    stats: dict[str, Any] = {
        "dry_run": bool(dry_run), "exports": 0, "freed_bytes": 0,
    }
    if not EXPORT_ROOT.is_dir():
        return stats
    cutoff = time.time() - max(0.0, float(keep_hours)) * 3600
    for path in EXPORT_ROOT.rglob("*"):
        if not path.is_file():
            continue
        try:
            if path.stat().st_mtime < cutoff:
                _delete(path, dry_run, stats, "exports")
        except OSError:
            pass
    return stats


def _dir_size(root: Path) -> int:
    total = 0
    try:
        for path in root.rglob("*"):
            if path.is_file():
                try:
                    total += path.stat().st_size
                except OSError:
                    pass
    except OSError:
        pass
    return total




def _qq_data_root(plugin: Any = None) -> Path | None:
    """Find the QQ media directory for the current platform."""
    import os as _os
    explicit = ""
    try:
        explicit = str(plugin._get("qq_data_root", "") or "") if plugin is not None else ""
    except Exception:  # noqa: BLE001
        explicit = ""
    windows_paths = ()
    if _os.name == "nt":
        roaming = Path(_os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
        windows_paths = (
            str(roaming / "Tencent" / "QQNT"),
            str(Path.home() / "Documents" / "Tencent Files"),
        )
    for raw in (
        explicit,
        _os.environ.get("FISH_QQ_DATA_ROOT", ""),
        *windows_paths,
        str(Path.home() / ".config" / "QQ"),
        "/root/.config/QQ",
        "/opt/QQ",
    ):
        if not raw:
            continue
        p = Path(raw)
        try:
            if p.is_dir() and (_os.name == "nt" or _os.access(p, _os.R_OK | _os.X_OK)):
                return p
        except OSError:
            # A service with ProtectHome may not even stat /root/.config/QQ.
            continue
    return None


_QQ_USAGE_CACHE: tuple[float, dict[str, Any] | None] = (0.0, None)


def qq_cache_usage(force: bool = False, plugin: Any = None) -> dict[str, Any]:
    """QQ NT 媒体缓存占用（5 分钟缓存，目录可能上万文件）。"""
    global _QQ_USAGE_CACHE
    now = time.time()
    cached_at, cached = _QQ_USAGE_CACHE
    if cached is not None and not force and now - cached_at < 300:
        return dict(cached)
    total = 0
    per_category: dict[str, int] = {name: 0 for name in QQ_MEDIA_DIRS}
    try:
        root = _qq_data_root(plugin)
    except Exception:  # noqa: BLE001
        root = None
    if root is not None and root.is_dir():
        try:
            uins = [p for p in root.iterdir() if p.is_dir()]
        except OSError:
            uins = []
        for uin_dir in uins:
            base = uin_dir / "nt_qq" / "nt_data"
            if not base.is_dir():
                continue
            # 显示整个 nt_data 占用（清理也是整目录删除）
            total += _dir_size(base)
            for cat, dirs in QQ_MEDIA_DIRS.items():
                for name in dirs:
                    folder = base / name
                    if not folder.is_dir():
                        continue
                    per_category[cat] += _dir_size(folder)
    result = {
        "qq_mb": round(total / MB, 1),
        "qq_pic_mb": round(per_category.get("pic", 0) / MB, 1),
        "qq_emoji_mb": round(per_category.get("emoji", 0) / MB, 1),
        "qq_video_mb": round(per_category.get("video", 0) / MB, 1),
        "qq_ptt_mb": round(per_category.get("ptt", 0) / MB, 1),
        "qq_log_mb": round(per_category.get("log", 0) / MB, 1),
    }
    _QQ_USAGE_CACHE = (now, dict(result))
    return result


_STORAGE_CACHE: tuple[float, dict[str, Any] | None] = (0.0, None)


def _invalidate_usage_cache() -> None:
    global _STORAGE_CACHE, _QQ_USAGE_CACHE
    _STORAGE_CACHE = (0.0, None)
    _QQ_USAGE_CACHE = (0.0, None)


def storage_usage(force: bool = False, plugin: Any = None) -> dict[str, Any]:
    """磁盘容量 + fish-meow 自身占用（30 秒缓存，避免状态轮询反复遍历）。"""
    global _STORAGE_CACHE
    now = time.time()
    cached_at, cached = _STORAGE_CACHE
    if cached is not None and not force and now - cached_at < 30:
        return dict(cached)
    try:
        usage = shutil.disk_usage(PROJECT)
        total = int(usage.total)
        used = int(usage.used)
        free = int(usage.free)
    except OSError:
        total = used = free = 0
    qq = qq_cache_usage(plugin=plugin)
    result = {
        "total_mb": round(total / MB, 1),
        "used_mb": round(used / MB, 1),
        "free_mb": round(free / MB, 1),
        "percent": round((used / total) * 100, 1) if total else 0.0,
        "data_mb": round(_dir_size(DATA_ROOT) / MB, 1),
        "logs_mb": round(_dir_size(LOG_ROOT) / MB, 1),
        "snapshots_mb": round(_dir_size(SNAPSHOT_ROOT) / MB, 1),
        "qq_mb": qq["qq_mb"],
        "qq_pic_mb": qq["qq_pic_mb"],
        "qq_emoji_mb": qq["qq_emoji_mb"],
        "qq_video_mb": qq["qq_video_mb"],
        "qq_ptt_mb": qq["qq_ptt_mb"],
        "qq_log_mb": qq["qq_log_mb"],
    }
    _STORAGE_CACHE = (now, dict(result))
    return result


def cleanup_local_cache(plugin=None, uin: str | None = None,
                        dry_run: bool = False) -> dict[str, Any]:
    """安全清理 fish-meow 本地聊天缓存；不碰 QQ 数据库。"""
    stats: dict[str, Any] = {
        "dry_run": bool(dry_run), "uin": str(uin or ""),
        "images": 0, "exports": 0, "logs": 0, "raw": 0, "freed_bytes": 0,
    }
    keep_hours = 1.0
    if plugin is not None:
        try:
            keep_hours = max(0.0, float(plugin._get("local_cleanup_keep_hours", 1)))
        except (TypeError, ValueError):
            keep_hours = 1.0

    img = cleanup_images(
        keep_hours=keep_hours, uin=uin, all_images=bool(uin), dry_run=dry_run
    )
    exp = cleanup_exports(keep_hours=keep_hours, dry_run=dry_run)
    logs = cleanup_logs(dry_run=dry_run)
    stats["images"] = int(img.get("images", 0))
    stats["exports"] = int(exp.get("exports", 0))
    stats["logs"] = int(logs.get("other", 0)) + int(logs.get("offering", 0))
    stats["freed_bytes"] = (
        int(img.get("freed_bytes", 0))
        + int(exp.get("freed_bytes", 0))
        + int(logs.get("freed_bytes", 0))
    )

    if plugin is not None:
        ring = getattr(plugin, "_raw_messages", None)
        if ring is not None:
            try:
                before = len(ring)
                kept = [
                    row for row in ring
                    if not (uin and str(row.get("uin") or "") == str(uin))
                ]
                if not dry_run:
                    ring.clear()
                    ring.extend(kept)
                stats["raw"] = before - len(kept)
            except Exception:  # noqa: BLE001
                pass
    if not dry_run:
        _invalidate_usage_cache()
    return stats


def _prune_qq_tree(folder: Path, cutoff: float, dry_run: bool,
                   stats: dict[str, Any], category: str) -> None:
    """删除 QQ 媒体缓存中的旧文件；跳过数据库/WAL，锁定的文件留到下次。"""
    if not folder.is_dir():
        return
    cat_stats = stats["categories"].setdefault(
        category, {"files": 0, "freed_bytes": 0}
    )
    try:
        paths = list(folder.rglob("*"))
    except OSError:
        return
    for path in paths:
        try:
            if not path.is_file():
                continue
            if path.name.lower().endswith(QQ_MEDIA_DB_SUFFIXES):
                continue
            st = path.stat()
            if st.st_mtime >= cutoff:
                continue
        except OSError:
            continue
        if not dry_run:
            try:
                path.unlink()
            except OSError:
                stats["locked"] = int(stats.get("locked", 0)) + 1
                continue
        stats["files"] = int(stats.get("files", 0)) + 1
        stats["freed_bytes"] = int(stats.get("freed_bytes", 0)) + st.st_size
        cat_stats["files"] += 1
        cat_stats["freed_bytes"] += st.st_size


def _purge_nt_data(folder: Path, dry_run: bool,
                   stats: dict[str, Any]) -> None:
    """直接清空整个 nt_data 文件夹（文件逐个删，最后删目录）。

    nt_data 是 QQNT 的缓存/表情/图片/视频/日志目录；聊天库在兄弟目录
    nt_qq/nt_db，不能碰。QQ 正在运行时被占用的文件会跳过，下次再清。
    """
    if not folder.is_dir():
        return
    try:
        files = [p for p in folder.rglob("*") if p.is_file()]
    except OSError:
        return
    total = 0
    for path in files:
        try:
            total += path.stat().st_size
        except OSError:
            pass
    if dry_run:
        stats["files"] = int(stats.get("files", 0)) + len(files)
        stats["freed_bytes"] = int(stats.get("freed_bytes", 0)) + total
        stats["categories"]["whole"]["files"] += len(files)
        stats["categories"]["whole"]["freed_bytes"] += total
        return

    deleted_files = 0
    deleted_bytes = 0
    for path in files:
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        try:
            path.unlink()
        except OSError:
            stats["locked"] = int(stats.get("locked", 0)) + 1
            continue
        deleted_files += 1
        deleted_bytes += size
    # 删空目录，最后删 nt_data 本身；被 QQ 重建/占用时留到下次
    try:
        dirs = sorted(
            (p for p in folder.rglob("*") if p.is_dir()),
            key=lambda p: len(p.parts), reverse=True,
        )
    except OSError:
        dirs = []
    for folder_path in dirs:
        try:
            folder_path.rmdir()
        except OSError:
            pass
    try:
        folder.rmdir()
    except OSError:
        pass
    stats["files"] = int(stats.get("files", 0)) + deleted_files
    stats["freed_bytes"] = int(stats.get("freed_bytes", 0)) + deleted_bytes
    stats["categories"]["whole"]["files"] += deleted_files
    stats["categories"]["whole"]["freed_bytes"] += deleted_bytes


def cleanup_qq_media(plugin: Any, uin: str | None = None, dry_run: bool = False,
                     force: bool = False, keep_hours: int | None = None,
                     categories: list[str] | None = None,
                     whole: bool | None = None) -> dict[str, Any]:
    """清理 QQ NT 缓存。

    手动开启 whole=True：直接清空 <QQ数据根>/<uin>/nt_qq/nt_data 整个文件夹；
    whole=False 时才按 keep_hours + categories 做分类清理。
    绝不删除 nt_qq/nt_db、nt_msg.db、FTS、登录态或配置。
    force=False 时受 qq_media_cleanup_enable 和 interval_hours 节流；
    手动按钮用 force=True，可立即执行。
    """
    stats: dict[str, Any] = {
        "ok": True, "dry_run": bool(dry_run), "uin": str(uin or ""),
        "files": 0, "freed_bytes": 0, "locked": 0,
        "categories": {
            **{name: {"files": 0, "freed_bytes": 0} for name in QQ_MEDIA_DIRS},
            "whole": {"files": 0, "freed_bytes": 0},
        },
        "uins": [], "qq_root": "", "keep_hours": 0, "whole": False,
    }
    if plugin is None:
        stats["skipped"] = "no_plugin"
        return stats

    auto = not force
    if auto:
        try:
            if not bool(plugin._get("qq_media_cleanup_enable", True)):
                stats["skipped"] = "disabled"
                return stats
        except Exception:  # noqa: BLE001
            stats["skipped"] = "disabled"
            return stats
        try:
            interval_h = max(1.0, float(plugin._get("qq_media_cleanup_interval_hours", 6)))
        except (TypeError, ValueError):
            interval_h = 6.0
        now = time.time()
        last = float(getattr(plugin, "_qq_media_cleanup_ts", 0.0) or 0.0)
        if last and now - last < interval_h * 3600:
            stats["skipped"] = "interval"
            return stats
        if getattr(plugin, "_qq_media_cleanup_busy", False):
            stats["skipped"] = "busy"
            return stats
        plugin._qq_media_cleanup_busy = True
        plugin._qq_media_cleanup_ts = now

    try:
        try:
            root = _qq_data_root(plugin)
        except Exception:  # noqa: BLE001
            root = None
        if root is None or not root.is_dir():
            stats["skipped"] = "no_qq_root"
            return stats
        stats["qq_root"] = str(root)

        if uin:
            uins = [str(uin)]
        else:
            try:
                uins = [str(u) for u in plugin._all_uins()]
            except Exception:  # noqa: BLE001
                uins = []
        stats["uins"] = uins

        if whole is None:
            try:
                whole = bool(plugin._get("qq_media_cleanup_delete_nt_data", False))
            except Exception:  # noqa: BLE001
                whole = False
        stats["whole"] = bool(whole)
        if whole:
            for one_uin in uins:
                _purge_nt_data(
                    root / one_uin / "nt_qq" / "nt_data", dry_run, stats
                )
            if not dry_run:
                _invalidate_usage_cache()
            return stats

        if keep_hours is None:
            try:
                keep_hours = int(plugin._get("qq_media_cleanup_keep_hours", 12))
            except (TypeError, ValueError):
                keep_hours = 12
        keep_hours = max(1, int(keep_hours))
        stats["keep_hours"] = keep_hours
        cutoff = time.time() - keep_hours * 3600

        if categories is None:
            selected = []
            for cat in QQ_MEDIA_DIRS:
                try:
                    if bool(plugin._get(f"qq_media_cleanup_{cat}", True)):
                        selected.append(cat)
                except Exception:  # noqa: BLE001
                    selected.append(cat)
        else:
            selected = [c for c in categories if c in QQ_MEDIA_DIRS]

        for one_uin in uins:
            base = root / one_uin / "nt_qq" / "nt_data"
            for cat in selected:
                for name in QQ_MEDIA_DIRS[cat]:
                    _prune_qq_tree(base / name, cutoff, dry_run, stats, cat)
    finally:
        if auto:
            plugin._qq_media_cleanup_busy = False

    if not dry_run:
        _invalidate_usage_cache()
    return stats


def run_retention(plugin=None, dry_run: bool = False) -> dict[str, Any]:
    """周期保留任务：日志/原图/导出；不自动删除 QQ 数据库。"""
    keep_hours = 1.0
    if plugin is not None:
        try:
            keep_hours = max(0.0, float(plugin._get("local_cleanup_keep_hours", 1)))
        except (TypeError, ValueError):
            keep_hours = 1.0
    logs = cleanup_logs(dry_run=dry_run)
    local_enabled = True
    if plugin is not None:
        local_enabled = bool(plugin._get("local_cleanup_enable", True))
    if local_enabled:
        images = cleanup_images(keep_hours=keep_hours, dry_run=dry_run)
        exports = cleanup_exports(keep_hours=keep_hours, dry_run=dry_run)
    else:
        images = {"images": 0, "freed_bytes": 0, "disabled": True}
        exports = {"exports": 0, "freed_bytes": 0, "disabled": True}
    qq_media: dict[str, Any] = {"skipped": "no_plugin"}
    if plugin is not None:
        try:
            qq_media = cleanup_qq_media(plugin, None, dry_run=dry_run, force=False)
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"[retention] QQ 媒体缓存清理失败: {type(exc).__name__}: {exc}")
            qq_media = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    return {
        "ok": True,
        "dry_run": bool(dry_run),
        "logs": logs,
        "images": images,
        "exports": exports,
        "qq_media": qq_media,
        "storage": storage_usage(plugin=plugin),
    }
