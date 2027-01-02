"""体力域：推算/观测/消耗学习、体力不足处理与排期。

自 fishing.py 拆出（2026-11-01 总分重构）。
"""

from __future__ import annotations

import time

from datetime import datetime

from . import item_catalog
from .state import PHASE_COOLDOWN, PHASE_WAIT_BITE

class StaminaMixin:


    def _effective_stamina_max(self) -> int:
        """实际使用的上限：优先用观测值，只有完全未知时才用配置锚点。

        羔羊 -60%、水囊 +30 都会让上限合法大幅变化，配置值不能把观测值顶回去。
        """
        try:
            state_max = int(self._state.get("stamina_max") or 0)
        except (TypeError, ValueError):
            state_max = 0
        if state_max > 0:
            return state_max
        return max(0, self.stamina_max_setting)



    def _estimated_stamina(self) -> float | None:
        """按自然恢复速度推算当前体力（1 点 / stamina_regen_seconds）。

        主动溢出体力后，基线可能高于上限；在扣到上限以下前不封顶、也不在上限
        之上继续加自然恢复，避免把溢出量算丢。
        """
        base = self._state.get("stamina")
        if base is None:
            return None
        ts = float(self._state.get("stamina_ts") or 0)
        cap = self._effective_stamina_max()
        overflow_used = bool(self._state.get("stamina_overflow_used"))
        if overflow_used and isinstance(cap, int) and cap > 0 and float(base) > float(cap):
            return float(base)
        if ts <= 0:
            return float(base)
        grown = (time.time() - ts) // self.stamina_regen
        value = float(base) + max(0, int(grown))
        if isinstance(cap, int) and cap > 0:
            value = min(value, float(cap))
        return value



    def _mark_stamina(self, value: int | None, cap: int | None = None,
                      source: str = "weak") -> None:
        """记录一次观测到的体力（并刷新时间戳，作为推算起点）。

        上限会随羔羊 -60%、水囊 +30 等合法大幅变化，所以不再限制涨跌幅；
        只拒绝自相矛盾（当前体力 > 上限）或明显不是上限的值（<10 / >999）。
        source="record" 表示记录页/背包页的权威观测，采纳后写入锁定标记。
        """
        if value is None:
            return
        try:
            value = int(value)
        except (TypeError, ValueError):
            return
        try:
            cap = int(cap) if cap is not None else 0
        except (TypeError, ValueError):
            cap = 0

        prev_max = self._state.get("stamina_max")
        try:
            prev_max = int(prev_max) if prev_max is not None else 0
        except (TypeError, ValueError):
            prev_max = 0
        known_max = prev_max if prev_max > 0 else self.stamina_max_setting

        if cap > 0:
            # 主动溢出时 value > cap 是预期结果，不要当 OCR 误读；保留已知上限。
            overflow_expected = (
                bool(self._state.get("stamina_overflow_used")) and value > cap
            )
            if overflow_expected:
                if known_max > 0:
                    self._state["stamina_max"] = known_max
                else:
                    self._state["stamina_max"] = cap
            elif cap < 10 or cap > 999:
                self._log_event(
                    f"[体力] 上限 {cap} 不合理（疑似 OCR），沿用 "
                    f"{known_max if known_max > 0 else '未知'}"
                )
                if known_max > 0:
                    self._state["stamina_max"] = known_max
            elif cap < value:
                self._log_event(
                    f"[体力] 当前体力 {value} 大于上限 {cap}（疑似 OCR 矛盾），沿用 "
                    f"{known_max if known_max > 0 else '未知'}"
                )
                if known_max > 0:
                    self._state["stamina_max"] = known_max
            else:
                # 自洽即采纳：允许 35/88/118 这类大幅变化
                self._state["stamina_max"] = cap
                if source == "record":
                    self._state["stamina_max_record_locked"] = True

        old_value = self._state.get("stamina")
        self._state["stamina"] = value
        if old_value!=value and "on_stamina_change" in getattr(getattr(self,"plugins",None),"subs",{}):
            self.plugins.emit("on_stamina_change",self._current_uin(),previous=old_value,value=value,source=source)
        self._state["stamina_ts"] = time.time()

        # 排期收紧：体力观测 ≥ 抛竿消耗而排期还很远时，重排为立即抛。
        # 编织的 weave/rest 阶段有双生 CD 锚点，不能被体力观测提前。
        now_ts = time.time()
        if self.fishing_mode() == "weave" and self.weave_phase() in ("weave", "rest"):
            guard = float(self._state.get("next_weave_at") or 0)
            guard = max(guard, float(self._state.get("weave_ready_until") or 0))
            if now_ts < guard:
                self._save_state()
                return
        cost = self._cast_cost()
        if cost and value >= cost:
            nxt = float(self._state.get("next_cast_at") or 0)
            if nxt - now_ts > self.cast_interval:
                self._state["next_cast_at"] = now_ts + self.cast_interval
                self._state["cast_pending"] = True
                self._log_event(
                    f"[排期收紧] 体力 {value} 已够 {cost}，重排为立即抛竿"
                )
        self._save_state()



    def _bag_is_stale(self) -> bool:
        # 空背包也是合法快照：只看「多久以前查的」，不看有没有道具
        last = float(self._state.get("last_bag_ts") or 0)
        if last <= 0:
            return True
        return (time.time() - last) > self.bag_refresh_seconds



    def _mark_item_missing(self, name: str) -> None:
        """道具用不了：标记 0 持有并停掉这一轮决策，避免死循环。"""
        items = self._state.get("items") or []
        hit = None
        for it in items:
            if it.get("name") == name:
                it["held"] = 0
                hit = it
                break
        self._state["items"] = items
        self._items = items
        self._last_use_failed = True
        self._save_state()

        # 使用失败就别急着抛竿，等一会儿再说
        if self._state.get("cast_pending"):
            self._state["cast_pending"] = False
            self._state["next_cast_at"] = time.time() + 120
            self._save_state()
        self._log_event(
            f"[道具] 「{name}」(ID{hit['id'] if hit else '?'}) 不可用，已从候选里剔除"
        )



    def _log_active_effects(self) -> None:
        """把背包里「生效中」的效果名记到日志，并标出图鉴里的负面状态。"""
        effects = self._state.get("active_effects") or []
        names = [
            (e.get("name") if isinstance(e, dict) else str(e)) for e in effects
        ]
        names = [n for n in names if n]
        debuffs = [n for n in names if item_catalog.is_negative_name(n)]
        self._state["active_debuffs"] = debuffs
        self._save_state()
        # 「生效中」原文没有 ID，这里按图鉴名反查补上，方便对照背包与日志。
        labels: list[str] = []
        for n in names:
            try:
                iid = item_catalog.id_by_name(n) or ""
            except Exception:  # noqa: BLE001
                iid = ""
            labels.append(f"{n}(ID{iid})" if iid else f"{n}(ID?)")
        if labels:
            self._log_event(f"[生效中] {', '.join(labels)}")
        if debuffs:
            self._log_event(
                f"[减益] 生效中：{', '.join(debuffs)}（净化道具不自动使用，等待其消失）"
            )
        elif self._state.get("debuff_probe"):
            self._log_event("[生效中] 背包里没有识别到已知负面状态（可能是未收录的新状态）")
        if self._state.get("debuff_probe"):
            self._state["debuff_probe"] = False
            self._save_state()



    # -------------------------------------------------- 阻塞刷新链

    def _refresh_active(self) -> bool:
        return bool(self._state.get("refresh_stage"))

    def _start_refresh_chain(self, reason: str, key: str = "") -> bool:
        """启动一次“钓鱼记录 → 背包 → 道具”的阻塞刷新链。

        一次阻塞只跑一条；同 key 10 分钟内、全局 60 秒内不重复。
        等咬钩期间不启动（游戏中不允许用道具）。
        """
        if not self.enabled:
            return False
        if self.dry_run:
            # 干跑不会真的出图，启动链只会空等
            return False
        if self._state.get("phase") == PHASE_WAIT_BITE:
            return False
        if self._state.get("refresh_stage"):
            return False
        now = time.time()
        last = float(self._state.get("refresh_ts") or 0)
        key = str(key or f"{reason}:{int(now // 60)}")
        if str(self._state.get("refresh_key") or "") == key and now - last < 600:
            return False
        if now - last < 60:
            return False
        self._state.update(
            {
                "refresh_stage": "record",
                "refresh_reason": reason,
                "refresh_key": key,
                "refresh_ts": now,
                "refresh_attempts": 0,
                "record_retry_at": 0,
                "bag_retry_at": 0,
                "harvest_bag_pending": False,
                "phase": PHASE_COOLDOWN,
            }
        )
        self._save_state()
        self._log_event(
            f"[刷新链] 开始（{reason}）：钓鱼记录 → 背包 → 道具",
            evt="refresh.start",
            uin=str(self._UIN.get() or self._default_uin or ""),
            reason=reason,
            key=key,
        )
        return True

    async def _process_refresh_chain(self) -> bool:
        """推进刷新链；返回 True 表示本轮先别做道具决策/抛竿。"""
        stage = self._state.get("refresh_stage")
        if not stage:
            return False
        now = time.time()
        started = float(self._state.get("refresh_ts") or 0)
        attempts = int(self._state.get("refresh_attempts") or 0)
        if now - started > 600 or attempts >= 3:
            reason = str(self._state.get("refresh_reason") or "")
            self._state["refresh_stage"] = None
            self._state["refresh_reason"] = ""
            if reason == "item_counter":
                self._state["free_cast_force"] = False
                self._state["free_cast_exhausted_ts"] = 0.0
            self._save_state()
            self._log_event(
                f"[刷新链] 超时/重试过多（{reason}），回退排期",
                evt="refresh.abort",
                uin=str(self._UIN.get() or "-"),
                reason=reason,
                attempts=attempts,
            )
            self._schedule_next_cast(
                {
                    "stamina": self._state.get("stamina"),
                    "stamina_max": self._state.get("stamina_max"),
                    "karma": self._state.get("karma"),
                    "spirit": self._state.get("spirit"),
                },
                cast_now=False,
                respect_stamina=(reason in ("shortage", "starhole_items")),
            )
            return False
        if self._expect in ("record", "bag", "auto"):
            return True
        reason = str(self._state.get("refresh_reason") or "")
        if stage == "record":
            if now - float(self._state.get("record_ask_ts") or 0) < 60:
                return True
            self._state["refresh_attempts"] = attempts + 1
            self._save_state()
            if not await self.cmd_record(reason=f"refresh.{reason or 'record'}"):
                self._state["record_retry_at"] = now + 60
                self._save_state()
            return True
        if stage == "bag":
            if now - float(self._state.get("bag_asked_ts") or 0) < 60:
                return True
            self._state["refresh_attempts"] = attempts + 1
            self._save_state()
            if not await self.cmd_bag(reason=f"refresh.{reason or 'bag'}"):
                self._state["bag_retry_at"] = now + 60
                self._save_state()
            return True
        return False

    def _abort_refresh_chain(self, reason: str, rec: dict | None = None) -> None:
        """记录不可用/异常时中止链，避免永远挂在 record 阶段。"""
        if not self._state.get("refresh_stage"):
            return
        stage = str(self._state.get("refresh_stage") or "")
        refresh_reason = str(self._state.get("refresh_reason") or "")
        self._state["refresh_stage"] = None
        self._state["refresh_reason"] = ""
        if refresh_reason == "item_counter":
            self._state["free_cast_force"] = False
            self._state["free_cast_exhausted_ts"] = 0.0
        self._save_state()
        self._log_event(
            f"[刷新链] 中止（{reason}，stage={stage}）",
            evt="refresh.abort",
            uin=str(self._UIN.get() or "-"),
            reason=reason,
            stage=stage,
        )
        if rec is not None:
            self._schedule_next_cast(
                rec,
                cast_now=False,
                respect_stamina=(refresh_reason in ("shortage", "starhole_items")),
            )


    def _exhaust_free_cast_on_shortage(self, info: dict) -> str:
        """「体力不足」= 体力耗尽 + 当前免体力药次数耗尽。

        游戏拒绝这一竿，说明免消耗并没有真正生效。本地残留次数如果不清，
        loop 的 free 判断会继续为真、跳过起抛门槛，于是每 5 秒重复抛竿。
        这里按用户口径直接判定次数耗尽；之后必须重新「使用」道具才恢复。
        """
        state = self._state
        item_id = str(state.get("free_cast_item_id") or "")
        if not item_id and state.get("free_cast"):
            try:
                item_id = self._bind_active_free_cast()
            except Exception:  # noqa: BLE001
                item_id = ""
        remaining = 0
        if item_id:
            try:
                remaining = int(self._item_uses_remaining(item_id) or 0)
            except Exception:  # noqa: BLE001
                remaining = 0
            uses = self._item_uses_table()
            uses[item_id] = 0
            state["item_uses"] = uses
        if item_id or state.get("free_cast"):
            state["free_cast"] = False
            state["free_cast_item_id"] = ""
            state["free_cast_scope"] = ""
            state["free_try_ts"] = 0
            state["free_cast_exhausted_ts"] = time.time()
            self._save_state()
            self._log_event(
                "[免体力] 体力不足 → 判定次数耗尽"
                + (f"：ID{item_id}" if item_id else "")
                + f"（原剩 {remaining}）",
                evt="item.free_shortage_cleared",
                uin=str(self._UIN.get() or "-"),
                item=item_id or "-",
                remaining_before=remaining,
            )
        return item_id


    async def _handle_shortage(self, info: dict) -> None:
        """抛竿被拒（体力不足）：**先查钓鱼记录**刷新体力/业力/灵视，
        记录图到货后自动查背包并用道具，最后排下次抛竿。"""
        if self._state.get("stamina_overflow_used"):
            self._state["stamina_overflow_used"] = False
            self._save_state()
            self._log_event("[体力药] 收到体力不足，解除溢出锁，下次可再溢出")
        # 游戏说体力不足，说明这次抛竿没被接受；但上一条线可能还在水里。
        # 不把它收掉，游戏会持续发“鱼线吱吱/轮子出线”，而本地 phase 已是
        # cooldown，这些咬钩提示会被丢掉。这里先补一次收竿清理旧线。
        now_clean = time.time()
        last_clean = float(self._state.get("shortage_clean_ts") or 0)
        if (
            self._state.get("phase") == PHASE_WAIT_BITE
            and now_clean - last_clean > 10
        ):
            self._state["shortage_clean_ts"] = now_clean
            self._save_state()
            self._log_event("[体力不足] 先补收竿清理旧线")
            try:
                await self.cmd_reel(reason="auto.shortage_clean")
            except Exception as exc:  # noqa: BLE001
                self._log_event(f"[体力不足] 清理旧线失败：{type(exc).__name__}: {exc}")
        self._state.update(
            {
                "eta_seconds": info.get("eta_seconds"),
                "phase": PHASE_COOLDOWN,
                # 标记最近一次体力不足：体力药/免体力药只在这之后才允许使用
                "stamina_shortage_ts": time.time(),
                "last_shortage_ts": time.time(),
                # 体力不足是明确的游戏回执，解除抛竿回执看门狗
                "cast_ack_fail_count": 0,
                "cast_ack_backoff_until": 0,
                # 本轮连续抛竿结束：等下次体力回到起抛门槛，或道具续上后再开
                "invert_burst": False,
            }
        )
        self._mark_stamina(
            info.get("stamina"), info.get("stamina_max"), source="shortage"
        )
        self._save_state()
        self._log_event(
            f"[体力不足] 当前 {info.get('stamina')}/{info.get('stamina_max')}，"
            f"距下一点恢复 {info.get('eta_seconds')}s"
        )
        self._exhaust_free_cast_on_shortage(info)

        reported = info.get("stamina")
        if isinstance(reported, (int, float)):
            reported = int(reported)
            cost = self._cast_cost()
            stamina_max = info.get("stamina_max") or self._effective_stamina_max()
            if reported >= cost:
                # 体力够却被拒：可能是 debuff 抬高了消耗
                if (
                    self._state.get("last_cast_kind") != "weave"
                    and reported < int(stamina_max or 0)
                    and reported <= cost + 20
                ):
                    self._state["cast_cost_seen"] = reported + 1
                    self._state["cast_cost_seen_ts"] = time.time()
                    self._save_state()
                    self._log_event(
                        f"[减益] 实际抛竿消耗至少 {reported + 1}（当前动作成本 {cost}）"
                    )
                else:
                    self._log_event(
                        f"[减益] 体力 {reported}/{stamina_max} 仍被拒，"
                        f"暂不抬高消耗（可能不是消耗问题）"
                    )

        # 星孔：倒转阶段体力不足时，先用完可用体力药/免体力道具；
        # 道具耗尽或关闭后才发护符切轮转。
        if self.fishing_mode() == "starhole" and self.starhole_phase() == "invert":
            if self.item_use_enabled and self._has_usable_stamina_items():
                key = f"starhole_items:{int(float(self._state.get('last_cast_ts') or 0))}"
                if self._start_refresh_chain("starhole_items", key=key):
                    self._log_event("[星孔] 体力不足，先用道具，耗尽后再切轮转")
                    return
            await self.starhole_to_rotate()
            return

        # 统一交由刷新链：钓鱼记录 → 背包（强制）→ 道具 → 排期。
        # 一次体力不足只跑一条链；链已在跑/刚跑过时用提示数值兜底排期。
        key = f"shortage:{int(float(self._state.get('last_cast_ts') or 0))}"
        if self._start_refresh_chain("shortage", key=key):
            self._log_event("[体力不足] 启动刷新链：记录 → 背包 → 道具")
            return
        # 刷新链被 60s/600s 节流或已在跑：不能因此干等自然恢复。
        # 用当前内存库存补一件：拾光优先，没有拾光再用体力药；只成功一件。
        try:
            if await self._try_free_cast_item(allow_without_shortage=True):
                self._log_event("[体力不足] 刷新链未启动，直接用免消耗药")
                return
            if await self._try_stamina_potion(allow_without_shortage=True):
                self._log_event("[体力不足] 刷新链未启动，直接用体力药")
                return
        except Exception as exc:  # noqa: BLE001
            self._log_event(f"[体力不足] 直接用药失败：{type(exc).__name__}: {exc}")
        self._log_event("[体力不足] 刷新链已在跑/刚跑过，用提示数值排期")
        self._schedule_next_cast(info, cast_now=False, respect_stamina=True)



    def _weave_stamina_ready_at(self, now: float | None = None) -> float:
        """当前体力自然恢复到「编织成本」的时间。"""
        now = time.time() if now is None else now
        stamina = self._estimated_stamina()
        if stamina is None:
            return now
        need = self.weave_gate_cost() - int(stamina)
        if need <= 0:
            return now
        eta = self._state.get("eta_seconds")
        first = eta if isinstance(eta, (int, float)) and eta >= 0 else self.stamina_regen
        return now + first + max(0, need - 1) * self.stamina_regen

    def _weave_ready_at(self, now: float | None = None) -> float:
        """下一次编织时间 = max(双生/编织/丰收 CD, 体力恢复到编织成本)。"""
        now = time.time() if now is None else now
        cd = float(self._state.get("weave_ready_until") or 0)
        fallback = self._state.get("weave_fallback_cd", self.weave_cd_fallback_seconds())
        last = float(self._state.get("weave_last_cast_ts") or 0)
        if fallback > 0 and last > 0:
            cd = max(cd, last + fallback)
        return max(cd, self._weave_stamina_ready_at(now))

    def _enter_weave_rest(self, reason: str = "drain") -> None:
        """普通竿把体力用光且没有药：转入 rest，等双生 CD 与体力恢复。"""
        target = self._weave_ready_at()
        self._state["weave_phase"] = "rest"
        self._state["next_weave_at"] = target
        self._state["next_cast_at"] = target
        self._state["cast_pending"] = True
        self._state["eta_seconds"] = None
        self._save_state()
        when = datetime.fromtimestamp(target).strftime("%H:%M:%S")
        cd = float(self._state.get("weave_ready_until") or 0)
        cd_txt = datetime.fromtimestamp(cd).strftime("%H:%M:%S") if cd > 0 else "未知"
        self._log_event(
            f"[编织] {reason}，进入等待：双生CD {cd_txt}，"
            f"体力 {self._estimated_stamina()}/{self.weave_gate_cost()}，"
            f"下次编织 {when}"
        )

    def _schedule_next_cast(self, rec: dict, cast_now: bool = False,
                            action: str | None = None,
                            respect_stamina: bool = False) -> None:
        """按「体力 + 恢复时间」推算下一次抛竿时刻。

        5.6.0 起：除编织模式外，默认**不按本地体力估算等待**——抛竿有随机事件，
        一直抛到游戏明确回「体力不足」为止。只有刚收到游戏体力不足、且没有
        可用道具时，调用方传 respect_stamina=True，才按真实体力/恢复时间排期。
        """
        cost = self._cast_cost(action)
        # 倒转连续抛竿结束后，下一轮要等体力回到「起抛体力」，而不是只回到
        # 单次消耗；否则会先排到 15，再在 tick 里被 60 二次拦住。
        if (
            self.fishing_mode() == "invert"
            and respect_stamina
            and not self._state.get("invert_burst")
        ):
            cost = max(cost, self.invert_min_cast_stamina)
        if self.fishing_mode() == "weave" and self.weave_phase() in ("weave", "rest"):
            cost = self.weave_gate_cost()
        stamina = rec.get("stamina")
        if stamina is None:
            stamina = self._state.get("stamina")
        if stamina is None:
            return

        eta = self._state.get("eta_seconds")
        regen = self.stamina_regen
        now = time.time()
        gate_stamina = self.fishing_mode() == "weave" or respect_stamina

        if cast_now or not gate_stamina or stamina >= cost:
            next_at = now
            if cast_now:
                wait_desc = "体力足够，立即"
            elif not gate_stamina:
                wait_desc = "继续抛竿（不等本地体力，直到游戏提示体力不足）"
            else:
                wait_desc = "体力足够，立即"
        else:
            need = cost - stamina
            first = eta if isinstance(eta, (int, float)) and eta >= 0 else regen
            wait = first + max(0, need - 1) * regen
            next_at = now + wait
            wait_desc = f"体力 {stamina}/{cost}，需 {need} 点，约 {int(wait)}s 后"

        # 编织的 rest/weave 阶段：体力排期不能早于双生 CD
        if self.fishing_mode() == "weave" and self.weave_phase() in ("weave", "rest"):
            guard = float(self._state.get("next_weave_at") or 0)
            guard = max(guard, float(self._state.get("weave_ready_until") or 0))
            if guard > next_at:
                next_at = guard
                wait_desc += f"；等双生CD到 {datetime.fromtimestamp(guard).strftime('%H:%M:%S')}"

        self._state["next_cast_at"] = next_at
        self._state["eta_seconds"] = None
        if cast_now:
            self._state["cast_pending"] = True
        self._save_state()
        when = datetime.fromtimestamp(next_at).strftime("%H:%M:%S")
        learned = int(self._state.get("cast_cost_seen") or 0)
        wait_desc += (
            f"（mode={self.fishing_mode()} learned={learned}"
            f" cap={self._effective_stamina_max()}）"
        )
        self._log_event(f"[排期] {wait_desc} -> {when} 抛竿")
