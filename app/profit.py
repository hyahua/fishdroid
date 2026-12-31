"""收益查询指令：/收益 [QQ号] [日期|y]。

只读 data/fishing_daily.json，不触发游戏查询。指令是管理员指令：
- 发送者是被查询账号本身，或接收指令的账号本身；
- 发送者在接收账号或目标账号的 admin_qq 里；
- 或发送者在全局 admin_ids 里。
"""
from __future__ import annotations

import re
import time
from datetime import datetime
from typing import Any

from .commands import expand_targets, is_targets_token
from .components import Plain
from .daily_stats import get_daily_stats
from .logutil import diag, logger

from .flow8.profit_report import (
    PROFIT_RE,
    PROFIT_USAGE,
    _day_str,
    _number,
    _parse_day,
    _parse_qq,
    _signed,
    format_profit_text,
    parse_profit_args,
)

class ProfitMixin:
    """Main 的 /收益 指令部分。"""

    def _profit_allowed(self, sender: str, target: str) -> bool:
        """允许账号自查，其他账号仍要求管理员权限。"""
        sender = str(sender or "").strip()
        target = str(target or "").strip()
        if not sender or not target:
            return False
        # 其他账号即使存在，也不由当前 bot 代答；未知 QQ 同样静默。
        if target != self._current_uin():
            return False
        if sender == target:
            return True
        if sender in self._global_admin_ids():
            return True
        return sender in self._admin_qq_for(target)

    def _profit_allowed_multi(self, sender: str, targets: list[str]) -> bool:
        """多目标（@a / QQ列表）权限：全局管理员，或所有目标号的 admin。"""
        sender = str(sender or "").strip()
        if not sender or not targets:
            return False
        if sender in self._global_admin_ids():
            return True
        return all(sender == str(t) or sender in self._admin_qq_for(str(t)) for t in targets)

    def _profit_target_known(self, target: str) -> bool:
        target = str(target or "").strip()
        if not target or target == "_default":
            return False
        return target in {str(uin) for uin in self._all_uins()}

    def _profit_ready(self, group_id: str) -> bool:
        """群 B 等咬钩时不能插话；其他群/群 A 可以立即回复。"""
        if self._shade_hold_active(group_id=group_id):
            return False
        if group_id and group_id == self.group_b:
            return self._stats_ready(group_id)
        return True

    def _profit_text(self, target: str, day: str) -> str:
        stats = get_daily_stats()
        if day == _day_str(time.time()):
            bucket = stats.today(target)
        else:
            bucket = stats.day(target, day)
        return format_profit_text(target, day, bucket)

    async def _queue_profit(
        self, group_id: str, sender: str, body: str, mid: str = ""
    ) -> None:
        """解析并排队 /收益；能立即发就发，否则等 tick。"""
        now = time.time()
        current = self._current_uin()
        if sender and sender == current:
            diag("profit.self_received", "DEBUG", uin=current, gid=group_id, mid=mid or "-")
        try:
            parsed = parse_profit_args(body, now)
            targets = expand_targets(
                str(parsed.get("target_token") or parsed["qq"] or
                    (sender if self._profit_target_known(sender) else current)),
                current, self._all_uins(),
            )
            if targets is None:
                raise ValueError("无法识别的账号列表")
            targets = sorted(dict.fromkeys(targets))
            if not targets:
                raise ValueError("没有可查询的账号")
            day = str(parsed["day"])
            explicit = bool(parsed.get("target_token") or parsed["qq"])
            text = None
        except ValueError:
            targets = [current] if current else []
            day = _day_str(now)
            explicit = False
            text = PROFIT_USAGE

        unknown = [t for t in targets if not self._profit_target_known(t)]
        if not targets or unknown:
            diag(
                "profit.unknown_target",
                "DEBUG",
                uin=current or "-",
                gid=group_id or "-",
                sender=sender or "-",
                target=",".join(unknown or targets) or "-",
            )
            return
        if len(targets) == 1:
            target = targets[0]
            # 单目标：只有目标号自己的 hub 回复，其它号在前面返回。
            if target != current:
                diag(
                    "profit.wrong_account",
                    "DEBUG",
                    uin=current or "-",
                    gid=group_id or "-",
                    sender=sender or "-",
                    target=target or "-",
                )
                return
            if not self._profit_allowed(sender, target):
                diag(
                    "profit.denied",
                    "DEBUG",
                    uin=current or "-",
                    gid=group_id or "-",
                    sender=sender or "-",
                    target=target or "-",
                )
                return
        elif not self._profit_allowed_multi(sender, targets):
            diag(
                "profit.denied",
                "DEBUG",
                uin=current or "-",
                gid=group_id or "-",
                sender=sender or "-",
                target=",".join(targets),
            )
            return

        mid = str(mid or "")
        # 跨账号去重必须放在目标/权限校验之后：
        #  · 不指定 QQ：同群多个 hub 都会来，只让第一个有权限的号 claim；
        #  · 指定单 QQ：只有目标号会走到这里；
        #  · @a/QQ列表：各 hub 都会来，按同一目标列表 claim，只执行一次。
        targets_key = ",".join(targets)
        if explicit:
            key = f"profit:{group_id}:{sender}:{targets_key}:{day}:{body}"
        else:
            key = f"profit:{group_id}:{sender}:{day}:{body}"
        if not self._claim_event(
            key, ttl=5.0,
            self_id=current or "",
            mid=mid,
        ):
            diag("profit.duplicate", "DEBUG", uin=current, gid=group_id, mid=mid or "-")
            return

        self._profit_queue.append(
            {
                "uin": current,
                "group": group_id,
                "target": targets[0],
                "targets": targets,
                "day": day,
                "text": text,
                "key": key,
                "created_at": now,
                "expires_at": now + 600,
            }
        )
        self._log_event(
            f"[收益] {sender or '有人'} 查询 {targets_key} {day}"
            + ("（用法）" if text else ""),
            evt="profit.queue",
            uin=current,
            gid=group_id,
            sender=sender,
            target=targets_key,
            day=day,
            mid=mid or "-",
        )
        if self._profit_ready(group_id):
            await self._flush_profit()
        else:
            diag("profit.waiting", "DEBUG", uin=current, gid=group_id, mid=mid or "-")

    async def _flush_profit(self) -> bool:
        """发送排队中的收益回复；重入时直接返回，避免重复发。"""
        if self._profit_flushing:
            return False
        self._profit_flushing = True
        sent_any = False
        try:
            for entry in list(self._profit_queue):
                token = self._UIN.set(entry.get("uin") or self._current_uin())
                try:
                    now = time.time()
                    if float(entry.get("expires_at") or 0) <= now:
                        self._profit_drop(entry)
                        self._log_event(
                            f"[收益] 查询已过期，丢弃 -> 群{entry.get('group')}",
                            evt="profit.expire",
                            uin=entry.get("uin"),
                            gid=entry.get("group"),
                            target=entry.get("target"),
                            day=entry.get("day"),
                        )
                        continue
                    group_id = str(entry.get("group") or "")
                    if not self._profit_ready(group_id):
                        continue
                    targets = entry.get("targets") or [entry.get("target")]
                    targets = [str(t) for t in targets if str(t or "")]
                    text = entry.get("text")
                    if not text:
                        text = "\n\n".join(
                            self._profit_text(str(t), str(entry.get("day") or ""))
                            for t in targets
                        )
                    ok = await self._send_profit_text(group_id, text)
                    self._profit_drop(entry)
                    sent_any = sent_any or ok
                finally:
                    self._UIN.reset(token)
        finally:
            self._profit_flushing = False
        return sent_any

    def _profit_drop(self, entry: dict[str, Any]) -> None:
        try:
            self._profit_queue.remove(entry)
        except ValueError:
            pass

    async def _send_profit_text(self, group_id: str, text: str) -> bool:
        """查询回复和 /fish 一样不受 enabled/dry_run 限制，但受幽影 hold 限制。"""
        if self._shade_hold_active():
            return False
        uin = self._current_uin()
        try:
            ok = await self._send_chain(group_id, [Plain(text)], uin=uin)
        except Exception as exc:  # noqa: BLE001
            logger.error(f"[收益] uin={uin} 发送异常: {type(exc).__name__}: {exc}")
            ok = False
        if ok:
            self._state["last_send_ts"] = time.time()
            self._log_event(
                f"[收益] 已发送 -> 群{group_id}",
                evt="profit.send",
                uin=uin,
                gid=group_id,
            )
        else:
            self._log_event(
                f"[收益] 发送失败 -> 群{group_id}",
                evt="profit.fail",
                uin=uin,
                gid=group_id,
            )
        return bool(ok)
