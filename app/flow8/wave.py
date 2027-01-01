"""One read-only page-one check per account and cast. Never owns the inventory cursor."""
import asyncio
import time

from .. import ocr, parser
from ..components import Image


class WaveCheck:
    def _wave_enabled(self):
        return self.enabled and not self.dry_run and (
            self.forward_rare_catch_images or
            (self.auto_cleanse_giant_wave and self.item_use_enabled
             and parser.item_held_count(self._state.get("items"), 104)))

    def _wave_busy(self, uid):
        shop = getattr(getattr(self, "_shop", None), "wait", None)
        return (self._expect in ("record", "bag", "auto")
                or uid in getattr(self, "_snapshot_jobs", {})
                or uid in getattr(self, "_reading_snapshots", ())
                or (shop and shop["uid"] == uid and shop["kind"] in ("bag", "coins")))

    def _start_wave_check(self, layers, end):
        uid, s = self._current_uin(), self._state
        cast = s.get("last_cast_ts") or 0
        if (not cast or end < int(cast) or end <= s.get("wave_clear_ts", 0)
                or end < max(s.get("rare_cast_ts", 0), s.get("rare_bag_ts", 0))
                or time.time() - cast > 45 or s.get("wave_checked_cast") == cast):
            return
        s["wave_checked_cast"] = cast
        self._save_state()
        # Capture the old window by value before a reel can open the next one.
        window = self._rare_images.pop(uid, {})
        previous = s.get("rare_effect_layers") or 0
        needs_notice = self.forward_rare_catch_images and not s.get("rare_effect_notified")
        needs_item = (self.auto_cleanse_giant_wave and self.item_use_enabled
                      and not s.get("giant_wave_cleanse_attempted")
                      and not s.get("giant_wave_cleanse_pending")
                      and parser.item_held_count(s.get("items"), 104))
        if (not self._wave_enabled() or not self.group_a or s.get("giant_wave_cleanse_inflight")
                or (layers <= previous and not needs_notice and not needs_item)):
            for task in window.values():
                task.cancel()
            return
        jobs = self.__dict__.setdefault("_wave_checks", {})
        old = jobs.get(uid)
        if old:
            for task in old["window"].values():
                task.cancel()
            old["task"].cancel()
        check = dict(cast=cast, end=end, group=self.group_a, bot=self.game_bot,
                     window=window, sent=0, result=asyncio.get_running_loop().create_future())
        jobs[uid] = check
        check["task"] = self._background(self._verify_wave(uid, check))

    def _wave_current(self, check):
        return (getattr(self, "_wave_checks", {}).get(self._current_uin()) is check
                and self._state.get("last_cast_ts") == check["cast"]
                and check["end"] > self._state.get("wave_clear_ts", 0)
                and check["group"] == self.group_a and check["bot"] == self.game_bot
                and self._wave_enabled())

    def _wave_before_send(self, uid):
        check = getattr(self, "_wave_checks", {}).get(uid)
        if (not check or check["task"] is not asyncio.current_task()
                or not self._wave_current(check) or self._wave_busy(uid) or check["sent"]):
            return False
        check["sent"] = time.time()
        self.__dict__.setdefault("_wave_replies", {})[uid] = check["sent"]
        return True

    def _wave_image(self, event, uid, group, sender):
        sent = getattr(self, "_wave_replies", {}).get(uid)
        if (not sent or group != self.group_a or sender != self.game_bot
                or time.time() - sent > 60 or self._all_mentioned(event) != [uid]):
            return False
        images = [c for c in event.get_messages() if isinstance(c, Image)]
        if not images or parser.is_cast_notice(event.message_str or "") or parser.is_bite_like(event.message_str or ""):
            return False
        stamp = self._rare_time(event)
        check = getattr(self, "_wave_checks", {}).get(uid)
        # A newer regular request owns its own replies. A late probe must never
        # fall through to the normal 180-second inventory/record fallback.
        if (self._wave_busy(uid) or max(self._state.get("bag_asked_ts") or 0,
                                       self._state.get("record_ask_ts") or 0) > sent):
            return False
        if not check and self.group_a == self.group_b:
            return False
        if (check and check["sent"] == sent and self._wave_current(check)
                and not check["result"].done() and len(images) == 1
                and int(sent) <= stamp <= time.time()+5):
            check["result"].set_result((images[0], stamp))
        return True

    async def _verify_wave(self, uid, check):
        result = check["result"]
        try:
            if not self._wave_current(check):
                return
            if self.group_a != self.group_b and not self._wave_busy(uid):
                ready = max((self._state.get("last_send_ts") or 0) + self.min_interval,
                            getattr(self, "_global_last_send_ts", 0) +
                            float(self._get("global_send_interval", 0) or 0))
                if ready > time.time():
                    await asyncio.sleep(ready - time.time())
            if not self._wave_current(check):
                return
            if self._wave_busy(uid):
                # An ordinary in-flight bag read will publish its own effects.
                if (self._expect != "bag" or (self._state.get("bag_asked_ts") or 0) < check["cast"]
                        or getattr(self, "_bag_scans", {}).get(uid, {}).get("number", 1) != 1):
                    self._log_event("[巨浪核验] 已有其他查询，跳过")
                    return
                check["reuse"] = True
            else:
                if not await self._send(check["group"], "背包", True, reason="auto.wave_check"):
                    self._log_event("[巨浪核验] 未发送，本杆不重试")
                    return
            value, stamp = await asyncio.wait_for(result, 20)
            if check.get("reuse"):
                layers = value
            else:
                layers = await asyncio.wait_for(self._wave_ocr(value, check), 45)
            if self._wave_current(check) and type(layers) is int and 0 <= layers <= 20:
                self._log_event(f"[巨浪核验] 第一页生效中 {layers} 层", evt="wave.verified", layers=layers)
                self._wave_sample("背包核验", layers, stamp, check=check)
            else:
                self._log_event("[巨浪核验] 未确认或已过期，取消本轮")
        except asyncio.TimeoutError:
            self._log_event("[巨浪核验] 超时，本杆不重试")
        except Exception as exc:
            self._log_event(f"[巨浪核验] 读取失败 {type(exc).__name__}，本杆不重试")
        finally:
            if self._wave_checks.get(uid) is check:
                self._wave_checks.pop(uid)
            for task in check["window"].values():
                task.cancel()

    async def _wave_ocr(self, image, check):
        def validate():
            if not self._wave_current(check):
                raise ocr.DeferredImage

        async def gate():
            validate()
            if self._get("cloud_mode", False):
                from ..cloud_guard import available_mb
                if available_mb() < max(32, int(self._get("cloud_min_free_mb", 120) or 120)):
                    raise ocr.DeferredImage

        gate.owner = asyncio.current_task()
        gate.priority, gate.snapshot, gate.timing, gate.validate = 4, "wave", {}, validate
        token = ocr.memory_gate.set(gate)
        try:
            return await self._ocr_snapshot(image, "wave")
        finally:
            ocr.memory_gate.reset(token)
