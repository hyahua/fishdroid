"""道具列表策略：全局默认 + 账号稀疏覆盖。

存储在 plugin.json 的 `item_policies`（JSON 字符串），避免账号字段白名单
把新结构静默删掉。策略只描述“是否允许自动使用/丢弃/装饵”，库存与生效中
状态仍来自 state。
"""
from __future__ import annotations

import json
import time
from typing import Any

from . import item_catalog, parser

MODES = {"use", "discard", "off", "blocked", "bait"}
POLICY_VERSION = 2
UI_ITEM_IDS = item_catalog.list_item_ids()


def _split_ids(raw: Any) -> list[str]:
    if isinstance(raw, (list, tuple, set)):
        return [str(x).strip() for x in raw if str(x).strip()]
    return [x.strip() for x in str(raw or "").replace("，", ",").split(",") if x.strip()]


def _truthy(raw: Any, default: bool = False) -> bool:
    if isinstance(raw, bool):
        return raw
    text = str(raw or "").strip().lower()
    if not text:
        return default
    return text in ("1", "true", "yes", "on", "是")


def default_mode(item_id: int | str | dict | None) -> str:
    """图鉴默认策略：普通消耗品可用，鱼饵自动装，护符/手动项关闭。"""
    if isinstance(item_id, dict):
        item_id = item_id.get("id")
    try:
        iid = int(item_id)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return "blocked"
    row = item_catalog.get(iid)
    if not row:
        return "blocked"
    cat, act = row[1], row[2]
    if cat == "bait":
        return "bait"
    if cat == "charm":
        return "off"
    if cat in ("currency", "status", "negative") or act in ("unusable", "avoid", "equip", "event"):
        return "blocked"
    if item_catalog.is_manual_only(iid):
        return "off"
    return "use"


def _valid_mode(item_id: int, mode: str) -> str:
    """按图鉴硬约束夹紧用户策略。"""
    mode = str(mode or "").strip().lower()
    if mode == "inherit":
        return mode
    if mode not in MODES:
        return default_mode(item_id)
    row = item_catalog.get(item_id)
    if not row:
        return "blocked"
    cat, act = row[1], row[2]
    if cat == "charm":
        return "off"
    if cat in ("currency", "status", "negative") or act in ("unusable", "avoid", "equip", "event"):
        return "blocked"
    if mode == "bait" and cat != "bait":
        return default_mode(item_id)
    if cat != "bait" and mode == "discard":
        # 护符/手动特殊项可以显式丢弃；普通道具也允许
        return "discard"
    if item_catalog.is_manual_only(item_id) and mode in ("use", "bait"):
        return "off"
    return mode


def _active_entry(entry: Any) -> tuple[int | None, str]:
    """「生效中」条目可能是名字、数字 ID 或 {id,name}，统一成 (id, name)。"""
    if isinstance(entry, dict):
        try:
            iid = int(entry.get("id") or 0) or None
        except (TypeError, ValueError):
            iid = None
        return iid, str(entry.get("name") or "").strip()
    text = str(entry or "").strip()
    if text.isdigit():
        return int(text), item_catalog.name_of(int(text))
    return item_catalog.id_by_name(text), text


