"""Endfield-flavoured control panel for the standalone fishing bot.

Keeps the original `build_app(plugin)` contract used by `Main.on_loaded`.
"""
from __future__ import annotations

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
from ..logutil import logger, log_sources
from .common import (_check_token, _offerings, _offering_rows,
                       _tail_lines, LOG_PATH)
"""日志/献祭/导出 API。"""

_LOG_SOURCES = log_sources(LOG_PATH)

_LEVEL_RE = re.compile(r"\[(DEBUG|INFO|WARNING|ERROR|CRITICAL)\]")
_LEVEL_RANK = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40, "CRITICAL": 50}
_PRESETS = {"local", "remote", "unknown", "identity", "all", "key", "offer", "send", "error"}
# 高频 DEBUG 噪声：不算“关键”，否则仅关键会被每条消息/图片刷屏
_KEY_EXCLUDE = (
    "evt=msg.recv",
    "evt=msg.image_ignore",
    "evt=msg.ignored",
    "evt=msg.dedupe",
    "evt=tick.block",
    "evt=hold.heartbeat",
)


def _line_level(line: str) -> str:
    match = _LEVEL_RE.search(line)
    return match.group(1) if match else ""


def _preset_match(line: str, preset: str) -> bool:
    level = _line_level(line)
    scope = ""
    if preset in ("key", "local", "remote", "unknown") and "scope=" in line:
        fields = re.sub(r'"(?:\\.|[^"\\])*"', '""', line)
        match = re.search(r"(?:^|\s)scope=(local|remote|unknown)(?=\s|$)", fields)
        scope = match.group(1) if match else ""
    if preset in ("local", "remote", "unknown"):
        return scope == preset
    if preset == "key":
        if scope in ("remote", "unknown"):
            return False
        # 关键事件不能简单排除 DEBUG：evt= 诊断本身多是 DEBUG；但高频噪声要排除
        if "evt=msg.classify" in line and "at_me=0" in line:
            return False
        if any(marker in line for marker in _KEY_EXCLUDE):
            return False
        return "evt=" in line or _LEVEL_RANK.get(level, 0) >= _LEVEL_RANK["WARNING"]
    if preset == "offer":
        return (
            "evt=offer" in line
            or "evt=hold" in line
            or "献祭" in line
            or "幽影" in line
        )
    if preset == "identity":
        return (
            "evt=msg.identity" in line
            or "evt=msg.route" in line
            or "evt=offer.shade_seen" in line
            or "evt=offer.hold" in line
            or "evt=offer.no_local_target" in line
        )
    if preset == "send":
        return (
            "evt=send" in line
            or "evt=tick.cast" in line
            or "已发送" in line
            or "发送失败" in line
            or "暂停发送" in line
        )
    if preset == "error":
        return _LEVEL_RANK.get(level, 0) >= _LEVEL_RANK["WARNING"]
    return True


