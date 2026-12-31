"""Bounded stamina planning and per-account, acknowledged potion batches."""
import asyncio
import time
from typing import NamedTuple

from . import item_catalog, parser
from .item_policy import get_item_policy
from .managed_items import current_stage
from .state import PHASE_WAIT_BITE


# 凝露、温石、东方蛇油、潮息。调高批量目标也不能把大药变成连用药。
BATCH_POTIONS = frozenset({"6", "13", "1", "14"})


class BatchIdentity(NamedTuple):
    uid: str
    group: str
    bot: str
    context: tuple
    stage: str | None
    mode: str
    target: int
    bag_ts: float
    generation: int | None
    cost: int


def first_potion(choices, stamina, cap, target):
    """Maximize final stamina, then prefer more small doses. Only the first is sent."""
    paths = {stamina: ()}
    order = sorted(choices, key=lambda k: (choices[k][0], int(k)))
    for iid in order:
        gain, count, ceiling = choices[iid]
        new = {}
        for start, path in paths.items():
            for n in range(min(count, (target-start)//gain)+1):
                end = start + n*gain
                # One overflow at most, and only the final dose can claim it.
                if n and (end > ceiling or end-gain > cap):
                    break
                trial = path + (n,)
                if trial > new.get(end, ()):
                    new[end] = trial
        paths = new
    best = max(paths)
    return next((k for k,n in zip(order, paths[best]) if n), None)


class PotionBatchMixin:
    @property
    def _potion_batches(self):
        if not hasattr(self, "_active_batches"):
            self._active_batches = {}
        return self._active_batches

    @property
    def stamina_batch_enable(self):
        return self._acc_get("stamina_batch_enable", False) is True

    @property
    def stamina_batch_target(self):
        value = self._acc_get("stamina_batch_target", 100)
        if isinstance(value, str) and value.isascii() and value.isdigit() and len(value) <= 3:
            value = int(value)
        return value if type(value) is int and 1 <= value <= 999 else 0

    def _batch_info(self):
        run = self._potion_batches.get(self._current_uin())
        return dict(enabled=self.stamina_batch_enable, target=self.stamina_batch_target,
                    active=bool(run), confirmed=run["count"] if run else 0)

    def _batch_identity(self):
        p = getattr(self, "plugins", None)
        mode = self.fishing_mode()
        s = self._state
        return BatchIdentity(self._current_uin(), self.group_a, self.game_bot, self._potion_context()[:4],
                             current_stage(self, mode), self.effective_mode(), self.stamina_batch_target,
                             s.get("last_bag_ts"), getattr(p, "generation", None), self._cast_cost())

    def _batch_live(self, run):
        return (run["task"] is asyncio.current_task() and self._batch_identity() == run["identity"]
                and self._item_extension() is run["owner"] and self.stamina_batch_enable
                and self.enabled and self.item_use_enabled and not self.dry_run
                and self._state.get("phase") != PHASE_WAIT_BITE and not self._active_free_cast_id()
                and self.effective_mode() != "rotate" and not self._bag_is_stale())

    def _is_batch_potion(self, item):
        return str(item.get("id")) in BATCH_POTIONS and self.stamina_batch_enable

    def _verified_potion_gain(self, item):
        """Both routes require one unambiguous bag row and the catalog gain."""
        iid = str(item.get("id"))
        if (item_catalog.action(iid) != "restore_stamina"
                or self._item_mode(iid) != "use" or self._is_active_now(item) or self._guard_active(iid)
                or self._find_item(iid) is not item or
                sum(str(i.get("id")) == iid for i in self._state.get("items") or []) != 1):
            return None
        held, total = item.get("held"), item.get("total")
        if type(held) is not int or held < 1 or total is not None and (type(total) is not int or held > total):
            return None
        info = parser.parse_effect(str(item.get("effect") or ""))
        gain = (info.get("values") or {}).get("stamina")
        if (info.get("kind") != "restore" or type(gain) not in (int, float) or gain <= 0
                or gain != parser.parse_effect(item_catalog.get(iid)[3])["values"]["stamina"]):
            return None
        return int(gain)

    def _dose(self, item, stamina, cap):
        """Read fresh small-potion stock and limits without calling _item_allowed recursively."""
        if stamina is None or stamina < 0 or not cap or not self._is_batch_potion(item):
            return None
        gain = self._verified_potion_gain(item)
        if gain is None:
            return None
        iid, held = str(item["id"]), item["held"]
        uid = self._current_uin()
        source = self._item_extension()
        rule = self._policy()["items"].get(iid, {})
        rules = [rule]
        if isinstance(source, dict):
            rules.append(source.get(iid, {}))
        elif source:
            rules = [source.rule(get_item_policy(self), uid, iid)]
        usage = self._state.get("usage_524", {}).get(iid, {})
        used = usage.get("count", 0) if usage.get("day") == time.strftime("%Y-%m-%d") else 0
        count = held
        for rule in rules:
            count = min(count, held-rule.get("reserve", 0))
            if rule.get("daily"):
                count = min(count, rule["daily"]-used)
            if rule.get("cooldown"):
                count = min(count, 1)
            if rule.get("energy"):
                count = min(count, 1 + (rule["energy"]-stamina)//gain)
        ceiling = cap
        if not self._state.get("stamina_overflow_used"):
            permission = self._extension_overflow(iid)
            if permission is True:
                ceiling = self.stamina_batch_target
            elif permission is None and self.stamina_overflow_enable:
                ceiling += self.stamina_overflow_max
        ceiling = min(ceiling, self.stamina_batch_target)
        if count > 0 and stamina + gain <= ceiling:
            return gain, int(count), ceiling

    def _batch_send_ready(self, iid, run):
        if not self._batch_live(run) or run["pending"] != str(iid):
            return False
        stamina = self._estimated_stamina()
        item = run["rows"][str(iid)]
        dose = self._dose(item, stamina, self._effective_stamina_max())
        return bool(dose and dose[0] == run["gain"] and stamina == run["before"]
                    and item["held"] == run["held"] and not self._pause_reason())

    def _batch_choices(self, rows, stamina, cap):
        choices = {}
        for key, item in rows.items():
            dose = self._dose(item, stamina, cap)
            if dose and self._can_auto_use(item):
                choices[key] = dose
        return choices

    async def _run_batch(self, rows, identity, owner, direct=False):
        """Called with the account item lock. Return (any confirmed, safe to continue)."""
        uid, s = self._current_uin(), self._state
        if (not rows or uid in self._potion_batches or self._batch_identity() != identity
                or s.get("potion_sent_cast") == (s.get("last_cast_ts") or 0)):
            return False, False
        if self.dry_run:
            self._log_event(f"[批量补充体力] 干跑，目标 {self.stamina_batch_target}，跳过发送")
            return False, True
        run = dict(task=asyncio.current_task(), identity=identity, owner=owner, rows=rows,
                   count=0, pending=None)
        self._potion_batches[uid] = run
        host = getattr(self, "plugins", None)
        try:
            if direct and host and "before_item_plan" in host.subs:
                result = await host.dispatch("before_item_plan", uid, {"items":list(rows)})
                rows = {k:rows[k] for k in result.get("items", rows) if k in rows}
            floor = 0
            while self._batch_live(run):
                stamina, cap = self._estimated_stamina(), self._effective_stamina_max()
                if (stamina is None or stamina < floor or not run["count"] and stamina >= self._cast_cost()
                        or any(self._find_item(k) is not row for k,row in rows.items())):
                    return bool(run["count"]), False
                stamina = int(stamina)
                choices = self._batch_choices(rows, stamina, cap)
                iid = first_potion(choices, stamina, cap, self.stamina_batch_target)
                if not iid:
                    break
                if host and host.provider("stamina", uid, self.group_a):
                    decision = await host.decide("stamina", uid, self.group_a, stamina=stamina, cap=cap,
                                                 cost=self._cast_cost(), suggested=iid,
                                                 candidates={k:v[0] for k,v in choices.items()})
                    if decision.get("item") == "skip":
                        break
                    if decision.get("item") in choices:
                        iid = decision["item"]
                row, gain = rows[iid], choices[iid][0]
                run.update(pending=iid, before=stamina, held=row["held"], gain=gain)
                if host and "before_item_use" in host.subs:
                    if (await host.dispatch("before_item_use", uid, {"item":iid})).get("block"):
                        break
                if not self._batch_send_ready(iid, run) or not self._can_auto_use(row):
                    return bool(run["count"]), False
                before = self._potion_context()
                s["potion_try_ts"] = time.time()
                self._last_use_failed = False
                self._log_event(f"[批量补充体力] {stamina} / 目标 {identity.target}，使用 {iid} (+{gain})，等待回执")
                if not await self.cmd_use(iid) or self._last_use_failed:
                    self._log_event("[批量补充体力] 未确认成功，停止本批，不重发")
                    return bool(run["count"]), False
                same_stock = self._find_item(iid) is row and row.get("held") == run["held"]
                if same_stock:
                    row["held"] -= 1
                # Authoritative stamina received while waiting wins over local credit.
                latest = self._estimated_stamina()
                if latest is None or not self._credit_potion(before, max(stamina, int(latest)), cap, gain):
                    return bool(run["count"]), False
                if run["count"] == 0:
                    # _credit_potion clears the shortage latch on the first success.
                    run["identity"] = identity._replace(context=before[:3] + (0.0,))
                run["count"] += 1
                run["pending"] = None
                floor = stamina + gain
                if not same_stock or s.get("stamina") is None or s["stamina"] < floor:
                    return True, False
                if run.get("ambiguous_receipt"):
                    self._log_event("[批量补充体力] 回执缺少消息 ID，停止连用以免重复计数")
                    return True, False
                if s["stamina"] >= self.stamina_batch_target or s["stamina"] > cap:
                    break
            return bool(run["count"]), self._batch_live(run)
        finally:
            self._potion_batches.pop(uid, None)
            if run["count"]:
                self._log_event(f"[批量补充体力] 已确认 {run['count']} 瓶，当前体力 {s.get('stamina')}")
                self._save_state()
