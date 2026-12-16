"""Apply a PC core ZIP while preserving configuration and user data."""
from __future__ import annotations

import json
import re
import shutil
import tempfile
import time
import zipfile
from pathlib import Path

from aiohttp import web

from ..logutil import logger
from .common import PROJECT, _check_token

MAX_BYTES = 80 * 1024 * 1024
ALLOWED_DIRS = ("app/", "web/")
ALLOWED_FILES = {"start.bat", "stop.bat", "doctor.bat", "restart_app.bat",
                 "README.md", "CHANGELOG.md", "requirements.txt"}
SKIP_PREFIXES = ("web/custom/",)
CRITICAL = {"app/main.py", "app/run.py", "web/ui-12.html"}
VERSION_RE = re.compile(r'^VERSION\s*=\s*"([^"]+)"', re.MULTILINE)


def _version_tuple(text: str) -> tuple[int, ...]:
    parts = re.findall(r"\d+", text or "")
    return tuple(int(x) for x in parts[:3]) or (0,)


def _current_version() -> str:
    try:
        text = (PROJECT / "app" / "main.py").read_text(encoding="utf-8")
        m = VERSION_RE.search(text)
        return m.group(1) if m else ""
    except OSError:
        return ""


def _safe_name(name: str) -> str:
    n = name.replace("\\", "/")
    if n.startswith("/") or re.match(r"^[A-Za-z]:", n) or ".." in n.split("/"):
        raise ValueError(f"不允许的路径：{name}")
    return n


def _pick(infos: list[zipfile.ZipInfo]) -> list[zipfile.ZipInfo]:
    out = []
    for info in infos:
        if info.is_dir():
            continue
        rel = _safe_name(info.filename)
        if any(rel.startswith(p) for p in SKIP_PREFIXES):
            continue
        if rel in ALLOWED_FILES or any(rel.startswith(d) for d in ALLOWED_DIRS):
            out.append(info)
    return out


def _backup() -> Path:
    dest = PROJECT / "logs" / f"update-backup-{time.strftime('%Y%m%d-%H%M%S')}.zip"
    dest.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
        for base in ("app", "web"):
            root = PROJECT / base
            if not root.is_dir():
                continue
            for p in root.rglob("*"):
                rel = p.relative_to(PROJECT).as_posix()
                if not p.is_file() or "__pycache__" in p.parts or p.suffix == ".pyc":
                    continue
                if rel.startswith("web/custom/"):
                    continue
                zf.write(p, rel)
    return dest


async def handle_import(request: web.Request) -> web.Response:
    plugin = request.app["plugin"]
    if not _check_token(plugin, request):
        return web.json_response({"ok": False, "error": "token 不正确"}, status=403)
    updater = getattr(plugin, "cloud_updater", None)
    if getattr(plugin, "_restart_requested", False) or (updater and
            (updater.install_lock.locked() or (updater.task and not updater.task.done()))):
        return web.json_response({"ok": False, "error": "已有更新正在处理"}, status=409)
    if updater is None:
        return await _handle_import(request)
    async with updater.install_lock:
        return await _handle_import(request)


