"""Endfield-flavoured control panel for the standalone fishing bot.

Keeps the original `build_app(plugin)` contract used by `Main.on_loaded`.
"""
from __future__ import annotations

import asyncio
import json
import re
import sys
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any

from aiohttp import web

from .. import offering as offering_mod
from .. import parser
from ..logutil import logger
from ..storage_maintenance import storage_status
from .common import (_account_status, _check_token, _hubs, START_TS, WEB_DIR,
                       _offerings, _tail_lines, LOG_PATH)
"""页面与状态 API（/ 、/accounts、/api/status）。"""

async def handle_index(request: web.Request) -> web.StreamResponse:
    plugin = request.app["plugin"]
    if not _check_token(plugin, request):
        return web.Response(status=403, text="token 不正确")
    # 已启用自定义 UI：直接进 /custom/<id>/；否则用内置默认 UI
    try:
        from .ui_api import _active
        active = _active()
    except Exception:  # noqa: BLE001
        active = ""
    if active:
        q = request.query_string
        raise web.HTTPFound(f"/custom/{active}/" + (f"?{q}" if q else ""))
    return web.FileResponse(WEB_DIR / "index.html")

async def handle_ui_manager(request: web.Request) -> web.StreamResponse:
    """自定义 UI 管理页（上传/启用/删除）。"""
    plugin = request.app["plugin"]
    if not _check_token(plugin, request):
        return web.Response(status=403, text="token 不正确")
    return web.FileResponse(WEB_DIR / "ui-manager.html")

UI_IDS = {"12"}

async def handle_ui(request: web.Request) -> web.StreamResponse:
    """服务当前发行包的默认控制台。"""
    plugin = request.app["plugin"]
    if not _check_token(plugin, request):
        return web.Response(status=403, text="token 不正确")
    ui = str(request.match_info.get("ui") or "")
    if ui not in UI_IDS:
        raise web.HTTPNotFound()
    path = WEB_DIR / f"ui-{ui}.html"
    if not path.is_file():
        path = WEB_DIR / "index.html"
    # 静态资源缓存键跟着程序版本走：升级后浏览器会自动拉新 JS/CSS，
    # 不用让用户手动 Ctrl+F5（以前 ?v= 是写死的，改前端等于没生效）。
    try:
        html = path.read_text(encoding="utf-8")
    except OSError:
        raise web.HTTPNotFound() from None
    ver = str(getattr(plugin, "VERSION", "") or "").strip()
    if ver:
        html = re.sub(r'(assets/[^"\']+?)\?v=[^"\'&]+', r"\1?v=" + ver, html)
    return web.Response(
        text=html,
        content_type="text/html",
        headers={"Cache-Control": "no-cache"},
    )

async def handle_accounts_page(request: web.Request) -> web.StreamResponse:
    """旧账号页地址：账号管理已并入主界面「账号」视图。"""
    raise web.HTTPFound("/#accounts")

async def handle_status(request: web.Request) -> web.Response:
    plugin = request.app["plugin"]
    if not _check_token(plugin, request):
        return web.json_response({"ok": False, "error": "token 不正确"}, status=403)
    now = time.time()
    uins = plugin._all_uins()
    hubs = _hubs(plugin)
    hub_map = {str(h.get("uin") or ""): bool(h.get("connected")) for h in hubs}
    light = str(request.query.get("light") or "").strip().lower() in ("1", "true", "yes")
    accounts = [_account_status(plugin, uin, hub_map, light=light) for uin in uins]
    selected = str(request.query.get("uin") or plugin._default_uin or "")
    if selected not in {a["uin"] for a in accounts}:
        selected = accounts[0]["uin"] if accounts else plugin._default_uin
    base = next((a for a in accounts if a["uin"] == selected), None)
    if base is None:
        base = {
            "uin": selected,
            "enabled": False,
            "dry_run": True,
            "phase": None,
            "stamina": None,
            "stamina_now": None,
            "stamina_max": None,
            "stamina_cost": plugin.stamina_cost,
            "invert_min_cast_stamina": plugin.invert_min_cast_stamina,
            "refresh_every_casts": plugin.refresh_every_casts,
            "stamina_regen": plugin.stamina_regen,
            "casts": 0,
            "casts_since_refresh": 0,
            "record_casts": None,
            "empty_casts": None,
            "coins": None,
            "level": None,
            "catch_rate": None,
            "rod_level": None,
            "bait_counts": {},
            "bait_slots": [],
            "bait_slot_count": 1,
            "persistent_items": [],
            "daily": {},
            "max_casts": plugin.max_casts,
            "next_cast_at": 0,
            "last_cast_ts": 0,
            "last_send_ts": 0,
            "last_bag_ts": 0,
            "last_record_ts": 0,
            "group_a": "",
            "group_b": "",
            "group_names": {},
            "group_name_a": "",
            "group_name_b": "",
            "group_cards": {},
            "group_card_a": "",
            "group_card_b": "",
            "game_bot": "",
            "items": [],
            "item_count": 0,
            "active_effects": [],
            "hub_connected": False,
            "history": [],
        }
    if light:
        payload = dict(base)
        payload.update(
            {
                "ok": True,
                "now": now,
                "uptime": now - START_TS,
                "version": getattr(plugin, "VERSION", ""),
                "uins": uins,
                "selected": selected,
                "accounts": accounts,
                "light": True,
            }
        )
        return web.json_response(payload)
    payload = dict(base)
    payload.update(
        {
            "ok": True,
            "now": now,
            "uptime": now - START_TS,
            "platform": sys.platform,
            "version": getattr(plugin, "VERSION", ""),
            "uins": uins,
            "selected": selected,
            "accounts": accounts,
            "hubs": hubs,
            "offerings": _offerings(plugin),
            "storage": await asyncio.to_thread(storage_status, plugin, False),
            "log_tail": _tail_lines(6),
            "webui_port": plugin._get("webui_port", 6190),
        }
    )
    return web.json_response(payload)
