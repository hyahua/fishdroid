"""调度域：主循环、账号轮询、看门狗、启动基线。

自 fishing.py 拆出（2026-11-01 总分重构）。
"""

from __future__ import annotations

import asyncio
import hashlib
import re
import time

from collections import deque
from datetime import datetime, timedelta

from .config import PLUGIN_NAME
from .logutil import diag, logger
from .modes import HARVEST_MIN_GAP
from .state import PHASE_COOLDOWN, PHASE_IDLE, PHASE_WAIT_BITE


BITE_TIMEOUT_SECONDS = 300
# 抛竿发出后，游戏通常 1-3 秒内回「开始抛竿」。弱服务器/协议端偶发丢回执，
# 不能因此干等 300 秒；120 秒没有回执就补收竿并重试。
CAST_ACK_TIMEOUT_SECONDS = 120

class LoopMixin:


    def _init_fishing(self) -> None:
        self._event_claims: dict[str, float] = {}  # 进程级逻辑消息 claim（跨 hub）
        self._group_rosters: dict[str, dict[str, str]] = {}  # gid -> {name: uin}
        self._roster_ts: dict[str, float] = {}
        self._roster_try_ts: dict[str, float] = {}
        self._roster_loading: set[str] = set()
        self._offering_seen: dict[str, float] = {}  # 献祭观察去重（跨账号）
        # 献祭提示刚出现/刚上供时，主群短暂禁止抛竿，避免抛竿抢在结算前
        # 被游戏当成新的动作。key=群号，value=解禁时间。
        self._offering_holds: dict[str, float] = {}
        self._stats_days = {}
        self._stats_queue: list[tuple[str, str]] = []  # (uin, group) 待发统计
        self._profit_queue: list[dict] = []  # /收益 待发查询
        self._profit_seen: dict[str, float] = {}  # /收益 消息去重
        self._profit_flushing = False
        self._offering_book_obj = None
        self._seed_group_cache: set[str] | None = None  # 历史记录里的钓鱼群
        self._raw_messages = deque(maxlen=100)  # 最近原始消息（导出排查用）
        self._task: asyncio.Task | None = None
        self._stagger_cursor = 0
        self._stagger_notice = False

    # -------------------------------------------------- 逻辑消息去重

    @staticmethod
    def _normalize_event_text(event, text: str = "") -> str:
        """把同一条群消息在不同协议实例里的不同形态收敛成同一个文本。

        不同号收到的同一句可能是：
          · At 组件 + 正文（被 @ 的那个号）
          · 纯文本「@昵称 正文」（其他号）
          · markdown/CQ @、零宽空格、全角空格
        这里去掉 At/Reply 与开头所有 @名字，压缩空白；空文本用原始段类型兜底。
        """
        parts: list[str] = []
        try:
            for comp in event.get_messages():
                name = type(comp).__name__.lower()
                if name in ("at", "reply"):
                    continue
                if name == "plain":
                    parts.append(str(getattr(comp, "text", "") or ""))
                elif name == "image":
                    parts.append("[图片]")
                elif name == "file":
                    parts.append("[文件]")
        except Exception:  # noqa: BLE001
            parts = []
        value = "".join(parts) if parts else str(text or "")
        value = value.replace("\u200b", "")
        value = re.sub(r"\[CQ:at,[^\]]*\]", " ", value)
        value = re.sub(r"<at[^>]*>.*?</at>", " ", value, flags=re.I | re.S)
        # markdown @：[@名字](...at_tinyid=QQ / uin=QQ / qq=QQ...) / [At:QQ] / [@QQ]
        value = re.sub(r"\[[^\]]*\]\([^)]*(?:at_tinyid|uin|qq)=\d+[^)]*\)", " ", value)
        value = re.sub(r"\[At:\d+\]|\[@\d+\]|<@!?\d+>", " ", value, flags=re.I)
        value = re.sub(r"^\s*(?:[@＠]\S+\s*)+", "", value)
        value = re.sub(r"\s+", " ", value).strip()
        if value:
            return value
        raw = str(getattr(getattr(event, "message_obj", None), "raw_message", "") or text or "")
        raw = raw.replace("\u200b", "")
        raw = re.sub(r"\[CQ:at,[^\]]*\]", " ", raw)
        raw = re.sub(r"\[[^\]]*\]\([^)]*(?:at_tinyid|uin|qq)=\d+[^)]*\)", " ", raw)
        raw = re.sub(r"\[At:\d+\]|\[@\d+\]|<@!?\d+>", " ", raw, flags=re.I)
        raw = re.sub(r"^\s*(?:[@＠]\S+\s*)+", "", raw)
        return re.sub(r"\s+", " ", raw).strip()

    def _event_fingerprint(self, event, text: str = "", target: str = "") -> str:
        """逻辑消息指纹：群 + 发送者 + 目标号 + 归一化文本。

        刻意不包含 message_id：实测每个协议实例给同一条群消息分配的 id 不同，
        也不包含接收账号，这样 10 个 hub 的副本才能命中同一个 claim。
        """
        group = str(getattr(event, "group_id", "") or "")
        sender = str(getattr(event, "sender_id", "") or "")
        norm = self._normalize_event_text(event, text)
        digest = hashlib.sha1(norm.encode("utf-8", "replace")).hexdigest()[:16]
        return f"{group}:{sender}:{str(target or '')}:{digest}"

    def _claim_event(self, key: str, ttl: float = 5.0,
                     self_id: str = "", mid: str = "") -> bool:
        """同一条逻辑消息只允许一个副本继续；True=第一个。

        key 不含 message_id（各实例不同）和接收账号。为了不误伤同一个号
        连续发的两条相同文本，额外记 self_id + mid：
          · 不同 self_id 的相同 key → 同一条群消息的副本，丢弃
          · 同一个 self_id 且 mid 不同 → 是这个号自己的新消息，放行
          · mid 缺失或相同 → 重复投递，丢弃
        """
        claims = getattr(self, "_event_claims", None)
        if not isinstance(claims, dict):
            claims = {}
            self._event_claims = claims
        now = time.time()
        if now >= getattr(self, "_claims_cleanup", 0):
            self._claims_cleanup = now + 2
            for old_key, row in list(claims.items()):
                expires = float(row.get("expires") or 0) if isinstance(row, dict) else float(row or 0)
                if expires <= now:
                    claims.pop(old_key, None)
        prev = claims.get(key)
        if isinstance(prev, dict) and float(prev.get("expires") or 0) > now:
            same_account = (
                bool(self_id) and bool(prev.get("self_id"))
                and str(self_id) == str(prev.get("self_id"))
            )
            different_mid = (
                bool(mid) and bool(prev.get("mid"))
                and str(mid) != str(prev.get("mid"))
            )
            if same_account and different_mid:
                prev["mid"] = str(mid)
                prev["expires"] = now + max(0.1, float(ttl or 5.0))
                return True
            return False
        claims[key] = {
            "expires": now + max(0.1, float(ttl or 5.0)),
            "self_id": str(self_id or ""),
            "mid": str(mid or ""),
        }
        if len(claims) > 2000:
            # 极端情况下别无限涨：保留最近 1000 条
            for old_key, _ in list(claims.items())[:1000]:
                claims.pop(old_key, None)
        return True



    def _ensure_loop(self) -> None:
        """保证调度循环活着。任务被误杀时都能自己拉起来。"""
        task = self._task
        alive = (
            task is not None
            and not task.done()
            and not task.cancelled()
            and not getattr(task, "cancelling", lambda: False)()
        )
        if alive:
            return
        try:
            self._task = asyncio.create_task(self._loop(), name="fishing_auto_loop")
            logger.info(
                f"[{PLUGIN_NAME}] 调度循环已启动（干跑={self.dry_run}）"
            )
        except RuntimeError as e:  # 没有事件循环（极少见）
            logger.error(f"[{PLUGIN_NAME}] 调度循环启动失败: {e}")



    async def _loop(self):
        """调度主循环。任何非取消异常都在内部消化后继续，绝不静默退出。"""
        self._UIN.set(None)  # 不继承创建任务时那条消息的账号
        while True:
            try:
                await asyncio.sleep(5)
                try:
                    self._roll_daily_stats()
                except Exception as e:  # noqa: BLE001
                    logger.warning(f"[{PLUGIN_NAME}] 每日统计归档失败: {type(e).__name__}: {e}")
                try:
                    await self._tick()
                except Exception as e:  # noqa: BLE001
                    logger.exception(f"[{PLUGIN_NAME}] tick 异常: {type(e).__name__}: {e}")
                self._flush_state()
                book = self._offering_book_obj
                if book is not None:
                    try:
                        book.tick()
                    except Exception:  # noqa: BLE001
                        pass
                try:
                    from .storage_maintenance import maybe_cleanup

                    await maybe_cleanup(self)
                except Exception as e:  # noqa: BLE001
                    logger.warning(f"[{PLUGIN_NAME}] 存储清理失败: {type(e).__name__}: {e}")
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                logger.exception(f"[{PLUGIN_NAME}] 调度循环异常，5s 后继续: {type(e).__name__}: {e}")
                await asyncio.sleep(5)



    async def _retry_pending_queries(self) -> None:
        """bootstrap/记录/背包发送失败后的 60s 重试（成功清键，失败再 +60s）。

        刷新链激活时由链自己的阶段机重试，避免同一 tick 两条查询互踩。
        """
        if self._state.get("refresh_stage") or self._expect:
            return
        for key, sender in (("bag_retry_at", self.cmd_bag),
                            ("record_retry_at", self.cmd_record)):
            retry_at = float(self._state.get(key) or 0)
            if not retry_at or time.time() < retry_at:
                continue
            self._state[key] = 0
            self._save_state()
            if await sender():
                self._state.pop(key+"_failures", None)
                self._log_event(f"[重试] {key.removesuffix('_retry_at')} 查询已补发")
            else:
                count = min(5, self._state.get(key+"_failures", 0)+1)
                delay = min(900, 60*2**(count-1))
                self._state.update({key:time.time()+delay, key+"_failures":count})
                self._save_state()
                self._log_event(f"[重试] {key.removesuffix('_retry_at')} 查询仍失败，{delay}s 后再试")

    def _stagger_window(self, uins: list[str]) -> list[str]:
        """按 stagger_accounts_per_tick 取本轮账号窗口。

        0 或账号数不足时保持原来全量遍历；开启后每轮只处理 N 个账号，
        窗口向后滚动，避免多账号同时 OCR/发送。
        """
        try:
            per_tick = int(self._get("stagger_accounts_per_tick", 0) or 0)
        except (TypeError, ValueError):
            per_tick = 0
        if per_tick <= 0 or len(uins) <= per_tick:
            return list(uins)
        n = min(per_tick, len(uins))
        start = int(getattr(self, "_stagger_cursor", 0) or 0) % len(uins)
        picked = [uins[(start + i) % len(uins)] for i in range(n)]
        self._stagger_cursor = (start + n) % len(uins)
        if not getattr(self, "_stagger_notice", False):
            self._stagger_notice = True
            logger.info(
                f"[{PLUGIN_NAME}] 账号错峰：每 5 秒处理 {n}/{len(uins)} 个账号"
            )
        return picked

    async def _tick(self):
        """遍历账号各跑一次；每个账号用独立的 contextvar 隔离状态。"""
        self._expire_shade_holds()
        # /收益 是查询指令，放在 enabled 早退之前：总开关关闭时也能回复管理员。
        if self._profit_queue and not self._profit_flushing:
            self._background(self._flush_profit())
        uins = self._all_uins()
        window = self._stagger_window(uins)
        # 等咬钩账号每 tick 都做廉价检查，不能被错峰窗口拖到 35-50 秒后。
        # 重活（刷新链/道具/抛竿）仍然只对窗口内的账号执行。
        urgent = [
            uin for uin in uins
            if uin not in window
            and str((self._accounts.get(uin) or {}).get("phase") or "") == PHASE_WAIT_BITE
        ]
        for uid, job in list(self._tick_jobs.items()):
            if job.done():
                del self._tick_jobs[uid]
        # 只推进正在等待发送的查询，不提前执行窗口外账号的普通决策。
        for uid in uins:
            st = self._accounts.get(uid) or {}
            if (uid not in window and uid not in urgent and uid not in self._tick_jobs
                    and st.get("refresh_stage") and not st.get("expect")):
                self._tick_jobs[uid] = self._background(self._account_tick(uid, refresh_only=True))
        for uid in urgent + window:
            if uid not in self._tick_jobs:
                self._tick_jobs[uid] = self._background(self._account_tick(uid))
        await asyncio.sleep(0)
        if time.monotonic() >= self._last_cleanup:
            self._last_cleanup = time.monotonic() + 60
            from . import ocr
            ocr.release_idle()
            self._prune_rare()
        self._warn_hubs_down()



    def _warn_hubs_down(self) -> None:
        """协议端持续无连接 >10 分钟时周期性警告（断线往往是 协议端掉了）。"""
        now = time.time()
        for hub in self.hubs.values():
            if hub._connections:
                hub.down_since = 0.0
                hub.down_warn_ts = 0.0
                continue
            down_since = float(getattr(hub, "down_since", 0) or 0) or now
            hub.down_since = down_since
            if now - down_since > 600 and now - float(getattr(hub, "down_warn_ts", 0) or 0) > 600:
                hub.down_warn_ts = now
                logger.warning(
                    f"[onebot] uin={hub.uin or 'bootstrap'} 无连接已 {int(now - down_since)}s，"
                    f"检查协议端是否在运行并已登录"
                )



    def _roll_daily_stats(self) -> None:
        """跨天时归档前一天，并用最后已知记录建立新一天基线。"""
        from .daily_stats import get_daily_stats

        stats = get_daily_stats()
        now = time.time()
        for uin in self._all_uins():
            token = self._UIN.set(uin)
            try:
                if stats.roll_day(uin, self._state, now):
                    self._save_state()
            finally:
                self._UIN.reset(token)


    async def _handle_cast_ack_timeout(self, waited: float) -> bool:
        """抛竿后迟迟没有「开始抛竿」回执：补一竿收竿，然后短延迟重抛。

        弱服务器/协议端可能丢掉这条回执。此时游戏里可能已经有一竿，也可能
        根本没收到；先收竿清理，再重抛，比干等 300 秒更安全。不扣 casts。
        """
        uin = str(self._UIN.get() or "-")
        hub = self.hubs.get(str(self._UIN.get() or ""))
        try:
            hub_connected = bool(hub and hub.status().get("connected"))
        except Exception:  # noqa: BLE001
            hub_connected = False
        try:
            fail_count = int(self._state.get("cast_ack_fail_count") or 0) + 1
        except (TypeError, ValueError):
            fail_count = 1
        self._state["cast_ack_fail_count"] = fail_count
        self._log_event(
            f"[回执] 抛竿 {int(waited)}s 没有开始抛竿回执，补收竿重试（第 {fail_count} 次）",
            evt="cast.ack_timeout",
            uin=uin,
            gid=self.group_b,
            waited=round(waited, 1),
            hub_connected=hub_connected,
            fail_count=fail_count,
            last_cast_ts=self._state.get("last_cast_ts"),
        )
        ok = await self.cmd_reel(reason="auto.cast_ack")
        if not ok:
            self._log_event("[回执] 补收竿失败，保持等咬钩，下一轮再试")
            return False
        now = time.time()
        if fail_count >= 2:
            # 连续两次没有回执，继续“收竿→5 秒重抛”只会和游戏状态互相打架。
            # 停 5 分钟，让迟到的开始/咬钩/体力不足提示先把状态校正过来。
            backoff = now + 300
            self._state["phase"] = PHASE_COOLDOWN
            self._state["cast_pending"] = False
            self._state["next_cast_at"] = backoff
            self._state["cast_ack_backoff_until"] = backoff
            self._save_state()
            self._log_event(
                f"[回执] 连续 {fail_count} 次无回执，暂停自动抛竿 5 分钟",
                evt="cast.ack_backoff",
                uin=uin,
                gid=self.group_b,
                fail_count=fail_count,
                until=backoff,
            )
            return True
        self._state["phase"] = PHASE_COOLDOWN
        self._state["cast_pending"] = True
        self._state["next_cast_at"] = now + 5
        self._save_state()
        self._log_event("[回执] 已补收竿，5s 后重抛")
        return True

    async def _handle_bite_timeout(self, waited: float) -> bool:
        """等咬钩超时：先补一竿收竿，再排下一次抛竿。

        游戏里鱼线还在水里时，直接发第二竿通常会被忽略或判无效；
        先收竿把线收回来，才是「重抛」的正确前置。
        """
        self._log_event(f"[超时] 等了 {int(waited)}s 没等到咬钩，先收竿再重抛")
        ok = await self.cmd_reel(reason="auto.timeout")
        if not ok:
            # 发送失败就保持等咬钩，下一轮再补收竿；别假装已经收过
            self._log_event("[超时] 收竿发送失败，保持等咬钩，下一轮再试")
            return False
        self._state["phase"] = PHASE_COOLDOWN
        self._state["cast_pending"] = True
        self._state["next_cast_at"] = time.time() + self.cast_interval
        self._state["casts"] = max(0, self._state.get("casts", 1) - 1)
        self._save_state()
        self._log_event(
            f"[超时] 已补收竿，{int(self.cast_interval)}s 后重抛",
            evt="cast.timeout_reel",
            uin=str(self._UIN.get() or "-"),
        )
        return True


    async def _tick_one(self):
        if not self.enabled:
            return  # 总开关关闭时完全不动作（连干跑日志都不产生）
        # 跳过幽影只暂停命中 hold 的群；群 B 是主要钓鱼群，群 B 被 hold 时
        # 整个账号 tick 先停。群 A 被 hold 时仍允许群 B 继续抛竿/收竿。
        if self._shade_hold_active(group_id=self.group_b):
            now = time.time()
            last = float(self._state.get("hold_heartbeat_ts") or 0)
            if now - last >= 60:
                hold = self._shade_hold_snapshot() or {}
                self._state["hold_heartbeat_ts"] = now
                self._save_state()
                diag(
                    "hold.heartbeat",
                    "DEBUG",
                    uin=str(self._UIN.get() or "-"),
                    gid=hold.get("group"),
                    until=hold.get("until"),
                    remaining=round(float(hold.get("until") or now) - now, 1),
                )
            return
        # 献祭提示/上供后的短暂 hold：只挡抛竿，不挡收竿和咬钩。
        # 主群 A/B 刚出献祭提示时，抛竿可能抢在结算前发出，被游戏当成
        # 下一次动作；这里按群暂停 10 秒，等游戏结算完再继续。
        for hold_gid in (() if self._state.get("phase") == PHASE_WAIT_BITE else (self.group_a, self.group_b)):
            if self._offering_hold_active(hold_gid):
                diag(
                    "offer.hold_wait",
                    "DEBUG",
                    uin=str(self._UIN.get() or "-"),
                    gid=hold_gid,
                    remaining=round(
                        float(self._offering_holds.get(hold_gid) or 0) - time.time(),
                        1,
                    ),
                )
                return
        backoff_until = float(self._state.get("cast_ack_backoff_until") or 0)
        if backoff_until:
            now_ts = time.time()
            if now_ts < backoff_until:
                if self._state.get("phase") == PHASE_WAIT_BITE:
                    self._state["phase"] = PHASE_COOLDOWN
                    self._state["cast_pending"] = False
                    self._save_state()
                last = float(self._state.get("ack_backoff_heartbeat_ts") or 0)
                if now_ts - last >= 60:
                    self._state["ack_backoff_heartbeat_ts"] = now_ts
                    self._save_state()
                    diag(
                        "cast.ack_backoff_wait",
                        "DEBUG",
                        uin=str(self._UIN.get() or "-"),
                        remaining=round(backoff_until - now_ts, 1),
                    )
                return
            self._state["cast_ack_backoff_until"] = 0
            self._save_state()
        now = datetime.now()

        # 0) _expect 防卡死：等背包/记录回执超过 300s 就清槽。否则背包图丢失会让
        #    _expect 永远占位，抛竿回执里的「当前体力：X/Y」不再更新基线（体力越估越歪）。
        exp = self._expect
        if exp:
            asked_key = "bag_asked_ts" if exp == "bag" else "record_ask_ts"
            asked = float(self._state.get(asked_key) or 0)
            if asked and time.time() - asked > 300:
                self._log_event(
                    f"[兜底] 等了 300s 没等到{'背包' if exp == 'bag' else '记录'}回执，清掉等待槽"
                )
                self._expect = None

        # 等咬钩是最高优先级：回执丢失/超时不能被签到、统计、丢弃、刷新链
        # 的 return 拖后。弱服务器上开始抛竿回执偶发丢失，120 秒没有回执就
        # 补收竿重试，而不是干等 300 秒。
        if self._state.get("phase") == PHASE_WAIT_BITE:
            now_ts = time.time()
            last_cast = float(self._state.get("last_cast_ts") or 0)
            waited = now_ts - last_cast if last_cast else 0.0
            ack_ts = float(self._state.get("cast_started_ts") or 0)
            if not last_cast or last_cast > now_ts+5:
                self._state["last_cast_ts"] = now_ts
                self._state["cast_started_ts"] = now_ts
                self._event("error", "等待时间异常，重建保守收竿计时")
                self._save_state()
                return
            if now_ts < self._state.get("reel_retry_at", 0):
                return
            if (
                last_cast
                and ack_ts < last_cast
                and waited > self._plan().get("ack_timeout",CAST_ACK_TIMEOUT_SECONDS)
            ):
                self.plugins.emit("on_recovery",self._current_uin(),reason="cast_ack",waited=waited)
                await self._handle_cast_ack_timeout(waited)
            elif waited > self._bite_deadline(BITE_TIMEOUT_SECONDS):
                self.plugins.emit("on_recovery",self._current_uin(),reason="bite_timeout",waited=waited)
                await self._handle_bite_timeout(waited)
            return

        if self._pending_charm():
            return

        if self._state.get("giant_wave_cleanse_inflight"):
            if await self._send_rare_effect_cleanse():
                return

        if self._current_uin() in self._using:
            return

        # 1) 签到：到点且当天没签过
        for t in self._signin_times():
            key = t.strftime("%H:%M")
            today = now.strftime("%Y-%m-%d")
            done = self._state.setdefault("last_signin", {})
            if done.get(key) == today:
                continue
            target = now.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)
            if timedelta(0) <= now - target <= timedelta(minutes=2):
                if await self.cmd_signin(reason="auto.signin"):
                    done[key] = today
                    self._save_state()
                # 发送失败不记当天，下个 tick 重试（2 分钟窗口内）

        # 2) /祭品 排队中的统计：这一轮收竿/献祭都做完了，先发统计再抛竿
        if self._stats_queue:
            if await self._flush_stats():
                return

        # 3.5) 阻塞刷新链：钓鱼记录 → 背包 → 道具
        # 保留编织的特殊确认，清除旧版本轮转遗留的单次刷新。
        if self._state.get("harvest_bag_pending") and self.rotate_like() and self.fishing_mode() != "weave":
            self._state["harvest_bag_pending"] = False
            self._save_state()
        if self._state.get("harvest_bag_pending") and not self._state.get("refresh_stage"):
            if self.dry_run or not self.enabled:
                self._state["harvest_bag_pending"] = False
                self._save_state()
            else:
                key = f"harvest:{int(float(self._state.get('last_harvest_send_ts') or 0))}"
                if self._start_refresh_chain("harvest", key=key):
                    self._state["harvest_bag_pending"] = False
                    self._save_state()
        elif self._state.get("harvest_bag_pending") and self._state.get("refresh_stage"):
            # 已有链（如 CD 回执触发）已经覆盖记录→背包，无需再排一条
            self._state["harvest_bag_pending"] = False
            self._save_state()
        if await self._process_refresh_chain():
            return

        updater = getattr(self, "cloud_updater", None)
        if updater and updater.draining:
            return
        host = getattr(self,"plugins",None)
        if host and hasattr(host,"hold_cast") and host.hold_cast(self._current_uin()):
            return
        # 5) 抛竿：到点 + 体力够 才发
        if self._state.get("phase") not in (PHASE_IDLE, PHASE_COOLDOWN):
            return
        if self.max_casts and self._state.get("casts", 0) >= self.max_casts:
            if not self._state.get("paused_logged"):
                self._state["paused_logged"] = True
                self._save_state()
                self._log_event("[暂停] 达到单轮抛竿上限，等你处理")
            diag(
                "tick.block",
                "DEBUG",
                uin=str(self._UIN.get() or "-"),
                reason="max_casts",
                casts=self._state.get("casts", 0),
                max_casts=self.max_casts,
            )
            return

        # 4.5) 轮转（含星孔轮转）：按账号配置，每 N 杆丰收查一次记录。
        # 丰收竿间隔短，频繁查记录会拖慢游戏服务器；频率由账号决定。
        rotate_every = self.rotate_record_every
        if (
            rotate_every > 0
            and self.rotate_like()
            and not self._state.get("refresh_stage")
            and self._expect not in ("record", "bag", "auto")
        ):
            since_rotate = int(self._state.get("rotate_harvests_since_record") or 0)
            if since_rotate >= rotate_every:
                if self._start_refresh_chain("rotate_cycle", key="rotate:"+str(self._state.get("last_harvest_send_ts"))):
                    self._save_state()
                    self._log_event(
                        f"[轮转] 已丰收 {since_rotate} 杆，按配置查一次记录",
                        evt="rotate.record_every",
                        uin=str(self._UIN.get() or "-"),
                        harvests=since_rotate,
                        every=rotate_every,
                    )
                    return

        # 5) 每 N 杆强制走一次完整刷新链（记录 → 背包 → 道具）。
        # 只在不在等咬钩时触发；有效快照入库才扣除请求前的计数。
        # 轮转已单独配置查记录频率时，不再叠加重启全链的计数。
        every = (
            0
            if (rotate_every > 0 and self.rotate_like())
            else self.refresh_every_casts
        )
        since = int(self._state.get("casts_since_refresh") or 0)
        if every > 0 and since >= every and not self._state.get("refresh_stage"):
            key = f"cast_cycle:{since}:{int(float(self._state.get('last_cast_ts') or 0))}"
            if self._start_refresh_chain("cast_cycle", key=key):
                self._save_state()
                self._log_event(
                    f"[刷新链] 已抛 {since} 杆，强制刷新：记录 → 背包 → 道具",
                    evt="refresh.cast_cycle",
                    uin=str(self._UIN.get() or "-"),
                    casts=since,
                )
                return
            now_log = time.time()
            last_log = float(self._state.get("cast_cycle_wait_log_ts") or 0)
            if now_log - last_log >= 60:
                self._state["cast_cycle_wait_log_ts"] = now_log
                self._save_state()
                self._log_event(
                    f"[刷新链] 已抛 {since} 杆，但刷新链被节流/在跑，稍后重试"
                )

        # 5.1) 星孔护符发送失败重试：必须放在体力闸门之前。
        # 旧顺序在闸门之后，低体力时闸门先排一个几小时的等待，护符重试
        # 永远轮不到；表现为星孔账号既不切轮转也不抛竿。
        if await self._retry_starhole_charm():
            return

        # 注意：拾光/免消耗药次数用完后，不在这里自动启用下一件。
        # 一次体力不足只处理一件道具；下一次游戏明确提示体力不足再继续。

        if self._item_hook("twin_wait"):
            return
        if self._item_lock().locked():
            return  # 同一批道具尚在等回执，不提前抢抛

        # 6) 周期检查道具：buff 到期、灵视/业力可恢复时自动补
        if not (self.rotate_like() and self._bag_is_stale()) and await self._maybe_decide_items():
            return

        if (not self._state.get("invert_potion_resume")
                and not self._state.get("better_wangji_pending")
                and not self._state.get("giant_wave_cleanse_pending")
                and await self._maybe_auto_discard()):
            return

        # 7) 饵仓空着先装饵，装完这轮不抛
        if await self._maybe_equip_bait():
            return

        pending = bool(self._state.get("cast_pending"))
        stamina_now = self._estimated_stamina()

        # 编织：rest 到点后切回 weave；wait 阶段本轮不抛
        self._maybe_advance_weave_phase()
        action = self.cast_action()
        if action == "wait":
            return
        # 普通免体力药只抵普通竿；技能抛竿（编织）只有「忘机」这类 both 才抵
        current_free = str(self._state.get("free_cast_item_id") or "")
        if not current_free and self._state.get("free_cast"):
            current_free = self._bind_active_free_cast()
        free = (
            bool(self._state.get("free_cast"))
            and bool(current_free)
            and self._item_uses_remaining(current_free) > 0
            and (
                action != "weave"
                or self._state.get("free_cast_scope") == "both"
            )
        )
        if self._state.get("better_wangji_pending"):
            if self._item_hook("wangji_gate"):
                return
            if self._state.get("better_wangji_pending") and self._item_hook("wangji_on"):
                free = True
            else:
                self._state.pop("better_wangji_pending", None)
        # 背包刚确认“生效中”的免消耗药时，之前可能已按体力门槛排到几小时后。
        # 免消耗不应被这个门槛拖住：在可抛状态把过远的排期拉回当前。
        if (
            free
            and self.effective_mode() == "invert"
            and self._state.get("phase") in (PHASE_IDLE, PHASE_COOLDOWN)
        ):
            now_ts = time.time()
            next_at = float(self._state.get("next_cast_at") or 0)
            if next_at > now_ts + max(60.0, self.cast_interval):
                self._state["next_cast_at"] = now_ts
                self._save_state()
                self._log_event(
                    "[道具] 免消耗生效，跳过体力门槛排期，恢复抛竿"
                )

        # 倒转只在新一轮起抛时检查体力。重启沿用已保存的连续状态，
        # 不用“最近抛过竿”推断已经达标，也不因此清空现有排期。
        cost = self._cast_cost(action)
        invert = self.fishing_mode() == "invert"
        if invert and time.time() < float(self._state.get("next_cast_at") or 0):
            return
        start_burst = invert and not self._state.get("invert_burst")
        resume = self._state.get("invert_potion_resume")
        potion = start_burst and resume == [
            self._state.get("last_cast_ts"), self._state.get("last_shortage_ts")
        ] and not self._stamina_shortage_seen()
        if start_burst and not free:
            gate = cost if potion else self.invert_min_cast_stamina
            cap = self._effective_stamina_max()
            if cap and int(cap) < cost:
                # 上限连一竿都付不起：不要再发抛竿换“体力不足”。
                self._state["cast_pending"] = False
                self._state["next_cast_at"] = time.time() + max(1, self.stamina_regen)
                self._save_state()
                self._log_event(
                    f"[倒转] 体力上限 {int(cap)} 小于抛竿消耗 {cost}，暂停抛竿，请检查配置",
                    evt="cast.gate_invalid",
                    uin=str(self._UIN.get() or "-"),
                    stamina_max=int(cap),
                    cost=cost,
                )
                return
            if cap:
                gate = min(gate, int(cap))
            # 起抛门槛可以配置为 0，但物理下限永远是“够一次抛竿消耗”。
            required = max(cost, gate)
            if stamina_now is None and gate > 0:
                # 启动时已有记录查询及失败重试。没有基线时不能判定达标。
                self._gate_log_once("invert_gate_unknown_ts", "[倒转] 等待体力记录，暂不起抛")
                return
            if stamina_now is not None and int(stamina_now) < required:
                need = required - int(stamina_now)
                eta = self._state.get("eta_seconds")
                regen = max(1, self.stamina_regen)
                first = eta if isinstance(eta, (int, float)) and eta >= 0 else regen
                wait = first + max(0, need - 1) * regen
                next_at = time.time() + wait
                if next_at > float(self._state.get("next_cast_at") or 0):
                    self._state["next_cast_at"] = next_at
                self._state["cast_pending"] = False
                self._save_state()
                if gate > cost:
                    reason = f"起抛体力 {gate}"
                else:
                    reason = f"体力不足抛竿消耗 {cost}"
                self._log_event(
                    f"[倒转] {reason}，当前 {int(stamina_now)}，"
                    f"约 {int(wait)}s 后抛竿",
                    evt="cast.gate",
                    uin=str(self._UIN.get() or "-"),
                    stamina=int(stamina_now),
                    gate=gate,
                    required=required,
                    cost=cost,
                    burst=0,
                )
                return

        if self.fishing_mode() == "weave":
            gate_cost = self.weave_gate_cost() if action == "weave" else cost
            drain_allow_items = action == "plain"
            if not free and stamina_now is not None and stamina_now < gate_cost:
                # 编织动作只接受 both scope；普通竿消耗阶段允许吃药
                if await self._try_free_cast_item(
                    allow_without_shortage=drain_allow_items, action=action
                ):
                    return
                if await self._try_stamina_potion(
                    allow_without_shortage=drain_allow_items
                ):
                    return
                if self._state.get("refresh_stage") or self._expect in ("record", "bag"):
                    return
                self._enter_weave_rest(
                    "普通竿体力/药耗尽" if action == "plain" else "编织体力不足"
                )
                return

        if time.time() < float(self._state.get("next_cast_at") or 0):
            diag(
                "tick.block",
                "DEBUG",
                uin=str(self._UIN.get() or "-"),
                reason="interval",
                next_cast_at=self._state.get("next_cast_at"),
                remaining=round(
                    float(self._state.get("next_cast_at") or 0) - time.time(), 1
                ),
            )
            return
        if not pending and stamina_now is None and self.fishing_mode() == "weave":
            # 编织需要真实体力决定 rest。
            last_ask = float(self._state.get("record_ask_ts") or 0)
            if time.time() - last_ask > 60:
                self._state["record_ask_ts"] = time.time()
                self._save_state()
                self._log_event("[基线] 该账号还没有体力数据，先查一次钓鱼记录")
                await self.cmd_record(reason="auto.record")
            return

        # 轮转模式：丰收 CD 没结束就继续等（期间不发普通竿，也不重复刷新排期）
        # 星孔轮转阶段同样按丰收 CD 等待
        if self.fishing_mode() == "rotate" or (
            self.fishing_mode() == "starhole" and self.starhole_phase() == "rotate"
        ):
            ready_at = float(self._state.get("harvest_ready_until") or 0)
            if time.time() < ready_at:
                if time.time() >= float(self._state.get("next_cast_at") or 0):
                    self._state["next_cast_at"] = ready_at
                    self._save_state()
                return

        # 星孔轮转阶段：体力达到阈值先切回倒转并发送护符，本轮不再继续抛竿
        if self.fishing_mode() == "starhole" and self.starhole_phase() == "rotate":
            if self._maybe_starhole_back():
                await self.starhole_to_invert()
                return

        # 星孔护符发送失败重试已在 5.1) 处理（必须在体力闸门之前）

        # 每天第一次抛竿前，先把「升级鱼塘 数值」发出去（默认关闭）
        # 发出后必须等游戏确认；本轮直接 return，不能接着抛竿。
        if host and hasattr(host,"hold_cast") and host.hold_cast(self._current_uin()):
            return
        if self._pond_upgrade_due():
            if await self._maybe_upgrade_pond() or self._state.get("pond_upgrade_group"):
                return
        # 升塘确认等待中：继续等；超时后清 pending 并恢复抛竿
        if self._pond_pending_expired():
            return

        # 高层巨浪命中时，等净化完成后再继续抛竿。
        if await self._send_rare_effect_cleanse():
            return

        # 抛竿：倒转发「抛竿」，轮转发丰收；编织按阶段发编织或普通竿；
        # 自定义发用户文本。「发完是否等咬钩」按动作判断。
        mode = self.fishing_mode()
        action = self.cast_action()
        command = self.cast_command(action)
        # 星孔按当前阶段决定“是否等咬钩”：倒转等咬钩，轮转直接上鱼
        harvest = action == "weave" or (
            mode == "rotate"
        ) or (
            mode == "starhole" and self.starhole_phase() == "rotate"
        ) or (
            mode == "custom" and not self.custom_wait_bite()
        )
        diag(
            "tick.cast",
            "INFO",
            uin=str(self._UIN.get() or "-"),
            mode=mode,
            action=action or "-",
            command=command,
            stamina=stamina_now,
            cost=cost,
            pending=pending,
            free=free,
            next_cast_at=self._state.get("next_cast_at"),
        )
        plugins = getattr(self, "plugins", None)
        if plugins and "before_cast" in plugins.subs and not self.dry_run:
            if await self._plugin_delay(action or mode):
                return
        if host and hasattr(host,"hold_cast") and host.hold_cast(self._current_uin()):
            return
        self._state["last_cast_kind"] = action or mode
        # 发送失败、插件延期或游戏在发送途中回报体力不足时，不得提前进入连续状态。
        shortage_before = self._state.get("last_shortage_ts")
        # 同一个系统时钟刻度内也可能收到两次拒绝，不能以时间戳判断是否有新回执。
        rejection_before = self._state.get("twin_reject_seq", 0)
        cast_ok = await self.cmd_cast(reason="auto.cast", action=action)
        # 补发时拒绝可能先于发送结果到达。即使追加任务已经结束，也不能再进入等咬钩。
        if self._state.get("twin_reject_seq", 0) != rejection_before:
            return
        if self.effective_mode() == "invert" and self._state.get("last_shortage_ts") != shortage_before:
            return
        if cast_ok and self._item_hook("twin_wait"):
            return
        if not cast_ok and not self.dry_run:
            if self._rare_cleanse_blocks_cast() or self._current_uin() in self._using or self._pause_reason():
                return
            # 明确失败（如协议端无连接）：不进等咬钩、不扣体力，短延迟重试，
            # 避免「消息没发出去却干等 300 秒咬钩超时」
            self._state["phase"] = PHASE_COOLDOWN
            self._state["cast_pending"] = True
            self._state["next_cast_at"] = time.time() + 60
            self._save_state()
            self._log_event("[抛竿] 发送明确失败，60s 后重试")
            return
        if cast_ok and not self.dry_run:
            self._state.pop("invert_potion_resume", None)
            if start_burst and mode == "invert" and (free or stamina_now is not None):
                self._state["invert_burst"] = True
                self._state["invert_burst_started_ts"] = time.time()
                self._log_event(
                    "[倒转] 免消耗药生效，进入连续抛竿" if free else
                    f"[倒转] 体力药已确认，当前 {int(stamina_now)}，继续本轮抛竿" if potion else
                    f"[倒转] 起抛体力 {gate} 已达标（当前 {int(stamina_now)}），进入连续抛竿直到体力耗尽",
                    evt="cast.burst_start", uin=self._current_uin(),
                    reason="free_cast" if free else "potion" if potion else "stamina", stamina=stamina_now,
                    gate=self.invert_min_cast_stamina, cost=cost,
                )
            elif mode != "invert":
                self._state["invert_burst"] = False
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
            if action == "weave":
                now_ts = time.time()
                self._state["weave_phase"] = "drain"
                self._state["weave_last_cast_ts"] = now_ts
                self._state["next_weave_at"] = 0.0
                self._state["next_cast_at"] = now_ts + self.cast_interval
                self._save_state()
                self._log_event(
                    "[编织] 丰收编织已抛出，转入普通抛竿消耗体力；"
                    "体力/药耗尽后按双生CD与恢复时间排下一次编织"
                )
            elif self.fishing_mode() == "rotate" or (
                self.fishing_mode() == "starhole" and self.starhole_phase() == "rotate"
            ):
                cd = max(self._effective_cooldown_seconds(self.rotate_cd_seconds()), HARVEST_MIN_GAP)
                ready_at = time.time() + cd
                self._state["harvest_ready_until"] = ready_at
                self._state["next_cast_at"] = ready_at
                self._item_hook("twin_counted")
                self._save_state()
                self._log_event(f"[轮转] 丰收已抛出，{int(cd // 60)} 分钟 CD 后再抛")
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
        self._state["at_count"] = 0
        self._state["last_at_fp"] = ""
        # cmd_cast already recorded the send time. Preserve early acknowledgements.
        self._save_state()



    async def _bootstrap(self):
        """启动时给每个账号补基线：缺背包分栏就查背包，缺体力就查记录。"""
        await asyncio.sleep(15)
        try:
            boot_gap = max(0, int(self._get("boot_stagger_seconds", 0) or 0))
        except (TypeError, ValueError):
            boot_gap = 0
        first = True
        for uin in self._all_uins():
            if not first and boot_gap:
                await asyncio.sleep(boot_gap)
            first = False
            token = self._UIN.set(uin)
            try:
                if not self.enabled or self._pause_reason():
                    continue
                items = self._state.get("items") or []
                need_bag = (not items and self._bag_is_stale()) or any(i.get("section") is None for i in items)
                if need_bag and not await self.cmd_bag(reason="auto.bag"):
                    # 发送失败：置重试键，调度 tick 60s 后重试
                    self._state["bag_retry_at"] = time.time() + 60
                    self._save_state()
                    self._log_event("[启动] 背包查询发送失败，60s 后重试")
                    await asyncio.sleep(3)
                if self._state.get("stamina") is None:
                    if self._expect == "bag":
                        self._state["record_retry_at"] = time.time()+5
                        self._save_state()
                        continue
                    if not await self.cmd_record(reason="auto.record"):
                        self._state["record_retry_at"] = time.time() + 60
                        self._save_state()
                        self._log_event("[启动] 记录查询发送失败，60s 后重试")
            except Exception as e:  # noqa: BLE001
                logger.warning(f"[{PLUGIN_NAME}] uin={uin} 基线失败: {type(e).__name__}: {e}")
            finally:
                self._UIN.reset(token)
