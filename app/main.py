"""Main：把配置/状态/发送/道具/钓鱼/控制台六个部分组装成一个调度器。"""
from __future__ import annotations

import asyncio
import os
import contextvars
from typing import Any

from .item_extensions import ItemBindings, ItemExtensionMixin, isolate_retired_imports
isolate_retired_imports()

from .config import ConfigMixin, JsonConfig
from .console import ConsoleMixin
from .commands import CommandMixin
from .casting import CastingMixin
from .loop import LoopMixin
from .messages import MessagesMixin
from .modes import ModesMixin
from .records import RecordsMixin
from .stamina import StaminaMixin
from .items import ItemsMixin
from .item_policy import CharmDiscardMixin
from .logutil import diag, logger
from .offering import OfferingMixin
from .onebot import OneBotHub
from .profit import ProfitMixin
from .sender import SenderMixin
from .state import StateMixin
from .rare_effects import RareEffectsMixin

from .runtime_524 import RuntimeMixin

from .plugins_530 import Plugins, PluginMixin
from .plugin_install import InstallHooks
from .auto_shop import ShopMixin
from .plugin_api5 import Pipeline
from .fast_events import Hubs

VERSION = "8.0.1"

# 旧安装器保留平台 schema，热更在内存中补上相同的账号字段。
ACCOUNT_SCHEMA_ADDITIONS = {
    "bag_auto_page": {
        "description": "背包自动翻页",
        "type": "bool",
        "default": True,
        "hint": "开启后按需查询背包2、背包3。关闭后只查第一页，后续页的道具不会参与本次自动处理。",
        "account_label": "背包自动翻页",
        "account_widget": "bool",
        "account_order": 45
    },
    "stamina_batch_enable": {
        "description": "批量补充体力",
        "type": "bool",
        "default": False,
        "hint": "体力不足时优先连用凝露、温石、东方蛇油、潮息，逐瓶等回执。没有合适的小药时，沉眠盐、归墟髓按原规则单瓶使用。",
        "account_label": "批量补充体力",
        "account_widget": "bool",
        "account_order": 43
    },
    "stamina_batch_target": {
        "description": "小药补充到（1～999，含当前体力）",
        "type": "int",
        "default": 100,
        "hint": "目标只限制小药。大药可以超过这个目标，仍需遵守保留数量和游戏体力上限，超出游戏上限需允许溢出。",
        "account_label": "小药补充到（1～999，含当前体力）",
        "account_widget": "int",
        "account_order": 44
    }
}


_qr_middleware = _qr_console = None
_component_channel = None


def _connect_guard():
    global _qr_middleware, _qr_console, _component_channel
    # Older installers copy the existing adapter back over unversioned files.
    # Only signed cloud builds include these platform modules.
    from importlib import import_module
    from importlib.util import find_spec
    suffix = VERSION.replace(".", "_")
    link_name = f"{__package__}.guard_link_{suffix}"
    if find_spec(link_name) is None:
        return None
    link = import_module(link_name)
    guard = import_module(f"{__package__}.process_guard_{suffix}")
    compat = import_module(f"{__package__}.command_filter_{suffix}")
    monitor = link.install(guard, compat)
    if find_spec(f"{__package__}.anchor"):
        from .private_update import Channel
        adapter = import_module(f"{__package__}.anchor")
        if hasattr(adapter, "ANCHOR_SRC"):
            _component_channel = Channel(adapter, VERSION, adapter.ROOT,
                                         "android" if os.getenv("FISH_CLOUD_ANDROID") or os.getenv("FISH_ANDROID_APP_CODE") else "pc")
    qr_name = f"{__package__}.qr_compat_{suffix}"
    if find_spec(qr_name) and find_spec(f"{__package__}.anchor"):
        flow = import_module(qr_name)
        _qr_middleware = flow.bind(import_module(f"{__package__}.anchor"), compat)
        if _qr_middleware:
            _qr_console = flow.console
    return (link.monitor if monitor else None), getattr(link, "sync_aliases", None)


_guard_monitor, _sync_aliases = _connect_guard() or (None, None)


class ConsolePlugins(ItemBindings, InstallHooks, Plugins):
    """Add explicit installation tasks to the console plugin manager."""


