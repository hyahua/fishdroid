"""Resolve local identity before making a state transition."""
from __future__ import annotations

import re
import time

from .. import parser
from . import offering_text as offering_mod
from ..components import At, Image
from ..event import mention_text
from ..state import PHASE_WAIT_BITE


class Ownership:
    def _image_identity(self, comp: Image) -> str:
        """同一张群图片在多个号上文件名相同，用它做跨 hub 去重。"""
        for raw in (comp.file, comp.path, comp.url):
            value = str(raw or "").strip()
            if not value:
                continue
            value = value.replace("\\", "/").split("?", 1)[0].rstrip("/")
            name = value.rsplit("/", 1)[-1]
            if name:
                return name
        return ""

    def _offering_maybe_local(self, group_id: str, event, text: str,
                              mentioned: list[str], variant: str | None) -> bool:
        """献祭提示是否可能属于本地号（用于主群短暂停抛竿）。

        只认真实本地 @、群成员名单映射、或本地群名片/昵称命中；
        远程玩家的同名提示不会把整个群的抛竿按住。
        """
        local = self._local_uins()
        if any(str(u) in local for u in mentioned):
            return True
        if self._has_explicit_other_qq(event, text, mentioned):
            return False
        names: list[str] = []
        try:
            names += offering_mod.mention_names(text)
            names += offering_mod.mention_names(
                str(getattr(event.message_obj, "raw_message", "") or "")
            )
            names += offering_mod.mention_names(str(getattr(event, "message_str", "") or ""))
        except Exception:  # noqa: BLE001
            pass
        # 只认群名片/昵称/群成员名单的强信号；不拿“最近收竿”当 hold 依据，
        # 否则同群其他玩家的 @227 提示会频繁把本账号抛竿按住。
        for uin in local:
            if any(self._name_match_rank(uin, group_id, {n}) is not None for n in names if n):
                return True
        return False

    def _mentioned_uins(self, event) -> list[str]:
        """这条消息 @ 了哪些「我们自己的账号」。"""
        known = set(self._all_uins())
        out: list[str] = []
        try:
            for comp in event.get_messages():
                if isinstance(comp, At) and str(comp.qq) in known:
                    qq = str(comp.qq)
                    if qq not in out:
                        out.append(qq)
        except Exception:  # noqa: BLE001
            return []
        return out


    def _all_mentioned(self, event) -> list[str]:
        """这条消息 @ 的所有人（不只是我们自己的号）。"""
        out: list[str] = []
        try:
            for comp in event.get_messages():
                if isinstance(comp, At):
                    qq = str(comp.qq or "").strip()
                    if qq and qq != "all" and qq not in out:
                        out.append(qq)
        except Exception:  # noqa: BLE001
            return []
        return out


    def _shortage_owner(self, event, group_id: str, sender: str,
                        account: str = "", at_me: bool = False) -> tuple[bool, list[str]]:
        """判断「体力不足」是不是本号的回执。返回 (是否本号, 被 @ 的号列表)。

        优先级：
        1. @ 了本号（At 组件或 markdown 里的 at_tinyid）→ 本号；
        2. @ 了别人 → 别人的（哪怕本号刚抛过竿，也不能抢）；
        3. 完全没 @ → 按“最近在本群抛过竿”认领（游戏偶尔不发 @）。
        """
        try:
            mentioned = [str(u) for u in self._all_mentioned(event)]
        except Exception:  # noqa: BLE001
            mentioned = []
        me = str(account or self._current_uin() or "")
        if at_me or (me and me in mentioned):
            return True, mentioned
        if mentioned:
            return False, mentioned
        return self._shortage_is_ours(group_id, sender), mentioned


    def _shortage_is_ours(self, group_id: str, sender: str) -> bool:
        """无 @ 的「体力不足」广播：只有刚在本群抛过竿的账号认领。

        游戏有时不发 @、直接播「体力不足」；旧逻辑一律忽略，导致本号
        burst 永远不结束、免体力次数也不清，每 5 秒重复抛竿。
        这里用「最近一次抛竿的群 + 时间窗」判断是不是本号这一竿的回执。
        """
        if str(sender or "") != str(self.game_bot or ""):
            return False
        if str(self._state.get("last_cast_group") or "") != str(group_id or ""):
            return False
        try:
            last = float(self._state.get("last_cast_ts") or 0)
        except (TypeError, ValueError):
            return False
        return bool(last) and (time.time() - last) <= 180.0


    def _at_me(self, event) -> bool:
        try:
            self_id = str(event.get_self_id() or "")
            for comp in event.get_messages():
                if isinstance(comp, At) and str(comp.qq) == self_id and self_id:
                    return True
        except Exception:
            return False
        return False

    def _cast_notice_likely_mine(self, group_id: str, sender: str, text: str,
                                 has_any_at: bool = False) -> bool:
        """抛竿提示没有 At 组件时，用「游戏机器人 + 群 B + 等咬钩 + 最近抛竿」归属。"""
        if has_any_at:
            return False
        if not sender or sender != self.game_bot:
            return False
        if str(group_id or "") != str(self.group_b or ""):
            return False
        if self._state.get("phase") != PHASE_WAIT_BITE:
            return False
        uin = str(self._UIN.get() or "")
        direct = offering_mod.mentions_from_text(text)
        if direct:
            return uin in direct
        names = set(offering_mod.mention_names(text))
        if names:
            if not uin:
                return False
            try:
                account_names = self._account_names_for_group(uin, str(group_id or ""))
            except Exception:  # noqa: BLE001
                account_names = set()
            return bool(account_names & names)
        try:
            last = float(self._state.get("last_cast_ts") or 0)
        except (TypeError, ValueError):
            last = 0.0
        return bool(last and time.time() - last <= max(180.0, self.cast_interval * 6))

    @staticmethod
    def _text_mention_names(text: str) -> list[str]:
        """抠出文本里的 @名字（不含纯数字 QQ）。"""
        value = mention_text(text)
        # markdown 链接是 [@名字](...)：排除 ] 和 (，避免抠出「名字](mqqapi...」
        return [m.group(1) for m in re.finditer(r"@([^\s@()\[\]，,：:！!？?。、]{1,24})", value)]

    def _infer_bite_target(self, group_id: str, text: str, raw_text: str = "",
                           fallback_any: bool = False) -> str:
        """咬钩/收竿提示只 @ 昵称/群名片时，按名字找号。

        同昵称有多个号时：优先正在等咬钩的，再优先最近抛竿的；
        保证返回一个号，不会因为“歧义”不回复导致空竿。
        fallback_any=True 时，昵称/群名片缓存为空或对不上，也允许按
        「本群最近抛竿且正在等咬钩」兜底（markdown @ 只给显示名时）。
        """
        text, raw_text = mention_text(text), mention_text(raw_text)
        names = set(self._text_mention_names(text))
        names |= set(offering_mod.mention_names(text))
        if raw_text:
            names |= set(offering_mod.mention_names(raw_text))
        # 群名片可能本身就是纯数字（例如「227」「2484」）。这类短数字是
        # 游戏显示名，不是 QQ 号；不能当占位符直接丢掉，否则会退化成
        # 「最近收竿」猜测，同群多号时极易认错人。
        names = {
            n for n in names
            if n and (not n.isdigit() or len(n) <= 4)
        }
        if not names and not fallback_any:
            return ""
        now = time.time()
        cands: list[tuple[int, int, float, str]] = []
        for uin in self._local_uins():
            st = self._accounts.get(uin) or {}
            rank = self._name_match_rank(uin, group_id, names) if names else None
            if (st.get("phase") == PHASE_WAIT_BITE and st.get("last_cast_group")
                    and str(st["last_cast_group"]) != str(group_id)):
                continue
            if rank is None:
                if not fallback_any:
                    continue
                if not self._account_in_group(uin, group_id):
                    continue
                cast_group = str(st.get("last_cast_group") or "")
                if cast_group and cast_group != str(group_id or ""):
                    continue
                last = float(st.get("last_cast_ts") or 0)
                if not last or now - last > 1800:
                    continue
            waiting = str(st.get("phase") or "") == PHASE_WAIT_BITE
            last = float(st.get("last_cast_ts") or 0)
            # 群名片命中优先于 QQ 昵称，最后才是消息里学到的抛竿名字。
            cands.append(
                (rank if rank is not None else 3, 0 if waiting else 1, -last, uin)
            )
        if not cands:
            return ""
        cands.sort()
        return cands[0][3]

    def _pick_unattributed_bite_owner(self, group_id: str) -> str:
        """完全没有 @ 的咬钩播报：选一个等得最久、正在本群等咬钩的号。"""
        cands: list[tuple[float, str]] = []
        for uin in self._local_uins():
            st = self._accounts.get(uin) or {}
            if str(st.get("phase") or "") != PHASE_WAIT_BITE:
                continue
            cast_group = str(st.get("last_cast_group") or "")
            if cast_group:
                if cast_group != str(group_id):
                    continue
            elif str(group_id) != self.group_b:
                continue
            cands.append((float(st.get("last_cast_ts") or 0), uin))
        if not cands:
            return ""
        cands.sort(key=lambda row: (row[0], row[1]))
        return cands[0][1]

    def _claim_text_command(self, event, group_id: str, sender: str,
                            text: str, ttl: float = 10.0) -> bool:
        """文本指令只允许一个 hub 副本执行（不同实例的 message_id 不同）。"""
        try:
            mid = str(getattr(event.message_obj, "message_id", "") or "")
        except Exception:  # noqa: BLE001
            mid = ""
        return self._claim_event(
            f"cmd:{group_id}:{sender}:{self._normalize_event_text(event, text)}",
            ttl=ttl,
            self_id=str(event.get_self_id() or ""),
            mid=mid,
        )
