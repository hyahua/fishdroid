"""
OCR 文本解析：把钓鱼机器人返回的两张图（钓鱼记录 / 背包）的识别结果转成结构化数据。

设计原则：
1. 只做纯文本解析，不依赖特定坐标，方便换分辨率。
2. 每个字段独立正则，抽不到就返回 None，绝不抛异常。
3. 道具效果只归类成标签（tag），具体数值单独抽，方便决策层用。
"""

from __future__ import annotations

import re
from typing import Any

# ---------------------------------------------------------------- 记录页字段

RE_STAMINA = re.compile(r"当前体力\s*[:：]?\s*(\d+)\s*/\s*(\d+)")
# 记录卡的业力与灵视相邻。道具或渎神描述里的「业力 600」不是余额。
KARMA_VALUE = r"(\d{1,3}(?:[,，]\d{3})+|\d+)"
RE_KARMA_PAIR = re.compile(
    rf"(?:当前)?业力[ \t]*[:：]?[ \t]*{KARMA_VALUE}(?:\s*/\s*\d+)?\s*(?:当前)?灵视"
)
RE_KARMA_LINE = re.compile(
    rf"^[ \t]*(?:当前)?业力[ \t]*[:：]?[ \t]*{KARMA_VALUE}(?:[ \t]*/[ \t]*\d+)?[ \t]*$",
    re.M,
)
RE_KARMA_SHORTAGE = re.compile(r"业力[ \t]*不足|(?:没有|缺少)足够(?:的)?业力")
RE_SPIRIT = re.compile(r"灵视\s*[:：]?\s*(\d+)")
RE_CASTS = re.compile(r"抛竿次数\s*[:：]?\s*(\d+)")
RE_EMPTY = re.compile(r"空竿次数\s*[:：]?\s*(\d+)")
RE_COINS = re.compile(r"持有金币\s*[:：]?\s*(\d+)")
RE_LEVEL = re.compile(r"Level\s*(\d+)")
RE_CATCH_RATE = re.compile(r"(\d+(?:\.\d+)?)\s*%[^%]{0,30}收竿率")



# ---------------------------------------------------------------- 体力不足提示

# 形如：“@我 体力不足，休息一会再来叭~  当前体力：11 / 56  恢复时间：2秒”
RE_SHORTAGE = re.compile(r"体力不足|体力不够|体力耗尽|体力已耗尽|体力见底")
RE_SHORTAGE_STAMINA = re.compile(r"(?:当前|剩余)?体力[^\d]{0,8}(\d+)\s*/\s*(\d+)")
# 允许 markdown 加粗：**恢复时间**：105秒
RE_SHORTAGE_ETA = re.compile(r"恢复时间\s*\**\s*[:：]\s*\**\s*([^\n\r,，。;；*]*)")

# 任意报告里都可能出现的体力行（只在 @我 的消息里采信）
RE_ANY_STAMINA = re.compile(r"(?:当前|剩余)?体力[^\d]{0,8}(\d+)\s*/\s*(\d+)")
# 「拾光：不消耗体力」这类免消耗状态
RE_FREE_CAST = re.compile(r"不消耗体力|免消耗")


def parse_stamina_line(text: str) -> tuple[int | None, int | None]:
    """从任意消息里抽 `当前体力 x / y`。"""
    if not text:
        return None, None
    if m := RE_ANY_STAMINA.search(text):
        return _to_int(m.group(1)), _to_int(m.group(2))
    return None, None


def has_free_cast(text: str) -> bool:
    """是否处于「抛竿不消耗体力」的状态。"""
    return bool(text and RE_FREE_CAST.search(text))


def is_cast_notice(text: str) -> bool:
    """是否是「开始抛竿」的提示（这条 @ 不是咬钩，别急着收竿）。"""
    if not text:
        return False
    if "开始抛竿" in text or "已抛竿" in text:
        return True
    # 兜底：抛竿提示里同时有钓竿信息 + 体力
    return "钓竿" in text and "当前体力" in text


RE_PERMANENT_CAST_COST = re.compile(
    r"沉锚[^\n]{0,80}?额外消耗\s*\d+\s*点?\s*体力"
)


def has_permanent_cast_cost(text: str) -> bool:
    """抛竿提示里是否带永久加耗（沉锚：每次抛竿额外消耗 N 点体力）。"""
    return bool(text and RE_PERMANENT_CAST_COST.search(text))


RE_ROD_LEVEL = re.compile(r"钓竿\s*\**\s*[:：]\s*\**\s*Lv\.?\s*(\d+)")


RE_HOT_ENDED = re.compile(
    r"手感火热[」』”）】\s*：:]{0,12}(?:效果[ \t]*)?"
    r"(?:(?:状态|增益)[ \t]*)?(?:(?:已|已经|现已|已经完全)[ \t]*)?(?:消失|结束|失效|耗尽|用完|解除|移除|过期|不再生效)"
)
RE_HOT_CAST_EFFECT = re.compile(
    r"^[ \t]*(?:[-*•>]\s+)?(?:[「『【]|\*{1,2})?手感火热"
    r"[」』】*]*(?:[ \t]*[:：]|[ \t]+剩余)", re.M
)


def hot_effect_ended(text: str) -> bool:
    return bool(RE_HOT_ENDED.search(text))


def hot_cast_effect(text: str) -> bool:
    return bool(RE_HOT_CAST_EFFECT.search(text.replace(r"\n", "\n"))) and not hot_effect_ended(text)


def giant_wave_layers(text: str) -> int | None:
    """从抛竿效果提示的脱钩率推算巨浪层数，每层对应 5%。"""
    if not text or "巨浪" not in text:
        return None
    text = text.replace("％", "%")
    rate = re.search(r"巨浪[^\n]*?每层\s*\+?\s*([\d.]+)\s*%", text)
    if rate:
        if not re.fullmatch(r"5(?:\.0+)?", rate[1]):
            return None
        # 每层的 5% 不是本次总概率。
        text = "巨浪" + text[rate.end():]
    match = re.search(
        r"巨浪[^\n]{0,100}?(\d+(?:\.\d+)?)\s*%\s*概率[^\n]{0,30}?(?:脱钩|挣脱)",
        str(text),
    )
    if not match:
        return None
    probability = float(match.group(1))
    layers = probability / 5
    if probability > 100 or layers < 0 or not layers.is_integer():
        return None
    return int(layers)


def parse_rod_level(text: str) -> int | None:
    """从抛竿提示里取鱼竿等级：**钓竿**：Lv.24『沉星祭坛』。"""
    if not text:
        return None
    match = RE_ROD_LEVEL.search(text)
    return int(match.group(1)) if match else None


