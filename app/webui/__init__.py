"""Endfield 风格控制台 API 包：按 API 域拆分（2026-11-01 总分重构）。

兼容面：
- build_app(plugin) 入口不变（main.py 调用）
- STANDALONE_PATH 模块级可替换（test_boot 改为 patch webui.accounts_api.STANDALONE_PATH）
- _next_token 由本包 re-export（test_regression 从 app.webui 导入）
"""
from __future__ import annotations

from importlib.util import find_spec

from aiohttp import web

from .. import offering as offering_mod, parser
from .accounts_api import handle_accounts, _next_token  # noqa: F401 (_next_token 兼容导入)
from .action_api import handle_action, handle_bag, handle_record
from .common import (LOG_PATH, PROJECT, SCHEMA_PATH, START_TS, WEB_DIR,  # noqa: F401
                     _account_overrides, _check_token, _hubs,
                     _offering_rows, _optional_json, _schema, _tail_lines)
from .config_api import handle_config, handle_config_save
from .cloud_update_api import handle_cloud_page, handle_cloud_update
from .items_api import handle_items, handle_items_save
from .logs_api import handle_export, handle_logs, handle_offering_add, handle_offerings
from .maintenance_api import (handle_local_cleanup, handle_qq_media_cleanup,
                              handle_storage_cleanup, handle_storage_status)
from .stats_api import handle_daily_stats
from .status_api import (handle_accounts_page, handle_index, handle_status, handle_ui,
                         handle_ui_manager)
from .ui_api import (handle_activate as handle_ui_activate,
                     handle_delete as handle_ui_delete,
                     handle_import as handle_ui_import,
                     handle_list as handle_ui_list,
                     handle_static as handle_ui_static, migrate_legacy_ui)

from app.logutil import logger

def build_app(plugin) -> web.Application:
    migrate_legacy_ui()
    app = web.Application()
    app["plugin"] = plugin
    app.router.add_get("/", handle_index)
    app.router.add_get("/ui-manager", handle_ui_manager)
    app.router.add_get("/update", handle_cloud_page)
    app.router.add_get("/api/update/cloud", handle_cloud_update)
    app.router.add_post("/api/update/cloud", handle_cloud_update)
    app.router.add_get(r"/ui-{ui}.html", handle_ui)
    app.router.add_get("/accounts", handle_accounts_page)
    app.router.add_static("/assets/", WEB_DIR / "assets", show_index=False)
    app.router.add_get("/api/status", handle_status)
    app.router.add_get("/api/stats/daily", handle_daily_stats)
    app.router.add_get("/api/items", handle_items)
    app.router.add_post("/api/items", handle_items_save)
    app.router.add_get("/api/config", handle_config)
    app.router.add_post("/api/config", handle_config_save)
    app.router.add_post("/api/action", handle_action)
    app.router.add_get("/api/bag", handle_bag)
    app.router.add_post("/api/bag", handle_bag)
    app.router.add_get("/api/record", handle_record)
    app.router.add_post("/api/record", handle_record)
    app.router.add_get("/api/logs", handle_logs)
    app.router.add_get("/api/offerings", handle_offerings)
    app.router.add_post("/api/offerings/manual", handle_offering_add)
    app.router.add_get("/api/export", handle_export)
    app.router.add_get("/export", handle_export)
    app.router.add_get("/api/accounts", handle_accounts)
    app.router.add_post("/api/accounts", handle_accounts)
    app.router.add_post("/api/ui/import", handle_ui_import)
    app.router.add_get("/api/ui/list", handle_ui_list)
    app.router.add_post("/api/ui/activate", handle_ui_activate)
    app.router.add_post(r"/api/ui/{id}/delete", handle_ui_delete)
    app.router.add_delete(r"/api/ui/{id}", handle_ui_delete)
    app.router.add_get(r"/custom/{id}/{file:.*}", handle_ui_static)
    app.router.add_get("/api/maintenance/storage", handle_storage_status)
    app.router.add_post("/api/maintenance/cleanup", handle_storage_cleanup)
    app.router.add_post("/api/maintenance/local-cleanup", handle_local_cleanup)
    app.router.add_post("/api/maintenance/qq-media", handle_qq_media_cleanup)
    if (WEB_DIR / "pc-core").is_file():
        from .system_api import handle_system_restart
        from .update_api import handle_import

        app.router.add_post("/api/system/restart", handle_system_restart)
        app.router.add_post("/api/update/import", handle_import)
    if find_spec(f"{__name__}.deployment_routes") is not None:
        from .deployment_routes import register_routes

        register_routes(app)
    return app
