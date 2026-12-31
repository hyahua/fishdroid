"""道具图鉴（104 件）分类表。

来源：游戏内「道具图鉴」1-4 页截图（No.01 - No.104）。
用途：① 校正 OCR 识别结果 ② 决定道具怎么用 ③ 避免把货币/材料当道具消耗

分类口径：
  consumable  消耗品：用掉就没了（恢复/增益/兑换）
  bait        鱼饵：装备到饵仓，长期生效（用完才消失）
  charm       护符：永久装备，不消耗
  currency    代币/货币：不能直接用，攒着换东西
  status      状态/事件：结算式产出，不主动使用
  negative    负面状态：绝不使用

行为标签（action）：
  restore_stamina / restore_spirit / restore_karma  直接恢复
  free_cast      下次/接下来 N 次抛竿不消耗体力
  buff           增益（收益/稀有度/冷却/尺寸/钓获速度…）
  transform      非鱼类转化
  cooldown       减少技能冷却；加速类按 原CD/(1+百分比)，归元按前进 2 小时
  event          事件/掉落相关
  unusable       不可直接使用（货币/材料）
  avoid          负面，禁用
  equip          护符，永久
"""

from __future__ import annotations

# id: (名称, 分类, 行为, 关键效果原文摘要)
CATALOG: dict[int, tuple[str, str, str, str]] = {
    # ---------------- 第 1 页 No.01 - No.30 ----------------
    1:  ("东方蛇油", "consumable", "restore_stamina", "立即恢复 50 点体力"),
    2:  ("浮光露",   "consumable", "free_cast",       "下次普通抛竿不消耗体力（技能抛竿除外）"),
    3:  ("麝香鱼饵", "bait",       "buff",            "装备期间不会钓到稀有度低于「稀有」的鱼"),
    4:  ("聚宝饵",   "bait",       "buff",            "抛竿金币收益 +50%"),
    5:  ("引潮饵",   "bait",       "buff",            "稀有度提升概率 +15%"),
    6:  ("凝露",     "consumable", "restore_stamina", "立即恢复 20 点体力"),
    7:  ("稳鳞",     "consumable", "buff",            "接下来 3 次抛竿不会钓到稀有度低于「罕见」的鱼"),
    8:  ("长明",     "consumable", "free_cast",       "接下来 3 次普通抛竿不消耗体力（技能抛竿除外）"),
    9:  ("点金",     "consumable", "buff",            "接下来 3 次抛竿金币收益 +30%"),
    10: ("观星",     "consumable", "buff",            "接下来 3 次抛竿稀有度提升概率 +10%"),
    11: ("压舱饵",   "bait",       "buff",            "抛竿渔获尺寸不低于该鱼最大尺寸的 80%"),
    12: ("蜕壳饵",   "bait",       "transform",       "抛竿有 35% 概率把非鱼类转化为鱼类"),
    13: ("温石",     "consumable", "restore_stamina", "立即恢复 30 点体力"),
    14: ("潮息",     "consumable", "restore_stamina", "立即恢复 60 点体力"),
    15: ("沉眠盐",   "consumable", "restore_stamina", "立即恢复 120 点体力"),
    16: ("归墟髓",   "consumable", "restore_stamina", "立即恢复 240 点体力"),
    17: ("拾光",     "consumable", "free_cast",       "接下来 2 次普通抛竿不消耗体力（技能抛竿除外）"),
    18: ("夜航",     "consumable", "free_cast",       "接下来 4 次普通抛竿不消耗体力（技能抛竿除外）"),
    19: ("逆流",     "consumable", "free_cast",       "接下来 6 次普通抛竿不消耗体力（技能抛竿除外）"),
    20: ("忘机",     "consumable", "free_cast",       "下次抛竿不消耗体力（技能抛竿同样生效）"),
    21: ("铜锈",     "consumable", "buff",            "接下来 3 次抛竿金币收益 +20%"),
    22: ("金砂",     "consumable", "buff",            "接下来 3 次抛竿金币收益 +40%"),
    23: ("遗珠",     "consumable", "buff",            "接下来 3 次抛竿金币收益 +50%"),
    24: ("秘藏",     "consumable", "buff",            "接下来 3 次抛竿金币收益 +65%"),
    25: ("残页",     "consumable", "buff",            "接下来 3 次抛竿经验收益 +20%"),
    26: ("灯芯",     "consumable", "buff",            "接下来 3 次抛竿经验收益 +40%"),
    27: ("静水",     "consumable", "buff",            "接下来 3 次抛竿业力收益 +50%"),
    28: ("潮信",     "consumable", "buff",            "接下来 3 次抛竿业力收益 +100%"),
    29: ("蚀月",     "consumable", "buff",            "接下来 3 次抛竿灵视收益 +50%"),
    30: ("星屑",     "consumable", "buff",            "接下来 3 次抛竿灵视收益 +100%"),

    # ---------------- 第 2 页 No.31 - No.60 ----------------
    31: ("顺风",     "consumable", "buff",            "接下来 3 次抛竿咬钩速度 +20%"),
    32: ("静息",     "consumable", "cooldown",        "接下来 3 次抛竿技能冷却速度 +20%（加速后 CD = 原 CD ÷ 1.20）"),
    33: ("微光",     "consumable", "buff",            "接下来 3 次抛竿稀有度提升概率 +5%"),
    34: ("引渡",     "consumable", "transform",       "接下来 3 次抛竿有 12% 概率把非鱼类转化为鱼类"),
    35: ("溯洄",     "consumable", "buff",            "接下来 2 次抛竿渔获尺寸不低于该鱼最大尺寸的 60%"),
    36: ("衔尾",     "consumable", "transform",       "接下来 2 次抛竿有 35% 概率把非鱼类转化为鱼类"),
    37: ("缚鳞",     "consumable", "buff",            "接下来 2 次抛竿不会钓到稀有度低于「稀有」的鱼"),
    38: ("沉舟",     "consumable", "buff",            "接下来 2 次抛竿稀有度提升概率 +12%"),
    39: ("碎金饵",   "bait",       "buff",            "抛竿金币收益 +25%"),
    40: ("沉银饵",   "bait",       "buff",            "抛竿金币收益 +40%"),
    41: ("残饵",     "bait",       "buff",            "抛竿经验收益 +30%"),
    42: ("拾遗饵",   "bait",       "buff",            "抛竿业力收益 +40%"),
    43: ("麝月饵",   "bait",       "buff",            "装备期间不会钓到稀有度低于「罕见」的鱼"),
    44: ("深压饵",   "bait",       "buff",            "抛竿渔获尺寸不低于该鱼最大尺寸的 70%"),
    45: ("脱壳饵",   "bait",       "transform",       "抛竿有 20% 概率把非鱼类转化为鱼类"),
    46: ("潮引饵",   "bait",       "buff",            "抛竿稀有度提升概率 +8%"),
    47: ("拾骸",     "charm",      "equip",           "永久生效：抛竿经验收益 +10%"),
    48: ("归元",     "consumable", "cooldown",        "立即跳过 2 小时：所有技能 CD 前进 2 小时，并回复 2 小时体力（按当前体力恢复速度折算）"),
    49: ("招魂",     "consumable", "restore_karma",   "立即恢复 30 点业力"),
    50: ("神迹图腾", "consumable", "buff",            "下次抛竿金币与经验收益 ×10"),
    51: ("星孔",     "charm",      "equip",           "永久生效：宝石孔位 +1"),
    52: ("摘星",     "consumable", "buff",            "自选拆除一颗已镶嵌的宝石"),
    53: ("换宿",     "consumable", "buff",            "自选调换两颗已镶嵌宝石的位置"),
    54: ("小堆金币", "status",     "event",           "获得 100 金币"),
    55: ("少量金币", "status",     "event",           "获得 10 金币"),
    56: ("大堆金币", "status",     "event",           "获得 500 金币"),
    57: ("贤者时间", "negative",   "avoid",           "下次抛竿附带混沌，渔获值提高至上限，但稀有度下降"),
    58: ("疲惫",     "negative",   "avoid",           "下次抛竿额外消耗 2 体力"),
    59: ("挂底",     "negative",   "avoid",           "立即失去 5 体力"),
    60: ("巨浪",     "negative",   "avoid",           "每层叠加 5% 脱钩概率"),

    # ---------------- 第 3 页 No.61 - No.90 ----------------
    61: ("复眼",     "consumable", "buff",            "下次掉落的道具数量翻倍（只影响下一次掉落）"),
    62: ("不可名状之物", "consumable", "restore_spirit", "立即恢复 20 点灵视"),
    63: ("夜潮碎屑", "consumable", "restore_spirit",  "立即恢复 10 点灵视"),
    64: ("渊中低语", "consumable", "restore_spirit",  "立即恢复 50 点灵视"),
    65: ("蠕动的书页", "consumable", "restore_spirit", "立即恢复 120 点灵视"),
    66: ("星之彩",   "consumable", "restore_spirit",  "立即恢复 300 点灵视"),
    67: ("溺神之鳞", "consumable", "buff",            "下次抛竿稀有度不低于「传说」（红色危险）"),
    68: ("抄网",     "charm",      "equip",           "永久生效：渔获掉落道具的概率 +10%"),
    69: ("鳞匣",     "charm",      "equip",           "永久生效：每钓到神话(6★)渔获，额外掉落 1 个「溺神之鳞」"),
    70: ("铜权",     "charm",      "equip",           "永久生效：抛竿金币收益 +10%"),
    71: ("鲸骨裂钩", "charm",      "equip",           "永久生效：渔获尺寸下限 60%，但有 5% 概率脱钩"),
    72: ("渡鸦配饰", "charm",      "equip",           "永久生效：鱼塘天气效果翻倍（增益与减益同倍）"),
    73: ("鹤羽挂饰", "charm",      "equip",           "永久生效：渔获稀有度不低于「罕见」，但金币收益 -20%"),
    74: ("沉锚",     "charm",      "equip",           "永久生效：稀有度提升概率 +10%，但每次抛竿额外消耗 2 点体力"),
    75: ("重铅",     "charm",      "equip",           "永久生效：每次抛竿收益 ×1.1 倍，但体力上限 -20、技能冷却时间 +8%（排期按速度 -8%）"),
    76: ("念珠",     "charm",      "equip",           "永久生效：抛竿业力收益 +50%"),
    77: ("灯罩",     "charm",      "equip",           "永久生效：抛竿灵视收益 +50%"),
    78: ("水囊",     "charm",      "equip",           "永久生效：体力上限 +30，但技能冷却时间 +8%（排期按速度 -8%）"),
    79: ("沙漏",     "charm",      "equip",           "永久生效：技能冷却时间 -8%（排期按速度 +8%）"),
    80: ("星盘",     "charm",      "equip",           "永久生效：稀有度提升概率 +4%"),
    81: ("浮标",     "charm",      "equip",           "永久生效：抛竿有 8% 概率把非鱼类转化为鱼类"),
    82: ("手感火热", "status",     "event",           "接下来 3 次抛竿金币与经验收益 ×2"),
    83: ("缠线",     "negative",   "avoid",           "下次抛竿额外消耗 3 体力"),
    84: ("脱水",     "negative",   "avoid",           "立即失去 15 体力"),
    85: ("锈蚀",     "negative",   "avoid",           "接下来 3 次抛竿技能冷却时间 +15%（排期按速度 -15%）"),
    86: ("顿悟",     "status",     "event",           "立即恢复 30 点灵视"),
    87: ("河神的馈赠", "status",   "event",           "立即恢复 60 点业力"),
    88: ("寻宝罗盘", "consumable", "buff",            "接下来 3 次抛竿掉落率 +15%"),
    89: ("星图残片", "consumable", "buff",            "接下来 3 次抛竿咬钩速度 +30%"),
    90: ("潮汐沙漏", "consumable", "cooldown",        "接下来 3 次抛竿技能冷却速度 +35%（加速后 CD = 原 CD ÷ 1.35）"),

    # ---------------- 第 4 页 No.91 - No.104 ----------------
    91: ("透光镜",   "consumable", "transform",       "接下来 2 次抛竿有 40% 概率把非鱼类转化为鱼类"),
    92: ("旧世遗物", "consumable", "buff",            "下次抛竿金币与经验收益 ×2"),
    93: ("无光之鳞", "consumable", "buff",            "下次抛竿稀有度不低于「稀有」"),
    94: ("拾荒者的罗网", "charm",  "equip",           "永久生效：渔获掉落道具的概率 +5%，但金币收益 -8%"),
    95: ("狐狸尾巴毛", "charm",   "equip",           "永久生效：抛竿收益 +8%"),
    96: ("定海针",   "charm",      "equip",           "永久生效：渔获尺寸不低于该鱼最大尺寸的 25%"),
    97: ("引星坠",   "consumable", "buff",            "接下来 1 次抛竿不会钓到 1★、2★ 的鱼"),
    98: ("星辉",     "status",     "event",           "接下来 2 次抛竿不会钓到 1★ 的鱼"),
    99: ("夜航灯",   "charm",      "equip",           "永久生效：事件分支概率 +5%"),
    100: ("灵感",    "status",     "event",           "接下来 2 次抛竿事件收益 ×2"),
    101: ("鲛珠",    "currency",   "unusable",        "无法直接使用：可在碎片商店兑换稀有道具"),
    102: ("呓语螺",  "consumable", "buff",            "特殊商店门票：手动打开鱼人集市，禁止自动使用"),
    103: ("谵妄图腾", "consumable", "buff",           "珍贵道具：手动从七颗随机宝石中选择一颗镶嵌（需空余孔位），禁止自动使用"),
    104: ("罐装净潮", "consumable", "buff",           "立即清除当前所有负面状态"),
}