DEFAULT_MISS_KEYWORDS = (
    "逃",          # 逃走了 / 逃了 / 逃脱
    "挣脱",
    "脱钩",
    "空竿",
    "跑了",
    "跑掉",
    "溜走",
    "溜了",        # 2026-10-19 新增：的鱼溜了
    "溜鱼失败",     # 2026-10-19 新增：溜鱼失败了
    "线松",        # 2026-10-19 新增：的线松了
    "断线",        # 2026-10-19 新增
    "切线",        # 2026-10-19 新增
    "没有满足",     # 2026-10-19 新增：鱼竿发出震颤，似乎没有满足某种条件
    "没咬住",
    "没有鱼",
    "没有咬住",
    "嘴脱",        # 2026-10-19 新增：的鱼嘴脱了（脱钩）
    "脱了",        # 兼容「鱼嘴脱了 / 钩脱了」
    "鱼跑了",       # 2026-10-19 新增
    "被跑了",
    "没钓到",
)


def is_miss(text: str, keywords: tuple[str, ...] | list[str] = DEFAULT_MISS_KEYWORDS) -> bool:
    """是否是空竿 / 鱼跑了。"""
    if not text:
        return False
    return any(k and k in text for k in keywords)


RE_NO_ITEM = re.compile(r"没有「(.+?)」")


BITE_POSITIVE = (
    "上钩", "咬钩", "提竿", "浮漂", "快来", "速来", "快收",
    "出线", "巨物",
    # 2026-10-19 从真实日志补的
    "发力", "稳住", "上货", "线绷", "竿身", "炸水", "中鱼", "竿尖", "动静",
)
# 游戏有时只发一条很短的「收竿」提示，不带“咬钩/上钩”等关键词。
# 只认整句，避免把“别人收竿”之类叙事文本误判成自己的收竿信号。
REEL_PROMPTS = {
    "收竿", "收杆", "收线",
    "请收竿", "请收杆", "请收线",
    "快收竿", "快收杆", "快收线",
    "立即收竿", "马上收竿", "速收竿", "赶紧收竿",
}
BITE_NEGATIVE = ("没有咬钩", "还没", "尚未", "再等", "稍等", "还没有", "没咬")

# 这些 @ 只是「还没到时候」的提示，既不收竿也不计入次数
WAIT_NOTICE = ("没有咬钩", "没咬钩", "还没有咬钩", "还没咬钩", "尚未咬钩", "再等等", "稍等", "耐心", "继续等待")


def is_wait_notice(text: str) -> bool:
    if not text:
        return False
    return any(k in text for k in WAIT_NOTICE)


BLOCKED_LAW = ("无法进行", "受到某种法则限制")
BLOCKED_SHAKE = "鱼竿发出震颤"


def blocked_notice_kind(text: str) -> str | None:
    """识别“当前操作无法进行”的提示：法则限制 / 鱼竿条件不满足 / 正在钓鱼。"""
    t = str(text or "")
    if not t:
        return None
    if any(k in t for k in BLOCKED_LAW):
        return "law"
    if BLOCKED_SHAKE in t and not re.search(r"\d+\s*(?:秒|s)", t, re.I):
        return "shake"
    if any(k in t for k in ("正在钓鱼", "正在抛竿", "正在垂钓")):
        return "busy"
    return None


# 献祭环节：收竿后有时会触发「献上贡品」，需要引用那条消息回复才算上供。
# 只认真正的提示标记；不要用裸「贡品/祭品」——钓竿「沉星祭坛」的描述里
# 会有“每一次抛竿都是一场献祭，而祭品永远是昨日的你”，会被误判。
OFFERING_KEYS = ("献上你的贡品", "献上贡品", "献上祭品")
OFFERING_TAIL_KEY = "请献上"


def is_offering(text: str) -> bool:
    if not text:
        return False
    # 抛竿提示/钓竿描述优先排除（含“开始抛竿”或“钓竿+当前体力”）
    if is_cast_notice(text):
        return False
    if any(k in text for k in OFFERING_KEYS):
        return True
    # “请献上”只在消息尾部出现才算提示，避免长叙事误命中
    return OFFERING_TAIL_KEY in text[-120:]


def is_bite_like(text: str) -> bool:
    """综合判定：含咬钩类正向词，且不含否定词。"""
    if not text:
        return False
    # 仅去掉提示开头的称呼，不把叙述中的“收竿”当指令。
    short = re.sub(
        r"^(?:\[@[^\]]+\]\([^)]*\)|\[CQ:at,[^\]]+\]|<@!?\d+>|"
        r"[@＠][^\s，,：:！!？?。]+)[\s，,：:！!？?。]+", "", text.strip()
    ).strip("。.!！?？ ")
    if "咬钩速度" in short or "咬钩概率" in short:
        return False
    if re.search(r"(?:尚未|并未|还没|没有|未|没|无)\s*(?:鱼[儿]?|任何|发现|出现)?\s*(?:上钩|咬钩|动静|巨物|中鱼)", short):
        return False
    if short in REEL_PROMPTS:
        return True
    if any(n in short for n in BITE_NEGATIVE):
        return False
    return any(p in short for p in BITE_POSITIVE)


def parse_missing_item(text: str) -> str | None:
    """「背包里没有「长明」了」-> 长明。用于把过期道具标记为不可用。"""
    if not text:
        return None
    if m := RE_NO_ITEM.search(text):
        return m.group(1).strip()
    return None


RE_ITEM_USE_DURATION = re.compile(
    r"使用了「(.+?)」，(?:接下来\s*(\d+)\s*次抛竿生效|下次抛竿生效)"
)
RE_ITEM_USE_FAILED = re.compile(r"(?:不能|无法|不可|失败|无效).{0,20}(?:使用|道具)|(?:使用|道具).{0,20}(?:失败|无效)")
RE_ITEM_MISSING = re.compile(r"背包里没有[「『\"]?([^」』\"\s]{1,30})")


def parse_item_use_receipt(text: str) -> dict[str, Any] | None:
    """「使用了「寻宝罗盘」，接下来 6 次抛竿生效」→ {name, duration}。"""
    if not text:
        return None
    match = RE_ITEM_USE_DURATION.search(text)
    if not match:
        return None
    try:
        duration = int(match.group(2) or 1)
    except (TypeError, ValueError):
        duration = 1
    return {"name": match.group(1).strip(), "duration": max(1, duration)}


def item_use_failed(text: str) -> bool:
    return bool(RE_ITEM_USE_FAILED.search(str(text or "")))


def item_missing(text: str, item_name: str) -> bool:
    match = RE_ITEM_MISSING.search(str(text or ""))
    return bool(match and match.group(1).strip() == str(item_name))


