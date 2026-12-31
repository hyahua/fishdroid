"""图片回执域：记录页/背包页解析与 OCR 样本留存。

自 fishing.py 拆出（2026-11-01 总分重构）。
"""

from __future__ import annotations

import asyncio
import re
import shutil
import time

from datetime import datetime
from pathlib import Path

from . import item_catalog, ocr, parser, snapshots
from .components import Image, download_image_by_url
from .config import PLUGIN_NAME
from .logutil import logger
from .state import DATA_ROOT, PHASE_COOLDOWN, PHASE_WAIT_BITE

class RecordsMixin:


    def _record_ocr(self, img_path: str, text: str, items: list | None = None) -> None:
        """保存一次 OCR 记录（原图 + 识别文本），只保留最近 N 条。"""
        import shutil as _shutil

        keep = max(1, int(self._get("ocr_history_keep", 10)))
        folder = DATA_ROOT / "exports" / "ocr"
        folder.mkdir(parents=True, exist_ok=True)

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        n = 0
        while (folder / f"ocr_{stamp}.jpg").exists():
            n += 1
            stamp = f"{datetime.now():%Y%m%d_%H%M%S}_{n}"

        try:
            _shutil.copyfile(img_path, folder / f"ocr_{stamp}.jpg")
        except Exception as e:  # noqa: BLE001
            self._log_event(f"[OCR] 保存图片失败：{type(e).__name__}: {e}")

        parsed = "、".join(f"{i.get('name')}({i.get('id')})" for i in (items or []))
        body = (
            f"# {datetime.now():%Y-%m-%d %H:%M:%S}\n"
            f"# 解析到 {len(items or [])} 件：{parsed or '无'}\n"
            f"# {'=' * 40}\n{text or ''}\n"
        )
        try:
            (folder / f"ocr_{stamp}.txt").write_text(body, encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass

        # 清理：按时间倒序保留最近 keep 组（每组 .jpg + .txt）
        groups: list[str] = []
        for p in sorted(folder.glob("ocr_*"), key=lambda x: x.stat().st_mtime, reverse=True):
            if p.stem not in groups:
                groups.append(p.stem)
        for stem in groups[keep:]:
            for p in folder.glob(f"{stem}.*"):
                try:
                    p.unlink()
                except Exception:  # noqa: BLE001
                    pass

        self._log_event(f"[OCR] 记录已保存：ocr_{stamp}.jpg/.txt（保留最近 {keep} 条）")



    @staticmethod
    def _local_candidate(value: str) -> str:
        """把 c:%5CUsers%5C... / file:///C:/... 这类值还原成本地路径。"""
        if not value:
            return ""
        raw = str(value).strip()
        if raw.lower().startswith("file://"):
            raw = raw[7:]
            if raw.startswith("/") and re.match(r"^/[A-Za-z]:", raw):
                raw = raw[1:]
        from urllib.parse import unquote

        raw = unquote(raw)
        raw = raw.replace("/", "\\") if re.match(r"^[A-Za-z]:", raw) else raw
        return raw



    def _classify_reply(self, text: str, boxes=None) -> tuple[str, list[dict], dict]:
        """auto 模式：按 OCR 内容识别回执类型（背包页 / 记录页 / 都不是）。

        背包解析结果会按图鉴校验——图鉴外的“道具”是 OCR 噪声（如 @昵称被当成 ID）。
        """
        from . import item_catalog as _cat

        bag_try = parser.parse_bag(boxes) if boxes else parser.parse_bag(text)
        bag_try = [i for i in (bag_try or []) if _cat.get(i.get("id"))]
        rec_try = parser.parse_record(text)
        if bag_try:
            return "bag", bag_try, {}
        if rec_try.get("stamina") is not None or rec_try.get("karma") is not None:
            return "record", [], rec_try
        return "none", [], {}



    def _apply_bag_cds(self, cds: dict) -> None:
        """用背包芯片的剩余 CD 校准排期（游戏真实 CD 与配置估算不同步的矫正源）。

        丰收 写 harvest_ready_until（轮转排期依据），全部变体记 cd_ready 字典；
        编织写 weave_ready_until = 三者最大值，并只在 rest 阶段重排下一次编织。
        与现值偏差 <20s 不写（防 OCR 抖动回退排期）。"""
        if not cds:
            return
        ticket = self._state.get("item_cast_pending")
        if ticket and ticket.get("instant") and (
                (ticket["kind"] == "rotate" and "丰收" in cds)
                or (ticket["kind"] == "weave" and "双生" in cds)):
            ticket["calibrated"] = True
        ready_map = self._state.setdefault("cd_ready", {})
        now = time.time()
        changed = []
        for variant, secs in cds.items():
            if secs <= 0:
                ready = 0.0  # 「就绪」：显式清掉旧 CD
            else:
                ready = now + secs + 2   # +2s 缓冲
            if variant == "丰收":
                old = float(self._state.get("harvest_ready_until") or 0)
            else:
                old = float(ready_map.get(variant) or 0)
            if ready > 0 and old and abs(ready - old) < 20:
                continue
            ready_map[variant] = ready
            if variant == "丰收":
                self._state["harvest_ready_until"] = ready
            changed.append(f"{variant} {int(secs)}s")
        if not changed:
            return

        if self.fishing_mode() == "weave":
            # 编织指令要三个技能都可用，取最大值；双生通常最大
            values = [
                float(ready_map.get(k) or 0)
                for k in cds
                if k in ("丰收", "编织", "双生")
            ]
            self._state["weave_ready_until"] = max(values or [0.0])
            if "双生" in cds:
                self._state["weave_fallback_cd"] = 0
            if self.weave_phase() == "rest":
                target = self._weave_ready_at(now)
                self._state["next_weave_at"] = target
                self._state["next_cast_at"] = target
                self._save_state()
            elif self.weave_phase() == "weave":
                target = max(
                    float(self._state.get("next_cast_at") or 0),
                    float(self._state.get("weave_ready_until") or 0),
                )
                self._state["next_cast_at"] = target
                self._state["next_weave_at"] = max(
                    float(self._state.get("next_weave_at") or 0),
                    float(self._state.get("weave_ready_until") or 0),
                )
                self._save_state()
        elif self.fishing_mode() == "rotate" or (
            self.fishing_mode() == "starhole" and self.starhole_phase() == "rotate"
        ):
            self._state["next_cast_at"] = float(
                self._state.get("harvest_ready_until") or 0
            )
            self._save_state()
        self._log_event("[CD校准] 背包芯片：" + "，".join(changed))

    @staticmethod
    def _accept_counts(state, stamp):
        counts = state.pop("record_counts", None)
        for i, key in enumerate(("casts_since_refresh","rotate_harvests_since_record"), 1):
            old = int(state.get(key) or 0)
            used = counts[i] if counts and counts[0] == stamp else old
            state[key] = max(0, old - used)

    @staticmethod
    def _image_seconds(value):
        # Protocols and imported snapshots may use milliseconds or microseconds.
        stamp = float(value or 0)
        for _ in range(3):
            if stamp < 10**11:
                break
            stamp /= 1000
        return stamp

    def _record_rejection(self, event, stamp, requested, received):
        uid = str(self._current_uin())
        if event is not None:
            from .components import At
            mentions = set(self._all_mentioned(event))
            local = set(self._all_uins())
            direct = {str(c.qq).strip() for c in event.get_messages()
                      if isinstance(c, At) and not getattr(c, "synthetic", False)}
            # A CQ/markdown representation can duplicate a real mention or
            # include the bot and short placeholders. Keep other players distinct.
            if mentions and uid not in mentions:
                return "wrong_owner"
            if (mentions & local) - {uid}:
                return "multiple_accounts"
            if uid in direct:
                others = direct - {uid, str(self.game_bot), "all", ""}
                if any(not x.isdigit() or len(x) >= 5 for x in others):
                    return "multiple_targets"
            elif mentions - {uid}:
                return "ambiguous_target"
        if requested != float(self._state.get("record_ask_ts") or 0):
            return "superseded"
        if stamp > received + 5:
            return "future_time"
        if requested and stamp + 1 < requested:
            return "before_request"
        previous = self._image_seconds(self._state.get("accepted_record_ts"))
        if previous <= received + 5 and stamp <= previous:
            return "duplicate"
        return ""

    async def _collect_bag_page(self, page, rows, event, stamp, dropped):
        """只拼接本账号一次主动查询的连续页。收齐之前不发布库存、不执行道具决策。"""
        uid = self._current_uin()
        scans = self.__dict__.setdefault("_bag_scans", {})
        scan = scans.get(uid)
        state = self._state
        size = parser.BAG_PAGE_SIZE
        now = time.time()
        if not scan:
            # 后到的协议副本不能把刚合并的背包覆盖为一页。
            if page["partial"] and ((state.get("bag_page") or {}).get("merged")
                                    or state.get("bag_asked_ts")):
                return None
            return rows, page

        def stop(reason):
            scans.pop(uid, None)
            if self._expect == "bag":
                self._expect = None
            self._log_event("[背包] "+reason+"，保留上次库存")
            return None

        number = scan["number"]
        if (scan["asked"] != state.get("bag_asked_ts") or now - scan["asked"] > 300
                or now - scan["start"] > 600 or scan["group"] != self.group_a
                or scan["bot"] != self.game_bot or scan["cycle"] != state.get("cycle")
                or max(state.get("potion_receipt_ts") or 0, state.get("last_item_use_ts") or 0,
                       state.get("last_discard_ts") or 0) > scan["start"]):
            return stop("查询期间账号状态已改变")
        total = page["total"] or scan.get("total")
        spans = page["ranges"]
        if (event and (str(event.get_sender_id()) != self.game_bot
                       or str(event.get_group_id()) != self.group_a
                       or self._all_mentioned(event) not in ([], [uid]))):
            self._expect = "bag"
            return None
        if number == 1 and not total and spans and all(v[1] == 1 for v in spans.values()):
            if any(end < count for count, start, end in spans.values()):
                total = (sum(v[0] for v in spans.values())+size-1)//size
        if number == 1 and (not total or total == 1) and page["current"] in (None, 1):
            scans.pop(uid, None)
            if page["used"] is not None and (page["used"] > size or page["used"] != len(rows)):
                return stop("库存行数与背包已占格数不符")
            return rows, page
        if (not event or self._all_mentioned(event) != [uid] or not stamp
                or stamp > now+5 or stamp+1 < scan["asked"]):
            self._expect = "bag"
            return None
        current = page["current"]
        if current is None:
            # 页码读漏时，分栏范围须接上上一页，或上页恰好结束、本页从新分栏开始。
            prev = scan["spans"]
            if number == 1 and all(v[1] == 1 for v in spans.values()):
                current = 1
            elif any(k in prev and v[1] == prev[k][2]+1 for k, v in spans.items()):
                current = number
            elif (prev and spans and all(n == end for n, _, end in prev.values())
                  and all(k not in prev and v[1] == 1 for k,v in spans.items())
                  and len(scan["rows"])+len(rows) == scan.get("used")):
                current = number
        if current != number:
            self._expect = "bag"
            self._log_event(f"[背包] 忽略非预期页，继续等第 {number} 页")
            return None
        max_pages = (len(item_catalog.CATALOG) + size - 1) // size
        if not total or not 1 <= number <= total <= max_pages:
            return stop("页码异常")
        if scan.get("total") and scan["total"] != total and not scan.get("estimated"):
            return stop("总页数发生变化")
        if page["used"] is not None:
            used = page["used"]
            if (used+size-1)//size != total or scan.get("used", used) != used:
                return stop("背包种类数与页数不符")
            scan.update(used=used, capacity=page["capacity"])
        for section, (count, start, end) in spans.items():
            prior = scan["spans"].get(section, [count, 1, 0])
            if not (prior[0] == count and prior[2]+1 == start <= end <= count):
                return stop("分栏数量或展示范围不连续")
            scan["spans"][section] = [count, 1, end]
        if not page["total"] and scan.get("estimated", True):
            scan["estimated"] = True
            total = max(total, (sum(v[0] for v in scan["spans"].values())+size-1)//size)
        elif page["total"]:
            scan["estimated"] = False
        if (total > max_pages or not rows or len(rows) > size or
                len({r["id"] for r in scan["rows"]+rows}) != len(scan["rows"])+len(rows)):
            return stop("页内数量异常或出现重复道具")
        scan["rows"].extend(rows)
        scan["incomplete"] = (scan.get("incomplete", False) or bool(dropped)
                              or (number < total and len(rows) != size))
        if number < total and self.bag_auto_page:
            if (state.get("phase") == PHASE_WAIT_BITE or self._shade_hold_active()
                    or getattr(getattr(self, "cloud_updater", None), "draining", False)):
                return stop("暂停翻页")
            command = f"背包{number+1}"
            sent = time.time()
            if await self._send(self.group_a, command, with_at=True, reason="query.bag.page"):
                scan.update(asked=sent, number=number+1, total=total)
                state["bag_asked_ts"] = sent
                self._expect = "bag"
                self._save_state()
                self._log_event(f"[背包] 已读第 {number}/{total} 页，继续查询{command}")
                return None
            if self.bag_auto_page:
                return stop(command+" 发送失败")
            # 翻页排队期间关闭开关时，仍然提交已经验证的页面。

        scans.pop(uid, None)
        rows = scan["rows"]
        ranges = scan["spans"]
        # 只读前几页时，已见分类的合计是下界，不能当作整个背包的种类数。
        limited = number < total
        count = scan.get("used")
        if not limited and count is None:
            count = sum(v[0] for v in ranges.values())
        partial = (limited or scan["incomplete"] or count != len(rows)
                   or any(row.get("held") is None for row in rows)
                   or any(n != end or n != sum(r["section"] == k for r in rows)
                          for k,(n,_,end) in ranges.items()))
        if limited:
            page["paging_disabled"] = True
            if scan.get("estimated"):
                total = None
        page.update(merged=number > 1, current=number, total=total, ranges=ranges, partial=partial,
                    used=count or None, capacity=scan.get("capacity"), recognized=len(rows),
                    started=scan["start"])
        return rows, page

    async def _handle_image(self, comp: Image, expect: str | None = None,
                            event=None) -> None:
        started_image = time.monotonic()
        received = time.time()
        snapshot_ts = self._image_seconds(self._rare_time(event)) or received
        record_request_ts = float(self._state.get("record_ask_ts") or 0)
        candidates = [comp.url, comp.file, comp.path]
        img_path = ""
        last_error = ""

        for raw in candidates:
            if not isinstance(raw, str) or not raw.strip():
                continue
            if raw.startswith("http://") or raw.startswith("https://"):
                try:
                    folder = DATA_ROOT / "images"
                    folder.mkdir(parents=True, exist_ok=True)
                    target = str(folder / f"{self._current_uin()}_{time.time_ns()}.jpg")
                    await download_image_by_url(raw, path=target)
                    img_path = target
                    break
                except Exception as e:
                    last_error = f"下载失败 {type(e).__name__}: {e}"
                    continue

            local = self._local_candidate(raw)
            if local and Path(local).is_file():
                img_path = local
                break
            last_error = f"本地路径不存在: {local or raw}"

        if not img_path:
            logger.error(f"[{PLUGIN_NAME}] uin={self._current_uin()} 图片获取失败: {last_error}")
            self._log_event(f"[图片] 获取失败: {last_error or '无可用地址'}")
            return

        downloaded = time.monotonic()
        await ocr.ensure_available(
            (str(self._get("ocr_pip_index", "") or "").strip() or None),
            bool(self._get("auto_install_ocr", True)),
        )
        try:
            if bool(self._get("cloud_mode", False)):
                from .cloud_guard import available_mb

                free_mb = available_mb()
                limit = max(32, int(self._get("cloud_min_free_mb", 120) or 120))
                if free_mb < limit and not ocr.memory_gate.get():
                    self._log_event(
                        f"[云内存] 可用 {free_mb}MB < {limit}MB，暂停本轮图片识别",
                        evt="cloud.memory_low",
                        free_mb=free_mb,
                        limit_mb=limit,
                    )
                    return
        except Exception:  # noqa: BLE001
            pass
        text, boxes = await ocr.recognize(img_path)
        self._log_event("[识别] 图片耗时", evt="ocr.timing", kind=expect or "auto",
                        download_ms=round((downloaded-started_image)*1000),
                        process_ms=round((time.monotonic()-downloaded)*1000),
                        cause=str(self._state.get("refresh_reason") or "other")[:32],
                        **getattr(ocr.memory_gate.get(), "timing", {}))
        if not text:
            self._log_event(f"[图片] OCR 无结果（{ocr.last_error() or '空文本'}）")
            return

        if expect == "auto":
            kind, bag_items, rec = self._classify_reply(text, boxes)
            if kind == "bag":
                expect = "bag"
                self._log_event("[图片] 内容识别：背包页")
            elif kind == "record":
                expect = "record"
                self._log_event("[图片] 内容识别：记录页")
            else:
                self._log_event(
                    "[图片] 内容识别失败（背包/记录都不匹配），文本前 120 字："
                    + re.sub(r"\s+", " ", text)[:120]
                )
                self._record_ocr(img_path, text, [])
                return

        if expect == "bag" or (expect is None and re.search(r"ID\s*\d+", text)):
            # 多账号串号防御：背包图若明确 @ 了另一个自有账号，说明这张图
            # 不是当前上下文要的，别把它的道具写进本号。
            if event is not None:
                others = [
                    u for u in self._all_mentioned(event)
                    if u != str(self._UIN.get() or "") and u in set(self._all_uins())
                ]
                if others:
                    self._log_event(
                        f"[背包] 消息 @ 了其他自有账号 {others}（疑似串号），丢弃不入库"
                    )
                    if self._state.get("refresh_stage") == "bag":
                        self._abort_refresh_chain("背包 @ 其他自有账号", self._state)
                    return
            items = parser.parse_bag(boxes) if boxes else parser.parse_bag(text)
            from . import item_catalog as _cat

            valid = [i for i in (items or []) if _cat.get(i.get("id"))]
            dropped = len(items or []) - len(valid)
            if dropped:
                unknown = [str(r.get("id")) for r in items if not _cat.get(r.get("id"))]
                self._log_event(f"[背包] 未收录 ID {','.join(unknown[:10])}，跳过操作，请核对图鉴")
                for iid in set(unknown):
                    if not iid.isdigit():
                        continue
                    seen = self._state.setdefault("unknown_item_warnings", {})
                    if time.time() - seen.get(iid, 0) >= 86400:
                        seen[iid] = time.time()
                        self._event("error", "图鉴未收录，已禁止操作", item=int(iid))
            items = valid
            if not items:
                preview = re.sub(r"\s+", " ", text)[:160]
                self._log_event(f"[背包] OCR 未解析到有效道具，文本前 160 字：{preview}")
                # expect=bag 的图片也可能是错路由/OCR 失败：不能把旧快照清空并
                # 标成“新鲜”，否则 120s 内所有道具决策都会用空背包。
                looks_like_bag = bool(
                    re.search(r"背包|消耗品|鱼饵|护符|材料|代币|货币", text)
                )
                if not looks_like_bag:
                    self._record_ocr(img_path, text, items)
                    if self._state.get("refresh_stage") == "bag":
                        self._log_event(
                            "[刷新链] 背包回执不可用，稍后重试",
                            evt="refresh.bag_retry",
                            uin=str(self._UIN.get() or "-"),
                        )
                    return
                self._record_ocr(img_path, text, items)
            elif bool(self._get("debug_save_bag", False)):
                self._record_ocr(img_path, text, items)
            # 旧图 OCR 可能晚于新背包或 104 回执完成，不能把已扣库存覆盖回去。
            bag_ts = self._image_seconds(self._rare_time(event)) if event else 0
            # 消息时间精度为秒。同秒的背包无法证明拍摄于用药后。
            if bag_ts and bag_ts + 1 < float(self._state.get("bag_asked_ts") or 0):
                self._log_event("[背包] 忽略请求前的旧图")
                return
            if bag_ts and bag_ts <= self._state.get("potion_receipt_ts", 0):
                self._log_event("[背包] 忽略体力药确认前或同秒的库存快照")
                return
            if bag_ts and bag_ts < self._state.get("inventory_event_ts", 0):
                self._log_event("[背包] 忽略迟到的旧库存快照")
                return
            batch = await self._collect_bag_page(parser.bag_page(text, boxes), items, event, bag_ts, dropped)
            if batch is None:
                return
            items, page = batch
            if self._expect == "bag":
                self._expect = None
            if bag_ts:
                self._state["inventory_event_ts"] = bag_ts
            self._items = items
            self._state["items"] = items
            self._state["bag_page"] = page
            if page.get("paging_disabled"):
                self._log_event(f"[背包] 已关闭自动翻页，已读取 {page['current']} 页，只处理已识别的库存")
            elif page.get("merged"):
                self._log_event(f"[背包] 合并 {page['total']} 页，识别 {len(items)}/{page['used'] or '?'} 种"
                                + ("，未完整核对，暂停丢弃" if page["partial"] else ""))
            elif page["partial"]:
                self._log_event(f"[背包] 第 {page['current'] or '?'}/{page['total'] or '?'} 页，只核对本页可见库存")
            self._state["last_bag_ts"] = time.time()
            self._state["bag_retry_at"] = 0
            shop = getattr(self,"_shop",None)
            if shop and boxes and event and expect == "bag":
                try:
                    if page.get("merged"):
                        shop.remember_bag(event, boxes, merged=(items, page))
                    else:
                        shop.remember_bag(event, boxes)
                except Exception as exc:
                    self._log_event("[商店] 未复用背包 "+type(exc).__name__)
            try:
                self._sync_bait_counts(items)
            except Exception as e:  # noqa: BLE001
                self._log_event(f"[饵] 数量表同步失败: {type(e).__name__}: {e}")
            # 背包已经是最新快照：本轮“空仓后再查背包”已完成。
            # 不置这个标记的话，下一竿背包过期又回到“先查记录”分支，
            # 表现为饵空期间反复打印/反复刷新。
            if self._state.get("bait_empty"):
                self._state["bait_bag_checked"] = True
                self._state["bait_try_ts"] = 0
                self._save_state()
            if self._state.get("harvest_bag_pending"):
                # 丰收后的背包回执到了：清除待办，下面的 _decide 会用最新快照
                self._state["harvest_bag_pending"] = False
                self._state["harvest_bag_ts"] = time.time()
            # 「生效中」的条目没有 ID，parse_bag 抓不到，单独认一下名字
            effect_text = ""
            try:
                effect_text = parser.bag_effect_text(text, boxes)
                active, counts, complete = parser.active_snapshot(effect_text, boxes, items)
                active_found = parser.has_active_section(effect_text)
                active_layers = parser.active_effect_layers(effect_text)
            except Exception:  # noqa: BLE001
                active, active_found, active_layers, counts, complete = [], False, {}, {}, False
            self._state["discard_bag_verified"] = bool(
                complete and not dropped and not (page.get("merged") and page["partial"])
                and bag_ts and 0 <= time.time() - bag_ts <= 600
                and event and str(event.get_sender_id()) == self.game_bot
                and str(event.get_group_id()) == self.group_a
                and self._all_mentioned(event) in ([], [self._current_uin()])
            )
            if not complete:
                self._log_event("[背包] 生效区缺失或数量不匹配，跳过本次自动丢弃")
                active = list(dict.fromkeys(active + [n for n in self._state.get("active_effects", [])
                                                       if isinstance(n, str)]))
            for row in items:
                if row.get("stock_conflict"):
                    self._log_event(f"[背包] ID{row['id']} 持有数与上限冲突，库存按未知处理")
                raw = row.get("ocr_name")
                if raw and raw != row.get("name"):
                    self._log_event(f"[图鉴] ID{row['id']} 识别为 {raw[:24]}，图鉴为 {row['name']}，不自动丢弃")
            self._sync_effect_counts(active, counts, complete)
            active = self._state["active_effects"]
            if active_found and (complete or "巨浪" in active_layers):
                self._state["active_effect_layers"] = active_layers
                # 传入原始效果段，排除 OCR 中出现的「手感火热已结束」。
                if parser.hot_effect_ended(parser.split_active_section(effect_text)):
                    active = [name for name in active if name != "手感火热"]
                self._rare_bag(active, active_layers, snapshot_ts=snapshot_ts)
            # 「生效中」是权威快照：没有免消耗效果就清掉所有免消耗药残留次数，
            # 不能只清当前件，否则旧件会一直显示“还有 N 次效果”并被决策跳过。
            try:
                self._reconcile_free_cast_uses(active, authoritative=complete)
            except Exception as e:  # noqa: BLE001
                self._log_event(f"[道具] 免消耗次数清理失败: {type(e).__name__}: {e}")
            # 背包「生效中」/文本里出现免体力道具时，补回具体 ID，
            # 避免重启后只有 free_cast=True 但没有当前件。
            self._bind_active_free_cast(effect_text)
            self._save_state()
            snapshots.save_snapshot(self, "bag", img_path, text, items)
            names = ", ".join(f"{i['name']}({i['id']})" for i in items)
            self._log_event(f"[背包] 解析到 {len(items)} 件: {names}")
            self._log_active_effects()
            # 背包右上角芯片带真实剩余 CD（丰收/编织/双生），自动校准排期
            try:
                self._apply_bag_cds(parser.parse_bag_cds(boxes))
            except Exception as e:
                self._log_event(f"[CD校准] 背包芯片解析失败: {type(e).__name__}: {e}")

            # 先完成补药和排期。丢弃交给空闲 tick，避免等待确认阻塞同批用药。
            self._state["discard_check_ts"] = 0

            # 背包里直接画着「饵仓1·空」也只作为库存展示；补饵必须等
            # 当前账号收到游戏「饵仓…用完」@ 提示，避免本地误判触发刷新链。
            baits = [i for i in items if i.get("section") == "鱼饵" and (i.get("held") or 0) > 0]
            if baits:
                self._log_event(
                    "[饵] 鱼饵栏: " + ", ".join(f"{b['id']} {b['name']}({b['held']})" for b in baits)
                )

            # 刷新链：记录已刷新，这里强制用最新背包做道具决策
            if self._state.get("refresh_stage") == "bag":
                refresh_reason = str(self._state.get("refresh_reason") or "")
                self._state["refresh_stage"] = None
                self._state["refresh_reason"] = ""
                self._state["refresh_attempts"] = 0
                self._save_state(force=True)
                rec = {
                    "stamina": self._state.get("stamina"),
                    "stamina_max": self._state.get("stamina_max"),
                    "karma": self._state.get("karma"),
                    "spirit": self._state.get("spirit"),
                }
                cycle = (self._state.get("last_cast_ts"), self._state.get("last_shortage_ts"))
                used = await self._decide(rec, allow_refresh=False, skip_bait=True)
                if (self._state.get("phase") == PHASE_WAIT_BITE or cycle !=
                        (self._state.get("last_cast_ts"), self._state.get("last_shortage_ts"))):
                    self._log_event("[刷新链] 已换竿或出现新体力不足，保留当前排期")
                    return
                if refresh_reason == "item_counter":
                    self._state["free_cast_force"] = False
                    self._state["free_cast_exhausted_ts"] = 0.0
                shortage_chain = refresh_reason in ("shortage", "starhole_items")
                # 背包可能已确认尚有免消耗次数，无须再吃第二件。
                free = bool(self._active_free_cast_id()) if shortage_chain else False
                ready = bool(used or free)
                if shortage_chain and self.effective_mode() == "invert" and not free:
                    available = self._estimated_stamina()
                    if available is not None:
                        rec["stamina"] = int(available)
                        if available < self._cast_cost():
                            ready = False
                            # 旧背包还有药，新背包已耗尽，按星孔原规则切换。
                            if (refresh_reason == "starhole_items" and not used and items
                                    and parser.whole_section(page, "消耗品", items)
                                    and self.fishing_mode() == "starhole" and self.enabled
                                    and not self.dry_run and not self._has_usable_stamina_items()):
                                await self.starhole_to_rotate()
                                return
                # 道具/记录维护完就继续抛竿，直到游戏明确提示体力不足；
                # 只有体力不足链且没用到体力道具时，才按真实体力等恢复。
                self._schedule_next_cast(
                    rec,
                    cast_now=(ready or not shortage_chain),
                    respect_stamina=(shortage_chain and not ready),
                )
                self._log_event(
                    "[刷新链] 背包已刷新，道具决策完成",
                    evt="refresh.done",
                    uin=str(self._UIN.get() or "-"),
                    used=bool(used),
                )
                # 体力不足链完成且记录/背包快照都已落盘后清理缓存。
                # 本地缓存只清 data/images/logs/exports；QQ 媒体缓存只清旧图片/
                # 表情/视频/语音/日志，不碰 nt_msg.db、登录态和配置。
                if shortage_chain:
                    try:
                        refresh_ts = float(self._state.get("refresh_ts") or 0)
                        last_rec = float(self._state.get("last_record_ts") or 0)
                        last_bag = float(self._state.get("last_bag_ts") or 0)
                        snapshots_ready = bool(
                            refresh_ts and last_rec >= refresh_ts and last_bag >= refresh_ts
                        )
                        if snapshots_ready:
                            uin = str(self._UIN.get() or "")
                            from . import retention

                            if (
                                bool(self._get("local_cleanup_enable", True))
                                and bool(self._get("auto_cleanup_after_shortage", False))
                            ):
                                stats = await asyncio.to_thread(
                                    retention.cleanup_local_cache, self, uin, False
                                )
                                self._log_event(
                                    "[清理] 体力耗尽，已清理本地聊天缓存",
                                    evt="retention.local",
                                    uin=uin or "-",
                                    images=stats.get("images", 0),
                                    exports=stats.get("exports", 0),
                                    logs=stats.get("logs", 0),
                                    raw=stats.get("raw", 0),
                                )
                            if bool(self._get("qq_media_cleanup_enable", True)):
                                qq_stats = await asyncio.to_thread(
                                    retention.cleanup_qq_media, self, uin, False, False
                                )
                                if not qq_stats.get("skipped") and (
                                    qq_stats.get("files") or qq_stats.get("freed_bytes")
                                ):
                                    self._log_event(
                                        "[清理] 体力耗尽，已清理 QQ 媒体缓存",
                                        evt="retention.qq",
                                        uin=uin or "-",
                                        files=qq_stats.get("files", 0),
                                        freed_mb=round(
                                            int(qq_stats.get("freed_bytes", 0)) / 1048576, 1
                                        ),
                                    )
                    except Exception as exc:  # noqa: BLE001
                        logger.debug(
                            f"[retention] 体力耗尽清理失败: {type(exc).__name__}: {exc}"
                        )
                return

            # 背包晚于记录到达时，用真实道具表补做一次决策
            if self._state.get("phase") == PHASE_COOLDOWN:
                rec = {
                    "stamina": self._state.get("stamina"),
                    "stamina_max": self._state.get("stamina_max"),
                    "karma": self._state.get("karma"),
                    "spirit": self._state.get("spirit"),
                }
                used = await self._decide(rec, allow_refresh=False, skip_bait=True)
                if used:
                    self._schedule_next_cast(rec, cast_now=True)
            return

        rec = parser.parse_record(text)
        if rec.get("stamina") is None and rec.get("karma") is None:
            self._log_event("[记录] 没有识别到体力/业力，可能不是钓鱼记录")
            self._abort_refresh_chain("记录解析失败", self._state)
            return

        reason = self._record_rejection(event, snapshot_ts, record_request_ts, received)
        if reason:
            self._log_event("[记录] 忽略未通过校验的回执", evt="record.stale",
                            reason=reason, mentions=len(self._all_mentioned(event)),
                            image_age=round(received-snapshot_ts, 2),
                            request_age=round(received-record_request_ts, 2) if record_request_ts else None)
            return

        # 记录页是体力上限的权威来源：上限会随羔羊 -60%、水囊 +30 等大幅变化。
        # 只要记录自洽（当前体力 <= 上限、上限 >=10），就采纳并锁定；
        # 只有“当前体力 > 上限”这种自相矛盾才丢弃，防 OCR 串行。
        rec_max = rec.get("stamina_max")
        rec_stamina = rec.get("stamina")
        if rec_max is not None:
            rec_max = int(rec_max)
            if (
                rec_stamina is not None
                and int(rec_stamina) > rec_max
            ) or rec_max < 10 or rec_max > 999:
                self._log_event(
                    f"[记录] 体力 {rec_stamina}/{rec_max} 自相矛盾（疑似 OCR），丢弃不入库"
                )
                self._abort_refresh_chain("记录体力上限异常", self._state)
                return
            old_max = self._state.get("stamina_max")
            if old_max != rec_max or not self._state.get("stamina_max_record_locked"):
                self._state["stamina_max"] = rec_max
                self._state["stamina_max_record_locked"] = True
                self._log_event(
                    f"[记录] 采纳记录页上限 {rec_max}"
                    f"（旧 {old_max if old_max is not None else '未知'}，"
                    f"当前体力 {rec_stamina}）",
                    evt="stamina.max_adopt",
                    uin=str(self._UIN.get() or "-"),
                    old=old_max,
                    new=rec_max,
                    stamina=rec_stamina,
                )

        self._expect = None
        now_ts = time.time()
        # 晚到的记录不能覆盖已扣除的业力或较新的余额。
        state = self._state
        # 图片回执可能晚于渎神发送，仍应按请求时的余额处理。
        balance_ts = snapshot_ts
        if self._state.get("record_counts") and record_request_ts and abs(snapshot_ts - record_request_ts) <= 300:
            balance_ts = min(snapshot_ts, record_request_ts)
        if balance_ts > state.get("karma_changed_ts", 0):
            state["karma"] = rec["karma"]  # 缺字段时余额未知，自动渎神暂不使用
            state["karma_changed_ts"] = balance_ts
        # 其他 OCR 缺字段时保留旧值，避免把金币/累计抛竿清空
        for key, value in {
            "spirit": rec.get("spirit"),
            "record_casts": rec.get("casts"),
            "empty_casts": rec.get("empty_casts"),
            "coins": rec.get("coins"),
            "level": rec.get("level"),
            "catch_rate": rec.get("catch_rate"),
        }.items():
            if value is not None:
                self._state[key] = value
        state["record_retry_at"] = 0
        state["accepted_record_ts"] = snapshot_ts
        self._accept_counts(state, record_request_ts)
        self._state["last_record_ts"] = now_ts
        self._state["values_ts"] = now_ts
        if (float(state.get("last_cast_ts") or 0) <= balance_ts
                and float(state.get("stamina_ts") or 0) <= balance_ts):
            self._mark_stamina(rec["stamina"], rec["stamina_max"], source="record")
        else:
            rec["stamina"] = state.get("stamina")
        snapshots.save_snapshot(self, "record", img_path, text, rec)
        uin = str(self._UIN.get() or self._default_uin or "")
        try:
            from .daily_stats import get_daily_stats

            stat = get_daily_stats().record_snapshot(uin, rec, self._state, now_ts)
            # Reuse the income snapshot only when this record has a verified source.
            remember = getattr(self, "_remember_shop_record", None)
            if remember:
                remember(event, text, record_request_ts, now_ts)
            bucket = stat["bucket"]
            self._log_event(
                f"[记录] 今日抛竿 {bucket.get('casts', 0)}，"
                f"今日收益 {int(bucket.get('income') or 0):+d}",
                evt="record.snapshot",
                uin=uin,
                casts=rec.get("casts"),
                empty_casts=rec.get("empty_casts"),
                coins=rec.get("coins"),
                level=rec.get("level"),
                delta_casts=stat.get("delta_casts"),
                delta_coins=stat.get("delta_coins"),
            )
            if stat.get("anomaly"):
                self._log_event(
                    "[统计] 累计抛竿次数变小，已重置当天基线",
                    evt="stats.anomaly",
                    uin=uin,
                    casts=rec.get("casts"),
                )
        except Exception as e:  # noqa: BLE001
            self._log_event(f"[统计] 保存每日数据失败: {type(e).__name__}: {e}")
        self._log_event(
            f"[记录] 体力 {rec['stamina']}/{rec['stamina_max']} 业力 {rec['karma']} "
            f"灵视 {rec['spirit']} 抛竿 {rec['casts']} 金币 {rec['coins']}"
        )
        self._state["phase"] = PHASE_COOLDOWN

        stage = self._state.get("refresh_stage")
        if stage:
            if stage == "record":
                self._state["refresh_stage"] = "bag"
                self._state["refresh_attempts"] = 0
                self._save_state()
                self._log_event(
                    "[刷新链] 记录已刷新，继续查背包",
                    evt="refresh.stage",
                    uin=str(self._UIN.get() or "-"),
                    stage="bag",
                )
            else:
                self._save_state()
                self._log_event(
                    "[刷新链] 记录晚到，当前在等背包，忽略重复记录",
                    evt="refresh.stage",
                    uin=str(self._UIN.get() or "-"),
                    stage=stage,
                )
            return

        used_stamina_item = await self._decide(rec, skip_bait=True)
        self._schedule_next_cast(rec, cast_now=bool(used_stamina_item))
