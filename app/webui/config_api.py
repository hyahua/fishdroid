"""Endfield-flavoured control panel for the standalone fishing bot.

Keeps the original `build_app(plugin)` contract used by `Main.on_loaded`.
"""
from __future__ import annotations

import json
from typing import Any

from aiohttp import web

from ..logutil import logger
from .common import (_account_overrides, _check_token, _coerce, _hubs,
                     _schema)
"""配置 API（/api/config GET+POST）。"""

GROUPS: list[tuple[str, str, list[str]]] = [
    # 全局只保留「与账号无关」的通用项；账号相关的都在账号卡片里编辑
    ("run", "运行", ["max_casts", "admin_ids", "game_bot_name",
                       "stagger_accounts_per_tick",
                       "boot_stagger_seconds", "global_send_interval"]),
    ("timing", "节奏与发送", ["cast_interval_seconds", "min_send_interval",
                              "bag_refresh_seconds",
                              "bait_retry_seconds", "bait_cast_timeout"]),
    ("items", "道具列表", ["item_blacklist", "auto_discard_transform", "discard_ids",
                             "auto_equip_bait", "bait_ids", "item_discard_batch_max"]),
    ("signin", "签到", ["signin_times"]),
    ("offering", "献祭采集", ["offering_min_stamina", "offering_record",
                                "offering_keep_days", "offering_use_best",
                                "offering_auto_reply"]),
    ("ocr", "OCR", ["auto_install_ocr", "ocr_pip_index", "ocr_threads",
                    "ocr_parallel", "ocr_history_keep", "debug_save_bag"]),
    ("maintenance", "存储维护", [
        "local_cleanup_enable", "auto_cleanup_after_shortage",
        "local_cleanup_keep_hours",
        "qq_media_cleanup_enable", "qq_media_cleanup_delete_nt_data",
        "qq_media_cleanup_keep_hours",
        "qq_media_cleanup_interval_hours", "qq_media_cleanup_pic",
        "qq_media_cleanup_emoji", "qq_media_cleanup_video",
        "qq_media_cleanup_ptt", "qq_media_cleanup_log",
        "disk_cleanup_enable", "disk_cleanup_free_mb", "disk_cleanup_target_mb",
        "disk_cleanup_interval_minutes", "disk_cleanup_keep_days",
        "disk_cleanup_log_max_mb", "disk_cleanup_export_keep_days",
        "disk_cleanup_archive_enable", "disk_cleanup_archive_keep_days",
        "disk_cleanup_max_total_mb",
    ]),
    ("console", "控制台", ["webui_enable", "webui_host", "webui_port", "webui_token",
                           "log_level", "log_file_level", "log_max_mb",
                           "log_backup_count", "export_format"]),
    ("reel", "收竿随机词", ["reel_library"]),
    ("commands", "群指令", ["custom_sentence_map"]),
]

def _account_field_meta() -> list[dict[str, Any]]:
    """账号卡片字段元数据：唯一来源是 _conf_schema.json 里的
    account_order / account_label / account_widget / account_modes。"""
    schema = _schema()
    rows: list[tuple[int, dict[str, Any]]] = []
    for key, item in schema.items():
        if not isinstance(item, dict):
            continue
        order = item.get("account_order")
        if order is None:
            continue
        try:
            order = int(order)
        except (TypeError, ValueError):
            continue
        widget = str(item.get("account_widget") or "").strip().lower()
        if widget not in ("bool", "int", "text", "select"):
            native = str(item.get("type") or "").strip().lower()
            widget = "bool" if native == "bool" else ("int" if native == "int" else "text")
        rows.append((order, {
            "key": key,
            "label": str(item.get("account_label") or item.get("description") or key),
            "type": widget,
            "modes": [str(m) for m in (item.get("account_modes") or [])],
        }))
    rows.sort(key=lambda row: row[0])
    return [meta for _, meta in rows]


ACCOUNT_FIELD_META = _account_field_meta()
ACCOUNT_KEYS = tuple(field["key"] for field in ACCOUNT_FIELD_META)
ACCOUNT_TYPES = {
    field["key"]: ("string" if field["type"] in ("text", "select") else field["type"])
    for field in ACCOUNT_FIELD_META
}

HIDDEN_SCHEMA_KEYS = {"item_policies"}

# 全局配置即账号模板：未在账号里覆盖的字段都从这里继承
GROUPS.append(("account_template", "账号模板（默认）", list(ACCOUNT_KEYS)))



