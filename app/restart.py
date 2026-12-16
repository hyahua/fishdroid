"""Restart the standalone Python service."""
from __future__ import annotations

import asyncio
import logging
import os
import subprocess
import sys
from pathlib import Path

from .logutil import logger

ROOT = Path(__file__).resolve().parents[1]


def _helper_path() -> Path:
    return ROOT / "app" / "restart_helper.py"


def spawn_restart_helper() -> bool:
    """detached 启动重启助手；失败抛异常，由调用方决定是否继续运行。"""
    helper = _helper_path()
    if not helper.is_file():
        raise RuntimeError(f"缺重启助手：{helper}")
    logs = ROOT / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    flags = 0
    kwargs = {}
    if os.name == "nt":
        flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    out = (logs / "restart.log").open("a", encoding="utf-8")
    try:
        proc = subprocess.Popen(
            [sys.executable, str(helper), str(os.getpid()), str(ROOT)],
            cwd=str(ROOT),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.STDOUT,
            close_fds=True,
            creationflags=flags,
            **kwargs,
        )
    finally:
        out.close()
    logger.info(f"[restart] 已拉起重启助手 pid={proc.pid}，旧进程 pid={os.getpid()}")
    return proc.poll() is None


async def request_restart(plugin, delay: float = 1.0) -> None:
    """延迟关闭 WebUI 和协议监听，再由助手拉起新进程。"""
    try:
        await asyncio.sleep(max(0.0, float(delay or 0)))
    except asyncio.CancelledError:
        return
    logger.info("[restart] 正在重启主程序")
    try:
        # on_unloaded 停调度、flush 状态、停 WebUI
        await plugin.on_unloaded()
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[restart] on_unloaded 失败：{type(exc).__name__}: {exc}")
    for uin, hub in list(getattr(plugin, "hubs", {}).items()):
        try:
            await hub.stop()
            logger.info(f"[restart] uin={uin} hub 已关闭")
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[restart] uin={uin} 关闭 hub 失败：{type(exc).__name__}: {exc}")
    pid_path = ROOT / "logs" / "app.pid"
    try:
        if pid_path.read_text(encoding="utf-8").strip() == str(os.getpid()):
            pid_path.unlink()
    except Exception:
        pass
    logger.info("[restart] 旧主程序退出")
    try:
        logging.shutdown()
    except Exception:
        pass
    os._exit(0)


def schedule_restart(plugin, delay: float = 1.0) -> bool:
    """拉起 helper 并排一个延迟重启任务；成功返回 True。"""
    if getattr(plugin, "_restart_requested", False):
        return True
    try:
        if not spawn_restart_helper():
            logger.error("[restart] 重启助手启动后立即退出")
            return False
    except Exception as exc:  # noqa: BLE001
        logger.error(f"[restart] 拉起重启助手失败：{type(exc).__name__}: {exc}")
        return False
    plugin._restart_requested = True
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        # 没有事件循环（理论上不会在 WebUI 请求里发生）：直接退出，
        # helper 已经在等旧 PID。
        os._exit(0)
    loop.create_task(request_restart(plugin, delay))
    logger.info(f"[restart] 主程序将在 {delay:.1f}s 后重启")
    return True
