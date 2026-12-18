"""群指令：`/发送`、`/切换` 与「句子=指令」映射。

硬规则：
  · 只有管理员能触发管理员指令（`_console_allowed`：账号 admin_qq ∪ 全局 admin_ids）
  · 直接 `/发送`、`/切换` 只在白名单群；自定义句子（`句子=指令`）全群可触发
  · 非管理员/无权限：不执行、不回复、不报错，只留 DEBUG 日志
  · 多账号同群会各收到一份同一条消息，用逻辑指纹去重，只执行一次
  · QQ 参数支持 `@s`（当前账号）、`@a`（控制台所有账号）、`111,222`（指定列表）

配置（全局 `custom_sentence_map`，一行一条）：

    沉睡吧，我期待与你的再见=切换 [QQ号] 倒转 关;回复:晚安，做个好梦

  · `指令:` 前缀可省；`;回复:` / `|回复:` 可省
  · `[QQ号]` / `［QQ号］` 替换为当前处理这条消息的机器人号
  · 整句精确匹配（trim 后相等），不做包含/正则
  · 新写法（不带 `指令:`）不写回复词时默认不额外回复；
    旧写法 `指令:切换 ...` 保留原来的默认切换提示
"""

from __future__ import annotations

import re

from .components import Plain
from .logutil import logger
from .modes import MODE_LABELS, normalize_mode
from .send_text import send_text_multi

QQ_PLACEHOLDER = re.compile(r"[\[［]\s*QQ号\s*[\]］]")
SWITCH_RE = re.compile(r"^[\/／]?\s*切换(?:模式)?(?:\s+(.*))?$", re.S)
SEND_RE = re.compile(r"^[\/／]?\s*发送(?:\s+(.*))?$", re.S)
GROUP_TOKEN_RE = re.compile(r"^(?:群(?:[ABab]|\d{5,15})|\d{5,15})$")

ENABLE_WORDS = {"开", "开启", "打开", "启用", "on", "true", "1"}
DISABLE_WORDS = {"关", "关闭", "关掉", "停", "停用", "停止", "off", "false", "0"}

SELF_TARGETS = {"@s", "＠s", "@self", "＠self", "@自己", "＠自己"}
ALL_TARGETS = {"@a", "＠a", "@all", "＠all", "@全部", "＠全部"}


def is_targets_token(token: str) -> bool:
    """QQ 参数：@s / @a / 111,222 三种形态。"""
    value = str(token or "").strip()
    if not value:
        return False
    if value.lower() in SELF_TARGETS or value.lower() in ALL_TARGETS:
        return True
    parts = [p.strip() for p in re.split(r"[,，]", value) if p.strip()]
    return bool(parts) and all(
        p.isascii() and p.isdigit() and 3 <= len(p) <= 12 for p in parts
    )


def expand_targets(token: str, current: str, all_uins) -> list[str] | None:
    """把 @s/@a/QQ列表展开成账号列表；非法返回 None。"""
    value = str(token or "").strip()
    low = value.lower()
    current = str(current or "")
    if low in SELF_TARGETS:
        return [current] if current else []
    if low in ALL_TARGETS:
        return list(dict.fromkeys(str(u) for u in (all_uins or []) if str(u)))
    if not value:
        return []
    parts = [p.strip() for p in re.split(r"[,，]", value) if p.strip()]
    out: list[str] = []
    for part in parts:
        plow = part.lower()
        if plow in SELF_TARGETS:
            if current:
                out.append(current)
            continue
        if plow in ALL_TARGETS:
            out.extend(str(u) for u in (all_uins or []) if str(u))
            continue
        if not (part.isascii() and part.isdigit()) or not (3 <= len(part) <= 12):
            return None
        out.append(part)
    return list(dict.fromkeys(out))

HELP_TEXT = (
    "用法：/切换 <QQ号|@s|@a|111,222> <模式> [开|关]；"
    "例如 /切换 @s 倒转 关、/切换 @a 轮转"
)
SEND_HELP_TEXT = (
    "用法：/发送 <QQ号|@s|@a|111,222> [@]内容 [群号]；"
    "例如 /发送 @s @你好、/发送 @a 你好、/发送 111,222 你好 群987654"
)


