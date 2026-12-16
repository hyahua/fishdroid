"""独立入口：读配置 → 起 OneBotHub → 组装 Main → 启动调度与控制台。"""
from __future__ import annotations

import asyncio
import os
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
# 自带 runtime 的 OCR 依赖在 runtime/site-packages（不在解释器默认路径里）。
# start.bat 会设 PYTHONPATH；这里再兜一层，绕开启动脚本直接起 python 时也不瞎。
_ocr_sp = ROOT / "runtime" / "site-packages"
if _ocr_sp.is_dir() and str(_ocr_sp) not in sys.path:
    sys.path.append(str(_ocr_sp))

from app.config import load_json, load_standalone, schema_defaults
from app.event import OneBotEvent
from app.logutil import logger, set_console_level, setup_logging
from app.onebot import OneBotHub


async def _retention_loop(plugin) -> None:
    """按内容保留日志/本地缓存；不碰 QQ 数据库。"""
    from app import retention

    while True:
        try:
            await asyncio.to_thread(retention.run_retention, plugin)
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"[retention] 周期清理失败：{type(exc).__name__}: {exc}")
        await asyncio.sleep(300)


def _group_names_from_response(res: Any, wanted: set[str]) -> dict[str, str]:
    """从 get_group_list / get_group_info 的回执里取 群号 → 群名。"""
    data = res.get("data") if isinstance(res, dict) else None
    if isinstance(data, dict):
        rows = [data]
    elif isinstance(data, list):
        rows = data
    else:
        return {}
    out: dict[str, str] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        gid = str(row.get("group_id") or row.get("group") or "").strip()
        name = str(row.get("group_name") or row.get("name") or "").strip()
        if gid and gid in wanted and name:
            out[gid] = name
    return out


async def _fetch_group_names(hub: Any, uin: str, gids: set[str]) -> dict[str, str]:
    """先拉整份群列表；协议端不支持时逐个 get_group_info 兜底。"""
    wanted = {str(g) for g in gids if str(g)}
    if not wanted:
        return {}
    names: dict[str, str] = {}
    try:
        res = await hub.send_action(
            "get_group_list", {}, self_id=str(uin), timeout=5
        )
        names.update(_group_names_from_response(res, wanted))
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"[account] uin={uin} 取群列表失败：{type(exc).__name__}: {exc}")
    for gid in sorted(wanted - set(names)):
        try:
            res = await hub.send_action(
                "get_group_info",
                {"group_id": int(gid) if gid.isdigit() else gid},
                self_id=str(uin),
                timeout=4,
            )
            names.update(_group_names_from_response(res, {gid}))
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"[account] uin={uin} 取群 {gid} 名称失败：{type(exc).__name__}: {exc}")
    return names


