"""日志：详细滚动文件 + 控制台，全部模块共用这一个 logger。

文件日志默认 INFO，可独立配置为 DEBUG。
"""
from __future__ import annotations

import json
import logging
import os
import re
from collections import deque
from logging.handlers import RotatingFileHandler, TimedRotatingFileHandler
from pathlib import Path
from typing import Any

logger = logging.getLogger("fishing")

DEFAULT_LEVEL = "INFO"               # 文件默认级别（要详细排障可在配置里改 DEBUG）
DEFAULT_CONSOLE_LEVEL = "INFO"       # 终端控制台默认只看关键
MAX_BYTES = 16 * 1024 * 1024
BACKUP_COUNT = 5
CONSOLE_LEVEL = logging.INFO

_console_handler: logging.Handler | None = None
_console_level: Any = DEFAULT_CONSOLE_LEVEL

_LEVELS = {
    "CRITICAL": logging.CRITICAL,
    "ERROR": logging.ERROR,
    "WARNING": logging.WARNING,
    "WARN": logging.WARNING,
    "INFO": logging.INFO,
    "DEBUG": logging.DEBUG,
    "NOTSET": logging.NOTSET,
}

_SENSITIVE_KEYS = ("token", "password", "secret", "authorization", "cookie")
_RE_URL_QUERY = re.compile(r"(https?://[^\s?#]+)\?[^\s]*")


def parse_level(value: Any) -> int:
    """把 DEBUG/INFO/WARNING 转成 logging 级别；非法值按 DEBUG。"""
    if isinstance(value, int):
        return value
    return _LEVELS.get(str(value or "").strip().upper(), logging.DEBUG)


def parse_console_level(value: Any) -> int:
    """控制台显示级别；非法值回退 INFO，避免把终端刷爆。"""
    if isinstance(value, int):
        return value
    return _LEVELS.get(str(value or "").strip().upper(), logging.INFO)


def set_console_level(level: Any) -> int:
    """只改终端控制台 handler 的级别，文件/logger 永远 DEBUG。"""
    global _console_level
    resolved = parse_console_level(level)
    _console_level = resolved
    logger.setLevel(logging.DEBUG)
    handler = _console_handler
    if handler is not None:
        handler.setLevel(resolved)
    return resolved


# 兼容旧调用名：现在它只影响控制台，不再影响日志文件
set_log_level = set_console_level


