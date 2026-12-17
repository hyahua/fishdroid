"""按账号处理手感火热、巨浪和收竿后的图片。"""
from __future__ import annotations

import asyncio
import base64
import re
import time
from pathlib import Path

import aiohttp

from . import parser
from .components import At, Image
from .state import PHASE_WAIT_BITE


class RareEffectsMixin:
    def _observe_hot(self, present, count=None):
        """只在进入高次数区间时重置，6→5→4 和重复快照均保持锁定。"""
        state = self._state
        active = present and count != 0
        # 抛竿提示通常没有次数。先提示、后首次读到 6/6 仍是同一次出红。
        previous = state.get("rare_hot_count")
        if not active or (count is not None and count >= 4 and previous is not None and 0 < previous < 4):
            state["rare_effect_notified"] = False
            state["giant_wave_cleanse_attempted"] = False
        if not active:
            state["giant_wave_cleanse_pending"] = False
        if not active or count is not None:
            state["rare_hot_count"] = count if active else 0
        state["rare_effect_hot"] = active

    def _rare_bag(self, names, counts, event=None, *, snapshot_ts=None):
        ts = snapshot_ts if snapshot_ts is not None else self._rare_time(event)
        if ts and ts < max(self._state.get("rare_cast_ts", 0), self._state.get("rare_bag_ts", 0),
                           int(self._state.get("rare_window_start") or 0)):
            return
        expired_ts = self._state.get("rare_hot_expired_ts", 0)
        if expired_ts and ts and ts <= expired_ts:
            return
        if ts:
            self._state["rare_bag_ts"] = ts
        hot_count = counts.get("手感火热")
        # OCR 的名称命中也可能来自描述或结束提示。背包须读到正的剩余次数。
        has_hot = "手感火热" in names
        if has_hot and hot_count is None:
            self._state["rare_effect_hot"] = False
        else:
            self._observe_hot(has_hot, hot_count)
        layers = counts.get("巨浪") if "巨浪" in names else 0
        if layers is not None:
            self._state["rare_effect_layers"] = layers
            if layers <= 3:
                self._state["giant_wave_cleanse_pending"] = False

        if self._state["rare_effect_hot"] and layers is not None and layers > 3:
            self._queue_rare_cleanse("背包", layers)
            self._queue_rare_notification("背包", layers, ts)
        else:
            self._state["giant_wave_cleanse_pending"] = False

    def _rare_hot_expired(self, event):
        state = self._state
        ts = self._rare_time(event) or int(time.time())
        if ts < max(state.get("rare_cast_ts", 0), state.get("rare_bag_ts", 0),
                    state.get("rare_hot_expired_ts", 0)):
            return
        state["rare_hot_expired_ts"] = ts
        self._observe_hot(False)
        self._save_state()
        self._log_event("[出红] 手感火热结束，取消待净化及更新本轮状态",
                        evt="rare.hot_expired")

    def _rare_cast(self, text, event):
        state = self._state
        end = self._rare_time(event)
        if end and end < max(state.get("rare_cast_ts", 0), state.get("rare_bag_ts", 0),
                             int(state.get("last_reel_ts") or 0)):
            return
        if end and end <= state.get("rare_hot_expired_ts", 0):
            return
        if end:
            state["rare_cast_ts"] = end
        state["fault_streak"] = 0
        counts = parser.effect_counts(text)
        self._observe_hot(parser.hot_cast_effect(text), counts.get("手感火热"))
        layers = parser.giant_wave_layers(text)
        state["rare_effect_layers"] = layers
        if not state["rare_effect_hot"] or layers is None or layers <= 3:
            state["giant_wave_cleanse_pending"] = False
            self._drop_window(self._current_uin())
            return
        if self.dry_run or not self.enabled:
            self._drop_window(self._current_uin())
            return
        self._queue_rare_cleanse("抛竿", layers)
        self._queue_rare_notification("抛竿", layers, end)

    def _queue_rare_cleanse(self, source, layers):
        state = self._state
        if (self.enabled and not self.dry_run and self.auto_cleanse_giant_wave and self.item_use_enabled
                and not state.get("giant_wave_cleanse_pending")
                and not state.get("giant_wave_cleanse_attempted")
                and not state.get("giant_wave_cleanse_inflight")
                and parser.item_held_count(state.get("items"), 104)):
            state["giant_wave_cleanse_pending"] = True
            self._log_event(f"[净化] 来源={source} 巨浪={layers}，预定下次抛竿前使用 104",
                            evt="rare.cleanse_queued", source=source, layers=layers)

    def _queue_rare_notification(self, source, layers, end):
        state = self._state
        uin = self._current_uin()
        images = self._rare_images.get(uin, {})
        if not self.forward_rare_catch_images or self.dry_run or not self.enabled:
            self._drop_window(uin)
            return
        if state.get("rare_effect_notified"):
            self._drop_window(uin)
            self._log_event(f"[出红] 来源={source} 巨浪={layers} 本轮已通知，跳过")
            return
        admins = self._global_admin_ids() | self._admin_qq_for(uin)
        admins = sorted(uid for uid in admins if uid.isdigit())
        if not admins:
            self._drop_window(uin)
            self._log_event(f"[出红] 来源={source} 巨浪={layers} 未配置管理员")
            return
        state["rare_effect_notified"] = True
        self._save_state(force=True)
        self._rare_images.pop(uin, None)
        rows = []
        for (ts, _, _), task in images.items():
            if ts <= end:
                rows.append(task)
            else:
                task.cancel()
        self._log_event(f"[出红] 来源={source} 巨浪={layers} 图片={len(rows)} 管理员={len(admins)}",
                        evt="rare.queued", source=source, layers=layers, images=len(rows))
        task = self._background(self._notify_rare_admins(uin, admins, rows, source))
        self._rare_tasks.add(task)
        task.add_done_callback(self._rare_tasks.discard)

    @staticmethod
    def _rare_time(event):
        try:
            return int(event.message_obj.time or 0)
        except (AttributeError, TypeError, ValueError, OverflowError):
            return 0

    def _capture_rare_effect_image(self, event):
        uin = self._current_uin()
        window = self._rare_images.get(uin)
        if window is None or self.dry_run or not self.forward_rare_catch_images:
            return
        if str(event.get_group_id()) != self.group_b or str(event.get_sender_id()) != self.game_bot:
            return
        ts = self._rare_time(event)
        if not ts or ts < int(self._state.get("rare_window_start") or 0):
            return
        parts = event.get_messages()
        targets = {str(c.qq) for c in parts if isinstance(c, At)}
        if targets and uin not in targets:
            return
        for i, part in enumerate(parts):
            if not isinstance(part, Image):
                continue
            key = (ts, i, self._image_identity(part))
            if key not in window and len(window) == 16:
                self._event("error", "单轮图片达到上限")
            if key not in window and len(window) < 16:
                window[key] = asyncio.create_task(self._read_rare_image(part, window))

    def _drop_window(self, uid):
        for task in self._rare_images.pop(uid, {}).values():
            task.cancel()

    def _prune_rare(self):
        now = time.time()
        for uid, window in list(self._rare_images.items()):
            if now - self._accounts.get(uid, {}).get("rare_window_start", 0) > 900:
                self._drop_window(uid)
        for uid, batches in list(self._rare_cache.items()):
            batches[:] = [b for b in batches if now - b["ts"] < 86400]
            if not batches:
                self._rare_cache.pop(uid, None)
        # Bound retained bytes across all accounts, oldest first.
        size = 0
        for uid, batch in sorted(((u,b) for u,bs in self._rare_cache.items() for b in bs),
                                 key=lambda pair: pair[1]["ts"], reverse=True):
            size += sum(map(len, batch["files"]))
            if size > 64*1024*1024:
                self._rare_cache[uid].remove(batch)

    async def _read_rare_image(self, part, window):
        async with self._rare_downloads:
            data = await self._image_bytes(part)
            used = sum(len(t.result() or b"") for t in window.values()
                       if t.done() and not t.cancelled() and t.exception() is None)
            if data and used + len(data) <= 16*1024*1024:
                return data
            return None

    async def _image_bytes(self, part):
        limit = 8*1024*1024
        for src in (part.path, part.file, part.url):
            if not src:
                continue
            try:
                if src.startswith("base64://"):
                    if len(src) <= 12*1024*1024:
                        data = base64.b64decode(src[9:], validate=True)
                        if len(data) <= limit:
                            return data
                    continue
                if src.startswith(("https://", "http://")):
                    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
                        async with session.get(src) as response:
                            response.raise_for_status()
                            buf = bytearray()
                            async for chunk in response.content.iter_chunked(65536):
                                buf.extend(chunk)
                                if len(buf) > limit:
                                    return None
                            return bytes(buf)
                path = Path(self._local_candidate(src))
                if path.is_file() and path.stat().st_size <= limit:
                    return await asyncio.to_thread(path.read_bytes)
            except (OSError, ValueError, aiohttp.ClientError, asyncio.TimeoutError):
                continue
        self._log_event("[出红] 图片读取失败")
        return None

    async def _notify_rare_admins(self, uin, admins, rows, source):
        # Keep only our own in-memory copies. Protocol media may be shared.
        async with self._rare_locks.setdefault(uin, asyncio.Lock()):
            files = [b for b in await asyncio.gather(*rows, return_exceptions=True)
                     if isinstance(b, bytes) and b]
            batch = dict(ts=time.time(), files=files, pending=set(admins))
            batches = self._rare_cache.setdefault(uin, [])
            batches.append(batch)
            del batches[:-3]
            self._prune_rare()
            content = [{"type": "text", "data": {"text": "出红啦出红啦"}}]
            for data in files:
                src = "base64://" + base64.b64encode(data).decode("ascii")
                content.append({"type": "image", "data": {"file": src}})
            for attempt in range(3):
                if not batch["pending"]:
                    break
                if attempt:
                    await asyncio.sleep(5 * attempt)
                hub = self.hubs.get(uin)
                for admin in sorted(batch["pending"]):
                    if self.dry_run or not self.enabled or not self.forward_rare_catch_images:
                        return
                    if admin not in self._global_admin_ids() | self._admin_qq_for(uin):
                        continue
                    try:
                        if hub and await hub.send_private_msg(admin, content, self_id=uin):
                            batch["pending"].remove(admin)
                            self._log_event(f"[出红] 来源={source} 管理员={admin} 图片={len(files)} 发送成功",
                                            evt="rare.sent", images=len(files))
                    except Exception as exc:
                        self._log_event(f"[出红] 私聊异常 {type(exc).__name__}")
            if batch["pending"] or len(files) != len(rows):
                self._event("error", "图片转发不完整", missing=len(rows)-len(files),
                            recipients=len(batch["pending"]))
                self._log_event("[出红] 图片或发送回执不全，暂留缓存")
            else:
                # All destinations acknowledged. Retire older successful batches.
                batch["complete"] = True
                batches[:] = [b for b in batches if b is batch or not b.get("complete")]
                self._event("run", "出红转发完成", images=len(files))

    def _rare_cleanse_blocks_cast(self) -> bool:
        state = self._state
        return bool(state.get("giant_wave_cleanse_pending") or state.get("giant_wave_cleanse_inflight"))

    async def _send_rare_effect_cleanse(self):
        state = self._state
        if state.get("giant_wave_cleanse_inflight"):
            if not self.auto_cleanse_giant_wave:
                state["giant_wave_cleanse_inflight"] = False
                self._save_state(force=True)
                self._log_event("[净化] 已手动关闭自动净化，解除 104 回执等待")
                return False
            since = state.get("giant_wave_cleanse_sent_ts", 0)
            if not since and not state.get("giant_wave_cleanse_wait_logged"):
                state["giant_wave_cleanse_wait_logged"] = True
                self._event("error", "104 发送状态待核对")
                self._log_event("[净化] 104 发送状态不明，暂停抛竿，请核对后手动关闭净化解除等待")
            if since and time.time() - since >= 20 and not state.get("giant_wave_cleanse_wait_logged"):
                state["giant_wave_cleanse_wait_logged"] = True
                self._save_state()
                self._fault("104 回执超时")
                self._log_event("[净化] 104 暂无回执，继续暂停抛竿")
            return True
        if not state.get("giant_wave_cleanse_pending"):
            return False
        if state.get("phase") == PHASE_WAIT_BITE:
            return True
        state["giant_wave_cleanse_pending"] = False
        if (not self.auto_cleanse_giant_wave or not self.item_use_enabled or self.dry_run
                or not self.enabled or not state.get("rare_effect_hot")
                or (state.get("rare_effect_layers") or 0) <= 3
                or state.get("giant_wave_cleanse_attempted")
                or not self._item_allowed("104")
                or not parser.item_held_count(state.get("items"), 104)):
            self._save_state()
            return False
        state.update(giant_wave_cleanse_attempted=True, giant_wave_cleanse_inflight=True,
                     giant_wave_cleanse_wait_logged=False, giant_wave_cleanse_sent_ts=0)
        try:
            sent = await self._send(self.group_a, "使用 104", with_at=True,
                                    reason="auto.giant_wave_cleanse")
        except asyncio.CancelledError:
            if not state.get("giant_wave_cleanse_sent_ts"):
                state.update(giant_wave_cleanse_inflight=False, giant_wave_cleanse_pending=True,
                             giant_wave_cleanse_attempted=False)
                self._save_state()
            raise
        except Exception as exc:
            self._log_event(f"[净化] 104 发送异常 {type(exc).__name__}")
            sent = False
        if not sent:
            state["giant_wave_cleanse_inflight"] = False
            self._save_state()
            self._log_event("[净化] 104 发送失败，本轮不重试")
        elif state.get("giant_wave_cleanse_inflight"):
            self._log_event("[净化] 已发送 104，等待游戏回执")
        return bool(state.get("giant_wave_cleanse_inflight"))

    def _rare_receipt(self, text, event=None):
        state = self._state
        if not state.get("giant_wave_cleanse_inflight"):
            return False
        sent_ts = state.get("giant_wave_cleanse_sent_ts") or 0
        if not sent_ts:
            return False
        ts = self._rare_time(event) if event else 0
        if event and (str(event.get_self_id()) != self._current_uin()
                      or str(event.get_group_id()) != self.group_a
                      or str(event.get_sender_id()) != self.game_bot
                      or (self._all_mentioned(event) and self._all_mentioned(event) != [self._current_uin()])):
            return False
        if (event and not ts) or (ts and (ts < int(sent_ts) or ts > time.time()+5)):
            return False
        missing = parser.parse_missing_item(text) == "罐装净潮" or parser.item_missing(text, "罐装净潮")
        failed = missing or parser.item_use_failed(text)
        if failed and not missing and "罐装净潮" not in text:
            return False
        if not failed and not re.search(r'使用(?:了|成功)?\s*[「『"]?罐装净潮', text):
            return False
        state["giant_wave_cleanse_inflight"] = False
        self._mark_usage("104", not failed)
        item = self._find_item("104")
        if ts and (missing or not failed):
            if ts < state.get("inventory_event_ts", 0):
                item = None
            else:
                state["inventory_event_ts"] = ts
        if missing and item:
            item["held"] = 0
        if not failed:
            if item:
                item["held"] = max(0, int(item.get("held") or 0) - 1)
            state["active_effects"] = [x for x in state.get("active_effects", []) if x != "巨浪"]
            state.setdefault("active_effect_layers", {}).pop("巨浪", None)
            state["rare_effect_layers"] = 0
        self._save_state(force=True)
        self._log_event("[净化] 104 被拒绝或缺货，本轮不重试" if failed else "[净化] 104 使用成功")
        return True
