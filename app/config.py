"""配置加载：plugin.json（全局+账号覆盖）、standalone.json（OneBot 条目）、schema 默认值。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .logutil import diag, logger, set_console_level


class JsonConfig(dict):
    """dict 子类，支持原子写盘。"""

    def __init__(self, path: str | Path, data: dict[str, Any] | None = None):
        super().__init__(data or {})
        self.path = Path(path)

    def save_config(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(
            json.dumps(self, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        tmp.replace(self.path)

    def get(self, key: str, default: Any = None) -> Any:
        return dict.get(self, key, default)

    def setdefault(self, key: str, default: Any = None) -> Any:
        return dict.setdefault(self, key, default)


def load_json(path: str | Path, default: dict[str, Any] | None = None) -> JsonConfig:
    p = Path(path)
    data = default or {}
    if p.exists():
        try:
            parsed = json.loads(p.read_text(encoding="utf-8-sig"))
            if isinstance(parsed, dict):
                # 缺键合并 schema 默认：旧版写出的 plugin.json 没有后来新增的键
                # （如 item_blacklist）时，引擎会回落到硬编码兜底值，而 WebUI 按
                # schema 默认回显——出现「面板显示已禁用、引擎还在用」的错位。
                data = {**data, **parsed}
        except Exception:  # noqa: BLE001
            data = default or {}
    return JsonConfig(p, data)


# 旧安装包仍可能携带默认开启整目录清理的 schema。
CLEANUP_OPT_IN = {"qq_media_cleanup_delete_nt_data", "purge_qq_history"}


def schema_defaults(schema_path: str | Path) -> dict[str, Any]:
    """从 _conf_schema.json 取每个键的默认值。"""
    schema = json.loads(Path(schema_path).read_text(encoding="utf-8-sig"))
    return {
        key: False if key in CLEANUP_OPT_IN else meta.get("default")
        for key, meta in schema.items()
        if isinstance(meta, dict) and key != "invert_ignore_stamina_gate"
    }


def load_standalone(path: str | Path) -> dict[str, Any]:
    """读 standalone.json；容忍误粘贴多个 JSON 对象（自动合并 onebot 数组）。"""
    path = Path(path)
    if not path.exists():
        raise SystemExit(f"缺少配置文件: {path}")
    text = path.read_text(encoding="utf-8-sig")
    decoder = json.JSONDecoder()
    docs: list[Any] = []
    index = 0
    length = len(text)
    while True:
        while index < length and text[index].isspace():
            index += 1
        if index >= length:
            break
        try:
            obj, end = decoder.raw_decode(text, index)
        except json.JSONDecodeError as exc:
            raise SystemExit(
                f"standalone.json 格式错误：第 {exc.lineno} 行第 {exc.colno} 列：{exc.msg}"
            ) from exc
        docs.append(obj)
        index = end
    if not docs:
        raise SystemExit("standalone.json 是空文件")
    if len(docs) == 1:
        data = docs[0]
        if not isinstance(data, dict):
            raise SystemExit("standalone.json 顶层必须是 JSON 对象")
        return data

    merged: dict[str, Any] = {"onebot": []}
    for doc in docs:
        if not isinstance(doc, dict):
            continue
        entries = doc.get("onebot")
        if isinstance(entries, list):
            merged["onebot"].extend(entries)
        else:
            for key, value in doc.items():
                merged.setdefault(key, value)
    logger.warning(
        f"[standalone] 检测到 {len(docs)} 个 JSON 对象，已合并为 "
        f"{len(merged['onebot'])} 个 onebot 条目"
    )
    return merged


# ---------------------------------------------------------------- 配置访问混入

PLUGIN_NAME = "fishing"


class ConfigMixin:
    """Main 的配置部分：全局配置 + accounts_json 按账号覆盖。"""

    conf: JsonConfig | None

    def _init_config(self, conf: JsonConfig | None) -> None:
        self.conf = conf
        if isinstance(conf, JsonConfig) and not conf.get("_offering_29_migrated"):
            # 一次性重置。避免用损坏配置回退得到的默认值覆盖原文件。
            if conf.path.exists():
                try:
                    if not isinstance(json.loads(conf.path.read_text("utf-8-sig")), dict):
                        return
                except (OSError, ValueError):
                    return
            conf["offering_min_stamina"] = 29
            conf["_offering_29_migrated"] = True
            try:
                conf.save_config()
            except OSError:
                conf.pop("_offering_29_migrated", None)
                logger.exception("[献祭] 阈值迁移保存失败，下次启动重试")

    def _get(self, key: str, default: Any) -> Any:
        if key in CLEANUP_OPT_IN:
            return bool(self.conf and self.conf.get(key) is True)
        if self.conf is None:
            return default
        try:
            value = self.conf.get(key, default)
        except Exception:
            return default
        return default if value is None else value

    def _set(self, key: str, value: Any) -> None:
        """改配置并落盘。"""
        if self.conf is None:
            return
        try:
            self.conf[key] = value
            self.conf.save_config()
            if key == "log_level":
                set_console_level(value)
        except Exception as e:
            logger.warning(f"[{PLUGIN_NAME}] 保存配置失败: {e}")

    # -------------------------------------------------- 按账号覆盖

    def _account_overrides_data(self) -> dict:
        """解析 accounts_json；非法 JSON 只告警一次，避免每 tick 刷屏。"""
        raw = str(self._get("accounts_json", "") or "").strip()
        if not raw:
            return {}
        try:
            if raw == getattr(self, "_parsed_accounts_key", None):
                return self._parsed_accounts.copy()
            data = json.loads(raw)
        except Exception as exc:  # noqa: BLE001
            if not getattr(self, "_accounts_json_warned", False):
                diag(
                    "cfg.invalid_accounts_json",
                    "WARNING",
                    error=f"{type(exc).__name__}: {exc}",
                )
                self._accounts_json_warned = True
            return {}
        if not isinstance(data, dict):
            return {}
        self._accounts_json_warned = False
        self._parsed_accounts_key, self._parsed_accounts = raw, data
        return data.copy()

    def _account_override_for(self, uin: str) -> dict:
        """指定账号的配置覆盖；找不到时按 "*" 兜底。"""
        key = str(uin or "")
        if not key:
            return {}
        data = self._account_overrides_data()
        entry = data.get(key) or data.get("*")
        return entry if isinstance(entry, dict) else {}

    def _account_override(self) -> dict:
        """当前账号的配置覆盖。"""
        uin = str(self._UIN.get() or self._default_uin or "")
        return self._account_override_for(uin)

    def _acc_get_for(self, uin: str, key: str, default):
        """指定账号的生效配置：账号覆盖优先，没有就回落全局。"""
        override = self._account_override_for(uin)
        if key in override:
            value = override[key]
            if value is not None and str(value).strip() != "":
                return value
        return self._get(key, default)

    def _acc_source_for(self, uin: str, key: str) -> str:
        """值来自账号覆盖还是全局（含 schema 默认），用于诊断日志。"""
        override = self._account_override_for(uin)
        if key in override:
            value = override[key]
            if value is not None and str(value).strip() != "":
                return "account"
        return "global"

    def _acc_get(self, key: str, default):
        """账号覆盖优先，没有就回落到全局配置。"""
        uin = str(self._UIN.get() or self._default_uin or "")
        return self._acc_get_for(uin, key, default)

    @staticmethod
    def _split_admin_ids(raw: object) -> set[str]:
        text = str(raw or "").replace("，", ",")
        return {part.strip() for part in text.split(",") if part.strip()}

    def _global_admin_ids(self) -> set[str]:
        """全局 admin_ids（/fish 与 /收益 的跨账号管理员）。"""
        return self._split_admin_ids(self._get("admin_ids", ""))

    def _admin_qq_for(self, uin: str) -> set[str]:
        """指定账号的 admin_qq（账号级管理员，兼容逗号分隔）。"""
        return self._split_admin_ids(self._acc_get_for(uin, "admin_qq", ""))

    def _set_account_override(self, uin: str, key: str, value) -> None:
        """写单个账号的配置覆盖并落盘（群指令与 WebUI 共用）。"""
        target = str(uin or "")
        if not target:
            raise ValueError("缺 uin")
        data = self._account_overrides_data()
        entry = data.get(target)
        if not isinstance(entry, dict):
            entry = {}
        data[target] = {**entry, str(key): value}
        self.apply_config({"accounts_json": json.dumps(data, ensure_ascii=False)})

    def _reset_account_overrides(self, uin: str, keys) -> list[str]:
        """删除指定账号的若干覆盖，让这些字段回落全局模板。

        条目删空后连同账号键一起移除，保持 accounts_json 干净。
        """
        target = str(uin or "")
        if not target or target == "*":
            return []
        wanted: list[str] = []
        seen: set[str] = set()
        for key in keys or []:
            name = str(key or "")
            if not name or name in seen:
                continue
            seen.add(name)
            wanted.append(name)
        if not wanted:
            return []
        data = self._account_overrides_data()
        entry = data.get(target)
        if not isinstance(entry, dict):
            return []
        entry = dict(entry)
        removed = [key for key in wanted if key in entry]
        if not removed:
            return []
        for key in removed:
            entry.pop(key, None)
        if entry:
            data[target] = entry
        else:
            data.pop(target, None)
        self.apply_config({"accounts_json": json.dumps(data, ensure_ascii=False)})
        return removed

    def _configured_uins(self) -> list[str]:
        """accounts_json 里显式列出的账号（不含 *）。"""
        data = self._account_overrides_data()
        return [str(k) for k in data if str(k) != "*"]

    def apply_config(self, values: dict) -> list[str]:
        """批量写插件配置（网页保存用）。返回变更的键。"""
        if self.conf is None:
            return []
        changed: list[str] = []
        for key, value in values.items():
            try:
                if self.conf.get(key) != value:
                    self.conf[key] = value
                    changed.append(key)
            except Exception:  # noqa: BLE001
                self.conf[key] = value
                changed.append(key)
        try:
            self.conf.save_config()
            if "log_level" in changed:
                set_console_level(self.conf.get("log_level", "INFO"))
            if "accounts_json" in changed:
                self._accounts_json_warned = False
        except Exception as e:  # noqa: BLE001
            logger.error(f"[{PLUGIN_NAME}] 保存插件配置失败: {e}")
        return changed

    # -------------------------------------------------- 常用配置的属性封装

    @property
    def dry_run(self) -> bool:
        return bool(self._acc_get("dry_run", self._get("dry_run", True)))

    @property
    def enabled(self) -> bool:
        return bool(self._acc_get("enabled", self._get("enabled", False)))

    @property
    def bag_auto_page(self) -> bool:
        return self._acc_get("bag_auto_page", True) is True

    @property
    def item_use_enabled(self) -> bool:
        """账号级：是否允许自动使用道具（含鱼饵/体力药/免体力药/buff）。"""
        return bool(self._acc_get("item_use_enabled", True))

    @property
    def item_discard_enabled(self) -> bool:
        """账号级：是否允许自动丢弃道具。"""
        return bool(self._acc_get("item_discard_enabled", True))

    @property
    def bait_dual_enabled(self) -> bool:
        """账号级：是否尝试双鱼饵（仍需鱼竿 Lv≥24）。"""
        return bool(self._acc_get("bait_dual_enabled", False))

    @property
    def group_a(self) -> str:
        return str(self._acc_get("group_a", "")).strip()

    @property
    def group_b(self) -> str:
        return str(self._acc_get("group_b", "")).strip()

    @property
    def game_bot(self) -> str:
        return str(self._acc_get("game_bot_qq", "")).strip()

    @property
    def admin_qq(self) -> str:
        """账号级管理员 QQ（逗号分隔多个）；空表示只认全局 admin_ids。"""
        return str(self._acc_get("admin_qq", "") or "").strip()

    @property
    def stamina_cost(self) -> int:
        return int(self._acc_get("stamina_cost", self._get("stamina_cost", 15)))

    @property
    def invert_min_cast_stamina(self) -> int:
        """倒转模式起抛体力门槛；0=仅要求够一次抛竿消耗。账号覆盖优先。"""
        try:
            return max(0, int(self._acc_get(
                "invert_min_cast_stamina",
                self._get("invert_min_cast_stamina", 0),
            ) or 0))
        except (TypeError, ValueError):
            return 0

    # 旧安装包保留的 stamina.py 和 config_api.py 仍会读取这个属性。
    # 固定关闭绕过路径，旧配置中的全局值和账号覆盖都不再生效。
    invert_ignore_stamina_gate = False

    @property
    def refresh_every_casts(self) -> int:
        """每成功抛出 N 杆强制走一次完整刷新链；0=关闭。账号覆盖优先。"""
        try:
            return max(0, int(self._acc_get(
                "refresh_every_casts",
                self._get("refresh_every_casts", 20),
            ) or 0))
        except (TypeError, ValueError):
            return 0

    @property
    def rotate_record_every(self) -> int:
        """轮转（含星孔轮转）每 N 杆丰收查一次记录；0=关闭（沿用 refresh_every_casts）。"""
        try:
            return max(0, int(self._acc_get(
                "rotate_record_every",
                self._get("rotate_record_every", 0),
            ) or 0))
        except (TypeError, ValueError):
            return 0


    @property
    def stamina_regen(self) -> int:
        return max(
            1,
            int(self._acc_get(
                "stamina_regen_seconds", self._get("stamina_regen_seconds", 360)
            )),
        )

    @property
    def stamina_max_setting(self) -> int:
        """配置里的体力上限；0 表示未知。仅在回执还没给出上限时兜底。"""
        try:
            return max(
                0, int(self._acc_get("stamina_max", self._get("stamina_max", 0)) or 0)
            )
        except (TypeError, ValueError):
            return 0

    @property
    def stamina_overflow_enable(self) -> bool:
        """账号级：是否允许体力药把体力顶到上限以上。"""
        return bool(self._acc_get(
            "stamina_overflow_enable",
            self._get("stamina_overflow_enable", False),
        ))

    @property
    def stamina_overflow_max(self) -> int:
        """允许超过体力上限的最大点数；0 = 不允许。"""
        try:
            value = int(self._acc_get(
                "stamina_overflow_max",
                self._get("stamina_overflow_max", 0),
            ) or 0)
        except (TypeError, ValueError):
            return 0
        return max(0, value)

    @property
    def karma_cap(self) -> int:
        return int(self._acc_get("karma_cap", self._get("karma_cap", 1000)))

    @property
    def spirit_cap(self) -> int:
        return int(self._acc_get("spirit_cap", self._get("spirit_cap", 1000)))

    @property
    def blasphemy_enabled(self) -> bool:
        """账号级：业力高于阈值时，抛竿指令末尾追加「渎神」。"""
        return bool(self._acc_get("blasphemy_enable", False))

    @property
    def blasphemy_threshold(self) -> int:
        """渎神触发阈值：只有当前业力严格大于该值才追加。"""
        try:
            return max(0, int(self._acc_get("blasphemy_threshold", 0) or 0))
        except (TypeError, ValueError):
            return 0

    @property
    def blasphemy_discount(self) -> bool:
        """账号级：当前有减耗时，渎神一次扣 300 业力（否则 600）。"""
        return bool(self._acc_get("blasphemy_discount", False))

    @property
    def blasphemy_cost(self) -> int:
        """渎神一次消耗的业力：默认 600，有减耗 300。"""
        return 300 if self.blasphemy_discount else 600

    @property
    def max_casts(self) -> int:
        """单轮抛竿上限；0 表示不限制（默认，靠 cast_interval 控速）。"""
        return max(0, int(self._get("max_casts", 0)))

    @property
    def min_interval(self) -> float:
        return max(0.5, float(self._get("min_send_interval", 3.0)))

    @property
    def cast_interval(self) -> float:
        """两次抛竿之间的最小间隔，防止连发。"""
        return max(1.0, float(self._get("cast_interval_seconds", 5.0)))

    @property
    def bag_refresh_seconds(self) -> int:
        """背包快照有效期，超过就先查一次再用道具。"""
        return max(30, int(self._get("bag_refresh_seconds", 120)))

    @property
    def offering_stats_enabled(self) -> bool:
        """本账号是否允许 /祭品、/献祭 发送统计。

        5.11.2 起只认账号级配置，默认关闭；新账号必须在账号配置里显式打开。
        全局 offering_stats_enabled 不再作为总开关（保留字段兼容旧配置）。
        """
        return bool(self._acc_get("offering_stats_enabled", False))

    @property
    def offering_skip_shade(self) -> bool:
        """账号级：遇到幽影提示不自动上供，等游戏超时消散。"""
        return bool(self._acc_get(
            "offering_skip_shade", self._get("offering_skip_shade", False)
        ))

    @property
    def auto_cleanse_giant_wave(self) -> bool:
        return bool(self._acc_get("auto_cleanse_giant_wave", False))

    @property
    def forward_rare_catch_images(self) -> bool:
        return bool(self._acc_get("forward_rare_catch_images", False))

    # -------------------------------------------------- WebUI 相关配置

    @property
    def webui_enable(self) -> bool:
        return bool(self._get("webui_enable", True))

    @property
    def webui_host(self) -> str:
        return str(self._get("webui_host", "127.0.0.1")).strip() or "127.0.0.1"

    @property
    def webui_port(self) -> int:
        return int(self._get("webui_port", 6190))

    @property
    def webui_token(self) -> str:
        return str(self._get("webui_token", "") or "")

    # -------------------------------------------------- 名单类

    def _blacklist(self) -> set[str]:
        """旧启动器仍调用此方法，展示当前全局道具策略。"""
        from .item_policy import get_item_policy
        from .item_catalog import CATALOG
        store = get_item_policy(self)
        return {str(i) for i in CATALOG if store.mode("", i) == "off"}

    def _signin_times(self) -> list:
        from datetime import datetime as _dt

        raw = str(self._get("signin_times", "01:00,13:00"))
        out = []
        for part in raw.split(","):
            part = part.strip()
            if not part:
                continue
            try:
                out.append(_dt.strptime(part, "%H:%M").time())
            except ValueError:
                logger.warning(f"[{PLUGIN_NAME}] 无法解析签到时间: {part!r}")
        return out