async def handle_config(request: web.Request) -> web.Response:
    plugin = request.app["plugin"]
    if not _check_token(plugin, request):
        return web.json_response({"ok": False, "error": "token 不正确"}, status=403)
    schema = _schema()
    values = {
        key: plugin._get(key, meta.get("default"))
        for key, meta in schema.items()
        if isinstance(meta, dict)
        and key != "accounts_json"
        and key not in HIDDEN_SCHEMA_KEYS
    }
    groups = [
        {"id": gid, "label": label,
         "keys": [k for k in keys if k in schema]}
        for gid, label, keys in GROUPS
    ]
    known = {k for _, _, ks in GROUPS for k in ks}
    # 账号层键只出现在账号卡片，全局页不再展示（连「其他」组也不出现）
    account_keys = set(ACCOUNT_KEYS)
    rest = [k for k in schema
            if k not in known and k not in account_keys
            and k != "accounts_json" and k not in HIDDEN_SCHEMA_KEYS]
    if rest:
        groups.append({"id": "more", "label": "其他", "keys": rest})

    overrides = _account_overrides(plugin)
    hub_map = {str(h.get("uin") or ""): bool(h.get("connected")) for h in _hubs(plugin)}
    accounts = []
    for uin in plugin._all_uins():
        token = plugin._UIN.set(uin)
        try:
            accounts.append(
                {
                    "uin": uin,
                    "display_name": str(plugin._acc_get("display_name", "") or "").strip(),
                    "item_use_enabled": bool(plugin._acc_get("item_use_enabled", True)),
                    "item_discard_enabled": bool(plugin._acc_get("item_discard_enabled", True)),
                    "bait_dual_enabled": bool(plugin._acc_get("bait_dual_enabled", False)),
                    "enabled": bool(plugin.enabled),
                    "dry_run": bool(plugin.dry_run),
                    "fishing_mode": plugin.fishing_mode(),
                    "cast_command": plugin.cast_command(),
                    "group_a": plugin.group_a,
                    "group_b": plugin.group_b,
                    "game_bot": plugin.game_bot,
                    "game_bot_qq": plugin.game_bot,
                    "admin_qq": str(plugin._acc_get("admin_qq", "") or ""),
                    "stamina_cost": plugin.stamina_cost,
                    "invert_min_cast_stamina": plugin.invert_min_cast_stamina,
                    "refresh_every_casts": plugin.refresh_every_casts,
                    "stamina_regen_seconds": plugin.stamina_regen,
                    "stamina_max": plugin.stamina_max_setting,
                    "karma_cap": plugin.karma_cap,
                    "spirit_cap": plugin.spirit_cap,
                    "blasphemy_enable": plugin.blasphemy_enabled,
                    "blasphemy_threshold": plugin.blasphemy_threshold,
                    "blasphemy_discount": plugin.blasphemy_discount,
                    "rotate_harvest_cd_minutes": int(plugin.rotate_cd_seconds() // 60),
                    "rotate_record_every": plugin.rotate_record_every,
                    "weave_stamina_cost": plugin.weave_cost(),
                    "custom_cast_command": plugin.custom_cast_command(),
                    "custom_trigger_stamina": plugin.custom_trigger_stamina(),
                    "custom_cast_cost": plugin.custom_cast_cost(),
                    "custom_interval_seconds": plugin.custom_interval_seconds(),
                    "custom_wait_bite": plugin.custom_wait_bite(),
                    "starhole_charm_rotate": plugin._acc_get("starhole_charm_rotate", ""),
                    "starhole_charm_invert": plugin._acc_get("starhole_charm_invert", ""),
                    "starhole_return_stamina": plugin.starhole_return_stamina(),
                    "pond_upgrade_enable": plugin.pond_upgrade_enabled(),
                    "pond_upgrade_amount": plugin.pond_upgrade_amount(),
                    "offering_stats_enabled": plugin.offering_stats_enabled,
                    "offering_skip_shade": plugin.offering_skip_shade,
                    "auto_cleanse_giant_wave": plugin.auto_cleanse_giant_wave,
                    "forward_rare_catch_images": plugin.forward_rare_catch_images,
                    "offering_custom_word": str(plugin._acc_get("offering_custom_word", "") or ""),
                    "bag_auto_page": plugin.bag_auto_page,
                    "stamina_batch_enable": plugin.stamina_batch_enable,
                    "stamina_batch_target": plugin.stamina_batch_target,
                    "stamina_overflow_enable": plugin.stamina_overflow_enable,
                    "stamina_overflow_max": plugin.stamina_overflow_max,
                    "reel_use_library": bool(plugin._acc_get("reel_use_library", False)),
                    "reel_use_random": bool(plugin._acc_get("reel_use_random", False)),
                    "weave_harvest_cd_minutes": int(plugin._acc_get("weave_harvest_cd_minutes", 0) or 0),
                    "hub_connected": hub_map.get(uin, False),
                    "overrides": overrides.get(uin, {}),
                    "sources": {
                        key: plugin._acc_source_for(uin, key)
                        for key in ACCOUNT_KEYS
                    },
                }
            )
        finally:
            plugin._UIN.reset(token)
    selected = str(request.query.get("uin") or plugin._default_uin or "")
    return web.json_response(
        {
            "ok": True,
            "schema": schema,
            "values": values,
            "groups": groups,
            "accounts": accounts,
            "account_fields": ACCOUNT_FIELD_META,
            "selected": selected,
        }
    )

async def handle_config_save(request: web.Request) -> web.Response:
    plugin = request.app["plugin"]
    if not _check_token(plugin, request):
        return web.json_response({"ok": False, "error": "token 不正确"}, status=403)
    try:
        incoming = await request.json()
    except Exception:  # noqa: BLE001
        return web.json_response({"ok": False, "error": "请求不是 JSON"}, status=400)
    if not isinstance(incoming, dict):
        return web.json_response({"ok": False, "error": "格式错误"}, status=400)

    incoming = dict(incoming)
    accounts = incoming.pop("accounts", None)
    account_reset = incoming.pop("account_reset", None)
    schema = _schema()
    values = _coerce(schema, incoming)
    old_values = {key: plugin._get(key, None) for key in values}
    changed = plugin.apply_config(values)

    for key, new_value in values.items():
        old_value = old_values.get(key)
        if old_value != new_value:
            if key == "webui_token":
                old_value = new_value = "***"
            elif key == "accounts_json":
                old_value = f"<{len(str(old_value or ''))} chars>"
                new_value = f"<{len(str(new_value or ''))} chars>"
            logger.info(
                f"[webui] evt=cfg.save key={key} old={old_value!r} new={new_value!r}"
            )

    if isinstance(accounts, dict):
        old_accounts = _account_overrides(plugin)
        data = _account_overrides(plugin)
        for uin, override in accounts.items():
            if not isinstance(override, dict):
                continue
            entry = data.get(uin) if isinstance(data.get(uin), dict) else {}
            entry = dict(entry)
            for key in ACCOUNT_KEYS:
                if key not in override:
                    continue
                value = override[key]
                kind = ACCOUNT_TYPES.get(key, "string")
                if kind == "bool":
                    if isinstance(value, str):
                        value = value.strip().lower() in ("1", "true", "yes", "on")
                    entry[key] = bool(value)
                elif kind == "int":
                    try:
                        entry[key] = int(value)
                    except (TypeError, ValueError):
                        continue
                else:
                    entry[key] = str(value)
            # 只保留账号字段白名单，防止旧版本/手写配置里的未知键继续残留
            data[str(uin)] = {
                key: value for key, value in entry.items() if key in ACCOUNT_KEYS
            }
        plugin.apply_config(
            {"accounts_json": json.dumps(data, ensure_ascii=False)}
        )
        changed.append("accounts_json")
        for uin, override in accounts.items():
            if not isinstance(override, dict):
                continue
            old_entry = old_accounts.get(uin) if isinstance(old_accounts.get(uin), dict) else {}
            new_entry = data.get(uin) if isinstance(data.get(uin), dict) else {}
            for key in (
                "offering_skip_shade", "enabled", "dry_run",
                "group_a", "group_b", "game_bot_qq", "admin_qq", "fishing_mode",
                "bait_dual_enabled",
                "auto_cleanse_giant_wave", "forward_rare_catch_images",
            ):
                if key in override and old_entry.get(key) != new_entry.get(key):
                    logger.info(
                        f"[webui] evt=cfg.save uin={uin} key={key} "
                        f"old={old_entry.get(key)!r} new={new_entry.get(key)!r}"
                    )

    if isinstance(account_reset, dict):
        for uin, keys in account_reset.items():
            if not isinstance(keys, (list, tuple, set)):
                continue
            wanted = [str(key) for key in keys if str(key) in ACCOUNT_KEYS]
            if not wanted:
                continue
            removed = plugin._reset_account_overrides(str(uin), wanted)
            if removed:
                logger.info(
                    f"[webui] evt=cfg.reset uin={uin} keys={','.join(removed)}"
                )
                if "accounts_json" not in changed:
                    changed.append("accounts_json")

    # 更新配置后清空受影响账号缓存的图片。
    media_keys = {"forward_rare_catch_images", "group_a", "group_b", "game_bot_qq"}
    affected = set()
    for changes in (accounts, account_reset):
        if isinstance(changes, dict):
            affected.update(str(uid) for uid, keys in changes.items()
                            if isinstance(keys, (dict, list)) and media_keys.intersection(keys))
    if media_keys.intersection(values) or "accounts_json" in values:
        affected.update(plugin._all_uins())
    for uin in affected:
        plugin._rare_images.pop(uin, None)
    logger.info(f"[webui] 配置已保存: {', '.join(changed) or '无变化'}")
    return web.json_response({"ok": True, "changed": changed})
