"""道具决策：用道具/体力药/免体力/自动丢弃/装饵。

硬约束（用户明确要求，写死在逻辑里）：
- 净化/解除类道具绝不自动使用，留着人工判断；
- 体力药默认绝不溢出；账号开启 `stamina_overflow_enable` 并设置
  `stamina_overflow_max` 后，才允许在配置的点数内溢出，且一次溢出后锁定到
  下次「体力不足」提示；
- 道具列表（item_policies）是使用/丢弃/禁用/装饵的唯一来源；旧
  item_blacklist / discard_ids / 自动开关只在首次加载时迁移。
"""
from __future__ import annotations

import asyncio
import time

from . import item_catalog, parser
from .item_policy import get_item_policy
from .state import PHASE_COOLDOWN, PHASE_WAIT_BITE

# 图鉴里这些 action 的道具都是「用了有好处」的，OCR 效果读不懂时照用
CATALOG_USABLE_ACTIONS = {"buff", "transform", "cooldown", "free_cast", "restore"}


# 以速度为正方向，减速记负值。护符仅取生效区，不消耗次数。
CD_USES = {"32": 20, "90": 35, "85": -15}
CD_CHARMS = {"沙漏": 8, "重铅": -8, "水囊": -8}


from .potion_batch import PotionBatchMixin