class ItemPolicyStore:
    """读写 item_policies，并解析每个账号的有效策略。"""

    def __init__(self, plugin):
        self.plugin = plugin
        self._data: dict[str, Any] | None = None

    # -------------------------------------------------- 存储

    def reload(self) -> None:
        self._data = None

    def _load(self) -> dict[str, Any]:
        if self._data is not None:
            return self._data
        raw = self.plugin._get("item_policies", "")
        data: dict[str, Any] = {}
        try:
            parsed = json.loads(str(raw or "{}"))
            if isinstance(parsed, dict):
                data = parsed
        except Exception:  # noqa: BLE001
            data = {}
        if not isinstance(data.get("default"), dict):
            data["default"] = {}
        if not isinstance(data.get("accounts"), dict):
            data["accounts"] = {}
        if not isinstance(data["default"].get("items"), dict):
            data["default"]["items"] = {}
        if int(data.get("version") or 0) < POLICY_VERSION and not data["default"]["items"]:
            self._migrate_legacy(data)
        self._data = data
        return data

    def _save(self) -> None:
        data = self._load()
        text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        try:
            self.plugin.apply_config({"item_policies": text})
        except Exception:  # noqa: BLE001
            self.plugin.conf["item_policies"] = text
            try:
                self.plugin.conf.save_config()
            except Exception:  # noqa: BLE001
                pass
        self._data = data

    def _migrate_legacy(self, data: dict[str, Any]) -> None:
        """把旧 item_blacklist/discard_ids/自动丢弃/鱼饵配置迁入全局默认。"""
        items: dict[str, Any] = data["default"]["items"]

        for raw in _split_ids(self.plugin._get("item_blacklist", "")):
            if raw.isdigit():
                items[raw] = {"mode": "blocked"}

        for raw in _split_ids(self.plugin._get("discard_ids", "")):
            if not raw.isdigit():
                continue
            iid = int(raw)
            if item_catalog.is_charm(iid):
                continue
            items[raw] = {"mode": "discard"}

        if _truthy(self.plugin._get("auto_discard_transform", True), True):
            for iid in (34, 36, 91):
                items.setdefault(str(iid), {"mode": "discard"})

        auto_bait = _truthy(self.plugin._get("auto_equip_bait", True), True)
        for iid in item_catalog.list_item_ids():
            if not item_catalog.is_bait(iid):
                continue
            items.setdefault(str(iid), {"mode": "bait" if auto_bait else "off"})

        bait_order = _split_ids(self.plugin._get("bait_ids", ""))
        for order, raw in enumerate(bait_order):
            if raw.isdigit():
                row = items.setdefault(raw, {"mode": "bait"})
                if isinstance(row, dict):
                    row["order"] = order

        for iid in item_catalog.list_item_ids():
            key = str(iid)
            if key in items:
                continue
            default = default_mode(iid)
            items[key] = {"mode": default}

        data["version"] = POLICY_VERSION
        data["default"]["items"] = items
        data["accounts"] = data.get("accounts") if isinstance(data.get("accounts"), dict) else {}

    # -------------------------------------------------- 有效策略

    def _account_items(self, uin: str) -> dict[str, Any]:
        data = self._load()
        entry = data.get("accounts", {}).get(str(uin))
        if not isinstance(entry, dict):
            return {}
        items = entry.get("items")
        return items if isinstance(items, dict) else {}

    def default_items(self) -> dict[str, Any]:
        return self._load()["default"]["items"]

    def effective(self, uin: str, item_id: int | str) -> tuple[str, str, int]:
        """返回 (mode, source, bait_order)。"""
        key = str(item_id)
        try:
            iid = int(item_id)
        except (TypeError, ValueError):
            return "blocked", "hard", 0
        if item_catalog.is_charm(iid):
            # 护符只展示/录入，永远不自动使用、不自动丢弃。
            return "off", "hard", 0

        account_items = self._account_items(uin)
        row = account_items.get(key)
        if isinstance(row, dict) and row.get("mode"):
            mode = _valid_mode(iid, str(row.get("mode")))
            return mode, "account", int(row.get("order") or 0)

        row = self.default_items().get(key)
        if isinstance(row, dict) and row.get("mode"):
            mode = _valid_mode(iid, str(row.get("mode")))
            return mode, "global", int(row.get("order") or 0)

        return default_mode(iid), "default", 0

    def mode(self, uin: str, item_id: int | str) -> str:
        return self.effective(uin, item_id)[0]

    def source(self, uin: str, item_id: int | str) -> str:
        return self.effective(uin, item_id)[1]

    def bait_order(self, uin: str, item_id: int | str) -> int:
        return self.effective(uin, item_id)[2]

    # -------------------------------------------------- 写入

    def set_items(self, uin: str, items: dict[str, Any], scope: str = "account") -> list[str]:
        data = self._load()
        scope = "default" if scope == "default" or str(uin) == "*" else "account"
        if scope == "default":
            target = data["default"]["items"]
        else:
            accounts = data["accounts"]
            entry = accounts.setdefault(str(uin), {})
            if not isinstance(entry, dict):
                entry = {}
                accounts[str(uin)] = entry
            target = entry.setdefault("items", {})
            if not isinstance(target, dict):
                target = {}
                entry["items"] = target

        changed: list[str] = []
        for raw_id, change in (items or {}).items():
            key = str(raw_id)
            if not key.isdigit():
                continue
            iid = int(key)
            if iid not in item_catalog.CATALOG:
                continue
            if not isinstance(change, dict):
                continue
            mode = str(change.get("mode") or "").strip().lower()
            if mode == "inherit" and scope == "account":
                if target.pop(key, None) is not None:
                    changed.append(key)
                continue
            if mode not in MODES:
                continue
            mode = _valid_mode(iid, mode)
            row = target.get(key)
            if not isinstance(row, dict):
                row = {}
            if row.get("mode") != mode:
                changed.append(key)
            row["mode"] = mode
            order = change.get("order")
            if item_catalog.is_bait(iid) and order is not None:
                try:
                    row["order"] = max(0, int(order))
                except (TypeError, ValueError):
                    pass
            target[key] = row

        if changed:
            self._save()
        return changed

    def clear_account_items(self, uin: str) -> int:
        """清空某账号的全部道具覆盖，使其完全跟随全局默认。

        只动 item_policies.accounts[uin].items，不碰账号的其他配置字段。
        返回清掉的覆盖条数。
        """
        data = self._load()
        entry = data.get("accounts", {}).get(str(uin))
        if not isinstance(entry, dict):
            return 0
        items = entry.get("items")
        if not isinstance(items, dict) or not items:
            return 0
        count = len(items)
        entry["items"] = {}
        self._save()
        return count

    # -------------------------------------------------- 列表

    def catalog_rows(self, uin: str, sort: str = "id", scope: str = "account") -> list[dict[str, Any]]:
        policy_uin = "*" if scope == "default" else str(uin)
        token = self.plugin._UIN.set(str(uin))
        try:
            state = self.plugin._state
            items = {str(it.get("id")): it for it in (state.get("items") or [])}
            uses = state.get("item_uses") or {}
            active_names = state.get("active_effects") or []
            active_ids = {
                iid for iid, _ in (_active_entry(entry) for entry in active_names)
                if iid is not None
            }
            slots = {str(s.get("id")): s for s in (state.get("bait_slots") or []) if isinstance(s, dict)}
            rows: list[dict[str, Any]] = []
            for iid in UI_ITEM_IDS:
                row = item_catalog.get(iid)
                if not row:
                    continue
                name, cat, act, effect = row
                mode, source, order = self.effective(policy_uin, iid)
                live = items.get(str(iid)) or {}
                held = live.get("held")
                total = live.get("total")
                try:
                    uses_left = int(uses.get(str(iid)) or 0)
                except (TypeError, ValueError):
                    uses_left = 0
                slot = slots.get(str(iid)) or {}
                rows.append(
                    {
                        "id": iid,
                        "name": name,
                        "category": cat,
                        "category_label": item_catalog.category_label(iid),
                        "action": act,
                        "action_label": item_catalog.action_label(iid),
                        "effect": effect,
                        "effect_group": item_catalog.effect_group(iid),
                        "effect_order": item_catalog.effect_order(iid),
                        "mode": mode,
                        "source": source,
                        "hard_locked": item_catalog.is_hard_locked(iid),
                        "manual_only": item_catalog.is_manual_only(iid),
                        "order": order,
                        "held": held,
                        "total": total,
                        "uses_left": uses_left,
                        "active": bool(iid in active_ids or uses_left > 0),
                        "bait_slot": int(slot.get("slot") or 0),
                        "bait_empty": bool(slot.get("empty")),
                    }
                )
        finally:
            self.plugin._UIN.reset(token)

        if sort == "effect":
            rows.sort(key=lambda r: (r["effect_order"], r["id"]))
        else:
            rows.sort(key=lambda r: r["id"])
        return rows

    def persistent_items(self, uin: str) -> list[dict[str, Any]]:
        """总览只展示「已经生效」的道具/次数，不展示背包库存。

        - 次数型增益：`item_uses > 0` 才展示；
        - 免消耗：只展示当前正在生效的那一件（或游戏文本确认的免消耗），
          排队中的下一件不展示；
        - 鱼饵：只展示真正装备且未空的饵仓槽，空槽/背包库存不展示；
        - 游戏「生效中」：只展示图鉴能认出的非负面道具，且不与次数表重复。
        """
        token = self.plugin._UIN.set(str(uin))
        try:
            state = self.plugin._state
        finally:
            self.plugin._UIN.reset(token)

        uses = state.get("item_uses") or {}
        current_free = str(state.get("free_cast_item_id") or "")
        free_cast = bool(state.get("free_cast"))

        active_entries = list(state.get("active_effects") or [])
        active_ids: set[int] = set()
        for entry in active_entries:
            iid, _ = _active_entry(entry)
            if iid:
                active_ids.add(iid)

        buffs: list[dict[str, Any]] = []
        free_candidates: list[dict[str, Any]] = []
        for raw_id, remaining in uses.items():
            try:
                iid = int(raw_id)
                left = int(remaining or 0)
            except (TypeError, ValueError):
                continue
            row = item_catalog.get(iid)
            if left <= 0 or not row:
                continue
            is_free = row[2] == "free_cast"
            if is_free:
                # 排队中的免消耗道具还没生效，不放进总览
                if free_cast or str(iid) == current_free or iid in active_ids:
                    free_candidates.append(
                        {
                            "id": iid,
                            "name": row[0],
                            "kind": "free",
                            "effect": row[3],
                            "remaining": left,
                            "current": True,
                            "scope": state.get("free_cast_scope") or "",
                        }
                    )
                continue
            buffs.append(
                {
                    "id": iid,
                    "name": row[0],
                    "kind": "buff",
                    "effect": row[3],
                    "remaining": left,
                    "current": False,
                    "scope": "",
                }
            )

        # 只挑当前生效的免消耗：优先 free_cast_item_id；否则只有唯一候选才敢认
        free_entry: dict[str, Any] | None = None
        if current_free:
            free_entry = next(
                (row for row in free_candidates if str(row["id"]) == current_free),
                None,
            )
        if free_entry is None and len(free_candidates) == 1:
            free_entry = free_candidates[0]
        if free_entry is None and free_cast:
            free_entry = {
                "id": 0,
                "name": "游戏文本检测到免消耗",
                "kind": "free",
                "effect": "当前抛竿不消耗体力",
                "remaining": 0,
                "current": True,
                "scope": state.get("free_cast_scope") or "",
            }

        baits: list[dict[str, Any]] = []
        bait_counts = state.get("bait_counts") or {}
        for slot in sorted(
            (s for s in (state.get("bait_slots") or []) if isinstance(s, dict)),
            key=lambda s: int(s.get("slot") or 0),
        ):
            if slot.get("empty"):
                continue
            iid = slot.get("id")
            try:
                iid_int = int(iid)
            except (TypeError, ValueError):
                continue
            left = int(bait_counts.get(str(iid), 0) or 0)
            # 数量表明确为 0 说明这槽已经用完；数量未知时仍显示装备中的鱼饵
            if left <= 0 and bait_counts:
                continue
            baits.append(
                {
                    "id": iid_int,
                    "name": str(slot.get("name") or item_catalog.name_of(iid)),
                    "kind": "bait",
                    "effect": item_catalog.get(iid_int)[3] if item_catalog.get(iid_int) else "",
                    "remaining": left,
                    "current": True,
                    "slot": int(slot.get("slot") or 0),
                    "empty": False,
                }
            )

        actives: list[dict[str, Any]] = []
        seen_ids = {int(row.get("id") or 0) for row in ([free_entry] if free_entry else []) + buffs}
        for entry in active_entries:
            iid, name = _active_entry(entry)
            if not iid or not item_catalog.get(iid):
                continue
            if item_catalog.category(iid) == "negative":
                continue
            if iid in seen_ids or any(int(row.get("id") or 0) == iid for row in baits):
                continue
            seen_ids.add(iid)
            actives.append(
                {
                    "id": iid,
                    "name": name or item_catalog.name_of(iid),
                    "kind": "active",
                    "effect": item_catalog.get(iid)[3],
                    "remaining": 0,
                    "current": True,
                    "scope": "",
                }
            )

        out: list[dict[str, Any]] = []
        if free_entry:
            out.append(free_entry)
        out.extend(sorted(buffs, key=lambda row: int(row["id"])))
        out.extend(baits)
        out.extend(sorted(actives, key=lambda row: int(row["id"])))
        return out


def get_item_policy(plugin) -> ItemPolicyStore:
    store = getattr(plugin, "_item_policy", None)
    if store is None:
        store = ItemPolicyStore(plugin)
        plugin._item_policy = store
    return store