async def _refresh_nicknames(plugin, hubs: dict[str, Any]) -> None:
    """持续取 QQ 昵称 + 各钓鱼群群名片：献祭/咬钩只 @ 名字时靠它认人。

    连接后读取昵称和群名片，缺失时每 30 秒重试，成功后每 10 分钟刷新。
    """
    last_ok: dict[tuple[str, str], float] = {}
    last_names: dict[str, float] = {}
    fail_until: dict[tuple[str, str], float] = {}

    def groups_for(uin: str, st: dict[str, Any]) -> set[str]:
        groups = {
            str(plugin._acc_get_for(uin, "group_a", plugin._get("group_a", "")) or ""),
            str(plugin._acc_get_for(uin, "group_b", plugin._get("group_b", "")) or ""),
        }
        groups |= {str(g) for g in (st.get("fishing_groups") or [])}
        groups.discard("")
        return groups

    while True:
        now = time.time()
        # 正常情况下 plugin.hubs 是 dict；某些热重启/测试构造里可能是 list。
        # 这里用启动参数 hubs 兜底，避免昵称/群名片刷新任务启动即崩。
        hubs_map = getattr(plugin, "hubs", None)
        if not isinstance(hubs_map, dict):
            hubs_map = hubs
        for uin, hub in list(hubs_map.items()):
            try:
                if not hub.status().get("connected"):
                    continue
                if str(uin) not in plugin._accounts:
                    from app.state import new_account_state

                    plugin._accounts[str(uin)] = new_account_state()
                st = plugin._accounts[str(uin)]
                # 等咬钩期间不要把元数据查询塞进同一个 OneBot 动作队列：
                # 慢查询会排在收竿指令前面，造成用户看到的“咬钩了却不收竿”。
                if str(st.get("phase") or "") == "wait_bite":
                    continue
                gids = groups_for(str(uin), st)
                names = st.setdefault("group_names", {})
                if not isinstance(names, dict):
                    names = {}
                    st["group_names"] = names
                missing = {gid for gid in gids if not names.get(gid)}
                names_ts = float(last_names.get(str(uin)) or 0)
                key_names = ("names", str(uin))
                if now >= float(fail_until.get(key_names) or 0) and (
                    (missing and now - names_ts >= 120)
                    or (not missing and now - names_ts >= 1800)
                ):
                    fetched = await _fetch_group_names(hub, str(uin), gids)
                    last_names[str(uin)] = now
                    changed = False
                    for gid, name in fetched.items():
                        if names.get(gid) == name:
                            continue
                        names[gid] = name
                        changed = True
                        logger.info(f"[account] uin={uin} 群{gid} 名称：{name}")
                    if changed:
                        plugin._save_state(force=True)
                    if any(not names.get(gid) for gid in gids):
                        fail_until[key_names] = now + 300
                    else:
                        fail_until.pop(key_names, None)

                key_nick = (str(uin), "")
                # 昵称只在缺失时取一次；已有昵称不再周期刷新。群名片/名单才是
                # 路由主依据，避免弱服务器每 10 分钟因 get_login_info 超时卡住。
                if now >= float(fail_until.get(key_nick) or 0) and not st.get("nickname"):
                    try:
                        res = await hub.send_action(
                            "get_login_info", {}, self_id=str(uin), timeout=5
                        )
                        data = (res or {}).get("data") or {}
                        if not isinstance(data, dict):
                            data = {}
                        nick = str(data.get("nickname") or "").strip()
                        if nick:
                            changed = st.get("nickname") != nick
                            st["nickname"] = nick
                            last_ok[key_nick] = now
                            fail_until.pop(key_nick, None)
                            if changed:
                                plugin._save_state(force=True)
                                logger.info(f"[account] uin={uin} 昵称：{nick}")
                        else:
                            last_ok[key_nick] = now
                    except Exception as exc:  # noqa: BLE001
                        logger.debug(f"[account] uin={uin} 昵称获取失败：{exc}")
                        last_ok[key_nick] = now
                        fail_until[key_nick] = now + 1800

                cards = st.setdefault("group_cards", {})
                if not isinstance(cards, dict):
                    cards = {}
                    st["group_cards"] = cards
                for gid in gids:
                    key = (str(uin), gid)
                    # 群名片只补缺，不做 10 分钟周期刷新：弱服务器上
                    # get_group_member_info 超时会阻塞同一 OneBot 动作队列，
                    # 把收竿/上供排在后面。名片基本不变，缓存足够用。
                    if cards.get(gid):
                        continue
                    if now < float(fail_until.get(key) or 0):
                        continue
                    if now - float(last_ok.get(key) or 0) < 60:
                        continue
                    try:
                        params = {
                            "group_id": int(gid) if gid.isdigit() else gid,
                            "user_id": int(uin) if str(uin).isdigit() else str(uin),
                        }
                        res = await hub.send_action(
                            "get_group_member_info", params,
                            self_id=str(uin), timeout=3,
                        )
                        data = (res or {}).get("data") or {}
                        if not isinstance(data, dict):
                            data = {}
                        name = str(data.get("card") or "").strip()
                        if not name:
                            name = str(data.get("nickname") or "").strip()
                        last_ok[key] = now
                        fail_until.pop(key, None)
                        if name and cards.get(gid) != name:
                            cards[gid] = name
                            plugin._save_state(force=True)
                            logger.info(f"[account] uin={uin} 群{gid} 名片：{name}")
                    except Exception as exc:  # noqa: BLE001
                        last_ok[key] = now
                        fail_until[key] = now + 900
                        logger.debug(f"[account] uin={uin} 群{gid} 名片获取失败：{exc}")
                    # 远端玩家可能只以 @群名片 出现：提前缓存群成员名单，
                    # 献祭提示里的名字才能落到真实 QQ 上（成功 30 分钟/失败 60 秒节流）
                    try:
                        plugin._ensure_roster_refresh(gid)
                    except Exception as exc:  # noqa: BLE001
                        logger.debug(f"[offer] 群{gid} 名单刷新调度失败：{exc}")
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"[account] uin={uin} 昵称/名片刷新出错：{exc}")
        await asyncio.sleep(10)


