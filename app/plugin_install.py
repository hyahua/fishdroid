"""Explicit, signed install tasks. A launch or a normal plugin reload never runs these."""
import asyncio
import logging
import os
from pathlib import Path
import sys
import time


class InstallHooks:
    def __init__(self, *args, **kwargs):
        self.console_start = time.time_ns()
        self.patch_restart = None
        self.patch_pending = {}
        super().__init__(*args, **kwargs)

    def view(self):
        running = self.patch_restart and not self.patch_restart.done()
        return dict(super().view(), console_start=str(self.console_start),
                    restart_pending=bool(running or getattr(self.p, "_restart_requested", False)))

    async def _change(self, body):
        # Called inside Plugins.changes. Approval for a ZIP alone cannot run code.
        action = body["action"]
        if action == "install_patch":
            return await self._install_patch(body)
        if self.patch_restart and (not self.patch_restart.done() or getattr(self.p, "_restart_requested", False)):
            raise ValueError("补丁已安装，正在等待控制台重启")
        result = await super()._change(body)
        if action == "install":
            for name, m in self.entries.items():
                if m["sha256"] == body.get("confirm") and m.get("install_patch") is True:
                    self.patch_pending[name] = m["sha256"]
        elif action in ("remove", "save", "reload"):
            self.patch_pending.pop(body.get("id"), None)
        return result

    async def _install_patch(self, body):
        name = body.get("id")
        row = self.config.get(name)
        if not row or row["enabled"] or not (body.get("confirm") == row["sha256"]
                                            == self.patch_pending.get(name)):
            raise ValueError("插件或安装状态已变化，请重新确认安装")
        path = self.path(row)
        m = await asyncio.to_thread(lambda: self.inspect(path.read_bytes()))
        if not (m["id"] == name and m["sha256"] == row["sha256"] and m["signed"]
                and m["api_version"] == 4 and m.get("install_patch") is True
                and "background_task" in m["permissions"]):
            raise ValueError("安装补丁需要声明安装任务的 API 4 项目签名包")
        updater = getattr(self.p, "cloud_updater", None)
        if (not updater or updater.install_lock.locked() or updater.draining
                or (updater.task and not updater.task.done())
                or getattr(self.p, "_restart_requested", False)
                or (self.patch_restart and not self.patch_restart.done())):
            raise ValueError("主程序正忙，未执行安装补丁")
        self.patch_pending.pop(name)
        home = (self.data / name / "files").resolve()
        msg = dict(event="on_install", uid="", path=str(path), storage=str(home),
                   platform=self.platform, sha256=m["sha256"], settings={}, data={},
                   job={"install_patch": True}, limits=m.get("limits", {}), time=time.time())
        async with updater.install_lock, self.job_slots:
            answer = await self.child(home, msg, None)
        if ("error" in answer or answer.get("ok") is not True
                or type(answer.get("changed")) is not bool):
            raise ValueError("插件已安装，补丁未完成。" + str(answer.get("panel", "请检查插件日志"))[:120])
        status = str(answer.get("panel", "补丁检查完成"))[:500]
        self.cards[name] = status
        self.note(name, status)
        if answer["changed"]:
            self.patch_restart = asyncio.create_task(self._restart_after_patch(name, m["sha256"], updater))
        return dict(self.view(), restart_pending=answer["changed"])

    async def _restart_after_patch(self, name, package, updater):
        # Return the HTTP response first. Keep the regular fishing drain and cloud update lock.
        handed_off = False
        try:
            async with updater.install_lock:
                await asyncio.sleep(1)
                if self.config.get(name, {}).get("sha256") != package:
                    return
                if not await updater._drain():
                    raise RuntimeError("等待收竿超时")
                if self.config.get(name, {}).get("sha256") != package:
                    return
                if getattr(self.p, "_restart_requested", False):
                    return
                if self.platform == "windows":
                    from .restart import schedule_restart
                    handed_off = schedule_restart(self.p)
                    if not handed_off:
                        raise RuntimeError("重启助手启动失败")
                else:
                    await self._restart_android()
        except Exception as exc:
            logging.getLogger("fishing").exception("插件安装后重启失败")
            self.cards[name] = "补丁已安装，请手动重启服务。" + str(exc)[:100]
            self.note(name, self.cards[name])
        finally:
            if not handed_off:
                updater.draining = False

    async def _restart_android(self):
        # Replace just the foreground Python service. Keep the launcher, PID and account processes.
        entry = (self.root.parent / "app/run.py").resolve()
        if (not os.environ.get("FISH_ANDROID_APP_CODE") or sys.platform != "linux"
                or not entry.is_file() or Path(sys.argv[0]).resolve() != entry
                or not os.access(sys.executable, os.X_OK)):
            raise RuntimeError("当前环境不是 FishDroid 服务")
        self.p._restart_requested = True
        try:
            await self.p.on_unloaded()
            for hub in list(self.p.hubs.values()):
                await hub.stop()
            os.execv(sys.executable, [sys.executable, str(entry), *sys.argv[1:]])
        finally:
            self.p._restart_requested = False