RE_DISCARD_CONFIRM = re.compile(
    r"将丢弃\s*[「『\"]([^」』\"\n]{1,60})[」』\"]"
    r"[\s\S]{0,80}?确定吗",
)
RE_DISCARD_DONE = re.compile(
    r"丢弃了\s*[「『\"]([^」』\"\n]{1,60})[」』\"]"
    r"\s*[×xX*]\s*(\d+)",
)


def parse_discard_confirm(text: str) -> str | None:
    """识别「将丢弃「护符」，…确定吗？（回复「是」确认）」→ 道具名。"""
    match = RE_DISCARD_CONFIRM.search(str(text or ""))
    return match.group(1).strip() if match else None


def parse_discard_done(text: str) -> tuple[str, int] | None:
    """识别「丢弃了「护符」×1，…」→ (道具名, 数量)。"""
    match = RE_DISCARD_DONE.search(str(text or ""))
    if not match:
        return None
    try:
        count = int(match.group(2))
        if count <= 0:
            return None
    except (TypeError, ValueError):
        return None
    return match.group(1).strip(), count


RE_BAIT_EQUIP_COUNT = re.compile(r"已装备\s*(\d+)\s*个鱼饵")
RE_BAIT_EQUIP_SLOT = re.compile(
    r"(\d+)\s*[.、]\s*(.+?)\s*[（(]\s*背包\s*[×xX]\s*(\d+)\s*[）)]"
)
RE_BAIT_EQUIP_SINGLE = re.compile(r"(?:已清空饵仓并装备|已装备)[「『]([^」』]+)[」』]")


def parse_bait_equip(text: str) -> dict[str, Any] | None:
    """解析「已装备 N 个鱼饵」回执，返回 count + slots(name/held)。"""
    if not text:
        return None
    count_match = RE_BAIT_EQUIP_COUNT.search(text)
    slots = [
        {
            "slot": int(match.group(1)),
            "name": match.group(2).strip(),
            "held": int(match.group(3)),
        }
        for match in RE_BAIT_EQUIP_SLOT.finditer(text)
    ]
    if not slots:
        single = RE_BAIT_EQUIP_SINGLE.search(text)
        if single:
            slots = [{"slot": 1, "name": single.group(1).strip(), "held": None}]
    if not slots and not count_match:
        return None
    return {
        "count": int(count_match.group(1)) if count_match else len(slots),
        "slots": slots,
    }


RE_BAIT_EMPTY = re.compile(r"鱼饵已经用完|鱼饵已用完")


def parse_bait_empty_slots(text: str) -> list[int] | None:
    """「饵仓1、饵仓2 的鱼饵已经用完」-> [1,2]；无槽号返回 []。"""
    if not text:
        return None
    if not RE_BAIT_EMPTY.search(text) and not ("饵仓" in text and "用完" in text):
        return None
    head = text.split("用完", 1)[0]
    numbers = [int(value) for value in re.findall(r"饵仓\s*(\d+)", head)]
    return numbers


# ---------------------------------------------------------------- 通用效果解析
#
# 目标：不依赖固定说法，把「效果文本」拆成
#   kind      restore / buff / passive / harmful / unknown
#   targets   体力 / 业力 / 灵视 / 金币 / 经验 / 收益 / 咬钩速度 / 稀有 / 幸运
#   values    目标 -> 数值
#   duration  作用次数（下次=1，接下来N次=N，没写=None）
#   prob      触发概率（%）
#
# 这样加多少新道具，只要文案是中文并且能读出「目标 + 正负 + 数值」，就能自动归类。

EFFECT_TARGETS: list[tuple[str, str]] = [
    ("咬钩速度", "bite_speed"),
    ("体力", "stamina"),
    ("业力", "karma"),
    ("灵视", "spirit"),
    ("金币", "coins"),
    ("经验", "exp"),
    ("渔获", "catch"),
    ("掉落", "drop_rate"),
    ("收益", "yield"),
    ("稀有", "rarity"),
    ("幸运", "luck"),
    ("鱼饵", "bait"),
    ("冷却", "cooldown"),
]

NEGATIVE_WORDS = ("消耗", "降低", "减少", "扣除", "牺牲", "失去", "降低", "缩短")
NEGATION_PREFIX = ("不消耗", "不减少", "不降低", "无需消耗", "不扣")
# 「减少冷却」是好事（归元），不能按负面词处理
BENEFICIAL_REDUCE = re.compile(r"(减少|降低|缩短)[^。，,;；]{0,8}(冷却|等待|间隔)")

RE_IMMEDIATE = re.compile(r"(立即|立刻|马上|直接)\s*(恢复|获得|增加)")
RE_SCOPE = re.compile(r"(下次|下一|接下来|后续|本次)")
RE_TIMES = re.compile(r"(?:接下来|后续|下)\s*(\d+)\s*次")
RE_PERCENT = re.compile(r"([+-]?\d+(?:\.\d+)?)\s*%")
RE_POINTS = re.compile(r"(\d+(?:\.\d+)?)\s*点")
RE_PROB = re.compile(r"(\d+(?:\.\d+)?)\s*%\s*(?:的)?概率|概率\s*(?:为|是)?\s*(\d+(?:\.\d+)?)\s*%")
RE_FREE = re.compile(r"不消耗体力|免消耗|无需消耗体力")
# 转化类效果（引渡）：没有固定收益词，但确实是增益
RE_TRANSFORM = re.compile(r"转化为|转化成|转变为|化作|变为|变成")
# 兑换货币 / 材料：明确写着不能直接使用
RE_UNUSABLE = re.compile(
    r"无法直接使用|不能直接使用|不可直接使用|无法使用|不可使用|仅可用于|可用于兑换"
)


def _targets_in(text: str) -> list[str]:
    found: list[str] = []
    for kw, key in EFFECT_TARGETS:
        if kw in text and key not in found:
            found.append(key)
    return found