async def _handle_import(request: web.Request) -> web.Response:
    plugin = request.app["plugin"]
    if not _check_token(plugin, request):
        return web.json_response({"ok": False, "error": "token 不正确"}, status=403)

    data = b""
    force = False
    try:
        reader = await request.multipart()
        async for part in reader:
            if part.name == "file":
                chunks = []
                total = 0
                while True:
                    chunk = await part.read_chunk(256 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_BYTES:
                        return web.json_response(
                            {"ok": False, "error": "文件太大，请选择 PC core 包"},
                            status=413)
                    chunks.append(chunk)
                data = b"".join(chunks)
            elif part.name == "force":
                force = (await part.text()).strip() in ("1", "true", "yes")
    except Exception as exc:  # noqa: BLE001
        return web.json_response({"ok": False, "error": f"读取上传失败：{exc}"}, status=400)
    if not data:
        return web.json_response({"ok": False, "error": "没收到文件（字段名要叫 file）"}, status=400)

    try:
        zf = zipfile.ZipFile(__import__("io").BytesIO(data))
        infos = _pick(zf.infolist())
    except zipfile.BadZipFile:
        return web.json_response({"ok": False, "error": "不是有效的 zip"}, status=400)
    except ValueError as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=400)

    names = {_safe_name(i.filename) for i in infos}
    missing = CRITICAL - names
    if missing:
        return web.json_response(
            {"ok": False, "error": "PC core 缺少文件：" + "、".join(sorted(missing))}, status=400
        )

    new_ver = ""
    try:
        with zf.open("app/main.py") as fh:
            m = VERSION_RE.search(fh.read().decode("utf-8", errors="replace"))
            new_ver = m.group(1) if m else ""
    except KeyError:
        pass
    cur_ver = _current_version()
    if not new_ver:
        return web.json_response({"ok": False, "error": "包里读不到 VERSION"}, status=400)
    if not force:
        if _version_tuple(new_ver) < _version_tuple(cur_ver):
            return web.json_response(
                {"ok": False, "error": f"包版本 {new_ver} 比当前 {cur_ver} 旧；确实要降级就加 force"},
                status=400)
        if _version_tuple(new_ver) == _version_tuple(cur_ver):
            return web.json_response(
                {"ok": False, "error": f"版本相同（{cur_ver}），没有更新内容"}, status=400)

    stage = Path(tempfile.mkdtemp(prefix="meow-update-"))
    backup_path = None
    written = 0
    skipped: list[str] = []
    try:
        for info in infos:
            rel = _safe_name(info.filename)
            out = stage / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, out.open("wb") as dst:
                shutil.copyfileobj(src, dst)

        backup_path = _backup()
        for info in infos:
            rel = _safe_name(info.filename)
            src = stage / rel
            dst = PROJECT / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copy2(src, dst)
                written += 1
            except PermissionError:
                skipped.append(rel)
            except OSError as exc:
                if rel in CRITICAL:
                    raise RuntimeError(f"关键文件写入失败 {rel}: {exc}") from exc
                skipped.append(rel)

        # 清理新包里已经不存在的旧文件（只限 app/ 与 web/，web/custom 保外）
        wanted = {_safe_name(i.filename) for i in infos}
        removed = 0
        for base in ("app", "web"):
            root = PROJECT / base
            if not root.is_dir():
                continue
            for p in sorted(root.rglob("*"), reverse=True):
                if p.is_dir():
                    try:
                        p.rmdir()
                    except OSError:
                        pass
                    continue
                rel = p.relative_to(PROJECT).as_posix()
                if rel.startswith("web/custom/") or "__pycache__" in p.parts or p.suffix == ".pyc":
                    continue
                if rel not in wanted:
                    try:
                        p.unlink()
                        removed += 1
                    except OSError:
                        skipped.append(rel)
    except Exception as exc:  # noqa: BLE001
        logger.error(f"[update] 更新失败：{exc}")
        return web.json_response(
            {"ok": False, "error": str(exc),
             "backup": str(backup_path.relative_to(PROJECT)) if backup_path else ""},
            status=500)
    finally:
        shutil.rmtree(stage, ignore_errors=True)

    logger.info(f"[update] {cur_ver} -> {new_ver}：写入 {written}，清理 {removed}，跳过 {len(skipped)}")
    restarting = False
    restart_error = ""
    try:
        from ..restart import schedule_restart

        restarting = bool(schedule_restart(plugin))
    except Exception as exc:  # noqa: BLE001
        restart_error = f"{type(exc).__name__}: {exc}"
        logger.error(f"[update] 自动重启安排失败：{restart_error}")
    payload = {
        "ok": True,
        "from": cur_ver,
        "to": new_ver,
        "written": written,
        "removed": removed,
        "skipped": skipped[:20],
        "backup": str(backup_path.relative_to(PROJECT)) if backup_path else "",
        "restarting": restarting,
    }
    if not restarting:
        # 旧版 updater/助手不可用时，前端回退到“首次升级双击 restart_app.bat”
        payload["restart_required"] = True
        payload["restart_error"] = restart_error or "自动重启助手启动失败"
        payload["manual_restart_hint"] = "start.bat"
    return web.json_response(payload)