# 背包“持有 x/y”的分母。分栏件数、效果剩余次数、商店限购均不能作为上限。
# 未确认的 ID 保持未知。护符按类别统一为 1，包含未装备的护符。
HOLD_LIMITS = {
    iid: cap
    for cap, ids in {
        1: (50, 61),
        2: (20,),
        3: (48, 52, 53, 92, 93, 102, 103, 104),
        5: (16, 19, 24, 37, 38, 65, 66, 90, 91),
        10: (1, 2, 3, 6, 7, 8, 9, 10, 13, 14, 15, 17, 18, 21, 22, 23,
             *range(25, 37), 49, 62, 63, 64, 88, 89, 97),
        15: (4, 67),
        30: (5, 11, 12, *range(39, 47)),
        9999: (101,),
    }.items()
    for iid in ids
}
HOLD_LIMITS.update({i: 1 for i, row in CATALOG.items() if row[1] == "charm"})


def hold_limit(item_id: int | str | None) -> int | None:
    try:
        return HOLD_LIMITS.get(int(item_id))
    except (ValueError, TypeError):
        return None


# 用户禁用清单的唯一来源是配置 item_blacklist（默认 "20,50,52,53,67,102,103,104"），
# 由调用方传入 is_forbidden(user_ids=...)；这里只保留结构性禁用。

