"""收竿随机词：自定义词库 + 随机钓鱼词生成。

- 自定义词库在全局配置 `reel_library`（数组或多行文本）。
- 账号开关 `reel_use_library` / `reel_use_random`，都开各 50%。
- 收竿指令本身可替换为抽中的词（游戏把任意回复当收竿）。
"""
from __future__ import annotations

import secrets

# 常用汉字池（控制长度，避免生成过长词库）
_HAN_POOL = (
    "钓鱼收竿上鱼丰收幽影火精灵灵视业力体力背包记录抛竿星孔轮转倒转编织双生"
    "潮引夜潮深海长明归墟镜鲤神话传说稀有罕见珍贵宝石护符镶嵌"
)

_LETTERS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
_DIGITS = "0123456789"
_SYMBOLS = "!@#$%^&*()-_=+[]{};:,.<>/?~"


def load_library(plugin) -> list[str]:
    """读取全局自定义词库；兼容数组或多行文本。"""
    raw = plugin._get("reel_library", [])
    if isinstance(raw, str):
        parts = raw.replace("\r", "\n").split("\n")
    elif isinstance(raw, (list, tuple)):
        parts = list(raw)
    else:
        parts = []
    out = []
    for part in parts:
        text = str(part or "").strip()
        if text:
            out.append(text)
    return out


def random_reel_word() -> str:
    """生成 1~24 字的随机钓鱼词：字母/数字/符号/汉字随机组合。"""
    pools = [_LETTERS, _DIGITS, _SYMBOLS, _HAN_POOL]
    # 随机选 1~4 类字符池，避免每条都固定含全部类型
    count = secrets.randbelow(len(pools)) + 1
    chosen = secrets.SystemRandom().sample(pools, count)
    alphabet = "".join(chosen)
    length = secrets.randbelow(24) + 1
    return "".join(secrets.choice(alphabet) for _ in range(length))


def pick_reel_word(plugin) -> str | None:
    """按账号开关决定收竿词；返回 None 表示仍用默认「收竿」。"""
    use_library = bool(plugin._acc_get("reel_use_library", False))
    use_random = bool(plugin._acc_get("reel_use_random", False))
    if not use_library and not use_random:
        return None

    library = load_library(plugin)
    if use_library and use_random:
        # 两个都开：各 50% 概率；词库为空时直接用随机词
        if library and secrets.randbelow(2) == 0:
            return secrets.choice(library)
        return random_reel_word()
    if use_library:
        return secrets.choice(library) if library else None
    return random_reel_word()