class Main(Pipeline, ItemExtensionMixin, ShopMixin, PluginMixin, RuntimeMixin, CharmDiscardMixin, RareEffectsMixin, StateMixin, ConfigMixin, SenderMixin, ItemsMixin, ModesMixin,
             CastingMixin, StaminaMixin, RecordsMixin, MessagesMixin, ProfitMixin,
             LoopMixin, OfferingMixin, ConsoleMixin, CommandMixin):
    VERSION = VERSION

    # 当前正在处理哪个账号（contextvar：异步任务之间互不串台）
    _UIN: contextvars.ContextVar[str | None] = contextvars.ContextVar(
        "fishing_uin", default=None
    )

    def __init__(self, hubs: dict[str, OneBotHub], conf: JsonConfig | None = None):
        self._init_runtime()
        self._charm_requests = {}
        self._discard_busy = set()
        self._rare_images = {}
        self._rare_tasks = set()
        self.hubs = Hubs(self, hubs)
        self._init_config(conf)
        if _sync_aliases:
            _sync_aliases(self._get("custom_sentence_map", ""))
        self._init_state()
        self._init_items()
        self._init_fishing()
        self._active_uins: set[str] | None = None  # 仅这些账号参与调度
        self._bite_sending: set[str] = set()
        self._web_runner = None
        self.cloud_updater = None
        self.plugins = ConsolePlugins(self)

    # -------------------------------------------------- 账号清单

    def apply_config(self, values):
        changed = super().apply_config(values)
        if _sync_aliases and "custom_sentence_map" in changed:
            _sync_aliases(self._get("custom_sentence_map", ""))
        if changed and getattr(self, "plugins", None):
            if "custom_sentence_map" in changed:
                self.plugins.refresh_commands()
            if set(changed) & {"group_a", "group_b", "accounts_json"} and self.plugins.item_status:
                self.plugins.reindex()
            for uid in self._all_uins() if "on_config" in self.plugins.subs else ():
                self.plugins.emit("on_config", uid)
        return changed

    def _known_accounts(self) -> list[str]:
        return [k for k in self._accounts if k != "_default"]

    def _all_uins(self) -> list[str]:
        """参与调度的账号：已有状态的 + 显式配置的（并补建状态）。

        只有真正配置了 OneBot 连接的账号才参与调度；移除某个协议端后，
        旧状态仍保留在文件里但不再发送。
        """
        uins = self._known_accounts()
        for uin in self._configured_uins():
            if uin not in uins:
                uins.append(uin)
                if uin not in self._accounts:
                    from .state import new_account_state

                    self._accounts[uin] = new_account_state()
        active = self._active_uins
        if active is not None:
            # 零账号模式（控制台无账号也能进）：调度清单为空，循环空转
            return [u for u in uins if u in active]
        return uins or ["_default"]

    # -------------------------------------------------- 生命周期

    async def on_loaded(self) -> None:
        try:
            await asyncio.to_thread(self._restore_deliveries, self._data_dir() / "rare-pending")
        except OSError:
            logger.warning("[出红] 无法访问待发缓存，继续启动")
        # 先恢复幽影 hold 再启动调度循环：重启后不能立刻抛竿
        try:
            self._restore_shade_holds()
        except Exception as e:  # noqa: BLE001
            logger.exception(f"[fishing] 恢复幽影 hold 失败: {type(e).__name__}: {e}")
        try:
            self.reset_weave_state_on_startup()
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[fishing] 重置编织启动状态失败: {type(e).__name__}: {e}")
        try:
            self.reset_starhole_state_on_startup()
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[fishing] 重置星孔启动状态失败: {type(e).__name__}: {e}")
        self._guard_watch = asyncio.create_task(_guard_monitor()) if _guard_monitor else None
        self._ensure_loop()

        # 用历史献祭记录回填钓鱼群清单：升级后 /祭品 立即可在旧群使用
        try:
            self._seed_fishing_groups()
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[fishing] 回填钓鱼群失败: {type(e).__name__}: {e}")

        # OCR 线程数按配置生效（弱设备调小，避免识别时整机卡顿）
        try:
            from . import ocr

            ocr.set_threads(int(self._get("ocr_threads", 2)))
            if self._get("cloud_mode", False) and self._get("ocr_threads", 2) == 1:
                ocr.limit_native_threads()
            ocr.set_parallel(int(self._get("ocr_parallel", 2) or 2))
        except Exception:  # noqa: BLE001
            pass

        from .cloud_update import CloudUpdater, ROOT, atomic_json
        self.cloud_updater = CloudUpdater(self)
        await self._start_webui()
        self.plugins.start()
        nonce = os.environ.get("FISH_CLOUD_HEALTH_NONCE")
        if nonce and (not self.webui_enable or self._web_runner is not None):
            health = ROOT / "data/cloud-update/health.json"
            health.parent.mkdir(parents=True, exist_ok=True)
            atomic_json(health, {"version": self.VERSION, "nonce": nonce, "pid": os.getpid()})

        uins = self._all_uins()
        logger.info(f"[fishing] 参与调度的账号: {', '.join(uins)}")
        self._log_effective_config(uins)
        if len(uins) > 1:
            self._save_state()

        if uins:
            self._background(self._bootstrap())

    def _log_effective_config(self, uins: list[str]) -> None:
        """启动时把每个账号的生效配置写进日志，避免“面板开了但引擎没开”。"""
        for uin in uins:
            token = self._UIN.set(uin)
            try:
                diag(
                    "cfg.effective",
                    "INFO",
                    uin=uin,
                    enabled=self.enabled,
                    dry_run=self.dry_run,
                    group_a=self.group_a,
                    group_b=self.group_b,
                    game_bot=self.game_bot,
                    mode=self.fishing_mode(),
                    offering_record=self._get("offering_record", True),
                    offering_auto_reply=self._get("offering_auto_reply", True),
                    skip_shade=self.offering_skip_shade,
                    skip_src=self._acc_source_for(uin, "offering_skip_shade"),
                    console_level=self._get("log_level", "INFO"),
                )
            finally:
                self._UIN.reset(token)

    async def on_unloaded(self) -> None:
        await self.plugins.close()
        watch = getattr(self, "_guard_watch", None)
        if watch:
            watch.cancel()
            await asyncio.gather(watch, return_exceptions=True)
        if self.cloud_updater:
            await self.cloud_updater.close()
        if self._task and not self._task.done():
            self._task.cancel()
            logger.info("[fishing] 调度循环已停止")
        pending = self._jobs | self._rare_tasks | {
            t for window in self._rare_images.values() for t in window.values()}
        if self._task:
            pending.add(self._task)
        for t in pending:
            t.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        self._task = None
        self._flush_state()
        book = self._offering_book_obj
        if book is not None:
            try:
                book.flush()
            except Exception:  # noqa: BLE001
                pass
        await self._stop_webui()

    async def _start_webui(self) -> None:
        if not self.webui_enable:
            logger.info("[fishing] 控制台已禁用（webui_enable=false）")
            return
        from aiohttp import web

        from . import webui

        # Older installers preserve platform-specific schemas.
        from .webui import config_api
        # 旧版热更新安装器保留原有 schema、配置页面和体力调度模块。
        retired = "invert_ignore_stamina_gate"
        config_api.ACCOUNT_FIELD_META = [
            field for field in config_api.ACCOUNT_FIELD_META if field["key"] != retired
        ]
        config_api.ACCOUNT_KEYS = tuple(k for k in config_api.ACCOUNT_KEYS if k != retired)
        config_api.ACCOUNT_TYPES.pop(retired, None)
        original_schema = config_api._schema
        if not getattr(original_schema, "_wave_labels", False):
            def wave_schema():
                schema = original_schema()
                schema.pop(retired, None)
                for key, spec in ACCOUNT_SCHEMA_ADDITIONS.items():
                    schema.setdefault(key, spec.copy())
                if "invert_min_cast_stamina" in schema:
                    schema["invert_min_cast_stamina"]["hint"] = (
                        "仅在每轮开始时检查。0 表示够一竿即可。开始后连续抛到体力不足，免消耗生效时可直接起抛。"
                    )
                for key, labels in {'auto_cleanse_giant_wave': {'description': '巨浪超过3层时自动使用104', 'account_label': '巨浪≥4 层时使用 104', 'hint': '账号级开关。背包或抛竿提示确认巨浪超过3层时，确认上次背包快照仍有104后，在下一次抛竿前尝试使用一次。'}, 'forward_rare_catch_images': {'description': '将红色效果窗口截图私聊给管理员', 'account_label': '巨浪≥4 层时通知管理员并发图', 'hint': '账号级开关。巨浪超过3层时，背包或抛竿提示确认后，将上次收竿至确认之间游戏机器人的图片和“出红啦出红啦”私聊给账号与全局管理员。首次达标和层数增加时各通知一次，净化成功后清零。'}}.items():
                    if key in schema:
                        schema[key].update(labels)
                return schema
            wave_schema._wave_labels = True
            config_api._schema = wave_schema
        for key, spec in ACCOUNT_SCHEMA_ADDITIONS.items():
            if key not in config_api.ACCOUNT_KEYS:
                config_api.ACCOUNT_FIELD_META.append(dict(key=key, label=spec["account_label"],
                                                          type=spec["type"], modes=[]))
                config_api.ACCOUNT_KEYS += (key,)
                config_api.ACCOUNT_TYPES[key] = spec["type"]
                for group, _, fields in config_api.GROUPS:
                    if group == "account_template" and key not in fields:
                        fields.append(key)

        last_exc: Exception | None = None
        for attempt in range(20):
            app = webui.build_app(self)
            if _component_channel:
                app.router.add_get("/api/update/private", _component_channel.handle)
                app.router.add_post("/api/update/private", _component_channel.handle)
            if _qr_middleware:
                app.middlewares.append(_qr_middleware)
            self._bind_runtime(app)
            self.plugins.bind_items_ui(app)

            @web.middleware
            async def current_settings(request, handler):
                response = await handler(request)
                if (request.path == "/api/status" and request.method == "GET" and
                        request.query.get("tasks") == "1" and response.status == 200):
                    import json
                    from .flow8.diagnostics import snapshot
                    data = json.loads(response.body)
                    for row in data.get("accounts", []):
                        row["runtime"] = snapshot(self, str(row["uin"]))
                    response.text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
                if request.path == "/api/config" and request.method == "GET" and response.status == 200:
                    import json
                    data = json.loads(response.body)
                    for row in data.get("accounts", []):
                        row.pop(retired, None)
                        for key, spec in ACCOUNT_SCHEMA_ADDITIONS.items():
                            row[key] = self._acc_get_for(row["uin"], key, spec["default"])
                        row.get("overrides", {}).pop(retired, None)
                    response.text = json.dumps(data, ensure_ascii=False)
                return response
            app.middlewares.append(current_settings)
            # 5.23.7 的安装器保留平台原有的 item-list.js。由签名包提供新资源。
            from pathlib import Path
            asset = Path(__file__).resolve().parents[1] / "web/assets/item-list-5238.js"
            if asset.is_file():
                @web.middleware
                async def item_list(request, handler):
                    if request.path == "/assets/item-list.js" and request.method in ("GET", "HEAD"):
                        return web.FileResponse(asset, headers={"Cache-Control": "no-cache"})
                    return await handler(request)
                app.middlewares.append(item_list)
            @web.middleware
            async def default_console(request, handler):
                if request.path == "/assets/console-pc.js" and request.method == "GET":
                    js = asset.with_name(f"console-{VERSION}.js")
                    if not js.is_file():
                        js = asset.with_name("console-pc.js")
                    if js.is_file():
                        text = js.read_text("utf-8-sig")
                        if _qr_console:
                            text = _qr_console(text)
                        text = text.replace('"offering", "overview", "settings"].indexOf(view)',
                                            '"offering", "overview", "settings", "automation"].indexOf(view)')
                        text = text.replace('switchSettingsTab("defaults");',
                                            'if(document.querySelector("#auto524")){document.querySelector(\'[data-view-link="automation"]\').click();document.querySelector("#auto524 > details:last-child").open=true;}else switchSettingsTab("defaults");')
                        text = text.replace("setInterval(pollVisibleStatus, 2500)",
                                            "setInterval(pollVisibleStatus, 5000)")
                        text = text.replace("if (!document.hidden) refreshAccountEntries();",
                                            "if (!document.hidden && location.hash === '#accounts') refreshAccountEntries();")
                        return web.Response(text=text, content_type="application/javascript",
                                            headers={"Cache-Control": "no-cache"})
                return await handler(request)
            app.middlewares.append(default_console)
            runner = web.AppRunner(app)
            try:
                await runner.setup()
                site = web.TCPSite(runner, self.webui_host, self.webui_port)
                await site.start()
                self._web_runner = runner
                logger.info(
                    f"[fishing] 控制台已启动: http://{self.webui_host}:{self.webui_port}/"
                )
                return
            except Exception as e:  # noqa: BLE001
                last_exc = e
                try:
                    await runner.cleanup()
                except Exception:  # noqa: BLE001
                    pass
                if attempt < 19:
                    # 自重启时旧进程端口可能还没释放：短重试
                    await asyncio.sleep(0.5)
        logger.error(f"[fishing] 控制台启动失败（端口被占用？）: {last_exc}")

    async def _stop_webui(self) -> None:
        runner = getattr(self, "_web_runner", None)
        if runner is None:
            return
        try:
            await runner.cleanup()
        except Exception:  # noqa: BLE001
            pass
        self._bite_sending: set[str] = set()
        self._web_runner = None