# ---------------------------------------------------------------- 道具列表 UI
# 道具列表只展示「消耗品 / 鱼饵 / 护符」；货币/状态/负面属于系统项，不进列表。
UI_CATEGORIES = ("consumable", "bait", "charm")
CATEGORY_LABEL = {
    "consumable": "消耗品",
    "bait": "鱼饵",
    "charm": "护符",
    "currency": "货币",
    "status": "状态",
    "negative": "负面",
}
ACTION_LABEL = {
    "restore_stamina": "恢复体力",
    "restore_spirit": "恢复灵视",
    "restore_karma": "恢复业力",
    "free_cast": "免消耗",
    "buff": "增益",
    "transform": "转化",
    "cooldown": "冷却",
    "equip": "护符",
    "event": "事件",
    "unusable": "不可使用",
    "avoid": "负面",
}

# 这些道具可以被手动使用，但绝不能被插件自动使用。
MANUAL_ONLY_IDS = {
    51, 52, 53, 101, 102, 103, 104,
}

EFFECT_GROUP_ORDER = {
    "体力恢复": 0,
    "免消耗": 1,
    "灵视/业力恢复": 2,
    "稀有度/尺寸": 3,
    "收益": 4,
    "咬钩/冷却": 5,
    "掉落": 6,
    "转化": 7,
    "特殊/手动": 8,
    "护符": 9,
    "其他": 10,
}