def parse_sentence_map(raw: object) -> dict[str, dict]:
    """解析多行「句子=指令[:…];回复:…」。

    返回 {句子: {command, reply, legacy}}：
      · legacy=True 表示旧写法带 `指令:`，保留默认切换提示；
      · 新写法默认不额外回复。
    """
    out: dict[str, dict] = {}
    for line in str(raw or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" in line:
            sentence, rhs = line.split("=", 1)
        elif "＝" in line:
            sentence, rhs = line.split("＝", 1)
        else:
            continue
        sentence = sentence.strip()
        rhs = rhs.strip()
        if not sentence or not rhs:
            continue
        reply = ""
        parts = re.split(r"[;；]\s*回复\s*[:：]|\|\s*回复\s*[:：]", rhs, maxsplit=1)
        if len(parts) == 2:
            rhs, reply = parts[0].strip(), parts[1].strip()
        legacy = bool(re.match(r"^指令\s*[:：]", rhs))
        rhs = re.sub(r"^指令\s*[:：]\s*", "", rhs).strip()
        if not rhs:
            continue
        out.setdefault(sentence, {
            "command": rhs,
            "reply": reply,
            "legacy": legacy,
        })
    return out


def parse_send_command(text: str) -> dict | None:
    """解析 `/发送 QQ号 [@]内容 [群号]`。

    · @ 紧贴内容开头时表示“@游戏机器人”，解析后从内容里去掉；
    · 群号可写 `群A`/`群B`/`群123456`/`123456`；省略表示当前群；
    · 内容可以含空格；末尾纯数字若像群号会被当成群号（可用 `群` 前缀消歧）。
    """
    m = SEND_RE.match(str(text or "").strip())
    if not m:
        return None
    body = (m.group(1) or "").strip()
    if not body:
        return None
    parts = body.split(None, 1)
    target = parts[0].strip()
    if not is_targets_token(target):
        return None
    rest = parts[1].strip() if len(parts) > 1 else ""
    group = ""
    if rest:
        tail = rest.rsplit(None, 1)
        if len(tail) == 2 and tail[0].strip() and GROUP_TOKEN_RE.fullmatch(tail[1]):
            group = tail[1]
            rest = tail[0].strip()
    if not rest:
        return None
    with_at = False
    if rest.startswith(("@", "＠")):
        with_at = True
        rest = rest[1:].lstrip()
    if not rest:
        return None
    return {
        "uin": target,
        "text": rest,
        "group": group,
        "with_at": with_at,
    }


def split_command(command: str) -> tuple[str, str]:
    """去掉可选 /，返回 (指令头小写, 余下参数)。"""
    body = re.sub(r"^[\/／]\s*", "", str(command or "").strip()).strip()
    if not body:
        return "", ""
    parts = body.split(None, 1)
    return parts[0].lower(), (parts[1].strip() if len(parts) > 1 else "")



def parse_switch_args(text: str) -> tuple[str, str, bool | None] | None:
    """解析切换参数：QQ 号与模式两种顺序都认；返回 (uin, mode, enable|None)。"""
    uin = ""
    mode = ""
    enable: bool | None = None
    for token in str(text or "").split():
        low = token.strip().lower()
        if not low:
            continue
        if low in ENABLE_WORDS:
            enable = True
            continue
        if low in DISABLE_WORDS:
            enable = False
            continue
        if not uin and is_targets_token(token):
            uin = token
            continue
        canonical = normalize_mode(low)
        if canonical and not mode:
            mode = canonical
            continue
        return None
    if not uin:
        return None
    if not mode and enable is None:
        return None
    return uin, mode, enable


def default_reply(uin: str, mode: str, enable: bool | None) -> str:
    label = MODE_LABELS.get(mode, mode)
    if mode and enable is None:
        return f"已切换 {uin} → {label}"
    if mode and enable is True:
        return f"已切换 {uin} → {label}，已启用"
    if mode and enable is False:
        return f"已切换 {uin} → {label}，已停用"
    return f"已启用 {uin}" if enable else f"已停用 {uin}"


class CommandMixin:
    """挂在 Main 上；messages.py 在白名单判断之后调用 handle_text_command。"""

    def _command_seen(self, event, group_id: str, text: str, ttl: float = 10.0) -> bool:
        """跨账号去重：同一条逻辑指令只让一个 hub 副本执行。

        不能按 message_id：各协议实例给同一条群消息分配的 id 不同。
        用「群 + 发送者 + 归一化文本」做进程级 claim；同一句话 10 秒内只执行一次。
        """
        sender = str(event.get_sender_id() or "")
        try:
            mid = str(event.message_obj.message_id or "")
        except Exception:  # noqa: BLE001
            mid = ""
        key = f"cmd:{group_id}:{sender}:{self._normalize_event_text(event, text)}"
        return self._claim_event(
            key, ttl=ttl, self_id=str(event.get_self_id() or ""), mid=mid
        )

    def _allowed_as(self, event, uin: str) -> bool:
        """按目标账号的管理员名单校验（群指令操作谁，就按谁的 admin_qq 算）。"""
        token = self._UIN.set(str(uin or ""))
        try:
            return self._console_allowed(event)
        finally:
            self._UIN.reset(token)

    async def _reply_as(self, group_id: str, uin: str, text: str) -> bool:
        """用指定账号发回复；群指令调用方默认传触发消息的账号。"""
        target = str(uin or "")
        if not target:
            return False
        if self._shade_hold_active(target, group_id=group_id):
            self._log_event(
                "[献祭] 幽影等待中，暂停指令回复",
                uin=target,
                gid=group_id,
            )
            return False
        token = self._UIN.set(target)
        try:
            ok = await self._send_chain(group_id, [Plain(text)], uin=target)
            if ok:
                self._reel_side_effect(text, group_id)
            else:
                logger.warning(f"[command] uin={target} 回复发送失败")
            return bool(ok)
        except Exception as exc:  # noqa: BLE001
            logger.error(f"[command] uin={target} 回复失败：{type(exc).__name__}: {exc}")
            return False
        finally:
            self._UIN.reset(token)

    async def _switch_command(self, event, group_id: str, mid: str,
                              command: str, raw_trigger: str,
                              reply_override: str = "",
                              legacy: bool = True) -> bool:
        """执行 /切换；legacy=True 时保留默认“已切换”回复。"""
        m = SWITCH_RE.match(command)
        if not m:
            if self._allowed_as(event, str(self._UIN.get() or "")):
                await self._reply(event, HELP_TEXT)
            return True
        parsed = parse_switch_args(m.group(1) or "")
        current = str(self._UIN.get() or "")
        if not parsed:
            if self._allowed_as(event, current):
                await self._reply(event, HELP_TEXT)
            return True
        token, mode, enable = parsed
        local = self._local_uins()
        targets = expand_targets(token, current, sorted(local))
        if targets is None or not targets:
            await self._reply(event, HELP_TEXT)
            return True

        # 权限按“目标号”的管理员名单算：操作谁，就按谁的 admin_qq
        if not all(self._allowed_as(event, uin) for uin in targets):
            logger.debug("[command] 非管理员触发被忽略")
            return False
        if not self._command_seen(event, group_id, raw_trigger):
            return True

        unknown = [uin for uin in targets if uin not in local]
        if unknown:
            await self._reply(event, "没有这个账号：" + "、".join(unknown))
            return True

        answers: list[str] = []
        for uin in targets:
            try:
                if mode:
                    await self.switch_mode(uin, mode)
                if enable is not None:
                    self._set_account_override(uin, "enabled", bool(enable))
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[command] 切换失败：{type(exc).__name__}: {exc}")
                await self._reply_as(group_id, current, f"切换 {uin} 失败：{exc}")
                continue
            if legacy:
                answers.append(default_reply(uin, mode, enable))
            self._log_event(
                "[指令] 切换完成",
                evt="command.switch",
                uin=uin,
                target=uin,
                mode=mode or "-",
                enabled=(None if enable is None else int(bool(enable))),
                gid=group_id,
                mid=mid or "-",
                reply="-",
            )

        answer = reply_override or "\n".join(answers)
        if answer:
            await self._reply_as(group_id, current, answer)
        return True

    async def _send_command(self, event, group_id: str, mid: str,
                            command: str, raw_trigger: str,
                            reply_override: str = "") -> bool:
        """执行 /发送 QQ号 [@]内容 [群号]；成功默认不回复。"""
        parsed = parse_send_command(command)
        current = str(self._UIN.get() or "")
        if not parsed:
            if self._allowed_as(event, current):
                await self._reply(event, SEND_HELP_TEXT)
            return True

        local = self._local_uins()
        targets = expand_targets(parsed["uin"], current, sorted(local))
        if targets is None or not targets:
            if self._allowed_as(event, current):
                await self._reply(event, SEND_HELP_TEXT)
            return True
        if not all(self._allowed_as(event, uin) for uin in targets):
            logger.debug("[command] 非管理员触发 /发送 被忽略")
            return False
        if not self._command_seen(event, group_id, raw_trigger):
            return True
        unknown = [uin for uin in targets if uin not in local]
        if unknown:
            await self._reply(event, "没有这个账号：" + "、".join(unknown))
            return True

        dest = parsed["group"] or group_id
        try:
            payload = await send_text_multi(
                self,
                targets,
                parsed["text"],
                dest,
                parsed["with_at"],
                reason="manual.group.send",
            )
        except ValueError as exc:
            await self._reply(event, f"发送失败：{exc}")
            return True

        if not payload.get("sent"):
            first = (payload.get("results") or [{}])[0]
            detail = first.get("error") or payload.get("error") or "发送失败"
            await self._reply(event, f"发送失败：{detail}")
            return True

        if reply_override:
            await self._reply_as(group_id, current, reply_override)
        self._log_event(
            f"[指令] 发送到群 {dest}（{','.join(targets)}）",
            evt="command.send",
            uin=current,
            target=",".join(targets),
            gid=dest,
            mid=mid or "-",
            with_at=parsed["with_at"],
            reply=reply_override or "-",
        )
        return True

    async def _mapped_other(self, event, group_id: str, mid: str, sender: str,
                            head: str, rest: str, raw_trigger: str,
                            reply_override: str = "") -> bool:
        """/fish、/收益、/祭品 等映射；权限与去重已在调用方处理。"""
        current = str(self._UIN.get() or "")
        if head == "fish":
            sub = rest.lower()
            if sub in ("export", "log"):
                path = self._export_logs()
                if path and await self._send_log_file(event, path):
                    result = ""
                elif path:
                    result = f"文件没发出去，日志在：\n{path}"
                else:
                    result = "导出失败，看日志里的报错"
            else:
                result = await self._run_console(sub)
            if result:
                await self._reply_as(group_id, current, result)
        elif head == "收益":
            await self._queue_profit(group_id, sender, rest, mid)
        elif head in ("祭品", "献祭", "offering", "offer"):
            await self._queue_stats(group_id, sender)
        else:
            await self._reply_as(group_id, current, f"未知指令：{head}")
            return True

        if reply_override:
            await self._reply_as(group_id, current, reply_override)
        self._log_event(
            f"[指令] 执行 {head}",
            evt="command.mapped",
            uin=current,
            gid=group_id,
            mid=mid or "-",
            command=raw_trigger[:120],
            reply=reply_override or "-",
        )
        return True

    async def handle_text_command(self, event, text: str, whitelisted: bool) -> bool:
        """命中并处理了指令返回 True；不是指令/无权限返回 False（继续走原消息流程）。"""
        raw = str(text or "").strip()
        if not raw:
            return False
        # 纯文本开头的 @机器人 也要能识别直接 /发送、/切换
        if raw.startswith(("@", "＠")):
            normalized = self._normalize_event_text(event, raw)
            if normalized.startswith(("/", "／")):
                raw = normalized

        group_id = str(event.get_group_id() or "")
        try:
            mid = str(event.message_obj.message_id or "")
        except Exception:  # noqa: BLE001
            mid = ""
        current = str(self._UIN.get() or "")

        # 直接 /发送、/切换：仍只在白名单群
        if whitelisted:
            if SEND_RE.match(raw):
                return await self._send_command(event, group_id, mid, raw, raw)
            if SWITCH_RE.match(raw):
                return await self._switch_command(
                    event, group_id, mid, raw, raw, legacy=True
                )

        # 句子映射：全群可触发；执行时仍按映射到的指令校验权限
        mapping = parse_sentence_map(self._get("custom_sentence_map", ""))
        item = mapping.get(raw)
        if not item:
            if whitelisted and getattr(self, "plugins", None) and "on_command" in self.plugins.subs:
                return await self._plugin_command(current, event, group_id, raw)
            return False
        command = QQ_PLACEHOLDER.sub(current, item["command"])
        reply_override = QQ_PLACEHOLDER.sub(current, item["reply"])
        head, rest = split_command(command)

        if head == "发送":
            return await self._send_command(
                event, group_id, mid, command, raw, reply_override
            )
        if head in ("切换", "切换模式"):
            return await self._switch_command(
                event, group_id, mid, command, raw, reply_override,
                legacy=bool(item.get("legacy")),
            )

        # 收益由目标账号校验并去重，避免非目标副本抢占本号指令。
        if head == "收益" and not reply_override:
            await self._queue_profit(group_id, str(event.get_sender_id() or ""), rest, mid)
            return True

        # 自定义回复仍要求管理员权限。
        if head not in ("祭品", "献祭", "offering", "offer"):
            if not self._allowed_as(event, current):
                logger.debug("[command] 非管理员触发被忽略")
                return False
        if not self._command_seen(event, group_id, raw):
            return True
        return await self._mapped_other(
            event, group_id, mid, str(event.get_sender_id() or ""),
            head, rest, raw, reply_override,
        )