async def _start_hub_with_retry(hub, attempts: int = 20) -> None:
    """自重启时旧进程端口可能还没完全释放：给 hub 一点重试时间。"""
    last: Exception | None = None
    for i in range(max(1, attempts)):
        try:
            await hub.start()
            return
        except RuntimeError as exc:
            last = exc
            if i >= attempts - 1:
                raise
            await asyncio.sleep(0.5)
    if last is not None:
        raise last


async def _run() -> None:
    standalone = load_standalone(ROOT / "config" / "standalone.json")
    plugin_conf = load_json(
        ROOT / "config" / "plugin.json", schema_defaults(ROOT / "app" / "_conf_schema.json")
    )
    # log_level 只影响终端控制台显示；logs/backend.log 永远 DEBUG
    set_console_level(plugin_conf.get("log_level", "INFO"))

    from app.main import Main

    entries = standalone.get("onebot") or []
    if not entries:
        # 安卓端（fish-droid）首次启动没有账号：仍要起 WebUI 供用户在账号页添加。
        logger.warning("standalone.json 里没有 onebot 配置，仅启动 WebUI（可在账号页添加账号）")

    hubs: dict[str, OneBotHub] = {}
    used_ports: set[int] = set()
    for entry in entries:
        uin = str(entry.get("uin") or "")
        if not uin:
            continue
        if uin in hubs:
            raise SystemExit(f"standalone.json 里账号 {uin} 重复")
        port = int(entry.get("port") or 6199)
        for other_uin, other in hubs.items():
            if other.port == port:
                raise SystemExit(
                    f"standalone.json 里端口 {port} 被账号 {other_uin} 和 {uin} 同时使用"
                )
        used_ports.add(port)
        hubs[uin] = OneBotHub(
            uin=uin,
            host=str(entry.get("host") or "127.0.0.1"),
            port=port,
            path=str(entry.get("path") or "/ws"),
            token=str(entry.get("token") or ""),
            http_url=str(entry.get("http_url") or ""),
            http_token=str(entry.get("http_token") or ""),
        )

    if not hubs:
        # 同上：安卓端首次启动允许零账号，仅 WebUI 供添加。
        logger.warning("没有可用的 onebot 账号（缺 uin 或列表为空），仅启动 WebUI")

    plugin = Main(hubs, plugin_conf)

    # Register every configured OneBot account and restrict scheduling to them.
    # State for accounts whose protocol endpoint was removed stays in state.json but is
    # no longer scheduled (so it can never be sent through another hub).
    from app.state import new_account_state

    for uin in hubs:
        plugin._claim_account(uin)
        if uin not in plugin._accounts:
            plugin._accounts[uin] = new_account_state()
    plugin._active_uins = set(hubs)
    if hubs and plugin._default_uin not in hubs:
        plugin._default_uin = next(iter(hubs))
    plugin._save_state(force=True)
    if real_uins := [k for k in hubs if k]:
        logger.info(f"[standalone] 活跃账号: {', '.join(real_uins)}")
    # 对账：让「运行时到底禁用了什么」可见，避免面板显示与引擎不一致
    try:
        bl = plugin._blacklist()
        logger.info(f"[fishing] [黑名单] 禁用道具 {len(bl)} 项：{', '.join(sorted(bl)) or '（空）'}")
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[fishing] [黑名单] 读取失败: {type(exc).__name__}: {exc}")

    def make_handler(hub: OneBotHub):
        async def on_event(payload: dict[str, Any]) -> None:
            if payload.get("message_type") != "group":
                return
            self_id = str(payload.get("self_id") or "")
            if hub.uin and self_id and self_id != hub.uin:
                logger.warning(
                    f"[standalone] 丢弃账号不匹配的消息: hub={hub.uin} payload={self_id}"
                )
                return
            if not self_id:
                payload = dict(payload)
                payload["self_id"] = hub.uin
            event = OneBotEvent(payload)
            await plugin.on_group_message(event)
        return on_event

    for uin, hub in hubs.items():
        hub.on_event = make_handler(hub)
        try:
            await _start_hub_with_retry(hub)
        except RuntimeError as exc:
            print(f"[standalone] 启动失败：{exc}")
            print("[standalone] 如果本机已有实例在运行，请先停止它"
                  "（安卓端用停止按钮；PC 双击 stop.bat）。")
            raise SystemExit(2) from exc

    if hubs:
        asyncio.create_task(_refresh_nicknames(plugin, hubs))
    asyncio.create_task(_retention_loop(plugin))

    logger.info("[standalone] 独立运行模式启动")
    logger.info(
        f"[standalone] 账号 {', '.join(hubs)}；控制台 "
        f"{plugin_conf.get('webui_host')}:{plugin_conf.get('webui_port')}"
    )
    await plugin.on_loaded()

    stop = asyncio.Event()
    try:
        await stop.wait()
    finally:
        await plugin.on_unloaded()
        for hub in hubs.values():
            await hub.stop()
        logger.info("[standalone] 已退出")


