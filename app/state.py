"""多账号状态容器：state.json 读写、账号认领、事件历史。

状态文件格式：{"version": 2, "accounts": {uin: {...}}}；旧版单账号扁平格式
读取后迁到 "_default"，第一次见到真实 UIN 时再迁移过去。
"""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Any

from .logutil import fmt_fields, logger

ROOT = Path(__file__).resolve().parents[1]
DATA_ROOT = ROOT / "data"

PHASE_IDLE = "idle"          # 空闲，等体力或等计划
PHASE_WAIT_BITE = "wait_bite"  # 已抛竿，等咬钩
PHASE_COOLDOWN = "cooldown"    # 收竿后冷却 / 等体力

# 从旧版 fishing-standalone 迁移的数据文件；没有旧目录就跳过
_LEGACY_DATA = ROOT.parent / "fishing-standalone" / "data" / "astrbot_plugin_fishing_auto"
_MIGRATE_FILES = ("state.json", "offerings.jsonl", "offering_daily.json")


def _migrate_legacy_data() -> None:
    """首次运行时把旧目录的状态/献祭数据拷过来，账号基线无缝衔接。"""
    if not _LEGACY_DATA.is_dir():
        return
    DATA_ROOT.mkdir(parents=True, exist_ok=True)
    copied = []
    for name in _MIGRATE_FILES:
        src = _LEGACY_DATA / name
        dst = DATA_ROOT / name
        if src.is_file() and not dst.exists():
            try:
                shutil.copyfile(src, dst)
                copied.append(name)
            except Exception as e:  # noqa: BLE001
                logger.warning(f"[迁移] 复制 {name} 失败: {e}")
    if copied:
        logger.info(f"[迁移] 已从 {_LEGACY_DATA} 迁移: {', '.join(copied)}")


def state_path() -> Path:
    DATA_ROOT.mkdir(parents=True, exist_ok=True)
    return DATA_ROOT / "state.json"


def new_account_state() -> dict[str, Any]:
    """单账号状态模板（多账号时每个 UIN 各一份）。"""
    return {
        "phase": PHASE_IDLE,
        "stamina": None,          # None = 还不知道，等解析钓鱼记录
        "karma": None,
        "spirit": None,
        "active_effects": [],
        "active_effect_layers": {},
        "rare_hot_count": None,
        "giant_wave_cleanse_inflight": False,
        "rare_effect_notified": False,
        "giant_wave_cleanse_pending": False,
        "giant_wave_cleanse_attempted": False,
        "rare_effect_hot": False,
        "rare_effect_layers": 0,
        "casts": 0,
        "cast_cost_seen": 0,
        "cast_cost_seen_ts": 0.0,
        "casts_since_refresh": 0,
        # 轮转（含星孔轮转）距离上次查记录的丰收杆数
        "rotate_harvests_since_record": 0,
        "last_discard_ts": 0.0,
        "discard_pending": {},
        "record_casts": None,
        "empty_casts": None,
        "coins": None,
        "level": None,
        "catch_rate": None,
        "stats_last_casts": None,
        "stats_last_coins": None,
        "stats_last_ts": 0.0,
        "last_cast_ts": 0,
        "last_cast_group": "",
        "last_reel_ts": 0.0,
        "last_reel_group": "",
        "next_cast_at": 0,
        "cast_pending": False,
        "free_cast": False,
        "free_cast_scope": "",
        "free_cast_item_id": "",
        "last_record_ts": 0,
        "eta_seconds": None,
        "last_signin": {},        # {"01:00": "2026-10-19"}
        "fishing_groups": [],     # 游戏机器人出现过的群（/祭品 权限 + 跨群采集）
        # 按次数生效的道具：{道具ID: 剩余抛竿次数}；0 表示已用完
        "item_uses": {},
        # 鱼饵：数量表 + 当前装备槽；每竿两个槽各扣 1（双饵时）
        # bait_empty 只由当前账号收到的游戏「饵仓…用完」@ 提示确认；
        # 本地扣数/背包判空只标记槽位，不再触发补饵刷新链。
        "bait_empty": False,
        "bait_empty_prompted": False,
        "bait_try_ts": 0.0,
        "bait_last_id": None,
        "bait_bag_checked": False,
        "bait_no_id_logged": False,
        "bait_counts": {},
        "bait_slots": [],
        "bait_slot_count": 1,
        "bait_dual_unsupported": False,
        "rod_level": None,
        "rod_level_ts": 0.0,
        # 丰收后自动查背包的待办标记
        "harvest_bag_pending": False,
        "harvest_bag_ts": 0,
        # 阻塞刷新链：record → bag → decide；一次阻塞只跑一条
        "refresh_stage": None,       # None | "record" | "bag"
        "refresh_reason": "",
        "refresh_key": "",
        "refresh_ts": 0.0,
        "refresh_attempts": 0,
        # 记录页确认过的体力上限：锁定后不再被配置锚点顶回
        "stamina_max_record_locked": False,
        # 升塘后等游戏确认：确认前不抛竿，15 秒超时兜底
        "pond_upgrade_pending": False,
        "pond_upgrade_sent_ts": 0.0,
        # 体力药/免体力药只在收到「体力不足」提示后使用，避免顶满浪费自然恢复
        "stamina_shortage_ts": 0.0,
        "last_shortage_ts": 0.0,
        # 星孔模式：invert=倒转，rotate=轮转；护符切换失败 pending
        "starhole_phase": "invert",
        "starhole_phase_ts": 0.0,
        "starhole_charm_pending": None,
        # 编织模式：weave=发编织，drain=普通竿耗体力，rest=等双生CD/体力
        "weave_phase": "weave",
        "next_weave_at": 0.0,
        "weave_ready_until": 0.0,
        "weave_last_cast_ts": 0.0,
        "last_cast_kind": "",
        # 每次发送抛竿后，只允许第一条「开始抛竿」提示学习群名片；
        # 后续同批到达的播报大多是其他玩家的抛竿，不能覆盖本号名片。
        "cast_notice_learned_cast_ts": 0.0,
        "at_count": 0,
        "last_at_fp": "",
        # 免体力道具次数用完：下一轮先查记录/背包，再用下一件
        "free_cast_exhausted_ts": 0.0,
        "last_item_use_ts": 0.0,
        "free_cast_force": False,
        # 倒转「起抛体力」一旦达标，就进入连续抛竿：中途不再按门槛拦，
        # 一直抛到体力耗尽/游戏提示不足；用道具后可重新进入。
        "invert_burst": False,
        "invert_burst_started_ts": 0.0,
        # 群名片缓存：献祭/咬钩提示只 @ 群名片时，靠它认人
        "group_cards": {},
        # 群号 → 群名称（后台自动拉取，WebUI 显示用）
        "group_names": {},
        # 最近一次关键消息的身份来源（排查多号串线用）
        "last_identity": {},
        "cd_ready": {},
        # 跳过幽影的发送 hold：{group,target,since,until,prompt_tail,message_id,source}
        # 独立于 OfferingBook 的内存 pending，重启后仍能阻止下一轮抛竿。
        "shade_hold": None,
        "history": [],
    }


