"""每日钓鱼统计 API。"""
from __future__ import annotations

from aiohttp import web

from ..daily_stats import get_daily_stats
from .common import _check_token


async def handle_daily_stats(request: web.Request) -> web.Response:
    plugin = request.app["plugin"]
    if not _check_token(plugin, request):
        return web.json_response({"ok": False, "error": "token 不正确"}, status=403)
    uin = str(request.query.get("uin") or plugin._default_uin or "")
    try:
        days = int(request.query.get("days", "90"))
    except (TypeError, ValueError):
        days = 90
    days = max(1, min(365, days))
    stats = get_daily_stats()
    rows = stats.rows(uin, days=days) if uin else []
    return web.json_response({
        "ok": True,
        "uin": uin,
        "today": stats.today(uin) if uin else {},
        "days": rows,
    })
