"""Endfield-flavoured control panel for the standalone fishing bot.

Keeps the original `build_app(plugin)` contract used by `Main.on_loaded`.
"""
from __future__ import annotations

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
from ..logutil import logger, read_log_lines

# 共享常量与辅助函数（各 API 模块共用；自 webui.py 拆出 2026-11-01）

PROJECT = Path(__file__).resolve().parents[2]

WEB_DIR = PROJECT / "web"

LOG_PATH = PROJECT / "logs" / "backend.log"

SCHEMA_PATH = Path(__file__).resolve().parents[1] / "_conf_schema.json"

START_TS = time.time()

_IS_WIN = sys.platform == "win32"


def _check_token(plugin, request: web.Request) -> bool:
    token = str(plugin._get("webui_token", "") or "").strip()
    if not token:
        # 未设置 token 时只信任本机（127.0.0.1/::1）：避免监听 0.0.0.0 时
        # 变成公网任何人都能改配置/发消息/上传更新包。
        remote = str(getattr(request, "remote", "") or "").strip()
        return remote in ("127.0.0.1", "::1", "::ffff:127.0.0.1")
    supplied = request.query.get("token") or request.headers.get("X-Token") or ""
    return supplied == token

def _schema() -> dict[str, Any]:
    try:
        return json.loads(SCHEMA_PATH.read_text(encoding="utf-8-sig"))
    except Exception:  # noqa: BLE001
        return {}

def _state(plugin) -> dict[str, Any]:
    try:
        return plugin._state or {}
    except Exception:  # noqa: BLE001
        return {}

def _stamina_now(plugin) -> float | None:
    try:
        return plugin._estimated_stamina()
    except Exception:  # noqa: BLE001
        return None

def _hubs(plugin) -> list[dict[str, Any]]:
    hubs = getattr(plugin, "hubs", None) or {}
    out = []
    for hub in hubs.values():
        try:
            out.append(hub.status())
        except Exception:  # noqa: BLE001
            continue
    return out

def _account_overrides(plugin) -> dict[str, dict[str, Any]]:
    raw = str(plugin._get("accounts_json", "") or "").strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except Exception:  # noqa: BLE001
        return {}
    return data if isinstance(data, dict) else {}

def _set_account_override(plugin, uin: str, key: str, value: Any) -> None:
    # 统一走核心方法，群指令 / WebUI 共用同一份实现
    plugin._set_account_override(uin, key, value)

def _persistent_items(plugin, uin: str) -> list[dict[str, Any]]:
    try:
        from ..item_policy import get_item_policy

        return get_item_policy(plugin).persistent_items(uin)
    except Exception:  # noqa: BLE001
        return []


def _offering_hold(plugin) -> dict[str, Any] | None:
    """当前主群献祭 hold（供状态页显示剩余时间）。"""
    now = time.time()
    for gid in (plugin.group_a, plugin.group_b):
        gid = str(gid or "").strip()
        if not gid:
            continue
        until = float(getattr(plugin, "_offering_holds", {}).get(gid) or 0)
        if until > now:
            return {"group": gid, "until": until, "remaining": round(until - now, 1)}
    return None


