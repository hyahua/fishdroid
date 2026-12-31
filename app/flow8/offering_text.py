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

# ---------------------------------------------------------------- 文案识别

SHADE_PROMPT_MARKER = "献上你的贡品"
FIRE_PROMPT_MARKER = "献上贡品"
# 先精确尾巴、后叙事兜底；结算文案「随着你投入贡品…」没有「献上」，不会误判
PROMPT_MARKERS = (
    (SHADE_PROMPT_MARKER, "shade"),
    (FIRE_PROMPT_MARKER, "fire"),
)
NO_RESPONSE_MARKERS = ("什么也没有发生", "不再理你", "幽影消散")
SKIPPED_TIER = "跳过"
NO_RESPONSE_TIER = "未响应"
SHADE_HOLD_TTL = 600.0
# 献祭提示只 @ 昵称时，用「最近一次成功收竿」反推账号的时间窗
REEL_INFER_WINDOW = 180.0

RE_STAMINA_LOSS = re.compile(r"[（(]\s*(?:你)?(?:失去|消耗|减少)了?\s*(\d+)\s*体力\s*[）)]")
RE_STAMINA_GAIN = re.compile(
    r"[（(]\s*(?:你)?(?:恢复|获得|增加|提升)了?\s*(\d+)\s*体力\s*[）)]"
)
RE_SPIRIT = re.compile(r"[（(]\s*灵视提升\s*(\d+)\s*[）)]")
RE_KARMA = re.compile(r"[（(]\s*业力提升\s*(\d+)\s*[）)]")
RE_ITEM = re.compile(r"【([^】]{1,14})】")


def item_name_from_text(text: str) -> str | None:
    """从结算/物品消息里取【物品名】，但先剥掉开头的 @群名片。

    群名片本身可能带【无匣挑战19/41】之类的后缀，直接 RE_ITEM.search 会把它
    误当成掉落物。
    """
    value = re.sub(r"^\s*@\S+\s*", "", str(text or ""), count=1)
    m = RE_ITEM.search(value)
    return m.group(1).strip() if m else None

# 兜底：事件里拿不到 At 组件时，直接从文案里抠被 @ 的号
RE_AT_TINYID = re.compile(r"at_tinyid=(\d+)(?!\d)", re.IGNORECASE)
RE_AT_SIMPLE = re.compile(r"\[At:(\d+)(?!\d)\]", re.IGNORECASE)
RE_AT_PREFIX_DIGITS = re.compile(r"@(\d{3,12})(?!\d)")
RE_AT_MD_PARAM = re.compile(r"(?:at_tinyid|uin|qq)=(\d{5,12})(?!\d)", re.IGNORECASE)
RE_AT_ANGLE = re.compile(r"<@!?(\d{5,12})(?!\d)>")
RE_AT_BRACKET = re.compile(r"\[@(\d{5,12})(?!\d)\]")
RE_AT_NAME_QQ = re.compile(r"@[^\s@()\[\]]{1,24}\((\d{5,12})(?!\d)\)")


def mentions_from_text(text: str) -> list[str]:
    """从消息文本里抠出被 @ 的 QQ 号（At 组件拿不到时的兜底）。"""
    raw = str(text or "")
    out: list[str] = []
    for pat in (
        RE_AT_TINYID, RE_AT_SIMPLE, RE_AT_CQ, RE_AT_PREFIX_DIGITS,
        RE_AT_MD_PARAM, RE_AT_ANGLE, RE_AT_BRACKET, RE_AT_NAME_QQ,
    ):
        for m in pat.finditer(raw):
            qq = m.group(1)
            if qq not in out:
                out.append(qq)
    return out


RE_MENTION_MD_NAME = re.compile(r"\[([^\]]{1,40})\]\([^)]*(?:at_tinyid|uin|qq)=\d+[^)]*\)")
RE_MENTION_PLAIN_NAME = re.compile(r"@([^\s()]{1,24})\(\d{5,12}\)")
RE_AT_NAME = re.compile(r"@([^\s@()\[\]]{1,24})")


