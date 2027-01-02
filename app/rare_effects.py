"""按账号跟踪巨浪、净化回执和收竿后的图片。"""
from __future__ import annotations

import asyncio
import base64
import re
import json
import uuid
import zipfile
import time
from pathlib import Path

import aiohttp

from . import parser
from .components import At, Image
from .flow8.wave import WaveCheck
from .state import PHASE_WAIT_BITE


class RareEffectsMixin(WaveCheck):
    _delivery_dir = None

    def _delivery_file(self, batch):
        return self._delivery_dir / (batch["key"] + ".zip")

    def _forget_delivery(self, batch):
        if self._delivery_dir and batch.get("key"):
            try:
                self._delivery_file(batch).unlink(missing_ok=True)
            except OSError:
                self._event("error", "待发缓存清理失败")

    def _restore_deliveries(self, folder):
        # No automatic replay. The operator must explicitly request it after restart.
        self._delivery_dir = folder
        if not folder.exists() or folder.is_symlink():
            if folder.is_symlink():
                self._delivery_dir = None
            return
        now = time.time()
        size = 0
        for path in sorted(folder.glob("*.zip"), reverse=True):
            if path.is_symlink() or not re.fullmatch(r"[0-9]{16}-[a-f0-9]{32}", path.stem):
                continue
            try:
                if path.stat().st_size > 17*1024*1024:
                    raise ValueError
                with zipfile.ZipFile(path) as z:
                    if (z.getinfo("meta").file_size > 65536 or len(z.infolist()) > 17
                            or any(e.compress_type != zipfile.ZIP_STORED for e in z.infolist())):
                        raise ValueError
                    meta = json.loads(z.read("meta"))
                    uid, stamp, pending = meta["uid"], float(meta["ts"]), set(meta["pending"])
                    delivered = set(meta.get("delivered", []))
                    pending -= delivered
                    if not uid.isdigit() or not all(x.isdigit() for x in pending | delivered):
                        raise ValueError
                    entries = [e for e in z.infolist() if e.filename != "meta"]
                    used = sum(e.file_size for e in entries)
                    if used > 16*1024*1024:
                        raise ValueError
                    keep = (0 <= now-stamp < 86400 and pending and uid in self._accounts
                            and len(self._rare_cache.get(uid, ())) < 3 and size+used <= 64*1024*1024)
                    if keep:
                        files = [z.read(e) for e in entries]
                        batch = dict(key=path.stem, ts=stamp, files=files, pending=pending,
                                     missing=int(meta["missing"]), delivered=delivered)
                        self._rare_cache.setdefault(uid, []).insert(0, batch)
                        self._rare_locks.setdefault(uid, asyncio.Lock())
                        size += used
                if not keep:
                    path.unlink(missing_ok=True)
            except (OSError, ValueError, TypeError, AttributeError, KeyError, RuntimeError, zipfile.BadZipFile):
                from .logutil import logger
                logger.warning("[出红] 跳过无法读取的待发缓存")

    def _write_delivery(self, uid, batch):
        folder = self._delivery_dir
        if not folder or not any(b is batch for b in self._rare_cache.get(uid, ())):
            return
        if not batch["pending"]:
            self._forget_delivery(batch)
            return
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        if folder.is_symlink():
            raise OSError
        path = self._delivery_file(batch)
        tmp = path.with_suffix(".tmp")
        meta = dict(uid=uid, ts=batch["ts"], pending=sorted(batch["pending"]),
                    delivered=sorted(batch["delivered"]), missing=batch["missing"])
        try:
            with zipfile.ZipFile(tmp, "x") as z:
                z.writestr("meta", json.dumps(meta))
                for i, image in enumerate(batch["files"]):
                    z.writestr(str(i), image)
            if any(b is batch for b in self._rare_cache.get(uid, ())):
                tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)

    async def _persist_delivery(self, uid, batch):
        if self._delivery_dir:
            try:
                await asyncio.to_thread(self._write_delivery, uid, batch)
            except (OSError, ValueError, zipfile.BadZipFile):
                self._event("error", "待发缓存写入失败")

    def _rare_bag(self, names, counts, event=None, *, snapshot_ts=None):
        stamp = snapshot_ts if snapshot_ts is not None else self._rare_time(event)
        if not stamp or stamp < int(self._state.get("rare_window_start") or 0):
            return
        layers = counts.get("巨浪") if "巨浪" in names else 0
        check = getattr(self, "_wave_checks", {}).get(self._current_uin())
        if not check or not self._wave_current(check):
            self._wave_sample("背包", layers, stamp)
        if getattr(self, "plugins", None) and self.plugins.subs:
            self.plugins.emit("on_bag_update", self._current_uin())
            self.plugins.emit("on_effect_change", self._current_uin(), source="背包")

    def _rare_hot_expired(self, event):
        # Older protocol adapters still report this event. It has no bearing on waves.
        self._state["rare_effect_hot"] = False

    def _rare_cast(self, text, event):
        stamp = self._rare_time(event)
        if not stamp or stamp < int(self._state.get("last_reel_ts") or 0):
            return
        sent = self._state.get("last_cast_ts") or 0
        if stamp > time.time()+5 or (sent and stamp < int(sent)):
            return
        if sent and sent != self._state.get("measured_cast"):
            self._state["measured_cast"] = sent
            if getattr(self,"plugins",None) and "on_cast_success" in self.plugins.subs:
                self.plugins.emit("on_cast_success",self._current_uin(),cast_at=sent,layers=parser.giant_wave_layers(text) if "巨浪" in text else 0)
            self._event("run", "抛竿已确认", cycle=self._state.get("cycle", 0))
            self._receipt_delay(sent)
        self._state["fault_streak"] = 0
        layers = parser.giant_wave_layers(text) if "巨浪" in text else 0
        if type(layers) is int and 3 < layers <= 20:
            self._start_wave_check(layers, stamp)
        elif not sent or self._state.get("wave_checked_cast") != sent:
            self._wave_sample("抛竿", layers, stamp)
        if getattr(self, "plugins", None) and self.plugins.subs:
            self.plugins.emit("on_cast_notice", self._current_uin())
            self.plugins.emit("on_effect_change", self._current_uin(), source="抛竿")

    def _wave_sample(self, source, layers, stamp, *, check=None):
        state = self._state
        if (not stamp or stamp > time.time() + 5 or stamp <= state.get("wave_clear_ts", 0)
                or stamp < max(state.get("rare_cast_ts", 0), state.get("rare_bag_ts", 0))):
            return
        if type(layers) is not int or not 0 <= layers <= 20:
            # Unknown is not a zero. A later readable sample must not create a second alert.
            state["wave_unknown_ts"] = max(stamp, state.get("wave_unknown_ts", 0))
            state["giant_wave_cleanse_pending"] = False
            self._event("debug", "巨浪层数不明确")
            return
        key = "rare_cast_ts" if source == "抛竿" else "rare_bag_ts"
        previous = state.get("rare_effect_layers")
        latest = max(state.get("rare_cast_ts", 0), state.get("rare_bag_ts", 0))
        if stamp == latest and previous is not None and layers < previous:
            return
        if stamp < state.get("wave_unknown_ts", 0):
            return
        state.pop("wave_unknown_ts", None)
        state[key] = stamp
        state["rare_effect_layers"] = layers
        if layers <= 3:
            state["rare_effect_notified"] = False
            state["giant_wave_cleanse_pending"] = False
            if not state.get("giant_wave_cleanse_inflight"):
                state["giant_wave_cleanse_attempted"] = False
        else:
            if previous is None or layers > previous:
                state["rare_effect_notified"] = False
                if not state.get("giant_wave_cleanse_inflight"):
                    state["giant_wave_cleanse_attempted"] = False
            self._queue_rare_cleanse(source, layers)
            if not state.get("rare_effect_notified"):
                self._queue_rare_notification(source, layers, stamp, check=check)
        if source == "抛竿":
            self._drop_window(self._current_uin())
        if previous != layers:
            self._log_event(f"[巨浪] {source} {previous} → {layers}", evt="wave.change",
                            layers=layers, source=source)
        self._save_state()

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

    def _queue_rare_notification(self, source, layers, end, *, check=None):
        state = self._state
        uin = self._current_uin()
        if check:
            end = check["end"]
        if not self.forward_rare_catch_images or self.dry_run or not self.enabled:
            if not check:
                self._drop_window(uin)
            return
        if state.get("rare_effect_notified"):
            if not check:
                self._drop_window(uin)
            self._log_event(f"[出红] 来源={source} 巨浪={layers} 本轮已通知，跳过")
            return
        admins = self._global_admin_ids() | self._admin_qq_for(uin)
        admins = sorted(uid for uid in admins if uid.isdigit())
        if not admins:
            if not check:
                self._drop_window(uin)
            self._log_event(f"[出红] 来源={source} 巨浪={layers} 未配置管理员")
            return
        state["rare_effect_notified"] = True
        self._save_state(force=True)
        images = check.pop("window") if check else self._rare_images.pop(uin, {})
        if check:
            check["window"] = {}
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
            for b in batches:
                if now - b["ts"] >= 86400:
                    self._forget_delivery(b)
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
                self._forget_delivery(batch)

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

    async def _notify_rare_admins(self, uin, admins, rows, source, retry=None):
        # Persist only unconfirmed batches. Never remove protocol-owned files.
        async with self._rare_locks.setdefault(uin, asyncio.Lock()):
            self._prune_rare()
            batches = self._rare_cache.setdefault(uin, [])
            if retry is not None:
                if not any(b is retry for b in batches) or not retry["pending"]:
                    return
                batch = retry
                files = batch["files"]
            else:
                files = [b for b in await asyncio.gather(*rows, return_exceptions=True)
                         if isinstance(b, bytes) and b]
                batches = self._rare_cache.setdefault(uin, [])
                batch = dict(ts=time.time(), files=files, pending=set(admins), missing=len(rows)-len(files))
                batch.update(key=f"{int(batch['ts']*1e6):016d}-{uuid.uuid4().hex}", delivered=set())
                batches.append(batch)
                for old in batches[:-3]:
                    self._forget_delivery(old)
                del batches[:-3]
                self._prune_rare()
                await self._persist_delivery(uin, batch)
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
                            batch["delivered"].add(admin)
                            await self._persist_delivery(uin, batch)
                            self._log_event(f"[出红] 来源={source} 管理员={admin} 图片={len(files)} 发送成功",
                                            evt="rare.sent", images=len(files))
                    except Exception as exc:
                        self._log_event(f"[出红] 私聊异常 {type(exc).__name__}")
            if batch["pending"] or batch["missing"]:
                self._event("error", "图片转发不完整", missing=batch["missing"],
                            recipients=len(batch["pending"]))
                self._log_event("[出红] 图片或发送回执不全，暂留缓存")
            else:
                # All destinations acknowledged. Retire older successful batches.
                batch["complete"] = True
                newest = next((b for b in reversed(batches) if b.get("complete")), None)
                batches[:] = [b for b in batches if b is newest or not b.get("complete")]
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
                or not self.enabled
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
            # A manually used 104 also clears all layers. Require an explicit owner.
            stamp = self._rare_time(event)
            if (not event or not stamp or stamp <= state.get("wave_clear_ts", 0)
                    or stamp < max(state.get("rare_cast_ts", 0), state.get("rare_bag_ts", 0))
                    or stamp > time.time()+5 or str(event.get_self_id()) != self._current_uin()
                    or self._all_mentioned(event) != [self._current_uin()]
                    or str(event.get_group_id()) != self.group_a
                    or str(event.get_sender_id()) != self.game_bot
                    or parser.item_use_failed(text)
                    or not re.search(r'使用(?:了|成功)\s*[「『"]?罐装净潮', text)):
                return False
        sent_ts = state.get("giant_wave_cleanse_sent_ts") or 0
        if state.get("giant_wave_cleanse_inflight") and not sent_ts:
            return False
        ts = self._rare_time(event) if event else 0
        if event and (str(event.get_self_id()) != self._current_uin()
                      or str(event.get_group_id()) != self.group_a
                      or str(event.get_sender_id()) != self.game_bot
                      or (self._all_mentioned(event) and self._all_mentioned(event) != [self._current_uin()])):
            return False
        if (event and not ts) or (ts and (ts < int(sent_ts) or ts <= state.get("wave_clear_ts", 0) or ts > time.time()+5)):
            return False
        missing = parser.parse_missing_item(text) == "罐装净潮" or parser.item_missing(text, "罐装净潮")
        failed = missing or parser.item_use_failed(text)
        if failed and not missing and "罐装净潮" not in text:
            return False
        if not failed and not re.search(r'(?:成功使用了?|使用了|使用成功)\s*[「『"]?罐装净潮', text):
            return False
        state["giant_wave_cleanse_inflight"] = False
        if sent_ts and state.get("wave_clear_ts", 0) < sent_ts:
            self._receipt_delay(sent_ts)
        state["giant_wave_cleanse_sent_ts"] = 0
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
            state["active_effects"] = [x for x in state.get("active_effects", []) if x not in ("巨浪", "锈蚀")]
            self._item_uses_table().pop("85", None)
            state.setdefault("active_effect_layers", {}).pop("巨浪", None)
            state.update(rare_effect_layers=0, rare_effect_notified=False,
                         giant_wave_cleanse_pending=False, giant_wave_cleanse_attempted=False,
                         wave_clear_ts=ts or int(time.time()))
        self._save_state(force=True)
        self._log_event("[净化] 104 被拒绝或缺货，本轮不重试" if failed else "[净化] 104 使用成功")
        return True