def category_label(item_id: int | str | None) -> str:
    return CATEGORY_LABEL.get(category(item_id), "其他")


def action_label(item_id: int | str | None) -> str:
    return ACTION_LABEL.get(action(item_id), action(item_id) or "其他")


def is_manual_only(item_id: int | str | dict | None) -> bool:
    """只能手动使用、不能自动使用的道具。"""
    if isinstance(item_id, dict):
        item_id = item_id.get("id")
    try:
        iid = int(item_id)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return True
    if iid in MANUAL_ONLY_IDS:
        return True
    row = CATALOG.get(iid)
    if not row:
        return True
    if row[1] in ("currency", "status", "negative", "charm"):
        return True
    return row[2] in ("unusable", "avoid", "equip", "event")


def is_hard_locked(item_id: int | str | dict | None) -> bool:
    """结构上不允许自动使用（含护符/系统项/宝石商店净化）。"""
    return is_manual_only(item_id)


def effect_group(item_id: int | str | dict | None) -> str:
    """UI 排序用的效果大类。"""
    if isinstance(item_id, dict):
        item_id = item_id.get("id")
    row = get(item_id)
    if not row:
        return "其他"
    name, cat, act, effect = row
    if cat == "charm" or act == "equip":
        return "护符"
    if act == "restore_stamina":
        return "体力恢复"
    if act == "free_cast" or "不消耗体力" in effect or "免消耗" in effect:
        return "免消耗"
    if act in ("restore_spirit", "restore_karma"):
        return "灵视/业力恢复"
    if act == "transform" or "转化为" in effect:
        return "转化"
    if "稀有" in effect or "尺寸" in effect or "★" in effect:
        return "稀有度/尺寸"
    if "掉落" in effect or "道具掉落" in effect:
        return "掉落"
    if "咬钩" in effect or "冷却" in effect:
        return "咬钩/冷却"
    if any(word in effect for word in ("金币", "经验", "业力", "灵视", "收益")):
        return "收益"
    if any(word in effect for word in ("宝石", "镶嵌", "商人", "集市", "负面")):
        return "特殊/手动"
    return "其他"