def mention_names(text: str) -> list[str]:
    """从各种 @ 形态里抠出**显示名字**（markdown/纯文字 @名字 QQ/普通 @名字）。

    游戏的提示可能是 `[@花花火](...at_tinyid=227...)` 或 `@花花火(227)`：
    clean_answer 会把它变成 @227，名字就丢了；献祭归属必须先用名字对上群名片/昵称。
    """
    raw = str(text or "")
    out: list[str] = []

    def add(name: str) -> None:
        name = str(name or "").replace("\u200b", "").strip().lstrip("@").strip()
        name = name.strip("，,。.：:；;！!？?、")
        if not name or name.isdigit():
            return
        if name not in out:
            out.append(name)

    for m in RE_MENTION_MD_NAME.finditer(raw):
        add(m.group(1))
    for m in RE_MENTION_PLAIN_NAME.finditer(raw):
        add(m.group(1))
    for m in RE_AT_NAME.finditer(raw):
        add(m.group(1))
    return out

VARIANT_LABEL = {"fire": "火精灵", "shade": "幽影"}

# 献祭场景的叙事关键词：没有 pending 时用它兜底判断这条结算是不是献祭
OFFERING_NARRATIVE = ("投入贡品", "篝火", "紫焰", "精灵", "幽影")

# 结算文案特征：这些词一旦出现，说明是“结果”而不是“提示”，不能再建 pending
_RESULT_HINTS = (
    "你恢复了", "你失去了", "灵视提升", "业力提升",
    "融入了你的躯体", "身体发生了不可知的变化",
)


def _looks_like_offering_result(text: str) -> bool:
    """提示 vs 结算：结算有明确的体力/灵视/业力变化，不能当新提示。"""
    t = str(text or "")
    if any(marker in t for marker in NO_RESPONSE_MARKERS):
        return True
    if any(marker in t for marker in _RESULT_HINTS):
        return True
    try:
        return bool(parse_settlement(t))
    except Exception:  # noqa: BLE001
        return False


def detect_variant_info(text: str) -> tuple[str | None, str]:
    """判断献祭变体，并返回判定来源（marker:xxx / narrative / none）。

    1. 先认精确尾巴「献上贡品 / 献上你的贡品」；
    2. 结算/超时文案直接排除，避免把“精灵们融入躯体”当成新提示；
    3. 尾巴缺失时按明显叙事特征认：
       · 幽影：幽影 + 贡品/半透明/篝火/紫色火焰
       · 火精灵：火精灵 + 篝火/火焰/献上，或 精灵 + 篝火堆旁
    """
    t = str(text or "")
    for marker, variant in PROMPT_MARKERS:
        if marker in t:
            return variant, f"marker:{marker}"
    if _looks_like_offering_result(t):
        return None, "none"
    # 兜底：只有「献上」和「贡品」同时出现也算提示
    if "献上" in t and "贡品" in t:
        if "幽影" in t:
            return "shade", "narrative:幽影"
        if "火精灵" in t or "精灵" in t:
            return "fire", "narrative:火精灵"
    # 明显叙事特征（即使尾巴被协议端/引用格式吞掉也能继续采集）
    if "幽影" in t and any(k in t for k in ("贡品", "半透明", "篝火", "紫色火焰")):
        return "shade", "narrative:幽影"
    if "火精灵" in t and any(k in t for k in ("篝火", "火焰", "献上")):
        return "fire", "narrative:火精灵"
    if "精灵" in t and "篝火堆旁" in t:
        return "fire", "narrative:篝火精灵"
    return None, "none"


def detect_variant(text: str) -> str | None:
    """判断是不是献祭提示，是的话返回精灵变体。"""
    return detect_variant_info(text)[0]


def detect_tier(text: str) -> str:
    """结算的叙事档位。"""
    t = str(text or "")
    if "不可知的变化" in t:
        return "不可知"
    if "爆发起来" in t:
        return "爆发"
    if "稍稍变亮" in t:
        return "微光"
    return "其它"


def parse_settlement(text: str) -> dict[str, Any] | None:
    text = str(text or "")
    result = _cached_settlement(text) if len(text) <= 2048 else _parse_settlement(text)
    return result.copy() if result else None


@lru_cache(maxsize=128)
def _cached_settlement(text):
    return _parse_settlement(text)


def _parse_settlement(text: str) -> dict[str, Any] | None:
    """解析结算消息；不是结算就返回 None。"""
    t = str(text or "")
    if not t:
        return None
    out: dict[str, Any] = {
        "stamina": None,
        "spirit": None,
        "karma": None,
        "item": None,
        "tier": detect_tier(t),
    }
    if m := RE_STAMINA_LOSS.search(t):
        out["stamina"] = -int(m.group(1))
    elif m := RE_STAMINA_GAIN.search(t):
        out["stamina"] = int(m.group(1))
    if m := RE_SPIRIT.search(t):
        out["spirit"] = int(m.group(1))
    if m := RE_KARMA.search(t):
        out["karma"] = int(m.group(1))
    item = item_name_from_text(t)
    if item:
        out["item"] = item

    # 至少要认出一个结算数值，否则这条消息不是结算
    if out["stamina"] is None and out["spirit"] is None and out["karma"] is None:
        return None
    return out


