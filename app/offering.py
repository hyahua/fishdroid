"""献祭数据采集与统计（只观察，不发消息）。

游戏机制（由 5 天日志里的 263 次献祭归纳）：

  提示变体 A「> (献上贡品)」——紫色火精灵
      结算恒为正体力（+1~+30，均值约 +20），灵视少量
  提示变体 B「> （献上你的贡品，或者…成为贡品。）」——幽影
      结算恒为「不可知的变化」，掉体力（-29~-192，均值约 -95），灵视大量（+151~+497）

  流程：提示（@某人）→ 该人回一条消息（供奉词）→ 结算消息（体力 / 灵视 / 偶尔物品）

结论（184 组样本）：供奉词用什么对结果没有影响，提示变体才是决定性的。
所以本模块的价值在于「积累样本、持续验证」，并把每天的统计留存下来。

幽影跳过（2026-11-05，账号级 `offering_skip_shade`，默认关）：
  遇到 shade 提示不回复供奉词，pending 标记 skipped；游戏超时 @
  「什么也没有发生……幽影消散了」后落 tier=跳过 并清 pending。
  玩家没勾选时，幽影仍按原逻辑自动上供。跳过期间暂停该账号的全部发送
  （自动和手动），避免抛竿/背包等消息被游戏当成贡品；超时消散后恢复。

记录格式（JSONL，一天一行一条）：
    {"date":"2026-10-25","ts":1761400773,"group":"20001",
     "uin":"10001","variant":"shade","answer":"1",
     "stamina":-138,"spirit":396,"karma":null,"item":null,"tier":"不可知"}
"""
from __future__ import annotations

from functools import lru_cache

import asyncio
import json
import re
import time
from pathlib import Path
from typing import Any

from .components import At, Plain, Reply
from .config import PLUGIN_NAME
from .event import mention_text, numeric_mentions
from .logutil import diag, logger
from .state import DATA_ROOT, PHASE_COOLDOWN, PHASE_IDLE, new_account_state
from .flow8 import controls

from .flow8.offering_text import (
    CONTROL_ANSWER_PREFIXES,
    FIRE_PROMPT_MARKER,
    NO_RESPONSE_MARKERS,
    NO_RESPONSE_TIER,
    OFFERING_NARRATIVE,
    PROMPT_MARKERS,
    REEL_INFER_WINDOW,
    RE_AT_ANGLE,
    RE_AT_BRACKET,
    RE_AT_CQ,
    RE_AT_MD_PARAM,
    RE_AT_NAME,
    RE_AT_NAME_QQ,
    RE_AT_PREFIX,
    RE_AT_PREFIX_DIGITS,
    RE_AT_SIMPLE,
    RE_AT_TAG,
    RE_AT_TINYID,
    RE_CQ_AT_TRUNC,
    RE_CQ_REPLY,
    RE_ITEM,
    RE_KARMA,
    RE_KEY_AT,
    RE_MENTION_MD,
    RE_MENTION_MD_NAME,
    RE_MENTION_PLAIN,
    RE_MENTION_PLAIN_NAME,
    RE_SPIRIT,
    RE_STAMINA_GAIN,
    RE_STAMINA_LOSS,
    SHADE_HOLD_TTL,
    SHADE_PROMPT_MARKER,
    SKIPPED_TIER,
    VARIANT_LABEL,
    _RESULT_HINTS,
    _cached_settlement,
    _looks_like_offering_result,
    _parse_settlement,
    _repair_answer,
    answer_key,
    clean_answer,
    detect_tier,
    detect_variant,
    detect_variant_info,
    is_control_answer,
    item_name_from_text,
    mention_names,
    mentions_from_text,
    parse_settlement,
    pretty_answer,
    rankable_answer,
    repair_daily_archive,
    repair_records,
)
from .flow8.offering_book import OfferingBook