def _fmt_value(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "1" if value else "0"
    text = str(value).replace("\r", " ").replace("\n", "\\n")
    # 下载链接/头像链接带签名查询串，日志里脱敏
    text = _RE_URL_QUERY.sub(r"\1?<redacted>", text)
    if not text:
        return '""'
    if re.search(r"[\s=\"]", text):
        return json.dumps(text, ensure_ascii=False)
    return text


def fmt_fields(fields: dict[str, Any]) -> str:
    """把诊断字段格式化成 key=value 单行文本。"""
    parts: list[str] = []
    for key, value in fields.items():
        if any(marker in key.lower() for marker in _SENSITIVE_KEYS):
            value = "***"
        parts.append(f"{key}={_fmt_value(value)}")
    return " ".join(parts)


def diag(evt: str, level: int | str = logging.DEBUG, **fields: Any) -> None:
    """结构化诊断事件：一行、可 grep，例如 evt=offer.skip uin=... gid=..."""
    resolved = parse_level(level) if isinstance(level, str) else level
    suffix = fmt_fields(fields)
    logger.log(
        resolved,
        "[fishing] evt=%s%s",
        evt,
        (" " + suffix) if suffix else "",
    )


def setup_logging(
    log_path: str | Path,
    level: Any = None,
    max_bytes: int = MAX_BYTES,
    backup_count: int = BACKUP_COUNT,
    file_level: Any = None,
    split_events: bool = False,
) -> None:
    """初始化日志：文件按 file_level（默认 INFO）；level 只控制终端控制台显示。

    split_events=True（生产 run.py）时额外拆出：
      · logs/profit.log   收益日志，永久
      · logs/offering.log 献祭日志，按天滚动保留 7 天
    主 backend.log 按小时滚动，只保留约 1 小时。
    """
    global _console_handler
    logger.setLevel(logging.DEBUG)
    desired = (
        level
        if level is not None
        else os.environ.get("FISHING_LOG_LEVEL", _console_level or DEFAULT_CONSOLE_LEVEL)
    )
    file_desired = str(file_level or DEFAULT_LEVEL).upper()
    file_level_num = _LEVELS.get(file_desired, logging.DEBUG)
    if logger.handlers:
        # 已有 handler：只调整控制台，文件按配置级别
        for handler in logger.handlers:
            if isinstance(handler, logging.FileHandler):
                handler.setLevel(file_level_num)
        _console_handler = next(
            (h for h in logger.handlers if not isinstance(h, logging.FileHandler)),
            _console_handler,
        )
        set_console_level(desired)
        return
    set_console_level(desired)
    log_path = Path(log_path)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")

    if split_events:
        file_handler = TimedRotatingFileHandler(
            log_path, when="H", interval=1, backupCount=0, encoding="utf-8"
        )
    else:
        file_handler = RotatingFileHandler(
            log_path, maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8"
        )
    file_handler.setLevel(file_level_num)
    file_handler.setFormatter(fmt)
    logger.addHandler(file_handler)

    if split_events:
        profit = logging.FileHandler(
            log_path.parent / "profit.log", encoding="utf-8"
        )
        profit.setLevel(file_level_num)
        profit.setFormatter(fmt)
        profit.addFilter(_EventFilter(
            ("evt=profit.",), ("[收益]",),
        ))
        logger.addHandler(profit)

        offering = TimedRotatingFileHandler(
            log_path.parent / "offering.log",
            when="midnight", interval=1, backupCount=7, encoding="utf-8",
        )
        offering.setLevel(file_level_num)
        offering.setFormatter(fmt)
        offering.addFilter(_EventFilter(
            ("evt=offer.", "evt=hold.", "evt=book."), ("[献祭]",),
        ))
        logger.addHandler(offering)

    # 控制台只控制显示；详细内容始终去 logs/backend.log 或 WebUI 日志页
    console = logging.StreamHandler()
    console.setLevel(parse_console_level(desired))
    console.setFormatter(fmt)
    logger.addHandler(console)
    _console_handler = console


class _EventFilter(logging.Filter):
    """按消息内容筛选事件，用于 profit/offering 分流。"""

    def __init__(self, prefixes: tuple[str, ...], markers: tuple[str, ...]):
        super().__init__()
        self.prefixes = prefixes
        self.markers = markers

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001
            return False
        return (
            any(prefix in message for prefix in self.prefixes)
            or any(marker in message for marker in self.markers)
        )


def log_files(log_path: str | Path, max_files: int = 3) -> list[Path]:
    """当前日志 + 最近 N 个轮转文件，按从旧到新排序（支持按小时/天滚动）。"""
    path = Path(log_path)
    files: list[Path] = []
    try:
        for item in path.parent.glob(path.name + ".*"):
            if item.is_file():
                files.append(item)
    except OSError:
        pass
    files.sort(key=lambda p: p.stat().st_mtime)
    selected = files[-(max(1, max_files) - 1):] if max_files > 1 else []
    selected.append(path)
    return [p for p in selected if p.exists()]


def log_sources(log_path: str | Path) -> dict[str, Path]:
    """日志来源：backend / profit / offering。"""
    base = Path(log_path)
    return {
        "backend": base,
        "profit": base.parent / "profit.log",
        "offering": base.parent / "offering.log",
    }


def _tail_lines(path: Path, limit: int) -> list[str]:
    """只读文件尾部字节，避免每次状态轮询把 5×16MB 日志全读一遍。"""
    try:
        size = path.stat().st_size
        if size <= 0:
            return []
        read_bytes = min(size, max(65536, limit * 512))
        with path.open("rb") as fh:
            fh.seek(size - read_bytes)
            data = fh.read()
        text = data.decode("utf-8", errors="replace")
        lines = text.splitlines()
        if size > read_bytes and lines:
            lines = lines[1:]  # 第一行可能是截断的半行
        return lines[-limit:]
    except OSError:
        return []


def read_log_lines(
    log_path: str | Path, limit: int = 400, max_files: int = 3
) -> list[str]:
    """读取日志尾部，包含轮转文件；limit 为总行数上限。"""
    limit = max(1, int(limit))
    lines: deque[str] = deque(maxlen=limit)
    for path in reversed(log_files(log_path, max_files=max_files)):
        remaining = limit - len(lines)
        if remaining <= 0:
            break
        lines.extendleft(reversed(_tail_lines(path, remaining)))
    return list(lines)
