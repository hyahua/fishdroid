"""独立的重启助手：等旧主程序退出/端口释放后，只重启 Python 主程序。

由 app/restart.py 以 detached 进程拉起；不导入 app 包，避免受新版代码影响。
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path


def _log(root: Path, text: str) -> None:
    try:
        logs = root / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        with (logs / "restart.log").open("a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} [restart] {text}\n")
    except Exception:
        pass


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    try:
        flags = 0x08000000  # CREATE_NO_WINDOW
        out = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=10, creationflags=flags,
        ).stdout
        return str(pid) in out
    except Exception:
        return False


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}


def _wait_ports(root: Path, timeout: float = 30.0) -> None:
    """等旧进程释放 WebUI 和所有 hub 端口（有监听就继续等）。"""
    plugin = _read_json(root / "config" / "plugin.json")
    standalone = _read_json(root / "config" / "standalone.json")
    targets: list[tuple[str, int]] = []
    try:
        web_port = int(plugin.get("webui_port") or 6190)
        web_host = str(plugin.get("webui_host") or "127.0.0.1")
        targets.append((web_host, web_port))
    except Exception:
        targets.append(("127.0.0.1", 6190))
    for entry in standalone.get("onebot") or []:
        if not isinstance(entry, dict):
            continue
        try:
            host = str(entry.get("host") or "127.0.0.1")
            port = int(entry.get("port") or 6199)
        except Exception:
            continue
        targets.append((host, port))

    deadline = time.time() + timeout
    pending = list(dict.fromkeys(targets))
    while pending and time.time() < deadline:
        still: list[tuple[str, int]] = []
        for host, port in pending:
            probe_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.settimeout(0.2)
                # 有监听 -> 旧进程还没放端口；连接被拒绝/超时 -> 视为已释放
                if sock.connect_ex((probe_host, port)) == 0:
                    still.append((host, port))
        pending = still
        if pending:
            time.sleep(0.5)
    if pending:
        _log(root, f"端口等待超时，仍被占用：{pending}")


def _start_app(root: Path) -> subprocess.Popen:
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    logs = root / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    log_path = logs / "restart.log"
    flags = 0
    if os.name == "nt":
        flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    out = log_path.open("a", encoding="utf-8")
    try:
        proc = subprocess.Popen(
            [sys.executable, str(root / "app" / "run.py")],
            cwd=str(root),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.STDOUT,
            close_fds=True,
            creationflags=flags,
        )
    finally:
        out.close()
    return proc


def main() -> int:
    if len(sys.argv) < 3:
        print("usage: restart_helper.py <old_pid> <root>")
        return 2
    try:
        old_pid = int(sys.argv[1])
    except Exception:
        old_pid = 0
    root = Path(sys.argv[2]).resolve()
    _log(root, f"helper start old_pid={old_pid} root={root}")

    deadline = time.time() + 30
    while old_pid and _pid_alive(old_pid) and time.time() < deadline:
        time.sleep(0.3)
    if old_pid and _pid_alive(old_pid):
        _log(root, "旧主程序 30s 内没有退出，仍尝试启动新进程")
    else:
        _log(root, "旧主程序已退出")
    # 旧 PID 文件不能再留给新进程当 previous，否则新进程退出时会写回一个
    # 可能已被系统复用的旧 PID，start.bat 的重复实例检查会误判。
    try:
        (root / "logs" / "app.pid").unlink()
    except OSError:
        pass
    _wait_ports(root)

    last_error = ""
    for attempt in range(1, 4):
        try:
            proc = _start_app(root)
            time.sleep(2.0)
            if proc.poll() is None:
                _log(root, f"新主程序已启动 pid={proc.pid}（第 {attempt} 次）")
                try:
                    (root / "logs" / "restart.status").write_text(
                        json.dumps(
                            {
                                "ok": True,
                                "old_pid": old_pid,
                                "new_pid": proc.pid,
                                "ts": time.time(),
                                "attempt": attempt,
                            },
                            ensure_ascii=False,
                        ),
                        encoding="utf-8",
                    )
                except Exception:
                    pass
                return 0
            last_error = f"新主程序启动后立即退出，returncode={proc.returncode}"
            _log(root, last_error)
        except Exception as exc:  # noqa: BLE001
            last_error = f"{type(exc).__name__}: {exc}"
            _log(root, f"启动新主程序失败：{last_error}")
        time.sleep(1.0)

    _log(root, f"重启失败：{last_error}")
    try:
        (root / "logs" / "restart.status").write_text(
            json.dumps(
                {"ok": False, "old_pid": old_pid, "error": last_error, "ts": time.time()},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
    except Exception:
        pass
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
