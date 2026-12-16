"""自定义 UI：zip 导入、列出、启用、删除，以及 /custom/<id>/ 静态服务。

规则（刻意保守）：
  · zip 里必须有 index.html（根目录，或唯一一级目录下）
  · 只允许静态资源后缀，拒绝绝对路径 / `..` / 符号链接
  · 单包 ≤20MB、≤500 个文件、单文件 ≤10MB
  · 导入不执行任何服务端代码；页面运行在浏览器里，只做静态展示
"""
from __future__ import annotations

import io
import json
import mimetypes
import os
import re
import shutil
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any

from aiohttp import web

from ..logutil import logger
from ..state import DATA_ROOT
from .common import WEB_DIR, _check_token

# 放 data/ 下，热更替换 web/ 时不会把用户导入的界面清掉
CUSTOM_DIR = DATA_ROOT / "custom-ui"
ACTIVE_FILE = CUSTOM_DIR / "active.json"


def migrate_legacy_ui() -> None:
    legacy = WEB_DIR / "custom"
    if not legacy.is_dir() or CUSTOM_DIR.exists():
        return
    CUSTOM_DIR.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="custom-ui-", dir=CUSTOM_DIR.parent) as stage:
        destination = Path(stage) / "ui"
        shutil.copytree(legacy, destination)
        try:
            destination.replace(CUSTOM_DIR)
        except OSError:
            if not CUSTOM_DIR.is_dir():
                raise

MAX_BYTES = 20 * 1024 * 1024
MAX_FILES = 500
MAX_FILE_BYTES = 10 * 1024 * 1024
ID_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")
ALLOWED = {".html", ".htm", ".css", ".js", ".mjs", ".json", ".png", ".jpg",
           ".jpeg", ".gif", ".svg", ".webp", ".ico", ".woff", ".woff2", ".ttf", ".map"}


def _active() -> str:
    try:
        return str(json.loads(ACTIVE_FILE.read_text(encoding="utf-8")).get("id") or "")
    except Exception:  # noqa: BLE001
        return ""


def _set_active(ui_id: str) -> None:
    CUSTOM_DIR.mkdir(parents=True, exist_ok=True)
    ACTIVE_FILE.write_text(json.dumps({"id": ui_id, "at": time.time()}) + "\n", encoding="utf-8")


def _safe_members(zf: zipfile.ZipFile) -> tuple[list[zipfile.ZipInfo], str]:
    """校验 zip，返回（文件条目, 根前缀）。前缀为空或 "dir/"。"""
    infos = [i for i in zf.infolist() if not i.is_dir()]
    if not infos:
        raise ValueError("zip 是空的")
    if len(infos) > MAX_FILES:
        raise ValueError(f"文件太多（{len(infos)} > {MAX_FILES}）")
    total = 0
    for info in infos:
        name = info.filename.replace("\\", "/")
        if name.startswith("/") or re.match(r"^[A-Za-z]:", name) or ".." in name.split("/"):
            raise ValueError(f"不允许的路径：{info.filename}")
        if info.file_size > MAX_FILE_BYTES:
            raise ValueError(f"单个文件太大：{info.filename}")
        total += info.file_size
        suffix = Path(name).suffix.lower()
        if suffix and suffix not in ALLOWED:
            raise ValueError(f"不允许的文件类型：{info.filename}")
    if total > MAX_BYTES:
        raise ValueError(f"解压后太大（{total // 1048576}MB > 20MB）")

    names = {i.filename.replace("\\", "/") for i in infos}
    if "index.html" in names:
        return infos, ""
    tops = {n.split("/", 1)[0] for n in names if "/" in n}
    if len(tops) == 1:
        top = tops.pop()
        if f"{top}/index.html" in names:
            return infos, top + "/"
    raise ValueError("zip 里没有 index.html（要求放在根目录，或唯一的一级目录下）")