class StateMixin:
    """Main 的状态部分；依赖 self._UIN / self._default_uin。"""

    _accounts: dict[str, dict]
    _default_uin: str

    def _init_state(self) -> None:
        self._last_save_ts = 0.0
        self._state_dirty = False
        self._accounts = self._load_accounts()
        if "_default" in self._accounts:
            self._default_uin = "_default"
        else:
            self._default_uin = next(iter(self._accounts), "_default")

    def _load_accounts(self) -> dict[str, dict]:
        path = state_path()
        if not path.exists():
            _migrate_legacy_data()
        if not path.exists():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[状态] 读取失败，重置: {e}")
            return {}
        if not isinstance(data, dict):
            return {}
        if isinstance(data.get("accounts"), dict):
            return {str(k): v for k, v in data["accounts"].items() if isinstance(v, dict)}
        if "phase" in data:  # 旧版单账号扁平格式
            return {"_default": data}
        return {}

    @property
    def _state(self) -> dict:
        """当前上下文账号的状态（由 _UIN 决定，默认落到 _default_uin）。"""
        uin = self._UIN.get() or self._default_uin
        acc = self._accounts.get(uin)
        if acc is None:
            acc = new_account_state()
            self._accounts[uin] = acc
        return acc

    @_state.setter
    def _state(self, value: dict) -> None:
        uin = self._UIN.get() or self._default_uin
        self._accounts[uin] = value

    # expect（等哪张图）和 items（背包快照）也跟着账号走，避免多号串台
    @property
    def _expect(self) -> str | None:
        return self._state.get("expect")

    @_expect.setter
    def _expect(self, value: str | None) -> None:
        self._state["expect"] = value

    @property
    def _items(self) -> list[dict]:
        return self._state.get("items") or []

    @_items.setter
    def _items(self, value: list[dict]) -> None:
        self._state["items"] = value

    def _claim_account(self, uin: str) -> None:
        """第一次看到某个 UIN 时，把旧版单账号状态迁移过去。"""
        if not uin or uin in self._accounts:
            return
        if "_default" in self._accounts:
            self._accounts[uin] = self._accounts.pop("_default")
            self._default_uin = uin
            self._save_state()
            self._log_event(f"[账号] 旧状态已迁移到 UIN {uin}")

    def _save_state(self, force: bool = False) -> None:
        """写状态文件。

        一连串事件可能触发多次保存，这里做 1 秒合并：1 秒内只落盘一次，
        避免频繁写大 JSON 拖慢主循环。关键收尾用 force=True。
        """
        now = time.time()
        if not force and now - self._last_save_ts < 1.0:
            self._state_dirty = True
            return
        try:
            payload = {"version": 2, "accounts": self._accounts}
            state_path().write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            self._last_save_ts = now
            self._state_dirty = False
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[状态] 写入失败: {e}")

    def _flush_state(self) -> None:
        """把合并窗口里攒下的改动立刻落盘。"""
        if self._state_dirty:
            self._save_state(force=True)

    def _log_event(self, text: str, evt: str | None = None, **fields) -> None:
        """用户可见事件：写 history + 日志文件。

        evt/fields 会以 `evt=... k=v` 追加到同一行，方便 grep 和导出分析。
        详细但不需要进 history 的诊断（每条消息、图片忽略）直接用 logutil.diag。
        账号上下文里未显式传 uin 时自动补当前账号，避免多号日志串线。
        """
        history = self._state.setdefault("history", [])
        history.append({"ts": time.time(), "text": text})
        del history[:-200]
        uin = str(self._UIN.get() or "").strip()
        if uin and "uin" not in fields:
            fields["uin"] = uin
        if uin and str(fields.get("uin")) == uin:
            fields.setdefault("scope", "local")
        text = text.replace("\r", " ").replace("\n", "\\n")
        if evt:
            suffix = fmt_fields(fields)
            logger.info(
                f"[fishing] {text}" + (f" | evt={evt} {suffix}" if suffix else f" | evt={evt}")
            )
        else:
            # 没有 evt 的事件（如 [饵] 数量表）也补账号，方便直接 grep。
            suffix = "" if (not uin or "uin=" in text) else f" | uin={uin} scope=local"
            logger.info(f"[fishing] {text}{suffix}")

    def _data_dir(self) -> Path:
        DATA_ROOT.mkdir(parents=True, exist_ok=True)
        return DATA_ROOT
