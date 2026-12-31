"""Handle one routed signal. Claim the event before awaiting any transport."""
import time

from .. import parser
from .diagnostics import record
from ..state import PHASE_COOLDOWN, PHASE_WAIT_BITE


class Reel:
    async def _routed_bite(self, event, account, group_id, text, mid, at_me, unattributed_target):
        if self._state.get("phase") != PHASE_WAIT_BITE:
            # 游戏已经明确 @ 本号说咬钩/巨物，即使本地 phase 因体力不足/
            # 旧收竿/刷新链变成了 cooldown，也说明水里还有鱼。直接补收竿，
            # 别让“当前不在等咬钩”把已经上钩的鱼丢掉。
            if (
                at_me
                and parser.is_bite_like(text)
                and not parser.is_miss(text)
                and not parser.is_wait_notice(text)
            ):
                now_ts = time.time()
                if str(self._UIN.get() or "") in self._bite_sending:
                    return
                last_cast = float(self._state.get("last_cast_ts") or 0)
                last_reel = float(self._state.get("last_reel_ts") or 0)
                if (self._state.get("last_reel_group") == group_id
                        and last_reel >= last_cast and last_reel > 0):
                    return
                last_recover = float(
                    self._state.get("bite_cooldown_reel_ts") or 0
                )
                if last_recover >= last_cast and now_ts - last_recover < 10:
                    self._log_event(
                        "[咬钩] 游戏提示咬钩，但 10 秒内已补收过，忽略重复播报"
                    )
                    return
                self._state["bite_cooldown_reel_ts"] = now_ts
                self._save_state()
                self._log_event(
                    f"[咬钩] 游戏明确提示咬钩，但本地 phase="
                    f"{self._state.get('phase')}，补收竿",
                    evt="bite.cooldown_reel",
                    uin=str(self._UIN.get() or "-"),
                    gid=group_id,
                    mid=mid or "-",
                    phase=self._state.get("phase"),
                    text_head=text[:80],
                )
                ok = await self.cmd_reel(reason="auto.bite_recover")
                if not ok:
                    self._state["bite_cooldown_reel_ts"] = 0
                    self._log_event("[咬钩] 补收竿失败，保持当前状态")
                return
            self._log_event("[提示] 收到 @ 但当前不在等咬钩状态，忽略")
            return
        bite_target = str(self._UIN.get() or "") if at_me else unattributed_target
        waited = time.time() - float(self._state.get("last_cast_ts") or 0)

        # 空竿/“还没咬钩”先处理，不被 3 秒静默期挡住
        if parser.is_miss(text):
            self._log_event(f"[空竿] 等了 {int(waited)}s，鱼跑了，稍后重新抛竿")
            self._state["phase"] = PHASE_COOLDOWN
            self._state["cast_pending"] = True
            self._state["next_cast_at"] = time.time() + self.cast_interval
            self._state["casts"] = max(0, self._state.get("casts", 1) - 1)
            self._save_state()
            return

        # 「还没咬钩」这类只是安抚，不计次数；但它说明鱼线已经在水里，
        # 等价于抛竿成功回执，必须解除回执看门狗，否则会误收竿。
        if parser.is_wait_notice(text):
            if "咬钩" in text or "保底" in text:
                self._state["cast_started_ts"] = time.time()
                self._state["cast_ack_fail_count"] = 0
                self._state["cast_ack_backoff_until"] = 0
                if group_id == self.group_b:
                    self._state["phase"] = PHASE_WAIT_BITE
                self._state["cast_pending"] = False
                self._save_state()
                self._log_event(
                    f"[提示] 游戏确认鱼线还在水里，视为已抛竿，继续等：{text[:40]}"
                )
            else:
                self._log_event(f"[提示] 机器人说还没到时候，继续等：{text[:40]}")
            return

        keyword_hit = parser.is_bite_like(text)
        # 明确咬钩关键词不受静默期限制（“浮漂沉了/中鱼了”常在 2-3 秒到达）；
        # 只有非关键词的 @ 才按 1.5 秒排除即时回显/提示。
        if waited < 1.5 and not keyword_hit:
            self._log_event(
                f"[提示] 抛竿后仅 {waited:.1f}s，疑似提示消息，先不收竿"
            )
            return

        # 同一条逻辑消息被多个 hub 投递时，fp 相同；claim 保证只收一次。
        # last_at_fp 是第二道保险：即使 claim 表被清掉，也不会把同一句
        # 累成“第 2 次 @”后再收一竿。
        bite_fp = self._event_fingerprint(event, text, bite_target)
        last_fp = str(self._state.get("last_at_fp") or "")
        if last_fp and last_fp == bite_fp and not keyword_hit:
            self._log_event("[提示] 同一条 @ 重复投递，忽略")
            return
        self._state["last_at_fp"] = bite_fp
        if not self._claim_event(
            f"bite:{bite_fp}", ttl=5.0, self_id=account, mid=mid
        ):
            self._log_event("[咬钩] 重复投递，忽略")
            return

        count = int(self._state.get("at_count") or 0) + 1
        self._state["at_count"] = count
        self._save_state()

        if not keyword_hit:
            self._log_event(
                f"[提示] 第 {count} 次 @，不像收竿信号，继续等：{text[:40]}"
            )
            return

        why = "关键词"
        # 先乐观置 cooldown，再 await 发送：并发的重复副本不会都通过
        # “还在等咬钩”的检查，从而只发一条“收竿”。
        self._state["phase"] = PHASE_COOLDOWN
        self._save_state()
        owner = str(self._UIN.get() or "")
        record(self, owner, "确认本人咬钩，准备收竿")
        self._bite_sending.add(owner)
        try:
            ok = await self.cmd_reel(reason="auto.bite")
        except Exception:
            self._state["phase"] = PHASE_WAIT_BITE
            self._save_state()
            record(self, owner, "收竿发送异常，恢复等待")
            raise
        finally:
            self._bite_sending.discard(owner)
        if not ok:
            # 发送失败就别装成功：恢复等咬钩（后续 @ 或 300s 超时兜底再试收竿），
            # 否则会假记「已收竿」重排抛竿，与游戏实际状态越走越歪。
            self._state["phase"] = PHASE_WAIT_BITE
            self._save_state()
            self._log_event(f"[咬钩] 等了 {int(waited)}s（{why}）-> 收竿发送失败，保持等咬钩")
            return
        self._state["cast_pending"] = True
        self._state["next_cast_at"] = time.time() + self.cast_interval
        self._save_state()
        self._log_event(f"[咬钩] 等了 {int(waited)}s（{why}）-> 已收竿，{int(self.cast_interval)}s 后继续")
        return
