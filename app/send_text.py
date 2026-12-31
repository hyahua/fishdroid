"""共享文本发送核心：WebUI /api/action 与群指令 /发送 共用。

只依赖 Main 的配置/发送方法，不依赖 aiohttp，方便群指令直接调用。
"""
from __future__ import annotations

import re
from typing import Any

from .logutil import logger


def truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in ("1", "true", "yes", "on", "是")


def resolve_send_group(plugin, raw: Any) -> str:
    """把 群A/群B/数字群号 解析成实际群号。"""
    text = str(raw or "").strip()
    key = text.lower().replace(" ", "")
    if key in ("a", "群a", "group_a", "groupa"):
        group_id = str(plugin.group_a or "")
        if not group_id:
            raise ValueError("该账号没有配置群 A")
        return group_id
    if key in ("b", "群b", "group_b", "groupb"):
        group_id = str(plugin.group_b or "")
        if not group_id:
            raise ValueError("该账号没有配置群 B")
        return group_id
    if text.startswith("群"):
        text = text[1:].strip()
    if not text.isdigit() or not (5 <= len(text) <= 15):
        raise ValueError("发送群要填群 A / 群 B，或 5–15 位数字群号")
    return text


def normalize_targets(raw: Any, default_uin: str = "") -> list[str]:
    """把 uins/uin 统一成去重后的账号列表。"""
    targets: list[str] = []
    if isinstance(raw, list):
        targets = [str(item).strip() for item in raw if str(item).strip()]
    elif isinstance(raw, str):
        targets = [item for item in re.split(r"[,，\s]+", raw) if item]
    elif raw:
        targets = [str(raw).strip()]
    else:
        targets = [str(default_uin or "").strip()]
    targets = list(dict.fromkeys(targets))
    if not targets:
        raise ValueError("请至少选择一个账号")
    return targets


async def send_text_multi(
    plugin,
    targets: list[str],
    text: Any,
    group_raw: Any,
    with_at: Any = False,
    reason: str = "manual.send",
) -> dict[str, Any]:
    """让多个账号发送同一文本，逐账号汇总结果。

    请求级错误（空账号/未知账号/空内容/非法群号）抛 ValueError；
    账号级失败（停用/干跑/幽影 hold/协议端失败）放进 results，不影响其他账号。
    """
    targets = list(dict.fromkeys(str(x).strip() for x in targets if str(x).strip()))
    if not targets:
        raise ValueError("请至少选择一个账号")

    local = set(plugin._local_uins())
    unknown = [target for target in targets if target not in local]
    if unknown:
        raise ValueError("没有这个账号：" + "、".join(unknown))

    content = str(text or "").strip()
    if not content:
        raise ValueError("消息内容不能为空")
    if len(content) > 1000:
        raise ValueError("消息太长（最多 1000 字）")

    group_key = str(group_raw or "").strip().lower().replace(" ", "")
    if group_key not in (
        "a", "群a", "group_a", "groupa",
        "b", "群b", "group_b", "groupb",
    ):
        # 固定群号先校验一次，避免所有账号都失败才报错
        resolve_send_group(plugin, group_raw)

    want_at = truthy(with_at)
    results: list[dict[str, Any]] = []
    for target in targets:
        token = plugin._UIN.set(target)
        try:
            try:
                group_id = resolve_send_group(plugin, group_raw)
            except ValueError as exc:
                results.append({
                    "uin": target, "ok": False, "error": str(exc),
                })
                continue
            if plugin._shade_hold_active(target, group_id=group_id):
                results.append({
                    "uin": target, "ok": False,
                    "error": "幽影等待中，已暂停发送",
                })
                continue
            at = want_at and not content.startswith("@")
            if (reason == "manual.webui.send_message" and content == "抛竿"
                    and group_id == plugin.group_b and plugin.fishing_mode() == "invert"):
                # 保留消息框原文和 @ 选择，不追加模式技能。其他群的代发不接管本号排期。
                ok = await plugin._dispatch_cast(content, None, reason, with_at=at)
            else:
                ok = await plugin._send(
                    group_id, content, with_at=at, reason=reason,
                )
            row = {
                "uin": target, "ok": bool(ok),
                "group": group_id, "with_at": at,
            }
            if not ok:
                if not plugin.enabled:
                    row["error"] = "账号总开关关闭"
                elif plugin.dry_run:
                    row["error"] = "干跑模式，未实际发送"
                else:
                    row["error"] = "发送失败（协议端未连接/被拦截）"
            results.append(row)
        except Exception as exc:  # noqa: BLE001
            logger.exception(
                f"[send] 账号 {target} 发消息失败: {type(exc).__name__}: {exc}"
            )
            results.append({
                "uin": target, "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
            })
        finally:
            plugin._UIN.reset(token)

    sent = sum(1 for row in results if row.get("ok"))
    first = results[0] if results else {}
    payload: dict[str, Any] = {
        "ok": sent > 0,
        "action": "send_message",
        "uin": first.get("uin", targets[0]),
        "group": first.get("group"),
        "with_at": first.get("with_at", want_at),
        "results": results,
        "sent": sent,
        "total": len(results),
    }
    if sent == 0:
        payload["error"] = "全部账号发送失败"
    logger.info(
        f"[send] evt=send.manual reason={reason} "
        f"uins={','.join(targets)} sent={sent}/{len(results)}"
    )
    return payload