def effect_order(item_id: int | str | dict | None) -> int:
    return EFFECT_GROUP_ORDER.get(effect_group(item_id), 99)


def list_item_ids() -> list[int]:
    """道具列表要展示的 ID（消耗品/鱼饵/护符）。"""
    return [
        iid for iid, row in CATALOG.items()
        if row and row[1] in UI_CATEGORIES
    ]


# 颜色标签不用了：禁用判断走配置清单 + 分类，不再按颜色兜底。
# 品质只用于体力药「从低到高」的选择顺序；不是禁用判断。
QUALITY_RANK = {"gray": 0, "green": 1, "blue": 2, "purple": 3, "gold": 4}
QUALITY_LABEL = {"gray": "灰", "green": "绿", "blue": "蓝", "purple": "紫", "gold": "金"}

# 背包截图实测的体力药品质（同品质内恢复量越小越先用）。
ITEM_QUALITY = {
    6: "green",    # 凝露 +20
    13: "green",   # 温石 +30
    1: "blue",     # 东方蛇油 +50
    14: "blue",    # 潮息 +60
    15: "purple",  # 沉眠盐 +120
    16: "gold",    # 归墟髓 +240
}


def _infer_quality(gain: int | None) -> str:
    """未知体力药按恢复量兜底，避免新道具排到最后。"""
    if gain is None:
        return ""
    value = int(gain)
    if value <= 10:
        return "gray"
    if value <= 30:
        return "green"
    if value <= 60:
        return "blue"
    if value <= 120:
        return "purple"
    return "gold"