RE_MENTION_MD = re.compile(r"\[([^\]]*)\]\([^)]*(?:at_tinyid|uin|qq)=(\d+)[^)]*\)")  # [@名字](...uin=QQ...)
RE_MENTION_PLAIN = re.compile(r"@[^\s()]{1,24}\((\d{5,12})\)")            # @名字(QQ)
RE_AT_TAG = re.compile(r"\[At:(\d+)\]")                                   # [At:QQ]
RE_AT_CQ = re.compile(r"\[CQ:at,(?:qq|id)=(\d{5,12})(?!\d)[^\]]*\]", re.IGNORECASE)  # [CQ:at,qq=QQ] / id=QQ
RE_CQ_REPLY = re.compile(r"\[CQ:reply,[^\]]*\]", re.IGNORECASE)          # 引用段不属于供奉词
# 旧版把答案截到 40 字，可能把 CQ at 截断（如 "[CQ:at,qq=38896"）：仍按「只 @」认
RE_CQ_AT_TRUNC = re.compile(r"\[CQ:at,qq=\d{2,12}\s*$", re.IGNORECASE)
RE_KEY_AT = re.compile(r"^@\d{5,12}(?=\s|$)")
RE_AT_PREFIX = re.compile(r"^@(\d{5,12})\s*(.*)$", re.S)


def pretty_answer(answer: str, bot_name: str = "") -> str:
    """显示用：把 @QQ 缩成 @机器人名（默认 @bot），好让后面的供奉词露出来。

    旧版 40 字符截断留下的 `[CQ:at,qq=...`（游戏机器人号码的前缀，已不完整、
    无法还原），但语义就是「只 @机器人」，一律显示为 @机器人名。
    """
    text = str(answer or "")
    name = str(bot_name or "").strip() or "bot"
    if RE_CQ_AT_TRUNC.search(text):
        tail = RE_CQ_AT_TRUNC.sub("", text).strip()
        tail = re.sub(r"\[CQ:[^\]]*\]?", "", tail).strip()   # 顺带剥掉引用段残留
        return f"@{name} {tail}".strip()
    m = RE_AT_PREFIX.match(text)
    if m:
        tail = m.group(2).strip()
        return f"@{name} {tail}".strip()
    return text


def answer_key(answer: str) -> str:
    """聚合口径键：@具体QQ 统一成 @bot，截断的 CQ 残段也认作「只 @」。

    供奉词的区别在「带不带 @」和 @ 后面的文字，@ 的是哪个号不影响归类
    （始终是同一个钓鱼机器人）；所以聚合时把号码抹平，但绝不动 tail。
    """
    a = clean_answer(answer)
    if RE_CQ_AT_TRUNC.search(a):
        a = RE_CQ_AT_TRUNC.sub("", a).strip()
        a = f"@bot {a}".strip()
    a = re.sub(r"\[CQ:[^\]]*\]?", "", a, flags=re.IGNORECASE).strip()
    if RE_KEY_AT.match(a):
        a = RE_KEY_AT.sub("@bot", a, count=1)
    elif a.startswith("@bot"):
        pass
    return re.sub(r"\s+", " ", a).strip()


def clean_answer(text: str) -> str:
    """把供奉词规整成可比对的文本。

    @ 机器人 是供奉词的一部分：「@机器人 999」「@机器人」（只 @）和「999」
    （不带 @）是三种不同的供奉词，收益也各不相同，统计时必须分开。
    这里只把各种 @ 渲染形态统一成 @QQ 前缀，绝不把 @ 去掉。
    """
    t = str(text or "")
    # 引用段是消息元数据，不属于供奉词本身
    t = t.replace("\u2005", " ")          # 微信式窄空格（协议端偶发）
    t = RE_CQ_REPLY.sub("", t)
    # 各种 @ 形态 → 统一的 @QQ
    t = RE_MENTION_MD.sub(lambda m: f"@{m.group(2)}", t)
    t = RE_MENTION_PLAIN.sub(lambda m: f"@{m.group(1)}", t)
    t = RE_AT_TAG.sub(lambda m: f"@{m.group(1)}", t)
    t = RE_AT_CQ.sub(lambda m: f"@{m.group(1)}", t)
    t = re.sub(r"\[引用消息[^\]]*\]", "", t)     # [引用消息(...)]
    # At 段和 markdown 文本同时存在时会拼出 @111@111；同一个号只保留一个
    t = re.sub(r"@(\d{5,12})(?:@\1)+", r"@\1", t)
    return re.sub(r"\s+", " ", t).strip()


