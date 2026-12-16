"""钓鱼模式系统：倒转/轮转/编织/自定义——指令文本、触发条件、实际消耗。

常量与选路规则（自 fishing.py 拆出，2026-11-01 总分重构）。
"""

from __future__ import annotations

import re
import time

MODE_ALIASES = {
    "invert": "invert", "倒转": "invert",
    "rotate": "rotate", "轮转": "rotate",
    "weave": "weave", "编织": "weave",
    "custom": "custom", "自定义": "custom",
    "starhole": "starhole", "星孔": "starhole",
}

MODE_LABELS = {
    "invert": "倒转", "rotate": "轮转", "weave": "编织",
    "custom": "自定义", "starhole": "星孔",
}


def normalize_mode(text: str) -> str:
    """把中文/英文模式名收敛成 canonical；不认识返回空串。"""
    return MODE_ALIASES.get(str(text or "").strip().lower(), "")

CAST_PLAIN = "抛竿"

CAST_HARVEST = "抛竿 丰收"

CAST_WEAVE = "抛竿 丰收 编织 双生"


LEARNED_COST_TTL_FLOOR = 600.0


class ModesMixin:


    def _clear_learned_cost(self) -> None:
        self._state["cast_cost_seen"] = 0
        self._state["cast_cost_seen_ts"] = 0.0

    def fishing_mode(self) -> str:
        raw = str(self._acc_get("fishing_mode", "invert") or "").strip().lower()
        return MODE_ALIASES.get(raw, "invert")

    async def switch_mode(self, uin: str, mode: str) -> str:
        """统一切换入口（群指令 / WebUI 共用）：写配置 + 处理星孔/编织的运行时副作用。

        返回 canonical 模式名；未知模式抛 ValueError。
        """
        canonical = normalize_mode(mode)
        if not canonical:
            raise ValueError("未知模式")
        target = str(uin or "")
        if not target:
            raise ValueError("缺 uin")
        token = self._UIN.set(target)
        try:
            self._set_account_override(target, "fishing_mode", canonical)
            if canonical == "starhole":
                # 进入星孔：发送当前阶段护符，保证游戏侧与本地一致
                await self.starhole_enter()
            else:
                # 切离星孔：清掉没发出去的护符 pending，避免它继续拦抛竿
                if self._state.get("starhole_charm_pending"):
                    self._state["starhole_charm_pending"] = None
                    self._save_state()
            if canonical == "weave":
                # 切到编织：第一条立即发，不继承旧排期
                self._state["weave_phase"] = "weave"
                self._state["next_weave_at"] = 0.0
                self._state["last_cast_kind"] = ""
                self._state["next_cast_at"] = 0
                self._state["cast_pending"] = True
                self._state["phase"] = "cooldown"
                self._save_state()
        finally:
            self._UIN.reset(token)
        return canonical

    def starhole_phase(self) -> str:
        """星孔模式当前阶段：invert（倒转）或 rotate（轮转）。"""
        phase = str(self._state.get("starhole_phase") or "invert").strip().lower()
        return "rotate" if phase == "rotate" else "invert"

    def starhole_charm_command(self, target: str) -> str:
        """星孔切换指令文本：只保留「护符 ...」部分，@ 由发送层补。"""
        key = "starhole_charm_rotate" if target == "rotate" else "starhole_charm_invert"
        raw = str(self._acc_get(key, "") or "").strip()
        if not raw:
            return "护符"
        if raw.startswith("护符"):
            return raw
        return f"护符 {raw}"

    def starhole_return_stamina(self) -> int:
        """星孔切回倒转的体力阈值：绝对值或按上限百分比（如 "30%"）。"""
        raw = self._acc_get("starhole_return_stamina", 15)
        text = str(raw or "").strip()
        if text.endswith("%"):
            try:
                pct = float(text[:-1]) / 100.0
                cap = self._effective_stamina_max()
                if cap > 0:
                    return max(1, int(round(cap * pct)))
            except (TypeError, ValueError):
                pass
        try:
            return max(1, int(raw or 15))
        except (TypeError, ValueError):
            return 15

    def effective_mode(self) -> str:
        """实际用于指令/排期的模式：星孔按当前阶段映射到 invert 或 rotate。"""
        mode = self.fishing_mode()
        if mode == "starhole":
            return self.starhole_phase()
        return mode

    def weave_phase(self) -> str:
        """编织内部阶段：weave=该发编织，drain=普通竿消耗体力，rest=等 CD/体力。"""
        raw = str(self._state.get("weave_phase") or "weave").strip().lower()
        return raw if raw in ("weave", "drain", "rest") else "weave"

    def weave_cd_fallback_seconds(self) -> float:
        """没有背包/文本 CD 时的兜底等待；0=只信游戏回执。"""
        try:
            minutes = float(self._acc_get(
                "weave_harvest_cd_minutes",
                self._get("weave_harvest_cd_minutes", 0),
            ))
        except (TypeError, ValueError):
            minutes = 0.0
        return max(0.0, minutes * 60.0)

    def rotate_like(self) -> bool:
        """当前是否处于轮转（含星孔轮转阶段）。"""
        mode = self.fishing_mode()
        if mode == "rotate":
            return True
        return mode == "starhole" and self.starhole_phase() == "rotate"


    def cast_action(self) -> str | None:
        """编织模式当前动作：weave=发编织，plain=发普通竿，wait=等待。

        其他模式返回 None，保持原有单指令逻辑。
        """
        if self.fishing_mode() != "weave":
            return None
        phase = self.weave_phase()
        if phase == "drain":
            return "plain"
        if phase == "rest":
            return "wait"
        return "weave"

    def _maybe_advance_weave_phase(self) -> None:
        """rest 到点后切回 weave，允许下一条编织。"""
        if self.fishing_mode() != "weave" or self.weave_phase() != "rest":
            return
        now = time.time()
        if now < float(self._state.get("next_weave_at") or 0):
            return
        self._state["weave_phase"] = "weave"
        self._state["next_cast_at"] = now
        self._state["cast_pending"] = True
        self._save_state()
        self._log_event("[编织] 双生CD/体力已就绪，准备下一条编织")

    def reset_weave_state_on_startup(self) -> None:
        """重启后编织第一条不继承旧 CD：清掉 rest 排期，立即按体力判断。"""
        changed = []
        for uin in self._all_uins():
            token = self._UIN.set(uin)
            try:
                if self.fishing_mode() != "weave":
                    continue
                self._state["weave_phase"] = "weave"
                self._state["next_weave_at"] = 0.0
                self._state["weave_ready_until"] = 0.0
                self._state["next_cast_at"] = 0
                self._state["cast_pending"] = True
                self._state["phase"] = "cooldown"
                changed.append(uin)
            finally:
                self._UIN.reset(token)
        if changed:
            self._save_state(force=True)
            self._log_event(
                "[编织] 启动重置，第一条不继承旧 CD: " + ", ".join(changed)
            )

    def reset_starhole_state_on_startup(self) -> None:
        """重启后星孔强制从倒转开始，并排队发送倒转护符。"""
        changed = []
        for uin in self._all_uins():
            token = self._UIN.set(uin)
            try:
                if self.fishing_mode() != "starhole":
                    continue
                self._state["starhole_phase"] = "invert"
                self._state["starhole_phase_ts"] = time.time()
                self._state["phase"] = "cooldown"
                self._state["cast_pending"] = False
                self._state["next_cast_at"] = 0
                if self.dry_run:
                    self._state["starhole_charm_pending"] = None
                else:
                    # tick 会先发倒转护符，发送成功前不抛竿
                    self._state["starhole_charm_pending"] = {
                        "target": "invert",
                        "since": 0,
                        "attempts": 0,
                    }
                changed.append(uin)
            finally:
                self._UIN.reset(token)
        if changed:
            self._save_state(force=True)
            self._log_event(
                "[星孔] 启动重置为倒转阶段: " + ", ".join(changed)
            )



    def weave_cost(self) -> int:
        try:
            value = int(self._acc_get("weave_stamina_cost", self._get("weave_stamina_cost", 60)))
        except (TypeError, ValueError):
            return 60
        return value if value > 0 else 60

    def weave_gate_cost(self) -> int:
        """编织动作的体力门槛：上限低于配置成本时，按满体力算，避免永远等不到。"""
        cost = self.weave_cost()
        cap = self._effective_stamina_max()
        return min(cost, cap) if cap > 0 else cost



    def rotate_cd_seconds(self) -> float:
        try:
            minutes = float(self._acc_get(
                "rotate_harvest_cd_minutes", self._get("rotate_harvest_cd_minutes", 60)
            ))
        except (TypeError, ValueError):
            minutes = 60.0
        return max(0.0, minutes * 60.0)



    def custom_cast_command(self) -> str:
        """自定义模式每次发送的指令文本（任意文字，如「抛竿 xxx」或「xxxx」）。"""
        raw = str(self._acc_get("custom_cast_command", "抛竿") or "").strip()
        return raw or "抛竿"



    def custom_trigger_stamina(self) -> bool:
        """自定义模式触发开关：True=按体力发（体力够门槛才发，不足走吃药/排期链）；
        False=按时间发（按 custom_interval_seconds 轮发，不看体力）。"""
        return bool(self._acc_get("custom_trigger_stamina", False))



    def custom_cast_cost(self) -> int:
        """按体力发时的体力门槛（应 ≥ 单次实际消耗）。仅 custom_trigger_stamina=True 生效。"""
        try:
            return max(0, int(self._acc_get("custom_cast_cost", 0)))
        except (TypeError, ValueError):
            return 0



    def custom_interval_seconds(self) -> float:
        """按时间发时的发送间隔（秒）。仅 custom_trigger_stamina=False 生效。"""
        try:
            return max(1.0, float(self._acc_get("custom_interval_seconds", 300)))
        except (TypeError, ValueError):
            return 300.0



    def custom_wait_bite(self) -> bool:
        """自定义模式发送后是否进等咬钩（收竿逻辑照常）。默认否：发完进冷却轮发。"""
        return bool(self._acc_get("custom_wait_bite", False))



    def _apply_blasphemy(self, command: str) -> str:
        """业力高于阈值时，在抛竿指令末尾追加「渎神」。

        轮转/星孔轮转不耗体力也不走抛竿，硬性跳过；自定义模式只有指令里
        明确包含「抛竿」时才追加，避免把签到等自定义文本改坏。
        """
        cmd = str(command or "").strip()
        if not cmd:
            return cmd
        # 自定义抛竿可显式包含渎神，仍须校验余额。
        explicit = "抛竿" in cmd and bool(re.search(r"(?:^|\s)渎神(?=\s|$)", cmd))
        if explicit:
            if self._can_pay_blasphemy():
                return cmd
            return re.sub(r"(?:^|\s+)渎神(?=\s|$)", "", cmd).strip()
        if "渎神" in cmd:
            return cmd
        if not self.blasphemy_enabled:
            return cmd
        if self.effective_mode() == "rotate":
            return cmd
        if "抛竿" not in cmd:
            return cmd
        if not self._can_pay_blasphemy():
            return cmd
        if int(self._state["karma"]) <= self.blasphemy_threshold:
            return cmd
        return f"{cmd} 渎神"

    def _can_pay_blasphemy(self) -> bool:
        karma = self._state.get("karma")
        try:
            return int(karma) >= self.blasphemy_cost
        except (TypeError, ValueError):
            return False

    def cast_command(self, action: str | None = None) -> str:
        """当前模式下一条抛竿指令；编织按内部阶段切换编织/普通竿。"""
        mode = self.fishing_mode()
        if mode == "starhole":
            mode = self.starhole_phase()
        if mode == "custom":
            command = self.custom_cast_command()
        elif mode == "weave":
            act = action or self.cast_action()
            command = CAST_PLAIN if act == "plain" else CAST_WEAVE
        elif mode == "rotate":
            command = CAST_HARVEST
        else:
            command = CAST_PLAIN
        return self._apply_blasphemy(command)

    def _cast_cost(self, action: str | None = None) -> int:
        """抛竿实际消耗。编织按内部阶段：普通竿 stamina_cost，编织 weave_stamina_cost；
        自定义按 custom_cast_cost（0=按时间发，不查体力）；被拒过说明配置值偏小
        （debuff 抬高消耗），用学到值兜底。"""
        mode = self.fishing_mode()
        if mode == "starhole":
            mode = self.starhole_phase()
        # 轮转不耗体力（只看丰收 CD）；自定义按时间发也不涉及体力——
        # 这两种直接返回 0，不能落进 else 拿倒转的 stamina_cost，
        # 学到的 cast_cost_seen 也不参与（否则轮转会被旧值顶成 15）。
        if mode == "rotate":
            return 0
        if mode == "custom" and not self.custom_trigger_stamina():
            return 0
        if mode == "weave":
            act = action or self.cast_action()
            if act != "plain":
                # 编织整笔消耗按配置，不参与普通竿的学习值，避免互相污染
                return self.weave_cost()
            base = self.stamina_cost
        elif mode == "custom":
            base = self.custom_cast_cost()
        else:
            base = self.stamina_cost
        try:
            learned = int(self._state.get("cast_cost_seen") or 0)
        except (TypeError, ValueError):
            learned = 0
        try:
            learned_ts = float(self._state.get("cast_cost_seen_ts") or 0)
        except (TypeError, ValueError):
            learned_ts = 0.0
        cap = self._effective_stamina_max()
        if learned:
            ttl = max(LEARNED_COST_TTL_FLOOR, self.cast_interval * 6)
            if learned_ts <= 0 or time.time() - learned_ts > ttl:
                self._log_event(
                    f"[减益] 学习消耗 {learned} 已过期/无时间戳，恢复配置值 {base}",
                    evt="cost.learned_clear",
                    uin=str(self._UIN.get() or "-"),
                    reason="no_ts" if learned_ts <= 0 else "ttl",
                    learned=learned,
                    age=round(time.time() - learned_ts, 1) if learned_ts else None,
                )
                learned = 0
                self._clear_learned_cost()
        # 学到的值不能无限涨：超过上限或比配置高 20 以上，基本是误判，直接丢掉。
        if learned and (learned > base + 20 or (cap and learned > cap)):
            learned = 0
            self._clear_learned_cost()
        return max(base, learned)


