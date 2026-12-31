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

from ..commands import expand_targets, is_targets_token
from ..components import Plain
from ..daily_stats import get_daily_stats
from ..logutil import diag, logger

PROFIT_RE = re.compile(r"^[\/／]收益(?:\s+(.*))?$")
PROFIT_USAGE = (
    "用法：/收益 [QQ号或@成员] [日期]\n"
    "日期：2026.11.20 / 2026-11-20，y=昨天；不填=今天\n"
    "例：/收益 @花花 y"
)


def _day_str(now: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(now))


def _parse_qq(token: str) -> str | None:
    match = re.fullmatch(r"@?([1-9]\d{4,11})", token)
    return match.group(1) if match else None


def _parse_day(token: str, now: float) -> str | None:
    low = token.lower()
    if low in ("y", "昨天", "昨日"):
        return _day_str(now - 86400)
    if low in ("今天", "今日"):
        return _day_str(now)
    match = re.fullmatch(r"(\d{4})[.\-/](\d{1,2})[.\-/](\d{1,2})", token)
    if not match:
        return None
    try:
        parsed = datetime(
            int(match.group(1)), int(match.group(2)), int(match.group(3))
        )
    except ValueError:
        return None
    return parsed.strftime("%Y-%m-%d")


def parse_profit_args(body: str, now: float | None = None) -> dict[str, Any]:
    """解析 /收益 的参数；非法参数抛 ValueError。"""
    now = time.time() if now is None else float(now)
    tokens = [token for token in re.split(r"\s+", str(body or "").strip()) if token]
    qq: str | None = None
    target_token = ""
    day = _day_str(now)
    explicit_day = False
    for token in tokens:
        if is_targets_token(token):
            parts = [p.strip() for p in re.split(r"[,，]", token) if p.strip()]
            if any(
                not p.lower().lstrip("@") in ("s", "a", "self", "all", "自己", "全部")
                and (not (p.isascii() and p.isdigit()) or not (5 <= len(p) <= 12))
                for p in parts
            ):
                raise ValueError(f"无法识别参数：{token}")
            if target_token:
                raise ValueError("QQ 只能填一个")
            target_token = token
            qq = token if token.isdigit() else None
            continue
        parsed_day = _parse_day(token, now)
        if parsed_day:
            if explicit_day:
                raise ValueError("日期只能填一个")
            day = parsed_day
            explicit_day = True
            continue
        raise ValueError(f"无法识别参数：{token}")
    return {
        "qq": qq, "target_token": target_token,
        "day": day, "explicit": explicit_day,
    }


def _signed(value: int) -> str:
    return f"+{value}" if value > 0 else str(value)


def _number(value: Any) -> str:
    return "—" if value is None else str(int(value))


def format_profit_text(
    uin: str, day: str, bucket: dict[str, Any] | None,
    now: float | None = None,
) -> str:
    """把每日统计 bucket 格式化成一条群回复。"""
    now = time.time() if now is None else float(now)
    today = _day_str(now)
    yesterday = _day_str(now - 86400)
    if day == today:
        suffix = "（今天）"
        prefix = "今日"
    elif day == yesterday:
        suffix = "（昨天）"
        prefix = "昨日"
    else:
        suffix = ""
        prefix = "当日"

    header = f"【收益】{uin} · {day}{suffix}"
    if bucket is None:
        return f"{header}\n该日期没有收益记录"

    records = int(bucket.get("records") or 0)
    total = bucket.get("record_casts")
    coins = bucket.get("coins")
    if records <= 0:
        if bucket.get("archived"):
            status = "已归档"
        elif day == today:
            status = "等待记录页"
        else:
            status = "无记录页数据"
        lines = [
            f"{prefix}抛竿：0",
            f"{prefix}收益：0",
            f"总抛竿：{_number(total)}",
            f"金币余额：{_number(coins)}",
            f"记录：0 条 · {status}",
        ]
        return f"{header}\n" + "\n".join(lines)

    casts = int(bucket.get("casts") or 0)
    income = int(bucket.get("income") or 0)
    if bucket.get("archived"):
        status = "已归档"
    elif bucket.get("partial"):
        status = "部分统计"
    else:
        status = "统计中"
    lines = [
        f"{prefix}抛竿：{casts}",
        f"{prefix}收益：{_signed(income)}",
        f"总抛竿：{_number(total)}",
        f"金币余额：{_number(coins)}",
        f"记录：{records} 条 · {status}",
    ]
    return f"{header}\n" + "\n".join(lines)
