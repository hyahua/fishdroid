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

from .offering_text import (SKIPPED_TIER, answer_key, clean_answer, pretty_answer, rankable_answer)

class Ranking:
    @staticmethod
    def _record_answer_kind(record: dict[str, Any]) -> str:
        """供奉词类型：at=真 @，text=纯文字 @QQ，none=无 @，unknown=旧记录。"""
        kind = str(record.get("answer_kind") or "").strip().lower()
        return kind if kind in ("at", "text", "none") else "unknown"

    @staticmethod
    def _sample_answer(record: dict[str, Any]) -> tuple[str, str]:
        """普通文字按实际空白分组。协议引用和 @ 标记仍使用原有规整规则。"""
        cleaned = clean_answer(record.get("answer") or "")
        raw = str(record.get("raw_answer") or "")
        if (cleaned and record.get("answer_kind") == "none" and raw != cleaned
                and "@" not in raw and re.sub(r"\s+", " ", raw).strip() == cleaned):
            return raw, raw
        return cleaned, answer_key(cleaned)

    def _answer_table(
        self, rows: list[dict[str, Any]], *,
        variant: str = "fire", metric: str = "stamina",
    ) -> list[dict[str, Any]]:
        """把某个变体的记录整理成「(供奉词, @类型) → 当日收益」表。

        机制（从 183 组真实数据归纳）：同一句话在同一天通常固定，而且全群共用
        —— 10-19 有 7 个人回「1」，19 次全部 +30；10-24 回「1」则全是 +5。
        每天 0 点换一套，所以必须按天分桶统计，跨天混算会把信号互相抵消。

        火精灵看体力（metric="stamina"），幽影看灵视（metric="spirit"）。
        真 @ 和纯文字 @QQ 是两种不同的供奉词，分组时必须带上 answer_kind；
        旧记录没有该字段，统一归到 unknown（只统计，不参与自动上供）。
        同一天偶尔会掉到「微光」低档，所以用最大值逼近当日真值。
        """
        table: dict[tuple[str, str], dict[str, Any]] = {}
        for r in rows:
            if r.get("variant") != variant:
                continue
            # 读的时候再洗一次，老记录里的 @ / CQ 残段也能一并规整
            raw, key = self._sample_answer(r)
            val = r.get(metric)
            if not raw or val is None:
                continue
            if str(r.get("tier") or "") in ("跳过", "未响应"):
                continue
            if not rankable_answer(raw, r):
                continue
            try:
                value = int(val)
            except (TypeError, ValueError):
                continue
            if not key:
                continue
            kind = self._record_answer_kind(r)
            slot = table.setdefault((key, kind), {"vals": [], "dates": set()})
            slot["vals"].append((raw, value))
            date = str(r.get("date") or "")
            if date:
                slot["dates"].add(date)

        out = []
        for (key, kind), slot in table.items():
            vals = slot["vals"]
            nums = sorted((v for _, v in vals), reverse=True)
            # 展示/发送用完整形态（带真实 QQ）；全是脏记录时用口径键 @bot + tail
            full = next((a for a, _ in vals if re.match(r"^@\d{5,12}", a)), None)
            out.append({
                "answer": full or key,
                "key": key,
                "kind": kind,
                "n": len(nums),
                "days": len(slot["dates"]) or 1,
                "max": nums[0],
                "min": nums[-1],
                "avg": round(sum(nums) / len(nums), 1),
                "max_count": nums.count(nums[0]),
                "values": nums[:10],
            })
        out.sort(key=lambda x: (-x["max"], -x["n"]))
        return out

    def summary(self, day: str | None = None, days: int | None = None) -> dict[str, Any]:
        """统计。day 指定某天；days 指定最近几天；都不传就是今天。"""
        rows = self._read_records()
        if day is None and not days:
            day = self._today(time.time())
        if day:
            rows = [r for r in rows if r.get("date") == day]
        elif days:
            keep = {self._today(time.time() - i * 86400) for i in range(days)}
            rows = [r for r in rows if r.get("date") in keep]

        by_variant: dict[str, dict[str, Any]] = {}
        for r in rows:
            v = r.get("variant") or "unknown"
            st = r.get("stamina")
            slot = by_variant.setdefault(
                v, {"n": 0, "stamina_n": 0, "stamina_sum": 0, "stamina_min": None,
                    "stamina_max": None, "spirit_sum": 0, "spirit_n": 0, "loss": 0,
                    "skipped": 0}
            )
            slot["n"] += 1
            if r.get("tier") == SKIPPED_TIER:
                slot["skipped"] += 1
            if st is not None:
                slot["stamina_n"] += 1
                slot["stamina_sum"] += st
                slot["stamina_min"] = st if slot["stamina_min"] is None else min(slot["stamina_min"], st)
                slot["stamina_max"] = st if slot["stamina_max"] is None else max(slot["stamina_max"], st)
                if st < 0:
                    slot["loss"] += 1
            if r.get("spirit") is not None:
                slot["spirit_sum"] += int(r["spirit"])
                slot["spirit_n"] += 1

        for slot in by_variant.values():
            n = slot["stamina_n"] or 1
            slot["stamina_avg"] = round(slot["stamina_sum"] / n, 1) if slot["stamina_n"] else None
            slot["spirit_avg"] = round(slot["spirit_sum"] / slot["spirit_n"], 1) if slot["spirit_n"] else None
            slot["loss_rate"] = round(slot["loss"] / slot["n"], 2) if slot["n"] else 0

        groups = {str(r.get("group")) for r in rows if r.get("group")}
        answer_missing = sum(
            1 for r in rows if not clean_answer(r.get("answer") or "")
        )
        manual_count = sum(1 for r in rows if r.get("manual"))
        return {
            "date": day or ("最近%d天" % days if days else ""),
            "total": len(rows),
            "groups": len(groups),
            "manual": manual_count,
            "answer_missing": answer_missing,
            "variant": by_variant,
            "answers": self._answer_table(rows),
        }

    def leaderboard(self) -> dict[str, Any]:
        """献祭排行榜：今日/历史，火精灵按体力、幽影按灵视。

        与 /祭品 的口径一致：今日火精灵前三、幽影第一；历史同理。
        返回 boards 列表，前端直接渲染榜单。
        """
        today = self._today(time.time())
        specs = (
            ("today_fire", "今日 火精灵 · 体力", "fire", "stamina", today, 3, "体力"),
            ("today_shade", "今日 幽影 · 灵视", "shade", "spirit", today, 1, "灵视"),
            ("history_fire", "历史 火精灵 · 体力", "fire", "stamina", None, 3, "体力"),
            ("history_shade", "历史 幽影 · 灵视", "shade", "spirit", None, 1, "灵视"),
        )
        boards: list[dict[str, Any]] = []
        for key, label, variant, metric, day, limit, unit in specs:
            rows = self.ranking(
                variant, metric, day=day, limit=limit
            ) if day else self.ranking(variant, metric, limit=limit)
            boards.append(
                {
                    "key": key,
                    "label": label,
                    "variant": variant,
                    "metric": metric,
                    "unit": unit,
                    "rows": rows,
                }
            )
        return {"boards": boards}

    def history_ranking(self, days: int = 7, *,
                        variant: str = "fire", metric: str = "stamina") -> list[dict[str, Any]]:
        """历史排行（最近 days 天，按变体/指标）。

        同一天里同一句话的收益是固定的，偶尔抽到「微光」会掉档，所以先按天取
        当天最高值，再对这些天的最高值取平均 —— 排名只看这个平均，不看出现次数。
        """
        now = time.time()
        keep = {self._today(now - i * 86400) for i in range(max(1, days))}
        table: dict[tuple[str, str], dict[str, int]] = {}
        reps: dict[tuple[str, str], str] = {}
        for r in self._read_records():
            if r.get("date") not in keep or r.get("variant") != variant:
                continue
            raw, key = self._sample_answer(r)
            val = r.get(metric)
            if not raw or val is None:
                continue
            if str(r.get("tier") or "") in ("跳过", "未响应"):
                continue
            if not rankable_answer(raw, r):
                continue
            try:
                value = int(val)
            except (TypeError, ValueError):
                continue
            if not key:
                continue
            kind = self._record_answer_kind(r)
            ckey = (key, kind)
            # 同组内优先用完整 QQ 形态做展示/发送代表（脏记录不覆盖干净记录）
            if ckey not in reps or (
                re.match(r"^@\d{5,12}", raw) and not re.match(r"^@\d{5,12}", reps[ckey])
            ):
                reps[ckey] = raw
            day = r.get("date") or ""
            slot = table.setdefault(ckey, {})
            slot[day] = max(slot.get(day, -999999), value)

        out = []
        for (key, kind), per_day in table.items():
            daily = list(per_day.values())
            out.append({
                "answer": reps.get((key, kind)) or key,
                "key": key,
                "kind": kind,
                "days": len(daily),
                "max_count": daily.count(max(daily)),
                "avg": round(sum(daily) / len(daily), 1),   # 每日最高值的平均
                "max": max(daily),
                "min": min(daily),
            })
        out.sort(key=lambda x: (-x["avg"], -x["max"]))
        return out

    @staticmethod
    def _known_kind(row: dict[str, Any]) -> bool:
        return row.get("kind") in ("at", "text", "none")

    def _safeguard_pick(
        self, rows: list[dict[str, Any]], metric: str
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """第二名保险：榜首未达峰值超过 40%，且最低值低于第二名时，改用第二名。

        metric="max"：当日表按最高值排名，第二名结果取 max；
        metric="avg"：历史表按均值排名，第二名结果取 avg。
        只切一次，不递归检查第二名。
        """
        if len(rows) < 2:
            return rows[0], None
        top, second = rows[0], rows[1]
        total = top.get("n", top.get("days", 0))
        misses = total - top["max_count"]
        # 用整数比较，恰好 40% 时保留榜首。
        if misses * 5 <= total * 2:
            return top, None
        second_value = second[metric]
        if top["min"] >= second_value:
            return top, None
        guard = {
            "from_answer": top["answer"],
            "from_key": top["key"],
            "from_kind": top["kind"],
            "from_max": top["max"],
            "from_min": top["min"],
            "from_n": total,
            "misses": misses,
            "to_answer": second["answer"],
            "to_key": second["key"],
            "to_kind": second["kind"],
            "to_value": second_value,
            "to_n": second.get("n", second.get("days", 0)),
            "metric": metric,
        }
        return second, guard

    def _today_fire_rows(self, day: str | None = None) -> list[dict[str, Any]]:
        day = day or self._today(time.time())
        return [
            r for r in self._read_records()
            if r.get("date") == day and r.get("variant") == "fire"
        ]

    def max_stamina_today(self, answer: str, day: str | None = None) -> int | None:
        """某个供奉词当天（火精灵）的最高体力；没有记录返回 None。"""
        _, key = self._sample_answer({"answer": answer, "raw_answer": answer, "answer_kind": "none"})
        if not key:
            return None
        vals = []
        for r in self._today_fire_rows(day):
            if r.get("stamina") is None:
                continue
            if self._sample_answer(r)[1] == key:
                vals.append(int(r["stamina"]))
        return max(vals) if vals else None

    def has_stamina_today(self, threshold: int = 30, day: str | None = None) -> bool:
        """当天火精灵是否已有达到阈值的供奉记录。"""
        for r in self._today_fire_rows(day):
            if r.get("stamina") is None:
                continue
            if int(r["stamina"]) >= threshold:
                return True
        return False

    def recommend_info(self, day: str | None = None,
                       min_stamina: int = 0, *,
                       variant: str = "fire",
                       metric: str | None = None) -> dict[str, Any]:
        """今天该回哪句话。

        火精灵按体力（stamina）排名，幽影按灵视（spirit）排名。
        献祭词每天刷新，所以正常优先用**当天**最高值，并保留原来的第二名保险。
        当天没有样本、或当天候选都达不到 min_stamina 时，才用最近 7 天的
        **每日最高值平均**做兜底；历史平均也不达标就返回 default，由调用方随机。
        只从已知 answer_kind（at/text/none）的样本里选；旧记录 unknown 只统计。
        """
        day = day or self._today(time.time())
        metric = metric or ("spirit" if variant == "shade" else "stamina")
        threshold = max(0, int(min_stamina or 0))
        rows = [r for r in self._read_records() if r.get("date") == day]
        table = self._answer_table(rows, variant=variant, metric=metric)
        unknown_today = sum(1 for r in table if r["kind"] == "unknown")
        known_today = [
            r for r in table
            if self._known_kind(r) and r["n"] >= self.MIN_SAMPLES
        ]
        today_pool = (
            [r for r in known_today if int(r["max"]) >= threshold]
            if threshold > 0 else known_today
        )
        if today_pool:
            best, guard = self._safeguard_pick(today_pool, "max")
            info = {"answer": best["answer"], "source": "today", "n": best["n"],
                    "max": best["max"], "answer_kind": best["kind"],
                    "candidate": best, "day": day,
                    "skipped_unknown": unknown_today,
                    "today_best": known_today[0]["max"] if known_today else None,
                    "min_stamina": threshold}
            if guard:
                info["safeguard"] = guard
            return info

        # 今天已有样本但全部低于阈值：按用户规则直接用随机供奉词，
        # 不再拿 7 天历史平均把一个今天已经失效的词捞回来。
        if threshold > 0 and known_today:
            return {"answer": self.DEFAULT_ANSWER,
                    "source": "today_below_threshold", "n": 0,
                    "answer_kind": "none",
                    "candidate": (table[0] if table else None), "day": day,
                    "skipped_unknown": unknown_today,
                    "today_best": known_today[0]["max"],
                    "min_stamina": threshold,
                    "threshold_skipped": True}

        hist = self.history_ranking(7, variant=variant, metric=metric)
        unknown_hist = sum(1 for r in hist if r["kind"] == "unknown")
        known_hist = [r for r in hist if self._known_kind(r)]
        hist_pool = (
            [r for r in known_hist if float(r["avg"]) >= threshold]
            if threshold > 0 else known_hist
        )
        if hist_pool:
            top, guard = self._safeguard_pick(hist_pool, "avg")
            info = {"answer": top["answer"], "source": "history", "n": top["days"],
                    "avg": top["avg"], "max": top["max"], "days": top["days"],
                    "answer_kind": top["kind"],
                    "candidate": (table[0] if table else None), "day": day,
                    "skipped_unknown": unknown_hist,
                    "today_best": known_today[0]["max"] if known_today else None,
                    "history_best": known_hist[0]["avg"] if known_hist else None,
                    "min_stamina": threshold}
            if guard:
                info["safeguard"] = guard
            return info

        return {"answer": self.DEFAULT_ANSWER, "source": "default", "n": 0,
                "answer_kind": "none",
                "candidate": (table[0] if table else None), "day": day,
                "skipped_unknown": unknown_hist if hist else unknown_today,
                "today_best": known_today[0]["max"] if known_today else None,
                "history_best": known_hist[0]["avg"] if known_hist else None,
                "min_stamina": threshold,
                "threshold_skipped": threshold > 0}

    def _pretty(self, answer: str) -> str:
        """显示用：@QQ → @机器人昵称（未配置昵称时 @bot）。"""
        return pretty_answer(answer, self.bot_name)

    @staticmethod
    def _kind_label(kind: str) -> str:
        return {"at": "真@", "text": "纯文字", "unknown": "类型未知"}.get(kind, "")

    def _kind_suffix(self, answer: str, kind: str) -> str:
        """统计展示：只给含 @ 的供奉词标类型；不带 @ 的一律不显示。"""
        if kind == "none" or "@" not in (answer or ""):
            return ""
        label = self._kind_label(kind)
        return f"（{label}）" if label else ""

    def _display_answer(self, row: dict[str, Any], limit: int = 40) -> str:
        raw = str(row.get("raw_answer") or row.get("answer") or row.get("key") or "")
        name = self._pretty(raw)
        if row.get("kind") == "none":
            name = re.sub(r"\s|[\u200b\u200c\u200d\ufeff\u2060]",
                          lambda m: "␠" if m[0] == " " else f"⟨U+{ord(m[0]):04X}⟩", name)
        if limit and len(name) > limit:
            name = name[:limit] + "…"
        return f"{name}{self._kind_suffix(raw, row.get('kind') or row.get('answer_kind') or '')}"
    def _recommend_kind_label(self, info: dict[str, Any]) -> str:
        return self._kind_suffix(
            info.get("answer") or "", info.get("answer_kind") or ""
        )

    def _format_safeguard(self, guard: dict[str, Any]) -> str:
        metric = "最高" if guard.get("metric") == "max" else "均"
        value = (
            f"{guard['to_value']:+d}" if guard.get("metric") == "max"
            else f"{guard['to_value']:+.1f}"
        )
        return (
            f"保险：{self._pretty(guard['from_answer'])[:16]}"
            f"{self._kind_suffix(guard['from_answer'], guard['from_kind'])}"
            f" 未达最高 {guard['misses']}/{guard['from_n']}，最低 {guard['from_min']:+d} 低于第二名 "
            f"{self._pretty(guard['to_answer'])[:16]}"
            f"{self._kind_suffix(guard['to_answer'], guard['to_kind'])}"
            f" 的{metric} {value}，已改用第二名"
        )

    def recommend(self, day: str | None = None) -> str:
        """今天该回哪句话（当天最高/保险 → 最近7天平均 → 默认）。"""
        return self.recommend_info(day)["answer"]

    def ranking(self, variant: str, metric: str, *, day: str | None = None,
                days: int | None = None, limit: int = 3) -> list[dict[str, Any]]:
        """按变体/指标取前 N 名（max 优先，次数次之）。

        · day 指定某天；days 指定最近 N 天；都不传 = 全部保留记录（历史）。
        · 火精灵 metric="stamina"；幽影 metric="spirit"。
        · 同一供奉词可能同时有 at/text 两种类型，分开排名，避免混算。
        """
        now = time.time()
        rows = self._read_records()
        if day:
            rows = [r for r in rows if r.get("date") == day]
        elif days:
            keep = {self._today(now - i * 86400) for i in range(max(1, int(days)))}
            rows = [r for r in rows if r.get("date") in keep]
        table: dict[tuple[str, str], dict[str, Any]] = {}
        reps: dict[tuple[str, str], str] = {}
        for r in rows:
            if r.get("variant") != variant:
                continue
            raw, key = self._sample_answer(r)
            val = r.get(metric)
            if not raw or val is None:
                continue
            if str(r.get("tier") or "") in ("跳过", "未响应"):
                continue
            if not rankable_answer(raw, r):
                continue
            try:
                value = int(val)
            except (TypeError, ValueError):
                continue
            if not key:
                continue
            kind = self._record_answer_kind(r)
            ckey = (key, kind)
            if ckey not in reps or (
                re.match(r"^@\d{5,12}", raw) and not re.match(r"^@\d{5,12}", reps[ckey])
            ):
                reps[ckey] = raw
            slot = table.setdefault(ckey, {"key": key, "kind": kind, "values": []})
            slot["values"].append(value)

        out = []
        for ckey, slot in table.items():
            vals = slot["values"]
            out.append({
                "answer": reps.get(ckey) or slot["key"],
                "key": slot["key"],
                "kind": slot["kind"],
                "n": len(vals),
                "max": max(vals),
                "min": min(vals),
                "avg": round(sum(vals) / len(vals), 1),
            })
        out.sort(key=lambda row: (-row["max"], -row["n"], row["answer"]))
        return out[:max(0, int(limit or 0))]

    def format_summary(self, day: str | None = None, days: int | None = None) -> str:
        """先展示当天实测最高值，保险推荐单列，避免替换榜首。"""
        now = time.time()
        if days is not None and not 1 <= days <= 30:
            return "请输入 1 至 30 天，例如 /祭品 3"
        if days:
            dates = {self._today(now - i * 86400) for i in range(days)}
            title = f"【近 {days} 天祭品】"
        else:
            day = day or self._today(now)
            dates = {day}
            title = ("【今日祭品】" + day[5:].replace("-", "/") if day == self._today(now)
                     else f"【历史祭品】{day}")
        s = self.summary(day=day, days=days)
        lines = [title]
        if not s["total"]:
            return title + "\n暂无记录"
        counts = [f"{s['total']} 次"]
        if s["groups"]:
            counts.insert(0, f"{s['groups']} 群")
        if s["manual"]:
            counts.append(f"手动录入 {s['manual']} 条")
        lines[0] += "  ·  " + " · ".join(counts)

        def show(title: str, unit: str, table: list[dict[str, Any]]) -> None:
            rows = [r for r in table if self._known_kind(r)]
            lines.extend(["", title])
            if not rows:
                lines.append("暂无可排名的供奉词")
                return
            for index, row in enumerate(rows[:3], 1):
                lines.append(f"{index}. {row['max']:+d}{unit}  {self._display_answer(row)}")
                lines.append(f"    达到最高 {row['max_count']}/{row['n']} 次 · {row['max_count']/row['n']:.0%}")
            pick, guard = self._safeguard_pick(rows, "max")
            if guard:
                lines.append(f"保险推荐 {pick['max']:+d}{unit}  {self._display_answer(pick)}")

        show("🔥 火精灵", "体力", s["answers"])
        shade = [r for r in self._read_records() if r.get("date") in dates and r.get("variant") == "shade"]
        show("🌙 幽影", "灵视", self._answer_table(shade, variant="shade", metric="spirit"))
        if s["answer_missing"]:
            lines.extend(["", f"其中 {s['answer_missing']} 条无供奉词，未参与排名"])
        return "\n".join(lines)
