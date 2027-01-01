"""抛收竿域：查询/抛竿/收竿/签到/升塘指令与每日任务。

自 fishing.py 拆出（2026-11-01 总分重构）。
"""

from __future__ import annotations

import time

from datetime import datetime

from .state import PHASE_COOLDOWN, PHASE_WAIT_BITE, new_account_state
from .modes import HARVEST_MIN_GAP


class CastingMixin:


    async def send_record_now(self, uin: str | None = None) -> bool:
        """手动给指定账号发一次「钓鱼记录」。"""
        target = str(uin or self._default_uin or "").strip()
        if not target:
            return False
        self._accounts.setdefault(target, new_account_state())
        token = self._UIN.set(target)
        try:
            ok = await self.cmd_record(reason="manual.record")
            self._log_event(f"[手动] {target} 查一次钓鱼记录 -> {'已发送' if ok else '未发出'}")
            return ok
        finally:
            self._UIN.reset(token)



    async def send_bag_now(self, uin: str | None = None) -> bool:
        """手动给指定账号发一次「背包」。"""
        target = str(uin or self._default_uin or "").strip()
        if not target:
            return False
        self._accounts.setdefault(target, new_account_state())
        token = self._UIN.set(target)
        try:
            ok = await self.cmd_bag(reason="manual.bag")
            self._log_event(f"[手动] {target} 查一次背包 -> {'已发送' if ok else '未发出'}")
            return ok
        finally:
            self._UIN.reset(token)



    async def _snapshot_query(self, kind, reason):
        state = self._state
        field = "record_ask_ts" if kind == "record" else "bag_asked_ts"
        now = time.time()
        uid = self._current_uin()
        jobs = self.__dict__.setdefault("_snapshot_jobs", {})
        check = getattr(self, "_wave_checks", {}).get(uid)
        if check and check["sent"] and not check["result"].done() and self._wave_current(check):
            # The bot does not include a request id. Do not mix two image replies.
            return False
        check = getattr(getattr(self, "_shop", None), "wait", None)
        if check and check["uid"] == uid and check["kind"] in ("bag", "coins"):
            return False
        if (uid in jobs or uid in getattr(self, "_processing_images", ())
                or uid in getattr(self, "_reading_snapshots", ())):
            return False
        if self._expect in ("record", "bag", "auto"):
            active = "bag_asked_ts" if self._expect == "bag" else "record_ask_ts"
            if now - float(state.get(active) or 0) < 300:
                state["queries_joined"] = int(state.get("queries_joined") or 0)+1
                return self._expect == kind
        jobs[uid] = kind
        counts = [int(state.get(k) or 0) for k in ("casts_since_refresh","rotate_harvests_since_record")]
        try:
            msg = "钓鱼记录" if kind == "record" else "背包"
            ok = await self._send(self.group_a, msg, with_at=True, reason=reason)
            if ok or (self.enabled and self.dry_run):
                state[field] = now
                scans = self.__dict__.setdefault("_bag_scans", {})
                scans.pop(uid, None)
                if kind == "record":
                    state["record_counts"] = [now, *counts]
                elif ok:
                    from .flow8.inventory import new_scan
                    scans[uid] = new_scan(now, self.group_a, self.game_bot, state.get("cycle"))
                self._expect = kind
                self._save_state()
            return ok
        finally:
            jobs.pop(uid, None)

    async def cmd_bag(self, reason: str = "query.bag") -> bool:
        return await self._snapshot_query("bag", reason)

    async def cmd_record(self, reason: str = "query.record") -> bool:
        return await self._snapshot_query("record", reason)

    async def cmd_signin(self, reason: str = "signin") -> bool:
        return await self._send(self.group_b, "签到", with_at=False, reason=reason)



    async def cmd_starhole_charm(self, target: str) -> bool:
        """星孔：在需要 @ 的群发送「@bot 护符 <参数>」切换阶段。"""
        target = "rotate" if target == "rotate" else "invert"
        text = self.starhole_charm_command(target)
        self._log_event(
            f"[星孔] 发送护符切 {target}：{text}",
            evt="starhole.charm.send",
            uin=str(self._UIN.get() or self._default_uin or ""),
            target=target,
            charm=text,
        )
        ok = await self._send(
            self.group_a,
            text,
            with_at=True,
            label=f"护符（切 {target}）",
            reason=f"starhole.charm.{target}",
        )
        if ok:
            self._state["starhole_charm_pending"] = None
            self._save_state()
        else:
            # 发送失败：保留 pending，由 tick 退避重试，避免本地/游戏阶段错位。
            # attempts 只累计「同一个目标阶段」的连续失败；目标变了就重新计数。
            prev = self._state.get("starhole_charm_pending")
            same_target = (
                isinstance(prev, dict)
                and str(prev.get("target") or "") == target
            )
            attempts = int(prev.get("attempts") or 0) + 1 if same_target else 1
            pending = {"target": target, "since": time.time(), "attempts": attempts}
            if same_target and prev.get("warned"):
                pending["warned"] = True
            self._state["starhole_charm_pending"] = pending
            self._save_state()
        return ok

    def _apply_starhole_phase(self, target: str) -> None:
        """护符发送成功后，才把本地阶段切到目标阶段。"""
        target = "rotate" if target == "rotate" else "invert"
        now = time.time()
        self._state["starhole_phase"] = target
        self._state["starhole_phase_ts"] = now
        self._state["phase"] = PHASE_COOLDOWN
        self._state["next_cast_at"] = now + self.cast_interval
        if target == "rotate":
            self._state["cast_pending"] = False
            self._state["harvest_ready_until"] = 0.0
        else:
            self._state["cast_pending"] = True
        self._save_state()

    def _starhole_charm_pending_target(self) -> str:
        pending = self._state.get("starhole_charm_pending")
        if not isinstance(pending, dict):
            return ""
        return str(pending.get("target") or "")

    async def starhole_to_rotate(self) -> bool:
        """星孔：体力耗尽后切到轮转；护符发送成功才改本地阶段。"""
        if self._starhole_charm_pending_target() == "rotate":
            return False
        ok = await self.cmd_starhole_charm("rotate")
        if ok:
            self._apply_starhole_phase("rotate")
        self._log_event(
            "[星孔] 体力耗尽，尝试护符切轮转",
            evt="starhole.switch",
            uin=str(self._UIN.get() or self._default_uin or ""),
            target="rotate",
            ok=ok,
        )
        return ok

    async def starhole_to_invert(self) -> bool:
        """星孔：体力达到阈值后切回倒转；护符发送成功才改本地阶段。"""
        if self._starhole_charm_pending_target() == "invert":
            return False
        ok = await self.cmd_starhole_charm("invert")
        if ok:
            self._apply_starhole_phase("invert")
        self._log_event(
            "[星孔] 体力达到阈值，尝试护符切倒转",
            evt="starhole.switch",
            uin=str(self._UIN.get() or self._default_uin or ""),
            target="invert",
            ok=ok,
        )
        return ok

    async def starhole_enter(self) -> bool:
        """进入星孔：强制从倒转开始，并发送倒转护符。"""
        self._state["starhole_phase"] = "invert"
        self._state["starhole_phase_ts"] = time.time()
        self._state["starhole_charm_pending"] = None
        self._state["phase"] = PHASE_COOLDOWN
        self._state["cast_pending"] = True
        self._state["next_cast_at"] = time.time() + self.cast_interval
        self._save_state()
        ok = await self.cmd_starhole_charm("invert")
        self._log_event(
            "[星孔] 进入模式，从倒转开始",
            evt="starhole.enter",
            uin=str(self._UIN.get() or self._default_uin or ""),
            ok=ok,
            target="invert",
        )
        return ok

    async def _retry_starhole_charm(self) -> bool:
        """护符发送失败后的退避重试；返回 True 表示本轮先别继续。

        这里**不能**在连续失败后永久放弃：协议端启动/重连的前几分钟发送必然
        失败，旧逻辑 3 次后就把 pending 永久留在状态里，星孔账号从此不再抛竿
        （日志表现为「护符连续 3 次发送失败，等人工确认」后彻底静默）。
        现在前 3 次每 60 秒重试，之后每 5 分钟重试，直到发送成功。
        """
        if self.fishing_mode() != "starhole":
            # 已经切离星孔：残留的 pending 不能再拦抛竿/继续发护符
            if self._state.get("starhole_charm_pending"):
                self._state["starhole_charm_pending"] = None
                self._save_state()
            return False
        pending = self._state.get("starhole_charm_pending")
        if not isinstance(pending, dict):
            return False
        since = float(pending.get("since") or 0)
        attempts = int(pending.get("attempts") or 0)
        # 前 3 次 60s，之后 5 分钟；since 在每次失败时刷新
        interval = 60.0 if attempts < 3 else 300.0
        if time.time() - since < interval:
            return True
        if attempts >= 3 and not pending.get("warned"):
            pending["warned"] = True
            self._state["starhole_charm_pending"] = pending
            self._save_state()
            self._log_event(
                "[星孔] 护符连续 3 次发送失败，改为每 5 分钟重试（不会放弃）",
                evt="starhole.charm_failed",
                uin=str(self._UIN.get() or self._default_uin or ""),
                target=pending.get("target"),
            )
        target = str(pending.get("target") or "invert")
        ok = await self.cmd_starhole_charm(target)
        if ok:
            self._apply_starhole_phase(target)
        return True

    def _maybe_starhole_back(self) -> bool:
        """星孔轮转阶段：体力达到阈值就请求切回倒转。"""
        if self.fishing_mode() != "starhole" or self.starhole_phase() != "rotate":
            return False
        if self._state.get("starhole_charm_pending"):
            return False
        stamina = self._estimated_stamina()
        if stamina is None or stamina < self.starhole_return_stamina():
            return False
        self._log_event(
            f"[星孔] 体力 {stamina:.0f} ≥ {self.starhole_return_stamina()}，准备切回倒转",
            evt="starhole.ready",
            uin=str(self._UIN.get() or self._default_uin or ""),
            target="invert",
            stamina=stamina,
        )
        return True

    def _deduct_blasphemy_cost(self) -> None:
        """渎神发出去后立刻本地扣业力（600 / 有减耗 300），记录回来再校正。"""
        karma = self._state.get("karma")
        if karma is None:
            return
        cost = self.blasphemy_cost
        try:
            new = max(0, int(karma) - cost)
        except (TypeError, ValueError):
            return
        self._state["karma"] = new
        self._state["karma_changed_ts"] = time.time()
        self._save_state()
        self._log_event(
            f"[渎神] 业力 -{cost} -> {new}（本地预扣，记录回来再校正）",
            evt="blasphemy", cost=cost, karma=new,
        )

    def _record_sent_cast(self, mode, action, command, harvest):
        """手动和自动抛竿共用计数、等待咬钩及自动收竿后的排期。"""
        # 不在这里按“每竿成本”扣体力：抛竿有随机事件，真实体力以游戏回执为准。
        # 一直抛到游戏回“体力不足”，再由 _handle_shortage 查记录/背包/用道具。
        self._state["casts"] = self._state.get("casts", 0) + 1
        self._state["casts_since_refresh"] = int(
            self._state.get("casts_since_refresh") or 0
        ) + 1
        self._state["cast_pending"] = False
        self._state["paused_logged"] = False
        self._item_hook("twin_counted")
        if harvest:
            self._state["phase"] = PHASE_COOLDOWN
            self._save_state()
            if action == "weave":
                self._log_event(
                    "[编织] 丰收编织已抛出，转入普通抛竿消耗体力；"
                    "体力/药耗尽后按双生CD与恢复时间排下一次编织"
                )
            elif self.fishing_mode() == "rotate" or (
                self.fishing_mode() == "starhole" and self.starhole_phase() == "rotate"
            ):
                cd = max(0, float(self._state.get("harvest_ready_until") or 0) - time.time())
                self._log_event(f"[轮转] 丰收已抛出，预计 CD {cd:.1f}s")
            else:
                # 自定义按时间发用专属间隔
                if mode == "custom" and not self.custom_trigger_stamina():
                    wait = self.custom_interval_seconds()
                else:
                    wait = self.cast_interval
                self._state["next_cast_at"] = time.time() + wait
                self._save_state()
                self._log_event(
                    f"[自定义] 已发送：{command[:40]}，{int(wait)}s 后继续"
                )
            return
        self._state["phase"] = PHASE_WAIT_BITE
        self._state["at_count"] = int(bool((self._state.get("item_cast_pending") or {}).get("confirmed")))
        self._state["last_at_fp"] = ""
        # cmd_cast already recorded the send time. Preserve early acknowledgements.
        self._save_state()

    @staticmethod
    def _console_cast(reason, text):
        return (text.startswith("抛竿") and reason in (
            "cast.manual.webui.cast", "cast.manual.console.cast", "manual.webui.send_message"
        ))

    async def cmd_cast(self, reason: str = "cast", action: str | None = None) -> bool:
        """发送抛竿；编织按内部阶段发编织/普通竿，丰收变体成功后落 CD 排期。"""
        act = action or self.cast_action()
        return await self._dispatch_cast(self.cast_command(act), act, "cast." + reason)

    async def _dispatch_cast(self, cmd, act, caller, with_at=False):
        updater = getattr(self, "cloud_updater", None)
        manual = self._console_cast(caller, cmd)
        reason = caller.removeprefix("cast.")
        if (self._state.get("pause_after_reel") or self._pending_charm() or (updater and updater.draining)
                or self._current_uin() in self._receipts
                or (self._shade_hold_active() if manual else self._pause_reason())):
            return False
        mode = self.fishing_mode()
        if self._current_uin() in self._using or await self._send_rare_effect_cleanse():
            return False
        if "渎神" in cmd and not self._can_pay_blasphemy():
            cmd = cmd.replace("渎神", "").strip()
            if not cmd:
                return False
        if not manual and self._state.get("better_wangji_pending"):
            use = getattr(self._item_extension(), "wangji_use", None)
            if not use or not await use(self, cmd, reason):
                return False
        # 控制台只发当前模式指令，不能借手动操作提前消耗忘机或执行双生补发。
        followup = None
        if not manual:
            cmd, followup = self._item_hook("twin_before", cmd, act, reason, default=(cmd, None))
        if not cmd:
            return False
        kind = self.effective_mode()
        if kind == "weave" and act != "weave":
            kind = "plain"
        instant = kind in ("rotate", "weave") or (kind == "custom" and "丰收" in cmd)
        snapshot = self._cooldown_snapshot()
        base = (self.rotate_cd_seconds() if kind == "rotate" else
                self.weave_cd_fallback_seconds() if kind == "weave" else 0)
        duration = self._effective_cooldown_seconds(base, snapshot)
        if kind == "rotate":
            duration = max(duration, HARVEST_MIN_GAP)
        ticket = dict(ts=time.time(), action=act, group=self.group_b, bag=self._state.get("last_bag_ts"),
                      kind=kind, instant=instant, cd=snapshot, duration=duration)
        previous = self._state.get("item_cast_pending")
        shortage = self._state.get("last_shortage_ts")
        if manual and mode == "invert":
            ticket["manual_invert"] = True
            ticket["shortage_before"] = shortage
        if not self.dry_run:
            self._state["item_cast_pending"] = ticket
        ok = False
        try:
            ok = await self._send(self.group_b, cmd, with_at=with_at, reason=caller)
        except BaseException:
            self._item_hook("twin_sent", followup, False)
            raise
        finally:
            if not ok and self._state.get("item_cast_pending") is ticket:
                if manual and previous:
                    self._state["item_cast_pending"] = previous
                else:
                    self._state.pop("item_cast_pending", None)
        if ticket.get("rejected"):
            self._item_hook("twin_sent", followup, False)
            return False
        if ok:
            ticket["sent"] = time.time()
            # 记下这一竿发在哪个群/什么时间：献祭提示偶尔只 @ 占位号（@227），
            # 采集层要靠「刚在哪个群抛过竿」反推是哪个本地号。
            # 轮转/星孔轮转的丰收竿以前不写 last_cast_ts，导致火精灵无法按
            # 最近抛竿认号；这里统一写，普通竿后续仍会再更新。
            self._state["last_cast_group"] = str(self.group_b or "")
            # 协议发送可能晚于机器人回执返回，不要抹掉已收到的开竿提示。
            self._state["last_cast_ts"] = ticket["ts"] if ticket.get("confirmed") else ticket["sent"]
            if self._state.get("item_cast_pending") is ticket and not ticket.get("confirmed"):
                self._state["cast_started_ts"] = 0.0
            # 渎神是一次性技能：发出去就本地扣业力，别等下一张记录回来才扣，
            # 否则 5 秒一竿会连续超扣。下一张钓鱼记录仍以游戏值为准校正。
            if "渎神" in cmd:
                self._deduct_blasphemy_cost()
        # 星孔：按当前阶段决定 CD/等咬钩行为；不是整个模式都进 CD
        if mode == "starhole":
            mode = self.starhole_phase()
        if ok and mode == "weave" and act == "weave":
            now = time.time()
            self._state["last_harvest_send_ts"] = now
            self._state["weave_last_cast_ts"] = ticket.get("settled", now)
            self._state["weave_fallback_cd"] = duration if not ticket.get("calibrated") else 0
            self._state["weave_phase"] = "drain"
            self._state["next_weave_at"] = 0.0
            self._state["last_cast_kind"] = "weave"
            self._state["phase"] = PHASE_COOLDOWN
            self._state["next_cast_at"] = now + self.cast_interval
            # 编织后自动查背包：拿丰收/编织/双生 CD，再进入普通竿消耗
            self._state["harvest_bag_pending"] = True
            self._state["harvest_bag_ts"] = now
            self._save_state()
        elif ok and mode == "rotate":
            now = time.time()
            self._state["rotate_harvests_since_record"] = int(
                self._state.get("rotate_harvests_since_record") or 0
            ) + 1
            self._state["last_harvest_send_ts"] = now
            # 丰收自动收竿。无归属图片不能作为回执，先用一次快照预排。
            if not ticket.get("calibrated"):
                ready = ticket.get("settled", now) + duration
                self._state["harvest_ready_until"] = ready
                self._state["next_cast_at"] = ready
            self._state["phase"] = PHASE_COOLDOWN
            # 轮转只按指定次数刷新，0 使用普通周期。
            self._state["harvest_bag_pending"] = False
            self._save_state()
        if (ok and manual and self._state.get("last_shortage_ts") == shortage
                and (self._state.get("item_cast_pending") is ticket or ticket.get("settled") and instant)):
            self._state["last_cast_kind"] = act or mode
            harvest = mode == "rotate" or act == "weave" or (mode == "custom" and not self.custom_wait_bite())
            self._record_sent_cast(mode, act, cmd, harvest)
        self._item_hook("twin_sent", followup, ok)
        return ok



    async def cmd_reel(self, reason: str = "reel") -> bool:
        """收竿：可按账号开关把指令替换为词库/随机词。

        发送成功才记 last_reel_*：献祭提示的昵称归属要用「最近一次真收竿」，
        失败/被幽影 hold 拦住/dry_run 都不算收过。
        """
        from .reel_words import pick_reel_word

        if reason in {"auto.timeout","auto.cast_ack","auto.shortage_clean"} and self._current_uin() in self._reeling:
            self._event("debug", "收竿正在处理")
            return False
        word = pick_reel_word(self)
        text = word if word else "收竿"
        uid = self._current_uin()
        ticket = self._state.get("item_cast_pending")
        if (ticket and "cd" in ticket and not ticket["instant"] and not self.dry_run
                and ticket["group"] == self.group_b and 0 <= time.time()-ticket["ts"] <= 420
                and reason not in ("auto.shortage_clean", "auto.cast_ack")):
            ticket["reel"] = time.time()
        else:
            ticket = None
        self._reeling.add(uid)
        ok = False
        try:
            ok = await self._send(self.group_b, text, with_at=False, reason="reel." + reason)
        finally:
            self._reeling.discard(uid)
            if ticket and not ok:
                ticket.pop("reel", None)
        if not ok and reason in {"auto.cast_ack", "auto.timeout"}:
            self._state["reel_retry_at"] = time.time() + max(3, min(15, self._state.get("reply_seconds", 0)))
        if ok:
            self._state.pop("reel_retry_at", None)
            now = time.time()
            sent = self._state.get("last_cast_ts") or 0
            seconds = round(now-sent, 1) if sent else 0
            if reason == "auto.bite" and 0 < seconds <= 360:
                history = self._state.setdefault("bite_samples", [])
                history.append(seconds)
                del history[:-12]
            self._event("run", "咬钩收竿" if reason == "auto.bite" else
                        "体力不足清线" if reason == "auto.shortage_clean" else "其他收竿",
                        cycle=self._state.get("cycle", 0), seconds=seconds)
            self._state["last_reel_ts"] = now
            if ticket and (reason in ("auto.bite", "auto.bite_recover") or
                           (ticket.get("confirmed") and reason != "auto.timeout")):
                # 鱼获常为无 @ 图片。仅用本号已确认的咬钩/开竿与成功发送记录。
                self._finish_cast_cd(ticket, now, "收竿发送成功")
            self._state["last_reel_group"] = str(self.group_b or "")
            if self.forward_rare_catch_images and not self.dry_run:
                uin = self._current_uin()
                # 体力不足清理、超时和回执兜底不能截断已有收竿窗口。
                fallback = reason in {"auto.shortage_clean", "auto.cast_ack", "auto.timeout", "auto.bite_recover"}
                if not fallback or uin not in self._rare_images:
                    self._state["rare_window_start"] = now
                    self._drop_window(uin)
                    self._rare_images[uin] = {}
                else:
                    self._log_event(f"[出红] {reason} 保留原收竿窗口，图片={len(self._rare_images[uin])}")
            self._save_state()
        return ok



    def pond_upgrade_enabled(self) -> bool:
        return bool(self._acc_get("pond_upgrade_enable", self._get("pond_upgrade_enable", False)))



    def pond_upgrade_amount(self) -> int:
        try:
            value = int(self._acc_get(
                "pond_upgrade_amount", self._get("pond_upgrade_amount", 2000)
            ))
        except (TypeError, ValueError):
            return 2000
        return value if value > 0 else 2000



    def _pond_upgrade_due(self, today: str | None = None) -> bool:
        """今天还没发过「升级鱼塘」就返回 True。"""
        target = self._state.get("pond_upgrade_group")
        if target:
            host = getattr(self,"plugins",None)
            if (target == self.group_b and host and getattr(host,"pond_enabled",lambda:False)()
                    and host.inherited_b(self._current_uin())):
                return True
            self._state.pop("pond_upgrade_group",None)
        if not self.pond_upgrade_enabled():
            return False
        today = today or datetime.now().strftime("%Y-%m-%d")
        return str(self._state.get("pond_upgrade_date") or "") != today



    async def cmd_pond_upgrade(self, reason: str = "pond") -> bool:
        """在不需 @ 的群发「升级鱼塘 数值」。"""
        amount = self.pond_upgrade_amount()
        return await self._send(
            self.group_b,
            f"升级鱼塘 {amount}",
            with_at=False,
            label=f"升级鱼塘 {amount}",
            reason=reason,
        )



    async def _maybe_upgrade_pond(self) -> bool:
        """每天第一次抛竿前发一次；发出后等游戏确认再抛竿。

        返回 True 表示本轮已发出升塘指令，调用方必须 return，不能接着抛竿。
        """
        today = datetime.now().strftime("%Y-%m-%d")
        if not self._pond_upgrade_due(today):
            return False
        ok = await self.cmd_pond_upgrade()
        if ok:
            self._state.pop("pond_upgrade_group",None)
            self._state["pond_upgrade_date"] = today
            self._state["pond_upgrade_pending"] = True
            self._state["pond_upgrade_sent_ts"] = time.time()
            # 等确认最多 15 秒；确认到达后 messages 会清 pending 并收紧排期
            self._state["next_cast_at"] = time.time() + 15
            self._state["cast_pending"] = True
            self._save_state()
            self._log_event(
                f"[鱼塘] 今日升级已发送：升级鱼塘 {self.pond_upgrade_amount()}，等游戏确认",
                evt="pond.sent",
                uin=str(self._UIN.get() or self._default_uin or ""),
                gid=self.group_b,
                amount=self.pond_upgrade_amount(),
            )
        else:
            # 没发送成功就不记日期，下轮继续重试
            self._log_event("[鱼塘] 今日升级发送失败，下轮重试")
        return ok

    def _pond_pending_expired(self) -> bool:
        """升塘确认等待是否超时；超时就清 pending，允许继续抛竿。"""
        if not self._state.get("pond_upgrade_pending"):
            return False
        sent = float(self._state.get("pond_upgrade_sent_ts") or 0)
        if sent and time.time() - sent >= 15:
            self._state["pond_upgrade_pending"] = False
            self._state["next_cast_at"] = time.time() + self.cast_interval
            self._state["cast_pending"] = True
            self._save_state()
            self._log_event(
                "[鱼塘] 等确认超时 15s，继续抛竿",
                evt="pond.timeout",
                uin=str(self._UIN.get() or self._default_uin or ""),
            )
            return True
        return bool(self._state.get("pond_upgrade_pending"))
