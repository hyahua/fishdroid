import time
from .. import item_catalog, parser
from ..state import PHASE_WAIT_BITE


def new_scan(start, group, bot, cycle):
    return dict(start=start, asked=start, number=1, group=group, bot=bot,
                cycle=cycle, rows=[], spans={})


def valid_rows(items):
    return [r for r in items or [] if item_catalog.get(r.get("id"))]


class BagCollector:
    async def _collect_bag_page(self, page, rows, event, stamp, dropped, *, check=None, send_page=None):
        """只拼接本账号一次主动查询的连续页。收齐之前不发布库存、不执行道具决策。"""
        uid = self._current_uin()
        # A payment check owns a private cursor. It never changes the scheduler's
        # expected reply, publishes an action snapshot or starts an item decision.
        isolated = check is not None
        scans = check["scans"] if isolated else self.__dict__.setdefault("_bag_scans", {})
        def expect_page():
            if not isolated:
                self._expect = "bag"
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
            if not isolated and self._expect == "bag":
                self._expect = None
            self._log_event("[背包] "+reason+"，保留上次库存")
            return None

        number = scan["number"]
        if (scan["asked"] != (check["time"] if isolated else state.get("bag_asked_ts")) or now - scan["asked"] > 300
                or now - scan["start"] > 600 or scan["group"] != self.group_a
                or scan["bot"] != self.game_bot or scan["cycle"] != state.get("cycle")
                or max(state.get("potion_receipt_ts") or 0, state.get("last_item_use_ts") or 0,
                       state.get("last_discard_ts") or 0, state.get("inventory_event_ts") or 0) > scan["start"]):
            return stop("查询期间账号状态已改变")
        total = page["total"] or scan.get("total")
        spans = page["ranges"]
        if (event and (str(event.get_sender_id()) != self.game_bot
                       or str(event.get_group_id()) != self.group_a
                       or self._all_mentioned(event) not in ([], [uid]))):
            expect_page()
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
            expect_page()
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
            expect_page()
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
            if isolated:
                if await send_page(command, sent):
                    scan.update(asked=sent, number=number+1, total=total)
                    return None
                return stop(command+" 发送失败")
            if await self._send(self.group_a, command, with_at=True, reason="query.bag.page"):
                scan.update(asked=sent, number=number+1, total=total)
                state["bag_asked_ts"] = sent
                expect_page()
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