CONTROL_ANSWER_PREFIXES = (
    "收竿", "签到", "背包", "钓鱼记录", "护符",
    "升级鱼塘", "升级", "使用", "丢弃", "分解", "发送",
    "装备", "卸下", "购买", "出售", "强化", "兑换", "领取",
    "/", "／",
)


def is_control_answer(text: str) -> bool:
    """控制指令/本地操作不能当供奉词，也不能参与最优词统计。"""
    value = clean_answer(text)
    if not value:
        return False
    if re.match(r"^抛竿(?:$|[\s0-9])", value):
        return True
    if value.startswith(CONTROL_ANSWER_PREFIXES):
        return True
    if re.fullmatch(r"使用\s*\d+.*", value):
        return True
    return False


def rankable_answer(raw: str, record: dict[str, Any]) -> bool:
    if clean_answer(raw) == "抛竿":
        return record.get("cast_offering") is True
    return not is_control_answer(raw)


def _repair_answer(raw: str, known_qqs: list[str]) -> str:
    """把一条历史供奉词修成干净形态（供 repair_records 使用）。"""
    if not raw:
        return raw
    a = clean_answer(raw)
    if RE_CQ_AT_TRUNC.search(a):
        m = re.search(r"\[CQ:at,qq=(\d{2,12})\s*$", a, re.IGNORECASE)
        digits = m.group(1) if m else ""
        tail = RE_CQ_AT_TRUNC.sub("", a)
        tail = re.sub(r"\[CQ:[^\]]*\]?", "", tail).strip()
        # 截断的数字前缀能唯一对上已知机器人号 → 还原完整 @QQ；否则记「只@」
        match = ""
        if digits:
            cands = [q for q in known_qqs if q.startswith(digits)]
            if len(cands) == 1:
                match = cands[0]
        base = f"@{match}" if match else "@bot"
        return f"{base} {tail}".strip()
    if "[CQ:" in a:
        a = re.sub(r"\[CQ:[^\]]*\]?", "", a).strip()
    return a


def repair_records(path: Path, known_qqs: list[str] | None = None) -> dict[str, Any]:
    """一次性修复历史记录（offerings.jsonl）：就地重写，先备份。

    - 完整 CQ / markdown @ 形态 → @QQ
    - 截断的 CQ at：数字前缀能唯一匹配 known_qqs 时还原 @完整QQ
    - 其他 CQ 残段直接剥掉
    """
    import shutil

    known = [str(q) for q in (known_qqs or []) if str(q).isdigit()]
    path = Path(path)
    if not path.exists():
        return {"rows": 0, "changed": 0, "backup": ""}
    lines = path.read_text(encoding="utf-8").splitlines()
    out_lines: list[str] = []
    changed = 0
    for line in lines:
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except Exception:  # noqa: BLE001
            out_lines.append(line)
            continue
        old = str(row.get("answer") or "")
        new = _repair_answer(old, known)
        if new != old:
            row["answer"] = new
            changed += 1
        out_lines.append(json.dumps(row, ensure_ascii=False))
    backup = ""
    if changed:
        backup = str(path.with_suffix(path.suffix + f".bak-{time.strftime('%Y%m%d%H%M%S')}"))
        shutil.copyfile(path, backup)
        path.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    return {"rows": len(out_lines), "changed": changed, "backup": backup}


def repair_daily_archive(path: Path) -> dict[str, int]:
    """修复每日归档（offering_daily.json）里供奉词的展示字段。"""
    import shutil

    path = Path(path)
    if not path.exists():
        return {"changed": 0}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {"changed": 0}
    if not isinstance(data, dict):
        return {"changed": 0}
    changed = 0
    for day, summary in data.items():
        if not isinstance(summary, dict):
            continue
        for row in summary.get("answers") or []:
            if not isinstance(row, dict) or not row.get("answer"):
                continue
            old = str(row["answer"])
            new = _repair_answer(old, [])
            if new != old:
                row["answer"] = new
                changed += 1
    if changed:
        shutil.copyfile(path, path.with_suffix(path.suffix + f".bak-{time.strftime('%Y%m%d%H%M%S')}"))
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"changed": changed}