def parse_effect(effect: str) -> dict[str, Any]:
    """把一条道具效果解析成结构化描述。解析不出来就 kind=unknown。"""
    text = str(effect or "").strip()
    out: dict[str, Any] = {
        "kind": "unknown",
        "targets": [],
        "values": {},
        "duration": None,
        "prob": None,
        "free": False,
        "raw": text,
    }
    if not text:
        return out

    # 1) 永久生效 / 护符：已经在身上，不需要「使用」
    if "永久生效" in text or "护符" in text:
        out["kind"] = "passive"
        out["targets"] = _targets_in(text)
        return out

    # 2) 有害：出现消耗/降低类词，且不是「不消耗」这种否定
    free = bool(RE_FREE.search(text))
    has_negation = free or any(p in text for p in NEGATION_PREFIX) or bool(
        BENEFICIAL_REDUCE.search(text)
    )
    if not has_negation and any(w in text for w in NEGATIVE_WORDS):
        out["kind"] = "harmful"
        out["targets"] = _targets_in(text)
        return out

    # 3) 次数与概率
    if m := RE_TIMES.search(text):
        out["duration"] = _to_int(m.group(1))
    elif RE_SCOPE.search(text):
        out["duration"] = 1
    if m := RE_PROB.search(text):
        out["prob"] = float(m.group(1) or m.group(2))

    targets = _targets_in(text)
    # 转化类（引渡「把非鱼类转化为鱼类」）没有固定的收益关键词，单独认一下，
    # 否则会被当成 unrecognized 而永远不使用。
    if not targets and RE_TRANSFORM.search(text):
        targets = ["transform"]
    out["targets"] = targets

    # 4) 数值：百分比优先，其次 X 点
    values: dict[str, float] = {}
    pct = [float(x) for x in RE_PERCENT.findall(text)]
    pts = [float(x) for x in RE_POINTS.findall(text)]
    for idx, t in enumerate(targets):
        if free and t == "stamina":
            values[t] = 0  # 不消耗 = 0 消耗
            continue
        if idx < len(pts) and pts:
            values[t] = pts[idx] if idx < len(pts) else pts[0]
        elif pct and idx < len(pct):
            values[t] = pct[idx]

    out["values"] = values
    out["free"] = free

    # 5) 归类
    # 「无法直接使用」的道具（鲛珠这类兑换货币）永远不该被发出去
    if RE_UNUSABLE.search(text):
        out["kind"] = "unknown"
        out["unusable"] = True
        return out
    if RE_IMMEDIATE.search(text) or ("恢复" in text and out["duration"] is None):
        out["kind"] = "restore"
    elif targets or free:
        out["kind"] = "buff"
    else:
        out["kind"] = "unknown"
    return out

# 时间单位解析：1小时2分 → 3720；1分20秒 → 80；3分钟 → 180；2秒 → 2
RE_DURATION_PART = re.compile(r"(\d+(?:\.\d+)?)\s*(小时|时|分钟|分|秒钟|秒|h|m|s)", re.I)
_UNIT_SECONDS = {
    "小时": 3600, "时": 3600, "h": 3600,
    "分钟": 60, "分": 60, "m": 60,
    "秒钟": 1, "秒": 1, "s": 1,
}


RE_CD_CHIP_PAIR = re.compile(
    r"(丰收|编织|双生)\s*:?\s*((?:\d{1,2}:)?\d{1,2}:\d{2})"
)
RE_CD_CHIP_READY = re.compile(r"(丰收|编织|双生)\s*就绪")
RE_CD_CHIP_LABEL = re.compile(r"^(丰收|编织|双生)\s*:?\s*$")
RE_CD_CHIP_TIME = re.compile(r"^((?:\d{1,2}:)?\d{1,2}:\d{2})$")


def _cd_text(value: Any) -> str:
    """归一化芯片文本：全角冒号、空白和常见 OCR 噪声。"""
    text = str(value or "").strip()
    text = text.replace("：", ":")
    text = text.replace("｜", "").replace("|", "")
    return re.sub(r"\s+", " ", text).strip()


def _box_center(box: dict[str, Any]) -> tuple[float, float]:
    try:
        x0, x1 = float(box.get("x0") or 0), float(box.get("x1") or 0)
        y0, y1 = float(box.get("y0") or 0), float(box.get("y1") or 0)
    except (TypeError, ValueError):
        return 0.0, 0.0
    return (x0 + x1) / 2.0, (y0 + y1) / 2.0


def parse_bag_cds(boxes: list[dict[str, Any]]) -> dict[str, int]:
    """解析「背包」页右上角的技能 CD 芯片：{变体: 剩余秒}。

    芯片形如「丰收 11:03」（MM:SS 或 H:MM:SS 倒计时），「就绪」表示无 CD 不产出。
    标签与时长可能同框，也可能被 OCR 拆成同一水平带（y 差 ≤30）里的两个框。

    boxes: [{"x0","y0","x1","y1","text"}, ...]
    """
    out: dict[str, int] = {}
    if not boxes or isinstance(boxes, str):
        return out

    labels: list[tuple[str, dict[str, Any]]] = []
    times: list[tuple[int, dict[str, Any]]] = []

    for box in boxes:
        if not isinstance(box, dict):
            continue
        text = _cd_text(box.get("text"))
        if not text:
            continue

        # 同框或一整行包含多个芯片（「丰收 05:22 编织 50:22 双生 1:50:22」）
        found = False
        for m in RE_CD_CHIP_PAIR.finditer(text):
            secs = parse_duration(m.group(2))
            if secs is not None and secs > 0:
                out[m.group(1)] = secs
                found = True
        if found:
            continue

        if "就绪" in text:
            for m in RE_CD_CHIP_READY.finditer(text):
                out[m.group(1)] = 0
            continue
        m = RE_CD_CHIP_LABEL.match(text)
        if m:
            labels.append((m.group(1), box))
            continue
        m = RE_CD_CHIP_TIME.match(text)
        if m:
            secs = parse_duration(m.group(1))
            if secs is not None and secs > 0:
                times.append((secs, box))

    # 标签和时间被 OCR 拆成两个框：按同一水平带、时间在右侧配对
    used: set[int] = set()
    for variant, label_box in labels:
        if variant in out:
            continue
        lx, ly = _box_center(label_box)
        best: tuple[float, int, int] | None = None
        for idx, (secs, time_box) in enumerate(times):
            if idx in used:
                continue
            tx, ty = _box_center(time_box)
            if abs(ty - ly) > 30:
                continue
            if tx < lx:
                continue
            score = abs(ty - ly) + abs(tx - lx) * 0.01
            if best is None or score < best[0]:
                best = (score, idx, secs)
        if best is not None:
            used.add(best[1])
            out[variant] = best[2]

    return out


