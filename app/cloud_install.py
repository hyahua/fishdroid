"""Standalone Windows update transaction. A copy runs outside the replaced app/."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path, PurePosixPath

DIRECTORIES = ("app", "web")
ROOT_FILES = {"start.bat", "requirements.txt"}
REQUIRED = {"app/main.py", "app/run.py", "web/index.html", "web/ui-12.html", "web/pc-core"}


def _record(path: Path, **value) -> None:
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    temp.replace(path)


def _get(path: Path) -> dict:
    try:
        return json.loads(path.read_bytes())
    except (OSError, ValueError):
        return {}


def unpack(archive: Path, stage: Path) -> None:
    with zipfile.ZipFile(archive) as package:
        seen = set()
        total = 0
        for member in package.infolist():
            name = member.filename
            parts = PurePosixPath(name).parts
            safe = (parts and name == "/".join(parts)
                    and all(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", p) and not p.endswith(".")
                            and p.split(".")[0].upper() not in {
                                "CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
                                *(f"LPT{i}" for i in range(1, 10)),
                            } for p in parts))
            if not safe or name.lower() in seen or member.is_dir():
                raise ValueError("PC core 包含重复或非法路径")
            if name not in ROOT_FILES and (len(parts) < 2 or parts[0] not in DIRECTORIES
                                           or parts[:2] == ("web", "custom")):
                raise ValueError("PC core 包含安装目录以外的文件")
            seen.add(name.lower())
            total += member.file_size
            if member.file_size > 8 * 1024 * 1024 or total > 80 * 1024 * 1024 or len(seen) > 1000:
                raise ValueError("PC core 解压文件超出限制")
            if name in ROOT_FILES:
                continue
            out = stage.joinpath(*parts)
            out.parent.mkdir(parents=True, exist_ok=True)
            with package.open(member) as src, out.open("xb") as dst:
                shutil.copyfileobj(src, dst)
        if not REQUIRED <= seen:
            raise ValueError("PC core 缺少启动或控制台文件")


def recover(root: Path, work: Path) -> None:
    journal = work / "transaction.json"
    if _get(journal).get("stage") != "committed":
        for name in DIRECTORIES:
            previous = work / "backup" / name
            if previous.is_dir():
                current = root / name
                if current.exists():
                    shutil.rmtree(current)
                previous.replace(current)
    shutil.rmtree(work / "backup", ignore_errors=True)
    journal.unlink(missing_ok=True)


def _launch(root: Path, work: Path, nonce: str = "") -> subprocess.Popen:
    env = os.environ.copy()
    env["FISH_CLOUD_HEALTH_NONCE"] = nonce
    env["PYTHONUNBUFFERED"] = "1"
    with (work / "install.log").open("ab") as log:
        return subprocess.Popen(
            [sys.executable, "-B", "-X", "utf8", "-m", "app.run"],
            cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            creationflags=0x00000008 if os.name == "nt" else 0,
        )


def install(root: Path, work: Path, version: str, digest: str) -> bool:
    archive = work / "pc.zip"
    stage = work / "stage"
    result = work / "result.json"
    health = work / "health.json"
    trial = None
    try:
        recover(root, work)
        if archive.stat().st_size > 80 * 1024 * 1024 or hashlib.sha256(archive.read_bytes()).hexdigest() != digest:
            raise ValueError("PC core 在交接后发生变化")
        shutil.rmtree(stage, ignore_errors=True)
        unpack(archive, stage)
        # A legacy custom UI may still use this directory. The updater never removes it.
        custom = root / "web" / "custom"
        if custom.is_dir():
            shutil.copytree(custom, stage / "web" / "custom")
        backup = work / "backup"
        backup.mkdir()
        _record(work / "transaction.json", stage="replacing", version=version, pid=os.getpid())
        for name in DIRECTORIES:
            (root / name).replace(backup / name)
            (stage / name).replace(root / name)
        nonce = secrets.token_hex(16)
        trial = _launch(root, work, nonce)
        end = time.monotonic() + 25
        while trial.poll() is None and time.monotonic() < end:
            if _get(health) == {"nonce": nonce, "version": version, "pid": trial.pid}:
                _record(work / "transaction.json", stage="committed", version=version)
                recover(root, work)
                _record(result, state="installed", version=version)
                return True
            time.sleep(0.25)
        raise RuntimeError("新版未通过启动检查")
    except (OSError, RuntimeError, ValueError, zipfile.BadZipFile) as exc:
        if trial is not None and trial.poll() is None:
            trial.terminate()
            try:
                trial.wait(timeout=5)
            except subprocess.TimeoutExpired:
                trial.kill()
                trial.wait()
        recover(root, work)
        _record(result, state="failed", version=version, error=str(exc))
        _launch(root, work)
        return False
    finally:
        shutil.rmtree(stage, ignore_errors=True)
        archive.unlink(missing_ok=True)


def start_update(plugin, root: Path, work: Path, spec: dict) -> bool:
    if getattr(plugin, "_restart_requested", False):
        return False
    from .restart import request_restart

    shutil.copyfile(Path(__file__), work / "cloud_install.py")
    shutil.copyfile(root / "app" / "restart_helper.py", work / "restart_helper.py")
    process = subprocess.Popen(
        [sys.executable, "-B", str(work / "cloud_install.py"), "apply", str(root), str(os.getpid()),
         spec["version"], spec["sha256"]],
        cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=0x00000008 if os.name == "nt" else 0, start_new_session=os.name != "nt",
    )
    if process.poll() is not None:
        return False
    plugin._restart_requested = True
    asyncio.create_task(request_restart(plugin))
    return True


def main() -> int:
    _, action, path, *arguments = sys.argv
    root = Path(path).resolve()
    work = Path(__file__).resolve().parent
    from restart_helper import _pid_alive

    if action == "recover":
        if (work / "transaction.json").is_file():
            owner = _get(work / "transaction.json").get("pid", 0)
            if owner and _pid_alive(owner):
                return 1
            recover(root, work)
        return 0
    old_pid, version, digest = arguments
    end = time.monotonic() + 35
    while _pid_alive(int(old_pid)):
        if time.monotonic() > end:
            _record(work / "result.json", state="failed", version=version, error="旧进程仍在运行")
            return 1
        time.sleep(0.25)
    return 0 if install(root, work, version, digest) else 1


if __name__ == "__main__":
    raise SystemExit(main())