def _account_status(plugin, uin: str, hub_map: dict[str, bool],
                    light: bool = False) -> dict[str, Any]:
    token = plugin._UIN.set(uin)
    try:
        s = _state(plugin)
        now = time.time()
        try:
            from ..daily_stats import get_daily_stats

            daily = get_daily_stats().today(uin, now)
        except Exception:  # noqa: BLE001
            daily = {}
        stamina_now = _stamina_now(plugin)
        if light:
            # 轻量状态：2.5s 轮询只拿会变的运行时字段；物品/献祭/存储由全量接口定期刷新。
            mode = plugin.fishing_mode()
            return {
                "uin": uin,
                "display_name": str(plugin._acc_get("display_name", "") or "").strip(),
                "nickname": str(s.get("nickname") or "").strip(),
                "enabled": bool(plugin.enabled),
                "dry_run": bool(plugin.dry_run),
                "phase": s.get("phase"),
                "mode": mode,
                "starhole_phase": plugin.starhole_phase() if mode == "starhole" else "",
                "weave_phase": plugin.weave_phase() if mode == "weave" else "",
                "cast_command": plugin.cast_command(),
                "next_weave_at": float(s.get("next_weave_at") or 0),
                "weave_ready_until": float(s.get("weave_ready_until") or 0),
                "harvest_ready_until": float(s.get("harvest_ready_until") or 0),
                "cd_ready": s.get("cd_ready") or {},
                "stamina": s.get("stamina"),
                "stamina_now": stamina_now,
                "stamina_max": s.get("stamina_max"),
                "stamina_cost": plugin.stamina_cost,
                "casts": s.get("casts", 0),
                "max_casts": plugin.max_casts,
                "next_cast_at": s.get("next_cast_at", 0),
                "last_cast_ts": s.get("last_cast_ts", 0),
                "last_send_ts": s.get("last_send_ts", 0),
                "hub_connected": hub_map.get(uin, False),
                "active_effects": s.get("active_effects") or [],
                "shade_hold": plugin.shade_hold_snapshot(uin),
                "offering_hold": _offering_hold(plugin),
                "age": now - float(s.get("last_send_ts") or now),
            }
        items = s.get("items") or []
        potions = []
        for it in items:
            if not isinstance(it, dict) or (it.get("held") or 0) <= 0:
                continue
            info = parser.parse_effect(str(it.get("effect") or ""))
            if info.get("kind") == "restore" and "stamina" in (info.get("targets") or []):
                potions.append(
                    {
                        "id": it.get("id"),
                        "name": it.get("name"),
                        "held": it.get("held"),
                        "effect": it.get("effect"),
                    }
                )
        try:
            offer_pending = plugin._offering_book().pending_snapshot()
        except Exception:  # noqa: BLE001
            offer_pending = []
        group_names = s.get("group_names")
        if not isinstance(group_names, dict):
            group_names = {}
        group_names = {
            str(gid): str(name)
            for gid, name in group_names.items()
            if str(gid) and str(name or "").strip()
        }
        group_cards = s.get("group_cards")
        if not isinstance(group_cards, dict):
            group_cards = {}
        group_cards = {
            str(gid): str(name)
            for gid, name in group_cards.items()
            if str(gid) and str(name or "").strip()
        }
        return {
            "uin": uin,
            "display_name": str(plugin._acc_get("display_name", "") or "").strip(),
            "nickname": str(s.get("nickname") or "").strip(),
            "enabled": bool(plugin.enabled),
            "dry_run": bool(plugin.dry_run),
            "phase": s.get("phase"),
            "mode": plugin.fishing_mode(),
            "starhole_phase": plugin.starhole_phase() if plugin.fishing_mode() == "starhole" else "",
            "cast_command": plugin.cast_command(),
            "weave_phase": plugin.weave_phase() if plugin.fishing_mode() == "weave" else "",
            "next_weave_at": float(s.get("next_weave_at") or 0),
            "weave_ready_until": float(s.get("weave_ready_until") or 0),
            "cd_ready": s.get("cd_ready") or {},
            "harvest_ready_until": float(s.get("harvest_ready_until") or 0),
            "rotate_cd_minutes": plugin.rotate_cd_seconds() // 60,
            "weave_stamina_cost": plugin.weave_cost(),
            "cast_cost_gate": plugin._cast_cost(),
            "stamina": s.get("stamina"),
            "stamina_now": stamina_now,
            "stamina_max": s.get("stamina_max"),
            "stamina_cost": plugin.stamina_cost,
            "stamina_cost_src": plugin._acc_source_for(uin, "stamina_cost"),
            "cast_cost_seen": s.get("cast_cost_seen") or 0,
            "cast_cost_seen_ts": s.get("cast_cost_seen_ts") or 0,
            "stamina_regen": plugin.stamina_regen,
            "casts": s.get("casts", 0),
            "record_casts": s.get("record_casts"),
            "empty_casts": s.get("empty_casts"),
            "coins": s.get("coins"),
            "level": s.get("level"),
            "catch_rate": s.get("catch_rate"),
            "rod_level": s.get("rod_level"),
            "bait_counts": s.get("bait_counts") or {},
            "bait_slots": s.get("bait_slots") or [],
            "bait_slot_count": s.get("bait_slot_count") or 1,
            "persistent_items": _persistent_items(plugin, uin),
            "daily": daily,
            "max_casts": plugin.max_casts,
            "next_cast_at": s.get("next_cast_at", 0),
            "last_cast_ts": s.get("last_cast_ts", 0),
            "last_send_ts": s.get("last_send_ts", 0),
            "last_bag_ts": s.get("last_bag_ts", 0),
            "last_record_ts": s.get("last_record_ts", 0),
            "group_a": plugin.group_a,
            "group_b": plugin.group_b,
            "group_names": group_names,
            "group_name_a": group_names.get(str(plugin.group_a or ""), ""),
            "group_name_b": group_names.get(str(plugin.group_b or ""), ""),
            "group_cards": group_cards,
            "group_card_a": group_cards.get(str(plugin.group_a or ""), ""),
            "group_card_b": group_cards.get(str(plugin.group_b or ""), ""),
            "game_bot": plugin.game_bot,
            # App 看门狗与安卓账号卡依赖这些字段。
            "game_bot_qq": plugin.game_bot,
            "fishing_mode": plugin.fishing_mode(),
            "offering_skip_shade": bool(plugin.offering_skip_shade),
            "karma": s.get("karma"),
            "spirit": s.get("spirit"),
            "karma_cap": plugin.karma_cap,
            "spirit_cap": plugin.spirit_cap,
            "items": potions,
            "item_count": len(items),
            "item_uses": s.get("item_uses") or {},
            "harvest_bag_pending": bool(s.get("harvest_bag_pending")),
            "active_effects": s.get("active_effects") or [],
            "offering_stats_enabled": bool(plugin.offering_stats_enabled),
            "shade_hold": plugin.shade_hold_snapshot(uin),
            "offering_hold": _offering_hold(plugin),
            "last_identity": s.get("last_identity") or {},
            "offer_pending": offer_pending,
            "effective": {
                "skip_shade": bool(plugin.offering_skip_shade),
                "skip_src": plugin._acc_source_for(uin, "offering_skip_shade"),
                "offering_record": bool(plugin._get("offering_record", True)),
                "offering_auto_reply": bool(plugin._get("offering_auto_reply", True)),
                "console_level": plugin._get("log_level", "INFO"),
                "log_level": plugin._get("log_level", "INFO"),
            },
            "hub_connected": hub_map.get(uin, False),
            "history": list(s.get("history") or [])[-20:],
            "age": now - float(s.get("last_send_ts") or now),
        }
    finally:
        plugin._UIN.reset(token)