class OfferingMixin:
    """Main 侧的献祭接入钩子（观察/上供/统计队列），与 OfferingBook 同域。"""

    def _offering_book(self):
        """懒加载献祭记录器（数据落在 data/ 下，跨重启保留）。"""
        book = self._offering_book_obj
        if book is None:
            book = OfferingBook(
                DATA_ROOT,
                keep_days=int(self._get("offering_keep_days", 30) or 30),
                enabled=bool(self._get("offering_record", True)),
                bot_name=str(self._get("game_bot_name", "") or ""),
            )
            self._offering_book_obj = book
            diag(
                "book.init",
                "INFO",
                enabled=book.enabled,
                keep_days=book.keep_days,
                bot_name=book.bot_name,
            )
        else:
            # 面板改 offering_record/keep_days 后无需重启：每次取用时同步
            book.enabled = bool(self._get("offering_record", True))
            book.keep_days = max(1, int(self._get("offering_keep_days", 30) or 30))
            book.bot_name = str(self._get("game_bot_name", "") or "")
        return book

    def _log_event_for(self, target_uin: str, text: str, evt: str | None = None, **fields) -> None:
        """把事件记到指定账号的 history（多账号时避免记错号）。"""
        target = str(target_uin or "")
        current = str(self._UIN.get() or "")
        if not target or target == current:
            self._log_event(text, evt, **fields)
            return
        token = self._UIN.set(target)
        try:
            self._log_event(text, evt, **fields)
        finally:
            self._UIN.reset(token)

    # -------------------------------------------------- 幽影发送 hold

    def _shade_group_allowed(self, group_id: str) -> bool:
        """幽影提示只认群 A / 群 B；其他钓鱼群只采集，不建立 hold。"""
        gid = str(group_id or "").strip()
        if not gid:
            return False
        return gid in {
            str(self.group_a or "").strip(),
            str(self.group_b or "").strip(),
        }

    def _shade_hold_snapshot(self, uin: str | None = None) -> dict | None:
        """当前账号的 state hold 快照（不做过期清理）。"""
        target = str(uin or self._UIN.get() or self._default_uin or "")
        if not target:
            return None
        acc = self._accounts.get(target)
        hold = acc.get("shade_hold") if isinstance(acc, dict) else None
        return hold if isinstance(hold, dict) else None

    def _set_shade_hold(
        self,
        uin: str,
        group_id: str,
        target: str | None = None,
        *,
        prompt_ts: float | None = None,
        message_id: str = "",
        prompt_text: str = "",
        source: str = "prompt",
    ) -> dict | None:
        """建立/延长账号级幽影 hold；独立于 OfferingBook，重启后仍生效。"""
        owner = str(target or uin or "")
        if not owner:
            return None
        now = time.time() if prompt_ts is None else float(prompt_ts)
        until = now + SHADE_HOLD_TTL
        acc = self._accounts.setdefault(owner, new_account_state())
        old = acc.get("shade_hold") if isinstance(acc.get("shade_hold"), dict) else None
        if old and float(old.get("until") or 0) > until:
            until = float(old["until"])
        hold = {
            "group": str(group_id or ""),
            "target": owner,
            "since": float(old.get("since") if old else now),
            "until": until,
            "prompt_ts": now,
            "prompt_tail": str(prompt_text or "")[-120:],
            "message_id": str(message_id or ""),
            "source": source,
        }
        acc["shade_hold"] = hold
        controls.offering_prompt(self, owner, group_id, "shade")
        self._save_state(force=True)
        active_before = bool(old and float(old.get("until") or 0) > time.time())
        if not active_before:
            self._log_event_for(
                owner,
                f"[献祭] 幽影等待开始（{owner}，群 {group_id}）",
                evt="hold.on",
                uin=owner,
                gid=group_id,
                target=owner,
                since=hold["since"],
                until=until,
                mid=message_id,
                prompt_tail=hold["prompt_tail"],
            )
        else:
            diag("hold.extend", "DEBUG", uin=owner, gid=group_id, until=until)
        return hold

    def _clear_shade_hold(self, uin: str | None = None, reason: str = "manual") -> bool:
        target = str(uin or self._UIN.get() or self._default_uin or "")
        if not target:
            return False
        acc = self._accounts.get(target)
        hold = acc.get("shade_hold") if isinstance(acc, dict) else None
        if not isinstance(hold, dict):
            return False
        acc["shade_hold"] = None
        controls.offering_end(self, target, hold.get("group"), "skip")
        self._save_state(force=True)
        elapsed = max(0.0, time.time() - float(hold.get("since") or 0))
        self._log_event_for(
            target,
            f"[献祭] 幽影等待结束（{reason}）",
            evt="hold.off",
            uin=target,
            gid=hold.get("group"),
            target=target,
            elapsed=round(elapsed, 1),
            reason=reason,
        )
        return True

    def _expire_shade_holds(self) -> None:
        """定期清理过期 hold；主循环每轮调用。"""
        now = time.time()
        for uin, acc in list(self._accounts.items()):
            hold = acc.get("shade_hold") if isinstance(acc, dict) else None
            if isinstance(hold, dict) and float(hold.get("until") or 0) <= now:
                self._clear_shade_hold(uin, "expired")

    def _restore_shade_holds(self) -> None:
        """启动时恢复未过期 hold，避免重启后第一轮直接抛竿。"""
        now = time.time()
        for uin in self._all_uins():
            hold = self._shade_hold_snapshot(uin)
            if not isinstance(hold, dict):
                continue
            if hold.get("source") == "observe_current_fallback":
                self._clear_shade_hold(uin, "legacy_unverified")
                continue
            if float(hold.get("until") or 0) <= now:
                self._clear_shade_hold(uin, "expired")
                continue
            diag(
                "hold.restore",
                "INFO",
                uin=uin,
                gid=hold.get("group"),
                until=hold.get("until"),
                remaining=round(float(hold.get("until") or now) - now, 1),
            )

    def shade_hold_snapshot(self, uin: str | None = None) -> dict | None:
        """给 WebUI/导出用的 hold 快照（带剩余秒数）。"""
        hold = self._shade_hold_snapshot(uin)
        if not isinstance(hold, dict):
            return None
        now = time.time()
        return {
            **hold,
            "active": float(hold.get("until") or 0) > now,
            "remaining": max(0.0, float(hold.get("until") or 0) - now),
        }


    # -------------------------------------------------- 钓鱼群登记

    def _note_fishing_group(self, group_id: str) -> None:
        """记住游戏机器人出现过的群（/祭品 权限与跨群采集的依据）。"""
        group_id = str(group_id or "")
        if not group_id:
            return
        # 新群/老群都尝试补一次成员名单（内部 30 分钟节流），
        # 后续只给 @群名片 的咬钩/献祭提示才能映射到真实 QQ。
        self._ensure_roster_refresh(group_id)
        state = self._state
        groups = state.get("fishing_groups")
        if not isinstance(groups, list):
            groups = []
        if group_id in groups:
            return
        groups.append(group_id)
        state["fishing_groups"] = groups
        self._save_state()
        self._log_event(f"[献祭] 发现钓鱼群 {group_id}（/祭品 已可用）")


    def _is_fishing_group(self, group_id: str) -> bool:
        group_id = str(group_id or "")
        if not group_id:
            return False
        groups = self._state.get("fishing_groups")
        if isinstance(groups, list) and group_id in [str(g) for g in groups]:
            return True
        # 历史献祭记录里出现过的群也算（升级/重启后无需等机器人再说话）
        cache = self._seed_group_cache
        if cache is None:
            try:
                cache = self._offering_book().known_groups()
            except Exception as e:  # noqa: BLE001
                logger.debug(f"[{PLUGIN_NAME}] 读取历史钓鱼群失败: {type(e).__name__}: {e}")
                cache = set()
            self._seed_group_cache = cache
        return group_id in cache


    def _seed_fishing_groups(self) -> None:
        """启动时预读历史献祭记录里的群，避免第一次 /祭品 才做文件 IO。"""
        try:
            groups = self._offering_book().known_groups()
        except Exception as e:  # noqa: BLE001
            logger.debug(f"[{PLUGIN_NAME}] 回填钓鱼群失败: {type(e).__name__}: {e}")
            return
        self._seed_group_cache = groups
        if groups:
            logger.info(f"[{PLUGIN_NAME}] 历史献祭记录覆盖 {len(groups)} 个钓鱼群")


    @staticmethod
    def _message_full_text(event, *, preserve_space: bool = False) -> str:
        """按消息段拼出完整文本（含 @）：At → @QQ、Plain → 文本、Reply → 跳过。

        供奉词里「@机器人 999」「@机器人」和「999」是三种不同的话，
        只取 Plain 段会把 @ 丢掉、把前两种混进第三种，所以这里保留 @。
        """
        parts: list[str] = []
        try:
            comps = list(event.get_messages())
            plain_text = "".join(
                c.text for c in comps if isinstance(c, Plain)
            )
            # 文本/markdown 里已经带了这个 @ 的精简形态（例如 at_tinyid=QQ），
            # 就不要再把兜底补出来的 synthetic At 追加到末尾；否则会拼成
            # 「[@bot](...) 123@QQ」，answer_kind 也会被误判成 none。
            in_text = set(mentions_from_text(plain_text))
            for comp in comps:
                if isinstance(comp, At):
                    qq = str(comp.qq or "").strip()
                    if getattr(comp, "synthetic", False) and qq and (qq in in_text or qq in numeric_mentions(plain_text)):
                        continue
                    parts.append(f"@{qq}")
                elif isinstance(comp, Plain):
                    parts.append(comp.text)
        except Exception:  # noqa: BLE001
            return (event.message_str or "").strip()
        if preserve_space:
            return "".join(parts) or (event.message_str or "")
        text = "".join(parts).strip()
        # 把 markdown/CQ 的 @ 形态统一成 @QQ，并去掉引用等元数据。
        return clean_answer(text) or (event.message_str or "").strip()


    def _local_uins(self) -> set[str]:
        try:
            return {str(u) for u in self._all_uins() if str(u)}
        except Exception:  # noqa: BLE001
            return set()

    def _account_groups(self, uin: str) -> set[str]:
        """该账号配置/运行状态里出现过的群。"""
        groups: set[str] = set()
        for key in ("group_a", "group_b"):
            try:
                val = self._acc_get_for(str(uin), key, self._get(key, ""))
            except Exception:  # noqa: BLE001
                val = self._get(key, "")
            if val:
                groups.add(str(val))
        st = self._accounts.get(str(uin)) or {}
        fishing = st.get("fishing_groups")
        if isinstance(fishing, list):
            groups.update(str(g) for g in fishing if g)
        return {g for g in groups if g}

    def _account_in_group(self, uin: str, group_id: str) -> bool:
        return str(group_id or "") in self._account_groups(uin)

    def _learn_mention_names(self, group_id: str, event, text: str = "") -> None:
        """从「数字 At/纯 @QQ + 显示名」的消息里学习 群名片/昵称 → QQ。

        游戏偶尔只给 markdown 显示名，昵称/群名片缓存又可能为空；这条消息
        只要同时带了数字 At 和显示名，就记下来，下一条献祭/咬钩提示即可按名字认人。
        """
        try:
            mentioned = [str(u) for u in self._all_mentioned(event)]
        except Exception:  # noqa: BLE001
            mentioned = []
        names: set[str] = set()
        sources: list[str] = [str(text or "")]
        for attr in ("message_str",):
            try:
                sources.append(str(getattr(event, attr, "") or ""))
            except Exception:  # noqa: BLE001
                pass
        try:
            sources.append(str(getattr(event.message_obj, "raw_message", "") or ""))
        except Exception:  # noqa: BLE001
            pass
        try:
            sources.append(self._message_full_text(event))
        except Exception:  # noqa: BLE001
            pass
        # At 组件缺失时，markdown/CQ 里的数字也能当目标
        numeric: list[str] = list(mentioned)
        for source in sources:
            for uin in mentions_from_text(source):
                if uin not in numeric:
                    numeric.append(uin)
        for source in sources:
            names |= set(mention_names(source))
        names = {
            n for n in names
            if n and len(n) <= 40
            and (not n.isdigit() or len(n) <= 4)
        }
        if not names:
            return
        try:
            from . import parser as parser_mod

            is_cast = parser_mod.is_cast_notice(str(text or ""))
        except Exception:  # noqa: BLE001
            is_cast = False
        target = ""
        local_uins = self._local_uins()
        if len(numeric) == 1:
            candidate = numeric[0]
            if candidate in local_uins or (
                candidate.isdigit() and len(candidate) >= 5
            ):
                target = candidate
        if not target:
            # 抛竿提示通常紧跟我们自己的抛竿，且只 @ 群名片/显示名。
            # 这时按「本群最近抛竿」反推落点，把显示名缓存成群名片；
            # 只有唯一候选才认，避免同群多号同时抛竿时写错。
            if not is_cast:
                return
            now = time.time()
            cands: list[tuple[float, str]] = []
            for uin in local_uins:
                st = self._accounts.get(str(uin)) or {}
                if str(st.get("last_cast_group") or "") != str(group_id or ""):
                    continue
                last = float(st.get("last_cast_ts") or 0)
                if not last or now - last > 20:
                    continue
                # 每条抛竿只允许第一条「开始抛竿」提示学习名片；同批到达的
                # 其他玩家播报（常见 @2373名字）不能反复覆盖本号名片。
                if float(st.get("cast_notice_learned_cast_ts") or 0) == last:
                    continue
                cands.append((last, str(uin)))
            if len(cands) != 1:
                return
            target = cands[0][1]
        # 群名片：拿到目标本地号后，把这次 @ 显示名记到该号在该群的卡片缓存。
        # 注意：抛竿提示经常延迟到达，而“最近抛竿”可能已经是另一个号。
        # 不能覆盖已有名片，也不能把另一个本地号的名字抢过来。
        if target in local_uins:
            st = self._accounts.get(str(target)) or {}
            cards = st.setdefault("group_cards", {})
            if isinstance(cards, dict):
                gid = str(group_id or "")
                card_name = next(iter(sorted(names)))
                existing = str(cards.get(gid) or "").replace("\u200b", "").strip()
                nick = str(st.get("nickname") or "").replace("\u200b", "").strip()
                if existing and existing != card_name and nick != card_name:
                    return
                for other in local_uins:
                    if str(other) == str(target):
                        continue
                    if card_name in self._account_names_for_group(str(other), gid):
                        return
                if existing != card_name:
                    cards[gid] = card_name
                    logger.info(
                        f"[account] {target} 群{group_id} 名片：{card_name}"
                    )
            if is_cast:
                st["cast_notice_learned_cast_ts"] = float(
                    st.get("last_cast_ts") or 0
                )
            self._save_state()
        cache = getattr(self, "_learned_group_names", None)
        if not isinstance(cache, dict):
            cache = {}
            self._learned_group_names = cache
        slot = cache.setdefault(str(group_id or ""), {})
        if not isinstance(slot, dict):
            slot = {}
            cache[str(group_id or "")] = slot
        for name in names:
            slot[name] = target
        if len(slot) > 500:
            for key in list(slot)[:-500]:
                slot.pop(key, None)

    def _account_names_for_group(self, uin: str, group_id: str) -> set[str]:
        """这个号在这个群可能被 @ 的名字：QQ 昵称 + 群名片 + 学到的名字。"""
        st = self._accounts.get(str(uin)) or {}
        names: set[str] = set()
        nick = str(st.get("nickname") or "").replace("\u200b", "").strip()
        if nick:
            names.add(nick)
        try:
            display = str(self._acc_get_for(str(uin), "display_name", "") or "")
        except Exception:  # noqa: BLE001
            display = ""
        display = display.replace("\u200b", "").strip()
        if display:
            names.add(display)
        cards = st.get("group_cards") or {}
        if isinstance(cards, dict):
            for key in (str(group_id or ""), "*", ""):
                val = cards.get(key)
                if not isinstance(val, str):
                    continue
                val = val.replace("\u200b", "").strip()
                if val:
                    names.add(val)
        learned = getattr(self, "_learned_group_names", {}).get(str(group_id or ""), {})
        if isinstance(learned, dict):
            for name, target in learned.items():
                if str(target) == str(uin):
                    names.add(str(name))
        return names

    def _roster_names_for(self, group_id: str) -> dict[str, str]:
        m = getattr(self, "_group_rosters", {}).get(str(group_id or ""))
        return m if isinstance(m, dict) else {}

    def _roster_uin_for_name(self, group_id: str, name: str) -> str:
        """群成员名单里按群名片/昵称找 QQ；歧义或找不到返回空。"""
        value = (
            str(name or "")
            .replace("\u200b", "")
            .replace("\\", "")
            .strip()
            .lstrip("@")
            .strip()
        )
        if not value:
            return ""
        roster = self._roster_names_for(group_id)
        if not roster:
            return ""
        exact = roster.get(value)
        if exact:
            return str(exact)
        base = re.split(r"[（(]", value, 1)[0].strip()
        if base:
            exact = roster.get(base)
            if exact:
                return str(exact)
        hits: set[str] = set()
        for rname, uin in roster.items():
            if not uin:
                continue
            rn = str(rname or "").replace("\u200b", "").replace("\\", "").strip()
            if not rn:
                continue
            if rn == base or rn == value:
                return str(uin)
            if rn.startswith(base or value) or (base and base.startswith(rn)):
                hits.add(str(uin))
        if len(hits) == 1:
            return next(iter(hits))
        return ""

    def _record_targets_for(
        self, group_id: str, prompt_text: str, event, mentioned: list[str],
        local_targets: list[str],
    ) -> list[str]:
        """给 OfferingBook 用的目标：本地号 + 真实数字 QQ + 群成员名单里的远端名字。"""
        targets: list[str] = []

        def add(value: object) -> None:
            uin = str(value or "").strip()
            if uin and uin not in targets:
                targets.append(uin)

        for uin in local_targets:
            add(uin)
        for uin in mentioned:
            value = str(uin or "").strip()
            # 3 位占位号（@227）不是真 QQ；真 QQ 至少 5 位
            if value.isdigit() and len(value) >= 5:
                add(value)
        # markdown/CQ 里的数字 QQ 可能没有 At 组件（at_tinyid= / uin= / qq=）。
        # 远端玩家也要能进 OfferingBook，不能只靠 group_a/b 的本地号。
        numeric_sources = [prompt_text or ""]
        try:
            numeric_sources.append(str(getattr(event.message_obj, "raw_message", "") or ""))
        except Exception:  # noqa: BLE001
            pass
        try:
            numeric_sources.append(str(getattr(event, "message_str", "") or ""))
        except Exception:  # noqa: BLE001
            pass
        for source in numeric_sources:
            for value in mentions_from_text(source):
                value = str(value or "").strip()
                if value.isdigit() and len(value) >= 5:
                    add(value)
        names: set[str] = set(mention_names(prompt_text or ""))
        try:
            names |= set(mention_names(str(getattr(event.message_obj, "raw_message", "") or "")))
        except Exception:  # noqa: BLE001
            pass
        try:
            names |= set(mention_names(str(getattr(event, "message_str", "") or "")))
        except Exception:  # noqa: BLE001
            pass
        for name in names:
            uin = self._roster_uin_for_name(group_id, name)
            if uin:
                add(uin)
        return targets

    def _ensure_roster_refresh(self, group_id: str) -> None:
        """后台补一次群成员名单；当前消息不等，下一次提示就能用上。"""
        gid = str(group_id or "")
        if not gid.isdigit():
            return
        now = time.time()
        if now - float(getattr(self, "_roster_ts", {}).get(gid) or 0) < 1800:
            return
        if now - float(getattr(self, "_roster_try_ts", {}).get(gid) or 0) < 60:
            return
        if gid in getattr(self, "_roster_loading", set()):
            return
        self._roster_try_ts[gid] = now
        try:
            asyncio.get_running_loop().create_task(self.refresh_group_roster(gid))
        except RuntimeError:
            pass

    async def refresh_group_roster(self, group_id: str, uin: str | None = None,
                                   hub=None) -> bool:
        """拉取一个群的成员名单，缓存 card/nickname → user_id。"""
        gid = str(group_id or "")
        if not gid.isdigit():
            return False
        loading = getattr(self, "_roster_loading", set())
        if gid in loading:
            return False
        def _connected(value: Any) -> bool:
            try:
                return bool(value.status().get("connected"))
            except Exception:  # noqa: BLE001
                return False

        if hub is None:
            target_uin = str(uin or self._UIN.get() or "")
            hub = getattr(self, "hubs", {}).get(target_uin)
            if hub is None or not _connected(hub):
                hub = None
                for other_uin, other in (getattr(self, "hubs", {}) or {}).items():
                    if _connected(other):
                        hub = other
                        uin = other_uin
                        break
        if hub is None:
            return False
        self._roster_loading.add(gid)
        try:
            res = await hub.send_action(
                "get_group_member_list",
                {"group_id": int(gid)},
                self_id=str(uin or getattr(hub, "uin", "") or ""),
                timeout=6,
            )
            data = (res or {}).get("data") or []
            if not isinstance(data, list):
                return False
            roster: dict[str, str] = {}
            for member in data:
                if not isinstance(member, dict):
                    continue
                member_uin = str(
                    member.get("user_id") or member.get("uin") or ""
                ).strip()
                if not member_uin:
                    continue
                for key in ("card", "nickname"):
                    name = str(member.get(key) or "").replace("\u200b", "").strip()
                    if not name:
                        continue
                    if name in roster and roster[name] != member_uin:
                        roster[name] = ""  # 同名歧义：宁可不认
                    else:
                        roster[name] = member_uin
            if not roster:
                return False
            self._group_rosters[gid] = roster
            self._roster_ts[gid] = time.time()
            logger.info(
                f"[offer] 群{gid} 成员名单已缓存 {len(roster)} 个名字"
            )
            return True
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"[offer] 拉取群{gid}成员名单失败：{type(exc).__name__}: {exc}")
            return False
        finally:
            self._roster_loading.discard(gid)

    def _infer_recent_action_target(
        self, group_id: str, prompt_text: str = "", *,
        action: str = "reel",
        extra_names: list[str] | None = None, fallback_any: bool = False,
    ) -> str:
        """献祭提示只 @ 昵称/群名片、没有 QQ 号时，按「名字 + 最近动作」反推。

        action="reel"：幽影提示紧跟在收竿后，用 last_reel_*；
        action="cast"：火精灵提示常紧跟抛竿，用 last_cast_*。
        名字命中的候选永远优先；fallback_any=True 时才允许按最近动作兜底。
        """
        gid = str(group_id or "")
        if not gid:
            return ""
        text = str(prompt_text or "").replace("\u200b", "").strip()
        names = set(mention_names(text))
        # mention_names 会过滤纯数字，但群名片可能就叫「227」。这里保留
        # @ 后面 1~4 位的短数字，交给 _name_match_rank 按群名片匹配。
        for m in re.finditer(r"@([^\s@]+)", text):
            token = m.group(1).strip()
            if token:
                names.add(token)
        names |= {
            str(n).replace("\u200b", "").strip().lstrip("@").strip()
            for n in (extra_names or [])
            if str(n or "").strip()
        }
        names = {
            n for n in names
            if n and (not n.isdigit() or len(n) <= 4)
        }
        if not names and not fallback_any:
            return ""
        now = time.time()
        if action == "cast":
            ts_key, group_key, window = "last_cast_ts", "last_cast_group", 180.0
        else:
            ts_key, group_key, window = "last_reel_ts", "last_reel_group", REEL_INFER_WINDOW
        cands: list[tuple[int, float, str]] = []
        for uin in self._local_uins():
            rank = self._name_match_rank(uin, gid, names) if names else None
            if rank == 0:
                # 本群群名片明确命中（如「227」）就是确定目标，不再要求
                # “刚收过竿”。提示可能延迟到达，时间过滤会把它让给别的号。
                st = self._accounts.get(uin) or {}
                last = float(st.get(ts_key) or 0)
                cands.append((0, -last, uin))
                continue
            if rank is None and not fallback_any:
                continue
            st = self._accounts.get(uin) or {}
            last = float(st.get(ts_key) or 0)
            if not last or now - last > window:
                continue
            last_group = str(st.get(group_key) or "")
            if last_group:
                if last_group != gid:
                    continue
            else:
                groups = {
                    str(self._acc_get_for(uin, "group_a", self._get("group_a", "")) or ""),
                    str(self._acc_get_for(uin, "group_b", self._get("group_b", "")) or ""),
                }
                if gid not in groups:
                    continue
            # 群名片命中优先于 QQ 昵称，最后才是消息里学到的抛竿名字。
            cands.append((rank if rank is not None else 3, -last, uin))
        if cands:
            cands.sort()
            return cands[0][2]
        return ""

    def _infer_recent_reel_target(
        self, group_id: str, prompt_text: str = "",
        extra_names: list[str] | None = None, fallback_any: bool = False,
    ) -> str:
        return self._infer_recent_action_target(
            group_id, prompt_text, action="reel",
            extra_names=extra_names, fallback_any=fallback_any,
        )

    def _infer_recent_cast_target(
        self, group_id: str, prompt_text: str = "",
        extra_names: list[str] | None = None, fallback_any: bool = False,
    ) -> str:
        return self._infer_recent_action_target(
            group_id, prompt_text, action="cast",
            extra_names=extra_names, fallback_any=fallback_any,
        )

    def _has_explicit_other_qq(
        self, event, text: str = "", mentioned: list[str] | None = None
    ) -> bool:
        """这条消息是否明确 @ 了一个非本地的真 QQ（≥5 位）。

        明确 QQ 的优先级最高：属于别人的提示不能再用同名群名片/最近动作
        反推成本地号；1~4 位占位/编号前缀不算真 QQ，仍允许本地兜底。
        """
        local = {str(u) for u in self._local_uins()}
        values = [str(u) for u in (mentioned or [])]
        try:
            values += [str(u) for u in self._all_mentioned(event)]
        except Exception:  # noqa: BLE001
            pass
        for value in values:
            if value.isdigit() and len(value) >= 5 and value not in local:
                return True
        sources = [str(text or "")]
        try:
            sources.append(str(getattr(event.message_obj, "raw_message", "") or ""))
        except Exception:  # noqa: BLE001
            pass
        try:
            sources.append(str(getattr(event, "message_str", "") or ""))
        except Exception:  # noqa: BLE001
            pass
        for source in sources:
            for value in mentions_from_text(source):
                if value.isdigit() and len(value) >= 5 and value not in local:
                    return True
        return False

    def _name_match_rank(
        self, uin: str, group_id: str, names: set[str]
    ) -> int | None:
        """昵称匹配优先级：0=群名片，1=QQ 昵称，2=消息里学到的别名。

        QQ 号本身不在这里比较：At/markdown/CQ 数字在调用前已经优先命中。
        """
        if not names:
            return None
        st = self._accounts.get(str(uin)) or {}
        cards = st.get("group_cards") or {}
        if isinstance(cards, dict):
            for key in (str(group_id or ""), "*", ""):
                card = cards.get(key)
                if isinstance(card, str):
                    card = card.replace("\u200b", "").strip()
                    if card and card in names:
                        return 0
        nick = str(st.get("nickname") or "").replace("\u200b", "").strip()
        if nick and nick in names:
            return 1
        # 群成员名单是群名片的权威来源；本号 group_cards 还没刷新时，
        # 用名单补上，避免 @yuki 这类只剩显示名的提示靠最近收竿猜。
        for name in names:
            if self._roster_uin_for_name(group_id, name) == str(uin):
                return 0
        learned = getattr(self, "_learned_group_names", {}).get(str(group_id or ""), {})
        if isinstance(learned, dict):
            for name, target in learned.items():
                if str(target) == str(uin) and str(name) in names:
                    return 2
        return None

    def _shade_identity(self, group_id: str, event, text: str) -> tuple[list[str], str]:
        """返回可核实的目标（含其他玩家）。不使用接收号、旧 pending 或最近动作。"""
        local = self._local_uins()
        native = [str(c.qq) for c in event.get_messages()
                  if isinstance(c, At) and not getattr(c, "synthetic", False)
                  and (str(c.qq) in local or (str(c.qq).isdigit() and len(str(c.qq)) >= 5))]
        if native:
            return list(dict.fromkeys(native)), "at"
        sources = [mention_text(x) for x in (
            getattr(event, "message_str", ""), getattr(event.message_obj, "raw_message", ""), text)]
        ids = [u for u in self._all_mentioned(event) if len(u) >= 5 and u.isdigit()]
        for source in sources:
            ids.extend(numeric_mentions(source))
        if ids:
            return list(dict.fromkeys(ids)), "numeric"
        names = {n for s in sources for n in mention_names(s)}
        names.update(n for s in sources for n in self._text_mention_names(s) if not n.isdigit())
        roster = self._roster_names_for(group_id)
        targets = set()
        for name in names:
            if name in roster:
                if not roster[name]:
                    return [], "ambiguous"
                targets.add(str(roster[name]))
                continue
            matches = {u for u in local if self._account_in_group(u, group_id)
                       and name in self._account_names_for_group(u, group_id)}
            if len(matches) > 1:
                return [], "ambiguous"
            targets.update(matches)
        if len(targets) == 1:
            return list(targets), "name"
        if names and not targets:
            self._ensure_roster_refresh(group_id)
        return [], "ambiguous" if targets else "unresolved"

    def _shade_targets_for(
        self, group_id: str, prompt_text: str, event, mentioned: list[str],
        *, fallback_recent: bool = False, variant: str = "fire",
    ) -> list[str]:
        """幽影提示可能 @ 到哪些本地账号（At/markdown/CQ/纯 @QQ 兜底）。"""
        local = self._local_uins()
        if variant == "shade":
            ids, _ = self._shade_identity(group_id, event, prompt_text)
            return [u for u in ids if u in local]
        targets = [str(u) for u in mentioned if str(u) in local]
        raw = ""
        try:
            raw = str(getattr(event.message_obj, "raw_message", "") or "")
        except Exception:  # noqa: BLE001
            raw = ""
        if not targets:
            sources = [raw, prompt_text]
            try:
                sources.append(str(getattr(event, "message_str", "") or ""))
            except Exception:  # noqa: BLE001
                pass
            try:
                # 不经过 clean_answer：保留 markdown 里的 at_tinyid / CQ:at
                sources.append(self._message_full_text(event))
            except Exception:  # noqa: BLE001
                pass
            for source in sources:
                for u in mentions_from_text(source):
                    if u in local and u not in targets:
                        targets.append(u)
        if not targets:
            for u in re.findall(r"@(\d{3,12})", prompt_text):
                if u in local and u not in targets:
                    targets.append(u)
        if not targets:
            # 群名片/昵称优先查群成员名单（跨 hub 共享缓存）。很多游戏提示
            # 只给 @yuki 这种显示名，单靠本号 group_cards 会漏；名单能直接
            # 映射到真实 QQ，也不会被最近收竿带到错误的号。
            roster_names: list[str] = []
            for source in (raw, prompt_text):
                if source:
                    roster_names += mention_names(source)
            try:
                roster_names += mention_names(str(getattr(event, "message_str", "") or ""))
            except Exception:  # noqa: BLE001
                pass
            roster_names = list(dict.fromkeys(n for n in roster_names if n))
            remote_hit = False
            for name in roster_names:
                ru = self._roster_uin_for_name(group_id, name)
                if not ru:
                    continue
                if ru in local:
                    if ru not in targets:
                        targets.append(ru)
                else:
                    remote_hit = True
            if remote_hit and not targets:
                return targets
            if roster_names and not targets:
                # 名单还没拉到：后台补一次，下一次同名提示就能解析。
                self._ensure_roster_refresh(group_id)
        if not targets and self._has_explicit_other_qq(event, prompt_text, mentioned):
            # 明确 @ 的是别人的真 QQ：献祭也属于别人，不能按名字/最近动作抢。
            return targets
        if not targets:
            # 提示只 @ 昵称/群名片、没有任何数字时：按「刚在这个群收过竿」反推。
            # raw_message/message_str 里可能还有 markdown 显示名（clean_answer 会丢）。
            extra_names: list[str] = []
            try:
                extra_names += mention_names(
                    str(getattr(event.message_obj, "raw_message", "") or "")
                )
            except Exception:  # noqa: BLE001
                pass
            try:
                extra_names += mention_names(str(getattr(event, "message_str", "") or ""))
            except Exception:  # noqa: BLE001
                pass
            # 游戏的 markdown 占位 @227/@449 不是真 QQ；也有 `@2484回流或者循环`
            # 这种「4 位编号前缀 + 名字、后面无空格」的显示名。两者都按最近
            # 动作反推；10 位真 QQ 不会被 1~4 位规则截断。
            placeholder = bool(re.search(r"@\d{1,4}(?!\d)", prompt_text or ""))
            # 仅火精灵允许按占位符回退到最近操作。
            inferred = self._infer_recent_reel_target(
                group_id, prompt_text, extra_names=extra_names,
                fallback_any=(fallback_recent or placeholder),
            )
            if inferred:
                targets.append(inferred)
        if not targets:
            cur = str(self._UIN.get() or "")
            if cur in local:
                try:
                    at_me = self._at_me(event)
                except Exception:  # noqa: BLE001
                    at_me = False
                try:
                    pending = self._offering_book().has_pending_for(group_id, cur)
                except Exception:  # noqa: BLE001
                    pending = False
                if at_me or pending:
                    targets.append(cur)
        return list(dict.fromkeys(targets))

    def _clear_holds_on_offering_end(
        self, group_id: str, mentioned: list[str], event, text: str, reason: str
    ) -> None:
        """只在游戏明确超时（幽影消散）时释放跳过幽影的 hold。

        跳过幽影期间没有发出供奉词，所以普通结算消息（例如另一场火精灵）
        不能提前放行；必须等「什么也没有发生……幽影消散」后再继续抛竿。
        """
        if reason != "timeout" or ("幽影" not in text and ("精灵" in text or "不再理你" in text)):
            return
        ids, _ = self._shade_identity(group_id, event, text)
        waiting = [u for u in self._local_uins()
                   if (self._shade_hold_snapshot(u) or {}).get("group") == group_id]
        # 无称呼的幽影消散广播仅在单一等待者时兜底。
        if not ids and not mentioned and "幽影消散" in text and len(waiting) == 1:
            raw = str(getattr(event.message_obj, "raw_message", "") or "")
            if "@" not in mention_text(text + raw):
                ids = waiting
        for uin in waiting:
            if uin in ids:
                self._clear_shade_hold(uin, reason)

    @staticmethod
    def _looks_like_control_command(text: str) -> bool:
        """本地账号发的自动控制指令，不能当供奉词写进 pending。"""
        return is_control_answer(text)

    def _observe_offering(self, group_id: str, sender: str, text: str, event) -> bool | None:
        """把这条群消息喂给献祭记录器；只记录，不发言。

        所有群都会调用；多账号同群时按「群 + 发送者 + message_id」做 5 秒去重，
        避免同一次献祭被写两条记录。

        重要：跳过幽影的 hold 必须在 offering_record 检查之前建立。即使关闭
        献祭记录、没有 pending、没有 message_id，也要暂停发送。
        """
        is_bot = sender == self.game_bot
        try:
            mentioned = [str(u) for u in self._all_mentioned(event)]
        except Exception:  # noqa: BLE001
            mentioned = []
        raw_full = self._message_full_text(event, preserve_space=True)
        full = clean_answer(raw_full) or (event.message_str or "").strip()
        mid = ""
        try:
            mid = str(getattr(event.message_obj, "message_id", "") or "")
        except Exception:  # noqa: BLE001
            mid = ""

        prompt_full = clean_answer(full or text)
        variant, variant_src = detect_variant_info(prompt_full or text)
        settlement = parse_settlement(text)
        is_end_text = bool(settlement) or any(
            marker in text for marker in NO_RESPONSE_MARKERS
        )
        # 同一条提示可能先以原生 @ 到达，稍后又以昵称重放。
        # 在目标解析前去重，防止后来的副本重建已结束的 hold 或清空答案。
        if is_bot and mid and mid not in ("0", "-1") and (variant or is_end_text):
            phase = "end" if is_end_text else variant
            if not self._claim_event(f"offer_id:{group_id}:{sender}:{phase}:{mid}",
                                     ttl=SHADE_HOLD_TTL):
                return False
        # 幽影及超时用严格归属，其他献祭保留原采集规则。
        local_targets: list[str] = []
        is_shade = is_bot and variant == "shade" and not is_end_text
        timeout = is_bot and any(marker in text for marker in NO_RESPONSE_MARKERS)
        if is_shade or timeout:
            shade_ids, evidence = self._shade_identity(group_id, event, text)
            local = self._local_uins()
            local_targets = [u for u in shade_ids if u in local]
        elif is_bot:
            try:
                local_targets = self._shade_targets_for(
                    group_id, prompt_full or text, event, mentioned,
                    fallback_recent=(variant == "shade"), variant=(variant or "fire"),
                )
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"[{PLUGIN_NAME}] 献祭目标解析失败: {type(exc).__name__}: {exc}")
                local_targets = []
        # OfferingBook 的目标范围更大：除了本地号，还要记录远端玩家（群成员名单）。
        record_targets: list[str] = []
        if is_shade or timeout:
            record_targets = shade_ids
        elif is_bot:
            try:
                record_targets = self._record_targets_for(
                    group_id, prompt_full or text, event, mentioned, local_targets
                )
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"[{PLUGIN_NAME}] 献祭记录目标解析失败: {type(exc).__name__}: {exc}")
                record_targets = list(local_targets)
        if is_bot and not record_targets and (variant or is_end_text):
            # 当前消息认不到目标：后台拉一次群成员名单，下一条同类提示就能用
            self._ensure_roster_refresh(group_id)
        shade_targets = [
            u for u in local_targets if is_shade and group_id in {
                str(self._acc_get_for(u, "group_a", "")), str(self._acc_get_for(u, "group_b", ""))
            }
        ]
        # 同一条群消息会被 10 个 hub 各投递一次；这里按「群+发送者+目标+文本」
        # claim 一次，既避免 10 次 hold.extend，也避免同一次献祭写 10 条记录。
        # 注意：claim 只挡同一群的重复投递，不按账号/群隔离献祭记录。
        target_key = ",".join(sorted(record_targets)) if record_targets else "-"
        # 跨账号的副本在下方去重之前登记引用别名，不重建提示或延长暂停。
        if is_bot and variant and mid and mid not in ("0", "-1") and self._offering_book_obj:
            for owner in record_targets:
                self._offering_book_obj.note_prompt_alias(group_id, owner, variant, mid)
        observe_claim = f"observe:{group_id}:{sender}:{target_key}:{self._event_fingerprint(event, text, target_key)}"
        if not self._claim_event(
            observe_claim, ttl=5.0,
            self_id=str(event.get_self_id() or ""), mid=mid,
        ):
            return
        if is_bot and (variant or is_end_text) and getattr(self, "plugins", None) and self.plugins.subs:
            for owner in set(record_targets) & set(local_targets):
                self.plugins.emit("on_settlement" if is_end_text else "on_offering", owner)
        if is_shade:
            for target in shade_ids or ["-"]:
                is_local = target in local_targets
                scope = "local" if is_local else ("unknown" if target == "-" else "remote")
                skip = target in shade_targets and bool(self._acc_get_for(
                    target, "offering_skip_shade", self._get("offering_skip_shade", False)))
                diag("offer.shade_seen", "INFO", scope=scope, receiver=event.get_self_id(),
                     role={"local": "本地", "remote": "其他玩家", "unknown": "归属未知"}[scope],
                     uin=target if is_local else "-", target=target, gid=group_id, mid=mid,
                     evidence=evidence, decision="hold" if skip else (
                         "normal" if target in shade_targets else "observe_only"))
                if skip:
                    self._set_shade_hold(target, group_id, target, message_id=mid,
                                         prompt_text=prompt_full or text, source="observe")

        if timeout and variant is None:
            self._clear_holds_on_offering_end(group_id, mentioned, event, text, "timeout")

        # 快捷暂停与是否记录样本无关。避免把道具回执或接收号自己的旧
        # pending 当成本次结算。没有 @ 时只接受本群唯一待结算的献祭。
        if is_bot and variant and not is_end_text:
            for target in local_targets:
                controls.offering_prompt(self, target, group_id, variant)
        elif is_bot and is_end_text and any(
            wait and wait["group"] == group_id and wait["stage"] in ("fire", "shade")
            for wait in (s.get("pause_wait") for s in self._accounts.values())
        ):
            owners, _ = self._shade_identity(group_id, event, text)
            if not owners:
                if mentioned or "@" in mention_text(raw_full + text):
                    return
                book = self._offering_book_obj
                owner = book.unique_pending_owner(group_id) if book else None
                if not owner:
                    return
                owners = [owner]
            # 记录器也只能消耗同一条明确归属的 pending，避免后续真正的结算找不到人。
            record_targets = owners
            if timeout or settlement["tier"] != "其它" or any(k in text for k in OFFERING_NARRATIVE):
                kind = ("shade" if "幽影" in text or "不可知的变化" in text else
                        "fire" if "精灵" in text else None)
                for target in owners:
                    controls.offering_end(self, target, group_id, kind)
            elif any((self._accounts.get(u, {}).get("pause_wait") or {}).get("group") == group_id
                     for u in owners):
                return

        if not bool(self._get("offering_record", True)):
            return
        book = self._offering_book()
        reply_id = ""
        if not is_bot:
            reply_id = next((str(c.id) for c in event.get_messages() if isinstance(c, Reply)), "")
            # 引用原提示的消息即使迟于结算，也可以在补全窗口内核对。
            try:
                if not reply_id and not book.has_pending_for(group_id, sender):
                    return
            except Exception:  # noqa: BLE001
                pass
            # “抛竿”交给记录器结合玩家归属、引用及结算判断。
            if self._looks_like_control_command(full or text) and clean_answer(full or text) != "抛竿":
                local_sender = sender in self._local_uins()
                pending = book._pending.get((str(group_id), str(sender)))
                if pending:
                    pending["_control"] = True
                diag("offer.skip", "INFO", reason="control_command",
                     scope="local" if local_sender else "remote",
                     receiver=event.get_self_id(), target=sender,
                     uin=sender if local_sender else "-", gid=group_id, mid=mid or "-")
                return
        now = time.time()
        key = f"{group_id}:{sender}:{self._event_fingerprint(event, text, target_key)}"
        last = self._offering_seen.get(key)
        if last is not None and now - last < 5:
            return
        self._offering_seen[key] = now
        if len(self._offering_seen) > 500:
            cutoff = now - 30
            self._offering_seen = {
                k: v for k, v in self._offering_seen.items() if v >= cutoff
            }
        answer_kind = None
        if not is_bot:
            try:
                has_at = any(isinstance(c, At) and not getattr(c, "synthetic", False)
                             for c in event.get_messages())
                # 结构化协议标记与纯文本 @QQ 分开统计。
                has_at = has_at or raw_full.lstrip().startswith(("[CQ:at,", "[@", "<at ", "[At:"))
            except Exception:  # noqa: BLE001
                has_at = False
            segments = (getattr(event, "payload", {}) or {}).get("message") or []
            if any(isinstance(seg, dict) and seg.get("type") == "face" for seg in segments):
                # 不能把带表情的消息作为可直接重发的纯文本。
                answer_kind = "face"
            elif has_at and full.startswith("@"):
                answer_kind = "at"
            elif full.startswith(("@", "＠")):
                answer_kind = "text"
            else:
                answer_kind = "none"
        if timeout and not record_targets and (mentioned or "@" in mention_text(full or text)):
            # 未知玩家的超时不能套用“无 @ 且唯一 pending”。
            return
        book_targets = record_targets
        note = book.observe(
            group_id,
            sender,
            text,
            book_targets,
            is_game_bot=is_bot,
            answer_text=raw_full,
            full_text=full,
            answer_kind=answer_kind,
            resolved=is_bot,
            prompt_id=mid if is_bot else "",
            reply_id=reply_id,
            local_sender=not is_bot and sender in self._local_uins(),
        )
        if note and is_bot and "结算 →" in note and book._buffer:
            for rec in reversed(book._buffer):
                if rec.get("group") != group_id or rec.get("uin") not in book_targets:
                    continue
                if rec.get("missing_reason"):
                    self._event("offer", rec["missing_reason"])
                break
        if note and not is_bot:
            # 仅记录空白和不可见字符的位置，不把消息正文再复制到诊断字段。
            spaces = [f"{i}:U+{ord(c):04X}" for i, c in enumerate(raw_full[:400])
                      if c.isspace() or c in "\u200b\u200c\u200d\ufeff\u2060"]
            if spaces:
                diag("offer.whitespace", "INFO", gid=group_id, mid=mid,
                     scope="local" if sender in self._local_uins() else "remote",
                     target=sender, receiver=event.get_self_id(), positions=",".join(spaces[:24]))
        if note:
            targets = (record_targets or ["-"]) if is_bot else [sender]
            local = self._local_uins()
            for target in dict.fromkeys(targets):
                scope = "local" if target in local else ("unknown" if target == "-" else "remote")
                label = {"local": "本地", "remote": "其他玩家", "unknown": "归属未知"}[scope]
                fields = dict(scope=scope, receiver=event.get_self_id(), target=target,
                              gid=group_id, sender=sender, mid=mid)
                if scope == "local":
                    self._log_event_for(target, f"[{label}] {note}", evt="offer.observe",
                                        uin=target, **fields)
                else:
                    diag("offer.observe", "INFO", uin="-", role=label, note=note, **fields)

    def _stats_text(self, days=None) -> str:
        """今天的献祭统计文本。"""
        try:
            return self._offering_book().format_summary(days=days)
        except Exception as e:  # noqa: BLE001
            logger.error(f"[{PLUGIN_NAME}] 献祭统计生成失败: {type(e).__name__}: {e}")
            return f"献祭统计读取失败：{type(e).__name__}"


    def _shade_hold_active(
        self, uin: str | None = None, group_id: str | None = None
    ) -> bool:
        """该账号是否正在等幽影超时。

        传 group_id 时只判断该群是否命中 hold；不传则按账号判断（调度/手动
        操作等没有明确群的路径仍保持账号级保守拦截）。
        """
        target = str(uin or self._UIN.get() or self._default_uin or "")
        if not target:
            return False
        hold = self._shade_hold_snapshot(target)
        if isinstance(hold, dict):
            if float(hold.get("until") or 0) > time.time():
                hold_gid = str(hold.get("group") or "").strip()
                if group_id and hold_gid and str(group_id).strip() != hold_gid:
                    return False
                return True
            self._clear_shade_hold(target, "expired")
            return False
        try:
            return self._offering_book().has_skipped_pending_for(target, group_id)
        except Exception as exc:  # noqa: BLE001
            if not getattr(self, "_hold_error_warned", False):
                self._hold_error_warned = True
                diag(
                    "hold.error",
                    "WARNING",
                    uin=target,
                    error=f"{type(exc).__name__}: {exc}",
                )
            return False


    def _hold_offering_group(self, group_id: str, seconds: float = 10.0,
                             reason: str = "prompt") -> float:
        """主群献祭期间短暂禁止抛竿；返回解禁时间。"""
        gid = str(group_id or "").strip()
        if not gid:
            return 0.0
        now = time.time()
        until = max(now + max(1.0, float(seconds)), float(self._offering_holds.get(gid) or 0))
        self._offering_holds[gid] = until
        diag(
            "offer.hold",
            "INFO",
            gid=gid,
            until=until,
            seconds=round(until - now, 1),
            reason=reason,
        )
        return until

    def _offering_hold_active(self, group_id: str) -> bool:
        gid = str(group_id or "").strip()
        if not gid:
            return False
        until = float(self._offering_holds.get(gid) or 0)
        if until <= 0:
            return False
        if until > time.time():
            return True
        self._offering_holds.pop(gid, None)
        return False

    def _clear_offering_hold(self, group_id: str, reason: str = "clear") -> None:
        gid = str(group_id or "").strip()
        old = self._offering_holds.pop(gid, None) if gid else None
        if old:
            diag("offer.hold_off", "DEBUG", gid=gid, reason=reason)


    def _stats_ready(self, group_id: str = "") -> bool:
        """现在能不能安全地发统计消息。

        白名单群里「任何消息都会收竿」，所以在等咬钩时发统计会把鱼提前收掉，
        必须等收竿 / 献上祭品这一轮结束（回到 idle/cooldown）再发。
        其他已登记的钓鱼群不会影响本号钓鱼，直接可发。
        """
        if self._shade_hold_active(group_id=group_id):
            return False
        if (
            group_id
            and group_id not in (self.group_a, self.group_b)
            and self._is_fishing_group(group_id)
        ):
            return True
        if self._state.get("phase") not in (PHASE_IDLE, PHASE_COOLDOWN):
            return False
        last = max(
            float(self._state.get("last_cast_ts") or 0),
            float(self._state.get("last_send_ts") or 0),
        )
        return time.time() - last >= 2.0


    def _offering_stats_allowed(self) -> bool:
        """统计开关：只看当前账号的 offering_stats_enabled（默认关闭）。

        5.11.2 起改为单账号配置；/fish 是管理员最高指令，不受此开关限制。
        """
        return bool(self.offering_stats_enabled)

    async def _queue_stats(self, group_id: str, sender: str = "",
                           mid: str = "") -> None:
        """/祭品：把统计排进队列，能发就立刻发，不能发就等这一轮做完。"""
        if not self._offering_stats_allowed():
            self._log_event(
                "[祭品] 统计指令已关闭（本账号 offering_stats_enabled=false）；"
                "在账号配置里打开后可用"
            )
            return
        # 同一条消息会被多个 hub 投递；只让本账号一个有权限的副本继续。
        if not self._claim_event(
            f"stats:{group_id}:{sender}",
            ttl=5.0,
            self_id=str(self._current_uin() or ""),
            mid=mid,
        ):
            return
        key = (self._current_uin(), group_id)
        # 同一群消息会被多个账号各收到一份；按群去重，只回一条
        if all(gid != group_id for _, gid in self._stats_queue):
            from .receiver_527 import INCOMING
            event = INCOMING.get()
            match = re.fullmatch(r"[/／](?:祭品|献祭)\s+(.+)", self._normalize_event_text(event, event.message_str or "")) if event else None
            if match:
                arg = match.group(1).strip()
                self._stats_days[key] = int(arg) if re.fullmatch(r"[0-9]{1,2}", arg) else 0
            self._stats_queue.append(key)
        if self._stats_ready(group_id):
            await self._flush_stats()
            return
        phase = self._state.get("phase")
        self._log_event(
            f"[祭品] {sender or '有人'} 要统计，当前 {phase}，等收竿/献上祭品做完再发"
        )


    async def _flush_stats(self) -> bool:
        """把排队的统计发出去（只发一条，避免刷屏）；按排队的账号发送。"""
        for item in list(self._stats_queue):
            uin, gid = item
            token = self._UIN.set(uin)
            try:
                if not self._offering_stats_allowed():
                    try:
                        self._stats_days.pop(item, None)
                        self._stats_queue.remove(item)
                    except ValueError:
                        pass
                    self._log_event(
                        "[祭品] 统计指令已关闭（本账号 offering_stats_enabled="
                        "false），丢弃排队中的统计"
                    )
                    continue
                if not self._stats_ready(gid):
                    continue
                try:
                    self._stats_queue.remove(item)
                except ValueError:
                    pass
                text = self._stats_text(self._stats_days.pop(item, None))
                ok = await self._send(gid, text, with_at=False, label="【祭品统计】", reason="stats")
                self._log_event(
                    f"[祭品] 统计已发到群{gid}" if ok else f"[祭品] 统计发送失败 -> 群{gid}"
                )
                return ok
            finally:
                self._UIN.reset(token)
        return False


    def _offering_fallback_word(self) -> str:
        """阈值全不达标时，用收竿的随机生成器造一个安全的供奉词。"""
        from . import reel_words

        banned = (
            "@", "抛竿", "收竿", "签到", "背包", "钓鱼记录", "护符",
            "升级鱼塘", "使用", "丢弃", "发送", "/", "／",
        )
        for _ in range(4):
            word = reel_words.pick_reel_word(self) or reel_words.random_reel_word()
            word = re.sub(r"\s+", " ", str(word or "")).strip()
            if not word or len(word) > 24:
                continue
            if word.startswith(banned):
                continue
            cleaned = clean_answer(word)
            if not cleaned or not answer_key(cleaned):
                continue
            return word
        return "献上祭品"

    @staticmethod
    def _offering_chain(answer: str, kind: str, msg_id: str) -> list:
        """按样本类型还原供奉词：真 @ 发 At 段，纯文字/无 @ 只发 Plain。"""
        chain: list = [Reply(id=str(msg_id))]
        if kind == "at":
            m = re.match(r"^@(\d{5,12})\s*(.*)$", answer, re.S)
            if m:
                chain.append(At(qq=m.group(1)))
                if m.group(2).strip():
                    chain.append(Plain(f" {m.group(2).strip()}"))
                return chain
        chain.append(Plain(answer))
        return chain


    async def _send_offering(self, group_id: str, event, text: str = "") -> None:
        """引用「献上贡品」那条消息回复，完成上供；幽影可按账号设置跳过。

        跳过分支必须在 enabled / offering_auto_reply / message_id 检查之前：
        “跳过幽影”是不发送，不是“不回复”；自动上供关闭或事件缺 ID 时也必须
        建立 hold，否则下一轮抛竿会被游戏当成供奉词。
        """
        prompt_text = str(text or getattr(event, "message_str", "") or "")
        prompt_full = clean_answer(prompt_text)
        from . import parser as parser_mod

        if parser_mod.is_cast_notice(prompt_text):
            # 钓竿描述可能含“祭品/献祭”等叙事词，绝不能当成献祭提示
            diag(
                "offer.skip",
                "DEBUG",
                gid=group_id,
                reason="cast_notice",
                text_tail=prompt_full[-80:],
            )
            return
        variant, variant_src = detect_variant_info(prompt_text)
        if variant == "shade" and not self._shade_group_allowed(group_id):
            diag(
                "offer.shade_ignored",
                "DEBUG",
                gid=group_id,
                reason="group_not_ab",
                text_tail=prompt_full[-80:],
            )
            return
        settled = parse_settlement(prompt_text)
        timeout_hit = any(marker in prompt_text for marker in NO_RESPONSE_MARKERS)
        if variant is None and (settled or timeout_hit):
            # 结算/超时文案里也可能带「贡品」，不能当成新提示再上供一次
            diag(
                "offer.non_prompt",
                "DEBUG",
                gid=group_id,
                variant="-",
                reason="settlement" if settled else "timeout",
                text_tail=prompt_full[-80:],
            )
            return

        msg_id = ""
        try:
            msg_id = str(event.message_obj.message_id or "")
        except Exception:  # noqa: BLE001
            msg_id = ""

        mentioned: list[str] = []
        try:
            mentioned = [str(u) for u in self._mentioned_uins(event)]
        except Exception:  # noqa: BLE001
            mentioned = []
        local = self._local_uins()
        if variant == "shade":
            ids, _ = self._shade_identity(group_id, event, prompt_text)
            target = next((u for u in ids if u in local), "")
        else:
            targets = self._shade_targets_for(group_id, prompt_full or prompt_text, event,
                                              mentioned, variant=variant or "fire")
            target = targets[0] if targets else ""
        if not target or target not in local:
            # 别人的献祭只采集，不用当前 hub 代发；否则会把远程玩家的提示
            # 当成自己的动作，游戏也不会结算到本地号。
            diag(
                "offer.no_local_target",
                "DEBUG",
                uin=target or "-",
                gid=group_id,
                mid=msg_id or "-",
                target=target or "-",
                variant=variant or "-",
            )
            return
        if not bool(self._acc_get_for(target, "enabled", self.enabled)):
            self._log_event(
                "[献祭] 目标账号已禁用，仅记录不发送",
                evt="offer.reply_blocked",
                uin=target,
                gid=group_id,
                mid=msg_id or "-",
                reason="target_disabled",
            )
            return

        # 同一条提示会被 10 个 hub 各投递一次；只允许一个副本真正发送。
        # 归属已按 At/昵称确定为 target，claim 不改变“谁被操作谁回复”。
        offer_claim = (
            f"offer_send:{group_id}:{target}:{variant or '-'}:"
            f"{self._event_fingerprint(event, prompt_text, target)}"
        )
        if not self._claim_event(
            offer_claim, ttl=5.0,
            self_id=str(event.get_self_id() or ""), mid=msg_id,
        ):
            diag(
                "offer.dedup",
                "DEBUG",
                gid=group_id,
                target=target or "-",
                variant=variant or "-",
                mid=msg_id or "-",
                reason="duplicate_fingerprint",
            )
            return

        skip = False
        skip_src = "global"
        if variant == "shade" and target and self._shade_group_allowed(group_id):
            skip = bool(
                self._acc_get_for(
                    target,
                    "offering_skip_shade",
                    self._get("offering_skip_shade", False),
                )
            )
            skip_src = self._acc_source_for(target, "offering_skip_shade")
        diag(
            "offer.trigger",
            "INFO",
            uin=target or "-",
            gid=group_id,
            mid=msg_id or "-",
            target=target or "-",
            variant=variant or "-",
            variant_src=variant_src,
            cfg_skip=skip,
            cfg_src=skip_src,
            text_tail=prompt_full[-80:],
        )

        if variant == "shade" and skip:
            owner = target or str(self._UIN.get() or "")
            if not owner:
                self._log_event(
                    "[献祭] 幽影 → 跳过失败：拿不到本账号 UIN",
                    evt="offer.skip",
                    uin="-",
                    gid=group_id,
                    mid=msg_id or "-",
                    result="no_target",
                    cfg_skip=1,
                    cfg_src=skip_src,
                )
                return
            book = self._offering_book()
            marked = book.mark_skipped(
                group_id, owner, msg_id or "", local_uins=local
            )
            match = getattr(book, "last_skip_match", "miss")
            hold = self._set_shade_hold(
                owner,
                group_id,
                owner,
                message_id=msg_id or "",
                prompt_text=prompt_full,
                source="send_offering",
            )
            self._log_event_for(
                owner,
                "[献祭] 幽影 → 跳过（账号开关），已暂停该账号发送，等待游戏超时",
                evt="offer.skip",
                uin=owner,
                gid=group_id,
                mid=msg_id or "-",
                target=owner,
                match=match,
                marked=marked,
                result="held" if hold else "hold_failed",
                cfg_skip=1,
                cfg_src=skip_src,
                hold_until=(hold or {}).get("until"),
            )
            return

        if variant and not settled and not timeout_hit:
            controls.offering_prompt(self, target, group_id, variant)
        if not self.enabled:
            self._log_event(
                "[献祭] 总开关关闭，未回复",
                evt="offer.reply_blocked",
                uin=target or "-",
                gid=group_id,
                mid=msg_id or "-",
                reason="disabled",
            )
            return
        if not bool(self._get("offering_auto_reply", True)):
            self._log_event(
                "[献祭] 自动上供已关闭（offering_auto_reply），仅记录不回复",
                evt="offer.reply_blocked",
                uin=target or "-",
                gid=group_id,
                mid=msg_id or "-",
                reason="auto_reply_off",
            )
            return
        if not msg_id:
            self._log_event(
                "[献祭] 拿不到消息 ID，跳过",
                evt="offer.reply_blocked",
                uin=target or "-",
                gid=group_id,
                reason="no_message_id",
            )
            return

        if self._shade_hold_active(target or None):
            # 等上一条幽影超时期间，火精灵/未知提示也不能回；任何消息都可能被当贡品
            self._log_event(
                "[献祭] 幽影等待中，暂不处理新的上供",
                evt="offer.reply_blocked",
                uin=target or "-",
                gid=group_id,
                mid=msg_id or "-",
                reason="shade_hold",
            )
            return

        def kind_text(kind: str) -> str:
            return {"at": "真@", "text": "纯文字", "none": "无@"}.get(kind, "类型未知")

        # 供奉词：只从已知 answer_kind 的样本里选；旧记录 unknown 不参与。
        # 火精灵按体力、幽影按灵视；只用当天最高，榜首波动时按第二名保险；
        # 当天没有样本/不达标才用最近 7 天平均最高兜底。
        is_shade = variant == "shade"
        metric_label = "灵视" if is_shade else "体力"
        answer = "献上祭品"
        answer_kind = "none"
        try:
            threshold = max(0, int(self._get("offering_min_stamina", 0) or 0))
        except (TypeError, ValueError):
            threshold = 0
        if is_shade:
            # 幽影按灵视最多选词，不再套用“最低回复体力”阈值
            threshold = 0
        try:
            book = self._offering_book()
        except Exception as e:  # noqa: BLE001
            book = None
            logger.debug(f"[{PLUGIN_NAME}] 献祭统计不可用: {type(e).__name__}: {e}")
        info = None
        if bool(self._get("offering_use_best", True)) and book is not None:
            try:
                info = book.recommend_info(
                    min_stamina=threshold,
                    variant=("shade" if is_shade else "fire"),
                )
                answer = info["answer"]
                answer_kind = info.get("answer_kind") or "none"
                skipped = ""
                if info.get("skipped_unknown"):
                    skipped = f"；跳过 {info['skipped_unknown']} 组升级前的旧记录"
                guard = info.get("safeguard")
                if guard:
                    metric = "最高" if guard.get("metric") == "max" else "均"
                    value = (
                        f"{guard['to_value']:+d}" if guard.get("metric") == "max"
                        else f"{guard['to_value']:+.1f}"
                    )
                    n_label = (
                        f"{info['n']} 次样本" if info["source"] == "today"
                        else f"{info['n']} 天"
                    )
                    self._log_event(
                        f"[献祭] 保险：第一名 {guard['from_answer']}"
                        f"（{kind_text(guard['from_kind'])}）"
                        f"未达最高 {guard['misses']}/{guard['from_n']}，最低 {guard['from_min']:+d} 低于第二名 "
                        f"{guard['to_answer']}（{kind_text(guard['to_kind'])}）"
                        f"的{metric} {value}{metric_label}，改用第二名 {answer}"
                        f"（{kind_text(answer_kind)}，{n_label}）{skipped}"
                    )
                elif info["source"] == "today":
                    self._log_event(
                        f"[献祭] 今日最佳供奉词（按{metric_label}）：{answer}"
                        f"（{kind_text(answer_kind)}，{info['max']:+d}{metric_label}，"
                        f"{info['n']} 次样本）{skipped}"
                    )
                elif info["source"] == "history":
                    self._log_event(
                        f"[献祭] 今天还没有样本/不达标，用最近7天平均最高的"
                        f"（按{metric_label}）：{answer}"
                        f"（{kind_text(answer_kind)}，均 {info['avg']:+.1f}{metric_label}，"
                        f"{info['days']} 天）{skipped}"
                    )
                elif info["source"] == "today_below_threshold":
                    self._log_event(
                        f"[献祭] 今天最高 {info.get('today_best')} 低于阈值 "
                        f"{threshold}，不再用历史平均，改用随机供奉词"
                        f"{skipped}"
                    )
                elif info.get("threshold_skipped"):
                    self._log_event(
                        f"[献祭] 今日最佳 "
                        f"{info.get('today_best') if info.get('today_best') is not None else '无'}"
                        f"、历史平均最高 "
                        f"{info.get('history_best') if info.get('history_best') is not None else '无'}"
                        f"，均低于阈值 {threshold}"
                    )
                else:
                    self._log_event(
                        f"[献祭] 没有已知类型的样本，先用默认：{answer}"
                        f"（纯文字）{skipped}"
                    )
            except Exception as e:  # noqa: BLE001
                logger.debug(f"[{PLUGIN_NAME}] 取供奉词失败: {type(e).__name__}: {e}")

        # 账号自定义献祭词 + 最低回复体力阈值。
        # 阈值 0：保持原行为（当天没有 +30 时优先自定义词）。
        # 阈值 >0：当天/自定义/历史都先过滤，低于阈值的词一律不用；
        # 全部不达标则不回复，并记录 offer.threshold_skip。
        custom = str(self._acc_get_for(
            str(target or ""), "offering_custom_word", ""
        ) or "").strip()
        if is_shade:
            # 幽影只按灵视最多选词；自定义词/体力阈值不参与
            custom = ""
        custom_st = None
        if custom and book is not None:
            try:
                custom_st = book.max_stamina_today(custom)
            except Exception as e:  # noqa: BLE001
                logger.debug(
                    f"[{PLUGIN_NAME}] 自定义献祭词收益读取失败: "
                    f"{type(e).__name__}: {e}"
                )

        threshold_skipped = False
        threshold_fallback = False
        if threshold > 0:
            info_src = info.get("source") if info else ""
            today_best = info.get("today_best") if info else None
            # 阈值 >0 时自定义词也必须有已知样本且达标；没样本不再绕过阈值
            custom_ok = bool(custom) and (
                custom_st is not None and int(custom_st) >= threshold
            )
            if info_src == "today":
                if (
                    custom_ok
                    and custom_st is not None
                    and int(custom_st) >= int(today_best or 0)
                ):
                    answer = custom
                    answer_kind = "none"
                    self._log_event(
                        f"[献祭] 自定义词 {custom} 今天 {custom_st:+d}，"
                        f"达到阈值 {threshold} 且不低于今日最佳，使用自定义词"
                    )
                else:
                    self._log_event(
                        f"[献祭] 今日最佳达标 {answer}"
                        f"（{kind_text(answer_kind)}，{int(today_best or 0):+d}，"
                        f"阈值 {threshold}）"
                    )
            elif custom_ok:
                answer = custom
                answer_kind = "none"
                self._log_event(
                    f"[献祭] 今天没有达到阈值 {threshold} 的词，"
                    f"先用自定义献祭词：{custom}"
                    f"（纯文字，今天记录 "
                    f"{custom_st if custom_st is not None else '无'}）"
                )
            elif info_src == "history":
                self._log_event(
                    f"[献祭] 今日最佳 "
                    f"{today_best if today_best is not None else '无'} 低于阈值 "
                    f"{threshold}，改用历史平均最高：{answer}"
                    f"（{kind_text(answer_kind)}，均 "
                    f"{info.get('avg', 0):+.1f}，{info.get('days', 0)} 天）"
                )
            else:
                # 今日/历史/自定义都没有达到阈值：用收竿随机词继续上供
                fallback = self._offering_fallback_word()
                if fallback:
                    threshold_fallback = True
                    answer = fallback
                    answer_kind = "none"
                    self._log_event(
                        f"[献祭] 今日最高 "
                        f"{today_best if today_best is not None else '无'}、历史平均最高 "
                        f"{info.get('history_best') if info else '无'} 均低于阈值 "
                        f"{threshold}，改用随机供奉词：{fallback}（纯文字）",
                        evt="offer.threshold_fallback",
                        uin=target or "-",
                        gid=group_id,
                        mid=msg_id or "-",
                        min_stamina=threshold,
                        today_best=today_best,
                        history_best=(info.get("history_best") if info else None),
                        custom_st=custom_st,
                        word=fallback,
                    )
                else:
                    threshold_skipped = True
                    self._log_event(
                        f"[献祭] 今日最高 "
                        f"{today_best if today_best is not None else '无'}、历史平均最高 "
                        f"{info.get('history_best') if info else '无'} 均低于阈值 "
                        f"{threshold}，且随机词生成失败，本次不回复"
                    )
        elif custom and book is not None:
            try:
                has30 = book.has_stamina_today(30)
                best_st = (
                    info.get("max") if info and info.get("source") == "today"
                    else None
                )
                if has30 and info:
                    self._log_event(
                        f"[献祭] 今天已有 +30 供奉词，按最佳词：{answer}"
                        f"（{kind_text(answer_kind)}）"
                    )
                elif best_st is not None and custom_st is not None and best_st > custom_st:
                    self._log_event(
                        f"[献祭] 自定义词 {custom} 今天 {custom_st:+d}，"
                        f"低于最佳词 {answer} {best_st:+d}，改用最佳词"
                    )
                else:
                    answer = custom
                    answer_kind = "none"
                    self._log_event(
                        f"[献祭] 今天还没有 +30 记录，先用自定义献祭词：{custom}"
                        f"（纯文字，今天记录 {custom_st if custom_st is not None else '无'}）"
                    )
            except Exception as e:  # noqa: BLE001
                logger.debug(
                    f"[{PLUGIN_NAME}] 自定义献祭词判断失败: "
                    f"{type(e).__name__}: {e}"
                )

        if threshold_skipped:
            diag(
                "offer.threshold_skip",
                "INFO",
                gid=group_id,
                min_stamina=threshold,
                today_best=(info.get("today_best") if info else None),
                history_best=(info.get("history_best") if info else None),
                custom_st=custom_st,
                target=target or "-",
            )
            return

        if self.dry_run:
            self._log_event(
                f"[干跑] 将引用消息 {msg_id} 回复：{answer}（{kind_text(answer_kind)}）"
            )
            return

        # 统计里只有「@bot + tail」占位（该组全是历史脏数据）时，用配置的机器人 QQ 回落
        if answer.startswith("@bot") and not re.match(r"^@(\d{5,12})", answer) and self.game_bot:
            answer = f"@{self.game_bot}{answer[4:]}"
        plugins = getattr(self, "plugins", None)
        if plugins and "before_offering" in plugins.subs and target in local and answer_kind == "none":
            choice = await plugins.dispatch("before_offering", target, {
                "answer": answer,
                "group": str(group_id),
                "threshold_fallback": threshold_fallback,
            })
            answer = choice.get("answer", answer)
        chain = self._offering_chain(answer, answer_kind, msg_id)
        # 献祭必须由被 @ 的号自己回复。多账号同群时，收到提示的 hub 不一定
        # 就是目标号（例如其他号的 pending 把提示认走），这里显式指定 target
        # 的 hub，避免「A 的提示由 B 上供」导致游戏不结算、pending 越积越多。
        send_uin = target if target in local else None
        try:
            # Older desktop senders have no ack parameter. Never retry a send on TypeError.
            from inspect import signature
            from .sender import SenderMixin
            options = {"ack": True} if "ack" in signature(SenderMixin._send_chain).parameters else {}
            ok = await self._send_chain(group_id, chain, uin=send_uin, **options)
            if not ok:
                self._log_event_for(
                    target,
                    f"[献祭] 上供发送失败（供奉词：{answer}，{kind_text(answer_kind)}）",
                    evt="offer.send_fail",
                    uin=target or "-",
                    gid=group_id,
                    mid=msg_id or "-",
                )
                return
            # 主群上供后继续按住抛竿 10 秒，等游戏结算；否则 tick 会立刻
            # 再发一条抛竿，抢在献祭结算前。
            if group_id in (self.group_a, self.group_b):
                self._hold_offering_group(group_id, 10.0, "sent")
            self._log_event_for(
                target,
                f"[献祭] 已引用消息 {msg_id} 上供（供奉词：{answer}，"
                f"{kind_text(answer_kind)}）",
            )
            # 发送层直接登记答案：不依赖协议端回传自己的 message_sent，结算才能配上
            if book is not None and target:
                book.record_answer(group_id, target, answer, answer_kind)
            # 这条回复同样会把鱼收了（如果还在等咬钩）
            self._reel_side_effect("献上祭品", group_id, uin=send_uin)
        except Exception as e:
            logger.error(f"[{PLUGIN_NAME}] 献祭回复失败: {e}")
            self._log_event_for(target, f"[献祭] 失败：{type(e).__name__}")