async def handle_logs(request: web.Request) -> web.Response:
    plugin = request.app["plugin"]
    if not _check_token(plugin, request):
        return web.json_response({"ok": False, "error": "token 不正确"}, status=403)
    try:
        limit = int(request.query.get("lines", "240"))
    except ValueError:
        limit = 240
    limit = max(20, min(2000, limit))
    q = str(request.query.get("q") or "").strip()
    after = str(request.query.get("after") or "").strip()
    level = str(request.query.get("level") or "").strip().upper()
    min_level = str(request.query.get("min_level") or "").strip().upper()
    preset = str(request.query.get("preset") or "").strip().lower()
    if preset not in _PRESETS:
        preset = "all"
    evt = str(request.query.get("evt") or "").strip()
    uin = str(request.query.get("uin") or "").strip()
    gid = str(request.query.get("gid") or "").strip()
    source = str(request.query.get("source") or "backend").strip().lower()
    if source not in _LOG_SOURCES:
        source = "backend"
    source_path = _LOG_SOURCES[source]

    has_filter = bool(
        q or level or min_level or evt or uin or gid or preset not in ("", "all")
    )
    # 有过滤时先读更大的窗口，避免最近 400 行全是 DEBUG 导致关键事件一条都找不到
    window = max(limit * 10, 4000) if has_filter else max(limit * 2, 400)
    if source == "backend":
        lines = _tail_lines(window)
    else:
        from ..logutil import read_log_lines

        lines = read_log_lines(source_path, limit=window, max_files=3)
    scanned = len(lines)
    if level:
        lines = [line for line in lines if f"[{level}]" in line]
    if min_level in _LEVEL_RANK:
        floor = _LEVEL_RANK[min_level]
        lines = [
            line for line in lines
            if _LEVEL_RANK.get(_line_level(line), 0) >= floor
        ]
    if preset != "all":
        lines = [line for line in lines if _preset_match(line, preset)]
    if evt:
        needle = evt if evt.startswith("evt=") else f"evt={evt}"
        lines = [line for line in lines if needle in line]
    if uin:
        lines = [line for line in lines if re.search(rf"(?:^|\s)uin={re.escape(uin)}(?=\s|$)", line)]
    if gid:
        lines = [line for line in lines if f"gid={gid}" in line]
    if q:
        needle = q.lower()
        lines = [line for line in lines if needle in line.lower()]
    if after:
        # 同一毫秒可有多行，跳过客户端已收到的条数。
        try:
            seen = max(0, int(request.query.get("after_count", "1")))
        except ValueError:
            seen = 1
        same = [line for line in lines if line[:23] == after]
        lines = same[seen:] + [line for line in lines if line[:23] > after]
    return web.json_response(
        {"ok": True, "lines": lines[-limit:], "preset": preset,
         "source": source, "scanned": scanned}
    )

async def handle_offerings(request: web.Request) -> web.Response:
    plugin = request.app["plugin"]
    if not _check_token(plugin, request):
        return web.json_response({"ok": False, "error": "token 不正确"}, status=403)
    try:
        leaderboard = plugin._offering_book().leaderboard()
    except Exception as exc:  # noqa: BLE001
        from ..logutil import logger
        logger.warning(f"[webui] 献祭排行榜生成失败: {type(exc).__name__}: {exc}")
        leaderboard = {"boards": []}
    return web.json_response(
        {"ok": True, "summary": _offerings(plugin),
         "leaderboard": leaderboard,
         "rows": _offering_rows(plugin, bot_name=str(plugin._get("game_bot_name", "") or ""))}
    )


async def handle_offering_add(request: web.Request) -> web.Response:
    """手动补一条今日献祭词：供奉词 + 体力 + 灵视 + 精灵/幽影。"""
    plugin = request.app["plugin"]
    if not _check_token(plugin, request):
        return web.json_response({"ok": False, "error": "token 不正确"}, status=403)
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    if not isinstance(body, dict):
        body = {}
    try:
        book = plugin._offering_book()
        record = book.add_manual(
            body.get("answer", ""),
            stamina=body.get("stamina", 0),
            spirit=body.get("spirit", 0),
            variant=body.get("variant", "fire"),
        )
    except ValueError as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=400)
    except Exception as exc:  # noqa: BLE001
        logger.error(f"[webui] 手动献祭记录失败：{type(exc).__name__}: {exc}")
        return web.json_response({"ok": False, "error": "写入失败，看后端日志"}, status=500)
    logger.info(
        f"[webui] 手动献祭记录：{record.get('variant')} {record.get('answer')!r} "
        f"体力={record.get('stamina')} 灵视={record.get('spirit')}"
    )
    return web.json_response(
        {"ok": True, "record": record, "summary": _offerings(plugin)}
    )

async def handle_export(request: web.Request) -> web.StreamResponse:
    plugin = request.app["plugin"]
    if not _check_token(plugin, request):
        return web.Response(status=403, text="token 不正确")
    path = plugin.export_logs()
    if not path or not Path(path).exists():
        return web.Response(status=500, text="导出失败")
    return web.FileResponse(
        Path(path), headers={"Content-Disposition": f'attachment; filename="{Path(path).name}"'}
    )
