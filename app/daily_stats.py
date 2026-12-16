"""每日钓鱼统计：按账号 + 本地日期累计抛竿数与金币变化。

- 抛竿数：相邻两次记录页「抛竿次数」的差值累加。
- 收益：相邻两次记录页「持有金币」的差值累加（负数为购物/升级支出）。
- 每天 0 点归档前一天，并用最后一次已知记录建立新一天基线。
- 存储：data/fishing_daily.json，保留最近 365 天。
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

from .state import DATA_ROOT

KEEP_DAYS = 365


def _today(now: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(now))


class DailyStats:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else DATA_ROOT / "fishing_daily.json"
        self._lock = threading.Lock()
        self._data: dict[str, Any] | None = None

    # -------------------------------------------------- 存储

    def _load(self) -> dict[str, Any]:
        if self._data is not None:
            return self._data
        data: dict[str, Any] = {"version": 1, "accounts": {}}
        try:
            if self.path.is_file():
                parsed = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(parsed, dict) and isinstance(parsed.get("accounts"), dict):
                    data = parsed
        except Exception:  # noqa: BLE001
            data = {"version": 1, "accounts": {}}
        self._data = data
        return data

    def _save(self) -> None:
        data = self._load()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        tmp.replace(self.path)

    @staticmethod
    def _prune(account_days: dict[str, Any], today: str) -> None:
        days = sorted(account_days)
        for day in days[:-KEEP_DAYS]:
            if day != today:
                account_days.pop(day, None)

    # -------------------------------------------------- 记录页

    def record_snapshot(self, uin: str, rec: dict[str, Any],
                        state: dict[str, Any], now: float | None = None) -> dict[str, Any]:
        """处理一次记录页快照；返回 {bucket, delta_casts, delta_coins, anomaly}。"""
        now = time.time() if now is None else float(now)
        uin = str(uin or "")
        day = _today(now)
        with self._lock:
            data = self._load()
            accounts = data.setdefault("accounts", {})
            days = accounts.setdefault(uin, {})
            self._archive_before(days, day, now)

            bucket = days.get(day)
            if bucket is None:
                last_casts = state.get("stats_last_casts")
                last_coins = state.get("stats_last_coins")
                last_ts = float(state.get("stats_last_ts") or 0)
                has_last = last_casts is not None or last_coins is not None
                bucket = {
                    "date": day,
                    "first_ts": last_ts or now,
                    "last_ts": now,
                    "first_casts": last_casts,
                    "last_casts": last_casts,
                    "casts": 0,
                    "first_coins": last_coins,
                    "last_coins": last_coins,
                    "income": 0,
                    "records": 0,
                    "archived": False,
                    "archived_at": 0.0,
                    "partial": not has_last,
                    "baseline": "state" if has_last else "record",
                    "anomaly": False,
                }
                days[day] = bucket

            delta_casts = 0
            delta_coins = 0
            anomaly = False

            casts = rec.get("casts")
            if casts is not None:
                casts = int(casts)
                prev_casts = bucket.get("last_casts")
                if prev_casts is None:
                    bucket["first_casts"] = casts
                    bucket["last_casts"] = casts
                else:
                    prev_casts = int(prev_casts)
                    if casts < prev_casts:
                        anomaly = True
                        bucket["anomaly"] = True
                        bucket["first_casts"] = casts
                        bucket["casts"] = 0
                    else:
                        delta_casts = casts - prev_casts
                        bucket["casts"] = int(bucket.get("casts") or 0) + delta_casts
                    bucket["last_casts"] = casts
                state["stats_last_casts"] = casts

            coins = rec.get("coins")
            if coins is not None:
                coins = int(coins)
                prev_coins = bucket.get("last_coins")
                if prev_coins is None:
                    bucket["first_coins"] = coins
                    bucket["last_coins"] = coins
                else:
                    prev_coins = int(prev_coins)
                    delta_coins = coins - prev_coins
                    bucket["income"] = int(bucket.get("income") or 0) + delta_coins
                    bucket["last_coins"] = coins
                state["stats_last_coins"] = coins

            state["stats_last_ts"] = now
            bucket["last_ts"] = now
            bucket["records"] = int(bucket.get("records") or 0) + 1
            if bucket.get("baseline") == "midnight" and bucket["records"] > 0:
                bucket["partial"] = False

            self._save()
            return {
                "bucket": dict(bucket),
                "delta_casts": delta_casts,
                "delta_coins": delta_coins,
                "anomaly": anomaly,
            }

    def _archive_before(self, days: dict[str, Any], today: str, now: float) -> bool:
        changed = False
        for day, bucket in days.items():
            if day < today and not bucket.get("archived"):
                bucket["archived"] = True
                bucket["archived_at"] = now
                changed = True
        return changed

    # -------------------------------------------------- 0 点归档

    def roll_day(self, uin: str, state: dict[str, Any],
                 now: float | None = None) -> bool:
        """跨天时归档前一天，并用最后一次已知记录建立新一天基线。"""
        now = time.time() if now is None else float(now)
        uin = str(uin or "")
        day = _today(now)
        with self._lock:
            data = self._load()
            accounts = data.setdefault("accounts", {})
            days = accounts.setdefault(uin, {})
            changed = self._archive_before(days, day, now)
            if day not in days:
                casts = state.get("record_casts")
                coins = state.get("coins")
                if casts is not None or coins is not None:
                    days[day] = {
                        "date": day,
                        "first_ts": now,
                        "last_ts": now,
                        "first_casts": casts,
                        "last_casts": casts,
                        "casts": 0,
                        "first_coins": coins,
                        "last_coins": coins,
                        "income": 0,
                        "records": 0,
                        "archived": False,
                        "archived_at": 0.0,
                        "partial": True,
                        "baseline": "midnight",
                        "anomaly": False,
                    }
                    state["stats_last_casts"] = casts
                    state["stats_last_coins"] = coins
                    state["stats_last_ts"] = now
                    changed = True
            before = len(days)
            self._prune(days, day)
            if len(days) < before:
                changed = True
            if changed:
                self._save()
            return changed

    # -------------------------------------------------- 查询

    def today(self, uin: str, now: float | None = None) -> dict[str, Any]:
        now = time.time() if now is None else float(now)
        day = _today(now)
        with self._lock:
            bucket = self._load().get("accounts", {}).get(str(uin or ""), {}).get(day)
            if not bucket:
                return {
                    "date": day, "casts": 0, "income": 0, "records": 0,
                    "record_casts": None, "coins": None, "partial": True,
                }
            out = dict(bucket)
            out["record_casts"] = out.get("last_casts")
            out["coins"] = out.get("last_coins")
            return out

    def day(self, uin: str, date: str) -> dict[str, Any] | None:
        """取指定账号、指定日期的 bucket；没有则 None。"""
        with self._lock:
            bucket = (
                self._load()
                .get("accounts", {})
                .get(str(uin or ""), {})
                .get(str(date or ""))
            )
            if not bucket:
                return None
            out = dict(bucket)
            out["record_casts"] = out.get("last_casts")
            out["coins"] = out.get("last_coins")
            return out

    def rows(self, uin: str, days: int = 90) -> list[dict[str, Any]]:
        with self._lock:
            account_days = self._load().get("accounts", {}).get(str(uin or ""), {})
            out = []
            for day in sorted(account_days, reverse=True)[:max(1, int(days))]:
                bucket = dict(account_days[day])
                bucket["record_casts"] = bucket.get("last_casts")
                bucket["coins"] = bucket.get("last_coins")
                out.append(bucket)
            return out


_singleton: DailyStats | None = None


def get_daily_stats() -> DailyStats:
    global _singleton
    if _singleton is None:
        _singleton = DailyStats()
    return _singleton
