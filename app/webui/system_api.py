"""系统级操作：手动重启 Python 主程序。"""
from __future__ import annotations

from aiohttp import web

from ..logutil import logger
from .common import _check_token


async def handle_system_restart(request: web.Request) -> web.Response:
    plugin = request.app["plugin"]
    if not _check_token(plugin, request):
        return web.json_response({"ok": False, "error": "token 不正确"}, status=403)
    try:
        from ..restart import schedule_restart

        ok = bool(schedule_restart(plugin))
    except Exception as exc:  # noqa: BLE001
        logger.error(f"[restart] 手动重启失败：{type(exc).__name__}: {exc}")
        return web.json_response(
            {"ok": False, "error": f"{type(exc).__name__}: {exc}"}, status=500
        )
    if not ok:
        return web.json_response({"ok": False, "error": "重启助手启动失败"}, status=500)
    return web.json_response(
        {"ok": True, "restarting": True, "message": "主程序正在重启"}
    )
