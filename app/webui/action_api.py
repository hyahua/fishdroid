"""Endfield-flavoured control panel for the standalone fishing bot.

Keeps the original `build_app(plugin)` contract used by `Main.on_loaded`.
"""
from __future__ import annotations

from aiohttp import web

from ..logutil import logger
from ..send_text import normalize_targets, send_text_multi
from .common import (_check_token, _optional_json, _set_account_override)
"""动作 API（/api/action、/api/bag、/api/record）。"""


async def _handle_send_message(plugin, body: dict, default_uin: str) -> web.Response:
    """多账号发同一内容：核心逻辑在 app/send_text.py，群指令复用同一套。"""
    try:
        targets = normalize_targets(
            body.get("uins"), str(body.get("uin") or default_uin or "")
        )
        payload = await send_text_multi(
            plugin,
            targets,
            body.get("text"),
            body.get("group"),
            body.get("with_at", False),
            reason="manual.webui.send_message",
        )
    except ValueError as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=400)
    return web.json_response(payload)


async def handle_action(request: web.Request) -> web.Response:
    plugin = request.app["plugin"]
    if not _check_token(plugin, request):
        return web.json_response({"ok": False, "error": "token 不正确"}, status=403)
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    body = body if isinstance(body, dict) else {}
    action = str(body.get("action") or "")
    uin = str(body.get("uin") or request.query.get("uin") or "") or plugin._default_uin

    if action == "send_message":
        return await _handle_send_message(plugin, body, uin)

    if action == "storage_status":
        from ..storage_maintenance import storage_status
        return web.json_response(storage_status(plugin))
    if action == "storage_cleanup":
        import asyncio
        from ..storage_maintenance import run_cleanup
        stats = await asyncio.to_thread(
            run_cleanup, plugin, bool(body.get("dry_run", False)), True
        )
        return web.json_response({"ok": True, **stats})

    if action in ("cast", "reel", "bag", "record", "signin", "offering") \
            and plugin._shade_hold_active(uin):
        return web.json_response({
            "ok": False,
            "error": "幽影等待中，已暂停发送（等游戏超时）",
            "action": action,
            "uin": uin,
        })

    token = plugin._UIN.set(uin)
    extra: dict = {}
    try:
        if action == "cast":
            ok = await plugin.cmd_cast(reason="manual.webui.cast")
            if not ok and plugin._rare_cleanse_blocks_cast():
                extra["error"] = "等待 104 净化回执，暂缓抛竿"
        elif action == "reel":
            ok = await plugin.cmd_reel(reason="manual.webui.reel")
        elif action == "bag":
            ok = await plugin.send_bag_now(uin)
        elif action == "record":
            ok = await plugin.send_record_now(uin)
        elif action == "signin":
            ok = await plugin.cmd_signin(reason="manual.webui.signin")
        elif action == "offering":
            if not plugin._offering_stats_allowed():
                return web.json_response({
                    "ok": False,
                    "error": "该账号未开启献祭统计（offering_stats_enabled=false）",
                    "action": action,
                    "uin": uin,
                })
            await plugin._queue_stats(plugin.group_b or plugin.group_a, "")
            ok = True
        elif action in ("clear_hold", "clearhold"):
            ok = plugin._clear_shade_hold(uin, "manual.webui")
        elif action in ("enable", "disable"):
            _set_account_override(plugin, uin, "enabled", action == "enable")
            ok = True
        elif action == "dry_on":
            _set_account_override(plugin, uin, "dry_run", True)
            ok = True
        elif action == "dry_off":
            _set_account_override(plugin, uin, "dry_run", False)
            ok = True
        elif action == "set_mode":
            try:
                mode = await plugin.switch_mode(uin, str(body.get("mode") or ""))
            except ValueError:
                return web.json_response({"ok": False, "error": "未知模式"}, status=400)
            logger.info(f"[webui] uin={uin} 模式切换为 {mode}")
            ok = True
        else:
            return web.json_response({"ok": False, "error": f"未知动作 {action}"}, status=400)
    except Exception as exc:  # noqa: BLE001
        logger.exception(f"[webui] 动作 {action} 失败: {type(exc).__name__}: {exc}")
        return web.json_response({"ok": False, "error": str(exc)}, status=500)
    finally:
        plugin._UIN.reset(token)
    logger.info(f"[webui] evt=action.manual uin={uin} action={action} ok={bool(ok)}")
    return web.json_response(
        {"ok": bool(ok), "action": action, "uin": uin, **extra}
    )

async def handle_bag(request: web.Request) -> web.Response:
    plugin = request.app["plugin"]
    if not _check_token(plugin, request):
        return web.json_response({"ok": False, "error": "token 不正确"}, status=403)
    body = await _optional_json(request)
    uin = str(request.query.get("uin") or body.get("uin") or "") or None
    if plugin._shade_hold_active(uin or ""):
        return web.json_response({
            "ok": False,
            "error": "幽影等待中，已暂停发送（等游戏超时）",
            "uin": uin or plugin._default_uin,
        })
    try:
        ok = await plugin.send_bag_now(uin)
    except Exception as exc:  # noqa: BLE001
        return web.json_response({"ok": False, "error": str(exc)}, status=500)
    return web.json_response({"ok": bool(ok), "uin": uin or plugin._default_uin})

async def handle_record(request: web.Request) -> web.Response:
    plugin = request.app["plugin"]
    if not _check_token(plugin, request):
        return web.json_response({"ok": False, "error": "token 不正确"}, status=403)
    body = await _optional_json(request)
    uin = str(request.query.get("uin") or body.get("uin") or "") or None
    if plugin._shade_hold_active(uin or ""):
        return web.json_response({
            "ok": False,
            "error": "幽影等待中，已暂停发送（等游戏超时）",
            "uin": uin or plugin._default_uin,
        })
    try:
        ok = await plugin.send_record_now(uin)
    except Exception as exc:  # noqa: BLE001
        return web.json_response({"ok": False, "error": str(exc)}, status=500)
    return web.json_response({"ok": bool(ok), "uin": uin or plugin._default_uin})