def quality(item_id: int | str | dict | None, gain: int | None = None) -> str:
    if isinstance(item_id, dict):
        item_id = item_id.get("id")
    try:
        known = ITEM_QUALITY.get(int(item_id))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        known = None
    return known or _infer_quality(gain)


def quality_rank(item_id: int | str | dict | None, gain: int | None = None) -> int:
    """品质等级：灰 0、绿 1、蓝 2、紫 3、金 4；未知返回 99。"""
    return QUALITY_RANK.get(quality(item_id, gain), 99)


def quality_label(item_id: int | str | dict | None, gain: int | None = None) -> str:
    return QUALITY_LABEL.get(quality(item_id, gain), "?")


def get(item_id: int | str | dict | None) -> tuple[str, str, str, str] | None:
    """按 ID 查图鉴条目；也接受道具 dict（取其中的 id）。"""
    if isinstance(item_id, dict):
        item_id = item_id.get("id")
    try:
        return CATALOG.get(int(item_id))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def name_of(item_id: int | str | None) -> str:
    row = get(item_id)
    return row[0] if row else ""


def id_by_name(name: str | None) -> int | None:
    """按图鉴里的完整名称反查 ID（「生效中」只有名字，没有 ID）。"""
    text = str(name or "").strip()
    if not text:
        return None
    for iid, row in CATALOG.items():
        if row[0] == text:
            return iid
    return None


def is_negative_name(name: str | None) -> bool:
    """这个名字是不是图鉴里的负面状态。"""
    return category(id_by_name(name)) == "negative"


def category(item_id: int | str | None) -> str:
    row = get(item_id)
    return row[1] if row else ""


def action(item_id: int | str | None) -> str:
    row = get(item_id)
    return row[2] if row else ""


def is_bait(item_id: int | str | None) -> bool:
    return category(item_id) == "bait"


def is_charm(item_id: int | str | None) -> bool:
    return category(item_id) == "charm"


def is_forbidden(item_id: int | str | dict | None,
                 user_ids: set[str] | set[int] | None = None) -> bool:
    """绝不该发「使用」的：用户禁用清单 + 货币/状态/负面/不可使用。

    user_ids 来自配置 item_blacklist（禁用清单的唯一来源），调用方负责传入。
    """
    if isinstance(item_id, dict):
        item_id = item_id.get("id")
    try:
        if user_ids and str(item_id) in {str(u) for u in user_ids}:
            return True
    except (TypeError, ValueError):
        pass
    row = get(item_id)
    if not row:
        return False
    return row[1] in ("currency", "status", "negative") or row[2] in ("unusable", "avoid")


# 解除/净化/驱散类道具：用户明确要求不自动使用，留着人工判断
CLEANSE_WORDS = ("解除", "净化", "驱散", "清除", "消除", "移除", "免疫")


def is_cleanse_effect(effect: str | None) -> bool:
    """这句效果是不是「解除/净化」类。"""
    text = str(effect or "")
    return bool(text) and any(w in text for w in CLEANSE_WORDS)
