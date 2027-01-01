"""发送层：按账号选 OneBotHub、节流、干跑、过期拦截、收竿副作用。"""
from __future__ import annotations

import asyncio
from contextlib import nullcontext
import time
from typing import Any

from .components import At, File, MessageChain, Plain, chain_to_segments
from .config import PLUGIN_NAME
from .logutil import logger
from .state import PHASE_COOLDOWN, PHASE_WAIT_BITE


class SenderMixin:
    """Main 的发送部分；依赖 hubs / _UIN / 配置 / 状态。"""

    hubs: dict[str, Any]

    def _hub_for(self, uin: str | None):
        """这个 QQ 号对应的 OneBotHub；找不到就退回默认账号的。"""
        uin = str(uin or self._UIN.get() or self._default_uin or "")
        hub = self.hubs.get(uin)
        if hub is None and self.hubs:
            hub = next(iter(self.hubs.values()))
        return hub

    def _multi_account(self) -> bool:
        return len(self._all_uins()) > 1

    async def _send_chain(self, group_id: str, chain: list, uin: str | None = None,
                          ack: bool = False) -> bool:
        """把组件链直接经 OneBotHub 发出去（带在线校验与账号日志）。"""
        uin = str(uin or self._UIN.get() or self._default_uin or "")
        hub = self._hub_for(uin)
        if hub is None or not str(uin).isdigit():
            logger.error(f"[发送] uin={uin} 没有可用的 OneBot 连接")
            return False

        connected = {str(k) for k in getattr(hub, "_connections", {}) or {}}
        if connected and uin not in connected:
            last_warn = float(self._state.get("offline_warn_ts") or 0)
            if time.time() - last_warn > 300:
                self._state["offline_warn_ts"] = time.time()
                self._save_state()
                self._log_event(
                    f"[离线] {uin} 没连接到 OneBot 端口（在线: {', '.join(sorted(connected)) or '无'}），"
                    f"本轮跳过发送"
                )
            return False

        segments = chain_to_segments(chain)
        if not segments:
            return False
        ok = await hub.send_group_msg(group_id, segments, self_id=uin, wait_ack=ack)
        if self._multi_account() and ok:
            logged = getattr(self, "_chan_logged", None)
            if logged is None:
                logged = set()
                self._chan_logged = logged
            if uin not in logged:
                logged.add(uin)
                self._log_event(f"[通道] {uin} → ws {hub.host}:{hub.port}{hub.path}")
        return ok

    def _reel_side_effect(
        self, text: str, group_id: str = "", uin: str | None = None
    ) -> None:
        """钓鱼群（群 B）里发任何非抛竿消息都会把鱼收了；状态要跟上。

        uin 用于多账号同群：献祭由 target 号发送时，副作用也必须记到 target
        号的状态上，不能记到恰好收到这条消息的 hub 上。
        """
        token = None
        if uin and str(uin) != str(self._UIN.get() or ""):
            token = self._UIN.set(str(uin))
        try:
            if text.startswith("抛竿") or group_id != self.group_b:
                return
            if self._state.get("phase") != PHASE_WAIT_BITE:
                return
            self._state["phase"] = PHASE_COOLDOWN
            self._state["cast_pending"] = True
            self._state["next_cast_at"] = time.time() + self.cast_interval
            self._save_state()
            self._log_event(f"[副作用] 「{text}」顺带把鱼收了，重新排期抛竿")
        finally:
            if token is not None:
                self._UIN.reset(token)

    async def _send(
        self,
        group_id: str,
        text: str,
        with_at: bool,
        label: str | None = None,
        reason: str = "",
    ) -> bool:
        """按群规则拼接并发送一条指令；干跑时只记录。"""
        target = f"群{group_id}"
        prefix = f"@{self.game_bot} " if with_at else ""
        preview = label or f"{prefix}{text}"
        uin = str(self._UIN.get() or self._default_uin or "")

        # 手动/自动丢弃都记一下：游戏随后会问“确定吗（回复「是」确认）”，
        # 没有这条时间线就不敢回，避免误回别人的确认。
        if str(text or "").strip().startswith("丢弃"):
            now = time.time()
            self._state["last_discard_ts"] = now
            if not self._state.get("discard_pending"):
                self._state["discard_pending"] = {
                    "id": "", "name": "", "count": 0,
                    "ts": now, "sent_ts": 0,
                }
            self._save_state()

        if self._shade_hold_active(group_id=group_id):
            self._log_event(
                f"[献祭] 幽影等待中，暂停发送 -> {target}: {preview}",
                evt="send.block",
                uin=uin,
                gid=group_id,
                content=text,
                reason="shade_hold",
                caller=reason or "-",
            )
            return False
        if not self.enabled:
            self._log_event(
                f"[总开关关闭] 未发送 -> {target}: {preview}",
                evt="send.block",
                uin=uin,
                gid=group_id,
                content=text,
                reason="disabled",
                caller=reason or "-",
            )
            return False
        if self.dry_run:
            self._log_event(
                f"[干跑] 将发送 -> {target}: {preview}",
                evt="send.dry",
                uin=uin,
                gid=group_id,
                content=text,
                caller=reason or "-",
            )
            return False

        separate_wave = reason == "auto.wave_check" and self.group_a != self.group_b
        gap = time.time() - float(self._state.get("last_send_ts") or 0)
        if separate_wave and gap < self.min_interval:
            return False  # Never sleep in the send lane ahead of a bite.
        if gap < self.min_interval:
            await asyncio.sleep(self.min_interval - gap)

        # 节流等待期间可能刚收到幽影提示；再查一次，别把抛竿/背包发出去
        if self._shade_hold_active(group_id=group_id):
            self._log_event(
                f"[献祭] 幽影等待中，暂停发送 -> {target}: {preview}",
                evt="send.block",
                uin=uin,
                gid=group_id,
                content=text,
                reason="shade_hold",
                caller=reason or "-",
                phase="after_throttle",
            )
            return False

        # 排队期间状态可能变了（比如刚收到「体力不足」重新排期），别把过期的抛竿发出去
        if (text.startswith("抛竿") and not self._console_cast(reason, text)
                and time.time() < float(self._state.get("next_cast_at") or 0)):
            self._log_event(
                "[拦截] 抛竿已过期（已重新排期），不发送",
                evt="send.block",
                uin=uin,
                gid=group_id,
                content=text,
                reason="expired",
                caller=reason or "-",
                next_cast_at=self._state.get("next_cast_at"),
            )
            return False

        chain: list = []
        if with_at:
            chain.append(At(qq=self.game_bot))
            chain.append(Plain(f" {text}"))
        else:
            chain.append(Plain(text))

        try:
            lock = getattr(self, "_global_send_lock", None)
            if lock is None:
                lock = asyncio.Lock()
                self._global_send_lock = lock
            # The per-account lane and min_interval still apply. Never queue a bite
            # behind a different account sleeping inside the normal pacing lock.
            urgent = reason == "reel.auto.bite"
            async with (nullcontext() if urgent else lock):
                try:
                    interval = max(0.0, float(self._get("global_send_interval", 0) or 0))
                except (TypeError, ValueError):
                    interval = 0.0
                if interval and not urgent:
                    gap_all = time.time() - float(getattr(self, "_global_last_send_ts", 0) or 0)
                    if separate_wave and gap_all < interval:
                        return False
                    if gap_all < interval:
                        await asyncio.sleep(interval - gap_all)
                # 排队时可能刚认出高层巨浪。实际发送前再核对，防止抛竿抢在 104 前面。
                is_cast = text.startswith("抛竿") or reason == "cast" or reason.endswith(".cast")
                updater = getattr(self, "cloud_updater", None)
                if is_cast and updater is not None and (updater.draining or getattr(self, "_restart_requested", False)):
                    return False
                if is_cast and self._rare_cleanse_blocks_cast():
                    self._log_event("[净化] 等待 104 处理，拦截已排队的抛竿")
                    return False
                if reason == "auto.giant_wave_cleanse":
                    if not self.auto_cleanse_giant_wave or not self.item_use_enabled:
                        return False
                    self._state["giant_wave_cleanse_sent_ts"] = time.time()
                    self._save_state(force=True)
                ok = await self._send_chain(group_id, chain)
                if not urgent:
                    self._global_last_send_ts = time.time()
            if not separate_wave:
                self._state["last_send_ts"] = time.time()
            if ok:
                self._log_event(
                    f"[已发送·{uin}] {target}: {preview}",
                    evt="send.ok",
                    uin=uin,
                    gid=group_id,
                    content=text,
                    caller=reason or "-",
                    async_mode=1,
                )
                # 只有真的发出去，才能认为这条消息会把鱼收了。发送失败时
                # 改 phase 会造成“本地已收竿、游戏还在水里”，后续咬钩被忽略。
                self._reel_side_effect(text, group_id)
            else:
                self._log_event(
                    f"[发送失败·{uin}] {target}: {preview}",
                    evt="send.fail",
                    uin=uin,
                    gid=group_id,
                    content=text,
                    caller=reason or "-",
                )
            return bool(ok)
        except Exception as e:  # noqa: BLE001
            logger.exception(f"[{PLUGIN_NAME}] 发送失败 {target}: {e}")
            self._log_event(
                f"[发送失败] {target}: {preview} ({e})",
                evt="send.fail",
                uin=uin,
                gid=group_id,
                content=text,
                caller=reason or "-",
                error=f"{type(e).__name__}: {e}",
            )
            return False

    async def _reply(self, event, text: str) -> None:
        """回一条普通文本（不 @ 任何人）。"""
        if self._shade_hold_active(
            str(event.get_self_id() or ""), group_id=str(event.get_group_id() or "")
        ):
            self._log_event("[献祭] 幽影等待中，暂停控制台回复")
            return
        try:
            await self._send_chain(
                event.get_group_id(), [Plain(text)], uin=event.get_self_id()
            )
        except Exception as e:  # noqa: BLE001
            logger.error(f"[{PLUGIN_NAME}] 回复失败: {e}")
        self._reel_side_effect("控制台回复", event.get_group_id())

    async def _send_log_file(self, event, path) -> bool:
        """把导出好的日志文件发到当前会话。"""
        if self._shade_hold_active(str(event.get_self_id() or "")):
            self._log_event("[献祭] 幽影等待中，暂停日志导出")
            return False
        try:
            chain = MessageChain(
                [
                    File(name=path.name, file=str(path)),
                    Plain(f"日志已导出（{path.stat().st_size // 1024 or 1} KB）"),
                ]
            )
            ok = await self._send_chain(
                event.get_group_id(), chain, uin=event.get_self_id()
            )
            if ok:
                self._log_event(f"[导出] 已把 {path.name} 发到当前会话")
            return ok
        except Exception as e:  # noqa: BLE001
            logger.error(f"[{PLUGIN_NAME}] 发送日志文件失败: {e}")
            self._log_event(f"[导出] 文件发送失败：{type(e).__name__}: {e}")
            return False
