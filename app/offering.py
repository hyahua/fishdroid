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


# ---------------------------------------------------------------- 采集器


class OfferingBook:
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
        if reason != "timeout":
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
        is_end_text = bool(parse_settlement(text)) or any(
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
