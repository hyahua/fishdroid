"""Connect a signed, platform-specific supervisor to an installed account adapter."""
from __future__ import annotations

import asyncio
from functools import wraps
import logging
import os
import threading


def install(guard, compat=None):
    global sync_aliases
    try:
        from . import anchor as adapter
    except ImportError:
        # External OneBot installations have no local account launcher.
        from importlib.util import find_spec
        if find_spec(__package__ + ".anchor") is None:
            return
        raise
    if getattr(adapter, "_shared_guard_bound", False):
        return
    windows = os.name == "nt"
    if windows != hasattr(guard, "recover"):
        return
    homes = adapter.HOMES_DIR
    if compat:
        refresh_filter = compat.bind(adapter)
        sync_aliases = compat.sync
    original_start, original_stop = adapter.start, adapter.stop
    original_login, original_restart = adapter.login_state, adapter.restart
    locks = [threading.RLock() for _ in range(32)]

    def serialized(fn):
        @wraps(fn)
        def call(uin, *args, **kwargs):
            with locks[hash(str(uin)) % len(locks)]:
                return fn(uin, *args, **kwargs)
        return call

    def managed(uid):
        return guard.managed(homes, uid) if windows else bool(guard.status(homes / uid))

    def info(uid):
        if windows:
            return guard.status(homes, uid)
        return guard.status(homes / uid)

    def request(uid, start, timeout):
        if windows:
            return guard.request(homes, uid, start, timeout)
        return guard.request(homes / uid, adapter.NODE_BIN, start, timeout)

    def legacy(home):
        path = home / "serve.pid"
        return guard._alive_file(path) if windows else guard._alive(path)

    @serialized
    def start(uin, *, timeout=25.0):
        uid = str(uin)
        home = adapter.home_dir(uid)
        if compat and not managed(uid) and uid.isascii() and uid.isdigit():
            refresh_filter(uid)
        if not managed(uid):
            if legacy(home):
                pid = adapter._read_pid(home / "serve.pid")
                if pid <= 1 or not legacy(home):
                    raise RuntimeError("旧守护状态已变化，请重新检查账号")
                return dict(started=True, pid=pid, output="legacy")
            if (home / "legacy-guard.flag").exists() or (
                windows and os.getenv("FISH_ANCHOR_GUARD") == "legacy"
            ):
                return original_start(uid, timeout=timeout)
        ok, reason = adapter.runtime_ok()
        if not ok:
            raise RuntimeError(reason)
        return request(uid, True, timeout)

    @serialized
    def stop(uin, *, timeout=20.0):
        uid = str(uin)
        if managed(uid):
            return request(uid, False, timeout)
        return original_stop(uid, timeout=timeout)

    def running(uin):
        uid = str(uin)
        if managed(uid):
            state = info(uid)
            return bool(state and (not windows or not state.get("error")))
        return legacy(adapter.home_dir(uid))

    @wraps(original_login)
    def login(uin, *args, **kwargs):
        value = original_login(uin, *args, **kwargs)
        state = info(str(uin))
        if state:
            value.setdefault("signals", {}).setdefault("guard", state)
        return value

    adapter.start, adapter.stop, adapter.running = start, stop, running
    adapter.login_state = login
    adapter.restart = serialized(original_restart)
    adapter._shared_guard_bound = True
    if windows:
        needs_monitor = not hasattr(adapter, "recover_guard")
        adapter.recover_guard = lambda: guard.recover(homes)
        return needs_monitor


async def monitor():
    """Older Windows launchers lack their own supervisor recovery loop."""
    from . import anchor
    while True:
        await asyncio.sleep(15)
        try:
            await asyncio.to_thread(anchor.recover_guard)
        except Exception:
            logging.getLogger("fishing").exception("共享守护恢复失败")