RE_HARVEST_CD = re.compile(
    r"【?\s*(丰收|编织|双生)\s*】?[^\n]{0,30}?"
    r"(?:(?:CD|冷却)[^\n0-9]{0,20}?|(?:还需|需要|剩余|还要|等待|恢复)[^\n0-9]{0,12}?)"
    r"(\d{1,6})\s*(?:秒|s)",
    re.IGNORECASE,
)
# 「丰收 320 秒后」「编织还有 12s」这类没有 CD/冷却字样的提示
RE_HARVEST_CD_AFTER = re.compile(
    r"【?\s*(丰收|编织|双生)\s*】?[^\n]{0,16}?(\d{1,6})\s*(?:秒|s)\s*(?:后|之后)",
    re.IGNORECASE,
)

# 丰收/编织发送后的最小静默期：防止 CD 回执或旧排期把第二条提前到几秒内
HARVEST_MIN_GAP = 10.0


def harvest_cd_from_text(text: str) -> tuple[str, int] | None:
    """从游戏提示里抽 (变体, 剩余秒数)；匹配不到返回 None。

    兼容：`【丰收】CD中(320秒)`、`丰收cd 320秒`、`丰收 CD：320秒`、
    `【编织】冷却中，剩余 320 秒`、`丰收技能冷却中，还需等待320s`、
    `丰收 320 秒后`、全角数字。
    """
    value = str(text or "")
    value = value.translate(str.maketrans("０１２３４５６７８９", "0123456789"))
    m = RE_HARVEST_CD.search(value) or RE_HARVEST_CD_AFTER.search(value)
    if not m:
        return None
    variant = m.group(1)
    seconds = int(m.group(2))
    return (variant, max(1, seconds))