class ItemsMixin(PotionBatchMixin):
    """Main 的道具部分；依赖配置/状态/发送。"""

    def _init_items(self) -> None:
        self._item_locks: dict[str, asyncio.Lock] = {}  # 按账号串行化道具使用
        self._use_failed: dict[str, bool] = {}  # 按账号记录「使用道具是否失败」
        self._item_policy = get_item_policy(self)
        self._active_batches = {}

    def _item_mode(self, item_id) -> str:
        return self._item_policy.mode(self._current_uin(), item_id)

    def _item_policy_source(self, item_id) -> str:
        return self._item_policy.source(self._current_uin(), item_id)

    def _can_auto_use(self, item: dict) -> bool:
        if str(item.get("id")) == "20" and self._item_hook("wangji_on"):
            return False
        if not item_catalog.is_bait(item.get("id")):
            return self._item_mode(item.get("id")) == "use" and self._item_allowed(item.get("id"))
        return False

    def _can_auto_equip(self, item: dict) -> bool:
        return (
            item_catalog.is_bait(item.get("id"))
            and self._item_mode(item.get("id")) == "bait"
            and not self._missing_item_mode(item.get("id"))
            and (self._item_extension() is None or self._item_allowed(item.get("id")))
        )

    def _can_discard(self, item: dict) -> bool:
        iid = str(item.get("id") or "")
        if not iid or item_catalog.is_charm(iid):
            return False
        if self._item_mode(iid) != "discard":
            return False
        # 已装备的鱼饵不自动丢，避免把正在用的饵仓清掉
        for slot in self._state.get("bait_slots") or []:
            if str(slot.get("id") or "") == iid and not slot.get("empty"):
                return False
        return True

    # -------------------------------------------------- 按次数道具表

    def _item_uses_table(self) -> dict:
        """按件记录「还剩几次抛竿效果」。

        旧版用 buff_guard（到期时的 casts 值），这里升级为明确的剩余次数表；
        读旧存档时按 until-casts 迁移一次，之后只用 item_uses。
        """
        uses = self._state.get("item_uses")
        if isinstance(uses, dict):
            return uses
        guards = self._state.get("buff_guard") or {}
        casts = int(self._state.get("casts") or 0)
        migrated: dict[str, int] = {}
        for key, value in guards.items():
            try:
                remaining = int(value) - casts
            except (TypeError, ValueError):
                continue
            if 0 < remaining <= 20:
                migrated[str(key)] = remaining
        self._state["item_uses"] = migrated
        return migrated

    def _item_uses_remaining(self, item_id) -> int:
        try:
            return int(self._item_uses_table().get(str(item_id), 0) or 0)
        except (TypeError, ValueError):
            return 0

    def _set_item_uses(self, item_id, duration) -> None:
        """使用「接下来 N 次」道具后写入剩余次数表。"""
        try:
            remaining = max(1, int(duration or 1))
        except (TypeError, ValueError):
            remaining = 1
        uses = self._item_uses_table()
        uses[str(item_id)] = remaining
        self._state["item_uses"] = uses
        # 旧字段不再参与判断，清掉同件道具的旧 guard，避免两套计数打架
        guards = self._state.get("buff_guard")
        if isinstance(guards, dict):
            guards.pop(str(item_id), None)
        self._save_state()

    def _free_scope(self, item_id) -> str:
        """免体力药作用范围：plain=只抵普通抛竿，both=技能抛竿也生效。"""
        try:
            row = item_catalog.get(int(item_id))
        except (TypeError, ValueError):
            row = None
        effect = str(row[3] if row else "")
        if "技能抛竿" in effect and ("同样" in effect or "也" in effect):
            return "both"
        return "plain"

    def _register_item_uses_after_use(self, item_id, info: dict) -> None:
        """使用成功后登记「接下来 N 次」效果；游戏回执已写入时不覆盖。"""
        kind = info.get("kind")
        if kind == "unknown" and item_catalog.action(item_id) in CATALOG_USABLE_ACTIONS:
            kind = "buff"
        if kind != "buff":
            return
        # 免体力药与体力药同类：批量路径也要置 free_cast，让后续抛竿生效
        if info.get("free") or item_catalog.action(item_id) == "free_cast":
            self._state["free_cast"] = True
            self._state["free_cast_item_id"] = str(item_id)
            self._state["free_cast_scope"] = self._free_scope(item_id)
            self._state["cast_pending"] = True
            self._state["next_cast_at"] = time.time() + self.cast_interval
        # 只有「下次/接下来 N 次」才登记持续次数；48 归元这类「立即…」效果
        # 没有持续次数，不能伪造「剩余 1 次」。
        duration = info.get("duration")
        if duration is None:
            row = item_catalog.get(item_id)
            effect = row[3] if row else ""
            instant = "立即" in effect and "接下来" not in effect and "下次" not in effect
            if instant:
                return
            # 文案没读懂但图鉴标成增益：保守登记 1 次，避免无限重复使用。
            duration = 1
        # 游戏回执可能已经写入真实时长（比如罗盘 6 次），别用图鉴时长覆盖。
        if self._item_uses_remaining(item_id) <= 0:
            self._set_item_uses(item_id, duration)

    def _sync_effect_counts(self, active, counts, complete):
        uses = self._item_uses_table()
        for iid, (name, cat, action, _) in item_catalog.CATALOG.items():
            if str(iid) not in CD_USES and (cat != "consumable" or action not in ("buff","transform","cooldown","free_cast")):
                continue
            if name in counts:
                uses[str(iid)] = counts[name]
            elif iid == 61 and name in active:
                uses["61"] = 1
            elif complete and name not in active and str(iid) in uses:
                uses[str(iid)] = 0
        self._state["item_uses"] = uses
        self._state["active_effects"] = [n for n in active if counts.get(n, 1) > 0]

    def _confirm_manual_burst(self, ticket):
        # 手动只越过起抛门槛。开竿回执或真实咬钩确认后才续抛，拒绝和超时不算。
        s = self._state
        if (not ticket.pop("manual_invert", False) or self.fishing_mode() != "invert"
                or ticket["group"] != self.group_b or s.get("last_shortage_ts") != ticket["shortage_before"]):
            return
        s.pop("invert_potion_resume", None)
        if not s.get("invert_burst"):
            s.update(invert_burst=True, invert_burst_started_ts=time.time())
            self._log_event("[倒转] 控制台起抛已确认，收竿后自动续抛，直到游戏提示体力不足",
                            evt="cast.burst_start", uin=self._current_uin(), reason="manual")

    def _confirm_item_cast(self, event):
        pending = self._state.get("item_cast_pending")
        if not pending or self.dry_run or str(event.get_group_id()) != pending["group"]:
            return
        stamp = self._rare_time(event)
        if not int(pending["ts"]) <= stamp <= time.time()+5 or time.time()-pending["ts"] > 180:
            return
        if pending.get("confirmed"):
            return
        pending["confirmed"] = True
        self._confirm_manual_burst(pending)
        if self._state.get("last_bag_ts") == pending["bag"]:
            self._consume_item_uses(pending["action"])
            self._consume_bait_uses()

    def _consume_item_uses(self, action: str | None = None) -> None:
        """每确认一次抛竿消耗一次「接下来 N 次」效果。

        免体力药只扣当前激活的那一件；其他免体力药不扣，等当前件耗尽后再启用。
        action=weave 时，普通抛竿专用的免体力药不扣次数（技能抛竿除外）。
        """
        uses = self._item_uses_table()
        active_id = str(self._state.get("free_cast_item_id") or "")
        if not active_id and self._state.get("free_cast"):
            active_id = self._bind_active_free_cast()
        changed = False
        for key, value in list(uses.items()):
            try:
                remaining = int(value)
            except (TypeError, ValueError):
                continue
            if remaining <= 0:
                continue
            try:
                row = item_catalog.get(int(key))
            except (TypeError, ValueError):
                row = None
            if str(key) in CD_USES:
                continue  # 冷却效果按收竿结果结算。
            if str(key) == "61":  # 复眼由实际掉落或下一份完整生效区校准。
                continue
            is_free = bool(row and row[2] == "free_cast")
            if is_free:
                if key != active_id:
                    continue
                if action == "weave" and self._free_scope(key) != "both":
                    continue
            uses[key] = remaining - 1
            changed = True
            if remaining - 1 == 0:
                if row:
                    self._state["active_effects"] = [name for name in self._state.get("active_effects") or []
                                                     if name != row[0]]
                self._log_event(
                    f"[道具] ID{key} 次数用完，可以再次使用",
                    evt="item.expire",
                    uin=self._current_uin(),
                    item=key,
                )
                if is_free and key == active_id:
                    self._state["free_cast"] = False
                    self._state["free_cast_item_id"] = ""
                    self._state["free_cast_scope"] = ""
                    # 当前件刚耗尽：下一轮先查记录/背包，接着用下一件
                    self._state["free_cast_exhausted_ts"] = time.time()
                    # 当前件刚耗尽：允许立即启用下一种
                    self._state["free_try_ts"] = 0
        if changed:
            self._state["item_uses"] = uses
            self._save_state()

    def _current_uin(self) -> str:
        return str(self._UIN.get() or getattr(self, "_default_uin", "") or "")

    def _gate_log_once(self, state_key: str, message: str) -> None:
        """开关关闭日志：每 10 分钟最多一条，避免 tick 刷屏。"""
        now = time.time()
        if now - float(self._state.get(state_key) or 0) < 600:
            return
        self._state[state_key] = now
        self._log_event(message)

    def _item_lock(self) -> asyncio.Lock:
        """同一账号的道具使用串行化，避免背包回执和调度循环同时用同一瓶药。"""
        uin = self._current_uin()
        lock = self._item_locks.get(uin)
        if lock is None:
            lock = asyncio.Lock()
            self._item_locks[uin] = lock
        return lock

    @property
    def _last_use_failed(self) -> bool:
        """「上一次使用道具失败」按账号隔离，避免多账号互相影响。"""
        return self._use_failed.get(self._current_uin(), False)

    @_last_use_failed.setter
    def _last_use_failed(self, value: bool) -> None:
        self._use_failed[self._current_uin()] = bool(value)

    # -------------------------------------------------- 判定辅助

    def _is_active_now(self, item: dict) -> bool:
        """这件道具的效果此刻是否已在「生效中」。

        看状态里记录的生效列表 + 本地 buff_guard 计数，不是图鉴分类。
        已在生效中的再发一次「使用」会白白浪费库存。
        """
        try:
            iid = int(item.get("id") or 0)
        except (TypeError, ValueError):
            return False
        name = str(item.get("name") or "")
        active = self._state.get("active_effects") or []
        for entry in active:
            if isinstance(entry, dict):
                try:
                    if int(entry.get("id") or 0) == iid:
                        return True
                except (TypeError, ValueError):
                    pass
                if name and str(entry.get("name") or "") == name:
                    return True
            else:
                text = str(entry).strip()
                if text.isdigit() and int(text) == iid:
                    return True
                if name and text == name:
                    return True
        return self._guard_active(iid)

    def _is_transform_consumable(self, item: dict) -> bool:
        """是否是「把非鱼类转化为鱼类」的消耗品（34/36/91）。"""
        cat = item.get("catalog") or {}
        category = str(cat.get("category") or "")
        action = str(cat.get("action") or "")
        effect = str(item.get("effect") or "")
        if not category or not action or not effect:
            entry = item_catalog.CATALOG.get(int(item.get("id") or 0))
            if entry:
                category = category or str(entry[1])
                action = action or str(entry[2])
                effect = effect or str(entry[3])
        # 只认图鉴 category；OCR 分栏误读成「消耗品」时不得把鱼饵/护符当转化物
        if category != "consumable":
            return False
        if action == "transform":
            return True
        return "非鱼类" in effect and "转化" in effect

    def _guard_active(self, item_id: int | str) -> bool:
        """道具是否还有剩余次数（item_uses 优先，旧 buff_guard 兼容）。

        item_uses 里有这条记录就以它为准（0 表示用完，不再看旧字段）；
        只有旧存档没有迁移到新表时才回退到 buff_guard。
        """
        key = str(item_id)
        uses = self._item_uses_table()
        if key in uses:
            try:
                return int(uses.get(key) or 0) > 0
            except (TypeError, ValueError):
                return False

        guards = self._state.get("buff_guard") or {}
        until = int(guards.get(key, 0) or 0)
        casts_done = int(self._state.get("casts") or 0)
        if until <= casts_done:
            return False
        if until - casts_done > 10:
            guards.pop(key, None)
            self._state["buff_guard"] = guards
            return False
        return True

    def _find_item(self, item_id: str) -> dict | None:
        for item in self._state.get("items") or []:
            if str(item.get("id")) == str(item_id):
                return item
        return None

    # -------------------------------------------------- 鱼饵

    DUAL_BAIT_ROD_LEVEL = 24

    def _bait_counts(self) -> dict[str, int]:
        raw = self._state.get("bait_counts")
        if not isinstance(raw, dict):
            return {}
        out: dict[str, int] = {}
        for key, value in raw.items():
            try:
                number = int(value)
            except (TypeError, ValueError):
                continue
            out[str(key)] = max(0, number)
        return out

    def _bait_slots(self) -> list[dict]:
        """当前装备的鱼饵槽；兼容旧 state 的 bait_last_id。"""
        raw = self._state.get("bait_slots")
        out: list[dict] = []
        if isinstance(raw, list):
            for index, row in enumerate(raw[:2], 1):
                if not isinstance(row, dict):
                    continue
                item_id = str(row.get("id") or "").strip()
                if not item_id:
                    continue
                out.append(
                    {
                        "slot": int(row.get("slot") or index),
                        "id": item_id,
                        "name": str(row.get("name") or item_catalog.name_of(item_id)),
                        "empty": bool(row.get("empty")),
                    }
                )
        if not out:
            last = str(self._state.get("bait_last_id") or "").strip()
            if last:
                out.append(
                    {
                        "slot": 1,
                        "id": last,
                        "name": item_catalog.name_of(last),
                        "empty": False,
                    }
                )
        return out

    def _bait_dual_ok(self) -> bool:
        if not self.bait_dual_enabled or self._state.get("bait_dual_unsupported"):
            return False
        try:
            level = int(self._state.get("rod_level") or 0)
        except (TypeError, ValueError):
            level = 0
        if level:
            return level >= self.DUAL_BAIT_ROD_LEVEL
        # 等级未知时，只有游戏回执已经证明有两个饵仓才允许双饵
        try:
            return int(self._state.get("bait_slot_count") or 1) >= 2
        except (TypeError, ValueError):
            return False

    def _sync_bait_counts(self, items: list[dict]) -> None:
        """背包回执后重建鱼饵数量表；不覆盖已装备槽位。"""
        counts: dict[str, int] = {}
        for item in items or []:
            item_id = str(item.get("id") or "").strip()
            if not item_id:
                continue
            if not (item_catalog.is_bait(item_id) or item.get("section") == "鱼饵"):
                continue
            held = item.get("held")
            if isinstance(held, bool) or not isinstance(held, int):
                continue
            counts[item_id] = max(0, held)
        self._state["bait_counts"] = counts

        slots = self._bait_slots()
        for slot in slots:
            count = counts.get(str(slot.get("id") or ""))
            # 背包只是“库存”，不能证明游戏里这个槽已经装好。
            # 库存为 0 可以确认槽空；库存 >0 不能把已判空的槽改回“有饵”，
            # 否则游戏提示饵空 + 背包还有库存时，会误以为已装备而不再补饵。
            if count is not None and count <= 0:
                slot["empty"] = True
        if slots:
            self._state["bait_slots"] = slots
            # 槽位空了只反映本地库存；是否补饵等当前账号收到游戏
            # 「饵仓…用完」@ 提示后由 _mark_bait_slots_empty() 确认。
        # 没有槽位时不要凭背包库存伪造“已装备”槽；下一次抛竿前
        # _maybe_equip_bait() 会按库存真正发送装饵指令。
        if counts:
            names = ", ".join(
                f"{item_id} {item_catalog.name_of(item_id)}={count}"
                for item_id, count in sorted(counts.items(), key=lambda row: int(row[0]))
            )
            self._log_event(f"[饵] 数量表: {names}")

    def _bait_candidates(self) -> list[dict]:
        """挑鱼饵：以道具列表的 bait 模式为准，按列表 order/ID 排序。"""
        items = self._items or self._state.get("items") or []
        by_id: dict[str, dict] = {}
        for item in items:
            if (item.get("held") or 0) <= 0:
                continue
            iid = str(item.get("id") or "").strip()
            if not iid or iid in by_id or not item_catalog.is_bait(iid):
                continue
            if not self._can_auto_equip(item):
                continue
            by_id[iid] = item
        return sorted(
            by_id.values(),
            key=lambda item: (
                self._item_policy.bait_order(self._current_uin(), item.get("id")),
                int(item.get("id") or 0),
            ),
        )

    async def _maybe_equip_bait(self) -> bool:
        """饵仓空了就装饵；双饵开关打开且鱼竿 Lv≥24 时装两个。"""
        if not self.item_use_enabled:
            self._gate_log_once(
                "item_use_gate_log_ts", "[道具] 自动使用已关闭，跳过装饵"
            )
            return False
        prompted = bool(self._state.get("bait_empty_prompted"))
        slots = self._bait_slots()
        # 没有装备任何鱼饵（或所有槽都空）时，即使游戏没发饵空 @，
        # 只要背包快照是新鲜的，就直接按现有库存补装；不查记录/背包。
        no_bait = not slots or all(bool(s.get("empty")) for s in slots)
        if not prompted and not no_bait:
            return False
        # 无提示时不做日志/查询，直接走下面的鱼饵候选；只有真的装饵才记录。
        # 是否自动装饵完全由道具列表（mode=bait）决定；旧 auto_equip_bait
        # 只在迁移时展开成列表策略，运行期不再二次拦截。

        dual_ok = self._bait_dual_ok()
        if self.bait_dual_enabled and not dual_ok:
            try:
                level = int(self._state.get("rod_level") or 0)
            except (TypeError, ValueError):
                level = 0
            if level:
                self._gate_log_once(
                    "bait_dual_gate_log_ts",
                    f"[饵] 双鱼饵已开，但鱼竿 Lv.{level} < {self.DUAL_BAIT_ROD_LEVEL}，先用单饵",
                )

        retry = max(60, int(self._get("bait_retry_seconds", 600)))
        if time.time() - float(self._state.get("bait_try_ts") or 0) < retry:
            # 刚试过，这轮别重复问，但也不再拦着抛竿
            return False

        # 只有游戏真的发来饵空 @ 提示，才先刷新钓鱼记录/背包。
        # 无提示但饵仓为空时只用现有背包快照直接装饵，绝不在这里查背包。
        if prompted and self._bag_is_stale() and not self._state.get("bait_bag_checked"):
            if self.dry_run:
                self._log_event(
                    f"[饵] {self._current_uin()} 饵仓空了，先查钓鱼记录再查背包",
                    evt="bait.refresh", uin=self._current_uin(),
                )
                self._state["bait_bag_checked"] = True
                self._state["bait_try_ts"] = time.time()
                self._save_state()
                await self.cmd_bag()
                return True
            if self._start_refresh_chain(
                "bait", key=f"bait:{int(time.time() // 600)}"
            ):
                # 只有真正启动了链才提示“去查记录”；被 60s/10min 节流时
                # 继续用现有快照判断，不要每竿都刷这句假日志。
                self._log_event(
                    f"[饵] {self._current_uin()} 饵仓空了，先查钓鱼记录再查背包",
                    evt="bait.refresh", uin=self._current_uin(),
                )
                # 链会先记录后背包；回执到后下一轮再装饵
                self._state["bait_try_ts"] = 0
                self._save_state()
                return True
            # 链没启动：按现有快照查鱼饵；找不到就清空仓标记，避免反复问
            self._state["bait_try_ts"] = time.time()
            self._save_state()

        cands = self._bait_candidates()
        if not cands:
            if not self._state.get("bait_no_id_logged"):
                self._state["bait_no_id_logged"] = True
                self._log_event(
                    f"[饵] {self._current_uin()} 背包里没有鱼饵，空仓继续抛竿",
                    evt="bait.none", uin=self._current_uin(),
                )
            # 没有鱼饵也不阻塞，清掉空仓标记让抛竿继续
            self._state["bait_empty"] = False
            self._state["bait_empty_prompted"] = False
            self._state["bait_try_ts"] = time.time()
            self._save_state()
            return False

        need = 2 if dual_ok else 1
        host=getattr(self,"plugins",None)
        if host and "before_bait_plan" in host.subs and not self.dry_run:
            lookup={str(c["id"]):c for c in cands}
            decision=await host.dispatch("before_bait_plan",self._current_uin(),{"items":list(lookup),"slots":need})
            if "items" in decision:
                cands=[lookup[x] for x in decision["items"]]
                if not cands:return False
        chosen = cands[:need]
        ids = [str(item["id"]) for item in chosen]
        old_slots = self._state.get("bait_slots")
        old_last = self._state.get("bait_last_id")
        self._state["bait_try_ts"] = time.time()
        self._state["bait_empty"] = False
        self._state["bait_empty_prompted"] = False
        self._state["bait_last_id"] = ids[0]
        self._state["bait_slot_count"] = len(ids)
        self._state["bait_slots"] = [
            {
                "slot": index + 1,
                "id": item_id,
                "name": item_catalog.name_of(item_id) or chosen[index].get("name", ""),
                "empty": False,
            }
            for index, item_id in enumerate(ids)
        ]
        self._save_state()
        label = "、".join(
            f"ID{item_id} {item_catalog.name_of(item_id)}" for item_id in ids
        )
        self._log_event(
            f"[饵] {self._current_uin()} 装备 {len(ids)} 个：{label}",
            evt="bait.equip", uin=self._current_uin(),
        )
        if not await self.cmd_equip_bait(ids):
            # 发送失败：回滚装饵状态，600s 后可重试
            self._state["bait_empty"] = True
            self._state["bait_slots"] = old_slots if isinstance(old_slots, list) else []
            self._state["bait_last_id"] = old_last
            self._state["bait_slot_count"] = len(self._state["bait_slots"]) or 1
            self._state["bait_try_ts"] = time.time()
            self._save_state()
            self._log_event("[饵] 装饵指令发送失败，已回滚")
            return False
        return True

    async def cmd_equip_bait(self, ids: list[str]) -> bool:
        """装一个或两个鱼饵：使用游戏实测的 `鱼饵 ID1 [ID2]` 指令。"""
        clean: list[str] = []
        for raw in ids:
            item_id = str(raw or "").strip()
            if not item_id.isdigit():
                continue
            if not item_catalog.is_bait(item_id):
                continue
            mode = self._item_mode(item_id)
            if mode in ("blocked", "discard"):
                self._log_event(f"[拦截] 鱼饵 {item_id} 已被禁用/丢弃，拒绝装备")
                return False
            if item_id not in clean:
                clean.append(item_id)
        if not clean:
            return False
        return await self._send(
            self.group_a,
            "鱼饵 " + " ".join(clean),
            with_at=True,
            reason="item.bait",
        )

    def _consume_bait_uses(self) -> None:
        """每次被游戏接受的抛竿，两个已装鱼饵各消耗 1。"""
        slots = self._bait_slots()
        if not slots:
            return
        counts = self._bait_counts()
        items = self._state.get("items") or []
        changed = False
        for slot in slots:
            if slot.get("empty"):
                continue
            item_id = str(slot.get("id") or "")
            current = counts.get(item_id)
            if current is None:
                continue
            if current <= 0:
                slot["empty"] = True
                changed = True
                continue
            counts[item_id] = current - 1
            for item in items:
                if str(item.get("id")) != item_id:
                    continue
                if isinstance(item.get("held"), int) and item["held"] > 0:
                    item["held"] -= 1
                break
            if current - 1 <= 0:
                slot["empty"] = True
                self._log_event(
                    f"[饵] 槽{slot.get('slot')} {slot.get('name') or item_id} 数量用完，等游戏提示后补装"
                )
            changed = True
        self._state["bait_counts"] = counts
        self._state["bait_slots"] = slots
        self._state["items"] = items
        if changed:
            self._save_state()

    def _apply_bait_equip(self, parsed: dict, sent_ids: list[str] | None = None) -> None:
        """装备回执：写槽位，并用「背包 ×N」校正数量表。"""
        counts = self._bait_counts()
        items = self._state.get("items") or []
        slots: list[dict] = []
        for index, row in enumerate(parsed.get("slots") or [], 1):
            name = str(row.get("name") or "").strip().strip("「」")
            item_id = item_catalog.id_by_name(name)
            if item_id is None and sent_ids and index <= len(sent_ids):
                item_id = sent_ids[index - 1]
            item_id = str(item_id or "").strip()
            if not item_id:
                continue
            slots.append(
                {
                    "slot": int(row.get("slot") or index),
                    "id": item_id,
                    "name": name or item_catalog.name_of(item_id),
                    "empty": False,
                }
            )
            held = row.get("held")
            if isinstance(held, int) and not isinstance(held, bool):
                counts[item_id] = max(0, held)
                for item in items:
                    if str(item.get("id")) == item_id:
                        item["held"] = max(0, held)
                        break
            elif int(parsed.get("count") or 0) == 1 and item_id in counts:
                # 旧单饵回执没有「背包 ×N」：本地至少扣掉刚装上的这一件
                counts[item_id] = max(0, counts[item_id] - 1)
                for item in items:
                    if str(item.get("id")) == item_id:
                        if isinstance(item.get("held"), int) and item["held"] > 0:
                            item["held"] -= 1
                        break
        if not slots:
            slots = self._bait_slots()
        if not slots and sent_ids:
            slots = [
                {
                    "slot": index + 1,
                    "id": str(item_id),
                    "name": item_catalog.name_of(item_id),
                    "empty": False,
                }
                for index, item_id in enumerate(sent_ids)
            ]
        if slots:
            self._state["bait_slots"] = slots
            self._state["bait_slot_count"] = len(slots)
            self._state["bait_last_id"] = slots[0]["id"]
            if len(slots) >= 2:
                self._state["bait_dual_unsupported"] = False
        self._state["bait_counts"] = counts
        self._state["items"] = items
        self._state["bait_empty"] = False
        self._state["bait_empty_prompted"] = False
        self._state["bait_bag_checked"] = False
        self._state["bait_no_id_logged"] = False
        self._save_state()

    def _mark_bait_slots_empty(self, slot_numbers: list[int] | None = None) -> None:
        slots = self._bait_slots()
        numbers = {int(number) for number in (slot_numbers or [])}
        for slot in slots:
            if not numbers or int(slot.get("slot") or 0) in numbers:
                slot["empty"] = True
        self._state["bait_slots"] = slots
        self._state["bait_empty"] = True
        self._state["bait_empty_prompted"] = True
        self._state["bait_bag_checked"] = False
        self._state["bait_try_ts"] = 0
        self._save_state()

    # -------------------------------------------------- 免体力道具

    def _free_cast_need_met(self, action: str | None = None) -> bool:
        """免体力药只在当前动作体力不足时使用（满体力不续杯）。"""
        cost = self.weave_gate_cost() if action == "weave" else self._cast_cost(action)
        stamina = self._estimated_stamina()
        return stamina is not None and cost > 0 and stamina < cost

    def _active_free_cast_id(self, action: str | None = None) -> str:
        """当前真正生效、剩余次数 > 0 的免消耗药 ID；没有返回空串。"""
        current = str(self._state.get("free_cast_item_id") or "")
        if not current and self._state.get("free_cast"):
            current = self._bind_active_free_cast()
        if not current:
            return ""
        if self._item_uses_remaining(current) <= 0:
            return ""
        if action == "weave" and self._free_scope(current) != "both":
            return ""
        return current

    def _cooldown_snapshot(self):
        """冻结本竿效果，后到的背包不能改变最后一次加速。库存不代表装备。"""
        counts = {key: self._item_uses_remaining(key) for key in CD_USES}
        active = set(self._state.get("active_effects") or [])
        uses = {k: v for k, v in counts.items() if v > 0}
        speed = sum(CD_USES[k] for k in uses)
        speed += sum(v for name, v in CD_CHARMS.items() if name in active)
        return dict(uses=uses, speed=speed)

    def _cooldown_speed_pct(self) -> float:
        return self._cooldown_snapshot()["speed"]

    def _effective_cooldown_seconds(self, base_seconds, snapshot=None):
        pct = snapshot["speed"] if snapshot is not None else self._cooldown_speed_pct()
        return max(0.0, float(base_seconds or 0)) / (1.0 + pct / 100.0)

    def _settle_cast_cd(self, event, text, image):
        """仅处理本账号本次收竿结果。丰收直接出结果，普通竿需先发收竿。"""
        state = self._state
        ticket = state.get("item_cast_pending")
        if not ticket or "cd" not in ticket or self.dry_run:
            return
        if (str(event.get_sender_id()) != self.game_bot or
                str(event.get_group_id()) != self.group_b or ticket["group"] != self.group_b or
                self._all_mentioned(event) != [self._current_uin()]):
            return
        start = ticket["ts"] if ticket["instant"] else ticket.get("reel")
        now = time.time()
        stamp = self._rare_time(event)
        if not start or not int(start) <= stamp <= now + 5 or not 0 <= now-start <= 45:
            return
        if (parser.is_cast_notice(text) or parser.parse_shortage(text) or
                parser.parse_bait_empty_slots(text) is not None or parser.blocked_notice_kind(text)):
            return
        result = any(word in text for word in ("收竿成功", "收杆成功", "丰收成功", "钓到了", "钓获了"))
        if not result:
            # 纯图结算只认明确 @ 本人的图片，查询期间不能拿记录或背包图结算。
            if (not image or self._expect or any((state.get(k) or 0) >= start
                    for k in ("bag_asked_ts", "record_ask_ts")) or
                    any(w in text for w in ("冷却", "CD", "背包", "记录", "使用了", "不足", "失败"))):
                return
        self._finish_cast_cd(ticket, max(start, min(now, float(stamp))), "游戏回执")

    def _finish_cast_cd(self, ticket, settled, source):
        state = self._state
        if self.dry_run or state.get("item_cast_pending") is not ticket:
            return
        # 开竿提示丢失时，已确认的咬钩收竿也可接回本轮。
        if ticket.get("reel"):
            self._confirm_manual_burst(ticket)
        state.pop("item_cast_pending", None)
        ticket["settled"] = settled
        snap = ticket["cd"]
        if (state.get("last_bag_ts") == ticket["bag"] or
                0 < state.get("inventory_event_ts", 0) < int(ticket["ts"])):
            for key, old in snap["uses"].items():
                if self._item_uses_remaining(key) != old:
                    continue
                self._item_uses_table()[key] = old - 1
                if old == 1:
                    name = item_catalog.get(key)[0]
                    state["active_effects"] = [x for x in state.get("active_effects", []) if x != name]
        if ticket["kind"] == "rotate" and not ticket.get("calibrated"):
            ready = settled + ticket["duration"]
            state["harvest_ready_until"] = ready
            if self.effective_mode() == "rotate":
                state["next_cast_at"] = ready
        elif ticket["kind"] == "weave":
            state["weave_last_cast_ts"] = settled
        if snap["uses"] or snap["speed"] or ticket["kind"] in ("rotate", "weave"):
            self._log_event(f"[冷却结算] {ticket['kind']} 加速 {snap['speed']:+}% "
                            f"{source}" + (f" 预计 CD {ticket['duration']:.1f}s"
                            if ticket["duration"] and not ticket.get("calibrated") else ""),
                            evt="cast.cd_settled", uin=self._current_uin())
        self._save_state()

    def _reject_item_cast(self):
        ticket = self._state.pop("item_cast_pending", None)
        if ticket and "cd" in ticket:
            ticket["rejected"] = True
            self._state["cast_reject_seq"] = self._state.get("cast_reject_seq", 0) + 1
            if ticket["kind"] == "rotate" and not ticket.get("calibrated"):
                if self._state.get("next_cast_at") == self._state.get("harvest_ready_until"):
                    self._state["next_cast_at"] = 0.0
                self._state["harvest_ready_until"] = 0.0

    def _cooldown_skip_needed(self) -> bool:
        """归元这类「立即前进 2 小时」是否值得用：有长 CD 或当前体力不够一竿。"""
        now = time.time()
        ready_map = self._state.get("cd_ready")
        remain: list[float] = []
        if isinstance(ready_map, dict):
            for value in ready_map.values():
                try:
                    left = float(value or 0) - now
                except (TypeError, ValueError):
                    continue
                if left > 0:
                    remain.append(left)
        if self.effective_mode() == "rotate":
            remain.append(float(self._state.get("harvest_ready_until") or 0) - now)
        if remain and max(remain) >= 600:
            return True
        stamina = self._estimated_stamina()
        cost = self._cast_cost()
        return stamina is not None and cost > 0 and stamina < cost

    def _apply_cooldown_skip(self, seconds: float = 7200.0, *, credit_stamina=True) -> None:
        """归元：把当前所有技能 CD 前进 N 秒，并补 N 秒自然恢复的体力。"""
        now = time.time()
        delta = max(0.0, float(seconds or 0))
        if delta <= 0:
            return
        ticket = self._state.get("item_cast_pending")
        if ticket and ticket.get("instant"):
            ticket["calibrated"] = True  # 不让迟到的结算覆盖归元。
        changed: list[str] = []
        ready_map = self._state.get("cd_ready")
        if not isinstance(ready_map, dict):
            ready_map = {}
        for variant in list(ready_map):
            try:
                old = float(ready_map.get(variant) or 0)
            except (TypeError, ValueError):
                continue
            if old <= 0:
                continue
            new = max(now, old - delta)
            if new < old:
                ready_map[variant] = new
                changed.append(f"{variant}-{int(old - new)}s")
        self._state["cd_ready"] = ready_map
        if self._state.get("weave_last_cast_ts"):
            cd = self._state.get("weave_fallback_cd", self.weave_cd_fallback_seconds())
            self._state["weave_fallback_cd"] = max(0.0, cd - delta)
        for key in ("harvest_ready_until", "weave_ready_until",
                    "next_weave_at", "next_cast_at"):
            try:
                old = float(self._state.get(key) or 0)
            except (TypeError, ValueError):
                continue
            if old <= now:
                continue
            new = max(now, old - delta)
            if new < old:
                self._state[key] = new
                changed.append(f"{key}-{int(old - new)}s")

        self._item_hook("wangji_reschedule", delta)
        points = int(delta // max(1, int(self.stamina_regen)))
        stamina = self._estimated_stamina()
        cap = self._effective_stamina_max()
        gained = 0
        if credit_stamina and stamina is not None and points > 0:
            new_stamina = int(stamina) + points
            if cap:
                new_stamina = min(int(cap), new_stamina)
            gained = max(0, new_stamina - int(stamina))
            if gained:
                self._mark_stamina(new_stamina, cap or None, source="item")
        self._save_state()
        self._log_event(
            f"[归元] CD 前进 {int(delta)}s，体力 +{gained}"
            + (f"（{', '.join(changed)}）" if changed else ""),
            evt="item.cooldown_skip",
            uin=self._current_uin(),
            seconds=int(delta),
            stamina=gained,
        )

    def _item_is_free_cast(self, item: dict, info: dict | None = None) -> bool:
        """是不是免消耗道具：图鉴 action=free_cast 优先，其次看效果文案的 free。

        有些免消耗道具的效果文案有错别字（例如「抽竿」「消鞋体力」），
        parse_effect 认不出 free，会掉进「通用 buff」分支被满体力提前用掉。
        所以这里以图鉴为准兜底。
        """
        cat = str((item.get("catalog") or {}).get("action") or "")
        if cat == "free_cast":
            return True
        if info is None:
            info = parser.parse_effect(str(item.get("effect") or ""))
        return bool(info.get("free"))

    def _free_cast_items(self, action: str | None = None) -> list[dict]:
        """按道具 ID 排序、符合当前动作 scope 的免体力候选。"""
        items = self._items or self._state.get("items") or []
        out = []
        for item in sorted(items, key=lambda x: int(x.get("id") or 0)):
            if (item.get("held") or 0) <= 0:
                continue
            if not self._can_auto_use(item):
                continue
            iid = item.get("id")
            info = parser.parse_effect(str(item.get("effect") or ""))
            if not self._item_is_free_cast(item, info):
                continue
            scope = self._free_scope(iid)
            if action == "weave" and scope != "both":
                continue
            out.append(item)
        return out

    def _bind_active_free_cast(self, text: str = "") -> str:
        """把「不消耗体力」状态绑定到具体免体力道具 ID。

        游戏状态文本只告诉我们“免消耗”，旧状态/重启后可能丢了
        `free_cast_item_id`。不绑定的话：
        - `_consume_item_uses()` 找不到当前件，次数永远不扣；
        - loop 里的免体力判断要求 ID 非空，实际抛竿仍按正常体力计算。
        优先用文本里的道具名，其次 active_effects，最后看唯一有剩余次数的免体力药。
        """
        state = self._state
        current = str(state.get("free_cast_item_id") or "")
        chosen = ""

        # 1) 状态文本里的「拾光：不消耗体力」等，按图鉴名称反查 ID。
        # 背包页里每件免消耗药的说明也写着“不消耗体力”，不能把库存说明当生效；
        # 有「生效中」段落时只在该段里找，只有非背包的状态文本才扫全文。
        if text:
            active_seg = parser.split_active_section(text)
            scan = active_seg
            if not scan and "背包" not in str(text) and "持有" not in str(text):
                scan = str(text)
            candidates: list[tuple[int, str]] = []
            for line in str(scan or "").splitlines():
                if "不消耗体力" not in line and "免消耗" not in line:
                    continue
                for raw_id, row in item_catalog.CATALOG.items():
                    if not row or row[2] != "free_cast" or not row[0]:
                        continue
                    if row[0] in line:
                        candidates.append((len(row[0]), str(raw_id)))
            if candidates:
                candidates.sort(reverse=True)
                chosen = candidates[0][1]

        # 2) 背包「生效中」已经认出道具名
        if not chosen:
            active = {str(name) for name in (state.get("active_effects") or [])}
            for raw_id, row in item_catalog.CATALOG.items():
                if row and row[2] == "free_cast" and row[0] in active:
                    chosen = str(raw_id)
                    break

        # 3) 当前 ID 仍然有剩余次数
        if not chosen and current and self._item_uses_remaining(current) > 0:
            chosen = current

        # 4) 状态里丢了 ID，但只有唯一一件免体力药还有剩余次数
        if not chosen:
            remaining_ids = []
            for raw_id, value in (state.get("item_uses") or {}).items():
                try:
                    left = int(value or 0)
                except (TypeError, ValueError):
                    continue
                if left <= 0:
                    continue
                row = item_catalog.get(raw_id)
                if row and row[2] == "free_cast":
                    remaining_ids.append(str(raw_id))
            if len(remaining_ids) == 1:
                chosen = remaining_ids[0]

        if not chosen:
            return ""
        # 只有背包「生效中」段落里带明确的「剩余 N/M」时才回填次数。
        # 不能在图鉴兜底：游戏每竿的「开始抛竿」回执都会带一行
        # 「**拾光**：不消耗体力」，本身没有剩余次数；若按图鉴时长回填，
        # 每抛一竿就会把已经用完的道具重新补满，free_cast 永远为真：
        # 本地不扣体力、也不发「使用」，游戏却每竿扣体力 → 无限
        # 「体力不足→补收竿→再抛」。
        row = item_catalog.get(chosen)
        seg = parser.split_active_section(text)
        bag_text = bool(seg) or parser.has_active_section(text)
        name = row[0] if row else ""
        present = True
        if bag_text:
            # 背包「生效中」是唯一能补次数的依据：名字必须真的出现在该段里。
            present = bool(name and seg and name in seg)
        # 「体力不足」之后（exhausted_ts 晚于最近一次成功使用）不再补：
        # 必须重新「使用」道具才恢复免体力，否则残留次数无限复活。
        exhausted_ts = float(state.get("free_cast_exhausted_ts") or 0)
        last_use_ts = float(state.get("last_item_use_ts") or 0)
        if exhausted_ts and last_use_ts < exhausted_ts:
            present = False
        if not present:
            return ""
        active_left = parser.active_remaining(text, name)
        # 状态播报只能补绑 ID，不能按图鉴重新发放已消耗的次数。
        if active_left > self._item_uses_remaining(chosen):
            self._set_item_uses(chosen, active_left)
        state["free_cast"] = True
        state["free_cast_item_id"] = chosen
        state["free_cast_scope"] = self._free_scope(chosen)
        return chosen

    def _reconcile_free_cast_uses(self, active: list[str],
                                   authoritative: bool = False) -> list[str]:
        """背包「生效中」是权威快照：没有免消耗效果时清掉所有残留次数。

        同一件免消耗药用过一次后，如果当前件被别的免消耗药顶替，
        旧件的 item_uses 不会被 _consume_item_uses 扣，容易一直显示
        “还有 N 次效果”。下一轮决策于是跳过它，但 free_cast 又是 False，
        表现为“显示正在生效却不使用”。
        """
        active_names = {str(x).strip() for x in (active or []) if str(x).strip()}
        # 背包文本里确实有「生效中」标题但一条都没认出来（或本来就空）：
        # 这是权威快照，照常清零。没有标题 = OCR 没读到，保持原样。
        if not active_names and not authoritative:
            return []
        free_names = {
            str(row[0]) for row in item_catalog.CATALOG.values()
            if row and row[2] == "free_cast" and row[0]
        }
        if active_names & free_names:
            return []
        uses = self._item_uses_table()
        cleared: list[str] = []
        for raw_id, value in list(uses.items()):
            row = item_catalog.get(raw_id)
            if not row or row[2] != "free_cast":
                continue
            try:
                left = int(value or 0)
            except (TypeError, ValueError):
                left = 0
            if left > 0:
                uses[str(raw_id)] = 0
                cleared.append(str(raw_id))
        if not cleared and not self._state.get("free_cast"):
            return []
        self._state["item_uses"] = uses
        self._state["free_cast"] = False
        self._state["free_cast_item_id"] = ""
        self._state["free_cast_scope"] = ""
        self._save_state()
        self._log_event(
            "[道具] 背包生效中已无免消耗，清除残留次数"
            + (f"：{', '.join(cleared)}" if cleared else ""),
            evt="item.free_clear",
            uin=str(self._UIN.get() or "-"),
            items=",".join(cleared),
        )
        return cleared

    def _current_free_item(self) -> dict | None:
        iid = str(self._state.get("free_cast_item_id") or "")
        if not iid:
            return None
        for item in self._items or self._state.get("items") or []:
            if str(item.get("id")) == iid:
                return item
        return None

    async def _try_free_cast_item(self, allow_without_shortage: bool = False,
                                  action: str | None = None) -> bool:
        async with self._item_lock():
            return await self._try_free_cast_item_locked(
                allow_without_shortage, action
            )

    async def _try_free_cast_item_locked(self, allow_without_shortage: bool = False,
                                         action: str | None = None) -> bool:
        """体力不足时，用「下次/接下来 N 次抛竿不消耗体力」的道具续上。

        规则：
        - 只在当前动作体力不足时使用；满体力不续杯。
        - 当前免体力药还有剩余次数时不重复发「使用」，继续生效。
        - 当前件耗尽后才启用下一件（按道具 ID 升序，一次只启用一件）。
        """
        if not self.item_use_enabled:
            self._gate_log_once(
                "item_use_gate_log_ts", "[道具] 自动使用已关闭，跳过免体力药"
            )
            return False
        if self.effective_mode() == "rotate":
            return False

        # 1) 已经激活的免体力药：次数没用完就继续生效，不再发「使用」。
        # 这一条不看新的 shortage；否则拾光生效后清掉 shortage 标记，
        # 下一次调用会被误判成“没有体力不足”。
        current_id = str(self._state.get("free_cast_item_id") or "")
        if current_id:
            remaining = self._item_uses_remaining(current_id)
            scope = str(self._state.get("free_cast_scope") or self._free_scope(current_id))
            if remaining > 0:
                if action == "weave" and scope != "both":
                    return False
                self._state["free_cast"] = True
                self._state["free_cast_scope"] = scope
                self._save_state()
                return True
            self._state["free_cast"] = False
            self._state["free_cast_item_id"] = ""
            self._state["free_cast_scope"] = ""
            # 当前件刚耗尽：允许立即启用下一种，不受 120 秒重试节流影响
            self._state["free_try_ts"] = 0

        if not self._free_cast_need_met(action):
            return False
        if not allow_without_shortage and not self._stamina_shortage_seen():
            return False

        if time.time() - float(self._state.get("free_try_ts") or 0) < 120:
            return False

        # 2) 只有「生效中」确认过、或体力不足后重新使用过的药才恢复生效；
        # 仅凭残留次数复活会把「体力不足 = 次数耗尽」的语义破坏掉。
        exhausted_ts2 = float(self._state.get("free_cast_exhausted_ts") or 0)
        last_use_ts2 = float(self._state.get("last_item_use_ts") or 0)
        recent_use = bool(last_use_ts2 and (not exhausted_ts2 or last_use_ts2 >= exhausted_ts2))
        active_set = {str(n) for n in (self._state.get("active_effects") or [])}
        for item in self._free_cast_items(action):
            iid = str(item.get("id"))
            confirmed = str(item.get("name") or "") in active_set
            if self._item_uses_remaining(iid) > 0 and (confirmed or recent_use):
                self._state["free_cast"] = True
                self._state["free_cast_item_id"] = iid
                self._state["free_cast_scope"] = self._free_scope(iid)
                self._save_state()
                return True

        # 3) 没有生效中的药：只选一件，选中后用到 0 再换下一件
        cand = None
        for item in self._free_cast_items(action):
            if self._guard_active(item.get("id")):
                continue
            cand = item
            break
        if cand is None:
            return False

        self._state["free_try_ts"] = time.time()
        self._save_state()
        cost = self.weave_gate_cost() if action == "weave" else self._cast_cost(action)
        self._log_event(
            f"[免体力] 体力 {self._estimated_stamina()} 不足 {cost}，"
            f"用 ID{cand['id']} {cand.get('name', '')}"
        )
        if not await self.cmd_use(str(cand["id"])):
            self._log_event("[免体力] 指令发送失败，取消这次尝试")
            return False
        if self.dry_run or self._last_use_failed:
            self._log_event("[免体力] 使用失败，取消这次尝试")
            return False

        # 道具生效：允许立刻抛竿，并扣一次持有；按效果里的次数写入剩余次数表
        if self._find_item(cand["id"]) is cand and (cand.get("held") or 0) > 0:
            cand["held"] -= 1
        self._state["free_cast"] = True
        self._state["free_cast_item_id"] = str(cand["id"])
        self._state["free_cast_scope"] = self._free_scope(cand["id"])
        self._state["cast_pending"] = True
        self._state["next_cast_at"] = time.time() + self.cast_interval
        if self._item_uses_remaining(cand["id"]) <= 0:
            self._set_item_uses(cand["id"], parser.parse_effect(
                str(cand.get("effect") or "")
            ).get("duration") or 1)
        # 记下“重新使用”的时间：体力不足判定次数耗尽后，只有这之后的
        # 背包确认才允许把次数补回来。
        self._state["last_item_use_ts"] = time.time()
        self._clear_stamina_shortage()
        self._save_state()
        return True

    # -------------------------------------------------- 体力药

    def _stamina_shortage_seen(self) -> bool:
        """是否收到过「体力不足」提示。

        体力药/免体力药只在收到该提示后才允许使用，避免体力顶满浪费自然恢复。
        """
        return float(self._state.get("stamina_shortage_ts") or 0) > 0

    def _clear_stamina_shortage(self) -> None:
        self._state["stamina_shortage_ts"] = 0.0

    def _potion_context(self):
        s = self._state
        return (self.fishing_mode(), s.get("last_cast_ts"), s.get("last_shortage_ts"),
                s.get("stamina_shortage_ts"), s.get("stamina_ts"), s.get("stamina"))

    def _credit_potion(self, before, stamina, cap, gain):
        """只记已确认的一瓶。回执期间游戏给出的新体力优先于本地推算。"""
        s = self._state
        current = self._potion_context()
        if current[:4] != before[:4] or s.get("phase") == PHASE_WAIT_BITE:
            self._log_event("[体力药] 已换竿或出现新体力不足，跳过旧轮续抛")
            return False
        if current == before:
            value = int(stamina) + gain
            if value > cap:
                s["stamina_overflow_used"] = True
            self._mark_stamina(value, cap, source="item")
            if self._potion_batches.get(self._current_uin()) and before[4] and value < cap:
                # Doses do not restart the game's natural regeneration clock.
                ticks = max(0, (s["stamina_ts"] - before[4]) // self.stamina_regen)
                s["stamina_ts"] = before[4] + ticks * self.stamina_regen
            self._log_event(f"[道具] 体力 {stamina} -> {value}（+{gain}）")
        else:
            value = s.get("stamina")
            if value is not None and value > cap:
                s["stamina_overflow_used"] = True
            self._log_event(f"[体力药] 采用新体力回执 {value}，不重复加药量")
        self._clear_stamina_shortage()
        if (before[3] and self.fishing_mode() == "invert" and value is not None
                and value >= self._cast_cost()):
            # 只授权本次续抛。真正发竿成功后再开始连续状态。
            s["invert_potion_resume"] = [before[1], before[2]]
        self._save_state()
        return True

    def _best_stamina_item(self, items: list[dict], stamina, stamina_max: int,
                           cost: int, allow_without_shortage: bool = False) -> tuple[dict, int] | None:
        """选体力药：不溢出优先，再从低品质到高品质用（灰→绿→蓝→紫→金）。

        同品质先选恢复量小的；账号开启溢出后，只有没有不溢出候选才在
        允许范围内选最低品质的溢出候选。
        必须收到过「体力不足」提示才允许使用；否则体力顶满会浪费自然恢复。
        轮转模式不耗体力，任何体力药都不使用（硬规则）。
        溢出上限按「超过上限的点数」计算；0 或锁定期间都不允许溢出。
        体力以最新观测为准（钓鱼记录 / 抛竿结束提示 / 体力不足提示，
        经 _estimated_stamina 推算）。
        """
        if self.effective_mode() == "rotate":
            return None
        if not allow_without_shortage and not self._stamina_shortage_seen():
            return None
        if stamina is None or not stamina_max:
            return None
        stamina = int(stamina)
        cost = int(cost)
        if stamina >= cost:
            return None

        if self.stamina_batch_enable:
            rows = {str(row["id"]):row for row in items if "id" in row}
            choices = self._batch_choices(rows, stamina, stamina_max)
            from .potion_batch import first_potion
            key = first_potion(choices, stamina, stamina_max, self.stamina_batch_target)
            return (rows[key], choices[key][0]) if key else None

        allow_overflow = (
            self.stamina_overflow_enable
            and self.stamina_overflow_max > 0
            and not bool(self._state.get("stamina_overflow_used"))
        )
        max_overflow = self.stamina_overflow_max if allow_overflow else 0
        non_overflow: list[tuple[dict, int]] = []
        overflow: list[tuple[dict, int, int]] = []  # (item, gain, overflow)
        overflow_best = None  # 仅用于日志：最小溢出候选

        for item in items:
            if (item.get("held") or 0) <= 0:
                continue
            if not self._can_auto_use(item):
                continue
            if self._is_active_now(item):
                continue
            info = parser.parse_effect(str(item.get("effect") or ""))
            if info.get("kind") != "restore" or "stamina" not in (info.get("targets") or []):
                continue
            gain = int((info.get("values") or {}).get("stamina") or 0)
            if gain <= 0:
                continue
            total = stamina + gain
            if total <= stamina_max - 1:  # 不溢出；留 1 点余量吸收恢复/截断误差
                non_overflow.append((item, gain))
                continue
            over = total - stamina_max
            if overflow_best is None or over < overflow_best[2]:
                overflow_best = (item, gain, over)
            permission = self._extension_overflow(item["id"])
            if permission is not None:
                if permission and not self._state.get("stamina_overflow_used"):
                    overflow.append((item, gain, over))
            elif allow_overflow and total <= stamina_max + max_overflow:
                overflow.append((item, gain, over))

        def quality_key(item: dict, gain: int) -> tuple[int, int, int]:
            return (
                item_catalog.quality_rank(item.get("id"), gain),
                int(gain),
                int(item.get("id") or 0),
            )

        if non_overflow:
            # 不溢出候选优先；同品质先用恢复量小的，把高品质留到后面。
            return min(non_overflow, key=lambda pair: quality_key(pair[0], pair[1]))
        if overflow:
            # 只有没有不溢出候选时才溢出；优先低品质，再看溢出量/恢复量。
            item, gain, _ = min(
                overflow,
                key=lambda row: (
                    item_catalog.quality_rank(row[0].get("id"), row[1]),
                    row[2],
                    row[1],
                    int(row[0].get("id") or 0),
                ),
            )
            return (item, gain)
        if overflow_best:
            # 可观测性：因溢出规则/锁定被跳过且无其他候选，10 分钟节流打一条
            if time.time() - float(self._state.get("overflow_skip_ts") or 0) > 600:
                self._state["overflow_skip_ts"] = time.time()
                if self._extension_overflow(overflow_best[0]["id"]) is not None:
                    reason = "本轮已溢出" if self._state.get("stamina_overflow_used") else "该药品未允许溢出"
                elif not self.stamina_overflow_enable:
                    reason = "未开启溢出，按不溢出规则跳过"
                elif self.stamina_overflow_max <= 0:
                    reason = "最大溢出点数为 0，按不溢出规则跳过"
                elif self._state.get("stamina_overflow_used"):
                    reason = "本轮已溢出过一次，等体力不足后再允许"
                else:
                    reason = f"超过允许溢出 {self.stamina_overflow_max} 点"
                self._log_event(
                    f"[体力药] {overflow_best[0].get('id')} 恢复 {overflow_best[1]}，"
                    f"当前 {stamina}/{stamina_max}，{reason}"
                )
        return None

    async def _try_stamina_potion(self, allow_without_shortage: bool = False) -> bool:
        async with self._item_lock():
            return await self._try_stamina_potion_locked(allow_without_shortage)

    async def _try_stamina_potion_locked(self, allow_without_shortage: bool = False) -> bool:
        """体力不足且没有免体力道具时，主动用恢复型体力药。

        只有收到过「体力不足」提示才允许使用；轮转模式禁用。
        """
        if not self.item_use_enabled:
            self._gate_log_once(
                "item_use_gate_log_ts", "[道具] 自动使用已关闭，跳过体力药"
            )
            return False
        if self.effective_mode() == "rotate":
            return False
        if not allow_without_shortage and not self._stamina_shortage_seen():
            return False
        if time.time() - float(self._state.get("potion_try_ts") or 0) < 120:
            return False

        stamina = self._estimated_stamina()
        stamina_max = self._effective_stamina_max()
        if stamina is None or not stamina_max:
            return False
        cost = self._cast_cost()
        if stamina >= cost:  # 不缺血就别乱吃
            return False

        items = self._state.get("items") or []
        best = self._best_stamina_item(
            items, stamina, stamina_max, cost,
            allow_without_shortage=allow_without_shortage,
        )
        if best is None:
            return False

        # 使用前确认快照新鲜：只在即将吃药这一刻查一次，不在等待期按固定间隔轮询。
        # 查询发送明确失败时用过期快照继续（避免发送失败造成永久死锁）。
        if self._bag_is_stale():
            now = time.time()
            if now - float(self._state.get("bag_asked_ts") or 0) < 60:
                return False  # 刚查过，等背包回执
            self._log_event("[体力药] 使用前刷新：钓鱼记录 → 背包")
            if not self.dry_run and self._start_refresh_chain(
                "stamina_item", key=f"stamina_item:{int(now // 600)}"
            ):
                return False
            if await self.cmd_bag():
                return False
            if not self._state.get("last_bag_ts"):
                self._log_event("[体力药] 从未获取到背包快照，本轮放弃（等回执）")
                return False
            self._log_event("[体力药] 背包查询发送失败，用过期快照继续决策")

        if self.stamina_batch_enable:
            if self._active_free_cast_id() or self._bag_is_stale():
                return False
            rows = {str(row["id"]):row for row in items if "id" in row}
            choices = self._batch_choices(rows, int(stamina), stamina_max)
            identity = self._batch_identity()
            used, _ = await self._run_batch({k:rows[k] for k in choices}, identity,
                                            self._item_extension(), direct=True)
            if (used and self._batch_identity() == identity._replace(context=identity.context[:3] + (0.0,))
                    and self._state.get("phase") != PHASE_WAIT_BITE
                    and (self._estimated_stamina() or 0) >= self._cast_cost()):
                self._state.update(cast_pending=True, phase=PHASE_COOLDOWN,
                                   next_cast_at=time.time() + self.cast_interval)
                self._save_state()
                return True
            return False

        host=getattr(self,"plugins",None)
        uid=self._current_uin()
        if host and host.provider("stamina",uid,self.group_a):
            choices={}
            for row in items:
                if str(row.get("id"))=="104":
                    continue
                choice=self._best_stamina_item([row],stamina,stamina_max,cost,allow_without_shortage=allow_without_shortage)
                if choice:
                    choices[str(row["id"])]=choice
            decision=await host.decide("stamina",uid,self.group_a,stamina=stamina,cap=stamina_max,cost=cost,
                                       candidates={k:v[1] for k,v in choices.items()},suggested=str(best[0]["id"]))
            if decision.get("item")=="skip":
                return False
            best=choices.get(decision.get("item"),best)
        item, gain = best
        self._state["potion_try_ts"] = time.time()
        self._save_state()
        self._log_event(
            f"[体力药] {int(stamina)} 不足 {cost}，用 {item['id']} "
            f"{item.get('name') or ''}（{item_catalog.quality_label(item.get('id'), gain)}）补 {gain}"
        )
        before = self._potion_context()
        if not await self.cmd_use(str(item["id"])):
            self._log_event("[体力药] 指令发送失败，先不用了")
            return False
        if self.dry_run or self._last_use_failed:
            self._log_event("[体力药] 使用失败，先不用了")
            return False

        # 消息等待期间可能已经换了新背包，不用决策时的整份旧库存回写。
        if self._find_item(item["id"]) is item and (item.get("held") or 0) > 0:
            item["held"] -= 1
        if not self._credit_potion(before, stamina, stamina_max, gain):
            return False
        new_stamina = self._state.get("stamina")
        self._state["cast_pending"] = True
        self._state["phase"] = PHASE_COOLDOWN
        self._state["next_cast_at"] = time.time() + self.cast_interval
        self._save_state()
        self._log_event(f"[体力药] 体力 {int(stamina)} -> {new_stamina}，稍后继续抛")
        return True

    # -------------------------------------------------- 使用/丢弃指令

    async def cmd_use(self, item_id: str) -> bool:
        if item_catalog.is_charm(item_id):
            self._log_event(f"[拦截] 护符 {item_id} 不能通过「使用」操作")
            return False
        mode = self._item_mode(item_id)
        if mode in ("blocked", "discard"):
            self._log_event(f"[拦截] 道具 {item_id} 已被禁用/丢弃，拒绝使用")
            return False
        return await self._send(self.group_a, f"使用 {item_id}", with_at=True, reason="item.use")

    async def cmd_discard(self, item_id: str, count: int = 1) -> bool:
        """在群 A 发「@机器人 丢弃 道具ID 数量」。"""
        amount = max(1, int(count or 1))
        return await self._send(self.group_a, f"丢弃 {item_id} {amount}", with_at=True,
                                reason="item.discard")

    async def cmd_confirm_discard(self) -> bool:
        """护符等丢弃的二次确认：在群 A 回「@机器人 是」。"""
        return await self._send(
            self.group_a,
            "是",
            with_at=True,
            reason="item.discard_confirm",
        )

    # -------------------------------------------------- 周期决策

    def _item_work_available(self, rec: dict) -> bool:
        """轻量判断是否有值得执行的道具决策（不查背包、不发消息）。"""
        if not self.item_use_enabled:
            return False
        items = self._state.get("items") or []
        if not any((i.get("held") or 0) > 0 for i in items):
            return False
        # 与 _decide_locked 一致用封顶推算值：等待恢复期真实体力在涨，raw 基线偏旧
        stamina = self._estimated_stamina()
        if stamina is None:
            stamina = rec.get("stamina")
        stamina_max = self._effective_stamina_max()
        karma = rec.get("karma")
        spirit = rec.get("spirit")
        values_ts = float(self._state.get("values_ts") or 0)
        values_stale = values_ts > 0 and (time.time() - values_ts) > 7200
        active_free = self._active_free_cast_id()
        best_stamina = None if active_free else self._best_stamina_item(
            items, stamina, stamina_max, self._cast_cost()
        )

        for item in items:
            if (item.get("held") or 0) <= 0:
                continue
            iid = item.get("id")
            # 道具列表：只有 mode=use 才进入自动决策；鱼饵/护符/手动项自动排除
            if not self._can_auto_use(item):
                continue
            if self._is_active_now(item):
                continue
            effect = str(item.get("effect") or "")
            if item_catalog.is_cleanse_effect(effect):
                continue

            if str(iid) == "48":
                if (self._item_hook("guiyuan_needed") if self._item_hook("twin_on")
                        else self._cooldown_skip_needed()):
                    return True
                continue
            info = parser.parse_effect(effect)
            kind = info.get("kind")
            cat_action = str((item.get("catalog") or {}).get("action") or "")
            if kind == "unknown":
                if cat_action not in CATALOG_USABLE_ACTIONS:
                    continue
                kind = "buff"
            if self.effective_mode() == "rotate" and (
                info.get("free")
                or cat_action in ("free_cast", "restore_stamina")
                or (kind == "restore" and "stamina" in (info.get("targets") or []))
            ):
                # 轮转不耗体力：体力药/免体力道具一律不算可用道具
                continue
            if self._item_is_free_cast(item, info):
                # 免体力药只在体力不足时用；已有生效中的那件时不续杯
                if not self._stamina_shortage_seen():
                    continue
                if not self._free_cast_need_met():
                    continue
                current = str(self._state.get("free_cast_item_id") or "")
                if current and self._item_uses_remaining(current) > 0:
                    continue
                return True
            if kind == "buff":
                return True
            if kind != "restore":
                continue

            targets = info.get("targets") or []
            values = info.get("values") or {}
            if "stamina" in targets:
                if best_stamina is not None:
                    return True
            if "spirit" in targets:
                gain = int(values.get("spirit") or 0)
                if (
                    spirit is not None
                    and not values_stale
                    and 0 < gain
                    and int(spirit) + gain <= self.spirit_cap
                ):
                    return True
            if "karma" in targets:
                gain = int(values.get("karma") or 0)
                if (
                    karma is not None
                    and not values_stale
                    and 0 < gain
                    and int(karma) + gain <= self.karma_cap
                ):
                    return True
        return False

    def _has_usable_stamina_items(self) -> bool:
        """还有可用体力药/免体力道具时，星孔倒转先尝试道具再切轮转。"""
        items = self._state.get("items") or []
        for item in items:
            if (item.get("held") or 0) <= 0:
                continue
            if not self._can_auto_use(item):
                continue
            if self._is_active_now(item):
                continue
            info = parser.parse_effect(str(item.get("effect") or ""))
            if self._item_is_free_cast(item, info):
                return True
            if str(item.get("id")) == "48":
                if self._cooldown_skip_needed():
                    return True
            elif info.get("kind") == "restore" and "stamina" in (info.get("targets") or []):
                if not self.stamina_batch_enable or self._dose(item, self._estimated_stamina(),
                                                               self._effective_stamina_max()):
                    return True
        return False

    async def _maybe_decide_items(self) -> bool:
        """周期性补道具：有可用道具时先刷新钓鱼记录和背包，再决定用哪些。"""
        if not self.item_use_enabled:
            self._gate_log_once(
                "item_use_gate_log_ts", "[道具] 自动使用已关闭，跳过周期决策"
            )
            return False
        items = self._state.get("items") or []
        if not any((i.get("held") or 0) > 0 for i in items):
            return False
        now = time.time()
        if now - float(self._state.get("item_decide_ts") or 0) < 30:
            return False
        rec = {
            "stamina": self._state.get("stamina"),
            "stamina_max": self._state.get("stamina_max"),
            "karma": self._state.get("karma"),
            "spirit": self._state.get("spirit"),
        }
        if not self._item_work_available(rec):
            return False
        self._state["item_decide_ts"] = now
        self._save_state()
        # 自动用道具前先走“钓鱼记录 → 背包”，别拿旧快照直接决策。
        if not self.dry_run and self._bag_is_stale():
            if self._start_refresh_chain(
                "items", key=f"items:{int(now // 600)}"
            ):
                self._log_event("[决策] 道具决策前刷新：钓鱼记录 → 背包")
                return True
            return False
        used = await self._decide(rec, allow_refresh=False, skip_bait=True)
        if used:
            self._schedule_next_cast(rec, cast_now=True)
        return used

    # -------------------------------------------------- 自动丢弃

    async def _maybe_auto_discard(self) -> bool:
        if not self.item_discard_enabled:
            self._gate_log_once(
                "item_discard_gate_log_ts", "[丢弃] 自动丢弃已关闭，跳过"
            )
            return False
        now = time.time()
        if now - float(self._state.get("discard_check_ts") or 0) < 60:
            return False
        self._state["discard_check_ts"] = now
        self._save_state()
        return bool(await self._auto_discard_items())

    # -------------------------------------------------- 主决策

    async def _decide(self, rec: dict, allow_refresh: bool = True,
                      skip_bait: bool = False) -> bool:
        async with self._item_lock():
            return await self._decide_locked(
                rec, allow_refresh=allow_refresh, skip_bait=skip_bait
            )

    async def _use_restore_stack(self, owner, item, key, gain, baseline):
        """同一账号的道具锁已持有。逐件等待回执，库存及恢复量只记一次。"""
        iid = str(item["id"])
        label = "灵视" if key == "spirit" else "业力"
        plugins = self.plugins
        for _ in range(int(item.get("held") or 0)):
            if (not self.enabled or not self.item_use_enabled or self._item_extension() is not owner
                    or self._state.get("phase") == PHASE_WAIT_BITE or self._find_item(iid) is not item):
                return False
            if not self._can_auto_use(item) or self._guard_active(iid):
                break
            cap = self.spirit_cap if key == "spirit" else self.karma_cap
            before = self._state.get(key)
            current = baseline if before is None else before
            held = item.get("held") or 0
            if held <= 0 or gain <= 0 or current + gain > cap:
                break
            if "before_item_use" in plugins.subs and not self.dry_run:
                result = await plugins.dispatch("before_item_use", self._current_uin(), {"item": iid})
                if result.get("block"):
                    break
                if (self._item_extension() is not owner or not self.item_use_enabled
                        or self._state.get(key) != before or self._find_item(iid) is not item
                        or not self._can_auto_use(item) or item.get("held") != held):
                    return False
            self._log_event(f"[决策] 使用 {iid}：{label} {current}->{current + gain}（上限 {cap}）")
            self._last_use_failed = False
            sent = await self.cmd_use(iid)
            if self.dry_run:
                break
            if not sent or self._last_use_failed:
                self._log_event(f"[决策] {iid} 未确认成功，停止本轮用药")
                return False
            if self._find_item(iid) is not item:
                return False  # 等待时背包已被替换，不覆盖新数据
            if item.get("held") == held:
                item["held"] = held - 1
            # 消息处理有时已根据回执写入真实增量，不能再累加一次。
            if self._state.get(key) == before:
                self._state[key] = current + gain
            self._state["values_ts"] = time.time()
            self._save_state()
            if (self._state.get(key) or 0) <= current or item.get("held") != held - 1:
                return False
        return True

    async def _decide_locked(self, rec: dict, allow_refresh: bool = True,
                             skip_bait: bool = False) -> bool:
        """按当前数值决定用哪些道具。只做保守操作，拿不准就记录不动手。"""
        if not self.item_use_enabled:
            self._gate_log_once(
                "item_use_gate_log_ts", "[道具] 自动使用已关闭，跳过决策"
            )
            return False
        # 鱼线在水里（wait_bite）时游戏会拒绝「使用/丢弃」：等这次咬钩/收竿
        # 结束再决策，避免反复查记录/背包、发出去只收到「正在钓鱼中」。
        if self._state.get("phase") == PHASE_WAIT_BITE:
            self._log_event("[决策] 正在钓鱼中，道具决策延后到收竿后")
            return False
        if self._state.get("free_cast") and not self._state.get("free_cast_item_id"):
            if self._bind_active_free_cast():
                self._save_state()
        # 用道具之前必须有一份新鲜的背包快照；查询发送明确失败时用过期快照继续
        # （避免「发送失败 → 快照永不刷新 → 决策永久放弃」的死锁）。
        if allow_refresh and self._bag_is_stale():
            now = time.time()
            if now - float(self._state.get("bag_asked_ts") or 0) < 60:
                return False  # 刚请求过，等回执
            self._log_event("[决策] 背包快照过期，先查一次背包再决定")
            if await self.cmd_bag():
                return False  # 查询已发出，等回执
            if not self._state.get("last_bag_ts"):
                if not self._state.get("bag_missing_warned"):
                    self._state["bag_missing_warned"] = True
                    self._save_state()
                    self._log_event("[决策] 从未获取到背包快照，道具决策挂起（等回执）")
                return False
            self._log_event("[决策] 背包查询发送失败，用旧快照继续决策")

        # 吃药判定用「推算值」而不是 raw 记录基线：等待恢复期间真实体力一直在涨，
        # raw 值偏旧偏低会让「不溢出」判断误通过。默认推算值封顶；主动溢出且尚未
        # 消耗完时保留高于上限的基线，避免把溢出量算丢。
        stamina = self._estimated_stamina()
        if stamina is None:
            stamina = rec.get("stamina")
        stamina_max = self._effective_stamina_max()
        karma = rec.get("karma")
        spirit = rec.get("spirit")
        karma_cap = self.karma_cap
        spirit_cap = self.spirit_cap
        cost = self._cast_cost()

        # 业力/灵视只来自钓鱼记录，太久没更新就别拿旧值做决定
        values_ts = float(self._state.get("values_ts") or 0)
        values_stale = values_ts > 0 and (time.time() - values_ts) > 7200
        if values_stale:
            self._log_event("[数值] 业力/灵视超过 2 小时没更新，本轮不用相关道具")

        items = {i["id"]: i for i in (self._items or self._state.get("items") or [])}
        if not items:
            # 背包可能本来就是空的：不要每轮都问，5 分钟内只用空快照
            last = max(
                float(self._state.get("last_bag_ts") or 0),
                float(self._state.get("bag_asked_ts") or 0),
            )
            if time.time() - last > 300:
                self._log_event("[决策] 背包为空，5 分钟后再查一次")
                await self.cmd_bag()
            return False

        # 所有道具都用光了：隔一段时间重新拉一次背包，别一直用旧快照
        if not any((i.get("held") or 0) > 0 for i in items.values()):
            last = max(
                float(self._state.get("last_bag_ts") or 0),
                float(self._state.get("bag_asked_ts") or 0),
            )
            if time.time() - last > 600:
                self._log_event("[决策] 道具都快照全失效，重新拉一次背包")
                await self.cmd_bag()
            return False

        # 只在「更好的道具」实际接管本账号时启用，保留其他插件和内置策略。
        owner = self._item_extension()
        ordered_restore = owner is not None and self.plugins.managed_source(self._current_uin()) is owner
        restores = {}
        plans: list[tuple[int, str]] = []
        free_planned = False
        force_free = bool(self._state.get("free_cast_force"))
        active_free = self._active_free_cast_id()
        best_stamina = None if active_free else self._best_stamina_item(
            list(items.values()), stamina, stamina_max, cost
        )

        batch = self.stamina_batch_enable and best_stamina is not None
        if batch:
            batch_identity = self._batch_identity()
            batch_choices = self._batch_choices({str(i):row for i,row in items.items()}, int(stamina), stamina_max)

        # 通用语义解析：不依赖固定说法，按 kind/targets/values/duration 决策
        for item in sorted(items.values(), key=lambda x: x["id"]):
            item_id = item["id"]
            if (item.get("held") or 0) <= 0:
                continue
            # 道具列表：只有 mode=use 才自动使用；鱼饵/护符/手动项/禁用/丢弃都跳过
            if not self._can_auto_use(item):
                continue
            if skip_bait and item_catalog.is_bait(item_id):
                continue
            if self._is_active_now(item):
                remaining = self._item_uses_remaining(item_id)
                self._log_event(
                    f"[决策] {item.get('name') or item_id} 还有 {remaining or 1} 次效果，用完再补",
                    evt="item.skip",
                    uin=self._current_uin(),
                    item=item_id,
                    reason="active",
                    remaining=remaining,
                )
                continue

            effect = str(item.get("effect") or "")
            name = item.get("name") or f"ID{item_id}"

            # 解除/净化/驱散类：一律不自动使用（用户明确要求，留着自己决定）
            if item_catalog.is_cleanse_effect(effect):
                self._log_event(f"[决策] {name} 是解除/净化类，不自动使用")
                continue

            if str(item_id) == "48":
                twin = self._item_hook("twin_on")
                if (self._item_hook("guiyuan_needed") if twin else self._cooldown_skip_needed()):
                    plans.append((item_id, "归元，下一竿追加双生" if twin else "归元，推进冷却和自然恢复"))
                continue
            info = parser.parse_effect(effect)
            kind = info["kind"]
            cat_action = str((item.get("catalog") or {}).get("action") or "")

            if kind == "passive":
                continue  # 永久生效/护符，已在身上
            if kind == "harmful":
                self._log_event(f"[决策] {name} 是负面效果，跳过：{effect[:40]}")
                continue
            if kind == "unknown":
                if info.get("unusable"):
                    self._log_event(f"[决策] {name} 不能直接使用（兑换货币），跳过")
                    continue
                # 图鉴说是可用增益（buff/transform 之类），但效果文案没读懂：
                # 以图鉴为准照常使用，别把道具烂在背包里。
                if cat_action in CATALOG_USABLE_ACTIONS:
                    kind = "buff"
                    self._log_event(f"[决策] {name} 效果没读懂，按图鉴当增益使用：{effect[:40]}")
                else:
                    self._log_event(f"[决策] {name} 效果识别不了，跳过：{effect[:40]}")
                    continue

            if self.effective_mode() == "rotate" and (
                info.get("free")
                or cat_action == "free_cast"
                or cat_action == "restore_stamina"
                or (kind == "restore" and "stamina" in (info.get("targets") or []))
            ):
                self._log_event(
                    f"[决策] 轮转/星孔轮转阶段不使用体力药/免体力道具：{name}",
                    evt="item.skip",
                    uin=self._current_uin(),
                    item=item_id,
                    reason="rotate_stamina",
                )
                continue

            duration = int(info.get("duration") or 1)
            if self._item_is_free_cast(item, info):
                # 免体力药只在体力不足时用；但「次数用完」触发的补链要能用下一件，
                # 不受 shortage/当前体力门槛限制。已有生效中的那件时不续杯。
                if not force_free and not self._stamina_shortage_seen():
                    continue
                if not force_free and not self._free_cast_need_met():
                    continue
                current = str(self._state.get("free_cast_item_id") or "")
                if current and self._item_uses_remaining(current) > 0:
                    continue
                if free_planned:
                    continue
                free_planned = True
                plans.append((item_id, f"{name}：{effect[:40]}（{duration} 次）"))
                continue

            if self._guard_active(item_id):
                continue  # 还在生效次数内，别叠加浪费

            targets = info.get("targets") or []
            values = info.get("values") or {}

            if kind == "restore" and "stamina" in targets:
                if stamina is None or not stamina_max:
                    continue
                if batch:
                    if str(item_id) not in batch_choices:
                        continue
                    gain = batch_choices[str(item_id)][0]
                elif best_stamina is not None and item_id == best_stamina[0]["id"]:
                    gain = int(best_stamina[1])
                else:
                    continue
                plans.append((item_id, f"体力 {stamina} 不足 {cost}，{name} 补 {gain}"))
                continue

            if kind == "restore" and "spirit" in targets:
                if spirit is None or values_stale:
                    continue
                gain = int(values.get("spirit") or 0)
                if spirit + gain <= spirit_cap:
                    if ordered_restore:
                        restores[item_id] = ("spirit", gain, spirit)
                    plans.append((item_id, f"灵视 {spirit}->{spirit + gain}（上限 {spirit_cap}）"))
                continue

            if kind == "restore" and "karma" in targets:
                if karma is None or values_stale:
                    continue
                gain = int(values.get("karma") or 0)
                if karma + gain <= karma_cap:
                    if ordered_restore:
                        restores[item_id] = ("karma", gain, karma)
                    plans.append((item_id, f"业力 {karma}->{karma + gain}（上限 {karma_cap}）"))
                continue

            # 消耗品要手动使用：增益 / 转化类也照常发「使用」。
            # 只有在「已经生效中」或会被上限/溢出规则拦下时才跳过。
            if kind == "buff":
                plans.append((item_id, f"{name}：{effect[:40]}（{duration} 次）"))
                continue

        # 一次体力不足只允许「拾光/免消耗」或「体力药」其中一件。
        # 免消耗已生效、或本轮已排了免消耗时，把体力恢复药全部移除。
        free_plan_ids: set[int] = set()
        stamina_potion_ids: set[int] = set()
        for item in items.values():
            info = parser.parse_effect(str(item.get("effect") or ""))
            if str(item["id"]) == "48":
                stamina_potion_ids.add(item["id"])
            elif self._item_is_free_cast(item, info):
                free_plan_ids.add(item["id"])
            elif info.get("kind") == "restore" and "stamina" in (info.get("targets") or []):
                stamina_potion_ids.add(item["id"])
        planned_free = {iid for iid, _ in plans if iid in free_plan_ids}
        if active_free or planned_free:
            plans = [(iid, reason) for iid, reason in plans if iid not in stamina_potion_ids]

        stamina_ids = set()
        for item in items.values():
            info = parser.parse_effect(str(item.get("effect") or ""))
            if self._item_is_free_cast(item, info) or ("stamina" in (info.get("targets") or [])
                                    and info.get("kind") == "restore"):
                stamina_ids.add(item["id"])
        used_stamina = False
        plugins = getattr(self, "plugins", None)
        if plans and plugins and "before_item_plan" in plugins.subs and not self.dry_run:
            lookup = {str(i): (i, reason) for i, reason in plans}
            if len(lookup) == len(plans) and "104" not in lookup:
                decision = await plugins.dispatch("before_item_plan", self._current_uin(), {"items":list(lookup)})
                if "items" in decision:
                    plans = [lookup[i] for i in decision["items"]]
        # 同轮归元与普通体力药互斥。接管方可按本次计划选择保留哪一件。
        if any(i in stamina_potion_ids and str(i) != "48" for i,_ in plans):
            plans = [(i,reason) for i,reason in plans if str(i) != "48"]
        plans.sort(key=lambda pair: pair[0] not in (stamina_potion_ids | free_plan_ids))
        # 计划过滤完再按恢复量排序。灵视、业力各自排序，其他道具的位置不变。
        if restores:
            for key in ("spirit", "karma"):
                slots = [n for n, (iid, _) in enumerate(plans)
                         if iid in restores and restores[iid][0] == key]
                ranked = sorted((plans[n] for n in slots),
                                key=lambda row: (restores[row[0]][1], int(row[0])))
                for n, row in zip(slots, ranked):
                    plans[n] = row
        batch_rows = {str(i):items[i] for i,_ in plans if batch and str(i) in batch_choices}
        batch_done = False
        for item_id, reason in plans:
            if str(item_id) in batch_rows:
                if batch_done:
                    continue
                batch_done = True
                used_stamina, proceed = await self._run_batch(batch_rows, batch_identity, owner)
                if used_stamina:
                    rec["stamina"] = self._state.get("stamina")
                if not proceed:
                    break
                continue
            if item_id in restores:
                if not await self._use_restore_stack(owner, items[item_id], *restores[item_id]):
                    break
                continue
            if plugins and "before_item_use" in plugins.subs and str(item_id) != "104" and not self.dry_run:
                if (await plugins.dispatch("before_item_use", self._current_uin(), {"item":str(item_id)})).get("block"):
                    continue
            if self._find_item(item_id) is not items[item_id] or not self._can_auto_use(items[item_id]):
                continue
            info = parser.parse_effect(str(items[item_id].get("effect") or ""))
            if info["kind"] == "restore" and any(
                int((self._state.get(k) if self._state.get(k) is not None else baseline) or 0)
                + int(info["values"].get(k) or 0) > cap
                for k,baseline,cap in (("spirit",spirit,spirit_cap),("karma",karma,karma_cap))
                if k in info["targets"]):
                continue
            before = self._potion_context()
            balances = {key: self._state.get(key) for key in ("spirit", "karma")}
            self._last_use_failed = False
            self._log_event(f"[决策] 使用 {item_id}：{reason}")
            if not await self.cmd_use(str(item_id)) and not self.dry_run:
                self._log_event(f"[决策] 道具 {item_id} 未成功，停止后续操作，保留已确认收益")
                break

            if self.dry_run or not self.enabled:
                # 干跑不会真的发消息，但保留与真实路径一致的“用过体力类道具”
                # 决策与发送意图，便于离线回放/日志核对。
                if item_id in stamina_ids:
                    used_stamina = True
                self._log_event(
                    f"[决策] 干跑：将使用 {item_id}（{reason}）",
                    evt="item.dry_use",
                    uin=self._current_uin(),
                    item=item_id,
                )
                continue

            if self._last_use_failed:
                self._log_event("[决策] 上一条使用失败，本轮停止")
                break

            # 本地扣数，避免同一件道具被连续重复使用
            for it in items.values():
                if it["id"] == item_id and isinstance(it.get("held"), int) and it["held"] > 0:
                    it["held"] -= 1
            # 连续生效类按解析出的次数写入剩余次数表，用完前不重复使用。
            # 图鉴可用但文案没读懂的道具也要登记，否则会像寻宝罗盘一样反复使用。
            info = parser.parse_effect(str((items.get(item_id) or {}).get("effect") or ""))
            self._register_item_uses_after_use(item_id, info)
            if str(item_id) == "48":
                if not self._item_hook("twin_on"):
                    if self._potion_context()[:4] != before[:4]:
                        break
                    self._apply_cooldown_skip(7200, credit_stamina=self._potion_context() == before)
                if before[3] and self._potion_context()[:4] == before[:4]:
                    available = self._estimated_stamina()
                    if available is not None and available >= self._cast_cost():
                        if self._credit_potion(before, stamina, stamina_max, 0):
                            rec["stamina"] = self._state.get("stamina")
                            used_stamina = True
                if self._find_item(item_id) is not items[item_id]:
                    break
                continue

            # 每条成功回执单独入账，后续道具超时或被拒不能撤销本件收益。
            if item_id in planned_free:
                self._clear_stamina_shortage()
                used_stamina = True
            if info.get("kind") == "restore":
                vals = info.get("values") or {}
                targets = info.get("targets") or []
                gain = int(vals.get("stamina") or 0)
                if "stamina" in targets and gain and stamina is not None and stamina_max:
                    if not self._credit_potion(before, stamina, stamina_max, gain):
                        break
                    rec["stamina"] = self._state.get("stamina")
                    used_stamina = True
                for key, baseline, cap, label in (("spirit", spirit, spirit_cap, "灵视"),
                                                   ("karma", karma, karma_cap, "业力")):
                    amount = int(vals.get(key) or 0)
                    if key not in targets or not amount or baseline is None:
                        continue
                    old = balances[key]
                    if self._state.get(key) == old:
                        current = baseline if old is None else old
                        self._state[key] = min(cap, int(current) + amount)
                        self._state["values_ts"] = time.time()
                        self._log_event(f"[道具] {label} {current} -> {self._state[key]}（+{amount}）")
            self._save_state()
            if self._find_item(item_id) is not items[item_id]:
                break

        if self._state.get("free_cast_force"):
            # 本轮补链已决策：不管有没有找到下一件，都清掉标记，回去继续抛竿
            self._state["free_cast_force"] = False
            self._state["free_cast_exhausted_ts"] = 0.0
            self._save_state()
        return used_stamina
