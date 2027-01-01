"""Linux QQ cache inventory and per-account media retention."""
from collections import defaultdict
import os
from pathlib import Path
import re
import stat
import threading
import time

_HASH = re.compile(r"nt_qq_[0-9a-fA-F]{32}")
_ACCOUNT = re.compile(r"[0-9]{5,20}")
_LOCK = threading.Lock()
_USAGE = None
_MB = 1024 ** 2


def _accounts(root, uins, homes, proc=Path("/proc")):
    """Only a live protocol's open database identifies an owner of a hashed home."""
    refs = defaultdict(set)
    owners = defaultdict(set)
    opened = set()
    homes = homes.resolve()
    for pid in proc.glob("[0-9]*"):
        try:
            if (pid / "comm").read_text().strip() != "node":
                continue
            cwd = Path(os.readlink(pid / "cwd"))
            if cwd.parent != homes or not _ACCOUNT.fullmatch(cwd.name):
                continue
            for fd in (pid / "fd").iterdir():
                try:
                    target = Path(os.readlink(fd))
                    parts = target.relative_to(root).parts
                except (OSError, ValueError):
                    continue
                if len(parts) >= 3 and _HASH.fullmatch(parts[0]) and parts[1] == "nt_db":
                    refs[cwd.name].add(parts[0])
                    owners[parts[0]].add(cwd.name)
                if "nt_data" in parts:
                    opened.add(target)
        except OSError:
            continue
    mapping = {}
    for uid in uins:
        if not _ACCOUNT.fullmatch(uid):
            continue
        if refs[uid]:
            if len(refs[uid]) == 1:
                folder = next(iter(refs[uid]))
                if len(owners[folder]) == 1:
                    mapping[uid] = root / folder / "nt_data"
        else:
            folder = root / uid / "nt_qq" / "nt_data"
            if folder.is_dir():
                mapping[uid] = folder
    return mapping, opened


def _roots(root):
    try:
        for child in root.iterdir():
            if _HASH.fullmatch(child.name):
                yield child / "nt_data"
            elif _ACCOUNT.fullmatch(child.name):
                yield child / "nt_qq" / "nt_data"
    except OSError:
        # QQ can remove its home or change permissions after the initial probe.
        return


def _media_root(plugin):
    from .retention import _qq_data_root
    try:
        root = _qq_data_root(plugin)
        return root.resolve() if root else None
    except OSError:
        return None