def parse_duration(value: str) -> int | None:
    """把「2秒」「1分20秒」「1小时2分」「01:20」都转成秒。"""
    if not value:
        return None
    text = str(value).strip()

    total = 0.0
    hit = False
    for m in RE_DURATION_PART.finditer(text):
        try:
            num = float(m.group(1))
        except ValueError:
            continue
        total += num * _UNIT_SECONDS.get(m.group(2).lower(), 0)
        hit = True
    if hit:
        return int(round(total))

    # mm:ss / hh:mm:ss 兜底
    if m := re.fullmatch(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", text):
        parts = [int(p) for p in m.groups() if p is not None]
        seconds = 0
        for p in parts:
            seconds = seconds * 60 + p
        return seconds
    return None


def parse_shortage(text: str) -> dict[str, Any] | None:
    """解析「体力不足」提示。不是这类消息就返回 None。"""
    if not text or not RE_SHORTAGE.search(text):
        return None

    out: dict[str, Any] = {
        "stamina": None,
        "stamina_max": None,
        "eta_seconds": None,   # 距离下一点体力恢复还有多少秒
        "raw": text,
    }
    if m := RE_SHORTAGE_STAMINA.search(text):
        out["stamina"] = _to_int(m.group(1))
        out["stamina_max"] = _to_int(m.group(2))
    if m := RE_SHORTAGE_ETA.search(text):
        out["eta_seconds"] = parse_duration(m.group(1))
    return out


def _to_int(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def parse_record(text: str) -> dict[str, Any]:
    """解析「钓鱼记录」页。返回可能含 None 的字段。"""
    out: dict[str, Any] = {
        "stamina": None,
        "stamina_max": None,
        "karma": None,
        "spirit": None,
        "casts": None,
        "empty_casts": None,
        "coins": None,
        "level": None,
        "catch_rate": None,
        "raw_len": len(text or ""),
    }
    if not text:
        return out

    if m := RE_STAMINA.search(text):
        out["stamina"] = _to_int(m.group(1))
        out["stamina_max"] = _to_int(m.group(2))
    karma_fields = RE_KARMA_PAIR.findall(text) or RE_KARMA_LINE.findall(text)
    karma_values = {_to_int(value.replace(",", "").replace("，", "")) for value in karma_fields}
    if len(karma_values) == 1:
        out["karma"] = karma_values.pop()
    if m := RE_SPIRIT.search(text):
        out["spirit"] = _to_int(m.group(1))
    if m := RE_CASTS.search(text):
        out["casts"] = _to_int(m.group(1))
    if m := RE_EMPTY.search(text):
        out["empty_casts"] = _to_int(m.group(1))
    if m := RE_COINS.search(text):
        out["coins"] = _to_int(m.group(1))
    if m := RE_LEVEL.search(text):
        out["level"] = _to_int(m.group(1))
    if m := RE_CATCH_RATE.search(text):
        try:
            out["catch_rate"] = float(m.group(1))
        except ValueError:
            pass
    return out


# ---------------------------------------------------------------- 背包道具

RE_ITEM_ID = re.compile(r"ID\s*[:：]?\s*(\d{1,3})", re.IGNORECASE)
RE_ITEM_STOCK = re.compile(r"持有\s*(\d+)\s*[/／]\s*(\d+)")
# 仅在右侧库存列允许缺字，避免把生效卡片、描述和分页范围当库存。
_STOCK_CELL = re.compile(r"(?:持[有行布]?|特有|有)?(\d{1,5})[/／](\d{1,5})(?:[巴已]?满|E)?")
BAG_PAGE_SIZE = 30


def _stock_limits(items):
    from . import item_catalog
    for row in items:
        cap = item_catalog.hold_limit(row["id"])
        held, total = row["held"], row["total"]
        if cap is not None:
            row["total"] = cap
        if held is not None and (not total or held > total or (cap and total != cap)):
            # 不把矛盾的读数截断成满仓，禁止据此用药、购买或丢弃。
            row["held"] = None
            row["stock_conflict"] = True
    return items

# 旧版短标题和分页标题共用分区边界，避免把库存算作生效卡片。
SECTION_LABELS = ("消耗品", "鱼饵", "护符", "材料", "其他", "生效中", "代币", "货币")
_STOCK_SECTION = r"(?:消耗品|鱼饵|护符|材料|其他|代币|货币)"
_COUNT = r"(?:共\s*)?\d+\s*[件项个]"
RE_SECTION = re.compile(
    rf"^.{{0,2}}?({_STOCK_SECTION}|生效中)(?:共?\d+[件项个]?)?"
    r"(?:[·•.。|丨:：,，-]*本页(?:显示|展示).*?)?$"
)


def bag_page(text: str, boxes=None) -> dict:
    """分页背包只证明当前页可见的库存。没有页码时仍可从分栏范围识别缺页。"""
    raw = re.sub(r"\s+", "", text or "")
    page = re.search(r"第(\d+)[/／](\d+)页", raw)
    current, total = (int(page[1]), int(page[2])) if page else (None, None)
    partial = bool(page and (total != 1 or current != 1))
    ranges = {}
    for m in re.finditer(rf"({_STOCK_SECTION})共?(\d+)[件项个].{{0,4}}?本页(?:展示|显示)(\d+)[~～—–\-至](\d+)", raw):
        size, start, end = map(int, m.groups()[1:])
        ranges[m[1]] = [size, start, end]
        partial |= start != 1 or end != size
    # 圆环中的已占格数常被 OCR 拆成上下两个数字。仅在标题中央读取，排除右侧业力。
    used = capacity = None
    if boxes and all(isinstance(b, dict) and {"x0","x1","y0","text"} <= b.keys() for b in boxes):
        width = max(b["x1"] for b in boxes)
        top = sorted((b["y0"], b["text"].strip()) for b in boxes
                     if .44 * width < (b["x0"]+b["x1"])/2 < .59 * width
                     and b["y0"] < .13 * width)
        header = "/".join(v.strip("/／") for _, v in top if v.strip("/／"))
        pair = re.fullmatch(r"(\d{1,3})[/／](\d{1,3})", header)
        if pair and 0 <= int(pair[1]) <= int(pair[2]) <= 999:
            used, capacity = map(int, pair.groups())
    if used is None:
        match = re.search(r"(?:背包容量|已用格数|行囊容量)[:：]?(\d{1,3})[/／](\d{1,3})",raw)
        if not match:
            # 文字版可能只有“虚空行囊 Lv.17 79/90 丰收…”；不扫描效果、库存和渎神芯片。
            title = re.split(r"丰收|编织|双生|渎神|生效中|消耗品|鱼饵|护符|持有", text or "", 1)[0]
            match = re.search(r"(?:行囊|背包)(?:\s*Lv\.?\s*\d+)?\s+(\d{1,3})\s*[/／]\s*(\d{1,3})", title, re.I)
        if match and 0 <= int(match[1]) <= int(match[2]):
            used, capacity = map(int, match.groups())
    if total is None and used is not None:
        total = max(1, (used + BAG_PAGE_SIZE - 1) // BAG_PAGE_SIZE)
    partial |= bool(total and total > 1) or any(size > BAG_PAGE_SIZE for size, _, _ in ranges.values())
    return dict(current=current, total=total, partial=partial, ranges=ranges, used=used, capacity=capacity)


def whole_section(page, section, items):
    """其他栏分页不影响本栏，必须同时满足显示范围和实际行数。"""
    span = page["ranges"].get(section)
    if not span:
        return not page["partial"]
    size, start, end = span
    ids = [r["id"] for r in items if r.get("section") == section]
    return start == 1 and end == size == len(ids) == len(set(ids))


def section_headers(boxes: list[dict[str, Any]]) -> list[tuple[float, str]]:
    """从背包 OCR 框里挑出「分栏标题」，返回 [(y, 栏名)]。

    用「标签 + 可选数量 + 结尾」锚定，能容忍 OCR 在前面粘的噪声（如 `1消耗品`、
    `一消耗品`、`|护符`），但不会把 `护符位①`、`[护符<ID>]装备` 这类误认成标题。
    """
    out: list[tuple[float, str]] = []
    for b in boxes or []:
        text = re.sub(r"\s+", "", (b.get("text") or "").strip())
        if not text or len(text) > 48:
            continue
        if m := RE_SECTION.search(text):
            out.append((float(b["y0"]), m.group(1)))
    return out

# 效果分类关键字
TAG_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("restore_stamina", re.compile(r"恢复\s*(\d+)\s*点?体力")),
    ("restore_karma", re.compile(r"恢复\s*(\d+)\s*点?业力")),
    ("restore_spirit", re.compile(r"恢复\s*(\d+)\s*点?灵视")),
    ("no_stamina_cost", re.compile(r"不消耗体力")),
    ("faster_bite", re.compile(r"咬钩速度")),
    ("bonus_yield", re.compile(r"收益\s*\+\s*(\d+)\s*%")),
    ("bonus_exp", re.compile(r"经验(?:加成|值)?\s*[:：]?\s*\+?\s*(\d+)\s*%")),
    ("luck", re.compile(r"幸运|运气")),
]


def classify_effect(effect: str) -> dict[str, Any]:
    """把一条效果文本归类成标签 + 数值。"""
    tags: list[str] = []
    values: dict[str, Any] = {}
    for tag, pattern in TAG_RULES:
        if m := pattern.search(effect or ""):
            tags.append(tag)
            if m.groups():
                try:
                    values[tag] = int(m.group(1))
                except ValueError:
                    pass
    return {"tags": tags, "values": values}


def split_active_section(text: str) -> str:
    """取背包「生效中」那一段原文（到下一个小节标题为止）。

    生效中的条目没有 ID 标记，parse_bag 抓不到，单独截出来用。
    OCR 有时会把整页压成一行（「生效中 3项 长明 剩余3/6 … 消耗品 5件」），
    优先按分栏标题截取，标题漏读时按首条库存 ID 截断。
    """
    raw = str(text or "")
    match = re.search(r"生效中\s*\d*\s*[件项个]?", raw)
    if not match:
        return ""
    tail = raw[match.end():]
    boundary = re.search(rf"{_STOCK_SECTION}(?:\s*{_COUNT}|[ \t]*(?=\n|$))", tail)
    seg = tail[:boundary.start()] if boundary else tail
    # 分栏标题漏读时，库存 ID 前的同名道具也不能算入生效区。
    anchor = RE_ITEM_ID.search(seg)
    if anchor:
        seg = re.sub(r"[\u4e00-\u9fff]{1,12}\s*$", "", seg[:anchor.start()])
    return seg.strip()


def bag_effect_text(text, boxes):
    """只使用生效卡片的文字。库存行常有相同的名字和效果说明。"""
    header = re.search(r"生效中\s*\d*\s*[件项个]?", text)
    if not header:
        return ""
    headers = section_headers(boxes)
    tops = [y for y, name in headers if name == "生效中"]
    if len(tops) > 1:
        return ""
    if not tops:
        return header[0] + " " + split_active_section(text)
    top = tops[0]
    ends = [y for y, name in headers if name != "生效中" and y > top]
    for b in boxes:
        if b["y0"] > top and (RE_ITEM_ID.match(b["text"].strip()) or RE_ITEM_STOCK.search(b["text"])):
            ends.append(b["y0"] - 30)
    end = min(ends, default=float("inf"))
    area = " ".join(b["text"] for b in boxes if top <= b["y0"] < end)
    return area if "生效中" in area else header[0] + " " + split_active_section(text)


def has_active_section(text: str) -> bool:
    """背包文本里是否存在「生效中」小节（区分“空”与“根本没读到”）。"""
    raw = str(text or "")
    if not raw:
        return False
    if re.search(r"生效中\s*\d*\s*[件项个]?", raw):
        return True
    return any(
        re.fullmatch(r"生效中\s*\d*\s*[件项个]?", ln.strip())
        for ln in raw.splitlines()
    )


def active_snapshot(text: str, boxes=None, items=None):
    """Return matched effects, remaining turns and whether all cards were identified."""
    from . import item_catalog
    seg = split_active_section(text)
    header = re.search(r"生效中\s*(\d+)\s*[件项个]", text)
    names = active_names(text)
    left = {}
    # Only associate a count directly following its own label (夜航 ≠ 夜航灯).
    for name in names:
        m = re.search(re.escape(name) + r"[\s:*：】」』]*剩余\s*(\d+)\s*[/／]\s*(\d+)", seg)
        if m and 0 <= int(m[1]) <= int(m[2]) <= 999:
            left[name] = int(m[1])
    slots = re.findall(r"护符\s*位", seg)
    charms = [n for n in names if item_catalog.is_charm(item_catalog.id_by_name(n))]
    complete = bool(header and int(header[1]) == len(names) and len(slots) == len(charms))
    if header and boxes:
        # 下方的护符位清单仅用于核对装备。未装备的库存行不能补入生效列表。
        y = next((y for y, label in section_headers(boxes) if label == "护符"), None)
        if y is not None:
            hints = [re.sub(r"\s+", "", b["text"]) for b in boxes if b["y0"] > y]
            markers = [s for s in hints if s.startswith("护符位")]
            equipped = {}
            for s in markers:
                m = re.fullmatch(r"护符位([123①②③])[:：·]?([\u4e00-\u9fff]+)", s)
                if m and item_catalog.is_charm(item_catalog.id_by_name(m[2])):
                    equipped[m[1].translate(str.maketrans("①②③","123"))] = m[2]
            verified = set(equipped.values())
            if markers and (len(verified) != len(markers) or not set(charms) <= verified):
                complete = False
            elif verified and verified != set(charms):
                # 卡片标题可能只剩一个字。须具备不同槽位、顶部卡片和对应库存三方证据。
                missing = verified - set(charms)
                complete = False
                if (len(verified) in (2, 3) and len(missing) == 1 and len(names)+1 == int(header[1])
                        and len(slots) <= len(verified) and seg.count("永久生效") == len(verified)):
                    name = next(iter(missing))
                    stock = [r for r in items or [] if r.get("id") == item_catalog.id_by_name(name)]
                    if (len(stock) == 1 and stock[0].get("ocr_name") == name and not stock[0].get("name_only")
                            and stock[0].get("section") == "护符"
                            and stock[0].get("held") == stock[0].get("total") == 1
                            and name[0] in seg.split()):
                        names.append(name)
                        complete = True
            elif verified and len(verified) in (2, 3) and len(slots) <= len(verified):
                complete = len(names) == int(header[1])
    return names, left, complete


def active_remaining(text: str, name: str) -> int:
    """从「生效中」段落里取某个道具的剩余次数（长明 剩余3/6 → 3）。"""
    seg = split_active_section(text)
    if not seg or not name:
        return 0
    pattern = (
        re.escape(str(name))
        + r"[\s:*：】」』]*剩余\s*(\d+)\s*(?:/\s*\d+)?"
    )
    match = re.search(pattern, seg)
    if not match:
        return 0
    try:
        return max(0, int(match.group(1)))
    except (TypeError, ValueError):
        return 0


def item_held_count(items: list[dict[str, Any]], item_id: int | str) -> int:
    for item in items or []:
        if str(item.get("id")) == str(item_id):
            try:
                return max(0, int(item.get("held") or 0))
            except (TypeError, ValueError):
                return 0
    return 0



def active_names(text: str) -> list[str]:
    """从背包「生效中」里认出已知道具名（靠图鉴名称匹配，比按空格切词稳）。"""
    seg = split_active_section(text)
    if not seg:
        return []
    try:
        from . import item_catalog
    except Exception:  # noqa: BLE001
        return []
    names = sorted(
        {row[0] for row in item_catalog.CATALOG.values() if row and row[0]},
        key=len,
        reverse=True,
    )
    found: list[str] = []
    remaining = seg
    for name in names:
        if not name or name not in remaining:
            continue
        found.append(name)
        # 最长名称优先并移除，避免「夜航灯」再次命中「夜航」、
        # 「潮汐沙漏」再次命中「沙漏」
        remaining = remaining.replace(name, "")
    return found


def wave_check_layers(text, boxes):
    """A single active card is evidence. Missing or ambiguous OCR is not a reset."""
    if bag_page(text, boxes)["current"] not in (None, 1):
        return None
    effects = bag_effect_text(text, boxes)
    if not effects:
        return None
    active = split_active_section(effects)
    if "巨浪" not in active:
        return 0 if active_snapshot(effects)[2] else None
    if re.search(r"生效中\s*0\s*[项件个]", effects):
        return None
    matches = re.findall(r"巨浪[\s:*：】」』]*剩余\s*(\d+)\s*[/／]\s*(\d+)", active)
    if len(matches) != 1 or active.count("巨浪") != 1:
        return None
    count, limit = map(int, matches[0])
    return count if 0 <= count <= limit <= 20 else None


def active_effect_layers(text: str) -> dict[str, int]:
    """读取背包生效效果卡片显示的剩余次数/层数。"""
    return effect_counts(split_active_section(text))


def effect_counts(segment: str) -> dict[str, int]:
    return {
        name: int(count) for name, count in re.findall(
            r"(手感火热|巨浪)[\s:*：】」』]*剩余\s*(\d+)\s*(?:[/／]\s*\d+)?", segment
        )
    }


def parse_bag(boxes: list[dict[str, Any]] | str) -> list[dict[str, Any]]:
    """解析「背包」页。

    背包卡片是左右分栏的：名称在 ID 左边，效果在 ID 右边，持有一律在最右。
    OCR 按 y 排序输出，纯文本顺序会把「描述」和「效果」搞混，所以优先用坐标分栏；
    传入字符串时退化为纯文本模式（仅作兜底）。

    boxes: [{"x0","y0","x1","y1","text"}, ...]
    """
    if not boxes:
        return []
    if isinstance(boxes, str):
        return _stock_limits(_parse_bag_by_text(boxes))

    # 找所有 ID 锚点
    from . import item_catalog
    width = max(b["x1"] for b in boxes)
    anchors = []
    for b in boxes:
        label = (b.get("text") or "").strip()
        if RE_ITEM_ID.match(label):
            anchors.append(b)
        elif re.fullmatch(r"[1l丨]D\s*\d{1,3}", label, re.I) and .13*width < b["x0"] < .39*width:
            anchors.append(dict(b, text="I"+label[1:], repaired=True))
    items: list[dict[str, Any]] = []

    # 分栏标题：严格匹配「消耗品 4 件 / 鱼饵 1 件 / 护符 1 件」这种标题行，
    # 避免把「护符位①」「使用道具<ID>」这类位置/提示标签误认成标题。
    headers = section_headers(boxes)
    headers.sort(key=lambda x: x[0])

    def section_of(y: float, iid) -> str:
        name = "其他"
        for hy, label in headers:
            if hy <= y + 5:
                name = label
            else:
                break
        if name == "生效中" or not headers:
            from . import item_catalog
            return item_catalog.category_label(iid)
        return name

    for anchor in anchors:
        id_text = (anchor.get("text") or "").strip()
        m = RE_ITEM_ID.match(id_text)
        item_id = _to_int(m.group(1)) if m else None

        cy = (anchor["y0"] + anchor["y1"]) / 2
        # 同一行：垂直中心相差 30px 以内
        band = [b for b in boxes if abs(((b["y0"] + b["y1"]) / 2) - cy) <= 30]

        name = ""
        effect = ""
        held = total = None
        right_candidates: list[dict[str, Any]] = []

        for b in band:
            text = (b.get("text") or "").strip()
            if not text or b is anchor:
                continue
            if b["x1"] <= anchor["x0"]:  # ID 左侧 = 名称
                if re.fullmatch(r"[\u4e00-\u9fa5A-Za-z]{1,10}", text):
                    name = text
            elif b["x0"] >= anchor["x1"]:  # ID 右侧 = 持有 / 效果 / 描述
                stock = RE_ITEM_STOCK.search(text)
                if not stock and b["x0"] > .74*width:
                    cell = _STOCK_CELL.fullmatch(re.sub(r"\s+", "", text))
                    if cell and int(cell[2]) == item_catalog.hold_limit(item_id):
                        stock = cell
                if stock:
                    held, total = _to_int(stock.group(1)), _to_int(stock.group(2))
                else:
                    right_candidates.append(b)
        if anchor.get("repaired"):
            official = item_catalog.name_of(item_id) or ""
            if not (len(name) >= 2 and official.endswith(name) and total == item_catalog.hold_limit(item_id)
                    and held is not None and total and held <= total):
                continue

        # 效果优先取「带机制关键字」的那一栏；没有就取最靠右的一栏（效果列在描述列右边）
        tagged = [
            b for b in right_candidates
            if classify_effect((b.get("text") or ""))["tags"]
        ]
        chosen = tagged[0] if tagged else (
            max(right_candidates, key=lambda b: b["x0"]) if right_candidates else None
        )
        if chosen:
            effect = re.sub(r"\s+", "", (chosen.get("text") or "").strip())

        info = classify_effect(effect)
        row = _enrich_from_catalog(item_id, name, effect)
        items.append(
            {
                "id": item_id,
                "ocr_name": name.strip(),
                "name": row["name"],
                "effect": row["effect"],
                "held": held,
                "total": total,
                "section": section_of(float(anchor["y0"]), item_id),
                "tags": info["tags"],
                "values": info["values"],
                "catalog": row["catalog"],
            }
        )

    # 名称兜底：OCR 有时读不出 ID 徽章（蓝底小字），但名称和「持有 x/y」都在。
    # 用图鉴名称反查 ID，避免整件道具被漏掉。
    try:
        from . import item_catalog

        name2id = {name: iid for iid, (name, *_rest) in item_catalog.CATALOG.items()}
        have = {it["id"] for it in items}
        for b in boxes:
            text = re.sub(r"\s+", "", (b.get("text") or "").strip())
            iid = name2id.get(text)
            if not iid or iid in have:
                continue
            cy = (b["y0"] + b["y1"]) / 2
            band = [x for x in boxes if abs(((x["y0"] + x["y1"]) / 2) - cy) <= 30]
            stock = None
            for x in band:
                if m := RE_ITEM_STOCK.search((x.get("text") or "").replace(" ", "")):
                    stock = m
                    break
            if not stock:
                continue  # 没有持有数，多半是效果描述里出现的同名文字
            effect = ""
            for x in band:
                t = (x.get("text") or "").strip()
                if x["x0"] > b["x1"] and re.match(
                    r"(接下来|下次|立即|永久|装备|抛竿|无法|从|自选)", t
                ):
                    effect = re.sub(r"\s+", "", t)
                    break
            row = _enrich_from_catalog(iid, text, effect)
            items.append(
                {
                    "id": iid,
                    "ocr_name": text.strip(), "name_only": True,
                    "name": row["name"],
                    "effect": row["effect"],
                    "held": _to_int(stock.group(1)),
                    "total": _to_int(stock.group(2)),
                    "section": section_of(float(b["y0"]), iid),
                    "tags": [],
                    "values": {},
                    "catalog": row["catalog"],
                }
            )
            have.add(iid)
    except Exception:  # noqa: BLE001
        pass

    return _stock_limits(items)


def _effect_looks_weak(effect: str, catalog_effect: str = "") -> bool:
    """OCR 效果区只读到一个碎片（例如换行被拆开后只剩「60%」）。"""
    text = str(effect or "").strip()
    if not text:
        return True
    # 只有数字/百分号，没有任何中文描述 → 是残片
    if not re.search(r"[\u4e00-\u9fff]", text):
        return True
    # 太短，不足以是一句效果描述
    if len(text) < 6:
        return True
    # 与图鉴全文相比只读到一半，基本是换行/截断残片
    if catalog_effect and len(text) < len(str(catalog_effect)) * 0.5:
        return True
    # 能解析出结构就不算残片
    return parse_effect(text).get("kind") == "unknown"


def _enrich_from_catalog(item_id: int | None, name: str, effect: str) -> dict[str, Any]:
    """用图鉴校正 OCR 结果。

    OCR 常把名称读错、或把效果读成一堆噪声；图鉴里有权威的名称和分类，
    所以：名称以图鉴为准（图鉴没有才用 OCR 的）；
    效果读成残片时也用图鉴的效果，否则像「溯洄」会只剩一个 60%。
    """
    try:
        from . import item_catalog
    except Exception:  # noqa: BLE001
        return {"name": name or "", "effect": effect or "", "catalog": None}

    row = item_catalog.get(item_id)
    if not row:
        return {"name": name or "", "effect": effect or "", "catalog": None}

    cat_name, cat_category, cat_action, cat_effect = row
    if cat_effect and _effect_looks_weak(effect, cat_effect):
        effect = cat_effect
    return {
        "name": cat_name,
        "effect": (effect or cat_effect),
        "catalog": {
            "category": cat_category,
            "action": cat_action,
            "effect": cat_effect,
        },
    }


def _parse_bag_by_text(text: str) -> list[dict[str, Any]]:
    """纯文本兜底：以 ID 为锚点，取前后文，并按分栏标题归属。"""
    if not text:
        return []

    # 分栏标题只认行首，避免把效果描述里的「鱼饵」当成标题
    headers: list[tuple[int, str]] = []
    for hm in re.finditer(
        rf"(?m)(?<![\u4e00-\u9fff])({_STOCK_SECTION}|生效中)(?=\s*(?:{_COUNT}|\n|$))", text
    ):
        headers.append((hm.start(), hm.group(1)))
    headers.sort()

    def section_of(pos: int) -> str:
        name = "其他"
        for hp, label in headers:
            if hp <= pos:
                name = label
            else:
                break
        return "其他" if name == "生效中" else name

    matches = list(RE_ITEM_ID.finditer(text))
    items: list[dict[str, Any]] = []
    for idx, m in enumerate(matches):
        before = text[: m.start()]
        after = text[m.end(): matches[idx + 1].start() if idx + 1 < len(matches) else len(text)]
        name_match = re.search(r"([\u4e00-\u9fa5A-Za-z]{1,8})\s*$", before)
        effect_match = re.match(r"\s*(.*?[。）])", after, re.S)
        effect = re.sub(r"\s+", "", (effect_match.group(1) if effect_match else after).strip())
        stock = RE_ITEM_STOCK.search(after)
        info = classify_effect(effect)
        item_id = _to_int(m.group(1))
        row = _enrich_from_catalog(item_id, name_match.group(1) if name_match else "", effect)
        items.append(
            {
                "id": item_id,
                "ocr_name": name_match.group(1) if name_match else "",
                "name": row["name"],
                "effect": row["effect"],
                "held": _to_int(stock.group(1)) if stock else None,
                "total": _to_int(stock.group(2)) if stock else None,
                "section": section_of(m.start()),
                "tags": info["tags"],
                "values": info["values"],
                "catalog": row["catalog"],
            }
        )
    return items