def main() -> None:
    defaults = schema_defaults(ROOT / "app" / "_conf_schema.json")
    boot_conf = load_json(ROOT / "config" / "plugin.json", defaults)
    try:
        log_mb = max(1, int(boot_conf.get("log_max_mb", 16) or 16))
        log_backups = max(1, int(boot_conf.get("log_backup_count", 5) or 5))
    except (TypeError, ValueError):
        log_mb, log_backups = 16, 5
    setup_logging(
        ROOT / "logs" / "backend.log",
        level=boot_conf.get("log_level", "INFO"),
        max_bytes=log_mb * 1024 * 1024,
        backup_count=log_backups,
        file_level=boot_conf.get("log_file_level", "INFO"),
        split_events=True,
    )
    pid_path = ROOT / "logs" / "app.pid"
    pid_path.parent.mkdir(parents=True, exist_ok=True)
    previous = ""
    try:
        previous = pid_path.read_text(encoding="utf-8").strip()
    except OSError:
        pass
    pid_path.write_text(str(os.getpid()) + "\n", encoding="utf-8")
    try:
        asyncio.run(_run())
    except KeyboardInterrupt:
        pass
    finally:
        # 只处理「自己写的」pid 文件：启动失败的第二个实例不能把运行中实例的记录带走。
        # 进入时若已有别的 pid 记录（previous），退出时原样写回。
        try:
            if pid_path.read_text(encoding="utf-8").strip() == str(os.getpid()):
                if previous and previous != str(os.getpid()):
                    pid_path.write_text(previous + "\n", encoding="utf-8")
                else:
                    pid_path.unlink()
        except OSError:
            pass


if __name__ == "__main__":
    main()
