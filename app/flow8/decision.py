from __future__ import annotations
import asyncio, time
from .. import item_catalog, parser
from ..item_policy import get_item_policy
from ..state import PHASE_COOLDOWN, PHASE_WAIT_BITE


CATALOG_USABLE_ACTIONS = {"buff", "transform", "cooldown", "free_cast", "restore"}


class ItemDecision:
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
                if not self.stamina_batch_enable or self._best_stamina_item(
                        [item], self._estimated_stamina(), self._effective_stamina_max(),
                        self._cast_cost(), allow_without_shortage=True):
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

        batch = best_stamina is not None and self._is_batch_potion(best_stamina[0])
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