def _walk(root, folder, visit, selected=None):
    """Stream one entry at a time. Never follow links, including replaced ancestors."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW

    def walk(fd, path, top, depth):
        if depth > 24:
            return
        with os.scandir(fd) as entries:
            for entry in entries:
                cat = top or entry.name
                if selected is not None and cat not in selected:
                    continue
                try:
                    st = entry.stat(follow_symlinks=False)
                    if stat.S_ISDIR(st.st_mode):
                        if entry.name.lower() in ("nt_db", "mmkv", "config", "login"):
                            continue
                        child = os.open(entry.name, flags, dir_fd=fd)
                        try:
                            walk(child, path / entry.name, cat, depth + 1)
                        finally:
                            os.close(child)
                    elif stat.S_ISREG(st.st_mode):
                        visit(fd, path, entry.name, cat, st)
                except OSError:
                    continue

    fd = os.open(root, flags)
    try:
        for name in folder.relative_to(root).parts:
            child = os.open(name, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        walk(fd, folder, "", 0)
    finally:
        os.close(fd)


def qq_cache_usage(force=False, plugin=None):
    from .retention import QQ_MEDIA_DIRS
    global _USAGE
    root = _media_root(plugin)
    with _LOCK:
        if not force and _USAGE and _USAGE[0] == root and time.monotonic() < _USAGE[1]:
            return dict(_USAGE[2])
        sizes = defaultdict(int)

        def add(fd, parent, name, category, st):
            sizes[category] += st.st_size

        if root:
            for folder in _roots(root):
                try:
                    _walk(root, folder, add)
                except OSError:
                    continue
        result = {"qq_mb": round(sum(sizes.values()) / _MB, 1)}
        for category, names in QQ_MEDIA_DIRS.items():
            result["qq_" + category + "_mb"] = round(sum(sizes[n] for n in names) / _MB, 1)
        _USAGE = root, time.monotonic() + 300, result
        return dict(result)


def cleanup_qq_media(plugin, uin=None, dry_run=False, force=False, keep_hours=None,
                     categories=None, whole=None):
    from .retention import (PROJECT, DATA_ROOT, QQ_MEDIA_DIRS, QQ_MEDIA_DB_SUFFIXES,
                            _invalidate_usage_cache, logger)
    global _USAGE
    result = dict(ok=True, dry_run=bool(dry_run), uin=str(uin or ""), uins=[], unmapped=0,
                  files=0, freed_bytes=0, locked=0, categories={}, linux_media=True)
    if not plugin or (not force and not plugin._get("qq_media_cleanup_enable", True)):
        return dict(result, skipped="disabled")
    root = _media_root(plugin)
    if not root:
        return dict(result, skipped="no_qq_root")
    now = time.time()
    try:
        interval = max(1, float(plugin._get("qq_media_cleanup_interval_hours", 6))) * 3600
        hours = max(1, int(plugin._get("qq_media_cleanup_keep_hours", 12)
                           if keep_hours is None else keep_hours))
    except (TypeError, ValueError, OverflowError):
        return dict(result, ok=False, error="请检查 QQ 缓存清理间隔和保留时间")
    whole = bool(plugin._get("qq_media_cleanup_delete_nt_data", False) if whole is None else whole)
    # Unlike Windows, Linux allows unlinking live files. Even full cache cleanup
    # preserves active downloads, recent images and all non-media directories.
    cutoff = now - (600 if whole else hours * 3600)
    result.update(whole=whole, keep_hours=0 if whole else hours, qq_root=str(root))
    selected = {}
    for cat, names in QQ_MEDIA_DIRS.items():
        if whole or (cat in categories if categories is not None else plugin._get("qq_media_cleanup_"+cat, True)):
            selected.update(dict.fromkeys(names, cat))
    ids = {str(u) for u in plugin._all_uins() if _ACCOUNT.fullmatch(str(u))}
    if uin:
        ids.intersection_update([str(uin)])
    if not ids:
        return dict(result, skipped="no_accounts")
    with _LOCK:
        stamps = {u: DATA_ROOT / ("qq-clean-" + u + ".stamp") for u in ids}
        if not force:
            ids = {u for u in ids if not stamps[u].exists()
                   or not 0 <= now - stamps[u].stat().st_mtime < interval}
        if not ids:
            return dict(result, skipped="interval")
        homes = Path(os.getenv("FISH_MEOW_ANCHOR_HOMES") or PROJECT / "anchor-homes")
        mapping, opened = _accounts(root, ids, homes)
        result["unmapped"] = len(ids - mapping.keys())

        def prune(fd, parent, name, category, st):
            if st.st_mtime >= cutoff or st.st_nlink != 1 or name.lower().endswith(
                    QQ_MEDIA_DB_SUFFIXES + (".sqlite3", ".sqlite-journal", ".ldb", ".key")):
                return
            if parent / name in opened:
                result["locked"] += 1
                return
            if not dry_run:
                try:
                    current = os.stat(name, dir_fd=fd, follow_symlinks=False)
                    if (st.st_ino, st.st_mtime_ns, st.st_size) != (
                            current.st_ino, current.st_mtime_ns, current.st_size):
                        return
                    os.unlink(name, dir_fd=fd)
                except OSError:
                    result["locked"] += 1
                    return
            part = result["categories"].setdefault(selected[category], dict(files=0, freed_bytes=0))
            for row in (result, part):
                row["files"] += 1
                row["freed_bytes"] += st.st_size

        for uid, folder in mapping.items():
            try:
                _walk(root, folder, prune, selected)
            except OSError:
                result["unmapped"] += 1
                continue
            result["uins"].append(uid)
            if not dry_run and not force:
                stamps[uid].touch()
        if not result["uins"]:
            return dict(result, skipped="no_verified_account")
        if not dry_run:
            _USAGE = None
            _invalidate_usage_cache()
            plugin._linux_storage_cache = None
            logger.info("[QQ缓存] 已核对 %d 个账号，跳过 %d 个，清理 %d 个文件，%.1f MiB",
                        len(result["uins"]), result["unmapped"], result["files"], result["freed_bytes"]/_MB)
    return result
