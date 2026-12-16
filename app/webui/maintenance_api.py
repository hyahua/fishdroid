"""存储维护 API：状态、浅清理、停机深度维护。"""
from __future__ import annotations

import asyncio

from aiohttp import web

from ..storage_maintenance import run_cleanup, storage_status
from .common import _check_token, _optional_json


async def handle_local_cleanup(request: web.Request) -> web.Response:
    """安全清理 fish-meow 本地缓存；不碰 QQ 数据库。"""
    plugin = request.app["plugin"]
    if not _check_token(plugin, request):
        return web.json_response({"ok": False, "error": "token 不正确"}, status=403)
    if not bool(plugin._get("local_cleanup_enable", True)):
        return web.json_response(
            {"ok": False, "error": "本地清理已关闭（local_cleanup_enable=false）"},
            status=400,
        )
    body = await _optional_json(request)
    uin = str(body.get("uin") or "").strip() or None
    dry_run = bool(body.get("dry_run", True))
    from ..retention import cleanup_local_cache

    result = await asyncio.to_thread(cleanup_local_cache, plugin, uin, dry_run)
    return web.json_response({"ok": True, **result})


async def handle_qq_media_cleanup(request: web.Request) -> web.Response:
    """手动清理 QQ 媒体缓存；只删旧缓存文件，不碰数据库/登录态。"""
    plugin = request.app["plugin"]
    if not _check_token(plugin, request):
        return web.json_response({"ok": False, "error": "token 不正确"}, status=403)
    body = await _optional_json(request)
    uin = str(body.get("uin") or "").strip() or None
    dry_run = bool(body.get("dry_run", True))
    keep_hours = body.get("keep_hours")
    if keep_hours is None and body.get("keep_days") is not None:
        try:
            keep_hours = int(float(body["keep_days"]) * 24)
        except (TypeError, ValueError):
            keep_hours = None
    categories = body.get("categories")
    if not isinstance(categories, list):
        categories = None
    whole = body.get("whole")
    if not isinstance(whole, bool):
        whole = None
    from ..retention import cleanup_qq_media

    result = await asyncio.to_thread(
        cleanup_qq_media, plugin, uin, dry_run, True, keep_hours,
        categories, whole,
    )
    return web.json_response({"ok": True, **result})


async def handle_storage_status(request: web.Request) -> web.Response:
    plugin = request.app["plugin"]
    if not _check_token(plugin, request):
        return web.json_response({"ok": False, "error": "token 不正确"}, status=403)
    return web.json_response({"ok": True, **storage_status(plugin)})


async def handle_storage_cleanup(request: web.Request) -> web.Response:
    plugin = request.app["plugin"]
    if not _check_token(plugin, request):
        return web.json_response({"ok": False, "error": "token 不正确"}, status=403)
    body = await _optional_json(request)
    dry_run = bool(body.get("dry_run", True))
    result = await asyncio.to_thread(run_cleanup, plugin, dry_run)
    return web.json_response({"ok": True, **result})
