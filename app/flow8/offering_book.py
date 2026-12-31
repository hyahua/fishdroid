from __future__ import annotations

from functools import lru_cache

import asyncio
import json
import re
import time
from pathlib import Path
from typing import Any

from ..components import At, Plain, Reply
from ..config import PLUGIN_NAME
from ..event import mention_text, numeric_mentions
from ..logutil import diag, logger
from ..state import DATA_ROOT, PHASE_COOLDOWN, PHASE_IDLE, new_account_state

from .offering_text import (NO_RESPONSE_MARKERS, NO_RESPONSE_TIER, OFFERING_NARRATIVE, SKIPPED_TIER, VARIANT_LABEL, answer_key, clean_answer, detect_variant_info, is_control_answer, item_name_from_text, mentions_from_text, parse_settlement, rankable_answer)

from .ranking import Ranking


class OfferingBook(Ranking):
    """记录每一次献祭：提示 → 供奉词 → 结算。"""

    PENDING_TTL = 600.0      # 提示后 10 分钟内没结算就丢弃
    AMEND_WINDOW = 45.0      # 结算后这段时间内允许补上物品名
    MIN_SAMPLES = 1          # 当天出现 1 次就敢切换（收益同一天固定，一条就够）
    DEFAULT_ANSWER = "献上祭品"

    def __init__(self, data_dir: Path, keep_days: int = 30, enabled: bool = True,
                 bot_name: str = "") -> None:
        self.dir = Path(data_dir)
        self.keep_days = max(1, int(keep_days))
        self.enabled = bool(enabled)
        self.bot_name = str(bot_name or "").strip()   # 游戏机器人昵称（显示用，如 钓鱼机器人）
        self.records_path = self.dir / "offerings.jsonl"
        self.daily_path = self.dir / "offering_daily.json"
        self._pending: dict[tuple[str, str], dict[str, Any]] = {}
        self._settlement_seen: dict[tuple[Any, ...], float] = {}
        self._buffer: list[dict[str, Any]] = []
        self._day: str | None = None
        self._dir_ready = False
        self._records_file_key: tuple[int, int] | None = None
        self._records_file_cache: list[dict[str, Any]] = []
        self.last_skip_match = "miss"

    # -------------------------------------------------- 内部

    def _ensure_dir(self) -> None:
        if not self._dir_ready:
            self.dir.mkdir(parents=True, exist_ok=True)
            self._dir_ready = True

    @staticmethod
    def _today(now: float) -> str:
        return time.strftime("%Y-%m-%d", time.localtime(now))

    def _no_answer_record(
        self, group_id: str, target: str, slot: dict[str, Any], now: float, tier: str
    ) -> dict[str, Any]:
        """提示后没有上供的结局记录（未响应 / 跳过）。"""
        if slot.get("_weak"):
            slot = dict(slot, answer=None, raw_answer=None, answer_kind="unknown")
        return {
            "date": self._today(now),
            "ts": now,
            "group": group_id,
            "uin": target,
            "variant": slot.get("variant"),
            "prompt": slot.get("prompt"),
            "answer": slot.get("answer"),
            "raw_answer": slot.get("raw_answer"),
            "answer_kind": slot.get("answer_kind") or "unknown",
            "stamina": None,
            "spirit": None,
            "karma": None,
            "item": None,
            "tier": tier,
            "_final_ts": now,
        }

    def _expire(self, now: float) -> None:
        dead = [k for k, v in self._pending.items() if now - v["prompt_ts"] >= self.PENDING_TTL]
        for k in dead:
            slot = self._pending.pop(k, None)
            # 跳过幽影时游戏偶尔不发消散消息；过期也要留一笔，别让这次事件消失
            if slot is not None and slot.get("skipped"):
                self._buffer.append(
                    self._no_answer_record(k[0], k[1], slot, now, SKIPPED_TIER)
                )
                logger.info(
                    f"[{PLUGIN_NAME}] [献祭] 跳过超时 → {k[1]}"
                    "（未收到游戏消散消息，已记一笔，恢复发送）"
                )

    def note_prompt_alias(self, group_id: str, owner: str, variant: str, mid: str) -> None:
        slot = self._pending.get((group_id, owner))
        if slot and slot["variant"] == variant and 0 <= time.time() - slot["prompt_ts"] < 5:
            slot["_ids"].add(mid)

    def unique_pending_owner(self, group_id: str) -> str | None:
        """无称呼的结算只能匹配本群唯一一条未过期提示。"""
        self._expire(time.time())
        owners = [u for g, u in self._pending if g == group_id]
        return owners[0] if len(owners) == 1 else None

    def has_pending_for(self, group_id: str, target: str) -> bool:
        """该群里是否有一条还没走完的献祭提示正等着 target 上供。

        游戏的献祭提示偶尔用 At 组件拿不到的 @ 格式（markdown mention），
        采集层会从文案里把被 @ 的号抠出来登记 pending——消息处理侧就靠它兜底。
        """
        self._expire(time.time())
        return (str(group_id or ""), str(target or "")) in self._pending

    def record_answer(self, group_id: str, target: str, answer: str,
                      kind: str = "none", now: float | None = None) -> bool:
        """发送层直接登记供奉词，不依赖协议端回传自己的 message_sent。

        这样即使 echo 丢失/被当别的消息，结算也能配上 answer，统计不会出现
        “有这个 +25 但 answer 为空”。
        """
        if not self.enabled:
            return False
        now = time.time() if now is None else now
        self._expire(now)
        slot = self._pending.get((str(group_id or ""), str(target or "")))
        if not slot or slot.get("_confirmed"):
            return False
        ans = clean_answer(answer)
        if not ans or not answer_key(ans):
            return False
        slot["answer"] = ans
        slot["raw_answer"] = str(answer or "")
        slot.pop("_weak", None)
        slot["_confirmed"] = True
        slot["answer_kind"] = kind if kind in ("at", "text", "none") else "unknown"
        slot["answer_ts"] = now
        return True

    def add_manual(self, answer: str, stamina: Any = 0, spirit: Any = 0,
                   variant: str = "fire", now: float | None = None) -> dict[str, Any]:
        """手动补一条“今日献祭词”，用于没被机器人采集到的群/场次。

        记录直接追加到 offerings.jsonl，带 `manual=true`，不占 pending、不等待结算。
        类型 fire/shade 决定它进火精灵体力榜还是幽影灵视榜；answer_kind 记为 none
        （纯文字），这样今日/历史排名和自动选词都会把它当已知样本。
        """
        now = time.time() if now is None else now
        self._roll_day(now)
        text = clean_answer(answer)
        if not text or not answer_key(text):
            raise ValueError("供奉词不能为空")
        text = text[:200]

        def _num(label: str, value: Any) -> int:
            if value is None or str(value).strip() == "":
                return 0
            try:
                value_int = int(float(str(value).strip()))
            except (TypeError, ValueError):
                raise ValueError(f"{label}必须是整数") from None
            if value_int < -99999 or value_int > 99999:
                raise ValueError(f"{label}超出范围（-99999 ~ 99999）")
            return value_int

        raw_variant = str(variant or "").strip().lower()
        if raw_variant in ("shade", "幽影", "影"):
            variant_key = "shade"
        elif raw_variant in ("fire", "精灵", "火精灵", "火"):
            variant_key = "fire"
        else:
            raise ValueError("类型只能是精灵或幽影")

        rec: dict[str, Any] = {
            "date": self._today(now),
            "ts": now,
            "group": "",
            "uin": "",
            "variant": variant_key,
            "prompt": "手动录入",
            "answer": text,
            "raw_answer": str(answer or "")[:200],
            "answer_kind": "none",
            "stamina": _num("回复体力", stamina),
            "spirit": _num("回复灵视", spirit),
            "karma": None,
            "item": None,
            "tier": "手动",
            "_final_ts": now,
            "manual": True,
        }
        self._ensure_dir()
        with self.records_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(
                {k: v for k, v in rec.items() if not k.startswith("_")},
                ensure_ascii=False,
            ) + "\n")
        return rec

    def has_skipped_pending_for(self, target: str, group_id: str | None = None) -> bool:
        """该账号是否有主动跳过的幽影 pending（用于暂停发送）。"""
        self._expire(time.time())
        owner = str(target or "")
        if not owner:
            return False
        for (gid, slot_target), slot in self._pending.items():
            if group_id and gid != str(group_id):
                continue
            if not slot.get("skipped"):
                continue
            # 兼容旧记录中单独保存的跳过账号。
            effective_owner = str(slot.get("skip_owner") or slot_target or "")
            if effective_owner == owner:
                return True
        return False

    def mark_skipped(
        self,
        group_id: str,
        target: str,
        message_id: str = "",
        local_uins: set[str] | None = None,
        now: float | None = None,
    ) -> bool:
        """把当前账号的幽影 pending 标记为「主动跳过」，等游戏超时消息。

        last_skip_match 记录 direct / wrong_variant / miss，供调用方写诊断日志。
        返回 False 时调用方仍会建立独立的 state hold，不会让跳过失效。
        """
        gid = str(group_id or "")
        owner = str(target or "")
        self._expire(time.time() if now is None else now)
        self.last_skip_match = "miss"
        slot = self._pending.get((gid, owner))
        if slot is not None:
            if slot.get("variant") != "shade":
                # 精确 key 命中了火精灵：不能当成幽影跳过
                self.last_skip_match = "wrong_variant"
                return False
            self.last_skip_match = "direct"
        if slot is None:
            return False
        slot["skipped"] = True
        slot["skip_owner"] = owner
        slot["skip_ts"] = time.time()
        slot["skip_message_id"] = str(message_id or "")
        return True

    def pending_snapshot(self) -> list[dict[str, Any]]:
        """当前 pending 的只读快照（状态 API / 导出用）。"""
        self._expire(time.time())
        now = time.time()
        out: list[dict[str, Any]] = []
        for (gid, target), slot in self._pending.items():
            out.append(
                {
                    "group": gid,
                    "target": target,
                    "variant": slot.get("variant"),
                    "variant_src": slot.get("variant_src"),
                    "skipped": bool(slot.get("skipped")),
                    "skip_owner": slot.get("skip_owner"),
                    "prompt_ts": slot.get("prompt_ts"),
                    "age": max(0.0, now - float(slot.get("prompt_ts") or now)),
                    "prompt_tail": slot.get("prompt_tail"),
                }
            )
        return out

    def known_groups(self) -> set[str]:
        """记录或 pending 里出现过的群（启动时回填钓鱼群清单用）。"""
        out = {str(g) for g, _ in self._pending if str(g)}
        for r in self._read_records():
            g = str(r.get("group") or "")
            if g:
                out.add(g)
        return out

    def _flush(self, force: bool = False) -> int:
        """把到期（可再次被补全）的记录落盘。"""
        now = time.time()
        ready_idx = [
            i for i, r in enumerate(self._buffer)
            if force or now - r["_final_ts"] > self.AMEND_WINDOW
        ]
        if not ready_idx:
            return 0
        ready = [self._buffer[i] for i in ready_idx]
        drop = set(ready_idx)
        self._buffer = [r for i, r in enumerate(self._buffer) if i not in drop]
        self._ensure_dir()
        with self.records_path.open("a", encoding="utf-8") as fh:
            for rec in ready:
                row = {k: v for k, v in rec.items() if not k.startswith("_")}
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        return len(ready)

    def _roll_day(self, now: float) -> None:
        """跨天时把前一天的汇总归档（对应「凌晨 0 点刷新」）。"""
        today = self._today(now)
        if self._day is None:
            self._day = today
            return
        if today == self._day:
            return
        try:
            prev = self.summary(day=self._day)
        except Exception:  # noqa: BLE001
            prev = {}
        if prev.get("total"):
            self._ensure_dir()
            try:
                data = json.loads(self.daily_path.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    data = {}
            except Exception:  # noqa: BLE001
                data = {}
            data[self._day] = prev
            # 只保留最近 keep_days 天
            for d in sorted(data)[: -self.keep_days]:
                data.pop(d, None)
            self.daily_path.write_text(
                json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        self._day = today
        try:
            self._flush(force=True)
            self.prune_records()
        except Exception:  # noqa: BLE001
            pass

    # -------------------------------------------------- 对外

    def observe(
        self,
        group_id: str,
        sender: str,
        text: str,
        mentioned: list[str] | None = None,
        is_game_bot: bool = False,
        now: float | None = None,
        answer_text: str | None = None,
        full_text: str | None = None,
        answer_kind: str | None = None,
        resolved: bool = False,
        prompt_id: str = "",
        reply_id: str = "",
        local_sender: bool = False,
    ) -> str | None:
        """喂一条群消息。返回一句给日志用的说明（没有就返回 None）。

        消息模型（2026-10-30 与用户确认）：
        - 提示消息是「@目标 + 文本」的一条消息（如「@玩家 献上贡品」），
          整条即「提示词」：目标从 @ 取、类型从整条文本识别
        - 供奉词是玩家随后发出的一条消息（保留 @ 的完整文本）
        - 结算消息同样是「@目标 + 结算叙事（数值）」

        answer_text / full_text：含 @ 段的完整消息文本（由调用方按消息段拼好）。
        resolved=True 表示调用方已经做过本地/远端目标解析；没解析到就不要再从
        文案里抠占位号（例如 @227），否则会建出永远配不上的 pending。
        """
        if not self.enabled:
            return None
        now = time.time() if now is None else now
        self._roll_day(now)
        self._expire(now)
        self._flush()

        group_id = str(group_id or "")
        sender = str(sender or "")
        mentioned = [str(u) for u in (mentioned or [])]
        prompt_full = clean_answer(full_text or text) if (full_text or text) else ""
        if not mentioned and is_game_bot and not resolved:
            # At 组件偶尔拿不到：先从原始文案里的 markdown/CQ @ 抠，再从清洗后的
            # "@QQ" 前缀抠。clean_answer 会把 at_tinyid 转成 @QQ，两边都试。
            mentioned = mentions_from_text(full_text or text or prompt_full)
            if not mentioned:
                mentioned = mentions_from_text(prompt_full)
            if not mentioned:
                m = re.match(r"@(\d{5,12})", prompt_full or "")
                if m:
                    mentioned = [m.group(1)]
        mentioned = list(dict.fromkeys(mentioned))

        if is_game_bot:
            # 1) 献祭提示：整条「@目标 提示文本」就是提示词
            variant, variant_src = detect_variant_info(prompt_full or text)
            if variant:
                target = mentioned[0] if mentioned else ""
                if not target:
                    # 认不到 @ 时用 "-" 占位：后面的供奉词/结算还能靠
                    # 「本群唯一 pending」配上，不能整场丢掉。
                    target = "-"
                prompt_text = prompt_full or clean_answer(text)
                old = self._pending.get((group_id, target))
                if (old and old.get("variant") == variant
                        and 0 <= now - old["prompt_ts"] < 5
                        and old["prompt"] == prompt_text[:160]):
                    if prompt_id:
                        old["_ids"].add(prompt_id)
                    return None
                slot = {
                    "_ids": {prompt_id} if prompt_id else set(),
                    "variant": variant,
                    "variant_src": variant_src,
                    "prompt_ts": now,
                    "prompt": prompt_text[:160],
                    "prompt_tail": prompt_text[-120:],
                    "_prompt_id": prompt_id,
                    "answer": None,
                    "answer_kind": None,
                    "answer_ts": None,
                    "skipped": False,
                }
                if old and old.get("skipped"):
                    # 新的提示覆盖旧 pending 时保留 hold，别让暂停发送被意外解除
                    for key in ("skipped", "skip_owner", "skip_ts", "skip_message_id"):
                        slot[key] = old.get(key)
                self._pending[(group_id, target)] = slot
                # 一条提示可能同时 @ 多个账号：每个目标都要有 pending
                for extra in mentioned[1:]:
                    if extra and extra != target:
                        self._pending[(group_id, extra)] = dict(slot)
                return (
                    f"[献祭] {VARIANT_LABEL[variant]} 提示词 → {target}"
                    f"（{variant_src}，尾部：{prompt_text[-40:]}）"
                )

            # 2) 结算（必须是我们登记过的献祭，或文案确实是献祭场景，避免误收别的结算）
            settled = parse_settlement(text)
            if settled:
                target = mentioned[0] if mentioned else ""
                if not target:
                    # 提示/结算都没有可解析 @ 时：本群只有一条 pending 就认它
                    same = [k for k in self._pending if k[0] == group_id]
                    if len(same) == 1:
                        target = same[0][1]
                if not target:
                    target = "-"
                slot = self._pending.get((group_id, target))
                if not slot and not any(k in text for k in OFFERING_NARRATIVE):
                    return None
                self._pending.pop((group_id, target), None)
                variant = (slot or {}).get("variant") or (
                    "shade" if settled["tier"] == "不可知" else "fire"
                )
                # Weak candidates require a targeted game settlement, never a generic stamina gain.
                def accepted(candidate, owner):
                    if not candidate or not candidate.get("_weak"):
                        return candidate or {}
                    if (owner in mentioned and not candidate.get("skipped")
                            and 0 <= now - candidate["answer_ts"] <= 5
                            and any(k in text for k in OFFERING_NARRATIVE)):
                        return candidate
                    return {}

                answer_slot = accepted(slot, target)
                rec = {
                    "date": self._today(now),
                    "ts": now,
                    "group": group_id,
                    "uin": target,
                    "variant": variant,
                    "prompt": (slot or {}).get("prompt"),
                    "answer": answer_slot.get("answer"),
                    "raw_answer": answer_slot.get("raw_answer"),
                    "answer_kind": answer_slot.get("answer_kind") or "unknown",
                    "stamina": settled["stamina"],
                    "spirit": settled["spirit"],
                    "karma": settled["karma"],
                    "item": settled["item"],
                    "tier": settled["tier"],
                    "_final_ts": now,
                    "_ids": (slot or {}).get("_ids", set()),
                    "cast_offering": answer_slot.get("answer") == "抛竿",
                }
                # markdown/纯文字两份结算克隆：同一目标+同一数值 5 秒内只落一条，
                # 避免第二份 answer=None 的记录污染统计。必须带上供奉词：同一玩家
                # 30 秒内连续两次献祭、体力回复刚好相同时，旧键会把第二次误当克隆。
                skey = (
                    group_id, target, variant,
                    settled["stamina"], settled["spirit"], settled["karma"],
                    settled["tier"],
                    self._sample_answer(answer_slot)[1],
                )
                seen = self._settlement_seen
                if not slot and any(
                    (r["group"], r["uin"], r["variant"], r["stamina"], r["spirit"],
                     r["karma"], r["tier"]) == skey[:-1] and now - r["_final_ts"] < 5
                    for r in reversed(self._buffer)
                ):
                    return "[献祭] 重复结算已忽略"
                old = seen.get(skey)
                # 同一玩家短时间两次献祭、数值刚好相同也要各记一条；
                # 这里只挡同一瞬间重复投递的克隆消息。
                if old is not None and now - old < 10:
                    return "[献祭] 重复结算已忽略"
                seen[skey] = now
                if len(seen) > 500:
                    cutoff = now - 60
                    self._settlement_seen = {
                        k: ts for k, ts in seen.items() if ts >= cutoff
                    }
                if not rec["answer"]:
                    rec["missing_reason"] = (
                        "未匹配提示" if not slot else "多条候选冲突" if slot.get("_ambiguous")
                        else "候选证据不足" if slot.get("_weak") else
                        "已过滤控制指令" if slot.get("_control") else "未收到有效回答"
                    )
                self._buffer.append(rec)
                # 多目标提示：同一条结算给其余目标也各记一笔
                for extra in [t for t in mentioned[1:] if (group_id, t) in self._pending]:
                    extra_slot = self._pending.pop((group_id, extra), None)
                    extra_rec = dict(rec)
                    extra_rec.pop("missing_reason", None)
                    extra_rec["uin"] = extra
                    extra_rec["prompt"] = (extra_slot or {}).get("prompt")
                    extra_rec["_ids"] = (extra_slot or {}).get("_ids", set())
                    extra_slot = accepted(extra_slot, extra)
                    extra_rec["cast_offering"] = extra_slot.get("answer") == "抛竿"
                    extra_rec["answer"] = (extra_slot or {}).get("answer")
                    extra_rec["raw_answer"] = (extra_slot or {}).get("raw_answer")
                    extra_rec["answer_kind"] = (
                        (extra_slot or {}).get("answer_kind") or "unknown"
                    )
                    self._buffer.append(extra_rec)
                return (
                    f"[献祭] {VARIANT_LABEL.get(variant, variant)} 结算 → {target} "
                    f"体力{settled['stamina']:+d} 灵视+{settled['spirit'] or 0}"
                    if settled["stamina"] is not None
                    else f"[献祭] 结算 → {target} 灵视+{settled['spirit'] or 0}"
                )

            # 3) 未响应结局：提示后没人上供，游戏回「什么也没有发生……精灵们
            #    似乎不再理你了」/「……幽影消散了……」。落一条记录并清 pending。
            #    主动跳过幽影的 pending 记 tier=跳过，普通无人上供记 tier=未响应。
            if any(marker in text for marker in NO_RESPONSE_MARKERS):
                target = mentioned[0] if mentioned else ""
                slot = None
                if target:
                    slot = self._pending.pop((group_id, target), None)
                if slot is None and self._pending:
                    same = [(k, v) for k, v in self._pending.items() if k[0] == group_id]
                    # 超时消息没有可解析 @ 时，优先认本群唯一一条主动跳过的幽影
                    skipped_same = [(k, v) for k, v in same if v.get("skipped")]
                    if not target and len(skipped_same) == 1:
                        (k, slot) = skipped_same[0]
                        target = k[1]
                        self._pending.pop(k, None)
                    elif not target and len(same) == 1:
                        (k, slot) = same[0]
                        target = k[1]
                        self._pending.pop(k, None)
                if slot is not None:
                    tier = SKIPPED_TIER if slot.get("skipped") else NO_RESPONSE_TIER
                    rec = self._no_answer_record(group_id, target, slot, now, tier)
                    self._buffer.append(rec)
                    if tier == SKIPPED_TIER:
                        return f"[献祭] 跳过 → {target}（幽影超时消散，已记一笔，恢复发送）"
                    return f"[献祭] {NO_RESPONSE_TIER} → {target}（无人上供，已记一笔并清 pending）"
                return None

            # 4) 结算后紧跟的物品名（【精灵便便】）
            item_name = item_name_from_text(text)
            if mentioned and item_name:
                target = mentioned[0]
                for rec in reversed(self._buffer):
                    if (
                        rec["uin"] == target
                        and str(rec.get("group") or "") == group_id
                        and now - rec["_final_ts"] <= self.AMEND_WINDOW
                    ):
                        if not rec.get("item"):
                            rec["item"] = item_name
                        return f"[献祭] 物品 → {target} {rec.get('item')}"
            return None

        # 不是游戏机器人：可能是某个人的供奉词（用含 @ 的完整文本）
        slot = self._pending.get((group_id, sender))
        value = clean_answer(answer_text or text)
        cast = value == "抛竿"
        if not value or (is_control_answer(value) and not cast):
            return None
        weak = False
        if reply_id:
            # 同群同人明确引用原提示时，允许补全乱序到达的结算。
            for rec in reversed(self._buffer):
                if (rec.get("group") == group_id and rec.get("uin") == sender
                        and reply_id in rec.get("_ids", ()) and not rec.get("answer")
                        and now - rec["_final_ts"] <= self.AMEND_WINDOW):
                    raw = str(answer_text or text or "")
                    rec.pop("missing_reason", None)
                    rec.update(answer=value, raw_answer=raw, cast_offering=cast,
                               answer_kind=answer_kind or "unknown")
                    return "[献祭] 已按引用补全延迟回答"
            if not slot:
                unknown = self._pending.get((group_id, "-"))
                if not unknown or reply_id not in unknown["_ids"] or cast:
                    return None
                slot = self._pending.pop((group_id, "-"))
                self._pending[(group_id, sender)] = slot
            if reply_id not in slot["_ids"]:
                # 协议副本的引用 ID 可能不同。已知属于其他提示的引用不能借用。
                if (any(reply_id in s["_ids"] for s in self._pending.values())
                        or any(reply_id in r.get("_ids", ()) for r in self._buffer)):
                    return None
                reply_id = ""
                weak = True
        if cast and not reply_id:
            if local_sender or not slot:
                return None
            weak = True
        if weak and (slot.get("skipped") or not 0 <= now - slot["prompt_ts"] <= 60):
            return None
        if not slot:
            # 提示认不到目标时 pending 记在 "-" 上：本群只有一条就改挂到本人
            holders = [k for k in self._pending if k[0] == group_id and k[1] == "-"]
            if len(holders) == 1:
                slot = self._pending.pop(holders[0])
                self._pending[(group_id, sender)] = slot
        if slot and not slot.get("_confirmed"):
            raw_ans = str(answer_text or text or "")
            if not reply_id and (slot.get("_ambiguous") or slot.get("answer") is not None):
                if slot.get("raw_answer") != raw_ans:
                    # 两句不同的非指令文本均未引用提示，无法可靠判断哪句是祭品。
                    slot.update(answer=None, raw_answer=None, answer_kind="unknown", _ambiguous=True)
                return None
            ans = clean_answer(raw_ans)
            if ans:
                # 供奉词要按原样发回去；旧版 40 字截断会把长句截坏
                slot["answer"] = ans
                slot["raw_answer"] = raw_ans
                slot["_weak"] = weak
                slot["_confirmed"] = bool(reply_id)
                slot["answer_kind"] = (
                    answer_kind if answer_kind in ("at", "text", "none", "face") else "unknown"
                )
                slot["answer_ts"] = now
                return f"[献祭] 供奉词 → {sender}: {slot['answer']}"
        return None

    def flush(self) -> None:
        self._flush(force=True)

    def tick(self, now: float | None = None) -> None:
        """定期维护：跨天归档 + 把过期记录落盘（不强制刷，留着补全窗口）。"""
        if not self.enabled:
            return
        now = time.time() if now is None else now
        self._roll_day(now)
        self._expire(now)
        self._flush()

    # -------------------------------------------------- 统计

    def _read_records(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        if self.records_path.exists():
            try:
                st = self.records_path.stat()
                key = (int(st.st_mtime_ns), int(st.st_size))
            except OSError:
                key = None
            if key is not None and key == self._records_file_key:
                rows = list(self._records_file_cache)
            else:
                try:
                    with self.records_path.open("r", encoding="utf-8") as fh:
                        for line in fh:
                            line = line.strip()
                            if not line:
                                continue
                            try:
                                row = json.loads(line)
                                if not isinstance(row, dict):
                                    continue
                                # Recover recorded text only. Never guess from the reward or another account.
                                raw = row.get("raw_answer")
                                if (not str(row.get("answer") or "").strip() and isinstance(raw, str)
                                        and not row.get("_ambiguous") and not row.get("ambiguous")
                                        and row.get("answer_kind") == "none" and 0 < len(raw) <= 128
                                        and not any(x in raw for x in ("@", "[CQ:", "\n", "\r"))
                                        and rankable_answer(raw, row) and clean_answer(raw) and not raw.strip().startswith("/")):
                                    row["answer"] = clean_answer(raw)
                                rows.append(row)
                            except json.JSONDecodeError:
                                continue
                except OSError:
                    rows = []
                if key is not None:
                    self._records_file_key = key
                    self._records_file_cache = list(rows)
        # 缓冲区里是最近 45 秒内还没落盘的记录；文件尚不存在时也必须算进来
        rows.extend({k: v for k, v in r.items() if not k.startswith("_")} for r in self._buffer)
        return rows

    def prune_records(self, keep_days: int | None = None) -> int:
        """按天裁剪 offerings.jsonl，返回删除行数（原子替换）。

        云版本用 7 天；普通版沿用 offering_keep_days。调用前一般先 _flush()。
        """
        days = max(1, int(keep_days if keep_days is not None else self.keep_days))
        cutoff = time.time() - days * 86400
        if not self.records_path.exists():
            return 0
        kept: list[str] = []
        removed = 0
        try:
            with self.records_path.open("r", encoding="utf-8") as fh:
                for line in fh:
                    raw = line.strip()
                    if not raw:
                        continue
                    try:
                        row = json.loads(raw)
                    except json.JSONDecodeError:
                        kept.append(raw + "\n")
                        continue
                    ts = row.get("ts")
                    try:
                        old = float(ts) < cutoff
                    except (TypeError, ValueError):
                        date = str(row.get("date") or "")
                        old = bool(date) and date < self._today(cutoff)
                    if old:
                        removed += 1
                    else:
                        kept.append(raw + "\n")
            if removed:
                tmp = self.records_path.with_suffix(".jsonl.tmp")
                with tmp.open("w", encoding="utf-8") as fh:
                    fh.writelines(kept)
                tmp.replace(self.records_path)
                self._records_file_key = None
                self._records_file_cache = []
        except OSError:
            return 0
        return removed
