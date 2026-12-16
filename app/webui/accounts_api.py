"""Endfield-flavoured control panel for the standalone fishing bot.

Keeps the original `build_app(plugin)` contract used by `Main.on_loaded`.
"""
from __future__ import annotations

import asyncio
import json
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
import secrets
import socket

from .common import (_IS_WIN, PROJECT, _account_overrides, _check_token,
                     _hubs)
from ..event import OneBotEvent
from ..logutil import logger
from ..onebot import OneBotHub
from ..state import new_account_state
"""账号管理 API（列表/添加/移除；STANDALONE_PATH 可替换）。"""

STANDALONE_PATH = PROJECT / "config" / "standalone.json"

def _next_token(entries: list[dict[str, Any]]) -> str:
    """顺序 token：取最小未占用的正整数（1、2、3…）；删号后号码可复用。"""
    used = {str(e.get("token") or "").strip() for e in entries}
    n = 1
    while str(n) in used:
        n += 1
    return str(n)

def _load_onebot_entries() -> list[dict[str, Any]]:
    if not STANDALONE_PATH.exists():
        return []
    try:
        data = json.loads(STANDALONE_PATH.read_text(encoding="utf-8-sig"))
    except Exception:  # noqa: BLE001
        return []
    entries = data.get("onebot") if isinstance(data, dict) else None
    return [e for e in (entries or []) if isinstance(e, dict)]

def _save_onebot_entries(entries: list[dict[str, Any]]) -> None:
    STANDALONE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STANDALONE_PATH.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps({"onebot": entries}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    tmp.replace(STANDALONE_PATH)

def _free_port(used: set[int]) -> int:
    """从 6199 起找第一个没被其他 hub 用、也没被系统占用的端口。"""
    port = 6199
    for _ in range(50):
        if port not in used:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                try:
                    s.bind(("127.0.0.1", port))
                except OSError:
                    port += 1
                    continue
            return port
        port += 1
    raise RuntimeError("找不到空闲端口（6199-6249 都被占用）")

async def _attach_hub(plugin, entry: dict[str, Any]) -> Any:
    """按 standalone 条目热启动一个 hub 并纳入调度（真正绑定端口）。"""
    from ..event import OneBotEvent
    from ..onebot import OneBotHub

    uin = str(entry["uin"])
    hub = OneBotHub(
        uin=uin,
        host=str(entry.get("host") or "127.0.0.1"),
        port=int(entry.get("port") or 6199),
        path=str(entry.get("path") or "/ws"),
        token=str(entry.get("token") or ""),
        http_url=str(entry.get("http_url") or ""),
        http_token=str(entry.get("http_token") or ""),
    )

    async def on_event(payload: dict[str, Any]) -> None:
        if payload.get("message_type") != "group":
            return
        self_id = str(payload.get("self_id") or "")
        if hub.uin and self_id and self_id != hub.uin:
            return
        if not self_id:
            payload = dict(payload)
            payload["self_id"] = hub.uin
        await plugin.on_group_message(OneBotEvent(payload))

    hub.on_event = on_event
    await hub.start()  # 绑定端口；失败会抛 RuntimeError 由调用方处理
    plugin.hubs[uin] = hub
    if plugin._active_uins is None:
        plugin._active_uins = set(plugin.hubs)
    plugin._active_uins.add(uin)
    plugin._claim_account(uin)
    from ..state import new_account_state

    plugin._accounts.setdefault(uin, new_account_state())
    return hub

async def handle_accounts(request: web.Request) -> web.Response:
    """GET：账号列表；POST：添加 / 删除账号（一键补全内置在 add 里）。"""
    plugin = request.app["plugin"]
    if not _check_token(plugin, request):
        return web.json_response({"ok": False, "error": "token 不正确"}, status=403)

    if request.method == "GET":
        overrides = _account_overrides(plugin)
        hub_map = {str(h.get("uin") or ""): bool(h.get("connected")) for h in _hubs(plugin)}
        accounts = []
        for e in _load_onebot_entries():
            uin = str(e.get("uin") or "")
            accounts.append(
                {
                    "uin": uin,
                    "display_name": str((overrides.get(uin) or {}).get("display_name") or "").strip(),
                    "protocol": "external",
                    "host": e.get("host"),
                    "port": e.get("port"),
                    "path": e.get("path"),
                    "has_token": bool(e.get("token")),
                    "http_url": e.get("http_url") or "",
                    "connected": hub_map.get(uin, False),
                    "overrides": overrides.get(uin, {}),
                }
            )
        return web.json_response({"ok": True, "accounts": accounts})

    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    body = body if isinstance(body, dict) else {}
    op = str(body.get("op") or "")
    entries = _load_onebot_entries()

    if op == "add":
        uin = str(body.get("uin") or "").strip()
        if not uin.isdigit() or len(uin) < 5:
            return web.json_response({"ok": False, "error": "uin 必须是 5 位以上数字"}, status=400)
        if any(str(e.get("uin")) == uin for e in entries):
            return web.json_response({"ok": False, "error": f"账号 {uin} 已存在"}, status=400)

        used = {int(e.get("port") or 0) for e in entries}
        entry: dict[str, Any] = {
            "uin": uin,
            "protocol": "external",
            "host": str(body.get("host") or "127.0.0.1"),
            "port": int(body.get("port") or 0) or _free_port({p for p in used if p}),
            "path": str(body.get("path") or "/ws"),
            "token": str(body.get("token") or "").strip() or _next_token(entries),
            "http_url": str(body.get("http_url") or ""),
            "http_token": str(body.get("http_token") or ""),
        }
        # 可选的按账号覆盖（group_a/group_b 等）；未指定的字段继承全局模板
        data = _account_overrides(plugin)
        entry_override = data.get(uin) if isinstance(data.get(uin), dict) else {}
        entry_override = dict(entry_override)
        override = body.get("override")
        if isinstance(override, dict):
            entry_override.update(override)
        data[uin] = entry_override
        plugin.apply_config({"accounts_json": json.dumps(data, ensure_ascii=False)})
        entries.append(entry)
        _save_onebot_entries(entries)
        try:
            await _attach_hub(plugin, entry)
        except Exception as exc:  # noqa: BLE001
            logger.error(f"[webui] 热启动 hub 失败: {exc}")
            return web.json_response(
                {"ok": True, "uin": uin, "entry": entry,
                 "warning": f"配置已保存，但本机监听启动失败：{exc}"},
            )

        logger.info(f"[webui] 已添加外部协议账号 {uin}")
        return web.json_response({"ok": True, "uin": uin, "entry": entry})

    if op == "remove":
        uin = str(body.get("uin") or "").strip()
        kept = [e for e in entries if str(e.get("uin")) != uin]
        if len(kept) == len(entries):
            return web.json_response({"ok": False, "error": f"账号 {uin} 不存在"}, status=404)
        _save_onebot_entries(kept)
        hub = plugin.hubs.pop(uin, None)
        if hub is not None:
            try:
                await hub.stop()
            except Exception:  # noqa: BLE001
                pass
        if plugin._active_uins is not None:
            plugin._active_uins.discard(uin)
        logger.info(f"[webui] uin={uin} 已移除账号（state.json 里的旧状态保留但不再调度）")
        return web.json_response({"ok": True, "uin": uin})

    return web.json_response({"ok": False, "error": f"未知操作 {op}"}, status=400)
