"""/fish 群控制台、状态文本、日志导出。"""
from __future__ import annotations

import re
import sys
import zipfile
from datetime import datetime
from pathlib import Path

from .config import PLUGIN_NAME
from .logutil import logger, log_sources, read_log_lines
from .state import ROOT


class ConsoleMixin:
    """Main 的控制台部分。"""

    def _console_allowed(self, event) -> bool:
        """控制台谁能用：本账号自己、账号 admin_qq、或全局 admin_ids。"""
        sender = str(event.get_sender_id() or "")
        try:
            self_id = str(event.get_self_id() or "")
        except Exception:
            self_id = ""
        if sender and sender == self_id:
            return True
        uin = str(self._UIN.get() or self._default_uin or "")
        extra = self._global_admin_ids() | self._admin_qq_for(uin)
        return sender in extra

    # 仅允许群内管理普通数值。账号、协议、文件路径及凭据只能在控制台维护。
    CONSOLE_LIMITS = {
        "max_casts": (0, 1000000), "stamina_cost": (1, 10000),
        "stamina_regen_seconds": (1, 86400), "bag_refresh_seconds": (30, 86400),
        "cast_interval_seconds": (1, 86400), "offering_min_stamina": (0, 10000),
    }

    def _status_text(self) -> str:
        s = self._state
        return (
            f"阶段: {s.get('phase')}\n"
            f"总开关: {self.enabled} / 干跑: {self.dry_run}\n"
            f"模式: {self.fishing_mode()} / 指令: {self.cast_command()}\n"
            f"体力: {s.get('stamina')} / 业力: {s.get('karma')} / 灵视: {s.get('spirit')}\n"
            f"本轮已抛竿: {s.get('casts')} / 上限 {self.max_casts}\n"
            f"群: {self.group_a} (需@) | {self.group_b} (不需@)\n"
            f"目标机器人: {self.game_bot}"
        )

    def status_text(self) -> str:
        return self._status_text()

    async def _run_console(self, sub: str) -> str:
        """执行一条 /fish 子命令，返回要回的话。"""
        if sub in ("export", "log"):
            path = self._export_logs()
            return f"日志已导出：\n{path}" if path else "导出失败，看日志里的报错"

        if sub == "on":
            self._set("enabled", True)
            return "总开关已打开"
        if sub == "off":
            self._set("enabled", False)
            return "总开关已关闭"
        if sub == "dry" or sub.startswith("dry "):
            arg = sub[3:].strip().lower()
            if arg not in ("on", "off", "开", "关"):
                return "干跑默认值请用 /fish dry on 或 /fish dry off，账号覆盖优先"
            flag = arg in ("on", "开")
            self._set("dry_run", flag)
            return f"全局干跑 = {flag}，当前账号干跑 = {self.dry_run}"
        if sub == "cast":
            ok = await self.cmd_cast(reason="manual.console.cast")
            return "已发抛竿" if ok else "抛竿没发出去（看日志）"
        if sub == "reel":
            ok = await self.cmd_reel(reason="manual.console.reel")
            return "已发收竿" if ok else "收竿没发出去（看日志）"
        if sub == "signin":
            ok = await self.cmd_signin(reason="manual.console.signin")
            return "已发签到" if ok else "签到没发出去（看日志）"
        if sub in ("鱼塘", "pond"):
            ok = await self.cmd_pond_upgrade(reason="manual.console.pond")
            amount = self.pond_upgrade_amount()
            return (
                f"已发「升级鱼塘 {amount}」" if ok else "升级鱼塘没发出去（看日志）"
            )
        if sub == "status":
            return self._status_text()
        if sub in ("clearhold", "解除幽影", "unstuck"):
            ok = self._clear_shade_hold(None, "manual.console")
            return (
                "已解除幽影等待，恢复自动发送"
                if ok
                else "当前没有幽影等待"
            )

        # 献祭统计：/fish 献祭 / /fish 献祭 3 / /fish 献祭 2026-10-25
        # /fish 是管理员最高指令，不受账号 offering_stats_enabled 开关限制
        command = sub.split(maxsplit=1)
        if command and command[0] in ("献祭", "offering", "offer"):
            book = self._offering_book()
            arg = command[1] if len(command) > 1 else ""
            try:
                if not arg:
                    return book.format_summary()
                if re.fullmatch(r"[0-9]{1,2}", arg):
                    return book.format_summary(days=int(arg))
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", arg):
                    return "请输入 1 至 30 天或 YYYY-MM-DD 日期"
                datetime.strptime(arg, "%Y-%m-%d")
                return book.format_summary(day=arg)
            except ValueError:
                return "请检查日期是否有效"
            except Exception as e:  # noqa: BLE001
                return f"统计失败：{type(e).__name__}: {e}"

        parts = sub.split()
        if parts and parts[0] in ("get", "set"):
            writing = parts[0] == "set"
            if len(parts) != (3 if writing else 2) or parts[1] not in self.CONSOLE_LIMITS:
                return "群内仅支持 /fish get 键 或 /fish set 键 整数，可用项：" + "、".join(self.CONSOLE_LIMITS)
            key = parts[1]
            if writing:
                low, high = self.CONSOLE_LIMITS[key]
                if not re.fullmatch(r"[0-9]{1,7}", parts[2]) or not low <= int(parts[2]) <= high:
                    return f"请输入 {low} 至 {high} 的整数"
                self._set(key, int(parts[2]))
                self._log_event(f"[配置] {key} = {int(parts[2])}")
            return f"{key} = {self._get(key, None)!r}"
        if sub == "accounts":
            lines = []
            for uin in self._all_uins():
                token = self._UIN.set(uin)
                try:
                    st = self._state
                    lines.append(
                        f"{uin}: 阶段={st.get('phase')} 体力={st.get('stamina')}/"
                        f"{st.get('stamina_max')} 抛竿={st.get('casts')}"
                    )
                finally:
                    self._UIN.reset(token)
            return "\n".join(lines) or "还没有账号"

        if sub == "config":
            keys = (
                "enabled", "dry_run", "max_casts", "stamina_cost",
                "stamina_regen_seconds",
                "bag_refresh_seconds", "cast_interval_seconds",
            )
            return "\n".join(f"{k} = {self._get(k, None)!r}" for k in keys)

        return (
            "用法：/fish status|on|off|dry on/off|cast|reel|signin|clearhold|export|"
            "accounts|献祭 [天数或日期]|config|get 键|set 键 整数"
        )

    def export_logs(self) -> str | None:
        path = self._export_logs()
        return str(path) if path else None

    def _export_logs(self, tail_lines: int = 1500) -> Path | None:
        """把状态、生效配置、pending/hold、原始消息和详细日志导出成文件。"""
        try:
            folder = ROOT / "data" / "exports"
            folder.mkdir(parents=True, exist_ok=True)
            stamp = f"{datetime.now():%Y%m%d_%H%M%S}"

            def redact(text: str) -> str:
                return re.sub(
                    r"(https?://[^\s?#]+)\?[^\s]*", r"\1?<redacted>", str(text or "")
                )

            out: list[str] = []
            out.append(f"# 导出时间：{datetime.now():%Y-%m-%d %H:%M:%S}")
            out.append(f"# 程序版本：{getattr(self, 'VERSION', 'unknown')}")
            out.append(f"# 平台：{sys.platform} / Python {sys.version.split()[0]}")
            out.append(f"# 根目录：{ROOT}")
            out.append(f"# 终端控制台级别：{self._get('log_level', 'INFO')}")
            out.append(f"# 日志文件级别：{self._get('log_file_level', 'DEBUG')}")
            out.append(
                "# 注意：本文件包含 QQ 号、群号和消息文本；token/Authorization/URL 查询串已脱敏。"
            )
            out.append("")

            out.append("=== 生效配置（账号覆盖优先） ===")
            account_keys = (
                "display_name",
                "item_use_enabled", "item_discard_enabled", "bait_dual_enabled",
                "enabled", "dry_run", "fishing_mode",
                "group_a", "group_b", "game_bot_qq", "admin_qq",
                "stamina_cost", "stamina_regen_seconds", "stamina_max",
                "karma_cap", "spirit_cap",
                "rotate_harvest_cd_minutes", "weave_stamina_cost",
                "custom_cast_command", "custom_trigger_stamina",
                "custom_cast_cost", "custom_interval_seconds", "custom_wait_bite",
                "starhole_charm_rotate", "starhole_charm_invert", "starhole_return_stamina",
                "pond_upgrade_enable", "pond_upgrade_amount",
                "offering_stats_enabled", "offering_skip_shade",
                "offering_custom_word",
                "stamina_overflow_enable", "stamina_overflow_max",
                "reel_use_library", "reel_use_random",
                "weave_harvest_cd_minutes",
            )
            for uin in self._all_uins():
                out.append(f"--- 账号 {uin} ---")
                for key in account_keys:
                    value = self._acc_get_for(uin, key, self._get(key, None))
                    out.append(
                        f"{key} = {value!r}  (来源={self._acc_source_for(uin, key)})"
                    )
                out.append("")

            out.append("=== 全局配置 ===")
            global_keys = (
                "max_casts", "cast_interval_seconds", "min_send_interval",
                "bag_refresh_seconds", "bait_retry_seconds",
                "bait_cast_timeout", "signin_times", "offering_min_stamina",
                "offering_record",
                "offering_auto_reply", "offering_use_best", "offering_keep_days",
                "offering_stats_enabled", "offering_skip_shade",
                "stamina_overflow_enable", "stamina_overflow_max",
                "weave_harvest_cd_minutes",
                "pond_upgrade_enable", "pond_upgrade_amount",
                "auto_install_ocr", "ocr_pip_index", "ocr_threads",
                "ocr_history_keep", "debug_save_bag",
                "webui_enable", "webui_host", "webui_port",
                "reel_library",
                "custom_sentence_map",
            )
            for key in global_keys:
                out.append(f"{key} = {self._get(key, None)!r}")
            out.append(f"log_level (终端控制台) = {self._get('log_level', 'INFO')!r}")
            out.append(f"webui_token = {'***' if self._get('webui_token', '') else '(空)'}")
            out.append("")

            out.append("=== 连接 ===")
            for hub in (getattr(self, "hubs", {}) or {}).values():
                try:
                    status = hub.status()
                except Exception as exc:  # noqa: BLE001
                    out.append(f"hub 读取失败：{type(exc).__name__}: {exc}")
                    continue
                out.append(
                    f"uin={status.get('uin')} endpoint={status.get('endpoint')} "
                    f"connected={status.get('connected')} self_id={status.get('self_id')}"
                )
            out.append("")

            out.append("=== 献祭 pending / hold ===")
            try:
                pending = self._offering_book().pending_snapshot()
            except Exception as exc:  # noqa: BLE001
                pending = []
                out.append(f"pending 读取失败：{type(exc).__name__}: {exc}")
            for row in pending:
                out.append(
                    f"pending group={row.get('group')} target={row.get('target')} "
                    f"variant={row.get('variant')} skipped={row.get('skipped')} "
                    f"age={row.get('age'):.1f}s tail={redact(str(row.get('prompt_tail') or ''))[-80:]}"
                )
            for uin in self._all_uins():
                hold = self.shade_hold_snapshot(uin)
                if hold:
                    out.append(
                        f"hold uin={uin} group={hold.get('group')} "
                        f"target={hold.get('target')} active={hold.get('active')} "
                        f"remaining={hold.get('remaining'):.1f}s "
                        f"prompt_tail={redact(str(hold.get('prompt_tail') or ''))[-80:]}"
                    )
            if not pending:
                out.append("pending: （空）")
            out.append("")

            out.append("=== 运行状态 ===")
            accounts = self._accounts or {"_default": self._state}
            skip = {"history", "items"}
            for uin, acc in accounts.items():
                out.append(f"--- 账号 {uin} ---")
                for key in sorted(acc):
                    if key in skip:
                        continue
                    value = acc[key]
                    if key in ("next_cast_at", "stamina_ts", "last_record_ts", "last_cast_ts", "bait_try_ts", "free_try_ts"):
                        if isinstance(value, (int, float)) and value:
                            value = f"{value} ({datetime.fromtimestamp(value):%Y-%m-%d %H:%M:%S})"
                    out.append(f"{key} = {value}")
                out.append("")

                out.append(f"=== 背包快照（账号 {uin}）===")
                for item in acc.get("items") or []:
                    out.append(
                        f"ID{item.get('id')} {item.get('name')} "
                        f"持有{item.get('held')}/{item.get('total')} "
                        f"栏={item.get('section')} 效果={item.get('effect')}"
                    )
                out.append("")

                out.append(f"=== 事件历史（账号 {uin}，最近 200 条）===")
                for entry in acc.get("history") or []:
                    ts = entry.get("ts")
                    when = datetime.fromtimestamp(ts).strftime("%m-%d %H:%M:%S") if ts else "--"
                    out.append(f"[{when}] {entry.get('text')}")
                out.append("")

            raw_messages = list(getattr(self, "_raw_messages", []) or [])
            if raw_messages:
                out.append("=== 最近原始消息（最近 100 条） ===")
                for msg in raw_messages[-100:]:
                    ts = datetime.fromtimestamp(float(msg.get("ts") or 0))
                    out.append(
                        f"[{ts:%m-%d %H:%M:%S}] uin={msg.get('uin')} "
                        f"gid={msg.get('gid')} sender={msg.get('sender')} "
                        f"mid={msg.get('mid')} at={msg.get('at_ids')} "
                        f"text={redact(str(msg.get('text') or ''))}"
                    )
                out.append("")

            # 附上本程序日志（含轮转文件），不再只保留含 "fishing" 的行
            try:
                log_path = ROOT / "logs" / "backend.log"
                lines = read_log_lines(log_path, limit=tail_lines * 2, max_files=6)
                keep = ("[fishing]", "[onebot]", "[webui]", "[standalone]", "evt=")
                hits = [ln for ln in lines if any(marker in ln for marker in keep)]
                out.append(f"=== 后端日志（最近 {tail_lines} 行，含轮转） ===")
                out.extend(hits[-tail_lines:])
            except Exception as e:  # noqa: BLE001
                out.append(f"# 读取后端日志失败：{type(e).__name__}: {e}")

            # 长期保留的收益/献祭日志
            try:
                sources = log_sources(ROOT / "logs" / "backend.log")
                for label, key in (("收益日志（永久）", "profit"),
                                   ("献祭日志（7天）", "offering")):
                    lines = read_log_lines(sources[key], limit=tail_lines, max_files=6)
                    out.append(f"=== {label}（最近 {tail_lines} 行） ===")
                    out.extend(lines)
            except Exception as e:  # noqa: BLE001
                out.append(f"# 读取收益/献祭日志失败：{type(e).__name__}: {e}")

            body = redact("\n".join(out))
            body = re.sub(r"(?im)(authorization\s*[:=]\s*)[^\r\n]+", r"\1***", body)
            body = re.sub(r"""(?i)(\b(?:webui_token|access_token|token|password|passwd|cookie)\b["']?\s*[:=]\s*)("[^"\n]*"|'[^'\n]*'|[^\s,;]+)""", r"\1***", body)
            path = folder / f"fishing_{stamp}.zip"
            with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr(f"fishing_{stamp}.log", body)

            logger.info(f"[{PLUGIN_NAME}] 日志已导出：{path}")
            return path
        except Exception as e:  # noqa: BLE001
            logger.exception(f"[{PLUGIN_NAME}] 导出日志失败: {e}")
            return None