def _offerings(plugin) -> dict[str, Any]:
    book = getattr(plugin, "_offering_book_obj", None)
    if book is None:
        return {"date": "", "total": 0, "variant": {}, "answers": []}
    try:
        return book.summary()
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"[webui] offering summary failed: {exc}")
        return {"date": "", "total": 0, "variant": {}, "answers": []}

def _offering_rows(plugin, limit: int = 200, bot_name: str = "") -> list[dict[str, Any]]:
    book = getattr(plugin, "_offering_book_obj", None)
    path = getattr(book, "records_path", None) or (PROJECT / "data" / "offerings.jsonl")
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8") as fh:
            for line in deque(fh, maxlen=limit):
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except Exception:  # noqa: BLE001
                    continue
                # 供奉词统一成展示形态（@QQ → @机器人昵称，剥掉 CQ 残段）；原文保留
                if isinstance(row, dict) and row.get("answer"):
                    row["answer_raw"] = row["answer"]
                    row["answer"] = offering_mod.pretty_answer(
                        offering_mod.clean_answer(row["answer"]), bot_name
                    )
                rows.append(row)
    except Exception:  # noqa: BLE001
        return []
    return list(reversed(rows))

def _tail_lines(limit: int = 200) -> list[str]:
    """当前日志 + 最近轮转文件，避免关键事件被刷出当前文件。"""
    try:
        return read_log_lines(LOG_PATH, limit=limit, max_files=3)
    except Exception:  # noqa: BLE001
        return []

def _coerce(schema: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for key, value in incoming.items():
        meta = schema.get(key)
        if not isinstance(meta, dict):
            continue
        kind = str(meta.get("type") or "string")
        try:
            if kind == "bool":
                values[key] = bool(value)
            elif kind == "int":
                values[key] = int(value)
            elif kind == "float":
                values[key] = float(value)
            else:
                values[key] = str(value)
        except (TypeError, ValueError):
            continue
    return values

async def _optional_json(request: web.Request) -> dict[str, Any]:
    if request.method != "POST" or not request.can_read_body:
        return {}
    try:
        body = await request.json()
        return body if isinstance(body, dict) else {}
    except Exception:  # noqa: BLE001
        return {}