async def handle_import(request: web.Request) -> web.Response:
    plugin = request.app["plugin"]
    if not _check_token(plugin, request):
        return web.json_response({"ok": False, "error": "token 不正确"}, status=403)

    data = b""
    want_id = ""
    filename = ""
    try:
        reader = await request.multipart()
        async for part in reader:
            if part.name == "file":
                filename = part.filename or ""
                chunks = []
                while True:
                    chunk = await part.read_chunk(64 * 1024)
                    if not chunk:
                        break
                    chunks.append(chunk)
                    if sum(len(c) for c in chunks) > MAX_BYTES + 1024:
                        return web.json_response({"ok": False, "error": "zip 超过 20MB"}, status=413)
                data = b"".join(chunks)
            elif part.name == "id":
                want_id = (await part.text()).strip()
    except Exception as exc:  # noqa: BLE001
        return web.json_response({"ok": False, "error": f"读取上传失败：{exc}"}, status=400)
    if not data:
        return web.json_response({"ok": False, "error": "没收到文件（字段名要叫 file）"}, status=400)

    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
        infos, prefix = _safe_members(zf)
    except ValueError as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=400)
    except zipfile.BadZipFile:
        return web.json_response({"ok": False, "error": "不是有效的 zip"}, status=400)

    ui_id = (want_id or Path(filename).stem or "custom").lower()
    ui_id = re.sub(r"[^a-z0-9_-]+", "-", ui_id).strip("-")[:32] or "custom"
    if not ID_RE.fullmatch(ui_id):
        return web.json_response({"ok": False, "error": "id 只能用小写字母、数字、- 和 _"}, status=400)
    dest = CUSTOM_DIR / ui_id
    if dest.exists():
        return web.json_response({"ok": False, "error": f"UI {ui_id} 已存在，先删掉或换个 id"}, status=409)

    CUSTOM_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CUSTOM_DIR / f".import-{os.getpid()}-{int(time.time())}"
    try:
        tmp.mkdir()
        for info in infos:
            name = info.filename.replace("\\", "/")
            rel = name[len(prefix):] if prefix and name.startswith(prefix) else name
            out = tmp / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, out.open("wb") as dst:
                shutil.copyfileobj(src, dst)
        if not (tmp / "index.html").is_file():
            raise ValueError("解压后没有 index.html")
        tmp.replace(dest)
    except Exception as exc:  # noqa: BLE001
        shutil.rmtree(tmp, ignore_errors=True)
        return web.json_response({"ok": False, "error": str(exc)}, status=400)

    logger.info(f"[webui] 已导入自定义 UI：{ui_id}（{len(infos)} 个文件）")
    return web.json_response({"ok": True, "id": ui_id, "files": len(infos)})


async def handle_list(request: web.Request) -> web.Response:
    plugin = request.app["plugin"]
    if not _check_token(plugin, request):
        return web.json_response({"ok": False, "error": "token 不正确"}, status=403)
    active = _active()
    items: list[dict[str, Any]] = []
    if CUSTOM_DIR.is_dir():
        for d in sorted(CUSTOM_DIR.iterdir()):
            if not d.is_dir() or d.name.startswith("."):
                continue
            idx = d / "index.html"
            if not idx.is_file():
                continue
            size = sum(f.stat().st_size for f in d.rglob("*") if f.is_file())
            items.append({
                "id": d.name,
                "active": d.name == active,
                "size": size,
                "mtime": int(idx.stat().st_mtime),
            })
    return web.json_response({"ok": True, "active": active, "items": items})


async def handle_activate(request: web.Request) -> web.Response:
    plugin = request.app["plugin"]
    if not _check_token(plugin, request):
        return web.json_response({"ok": False, "error": "token 不正确"}, status=403)
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    ui_id = str((body or {}).get("id") or "").strip()
    if ui_id:
        if not ID_RE.fullmatch(ui_id) or not (CUSTOM_DIR / ui_id / "index.html").is_file():
            return web.json_response({"ok": False, "error": "没有这个 UI"}, status=404)
    _set_active(ui_id)
    logger.info(f"[webui] 当前 UI：{ui_id or '内置 ui-12'}")
    return web.json_response({"ok": True, "active": ui_id})


async def handle_delete(request: web.Request) -> web.Response:
    plugin = request.app["plugin"]
    if not _check_token(plugin, request):
        return web.json_response({"ok": False, "error": "token 不正确"}, status=403)
    ui_id = str(request.match_info.get("id") or "")
    if not ID_RE.fullmatch(ui_id):
        return web.json_response({"ok": False, "error": "id 不合法"}, status=400)
    target = CUSTOM_DIR / ui_id
    if not target.is_dir():
        return web.json_response({"ok": False, "error": "没有这个 UI"}, status=404)
    shutil.rmtree(target, ignore_errors=True)
    if _active() == ui_id:
        _set_active("")
    logger.info(f"[webui] 已删除自定义 UI：{ui_id}")
    return web.json_response({"ok": True, "id": ui_id})


async def handle_static(request: web.Request) -> web.StreamResponse:
    """GET /custom/<id>/<file>：只读静态文件，不需要 token（和 /assets 一致）。"""
    ui_id = str(request.match_info.get("id") or "")
    if not ID_RE.fullmatch(ui_id):
        raise web.HTTPNotFound()
    base = (CUSTOM_DIR / ui_id).resolve()
    rel = str(request.match_info.get("file") or "")
    rel = rel.lstrip("/") or "index.html"
    p = (base / rel).resolve()
    if p != base and base not in p.parents:
        raise web.HTTPNotFound()
    if p.is_dir():
        p = p / "index.html"
    if not p.is_file():
        raise web.HTTPNotFound()
    ctype, _ = mimetypes.guess_type(str(p))
    if p.suffix.lower() in (".js", ".mjs"):
        ctype = "text/javascript"
    if p.name.lower() == "index.html":
        html = p.read_text(encoding="utf-8-sig")
        return web.Response(text=html + '<script defer src="/assets/update-check.js?v=1"></script>', content_type="text/html", headers={"Cache-Control": "no-cache"})
    resp = web.FileResponse(p)
    if ctype:
        resp.content_type = ctype
    return resp
