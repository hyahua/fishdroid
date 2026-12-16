"""道具列表 API：全局默认 + 账号覆盖。"""
from __future__ import annotations

from aiohttp import web

from ..item_policy import get_item_policy
from .common import _check_token


async def handle_items(request: web.Request) -> web.Response:
    plugin = request.app["plugin"]
    if not _check_token(plugin, request):
        return web.json_response({"ok": False, "error": "token 不正确"}, status=403)
    uin = str(request.query.get("uin") or plugin._default_uin or "")
    scope = "default" if request.query.get("scope") == "default" else "account"
    sort = "effect" if request.query.get("sort") == "effect" else "id"
    store = get_item_policy(plugin)
    rows = store.catalog_rows(uin, sort=sort, scope=scope)
    if scope == "default":
        master_use = True
        master_discard = True
    else:
        master_use = bool(plugin._acc_get_for(uin, "item_use_enabled", True))
        master_discard = bool(plugin._acc_get_for(uin, "item_discard_enabled", True))
    return web.json_response(
        {
            "ok": True,
            "uin": uin,
            "scope": scope,
            "sort": sort,
            "master_use": master_use,
            "master_discard": master_discard,
            "items": rows,
        }
    )


async def handle_items_save(request: web.Request) -> web.Response:
    plugin = request.app["plugin"]
    if not _check_token(plugin, request):
        return web.json_response({"ok": False, "error": "token 不正确"}, status=403)
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return web.json_response({"ok": False, "error": "请求不是 JSON"}, status=400)
    if not isinstance(body, dict):
        return web.json_response({"ok": False, "error": "格式错误"}, status=400)

    scope = "default" if str(body.get("scope") or "") == "default" else "account"
    uin = str(body.get("uin") or plugin._default_uin or "")
    store = get_item_policy(plugin)

    # 只同步「道具列表」：清空该账号的道具覆盖，全部回到全局默认。
    if body.get("sync_global"):
        if scope != "account" or not uin or uin == "*":
            return web.json_response(
                {"ok": False, "error": "同步全局只适用于具体账号"}, status=400
            )
        cleared = store.clear_account_items(uin)
        store.reload()
        return web.json_response(
            {"ok": True, "uin": uin, "scope": scope, "sync_global": True,
             "cleared": cleared, "changed": []}
        )

    items = body.get("items")
    if not isinstance(items, dict):
        return web.json_response({"ok": False, "error": "items 必须是对象"}, status=400)

    changed = store.set_items(uin, items, scope=scope)
    store.reload()

    # 总开关仍然写账号字段；全局默认不写账号开关
    if scope == "account" and uin and uin != "*":
        for key in ("item_use_enabled", "item_discard_enabled"):
            if key in body:
                from .common import _set_account_override

                _set_account_override(plugin, uin, key, bool(body[key]))

    return web.json_response(
        {"ok": True, "uin": uin, "scope": scope, "changed": changed}
    )
