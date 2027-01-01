"""消息入口域：群消息分发主链（白名单/去重/献祭/图片/咬钩判定）。

自 fishing.py 拆出（2026-11-01 总分重构）。
"""

from __future__ import annotations

import re
import time

from . import item_catalog, offering as offering_mod, parser
from .modes import HARVEST_MIN_GAP, harvest_cd_from_text
from .components import At, Image
from .config import PLUGIN_NAME
from .event import mention_text
from .logutil import diag, logger
from .state import PHASE_COOLDOWN, PHASE_WAIT_BITE

from .flow8.ownership import Ownership
from .flow8.reel import Reel


class MessagesMixin(Ownership, Reel):

    async def on_group_message(self, event):
        """处理群消息：白名单群跑钓鱼自动化；所有群采集献祭、识别 /祭品。"""
        group_id = str(event.get_group_id() or "")
        sender = str(event.get_sender_id() or "")

        # 先认账号，再判断群：群号可能按账号覆盖，必须切好上下文再查
        account = str(event.get_self_id() or "")
        if account:
            self._claim_account(account)
            self._UIN.set(account)

        if self._wave_image(event, account, group_id, sender):
            return
        if account in self._rare_images:
            self._capture_rare_effect_image(event)

        # 看门狗：任何群的消息都能顺手确认调度循环没死（成本极低）
        self._ensure_loop()

        text0 = (event.message_str or "").strip()
        # 有些协议端把「@机器人」渲染成纯文本开头；/收益、/fish 等指令要能剥掉它
        command_text = self._normalize_event_text(event, text0)
        # 普通事件仍使用原始文本和 At 组件。只有账号参数需要保留提及的位置。
        command_input = text0
        if sender != self.game_bot and text0:
            command_input = self._command_input(event, text0)
            if re.match(r"^[\/／]收益(?:\s|$)", command_input):
                command_text = " ".join(command_input.split())
        whitelisted = group_id in (self.group_a, self.group_b)

        mid = ""
        try:
            mid = str(getattr(event.message_obj, "message_id", "") or "")
        except Exception:  # noqa: BLE001
            mid = ""
        segs: dict[str, int] = {}
        at_ids: list[str] = []
        try:
            for comp in event.get_messages():
                name = type(comp).__name__.lower()
                segs[name] = segs.get(name, 0) + 1
                if isinstance(comp, At):
                    at_ids.append(str(comp.qq))
        except Exception:  # noqa: BLE001
            pass
        raw = ""
        try:
            raw = str(getattr(event.message_obj, "raw_message", "") or "")
        except Exception:  # noqa: BLE001
            raw = ""
        diag(
            "msg.recv",
            "DEBUG",
            uin=account or "-",
            gid=group_id or "-",
            sender=sender or "-",
            mid=mid or "-",
            whitelisted=whitelisted,
            segs=",".join(f"{k}:{v}" for k, v in sorted(segs.items())),
            at_ids=",".join(at_ids),
            text_len=len(text0),
            text_head=text0[:80],
            raw_head=raw[:200],
        )
        ring = getattr(self, "_raw_messages", None)
        if ring is not None:
            ring.append(
                {
                    "ts": time.time(),
                    "uin": account,
                    "gid": group_id,
                    "sender": sender,
                    "mid": mid,
                    "text": text0[:500],
                    "raw": raw[:1000],
                    "at_ids": at_ids,
                }
            )

        # 游戏机器人在非白名单群说过话 = 该群也是钓鱼群：登记后 /祭品 可用、
        # 献祭事件也会被采集。必须在群门禁之前记，否则新群永远进不来。
        if group_id and not whitelisted and sender and sender == self.game_bot:
            try:
                self._note_fishing_group(group_id)
            except Exception as e:  # noqa: BLE001
                logger.debug(f"[{PLUGIN_NAME}] 登记钓鱼群失败: {type(e).__name__}: {e}")

        # 诊断：自己发的消息如果内容为空，把原始载荷打出来（仅白名单群）
        try:
            self_id_str = str(event.get_self_id() or "")
        except Exception:  # noqa: BLE001
            self_id_str = ""
        is_self = bool(sender and self_id_str and sender == self_id_str)
        if is_self and not text0:
            if whitelisted:
                self._self_empty = getattr(self, "_self_empty", 0) + 1
                if self._self_empty <= 5:
                    raw = getattr(event.message_obj, "raw_message", None)
                    try:
                        raw_preview = str(raw)[:400]
                    except Exception:  # noqa: BLE001
                        raw_preview = "<unprintable>"
                    logger.info(f"[{PLUGIN_NAME}] 自消息空内容 raw={raw_preview}")
            return

        # /fish 控制台：仍然只在白名单群可用
        if command_text.lower().startswith("/fish"):
            if not whitelisted:
                return
            if not self._console_allowed(event):
                self._log_event(f"[控制台] 拒绝：{sender} 不是管理员")
                return
            if not self._claim_text_command(event, group_id, sender, command_text):
                return
            sub = command_text[5:].strip().lower()
            if sub in ("export", "log"):
                path = self._export_logs()
                if path and await self._send_log_file(event, path):
                    return
                reply = (
                    f"文件没发出去，日志在：\n{path}" if path else "导出失败，看日志里的报错"
                )
            else:
                reply = await self._run_console(sub)
            await self._reply(event, reply)
            return

        # /收益：管理员查询每日统计；任意群可用，权限/目标账号在队列里校验。
        # 这里不能先跨账号 claim：第一个收到消息的号可能不是被查询的号，
        # 先 claim 会让目标号永远收不到。
        profit_match = re.match(r"^[\/／]收益(?:\s+(.*))?$", command_text)
        if profit_match:
            await self._queue_profit(
                group_id, sender, (profit_match.group(1) or "").strip(), mid
            )
            return

        # /祭品：发今天的献祭统计。白名单群 + 游戏机器人出现过的群都能用。
        # 钓鱼群发消息会提前收竿，统计因此排队等安全时机（非钓鱼群立即发）。
        if command_text in ("/祭品", "／祭品", "/献祭", "／献祭") or command_text.startswith(
            ("/祭品 ", "／祭品 ", "/献祭 ", "／献祭 ")
        ):
            if not (whitelisted or self._is_fishing_group(group_id)):
                return
            await self._queue_stats(group_id, sender, mid)
            return

        # 群指令：/切换 与「句子=指令」映射。仅管理员 + 白名单群，多账号只执行一次。
        try:
            if await self.handle_text_command(event, command_input, whitelisted):
                return
        except Exception as e:  # noqa: BLE001
            logger.debug(f"[{PLUGIN_NAME}] 群指令处理异常: {type(e).__name__}: {e}")


        # 先学习「数字 At + 显示名」的映射：游戏提示经常只给 markdown 显示名，
        # 昵称/群名片缓存为空时，靠这条缓存仍能把名字认成本地 QQ 号。
        if sender and sender == self.game_bot:
            try:
                self._learn_mention_names(group_id, event, text0)
            except Exception as e:  # noqa: BLE001
                logger.debug(f"[{PLUGIN_NAME}] 学习 @ 名字失败: {type(e).__name__}: {e}")

        # 献祭数据采集：所有群都观察（只记录，不发消息，也不影响下面任何判断）。
        # 必须放在「只处理游戏机器人」的过滤之前，否则看不到别人的供奉词。
        try:
            if not parser.is_cast_notice(text0):
                if self._observe_offering(group_id, sender, text0, event) is False:
                    return
        except Exception as e:  # noqa: BLE001
            logger.debug(f"[{PLUGIN_NAME}] 献祭采集异常: {type(e).__name__}: {e}")

        # 先采集，再隔离幽影控制。绝不让后续通用的 pending / 最近收竿兜底抢归属。
        shade_target = ""
        evidence = ""
        if sender == self.game_bot and not parser.is_cast_notice(text0):
            if offering_mod.detect_variant_info(text0)[0] == "shade":
                ids, evidence = self._shade_identity(group_id, event, text0)
                local = self._local_uins()
                shade_target = next((u for u in ids if u in local), "")
                if not shade_target:
                    return
                self._UIN.set(shade_target)
                whitelisted = group_id in (self.group_a, self.group_b)

        # 主群献祭提示先按住抛竿。
        # 只对「可能属于本地号」的提示生效，远程玩家的献祭不阻塞钓鱼。
        if (
            sender == self.game_bot
            and not parser.is_cast_notice(text0)
            and group_id in (self.group_a, self.group_b)
        ):
            variant_hold, _ = offering_mod.detect_variant_info(text0)
            if variant_hold is not None or parser.is_offering(text0):
                try:
                    mentioned_hold = [str(u) for u in self._mentioned_uins(event)]
                except Exception:  # noqa: BLE001
                    mentioned_hold = []
                if self._offering_maybe_local(
                    group_id, event, text0, mentioned_hold, variant_hold
                ):
                    self._hold_offering_group(group_id, 10.0, "prompt")
        # 非白名单群到此为止：只登记/采集，不跑钓鱼自动化。
        if not whitelisted:
            # 献祭例外：所有已登记钓鱼群都允许自动上供，但只限目标能落到
            # 本地账号的提示；远程玩家仍然只采集。
            if (
                sender == self.game_bot
                and not parser.is_cast_notice(text0)
                and (offering_mod.detect_variant_info(text0)[0] or parser.is_offering(text0))
            ):
                try:
                    await self._send_offering(group_id, event, text0)
                except Exception as e:  # noqa: BLE001
                    logger.debug(f"[{PLUGIN_NAME}] 非主群献祭发送失败: {type(e).__name__}: {e}")
                return
            diag(
                "msg.drop",
                "DEBUG",
                uin=account or "-",
                gid=group_id or "-",
                sender=sender or "-",
                mid=mid or "-",
                reason="not_whitelisted",
            )
            return

        # 升塘确认：「为鱼塘增加了 N 贡献！」到达后清 pending，恢复抛竿。
        # 这是发送层的确认回执，sender 可能是游戏机器人或协议端不同形态；
        # 不能放在 sender==game_bot 的过滤之后，否则确认永远进不来。
        if "为鱼塘增加了" in text0 and "贡献" in text0:
            at_me_early = self._at_me(event)
            if at_me_early and self._state.get("pond_upgrade_pending"):
                claim_key = f"pond:{self._event_fingerprint(event, text0, str(self._UIN.get() or ''))}"
                if not self._claim_event(
                    claim_key, ttl=5.0, self_id=account, mid=mid
                ):
                    return
                self._state["pond_upgrade_pending"] = False
                self._state["next_cast_at"] = time.time() + self.cast_interval
                self._state["cast_pending"] = True
                self._save_state()
                self._log_event(
                    "[鱼塘] 升塘已确认，恢复抛竿",
                    evt="pond.confirmed",
                    uin=str(self._UIN.get() or "-"),
                    gid=group_id,
                    mid=mid or "-",
                )
            return

        if sender != self.game_bot:
            diag(
                "msg.drop",
                "DEBUG",
                uin=account or "-",
                gid=group_id or "-",
                sender=sender or "-",
                mid=mid or "-",
                reason="not_game_bot",
            )
            return

        text = (event.message_str or "").strip()
        at_me = bool(shade_target) or self._at_me(event)
        at_src = ("nick" if evidence == "name" else "at") if shade_target else (
            "at" if at_me else "none")
        try:
            has_any_at = any(isinstance(c, At) for c in event.get_messages())
        except Exception:  # noqa: BLE001
            has_any_at = False

        # 兜底：这条消息 @ 的是我们的另一个号（同一群消息会从多个号各送来一份，
        # 万一只剩「错误管道」那一份，就按被 @ 的对象反查账号）
        if not at_me and group_id == self.group_b:
            mentioned = self._mentioned_uins(event)
            others = [u for u in mentioned if u != str(self._UIN.get() or "")]
            if others:
                target = others[0]
                self._claim_account(target)
                self._UIN.set(target)
                at_me = True
                at_src = "route"
                self._log_event(
                    f"[路由] 消息 @ 的是 {target}，切到该号处理",
                    evt="msg.route",
                    uin=target,
                    gid=group_id,
                    mid=mid or "-",
                    reason="mention",
                )

        # 兜底 2：At/mention 组件都拿不到的 @（游戏献祭提示偶发的 markdown @）。
        # 采集层已经从文案里抠出被 @ 的号并登记 pending，这里按它反查是不是在等我。
        #
        # 只允许「献祭提示」使用 pending：pending 代表 10 分钟内还有一场献祭
        # 没结算，如果拿它去认抛竿/咬钩/图片，会让另一个号把别人的提示当成
        # 自己的，进而用错体力、错收竿。名字/群名片能认出来时也优先走名字，
        # 不被同群遗留的 pending 抢走。
        if not at_me:
            is_offer_prompt = False
            try:
                variant_guess, _ = offering_mod.detect_variant_info(text)
                is_offer_prompt = bool(variant_guess) or parser.is_offering(text)
            except Exception:  # noqa: BLE001
                is_offer_prompt = False
            raw_text = ""
            try:
                raw_text = str(getattr(event.message_obj, "raw_message", "") or "")
            except Exception:  # noqa: BLE001
                raw_text = ""
            name_target = ""
            if is_offer_prompt:
                try:
                    name_target = self._infer_bite_target(
                        group_id, text, raw_text, fallback_any=False
                    )
                except Exception:  # noqa: BLE001
                    name_target = ""
            if is_offer_prompt and not name_target:
                try:
                    pend = self._offering_book().has_pending_for(
                        group_id, str(self._UIN.get() or "")
                    )
                except Exception:  # noqa: BLE001
                    pend = False
                if pend:
                    at_me = True
                    at_src = "pending"
                    self._log_event(
                        "[路由] 献祭提示 At 组件未识别，按 pending 判定 @ 的是本号",
                        evt="msg.route",
                        uin=str(self._UIN.get() or ""),
                        gid=group_id,
                        mid=mid or "-",
                        reason="pending",
                    )

        # 兜底 3：At 组件缺失，但 markdown/CQ 里还带着数字 QQ。
        # 这条覆盖献祭、咬钩、开始抛竿、图片回执等所有游戏提示。
        if not at_me:
            try:
                raw_text = str(getattr(event.message_obj, "raw_message", "") or "")
            except Exception:  # noqa: BLE001
                raw_text = ""
            numeric: list[str] = []
            for source in (text, raw_text, str(event.message_str or "")):
                for uin in offering_mod.mentions_from_text(source):
                    if uin not in numeric:
                        numeric.append(uin)
            local_numeric = [
                u for u in numeric if u in self._local_uins()
            ]
            if len(local_numeric) == 1:
                inferred = local_numeric[0]
                self._claim_account(inferred)
                self._UIN.set(inferred)
                at_me = True
                at_src = "markdown_at"
                self._log_event(
                    f"[路由] markdown/CQ @ 数字 QQ，切到 {inferred} 处理",
                    evt="msg.route",
                    uin=inferred,
                    gid=group_id,
                    mid=mid or "-",
                    reason="markdown_numeric",
                )

        # 兜底 4：提示只 @ 昵称、没有 QQ 号（游戏偶发）。
        # 献祭用「昵称 + 最近收竿」；其他消息（咬钩/收竿/开始抛竿）用昵称直接找号，
        # 同昵称多号时优先等咬钩、再优先最近抛竿。保证能认到一个号，不空竿。
        if not at_me:
            # 有明确的非本地真 QQ（At 组件或文本 @数字）时，这条消息属于别人。
            # 不能再用同名群名片反推成本地号，否则会把别人的咬钩/抛竿当成自己的。
            explicit_other = False
            local_now = set(self._all_uins())
            try:
                for comp in event.get_messages():
                    if not isinstance(comp, At):
                        continue
                    qq = str(comp.qq or "").strip()
                    if qq.isdigit() and len(qq) >= 5 and qq not in local_now:
                        explicit_other = True
                        break
            except Exception:  # noqa: BLE001
                pass
            if not explicit_other:
                try:
                    raw_text = str(getattr(event.message_obj, "raw_message", "") or "")
                except Exception:  # noqa: BLE001
                    raw_text = ""
                for source in (text, raw_text, str(event.message_str or "")):
                    for uin in offering_mod.mentions_from_text(source):
                        if uin.isdigit() and len(uin) >= 5 and uin not in local_now:
                            explicit_other = True
                            break
                    if explicit_other:
                        break
            if explicit_other:
                diag(
                    "msg.route",
                    "DEBUG",
                    uin=str(self._UIN.get() or "-"),
                    gid=group_id,
                    mid=mid or "-",
                    reason="explicit_other_target",
                )
            try:
                variant_guess, _ = offering_mod.detect_variant_info(text)
            except Exception:  # noqa: BLE001
                variant_guess = None
            if variant_guess and not explicit_other:
                # 游戏有时给 `@227 `（占位号），有时给 `@2484回流或者循环`
                # （4 位编号前缀 + 名字，后面没有空格）。两种都按占位/昵称
                # 走最近收竿兜底；10 位真 QQ 不能被 1~4 位规则截断。
                placeholder = bool(re.search(r"@\d{1,4}(?!\d)", text))
                inferred = self._infer_recent_reel_target(
                    group_id, text, fallback_any=placeholder
                )
                action_label = "最近收竿"
                if inferred:
                    self._claim_account(inferred)
                    self._UIN.set(inferred)
                    at_me = True
                    at_src = "infer"
                    self._log_event(
                        f"[路由] 献祭提示只 @ 占位/昵称，按{action_label}认到 {inferred}",
                        evt="msg.route",
                        uin=inferred,
                        gid=group_id,
                        mid=mid or "-",
                        reason="offer_infer",
                    )
            elif not explicit_other:
                try:
                    raw_text = str(getattr(event.message_obj, "raw_message", "") or "")
                except Exception:  # noqa: BLE001
                    raw_text = ""
                inferred = self._infer_bite_target(
                    group_id, text, raw_text, fallback_any=False
                )
                if inferred:
                    self._claim_account(inferred)
                    self._UIN.set(inferred)
                    at_me = True
                    at_src = "nick"
                    self._log_event(
                        f"[路由] 提示只 @ 昵称，按昵称认到 {inferred}",
                        evt="msg.route",
                        uin=inferred,
                        gid=group_id,
                        mid=mid or "-",
                        reason="nick",
                    )

        # 抛竿回执的显示名缓存缺失时，允许按“本群 30 秒内唯一一个还在等
        # 开始回执的号”兜底。只认唯一候选，多号同时抛竿时不猜。
        if (
            not at_me
            and group_id == self.group_b
            and parser.is_cast_notice(text)
            and not has_any_at
            and not offering_mod.mentions_from_text(text)
            and not offering_mod.mention_names(text)
        ):
            now = time.time()
            cast_cands: list[str] = []
            for uin in self._local_uins():
                st = self._accounts.get(str(uin)) or {}
                if str(st.get("phase") or "") != PHASE_WAIT_BITE:
                    continue
                last = float(st.get("last_cast_ts") or 0)
                ack = float(st.get("cast_started_ts") or 0)
                if not last or now - last > 30 or ack >= last:
                    continue
                if str(st.get("last_cast_group") or "") not in ("", group_id):
                    continue
                cast_cands.append(str(uin))
            if len(cast_cands) == 1:
                target = cast_cands[0]
                self._claim_account(target)
                self._UIN.set(target)
                at_me = True
                at_src = "cast_recent"
                self._log_event(
                    f"[路由] 开始抛竿回执按本群最近抛竿认到 {target}",
                    evt="msg.route",
                    uin=target,
                    gid=group_id,
                    mid=mid or "-",
                    reason="cast_recent",
                )

        # 同一逻辑消息会被每个平台实例各投递一次；各实例的 message_id 不同，
        # 不能按 mid 去重。用「群 + 发送者 + 目标 + 归一化文本」做进程级 claim。
        claim_key = f"msg:{self._event_fingerprint(event, text, str(self._UIN.get() or ''))}"
        if not self._claim_event(
            claim_key, ttl=5.0, self_id=account, mid=mid
        ):
            diag(
                "msg.dedupe",
                "DEBUG",
                uin=str(self._UIN.get() or "-"),
                gid=group_id,
                mid=mid or "-",
                reason="duplicate_fingerprint",
            )
            return

        # 日志只留「跟我有关」的消息，别的玩家的播报不写历史（省 IO、少刷屏）
        actionable = at_me or any(
            k in text
            for k in (
                "咬钩", "上钩", "提竿", "浮漂", "出线", "巨物", "炸水", "中鱼", "发力",
                "逃", "挣脱", "脱钩", "空竿", "跑", "溜", "断线", "线松",
                "体力不足", "饵仓", "献上", "贡品", "什么也没有发生", "幽影消散",
                "CD", "冷却", "丰收", "编织", "双生",
            )
        )
        if actionable and at_me:
            self._log_event(
                f"[收到·群{group_id}{'·@我' if at_me else ''}] {text[:120]}",
                evt="msg.actionable",
                scope="local", receiver=account, target=self._current_uin(),
                uin=str(self._UIN.get() or "-"),
                gid=group_id,
                mid=mid or "-",
                at_me=at_me,
                at_src=at_src,
                text_tail=text[-80:],
            )
        elif actionable:
            others = [u for u in self._all_mentioned(event) if u.isdigit() and len(u) >= 5]
            scope = "remote" if others else "unknown"
            if self._claim_event("notice:" + self._event_fingerprint(event, text, ",".join(others)),
                                 self_id=account, mid=mid):
                diag("msg.notice", "INFO", scope=scope, receiver=account,
                     target=",".join(others) or "-", gid=group_id, mid=mid,
                     role="其他玩家" if others else "归属未知", text_head=text[:100])
        else:
            diag(
                "msg.ignored",
                "DEBUG",
                uin=str(self._UIN.get() or "-"),
                gid=group_id,
                sender=sender,
                mid=mid or "-",
                text_head=text[:80],
            )

        # 只有 @我 的消息里的数值才属于我（别人抛竿的结果会 @ 别人）
        # 背包只显示道具/生效中，不含体力；等背包回执时不解析体力文本
        if at_me and self._expect != "bag":
            st, st_max = parser.parse_stamina_line(text)
            if st is not None:
                self._mark_stamina(st, st_max, source="chat")
                self._log_event(f"[体力] 从消息更新 {st}/{st_max}")
            if parser.has_free_cast(text):
                if not self._state.get("free_cast"):
                    self._log_event("[状态] 检测到「不消耗体力」")
                self._state["free_cast"] = True
                # 状态文本只说明免消耗；把具体道具 ID/scope 绑定回来，
                # 否则次数不扣、抛竿也不按免体力计算。
                self._bind_active_free_cast(text)
                # 免体力：随时可抛，排期收紧（否则被旧的长排期挡住不抛）
                if float(self._state.get("next_cast_at") or 0) - time.time() > self.cast_interval:
                    self._state["next_cast_at"] = time.time() + self.cast_interval
                    self._state["cast_pending"] = True
                    self._log_event("[排期收紧] 免体力生效，重排为立即抛竿")
                self._save_state()

            # 回执里的灵视 / 业力增减（例如「恢复了 10 点灵视」）
            for label, key in (("灵视", "spirit"), ("业力", "karma")):
                m_gain = re.search(rf"(?:恢复了?|[+＋])\s*(\d+)\s*点?{label}", text)
                if m_gain:
                    delta = int(m_gain.group(1))
                    cur = self._state.get(key)
                    self._state[key] = (int(cur) if cur is not None else 0) + delta
                    self._save_state()
                    self._state["values_ts"] = time.time()
                    self._log_event(f"[{label}] +{delta} -> {self._state[key]}")

        # 优先处理净化回执，避免带图片或状态提示的回复被其他分支提前消费。
        if (at_me and group_id == self.group_b and self._all_mentioned(event) == [self._current_uin()]
                and self._item_uses_remaining(61) and re.search(r"复眼.{0,10}(?:已触发|生效，.*翻倍|已消耗|触发，.*翻倍)", text)):
            self._state["item_uses"]["61"] = 0
            self._state["active_effects"] = [n for n in self._state.get("active_effects") or [] if n != "复眼"]
            self._save_state()
        if at_me and group_id == self.group_a and self._rare_receipt(text, event):
            return

        # 献祭环节：收竿后偶尔触发「献上贡品」，要引用那条消息回复才算上供。
        # 判断必须在图片分支之前：献祭提示偶尔带图，先走图片分支会把事件吞掉。
        # at_me 已含两层兜底（mention 反查 / 采集层 pending），覆盖组件缺失的 @ 格式。
        variant, variant_src = offering_mod.detect_variant_info(text)
        target_uin = str(self._UIN.get() or "")
        cfg_skip = False
        cfg_src = "global"
        if target_uin:
            cfg_skip = bool(
                self._acc_get_for(
                    target_uin,
                    "offering_skip_shade",
                    self._get("offering_skip_shade", False),
                )
            )
            cfg_src = self._acc_source_for(target_uin, "offering_skip_shade")
        try:
            pending = self._offering_book().has_pending_for(group_id, target_uin)
        except Exception:  # noqa: BLE001
            pending = False
        diag(
            "msg.classify",
            "INFO" if at_me else "DEBUG",
            uin=target_uin or "-",
            gid=group_id,
            sender=sender,
            mid=mid or "-",
            at_me=at_me,
            at_src=at_src,
            is_offering=parser.is_offering(text),
            variant=variant or "-",
            variant_src=variant_src,
            cfg_skip=cfg_skip,
            cfg_src=cfg_src,
            pending=pending,
            hold=self._shade_hold_active(target_uin),
            text_head=text[:80],
            text_tail=text[-80:],
        )
        if (
            at_me
            and not parser.is_cast_notice(text)
            and (variant is not None or parser.is_offering(text))
        ):
            # 关键动作统一记录身份来源，后续排查「谁认成了谁」不用再猜。
            identity_source = (
                "qq" if at_src in ("at", "route", "markdown_at")
                else "pending" if at_src == "pending"
                else "card" if at_src == "nick"
                else "recent" if at_src == "infer"
                else "none"
            )
            self._state["last_identity"] = {
                "uin": target_uin,
                "source": identity_source,
                "at_src": at_src,
                "gid": group_id,
                "mid": mid or "",
                "ts": time.time(),
            }
            self._save_state()
            diag(
                "msg.identity",
                "INFO",
                uin=target_uin or "-",
                gid=group_id,
                mid=mid or "-",
                source=identity_source,
                at_src=at_src,
            )
            # 主群献祭提示一出现就先占住抛竿，防止 tick 抢在上供/结算前
            # 发一条抛竿，被游戏当成下一次动作。
            if group_id in (self.group_a, self.group_b):
                self._hold_offering_group(group_id, 10.0, "prompt")
            await self._send_offering(group_id, event, text)
            return

        # 图片：只有「我们主动要的」且「@了我」才处理；_expect 已被消费时，
        # 180 秒内有过背包/记录请求的仍按其解析（回执晚到的竞态兜底）
        images = [c for c in event.get_messages() if isinstance(c, Image)]
        if (at_me and group_id == self.group_b and self._state.get("item_cast_pending")
                and not harvest_cd_from_text(text)):
            self._settle_cast_cd(event, text, bool(images))
        if images and not (at_me and parser.is_cast_notice(text)):
            expect = self._expect
            if expect not in ("record", "bag", "auto") and at_me:
                now_ms = time.time()
                bag_asked = now_ms - float(self._state.get("bag_asked_ts") or 0) <= 180
                rec_asked = now_ms - float(self._state.get("record_ask_ts") or 0) <= 180
                if bag_asked and rec_asked:
                    expect = "auto"   # 两个查询都在途：按图片内容自动识别
                elif bag_asked:
                    expect = "bag"
                elif rec_asked:
                    expect = "record"
            if expect in ("record", "bag", "auto") and at_me:
                # 同群多个号都会收到同一张图；只允许一个 hub 做 OCR，
                # 否则一张背包图会被 4 个号各解析一遍，既拖慢真正的回执，
                # 也会在日志里出现「另一个号在查背包」的假象。
                image_key = self._image_identity(images[0])
                if image_key and not self._claim_event(
                    f"img:{group_id}:{sender}:{target_uin or '-'}:{image_key}",
                    ttl=180,
                    self_id=str(event.get_self_id() or ""),
                    mid=mid,
                ):
                    diag(
                        "msg.image_dup",
                        "DEBUG",
                        uin=str(self._UIN.get() or "-"),
                        gid=group_id,
                        mid=mid or "-",
                        file=image_key,
                    )
                    return
                self._expect = None  # 只认第一张，避免吃掉别人的图
                self._log_event(
                    f"[图片] 收到 {len(images)} 张（等待中：{expect}）",
                    evt="msg.image_expected",
                    uin=str(self._UIN.get() or "-"),
                    gid=group_id,
                    mid=mid or "-",
                    expect=expect,
                    count=len(images),
                )
                await self._handle_image(images[0], expect, event=event)
            else:
                diag(
                    "msg.image_ignore",
                    "DEBUG",
                    uin=str(self._UIN.get() or "-"),
                    gid=group_id,
                    mid=mid or "-",
                    expect=expect or "-",
                    at_me=at_me,
                    count=len(images),
                )
            return

        # 献祭环节的判断已前置到图片分支之前（见上）

        # 钓组状态提示：饵仓空了 / 装上了饵
        empty_slots = parser.parse_bait_empty_slots(text)
        if at_me and empty_slots is not None:
            if group_id == self.group_b:
                self._reject_item_cast()
            self._mark_bait_slots_empty(empty_slots)
            # 游戏这句是「这竿没抛出去」的拒绝回执。轮转/星孔轮转在发完丰收时
            # 会先把 harvest_ready_until 记成 20~30 分钟后——不清掉它，补完饵
            # 也会一直等到那个 CD 结束，表现就是「饵空了、没抛竿、直接进入等待」。
            now = time.time()
            last_send = float(self._state.get("last_harvest_send_ts") or 0)
            if last_send and 0 <= now - last_send <= 120:
                self._state["harvest_ready_until"] = 0.0
                self._state["last_harvest_send_ts"] = 0.0
                cd = self._state.get("cd_ready")
                if isinstance(cd, dict):
                    cd.pop("丰收", None)
                self._log_event("[饵] 抛竿被拒（饵空），已清掉本轮丰收 CD，补饵后重抛")
                evt_extra = {"cleared_harvest_cd": True}
            else:
                evt_extra = {}
            timeout = max(10.0, float(self._get("bait_cast_timeout", 20.0)))
            self._log_event(
                f"[饵] 饵仓空了{('（槽 ' + '、'.join(map(str, empty_slots)) + '）') if empty_slots else ''}，"
                f"{int(timeout)}s 后查背包补饵；补不上也会照常抛竿",
                evt="bait.empty",
                **evt_extra,
            )
            # 空仓提示本身是一次 @，别当成咬钩；排个短延迟继续抛竿
            self._state["phase"] = PHASE_COOLDOWN
            self._state["cast_pending"] = True
            self._state["next_cast_at"] = now + timeout
            self._save_state()
            return
        if at_me and "你的鱼竿还没有饵仓" in text:
            self._state["bait_slot_count"] = 1
            self._state["bait_dual_unsupported"] = True
            self._state["bait_empty"] = False
            self._state["bait_empty_prompted"] = False
            self._save_state()
            self._log_event("[饵] 游戏提示鱼竿还没有饵仓，先用单饵")
            return
        if at_me and "已装备" in text and "鱼饵" in text:
            parsed = parser.parse_bait_equip(text)
            if parsed:
                self._apply_bait_equip(parsed)
            else:
                self._state["bait_empty"] = False
                self._state["bait_empty_prompted"] = False
                self._save_state()
            # 同种鱼饵用尽会自动换下一件，这里同步一下"不再优先续同种"
            m_last = re.search(r"没有「(.+?)」了", text)
            if m_last:
                self._state["bait_last_id"] = None
                self._save_state()
            self._log_event(f"[饵] {text[:60]}")
            return
        if at_me and ("已清空饵仓并装备" in text or "下次抛竿起生效" in text):
            parsed = parser.parse_bait_equip(text)
            if parsed:
                self._apply_bait_equip(parsed)
            else:
                self._state["bait_empty"] = False
                self._state["bait_empty_prompted"] = False
                self._save_state()
            self._log_event(f"[饵] 已装备：{text[:50]}")
            return

        # 道具不存在：机器人回「背包里没有「X」了」——把快照标记失效，别再试
        missing = parser.parse_missing_item(text)
        if missing and at_me:
            self._mark_item_missing(missing)
            return

        # 使用成功回执：以游戏给的真实时长为准（图鉴可能写 3 次，实际 6 次）
        use_receipt = parser.parse_item_use_receipt(text)
        if use_receipt and at_me:
            item_id = item_catalog.id_by_name(use_receipt["name"])
            if item_id:
                self._set_item_uses(item_id, use_receipt["duration"])
                self._log_event(
                    f"[道具] {use_receipt['name']} 生效 {use_receipt['duration']} 次",
                    evt="item.use_receipt",
                    uin=self._current_uin(),
                    item=item_id,
                    duration=use_receipt["duration"],
                )
            return

        # 轮转/编织：游戏回 CD 剩余秒数（被拒提示「【丰收】CD中(N秒)」等格式）
        # → 用实际剩余秒数校准排期。按变体记 ready 时间；丰收 兼容写 harvest_ready_until。
        cd_text = text
        try:
            cd_text = self._message_full_text(event) or text
        except Exception:  # noqa: BLE001
            cd_text = text
        cd_hit = harvest_cd_from_text(cd_text)
        if cd_hit:
            if not at_me:
                self._log_event("[CD校准] 非@我，忽略（可能是别人的丰收）")
                return
            if group_id == self.group_b:
                self._reject_item_cast()
            variant, wait = cd_hit
            now = time.time()
            ready = now + wait + 2   # +2s 缓冲，避免到点立刻抛又被拒
            last_harvest = float(self._state.get("last_harvest_send_ts") or 0)
            if last_harvest:
                # 刚发过丰收时，任何 CD 都不能把第二条提前到 10 秒内
                ready = max(ready, last_harvest + HARVEST_MIN_GAP)
            self._state.setdefault("cd_ready", {})[variant] = ready
            if variant == "丰收":
                self._state["harvest_ready_until"] = ready
            if self.fishing_mode() == "weave":
                values = [
                    float(self._state.get("cd_ready", {}).get(k) or 0)
                    for k in ("丰收", "编织", "双生")
                ]
                self._state["weave_ready_until"] = max(values)
                self._state["weave_fallback_cd"] = 0
                if self.weave_phase() == "rest":
                    target = self._weave_ready_at()
                    self._state["next_weave_at"] = target
                    self._state["next_cast_at"] = target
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
            elif self.fishing_mode() == "rotate" or (
                self.fishing_mode() == "starhole" and self.starhole_phase() == "rotate"
            ):
                self._state["next_cast_at"] = ready
            self._save_state()
            self._log_event(f"[CD校准] {variant} 剩余 {wait}s，排期已同步")
            if self._start_refresh_chain(
                "harvest_cd", key=f"cd:{int(ready)}"
            ):
                self._log_event(
                    f"[CD校准] {variant} CD，启动刷新链：记录 → 背包 → 道具"
                )
            return

        if at_me and group_id in (self.group_a, self.group_b) and parser.hot_effect_ended(text):
            self._rare_hot_expired(event)
            # 效果消失可能和收竿结果或抛竿回执同条，后续照常解析。

        if at_me and group_id == self.group_b and parser.RE_KARMA_SHORTAGE.search(text):
            self._state["karma"] = None
            self._state["karma_changed_ts"] = time.time()
            self._save_state()
            self._log_event("[渎神] 游戏提示业力不足，等待新的余额记录", evt="karma.shortage")
            if not parser.is_cast_notice(text) and not parser.parse_shortage(text):
                return

        # 体力不足：机器人用文字 @ 我，不是咬钩
        shortage = parser.parse_shortage(text)
        if shortage:
            own, mentioned_now = self._shortage_owner(event, group_id, sender, account, at_me)
            if not own:
                self._log_event(
                    "[体力不足] 提示属于其他玩家，忽略"
                    + (f"（@{','.join(mentioned_now)}）" if mentioned_now else "")
                )
                return
            # 同一条 shortage 会被多个 hub 各投递一次；只让一个副本排期/刷新。
            # 但无 @ 的广播式提示，每个刚抛过竿的号都要各处理一次：
            # key 带 uin，否则第一个号 claim 之后其余号永远收不到。
            uin_key = "" if at_me else f"{self._current_uin()}:"
            claim_key = (
                f"shortage:{uin_key}"
                f"{self._event_fingerprint(event, text, str(self._UIN.get() or ''))}"
            )
            if not self._claim_event(
                claim_key, ttl=5.0, self_id=account, mid=mid
            ):
                diag(
                    "msg.dedupe",
                    "DEBUG",
                    uin=str(self._UIN.get() or "-"),
                    gid=group_id,
                    mid=mid or "-",
                    reason="shortage_duplicate",
                )
                return
            if group_id == self.group_b:
                self._reject_item_cast()
            await self._handle_shortage(shortage)
            return

        # 其他“当前操作无法进行”的提示：法则限制 / 鱼竿条件不满足 / 正在钓鱼
        # 统一走刷新链（记录 → 背包 → 道具）；等咬钩期间不启动（游戏中不能用道具）。
        blocked_kind = parser.blocked_notice_kind(text)
        if blocked_kind:
            if blocked_kind == "busy" and at_me:
                # 游戏明确说“正在钓鱼/正在抛竿”，说明线已经在水里。
                # 这是抛竿成功的最强证据，必须解除 45 秒回执看门狗。
                self._state["cast_started_ts"] = time.time()
                self._state["phase"] = PHASE_WAIT_BITE
                self._state["cast_pending"] = False
                self._state["cast_ack_fail_count"] = 0
                self._state["cast_ack_backoff_until"] = 0
                self._save_state()
                self._log_event("[阻塞] 游戏说正在钓鱼，视为已开局，等咬钩")
                return
            if at_me and group_id == self.group_b:
                self._reject_item_cast()
            if at_me and self._start_refresh_chain(
                "blocked",
                key=f"blocked:{blocked_kind}:{int(time.time() // 600)}",
            ):
                self._log_event(
                    f"[阻塞] {blocked_kind}，启动刷新链：记录 → 背包 → 道具"
                )
            return

        # 升塘确认已在 sender==game_bot 过滤前处理（见上）

        # 抛竿后的第一条 @ 是「开始抛竿」提示，不是咬钩，别急着收竿
        if parser.is_cast_notice(text) and (
            at_me or self._cast_notice_likely_mine(
                group_id, sender, text, has_any_at=has_any_at
            )
        ):
            if (at_me and group_id == self.group_b
                    and self._all_mentioned(event) == [self._current_uin()]):
                self._rare_cast(text, event)
            self._state["cast_started_ts"] = time.time()
            self._state["cast_ack_fail_count"] = 0
            self._state["cast_ack_backoff_until"] = 0
            self._state["at_count"] = max(1, int(self._state.get("at_count") or 0))
            # 游戏确认“开始抛竿”就是线已经在水里的权威证据。只要不是
            # rotate/weave/自定义免等咬钩这些按设计不等咬钩的模式，就把
            # 被 shortage/刷新链改掉的 cooldown 恢复成 wait_bite。
            if group_id == self.group_b:
                try:
                    mode = self.fishing_mode()
                    kind = str(self._state.get("last_cast_kind") or "")
                    no_wait = (
                        kind in ("weave", "rotate")
                        or (mode == "starhole" and self.starhole_phase() == "rotate")
                        or (mode == "custom" and not self.custom_wait_bite())
                    )
                except Exception:  # noqa: BLE001
                    no_wait = False
                if not no_wait:
                    self._state["phase"] = PHASE_WAIT_BITE
                    self._state["cast_pending"] = False
            rod_level = parser.parse_rod_level(text)
            if rod_level:
                changed = self._state.get("rod_level") != rod_level
                self._state["rod_level"] = rod_level
                self._state["rod_level_ts"] = time.time()
                if changed:
                    self._log_event(
                        f"[鱼竿] Lv.{rod_level}",
                        evt="rod.level",
                        uin=self._current_uin(),
                        level=rod_level,
                    )
            self._confirm_item_cast(event)
            if self._state.get("cast_cost_seen"):
                if parser.has_permanent_cast_cost(text):
                    self._state["cast_cost_seen_ts"] = time.time()
                else:
                    learned = self._state.get("cast_cost_seen")
                    self._clear_learned_cost()
                    self._log_event(
                        f"[减益] 抛竿成功，清除学习消耗 {learned}，恢复配置值",
                        evt="cost.learned_clear",
                        uin=str(self._UIN.get() or "-"),
                        reason="cast_notice",
                        at_src=("at" if at_me else "recent_cast"),
                        learned=learned,
                    )
            self._clear_stamina_shortage()
            self._save_state()
            self._log_event("[抛竿提示] 已开始钓鱼，等咬钩")
            return

        # 次数仅作诊断，普通 @ 不能触发收竿。
        # 兜底：等咬钩期间的群播报（如「轮子出线了，是巨物！」）可能不带任何 @——
        # 仅在 group_b + WAIT_BITE + 命中关键词 + 非空竿/非安抚 + 全消息无任何 @ 时响应。
        # 注意：只要文本里有 @名字，就不能走“无 @ 广播”兜底，否则别人上钩也会误收自己的竿。
        mention_names = self._text_mention_names(text)
        try:
            # 空 At（协议解析失败）和 @全体 都不算「有明确目标」，
            # 否则会压掉下面的无 @ 咬钩广播兜底。
            has_any_at = any(
                isinstance(c, At)
                and str(getattr(c, "qq", "") or "").strip() not in ("", "all")
                for c in event.get_messages()
            )
        except Exception:  # noqa: BLE001
            has_any_at = False
        bite_unattributed = (
            group_id == self.group_b
            and not at_me
            and not mention_names
            and not has_any_at
            and parser.is_bite_like(text)
            and not parser.is_miss(text)
            and not parser.is_wait_notice(text)
            and not self._mentioned_uins(event)
            and not offering_mod.mentions_from_text(event.message_str or text)
        )
        unattributed_target = ""
        if bite_unattributed:
            # 没有任何 @：选一个等得最久、正在本群等咬钩的号收一次。
            # 任意 hub 可代收播报，按目标账号发送，跨 hub 共用下方去重键。
            unattributed_target = self._pick_unattributed_bite_owner(group_id)
            if not unattributed_target:
                return
            self._claim_account(unattributed_target)
            self._UIN.set(unattributed_target)
            # 广播咬钩的 claim 不能带目标号：第一条收完以后，选中号的 phase
            # 会变 cooldown，下一条副本可能改选另一个号；用不带目标的同一把
            # key 把后续副本全部挡住，保证一条播报只收一次。
            if not self._claim_event(
                f"broadcast_bite:{self._event_fingerprint(event, text, '')}",
                ttl=5.0, self_id=account, mid=mid,
            ):
                return

        # 诊断：钓鱼群里出现了咬钩类文本，但没有归属到任何本地号。
        # 不自动收竿（避免把别人的鱼认成自己的），只留证据，便于区分：
        # 提示根本没到、到了但路由失败、还是 phase 不对。
        if (
            group_id == self.group_b
            and not at_me
            and not bite_unattributed
            and parser.is_bite_like(text)
            and not parser.is_miss(text)
            and not parser.is_wait_notice(text)
        ):
            explicit_other = False
            at_ids: list[str] = []
            try:
                for comp in event.get_messages():
                    if isinstance(comp, At):
                        qq = str(comp.qq or "").strip()
                        at_ids.append(qq)
                        if qq.isdigit() and len(qq) >= 5 and qq not in self._local_uins():
                            explicit_other = True
            except Exception:  # noqa: BLE001
                pass
            if not explicit_other:
                diag(
                    "bite.unrouted",
                    "DEBUG",
                    uin=str(self._UIN.get() or "-"),
                    gid=group_id or "-",
                    mid=mid or "-",
                    at_ids=",".join(at_ids),
                    phase=self._state.get("phase"),
                    at_count=self._state.get("at_count"),
                    text_head=text[:100],
                )

        if group_id == self.group_b and (at_me or bite_unattributed):
            return await self._routed_bite(event, account, group_id, text, mid, at_me, unattributed_target)
